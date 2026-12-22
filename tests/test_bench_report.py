import math

import pytest

from steno_dictation.bench.passages import available_passages, load_passage, parse_passage
from steno_dictation.bench.report import aggregate_takes, fit_calibration, length_spread, wpm
from steno_dictation.bench.runner import UtteranceRow


def row(speed, syllables, speech_s, voice="v", passage="p", actual=10, trimmed=None, idx=0):
    return UtteranceRow(
        passage=passage,
        voice=voice,
        speed=speed,
        index=idx,
        text="x",
        actual_words=actual,
        syllables=syllables,
        audio_s=(trimmed or speech_s) + 0.2,
        trimmed_s=trimmed or speech_s,
        speech_s=speech_s,
        synth_s=0.1,
        offset_s=0.0,
    )


def test_wpm():
    assert wpm(100, 30) == 200
    assert math.isnan(wpm(10, 0))


def test_aggregate_sums_before_dividing():
    takes = aggregate_takes([row(1.0, 28, 6.0, trimmed=8.0), row(1.0, 14, 3.0, idx=1, trimmed=4.0)])
    (t,) = takes
    assert t.syllabic_words == 30.0  # 42 syllables / 1.4
    assert t.speech_wpm_syllabic == 200.0  # 30 words / 9 s
    assert t.nominal_wpm_syllabic == 150.0  # 30 words / 12 s
    assert t.wer is None


def test_calibration_recovers_linear_relation():
    # speech WPM = 20 + 180 * speed  ->  200 WPM at speed 1.0
    rows = [row(s, syllables=1.4 * (20 + 180 * s), speech_s=60.0) for s in (0.8, 1.0, 1.2)]
    (cal,) = fit_calibration(aggregate_takes(rows))
    assert cal.slope == pytest.approx(180, abs=0.1)
    assert cal.intercept == pytest.approx(20, abs=0.1)
    assert cal.r2 == pytest.approx(1.0)
    assert cal.speed_for_target[200] == pytest.approx(1.0, abs=1e-3)
    assert cal.speed_for_target[260] is None  # 236 WPM is the top measured point
    assert cal.jumps == []


def test_calibration_flags_discontinuity_and_interpolates():
    # smooth ~100 WPM per 0.1 speed... then a 40 WPM jump between 1.3 and 1.35
    points = {1.0: 188, 1.1: 198, 1.2: 208, 1.3: 224, 1.35: 260, 1.4: 268}
    rows = [row(s, syllables=1.4 * w, speech_s=60.0) for s, w in points.items()]
    (cal,) = fit_calibration(aggregate_takes(rows))
    assert cal.jumps == [(1.3, 1.35)]
    assert cal.speed_for_target[200] == pytest.approx(1.12, abs=1e-3)
    assert 1.3 < cal.speed_for_target[240] < 1.35


def test_length_spread_buckets():
    rows = [row(1.0, 30, 6.0, actual=3), row(1.0, 30, 6.0, actual=25, idx=1)]
    spread = length_spread(rows, aggregate_takes(rows))
    assert [b["words"] for b in spread] == ["0-4", "20+"]
    assert all(b["mean_abs_dev_pct"] == 0.0 for b in spread)


def test_designations_stripped():
    p = parse_passage(
        "x",
        "Q. Where were you?\nTHE COURT: Overruled.\nBY MR. JONES:\nQ. Go on.\n"
        "Queen Anne lived here.\n",
    )
    assert p.utterances == ["Where were you?", "Overruled.", "Go on. Queen Anne lived here."]


def test_builtin_passages_load():
    names = available_passages()
    assert {"qa_testimony", "jury_charge", "literary_gettysburg"} <= set(names)
    for n in names:
        p = load_passage(n)
        assert p.utterances and not any(u.startswith(("#", "Q.", "A.")) for u in p.utterances)


def test_takes_are_grouped_by_passage_voice_and_speed_with_wer_and_rtf():
    def asr(r, ref, errs):
        r.ref_words, r.word_errors = ref, errs
        return r

    rows = [
        asr(row(1.0, 28, 6.0, actual=12), 10, 1),
        asr(row(1.0, 14, 3.0, actual=6, idx=1), 5, 2),
        row(1.2, 14, 3.0, actual=6),  # no ASR
        asr(row(1.0, 14, 3.0, passage="q"), 0, 0),  # ASR ran but the key was empty
    ]
    takes = aggregate_takes(rows)
    assert [(t.passage, t.speed, t.utterances) for t in takes] == [
        ("p", 1.0, 2), ("p", 1.2, 1), ("q", 1.0, 1)]  # fmt: skip
    first = takes[0]
    assert first.actual_words == 18 and first.speech_wpm_actual == 120.0  # 18 words / 9 s
    assert first.wer == 0.2  # 3 errors / 15 reference words, summed first
    assert first.rtf == round(0.2 / (6.2 + 3.2), 4)
    assert takes[1].wer is None and takes[2].wer is None


