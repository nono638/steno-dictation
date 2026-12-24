"""Qwen3-TTS worker (Apache 2.0). Started by steno_dictation.tts.qwen3tts; see engines/_worker.py.

ops:
  hello                          -> {engine, device}
  synth  items=[{text, ref_audio, ref_text, out, language?}], seed, batch
         Base 1.7B ICL clone of each reference; writes each item's wav to `out`
  design items=[{text, instruct, out, language?}], seed
         VoiceDesign 1.7B: create a new voice from a description
Only one model is resident at a time; switching ops swaps them.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _worker import claim_stdout, render_in_batches, serve  # noqa: E402

PROTOCOL = claim_stdout()  # before heavy imports: they print, and spawn children

import gc  # noqa: E402
import os  # noqa: E402

import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from qwen_tts import Qwen3TTSModel  # noqa: E402

REPOS = {
    "base": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
    "design": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
}
DEVICE = "cuda:0" if torch.cuda.is_available() else "cpu"
_state: dict = {"kind": None, "model": None, "prompts": {}, "batch_limit": None}


def _out_of_memory(e: Exception) -> bool:
    """Of the graphics card, or of the computer when it runs on the processor: PyTorch says
    "DefaultCPUAllocator: not enough memory", Windows "The paging file is too small" (1455)."""
    said = str(e).lower()
    return isinstance(e, (torch.cuda.OutOfMemoryError, MemoryError)) or any(
        s in said for s in ("out of memory", "not enough memory", "paging file is too small")
    )


def _free_memory() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def _where(kind: str) -> str:
    """What to load: the model's name, or the folder it was downloaded to when the app says to
    stay offline (tts/worker.py ``_offline``). Offline, transformers refuses to load a tokenizer
    by name: it asks Hugging Face about it first (2026-12-24)."""
    repo = REPOS[kind]
    if os.environ.get("HF_HUB_OFFLINE") != "1" or os.path.isdir(repo):  # (handler.py: a folder)
        return repo
    from huggingface_hub import snapshot_download

    return snapshot_download(repo, local_files_only=True)


def _model(kind: str) -> Qwen3TTSModel:
    if _state["kind"] != kind:
        _state.update(kind=None, model=None, prompts={})
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        dtype = torch.bfloat16 if DEVICE.startswith("cuda") else torch.float32
        _state["model"] = Qwen3TTSModel.from_pretrained(
            _where(kind), device_map=DEVICE, dtype=dtype
        )
        _state["kind"] = kind
    return _state["model"]


def hello() -> dict:
    return {"engine": "qwen3tts", "device": DEVICE}


def synth(items: list[dict], seed: int = 0, batch: int = 8) -> dict:
    model = _model("base")
    prompts = _state["prompts"]
    for it in items:
        key = (it["ref_audio"], it["ref_text"])
        if key not in prompts:
            prompts[key] = model.create_voice_clone_prompt(
                ref_audio=it["ref_audio"], ref_text=it["ref_text"]
            )[0]
    t0 = time.perf_counter()
    audio_s = 0.0

    def render(chunk: list[dict], start: int) -> None:
        nonlocal audio_s
        torch.manual_seed(seed + start)
        wavs, sr = model.generate_voice_clone(
            text=[it["text"] for it in chunk],
            language=[it.get("language", "English") for it in chunk],
            voice_clone_prompt=[prompts[(it["ref_audio"], it["ref_text"])] for it in chunk],
        )
        for it, wav in zip(chunk, wavs, strict=True):
            sf.write(it["out"], wav, sr)
            audio_s += len(wav) / sr

    # a size that ran out of memory earlier stays smaller for the rest of this worker's life
    size = min(batch, _state["batch_limit"] or batch)
    used = render_in_batches(items, size, render, _out_of_memory, _free_memory)
    if used < size:
        _state["batch_limit"] = used
    return {"seconds": time.perf_counter() - t0, "audio_seconds": audio_s, "batch": used}


def design(items: list[dict], seed: int = 0) -> dict:
    model = _model("design")
    torch.manual_seed(seed)
    wavs, sr = model.generate_voice_design(
        text=[it["text"] for it in items],
        instruct=[it["instruct"] for it in items],
        language=[it.get("language", "English") for it in items],
    )
    for it, wav in zip(items, wavs, strict=True):
        sf.write(it["out"], wav, sr)
    return {}


if __name__ == "__main__":
    serve({"hello": hello, "synth": synth, "design": design}, PROTOCOL)
