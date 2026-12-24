"""Run one job in its own process and report progress as JSON lines (used by ``JobService``).

    python -m steno_dictation.service.runner JOB.yaml OUT_DIR [--scripts-only] [--regenerate]
        [--rerecord]

Protocol:
- The runner waits for ``go`` on stdin before doing anything, so the parent can first put it
  in a process tree (``proctree``) that nothing it spawns can escape.
- Then one JSON object per line on stdout: ``{"type": "log", "text": ...}``, the structured
  events from ``run_job`` (``phase``, ``llm``, ``engine``, ``item``, ``script``), and finally
  ``done`` (``out_dir``) or ``error`` (``message`` in plain English, ``details`` = the
  traceback, ``error_kind``: see ``errors.explain``); ``warning`` (``text``) for problems a run
  survives. The exit code is 0 only after ``done``.
- stdout is claimed for the protocol before heavy imports; anything libraries print goes to
  stderr, which the parent sends to a log file. Log lines, phases, and the item being worked on
  are copied there too. Everything Python writes there starts with the time (``Stamped``), the
  log opens with the app's version and the computer, with its free memory
  (``system.describe_hardware``), and warnings take one line, not two (2026-11-03). ``logging``
  and a native crash's stack go there too (2026-11-04).
- If the parent process dies, the runner exits within a second (on Windows the parent's
  kill-on-close Job Object already does this). It does NOT watch stdin for EOF: on Windows a
  thread blocked reading the stdin pipe deadlocks DLL loading in other threads (numpy's
  import hung forever), because synchronous I/O on a handle is serialized.
"""

import argparse
import faulthandler
import json
import os
import sys
import threading
import time
import traceback
import warnings
from pathlib import Path


class Stamped:
    """A text stream that starts every line with the time of day ("14:03:27 ")."""

    def __init__(self, stream):
        self._stream, self._fresh = stream, True

    def write(self, s: str) -> int:
        out = []
        for part in s.splitlines(keepends=True):
            if self._fresh:
                out.append(time.strftime("%H:%M:%S "))
            out.append(part)
            self._fresh = part.endswith("\n")
        try:
            self._stream.write("".join(out))
        except (OSError, ValueError):
            pass  # a full disk, say: the log must not hide the error, or end the run
        return len(s)

    def flush(self) -> None:
        try:
            self._stream.flush()
        except (OSError, ValueError):
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _one_line_warning(message, category, filename, lineno, line=None) -> str:
    return f"warning: {category.__name__}: {message} ({Path(filename).name}:{lineno})\n"


def claim_stdout():
    """Move the protocol onto a private copy of fd 1 and point fd 1 at stderr."""
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    sys.stdout.flush()
    os.dup2(2, 1)
    sys.stdout = sys.stderr = Stamped(sys.stderr)
    return proto


def _exit_when_parent_goes() -> None:
    import psutil

    parent = psutil.Process().parent()
    if parent is None:
        return
    while True:
        time.sleep(1.0)
        try:
            alive = parent.is_running() and parent.status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            alive = False
        if not alive:  # is_running() also checks the create time: PID reuse can't fool it
            print("the app is gone: stopping this run", file=sys.stderr, flush=True)
            os._exit(3)


def _keep_everything_in_the_log() -> None:
    """A native crash's stack, and ``logging``, go to the run log too."""
    from steno_dictation.applog import log_to_stream

    faulthandler.enable()
    log_to_stream(sys.stderr)


def _log_line(kind: str, data: dict) -> str | None:
    """What a progress event adds to the run log; ``None`` for the frequent ones."""
    if kind == "log":
        return str(data.get("text", ""))
    if kind == "phase":
        return f"--- {data.get('name')}: {data.get('items')} to do"
    if kind == "item":
        return f"{data.get('phase')}: {data.get('label')} ({data.get('index', 0) + 1} of " \
               f"{data.get('total')})"  # fmt: skip
    if kind == "engine":
        return f"engine: {data.get('name')}"
    if kind == "llm":
        return f"script writer: {data.get('provider')}, {data.get('model')}"
    return None


def main(argv: list[str] | None = None) -> int:
    proto = claim_stdout()
    p = argparse.ArgumentParser(prog="steno_dictation.service.runner")
    p.add_argument("job", type=Path)
    p.add_argument("out_dir", type=Path)
    p.add_argument("--scripts-only", action="store_true")
    p.add_argument("--regenerate", action="store_true")
    p.add_argument("--rerecord", action="store_true")
    args = p.parse_args(argv)
    lock = threading.Lock()

    def emit(kind: str, **data) -> None:
        line = json.dumps({"type": kind, **data}, default=str)
        with lock:
            proto.write(line + "\n")
            proto.flush()
        note = _log_line(kind, data)
        if note is not None:
            print(note, file=sys.stderr, flush=True)

    if sys.stdin.readline().strip() != "go":
        return 2
    threading.Thread(target=_exit_when_parent_goes, daemon=True).start()
    warnings.formatwarning = _one_line_warning
    try:
        from steno_dictation.applog import describe
        from steno_dictation.awake import awake
        from steno_dictation.jobs import load_job, run_job
        from steno_dictation.service.system import describe_hardware

        _keep_everything_in_the_log()
        print(f"{describe()}\njob: {args.job.name}" + "".join(
            f", {flag}" for flag in ("scripts_only", "regenerate", "rerecord")
            if getattr(args, flag)), file=sys.stderr, flush=True)  # fmt: skip
        try:
            print("\n".join(describe_hardware()), file=sys.stderr, flush=True)
        except Exception as e:  # noqa: BLE001 - a sensor hiccup must not stop the run
            print(f"couldn't describe the hardware: {type(e).__name__}: {e}", file=sys.stderr)
        job = load_job(args.job)
        with awake():  # a run can take an hour with nobody at the computer
            out = run_job(job, args.out_dir, scripts_only=args.scripts_only,
                          regenerate=args.regenerate, rerecord=args.rerecord,
                          log=lambda s: emit("log", text=str(s)), events=emit)  # fmt: skip
        emit("done", out_dir=str(out))
        print("done", file=sys.stderr, flush=True)
        return 0
    except Exception as e:
        from steno_dictation.credentials import redact
        from steno_dictation.errors import explain

        print(redact(traceback.format_exc()), file=sys.stderr, flush=True)
        why = explain(e)
        print(f"failed: {why.message}", file=sys.stderr, flush=True)
        emit("error", message=why.message, details=why.details, error_kind=why.kind)
        return 1


if __name__ == "__main__":
    sys.exit(main())
