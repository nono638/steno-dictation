"""What Set up installs, and how (2026-11-01): the voice engines' environments, their models,
and the script writer's model, each only when the person clicks for it.

Engines run in their own environments (``engines/<name>/``, own torch). Installing one is
``uv sync`` of that folder into ``_paths.engine_env(name)``, with the project's uv and Python
(``.tools/``) and its caches; the same thing ``scripts/engine-uv.ps1 <name> sync`` does in a
checkout. A model download runs in the engine's own Python (``huggingface_hub``), so the files
land in the shared Hugging Face cache. Writer models come from Ollama's /api/pull, streamed so
the page can show progress. Nothing here runs by itself.

Each command is returned as (program, arguments, environment, working folder) for the GUI to
run in a ``QProcess`` (cancellable, output streamed), or ``run()`` for the CLI and tests.

Finished, not just started (2026-11-03): uv creates an environment's ``python.exe`` before it
downloads anything, and a model's snapshot folder fills up file by file, so a cancelled
install used to look complete. Each command now names a marker file (``Command.done``),
deleted when it starts (``started``) and written only when it ends successfully
(``finished``), like ``venv\\.steno-ok`` from the app's own installer. An installed copy
counts an engine or model as there only with its marker; a checkout's engines may come from
``scripts\\engine-uv.ps1``, which writes none, so there the files are enough, unless the
opposite marker (``Command.unfinished``) says an install from here was stopped.

Up to date, not just finished (2026-11-11): uninstalling keeps the engines, so a later install
(maybe in another folder) finds environments made by an earlier one. An engine counts as
ready only if the Python its ``pyvenv.cfg`` names (``home``, the bundled Python of the copy
that made it) is still there, and, in an installed copy, if its marker names a hash of the
``uv.lock`` this version ships (``lock_stamp``). Otherwise ``engine_state`` says "repair" and
Set up offers to install it again; an environment whose Python is gone is set aside first
(``Command.fresh``), since ``uv sync`` keeps using it as it is.

Loads, not just installed (2026-12-24): every file can be there and the engine still not start
(no Visual C++ Runtime in Windows, or antivirus took a file away). So these commands are
``uv run``: the same sync, then a check in the new environment that imports its main libraries
(``CHECKS``). One program, so Cancel still ends the install. If the check fails, it prints
what's probably wrong and ends with ``NOT_LOADING``, and the environment doesn't count as
installed.
"""

import hashlib
import importlib.util
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from steno_dictation._paths import APP_ROOT, CACHE_DIR, INSTALLED, engine_env
from steno_dictation._vcruntime import VC_URL, runtime_installed
from steno_dictation.service.compute import GPU_UNFINISHED
from steno_dictation.service.proctree import ProcessTree, popen_kwargs

