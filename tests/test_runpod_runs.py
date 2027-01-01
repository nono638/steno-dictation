"""Whole runs on a rented GPU against a fake RunPod: ``run_job``, the check before a run, Stop,
and ``steno batch``. The GUI's side is in test_runpod_gui.py."""

import json
import sys

import pytest

from fake_runpod import FakeRunPod, good_worker
from steno_dictation import cli, layout
from steno_dictation.jobs import JobError, parse_job, run_job, settings_schema
from steno_dictation.service import preflight, runpod, spend
from steno_dictation.service.runpod import RunPodError
from steno_dictation.service.system import GpuInfo, Hardware

SCRIPT = "BY MR. HARRIS:\n" + "".join(
    f"Q. Where were you at {i} o'clock on the night in question?\n"
    f"A. I was walking home along Main Street with my sister, number {i}.\n"
    for i in range(1, 11)
)


@pytest.fixture
def fake(monkeypatch):
    no_local_gpu(monkeypatch)
    return FakeRunPod().install(monkeypatch)


def make_job(tmp_path, n: int = 1, extra: str = ""):
    script = tmp_path / "mine.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    takes = "".join(f"- {{name: take{i}, wpm: {160 + 10 * i}, script: '{script.as_posix()}'}}\n"
                    for i in range(n))  # fmt: skip
    return parse_job(f"name: r\ncompute: runpod\nmp3: false\n{extra}variants:\n{takes}")


def no_local_gpu(monkeypatch):
    """A RunPod-only install: no PyTorch, no Silero, no Whisper. Every run here is one (and so
    no test loads a model on this computer)."""
    import steno_dictation.audio.vad as vad

    def missing():
        raise ImportError("No module named 'torch'")

    monkeypatch.setattr(vad, "_model", missing)


def test_a_recording_is_made_and_checked_without_a_graphics_card(fake, tmp_path):
    events, log = [], []
    out = run_job(make_job(tmp_path), tmp_path / "out", log=log.append,
                  events=lambda kind, **d: events.append((kind, d)))  # fmt: skip
    take = layout.Take(layout.recording_dir(out, "take0"))
    result = layout.read_json(take.result)
    assert take.wav.is_file() and take.answer_key.is_file()
    assert result["nominal_wpm"] == pytest.approx(160, rel=0.02) and result["asr"]
    ops = [b["input"]["op"] for b in fake.bodies]
    assert set(ops) == {"synth", "asr"} and ops[-1] == "asr"
    rented = [d for k, d in events if k == "rental"]
    assert rented[0]["state"] == "starting" and rented[-1]["dollars"] > 0
    summary = (out / layout.SUMMARY).read_text(encoding="utf-8")
    assert "Rented GPU: about" in summary and "Rented GPU".lower() in log[-1].lower()
    assert not layout.rented_dir(out).exists()  # nothing half-finished is left
    assert fake.alive() == [] and spend.open_jobs() == []
    assert spend.last_run()["job"] == "r"


def test_a_recording_already_made_rents_nothing(fake, tmp_path):
    run_job(make_job(tmp_path), tmp_path / "out", log=lambda s: None)
    calls = len(fake.calls)
    run_job(make_job(tmp_path), tmp_path / "out", log=lambda s: None)
    assert len(fake.calls) == calls


def test_a_failed_run_cancels_keeps_what_it_got_and_goes_on_from_there(fake, tmp_path):
    fake.script = ["ok", "ok", "ok", "ok", "engine", "engine"]
    with pytest.raises(RunPodError, match="second try"):
        run_job(make_job(tmp_path, 2), tmp_path / "out", log=lambda s: None)
    assert fake.alive() == [] and spend.open_jobs() == []
    sent = [json.dumps(b["input"], sort_keys=True) for b in fake.bodies]
    run_job(make_job(tmp_path, 2), tmp_path / "out", log=lambda s: None)
    again = [json.dumps(b["input"], sort_keys=True) for b in fake.bodies[len(sent) :]]
    assert not set(again) & set(sent[:4])  # what was paid for isn't paid for again
    assert sent[4] in again
    for name in ("take0", "take1"):
        assert layout.Take(layout.recording_dir(tmp_path / "out", name)).wav.is_file()


