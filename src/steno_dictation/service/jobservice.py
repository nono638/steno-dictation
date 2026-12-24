"""Job service: start, watch, and stop job runs. Front-end neutral (Qt GUI now, a web API later).

One run at a time on this computer, since GPU models run one after another: a machine-wide
OS lock (other GUI windows and ``steno batch`` take it too) plus a lock on the output folder.
A run is a child process (``runner``) working from a snapshot of the job, so editing the job
afterwards can't change work in progress. While it runs, the only control is ``stop()``: it
kills the whole process tree at once (TTS engine workers included), waits until every process
in it is gone (so their VRAM is free), and, if the run was writing scripts, asks Ollama to
unload its model, since Ollama is a separate server we don't own; and it cancels what the run
left on a rented GPU (``rental.cancel_leftovers``; also when a run fails or is done).

Listeners get ``RunEvent``s in order, on the service's dispatcher thread; a front end must hand
them to its own thread (the GUI does this with a queued Qt signal).
"""

import json
import logging
import os
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

from steno_dictation._paths import CACHE_DIR, INSTALLED, PROJECT_ROOT
from steno_dictation._procs import exit_text
from steno_dictation.service.locks import FileLock, LockBusy, MachineFlag
from steno_dictation.service.proctree import ProcessTree, popen_kwargs

LOCK_NAME = ".run.lock"
RUN_LOCK = CACHE_DIR / "run.lock"  # machine-wide: one run at a time
logger = logging.getLogger("steno.run")  # the app log: runs started, stopped, and how they ended


class RunState(StrEnum):
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


ACTIVE = frozenset({RunState.STARTING, RunState.RUNNING, RunState.STOPPING})


class RunBusy(RuntimeError):
    """A run is already active (here, in another window, or in `steno batch`)."""


@dataclass(frozen=True)
class RunEvent:
    run_id: int
    type: str  # "state", or a runner event: log, phase, llm, engine, item, script, done, error
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RunInfo:
    run_id: int = 0
    state: RunState = RunState.IDLE
    out_dir: Path | None = None
    scripts_only: bool = False
    started: float | None = None
    finished: float | None = None
    phase: str | None = None  # llm / tts / check
    item: dict | None = None  # the runner's latest "item" event
    fraction: float | None = None  # progress within the current item (0..1), when reported
    llm: dict | None = None  # provider, model, host, local
    error: str | None = None  # in plain English (errors.explain)
    error_details: str | None = None  # the technical details, for "Copy details"
    warnings: tuple[str, ...] = ()  # problems the run survived (a skipped check, no videos)
    log_path: Path | None = None

    @property
    def active(self) -> bool:
        return self.state in ACTIVE


class RunLocks:
    """The machine-wide run lock plus the output folder's lock. OS locks: released by the OS
    if the holder dies, so a crash never leaves a folder blocked."""

    def __init__(
        self, out_dir: Path, run_lock: Path = RUN_LOCK, machine: MachineFlag | None = None
    ):
        self.out_dir = Path(out_dir)
        self.run = FileLock(run_lock)
        self.folder = FileLock(self.out_dir / LOCK_NAME)
        # other Windows accounts: only an installed copy (a checkout is one developer's, and
        # parallel test processes must not see each other's runs)
        self.machine = machine if machine is not None else (MachineFlag() if INSTALLED else None)

    def acquire(self, what: str) -> None:
        try:
            self.run.acquire(what)
        except LockBusy as e:
            raise RunBusy(f"another run is active on this computer ({e}). Runs go one at a "
                          "time because they share the graphics card; try again when it's "
                          "finished.") from None  # fmt: skip
        if self.machine is not None:
            try:
                self.machine.acquire()
            except LockBusy as e:
                self.run.release()
                raise RunBusy(f"{e}. Runs go one at a time because they share the graphics "
                              "card; try again when it's finished.") from None  # fmt: skip
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self.folder.acquire(what)
        except LockBusy as e:
            self._release_machine()
            raise RunBusy(f"This job's folder is in use by another run ({e}). Wait until it "
                          "finishes, then try again.") from None  # fmt: skip
        except OSError:  # no permission, disk full, path too long: errors.explain says which
            self._release_machine()
            raise

    def _release_machine(self) -> None:
        if self.machine is not None:
            self.machine.release()
        self.run.release()

    def release(self) -> None:
        self.folder.release()
        self._release_machine()


