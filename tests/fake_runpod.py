"""A stand-in for RunPod's two web addresses (management and jobs), as its docs describe them on
2026-12-16, with a clock that only moves when the app waits. Tests put it in place of
``runpod._urlopen``; nothing here can reach the real service."""

import base64
import io
import json
import re
import time
import urllib.error
import uuid

import numpy as np
import soundfile as sf

REST = "https://api.runpod.io"
JOBS = "https://api.runpod.ai/v2"


def flac(seconds: float = 1.0, sr: int = 24000) -> str:
    t = np.arange(int(seconds * sr)) / sr
    buf = io.BytesIO()
    sf.write(buf, 0.3 * np.sin(2 * np.pi * 220 * t), sr, format="FLAC", subtype="PCM_16")
    return base64.b64encode(buf.getvalue()).decode()


def good_worker(payload: dict) -> dict:
    """Answers like engines/runpod/handler.py: a tone as long as the line, or words."""
    if payload["op"] == "synth":
        out = []
        for it in payload["items"]:
            s = max(0.4, 0.3 * len(it["text"].split()) / it["speed"])
            out.append({"flac": flac(s), "speech": [[0.0, round(s, 4)]]})
        return {"clips": out, "batch": payload["batch"]}
    _, sr = sf.read(io.BytesIO(base64.b64decode(payload["flac"])))
    assert sr == 16000
    return {"words": [[1.0, 1.5, "hello"]], "backend": "cuda"}


