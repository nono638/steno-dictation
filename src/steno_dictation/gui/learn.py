"""“Learn more” links: a small button that opens a Help topic. Pages keep their own words
short and put the longer explanation in ``gui/help/``; this is the one way to point there.

``topic`` is an id from ``gui/pages/help.py`` ``TOPICS`` (``tests`` check every use)."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QToolButton

from steno_dictation.gui.theme import THEME


class LearnMore(QPushButton):
    """A text link, e.g. ``LearnMore(state, "glossary", "What is WPM?")``."""

    def __init__(self, state, topic: str, text: str = "Learn more", tip: str = ""):
        super().__init__(text)
        self.setProperty("variant", "ghost")
        THEME.bind_icon(self, "ph.question", "text2")
        self.setToolTip(tip or "Opens Help.")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.state, self.topic = state, topic
        self.clicked.connect(self._open)

    def _open(self) -> None:
        self.state.help_requested.emit(self.topic)


class HelpDot(QToolButton):
    """A small “?” button for tight places (next to a field or a heading). ``tip`` is the
    short explanation shown on hover; a click opens the Help topic for the long one."""

    def __init__(self, state, topic: str, tip: str):
        super().__init__()
        self.setProperty("variant", "ghost")
        THEME.bind_icon(self, "ph.question", "text2")
        self.setToolTip(tip + "\n\nClick to read more in Help.")
        self.setAccessibleName("Help: " + tip)
        self.setAutoRaise(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.state, self.topic = state, topic
        self.clicked.connect(self._open)

    def _open(self) -> None:
        self.state.help_requested.emit(self.topic)
