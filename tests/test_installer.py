"""Set up's one-click installs: the commands it builds, how it runs them, and Ollama pulls.
Nothing is installed or downloaded here: processes and HTTP are faked."""

import json
import os
import shutil
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from steno_dictation import _paths, _vcruntime
from steno_dictation.llm.base import LLMError, LLMUnavailable
from steno_dictation.service import installer


@pytest.fixture(autouse=True)
def secrets_in_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-never-reach-a-child")
    monkeypatch.setenv("HF_TOKEN", "hf_should_never_reach_a_child")
    monkeypatch.setenv("MY_DB_PASSWORD", "hunter2")


def _no_secrets(env: dict) -> None:
    assert not {"ANTHROPIC_API_KEY", "HF_TOKEN", "MY_DB_PASSWORD"} & set(env)
    assert not any(v in ("sk-ant-should-never-reach-a-child", "hunter2") for v in env.values())


def test_engine_sync_uses_the_projects_uv_python_and_caches():
    cmd = installer.engine_sync("qwen3tts")
    assert cmd.program == str(installer.UV)
    assert cmd.args[:5] == ["run", "--frozen", "--exact", "--no-progress", "python"]
    assert cmd.cwd == installer.ENGINES_DIR / "qwen3tts"
    env = cmd.env
    assert env["UV_PROJECT_ENVIRONMENT"] == str(_paths.engine_env("qwen3tts"))
    assert env["UV_CACHE_DIR"] == str(_paths.CACHE_DIR / "uv")
    assert env["UV_PYTHON_INSTALL_DIR"] == str(installer.PYTHONS)
    assert env["UV_PYTHON_INSTALL_REGISTRY"] == "0"  # never registered with Windows
    assert env["UV_HTTP_RETRIES"] == "8" and env["UV_CONCURRENT_DOWNLOADS"] == "4"
    assert env["PIP_REQUIRE_VIRTUALENV"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"
    _no_secrets(env)
    assert "qwen3tts" in cmd.what


def test_the_persons_own_uv_settings_dont_reach_installs(monkeypatch):
    """A UV_PROJECT_ENVIRONMENT or UV_OFFLINE someone set for their own work would install the
    engine in the wrong place or not at all. Downloads trust Windows' certificates (antivirus
    and company proxies that inspect HTTPS add their own there)."""
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_INDEX_URL", "https://example.invalid/simple")
    for env in (installer.engine_sync("qwen3tts").env, installer._env()):
        assert "UV_OFFLINE" not in env and "UV_INDEX_URL" not in env
        assert env["UV_SYSTEM_CERTS"] == "1"
        assert env["UV_NO_CONFIG"] == "1"  # nor their uv.toml (%APPDATA%\uv, %PROGRAMDATA%\uv)
    assert installer.engine_sync("qwen3tts").env["UV_PROJECT_ENVIRONMENT"] == str(
        _paths.engine_env("qwen3tts"))  # fmt: skip


def test_uvs_own_certificates_are_kept_if_setup_needed_them(tmp_path, monkeypatch):
    """setup-env.cmd got its downloads only with uv's own list: Windows' would fail here too."""
    monkeypatch.setattr(installer.sys, "prefix", str(tmp_path))
    assert installer._env()["UV_SYSTEM_CERTS"] == "1"
    (tmp_path / installer.OWN_CERTS).write_text("ok")
    assert installer._env()["UV_SYSTEM_CERTS"] == "0"


# --- installed, but does it load? (2026-12-24) --------------------------------------------------
def _run_check(monkeypatch, tmp_path, engine: str, imports: str):
    """The check at the end of an install, run with this test's Python instead of `uv run`."""
    monkeypatch.setitem(installer.CHECKS, engine, imports)
    cmd = installer.Command(sys.executable, installer._check(engine)[1:], dict(os.environ),
                            tmp_path, "checking", tmp_path / "done")  # fmt: skip
    lines = []
    return installer.run(cmd, lines.append), lines


def test_an_engine_that_doesnt_load_isnt_installed_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "runtime_installed", lambda: False)
    code, lines = _run_check(monkeypatch, tmp_path, "qwen3tts",
                             "raise ImportError('DLL load failed: c10.dll')")  # fmt: skip
    assert code == installer.NOT_LOADING and not (tmp_path / "done").exists()
    assert any("DLL load failed" in line for line in lines)  # for the log
    assert "Visual C++ Runtime" in lines[-1] and installer.VC_URL in lines[-1]
    assert lines[-1] == installer.why_stopped(code)  # and for the page
    assert installer.why_stopped(1) == ""


