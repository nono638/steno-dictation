"""Moving the jobs folder (Settings → Where jobs are saved, 2026-11-11).

Versions before 0.5 kept jobs in Documents, which OneDrive syncs on many computers: gigabytes
of recordings in people's cloud storage, and paths too long for Windows. ``_paths`` keeps using
that folder until the user moves the jobs; this module does the move, safely:

- never during a run (it holds the machine-wide run lock, so no run starts while it copies);
- into a folder that is new or empty (picking a folder that has files puts the jobs in a
  "Steno Dictation Generator" folder inside it), never into the program or data folders that
  uninstalling deletes;
- into its own half copy, if the app or the computer went off during an earlier move: that
  folder has a ``MOVING`` file in it. What's still in the old folder just the same is deleted
  from it first; anything else is set aside next to it, never deleted (2026-12-31);
- copies everything, checks every file's size, then remembers the new folder
  (``_paths.JOBS_FOLDER_FILE``), and only then deletes the old files, each one only if it's
  still what was copied: anything saved meanwhile is copied first (2026-12-23). A failure or a
  cancel before that removes the copy and leaves the old folder as it was. What Windows won't
  delete of the copy keeps its ``MOVING`` mark, so the next move can use that folder.

The app reads the folder once, at start (``_paths``), so it has to start again afterwards.
Until then ``AppState.hold_saves`` keeps it from saving into the old folder.
"""

import logging
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from steno_dictation import _paths
from steno_dictation.errors import UserError
from steno_dictation.fileio import _replace, atomic_path

RUN_LOCK: Path | None = None  # None: the service's machine-wide run lock (tests use their own)
SPARE_BYTES = 200 * 1024**2  # free space to leave on the new drive
# At the top of the new folder while it's being filled: the folder isn't in use yet, and the file
# being copied (it gets its own name once it's whole, so every other file there is complete)
MOVING, COPYING = ".steno-moving", ".steno-copying"
SAME_TIME_NS = 2_000_000_000  # USB drives (FAT) keep times to 2 seconds
log = logging.getLogger(__name__)


class MoveCancelled(UserError):
    pass


@dataclass(frozen=True)
class Moved:
    folder: Path  # where the jobs are now
    files: int
    size: int  # bytes
    left_behind: list[Path]  # old files Windows wouldn't let us delete (in use, read-only)
    set_aside: Path | None = None  # what else was in an earlier move's half copy
    # the ones in ``left_behind`` saved during the move that couldn't be copied either: the old
    # folder has the only copy
    not_copied: list[Path] = field(default_factory=list)


def choice_file() -> Path:
    return _paths.JOBS_FOLDER_FILE


def usual_folder() -> Path:
    """The folder jobs go to when nothing else is chosen (``_paths``)."""
    return _paths.default_jobs_folder() if _paths.INSTALLED else _paths.DATA_DIR / "outputs"


def pending_folder(current: Path) -> Path | None:
    """A folder chosen since the app started, used from the next start (else None).
    ``current``: the folder in use now."""
    chosen = _paths.chosen_jobs_folder(choice_file())
    if chosen is None or _paths.OUTPUT_DIR_REASON == "env":
        return None
    return None if same_folder(chosen, current) else chosen


def target_for(picked: Path) -> Path:
    """Where the jobs go when someone picks ``picked``: that folder if it's new or empty, else
    a "Steno Dictation Generator" folder inside it (picking D:\\ means D:\\Steno Dictation
    Generator, not jobs spread over D:\\), or where a move into it stopped halfway."""
    picked = Path(picked)
    if picked.name.lower() == _paths.APP_NAME.lower() or _empty(picked) or (
            picked / MOVING).is_file():  # fmt: skip
        return picked
    return picked / _paths.APP_NAME


def problem(source: Path, dest: Path) -> str | None:
    """Why the jobs can't move from ``source`` to ``dest`` (for the user), or None."""
    source, dest = Path(source), Path(dest)
    if not dest.is_absolute():
        return (
            "Choose a folder with a full path, such as C:\\Users\\you\\Steno Dictation Generator."
        )
    if same_folder(source, dest):
        return "Your jobs are already in that folder."
    if _paths.same_or_inside(dest, source):
        return "That folder is inside the current jobs folder. Choose one outside it."
    if _paths.same_or_inside(source, dest):
        return "The current jobs folder is inside that folder. Choose another one."
    if _paths.INSTALLED:
        kept = _paths.DATA_DIR / "jobs"  # the uninstaller keeps this one
        for folder, what in ((_paths.APP_ROOT, "the program folder"),
                             (_paths.DATA_DIR, "the app's data folder")):  # fmt: skip
            inside = _paths.same_or_inside(dest, folder) or _paths.same_or_inside(folder, dest)
            if inside and not _paths.same_or_inside(dest, kept):
                return (f"That folder is {what} or holds it, which uninstalling deletes. "
                        "Choose another one.")  # fmt: skip
    if dest.exists() and not dest.is_dir():
        return f"{dest} is a file, not a folder. Choose a folder."
    if not _empty(dest) and not (dest / MOVING).is_file():
        return f"{dest} already has files in it. Choose a new or empty folder."
    return None


