"""``steno setup``: what's here and what's missing, and getting it. Nothing is installed or
downloaded: the installer, Ollama, and the hardware are fakes (``computer``). One test runs a
harmless program through the real ``installer.run``, to stop it with Ctrl+C."""

import _thread
import io
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import psutil
import pytest

from steno_dictation import _paths, errors, imagegen, layout
from steno_dictation.cli import main
from steno_dictation.commands import setup
from steno_dictation.llm.base import LLMError
from steno_dictation.llm.ollama import OllamaModel
from steno_dictation.service import compute, installer, jobservice, preflight, recommend, system

FAKE_ANT = "sk-ant-api03-" + "x" * 40 + "WXYZ"
RTX = system.GpuInfo(0, "NVIDIA GeForce RTX 4090", 24.0, "580.10", 8.9)


@pytest.fixture
def computer(tmp_path, monkeypatch):
    """A computer with a good card, Ollama running, and nothing downloaded. ``commands`` = what
    was run by the installer; each one "installs" what it's for, unless ``codes`` has an exit code
    for it, and prints ``output``."""
    pc = types.SimpleNamespace(
        gpus=(RTX,), running=True, writers=[], there=set(), commands=[], codes={}, output=[],
        pulled=[], free_gb=500.0, answers=None, logs=tmp_path / "logs",
    )  # fmt: skip

    def hardware():
        return system.Hardware("Windows 11", "cpu", 8, 16, 32.0, pc.gpus)

    def ollama_status(host=None):
        models = tuple(OllamaModel(n, 10**10, "?", "?", "gemma4") for n in pc.writers)
        return recommend.OllamaStatus(pc.running, "http://127.0.0.1:11434", "0.30.1", models)

    def run(cmd, on_line=print, on_start=None):
        pc.commands.append(cmd.what)
        for line in pc.output:
            on_line(line)
        code = pc.codes.get(cmd.what, 0)
        if isinstance(code, BaseException):
            raise code
        if code == 0:
            pc.there.add(cmd.what)
        return code

    def pull(name, on_progress, host=None, cancelled=lambda: False):
        pc.pulled.append(name)
        for i in range(101):
            on_progress("pulling 7d5b", i / 100)
        on_progress("success", None)
        pc.writers.append(name)

    def engine_state(engine):
        return "ready" if f"Installing the {engine} engine" in pc.there else "missing"

    def model_downloaded(engine):
        return f"Downloading the {engine} model" in pc.there

    monkeypatch.setattr(system, "probe_hardware", hardware)
    monkeypatch.setattr(system, "free_vram_gb", lambda index=0: 22.0 if pc.gpus else None)
    monkeypatch.setattr(recommend, "ollama_status", ollama_status)
    monkeypatch.setattr(installer, "engine_state", engine_state)
    monkeypatch.setattr(installer, "model_downloaded", model_downloaded)
    monkeypatch.setattr(installer, "model_snapshots", lambda repo: tmp_path / "hub" / "snapshots")
    monkeypatch.setattr(installer, "uv_available", lambda: True)
    monkeypatch.setattr(installer, "run", run)
    monkeypatch.setattr(installer, "pull_model", pull)
    monkeypatch.setattr(imagegen, "availability", lambda: (
        engine_state("imagegen") == "ready" and model_downloaded("imagegen"), ""))  # fmt: skip
    monkeypatch.setattr(preflight, "_free_gb", lambda path: pc.free_gb)
    monkeypatch.setattr(jobservice, "RUN_LOCK", tmp_path / "run.lock")
    monkeypatch.setattr(_paths, "LOG_DIR", pc.logs)
    monkeypatch.setattr(layout, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "RUNPOD_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return pc


def _at_a_terminal(monkeypatch, answer: str) -> list[str]:
    asked = []
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or answer)
    return asked


def _have(pc, *engines) -> None:
    for engine in engines:
        pc.there |= {f"Installing the {engine} engine", f"Downloading the {engine} model"}


def _status(capsys) -> tuple[int, dict]:
    code = main(["setup", "--json"])
    data = json.loads(capsys.readouterr().out)
    return code, data | {"by_id": {i["id"]: i for i in data["items"]}}


