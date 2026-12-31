"""What's installed, and installing it: ``steno setup`` (the app's Set up page, for a terminal).

``status`` only looks. ``install`` and ``writer`` download gigabytes, so they say how much and ask
first (or take ``--yes``). They run the same commands as the page's buttons
(``service/installer.py``), and an engine's whole output goes to the same ``<logs>/setup.log``.
"""

import argparse
import logging
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from steno_dictation import _paths, layout
from steno_dictation.commands.common import plain_failure, print_json, refuse, say

OLLAMA_URL = "https://ollama.com/download"
VOICES, PICTURES, CARD = "qwen3tts", "imagegen", "graphics-card"
# what ``install`` takes: the names the messages use, and the engines' own ids
PARTS = {"voices": VOICES, VOICES: VOICES, "pictures": PICTURES, PICTURES: PICTURES, CARD: CARD}
LOW_DISK_GB = 20  # Set up asks for more room below this
CANCELLED = ("Cancelled before it finished. Run the command again: it continues where it "
             "left off.")  # fmt: skip
SETUP_LOG_MAX = 2_000_000  # bytes; then the old one becomes setup.log.1
STOP_WAIT_S = 10.0  # how long a stopped download gets to end
_PERCENT = re.compile(r"^(.*?):?\s*(\d{1,3})%\|")  # a progress bar of Hugging Face's downloads

log = logging.getLogger("steno.setup")


# --- what's here ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class Item:
    id: str
    name: str
    ok: bool | None  # True: ready. False: missing, or needs a look. None: optional, or just info
    status: str
    blocking: bool = False  # nothing can be recorded (or written) until this is fixed
    fix: tuple[str, ...] = ()  # the commands that fix it

    @property
    def mark(self) -> str:
        return {True: "ok", None: "-"}.get(self.ok, "MISSING" if self.blocking else "check")


def _graphics_card(hw, free_gb: float | None) -> Item:
    from steno_dictation.service import runpod
    from steno_dictation.service.recommend import DRIVER_URL, card_problem, gpu_advice

    if hw.gpu is None:
        text = ("No NVIDIA graphics card found, so recordings are made on the processor: that can "
                "take hours, and may still fail.\nIf it has an NVIDIA card, install its driver: "
                f"{DRIVER_URL}")  # fmt: skip
        if runpod.available():
            text += ("\nOr rent one from RunPod: steno keys set runpod, then steno batch JOB "
                     "--compute runpod.")  # fmt: skip
        return Item("graphics_card", "Graphics card", None, text)
    ok, advice = gpu_advice(hw.gpu, free_gb)
    if not ok:
        advice += f"\nNVIDIA's drivers: {DRIVER_URL}"
    blocked = card_problem(hw.gpu) is not None
    return Item("graphics_card", "Graphics card", ok, advice, blocking=blocked)


def _no_tool() -> str:
    """uv, which installs the engines, isn't in ``.tools``."""
    from steno_dictation.service import installer

    fix = "reinstall the app" if installer.installed_mode() else "run .\\scripts\\bootstrap.ps1"
    return f"The installer tool is missing: {fix}."


def _voices() -> list[Item]:
    from steno_dictation.service import installer

    state = installer.engine_state(VOICES)
    tool = "" if installer.uv_available() else " " + _no_tool()
    get = ("steno setup install voices",)
    if state == "ready":
        engine = Item("voice_engine", "Voice engine", True, "Installed.")
    elif state == "repair":
        engine = Item("voice_engine", "Voice engine", False,
                      "Needs installing again: its last install didn't finish, or this version of "
                      "the app needs an updated one. Usually quicker than the first time." + tool,
                      True, () if tool else get)  # fmt: skip
    else:
        gb = installer.ENGINE_SIZES_GB[VOICES]
        engine = Item("voice_engine", "Voice engine", False,
                      f"Not installed yet (about {gb:.0f} GB, once)." + tool,
                      True, () if tool else get)  # fmt: skip
    if installer.model_downloaded(VOICES):
        data = Item("voice_data", "Voice data", True, "Downloaded.")
    else:
        gb = installer.MODEL_SIZES_GB[VOICES]
        # the model comes with the app's own Python: only a missing engine needs the installer tool
        data = Item("voice_data", "Voice data", False,
                    f"Not downloaded yet (about {gb:.1f} GB, once).", True,
                    get if state == "ready" or not tool else ())  # fmt: skip
    return [engine, data]


