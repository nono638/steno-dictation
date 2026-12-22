"""What a rented RunPod GPU runs: RunPod's Serverless SDK calls ``handle`` once per job.

The client is ``steno_dictation/service/rental.py`` (``tts/remote.py``, ``asr/remote.py``).
Job input -> output (all JSON):

  {"op": "synth", "items": [{"text", "voice", "speed"}], "seed", "batch"}
      -> {"clips": [{"flac": base64, "speech": [[start_s, end_s], ...]}], "batch"}
         Qwen3-TTS with the app's library voices (baked into the image), by the same
         ``engines/qwen3tts/worker.py`` the app uses on its own computer. ``speech`` is Silero's
         reading of the clip, so a computer without PyTorch can trim it.
  {"op": "asr", "flac": base64 (16 kHz mono)}
      -> {"words": [[start_s, end_s, word], ...], "backend"}

Every reply also has ``worker``: {id, gpu, up_before_s, up_after_s}, which the app counts the
cost from (RunPod bills the start-up too, and its status only reports the job itself).

Errors come back as ``{"error": "<code>: <exception type>"}``: ``out-of-memory``, ``engine``
(both with ``refresh_worker``, so RunPod starts the next job on a clean worker), or
``bad-input``. Nothing here logs the script or the audio, and no key is needed or wanted.

The folder layout in the image is the repository's (Dockerfile), so this file also runs from a
checkout (tests/test_runpod_worker.py, with stand-ins for the GPU libraries).
"""

import base64
import io
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

BOOTED = time.monotonic()
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "engines" / "qwen3tts"), str(ROOT / "src")]
# The SDK logs every job's input and output at its default level (DEBUG): the script's words
# and the audio would sit in RunPod's logs.
os.environ.setdefault("RUNPOD_DEBUG_LEVEL", "WARN")

import runpod  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402
import worker as qwen  # noqa: E402 - engines/qwen3tts/worker.py

from steno_dictation.asr.whisper import WHISPER_SAMPLE_RATE, WhisperASR  # noqa: E402
from steno_dictation.audio.vad import detect_speech  # noqa: E402
from steno_dictation.voicelib import get_voice, reference_audio  # noqa: E402

MAX_ITEMS = 64
MAX_REPLY = 9_500_000  # characters of audio: RunPod's documented limit for /run is 10 MB
_whisper = WhisperASR("base.en")


class BadInput(ValueError):
    pass


def synth(items=None, seed: int = 0, batch: int = 8, **_) -> dict:
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        raise BadInput("items")
    with tempfile.TemporaryDirectory() as tmp:
        work = []
        for i, it in enumerate(items):
            try:
                voice = get_voice(it["voice"])
                ref = reference_audio(voice, float(it.get("speed", 1.0)))
                work.append({"text": str(it["text"]), "ref_audio": str(ref),
                             "ref_text": voice.ref_text, "out": f"{tmp}/{i:05d}.wav"})  # fmt: skip
            except (KeyError, TypeError, ValueError) as e:
                raise BadInput("items") from e
        used = qwen.synth(items=work, seed=int(seed), batch=max(1, int(batch)))["batch"]
        clips, size = [], 0
        for it in work:
            audio, sr = sf.read(it["out"], dtype="float32")
            buf = io.BytesIO()
            sf.write(buf, audio, sr, format="FLAC", subtype="PCM_16")
            flac = base64.b64encode(buf.getvalue()).decode("ascii")
            size += len(flac)
            speech = [[round(s, 4), round(e, 4)] for s, e in detect_speech(audio, sr).segments]
            clips.append({"flac": flac, "speech": speech})
    if size > MAX_REPLY:
        raise BadInput("too much audio for one reply")
    return {"clips": clips, "batch": used}


def asr(flac: str = "", **_) -> dict:
    try:
        audio, sr = sf.read(io.BytesIO(base64.b64decode(flac, validate=True)), dtype="float32")
    except (ValueError, TypeError, RuntimeError) as e:
        raise BadInput("flac") from e
    if sr != WHISPER_SAMPLE_RATE or audio.ndim != 1:
        raise BadInput("flac")
    words = _whisper.transcribe_words(audio, sr)
    return {"words": [[round(float(s), 3), round(float(e), 3), w] for s, e, w in words],
            "backend": _whisper.backend}  # fmt: skip


OPS = {"synth": synth, "asr": asr}


def _gpu() -> str:
    try:
        return str(torch.cuda.get_device_name(0))
    except Exception:  # noqa: BLE001 - only used to look up its price
        return ""


def handle(job: dict) -> dict:
    me = {"id": os.environ.get("RUNPOD_POD_ID", ""), "gpu": _gpu(),
          "up_before_s": round(time.monotonic() - BOOTED, 1)}  # fmt: skip
    try:
        payload = dict(job.get("input") or {})
        op = OPS.get(payload.pop("op", None))
        if op is None:
            raise BadInput("op")
        out = op(**payload)
    except BadInput as e:
        out = {"error": f"bad-input: {e}"}
    except Exception as e:  # noqa: BLE001 - the app decides what to do by the code
        traceback.print_exc()
        low = str(e).lower()
        memory = isinstance(e, torch.cuda.OutOfMemoryError) or "out of memory" in low
        code = "out-of-memory" if memory else "engine"
        out = {"error": f"{code}: {type(e).__name__}", "refresh_worker": True}
    out["worker"] = {**me, "up_after_s": round(time.monotonic() - BOOTED, 1)}
    return out


if __name__ == "__main__":
    # The model by its folder in the image, not its name: with a name, transformers 4.57 asks
    # Hugging Face about it even when told to stay offline, and the worker crashes
    # (first real run, 2026-12-22).
    from huggingface_hub import snapshot_download

    qwen.REPOS["base"] = snapshot_download(qwen.REPOS["base"], local_files_only=True)
    qwen._model("base")  # before the first job, as RunPod recommends
    runpod.serverless.start({"handler": handle})
