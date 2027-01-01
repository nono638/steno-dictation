"""Rented cloud GPUs from RunPod: the one place the app talks to RunPod (plan:
``docs/runpod-plan.md``).

The account (key, credit), the user's choices with their sensible defaults, the one Serverless
endpoint the app makes (``ensure_endpoint``), jobs (``run``, ``status``, ``cancel``), and
removing everything. ``service/rental.py`` uses it to make a run's recordings; scripts are not
written on RunPod. Every call was checked against RunPod's docs on 2026-12-16 (list in the
plan), and a first real recording was made on 2026-12-22.

The key comes only from ``credentials`` (provider ``runpod``) and goes only to RunPod, over
https. Everything the app makes on RunPod is named with ``NAME_PREFIX`` so it can find and
remove its own things and never touches anything else on the account.
"""

import http.client
import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from steno_dictation._tls import client_context
from steno_dictation.errors import UserError

log = logging.getLogger("steno.runpod")

# The program that runs on the rented GPU, as a public container image: "ghcr.io/<owner>/
# steno-worker", built for every release by .github/workflows/worker-image.yml and tagged with
# the app's version and ``IMAGE_BUILD``. While it's empty nothing can be rented, and the app says
# so before a run (``NOT_AVAILABLE``). Set it once the image is published and public.
IMAGE = "ghcr.io/nono638/steno-worker"
# Raise it whenever the image is published again for the same version of the app: RunPod's
# machines keep a copy by its tag, so a tag must never get a second content.
IMAGE_BUILD = 2

REST = "https://api.runpod.io"
JOBS = "https://api.runpod.ai/v2"
GRAPHQL = "https://api.runpod.io/graphql"
NAME_PREFIX = "steno-"  # endpoints and templates this app makes
RECORDINGS = NAME_PREFIX + "recordings-"  # + the app's version: the endpoint for recordings
TIMEOUT_S = 30
QUICK_TIMEOUT_S = 10  # when someone is waiting: the check before a run, Stop
TRIES = 4  # during a run: a call that can safely be repeated
MAX_PAUSE_S = 60.0  # between tries, whatever Retry-After says


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key goes to RunPod's own addresses only: a redirect is an error, never followed."""

    def redirect_request(self, *args, **kwargs):
        return None


_urlopen = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPSHandler(context=client_context())
).open  # tests replace this and _sleep;
_sleep = time.sleep  # ordinary tests never reach RunPod
KEYS_PAGE = "https://console.runpod.io/user/credentials"
SIGN_UP = "https://www.runpod.io/"
PRICING_PAGE = "https://www.runpod.io/pricing"
CONSOLE = "https://console.runpod.io/"  # Pods and Serverless: what's running on the account

# What people choose from (simple mode): RunPod Serverless GPU pools, cheapest first. Prices
# are RunPod's list prices on 2026-12-16 while a GPU works; they change, so they're "about"
# and labeled with when they were read (the app doesn't ask RunPod for live prices).
PRICES_AS_OF = "December 2026"
POOL_PRICES = {"AMPERE_16": 0.58, "AMPERE_24": 0.75, "ADA_24": 1.34}  # dollars an hour
_POOL_CARDS = {  # what the GPU calls itself -> its pool
    "AMPERE_16": ("RTX A4000", "RTX A4500", "RTX 4000 Ada Generation",
                  "RTX 4000 SFF Ada Generation", "RTX 2000 Ada Generation"),
    "AMPERE_24": ("L4", "RTX A5000", "GeForce RTX 3090"),
    "ADA_24": ("GeForce RTX 4090",),
}  # fmt: skip
# Rough GPU seconds per second of recording, for the estimate before a run. One measurement
# (2026-12-22): an RTX A5000 ("faster") needed 84 s for a 93 s recording, one voice read twice
# and the pace check included. The rest is a guess on the high side: the slowest "cheapest"
# card, an RTX 2000 Ada, has well under half that card's memory speed.
_WORK_PER_SECOND = {"cheapest": 2.5, "faster": 1.5, "fastest": 1.0}
_START_S = 90  # starting and loading the voices (28 s that time), and gaps between the work
GPU_CHOICES = {
    "cheapest": {
        "label": "Cheapest that works: 16 GB, about $0.58 an hour",
        "tip": "RTX A4000, A4500, RTX 4000 or RTX 2000. Enough memory for the voices and the "
        "pace check. The usual choice.",
        "pools": ["AMPERE_16", "AMPERE_24"],  # falls back to 24 GB when none is free
        "per_hour": 0.58,
    },
    "faster": {
        "label": "Faster: 24 GB, about $0.75 an hour",
        "tip": "RTX 3090, RTX A5000 or L4. Recordings are made a little sooner.",
        "pools": ["AMPERE_24", "ADA_24"],
        "per_hour": 0.75,
    },
    "fastest": {
        "label": "Fastest: RTX 4090, about $1.34 an hour",
        "tip": "The quickest card RunPod rents this way. Worth it only for long batches.",
        "pools": ["ADA_24", "AMPERE_24"],
        "per_hour": 1.34,
    },
}
MONTHLY_LIMITS = (5, 10, 20, 50, 0)  # dollars; 0 = no limit

