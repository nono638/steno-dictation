"""The pace check's speech recognition on a rented RunPod GPU: ``WhisperASR``'s interface, with
Whisper running there (``engines/runpod/handler.py``). The recording is sent in pieces that fit
RunPod's 10 MB request limit, cut where it's quietest so no word is split."""

import base64
import io

import numpy as np
import soundfile as sf
import soxr

from steno_dictation.asr.whisper import WHISPER_SAMPLE_RATE

# 16-bit at 16 kHz, 180 s is 5.8 MB, 7.7 MB in base64: under the limit even if FLAC saved nothing
PIECE_S = 180.0
CUT_SEARCH_S = 20.0  # look this far back from a piece's end for a quiet place
CUT_WINDOW_S = 0.2


def pieces(x: np.ndarray, sr: int = WHISPER_SAMPLE_RATE) -> list[tuple[int, int]]:
    """(start, end) samples of each piece: at most ``PIECE_S``, cut in the quietest
    ``CUT_WINDOW_S`` of its last ``CUT_SEARCH_S``."""
    out, start = [], 0
    longest, search, window = int(PIECE_S * sr), int(CUT_SEARCH_S * sr), int(CUT_WINDOW_S * sr)
    while len(x) - start > longest:
        lo = start + longest - search
        level = np.square(x[lo : start + longest], dtype=np.float64)
        rows = level[: len(level) // window * window].reshape(-1, window).mean(axis=1)
        cut = lo + int(np.argmin(rows)) * window + window // 2
        out.append((start, cut))
        start = cut
    out.append((start, len(x)))
    return out


class RemoteWhisperASR:
    backend = "runpod"

    def __init__(self, rental):
        self._rental = rental

    def transcribe_words(self, audio: np.ndarray, sample_rate: int
                         ) -> list[tuple[float, float, str]]:  # fmt: skip
        x = audio.astype(np.float32)
        if sample_rate != WHISPER_SAMPLE_RATE:
            x = soxr.resample(x, sample_rate, WHISPER_SAMPLE_RATE).astype(np.float32)
        out = []
        for start, end in pieces(x):
            buf = io.BytesIO()
            sf.write(buf, np.clip(x[start:end], -1, 1), WHISPER_SAMPLE_RATE, format="FLAC",
                     subtype="PCM_16")  # fmt: skip
            flac = base64.b64encode(buf.getvalue()).decode("ascii")
            reply = self._rental.call({"op": "asr", "flac": flac}, check=_words)
            at = start / WHISPER_SAMPLE_RATE
            out += [(s + at, e + at, w) for s, e, w in _words(reply)]
        return out

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> str:
        return " ".join(w for _, _, w in self.transcribe_words(audio, sample_rate))

    def unload(self) -> None:
        pass


def _words(reply: dict) -> list[tuple[float, float, str]]:
    return [(float(s), float(e), str(w)) for s, e, w in reply["words"]]
