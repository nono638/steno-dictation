"""Step 7, Grade transcript (requested 2026-11-01): the student pastes or opens the transcript
their CAT software made, picks the recording it was written from, and chooses how strictly to
grade. The result shows the score, each error marked in the transcript, and a button that keeps
it for the Progress chart. Grading is ``steno_dictation.grading``; the transcript is taken as
written and stays on the computer."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QPlainTextEdit,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from steno_dictation.grading import (
    KINDS,
    PRESET_NAMES,
    PRESETS,
    PUNCTUATION,
    Rules,
    grade,
    history,
    view,
)
from steno_dictation.grading.files import TRANSCRIPT_TYPES, read_transcript
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.grading_widgets import TagPicker, ask_feeling
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.problems import show_problem
from steno_dictation.gui.theme import THEME
from steno_dictation.gui.widgets import Banner, Card, Expander, button, hbox, label
from steno_dictation.layout import Take
from steno_dictation.service.results import list_all_takes

OTHER_KEY = "__other__"


def _made_at(folder: Path) -> float:
    """When a recording was made (its WAV's time); 0 if that can't be read."""
    try:
        return Take(folder).wav.stat().st_mtime
    except OSError:
        return 0.0


TRANSCRIPT_FILTER = "Transcripts (" + " ".join(f"*{t}" for t in TRANSCRIPT_TYPES) + ")"


@register
class GradePage(Page):
    page_id = "grade"
    title = "Grade transcript"
    subtitle = "Check your transcript against the answer key and see every error."
    icon = "ph.check-square-offset"
    step, order = 7, 45
    tips = """**How to use it**: take the dictation with your writer, translate it in your CAT
software, and save or copy the transcript. Pick the recording, paste the transcript (or open
the file), and press **Grade**.

**What counts as an error** (like a certification exam): each wrong, dropped, added, or
misspelled word is one error; a substituted word is one error, not two; a word in the wrong
place is one; "do not" for "don't" is one; a missing period or question mark is one; a missing
capital is one; a missing Q or A is one. Missing hyphens, quotation marks, colons, and
semicolons don't count. Spaces and line breaks never count, and your CAT line numbers are
ignored.

**Words only** ignores capitals, punctuation, Q/A, and contractions, to check just the words.
Change any rule under *Choose what counts*.

**The score** is out of the words dictated (the recording's NCRA count), the way exams are:
95% passes, so a 200-word-per-minute, 5-minute take (1,000 words) allows 50 errors.

**Save to my progress** keeps the result for the chart in step 8, Track progress."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self._grade = None
        self._attempt = None
        self._transcript = ""
        self._recording: history.Recording | None = None
        self._graded: history.Recording | None = None  # what the shown grade was made against
        self._saved = False

        # 1. the recording
        self.recording = QComboBox()
        self.recording.setMinimumContentsLength(30)
        self.recording.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.recording.activated.connect(self._recording_picked)
        self.recording.setToolTip(rich_tip(
            "Every recording you've made, this job's newest first picked. For a dictation "
            "from somewhere else, choose Another answer key file at the bottom of the list "
            "and pick its answer key (a text file)."))  # fmt: skip
        self.rec_info = label("", "caption")
        which = Card("1. Which dictation", "The recording you wrote from: its answer key is what "
                     "your transcript is checked against.")  # fmt: skip
        which.body.addWidget(self.recording)
        which.body.addWidget(self.rec_info)

        # 2. the transcript
        self.transcript = QPlainTextEdit()
        self.transcript.setPlaceholderText(
            "Paste your transcript here, or open the file your CAT software saved (text, RTF, "
            "Word, or PDF).")  # fmt: skip
        self.transcript.setMinimumHeight(160)
        self.transcript.textChanged.connect(self._edited)
        open_btn = button("Open a file…", "ghost", "ph.folder-open",
                          "Open the transcript your CAT software saved: text, RTF, Word, or "
                          "PDF. It's read as written and stays on this computer.")  # fmt: skip
        open_btn.clicked.connect(self._open_file)
        clear_btn = button("Clear", "ghost", "ph.eraser", "Empty the box to start over.")
        clear_btn.clicked.connect(self.transcript.clear)
        yours = Card("2. Your transcript", action=open_btn)
        yours.body.addWidget(self.transcript)
        yours.body.addLayout(hbox(None, clear_btn))

        # 3. the rules
        self.preset = QComboBox()
        for key in (*PRESETS, "custom"):
            self.preset.addItem(PRESET_NAMES[key], key)
        self.preset.activated.connect(self._preset_picked)
        self.preset.setToolTip(rich_tip(
            "Like a certification exam: words, punctuation, capitals, and Q and A all count, "
            "the way NCRA-style tests are graded. Words only: just the words, for a quick "
            "check of your writing. Custom shows when you change a rule under Choose what "
            "counts."))  # fmt: skip
        self.capitals = QCheckBox("Capital letters must match")
        self.punctuation = QComboBox()
        for key, text in PUNCTUATION.items():
            self.punctuation.addItem(text, key)
        self.contractions = QCheckBox("Contractions must match (“do not” for "
                                      "“don't” is an error)")  # fmt: skip
        self.numbers = QCheckBox("Numbers must match (“5” for “five” is an "
                                 "error)")  # fmt: skip
        self.speakers = QCheckBox("Grade Q, A, and speaker names (THE COURT:)")
        self.variants = QCheckBox("Accept Miss, Ms., and Mrs. for each other, and OK for okay")
        self.pass_percent = QDoubleSpinBox()
        self.pass_percent.setRange(50, 100)
        self.pass_percent.setDecimals(1)
        self.pass_percent.setSuffix("% to pass")
        for w, tip in (
            (self.capitals, "On: “smith” for “Smith” is an error. Off: capitals are ignored."),
            (self.punctuation, "Which punctuation marks count. A missing or wrong one that "
                               "counts is one error. Hyphens, quotation marks, colons, and "
                               "semicolons never count."),
            (self.contractions, "On: write contractions the way they were dictated. Off: “do "
                                "not” and “don't” are the same."),
            (self.numbers, "On: write numbers the way the answer key has them. Off: “5” and "
                           "“five” are the same."),
            (self.speakers, "On: a missing or wrong Q, A, or speaker name (THE COURT:) is one "
                            "error. Off: only what was said counts."),
            (self.variants, "On: these common spellings are taken as the same word."),
            (self.pass_percent, "The accuracy needed to pass. Certification exams use 95%: "
                                "in a 1,000-word dictation, up to 50 errors."),
        ):  # fmt: skip
            w.setToolTip(rich_tip(tip))
        for w in (self.capitals, self.contractions, self.numbers, self.speakers, self.variants):
            w.toggled.connect(self._rule_changed)
        self.punctuation.currentIndexChanged.connect(self._rule_changed)
        self.pass_percent.valueChanged.connect(self._rule_changed)
        options = QWidget()
        lay = QVBoxLayout(options)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.capitals)
        lay.addLayout(hbox(label("Punctuation:", wrap=False), self.punctuation, None))
        for w in (self.contractions, self.numbers, self.speakers, self.variants):
            lay.addWidget(w)
        lay.addLayout(hbox(self.pass_percent, None))
        how = Card("3. How to grade", "Like a certification exam, or just the words.")
        how.body.addLayout(hbox(self.preset, None))
        how.body.addWidget(Expander("Choose what counts", options))
        self.grade_btn = button("Grade", "primary", "ph.check",
                                "Compare your transcript with the answer key and mark every "
                                "error. Nothing is saved until you press Save to my "
                                "progress.")  # fmt: skip
        learn = LearnMore(state, "grading", "How grading works",
                          "Opens Help: what counts as an error, how the score is worked out, "
                          "and where the rules come from.")  # fmt: skip
        self.grade_btn.clicked.connect(self.run_grade)
        self.why_not = label("", "caption")
        how.body.addLayout(hbox(self.grade_btn, self.why_not, None, learn))

        # the result
        self.score = label("", "h2")
        self.kinds = label("", "caption")
        self.notes = Banner("", "info")
        self.notes.hide()
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setMinimumHeight(360)
        self.save_btn = button("Save to my progress", "primary", "ph.floppy-disk",
                               "Keep this result, with your transcript, for the chart in step "
                               "8, Track progress. It stays on this computer.")  # fmt: skip
        self.save_btn.clicked.connect(self.save_result)
        self.open_saved = button("Printable copy", "ghost", "ph.printer",
                                 "Open the marked-up transcript in your web browser, to print "
                                 "or to send to a teacher.")  # fmt: skip
        self.open_saved.clicked.connect(self._open_saved)
        self.open_saved.hide()
        progress = button("See my progress", "link")
        progress.clicked.connect(lambda: self.state.navigate.emit("progress"))
        self.tags = TagPicker()
        self.tags.setToolTip("Tag this result, e.g. Serious (you really tried) or Not serious (a "
                             "quick check). Filter by tag in Track progress.")  # fmt: skip
        self.tags.changed.connect(self._tags_changed)
        self.result = Card("Result")
        for w in (self.score, self.kinds, self.notes, self.view):
            self.result.body.addWidget(w)
        self.result.body.addLayout(hbox(label("Tags:", wrap=False), self.tags))
        self.result.body.addLayout(hbox(self.save_btn, self.open_saved, None, progress))
        self.result.hide()

        for card in (which, yours, how, self.result):
            self.content.addWidget(card)
        self._apply_rules(Rules())
        THEME.changed.connect(self._render)
        state.run_changed.connect(self._run_changed)
        self._was_active = False
        self._fill_recordings()
        self._update_button()

    # --- recordings ------------------------------------------------------------------------
    def _fill_recordings(self, select: Path | None = None) -> None:
        current = select or (Path(self.recording.currentData()) if self.recording.currentData()
                             not in (None, OTHER_KEY) else None)  # fmt: skip
        takes = list_all_takes(self.state.output_dir().parent)
        self.recording.blockSignals(True)
        self.recording.clear()
        for t in takes:
            self.recording.addItem(f"{t.title}  ·  {t.job}", str(t.folder))
        if self._recording and not self._recording.folder:
            self.recording.addItem(f"{self._recording.title} (answer key file)",
                                   self._recording.key_file)  # fmt: skip
        self.recording.addItem("Another answer key file…", OTHER_KEY)
        index = 0
        if current is not None:
            index = max(0, self.recording.findData(str(current)))
        else:  # the newest recording of this job, if it has one
            mine = [i for i, t in enumerate(takes) if t.folder.parent.parent ==
                    self.state.output_dir()]  # fmt: skip
            index = max(mine, key=lambda i: _made_at(takes[i].folder)) if mine else 0
        self.recording.setCurrentIndex(index)
        self.recording.blockSignals(False)
        self._show_selected()

    def _recording_picked(self, *_) -> None:
        """The user picked an entry; "Another answer key file…" asks for the file."""
        if self.recording.currentData() != OTHER_KEY:
            self._show_selected()
            return
        path, _ = QFileDialog.getOpenFileName(self, "Pick an answer key", "",
                                              "Text files (*.txt)")  # fmt: skip
        if path:
            self._recording = history.Recording.from_key_file(Path(path))
            self._fill_recordings(Path(path))
        else:  # cancelled: back to what was picked before
            back = self.recording.findData(self._recording.folder or self._recording.key_file) \
                if self._recording else -1  # fmt: skip
            self.recording.setCurrentIndex(back)
            self._show_selected()

    def _show_selected(self) -> None:
        data = self.recording.currentData()
        if not data or data == OTHER_KEY:
            self._recording = None
        elif Path(data).is_dir():
            self._recording = history.Recording.from_take(Path(data))
        else:
            self._recording = history.Recording.from_key_file(Path(data))
        r = self._recording
        bits = [b for b in (r.speed if r else "", r.kind if r else "",
                            f"{r.minutes:g} minutes" if r and r.minutes else "",
                            f"{r.words:,.0f} words" if r and r.words else "") if b]  # fmt: skip
        self.rec_info.setText(" · ".join(bits))
        self.rec_info.setVisible(bool(bits))
        self._update_button()

    def _run_changed(self, info) -> None:
        if self._was_active and not info.active:
            self._fill_recordings()  # a run just ended: there may be new recordings
        self._was_active = info.active

    # --- transcript ------------------------------------------------------------------------
    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open your transcript", "", TRANSCRIPT_FILTER)
        if path:
            self.load_file(Path(path))

    def load_file(self, path: Path) -> None:
        try:
            self.transcript.setPlainText(read_transcript(path))
        except Exception as e:  # noqa: BLE001 - shown to the user, explained
            show_problem(self, "Couldn't open the transcript", e)

    def _edited(self) -> None:
        self._update_button()

    def _update_button(self) -> None:
        missing = ("Pick the recording you wrote from." if not self._recording else
                   "Paste or open your transcript." if not self.transcript.toPlainText().strip()
                   else "")  # fmt: skip
        self.grade_btn.setEnabled(not missing)
        self.why_not.setText(missing)

    # --- rules -----------------------------------------------------------------------------
    def rules(self) -> Rules:
        return Rules(
            capitals=self.capitals.isChecked(),
            punctuation=self.punctuation.currentData(),
            contractions=self.contractions.isChecked(),
            numbers=self.numbers.isChecked(),
            speakers=self.speakers.isChecked(),
            variants=self.variants.isChecked(),
            pass_percent=self.pass_percent.value(),
        )

    def _apply_rules(self, rules: Rules) -> None:
        widgets = (self.capitals, self.punctuation, self.contractions, self.numbers,
                   self.speakers, self.variants, self.pass_percent)  # fmt: skip
        for w in widgets:
            w.blockSignals(True)
        self.capitals.setChecked(rules.capitals)
        self.punctuation.setCurrentIndex(max(0, self.punctuation.findData(rules.punctuation)))
        self.contractions.setChecked(rules.contractions)
        self.numbers.setChecked(rules.numbers)
        self.speakers.setChecked(rules.speakers)
        self.variants.setChecked(rules.variants)
        self.pass_percent.setValue(rules.pass_percent)
        for w in widgets:
            w.blockSignals(False)
        self._show_preset()

    def _show_preset(self) -> None:
        r = self.rules()
        key = replace(r, pass_percent=95.0).preset  # a different pass mark is still the preset
        self.preset.setCurrentIndex(self.preset.findData(key))

    def _preset_picked(self, *_) -> None:
        key = self.preset.currentData()
        if key in PRESETS:
            self._apply_rules(replace(PRESETS[key], pass_percent=self.pass_percent.value()))

    def _rule_changed(self, *_) -> None:
        self._show_preset()

    # --- grading ---------------------------------------------------------------------------
    def run_grade(self) -> None:
        r = self._recording
        if not r:
            return
        try:
            key = read_transcript(Path(r.key_file))  # any Windows text file, not only UTF-8
        except Exception as e:  # noqa: BLE001 - shown to the user, explained
            show_problem(self, "Couldn't read the answer key", e)
            return
        self._transcript = self.transcript.toPlainText()
        self._grade = grade(key, self._transcript, self.rules(), words=r.words)
        self._graded = r  # picking another recording later must not move this grade to it
        self._saved = False
        self._attempt = None
        self.tags.set_names(history.tag_names())
        self.save_btn.setEnabled(True)
        self.save_btn.setText("Save to my progress")
        self.open_saved.hide()
        self._render()
        self.result.show()

    def _render(self) -> None:
        g = self._grade
        if g is None:
            return
        self.score.setText(view.score_line(g))
        self.score.setProperty("tone", "success" if g.passed else "danger")
        self.score.style().unpolish(self.score)
        self.score.style().polish(self.score)
        kinds = g.by_kind()
        listed = ", ".join(f"{KINDS[k].lower()} {n}" for k, n in kinds.items())
        self.kinds.setText(f"Errors by kind: {listed}" if kinds else "No errors.")
        self.score.setToolTip(rich_tip(
            "Accuracy is the words dictated minus your errors, as a percentage of the words "
            "dictated. Each error is numbered in the transcript below."))  # fmt: skip
        self.notes.set_text(" ".join(g.notes))
        p = THEME.palette
        colors = {"text": p.text, "bg": p.surface, "error": p.danger, "fix": p.success,
                  "muted": p.muted, "border": p.border, "pass": p.success,
                  "fail": p.danger}  # fmt: skip
        self.view.setHtml(view.html_page(g, self._graded.title if self._graded else "",
                                         colors=colors, header=False))  # fmt: skip

    def save_result(self) -> None:
        if self._grade is None or self._graded is None or self._saved:
            return
        feeling = None
        if self.state.settings.get("ask_feeling"):  # Settings → Grading; off by default
            feeling = ask_feeling(self)
        now = datetime.now()
        html = view.html_page(self._grade, self._graded.title, now)
        try:
            self.state.check_can_save()  # the jobs folder is being moved
            self._attempt = history.save(self._grade, self._transcript, self._graded, html, now,
                                         tags=self.tags.selected(), feeling=feeling)  # fmt: skip
        except OSError as e:
            show_problem(self, "Couldn't save the result", e)
            return
        self._saved = True
        self.save_btn.setEnabled(False)
        self.save_btn.setText("Saved")
        self.open_saved.show()

    def _tags_changed(self) -> None:
        """Tags picked after saving change the saved result too."""
        if self._attempt is not None:
            try:
                self._attempt = history.update(self._attempt.folder, tags=self.tags.selected())
            except OSError:
                pass  # it was deleted in Progress meanwhile

    def _open_saved(self) -> None:
        attempt = self._attempt
        if attempt is not None and attempt.graded_view.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(attempt.graded_view)))

    # --- page ------------------------------------------------------------------------------
    def shown(self) -> None:
        request, self.state.grade_request = self.state.grade_request, None
        self._fill_recordings(request)
        if request is not None:
            self.transcript.setFocus(Qt.FocusReason.OtherFocusReason)

    def done(self) -> bool:
        return self._grade is not None

    def save_settings(self) -> dict:
        return {"rules": self.rules().to_dict()}

    def restore_settings(self, data: dict) -> None:
        if data.get("rules"):
            self._apply_rules(Rules.from_dict(data["rules"]))
