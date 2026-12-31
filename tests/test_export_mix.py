"""Export (the files a recording leaves behind), the audio primitives in pipeline/mix.py, and
speech detection (audio/vad.py)."""

import csv
import json
import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from steno_dictation.layout import Take as TakeFiles
from steno_dictation.pipeline.pacing import PacingConfig, PlacedUtterance, Take
from steno_dictation.pipeline.pauses import PauseKind
from steno_dictation.pipeline.script import parse_script

SR = 8000
TEXT = "alpha bravo charlie delta"


def _take(n=30, secs=2.5, wpm=120.0, **kw) -> Take:
    """``n`` one-line questions, ``secs`` apart: 30 x 2.5 s = a 75 s span."""
    script = parse_script("\n".join(f"Q. {TEXT}" for _ in range(n)))
    utts = [PlacedUtterance(i, i, "Q", "v", TEXT, 4.0, 1.0, 1.0, secs * i, secs * (i + 1))
            for i in range(n)]  # fmt: skip
    fields = {"pause_kinds": [], "pauses_s": [], "budget_text": "budget", "pauses_feasible": True,
              "stretch_clamped": 0, "high_speed_voices": [], "config": PacingConfig(wpm),
              **kw}  # fmt: skip
    return Take(audio=np.zeros(int(n * secs * SR), np.float32), sample_rate=SR, script=script,
                utterances=utts, words=n * 4.0, **fields)  # fmt: skip


def _export(take, folder, asr=None, intro=None):
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.validate import timeline_windows

    export_take(take, folder, timeline_windows(take), 130.0, asr, mp3=False, intro=intro)
    return TakeFiles(folder)


def _asr(windows, passed: bool):
    from steno_dictation.pipeline.validate import AsrValidation, WindowStats

    wpm = np.full(len(windows.starts), windows.target * (1.0 if passed else 1.5))
    return AsrValidation(WindowStats(windows.starts, wpm, windows.target, windows.tolerance),
                         wer=0.02, matched_frac=0.95, transcript="", backend="cpu")  # fmt: skip


@pytest.mark.parametrize(
    "target, speech_check_passed, passed, own, heard",
    [(200.0, True, False, "off", "on"),  # it really runs at 96 WPM: the speech check can't save it
     (96.0, True, True, "on", "on"),
     (96.0, False, False, "on", "off")],  # on its own timing, but the speech check failed it
)  # fmt: skip
def test_a_recording_passes_only_when_its_timing_and_the_speech_check_both_do(
    tmp_path, target, speech_check_passed, passed, own, heard
):
    take = _take(wpm=target)
    files = _export(take, tmp_path / "t", asr=_asr(_windows(take), passed=speech_check_passed))
    result = json.loads(files.result.read_text(encoding="utf-8"))
    assert result["passed"] is passed and result["timeline"]["passed"] is (own == "on")
    report = files.report.read_text(encoding="utf-8")
    assert f"own timing: **{own} pace**" in report and f"recording): **{heard} pace**" in report


def test_words_the_speech_check_missed_are_noted_but_never_fail_a_recording(tmp_path):
    """result.json keeps where (line, designation, how many, seconds into the audio files),
    never the words; report.md, the user's own file, shows them."""
    from steno_dictation.pipeline.validate import Gap

    take = _take(wpm=96.0)
    asr = _asr(_windows(take), passed=True)
    asr.gaps = [Gap(line=7, designation="Q.", words=4, at_s=15.04,
                    text="bravo charlie delta alpha")]  # fmt: skip
    intro = np.zeros(2 * SR, np.float32)
    files = _export(take, tmp_path / "gap", asr=asr, intro=intro)
    result = json.loads(files.result.read_text(encoding="utf-8"))
    assert result["passed"] is True  # pace only
    assert result["asr"]["gap_count"] == 1
    assert result["asr"]["gaps"] == [{"line": 7, "designation": "Q.", "words": 4, "audio_s": 17.0}]
    assert "bravo" not in json.dumps(result["asr"])
    report = files.report.read_text(encoding="utf-8")
    assert "line 7 (Q.), at 0:17: 4 words: “bravo charlie delta alpha”" in report


def test_a_speech_check_that_heard_everything_says_so(tmp_path):
    take = _take(wpm=96.0)
    files = _export(take, tmp_path / "clean", asr=_asr(_windows(take), passed=True))
    result = json.loads(files.result.read_text(encoding="utf-8"))
    assert result["asr"]["gap_count"] == 0 and result["asr"]["gaps"] == []
    report = files.report.read_text(encoding="utf-8")
    assert "No place where it missed 3 or more words in a row" in report


