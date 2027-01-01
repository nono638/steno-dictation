"""Recordings on a rented GPU against a fake RunPod (tests/fake_runpod.py): the success path,
every kind of second try, and every way a run can end without leaving anything running."""

import base64
import io
import json
import logging
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from fake_runpod import FakeRunPod, good_worker
from steno_dictation.service import rental, runpod, spend
from steno_dictation.service.runpod import RunPodError

JOB = {"op": "synth", "items": [{"text": "Good morning.", "voice": "judge", "speed": 1.0}],
       "seed": 0, "batch": 8}  # fmt: skip


@pytest.fixture
def fake(monkeypatch):
    return FakeRunPod().install(monkeypatch)


def rent(tmp_path, **choices) -> rental.Rental:
    log = []
    r = rental.Rental("job", tmp_path / "rented", {**runpod.DEFAULTS, **choices}, log=log.append)
    r.said = log
    return r


def job_n(n: int) -> dict:
    return {**JOB, "seed": n}


# --- the success path
def test_one_job_sets_the_gpu_up_works_and_counts_its_cost(fake, tmp_path):
    r = rent(tmp_path)
    assert fake.calls == []  # nothing is asked before there's work
    out = r.call(JOB)
    assert len(out["clips"]) == 1
    (ep,) = fake.endpoints.values()
    assert ep["name"].startswith("steno-recordings-") and ep["image"] == runpod.image_ref()
    assert ep["workers"] == {"min": 0, "max": 1, "idleTimeout": 30, "initTimeout": 900}
    assert ep["timeout"] == 30 * 60_000 and ep["gpu"]["pools"] == ["AMPERE_16", "AMPERE_24"]
    policy = fake.bodies[0]["policy"]
    assert policy["executionTimeout"] == 30 * 60_000 and policy["ttl"] < 24 * 3600_000
    # 20 s of work, 50 s up before it, 15 s of container start, 30 s idle, on an A4000
    assert r.seconds == pytest.approx(115, abs=1)
    assert r.dollars == pytest.approx(115 / 3600 * 0.58, rel=0.02)
    r.call(job_n(1))  # the same GPU, still on: its gap and its work, no second start or idle time
    assert 20 <= r.seconds - 115 <= 60
    r.close()
    assert spend.month_spent() == pytest.approx(r.dollars, abs=1e-4)
    assert spend.open_jobs() == [] and fake.alive() == []
    assert fake.asked("POST", "/v2/serverless") == 1
    assert "about $0.0" in r.said[-1]


def test_an_endpoint_that_was_just_turned_on_gets_its_job_a_moment_later(fake, tmp_path):
    """After a failed run the endpoint is off (``park``). Turned on again, its job address
    answered 409 for a moment, and the run stopped with "your account is at one of its limits"."""
    fake.faults = [["POST", "/run", 409, 2]]
    r = rent(tmp_path)
    assert r.call(JOB)["clips"]
    r.close()
    assert fake.asked("POST", "/run") == 3 and fake.asked("POST", "/purge-queue") == 0
    assert spend.open_jobs() == []


def test_an_endpoint_that_stays_off_ends_the_run_and_leaves_nothing_behind(fake, tmp_path):
    fake.faults = [["POST", "/run", 409, 99]]
    r = rent(tmp_path)
    with pytest.raises(runpod.RunPodError) as e:
        r.call(JOB)
    r.close()
    assert e.value.kind == "busy" and spend.open_jobs() == []


