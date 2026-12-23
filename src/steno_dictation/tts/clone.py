"""Cloning engines that run as workers in isolated envs and speak with library voices.

Qwen3-TTS (Apache 2.0, default), Chatterbox (MIT, extra variety), and OmniVoice (personal
mode) clone a reference clip from ``steno_dictation.voicelib``. For Qwen and Chatterbox,
``speed`` time-compresses the reference, since ICL cloning copies its pace; OmniVoice has a
native speed. That is the coarse rate knob; the pacer fine-stretches the rest.
"""

import logging
import re
import shutil
import uuid

import numpy as np
import soundfile as sf

from steno_dictation._paths import CACHE_DIR
from steno_dictation.tts.base import LicenseClass, SpeedModel, SynthesisResult, Voice
from steno_dictation.tts.worker import ENGINE_RESTARTS, EngineWorker, call_retrying
from steno_dictation.voicelib import get_voice, library, reference_audio

log = logging.getLogger("steno.engine")

# Reference compression -> speech rate, mean of 4 court voices x 8 lines
# (`steno calibrate --curve-voices ...`, 2026-10-21; outputs/calibration/qwen3tts.json).
# Smooth and sub-linear, no jumps. 1.8 is extrapolated (slope ~0.73). Above ~1.6 is untested
# by ear, so it is the preferred max; 1.3 was judged "not garbled" (listening test, 2026-10-20).
QWEN_SPEED_MODEL = SpeedModel(
    curve=((0.8, 0.850), (1.0, 1.0), (1.2, 1.138), (1.4, 1.319), (1.6, 1.465), (1.8, 1.61)),
    preferred_max=1.6,
    min_speed=0.8,
    max_speed=1.8,
)
# Chatterbox: uncalibrated; assume the same shape until `steno calibrate --engine chatterbox`.
LINEAR_SPEED_MODEL = SpeedModel(
    curve=((0.7, 0.7), (1.0, 1.0), (1.3, 1.3), (1.6, 1.6), (1.8, 1.8)),
    preferred_max=1.5,
    max_speed=1.8,
)

# Free graphics memory on the whole card before the model loads (GB) -> Qwen lines at a time.
# Each row passed with 8 copies of a 53-word line (longer than any line in the real scripts) at
# an allocator cap 0.3 GB lower, the CUDA context's share (2026-11-03,
# docs/findings/2026-11-03-gpu-compatibility.md). A smaller batch only takes longer to generate
# (batch 1: 2-4x over a real passage, about 8x on long lines); the pacing step sets how fast
# the result plays, and the final WPM held at every batch size.
QWEN_BATCH_BY_FREE_GB = ((10.8, 8), (8.8, 6), (6.8, 4), (5.7, 2), (0.0, 1))
QWEN_MIN_FREE_GB = 4.8  # less than this, even one line runs out of memory


def qwen_batch(free_gb: float | None) -> int:
    """Lines at a time that fit; ``None`` (no reading) doesn't limit it."""
    if free_gb is None:
        return QWEN_BATCH_BY_FREE_GB[0][1]
    return next(size for need, size in QWEN_BATCH_BY_FREE_GB if free_gb >= need)


def qwen_batch_on_processor(free_ram_gb: float) -> int:
    """The same without an NVIDIA card, from the computer's free memory. On the processor the
    model runs in 32-bit numbers, twice the size of the card's 16-bit ones, so each row needs
    twice as much (worked out, not measured; the worker halves if it's still too many)."""
    return qwen_batch(free_ram_gb / 2)


COURT_CAST = {"Q": "prosecutor", "A": "witness", "THE COURT": "judge"}
COURT_SPARES = ("defense", "british_m", "irish_f", "southern_m", "australian_f", "newyork_m")


class CloneProvider:
    engine = ""
    license_class = LicenseClass.COMMERCIAL
    sample_rate = 24000
    speed_model = LINEAR_SPEED_MODEL
    default_cast = COURT_CAST
    spare_voices = COURT_SPARES

    def __init__(self, seed: int = 0):
        self.seed = seed
        self.restarts = ENGINE_RESTARTS  # 0: a failing engine isn't started again
        self._worker = EngineWorker(self.engine)

    @property
    def name(self) -> str:
        return self.engine

    def voices(self) -> list[Voice]:
        return [Voice(v.id, "en", v.gender) for v in library().values()]

    def natural_wpm(self, voice: str) -> float | None:
        return get_voice(voice).natural_wpm.get(self.name)

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> SynthesisResult:
        return self.synthesize_many([(text, voice, speed)])[0]

    def synthesize_many(self, requests: list[tuple[str, str, float]]) -> list[SynthesisResult]:
        if not requests:
            return []
        tmp = CACHE_DIR / "tmp" / f"{self.engine}-{uuid.uuid4().hex}"
        tmp.mkdir(parents=True)
        try:
            items = []
            for i, (text, voice_id, speed) in enumerate(requests):
                v = get_voice(voice_id)
                items.append(
                    {
                        "text": text,
                        "ref_audio": str(reference_audio(v, speed)),
                        "ref_text": v.ref_text,
                        "out": str(tmp / f"{i:05d}.wav"),
                    }
                )
            self._call_synth(items)
            out = []
            for it in items:
                audio, sr = sf.read(it["out"], dtype="float32")
                out.append(SynthesisResult(np.asarray(audio, np.float32), sr))
            return out
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _call_synth(self, items: list[dict]) -> None:
        call_retrying(self._worker, "synth", self.restarts, items=items, seed=self.seed)

    def unload(self) -> None:
        self._worker.close()


