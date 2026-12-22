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
        try:
            on_done(result, error)
        except RuntimeError as e:  # the receiving widget was deleted
            if "already deleted" not in str(e):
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
