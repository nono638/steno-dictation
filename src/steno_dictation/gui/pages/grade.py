"""Step 7, Grade transcript (requested 2026-11-01): the student pastes or opens the transcript
their CAT software made, and the app finds the recording it was written from (or they pick it).
The result (2026-12-24) shows three grades side by side, from a certification exam to the most
lenient, plus "My rules" once a rule is changed; the one picked has its errors marked in the
transcript and is the one saved for the Progress chart. Changing a rule, the transcript, or the
recording updates the result at once, so what's on screen is always what would be saved.
Grading is ``steno_dictation.grading``; the transcript is taken as written and stays on the
computer."""

from dataclasses import replace
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from steno_dictation.errors import UserError
from steno_dictation.grading import (
    KINDS,
    PRESET_NAMES,
    PRESETS,
    PUNCTUATION,
    Analysis,
    Rules,
    analyze,
    history,
    view,
)
from steno_dictation.grading.files import (
    TRANSCRIPT_TYPES,
    check_length,
    check_text,
    read_transcript,
)
from steno_dictation.grading.grade import percent
from steno_dictation.grading.match import Candidate, Matcher, fingerprint, overlap
from steno_dictation.gui.background import run_in_background
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.grading_widgets import (
    Columns,
    GradeTile,
    MatchNotice,
    TagPicker,
    TranscriptBox,
    ask_feeling,
)
from steno_dictation.gui.inputs import ComboBox, DoubleSpinBox
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.problems import show_problem
from steno_dictation.gui.theme import SPACE, THEME
from steno_dictation.gui.widgets import Banner, Card, Expander, button, hbox, label
from steno_dictation.layout import Take
from steno_dictation.service.results import list_all_takes, list_takes

OTHER_KEY = "__other__"
MINE = "custom"  # the "My rules" tile
SETTLE_MS = 500  # after the last keystroke, before the transcript is matched and graded again
# Up to this much is read or compared at once (about 0.2 s: nothing flickers); more is done in
# the background, with "Reading…" or "Grading…" on the button.
QUICK_FILE = 200_000  # bytes of a .txt or .rtf file (PDF and Word are always in the background)
QUICK_TEXT = 20_000  # characters of the transcript and its key together: about 1,800 words each
MOST_MARKS = 2_000  # drawn in the window; a completely wrong hour would freeze it for seconds
NEW_TEXT = 0.5  # sharing less than this with the text before: another transcript was pasted
TILE_TIPS = {
    "exam": "The way NCRA-style certification tests are graded: words, periods and question "
            "marks, capitals, contractions, and Q and A all count.",
    "balanced": "The words, periods and question marks, and Q and A count. Capitals, "
                "contractions (“do not” for “don't”), and words joined or split don't.",
    "words": "Only the words count: were they the right words, in the right order?",
    MINE: "The rules you ticked under What counts as an error.",
}  # fmt: skip


def _made_at(folder: Path) -> float:
    """When a recording was made (its WAV's time); 0 if that can't be read."""
    try:
        return Take(folder).wav.stat().st_mtime
    except OSError:
        return 0.0


class _Comparing:
    """A transcript to compare with its key in the background. Only the newest one's answer
    counts (the page keeps it in ``_comparing``)."""

    def __init__(self, basis: tuple, recording, pressed: bool):
        self.basis, self.recording, self.pressed = basis, recording, pressed
        self.answered = False  # its answer came while the transcript was being edited


TRANSCRIPT_FILTER = "Transcripts (" + " ".join(f"*{t}" for t in TRANSCRIPT_TYPES) + ")"


