"""Help → Report a problem: one zip of what's needed to understand a failure (2026-11-01).

It holds the app log, the engine worker logs, the newest run logs (of the current job, and of
any job, since the run that failed may belong to one that's closed by now), those runs' settings,
and a description of this computer (graphics card, memory, versions). Nothing is sent anywhere:
the person attaches the zip to an email or an issue.

People's own words stay out (2026-11-07). Scripts, recordings, and transcripts aren't included.
A job's settings go through ``settings_only``, which keeps numbers, switches, and the named choices
in ``_PLAIN_SETTINGS`` and hides every other piece of text, so a setting added later is hidden until
someone decides otherwise. API keys are masked and the user's name is replaced in everything
(``_scrub``). A log can still mention a job's or a file's name, or a required word in an error
message, so the README in the zip says what's there and to look before sending.
"""

import os
import platform
import re
import sys
import time
import zipfile
from pathlib import Path

import yaml

from steno_dictation._paths import INSTALLED, LOG_DIR, OUTPUT_DIR
from steno_dictation.credentials import redact
from steno_dictation.layout import LOGS

RUN_LOGS = 3  # the newest run logs (and their settings) of the job, and of any job
MAX_FILE = 2_000_000  # bytes: the end of a longer log is what matters
# The only settings whose text says nothing about the person's work: names from fixed lists.
_PLAIN_SETTINGS = {"engine", "method", "category", "provider", "model", "source_mode",
                   "compute"}  # fmt: skip
README = """Problem report from Steno Dictation Generator, made {made}.

Nothing has been sent. Please look through it before you send it to anyone.

Left out: scripts, recordings, transcripts, and pasted or downloaded source text.
Hidden: API keys, your Windows user name, and the text in each job's settings (topic, notes,
words to include or avoid, sources, names). The settings still show numbers and choices.
Still visible: the name of a job or a file, or a required word, can appear in a log or an error
message.
"""


def _tail(path: Path) -> str:
    data = path.read_bytes()
    if len(data) > MAX_FILE:
        data = b"[... start cut ...]\n" + data[-MAX_FILE:]
    return data.decode("utf-8", errors="replace")


def _hide(value, key: str = ""):
    if isinstance(value, dict):
        if key == "voices":  # speaker -> voice: the speakers are people's names
            return {f"speaker {n}": _hide(v) for n, v in enumerate(value.values(), 1)}
        return {k: _hide(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide(v, key) for v in value]
    if isinstance(value, str) and key not in _PLAIN_SETTINGS:
        return f"(hidden: {len(value)} characters)"
    return value


def settings_only(job_yaml: str) -> str:
    """A job file with the person's own text hidden; see the module docstring."""
    try:
        return yaml.safe_dump(_hide(yaml.safe_load(job_yaml)), sort_keys=False)
    except yaml.YAMLError:
        return "(this job file couldn't be read, so it was left out)\n"


def _scrub(text: str) -> str:
    """``text`` as it may leave this computer: keys masked, the user's name replaced."""
    text = redact(text)
    for home in {str(Path.home()), _short_path(Path.home())} - {""}:
        for form in (home, home.replace("\\", "/"), home.replace("\\", "\\\\")):
            text = re.sub(re.escape(form), "<home>", text, flags=re.IGNORECASE)
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    short = Path(_short_path(Path.home())).name if _short_path(Path.home()) else ""
    # the folder's own name too: a renamed account signs in under another one
    for name in {user, short, Path.home().name} - {""}:
        if len(name) >= 3:  # shorter would match inside ordinary words
            text = re.sub(rf"\b{re.escape(name)}\b", "<user>", text, flags=re.IGNORECASE)
    if "~" in short:  # CHRIST~1: the part before ~ is the start of the user's name too
        stem = short.split("~")[0]
        if len(stem) >= 3:
            text = re.sub(rf"\b{re.escape(stem)}~\d+\b", "<user>", text, flags=re.IGNORECASE)
    return text


def _short_path(path: Path) -> str:
    """Windows' 8.3 form of ``path`` (``C:\\Users\\CHRIST~1``; temp folders often use it), or ""."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
        return buf.value if 0 < n < len(buf) else ""
    except (OSError, AttributeError):
        return ""


def computer() -> str:
    where = "installed" if INSTALLED else "source checkout"
    lines = [f"Steno Dictation Generator {_version()} ({where})",
             f"Windows: {platform.platform()}", f"Python: {sys.version.split()[0]}",
             f"Time zone: {time.strftime('%z')}, for reading the logs' times"]  # fmt: skip
    try:
        from steno_dictation.service.system import describe_hardware

        lines += describe_hardware()
    except Exception as e:  # noqa: BLE001 - describe what we can
        lines.append(f"(couldn't describe the hardware: {type(e).__name__}: {e})")
    try:
        from steno_dictation.service.recommend import ollama_status

        status = ollama_status()
        lines.append(f"Ollama: {status.version}" if status.running else "Ollama: not running")
    except Exception as e:  # noqa: BLE001 - same
        lines.append(f"(couldn't ask Ollama: {type(e).__name__})")
    return "\n".join(lines) + "\n"


def _version() -> str:
    from steno_dictation import __version__

    return __version__


def _newest(logs: list[Path]) -> list[Path]:
    return sorted(logs, key=lambda p: p.stat().st_mtime)[-RUN_LOGS:]


def _run_logs(job_dir: Path | None) -> list[Path]:
    """This job's newest runs, plus the newest of any job: after a new job, a rename, or a
    restart, the run that failed isn't in the current job's folder."""
    found = _newest(list((Path(job_dir) / LOGS).glob("run-*.log"))) if job_dir else []
    for p in _newest(list((OUTPUT_DIR / "jobs").glob(f"*/{LOGS}/run-*.log"))):
        if p not in found:
            found.append(p)
    return found


def make_report(dest: Path, job_dir: Path | None = None, extra: str = "") -> Path:
    """Write the zip to ``dest``. ``extra``: the error being reported (message and details)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    files: list[tuple[str, Path]] = []
    if LOG_DIR.is_dir():
        files += [(f"logs/{p.name}", p) for p in sorted(LOG_DIR.glob("*.log*"))]
    settings: list[tuple[str, Path]] = []
    for log in _run_logs(job_dir):
        files.append((f"job/{log.name}", log))
        snap = log.with_name(log.name.replace("run-", "job-", 1)).with_suffix(".yaml")
        if snap.exists():
            settings.append((f"job/{snap.name}", snap))
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(made=time.strftime("%Y-%m-%d %H:%M")))
        z.writestr("computer.txt", _scrub(computer()))
        if extra:
            z.writestr("problem.txt", _scrub(extra))
        for name, path in files:
            try:
                z.writestr(name, _scrub(_tail(path)))
            except OSError:
                continue
        for name, path in settings:
            try:
                z.writestr(name, _scrub(settings_only(path.read_text(encoding="utf-8"))))
            except (OSError, UnicodeError):
                continue
    return dest
