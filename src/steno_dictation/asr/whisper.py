"""faster-whisper ASR for validation (spec §6). CUDA first, CPU int8 fallback: when the model
can't load on the GPU, and when the GPU runs out of memory while transcribing (another program
can take graphics memory at any time)."""

import gc

import numpy as np
import soxr

WHISPER_SAMPLE_RATE = 16000


def import_whisper_model():
    """faster-whisper's ``WhisperModel``, without PyAV.

    faster-whisper imports PyAV at load time, but only uses it to decode audio files. PyAV's
    wheels bundle FFmpeg built with x264/x265 (GPL), which would put GPL code in the app's
    process. The app always passes arrays, so a stand-in ``av`` module takes its place, and
    PyAV isn't installed at all (``override-dependencies`` in pyproject.toml; 2026-11-01)."""
    import sys
    import types

    sys.modules.setdefault("av", types.ModuleType("av"))  # never used: we pass arrays
    from faster_whisper import WhisperModel

    return WhisperModel


class WhisperASR:
    def __init__(self, model: str = "base.en", device: str = "auto"):
        self.model_name = model
        self.device = device
        self._model = None
        self.backend: str | None = None

    def _load(self):
        WhisperModel = import_whisper_model()

        if self.device in ("auto", "cuda"):
            try:
                self._model = WhisperModel(self.model_name, device="cuda", compute_type="float16")
                self.backend = "cuda"
                return
            except Exception:
                if self.device == "cuda":
                    raise
        self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        self.backend = "cpu"

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> str:
        # Arrays, not paths: faster-whisper's file decoder breaks on PyAV >= 17.
        if self._model is None:
            self._load()
        x = audio.astype(np.float32)
        if sample_rate != WHISPER_SAMPLE_RATE:
            x = soxr.resample(x, sample_rate, WHISPER_SAMPLE_RATE).astype(np.float32)
        segments, _ = self._model.transcribe(x, language="en", beam_size=1)
        return " ".join(s.text.strip() for s in segments)

    def transcribe_words(
        self, audio: np.ndarray, sample_rate: int
    ) -> list[tuple[float, float, str]]:
        """Word-level (start_s, end_s, word) for rolling-window validation."""
        if self._model is None:
            self._load()
        x = audio.astype(np.float32)
        if sample_rate != WHISPER_SAMPLE_RATE:
            x = soxr.resample(x, sample_rate, WHISPER_SAMPLE_RATE).astype(np.float32)
        try:
            return self._words(x)
        except RuntimeError as e:  # ctranslate2 reports CUDA failures as RuntimeError
            if self.backend != "cuda" or self.device == "cuda" or not _gpu_trouble(e):
                raise
            self.unload()
            self.device = "cpu"  # retry once on the processor
            self._load()
            return self._words(x)

    def _words(self, x: np.ndarray) -> list[tuple[float, float, str]]:
        segments, _ = self._model.transcribe(x, language="en", beam_size=1, word_timestamps=True)
        return [(w.start, w.end, w.word.strip()) for s in segments for w in (s.words or [])]

    def unload(self) -> None:
        self._model = None
        gc.collect()


def _gpu_trouble(e: Exception) -> bool:
    text = str(e).lower()
    return any(w in text for w in ("out of memory", "cuda", "cublas", "cudnn"))
