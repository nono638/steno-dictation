"""Script viewer: read a script, and edit it while no run is active. Used in Review script
and in pop-out compare panels (docks), so two drafts can be read side by side. The job's
words to include and avoid are highlighted, and a line says where each one is (or that it's
missing: a recording won't start from a script that breaks the word rules)."""

import json
from pathlib import Path

import shiboken6
from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget

from steno_dictation import layout
from steno_dictation.grading.files import decode_text
from steno_dictation.gui.theme import SPACE, THEME, polish
from steno_dictation.gui.widgets import Banner, FolderLink, button, hbox, label
from steno_dictation.jobs import LLM_NOTICE


def script_meta(path: Path) -> dict:
    meta = layout.script_meta(path)
    if not meta.exists():
        return {}
    try:
        return json.loads(meta.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def read_script(path: Path) -> str:
    """The script's text, whichever Windows program saved it (an opened file may not be
    UTF-8), with the line endings the editor uses."""
    text = decode_text(path.read_bytes())
    return text.replace("\r\n", "\n").replace("\r", "\n")


def meta_line(m: dict) -> str:
    bits = [m.get("llm"),
            f"variety {m['temperature']:g}" if "temperature" in m else None,
            f"{m['words']:,.0f} words" if isinstance(m.get("words"), (int, float))
            else None]  # fmt: skip
    return " · ".join(b for b in bits if b)


def job_rules(state) -> tuple:
    """The job's words to include and avoid (as typed in step 1, Pick a topic), as keyword rules."""
    from steno_dictation.vocab import KeywordRule
    from steno_dictation.vocab.check import MAX_USES, USES

    def specs(kind):
        return [k for k in state.get(kind) or [] if isinstance(k, dict) and k.get("term")]

    return tuple(
        [KeywordRule(k["term"], min(int(k.get("min") or USES), MAX_USES), False,
                     tuple(k.get("removed") or ()))
         for k in specs("include")]
        + [KeywordRule(k["term"], 1, True, tuple(k.get("removed") or ())) for k in specs("exclude")]
    )  # fmt: skip


def words_report(text: str, families: list) -> tuple[str, bool]:
    """One line about the word rules in ``text``: where each word is, or what's wrong.
    Returns (html, ok). ``families``: [(KeywordRule, WordFamily)]."""
    import html

    def lines_of(spans):
        nums = sorted({text.count("\n", 0, a) + 1 for a, _ in spans})
        shown = ", ".join(map(str, nums[:4])) + (", …" if len(nums) > 4 else "")
        return f"line{'s' * (len(nums) > 1)} {shown}"

    good, bad = [], []
    for rule, fam in families:
        spans = fam.spans(text)
        term = html.escape(rule.term)
        if rule.exclude:
            if spans:
                bad.append(f"<b>{term}</b> must be avoided ({lines_of(spans)})")
        elif len(spans) >= rule.min_count:
            good.append(f"✓ {term} ({lines_of(spans)})")
        elif spans:
            bad.append(f"<b>{term}</b> needs {rule.min_count}, has {len(spans)} "
                       f"({lines_of(spans)})")  # fmt: skip
        else:
            bad.append(f"<b>{term}</b> is missing")
    if bad:
        return ("⚠ " + "; ".join(bad) + ". Recordings won't start until it's fixed: edit the "
                "script, or change the words in step 1, Pick a topic." + (" · " + " · ".join(good)
                                                          if good else ""), False)  # fmt: skip
    return ("Required words: " + " · ".join(good) if good else "None of the words to avoid appear.",
            True)  # fmt: skip


class WordHighlighter(QSyntaxHighlighter):
    """Marks the required words (green) and forbidden ones (red) in the script."""

    def __init__(self, document):
        super().__init__(document)
        self.families: list = []

    def highlightBlock(self, text: str) -> None:  # noqa: N802 (Qt override)
        for rule, fam in self.families:
            fmt = QTextCharFormat()
            tone = "danger" if rule.exclude else "success"
            fmt.setBackground(QColor(THEME.color(f"{tone}_soft")))
            fmt.setForeground(QColor(THEME.color(tone)))
            fmt.setFontWeight(QFont.Weight.Bold)
            for a, b in fam.spans(text):
                self.setFormat(a, b - a, fmt)


class ScriptViewer(QWidget):
    saved = Signal()

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.path: Path | None = None
        self._disk = ""  # the script as its file has it
        self._shown = ""  # the same as the editor gives it back (no-break spaces become spaces)
        self._locked = state.locked
        self.title = label("", "h2")
        self.meta = label("", "caption", selectable=True)
        self.meta.setToolTip(
            "<qt>Which writer wrote this script, how adventurous it was told to be (variety: "
            "low is conventional, high is more varied), and how long the script is.</qt>"
        )
        self.words = label("", "caption")
        self.words.hide()
        self._rules: tuple | None = None
        self._words_timer = QTimer(self, singleShot=True, interval=300)
        self._words_timer.timeout.connect(self._check_words)
        self.notice = Banner(f"<b>AI-written.</b> {LLM_NOTICE}", "warn")
        self.text = QPlainTextEdit()
        self.text.setObjectName("script")
        self.text.textChanged.connect(self._update)
        self.text.textChanged.connect(self._words_timer.start)
        self.highlighter = WordHighlighter(self.text.document())
        self.status = label("", "caption", wrap=False)
        self.revert_btn = button("Revert", "ghost", "ph.arrow-counter-clockwise",
                                 "Undo your edits: go back to the saved script.")  # fmt: skip
        self.save_btn = button("Save", None, "ph.check", "Save your edits. Recordings are "
                               "made from the saved script.")  # fmt: skip
        self.revert_btn.clicked.connect(self.reload)
        self.save_btn.clicked.connect(self.save)
        self.where = FolderLink("In")  # the script's folder
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2 * SPACE)
        lay.addWidget(self.title)
        lay.addWidget(self.meta)
        lay.addWidget(self.words)
        lay.addWidget(self.notice)
        lay.addWidget(self.text, 1)
        lay.addLayout(hbox(self.status, self.where, self.revert_btn, self.save_btn))
        state.scripts_changed.connect(self._disk_maybe_changed)
        state.locked_changed.connect(self.set_locked)
        state.job_changed.connect(self._rules_maybe_changed)
        THEME.changed.connect(self.highlighter.rehighlight)
        self.reload()  # set_path(None) would do nothing: no script is shown yet
        self._rules_maybe_changed()

    @property
    def modified(self) -> bool:
        return self.path is not None and self.text.toPlainText() != self._shown

    def set_path(self, path: Path | None, quiet: bool = False) -> bool:
        """Show another script. Returns False if the user kept unsaved edits instead, or its
        file can't be read (the problem is shown unless ``quiet``)."""
        if path == self.path:
            return True
        if self.modified and not self._ask(
            "Unsaved changes", f"Discard your changes to {self.path.parent.name}?"
        ):
            return False
        return self._show(Path(path) if path else None, quiet)

    def _ask(self, title: str, text: str) -> bool:
        """A yes or no question about the script shown. While it's open another job may open:
        this viewer may be gone then, or show another script, and Yes wasn't about that. The
        question belongs to the main window: a window that's deleted takes its open question
        along, which crashes the program. No is what Enter or Space picks: Yes loses a text."""
        window, path = self, self.path
        while window.parentWidget() is not None:  # (a floating panel's own is the main window)
            window = window.parentWidget()
        sb = QMessageBox.StandardButton
        yes = QMessageBox.question(window, title, text, sb.Yes | sb.No, sb.No) == sb.Yes
        return yes and shiboken6.isValid(self) and self.path == path

    def reload(self) -> None:
        self._show(self.path)

    def _show(self, path: Path | None, quiet: bool = False) -> bool:
        """Show the script at ``path`` as its file has it. If the file can't be read (another
        program has it locked), what's shown stays, name and text together."""
        disk, m = "", {}
        if path and path.exists():
            try:
                disk = read_script(path)
            except OSError as e:
                if not quiet:
                    from steno_dictation.gui.problems import show_problem

                    show_problem(self, "Can't read the script", e)
                return False
            m = script_meta(path)
        self.path, self._disk = path, disk
        name = self.path.parent.name if self.path else ""
        self.title.setText(f"{name}: {m['caption']}" if m.get("caption") else name)
        self.meta.setText(meta_line(m))
        self.meta.setVisible(bool(m))
        self.notice.setVisible(bool(m.get("llm")) or (self.path is not None and bool(
            {layout.SCRIPTS, layout.EARLIER} & set(self.path.parts))))  # fmt: skip
        self.where.setVisible(self.path is not None)
        if self.path is not None:
            made = (self.path.parent / layout.MADE_FROM).exists()
            self.where.set_path(self.path.parent, f"This script ({self.path.name})"
                                + (", what it was written from (made-from.yaml), and everything "
                                   "the writer was sent and wrote back (writer-log.json)"
                                   if made else "")
                                + ".")  # fmt: skip
        self.text.blockSignals(True)
        self.text.setPlainText(self._disk)
        self._shown = self.text.toPlainText()
        self.text.blockSignals(False)
        # an empty script file shows as empty, not as "pick one"
        self.text.setPlaceholderText("Pick a script on the left." if self.path is None else "")
        self._update()
        self._check_words()
        return True

    def _disk_maybe_changed(self) -> None:
        if not self.path or self.modified:
            return
        try:
            now = read_script(self.path) if self.path.exists() else ""
        except OSError:
            return
        if now != self._disk:  # rewritten by a run or another viewer
            self._show(self.path, quiet=True)

    def save(self) -> bool:
        """True once the edits are on disk; False if there was nothing to save there, the
        user kept the version on disk, or writing failed (the problem is shown)."""
        if not self.path or self._locked:
            return False
        from steno_dictation.fileio import atomic_write_text
        from steno_dictation.gui.problems import show_problem

        try:
            self.state.check_can_save()  # the jobs folder is being moved
            on_disk = read_script(self.path) if self.path.exists() else ""
            if on_disk != self._disk and not self._ask(
                "The script changed",
                "This script's file changed since you opened it. Replace it with your version?",
            ):
                return False
            atomic_write_text(self.path, self.text.toPlainText())
        except OSError as e:
            show_problem(self, "Can't save the script", e)
            return False
        self._disk = self._shown = self.text.toPlainText()
        self._update()
        self.saved.emit()
        self.state.scripts_changed.emit()  # other viewers showing it reload
        return True

    def _update(self) -> None:
        self.text.setReadOnly(self._locked or self.path is None)
        self.save_btn.setEnabled(self.path is not None and not self._locked and self.modified)
        self.revert_btn.setEnabled(self.modified)
        if self._locked:
            self.status.setText("Can't be edited while scripts or recordings are being made.")
        elif self.modified:
            self.status.setText("Edited, not saved yet.")
        else:
            self.status.setText("")

    def set_locked(self, locked: bool) -> None:
        self._locked = locked  # a run reads scripts from disk: no edits while it is active
        self._update()

    # --- words to include and avoid ---------------------------------------------------------
    def _rules_maybe_changed(self, *_) -> None:
        rules = job_rules(self.state)
        if rules == self._rules:
            return
        self._rules = rules
        if not rules:
            self._got_families([], None, rules)
            return
        from steno_dictation.gui.background import run_in_background

        # word families come from the dictionary (slow the first time): look them up off the
        # GUI thread
        run_in_background(lambda: [(r, r.family()) for r in rules],
                          lambda fams, err: self._got_families(fams, err, rules))  # fmt: skip

    def _got_families(self, families, error, rules) -> None:
        if rules != self._rules:
            return  # the words changed again meanwhile
        self.highlighter.families = families if error is None else []
        self.highlighter.rehighlight()
        self._check_words()

    def _check_words(self) -> None:
        fams = self.highlighter.families
        if not fams or self.path is None:
            self.words.hide()
            return
        text, ok = words_report(self.text.toPlainText(), fams)
        self.words.setText(text)
        polish(self.words, tone="success" if ok else "danger")
        self.words.show()
