"""Use the C++ runtime that comes with PySide6 when Windows has none (2026-12-24).

spaCy, soxr, python-stretch, ctranslate2, and torch need ``msvcp140.dll`` (Microsoft's Visual
C++ Runtime). A new Windows doesn't have it, and installing it takes administrator rights.
PySide6 brings its own copy, so the app's window worked on such a computer while its runs,
child processes that never import PySide6, failed ("DLL load failed while importing ...").
Windows uses a DLL that's already loaded for every later library that asks for it by name, so
loading PySide6's copy first is enough.

Voice engines run in environments of their own, without PySide6: they still need the real
runtime (``service/installer.py`` checks that they load).
"""

import ctypes
import importlib.util
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("steno")

VC_URL = "https://aka.ms/vc14/vc_redist.x64.exe"  # Microsoft's permalink to the latest
# in this order: the others need msvcp140.dll
DLLS = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll",
        "msvcp140_2.dll", "msvcp140_codecvt_ids.dll", "concrt140.dll")  # fmt: skip


def runtime_installed() -> bool:
    """Windows has the Visual C++ Runtime (always True on other systems)."""
    if sys.platform != "win32":
        return True
    windows = os.environ.get("SystemRoot") or r"C:\Windows"
    return (Path(windows) / "System32" / "msvcp140.dll").is_file()


def use_bundled_runtime() -> bool:
    """Load PySide6's C++ runtime if Windows has none. True if it was needed and loaded; never
    raises (without it, the library that needs it says what's wrong)."""
    if runtime_installed():
        return False
    try:
        spec = importlib.util.find_spec("shiboken6")  # found, not imported: runs have no window
        folder = Path(spec.origin).parent if spec and spec.origin else None
    except (ImportError, ValueError):
        folder = None
    if folder is None:
        return False
    loaded = set()
    for name in DLLS:
        if (folder / name).is_file():
            try:
                ctypes.WinDLL(str(folder / name))
                loaded.add(name)
            except OSError as e:
                log.debug("%s didn't load: %r", name, e)
    return "msvcp140.dll" in loaded