def test_without_a_speech_check_there_is_no_gap_information(tmp_path):
    files = _export(_take(wpm=96.0), tmp_path / "unchecked")
    assert json.loads(files.result.read_text(encoding="utf-8"))["asr"] is None
    assert "No place where it missed" not in files.report.read_text(encoding="utf-8")


def test_the_report_states_duration_pace_pauses_and_voices(tmp_path):
    from steno_dictation.wordcount import CountMethod, count_words

    pauses = [PauseKind.Q_TO_A, PauseKind.Q_TO_A, PauseKind.Q_TO_A]
    take = _take(pause_kinds=pauses, pauses_s=[0.25, 0.5, 0.8])
    report = _export(take, tmp_path / "t").report.read_text(encoding="utf-8")
    assert "length (first word to last word): 1:15.0" in report  # the 75 s span
    assert "Speed reached: **96.0 WPM**" in report
    syllabic = 30 * count_words(TEXT).words(CountMethod.SYLLABIC)
    assert "Counted as written words: 120, so 96.0 WPM" in report
    assert f"the NCRA way: {syllabic:.1f} words, so {syllabic / 75 * 60:.1f} WPM" in report
    assert "counted as words: no | background noise: off" in report
    assert "| between a question and its answer | 3 | 500 | 250 | 800 |" in report  # ms
    assert "| Q | v | 30 | 1 | 1.000 / 1.000 / 1.000 |" in report
    assert "Speaker introductions" not in report  # there were none


def test_the_report_states_the_options_the_recording_was_made_with(tmp_path):
    noisy = _take(config=PacingConfig(96.0, count_designations=True, noise_dbfs=-50.0))
    report = _export(noisy, tmp_path / "n").report.read_text(encoding="utf-8")
    assert "counted as words: yes | background noise: -50.0" in report


def test_without_introductions_the_dictation_starts_at_zero(tmp_path):
    files = _export(_take(), tmp_path / "t")
    assert json.loads(files.timeline.read_text(encoding="utf-8"))["intro_s"] == 0
    assert json.loads(files.result.read_text(encoding="utf-8"))["intro_s"] == 0


def test_windows_csv_has_each_window_with_its_timeline_and_speech_check_pace(tmp_path):
    take = _take(wpm=96.0)
    windows = _windows(take)
    files = _export(take, tmp_path / "t", asr=_asr(windows, passed=True))
    with files.windows.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len(windows.starts) > 1
    assert all(float(r["asr_wpm"]) == 96.0 for r in rows)
    assert float(rows[1]["start_s"]) == pytest.approx(float(windows.starts[1]), abs=0.01)


def test_windows_csv_leaves_the_speech_check_blank_when_there_was_none(tmp_path):
    files = _export(_take(wpm=96.0), tmp_path / "no-asr")
    with files.windows.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows and {r["asr_wpm"] for r in rows} == {""}


def _saved(tmp_path, intro: np.ndarray | None):
    """A 4-line recording exported and saved for reuse; returns (take, its files, its text)."""
    from steno_dictation.pipeline.export import write_render

    take = _take(n=4)
    take.audio = np.linspace(0.1, 0.2, len(take.audio), dtype=np.float32)
    text = "\n".join(f"Q. {TEXT}" for _ in range(4))
    files = _export(take, tmp_path / "t", intro=intro)
    write_render(files, take, "fp", text, 0 if intro is None else len(intro), checked=False)
    return take, files, text


def test_a_saved_recording_loads_back_with_its_introductions_apart(tmp_path):
    from steno_dictation.pipeline.export import load_take

    intro = np.full(SR * 3, 0.05, np.float32)
    take, files, text = _saved(tmp_path, intro)
    again, intro_again = load_take(files, text)
    assert np.allclose(intro_again, intro, atol=1e-4)
    assert len(again.audio) == len(take.audio) and again.audio[0] == pytest.approx(0.1, abs=1e-4)
    assert [u.start_s for u in again.utterances] == [u.start_s for u in take.utterances]


def test_a_saved_recording_without_introductions_loads_back_whole(tmp_path):
    from steno_dictation.pipeline.export import load_take

    take, files, text = _saved(tmp_path, None)
    again, intro_again = load_take(files, text)
    assert intro_again is None and len(again.audio) == len(take.audio)
    assert again.audio[0] == pytest.approx(0.1, abs=1e-4)


