"""Kokoro-82M provider (Apache 2.0). Default engine: 24 kHz, US/UK English voices."""

import gc

import numpy as np

from steno_dictation.tts.base import LicenseClass, SynthesisResult, Voice

KOKORO_REPO = "hexgrad/Kokoro-82M"
KOKORO_SAMPLE_RATE = 24000

# English voices in Kokoro-82M v1.0. Prefix: a=American, b=British; f/m=female/male.
KOKORO_VOICES = (
    "af_heart af_alloy af_aoede af_bella af_jessica af_kore af_nicole af_nova af_river af_sarah "
    "af_sky am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck am_santa "
    "bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis"
).split()

_LANGUAGES = {"a": "en-US", "b": "en-GB"}
_GENDERS = {"f": "female", "m": "male"}


class KokoroProvider:
    name = "kokoro"
    license_class = LicenseClass.COMMERCIAL
    sample_rate = KOKORO_SAMPLE_RATE

    def __init__(self, device: str | None = None):
        self.device = device
        self._model = None
        self._pipelines: dict[str, object] = {}

    def voices(self) -> list[Voice]:
        return [Voice(v, _LANGUAGES[v[0]], _GENDERS[v[1]]) for v in KOKORO_VOICES]

    def _pipeline(self, lang_code: str):
        from kokoro import KModel, KPipeline

        if self._model is None:
            import torch

            device = self.device or ("cuda" if torch.cuda.is_available() else "cpu")
            self._model = KModel(repo_id=KOKORO_REPO).to(device).eval()
        if lang_code not in self._pipelines:
            self._pipelines[lang_code] = KPipeline(
                lang_code=lang_code, repo_id=KOKORO_REPO, model=self._model
            )
        return self._pipelines[lang_code]

    def synthesize(self, text: str, voice: str, speed: float = 1.0) -> SynthesisResult:
        if voice not in KOKORO_VOICES:
            raise ValueError(f"unknown Kokoro voice {voice!r}")
        pipeline = self._pipeline(voice[0])
        chunks, phonemes = [], []
        for r in pipeline(text, voice=voice, speed=speed):
            if r.audio is not None:
                chunks.append(r.audio.detach().cpu().numpy())
                phonemes.append(r.phonemes)
        audio = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, np.float32)
        return SynthesisResult(audio, KOKORO_SAMPLE_RATE, phonemes=" ".join(phonemes))

    def unload(self) -> None:
        """Free VRAM so the next model (LLM, ASR, ...) can load (spec §16)."""
        self._pipelines.clear()
        self._model = None
        gc.collect()
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:
            pass