def move_jobs(source: Path, dest: Path, progress: Callable[[int, int], None] | None = None,
              cancelled: Callable[[], bool] | None = None) -> Moved:  # fmt: skip
    """Copy every file from ``source`` to ``dest``, check them, remember ``dest`` as the jobs
    folder, then delete ``source``. ``progress(done, total)`` in bytes. Raises ``UserError``
    (a run is going, the folder won't do, not enough space, cancelled) or ``OSError``; either
    way the old folder is untouched and the copy removed."""
    from steno_dictation.service.jobservice import RUN_LOCK as SERVICE_LOCK
    from steno_dictation.service.locks import FileLock, LockBusy

    source, dest = Path(source), Path(dest)
    why = problem(source, dest)
    if why:
        raise UserError(why)
    lock = FileLock(RUN_LOCK or SERVICE_LOCK)
    try:
        lock.acquire("moving the jobs folder", wait_s=0)
    except LockBusy:
        raise UserError("Recordings are being made. Move the jobs folder when the run has "
                        "finished.") from None  # fmt: skip
    try:
        set_aside = _clear_half_copy(source, dest)
        _unmark(source)  # one that couldn't be deleted then
        files = sorted(p for p in source.rglob("*") if p.is_file()) if source.is_dir() else []
        copied = {f: _stamp(f) for f in files}  # before copying: a later change shows
        sizes = {f: size for f, (size, _) in copied.items()}
        total = sum(sizes.values())
        _check_space(dest, total)
        was_there = dest.exists()
        try:
            _copy(source, dest, sizes, total, progress, cancelled)
            _unmark(dest)
            save_choice(dest)  # from here on, the copy is the jobs folder
        except BaseException as e:
            _remove_copy(source, dest, files, was_there)
            log.warning("Jobs folder not moved (%s): %s -> %s", type(e).__name__, source, dest)
            raise
        log.info("Jobs folder moved: %d files, %.1f GB, %s -> %s", len(files),
                 total / 1024**3, source, dest)  # fmt: skip
        left: list[Path] = []
        not_copied: list[Path] = []
        if source.exists():
            left, not_copied = _delete_old(source, dest, copied)
        if left:
            log.warning("%d old file(s) left in %s, %d of them not copied", len(left), source,
                        len(not_copied))  # fmt: skip
        return Moved(dest, len(files), total, left, set_aside, not_copied)
    finally:
        lock.release()


def save_choice(folder: Path) -> None:
    """Use ``folder`` for jobs from the next start on: one line, UTF-8 with a BOM, because the
    installer reads it too (Inno Setup before 7 takes a file without one as ANSI), so Setup
    never installs the program into it and the uninstaller names it."""
    with atomic_path(choice_file()) as tmp:
        tmp.write_text(f"{Path(folder)}\n", encoding="utf-8-sig")


def rebase(path: Path, source: Path, dest: Path) -> Path:
    """``path`` after the move: the same file under ``dest`` if it was under ``source``."""
    path = Path(path)
    if not _paths.same_or_inside(path, source):
        return path
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(source))
    return Path(dest) / rel


# --- helpers ---------------------------------------------------------------------------------
def same_folder(a: Path, b: Path) -> bool:
    return _paths.same_or_inside(a, b) and _paths.same_or_inside(b, a)


def _empty(folder: Path) -> bool:
    """True if ``folder`` doesn't exist or has nothing in it (empty folders don't count)."""
    folder = Path(folder)
    if not folder.exists():
        return True
    try:
        return folder.is_dir() and not any(p.is_file() for p in folder.rglob("*"))
    except OSError:
        return False


def _check_space(dest: Path, need: int) -> None:
    probe = dest
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return  # can't tell: the copy itself will say if the disk fills
    if free < need + SPARE_BYTES:
        raise UserError(f"There isn't enough free space there: your jobs need {_gb(need)} and "
                        f"the drive has {_gb(free)} free. Free some space or choose another "
                        "drive.")  # fmt: skip


def _gb(n: int) -> str:
    return f"{n / 1024**3:.1f} GB"


def _same(a: Path, b: Path) -> bool:
    """The same file: size and time (copying keeps the time)."""
    try:
        (size_a, time_a), (size_b, time_b) = _stamp(a), _stamp(b)
    except OSError:  # one isn't there
        return False
    return size_a == size_b and abs(time_a - time_b) <= SAME_TIME_NS


