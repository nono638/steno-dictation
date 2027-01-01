"""Export stage: take audio (WAV + MP3), answer key, timeline, and a pacing report."""

import csv
import filecmp
import hashlib
import json
import logging
import os
import subprocess
import time
import uuid
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import numpy as np
import soundfile as sf

from steno_dictation.errors import UserError
from steno_dictation.fileio import _replace, atomic_path, atomic_write_text
from steno_dictation.layout import Take as TakeFiles
from steno_dictation.layout import claim_media_name, describe
from steno_dictation.pipeline.pacing import PacingConfig, PlacedUtterance, Take
from steno_dictation.pipeline.pauses import PauseConfig, PauseKind
from steno_dictation.pipeline.validate import AsrValidation, WindowStats

_log = logging.getLogger(__name__)

PAUSE_NAMES = {"within_turn": "between one speaker's sentences",
               "q_to_a": "between a question and its answer",
               "between_turns": "between speakers, otherwise"}  # fmt: skip
FFMPEG_TRIES = 2  # an ffmpeg run that fails or hangs is tried once more (2026-11-11)
FFMPEG_RETRY_PAUSE_S = 1.0  # antivirus or a sync program holding the new file lets go


def run_ffmpeg(cmd: list[str], timeout: float, tries: int = FFMPEG_TRIES) -> None:
    """Run ffmpeg (MP3s, videos). A failure is tried again once: it is often something that
    passes (another program holding the file, a busy disk). What ffmpeg said the last time is
    in the error: it's the only clue."""
    from steno_dictation._procs import no_window

    for attempt in range(1, tries + 1):
        try:
            # no input: ffmpeg reads a "q" there as "stop", saves what it has, and reports success
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout,
                                  **no_window())  # fmt: skip
        except subprocess.TimeoutExpired:
            if attempt == tries:
                raise
            _log.warning("ffmpeg took too long; trying once more")
            continue
        if proc.returncode == 0:
            return
        said = proc.stderr.strip()[-400:]
        if attempt == tries:
            raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {said}")
        _log.warning("ffmpeg failed (%s): %s; trying once more", proc.returncode, said)
        time.sleep(FFMPEG_RETRY_PAUSE_S)


def write_mp3(wav_path: Path, mp3_path: Path, bitrate: str = "128k",
              tries: int = FFMPEG_TRIES) -> None:  # fmt: skip
    """LAME writes its encoder delay/padding into the Xing/LAME header, which compliant players
    use to trim the extra samples. Durations and timelines always come from the WAV."""
    import imageio_ffmpeg

    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(wav_path),
           "-codec:a", "libmp3lame", "-b:a", bitrate]  # fmt: skip
    with atomic_path(mp3_path) as tmp:  # a stopped run never leaves half an MP3 behind
        run_ffmpeg([*cmd, str(tmp)], 600, tries)


DELETE_WAITS_S = (0.1, 0.4, 1.0)  # antivirus or a sync program lets go; a player doesn't


def _movable(path: Path) -> bool:
    """Whether Windows lets the file go: not while another program (a player) has it open."""
    for wait in (*DELETE_WAITS_S, None):
        try:
            if path.exists():
                os.rename(path, path)  # changes nothing, but needs the same access as deleting
            return True
        except PermissionError:
            if wait is not None:
                time.sleep(wait)
    return False


def _keep_old_media(files: TakeFiles) -> None:
    """The recording's old MP3 or video is open in another program: leave its old files as they
    are and give the new recording a name of its own, so an open player never costs a finished
    recording (2026-12-23)."""
    old = files.media_name
    files.media_file.unlink(missing_ok=True)  # forgotten, so the old name counts as taken
    new = claim_media_name(files, old)
    _log.warning("‘%s’ is open in another program, so its old files stay; the new recording is "
                 "‘%s’", old, new)  # fmt: skip


