"""The window stays safe when people click fast, or while it's busy (safety audit, 2026-12-31):
docs/findings/2026-12-31-gui-safety.md."""

import errno
import os
import threading
import time

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QWidget,
)

from gui_helpers import _draft, _job_file, isolated, make_window  # noqa: F401

SB = QMessageBox.StandardButton
REAL_QUESTION = QMessageBox.question


def _when_open(kind, fn, tries=100):
    """``fn(dialog)`` once a dialog of this kind is open, from inside its own event loop."""
    top = QApplication.activeModalWidget()
    if isinstance(top, kind):
        fn(top)
    elif tries:
        QTimer.singleShot(20, lambda: _when_open(kind, fn, tries - 1))


# --- a job handed over by another launch ---


def test_a_job_opened_from_explorer_waits_for_the_open_dialog(qtbot, tmp_path):
    """Before: it replaced the job under the dialog, and the new name went to the other job."""
    win = make_window(qtbot, tmp_path)
    win.state.save()
    first = win.state.path
    other = _job_file(win, tmp_path / "other.yaml", "other-job")
    seen = []

    def rename(dlg):
        win.hand_over([str(other)])
        QTest.qWait(400)  # longer than the hand-over's own timer
        seen.append(win.state.path)
        dlg.setTextValue("renamed")
        dlg.accept()

    _when_open(QInputDialog, rename)
    win.rename_job()
    assert seen == [first] and win.state.get("name") == "renamed"
    win.state.save()
    qtbot.waitUntil(lambda: win.state.path == other, timeout=5000)  # and now it opens
    assert win.state.get("name") == "other-job"
    assert "other-job" in other.read_text(encoding="utf-8")


