"""Renting GPUs, what the mutation sweep of 2026-12-31 found unchecked: exact costs, what ends a
wait, what is said and when, and the records. Against the fake RunPod (tests/fake_runpod.py)."""

import base64
import importlib.util
import io
import json
import logging
import os
import time
import urllib.error
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from fake_runpod import FakeRunPod, good_worker
from steno_dictation import layout
from steno_dictation.service import compute, rental, runpod, spend
from steno_dictation.service.runpod import RunPodError
from test_rental import JOB, job_n, rent
from test_rental import _killed as killed

IDLE = runpod.DEFAULTS["idle_s"]


@pytest.fixture
def fake(monkeypatch):
    return FakeRunPod().install(monkeypatch)


def answers(fake, change) -> None:
    """RunPod's status answers, each passed through ``change(answer)`` first."""
    real = fake._status
    fake._status = lambda *a: (lambda out: change(out) or out)(real(*a))


def without(*names):
    return lambda out: [out.pop(n, None) for n in names] and None


def fresh(module):
    """A copy of the module as the app has it (conftest.py replaced parts of this one)."""
    spec = importlib.util.find_spec(module.__name__)
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    return copy


# --- what a piece of work costs
def test_each_piece_of_work_is_counted_to_the_second(fake, tmp_path):
    r = rent(tmp_path)
    r.call(JOB)
    assert r.seconds == pytest.approx(20 + 50 + 15 + 30, abs=0.01)
    done = fake.jobs[next(iter(fake.jobs))]["sent"] + 60 + 20
    r.call(job_n(1))  # the same GPU: the time it waited for this job, and the work
    started = list(fake.jobs.values())[1]["sent"] + 1
    assert r.seconds - 115 == pytest.approx(started - done + 20, abs=0.01)


def test_work_that_ended_between_two_looks_is_counted(fake, tmp_path):
    fake.WORK_S = 0.5
    events = []
    r = rental.Rental("job", tmp_path, runpod.DEFAULTS, log=lambda s: None,
                      events=lambda kind, **d: events.append(d))  # fmt: skip
    r.call(JOB)
    assert r.seconds == pytest.approx(0.5 + 50 + 15 + 30, abs=0.01)
    assert events[-1]["dollars"] == pytest.approx(r.dollars, abs=1e-4)


def test_work_whose_length_runpod_doesnt_give_is_counted_by_this_computers_clock(fake, tmp_path):
    answers(fake, without("executionTime"))
    r = rent(tmp_path)
    r.call(JOB)
    assert 15 <= r.seconds - (50 + 15 + 30) <= 27  # 20 s, give or take a look


def test_a_crash_without_a_report_counts_the_start_it_cant_describe(fake, tmp_path):
    fake.script = ["crash"]
    answers(fake, without("delayTime"))
    r = rent(tmp_path)
    r.retries = 0
    with pytest.raises(RunPodError):
        r.call(JOB)
    assert r.seconds == pytest.approx(20 + 60 + 30, abs=6)  # work, the whole wait, idle


def test_gpus_that_crash_are_told_apart_by_runpods_name_for_them(fake, tmp_path):
    fake.script = ["crash"] * 3
    names = iter(["a", "a", "b"])
    last = {}

    def name(out):
        if out["status"] == "FAILED":
            out["workerId"] = last.setdefault(out["id"], next(names))

    answers(fake, name)
    r = rent(tmp_path)
    r.retries = 0
    counted = []
    for n in range(3):
        before = r.seconds
        with pytest.raises(RunPodError):
            r.call(job_n(n))
        counted.append(r.seconds - before)
    # a start, the wait for it, and idle time; the same GPU again; another GPU
    first, same, other = counted
    assert first == pytest.approx(20 + 60 + 30) and same == pytest.approx(20)
    assert other == pytest.approx(20 + 60 + 30)


def test_a_second_gpu_is_another_start_and_idle_time(fake, tmp_path):
    r = rent(tmp_path)
    r.call(JOB)
    fake.worker_id, fake.booted = "w2", fake.t - 100  # up longer than w1's clock shows
    r.call(job_n(1))
    assert r.seconds - 115 == pytest.approx(20 + 31 + 15 + 30, abs=0.1)


def test_a_gpu_that_started_over_at_once_is_another_start(fake, tmp_path):
    """After out of memory the worker asks for a clean start: the same name, its clock at 0."""
    r = rent(tmp_path)
    r.call(JOB)
    fake.booted = fake.t - 5 + 1
    r.call(job_n(1))
    assert r.seconds - 115 == pytest.approx(20 + 5 + 15 + 30, abs=0.1)


@pytest.mark.parametrize("work_s", [100.0, 300.0])
def test_long_work_is_counted_whole(fake, tmp_path, work_s):
    fake.WORK_S = work_s
    fake.script = ["timeout"] if work_s == 300 else []  # its time limit: 5 minutes
    r = rent(tmp_path, job_minutes=5)
    r.retries = 0
    try:
        r.call(JOB)
        assert r.seconds == pytest.approx(100 + 50 + 15 + 30)
    except RunPodError as e:
        assert e.kind == "timeout" and r.seconds == pytest.approx(300 + 60 + 30)


