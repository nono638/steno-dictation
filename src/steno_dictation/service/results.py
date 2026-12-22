"""Finished takes in a job's output folder, for front ends. Reads each take's ``result.json``
(or, for takes made before it existed, the numbers in ``report.md``)."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from steno_dictation.layout import Take, recordings_dir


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
    jobs_dir = Path(jobs_dir)
    if not jobs_dir.is_dir():
        return []
    jobs = sorted((p for p in jobs_dir.iterdir() if p.is_dir()),
                  key=lambda p: p.stat().st_mtime, reverse=True)  # fmt: skip
    return [t for job in jobs for t in list_takes(job)]


def list_takes(out_dir: Path) -> list[TakeResult]:
    """The job's recordings (``<out_dir>/recordings/*``; see ``layout``)."""
    out = []
    root = recordings_dir(out_dir)
    if not root.is_dir():
        return out
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        files = Take(folder)
        if not files.wav.exists():
            continue
        d: dict = {}
        if files.result.exists():
            try:
                r = json.loads(files.result.read_text(encoding="utf-8"))
                devs = [w["max_abs_dev_pct"] for w in (r.get("timeline"), r.get("asr")) if w]
                asr = r.get("asr") or {}
                notes = tuple(g for g in asr.get("gaps") or () if isinstance(g, dict))
                d = {**r, "wer": asr.get("wer"), "max_dev_pct": max(devs) if devs else None,
                     "gaps": asr.get("gap_count"), "gap_notes": notes}  # fmt: skip
            except (ValueError, KeyError, TypeError):
                d = {}
        elif files.report.exists():
            d = _from_report(files.report.read_text(encoding="utf-8"))
        caption = ""
        if files.meta.exists():
            try:
                caption = json.loads(files.meta.read_text(encoding="utf-8")).get("caption", "")
            except ValueError:
                pass
        out.append(TakeResult(
            folder.name, folder, d.get("target_wpm"), d.get("nominal_wpm"), d.get("duration_s"),
            d.get("words"), d.get("passed"), d.get("wer"), d.get("max_dev_pct"), files.audio,
            files.video if files.video.exists() else None, caption,
            d.get("speech_wpm"), d.get("method") or "syllabic", d.get("actual_words"),
            d.get("syllabic_words"),
            files.media_name or "", d.get("gaps"), d.get("gap_notes", ()),
        ))  # fmt: skip
    return out
