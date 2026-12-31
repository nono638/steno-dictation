"""Ordinary tests never reach a real model. The GPU is shared with other work, and a test that
forgets a fake (``video: true`` without ``illustrate: false``, say) would otherwise load the
writer, an engine, or Whisper for minutes. Tests marked ``gpu`` are exempt."""

import pytest

import steno_dictation.asr.whisper as whisper
import steno_dictation.generate.sources as sources
import steno_dictation.service.installer as installer
import steno_dictation.tts.kokoro as kokoro
import steno_dictation.tts.worker as worker

REAL_ENGINES = worker.ENGINES_DIR.resolve()
_real_start = worker.EngineWorker.start
_real_unfinished_file = installer._unfinished_file


def _refuse(what: str):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test tried to use the real {what}; fake it or mark it gpu")

    return refuse


def _guarded_start(self):
    real = (worker.ENGINES_DIR / self.engine).resolve() == REAL_ENGINES / self.engine
    if real and worker.engine_python(self.engine).exists():  # would really launch it
        _refuse(f"{self.engine} engine")()
    return _real_start(self)


def _markers_in(folder):
    """A pretend install's "unfinished" marker never lands beside a real engine, which would
    then count as not installed; nor does a real one there change what a test sees."""

    def unfinished_file(engine, what):
        path = _real_unfinished_file(engine, what)
        if path is None or path.parent.resolve() != REAL_ENGINES / engine:
            return path
        folder.mkdir(exist_ok=True)
        return folder / f"{engine}{path.name}"

    return unfinished_file


@pytest.fixture(autouse=True)
def _no_real_models(request, monkeypatch, tmp_path):
    if request.node.get_closest_marker("gpu"):
        return
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")  # nothing listens: refused at once
    monkeypatch.setattr(worker.EngineWorker, "start", _guarded_start)
    monkeypatch.setattr(installer, "_unfinished_file", _markers_in(tmp_path / "engine-markers"))
    monkeypatch.setattr(whisper, "import_whisper_model", _refuse("Whisper model"))
    # tests' fake writers name their own people (test_names.py has the ones picked at random)
    monkeypatch.setattr("steno_dictation.generate.names.pick", lambda *a, **k: None)
    monkeypatch.setattr(sources, "_sleep", lambda s: None)  # no pauses between fetch retries
    monkeypatch.setattr(worker, "RESTART_PAUSE_S", 0.0)  # nor before an engine starts again
    monkeypatch.setattr("steno_dictation.jobs.CHECK_RETRY_PAUSE_S", 0.0)  # ...a speech check
    monkeypatch.setattr("steno_dictation.pipeline.export.FFMPEG_RETRY_PAUSE_S", 0.0)  # ...ffmpeg
    monkeypatch.setattr(kokoro.KokoroProvider, "_pipeline", _refuse("Kokoro model"))
    monkeypatch.setattr("steno_dictation.service.runpod._urlopen", _refuse("RunPod's API"))
    monkeypatch.setattr("steno_dictation.service.runpod._sleep", lambda s: None)
    # never the real record of what was spent, or the real list of open jobs to cancel
    monkeypatch.setattr("steno_dictation.service.spend.folder", lambda: tmp_path / "runpod")
    # never the real Windows Credential Manager (tests that need a store pass a fake one)
    monkeypatch.setattr("steno_dictation.credentials._vault", lambda: None)