def test_the_key_goes_only_in_the_header_and_only_to_runpod(fake, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    fake.faults = [["GET", "/status/", 500, 1], ["POST", "/v2/serverless", 409, 1]]
    fake.script = ["engine"]  # a retry, an error answer, and a warning in the log
    r = rent(tmp_path)
    r.call(JOB)
    r.close()
    assert fake.keys == {"Bearer rpa_" + "X" * 46}
    kept = "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert "rpa_" not in json.dumps(fake.bodies) + json.dumps(list(fake.endpoints.values()))
    assert "rpa_" not in kept and kept  # the ledger and the kept reply
    assert "RunPod" in caplog.text and "rpa_" not in caplog.text + " ".join(r.said)


def test_a_redirect_is_never_followed_with_the_key():
    """The opener the app really uses (a fresh copy of the module: conftest replaced it here)
    is the one that refuses redirects."""
    import importlib.util

    spec = importlib.util.find_spec(runpod.__name__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    handlers = fresh._urlopen.__self__.handlers
    assert any(isinstance(h, fresh._NoRedirect) for h in handlers)
    assert fresh._NoRedirect().redirect_request(None, None, 302, "", {}, "https://x") is None


def test_an_endpoint_that_is_right_is_used_as_it_is(fake, tmp_path):
    rent(tmp_path).call(JOB)
    rent(tmp_path).call(job_n(1))
    assert fake.asked("POST", "/v2/serverless") == 1 and fake.asked("PATCH", "") == 0


def test_a_changed_endpoint_is_corrected_and_earlier_versions_removed(fake, tmp_path):
    rent(tmp_path).call(JOB)
    (ep,) = fake.endpoints.values()
    ep["workers"].update(min=1, max=0)  # someone set it in the console; RunPod lowers max itself
    ep["name"] += " -fb"  # RunPod's older API adds this for FlashBoot
    fake.endpoints["old1"] = {"id": "old1", "name": "steno-recordings-0.1.0", "workers": {"min": 0}}
    fake.endpoints["mine"] = {"id": "mine", "name": "my-own-thing", "workers": {"min": 3}}
    rent(tmp_path, idle_s=60).call(job_n(1))
    assert ep["workers"] == {"min": 0, "max": 1, "idleTimeout": 60, "initTimeout": 900}
    assert set(fake.endpoints) == {ep["id"], "mine"}
    assert fake.endpoints["mine"]["workers"] == {"min": 3}


def test_an_endpoint_that_would_keep_a_gpu_ready_is_never_used(fake, tmp_path, monkeypatch):
    real = fake._create

    def stubborn(url, body):
        ep = real(url, body)
        ep["workers"]["min"] = 1
        return ep

    monkeypatch.setattr(fake, "_create", stubborn)
    with pytest.raises(RunPodError, match="turns itself off"):
        rent(tmp_path).call(JOB)
    assert fake.endpoints == {} and fake.jobs == {}


def test_an_account_without_flashboot_still_works(fake, tmp_path):
    fake.no_flashboot = True
    rent(tmp_path).call(JOB)
    (ep,) = fake.endpoints.values()
    assert ep["flashboot"] == "OFF"


def test_creating_it_again_looks_first_when_the_answer_was_lost(fake, tmp_path):
    fake.faults = [["POST", "/v2/serverless", "deaf", 1]]
    rent(tmp_path).call(JOB)
    assert len(fake.endpoints) == 1 and fake.asked("POST", "/v2/serverless") == 1


# --- second tries
@pytest.mark.parametrize(
    "fate", ["oom", "engine", "crash", "garbled", "timeout", "lost", "cancelled"]
)
def test_a_job_that_goes_wrong_once_is_sent_again(fake, tmp_path, fate):
    fake.script = [fate]
    r = rent(tmp_path)
    check = (lambda out: out["clips"][0]["speech"]) if fate == "garbled" else None
    assert r.call(JOB, check=check)["clips"]
    assert len(fake.jobs) == 2 and "sending it again" in " ".join(r.said)
    assert spend.open_jobs() == [] and fake.alive() == []


@pytest.mark.parametrize(
    "fate, kind, says",
    [
        ("oom", "out-of-memory", "bigger one"),
        ("engine", "engine", "second try"),
        ("timeout", "timeout", "far longer"),
        ("lost", "lost", "lost track"),
    ],
)
def test_twice_is_enough(fake, tmp_path, fate, kind, says):
    fake.script = [fate] * 5
    r = rent(tmp_path)
    with pytest.raises(RunPodError, match=says) as e:
        r.call(JOB)
    assert e.value.kind == kind and len(fake.jobs) == 2
    if fate != "lost":
        assert r.seconds > 0  # what went wrong was billed too


def test_automatic_second_tries_can_be_off(fake, tmp_path):
    fake.script = ["engine"]
    r = rent(tmp_path)
    r.retries = 0
    with pytest.raises(RunPodError):
        r.call(JOB)
    assert len(fake.jobs) == 1


def test_a_request_the_worker_will_always_refuse_isnt_sent_again(fake, tmp_path):
    fake.script = ["bad-input"]
    with pytest.raises(RunPodError) as e:
        rent(tmp_path).call(JOB)
    assert e.value.kind == "engine" and len(fake.jobs) == 1
    assert "second try" not in str(e.value)  # there was none


def test_an_error_inside_a_finished_job_is_tried_again(fake, tmp_path):
    """RunPod may call a job COMPLETED when the worker's reply is itself an error."""
    replies = [{"error": "out-of-memory: CUDA out of memory"}, None]

    def worker(payload):
        return replies.pop(0) or good_worker(payload)

    fake.worker = worker
    r = rent(tmp_path)
    assert r.call(JOB)["clips"] and len(fake.jobs) == 2
    assert "(out-of-memory); sending it again" in " ".join(r.said)


def test_an_answer_without_a_job_number_is_cleared_from_the_queue_and_sent_again(
    fake, tmp_path, monkeypatch
):
    real = runpod.run
    answers = []

    def nameless_once(endpoint, body):
        out = real(endpoint, body)
        answers.append(out)
        return {} if len(answers) == 1 else out

    monkeypatch.setattr(runpod, "run", nameless_once)
    assert rent(tmp_path).call(JOB)["clips"]
    assert fake.asked("POST", "/purge-queue") == 1 and len(fake.jobs) == 2
    assert fake.jobs[answers[0]["id"]]["state"] == "CANCELLED" and fake.alive() == []
    assert spend.open_jobs() == []


def test_a_job_runpod_never_ends_is_cancelled_and_sent_again(fake, tmp_path):
    fake.script = ["zombie"]
    r = rent(tmp_path, job_minutes=5)
    assert r.call(JOB)["clips"] and len(fake.jobs) == 2
    first = next(iter(fake.jobs.values()))
    assert first["state"] == "CANCELLED" and fake.alive() == []
    assert r.seconds < 5 * 60 + 60 + 400  # its time limit, not the hours it went on
    assert spend.open_jobs() == []


def test_a_job_runpod_never_ends_stays_listed_when_its_cancel_cant_get_through(fake, tmp_path):
    fake.script = ["zombie"]
    fake.faults = [["POST", "/cancel/", "drop", 10]]
    r = rent(tmp_path, job_minutes=5)
    assert r.call(JOB)["clips"] and len(fake.jobs) == 2
    (left,) = spend.open_jobs()  # it may still run, and be billed
    assert left["overran"] and len(fake.alive()) == 1
    counted = spend.month_spent()
    fake.faults = []
    r.close()
    assert fake.alive() == [] and spend.open_jobs() == []
    assert spend.month_spent() == counted  # counted once, when it was given up on


def test_a_job_that_outlived_its_limit_is_tried_for_a_day_then_dropped(fake, tmp_path):
    fake.script = ["zombie"]
    fake.faults = [["POST", "/cancel/", "drop", 10**6]]
    rent(tmp_path, job_minutes=5).call(JOB)
    (left,) = spend.open_jobs()
    spend.remember({**left, "owner": [4, 1.0]})  # that run's process is over
    fake.t += 3 * 3600  # far past its limit: an ordinary leftover would be dropped unasked
    assert rental.cancel_leftovers() == 1 and len(spend.open_jobs()) == 1
    fake.t += rental.OVERRAN_KEEP_S
    assert rental.cancel_leftovers() == 0 and spend.open_jobs() == []


@pytest.mark.parametrize("what", [500, 503, 429, "drop"])
def test_asking_how_its_going_survives_trouble(fake, tmp_path, what):
    fake.faults = [["GET", "/status/", what, 6]]
    assert rent(tmp_path).call(JOB)["clips"]
    assert len(fake.jobs) == 1


def test_a_lost_connection_ends_the_run_after_a_while_and_the_job_stays_listed(fake, tmp_path):
    fake.faults = [["GET", "/status/", "drop", 10**6], ["POST", "/cancel/", "drop", 10**6]]
    r = rent(tmp_path)
    with pytest.raises(RunPodError, match="picks up where it stopped") as e:
        r.call(JOB)
    assert e.value.kind == "offline"
    r.close()
    (left,) = spend.open_jobs()
    assert left["id"] in fake.jobs
    fake.faults = []
    spend.remember({**left, "owner": [1, 0.0]})  # that run's process is over
    assert rental.cancel_leftovers() == 0
    assert fake.alive() == [] and spend.open_jobs() == []


def test_a_computer_that_slept_isnt_taken_for_offline(fake, tmp_path, monkeypatch):
    r = rent(tmp_path)
    slept = []

    def sleep(s):
        fake.sleep(s)
        if fake.t > 65 and not slept:  # the job is running
            slept.append(True)
            fake.t += 20 * 60
            fake.faults = [["GET", "/status/", "drop", 3]]  # Wi-Fi isn't back yet

    monkeypatch.setattr(rental, "_sleep", sleep)
    assert r.call(JOB)["clips"] and slept and len(fake.jobs) == 1


def test_a_computer_that_sleeps_while_offline_goes_on_trying(fake, tmp_path, monkeypatch):
    fake.faults = [["GET", "/status/", "drop", 5]]
    monkeypatch.setattr(rental, "_sleep", lambda s: fake.sleep(s + (900 if fake.t < 20 else 0)))
    assert rent(tmp_path).call(JOB)["clips"] and len(fake.jobs) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own setting")
@pytest.mark.parametrize("fate", ["ok", "bad-input"])
def test_windows_stays_awake_only_while_rented_work_is_out(fake, tmp_path, monkeypatch, fate):
    import ctypes

    calls = []
    kernel = SimpleNamespace(SetThreadExecutionState=calls.append)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel))
    monkeypatch.setattr("steno_dictation.awake._held", threading.local())
    fake.script = [fate]
    try:
        rent(tmp_path).call(JOB)
    except RunPodError:
        assert fate == "bad-input"
    assert calls == [0x80000001, 0x80000000]


