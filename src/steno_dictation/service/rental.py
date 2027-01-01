"""One run's use of a rented RunPod GPU (docs/runpod-plan.md): sets the GPU up, sends the work,
tries again after passing failures, counts the cost, and makes sure nothing is left running.

``Rental.call(payload)`` is the whole interface: it returns the worker's reply
(``engines/runpod/handler.py``) or raises ``RunPodError`` with a message for the user. Nothing
is asked of RunPod before the first call, so a run with nothing to record costs nothing.

What keeps it from costing more than it should, so that no single failure keeps billing:

1. RunPod's own settings on the endpoint (``runpod.ensure_endpoint``): no GPU kept ready, at
   most ``max_gpus``, off ``idle_s`` after the last job. They hold with this computer off.
2. Every job carries a time limit and a lifetime. The time limit is never longer than what's
   left of the monthly limit pays for.
3. A job is written to ``spend``'s open list before it's sent. ``close`` (every way a run ends)
   cancels what's left; after a Stop, which kills the run's process, the app does
   (``JobService``); after a crash or power cut, the app's next start or the next run does
   (``cancel_leftovers``).
4. The monthly limit is checked before every job against the app's own count.

Finished replies are kept in the job's folder (``layout.rented_dir``) until the recording they
belong to is saved, so a run that was stopped doesn't pay for the same lines twice.
"""

import hashlib
import json
import logging
import math
import random
import time
import uuid
from pathlib import Path

from steno_dictation.awake import awake
from steno_dictation.fileio import atomic_write_text
from steno_dictation.service import runpod, spend
from steno_dictation.service.runpod import RunPodError

log = logging.getLogger("steno.runpod")
_sleep = time.sleep  # tests replace these two
_now = time.time

JOB_RETRIES = 1  # a job that failed, ran out of time, or got lost is sent again this often
SUBMIT_TRIES = 4  # sending one job, when RunPod can't be reached or is busy
POLL_S = (1.0, 5.0)  # ask how a job is doing: every second at first, then less often
OFFLINE_PATIENCE_S = 300.0  # keep asking this long without an answer (the job goes on meanwhile)
ASLEEP_S = 60.0  # a longer gap between two tries: this computer slept, which isn't being offline
OVERRUN_S = 120.0  # past a job's time limit, which RunPod enforces: then the app cancels it
QUEUE_PATIENCE_S = 600.0  # no GPU has even started on it: try more kinds, once, then give up
START_LIMIT_S = 2400.0  # a GPU is being prepared (the first time, RunPod copies a large image)
QUEUE_LIMIT_S = 2 * QUEUE_PATIENCE_S + START_LIMIT_S  # the longest a job can wait its turn
MIN_JOB_S = 60.0  # less money left than this much GPU time: the monthly limit is reached
# RunPod bills a GPU from when it starts, loading included, but a job's status only counts the
# job. The worker says how long it has been up; these fill in what it can't know.
BOOT_S = 15.0  # the container starting, before the worker's clock does
START_GUESS_S = 180.0  # a whole start-up, when a job ended without the worker's report
OVERRAN_KEEP_S = 24 * 3600.0  # a job RunPod kept past its life, not yet cancelled: tried this long

OFFLINE = ("The connection to RunPod was lost and didn't come back. Check your internet "
           "connection, then make the recordings again: it picks up where it stopped. The "
           "rented GPU turns itself off.")  # fmt: skip
FAILED = {
    "out-of-memory": "The rented GPU ran out of memory, even on a second try. Pick a bigger one "
    "in Rent a GPU (step 5), then make the recordings again.",
    "timeout": "A piece of work on the rented GPU took far longer than it should, twice, and was "
    "stopped. Make the recordings again; if it happens again, pick a faster GPU in Rent a GPU "
    "(step 5).",
    "lost": "RunPod lost track of a piece of work, twice. Make the recordings again in a few "
    "minutes: it picks up where it stopped.",
    "engine": "The rented GPU stopped with an error, even on a second try. Make the recordings "
    "again in a few minutes: it picks up where it stopped. If it keeps happening, Help → Report "
    "a problem collects the details.",
}
NO_GPU = ("No rented GPU is free right now, of any kind the app can use. Nothing more is "
          "charged. Try again later: it picks up where it stopped.")  # fmt: skip