def _write_wav(files: TakeFiles, audio: np.ndarray, sample_rate: int) -> bool:
    """Save the recording's WAV; True if its audio changed. The same audio leaves the file
    alone: the speech check saves a recording again, and on Windows replacing a WAV the
    Play recordings player has open fails (2026-11-11). New audio first removes this recording's MP3
    and video, so neither can stay beside the new answer key made from the old audio (when
    MP3s or videos are off now, or making them fails); export or the run makes them again.
    Outside a job, ones another program had open then are noted (``stale``), so the same audio
    saved again after that program is closed replaces them (2027-01-01)."""
    wav, stale = files.wav, files.details / "old-media"
    tmp = wav.with_name(f".{wav.stem}.{uuid.uuid4().hex[:8]}.tmp{wav.suffix}")
    try:
        sf.write(tmp, audio, sample_rate)
        same = wav.is_file() and filecmp.cmp(tmp, wav, shallow=False)
        if same and not stale.is_file():
            return False
        stuck = [p for p in (files.mp3, files.video) if not _movable(p)]
        if stuck and files.media_name:
            _keep_old_media(files)
            stuck = []
        if not stuck:
            for old in (files.mp3, files.video):
                old.unlink(missing_ok=True)
        if not same:
            _replace(tmp, wav)  # waits a moment for antivirus or a sync program to let go
        if stuck:  # outside a job the names are fixed: the new WAV is safe, the rest can't be
            stale.write_text("made from earlier audio\n", encoding="utf-8")
            raise UserError(f"The new recording is saved ({wav.name}), but {stuck[0].name} is "
                            "still the old one: another program has it open. Close that program, "
                            "then make the recording again.")  # fmt: skip
        stale.unlink(missing_ok=True)
        return True
    finally:
        tmp.unlink(missing_ok=True)


def _fmt_s(s: float) -> str:
    s = round(s, 1)  # first: 119.97 s is 2:00.0, not 1:60.0
    return f"{int(s // 60)}:{s % 60:04.1f}"


def _asr_doc(asr: AsrValidation, intro_s: float) -> dict:
    """The speech check in result.json. Gaps (key words in a row it didn't hear, a warning
    only) say where, never what: line, designation, how many, seconds into the audio files."""
    gaps = [{"line": g.line, "designation": g.designation, "words": g.words,
             "audio_s": round(g.at_s + intro_s, 1)} for g in asr.gaps]  # fmt: skip
    return {**asr.windows.summary(), "wer": round(asr.wer, 4), "gap_count": len(gaps),
            "gaps": gaps}  # fmt: skip


def _gap_lines(asr: AsrValidation, intro_s: float) -> list[str]:
    """The report's note on words the speech check didn't hear (this is the user's own file,
    so it shows the words; times are into the audio files, introductions included)."""
    if not asr.gaps:
        return ["- No place where it missed 3 or more words in a row."]
    out = [f"- ⚠️ Words the speech check didn't hear, {len(asr.gaps)} place(s). Listen there; "
           "if words are missing, make the recording again (the answer key has them):"]  # fmt: skip
    for g in asr.gaps:
        s = int(round(g.at_s + intro_s))
        what = f" ({g.designation})" if g.designation else ""
        out.append(f"  - line {g.line}{what}, at {s // 60}:{s % 60:02d}: {g.words} words: "
                   f"“{g.text}”")  # fmt: skip
    return out