def test_calibration_needs_two_speeds_and_reports_the_fit():
    # a step: WPM 200, 200, 210, 210 over four speeds -> r2 = 0.8
    rows = [row(s, syllables=1.4 * w, speech_s=60.0, voice="step")
            for s, w in {1.0: 200, 1.1: 200, 1.2: 210, 1.3: 210}.items()]  # fmt: skip
    rows += [row(1.0, syllables=280, speech_s=60.0, voice="single")]
    rows += [row(s, syllables=1.4 * w, speech_s=60.0, voice="two")
             for s, w in {0.9: 180, 1.3: 240}.items()]  # fmt: skip
    cals = {c.voice: c for c in fit_calibration(aggregate_takes(rows))}
    assert set(cals) == {"step", "two"}  # one speed can't be fitted
    assert cals["step"].r2 == pytest.approx(0.8)
    assert all(v is None for v in cals["step"].speed_for_target.values())  # not increasing
    two = cals["two"].speed_for_target
    assert two[180] == pytest.approx(0.9) and two[240] == pytest.approx(1.3)  # range ends
    assert two[260] is None and cals["two"].jumps == []


def test_a_jump_needs_three_steps_to_compare_against():
    jumpy = {1.0: 200, 1.1: 205, 1.2: 210, 1.3: 250}
    rows = [row(s, syllables=1.4 * w, speech_s=60.0) for s, w in jumpy.items()]
    (cal,) = fit_calibration(aggregate_takes(rows))
    assert cal.jumps == [(1.2, 1.3)]
    del jumpy[1.0]
    rows = [row(s, syllables=1.4 * w, speech_s=60.0) for s, w in jumpy.items()]
    (cal,) = fit_calibration(aggregate_takes(rows))
    assert cal.jumps == []


def test_length_spread_measures_each_utterance_against_its_take():
    rows = [
        row(1.0, 28, 6.0, actual=5),  # 200 WPM in a 240 WPM take
        row(1.0, 28, 4.0, actual=9, idx=1),  # 300 WPM
        row(1.0, 28, 0.0, actual=4, voice="z", trimmed=1.0),  # no speech found: left out
        row(1.0, 28, 6.0, actual=4, voice="w"),
    ]
    spread = length_spread(rows, aggregate_takes(rows))
    assert spread == [
        {"words": "0-4", "n": 1, "mean_abs_dev_pct": 0.0, "p90_abs_dev_pct": 0.0},
        {"words": "5-9", "n": 2, "mean_abs_dev_pct": 20.8, "p90_abs_dev_pct": 24.2},
    ]


def test_calibration_of_a_voice_that_ignores_speed_or_slows_down():
    flat = [row(s, syllables=280, speech_s=60.0, voice="flat") for s in (1.0, 1.2)]
    down = [row(s, syllables=1.4 * w, speech_s=60.0, voice="down")
            for s, w in {1.0: 240, 1.2: 220}.items()]  # fmt: skip
    cals = {c.voice: c for c in fit_calibration(aggregate_takes(flat + down))}
    assert cals["flat"].r2 == 1.0 and cals["flat"].slope == 0
    assert all(v is None for v in cals["down"].speed_for_target.values())


def _bench(tmp_path, rows):
    from steno_dictation.bench.runner import BenchConfig, BenchResult

    cfg = BenchConfig(voices=["v"], speeds=[1.0, 1.2], passages=["p"], out_dir=tmp_path,
                      asr_model=None)  # fmt: skip
    return BenchResult(cfg, rows=rows, vram_peak_gib={"v": 1.234})


def test_the_report_has_the_calibration_takes_and_spread_tables(tmp_path):
    import csv

    from steno_dictation.bench.report import write_report

    points = {1.0: 188, 1.1: 198, 1.2: 208, 1.3: 224, 1.35: 260, 1.4: 268}
    rows = [row(s, syllables=1.4 * w, speech_s=60.0, idx=i) for i, (s, w) in
            enumerate(points.items())]  # fmt: skip
    path = write_report(_bench(tmp_path, rows))
    assert path == tmp_path / "report.md"
    md = path.read_text(encoding="utf-8")
    assert "- ASR: off (-) | VAD min silence: 100 ms" in md and "v 1.23 GiB" in md
    assert "| voice | linear_slope | linear_r2 | speed@180 |" in md
    assert "| 1.3-1.35 |" in md  # the jump, where no target should land
    with (tmp_path / "calibration.csv").open(encoding="utf-8") as f:
        (cal,) = list(csv.DictReader(f))
    assert cal["speed@200"] == "1.12" and cal["speed@180"] == "" and cal["jumps"] == "1.3-1.35"
    with (tmp_path / "takes.csv").open(encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == len(points)
    with (tmp_path / "utterances.csv").open(encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == len(rows)


def test_a_bench_with_nothing_measured_still_writes_a_report(tmp_path):
    from steno_dictation.bench.report import write_report

    md = write_report(_bench(tmp_path, [])).read_text(encoding="utf-8")
    assert md.count("_none_") == 3  # calibration, takes, spread
    assert not list(tmp_path.glob("*.csv"))  # no empty tables
