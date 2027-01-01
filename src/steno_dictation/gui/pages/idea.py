"""Step 1, Pick a topic: what the practice material is about: the idea and guidance, words it must
(not) use, and any source material (files can be dropped on the page). Who writes it is chosen
in step 2 (Write script), who reads it in step 4 (Pick voices & speed); the job's name is
in the sidebar. The page id stays "idea"."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from steno_dictation.gui.forms import FieldEditor, rich_tip
from steno_dictation.gui.inspire import IdeasDialog, browse_button, job_categories, surprise_button
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import (
    Banner,
    Card,
    ChipInput,
    Expander,
    button,
    hbox,
    label,
    tool_button,
)
from steno_dictation.jobs import Job

SOURCE_FILTER = "Sources (*.txt *.md *.html *.htm *.pdf *.docx *.rtf);;All files (*)"
SOURCE_SUFFIXES = {".txt", ".md", ".html", ".htm", ".pdf", ".docx", ".rtf"}
SOURCE_ICONS = {"url": "ph.globe", "file": "ph.file-text", "text": "ph.clipboard-text"}


class SourcesEditor(QWidget):
    """The job's sources (web pages, files, pasted text), one row each. Files can also be
    dragged onto the page (``IdeaPage.dropEvent``)."""

    def __init__(self, state, source: str, parent=None):
        super().__init__(parent)
        self.state, self.source = state, source
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2 * SPACE)
        self.buttons = [
            button("Web page…", "ghost", "ph.globe", rich_tip(
                "Give a web address. The app reads the page's text when the scripts are "
                "written.")),
            button("File…", "ghost", "ph.file-plus", rich_tip(
                "A PDF, Word, RTF, text, or web file on this computer. You can also drag "
                "files onto this page.")),
            button("Paste text…", "ghost", "ph.clipboard-text", rich_tip(
                "Paste text copied from anywhere, such as an article or a transcript.")),
        ]  # fmt: skip
        for b, fn in zip(self.buttons, (self.add_url, self.add_file, self.add_text),
                         strict=True):  # fmt: skip
            b.clicked.connect(fn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2 * SPACE)
        lay.addLayout(self.rows)
        lay.addLayout(hbox(label("Add:", "label", wrap=False), *self.buttons, None))
        self._editable = True
        self.refresh()

    def _sources(self) -> list:
        v = self.state.get("sources")
        return list(v) if isinstance(v, list) else []

    def _write(self, items: list) -> None:
        self.state.set(("sources",), items, self.source)
        self.refresh()

    def add_url(self) -> None:
        url, ok = QInputDialog.getText(self, "Add a web page", "Address (http or https):")
        if ok and url.strip():
            self._write([*self._sources(), {"url": url.strip()}])

    def add_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Add a source file", "", SOURCE_FILTER)
        if path:
            self.add_files([Path(path)])

    def add_files(self, paths: list[Path]) -> None:
        """Add files as sources (absolute: the run's working folder differs)."""
        new = [{"file": str(Path(p).resolve())} for p in paths
               if Path(p).is_file() and Path(p).suffix.lower() in SOURCE_SUFFIXES]  # fmt: skip
        if new:
            self._write([*self._sources(), *new])

    def add_text(self) -> None:
        text, ok = QInputDialog.getMultiLineText(self, "Paste source text", "Text:")
        if ok and text.strip():
            self._write([*self._sources(), {"text": text}])

    def refresh(self) -> None:
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:  # hide now: deletion waits for the event loop
                w.hide()
                w.deleteLater()
        for i, s in enumerate(self._sources()):
            kind = "auto" if isinstance(s, str) else next(
                (k for k in ("url", "file", "text") if s.get(k)), "text")  # fmt: skip
            value = s if isinstance(s, str) else str(s.get(kind, ""))
            shown = value if kind != "text" else value[:140].replace("\n", " ") + "…"
            row = QFrame()
            row.setObjectName("row")
            h = QHBoxLayout(row)
            h.setContentsMargins(3 * SPACE, SPACE, SPACE, SPACE)
            icon = tool_button(SOURCE_ICONS.get(kind, "ph.file-text"), kind)
            icon.setEnabled(False)
            text = label(shown, wrap=False)
            text.setToolTip(value[:2000])
            rm = tool_button("ph.x", "Remove this source")
            rm.clicked.connect(lambda _=False, i=i: self._write(
                [x for k, x in enumerate(self._sources()) if k != i]))  # fmt: skip
            rm.setEnabled(self._editable)
            h.addWidget(icon)
            h.addWidget(text, 1)
            h.addWidget(rm)
            self.rows.addWidget(row)

    def set_editable(self, on: bool) -> None:
        self._editable = on
        for b in self.buttons:
            b.setEnabled(on)
        self.refresh()


@register
class IdeaPage(Page):
    page_id = "idea"
    title = "Pick a topic"
    subtitle = "What the practice material is about."
    icon = "ph.lightbulb"
    step, order, editing = 1, 10, True
    tips = """**Say what it's about.** One or two sentences are enough, e.g. *cross-examination
of a fire investigator about a warehouse fire*. The rest of this page is optional.

**Stuck for a topic?** *Surprise me* fills in a ready-made one (mostly funny, unusual cases,
now and then a classic); press it again for another. *Browse ideas* lists all of them, about
200, with search. Edit → Undo brings back what you had.

**Words** you add must appear (any form counts: *testify* also matches *testified*,
*testimony*) or must never appear. Use them to drill terms or briefs you're working on.
Scripts are checked for them, and Review script shows where each one is.

**Source material**: the writer draws on a web page, a file, or pasted text, in its own
words. You can also drag a file (PDF, Word, text) onto this page.

**Next**: step 2, Write script, chooses how many scripts and writes them; step 4, Pick
voices & speed, chooses which scripts to record and how fast."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        src = "page:idea"
        self.src = src

        # the idea
        self.idea = FieldEditor(Job, "idea", multiline=True, parent=self)
        self.idea.widget.setMinimumHeight(96)
        self.idea.widget.setPlaceholderText(
            "e.g. Cross-examination of a fire investigator about a warehouse fire"
        )
        self.guidance = FieldEditor(Job, "guidance", multiline=True, parent=self)
        self.guidance.widget.setMinimumHeight(72)
        self.guidance.widget.setPlaceholderText("Tone, setting, things to include or avoid")
        for key, ed in (("idea", self.idea), ("guidance", self.guidance)):
            ed.changed.connect(lambda v, k=key: self.state.set((k,), v, src))
        scenario = Card("What it's about", "A sentence or two. The writer invents the people, "
                        "the case, and the story from it.")  # fmt: skip
        scenario.body.addWidget(self.idea.widget)
        self.surprise, self.browse = surprise_button(), browse_button()
        self.surprise.clicked.connect(self.surprise_me)
        self.browse.clicked.connect(self.browse_ideas)
        self.from_library = label("", "caption")
        self.from_library.hide()
        scenario.body.addLayout(hbox(self.surprise, self.browse, None))
        scenario.body.addWidget(self.from_library)
        g = QWidget()
        gl = QVBoxLayout(g)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.addWidget(self.guidance.widget)
        scenario.body.addWidget(Expander("More guidance for the writer (optional)", g))

        # words
        self.include = ChipInput(state, ("include",), True, "Add a required word, press Enter",
                                 src)  # fmt: skip
        self.exclude = ChipInput(state, ("exclude",), False, "Add a word to avoid, press Enter",
                                 src)  # fmt: skip
        words = Card("Words", "Optional. Words every script must use, or must never use. "
                     "Every form counts: “testify” also matches “testified” and "
                     "“testimony”.")  # fmt: skip
        grid = QGridLayout()
        grid.setHorizontalSpacing(6 * SPACE)
        must, avoid = label("Must include", "label"), label("Must avoid", "label")
        must.setToolTip(
            rich_tip(
                "Each word here appears in every script, at least as many times as its chip "
                "says. Good for drilling terms. Hover a word to see the forms that count."
            )
        )
        avoid.setToolTip(
            rich_tip(
                "No form of these words appears in any script, even inside a hyphenated word: "
                "avoiding “knife” also rules out “knife-wielding”. A script that has one isn't "
                "recorded until it's fixed."
            )
        )
        grid.addWidget(must, 0, 0)
        grid.addWidget(avoid, 0, 1)
        grid.addWidget(self.include, 1, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.exclude, 1, 1, Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        words.body.addLayout(grid)
        self.include.partner, self.exclude.partner = self.exclude, self.include
        self.conflict = Banner("", "danger")
        self.conflict.hide()
        words.body.addWidget(self.conflict)
        self.crowded = Banner("", "warn")
        self.crowded.hide()
        words.body.addWidget(self.crowded)
        for chips in (self.include, self.exclude):
            chips.checked.connect(self._check_conflicts)

        # sources
        self.sources = SourcesEditor(state, src)
        self.setAcceptDrops(True)  # files dropped anywhere on the page become sources
        self.mode_inspired = QRadioButton("Use it as inspiration")
        self.mode_retell = QRadioButton("Retell it closely")
        self.mode_group = QButtonGroup(self)
        for i, rb in enumerate((self.mode_inspired, self.mode_retell)):
            self.mode_group.addButton(rb, i)
        self.mode_group.idClicked.connect(lambda i: self.state.set(
            ("source_mode",), ("inspired", "reimagine")[i], src))  # fmt: skip
        self.mode_inspired.setToolTip(
            rich_tip(
                "The writer borrows the subject, facts, and vocabulary of your sources and invents "
                "a new story around them."
            )
        )
        self.mode_retell.setToolTip(
            rich_tip(
                "The writer retells the sources' events and arguments in order, in its own words "
                "(it never copies 12 or more words in a row)."
            )
        )
        self.keep_names = QCheckBox("Keep people’s real names from the sources")
        self.keep_names.setToolTip(
            rich_tip(
                "Off (recommended): everyone gets an invented name. On: people named in the "
                "sources keep their names; anyone the writer adds is still invented."
            )
        )
        self.keep_names.toggled.connect(lambda v: self.state.set(("keep_names",), v, src))
        sources = Card("Source material", "Optional. An article, a transcript, or notes. The "
                       "writer draws on it in its own words and never copies long "
                       "passages.")  # fmt: skip
        sources.body.addWidget(self.sources)
        sources.body.addLayout(hbox(self.mode_inspired, self.mode_retell, self.keep_names, None))
        sources.body.addLayout(hbox(LearnMore(
            state, "ai#How the writer uses sources", "How the writer uses sources",
            "What is sent to the writer, what it does with it, and what to check. Opens Help.",
        ), None))  # fmt: skip

        nxt = button("Next: write the scripts", "primary", "ph.arrow-right")
        nxt.clicked.connect(lambda: self.state.navigate.emit("scripts"))
        for w in (scenario, words, sources):
            self.content.addWidget(w)
        self.content.addLayout(hbox(None, nxt))

        state.job_changed.connect(self._on_job_changed)
        state.job_reset.connect(self._job_reset)
        self._on_job_changed("")

    def _job_reset(self) -> None:
        """A new or opened job: the last job's warnings don't apply to it."""
        self.crowded.hide()
        self.conflict.hide()
        self._words = None  # check the new job's words even if they're the same
        self._on_job_changed("")

    # --- ready-made ideas ----------------------------------------------------------------
    def surprise_me(self) -> None:
        """A random ready-made idea, of a kind this job writes; Edit → Undo brings back the
        last one."""
        from steno_dictation.generate.inspirations import random_pick

        current = str(self.state.get("idea") or "")
        self.use_idea(random_pick(categories=job_categories(self.state), avoid=current).idea)

    def browse_ideas(self) -> None:
        dlg = IdeasDialog(job_categories(self.state), self)
        picked = dlg.exec() == IdeasDialog.DialogCode.Accepted
        dlg.deleteLater()  # it would stay with the page: one more at every click
        if picked and dlg.chosen is not None:
            self.use_idea(dlg.chosen.idea)

    def use_idea(self, text: str) -> None:
        """Replace the idea (one undo step of its own: Edit → Undo puts the old one back)."""
        self.state.end_step()
        self.state.set(("idea",), text, "inspire")  # not this page's source: the box updates
        self.state.end_step()  # typing next is a step of its own too

    def _show_library_idea(self) -> None:
        from steno_dictation.generate.inspirations import by_idea

        pick = by_idea(str(self.state.get("idea") or ""))
        if pick:
            self.from_library.setText(f"Ready-made idea: {pick.title}. Edit it as you like; "
                                      "Edit → Undo brings back what was there.")  # fmt: skip
        self.from_library.setVisible(pick is not None)

    def _on_job_changed(self, source: str) -> None:
        self._show_library_idea()
        self._check_crowded()  # counts change here; lengths on Write
        words = repr((self.state.get("include"), self.state.get("exclude")))
        if words != getattr(self, "_words", None):
            self._words = words
            if not (self.state.get("include") and self.state.get("exclude")):
                self.conflict.hide()  # nothing to conflict: no WordNet lookup
            elif source != self.src:  # changed elsewhere (Undo, Open, New): check them again
                self._check_conflicts()
        if source == self.src:
            return
        for key, ed in (("idea", self.idea), ("guidance", self.guidance)):
            ed.set_value(self.state.get(key))
        for w in (self.include, self.exclude, self.sources):
            w.refresh()
        mode = self.state.get("source_mode") or "inspired"
        (self.mode_retell if mode == "reimagine" else self.mode_inspired).setChecked(True)
        self.keep_names.blockSignals(True)
        self.keep_names.setChecked(bool(self.state.get("keep_names")))
        self.keep_names.blockSignals(False)

    # --- word conflicts ------------------------------------------------------------------------
    def _check_crowded(self) -> None:
        """Warn when the shortest script can't take all the required uses well (they still get
        in: the writer adds lines, so some sound forced and the script runs long)."""
        from steno_dictation.jobs import JobError, script_targets
        from steno_dictation.vocab.check import use_budget

        try:
            job = self.state.parsed()
        except JobError:
            return  # the run bar shows what's wrong; keep the last verdict
        uses = sum(k.min for k in job.include)
        words = min(script_targets(job), default=0)
        if not words or uses <= use_budget(words):
            self.crowded.hide()
            return
        self.crowded.set_text(
            f"That's {uses} required uses in a script of about {words:,.0f} words. Past about "
            f"{use_budget(words)}, some lines sound forced and the script runs longer than "
            "planned. Use fewer words or fewer times each, or a longer script (step 2, Write "
            "script)."
        )

    def _check_conflicts(self) -> None:
        from steno_dictation.gui.background import run_in_background
        from steno_dictation.gui.script_viewer import job_rules
        from steno_dictation.vocab.check import conflicts

        rules = job_rules(self.state)  # with the forms unchecked, like the run checks them
        inc, exc = [r for r in rules if not r.exclude], [r for r in rules if r.exclude]
        words = self._word_rules()

        def show(pairs, error):
            if self._word_rules() == words:  # not for words changed, or a job opened, since
                self._show_conflicts(pairs, error)

        run_in_background(lambda: conflicts(inc, exc), show)

    def _word_rules(self) -> list:
        """What decides whether the words clash (not how often one must appear)."""
        from steno_dictation.gui.script_viewer import job_rules

        return [(r.term, r.exclude, r.removed_forms) for r in job_rules(self.state)]

    def _show_conflicts(self, pairs, error) -> None:
        if error is not None or not pairs:
            self.conflict.hide()
            return
        from steno_dictation.vocab.check import conflict_message

        message = conflict_message(pairs)
        self.conflict.set_text(message + " Nothing can be made until you do.")

    def editors(self):
        return [self.idea.widget, self.surprise, self.browse, self.guidance.widget, self.include,
                self.exclude, self.sources, self.mode_inspired, self.mode_retell,
                self.keep_names]  # fmt: skip

    def done(self) -> bool:
        return bool(str(self.state.get("idea") or "").strip() or self.state.get("sources"))

    # --- drop files on the page to add them as sources -----------------------------------
    @staticmethod
    def _dropped(event) -> list[Path]:
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        return [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]

    def dragEnterEvent(self, event) -> None:
        if not self.state.locked and self._dropped(event):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if not self.state.locked:
            self.sources.add_files(self._dropped(event))
            event.acceptProposedAction()
