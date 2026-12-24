"""What only goes wrong on other people's computers (2026-12-24): a user name with letters
outside English, a PC that goes to sleep during a run, and a proxy set in Windows."""

import io
import json
import queue
import shutil
import sys
import threading
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from gui_helpers import _setup_page, fake_service, isolated, make_window  # noqa: F401
from steno_dictation import awake
from steno_dictation.llm.ollama import OllamaProvider


# --- Silero in a folder with letters outside English ---------------------------------------------
def test_the_speech_detector_loads_from_a_folder_named_after_jose(tmp_path, monkeypatch):
    silero_vad = pytest.importorskip("silero_vad")
    import numpy as np

    from steno_dictation.audio import vad

    package = tmp_path / "José 山田" / "silero_vad"
    shutil.copytree(
        Path(silero_vad.__file__).parent, package, ignore=shutil.ignore_patterns("*.onnx")
    )
    monkeypatch.syspath_prepend(str(package.parent))
    for name in [m for m in sys.modules if m.partition(".")[0] == "silero_vad"]:
        monkeypatch.delitem(sys.modules, name)
    vad._model.cache_clear()
    try:
        found = vad.detect_speech(np.zeros(16000, dtype=np.float32), 16000)
        assert Path(sys.modules["silero_vad"].__file__).parent == package  # the copy was used
        assert found.segments == [] and found.total_s == 1.0
        assert not vad._model().training
    finally:
        vad._model.cache_clear()
        for name in [m for m in sys.modules if m.partition(".")[0] == "silero_vad"]:
            del sys.modules[name]  # monkeypatch puts the real ones back


# --- staying awake -------------------------------------------------------------------------------
ON, OFF = 0x80000001, 0x80000000  # the system stays on (not the display); back to normal


@pytest.fixture
def asked(monkeypatch):
    """What Windows was asked for, in order."""
    calls = []
    monkeypatch.setattr(awake, "_set_state", calls.append)
    monkeypatch.setattr(awake, "_held", threading.local())
    return calls


def test_rented_work_inside_a_run_doesnt_end_the_runs_own_request(asked):
    with awake.awake():
        with pytest.raises(ValueError), awake.awake():
            raise ValueError
        assert asked == [ON]
    assert asked == [ON, OFF]
    awake.stop()  # one too many does no harm
    awake.start()
    assert asked == [ON, OFF, ON]


def test_each_thread_asks_for_itself(asked):
    """Windows keeps the request per thread: another thread's end mustn't count for this one."""
    with awake.awake():
        t = threading.Thread(target=lambda: (awake.start(), awake.stop()))
        t.start()
        t.join()
        assert asked == [ON, ON, OFF]
    assert asked == [ON, ON, OFF, OFF]


@pytest.mark.parametrize("fails", [False, True])
def test_the_computer_stays_awake_for_a_whole_run(tmp_path, monkeypatch, asked, fails):
    from steno_dictation.service import runner

    during = []

    def run_job(job, out_dir, **kw):
        during.extend(asked)
        if fails:
            raise RuntimeError("no")
        return out_dir

    job = tmp_path / "job.yaml"
    job.write_text("name: t\nidea: a fire\nvariants: [{category: qa}]\n", encoding="utf-8")
    monkeypatch.setattr("steno_dictation.jobs.run_job", run_job)
    monkeypatch.setattr("steno_dictation.service.system.describe_hardware", lambda: [])
    monkeypatch.setattr(sys, "stdin", io.StringIO("go\n"))
    monkeypatch.setattr(runner, "_exit_when_parent_goes", lambda: None)  # would os._exit pytest
    monkeypatch.setattr(runner, "_keep_everything_in_the_log", lambda: None)
    monkeypatch.setattr(warnings, "formatwarning", warnings.formatwarning)  # main sets it
    monkeypatch.setattr(runner, "claim_stdout", io.StringIO)
    assert runner.main([str(job), str(tmp_path / "o")]) == int(fails)
    assert during == [ON] and asked == [ON, OFF]


def test_the_computer_stays_awake_for_setups_downloads(tmp_path, monkeypatch, asked):
    from steno_dictation.service import firstrun

    seen = []
    monkeypatch.setattr(firstrun, "get_engine", lambda *a: seen.append(list(asked)) or "ok")
    done = tmp_path / "done.txt"
    assert firstrun.main(["--progress", str(tmp_path / "p"), "--done", str(done), "--voices"]) == 0
    assert seen == [[ON]] and asked == [ON, OFF]


# --- an engine after the computer slept ----------------------------------------------------------
class _Replies:
    """The engine's replies: each wait takes the next of ``waits`` seconds and brings nothing,
    then the reply comes."""

    def __init__(self, clock, waits):
        self.clock, self.waits = clock, list(waits)

    def get(self, timeout):
        if not self.waits:
            return '{"ok": true}\n'
        self.clock.now += self.waits.pop(0)
        raise queue.Empty