def _with_cloud(cloud: list[str]) -> str:
    """How to write scripts with the cloud writers that have a key: commands use Ollama unless
    told otherwise."""
    from steno_dictation.service.recommend import CLOUD_NAMES

    return " or ".join(f"--llm-provider {p} ({CLOUD_NAMES[p]})" for p in cloud)


def _writer(hw, ollama, cloud: list[str]) -> list[Item]:
    """Ollama and the script writer. ``cloud``: the providers whose writer has a key (then
    neither is needed)."""
    from steno_dictation.service import installer

    instead = (f"\nNot needed if you add {_with_cloud(cloud)} when you make scripts: its key is "
               "here." if cloud else "")  # fmt: skip
    missing = None if cloud else False
    name, size = installer.recommended_writer(hw.vram_gb)
    if not ollama.running:
        where = "" if _this_computer(ollama.host) else f" (looked at {ollama.host})"
        return [
            Item("ollama", "Ollama", missing,
                 f"Not running or not installed{where}. Install it (free) from {OLLAMA_URL}, start "
                 f"it, then run steno setup again.{instead}", not cloud),
            Item("writer", "Script writer", missing,
                 f"Get Ollama first (then {name}, about {size:.0f} GB, suits this computer)."
                 + (instead or " Or use a cloud writer."), not cloud),
        ]  # fmt: skip
    running = Item("ollama", "Ollama", True, f"Running (version {ollama.version}).")
    gemmas = _gemmas(ollama)
    if gemmas:
        text = f"Downloaded: {', '.join(gemmas)}. Recommended for this computer: {name}."
        return [running, Item("writer", "Script writer", True, text)]
    text = f"Not downloaded yet. {name} suits this computer (about {size:.0f} GB, once).{instead}"
    return [running, Item("writer", "Script writer", missing, text, not cloud,
                          ("steno setup writer",))]  # fmt: skip


def _this_computer(host: str) -> bool:
    from steno_dictation.llm.base import is_loopback

    return is_loopback(host)


def _gemmas(ollama) -> list[str]:
    return sorted(m.name for m in ollama.models if m.name.startswith("gemma4") and not m.cloud)


def _keys(keys: dict[str, bool], can_write: bool, only_way: bool) -> Item:
    """Which cloud keys are there: yes or no, never any part of one. ``only_way``: nothing else can
    write scripts here (RunPod only)."""
    from steno_dictation.credentials import WRITER_PROVIDERS
    from steno_dictation.service.recommend import CLOUD_NAMES

    names = {**CLOUD_NAMES, "runpod": "RunPod (rented graphics cards)"}
    text = ". ".join(
        f"{names.get(p, p)}: {'key added' if has else 'no key'}" for p, has in keys.items()
    )
    needed = only_way and not can_write
    text += ". One for Claude or ChatGPT is needed to write scripts." if needed else ". Optional."
    if can_write and not all(keys.values()):
        text += f" To add one: steno keys set NAME ({', '.join(p for p in keys if not keys[p])})."
    fix = () if can_write else tuple(f"steno keys set {p}" for p in WRITER_PROVIDERS)
    return Item("cloud_keys", "Cloud keys", False if needed else None, text, needed, fix)


def _ffmpeg() -> Item:
    try:
        import imageio_ffmpeg

        imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - any failure means no ffmpeg (as in service.preflight)
        return Item("ffmpeg", "MP3s and videos", False,
                    "The program that makes MP3s and videos (ffmpeg) is missing. Reinstall the "
                    "app.", True)  # fmt: skip
    return Item("ffmpeg", "MP3s and videos", True, "Ready (ffmpeg is installed).")


def _pictures() -> Item:
    from steno_dictation.imagegen import MIN_FREE_GB, availability
    from steno_dictation.service import installer

    if availability()[0]:
        return Item("pictures", "Pictures", True,
                    "Installed. Videos get an AI picture for each scene.")  # fmt: skip
    gb = sum(gb for _, gb in _steps(PICTURES))
    return Item("pictures", "Pictures", None,
                f"Optional, not installed. About {gb:.0f} GB to download, and it needs about "
                f"{MIN_FREE_GB:g} GB of free graphics memory. Without it, videos use a title card.",
                fix=("steno setup install pictures",) if installer.uv_available() else (),
                )  # fmt: skip


