"""Reusable building blocks. Pages are assembled from these, so the app looks consistent and a
new page needs no styling of its own: cards, headers, banners, expanders, keyword chips, a
row-based record editor, sparklines.
"""

import html
import re
import sys
from collections import deque
from pathlib import Path, PureWindowsPath

import shiboken6
from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIntValidator, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from steno_dictation._paths import PROJECT_ROOT
from steno_dictation.gui.forms import FieldEditor, rich_tip
from steno_dictation.gui.theme import SPACE, THEME, polish
from steno_dictation.vocab.check import MAX_USES, USES


def commit_typing_in(widget: QWidget) -> None:
    """A field inside ``widget`` that saves when focus leaves it: save it now, before rows are
    removed or added (afterwards its row number would point at another record)."""
    focused = QApplication.focusWidget()
    if focused is not None and widget.isAncestorOf(focused):
        focused.clearFocus()


def label(text: str = "", role: str | None = None, wrap: bool = True, tone: str | None = None,
          selectable: bool = False) -> QLabel:  # fmt: skip
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    if role:
        lab.setProperty("role", role)
    if tone:
        lab.setProperty("tone", tone)
    if selectable:
        lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


def button(text: str, variant: str | None = None, icon: str | None = None,
           tip: str = "") -> QPushButton:  # fmt: skip
    b = QPushButton(text)
    if variant:
        b.setProperty("variant", variant)
    if icon:
        role = ("on_accent" if variant in ("primary", "danger", "hero") else
                "accent" if variant == "update" else "text2")  # fmt: skip
        THEME.bind_icon(b, icon, role)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def tool_button(icon: str, tip: str, variant: str = "ghost") -> QToolButton:
    b = QToolButton()
    b.setProperty("variant", variant)
    THEME.bind_icon(b, icon, "text2")
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class MoreOptions(QToolButton):
    """A section's "More options" switch (2026-11-03; it replaced the app-wide Advanced mode,
    which changed three pages from one menu item). It sits on the section whose expert
    settings it shows. Each section remembers it in ``state.settings["more_options"]``; until
    then it's open only if Advanced mode was on."""

    def __init__(self, state, key: str, tip: str, parent=None):
        super().__init__(parent)
        self.state, self.key = state, key
        self.setText("More options")
        self.setCheckable(True)
        self.setProperty("variant", "ghost")
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(rich_tip(tip))
        saved = state.settings.get("more_options") or {}
        self.setChecked(bool(saved.get(key, state.settings.get("advanced", False))))
        self.toggled.connect(self._toggled)
        THEME.changed.connect(self._icon)
        self._icon()

    def _toggled(self, on: bool) -> None:
        saved = self.state.settings.get("more_options")
        if not isinstance(saved, dict):
            saved = self.state.settings["more_options"] = {}
        saved[self.key] = bool(on)
        self._icon()

    def _icon(self, *_) -> None:
        self.setIcon(THEME.icon("ph.caret-down" if self.isChecked() else "ph.caret-right",
                                "text2"))  # fmt: skip


def hbox(*widgets, spacing: int = 2 * SPACE, stretch_at: int | None = None) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for i, w in enumerate(widgets):
        if i == stretch_at:
            lay.addStretch(1)
        if isinstance(w, QLayout):
            lay.addLayout(w)
        elif w is None:
            lay.addStretch(1)
        else:
            lay.addWidget(w)
    if stretch_at is not None and stretch_at >= len(widgets):
        lay.addStretch(1)
    return lay


def reveal(path) -> None:
    """Show a folder (or file) in File Explorer. A folder that doesn't exist yet (nothing has
    been saved there) opens its nearest existing parent."""
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


def short_path(path) -> str:
    """A path as people can find it: from the project folder (``outputs\\jobs\\...``) when
    it's inside it, else in full."""
    p = Path(path)
    try:
        p = p.relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    return str(PureWindowsPath(p)) if sys.platform == "win32" else str(p)


