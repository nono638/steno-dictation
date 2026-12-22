"""Aggregate benchmark rows into take-level metrics, speed calibration, and a report."""

import csv
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from steno_dictation.bench.runner import BenchResult, UtteranceRow
from steno_dictation.wordcount import NCRA_SYLLABLES_PER_WORD

TARGET_WPMS = (180, 200, 225, 240, 260)  # spec §5 presets
LENGTH_BUCKETS = ((0, 5), (5, 10), (10, 20), (20, 10_000))  # actual words


def wpm(words: float, seconds: float) -> float:
    return words / seconds * 60 if seconds > 0 else float("nan")


@dataclass
class TakeRow:
    passage: str
    voice: str
    speed: float
    utterances: int
    actual_words: int
    syllabic_words: float
    trimmed_s: float
    speech_s: float
    nominal_wpm_syllabic: float
    speech_wpm_syllabic: float
    nominal_wpm_actual: float
    speech_wpm_actual: float
    wer: float | None
    rtf: float  # synthesis seconds per audio second


def aggregate_takes(rows: list[UtteranceRow]) -> list[TakeRow]:
    groups: dict[tuple, list[UtteranceRow]] = defaultdict(list)
    for r in rows:
        groups[(r.passage, r.voice, r.speed)].append(r)
    takes = []
    for (passage, voice, speed), rs in groups.items():
        actual = sum(r.actual_words for r in rs)
        syl = sum(r.syllables for r in rs) / NCRA_SYLLABLES_PER_WORD
        trimmed = sum(r.trimmed_s for r in rs)
        speech = sum(r.speech_s for r in rs)
        ref = sum(r.ref_words or 0 for r in rs)
        errs = sum(r.word_errors or 0 for r in rs)
        has_asr = any(r.ref_words is not None for r in rs)
        takes.append(
            TakeRow(
                passage=passage,
                voice=voice,
                speed=speed,
                utterances=len(rs),
                actual_words=actual,
                syllabic_words=round(syl, 1),
                trimmed_s=round(trimmed, 2),
                speech_s=round(speech, 2),
                nominal_wpm_syllabic=round(wpm(syl, trimmed), 1),
                speech_wpm_syllabic=round(wpm(syl, speech), 1),
                nominal_wpm_actual=round(wpm(actual, trimmed), 1),
                speech_wpm_actual=round(wpm(actual, speech), 1),
                wer=round(errs / ref, 4) if has_asr and ref else None,
                rtf=round(sum(r.synth_s for r in rs) / sum(r.audio_s for r in rs), 4),
            )
        )
    return sorted(takes, key=lambda t: (t.voice, t.passage, t.speed))


JUMP_FACTOR = 2.0  # a speed step whose WPM gain is > 2x the median step is flagged


@dataclass
class Calibration:
    voice: str
    metric: str
    intercept: float
    slope: float  # linear-fit WPM per unit of engine speed (summary only)
    r2: float
    speed_for_target: dict[int, float | None]  # interpolated from measured points
    jumps: list[tuple[float, float]]  # speed intervals with a discontinuous WPM jump


def fit_calibration(takes: list[TakeRow], metric: str = "speech_wpm_syllabic") -> list[Calibration]:
    """Per voice, pooled over passages (mean WPM per speed).

    Engine speed -> WPM is not linear for Kokoro (integer-frame phoneme durations cause a jump
    near speed 1.3), so targets come from piecewise-linear interpolation of the measured points,
    and are None outside the measured range. The linear fit is reported as a summary only."""
    by_voice: dict[str, dict[float, list[float]]] = defaultdict(lambda: defaultdict(list))
    for t in takes:
        by_voice[t.voice][t.speed].append(getattr(t, metric))
    out = []
    for voice, per_speed in sorted(by_voice.items()):
        if len(per_speed) < 2:
            continue
        x = np.array(sorted(per_speed))
        y = np.array([np.mean(per_speed[s]) for s in x])
        slope, intercept = np.polyfit(x, y, 1)
        pred = intercept + slope * x
        ss_tot = float(((y - y.mean()) ** 2).sum())
        r2 = 1 - float(((y - pred) ** 2).sum()) / ss_tot if ss_tot else 1.0

        local = np.diff(y) / np.diff(x)
        median = float(np.median(local))
        jumps = [
            (float(x[i]), float(x[i + 1]))
            for i, s in enumerate(local)
            if len(local) >= 3 and s > JUMP_FACTOR * median
        ]
        monotonic = bool(np.all(np.diff(y) > 0))
        targets = {
            w: round(float(np.interp(w, y, x)), 3) if monotonic and y[0] <= w <= y[-1] else None
            for w in TARGET_WPMS
        }
        out.append(
            Calibration(
                voice, metric, round(intercept, 2), round(slope, 2), round(r2, 4), targets, jumps
            )
        )
    return out