# --- what's here ---------------------------------------------------------------------------------
def test_the_commands_it_names_get_everything_that_was_missing(computer, capsys):
    assert main(["setup"]) == 2
    out = capsys.readouterr().out
    assert "Still needed: Voice engine, Voice data, Script writer." in out
    commands = [ln.split("run: steno ")[1].split() for ln in out.splitlines() if "run: " in ln]
    commands = list(dict.fromkeys(tuple(c) for c in commands if c[0] == "setup"))
    assert commands == [("setup", "install", "voices"), ("setup", "writer"),
                        ("setup", "install", "pictures")]  # fmt: skip
    for command in commands:
        assert main([*command, "--yes"]) == 0
    capsys.readouterr()
    assert main(["setup", "status"]) == 0
    out = capsys.readouterr().out
    assert "Everything needed" in out and "MISSING" not in out and "run: " not in out
    assert "RTX 4090" in out and "gemma4:26b" in out and str(layout.jobs_dir()) in out


def test_json_is_one_document_and_says_what_can_be_done(computer, capsys):
    _have(computer, "qwen3tts")
    code, data = _status(capsys)
    assert code == 2 and not data["ready"]
    assert data["can_record"] and not data["can_write"]  # a script of one's own is enough
    assert data["by_id"]["writer"]["fix"] == ["steno setup writer"]
    assert data["writer"] == {"downloaded": [], "recommended": "gemma4:26b", "recommended_gb": 18}
    assert data["graphics_card"]["vram_total_gb"] == 24 and data["disk_free_gb"] == 500
    computer.writers = ["gemma4:e4b"]
    code, data = _status(capsys)
    assert code == 0 and data["ready"] and data["writer"]["downloaded"] == ["gemma4:e4b"]
    assert main(["setup", "--json", "status"]) == 0  # either side of "status"
    assert json.loads(capsys.readouterr().out)["ready"]


def test_a_cloud_key_replaces_ollama_and_is_never_shown(computer, capsys, monkeypatch):
    _have(computer, "qwen3tts")
    computer.running = False
    assert main(["setup"]) == 2
    out = capsys.readouterr().out
    assert "https://ollama.com/download" in out and "run: steno keys set anthropic" in out
    monkeypatch.setenv("RUNPOD_API_KEY", "rpa_" + "x" * 40)  # not a writer
    assert main(["setup"]) == 2
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_ANT)
    capsys.readouterr()
    assert main(["setup"]) == 0
    shown = capsys.readouterr().out
    assert "Claude: key added" in shown and "ChatGPT: no key" in shown and "MISSING" not in shown
    assert main(["setup", "--json"]) == 0
    shown += capsys.readouterr().out
    assert "add --llm-provider anthropic (Claude) to steno make" in shown  # the default is Ollama
    assert "WXYZ" not in shown and "sk-ant" not in shown and "rpa_" not in shown


def test_an_online_ollama_model_isnt_a_writer(computer, capsys):
    _have(computer, "qwen3tts")
    computer.writers = ["gemma4:31b-cloud"]
    code, data = _status(capsys)
    assert code == 2 and data["by_id"]["writer"]["blocking"]


@pytest.mark.parametrize(
    "gpus, code, said",
    [((), 0, "made on the processor"),
     ((system.GpuInfo(0, "GTX 1050", 4.0, "580.10", 6.1),), 2, "too old for the voice engine"),
     ((system.GpuInfo(0, "RTX 4090", 24.0, "512.10", 8.9),), 0, "This driver is too old")],
)  # fmt: skip
def test_the_card_stops_recordings_only_if_the_voices_cant_run_on_it(computer, capsys, gpus, code,
                                                                     said):  # fmt: skip
    _have(computer, "qwen3tts")
    computer.writers, computer.gpus = ["gemma4:26b"], gpus
    assert main(["setup"]) == code
    out = capsys.readouterr().out
    assert said in out and "https://www.nvidia.com" in out