def test_with_the_runtime_there_blocked_files_are_the_likely_cause(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "runtime_installed", lambda: True)
    _, lines = _run_check(monkeypatch, tmp_path, "qwen3tts", "import no_such_module_here")
    assert "antivirus" in lines[-1] and "Visual C++" not in lines[-1]


def test_an_engine_that_loads_is_installed(tmp_path, monkeypatch):
    code, lines = _run_check(monkeypatch, tmp_path, "qwen3tts", "import json")
    assert code == 0 and (tmp_path / "done").exists() and lines[-1] == "it loads"


def test_the_apps_own_check_finds_the_app_in_its_source_folder(tmp_path, monkeypatch):
    """Without the environment's path file, which Python can't read in some user folders."""
    code, lines = _run_check(monkeypatch, tmp_path, "",
                             f"import sys; assert {str(installer.APP_ROOT / 'src')!r} "
                             "== sys.path[0]")  # fmt: skip
    assert code == 0, lines


def test_every_engine_has_a_check_of_what_its_worker_imports():
    engines = {p.parent.name for p in installer.ENGINES_DIR.glob("*/worker.py")}
    assert engines and engines <= set(installer.CHECKS)
    for engine in engines:
        worker = (installer.ENGINES_DIR / engine / "worker.py").read_text(encoding="utf-8")
        last = installer.CHECKS[engine].split(";")[-1].strip()  # from <package> import <class>
        assert last.split()[1] in worker and "torch" in installer.CHECKS[engine]


def test_graphics_card_support_doesnt_count_until_it_has_loaded(tmp_path, monkeypatch):
    """uv puts the libraries in the app's environment one by one: stopped, or without the C++
    runtime, they looked installed after the next start."""
    from steno_dictation.service import compute

    monkeypatch.setattr(installer, "INSTALLED", True)
    monkeypatch.setattr(compute._paths, "INSTALLED", True)
    monkeypatch.setattr(installer.sys, "prefix", str(tmp_path))
    cmd = installer.local_gpu_sync()
    assert "import steno_dictation, torch, ctranslate2" in cmd.args[-3]
    assert compute.local_gpu_installed()  # this checkout has them
    installer.started(cmd)
    assert not compute.local_gpu_installed() and compute.runpod_only()
    installer.finished(cmd, False)
    assert not compute.local_gpu_installed()
    installer.finished(cmd, True)
    assert compute.local_gpu_installed()


# --- the C++ runtime PySide6 brings -------------------------------------------------------------
def test_the_runtime_windows_has_is_used_as_it_is(tmp_path, monkeypatch):
    (tmp_path / "System32").mkdir()
    (tmp_path / "System32" / "msvcp140.dll").write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(_vcruntime.importlib.util, "find_spec", lambda n: pytest.fail("looked"))
    assert _vcruntime.use_bundled_runtime() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DLLs")
