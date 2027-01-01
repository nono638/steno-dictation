"""Automatic second tries and fallbacks (2026-11-11): a step that fails for a passing reason is
tried again by itself, a bounded number of times; a failure that would only repeat isn't; and
when every try fails the user gets the plain message. Fakes only: no engine, writer, or network.
"""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import steno_dictation.tts.worker as worker_mod
from steno_dictation.audio.vad import SpeechSegments
from steno_dictation.errors import UserError, explain
from steno_dictation.pipeline import pacing
from steno_dictation.pipeline.pacing import PacingConfig, pace_take
from steno_dictation.pipeline.script import parse_script
from steno_dictation.tts.base import SynthesisResult
from steno_dictation.tts.worker import WorkerError, WorkerTimeout, call_retrying
from steno_dictation.wordcount import count_words

# --- engine workers: started again ------------------------------------------------------------
SERVE = """import json, os, sys, time
flag = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen-once")
for line in sys.stdin:
    req = json.loads(line)
    op = req["op"]
    if op == "hello":
        print(json.dumps({"ok": True, "device": "cuda"}), flush=True)
        continue
    if op == "shutdown":
        print(json.dumps({"ok": True}), flush=True)
        break
    first = not os.path.exists(flag)
    open(flag, "w").close()
"""


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """A worker whose ``synth`` runs ``body`` (``first`` is True the first time, across
    restarts). Always closed afterwards, so no process is left behind."""
    made = []

    def make(body: str) -> worker_mod.EngineWorker:
        folder = tmp_path / "fake"
        folder.mkdir(exist_ok=True)
        (folder / "worker.py").write_text(SERVE + body, encoding="utf-8")
        monkeypatch.setattr(worker_mod, "ENGINES_DIR", tmp_path)
        monkeypatch.setattr(worker_mod, "LOG_DIR", tmp_path / "logs")
        monkeypatch.setattr(worker_mod, "engine_python", lambda engine: Path(sys.executable))
        w = worker_mod.EngineWorker("fake")
        w.stall_s, w.poll_s = 1.0, 0.05
        made.append(w)
        return w

    yield make
    for w in made:
        w.close(timeout=2.0)


def _starts(w) -> int:
    return w.log_path.read_text(encoding="utf-8").count("=== starting")


OK = "    print(json.dumps({'ok': True, 'n': 1}), flush=True)\n"


def test_an_engine_that_crashes_once_is_started_again_and_the_lines_come_back(engine, caplog):
    w = engine("    if first:\n        sys.exit(3)\n" + OK)
    with caplog.at_level("WARNING", logger="steno.engine"):
        assert call_retrying(w, "synth", items=[]) == {"n": 1}
    assert _starts(w) == 2 and w.running
    assert "starting it again (try 2)" in caplog.text  # quiet for the user: a line in the log


def test_an_engine_that_keeps_crashing_fails_after_a_bounded_number_of_starts(engine):
    w = engine("    sys.exit(3)\n")
    with pytest.raises(WorkerError, match="exited unexpectedly") as e:
        call_retrying(w, "synth", items=[])
    assert _starts(w) == worker_mod.ENGINE_RESTARTS + 1
    said = explain(e.value)
    assert said.kind == "engine" and "starting it again didn't help" in said.message
    assert "exit code" not in said.message and "exit code 3" in said.details


def test_with_restarts_off_the_first_failure_is_the_error(engine):
    w = engine("    sys.exit(3)\n")
    with pytest.raises(WorkerError):
        call_retrying(w, "synth", 0, items=[])
    assert _starts(w) == 1


def test_a_garbled_reply_is_asked_for_again(engine):
    w = engine("    if first:\n        print('{not json', flush=True)\n        continue\n" + OK)
    assert call_retrying(w, "synth", items=[]) == {"n": 1}
    assert _starts(w) == 2


def test_an_engine_that_goes_quiet_gets_one_more_start_not_two(engine):
    """Each wait is ``STALL_S`` (15 minutes) long: a third would only hide a real problem."""
    w = engine("    time.sleep(60)\n")
    with pytest.raises(WorkerTimeout):
        call_retrying(w, "synth", items=[])
    assert _starts(w) == 2 and worker_mod.RESTARTS_BY_KIND["timeout"] == 1


