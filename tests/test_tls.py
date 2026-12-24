"""Certificates (_tls.py): a new Windows has few root certificates, and only Windows' own check
fetches the rest (2026-12-24: on a clean PC every RunPod call failed)."""

import ssl
import subprocess
import sys

import pytest

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows' certificate check")


def run(code: str) -> str:
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@windows
def test_every_process_lets_windows_check_certificates():
    """Importing the package is enough: the app, a run's process, and ``steno`` all do."""
    code = "import steno_dictation, ssl, truststore; print(ssl.SSLContext is truststore.SSLContext)"
    assert run(code) == "True"


@windows
def test_runpod_calls_are_checked_by_windows_then_certifi():
    code = (
        "import truststore, urllib.request as r\n"
        "from steno_dictation.service import runpod\n"
        "opener = runpod._urlopen.__self__\n"
        "context = next(h for h in opener.handlers if isinstance(h, r.HTTPSHandler))._context\n"
        "print(isinstance(context, truststore.SSLContext), len(context._ctx.get_ca_certs()) > 50)\n"
    )
    assert run(code) == "True True"


def test_without_truststore_the_app_still_starts(monkeypatch):
    from steno_dictation import _tls

    monkeypatch.setitem(sys.modules, "truststore", None)  # as in an engine's environment
    assert _tls.use_windows_certificates() is False
    assert isinstance(_tls.client_context(), ssl.SSLContext)


@pytest.mark.parametrize(
    "installed, marked, missing, offline",
    [(True, True, "", True), (True, False, "", False), (False, True, "", False),
     (True, True, "speech_tokenizer/model.safetensors", False)],
)  # fmt: skip
def test_a_downloaded_model_loads_without_asking_hugging_face(
    monkeypatch, tmp_path, installed, marked, missing, offline
):
    """...if every file is still there: otherwise the engine stays online and gets it again."""
    from steno_dictation.service import installer
    from steno_dictation.tts import worker

    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setattr(installer, "INSTALLED", installed)
    monkeypatch.setattr(installer, "model_downloaded", lambda engine: marked)
    copy = installer.model_snapshots("Qwen/Qwen3-TTS-12Hz-1.7B-Base") / "abc"
    for name in set(worker.OFFLINE_FILES["qwen3tts"]) - {missing}:
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        (copy / name).touch()
    assert (worker._offline("qwen3tts") == {"HF_HUB_OFFLINE": "1"}) is offline
    assert worker._offline("chatterbox") == {}  # it fetches more than Set up's download