def test_a_nearly_full_disk_and_a_missing_ffmpeg_are_named(computer, capsys, monkeypatch):
    _have(computer, "qwen3tts")
    computer.writers = ["gemma4:26b"]
    computer.free_gb = 12.0
    assert main(["setup"]) == 0  # a warning, as in Set up
    assert "Free some space" in capsys.readouterr().out
    computer.free_gb = 1.0
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    assert main(["setup"]) == 2
    out = capsys.readouterr().out
    assert "Still needed: MP3s and videos, Disk space." in out and "Reinstall the app" in out


def test_an_unfinished_install_is_repaired_with_the_same_command(computer, capsys, monkeypatch):
    monkeypatch.setattr(installer, "engine_state", lambda e: "repair")
    _, data = _status(capsys)
    engine = data["by_id"]["voice_engine"]
    assert "Needs installing again" in engine["status"]
    assert engine["fix"] == ["steno setup install voices"]


def test_a_runpod_only_copy_isnt_told_its_voices_are_missing(computer, capsys, monkeypatch):
    monkeypatch.setattr(compute, "runpod_only", lambda: True)
    assert main(["setup"]) == 2
    out = capsys.readouterr().out
    assert "Voice engine" not in out and "run: steno setup install graphics-card" in out
    assert "run: steno keys set runpod" in out and "run: steno keys set anthropic" in out
    assert "Still needed: RunPod, Cloud keys." in out
    monkeypatch.setenv("RUNPOD_API_KEY", "rpa_" + "x" * 40)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_ANT)
    assert main(["setup"]) == 0


# --- installing the voices and the pictures ------------------------------------------------------
VOICES = ["Installing the qwen3tts engine", "Downloading the qwen3tts model"]


def test_install_says_how_much_asks_then_runs_program_and_voice_data_in_order(
    computer, capsys, monkeypatch
):
    computer.output = [" + torch==2.11", *(f"model.safetensors: {n}%|## | 1/2" for n in range(100))]
    asked = _at_a_terminal(monkeypatch, "y")
    assert main(["setup", "install", "voices"]) == 0
    out = capsys.readouterr().out
    assert len(asked) == 1 and computer.commands == VOICES
    before_asking = out[: out.index("Installing the qwen3tts engine")]
    assert "program (about 5 GB)" in before_asking and "voice data (about 4.5 GB)" in before_asking
    assert "+ torch==2.11" in out
    assert out.count("model.safetensors") == 20  # a line for every 10%, twice
    logged = (computer.logs / "setup.log").read_text(encoding="utf-8")
    assert "+ torch==2.11" in logged and "model.safetensors: 57%" in logged
    assert [ln[20:] for ln in logged.splitlines() if ln.endswith(": finished")] == [
        f"{what}: finished" for what in VOICES
    ]


def test_what_is_there_isnt_installed_again_unless_asked(computer, capsys):
    computer.there = {VOICES[0]}
    assert main(["setup", "install", "qwen3tts", "--yes"]) == 0
    assert computer.commands == VOICES[1:]  # only the voice data was missing
    capsys.readouterr()
    assert main(["setup", "install", "voices"]) == 0
    assert "already installed" in capsys.readouterr().out and computer.commands == VOICES[1:]
    assert main(["setup", "install", "voices", "--again", "--yes"]) == 0
    assert computer.commands == VOICES[1:] + VOICES


def test_nothing_is_downloaded_without_a_yes(computer, capsys, monkeypatch):
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: False))
    for command in (["install", "voices"], ["install", "pictures"], ["writer"]):
        assert main(["setup", *command]) == 1
        assert "--yes" in capsys.readouterr().out
    _at_a_terminal(monkeypatch, "")  # Enter alone is a no
    for command in (["install", "voices"], ["writer"]):
        assert main(["setup", *command]) == 1
        assert "Nothing was downloaded" in capsys.readouterr().out
    assert not computer.commands and not computer.pulled