class FolderLink(QWidget):
    """Where files are saved: a caption and the folder as a link that opens it in File
    Explorer (requested 2026-10-23: "it should be clearer in the GUI where the files are
    being saved")."""

    def __init__(self, caption: str = "Saved in", stacked: bool = False, parent=None):
        """``stacked``: the caption above the link (narrow places), not beside it."""
        super().__init__(parent)
        self.path = None
        self.full = ""  # the whole path as shown; the link shortens it in the middle to fit
        self.stacked = stacked
        # takes the width it's given (never widens a sidebar or a row); text fits in _fit
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self) if stacked else QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0 if stacked else SPACE)
        self.caption = label(caption, "caption", wrap=False)
        self.link = button("", "link", "ph.folder-open")
        self.link.clicked.connect(self.open)
        lay.addWidget(self.caption)
        lay.addWidget(self.link, 0, Qt.AlignmentFlag.AlignLeft)
        if not stacked:
            lay.addStretch(1)

    def set_path(self, path, tip: str = "") -> None:
        self.path = Path(path)
        self.full = short_path(self.path)
        state = "" if self.path.exists() else " (made by the first run)"
        # plain text in, so each part is escaped; the line break between them stays markup
        where = html.escape(f"Open in File Explorer: {self.path}{state}")
        self.link.setToolTip(f"<qt>{html.escape(tip)}{'<br><br>' if tip else ''}{where}</qt>")
        self._fit()

    def _fit(self) -> None:
        fm = self.link.fontMetrics()
        self.link.setText(self.full)
        overhead = self.link.sizeHint().width() - fm.horizontalAdvance(self.full)
        room = self.width() - (0 if self.stacked else self.caption.sizeHint().width()
                               + self.layout().spacing())  # fmt: skip
        text = fm.elidedText(self.full, Qt.TextElideMode.ElideMiddle, max(40, room - overhead))
        self.link.setText(text)
        self.link.setFixedWidth(overhead + fm.horizontalAdvance(text))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def open(self) -> None:
        if self.path is not None:
            reveal(self.path)


class Card(QFrame):
    """A titled surface. Add content to ``card.body``."""

    def __init__(self, title: str = "", subtitle: str = "", action: QWidget | None = None,
                 parent=None):  # fmt: skip
        super().__init__(parent)
        self.setObjectName("card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(5 * SPACE, 4 * SPACE, 5 * SPACE, 5 * SPACE)
        outer.setSpacing(3 * SPACE)
        if title or action:
            head = QHBoxLayout()
            head.setSpacing(2 * SPACE)
            text = QVBoxLayout()
            text.setSpacing(SPACE)
            if title:
                text.addWidget(label(title, "h2"))
            if subtitle:
                self.subtitle = label(subtitle, "caption")
                text.addWidget(self.subtitle)
            head.addLayout(text, 1)
            if action:
                head.addWidget(action, 0, Qt.AlignmentFlag.AlignTop)
            outer.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(3 * SPACE)
        outer.addLayout(self.body)


class Banner(QFrame):
    """A one-line notice: tone warn / info / danger."""

    ICONS = {"warn": "ph.warning", "info": "ph.info", "danger": "ph.warning-circle"}
    ROLES = {"warn": "warn_text", "info": "accent", "danger": "danger"}

    def __init__(self, text: str = "", tone: str = "info", parent=None):
        super().__init__(parent)
        self.setObjectName("banner")
        self.setProperty("tone", tone)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3 * SPACE, 2 * SPACE, 3 * SPACE, 2 * SPACE)
        lay.setSpacing(2 * SPACE)
        self.icon = QToolButton()
        self.icon.setStyleSheet("border: none; background: transparent; padding: 0;")
        self.icon.setIconSize(QSize(18, 18))
        THEME.bind_icon(self.icon, self.ICONS[tone], self.ROLES[tone])
        self.text = label(text)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setOpenExternalLinks(True)
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.text, 1)

    def set_text(self, text: str) -> None:
        self.text.setText(text)
        self.setVisible(bool(text))