def _disk() -> tuple[Item, float | None]:
    from steno_dictation.service.preflight import HEADROOM_GB, _free_gb

    free = _free_gb(layout.jobs_dir())
    if free is None:
        return Item("disk", "Disk space", None, "Couldn't be checked."), None
    low = free < LOW_DISK_GB
    text = f"{free:.0f} GB free where the recordings are saved."
    text += " Free some space: downloads and recordings need room." if low else ""
    return Item("disk", "Disk space", not low, text, blocking=free < HEADROOM_GB), free


def _runpod_only(keys: dict[str, bool]) -> list[Item]:
    """An installed copy that chose RunPod only: what this computer lacks isn't missing."""
    from steno_dictation.service import installer, missing

    need = missing.voices(True, connected=keys.get("runpod", False))
    return [
        Item("graphics_support", "Graphics card support", None,
             "Not installed: Setup was told to use RunPod only. To write scripts and make "
             f"recordings on this computer too, add it (about {installer.LOCAL_GPU_GB:g} GB, "
             "once).", fix=(f"steno setup install {CARD}",)),
        Item("runpod", "RunPod", need is None,
             "Recordings are made on a rented graphics card (--compute runpod)." if need is None
             else "Recordings are made on a rented graphics card, and no RunPod key is added yet.",
             blocking=need is not None, fix=("steno keys set runpod",) if need else ()),
    ]  # fmt: skip


def _engines() -> list[dict]:
    """Every voice engine's state, for ``--json`` and the line about the others."""
    from steno_dictation.service import installer
    from steno_dictation.service.recommend import ENGINE_SPECS, engine_installed

    out = []
    for s in ENGINE_SPECS:
        state = (installer.engine_state(s.env) if s.env
                 else "ready" if engine_installed(s) else "missing")  # fmt: skip
        known = s.env in installer.ENGINE_MODELS
        out.append({"id": s.id, "name": s.label, "state": state,
                    "model_downloaded": installer.model_downloaded(s.env) if known else None,
                    })  # fmt: skip
    return out


@plain_failure
def cmd_status(args) -> int:
    from steno_dictation import __version__
    from steno_dictation.credentials import WRITER_PROVIDERS
    from steno_dictation.service import installer, recommend, system
    from steno_dictation.service.compute import runpod_only

    hw, ollama, keys = (
        system.probe_hardware(),
        recommend.ollama_status(),
        recommend.keys_configured(),
    )
    cloud = [p for p in WRITER_PROVIDERS if keys.get(p)]
    free = system.free_vram_gb() if hw.gpus else None
    engines = _engines()
    items = [_graphics_card(hw, free)]
    rented_only = runpod_only()
    if rented_only:
        items = _runpod_only(keys)
        can_write = bool(cloud)
    else:
        items += _voices()
        others = [e["name"] for e in engines if e["id"] != VOICES and e["state"] == "ready"]
        if others:
            items.append(Item("other_engines", "Other voice engines", None,
                              f"{', '.join(others)}. Pick one with --engine."))  # fmt: skip
        items += _writer(hw, ollama, cloud)
        can_write = bool(cloud or _gemmas(ollama))
    items += [_keys(keys, can_write, rented_only), _ffmpeg()]
    if not rented_only:
        items.append(_pictures())
    disk, free_disk = _disk()
    items.append(disk)
    writing = {"ollama", "writer", "cloud_keys"}
    can_record = not any(i.blocking and i.id not in writing for i in items)
    ready = can_record and can_write
    if args.json:
        name, size = installer.recommended_writer(hw.vram_gb)
        card = asdict(hw.gpu) | {"vram_free_gb": free} if hw.gpu else None
        print_json({
            "version": __version__,
            "installed_copy": installer.installed_mode(),
            "ready": ready,
            "can_record": can_record,
            "can_write": can_write,
            "items": [asdict(i) for i in items],
            "graphics_card": card,
            "engines": engines,
            "ollama": {"running": ollama.running, "host": ollama.host, "version": ollama.version,
                       "models": [m.name for m in ollama.models]},
            "writer": {"downloaded": _gemmas(ollama), "recommended": name,
                       "recommended_gb": size},
            "keys": keys,
            "disk_free_gb": free_disk,
            "folders": {"jobs": layout.jobs_dir(), "logs": _paths.LOG_DIR},
        })  # fmt: skip
        return 0 if ready else 2
    where = "" if installer.installed_mode() else " (source checkout)"
    print(f"{_paths.APP_NAME} {__version__}{where}\n")
    items += [Item("jobs", "Jobs", None, str(layout.jobs_dir())),
              Item("logs", "Logs", None, str(_paths.LOG_DIR))]  # fmt: skip
    wide = max(len(i.name) for i in items) + 2
    for i in items:
        first, *more = i.status.splitlines()
        print(_printable(f"{i.mark:9}{i.name:{wide}}{first}"))
        for line in [*more, *(f"run: {command}" for command in i.fix)]:
            print(_printable(" " * (9 + wide) + line))
    print()
    if ready:
        print("Everything needed to make recordings is here.")
        if rented_only or not _gemmas(ollama):
            print(f"To write scripts, add {_with_cloud(cloud)} to steno make or generate.")
        return 0
    print(f"Still needed: {', '.join(i.name for i in items if i.blocking)}.")
    if can_record:
        how = "make --script SCRIPT --compute runpod" if rented_only else "take SCRIPT --wpm 225"
        print(f"Recordings of your own scripts can be made already: steno {how}")
    return 2