def absolute_paths(job_yaml: str, base: Path | None = None) -> str:
    """``job_yaml`` with relative ``script:`` and source ``file:`` paths made absolute against
    ``base`` (the current folder: where they were checked). The run process starts in the app's
    own folder, so a relative path that the window found would be missing there."""
    import yaml

    try:
        data = yaml.safe_load(job_yaml)
    except yaml.YAMLError:
        return job_yaml
    if not isinstance(data, dict):
        return job_yaml
    base = Path(base) if base is not None else Path.cwd()
    changed = False
    for key, field_name in (("variants", "script"), ("sources", "file")):
        for item in data.get(key) or []:
            value = item.get(field_name) if isinstance(item, dict) else None
            if isinstance(value, str) and value and not Path(value).is_absolute():
                item[field_name] = str((base / value).resolve())
                changed = True
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True) if changed else job_yaml


def _runner_command(job_file: Path, out_dir: Path, scripts_only: bool, regenerate: bool,
                    rerecord: bool = False):  # fmt: skip
    from steno_dictation._procs import console_python

    # python.exe, not pythonw.exe: CREATE_NO_WINDOW then gives the run a hidden console that its
    # children (engine workers, ffmpeg) share, so none of them flashes a window
    cmd = [console_python(), "-u", "-m", "steno_dictation.service.runner", str(job_file),
           str(out_dir)]  # fmt: skip
    return (cmd + ["--scripts-only"] * scripts_only + ["--regenerate"] * regenerate
            + ["--rerecord"] * rerecord)  # fmt: skip


