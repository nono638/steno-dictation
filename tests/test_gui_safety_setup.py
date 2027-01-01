"""Fast clicks, and clicks at the wrong moment, on Set up, Settings, and Rent a GPU (2026-12-31).
Nothing is installed, downloaded, or rented: installs are small Python programs, Ollama is a
stand-in, and RunPod's answers are made up. Fixtures: gui_helpers."""

import http.server
import json
import os
import shutil
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from gui_helpers import (  # noqa: F401
    _opened_urls,
    _problem_titles,
    _setup_page,
    isolated,
    make_window,
)
from steno_dictation.service import installer, runpod
from steno_dictation.service.recommend import OllamaStatus

LEFT = Qt.MouseButton.LeftButton
OK = runpod.Account(12.5, 0.0, 0)
SLEEP = "import time; print('downloading', flush=True); time.sleep(60)"


def _show(qtbot, win, page_id):
    win.resize(1500, 1000)
    win.show()
    win.navigate(page_id)
    qtbot.waitUntil(lambda: win.pages[page_id].isVisible(), timeout=5000)
    QCoreApplication.processEvents()


def _window(qtbot, tmp_path, page_id):
    win = make_window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: not win.state.system.busy, timeout=20000)
    _show(qtbot, win, page_id)
    qtbot.waitUntil(lambda: not win.state.system.busy, timeout=20000)
    return win, win.pages[page_id]


@pytest.fixture
def setup_page(qtbot, tmp_path, monkeypatch):
    """The Set up page on screen, Ollama running; what an install runs is ``page.install``."""
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    win.state.system.ollama = OllamaStatus(True, "http://127.0.0.1:9", version="0.12.0")
    page.install = {"code": SLEEP}

    def sync(engine):
        extra = {k: v for k, v in page.install.items() if k != "code"}
        return installer.Command(sys.executable, ["-c", page.install["code"]], dict(os.environ),
                                 tmp_path, f"Installing {engine}", **extra)  # fmt: skip

    monkeypatch.setattr(installer, "engine_sync", sync)
    _show(qtbot, win, "setup")
    page.refresh()
    yield page
    page.stop_downloads()


def _pull_until_cancelled(monkeypatch):
    """A writer's download that goes on until it's cancelled, reporting all the time."""
    running = []

    def pull(name, on_progress, host=None, cancelled=lambda: False):
        running.append(name)
        while not cancelled():
            on_progress("downloading", 0.25)
        running.remove(name)

    monkeypatch.setattr(installer, "pull_model", pull)
    return running


# --- Set up -----------------------------------------------------------------------------------
def test_check_again_looks_at_the_computer_again(qtbot, tmp_path, monkeypatch):
    """It only showed the last answer again: Ollama, started meanwhile, stayed "not running"."""
    import steno_dictation.service.recommend as rec

    win, page = _window(qtbot, tmp_path, "setup")
    row = page.rows["ollama"]
    assert "Not running" in row.status.text()
    monkeypatch.setattr(rec, "ollama_status",
                        lambda host=None: OllamaStatus(True, "x", version="0.12"))  # fmt: skip
    QTest.mouseClick(page.refresh_btn, LEFT)
    qtbot.waitUntil(lambda: row.status.text() == "Running (version 0.12).", timeout=20000)
    qtbot.waitUntil(lambda: page.refresh_btn.isEnabled(), timeout=5000)


def test_after_a_download_no_button_says_cancel_and_downloads(qtbot, setup_page, monkeypatch):
    page, pulls = setup_page, []
    monkeypatch.setattr(installer, "pull_model", lambda name, *a, **k: pulls.append(name))
    row = page.rows["writer"]
    QTest.mouseClick(row.action, LEFT)
    qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    assert len(pulls) == 1
    assert row.status.text() == "Checking…" and not row.action.isVisible()
    page.refresh()  # the answer, whatever it is
    assert row.action.isVisible() and row.action.text() == "Download"