def _clear_half_copy(source: Path, dest: Path) -> Path | None:
    """Make room where an earlier move stopped halfway (``MOVING``). Only files still in the old
    folder just the same are deleted, and the one being copied then. Whatever else is there (a
    job deleted since, or something of the person's) is kept: the folder is renamed. Returns
    its new name, or None if nothing was left."""
    if not (dest / MOVING).is_file():
        return None
    kept = False
    for f in sorted(p for p in dest.rglob("*") if p.is_file() and p != dest / MOVING):
        try:
            if f == dest / COPYING or _same(f, source / f.relative_to(dest)):
                f.unlink()
            else:
                kept = True
        except OSError:  # in use, or read-only
            kept = True
    for d in sorted((p for p in dest.rglob("*") if p.is_dir()), reverse=True):
        _rmdir(d)
    aside = None
    if kept:
        if not dest.name:  # a whole drive has no other name to give it
            raise UserError(f"{dest} already has files in it. Choose a new or empty folder.")
        aside = dest.with_name(f"{dest.name} (unfinished move)")
        n = 2
        while aside.exists():
            aside, n = dest.with_name(f"{dest.name} (unfinished move {n})"), n + 1
        dest.rename(aside)
        log.warning("Files from an unfinished move set aside in %s", aside)
    _unmark(aside or dest)
    return aside


def _mark(dest: Path) -> None:
    (dest / MOVING).write_text(
        f"{_paths.APP_NAME} is moving your jobs here. If this file is still here later, the move "
        "was cut short: your jobs are where they were.\n", encoding="utf-8")  # fmt: skip


def _unmark(folder: Path) -> None:
    try:
        (folder / MOVING).unlink(missing_ok=True)
    except OSError as e:  # harmless there: it's only looked for in a folder jobs move into
        log.warning("couldn't delete %s: %s", folder / MOVING, e)


def _copy(source, dest, sizes, total, progress, cancelled) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    _mark(dest)
    for d in (p for p in source.rglob("*") if p.is_dir()) if source.is_dir() else ():
        (dest / d.relative_to(source)).mkdir(parents=True, exist_ok=True)
    done = 0
    if progress:
        progress(0, total)
    for f, size in sizes.items():
        if cancelled and cancelled():
            raise MoveCancelled("The move was cancelled. Your jobs are still where they were.")
        out = dest / f.relative_to(source)
        out.parent.mkdir(parents=True, exist_ok=True)
        _copy_whole(f, dest, out)
        done += size
        if progress:
            progress(done, total)
    bad = [f for f, size in sizes.items() if (dest / f.relative_to(source)).stat().st_size != size]
    if bad:
        raise UserError(f"{len(bad)} file(s) didn't copy correctly (the first: {bad[0].name}). "
                        "Your jobs are still where they were; try again.")  # fmt: skip


def _copy_whole(f: Path, dest: Path, out: Path) -> None:
    """Copy ``f`` to ``out`` (in ``dest``) under a name of its own until it's whole."""
    shutil.copy2(f, dest / COPYING)
    _replace(dest / COPYING, out)


def _stamp(f: Path) -> tuple[int, int]:
    st = f.stat()
    return st.st_size, st.st_mtime_ns


def _delete_old(source: Path, dest: Path,
                copied: dict[Path, tuple[int, int]]) -> tuple[list[Path], list[Path]]:  # fmt: skip
    """Delete the old folder. A file saved there since it was listed (a grade, an edited
    script) is copied first; one that can't be stays (and the new folder keeps what it has).
    Returns what's left, and which of those weren't copied."""
    left: list[Path] = []
    not_copied: list[Path] = []
    for f in sorted(p for p in source.rglob("*") if p.is_file()):
        try:
            if copied.get(f) != _stamp(f):
                out = dest / f.relative_to(source)
                out.parent.mkdir(parents=True, exist_ok=True)
                _copy_whole(f, dest, out)
                log.info("Saved during the move, copied too: %s", f.name)
        except OSError:
            _delete(dest / COPYING)
            left.append(f)
            not_copied.append(f)
            continue
        try:
            f.unlink()
        except OSError:
            left.append(f)
    # empty folders only, deepest first: a file that appeared just now keeps its folder
    for d in sorted((p for p in source.rglob("*") if p.is_dir()), reverse=True):
        _rmdir(d)
    _rmdir(source)
    return left, not_copied


def _rmdir(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass


def _delete(copy: Path) -> None:
    """Delete one file of the copy if Windows lets us, a read-only one too."""
    try:
        if copy.is_file():
            copy.chmod(stat.S_IWRITE)
            copy.unlink()
    except OSError:
        pass


def _remove_copy(source: Path, dest: Path, files: list[Path], was_there: bool) -> None:
    """Take back a copy that stopped: our files only, never one somebody put there meanwhile.
    Never raises, so the person hears why the move stopped. The mark goes last, and stays while
    anything else does (a virus checker has it open, say)."""
    for f in files:
        _delete(dest / f.relative_to(source))
    _delete(dest / COPYING)
    for d in sorted((p for p in dest.rglob("*") if p.is_dir()), reverse=True):
        _rmdir(d)
    if not any(p.is_file() and p != dest / MOVING for p in dest.rglob("*")):
        _delete(dest / MOVING)
        if not was_there:
            _rmdir(dest)
    elif not (dest / MOVING).is_file():  # it stopped after the last file
        try:
            _mark(dest)
        except OSError:
            pass


__all__ = ["MoveCancelled", "Moved", "move_jobs", "pending_folder", "problem", "rebase",
           "same_folder", "save_choice", "target_for", "usual_folder"]  # fmt: skip
