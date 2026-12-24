import json
from pathlib import Path

import numpy as np
import pytest

from steno_dictation.layout import Take
from steno_dictation.pipeline.intro import CUE, intro_lines, render_intro
from steno_dictation.pipeline.script import parse_script
from steno_dictation.tts.base import SynthesisResult

VOICES = {"THE COURT": "judge", "MR. JONES": "prosecutor", "A": "witness", "MS. PAUL": "defense"}
QA4 = """THE COURT: Proceed.
BY MR. JONES:
Q. Your name?
A. Dolores Whitfield.
MS. PAUL: Objection.
THE COURT: Overruled.
"""
CAST = [
    {"designation": "THE COURT", "name": "Judge Ames", "role": "judge"},
    {"designation": "MR. JONES", "name": "Mr. Jones", "role": "examining attorney"},
    {"designation": "A", "name": "Dolores Whitfield", "role": "witness"},
    {"designation": "MS. PAUL", "name": "Ms. Paul", "role": "opposing counsel"},
]


def test_intro_lines_introduce_everyone_then_the_court_says_begin():
    lines = intro_lines(parse_script(QA4), CAST)
    assert lines == [
        ("MR. JONES", "I'm Mr. Jones, the examining attorney."),
        ("MS. PAUL", "I'm Ms. Paul, opposing counsel."),
        ("THE COURT", "I'm the court."),
        ("A", "I'm the witness, Dolores Whitfield."),
        ("THE COURT", CUE),
    ]


def test_without_a_cast_names_come_from_the_designations():
    """A script you supplied has no cast saved with it."""
    plain = dict(intro_lines(parse_script(QA4)))
    assert plain["MR. JONES"] == "I'm Mr. Jones, the examining attorney."
    assert plain["MS. PAUL"] == "I'm Ms. Paul, counsel."  # no cast: not called the examiner


def test_a_reading_without_speakers_has_no_introductions():
    assert intro_lines(parse_script("It was a dark night. The keeper waited.")) == []


def test_a_bare_q_is_the_examining_attorney():
    """A script with Q./A. and no BY MR. X: line (one you supplied, or a built-in passage)."""
    lines = dict(intro_lines(parse_script("Q. Your name?\nA. Dolores.\n"))[:-1])
    assert lines == {"Q": "I'm the examining attorney.", "A": "I'm the witness."}


def test_only_the_lawyer_asking_the_questions_is_the_examining_attorney():
    script = parse_script("BY MR. JONES:\nQ. Your name?\nA. Dolores.\nMR. ADAMS: Objection.\n")
    lines = dict(intro_lines(script)[:-1])  # without the cue
    assert lines["MR. JONES"] == "I'm Mr. Jones, the examining attorney."
    assert lines["MR. ADAMS"] == "I'm Mr. Adams, counsel."


def test_court_officers_introduce_themselves_by_their_role():
    script = parse_script("THE CLERK: Raise your right hand.\nA. I do.\nTHE INTERPRETER: Yes.\n"
                          "BY MR. JONES:\nQ. Your name?\nA. Dolores.\n")  # fmt: skip
    lines = dict(intro_lines(script))
    assert lines["THE CLERK"] == "I'm the clerk."
    assert lines["THE INTERPRETER"] == "I'm the interpreter."
    assert lines["A"] == "I'm the witness."
    # the witness under "THE WITNESS:" alone is still the witness, not the court
    alone = dict(intro_lines(parse_script("BY MR. JONES:\nQ. Hi?\nTHE WITNESS: Hello.\n")))
    assert alone["THE WITNESS"] == "I'm the witness."


class FakeTTS:
    def __init__(self):
        self.requests = []

    def synthesize_many(self, reqs):
        self.requests += reqs
        sr = 24000
        t = np.arange(int(0.8 * sr)) / sr
        tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        return [SynthesisResult(tone, sr) for _ in reqs]


def test_render_intro_is_slow_and_ends_with_a_pause():
    pytest.importorskip("silero_vad")
    tts = FakeTTS()
    lines = intro_lines(parse_script(QA4), CAST)
    voices = VOICES
    audio, sr = render_intro(lines, voices, tts, -18.0, -20.0)
    assert all(speed < 1.0 for _, _, speed in tts.requests)  # calm and slow
    assert [v for _, v, _ in tts.requests][-1] == "judge"  # the court says "Ready, begin."
    assert len(audio) / sr > 5 * 0.5 + 2.0  # five lines, gaps, and the pause before the take
    assert np.abs(audio[-int(2.0 * sr) :]).max() < 1e-3  # silence before the dictation starts


