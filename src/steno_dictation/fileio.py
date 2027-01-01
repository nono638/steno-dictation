"""Atomic file writes: a run can be stopped (killed) at any moment, and files that later runs
reuse (draft scripts, cached reference clips) must never be left half-written."""

import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

# OneDrive, antivirus, and the search indexer open new files for a moment; Windows then
# refuses the replace (WinError 5 or 32). Try again for about 3 seconds before giving up.
REPLACE_WAITS_S = (0.1, 0.2, 0.4, 0.8, 1.5)


def _replace(src: Path, dest: Path) -> None:
    for wait in (*REPLACE_WAITS_S, None):
        try:
            os.replace(src, dest)
            return
        except PermissionError:
            if wait is None or _read_only(dest):  # that doesn't pass by waiting
                raise
            time.sleep(wait)


def _read_only(path: Path) -> bool:
    return Path(path).is_file() and not os.access(path, os.W_OK)


@contextmanager
def atomic_path(dest: Path):
    """Yield a temporary path next to ``dest`` (same suffix, so writers that infer the format
    from it still work); it replaces ``dest`` in one step only if the block succeeds."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.stem}.{uuid.uuid4().hex[:8]}.tmp{dest.suffix}")
    try:
        yield tmp
        _replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_write_text(dest: Path, text: str) -> None:
    with atomic_path(dest) as tmp:
        tmp.write_text(text, encoding="utf-8")
