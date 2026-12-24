"""The real engine worker files talking to the real clients (2026-11-07), with stand-ins only for
the libraries that need a graphics card (tests/engine_stubs). Every other worker test fakes one
side of this protocol, so a new option in tts/clone.py that a worker doesn't take would first
fail on a user's run. OmniVoice is left out: it's development-only."""

import json
import shutil
import sys
from pathlib import Path

import pytest
import soundfile as sf

import steno_dictation.tts.clone as clone
import steno_dictation.tts.worker as worker_mod
from steno_dictation.service import system

STUBS = Path(__file__).with_name("engine_stubs")
REAL_ENGINES = worker_mod.ENGINES_DIR
ITEM = ("Where were you that night?", "prosecutor", 1.0)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """The real worker files in a temporary engines folder, run by this Python with the stubs
    first on its path. (A copy: tests/conftest.py stops anything from the real folder.)"""
    engines = tmp_path / "engines"
    engines.mkdir()
    shutil.copy(REAL_ENGINES / "_worker.py", engines)
    for name in ("qwen3tts", "chatterbox", "imagegen"):
        (engines / name).mkdir()
        shutil.copy(REAL_ENGINES / name / "worker.py", engines / name)
    seen = tmp_path / "seen.jsonl"
    monkeypatch.setattr(worker_mod, "ENGINES_DIR", engines)
    monkeypatch.setattr(worker_mod, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(worker_mod, "engine_python", lambda name: Path(sys.executable))
    monkeypatch.setattr(clone, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(system, "free_vram_gb", lambda index=0: 24.0)
    monkeypatch.setenv("PYTHONPATH", str(STUBS))
    monkeypatch.setenv("STUB_SEEN", str(seen))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-never-reach-a-worker")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "should-never-reach-a-worker")
    monkeypatch.delenv("STUB_OOM_ABOVE", raising=False)

    def calls() -> list[dict]:
        return [json.loads(x) for x in seen.read_text(encoding="utf-8").splitlines()]

    return calls


def _speak(provider, requests=(ITEM,)):
    try:
        return provider.synthesize_many(list(requests))
    finally:
        provider.unload()


def test_qwen_provider_and_worker_agree(engine):
    lines = [ITEM, ("Yes, I was at home.", "witness", 1.0)]
    results = _speak(clone.Qwen3TTSProvider(seed=7), lines)
    assert [r.sample_rate for r in results] == [24000, 24000]
    assert all(len(r.audio) > 0 for r in results)
    (call,) = [c for c in engine() if c["op"] == "generate_voice_clone"]
    assert call["text"] == ["Where were you that night?", "Yes, I was at home."]
    assert call["language"] == ["English", "English"]


def test_a_downloaded_model_is_loaded_from_its_folder_offline(engine, monkeypatch):
    """An installed copy runs the engine offline once its model is there (tts/worker.py), and
    transformers refuses a model's name then (the stub does too): 2026-12-24."""
    monkeypatch.setattr(worker_mod, "_offline", lambda engine: {"HF_HUB_OFFLINE": "1"})
    (result,) = _speak(clone.Qwen3TTSProvider())
    assert len(result.audio) > 0


def test_a_worker_gets_no_credentials(engine):
    """The real process's real environment, not just what _worker_env returns."""
    _speak(clone.Qwen3TTSProvider())
    env = next(c for c in engine() if c["op"] == "started")["env"]
    assert "ANTHROPIC_API_KEY" not in env and "SOME_SERVICE_TOKEN" not in env
    assert "PYTHONUNBUFFERED" in env


def test_out_of_memory_halves_the_batch_and_the_client_hears(engine, monkeypatch, caplog):
    monkeypatch.setenv("STUB_OOM_ABOVE", "2")
    with caplog.at_level("WARNING", logger="steno.engine"):
        results = _speak(clone.Qwen3TTSProvider(), [ITEM] * 5)
    assert len(results) == 5  # every line, in spite of the retries
    sizes = [len(c["text"]) for c in engine() if c["op"] == "generate_voice_clone"]
    assert sizes == [2, 2, 1]  # 8 → (out of memory: never recorded) → 4 → 2
    assert "ran out of memory; retried at 2" in caplog.text


@pytest.mark.parametrize("said", [
    "[enforce fail at alloc_cpu.cpp:121] DefaultCPUAllocator: not enough memory: you tried to "
    "allocate 2147483648 bytes.",
    "The paging file is too small for this operation to complete. (os error 1455)",
])  # fmt: skip
def test_the_computers_own_memory_running_out_halves_the_batch_too(engine, monkeypatch, said):
    """2026-12-23: without an NVIDIA card the message has no "out of memory" in it."""
    monkeypatch.setenv("STUB_OOM_ABOVE", "2")
    monkeypatch.setenv("STUB_OOM_TEXT", said)
    assert len(_speak(clone.Qwen3TTSProvider(), [ITEM] * 5)) == 5
    sizes = [len(c["text"]) for c in engine() if c["op"] == "generate_voice_clone"]
    assert sizes == [2, 2, 1]


def test_qwen_voice_design_and_worker_agree(engine, tmp_path):
    provider = clone.Qwen3TTSProvider()
    out = tmp_path / "designed.wav"
    try:
        provider.design_voice("a calm older judge", "Please be seated.", str(out), seed=3)
    finally:
        provider.unload()
    assert sf.info(str(out)).frames > 0
    (call,) = [c for c in engine() if c["op"] == "generate_voice_design"]
    assert call["instruct"] == ["a calm older judge"] and call["text"] == ["Please be seated."]


@pytest.mark.parametrize("cls, variant", [(clone.ChatterboxProvider, "original"),
                                          (clone.ChatterboxTurboProvider, "turbo")])  # fmt: skip
def test_chatterbox_provider_and_worker_agree(engine, cls, variant):
    (result,) = _speak(cls(seed=1))
    assert result.sample_rate == 24000 and len(result.audio) > 0
    (call,) = [c for c in engine() if c["op"] == "chatterbox_generate"]
    assert call["text"] == ITEM[0] and call["variant"] == variant


def test_image_provider_and_worker_agree(engine, tmp_path):
    from steno_dictation.imagegen import ImageGenerator

    out = tmp_path / "picture.png"
    images = ImageGenerator()
    try:
        assert images.prepare(["a courtroom", "a courtroom"])["count"] == 1
        reply = images.generate([{"prompt": "a courtroom", "out": str(out), "width": 640,
                                  "height": 360, "seed": 5}], steps=4)  # fmt: skip
    finally:
        images.unload()
    assert reply["count"] == 1 and out.read_bytes() == b"PNG"
    assert not list(tmp_path.glob(".picture*"))  # the temporary file became the picture
    call = next(c for c in engine() if c["op"] == "draw")
    assert (call["width"], call["height"], call["steps"]) == (640, 360, 4)
    # the low-memory path that lets small cards draw: the text encoder never meets the transformer
    assert next(c for c in engine() if c["op"] == "offload")["type"] == "block_level"