class Missing(Banner):
    """Something this step needs isn't there (2026-11-21): what, why, a button that goes where
    it's fixed (Set up or Settings), and Learn more. Hidden while nothing is missing.
    ``show_need(service.missing.Need | None)``."""

    def __init__(self, state, parent=None):
        super().__init__("", "warn", parent)
        from steno_dictation.gui.learn import LearnMore

        self.state = state
        self.where = "setup"
        self.go = button("", "primary")
        self.go.clicked.connect(self._go)
        self.layout().addWidget(self.go, 0, Qt.AlignmentFlag.AlignVCenter)
        self.layout().addWidget(
            LearnMore(
                state,
                "start#What Set up downloads",
                "Learn more",
                "What each download is for, and how big it is. Opens Help.",
            ),  # fmt: skip
            0,
            Qt.AlignmentFlag.AlignVCenter,
        )
        self.hide()

    def show_need(self, need) -> None:
        if need is None:
            self.hide()
            return
        self.where = need.where
        self.go.setText(need.button)
        self.set_text(need.text)

    def _go(self) -> None:
        self.state.navigate.emit(self.where)


class Expander(QWidget):
    """A section that opens on demand (progressive disclosure for rarely needed settings)."""

    toggled = Signal(bool)

    def __init__(self, title: str, content: QWidget, opened: bool = False, parent=None):
        super().__init__(parent)
        self.head = QPushButton(title)
        self.head.setProperty("variant", "ghost")
        self.head.setCheckable(True)
        self.head.setStyleSheet("text-align: left; padding-left: 0;")
        self.head.setCursor(Qt.CursorShape.PointingHandCursor)
        self.content = content
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2 * SPACE)
        lay.addWidget(self.head, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(content)
        self.head.toggled.connect(self._set)
        THEME.changed.connect(self._icon)
        self.head.setChecked(opened)
        self._set(opened)

    def _set(self, opened: bool) -> None:
        self.content.setVisible(opened)
        self._icon()
        self.toggled.emit(opened)

    def _icon(self) -> None:
        opened = self.head.isChecked()
        self.head.setIcon(THEME.icon("ph.caret-down" if opened else "ph.caret-right"))


class FlowLayout(QLayout):
    """Lays items out left to right, wrapping like text (Qt's flow layout example)."""

    def __init__(self, parent=None, spacing: int = 2 * SPACE):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):  # noqa: N802 (Qt naming)
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self._layout(QRect(0, 0, width, 0), dry=True)

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        self._layout(rect, dry=False)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        return size

    def _layout(self, rect: QRect, dry: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() and line > 0:
                x, y, line = rect.x(), y + line + self._spacing, 0
            if not dry:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


class CountValidator(QIntValidator):
    """Left blank, or with a number that isn't allowed, the box goes back to ``saved()``: the
    job keeps that one, so the box mustn't show another."""

    def __init__(self, saved, box: QLineEdit):
        super().__init__(1, MAX_USES, box)
        self._saved = saved

    def fixup(self, _text: str) -> str:
        return self._saved()


class ChipInput(QWidget):
    """Words as removable chips. Type and press Enter to add. With ``counts``, each chip has an
    "at least N times" count (required words).

    Checks (requested 2026-10-22): the format at once (letters only, a short phrase), no
    duplicates, not already in the other list (``partner``); then, in the background, the
    dictionary: a word it doesn't know gets a yellow chip and an explanation, and every chip's
    hover text lists the forms that count."""

    checked = Signal()  # dictionary results arrived (the page re-checks conflicts)

    def __init__(self, state, path: tuple, counts: bool, placeholder: str, source: str,
                 parent=None):  # fmt: skip
        super().__init__(parent)
        self.state, self.path, self.counts, self.source = state, path, counts, source
        self.partner: ChipInput | None = None
        self.results: dict[str, object] = {}  # term -> vocab.check.TermCheck (None: pending)
        self._checking = False
        self._looked_up: list[str] = []  # the words when the running lookup started
        self._failed_on: list[str] | None = None  # the words a lookup last failed on
        self._shown: list[tuple[str, QFrame]] = []  # (term, chip)
        self.entry = QLineEdit(placeholderText=placeholder)
        self.entry.returnPressed.connect(self._add)
        self.entry.textEdited.connect(lambda _: self.problem.hide())
        self.entry.setToolTip(rich_tip(
            "Type a word or a short phrase (up to 4 words) and press Enter. Every form of a "
            "word counts: “testify” also matches “testified” and “testimony”. Capitalized "
            "words are treated as names and must match exactly."))  # fmt: skip
        self.problem = label("", "caption", tone="danger")
        self.problem.hide()
        self.chips = QWidget()
        self.flow = FlowLayout(self.chips)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2 * SPACE)
        lay.addWidget(self.entry)
        lay.addWidget(self.problem)
        lay.addWidget(self.chips)
        self._editable = True
        self.refresh()

    def terms(self) -> list[str]:
        return [i.get("term", "") for i in self._items()]

    def _items(self) -> list[dict]:
        out = []
        for x in self.state.get(*self.path) or []:
            out.append({"term": x} if isinstance(x, str) else dict(x))
        return out

    def _write(self, items: list[dict]) -> None:
        self.state.set(self.path, items, self.source)
        self.refresh()

    def _say(self, message: str) -> None:
        self.problem.setText(message)
        self.problem.show()

    def _add(self) -> None:
        from steno_dictation.vocab.check import check_format

        term = " ".join(self.entry.text().split())
        if not term:
            return
        problem = check_format(term)
        if problem:
            self._say(problem)
            return
        items = self._items()
        if any(i.get("term", "").lower() == term.lower() for i in items):
            self._say(f"“{term}” is already in this list.")
            return
        if self.partner and term.lower() in (t.lower() for t in self.partner.terms()):
            other = "Must avoid" if self.counts else "Must include"
            self._say(f"“{term}” is already under {other}; a word can't be both.")
            return
        items.append({"term": term, "min": USES} if self.counts else {"term": term})
        self._write(items)
        self.entry.clear()
        self.problem.hide()

    def _remove(self, index: int) -> None:
        commit_typing_in(self)  # a count still being typed goes to its own word first
        items = self._items()
        if index < len(items):
            items.pop(index)
            self._write(items)
            self.checked.emit()

    def _count(self, index: int) -> str:
        items = self._items()
        item = items[index] if index < len(items) else {}  # gone: an Undo, say
        return str(min(int(item.get("min") or USES), MAX_USES))

    def _set_min(self, index: int, value: int) -> None:
        items = self._items()
        if index < len(items):
            items[index]["min"] = value
            self.state.set(self.path, items, self.source)

    def _check_pending(self) -> None:
        """Look up every unchecked word in one background job (the dictionary takes ~3 s to
        load the first time; one job at a time keeps that load off several threads)."""
        from steno_dictation.gui.background import run_in_background
        from steno_dictation.vocab.check import check_term

        todo = [t for t, r in self.results.items() if r is None]
        if not todo or self._checking or self.terms() == self._failed_on:
            return  # after a failure, wait for the words to change
        self._checking, self._looked_up = True, self.terms()
        run_in_background(lambda: {t: check_term(t) for t in todo}, self._checked)

    def _checked(self, results, error) -> None:
        if not shiboken6.isValid(self):
            return  # the window closed while the dictionary was loading
        self._checking = False
        self._failed_on = None if error is None else self._looked_up
        if error is None:
            self.results.update(results)
        else:
            for t, r in list(self.results.items()):
                if r is None:
                    self.results.pop(t)  # unknown; looked up again when the words change
        # on the chips that are there: new ones would take away a count being typed
        for term, chip in self._shown:
            self.results.setdefault(term, None)
            self._show_check(term, chip)
        self._check_pending()
        self.checked.emit()

    def _show_check(self, term: str, chip: QFrame) -> None:
        tip, tone = self._chip_tip(term)
        polish(chip, tone=tone or ("" if self.counts else "danger"))
        chip.setToolTip(rich_tip(tip))

    def _chip_tip(self, term: str) -> tuple[str, str | None]:
        """(hover text, tone override) for a chip from its dictionary check."""
        r = self.results.get(term)
        if r is None:
            if not self._checking and self.terms() == self._failed_on:
                return ("Couldn't look this word up in the dictionary. The app tries again when "
                        "this list changes."), None  # fmt: skip
            return "Checking the dictionary…", None
        if r.error:
            return r.error, "warn"
        if r.warning:
            return f"{r.warning}<br><br>Counts: {', '.join(r.forms[:12])}", "warn"
        what = "Must appear" if self.counts else "Must not appear"
        if r.name:
            return f"{what}. Treated as a name: only this exact spelling counts.", None
        more = f" and {len(r.forms) - 14} more" if len(r.forms) > 14 else ""
        return f"{what}, in any of these forms: {', '.join(r.forms[:14])}{more}.", None

    def refresh(self) -> None:
        while self.flow.count():
            w = self.flow.takeAt(0).widget()
            if w:  # hide now: deletion waits for the event loop
                w.hide()
                w.deleteLater()
        self._shown = []
        for i, item in enumerate(self._items()):
            term = item.get("term", "")
            self.results.setdefault(term, None)  # None = not looked up yet
            chip = QFrame()
            chip.setObjectName("chip")
            self._show_check(term, chip)
            self._shown.append((term, chip))
            row = QHBoxLayout(chip)
            row.setContentsMargins(3 * SPACE, SPACE, SPACE, SPACE)
            row.setSpacing(SPACE)
            row.addWidget(label(term, wrap=False))
            if self.counts:
                count = QLineEdit(self._count(i))
                count.setValidator(CountValidator(lambda i=i: self._count(i), count))
                count.setAlignment(Qt.AlignmentFlag.AlignCenter)
                count.setFixedWidth(30)
                count.setToolTip(rich_tip(
                    f"How many times it appears in each script, 1 to {MAX_USES} (any form of the "
                    "word counts). More than that sounds forced; for more practice, make "
                    "another recording."))  # fmt: skip
                count.editingFinished.connect(
                    lambda i=i, w=count: self._set_min(i, int(w.text() or USES)))  # fmt: skip
                count.setEnabled(self._editable)
                row.addWidget(count)
                row.addWidget(label("×", "caption", wrap=False))
            x = QToolButton()
            THEME.bind_icon(x, "ph.x", "text2")
            x.setToolTip("Remove")
            x.setCursor(Qt.CursorShape.PointingHandCursor)
            x.clicked.connect(lambda _=False, i=i: self._remove(i))
            x.setEnabled(self._editable)
            row.addWidget(x)
            self.flow.addWidget(chip)
        self.chips.setVisible(self.flow.count() > 0)
        self._check_pending()

    def set_editable(self, on: bool) -> None:
        self._editable = on
        self.entry.setEnabled(on)
        self.refresh()