def export_take(
    take: Take,
    out_dir: Path,
    timeline: WindowStats,
    speech_wpm: float,
    asr: AsrValidation | None = None,
    mp3: bool = True,
    intro: np.ndarray | None = None,
    topic: str = "",
) -> Path:
    """``intro``: speaker introductions (same sample rate) placed before the dictation in the
    audio files. Everything measured (timeline, windows, WPM) stays relative to the dictation:
    ``timeline.json`` records ``intro_s`` so players can line things up. File names and
    folders: ``layout.Take``; in a job, the MP3 and answer key go to its media folder, named
    by ``layout.describe`` (``topic``: for scripts without one saved with them)."""
    files = TakeFiles(out_dir)
    files.details.mkdir(parents=True, exist_ok=True)
    cfg = take.config
    if files.media_folder is not None:
        speakers = [u.speaker for u in take.utterances]
        voices = len({u.voice for u in take.utterances})
        name = describe(files, cfg.target_wpm, cfg.method.value, speakers, voices, topic)
        if files.media_name and not all(_movable(p) for p in (files.mp3, files.video)):
            name = files.media_name  # a new name would delete files that are open: not now
        claim_media_name(files, name)
    intro_s = 0.0 if intro is None else len(intro) / take.sample_rate
    audio = take.audio if intro is None else np.concatenate([intro, take.audio])
    # All atomic: the speech check exports again over a recording that later runs reuse, so a
    # Stop here must leave the old file or the new one, never half of one (2026-11-07).
    changed = _write_wav(files, audio, take.sample_rate)
    if mp3 and (changed or not files.mp3.is_file()):
        write_mp3(files.wav, files.mp3)
    atomic_write_text(files.answer_key, take.script.answer_key())

    timeline_doc = {
        "target_wpm": cfg.target_wpm,
        "method": cfg.method.value,
        "words": round(take.words, 1),
        "sample_rate": take.sample_rate,
        "intro_s": round(intro_s, 3),  # utterance times are from the dictation's start
        "utterances": [asdict(u) for u in take.utterances],
        "pauses": [
            {"kind": k.value, "seconds": round(p, 4)}
            for k, p in zip(take.pause_kinds, take.pauses_s, strict=True)
        ],
    }
    atomic_write_text(files.timeline, json.dumps(timeline_doc, indent=2))

    with atomic_path(files.windows) as tmp, tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["start_s", "timeline_wpm", "asr_wpm"])
        asr_by_start = dict(zip(asr.windows.starts, asr.windows.wpm, strict=True)) if asr else {}
        for s, v in zip(timeline.starts, timeline.wpm, strict=True):
            a = asr_by_start.get(s)
            w.writerow([round(float(s), 2), round(float(v), 1), "" if a is None else round(a, 1)])

    voices: dict[tuple[str, str], list] = defaultdict(list)
    for u in take.utterances:
        voices[(u.speaker, u.voice)].append(u)
    kinds: dict[str, list[float]] = defaultdict(list)
    for k, p in zip(take.pause_kinds, take.pauses_s, strict=True):
        kinds[k.value].append(p)

    from steno_dictation.wordcount import CountMethod, count_words

    counts = [count_words(t.text) for t in take.script.turns]
    actual = sum(c.words(CountMethod.ACTUAL) for c in counts)
    syllabic = sum(c.words(CountMethod.SYLLABIC) for c in counts)
    result = {  # machine-readable summary for front ends (the GUI's Results page)
        "target_wpm": cfg.target_wpm,
        "nominal_wpm": round(take.nominal_wpm, 1),
        "speech_wpm": round(speech_wpm, 1),
        "method": cfg.method.value,
        "words": round(take.words, 1),
        "actual_words": round(actual),
        "syllabic_words": round(syllabic, 1),
        "duration_s": round(take.span_s, 1),
        "intro_s": round(intro_s, 1),
        "timeline": timeline.summary(),
        "asr": None if asr is None else _asr_doc(asr, intro_s),
        "passed": timeline.passed and (asr is None or asr.windows.passed),
    }
    atomic_write_text(files.result, json.dumps(result, indent=2, default=float))

    def verdict(ws: WindowStats) -> str:
        s = ws.summary()
        mark = "on pace" if s["passed"] else "off pace"
        return (
            f"**{mark}**: {s['windows']} stretches checked, from {s['min_wpm']} to "
            f"{s['max_wpm']} WPM (furthest off {s['max_abs_dev_pct']}%, "
            f"{s['in_tolerance_pct']}% of them within ±{cfg.tolerance:.0%})"
        )

    counted = ("written words" if cfg.method.value == "actual"
               else "NCRA words: 1.4 syllables count as one word")  # fmt: skip
    per_min = 60 / take.span_s if take.span_s else 0.0
    lines = [
        "# Recording report\n",
        f"- Speed asked for: **{cfg.target_wpm:g} WPM** ({counted}). Any 30 seconds may be up "
        f"to {cfg.tolerance:.0%} faster or slower.",
        f"- Words: {take.words:.1f} | length (first word to last word): {_fmt_s(take.span_s)}",
        f"- Speed reached: **{take.nominal_wpm:.1f} WPM** over the whole recording, pauses "
        f"included (how NCRA times dictation) | the voices alone, pauses left out: "
        f"{speech_wpm:.1f} WPM",
        f"- Counted as written words: {actual:.0f}, so {actual * per_min:.1f} WPM | counted "
        f"the NCRA way: {syllabic:.1f} words, so {syllabic * per_min:.1f} WPM",
        f"- Voice engine: {take.engine}"
        f" | speaker labels (Q., A.) counted as words: {'yes' if cfg.count_designations else 'no'}"
        f" | background noise: {cfg.noise_dbfs if cfg.noise_dbfs is not None else 'off'}"
        f" | seed {cfg.seed} (the same seed and settings make the same recording)",
        *(
            [
                f"- Speaker introductions: the first {intro_s:.1f} s of the audio (not timed, not "
                'in the answer key); the dictation starts after "Ready, begin."'
            ]
            if intro_s
            else []
        ),
        "",
        "## Pace check: every 30 seconds\n",
        "The speed is measured over every 30-second stretch of the recording, a second apart.\n",
        f"- By the recording's own timing: {verdict(timeline)}",
        f"- By the speech check (the app listens to the finished recording): "
        f"{verdict(asr.windows)}. It heard {asr.matched_frac:.0%} of the answer key's words "
        f"exactly; {asr.wer:.1%} of them came out as another word, or were missed or added. "
        "Speech recognition makes small mistakes of its own, so a few percent is normal."
        if asr
        else "- Speech check: not run",
        *(_gap_lines(asr, intro_s) if asr else []),
        "",
        "## Pauses\n",
        take.budget_text,
        "",
        "| pause | count | typical ms | shortest ms | longest ms |",
        "|---|---|---|---|---|",
        *[
            f"| {PAUSE_NAMES.get(k, k)} | {len(v)} | {1000 * np.median(v):.0f} | "
            f"{1000 * min(v):.0f} | {1000 * max(v):.0f} |"
            for k, v in sorted(kinds.items())
        ],
        "",
        "## Voices\n",
        "Each voice is recorded at a speed setting near the pace it needs, then every line is "
        "sped up or slowed down a little to fit (1.000 = unchanged, 1.100 = 10% faster).\n",
        "| speaker | voice | lines | speed setting | adjustment: least / typical / most |",
        "|---|---|---|---|---|",
        *[
            f"| {spk} | {v} | {len(us)} | {us[0].engine_speed:g} | "
            f"{min(u.stretch for u in us):.3f} / {np.median([u.stretch for u in us]):.3f} / "
            f"{max(u.stretch for u in us):.3f} |"
            for (spk, v), us in voices.items()
        ],
        "",
    ]
    if take.high_speed_voices:
        lines.append(
            f"⚠️ To reach this speed, {', '.join(take.high_speed_voices)} had to talk faster "
            "than sounds best. Listen to the recording: if words are hard to make out, pick a "
            "voice with a faster natural pace (the voice list shows it), or a slower speed."
        )
    if take.stretch_clamped:
        lines.append(
            f"⚠️ {take.stretch_clamped} line(s) needed more speeding up or slowing down than the "
            f"app allows (±{cfg.max_stretch:.0%}), so those lines are a little off pace."
        )
    if not take.pauses_feasible:
        lines.append(
            "⚠️ The pauses couldn't be made short or long enough for the recording to come out "
            "at exactly its length. A voice with a natural pace nearer this speed fits better."
        )
    lines.append(
        "\n_The answer key and the audio come from the same text. Speaker labels (Q., A., THE "
        "COURT:) are in the key but aren't spoken._\n"
    )
    atomic_write_text(files.report, "\n".join(lines))
    try:  # a title and description for YouTube, next to the video (youtube.py); never fatal
        from steno_dictation.youtube import write_video_text

        write_video_text(files, topic)
    except (OSError, ValueError, TypeError, KeyError) as e:
        import logging

        logging.getLogger(__name__).warning("couldn't write the YouTube text: %s", e)
    return files.report


