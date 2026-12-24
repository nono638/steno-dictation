"""Ready-made topics (2026-12-16): the Surprise me and Browse ideas buttons of Pick a topic and
Quick start, and the Browse ideas window. The ideas are ``generate/inspirations.yaml``."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from steno_dictation.generate import inspirations
from steno_dictation.generate.inspirations import TONE_LABELS, Inspiration
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.inputs import ComboBox
from steno_dictation.gui.widgets import button, hbox, label

KIND_LABELS = {"qa": "Q&A testimony", "jury_charge": "Jury charge", "literary": "Literary"}
KIND_NAMES = {"qa": "Q&A testimony", "jury_charge": "a jury charge", "literary": "a literary "
              "reading"}  # fmt: skip
SURPRISE_TIP = rich_tip(
    "Puts a ready-made topic in the box, picked at random: mostly funny, unusual cases, now "
    "and then a classic one. Press again for another. Edit it as you like."
)
BROWSE_TIP = rich_tip(
    "Look through about 200 ready-made topics, search them, and pick one: funny and unusual "
    "cases, or classic exam material."
)


def surprise_button() -> QPushButton:
    return button("Surprise me", "ghost", "ph.shuffle", SURPRISE_TIP)


def browse_button() -> QPushButton:
    return button("Browse ideas…", "ghost", "ph.books", BROWSE_TIP)


def job_categories(state) -> list[str]:
    """The kinds of script this job writes (step 2's sets), in order, without repeats."""
    out = []
    for d in state.get("drafts") or []:
        cat = d.get("category", "qa") if isinstance(d, dict) else None
        if cat in KIND_LABELS and cat not in out:
            out.append(cat)
    return out


class IdeasDialog(QDialog):
    """Search and pick a ready-made topic. ``chosen`` is the pick after Use this idea.
    ``kinds``: the kinds of script being written, to start the type filter on (one kind) and
    to say when an idea was written for another kind. ``switches_type``: using such an idea
    also changes the type (Quick start), instead of leaving it to step 2."""

    def __init__(self, kinds: list[str] | None = None, parent=None, switches_type=False):
        super().__init__(parent)
        self.switches_type = switches_type
        self.setWindowTitle("Browse ideas")
        self.resize(760, 560)
        self.kinds = list(kinds or [])
        self.chosen: Inspiration | None = None
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: llama, patent, maritime, will…")
        self.search.setClearButtonEnabled(True)
        self.tone = ComboBox()
        self.tone.addItem("All ideas", None)
        for key, text in TONE_LABELS.items():
            self.tone.addItem(text, key)
        self.tone.setToolTip(rich_tip("Fun: unusual, funny cases. Classic: typical exam "
                                      "material."))  # fmt: skip
        self.kind = ComboBox()
        self.kind.addItem("Any type", None)
        for key, text in KIND_LABELS.items():
            self.kind.addItem(text, key)
        if len(self.kinds) == 1:
            self.kind.setCurrentIndex(self.kind.findData(self.kinds[0]))
        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        self.count = label("", "caption", wrap=False)
        self.title = label("", "h2")
        self.meta = label("", "caption")
        self.preview = label("", selectable=True)
        self.preview.setMinimumHeight(72)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.note = label("", "caption", tone="warn")
        self.note.hide()
        self.random = button("Pick one for me", "ghost", "ph.shuffle",
                             "Selects a random idea from the ones listed.")  # fmt: skip
        self.random.clicked.connect(self.pick_random)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.use = button("Use this idea", "primary", "ph.check")
        self.buttons.addButton(self.use, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.search.textChanged.connect(self.refresh)
        self.tone.currentIndexChanged.connect(self.refresh)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.list.currentItemChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())

        lay = QVBoxLayout(self)
        lay.addWidget(label("Pick a topic to start from. The writer invents the people and the "
                            "details, and you can edit the topic afterwards."))  # fmt: skip
        filters = hbox(self.search, self.tone, self.kind)
        filters.setStretchFactor(self.search, 1)
        lay.addLayout(filters)
        lay.addWidget(self.list, 1)
        lay.addLayout(hbox(self.count, None, self.random))
        lay.addWidget(self.title)
        lay.addWidget(self.meta)
        lay.addWidget(self.preview)
        lay.addWidget(self.note)
        lay.addWidget(self.buttons)
        self.refresh()
        self.search.setFocus()

    def shown(self) -> list[Inspiration]:
        return inspirations.choose(self.tone.currentData(), self.kind.currentData(),
                                   self.search.text())  # fmt: skip

    def refresh(self) -> None:
        keep = self.current()
        self.list.blockSignals(True)
        self.list.clear()
        items = self.shown()
        for idea in items:
            row = QListWidgetItem(idea.title)
            row.setData(Qt.ItemDataRole.UserRole, idea.id)
            row.setToolTip(rich_tip(idea.idea))
            self.list.addItem(row)
        self.list.blockSignals(False)
        self.count.setText(f"{len(items)} idea{'s' if len(items) != 1 else ''}"
                           if items else "No ideas match. Try fewer words.")  # fmt: skip
        ids = [i.id for i in items]
        self.list.setCurrentRow(ids.index(keep.id) if keep and keep.id in ids else 0)
        self._show()

    def current(self) -> Inspiration | None:
        row = self.list.currentItem()
        if row is None:
            return None
        key = row.data(Qt.ItemDataRole.UserRole)
        return next((i for i in inspirations.load() if i.id == key), None)

    def _show(self, *_) -> None:
        idea = self.current()
        self.use.setEnabled(idea is not None)
        self.random.setEnabled(self.list.count() > 1)
        if idea is None:
            for w in (self.title, self.meta, self.preview):
                w.setText("")
            self.note.hide()
            return
        self.title.setText(idea.title)
        setting = ", ".join(t.replace("-", " ") for t in idea.tags)
        bits = (KIND_LABELS[idea.category], TONE_LABELS[idea.tone], setting)
        self.meta.setText(" · ".join(x for x in bits if x))
        self.preview.setText(idea.idea)
        other = self.kinds and idea.category not in self.kinds
        if other:
            kind = KIND_LABELS[idea.category]
            yours = " and ".join(KIND_NAMES[k] for k in self.kinds)
            self.note.setText(
                f"Written for {KIND_NAMES[idea.category]}: using it changes Type to {kind}."
                if self.switches_type else
                f"Written for {KIND_NAMES[idea.category]}, and this job writes {yours} (step "
                "2, Write script). The writer adapts it, or change the type there."
            )  # fmt: skip
        self.note.setVisible(bool(other))

    def pick_random(self) -> None:
        n = self.list.count()
        if n > 1:
            import random

            rows = [r for r in range(n) if r != self.list.currentRow()]
            self.list.setCurrentRow(random.choice(rows))

    def accept(self) -> None:
        self.chosen = self.current()
        if self.chosen is not None:
            super().accept()
