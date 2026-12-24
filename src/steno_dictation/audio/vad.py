"""Speech/silence measurement with Silero VAD (spec §8: trim silence before measuring)."""

import io
from dataclasses import dataclass
from functools import cache
from importlib import resources

import numpy as np
import soxr

VAD_SAMPLE_RATE = 16000


@dataclass(frozen=True)
class SpeechSegments:
    segments: list[tuple[float, float]]  # (start_s, end_s)
    total_s: float  # full clip length

    @property
    def speech_s(self) -> float:
        """Speech-only duration: sum of voiced segments (pauses removed)."""
        return sum(e - s for s, e in self.segments)

    @property
    def trimmed_s(self) -> float:
        """First speech onset to last offset (leading/trailing silence removed)."""
        if not self.segments:
            return 0.0
        return self.segments[-1][1] - self.segments[0][0]


@cache
def _model():
    """Silero's own model, as ``load_silero_vad()`` loads it, but from bytes: ``torch.jit.load``
    can't open a path with letters outside English (a Windows user named José), and the
    installed app is in the user's folder (2026-12-24)."""
    packaged = resources.files("silero_vad") / "data" / "silero_vad.jit"
    if not packaged.is_file():  # a Silero that keeps it somewhere else
        from silero_vad import load_silero_vad

        return load_silero_vad()
    import torch

    model = torch.jit.load(io.BytesIO(packaged.read_bytes()), map_location=torch.device("cpu"))
    model.eval()
    return model


def detect_speech(
    audio: np.ndarray, sample_rate: int, min_silence_ms: int = 100, speech_pad_ms: int = 0
) -> SpeechSegments:
    """Pauses shorter than ``min_silence_ms`` are counted as speech (they're articulation, not
    pacing). Padding defaults to 0 so durations aren't inflated."""
    import torch
    from silero_vad import get_speech_timestamps

    x = audio.astype(np.float32)
    if sample_rate != VAD_SAMPLE_RATE:
        x = soxr.resample(x, sample_rate, VAD_SAMPLE_RATE).astype(np.float32)
    stamps = get_speech_timestamps(
        torch.from_numpy(x),
        _model(),
        sampling_rate=VAD_SAMPLE_RATE,
        min_silence_duration_ms=min_silence_ms,
        speech_pad_ms=speech_pad_ms,
    )
    segs = [(s["start"] / VAD_SAMPLE_RATE, s["end"] / VAD_SAMPLE_RATE) for s in stamps]
    return SpeechSegments(segments=segs, total_s=len(audio) / sample_rate)
