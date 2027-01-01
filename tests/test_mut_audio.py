"""Pacing, mixing, the speech check, export, and the services around a run: behavior the
2026-12-31 mutation sweep found nobody checked. Fakes only at the models (no voice engine, no
Whisper, no graphics card, no network)."""

import hashlib
import json
import os
import queue
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import steno_dictation.service.preflight as pf
import steno_dictation.service.recommend as rec
from steno_dictation.audio.vad import SpeechSegments
from steno_dictation.errors import UserError
from steno_dictation.jobs import parse_job
from steno_dictation.layout import Take as TakeFiles
from steno_dictation.pipeline import export, mix, pacing, validate
from steno_dictation.pipeline.pacing import PacingConfig, PlacedUtterance, Take, pace_take
from steno_dictation.pipeline.script import parse_script, starts_turn
from steno_dictation.pipeline.validate import Gap, check_heard, gap_warning
from steno_dictation.service import firstrun, installer, missing
from steno_dictation.service.system import GpuInfo, Hardware
from steno_dictation.tts import worker as worker_mod
from steno_dictation.tts.base import SynthesisResult
from steno_dictation.wordcount import CountMethod, count_words

SR = 8000


def spoken(lines, first_s=0.0, secs=0.5, **cfg) -> tuple[Take, list[tuple[float, float, str]]]:
    """A recording of ``lines``, every word ``secs`` long, with half a second between lines; and
    what a perfect speech recognizer hears in it."""
    script = parse_script("\n".join(lines))
    placed, heard, t = [], [], first_s
    for i, u in enumerate(script.utterances):
        start, words = t, u.text.split()
        for w in words:
            heard.append((t, t + secs, w))
            t += secs
        placed.append(PlacedUtterance(i, u.turn_index, u.speaker, "v", u.text, float(len(words)),
                                      1.0, 1.0, start, t))  # fmt: skip
        t += 0.5
    take = Take(audio=np.linspace(-0.2, 0.2, int(t * SR), dtype=np.float32), sample_rate=SR,
                script=script, config=PacingConfig(**{"target_wpm": 120, **cfg}),
                utterances=placed, pause_kinds=[], pauses_s=[],
                words=sum(u.words for u in placed), budget_text="", pauses_feasible=True,
                stretch_clamped=0, high_speed_voices=[])  # fmt: skip
    return take, heard


# --- the speech check: words it didn't hear ----------------------------------------------------
def test_without_silero_the_lines_own_lengths_stand_in_for_the_speaking_time(monkeypatch):
    """An install for a rented GPU only has no Silero: the report still says how fast the
    voices alone speak."""

    def no_silero(audio, sr):
        raise ImportError("No module named 'silero_vad'")

    monkeypatch.setattr(validate, "detect_speech", no_silero)
    take, _ = spoken(["Q. Where were you that night?", "A. At home with them."], first_s=3.0)
    assert validate.speech_only_wpm(take) == pytest.approx(120)  # the pause isn't counted


def test_a_silent_recordings_gap_quotes_the_start_of_the_key_and_says_when_it_starts():
    long = " ".join(f"word{i}" for i in range(30))
    take, _ = spoken(["Q. Yes?", f"A. {long}."], first_s=12.34)
    (g,) = check_heard(take, []).gaps
    assert (g.line, g.designation, g.words, g.at_s) == (1, "Q.", 31, 12.3)
    assert g.text == "Yes? " + " ".join(f"word{i}" for i in range(24)) + " …"
    exactly = " ".join(f"word{i}" for i in range(25))  # the whole key fits: nothing is left out
    (g,) = check_heard(spoken([f"Q. {exactly}"])[0], []).gaps
    assert g.text == exactly


def test_a_silent_recording_of_three_words_is_a_gap_and_of_two_isnt():
    (g,) = check_heard(spoken(["Q. Who was there?"])[0], []).gaps
    assert g.words == 3
    two = check_heard(spoken(["Q. Who else?"])[0], [])
    assert two.gaps == [] and two.events == []


def test_the_last_words_of_a_recording_not_heard_are_a_gap():
    take, heard = spoken(["Q. Where were you?", "A. I walked home along the river."])
    (g,) = check_heard(take, heard[:-3]).gaps
    assert (g.line, g.words, g.text) == (2, 3, "along the river.")


@pytest.mark.parametrize("line", [
    "Van der Berg yesterday afternoon testified",  # the recording's first words
    "Overruled. Van der Berg yesterday",  # one word after it
    "Afterwards everybody questioned Van der Berg",  # the last words
])  # fmt: skip
def test_a_name_heard_run_together_isnt_a_gap_wherever_it_is(line):
    take, heard = spoken([f"Q. {line}"])
    joined = [(s, e, {"Van": "Vanderberg"}.get(w, w)) for s, e, w in heard
              if w not in ("der", "Berg")]  # fmt: skip
    assert check_heard(take, joined).gaps == []


def test_a_slip_over_a_name_doesnt_hide_a_real_gap_after_it():
    take, heard = spoken(["Q. Did Van der Berg testify?", "A. Yes, he came in the afternoon."])
    left = [(s, e, {"Van": "Vanderberg"}.get(w, w)) for s, e, w in heard
            if w not in ("der", "Berg", "came", "in", "the")]  # fmt: skip
    (g,) = check_heard(take, left).gaps
    assert (g.line, g.text) == (2, "came in the")


