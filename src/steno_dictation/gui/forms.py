"""Editors built from the settings registry: each job dataclass field's type and metadata
(help, lo/hi, choices) decide its widget, tooltip, and range, so a new setting in ``jobs.py``
gets a working editor without GUI changes.

``FieldEditor``: one field -> one widget. ``FieldForm``: several fields of one record.
Lists of records are edited with ``widgets.RecordList``.
"""

import types
import typing
from dataclasses import MISSING, fields

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from steno_dictation.gui.inputs import ComboBox, DoubleSpinBox, SpinBox


def rich_tip(text: str) -> str:
    """Hover text as rich text, so Qt wraps long explanations instead of one wide line."""
    if not text or text.lstrip().startswith("<"):
        return text
    import html

    return f"<qt>{html.escape(text[0].upper() + text[1:])}</qt>"


def number(value, default, kind=float):
    """A setting from the job as a number. A hand-edited job may say ``minutes: null`` or
    text: use the default then (the job's problems show elsewhere)."""
    if isinstance(value, bool):
        return default
    try:
        return kind(value)
    except (TypeError, ValueError, OverflowError):  # (inf, or 400 digits)
        return default


class CleanDoubleSpinBox(DoubleSpinBox):
    """Shows 225 and 5.5, not 225.00 and 5.50."""

    def textFromValue(self, value: float) -> str:  # noqa: N802 (Qt naming)
        return f"{value:.{self.decimals()}f}".rstrip("0").rstrip(".")


def field_info(cls, name: str) -> tuple[type, object, dict]:
    """(base type, default, metadata). ``float | None`` -> float; ``list[float]`` -> list."""
    f = next(f for f in fields(cls) if f.name == name)
    tp = f.type
    if isinstance(tp, types.UnionType) or typing.get_origin(tp) is typing.Union:
        tp = next(a for a in typing.get_args(tp) if a is not type(None))
    tp = typing.get_origin(tp) or tp
    default = f.default if f.default is not MISSING else f.default_factory()  # type: ignore
    return tp, default, dict(f.metadata)


def nullable(cls, name: str) -> bool:
    f = next(f for f in fields(cls) if f.name == name)
    return type(None) in typing.get_args(f.type)