@pytest.mark.parametrize(
    ("error", "starts", "kind"),
    [("OutOfMemoryError: CUDA out of memory", 2, "gpu-memory"),  # one fresh start
     # a card PyTorch has no code for: starting again would only fail the same way
     ("RuntimeError: CUDA error: no kernel image is available", 1, "gpu-unsupported")],
)  # fmt: skip
def test_out_of_memory_gets_one_fresh_start_and_an_unsupported_card_none(
    engine, error, starts, kind
):
    w = engine(f"    print(json.dumps({{'ok': False, 'error': {error!r}}}), flush=True)\n")
    with pytest.raises(WorkerError) as e:
        call_retrying(w, "synth", items=[])
    assert _starts(w) == starts and explain(e.value).kind == kind


@pytest.fixture
def flaky_voices(tmp_path, monkeypatch):
    """A Chatterbox provider whose engine crashes on its first call, then answers; ``calls``
    holds (op, seed, texts) for each call."""
    import soundfile as sf

    from steno_dictation.tts import clone

    calls = []

    class Flaky:
        def __init__(self, engine):
            self.engine, self.closed = engine, 0

        def call(self, op, **kw):
            calls.append((op, kw["seed"], [it["text"] for it in kw["items"]]))
            if len(calls) == 1:
                raise WorkerError("chatterbox worker exited unexpectedly (exit code 3)")
            for it in kw["items"]:
                sf.write(it["out"], np.full(240, 0.1, np.float32), 24000)
            return {}

        def close(self):
            self.closed += 1

    monkeypatch.setattr(clone, "EngineWorker", Flaky)
    monkeypatch.setattr(clone, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(clone, "reference_audio", lambda v, speed: "ref.wav")
    return clone.ChatterboxProvider(seed=4), calls


def test_a_voice_engine_restart_is_invisible_to_the_recording(flaky_voices):
    """Through the provider the pacer uses: the same lines are asked for again, with the same
    seed, and their audio comes back."""
    tts, calls = flaky_voices
    (out,) = tts.synthesize_many([("Where were you?", "judge", 1.0)])
    assert len(out.audio) == 240 and tts._worker.closed == 1  # stopped, then started by the call
    assert calls == [("synth", 4, ["Where were you?"])] * 2


def test_with_restarts_off_a_voice_engine_crash_is_the_error(flaky_voices, tmp_path):
    tts, calls = flaky_voices
    tts.restarts = 0  # the job's auto_retry turned off
    with pytest.raises(WorkerError):
        tts.synthesize_many([("Where were you?", "judge", 1.0)])
    assert len(calls) == 1 and list(tmp_path.glob("tmp/*")) == []  # no half-made clips left


# --- lines recorded again ---------------------------------------------------------------------
SR = 8000
LONG = ("I was walking home along the river path with my sister that evening",
        "We stopped at the corner store to buy bread and a newspaper first",
        "The street lights were already on when we reached the old bridge",
        "A grey van was parked across both lanes with its doors wide open",
        "Two men carried boxes from the warehouse and loaded them inside quickly")  # fmt: skip
SCRIPT = parse_script("".join(f"Q. And what happened after that, please?\nA. {a}.\n" for a in LONG))
VOICES = {"Q": "prosecutor", "A": "witness"}


class Voice:
    """Speaks every line at 200 WPM; ``trouble(text, nth)`` (``nth``: how many times that line
    was asked for before) may return a factor for the clip's length: 0 = no sound."""

    name, seed = "fake", 5

    def __init__(self, trouble=lambda text, nth: 1.0):
        self.trouble, self.asked = trouble, {}
        self.batches: list[tuple[int, int]] = []  # (lines, seed) per call

    def natural_wpm(self, voice):
        return 200.0

    def synthesize_many(self, reqs):
        self.batches.append((len(reqs), self.seed))
        out = []
        for text, _voice, _speed in reqs:
            nth = self.asked.get(text, 0)
            self.asked[text] = nth + 1
            secs = count_words(text).syllabic_words / 200 * 60 * self.trouble(text, nth)
            noise = 0.1 * np.random.default_rng(len(text)).standard_normal(int(secs * SR))
            out.append(SynthesisResult(noise.astype(np.float32), SR))
        return out


@pytest.fixture
def whole_clip_is_speech(monkeypatch):
    monkeypatch.setattr(
        pacing, "detect_speech", lambda a, sr: SpeechSegments([(0.0, len(a) / sr)], len(a) / sr)
    )


def _pace(tts, logs=None, **kw):
    cfg = PacingConfig(target_wpm=200, min_engine_speed=1.0, max_engine_speed=1.0)
    return pace_take(SCRIPT, VOICES, cfg, tts=tts, log=([] if logs is None else logs).append, **kw)


def test_a_line_that_comes_back_silent_is_recorded_again_with_another_seed(whole_clip_is_speech):
    quiet = SCRIPT.utterances[3].text
    tts = Voice(lambda text, nth: 0.0 if text == quiet and nth == 0 else 1.0)
    logs = []
    take = _pace(tts, logs)
    line = take.utterances[3]
    assert line.end_s - line.start_s > 1.0  # it has its sound
    assert (1, 5 + pacing.RETRY_SEED_STEP) in tts.batches  # alone, as another sample
    assert tts.seed == 5  # ...and the engine's seed is as it was
    assert any("came back without sound; recording them again" in s for s in logs)
    assert take.nominal_wpm == pytest.approx(200, rel=0.03)


def test_a_line_that_stays_silent_stops_the_run_after_a_bounded_number_of_tries(
    whole_clip_is_speech,
):
    quiet = SCRIPT.utterances[3].text
    tts = Voice(lambda text, nth: 0.0 if text == quiet else 1.0)
    with pytest.raises(UserError, match=r"no sound for line 4 .*even after trying again"):
        _pace(tts)
    assert tts.asked[quiet] == 1 + pacing.SILENT_LINE_TRIES
    assert sorted({seed for n, seed in tts.batches if n == 1}) == [
        5 + pacing.RETRY_SEED_STEP * k for k in range(1, pacing.SILENT_LINE_TRIES + 1)
    ]


def test_with_retries_off_a_silent_line_is_an_error_at_once(whole_clip_is_speech):
    quiet = SCRIPT.utterances[3].text
    tts = Voice(lambda text, nth: 0.0 if text == quiet and nth == 0 else 1.0)
    with pytest.raises(UserError, match="no sound for line 4") as e:
        _pace(tts, retry=False)
    assert tts.asked[quiet] == 1 and "even after" not in str(e.value)


def test_a_line_that_comes_back_cut_short_is_recorded_again_and_the_whole_one_kept(
    whole_clip_is_speech,
):
    cut = LONG[2] + "."
    tts = Voice(lambda text, nth: 0.4 if text == cut and nth == 0 else 1.0)
    logs = []
    take = _pace(tts, logs)
    answers = [u for u in take.utterances if u.speaker == "A"]
    rates = [u.words / (u.end_s - u.start_s) for u in answers]
    assert max(rates) == pytest.approx(min(rates), rel=0.02)  # no line races by
    assert all(u.stretch == pytest.approx(answers[0].stretch, rel=0.02) for u in answers)
    assert tts.asked[cut] == 2 and any("sound cut short" in s for s in logs)


def test_a_retry_that_is_no_better_keeps_the_first_sample_and_the_run_goes_on(
    whole_clip_is_speech,
):
    cut = LONG[2] + "."
    tts = Voice(lambda text, nth: 0.4 if text == cut else 1.0)  # short every time
    take = _pace(tts)
    assert tts.asked[cut] == 1 + pacing.SHORT_LINE_TRIES and take.utterances  # bounded, no error


def test_lines_that_come_back_whole_are_recorded_once(whole_clip_is_speech):
    steady = Voice()
    _pace(steady)
    assert all(steady.asked[a + "."] == 1 for a in LONG)


def test_with_retries_off_a_line_cut_short_is_not_recorded_again(whole_clip_is_speech):
    cut = LONG[2] + "."
    off = Voice(lambda text, nth: 0.4 if text == cut and nth == 0 else 1.0)
    _pace(off, retry=False)
    assert off.asked[cut] == 1


# --- the script writer ------------------------------------------------------------------------
PLAN = {"caption": "People v. Doe", "examiner_last_name": "Harris", "witness_name": "Ann Lee",
        "witness_gender": "female", "witness_role": "neighbor", "topic": "boundary dispute",
        "beats": ["background", "the night"]}  # fmt: skip
CHUNK = "".join(f"Q. Where were you at {i}:00 p.m. on the night in question?\n"
                f"A. I was walking home along Main Street with my sister, number {i}.\n"
                for i in range(1, 9))  # fmt: skip


class Writer:
    name, model, local = "fake", "fake-1", True

    def __init__(self, write):
        self.write, self.writes, self.plan_seeds = write, 0, []

    def chat(self, messages, *, schema=None, seed=None, **kw):
        from steno_dictation.llm import ChatResult

        if schema is not None:
            self.plan_seeds.append(seed)
            return ChatResult(json.dumps(PLAN), self.model, seconds=0.1)
        self.writes += 1
        return ChatResult(self.write(self.writes), self.model, seconds=0.1)


def _write(llm, logs=None, auto_retry=True):
    from steno_dictation.generate import ScriptGenerator, ScriptRequest
    from steno_dictation.wordcount import CountMethod

    gen = ScriptGenerator(llm, log=(logs if logs is not None else []).append)
    gen.auto_retry = auto_retry
    return gen.generate(ScriptRequest("x", "qa", 100, CountMethod.ACTUAL, seed=3))


def test_a_script_that_comes_out_empty_is_written_again_from_the_plan_up():
    from steno_dictation.generate import script_gen

    llm = Writer(lambda n: "I'm sorry, I can't continue." if n <= 3 else CHUNK)
    logs = []
    res = _write(llm, logs)
    assert res.words >= 90 and res.script.turns
    assert llm.plan_seeds == [3, 3 + script_gen.SCRIPT_RETRY_SEED_STEP]  # a new sample
    assert any("too short (0 of 100 words); writing it again" in s for s in logs)


def test_a_writer_that_never_writes_a_line_is_a_plain_error_not_an_empty_script():
    from steno_dictation.generate import script_gen

    llm = Writer(lambda n: "I'm sorry, I can't continue.")
    with pytest.raises(script_gen.WriterReplyError) as e:
        _write(llm)
    assert len(llm.plan_seeds) == script_gen.SCRIPT_TRIES  # bounded
    assert explain(e.value).message == script_gen.NO_SCRIPT  # as written, for the user
    assert "step 2, Write script" in script_gen.NO_SCRIPT


def test_with_retries_off_the_writer_gets_one_try():
    from steno_dictation.generate import script_gen

    llm = Writer(lambda n: "I'm sorry, I can't continue." if n <= 3 else CHUNK)
    with pytest.raises(script_gen.WriterReplyError):
        _write(llm, auto_retry=False)
    assert llm.plan_seeds == [3]


def test_a_writer_that_keeps_replying_badly_is_said_without_the_parse_error():
    from steno_dictation.generate.script_gen import BAD_REPLY, WriterReplyError

    got = explain(WriterReplyError(BAD_REPLY.format(n=3), "no valid reply: Expecting value"))
    assert "3 times in a row" in got.message and "Expecting value" not in got.message


def test_a_cloud_writers_error_keeps_its_code_for_the_details_only():
    from steno_dictation import errors
    from steno_dictation.llm import LLMError

    cloud = explain(LLMError("Anthropic API error: 529 overloaded_error"))
    assert cloud.kind == "writer" and cloud.message == errors.WRITER_FAILED
    assert "529" not in cloud.message and "529" in cloud.details


def test_a_writer_too_big_for_the_memory_says_to_pick_a_smaller_one():
    from steno_dictation import errors
    from steno_dictation.llm import LLMError

    big = explain(LLMError("Ollama error 500: model requires more system memory (19.2 GiB) "
                           "than is available (7.1 GiB)"))  # fmt: skip
    assert big.message == errors.WRITER_TOO_BIG and "smaller writer" in big.message


@pytest.mark.parametrize(
    "name",
    ["WRITER_FAILED", "WRITER_CUT_OFF", "OTHER", "FILE_MAKING", "ENGINE_FAILED", "BAD_REPLY"],
)
def test_writer_and_engine_messages_have_no_jargon(name):
    from steno_dictation import errors
    from steno_dictation.generate import script_gen

    text = (getattr(errors, name, None) or getattr(script_gen, name)).lower()
    assert not any(w in text for w in ("json", "token", "llm", "worker", "vram", "exception"))


# --- a web page that doesn't come -------------------------------------------------------------
def _flaky_fetch(monkeypatch, failures: int, error=None):
    from steno_dictation.generate import sources

    tries, pauses = [], []

    def once(url, allow_private, timeout_s, limit):
        tries.append(url)
        if len(tries) <= failures:
            raise error or sources._TryAgain(f"The app couldn't get {url}.")
        return bytearray(b"Four score and seven years ago."), "text/plain", "utf-8", url

    monkeypatch.setattr(sources, "_fetch_once", once)
    monkeypatch.setattr(sources, "_sleep", pauses.append)
    return tries, pauses


def test_a_page_that_doesnt_come_is_asked_for_again(monkeypatch):
    from steno_dictation.generate import sources

    tries, pauses = _flaky_fetch(monkeypatch, failures=2)
    doc = sources.fetch_url("https://example.com/speech.txt")
    assert doc.text.startswith("Four score") and len(tries) == 3
    assert pauses == list(sources.FETCH_PAUSES_S)  # a growing pause between tries


def test_a_page_that_never_comes_is_one_plain_error_after_a_bounded_number_of_tries(monkeypatch):
    from steno_dictation.generate import sources

    tries, _ = _flaky_fetch(monkeypatch, failures=99)
    with pytest.raises(sources.SourceError, match="couldn't get https://example.com/x") as e:
        sources.fetch_url("https://example.com/x")
    assert len(tries) == sources.FETCH_TRIES and type(e.value) is sources.SourceError


def test_a_page_the_site_refuses_isnt_asked_for_again(monkeypatch):
    from steno_dictation.generate import sources

    tries, pauses = _flaky_fetch(monkeypatch, 99, sources.SourceError("no page (error 404)"))
    with pytest.raises(sources.SourceError, match="error 404"):
        sources.fetch_url("https://example.com/x")
    assert len(tries) == 1 and pauses == []


# --- MP3s and videos --------------------------------------------------------------------------
def _ffmpeg(monkeypatch, failures: int):
    from steno_dictation.pipeline import export

    runs = []

    def run(cmd, **kw):
        runs.append(cmd)
        if len(runs) <= failures:
            return subprocess.CompletedProcess(cmd, 1, "", "Permission denied")
        Path(cmd[-1]).write_bytes(b"mp3")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(export.subprocess, "run", run)
    return runs


def test_an_mp3_that_fails_once_is_made_on_the_second_try(tmp_path, monkeypatch):
    from steno_dictation.pipeline import export

    runs = _ffmpeg(monkeypatch, failures=1)
    (tmp_path / "a.wav").write_bytes(b"wav")
    export.write_mp3(tmp_path / "a.wav", tmp_path / "a.mp3")
    assert len(runs) == 2 and (tmp_path / "a.mp3").read_bytes() == b"mp3"


def test_an_mp3_that_keeps_failing_stops_after_two_tries_and_leaves_nothing(tmp_path, monkeypatch):
    from steno_dictation.pipeline import export

    runs = _ffmpeg(monkeypatch, failures=99)
    (tmp_path / "a.wav").write_bytes(b"wav")
    with pytest.raises(RuntimeError, match="ffmpeg failed .*Permission denied") as e:
        export.write_mp3(tmp_path / "a.wav", tmp_path / "a.mp3")
    assert len(runs) == export.FFMPEG_TRIES == 2
    assert [p.name for p in tmp_path.iterdir()] == ["a.wav"]
    assert "even on a second try" in explain(e.value).message


def test_with_retries_off_an_mp3_gets_one_try(tmp_path, monkeypatch):
    from steno_dictation.pipeline import export

    runs = _ffmpeg(monkeypatch, failures=1)
    (tmp_path / "a.wav").write_bytes(b"wav")
    with pytest.raises(RuntimeError):
        export.write_mp3(tmp_path / "a.wav", tmp_path / "a.mp3", tries=1)
    assert len(runs) == 1


def test_an_ffmpeg_run_that_hangs_is_tried_once_more(monkeypatch):
    from steno_dictation.pipeline import export

    runs = []

    def run(cmd, **kw):
        runs.append(cmd)
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(export.subprocess, "run", run)
    with pytest.raises(subprocess.TimeoutExpired):
        export.run_ffmpeg(["ffmpeg"], timeout=1)
    assert len(runs) == 2


# --- a whole run ------------------------------------------------------------------------------
def _tones():
    class Tones:
        seed, calls = 0, 0

        def synthesize_many(self, reqs):
            Tones.calls += 1
            t = np.arange(int(0.8 * 24000)) / 24000
            tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
            return [SynthesisResult(tone, 24000) for _ in reqs]

    return Tones


def _job(tmp_path, extra="", takes=1):
    from steno_dictation.jobs import parse_job

    names = []
    for k in range(takes):
        script = tmp_path / f"s{k}.txt"
        script.write_text("Q. Where were you?\nA. At home all evening.\n" * 6, encoding="utf-8")
        names.append(f"{{script: '{script.as_posix()}', wpm: 180, name: take{k}}}")
    return parse_job(f"name: w\nasr: false\nmp3: false\n{extra}variants: [{', '.join(names)}]\n")


def _run(job, out, monkeypatch, tones=None):
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job

    pytest.importorskip("silero_vad")  # the local-gpu group: not in every install
    tones = tones or _tones()
    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: tones())
    warnings, logs = [], []
    run_job(
        job,
        out,
        log=logs.append,
        events=lambda kind, **d: warnings.append(d["text"]) if kind == "warning" else None,
    )
    return warnings, logs, tones