@pytest.mark.parametrize("at_s, clock", [(0.2, "0:00"), (59.0, "0:59"), (3600.0, "60:00")])
def test_the_gap_warnings_time_is_minutes_and_seconds(at_s, clock):
    said = gap_warning("r", [Gap(1, "Q.", 3, at_s, "")])
    assert f"near line 1 (Q.), about {clock} into the recording" in said


@pytest.mark.parametrize("places, shown, rest", [(5, 5, None), (6, 5, 1), (9, 5, 4)])
def test_the_gap_warning_lists_five_places_and_counts_the_rest(places, shown, rest):
    said = gap_warning("r", [Gap(n, "A.", 3, 10.0 * n, "") for n in range(1, places + 1)])
    assert f"in {places} places" in said and said.count("near line") == shown
    assert ("more (see its report)" in said) == (rest is not None)
    assert rest is None or f"; and {rest} more (see its report)" in said


# --- trimming: no first or last word lost ------------------------------------------------------
def _trimmed(before=(), after=(), sr=1000):
    """A second of speech with the given (seconds, loudness) pieces on either side of it, farthest
    first before it and nearest first after it. Returns how much more than the speech was kept
    (before, after), without the usual air."""
    rng = np.random.default_rng(0)
    piece = lambda s, level: level * rng.choice([-1.0, 1.0], int(round(s * sr)))  # noqa: E731
    head = np.concatenate([np.zeros(0), *(piece(*p) for p in before)])
    tail = np.concatenate([np.zeros(0), *(piece(*p) for p in after)])
    audio = np.concatenate([head, piece(1.0, 0.1), tail]).astype(np.float32)
    at = len(head) / sr
    kept = mix.trim(audio, sr, SpeechSegments([(at, at + 1.0)], len(audio) / sr))
    extra = len(kept) / sr - 1.0
    return extra - mix.TRIM_PAD_S * (bool(len(head)) + bool(len(tail)))


QUIET = (0.3, 0.0)


@pytest.mark.parametrize("word, apart, kept", [
    (0.20, 0.10, True),
    (0.06, 0.05, True),  # the shortest word, as near as one can be
    (0.05, 0.10, False),  # a click
    (0.34, 0.10, True),
    (0.37, 0.10, False),  # so long that the detector heard it: it isn't speech
    (0.20, 0.04, False),  # too near: the word at the segment's edge, which is there already
])  # fmt: skip
def test_a_short_word_left_out_by_the_detector_is_kept_on_either_side(word, apart, kept):
    extra = pytest.approx(apart + word if kept else 0.0, abs=0.011)
    assert _trimmed(before=[QUIET, (word, 0.1), (apart, 0.0)]) == extra
    assert _trimmed(after=[(apart, 0.0), (word, 0.1), QUIET]) == extra


@pytest.mark.parametrize("loud, kept", [
    (0.1, True), (0.0119, True),  # a word said quietly (18.5 dB under the line's speech)
    (0.0084, False),  # a breath (21.5 dB under)
])  # fmt: skip
def test_how_loud_a_word_is_counts_against_the_speech_not_the_silence_around_it(loud, kept):
    long = (3.0, 0.0)
    extra = pytest.approx(0.3 if kept else 0.0, abs=0.011)
    assert _trimmed(before=[long, (0.2, loud), (0.1, 0.0)], after=[long]) == extra
    assert _trimmed(before=[long], after=[(0.1, 0.0), (0.2, loud), long]) == extra


def test_two_short_words_after_the_speech_are_both_kept():
    words = [(0.1, 0.0), (0.15, 0.1), (0.1, 0.0), (0.15, 0.1), QUIET]
    assert _trimmed(after=words) == pytest.approx(0.5, abs=0.011)
    assert _trimmed(before=words[::-1]) == pytest.approx(0.5, abs=0.011)


def test_a_sound_more_than_a_second_away_isnt_part_of_the_line():
    assert _trimmed(after=[(1.2, 0.0), (0.2, 0.1), QUIET]) == pytest.approx(0.0, abs=0.011)


def test_a_clip_that_starts_and_ends_with_speech_keeps_every_sample():
    audio = np.full(1000, 0.1, np.float32)
    assert len(mix.trim(audio, 1000, SpeechSegments([(0.0, 1.0)], 1.0))) == 1000


# --- pacing: lines without sound, and lines cut short ------------------------------------------
LONG = ("I was walking home along the river path with my sister that evening",
        "We stopped at the corner store to buy bread and a newspaper first",
        "The street lights were already on when we reached the old bridge",
        "A grey van was parked across both lanes with its doors wide open",
        "Two men carried boxes from the warehouse and loaded them inside quickly")  # fmt: skip


class Voice:
    """Speaks at 200 WPM. ``length(text, nth)``: a factor for the clip (0 = no sound); ``nth``
    counts how often that line was asked for before."""

    name, seed = "fake", 5

    def __init__(self, length=lambda text, nth: 1.0):
        self.length, self.asked = length, {}

    def natural_wpm(self, voice):
        return 200.0

    def synthesize_many(self, reqs):
        out = []
        for text, _voice, _speed in reqs:
            nth = self.asked.get(text, 0)
            self.asked[text] = nth + 1
            secs = count_words(text).syllabic_words / 200 * 60 * self.length(text, nth)
            noise = 0.1 * np.random.default_rng(nth).standard_normal(int(secs * SR))
            out.append(SynthesisResult(noise.astype(np.float32), SR))
        return out