DEFAULTS = {  # "Use sensible defaults" sets exactly these
    "gpu": "cheapest",
    "monthly_limit": 10,
    "idle_s": 30,  # the rented GPU turns off this long after its last job
    "max_gpus": 1,  # never more than one rented GPU at a time
    "job_minutes": 30,  # one job may run at most this long, then RunPod stops it
}
LIMITS = {"idle_s": (5, 600), "max_gpus": (1, 3), "job_minutes": (5, 120)}


def choices(saved: dict | None) -> dict:
    """The user's RunPod choices: saved values that are valid, defaults for the rest."""
    out = dict(DEFAULTS)
    for k, v in (saved or {}).items():
        if k == "gpu" and v in GPU_CHOICES:
            out[k] = v
        elif k == "monthly_limit" and v in MONTHLY_LIMITS:
            out[k] = v
        elif k in LIMITS and isinstance(v, int) and LIMITS[k][0] <= v <= LIMITS[k][1]:
            out[k] = v
    return out


def is_default(saved: dict | None) -> bool:
    return choices(saved) == DEFAULTS


def describe(c: dict) -> str:
    """One plain sentence about what the choices mean, for under the controls."""
    gpu = GPU_CHOICES[c["gpu"]]
    limit = f"stops at ${c['monthly_limit']} a month" if c["monthly_limit"] else "no monthly limit"
    return (f"About ${gpu['per_hour']:.2f} an hour while the GPU works (RunPod's price in "
            f"{PRICES_AS_OF}; prices change); it turns off {c['idle_s']} seconds after its "
            f"last job; {limit}.")  # fmt: skip


def image_ref() -> str:
    """The exact image this version of the app works with ("" while renting isn't possible)."""
    from steno_dictation.service.updates import current_version

    return f"{IMAGE}:{current_version()}-{IMAGE_BUILD}" if IMAGE else ""


def available() -> bool:
    """Can this version of the app rent a GPU at all?"""
    return bool(IMAGE)


NOT_AVAILABLE = (
    "Making recordings on a rented GPU isn't available in this version of the app yet: the "
    "program it would run on RunPod hasn't been published. Nothing is rented and nothing is "
    "charged. For now, recordings are made on this computer, with an NVIDIA graphics card (Set "
    "up checks it)."
)
BUSY = "RunPod is busy or having trouble right now. Try again in a few minutes."
MIN_CREDIT = 0.10  # dollars: less than this won't finish anything
NO_CREDIT = (
    "Your RunPod account is out of credit. Add credit on RunPod's website, then try again. "
    "Recordings already made are kept."
)


def will_rent(scripts_only: bool, compute: str = "local") -> bool:
    """Would a run send work to a rented GPU? Only recordings do (``compute``: where the job
    makes them). The GUI and ``steno batch`` ask before any run for which it's True."""
    return available() and compute == "runpod" and not scripts_only


def limit_message(c: dict) -> str:
    return (f"The monthly limit for rented GPUs (${c['monthly_limit']}) is reached, so the app "
            "stopped renting. Recordings already made are kept. To go on this month, raise the "
            "limit in Rent a GPU (step 5), then make the recordings again.")  # fmt: skip


