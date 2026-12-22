"""Audio processing primitives (spec §8): trim, stretch, fades, loudness, noise, assembly."""

import numpy as np
import pyloudnorm as pyln

from steno_dictation.audio.vad import SpeechSegments

FADE_MS = 8.0  # spec: 5-10 ms fades at splices
TRIM_PAD_S = 0.03  # keep a little air around VAD bounds so onsets/fricatives aren't clipped
MAX_STRETCH = 0.20  # spec: fine time-stretch limited to +/-20%


def trim(audio: np.ndarray, sr: int, segs: SpeechSegments, pad_s: float = TRIM_PAD_S) -> np.ndarray:
    if not segs.segments:
        return audio
    start = max(0, int((segs.segments[0][0] - pad_s) * sr))
    end = min(len(audio), int((segs.segments[-1][1] + pad_s) * sr))
    return audio[start:end]


def time_stretch(audio: np.ndarray, sr: int, factor: float) -> np.ndarray:
    """``factor`` > 1 plays faster (shorter). Signalsmith Stretch via python-stretch (MIT)."""
    if abs(factor - 1.0) < 1e-3 or len(audio) == 0:
        return audio
    import python_stretch as ps

    st = ps.Signalsmith.Stretch()
    st.preset(1, sr)
    st.setTimeFactor(float(factor))
    return st.process(audio[np.newaxis, :].astype(np.float32))[0]


def clamp_stretch(factor: float, limit: float = MAX_STRETCH) -> float:
    return float(np.clip(factor, 1 - limit, 1 + limit))


def fade(audio: np.ndarray, sr: int, ms: float = FADE_MS) -> np.ndarray:
    n = min(int(sr * ms / 1000), len(audio) // 2)
    if n == 0:
        return audio
    out = audio.copy()
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, n, dtype=np.float32))
    out[:n] *= ramp
    out[-n:] *= ramp[::-1]
    return out


def loudness_gain(clips: list[np.ndarray], sr: int, target_lufs: float) -> float:
    """One linear gain for a whole voice, so voices match without flattening each sentence."""
    joined = np.concatenate(clips) if clips else np.zeros(0, np.float32)
    if len(joined) < int(0.5 * sr):
        return 1.0
    lufs = pyln.Meter(sr).integrated_loudness(joined.astype(np.float64))
    if not np.isfinite(lufs):
        return 1.0
    return float(10 ** ((target_lufs - lufs) / 20))


def normalize_take(audio: np.ndarray, sr: int, target_lufs: float, peak_dbfs: float = -1.0):
    gain = loudness_gain([audio], sr, target_lufs)
    out = audio * gain
    peak = float(np.abs(out).max()) if len(out) else 0.0
    ceiling = 10 ** (peak_dbfs / 20)
    if peak > ceiling:
        out *= ceiling / peak
    return out.astype(np.float32)


def pink_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    spectrum = np.fft.rfft(rng.standard_normal(n))
    f = np.arange(len(spectrum), dtype=np.float64)
    f[0] = 1.0
    x = np.fft.irfft(spectrum / np.sqrt(f), n)
    return (x / (np.sqrt(np.mean(x**2)) + 1e-12)).astype(np.float32)


def add_noise(audio: np.ndarray, level_dbfs: float, rng: np.random.Generator) -> np.ndarray:
    """Light background noise at a fixed RMS level (spec §2: optional)."""
    return (audio + pink_noise(len(audio), rng) * 10 ** (level_dbfs / 20)).astype(np.float32)


def assemble(clips: list[np.ndarray], gaps_s: list[float], sr: int, lead_s: float) -> np.ndarray:
    """clip0 gap0 clip1 gap1 ... with ``lead_s`` silence before and after."""
    lead = np.zeros(int(lead_s * sr), np.float32)
    parts = [lead]
    for i, clip in enumerate(clips):
        parts.append(clip.astype(np.float32))
        if i < len(gaps_s):
            parts.append(np.zeros(int(round(gaps_s[i] * sr)), np.float32))
    parts.append(lead)
    return np.concatenate(parts)