class RecordList(QWidget):
    """Edit a list of records (drafts, takes) as rows of labeled fields, each row with
    duplicate and remove buttons. Fields come from the settings registry (``FieldEditor``)."""

    def __init__(self, state, cls, path: tuple, columns: list[tuple[str, str, int]],
                 new_record, source: str, add_text: str = "Add", choices=None,
                 choice_labels=None, none_labels=None, row_rules=None,
                 commit_on_finish=(), on_change=None, align_rows=True, advanced=(),
                 row_locked=None, row_note=None, row_action=None, on_row_action=None,
                 parent=None):  # fmt: skip
        """``columns``: (field, label, width px; 0 = stretch). ``commit_on_finish``: text
        fields saved when editing ends, not per keystroke. ``on_change(row, field, old, new)``
        runs after a value is saved (e.g. to rename references to it). ``advanced``: fields
        shown only when the section's More options is open (``set_advanced``).
        Per row, from its record: ``row_locked(record)`` -> {field: value} shown read-only
        (a value that follows another setting); ``row_note(record)`` -> (text, tone or None)
        on a line under the fields; ``row_action(record)`` -> (text, icon, tip) or None, a
        button on that line that calls ``on_row_action(row)``."""
        super().__init__(parent)
        self.state, self.cls, self.path, self.columns = state, cls, path, columns
        self.new_record, self.source = new_record, source
        self.choices = choices or {}
        self.choice_labels = choice_labels or {}
        self.none_labels = none_labels or {}
        self.row_rules = row_rules
        self.commit_on_finish = set(commit_on_finish)
        self.on_change = on_change
        self.align_rows = align_rows  # hidden fields keep their space, so rows line up
        self.advanced_fields = set(advanced)
        self.row_locked, self.row_note = row_locked, row_note
        self.row_action, self.on_row_action = row_action, on_row_action
        self._notes: list[tuple[QLabel, QPushButton] | None] = []
        self._advanced = False
        self._editable = True
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(2 * SPACE)
        self.add_btn = button(add_text, "ghost", "ph.plus")
        self.add_btn.clicked.connect(self.add)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2 * SPACE)
        lay.addLayout(self.rows_box)
        lay.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._rows: list[dict[str, FieldEditor]] = []
        self._buttons: list[QToolButton] = []
        self._labels: list[dict[str, QLabel]] = []
        self._shown: list[dict] = []  # the record each row shows
        self._shown_choices: dict = {}  # field -> (choices, their labels) in the rows
        self.refresh()

    def records(self) -> list[dict]:
        v = self.state.get(*self.path)
        return [dict(r) for r in v] if isinstance(v, list) else []

    def _write(self, records: list, row: int | None = None) -> None:
        self.state.set(self.path, records, self.source)
        self.refresh(row)

    def add(self) -> None:
        commit_typing_in(self)
        self._write([*self.records(), self.new_record()])

    def duplicate(self, row: int) -> None:
        commit_typing_in(self)  # a field still being typed goes to its own row first
        recs = self.records()
        copy = dict(recs[row])
        if copy.get("name"):
            # never "<name>-2": that's what a set of several scripts calls its second one
            names = {str(r.get("name")).lower() for r in recs}
            base = re.sub(r"-copy\d*$", "", str(copy["name"])) + "-copy"
            copy["name"] = next(c for c in (base, *(f"{base}{n}" for n in range(2, 10_000)))
                                if c.lower() not in names)  # fmt: skip
        recs.insert(row + 1, copy)
        self._write(recs, row)

    def remove(self, row: int) -> None:
        commit_typing_in(self)  # a field still being typed goes to its own row first
        recs = self.records()
        recs.pop(row)
        self._write(recs, row)

    def _changed(self, row: int, col: str, value) -> None:
        recs = self.records()
        if row >= len(recs):
            return
        old = recs[row].get(col)
        if value is None:
            recs[row].pop(col, None)
        else:
            recs[row][col] = value
        self.state.set(self.path, recs, self.source)
        if row < len(self._rows):
            self._shown[row] = recs[row]
            self._apply_rules(row, recs[row])
        if self.on_change and old != value:
            self.on_change(row, col, old, value)

    def set_fields(self, row: int, values: dict) -> None:
        """Change several fields of one row at once (None removes one), as one edit, and show
        them, without rebuilding the rows (a field may be being typed in)."""
        recs = self.records()
        if row >= len(recs):
            return
        for col, value in values.items():
            if value is None:
                recs[row].pop(col, None)
            else:
                recs[row][col] = value
        self.state.set(self.path, recs, self.source)
        if row < len(self._rows):
            self._shown[row] = recs[row]
            for col in values:
                if col in self._rows[row]:
                    self._rows[row][col].set_value(recs[row].get(col))
            self._apply_rules(row, recs[row])

    def _apply_rules(self, row: int, rec: dict) -> None:
        """``row_rules(record)`` names fields that don't apply to that row: they are hidden
        (with their label), not just greyed out. ``row_locked`` fields show their value, read
        only; the row's note and action follow the record too."""
        hidden = set(self.row_rules(rec)) if self.row_rules else set()
        if not self._advanced:
            hidden |= self.advanced_fields
        locked = self.row_locked(rec) if self.row_locked else {}
        for col, ed in self._rows[row].items():
            if col in locked:
                ed.set_value(locked[col])
            ed.widget.setEnabled(self._editable and col not in locked)
            ed.widget.setVisible(col not in hidden)
            self._labels[row][col].setVisible(col not in hidden)
        if self._notes[row] is not None:
            note, act = self._notes[row]
            text, tone = self.row_note(rec) if self.row_note else ("", None)
            note.setText(text)
            note.setVisible(bool(text))
            if note.property("tone") != (tone or ""):
                polish(note, tone=tone or "")
            spec = self.row_action(rec) if self.row_action else None
            act.setVisible(spec is not None)
            act.setEnabled(self._editable)
            if spec:
                act.setText(spec[0])
                act.setToolTip(rich_tip(spec[2]))
                if act.property("icon_name") != spec[1]:  # bind once per icon, not per edit
                    act.setProperty("icon_name", spec[1])
                    THEME.bind_icon(act, spec[1], "text2")

    def _row_action(self, row: int) -> None:
        commit_typing_in(self)
        if self.on_row_action:
            self.on_row_action(row)

    def refresh(self, changed_from: int | None = None) -> None:
        """Show the records. The rows above the first one that changed stay as they are, so an
        edit elsewhere in the job costs nothing here (60 rows take most of a second to build).
        ``changed_from``: make this row and the ones below again whatever they show (a button
        was pressed there: the second press of a double-click must not find it again)."""
        recs = self.records()
        choices = {col: (self.choices[col]() if col in self.choices else None,
                         _call(self.choice_labels.get(col)))
                   for col, _, _ in self.columns} if recs else {}  # fmt: skip
        kept = 0
        if choices == self._shown_choices:
            most = min(len(recs), len(self._shown), len(recs) if changed_from is None
                       else changed_from)  # fmt: skip
            while kept < most and recs[kept] == self._shown[kept]:
                kept += 1
        self._shown_choices = choices
        while self.rows_box.count() > kept:
            w = self.rows_box.takeAt(kept).widget()
            if w:  # hide now: deletion waits for the event loop
                w.hide()
                w.deleteLater()
        for shown in (self._rows, self._labels, self._notes, self._shown):
            del shown[kept:]
        del self._buttons[2 * kept :]  # two per row
        for r, rec in enumerate(recs[:kept]):
            for col, ed in self._rows[r].items():  # a locked speed may be free now
                if not ed.widget.hasFocus():  # (typing goes on)
                    ed.set_value(rec.get(col))
            self._apply_rules(r, rec)  # they follow other settings too
        for r, rec in enumerate(recs[kept:], start=kept):
            frame = QFrame()
            frame.setObjectName("row")
            grid = QGridLayout(frame)
            grid.setContentsMargins(3 * SPACE, 2 * SPACE, 2 * SPACE, 2 * SPACE)
            grid.setHorizontalSpacing(2 * SPACE)
            grid.setVerticalSpacing(SPACE)
            editors, labels = {}, {}
            for c, (col, text, width) in enumerate(self.columns):
                values, names = choices[col]
                ed = FieldEditor(self.cls, col, choices=values, parent=frame,  # dies with row
                                 none_label=self.none_labels.get(col, "(default)"),
                                 labels=names,
                                 live=col not in self.commit_on_finish)  # fmt: skip
                ed.set_value(rec.get(col))
                ed.changed.connect(lambda v, r=r, col=col: self._changed(r, col, v))
                if width:
                    ed.widget.setFixedWidth(width)
                labels[col] = label(text, "label", wrap=False)
                labels[col].setToolTip(ed.widget.toolTip())  # hovering the label explains too
                for w in (labels[col], ed.widget):  # hidden fields keep their place: rows align
                    policy = w.sizePolicy()  # (More options fields don't: no gap when closed)
                    policy.setRetainSizeWhenHidden(self.align_rows
                                                   and col not in self.advanced_fields)  # fmt: skip
                    w.setSizePolicy(policy)
                grid.addWidget(labels[col], 0, c)
                grid.addWidget(ed.widget, 1, c)
                if not width:
                    grid.setColumnStretch(c, 1)
                editors[col] = ed
            dup = tool_button("ph.copy", "Duplicate this row")
            rm = tool_button("ph.trash", "Remove this row")
            dup.clicked.connect(lambda _=False, r=r: self.duplicate(r))
            rm.clicked.connect(lambda _=False, r=r: self.remove(r))
            n = len(self.columns)
            grid.setColumnStretch(n, 1)  # leftover width goes here, after the fields
            grid.addWidget(dup, 1, n + 1)
            grid.addWidget(rm, 1, n + 2)
            self._buttons += [dup, rm]
            note_line = None
            if self.row_note or self.row_action:  # a line under the fields: a note, a button
                note = label("", "caption")
                act = button("", "ghost")
                act.clicked.connect(lambda _=False, r=r: self._row_action(r))
                grid.addLayout(hbox(act, note, stretch_at=2), 2, 0, 1, n + 1)
                note_line = (note, act)
            self.rows_box.addWidget(frame)
            self._rows.append(editors)
            self._labels.append(labels)
            self._notes.append(note_line)
            self._shown.append(rec)
            self._apply_rules(r, rec)

    def set_advanced(self, on: bool) -> None:
        """Show the More options fields too (or hide them again)."""
        self._advanced = on
        for r, rec in enumerate(self.records()[: len(self._rows)]):
            self._apply_rules(r, rec)

    def set_editable(self, on: bool) -> None:
        self._editable = on
        self.add_btn.setEnabled(on)
        for b in self._buttons:
            b.setEnabled(on)
        for r, rec in enumerate(self.records()[: len(self._rows)]):
            self._apply_rules(r, rec)


