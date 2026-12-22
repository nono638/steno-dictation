"""End-to-end bench on the real GPU stack. Run with: .\\scripts\\uv.ps1 run pytest -m gpu"""

import pytest

pytestmark = pytest.mark.gpu


def test_tiny_bench(tmp_path):
    from steno_dictation.bench.report import aggregate_takes, write_report
    from steno_dictation.bench.runner import BenchConfig, run_bench

    cfg = BenchConfig(voices=["af_heart"], speeds=[1.0], passages=["jury_charge"], out_dir=tmp_path)
    result = run_bench(cfg, log=lambda *_: None)
    (take,) = aggregate_takes(result.rows)
    assert 120 < take.speech_wpm_syllabic < 320
    assert take.speech_s <= take.trimmed_s
    assert take.wer is not None and take.wer < 0.15
    assert (write_report(result)).exists()
    assert (tmp_path / "audio" / "jury_charge__af_heart__1.00.wav").exists()


def test_paced_take_hits_target(tmp_path):
    from steno_dictation.pipeline import assign_voices
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.pipeline.validate import asr_validate, speech_only_wpm, timeline_windows

    script = parse_script(
        "Q. Please state your full name for the record.\n"
        "A. My name is Dolores Ann Whitfield.\n"
        "Q. And where do you currently reside?\n"
        "A. I live at 418 Maple Ridge Road in Saratoga Springs, New York.\n"
        "Q. How long have you lived at that address?\n"
        "A. Since about June of 2009, so a little over fifteen years now.\n"
    )
    take = pace_take(script, assign_voices(script.speakers), PacingConfig(target_wpm=225),
                     log=lambda *_: None)  # fmt: skip
    assert take.nominal_wpm == pytest.approx(225, rel=0.01)
    timeline = timeline_windows(take)
    assert timeline.passed
    asr = asr_validate(take)
    assert asr.windows.passed and asr.wer < 0.15
    report = export_take(take, tmp_path, timeline, speech_only_wpm(take), asr)
    from steno_dictation.layout import Take

    assert report.exists() and Take(tmp_path).mp3.exists()
    assert Take(tmp_path).answer_key.read_text().startswith("Q. Please state")


def test_qwen_paced_take_hits_target():
    from steno_dictation.pipeline import voices_for
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.pipeline.validate import timeline_windows
    from steno_dictation.tts import get_provider
    from steno_dictation.tts.worker import engine_python

    if not engine_python("qwen3tts").exists():
        pytest.skip("Qwen3-TTS engine env not installed (scripts/engine-uv.ps1 qwen3tts sync)")
    script = parse_script(
        "Q. Please state your full name for the record.\n"
        "A. My name is Dolores Ann Whitfield, and I live on Maple Ridge Road.\n"
        "Q. How long have you lived at that address?\n"
        "A. Since about June of 2009, so a little over fifteen years now.\n"
    )
    tts = get_provider("qwen3tts")
    try:
        take = pace_take(script, voices_for(tts, script.speakers), PacingConfig(target_wpm=225),
                         tts=tts, log=lambda *_: None)  # fmt: skip
    finally:
        tts.unload()
    assert take.engine == "qwen3tts" and take.nominal_wpm == pytest.approx(225, rel=0.01)
    assert timeline_windows(take).passed
    assert not tts._worker.running  # GPU freed


def test_the_release_path_on_real_models(tmp_path):
    """Qwen, Whisper, and the export, over more than one 30 s window (the test above is too short to
    have any, so its check repeats the nominal WPM). Kokoro isn't in a release."""
    from steno_dictation.layout import Take
    from steno_dictation.pipeline import voices_for
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.pipeline.validate import asr_validate, speech_only_wpm, timeline_windows
    from steno_dictation.tts import get_provider
    from steno_dictation.tts.worker import engine_python

    if not engine_python("qwen3tts").exists():
        pytest.skip("Qwen3-TTS engine env not installed (scripts/engine-uv.ps1 qwen3tts sync)")
    script = parse_script(
        "Q. Please state your full name for the record.\n"
        "A. My name is Dolores Ann Whitfield, and I live on Maple Ridge Road.\n"
        "Q. How long have you lived at that address?\n"
        "A. Since about June of 2009, so a little over fifteen years now.\n"
        "Q. And what do you do for a living, ma'am?\n"
        "A. I am a registered nurse at the county hospital, mostly on the night shift.\n"
        "Q. Were you working on the night of the accident?\n"
        "A. Yes, I was. I started at seven in the evening and I stayed until morning.\n" * 4
    )
    tts = get_provider("qwen3tts")
    try:
        take = pace_take(script, voices_for(tts, script.speakers), PacingConfig(target_wpm=225),
                         tts=tts, log=lambda *_: None)  # fmt: skip
    finally:
        tts.unload()
    timeline = timeline_windows(take)
    assert take.span_s > 60 and timeline.passed
    asr = asr_validate(take)  # Whisper, in the release's own way: no PyAV, an array
    assert asr.windows.passed and asr.wer < 0.15
    export_take(take, tmp_path, timeline, speech_only_wpm(take), asr)
    assert Take(tmp_path).mp3.exists() and Take(tmp_path).wav.exists()


def test_the_real_writer_answers_and_leaves_memory():
    from steno_dictation.llm import get_llm
    from steno_dictation.service.recommend import ollama_status

    status = ollama_status()
    if not status.running or not status.models:
        pytest.skip("Ollama isn't running, or has no models")
    if status.loaded:
        pytest.skip("Ollama has a model loaded: someone else may be using it")
    model = min(status.models, key=lambda m: m.size_bytes).name
    llm = get_llm("ollama", model, None, think=False, allow_cloud=False)
    reply = llm.chat([{"role": "user", "content": "Reply with the single word: ready"}],
                     max_tokens=64)  # fmt: skip
    assert reply.text.strip()
    llm.unload()
    assert not ollama_status().loaded
