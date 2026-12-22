"""The program in the rented GPU's image (engines/runpod), run for real with stand-ins only for
the GPU libraries and RunPod's SDK (tests/engine_stubs), from exactly the files the Dockerfile
copies. The image itself isn't built here (that takes Docker): the workflow that publishes it
starts it first."""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from steno_dictation.asr import remote as asr_remote
from steno_dictation.service import runpod
from steno_dictation.tts import remote as tts_remote

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engines" / "runpod"
STUBS = Path(__file__).with_name("engine_stubs")


@pytest.fixture
def image(tmp_path):
    """The image's /app folder, made by following the Dockerfile's COPY lines."""
    app = tmp_path / "app"
    for line in (ENGINE / "Dockerfile").read_text(encoding="utf-8").splitlines():
        if not line.startswith("COPY ") or "--from" in line:
            continue
        *sources, dest = line.split()[1:]
        for src in sources:
            if src.endswith("/"):
                shutil.copytree(ROOT / src, app / dest, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__"))  # fmt: skip
            else:
                (app / dest).mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / src, app / dest)
    return app


def serve(app: Path, tmp_path: Path, payloads: list, **env) -> list[dict]:
    """What RunPod would send back for each payload, after its SDK handled the reply."""
    jobs, done = tmp_path / "jobs.json", tmp_path / "done.json"
    jobs.write_text(json.dumps([{"id": f"j{i}", "input": p} for i, p in enumerate(payloads)]))
    full = {k: v for k, v in os.environ.items() if not k.startswith(("HF_", "STENO_", "RUNPOD"))}
    full |= {"PYTHONPATH": str(STUBS), "STUB_SEEN": str(tmp_path / "seen.jsonl"),
             "STUB_JOBS": str(jobs), "STUB_DONE": str(done), "RUNPOD_POD_ID": "pod1",
             "HF_HUB_OFFLINE": "1",  # as in the Dockerfile
             **env}  # fmt: skip
    r = subprocess.run([sys.executable, "-u", "engines/runpod/handler.py"], cwd=app, env=full,
                       capture_output=True, text=True, timeout=120)  # fmt: skip
    assert r.returncode == 0, r.stderr
    out = json.loads(done.read_text())
    for o in out:
        o["log"] = r.stdout + r.stderr
    return out


LINES = {"op": "synth", "seed": 3, "batch": 8,
         "items": [{"text": "Where were you?", "voice": "prosecutor", "speed": 1.2},
                   {"text": "At home.", "voice": "witness", "speed": 1.0}]}  # fmt: skip


def test_the_worker_and_the_app_agree_on_lines(image, tmp_path):
    (out,) = serve(image, tmp_path, [LINES])
    tts_remote._check(2, out["output"])
    clip = tts_remote._clip(out["output"]["clips"][0])
    assert clip.sample_rate == 24000 and len(clip.audio) == 12000 and clip.speech.segments
    me = out["output"]["worker"]
    assert me["id"] == "pod1" and runpod.price_of(me["gpu"]) == 0.58
    assert 0 <= me["up_before_s"] <= me["up_after_s"]
    seen = [json.loads(x) for x in (tmp_path / "seen.jsonl").read_text().splitlines()]
    (call,) = [c for c in seen if c["op"] == "generate_voice_clone"]
    assert call["text"] == ["Where were you?", "At home."]
    assert "Where were you" not in out["log"]  # RunPod keeps the worker's log


def test_the_worker_and_the_app_agree_on_the_pace_check(image, tmp_path):
    buf = io.BytesIO()
    sf.write(buf, np.zeros(16000), 16000, format="FLAC", subtype="PCM_16")
    flac = base64.b64encode(buf.getvalue()).decode()
    (out,) = serve(image, tmp_path, [{"op": "asr", "flac": flac}])
    assert asr_remote._words(out["output"]) == [(0.5, 0.9, "hello")]


def test_mistakes_are_refused_and_the_worker_goes_on(image, tmp_path):
    bad = [{"op": "nope"}, {"op": "synth", "items": []}, {"op": "asr", "flac": "!"},
           {**LINES, "items": [{"text": "x", "voice": "nobody"}]}]  # fmt: skip
    *errors, good = serve(image, tmp_path, [*bad, LINES])
    for e in errors:
        assert e["error"].startswith("bad-input") and "stopPod" not in e
        assert e["output"]["worker"]["id"] == "pod1"
    assert "error" not in good


def test_out_of_memory_is_named_and_asks_for_a_fresh_worker(image, tmp_path):
    (halved,) = serve(image, tmp_path, [LINES], STUB_OOM_ABOVE="1")
    assert halved["output"]["batch"] == 1  # the engine's own halving works here too
    (out,) = serve(image, tmp_path, [LINES], STUB_OOM_ABOVE="-1")
    assert out["error"].startswith("out-of-memory") and out["stopPod"]


def test_the_image_uses_the_same_engine_versions_as_the_app():
    mine = tomllib.loads((ENGINE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    app = ROOT / "engines" / "qwen3tts" / "pyproject.toml"
    local = tomllib.loads(app.read_text(encoding="utf-8"))["project"]
    pinned = {d for d in local["dependencies"] if "==" in d}
    assert pinned and pinned <= set(mine["dependencies"])


def test_the_image_has_nothing_on_the_forbidden_list():
    from test_release import FORBIDDEN

    lock = tomllib.loads((ENGINE / "uv.lock").read_text(encoding="utf-8"))
    names = {p["name"] for p in lock["package"]}
    assert {"torch", "runpod", "faster-whisper", "qwen-tts"} <= names
    assert not names & FORBIDDEN, names & FORBIDDEN


def test_runpods_sdk_is_told_not_to_log_what_is_said():
    """At its default level it logs every job's input and output."""
    docker = (ENGINE / "Dockerfile").read_text(encoding="utf-8")
    assert "RUNPOD_DEBUG_LEVEL=WARN" in docker
    code = "\n".join(x for x in docker.splitlines() if not x.startswith("#"))
    assert not re.search(r"(?i)api_key|secret|token", code)


def test_the_workflow_publishes_the_name_the_app_asks_for():
    flow = (ROOT / ".github" / "workflows" / "worker-image.yml").read_text(encoding="utf-8")
    assert "/steno-worker:$version-$build" in flow and "engines/runpod/Dockerfile" in flow
    assert "packages: write" in flow
    # the first published image couldn't start: now it has to do a job before it's published
    assert "push: true" not in flow
    assert flow.index("--test_input") < flow.index('docker push "$REF"')
    code = (ROOT / "src/steno_dictation/service/runpod.py").read_text(encoding="utf-8")
    assert re.findall(r"(?m)^IMAGE_BUILD = ([0-9]+)$", code) == [str(runpod.IMAGE_BUILD)]
    if runpod.IMAGE:
        assert runpod.image_ref().endswith(f"-{runpod.IMAGE_BUILD}")
        assert re.fullmatch(r"ghcr\.io/[a-z0-9-]+/steno-worker", runpod.IMAGE)
