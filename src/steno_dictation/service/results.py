"""Finished takes in a job's output folder, for front ends. Reads each take's ``result.json``
(or, for takes made before it existed, the numbers in ``report.md``).

These lists are made as the window opens and at every letter typed in a search, sometimes while
a run is writing the same files. So nothing found in a folder may raise: a file that can't be
read (just being replaced, held by another program, damaged) only leaves numbers out."""

import math
import re
from dataclasses import dataclass
from pathlib import Path

from steno_dictation.layout import Take, read_json, recordings_dir


@dataclass(frozen=True)
class TakeResult:
    name: str
    folder: Path
    target_wpm: float | None
    wpm: float | None
    duration_s: float | None
    words: float | None
    passed: bool | None
    wer: float | None
    max_dev_pct: float | None
    audio: Path | None  # mp3 if present, else wav
    video: Path | None
    caption: str = ""
    speech_wpm: float | None = None  # while the voices talk (pauses left out)
    method: str = "syllabic"  # how ``words`` (and so WPM) were counted
    actual_words: float | None = None
    syllabic_words: float | None = None
    media_name: str = ""  # its files' name in the job's media folder ("225wpm Q&A 4-voice ...")
    # places the speech check heard 3+ answer-key words in a row missing (a warning, never a
    # fail); None when it didn't run or predates this. Notes: line, designation, words, audio_s
    gaps: int | None = None
    gap_notes: tuple[dict, ...] = ()

    @property
    def job(self) -> str:
        """The job it belongs to (``<jobs>/<job>/recordings/<name>``)."""
        return self.folder.parent.parent.name

    @property
    def title(self) -> str:
        """What people call it: its media name, else (older recordings) its folder's."""
        return self.media_name or self.name

    @property
    def duration_text(self) -> str:
        if self.duration_s is None:
            return "?"
        s = int(round(self.duration_s))
        return f"{s // 60}:{s % 60:02d}"


def _from_report(text: str) -> dict:
    def num(pattern):
        m = re.search(pattern, text)
        return float(m.group(1)) if m else None

    dur = re.search(r"duration \(first word → last word\): (\d+):(\d+(?:\.\d+)?)", text)
    marks = re.findall(r"\*\*(PASS|FAIL)\*\*", text)
    devs = [float(x) for x in re.findall(r"max deviation ([\d.]+)%", text)]
    return {
        "target_wpm": num(r"Target: \*\*([\d.]+) WPM"),
        "nominal_wpm": num(r"Achieved nominal WPM: \*\*([\d.]+)"),
        "speech_wpm": num(r"speech-only WPM: ([\d.]+)"),
        "method": "actual" if "(actual words)" in text else "syllabic",
        "words": num(r"Words: ([\d.]+)"),
        "duration_s": int(dur.group(1)) * 60 + float(dur.group(2)) if dur else None,
        "passed": all(m == "PASS" for m in marks) if marks else None,
        "wer": (num(r"take WER ([\d.]+)%") or 0) / 100 if "take WER" in text else None,
        "max_dev_pct": max(devs) if devs else None,
    }


def list_all_takes(jobs_dir: Path) -> list[TakeResult]:
    """Every job's recordings, newest job first (Play recordings' "All jobs")."""
    jobs = sorted(_folders(Path(jobs_dir)), key=_changed, reverse=True)
    return [t for job in jobs for t in list_takes(job)]


def _folders(root: Path) -> list[Path]:
    """The folders in ``root``, by name; none if it's gone or can't be read."""
    try:
        return sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return []


def _changed(folder: Path) -> float:
    try:
        return folder.stat().st_mtime
    except OSError:  # deleted since it was listed
        return 0.0


def _num(value) -> float | None:
    """A number from a file, or None for anything else (text, NaN, a list)."""
    number = isinstance(value, int | float) and not isinstance(value, bool)
    return value if number and math.isfinite(value) else None


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def list_takes(out_dir: Path) -> list[TakeResult]:
    """The job's recordings (``<out_dir>/recordings/*``; see ``layout``)."""
    out = []
    for folder in _folders(recordings_dir(out_dir)):
        try:
            take = _read_take(folder)
        except OSError:  # deleted, or its folder locked, since it was listed
            continue
        if take is not None:
            out.append(take)
    return out


def _read_take(folder: Path) -> TakeResult | None:
    """None for a recording that isn't finished."""
    files = Take(folder)
    if not files.wav.exists():
        return None
    d: dict = {}
    if files.result.exists():  # damaged: its numbers aren't guessed from the report
        d = read_json(files.result)
        asr = _dict(d.get("asr"))
        devs = [_num(w.get("max_abs_dev_pct")) for w in (_dict(d.get("timeline")), asr)]
        devs = [x for x in devs if x is not None]
        gaps = asr.get("gaps")
        notes = tuple(
            {**g, "audio_s": _num(g.get("audio_s"))}
            for g in (gaps if isinstance(gaps, list) else ())
            if isinstance(g, dict)
        )
        d = {**d, "wer": asr.get("wer"), "max_dev_pct": max(devs) if devs else None,
             "gaps": asr.get("gap_count"), "gap_notes": notes}  # fmt: skip
    elif files.report.exists():
        d = _from_report(files.report.read_text(encoding="utf-8", errors="replace"))
    passed = d.get("passed")
    return TakeResult(
        folder.name, folder, _num(d.get("target_wpm")), _num(d.get("nominal_wpm")),
        _num(d.get("duration_s")), _num(d.get("words")),
        passed if isinstance(passed, bool) else None, _num(d.get("wer")),
        _num(d.get("max_dev_pct")), files.audio,
        files.video if files.video.exists() else None,
        _text(read_json(files.meta).get("caption")), _num(d.get("speech_wpm")),
        _text(d.get("method")) or "syllabic", _num(d.get("actual_words")),
        _num(d.get("syllabic_words")), _text(files.media_name), _num(d.get("gaps")),
        d.get("gap_notes", ()),
    )  # fmt: skip
