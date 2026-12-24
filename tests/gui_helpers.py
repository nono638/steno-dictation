"""Shared GUI test helpers (moved out of test_gui.py, 2026-12-17). ``isolated`` is autouse
only where it's imported: ``from gui_helpers import isolated`` in a GUI test file."""

import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from steno_dictation.service import JobService  # noqa: E402
from steno_dictation.service.recommend import OllamaStatus  # noqa: E402
from steno_dictation.service.system import GpuInfo, Hardware  # noqa: E402

# What the window's startup check "finds" (never this computer's own card): an ordinary
# 24 GB card. Tests that need another computer patch probe_hardware or set state.system.hw.
TEST_HARDWARE = Hardware("Windows", "Test CPU", 8, 16, 32.0,
                         (GpuInfo(0, "NVIDIA GeForce RTX 4090", 24.0, "591.44", 8.9),))  # fmt: skip


FAKE = Path(__file__).with_name("fake_runner.py")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real keys file, layout file, Ollama, or output folder; dialogs answered."""
    import steno_dictation.gui.state as state_mod
    import steno_dictation.layout as layout_mod
    import steno_dictation.service.recommend as rec

    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    monkeypatch.setenv("STENO_GUI_SETTINGS", str(tmp_path / "gui.ini"))
    monkeypatch.setattr(state_mod, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(layout_mod, "OUTPUT_DIR", tmp_path / "outputs")  # practice/ (grades)
    monkeypatch.setattr(rec, "ollama_status", lambda host=None: OllamaStatus(
        False, "http://127.0.0.1:11434", error="not running (test)"))  # fmt: skip
    import steno_dictation.service.system as system_mod

    monkeypatch.setattr(system_mod, "probe_hardware", lambda: TEST_HARDWARE)  # no real NVML
    import steno_dictation.service.preflight as pf

    monkeypatch.setattr(pf, "check", lambda *a, **k: pf.Preflight())  # runs here are fake
    from steno_dictation.service import updates

    monkeypatch.setattr(updates, "check", lambda: updates.Update("1.0", "1.0", ""))  # no GitHub
    # Modal dialogs would block an offscreen test forever: answer Discard (or Yes).
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QMessageBox

    sb = QMessageBox.StandardButton

    def answer(parent, title, text, buttons=sb.Yes | sb.No, *a, **k):
        return sb.Discard if buttons & sb.Discard else sb.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: sb.Ok)
    # An ordinary 1080p screen: the offscreen one is 800x800, too small for the window.
    import steno_dictation.gui.app as app_mod

    monkeypatch.setattr(app_mod, "available_area", lambda widget: QRect(0, 0, 1920, 1040))
    import steno_dictation.gui.pages.results as results_mod

    monkeypatch.setattr(results_mod, "no_speakers", lambda: False)  # not this computer's own
    # The window's startup clean-up (applog.clean_temp) looks here, not in the real folders.
    import steno_dictation.applog as applog

    monkeypatch.setattr(applog, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(applog, "OUTPUT_DIR", tmp_path / "outputs")
    yield
    # Delete the windows this test closed (the app turns automatic gc off, and deleteLater
    # needs the event loop): otherwise every later theme change restyles them all, and each
    # test gets slower than the one before.
    import gc

    from PySide6.QtCore import QCoreApplication, QEvent

    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def fake_service(mode: str, tmp_path: Path) -> JobService:
    pid = tmp_path / "gc.pid"
    return JobService(lambda *a: [sys.executable, str(FAKE), mode, str(pid)],
                      run_lock=tmp_path / "run.lock")  # fmt: skip


def make_window(qtbot, tmp_path, mode="done", restore=False):
    from steno_dictation.gui.app import MainWindow
    from steno_dictation.gui.state import AppState
    from steno_dictation.gui.theme import THEME

    THEME.apply("light")
    state = AppState(fake_service(mode, tmp_path))
    win = MainWindow(state, restore=restore)
    qtbot.addWidget(win)
    win.state.set(("idea",), "a warehouse fire")
    win.state.validate()
    return win


def _draft(win, name="qa-1", text="Q. Hello?\nA. Hi.\n"):
    d = win.state.output_dir() / "scripts" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "script.txt").write_text(text, encoding="utf-8")
    (d / "script.json").write_text(json.dumps({"caption": "State v. Doe", "temperature": 0.6,
                                               "llm": "ollama:gemma4:26b"}))  # fmt: skip
    win.state.scripts_changed.emit()
    return d


def _fake_recording(tmp_path, job="graded-job", name="r1"):
    """A finished recording as the Library sees it: WAV, answer key, result.json."""
    folder = tmp_path / "outputs" / "jobs" / job / "recordings" / name
    (folder / "details").mkdir(parents=True)
    (folder / f"{name}.wav").write_bytes(b"")
    key = "Q. Where were you on the night of the fire?\nA. I was at home with my sister.\n"
    (folder / f"{name} answer key.txt").write_text(key, encoding="utf-8")
    (folder / "details" / "result.json").write_text(json.dumps(
        {"target_wpm": 200, "nominal_wpm": 200, "method": "syllabic", "words": 20,
         "duration_s": 6}), encoding="utf-8")  # fmt: skip
    return folder


def _opened_urls(monkeypatch) -> list[Path]:
    """Files and folders the app asks Windows to open (nothing really opens)."""
    from PySide6.QtGui import QDesktopServices

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        lambda url: opened.append(Path(url.toLocalFile()) if url.isLocalFile()
                                                  else url.toString()))  # fmt: skip
    return opened


def _setup_page(qtbot, tmp_path, monkeypatch):
    """The Set up page with the engines missing and nothing probed or installed for real."""
    import steno_dictation.gui.pages.setup as setup_mod
    import steno_dictation.imagegen as imagegen
    import steno_dictation.service.recommend as rec
    from steno_dictation.service import installer

    monkeypatch.setattr(setup_mod, "LOG_DIR", tmp_path / "logs")  # setup.log
    installed = {"qwen3tts": False}
    monkeypatch.setattr(rec, "engine_installed", lambda spec: installed.get(spec.id, False))
    monkeypatch.setattr(installer, "uv_available", lambda: True)
    monkeypatch.setattr(installer, "model_downloaded", lambda engine: False)
    monkeypatch.setattr(imagegen, "availability", lambda: (False, "not installed"))
    win = make_window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: not win.state.system.busy, timeout=20000)  # the startup probe
    monkeypatch.setattr(win.state.system, "refresh", lambda: None)
    page = win.pages["setup"]
    page.refresh()
    return win, page, installed


def _saved_attempts(n=3, html=True):
    """``n`` graded results saved a day apart (perfect, one error, perfect, ...); the first is
    tagged Serious with a feeling of 7."""
    from datetime import datetime, timedelta

    from steno_dictation.grading import history, view
    from steno_dictation.grading.grade import grade

    rec = history.Recording("200wpm Q&A Fire Drill", wpm=200, category="qa", words=20)
    rows = []
    for i in range(n):
        text = "I saw a red car." if i % 2 else "I saw the red car."
        g = grade("I saw the red car.", text, words=rec.words)
        rows.append(history.save(
            g, text, rec, view.html_page(g, rec.title) if html else "",
            datetime(2026, 10, 1, 9, 0) + timedelta(days=i),
            tags=["Serious"] if i == 0 else (), feeling=7 if i == 0 else None))  # fmt: skip
    return rows


def _problem_titles(win) -> list[str]:
    """Titles of the problem dialogs the window shows; closes them."""
    from steno_dictation.gui.problems import ProblemDialog

    dialogs = [d for d in win.findChildren(ProblemDialog) if d.isVisible()]  # closed: deleted later
    titles = [d.windowTitle() for d in dialogs]
    for d in dialogs:
        d.close()
    return titles


def _answer_questions(monkeypatch, *answers) -> list[str]:
    """QMessageBox.question answers ``answers`` in turn (then Yes); returns the titles asked."""
    from PySide6.QtWidgets import QMessageBox

    asked, queue = [], list(answers)

    def answer(parent, title, text, *a, **k):
        asked.append(title)
        return queue.pop(0) if queue else QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    return asked


def _job_file(win, path: Path, name: str) -> Path:
    import yaml

    data = {**yaml.safe_load(win.state.job_yaml()), "name": name}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


# --- shared by the page files (from test_gui_pages.py) ---


def _progress(qtbot, tmp_path):
    from steno_dictation.gui.pages.progress import ProgressPage

    page = ProgressPage(_state(tmp_path))
    qtbot.addWidget(page)
    return page


def _save(when, text="I saw the red car.", wpm=200, category="qa", tags=(), note="",
          key="I saw the red car."):  # fmt: skip
    """One saved grade of ``text`` against ``key`` (20 words: each error is 5%)."""
    from steno_dictation.grading import history
    from steno_dictation.grading.grade import grade

    rec = history.Recording(f"{wpm}wpm {category} take", wpm=wpm, category=category, words=20)
    return history.save(grade(key, text, words=rec.words), text, rec, "", when, tags=tags,
                        note=note)  # fmt: skip


def _script(folder: Path, text="Q. Hello?\nA. Hi.\n") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.txt").write_text(text, encoding="utf-8")
    return folder / "script.txt"


def _state(tmp_path):
    from steno_dictation.gui.state import AppState
    from steno_dictation.gui.theme import THEME

    THEME.apply("light")
    return AppState(fake_service("done", tmp_path))