@pytest.fixture
def all_speech(monkeypatch):
    monkeypatch.setattr(
        pacing, "detect_speech", lambda a, sr: SpeechSegments([(0.0, len(a) / sr)], len(a) / sr)
    )


def _pace(text, tts, wpm=200.0):
    script = parse_script(text)
    voices = {s: f"voice of {s}" for s in script.speakers}
    cfg = PacingConfig(target_wpm=wpm, min_engine_speed=1.0, max_engine_speed=1.0)
    return pace_take(script, voices, cfg, tts=tts, log=lambda s: None)


@pytest.mark.parametrize("text, where", [
    ("BY MR. HARRIS:\nQ. Where were you?\nA. Nowhere at all.\n", r"line 3 of the script \(A\.\)"),
    ("Nowhere at all.\n", r"line 1 of the script \(narration\)"),
])  # fmt: skip
def test_a_line_without_sound_is_named_by_its_line_in_the_answer_key(all_speech, text, where):
    mute = Voice(lambda text, nth: 0.0 if "Nowhere" in text else 1.0)
    with pytest.raises(UserError, match=where):
        _pace(text, mute)


@pytest.mark.parametrize("first, second, kept", [
    (0.4, 0.9, 0.9),  # the new one is nearer the voice's usual pace
    (0.5, 3.0, 0.5),  # ...or farther off the other way: three times too long
    (0.5, 0.0, 0.5),  # ...or has no sound at all
])  # fmt: skip
def test_of_two_samples_of_a_line_the_one_nearest_the_usual_pace_is_kept(
    all_speech, first, second, kept
):
    cut = LONG[2] + "."
    tts = Voice(lambda text, nth: (first, second)[min(nth, 1)] if text == cut else 1.0)
    text = "".join(f"Q. And what happened after that, please?\nA. {a}.\n" for a in LONG)
    (line,) = [u for u in _pace(text, tts).utterances if u.text == cut]
    natural_s = line.words / 200 * 60
    assert tts.asked[cut] == 2
    assert (line.end_s - line.start_s) * line.stretch == pytest.approx(natural_s * kept, rel=0.05)


@pytest.mark.parametrize("answers, cut", [
    (LONG + tuple(f"{a} that day" for a in LONG), ""),  # a fast talker isn't cut short
    (LONG, LONG[2]),  # a line with words missing still goes by slower than the fast talker
])  # fmt: skip
def test_a_line_is_called_cut_short_by_its_own_voices_pace_not_the_other_voices(
    all_speech, answers, cut
):
    asks = [f"Would you please tell the court what happened at {n} that evening?"
            for n in ("six", "seven", "eight", "nine", "ten")]  # fmt: skip
    tts = Voice(lambda text, nth: 0.5 if text in asks else 0.3 if text == "Yes." else
                0.58 if text == f"{cut}." and nth == 0 else 1.0)  # fmt: skip
    asked = [*asks, *(f"And number {n}?" for n in range(5))]
    lines = [f"Q. {q}\nA. {a}.\n" for q, a in zip(asked, answers, strict=False)]
    _pace("".join(lines) + "Q. All of it?\nA. Yes.\n", tts)
    assert {text: n for text, n in tts.asked.items() if n > 1} == ({f"{cut}.": 2} if cut else {})


def test_a_voice_with_nothing_to_measure_keeps_its_speed_and_isnt_recorded_again(all_speech):
    class Free(Voice):
        speed_model = pacing.KOKORO_SPEED_MODEL

    tts = Free(lambda text, nth: 0.0 if text == "--" else 1.0)
    script = parse_script("".join(f"A. {a}.\n" for a in LONG) + "THE COURT: --\n")
    take = pace_take(script, {"A": "witness", "THE COURT": "judge"}, PacingConfig(target_wpm=200),
                     tts=tts, log=lambda s: None)  # fmt: skip
    assert tts.asked["--"] == 1 and take.high_speed_voices == []


# --- scripts: who speaks, and the answer key ---------------------------------------------------
@pytest.mark.parametrize("line, turn", [
    ("THE COURT:", True), ("MS. OKAFOR:", True), ("BY MR. HARRIS:", True), ("A. Yes.", True),
    ("THE COURT: Sit down.", True), ("the court said so", False), ("BY MR. HARRIS", False),
])  # fmt: skip
def test_a_line_that_starts_a_turn_is_known_by_its_label(line, turn):
    assert starts_turn(line) is turn


