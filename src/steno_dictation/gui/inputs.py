"""Drop-down lists and number boxes that the mouse wheel doesn't change (2026-12-24): Qt changes
the one under the pointer, so scrolling a page silently picked another recording to grade
against. The wheel scrolls the page instead; an open list still scrolls. Use these, never the
plain Qt ones (test_gui_parts checks)."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSpinBox


class _NoWheel:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # the wheel doesn't take the focus either

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        event.ignore()  # the page under it scrolls


class ComboBox(_NoWheel, QComboBox):
    pass


class SpinBox(_NoWheel, QSpinBox):
    pass


class DoubleSpinBox(_NoWheel, QDoubleSpinBox):
    pass