def test_a_copy_that_a_running_gpu_took_before_the_queue_was_cleared_is_counted(
    fake, tmp_path, monkeypatch
):
    """Its number never arrived, so it can't be cancelled; it's billed all the same."""
    r = rent(tmp_path)
    r.call(JOB)
    real = fake._purge_queue

    def too_late(url, ep, jid, body):
        for j in fake.alive():
            j["state"] = "IN_PROGRESS"
        return real(url, ep, jid, body)

    fake._purge_queue = too_late
    fake.summary = {"running": 1}
    adds = []
    add = r._add
    monkeypatch.setattr(r, "_add", lambda s, d: adds.append(s) or add(s, d))
    fake.faults = [["POST", "/run", "deaf", 1]]
    assert r.call(job_n(1))["clips"]
    assert len(adds) == 2 and adds[0] == pytest.approx(20)  # as long as the longest piece so far
    assert spend.month_spent() == pytest.approx(r.dollars, abs=0.001)


@pytest.mark.parametrize("what", ["deaf", "drop"])
def test_a_copy_that_no_gpu_can_have_started_isnt_counted(fake, tmp_path, what):
    r = rent(tmp_path)
    fake.faults = [["POST", "/run", what, 1]]
    r.call(JOB)
    assert r.seconds == pytest.approx(115, abs=1)  # one start and one piece of work


@pytest.mark.parametrize("what", ["deaf", "drop", 500])
def test_sending_again_never_leaves_two_copies_in_the_queue(fake, tmp_path, what):
    """The first copy may be queued although no answer came: the queue is cleared first."""
    fake.faults = [["POST", "/run", what, 1]]
    assert rent(tmp_path).call(JOB)["clips"]
    assert fake.asked("POST", "/purge-queue") == 1
    done = [j["state"] for j in fake.jobs.values()]
    assert done.count("COMPLETED") == 1 and fake.alive() == []
    assert spend.open_jobs() == []