def _taken(fake) -> None:
    """A GPU that's on takes whatever is queued before the queue can be cleared."""
    real = fake._purge_queue

    def too_late(*a):
        for j in fake.alive():
            j["state"] = "IN_PROGRESS"
        return real(*a)

    fake._purge_queue, fake.summary = too_late, {"idle": 1}


def test_a_copy_taken_by_a_gpu_is_priced_like_the_work_before_it(fake, tmp_path):
    r = rent(tmp_path)
    r.call(JOB)
    seconds, dollars = r.seconds, r.dollars
    _taken(fake)
    fake.faults = [["POST", "/run", "deaf", 1]]
    r.call(job_n(1))
    copy = 20 / 3600 * 0.75  # as long as the longest piece so far, at the dearest price allowed
    own = (r.seconds - seconds - 20) / 3600 * 0.58
    assert r.dollars - dollars == pytest.approx(copy + own, abs=1e-6)


def test_a_copy_taken_before_any_work_was_measured_counts_a_guess(fake, tmp_path):
    _taken(fake)
    fake.faults = [["POST", "/run", "deaf", 1]]
    r = rent(tmp_path)
    r.call(JOB)
    assert r.seconds == pytest.approx(115 + rental.START_GUESS_S, abs=0.1)


@pytest.mark.parametrize("purges_lost", [0, 2])
def test_copies_cleared_from_the_queue_cost_nothing(fake, tmp_path, purges_lost):
    fake.summary = {"running": 1}
    fake.faults = [["POST", "/run", "deaf", purges_lost + 1],
                   ["POST", "/purge-queue", "drop", purges_lost]]  # fmt: skip
    r = rent(tmp_path)
    r.call(JOB)
    r.close()
    assert r.seconds == pytest.approx(115, abs=0.1)
    assert spend.month_spent() == pytest.approx(r.dollars, abs=1e-4) and fake.alive() == []


def test_the_cost_is_told_in_minutes_and_dollars(fake, tmp_path):
    r = rent(tmp_path)
    assert r.cost_text() == ""
    r.seconds, r.dollars = 300.0, 0.5
    assert r.cost_text().startswith("Rented GPU: about 5 minutes, about $0.50 (the app's")
    r.seconds, r.dollars = 10.0, 0.001  # never "0 minutes, $0.00"
    assert r.cost_text().startswith("Rented GPU: about 1 minutes, about $0.01 ")
    r.close()
    assert r.said[-1].startswith("rented GPU: about 1 minutes")


# --- the monthly limit
def _left_for_the_next(tmp_path, fake, pause_s: float) -> tuple[float, float]:
    """(what the month's money still pays for, the time limit sent) of a run's second job."""
    spend.add("earlier", "x", 3600, 4.80)
    r = rent(tmp_path, monthly_limit=5)
    r.call(JOB)
    fake.t += pause_s
    pays = (5 - spend.month_spent()) / 0.75 * 3600
    r.call(job_n(1))
    return pays, fake.bodies[1]["policy"]["executionTimeout"] / 1000


def test_a_gpu_thats_still_on_needs_no_money_for_another_start(fake, tmp_path):
    pays, limit = _left_for_the_next(tmp_path, fake, 0)
    assert pays - IDLE - 1 <= limit <= pays - IDLE


def test_a_gpu_that_turned_off_needs_money_for_another_start(fake, tmp_path):
    pays, limit = _left_for_the_next(tmp_path, fake, 300)
    assert limit == int(pays - IDLE - rental.START_GUESS_S)


def _made(tmp_path, wav: bool = True):
    """A job with one recording on disk (or what's left of it)."""
    job = SimpleNamespace(engine="qwen3tts",
                          variants=[SimpleNamespace(engine="", label=lambda: "one")])  # fmt: skip
    take = layout.Take(layout.recording_dir(tmp_path, "one"))
    take.render.parent.mkdir(parents=True)
    take.render.write_text('{"text": "x"}', encoding="utf-8")
    if wav:
        take.wav.write_bytes(b"RIFF")
    return job


@pytest.mark.parametrize("spent, stops", [(4.5, False), (4.995, True)])
def test_the_check_before_a_run_stops_only_at_the_limit(fake, tmp_path, spent, stops):
    spend.save_choices({**runpod.DEFAULTS, "monthly_limit": 5})
    spend.add("earlier", "x", 60, spent)
    job = _made(tmp_path, wav=False)
    problems, warnings = rental.check(job, tmp_path)
    assert bool(problems) is stops and warnings == []


def test_the_check_before_a_run_stops_what_the_run_would_refuse(fake, tmp_path):
    """Four cents are left, and a GPU's start and idle time alone cost more."""
    spend.save_choices({**runpod.DEFAULTS, "monthly_limit": 5})
    spend.add("earlier", "x", 60, 4.96)
    with pytest.raises(RunPodError) as e:
        rental.Rental("job", tmp_path).call(JOB)
    assert rental.check(_made(tmp_path, wav=False), tmp_path) == ([str(e.value)], [])


def test_a_recording_whose_sound_is_gone_still_needs_a_gpu(fake, tmp_path):
    fake.balance = 0.01
    job = _made(tmp_path)
    problems, (warning,) = rental.check(job, tmp_path)
    assert problems == [] and "out of credit" in warning
    layout.Take(layout.recording_dir(tmp_path, "one")).wav.unlink()
    problems, warnings = rental.check(job, tmp_path)
    assert "out of credit" in problems[0] and warnings == []


