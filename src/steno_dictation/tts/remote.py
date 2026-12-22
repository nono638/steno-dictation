"""Qwen3-TTS on a rented RunPod GPU, behind the same provider as on this computer: the pacer
can't tell the difference. ``RemoteWorker`` answers the calls a local ``EngineWorker`` would
(``call``, ``close``); ``service.rental`` sends them, retries them, and counts their cost.

Only the line's text, the voice's name, and its speed are sent: the voices are in the worker's
image (``engines/runpod``), which reads and time-compresses the same reference clips."""

import base64
import io
from functools import partial

import soundfile as sf

from steno_dictation.audio.vad import SpeechSegments
from steno_dictation.tts.base import SynthesisResult
from steno_dictation.tts.clone import Qwen3TTSProvider
from steno_dictation.voicelib import get_voice

# One job's audio comes back inside RunPod's 10 MB reply limit: 1,200 characters is under two
# minutes of speech, about 4 MB as FLAC in base64 even in the worst case.
MAX_LINES = 16
MAX_CHARS = 1200


def chunks(requests: list, max_lines: int = MAX_LINES, max_chars: int = MAX_CHARS) -> list[list]:
    """``requests`` in order, split so each job's reply stays small."""
    out: list[list] = []
    size = 0
    for r in requests:
        if not out or len(out[-1]) >= max_lines or size + len(r[0]) > max_chars:
            out.append([])
            size = 0
        out[-1].append(r)
        size += len(r[0])
    return out


def _clip(c: dict) -> SynthesisResult:
    audio, sr = sf.read(io.BytesIO(base64.b64decode(c["flac"])), dtype="float32")
    if audio.ndim != 1:
        raise ValueError("not mono")
    speech = SpeechSegments([(float(s), float(e)) for s, e in c["speech"]], len(audio) / sr)
    return SynthesisResult(audio, sr, speech=speech)


def _check(n: int, reply: dict) -> None:
    """Raises on a garbled reply, which is then asked for again."""
    if len([_clip(c) for c in reply["clips"]]) != n:
        raise ValueError("clips missing")


class RemoteWorker:
    """The rented GPU as an engine worker."""

    engine = "qwen3tts"

    def __init__(self, rental):
        self._rental = rental

    def call(self, op: str, check=None, **kwargs) -> dict:
        return self._rental.call({"op": op, **kwargs}, check=check)

    def close(self) -> None:
        """Nothing to stop here: RunPod turns the GPU off after its idle time, and the run's
        end cancels whatever is left (``Rental.close``)."""


class RemoteQwen3TTSProvider(Qwen3TTSProvider):
    def __init__(self, rental, seed: int = 0):
        super().__init__(seed)
        self._worker = RemoteWorker(rental)

    def synthesize_many(self, requests: list[tuple[str, str, float]]) -> list[SynthesisResult]:
        out: list[SynthesisResult] = []
        for part in chunks(requests):
            for _, voice, _ in part:
                get_voice(voice)  # an unknown voice fails here, before anything is paid for
            items = [{"text": t, "voice": v, "speed": round(float(s), 3)} for t, v, s in part]
            check = partial(_check, len(items))
            reply = self._worker.call("synth", check=check, items=items, seed=self.seed,
                                      batch=self.batch)  # fmt: skip
            out += [_clip(c) for c in reply["clips"]]
        return out
