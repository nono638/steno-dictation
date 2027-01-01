"""Checks before a run (2026-11-01): find what would make it fail (or crawl) in the first
minute, instead of an hour in. Each problem says what to do about it.

``problems`` are blocking (the run would fail: Ollama not running, the writer or a voice engine
not installed, no disk space, model downloads needed but no internet); ``warnings`` aren't (no
graphics card, so it'll be slow; other programs using graphics memory; disk space tight).
Nothing here downloads, loads, or starts anything; it takes about a second (a few more when the
recordings are made on a rented GPU: it asks RunPod about the key and the credit).
"""

import os
import shutil
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

from steno_dictation import layout
from steno_dictation._paths import CACHE_DIR

MB_PER_MINUTE = 40  # a recording's files per minute of audio: WAV, MP3, video, pictures
HEADROOM_GB = 2.0  # never fill a disk to the last byte
WHISPER_GB = 0.2
# Less memory than a 16 GB computer: an estimate (2026-12-23), not measured. On the processor
# the voice model alone takes about 8 GB (full precision), beside Windows and everything open.
CPU_VOICES_RAM_GB = 15.0


@dataclass
class Preflight:
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _hf_cached(repo: str) -> bool:
    hub = Path(os.environ.get("HF_HOME", CACHE_DIR / "hf")) / "hub"
    snaps = hub / ("models--" + repo.replace("/", "--")) / "snapshots"
    return snaps.is_dir() and any(snaps.iterdir())


def online(host: str = "huggingface.co", timeout: float = 3.0) -> bool:
    """Can this computer reach ``host``? Behind a proxy (school and office networks) a direct
    connection fails although downloads work through the proxy: then assume online."""
    import urllib.request

    try:
        if urllib.request.getproxies().get("https"):
            return True
    except Exception:  # noqa: BLE001 - an unreadable proxy setting: check directly
        pass
    deadline = time.monotonic() + timeout  # for all of it: a firewall that drops connections
    try:  # would otherwise take that long for each of the host's addresses
        found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for n, (*_, address) in enumerate(found, 1):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        share = left / 2 if n < len(found) else left  # the last address gets all that's left
        try:
            with socket.create_connection(address[:2], timeout=share):
                return True
        except OSError:
            continue
    return False


def _free_gb(path: Path) -> float | None:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 1e9
    except OSError:
        return None


