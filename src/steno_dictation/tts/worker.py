"""Client for engine workers: TTS engines that run in their own env under ``engines/<name>/``.

The worker is a persistent subprocess speaking JSON lines (protocol: ``engines/_worker.py``).
It starts on first use, keeps its model loaded between calls, and ``close()`` frees the GPU.
Its stderr goes to ``<logs>/<engine>-worker.log`` (``_paths.LOG_DIR``) so a chatty library can't
block the pipe; the log is restarted when it grows past a few MB. Each start and stop gets a
dated line there, and in the run's log via ``logging`` (2026-11-04).
"""

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from steno_dictation._paths import APP_ROOT, INSTALLED, LOG_DIR, engine_env
from steno_dictation._procs import exit_text, no_window

log = logging.getLogger("steno.engine")
ENGINES_DIR = APP_ROOT / "engines"  # each engine's worker code and pyproject (read-only)
LOG_LIMIT = 5_000_000  # bytes: a worker log past this starts over (one old copy is kept)
STALL_S = 900.0  # no reply and no new log output for this long: the worker is stuck
# ...times this when it said it runs on the processor, where one batch of lines can take longer
# than STALL_S with nothing to log (2026-11-11). A heartbeat thread in the worker was the other
# choice, but it would keep beating while the real work hangs, and stuck would never show.
CPU_STALL_FACTOR = 4.0
# Engines that ask only for what's in Set up's download, and the large files it must have
OFFLINE_FILES = {
    "qwen3tts": ("model.safetensors", "speech_tokenizer/model.safetensors"),
    "imagegen": (
        *(f"text_encoder/model-0000{n}-of-00003.safetensors" for n in (1, 2, 3)),
        *(f"transformer/diffusion_pytorch_model-0000{n}-of-00003.safetensors" for n in (1, 2, 3)),
        "vae/diffusion_pytorch_model.safetensors",
    ),
}
# The clock goes on while Windows sleeps. A wait of ``poll_s`` that took this much longer means
# the computer slept, engine included, so the time doesn't count as silence (2026-12-24).
ASLEEP_S = 60.0
# An engine that crashes, sends a garbled reply, or fails a request is started again and asked
# again, this many times (2026-11-11). Requests only write files, so asking twice is safe. One
# that went quiet for STALL_S, or ran out of graphics memory with one line at a time, gets one
# more start: a third wait of that length, or a third load, would only hide a real problem.
# Anything else (card not supported, no internet for the model, disk full) isn't tried again.
ENGINE_RESTARTS = 2
RESTARTS_BY_KIND = {"engine": ENGINE_RESTARTS, "timeout": 1, "gpu-memory": 1}
RESTART_PAUSE_S = 3.0  # lets the stopped engine's graphics memory be freed
# Called with a message when an engine has to run on the processor (no usable graphics card):
# it works, but many times slower. run_job turns these into run warnings.
warning_hooks: list = []
# Never hand credentials to engine subprocesses; they don't need network access to providers.
_SECRET_MARKERS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD")


class EngineNotInstalled(RuntimeError):
    pass


class WorkerError(RuntimeError):
    pass


class WorkerTimeout(WorkerError):
    pass


def engine_python(engine: str) -> Path:
    venv = engine_env(engine)
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def not_installed(engine: str) -> str:
    """What to say when an engine's environment isn't set up yet."""
    msg = (f"The {engine} engine isn't installed yet. Open Set up (at the top of the sidebar) "
           "and install it there; it downloads once.")  # fmt: skip
    if not INSTALLED:
        msg += f" (Or in a terminal: .\\scripts\\engine-uv.ps1 {engine} sync)"
    return msg


def _rotate(path: Path, limit: int = LOG_LIMIT) -> None:
    """Start a log over once it's large, keeping the previous one as ``<name>.1``."""
    try:
        if path.stat().st_size > limit:
            os.replace(path, path.with_suffix(path.suffix + ".1"))
    except OSError:
        pass