def test_closing_stops_both_kinds_of_download_for_good(qtbot, setup_page, monkeypatch):
    """The download's thread went on reporting while the window was taken down: 10 of 75 closes
    crashed (0xC0000005)."""
    page, running = setup_page, _pull_until_cancelled(monkeypatch)
    assert not page.downloading()
    voices, writer = page.rows["voices"], page.rows["writer"]
    QTest.mouseClick(voices.action, LEFT)
    QTest.mouseClick(writer.action, LEFT)
    qtbot.waitUntil(lambda: voices.status.text() == "downloading" and "25%" in writer.status.text(),
                    timeout=20000)  # fmt: skip
    proc, pull, asked = page._proc, page._pull, []
    assert page.downloading()
    monkeypatch.setattr(page.state.system, "refresh", lambda: asked.append(1))
    page.stop_downloads()
    assert proc.state() == proc.ProcessState.NotRunning
    assert not pull.thread.is_alive() and not running and not asked  # no new thread either
    said = []
    pull.progress.connect(lambda *a: said.append(a))
    pull.finished.connect(lambda *a: said.append(a))
    pull.say("downloading", 0.5)
    pull.end()
    QCoreApplication.processEvents()
    assert said == [] and not page.downloading()
    # closing was called off after all: both can be started again
    for row in (voices, writer):
        assert "Cancelled before" in row.status.text() and row.action.text() == "Try again"
        assert row.action.isEnabled() and not row.busy
    page.stop_downloads()  # nothing to stop


def test_closing_doesnt_wait_for_a_download_that_wont_stop(qtbot, setup_page, monkeypatch):
    from steno_dictation.gui.pages import setup

    page, go = setup_page, threading.Event()
    monkeypatch.setattr(setup, "STOP_WAIT_S", 0.05)

    def stuck(name, on_progress, host=None, cancelled=lambda: False):
        go.wait(60)
        on_progress("too late", 0.9)

    monkeypatch.setattr(installer, "pull_model", stuck)
    row = page.rows["writer"]
    QTest.mouseClick(row.action, LEFT)
    pull = page._pull
    page.stop_downloads()
    assert pull.thread.is_alive() and not page.downloading()
    running = _pull_until_cancelled(monkeypatch)
    QTest.mouseClick(row.action, LEFT)  # a new one, while the old thread is still there
    qtbot.waitUntil(lambda: "25%" in row.status.text(), timeout=5000)
    go.set()
    pull.thread.join(5)
    QCoreApplication.processEvents()
    assert running and page.downloading() and "too late" not in row.status.text()


def test_a_marker_that_cant_be_saved_doesnt_leave_the_row_busy(qtbot, setup_page, tmp_path):
    """The bar moved for good and Cancel did nothing, until the app was started again."""
    page, row = setup_page, setup_page.rows["voices"]
    (tmp_path / "blocked").write_text("a file where a folder should be", encoding="utf-8")
    page.install = {"code": "print('ok')", "done": tmp_path / "blocked" / "env" / ".steno-ok"}
    QTest.mouseClick(row.action, LEFT)
    qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    assert not row.busy and row.bar.isHidden() and row.action.text() == "Try again"
    assert "couldn't make a note of that" in row.status.text()


def test_an_install_that_cant_begin_says_why(qtbot, setup_page, tmp_path):
    page, row = setup_page, setup_page.rows["voices"]
    page.install = {"code": SLEEP, "unfinished": tmp_path / "no such folder" / "mark"}
    QTest.mouseClick(row.action, LEFT)
    assert not page.downloading() and row.action.isEnabled()
    assert "It couldn't start." in row.status.text() and row.action.text() == "Try again"


