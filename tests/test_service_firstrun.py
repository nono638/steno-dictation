"""Setup's optional downloads (``service.firstrun``): starting Ollama, the progress file, and
what happens when a part fails. The everyday cases are in test_setup_choices.py."""

import types

import pytest

from steno_dictation.service import firstrun, installer


def _run(tmp_path, *args):
    progress, done = tmp_path / "progress.txt", tmp_path / "done.txt"
    code = firstrun.main(["--progress", str(progress), "--done", str(done), *args])
    return code, done.read_text(encoding="utf-8").splitlines()


# --- Ollama's tray program -----------------------------------------------------------------------
def test_ollama_is_found_where_its_installer_puts_it(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    exe = tmp_path / "Programs" / "Ollama" / "ollama app.exe"
    assert firstrun.ollama_app() is None  # not installed
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert firstrun.ollama_app() == exe


def test_without_localappdata_there_is_no_ollama_to_start(monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert firstrun.ollama_app() is None


@pytest.fixture
def ollama(monkeypatch):
    """Ollama's answers in turn (True = running), a clock that moves only when slept, and the
    programs started."""
    state = types.SimpleNamespace(answers=[], started=[], now=0.0)

    def status():
        running = state.answers.pop(0) if state.answers else False
        return types.SimpleNamespace(running=running, models=[])

    def sleep(s):
        state.now += s

    monkeypatch.setattr("steno_dictation.service.recommend.ollama_status", status)
    monkeypatch.setattr(firstrun.subprocess, "Popen", lambda cmd, **k: state.started.append(cmd))
    monkeypatch.setattr(
        firstrun, "time", types.SimpleNamespace(sleep=sleep, monotonic=lambda: state.now)
    )
    return state


def test_a_running_ollama_is_used_as_it_is(ollama, monkeypatch):
    ollama.answers = [True]
    monkeypatch.setattr(firstrun, "ollama_app", lambda: pytest.fail("nothing to start"))
    assert firstrun.ensure_ollama() is True and ollama.started == []


def test_ollama_that_isnt_installed_cant_be_started(ollama, monkeypatch):
    monkeypatch.setattr(firstrun, "ollama_app", lambda: None)
    assert firstrun.ensure_ollama() is False and ollama.started == []


def test_ollama_is_started_and_waited_for(ollama, monkeypatch, tmp_path):
    exe = tmp_path / "ollama app.exe"
    monkeypatch.setattr(firstrun, "ollama_app", lambda: exe)
    ollama.answers = [False, False, False, True]  # up on the third look after starting it
    assert firstrun.ensure_ollama(wait_s=60) is True
    assert ollama.started == [[str(exe)]] and ollama.now == 6


def test_an_ollama_that_never_answers_is_given_up_on(ollama, monkeypatch, tmp_path):
    monkeypatch.setattr(firstrun, "ollama_app", lambda: tmp_path / "ollama app.exe")
    assert firstrun.ensure_ollama(wait_s=10) is False
    assert len(ollama.started) == 1 and ollama.now == 10  # bounded by wait_s


# --- the progress file ---------------------------------------------------------------------------
def test_progress_is_one_line_with_its_text_on_one_line(tmp_path):
    progress = firstrun.Progress(tmp_path / "p.txt", parts=2)
    progress.next("Voices:\n installing   its program")
    text = (tmp_path / "p.txt").read_text(encoding="utf-8")
    assert text == "1 2 -1 Voices: installing its program\n"
    progress.show(500, "Voices: halfway")
    assert (tmp_path / "p.txt").read_text(encoding="utf-8") == "1 2 500 Voices: halfway\n"
    progress.next("Pictures")
    assert (tmp_path / "p.txt").read_text(encoding="utf-8") == "2 2 -1 Pictures\n"


def test_a_progress_file_setup_is_reading_is_skipped_not_fatal(tmp_path, monkeypatch):
    def busy(path, text):
        raise PermissionError(32, "being used by another process")

    monkeypatch.setattr(firstrun.fileio, "atomic_write_text", busy)
    firstrun.Progress(tmp_path / "p.txt", parts=1).next("Voices")  # no exception
    assert not (tmp_path / "p.txt").exists()


# --- engines and the parts ---------------------------------------------------------------------
@pytest.fixture
def engines(monkeypatch):
    """Engines and models missing; ``fail`` names the commands that go wrong."""
    state = types.SimpleNamespace(ran=[], fail=set())
    monkeypatch.setattr(installer, "engine_state", lambda e: "missing")
    monkeypatch.setattr(installer, "model_downloaded", lambda e: False)
    monkeypatch.setattr(installer, "engine_sync", lambda e: f"sync {e}")
    monkeypatch.setattr(installer, "model_download", lambda e: f"model {e}")

    def run(cmd, on_line):
        state.ran.append(cmd)
        return 1 if cmd in state.fail else 0

    monkeypatch.setattr(installer, "run", run)
    return state


def test_an_engine_that_wont_install_skips_its_model(engines, tmp_path):
    engines.fail = {"sync qwen3tts"}
    progress = firstrun.Progress(tmp_path / "p.txt", 1)
    assert firstrun.get_engine("qwen3tts", "Voices", progress) == "failed"
    assert engines.ran == ["sync qwen3tts"]


def test_a_model_that_wont_download_fails_the_part(engines, tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "engine_state", lambda e: "ready")
    engines.fail = {"model imagegen"}
    progress = firstrun.Progress(tmp_path / "p.txt", 1)
    assert firstrun.get_engine("imagegen", "Pictures", progress) == "failed"
    assert engines.ran == ["model imagegen"]
    assert "Pictures: downloading its model" in (tmp_path / "p.txt").read_text(encoding="utf-8")


def test_pictures_are_the_picture_engine(engines, tmp_path):
    code, lines = _run(tmp_path, "--pictures")
    assert code == 0 and lines == ["ok pictures"]
    assert engines.ran == ["sync imagegen", "model imagegen"]


def test_a_part_that_crashes_is_failed_and_the_rest_still_run(engines, tmp_path, monkeypatch):
    def broken(engine, what, progress):
        if engine == "qwen3tts":
            raise RuntimeError("installer bug")
        return "ok"

    monkeypatch.setattr(firstrun, "get_engine", broken)
    code, lines = _run(tmp_path, "--voices", "--pictures")
    assert code == 1 and lines == ["failed voices", "ok pictures"]


def test_nothing_ticked_downloads_nothing(engines, tmp_path):
    code, _ = _run(tmp_path)
    assert code == 0 and engines.ran == []