def _worker_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not any(m in k.upper() for m in _SECRET_MARKERS)}
    env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    return env


def _offline(engine: str) -> dict[str, str]:
    """An installed copy whose model download finished loads it without asking Hugging Face
    about it. Asking can fail every recording: where antivirus or a company proxy inspects
    HTTPS, the engine's own certificate list refuses the connection, and the library then
    doesn't use the copy it has (2026-12-24). If a file is gone (antivirus, a disk cleaner), the
    engine stays online and fetches it again."""
    from steno_dictation.service import installer

    files = OFFLINE_FILES.get(engine)
    if not (files and installer.INSTALLED and installer.model_downloaded(engine)):
        return {}
    copies = installer.model_snapshots(installer.ENGINE_MODELS[engine][0]).iterdir()
    whole = any(all((copy / f).is_file() for f in files) for copy in copies)
    return {"HF_HUB_OFFLINE": "1"} if whole else {}


def _pump(stream, lines: queue.Queue) -> None:
    try:
        for line in stream:
            lines.put(line)
    except (OSError, ValueError):
        pass
    finally:
        lines.put(None)  # end of output: the worker exited


def call_retrying(worker, op: str, restarts: int = ENGINE_RESTARTS, **kwargs) -> dict:
    """``worker.call``, and when the engine crashed, went quiet, or failed the request, start it
    again and ask again (see ``ENGINE_RESTARTS``). Quiet for the user: a line in the log. The
    last failure is raised as it is. (After a Stop there is nothing to honour here: Stop ends the
    run's whole process tree, this code included.)"""
    failures = 0
    while True:
        try:
            return worker.call(op, **kwargs)
        except WorkerError as e:
            from steno_dictation.errors import explain

            failures += 1
            if failures > min(restarts, RESTARTS_BY_KIND.get(explain(e).kind, 0)):
                raise
            first = (str(e).strip().splitlines() or [""])[0][:200]
            log.warning("%s engine: %s; starting it again (try %d)", worker.engine, first,
                        failures + 1)  # fmt: skip
            worker.close()  # the next call starts a new process
            time.sleep(RESTART_PAUSE_S)


