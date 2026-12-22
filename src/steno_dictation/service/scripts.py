"""Scripts from earlier sessions (requested 2026-10-22). The app shows the scripts written in
this session; older ones are kept on disk, never reused silently, and deleted after a while
if the user wants that.

- A job's drafts live in ``<job>/scripts/<name>/``. Before a run, drafts left there by an
  earlier session (and not opened again in this one) move to
  ``<job>/earlier-scripts/<YYYYMMDD-HHMMSS>/<name>/``, so the run writes new ones instead of
  reusing old scripts from another setup.
- ``prune`` deletes script folders (drafts and earlier scripts) of every job that haven't
  changed in ``days``. It only removes folders that hold a ``script.txt``, under
  ``<jobs>/<job>/scripts/`` or ``<jobs>/<job>/earlier-scripts/<stamp>/``: never recordings,
  audio, or anything else.
- ``tidy_jobs`` converts job folders made by earlier versions to today's layout (``layout``).
"""

import shutil
import time
from pathlib import Path

from steno_dictation.layout import EARLIER, SCRIPT, SCRIPTS, migrate_job

EARLIER_DIR = EARLIER
DEFAULT_KEEP_DAYS = 180


def modified(folder: Path) -> float:
    """When anything in a script folder last changed (an edit counts)."""
    times = [p.stat().st_mtime for p in Path(folder).iterdir() if p.is_file()]
    return max(times, default=Path(folder).stat().st_mtime)


def archive(folders: list[Path], out_dir: Path, now: float | None = None) -> list[Path]:
    """Move draft folders to ``<out_dir>/earlier-scripts/<stamp>/``. Returns the new paths."""
    if not folders:
        return []
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    dest_root = Path(out_dir) / EARLIER_DIR / stamp
    dest_root.mkdir(parents=True, exist_ok=True)
    moved = []
    for folder in folders:
        folder = Path(folder)
        dest = dest_root / folder.name
        n = 2
        while dest.exists():
            dest = dest_root / f"{folder.name}-{n}"
            n += 1
        shutil.move(str(folder), str(dest))
        moved.append(dest)
    return moved


def script_folders(jobs_dir: Path) -> list[Path]:
    """Every draft and earlier-script folder of every job (folders holding a script.txt)."""
    jobs_dir = Path(jobs_dir)
    if not jobs_dir.is_dir():
        return []
    found = []
    for job in jobs_dir.iterdir():
        if not job.is_dir():
            continue
        found += [p.parent for p in job.glob(f"{SCRIPTS}/*/{SCRIPT}")]
        found += [p.parent for p in job.glob(f"{EARLIER_DIR}/*/*/{SCRIPT}")]
    return sorted(found)


def tidy_jobs(jobs_dir: Path) -> list[Path]:
    """Bring every job folder made by an earlier version into today's layout. Folders in use
    by a run (their lock is held) are left for next time. Returns what moved."""
    from steno_dictation.service.jobservice import LOCK_NAME
    from steno_dictation.service.locks import FileLock, LockBusy

    jobs_dir, moved = Path(jobs_dir), []
    if not jobs_dir.is_dir():
        return moved
    for job in sorted(p for p in jobs_dir.iterdir() if p.is_dir()):
        lock = FileLock(job / LOCK_NAME)
        try:
            lock.acquire("tidying folders", wait_s=0)
        except (LockBusy, OSError):
            continue
        try:
            moved += migrate_job(job)
        except OSError:
            pass  # a file open elsewhere: try again next start
        finally:
            lock.release()
    return moved


def prune(jobs_dir: Path, days: float, keep=(), now: float | None = None) -> list[Path]:
    """Delete script folders unchanged for ``days``, except those in ``keep``. Returns them."""
    cutoff = (now if now is not None else time.time()) - days * 86400
    keep = {Path(k).resolve() for k in keep}
    removed = []
    for folder in script_folders(jobs_dir):
        if folder.resolve() in keep or modified(folder) >= cutoff:
            continue
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            continue  # a file in it is open elsewhere: not deleted, try again next start
        removed.append(folder)
        stamp = folder.parent
        if stamp.parent.name == EARLIER_DIR and not any(stamp.iterdir()):
            stamp.rmdir()  # an emptied earlier-scripts/<stamp>/
    return removed


__all__ = ["DEFAULT_KEEP_DAYS", "EARLIER_DIR", "archive", "modified", "prune", "script_folders",
           "tidy_jobs"]  # fmt: skip