# --- getting it ----------------------------------------------------------------------------------
def _printable(text: str) -> str:
    """What a piped or old-style terminal can't show (uv's arrows) becomes "?", not an error."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    return text.encode(encoding, "replace").decode(encoding, "replace")


class _Progress:
    """Lines of output, and percentages: on one updating line in a terminal; elsewhere (a file, a
    pipe) a plain line for every 10%."""

    def __init__(self):
        self.live = sys.stdout.isatty()
        self._width = 0  # of the updating line that's on the screen
        self._tens: dict[str, int] = {}

    def show(self, label: str, fraction: float | None) -> None:
        percent = None if fraction is None else int(fraction * 100)
        text = _printable(label if percent is None else f"{label}: {percent}%")
        if self.live:
            text = text[: shutil.get_terminal_size().columns - 1]
            print("\r" + text.ljust(self._width), end="", flush=True)
            self._width = len(text)
        elif (percent or 0) // 10 > self._tens.get(label, -1):
            self._tens[label] = (percent or 0) // 10
            print(text, flush=True)

    def line(self, text: str) -> None:
        self.clear()
        print(_printable(text), flush=True)

    def clear(self) -> None:
        if self._width:
            print("\r" + " " * self._width + "\r", end="", flush=True)
            self._width = 0


def _setup_log(text: str, new: bool = False) -> None:
    """Add to ``<logs>/setup.log`` as the Set up page does (``gui/pages/setup.py`` ``setup_log``:
    keep them the same). Never fails: a log must not break an install."""
    path = _paths.LOG_DIR / "setup.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if new and path.exists() and path.stat().st_size > SETUP_LOG_MAX:
            path.replace(path.with_name("setup.log.1"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n" if new else text)
    except OSError:
        pass


def _agreed(yes: bool) -> bool:
    """A yes, typed or given as --yes."""
    if yes:
        return True
    if not sys.stdin.isatty():
        refuse("Add --yes to download without being asked.", sys.stdout)
        return False
    try:
        if input("Download now? [y/N] ").strip().lower() in ("y", "yes"):
            return True
    except (EOFError, KeyboardInterrupt):
        print()
    print("Nothing was downloaded.")
    return False


def _interruptible(work: Callable[[], object], stop: Callable[[], None]):
    """``work()`` on another thread, so that Ctrl+C works at once: Windows doesn't interrupt a
    thread that waits for a program's next line. On Ctrl+C, ``stop()`` is called until the work
    has ended, then ``KeyboardInterrupt`` is raised."""
    out: dict = {}
    # not Thread.join: in Python 3.12, Ctrl+C during a join marks a running thread as ended
    ended = threading.Event()

    def target() -> None:
        try:
            out["result"] = work()
        except BaseException as e:  # noqa: BLE001 - raised again below, on the caller's thread
            out["error"] = e
        finally:
            ended.set()

    try:
        threading.Thread(target=target, daemon=True, name="setup-download").start()
        while not ended.wait(0.2):
            pass
    except KeyboardInterrupt:
        deadline = time.monotonic() + STOP_WAIT_S
        while not ended.is_set() and time.monotonic() < deadline:
            stop()
            ended.wait(0.2)
        raise
    if "error" in out:
        raise out["error"]
    return out["result"]


def _run_going() -> bool:
    """A run is writing scripts or making recordings (Set up's buttons are off meanwhile)."""
    from steno_dictation.service import jobservice
    from steno_dictation.service.locks import FileLock, LockBusy

    lock = FileLock(jobservice.RUN_LOCK)
    try:
        lock.acquire("steno setup", wait_s=0)
    except LockBusy:
        refuse("Scripts or recordings are being made on this computer. Run this again when the "
               "run has finished.", sys.stdout)  # fmt: skip
        return True
    lock.release()
    return False


def _model_there(engine: str) -> bool:
    from steno_dictation import imagegen
    from steno_dictation.service import installer

    if engine == PICTURES and installer.engine_ready(engine):  # it looks at the model's files too
        return imagegen.availability()[0]
    return installer.model_downloaded(engine)


def _steps(engine: str, again: bool = False) -> list[tuple[Callable, float]]:
    """What's still to do for an engine, in the page's order: its program, then its model; each
    as what makes the command, and its size in GB. ``again``: both, even if they're there."""
    from steno_dictation.service import installer

    steps = []
    if again or not installer.engine_ready(engine):
        steps.append((installer.engine_sync, installer.ENGINE_SIZES_GB[engine]))
    if again or not _model_there(engine):
        steps.append((installer.model_download, installer.MODEL_SIZES_GB[engine]))
    return steps


def _space_needed(engine: str, steps: list) -> float:
    """GB the steps still take on the disk: not what a stopped try, or the install that's being
    repaired, has there already."""
    from steno_dictation.service import installer

    need = 0.0
    for make, size in steps:
        if make is installer.model_download:
            for repo in installer.ENGINE_MODELS[engine]:
                blobs = installer.model_snapshots(repo).parent / "blobs"
                if blobs.is_dir():
                    size -= sum(f.stat().st_size for f in blobs.iterdir()) / 1e9
        elif installer.engine_state(engine) != "missing":
            size = 0.0
        need += max(0.0, size)
    return need


def _room_for(need_gb: float) -> bool:
    from steno_dictation.service.preflight import HEADROOM_GB, _free_gb

    free = _free_gb(_paths.CACHE_DIR)
    if free is None or free >= need_gb + HEADROOM_GB:
        return True
    refuse(f"There isn't enough disk space: about {need_gb + HEADROOM_GB:.0f} GB is needed and "
           f"{free:.1f} GB is free on the disk with {_paths.CACHE_DIR.anchor}. Free some space, "
           "then try again.", sys.stdout)  # fmt: skip
    return False


def _why(code: int, output: list[str]) -> str:
    """Why an install stopped, in plain words, from its exit code and what it said."""
    from steno_dictation import errors
    from steno_dictation.service import installer

    if known := installer.why_stopped(code):
        return known
    # without addresses: a warning that links to huggingface.co isn't a connection problem
    said = re.sub(r"https?://\S+", "", "\n".join(output))
    why = errors.explain(RuntimeError(said))
    if why.kind in ("certificate", "disk-full", "offline"):
        return why.message
    if re.search(r"failed to (fetch|download)|error sending request|dns error", said, re.I):
        return errors.OFFLINE
    return f"It stopped, code {code}. Try again: it continues where it left off."


def _run(cmd) -> bool:
    """Run an installer command as the Set up page does: the same markers (``installer.run``), the
    same logs. False if it failed (it has said why). Ctrl+C stops it, then raises
    ``KeyboardInterrupt``."""
    from steno_dictation.service import installer

    progress, tail, trees = _Progress(), [], []

    def stop() -> None:
        for tree in trees:
            tree.kill()

    def on_line(text: str) -> None:
        _setup_log(text + "\n")
        if not text.strip():
            return
        tail.append(text)
        del tail[:-40]
        if bar := _PERCENT.match(text):
            progress.show("  " + (bar[1].strip() or "downloading"), int(bar[2]) / 100)
        else:
            progress.line("  " + text)

    say(f"{cmd.what}... this can take a while. Ctrl+C stops it.")
    log.info("%s: started", cmd.what)
    _setup_log(f"{cmd.what}: {cmd.program} {' '.join(cmd.args)}", new=True)
    why, result = "", "stopped by an unexpected error"
    try:
        code = _interruptible(lambda: installer.run(cmd, on_line, trees.append), stop)
        why = "" if code == 0 else _why(code, tail)
        result = "finished" if code == 0 else f"stopped (exit code {code}; see setup.log)"
    except KeyboardInterrupt:
        result = "cancelled"
        raise
    except OSError as e:
        _setup_log(f"{cmd.what}: couldn't start: {e}", new=True)
        why = ("The installer couldn't start. Antivirus may be blocking the app's folder: let it "
               "allow the folder, then try again.")  # fmt: skip
        result = "stopped (couldn't start; see setup.log)"
    finally:
        progress.clear()
        (log.info if result == "finished" else log.warning)("%s: %s", cmd.what, result)
        _setup_log(f"{cmd.what}: {result}", new=True)
    if why:
        refuse(f"{why}\n(What it said is in {_paths.LOG_DIR / 'setup.log'})", sys.stdout)
    return not why


def _add_card_support(args) -> int:
    """Graphics card support for an installed copy that chose RunPod only."""
    from steno_dictation.service import installer
    from steno_dictation.service.compute import local_gpu_installed, runpod_only, save_compute

    if local_gpu_installed() and not (args.again and installer.installed_mode()):
        say("Graphics card support is already installed.")
        return 0
    if not installer.installed_mode():
        refuse("This is a source checkout: run .\\scripts\\bootstrap.ps1 instead.", sys.stdout)
        return 1
    if not installer.uv_available():
        refuse(_no_tool(), sys.stdout)
        return 1
    if _run_going() or not _room_for(installer.LOCAL_GPU_GB):
        return 1
    print("Graphics card support: the libraries that let this computer's graphics card write "
          f"scripts and make recordings. About {installer.LOCAL_GPU_GB:g} GB to download, "
          "once.")  # fmt: skip
    if not _agreed(args.yes):
        return 1
    if runpod_only():
        save_compute("both")
    if not _run(installer.local_gpu_sync()):
        return 1
    say("Added. If the app is open, restart it. steno setup says what else is needed.")
    return 0


@plain_failure
def cmd_install(args) -> int:
    from steno_dictation.imagegen import MIN_FREE_GB
    from steno_dictation.service import installer
    from steno_dictation.service.compute import runpod_only

    engine = PARTS[args.engine]
    try:
        if engine == CARD:
            return _add_card_support(args)
        name, model = (("Voice engine (Qwen3-TTS)", "voice data") if engine == VOICES
                       else ("Pictures for videos (Z-Image-Turbo)", "model"))  # fmt: skip
        if runpod_only():
            refuse("Not needed for RunPod only. To use this computer too, add graphics card "
                   f"support first: steno setup install {CARD}", sys.stdout)  # fmt: skip
            return 1
        steps = _steps(engine, args.again)
        if not steps:
            say(f"{name}: already installed. (--again installs it again, to repair it.)")
            return 0
        if not installer.uv_available() and steps[0][0] is installer.engine_sync:
            refuse(_no_tool(), sys.stdout)
            return 1
        if _run_going() or not _room_for(_space_needed(engine, steps)):
            return 1
        parts = [f"its {'program' if make is installer.engine_sync else model} "
                 f"(about {gb:g} GB)" for make, gb in steps]  # fmt: skip
        there = " What's already there isn't downloaded again." if args.again else ""
        print(f"{name}: this downloads {' and '.join(parts)}, once.{there}")
        if engine == PICTURES:
            print(f"Drawing pictures needs about {MIN_FREE_GB:g} GB of free graphics memory.")
        if not _agreed(args.yes):
            return 1
        for make, _ in steps:
            if not _run(make(engine)):
                return 1
    except KeyboardInterrupt:
        refuse(CANCELLED, sys.stdout)
        return 1
    say(f"{name}: installed. steno setup says what else is needed.")
    return 0


def _ollama_models_folder() -> Path:
    import os

    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


def _describe_writer(name: str, size: float | None, host: str, chosen: bool) -> None:
    """What will be downloaded; and, if no model was named, the other sizes."""
    from steno_dictation.service.preflight import HEADROOM_GB, _free_gb
    from steno_dictation.service.recommend import GEMMA_TIERS

    how_big = (f"about {size:g} GB to download, once" if size
               else "how big it is isn't known until the download starts")  # fmt: skip
    print(f"Script writer {name}: {how_big}.")
    if not chosen:
        print("It suits this computer. The other sizes (steno setup writer NAME):")
        for other, gb, what in GEMMA_TIERS:
            if other != name:
                print(f"  {other:24}{gb:4g} GB  {what}")
    # only a warning: Ollama may keep its models elsewhere (a setting in its own window)
    folder = _ollama_models_folder()
    free = _free_gb(folder) if _this_computer(host) else None
    if size and free is not None and free < size + HEADROOM_GB:
        print(f"warning: only {free:.1f} GB is free on the disk with {folder.anchor}, where Ollama "
              "usually keeps its writers.")  # fmt: skip


@plain_failure
def cmd_writer(args) -> int:
    from steno_dictation import applog
    from steno_dictation.llm.base import LLMError, LLMUnavailable
    from steno_dictation.service import installer, recommend, system

    ollama = recommend.ollama_status()
    if not ollama.running:
        refuse(f"Ollama, the program that runs the script writer, isn't running or isn't installed "
               f"(looked at {ollama.host}). Install it (free) from {OLLAMA_URL}, start it, then "
               "run this again.\nOr use a cloud writer: steno keys set anthropic (or openai)",
               sys.stdout)  # fmt: skip
        return 1
    name = args.model or installer.recommended_writer(system.probe_hardware().vram_gb)[0]
    if name.endswith((":cloud", "-cloud")):
        refuse(f"{name} runs online, through Ollama: your text would leave this computer, and "
               "there's nothing to download. steno setup writer gets one that runs here.",
               sys.stdout)  # fmt: skip
        return 1
    if {name, f"{name}:latest"} & {m.name for m in ollama.models}:
        say(f"Script writer {name}: already downloaded.")
        return 0
    if _run_going():
        return 1
    size = next((gb for n, gb, _ in recommend.GEMMA_TIERS if n == name), None)
    _describe_writer(name, size, ollama.host, bool(args.model))
    if not _agreed(args.yes):
        return 1
    progress, stop = _Progress(), threading.Event()
    say(f"Downloading {name}... Ctrl+C stops it.")
    try:
        _interruptible(
            lambda: installer.pull_model(name, progress.show, cancelled=stop.is_set), stop.set
        )
    except KeyboardInterrupt:
        progress.clear()
        refuse(CANCELLED, sys.stdout)
        return 1
    except (LLMError, LLMUnavailable) as e:
        from steno_dictation.errors import details

        progress.clear()
        why = installer.pull_problem(e, name)
        applog.log_problem("Downloading the script writer", why, details(e))
        print(why)
        return 1
    progress.clear()
    say(f'Script writer {name}: downloaded. Try it: steno generate --idea "..."')
    return 0


def add(sub) -> None:
    s = sub.add_parser(
        "setup",
        help="what's installed and what's missing; install the voices, a writer, pictures",
        description="What this computer has, what's still needed to make recordings, and the "
        "command that gets it. Looks only; nothing downloads unless you run install or writer. "
        "Exit code 0: recordings can be made; 2: something needed is missing.",
    )
    s.add_argument("--json", action="store_true", help="the same as data, for scripts")
    s.set_defaults(func=cmd_status)
    what = s.add_subparsers(dest="setup_command")

    st = what.add_parser("status", help="what's installed and what's missing (the default)")
    st.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                    help="the same as data, for scripts")  # fmt: skip

    i = what.add_parser("install", help="install the voice engine, or the pictures for videos")
    i.add_argument("engine", metavar="ENGINE", choices=list(PARTS),
                   help="voices (the voice engine, Qwen3-TTS, and its voice data); pictures (the "
                   f"optional AI pictures for videos); {CARD} (only if Setup was told to use "
                   "RunPod only)")  # fmt: skip
    i.add_argument("--again", action="store_true", help="install it again, to repair it")
    i.add_argument("--yes", action="store_true", help="download without asking first")
    i.set_defaults(func=cmd_install)

    w = what.add_parser("writer", help="download a script writer (Gemma 4) for Ollama to run")
    w.add_argument("model", nargs="?", metavar="MODEL",
                   help="an Ollama model, e.g. gemma4:26b (default: the Gemma 4 that suits this "
                   "computer's graphics card)")  # fmt: skip
    w.add_argument("--yes", action="store_true", help="download without asking first")
    w.set_defaults(func=cmd_writer)