@pytest.mark.parametrize("typed, key", [
    # the last examiner named is the one asking
    ("BY MR. HARRIS:\nQ.\nBY MS. OKAFOR:\nQ. Where?\nA. Home.\n",
     "BY MS. OKAFOR:\nQ. Where?\nA. Home.\n"),
    # two empty labels in a row don't lose the examiner's line
    ("BY MR. HARRIS:\nQ.\nTHE COURT:\nQ. Where?\nA. Home.\n",
     "BY MR. HARRIS:\nQ. Where?\nA. Home.\n"),
    # without its colon, in the middle of an examination
    ("Q. Where?\nA. Home.\nBY MS. OKAFOR\nQ. When?\nA. Late.\n",
     "Q. Where?\nA. Home.\nBY MS. OKAFOR:\nQ. When?\nA. Late.\n"),
    # ...and when that question is the script's last line
    ("Q. Where?\nA. Home.\nBY MS. OKAFOR\nQ. When?\n",
     "Q. Where?\nA. Home.\nBY MS. OKAFOR:\nQ. When?\n"),
    # an empty label in the middle doesn't end the script
    ("Q. Where?\nTHE COURT:\nQ. When?\nA. Late.\n", "Q. Where?\nQ. When?\nA. Late.\n"),
])  # fmt: skip
def test_labels_without_words_never_cost_a_line_or_an_examiner(typed, key):
    script = parse_script(typed)
    assert script.answer_key() == key
    if "OKAFOR" in key:
        assert [t.speaker for t in script.turns if t.role == "Q"][-1] == "MS. OKAFOR"


def test_a_line_that_ends_the_script_with_an_attorneys_name_stays_speech():
    assert parse_script("Q. Who?\nA. It was\nBY MR. HARRIS\n").turns[-1].text == (
        "It was BY MR. HARRIS")  # fmt: skip


def test_a_default_voice_given_to_the_judge_by_hand_isnt_also_the_witnesss():
    from steno_dictation.pipeline import assign_voices

    got = assign_voices(["Q", "A", "THE COURT"], {"THE COURT": "af_heart"})
    assert got["THE COURT"] == "af_heart" and len(set(got.values())) == 3


def test_a_lettered_point_in_a_jury_charge_isnt_a_witnesss_answer():
    text = "You must decide two things.\nA.\nWhether the door was open.\n"
    assert {t.speaker for t in parse_script(text).turns} == {
        t.speaker for t in parse_script("You must decide two things.\n").turns
    }


# --- export ------------------------------------------------------------------------------------
def _export(take, folder, **kw) -> TakeFiles:
    export.export_take(take, folder, validate.timeline_windows(take), 130.0, **{"mp3": False, **kw})
    return TakeFiles(folder)


@pytest.mark.parametrize("method, says", [
    (CountMethod.ACTUAL, "(written words)"), (CountMethod.SYLLABIC, "(NCRA words: 1.4 syllables"),
])  # fmt: skip
def test_the_report_says_which_words_the_speed_counts(tmp_path, method, says):
    take, _ = spoken(["Q. Where were you that night?"], method=method)
    report = _export(take, tmp_path / "t").report.read_text(encoding="utf-8")
    assert f"**120 WPM** {says}" in report


def test_a_length_just_under_a_minute_is_never_sixty_seconds(tmp_path):
    take, _ = spoken(["Q. Where were you that night?"])
    take.utterances[-1].end_s = take.utterances[0].start_s + 119.97
    report = _export(take, tmp_path / "t").report.read_text(encoding="utf-8")
    assert "(first word to last word): 2:00.0" in report


def test_the_report_times_each_gap_in_the_audio_file(tmp_path):
    from steno_dictation.pipeline.validate import AsrValidation

    take, _ = spoken(["Q. Where were you that night?"])
    gaps = [Gap(1, "Q.", 3, 49.0, "one two three"), Gap(7, "", 4, 3590.0, "four words of it")]
    asr = AsrValidation(validate.timeline_windows(take), 0.1, 0.9, "", "cpu", gaps)
    files = _export(take, tmp_path / "t", asr=asr, intro=np.zeros(10 * SR, np.float32))
    report = files.report.read_text(encoding="utf-8")
    assert "line 1 (Q.), at 0:59: 3 words: “one two three”" in report
    assert "line 7, at 60:00: 4 words" in report


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps an open file from being replaced")
def test_after_a_locked_mp3_making_the_recording_again_replaces_it(tmp_path, monkeypatch):
    """Outside a job (`steno take`): the MP3 was open in a player, so the new WAV was saved and
    the message said to close the player and make the recording again. The same settings make the
    same audio, so that was "nothing changed", and the old MP3 stayed beside the new answer key."""

    def mp3(wav, out):
        out.write_bytes(hashlib.sha256(wav.read_bytes()).digest())

    monkeypatch.setattr(export, "write_mp3", mp3)
    monkeypatch.setattr(export, "DELETE_WAITS_S", ())
    files = _export(spoken(["Q. Where were you?"])[0], tmp_path / "t", mp3=True)
    files.video.write_bytes(b"old video")
    first = files.mp3.read_bytes()
    new, _ = spoken(["Q. Where were you that whole night?"])
    with files.mp3.open("rb"), pytest.raises(UserError, match="still the old one"):
        _export(new, files.folder, mp3=True)
    files = _export(new, files.folder, mp3=True)  # the player is closed
    again = files.mp3.read_bytes()
    assert again != first and again == hashlib.sha256(files.wav.read_bytes()).digest()
    assert not files.video.exists()  # made from the old audio too
    files.video.write_bytes(b"new video")
    files = _export(new, files.folder, mp3=True)  # the speech check saves it again: all kept
    assert files.video.read_bytes() == b"new video"


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps an open file from being deleted")
def test_an_open_video_survives_its_recording_being_made_again_at_another_speed(
    tmp_path, monkeypatch
):
    """Another speed is another name: taking it would delete the files under the old one."""
    monkeypatch.setattr(export, "DELETE_WAITS_S", ())
    lines = ["Q. Where were you?", "A. At home."]
    folder = tmp_path / "job" / "recordings" / "r1"
    files = _export(spoken(lines)[0], folder)
    old = [files.mp3, files.video]
    for f in old:
        f.write_bytes(b"made from the first audio")
    with files.video.open("rb"):
        files = _export(spoken(lines, secs=0.3, target_wpm=200)[0], folder)
    assert all(f.read_bytes() == b"made from the first audio" for f in old)
    assert files.video not in old and files.answer_key.is_file()


