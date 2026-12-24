"""Drop-down lists and number boxes that the mouse wheel doesn't change (2026-12-24): Qt changes
the one under the pointer, so scrolling a page silently picked another recording to grade
against. The wheel scrolls the page instead; an open list still scrolls. Use these, never the
plain Qt ones (test_gui_parts checks)."""

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSlider,
    QComboBox,
    QDoubleSpinBox,
    QSlider,
    QSpinBox,
    QStyle,
    QStyleOptionSlider,
)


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


class Timeline(_NoWheel, QSlider):
    """The place in a recording, in ms. ``seek``: the user wants to be there. Dragging the
    handle works as usual; a click beside it jumps there (Qt moves one page), and the arrow
    keys and Page Up / Down go 5 and 15 seconds."""

    seek = Signal(int)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSingleStep(5_000)
        self.setPageStep(15_000)
        self.sliderMoved.connect(self.seek)
        self.actionTriggered.connect(self._stepped)

    def _stepped(self, action: int) -> None:
        if action != QAbstractSlider.SliderAction.SliderMove.value:  # that's a drag, or setValue
            self.seek.emit(self.sliderPosition())  # value() is still the old place

    def _part(self, part) -> QRect:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option, part, self)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        at = event.position().toPoint()
        handle = self._part(QStyle.SubControl.SC_SliderHandle)
        if event.button() != Qt.MouseButton.LeftButton or handle.contains(at):
            super().mousePressEvent(event)
            return
        groove = self._part(QStyle.SubControl.SC_SliderGroove)
        self.setValue(QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), at.x() - groove.x() - handle.width() // 2,
            groove.width() - handle.width()))  # fmt: skip
        self.seek.emit(self.value())
        event.accept()
