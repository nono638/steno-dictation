"""Expose the venv's CUDA 12 DLLs (nvidia-cublas-cu12, nvidia-cudnn-cu12) on Windows.

ctranslate2 (faster-whisper) is built against CUDA 12 and looks up cublas64_12.dll /
cudnn64_9.dll via the normal DLL search path. Those wheels put their DLLs under
site-packages/nvidia/*/bin, which Windows doesn't search, so we add them here.
"""

import os
import sys
from pathlib import Path


def register_cuda12_dll_dirs() -> None:
    if sys.platform != "win32":
        return
    try:
        import nvidia  # namespace package from the nvidia-*-cu12 wheels
    except ImportError:
        return
    bins = [
        p / "bin" for base in nvidia.__path__ for p in Path(base).iterdir() if (p / "bin").is_dir()
    ]
    for b in bins:
        os.add_dll_directory(str(b))
    # Some loaders (LoadLibrary without SEARCH_DEFAULT_DIRS) only consult PATH.
    os.environ["PATH"] = os.pathsep.join([*map(str, bins), os.environ.get("PATH", "")])
