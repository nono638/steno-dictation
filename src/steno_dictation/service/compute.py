"""Where the work runs (2026-11-21, docs/installer-plan.md): Setup's first question.

Setup writes ``setup-choices.txt`` in the data folder (``compute=local|runpod|both``,
``writer=<Ollama tag or empty>``). A RunPod-only install leaves out the ``local-gpu``
dependency group (PyTorch, Whisper, NVIDIA's libraries), so the app checks what's really
there (``local_gpu_installed``) rather than trusting the file alone. A checkout has no file
and everything installed: "local".
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from steno_dictation import _paths

CHOICES_FILE = "setup-choices.txt"
COMPUTES = ("local", "runpod", "both")
LOCAL_GPU_MODULES = ("torch", "faster_whisper")  # the local-gpu group (pyproject.toml)
# in the app's environment while Set up adds those libraries, until they've been checked
GPU_UNFINISHED = ".steno-gpu-unfinished"


def choices_path() -> Path:
    # Setup writes it in the data folder; a checkout keeps it with its caches
    return (_paths.DATA_DIR if _paths.INSTALLED else _paths.CACHE_DIR) / CHOICES_FILE


def setup_choices() -> dict[str, str]:
    """What Setup saved ({} if nothing: a checkout, or a version before 0.8)."""
    try:
        text = choices_path().read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return {}
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip()] = value.strip()
    return out


def local_gpu_installed() -> bool:
    """The libraries for this computer's graphics card are installed (not RunPod only). Not
    yet, in an installed copy, while Set up's "Add" hasn't finished or they didn't load."""
    if _paths.INSTALLED and (Path(sys.prefix) / GPU_UNFINISHED).exists():
        return False
    return all(importlib.util.find_spec(m) is not None for m in LOCAL_GPU_MODULES)


def compute() -> str:
    """local, runpod, or both. Without the local-gpu libraries it's runpod, whatever the file
    says (an install that was stopped, say)."""
    choice = setup_choices().get("compute", "local")
    if choice not in COMPUTES:
        choice = "local"
    if not local_gpu_installed():
        return "runpod"
    return choice


def save_compute(value: str) -> None:
    """Remember a new choice (Set up's "Add graphics card support" sets ``both``)."""
    if value not in COMPUTES:
        raise ValueError(value)
    choices = setup_choices()
    choices["compute"] = value
    path = choices_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    from steno_dictation import fileio

    fileio.atomic_write_text(path, "".join(f"{k}={v}\n" for k, v in choices.items()))


def runpod_only() -> bool:
    """An installed copy without the local-gpu libraries (a checkout always has them)."""
    return _paths.INSTALLED and not local_gpu_installed()
