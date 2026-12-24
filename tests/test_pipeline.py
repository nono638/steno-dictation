import numpy as np
import pytest

from steno_dictation.pipeline import assign_voices, mix
from steno_dictation.pipeline.pacing import (
    KOKORO_SPEED_MODEL,
    STRETCH_HEADROOM,
    PacingConfig,
    coarse_speed,
    speed_for_ratio,
    speed_ratio,
)
from steno_dictation.pipeline.pauses import (
    PauseConfig,
    PauseKind,
    explain_budget,
    fit_pauses,
    pause_kind,
    sample_pauses,
    smooth_pauses,
)
from steno_dictation.pipeline.script import parse_script, split_sentences
from steno_dictation.pipeline.validate import rolling_wpm
from steno_dictation.tts.clone import QWEN_SPEED_MODEL

# --- script -------------------------------------------------------------------------------


def test_parse_script_designations_and_continuations():
    s = parse_script(
        "# comment\n"
        "Q. Where were you? Please answer.\n"
        "A. At home.\n"
        "with my sister.\n"
        "THE COURT: Overruled.\n"
        "MR. JONES: Objection.\n"
    )
    assert [t.speaker for t in s.turns] == ["Q", "A", "THE COURT", "MR. JONES"]
    assert s.turns[1].text == "At home. with my sister."
    assert [u.text for u in s.utterances[:2]] == ["Where were you?", "Please answer."]
    assert s.utterances[1].first_in_turn is False
    assert s.answer_key().splitlines()[0] == "Q. Where were you? Please answer."


def test_examiner_lines_set_q_speaker_and_roles():
    s = parse_script(
        "BY MR. HARRIS:\n"
        "Q. Where were you?\n"
        "A. Home.\n"
        "MS. OKAFOR: Objection.\n"
        "THE WITNESS: May I answer?\n"
        "BY MS. OKAFOR:\n"
        "Q. Were you alone?\n"
    )
    assert [(t.speaker, t.role) for t in s.turns] == [
        ("MR. HARRIS", "Q"),
        ("A", "A"),
        ("MS. OKAFOR", ""),
        ("THE WITNESS", ""),
        ("MS. OKAFOR", "Q"),
    ]
    key = s.answer_key().splitlines()
    assert key[0] == "BY MR. HARRIS:" and key[1] == "Q. Where were you?"
    assert key[5] == "BY MS. OKAFOR:"
    v = assign_voices(s.speakers)
    assert v["THE WITNESS"] == v["A"]
    assert v["MR. HARRIS"] != v["MS. OKAFOR"]


def test_parse_script_ignores_bom():
    s = parse_script("﻿# comment\nQ. Hello?\n")
    assert s.speakers == ["Q"]


def test_parse_script_without_designations_is_narrator():
    s = parse_script("Four score and seven years ago.\nNow we are engaged.\n")
    assert s.speakers == ["NARRATOR"]
    assert len(s.utterances) == 2


@pytest.mark.parametrize(
    ("text", "n"),
    [
        ("I saw Mr. Smith. He waved.", 2),
        ("It was 9:30 p.m. The road was wet.", 1),  # a.m./p.m. never split (ambiguous)
        ("Spell it W. H. I. T. Thanks.", 1),
        ("Really? Yes! Okay.", 3),
        ("No terminal punctuation", 1),
        ('He said "Stop." Then he left.', 2),
    ],
)
def test_split_sentences(text, n):
    assert len(split_sentences(text)) == n


# --- pauses -------------------------------------------------------------------------------


def test_pause_kinds():
    assert pause_kind("Q", "A", same_turn=False) is PauseKind.Q_TO_A
    assert pause_kind("A", "Q", same_turn=False) is PauseKind.BETWEEN_TURNS
    assert pause_kind("A", "A", same_turn=True) is PauseKind.WITHIN_TURN


def test_sample_pauses_bounded_and_skewed_short():
    cfg = PauseConfig()
    p = sample_pauses([PauseKind.WITHIN_TURN] * 5000, cfg, np.random.default_rng(1))
    assert p.min() >= cfg.min_s and p.max() <= cfg.max_s
    assert np.median(p) == pytest.approx(cfg.median_within_s, rel=0.05)
    assert p.mean() > np.median(p)  # right-skewed


def test_sample_pauses_is_seeded():
    kinds = [PauseKind.Q_TO_A] * 10
    a = sample_pauses(kinds, PauseConfig(), np.random.default_rng(7))
    b = sample_pauses(kinds, PauseConfig(), np.random.default_rng(7))
    assert np.array_equal(a, b)