@pytest.mark.parametrize("meanwhile", ["nothing", "cancel", "close"])
def test_an_old_environment_is_cleared_off_the_windows_thread(qtbot, setup_page, tmp_path,
                                                              monkeypatch, meanwhile):  # fmt: skip
    page, row = setup_page, setup_page.rows["voices"]
    go, cleared = threading.Event(), []

    def set_aside(env):
        go.wait(20)
        cleared.append(threading.current_thread() is threading.main_thread())

    monkeypatch.setattr(installer, "_set_aside", set_aside)
    page.install = {"code": "import pathlib; pathlib.Path('ran').touch()",
                    "fresh": tmp_path / "env"}  # fmt: skip
    QTest.mouseClick(row.action, LEFT)
    assert page.downloading() and row.action.text() == "Cancel" and not cleared
    if meanwhile == "cancel":
        QTest.mouseClick(row.action, LEFT)
        assert row.status.text() == "Cancelling…"
    elif meanwhile == "close":
        page.stop_downloads()
        assert not page.downloading()
    go.set()
    qtbot.waitUntil(lambda: bool(cleared) and page._proc is None, timeout=20000)
    QTest.qWait(50)
    assert cleared == [False] and not row.busy
    assert (tmp_path / "ran").exists() == (meanwhile == "nothing")


# --- a writer's download from an Ollama that goes quiet ---------------------------------------
@pytest.fixture
def quiet_ollama(monkeypatch):
    """Ollama that sends one line of progress and then nothing; ``hung_up`` once the app has
    closed the connection."""
    hung_up = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 (http.server naming)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            line = {"status": "pulling abc", "total": 100, "completed": 25}
            self.wfile.write(json.dumps(line).encode() + b"\n")
            self.wfile.flush()
            self.connection.settimeout(60)
            try:
                gone = self.rfile.read(1) == b""
            except TimeoutError:
                gone = False
            except OSError:
                gone = True
            if gone:
                hung_up.set()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{server.server_port}")
    yield hung_up
    server.shutdown()
    server.server_close()


def test_cancel_stops_a_download_that_has_gone_quiet(qtbot, setup_page, quiet_ollama):
    """It waited for Ollama's next line, up to five minutes, and said nothing."""
    page, row = setup_page, setup_page.rows["writer"]
    QTest.mouseClick(row.action, LEFT)
    qtbot.waitUntil(lambda: "25%" in row.status.text(), timeout=20000)
    QTest.mouseClick(row.action, LEFT)
    assert row.status.text() == "Cancelling…"
    qtbot.waitUntil(lambda: page._pull is None, timeout=10000)
    assert "Cancelled before it finished" in row.status.text()
    assert quiet_ollama.wait(10)  # that's what makes Ollama stop


# --- moving the jobs, and their folder ----------------------------------------------------------
def test_the_jobs_arent_moved_during_a_download(qtbot, tmp_path, setup_page, monkeypatch):
    """The app closes after a move, which ended the download without a word."""
    from steno_dictation import jobsfolder

    monkeypatch.setattr(jobsfolder, "problem", lambda *a: "never moved by this test")
    page, settings = setup_page, setup_page.window().pages["settings"]
    QTest.mouseClick(page.rows["voices"].action, LEFT)
    assert not settings.start_move(tmp_path / "new")
    assert "still installing or downloading" in settings.move_status.text()
    assert settings._moving is None and not page.state.locked


def test_only_scripts_still_open_are_saved_before_a_move(qtbot, tmp_path, monkeypatch):
    """A Compare panel closed while the question was open: its viewer is gone."""
    win = make_window(qtbot, tmp_path)
    saved = []
    kept = SimpleNamespace(modified=True, save=lambda: saved.append("kept") or True)
    gone = SimpleNamespace(modified=True, save=lambda: saved.append("gone") or True)
    open_now = [kept, gone]
    monkeypatch.setattr(win, "viewers", lambda: list(open_now))

    def question(*args, **kwargs):
        open_now[:] = [kept]
        return QMessageBox.StandardButton.Save

    monkeypatch.setattr(QMessageBox, "question", question)
    assert win.pages["settings"]._keep_script_edits() and saved == ["kept"]
    open_now.clear()  # nothing to ask about when the window closes