@pytest.mark.parametrize(
    "code, output, said",
    [(1, "error: Failed to fetch: `https://download.pytorch.org/x`", "internet connection"),
     (1, "OSError: [Errno 28] No space left on device", "The disk is full"),
     (1, "invalid peer certificate: UnknownIssuer", "certificate"),
     (installer.NOT_LOADING, "ImportError: DLL load failed", "It was installed, but"),
     (3, "something odd", "It stopped, code 3. Try again"),
     (OSError(5, "Access is denied"), "", "couldn't start")],
)  # fmt: skip
def test_a_failed_install_says_why_and_stops_there(computer, capsys, code, output, said):
    computer.codes[VOICES[0]] = code
    computer.output = [output]
    assert main(["setup", "install", "voices", "--yes"]) == 1
    out = capsys.readouterr().out
    assert said in out and "setup.log" in out and "Traceback" not in out
    assert computer.commands == VOICES[:1]  # its voice data isn't tried
    assert "stopped" in (computer.logs / "setup.log").read_text(encoding="utf-8")


def test_too_little_room_is_said_before_anything_is_downloaded(
    computer, capsys, monkeypatch, tmp_path
):
    computer.free_gb = 9.0
    assert main(["setup", "install", "voices", "--yes"]) == 1
    out = capsys.readouterr().out
    assert "about 12 GB is needed and 9.0 GB is free" in out and not computer.commands
    # what a stopped download left there counts: only the rest needs room
    monkeypatch.setitem(installer.MODEL_SIZES_GB, "qwen3tts", 0.004)
    computer.there, computer.free_gb = {VOICES[0]}, 2.003  # 2 GB always stay free
    assert main(["setup", "install", "voices", "--yes"]) == 1
    blobs = tmp_path / "hub" / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "half").write_bytes(bytes(2_000_000))
    assert main(["setup", "install", "voices", "--yes"]) == 0


def test_nothing_is_installed_while_a_run_is_going(computer, capsys):
    from steno_dictation.service.locks import FileLock

    run = FileLock(jobservice.RUN_LOCK)
    run.acquire("a run")
    try:
        for command in (["install", "voices"], ["writer"]):
            assert main(["setup", *command, "--yes"]) == 1
            assert "when the run has finished" in " ".join(capsys.readouterr().out.split())
    finally:
        run.release()
    assert not computer.commands and not computer.pulled
    assert main(["setup", "install", "voices", "--yes"]) == 0


def test_without_the_installer_tool_there_is_no_command_to_run(computer, capsys, monkeypatch):
    monkeypatch.setattr(installer, "uv_available", lambda: False)
    monkeypatch.setattr(installer, "INSTALLED", True)
    _, data = _status(capsys)
    assert data["by_id"]["voice_engine"]["fix"] == []
    assert "reinstall the app" in data["by_id"]["voice_engine"]["status"]
    assert main(["setup", "install", "voices", "--yes"]) == 1
    assert "reinstall the app" in capsys.readouterr().out and not computer.commands


