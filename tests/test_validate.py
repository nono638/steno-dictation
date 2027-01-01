import numpy as np
import pytest

from steno_dictation.pipeline.pacing import PacingConfig, PlacedUtterance, Take
from steno_dictation.pipeline.script import parse_script
from steno_dictation.pipeline.validate import (
    WindowStats,
    heard_times,
    rolling_wpm,
    timeline_windows,
)


def make_take(texts_words_spans):
    script = parse_script("\n".join(f"Q. {t}" for t, _, _ in texts_words_spans))
    utts = [
        PlacedUtterance(i, i, "Q", "v", t, w, 1.0, 1.0, s, e)
        for i, (t, w, (s, e)) in enumerate(texts_words_spans)
    ]
    return Take(
        audio=np.zeros(10, np.float32),
        sample_rate=24000,
        script=script,
        config=PacingConfig(target_wpm=120),
        utterances=utts,
        pause_kinds=[],
        pauses_s=[],
        words=sum(w for _, w, _ in texts_words_spans),
        budget_text="",
        pauses_feasible=True,
        stretch_clamped=0,
        high_speed_voices=[],
    )


def test_heard_times_uses_key_counts_and_interpolates_deletions():
    take = make_take([("one two three four", 4.0, (0.0, 2.0))])
    heard = [(0.0, 0.5, "one"), (0.5, 1.0, "two"), (1.5, 2.0, "four")]  # "three" deleted
    events, wer, matched = heard_times(take, heard)
    assert [w for _, _, w in events] == [1.0, 1.0, 1.0, 1.0]  # counts from the key
    assert [t for t, _, _ in events] == pytest.approx([0.25, 0.75, 1.25, 1.75])
    assert wer == pytest.approx(0.25) and matched == pytest.approx(0.75)


def test_timeline_windows_on_exact_take():
    # 60 s of speech at 120 WPM as 2 s utterances of 4 words
    spans = [("a b c d", 4.0, (2.0 * i, 2.0 * i + 2.0)) for i in range(30)]
    ws = timeline_windows(make_take(spans))
    assert ws.passed and np.allclose(ws.wpm, 120)
    assert ws.starts[0] == 0.0 and len(ws.starts) == 31


def test_heard_times_splits_syllabic_counts_and_counts_only_exact_matches():
    take = make_take([("one two three four", 5.0, (0.0, 2.0))])  # 5 syllabic words
    heard = [(0.0, 0.5, "won"), (0.5, 1.0, "too"), (1.0, 1.5, "three"), (1.5, 2.0, "four")]
    events, wer, matched = heard_times(take, heard)
    assert [w for _, _, w in events] == [1.25] * 4
    assert wer == pytest.approx(0.5) and matched == pytest.approx(0.5)  # sound-alikes don't


def test_timeline_windows_cover_first_word_to_last_word():
    spans = [("a b c d", 4.0, (0.5 + 2.0 * i, 2.5 + 2.0 * i)) for i in range(30)]
    ws = timeline_windows(make_take(spans))
    assert ws.starts[0] == 0.5 and ws.starts[-1] == pytest.approx(30.5) and len(ws.starts) == 31


def test_window_summary_reports_the_worst_window_and_the_share_in_tolerance():
    wpm = np.array([202.4, 210.04, 230.06, 150.46, 260.07, 119.13])
    ws = WindowStats(np.arange(6.0), wpm, target=200, tolerance=0.12)
    assert not ws.passed and ws.in_tolerance_frac == pytest.approx(2 / 6)
    assert ws.summary() == {
        "windows": 6, "min_wpm": 119.1, "max_wpm": 260.1, "mean_wpm": 195.4,
        "max_abs_dev_pct": 40.4, "in_tolerance_pct": 33.3, "passed": False,
    }  # fmt: skip


def test_a_single_window_in_tolerance_passes_and_no_windows_never_do():
    assert WindowStats(np.zeros(1), np.array([210.0]), 200, 0.12).passed
    empty = WindowStats(np.zeros(0), np.zeros(0), 200, 0.12)
    assert not empty.passed and empty.in_tolerance_frac == 0.0


def test_rolling_wpm_counts_a_heard_word_in_the_window_it_starts():
    """ASR words are points: one at a window's start belongs to it, one at its end doesn't."""
    points = [(float(t), float(t), 3.0) for t in range(60)]
    starts, wpm = rolling_wpm(points, (0.0, 60.0))
    assert len(starts) == 31 and np.allclose(wpm, 180)


