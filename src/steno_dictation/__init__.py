"""Steno Dictation Generator: court-reporting dictation audio at a controlled WPM."""

import sys

from steno_dictation import _paths  # noqa: F401  (sets project-local cache dirs before heavy imports)
from steno_dictation._cuda import register_cuda12_dll_dirs

register_cuda12_dll_dirs()
if sys.platform == "win32":
    try:  # before anything imports a library that needs the C++ runtime
        from steno_dictation._vcruntime import use_bundled_runtime

        use_bundled_runtime()
    except ImportError:  # the rented-GPU image's few modules (tested on Windows too)
        pass
    try:
        from steno_dictation._tls import use_windows_certificates

        use_windows_certificates()
    except ImportError:
        pass


def _read_version(root=_paths.APP_ROOT) -> str:
    """The app's version: the ``pyproject.toml`` next to this code (a checkout and an installed
    copy both have it). The installed package's metadata is only the fallback (the rented-GPU
    image): it's written by ``uv sync``, so a version raised in another git worktree and merged
    left About, the update check, and the rented-GPU image's name on the old number."""
    try:
        import tomllib

        text = (root / "pyproject.toml").read_text(encoding="utf-8-sig")
        project = tomllib.loads(text)["project"]
        if project["name"] == "steno-dictation" and project["version"]:
            return str(project["version"])
    except Exception:  # noqa: BLE001 - no such file, or not ours: the app must still start
        pass
    try:
        from importlib.metadata import version

        return version("steno-dictation")
    except Exception:  # noqa: BLE001 - not installed as a package
        return "0"


__version__ = _read_version()
