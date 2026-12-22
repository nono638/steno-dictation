"""Engine workers that crash, hang, or garble their replies fail cleanly (2026-11-01)."""

import sys
import types
from pathlib import Path

import pytest

import steno_dictation.tts.worker as worker_mod

HEADER = "import json, sys, time\n"
SERVE = """
for line in sys.stdin:
    req = json.loads(line)
    op = req["op"]
"""


def _render_in_batches():
    """engines/_worker.py is standard library only, so it loads here without an engine's env."""
    import importlib.util

    path = Path(worker_mod.__file__).parents[3] / "engines" / "_worker.py"
    spec = importlib.util.spec_from_file_location("engine_worker_protocol", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.render_in_batches


class _NoMemory(RuntimeError):
    pass


def _oom(e):
    return isinstance(e, _NoMemory)


def test_a_batch_that_runs_out_of_memory_is_retried_smaller_with_no_line_lost():
    run = _render_in_batches()
    done, freed, tried = [], [], []

    def render(chunk, start):
        tried.append((start, len(chunk)))
        if len(chunk) > 2:
            raise _NoMemory("out of memory")
        done.extend(chunk)

    items = list(range(10))
    assert run(items, 8, render, _oom, lambda: freed.append(1)) == 2
    assert done == items  # every line once, in order
    assert tried[:3] == [(0, 8), (0, 4), (0, 2)] and tried[3] == (2, 2)  # same lines, then on
    assert len(freed) == 2  # once for each failed size


def test_batches_without_trouble_keep_their_size_and_their_starts():
    run = _render_in_batches()
    seen = []
    assert run(list(range(5)), 2, lambda c, s: seen.append((s, c)), _oom, lambda: None) == 2
    assert seen == [(0, [0, 1]), (2, [2, 3]), (4, [4])]


def test_one_line_that_doesnt_fit_in_memory_is_a_real_failure():
    run = _render_in_batches()

    def no_memory(chunk, start):
        raise _NoMemory("out of memory")

    with pytest.raises(_NoMemory):
        run(["a"], 1, no_memory, _oom, lambda: pytest.fail("nothing left to try"))


def test_an_error_other_than_memory_is_never_retried_smaller():
    run = _render_in_batches()

    def broken(chunk, start):
        raise ValueError("bad text")

    with pytest.raises(ValueError):
        run(["a", "b"], 2, broken, _oom, lambda: pytest.fail("not a memory problem"))


START_STALL_S = 30.0  # starting Python on a busy machine can take seconds with nothing logged


@pytest.fixture
def fake_engine(tmp_path, monkeypatch):
    """A worker made from ``body``. ``stall_s``: the worker is started (and says hello) under
    the generous ``START_STALL_S``, then given this short limit, so only the request under test
    can time out."""
    made = []

    def make(body: str, device: str = "cuda", hello_ok: bool = True,
             obeys_shutdown: bool = True, stall_s: float | None = None,
             ) -> worker_mod.EngineWorker:  # fmt: skip
        folder = tmp_path / "fake"
        folder.mkdir(exist_ok=True)
        hello = (f"    if op == 'hello':\n        print(json.dumps({{'ok': {hello_ok}, 'device': "
                 f"'{device}'}}), flush=True)\n        continue\n")  # fmt: skip
        if obeys_shutdown:  # as engines/_worker.py does: reply, then exit
            hello += ("    if op == 'shutdown':\n        print(json.dumps({'ok': True}), "
                      "flush=True)\n        break\n")  # fmt: skip
        (folder / "worker.py").write_text(HEADER + SERVE + hello + body, encoding="utf-8")
        monkeypatch.setattr(worker_mod, "ENGINES_DIR", tmp_path)
        monkeypatch.setattr(worker_mod, "LOG_DIR", tmp_path / "logs")
        monkeypatch.setattr(worker_mod, "engine_python", lambda engine: Path(sys.executable))
        w = worker_mod.EngineWorker("fake")
        w.stall_s, w.poll_s = START_STALL_S, 0.05
        made.append(w)
        if stall_s is not None:
            w.start()
            w.stall_s = stall_s
        return w

    yield make
    for w in made:  # a test that failed halfway leaves no sleeping worker behind
        if w._proc is not None and w._proc.poll() is None:
            w._proc.kill()
            w._proc.wait(timeout=10)
        w.close()


def test_a_worker_that_stops_responding_is_stopped(fake_engine):
    w = fake_engine("    time.sleep(60)\n", stall_s=0.3)
    with pytest.raises(worker_mod.WorkerTimeout, match="stopped responding"):
        w.call("synth")
    assert w._proc.wait(timeout=10) != 0  # killed, not left holding the graphics card


def test_a_worker_that_crashes_says_so(fake_engine):
    w = fake_engine("    sys.exit(3)\n")
    with pytest.raises(worker_mod.WorkerError, match="exited unexpectedly"):
        w.call("synth")
    w.close()


def test_a_garbled_reply_is_an_error(fake_engine):
    w = fake_engine("    print('{not json', flush=True)\n")
    with pytest.raises(worker_mod.WorkerError, match="garbled"):
        w.call("synth")
    w.close()


def test_a_reply_that_does_not_say_ok_is_an_error(fake_engine):
    w = fake_engine("    print(json.dumps({'error': 'no model'}), flush=True)\n")
    with pytest.raises(worker_mod.WorkerError, match="no model"):
        w.call("synth")
    w.close()


def test_a_closed_worker_starts_again_on_the_next_call(fake_engine):
    w = fake_engine("    print(json.dumps({'ok': True, 'n': 1}), flush=True)\n")
    assert w.call("synth") == {"n": 1}
    w.close()
    assert not w.running
    assert w.call("synth") == {"n": 1} and w.running  # same log folder, new process
    w.close()


def test_running_on_the_processor_is_a_warning(fake_engine, monkeypatch):
    said = []
    monkeypatch.setattr(worker_mod, "warning_hooks", [said.append])
    w = fake_engine("    print(json.dumps({'ok': True}), flush=True)\n", device="cpu")
    assert w.call("synth") == {}
    assert w.device == "cpu" and "processor" in said[0]
    w.close()


def test_a_missing_engine_points_to_set_up(monkeypatch, tmp_path):
    monkeypatch.setattr(worker_mod, "engine_python", lambda engine: tmp_path / "nope.exe")
    with pytest.raises(worker_mod.EngineNotInstalled, match="Set up"):
        worker_mod.EngineWorker("qwen3tts").start()


def test_an_engine_error_comes_back_with_the_end_of_its_log(fake_engine):
    w = fake_engine("    sys.stderr.write('torch.OutOfMemoryError: CUDA out of memory\\n')\n"
                    "    sys.stderr.flush()\n"
                    "    print(json.dumps({'ok': False, 'error': 'out of memory'}), flush=True)\n"
                    "    break\n")  # fmt: skip
    with pytest.raises(worker_mod.WorkerError, match="fake worker: out of memory") as e:
        w.call("synth")
    assert "CUDA out of memory" in str(e.value) and "last 15 lines" in str(e.value)
    w.close()


def test_stray_output_before_a_reply_is_skipped(fake_engine):
    w = fake_engine("    print('loading weights 100%', flush=True)\n"
                    "    print(json.dumps({'ok': True, 'clips': 3}), flush=True)\n")  # fmt: skip
    assert w.call("synth") == {"clips": 3}
    proc = w._proc
    w.close()  # asks it to shut down; it exits on its own
    assert proc.returncode == 0 and not w.running and w._log is None


def test_a_worker_that_fails_hello_still_works_without_a_device(fake_engine, monkeypatch):
    said = []
    monkeypatch.setattr(worker_mod, "warning_hooks", [said.append])
    w = fake_engine("    print(json.dumps({'ok': True}), flush=True)\n", device="cpu",
                    hello_ok=False)  # fmt: skip
    assert w.call("synth") == {}
    assert w.device is None and said == []
    w.close()


def test_a_worker_busy_writing_its_log_is_not_stopped(fake_engine):
    """Model downloads and loading print progress; that counts as alive past ``stall_s``. A line
    every 0.05 s against a 0.6 s limit: only a pause twelve times too long could fail it."""
    w = fake_engine("    for i in range(30):\n"
                    "        sys.stderr.write(f'loading {i}\\n');sys.stderr.flush()\n"
                    "        time.sleep(0.05)\n"
                    "    print(json.dumps({'ok': True}), flush=True)\n    break\n",
                    stall_s=0.6)  # fmt: skip
    assert w.call("synth") == {}  # took ~1.5 s, more than twice the stall limit


# A batch that takes 2.5 stall limits: on the card that's stuck, on the processor (4 limits) it
# isn't. Either way the margin is 1.5 limits (0.9 s), so a busy machine can't flip the result.
SLOW_STALL_S = 0.6
SLOW_REPLY = "    time.sleep(1.5)\n    print(json.dumps({'ok': True}), flush=True)\n"


def test_a_slow_batch_on_the_processor_is_not_stuck(fake_engine):
    """One batch on the processor can take longer than ``STALL_S`` with nothing in the log;
    a worker that said it runs on the processor gets ``CPU_STALL_FACTOR`` times as long."""
    w = fake_engine(SLOW_REPLY, device="cpu", stall_s=SLOW_STALL_S)
    assert w.call("synth") == {}


def test_the_same_slow_batch_on_the_card_is_stuck(fake_engine):
    w = fake_engine(SLOW_REPLY, device="cuda", stall_s=SLOW_STALL_S)
    with pytest.raises(worker_mod.WorkerTimeout, match="stopped responding"):
        w.call("synth")


def test_a_stuck_worker_on_the_processor_is_still_stopped_just_later(fake_engine):
    w = fake_engine("    time.sleep(60)\n", device="cpu", stall_s=0.2)
    with pytest.raises(worker_mod.WorkerTimeout):
        w.call("synth")


def test_big_logs_start_over_keeping_one_old_copy(tmp_path):
    log = tmp_path / "qwen3tts-worker.log"
    log.write_text("x" * 50, encoding="utf-8")
    worker_mod._rotate(log, limit=100)
    assert log.exists()
    log.write_text("y" * 150, encoding="utf-8")
    worker_mod._rotate(log, limit=100)
    assert not log.exists() and (tmp_path / "qwen3tts-worker.log.1").read_text() == "y" * 150
    worker_mod._rotate(tmp_path / "missing.log")  # nothing to do, no error


def test_workers_never_get_credentials(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-for-test")
    monkeypatch.setenv("HF_TOKEN", "dummy-for-test")
    monkeypatch.setenv("STENO_HARMLESS", "1")
    env = worker_mod._worker_env()
    assert "ANTHROPIC_API_KEY" not in env and "HF_TOKEN" not in env
    assert env["STENO_HARMLESS"] == "1" and env["PYTHONUNBUFFERED"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_reply_pump_ends_with_none_even_when_the_pipe_breaks():
    import queue

    def stream():
        yield "first\n"
        raise OSError("pipe closed")

    q = queue.Queue()
    worker_mod._pump(stream(), q)
    assert [q.get_nowait(), q.get_nowait()] == ["first\n", None]


def test_not_installed_message_fits_checkout_and_installed_app(monkeypatch):
    monkeypatch.setattr(worker_mod, "INSTALLED", False)
    assert "engine-uv.ps1 chatterbox sync" in worker_mod.not_installed("chatterbox")
    monkeypatch.setattr(worker_mod, "INSTALLED", True)
    msg = worker_mod.not_installed("chatterbox")
    assert "Set up" in msg and "engine-uv" not in msg


def test_tail_without_a_log_is_empty(tmp_path):
    w = worker_mod.EngineWorker("fake")
    w.log_path = tmp_path / "never-written.log"
    assert w._tail() == "" and w._log_size() == -1


def test_a_worker_that_ignores_shutdown_is_killed_on_close(fake_engine):
    w = fake_engine("    print(json.dumps({'ok': True}), flush=True)\n", obeys_shutdown=False)
    w.start()
    proc = w._proc
    w.close(timeout=0.3)
    assert proc.poll() is not None and not w.running and w._log is None


def test_ordinary_tests_cannot_reach_real_models():
    # tests/conftest.py: a forgotten fake fails fast instead of loading a model on the GPU
    import os

    import steno_dictation.asr.whisper as whisper
    from steno_dictation.llm.ollama import OllamaProvider

    with pytest.raises((AssertionError, worker_mod.EngineNotInstalled)):
        worker_mod.EngineWorker("imagegen").start()
    with pytest.raises(AssertionError, match="real Whisper"):
        whisper.import_whisper_model()
    assert os.environ["OLLAMA_HOST"].endswith(":9")
    assert OllamaProvider().host.endswith(":9")


# --- the engine's log -------------------------------------------------------------------------
def test_a_worker_log_says_when_it_started_and_how_it_ended(fake_engine, caplog):
    import logging
    import re

    w = fake_engine("    print(json.dumps({'ok': True}), flush=True)\n")
    with caplog.at_level(logging.INFO, logger="steno.engine"):
        w.call("synth")
        w.close()
    text = w.log_path.read_text(encoding="utf-8")
    assert re.search(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d === starting \(for process \d+\)$", text,
                     re.MULTILINE)  # fmt: skip
    assert "=== stopped (exit code 0)" in text
    said = [r.getMessage() for r in caplog.records]
    assert any("fake engine: process" in s for s in said)
    assert "fake engine: running on cuda" in said and "fake engine: stopped (exit code 0)" in said


def test_a_crash_is_reported_with_its_exit_code(fake_engine):
    w = fake_engine("    sys.exit(3)\n")
    with pytest.raises(worker_mod.WorkerError, match=r"exited unexpectedly \(exit code 3\)"):
        w.call("synth")
    assert "=== exited unexpectedly (exit code 3)" in w.log_path.read_text(encoding="utf-8")
    w.close()


def test_a_stuck_worker_is_noted_in_its_log(fake_engine):
    w = fake_engine("    time.sleep(60)\n", stall_s=0.3)
    with pytest.raises(worker_mod.WorkerTimeout):
        w.call("synth")
    assert "stopping it" in w.log_path.read_text(encoding="utf-8")
    w.close()


def test_a_worker_that_cant_say_hello_is_logged(fake_engine, caplog):
    import logging

    w = fake_engine("    print(json.dumps({'ok': True}), flush=True)\n", hello_ok=False)
    with caplog.at_level(logging.WARNING, logger="steno.engine"):
        w.start()
    assert w.device is None and "no answer when it started" in caplog.text
    w.close()


def _real_worker(tmp_path, body: str) -> Path:
    """A worker on the real ``engines/_worker.py``, as the engines use it."""
    script = tmp_path / "worker.py"
    engines = Path(worker_mod.__file__).parents[3] / "engines"
    script.write_text(
        "import ctypes, sys, faulthandler, time\n"
        "if sys.platform == 'win32': ctypes.windll.kernel32.SetErrorMode(2)\n"
        f"sys.path.insert(0, {str(engines)!r})\n"
        "from _worker import claim_stdout, serve\nPROTO = claim_stdout()\n" + body,
        encoding="utf-8",
    )
    return script


def _talk(script: Path, tmp_path, requests: str):
    import subprocess

    log = tmp_path / "w.log"
    with open(log, "w", encoding="utf-8") as err:
        r = subprocess.run([sys.executable, "-u", str(script)], input=requests, text=True,
                           stdout=subprocess.PIPE, stderr=err, timeout=120)  # fmt: skip
    return r, log.read_text(encoding="utf-8")


def test_the_real_worker_log_has_times_and_never_the_text(tmp_path):
    import json
    import re

    script = _real_worker(tmp_path, (
        "def synth(items):\n    print('a library line')\n    return {'n': len(items)}\n"
        "def bad(items):\n    raise ValueError('no good')\n"
        "serve({'synth': synth, 'bad': bad}, PROTO)\n"))  # fmt: skip
    r, text = _talk(script, tmp_path, (
        '{"op": "synth", "items": [{"text": "a private line of testimony"}]}\n'
        '{"op": "bad", "items": []}\n{"op": "shutdown"}\n'))  # fmt: skip
    replies = [json.loads(line) for line in r.stdout.splitlines()]
    assert replies[0] == {"ok": True, "n": 1} and replies[1]["ok"] is False
    dated = r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d "
    assert re.search(dated + r"synth: starting 1 item\(s\)$", text, re.MULTILINE)
    assert re.search(dated + r"a library line$", text, re.MULTILINE)
    assert re.search(dated + r"synth: done in \d+\.\d s$", text, re.MULTILINE)
    assert re.search(dated + r"bad: failed after \d+\.\d s$", text, re.MULTILINE)
    assert "ValueError: no good" in text and "private line" not in text


def test_a_native_crash_in_a_worker_leaves_its_stack(tmp_path):
    script = _real_worker(tmp_path, (
        "def in_the_model(items=()):\n    faulthandler._sigsegv()\n"
        "serve({'synth': in_the_model}, PROTO)\n"))  # fmt: skip
    r, text = _talk(script, tmp_path, '{"op": "synth", "items": []}\n')
    assert r.returncode != 0 and r.stdout == ""
    assert "in_the_model" in text


def test_a_log_folder_that_cant_be_written_doesnt_stop_a_recording(fake_engine, tmp_path):
    w = fake_engine("    print(json.dumps({'ok': True, 'n': 1}), flush=True)\n")
    blocked = tmp_path / "a file, not a folder"
    blocked.write_text("x", encoding="utf-8")
    w.log_path = blocked / "fake-worker.log"
    try:
        assert w.call("synth")["n"] == 1
    finally:
        w.close()


def _whisper_model(load_fails_on_card=False, card_error=None):
    """A stand-in for faster-whisper's model: records where it was loaded."""
    import types

    made = []

    class Model:
        def __init__(self, name, device, compute_type):
            if device == "cuda" and load_fails_on_card:
                raise RuntimeError("CUDA driver missing")
            self.device = device
            made.append(device)

        def transcribe(self, x, **kw):
            if self.device == "cuda" and card_error:
                raise RuntimeError(card_error)
            word = types.SimpleNamespace(start=0.1, end=0.5, word=" hello ")
            return [types.SimpleNamespace(words=[word], text="hello")], None

    return Model, made


def test_whisper_uses_the_processor_when_the_card_runs_out_of_memory(monkeypatch):
    """Promised since 2026-11-01 (another program can take graphics memory at any time), with
    no test: every other test replaced the class."""
    from steno_dictation.asr import whisper

    audio = whisper.np.zeros(16000, whisper.np.float32)
    model, made = _whisper_model(card_error="CUDA failed with error out of memory")
    monkeypatch.setattr(whisper, "import_whisper_model", lambda: model)
    asr = whisper.WhisperASR()
    assert asr.transcribe_words(audio, 16000) == [(0.1, 0.5, "hello")]
    assert made == ["cuda", "cpu"] and asr.backend == "cpu"


@pytest.mark.parametrize(
    "device, error",
    [("cuda", "CUDA failed with error out of memory"),  # asked for the card by name
     ("auto", "a bug that has nothing to do with the card")],
)  # fmt: skip
def test_whisper_doesnt_retry_when_it_wouldnt_help(monkeypatch, device, error):
    from steno_dictation.asr import whisper

    audio = whisper.np.zeros(16000, whisper.np.float32)
    model, made = _whisper_model(card_error=error)
    monkeypatch.setattr(whisper, "import_whisper_model", lambda: model)
    with pytest.raises(RuntimeError, match=error):
        whisper.WhisperASR(device=device).transcribe_words(audio, 16000)
    assert made == ["cuda"]


def test_whisper_uses_the_processor_when_it_cant_load_on_the_card(monkeypatch):
    from steno_dictation.asr import whisper

    audio = whisper.np.zeros(16000, whisper.np.float32)
    model, made = _whisper_model(load_fails_on_card=True)
    monkeypatch.setattr(whisper, "import_whisper_model", lambda: model)
    asr = whisper.WhisperASR()
    assert asr.transcribe(audio, 16000) == "hello"
    assert made == ["cpu"] and asr.backend == "cpu"


def test_whisper_asked_for_the_card_by_name_fails_when_it_cant_load_there(monkeypatch):
    from steno_dictation.asr import whisper

    model, made = _whisper_model(load_fails_on_card=True)
    monkeypatch.setattr(whisper, "import_whisper_model", lambda: model)
    with pytest.raises(RuntimeError, match="driver missing"):
        whisper.WhisperASR(device="cuda").transcribe(whisper.np.zeros(16000, "float32"), 16000)
    assert made == []


class _RecordingWhisper:
    """Stands in for faster-whisper: says what it was given, and has word times only if asked for
    them, like the real one."""

    seen: list = []
    fails_with = ""

    def __init__(self, name, device, compute_type):
        self.device = device

    def transcribe(self, x, **kw):
        type(self).seen.append((len(x), x.dtype.name, kw.get("language")))
        if type(self).fails_with:
            raise RuntimeError(type(self).fails_with)
        word = types.SimpleNamespace(start=0.1, end=0.5, word=" hello ")
        words = [word] if kw.get("word_timestamps") else None
        return [types.SimpleNamespace(words=words, text=" hello ")], None


@pytest.mark.parametrize("rate", [8000, 24000, 16000])
def test_whisper_always_gets_one_second_as_16_khz(monkeypatch, rate):
    """The voices are 24 kHz: handed over as they are, Whisper hears them slowed down and the
    pace check reads nonsense. GPU tests were the only ones that would have noticed."""
    from steno_dictation.asr import whisper

    monkeypatch.setattr(whisper, "import_whisper_model", lambda: _RecordingWhisper)
    monkeypatch.setattr(_RecordingWhisper, "seen", [])
    monkeypatch.setattr(_RecordingWhisper, "fails_with", "")
    audio = whisper.np.zeros(rate, whisper.np.float64)
    asr = whisper.WhisperASR()
    assert asr.transcribe(audio, rate) == "hello"
    assert asr.transcribe_words(audio, rate) == [(0.1, 0.5, "hello")]
    assert _RecordingWhisper.seen == [(16000, "float32", "en")] * 2


def test_whisper_on_the_processor_has_nowhere_else_to_go(monkeypatch):
    """Already on the processor, an error that mentions the card isn't a reason to load again."""
    from steno_dictation.asr import whisper

    monkeypatch.setattr(whisper, "import_whisper_model", lambda: _RecordingWhisper)
    monkeypatch.setattr(_RecordingWhisper, "seen", [])
    monkeypatch.setattr(_RecordingWhisper, "fails_with", "CUDA failed with error out of memory")
    asr = whisper.WhisperASR(device="cpu")
    with pytest.raises(RuntimeError, match="out of memory"):
        asr.transcribe_words(whisper.np.zeros(16000, whisper.np.float32), 16000)
    assert asr.backend == "cpu" and len(_RecordingWhisper.seen) == 1