def test_export_puts_the_intro_first_but_measures_only_the_dictation(tmp_path):
    pytest.importorskip("silero_vad")
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.validate import speech_only_wpm, timeline_windows

    script = parse_script(QA4)
    voices = VOICES
    take = pace_take(script, voices, PacingConfig(target_wpm=180), tts=FakeTTS(), log=lambda s: 0)
    intro = np.zeros(int(3.0 * take.sample_rate), np.float32)
    out = tmp_path / "take"
    export_take(take, out, timeline_windows(take), speech_only_wpm(take), None, mp3=False,
                intro=intro)  # fmt: skip
    import soundfile as sf

    files = Take(out)
    assert sf.info(str(files.wav)).frames == len(intro) + len(take.audio)
    tl = json.loads(files.timeline.read_text(encoding="utf-8"))
    assert tl["intro_s"] == 3.0
    result = json.loads(files.result.read_text(encoding="utf-8"))
    assert result["intro_s"] == 3.0 and result["duration_s"] == round(take.span_s, 1)
    assert "Ready" not in files.answer_key.read_text(encoding="utf-8")
    assert "Speaker introductions" in files.report.read_text(encoding="utf-8")
    assert files.wav.name == "take.wav" and files.answer_key.name == "take answer key.txt"


def _fake_take(folder: Path, seconds: float = 100.0, intro: float = 0.0) -> Path:
    import soundfile as sf

    files = Take(folder)
    files.details.mkdir(parents=True)
    sr = 16000
    sf.write(files.wav, np.zeros(int((seconds + intro) * sr), np.float32), sr)
    utts = [{"speaker": "A" if i % 2 else "MR. X", "text": f"line {i}", "start_s": i * 10.0,
             "end_s": i * 10.0 + 8} for i in range(int(seconds // 10))]  # fmt: skip
    files.timeline.write_text(json.dumps({"target_wpm": 200, "words": 300,
                                          "utterances": utts, "intro_s": intro}))  # fmt: skip
    files.meta.write_text(json.dumps({"caption": "State v. Doe", "category": "qa",
                                      "llm": "fake"}))  # fmt: skip
    return folder


def test_the_witness_is_introduced_once_under_either_label():
    script = parse_script("BY MR. JONES:\nQ. Your name?\nA. Dolores.\nTHE WITNESS: Sorry.\n")
    lines = intro_lines(script)
    assert [s for s, _ in lines] == ["MR. JONES", "A", "MR. JONES"]  # then the cue
    assert lines[1][1] == "I'm the witness." and lines[-1][1] == CUE


def test_render_intro_with_line_by_line_engines_and_mixed_sample_rates():
    pytest.importorskip("silero_vad")

    class OneAtATime:
        def __init__(self):
            self.calls = 0

        def synthesize(self, text, voice, speed):
            self.calls += 1
            sr = [24000, 16000, 48000][self.calls - 1]  # the first clip's rate wins
            t = np.arange(int(0.8 * sr)) / sr
            return SynthesisResult((0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr)

    tts = OneAtATime()
    lines = [("MR. JONES", "I'm Mr. Jones."), ("A", "I'm the witness."), ("MR. JONES", CUE)]
    audio, sr = render_intro(lines, {"MR. JONES": "prosecutor", "A": "witness"}, tts, -18, -20)
    assert tts.calls == 3 and sr == 24000
    from steno_dictation.pipeline.intro import AFTER_CUE_S, BEFORE_CUE_S, GAP_S, LEAD_S

    fixed = LEAD_S + GAP_S + BEFORE_CUE_S + LEAD_S + AFTER_CUE_S
    # three ~0.8 s clips, all at 24 kHz (a 16 or 48 kHz clip left as-is: 1.5x or 0.5x as long)
    assert len(audio) / sr - fixed == pytest.approx(3 * 0.8, abs=0.25)


def test_render_intro_evens_out_a_quiet_voice_and_a_loud_one():
    pytest.importorskip("silero_vad")

    class Levels:
        def synthesize(self, text, voice, speed):
            sr = 24000
            t = np.arange(int(1.0 * sr)) / sr
            level = {"quiet": 0.02, "loud": 0.5}[voice]
            return SynthesisResult((level * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr)

    lines = [("MR. JONES", "I'm Mr. Jones."), ("A", "I'm the witness."), ("MR. JONES", CUE)]
    audio, sr = render_intro(lines, {"MR. JONES": "quiet", "A": "loud"}, Levels(), -18, -20)
    sounding = np.convolve(np.abs(audio), np.ones(sr // 100), "same") > 1e-3  # 10 ms envelope
    edges = np.flatnonzero(np.diff(sounding.astype(np.int8)))  # starts and ends of the clips
    clips = [audio[a + 1 : b + 1] for a, b in zip(edges[::2], edges[1::2], strict=True)]
    assert len(clips) == 3
    rms = [float(np.sqrt(np.mean(c.astype(np.float64) ** 2))) for c in clips]
    assert max(rms) / min(rms) < 1.2  # both voices at the same loudness
    assert abs(float(np.mean(audio))) < 1e-3  # and no DC offset


def test_take_info_names_a_judge_only_take_a_jury_charge(tmp_path):
    from steno_dictation.video import take_info

    take = _fake_take(tmp_path / "jc", seconds=20)
    tl = json.loads(Take(take).timeline.read_text())
    for u in tl["utterances"]:
        u["speaker"] = "THE COURT"
    Take(take).timeline.write_text(json.dumps(tl))
    Take(take).meta.unlink()
    info = take_info(take)
    assert info.category == "jury_charge" and info.title == "Jury Charge"
    assert info.speakers == 1 and not info.ai_written


def test_video_without_any_fonts_still_renders(tmp_path, monkeypatch):
    from steno_dictation import video

    monkeypatch.setattr(video, "_FONT_DIRS", [tmp_path / "no-fonts"])
    assert video.find_font("bold") is None
    from PIL import Image

    take = _fake_take(tmp_path / "t", seconds=2)
    img = tmp_path / "scene.png"
    Image.new("RGB", (1344, 768), (40, 80, 120)).save(img)
    title = "State of the Union versus a Very Long Caption " * 4  # cut to three lines
    out = video.make_video(take, title=title, ai_written=False, log=lambda s: 0,
                           scenes=[(img, 0.0)])  # fmt: skip
    assert out.is_file() and out.stat().st_size > 1000 and Take(take).overlay.is_file()


def test_a_failed_ffmpeg_run_leaves_no_video(tmp_path, monkeypatch):
    import subprocess

    from steno_dictation import video

    def fails(cmd, **kw):
        assert cmd[-1].endswith(".mp4") and "-filter_complex" in cmd
        return subprocess.CompletedProcess(cmd, 1, "", "Error opening output file")

    monkeypatch.setattr(video.subprocess, "run", fails)
    monkeypatch.setattr(video.sys, "stderr", __import__("io").StringIO())
    take = _fake_take(tmp_path / "t", seconds=20)
    with pytest.raises(RuntimeError, match=r"ffmpeg failed \(1\): Error opening output file"):
        video.make_video(take, log=lambda s: 0)
    assert not Take(take).video.exists()
    assert not [p for p in Take(take).video.parent.iterdir() if p.suffix == ".mp4"]


def test_the_narrator_is_introduced_as_the_narrator():
    lines = intro_lines(parse_script("The hearing opened.\nBY MS. REED:\nQ. Ready?\nA. Yes.\n"))
    assert ("NARRATOR", "I'm the narrator.") in lines


@pytest.mark.parametrize("with_voices", [True, False])  # False: a timeline that names none
def test_the_video_counts_the_witness_once_under_both_labels(tmp_path, with_voices):
    from steno_dictation.video import take_info

    files = Take(_fake_take(tmp_path / "t", seconds=30))
    tl = json.loads(files.timeline.read_text())
    who = [("MR. X", "prosecutor"), ("A", "witness"), ("THE WITNESS", "witness")]
    for u, (speaker, voice) in zip(tl["utterances"], who, strict=True):
        u.update(speaker=speaker, **({"voice": voice} if with_voices else {}))
    files.timeline.write_text(json.dumps(tl))
    assert take_info(files.folder).speakers == 2