def check(job, out_dir: Path, scripts_only: bool = False, hardware=None, ollama=None,
          will_write: bool = False, rerecord: bool = False) -> Preflight:  # fmt: skip
    """``job``: a parsed ``jobs.Job``. ``hardware`` (``system.Hardware``) and ``ollama``
    (``recommend.OllamaStatus``) can be passed in when the caller has them already.
    ``will_write``: scripts get written even if they're there now (Rewrite, or earlier
    scripts moved away first), so the writer must be ready. ``rerecord``: recordings are made
    again even if they're there now."""
    from steno_dictation.credentials import WRITER_PROVIDERS, key_status
    from steno_dictation.jobs import (
        is_copy,
        recording_minutes,
        script_source,
        speed_mismatch,
        word_conflicts,
    )
    from steno_dictation.service import runpod
    from steno_dictation.service.recommend import (
        CLOUD_NAMES,
        ENGINE_SPECS,
        SETUP_ENGINES,
        engine_installed,
    )

    out = Preflight()
    out_dir = Path(out_dir)
    clash = word_conflicts(job)  # every script would be refused before recording
    if clash:
        out.problems.append(clash + " (Step 1, Pick a topic.)")

    # scripts to write: the writer must be there
    needs_writing = bool(job.draft_index()) and (will_write or any(
        not (out_dir / "scripts" / name / "script.txt").exists() for name in job.draft_index()
    ))  # fmt: skip
    # recordings that write their own script (a run that only writes scripts writes these too)
    needs_writing = needs_writing or any(
        not v.script
        and not v.draft
        and (
            will_write
            or not (own := script_source(job, v, out_dir)).exists()
            or is_copy(layout.Take(own.parent))
        )
        for v in job.variants
    )
    if needs_writing and job.llm.provider == "ollama":
        from steno_dictation.service.recommend import ollama_status

        st = ollama if ollama is not None else ollama_status(job.llm.base_url or None)
        if not st.running:
            out.problems.append(
                "Ollama, the program that writes the scripts, isn't running. Start Ollama from "
                "the Start menu (or install it from https://ollama.com), then try again."
            )
        else:
            names = {m.name for m in st.models}
            want = job.llm.model
            if want and want not in names and f"{want}:latest" not in names:
                out.problems.append(
                    f"The writer {want} isn't downloaded yet. Download it in Set "
                    "up, or pick another writer in step 2, Write script."
                )
            elif not want and not any(n.startswith("gemma4") for n in names):
                out.problems.append(
                    "No script writer is downloaded yet. Download one in Set up "
                    "(Gemma 4 is the default)."
                )

    who = job.llm.provider
    if needs_writing and who in WRITER_PROVIDERS and not job.llm.base_url:
        if key_status(who).secret is None:
            out.problems.append(
                f"There's no key for {CLOUD_NAMES[who]}, which is to write the scripts. Add one in "
                "Settings → Cloud script writers, or pick another writer in step 2, Write script."
            )

    downloads_gb = 0.0
    rented = job.compute == "runpod"  # nothing below needs this computer's graphics card
    if rented and not scripts_only and job.variants:
        from steno_dictation.service import rental

        # scripts still to write: their recordings are made again too
        stops, notes = rental.check(job, out_dir, remake=rerecord or needs_writing)
        out.problems += stops
        out.warnings += notes
    if not scripts_only and job.variants:
        engines = {v.engine or job.engine for v in job.variants}
        specs = {s.id: s for s in ENGINE_SPECS}
        for e in sorted(engines) if not rented else ():
            spec = specs.get(e)
            if spec and not engine_installed(spec):
                out.problems.append(
                    f"The {spec.label} voice engine isn't installed. Install it in "
                    "Set up, or pick another engine in step 4, Pick voices & speed."
                    if spec.id in SETUP_ENGINES else
                    f"The {spec.label} voice engine isn't part of this version of the app. "
                    "Pick another engine in step 4, Pick voices & speed."
                )  # fmt: skip
        # a recording unlocked from its script's speed, far enough off to change its length
        index = job.draft_index()
        for v in job.variants:
            spec = index.get(v.draft, (None,))[0] if v.draft and not v.wpm_locked else None
            off = spec and speed_mismatch(spec.minutes, spec.wpm, v.wpm, v.minutes)
            if off:
                out.warnings.append(
                    f"‘{v.label()}’ isn't read at its script's speed. {off} To read it at "
                    "the script's speed, lock it in step 4, Pick voices & speed."
                )
        from steno_dictation.service.installer import MODEL_SIZES_GB, model_finished

        if (
            "qwen3tts" in engines
            and not rented
            and not (_hf_cached("Qwen/Qwen3-TTS-12Hz-1.7B-Base") and model_finished("qwen3tts"))
        ):  # a cancelled download in Set up leaves part of the model: still to download
            downloads_gb += MODEL_SIZES_GB["qwen3tts"]  # as Set up says: the tokenizer's in it
        if job.asr and not rented and not _hf_cached("Systran/faster-whisper-base.en"):
            downloads_gb += WHISPER_GB
        if job.mp3 or job.video:
            try:
                import imageio_ffmpeg

                imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:  # noqa: BLE001 - any failure means no ffmpeg
                out.problems.append(
                    "The program that makes MP3s and videos (ffmpeg) is missing. "
                    "Reinstall the app, or turn off MP3 and video in step 5, Generate audio/video."
                )

        # disk space: the recordings, plus any first-time model downloads
        minutes = sum(recording_minutes(job, v) for v in job.variants)
        need = minutes * MB_PER_MINUTE / 1000 + HEADROOM_GB
        free = _free_gb(out_dir)
        if free is not None and free < need:
            out.problems.append(
                f"There isn't enough disk space for these recordings: about "
                f"{need:.1f} GB is needed and {free:.1f} GB is free on the disk "
                f"with {out_dir.anchor or out_dir}. Free some space, then try "
                "again."
            )
        if downloads_gb:
            size = f"{downloads_gb:.1f}" if downloads_gb < 1 else f"{downloads_gb:.0f}"
            cache_free = _free_gb(CACHE_DIR)
            if cache_free is not None and cache_free < downloads_gb + HEADROOM_GB:
                out.problems.append(
                    f"The voice models need to be downloaded first. That needs about "
                    f"{downloads_gb + HEADROOM_GB:.1f} GB of free space, and {cache_free:.1f} GB "
                    "is free. Free some space, then try again."
                )
            elif (
                free is not None
                and need <= free < need + downloads_gb
                and out_dir.anchor == CACHE_DIR.anchor
            ):  # each fits, but not both: the run would stop hours in
                out.problems.append(
                    f"There isn't enough disk space: these recordings and the voice models, which "
                    f"are downloaded first (once), need about {need + downloads_gb:.1f} GB "
                    f"together, and {free:.1f} GB is free. Free some space, then try again."
                )
            elif not online():
                out.problems.append(
                    f"The voice models need to be downloaded first (about "
                    f"{size} GB, once), but this computer seems to be "
                    "offline. Connect to the internet, then try again."
                )

    # the graphics card: missing (slow) or busy with other programs (may run out of memory)
    if not scripts_only or needs_writing:
        hw = hardware
        if hw is None:
            from steno_dictation.service.system import probe_hardware

            try:
                hw = probe_hardware()
            except Exception:  # noqa: BLE001 - no probe, no warning
                hw = None
        if hw is not None and not hw.gpus:
            # a warning since 2026-12-23: it works, tested once (stopped the run before)
            if not scripts_only and not rented and job.variants:
                out.warnings.append(
                    "No NVIDIA graphics card was found (or its driver isn't installed), so "
                    "recordings are made on the processor. That can take hours, and may still "
                    "fail. In our one test, on a fast computer, a 4-minute recording took "
                    "18 minutes."
                    + (
                        " It's much faster on a rented card: see Rent a GPU, at the top of the "
                        "sidebar."
                        if runpod.available()
                        else ""
                    )
                )
                if 0 < hw.ram_gb < CPU_VOICES_RAM_GB:
                    out.warnings.append(
                        f"This computer has {hw.ram_gb:.0f} GB of memory, which may be too "
                        "little to make recordings on the processor. Close other programs "
                        "first."
                    )
            if needs_writing and job.llm.provider == "ollama":
                out.warnings.append(
                    "No NVIDIA graphics card was found, so the script writer runs on the "
                    "processor. It works, but slowly; a cloud writer (Settings) is faster."
                )
        elif hw is not None:
            from steno_dictation.service.recommend import card_problem
            from steno_dictation.tts.clone import QWEN_MIN_FREE_GB

            records_here = not scripts_only and not rented and bool(job.variants)
            voices = records_here and any(
                s.env and s.id in {v.engine or job.engine for v in job.variants}
                for s in ENGINE_SPECS
            )
            problem = card_problem(hw.gpu) if voices else None
            used = _vram_used_by_others()
            if problem:  # it can't work on this card, whatever else is closed
                out.problems.append(problem)
            elif voices and used is not None and hw.vram_gb - used < QWEN_MIN_FREE_GB:
                out.warnings.append(
                    f"The voice engine needs about 5 GB of free graphics memory, and "
                    f"{max(0.0, hw.vram_gb - used):.1f} GB is free now. Close other programs "
                    "that use the graphics card (games, video editors, other AI apps), or the "
                    "recording may stop for lack of memory."
                )
            elif (
                used is not None
                and hw.vram_gb
                and used > 0.4 * hw.vram_gb
                and (records_here or (needs_writing and job.llm.provider == "ollama"))
            ):
                out.warnings.append(
                    f"Other programs are using {used:.0f} GB of the graphics "
                    f"card's {hw.vram_gb:.0f} GB of memory. Close them (games, "
                    "video editors, other AI apps) if the run fails for lack of "
                    "graphics memory."
                )
    return out


def _vram_used_by_others() -> float | None:
    """Graphics memory in use right now, in GB (this app isn't using any before a run)."""
    try:
        from steno_dictation.service.system import _nvml

        nv = _nvml()
        if nv is None:
            return None
        h = nv.nvmlDeviceGetHandleByIndex(0)
        return nv.nvmlDeviceGetMemoryInfo(h).used / 1e9
    except Exception:  # noqa: BLE001
        return None