def test_a_new_recording_has_not_been_remade(tmp_path):
    take, _ = spoken(["Q. Where were you?"])
    files = _export(take, tmp_path / "t")
    export.write_render(files, take, "fp", "text", 0, checked=True)
    assert export.read_render(files)["remakes"] == 0


# --- the engine worker -------------------------------------------------------------------------
@pytest.fixture
def quiet_worker(monkeypatch, tmp_path):
    """A worker that never answers, and a clock that moves ``tick`` seconds at each look."""
    monkeypatch.setattr(worker_mod, "LOG_DIR", tmp_path)
    w = worker_mod.EngineWorker("qwen3tts")
    clock = SimpleNamespace(now=0.0, tick=30.0, killed=0)

    def monotonic():
        clock.now += clock.tick
        return clock.now

    monkeypatch.setattr(worker_mod, "time",
                        SimpleNamespace(monotonic=monotonic, strftime=lambda f: ""))  # fmt: skip
    w._lines, w.poll_s = queue.Queue(), 0.001
    w._proc = SimpleNamespace(kill=lambda: setattr(clock, "killed", clock.killed + 1))
    yield w, clock
    w._proc = None


def test_a_stuck_engine_is_stopped_after_its_limit_and_the_error_says_how_long(quiet_worker):
    w, clock = quiet_worker
    with pytest.raises(worker_mod.WorkerTimeout, match=r"nothing for 15 minutes"):
        w._readline()
    assert clock.killed == 1 and 900 <= clock.now <= 1000


def test_time_the_computer_slept_isnt_an_engine_gone_quiet(quiet_worker):
    w, clock = quiet_worker
    looks = []

    def nap(timeout):
        looks.append(timeout)
        clock.tick = 8 * 3600.0 if len(looks) == 3 else 30.0  # the lid was closed for a night
        if len(looks) == 10:
            return "{}\n"
        raise queue.Empty

    w._lines = SimpleNamespace(get=nap)
    assert w._readline() == "{}\n" and clock.killed == 0


@pytest.mark.parametrize("engine, says", [("imagegen", "picture"), ("qwen3tts", "voice"),
                                          ("chatterbox", "voice")])  # fmt: skip
def test_the_slow_processor_warning_names_the_engine_it_is_about(
    monkeypatch, tmp_path, engine, says
):
    said = []
    monkeypatch.setattr(worker_mod, "warning_hooks", [said.append])
    monkeypatch.setattr(worker_mod, "LOG_DIR", tmp_path)
    monkeypatch.setattr(worker_mod, "ENGINES_DIR", tmp_path)
    monkeypatch.setattr(worker_mod, "engine_python", lambda e: tmp_path)
    monkeypatch.setattr(worker_mod, "_offline", lambda e: {})
    proc = SimpleNamespace(stdout=[], pid=1, poll=lambda: 0, returncode=0)
    monkeypatch.setattr(worker_mod.subprocess, "Popen", lambda *a, **k: proc)
    w = worker_mod.EngineWorker(engine)
    monkeypatch.setattr(w, "call", lambda op: {"device": "cpu"})
    w.start()
    w.close()
    assert len(said) == 1 and said[0].startswith(f"The {says} engine is running on the processor")


def test_the_picture_model_loads_offline_only_when_every_large_file_is_there(monkeypatch, tmp_path):
    """As the real download has them (2027-01-01). One gone, and the engine must go online."""
    files = [*(f"text_encoder/model-0000{n}-of-00003.safetensors" for n in (1, 2, 3)),
             *(f"transformer/diffusion_pytorch_model-0000{n}-of-00003.safetensors"
               for n in (1, 2, 3)), "vae/diffusion_pytorch_model.safetensors"]  # fmt: skip
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setattr(installer, "INSTALLED", True)
    monkeypatch.setattr(installer, "model_downloaded", lambda engine: True)
    copy = installer.model_snapshots(installer.ENGINE_MODELS["imagegen"][0]) / "abc"
    for name in files:
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        (copy / name).touch()
    assert worker_mod._offline("imagegen") == {"HF_HUB_OFFLINE": "1"}
    for name in files:
        (copy / name).unlink()
        assert worker_mod._offline("imagegen") == {}, name
        (copy / name).touch()