def test_a_new_windows_without_the_runtime_uses_pyside6s(tmp_path, monkeypatch):
    monkeypatch.setenv("SystemRoot", str(tmp_path))  # no System32\\msvcp140.dll in it
    loaded = []
    monkeypatch.setattr(_vcruntime.ctypes, "WinDLL", lambda p: loaded.append(Path(p)))
    assert not _vcruntime.runtime_installed() and _vcruntime.use_bundled_runtime() is True
    assert "msvcp140.dll" in [p.name for p in loaded]  # PySide6 still ships it
    assert {p.parent.name for p in loaded} == {"shiboken6"}

    def refused(path):
        raise OSError("blocked")

    monkeypatch.setattr(_vcruntime.ctypes, "WinDLL", refused)
    assert _vcruntime.use_bundled_runtime() is False  # never an error here
    monkeypatch.setattr(_vcruntime.importlib.util, "find_spec", lambda n: None)
    assert _vcruntime.use_bundled_runtime() is False


def test_python_downloads_only_when_none_is_bundled(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "PYTHONS", tmp_path)
    assert installer.engine_sync("chatterbox").env["UV_PYTHON_DOWNLOADS"] == "manual"
    monkeypatch.setattr(installer, "PYTHONS", tmp_path / "missing")
    assert installer.engine_sync("chatterbox").env["UV_PYTHON_DOWNLOADS"] == "automatic"


def test_unknown_engine_is_refused():
    with pytest.raises(FileNotFoundError, match="no engine named nosuch"):
        installer.engine_sync("nosuch")


def test_model_download_runs_in_the_apps_python_if_it_can(monkeypatch):
    """Its Hugging Face library lets Windows check certificates; a RunPod-only install lacks it."""
    import importlib.util

    from steno_dictation.tts.worker import engine_python

    own = Path(installer.sys.executable).with_name("python.exe")
    assert installer.model_download("qwen3tts").program == str(own)
    find = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: None if name == "huggingface_hub" else find(name, *a),
    )

    monkeypatch.setenv("HF_HOME", "D:/shared-hf")
    cmd = installer.model_download("qwen3tts")
    assert cmd.program == str(engine_python("qwen3tts"))
    assert cmd.args[0] == "-c" and "snapshot_download" in cmd.args[1]
    assert cmd.args[2:] == installer.ENGINE_MODELS["qwen3tts"]
    assert cmd.env["HF_HOME"] == "D:/shared-hf"
    _no_secrets(cmd.env)
    compile(cmd.args[1], "<download>", "exec")


def test_model_downloaded_looks_for_a_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    assert not installer.model_downloaded("qwen3tts")
    snaps = tmp_path / "hub" / "models--Qwen--Qwen3-TTS-12Hz-1.7B-Base" / "snapshots"
    snaps.mkdir(parents=True)
    assert not installer.model_downloaded("qwen3tts")  # started, nothing finished
    (snaps / "abc123").mkdir()
    assert installer.model_downloaded("qwen3tts")
    assert installer.model_downloaded("kokoro")  # no separate model to fetch


def test_an_installed_copy_counts_only_finished_installs(tmp_path, monkeypatch):
    """2026-11-03: uv makes the engine's python.exe before downloading anything, and a model's
    snapshot fills up file by file, so a cancelled install looked complete. An installed copy
    needs the marker its install writes when it finishes; a checkout (engine-uv.ps1 writes
    none) still goes by the files."""

    env = _engine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(installer, "model_done_file", lambda engine: tmp_path / "model.ok")
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    (tmp_path / "hub" / "models--Qwen--Qwen3-TTS-12Hz-1.7B-Base" / "snapshots" / "a").mkdir(
        parents=True)  # fmt: skip
    assert installer.engine_ready("qwen3tts") and installer.model_downloaded("qwen3tts")
    monkeypatch.setattr(installer, "INSTALLED", True)
    assert not installer.engine_ready("qwen3tts") and not installer.model_downloaded("qwen3tts")
    installer.finished(installer.engine_sync("qwen3tts"), True)
    (tmp_path / "model.ok").write_text("ok")
    assert installer.engine_ready("qwen3tts") and installer.model_downloaded("qwen3tts")
    (env / "Scripts" / "python.exe").unlink()
    assert not installer.engine_ready("qwen3tts")  # the marker alone isn't enough
    assert installer.engine_state("qwen3tts") == "missing"


