"""Pieces the Grade transcript and Track progress pages share: the grade tiles, the box a
transcript is pasted or dropped into, and the "this is another recording's" notice
(2026-12-24); and (requested 2026-11-01) tags the user makes and manages ("Serious", "Not
serious", ...), editing a saved result, and the optional "how are you feeling?" question
(Settings → Grading; off by default)."""

from contextlib import contextmanager
from html import escape

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from steno_dictation import naming
from steno_dictation.errors import UserError
from steno_dictation.grading import history
from steno_dictation.grading.files import MAX_CHARS, check_text
from steno_dictation.grading.grade import percent
from steno_dictation.gui.inputs import ComboBox, SpinBox
from steno_dictation.gui.theme import SPACE, THEME, polish
from steno_dictation.gui.widgets import Banner, FlowLayout, button, hbox, label

ORIGINAL = Qt.ItemDataRole.UserRole  # a tag's name when the dialog opened (None = new)


@contextmanager
def filling(table):
    """Around setting a table's cells: the columns that fit their contents wait until the end.
    Otherwise Qt measures every row again at every cell (100 rows froze the window for 6
    seconds, 2026-12-31)."""
    header = table.horizontalHeader()
    modes = [header.sectionResizeMode(c) for c in range(header.count())]
    header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
    try:
        yield
    finally:
        for c, mode in enumerate(modes):
            header.setSectionResizeMode(c, mode)