def _call(x):
    """A value, or a function's result (choices and labels that change with the job)."""
    return x() if callable(x) else x


class Sparkline(QWidget):
    """A small filled line chart of the last ``history`` values."""

    def __init__(self, role: str = "accent", maximum: float | None = 100.0, history: int = 120,
                 parent=None):  # fmt: skip
        super().__init__(parent)
        self.values: deque[float | None] = deque(maxlen=history)
        self.history = history
        self.role = role
        self.maximum = maximum
        self.setMinimumSize(100, 30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def add(self, v: float | None) -> None:
        self.values.append(v)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt naming)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(THEME.color("raised")))
        p.drawRoundedRect(self.rect(), 4, 4)
        vals = [v for v in self.values if v is not None]
        if not vals:
            return
        top = self.maximum or max(max(vals), 1e-6)
        step = w / max(self.history - 1, 1)
        x0 = w - step * (len(self.values) - 1)
        pts = [QPointF(x0 + i * step, h - 2 - (h - 4) * min(v, top) / top)
               for i, v in enumerate(self.values) if v is not None]  # fmt: skip
        color = QColor(THEME.color(self.role))
        fill = QColor(color)
        fill.setAlpha(45)
        p.setBrush(fill)
        p.drawPolygon(QPolygonF([QPointF(pts[0].x(), h), *pts, QPointF(pts[-1].x(), h)]))
        p.setPen(QPen(color, 1.6))
        p.drawPolyline(QPolygonF(pts))


class StatusDot(QWidget):
    """A small colored circle (idle / working / done / failed)."""

    ROLES = {"idle": "muted", "working": "accent", "done": "success", "failed": "danger",
             "stopping": "warn_text"}  # fmt: skip

    def __init__(self, parent=None):
        super().__init__(parent)
        self.kind = "idle"
        self.setFixedSize(10, 10)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(THEME.color(self.ROLES.get(self.kind, "muted"))))
        p.drawEllipse(self.rect().adjusted(1, 1, -1, -1))


def divider() -> QFrame:
    d = QFrame()
    d.setObjectName("divider")
    return d


__all__ = [
    "Banner", "Card", "ChipInput", "Expander", "FlowLayout", "RecordList", "Sparkline",
    "StatusDot", "button", "divider", "hbox", "label", "polish", "tool_button",
]  # fmt: skip