def test_a_recording_is_never_lost_to_its_mp3(tmp_path, monkeypatch):
    """ffmpeg failing (after its own second try) used to fail the run before the recording
    counted as made, so the next run recorded everything again."""
    from steno_dictation.layout import Take
    from steno_dictation.pipeline import export

    made = []

    def no_mp3(wav, mp3, **kw):
        made.append(kw)
        raise RuntimeError("ffmpeg failed (1): Permission denied")

    monkeypatch.setattr(export, "write_mp3", no_mp3)
    out = tmp_path / "out"
    warnings, _, tones = _run(_job(tmp_path, "mp3: true\n"), out, monkeypatch)
    t = Take(out / "recordings" / "take0")
    assert t.wav.is_file() and t.answer_key.is_file() and not t.mp3.exists()
    assert len(warnings) == 1 and len(made) == 1  # said once, not once per place it's tried
    assert f"MP3 of ‘{t.media_name}’ couldn't be made" in warnings[0]
    assert "recording itself is saved" in warnings[0] and "ffmpeg" not in warnings[0]

    def works(wav, mp3, **kw):
        Path(mp3).write_bytes(b"mp3")

    monkeypatch.setattr(export, "write_mp3", works)
    n = tones.calls
    warnings, logs, _ = _run(_job(tmp_path, "mp3: true\n"), out, monkeypatch, tones)
    assert warnings == [] and t.mp3.is_file()
    assert tones.calls == n and any("reusing it" in s for s in logs)  # not recorded again