def estimate(minutes: float, c: dict) -> tuple[float, float]:
    """(minutes of GPU time, dollars) that ``minutes`` of recordings may take: a rough guess."""
    seconds = _START_S + minutes * 60 * _WORK_PER_SECOND[c["gpu"]] + c["idle_s"]
    return seconds / 60, seconds / 3600 * GPU_CHOICES[c["gpu"]]["per_hour"]


def price_of(gpu: str) -> float | None:
    """Dollars an hour for a GPU by the name it gives itself ("NVIDIA RTX A4000")."""
    name = gpu.removeprefix("NVIDIA ").strip()
    return next((POOL_PRICES[p] for p, cards in _POOL_CARDS.items() if name in cards), None)


class RunPodError(UserError):
    """A RunPod problem in plain words. ``kind``: "key" (rejected or missing), "permission"
    (the key lacks a permission), "offline", "busy" (RunPod's side; try later), "missing" (an
    endpoint or job that isn't there), "credit", "conflict" (an account limit), "refused"
    (RunPod didn't accept a request), "unavailable"; ``rental`` adds "limit", "no-gpu", "start",
    and its ``FAILED``. ``status``: the HTTP status, if there was one."""

    error_kind = "rented"  # for errors.explain: already tried again, so a caller needn't

    def __init__(self, message: str, kind: str, status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


def require_available() -> None:
    if not available():
        raise RunPodError(NOT_AVAILABLE, "unavailable")


@dataclass
class Account:
    credit: float | None  # dollars left; None if RunPod didn't say
    spend_per_hour: float | None  # what's running right now, in dollars an hour
    ours: int  # how many things this app made are on the account


def _key() -> str:
    from steno_dictation.credentials import get_key

    try:
        return get_key("runpod").reveal()
    except LookupError:
        raise RunPodError(
            "No RunPod key yet. Open Rent a GPU, at the top of the sidebar, and connect your "
            "RunPod account.",
            "key",
        ) from None


def _sendable(key: str) -> str:
    """``key`` without spaces or line breaks around it. One that can't be put in a request
    (copied shortened, with "…" in it, say) is refused here, and never repeated in the error."""
    key = key.strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise RunPodError(
            "The RunPod key isn't complete, or has characters a key can't have. Copy the whole "
            "key again (RunPod shows it only once, when it's made), or make a new one on "
            "RunPod's API Keys page.",
            "key",
        )
    return key


# Refused for now, so nothing was done: too many requests, or an endpoint that was off until a
# moment ago (its job address answered 409 a second after it was turned on, 2026-12-22)
PASSING = (409, 429)


def _call(method: str, url: str, body=None, key: str | None = None, tries: int = 1,
          timeout: float = TIMEOUT_S, repeatable: bool = False) -> dict:  # fmt: skip
    """One call. ``tries`` > 1: tried again after a refusal that passes (``PASSING``, any method:
    nothing was done), and after a lost connection or RunPod's own errors except for POST,
    which may have worked although no answer came (its callers look before they repeat it),
    unless it's ``repeatable``: doing it twice does no harm."""
    key = _sendable(key or _key())
    for attempt in range(1, tries + 1):
        try:
            return _once(method, url, body, key, timeout)
        except _Wait as w:
            safe = method != "POST" or repeatable
            again = attempt < tries and (w.error.status in PASSING or safe)
            if w.error.kind not in ("busy", "offline") or not again:
                raise w.error from None
            pause = w.after if w.after is not None else 2.0**attempt
            _sleep(min(MAX_PAUSE_S, pause) + random.random())
    raise AssertionError("unreachable")


class _Wait(Exception):
    """A failed call; ``after``: the seconds RunPod asked to wait (Retry-After)."""

    def __init__(self, error: RunPodError, after: float | None = None):
        super().__init__(error.kind)
        self.error, self.after = error, after


_REFUSED = {  # HTTP status -> (kind, what to say); anything else is "busy"
    401: ("key", "RunPod didn't accept the key. Copy it again from RunPod's API Keys page, or "
          "make a new one."),
    402: ("credit", NO_CREDIT),
    403: ("permission", "The key works, but it's missing a permission this app needs. On "
          "RunPod's API Keys page, edit the key and turn on what Help → Rented cloud GPUs "
          "lists."),
    404: ("missing", "Something this app made on RunPod isn't there anymore. Try again: the app "
          "makes it again."),
    409: ("conflict", "Your RunPod account is at one of its limits, so the GPU couldn't be set "
          "up. On RunPod's Serverless page, remove an endpoint you don't use, then try again."),
}  # fmt: skip
# 403 from the address that takes jobs: a key can be allowed to set the GPU up and look at jobs,
# but not to send any (seen on the first real run, 2026-12-22)
_MAY_NOT_SEND = (
    "The key works, but it may not send work to your rented GPU. On RunPod's Credentials page, "
    "under API Keys, press the pencil beside the key and set Serverless endpoints to Read/Write "
    "(not Read Only, and not Restricted to certain endpoints). Then try again."
)
_REFUSED |= dict.fromkeys((400, 413, 422), (
    "refused", "RunPod didn't accept this app's request. Check for a newer version of the app; "
    "if there's none, Help → Report a problem collects the details."))  # fmt: skip


def _once(method: str, url: str, body, key: str, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "steno-dictation"},
    )  # fmt: skip
    try:
        with _urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
            out = json.loads(text) if text.strip() else {}
            return out if isinstance(out, dict) else {"items": out}
    except urllib.error.HTTPError as e:
        why = ""
        if url.startswith(REST):  # RunPod's reason; a job's own words are never logged
            try:
                why = str(json.loads(e.read().decode("utf-8", "replace")).get("detail", ""))[:300]
            except (OSError, ValueError, AttributeError):
                pass
        log.info("RunPod %s %s: HTTP %s %s", method, url.split("?")[0], e.code, why)
        kind, message = _REFUSED.get(e.code, ("busy", BUSY))
        if e.code == 403 and url.startswith(JOBS):
            message = _MAY_NOT_SEND
        if e.code == 409 and url.startswith(JOBS):  # turned back on a moment ago, after `park`
            kind, message = "busy", BUSY
        after = None
        try:
            after = max(0.0, float((e.headers or {}).get("Retry-After")))
        except (TypeError, ValueError):
            pass
        raise _Wait(RunPodError(message, kind, e.code), after) from None
    except ValueError:
        log.info("RunPod %s %s: the answer wasn't JSON", method, url.split("?")[0])
        raise _Wait(RunPodError(BUSY, "busy")) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
        raise _Wait(RunPodError("The app couldn't reach RunPod. Check your internet connection, "
                                "then try again.", "offline")) from None  # fmt: skip