def test_ctrl_c_stops_the_installer_at_once_and_leaves_it_unfinished(
    computer, capsys, monkeypatch, tmp_path
):
    """The real ``installer.run`` with a program that goes quiet: Ctrl+C mustn't wait for its next
    line, nor leave it running."""
    monkeypatch.undo()  # the real run; then only what this test needs
    monkeypatch.setattr(_paths, "LOG_DIR", computer.logs)
    monkeypatch.setattr(jobservice, "RUN_LOCK", tmp_path / "run.lock")
    monkeypatch.setattr(preflight, "_free_gb", lambda path: 500.0)
    monkeypatch.setattr(installer, "engine_state", lambda e: "missing")
    monkeypatch.setattr(installer, "model_downloaded", lambda e: False)
    monkeypatch.setattr(installer, "uv_available", lambda: True)
    pid_file, done = tmp_path / "pid", tmp_path / "done"
    code = ("import os, pathlib, sys, time\n"
            "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "print('downloading torch', flush=True)\ntime.sleep(120)")  # fmt: skip
    monkeypatch.setattr(installer, "engine_sync", lambda engine: installer.Command(
        sys.executable, ["-c", code, str(pid_file)], dict(os.environ), tmp_path,
        "Installing the voices", done))  # fmt: skip
    log = computer.logs / "setup.log"
    others = []  # another program of this one's, started meanwhile: not the installer's

    def press_ctrl_c():
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if log.exists() and "\ndownloading torch" in log.read_text(encoding="utf-8"):
                others.append(subprocess.Popen([sys.executable, "-c", "input()"],
                                               stdin=subprocess.PIPE))  # fmt: skip
                _thread.interrupt_main()
                return
            time.sleep(0.05)

    presser = threading.Thread(target=press_ctrl_c, daemon=True)
    presser.start()
    started = time.monotonic()
    try:
        assert main(["setup", "install", "voices", "--yes"]) == 1
        assert time.monotonic() - started < 60
        assert "it continues where it left off" in capsys.readouterr().out
        pid = int(pid_file.read_text())
        gone = time.monotonic() + 10
        while psutil.pid_exists(pid) and time.monotonic() < gone:
            time.sleep(0.05)
        assert not psutil.pid_exists(pid) and not done.exists()
        assert others[0].poll() is None
        assert "Installing the voices: cancelled" in log.read_text(encoding="utf-8")
    finally:
        presser.join(1)
        for p in others:
            p.kill()
            p.wait()
        if pid_file.exists() and psutil.pid_exists(int(pid_file.read_text())):
            psutil.Process(int(pid_file.read_text())).kill()


def test_a_warning_with_a_link_isnt_taken_for_a_connection_problem():
    said = ["UserWarning: symlinks aren't supported, see https://huggingface.co/docs/cache",
            "PermissionError: [WinError 5] Access is denied"]  # fmt: skip
    assert setup._why(1, said) != errors.OFFLINE
    assert setup._why(1, ["HTTPSConnectionPool(host='huggingface.co'): Max retries"]) == (
        errors.OFFLINE)  # fmt: skip


def test_output_a_piped_terminal_cant_show_doesnt_stop_the_install(computer, monkeypatch):
    computer.output = ["  ├─▶ Failed to parse", "Fetching 9 files:  30%|███       | 3/9"]
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert main(["setup", "install", "voices", "--yes"]) == 0
    sys.stdout.flush()
    shown = raw.getvalue().decode("cp1252")
    assert "Failed to parse" in shown and "Fetching 9 files: 30%" in shown


def test_graphics_card_support_is_added_to_a_runpod_only_copy(computer, capsys, monkeypatch):
    added = installer.Command("uv", [], {}, Path("."), "Adding graphics card support")
    saved = []
    monkeypatch.setattr(installer, "local_gpu_sync", lambda: added)
    monkeypatch.setattr(compute, "save_compute", saved.append)
    assert main(["setup", "install", "graphics-card", "--yes"]) == 0  # this copy has it
    assert "already installed" in capsys.readouterr().out and not computer.commands
    monkeypatch.setattr(installer, "INSTALLED", True)
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    monkeypatch.setattr(compute, "runpod_only", lambda: True)
    assert main(["setup", "install", "voices", "--yes"]) == 1  # that first
    assert "steno setup install graphics-card" in capsys.readouterr().out
    assert main(["setup", "install", "graphics-card", "--yes"]) == 0
    assert computer.commands == ["Adding graphics card support"] and saved == ["both"]


# --- the script writer ---------------------------------------------------------------------------
def test_writer_offers_the_one_for_this_card_and_the_other_sizes(computer, capsys, monkeypatch):
    computer.gpus = (system.GpuInfo(0, "RTX 4060", 8.0, "580.10", 8.9),)
    _at_a_terminal(monkeypatch, "yes")
    assert main(["setup", "writer"]) == 0
    out = capsys.readouterr().out
    assert computer.pulled == ["gemma4:e4b-it-qat"]
    assert "about 6.1 GB" in out and "gemma4:26b " in out  # another size to pick
    lines = [ln for ln in out.splitlines() if ln.startswith("pulling")]
    assert len(lines) == 11 and lines[-1] == "pulling 7d5b: 100%"  # 0%, 10%, ... in a file
    assert main(["setup", "writer"]) == 0 and len(computer.pulled) == 1
    assert "already downloaded" in capsys.readouterr().out


def test_writer_progress_stays_on_one_line_of_a_terminal(computer, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    assert main(["setup", "writer", "gemma4:31b", "--yes"]) == 0
    out = capsys.readouterr().out
    assert computer.pulled == ["gemma4:31b"] and out.count("\rpulling") == 101
    assert not any(line.count("pulling") == 1 for line in out.split("\n"))


@pytest.mark.parametrize(
    "error, said",
    [(LLMError("Ollama couldn't download gemma9: pull model manifest: file does not exist"),
      "Ollama has no writer named gemma9"),
     (LLMError("The download kept stopping. Check the internet connection, then try again."),
      "The download kept stopping"),
     (LLMError("Ollama couldn't download gemma9: write C:\\x: no space left on device"),
      "The disk is full")],
)  # fmt: skip
def test_a_writer_download_that_fails_says_why(computer, capsys, monkeypatch, error, said):
    def pull(*args, **kwargs):
        raise error

    monkeypatch.setattr(installer, "pull_model", pull)
    assert main(["setup", "writer", "gemma9", "--yes"]) == 1
    out = capsys.readouterr().out
    assert said in out and "isn't known until" in out and "Traceback" not in out


def test_ctrl_c_cancels_a_writer_download(computer, capsys, monkeypatch):
    noticed = threading.Event()

    def pull(name, on_progress, host=None, cancelled=lambda: False):
        on_progress("pulling 7d5b", 0.25)
        _thread.interrupt_main()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if cancelled():
                noticed.set()
                return
            time.sleep(0.01)

    monkeypatch.setattr(installer, "pull_model", pull)
    assert main(["setup", "writer", "--yes"]) == 1
    assert noticed.is_set()
    assert "it continues where it left off" in capsys.readouterr().out


def test_writer_needs_ollama_and_only_gets_ones_that_run_here(computer, capsys):
    assert main(["setup", "writer", "gemma4:31b-cloud", "--yes"]) == 1
    assert "your text would leave this computer" in capsys.readouterr().out
    computer.running = False
    assert main(["setup", "writer", "--yes"]) == 1
    out = capsys.readouterr().out
    assert "https://ollama.com/download" in out and "steno keys set anthropic" in out
    assert not computer.pulled


def test_a_writer_that_may_not_fit_the_disk_is_a_warning(computer, capsys):
    """Ollama can keep its writers on another disk, which only its own settings say."""
    computer.free_gb = 5.0
    assert main(["setup", "writer", "--yes"]) == 0
    assert "warning: only 5.0 GB is free" in capsys.readouterr().out


# --- from the 2026-12-31 mutation sweep ----------------------------------------------------------
def _marks(capsys) -> dict[str, str]:
    """What ``steno setup`` puts before each thing: ok, MISSING, check, or -. (Not the other
    engines: a checkout has Kokoro, a release doesn't.)"""
    capsys.readouterr()
    main(["setup"])
    lines = capsys.readouterr().out.splitlines()
    return {ln[9:].split("  ")[0].strip(): ln[:9].strip() for ln in lines
            if ln[:9].strip() in ("ok", "MISSING", "check", "-")
            and "Other voice engines" not in ln}  # fmt: skip


def test_each_thing_is_marked_as_ready_missing_or_optional(computer, capsys, monkeypatch):
    assert _marks(capsys) == {
        "Graphics card": "ok", "Voice engine": "MISSING", "Voice data": "MISSING", "Ollama": "ok",
        "Script writer": "MISSING", "Cloud keys": "-", "MP3s and videos": "ok", "Pictures": "-",
        "Disk space": "ok", "Jobs": "-", "Logs": "-"}  # fmt: skip
    _have(computer, "qwen3tts", "imagegen")
    computer.writers, computer.free_gb = ["gemma4:26b"], 12.0  # room, but not much
    marks = _marks(capsys)
    assert marks.pop("Disk space") == "check" and set(marks.values()) == {"ok", "-"}
    assert {k for k, v in marks.items() if v == "-"} == {"Cloud keys", "Jobs", "Logs"}
    computer.free_gb, computer.running = 1.0, False
    marks = _marks(capsys)
    assert {k for k, v in marks.items() if v == "MISSING"} == {
        "Disk space", "Ollama", "Script writer"}  # fmt: skip
    assert "Not needed" not in _status(capsys)[1]["by_id"]["ollama"]["status"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_ANT)  # then Ollama is a choice
    marks = _marks(capsys)
    assert marks["Ollama"] == marks["Script writer"] == marks["Cloud keys"] == "-"
    assert "Not needed" in _status(capsys)[1]["by_id"]["ollama"]["status"]
    monkeypatch.setattr(compute, "runpod_only", lambda: True)
    assert _marks(capsys)["RunPod"] == "MISSING"
    monkeypatch.setenv("RUNPOD_API_KEY", "rpa_" + "x" * 40)
    assert _marks(capsys)["RunPod"] == "ok"


def test_what_isnt_there_yet_isnt_called_a_broken_install(computer, capsys, monkeypatch):
    _, data = _status(capsys)
    assert "Not installed yet" in data["by_id"]["voice_engine"]["status"]
    monkeypatch.setattr(installer, "engine_state", lambda e: "repair")
    _, data = _status(capsys)
    assert data["by_id"]["voice_engine"]["ok"] is False and not data["can_record"]


@pytest.mark.parametrize("there, tool, fix", [
    ([], True, True), ([], False, False), (["Installing the qwen3tts engine"], False, True),
])  # fmt: skip
def test_voice_data_needs_the_installer_tool_only_for_its_engine(computer, capsys, monkeypatch,
                                                                 there, tool, fix):  # fmt: skip
    computer.there |= set(there)
    monkeypatch.setattr(installer, "uv_available", lambda: tool)
    _, data = _status(capsys)
    assert data["by_id"]["voice_data"]["fix"] == ["steno setup install voices"] * fix


def test_the_other_voice_engines_that_are_there_are_named(computer, capsys):
    _have(computer, "qwen3tts", "chatterbox")
    _, data = _status(capsys)
    said = data["by_id"]["other_engines"]["status"]
    assert "Chatterbox" in said and "Qwen" not in said and "--engine" in said
    engines = {e["id"]: e for e in data["engines"]}
    assert engines["chatterbox"]["state"] == "ready" == engines["qwen3tts"]["state"]
    assert engines["qwen3tts"]["model_downloaded"] is True
    assert engines["omnivoice"]["state"] == "missing" and engines["omnivoice"]["name"] not in said


def test_ollama_on_another_computer_is_said_to_be_there(computer, capsys, monkeypatch):
    def status(host):
        monkeypatch.setattr(recommend, "ollama_status", lambda h=None: recommend.OllamaStatus(
            False, host, None, ()))  # fmt: skip
        return _status(capsys)[1]["by_id"]["ollama"]["status"]

    assert "looked at" not in status("http://127.0.0.1:11434")
    assert "(looked at http://192.168.1.20:11434)" in status("http://192.168.1.20:11434")


def test_keys_to_add_are_the_ones_that_arent_there(computer, capsys, monkeypatch):
    def said():
        return _status(capsys)[1]["by_id"]["cloud_keys"]["status"]

    assert "To add one" not in said()  # the commands are under it
    computer.writers = ["gemma4:26b"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_ANT)
    assert "steno keys set NAME (openai, runpod)" in said() and "needed" not in said()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-" + "x" * 40)
    monkeypatch.setenv("RUNPOD_API_KEY", "rpa_" + "x" * 40)
    assert "To add one" not in said()


@pytest.mark.parametrize("can_rent", [True, False])
def test_renting_is_offered_without_a_card_only_if_it_can_be_done(computer, capsys, monkeypatch,
                                                                  can_rent):  # fmt: skip
    from steno_dictation.service import runpod

    monkeypatch.setattr(runpod, "available", lambda: can_rent)
    computer.gpus = ()
    status = _status(capsys)[1]["by_id"]["graphics_card"]["status"]
    assert ("--compute runpod" in status) == can_rent


def test_the_end_says_what_can_be_done_already_and_how(computer, capsys, monkeypatch):
    _have(computer, "qwen3tts")
    main(["setup"])
    assert "steno take SCRIPT --wpm 225" in capsys.readouterr().out
    computer.there.clear()
    main(["setup"])
    assert "can be made already" not in capsys.readouterr().out
    computer.writers = ["gemma4:26b"]
    _have(computer, "qwen3tts")
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_ANT)
    assert main(["setup"]) == 0  # Ollama is the usual writer: nothing to add to a command
    assert "--llm-provider" not in capsys.readouterr().out
    monkeypatch.setattr(compute, "runpod_only", lambda: True)
    monkeypatch.setenv("RUNPOD_API_KEY", "rpa_" + "x" * 40)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert main(["setup"]) == 2
    out = capsys.readouterr().out
    assert "steno make --script SCRIPT --compute runpod" in out and "(--compute runpod)" in out
    assert "One for Claude or ChatGPT is needed" in out


def test_pictures_say_what_drawing_them_takes_and_voices_dont(computer, capsys):
    for part in ("voices", "pictures"):
        assert main(["setup", "install", part, "--yes"]) == 0
        out = capsys.readouterr().out
        assert ("free graphics memory" in out) == (part == "pictures")
        assert ("Z-Image" in out) == (part == "pictures") and "isn't downloaded again" not in out
    assert main(["setup", "install", "pictures", "--again", "--yes"]) == 0
    assert "What's already there isn't downloaded again" in capsys.readouterr().out


def test_card_support_waits_for_a_run_and_needs_room(computer, capsys, monkeypatch):
    from steno_dictation.service.locks import FileLock

    saved = []
    monkeypatch.setattr(installer, "INSTALLED", True)
    monkeypatch.setattr(installer, "local_gpu_sync", lambda: installer.Command(
        "uv", [], {}, Path("."), "Adding graphics card support"))  # fmt: skip
    monkeypatch.setattr(compute, "save_compute", saved.append)
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    monkeypatch.setattr(compute, "runpod_only", lambda: True)
    argv = ["setup", "install", "graphics-card", "--yes"]
    run = FileLock(jobservice.RUN_LOCK)
    run.acquire("a run")
    try:
        assert main(argv) == 1 and computer.commands == []
    finally:
        run.release()
    computer.free_gb = 1.0
    assert main(argv) == 1 and computer.commands == [] and saved == []
    assert "enough disk space" in capsys.readouterr().out
    computer.free_gb = 500.0
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: True)
    assert main(argv) == 0 and computer.commands == []  # it's there
    assert main([*argv, "--again"]) == 0 and len(computer.commands) == 1  # repaired when asked


