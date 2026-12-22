"""Steno Dictation Generator: court-reporting dictation audio at a controlled WPM."""

from steno_dictation import _paths  # noqa: F401  (sets project-local cache dirs before heavy imports)
from steno_dictation._cuda import register_cuda12_dll_dirs

register_cuda12_dll_dirs()

try:  # one place for the version: pyproject.toml
    from importlib.metadata import version as _version

    __version__ = _version("steno-dictation")
except Exception:  # noqa: BLE001 - not installed as a package
    __version__ = "0"