def _job_take(tmp_path, name: str) -> Path:
    folder = tmp_path / "job" / "recordings" / name
    folder.parent.mkdir(parents=True, exist_ok=True)
    return folder


def test_new_audio_never_keeps_an_mp3_or_video_of_the_old_audio(tmp_path):
    """2026-11-11 review: made with MP3 (and a video), then made again from an edited script
    with the MP3 and video off: the old MP3 stayed beside the new answer key, and the Library
    player and the video (``Take.audio`` prefers the MP3) used the old audio."""
    old, other = _take(n=4), _take(n=4)
    files, theirs = (
        _export(old, _job_take(tmp_path, "r1")),
        _export(other, _job_take(tmp_path, "r2")),
    )
    for f in (files.mp3, files.video, theirs.mp3, theirs.video):
        f.write_bytes(b"made from the first audio")
    new = _take(n=4)
    new.audio = np.linspace(-0.2, 0.2, len(new.audio), dtype=np.float32)  # a different recording
    files = _export(new, files.folder)
    assert not files.mp3.exists() and not files.video.exists()
    assert files.audio == files.wav
    assert theirs.mp3.exists() and theirs.video.exists()  # another recording's are its own

    for f in (files.mp3, files.video):  # made from this audio...
        f.write_bytes(b"made from the new audio")
    files = _export(new, files.folder)  # ...and saved again unchanged (the speech check): kept
    assert files.mp3.exists() and files.video.exists()


def test_an_old_video_open_in_a_player_never_costs_the_new_recording(tmp_path):
    """2026-12-23: Windows won't delete an open file, so making a recording again failed at the
    end, with the new audio lost and the old MP3 already gone."""
    files = _export(_take(n=4), _job_take(tmp_path, "r1"))
    old_name, old_mp3, old_video = files.media_name, files.mp3, files.video
    for f in (old_mp3, old_video):
        f.write_bytes(b"made from the first audio")
    new = _take(n=4)
    new.audio = np.linspace(-0.2, 0.2, len(new.audio), dtype=np.float32)
    with old_video.open("rb"):
        files = _export(new, files.folder)
        if files.media_name == old_name:
            pytest.skip("this system deletes open files")
        assert old_video.exists() and old_mp3.exists()  # the old set stays whole...
        assert files.answer_key.exists() and not files.video.exists()  # ...beside the new one
        name = files.media_name
        assert _export(new, files.folder).media_name == name  # the speech check saves it again
    assert np.abs(sf.read(files.wav)[0]).max() > 0.1  # the new audio
    assert not list(files.folder.glob(".*.tmp*"))


def test_outside_a_job_a_locked_old_file_is_named_after_the_new_wav_is_saved(tmp_path):
    from steno_dictation.errors import UserError

    files = _export(_take(n=4), tmp_path / "take")
    files.video.write_bytes(b"old")
    new = _take(n=4)
    new.audio = np.linspace(-0.2, 0.2, len(new.audio), dtype=np.float32)
    with files.video.open("rb"):
        if os.name != "nt":
            pytest.skip("this system deletes open files")
        with pytest.raises(UserError, match="take.mp4 is still the old one"):
            _export(new, files.folder)
    assert np.abs(sf.read(files.wav)[0]).max() > 0.1


def test_saving_an_unchanged_recording_again_leaves_its_wav_alone(tmp_path):
    """2026-11-11 review: the speech check saves the recording again; rewriting the same WAV
    failed the run on Windows when the Library player had it open."""
    take = _take(n=4)
    take.audio = np.linspace(-0.2, 0.2, len(take.audio), dtype=np.float32)
    files = _export(take, _job_take(tmp_path, "r1"))
    before = files.wav.stat().st_mtime_ns
    with files.wav.open("rb"):  # a player has it open (on Windows, it can't be replaced)
        files = _export(take, files.folder, asr=_asr(_windows(take), passed=True))
    assert files.wav.stat().st_mtime_ns == before
    assert json.loads(files.result.read_text(encoding="utf-8"))["asr"] is not None
    assert not list(files.folder.glob(".*.tmp*"))  # no temporary file left behind


def _windows(take):
    from steno_dictation.pipeline.validate import timeline_windows

    return timeline_windows(take)