WONT_START = ("The rented GPU didn't start properly, so the app stopped trying and turned it "
              "off. Try again later. If it keeps happening, Help → Report a problem collects "
              "the details.")  # fmt: skip


# The worker refused the work or made too much sound for one reply: the same every time, so it
# isn't sent (and paid for) again.
REFUSED_WORK = (
    "The rented GPU couldn't do a piece of this work, and trying again would most likely end the "
    "same way, so the app didn't. Recordings already made are kept. Help → Report a problem "
    "collects the details."
)


class _Widened(Exception):
    """Dearer GPUs are allowed now, and the waiting job was taken back: send it again."""


class _Again(Exception):
    """This try of a job is over without a result; ``why`` is a key of ``FAILED``."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


def _number(value, default: float) -> float:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok and value >= 0 else default


class Rental:
    def __init__(self, job_name: str, folder: Path, choices: dict | None = None, log=print,
                 events=None):  # fmt: skip
        self.job_name = job_name
        self.folder = Path(folder)
        self.choices = runpod.choices(choices) if choices is not None else spend.saved_choices()
        self.retries = JOB_RETRIES  # 0: Settings' "try again automatically" is off
        self.run = uuid.uuid4().hex
        self.seconds = self.dollars = 0.0
        self._say, self._emit = log, events or (lambda kind, **data: None)
        self._pools = list(runpod.GPU_CHOICES[self.choices["gpu"]]["pools"])
        self._endpoint: str | None = None
        # worker -> (its clock after its last job, when that job ended by this computer's clock)
        self._workers: dict[str, tuple[float, float]] = {}
        self._longest = 0.0  # seconds: the longest piece of work so far
        self._mine: dict[str, dict] = {}  # open jobs by token
        self._kept: list[Path] = []  # replies kept for recordings that aren't saved yet
        self._closed = False
        self._owed = (0.0, 0.0)  # seconds and dollars the spending record couldn't take yet
        self.unfinished = False  # a check failed partway: keep its replies for the next run
        self._ended: RunPodError | None = None  # why no more work can be sent

    # --- the one call --------------------------------------------------------------------------
    def call(self, payload: dict, check=None) -> dict:
        """The worker's reply to ``payload``. ``check(reply)`` raises on a garbled one, which is
        then asked for again. A reply already received by an earlier, stopped run is reused."""
        name = hashlib.sha256(json.dumps([runpod.image_ref(), payload], sort_keys=True).encode())
        kept = self.folder / f"{name.hexdigest()[:32]}.json"
        if kept.exists():
            try:
                reply = json.loads(kept.read_text(encoding="utf-8"))
                if check is not None:
                    check(reply)
                self._kept.append(kept)
                return reply
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                kept.unlink(missing_ok=True)
        with awake():
            reply = self._work(payload, check)
        try:
            atomic_write_text(kept, json.dumps(reply))
            self._kept.append(kept)
        except OSError as e:  # paid for and in hand: only a run that's stopped misses the copy
            log.warning("couldn't keep a reply from the rented GPU: %s", type(e).__name__)
        return reply

    def saved(self) -> None:
        """The recording (or its check) that used the last replies is on disk: drop them."""
        for p in self._kept:
            try:
                p.unlink(missing_ok=True)
            except OSError as e:  # open in another program: no reason to stop the run
                log.warning("a used reply couldn't be deleted: %s", type(e).__name__)
        self._kept.clear()
        try:
            self.folder.rmdir()  # only when empty
        except OSError:
            pass

    def _work(self, payload: dict, check) -> dict:
        if self._closed:
            raise self._ended or RuntimeError("this rental is closed")
        if self._endpoint is None:
            runpod.require_available()
            cancel_leftovers()  # an earlier run's, before paying for new ones
            self._refuse_what_cant_be_paid()
            self._event("starting")
            self._say("rented GPU: setting it up on RunPod")
            self._set_up()
        failures, widened = 0, False
        while True:
            try:
                job = self._submit(payload)
                try:
                    reply = self._wait(job, widened)
                    if check is not None:
                        check(reply)
                    return reply
                except (ValueError, KeyError, TypeError, RuntimeError) as e:
                    if isinstance(e, RunPodError):
                        raise
                    log.warning("a garbled reply from the rented GPU: %s", type(e).__name__)
                    raise _Again("engine") from None
            except _Widened:
                widened = True
            except _Again as e:
                failures += 1
                if failures > self.retries:
                    raise RunPodError(FAILED[e.why], e.why) from None
                self._say(f"rented GPU: a piece of work didn't finish ({e.why}); sending it again")

    def _refuse_what_cant_be_paid(self) -> None:
        """Before anything is set up on RunPod: the monthly limit and the credit. The check
        before a run only warns about them when the job's recordings exist (``check``)."""
        self._refuse_past_the_limit(self._seconds_left())
        credit = runpod.credit(timeout=runpod.QUICK_TIMEOUT_S)
        if credit is not None and credit < runpod.MIN_CREDIT:
            raise RunPodError(runpod.NO_CREDIT, "credit")

    def _refuse_past_the_limit(self, seconds: float) -> None:
        if seconds < MIN_JOB_S:
            raise RunPodError(runpod.limit_message(self.choices), "limit")

    # --- sending ---------------------------------------------------------------------------------
    def _set_up(self) -> None:
        self._endpoint = runpod.ensure_endpoint(self.choices, self._pools)

    def _price(self, gpu: str = "") -> float:
        """Dollars an hour: for the GPU that did the work, or the dearest one allowed."""
        return runpod.price_of(gpu) or max(runpod.POOL_PRICES[p] for p in self._pools)

    def _seconds_left(self) -> float:
        """How long one more job may run before the monthly limit is reached."""
        limit = self.choices["monthly_limit"]
        if not limit:
            return math.inf
        left = (limit - spend.month_spent(_now())) / self._price() * 3600
        return left - self.choices["idle_s"] - (0 if self._warm() else START_GUESS_S)

    def _warm(self) -> bool:
        """Is a GPU of this run probably still on? (It turns off ``idle_s`` after a job.)"""
        return any(_now() - ended <= self.choices["idle_s"] for _, ended in self._workers.values())

    def _submit(self, payload: dict) -> dict:
        left = self._seconds_left()
        self._refuse_past_the_limit(left)
        run_s = int(min(self.choices["job_minutes"] * 60, left))
        life_s = int(run_s + QUEUE_LIMIT_S)
        body = {"input": payload,
                "policy": {"executionTimeout": run_s * 1000, "ttl": life_s * 1000}}  # fmt: skip
        recreated = False
        tries = 0
        while True:
            tries += 1
            job = {"endpoint": self._endpoint, "id": None, "run": self.run, "job": self.job_name,
                   "sent": _now(), "started": None, "run_s": run_s, "life_s": life_s,
                   "price": self._price(), "idle_s": self.choices["idle_s"]}  # fmt: skip
            spend.remember(job)  # before it's sent: see the module docstring
            self._mine[job["token"]] = job
            try:
                reply = runpod.run(self._endpoint, body)
                if not reply.get("id"):
                    raise RunPodError(runpod.BUSY, "busy")  # sent, but no telling under what name
                job["id"] = str(reply["id"])
                return spend.remember(job)
            except RunPodError as e:
                if e.kind == "missing" and not recreated:  # deleted in RunPod's console
                    self._forget(job)
                    recreated = True
                    self._say("rented GPU: its setup is gone from RunPod; making it again")
                    self._set_up()
                    continue
                if e.kind not in ("busy", "offline") or e.status in runpod.PASSING:
                    self._forget(job)  # refused, so never queued
                    raise
                # It may have been queued although no answer came, and a second copy would be
                # billed too: clear this endpoint's queue before sending it again.
                nameless = [j for j in self._mine.values() if j["id"] is None]
                try:
                    removed = runpod.purge_queue(self._endpoint)
                except RunPodError:
                    nameless.pop(0)  # one entry stays listed: ``close`` clears the queue later
                else:
                    # Not in the queue: it never arrived, or a GPU that was on has started it. It
                    # can't be cancelled without its number, but it ends by itself; count it.
                    lost = len(nameless) - removed
                    if lost > 0 and self._gpu_on():
                        seconds = lost * min(run_s, self._longest or START_GUESS_S)
                        self._add(seconds, seconds / 3600 * self._price())
                for j in nameless:
                    self._forget(j)
                if tries >= SUBMIT_TRIES:
                    raise
                _sleep(min(30.0, 2.0**tries) + random.random())

    def _gpu_on(self) -> bool:
        """Is a GPU up that could have started a job right away? Yes if RunPod can't say."""
        try:
            w = runpod.workers(self._endpoint)
        except RunPodError:
            return True
        return bool(w.get("running") or w.get("idle"))

    def _forget(self, job: dict) -> None:
        self._mine.pop(job["token"], None)
        try:
            spend.forget(job)
        except OSError as e:  # its reply may be in hand; the next start cancels a job that's gone
            log.warning("a finished job stays on the open list: %s", type(e).__name__)

    # --- waiting ---------------------------------------------------------------------------------
    def _wait(self, job: dict, widened: bool = False) -> dict:
        """The job's output. Raises ``_Again`` if it ended without one, and ``_Widened`` when it
        must be sent again for dearer GPUs (once: ``widened``)."""
        poll = POLL_S[0]
        # seconds of trying without an answer. Added up try by try: by the clock alone, one
        # failed try after this computer slept would look like a long time offline.
        offline, failed = 0.0, None
        patience, looked = _now(), 0.0
        while True:
            try:
                st = runpod.status(job["endpoint"], job["id"])
                offline, failed = 0.0, None
            except RunPodError as e:
                if e.kind == "missing":
                    raise self._lost(job, {}) from None
                if e.kind not in ("busy", "offline"):
                    raise
                now = _now()
                offline += min(ASLEEP_S, now - failed) if failed is not None else 0.0
                failed = now
                if offline > OFFLINE_PATIENCE_S:
                    raise RunPodError(OFFLINE, "offline") from None
                _sleep(POLL_S[1])
                continue
            state = str(st.get("status") or "")
            if state == "COMPLETED":
                out = st.get("output")
                self._count(job, st)
                if not isinstance(out, dict) or out.get("error"):
                    raise self._failure(out.get("error") if isinstance(out, dict) else "")
                return out
            if state == "FAILED":
                self._count(job, st)
                out = st.get("output")
                raise self._failure(st.get("error") or (
                    out.get("error") if isinstance(out, dict) else ""))  # fmt: skip
            if state == "TIMED_OUT":
                self._count(job, st)
                if job["run_s"] < self.choices["job_minutes"] * 60:  # the money ran out
                    raise RunPodError(runpod.limit_message(self.choices), "limit")
                raise _Again("timeout")
            if state == "CANCELLED":  # not by this run: RunPod's console, or another computer
                self._count(job, st)
                raise _Again("lost")
            if state == "IN_QUEUE" and job["started"] is None:
                now = job["waiting"] = _now()
                if now - patience > QUEUE_PATIENCE_S and now - looked > 60:
                    looked = now
                    if not self._being_prepared(now - job["sent"]):
                        if widened:
                            self._give_up(NO_GPU, "no-gpu")
                        if self._widen(job):
                            widened, patience = True, now
            elif state != "IN_QUEUE" and job["started"] is None:
                job["started"] = _now()
                try:
                    spend.remember(job)
                except OSError as e:  # it's on the list already, just not as started
                    log.warning("couldn't note that a job started: %s", type(e).__name__)
                self._event("working")
            # RunPod should have ended it by now: its time for the work, or in the queue, is over
            over = (job["started"] + job["run_s"] if job["started"] is not None
                    else job["sent"] + job["life_s"])  # fmt: skip
            if _now() > over + OVERRUN_S:
                raise self._lost(job, st)
            _sleep(poll)
            poll = min(POLL_S[1], poll * 1.3)

    def _lost(self, job: dict, st: dict) -> _Again:
        """RunPod doesn't know the job, or never ended it: cancel it in case it's still there
        (a copy that goes on would be billed besides the new one)."""
        gone = True
        try:
            runpod.cancel(job["endpoint"], job["id"])
        except RunPodError as e:
            log.info("cancelling a lost job: %s", e.kind)
            gone = e.kind == "missing"
        self._count(job, st)
        if not gone:  # it may still run: stays listed, so closing and the next start try again
            job["overran"] = True  # already counted, and RunPod's time limit didn't end it
            self._mine[job["token"]] = job
            spend.remember(job)
        return _Again("lost")

    @staticmethod
    def _failure(error) -> Exception:
        """What to do about the worker's (or the SDK's) error: ``<code>: <type>``."""
        text = str(error or "")
        log.warning("the rented GPU reported: %s", text[:300])
        code = text.split(":", 1)[0]
        if code == "bad-input":  # the same answer every time: this app and its image disagree
            return RunPodError(REFUSED_WORK, "engine")
        return _Again("out-of-memory" if code == "out-of-memory" or "out of memory"
                      in text.lower() else "engine")  # fmt: skip

    def _being_prepared(self, waited: float) -> bool:
        """Is a GPU on its way for a job that still waits in the queue? (Copying the app's
        image to a new machine takes a while, and isn't billed.)"""
        try:
            w = runpod.workers(self._endpoint)
        except RunPodError as e:
            if e.kind in ("busy", "offline"):
                return True  # no telling; ask again in a minute
            raise
        log.info("waiting for a rented GPU (%.0f s): %s", waited, w)
        if w.get("unhealthy") and not (w.get("running") or w.get("initializing")):
            self._give_up(WONT_START, "start")
        if not (w.get("running") or w.get("initializing")):
            return False
        if waited > START_LIMIT_S:
            self._give_up(WONT_START, "start")
        return True

    def _widen(self, job: dict) -> bool:
        """No GPU of the chosen kinds is free: allow the others too (once). If they cost more,
        the waiting job is taken back first and ``_Widened`` raised, because its time limit and
        price were worked out for the cheaper ones. False: it couldn't be taken back yet."""
        more = [p for p in runpod.POOL_PRICES if p not in self._pools]
        if not more:
            return True
        dearer = max(runpod.POOL_PRICES[p] for p in more) > self._price()
        if dearer:
            try:
                runpod.cancel(job["endpoint"], job["id"])
            except RunPodError as e:
                if e.kind != "missing":
                    log.info("couldn't take a waiting job back yet: %s", e.kind)
                    return False
            self._count(job, _status_or_nothing(job))  # nothing, unless it had just started
        self._pools += more
        kind = "faster" if dearer else "slower"
        self._say(f"rented GPU: none of the chosen kind is free, so {kind} ones are allowed too "
                  f"(up to ${self._price():.2f} an hour)")  # fmt: skip
        self._set_up()
        if dearer:
            raise _Widened
        return True

    def _give_up(self, message: str, kind: str) -> None:
        self._ended = RunPodError(message, kind)
        self.close()
        try:
            runpod.park(self._endpoint)  # no more attempts to start one; the next run allows them
        except RunPodError as e:
            log.warning("couldn't turn the rented GPU's setup off: %s", e.kind)
        raise self._ended

    # --- cost -----------------------------------------------------------------------------------
    def _count(self, job: dict, st: dict) -> None:
        """The job is over: count what RunPod bills for it, erring high. That's the work itself;
        the time the GPU was up for before it (starting, loading the voices, waiting for this
        job), but never longer than this job waited plus the idle time; and, once per GPU, its
        idle time after the last job."""
        self._forget(job)
        out = st.get("output") if isinstance(st.get("output"), dict) else {}
        w = out.get("worker") if isinstance(out.get("worker"), dict) else {}
        now, began = _now(), job["started"]
        work = _number(st.get("executionTime"), -1) / 1000
        if work < 0:
            unseen = now - job.get("waiting", job["sent"])  # since it was last seen in the queue
            if began:
                work = now - began
            elif st.get("status") in ("COMPLETED", "FAILED") or unseen > ASLEEP_S:
                work = min(unseen, START_GUESS_S)  # it ran, or may have, before this look
            else:
                work = 0.0
        if not work and not began:
            return  # it never reached a GPU
        work = min(work, job["run_s"] + OVERRUN_S + POLL_S[1])
        waited = _number(st.get("delayTime"), ((began or now) - job["sent"]) * 1000) / 1000
        who = str(w.get("id") or st.get("workerId") or "?")
        clock, ended = self._workers.get(who, (0.0, -math.inf))
        up = _number(w.get("up_before_s"), 0.0)
        # The same GPU under the same name may have been off in between (its clock started over,
        # or this job was sent after its idle time was up): that's another start and idle time.
        new = ("up_before_s" in w and up < clock) or job["sent"] - ended > self.choices["idle_s"]
        if "up_before_s" in w:
            up = max(0.0, up - (0.0 if new else clock))
            before = min(up, waited + self.choices["idle_s"]) + BOOT_S * new
        else:
            before = min(START_GUESS_S, waited) if new else 0.0
        self._workers[who] = (_number(w.get("up_after_s"), 0.0), now)
        self._longest = max(self._longest, work)
        seconds = work + before + self.choices["idle_s"] * new
        self._add(seconds, seconds / 3600 * self._price(str(w.get("gpu") or "")))

    def _add(self, seconds: float, dollars: float) -> None:
        self.seconds += seconds
        self.dollars += dollars
        self._record(seconds, dollars)
        self._event("working")

    def _record(self, seconds: float, dollars: float) -> None:
        seconds, dollars = seconds + self._owed[0], dollars + self._owed[1]
        try:
            spend.add(self.run, self.job_name, seconds, dollars)
            self._owed = (0.0, 0.0)
        except OSError as e:  # the work is paid for and may be in hand: written with the next one
            self._owed = (seconds, dollars)
            log.warning("$%.4f isn't in the spending record yet: %s", dollars, type(e).__name__)

    def _event(self, state: str) -> None:
        self._emit("rental", state=state, dollars=round(self.dollars, 4),
                   seconds=round(self.seconds))  # fmt: skip

    def cost_text(self) -> str:
        """What the run's renting cost, in a sentence; empty if nothing was rented."""
        if not self.seconds:
            return ""
        return (f"Rented GPU: about {max(1, round(self.seconds / 60))} minutes, about "
                f"${max(0.01, self.dollars):.2f} (the app's estimate; RunPod's figures are the "
                "ones you're billed by).")  # fmt: skip

    # --- the end ---------------------------------------------------------------------------------
    def close(self) -> None:
        """Cancel whatever is still open. Safe to call twice; never raises."""
        if self._closed:
            return
        self._closed = True
        for job in list(self._mine.values()):
            try:
                if not _cancel(job, self):
                    continue
                self._mine.pop(job["token"], None)
            except Exception:  # noqa: BLE001 - the app's next look at the open list tries again
                log.exception("couldn't cancel a RunPod job")
        if any(self._owed):
            self._record(0.0, 0.0)
        if self.seconds:
            self._say(self.cost_text()[0].lower() + self.cost_text()[1:])