def test_fit_pauses_hits_total_within_bounds():
    cfg = PauseConfig()
    p = np.array([0.15, 0.2, 0.3, 0.9])
    fit = fit_pauses(p, 2.0, cfg)
    assert fit.feasible
    assert fit.pauses.sum() == pytest.approx(2.0, abs=1e-6)
    assert fit.pauses.max() <= cfg.max_s
    assert np.all(np.diff(fit.pauses) >= 0)  # order preserved


def test_fit_pauses_reports_infeasible():
    cfg = PauseConfig()
    fit = fit_pauses(np.array([0.2, 0.2]), 0.05, cfg)
    assert not fit.feasible and np.all(fit.pauses == cfg.min_s)
    assert not fit_pauses(np.array([0.2, 0.2]), 5.0, cfg).feasible


def test_smooth_pauses_evens_out_local_rate_and_keeps_total():
    cfg = PauseConfig()
    # first half dense (4 words/s), second half sparse (2 words/s); 60 one-second utterances
    clip = [1.0] * 60
    words = [4.0] * 30 + [2.0] * 30
    pauses = np.full(59, 0.4)
    total = float(pauses.sum())
    fit = smooth_pauses(clip, words, pauses, total, cfg)
    assert fit.feasible and fit.pauses.sum() == pytest.approx(total, abs=1e-6)
    assert fit.pauses[:29].mean() > 0.4 > fit.pauses[30:].mean()  # longer gaps where fast

    def spread(p):
        starts = np.concatenate([[0.0], np.cumsum(np.array(clip[:-1]) + p)])
        events = [(s, s + 1.0, w) for s, w in zip(starts, words, strict=True)]
        _, wpm = rolling_wpm(events, (0.0, starts[-1] + 1.0))
        return wpm.max() / wpm.min()

    assert spread(fit.pauses) < spread(pauses)


def test_only_a_question_answered_is_a_q_to_a_pause():
    for prev, role in [("", "A"), ("Q", ""), ("Q", "Q"), ("A", "A"), ("", "")]:
        assert pause_kind(prev, role, same_turn=False) is PauseKind.BETWEEN_TURNS, (prev, role)


@pytest.mark.parametrize("kind", list(PauseKind))
def test_each_pause_kind_draws_around_its_own_median(kind):
    cfg = PauseConfig()
    p = sample_pauses([kind] * 5000, cfg, np.random.default_rng(2))
    assert np.median(p) == pytest.approx(cfg.median(kind), rel=0.05)


def test_fit_pauses_edge_totals():
    cfg = PauseConfig(min_s=0.1, max_s=0.5)
    p = np.array([0.15, 0.2, 0.3, 0.45])
    one = fit_pauses(np.array([0.3]), 0.42, cfg)
    assert one.feasible and one.pauses.tolist() == pytest.approx([0.42])
    at_min, at_max = fit_pauses(p, 0.4, cfg), fit_pauses(p, 2.0, cfg)  # exactly n*min, n*max
    assert at_min.feasible and np.all(at_min.pauses == 0.1)
    assert at_max.feasible and np.all(at_max.pauses == 0.5)
    over = fit_pauses(p, 2.5, cfg)  # more than n*max: every pause at max, flagged
    assert not over.feasible and np.all(over.pauses == 0.5)
    near_max = fit_pauses(p, 1.97, cfg)  # needs the shortest pause scaled by more than 3x
    assert near_max.feasible and near_max.pauses.sum() == pytest.approx(1.97, abs=1e-6)


def test_a_one_line_script_has_no_pauses_to_fit_or_smooth():
    cfg = PauseConfig()
    none = np.zeros(0)
    assert fit_pauses(none, 0.0, cfg).feasible
    assert not fit_pauses(none, 0.5, cfg).feasible  # silence asked for, nowhere to put it
    assert fit_pauses(none, 0.01, cfg).feasible  # rounding to samples isn't a missed length
    fit = smooth_pauses([2.0], [5.0], none, 0.0, cfg)
    assert fit.feasible and len(fit.pauses) == 0