class FieldEditor(QObject):
    """A widget for one field. ``changed`` carries the new value (None = use the default)."""

    changed = Signal(object)

    def __init__(self, cls, name: str, multiline: bool = False, choices=None,
                 none_label: str = "(default)", labels: dict | None = None,
                 live: bool = True, parent=None):  # fmt: skip
        """``live``: report text as it is typed; False reports it when editing finishes (for
        values others depend on, like a draft set's name)."""
        super().__init__(parent)
        self.name = name
        self.tp, self.default, self.meta = field_info(cls, name)
        self.optional = nullable(cls, name)
        choices = choices if choices is not None else self.meta.get("choices")
        tip = self.meta.get("help", "")
        if choices is not None:
            w = ComboBox(editable=bool(self.meta.get("editable_choices")))
            if self.optional:
                w.addItem(none_label, None)
            for c in choices:
                w.addItem((labels or {}).get(c, str(c)), c)
            self._own_items = w.count()
            w.currentIndexChanged.connect(lambda _: self.changed.emit(self.value()))
        elif self.tp is bool:
            w = QCheckBox()
            w.toggled.connect(lambda _: self.changed.emit(self.value()))
        elif self.tp in (int, float) and "lo" in self.meta:
            w = SpinBox() if self.tp is int else CleanDoubleSpinBox(decimals=2)
            lo, hi = self.meta["lo"], self.meta["hi"]
            step = 1 if self.tp is int else (5 if hi - lo >= 100 else 0.5 if hi - lo >= 20
                                             else 0.1)  # fmt: skip
            w.setSingleStep(step)
            # an optional number shows "default" one step below its minimum
            w.setRange(lo - step if self.optional else lo, hi)
            if self.optional:
                w.setSpecialValueText(none_label if none_label != "(default)" else "default")
            w.valueChanged.connect(lambda _: self.changed.emit(self.value()))
        elif self.tp is int:  # unbounded int (seeds): a line edit, blank = default
            w = QLineEdit(placeholderText="default" if self.optional else "")
            w.editingFinished.connect(lambda: self.changed.emit(self.value()))
        elif self.tp is list:  # list of numbers (temperatures)
            w = QLineEdit(placeholderText="auto")
            w.editingFinished.connect(lambda: self.changed.emit(self.value()))
        elif multiline:
            w = QPlainTextEdit()
            w.setTabChangesFocus(True)
            w.textChanged.connect(lambda: self.changed.emit(self.value()))
        else:
            w = QLineEdit(placeholderText="default" if self.optional else "")
            if live:
                w.textEdited.connect(lambda _: self.changed.emit(self.value()))
            else:
                w.editingFinished.connect(lambda: self.changed.emit(self.value()))
        w.setToolTip(rich_tip(tip))
        self.widget = w

    def value(self):
        w = self.widget
        if isinstance(w, QComboBox):
            data = w.currentData()
            return data if data is not None or not w.isEditable() else (w.currentText() or None)
        if isinstance(w, QCheckBox):
            return w.isChecked()
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            if self.optional and w.value() < self.meta["lo"]:
                return None
            v = w.value()
            return int(v) if self.tp is int else round(float(v), 3)
        if isinstance(w, QPlainTextEdit):
            return w.toPlainText()
        text = w.text().strip()
        if self.tp is list:
            try:
                return [float(t) for t in text.replace(",", " ").split()] or None
            except ValueError:
                return text  # left as typed; validation reports it
        if self.tp is int:
            try:
                return int(text) if text else None
            except ValueError:
                return text
        return text if text or not self.optional else None

    def set_value(self, v) -> None:
        w = self.widget
        w.blockSignals(True)
        try:
            if v is None and not self.optional:
                v = self.default
            if isinstance(w, QComboBox):
                while w.count() > self._own_items:  # an unknown value added for the last one
                    w.removeItem(w.count() - 1)
                i = w.findData(v)
                if i < 0 and v is not None:
                    w.addItem(str(v), v)  # keep unknown values visible (validation flags them)
                    i = w.count() - 1
                w.setCurrentIndex(max(i, 0))
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, (QSpinBox, QDoubleSpinBox)):
                v = number(v, w.minimum(), self.tp)
                w.setValue(max(w.minimum(), min(v, w.maximum())))  # more than Qt's numbers hold
            elif isinstance(w, QPlainTextEdit):
                if w.toPlainText() != (v or ""):
                    w.setPlainText(v or "")
            elif self.tp is list:
                w.setText(" ".join(f"{x:g}" for x in v) if isinstance(v, list) else str(v or ""))
            else:
                w.setText("" if v is None else str(v))
        finally:
            w.blockSignals(False)


class FieldForm(QWidget):
    """Several fields of the record at ``path`` in ``AppState.job``, each with its label above
    it and, optionally, a caption below. Checkboxes carry their label themselves."""

    def __init__(self, state, cls, path: tuple, names, multiline=(), source="", labels=None,
                 captions=None, choice_labels=None, parent=None):  # fmt: skip
        super().__init__(parent)
        self.state, self.path, self.source = state, path, source
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.editors: dict[str, FieldEditor] = {}
        self.captions: dict[str, QLabel] = {}
        for name in names:
            ed = FieldEditor(cls, name, multiline=name in multiline, parent=self,
                             labels=(choice_labels or {}).get(name))  # fmt: skip
            ed.changed.connect(lambda v, n=name: self._edited(n, v))
            text = (labels or {}).get(name) or name.replace("_", " ").capitalize()
            box = QVBoxLayout()
            box.setSpacing(4)
            if isinstance(ed.widget, QCheckBox):
                ed.widget.setText(text)
            else:
                lab = QLabel(text)
                lab.setProperty("role", "label")
                lab.setToolTip(ed.widget.toolTip())
                box.addWidget(lab)
            box.addWidget(ed.widget)
            caption = (captions or {}).get(name)
            if caption is not None:
                cap = QLabel(caption)
                cap.setWordWrap(True)
                cap.setProperty("role", "caption")
                if isinstance(ed.widget, QCheckBox):
                    cap.setContentsMargins(26, 0, 0, 0)  # line up with the checkbox text
                box.addWidget(cap)
                self.captions[name] = cap
            lay.addLayout(box)
            self.editors[name] = ed
        self.refresh()

    def _edited(self, name: str, value) -> None:
        if value != self.state.get(*self.path, name, default=self.editors[name].default):
            self.state.set((*self.path, name), value, self.source)  # (else only left the field)

    def refresh(self) -> None:
        for name, ed in self.editors.items():
            ed.set_value(self.state.get(*self.path, name))

    def set_editable(self, on: bool) -> None:
        for ed in self.editors.values():
            ed.widget.setEnabled(on)