# --- leftovers ------------------------------------------------------------------------------------
def _status_or_nothing(job: dict) -> dict:
    """How a job ended or is doing, for counting it; {} if RunPod doesn't say."""
    try:
        return runpod.status(job["endpoint"], job["id"], timeout=runpod.QUICK_TIMEOUT_S)
    except RunPodError:
        return {}


def _cancel(job: dict, rental: Rental | None = None) -> bool:
    """Cancel an open job and take it off the list, counting what it may have cost: its real
    time if it had ended and RunPod still knows it, else the time since it started, or a guess on
    the high side if nobody saw whether it did. ``rental``: the run that sent it, which tells the
    cost at its end. False if RunPod couldn't be reached (it stays on the list)."""
    keep = OVERRAN_KEEP_S if job.get("overran") else 60.0
    expired = _now() - job.get("sent", 0) > job.get("life_s", 0) + keep  # RunPod removed it
    st, unseen = {}, False
    if not expired:
        try:
            if job.get("id"):
                st = {} if job.get("overran") else _status_or_nothing(job)
                if st.get("status") not in ("COMPLETED", "FAILED", "TIMED_OUT", "CANCELLED"):
                    runpod.cancel(job["endpoint"], job["id"])
            else:  # sent, but its number never arrived; not in the queue: it may have run
                unseen = not runpod.purge_queue(job["endpoint"])
        except RunPodError as e:
            if e.kind != "missing":
                log.warning("a RunPod job couldn't be cancelled yet (%s)", e.kind)
                return False
    spend.forget(job)
    if job.get("overran"):  # counted when it was given up on
        log.info("cancelled a RunPod job that outlived its time limit")
        return True
    began = job.get("started")
    waited = _now() - job.get("sent", _now())
    delay = _number(st.get("delayTime"), -1) / 1000
    if not began and delay >= 0 and st.get("status") not in (None, "IN_QUEUE"):
        began = job.get("sent", _now()) + delay  # it started after the run last looked
    ran = bool(began)
    work = min(_now() - began, job.get("run_s", 0)) if ran else 0.0
    if not ran and job.get("id") and st.get("status") != "IN_QUEUE":  # RunPod doesn't say when
        work, ran = min(START_GUESS_S, waited, job.get("run_s", 0)), True
    if "executionTime" in st and st.get("status") in ("COMPLETED", "FAILED", "TIMED_OUT"):
        work = min(_number(st["executionTime"], work * 1000) / 1000, job.get("run_s", 0) + 60)
    if unseen:
        work = min(START_GUESS_S, job.get("run_s", 0))
    seconds = work + (min(START_GUESS_S, waited) if job.get("id") else 0.0)
    if ran:  # its GPU stays on, billed, for the idle time (not in entries before 2026-12-24)
        seconds += _number(job.get("idle_s"), runpod.DEFAULTS["idle_s"])
    if seconds > 0:
        dollars = seconds / 3600 * _number(job.get("price"), 0.0)
        spend.add(job.get("run", "?"), job.get("job", ""), seconds, dollars)
        if rental is not None and ran:  # one that never left the queue isn't worth telling
            rental.seconds += seconds
            rental.dollars += dollars
    log.info("cancelled a RunPod job left by %s", "this run" if not expired else "an old run")
    return True


