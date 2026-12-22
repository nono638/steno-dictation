"""TTS engine plugin contract (spec §7)."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

import numpy as np

from steno_dictation.audio.vad import SpeechSegments


class LicenseClass(StrEnum):
    """Most permissive use an engine's license allows. Drives license-mode filtering."""

    PERSONAL = "personal"  # non-commercial / GPL-encumbered: personal mode only
    FREE_DISTRIBUTION = "free-distribution"
    COMMERCIAL = "commercial"


@dataclass(frozen=True)
class Voice:
    id: str
    language: str  # e.g. "en-US", "en-GB"
    gender: str | None = None


@dataclass(frozen=True)
class SynthesisResult:
    audio: np.ndarray  # mono float32, range [-1, 1]
    sample_rate: int
    phonemes: str | None = None  # what the engine actually spoke, when it exposes it
    # where the speech is, when the engine's side measured it already (a rented GPU)
    speech: SpeechSegments | None = None


@dataclass(frozen=True)
class SpeedModel:
    """How an engine's coarse ``speed`` maps to speech rate, measured, never assumed linear.

    ``curve``: (speed, rate relative to speed 1.0) points, interpolated.
    ``preferred_max``: above this, intelligibility drops; used only when stretch can't cover it.
    ``jump``: an open interval where the rate steps abruptly; coarse speed never lands inside.
    ``min_speed`` / ``max_speed``: usable range (``PacingConfig`` can narrow it).
    """

    curve: tuple[tuple[float, float], ...]
    preferred_max: float
    jump: tuple[float, float] | None = None
    min_speed: float = 0.8
    max_speed: float = 1.5


@runtime_checkable
class TTSProvider(Protocol):
    """Optional extras that the pacer uses when present:
    ``speed_model`` (SpeedModel), ``default_cast`` (speaker -> voice), ``spare_voices``,
    ``natural_wpm(voice) -> float | None`` (speech-only WPM at speed 1.0, lets pass 1 start
    near the right speed), ``synthesize_many(requests)`` (batched synthesis), ``unload()``."""

    name: str
    license_class: LicenseClass

    def voices(self) -> list[Voice]: ...

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> SynthesisResult:
        """Synthesize one utterance. ``speed`` is the engine-native coarse rate control."""
        ...
