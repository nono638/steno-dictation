"""Page contract and registry.

The app is a guided workflow: a sidebar lists the pages, one page shows at a time. To add a
page, subclass ``Page``, set the class attributes, and decorate it with ``@register``; the
window adds it to the sidebar, the View menu, and the contextual tips panel.

- ``page_id``, ``title``, ``subtitle`` (one sentence under the title), ``icon`` (Phosphor)
- ``step``: its number in the workflow (1, 2, ...), or None for other pages
- ``placement``: where its sidebar entry goes: "top" (above the steps: Set up, Quick start),
  "steps" (numbered), or "bottom" (Settings, Help)
- ``order``: position in the sidebar
- ``editing``: it edits the job; ``set_locked(True)`` turns its editors off during a run
- ``scroll``: content scrolls inside a centered column (forms); False for full-bleed pages
- ``tips``: Markdown for the Tips panel while the page is open
- expert settings: a ``widgets.MoreOptions`` switch on the section they belong to (there's no
  app-wide mode since 2026-11-03)

Pages talk only to ``AppState`` (and ``state.system``), never to each other. To send the user
somewhere else, emit ``state.navigate.emit(page_id)``.
"""

from typing import ClassVar

from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import label

PAGES: dict[str, type["Page"]] = {}
CONTENT_WIDTH = 960  # readable column for form pages


def register(cls: type["Page"]) -> type["Page"]:
    if cls.page_id in PAGES:
        raise ValueError(f"page id '{cls.page_id}' is registered twice")
    PAGES[cls.page_id] = cls
    return cls


class FullColumn(QWidget):
    """A full-bleed page's content: it fills the page, and scrolls only when the window is
    smaller than it can shrink to (``QScrollArea`` would keep its preferred height)."""

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt naming)
        return self.layout().minimumHeightForWidth(width)


class Page(QWidget):
    page_id: ClassVar[str] = ""
    title: ClassVar[str] = ""
    subtitle: ClassVar[str] = ""
    icon: ClassVar[str] = "ph.circle"
    step: ClassVar[int | None] = None
    placement: ClassVar[str] = ""  # "" = "steps" if step else "bottom"
    order: ClassVar[int] = 100
    editing: ClassVar[bool] = False
    scroll: ClassVar[bool] = True
    tips: ClassVar[str] = ""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        head = QVBoxLayout()
        head.setSpacing(SPACE)
        title = f"{self.step}. {self.title}" if self.step else self.title
        head.addWidget(label(title, "h1"))
        if self.subtitle:
            head.addWidget(label(self.subtitle, "subtitle"))
        self.header_row = QHBoxLayout()  # pages may add actions at the right of the title
        self.header_row.addLayout(head, 1)
        self.content = QVBoxLayout()  # pages add their sections here
        self.content.setSpacing(4 * SPACE)
        column = QWidget() if self.scroll else FullColumn()
        column.setObjectName("pageBody")
        col = QVBoxLayout(column)
        col.setContentsMargins(8 * SPACE, 6 * SPACE, 8 * SPACE, 6 * SPACE)
        col.setSpacing(5 * SPACE)
        col.addLayout(self.header_row)
        if self.scroll:  # cards keep their natural height; the column is centered
            col.addLayout(self.content)
            col.addStretch(1)
            column.setMaximumWidth(CONTENT_WIDTH + 16 * SPACE)
            holder = QWidget()
            holder.setObjectName("pageBody")
            h = QHBoxLayout(holder)
            h.setContentsMargins(0, 0, 0, 0)
            h.addStretch(1)
            h.addWidget(column, 100)
            h.addStretch(1)
        else:  # full-bleed: the content fills the page
            col.addLayout(self.content, 1)
        area = QScrollArea(widgetResizable=True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(holder if self.scroll else column)
        outer.addWidget(area)
        state.locked_changed.connect(self.set_locked)

    def set_locked(self, locked: bool) -> None:
        """A run started (True) or ended (False). Editing pages turn their editors off."""
        if self.editing:
            for w in self.editors():
                if hasattr(w, "set_editable"):
                    w.set_editable(not locked)
                else:
                    w.setEnabled(not locked)

    def editors(self) -> list:
        return []

    @classmethod
    def where(cls) -> str:
        return cls.placement or ("steps" if cls.step else "bottom")

    def done(self) -> bool:
        """Whether this workflow step is complete (shown as a check in the sidebar)."""
        return False

    def shown(self) -> None:
        """Called when the user opens the page (refresh lazily here)."""

    def save_settings(self) -> dict:
        return {}

    def restore_settings(self, data: dict) -> None:
        pass