def test_one_video_that_cant_be_made_doesnt_cost_the_others(tmp_path, monkeypatch):
    import steno_dictation.video as video_mod

    asked = []

    def make_video(take_dir, log=print, scenes=None):
        asked.append((Path(take_dir).name, scenes))
        if Path(take_dir).name == "take0":
            raise RuntimeError("ffmpeg failed (1): Invalid data found")

    monkeypatch.setattr(video_mod, "make_video", make_video)
    job = _job(tmp_path, "video: true\nillustrate: false\n", takes=2)
    warnings, _, _ = _run(job, tmp_path / "out", monkeypatch)
    assert asked == [("take0", None), ("take1", None)]  # no pictures: no title-card second try
    assert len(warnings) == 1 and "couldn't be made for ‘" in warnings[0]
    assert "The others were made" in warnings[0] and "ffmpeg" not in warnings[0]


@pytest.fixture
def pictures_break_videos(monkeypatch):
    """A video maker that fails whenever pictures are used (``scenes`` None); the scenes
    each try was given."""
    import steno_dictation.video as video_mod
    from steno_dictation import jobs

    asked = []

    def make_video(take_dir, log=print, scenes=None, retry=True):
        asked.append(scenes)
        if scenes is None:
            raise RuntimeError("ffmpeg failed (1): Invalid PNG")

    monkeypatch.setattr(video_mod, "make_video", make_video)
    monkeypatch.setattr(jobs, "_draw_pictures", lambda *a: None)
    return asked