ENGINES_DIR = APP_ROOT / "engines"
UV = APP_ROOT / ".tools" / "uv" / ("uv.exe" if sys.platform == "win32" else "uv")
PYTHONS = APP_ROOT / ".tools" / "python"
# The model each engine needs before its first recording (also fetched on first use anyway).
ENGINE_MODELS = {
    "qwen3tts": ["Qwen/Qwen3-TTS-12Hz-1.7B-Base"],
    "chatterbox": ["ResembleAI/chatterbox"],
    "imagegen": ["Tongyi-MAI/Z-Image-Turbo"],
}
ENGINE_SIZES_GB = {"qwen3tts": 5.0, "chatterbox": 6.0, "imagegen": 7.0}  # environments
MODEL_SIZES_GB = {"qwen3tts": 4.5, "chatterbox": 13.0, "imagegen": 31.0}
# A download that stops partway (the connection dropped, the server hiccuped) continues by
# itself: this many tries in all, with a growing pause (2026-11-11). Both kinds resume, so a
# retry costs only the wait. Cancel still stops it at once.
DOWNLOAD_TRIES = 4
DOWNLOAD_PAUSE_S = 5
UV_HTTP_TIMEOUT_S = 120  # uv's default 30 s gives up on slow school and hotel networks
UV_HTTP_RETRIES = 8  # uv's default is 3
UV_DOWNLOADS = 4  # at a time: uv's default of 50 starves each one on a slow connection
# setup-env.cmd writes it next to the app's Python when a download worked only with uv's own
# list of certificates, not Windows': the engines' downloads then use that list too
OWN_CERTS = ".steno-own-certs"
# What each environment must be able to import before it counts as installed ("" = the app's
# own): what its worker imports.
CHECKS = {
    "": "import steno_dictation, torch, ctranslate2",
    "qwen3tts": "import soundfile, torch; from qwen_tts import Qwen3TTSModel",
    "chatterbox": "import soundfile, torch; from chatterbox.tts_turbo import ChatterboxTurboTTS",
    "omnivoice": "import soundfile, torch; from omnivoice import OmniVoice",
    "imagegen": "import torch; from diffusers import ZImagePipeline",
}
NOT_LOADING = 42  # the exit code when everything was installed but its check failed
_pull_pause_s = float(DOWNLOAD_PAUSE_S)  # tests shorten it
CANCEL_CHECK_S = 0.1  # how often a writer's download looks whether it was cancelled


@dataclass(frozen=True)
class Command:
    program: str
    args: list[str]
    env: dict[str, str]
    cwd: Path
    what: str  # for the page: "Installing Qwen3-TTS"
    done: Path | None = None  # written only when the command finished successfully
    stamp: str = "ok\n"  # what ``done`` says (an engine's: the hash of the lock it came from)
    fresh: Path | None = None  # an environment to set aside before it runs (its Python is gone)
    unfinished: Path | None = None  # there from its start until it finished successfully


def engine_done_file(engine: str) -> Path:
    return engine_env(engine) / ".steno-ok"


def model_done_file(engine: str) -> Path:
    return engine_env(engine) / ".model-ok"


def _unfinished_file(engine: str, what: str) -> Path | None:
    """A checkout's marker for a started install or download. Not in the environment's own
    folder: uv refuses one that has files but no Python."""
    return None if INSTALLED else engine_env(engine).parent / f".{what}-unfinished"