def test_an_mp3_is_made_for_new_audio_or_a_missing_one_and_kept_otherwise(tmp_path, monkeypatch):
    from steno_dictation.pipeline import export

    made = []

    def mp3(wav, out):
        made.append(out)
        out.write_bytes(b"mp3")

    monkeypatch.setattr(export, "write_mp3", mp3)
    take = _take(n=4)
    folder = _job_take(tmp_path, "r1")
    export.export_take(take, folder, _windows(take), 130.0)
    files = TakeFiles(folder)
    assert made == [files.mp3]  # new audio
    export.export_take(take, folder, _windows(take), 130.0)
    assert len(made) == 1  # the same audio again: its MP3 is still right
    files.mp3.unlink()
    export.export_take(take, folder, _windows(take), 130.0)
    assert len(made) == 2 and files.mp3.is_file()  # the same audio, but its MP3 had gone


def test_a_youtube_text_that_cant_be_written_never_fails_the_recording(
    tmp_path, monkeypatch, caplog
):
    import steno_dictation.youtube as youtube

    def broken(files, topic=""):
        raise OSError("disk full")

    monkeypatch.setattr(youtube, "write_video_text", broken)
    files = _export(_take(n=4), _job_take(tmp_path, "r1"))
    assert files.report.is_file() and files.result.is_file()
    assert "couldn't write the YouTube text: disk full" in caplog.text


# --- mix --------------------------------------------------------------------------------------


