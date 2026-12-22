"""OmniVoice worker (k2-fsa; code Apache 2.0, weights CC-BY-NC = personal mode only).
Started by steno_dictation.tts.clone; see engines/_worker.py.

ops:
  hello                          -> {engine, device}
  synth  items=[{text, out, ref_audio?, ref_text?, instruct?, speed?, duration?}],
         seed, batch, num_step
         Clone each item's reference (ref_audio + ref_text), or design a voice from
         `instruct` ("male, middle-aged, low pitch, british accent"). `speed` is native
         (>1 faster); `duration` (seconds) overrides it. Writes each item's wav to `out`.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _worker import claim_stdout, serve  # noqa: E402

PROTOCOL = claim_stdout()  # before heavy imports: they print

import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from omnivoice import OmniVoice  # noqa: E402

REPO = "k2-fsa/OmniVoice"
DEVICE = "cuda:0" if torch.cuda.is_available() else "cpu"
_state: dict = {"model": None, "prompts": {}}


def _model() -> OmniVoice:
    if _state["model"] is None:
        dtype = torch.float16 if DEVICE.startswith("cuda") else torch.float32
        _state["model"] = OmniVoice.from_pretrained(REPO, device_map=DEVICE, dtype=dtype)
    return _state["model"]


def hello() -> dict:
    return {"engine": "omnivoice", "device": DEVICE}


def synth(items: list[dict], seed: int = 0, batch: int = 8, num_step: int = 32) -> dict:
    model = _model()
    prompts = _state["prompts"]
    for it in items:
        if it.get("ref_audio"):
            key = (it["ref_audio"], it.get("ref_text"))
            if key not in prompts:
                prompts[key] = model.create_voice_clone_prompt(
                    ref_audio=it["ref_audio"], ref_text=it.get("ref_text")
                )
    t0 = time.perf_counter()
    audio_s = 0.0
    # clone and design items can't share a batch call; keep the order within each group
    groups = [[it for it in items if it.get("ref_audio")],
              [it for it in items if not it.get("ref_audio")]]  # fmt: skip
    for group in groups:
        for start in range(0, len(group), batch):
            chunk = group[start : start + batch]
            torch.manual_seed(seed + start)
            kwargs = {
                "text": [it["text"] for it in chunk],
                "language": "English",
                "speed": [it.get("speed") for it in chunk],
                "duration": [it.get("duration") for it in chunk],
                "num_step": num_step,
            }
            if chunk[0].get("ref_audio"):
                kwargs["voice_clone_prompt"] = [
                    prompts[(it["ref_audio"], it.get("ref_text"))] for it in chunk
                ]
            else:
                kwargs["instruct"] = [it.get("instruct") for it in chunk]
            wavs = model.generate(**kwargs)
            for it, wav in zip(chunk, wavs, strict=True):
                sf.write(it["out"], wav, model.sampling_rate)
                audio_s += len(wav) / model.sampling_rate
    return {"seconds": time.perf_counter() - t0, "audio_seconds": audio_s}


if __name__ == "__main__":
    serve({"hello": hello, "synth": synth}, PROTOCOL)
