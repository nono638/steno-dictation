"""The app's own log, crash handling, and startup cleanup (2026-11-01).

``setup(name)`` sends Python ``logging`` to ``<logs>/<name>.log`` (rotating, a few MB) and
installs hooks so an unexpected exception anywhere (the main thread or another thread) is
written there instead of vanishing, which it otherwise would in the windowed app (no console).
``on_crash`` lets the GUI show the problem too. Besides crashes, the app log records what a
person did that matters for troubleshooting (2026-11-03): runs started, stopped, and how they
ended (``JobService``), Set up installs and their results, and every problem shown to the
user (``log_problem``: message and details, keys masked). Run logs, engine worker logs, the
installer's ``install.log``, and Set up's ``setup.log`` are written elsewhere (``<job>/logs/``,
``<logs>/``); ``report.make_report`` collects them all. ``steno`` commands log to ``cli.log``
(``cli.entry``). A native crash (a segfault in a library) can't raise an exception: its stack
goes to ``<name>-crash.log``, as does a frozen window's (``watch_for_hangs``). A failure before
any of this exists is ``launch.py``'s. Audits: ``docs/findings/2026-11-04-logging-audit.md``,
``docs/findings/2026-11-07-tests-and-logging-audit.md``.

``clean_logs()`` applies the retention rule (``LOG_KEEP_DAYS``) at every start. ``clean_temp()``
removes what stopped runs leave behind: they're killed as a tree, so their ``finally`` blocks
never run.
"""

import faulthandler
import logging
import os
import platform
import re
import shutil
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from steno_dictation._paths import APP_NAME, CACHE_DIR, INSTALLED, LOG_DIR, OUTPUT_DIR
from steno_dictation.fileio import atomic_path

_ATOMIC = re.compile(r"^\..+\.[0-9a-f]{8}\.tmp(\.\w+)?$")  # fileio.atomic_path's temp names
LOG_KEEP_DAYS = 120
HANG_S = 60.0  # the window not responding for this long is written down (watch_for_hangs)
# How entries in the shared logs start: the logging format, engine workers, setup.log.
_DATED = re.compile(rb"^(\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}", re.MULTILINE)
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

log = logging.getLogger("steno")
_crash_handlers: list = []
_crash_file = None  # stays open: faulthandler writes to it when the process dies


class _SharedLogHandler(RotatingFileHandler):
    """When the log is full but can't be renamed (another process, or antivirus, has it open),
    keep appending and try again on the next line. The standard handler shifts the old copies
    first, deleting the oldest, then fails on the rename and drops the line, on every line."""

    def doRollover(self) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None
        moving = f"{self.baseFilename}.moving"
        try:
            os.rename(self.baseFilename, moving)
            os.rename(moving, self.baseFilename)
        except FileNotFoundError:
            pass  # nothing to roll over yet
        except OSError:
            self.stream = self._open()
            return
        super().doRollover()


class MaskedFormatter(logging.Formatter):
    """Never let an API key reach a log file, wherever the text came from (a traceback, say)."""

    def format(self, record: logging.LogRecord) -> str:
        from steno_dictation.credentials import redact

        return redact(super().format(record))


def setup(name: str = "app") -> Path:
    """Clear out old logs, log to ``<logs>/<name>.log``, and catch unexpected exceptions and
    native crashes. Returns the log's path."""
    path = LOG_DIR / f"{name}.log"
    root = logging.getLogger()
    removed = 0
    if not any(getattr(h, "_steno", False) for h in root.handlers):
        removed = clean_logs()  # first: a log this process holds open can't be trimmed on Windows
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = _SharedLogHandler(path, maxBytes=2_000_000, backupCount=2,
                                        encoding="utf-8")  # fmt: skip
        except OSError:
            return path  # a read-only place: no log file, but the app still runs
        handler._steno = True
        handler.setFormatter(MaskedFormatter(_LOG_FORMAT))
        root.addHandler(handler)
        _log_info_and_up(root)
        _dump_native_crashes(name)
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    log.info("started (%s): %s", name, describe())
    if removed:
        log.info("removed %d log files older than %d days", removed, LOG_KEEP_DAYS)
    return path


def log_to_stream(stream) -> None:
    """For a run's process: ``logging`` goes to its run log (the entries get their time there)."""
    handler = logging.StreamHandler(stream)
    handler.setFormatter(MaskedFormatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    _log_info_and_up(root)


def _log_info_and_up(root: logging.Logger) -> None:
    root.setLevel(logging.INFO)
    for chatty in ("httpx", "httpcore"):  # a line per Ollama status check otherwise
        logging.getLogger(chatty).setLevel(logging.WARNING)


def _dump_native_crashes(name: str) -> None:
    """A crash inside a library kills the process with no exception to catch. The dated line
    says which start of the program a stack below it belongs to."""
    global _crash_file
    try:
        _crash_file = open(LOG_DIR / f"{name}-crash.log", "a", encoding="utf-8")  # noqa: SIM115
        _crash_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} started\n")
        _crash_file.flush()
        faulthandler.enable(file=_crash_file)
    except (OSError, ValueError):
        pass  # the log itself is what matters; the app still runs