@register
class GradePage(Page):
    page_id = "grade"
    title = "Grade transcript"
    subtitle = "Check your transcript against the answer key and see every error."
    icon = "ph.check-square-offset"
    step, order = 7, 45
    tips = """**How to use it**: take the dictation with your writer, translate it in your CAT
software, and copy or save the transcript. Paste it (or open or drop the file) and press
**Grade**. The app finds the recording it was written from; you can also pick it yourself.

**Three grades at once**: *Certification exam* is the strictest, *Balanced* forgives capitals,
contractions, and joined or split words, and *Most lenient* checks only the words. Click one to
see its errors marked in your transcript.

**What counts as an error** has a box for every rule. Tick or untick one and the score and the
marks change at once; that's a fourth grade, *My rules*.

**On a certification exam**, each wrong, dropped, added, or misspelled word is one error; a
substituted word is one error, not two; a word in the wrong place is one; "do not" for "don't"
is one; a missing period or question mark is one; a missing capital is one; a missing Q or A is
one. Hyphens, quotation marks, colons, and semicolons don't count. Spaces, line breaks, and
your CAT line numbers never count.

**The score** is out of the words dictated (the recording's NCRA count), the way exams are:
95% passes, so a 200-word-per-minute, 5-minute take (1,000 words) allows 50 errors.

**Save to my progress** keeps the grade you picked for the chart in step 8, Track progress. The
line above the button says which one that is."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self._analysis: Analysis | None = None  # the transcript compared with the key
        self._basis: tuple = ()  # what it compared: (key, transcript, words, recording)
        self._comparing: _Comparing | None = None
        self._working = False  # the background is comparing (one at a time)
        self._reading: object | None = None  # the file being opened, until it's in the box
        self._grade = None  # the picked tile's grade: what's shown, and what Save keeps
        self._graded: history.Recording | None = None  # what it was made against
        self._attempt = None  # the saved result, until something else is graded
        self._saved_rules: Rules | None = None
        self._recording: history.Recording | None = None
        self._takes: list = []
        self._times: dict[Path, float] = {}  # when each was made
        self._picked = False  # the user chose the recording (else it's this job's newest)
        self._gone = False  # the one they chose was deleted
        self._matcher = Matcher()
        self._hold = None  # fingerprint of a transcript whose recording the user settled
        self._refused: str | None = None  # the match they turned down for it
        self._other: str | None = None  # the recording the notice's button goes to
        self._tile = "exam"
        self._mine: Rules | None = None  # the My rules tile's
        self._timer = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._timer.timeout.connect(self._settled)

        # 1. the recording
        self.recording = ComboBox()
        self.recording.setMinimumContentsLength(30)
        self.recording.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.recording.setPlaceholderText("Pick a recording, or paste your transcript first")
        self.recording.activated.connect(self._recording_picked)
        self.recording.setToolTip(rich_tip(
            "Every recording you've made, newest first. When you paste a transcript, the app "
            "finds the recording it was written from. For a dictation from somewhere else, "
            "choose Another answer key file at the bottom of the list and pick its answer key "
            "(a text file)."))  # fmt: skip
        self.rec_info = label("", "caption")
        self.notice = MatchNotice()
        which = Card("1. Which dictation", "The recording you wrote from: its answer key is what "
                     "your transcript is checked against. Paste your transcript and the app "
                     "finds it.")  # fmt: skip
        which.body.addWidget(self.recording)
        which.body.addWidget(self.rec_info)
        which.body.addWidget(self.notice)

        # 2. the transcript
        self.transcript = TranscriptBox()
        self.transcript.setPlaceholderText(
            "Paste your transcript here, or open or drop the file your CAT software saved "
            "(text, RTF, Word, or PDF).")  # fmt: skip
        self.transcript.setMinimumHeight(160)
        self.transcript.textChanged.connect(self._edited)
        self.transcript.file_dropped.connect(self._file_dropped)
        self.transcript.refused.connect(self._paste_refused)
        self.open_btn = open_btn = button("Open a file…", "ghost", "ph.folder-open",
                          "Open the transcript your CAT software saved: text, RTF, Word, or "
                          "PDF. It's read as written and stays on this computer.")  # fmt: skip
        open_btn.clicked.connect(self._open_file)
        clear_btn = button("Clear", "ghost", "ph.eraser", "Empty the box to start over.")
        clear_btn.clicked.connect(self._clear)
        self.grade_btn = button("Grade", "primary", "ph.check",
                                "Compare your transcript with the answer key and mark every "
                                "error. Nothing is saved until you press Save to my "
                                "progress.")  # fmt: skip
        self.grade_btn.clicked.connect(self.run_grade)
        self.why_not = label("", "caption")
        learn = LearnMore(state, "grading", "How grading works",
                          "Opens Help: what counts as an error, how the score is worked out, "
                          "and where the rules come from.")  # fmt: skip
        yours = Card("2. Your transcript", action=open_btn)
        yours.body.addWidget(self.transcript)
        yours.body.addLayout(hbox(self.grade_btn, clear_btn, None, learn))
        yours.body.addWidget(self.why_not)

        # 3. the result: what it was checked against
        self.against = label("", "caption")
        change = button("Not this one?", "link", tip="Go up to the list of recordings and pick "
                        "another.")  # fmt: skip
        change.clicked.connect(self._change_recording)
        self.notice2 = MatchNotice()  # the same notice: Grade scrolls past the first one
        for n in (self.notice, self.notice2):
            n.act.connect(self._notice_action)
            n.close_btn.clicked.connect(self._hide_notices)
        self.mismatch = Banner("", "danger")
        self.mismatch.hide()

        # the grades
        self.tiles: dict[str, GradeTile] = {}
        group = QButtonGroup(self)
        for key in (*PRESETS, MINE):
            tile = GradeTile(PRESET_NAMES[key], rich_tip(TILE_TIPS[key]))
            group.addButton(tile)
            tile.clicked.connect(self._tile_clicked)
            self.tiles[key] = tile
        self.tile_row = Columns(self.tiles.values(), 132)
        self.tile_row.set_shown(self.tiles[MINE], False)

        # the rules: every tick makes the grading stricter
        self.capitals = QCheckBox("Capitals (smith for Smith)")
        self.contractions = QCheckBox("Contractions (do not for don't)")
        self.numbers = QCheckBox("Numbers (5 for five)")
        self.speakers = QCheckBox("Q, A, and speakers")
        self.names = QCheckBox("Bylines and attorney names")
        self.splits = QCheckBox("Joined or split words (everyday)")
        self.titles = QCheckBox("Miss for Ms. or Mrs., OK for okay")
        self.punctuation = ComboBox()
        for key, text in PUNCTUATION.items():
            self.punctuation.addItem(text, key)
        self.pass_percent = DoubleSpinBox()
        self.pass_percent.setRange(50, 100)
        self.pass_percent.setDecimals(1)
        self.pass_percent.setSuffix("% to pass")
        for w, tip in (
            (self.capitals, "Ticked: “smith” for “Smith” is an error. Not ticked: capitals are "
                            "ignored."),
            (self.punctuation, "Which punctuation marks count. A missing or wrong one that "
                               "counts is one error. Hyphens, quotation marks, colons, and "
                               "semicolons never count."),
            (self.contractions, "Ticked: write contractions the way they were dictated. Not "
                                "ticked: “do not” and “don't” are the same."),
            (self.numbers, "Ticked: write numbers the way the answer key has them. Not ticked: "
                           "“5” and “five” are the same."),
            (self.speakers, "Ticked: a missing or wrong Q, A, or speaker (THE COURT:) is one "
                            "error. Not ticked: only what was said counts."),
            (self.names, "Ticked: a missing byline (BY MR. JONES:) or the wrong attorney's name "
                         "on a line is one error. Not ticked: “BY PLAINTIFF'S COUNSEL:” is as "
                         "good as “BY MR. JONES:”. Names said out loud always count."),
            (self.splits, "Ticked: “everyday” for “every day” is an error. Not ticked: a word "
                          "joined or split is the same word."),
            (self.titles, "Ticked: “Miss” for “Ms.” and “OK” for “okay” are errors. Not ticked: "
                          "they're taken as the same word, as on certification exams."),
            (self.pass_percent, "The accuracy needed to pass, for every grade above. "
                                "Certification exams use 95%: in a 1,000-word dictation, up to "
                                "50 errors."),
        ):  # fmt: skip
            w.setToolTip(rich_tip(tip))
        ticks = (self.capitals, self.contractions, self.numbers, self.speakers, self.names,
                 self.splits, self.titles)  # fmt: skip
        self._names_off = False  # the user unticked names themselves
        self.names.toggled.connect(self._names_ticked)
        self.speakers.toggled.connect(self._speakers_ticked)  # before the grade is updated
        for w in ticks:
            w.toggled.connect(self._rule_changed)
        self.punctuation.currentIndexChanged.connect(self._rule_changed)
        self.pass_percent.valueChanged.connect(self._rule_changed)
        options = QWidget()
        lay = QVBoxLayout(options)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2 * SPACE)
        lay.addWidget(label("Wrong, missing, added, and misplaced words always count. Tick what "
                            "else does; the score changes at once.", "caption"))  # fmt: skip
        lay.addWidget(Columns(ticks, 240))
        marks, needed = QWidget(), QWidget()
        marks.setLayout(hbox(label("Punctuation:", wrap=False), self.punctuation, None))
        needed.setLayout(hbox(label("Pass mark:", wrap=False), self.pass_percent, None))
        lay.addWidget(Columns((marks, needed), 300))
        self.options = Expander("What counts as an error", options, opened=True)

        self.score = label("")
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
        self.saves = label("", "caption")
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
        self.result = Card("3. Result", "Three ways to grade it. Click one to see its errors "
                           "marked in your transcript.")  # fmt: skip
        body = self.result.body
        row = hbox(self.against, change)
        row.setStretch(0, 1)
        body.addLayout(row)
        for w in (self.notice2, self.mismatch, self.tile_row, self.options, self.score,
                  self.kinds, self.notes, self.view):  # fmt: skip
            body.addWidget(w)
        body.addLayout(hbox(label("Tags:", wrap=False), self.tags))
        body.addWidget(self.saves)
        body.addLayout(hbox(self.save_btn, self.open_saved, None, progress))
        self.result.hide()

        for card in (which, yours, self.result):
            self.content.addWidget(card)
        self._apply_rules(Rules())
        THEME.changed.connect(self._render)
        state.run_changed.connect(self._run_changed)
        state.job_reset.connect(self._job_reset)
        self._was_active = False
        self._key_file: history.Recording | None = None  # the last answer key file picked
        self._fill_recordings()
        self._update_button()

    # --- recordings ------------------------------------------------------------------------
    def _fill_recordings(self, select: Path | None = None) -> None:
        """List every recording, newest first. ``select``: the user's choice; without one, what
        they chose before stays, else this job's newest is picked. Another job's is never
        picked for them (2026-12-24: a new recording was graded against an old job's key)."""
        if select is not None:
            self._picked = True
        kept = str(select) if select else self._selected()
        self._takes = sorted(list_all_takes(self.state.output_dir().parent),
                             key=lambda t: _made_at(t.folder), reverse=True)  # fmt: skip
        self._times = {t.folder: _made_at(t.folder) for t in self._takes}
        self.recording.blockSignals(True)
        self.recording.clear()
        for t in self._takes:
            self.recording.addItem(f"{t.title}  ·  {t.job}", str(t.folder))
        if self._key_file:  # it stays listed: "Go back" after a switch needs it
            self.recording.addItem(f"{self._key_file.title} (answer key file)",
                                   self._key_file.key_file)  # fmt: skip
        self.recording.addItem("Another answer key file…", OTHER_KEY)
        index = self.recording.findData(kept) if kept and self._picked else -1
        if kept and self._picked and index < 0:
            self._gone, self._picked = True, False
        elif index < 0 and not self._gone:
            mine = self.state.output_dir()
            index = next((i for i, t in enumerate(self._takes)
                          if t.folder.parent.parent == mine), -1)  # fmt: skip
        self.recording.setCurrentIndex(index)
        self.recording.blockSignals(False)
        self._show_selected()

    def _selected(self) -> str | None:
        data = self.recording.currentData()
        return data if data not in (None, OTHER_KEY) else None

    def _recording_picked(self, *_) -> None:
        """The user picked an entry; "Another answer key file…" asks for the file."""
        if self.recording.currentData() == OTHER_KEY:
            path, _ = QFileDialog.getOpenFileName(self, "Pick an answer key", "",
                                                  "Text files (*.txt)")  # fmt: skip
            if not path:  # cancelled: back to what was picked before
                r = self._recording
                back = self.recording.findData(r.folder or r.key_file) if r else -1
                self.recording.setCurrentIndex(back)
                self._show_selected()
                return
            self._key_file = history.Recording.from_key_file(Path(path))
            self._settle()
            self._fill_recordings(Path(path))
        else:
            self._picked = True
            self._settle()
            self._show_selected()
        self._match()

    def _show_selected(self) -> None:
        data = self._selected()
        if not data:
            self._recording = None
        else:
            r = history.Recording
            self._recording = (r.from_take if Path(data).is_dir() else r.from_key_file)(Path(data))
            self._gone = False
        r = self._recording
        made = _made_at(Path(r.folder)) if r and r.folder else 0
        bits = [b for b in (r.speed if r else "", r.kind if r else "",
                            f"{r.minutes:g} minutes" if r and r.minutes else "",
                            f"{r.words:,.0f} words" if r and r.words else "",
                            f"made {datetime.fromtimestamp(made):%b %d, %Y %I:%M %p}"
                            if made else "") if b]  # fmt: skip
        self.rec_info.setText(" · ".join(bits))
        self.rec_info.setVisible(bool(bits))
        self._update_button()
        if self._analysis is not None or self._comparing is not None:
            self._regrade()

    def _change_recording(self) -> None:
        self.findChild(QScrollArea).verticalScrollBar().setValue(0)
        self.recording.setFocus(Qt.FocusReason.OtherFocusReason)

    def _run_changed(self, info) -> None:
        if self._was_active and not info.active:  # a run ended: there may be new recordings
            new = any(self._times.get(t.folder) != _made_at(t.folder)
                      for t in list_takes(self.state.output_dir()))  # fmt: skip
            if new and not self.transcript.toPlainText().strip():
                self._picked = False  # they'll write from the recording just made
            self._fill_recordings()
            self._match()
        self._was_active = info.active

    def _job_reset(self) -> None:
        """Another job: its newest recording, and no result from the last one. The transcript
        stays: it may be the only copy."""
        self._picked = self._gone = False
        self._hold = self._refused = self._recording = self._key_file = None
        self._hide_notices()
        self._forget()
        self._fill_recordings()

    # --- matching --------------------------------------------------------------------------
    def _match(self) -> None:
        """Compare the transcript with every answer key, and switch to (or point out) the
        recording it was written from."""
        text = self.transcript.toPlainText()
        if not text.strip():
            self._hold = self._refused = None
            self._hide_notices()
            return
        if self._hold is not None and overlap(fingerprint(text), self._hold) < NEW_TEXT:
            self._hold = self._refused = None  # another transcript
            self._hide_notices()
        mine, now = self.state.output_dir(), self._selected()
        found = [Candidate(str(t.folder), Take(t.folder).answer_key,
                           t.folder.parent.parent == mine, self._times.get(t.folder, 0.0))
                 for t in self._takes]  # fmt: skip
        if self._recording and not self._recording.folder:
            found.append(Candidate(str(now), Path(self._recording.key_file)))
        m = self._matcher.find(text, found, now)
        if m is None or m.id in (now, self._refused):
            if self._hold is not None:
                self._hide_notices()  # what it offered isn't so any more
            return
        to, was = self._name(m.id), self._name(now)
        if self._hold is not None:
            self._other = m.id
            for n in (self.notice, self.notice2):
                n.offer(to, was)
            return
        also = ""
        if m.same:
            names = ", ".join(f"<b>{escape(self._name(i))}</b>" for i in m.same)
            also = f" It fits {names} just as well: pick that if you wrote from it."
        self._other = now
        self._picked = True
        self._select(m.id)
        for n in (self.notice, self.notice2):
            n.switched(to, was, also)

    def _name(self, key: str | None) -> str:
        """What the user calls a recording; with its job if another has the same name."""
        if not key:
            return ""
        t = next((t for t in self._takes if str(t.folder) == key), None)
        if t is None:
            r = self._key_file
            return r.title if r and str(r.key_file) == key else Path(key).stem
        twins = sum(o.title == t.title for o in self._takes) > 1
        return f"{t.title} ({t.job})" if twins else t.title

    def _select(self, key: str) -> None:
        self.recording.setCurrentIndex(self.recording.findData(key))
        self._show_selected()

    def _settle(self) -> None:
        """The user chose the recording for the transcript in the box: matching may say it
        looks like another, but doesn't switch, until another transcript is pasted."""
        text = self.transcript.toPlainText()
        self._hold = fingerprint(text) if text.strip() else None
        self._refused = None
        self._hide_notices()

    def _notice_action(self) -> None:
        """Go back to the recording picked before, or switch to the one that matches."""
        other, now = self._other, self._selected()
        offered = self._hold is not None
        self._settle()
        if other and self.recording.findData(other) >= 0:
            self._picked = True
            self._refused = None if offered else now  # they went back: don't ask again
            self._select(other)

    def _hide_notices(self) -> None:
        for n in (self.notice, self.notice2):
            n.hide()

    # --- transcript ------------------------------------------------------------------------
    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open your transcript", "", TRANSCRIPT_FILTER)
        if path:
            self.load_file(Path(path))

    def _file_dropped(self, path: str) -> None:
        self.load_file(Path(path))

    def _paste_refused(self, why: UserError) -> None:
        show_problem(self, "Couldn't paste the transcript", why)

    def _clear(self) -> None:
        """Empty the box (and give up on a file still being read)."""
        self._set_reading(None)
        self.transcript.clear()

    def load_file(self, path: Path) -> None:
        """Put a file's text in the box: a small text file at once, others when they've been
        read (a long PDF takes half a minute). If two are opened, the last one counts."""
        path = Path(path)
        try:
            quick = path.suffix.lower() in (".txt", ".rtf") and path.stat().st_size <= QUICK_FILE
        except OSError:
            quick = True  # not there: reading it says so
        if quick:
            try:
                text, error = read_transcript(path), None
            except Exception as e:  # noqa: BLE001 - shown to the user, explained
                text, error = "", e
            self._file_read(None, text, error)
            return
        reading = object()
        self._set_reading(reading)
        run_in_background(lambda: read_transcript(path),
                          lambda text, error: self._file_read(reading, text, error))  # fmt: skip

    def _file_read(self, reading: object | None, text: str, error) -> None:
        if reading is not None and reading is not self._reading:
            return  # another file was opened since, or Clear pressed
        self._set_reading(None)
        if error is not None:
            show_problem(self, "Couldn't open the transcript", error)
            return
        whole = self.transcript.textCursor()  # (setPlainText couldn't be undone)
        whole.select(QTextCursor.SelectionType.Document)
        whole.insertText(text)

    def _set_reading(self, reading: object | None) -> None:
        """While a file is read, nothing can be typed that it would then replace."""
        self._reading = reading
        if reading is not None and (self.open_btn.hasFocus() or self.grade_btn.hasFocus()):
            self.transcript.setFocus()  # they're turned off: the next Space mustn't press Clear
        self.transcript.setReadOnly(reading is not None)
        self.open_btn.setEnabled(reading is None)
        self.open_btn.setText("Open a file…" if reading is None else "Reading…")
        self._update_button()

    def _edited(self) -> None:
        self._update_button()
        self._timer.start()
        self._show_save()  # the result is behind the text for a moment: nothing to save

    def _settled(self) -> None:
        self._timer.stop()
        self._match()
        if self._analysis is not None or self._comparing is not None:
            self._regrade()

    def _update_button(self) -> None:
        written = bool(self.transcript.toPlainText().strip())
        missing = ("Reading the file… Press Clear to stop." if self._reading is not None else
                   "Paste or open your transcript." if not written else
                   "" if self._recording else
                   "The recording you picked isn't there any more. Pick another in step 1."
                   if self._gone else
                   "Pick the recording you wrote from, in step 1.")  # fmt: skip
        # (without a recording, Grade still looks for the one that matches)
        # (still on while "Grading…": turned off, it would hand the keyboard to Clear)
        self.grade_btn.setText("Grade" if self._comparing is None else "Grading…")
        self.grade_btn.setEnabled(
            self._reading is None and written and (self._recording is not None or bool(self._takes))
        )
        self.why_not.setText(missing)
        self.why_not.setVisible(bool(missing))

    # --- rules -----------------------------------------------------------------------------
    def rules(self) -> Rules:
        """The rules as ticked: always the picked tile's."""
        return Rules(
            capitals=self.capitals.isChecked(),
            punctuation=self.punctuation.currentData(),
            contractions=self.contractions.isChecked(),
            numbers=self.numbers.isChecked(),
            speakers=self.speakers.isChecked(),
            names=self.names.isChecked(),
            variants=not self.titles.isChecked(),
            splits=self.splits.isChecked(),
            pass_percent=self.pass_percent.value(),
        )

    def _apply_rules(self, rules: Rules) -> None:
        widgets = (self.capitals, self.punctuation, self.contractions, self.numbers,
                   self.speakers, self.names, self.titles, self.splits,
                   self.pass_percent)  # fmt: skip
        for w in widgets:
            w.blockSignals(True)
        self.capitals.setChecked(rules.capitals)
        self.punctuation.setCurrentIndex(max(0, self.punctuation.findData(rules.punctuation)))
        self.contractions.setChecked(rules.contractions)
        self.numbers.setChecked(rules.numbers)
        self.speakers.setChecked(rules.speakers)
        self.names.setChecked(rules.names)
        self.titles.setChecked(not rules.variants)
        self.splits.setChecked(rules.splits)
        self.pass_percent.setValue(rules.pass_percent)
        for w in widgets:
            w.blockSignals(False)
        self._names_off = rules.speakers and not rules.names
        self._rule_changed()

    def _names_ticked(self, on: bool) -> None:
        self._names_off = not on

    def _speakers_ticked(self, on: bool) -> None:
        """Names go off with the speakers, so they come back with them (rules with no speakers
        always say no names), unless the user had unticked names."""
        if on and not self._names_off:
            self.names.setChecked(True)

    def _rule_changed(self, *_) -> None:
        """A rule was ticked: these are now one of the grades' rules, or My rules."""
        self.names.setEnabled(self.speakers.isChecked())  # no speakers graded: no names either
        r = self.rules()
        self._tile = r.preset
        if self._tile == MINE:
            self._mine = r
        self._render()

    def select_tile(self, key: str) -> None:
        """Show one of the grades: "exam", "balanced", "words", or "custom" (My rules, once
        there are any)."""
        rules = self._mine if key == MINE else PRESETS[key]
        if rules is not None:
            self._apply_rules(replace(rules, pass_percent=self.pass_percent.value()))

    def _tile_clicked(self) -> None:
        self.select_tile(next(k for k, t in self.tiles.items() if t.isChecked()))

    # --- grading ---------------------------------------------------------------------------
    def run_grade(self) -> None:
        self._match()
        if self._recording is None:
            self.why_not.setText("No recording matches this transcript. Pick the one you wrote "
                                 "from, in step 1.")  # fmt: skip
            return
        self._picked = True
        self._regrade(pressed=True)

    def _regrade(self, pressed: bool = False) -> None:
        """Compare the transcript with the key. Nothing happens if neither changed, unless
        Grade was ``pressed`` (then a saved result can be saved again). A long transcript is
        compared in the background; until then nothing can be saved."""
        self._timer.stop()
        before, self._comparing = self._comparing, None
        pressed = pressed or (before is not None and before.pressed)  # edited since: go on
        try:
            self._compare(before, pressed)
        finally:
            self._update_button()

    def _compare(self, before: _Comparing | None, pressed: bool) -> None:
        text, r = self.transcript.toPlainText(), self._recording
        if not text.strip():
            self._forget()
            return
        if r is None:
            self._show_save()
            return
        if r.folder and not Path(r.key_file).exists():  # tidied into media/ since it was picked
            r = self._recording = history.Recording.from_take(Path(r.folder))
        try:
            key = read_transcript(Path(r.key_file))  # any Windows text file, not only UTF-8
        except Exception as e:  # noqa: BLE001 - shown to the user, explained
            self._forget()
            show_problem(self, "Couldn't read the answer key", e)
            return
        try:
            check_text(text)
            check_length(text, key)
        except UserError as e:
            self._forget()
            show_problem(self, "Couldn't grade the transcript", e)
            return
        basis = (key, text, r.words, r.folder or r.key_file)
        if basis == self._basis and not pressed:
            self._render()
            return
        if before is not None and before.basis == basis and not before.answered:
            before.pressed = pressed
            self._comparing = before  # already on it
            self._show_save()
            return
        job = _Comparing(basis, r, pressed)
        if len(key) + len(text) <= QUICK_TEXT:
            self._compared(job, analyze(key, text, words=r.words))
            return
        self._comparing = job
        self._start_comparing()
        self._show_save()

    def _start_comparing(self) -> None:
        """Hand the newest transcript to the background; if that's still busy with an older one,
        it goes when that's done (typing on mustn't pile them up)."""
        job = self._comparing
        if job is None or self._working:
            return
        self._working = True
        key, text, words, _ = job.basis
        run_in_background(lambda: analyze(key, text, words=words),
                          lambda analysis, error: self._answer(job, analysis, error))  # fmt: skip

    def _answer(self, job: _Comparing, analysis: Analysis | None, error) -> None:
        """The background has compared a transcript: used if it's still the one wanted."""
        self._working = False
        if job is not self._comparing:
            self._start_comparing()
            return
        if self._timer.isActive():  # edited a moment ago: compared again when the typing stops
            job.answered = True
            return
        self._comparing = None
        self._update_button()
        if error is not None:
            self._forget()
            show_problem(self, "Couldn't grade the transcript", error)
            return
        self._compared(job, analysis)

    def _compared(self, job: _Comparing, analysis: Analysis) -> None:
        self._analysis, self._basis, self._graded = analysis, job.basis, job.recording
        self._attempt = self._saved_rules = None
        self.tags.set_names(history.tag_names())
        self.result.show()
        self._render()
        if job.pressed:
            QTimer.singleShot(0, self._scroll_to_result)  # once it's laid out

    def _forget(self) -> None:
        """No result any more, nor one on its way."""
        self._timer.stop()
        self._comparing = None
        self._update_button()
        self._analysis = self._grade = self._graded = self._attempt = self._saved_rules = None
        self._basis = ()
        self.result.hide()

    def _scroll_to_result(self) -> None:
        area = self.findChild(QScrollArea)
        top = self.result.mapTo(area.widget(), self.result.rect().topLeft()).y()
        area.verticalScrollBar().setValue(max(0, top - 3 * SPACE))

    def _render(self) -> None:
        a = self._analysis
        if a is None:
            return
        rules = self.rules()
        g = self._grade = a.grade(rules)
        self.tile_row.set_shown(self.tiles[MINE], self._mine is not None)
        for key, tile in self.tiles.items():
            own = self._mine if key == MINE else PRESETS[key]
            if own is None:
                continue
            shown = g if key == self._tile else a.grade(
                replace(own, pass_percent=rules.pass_percent))  # fmt: skip
            tile.show_grade(shown.accuracy, shown.errors, shown.passed)
            tile.setChecked(key == self._tile)
        r = self._graded
        self.against.setText(f"Checked against <b>{escape(r.title)}</b>"
                             + (f" · {escape(r.job)}" if r.job else ""))  # fmt: skip
        self.mismatch.set_text(
            f"This doesn't look like <b>{escape(r.title)}</b>: more than half the words "
            "differ. If you wrote from another recording, pick it in step 1, Which dictation."
            if a.mismatched else "")  # fmt: skip
        self.score.setText(f"<b>{PRESET_NAMES[self._tile]}</b>: {escape(view.score_line(g))}")
        kinds = g.by_kind()
        listed = ", ".join(f"{KINDS[k].lower()} {n}" for k, n in kinds.items())
        self.kinds.setText(f"Errors by kind: {listed}" if kinds else "No errors.")
        self.score.setToolTip(rich_tip(
            "Accuracy is the words dictated minus your errors, as a percentage of the words "
            "dictated. Each error is numbered in the transcript below."))  # fmt: skip
        # (the banner above says that one, with the recording's name)
        self.notes.set_text(" ".join(escape(n) for n in g.notes
                                     if not n.startswith("More than half")))  # fmt: skip
        p = THEME.palette
        colors = {"text": p.text, "bg": p.surface, "error": p.danger, "fix": p.success,
                  "muted": p.muted, "border": p.border, "pass": p.success,
                  "fail": p.danger}  # fmt: skip
        at = self.view.verticalScrollBar().value()
        self.view.setHtml(view.html_page(g, r.title, colors=colors, header=False,
                                         most=MOST_MARKS))  # fmt: skip
        self.view.verticalScrollBar().setValue(at)  # a rule ticked: still at the same place
        self._show_save()

    # --- saving ----------------------------------------------------------------------------
    def _show_save(self) -> None:
        """The Save button, and the line that says which grade it keeps."""
        g = self._grade
        if g is None:
            return
        if self._attempt is not None and not self._attempt.folder.is_dir():
            self._attempt = self._saved_rules = None  # deleted in Track progress
        this = f"<b>{PRESET_NAMES[self._tile]}, {percent(g.accuracy)}%</b>"
        saved = self._attempt is not None and g.rules == self._saved_rules
        updating = self._timer.isActive() or self._comparing is not None
        waiting = updating or self._recording is None
        if saved:
            self.save_btn.setText("Saved")
            line = f"Saved as {this}"
        elif self._attempt is not None:
            self.save_btn.setText("Save this grade instead")
            line = (f"Saved as <b>{PRESET_NAMES[self._saved_rules.preset]}</b>. The button "
                    f"changes that to {this}")  # fmt: skip
        else:
            self.save_btn.setText("Save to my progress")
            line = f"Saves {this}"
        if waiting:
            line = ("The transcript changed: updating the grade…" if updating
                    else "Pick the recording you wrote from, in step 1.")  # fmt: skip
        self.saves.setText(line)
        self.save_btn.setEnabled(not saved and not waiting)
        self.open_saved.setVisible(saved)

    def save_result(self) -> None:
        if self._timer.isActive():
            self._settled()  # an edit just now: what's saved is what's in the box
        self._show_save()
        g = self._grade
        if g is None or not self.save_btn.isEnabled():
            return
        # all of it before asking: while the question is open, a run can end and what's on the
        # page can change. What's saved is what was there when Save was pressed.
        analysis, transcript, graded = self._analysis, self._basis[1], self._graded
        old, tags, feeling = self._attempt, self.tags.selected(), None
        if old is None and self.state.settings.get("ask_feeling"):  # Settings → Grading
            feeling = ask_feeling(self)
        now = old.when if old else datetime.now()
        html = view.html_page(g, graded.title, now)
        try:
            self.state.check_can_save()  # the jobs folder is being moved
            if old:
                saved = history.replace_grade(old.folder, g, html, analysis)
            else:
                saved = history.save(g, transcript, graded, html, now, tags=tags,
                                     feeling=feeling, analysis=analysis)  # fmt: skip
        except (OSError, UserError) as e:
            show_problem(self, "Couldn't save the result", e)
            return
        if self._analysis is analysis:  # still the result on the page
            self._attempt, self._saved_rules = saved, g.rules
        self._show_save()

    def _tags_changed(self) -> None:
        """Tags picked after saving change the saved result too."""
        if self._attempt is None or not self._attempt.folder.is_dir():
            return  # not saved, or deleted in Track progress meanwhile
        try:
            self.state.check_can_save()
            self._attempt = history.update(self._attempt.folder, tags=self.tags.selected())
        except (OSError, UserError) as e:
            show_problem(self, "Couldn't change the tags", e)

    def _open_saved(self) -> None:
        attempt = self._attempt
        if attempt is not None and attempt.graded_view.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(attempt.graded_view)))

    # --- page ------------------------------------------------------------------------------
    def shown(self) -> None:
        request, self.state.grade_request = self.state.grade_request, None
        if request is not None:
            self._settle()
        self._fill_recordings(request)
        self._match()
        # tags, and this result's, may have been changed in Track progress
        saved = self._attempt is not None and self._attempt.folder.is_dir()
        if saved:
            self._attempt = history.reread(self._attempt)
        self.tags.set_names(history.tag_names(), self._attempt.tags if saved else None)
        if request is not None:
            self.transcript.setFocus(Qt.FocusReason.OtherFocusReason)

    def done(self) -> bool:
        return self._grade is not None

    def save_settings(self) -> dict:
        return {"rules": self.rules().to_dict(),
                "my_rules": self._mine.to_dict() if self._mine else None}  # fmt: skip

    def restore_settings(self, data: dict) -> None:
        if data.get("my_rules"):
            self._mine = Rules.from_dict(data["my_rules"])
        if data.get("rules"):
            self._apply_rules(Rules.from_dict(data["rules"]))  # the grade picked last