def test_rolling_wpm_splits_short_events_that_straddle_a_window_edge():
    halves = [(0.5 * k, 0.5 * k + 0.5, 1.0) for k in range(120)]  # 120 WPM
    _, wpm = rolling_wpm(halves, (0.0, 60.0), step_s=0.25)
    assert np.allclose(wpm, 120)
    # words are spread evenly over an event: cutting events into tenths changes nothing
    uneven = [(s, e, 1.0 + k % 7) for k, (s, e, _) in enumerate(halves)]
    tenths = [(s + (e - s) * i / 10, s + (e - s) * (i + 1) / 10, w / 10)
              for s, e, w in uneven for i in range(10)]  # fmt: skip
    span = (0.0, 60.0)
    assert np.allclose(rolling_wpm(uneven, span, step_s=0.25)[1],
                       rolling_wpm(tenths, span, step_s=0.25)[1])  # fmt: skip


def test_speech_only_wpm_divides_by_the_time_spent_speaking(monkeypatch):
    from steno_dictation.audio.vad import SpeechSegments
    from steno_dictation.pipeline import validate

    take = make_take([("a b c d", 100.0, (0.0, 40.0))])
    monkeypatch.setattr(validate, "detect_speech", lambda a, sr: SpeechSegments([(0, 30)], 40.0))
    assert validate.speech_only_wpm(take) == pytest.approx(200)
    monkeypatch.setattr(validate, "detect_speech", lambda a, sr: SpeechSegments([], 0.0))
    assert np.isnan(validate.speech_only_wpm(take))


def test_a_take_fifteen_percent_slow_fails_the_default_tolerance():
    spans = [("a b c d", 3.4, (2.0 * i, 2.0 * i + 2.0)) for i in range(30)]  # 102 of 120 WPM
    ws = timeline_windows(make_take(spans))
    assert not ws.passed and ws.in_tolerance_frac == 0.0


# --- words the speech check didn't hear (2026-11-11): a warning, never a failure ---------------

LINES = [
    "BY MR. SMITH:",
    "Q. Where were you on the night of March 4th, 1985?",
    "A. I was at home with my sister and her two children.",
    "THE COURT: Overruled. Dr. Van der Berg may answer.",
]


def spoken_take(lines=LINES, secs_per_word=0.5):
    """A take of ``lines`` with every word ``secs_per_word`` long, and what a perfect speech
    recognizer would hear: (start, end, word) for each word spoken."""
    script = parse_script("\n".join(lines))
    utts, heard, t = [], [], 0.0
    for i, u in enumerate(script.utterances):
        words = u.text.split()
        for w in words:
            heard.append((t, t + secs_per_word, w))
            t += secs_per_word
        utts.append(PlacedUtterance(i, u.turn_index, u.speaker, "v", u.text, float(len(words)),
                                    1.0, 1.0, t - secs_per_word * len(words), t))  # fmt: skip
        t += 0.5
    take = make_take([("x", 1.0, (0.0, 1.0))])
    take.script, take.utterances = script, utts
    take.words = sum(u.words for u in utts)
    return take, heard


def without(heard, *drop):
    return [h for h in heard if h[2] not in drop]


def test_three_or_more_key_words_in_a_row_not_heard_are_a_gap():
    from steno_dictation.pipeline.validate import check_heard

    take, heard = spoken_take()
    assert check_heard(take, heard).gaps == []
    gaps = check_heard(take, without(heard, "with", "my", "sister", "and")).gaps
    assert len(gaps) == 1
    g = gaps[0]
    assert (g.line, g.designation, g.words, g.text) == (3, "A.", 4, "with my sister and")
    at = next(s for s, _, w in heard if w == "with")
    assert g.at_s == pytest.approx(at, abs=0.5)  # between the words heard either side


def test_garbled_words_count_like_missing_ones_and_two_in_a_row_are_not_a_gap():
    from steno_dictation.pipeline.validate import check_heard

    take, heard = spoken_take()
    garbled = [(s, e, {"home": "hum", "with": "wit", "my": "mob"}.get(w, w)) for s, e, w in heard]
    (g,) = check_heard(take, garbled).gaps
    assert (g.line, g.words, g.text) == (3, 3, "home with my")
    assert check_heard(take, without(heard, "with", "my")).gaps == []


def test_whisper_slips_on_one_name_or_number_are_not_gaps():
    """A year heard as another year is three spelled-out words but one word of the key; a
    name run together ("Vanderberg") is close enough in spelling to be the same words."""
    from steno_dictation.pipeline.validate import check_heard

    take, heard = spoken_take()
    slips = {"4th,": "4", "1985?": "2003?", "Van": "Vanderberg"}
    heard = [(s, e, slips.get(w, w)) for s, e, w in heard if w not in ("der", "Berg")]
    assert check_heard(take, heard).gaps == []