def test_sending_that_never_works_ends_with_nothing_queued(fake, tmp_path):
    fake.faults = [["POST", "/run", "deaf", 99], ["POST", "/purge-queue", "drop", 4]]
    r = rent(tmp_path)
    with pytest.raises(RunPodError):
        r.call(JOB)
    assert len(spend.open_jobs()) == 1  # one entry is enough to have the queue cleared
    r.close()
    assert fake.alive() == [] and spend.open_jobs() == []


def test_too_many_requests_waits_as_long_as_runpod_asks(fake, tmp_path):
    fake.faults = [["POST", "/run", 429, 2]]
    fake.extra_headers = {"Retry-After": "12"}
    assert rent(tmp_path).call(JOB)["clips"]
    assert fake.asked("POST", "/purge-queue") == 0 and len(fake.jobs) == 1  # never queued
    (job,) = fake.jobs.values()
    assert 24 <= job["sent"] <= 27  # twice 12 s (and a little), not the usual 2 s and 4 s


def test_an_endpoint_deleted_in_the_console_is_made_again(fake, tmp_path):
    r = rent(tmp_path)
    r.call(JOB)
    fake.endpoints.clear()
    assert r.call(job_n(1))["clips"]
    assert len(fake.endpoints) == 1 and fake.asked("POST", "/v2/serverless") == 2


@pytest.mark.parametrize("code, kind", [(401, "key"), (403, "permission"), (402, "credit")])
def test_a_refused_key_or_no_credit_isnt_tried_again(fake, tmp_path, code, kind):
    fake.faults = [["POST", "/run", code, 10]]
    with pytest.raises(RunPodError) as e:
        rent(tmp_path).call(JOB)
    assert e.value.kind == kind and fake.asked("POST", "/run") == 1
    assert spend.open_jobs() == []


# --- no GPU free, or one that won't start
def test_no_free_gpu_allows_the_other_kinds_once_then_gives_up(fake, tmp_path):
    fake.script = ["stuck"] * 9
    r = rent(tmp_path)
    with pytest.raises(RunPodError, match="No rented GPU is free") as e:
        r.call(JOB)
    assert e.value.kind == "no-gpu" and len(fake.jobs) == 2  # sent again for the dearer ones
    (ep,) = fake.endpoints.values()
    assert ep["gpu"]["pools"] == ["AMPERE_16", "AMPERE_24", "ADA_24"]
    assert ep["workers"]["max"] == 0  # and none may start later, when nobody's waiting
    assert fake.alive() == [] and spend.open_jobs() == []
    with pytest.raises(RunPodError, match="No rented GPU is free"):  # no second long wait
        r.call(job_n(1))
    assert len(fake.jobs) == 2 and r.seconds == 0


def test_widening_to_dearer_gpus_works_out_the_time_limit_and_price_again(fake, tmp_path):
    """The waiting job kept the cheaper GPUs' time limit, so it could pass the monthly limit."""
    spend.add("earlier", "x", 3600, 4.80)
    fake.script = ["stuck", "timeout"]
    r = rent(tmp_path, monthly_limit=5)
    with pytest.raises(RunPodError) as e:
        r.call(JOB)
    assert e.value.kind == "limit"
    first, second = (b["policy"]["executionTimeout"] / 1000 for b in fake.bodies)
    assert first == pytest.approx(0.2 / 0.75 * 3600 - 210, abs=1)
    assert second == pytest.approx(0.2 / 1.34 * 3600 - 210, abs=1)
    assert next(iter(fake.jobs.values()))["state"] == "CANCELLED" and fake.alive() == []


def test_a_waiting_job_that_cant_be_taken_back_isnt_sent_twice(fake, tmp_path):
    fake.script = ["stuck"]
    fake.faults = [["POST", "/cancel/", "drop", 2]]  # it's tried twice
    r = rent(tmp_path)
    seen = []
    real = fake._run

    def run(url, ep, jid, body):
        seen.append(len(fake.alive()))
        return real(url, ep, jid, body)

    fake._run = run
    assert r.call(JOB)["clips"]
    assert seen == [0, 0]  # nothing else was out when each was sent


def test_dearer_kinds_already_allowed_keep_the_waiting_job(fake, tmp_path):
    fake.script = ["stuck"]
    with pytest.raises(RunPodError, match="No rented GPU is free"):
        rent(tmp_path, gpu="fastest").call(JOB)
    assert len(fake.jobs) == 1


def test_a_gpu_being_prepared_is_waited_for(fake, tmp_path):
    fake.QUEUE_S = 1500.0  # a large image copied to a new machine
    fake.summary = {"initializing": 1}
    assert rent(tmp_path).call(JOB)["clips"]
    assert len(fake.jobs) == 1


def test_a_gpu_being_prepared_is_waited_for_while_runpod_cant_say(fake, tmp_path):
    fake.QUEUE_S = 1500.0
    fake.summary = {"initializing": 1}
    fake.faults = [["GET", "/workers", "drop", 5]]
    assert rent(tmp_path).call(JOB)["clips"]
    assert len(fake.jobs) == 1 and fake.asked("GET", "/workers") > 5


@pytest.mark.parametrize("summary", [{"unhealthy": 1}, {"initializing": 1}])
def test_a_gpu_that_never_starts_is_turned_off(fake, tmp_path, summary):
    fake.script, fake.summary = ["stuck"], summary
    with pytest.raises(RunPodError, match="didn't start properly"):
        rent(tmp_path).call(JOB)
    (ep,) = fake.endpoints.values()
    assert ep["workers"]["max"] == 0 and fake.alive() == []