# --- reusing a recording ---------------------------------------------------------------------
# A job saves each recording as soon as it's made (details/render.json says what from), so a
# run that fails or is stopped later keeps it, and the next run reuses it if nothing changed.

RENDER_VERSION = 1  # bump when the audio a given input makes changes (pacing fixes, ...)


def _plain(o):
    return getattr(o, "value", None) or str(o)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def fingerprint(text: str, voices: dict, engine: str, cfg: PacingConfig, intro: bool) -> str:
    """Everything that decides a recording's audio, hashed: same inputs, same recording."""
    doc = {"v": RENDER_VERSION, "text": text, "voices": voices, "engine": engine,
           "config": asdict(cfg), "intro": bool(intro)}  # fmt: skip
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=_plain).encode()).hexdigest()


def write_render(files: TakeFiles, take: Take, fp: str, text: str, intro_samples: int,
                 checked: bool, remakes: int = 0) -> None:  # fmt: skip
    """``checked``: the speech check ran (or isn't wanted), so nothing is left to do.
    ``remakes``: how many times "Make them again" remade it (each gets its own voice seed)."""
    doc = {"fingerprint": fp, "text": text_hash(text), "checked": checked, "remakes": remakes,
           "intro_samples": intro_samples, "engine": take.engine, "config": asdict(take.config),
           "budget_text": take.budget_text, "pauses_feasible": take.pauses_feasible,
           "stretch_clamped": take.stretch_clamped,
           "high_speed_voices": take.high_speed_voices}  # fmt: skip
    files.details.mkdir(parents=True, exist_ok=True)
    atomic_write_text(files.render, json.dumps(doc, indent=1, default=_plain))


