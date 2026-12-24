"""Setup's optional downloads (2026-11-21, docs/installer-plan.md): after the app's own
libraries are in, Setup runs this to fetch the parts the person ticked on its checklist page:

  python -m steno_dictation.service.firstrun --progress <file> --done <file>
      [--writer <ollama model>] [--voices] [--pictures]

Each part is skipped if it's already there (an engine that's ready, a model already
downloaded, a writer Ollama already has), so running Setup again never downloads twice.
Nothing here is required: a part that fails is reported and left for the app's Set up page
("Missing", with a Download button), and the rest still run.

Setup reads ``--progress`` about once a second: one line, ``<part> <of> <per mille|-1> <text>``
(part counts from 1; -1 = no percentage, the bar animates). When everything has ended it
writes ``--done``: one line per part, ``ok|skipped|failed <name>``. Setup only shows these;
the real work and its retries are the same code Set up uses (``service/installer.py``).
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from steno_dictation import fileio
from steno_dictation.awake import awake
from steno_dictation.service import installer

log = logging.getLogger(__name__)

OLLAMA_START_S = 60  # how long to wait for Ollama after starting it (a fresh install is slow)


def ollama_app() -> Path | None:
    """Ollama's tray program, where its installer puts it (per user), if it's there."""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    exe = Path(local) / "Programs" / "Ollama" / "ollama app.exe"
    return exe if exe.is_file() else None


def ensure_ollama(wait_s: float = OLLAMA_START_S) -> bool:
    """True once Ollama answers; starts its tray program first if it isn't running."""
    from steno_dictation.service.recommend import ollama_status

    if ollama_status().running:
        return True
    exe = ollama_app()
    if exe is None:
        return False
    detached = getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen([str(exe)], close_fds=True, creationflags=detached)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        time.sleep(2)
        if ollama_status().running:
            return True
    return False


class Progress:
    """Writes Setup's one-line progress file (atomically: Setup may be reading it)."""

    def __init__(self, path: Path, parts: int):
        self.path, self.parts, self.part = path, parts, 0

    def next(self, text: str) -> None:
        self.part += 1
        self.show(-1, text)

    def show(self, per_mille: int, text: str) -> None:
        line = f"{self.part} {self.parts} {per_mille} {' '.join(text.split())}\n"
        try:
            fileio.atomic_write_text(self.path, line)
        except OSError:  # Setup is reading it right now: the next reading replaces it
            pass


def get_writer(name: str, progress: Progress) -> str:
    from steno_dictation.service.recommend import ollama_status

    progress.next(f"Script writer: {name}. Starting Ollama")
    if not ensure_ollama():
        log.warning("Ollama isn't running, so %s wasn't downloaded", name)
        return "failed"
    if any(m.name == name for m in ollama_status().models):
        return "skipped"
    text = f"Script writer: downloading {name}"

    def on_progress(status: str, frac: float | None) -> None:
        progress.show(-1 if frac is None else int(frac * 1000), text)

    installer.pull_model(name, on_progress)
    return "ok"


def get_engine(engine: str, what: str, progress: Progress) -> str:
    """The engine's environment, then its model (each only if missing)."""
    did = False
    if installer.engine_state(engine) != "ready":
        size = installer.ENGINE_SIZES_GB[engine]
        progress.next(f"{what}: installing its program (about {size:g} GB)")
        if installer.run(installer.engine_sync(engine), log.info) != 0:
            return "failed"
        did = True
    else:
        progress.next(f"{what}: already installed")
    if not installer.model_downloaded(engine):
        size = installer.MODEL_SIZES_GB[engine]
        progress.show(-1, f"{what}: downloading its model (about {size:g} GB)")
        if installer.run(installer.model_download(engine), log.info) != 0:
            return "failed"
        did = True
    return "ok" if did else "skipped"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="firstrun")
    p.add_argument("--progress", type=Path, required=True)
    p.add_argument("--done", type=Path, required=True)
    p.add_argument("--writer", default="")
    p.add_argument("--voices", action="store_true")
    p.add_argument("--pictures", action="store_true")
    a = p.parse_args(argv)
    parts: list[tuple[str, object]] = []
    if a.writer:
        parts.append((f"writer {a.writer}", lambda pr: get_writer(a.writer, pr)))
    if a.voices:
        parts.append(("voices", lambda pr: get_engine("qwen3tts", "Voices", pr)))
    if a.pictures:
        parts.append(("pictures", lambda pr: get_engine("imagegen", "Pictures", pr)))
    progress = Progress(a.progress, len(parts))
    results = []
    for name, step in parts:
        try:
            with awake():  # many GB: the computer mustn't go to sleep meanwhile
                result = step(progress)
        except Exception:  # one part failing never stops the others; Set up offers it again
            log.exception("Setup couldn't get %s", name)
            result = "failed"
        log.info("Setup's download of %s: %s", name, result)
        results.append(f"{result} {name}")
    fileio.atomic_write_text(a.done, "\n".join(results) + "\n")
    return 0 if all(not r.startswith("failed") for r in results) else 1


if __name__ == "__main__":
    from steno_dictation._paths import LOG_DIR

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_DIR / "setup-downloads.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )
    sys.exit(main())
