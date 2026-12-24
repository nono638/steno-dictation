"""Speaker introductions (requested 2026-10-22): before a multi-voice take, each speaker says
who they are, slowly and calmly, so students learn the voices; then the court says "Ready,
begin." and the timed dictation starts. The introduction is not transcribed, not in the answer
key, and not part of the speed calculation: it is rendered separately and placed in front of
the finished take at export.
"""

import numpy as np

from steno_dictation.audio.vad import detect_speech
from steno_dictation.pipeline import mix
from steno_dictation.pipeline.script import NARRATOR

INTRO_SPEED = 0.85  # engine speed: slower than natural
LEAD_S, GAP_S, BEFORE_CUE_S, AFTER_CUE_S = 0.6, 0.9, 1.2, 2.5
CUE = "Ready, begin."
ORDER = ("examining attorney", "opposing counsel", "judge", "witness", "other")


def _role(speaker: str, cast_by_designation: dict, examiner: str | None) -> tuple[str, str]:
    """(role, sentence) for one speaker."""
    c = cast_by_designation.get(speaker, {})
    name = (c.get("name") or "").strip()
    role = c.get("role", "")
    if speaker == "THE COURT":
        return "judge", "I'm the court."
    if speaker in ("A", "THE WITNESS"):
        return "witness", f"I'm the witness, {name}." if name and name != "the witness" else (
            "I'm the witness.")  # fmt: skip
    if speaker == NARRATOR:
        return "other", "I'm the narrator."
    if speaker.startswith("THE "):  # THE CLERK, THE INTERPRETER, ...: not counsel
        return "other", f"I'm {speaker.lower()}."
    if speaker == "Q" and not name:  # Q./A. with no BY MR. X: line: no name to give
        return "examining attorney", "I'm the examining attorney."
    pretty = name or speaker.title()  # "MR. HARRIS" -> "Mr. Harris"
    if role == "examining attorney" or speaker == examiner:
        return "examining attorney", f"I'm {pretty}, the examining attorney."
    if role == "opposing counsel":
        return "opposing counsel", f"I'm {pretty}, opposing counsel."
    return "other", f"I'm {pretty}, counsel."


def intro_lines(script, cast: list[dict] | None = None) -> list[tuple[str, str]]:
    """(speaker, text) in speaking order; empty for one-voice scripts."""
    speakers = list(dict.fromkeys(t.speaker for t in script.turns))
    if "THE WITNESS" in speakers and "A" in speakers:
        speakers.remove("THE WITNESS")  # same person, same voice
    if len(speakers) < 2:
        return []
    by_desig = {c.get("designation"): c for c in cast or []}
    examiner = next((t.speaker for t in script.turns if t.role == "Q"), None)
    lines = [(s, *_role(s, by_desig, examiner)) for s in speakers]
    lines.sort(key=lambda x: ORDER.index(x[1]))
    cue_by = "THE COURT" if "THE COURT" in speakers else lines[0][0]
    return [(s, text) for s, _, text in lines] + [(cue_by, CUE)]


def render_intro(lines: list[tuple[str, str]], voices: dict[str, str], tts, take_lufs: float,
                 voice_lufs: float) -> tuple[np.ndarray, int]:  # fmt: skip
    """Speak the lines with each speaker's voice and join them with calm pauses."""
    reqs = [(text, voices[s], INTRO_SPEED) for s, text in lines]
    if hasattr(tts, "synthesize_many"):
        results = tts.synthesize_many(reqs)
    else:
        results = [tts.synthesize(*r) for r in reqs]
    sr = results[0].sample_rate
    clips = []
    for syn in results:
        audio = syn.audio
        if syn.sample_rate != sr:
            import soxr

            audio = soxr.resample(audio, syn.sample_rate, sr)
        audio = mix.trim(audio, sr, syn.speech or detect_speech(audio, sr))
        g = mix.loudness_gain([audio], sr, voice_lufs)
        clips.append(mix.fade(audio * g, sr))
    gaps = [GAP_S] * (len(clips) - 2) + [BEFORE_CUE_S] if len(clips) > 1 else []
    audio = mix.assemble(clips, gaps, sr, LEAD_S)
    audio = np.concatenate([audio, np.zeros(int(AFTER_CUE_S * sr), dtype=audio.dtype)])
    return mix.normalize_take(audio, sr, take_lufs), sr