def test_fades_ramp_smoothly_from_and_to_silence_at_the_ends_only():
    from steno_dictation.pipeline.mix import fade

    sr = 24000
    out = fade(np.ones(sr, np.float32), sr)
    assert out[0] == 0 and out[-1] == 0 and np.all(out[sr // 10 : -sr // 10] == 1.0)
    head = out[: sr // 50]  # the first 20 ms
    assert np.all((head >= 0) & (head <= 1)) and np.all(np.diff(head) >= 0)
    assert 0 < out[24] < 1  # still ramping 1 ms in: a real fade, not a step
    assert len(fade(np.ones(3, np.float32), sr)) == 3  # shorter than two fades: still whole


def test_loudness_matching_lands_on_the_target_and_never_clips():
    import pyloudnorm as pyln

    from steno_dictation.pipeline.mix import loudness_gain, normalize_take

    sr = 24000
    t = np.arange(3 * sr) / sr
    quiet = (0.01 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    meter = pyln.Meter(sr)
    louder = quiet * loudness_gain([quiet], sr, -20.0)
    assert meter.integrated_loudness(louder.astype(np.float64)) == pytest.approx(-20.0, abs=0.1)
    out = normalize_take(quiet, sr, -18.0)
    assert meter.integrated_loudness(out.astype(np.float64)) == pytest.approx(-18.0, abs=0.1)
    hot = normalize_take(quiet, sr, -3.0)  # would peak above -1 dBFS: held at the ceiling
    assert np.abs(hot).max() == pytest.approx(10 ** (-1 / 20), abs=1e-3)


# --- speech detection ----------------------------------------------------------------------


def test_speech_segments_add_up_speech_and_span():
    from steno_dictation.audio.vad import SpeechSegments

    segs = SpeechSegments(segments=[(0.5, 1.5), (2.0, 2.5)], total_s=3.0)
    assert segs.speech_s == pytest.approx(1.5) and segs.trimmed_s == pytest.approx(2.0)
    assert SpeechSegments(segments=[], total_s=1.0).trimmed_s == 0.0
    three = SpeechSegments(segments=[(0.5, 1.0), (2.0, 2.5), (3.0, 4.5)], total_s=5.0)
    assert three.trimmed_s == pytest.approx(4.0)  # first start to last end


def test_speech_is_found_in_seconds_at_any_sample_rate():
    pytest.importorskip("silero_vad")
    import soundfile as sf
    import soxr

    from steno_dictation.audio.vad import detect_speech

    ref = Path(__file__).parents[1] / "src/steno_dictation/voicelib/defense/ref.flac"
    voice, sr = sf.read(ref, dtype="float32")
    assert sr != 16000  # exercises the resampling
    audio = np.concatenate([np.zeros(sr, np.float32), voice, np.zeros(sr, np.float32)])
    segs = detect_speech(audio, sr)
    assert segs.total_s == pytest.approx(len(audio) / sr)
    assert segs.segments and 0.9 < segs.segments[0][0] < segs.segments[-1][1] < segs.total_s - 0.9
    assert 0 < segs.speech_s <= segs.trimmed_s < segs.total_s - 1.8
    at16k = detect_speech(soxr.resample(audio, sr, 16000).astype(np.float32), 16000)
    assert np.allclose(at16k.segments, segs.segments, atol=0.05)
    assert segs.speech_s > 0.85 * len(voice) / sr  # one short breath: the rest is speech
    at8k = detect_speech(soxr.resample(audio, sr, 8000).astype(np.float32), 8000)
    assert np.allclose(at8k.segments, segs.segments, atol=0.1)


# --- a short word next to a pause ---------------------------------------------------------------
def _speech(word_s=0.2, gap_s=0.16, word_db=0.0):
    """Real speech (a library voice): a short word cut from it, a pause, then a sentence."""
    import steno_dictation

    folder = Path(steno_dictation.__file__).parent / "voicelib" / "witness"
    ref, sr = sf.read(folder / "ref.flac", dtype="float32")
    loud = int(np.argmax(np.convolve(np.abs(ref), np.ones(int(word_s * sr)), "valid")))
    word = ref[loud : loud + int(word_s * sr)] * 10 ** (word_db / 20)
    quiet = lambda s: np.zeros(int(s * sr), np.float32)  # noqa: E731
    return word, quiet(gap_s), ref, quiet(0.3), sr


def test_a_short_first_or_last_word_next_to_a_pause_is_kept():
    """2026-12-23: the speech detector leaves out speech under 250 ms, so "No, I did not." could
    lose its "No"."""
    from steno_dictation.audio.vad import detect_speech
    from steno_dictation.pipeline import mix

    word, gap, ref, edge, sr = _speech()
    for parts, first in (
        ([edge, word, gap, ref, edge], True),
        ([edge, ref, gap, word, edge], False),
    ):
        audio = np.concatenate(parts)
        segs = detect_speech(audio, sr)
        ends = [len(edge) / sr, (len(audio) - len(edge)) / sr]
        cut = segs.segments[0][0] - ends[0] if first else ends[1] - segs.segments[-1][1]
        assert cut > 0.2  # the detector did leave the word out
        kept = len(mix.trim(audio, sr, segs)) / sr
        assert kept > segs.trimmed_s + 0.3  # trim put it back


def test_breaths_clicks_and_the_words_own_edges_dont_move_the_trim():
    from steno_dictation.audio.vad import SpeechSegments
    from steno_dictation.pipeline import mix

    sr = 1000
    rng = np.random.default_rng(0)

    def kept(before, apart_s=0.2):
        head = np.concatenate([np.zeros(200), before, np.zeros(int(apart_s * sr))])
        audio = np.concatenate([head, 0.1 * rng.standard_normal(1000), np.zeros(300)])
        at = len(head) / sr
        segs = SpeechSegments([(at, at + 1.0)], len(audio) / sr)
        return len(mix.trim(audio.astype(np.float32), sr, segs))

    plain = 1000 + 2 * int(mix.TRIM_PAD_S * sr)
    near = pytest.approx(plain, abs=2)
    assert kept(0.1 * rng.standard_normal(200)) > plain + 350  # a word: kept
    assert kept(0.005 * rng.standard_normal(200)) == near  # a breath
    assert kept(0.1 * rng.standard_normal(30)) == near  # a click
    assert kept(0.1 * rng.standard_normal(600)) == near  # long: the detector heard it, not speech
    assert kept(0.1 * rng.standard_normal(200), apart_s=0) == near  # the segment's own onset


def test_ffmpeg_never_reads_what_is_typed_or_piped_to_the_command(tmp_path):
    """2026-12-31: a "q" there made it stop early and say it had worked: a short MP3."""
    import subprocess
    import sys

    import numpy as np
    import soundfile as sf

    wav, mp3 = tmp_path / "a.wav", tmp_path / "a.mp3"
    sf.write(wav, np.zeros(24000 * 600, dtype="float32"), 24000)
    code = ("import sys; from pathlib import Path; from steno_dictation.pipeline.export import "
            "write_mp3; write_mp3(Path(sys.argv[1]), Path(sys.argv[2]))")  # fmt: skip
    subprocess.run([sys.executable, "-c", code, str(wav), str(mp3)], input=b"q" * 5000,
                   check=True, timeout=120)  # fmt: skip
    assert sf.info(mp3).duration > 599