def test_a_video_whose_pictures_are_the_trouble_gets_a_title_card(tmp_path, pictures_break_videos):
    from steno_dictation import jobs

    warned = []
    job = _job(tmp_path, "video: true\nillustrate: true\n")
    failed = jobs._make_videos(job, [tmp_path / "a"], lambda s: None,
                               lambda kind, **d: warned.append(d.get("text")))  # fmt: skip
    assert pictures_break_videos == [None, []] and failed == []
    assert any(w and "title card instead of its pictures" in w for w in warned)


def test_with_retries_off_a_video_with_pictures_gets_no_title_card_try(
    tmp_path, pictures_break_videos
):
    from steno_dictation import jobs

    job = _job(tmp_path, "video: true\nillustrate: true\nauto_retry: false\n")
    assert len(jobs._make_videos(job, [tmp_path / "a"], lambda s: None, lambda k, **d: 0)) == 1
    assert pictures_break_videos == [None]


def test_a_speech_check_that_fails_once_is_run_again_quietly(tmp_path, monkeypatch):
    import steno_dictation.pipeline.validate as validate_mod
    from steno_dictation.layout import Take
    from steno_dictation.pipeline.export import read_render
    from steno_dictation.pipeline.validate import AsrValidation, WindowStats

    tried = []

    def check(take):
        tried.append(1)
        if len(tried) == 1:
            raise ConnectionError("the model's download dropped")
        return AsrValidation(WindowStats(np.array([0.0]), np.array([180.0]), 180, 0.12), 0.0,
                             1.0, "x", "fake")  # fmt: skip

    monkeypatch.setattr(validate_mod, "asr_validate", check)
    out = tmp_path / "out"
    warnings, logs, _ = _run(_job(tmp_path, "asr: true\n"), out, monkeypatch)
    assert len(tried) == 2 and warnings == []
    assert read_render(Take(out / "recordings" / "take0"))["checked"]
    assert any("trying once more" in s for s in logs)