class Columns(QWidget):
    """Widgets side by side in equal columns, in fewer columns when there's less room (each
    needs ``cell`` pixels). ``QGridLayout`` alone would keep the page too wide instead."""

    def __init__(self, widgets, cell: int, spacing: int = 2 * SPACE, parent=None):
        super().__init__(parent)
        self.cell = cell
        self._widgets = list(widgets)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(spacing)
        self.columns = 0
        self._off: set = set()
        self.arrange()

    def set_shown(self, widget: QWidget, on: bool) -> None:
        if on == (widget in self._off):
            (self._off.discard if on else self._off.add)(widget)
            widget.setVisible(on)
            self.arrange()

    def arrange(self) -> None:
        shown = [w for w in self._widgets if w not in self._off]
        room = self.grid.spacing()
        fit = max(1, min(len(shown), (self.width() + room) // (self.cell + room)))
        if fit == len(shown) - 1 and fit > 2:
            fit = (len(shown) + 1) // 2  # four as 2 + 2, not 3 + 1
        for w in self._widgets:
            self.grid.removeWidget(w)
        for i, w in enumerate(shown):
            self.grid.addWidget(w, i // fit, i % fit)
        for c in range(max(fit, self.columns)):
            self.grid.setColumnStretch(c, 1 if c < fit else 0)
        self.columns = fit
        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.arrange()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.cell, self.grid.minimumSize().height())


class GradeTile(QPushButton):
    """One way to grade, with its score: the name, the accuracy, and the errors. The one shown
    below is outlined and has a check mark."""

    def __init__(self, name: str, tip: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.setProperty("variant", "tile")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip)
        self.title = label(name, "label", wrap=False)
        self.check = QLabel()
        self.check.setFixedSize(16, 16)
        self.score = label("", "metric", wrap=False)
        self.detail = label("", "caption", wrap=False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(3 * SPACE, 2 * SPACE, 2 * SPACE, 2 * SPACE)
        lay.setSpacing(0)
        lay.addLayout(hbox(self.title, None, self.check))
        lay.addWidget(self.score)
        lay.addWidget(self.detail)
        for w in (self.title, self.check, self.score, self.detail):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.toggled.connect(self._mark)
        THEME.changed.connect(self._mark)

    def show_grade(self, accuracy: float, errors: int, passed: bool) -> None:
        verdict = "Pass" if passed else "Not yet"
        self.score.setText(f"{percent(accuracy)}%")
        polish(self.score, tone="success" if passed else "danger")
        self.detail.setText(f"{verdict} · {errors:,} error{'s' * (errors != 1)}")
        self.setAccessibleName(f"{self.name}: {self.score.text()}, {self.detail.text()}")

    def _mark(self, *_) -> None:
        icon = THEME.icon("ph.check-circle", "accent") if self.isChecked() else None
        self.check.setPixmap(icon.pixmap(16, 16) if icon else QPixmap())

    def sizeHint(self) -> QSize:  # noqa: N802 (a button's own hint ignores its layout)
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.layout().minimumSize()


class TranscriptBox(QPlainTextEdit):
    """Where a transcript is pasted. A file dropped on it (or copied in Explorer and pasted)
    is opened; Qt alone would put the file's address in as text. Text that can't be a
    transcript isn't pasted (``check_text``: showing it could take minutes)."""

    file_dropped = Signal(str)
    refused = Signal(object)  # the UserError that says why a paste wasn't taken

    @staticmethod
    def _file(source) -> str:
        return next((u.toLocalFile() for u in source.urls() if u.isLocalFile()), "")

    def canInsertFromMimeData(self, source) -> bool:  # noqa: N802
        return bool(self._file(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:  # noqa: N802
        path = self._file(source)
        if path:
            self.file_dropped.emit(path)
            return
        try:
            if source.hasText():
                text = check_text(source.text())
                kept = self.document().characterCount() - len(self.textCursor().selectedText())
                if kept + len(text) > MAX_CHARS:
                    raise UserError("That's more than one transcript: the box would have over "
                                    f"{MAX_CHARS:,} characters in it. Press Clear, then paste "
                                    "again.")  # fmt: skip
        except UserError as e:
            self.refused.emit(e)
            return
        super().insertFromMimeData(source)


class MatchNotice(Banner):
    """Says that a transcript matches another recording than the one picked, with a button to
    go back (it was switched) or to switch (it wasn't). Hidden until there's something to say."""

    act = Signal()

    def __init__(self, parent=None):
        super().__init__("", "warn", parent)
        self.action = button("")
        self.action.clicked.connect(self.act)
        self.close_btn = button("OK", "ghost", tip="Hide this message.")
        self.close_btn.clicked.connect(self.hide)
        self.layout().removeWidget(self.text)
        side = QVBoxLayout()
        side.setSpacing(2 * SPACE)
        side.addWidget(self.text)
        side.addLayout(hbox(self.action, self.close_btn, None))
        self.layout().addLayout(side, 1)
        self.hide()

    def switched(self, to: str, was: str, also: str = "") -> None:
        """``was``: the recording picked before ("" if none was)."""
        self.set_text(f"This transcript matches <b>{escape(to)}</b>, so it's checked against that"
                      + (f" instead of <b>{escape(was)}</b>." if was else ".") + also)  # fmt: skip
        self.action.setText("Go back to the other recording")
        self.action.setVisible(bool(was))

    def offer(self, to: str, now: str) -> None:
        self.set_text(f"This transcript looks like <b>{escape(to)}</b>, not the recording you "
                      f"picked (<b>{escape(now)}</b>).")  # fmt: skip
        self.action.setText("Switch to the one that matches")
        self.action.show()


class TagPicker(QWidget):
    """The tags as toggle buttons ("Serious", "Not serious", ...) and a Manage link."""

    changed = Signal()

    def __init__(self, parent=None, manage: bool = True):
        super().__init__(parent)
        self._buttons: dict[str, QPushButton] = {}
        self.flow = FlowLayout(spacing=2 * SPACE)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        holder = QWidget()
        holder.setLayout(self.flow)
        lay.addWidget(holder, 1)
        self.manage = button("Manage tags…", "link") if manage else None
        if self.manage:
            self.manage.clicked.connect(self._manage)
            lay.addWidget(self.manage, 0, Qt.AlignmentFlag.AlignTop)

    def set_names(self, names: list[str], keep: list[str] | None = None) -> None:
        """Show these tags; the ones picked stay picked (``keep``: pick these instead)."""
        keep = self.selected() if keep is None else keep
        for b in self._buttons.values():
            self.flow.removeWidget(b)
            b.deleteLater()
        self._buttons = {}
        for n in names:
            b = QPushButton(n.replace("&", "&&"))  # a lone & would underline the next letter
            b.setCheckable(True)
            b.setProperty("variant", "toggle")  # an outlined pill, filled when picked
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setChecked(n in keep)
            b.toggled.connect(self._toggled)
            self.flow.addWidget(b)
            self._buttons[n] = b

    def selected(self) -> list[str]:
        return [n for n, b in self._buttons.items() if b.isChecked()]

    def set_selected(self, tags) -> None:
        for n, b in self._buttons.items():
            b.blockSignals(True)
            b.setChecked(n in tags)
            b.blockSignals(False)

    def _toggled(self, *_) -> None:
        self.changed.emit()

    def _manage(self) -> None:
        dialog = ManageTags(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            # a renamed tag stays picked under its new name; a deleted one is unpicked
            keep = [dialog.renamed.get(n, n) for n in self.selected() if n not in dialog.deleted]
            self.set_names(history.tag_names(), keep)
            self.changed.emit()


class ManageTags(QDialog):
    """Add, rename (double-click), and delete tags. Renaming or deleting changes every saved
    result that has the tag."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tags")
        self.resize(380, 360)
        self._deleted: list[str] = []
        self.renamed: dict[str, str] = {}  # old -> new, once saved
        self.list = QListWidget()
        for n in history.tag_names():
            self._add_item(n, n)
        add = button("Add", "ghost", "ph.plus")
        add.clicked.connect(self.add_tag)
        delete = button("Delete", "ghost", "ph.trash")
        delete.clicked.connect(self.delete_selected)
        up = button("Up", "ghost", "ph.arrow-up")
        up.clicked.connect(lambda: self._move(-1))
        down = button("Down", "ghost", "ph.arrow-down")
        down.clicked.connect(lambda: self._move(1))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                               | QDialogButtonBox.StandardButton.Cancel)  # fmt: skip
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Tags sort your results, e.g. Serious (you really tried) and Not "
                            "serious (a quick check). Double-click a tag to rename it.",
                            "caption"))  # fmt: skip
        lay.addWidget(self.list)
        lay.addLayout(hbox(add, delete, None, up, down))
        lay.addWidget(box)

    def _add_item(self, text: str, original: str | None) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setData(ORIGINAL, original)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self.list.addItem(item)
        return item

    def add_tag(self) -> QListWidgetItem:
        names = {self.list.item(i).text() for i in range(self.list.count())}
        name, n = "New tag", 2
        while name in names:
            name, n = f"New tag {n}", n + 1
        item = self._add_item(name, None)
        self.list.setCurrentItem(item)
        self.list.editItem(item)
        return item

    def delete_selected(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        original = item.data(ORIGINAL)
        used = sum(original in a.tags for a in history.attempts()) if original else 0
        more = f" It's taken off the {used} result{'s' * (used != 1)} that have it." if used \
            else ""  # fmt: skip
        sb = QMessageBox.StandardButton  # (No: a second Space or Enter mustn't confirm it)
        answer = QMessageBox.question(self, "Delete the tag?", "Are you sure you want to delete "
                                      f"the tag “{item.text()}”?{more}", sb.Yes | sb.No,
                                      sb.No)  # fmt: skip
        if answer != QMessageBox.StandardButton.Yes:
            return
        if original:
            self._deleted.append(original)
        self.list.takeItem(self.list.row(item))

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        if row < 0 or not 0 <= row + step < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(row + step, item)
        self.list.setCurrentRow(row + step)

    def accept(self) -> None:
        if _saved(self, self._save):
            super().accept()

    def _save(self) -> None:
        self.renamed = {}  # (a save that failed may have left some, since typed differently)
        for name in self._deleted:
            history.remove_tag(name)
        names = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            new, old = item.text().strip(), item.data(ORIGINAL)
            if not new:
                continue
            if old and new != old:
                self.renamed[old] = new
            names.append(new)
        history.rename_tags(self.renamed)  # together: two tags may have swapped names
        history.save_tag_names(names)

    @property
    def deleted(self) -> list[str]:
        return list(self._deleted)


def _saved(dialog: QDialog, save) -> bool:
    """Run ``save``; if it can't be saved now (the jobs folder is being moved, or a file is
    locked or damaged), say so and keep the dialog open with what was typed."""
    from steno_dictation.gui.problems import show_problem

    state = next((w.state for w in _parents(dialog) if hasattr(w, "state")), None)
    try:
        if state is not None:
            state.check_can_save()
        save()
    except (OSError, UserError) as e:
        show_problem(dialog, "Couldn't save the changes", e)
        return False
    return True


def _parents(widget):
    while widget is not None:
        yield widget
        widget = widget.parentWidget()


KINDS = [("", "Not known"), *naming.KINDS.items()]


class EditResult(QDialog):
    """Edit a saved result: its tags, how you felt, a note, discarded, and the recording's
    speed and kind. The score and errors stay as graded."""

    def __init__(self, attempt: history.Attempt, parent=None):
        super().__init__(parent)
        self.attempt = attempt
        r = attempt.recording
        self.setWindowTitle("Edit result")
        self.resize(520, 480)
        self.speed = SpinBox(minimum=0, maximum=400, singleStep=5)
        self.speed.setSpecialValueText("Not known")
        self.speed.setSuffix(" WPM")
        self.speed.setValue(int(round(r.wpm)) if r.wpm else 0)
        self._speed_shown = self.speed.value()  # rounded, and 400 at most
        self.method = ComboBox()
        self.method.addItem("NCRA (syllables)", "syllabic")
        self.method.addItem("Actual words", "actual")
        self.method.setCurrentIndex(max(0, self.method.findData(r.method)))
        self.kind = ComboBox()
        for key, text in KINDS:
            self.kind.addItem(text, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(r.category)))
        self.tags = TagPicker()
        self.tags.set_names(_with(history.tag_names(), attempt.tags))
        self.tags.set_selected(attempt.tags)
        self.feeling = ComboBox()
        self.feeling.addItem("Not recorded", None)
        for n in range(1, 11):
            self.feeling.addItem(str(n), n)
        self.feeling.setCurrentIndex(max(0, self.feeling.findData(attempt.feeling)))
        self.note = QPlainTextEdit(attempt.note)
        self.note.setPlaceholderText("Anything to remember about this one")
        self.note.setFixedHeight(80)
        self.discarded = QCheckBox("Discarded: keep it, but leave it out of the chart and the "
                                   "numbers")  # fmt: skip
        self.discarded.setChecked(attempt.discarded)
        form = QFormLayout()
        form.addRow("Recording:", label(r.title, wrap=True))
        graded = f"{attempt.when:%B %d, %Y %I:%M %p} · {percent(attempt.accuracy)}% · " \
            f"{attempt.errors:,} error{'s' * (attempt.errors != 1)}"  # fmt: skip
        form.addRow("Graded:", label(graded))
        form.addRow("Speed:", hbox(self.speed, self.method, None))
        form.addRow("Kind:", self.kind)
        form.addRow("Tags:", self.tags)
        form.addRow("How you felt (1–10):", hbox(self.feeling, None))
        form.addRow("Note:", self.note)
        form.addRow("", self.discarded)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                               | QDialogButtonBox.StandardButton.Cancel)  # fmt: skip
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(box)

    def save(self) -> history.Attempt:
        speed = self.speed.value()
        changed = {"wpm": speed or None} if speed != self._speed_shown else {}
        return history.update(
            self.attempt.folder,
            tags=self.tags.selected(),
            feeling=self.feeling.currentData(),
            note=self.note.toPlainText().strip(),
            discarded=self.discarded.isChecked(),
            method=self.method.currentData(),
            category=self.kind.currentData(),
            **changed,
        )

    def accept(self) -> None:
        if _saved(self, self.save):
            super().accept()


def _with(names: list[str], extra) -> list[str]:
    """The tag list plus any tag an attempt has that was since taken off the list."""
    return names + [t for t in extra if t not in names]


class FeelingDialog(QDialog):
    """ "How are you feeling?" 1-10, asked when a result is saved (if turned on)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("How are you feeling?")
        self.value: int | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(label("How are you feeling right now, from 1 (rough) to 10 (great)? It's "
                            "saved with this result, so you can see later whether it made a "
                            "difference."))  # fmt: skip
        row = QHBoxLayout()
        for n in range(1, 11):
            b = QPushButton(str(n))
            b.setFixedWidth(36)
            b.clicked.connect(lambda _=False, n=n: self._pick(n))
            row.addWidget(b)
        lay.addLayout(row)
        skip = button("Skip", "ghost")
        skip.clicked.connect(self.reject)
        lay.addLayout(hbox(None, skip))

    def _pick(self, n: int) -> None:
        self.value = n
        self.accept()


def ask_feeling(parent=None) -> int | None:
    dlg = FeelingDialog(parent)
    return dlg.value if dlg.exec() == QDialog.DialogCode.Accepted else None
