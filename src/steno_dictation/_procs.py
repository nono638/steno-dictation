"""Starting child processes without flashing console windows on Windows (installer audit,
2026-11-01).

The installed app runs as ``pythonw.exe`` (no console). A console program it starts (an engine
worker's ``python.exe``, ffmpeg, uv) would open a visible console window unless it's created
with ``CREATE_NO_WINDOW``; and that flag is ignored for GUI-subsystem programs such as
``pythonw.exe``, so the run's child process uses the console ``python.exe`` next to it (with a
hidden console that its own children then share).
"""

import subprocess
import sys
from pathlib import Path

# Windows crash codes a process can end with: a bare 3221225477 tells a log's reader nothing.
_CRASHES = {
    0xC0000005: "access violation",
    0xC000001D: "illegal instruction",
    0xC0000017: "out of memory",
    0xC00000FD: "stack overflow",
    0xC0000135: "a DLL is missing",
    0xC0000142: "a DLL failed to start",
    0xC0000409: "stack buffer overrun",
    0xC000013A: "stopped with Ctrl+C",
}


def exit_text(code: int | None) -> str:
    """A process's exit code for a log: ``exit code 3``, or the crash it stands for."""
    if code is None:
        return "no exit code"
    unsigned = code & 0xFFFFFFFF
    if unsigned < 0xC0000000:
        return f"exit code {code}"
    return f"exit code {unsigned:#X}: {_CRASHES.get(unsigned, 'a crash')}"


def no_window() -> dict:
    """``subprocess`` keyword arguments that keep a console child's window hidden."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def console_python() -> str:
    """This interpreter as a console program: ``python.exe`` instead of ``pythonw.exe``."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        return str(exe.parent / "python.exe")
    return str(exe)
