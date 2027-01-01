"""What this app spent on rented GPUs, and which RunPod jobs it has open (docs/runpod-plan.md).

Two small files in the data folder's ``runpod/`` (``folder()``), both written atomically, since
a Stop can kill a run at any moment:

- ``spend.json``: one entry per run that rented a GPU, and per calendar month it spent in (when,
  job, seconds, dollars), so each month's limit counts its own spending. Counted by the app
  (``rental.Rental``), because RunPod's billing history lags by hours and the monthly limit can't
  wait for it. It's an estimate on the high side; RunPod's figures are the bill.
- ``open-jobs.json``: jobs sent to RunPod and not yet finished. An entry is written *before* the
  job is sent, so whatever kills the run, the next one to look (the app after a Stop, the app's
  next start, the next run) knows what to cancel (``rental.cancel_leftovers``).

``choices.json`` next to them holds the user's choices (GPU, monthly limit, ...) for the run's
own process and ``steno batch``; the GUI writes it (``save_choices``). No keys in any of them.
"""

import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from steno_dictation import _paths
from steno_dictation.errors import UserError
from steno_dictation.fileio import REPLACE_WAITS_S, atomic_write_text
from steno_dictation.service.locks import FileLock, LockBusy

log = logging.getLogger("steno.runpod")


class LedgerUnreadable(UserError):
    """The record of what was spent is there but can't be read: a monthly limit can't be kept."""


def folder() -> Path:
    return (_paths.DATA_DIR if _paths.INSTALLED else _paths.CACHE_DIR) / "runpod"


def ledger_path() -> Path:
    return folder() / "spend.json"


@contextmanager
def _one_at_a_time():
    """The window (cleaning up at its start) and a run's process may change these files at the
    same moment; a job dropped from the open list would never be cancelled."""
    lock = FileLock(folder() / "files.lock")
    try:
        lock.acquire("rented GPU records", wait_s=5.0)
    except (LockBusy, OSError):
        log.warning("the rented GPU records are busy; going on without the lock")
    try:
        yield
    finally:
        lock.release()


def used() -> bool:
    """Has this copy of the app ever sent work to RunPod? (If not, nothing asks RunPod.)"""
    return ledger_path().exists() or (folder() / "open-jobs.json").exists()


def _read(path: Path) -> str:
    """The text of one of the files. Antivirus or a backup may have it open for a moment (as in
    ``fileio``): given up on at once, ``remember`` would start the open list over without the
    other jobs, and ``add`` would leave out what was just spent."""
    for wait in REPLACE_WAITS_S:
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            time.sleep(wait)
    return path.read_text(encoding="utf-8")


# --- spending ------------------------------------------------------------------------------------
def _ledger() -> list[dict]:
    path = ledger_path()
    if not path.exists():
        return []
    try:
        runs = json.loads(_read(path))["runs"]
        for r in runs:
            float(r["when"]), float(r["dollars"])
        return runs
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise LedgerUnreadable(
            "The app's record of what it has spent on RunPod can't be read, so it can't keep to "
            f"your monthly limit. Delete this file to start a new record, then try again: {path}"
        ) from e


def add(run: str, job: str, seconds: float, dollars: float) -> None:
    """Count ``seconds`` of rented GPU time (``dollars``) to the run ``run``. A damaged record
    doesn't cost the work just paid for: it's left as it is, and stops the next job if there's
    a monthly limit (``month_spent``)."""
    with _one_at_a_time():
        try:
            runs = _ledger()
        except LedgerUnreadable:
            log.error("$%.4f of rented GPU time couldn't be added to the damaged record", dollars)
            return
        now = time.time()
        entry = next((r for r in runs if r.get("run") == run and _month(r["when"]) == _month(now)),
                     None)  # fmt: skip
        if entry is None:
            entry = {"run": run, "when": now, "job": job, "seconds": 0.0, "dollars": 0.0}
            runs.append(entry)
        entry["seconds"] = round(entry["seconds"] + seconds, 1)
        entry["dollars"] = round(entry["dollars"] + dollars, 5)
        atomic_write_text(ledger_path(), json.dumps({"runs": runs}, indent=1))


def _month(when: float | None) -> tuple:
    return time.localtime(when)[:2]


def month_spent(now: float | None = None) -> float:
    """Dollars spent in this calendar month (this computer's clock, this copy of the app)."""
    return sum(r["dollars"] for r in _ledger() if _month(r["when"]) == _month(now))


def last_run() -> dict | None:
    """The newest run's entry, with what it spent in all its months."""
    runs = _ledger()
    if not runs:
        return None
    last = max(runs, key=lambda r: r["when"])
    parts = [r for r in runs if r is last or r.get("run") == last.get("run") is not None]
    return {**last, "seconds": round(sum(r.get("seconds", 0.0) for r in parts), 1),
            "dollars": round(sum(r["dollars"] for r in parts), 5)}  # fmt: skip


# --- open jobs -----------------------------------------------------------------------------------
def open_jobs() -> list[dict]:
    try:
        jobs = json.loads(_read(folder() / "open-jobs.json"))["jobs"]
        return [j for j in jobs if isinstance(j, dict) and j.get("token") and j.get("endpoint")]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("the list of open RunPod jobs can't be read; RunPod's own time limits apply")
        return []


def _write_jobs(jobs: list[dict]) -> None:
    atomic_write_text(folder() / "open-jobs.json", json.dumps({"jobs": jobs}, indent=1))


def remember(job: dict) -> dict:
    """Add an open job, or update it (same ``token``). Returns it."""
    job.setdefault("token", uuid.uuid4().hex)
    job.setdefault("owner", _me())
    with _one_at_a_time():
        _write_jobs([j for j in open_jobs() if j["token"] != job["token"]] + [job])
    return job


def forget(job: dict) -> None:
    with _one_at_a_time():
        jobs = open_jobs()
        left = [j for j in jobs if j["token"] != job["token"]]
        if len(left) != len(jobs):
            _write_jobs(left)


def _me() -> list:
    import psutil

    return [os.getpid(), psutil.Process().create_time()]


def is_mine(job: dict) -> bool:
    """Whether this process sent the job."""
    return job.get("owner", [None])[:1] == [os.getpid()] and owner_running(job)


def owner_running(job: dict) -> bool:
    """The process that sent this job is still there (and still its own to finish). The start
    time tells a reused process number apart."""
    import psutil

    try:
        pid, started = job["owner"]
        return abs(psutil.Process(int(pid)).create_time() - float(started)) < 1.0
    except (psutil.Error, KeyError, TypeError, ValueError):
        return False


# --- the user's choices, for the run's process ---------------------------------------------------
def save_choices(choices: dict) -> None:
    atomic_write_text(folder() / "choices.json", json.dumps(choices, indent=1))


def saved_choices() -> dict:
    """The user's RunPod choices (defaults for what's missing, unreadable, or out of range)."""
    from steno_dictation.service import runpod

    try:
        saved = json.loads(_read(folder() / "choices.json"))
    except (OSError, ValueError):
        saved = None
    return runpod.choices(saved if isinstance(saved, dict) else None)