STILL_RUNNING = (
    "The app couldn't reach RunPod to stop the rented GPU's last piece of work. RunPod "
    "stops it by itself when its time limit ends, and the app tries again the next time "
    "it starts. To stop it now, open RunPod's console (Serverless)."
)


def not_cancelled() -> bool:
    """Whether this process's finished (or stopped) run left something open on RunPod."""
    return any(spend.is_mine(job) for job in spend.open_jobs())


def cancel_leftovers() -> int:
    """Cancel jobs whose run is gone (stopped, crashed, or the computer turned off). Jobs of a
    run that's still going, in this or another window, are left alone. Returns how many couldn't
    be cancelled now; they stay listed, and RunPod's own limits end them meanwhile."""
    left = 0
    for job in spend.open_jobs():
        if spend.owner_running(job):
            continue
        try:
            left += not _cancel(job)
        except Exception:  # noqa: BLE001 - one bad entry must not protect the others
            log.exception("couldn't cancel a RunPod job")
            left += 1
    return left


def startup_check() -> None:
    """At the app's start (on a background thread): cancel what a crash left behind, and make
    sure no endpoint of ours keeps a GPU ready. Asks RunPod nothing if this copy never rented."""
    if not spend.used():
        return
    cancel_leftovers()
    try:
        runpod.keep_none_ready()
    except RunPodError as e:
        log.warning("couldn't check RunPod at the start: %s", e.kind)


