"""Audio processing primitives (spec §8): trim, stretch, fades, loudness, noise, assembly."""

import numpy as np
import pyloudnorm as pyln

from steno_dictation.audio.vad import SpeechSegments

FADE_MS = 8.0  # spec: 5-10 ms fades at splices
TRIM_PAD_S = 0.03  # keep a little air around VAD bounds so onsets/fricatives aren't clipped
# Silero drops speech shorter than 250 ms, so a short word with a pause after it ("No, I did not.")
# isn't in its segments. ``_dropped`` finds such words by their loudness (2026-12-23).
DROPPED_MIN_S = 0.06  # shorter is a click, not a word
DROPPED_MAX_S = 0.35  # longer, and the VAD heard it and said it isn't speech
DROPPED_APART_S = 0.05  # quiet between it and the segment; nearer is that word's own onset
DROPPED_WITHIN_S = 1.0  # as far from the segment as a pause inside a line gets
DROPPED_BELOW_DB = 20.0  # at most this much quieter than the line's speech (breaths are quieter)
SILENT_PEAK = 10 ** (-50 / 20)  # a clip that never gets louder has no speech in it
MAX_STRETCH = 0.20  # spec: fine time-stretch limited to +/-20%


def trim(audio: np.ndarray, sr: int, segs: SpeechSegments, pad_s: float = TRIM_PAD_S) -> np.ndarray:
    if not segs.segments:
        return audio
    first, last = segs.segments[0][0], segs.segments[-1][1]
    speech = audio[int(first * sr) : int(last * sr)]
    level = float(np.sqrt(np.mean(np.square(speech, dtype=np.float64)))) if len(speech) else 0.0
    if level > SILENT_PEAK:
        first -= _dropped(audio[: int(first * sr)][::-1], sr, level)
        last += _dropped(audio[int(last * sr) :], sr, level)
    start = max(0, int((first - pad_s) * sr))
    end = min(len(audio), int((last + pad_s) * sr))
    return audio[start:end]


def _dropped(outside: np.ndarray, sr: int, level: float) -> float:
    """Seconds of ``outside`` (the audio next to the speech, nearest first) to keep because a
    short word the VAD left out is there; 0 almost always."""
    hop = max(1, int(0.01 * sr))
    n = min(len(outside), int(DROPPED_WITHIN_S * sr)) // hop
    if n == 0:
        return 0.0
    frames = np.asarray(outside[: n * hop], np.float64).reshape(n, hop)
    loud = np.sqrt(np.mean(frames**2, axis=1)) > level * 10 ** (-DROPPED_BELOW_DB / 20)
    keep, i = 0, 0
    while i < n:
        if not loud[i]:
            i += 1
            continue
        j = i
        while j < n and loud[j]:
            j += 1
        apart, length = i * 0.01 + 1e-9, (j - i) * 0.01
        if apart >= DROPPED_APART_S and DROPPED_MIN_S - 1e-9 <= length <= DROPPED_MAX_S:
            keep = j
        i = j
    return keep * hop / sr


def is_silent(audio: np.ndarray) -> bool:
    """No sound at all, or only digital silence or faint hiss."""
    return len(audio) == 0 or float(np.abs(audio).max()) < SILENT_PEAK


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