def test_gaps_go_across_lines():
    from steno_dictation.pipeline.validate import check_heard

    take, heard = spoken_take()
    (g,) = check_heard(take, without(heard, "two", "children.", "Overruled.")).gaps
    assert (g.line, g.designation, g.words) == (3, "A.", 3)  # where the run starts


def test_a_recording_in_which_nothing_was_heard_is_one_gap_over_the_whole_key():
    from steno_dictation.pipeline.validate import GAP_TEXT_WORDS, check_heard, gap_warning

    take, _ = spoken_take()
    c = check_heard(take, [])
    (g,) = c.gaps
    total = sum(len(u.text.split()) for u in take.utterances)
    assert (g.line, g.words) == (take_first_line(take), total) and (c.wer, c.matched) == (1.0, 0.0)
    assert len(g.text.split()) <= GAP_TEXT_WORDS + 1  # the report quotes only the start
    assert f"didn't hear {total} words in a row" in gap_warning("r", c.gaps)


def take_first_line(take) -> int:
    return 2 if take.script.turns[0].preamble else 1


def test_heard_times_and_the_gap_check_agree_on_timing_and_word_errors():
    from steno_dictation.pipeline.validate import check_heard

    take, heard = spoken_take()
    dropped = without(heard, "with", "my", "sister", "and")
    events, wer, matched = heard_times(take, dropped)
    full = check_heard(take, dropped)
    assert (full.events, full.wer, full.matched) == (events, wer, matched)
    assert wer == pytest.approx(4 / 30)  # 30 key tokens ("March 4th, 1985" spelled out)


def test_gap_warning_says_where_to_listen_in_plain_words():
    from steno_dictation.pipeline.validate import Gap, gap_warning

    one = [Gap(line=37, designation="A.", words=4, at_s=63.2, text="secret")]
    msg = gap_warning("225wpm Q&A", one, offset_s=10.0)
    assert msg == ("‘225wpm Q&A’: the speech check didn't hear 4 words in a row near line 37 "
                   "(A.), about 1:13 into the recording. Listen there; if words are missing, "
                   "make that recording again (the answer key has them).")  # fmt: skip
    many = [Gap(5, "Q.", 3, 5.0, ""), Gap(9, "", 6, 70.0, ""), *one]
    msg = gap_warning("x", many)
    assert "in 3 places" in msg and "line 5 (Q.)" in msg and "line 9," in msg
    assert "secret" not in msg  # never the script's words: warnings go to the run log


def test_a_dash_between_missed_words_is_not_a_word():
    from steno_dictation.pipeline.validate import check_heard

    lines = ["Q. Did you go there -- to the house that night?", "A. Yes."]
    take, heard = spoken_take(lines)
    assert check_heard(take, without(heard, "there", "--", "to")).gaps == []  # two words
    (g,) = check_heard(take, without(heard, "go", "there", "--", "to")).gaps
    assert (g.line, g.words, g.text) == (1, 3, "go there to")


def test_numbers_whisper_cuts_into_pieces_are_heard_whole():
    """The pieces are what faster-whisper's own tokenizer gives for these words: read one at a
    time, a perfect reading had a quarter of its words "wrong"."""
    from steno_dictation.pipeline.validate import check_heard

    take, _ = spoken_take(
        ["A. The tank was 50% full at 8:30 a.m. and I paid $1,250,000 for 3.5 miles on 9/11."]
    )
    pieces = (
        "The tank was 50 % full at 8 :30 a .m. and I paid $1 ,250 ,000 for 3 .5 miles on 9 /11."
    )
    heard = [(0.5 * i, 0.5 * i + 0.5, w) for i, w in enumerate(pieces.split())]
    got = check_heard(take, heard)
    assert got.wer == 0 and got.matched == 1 and got.gaps == []
    wrong = [(s, e, {".5": ".7"}.get(w, w)) for s, e, w in heard]
    assert check_heard(take, wrong).wer > 0


def test_a_lone_mark_heard_first_is_no_word():
    from steno_dictation.pipeline.validate import whole_words

    assert whole_words([(0.0, 0.1, ".5"), (0.2, 0.3, "%"), (0.4, 0.5, "...")]) == [
        (0.0, 0.3, ".5%"),
        (0.4, 0.5, "..."),
    ]