def check(job, out_dir: Path, remake: bool = False) -> tuple[list[str], list[str]]:
    """What would stop this job's recordings on a rented GPU, for the check before a run:
    (problems, warnings). Asks RunPod whether the key works and there's credit; rents nothing.

    When every recording is there already (and the run isn't to ``remake`` them), trouble with
    the account is only a warning: making their videos or MP3s needs no GPU, whatever the
    limit. If one has to be made again after all, ``Rental`` refuses at its first call."""
    stops = _cant_be_rented(job)
    if stops:
        return stops, []
    trouble = _account_trouble()
    if not trouble or remake or not _all_made(job, out_dir):
        return trouble, []
    return [], ["Your recordings are already made, so this run may not need a rented GPU. If one "
                "has to be made again, the run stops, because: " + " ".join(trouble)]  # fmt: skip


def _all_made(job, out_dir: Path) -> bool:
    """Every recording of the job is on disk, finished (from these settings or others)."""
    from steno_dictation import layout
    from steno_dictation.pipeline.export import read_render

    takes = [layout.Take(layout.recording_dir(Path(out_dir), v.label())) for v in job.variants]
    return bool(takes) and all(read_render(t) and t.wav.is_file() for t in takes)


def _cant_be_rented(job) -> list[str]:
    """What no rented GPU can do, whatever the account says."""
    from steno_dictation.service.recommend import ENGINE_SPECS

    if not runpod.available():
        return [runpod.NOT_AVAILABLE]
    names = {s.id: s.label for s in ENGINE_SPECS}
    other = sorted({v.engine or job.engine for v in job.variants} - {"qwen3tts"})
    if not other:
        return []
    return [f"A rented GPU can only use the {names.get('qwen3tts', 'Qwen3-TTS')} voices, "
            f"and this job uses {', '.join(names.get(e, e) for e in other)}. Pick "
            f"{names.get('qwen3tts', 'Qwen3-TTS')} in step 4, Pick voices & speed, or "
            "make these on this computer (step 5, Generate audio/video)."]  # fmt: skip


def _account_trouble() -> list[str]:
    """The monthly limit, the key, and the credit."""
    out = []
    choices = spend.saved_choices()
    try:
        if Rental("", Path(), choices)._seconds_left() < MIN_JOB_S:  # as the run will see it
            out.append(runpod.limit_message(choices))
            return out
        account = runpod.check_account(timeout=runpod.QUICK_TIMEOUT_S)
        if account.credit is not None and account.credit < runpod.MIN_CREDIT:
            out.append(runpod.NO_CREDIT)
    except (RunPodError, spend.LedgerUnreadable) as e:
        out.append(str(e))
    return out