def test_a_job_handed_over_waits_for_an_open_menu_too(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.show()
    win.state.save()
    other = _job_file(win, tmp_path / "other.yaml", "other-job")
    menu = win.menuBar().actions()[0].menu()
    menu.popup(QPoint(10, 10))
    win.hand_over([str(other)])
    assert win.state.path != other
    menu.close()
    qtbot.waitUntil(lambda: win.state.path == other, timeout=5000)


def test_starting_the_app_again_keeps_its_window_maximized(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.showMaximized()
    win.hand_over([])
    assert win.isMaximized()
    win.showMinimized()
    win.hand_over([])
    assert win.isVisible() and not win.isMinimized()


def test_answers_about_one_job_never_start_another(qtbot, tmp_path, monkeypatch):
    """Whatever swaps the job during the questions, the run doesn't start."""
    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(win.state, "start_run", lambda *a, **k: started.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: win.state.new() or SB.Yes)
    win.state.set(("idea",), "a fire")
    assert not win.start_run(False, rerecord=True) and started == []


# --- starting a run ---


def test_replacing_files_isnt_what_enter_answers(qtbot, tmp_path, monkeypatch):
    """A second Space or Enter, meant for the button, must not agree to it unread."""
    defaults = []

    def question(parent, title, text, buttons=SB.NoButton, default=SB.NoButton):
        if "?" in title:
            defaults.append((title, default))
        return SB.Discard if buttons & SB.Discard else SB.No

    win = make_window(qtbot, tmp_path)
    monkeypatch.setattr(QMessageBox, "question", question)
    assert not win.start_run(True, regenerate=True) and not win.start_run(False, rerecord=True)
    assert defaults == [("Rewrite scripts?", SB.No), ("Make the recordings again?", SB.No)]


def test_the_window_answers_while_the_check_before_a_run_is_slow(qtbot, tmp_path, monkeypatch):
    import steno_dictation.service.preflight as pf

    go, ticks, on = threading.Event(), [], []

    def slow(*a, **k):
        on.append(threading.current_thread() is threading.main_thread())
        go.wait(10)
        return pf.Preflight()

    monkeypatch.setattr(pf, "check", slow)
    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(win.state, "start_run", lambda *a, **k: started.append(a))
    timer = QTimer(interval=10)
    timer.timeout.connect(lambda: ticks.append(1) or (len(ticks) > 10 and go.set()))
    timer.start()
    assert win.start_run(False) and len(started) == 1
    assert on == [False] and len(ticks) > 10  # the window's own events went on meanwhile


def test_the_check_before_a_run_can_be_cancelled(qtbot, tmp_path, monkeypatch):
    import steno_dictation.service.preflight as pf

    go = threading.Event()
    monkeypatch.setattr(pf, "check", lambda *a, **k: go.wait(10) and pf.Preflight())
    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(win.state, "start_run", lambda *a, **k: started.append(a))

    def cancel(dlg):
        QTest.keyClick(dlg, Qt.Key.Key_Space)  # the second Space on Make: not a Cancel
        assert dlg.isVisible()
        QTest.keyClick(dlg, Qt.Key.Key_Escape)

    _when_open(QDialog, cancel)
    assert not win.start_run(False) and started == []
    go.set()
    qtbot.wait(50)  # its answer, too late, is dropped quietly
    assert started == []


def test_wait_for_gives_the_answer_or_the_error(qtbot):
    from steno_dictation.gui.background import wait_for

    def fails():
        time.sleep(0.2)  # long enough for the window to come up
        raise ValueError("no")

    assert wait_for(None, lambda: 7, "Wait") == 7
    assert wait_for(None, lambda: time.sleep(0.2) or 8, "Wait") == 8
    with pytest.raises(ValueError, match="no"):
        wait_for(None, fails, "Wait")


# --- the second press of a double-click ---


@pytest.fixture
def rows(qtbot):
    """A window with buttons A, B, C in a column, whose presses are written down."""
    from steno_dictation.gui.guard import DoubleClickGuard

    win = QWidget()
    qtbot.addWidget(win)
    win.resize(200, 200)
    win.pressed = []
    for i, name in enumerate("ABC"):
        b = QPushButton(name, win)
        b.setGeometry(0, 40 * i, 100, 40)
        b.clicked.connect(lambda _=False, b=b: win.pressed.append(b.text()))
        setattr(win, name, b)
    win.show()
    win.guard = DoubleClickGuard(win)
    return win


def _double_click(win, y=20):
    QTest.mouseDClick(win.windowHandle(), Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier, QPoint(50, y))  # fmt: skip


def test_a_double_click_on_delete_doesnt_delete_the_next_row_too(rows):
    def delete():
        rows.A.hide()
        rows.A.deleteLater()
        rows.B.move(0, 0)  # the next row moves up, under the pointer

    rows.A.clicked.connect(delete)
    _double_click(rows)
    assert rows.pressed == ["A"]
    QTest.mouseClick(rows.windowHandle(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, QPoint(50, 20))  # fmt: skip
    assert rows.pressed == ["A", "B"]  # a click of its own counts


def test_a_double_click_on_install_doesnt_cancel_it(rows):
    rows.A.clicked.connect(lambda: rows.A.setText("Cancel"))
    _double_click(rows)
    assert rows.pressed == ["A"]


def test_other_double_clicks_work_as_ever(rows):
    _double_click(rows)
    assert rows.pressed == ["A", "A"]


def test_the_main_window_has_the_guard(qtbot, tmp_path):
    """Three words to avoid; the first one's × double-clicked: the other two stay."""
    from steno_dictation.gui.widgets import ChipInput

    win = make_window(qtbot, tmp_path)
    win.show()
    win.navigate("idea")
    page = win.pages["idea"]
    chips = next(c for c in page.findChildren(ChipInput) if c.path == ("exclude",))
    chips._checking = True  # no dictionary here
    words = ["tan", "ant", "nat"]  # equally wide: the next × lands exactly on the last one's spot
    win.state.set(("exclude",), [{"term": w} for w in words])
    chips.refresh()
    qtbot.wait(50)
    cross = chips.chips.findChildren(QAbstractButton)[0]
    for scroll in page.findChildren(QScrollArea):
        scroll.ensureWidgetVisible(cross)
    qtbot.wait(20)
    at = cross.mapTo(win, cross.rect().center())
    assert win.childAt(at) is cross
    there_now = []

    def let_the_next_move_up():  # by the second press of a real double-click, it has
        qtbot.wait(20)
        there_now.append(win.childAt(at))

    cross.clicked.connect(let_the_next_move_up)
    QTest.mouseDClick(win.windowHandle(), Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier, at)  # fmt: skip
    assert isinstance(there_now[0], QAbstractButton) and there_now[0] is not cross
    assert chips.terms() == ["ant", "nat"]


# --- things that repeat ---


def test_an_error_that_repeats_opens_one_window(qtbot, tmp_path):
    from steno_dictation.gui.problems import ProblemDialog

    win = make_window(qtbot, tmp_path)
    for _ in range(20):
        win.show_crash(RuntimeError("again"))
    (dlg,) = [d for d in win.findChildren(ProblemDialog) if d.isVisible()]
    dlg.close()
    win.show_crash(RuntimeError("later"))  # read and closed: the next one shows
    assert [d.isVisible() for d in win.findChildren(ProblemDialog)].count(True) == 1


def test_updates_are_checked_once_at_a_time(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import updates

    go, asked = threading.Event(), []
    monkeypatch.setattr(
        updates, "check", lambda: asked.append(1) or go.wait(10) and updates.Update("1", "1", "")
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: SB.Ok)
    win = make_window(qtbot, tmp_path)
    for _ in range(3):
        win.act_updates.trigger()
    go.set()
    qtbot.waitUntil(win.act_updates.isEnabled, timeout=5000)
    assert asked == [1]


def test_a_script_opens_in_one_compare_panel(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    d, e = _draft(win), _draft(win, "qa-2")
    first = win.open_compare(d / "script.txt")
    assert win.open_compare(d / "script.txt") is first
    assert win.open_compare(e / "script.txt") is not first


def test_picking_themes_quickly_restyles_the_window_once(qtbot, tmp_path, monkeypatch):
    """Each time takes about a second, even for the theme it has already."""
    from steno_dictation.gui.theme import THEME

    win = make_window(qtbot, tmp_path)
    app, times = QApplication.instance(), []
    real = QApplication.setStyleSheet
    monkeypatch.setattr(QApplication, "setStyleSheet",
                        lambda self, s: times.append(1) or real(app, s))  # fmt: skip
    try:
        THEME.apply("light")
        assert times == []  # it's light already
        for mode in ("dark", "light", "dark", "light", "dark"):
            win.set_theme(mode)
        qtbot.waitUntil(lambda: THEME.palette.name == "dark", timeout=10000)
        assert times == [1]
    finally:
        THEME.apply("light")


# --- autosave ---


def test_autosave_waits_while_a_question_is_open(qtbot, tmp_path, monkeypatch):
    """Before: "Save the changes first?" → Discard, and they'd been saved meanwhile."""
    win = make_window(qtbot, tmp_path)
    win.state.save()
    saved = win.state.path.read_text(encoding="utf-8")
    win.state.set(("idea",), "changed, then not wanted")

    def discard(box):
        win._autosave()
        box.button(SB.Discard).click()

    with monkeypatch.context() as m:  # (not when the window closes: nobody would answer)
        m.setattr(QMessageBox, "question", REAL_QUESTION)
        _when_open(QMessageBox, discard)
        assert win._ok_to_discard()
    assert win.state.path.read_text(encoding="utf-8") == saved


def test_autosave_doesnt_try_a_locked_file_every_half_minute(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    win.state.save()
    win.state.set(("idea",), "changed")
    tries = []

    def locked():
        tries.append(1)
        raise PermissionError("in use")

    monkeypatch.setattr(win.state, "save", locked)
    win._autosave()
    win._autosave()
    assert tries == [1]
    win._autosave_waits_until = 0.0  # minutes later
    win._autosave()
    assert tries == [1, 1]


def test_a_read_only_file_fails_at_once(tmp_path, monkeypatch):
    """Waiting helps when antivirus holds a file for a moment, not here; the window waits too."""
    from steno_dictation import fileio

    waits = []
    monkeypatch.setattr(fileio.time, "sleep", waits.append)
    f = tmp_path / "job.yaml"
    f.write_text("old")
    f.chmod(0o444)
    try:
        if os.access(f, os.W_OK) or os.name != "nt":
            pytest.skip("read-only files can be replaced here")
        with pytest.raises(PermissionError):
            fileio.atomic_write_text(f, "new")
    finally:
        f.chmod(0o666)
    assert waits == [] and f.read_text() == "old"


# --- closing ---


def test_closing_during_a_run_hides_the_window_before_the_wait(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui import app as app_mod

    key = f"steno-close-{os.getpid()}-{tmp_path.name}"
    monkeypatch.setattr(app_mod, "_instance_key", lambda: key)
    win = make_window(qtbot, tmp_path, mode="hang")
    win._instance_server = app_mod._listen_for_others(win)
    win.show()
    assert win.start_run(True)
    seen, real = [], win.state.shutdown
    monkeypatch.setattr(win.state, "shutdown", lambda: seen.append(
        (win.isVisible(), win._instance_server.isListening())) or real())  # fmt: skip
    assert win.close()
    # hidden, and starting the app again now opens a new window instead of joining this one
    assert seen == [(False, False)] and not win.state.run.active


def test_enter_doesnt_stop_a_run_by_closing_the_app(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path, mode="hang")
    win.show()
    win.state.save()
    assert win.start_run(True)
    asked, answer = [], [SB.No]
    monkeypatch.setattr(QMessageBox, "question",
                        lambda p, title, *a: asked.append((title, a[-1])) or answer[0])  # fmt: skip
    assert not win.close() and win.state.run.active
    assert asked == [("A job is running", SB.No)]
    answer[0] = SB.Yes
    assert win.close()


def test_closing_during_a_download_asks(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    win.show()
    win.state.save()
    asked, stopped, answer = [], [], [SB.No]
    page = win.pages["setup"]
    monkeypatch.setattr(page, "downloading", lambda: True)
    monkeypatch.setattr(page, "stop_downloads", lambda: stopped.append(1))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda p, title, *a: asked.append((title, a[-1])) or answer[0])  # fmt: skip
    assert not win.close() and win.isVisible() and stopped == []
    assert asked == [("A download is still going", SB.No)]
    answer[0] = SB.Yes
    assert win.close() and stopped == [1]


def test_a_new_start_waits_only_while_the_old_copy_is_there(monkeypatch):
    """The old copy is closing: before, the new one waited the whole 30 s with nothing on screen,
    because its own hold on the name looked like the old copy's."""
    import ctypes
    import sys
    import types

    from steno_dictation.gui import app as app_mod

    held, last = {"old copy"}, [0]

    def create(*a):
        last[0] = 183 if held else 0
        held.add("me")
        return 42

    kernel = types.SimpleNamespace(CreateMutexW=create, GetLastError=lambda: last[0],
                                   CloseHandle=lambda h: held.discard("me"))  # fmt: skip
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=kernel), raising=False)
    monkeypatch.setattr(app_mod, "_mutex", None)
    monkeypatch.setattr(app_mod, "_another_copy", False)
    app_mod._take_mutex(kernel)
    held_waiting = []
    monkeypatch.setattr(app_mod.time, "sleep", lambda s: held_waiting.append("me" in held))
    app_mod._wait_for_another_copy(0.5)
    assert app_mod._another_copy
    held.discard("old copy")
    app_mod._wait_for_another_copy(0.5)
    assert not app_mod._another_copy and app_mod._mutex == 42
    # two launches that wait don't take each other for the copy that's closing
    assert held_waiting == [False, False]


def test_a_job_opened_from_explorer_while_closing_asks_opens(qtbot, tmp_path, monkeypatch):
    """It was dropped without a word: the app closed, and the other start had handed it over."""
    win = make_window(qtbot, tmp_path)
    other = tmp_path / "other.yaml"
    other.write_text("name: other\nidea: a theft\nvariants: [{wpm: 200}]\n", encoding="utf-8")
    asked = []

    def question(*a, **k):
        asked.append(a[1])
        win._handed_over = [str(other)]
        return SB.Discard

    monkeypatch.setattr(QMessageBox, "question", question)
    win.state.set(("idea",), "changed")
    assert not win.close()
    assert len(asked) == 1 and win.state.get("idea") == "a theft" and win._handed_over == []
    assert win.close()


def test_the_theme_menu_shows_what_settings_chose(qtbot, tmp_path):
    from steno_dictation.gui.theme import THEME

    win = make_window(qtbot, tmp_path)
    before = THEME.mode
    try:
        for mode in ("dark", "light"):
            THEME.mode = mode  # what Settings does, before it's drawn
            win.theme_actions["dark"].associatedObjects()[0].aboutToShow.emit()
            assert win.theme_actions[mode].isChecked()
    finally:
        THEME.mode = before


def test_a_word_lookup_doesnt_keep_the_closed_app_running():
    from steno_dictation.vocab.families import _OneThread

    one = _OneThread("test")
    assert [one.submit(lambda x: x * 2, n).result(5) for n in (1, 2)] == [2, 4]
    with pytest.raises(ZeroDivisionError):
        one.submit(lambda: 1 / 0).result(5)
    assert one.submit(threading.current_thread).result(5).daemon  # Python doesn't wait for it


# --- around a run ---


def test_a_full_disk_while_locking_doesnt_block_every_later_run(tmp_path, monkeypatch):
    from steno_dictation.service import locks

    def full(*a):
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(locks.os, "write", full)
        lock = locks.FileLock(tmp_path / "run.lock")
        lock.acquire("a run")
        assert lock.held
        lock.release()
    again = locks.FileLock(tmp_path / "run.lock")
    again.acquire("the next run", wait_s=0)
    again.release()


@pytest.mark.skipif(os.name != "nt", reason="Windows only: open files can be moved elsewhere")
def test_a_script_open_elsewhere_isnt_copied_at_every_try(tmp_path):
    from steno_dictation.service.scripts import archive

    folder = tmp_path / "job" / "scripts" / "qa-1"
    folder.mkdir(parents=True)
    (folder / "script.txt").write_text("Q. Hello?\n")
    with open(folder / "script.txt"):
        for _ in range(3):
            with pytest.raises(OSError):
                archive([folder], tmp_path / "job")
    assert list((tmp_path / "job").rglob("earlier-scripts/*/*")) == []
    assert (folder / "script.txt").exists()
    assert (archive([folder], tmp_path / "job")[0] / "script.txt").exists()


def test_a_damaged_job_folder_doesnt_stop_the_app_starting(tmp_path, monkeypatch):
    """Before: only OSErrors were expected, so the window never opened."""
    from steno_dictation.service import scripts

    for name in ("a-damaged", "b-fine"):
        (tmp_path / name).mkdir()

    def migrate(job):
        if job.name == "a-damaged":
            raise ValueError("could not convert string to float: 'fast'")
        return [job]

    monkeypatch.setattr(scripts, "migrate_job", migrate)
    assert scripts.tidy_jobs(tmp_path) == [tmp_path / "b-fine"]


def test_a_compare_panels_question_belongs_to_the_main_window(qtbot, tmp_path, monkeypatch):
    """The panel's own question would go with it if it's deleted, and the program with that."""
    from steno_dictation.gui.app import CompareDock

    win = make_window(qtbot, tmp_path)
    path = _draft(win) / "script.txt"
    win.open_compare(path)
    dock = win.findChildren(CompareDock)[0]
    dock.widget().text.setPlainText("Q. Two?\nA. No.\n")
    parents = []

    def ask(parent, *args, **kwargs):
        parents.append(parent)
        return SB.Discard

    monkeypatch.setattr(QMessageBox, "question", ask)
    dock.close()
    assert parents == [win]
    assert "Two?" not in path.read_text(encoding="utf-8")