class FakeRunPod:
    """``script``: what happens to each job sent, in order (then "ok" forever): "ok", "oom",
    "engine", "crash" (the SDK's own error text), "garbled", "timeout", "lost", "cancelled",
    "forever" (runs until cancelled), "stuck" (never leaves the queue), "zombie" (runs past
    every time limit: RunPod never ends it).

    ``faults``: lists of [method, part of the address, what, how many times]; ``what`` is an
    HTTP status, "drop" (the call never arrives), "deaf" (it's done, the answer is lost), or
    "html" (a page that isn't JSON comes back, as from a proxy in the way).

    ``templates``: each may name the endpoint RunPod made it for (``"of"``); deleting that
    endpoint deletes the template too. The app asking RunPod to keep a GPU ready (workers.min
    above 0) fails the test at once."""

    GPU = "NVIDIA RTX A4000"
    QUEUE_S, WORK_S, BOOT_S = 60.0, 20.0, 50.0

    def __init__(self):
        self.t0 = time.time()
        self.t = 0.0
        self.balance, self.spending = 20.0, 0
        self.endpoints: dict[str, dict] = {}
        self.templates: list[dict] = []
        self.jobs: dict[str, dict] = {}
        self.script: list[str] = []
        self.faults: list[list] = []
        self.calls: list[tuple[str, str]] = []
        self.keys: set[str] = set()
        self.bodies: list[dict] = []
        self.summary = {"running": 0, "idle": 0, "initializing": 0, "throttled": 1, "unhealthy": 0}
        self.worker = good_worker
        self.worker_id, self.booted = None, 0.0
        self.no_flashboot = False
        self.extra_headers = {}

    # the app's clock
    def now(self) -> float:
        return self.t0 + self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.01, s)

    def install(self, monkeypatch):
        from steno_dictation.service import rental, runpod

        monkeypatch.setattr(runpod, "IMAGE", "ghcr.io/someone/steno-worker")
        monkeypatch.setattr(runpod, "_urlopen", self.urlopen)
        monkeypatch.setattr(runpod, "_sleep", self.sleep)
        monkeypatch.setattr(rental, "_sleep", self.sleep)
        monkeypatch.setattr(rental, "_now", self.now)
        monkeypatch.setenv("RUNPOD_API_KEY", "rpa_" + "X" * 46)
        return self

    # the web addresses
    def urlopen(self, req, timeout=None):
        method, url = req.get_method(), req.full_url
        assert url.startswith((REST + "/", JOBS + "/")), url
        self.calls.append((method, url))
        self.keys.add(req.get_header("Authorization"))
        body = json.loads(req.data) if req.data else None
        assert timeout and timeout <= 30
        for f in self.faults:
            if f[0] == method and f[1] in url and f[3] > 0:
                f[3] -= 1
                if isinstance(f[2], int):
                    self._error(url, f[2])
                if f[2] == "html":
                    return io.BytesIO(b"<html><body>502 Bad Gateway</body></html>")
                if f[2] == "deaf":
                    self._answer(method, url, body)
                raise urllib.error.URLError("connection lost")
        out = self._answer(method, url, body)
        return io.BytesIO(b"" if out is None else json.dumps(out).encode())

    def _error(self, url, code):
        detail = io.BytesIO(json.dumps({"title": "x", "status": code, "detail": "no"}).encode())
        raise urllib.error.HTTPError(url, code, "error", self.extra_headers, detail)

    def _answer(self, method, url, body):
        if url == REST + "/graphql":
            me = {"clientBalance": self.balance, "currentSpendPerHr": self.spending}
            return {"data": {"myself": me}}
        if url == REST + "/v2/billing/balance":
            return {"balanceAmount": self.balance, "billingMode": "PREPAID"}
        if url == REST + "/v2/templates":
            return {"templates": self.templates}
        if m := re.fullmatch(re.escape(REST) + r"/v2/templates/(\w+)", url):
            assert method == "DELETE"
            if not any(t["id"] == m[1] for t in self.templates):
                self._error(url, 404)
            self.templates = [t for t in self.templates if t["id"] != m[1]]
            return None
        if url == REST + "/v2/serverless":
            return self._list() if method == "GET" else self._create(url, body)
        if m := re.fullmatch(re.escape(REST) + r"/v2/serverless/(\w+)(/workers)?", url):
            if m[1] not in self.endpoints:
                self._error(url, 404)
            if m[2]:
                return {"summary": self.summary, "workers": []}
            if method == "DELETE":
                del self.endpoints[m[1]]
                self.templates = [t for t in self.templates if t.get("of") != m[1]]
                return None
            assert method == "PATCH"
            self._apply(self.endpoints[m[1]], body)
            return self.endpoints[m[1]]
        m = re.fullmatch(re.escape(JOBS) + r"/(\w+)/(run|status|cancel|purge-queue)(?:/(.+))?", url)
        assert m, f"unexpected call {method} {url}"
        assert method == ("GET" if m[2] == "status" else "POST")
        if m[1] not in self.endpoints:
            self._error(url, 404)
        return getattr(self, "_" + m[2].replace("-", "_"))(url, m[1], m[3], body)

    # endpoints
    def _list(self):
        return {
            "endpoints": list(self.endpoints.values()),
            "pagination": {"nextCursor": None, "hasNextPage": False},
        }

    def _create(self, url, body):
        known = {"name", "type", "image", "disk", "flashboot", "scaling", "gpu", "workers",
                 "timeout"}  # fmt: skip
        assert set(body) <= known and body["type"] == "QUEUE" and body["image"]
        if self.no_flashboot and body["flashboot"] != "OFF":
            self._error(url, 409)
        ep = {"id": uuid.uuid4().hex[:8], "name": body["name"], "workers": {"initTimeout": None}}
        self._apply(ep, body)
        self.endpoints[ep["id"]] = ep
        return ep

    def _apply(self, ep, body):
        for k, v in body.items():
            if k == "workers":
                assert set(v) <= {"min", "max", "idleTimeout", "initTimeout"}
                assert v.get("min", 0) == 0, "the app asked RunPod to keep a GPU ready"
                ep[k] = {**ep.get(k, {}), **v}
            elif k == "gpu":
                ep[k] = {"allowedCudaVersions": [], "excludedTypes": [], **v}
            else:
                ep[k] = v

    # jobs
    def _run(self, url, ep, _, body):
        assert set(body) == {"input", "policy"}
        assert 5_000 <= body["policy"]["executionTimeout"] < body["policy"]["ttl"]
        assert len(json.dumps(body)) < 10_000_000
        self.bodies.append(body)
        jid = f"{uuid.uuid4()}-u1"
        fate = self.script.pop(0) if self.script else "ok"
        if self.endpoints[ep]["workers"]["max"] == 0:
            fate = "stuck"
        warm = any(j["state"] == "COMPLETED" for j in self.jobs.values())
        self.jobs[jid] = {"id": jid, "ep": ep, "sent": self.t, "fate": fate, "state": "IN_QUEUE",
                          "input": body["input"], "policy": body["policy"],
                          "delay": 1.0 if warm else self.QUEUE_S}  # fmt: skip
        return {"id": jid, "status": "IN_QUEUE"}

    def _status(self, url, ep, jid, _):
        job = self.jobs.get(jid)
        if job is None or job["fate"] == "lost":
            self._error(url, 404)
        self._advance(job)
        out = {"id": jid, "status": job["state"]}
        if job["state"] != "IN_QUEUE":
            out["delayTime"] = int(job["delay"] * 1000)
        out.update(job.get("result", {}))
        return out

    def _advance(self, job):
        if job["state"] not in ("IN_QUEUE", "IN_PROGRESS") or job["fate"] == "stuck":
            return
        if job["fate"] == "cancelled":
            job["state"] = "CANCELLED"
            return
        age = self.t - job["sent"]
        if age < job["delay"]:
            return
        job["state"] = "IN_PROGRESS"
        if job["fate"] == "zombie":
            return
        limit = job["policy"]["executionTimeout"] / 1000
        need = {"timeout": 1e9, "forever": 1e9}.get(job["fate"], self.WORK_S)
        if age - job["delay"] < min(limit, need):
            return
        if need > limit:
            job["state"], job["result"] = "TIMED_OUT", {"executionTime": int(limit * 1000)}
            return
        if self.worker_id is None:
            self.worker_id, self.booted = "w1", job["sent"] + job["delay"] - self.BOOT_S
        start = job["sent"] + job["delay"] - self.booted
        me = {"id": self.worker_id, "gpu": self.GPU, "up_before_s": start,
              "up_after_s": start + self.WORK_S}  # fmt: skip
        job["result"] = {"executionTime": int(self.WORK_S * 1000)}
        if job["fate"] in ("oom", "engine", "bad-input"):
            code = {"oom": "out-of-memory"}.get(job["fate"], job["fate"])
            job["state"] = "FAILED"
            job["result"] |= {"error": f"{code}: SomeError", "output": {"worker": me}}
        elif job["fate"] == "crash":
            job["state"] = "FAILED"
            job["result"]["error"] = json.dumps({"error_type": "x", "error_message": "boom"})
        else:
            garbled = job["fate"] == "garbled"
            reply = {"clips": [{"flac": "!!"}]} if garbled else self.worker(job["input"])
            job["state"], job["result"]["output"] = "COMPLETED", {**reply, "worker": me}

    def _cancel(self, url, ep, jid, _):
        job = self.jobs.get(jid) or self._error(url, 404)
        if job["state"] in ("IN_QUEUE", "IN_PROGRESS"):
            job["state"] = "CANCELLED"
        return {"id": jid, "status": "CANCELLED"}

    def _purge_queue(self, url, ep, _, __):
        waiting = [j for j in self.jobs.values() if j["state"] == "IN_QUEUE" and j["ep"] == ep]
        for j in waiting:
            j["state"] = "CANCELLED"
        return {"removed": len(waiting), "status": "completed"}

    # for the tests
    def alive(self) -> list[dict]:
        """Jobs that cost money now, or will."""
        return [j for j in self.jobs.values() if j["state"] in ("IN_QUEUE", "IN_PROGRESS")]

    def asked(self, method: str, part: str) -> int:
        return sum(m == method and part in u for m, u in self.calls)
