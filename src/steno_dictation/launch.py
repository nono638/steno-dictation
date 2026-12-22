r"""What the shortcuts start (2026-11-07). The app has no console when it's installed, so if it
can't even start (a library antivirus quarantined, a broken upgrade), Python would exit with
nothing on screen and nothing in any log, and Report a problem can't help: it's inside the app.
This module imports nothing heavy until it can record that failure and say so.

An installed copy also checks that Setup finished its environment first (2026-11-11): Setup
deletes ``venv\.steno-ok`` before it changes anything and writes it back only when the
download succeeded and the libraries load. Without it (Setup still running, stopped, or
failed) the app would start on a half-installed environment, or lock files Setup is
replacing."""

import sys
import time
import traceback
from pathlib import Path

from steno_dictation._paths import INSTALLED, LOG_DIR

TITLE = "Steno Dictation Generator"
READY_MARKER = ".steno-ok"  # installer/setup-env.cmd writes it in the environment's folder
UNFINISHED = (
    f"{TITLE}'s Setup hasn't finished installing the app's components (it may still be "
    "running, or it was stopped or failed), so the app can't start yet. Wait for Setup to "
    "finish, or run Setup again to repair it; your jobs and recordings are kept."
)


def _record(text: str):
    """Add the failure to ``startup-crash.log``; returns its path, or None if it can't."""
    path = LOG_DIR / "startup-crash.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} couldn't start\n{text}\n")
        return path
    except OSError:
        return None


def _show(message: str) -> None:
    """Windows' own message box: Qt may be the thing that won't load."""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)  # MB_ICONERROR
    except (OSError, AttributeError):  # not Windows
        if sys.stderr is not None:
            print(message, file=sys.stderr)


def setup_unfinished() -> bool:
    """An installed copy running in an environment Setup didn't finish (no marker in it)."""
    if not INSTALLED or sys.prefix == sys.base_prefix:  # a checkout, or not in an environment
        return False
    return not (Path(sys.prefix) / READY_MARKER).is_file()


def main(argv: list[str] | None = None) -> int:
    if setup_unfinished():
        _record(f"Setup unfinished: no {READY_MARKER} in {sys.prefix}")
        _show(UNFINISHED)
        return 1
    try:
        from steno_dictation.gui.app import main as app_main

        return app_main(argv)
    except Exception:  # noqa: BLE001 - whatever it was, the person has to be told
        where = _record(traceback.format_exc())
        _show(
            f"{TITLE} couldn't start. Run its Setup again to repair it; your jobs and recordings "
            "are kept. If that doesn't help, send us this file: "
            + (str(where) if where else "(it couldn't be saved)")
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