@pytest.fixture
def speech_check_never_runs(monkeypatch):
    """Every speech check fails as if offline; the list counts the tries."""
    import steno_dictation.pipeline.validate as validate_mod

    tried = []

    def check(take):
        tried.append(1)
        raise ConnectionError("getaddrinfo failed")

    monkeypatch.setattr(validate_mod, "asr_validate", check)
    return tried


def test_a_speech_check_that_keeps_failing_is_one_warning_and_the_recording_is_kept(
    tmp_path, monkeypatch, speech_check_never_runs
):
    from steno_dictation import jobs
    from steno_dictation.layout import Take

    out = tmp_path / "out"
    warnings, _, _ = _run(_job(tmp_path, "asr: true\n"), out, monkeypatch)
    assert len(speech_check_never_runs) == jobs.CHECK_TRIES and len(warnings) == 1
    assert "speech check couldn't run" in warnings[0] and "recording is saved" in warnings[0]
    assert Take(out / "recordings" / "take0").wav.is_file()


def test_with_retries_off_the_speech_check_gets_one_try(
    tmp_path, monkeypatch, speech_check_never_runs
):
    _run(_job(tmp_path, "asr: true\nauto_retry: false\n"), tmp_path / "off", monkeypatch)
    assert len(speech_check_never_runs) == 1