def test_half_a_dollar_of_credit_is_enough_to_start(fake, tmp_path):
    fake.balance = 0.5
    assert rent(tmp_path).call(JOB)["clips"]


# --- sending
def _sent_at(fake) -> list[float]:
    times = []
    real = fake.urlopen

    def urlopen(req, timeout=None):
        if req.full_url.endswith("/run"):
            times.append(fake.t)
        return real(req, timeout)

    fake.urlopen = urlopen
    return times


def test_sending_again_waits_longer_each_time(fake, tmp_path, monkeypatch):
    times = _sent_at(fake)
    monkeypatch.setattr(runpod, "_urlopen", fake.urlopen)
    fake.faults = [["POST", "/run", "drop", 3]]
    assert rent(tmp_path).call(JOB)["clips"]
    waits = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert [2 <= waits[0] <= 3, 4 <= waits[1] <= 5, 8 <= waits[2] <= 9] == [True] * 3


def test_an_endpoint_that_keeps_disappearing_ends_the_run(fake, tmp_path):
    fake.faults = [["POST", "/run", 404, 50]]
    r = rent(tmp_path)
    with pytest.raises(RunPodError) as e:
        r.call(JOB)
    assert e.value.kind == "missing" and fake.asked("POST", "/run") == 2
    assert spend.open_jobs() == []


def test_making_the_endpoint_again_isnt_a_failed_piece_of_work(fake, tmp_path):
    r = rent(tmp_path)
    r.retries = 0
    r.call(JOB)
    fake.endpoints.clear()
    assert r.call(job_n(1))["clips"]
    assert "its setup is gone" in r.said[-1]


# --- waiting
def test_no_free_gpu_is_given_up_after_twenty_minutes(fake, tmp_path):
    fake.script = ["stuck"] * 9
    with pytest.raises(RunPodError):
        rent(tmp_path).call(JOB)
    assert 1200 <= fake.t <= 1230
    fake.t = 0.0
    with pytest.raises(RunPodError):
        rent(tmp_path, gpu="fastest").call(JOB)
    assert 1200 <= fake.t <= 1230


def test_while_a_gpu_is_prepared_runpod_is_asked_about_it_once_a_minute(fake, tmp_path):
    fake.QUEUE_S = 1500.0
    fake.summary = {"initializing": 1, "unhealthy": 1}  # one broke, its replacement is coming
    assert rent(tmp_path).call(JOB)["clips"]
    assert 10 <= fake.asked("GET", "/workers") <= 15


@pytest.mark.parametrize("slow_s", [0.0, 2.0])
def test_offline_for_five_minutes_ends_the_run_and_four_doesnt(fake, tmp_path, monkeypatch, slow_s):
    monkeypatch.setattr(rental, "_sleep", lambda s: fake.sleep(s + slow_s))  # a try takes time too
    fake.faults = [["GET", "/status/", "drop", int(240 / (5 + slow_s))]]
    r = rent(tmp_path)
    assert r.call(JOB)["clips"] and len(fake.jobs) == 1
    before = fake.t
    fake.faults = [["GET", "/status/", "drop", 200]]
    with pytest.raises(RunPodError) as e:
        r.call(job_n(1))
    assert e.value.kind == "offline" and 300 <= fake.t - before <= 320


def test_the_open_list_says_when_the_work_started(fake, tmp_path, monkeypatch):
    """It decides what a stopped run's job is counted as."""
    fake.script = ["forever"] * 2
    killed(fake, tmp_path, monkeypatch, at=30.0)
    (waiting,) = spend.open_jobs()
    assert waiting["started"] is None
    spend.forget(waiting)
    fake.t, fake.jobs = 0.0, {}
    killed(fake, tmp_path, monkeypatch, at=200.0)
    (working,) = spend.open_jobs()
    assert 60 <= working["started"] - working["sent"] <= 66


@pytest.mark.parametrize("fate, kind", [("cancelled", "lost"), ("crash", "engine")])
def test_the_reason_a_second_try_failed_is_the_true_one(fake, tmp_path, fate, kind):
    fake.script = [fate] * 2
    with pytest.raises(RunPodError) as e:
        rent(tmp_path).call(JOB)
    assert e.value.kind == kind


def test_a_reason_given_only_in_the_output_is_read(fake, tmp_path):
    def move(out):
        if "error" in out:
            out["output"]["error"] = out.pop("error")

    fake.script = ["oom"] * 2
    answers(fake, move)
    with pytest.raises(RunPodError, match="bigger one") as e:
        rent(tmp_path).call(JOB)
    assert e.value.kind == "out-of-memory"


def test_finished_work_without_a_reply_is_asked_for_again(fake, tmp_path):
    left = [1]
    answers(fake, lambda out: out.pop("output", None) and None if left and "output" in out
            and left.pop() else None)  # fmt: skip
    assert rent(tmp_path).call(JOB)["clips"] and len(fake.jobs) == 2


