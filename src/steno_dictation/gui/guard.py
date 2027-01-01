"""The second press of a double-click, when the first one changed what's under the pointer.

People double-click buttons out of habit. The first press deletes a row and the next row moves
up under the pointer; or it opens the next page, whose own button is in the same spot; or
"Install" becomes "Cancel". The second press must not count then (2026-12-31).
"""

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget

SAME_SPOT_PX = 6
MARK = "steno_press"  # a property on the button pressed last (a pointer or id could be reused)


class DoubleClickGuard(QObject):
    """Watches the mouse presses that reach ``window``. One is dropped if it comes within a
    double-click of a press on a button, in the same spot, and that button isn't there now or
    says something else. It listens to the window's handle, not to the whole application: only
    input goes through there, so nothing gets slower."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self._pressed, self._text = 0, ""  # the last button pressed (its mark) and what it said
        self._on_button, self._when, self._where = False, 0, QPointF()
        window.windowHandle().installEventFilter(self)

    def eventFilter(self, _handle, event) -> bool:  # noqa: N802 (Qt naming)
        if event.type() not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            return False
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        button = self._button_at(event.position())
        moved = (event.position() - self._where).manhattanLength()
        waited = event.timestamp() - self._when  # when it was pressed, however late it's handled
        quick = 0 <= waited < QApplication.doubleClickInterval() and moved <= SAME_SPOT_PX
        same = (button is not None and button.property(MARK) == self._pressed
                and button.text() == self._text)  # fmt: skip
        self._when, self._where = event.timestamp(), event.position()
        if quick and self._on_button and not same:
            return True  # and so is a third press right after it: it's compared with the first
        self._on_button = button is not None
        if button is not None:
            self._pressed += 1
            button.setProperty(MARK, self._pressed)
            self._text = button.text()
        return False

    def _button_at(self, pos: QPointF) -> QAbstractButton | None:
        w = self._window.childAt(pos.toPoint())
        while w is not None and not isinstance(w, QAbstractButton):
            w = w.parentWidget()
        return w