def test_an_engines_python_is_where_an_environment_on_this_system_has_it():
    here = Path(sys.executable).relative_to(sys.prefix)  # this program's own environment
    assert worker_mod.engine_python("qwen3tts").parent.name == here.parent.name


# --- checks before a run -----------------------------------------------------------------------
JOB = "name: p\nidea: x\nengine: qwen3tts\nvariants: [{wpm: 180, minutes: 5}]\n"
DRAFTS = "name: p\nidea: x\nvariants: []\ndrafts: [{name: qa}]\n"
UP = rec.OllamaStatus(True, "h", models=(SimpleNamespace(name="gemma4:26b"),))
RTX = Hardware("Windows", "cpu", 8, 16, 32.0, (GpuInfo(0, "RTX", 32.0, "580"),))


def _no_card(ram_gb=32.0) -> Hardware:
    return Hardware("Windows", "cpu", 8, 16, ram_gb, ())


@pytest.fixture
def ready(monkeypatch):
    """Engines, models, and keys in place; most of the graphics card's memory in use."""
    from steno_dictation import credentials
    from steno_dictation.service import rental

    monkeypatch.setattr(rec, "engine_installed", lambda spec: True)
    monkeypatch.setattr(pf, "_hf_cached", lambda repo: True)
    monkeypatch.setattr(pf, "_free_gb", lambda path: 500.0)
    monkeypatch.setattr(pf, "_vram_used_by_others", lambda: 20.0)
    monkeypatch.setattr(credentials, "key_status", lambda who: SimpleNamespace(secret="set"))
    monkeypatch.setattr(rental, "check", lambda job, out_dir, remake=False: ([], []))
    return monkeypatch


@pytest.mark.parametrize("job, scripts_only, warned", [
    (JOB, False, True),  # the voices need the card
    (DRAFTS, True, True),  # so does a writer on this computer
    (DRAFTS + "llm: {provider: anthropic}\n", True, False),  # a cloud writer doesn't...
    (DRAFTS + "llm: {provider: openai}\n", True, False),
    (DRAFTS + "llm: {provider: anthropic}\n", False, False),  # a whole run with no recordings
    (JOB + "compute: runpod\n", False, True),  # a rented GPU's voices: only the writer is here
    (JOB + "compute: runpod\nllm: {provider: anthropic}\n", False, False),
    (JOB + "compute: runpod\nllm: {provider: openai}\n", False, False),
])  # fmt: skip
def test_a_busy_card_is_mentioned_only_when_the_run_uses_the_card(
    ready, tmp_path, job, scripts_only, warned
):
    """A run that only writes scripts, with Claude or ChatGPT, was asked about the other programs
    on the graphics card."""
    got = pf.check(parse_job(job), tmp_path, scripts_only=scripts_only, hardware=RTX, ollama=UP)
    assert got.ok
    assert [("Other programs are using 20 GB" in w) for w in got.warnings] == [True] * warned


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_without_a_card_a_cloud_writer_isnt_called_slow(ready, tmp_path, provider):
    job = parse_job(JOB + f"llm: {{provider: {provider}}}\n")
    got = pf.check(job, tmp_path, hardware=_no_card())
    assert got.ok and len(got.warnings) == 1 and "recordings are made on" in got.warnings[0]


def test_memory_that_couldnt_be_read_isnt_called_too_little(ready, tmp_path):
    def says_memory(gb):
        warnings = pf.check(parse_job(JOB), tmp_path, hardware=_no_card(gb), ollama=UP).warnings
        return any("of memory, which may be too little" in w for w in warnings)

    assert says_memory(8.0) and not says_memory(0.0) and not says_memory(32.0)


@pytest.mark.parametrize("image", ["", "someone/worker"])
def test_a_rented_card_is_suggested_only_when_one_can_be_rented(ready, tmp_path, image):
    from steno_dictation.service import runpod

    ready.setattr(runpod, "IMAGE", image)
    got = pf.check(parse_job(JOB), tmp_path, hardware=_no_card(), ollama=UP)
    assert ("see Rent a GPU" in got.warnings[0]) is bool(image)


@pytest.fixture
def network(monkeypatch):
    """Addresses that each take some seconds to answer (None: never)."""
    net = SimpleNamespace(now=100.0, hosts={}, asked=[])

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def connect(address, timeout):
        host, _port = address  # as socket.create_connection takes it
        net.asked.append(host)
        needs = net.hosts[host]
        net.now += timeout if needs is None else min(needs, timeout)
        if needs is None or needs > timeout:
            raise TimeoutError("timed out")
        return Conn()

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(pf, "time", SimpleNamespace(monotonic=lambda: net.now))
    monkeypatch.setattr(pf, "socket", SimpleNamespace(
        SOCK_STREAM=1, create_connection=connect,
        getaddrinfo=lambda *a, **k: [(0, 0, 0, "", (h, 443, 0, 0) if ":" in h else (h, 443))
                                     for h in net.hosts]))  # fmt: skip
    return net


@pytest.mark.parametrize("hosts, reached", [
    ({"10.0.0.1": 2.0}, True),  # slow, but inside the 3 seconds
    ({"10.0.0.1": 4.0}, False),
    ({"2001:db8::1": None, "10.0.0.1": 1.0}, True),  # IPv6 leads nowhere: IPv4 gets its turn
    ({"2001:db8::1": 1.0}, True),
])  # fmt: skip
def test_a_slow_or_half_working_network_still_counts_as_online(network, hosts, reached):
    network.hosts = hosts
    assert pf.online(timeout=3.0) is reached
    assert network.asked == list(hosts) and network.now <= 103.0


