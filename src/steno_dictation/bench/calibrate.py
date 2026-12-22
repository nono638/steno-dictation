"""Calibrate cloning engines: each voice's natural pace and the engine's speed curve.

Natural WPM (speech-only, syllabic, VAD-trimmed) at speed 1.0 lets ``pace_take`` start
pass 1 near the right speed, often skipping pass 2 (which matters for slow engines). The
curve says how reference compression maps to speech rate; it replaces the engine's
provisional ``SpeedModel`` when it differs.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from steno_dictation.audio.vad import detect_speech
from steno_dictation.bench.passages import passage_path
from steno_dictation.pipeline.mix import trim
from steno_dictation.pipeline.script import parse_script
from steno_dictation.voicelib import library, set_natural_wpm
from steno_dictation.wordcount import count_words

CALIBRATION_PASSAGE = "qa_testimony"


@dataclass
class Calibration:
    engine: str
    natural_wpm: dict[str, float]  # voice -> WPM at speed 1.0
    curve: dict[float, float]  # speed -> rate relative to 1.0 (mean over curve voices)
    per_voice_curve: dict[str, dict[float, float]]


def calibration_lines(n: int) -> list[str]:
    script = parse_script(passage_path(CALIBRATION_PASSAGE).read_text(encoding="utf-8-sig"))
    lines = [u.text for u in script.utterances if count_words(u.text).actual_words >= 6]
    return lines[:n]


def measure_wpm(tts, voice: str, speed: float, lines: list[str]) -> float:
    results = tts.synthesize_many([(t, voice, speed) for t in lines])
    speech_s = sum(
        len(trim(r.audio, r.sample_rate, detect_speech(r.audio, r.sample_rate))) / r.sample_rate
        for r in results
    )
    words = sum(count_words(t).syllabic_words for t in lines)
    return words / speech_s * 60


def calibrate(
    tts,
    voices: list[str] | None = None,
    curve_voices: list[str] | None = None,
    speeds: tuple[float, ...] = (0.8, 1.0, 1.2, 1.4, 1.6),
    lines: int = 8,
    save: bool = True,
    log=print,
) -> Calibration:
    voices = voices or sorted(library())
    curve_voices = curve_voices if curve_voices is not None else voices[:0]
    text = calibration_lines(lines)
    natural: dict[str, float] = {}
    per_voice: dict[str, dict[float, float]] = {}
    for v in voices:
        natural[v] = measure_wpm(tts, v, 1.0, text)
        log(f"calibrate: {v} natural {natural[v]:.0f} WPM")
        if save:
            set_natural_wpm(v, tts.name, natural[v])
    for v in curve_voices:
        base = natural.get(v) or measure_wpm(tts, v, 1.0, text)
        per_voice[v] = {
            s: (measure_wpm(tts, v, s, text) / base if s != 1.0 else 1.0) for s in speeds
        }
        log(
            f"calibrate: {v} curve " + ", ".join(f"{s:g}->{r:.3f}" for s, r in per_voice[v].items())
        )
    curve = (
        {s: float(np.mean([pv[s] for pv in per_voice.values()])) for s in speeds}
        if per_voice
        else {}
    )
    return Calibration(tts.name, natural, curve, per_voice)


def write_calibration(cal: Calibration, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{cal.engine}.json"
    path.write_text(
        json.dumps(
            {
                "engine": cal.engine,
                "natural_wpm": cal.natural_wpm,
                "curve": {str(k): v for k, v in cal.curve.items()},
                "per_voice_curve": {
                    v: {str(k): r for k, r in c.items()} for v, c in cal.per_voice_curve.items()
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path