def test_automatic_retries_are_on_unless_the_job_says_otherwise():
    from steno_dictation.jobs import Job, parse_job, settings_schema

    field = next(f for f in settings_schema(Job) if f["name"] == "auto_retry")
    assert field["default"] is True and "try it again" in field["help"]
    assert parse_job("idea: x\nvariants: [{wpm: 200}]\n").auto_retry is True


def test_the_job_setting_turns_every_automatic_retry_off():
    from steno_dictation.jobs import _set_retries, parse_job

    writer = SimpleNamespace(retries=2)  # like OllamaProvider
    gen = SimpleNamespace(auto_retry=True)  # like ScriptGenerator
    voices = SimpleNamespace(restarts=2, seed=0)  # like the clone providers
    plain = SimpleNamespace()  # a provider with nothing to turn off
    _set_retries(parse_job("idea: x\nvariants: [{wpm: 200}]\n"), writer, gen, voices, plain)
    assert (writer.retries, gen.auto_retry, voices.restarts) == (2, True, 2)
    off = parse_job("idea: x\nauto_retry: false\nvariants: [{wpm: 200}]\n")
    _set_retries(off, writer, gen, voices, plain)
    assert (writer.retries, gen.auto_retry, voices.restarts) == (0, False, 0)
    assert voices.seed == 0 and vars(plain) == {}