def test_gap_control_lengthens_pauses_around_a_fast_patch_only():
    """A dense patch in the middle of a steady take: the pauses near it grow, the ones far
    away shrink a little to pay for it, and the worst 30 s window gets closer to the rest."""
    rng = np.random.default_rng(3)
    clip = list(rng.uniform(1.0, 3.0, 80))
    rate = [4.5 if 34 <= i < 46 else 3.0 for i in range(80)]  # words per second of speech
    words = [c * r for c, r in zip(clip, rate, strict=True)]
    pauses = np.full(79, 0.4)
    total = float(pauses.sum())
    fit = smooth_pauses(clip, words, pauses, total, PauseConfig())
    assert fit.feasible and fit.pauses.sum() == pytest.approx(total, abs=1e-6)
    near, far = fit.pauses[36:44].mean(), np.r_[fit.pauses[:15], fit.pauses[65:]].mean()
    assert near > 0.75 and far < 0.32

    def worst(p):
        starts = np.concatenate([[0.0], np.cumsum(np.array(clip[:-1]) + p)])
        events = [(s, s + c, w) for s, c, w in zip(starts, clip, words, strict=True)]
        span = starts[-1] + clip[-1]
        _, wpm = rolling_wpm(events, (0.0, span))
        return np.abs(wpm / (sum(words) / span * 60) - 1).max()

    assert worst(fit.pauses) < 0.5 * worst(pauses)


def test_explain_budget_mentions_figures():
    text = explain_budget(300, 200, np.full(28, 0.25))
    assert "90.0 s" in text and "7.0 s" in text and "83.0 s" in text and "217 WPM" in text
    assert "28 pauses (typically 250 ms each)" in text
    assert "(typically 0 ms each)" in explain_budget(300, 200, np.zeros(0))
    for n in (2, 3):  # pauses fill all of the 1 s, or more
        assert "about inf WPM" in explain_budget(10, 600, np.full(n, 0.5))


# --- coarse speed -------------------------------------------------------------------------


def test_speed_for_ratio_inverts_curve():
    assert speed_for_ratio(1.0) == pytest.approx(1.0)
    assert speed_for_ratio(1.19) == pytest.approx(1.3)


def test_coarse_speed_prefers_knee_and_escalates_only_when_needed():
    cfg = PacingConfig(target_wpm=200)
    assert coarse_speed(1.10, cfg) < 1.3
    assert coarse_speed(1.30, cfg) == pytest.approx(1.3)  # stretch covers the rest
    assert coarse_speed(1.60, cfg) > 1.3  # stretch alone can't reach it
    assert coarse_speed(3.0, cfg) == KOKORO_SPEED_MODEL.max_speed == 1.5
    assert coarse_speed(3.0, PacingConfig(target_wpm=200, max_engine_speed=1.3)) == 1.3
    assert coarse_speed(0.5, cfg) == KOKORO_SPEED_MODEL.min_speed == 0.8


def test_coarse_speed_past_the_knee_leaves_stretch_headroom():
    cfg = PacingConfig(target_wpm=200)
    usable = 1 + cfg.max_stretch - STRETCH_HEADROOM
    s = coarse_speed(1.60, cfg)
    assert s > 1.35 and 1.60 / speed_ratio(s) == pytest.approx(usable)
    q = coarse_speed(1.70, cfg, QWEN_SPEED_MODEL)
    assert q > QWEN_SPEED_MODEL.preferred_max
    assert 1.70 / speed_ratio(q, QWEN_SPEED_MODEL) == pytest.approx(usable)


def test_coarse_speed_snaps_down_out_of_the_jump_when_stretch_can_cover_it():
    cfg = PacingConfig(target_wpm=200)
    assert coarse_speed(1.35, cfg) == coarse_speed(1.40, cfg) == 1.3  # ~13% and ~18% stretch
    assert coarse_speed(1.41, cfg) == coarse_speed(1.45, cfg) == 1.35  # would need > 18%


def test_coarse_speed_respects_a_configured_minimum():
    assert coarse_speed(0.9, PacingConfig(target_wpm=200, min_engine_speed=1.0)) == 1.0


@pytest.mark.parametrize("ratio", [1.30, 1.35, 1.40, 1.45, 1.50, 1.55])
def test_coarse_speed_never_inside_jump(ratio):
    s = coarse_speed(ratio, PacingConfig(target_wpm=200))
    assert not (1.3 < s < 1.35)


# --- mix ----------------------------------------------------------------------------------


def test_time_stretch_changes_length():
    sr = 24000
    x = np.sin(np.linspace(0, 2000, sr)).astype(np.float32)
    assert len(mix.time_stretch(x, sr, 1.2)) / len(x) == pytest.approx(1 / 1.2, rel=0.01)
    assert mix.time_stretch(x, sr, 1.0) is x