def _ours(key: str | None = None, timeout: float = TIMEOUT_S) -> tuple[list[dict], list[dict]]:
    """Our endpoints and templates. (RunPod lists up to 1,000 at once: enough.) The app makes no
    templates, but deleting an endpoint may leave one RunPod made for it."""
    eps = _call("GET", f"{REST}/v2/serverless", key=key, timeout=timeout).get("endpoints") or []
    tps = _call("GET", f"{REST}/v2/templates", key=key, timeout=timeout).get("templates") or []
    pick = [x for x in eps if str(x.get("name", "")).startswith(NAME_PREFIX)]
    return pick, [x for x in tps if str(x.get("name", "")).startswith(NAME_PREFIX)]


def check_account(key: str | None = None, timeout: float = TIMEOUT_S) -> Account:
    """Is the key good, how much credit is left, and what of ours is there. ``key``: test this
    one instead of the stored one (before saving it)."""
    eps, tps = _ours(key, timeout)
    credit, spend = _balance(key, timeout)
    return Account(credit, spend, len(eps) + len(tps))


def credit(timeout: float = TIMEOUT_S) -> float | None:
    """The credit left, in dollars; None if RunPod can't be asked or doesn't say."""
    try:
        return _balance(None, timeout)[0]
    except RunPodError as e:
        log.info("couldn't ask RunPod for the credit: %s", e.kind)
        return None