def lock_stamp(engine: str) -> str:
    """A hash of the engine's ``uv.lock`` as this copy of the app ships it ("" if missing)."""
    try:
        return hashlib.sha256((ENGINES_DIR / engine / "uv.lock").read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _set_aside(env: Path) -> None:
    """Move an environment out of the way, then delete it in the background (gigabytes of
    files: not on the GUI thread). What's left of earlier ones goes too."""
    for old in env.parent.glob(env.name + ".old-*"):
        shutil.rmtree(old, ignore_errors=True)
    if not env.exists():
        return
    old = env.with_name(f"{env.name}.old-{os.getpid()}-{time.time_ns()}")
    try:
        env.rename(old)
    except OSError:
        shutil.rmtree(env, ignore_errors=True)
        return
    threading.Thread(target=shutil.rmtree, args=(old, True), daemon=True).start()


def started(cmd: Command) -> None:
    """Call before running ``cmd``: until it finishes, what it installs doesn't count."""
    if cmd.fresh is not None:
        _set_aside(cmd.fresh)
    if cmd.done is not None:
        cmd.done.unlink(missing_ok=True)
    if cmd.unfinished is not None:
        cmd.unfinished.write_text("installing\n", encoding="ascii")


def finished(cmd: Command, ok: bool) -> None:
    """Call when ``cmd`` ended; ``ok`` only if it exited normally with code 0 (not cancelled)."""
    if ok and cmd.done is not None:
        cmd.done.parent.mkdir(parents=True, exist_ok=True)
        cmd.done.write_text(cmd.stamp, encoding="ascii")
    if ok and cmd.unfinished is not None:
        cmd.unfinished.unlink(missing_ok=True)


def load_problem() -> str:
    """Why installed libraries don't load, most likely, and what to do."""
    if runtime_installed():
        return (
            "It was installed, but it doesn't start: some of its files are missing or blocked, "
            "often by antivirus. Try again. If it keeps happening, let the antivirus allow the "
            "app's folder."
        )
    return (
        "It was installed, but it doesn't start: the Microsoft Visual C++ Runtime is probably "
        f"missing. Install it from {VC_URL}, then try again."
    )


def why_stopped(code: int) -> str:
    """For the page: a sentence for an exit code that has one of its own, else ""."""
    return load_problem() if code == NOT_LOADING else ""


def _check(engine: str) -> list[str]:
    """The ``python`` command that imports what the environment is for (``CHECKS``). -E and -s:
    nothing from the person's own Python. The app's source folder is passed for its own
    environment: Python can't always read the path file there (a user folder with an é)."""
    code = (
        "import sys, traceback\n"
        "print('checking that it loads', flush=True)\n"
        "sys.path[:0] = sys.argv[2:]\n"
        f"try:\n    exec({CHECKS[engine]!r})\n"
        "except Exception:\n"
        "    traceback.print_exc()\n"
        "    print(sys.argv[1], file=sys.stderr, flush=True)\n"
        f"    sys.exit({NOT_LOADING})\n"
        "print('it loads', flush=True)\n"
    )
    src = [] if engine else [str(APP_ROOT / "src")]
    return ["python", "-E", "-s", "-c", code, load_problem(), *src]


def model_finished(engine: str) -> bool:
    """The engine's model download from Set up finished (in a checkout: none was stopped)."""
    if INSTALLED:
        return model_done_file(engine).exists()
    return not _unfinished_file(engine, "model").exists()


def _python_there(env: Path) -> bool:
    """The Python an environment runs on (``home`` in its ``pyvenv.cfg``) still exists. An
    environment kept from an uninstalled copy points at that copy's bundled Python."""
    try:
        text = (env / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return not INSTALLED  # a checkout's test stand-ins have none
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip().lower() == "home":
            return Path(value.strip()).is_dir()
    return False


def engine_state(engine: str) -> str:
    """ "ready"; "missing" (never installed); or "repair": it's there, but its last install
    didn't finish, the Python it runs on is gone, or this version of the app ships another
    ``uv.lock`` for it. Set up offers to install it again for both of the last two."""
    from steno_dictation.tts.worker import engine_python

    python = engine_python(engine)
    if not python.exists():
        return "missing"
    if not _python_there(python.parent.parent):  # <env>/Scripts/python.exe, <env>/bin/python
        return "repair"
    if not INSTALLED:  # a checkout: engine-uv.ps1 writes no marker of success
        return "repair" if _unfinished_file(engine, "engine").exists() else "ready"
    try:
        marker = engine_done_file(engine).read_text(encoding="ascii", errors="replace")
    except OSError:
        return "repair"
    return "ready" if f"lock {lock_stamp(engine)}" in marker.splitlines() else "repair"


def engine_ready(engine: str) -> bool:
    """The engine's environment is there, its last install finished, and it's up to date."""
    return engine_state(engine) == "ready"


def _env(**extra) -> dict[str, str]:
    """The process environment for uv and engine Pythons: project-local caches, no secrets,
    and none of the person's own uv settings (a ``UV_PROJECT_ENVIRONMENT`` or ``UV_OFFLINE``
    would install into the wrong place or not at all), and none of their uv.toml files
    (``%APPDATA%\\uv``, ``%PROGRAMDATA%\\uv``: ``UV_NO_CONFIG``; the engines' own
    ``pyproject.toml`` settings still apply, checked 2026-11-11 with uv 0.13). TLS uses Windows'
    certificate store, which has the certificates antivirus and company proxies add when they
    inspect HTTPS."""
    from steno_dictation.tts.worker import _worker_env

    env = {k: v for k, v in _worker_env().items() if not k.upper().startswith("UV_")}
    env.update(
        UV_NO_CONFIG="1",
        UV_SYSTEM_CERTS="0" if (Path(sys.prefix) / OWN_CERTS).exists() else "1",
        UV_CACHE_DIR=str(CACHE_DIR / "uv"),
        UV_PYTHON_INSTALL_DIR=str(PYTHONS),
        UV_PYTHON_INSTALL_REGISTRY="0",
        UV_MANAGED_PYTHON="1",
        UV_PYTHON_DOWNLOADS="manual" if PYTHONS.is_dir() else "automatic",
        UV_HTTP_TIMEOUT=str(UV_HTTP_TIMEOUT_S),
        UV_HTTP_RETRIES=str(UV_HTTP_RETRIES),
        UV_CONCURRENT_DOWNLOADS=str(UV_DOWNLOADS),
        HF_HOME=os.environ.get("HF_HOME", str(CACHE_DIR / "hf")),
        PIP_REQUIRE_VIRTUALENV="1",
        **extra,
    )
    return env


def uv_available() -> bool:
    return UV.is_file()


def engine_sync(engine: str) -> Command:
    """Create (or repair) an engine's environment, then check that it loads. Its marker records
    the lock it came from; an environment whose Python is gone is set aside first (uv would
    keep it as it is)."""
    folder = ENGINES_DIR / engine
    if not (folder / "pyproject.toml").is_file():
        raise FileNotFoundError(f"no engine named {engine} in {ENGINES_DIR}")
    # --exact: like ``uv sync``, packages the lock no longer has are removed
    args = ["run", "--frozen", "--exact", "--no-progress", *_check(engine)]
    env = engine_env(engine)
    broken = (env / "pyvenv.cfg").is_file() and not _python_there(env)
    return Command(
        str(UV),
        args,
        _env(UV_PROJECT_ENVIRONMENT=str(env)),
        folder,
        f"Installing the {engine} engine",
        engine_done_file(engine),
        stamp=f"ok\nlock {lock_stamp(engine)}\n",
        fresh=env if broken else None,
        unfinished=_unfinished_file(engine, "engine"),
    )


LOCAL_GPU_GB = 3.0  # the local-gpu group's download (installer\build.ps1 measures the real one)


def local_gpu_sync() -> Command:
    """Add the libraries for this computer's graphics card (PyTorch, Whisper, NVIDIA's) to the
    app's own environment: for an install that chose RunPod only and now wants both. The same
    sync Setup runs (installer\\setup-env.cmd), with the local-gpu group, then a check that they
    load. Until that has succeeded they don't count as installed (``compute.GPU_UNFINISHED``)."""
    if not INSTALLED:  # a checkout's sync would drop its dev and kokoro groups
        raise RuntimeError("only an installed copy adds graphics card support this way")
    venv = Path(sys.prefix)
    return Command(
        str(UV),
        [
            "run",
            "--project",
            str(APP_ROOT),
            "--frozen",
            "--exact",
            "--no-default-groups",
            "--group",
            "local-gpu",
            "--no-progress",
            *_check(""),
        ],  # fmt: skip
        _env(UV_PROJECT_ENVIRONMENT=str(venv)),
        APP_ROOT,
        "Adding graphics card support",
        unfinished=venv / GPU_UNFINISHED,
    )


def _download_python(engine: str) -> Path:
    """The Python that downloads a model: the app's own, whose Hugging Face library lets Windows
    check certificates (the engines' older ones refuse the ones antivirus and company proxies
    use, 2026-12-24). A RunPod-only install lacks that library: then the engine's."""
    own = Path(sys.executable).with_name("python.exe")
    spec = importlib.util.find_spec("huggingface_hub")
    if spec is not None and importlib.util.find_spec("truststore") and own.is_file():
        return own
    from steno_dictation.tts.worker import engine_python

    return engine_python(engine)


def model_download(engine: str) -> Command:
    """Download an engine's model into the shared Hugging Face cache (resumes if stopped)."""
    repos = ENGINE_MODELS[engine]
    # a connection that drops partway is picked up again where it stopped (DOWNLOAD_TRIES)
    code = (
        "import sys, time\nimport huggingface_hub.constants\n"
        "from huggingface_hub import snapshot_download\n"
        f"tries, pause = {DOWNLOAD_TRIES}, {DOWNLOAD_PAUSE_S}\n"
        "for repo in sys.argv[1:]:\n    print('downloading', repo, flush=True)\n"
        "    for n in range(1, tries + 1):\n"
        "        try:\n            snapshot_download(repo)\n            break\n"
        "        except Exception as e:\n"
        "            if n == tries:\n                raise\n"
        "            print('the download stopped (' + type(e).__name__ + '); continuing in '\n"
        "                  + str(pause * n) + ' seconds', flush=True)\n"
        "            time.sleep(pause * n)\n"
        # Hugging Face's faster transfer fails on some networks: the next tries use plain HTTPS
        "            huggingface_hub.constants.HF_HUB_DISABLE_XET = True\n"
        "print('done', flush=True)\n"
    )
    return Command(
        str(_download_python(engine)),
        ["-c", code, *repos],
        _env(),
        ENGINES_DIR / engine,
        f"Downloading the {engine} model",
        model_done_file(engine),
        unfinished=_unfinished_file(engine, "model"),
    )


def model_snapshots(repo: str) -> Path:
    """The folder in the Hugging Face cache with the model's copies (one, or one per version)."""
    hub = Path(os.environ.get("HF_HOME", CACHE_DIR / "hf")) / "hub"
    return hub / ("models--" + repo.replace("/", "--")) / "snapshots"


def model_downloaded(engine: str) -> bool:
    """The engine's model is in the Hugging Face cache and its last download finished."""
    repos = ENGINE_MODELS.get(engine, [])
    for repo in repos[:1]:
        snaps = model_snapshots(repo)
        if not (snaps.is_dir() and any(snaps.iterdir())):
            return False
    return not repos or model_finished(engine)


def run(cmd: Command, on_line: Callable[[str], None] = print,
        on_start: Callable[[ProcessTree], None] = lambda tree: None) -> int:  # fmt: skip
    """Run a command to the end, passing each output line to ``on_line`` (CLI and tests).
    ``on_start`` gets the program and all it starts, to ``kill()`` from another thread."""
    started(cmd)
    proc = subprocess.Popen(
        [cmd.program, *cmd.args],
        cwd=cmd.cwd,
        env=cmd.env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **popen_kwargs(),
    )
    tree = ProcessTree(proc)
    try:
        on_start(tree)
        assert proc.stdout is not None
        for line in proc.stdout:
            on_line(line.rstrip())
        code = proc.wait()
    finally:
        tree.close()
    finished(cmd, code == 0)
    return code


# --- writer models (Ollama) ------------------------------------------------------------------
def pull_model(
    name: str,
    on_progress: Callable[[str, float | None], None],
    host: str | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    """Download an Ollama model (the person asked for it). ``on_progress(status, fraction)``.
    Raises ``LLMUnavailable`` if Ollama isn't running, ``LLMError`` if the pull fails. Returns
    within a moment of ``cancelled()``, even while Ollama says nothing (a stalled download)."""
    import httpx

    from steno_dictation.llm.base import LLMError, LLMUnavailable, is_loopback
    from steno_dictation.llm.ollama import NOT_RUNNING, ollama_host

    base = (host or ollama_host()).rstrip("/")
    timeout = httpx.Timeout(connect=5.0, read=300.0, write=30.0, pool=5.0)
    for attempt in range(1, DOWNLOAD_TRIES + 1):
        try:
            for line in _pull_lines(name, cancelled, {
                "url": f"{base}/api/pull", "json": {"model": name, "stream": True},
                "timeout": timeout,
                "trust_env": not is_loopback(base),  # this computer's Ollama: never by proxy
            }):  # fmt: skip
                if not line:
                    continue
                msg = json.loads(line)
                if "error" in msg:
                    raise LLMError(f"Ollama couldn't download {name}: {msg['error']}")
                total, done = msg.get("total"), msg.get("completed")
                frac = done / total if total and done is not None else None
                on_progress(str(msg.get("status", "")), frac)
            return
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise LLMUnavailable(NOT_RUNNING.format(host=base)) from e
        except (httpx.TransportError, ValueError) as e:  # dropped, or a garbled progress line
            if attempt == DOWNLOAD_TRIES:
                raise LLMError(
                    "The download kept stopping. Check the internet connection, then try "
                    "again. It continues where it left off."
                ) from e
            on_progress("The download stopped for a moment; continuing", None)
            for _ in range(int(_pull_pause_s * attempt * 10)):  # Cancel is noticed meanwhile
                if cancelled():
                    return
                time.sleep(0.1)


def _pull_lines(name: str, cancelled: Callable[[], bool], request: dict):
    """Ollama's progress lines, read on a thread of their own: a read can wait minutes for the
    next one, and Cancel mustn't. Ends early once ``cancelled()``, and hangs up either way:
    that's what makes Ollama stop downloading."""
    import httpx

    from steno_dictation.llm.base import LLMError

    lines: queue.Queue = queue.Queue()  # each line, then None or the exception it ended with
    over = threading.Event()
    replies = []

    def read() -> None:
        try:
            with httpx.stream("POST", **request) as r:
                replies.append(r)
                if over.is_set():  # cancelled just before the reply came
                    return
                if r.status_code >= 400:
                    r.read()
                    raise LLMError(f"Ollama couldn't download {name}: {r.text[:300]}")
                for line in r.iter_lines():
                    if over.is_set():
                        return
                    lines.put(line)
            lines.put(None)
        except Exception as e:  # noqa: BLE001 - raised again below, on the caller's thread
            lines.put(e)

    threading.Thread(target=read, daemon=True, name="ollama-pull-reader").start()
    try:
        while not cancelled():
            try:
                line = lines.get(timeout=CANCEL_CHECK_S)
            except queue.Empty:
                continue
            if line is None:
                return
            if isinstance(line, Exception):
                raise line
            yield line
    finally:
        over.set()
        for r in replies:
            _hang_up(r)


def _hang_up(reply) -> None:
    """Close the connection under a reply another thread may be waiting on: that ends its wait."""
    stream = getattr(reply, "extensions", {}).get("network_stream")
    sock = stream.get_extra_info("socket") if stream is not None else None
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:  # closed already
            pass


def pull_problem(e: Exception, name: str) -> str:
    """Why a writer's download stopped. ``pull_model``'s own messages are written for the
    person; ``errors.explain`` would take Ollama's for a failure while writing a script."""
    from steno_dictation.errors import explain
    from steno_dictation.llm.base import LLMError, LLMUnavailable

    if "file does not exist" in str(e):
        return f"Ollama has no writer named {name}. The names are at https://ollama.com/library"
    why = explain(e)
    if isinstance(e, LLMError | LLMUnavailable) and why.kind in ("ollama", "writer"):
        return str(e)
    return why.message


def recommended_writer(vram_gb: float) -> tuple[str, float]:
    """The Gemma 4 model that suits this graphics card: (name, download GB)."""
    from steno_dictation.service.recommend import GEMMA_TIERS, writer_fits

    for name, size, _ in GEMMA_TIERS:
        if name != "gemma4:31b" and writer_fits(name, size, vram_gb):
            return name, size
    return GEMMA_TIERS[-1][0], GEMMA_TIERS[-1][1]


def installed_mode() -> bool:
    return INSTALLED