def read_render(files: TakeFiles) -> dict:
    """The saved render state, or {} if there's none (or it's unreadable)."""
    try:
        doc = json.loads(files.render.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def reusable(files: TakeFiles, fp: str) -> dict:
    """The render state when the recording on disk was made from exactly these inputs."""
    doc = read_render(files)
    ok = doc.get("fingerprint") == fp and files.wav.is_file() and files.timeline.is_file()
    return doc if ok else {}


def load_take(files: TakeFiles, text: str) -> tuple[Take, np.ndarray | None]:
    """A saved recording back in memory (for its speech check): the take and its
    introductions."""
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.wordcount import CountMethod

    state = read_render(files)
    timeline = json.loads(files.timeline.read_text(encoding="utf-8"))
    audio, sr = sf.read(files.wav, dtype="float32")
    n = int(state.get("intro_samples", 0))
    c = dict(state["config"])
    cfg = PacingConfig(**{**c, "method": CountMethod(c["method"]),
                          "pauses": PauseConfig(**c["pauses"])})  # fmt: skip
    take = Take(
        audio=audio[n:], sample_rate=sr, script=parse_script(text), config=cfg,
        utterances=[PlacedUtterance(**u) for u in timeline["utterances"]],
        pause_kinds=[PauseKind(p["kind"]) for p in timeline["pauses"]],
        pauses_s=[p["seconds"] for p in timeline["pauses"]], words=timeline["words"],
        budget_text=state["budget_text"], pauses_feasible=state["pauses_feasible"],
        stretch_clamped=state["stretch_clamped"], high_speed_voices=state["high_speed_voices"],
        engine=state["engine"],
    )  # fmt: skip
    return take, (audio[:n] if n else None)