def test_the_models_and_the_recordings_must_fit_on_the_disk_together(ready, tmp_path):
    """Each fits alone: the run would stop hours in, after the download filled the disk."""
    ready.setattr(pf, "_hf_cached", lambda repo: "Qwen" not in repo)  # 4.5 GB to download
    ready.setattr(pf, "online", lambda: True)
    ready.setattr(pf, "CACHE_DIR", tmp_path / "cache")
    hours = ", ".join(f"{{wpm: {wpm}, minutes: 60}}" for wpm in (160, 180, 200, 220, 240))
    job = parse_job(f"name: p\nidea: x\nvariants: [{hours}]\n")  # about 12 GB
    ready.setattr(pf, "_free_gb", lambda path: 16.0)
    (problem,) = pf.check(job, tmp_path / "out", hardware=RTX, ollama=UP).problems
    assert "about 18.5 GB" in problem and "16.0 GB is free" in problem
    ready.setattr(pf, "_free_gb", lambda path: 24.0)
    assert pf.check(job, tmp_path / "out", hardware=RTX, ollama=UP).ok

    ready.setattr(pf, "_free_gb", lambda path: 10.0)  # not even the recordings: said once
    (problem,) = pf.check(job, tmp_path / "out", hardware=RTX, ollama=UP).problems
    assert "for these recordings" in problem
    ready.setattr(pf, "_free_gb", lambda path: 16.0)
    ready.setattr(pf, "CACHE_DIR", Path("//server/share/cache"))  # on another disk: both fit
    assert pf.check(job, tmp_path / "out", hardware=RTX, ollama=UP).ok


def test_a_run_that_only_records_a_ready_script_is_told_theres_no_graphics_card(ready, tmp_path):
    script = tmp_path / "s.txt"
    script.write_text("Q. Where were you?\nA. At home.\n", encoding="utf-8")
    text = f"name: p\nengine: qwen3tts\nvariants: [{{wpm: 180, script: '{script.as_posix()}'}}]\n"
    got = pf.check(parse_job(text), tmp_path, hardware=_no_card())
    assert got.ok and "recordings are made on the processor" in "".join(got.warnings)


# --- problem reports ---------------------------------------------------------------------------
@pytest.mark.parametrize("short, other, hidden", [
    ("CHRIST~1", "CHRIST~2", True), ("JON~1", "JON~2", True),
    ("AL~1", "AL~2", False),  # too short to tell from a word
])  # fmt: skip
def test_a_report_hides_every_short_form_of_the_name(monkeypatch, short, other, hidden):
    from steno_dictation.service import report

    monkeypatch.setattr(report, "_short_path", lambda p: rf"C:\Users\{short}")
    monkeypatch.setenv("USERNAME", "someone")
    out = report._scrub(rf"opened D:\{other}\x.txt by Christian")
    assert (other not in out) is hidden and out.endswith("by Christian")


def test_a_report_hides_the_home_folders_name_wherever_it_is(monkeypatch):
    """The sign-in name isn't always the folder's (a renamed account): a path on another drive
    still showed the folder's name."""
    from steno_dictation.service import report

    monkeypatch.setattr(report.Path, "home", lambda: Path(r"C:\Users\christopher"))
    monkeypatch.setattr(report, "_short_path", lambda p: r"C:\Users\CHRIST~1")
    monkeypatch.setenv("USERNAME", "Smith")
    assert "hristopher" not in report._scrub(r"D:\OneDrive\Christopher\fire.yaml not found")


@pytest.mark.skipif(os.name != "nt", reason="8.3 names are Windows'")
def test_the_short_form_of_a_folder_leads_to_the_folder(tmp_path):
    from steno_dictation.service import report

    folder = tmp_path / "Christopher Jonathan Smith"
    folder.mkdir()
    short = report._short_path(folder)  # the same as the long one if this disk makes none
    assert short and os.path.samefile(short, folder)
    assert report._short_path(tmp_path / "not there") == ""


# --- Setup's downloads -------------------------------------------------------------------------
@pytest.mark.parametrize("there", ["aaa:1b", "zzz:70b"])
def test_another_writer_doesnt_stand_in_for_the_one_chosen(tmp_path, monkeypatch, there):
    status = SimpleNamespace(running=True, models=[SimpleNamespace(name=there)])
    monkeypatch.setattr(rec, "ollama_status", lambda: status)
    pulled = []
    monkeypatch.setattr(installer, "pull_model", lambda name, on_progress: pulled.append(name))
    got = firstrun.get_writer("gemma4:26b", firstrun.Progress(tmp_path / "p.txt", 1))
    assert got == "ok" and pulled == ["gemma4:26b"]


