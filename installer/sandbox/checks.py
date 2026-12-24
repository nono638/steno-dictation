"""What an installed copy needs on a clean PC (test.ps1). Run from its src folder:
checks.py [run] [web] [local]. Exit code 1 if something didn't work."""

import sys

sys.path.insert(0, ".")
import steno_dictation  # noqa: E402  (first, as in every process of the app)

bad = 0


def check(what: str, ok: bool, detail: str = "") -> None:
    global bad
    bad += not ok
    if detail or not ok:
        print("ok" if ok else "FAILED", what, detail, flush=True)


def run() -> None:
    """A run's own process never loads the window's libraries, which bring a C++ runtime."""
    import soundfile  # noqa: F401
    import soxr  # noqa: F401
    import spacy  # noqa: F401
    import python_stretch  # noqa: F401  # isort: skip

    from steno_dictation.wordcount import count_words  # noqa: F401

    check("the run's libraries", "PySide6" not in sys.modules, steno_dictation.__version__)
    import importlib
    import pkgutil

    for m in pkgutil.walk_packages(steno_dictation.__path__, "steno_dictation."):
        if not m.name.endswith("__main__"):
            try:
                importlib.import_module(m.name)
            except Exception as e:  # noqa: BLE001 - all of them, by name
                check(f"import {m.name}", False, repr(e)[:200])


def web() -> None:
    """Any answer will do: the question is whether the certificate is accepted."""
    import urllib.error
    import urllib.request

    import httpx

    for host in ("api.runpod.io", "api.runpod.ai", "api.github.com", "huggingface.co",
                 "api.anthropic.com", "api.openai.com", "en-word.net"):  # fmt: skip
        for how in ("urllib", "httpx"):
            try:
                if how == "httpx":
                    httpx.get(f"https://{host}/", timeout=30)
                else:
                    urllib.request.urlopen(f"https://{host}/", timeout=30).close()
            except urllib.error.HTTPError:
                pass
            except Exception as e:  # noqa: BLE001 - reported
                check(f"{how} {host}", False, repr(e)[:200])


def local() -> None:
    import ctranslate2  # noqa: F401
    import numpy as np
    import torch

    from steno_dictation.audio.vad import detect_speech

    detect_speech(np.zeros(24000, dtype="float32"), 24000)
    check("PyTorch and the speech detector", True, torch.__version__)


for part in sys.argv[1:]:
    {"run": run, "web": web, "local": local}[part]()
sys.exit(bool(bad))