def watch_for_hangs() -> None:
    """Call this every few seconds from the GUI thread. If the calls stop for ``HANG_S`` (the
    window is frozen), every thread's stack goes to the crash log, which is the only evidence
    a hang leaves: nothing crashes, and the person ends it from Task Manager."""
    if _crash_file is not None:
        faulthandler.dump_traceback_later(HANG_S, file=_crash_file)


def stop_watching_for_hangs() -> None:
    faulthandler.cancel_dump_traceback_later()


def note_start() -> None:
    """Say so when the last session didn't end normally: it was force-quit, or Windows or a
    crash ended it, none of which can write anything itself."""
    try:
        if _running_mark().exists():
            log.warning("the app didn't close normally last time")
        _running_mark().touch()
    except OSError:
        pass


def note_closed() -> None:
    log.info("closed normally")
    try:
        _running_mark().unlink(missing_ok=True)
    except OSError:
        pass


def _running_mark() -> Path:
    return LOG_DIR / "app.running"


def clean_logs(days: int = LOG_KEEP_DAYS) -> int:
    """Delete logs not written to for ``days``, and the older entries of logs still in use (the
    app log can go on for years in small steps). What counts as a log: everything in the logs
    folder, and each job's run logs with their job snapshots. Never scripts, recordings, or a
    script's ``writer-log.json``. Files in use stay until next time, and a log problem never
    stops the app. Returns how many files were deleted."""
    from steno_dictation.layout import LOGS

    cutoff = time.time() - days * 86400
    keep_from = time.strftime("%Y-%m-%d", time.localtime(cutoff)).encode()
    removed = 0
    try:
        shared = list(LOG_DIR.glob("*.log*"))
        per_run = [p for pattern in (f"*/{LOGS}/run-*.log", f"*/{LOGS}/job-*.yaml")
                   for p in (OUTPUT_DIR / "jobs").glob(pattern)]  # fmt: skip
    except OSError:
        return 0
    for p in shared + per_run:
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
            elif p in shared:
                _trim_old_entries(p, keep_from)
        except OSError:
            continue  # in use: next time
    return removed


def _trim_old_entries(path: Path, keep_from: bytes) -> None:
    """Drop the entries before the date ``keep_from``. Lines with no date (a traceback, say)
    belong to the dated line above them. A log with no dates is left to its file date."""
    with open(path, "rb") as f:
        first = _DATED.search(f.read(65536))
    if first is None or first.group(1) >= keep_from:
        return  # the usual case: only this much of the file gets read
    data = path.read_bytes()
    start = next((m.start() for m in _DATED.finditer(data) if m.group(1) >= keep_from), len(data))
    with atomic_path(path) as tmp:
        tmp.write_bytes(data[start:])


def describe() -> str:
    """This copy of the app and where it runs, for the top of a log."""
    from steno_dictation import __version__

    where = "installed" if INSTALLED else "source checkout"
    return (f"{APP_NAME} {__version__} ({where}), {platform.platform()}, "
            f"Python {sys.version.split()[0]}")  # fmt: skip


def log_problem(title: str, message: str, details: str = "", warnings=()) -> None:
    """Record a problem shown to the person, so it's still in the log after the window is
    closed. API keys are masked."""
    from steno_dictation.credentials import redact

    text = "\n".join(filter(None, [message, *(f"- {w}" for w in warnings), details]))
    logging.getLogger("steno.shown").warning("%s: %s", title, redact(text))


def on_crash(fn) -> None:
    """``fn(exc)`` is called for unexpected exceptions on the main thread (after logging)."""
    _crash_handlers.append(fn)


def _excepthook(exc_type, exc, tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    log.critical("unexpected error", exc_info=(exc_type, exc, tb))
    sys.__excepthook__(exc_type, exc, tb)  # a terminal, if there is one, should show it too
    for fn in list(_crash_handlers):
        try:
            fn(exc)
        except Exception:  # noqa: BLE001 - a crash handler must never crash
            log.exception("crash handler failed")


def _thread_excepthook(args) -> None:
    log.error("unexpected error in thread %s", getattr(args.thread, "name", "?"),
              exc_info=(args.exc_type, args.exc_value, args.exc_traceback))  # fmt: skip


def clean_temp(max_age_s: float = 3600.0) -> int:
    """Remove temporary folders and files older than ``max_age_s`` that stopped runs left
    behind: ``<cache>/tmp/*`` (engine scratch folders) and the ``.<name>.<hex>.tmp<ext>`` files
    of atomic writes (``fileio``) where the app makes them: cached voice clips, jobs, and
    graded transcripts. Never the whole cache: it holds the model downloads, and this runs at
    every start. Returns how many were removed. Young ones may belong to a run in progress, so
    they stay."""
    removed, now = 0, time.time()
    tmp = CACHE_DIR / "tmp"
    found = list(tmp.iterdir()) if tmp.is_dir() else []
    for base in (CACHE_DIR / "voices", OUTPUT_DIR / "jobs", OUTPUT_DIR / "practice"):
        if base.is_dir():
            found += [f for f in base.rglob(".*.tmp*") if _ATOMIC.match(f.name)]
    for p in found:
        try:
            if now - p.stat().st_mtime < max_age_s:
                continue
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            removed += 1
        except OSError:
            continue  # in use: next time
    return removed