def _balance(key: str | None, timeout: float) -> tuple[float | None, float | None]:
    """The credit left, and what's running now in dollars an hour (None: RunPod didn't say)."""
    credit = spend = None
    try:
        q = {"query": "query { myself { clientBalance currentSpendPerHr } }"}
        me = (_call("POST", GRAPHQL, q, key=key, timeout=timeout).get("data") or {}).get(
            "myself"
        ) or {}
        credit, spend = me.get("clientBalance"), me.get("currentSpendPerHr")
    except RunPodError as e:  # the credit is nice to show, not needed
        # 401 here isn't a bad key (that failed above): GraphQL gives it to a good key that has
        # no GraphQL permission (seen 2026-12-22)
        if e.kind == "offline":
            raise
    if credit is None:  # a key without GraphQL; or GraphQL is gone one day
        try:
            credit = _call("GET", f"{REST}/v2/billing/balance", key=key,
                           timeout=timeout).get("balanceAmount")  # fmt: skip
        except RunPodError as e:
            if e.kind in ("key", "offline"):
                raise
    return (float(credit) if credit is not None else None,
            float(spend) if spend is not None else None)  # fmt: skip


def remove_ours() -> int:
    """Delete every endpoint and template this app made (by name). Returns how many."""
    eps, tps = _ours()
    for ep in eps:
        _delete("serverless", ep["id"])
    for tp in tps:
        _delete("templates", tp["id"])
    log.info("removed %d endpoint(s) and %d template(s) from RunPod", len(eps), len(tps))
    return len(eps) + len(tps)


def _delete(what: str, item_id: str) -> None:
    try:
        _call("DELETE", f"{REST}/v2/{what}/{_id(item_id)}", tries=TRIES)
    except RunPodError as e:
        if e.kind != "missing":  # gone already is fine: deleting an endpoint takes its template
            raise