def test_the_monthly_limit_reached_midway_keeps_the_recordings_made(fake, tmp_path):
    def spend_it_all(payload):
        if payload["op"] == "asr":
            return good_worker(payload)
        spend.add("other", "x", 60, 3.0)
        return good_worker(payload)

    fake.worker = spend_it_all
    spend.save_choices({**runpod.DEFAULTS, "monthly_limit": 10})
    with pytest.raises(RunPodError) as e:
        run_job(make_job(tmp_path, 4), tmp_path / "out", log=lambda s: None)
    assert e.value.kind == "limit" and "Recordings already made are kept" in str(e.value)
    assert fake.alive() == [] and spend.open_jobs() == []
    made = [n for n in ("take0", "take1", "take2", "take3")
            if layout.Take(layout.recording_dir(tmp_path / "out", n)).wav.is_file()]  # fmt: skip
    assert made == ["take0"]


def test_a_check_that_cant_run_is_a_warning_not_a_second_round_of_waiting(fake, tmp_path):
    def no_asr(payload):
        if payload["op"] == "asr":
            raise AssertionError("not reached")
        return good_worker(payload)

    fake.worker = no_asr
    real = fake._run

    def run(url, ep, jid, body):
        if body["input"]["op"] == "asr":
            fake.script = ["engine"]
        return real(url, ep, jid, body)

    fake._run = run
    events = []
    run_job(make_job(tmp_path), tmp_path / "out", log=lambda s: None,
            events=lambda kind, **d: events.append((kind, d)))  # fmt: skip
    warned = [d["text"] for k, d in events if k == "warning"]
    assert any("speech check couldn't run" in w and "rented GPU" in w for w in warned)
    assert sum(b["input"]["op"] == "asr" for b in fake.bodies) == 2  # the rental's own retry only


def test_automatic_retries_off_reaches_the_rental(fake, tmp_path):
    fake.script = ["engine"]
    with pytest.raises(RunPodError):
        run_job(make_job(tmp_path, 1, "auto_retry: false\n"), tmp_path / "o", log=lambda s: None)
    assert len(fake.jobs) == 1


def test_voices_a_rented_gpu_cant_use_stop_the_run_before_its_script_is_written(fake, tmp_path):
    job = parse_job("name: r\nidea: x\ncompute: runpod\nengine: chatterbox\nvariants: [{}]\n")
    with pytest.raises(JobError, match="only use the qwen3tts voices"):
        run_job(job, tmp_path / "o")
    assert fake.calls == [] and not (tmp_path / "o" / "scripts").exists()


