"""Pieces the Grade transcript and Track progress pages share (requested 2026-11-01): tags the user
makes and manages ("Serious", "Not serious", ...), editing a saved result, and the optional "how
are you feeling?" question (Settings → Grading; off by default)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from steno_dictation import naming
from steno_dictation.grading import history
from steno_dictation.grading.grade import percent
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import FlowLayout, button, hbox, label

ORIGINAL = Qt.ItemDataRole.UserRole  # a tag's name when the dialog opened (None = new)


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
            b = QPushButton(n)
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
        answer = QMessageBox.question(self, "Delete the tag?", "Are you sure you want to delete "
                                      f"the tag “{item.text()}”?{more}")  # fmt: skip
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
        super().accept()

    @property
    def deleted(self) -> list[str]:
        return list(self._deleted)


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
        self.speed = QSpinBox(minimum=0, maximum=400, singleStep=5)
        self.speed.setSpecialValueText("Not known")
        self.speed.setSuffix(" WPM")
        self.speed.setValue(int(round(r.wpm)) if r.wpm else 0)
        self.method = QComboBox()
        self.method.addItem("NCRA (syllables)", "syllabic")
        self.method.addItem("Actual words", "actual")
        self.method.setCurrentIndex(max(0, self.method.findData(r.method)))
        self.kind = QComboBox()
        for key, text in KINDS:
            self.kind.addItem(text, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(r.category)))
        self.tags = TagPicker()
        self.tags.set_names(_with(history.tag_names(), attempt.tags))
        self.tags.set_selected(attempt.tags)
        self.feeling = QComboBox()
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
            f"{attempt.errors} errors"  # fmt: skip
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
        return history.update(
            self.attempt.folder,
            tags=self.tags.selected(),
            feeling=self.feeling.currentData(),
            note=self.note.toPlainText().strip(),
            discarded=self.discarded.isChecked(),
            wpm=self.speed.value() or None,
            method=self.method.currentData(),
            category=self.kind.currentData(),
        )

    def accept(self) -> None:
        self.save()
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
