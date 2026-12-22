"""Chatterbox worker (MIT; output carries Resemble's inaudible Perth watermark).

Started by steno_dictation.tts.chatterbox; see engines/_worker.py.
ops:
  hello                                              -> {engine, device}
  synth items=[{text, ref_audio, out}], seed, variant  zero-shot clone of each reference
Chatterbox generates one line per call, so there is no batching.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _worker import claim_stdout, serve  # noqa: E402

PROTOCOL = claim_stdout()  # before heavy imports: they print, and spawn children

import soundfile as sf  # noqa: E402
import torch  # noqa: E402

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
_state: dict = {"variant": None, "model": None, "ref": None}


def _model(variant: str):
    if _state["variant"] != variant:
        _state.update(variant=None, model=None, ref=None)
        if variant == "turbo":
            from chatterbox.tts_turbo import ChatterboxTurboTTS as cls
        else:
            from chatterbox.tts import ChatterboxTTS as cls
        _state["model"] = cls.from_pretrained(device=DEVICE)
        _state["variant"] = variant
    return _state["model"]


def hello() -> dict:
    return {"engine": "chatterbox", "device": DEVICE}


def synth(items: list[dict], seed: int = 0, variant: str = "original") -> dict:
    model = _model(variant)
    t0 = time.perf_counter()
    audio_s = 0.0
    for i, it in enumerate(items):
        if _state["ref"] != it["ref_audio"]:
            model.prepare_conditionals(it["ref_audio"])
            _state["ref"] = it["ref_audio"]
        torch.manual_seed(seed + i)
        with torch.inference_mode():
            wav = model.generate(it["text"]).squeeze(0).cpu().numpy()
        sf.write(it["out"], wav, model.sr)
        audio_s += len(wav) / model.sr
    return {"seconds": time.perf_counter() - t0, "audio_seconds": audio_s}


if __name__ == "__main__":
    serve({"hello": hello, "synth": synth}, PROTOCOL)