def _id(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


# --- the endpoint: how RunPod starts and stops GPUs for this app ---------------------------------
CUDA = "12.8"  # engines/runpod: PyTorch cu128 needs a driver at least this new
INIT_TIMEOUT_S = 900  # a GPU that hasn't loaded the voices by then is stopped and replaced


def endpoint_name() -> str:
    from steno_dictation.service.updates import current_version

    return RECORDINGS + current_version()


def _settings(c: dict, pools: list[str]) -> dict:
    """The parts of the endpoint that can change, and that must be right before every run."""
    return {
        "image": image_ref(),
        "gpu": {"pools": list(pools), "count": 1, "minCudaVersion": CUDA},
        # min 0: RunPod keeps no GPU ready, so an endpoint nobody uses is free. (RunPod also
        # lowers max by itself on an endpoint that isn't used for a while: every run sets it.)
        "workers": {"min": 0, "max": c["max_gpus"], "idleTimeout": c["idle_s"],
                    "initTimeout": INIT_TIMEOUT_S},
        "timeout": c["job_minutes"] * 60_000,
    }  # fmt: skip


def _same_name(ep: dict, name: str) -> bool:
    # RunPod's older API and console add " -fb" to the name of an endpoint with FlashBoot
    return str(ep.get("name", "")).removesuffix(" -fb") == name


def _plain(value):
    return sorted(value) if isinstance(value, list) else value  # pools in any order


def _changes(ep: dict, want: dict) -> dict:
    """What to send to bring ``ep`` to ``want``: only what differs, because a new image or GPU
    choice makes RunPod replace its machines."""
    out = {}
    for field, value in want.items():
        have = ep.get(field)
        if isinstance(value, dict):
            have = have if isinstance(have, dict) else {}
            if any(_plain(have.get(k)) != _plain(v) for k, v in value.items()):
                out[field] = value
        elif have != value:
            out[field] = value
    return out


def ensure_endpoint(c: dict, pools: list[str]) -> str:
    """The id of this version's endpoint, made or corrected as needed, with the ones earlier
    versions made removed. Looks before every attempt to create one: an attempt whose answer got
    lost may have worked, and a second endpoint must never appear."""
    require_available()
    name, want = endpoint_name(), _settings(c, pools)
    flashboot = "FLASHBOOT"  # quicker starts at no extra cost; not on every account
    for attempt in range(1, TRIES + 1):
        eps = _call("GET", f"{REST}/v2/serverless", tries=TRIES).get("endpoints") or []
        mine = [e for e in eps if _same_name(e, name)]
        for old in [e for e in eps if str(e.get("name", "")).startswith(RECORDINGS)
                    and e not in mine[:1]]:  # fmt: skip
            log.info("removing an endpoint this app no longer uses")
            _delete("serverless", old["id"])
        if mine:
            return _checked(_update(mine[0], want))
        try:
            ep = _call("POST", f"{REST}/v2/serverless", {
                "name": name, "type": "QUEUE", "disk": 20, "flashboot": flashboot,
                "scaling": {"type": "QUEUE_DELAY", "queueDelay": 4}, **want,
            }, tries=TRIES)  # fmt: skip
            log.info("made the endpoint %s on RunPod", name)
            return _checked(ep)
        except RunPodError as e:
            if e.kind == "conflict" and flashboot != "OFF":
                flashboot = "OFF"
                continue
            if e.kind not in ("busy", "offline") or attempt == TRIES:
                raise
            _sleep(2.0**attempt)
    raise RunPodError(BUSY, "busy")


def _update(ep: dict, want: dict) -> dict:
    changes = _changes(ep, want)
    if not changes:
        return ep
    log.info("updating the endpoint on RunPod: %s", ", ".join(changes))
    return _call("PATCH", f"{REST}/v2/serverless/{_id(ep['id'])}", changes, tries=TRIES)


def _checked(ep: dict) -> str:
    """Never send work to an endpoint that would keep a GPU running after it."""
    workers = ep.get("workers") or {}
    if not ep.get("id") or workers.get("min") != 0:
        log.error("RunPod's endpoint keeps GPUs ready (%s): not using it", workers)
        if ep.get("id"):
            _delete("serverless", ep["id"])
        raise RunPodError("RunPod didn't set up the GPU so that it turns itself off, so the app "
                          "didn't use it. Try again in a few minutes.", "refused")  # fmt: skip
    return str(ep["id"])


def keep_none_ready() -> None:
    """Every endpoint of ours keeps no GPU ready (someone may have changed it on the website).
    One that can't be changed doesn't keep the others from it; it raises at the end."""
    failed = None
    eps = _call("GET", f"{REST}/v2/serverless", timeout=QUICK_TIMEOUT_S).get("endpoints") or []
    for ep in eps:
        if str(ep.get("name", "")).startswith(NAME_PREFIX) and (
            (ep.get("workers") or {}).get("min") or 0
        ):
            log.warning("an endpoint of this app kept a GPU ready; turning that off")
            try:
                _call("PATCH", f"{REST}/v2/serverless/{_id(ep['id'])}", {"workers": {"min": 0}},
                      tries=TRIES)  # fmt: skip
            except RunPodError as e:
                failed = e
    if failed is not None:
        raise failed


def park(endpoint: str) -> None:
    """No GPU may start for this endpoint until the next run allows it (``ensure_endpoint``)."""
    _call("PATCH", f"{REST}/v2/serverless/{_id(endpoint)}", {"workers": {"min": 0, "max": 0}},
          tries=TRIES)  # fmt: skip


def workers(endpoint: str) -> dict:
    """How many GPUs are initializing, running, idle, throttled, unhealthy."""
    url = f"{REST}/v2/serverless/{_id(endpoint)}/workers"
    return _call("GET", url, timeout=QUICK_TIMEOUT_S).get("summary") or {}


# --- jobs -----------------------------------------------------------------------------------------
def run(endpoint: str, body: dict) -> dict:
    """Send a job. After a lost answer it may be queued anyway: see ``rental.Rental._submit``."""
    return _call("POST", f"{JOBS}/{_id(endpoint)}/run", body, tries=TRIES)


def status(endpoint: str, job: str, timeout: float = TIMEOUT_S) -> dict:
    return _call("GET", f"{JOBS}/{_id(endpoint)}/status/{_id(job)}", timeout=timeout)


def cancel(endpoint: str, job: str) -> None:
    """Stop a job, waiting or running. Cancelling twice does no harm."""
    _call("POST", f"{JOBS}/{_id(endpoint)}/cancel/{_id(job)}", tries=2, timeout=QUICK_TIMEOUT_S,
          repeatable=True)  # fmt: skip


def purge_queue(endpoint: str) -> int:
    """Remove every job of this endpoint that hasn't started, and say how many that were (0 if
    RunPod doesn't say). (RunPod allows 2 in 10 seconds.)"""
    url = f"{JOBS}/{_id(endpoint)}/purge-queue"
    removed = _call("POST", url, tries=2, timeout=QUICK_TIMEOUT_S).get("removed")
    return removed if isinstance(removed, int) else 0