def test_the_real_writer_and_engines_have_the_switches_the_job_turns_off():
    from steno_dictation.generate import ScriptGenerator
    from steno_dictation.imagegen import ImageGenerator
    from steno_dictation.llm.ollama import RETRIES, OllamaProvider
    from steno_dictation.tts.clone import Qwen3TTSProvider

    assert OllamaProvider().retries == RETRIES == 2
    assert ScriptGenerator(SimpleNamespace()).auto_retry is True
    assert Qwen3TTSProvider().restarts == worker_mod.ENGINE_RESTARTS == 2
    assert ImageGenerator().restarts == worker_mod.ENGINE_RESTARTS


@pytest.mark.parametrize("hiss", [0.0, 0.001])
def test_a_clip_of_silence_or_faint_hiss_counts_as_no_sound(monkeypatch, hiss):
    """2026-12-23: it has a length, so it passed as good, and the key had words the audio lacks."""
    quiet = SCRIPT.utterances[3].text

    class Hissing(Voice):
        def synthesize_many(self, reqs):
            first = [self.asked.get(text, 0) == 0 for text, _, _ in reqs]
            out = super().synthesize_many(reqs)
            for r, (text, _, _), nth0 in zip(out, reqs, first, strict=True):
                if text == quiet and nth0:
                    noise = np.random.default_rng(1).uniform(-1, 1, len(r.audio))  # not cut short
                    object.__setattr__(r, "audio", (noise * hiss).astype(np.float32))
            return out

    def vad(a, sr):  # finds nothing in silence, so the clip comes back untrimmed
        segs = [(0.0, len(a) / sr)] if np.abs(a).max() > 0.01 else []
        return SpeechSegments(segs, len(a) / sr)

    monkeypatch.setattr(pacing, "detect_speech", vad)
    tts = Hissing()
    take = _pace(tts)
    assert tts.asked[quiet] == 2  # recorded again
    line = take.utterances[3]
    a, b = int(line.start_s * SR), int(line.end_s * SR)
    assert np.abs(take.audio[a:b]).max() > 0.05


@pytest.mark.parametrize("extra, tries", [("", 2), ("auto_retry: false\n", 1)])
def test_with_retries_off_everything_gets_one_try(tmp_path, monkeypatch, extra, tries):
    import steno_dictation.pipeline.export as export
    import steno_dictation.pipeline.pacing as pacing

    asked = []

    def broken(cmd, timeout, tries):
        asked.append(tries)
        raise RuntimeError("ffmpeg failed (1)")

    def pace(*args, **kw):
        lines.append(kw.get("retry", True))
        return pace_take(*args, **kw)

    lines = []
    monkeypatch.setattr(pacing, "pace_take", pace)
    monkeypatch.setattr(export, "run_ffmpeg", broken)
    job = _job(tmp_path, f"mp3: true\nvideo: true\nillustrate: false\n{extra}")
    warnings, _, _ = _run(job, tmp_path / "out", monkeypatch)
    assert asked == [tries, tries]  # the MP3, the video
    assert lines == [tries == 2]  # a silent line
    assert "MP3" in warnings[0] and "videos couldn't be made" in warnings[1]
