"""Image generation for video illustrations: Z-Image-Turbo (Tongyi-MAI, Apache 2.0, 6B) in its
own environment (``engines/imagegen``), run as a worker like the TTS engines, so it is stopped
with the run and never shares memory with the main app."""

import os
from pathlib import Path

from steno_dictation.tts.base import LicenseClass
from steno_dictation.tts.worker import ENGINE_RESTARTS, EngineWorker, call_retrying

REPO = "Tongyi-MAI/Z-Image-Turbo"
DOWNLOAD_GB = 33
MIN_FREE_GB = 3.5  # measured peak 3.1 GB (docs/findings/2026-11-03-gpu-compatibility.md)


def model_dir() -> Path:
    hub = Path(os.environ.get("HF_HOME", "")) / "hub"
    return hub / ("models--" + REPO.replace("/", "--"))


def availability() -> tuple[bool, str]:
    """(ready, why not): the engine env and the downloaded model must both be there, and their
    installs finished (a cancelled one doesn't count)."""
    from steno_dictation.service.installer import engine_ready, model_downloaded

    if not engine_ready("imagegen"):
        return False, "the picture engine isn't installed (open Set up to install it)"
    snaps = list((model_dir() / "snapshots").glob("*/transformer/*.safetensors"))
    if len(snaps) < 3 or not model_downloaded("imagegen"):
        return False, (f"the picture engine's model isn't downloaded yet (about {DOWNLOAD_GB} "
                       "GB; open Set up to download it)")  # fmt: skip
    return True, ""


def memory_problem() -> str | None:
    """Why this graphics card can't draw pictures right now, or None. If the card can't be read,
    it's worth trying: a failed picture only costs a title card."""
    from steno_dictation.service.system import _nvml, free_vram_gb

    if _nvml() is None:
        return "no NVIDIA graphics card was found"
    free = free_vram_gb()
    if free is not None and free < MIN_FREE_GB:
        return (f"the graphics card has {free:.1f} GB of memory free, and pictures need about "
                f"{MIN_FREE_GB:g} GB")  # fmt: skip
    return None


class ImageGenerator:
    name = "z-image-turbo"
    license_class = LicenseClass.COMMERCIAL  # Apache 2.0

    def __init__(self):
        self.restarts = ENGINE_RESTARTS  # 0: a failing engine isn't started again
        self._worker = EngineWorker("imagegen")
        self._prompts: list[str] = []  # still to draw

    def prepare(self, prompts: list[str]) -> dict:
        """Encode every prompt ahead of drawing, so the text encoder can leave memory first."""
        self._prompts = list(prompts)
        return call_retrying(self._worker, "prepare", self.restarts, prompts=prompts)

    def generate(self, items: list[dict], steps: int = 9) -> dict:
        """items: {prompt, out, width, height, seed}; writes PNGs. An engine that had to be started
        again has lost its encoded prompts, so it's told all that are left, not one at a time."""
        done = call_retrying(self._worker, "generate", self.restarts, items=items, steps=steps,
                             prompts=self._prompts)  # fmt: skip
        drawn = {it["prompt"] for it in items}
        self._prompts = [p for p in self._prompts if p not in drawn]
        return done

    def unload(self) -> None:
        self._worker.close()