def test_a_writers_download_of_unknown_size_shows_no_percentage(tmp_path, monkeypatch):
    status = SimpleNamespace(running=True, models=[])
    monkeypatch.setattr(rec, "ollama_status", lambda: status)
    shown = []

    def pull(name, on_progress):
        for frac in (None, 1.0):
            on_progress("pulling", frac)
            shown.append((tmp_path / "p.txt").read_text(encoding="utf-8").split()[2])

    monkeypatch.setattr(installer, "pull_model", pull)
    firstrun.get_writer("gemma4:26b", firstrun.Progress(tmp_path / "p.txt", 1))
    assert shown == ["-1", "1000"]


def test_an_engine_installed_next_to_its_model_counts_as_done_not_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "engine_state", lambda e: "repair")
    monkeypatch.setattr(installer, "engine_sync", lambda e: f"sync {e}")
    monkeypatch.setattr(installer, "model_downloaded", lambda e: True)  # kept from before
    ran = []
    monkeypatch.setattr(installer, "run", lambda cmd, on_line: ran.append(cmd) or 0)
    progress = firstrun.Progress(tmp_path / "p.txt", 1)
    assert firstrun.get_engine("qwen3tts", "Voices", progress) == "ok"
    assert ran == ["sync qwen3tts"]


def test_only_the_missing_runtimes_exit_code_gets_its_explanation():
    assert installer.why_stopped(installer.NOT_LOADING)
    assert installer.why_stopped(0xC000013A) == ""  # closed, or Ctrl+C


def test_an_environments_python_is_read_from_its_home_line(tmp_path):
    def there(*lines):
        (tmp_path / "pyvenv.cfg").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return installer._python_there(tmp_path)

    gone = f"home = {tmp_path / 'gone'}"
    assert there("command = C:\\x\\python.exe -m venv", "version_info = 3.12", f"Home = {tmp_path}")
    assert not there(f"executable = {tmp_path}", f"prompt = {tmp_path}", gone)


# --- what's missing, what suits this computer, and updates -------------------------------------
def test_the_missing_voice_engine_is_the_one_recordings_use_with_its_whole_download(monkeypatch):
    from steno_dictation.service import runpod

    monkeypatch.setattr(runpod, "IMAGE", "someone/worker")  # renting works, but isn't chosen here
    asked = []
    monkeypatch.setattr(rec, "engine_installed", lambda spec: asked.append(spec.id) and False)
    need = missing.voices(runpod_only=False)
    assert asked == ["qwen3tts"] and need.where == "setup"
    both = installer.ENGINE_SIZES_GB["qwen3tts"] + installer.MODEL_SIZES_GB["qwen3tts"]
    assert f"about {both:.0f} GB" in need.text


def test_writers_say_whether_they_run_here_or_online():
    here = SimpleNamespace(name="gemma4:26b", size_bytes=18e9, cloud=False)
    online = SimpleNamespace(name="gpt-oss:120b-cloud", size_bytes=0, cloud=True)
    status = rec.OllamaStatus(True, "h", "1", (here, online))
    got = {c.model: c for c in rec.llm_choices(RTX, status, {})}
    assert got["gemma4:26b"].label == "gemma4:26b (18 GB, on this computer)"
    assert got["gpt-oss:120b-cloud"].label == "gpt-oss:120b-cloud (online)"


def test_with_two_cards_the_first_is_the_one_judged():
    first, second = GpuInfo(0, "RTX 5090", 32.0, "580"), GpuInfo(1, "GTX 1030", 2.0, "580")
    hw = Hardware("Windows", "cpu", 8, 16, 32.0, (first, second))
    assert hw.gpu == first and hw.vram_gb == 32.0


@pytest.mark.parametrize("status", [410, 500, 503])
def test_a_github_in_trouble_isnt_taken_for_no_new_version(monkeypatch, status):
    import httpx

    from steno_dictation.service import updates

    def get(url, **kw):
        return httpx.Response(status, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    with pytest.raises(httpx.HTTPStatusError):
        updates.check("o/r")


def test_paths_made_absolute_leave_the_rest_of_the_job_as_it_was(tmp_path):
    from steno_dictation.service.jobservice import absolute_paths

    text = "name: José\nvariants:\n- wpm: 200\n  script: a.txt\n- {wpm: 180}\nidea: fire\n"
    got = absolute_paths(text, tmp_path)
    assert got.index("name: José") < got.index("variants") < got.index("idea: fire")
    assert parse_job(got).variants[0].script == str((tmp_path / "a.txt").resolve())
    assert json.dumps(got).count("script") == 1


def test_a_recording_without_a_script_file_isnt_given_a_folder_as_one(tmp_path):
    from steno_dictation.service.jobservice import absolute_paths

    text = "name: p\nidea: fire\nvariants:\n- {wpm: 180, script: ''}\n"
    assert absolute_paths(text, tmp_path) == text


def test_the_download_message_asks_for_the_space_it_needs(ready, tmp_path):
    """It said "about 4 GB, and only 6.3 GB is free"."""
    ready.setattr(pf, "_hf_cached", lambda repo: "Qwen" not in repo)
    ready.setattr(pf, "online", lambda: True)
    ready.setattr(pf, "_free_gb", lambda path: 6.3)
    job = parse_job("name: p\nidea: x\nvariants: [{wpm: 180, minutes: 1}]\n")
    (problem,) = pf.check(job, tmp_path / "out", hardware=RTX, ollama=UP).problems
    assert "about 6.5 GB of free space, and 6.3 GB is free" in problem