def test_a_run_says_renting_isnt_available_yet_before_anything_else(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(runpod, "IMAGE", "")
    with pytest.raises(RunPodError, match="isn't available in this version"):
        run_job(make_job(tmp_path), tmp_path / "o")
    assert fake.calls == []


def test_ctrl_c_during_a_run_cancels_its_rented_work(fake, tmp_path, monkeypatch):
    """``steno batch`` stopped from the keyboard while a piece of work is out."""
    from steno_dictation.service import rental

    def pulled(s):
        fake.sleep(s)
        if fake.t > 100:
            raise KeyboardInterrupt

    fake.script = ["forever"]
    monkeypatch.setattr(rental, "_sleep", pulled)
    with pytest.raises(KeyboardInterrupt):
        run_job(make_job(tmp_path), tmp_path / "out", log=lambda s: None)
    assert len(fake.jobs) == 1 and fake.alive() == [] and spend.open_jobs() == []
    assert spend.month_spent() > 0  # what it ran is counted


def test_compute_is_local_unless_a_job_says_otherwise():
    assert parse_job("idea: x\nvariants: [{}]").compute == "local"
    field = next(f for f in settings_schema() if f["name"] == "compute")
    assert field["choices"] == ("local", "runpod") and "credit" in field["help"]


# --- the check before a run
CPU_ONLY = Hardware("Windows", "cpu", 8, 16, 32.0, ())


@pytest.fixture
def ready(fake, monkeypatch):
    monkeypatch.setattr(preflight, "_free_gb", lambda path: 500.0)
    monkeypatch.setattr(preflight, "_hf_cached", lambda repo: False)
    monkeypatch.setattr(preflight, "online", lambda: pytest.fail("no download is needed"))
    monkeypatch.setattr(preflight, "_vram_used_by_others", lambda: 7.5)
    return fake


def test_preflight_passes_without_a_card_an_engine_or_a_download(ready, tmp_path):
    assert preflight.check(make_job(tmp_path), tmp_path, hardware=CPU_ONLY).ok
    busy = Hardware("Windows", "cpu", 8, 16, 32.0, (GpuInfo(0, "GTX 960", 8.0, "500"),))
    got = preflight.check(make_job(tmp_path), tmp_path, hardware=busy)
    assert got.ok and got.warnings == []  # this computer's card doesn't matter
    assert ready.jobs == {} and ready.endpoints == {}  # asking costs nothing


def problems(tmp_path, job=None) -> str:
    got = preflight.check(job or make_job(tmp_path), tmp_path, hardware=CPU_ONLY)
    return " ".join(got.problems)


@pytest.mark.parametrize(
    "balance, faults, says",
    [
        (0.02, [], "out of credit"),
        (20.0, [["GET", "/v2/serverless", 401, 1]], "didn't accept the key"),
        (20.0, [["GET", "/v2/serverless", "drop", 1]], "internet connection"),
    ],
)
def test_preflight_stops_what_runpod_would_refuse(ready, tmp_path, balance, faults, says):
    ready.balance, ready.faults = balance, faults
    assert says in problems(tmp_path)
    assert ready.jobs == {} and ready.endpoints == {}


def test_preflight_stops_voices_a_rented_gpu_cant_use(ready, tmp_path):
    job = make_job(tmp_path)
    job.variants[0].engine = "omnivoice"
    assert "can only use the Qwen3-TTS" in problems(tmp_path, job)


def test_preflight_stops_at_the_monthly_limit_without_asking_runpod(ready, tmp_path):
    spend.save_choices({**runpod.DEFAULTS, "monthly_limit": 5})
    spend.add("a", "x", 1, 5.0)
    assert "monthly limit for rented GPUs ($5)" in problems(tmp_path)
    assert ready.calls == []


def _spent_up(fake, tmp_path):
    """A job whose recording is made, and a month whose limit is reached."""
    out = tmp_path / "out"
    run_job(make_job(tmp_path), out, log=lambda s: None)
    spend.save_choices({**runpod.DEFAULTS, "monthly_limit": 5})
    spend.add("a", "x", 1, 5.0)
    return out


def test_preflight_only_warns_when_the_recordings_are_already_made(ready, tmp_path):
    out = _spent_up(ready, tmp_path)
    got = preflight.check(make_job(tmp_path), out, hardware=CPU_ONLY)
    (warning,) = got.warnings
    assert got.ok and "already made" in warning and "monthly limit" in warning
    # one more recording, or making them again, needs the GPU: that still stops the run
    assert not preflight.check(make_job(tmp_path, 2), out, hardware=CPU_ONLY).ok
    assert not preflight.check(make_job(tmp_path), out, hardware=CPU_ONLY, rerecord=True).ok
    # voices it can't use fail the run at its start, whatever is made already
    job = make_job(tmp_path)
    job.variants[0].engine = "omnivoice"
    assert not preflight.check(job, out, hardware=CPU_ONLY).ok


@pytest.mark.parametrize("why", ["limit", "credit", "key"])
def test_a_run_the_check_only_warned_about_rents_nothing(ready, tmp_path, monkeypatch, why):
    out = tmp_path / "out"
    run_job(make_job(tmp_path), out, log=lambda s: None)
    ready.endpoints.clear()
    jobs = len(ready.jobs)
    if why == "limit":
        spend.add("a", "x", 1, 10.0)
    elif why == "credit":
        ready.balance = 0.02
    else:
        monkeypatch.delenv("RUNPOD_API_KEY")
        monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    run_job(make_job(tmp_path), out, log=lambda s: None)  # nothing to record: it's fine
    with pytest.raises(RunPodError) as e:
        run_job(make_job(tmp_path), out, log=lambda s: None, rerecord=True)
    assert e.value.kind == why
    assert ready.endpoints == {} and len(ready.jobs) == jobs  # not even set up


def test_preflight_names_a_damaged_record_of_spending(ready, tmp_path):
    spend.add("a", "x", 1, 1.0)
    spend.ledger_path().write_text("[")
    assert "spend.json" in problems(tmp_path)


def test_preflight_asks_for_a_key_first(ready, tmp_path, monkeypatch):
    monkeypatch.delenv("RUNPOD_API_KEY")
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    assert "No RunPod key yet" in problems(tmp_path)
    assert ready.calls == []


def test_preflight_says_renting_isnt_available_yet_and_asks_nothing(ready, tmp_path, monkeypatch):
    monkeypatch.setattr(runpod, "IMAGE", "")
    assert problems(tmp_path) == runpod.NOT_AVAILABLE and ready.calls == []


def test_writing_scripts_only_never_asks_runpod(ready, tmp_path):
    preflight.check(make_job(tmp_path), tmp_path, scripts_only=True, hardware=CPU_ONLY)
    run_job(make_job(tmp_path), tmp_path / "o", scripts_only=True, log=lambda s: None)
    assert ready.calls == []
    assert not runpod.will_rent(True, "runpod") and runpod.will_rent(False, "runpod")


# --- Stop
def _service(mode, tmp_path):
    from test_service import service

    return service(mode, tmp_path)


def left_behind(fake) -> None:
    """A job the run's process (gone by then) had out."""
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    body = {"input": {}, "policy": {"executionTimeout": 60_000, "ttl": 900_000}}
    jid = runpod.run(ep, body)["id"]
    spend.remember({"endpoint": ep, "id": jid, "run": "r", "job": "t", "sent": fake.now(),
                    "started": fake.now(), "run_s": 60, "life_s": 900, "price": 0.75,
                    "owner": [4, 1.0]})  # fmt: skip


@pytest.mark.parametrize("mode, how", [("hang", "stopped"), ("crash", "failed"),
                                       ("fail", "failed")])  # fmt: skip
def test_a_run_that_ends_early_has_its_rented_work_cancelled(fake, tmp_path, mode, how):
    svc = _service(mode, tmp_path)
    left_behind(fake)
    svc.start("name: t\nidea: a fire\nvariants: [{category: qa}]\n", tmp_path / "out")
    try:
        if mode == "hang":
            svc.stop()
        assert svc.wait(30).value == how
    finally:
        svc.shutdown()
    assert fake.alive() == [] and spend.open_jobs() == [] and svc.info.warnings == ()


@pytest.mark.parametrize("online", [True, False])
def test_a_run_thats_done_has_its_rented_work_cancelled_too(fake, tmp_path, online):
    """A pace check that lost the connection is only a warning, but its job may still run."""
    svc = _service("done", tmp_path)
    left_behind(fake)
    if not online:
        fake.faults = [["POST", "/cancel/", "drop", 99]]
    before = len(svc.info.warnings)
    svc.start("name: t\nidea: a fire\nvariants: [{category: qa}]\n", tmp_path / "out")
    try:
        assert svc.wait(30).value == "done"
    finally:
        svc.shutdown()
    assert len(fake.alive()) == len(spend.open_jobs()) == (0 if online else 1)
    said = [w for w in svc.info.warnings[before:] if "stops it by itself" in w]
    assert len(said) == (0 if online else 1)


def test_stop_without_internet_says_what_happens_to_the_rented_gpu(fake, tmp_path):
    svc = _service("hang", tmp_path)
    left_behind(fake)
    fake.faults = [["POST", "/cancel/", "drop", 99]]
    svc.start("name: t\nidea: a fire\nvariants: [{category: qa}]\n", tmp_path / "out")
    try:
        svc.stop()
        assert svc.wait(30).value == "stopped"
    finally:
        svc.shutdown()
    (warning,) = svc.info.warnings
    assert "stops it by itself" in warning and len(spend.open_jobs()) == 1


def test_an_ordinary_run_never_asks_runpod(fake, tmp_path):
    svc = _service("crash", tmp_path)
    svc.start("name: t\nidea: a fire\nvariants: [{category: qa}]\n", tmp_path / "out")
    assert svc.wait(30).value == "failed"
    assert fake.calls == []


# --- steno batch
@pytest.fixture
def batch(fake, tmp_path, monkeypatch):
    import steno_dictation.jobs as jobs
    import steno_dictation.service.jobservice as js

    class Locks:
        def __init__(self, out):
            pass

        def acquire(self, what):
            pass

        def release(self):
            pass

    runs = []
    monkeypatch.setattr(jobs, "run_job", lambda job, *a, **kw: runs.append(job))
    monkeypatch.setattr(js, "RunLocks", Locks)
    job = make_job(tmp_path)
    path = tmp_path / "job.yaml"

    def run(*args, compute="runpod"):
        job.compute = compute
        from steno_dictation.jobs import job_to_yaml

        path.write_text(job_to_yaml(job), encoding="utf-8")
        return cli.main(["batch", str(path), "--out", str(tmp_path / "o"), *args])

    run.runs = runs
    return run


def test_batch_without_a_terminal_rents_only_with_yes(batch, fake, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked"))
    assert batch() == 1  # a job file alone is never enough
    out = capsys.readouterr().out
    assert "--yes" in out and "very roughly" in out and "sent to RunPod" in out
    assert batch.runs == []
    assert batch("--yes") == 0 and batch.runs[0].compute == "runpod"


@pytest.mark.parametrize("answer, code", [("n", 1), ("", 1), ("y", 0), (" YES ", 0)])
def test_batch_at_a_terminal_asks_first(batch, fake, monkeypatch, answer, code):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    assert batch() == code and len(batch.runs) == 1 - code


def test_batch_compute_overrides_the_file_both_ways(batch, fake, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked"))
    assert batch("--compute", "local") == 0 and batch.runs[0].compute == "local"
    assert fake.calls == []
    assert batch("--compute", "runpod", "--yes", compute="local") == 0
    assert batch.runs[1].compute == "runpod"
    assert batch("--scripts-only") == 0  # nothing rented, nothing asked


def test_batch_only_warns_when_the_recordings_are_already_made(batch, fake, tmp_path, capsys):
    run_job(make_job(tmp_path), tmp_path / "o", log=lambda s: None)
    spend.ledger_path().write_text("[")  # the limit can't be kept: no new recordings
    batch.runs.clear()
    assert batch() == 0 and len(batch.runs) == 1
    assert "rents a GPU" not in capsys.readouterr().out  # as they are: nothing is asked
    batch.runs.clear()
    assert batch("--yes", "--set", "seed=7") == 0 and len(batch.runs) == 1
    out = capsys.readouterr().out
    assert "warning: Your recordings are already made" in out and "Spent this month: unknown" in out
    assert batch("--yes", "--rerecord") == 1 and len(batch.runs) == 1


def test_batch_says_why_it_cant_rent(batch, monkeypatch, capsys):
    monkeypatch.setattr(runpod, "IMAGE", "")
    assert batch("--yes") == 1 and batch.runs == []
    assert "isn't available in this version" in capsys.readouterr().out


def _hang_checks(fake, after: int = 0, how: str = "timeout"):
    """Every pace check past the first ``after`` hangs, or fails (``how``)."""
    real, seen = fake._run, []

    def run(url, ep, jid, body):
        if body["input"]["op"] == "asr":
            seen.append(body)
            if len(seen) > after:
                fake.script = [how]
        return real(url, ep, jid, body)

    fake._run = run
    return seen, real


def test_a_hanging_check_is_paid_for_once_not_for_every_recording(fake, tmp_path):
    """2026-12-31: each of 6 recordings sent its own two checks, 30 minutes each."""
    seen, _ = _hang_checks(fake)
    events = []
    out = run_job(make_job(tmp_path, 3), tmp_path / "out", log=lambda s: None,
                  events=lambda kind, **d: events.append((kind, d)))  # fmt: skip
    assert len(seen) == 2  # one recording's check, and the rental's own retry
    warned = " ".join(d["text"] for k, d in events if k == "warning")
    assert "The speech check of 2 more recording(s) was skipped" in warned
    assert all(layout.Take(layout.recording_dir(out, f"take{i}")).wav.is_file() for i in range(3))


def test_a_check_that_failed_partway_goes_on_where_it_stopped(fake, tmp_path, monkeypatch):
    from steno_dictation.asr import remote

    monkeypatch.setattr(remote, "PIECE_S", 15.0)
    monkeypatch.setattr(remote, "CUT_SEARCH_S", 3.0)
    seen, real = _hang_checks(fake, after=2, how="engine")
    run_job(make_job(tmp_path), tmp_path / "out", log=lambda s: None)
    assert len(seen) == 4  # two pieces answered, the third failed twice
    fake._run, fake.script = real, []
    before = len(fake.bodies)
    out = run_job(make_job(tmp_path), tmp_path / "out", log=lambda s: None)
    again = [b["input"] for b in fake.bodies[before:]]
    pieces = len(again) + 2
    assert again and {b["op"] for b in again} == {"asr"} and pieces > 2
    assert again[0] == seen[2]["input"]  # the piece that failed: the same sound, cut the same way
    assert not layout.rented_dir(out).exists()
    assert all(b["input"] not in again for b in seen[:2])  # not sent, or paid for, again


def test_a_finished_job_never_asks_to_rent(ready, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("steno_dictation.service.jobservice.RUN_LOCK", tmp_path / "lock")
    make_job(tmp_path)
    job = tmp_path / "j.yaml"
    job.write_text(
        "name: r\ncompute: runpod\nmp3: false\nvariants:\n- {name: t, wpm: 160, "
        f"script: '{(tmp_path / 'mine.txt').as_posix()}'}}\n",
        encoding="utf-8",
    )
    argv = ["batch", str(job), "--out", str(tmp_path / "o")]
    assert cli.main([*argv, "--yes"]) == 0
    jobs = len(ready.jobs)
    capsys.readouterr()
    assert cli.main(argv) == 0  # nobody is there to say yes, and nothing needs it
    assert "rents a GPU" not in capsys.readouterr().out and len(ready.jobs) == jobs
    assert cli.main([*argv, "--rerecord"]) == 1  # this one would
    assert "Add --yes" in capsys.readouterr().out and len(ready.jobs) == jobs


def test_a_stopped_command_says_when_the_rented_work_couldnt_be_stopped(
    ready, tmp_path, monkeypatch, capsys
):
    from steno_dictation.service import rental

    monkeypatch.setattr("steno_dictation.service.jobservice.RUN_LOCK", tmp_path / "lock")
    make_job(tmp_path)
    job = tmp_path / "j.yaml"
    job.write_text(
        "name: r\ncompute: runpod\nmp3: false\nvariants:\n- {name: t, wpm: 160, "
        f"script: '{(tmp_path / 'mine.txt').as_posix()}'}}\n",
        encoding="utf-8",
    )
    ready.script = ["forever"]

    def pulled(seconds):
        ready.sleep(seconds)
        if ready.t > 100 and not ready.faults:
            ready.faults = [["GET", "", "drop", 99999], ["POST", "", "drop", 99999]]
            raise KeyboardInterrupt

    monkeypatch.setattr(rental, "_sleep", pulled)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["batch", str(job), "--yes", "--out", str(tmp_path / "o")])
    assert "couldn't reach RunPod to stop" in capsys.readouterr().err


# --- mutation sweep, 2026-12-31 ---------------------------------------------------------------
def test_checks_skipped_after_the_second_recordings_are_counted(fake, tmp_path):
    _hang_checks(fake, after=1)
    events = []
    run_job(make_job(tmp_path, 4), tmp_path / "out", log=lambda s: None,
            events=lambda kind, **d: events.append((kind, d)))  # fmt: skip
    warned = " ".join(d["text"] for k, d in events if k == "warning")
    assert "The speech check of 2 more recording(s) was skipped" in warned
    _hang_checks(fake, after=0)  # the last one's check: none are left to skip
    events.clear()
    (tmp_path / "one").mkdir()
    run_job(make_job(tmp_path / "one"), tmp_path / "one" / "out", log=lambda s: None,
            events=lambda kind, **d: events.append((kind, d)))  # fmt: skip
    assert not any("more recording" in d["text"] for k, d in events if k == "warning")


@pytest.mark.parametrize("where", ["named", "usual"])
def test_what_a_rented_run_paid_for_waits_in_its_own_job_folder(fake, tmp_path, monkeypatch,
                                                                where):  # fmt: skip
    """The next run finds it there and doesn't pay again."""
    from steno_dictation import jobs

    monkeypatch.setattr(jobs, "OUTPUT_DIR", tmp_path / "outputs")
    usual = tmp_path / "outputs" / "jobs" / "r"
    out = tmp_path / "out" if where == "named" else usual
    fake.script = ["ok", "ok", "engine", "engine"]
    with pytest.raises(RunPodError):
        run_job(make_job(tmp_path), out if where == "named" else None, log=lambda s: None)
    assert any(layout.rented_dir(out).iterdir())
    assert where == "usual" or not usual.exists()
    run_job(make_job(tmp_path), out if where == "named" else None, log=lambda s: None)
    assert layout.Take(layout.recording_dir(out, "take0")).wav.is_file()
    assert not layout.rented_dir(out).exists()