def test_stretch_is_clamped_to_twenty_percent_either_way():
    assert mix.clamp_stretch(1.5) == 1.2 and mix.clamp_stretch(0.5) == 0.8
    assert mix.clamp_stretch(1.1) == 1.1


def test_assemble_layout():
    sr = 1000
    out = mix.assemble([np.ones(100, np.float32), np.ones(50, np.float32)], [0.2], sr, 0.5)
    assert len(out) == 500 + 100 + 200 + 50 + 500


# --- validate -----------------------------------------------------------------------------


def test_rolling_wpm_uniform_speech():
    # 60 s of continuous speech at 200 WPM, as one-second events
    events = [(t, t + 1.0, 200 / 60) for t in range(60)]
    starts, wpm = rolling_wpm(events, (0.0, 60.0))
    assert len(starts) == 31
    assert np.allclose(wpm, 200)


def test_rolling_wpm_short_span_is_single_window():
    starts, wpm = rolling_wpm([(0.0, 10.0, 30.0)], (0.0, 10.0))
    assert len(starts) == 1 and wpm[0] == pytest.approx(180)


def test_rolling_wpm_detects_slow_section():
    fast = [(t, t + 1, 4.0) for t in range(30)]
    slow = [(30 + t, 31 + t, 2.0) for t in range(30)]
    _, wpm = rolling_wpm(fast + slow, (0.0, 60.0))
    assert wpm[0] == pytest.approx(240) and wpm[-1] == pytest.approx(120)


# --- voices -------------------------------------------------------------------------------


def test_assign_voices_defaults_overrides_and_no_repeats():
    v = assign_voices(["Q", "A", "THE COURT", "MR. JONES", "MS. LEE"], {"A": "bf_lily"})
    assert v["Q"] == "am_michael" and v["A"] == "bf_lily" and v["THE COURT"] == "bm_george"
    assert len(set(v.values())) == 5


# --- mix: edges -----------------------------------------------------------------------------


def test_trim_keeps_a_little_air_around_the_speech():
    from steno_dictation.audio.vad import SpeechSegments

    sr = 1000
    audio = np.arange(3000, dtype=np.float32)
    out = mix.trim(audio, sr, SpeechSegments([(1.0, 1.5), (2.0, 2.2)], 3.0))
    pad = int(mix.TRIM_PAD_S * sr)
    assert out[0] == 1000 - pad and out[-1] == 2200 + pad - 1
    assert mix.trim(audio, sr, SpeechSegments([], 3.0)) is audio  # no speech found: keep all


def test_fade_on_clips_shorter_than_two_fades():
    assert mix.fade(np.ones(1, np.float32), 24000)[0] == 1  # nothing to fade
    y = mix.fade(np.ones(10, np.float32), 24000)
    assert len(y) == 10 and y[0] == 0 and y[-1] == 0


def test_loudness_gain_leaves_short_or_silent_voices_alone():
    sr = 24000
    rng = np.random.default_rng(0)
    assert mix.loudness_gain([], sr, -20.0) == 1.0
    assert mix.loudness_gain([np.full(int(0.4 * sr), 0.5, np.float32)], sr, -20.0) == 1.0
    assert mix.loudness_gain([np.zeros(2 * sr, np.float32)], sr, -20.0) == 1.0
    clip = (0.05 * rng.standard_normal(int(0.4 * sr))).astype(np.float32)
    assert mix.loudness_gain([clip, clip], sr, -20.0) != 1.0  # a voice's clips count together


def test_normalize_take_stops_at_the_peak_ceiling():
    sr = 24000
    x = (0.001 * np.random.default_rng(1).standard_normal(3 * sr)).astype(np.float32)
    x[sr] = 0.9  # one click would clip at -18 LUFS
    out = mix.normalize_take(x, sr, -18.0)
    assert out.dtype == np.float32
    assert np.abs(out).max() == pytest.approx(10 ** (-1 / 20), rel=1e-5)


def test_background_noise_is_pink_and_at_the_requested_level():
    rng = np.random.default_rng(3)
    n = 2**16
    x = mix.pink_noise(n, rng)
    assert np.sqrt(np.mean(x.astype(np.float64) ** 2)) == pytest.approx(1.0, rel=1e-3)
    power = np.abs(np.fft.rfft(x)) ** 2
    assert power[10:100].mean() > 100 * power[20_000:30_000].mean()  # 1/f: bass heavy
    out = mix.add_noise(np.zeros(n, np.float32), -40.0, rng)
    assert out.dtype == np.float32
    assert np.sqrt(np.mean(out.astype(np.float64) ** 2)) == pytest.approx(0.01, rel=1e-3)