class JobService:
    def __init__(self, command: Callable[..., list[str]] = _runner_command,
                 run_lock: Path = RUN_LOCK):  # fmt: skip
        self._command = command  # tests swap in a fake runner
        self._run_lock = run_lock
        self._lock = threading.RLock()
        self._info = RunInfo()
        self._listeners: list[Callable[[RunEvent], None]] = []
        self._proc: subprocess.Popen | None = None
        self._tree: ProcessTree | None = None
        self._locks: RunLocks | None = None
        self._reader: threading.Thread | None = None
        self._stop_requested = False
        self._done_seen = False
        # Events are queued while the state lock is held, so listeners see them in the order
        # the state changed, and delivered by one thread outside any lock.
        self._events: queue.Queue[RunEvent] = queue.Queue()
        threading.Thread(target=self._deliver, name="run-events", daemon=True).start()

    # --- observing ---------------------------------------------------------------------------
    @property
    def info(self) -> RunInfo:
        with self._lock:
            return self._info

    def subscribe(self, fn: Callable[[RunEvent], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(fn)

        def unsubscribe() -> None:
            with self._lock:
                if fn in self._listeners:
                    self._listeners.remove(fn)

        return unsubscribe

    def _deliver(self) -> None:
        while True:
            ev = self._events.get()
            with self._lock:
                listeners = list(self._listeners)
            for fn in listeners:
                try:
                    fn(ev)
                except Exception:  # a broken listener must not stop delivery
                    logger.exception("a listener failed on a run event (%s)", ev.type)
            self._events.task_done()

    def _set(self, **changes) -> None:
        """Change the run info and queue a state event (call with ``self._lock`` held)."""
        self._info = replace(self._info, **changes)
        self._events.put(RunEvent(self._info.run_id, "state", {"state": str(self._info.state)}))

    # --- controlling -------------------------------------------------------------------------
    def start(self, job_yaml: str, out_dir: Path, scripts_only: bool = False,
              regenerate: bool = False, prepare=None,
              rerecord: bool = False) -> int:  # fmt: skip
        """Validate the job, snapshot it, and start a run. Returns the run id.
        Raises ``JobError`` for an invalid job, ``RunBusy`` if a run is active.
        ``prepare()`` runs once the locks are held, just before the run starts (e.g. to tidy
        the output folder while nothing else can use it)."""
        from steno_dictation.jobs import parse_job

        job = parse_job(job_yaml, "job")  # fail here, before any state changes
        job_yaml = absolute_paths(job_yaml)  # the run starts in another folder
        out_dir = Path(out_dir)
        with self._lock:  # held until the child is contained and told to go: stop() waits
            if self._info.active:
                raise RunBusy("A run is already going. Wait for it to finish, or press Stop.")
            locks = RunLocks(out_dir, self._run_lock)
            locks.acquire(f"job {job.name}")
            run_id = self._info.run_id + 1
            proc = tree = None
            try:
                if prepare is not None:
                    prepare()
                stamp = time.strftime("%Y%m%d-%H%M%S")
                logs = out_dir / "logs"
                logs.mkdir(parents=True, exist_ok=True)
                job_file = logs / f"job-{stamp}-run{run_id}.yaml"
                job_file.write_text(job_yaml, encoding="utf-8")
                log_path = logs / f"run-{stamp}-run{run_id}.log"
                self._stop_requested = self._done_seen = False
                self._set(run_id=run_id, state=RunState.STARTING, out_dir=out_dir,
                          scripts_only=scripts_only, started=time.time(), finished=None,
                          phase=None, item=None, fraction=None, llm=None, error=None,
                          error_details=None, warnings=(), log_path=log_path)  # fmt: skip
                with open(log_path, "w", encoding="utf-8") as log:
                    proc = subprocess.Popen(
                        self._command(job_file, out_dir, scripts_only, regenerate, rerecord),
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                        cwd=PROJECT_ROOT / "src",  # -m finds the package here even if the
                        # editable install's .pth can't be read (non-ASCII user folder, Python 3.12)
                        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                        text=True, encoding="utf-8", errors="replace", **popen_kwargs(),
                    )  # fmt: skip
                tree = ProcessTree(proc)  # contains the (suspended) child, then resumes it
                proc.stdin.write("go\n")
                proc.stdin.flush()
            except Exception as e:
                logger.exception("run %d could not start", run_id)
                if tree:
                    tree.kill()
                    tree.close()
                elif proc:
                    proc.kill()
                locks.release()
                if self._info.run_id == run_id:  # STARTING was announced: end it properly
                    from steno_dictation.errors import explain

                    logger.warning("could not start the run: %r", e)
                    self._set(state=RunState.FAILED, finished=time.time(),
                              error=f"The run couldn't start. {explain(e).message}")  # fmt: skip
                raise
            self._proc, self._tree, self._locks = proc, tree, locks
            if not tree.contained:
                self._events.put(RunEvent(run_id, "log", {"text": "warning: the run's child "
                                 "processes could not be grouped; Stop falls back to "
                                 "stopping them one by one."}))  # fmt: skip
            # the process number ties this line to the engine logs ("for process N")
            logger.info("run %d started as process %d: %s%s%s%s (log: %s)", run_id, proc.pid,
                        job.name, " (scripts only)" * scripts_only, " (write again)" * regenerate,
                        " (record again)" * rerecord, log_path)  # fmt: skip
            self._set(state=RunState.RUNNING)
            self._reader = threading.Thread(target=self._read, args=(run_id, proc, tree, locks),
                                            name=f"run-{run_id}-reader", daemon=True)  # fmt: skip
            self._reader.start()
        return run_id

    def stop(self) -> bool:
        """Stop the active run now. Returns False if nothing was running. Idempotent."""
        with self._lock:
            if self._info.state not in (RunState.STARTING, RunState.RUNNING):
                return False
            self._stop_requested = True
            self._set(state=RunState.STOPPING)
            logger.info("run %d: stop requested", self._info.run_id)
            tree = self._tree
        if tree:
            tree.kill()  # the reader sees EOF, then finishes the run as STOPPED
        return True

    def wait(self, timeout: float | None = None) -> RunState:
        """Wait for the run to end and its events to be delivered."""
        deadline = None if timeout is None else time.monotonic() + timeout
        reader = self._reader
        if reader is not None:
            reader.join(timeout)
        while self._events.unfinished_tasks and (deadline is None or time.monotonic() < deadline):
            time.sleep(0.01)
        return self.info.state

    def shutdown(self, timeout: float = 30.0) -> None:
        """For a closing front end: stop any run and wait for it to finish."""
        self.stop()
        self.wait(timeout)

    # --- the reader thread -------------------------------------------------------------------
    def _read(self, run_id: int, proc: subprocess.Popen, tree: ProcessTree,
              locks: RunLocks) -> None:  # fmt: skip
        """Relay the runner's events, then finish the run. Whatever happens here, the run
        ends in a final state and its locks are released (try/finally)."""
        crash = None
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                kind = str(msg.pop("type", "log"))
                with self._lock:
                    if kind == "phase":
                        self._info = replace(self._info, phase=msg.get("name"), item=None,
                                             fraction=None)  # fmt: skip
                    elif kind == "item":
                        self._info = replace(self._info, item=msg, fraction=None)
                    elif kind == "progress":
                        self._info = replace(self._info, fraction=msg.get("fraction"))
                    elif kind == "llm":
                        self._info = replace(self._info, llm=msg)
                    elif kind == "done":
                        self._done_seen = True
                    elif kind == "error":
                        self._info = replace(self._info, error=msg.get("message"),
                                             error_details=msg.get("details"))  # fmt: skip
                    elif kind == "warning":
                        self._info = replace(self._info, warnings=(
                            *self._info.warnings, str(msg.get("text", ""))))  # fmt: skip
                    self._events.put(RunEvent(run_id, kind, msg))
            rc = proc.wait()
        except Exception as e:  # never leave the run stuck in RUNNING / STOPPING
            crash, rc = e, None
            logger.exception("run %d: watching it failed", run_id)
            tree.kill()
        finally:
            with self._lock:
                stop_requested, done_seen = self._stop_requested, self._done_seen
                llm, phase, error = self._info.llm, self._info.phase, self._info.error
            if stop_requested or crash:
                tree.wait_empty(15.0)  # don't report STOPPED while a worker still holds VRAM
            tree.close()  # kill-on-close also reaps anything left behind
            try:
                proc.stdin.close()
            except (OSError, AttributeError):
                pass
            if done_seen and rc == 0:
                state = RunState.DONE
            elif stop_requested:
                state = RunState.STOPPED
            else:
                state = RunState.FAILED
                if crash:
                    logger.error("internal error while watching the run: %r", crash)
                error = (
                    "The app lost track of the run. The app log has the details; "
                    "Help → Report a problem collects them."
                    if crash
                    else error
                    or "The run stopped unexpectedly. Recordings already made are kept: try "
                    "again, and the run picks up from there. If it happens again, Help → "
                    "Report a problem collects the details."
                )
            if state is RunState.STOPPED and llm and phase in ("llm", "images"):
                # The killed run can't unload its model (Ollama would keep ~18 GB loaded for
                # minutes). Only in the phases that use it: writing, and describing the pictures'
                # scenes. The others unloaded it already.
                # Done while still STOPPING, so a new run can't load a model this unloads.
                try:
                    _unload_ollama(llm)
                except Exception:
                    logger.exception("run %d: couldn't unload the script writer", run_id)
            # ...nor can it cancel its work on a rented GPU, which costs money until it ends.
            # Also while still STOPPING: the next run sends work to the same place. And after a
            # run that's done: one whose pace check lost the connection couldn't cancel it.
            left = _cancel_rented()
            if left:
                with self._lock:
                    self._info = replace(self._info, warnings=(*self._info.warnings, left))
                    self._events.put(RunEvent(run_id, "warning", {"text": left}))
            with self._lock:
                self._proc = self._tree = self._locks = None
                locks.release()
                details = self._info.error_details
                if state is RunState.FAILED and not details:  # for Copy details, not the message
                    details = f"The run's process ended without an error report ({exit_text(rc)})."
                self._set(state=state, finished=time.time(), error=error, error_details=details)
            if state is RunState.FAILED:
                from steno_dictation.credentials import redact

                logger.warning("run %d failed (%s): %s", run_id, exit_text(rc), redact(str(error)))
            else:
                logger.info("run %d %s", run_id, state.value)


# --- helpers -----------------------------------------------------------------------------------
def _cancel_rented() -> str:
    """Cancel what a run left on RunPod (nothing is asked of RunPod when it
    left nothing). Returns a warning when that didn't work."""
    from steno_dictation.service import rental

    try:
        if not rental.cancel_leftovers():
            return ""
    except Exception:
        logger.exception("couldn't cancel the rented GPU's work")
    return ("The app couldn't reach RunPod to stop the rented GPU's last piece of work. RunPod "
            "stops it by itself when its time limit ends, and the app tries again the next time "
            "it starts. To stop it now, open RunPod's console (Serverless).")  # fmt: skip


def _unload_ollama(llm: dict, settle_s: float = 15.0) -> None:
    """Ask Ollama to unload the model, then check: a load the killed run started may still
    finish after the first request, so retry for a bounded time."""
    if llm.get("provider") != "ollama" or not llm.get("local") or not llm.get("model"):
        return
    import httpx

    from steno_dictation.llm.base import is_loopback
    from steno_dictation.llm.ollama import ollama_host

    host = (llm.get("host") or ollama_host()).rstrip("/")
    trust_env = not is_loopback(host)  # this computer's Ollama is never asked by proxy
    deadline = time.monotonic() + settle_s
    while True:
        try:  # keep_alive 0 with no prompt unloads immediately
            httpx.post(f"{host}/api/generate", json={"model": llm["model"], "keep_alive": 0},
                       timeout=10, trust_env=trust_env)  # fmt: skip
        except Exception:
            pass
        time.sleep(1.0)
        try:
            ps = httpx.get(f"{host}/api/ps", timeout=5, trust_env=trust_env).json()
            loaded = [m.get("name") for m in ps.get("models", [])]
        except Exception:
            return
        if llm["model"] not in loaded or time.monotonic() > deadline:
            return