@pytest.fixture
def cut_short(tmp_path, monkeypatch):
    """(old folder, new folder, move): a first move ended partway, as when the power goes."""
    from steno_dictation import _paths, jobsfolder

    monkeypatch.setattr(_paths, "JOBS_FOLDER_FILE", tmp_path / "data" / "jobs-folder.txt")
    monkeypatch.setattr(jobsfolder, "RUN_LOCK", tmp_path / "move.lock")
    old, new = tmp_path / "old", tmp_path / "new"
    for name in ("a", "b", "c"):
        (old / "jobs" / name).mkdir(parents=True)
        (old / "jobs" / name / "job.yaml").write_text(f"name: {name}\n", encoding="utf-8")
    real, copies = shutil.copy2, []

    def copy2(src, dst):
        copies.append(src)
        if len(copies) == 3:
            Path(dst).write_bytes(b"na")  # half of it
            raise KeyboardInterrupt
        return real(src, dst)

    with monkeypatch.context() as m:
        m.setattr(shutil, "copy2", copy2)
        m.setattr(jobsfolder, "_remove_copy", lambda *a: None)  # the program was gone by then
        with pytest.raises(KeyboardInterrupt):
            jobsfolder.move_jobs(old, new)
    assert (new / "jobs" / "b" / "job.yaml").is_file() and not (new / "jobs/c/job.yaml").exists()
    return old, new, jobsfolder


def _files(folder):
    return {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8")
            for p in folder.rglob("*") if p.is_file()}  # fmt: skip


def test_a_move_after_one_that_was_cut_short(cut_short):
    """Its half copy "already has files in it", so the jobs could never go there."""
    old, new, jobsfolder = cut_short
    before = _files(old)
    assert jobsfolder.problem(old, new) is None
    moved = jobsfolder.move_jobs(old, new)
    assert _files(new) == before and not old.exists()  # its own marks are gone too
    assert moved.files == 3 and moved.set_aside is None
    assert sorted(p.name for p in new.parent.iterdir() if p.name.startswith("new")) == ["new"]


def test_what_isnt_a_plain_copy_there_is_kept(cut_short):
    old, new, jobsfolder = cut_short
    (new / "jobs" / "a" / "job.yaml").write_text("name: a\nidea: edited here\n", encoding="utf-8")
    (new / "my notes.txt").write_text("mine", encoding="utf-8")
    shutil.rmtree(old / "jobs" / "b")  # deleted since: this may be the only copy
    before = _files(old)
    moved = jobsfolder.move_jobs(old, new)
    assert _files(new) == before and not old.exists()
    assert moved.set_aside == new.with_name("new (unfinished move)")
    assert _files(moved.set_aside) == {"jobs/a/job.yaml": "name: a\nidea: edited here\n",
                                       "jobs/b/job.yaml": "name: b\n",
                                       "my notes.txt": "mine"}  # fmt: skip


def test_a_folder_without_our_mark_is_still_refused(cut_short):
    from steno_dictation.errors import UserError

    old, new, jobsfolder = cut_short
    (new / jobsfolder.MOVING).unlink()
    before = _files(new)
    with pytest.raises(UserError, match="already has files"):
        jobsfolder.move_jobs(old, new)
    assert _files(new) == before and len(_files(old)) == 3