def test_a_stopped_install_in_a_checkout_is_offered_again(tmp_path, monkeypatch):
    """2026-12-30: with no marker, the python.exe a cancelled install leaves looked finished."""
    env = _engine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(installer, "INSTALLED", False)
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    installer.model_snapshots(installer.ENGINE_MODELS["qwen3tts"][0]).joinpath("a").mkdir(
        parents=True)  # fmt: skip
    steps = [(installer.engine_sync("qwen3tts"), installer.engine_ready),
             (installer.model_download("qwen3tts"), installer.model_downloaded)]  # fmt: skip
    for cmd, there in steps:
        assert there("qwen3tts")  # made by engine-uv.ps1, or fetched on first use
        installer.started(cmd)
        installer.finished(cmd, False)
        assert not there("qwen3tts")
        assert env not in cmd.unfinished.parents  # uv refuses a folder with files and no Python
        installer.finished(cmd, True)
        assert there("qwen3tts")


def _engine_env(tmp_path, monkeypatch, home=None):
    """An engine environment laid out as uv makes it, in tmp_path/env, on a Python that's there
    (``home``: this test run's own, unless given)."""
    import steno_dictation.tts.worker as worker

    env = tmp_path / "env"
    (env / "Scripts").mkdir(parents=True)
    (env / "Scripts" / "python.exe").write_bytes(b"")
    home = Path(sys.base_prefix) if home is None else home
    (env / "pyvenv.cfg").write_text(f"home = {home}\nversion_info = 3.12\n", encoding="utf-8")
    monkeypatch.setattr(worker, "engine_python", lambda engine: env / "Scripts" / "python.exe")
    monkeypatch.setattr(installer, "engine_env", lambda engine: env)
    monkeypatch.setattr(installer, "engine_done_file", lambda engine: env / ".steno-ok")
    return env


