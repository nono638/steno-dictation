"""The app's own log, crash hooks, and startup cleanup of what stopped runs leave behind."""

import logging
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import steno_dictation.applog as applog


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """Logs in ``tmp_path``; the root logger, hooks, and crash handlers restored afterwards."""
    root = logging.getLogger()
    theirs = [h for h in root.handlers if getattr(h, "_steno", False)]
    for h in theirs:
        root.removeHandler(h)
    level = root.level
    for chatty in ("httpx", "httpcore"):  # setup quiets them
        monkeypatch.setattr(logging.getLogger(chatty), "level", logging.getLogger(chatty).level)
    monkeypatch.setattr(applog, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(applog, "OUTPUT_DIR", tmp_path / "outputs")  # clean_logs looks here
    monkeypatch.setattr(applog, "_dump_native_crashes", lambda name: None)  # pytest's own stays
    monkeypatch.setattr(applog, "_crash_handlers", [])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    yield tmp_path
    for h in [h for h in root.handlers if getattr(h, "_steno", False)]:
        root.removeHandler(h)
        h.close()
    for h in theirs:
        root.addHandler(h)
    root.setLevel(level)


def _steno_handlers():
    return [h for h in logging.getLogger().handlers if getattr(h, "_steno", False)]


def test_setup_logs_to_a_file_and_installs_hooks(fresh):
    path = applog.setup("gui")
    assert path == fresh / "logs" / "gui.log"
    assert sys.excepthook is applog._excepthook
    assert threading.excepthook is applog._thread_excepthook
    logging.getLogger("steno.test").warning("hello from a test")
    for h in _steno_handlers():
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "started (gui): Steno Dictation Generator " in text and "Python 3.12" in text
    assert "WARNING steno.test: hello from a test" in text


def test_ollama_status_checks_stay_out_of_the_log(fresh):
    """httpx logs every request at INFO: one line per Ollama check, every few seconds."""
    applog.setup()
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx").isEnabledFor(logging.WARNING)


def test_a_problem_shown_to_the_user_is_logged_with_keys_masked(fresh, monkeypatch, caplog):
    key = "sk-ant-api03-" + "A" * 40 + "WXYZ"
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("STENO_KEYS_FILE", str(fresh / "keys.env"))
    (fresh / "keys.env").write_text(f"ANTHROPIC_API_KEY={key}\n", encoding="utf-8")
    with caplog.at_level(logging.INFO, logger="steno"):
        applog.log_problem("Couldn't write the script", "Claude refused the key.",
                           f"Traceback ...\nAuthenticationError: bad key {key}",
                           ("Disk space is low",))  # fmt: skip
    rec = caplog.records[-1]
    text = rec.getMessage()
    assert rec.levelno == logging.WARNING and rec.name == "steno.shown"
    assert text.startswith("Couldn't write the script: Claude refused the key.\n")
    assert "- Disk space is low" in text and "AuthenticationError" in text
    assert key not in text and "WXYZ" in text  # masked, the end kept to tell keys apart


def test_setup_twice_adds_one_handler(fresh):
    applog.setup()
    applog.setup()
    assert len(_steno_handlers()) == 1


def test_setup_in_a_read_only_place_still_runs(fresh, monkeypatch):
    blocked = fresh / "not-a-folder"
    blocked.write_text("a file where the log folder should be", encoding="utf-8")
    monkeypatch.setattr(applog, "LOG_DIR", blocked / "logs")
    assert applog.setup() == blocked / "logs" / "app.log"
    assert _steno_handlers() == []


def _raise(exc):
    try:
        raise exc
    except BaseException as e:  # noqa: BLE001
        return type(e), e, e.__traceback__


def test_unexpected_error_is_logged_and_shown(fresh, caplog):
    seen = []

    def broken(exc):
        raise RuntimeError("the dialog failed too")

    applog.on_crash(broken)
    applog.on_crash(seen.append)
    exc_type, exc, tb = _raise(ValueError("boom"))
    with caplog.at_level(logging.INFO, logger="steno"):
        applog._excepthook(exc_type, exc, tb)
    assert seen == [exc]  # a failing handler doesn't stop the others
    crit = [r for r in caplog.records if r.levelno == logging.CRITICAL]
    assert crit and crit[0].exc_info[1] is exc
    assert any(r.getMessage() == "crash handler failed" for r in caplog.records)


def test_ctrl_c_is_not_a_crash(fresh, monkeypatch, caplog):
    seen, default = [], []
    applog.on_crash(seen.append)
    monkeypatch.setattr(sys, "__excepthook__", lambda *a: default.append(a))
    with caplog.at_level(logging.INFO, logger="steno"):
        applog._excepthook(*_raise(KeyboardInterrupt()))
    assert seen == [] and len(default) == 1
    assert not [r for r in caplog.records if r.levelno == logging.CRITICAL]


def test_thread_errors_are_logged_with_the_threads_name(fresh, caplog):
    exc_type, exc, tb = _raise(OSError("disk"))
    args = SimpleNamespace(exc_type=exc_type, exc_value=exc, exc_traceback=tb,
                           thread=SimpleNamespace(name="sampler"))  # fmt: skip
    with caplog.at_level(logging.INFO, logger="steno"):
        applog._thread_excepthook(args)
    rec = caplog.records[-1]
    assert rec.levelno == logging.ERROR and "sampler" in rec.getMessage()
    assert rec.exc_info[1] is exc


def test_clean_temp_skips_what_is_in_use(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    busy, gone = cache / "tmp" / "busy", cache / "tmp" / "old.wav"
    busy.mkdir(parents=True)
    gone.write_bytes(b"x")
    old = time.time() - 7200
    for p in (busy, gone):
        os.utime(p, (old, old))
    monkeypatch.setattr(applog, "CACHE_DIR", cache)
    monkeypatch.setattr(applog, "OUTPUT_DIR", tmp_path / "no-outputs-yet")

    def locked(path):
        raise PermissionError("in use by another process")

    monkeypatch.setattr(applog.shutil, "rmtree", locked)
    assert applog.clean_temp() == 1
    assert busy.exists() and not gone.exists()


def test_clean_temp_with_nothing_there(tmp_path, monkeypatch):
    monkeypatch.setattr(applog, "CACHE_DIR", tmp_path / "none")
    monkeypatch.setattr(applog, "OUTPUT_DIR", tmp_path / "none")
    assert applog.clean_temp() == 0


def test_clean_temp_matches_only_atomic_write_names(tmp_path, monkeypatch):
    jobs = tmp_path / "out" / "jobs" / "j" / "scripts" / "qa-1"
    jobs.mkdir(parents=True)
    names = {
        ".script.0123abcd.tmp.txt": True,
        ".clip.deadbeef.tmp.flac": True,
        ".notes.tmp": False,  # no 8-hex stamp
        ".script.0123ABCD.tmp": False,  # fileio writes lowercase hex
        "script.0123abcd.tmp": False,  # not hidden
    }
    old = time.time() - 7200
    for name in names:
        (jobs / name).write_text("x", encoding="utf-8")
        os.utime(jobs / name, (old, old))
    monkeypatch.setattr(applog, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(applog, "OUTPUT_DIR", tmp_path / "out")
    assert applog.clean_temp() == 2
    assert {n: not (jobs / n).exists() for n in names} == names


@pytest.mark.parametrize("where", ["logs", "a/b/logs"])
def test_setup_logs_into_an_existing_or_a_new_nested_folder(fresh, monkeypatch, where):
    folder = fresh / where
    if where == "logs":
        folder.mkdir()  # left by an earlier run
    monkeypatch.setattr(applog, "LOG_DIR", folder)
    path = applog.setup("app")
    assert _steno_handlers() and path.is_file()


def test_clean_temp_looks_only_where_the_app_writes(tmp_path, monkeypatch):
    """It runs at every start: the model downloads in the cache are never walked."""
    cache, out = tmp_path / "cache", tmp_path / "out"
    name = ".ref_x1.000.0123abcd.tmp.wav"
    places = {
        cache / "voices" / "v1": True,  # cached reference clips
        out / "practice" / "2026-11-01 attempt": True,  # graded transcripts
        cache / "hf" / "hub" / "models--x": False,  # someone else's files
        cache / "uv": False,
    }
    old = time.time() - 7200
    for folder in places:
        folder.mkdir(parents=True)
        (folder / name).write_text("x", encoding="utf-8")
        os.utime(folder / name, (old, old))
    monkeypatch.setattr(applog, "CACHE_DIR", cache)
    monkeypatch.setattr(applog, "OUTPUT_DIR", out)
    assert applog.clean_temp() == 2
    assert {f: not (f / name).exists() for f in places} == places


def test_clean_temp_removes_only_old_leftovers(tmp_path, monkeypatch):
    """An engine's scratch folder from the last hour may belong to a run going on now."""
    cache, jobs = tmp_path / "cache", tmp_path / "out" / "jobs" / "j"
    (cache / "tmp" / "qwen3tts-old").mkdir(parents=True)
    (cache / "tmp" / "qwen3tts-new").mkdir()
    jobs.mkdir(parents=True)
    stale = jobs / ".script.1a2b3c4d.tmp.txt"
    stale.write_text("half", encoding="utf-8")
    keep = jobs / ".hidden-but-mine.txt"
    keep.write_text("x", encoding="utf-8")
    old = time.time() - 7200
    for p in (cache / "tmp" / "qwen3tts-old", stale, keep):
        os.utime(p, (old, old))
    monkeypatch.setattr(applog, "CACHE_DIR", cache)
    monkeypatch.setattr(applog, "OUTPUT_DIR", tmp_path / "out")
    assert applog.clean_temp() == 2
    assert not (cache / "tmp" / "qwen3tts-old").exists() and not stale.exists()
    assert (cache / "tmp" / "qwen3tts-new").exists() and keep.exists()


# --- keeping logs for 120 days ------------------------------------------------------------------
DAY = 86400


def _aged(path, days: float, text: str = "x\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    then = time.time() - days * DAY
    os.utime(path, (then, then))
    return path


def _date(days_ago: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days_ago * DAY))


def test_clean_logs_deletes_only_old_logs(fresh):
    logs, job = fresh / "logs", fresh / "outputs" / "jobs" / "j"
    gone = [
        _aged(logs / "old.log", 121),
        _aged(logs / "qwen3tts-worker.log.1", 400),
        _aged(job / "logs" / "run-20260101-120000-run1.log", 121),
        _aged(job / "logs" / "job-20260101-120000-run1.yaml", 121),
    ]
    kept = [
        _aged(logs / "recent.log", 119),
        _aged(job / "logs" / "run-20260901-120000-run2.log", 119),
        _aged(job / "logs" / "job-20260901-120000-run2.yaml", 119),
        # not logs, however old: the person's work
        _aged(logs / "install-exit.txt", 400),
        _aged(job / "job.yaml", 400),
        _aged(job / "scripts" / "qa-1" / "writer-log.json", 400),
        _aged(job / "scripts" / "qa-1" / "script.txt", 400),
        _aged(job / "recordings" / "qa" / "report.md", 400),
        _aged(job / "media" / "qa.mp3", 400),
        _aged(fresh / "outputs" / "practice" / "a" / "transcript.log", 400),
    ]
    assert applog.clean_logs() == len(gone)
    assert [p for p in gone if p.exists()] == []
    assert [p for p in kept if not p.exists()] == []


def test_a_log_still_in_use_loses_only_its_old_entries(fresh):
    old_entry = f"{_date(200)},123 INFO steno: first run\nTraceback (most recent call last):\n"
    newer = f"{_date(5)},456 INFO steno: this month\nan undated line stays with its entry\n"
    log = _aged(fresh / "logs" / "app.log", 1, old_entry + newer)
    assert applog.clean_logs() == 0
    assert log.read_text(encoding="utf-8") == newer


def test_setup_log_sections_are_trimmed_the_same_way(fresh):
    old = f"\n{_date(300)} installing qwen3tts\nlots of uv output\n"
    new = f"{_date(1)} installing imagegen\nmore output\n"
    log = _aged(fresh / "logs" / "setup.log", 1, old + "\n" + new)
    applog.clean_logs()
    assert log.read_text(encoding="utf-8") == new


def test_a_log_with_only_old_entries_empties(fresh):
    log = _aged(fresh / "logs" / "app.log", 1, f"{_date(200)} old\n")
    applog.clean_logs()
    assert log.read_text(encoding="utf-8") == ""


def test_a_recent_log_is_not_rewritten_at_every_start(fresh):
    log = _aged(fresh / "logs" / "app.log", 1, f"{_date(100)} recent enough\n")
    before = log.stat().st_mtime_ns
    applog.clean_logs()
    assert log.stat().st_mtime_ns == before


def test_a_log_without_dates_goes_by_its_file_date(fresh):
    log = _aged(fresh / "logs" / "older-worker.log", 1, "no dates in here\n")
    assert applog.clean_logs() == 0
    assert log.read_text(encoding="utf-8") == "no dates in here\n"


def test_a_log_in_use_stays_until_next_time(fresh, monkeypatch):
    busy = _aged(fresh / "logs" / "busy.log", 200)
    free = _aged(fresh / "logs" / "free.log", 200)
    real_unlink = type(busy).unlink

    def unlink(path, *a, **k):
        if path.name == "busy.log":
            raise PermissionError("in use by another process")
        real_unlink(path, *a, **k)

    monkeypatch.setattr(type(busy), "unlink", unlink)
    assert applog.clean_logs() == 1
    assert busy.exists() and not free.exists()


def test_clean_logs_with_nothing_there(fresh):
    assert applog.clean_logs() == 0


def test_setup_cleans_first_and_says_so(fresh):
    _aged(fresh / "logs" / "old.log", 200)
    _aged(fresh / "logs" / "app.log", 1, f"{_date(200)} old entry\n")
    path = applog.setup("app")
    for h in _steno_handlers():
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "old entry" not in text and "removed 1 log files older than 120 days" in text
    assert not (fresh / "logs" / "old.log").exists()


# --- what gets kept ---------------------------------------------------------------------------
def test_an_api_key_never_reaches_the_log_file(fresh):
    key = "sk-ant-api03-" + "A" * 40 + "WXYZ"
    path = applog.setup("app")
    try:
        raise RuntimeError(f"the server refused {key}")
    except RuntimeError:
        logging.getLogger("steno.test").exception("request failed for %s", key)
    for h in _steno_handlers():
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "request failed" in text and "the server refused" in text and "WXYZ" in text
    assert key not in text


def test_an_unexpected_error_also_shows_on_a_terminal(fresh, monkeypatch):
    shown = []
    monkeypatch.setattr(sys, "__excepthook__", lambda *a: shown.append(a[1]))
    exc_type, exc, tb = _raise(ValueError("boom"))
    applog._excepthook(exc_type, exc, tb)
    assert shown == [exc]


def _run_child(code: str, *args, tmp_path):
    import subprocess

    return subprocess.run([sys.executable, "-c", code, *map(str, args)], capture_output=True,
                          text=True, timeout=120, cwd=tmp_path)  # fmt: skip


_NO_CRASH_DIALOG = (
    "import ctypes, sys\nif sys.platform == 'win32': ctypes.windll.kernel32.SetErrorMode(2)\n"
)


def test_a_native_crash_leaves_its_stack_in_a_log(tmp_path):
    """It can't raise an exception, and the installed app has no terminal to print on."""
    code = _NO_CRASH_DIALOG + (
        "import faulthandler\nfrom pathlib import Path\nfrom steno_dictation import applog\n"
        "applog.LOG_DIR = Path(sys.argv[1])\napplog.OUTPUT_DIR = Path(sys.argv[1])\n"
        "applog.setup('tester')\n\ndef in_a_library(): faulthandler._sigsegv()\n\nin_a_library()\n"
    )
    r = _run_child(code, tmp_path / "logs", tmp_path=tmp_path)
    assert r.returncode != 0
    text = (tmp_path / "logs" / "tester-crash.log").read_text(encoding="utf-8")
    assert "in_a_library" in text and " started\n" in text


def test_a_command_that_dies_leaves_its_traceback_in_the_log(tmp_path):
    """What was missing when two `steno take` runs printed nothing: with the terminal's output
    gone, there was no record of them at all."""
    code = (
        "import sys\nfrom pathlib import Path\nfrom steno_dictation import applog, cli\n"
        "applog.LOG_DIR = Path(sys.argv[1])\napplog.OUTPUT_DIR = Path(sys.argv[1])\n"
        "def main(argv): raise ValueError('it broke in the middle')\n"
        "cli.main = main\nsys.exit(cli.entry(['take', 'secret-script.txt', '--wpm', '160']))\n"
    )
    r = _run_child(code, tmp_path / "logs", tmp_path=tmp_path)
    assert r.returncode == 1 and "it broke in the middle" in r.stderr  # the terminal still sees it
    text = (tmp_path / "logs" / "cli.log").read_text(encoding="utf-8")
    assert "started (cli): Steno Dictation Generator" in text
    assert "steno take --wpm\n" in text and "secret-script" not in text  # names, not values
    assert "Memory: " in text  # the hardware, for a command that uses the graphics card
    assert "finished after " in text and "an unexpected error" in text
    assert "ValueError: it broke in the middle" in text and "Traceback" in text


def test_a_command_logs_how_it_ended(fresh, monkeypatch):
    from steno_dictation import cli

    code = cli.entry(["count", "--text", "a private sentence"])
    assert code == 0
    with pytest.raises(SystemExit):
        cli.entry(["no-such-command"])
    for h in _steno_handlers():
        h.flush()
    text = (fresh / "logs" / "cli.log").read_text(encoding="utf-8")
    assert "steno count --text\n" in text and "private" not in text
    assert ": exit code 0" in text and ": exit code 2" in text


def test_a_command_that_refuses_logs_why(fresh, monkeypatch, capsys):
    from steno_dictation import cli

    assert cli.entry(["take", "no_such_passage", "--wpm", "160"]) == 1
    for h in _steno_handlers():
        h.flush()
    text = (fresh / "logs" / "cli.log").read_text(encoding="utf-8")
    assert "WARNING steno.cli: no script file or built-in passage named no_such_passage" in text
    assert "no_such_passage" in capsys.readouterr().err


def test_a_lighter_command_doesnt_read_the_hardware(fresh, monkeypatch):
    from steno_dictation import cli
    from steno_dictation.service import system

    def boom():
        raise AssertionError("not for steno count")

    monkeypatch.setattr(system, "describe_hardware", boom)
    assert cli.entry(["count", "--text", "two words"]) == 0


def test_a_hardware_problem_doesnt_stop_a_command(fresh, monkeypatch):
    from steno_dictation import cli
    from steno_dictation.service import system

    def boom():
        raise RuntimeError("NVML exploded")

    monkeypatch.setattr(system, "describe_hardware", boom)
    monkeypatch.setattr(cli, "main", lambda argv: 0)
    assert cli.entry(["take", "x", "--wpm", "225"]) == 0
    for h in _steno_handlers():
        h.flush()
    assert "NVML exploded" in (fresh / "logs" / "cli.log").read_text(encoding="utf-8")


def test_steno_gui_keeps_its_own_log(fresh, monkeypatch):
    from steno_dictation import cli

    monkeypatch.setattr(cli, "main", lambda argv: 7)
    assert cli.entry(["gui"]) == 7
    assert _steno_handlers() == [] and not (fresh / "logs" / "cli.log").exists()


def test_a_long_commands_progress_is_kept(caplog, capsys):
    from steno_dictation import cli

    with caplog.at_level(logging.INFO, logger="steno.cli"):
        cli._say("pace: 29 utterances")
    assert capsys.readouterr().out == "pace: 29 utterances\n"
    assert caplog.records[-1].getMessage() == "pace: 29 utterances"


@pytest.mark.parametrize("argv, shown", [
    (["generate", "--idea", "a secret plot", "--source=pasted text", "--wpm", "225"],
     "generate --idea --source --wpm"),
    (["keys", "set", "anthropic"], "keys"),
    ([], ""),
])  # fmt: skip
def test_a_commands_values_stay_out_of_the_log(argv, shown):
    from steno_dictation import cli

    assert cli._command_for_log(argv) == shown


@pytest.mark.parametrize("code, text", [
    (0, "exit code 0"),
    (3, "exit code 3"),
    (None, "no exit code"),
    (-1, "exit code 0XFFFFFFFF: a crash"),
    (3221225477, "exit code 0XC0000005: access violation"),
    (-1073741819, "exit code 0XC0000005: access violation"),
    (3221226505, "exit code 0XC0000409: stack buffer overrun"),
    (0xC000001D, "exit code 0XC000001D: illegal instruction"),
    (0xC0000017, "exit code 0XC0000017: out of memory"),
    (0xC00000FD, "exit code 0XC00000FD: stack overflow"),
    (0xC0000135, "exit code 0XC0000135: a DLL is missing"),
    (0xC0000142, "exit code 0XC0000142: a DLL failed to start"),
    (0xC000013A, "exit code 0XC000013A: stopped with Ctrl+C"),
])  # fmt: skip
def test_exit_codes_in_words(code, text):
    from steno_dictation._procs import exit_text

    assert exit_text(code) == text


# --- a run's own log --------------------------------------------------------------------------
@pytest.mark.parametrize("kind, data, line", [
    ("log", {"text": "pace: 29 utterances"}, "pace: 29 utterances"),
    ("phase", {"name": "tts", "items": 3}, "--- tts: 3 to do"),
    ("item", {"phase": "tts", "label": "qa-225", "index": 0, "total": 3}, "tts: qa-225 (1 of 3)"),
    ("engine", {"name": "qwen3tts"}, "engine: qwen3tts"),
    ("llm", {"provider": "ollama", "model": "gemma4:31b"}, "script writer: ollama, gemma4:31b"),
    ("progress", {"fraction": 0.5}, None),  # many a second
    ("done", {"out_dir": "x"}, None),
])  # fmt: skip
def test_what_a_run_log_keeps(kind, data, line):
    from steno_dictation.service.runner import _log_line

    assert _log_line(kind, data) == line


def test_logging_reaches_a_run_log(fresh):
    import io

    stream = io.StringIO()
    applog.log_to_stream(stream)
    root = logging.getLogger()
    handler = root.handlers[-1]
    try:
        logging.getLogger("steno.engine").info("up to 4 lines at a time")
    finally:
        root.removeHandler(handler)
    assert stream.getvalue() == "INFO steno.engine: up to 4 lines at a time\n"


def test_a_log_that_cant_roll_over_keeps_every_line_and_its_old_copies(tmp_path):
    """Another process holding the log (a second launch, antivirus) used to lose lines and delete
    the oldest copy on every attempt: found by experiment in the 2026-11-07 audit."""
    import logging

    from steno_dictation import applog

    path = tmp_path / "app.log"
    (tmp_path / "app.log.1").write_text("copy one\n", encoding="utf-8")
    (tmp_path / "app.log.2").write_text("copy two\n", encoding="utf-8")
    handler = applog._SharedLogHandler(path, maxBytes=200, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    held = open(path, "a", encoding="utf-8")  # noqa: SIM115
    try:
        for i in range(50):
            handler.emit(logging.makeLogRecord({"msg": f"line {i:02d} " + "x" * 20}))
        text = path.read_text(encoding="utf-8")
        assert all(f"line {i:02d}" in text for i in range(50))
        assert (tmp_path / "app.log.1").read_text(encoding="utf-8") == "copy one\n"
        assert (tmp_path / "app.log.2").read_text(encoding="utf-8") == "copy two\n"
    finally:
        held.close()
    handler.emit(logging.makeLogRecord({"msg": "free again"}))  # now it can roll over
    handler.emit(logging.makeLogRecord({"msg": "after"}))
    handler.close()
    assert "line 49" in (tmp_path / "app.log.1").read_text(encoding="utf-8")
    assert "after" in path.read_text(encoding="utf-8")
    assert (tmp_path / "app.log.2").read_text(encoding="utf-8") == "copy one\n"


def test_a_session_that_didnt_close_normally_is_noted(tmp_path, monkeypatch, caplog):
    from steno_dictation import applog

    monkeypatch.setattr(applog, "LOG_DIR", tmp_path)
    with caplog.at_level("INFO", logger="steno"):
        applog.note_start()
        assert "didn't close normally" not in caplog.text  # the first start
        applog.note_closed()
        assert "closed normally" in caplog.text
        applog.note_start()
        assert "didn't close normally" not in caplog.text  # the last one closed
        applog.note_start()  # no note_closed: force-quit, or Windows ended it
        assert "didn't close normally" in caplog.text
    assert not list(tmp_path.glob("*.log*"))  # the mark isn't a log


def test_a_log_folder_that_cant_be_written_doesnt_stop_a_start_or_a_close(tmp_path, monkeypatch):
    from steno_dictation import applog

    (tmp_path / "logs").write_text("a file where the log folder should be", encoding="utf-8")
    monkeypatch.setattr(applog, "LOG_DIR", tmp_path / "logs")
    applog.note_start()
    applog.note_closed()
    assert (tmp_path / "logs").is_file()


def test_a_frozen_program_leaves_every_threads_stack(tmp_path):
    """The real thing, in a child process: the watch runs out, and the stack is in the crash log."""
    import subprocess
    import sys

    log = tmp_path / "app-crash.log"
    code = (
        "import time\nfrom steno_dictation import applog\n"
        f"applog._crash_file = open({str(log)!r}, 'a', encoding='utf-8')\n"
        "applog.HANG_S = 0.3\n"
        "def stuck_in_here():\n    applog.watch_for_hangs()\n    time.sleep(2)\n"
        "stuck_in_here()\napplog.stop_watching_for_hangs()\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "stuck_in_here" in log.read_text(encoding="utf-8")


def test_no_crash_log_means_no_hang_watch(monkeypatch):
    import faulthandler

    from steno_dictation import applog

    monkeypatch.setattr(applog, "_crash_file", None)
    monkeypatch.setattr(faulthandler, "dump_traceback_later",
                        lambda *a, **k: pytest.fail("nowhere to write it"))  # fmt: skip
    applog.watch_for_hangs()


def test_the_launcher_records_a_failure_to_start_and_says_so(tmp_path):
    """Without a console, Python would exit with nothing on screen and nothing in any log. A real
    child process with Qt made unimportable, as a quarantined DLL would."""
    import subprocess
    import sys

    code = (
        "import sys\nfrom pathlib import Path\n"
        "sys.modules['PySide6'] = None\n"
        "from steno_dictation import launch\n"
        f"launch.LOG_DIR = Path({str(tmp_path)!r})\n"
        "shown = []\nlaunch._show = shown.append\n"
        "code = launch.main(['steno-gui'])\n"
        "print(code, shown[0])\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                       encoding="utf-8")  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("1 Steno Dictation Generator couldn't start")
    assert "startup-crash.log" in r.stdout and "Setup again" in r.stdout
    log = (tmp_path / "startup-crash.log").read_text(encoding="utf-8")
    assert "couldn't start" in log and "PySide6" in log


def test_the_launcher_still_says_so_when_the_log_cant_be_written(tmp_path, monkeypatch):
    from steno_dictation import launch

    (tmp_path / "blocked").write_text("a file, not a folder", encoding="utf-8")
    monkeypatch.setattr(launch, "LOG_DIR", tmp_path / "blocked")
    assert launch._record("boom") is None


def test_the_launcher_runs_the_app_when_nothing_is_wrong(monkeypatch):
    import steno_dictation.gui.app as app_mod
    from steno_dictation import launch

    monkeypatch.setattr(app_mod, "main", lambda argv: 5 if argv == ["x"] else 6)
    assert launch.main(["x"]) == 5


def test_starting_the_launcher_the_way_the_shortcuts_do_runs_it(tmp_path):
    """`python -m steno_dictation.launch`: if the module's last lines didn't call main, every
    shortcut would quietly do nothing. No message box here: with no Windows API to call, it says
    so on stderr, as on other systems."""
    import subprocess
    import sys

    code = (
        "import ctypes, runpy, sys, types\nfrom pathlib import Path\n"
        "sys.modules['PySide6'] = None\n"
        "ctypes.windll = types.SimpleNamespace()\n"
        "from steno_dictation import _paths\n"
        f"_paths.LOG_DIR = Path({str(tmp_path / 'a' / 'b')!r})\n"
        "try:\n"
        "    runpy.run_module('steno_dictation.launch', run_name='__main__')\n"
        "except SystemExit as e:\n"
        "    print('exit', e.code)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                       encoding="utf-8")  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert "exit 1" in r.stdout and "couldn't start" in r.stderr
    assert "PySide6" in (tmp_path / "a" / "b" / "startup-crash.log").read_text(encoding="utf-8")


def test_a_second_failure_to_start_adds_to_the_log(tmp_path, monkeypatch):
    from steno_dictation import launch

    monkeypatch.setattr(launch, "LOG_DIR", tmp_path / "new" / "folder")
    assert launch._record("first") == tmp_path / "new" / "folder" / "startup-crash.log"
    path = launch._record("second")
    text = path.read_text(encoding="utf-8")
    assert "first" in text and "second" in text