# --- money
def test_the_monthly_limit_stops_renting_before_anything_is_sent(fake, tmp_path):
    spend.add("earlier", "x", 3600, 4.999)
    r = rent(tmp_path, monthly_limit=5)
    with pytest.raises(RunPodError, match=r"monthly limit for rented GPUs \(\$5\)") as e:
        r.call(JOB)
    assert e.value.kind == "limit" and fake.jobs == {}


def test_a_jobs_time_limit_is_what_the_months_money_still_pays_for(fake, tmp_path):
    spend.add("earlier", "x", 3600, 4.90)  # ten cents left: 480 s at $0.75, less start and idle
    fake.script = ["timeout"]
    with pytest.raises(RunPodError) as e:
        rent(tmp_path, monthly_limit=5).call(JOB)
    assert e.value.kind == "limit"  # running out of money isn't "took too long"
    assert fake.bodies[0]["policy"]["executionTimeout"] in (269_000, 270_000)
    assert len(fake.jobs) == 1 and spend.month_spent() <= 5.01


def test_no_limit_means_the_users_own_time_limit(fake, tmp_path):
    spend.add("earlier", "x", 3600, 500.0)
    assert rent(tmp_path, monthly_limit=0, job_minutes=10).call(JOB)["clips"]
    assert fake.bodies[0]["policy"]["executionTimeout"] == 600_000


def test_last_months_spending_doesnt_count(fake):
    spend.add("a", "x", 60, 3.0)
    data = json.loads(spend.ledger_path().read_text())
    data["runs"][0]["when"] -= 40 * 86400
    spend.ledger_path().write_text(json.dumps(data))
    spend.add("b", "x", 60, 1.0)
    assert spend.month_spent() == 1.0 and spend.last_run()["run"] == "b"


def test_a_run_over_the_end_of_a_month_counts_in_both_months(fake, monkeypatch):
    clock = [time.mktime((2026, 11, 30, 23, 50, 0, 0, 0, -1))]
    monkeypatch.setattr(spend.time, "time", lambda: clock[0])
    spend.add("night", "x", 60, 3.0)
    spend.add("night", "x", 60, 1.0)
    november = clock[0]
    clock[0] += 1200  # 00:10 on December 1
    spend.add("night", "x", 30, 0.5)
    spend.add("night", "x", 30, 0.25)
    assert spend.month_spent(november) == 4.0 and spend.month_spent(clock[0]) == 0.75
    assert len(json.loads(spend.ledger_path().read_text())["runs"]) == 2  # one a month
    last = spend.last_run()  # still the whole run
    assert (last["run"], last["dollars"], last["seconds"]) == ("night", 4.75, 180.0)


def test_a_damaged_record_of_spending_stops_renting_and_says_which_file(fake, tmp_path):
    spend.add("a", "x", 60, 3.0)
    spend.ledger_path().write_text("{oops")
    with pytest.raises(spend.LedgerUnreadable, match="spend.json"):
        rent(tmp_path).call(JOB)
    assert fake.jobs == {}


def test_a_damaged_record_doesnt_cost_the_work_already_paid_for(fake, tmp_path):
    spend.ledger_path().parent.mkdir(parents=True)
    spend.ledger_path().write_text("{oops")
    r = rent(tmp_path, monthly_limit=0)  # no limit: nothing to keep to
    assert r.call(JOB)["clips"] and r.dollars > 0
    assert spend.ledger_path().read_text() == "{oops"