def test_an_engine_made_for_another_lock_needs_installing_again(tmp_path, monkeypatch):
    """2026-11-11: an upgrade that ships a new engines/<name>/uv.lock kept the old environment as
    "Installed.", and one from an earlier version's install (its marker names no lock) too."""
    _engine_env(tmp_path, monkeypatch)
    engines = tmp_path / "engines"
    (engines / "qwen3tts").mkdir(parents=True)
    (engines / "qwen3tts" / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    lock = engines / "qwen3tts" / "uv.lock"
    lock.write_text("version = 1\n", encoding="utf-8")
    monkeypatch.setattr(installer, "ENGINES_DIR", engines)
    monkeypatch.setattr(installer, "INSTALLED", True)
    done = installer.engine_done_file("qwen3tts")
    done.write_text("ok\n")  # an install from before markers named their lock
    assert installer.engine_state("qwen3tts") == "repair"
    cmd = installer.engine_sync("qwen3tts")
    assert cmd.stamp == f"ok\nlock {installer.lock_stamp('qwen3tts')}\n" and cmd.fresh is None
    installer.started(cmd)
    installer.finished(cmd, True)
    assert installer.engine_state("qwen3tts") == "ready"
    lock.write_text("version = 1\n# torch 2.12\n", encoding="utf-8")  # the next version's
    assert installer.engine_state("qwen3tts") == "repair"
    assert not installer.engine_ready("qwen3tts")


def test_an_engine_whose_python_is_gone_is_repaired_from_scratch(tmp_path, monkeypatch):
    """2026-11-11: uninstalling keeps the engines, but their pyvenv.cfg names the bundled Python
    of the copy that made them. Installed again elsewhere, the environment can't run, and
    `uv sync` (checked with uv 0.13) leaves it as it is: so it's set aside first."""
    env = _engine_env(tmp_path, monkeypatch, home=tmp_path / "old-program" / "python")
    (env / ".steno-ok").write_text("ok\n")
    assert installer.engine_state("qwen3tts") == "repair"  # in a checkout too
    monkeypatch.setattr(installer, "INSTALLED", True)
    assert installer.engine_state("qwen3tts") == "repair"
    cmd = installer.engine_sync("qwen3tts")
    assert cmd.fresh == env
    (tmp_path / "env.old-1-2").mkdir()  # left from an earlier repair the app was closed during
    installer.started(cmd)
    assert not env.exists() and not (tmp_path / "env.old-1-2").exists()
    assert not installer.engine_ready("qwen3tts")
    for left in tmp_path.glob("env.old-*"):  # being deleted in the background
        shutil.rmtree(left, ignore_errors=True)


def test_an_environment_whose_settings_name_no_python_is_repaired(tmp_path, monkeypatch):
    env = _engine_env(tmp_path, monkeypatch)
    (env / "pyvenv.cfg").write_text("version_info = 3.12\n", encoding="utf-8")  # no home
    assert installer.engine_state("qwen3tts") == "repair"
    assert installer.engine_sync("qwen3tts").fresh == env


def test_an_environment_that_cant_be_moved_is_deleted_where_it_is(tmp_path, monkeypatch):
    """Antivirus or an open file can stop the rename; uv must still start from nothing."""
    env = _engine_env(tmp_path, monkeypatch, home=tmp_path / "old-program" / "python")
    cmd = installer.engine_sync("qwen3tts")

    def refused(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "rename", refused)
    installer.started(cmd)
    assert not env.exists() and not list(tmp_path.glob("env.old-*"))


def test_setting_aside_a_gone_environment_still_clears_earlier_leftovers(tmp_path, monkeypatch):
    env = _engine_env(tmp_path, monkeypatch, home=tmp_path / "old-program" / "python")
    cmd = installer.engine_sync("qwen3tts")
    shutil.rmtree(env)  # deleted by hand before Set up ran
    (tmp_path / "env.old-1-2" / "Lib").mkdir(parents=True)
    installer.started(cmd)
    assert not env.exists() and not (tmp_path / "env.old-1-2").exists()


def test_an_engine_shipped_without_a_lock_has_an_empty_stamp(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "ENGINES_DIR", tmp_path)
    (tmp_path / "qwen3tts").mkdir()
    assert installer.lock_stamp("qwen3tts") == ""
    (tmp_path / "qwen3tts" / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    assert len(installer.lock_stamp("qwen3tts")) == 16


def test_a_healthy_engine_is_never_set_aside(tmp_path, monkeypatch):
    env = _engine_env(tmp_path, monkeypatch)
    assert installer.engine_sync("qwen3tts").fresh is None
    shutil.rmtree(env)
    assert installer.engine_sync("qwen3tts").fresh is None  # nothing there yet


def test_commands_name_their_markers_and_run_writes_them_only_on_success(tmp_path, monkeypatch):
    assert installer.engine_sync("qwen3tts").done == installer.engine_done_file("qwen3tts")
    assert installer.model_download("qwen3tts").done == installer.model_done_file("qwen3tts")
    done = tmp_path / "sub" / "ok"
    fail = installer.Command(sys.executable, ["-c", "raise SystemExit(4)"], dict(os.environ),
                             tmp_path, "failing", done)  # fmt: skip
    done.parent.mkdir()
    done.write_text("ok")  # from an earlier install
    assert installer.run(fail, lambda line: None) == 4
    assert not done.exists()  # started removed it, and a failure doesn't write it
    ok = installer.Command(sys.executable, ["-c", "print('hi')"], dict(os.environ), tmp_path,
                           "working", done)  # fmt: skip
    assert installer.run(ok, lambda line: None) == 0
    assert done.read_text(encoding="ascii") == "ok\n"


class FakePopen:
    calls: list = []

    def __init__(self, argv, **kw):
        FakePopen.calls.append((argv, kw))
        self.stdout = iter(["Resolved 120 packages\n", "Installed torch\r\n"])

    def wait(self):
        return 3


def test_run_streams_output_and_returns_the_exit_code(monkeypatch):
    FakePopen.calls = []
    monkeypatch.setattr(installer.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(installer, "ProcessTree", lambda proc: types.SimpleNamespace(close=int))
    cmd = installer.engine_sync("qwen3tts")
    lines = []
    assert installer.run(cmd, lines.append) == 3
    assert lines == ["Resolved 120 packages", "Installed torch"]
    argv, kw = FakePopen.calls[0]
    assert argv == [str(installer.UV), *cmd.args]
    assert kw["env"] is cmd.env and kw["cwd"] == cmd.cwd
    assert kw["stderr"] == installer.subprocess.STDOUT


class FakeStream:
    def __init__(self, status=200, lines=(), text=""):
        self.status_code, self._lines, self.text = status, list(lines), text
        self.request = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.text.encode()

    def iter_lines(self):
        for line in self._lines:
            if isinstance(line, Exception):
                raise line
            yield line


def _serve(monkeypatch, stream=None, error=None):
    sent = []

    def fake(method, url, **kw):
        sent.append((method, url, kw))
        if error is not None:
            raise error
        return stream

    monkeypatch.setattr(httpx, "stream", fake)
    return sent


def test_pull_model_reports_progress(monkeypatch):
    lines = [json.dumps({"status": "pulling manifest"}), "",
             json.dumps({"status": "pulling abc", "total": 200, "completed": 50}),
             json.dumps({"status": "verifying", "completed": 0}),  # no total: no fraction
             json.dumps({"status": "success"})]  # fmt: skip
    sent = _serve(monkeypatch, FakeStream(lines=lines))
    seen = []
    installer.pull_model("gemma4:26b", lambda s, f: seen.append((s, f)), host="http://h:1/")
    assert seen == [("pulling manifest", None), ("pulling abc", 0.25), ("verifying", None),
                    ("success", None)]  # fmt: skip
    method, url, kw = sent[0]
    assert (method, url) == ("POST", "http://h:1/api/pull")
    assert kw["json"] == {"model": "gemma4:26b", "stream": True}


def test_pull_model_stops_when_cancelled(monkeypatch):
    lines = [json.dumps({"status": f"step {i}"}) for i in range(5)]
    _serve(monkeypatch, FakeStream(lines=lines))
    seen = []
    installer.pull_model("gemma4:26b", lambda s, f: seen.append(s), host="http://h:1",
                         cancelled=lambda: len(seen) >= 2)  # fmt: skip
    assert seen == ["step 0", "step 1"]


def test_an_error_ollama_reports_mid_pull_is_a_plain_message(monkeypatch):
    _serve(monkeypatch, FakeStream(lines=[json.dumps({"error": "pull model manifest: file does "
                                                               "not exist"})]))  # fmt: skip
    with pytest.raises(LLMError, match="Ollama couldn't download gemma4:9z: pull model manifest"):
        installer.pull_model("gemma4:9z", lambda s, f: None, host="http://h:1")


@pytest.mark.parametrize("status, text", [(500, "out of disk space"), (400, "invalid model name")])
def test_a_refused_pull_says_what_ollama_said(monkeypatch, status, text):
    _serve(monkeypatch, FakeStream(status=status, text=text))
    with pytest.raises(LLMError, match=f"Ollama couldn't download gemma4:26b: {text}"):
        installer.pull_model("gemma4:26b", lambda s, f: None, host="http://h:1")


def test_a_pull_without_ollama_says_it_isnt_running(monkeypatch):
    sent = _serve(monkeypatch, error=httpx.ConnectError("refused"))
    with pytest.raises(LLMUnavailable, match="isn't running"):
        installer.pull_model("gemma4:26b", lambda s, f: None, host="http://h:1")
    assert len(sent) == 1  # not a dropped download: no point asking again


def test_a_pull_that_keeps_dropping_gives_up_with_advice(monkeypatch):
    sent = _serve(monkeypatch, FakeStream(lines=[httpx.ReadTimeout("slow")]))
    monkeypatch.setattr(installer, "_pull_pause_s", 0.0)
    said = []
    with pytest.raises(LLMError, match="kept stopping. Check the internet connection"):
        installer.pull_model("gemma4:26b", lambda s, f: said.append(s), host="http://h:1")
    assert len(sent) == installer.DOWNLOAD_TRIES
    assert len(said) == installer.DOWNLOAD_TRIES - 1 and "continuing" in said[0]  # tried again


def test_the_pause_before_each_new_try_grows(monkeypatch):
    streams = [FakeStream(lines=[httpx.ReadError("reset")]),
               FakeStream(lines=[httpx.ReadError("reset")]),
               FakeStream(lines=[json.dumps({"status": "success"})])]  # fmt: skip
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: streams.pop(0))
    monkeypatch.setattr(installer, "_pull_pause_s", 0.2)
    slept = []
    monkeypatch.setattr(installer, "time", SimpleNamespace(sleep=slept.append))
    installer.pull_model("gemma4:26b", lambda s, f: None, host="http://h:1")
    assert slept == [0.1] * 2 + [0.1] * 4 and not streams  # 0.2 s, then 0.4 s, in steps


def test_a_pull_that_drops_once_continues_by_itself(monkeypatch):
    """A dropped connection isn't the end of an 18 GB download: Ollama resumes, so ask again."""
    streams = [FakeStream(lines=[json.dumps({"status": "pulling", "total": 10, "completed": 4}),
                                 httpx.ReadError("connection reset")]),
               FakeStream(lines=[json.dumps({"status": "success"})])]  # fmt: skip
    monkeypatch.setattr(installer, "_pull_pause_s", 0.0)
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: streams.pop(0))
    seen = []
    installer.pull_model("gemma4:26b", lambda s, f: seen.append(s), host="http://h:1")
    assert seen[0] == "pulling" and seen[-1] == "success" and not streams


def test_cancel_is_honoured_while_a_pull_waits_to_try_again(monkeypatch):
    calls = []

    def stream(*a, **k):
        calls.append(1)
        return FakeStream(lines=[httpx.ReadError("connection reset")])

    monkeypatch.setattr(httpx, "stream", stream)
    stop = []
    installer.pull_model("gemma4:26b", lambda s, f: stop.append(s), host="http://h:1",
                         cancelled=lambda: bool(stop))  # fmt: skip
    assert len(calls) == 1  # cancelled during the pause: no second request


def test_a_model_download_tries_again_by_itself():
    code = installer.model_download("qwen3tts").args[1]
    compile(code, "download", "exec")  # it is a program
    assert f"tries, pause = {installer.DOWNLOAD_TRIES}," in code and "continuing in" in code
    assert installer.engine_sync("qwen3tts").env["UV_HTTP_TIMEOUT"] == "120"


def test_recommended_writer_fits_the_graphics_card():
    from steno_dictation.service.recommend import GEMMA_TIERS

    assert installer.recommended_writer(32) == GEMMA_TIERS[0][:2]
    assert installer.recommended_writer(15.99)[0] == "gemma4:26b-a4b-it-qat"  # a 16 GB card
    assert installer.recommended_writer(12)[0] == "gemma4:e4b-it-qat"
    assert installer.recommended_writer(0) == GEMMA_TIERS[-1][:2]  # CPU only: the smallest


@pytest.mark.parametrize("installed", [True, False])
def test_set_up_asks_whether_this_is_an_installed_copy(monkeypatch, installed):
    monkeypatch.setattr(installer, "INSTALLED", installed)
    assert installer.installed_mode() is installed


def test_uv_is_looked_for_where_the_app_keeps_it(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "UV", tmp_path / "uv.exe")
    assert not installer.uv_available()
    (tmp_path / "uv.exe").write_bytes(b"")
    assert installer.uv_available()