def test_opening_a_jobs_folder_whose_drive_is_gone_says_so(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.state as state_mod

    opened = _opened_urls(monkeypatch)
    win, page = _window(qtbot, tmp_path, "settings")
    (tmp_path / "not a folder").write_text("", encoding="utf-8")
    monkeypatch.setattr(state_mod, "OUTPUT_DIR", tmp_path / "not a folder")
    buttons = [b for b in page.findChildren(QPushButton) if b.text() == "Open the folder"]
    assert len(buttons) == 2
    for b in buttons:
        b.click()
        assert _problem_titles(win) == ["Can't open the jobs folder"]
    assert opened == []


# --- Rent a GPU -----------------------------------------------------------------------------
@pytest.fixture
def rented(qtbot, tmp_path, monkeypatch):
    """The Rent a GPU card on screen, connected, and what RunPod is asked: ``asked`` holds, for
    each question, what to call with the answer."""
    import steno_dictation.credentials as credentials
    from steno_dictation.gui import runpod_card

    asked = []
    monkeypatch.setattr(runpod_card, "run_in_background", lambda fn, done: asked.append(done))
    monkeypatch.setattr(credentials, "store_key", lambda *a: None)
    win, page = _window(qtbot, tmp_path, "runpod")
    monkeypatch.setattr(win.state.system, "refresh", lambda: None)
    win.state.system.keys = {"runpod": True}
    page.rented._show()
    return win, page.rented, asked


def _in_the_dialog(do):
    QTimer.singleShot(0, lambda: do(QApplication.activeModalWidget()))


def test_enter_checks_the_runpod_key(qtbot, rented, monkeypatch):
    """It opened runpod.io in the browser instead, once per repeat of the key."""
    _win, card, asked = rented
    opened, seen = _opened_urls(monkeypatch), []

    def paste(dlg):
        try:
            seen.append(dlg.focusWidget() is dlg.entry)
            QTest.keyClicks(dlg.entry, "rpa_abc")
            for _ in range(5):  # held down
                QTest.keyClick(dlg.entry, Qt.Key.Key_Return)
            seen.append(len(asked))
        finally:
            dlg.reject()

    _in_the_dialog(paste)
    QTest.mouseClick(card.connect_btn, LEFT)
    assert seen == [True, 1] and opened == []


def test_an_answer_about_the_old_key_is_ignored(qtbot, rented):
    _win, card, asked = rented
    card.refresh()  # opening the page asks, with the key there was

    def change_key(dlg):
        dlg.entry.setText("rpa_new")
        QTest.mouseClick(dlg.check, LEFT)
        asked[-1](OK, None)

    _in_the_dialog(change_key)
    QTest.mouseClick(card.connect_btn, LEFT)
    assert "$12.50" in card.status.text() and card.recheck.isEnabled()
    asked[0](None, runpod.RunPodError("RunPod doesn't accept this key.", "key"))
    assert "$12.50" in card.status.text() and card.account is OK


def test_the_connection_is_tested_one_at_a_time(qtbot, rented):
    _win, card, asked = rented
    for i in range(4):
        QTest.mouseClick(card.recheck, LEFT)
        card.gpu.setCurrentIndex(i % 2)  # a choice changed meanwhile turned the button back on
    assert len(asked) == 1 and card.status.text() == "Checking with RunPod…"
    asked[0](OK, None)
    assert "$12.50" in card.status.text() and card.recheck.isEnabled()


def test_a_second_enter_doesnt_agree_to_rent(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.runpod_card import confirm_rental

    win = make_window(qtbot, tmp_path)
    for key, agreed in ((Qt.Key.Key_Return, False), (Qt.Key.Key_Space, False), (None, True)):

        def press(box, key=key):
            if key is None:  # read, and agreed to
                QTest.mouseClick(box.button(QMessageBox.StandardButton.Yes), LEFT)
            else:
                QTest.keyClick(box.focusWidget() or box, key)

        _in_the_dialog(press)
        assert confirm_rental(win, win.state) is agreed


# --- looking at the computer ------------------------------------------------------------------
def test_a_look_at_the_computer_from_before_a_change_is_not_shown(qtbot, monkeypatch):
    """A key saved, or a writer downloaded, during a look was then shown as missing."""
    import steno_dictation.gui.system_info as mod

    looks, shown = [], []
    monkeypatch.setattr(mod, "run_in_background", lambda work, done: looks.append(done))
    info = mod.SystemInfo()
    info.updated.connect(lambda: shown.append(dict(info.keys)))
    info.refresh()
    looks[0](("hw", "ollama", {}), None)
    info.refresh()
    info.refresh()  # a key was saved
    info.refresh()
    looks[1](("hw", "ollama", {}), None)  # this look started before that
    assert len(looks) == 3 and info.busy and len(shown) == 1
    looks[2](("hw", "ollama", {"runpod": True}), None)
    assert info.keys == {"runpod": True} and shown[1:] == [info.keys] and not info.busy
    info.refresh()
    assert len(looks) == 4