class EngineWorker:
    def __init__(self, engine: str):
        self.engine = engine
        self.log_path = LOG_DIR / f"{engine}-worker.log"
        self._proc: subprocess.Popen | None = None
        self._log = None
        self._lines: queue.Queue | None = None
        self.device: str | None = None
        self.stall_s, self.poll_s = STALL_S, 5.0

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.running:
            return
        python = engine_python(self.engine)
        if not python.exists():
            raise EngineNotInstalled(not_installed(self.engine))
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            _rotate(self.log_path)
            self._log = open(self.log_path, "a", encoding="utf-8")  # noqa: SIM115 (kept open)
        except OSError as e:  # a log problem must not stop a recording
            log.warning("%s engine: no log file (%s)", self.engine, e)
            self._log = None
        self._note(f"starting (for process {os.getpid()})")
        self._proc = subprocess.Popen(
            [str(python), "-u", "worker.py"],
            cwd=ENGINES_DIR / self.engine,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log or subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            env=_worker_env() | _offline(self.engine),
            **no_window(),
        )
        # replies are read on a thread, so a stuck worker can be noticed (see _readline)
        self._lines = queue.Queue()
        threading.Thread(target=_pump, args=(self._proc.stdout, self._lines), daemon=True,
                         name=f"{self.engine}-replies").start()  # fmt: skip
        log.info("%s engine: process %d started", self.engine, self._proc.pid)
        try:
            self.device = str(self.call("hello").get("device") or "")
            log.info("%s engine: running on %s", self.engine, self.device or "an unknown device")
        except WorkerError as e:
            self.device = None
            log.warning("%s engine: no answer when it started: %s", self.engine, e)
        if self.on_cpu:
            who = "picture" if self.engine == "imagegen" else "voice"
            msg = (f"The {who} engine is running on the processor because it can't use the "
                   "graphics card. It works, but many times slower.")  # fmt: skip
            for hook in list(warning_hooks):
                hook(msg)

    def call(self, op: str, **kwargs) -> dict:
        self.start()
        assert self._proc and self._proc.stdin and self._proc.stdout
        try:
            self._proc.stdin.write(json.dumps({"op": op, **kwargs}) + "\n")
            self._proc.stdin.flush()
            line = self._readline()
            while line and not line.lstrip().startswith("{"):  # stray output; replies are JSON
                line = self._readline()
        except OSError as e:
            raise WorkerError(f"{self.engine} worker pipe failed: {e}{self._tail()}") from e
        if not line:
            how = self._exit_text() + (", on the processor" if self.on_cpu else "")
            self._note(f"exited unexpectedly ({how})")
            raise WorkerError(f"{self.engine} worker exited unexpectedly ({how}){self._tail()}")
        try:
            reply = json.loads(line)
        except ValueError as e:
            raise WorkerError(f"{self.engine} worker sent a garbled reply{self._tail()}") from e
        if not reply.pop("ok", False):
            raise WorkerError(f"{self.engine} worker: {reply.get('error')}{self._tail()}")
        return reply

    @property
    def on_cpu(self) -> bool:
        """It said (in its hello) that it runs on the processor."""
        return bool(self.device and self.device.lower().startswith("cpu"))

    def _readline(self) -> str:
        """The worker's next line ("" when it exits). Waits as long as the worker is working,
        judged by its log growing (model downloads and loading write progress there); after
        ``stall_s`` (``CPU_STALL_FACTOR`` times that on the processor) without a reply or a new
        log line, it's stuck: kill it. Time the computer slept doesn't count."""
        limit = self.stall_s * (CPU_STALL_FACTOR if self.on_cpu else 1.0)
        size, changed = self._log_size(), time.monotonic()
        looked = changed
        while True:
            try:
                line = self._lines.get(timeout=self.poll_s)
                return line or ""
            except queue.Empty:
                now_size, now = self._log_size(), time.monotonic()
                slept = now - looked > self.poll_s + ASLEEP_S
                looked = now
                if now_size != size or slept:
                    size, changed = now_size, now
                elif now - changed > limit:
                    self._note(f"nothing for {limit / 60:.0f} minutes: stopping it")
                    tail = self._tail()
                    self._proc.kill()
                    raise WorkerTimeout(
                        f"{self.engine} worker stopped responding (nothing for "
                        f"{limit / 60:.0f} minutes){tail}"
                    ) from None

    def _note(self, text: str) -> None:
        """A dated line in the worker's log, from this side. Never fails: it's only a log."""
        try:
            self._log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} === {text}\n")
            self._log.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def _exit_text(self) -> str:
        """How the worker ended, once its output has closed."""
        try:
            return exit_text(self._proc.wait(timeout=5.0))
        except subprocess.TimeoutExpired:
            return "still shutting down"

    def _log_size(self) -> int:
        try:
            if self._log:
                self._log.flush()
            return self.log_path.stat().st_size
        except (OSError, ValueError):
            return -1

    def _tail(self, lines: int = 15) -> str:
        if self._log:
            self._log.flush()
        try:
            tail = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        except OSError:
            return ""
        return f"\n--- {self.log_path} (last {lines} lines) ---\n" + "\n".join(tail)

    def close(self, timeout: float = 30.0) -> None:
        if self.running:
            try:
                self.call("shutdown")
                self._proc.wait(timeout=timeout)
            except (WorkerError, subprocess.TimeoutExpired, OSError) as e:
                log.warning("%s engine: stopped by force: %s", self.engine, e)
                self._proc.kill()
                self._proc.wait()
            self._note(f"stopped ({exit_text(self._proc.returncode)})")
            log.info("%s engine: stopped (%s)", self.engine, exit_text(self._proc.returncode))
        self._proc = None
        if self._log:
            self._log.close()
            self._log = None

    def __del__(self):
        try:
            self.close(timeout=5.0)
        except Exception:
            pass