class Qwen3TTSProvider(CloneProvider):
    engine = "qwen3tts"
    speed_model = QWEN_SPEED_MODEL

    def __init__(self, seed: int = 0, batch: int = 8):
        super().__init__(seed)
        self.batch = batch
        self._fits: int | None = None  # lines at a time, read while the model isn't loaded

    def _call_synth(self, items: list[dict]) -> None:
        if self._fits is None:
            from steno_dictation.service.system import free_vram_gb

            free = free_vram_gb()
            if free is None:  # no NVIDIA card (or no reading of it): the processor
                import psutil

                free, kind = psutil.virtual_memory().available / 1024**3, "computer"
                self._fits = qwen_batch_on_processor(free)
            else:
                kind, self._fits = "graphics", qwen_batch(free)
            log.info("%s: %.1f GB of %s memory free, so up to %d line(s) at a time",
                     self.engine, free, kind, self._fits)  # fmt: skip
        sent = min(self.batch, self._fits)
        reply = call_retrying(self._worker, "synth", self.restarts, items=items,
                              seed=self.seed, batch=sent)  # fmt: skip
        used = reply.get("batch", sent) if reply else sent
        if used < sent:
            log.warning("%s: ran out of memory; retried at %d line(s) at a time",
                        self.engine, used)  # fmt: skip

    def unload(self) -> None:
        super().unload()
        self._fits = None  # the next start reads the card again

    def design_voice(self, description: str, text: str, out_path: str, seed: int = 0) -> None:
        """Create a new synthetic voice from a description (VoiceDesign 1.7B)."""
        self._worker.call(
            "design", items=[{"text": text, "instruct": description, "out": out_path}], seed=seed
        )


class ChatterboxProvider(CloneProvider):
    engine = "chatterbox"
    variant = "original"

    def _call_synth(self, items: list[dict]) -> None:
        call_retrying(self._worker, "synth", self.restarts, items=items, seed=self.seed,
                      variant=self.variant)  # fmt: skip


class ChatterboxTurboProvider(ChatterboxProvider):
    variant = "turbo"

    @property
    def name(self) -> str:
        return "chatterbox-turbo"


class OmniVoiceProvider(CloneProvider):
    """OmniVoice (k2-fsa; the default engine of the VoiceStudio app). Code Apache 2.0 but the
    weights are CC-BY-NC (Emilia training data), so personal mode only. Unlike the others it
    takes a per-utterance ``duration``, so the reference stays unmodified and speed is exact.
    """

    speed_model = SpeedModel(  # duration-driven, so speed is linear by construction
        curve=((0.7, 0.7), (1.0, 1.0), (1.3, 1.3), (1.6, 1.6)), preferred_max=1.4, max_speed=1.6
    )

    engine = "omnivoice"
    license_class = LicenseClass.PERSONAL

    def __init__(self, seed: int = 0, batch: int = 8, num_step: int = 32):
        super().__init__(seed)
        self.batch = batch
        self.num_step = num_step

    def synthesize_many(self, requests: list[tuple[str, str, float]]) -> list[SynthesisResult]:
        self._speeds = [s for _, _, s in requests]
        return super().synthesize_many([(t, v, 1.0) for t, v, _ in requests])

    def _call_synth(self, items: list[dict]) -> None:
        # Always pass our own duration: the model's estimator undercounts spellings
        # ("W-H-I-T-F-I-E-L-D" got ~2 s) and it then silently drops words to fit
        # (docs/findings/2026-10-21-omnivoice.md). Speed becomes duration / speed.
        for it, speed in zip(items, self._speeds, strict=True):
            it["duration"] = round(omnivoice_duration(it["text"]) / speed, 2)
        call_retrying(self._worker, "synth", self.restarts, items=items, seed=self.seed,
                      batch=self.batch, num_step=self.num_step)  # fmt: skip


OMNI_SYLLABLES_PER_S = 4.6  # its natural pace with the court voices (about 226 WPM speech-only)
OMNI_SECONDS_PER_SPELLED_LETTER = 0.12  # letters need gaps: W, H, I, ...
_SPELLED = re.compile(r"\b[A-Za-z](?:[-.,] ?[A-Za-z]\b)+")


def omnivoice_duration(text: str) -> float:
    """Speaking time at speed 1.0 from syllables (misaki G2P) plus spelled-letter gaps."""
    from steno_dictation.wordcount import count_words

    letters = sum(len(re.findall(r"[A-Za-z]", m.group())) for m in _SPELLED.finditer(text))
    syllables = max(1, count_words(text).syllables)
    return max(0.6, syllables / OMNI_SYLLABLES_PER_S + letters * OMNI_SECONDS_PER_SPELLED_LETTER)
