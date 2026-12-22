"""Where the app's files go.

Two modes:
- **Development** (a source checkout, the default): everything stays inside the project folder,
  as the project's hard rule asks: caches and model downloads in ``<project>/.cache``, jobs
  and logs in ``<project>/outputs``.
- **Installed** (the installer puts a ``steno-installed`` marker file next to ``src/``): the
  program folder may be read-only (Program Files), so writable files go to the user's folders:
  caches, model downloads, logs, settings, and engine environments under
  ``%LOCALAPPDATA%\\Steno Dictation Generator``, and jobs (what people make: scripts,
  recordings, grades; gigabytes) in ``%USERPROFILE%\\Steno Dictation Generator``.

The jobs folder (``OUTPUT_DIR``), first match wins (2026-11-11, "keep recordings out of
OneDrive"):

1. ``STENO_OUTPUT_DIR``;
2. the folder chosen in Settings (``JOBS_FOLDER_FILE``, one line; Settings moves the jobs there
   first, ``jobsfolder.move_jobs``);
3. installed only: ``Documents\\Steno Dictation Generator`` if a version before 0.5 left jobs
   there and the new folder has none. They aren't moved silently (gigabytes, maybe still
   syncing); Settings offers to move them;
4. the default. Installed: the home folder's ``Steno Dictation Generator``: easy to find, a
   short path, and not synced (OneDrive's Known Folder Move takes Desktop, Documents, and
   Pictures, so on many computers Documents fills people's cloud storage, and its "OneDrive -
   <organization>" path can push file paths past Windows' 260 characters). If even the home
   folder is inside OneDrive (rare), ``%LOCALAPPDATA%\\Steno Dictation Generator\\jobs``, which
   the uninstaller keeps. A checkout: ``<project>/outputs``.

The folder is read once, at import: a change applies the next time the app starts.
``STENO_DATA_DIR`` overrides the data folder. Read-only resources (the engines' worker code,
the voice library, example jobs) always come from ``APP_ROOT``.

Imported by the package ``__init__`` so model downloads (Hugging Face, torch hub) land in
``CACHE_DIR`` instead of the user's home folder. Environment variables that are already set win,
so ``scripts/project-env.ps1`` stays authoritative.
"""

import os
import sys
from pathlib import Path

APP_NAME = "Steno Dictation Generator"
APP_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = APP_ROOT  # older name, kept for callers
INSTALLED = (APP_ROOT / "steno-installed").is_file()
ONEDRIVE_VARS = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")  # set by OneDrive
FOLDER_FILE_NAME = "jobs-folder.txt"  # the jobs folder chosen in Settings (the installer reads it)


def _documents() -> Path:
    """The user's Documents folder (wherever Windows has it, OneDrive included)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD),
                            ("d", ctypes.c_ubyte * 8)]  # fmt: skip

            tail = (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7)
            docs = GUID(0xFDD39AD0, 0x238F, 0x46AF, tail)  # FOLDERID_Documents
            out = ctypes.c_wchar_p()
            if not ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(docs), 0, None,
                                                              ctypes.byref(out)):  # fmt: skip
                path = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return path
        except (OSError, AttributeError):
            pass
    return Path.home() / "Documents"


def _user_data() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


def _norm(path: Path) -> Path:
    return Path(os.path.normcase(os.path.abspath(path)))


def same_or_inside(path: Path, folder: Path) -> bool:
    """True if ``path`` is ``folder`` or inside it (ignoring case on Windows)."""
    return _norm(path).is_relative_to(_norm(folder))


def in_onedrive(path: Path) -> bool:
    """True if ``path`` is inside a folder OneDrive syncs (its environment variables say where;
    Known Folder Move puts Documents and Desktop inside it)."""
    roots = [os.environ.get(v, "").strip() for v in ONEDRIVE_VARS]
    return any(same_or_inside(path, Path(r)) for r in roots if r)


def holds_jobs(folder: Path) -> bool:
    """True if ``folder`` has jobs or graded transcripts in it."""
    for sub in ("jobs", "practice"):
        try:
            if any((Path(folder) / sub).iterdir()):
                return True
        except OSError:  # not there, or unreadable
            pass
    return False


def default_jobs_folder() -> Path:
    """Where an installed copy keeps jobs unless told otherwise: a folder OneDrive doesn't sync,
    easy to find in File Explorer."""
    home = Path.home() / APP_NAME
    return _user_data() / "jobs" if in_onedrive(home) else home


def earlier_jobs_folder() -> Path:
    """Where versions before 0.5 kept jobs: Documents, often synced by OneDrive."""
    return _documents() / APP_NAME


def chosen_jobs_folder(choice_file: Path) -> Path | None:
    """The folder saved in ``choice_file`` (by Settings), or None (no file, unreadable, or not
    one full path)."""
    try:
        text = Path(choice_file).read_text(encoding="utf-8-sig").strip()
    except (OSError, ValueError):
        return None
    path = Path(text) if text and "\n" not in text else None
    return path if path is not None and path.is_absolute() else None


def _jobs_folder(installed: bool, choice_file: Path, checkout: Path) -> tuple[Path, str]:
    """The jobs folder and why it's that one: "env", "chosen", "earlier", or "default"."""
    if os.environ.get("STENO_OUTPUT_DIR"):
        return Path(os.environ["STENO_OUTPUT_DIR"]), "env"
    chosen = chosen_jobs_folder(choice_file)
    if chosen is not None:
        return chosen, "chosen"
    if not installed:
        return checkout, "default"
    new, old = default_jobs_folder(), earlier_jobs_folder()
    if not holds_jobs(new) and holds_jobs(old):
        return old, "earlier"  # until the user moves them (Settings)
    return new, "default"


if INSTALLED:
    # Another Python on this computer may have set these; inherited by runs and engine
    # workers, they'd load its packages instead of ours. (The shortcuts start Python with -E.)
    for _var in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"):
        os.environ.pop(_var, None)
    DATA_DIR = Path(os.environ.get("STENO_DATA_DIR") or _user_data())
    CACHE_DIR = DATA_DIR / "cache"
    JOBS_FOLDER_FILE = DATA_DIR / FOLDER_FILE_NAME
    OUTPUT_DIR, OUTPUT_DIR_REASON = _jobs_folder(True, JOBS_FOLDER_FILE, DATA_DIR / "outputs")
    LOG_DIR = DATA_DIR / "logs"
    ENGINE_ENVS = DATA_DIR / "engines"  # engines/<name>/.venv
else:
    DATA_DIR = Path(os.environ.get("STENO_DATA_DIR") or APP_ROOT)
    CACHE_DIR = DATA_DIR / ".cache"
    JOBS_FOLDER_FILE = CACHE_DIR / FOLDER_FILE_NAME
    OUTPUT_DIR, OUTPUT_DIR_REASON = _jobs_folder(False, JOBS_FOLDER_FILE, DATA_DIR / "outputs")
    LOG_DIR = OUTPUT_DIR / "logs"
    ENGINE_ENVS = APP_ROOT / "engines"

os.environ.setdefault("HF_HOME", str(CACHE_DIR / "hf"))
os.environ.setdefault("TORCH_HOME", str(CACHE_DIR / "torch"))
os.environ.setdefault("XDG_CACHE_HOME", str(CACHE_DIR))


def engine_env(engine: str) -> Path:
    """An engine's virtual environment (its own Python and packages)."""
    return ENGINE_ENVS / engine / ".venv"
