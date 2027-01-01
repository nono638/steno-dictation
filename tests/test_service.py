import re
import sys
import threading
import time
import warnings
from pathlib import Path

import psutil
import pytest
import yaml

from steno_dictation.service import JobService, RunBusy, RunState
from steno_dictation.service.jobservice import LOCK_NAME

FAKE = Path(__file__).with_name("fake_runner.py")
JOB = "name: t\nidea: a fire\nvariants: [{category: qa}]\n"


def service(mode: str, tmp_path: Path) -> JobService:
    pidfile = tmp_path / "grandchild.pid"
    return JobService(lambda *a: [sys.executable, str(FAKE), mode, str(pidfile)],
                      run_lock=tmp_path / "run.lock")  # fmt: skip


def collect(svc: JobService) -> list:
    events = []
    svc.subscribe(events.append)
    return events


@pytest.fixture(autouse=True)
def _pytest_keeps_its_own_logging(monkeypatch):
    """``runner.main`` in this process mustn't leave it logging to a captured stream."""
    monkeypatch.setattr("steno_dictation.service.runner._keep_everything_in_the_log", lambda: None)


def test_a_runs_process_keeps_logging_and_a_native_crash_in_its_log(tmp_path):
    import subprocess

    code = ("import ctypes, faulthandler, logging, sys\n"
            "if sys.platform == 'win32': ctypes.windll.kernel32.SetErrorMode(2)\n"
            "from steno_dictation.service import runner\n"
            "proto = runner.claim_stdout()\nrunner._keep_everything_in_the_log()\n"
            "logging.getLogger('steno.engine').info('up to 4 lines at a time')\n"
            "def in_a_library(): faulthandler._sigsegv()\nin_a_library()\n")  # fmt: skip
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                       cwd=tmp_path)  # fmt: skip
    assert r.returncode != 0
    assert "INFO steno.engine: up to 4 lines at a time" in r.stderr
    assert "in_a_library" in r.stderr


def test_run_reports_events_and_finishes_done(tmp_path):
    svc = service("noisy", tmp_path)  # non-JSON chatter on stdout is skipped
    events = collect(svc)
    run = svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    states = [e.data["state"] for e in events if e.type == "state"]
    assert states == ["starting", "running", "done"]
    assert {e.type for e in events} >= {"phase", "llm", "item", "log", "done"}
    assert all(e.run_id == run for e in events)
    info = svc.info
    assert info.phase == "llm" and info.llm["model"] == "fake:1b" and info.item["label"] == "a"


def test_a_finished_run_releases_both_locks(tmp_path):
    svc = service("done", tmp_path)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    assert lock_is_free(tmp_path / "out" / LOCK_NAME) and lock_is_free(tmp_path / "run.lock")


def test_a_run_works_from_a_snapshot_of_the_job(tmp_path):
    svc = service("done", tmp_path)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    (snap,) = (tmp_path / "out" / "logs").glob("job-*.yaml")
    assert snap.read_text(encoding="utf-8") == JOB


@pytest.mark.parametrize("mode, msg", [("fail", "boom"), ("crash", "exit code 7")])
def test_failures_are_reported(tmp_path, mode, msg):
    svc = service(mode, tmp_path)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.FAILED
    # what a run said is the message; an exit code is for Copy details, never on screen
    assert msg in (svc.info.error if mode == "fail" else svc.info.error_details)
    assert "exit code" not in svc.info.error


def _grandchild(tmp_path: Path) -> psutil.Process:
    """The "engine worker" a hanging fake run starts, once it has said who it is."""
    pidfile = tmp_path / "grandchild.pid"
    deadline = time.monotonic() + 30
    while not (pidfile.exists() and pidfile.read_text().strip()):
        assert time.monotonic() < deadline, "the fake run never started its worker"
        time.sleep(0.05)
    return psutil.Process(int(pidfile.read_text()))


