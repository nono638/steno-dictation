import os
import sys
from pathlib import Path

import steno_dictation
from steno_dictation._paths import CACHE_DIR, PROJECT_ROOT
from steno_dictation.tts.base import LicenseClass, TTSProvider


def test_running_in_project_venv():
    assert sys.version_info[:2] == (3, 12)
    assert Path(sys.prefix).resolve() == (PROJECT_ROOT / ".venv").resolve()


def _project_caches() -> list[Path]:
    """This checkout's cache and, in a git worktree, the main checkout's too: they share the
    downloaded models (.claude/settings.local.json points HF_HOME and TORCH_HOME there)."""
    caches = [CACHE_DIR.resolve()]
    git = PROJECT_ROOT / ".git"
    if git.is_file():  # "gitdir: <main checkout>/.git/worktrees/<name>"
        gitdir = Path(git.read_text(encoding="utf-8").removeprefix("gitdir:").strip())
        if gitdir.parent.name == "worktrees" and gitdir.parents[1].name == ".git":
            caches.append((gitdir.parents[2] / ".cache").resolve())
    return caches


def test_caches_are_project_local():
    assert steno_dictation.__version__
    for var in ("HF_HOME", "TORCH_HOME"):
        path = Path(os.environ[var]).resolve()
        assert any(path.is_relative_to(cache) for cache in _project_caches()), f"{var}={path}"


def test_license_classes():
    assert {c.value for c in LicenseClass} == {"personal", "free-distribution", "commercial"}


def test_provider_protocol_is_structural():
    class Dummy:
        name = "dummy"
        license_class = LicenseClass.COMMERCIAL

        def voices(self):
            return []

        def synthesize(self, text, voice, speed=1.0):
            raise NotImplementedError

    assert isinstance(Dummy(), TTSProvider)