# --- validate: ASR --------------------------------------------------------------------------


def _take(n=30, secs=2.0, text="alpha bravo charlie delta", words=4.0, **kw):
    from steno_dictation.pipeline.pacing import PlacedUtterance, Take

    script = parse_script("\n".join(f"Q. {text}" for _ in range(n)))
    utts = [PlacedUtterance(i, i, "Q", "v", text, words, 1.0, 1.0, secs * i, secs * (i + 1))
            for i in range(n)]  # fmt: skip
    fields = {"pause_kinds": [], "pauses_s": [], "budget_text": "budget", "pauses_feasible": True,
              "stretch_clamped": 0, "high_speed_voices": [], **kw}  # fmt: skip
    return Take(audio=np.zeros(int(n * secs * 8000), np.float32), sample_rate=8000,
                script=script, config=PacingConfig(target_wpm=120), utterances=utts,
                words=n * words, **fields)  # fmt: skip


def test_heard_times_when_nothing_was_recognized():
    from steno_dictation.pipeline.validate import heard_times

    events, wer, matched = heard_times(_take(n=2), [])  # silence, or ASR heard nothing
    assert events == [] and wer == 1.0 and matched == 0.0


def test_asr_validate_times_key_words_by_what_was_heard_and_unloads(monkeypatch):
    import steno_dictation.asr.whisper as whisper
    from steno_dictation.pipeline.validate import asr_validate

    made = []

    class FakeASR:
        def __init__(self, model):
            self.model, self.backend, self.unloaded = model, "cpu", False
            made.append(self)

        def transcribe_words(self, audio, sr):
            assert sr == 8000
            words = "alpha bravo charlie delta".split()
            return [(2.0 * i + 0.5 * k, 2.0 * i + 0.5 * k + 0.4, w)
                    for i in range(30) for k, w in enumerate(words)]  # fmt: skip

        def unload(self):
            self.unloaded = True

    monkeypatch.setattr(whisper, "WhisperASR", FakeASR)
    res = asr_validate(_take(), model="tiny.en")
    assert made[0].model == "tiny.en" and made[0].unloaded  # the GPU is freed right away
    assert res.wer == 0 and res.matched_frac == 1.0 and res.backend == "cpu"
    assert res.windows.passed and np.allclose(res.windows.wpm, 120, rtol=0.05)
    assert res.windows.starts[0] == 0.0 and len(res.windows.starts) == 31  # first to last word
    assert res.transcript.startswith("alpha bravo charlie delta alpha")


# --- export ---------------------------------------------------------------------------------


def test_mp3_matches_the_wav_and_a_failed_encode_leaves_nothing(tmp_path):
    import soundfile as sf

    from steno_dictation.pipeline.export import write_mp3

    wav = tmp_path / "take.wav"
    t = np.arange(2 * 24000) / 24000
    sf.write(wav, (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), 24000)
    write_mp3(wav, tmp_path / "take.mp3")
    assert sf.info(str(tmp_path / "take.mp3")).duration == pytest.approx(2.0, abs=0.06)
    with pytest.raises(RuntimeError, match=r"(?s)ffmpeg failed \(\d+\): .*missing\.wav"):
        write_mp3(tmp_path / "missing.wav", tmp_path / "missing.mp3")  # what ffmpeg said is kept
    assert sorted(p.name for p in tmp_path.iterdir()) == ["take.mp3", "take.wav"]


def test_report_warns_about_high_speed_clamped_stretch_and_pause_limits(tmp_path):
    from steno_dictation.layout import Take as TakeFiles
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.validate import timeline_windows

    take = _take(high_speed_voices=["judge"], stretch_clamped=3, pauses_feasible=False)
    export_take(take, tmp_path / "t", timeline_windows(take), 130.0, mp3=False)
    report = TakeFiles(tmp_path / "t").report.read_text(encoding="utf-8")
    assert "judge had to talk faster" in report and "3 line(s) needed more" in report
    assert "pauses couldn't be made short" in report and "Speech check: not run" in report


def test_report_of_a_recording_without_trouble_has_no_warnings(tmp_path):
    from steno_dictation.layout import Take as TakeFiles
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.validate import timeline_windows

    calm = _take()
    export_take(calm, tmp_path / "c", timeline_windows(calm), 130.0, mp3=False)
    assert "⚠️" not in TakeFiles(tmp_path / "c").report.read_text(encoding="utf-8")