def length_spread(rows: list[UtteranceRow], takes: list[TakeRow]) -> list[dict]:
    """How far single-utterance speech WPM strays from its take's, by utterance length.
    Large spread on short utterances is why the spec says not to judge pace on them."""
    take_wpm = {(t.passage, t.voice, t.speed): t.speech_wpm_syllabic for t in takes}
    out = []
    for lo, hi in LENGTH_BUCKETS:
        devs = [
            abs(wpm(r.syllables / NCRA_SYLLABLES_PER_WORD, r.speech_s) / take_wpm[k] - 1)
            for r in rows
            if lo <= r.actual_words < hi and r.speech_s > 0
            for k in [(r.passage, r.voice, r.speed)]
        ]
        if devs:
            label = f"{lo}-{hi - 1}" if hi < 10_000 else f"{lo}+"
            out.append(
                {
                    "words": label,
                    "n": len(devs),
                    "mean_abs_dev_pct": round(100 * float(np.mean(devs)), 1),
                    "p90_abs_dev_pct": round(100 * float(np.percentile(devs, 90)), 1),
                }
            )
    return out


def _write_csv(path: Path, dicts: list[dict]) -> None:
    if not dicts:
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(dicts[0]))
        w.writeheader()
        w.writerows(dicts)


def _md_table(dicts: list[dict]) -> str:
    if not dicts:
        return "_none_\n"
    cols = list(dicts[0])
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += [
        "| " + " | ".join("" if d[c] is None else str(d[c]) for c in cols) + " |" for d in dicts
    ]
    return "\n".join(lines) + "\n"


def write_report(result: BenchResult) -> Path:
    out = result.config.out_dir
    takes = aggregate_takes(result.rows)
    cals = fit_calibration(takes)
    spread = length_spread(result.rows, takes)

    _write_csv(out / "utterances.csv", [asdict(r) for r in result.rows])
    _write_csv(out / "takes.csv", [asdict(t) for t in takes])
    cal_rows = [
        {"voice": c.voice, "linear_slope": c.slope, "linear_r2": c.r2}
        | {f"speed@{w}": s for w, s in c.speed_for_target.items()}
        | {"jumps": "; ".join(f"{a:g}-{b:g}" for a, b in c.jumps) or None}
        for c in cals
    ]
    _write_csv(out / "calibration.csv", cal_rows)

    cfg = result.config
    take_cols = (
        "passage voice speed actual_words syllabic_words speech_s "
        "nominal_wpm_syllabic speech_wpm_syllabic speech_wpm_actual wer rtf"
    ).split()
    md = [
        "# TTS benchmark report\n",
        f"- Engine: Kokoro-82M | voices: {', '.join(cfg.voices)}",
        f"- Speeds: {', '.join(f'{s:g}' for s in cfg.speeds)}"
        f" | passages: {', '.join(cfg.passages)}",
        f"- ASR: {cfg.asr_model or 'off'} ({result.asr_backend or '-'})"
        f" | VAD min silence: {cfg.min_silence_ms} ms",
        "- VRAM peak (torch, TTS only): "
        + (", ".join(f"{v} {g:.2f} GiB" for v, g in result.vram_peak_gib.items()) or "n/a"),
        "",
        "**Definitions.** Syllabic words = syllables / 1.4 (NCRA). *Nominal* WPM uses each"
        " utterance's onset-to-offset time (internal pauses kept); *speech-only* WPM removes"
        f" pauses >= {cfg.min_silence_ms} ms. Speaker designations are not counted or spoken."
        " Between-turn gaps are a Phase 2 pacing decision and are excluded here.\n",
        "## Speed calibration (speech-only syllabic WPM)\n",
        "`speed@N` = engine speed for N WPM, interpolated between measured speeds (blank when"
        " outside the measured range). `jumps` = speed steps with a discontinuous WPM jump"
        " (> 2x the median step); avoid targeting inside them.\n",
        _md_table(cal_rows),
        "## Takes\n",
        _md_table([{c: asdict(t)[c] for c in take_cols} for t in takes]),
        "## Per-utterance WPM spread by length (vs. its take)\n",
        _md_table(spread),
    ]
    path = out / "report.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path