def _waiting_engine(monkeypatch, waits):
    import steno_dictation.tts.worker as worker_mod

    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(worker_mod, "time", SimpleNamespace(monotonic=lambda: clock.now))
    w = worker_mod.EngineWorker("fake")
    killed = []
    w._proc = SimpleNamespace(kill=lambda: killed.append(True), poll=lambda: 0, returncode=0)
    w._lines = _Replies(clock, waits)
    monkeypatch.setattr(w, "_log_size", lambda: 7)  # nothing new in its log
    monkeypatch.setattr(w, "_note", lambda text: None)
    monkeypatch.setattr(w, "_tail", lambda: "")
    return worker_mod, w, killed


def test_an_engine_isnt_stopped_because_the_computer_slept(monkeypatch):
    # nearly at the limit, then asleep for eight hours, then working again for a while
    waits = [5.0] * 170 + [8 * 3600.0] + [5.0] * 170
    _, w, killed = _waiting_engine(monkeypatch, waits)
    assert w._readline().startswith("{") and not killed


def test_an_engine_stuck_since_before_the_computer_slept_is_still_stopped(monkeypatch):
    worker_mod, w, killed = _waiting_engine(monkeypatch, [8 * 3600.0] + [5.0] * 200)
    with pytest.raises(worker_mod.WorkerTimeout, match="nothing for 15 minutes"):
        w._readline()
    assert killed


# --- this computer's own servers and Windows' proxy ----------------------------------------------
@pytest.fixture
def server(monkeypatch):
    """A small Ollama (and OpenAI-compatible server) on this computer, and a proxy that nothing
    answers at, which is what a company's proxy amounts to for 127.0.0.1."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, data):
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            asked.append(self.path)
            self._reply({"version": "0.12.6", "models": []})

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            asked.append(self.path)
            if self.path.endswith("/chat/completions"):
                message = {"role": "assistant", "content": "Q. Yes?"}
                self._reply({"id": "1", "object": "chat.completion", "created": 1, "model": "m",
                             "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": message}]})  # fmt: skip
            else:
                self._reply({"message": {"content": "Q. Yes?"}, "done": True, "status": "success"})

        def log_message(self, *args):
            pass

    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{httpd.server_port}", asked=asked)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)


def test_ollama_on_this_computer_is_asked_directly(server):
    p = OllamaProvider(host=server.url)
    assert p.version() == "0.12.6"
    parts, _, final = p._stream({}, "m", None)
    assert parts == ["Q. Yes?"] and final["done"]


@pytest.mark.parametrize(
    ("host", "proxies"),
    [("http://localhost:11434", False), ("127.8.0.1", False), ("http://[::1]:11434", False),
     ("192.168.1.5", True), ("https://ollama.example.org", True)],
)  # fmt: skip
def test_only_an_ollama_somewhere_else_may_go_through_a_proxy(host, proxies):
    assert OllamaProvider(host=host)._client.trust_env is proxies


def test_the_writers_download_asks_this_computers_ollama_directly(server):
    from steno_dictation.service import installer

    said = []
    installer.pull_model("gemma4:26b", lambda s, f: said.append(s), host=server.url)
    assert said == ["success"] and server.asked == ["/api/pull"]


def test_a_stopped_runs_writer_is_unloaded_directly(server, monkeypatch):
    import steno_dictation.service.jobservice as js

    monkeypatch.setattr(js.time, "sleep", lambda s: None)
    js._unload_ollama({"provider": "ollama", "local": True, "model": "m", "host": server.url})
    assert server.asked == ["/api/generate", "/api/ps"]


def test_a_writer_like_lm_studio_on_this_computer_is_asked_directly(server, monkeypatch):
    from steno_dictation.llm import cloud

    monkeypatch.setattr(cloud, "SDK_RETRIES", 0)
    p = cloud.OpenAIProvider("m", base_url=f"{server.url}/v1")
    assert p.chat([{"role": "user", "content": "Hi"}]).text == "Q. Yes?"


# --- Set up's installs ---------------------------------------------------------------------------
def test_the_computer_stays_awake_while_set_up_installs(qtbot, tmp_path, monkeypatch, asked):
    """An engine that can't start, and a writer download, each end their request once."""
    import os

    from steno_dictation.service import installer

    monkeypatch.setattr(installer, "engine_sync", lambda engine: installer.Command(
        str(tmp_path / "missing.exe"), [], dict(os.environ), tmp_path, "Installing"))  # fmt: skip
    during = []
    monkeypatch.setattr(installer, "pull_model", lambda *a, **k: during.append(list(asked)))
    _, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    page._run("voices", installer.engine_sync("qwen3tts"))
    qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    assert asked == [ON, OFF]
    page._pull_writer()
    qtbot.waitUntil(lambda: page._pull is None, timeout=20000)
    assert during == [[ON, OFF, ON]] and asked == [ON, OFF, ON, OFF]
