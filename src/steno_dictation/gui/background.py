"""Run slow, non-GPU calls (Ollama status, hardware probe) off the GUI thread.

``run_in_background(fn, on_done)`` calls ``fn()`` on a worker thread and then
``on_done(result, error)`` on the GUI thread, via a queued signal. If the receiver was deleted
meanwhile (a closed pane), the result is dropped.
"""

import logging
import threading

from PySide6.QtCore import QObject, Qt, Signal


class _Relay(QObject):
    finished = Signal(object, object)


_pending: set[_Relay] = set()  # keep relays alive until they deliver


def run_in_background(fn, on_done) -> None:
    relay = _Relay()
    _pending.add(relay)

    def deliver(result, error):
        _pending.discard(relay)
        relay.deleteLater()  # here, on the GUI thread; its connection would keep it for good
        try:
            on_done(result, error)
        except RuntimeError as e:  # the receiving widget was deleted
            if "already deleted" not in str(e) and "has been deleted" not in str(e):
                raise

    relay.finished.connect(deliver, Qt.ConnectionType.QueuedConnection)

    def work():
        try:
            result, error = fn(), None
        except Exception as e:
            result, error = None, e
            logging.getLogger("steno.gui").warning(
                "%s failed: %s: %s", getattr(fn, "__name__", "background work"),
                type(e).__name__, e)  # fmt: skip
        relay.finished.emit(result, error)

    threading.Thread(target=work, daemon=True, name="gui-background").start()


CANCELLED = object()  # ``wait_for``: the person pressed Cancel
SHOW_AFTER_S = 0.15  # most calls are quicker than this: no window flashes up


def wait_for(parent, fn, text: str):
    """``fn()`` on another thread, for something that must be known before going on. If it takes
    a moment, a small window says what's happening: the app keeps drawing and answering, and
    nothing behind that window can be clicked. Returns what ``fn`` returned (or raises what it
    raised), or ``CANCELLED``."""
    from PySide6.QtWidgets import (
        QDialog,
        QHBoxLayout,
        QLabel,
        QProgressBar,
        QPushButton,
        QVBoxLayout,
    )

    answer, came = [], threading.Event()

    def work():
        try:
            answer.append((fn(), None))
        except Exception as e:  # noqa: BLE001 - raised again below, on the GUI thread
            answer.append((None, e))
        came.set()

    dlg = None
    run_in_background(work, lambda *_: dlg is not None and dlg.accept())
    if not came.wait(SHOW_AFTER_S):
        dlg = QDialog(parent)
        dlg.setWindowTitle("One moment")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(text))
        bar = QProgressBar()
        bar.setRange(0, 0)
        lay.addWidget(bar)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)  # a second Enter or Space on the button that opened this
        cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # window mustn't cancel it (Esc does)
        cancel.clicked.connect(dlg.reject)
        row.addWidget(cancel)
        lay.addLayout(row)
        dlg.setMinimumWidth(320)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()
        if not came.is_set():
            return CANCELLED
    result, error = answer[0]
    if error is not None:
        raise error
    return result


class GarbageCollector(QObject):
    """Run Python's cyclic garbage collector on the GUI thread only.

    Left alone, a collection can start on any thread, often a busy background thread (e.g.
    while importing a large library), and destroy Qt objects there, which crashes Qt. So
    automatic collection is turned off and done here, on a timer, when it's due (the pattern
    Calibre uses)."""

    _installed = None

    def __init__(self, parent=None, interval_ms: int = 500):
        super().__init__(parent)
        import gc

        from PySide6.QtCore import QTimer

        self._gc = gc
        self._threshold = gc.get_threshold()
        gc.disable()
        self._timer = QTimer(self, interval=interval_ms)
        self._timer.timeout.connect(self.check)
        self._timer.start()

    def check(self) -> None:
        counts = self._gc.get_count()
        for gen in (2, 1, 0):
            if counts[gen] > self._threshold[gen]:
                self._gc.collect(gen)
                break


def install_gc_guard(app) -> GarbageCollector:
    """Once per process, owned by the QApplication."""
    if GarbageCollector._installed is None:
        GarbageCollector._installed = GarbageCollector(app)
    return GarbageCollector._installed