# --- cancelling: nothing keeps running, and the count is right
def test_a_lost_jobs_cancel_that_runpod_was_too_busy_for_is_tried_again(fake, tmp_path):
    fake.script = ["zombie"]
    fake.faults = [["POST", "/cancel/", 500, 9]]
    r = rent(tmp_path, job_minutes=5)
    r.call(JOB)
    assert len(spend.open_jobs()) == len(fake.alive()) == 1
    fake.faults = []
    r.close()
    assert fake.alive() == [] and spend.open_jobs() == []


def test_a_waiting_job_runpod_was_too_busy_to_take_back_isnt_sent_twice(fake, tmp_path):
    fake.script = ["stuck"]
    fake.faults = [["POST", "/cancel/", 500, 2]]
    out = []
    real = fake._run
    fake._run = lambda *a: out.append(len(fake.alive())) or real(*a)
    assert rent(tmp_path).call(JOB)["clips"] and out == [0, 0]


def test_a_busy_runpod_keeps_a_leftover_listed(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    killed(fake, tmp_path, monkeypatch)
    fake.faults = [["POST", "/cancel/", 500, 9]]
    assert rental.cancel_leftovers() == 1
    assert len(spend.open_jobs()) == len(fake.alive()) == 1 and spend.month_spent() == 0


def test_closing_cancels_the_others_when_one_cant_be_cancelled(fake, tmp_path, monkeypatch):
    fake.script = ["zombie", "forever"]
    fake.faults = [["POST", "/cancel/", "drop", 10**6]]
    r = rent(tmp_path, job_minutes=5)

    def pulled(s):
        fake.sleep(s)
        if len(fake.jobs) == 2:
            first, second = fake.jobs
            fake.faults = [["POST", f"/cancel/{first}", "drop", 10**6]]
            raise KeyboardInterrupt

    monkeypatch.setattr(rental, "_sleep", pulled)
    with pytest.raises(KeyboardInterrupt):
        r.call(JOB)
    r.close()
    first, second = fake.jobs
    assert [j["id"] for j in spend.open_jobs()] == [first]
    assert [j["id"] for j in fake.alive()] == [first]


def test_a_leftover_is_cancelled_although_another_run_is_still_going(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    killed(fake, tmp_path, monkeypatch)
    going = {"token": "t", "endpoint": "e", "id": "theirs", "owner": spend._me()}
    spend._write_jobs([going, *spend.open_jobs()])  # the first one looked at
    assert rental.cancel_leftovers() == 0
    assert fake.alive() == [] and spend.open_jobs() == [going]


@pytest.mark.parametrize("work_s, fate", [(100.0, "ok"), (300.0, "timeout")])
def test_a_finished_leftover_costs_its_work_a_start_and_idle_time(
    fake, tmp_path, monkeypatch, work_s, fate
):
    fake.WORK_S, fake.script = work_s, [fate]
    spend.save_choices({**runpod.DEFAULTS, "job_minutes": 5})
    monkeypatch.setitem(runpod.DEFAULTS, "job_minutes", 5)
    killed(fake, tmp_path, monkeypatch, at=65.0)
    fake.t += 1000
    rental.cancel_leftovers()
    seconds = work_s + rental.START_GUESS_S + IDLE
    assert spend.last_run()["seconds"] == pytest.approx(seconds, abs=0.1)
    assert spend.month_spent() == pytest.approx(seconds / 3600 * 0.75, abs=1e-4)


def test_a_finished_leftover_without_its_length_is_counted_by_the_clock(
    fake, tmp_path, monkeypatch
):
    killed(fake, tmp_path, monkeypatch, at=65.0)
    answers(fake, without("executionTime"))
    (job,) = spend.open_jobs()
    fake.t = 100.0
    assert rental.cancel_leftovers() == 0
    waited, worked = fake.now() - job["sent"], fake.now() - job["started"]
    assert spend.last_run()["seconds"] == pytest.approx(worked + waited + IDLE, abs=0.1)


def test_a_leftover_that_never_left_the_queue_counts_one_start(fake, tmp_path, monkeypatch):
    """A GPU may have been starting (and failing to) for it."""
    fake.script = ["stuck"]
    killed(fake, tmp_path, monkeypatch)
    fake.t = 1000.0
    rental.cancel_leftovers()
    assert spend.last_run()["seconds"] == rental.START_GUESS_S and fake.alive() == []


def _nameless(fake, tmp_path) -> None:
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    spend.remember({"endpoint": ep, "id": None, "sent": fake.now(), "life_s": 999, "run_s": 1800,
                    "price": 0.75, "run": "x", "job": "y", "owner": [4, 1.0]})  # fmt: skip


def test_a_leftover_without_a_number_still_in_the_queue_costs_nothing(fake, tmp_path):
    _nameless(fake, tmp_path)
    (ep,) = fake.endpoints
    runpod.run(ep, {"input": JOB, "policy": {"executionTimeout": 60_000, "ttl": 900_000}})
    assert rental.cancel_leftovers() == 0
    assert fake.alive() == [] and spend.last_run() is None


def test_a_leftover_without_a_number_that_may_have_run_counts_a_guess(fake, tmp_path):
    _nameless(fake, tmp_path)
    assert rental.cancel_leftovers() == 0
    assert spend.last_run()["seconds"] == rental.START_GUESS_S


def test_replies_someone_deleted_dont_stop_the_run(fake, tmp_path):
    r = rent(tmp_path)
    r.call(JOB)
    for p in (tmp_path / "rented").iterdir():
        p.unlink()
    r.saved()
    assert not (tmp_path / "rented").exists()


# --- RunPod's answers
@pytest.mark.parametrize(
    "code, kind, says, sent",
    [
        (400, "refused", "newer version", 1),
        (401, "key", "didn't accept the key", 1),
        (413, "refused", "newer version", 1),
        (422, "refused", "newer version", 1),
        (500, "busy", "busy or having trouble", 1),
    ],
)
def test_what_runpod_answers_to_a_job_is_told_as_it_is(fake, code, kind, says, sent):
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    fake.faults = [["POST", "/run", code, 9]]
    with pytest.raises(RunPodError, match=says) as e:
        runpod.run(ep, {"input": {}})
    assert e.value.kind == kind and e.value.status == code
    assert fake.asked("POST", "/run") == sent


def test_runpods_reason_is_logged_but_never_a_jobs_own_words(monkeypatch, fake, caplog):
    caplog.set_level(logging.DEBUG)

    def refuse(req, timeout=None):
        detail = json.dumps({"detail": f"REASON {req.full_url}"}).encode()
        raise urllib.error.HTTPError(req.full_url, 400, "x", {}, io.BytesIO(detail))

    monkeypatch.setattr(runpod, "_urlopen", refuse)
    with pytest.raises(RunPodError):
        runpod.run("ep", {"input": {}})
    assert "HTTP 400" in caplog.text and "REASON" not in caplog.text
    with pytest.raises(RunPodError):
        runpod.keep_none_ready()
    assert "REASON" in caplog.text


@pytest.mark.parametrize("after, waits", [(None, [(2, 3), (4, 5), (8, 9)]), ("-5", [(0, 1)] * 3)])
def test_a_busy_runpod_is_given_longer_each_time_unless_it_says(fake, monkeypatch, after, waits):
    slept = []
    monkeypatch.setattr(runpod, "_sleep", slept.append)
    fake.faults = [["PATCH", "", 500, 3]]
    if after:
        fake.extra_headers = {"Retry-After": after}
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    runpod.park(ep)
    assert len(slept) == 3
    assert all(lo <= s <= hi for s, (lo, hi) in zip(slept, waits, strict=True))


def test_removing_says_when_runpod_is_too_busy(fake):
    fake.endpoints = {"a1": {"id": "a1", "name": "steno-recordings-0.7.0"}}
    fake.faults = [["DELETE", "", 500, 99]]
    with pytest.raises(RunPodError) as e:
        runpod.remove_ours()
    assert e.value.kind == "busy" and "a1" in fake.endpoints


def test_clearing_the_queue_says_how_many_were_waiting(fake, monkeypatch):
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    body = {"input": JOB, "policy": {"executionTimeout": 60_000, "ttl": 900_000}}
    runpod.run(ep, body), runpod.run(ep, body)
    assert runpod.purge_queue(ep) == 2
    monkeypatch.setattr(fake, "_purge_queue", lambda *a: {"status": "completed"})
    assert runpod.purge_queue(ep) == 0  # RunPod doesn't say


# --- the endpoint
@pytest.mark.parametrize("version", ["0.0.1", "99.0.0"])
def test_another_versions_endpoint_is_replaced_never_used(fake, version):
    name = runpod.RECORDINGS + version
    fake.endpoints = {"other": {"id": "other", "name": name, "workers": {"min": 0}}}
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    assert set(fake.endpoints) == {ep} and ep != "other"
    assert fake.endpoints[ep]["name"] == runpod.endpoint_name()
    assert fake.endpoints[ep]["gpu"]["count"] == 1  # two would cost twice as much


def test_of_two_endpoints_for_this_version_one_is_left_and_used(fake):
    for eid in ("first", "second"):
        fake.endpoints[eid] = {"id": eid, "name": runpod.endpoint_name(), "workers": {"min": 0}}
    assert runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"]) == "first"
    assert set(fake.endpoints) == {"first"}


@pytest.mark.parametrize("before, after", [(10, 30), (30, 10)])
def test_a_changed_setting_reaches_runpod_whether_it_grew_or_shrank(fake, before, after):
    ep = runpod.ensure_endpoint({**runpod.DEFAULTS, "job_minutes": before, "idle_s": before}, ["A"])
    runpod.ensure_endpoint({**runpod.DEFAULTS, "job_minutes": after, "idle_s": after}, ["A"])
    assert fake.endpoints[ep]["timeout"] == after * 60_000
    assert fake.endpoints[ep]["workers"]["idleTimeout"] == after


@pytest.mark.parametrize("what", [500, "drop"])
def test_making_the_endpoint_when_runpod_is_in_trouble(fake, monkeypatch, what):
    """It waits longer each time, and doesn't give up quick starts for it."""
    slept = []
    monkeypatch.setattr(runpod, "_sleep", slept.append)
    fake.faults = [["POST", "/v2/serverless", what, 2]]
    ep = runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    assert slept == [2, 4] and fake.endpoints[ep]["flashboot"] == "FLASHBOOT"
    fake.endpoints.clear()
    fake.calls.clear()
    fake.faults = [["POST", "/v2/serverless", what, 99]]
    with pytest.raises(RunPodError) as e:
        runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    assert e.value.kind == ("offline" if what == "drop" else "busy")
    assert fake.asked("POST", "/v2/serverless") == runpod.TRIES and fake.endpoints == {}


@pytest.mark.parametrize(
    "code, kind, says, tries",
    [(409, "conflict", "one of its limits", 2), (402, "credit", "out of credit", 1)],
)
def test_an_endpoint_the_account_cant_have_says_why(fake, code, kind, says, tries):
    fake.faults = [["POST", "/v2/serverless", code, 99]]
    with pytest.raises(RunPodError, match=says) as e:
        runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    assert e.value.kind == kind and fake.asked("POST", "/v2/serverless") == tries


def test_an_endpoint_that_doesnt_say_it_turns_off_isnt_used(fake, monkeypatch):
    real = fake._create

    def vague(url, body):
        ep = real(url, body)
        del ep["workers"]["min"]
        return ep

    monkeypatch.setattr(fake, "_create", vague)
    with pytest.raises(RunPodError, match="turns itself off"):
        runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    assert fake.endpoints == {}


def test_the_apps_start_changes_nothing_that_is_right(fake):
    runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"])
    runpod.keep_none_ready()
    assert fake.asked("PATCH", "") == 0


# --- the user's choices and the estimate
def test_a_choice_never_takes_a_value_meant_for_another():
    mixed = {"idle_s": 0, "job_minutes": 0, "max_gpus": 0, "gpu": 10, "monthly_limit": "faster",
             "aaa": "faster", "zzz": 10}  # fmt: skip
    assert runpod.choices(mixed) == runpod.DEFAULTS
    assert runpod.choices({"idle_s": "faster", "max_gpus": 4}) == runpod.DEFAULTS


@pytest.mark.parametrize("gpu", list(runpod.GPU_CHOICES))
def test_the_estimate_is_start_work_and_idle_time_at_the_gpus_price(gpu):
    c = {**runpod.DEFAULTS, "gpu": gpu}
    nothing, _ = runpod.estimate(0, c)
    assert nothing * 60 == runpod._START_S + IDLE
    minutes, dollars = runpod.estimate(10, c)
    assert minutes - nothing == pytest.approx(10 * runpod._WORK_PER_SECOND[gpu])
    price = runpod.POOL_PRICES[runpod.GPU_CHOICES[gpu]["pools"][0]]  # what the work is counted at
    assert dollars == pytest.approx(minutes / 60 * price)
    assert f"${price:.2f} an hour" in runpod.GPU_CHOICES[gpu]["label"]


# --- the records
def test_the_records_are_in_the_data_folder_of_an_installed_copy(monkeypatch):
    real = fresh(spend)
    monkeypatch.setattr(real._paths, "INSTALLED", False)
    assert real.folder() == real._paths.CACHE_DIR / "runpod"
    monkeypatch.setattr(real._paths, "INSTALLED", True)
    assert real.folder() == real._paths.DATA_DIR / "runpod"


def test_spending_earlier_this_month_counts(monkeypatch):
    clock = [time.mktime((2026, 11, 3, 12, 0, 0, 0, 0, -1))]
    monkeypatch.setattr(spend.time, "time", lambda: clock[0])
    spend.add("a", "x", 60, 3.0)
    clock[0] += 20 * 86400
    spend.add("b", "x", 60, 1.0)
    assert spend.month_spent(clock[0]) == 4.0


def test_the_last_run_is_told_without_the_runs_around_it(monkeypatch):
    clock = [time.mktime((2026, 11, 3, 12, 0, 0, 0, 0, -1))]
    monkeypatch.setattr(spend.time, "time", lambda: clock[0])
    for run in ("a", "c", "b"):
        clock[0] += 60
        spend.add(run, "x", 10, 1.0)
    last = spend.last_run()
    assert (last["run"], last["seconds"], last["dollars"]) == ("b", 10.0, 1.0)


@pytest.mark.parametrize("entry", [{"when": 1.0}, {"dollars": 1.0}, {"when": 1, "dollars": None}])
def test_a_record_with_a_damaged_entry_stops_renting_too(entry):
    spend.add("a", "x", 60, 3.0)
    spend.ledger_path().write_text(json.dumps({"runs": [entry]}), encoding="utf-8")
    with pytest.raises(spend.LedgerUnreadable):
        spend.month_spent()
    with pytest.raises(spend.LedgerUnreadable):
        spend.last_run()


def test_entries_that_name_no_job_are_left_out_of_the_open_list():
    good = {"token": "t", "endpoint": "e"}
    spend._write_jobs(["x", {"token": "t"}, {"endpoint": "e"}, good])
    assert spend.open_jobs() == [good]


def test_only_this_processs_own_jobs_are_its_own(monkeypatch):
    me = spend.remember({"endpoint": "e"})
    pid, started = me["owner"]
    assert pid == os.getpid() and spend.is_mine(me) and spend.owner_running(me)
    reused = {**me, "owner": [pid, started - 100]}  # an older process had this number
    assert not spend.owner_running(reused) and not spend.is_mine(reused)
    monkeypatch.setattr(spend, "owner_running", lambda job: True)
    assert not any(spend.is_mine({"owner": [p, 1.0]}) for p in (pid - 1, pid + 1))


# --- where the work runs (service/compute.py)
def test_setups_choice_is_kept_where_the_app_may_write(monkeypatch, tmp_path):
    monkeypatch.setattr(compute._paths, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(compute._paths, "DATA_DIR", tmp_path / "user" / "data")
    monkeypatch.setattr(compute._paths, "INSTALLED", False)
    assert compute.choices_path().parent == tmp_path / "cache"
    monkeypatch.setattr(compute._paths, "INSTALLED", True)
    compute.save_compute("both")  # the folder isn't there yet
    assert (tmp_path / "user" / "data" / compute.CHOICES_FILE).is_file()
    assert compute.setup_choices() == {"compute": "both"}


def test_a_checkout_without_the_libraries_isnt_a_runpod_only_copy(monkeypatch):
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    assert not compute.runpod_only()


# --- the voices and the pace check
def _lines(*lengths):
    return [("x" * n, "judge", 1.0) for n in lengths]


@pytest.mark.parametrize(
    "lengths, jobs",
    [((600, 600), [2]), ((600, 601), [1, 1]), ((700, 600, 600), [1, 2]),
     ((700, 600, 601), [1, 1, 1])],
)  # fmt: skip
def test_lines_share_a_job_until_its_reply_would_be_too_big(lengths, jobs):
    from steno_dictation.tts.remote import chunks

    assert [len(c) for c in chunks(_lines(*lengths), max_chars=1200)] == jobs


def test_a_reply_with_a_clip_too_many_is_asked_for_again(fake, tmp_path):
    from steno_dictation.tts import get_provider

    extra = [1]

    def worker(payload):
        out = good_worker(payload)
        return {**out, "clips": out["clips"] * 2} if extra and extra.pop() else out

    fake.worker = worker
    tts = get_provider("qwen3tts", rental=rent(tmp_path))
    (clip,) = tts.synthesize_many([("Good morning, all.", "judge", 1.234)])
    assert len(fake.jobs) == 2
    assert fake.bodies[0]["input"]["items"][0]["speed"] == 1.234  # the pace depends on it
    assert clip.speech.total_s == pytest.approx(len(clip.audio) / clip.sample_rate)


def test_a_long_recording_is_cut_in_the_middle_of_a_pause():
    from steno_dictation.asr.remote import pieces

    sr = 16000
    x = np.full(200 * sr, 0.2, dtype=np.float32)
    x[170 * sr : 170 * sr + sr // 5] = 0  # 0.2 s between two words
    (_, cut), _ = pieces(x)
    assert 170.05 <= cut / sr <= 170.15
    assert pieces(x[: 180 * sr]) == [(0, 180 * sr)]  # short enough for one piece


def test_words_in_later_pieces_start_and_end_where_they_were_said(fake, tmp_path):
    from steno_dictation.asr.remote import RemoteWhisperASR, pieces

    x = np.zeros(200 * 16000, dtype=np.float32)
    (_, cut), _ = pieces(x)
    _, (start, end, _) = RemoteWhisperASR(rent(tmp_path)).transcribe_words(x, 16000)
    assert (start, end) == pytest.approx((cut / 16000 + 1.0, cut / 16000 + 1.5))


@pytest.mark.parametrize("rate", [8000, 48000])
def test_sound_at_any_rate_and_loudness_arrives_whole(fake, tmp_path, rate):
    from steno_dictation.asr.remote import RemoteWhisperASR

    def tone(sr):
        return (1.5 * np.sin(2 * np.pi * 100 * np.arange(2 * sr) / sr)).astype(np.float32)

    RemoteWhisperASR(rent(tmp_path)).transcribe(tone(rate), rate)
    sent, sr = sf.read(io.BytesIO(base64.b64decode(fake.bodies[0]["input"]["flac"])))
    assert sr == 16000 and len(sent) == 2 * 16000
    inside = slice(1600, -1600)  # the resampler's edges
    assert np.abs(sent - np.clip(tone(16000), -1, 1))[inside].max() < 0.02


# --- bugs the sweep led to (2026-12-31)
def test_work_that_failed_between_two_looks_without_its_length_is_counted(fake, tmp_path):
    """RunPod said only that it failed: the GPU was billed all the same."""
    fake.WORK_S, fake.script = 0.5, ["crash"]
    answers(fake, without("executionTime"))
    r = rent(tmp_path)
    r.retries = 0
    with pytest.raises(RunPodError):
        r.call(JOB)
    assert r.seconds == pytest.approx(60 + IDLE, abs=6) and spend.month_spent() > 0


def test_work_done_and_forgotten_while_the_computer_slept_is_counted(fake, tmp_path, monkeypatch):
    """RunPod keeps a reply for half an hour; after a night it doesn't know the job anymore."""
    slept = []

    def sleep(s):
        fake.sleep(s)
        if not slept:
            slept.append(True)
            fake.t += 8 * 3600
            fake.jobs.clear()

    monkeypatch.setattr(rental, "_sleep", sleep)
    r = rent(tmp_path)
    assert r.call(JOB)["clips"]
    guess = rental.START_GUESS_S + rental.START_GUESS_S + IDLE  # work, a start, idle time
    assert r.seconds == pytest.approx(guess + 115, abs=1)


def test_a_leftover_runpod_forgot_may_have_run_unseen(fake, tmp_path, monkeypatch):
    killed(fake, tmp_path, monkeypatch, at=30.0)  # still waiting when the computer went off
    fake.jobs.clear()
    fake.t += 24 * 3600
    assert rental.cancel_leftovers() == 0 and spend.open_jobs() == []
    assert spend.last_run()["seconds"] == 2 * rental.START_GUESS_S + IDLE


def test_a_running_leftover_without_its_start_counts_a_guess(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    killed(fake, tmp_path, monkeypatch, at=30.0)  # it started after the run was gone
    answers(fake, without("delayTime"))
    fake.t = 600.0
    assert rental.cancel_leftovers() == 0 and fake.alive() == []
    assert spend.last_run()["seconds"] == 2 * rental.START_GUESS_S + IDLE


def test_the_cost_told_at_the_end_includes_the_work_that_was_cancelled(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    r = killed(fake, tmp_path, monkeypatch, at=600.0)
    r.close()
    assert r.seconds == spend.last_run()["seconds"] > 500
    assert r.dollars == pytest.approx(spend.month_spent(), abs=1e-4)
    assert r.said[-1].startswith("rented GPU: about 1")  # 12 minutes


def test_a_paid_reply_is_used_although_its_copy_cant_be_kept(fake, tmp_path, monkeypatch):
    def full(path, text):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(rental, "atomic_write_text", full)
    r = rent(tmp_path)
    assert r.call(JOB)["clips"]
    r.saved()


@pytest.mark.parametrize("gpu, says", [("cheapest", "faster ones"), ("fastest", "slower ones")])
def test_allowing_other_gpus_says_which_kind(fake, tmp_path, gpu, says):
    fake.script = ["stuck"] * 9
    r = rent(tmp_path, gpu=gpu)
    with pytest.raises(RunPodError):
        r.call(JOB)
    (said,) = [s for s in r.said if "none of the chosen kind" in s]
    assert says in said


def test_a_stop_gets_through_although_the_connection_drops_once(fake, tmp_path, monkeypatch):
    """Cancelling twice does no harm; a job that isn't cancelled is billed to its time limit."""
    fake.script = ["forever"]
    killed(fake, tmp_path, monkeypatch)
    fake.faults = [["POST", "/cancel/", "deaf", 1]]
    assert rental.cancel_leftovers() == 0
    assert fake.alive() == [] and spend.open_jobs() == []


def test_one_endpoint_that_cant_be_corrected_doesnt_keep_the_others_on(fake):
    for eid in ("a", "b"):
        name = runpod.NAME_PREFIX + eid
        fake.endpoints[eid] = {"id": eid, "name": name, "workers": {"min": 1}}
    fake.faults = [["PATCH", "/serverless/a", 403, 9]]
    with pytest.raises(RunPodError) as e:
        runpod.keep_none_ready()
    assert e.value.kind == "permission" and fake.endpoints["b"]["workers"]["min"] == 0


def test_records_another_program_has_open_for_a_moment_arent_started_over(monkeypatch):
    """Antivirus, say: a job dropped from the open list would never be cancelled."""
    from pathlib import Path

    first = spend.remember({"endpoint": "e", "id": "first"})
    spend.add("a", "x", 60, 3.0)
    real, held = Path.read_text, []

    def read_text(self, *args, **kwargs):
        if self.suffix == ".json" and held.count(self.name) < 2:
            held.append(self.name)
            raise PermissionError(13, "in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(spend.time, "sleep", lambda s: None)
    second = spend.remember({"endpoint": "e", "id": "second"})
    spend.add("a", "x", 60, 1.0)
    assert spend.open_jobs() == [first, second] and spend.month_spent() == 4.0


# --- from the sweep before 0.19.0 --------------------------------------------------------------
def test_a_spending_record_that_cant_be_written_costs_no_reply_and_is_caught_up(
    fake, tmp_path, monkeypatch
):
    """The reply just paid for was lost, and its cost never counted."""
    real, held = spend.atomic_write_text, [True]

    def write(path, text):
        if held[0] and path == spend.ledger_path():
            raise PermissionError(13, "in use")
        real(path, text)

    r = rent(tmp_path)
    monkeypatch.setattr(spend, "atomic_write_text", write)
    assert r.call(JOB)["clips"] and r.dollars > 0
    assert len(list((tmp_path / "rented").iterdir())) == 1
    held[0] = False
    r.close()
    assert spend.last_run()["dollars"] == pytest.approx(r.dollars, abs=1e-4)


def test_a_used_reply_held_open_doesnt_stop_the_run(fake, tmp_path, monkeypatch):
    from pathlib import Path

    r = rent(tmp_path)
    r.call(JOB)

    def held(self, missing_ok=False):
        raise PermissionError(13, "in use")

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", held)
        r.saved()


def test_a_job_past_its_time_is_cancelled_soon_and_counted_whole(fake, tmp_path):
    """It waited for the queue's allowance too: an hour and a half, of which half was counted."""
    fake.script = ["zombie"]
    began = fake.now()
    r = rent(tmp_path, job_minutes=5)
    assert r.call(JOB)["clips"]
    first = next(iter(fake.jobs.values()))
    assert first["state"] == "CANCELLED" and fake.now() - began < 5 * 60 + 400
    assert r.seconds >= 5 * 60 + 120
