"""Keeping Windows from going to sleep by itself while the app works (closing the lid or picking
Sleep still works, and the screen may turn off).

``with awake():`` around the work, or ``start()`` and ``stop()`` from one thread when the work
ends in a callback. Windows ties the request to the thread and drops it when the thread or the
process ends, a Stop included. It keeps one state per thread, not a count, so the count is kept
here: work inside other work doesn't end the outer one's request (2026-12-24).
"""

import sys
import threading
from contextlib import contextmanager

_CONTINUOUS, _SYSTEM = 0x80000000, 0x00000001
_held = threading.local()  # .count: this thread's requests that haven't ended


def _set_state(flags: int) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(flags)


def start() -> None:
    """Stay awake until this thread calls ``stop()`` as many times as ``start()``."""
    _held.count = getattr(_held, "count", 0) + 1
    if _held.count == 1:
        _set_state(_CONTINUOUS | _SYSTEM)


def stop() -> None:
    count = getattr(_held, "count", 0)
    if count:
        _held.count = count - 1
        if count == 1:
            _set_state(_CONTINUOUS)


@contextmanager
def awake():
    start()
    try:
        yield
    finally:
        stop()
