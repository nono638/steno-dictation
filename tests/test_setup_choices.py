"""Setup's choices (2026-11-21): where the work runs (service.compute), the optional downloads
Setup runs after the libraries (service.firstrun), and the "Missing" notices
(service.missing)."""

from types import SimpleNamespace

import pytest

from steno_dictation.service import compute, firstrun, installer, missing, runpod


@pytest.fixture
def choices(tmp_path, monkeypatch):
    path = tmp_path / "setup-choices.txt"
    monkeypatch.setattr(compute, "choices_path", lambda: path)
    return path


def test_setup_choices_are_read_and_saved(choices):
    assert compute.setup_choices() == {}
    choices.write_text("﻿compute=both\r\nwriter=gemma4:e4b-it-qat\r\n", encoding="utf-8")
    assert compute.setup_choices() == {"compute": "both", "writer": "gemma4:e4b-it-qat"}
    compute.save_compute("runpod")
    assert compute.setup_choices() == {"compute": "runpod", "writer": "gemma4:e4b-it-qat"}
    with pytest.raises(ValueError):
        compute.save_compute("cloud")


def test_without_the_graphics_card_libraries_it_is_runpod_whatever_the_file_says(
    choices, monkeypatch
):
    choices.write_text("compute=cloud\n", encoding="utf-8")  # not a choice: the usual one
    assert compute.compute() == "local"
    choices.write_text("compute=both\n", encoding="utf-8")
    assert compute.compute() == "both"  # this checkout has them
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    assert compute.compute() == "runpod"
    monkeypatch.setattr(compute._paths, "INSTALLED", True)
    assert compute.runpod_only()


def test_a_checkout_is_never_runpod_only():
    assert compute.local_gpu_installed() and not compute.runpod_only()


def test_adding_graphics_card_support_never_runs_in_a_checkout(monkeypatch):
    monkeypatch.setattr(installer, "INSTALLED", False)
    with pytest.raises(RuntimeError):
        installer.local_gpu_sync()  # its --no-default-groups would drop dev and kokoro
    monkeypatch.setattr(installer, "INSTALLED", True)
    cmd = installer.local_gpu_sync()
    assert cmd.args[:1] == ["sync"] and "--group" in cmd.args and "local-gpu" in cmd.args


# --- firstrun: Setup's optional downloads ------------------------------------------------------
def _run(tmp_path, *args):
    progress, done = tmp_path / "progress.txt", tmp_path / "done.txt"
    code = firstrun.main(["--progress", str(progress), "--done", str(done), *args])
    return code, done.read_text(encoding="utf-8").split("\n")[:-1], progress


def test_parts_already_there_are_skipped(tmp_path, monkeypatch):
    status = SimpleNamespace(running=True, models=[SimpleNamespace(name="gemma4:e4b-it-qat")])
    monkeypatch.setattr("steno_dictation.service.recommend.ollama_status", lambda: status)
    monkeypatch.setattr(installer, "engine_state", lambda e: "ready")
    monkeypatch.setattr(installer, "model_downloaded", lambda e: True)
    monkeypatch.setattr(installer, "pull_model", lambda *a, **k: pytest.fail("pulled again"))
    monkeypatch.setattr(installer, "run", lambda *a, **k: pytest.fail("installed again"))
    code, lines, _ = _run(tmp_path, "--writer", "gemma4:e4b-it-qat", "--voices")
    assert code == 0 and lines == ["skipped writer gemma4:e4b-it-qat", "skipped voices"]


def test_a_failed_part_does_not_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(firstrun, "ensure_ollama", lambda: False)  # no Ollama
    ran = []
    monkeypatch.setattr(installer, "engine_state", lambda e: "missing")
    monkeypatch.setattr(installer, "engine_sync", lambda e: f"sync {e}")
    monkeypatch.setattr(installer, "model_download", lambda e: f"model {e}")
    monkeypatch.setattr(installer, "model_downloaded", lambda e: False)
    monkeypatch.setattr(installer, "run", lambda cmd, on_line: ran.append(cmd) or 0)
    code, lines, progress = _run(tmp_path, "--writer", "gemma4:26b", "--voices")
    assert code == 1
    assert lines == ["failed writer gemma4:26b", "ok voices"]
    assert ran == ["sync qwen3tts", "model qwen3tts"]
    part, of, per_mille, text = progress.read_text(encoding="utf-8").split(" ", 3)
    assert (part, of, per_mille) == ("2", "2", "-1") and "Voices" in text


def test_the_writer_download_reports_its_percentage(tmp_path, monkeypatch):
    status = SimpleNamespace(running=True, models=[])
    monkeypatch.setattr("steno_dictation.service.recommend.ollama_status", lambda: status)
    seen = []

    def pull(name, on_progress, **_):
        on_progress("pulling", 0.25)
        seen.append(tmp_path.joinpath("progress.txt").read_text(encoding="utf-8"))

    monkeypatch.setattr(installer, "pull_model", pull)
    code, lines, _ = _run(tmp_path, "--writer", "gemma4:e2b-it-qat")
    assert code == 0 and lines == ["ok writer gemma4:e2b-it-qat"]
    assert seen == ["1 1 250 Script writer: downloading gemma4:e2b-it-qat\n"]


# --- "Missing" notices -------------------------------------------------------------------------
def _ollama(running=True, *names, cloud=False):
    models = [SimpleNamespace(name=n, cloud=cloud) for n in names]
    return SimpleNamespace(running=running, models=models)


def test_the_writer_notice_says_what_to_do():
    assert missing.writer(_ollama(True, "gemma4:26b"), {}, False) is None
    assert missing.writer(None, {"anthropic": True}, True) is None  # a key is enough
    assert missing.writer(None, {}, False) is None  # still checking
    need = missing.writer(_ollama(False), {}, False)
    assert need.where == "setup" and "Ollama" in need.text
    need = missing.writer(_ollama(True, "gpt-oss:120b-cloud", cloud=True), {}, False)
    assert need.where == "setup" and "Gemma 4" in need.text
    need = missing.writer(_ollama(True), {"anthropic": False}, True)
    assert need.where == "settings" and "RunPod only" in need.text


def test_the_voices_notice_follows_the_install(monkeypatch):
    monkeypatch.setattr(runpod, "IMAGE", "")  # renting not in this version yet
    need = missing.voices(runpod_only=True)
    assert "RunPod only" in need.text and "Graphics card support" in need.text
    assert need.where == "runpod"  # the Rent a GPU page
    monkeypatch.setattr("steno_dictation.service.recommend.engine_installed", lambda spec: False)
    assert "voice engine isn't installed" in missing.voices(False).text
    monkeypatch.setattr("steno_dictation.service.recommend.engine_installed", lambda spec: True)
    monkeypatch.setattr(installer, "model_downloaded", lambda e: False)
    assert "voice data isn't downloaded" in missing.voices(False).text
    monkeypatch.setattr(installer, "model_downloaded", lambda e: True)
    assert missing.voices(False) is None
