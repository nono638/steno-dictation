"""What's missing before a step can work, in plain words (2026-11-21, docs/installer-plan.md).

Setup's checklist lets people skip parts; the pages that need a part say so where it's needed
(``widgets.Missing``: the text, a button that goes where it's fixed, and Learn more). The
wording follows Setup's first question (``service.compute``): a RunPod-only install is never
told a voice engine is "missing".

Each function returns None (nothing missing) or ``Need(text, where)``; ``where`` is the page
that fixes it: "setup" (downloads), "settings" (cloud keys), or "runpod" (Rent a GPU).
"""

from __future__ import annotations

from dataclasses import dataclass

from steno_dictation.credentials import WRITER_PROVIDERS
from steno_dictation.service import installer, runpod


@dataclass(frozen=True)
class Need:
    text: str
    where: str  # a page id: "setup", "settings", or "runpod"
    button: str


def writer(ollama, keys: dict[str, bool], runpod_only: bool) -> Need | None:
    """No way to write scripts: no cloud key, and no Ollama model (``ollama``: an
    ``OllamaStatus`` or None while it's being checked)."""
    if any(keys.get(p) for p in WRITER_PROVIDERS):  # a RunPod key writes nothing
        return None
    if runpod_only:
        return Need(
            "No script writer yet. This copy is set up for RunPod only, so scripts are written "
            "by Claude or ChatGPT: add your API key in Settings → Cloud script writers.",
            "settings",
            "Open Settings",
        )
    if ollama is None:
        return None  # still checking
    if not ollama.running:
        return Need(
            "No script writer yet. Ollama, the free program that runs it on this computer, "
            "isn't running or isn't installed. Set up gets it; or add a Claude or ChatGPT key "
            "in Settings.",
            "setup",
            "Get it in Set up",
        )
    if not any(not m.cloud for m in ollama.models):
        return Need(
            "No script writer downloaded yet. Set up downloads Gemma 4 (the size that suits "
            "this computer is marked); or add a Claude or ChatGPT key in Settings.",
            "setup",
            "Download in Set up",
        )
    return None


def voices(runpod_only: bool, rented: bool = False, connected: bool = False) -> Need | None:
    """Recordings can't be made: the voice engine or its data isn't there; or they're made on a
    rented GPU (``rented``, or the only way on a RunPod-only install) and no RunPod account is
    ``connected``."""
    if (rented or runpod_only) and runpod.available():
        if connected:
            return None
        return Need(
            "Recordings are made on a rented GPU, and no RunPod account is connected yet. Rent a "
            "GPU shows how, in five steps.",
            "runpod",
            "Open Rent a GPU",
        )
    if runpod_only:
        return Need(
            "Recordings can't be made yet. This copy is set up for RunPod only, and making "
            "recordings on a rented GPU comes in a later version; Rent a GPU connects your "
            "RunPod account now. To make them on this computer instead, add Graphics card "
            "support in Set up.",
            "runpod",
            "Open Rent a GPU",
        )
    from steno_dictation.service.recommend import ENGINE_SPECS, engine_installed

    spec = next(s for s in ENGINE_SPECS if s.id == "qwen3tts")
    if not engine_installed(spec):
        gb = installer.ENGINE_SIZES_GB["qwen3tts"] + installer.MODEL_SIZES_GB["qwen3tts"]
        return Need(
            f"The voice engine isn't installed yet (Qwen3-TTS and its voice data, about "
            f"{gb:.0f} GB, once). It's needed to make recordings.",
            "setup",
            "Download in Set up",
        )
    if not installer.model_downloaded("qwen3tts"):
        return Need(
            f"The voice data isn't downloaded yet (about "
            f"{installer.MODEL_SIZES_GB['qwen3tts']:g} GB, once). It's needed to make "
            "recordings.",
            "setup",
            "Download in Set up",
        )
    return None