def test_the_records_survive_two_writers(fake):
    import threading

    def many(n):
        for i in range(15):
            spend.remember({"token": f"{n}-{i}", "endpoint": "e", "id": "x"})
            spend.add(f"run{n}", "j", 1, 0.01)

    threads = [threading.Thread(target=many, args=(n,)) for n in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(spend.open_jobs()) == 45 and spend.month_spent() == pytest.approx(0.45)


def test_a_gpu_that_was_frozen_overnight_isnt_counted_as_running(fake, tmp_path):
    """FlashBoot may bring back a worker whose clock went on while it was off (and unbilled)."""
    r = rent(tmp_path)
    fake.worker_id, fake.booted = "w1", -50_000.0
    r.call(JOB)
    assert r.seconds < 200


@pytest.mark.parametrize("load_s", [5.0, 200.0])
def test_a_gpu_that_was_off_between_two_jobs_counts_as_started_again(fake, tmp_path, load_s):
    """RunPod may start it again under the same name: its loading and idle time are billed again,
    whether its clock is behind the last reading or already past it."""
    r = rent(tmp_path)
    r.call(JOB)
    first = r.seconds
    fake.t += 120  # mixing on this computer takes longer than the idle time
    fake.booted = fake.t + 1.0 - load_s
    r.call(job_n(1))
    up = min(load_s, 1 + 30)  # what the worker says, never more than it can have been
    assert r.seconds - first == pytest.approx(20 + up + 15 + 30, abs=1)


def test_an_unknown_gpu_costs_the_dearest_price_allowed(fake, tmp_path):
    fake.GPU = "NVIDIA Something New"
    r = rent(tmp_path, gpu="fastest")
    r.call(JOB)
    assert r.dollars == pytest.approx(r.seconds / 3600 * 1.34)
    assert runpod.price_of("NVIDIA L4") == 0.75 and runpod.price_of("NVIDIA L40S") is None


# --- every way a run ends
def test_closing_cancels_a_running_job_and_counts_it(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    r = rent(tmp_path)

    def pulled(s):
        fake.sleep(s)
        if fake.t > 100:
            raise KeyboardInterrupt

    monkeypatch.setattr(rental, "_sleep", pulled)
    with pytest.raises(KeyboardInterrupt):  # Ctrl+C in `steno batch`
        r.call(JOB)
    assert len(fake.alive()) == 1
    r.close()
    r.close()  # twice does no harm
    assert fake.alive() == [] and spend.open_jobs() == [] and spend.month_spent() > 0


def _killed(fake, tmp_path, monkeypatch, at: float = 100.0):
    """A run whose process is gone while a job is out: nothing of it ran to clean up."""
    r = rent(tmp_path)

    def pulled(s):
        fake.sleep(s)
        if fake.t > at:
            raise SystemExit

    monkeypatch.setattr(rental, "_sleep", pulled)
    with pytest.raises(SystemExit):
        r.call(JOB)
    monkeypatch.setattr(rental, "_sleep", fake.sleep)
    for j in spend.open_jobs():
        spend.remember({**j, "owner": [4, 1.0]})
    return r


def test_a_cancelled_jobs_gpu_is_counted_until_it_turns_off(fake, tmp_path, monkeypatch):
    """The GPU of a stopped run waits its idle time out, and that's billed."""
    fake.script = ["forever"] * 4

    def counted(**changes) -> float:
        r = rent(tmp_path, idle_s=600)
        before = fake.t

        def pulled(s):
            fake.sleep(s)
            if fake.t > before + 100:
                raise KeyboardInterrupt

        monkeypatch.setattr(rental, "_sleep", pulled)
        with pytest.raises(KeyboardInterrupt):
            r.call(JOB)
        (job,) = r._mine.values()
        for k, v in changes.items():
            job.pop(k) if v is None else job.update({k: v})
        r.close()
        return spend._ledger()[-1]["seconds"]

    base = counted(idle_s=0)
    assert base > 0
    assert counted() == pytest.approx(base + 600, abs=10)
    # an entry from an older version doesn't say: the usual idle time
    assert counted(idle_s=None) == pytest.approx(base + runpod.DEFAULTS["idle_s"], abs=10)


@pytest.mark.parametrize("fate", ["forever", "stuck"])
def test_a_killed_runs_job_is_cancelled_by_whoever_looks_next(fake, tmp_path, monkeypatch, fate):
    fake.script = [fate]
    _killed(fake, tmp_path, monkeypatch)
    assert len(fake.alive()) == 1
    assert rental.cancel_leftovers() == 0
    assert fake.alive() == [] and spend.open_jobs() == [] and spend.month_spent() > 0


def test_a_leftover_that_had_finished_is_counted_by_its_real_time(fake, tmp_path, monkeypatch):
    _killed(fake, tmp_path, monkeypatch, at=65.0)  # it started, and 20 s later it was done
    fake.t += 20 * 60
    assert rental.cancel_leftovers() == 0 and spend.open_jobs() == []
    idle = runpod.DEFAULTS["idle_s"]
    assert 20 <= spend.last_run()["seconds"] <= 20 + rental.START_GUESS_S + idle  # not 20 minutes
    assert fake.asked("POST", "/cancel/") == 0


def test_a_leftover_that_started_unseen_is_counted_from_its_start(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch, at=30.0)  # still in the queue then
    fake.t = 600.0
    rental.cancel_leftovers()
    assert fake.alive() == []
    guess = rental.START_GUESS_S + runpod.DEFAULTS["idle_s"]
    assert spend.last_run()["seconds"] == pytest.approx(540 + guess, abs=2)


def test_a_leftover_without_a_number_that_wasnt_in_the_queue_is_counted(fake, tmp_path):
    rent(tmp_path).call(JOB)
    (ep,) = fake.endpoints
    before = spend.month_spent()
    spend.remember({"endpoint": ep, "id": None, "sent": fake.now(), "life_s": 999, "run_s": 1800,
                    "price": 0.75, "run": "x", "owner": [4, 1.0]})  # fmt: skip
    assert rental.cancel_leftovers() == 0 and spend.open_jobs() == []
    assert spend.month_spent() - before == pytest.approx(180 / 3600 * 0.75, abs=0.001)


def test_a_run_killed_before_the_jobs_number_arrived_has_its_queue_cleared(
    fake, tmp_path, monkeypatch
):
    real = runpod.run

    def killed(endpoint, body):
        real(endpoint, body)
        raise SystemExit

    monkeypatch.setattr(runpod, "run", killed)
    with pytest.raises(SystemExit):
        rent(tmp_path).call(JOB)
    (left,) = spend.open_jobs()
    assert left["id"] is None and len(fake.alive()) == 1
    spend.remember({**left, "owner": [4, 1.0]})
    rental.cancel_leftovers()
    assert fake.alive() == [] and spend.open_jobs() == []


def test_the_next_run_cancels_what_an_earlier_one_left_first(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch)
    r = rent(tmp_path)
    r.call(job_n(5))
    r.close()
    assert fake.alive() == []


def test_a_run_still_going_in_another_window_is_left_alone(fake):
    spend.remember({"endpoint": "e", "id": "j", "sent": fake.now(), "life_s": 999})
    assert rental.cancel_leftovers() == 0
    assert fake.calls == [] and len(spend.open_jobs()) == 1


def test_an_unreachable_runpod_keeps_the_job_listed_until_it_must_be_gone(
    fake, tmp_path, monkeypatch
):
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch)
    fake.faults = [["POST", "/cancel/", "drop", 100]]
    assert rental.cancel_leftovers() == 1
    (left,) = spend.open_jobs()
    fake.t += left["life_s"] + 3600  # RunPod removed it long ago
    assert rental.cancel_leftovers() == 0
    assert spend.open_jobs() == []
    assert spend.last_run()["seconds"] <= left["run_s"] + 400  # never more than its time limit


def test_every_job_is_on_the_open_list_before_it_is_sent(fake, tmp_path):
    seen = []
    real = fake._run

    def run(url, ep, jid, body):
        seen.append([j for j in spend.open_jobs() if j["endpoint"] == ep and j["id"] is None])
        return real(url, ep, jid, body)

    fake._run = run
    fake.script = ["ok", "engine"]  # the first is purged unseen, the second fails
    fake.faults = [["POST", "/run", "deaf", 1]]
    assert rent(tmp_path).call(JOB)["clips"]
    assert len(seen) == 3 and all(len(s) == 1 for s in seen)


def test_a_key_revoked_during_a_run_ends_it_and_its_job_is_cancelled(fake, tmp_path):
    fake.script = ["forever"]
    fake.faults = [["GET", "/status/", 401, 1]]
    r = rent(tmp_path)
    with pytest.raises(RunPodError) as e:
        r.call(JOB)
    assert e.value.kind == "key" and len(fake.alive()) == 1
    r.close()
    assert fake.alive() == [] and spend.open_jobs() == []


def test_no_free_gpu_still_says_so_when_turning_it_off_fails(fake, tmp_path, monkeypatch):
    def unreachable(endpoint):
        raise RunPodError(runpod.BUSY, "offline")

    monkeypatch.setattr(runpod, "park", unreachable)
    fake.script = ["stuck"] * 2
    with pytest.raises(RunPodError) as e:
        rent(tmp_path).call(JOB)
    assert e.value.kind == "no-gpu" and fake.alive() == [] and spend.open_jobs() == []


def test_closing_never_raises_and_keeps_what_it_couldnt_cancel_listed(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    r = _killed(fake, tmp_path, monkeypatch)
    monkeypatch.setattr(runpod, "cancel", lambda *a: 1 / 0)
    r.close()
    assert len(spend.open_jobs()) == 1 and len(fake.alive()) == 1


def test_a_leftover_runpod_no_longer_knows_is_taken_off_the_list(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch)
    fake.jobs.clear()  # RunPod removed it (its cancel answers 404)
    assert rental.cancel_leftovers() == 0
    assert spend.open_jobs() == [] and spend.month_spent() > 0


def test_a_damaged_entry_doesnt_keep_the_others_from_being_cancelled(fake, tmp_path, monkeypatch):
    spend.remember({"endpoint": "e", "id": "j", "sent": "yesterday", "owner": [4, 1.0]})
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch)
    assert spend.open_jobs()[0]["sent"] == "yesterday"  # the first one looked at
    assert rental.cancel_leftovers() == 1
    assert fake.alive() == []
    (left,) = spend.open_jobs()
    assert left["sent"] == "yesterday"


def test_an_unreadable_list_of_open_jobs_is_started_again(fake, caplog):
    spend.remember({"endpoint": "e", "id": "j"})
    (spend.folder() / "open-jobs.json").write_text("{oops", encoding="utf-8")
    assert spend.open_jobs() == [] and "can't be read" in caplog.text
    spend.remember({"endpoint": "e", "id": "k"})
    assert [j["id"] for j in spend.open_jobs()] == ["k"]


def test_a_changed_setting_sends_only_that_change(fake, tmp_path):
    """A new image or GPU choice makes RunPod replace its machines: never sent unchanged."""
    rent(tmp_path).call(JOB)
    patches = []
    real = fake._apply

    def apply(ep, body):
        patches.append(body)
        return real(ep, body)

    fake._apply = apply
    rent(tmp_path, job_minutes=10).call(job_n(1))
    assert patches == [{"timeout": 600_000}]


def test_the_apps_start_asks_nothing_on_a_copy_that_never_rented(fake):
    rental.startup_check()
    assert fake.calls == []


def test_the_apps_start_turns_off_a_gpu_kept_ready(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch)
    (ep,) = fake.endpoints.values()
    ep["workers"]["min"] = 2
    fake.endpoints["mine"] = {"id": "mine", "name": "my-own", "workers": {"min": 3}}
    rental.startup_check()
    assert ep["workers"]["min"] == 0 and fake.endpoints["mine"]["workers"]["min"] == 3
    assert fake.alive() == []


def test_the_apps_start_survives_anything(fake, tmp_path, monkeypatch):
    fake.script = ["forever"]
    _killed(fake, tmp_path, monkeypatch)
    fake.faults = [["POST", "", "drop", 100], ["GET", "", 500, 100]]
    rental.startup_check()
    assert len(spend.open_jobs()) == 1


# --- picking up where it stopped
def test_a_stopped_run_pays_only_for_what_it_hadnt_got(fake, tmp_path):
    first = rent(tmp_path)
    a = first.call(JOB)
    first.close()  # stopped before the recording was saved
    second = rent(tmp_path)
    assert second.call(JOB) == a and len(fake.jobs) == 1 and second.seconds == 0
    second.call(job_n(1))
    assert len(fake.jobs) == 2
    second.saved()
    assert not (tmp_path / "rented").exists()


def test_a_damaged_kept_reply_is_asked_for_again(fake, tmp_path):
    rent(tmp_path).call(JOB)
    (kept,) = (tmp_path / "rented").iterdir()
    kept.write_text('{"clips": [')
    assert rent(tmp_path).call(JOB)["clips"] and len(fake.jobs) == 2


def test_a_kept_reply_that_fails_its_check_is_asked_for_again(fake, tmp_path):
    rent(tmp_path).call(JOB)

    def picky(reply):
        if not picky.asked:
            picky.asked = True
            raise ValueError("clips missing")

    picky.asked = False
    assert rent(tmp_path).call(JOB, check=picky)["clips"] and len(fake.jobs) == 2


# --- the voices and the pace check behind their usual interfaces
def test_the_remote_voices_speak_like_local_ones(fake, tmp_path):
    from steno_dictation.tts import get_provider
    from steno_dictation.tts.clone import QWEN_SPEED_MODEL

    tts = get_provider("qwen3tts", seed=3, rental=rent(tmp_path))
    assert tts.name == "qwen3tts" and tts.speed_model is QWEN_SPEED_MODEL
    reqs = [(f"Line number {i} of the day.", "judge", 1.2) for i in range(20)]
    out = tts.synthesize_many(reqs)
    assert len(out) == 20 and {r.sample_rate for r in out} == {24000}
    assert all(r.audio.dtype == np.float32 and r.speech.speech_s > 0 for r in out)
    sent = [b["input"] for b in fake.bodies]
    assert [len(p["items"]) for p in sent] == [16, 4] and {p["seed"] for p in sent} == {3}
    assert sent[0]["items"][0] == {"text": reqs[0][0], "voice": "judge", "speed": 1.2}


def test_an_unknown_voice_fails_before_anything_is_paid_for(fake, tmp_path):
    from steno_dictation.tts import get_provider

    tts = get_provider("qwen3tts", rental=rent(tmp_path))
    with pytest.raises(KeyError):
        tts.synthesize_many([("Hello.", "judge", 1.0), ("Hi.", "nobody", 1.0)])
    assert fake.calls == []


def test_only_the_qwen3tts_voices_can_be_rented(fake, tmp_path):
    from steno_dictation.tts import get_provider

    with pytest.raises(ValueError):
        get_provider("kokoro", rental=rent(tmp_path))


def _flac(audio: np.ndarray, sr: int = 24000) -> str:
    buf = io.BytesIO()
    sf.write(buf, audio, sr, format="FLAC", subtype="PCM_16")
    return base64.b64encode(buf.getvalue()).decode()


@pytest.mark.parametrize(
    "garbled",
    [
        lambda reply: {"clips": [{"flac": "!!"}]},  # not audio
        lambda reply: {
            "clips": [
                {**reply["clips"][0], "flac": _flac(np.zeros((2400, 2)))},
                *reply["clips"][1:],
            ]
        },  # fmt: skip
        lambda reply: {"clips": reply["clips"][:1]},  # a line missing
        lambda reply: {"clips": [{"flac": reply["clips"][0]["flac"]}, *reply["clips"][1:]]},
    ],
    ids=["not-audio", "stereo", "a-clip-missing", "no-speech-times"],
)
def test_a_garbled_reply_is_asked_for_again(fake, tmp_path, garbled):
    from steno_dictation.tts import get_provider

    answers = []

    def worker(payload):
        reply = good_worker(payload)
        answers.append(reply)
        return garbled(reply) if len(answers) == 1 else reply

    fake.worker = worker
    tts = get_provider("qwen3tts", rental=rent(tmp_path))
    out = tts.synthesize_many([("Good morning, all.", "judge", 1.0), ("Yes.", "judge", 1.0)])
    assert len(out) == 2 and all(len(r.audio) for r in out) and len(fake.jobs) == 2


def test_long_lines_go_in_smaller_jobs():
    from steno_dictation.tts.remote import chunks

    lines = [("x" * 700, "judge", 1.0)] * 3 + [("x" * 5000, "judge", 1.0), ("y", "judge", 1.0)]
    assert [len(c) for c in chunks(lines)] == [1, 1, 1, 1, 1]
    assert chunks([]) == []


def test_a_long_recording_is_heard_in_pieces_cut_where_its_quiet(fake, tmp_path):
    from steno_dictation.asr.remote import RemoteWhisperASR, pieces

    sr = 16000
    x = (0.2 * np.random.default_rng(0).standard_normal(400 * sr)).astype(np.float32)
    x[170 * sr : 171 * sr] = 0
    cuts = pieces(x)
    assert cuts[0][0] == 0 and cuts[-1][1] == len(x)
    assert all(a[1] == b[0] for a, b in zip(cuts, cuts[1:], strict=False))
    assert 170 * sr <= cuts[0][1] <= 171 * sr
    words = RemoteWhisperASR(rent(tmp_path)).transcribe_words(x, sr)
    starts = [a / sr + 1.0 for a, _ in cuts]
    assert [w[0] for w in words] == pytest.approx(starts) and len(fake.jobs) == len(cuts) == 3


def test_the_pace_check_sends_16_khz_and_reads_the_words_back(fake, tmp_path):
    from steno_dictation.asr.remote import RemoteWhisperASR

    x = (0.1 * np.sin(np.arange(24000 * 3) / 10)).astype(np.float32)  # 3 s at 24 kHz
    asr = RemoteWhisperASR(rent(tmp_path))
    assert asr.transcribe(x, 24000) == "hello"
    sent, sr = sf.read(io.BytesIO(base64.b64decode(fake.bodies[0]["input"]["flac"])))
    assert sr == 16000 and len(sent) == 3 * 16000  # still 3 s
    assert asr.transcribe_words(x, 24000) == [(1.0, 1.5, "hello")]