def test_the_other_writers_are_all_listed_and_a_low_disk_only_if_it_is(computer, capsys):
    computer.free_gb = 20.0  # 18 for the writer, and the 2 that always stay free
    assert main(["setup", "writer", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "warning" not in out
    others = [ln.split()[0] for ln in out.splitlines() if ln.startswith("  gemma")]
    assert others == [n for n, *_ in recommend.GEMMA_TIERS if n != "gemma4:26b"]
    computer.free_gb, computer.writers = 19.9, []
    assert main(["setup", "writer", "--yes"]) == 0
    assert "warning: only 19.9 GB is free" in capsys.readouterr().out


def test_room_is_asked_for_only_what_is_still_to_come(computer, capsys, monkeypatch, tmp_path):
    """Neither all of it again for a repair, nor nothing because a bit of it is there."""
    argv = ["setup", "install", "voices", "--yes"]
    computer.there, computer.free_gb = {VOICES[1]}, 3.0  # the voice data is there
    assert main(argv) == 1 and "about 7 GB is needed" in capsys.readouterr().out
    with monkeypatch.context() as m:
        m.setattr(installer, "engine_state", lambda engine: "repair")
        m.setattr(installer, "engine_ready", lambda engine: False)
        assert main(argv) == 0 and computer.commands == VOICES[:1]
    computer.there, computer.commands[:] = {VOICES[0]}, []
    blobs = tmp_path / "hub" / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "started").write_bytes(b"12345678")
    assert main(argv) == 1 and computer.commands == []
    assert "enough disk space" in capsys.readouterr().out