def test_stop_kills_the_whole_tree_and_only_once(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    unloaded = []
    monkeypatch.setattr(js, "_unload_ollama", lambda llm: unloaded.append(llm["model"]))
    svc = service("hang", tmp_path)
    events = collect(svc)
    svc.start(JOB, tmp_path / "out")
    grandchild = _grandchild(tmp_path)
    results = []
    threads = [threading.Thread(target=lambda: results.append(svc.stop())) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, False, False, True]  # concurrent stops: one wins
    assert svc.wait(20) is RunState.STOPPED
    grandchild.wait(10)  # raises TimeoutExpired if the "engine worker" survived
    assert not grandchild.is_running()
    states = [e.data["state"] for e in events if e.type == "state"]
    assert states == ["starting", "running", "stopping", "stopped"]
    assert len(unloaded) == 1  # the stopped run's writer is unloaded, once


def test_a_second_run_is_refused_while_one_is_going(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    monkeypatch.setattr(js, "_unload_ollama", lambda llm: None)
    svc = service("hang", tmp_path)
    svc.start(JOB, tmp_path / "out")
    try:
        with pytest.raises(RunBusy):
            svc.start(JOB, tmp_path / "out2")
        assert svc.info.run_id == 1 and not (tmp_path / "out2").exists()
    finally:
        svc.stop()
    assert svc.wait(20) is RunState.STOPPED


def test_stop_with_nothing_running_does_nothing(tmp_path):
    svc = service("done", tmp_path)
    assert svc.stop() is False and svc.info.state is RunState.IDLE
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    assert svc.stop() is False and svc.info.state is RunState.DONE  # a finished run stays done
    assert not svc.info.error_details  # nothing failed: nothing for Copy details


def test_a_stopped_service_can_run_again(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    monkeypatch.setattr(js, "_unload_ollama", lambda llm: None)
    svc = service("hang", tmp_path)
    svc.start(JOB, tmp_path / "out")
    svc.stop()
    assert svc.wait(20) is RunState.STOPPED
    assert svc.start(JOB, tmp_path / "out") == 2
    svc.stop()
    assert svc.wait(20) is RunState.STOPPED


def test_invalid_job_is_rejected_before_anything_starts(tmp_path):
    from steno_dictation.jobs import JobError

    svc = service("done", tmp_path)
    with pytest.raises(JobError):
        svc.start("name: t\nvariants: [{categry: qa}]\n", tmp_path / "out")
    assert svc.info.state is RunState.IDLE and not (tmp_path / "out").exists()


def test_locks_are_held_by_the_os_across_processes(tmp_path):
    """Another process holding the machine-wide or the folder lock blocks a start; a lock
    file left behind by a process that died blocks nothing."""
    import subprocess

    out = tmp_path / "out"
    out.mkdir()
    (out / LOCK_NAME).write_text("process 999999: a crashed run")  # stale file, no OS lock
    svc = service("done", tmp_path)
    svc.start(JOB, out)
    assert svc.wait(20) is RunState.DONE
    for held in (tmp_path / "run.lock", out / LOCK_NAME):
        code = ("import time\nfrom steno_dictation.service.locks import FileLock\n"
                f"FileLock(r'{held}').acquire('job other')\nprint('held', flush=True)\n"
                "time.sleep(30)\n")  # fmt: skip
        holder = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                                  text=True)  # fmt: skip
        try:
            assert holder.stdout.readline().strip() == "held"
            with pytest.raises(RunBusy, match="job other"):
                svc.start(JOB, out)
            assert svc.info.state is RunState.DONE  # unchanged
        finally:
            holder.kill()
            holder.wait()
    svc.start(JOB, out)  # the OS released the dead holder's locks
    assert svc.wait(20) is RunState.DONE


def test_events_arrive_in_order_even_for_instant_runs(tmp_path):
    for _ in range(5):
        svc = service("crash", tmp_path)  # exits immediately: the reader races start()
        events = []
        svc.subscribe(events.append)
        svc.start(JOB, tmp_path / "out")
        assert svc.wait(20) is RunState.FAILED
        assert [e.data["state"] for e in events if e.type == "state"] == [
            "starting", "running", "failed"]  # fmt: skip


def test_setup_failure_releases_the_locks(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    svc = service("done", tmp_path)

    def boom(*a, **k):
        raise OSError("no such interpreter")

    monkeypatch.setattr(js.subprocess, "Popen", boom)
    with pytest.raises(OSError):
        svc.start(JOB, tmp_path / "out")
    assert svc.info.state is RunState.FAILED and "couldn't start" in svc.info.error
    monkeypatch.undo()
    svc.start(JOB, tmp_path / "out")  # not blocked by a leaked lock
    assert svc.wait(20) is RunState.DONE


def _wait_for_llm(svc):
    deadline = time.monotonic() + 30
    while not svc.info.llm:
        assert time.monotonic() < deadline, "the run never said which writer it uses"
        time.sleep(0.05)


def test_a_run_stopped_while_writing_unloads_its_writer(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    unloaded = []
    monkeypatch.setattr(js, "_unload_ollama", lambda llm: unloaded.append(llm["model"]))
    svc = service("hang", tmp_path)  # the fake runner reports phase llm and model fake:1b
    svc.start(JOB, tmp_path / "out")
    _wait_for_llm(svc)
    svc.stop()
    assert svc.wait(20) is RunState.STOPPED and unloaded == ["fake:1b"]


def test_a_crashing_unload_still_finishes_the_run(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    def bad_unload(llm):
        raise ValueError("invalid URL")

    monkeypatch.setattr(js, "_unload_ollama", bad_unload)
    svc = service("hang", tmp_path)
    svc.start(JOB, tmp_path / "out")
    _wait_for_llm(svc)
    svc.stop()
    assert svc.wait(20) is RunState.STOPPED
    svc.start(JOB, tmp_path / "out")  # locks were released
    svc.stop()
    assert svc.wait(20) is RunState.STOPPED


def test_listener_errors_do_not_break_the_run(tmp_path):
    svc = service("done", tmp_path)

    def bad(ev):
        raise RuntimeError("listener bug")

    svc.subscribe(bad)
    events = collect(svc)  # a later listener still hears everything
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(10) is RunState.DONE
    assert [e.data["state"] for e in events if e.type == "state"] == [
        "starting", "running", "done"]  # fmt: skip


def test_start_runs_the_whole_job_unless_asked_otherwise_and_numbers_the_runs(tmp_path):
    asked = []

    def command(job_file, out_dir, scripts_only, regenerate, rerecord):
        asked.append((scripts_only, regenerate, rerecord))
        return [sys.executable, str(FAKE), "done", str(tmp_path / "pid")]

    svc = JobService(command, run_lock=tmp_path / "run.lock")
    assert svc.start(JOB, tmp_path / "out") == 1
    assert svc.wait(20) is RunState.DONE and svc.info.scripts_only is False
    assert svc.start(JOB, tmp_path / "out", scripts_only=True) == 2
    assert svc.wait(20) is RunState.DONE and svc.info.scripts_only is True
    assert asked == [(False, False, False), (True, False, False)]
    assert sorted(p.name.split("-")[-1] for p in (tmp_path / "out" / "logs").glob("job-*")) == [
        "run1.yaml", "run2.yaml"]  # fmt: skip


def test_wait_returns_once_every_event_is_delivered(tmp_path):
    svc = service("done", tmp_path)
    heard = []

    def slow(ev):
        time.sleep(0.1)
        heard.append(ev)

    svc.subscribe(slow)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait() is RunState.DONE
    assert heard[-1].type == "state" and heard[-1].data["state"] == "done"


def test_wait_gives_up_at_its_timeout_when_a_listener_hangs(tmp_path):
    """Timed from the end of the run, so a slow start (a busy computer) can't use up the 2 s."""
    svc = service("done", tmp_path)
    release = threading.Event()
    svc.subscribe(lambda ev: release.wait(60))
    svc.start(JOB, tmp_path / "out")
    result = []
    try:
        deadline = time.monotonic() + 30
        while svc.info.state is not RunState.DONE:  # the state doesn't wait for the listener
            assert time.monotonic() < deadline, svc.info
            time.sleep(0.05)
        waiter = threading.Thread(target=lambda: result.append(svc.wait(2)), daemon=True)
        start = time.monotonic()
        waiter.start()
        waiter.join(30)
        took = time.monotonic() - start
        assert result == [RunState.DONE], "wait() ignored its timeout"
        assert 1.9 <= took < 30  # it waited for the stuck listener, but not forever
    finally:
        release.set()


def test_stopped_is_reported_only_once_the_runs_processes_are_gone(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    monkeypatch.setattr(js, "_unload_ollama", lambda llm: None)
    order = []

    class WatchedTree(js.ProcessTree):
        def wait_empty(self, timeout):
            empty = super().wait_empty(timeout)
            order.append(("empty", empty))
            return empty

    monkeypatch.setattr(js, "ProcessTree", WatchedTree)
    svc = service("hang", tmp_path)
    svc.subscribe(lambda ev: order.append(ev.data["state"]) if ev.type == "state" else None)
    svc.start(JOB, tmp_path / "out")
    try:
        _wait_for_llm(svc)
    finally:
        svc.stop()
    assert svc.wait(20) is RunState.STOPPED
    assert ("empty", True) in order and order.index(("empty", True)) < order.index("stopped")


@pytest.mark.parametrize("phase", ["tts", "check"])
def test_a_run_stopped_after_writing_leaves_ollama_alone(tmp_path, monkeypatch, phase):
    import steno_dictation.service.jobservice as js

    unloaded = []
    monkeypatch.setattr(js, "_unload_ollama", lambda llm: unloaded.append(llm["model"]))
    svc = inline_service(tmp_path, "import time\nemit('phase', name='llm')\n"
                         "emit('llm', provider='ollama', model='fake:1b', local=True)\n"
                         f"emit('phase', name='{phase}')\n"
                         "while True:\n    time.sleep(1)\n")  # fmt: skip
    svc.start(JOB, tmp_path / "out")
    try:
        for _ in range(200):
            if svc.info.phase == phase:
                break
            time.sleep(0.05)
    finally:
        svc.stop()
    assert svc.wait(20) is RunState.STOPPED
    assert svc.info.phase == phase and unloaded == []  # that phase unloaded the writer itself


def test_runner_protocol_with_a_fake_run_job(tmp_path, monkeypatch, capfd):
    """The real runner: waits for go, emits events and done, logs to stderr."""
    import io
    import json

    import steno_dictation.jobs as jobs_mod
    from steno_dictation.service import runner

    job = tmp_path / "job.yaml"
    job.write_text(JOB, encoding="utf-8")

    def fake_run_job(job, out_dir, scripts_only, regenerate, log, events, rerecord=False):
        events("phase", name="llm", items=1)
        log("writing")
        return Path(out_dir)

    monkeypatch.setattr(jobs_mod, "run_job", fake_run_job)
    monkeypatch.setattr(sys, "stdin", io.StringIO("go\n"))
    monkeypatch.setattr(runner, "_exit_when_parent_goes", lambda: None)  # would os._exit pytest
    monkeypatch.setattr(warnings, "formatwarning", warnings.formatwarning)  # main sets it
    monkeypatch.setattr("steno_dictation.service.system.describe_hardware", lambda: ["The card"])
    lines = []
    monkeypatch.setattr(runner, "claim_stdout", lambda: type("W", (), {
        "write": lambda self, s: lines.append(s), "flush": lambda self: None})())  # fmt: skip
    assert runner.main([str(job), str(tmp_path / "o"), "--scripts-only"]) == 0
    msgs = [json.loads(s) for s in lines]
    assert [m["type"] for m in msgs] == ["phase", "log", "done"]
    head, *rest = capfd.readouterr().err.splitlines()  # the log: who ran it, then log lines
    assert head.startswith("Steno Dictation Generator ") and "Python 3.12" in head
    assert rest == ["job: job.yaml, scripts_only", "The card", "--- llm: 1 to do", "writing",
                    "done"]  # fmt: skip


def test_runner_logs_why_a_run_failed(tmp_path, monkeypatch, capfd):
    import io

    import steno_dictation.jobs as jobs_mod
    from steno_dictation.errors import UserError
    from steno_dictation.service import runner

    job = tmp_path / "job.yaml"
    job.write_text(JOB, encoding="utf-8")

    def failing_run_job(*a, **k):
        raise UserError("The voices aren't installed. Open Set up.")

    monkeypatch.setattr(jobs_mod, "run_job", failing_run_job)
    monkeypatch.setattr(sys, "stdin", io.StringIO("go\n"))
    monkeypatch.setattr(runner, "_exit_when_parent_goes", lambda: None)
    monkeypatch.setattr(warnings, "formatwarning", warnings.formatwarning)

    def no_sensors():
        raise RuntimeError("NVML exploded")

    monkeypatch.setattr("steno_dictation.service.system.describe_hardware", no_sensors)
    lines = []
    monkeypatch.setattr(runner, "claim_stdout", lambda: type("W", (), {
        "write": lambda self, s: lines.append(s), "flush": lambda self: None})())  # fmt: skip
    assert runner.main([str(job), str(tmp_path / "o")]) == 1
    err = capfd.readouterr().err
    assert "Traceback" in err
    assert "couldn't describe the hardware: RuntimeError: NVML exploded" in err  # and it went on
    assert err.rstrip().endswith("failed: The voices aren't installed. Open Set up.")


def test_run_log_lines_start_with_the_time():
    import io
    import re

    from steno_dictation.service.runner import Stamped

    out = io.StringIO()
    s = Stamped(out)
    s.write("one\ntw")
    s.write("o\nthree\n")
    s.write("")
    assert re.fullmatch(r"(\d\d:\d\d:\d\d (one|two|three)\n){3}", out.getvalue())


def test_run_log_warnings_take_one_line():
    from steno_dictation.service.runner import _one_line_warning

    path = r"C:\venv\Lib\torch\jit\_script.py"
    text = _one_line_warning(FutureWarning("x is deprecated"), FutureWarning, path, 1491)
    assert text == "warning: FutureWarning: x is deprecated (_script.py:1491)\n"


def inline_service(tmp_path: Path, *codes: str) -> JobService:
    """A service whose runner is a short Python program; one program per start, in order."""
    scripts = []
    for i, code in enumerate(codes):
        script = tmp_path / f"runner{i}.py"
        script.write_text("import json, sys\nif sys.stdin.readline().strip() != 'go':\n"
                          "    sys.exit(2)\ndef emit(kind, **d):\n"
                          "    print(json.dumps({'type': kind, **d}), flush=True)\n" + code,
                          encoding="utf-8")  # fmt: skip
        scripts.append(script)
    return JobService(lambda *a: [sys.executable, str(scripts.pop(0))],
                      run_lock=tmp_path / "run.lock")  # fmt: skip


def lock_is_free(path: Path) -> bool:
    from steno_dictation.service.locks import FileLock, LockBusy

    lock = FileLock(path)
    try:
        lock.acquire("check", wait_s=0)
    except LockBusy:
        return False
    lock.release()
    return True


def test_runner_command_passes_the_run_options():
    from steno_dictation.service.jobservice import _runner_command

    cmd = _runner_command(Path("j.yaml"), Path("out"), True, False, rerecord=True)
    assert cmd[1:5] == ["-u", "-m", "steno_dictation.service.runner", "j.yaml"]
    assert cmd[5:] == ["out", "--scripts-only", "--rerecord"]
    assert not Path(cmd[0]).name.lower().startswith("pythonw")  # console python: no windows
    assert _runner_command(Path("j"), Path("o"), False, True)[-1] == "--regenerate"


def test_prepare_runs_under_both_locks_before_the_run(tmp_path):
    from steno_dictation.service.scripts import archive

    out = tmp_path / "out"
    draft = out / "scripts" / "qa-1"
    draft.mkdir(parents=True)
    (draft / "script.txt").write_text("Q. Old?\nA. Old.\n", encoding="utf-8")
    seen = {}

    def prepare():
        seen["folder"] = lock_is_free(out / LOCK_NAME)
        seen["machine"] = lock_is_free(tmp_path / "run.lock")
        seen["snapshot"] = (out / "logs").exists()
        seen["moved"] = archive([draft], out)

    svc = service("done", tmp_path)
    svc.start(JOB, out, prepare=prepare)
    assert svc.wait(20) is RunState.DONE
    assert seen["folder"] is False and seen["machine"] is False  # nobody else could get in
    assert seen["snapshot"] is False  # before the run's own files were written
    assert not draft.exists() and (seen["moved"][0] / "script.txt").exists()


def test_a_failing_prepare_starts_nothing_and_releases_the_locks(tmp_path):
    svc = service("done", tmp_path)
    events = collect(svc)

    def prepare():
        raise PermissionError("a draft is open in another program")

    with pytest.raises(PermissionError):
        svc.start(JOB, tmp_path / "out", prepare=prepare)
    assert svc.info.state is RunState.IDLE and svc.info.run_id == 0
    assert not (tmp_path / "out" / "logs").exists()
    assert lock_is_free(tmp_path / "out" / LOCK_NAME) and lock_is_free(tmp_path / "run.lock")
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    assert [e.data["state"] for e in events if e.type == "state"] == [
        "starting", "running", "done"]  # fmt: skip


def test_a_failure_after_containment_kills_the_child_and_releases_the_locks(tmp_path, monkeypatch):
    import io

    import steno_dictation.service.jobservice as js

    started = []

    class BrokenPipeTree(js.ProcessTree):
        def __init__(self, proc):
            super().__init__(proc)
            started.append((proc, proc.stdin))  # the real pipe stays open: the child waits
            proc.stdin = io.StringIO()
            proc.stdin.close()  # so telling it to go fails

    monkeypatch.setattr(js, "ProcessTree", BrokenPipeTree)
    svc = service("hang", tmp_path)
    with pytest.raises(ValueError):
        svc.start(JOB, tmp_path / "out")
    assert svc.info.state is RunState.FAILED and "couldn't start" in svc.info.error
    proc, pipe = started[0]
    try:
        assert proc.wait(10) is not None  # TimeoutExpired if the child was left waiting
    finally:
        proc.kill()
        pipe.close()
    assert lock_is_free(tmp_path / "out" / LOCK_NAME) and lock_is_free(tmp_path / "run.lock")


def test_a_child_that_cannot_be_contained_is_killed_and_the_run_fails(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    started = []

    def no_tree(proc):
        started.append(proc)
        raise PermissionError("resume denied")

    monkeypatch.setattr(js, "ProcessTree", no_tree)
    svc = service("hang", tmp_path)
    with pytest.raises(PermissionError):
        svc.start(JOB, tmp_path / "out")
    assert svc.info.state is RunState.FAILED and "couldn't start" in svc.info.error
    try:
        assert started[0].wait(10) is not None  # never left suspended or running
    finally:
        started[0].kill()
    assert lock_is_free(tmp_path / "out" / LOCK_NAME) and lock_is_free(tmp_path / "run.lock")


def test_shutdown_stops_the_run_and_waits_for_it(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    unloaded = []
    monkeypatch.setattr(js, "_unload_ollama", lambda llm: unloaded.append(llm["model"]))
    svc = service("hang", tmp_path)
    svc.shutdown()  # nothing running: returns at once
    assert svc.info.state is RunState.IDLE
    svc.start(JOB, tmp_path / "out")
    grandchild = _grandchild(tmp_path)
    svc.shutdown(30)
    assert svc.info.state is RunState.STOPPED
    grandchild.wait(10)  # the "engine worker" is gone once shutdown returns
    assert unloaded == ["fake:1b"]  # closed while writing: Ollama was told to unload


def test_an_unsubscribed_listener_hears_nothing(tmp_path):
    svc = service("done", tmp_path)
    late = []
    unsubscribe = svc.subscribe(late.append)
    unsubscribe()
    unsubscribe()  # twice is harmless
    heard = collect(svc)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    assert heard and late == []


def test_an_uncontained_run_warns_that_stop_works_one_by_one(tmp_path, monkeypatch):
    import steno_dictation.service.jobservice as js

    class LooseTree(js.ProcessTree):
        def __init__(self, proc):
            super().__init__(proc)
            self.contained = False

    monkeypatch.setattr(js, "ProcessTree", LooseTree)
    svc = service("done", tmp_path)
    events = collect(svc)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    logs = [e.data["text"] for e in events if e.type == "log"]
    assert any("could not be grouped" in t for t in logs)


def test_progress_and_warnings_reach_the_run_info_and_reset_next_run(tmp_path):
    svc = inline_service(
        tmp_path,
        "emit('phase', name='tts', items=1)\nemit('item', label='a')\n"
        "emit('progress', fraction=0.5)\nemit('warning', text='no videos')\n"
        "emit('log', text='writing qa-1')\nemit('script', label='qa-1', text='Q. Hi?')\n"
        "emit('warning', text='the pace check was skipped')\nemit('done', out_dir='x')\n",
        "emit('phase', name='llm')\nemit('done', out_dir='x')\n",
    )
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    info = svc.info
    assert info.phase == "tts" and info.item["label"] == "a" and info.fraction == 0.5
    assert info.warnings == ("no videos", "the pace check was skipped")
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.DONE
    assert svc.info.warnings == () and svc.info.fraction is None and svc.info.item is None


@pytest.mark.parametrize("code, msg", [
    ("sys.exit(0)\n", "exit code 0"),  # exit 0 without "done" is not success
    ("emit('done', out_dir='x')\nsys.exit(4)\n", "exit code 4"),
])  # fmt: skip
def test_done_needs_both_the_done_event_and_exit_code_zero(tmp_path, code, msg):
    svc = inline_service(tmp_path, code)
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(20) is RunState.FAILED
    assert msg in svc.info.error_details and "Report a problem" in svc.info.error
    assert "exit code" not in svc.info.error and "kept" in svc.info.error


def test_the_app_log_says_what_each_run_did(tmp_path, caplog):
    """For troubleshooting later: each run's start (with its run log), a stop, and its end."""
    import logging

    svc = inline_service(tmp_path, "emit('done', out_dir='x')\n",
                         "emit('error', message='No voices.')\nsys.exit(1)\n",
                         "import time\ntime.sleep(60)\n")  # fmt: skip
    with caplog.at_level(logging.INFO, logger="steno.run"):
        svc.start(JOB, tmp_path / "out", scripts_only=True)
        assert svc.wait(20) is RunState.DONE
        svc.start(JOB, tmp_path / "out")
        assert svc.wait(20) is RunState.FAILED
        svc.start(JOB, tmp_path / "out", rerecord=True)
        svc.stop()
        assert svc.wait(30) is RunState.STOPPED
    lines = [r.getMessage() for r in caplog.records if r.name == "steno.run"]
    assert len(lines) == 7
    assert re.match(r"run 1 started as process \d+: t \(scripts only\) \(log: ", lines[0])
    assert lines[0].endswith(".log)") and "run-" in lines[0]
    assert lines[1] == "run 1 done"
    assert re.match(r"run 2 started as process \d+: t \(log: ", lines[2])
    assert lines[3] == "run 2 failed (exit code 1): No voices."
    assert re.match(r"run 3 started as process \d+: t \(record again\) \(log: ", lines[4])
    assert lines[5:] == ["run 3: stop requested", "run 3 stopped"]


def test_a_crash_while_watching_kills_the_run_and_releases_the_locks(tmp_path, monkeypatch):
    import types

    import steno_dictation.service.jobservice as js

    def broken_loads(line):
        raise RuntimeError("reader bug")

    monkeypatch.setattr(js, "json", types.SimpleNamespace(loads=broken_loads,
                                                          JSONDecodeError=ValueError))  # fmt: skip
    svc = service("hang", tmp_path)  # would never end by itself
    svc.start(JOB, tmp_path / "out")
    assert svc.wait(30) is RunState.FAILED
    assert "lost track of the run" in svc.info.error and "reader bug" not in svc.info.error
    assert lock_is_free(tmp_path / "out" / LOCK_NAME) and lock_is_free(tmp_path / "run.lock")


# --- Ollama unload after a Stop ------------------------------------------------------------------
class _FakeOllama:
    def __init__(self, loaded_checks, ps_fails=False, post_fails=0):
        self.loaded_checks = list(loaded_checks)  # True = still loaded at that check
        self.ps_fails = ps_fails
        self.post_fails = post_fails  # the first N unload requests fail
        self.posts = []

    def post(self, url, json, timeout, trust_env):
        self.posts.append((url, json))
        if len(self.posts) <= self.post_fails:
            raise OSError("connection reset")

    def get(self, url, timeout, trust_env):
        if self.ps_fails:
            raise OSError("connection refused")
        loaded = self.loaded_checks.pop(0) if self.loaded_checks else True
        models = [{"name": "gemma4:26b"}] if loaded else [{"name": "other:1b"}]
        return type("R", (), {"json": lambda self: {"models": models}})()


def _fake_unload_env(monkeypatch, fake):
    import types

    import httpx

    import steno_dictation.service.jobservice as js

    clock = [0.0]

    def sleep(s):
        clock[0] += s

    monkeypatch.setattr(httpx, "post", fake.post)
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(js, "time", types.SimpleNamespace(sleep=sleep, monotonic=lambda: clock[0]))
    return js


LLM = {"provider": "ollama", "model": "gemma4:26b", "host": "http://gpu-box:11434/", "local": True}


@pytest.mark.parametrize("llm", [
    {**LLM, "provider": "anthropic"}, {**LLM, "provider": "openai"}, {**LLM, "local": False},
    {**LLM, "model": ""}])  # fmt: skip
def test_unload_leaves_cloud_and_remote_models_alone(monkeypatch, llm):
    fake = _FakeOllama([False])
    js = _fake_unload_env(monkeypatch, fake)
    js._unload_ollama(llm)
    assert fake.posts == []


def test_unload_repeats_until_the_model_is_gone(monkeypatch):
    fake = _FakeOllama([True, True, False])  # a load the killed run started finishes late
    js = _fake_unload_env(monkeypatch, fake)
    js._unload_ollama(LLM)
    assert len(fake.posts) == 3
    assert all(p == ("http://gpu-box:11434/api/generate", {"model": "gemma4:26b", "keep_alive": 0})
               for p in fake.posts)  # fmt: skip


def test_a_failed_unload_request_is_checked_and_tried_again(monkeypatch):
    fake = _FakeOllama([True, False], post_fails=1)  # the first request is lost
    js = _fake_unload_env(monkeypatch, fake)
    js._unload_ollama(LLM)
    assert len(fake.posts) == 2 and fake.loaded_checks == []


def test_unload_gives_up_after_a_while(monkeypatch):
    fake = _FakeOllama([])  # never unloads
    js = _fake_unload_env(monkeypatch, fake)
    js._unload_ollama(LLM, settle_s=5)
    assert 4 <= len(fake.posts) <= 7  # bounded, never forever


def test_unload_stops_asking_when_ollama_is_gone(monkeypatch):
    gone = _FakeOllama([], ps_fails=True)
    js = _fake_unload_env(monkeypatch, gone)
    js._unload_ollama(LLM)
    assert len(gone.posts) == 1


# --- OS file locks -------------------------------------------------------------------------------
def test_a_file_lock_names_its_holder_and_refuses_a_second_taker(tmp_path):
    import os

    from steno_dictation.service.locks import FileLock, LockBusy

    path = tmp_path / "x" / "y" / "run.lock"  # folders made as needed
    a, b = FileLock(path), FileLock(path)
    a.acquire("job fire")
    try:
        assert a.held and not b.held
        with pytest.raises(LockBusy, match=f"process {os.getpid()}: job fire"):
            b.acquire("job other", wait_s=0)
        assert not b.held
    finally:
        a.release()


def test_a_file_lock_cant_be_taken_twice_by_its_holder(tmp_path):
    from steno_dictation.service.locks import FileLock, LockBusy

    a = FileLock(tmp_path / "run.lock")
    a.acquire("job fire")
    try:
        with pytest.raises(LockBusy, match="already held by this process"):
            a.acquire("again")
        assert a.held and "job fire" in a.holder()  # still the first taker's
    finally:
        a.release()


def test_a_released_lock_names_no_one_and_can_be_taken(tmp_path):
    from steno_dictation.service.locks import FileLock

    path = tmp_path / "run.lock"
    a, b = FileLock(path), FileLock(path)
    a.acquire("job fire")
    a.release()
    a.release()  # releasing twice is harmless
    assert not a.held and a.holder() == ""
    b.acquire("job other", wait_s=0)
    assert "job other" in b.holder()
    b.release()
    assert FileLock(tmp_path / "missing" / "lock").holder() == ""  # no file: no one


def test_releasing_a_lock_never_raises(tmp_path, monkeypatch):
    import steno_dictation.service.locks as locks

    a = locks.FileLock(tmp_path / "run.lock")
    a.acquire("job")

    def bad_unlock(fd):
        raise OSError("handle gone")

    monkeypatch.setattr(locks, "_unlock", bad_unlock)
    a.release()
    assert not a.held
    monkeypatch.undo()
    b = locks.FileLock(tmp_path / "run.lock")
    b.acquire("next")  # closing the file gave the lock back
    b.release()


# --- process trees -------------------------------------------------------------------------------
SPAWNER = ("import subprocess, sys, time\n"
           "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
           "print(c.pid, flush=True)\ntime.sleep(600)\n")  # fmt: skip


def _start_tree(code: str):
    import subprocess

    from steno_dictation.service.proctree import ProcessTree, popen_kwargs

    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                            **popen_kwargs())  # fmt: skip
    return proc, ProcessTree(proc)


def _gone(pid: int) -> bool:
    try:
        psutil.Process(pid).wait(10)
    except psutil.NoSuchProcess:
        pass
    return not psutil.pid_exists(pid)


def _reap(proc, *pids):
    """Clean up after a failed test: only processes this test started."""
    for pid in pids:
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass
    proc.kill()
    proc.wait(10)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Objects")
def test_an_uncontained_tree_still_stops_its_children(monkeypatch):
    import steno_dictation.service.proctree as pt

    monkeypatch.setattr(pt._k32, "AssignProcessToJobObject", lambda job, handle: 0)
    proc, tree = _start_tree(SPAWNER)
    monkeypatch.undo()
    grandchild = int(proc.stdout.readline())
    try:
        assert not tree.contained
        tree.kill()  # falls back to stopping each process it found
        assert tree.wait_empty(10)
        assert _gone(grandchild)
        assert proc.wait(10) is not None  # the child itself too
        tree.close()
    finally:
        _reap(proc, grandchild)


def test_wait_empty_is_false_while_the_tree_runs():
    proc, tree = _start_tree(SPAWNER)
    grandchild = int(proc.stdout.readline())
    try:
        assert tree.contained
        result = []
        waiter = threading.Thread(target=lambda: result.append(tree.wait_empty(1.5)), daemon=True)
        waiter.start()
        waiter.join(10)
        assert result == [False]  # gave up after its timeout
        tree.kill()
        assert tree.wait_empty(10) is True
        assert _gone(grandchild)
        tree.close()
        tree.close()
    finally:
        _reap(proc, grandchild)


def test_killing_a_tree_whose_child_already_exited_is_harmless():
    proc, tree = _start_tree("pass")
    proc.wait(10)
    tree.kill()
    tree.kill()
    assert tree.wait_empty(5)
    tree.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Objects")
def test_killing_a_tree_after_its_child_exited_still_stops_the_grandchildren():
    proc, tree = _start_tree("import subprocess, sys\n"
                             "c = subprocess.Popen([sys.executable, '-c', 'import time; "
                             "time.sleep(600)'])\nprint(c.pid, flush=True)\n")  # fmt: skip
    grandchild = int(proc.stdout.readline())
    try:
        proc.wait(30)  # the run is gone, its engine worker isn't
        tree.kill()
        assert _gone(grandchild)
    finally:
        tree.close()
        _reap(proc, grandchild)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Objects")
def test_closing_a_tree_stops_whatever_still_runs_in_it():
    proc, tree = _start_tree(SPAWNER)
    grandchild = int(proc.stdout.readline())
    try:
        tree.close()  # e.g. the app closing: kill-on-close
        assert _gone(grandchild) and proc.wait(10) is not None
    finally:
        _reap(proc, grandchild)


@pytest.mark.skipif(sys.platform != "win32", reason="suspended start is Windows-only")
def test_a_child_does_not_run_until_its_tree_holds_it(tmp_path):
    import subprocess

    from steno_dictation.service.proctree import ProcessTree, popen_kwargs

    ran = tmp_path / "ran"
    proc = subprocess.Popen([sys.executable, "-c", f"open(r'{ran}', 'w').close()"],
                            **popen_kwargs())  # fmt: skip
    try:
        for _ in range(40):  # 2 s: plenty for a running child to get there
            if ran.exists():
                break
            time.sleep(0.05)
        assert not ran.exists()  # suspended: it can't start anything outside the job
        tree = ProcessTree(proc)
        assert proc.wait(30) == 0 and ran.exists()
        tree.close()
    finally:
        proc.kill()


@pytest.mark.skipif(sys.platform != "win32", reason="suspended start is Windows-only")
def test_a_child_that_cannot_be_resumed_is_killed(monkeypatch):
    import subprocess
    import types

    import steno_dictation.service.proctree as pt

    def no_process(pid):
        raise psutil.AccessDenied(pid)

    proc = subprocess.Popen([sys.executable, "-c", "pass"], **pt.popen_kwargs())
    monkeypatch.setattr(pt, "psutil", types.SimpleNamespace(Process=no_process,
                                                            Error=psutil.Error))  # fmt: skip
    try:
        with pytest.raises(psutil.Error):
            pt.ProcessTree(proc)
        assert proc.wait(10) is not None  # killed, not left suspended forever
    finally:
        proc.kill()  # if it wasn't, don't leave it behind


# --- the runner (child side of the protocol) -----------------------------------------------------
def _in_process_runner(monkeypatch, stdin: str):
    import io

    from steno_dictation.service import runner

    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    monkeypatch.setattr(runner, "_exit_when_parent_goes", lambda: None)
    lines = []
    monkeypatch.setattr(runner, "claim_stdout", lambda: type("W", (), {
        "write": lambda self, s: lines.append(s), "flush": lambda self: None})())  # fmt: skip
    return runner, lines


@pytest.mark.parametrize("stdin", ["", "stop\n"])  # the parent closed the pipe; anything but go
def test_runner_does_nothing_without_go(tmp_path, monkeypatch, stdin):
    import steno_dictation.jobs as jobs_mod

    called = []
    monkeypatch.setattr(jobs_mod, "run_job", lambda *a, **k: called.append(a))
    runner, lines = _in_process_runner(monkeypatch, stdin)
    job = tmp_path / "job.yaml"
    job.write_text(JOB, encoding="utf-8")
    assert runner.main([str(job), str(tmp_path / "o")]) == 2
    assert lines == [] and called == []


def test_runner_reports_a_failed_job_in_plain_words(tmp_path, monkeypatch):
    import json

    import steno_dictation.jobs as jobs_mod
    from steno_dictation.jobs import JobError

    def failing_run_job(*a, **k):
        k["events"]("phase", name="llm")
        raise JobError("the script lacks the required word 'spatter'")

    monkeypatch.setattr(jobs_mod, "run_job", failing_run_job)
    runner, lines = _in_process_runner(monkeypatch, "go\n")
    job = tmp_path / "job.yaml"
    job.write_text(JOB, encoding="utf-8")
    assert runner.main([str(job), str(tmp_path / "o")]) == 1
    msgs = [json.loads(s) for s in lines]
    assert [m["type"] for m in msgs] == ["phase", "error"]  # never "done"
    err = msgs[-1]
    assert "required word 'spatter'" in err["message"] and "Traceback" not in err["message"]
    assert "JobError" in err["details"] and err["error_kind"]


def test_claim_stdout_keeps_stray_prints_off_the_protocol(tmp_path):
    import subprocess

    code = ("import os\nfrom steno_dictation.service.runner import claim_stdout\n"
            "proto = claim_stdout()\nprint('library chatter')\nos.write(1, b'raw fd 1\\n')\n"
            "proto.write('{\"type\": \"log\"}\\n')\nproto.flush()\n")  # fmt: skip
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       cwd=tmp_path)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ['{"type": "log"}']
    assert "library chatter" in r.stderr and "raw fd 1" in r.stderr


def test_the_real_runner_process_reports_a_bad_job_file(tmp_path):
    import json
    import os
    import subprocess

    job = tmp_path / "job.yaml"
    job.write_text("name: t\nvariants: [{categry: qa}]\n", encoding="utf-8")
    cmd = [sys.executable, "-u", "-m", "steno_dictation.service.runner", str(job),
           str(tmp_path / "o")]  # fmt: skip
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run(cmd, input="go\n", capture_output=True, text=True, timeout=120, env=env,
                       encoding="utf-8")  # fmt: skip
    assert r.returncode == 1, r.stderr
    msgs = [json.loads(line) for line in r.stdout.splitlines()]  # nothing but JSON lines
    assert msgs[-1]["type"] == "error" and "categry" in msgs[-1]["message"]
    assert "Traceback" in r.stderr
    assert "Memory: " in r.stderr and "raphics card" in r.stderr  # what it ran on, and what's free
    nogo = subprocess.run(cmd, input="", capture_output=True, text=True, timeout=120, env=env)
    assert nogo.returncode == 2 and nogo.stdout == ""
    assert not (tmp_path / "o").exists()


class _Exited(Exception):
    pass


@pytest.mark.parametrize("parent_state", ["exits", "zombie", "unreadable"])
def test_runner_exits_soon_after_its_parent_dies(monkeypatch, parent_state):
    import types

    from steno_dictation.service import runner

    checks = []
    fake_psutil = types.ModuleType("psutil")
    fake_psutil.Error = type("Error", (Exception,), {})
    fake_psutil.STATUS_ZOMBIE = "zombie"

    class Parent:
        def is_running(self):
            checks.append(1)
            return parent_state != "exits" or len(checks) < 3

        def status(self):
            if parent_state == "unreadable":
                raise fake_psutil.Error("access denied")
            return "zombie" if parent_state == "zombie" else "running"

    fake_psutil.Process = lambda: types.SimpleNamespace(parent=lambda: Parent())
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.setattr(runner, "time", types.SimpleNamespace(sleep=lambda s: None))

    def exit_(code):
        raise _Exited(code)

    monkeypatch.setattr(runner, "os", types.SimpleNamespace(_exit=exit_))
    with pytest.raises(_Exited) as e:
        runner._exit_when_parent_goes()
    assert e.value.args == (3,)
    assert len(checks) == (3 if parent_state == "exits" else 1)


def test_runner_without_a_parent_does_not_watch(monkeypatch):
    import types

    from steno_dictation.service import runner

    fake_psutil = types.ModuleType("psutil")
    fake_psutil.Process = lambda: types.SimpleNamespace(parent=lambda: None)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    assert runner._exit_when_parent_goes() is None


def test_a_run_stopped_while_describing_pictures_unloads_the_writer(tmp_path, monkeypatch):
    """The scene descriptions use the job's writer, in the images phase (2026-11-07 audit): a Stop
    there used to leave its ~18 GB in Ollama, against running.md."""
    import steno_dictation.service.jobservice as js

    unloaded = []
    monkeypatch.setattr(js, "_unload_ollama", lambda llm: unloaded.append(llm["model"]))
    svc = inline_service(tmp_path, "import time\nemit('phase', name='images')\n"
                         "emit('llm', provider='ollama', model='fake:1b', local=True)\n"
                         "while True:\n    time.sleep(1)\n")  # fmt: skip
    svc.start(JOB, tmp_path / "out")
    try:
        for _ in range(200):
            if svc.info.phase == "images" and svc.info.llm:
                break
            time.sleep(0.05)
    finally:
        svc.stop()
    assert svc.wait(20) is RunState.STOPPED
    assert unloaded == ["fake:1b"]


def test_the_real_service_and_runner_finish_a_run(tmp_path):
    """Everything real but the work: the default command, the process tree, the go handshake, the
    events, and the log (2026-11-07 audit: only a failing job had been through the real runner)."""
    script = tmp_path / "s.txt"
    script.write_text("Q. Where were you?\nA. At home.\n", encoding="utf-8")
    job = f"name: t\nvariants: [{{script: '{script.as_posix()}', wpm: 180}}]\n"
    svc = JobService(run_lock=tmp_path / "run.lock")
    svc.start(job, tmp_path / "out", scripts_only=True)
    assert svc.wait(120) is RunState.DONE, svc.info.error
    assert (tmp_path / "out" / "job.yaml").is_file()
    text = svc.info.log_path.read_text(encoding="utf-8")
    assert "raphics card" in text and "done" in text and "Traceback" not in text


def test_a_run_log_that_cant_be_written_doesnt_hide_the_error(tmp_path):
    """Disk full: the traceback can't reach the log, and the person must still hear why. Writing
    the log used to raise before the error event went out."""
    import json
    import subprocess

    job = tmp_path / "job.yaml"
    job.write_text("name: t\nvariants: [{categry: qa}]\n", encoding="utf-8")
    code = (
        "import sys\nfrom steno_dictation.service import runner\n"
        "class Full:\n"
        "    def write(self, s): raise OSError(28, 'No space left on device')\n"
        "    def flush(self): raise OSError(28, 'No space left on device')\n"
        "    def fileno(self): return 2\n"
        "real = runner.claim_stdout\n"
        "def claim():\n    proto = real()\n    sys.stderr._stream = Full()\n    return proto\n"
        "runner.claim_stdout = claim\n"
        f"sys.exit(runner.main([{str(job)!r}, {str(tmp_path / 'o')!r}]))\n"
    )
    r = subprocess.run([sys.executable, "-c", code], input="go\n", capture_output=True, text=True,
                       encoding="utf-8", timeout=120)  # fmt: skip
    assert r.returncode == 1, r.stderr
    last = json.loads(r.stdout.splitlines()[-1])
    assert last["type"] == "error" and "categry" in last["message"]


def test_a_busy_lock_waits_as_long_as_it_was_told_then_gives_up(tmp_path):
    """Windows' clock ticks about every 15 ms, so a test with no wait can't tell "at the deadline"
    from "past it": this one has to pass the deadline to get its answer."""
    from steno_dictation.service.locks import FileLock, LockBusy

    path = tmp_path / "run.lock"
    a, b = FileLock(path), FileLock(path)
    a.acquire("job fire")
    start = time.monotonic()
    with pytest.raises(LockBusy, match="job fire"):
        b.acquire("job other", wait_s=0.3)
    assert time.monotonic() - start >= 0.3 and not b.held
    a.release()


def test_a_lock_freed_during_the_wait_is_taken(tmp_path):
    """A dead process's lock isn't released at once on Windows, which is why it waits at all."""
    import threading

    from steno_dictation.service.locks import FileLock

    path = tmp_path / "run.lock"
    a, b = FileLock(path), FileLock(path)
    a.acquire("job fire")
    timer = threading.Timer(0.2, a.release)
    timer.start()
    try:
        b.acquire("job other", wait_s=20)
        assert b.held and "job other" in b.holder()
    finally:
        timer.join()
        b.release()


# --- what a run's start and end depend on --------------------------------------------------------
def test_another_accounts_run_blocks_a_start_and_frees_this_accounts_lock(tmp_path):
    from steno_dictation.service.jobservice import RunLocks
    from steno_dictation.service.locks import LockBusy

    class TakenFlag:
        def acquire(self):
            raise LockBusy("another Windows account on this computer is making recordings")

        def release(self):
            pytest.fail("a flag this run never got must not be released")

    locks = RunLocks(tmp_path / "out", run_lock=tmp_path / "run.lock", machine=TakenFlag())
    with pytest.raises(RunBusy, match="another Windows account.*one at a time"):
        locks.acquire("job t")
    assert lock_is_free(tmp_path / "run.lock") and not (tmp_path / "out").exists()


@pytest.mark.parametrize("text", ["name: [unclosed\n", "- just\n- a list\n", "plain text"])
def test_a_job_that_isnt_a_mapping_is_passed_on_unchanged(text, tmp_path):
    from steno_dictation.service.jobservice import absolute_paths

    assert absolute_paths(text, tmp_path) == text  # parse_job says what's wrong with it


def test_a_rented_gpu_that_cant_be_reached_after_a_run_is_a_warning(monkeypatch):
    import steno_dictation.service.jobservice as js
    from steno_dictation.service import rental

    def unreachable():
        raise OSError("RunPod's API didn't answer")

    monkeypatch.setattr(rental, "cancel_leftovers", unreachable)
    assert "couldn't reach RunPod" in js._cancel_rented()
    monkeypatch.setattr(rental, "cancel_leftovers", lambda: 0)  # nothing left there
    assert js._cancel_rented() == ""


def test_a_machine_flag_taken_twice_by_its_holder_is_held_once():
    import os

    from steno_dictation.service.locks import MachineFlag

    flag = MachineFlag(rf"Local\steno-test-twice-{os.getpid()}")
    flag.acquire()
    try:
        handle = flag._handle
        flag.acquire()
        assert flag._handle == handle
    finally:
        flag.release()
    flag.release()  # and released twice is harmless


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows named object")
@pytest.mark.parametrize("error, busy", [(5, True), (2, False)])
def test_a_machine_flag_windows_wont_make(monkeypatch, error, busy):
    """Access denied: another account's run made it. Any other failure (no Global namespace):
    the run goes on with the per-user lock alone."""
    import ctypes
    import types

    from steno_dictation.service.locks import LockBusy, MachineFlag

    def create_mutex(*args):
        return None  # NULL: no handle

    kernel32 = types.SimpleNamespace(CreateMutexW=create_mutex)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: kernel32)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: error)
    flag = MachineFlag("unused")
    if busy:
        with pytest.raises(LockBusy, match="another Windows account"):
            flag.acquire()
    else:
        flag.acquire()
    assert flag._handle is None
    flag.release()


def test_a_process_already_gone_doesnt_stop_a_kill(monkeypatch):
    import types

    import steno_dictation.service.proctree as pt

    proc, tree = _start_tree("import time; time.sleep(600)")
    killed = []

    class Gone:
        def kill(self):
            killed.append(self)
            raise psutil.NoSuchProcess(1)

    try:
        fake = types.SimpleNamespace(Error=psutil.Error, Process=lambda pid: types.SimpleNamespace(
            children=lambda recursive: [Gone(), Gone()]))  # fmt: skip
        monkeypatch.setattr(pt, "psutil", fake)
        tree.kill()
        monkeypatch.undo()
        assert len(killed) == 2  # tried each one
        assert proc.wait(10) is not None
    finally:
        tree.close()
        _reap(proc)


# from the 2026-11-11 sweep (was in test_gui_sweep.py)
def test_a_run_folder_that_cant_be_made_says_why_not_in_use(tmp_path, monkeypatch):
    from steno_dictation.errors import explain
    from steno_dictation.service import jobservice

    job = tmp_path / "job"
    locks = jobservice.RunLocks(job, run_lock=tmp_path / "run.lock")
    real_mkdir = Path.mkdir

    def denied(self, *a, **k):
        if self == job:  # Controlled Folder Access, say
            raise PermissionError(5, "Access is denied", str(job))
        return real_mkdir(self, *a, **k)

    monkeypatch.setattr(Path, "mkdir", denied)
    with pytest.raises(PermissionError) as e:
        locks.acquire("test")
    assert "in use" not in explain(e.value).message
    locks.run.acquire("again")  # the machine-wide lock was let go
    locks.run.release()


def test_one_run_per_computer_across_windows_accounts():
    """2026-11-11: the run lock was per user; a Global named object is seen by every account."""
    import os
    import sys

    from steno_dictation.service.locks import LockBusy, MachineFlag

    if sys.platform != "win32":
        pytest.skip("Windows only")
    name = rf"Local\steno-test-run-{os.getpid()}"  # the same rules as Global\, in this session
    first, second = MachineFlag(name), MachineFlag(name)
    first.acquire()
    try:
        with pytest.raises(LockBusy):
            second.acquire()
    finally:
        first.release()
    second.acquire()  # gone with its holder: never stale
    second.release()


def test_an_installed_copy_takes_the_machine_flag(tmp_path, monkeypatch):
    from steno_dictation.service import jobservice
    from steno_dictation.service.locks import MachineFlag

    taken = []
    flag = MachineFlag("unused")
    monkeypatch.setattr(flag, "acquire", lambda: taken.append("acquire"))
    monkeypatch.setattr(flag, "release", lambda: taken.append("release"))
    locks = jobservice.RunLocks(tmp_path / "job", run_lock=tmp_path / "run.lock", machine=flag)
    locks.acquire("test")
    locks.release()
    assert taken == ["acquire", "release"]
    monkeypatch.setattr(jobservice, "INSTALLED", False)
    assert jobservice.RunLocks(tmp_path / "j2", run_lock=tmp_path / "r2.lock").machine is None


def test_relative_paths_in_a_job_are_made_absolute_for_the_run(tmp_path):
    from steno_dictation.service.jobservice import absolute_paths

    full = (tmp_path / "a.txt").as_posix()
    text = (
        "name: p\nsources: [{file: notes/case.txt}, {url: 'https://example.com'}]\n"
        f"variants: [{{wpm: 180, script: my.txt}}, {{wpm: 200, script: '{full}'}}]\n"
    )
    data = yaml.safe_load(absolute_paths(text, tmp_path))
    assert data["sources"][0]["file"] == str((tmp_path / "notes" / "case.txt").resolve())
    assert data["sources"][1] == {"url": "https://example.com"}
    assert data["variants"][0]["script"] == str((tmp_path / "my.txt").resolve())
    assert Path(data["variants"][1]["script"]) == tmp_path / "a.txt"
    plain = "name: p\nvariants: [{wpm: 180, draft: qa}]\n"
    assert absolute_paths(plain, tmp_path) == plain  # nothing relative: unchanged, byte for byte
