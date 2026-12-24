"""Small screens, computers that can't play sound, and a Desktop that OneDrive moved
(2026-12-24)."""

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gui_helpers import _fake_recording, _opened_urls, isolated, make_window  # noqa: F401

# free screen area (without the taskbar): 1080p at 150%, 1366x768 at 125%, and 1366x768 at 150%
SMALL = [(1280, 672), (1093, 566), (911, 500)]


def _screen(monkeypatch, width, height, x=0, y=0):
    from PySide6.QtCore import QRect

    import steno_dictation.gui.app as app_mod

    area = QRect(x, y, width, height)
    monkeypatch.setattr(app_mod, "available_area", lambda widget: area)
    return area


def _inside(win, widget) -> bool:
    """Is all of ``widget`` within the window (not clipped at its edges)?"""
    from PySide6.QtCore import QPoint, QRect

    return win.rect().contains(QRect(widget.mapTo(win, QPoint(0, 0)), widget.size()))


def _framed(win):
    from steno_dictation.gui.app import FRAME

    return win.geometry().marginsAdded(FRAME)


@pytest.mark.parametrize("size", SMALL)
def test_the_window_fits_a_small_screen_with_everything_in_reach(
    qtbot, tmp_path, monkeypatch, size
):
    area = _screen(monkeypatch, *size)
    win = make_window(qtbot, tmp_path)
    win.show()
    qtbot.waitExposed(win)
    for pid in win.pages:
        win.navigate(pid)
        qtbot.wait(5)
        assert win.width() <= size[0] - 16 and win.height() <= size[1] - 39, pid
        assert _inside(win, win.runbar) and _inside(win, win.runbar.log_btn), pid
        for b in (win.nav["settings"], win.nav["help"], win.nav[pid]):
            assert _inside(win, b) and not b.visibleRegion().isEmpty(), pid
        assert win.nav[pid].visibleRegion().boundingRect().height() == win.nav[pid].height(), pid
    assert area.contains(_framed(win))
    assert win.docks["tips"].isHidden()  # the page needs the room
    win.reset_layout()  # "back where they started"
    assert win.docks["tips"].isHidden()


def test_an_ordinary_screen_keeps_the_usual_size_and_the_tips(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.show()
    qtbot.waitExposed(win)
    assert (win.width(), win.height()) == (1440, 900)
    assert (win.minimumWidth(), win.minimumHeight()) == (980, 640)
    assert win.docks["tips"].isVisible()
    assert win.side_scroll.verticalScrollBar().maximum() == 0  # the sidebar shows whole
    page = win.pages["scripts"]
    win.navigate("scripts")
    qtbot.wait(5)
    from PySide6.QtWidgets import QScrollArea

    assert page.findChild(QScrollArea).horizontalScrollBar().maximum() == 0


def test_opening_the_tips_on_a_small_screen_is_remembered(qtbot, tmp_path, monkeypatch):
    from gui_helpers import fake_service
    from steno_dictation.gui.app import MainWindow
    from steno_dictation.gui.state import AppState

    _screen(monkeypatch, 1093, 566)
    win = make_window(qtbot, tmp_path)
    win.show()
    qtbot.waitExposed(win)
    win.docks["tips"].toggleViewAction().trigger()
    assert win.docks["tips"].isVisible() and win.width() <= 1093 - 16
    win.save_layout()
    again = MainWindow(AppState(fake_service("done", tmp_path)))
    qtbot.addWidget(again)
    assert not again.docks["tips"].isHidden()


def test_a_window_remembered_from_a_larger_screen_comes_back_onto_this_one(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtCore import QRect

    win = make_window(qtbot, tmp_path)
    area = _screen(monkeypatch, 1280, 672)
    # as if Windows had just put the saved window back: partly right of and below this screen
    monkeypatch.setattr(win, "restoreGeometry",
                        lambda geom: win.setGeometry(QRect(900, 400, 1440, 900)))  # fmt: skip
    win.save_layout()
    win.restore_layout()
    assert area.contains(_framed(win))
    win.setGeometry(QRect(2500, -900, 1000, 500))  # a second screen that's gone
    win.fit_to_screen()
    assert area.contains(_framed(win)) and win.width() == 1000


def test_a_long_run_status_doesnt_widen_a_small_window(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service.jobservice import RunInfo, RunState

    _screen(monkeypatch, 911, 500)
    win = make_window(qtbot, tmp_path)
    win.show()
    qtbot.waitExposed(win)
    bar = win.runbar
    win.state.set(("video",), True)
    info = RunInfo(1, RunState.RUNNING, started=time.time() - 4000, phase="tts", fraction=0.4,
                   item={"label": "qa-5min-225-cross-exam", "index": 0, "total": 3})  # fmt: skip
    bar._readings = ["Processor 100%", "Memory 31/32 GB", "Graphics card 100%",
                     "its memory 23.1/24 GB", "71 °C"]  # fmt: skip
    bar.show_run(info)
    bar._show_panel(info)
    qtbot.wait(20)
    assert "71 °C" not in bar.readings.text()  # only what fits: Computer has them all
    shown = [bar.readings] if bar.readings.isVisible() else []
    for w in (*shown, bar.stop_btn, bar.log_btn, *bar.panel.step_labels.values()):
        assert _inside(win, w)
    for w in (*shown, bar.stop_btn, bar.log_btn):
        assert w.width() >= w.sizeHint().width()  # nothing cut off
    win.docks["tips"].hide()
    win.resize(2200, 800)  # room again (the test font is wide)
    qtbot.wait(20)
    assert bar.readings.isVisible() and bar.readings.text().endswith("71 °C")


# --- sound -------------------------------------------------------------------------------------


def _library(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    folder = _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    page = win.pages["results"]
    page.refresh()
    return page, folder


def test_play_says_what_to_add_on_windows_without_media_features(qtbot, tmp_path, monkeypatch):
    """Windows N: the player does nothing, and its error() stays NoError."""
    from PySide6.QtMultimedia import QMediaPlayer

    page, folder = _library(qtbot, tmp_path)
    monkeypatch.setattr(QMediaPlayer, "isAvailable", lambda self: False)
    opened = _opened_urls(monkeypatch)
    page.play_btn.click()
    text = page.sound_problem.text.text()
    assert not page.sound_problem.isHidden()
    assert "Media Feature Pack" in text and "restart" in text and "recording itself is fine" in text
    assert not page.open_sound.isHidden()
    page.open_sound.click()
    assert opened == [folder / "fire-225.wav"]


def test_play_says_when_there_are_no_speakers(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.pages.results as results

    page, _ = _library(qtbot, tmp_path)
    monkeypatch.setattr(results, "no_speakers", lambda: True)
    page.play_btn.click()
    assert "speakers or headphones" in page.sound_problem.text.text()
    assert not page.sound_problem.isHidden() and page.open_sound.isHidden()
    assert page._player.player.source().isEmpty()  # it didn't play to nobody
    monkeypatch.setattr(results, "no_speakers", lambda: False)  # plugged in
    page.play_btn.click()
    assert "speakers or headphones" not in page.sound_problem.text.text() or (
        page.sound_problem.isHidden())  # fmt: skip


def test_a_recording_that_cant_be_played_says_so_until_another_is_picked(qtbot, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer

    page, folder = _library(qtbot, tmp_path)
    _fake_recording(tmp_path, job=folder.parent.parent.name, name="water-180")
    page.refresh()
    page.play_btn.click()
    error = page._player.player.errorOccurred
    error.emit(QMediaPlayer.Error.ResourceError, "Could not open file")
    text = page.sound_problem.text.text()
    assert "couldn't open" in text and "Could not open file" not in text
    page.refresh()
    assert not page.sound_problem.isHidden()  # the same recording: still true
    error.emit(QMediaPlayer.Error.FormatError, "")
    assert "couldn't play" in page.sound_problem.text.text()
    row = next(r for r, t in enumerate(page._takes) if t.folder != page._current().folder)
    page.table.selectRow(row)
    assert page.sound_problem.isHidden()


def test_settings_says_why_the_chime_is_silent(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.pages.settings as settings
    import steno_dictation.gui.sounds as sounds

    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    monkeypatch.setattr(settings, "CHIME_LOADS_MS", 0)
    monkeypatch.setattr(win.chimes, "play", lambda name: None)  # silent here
    monkeypatch.setattr(sounds, "no_speakers", lambda: True)
    page._test_chime()
    qtbot.waitUntil(lambda: "speakers" in page.sound_problem.text.text(), timeout=5000)
    monkeypatch.setattr(sounds, "media_missing", lambda: True)
    page._test_chime()
    qtbot.waitUntil(lambda: "Media Feature Pack" in page.sound_problem.text.text(), timeout=5000)
    from PySide6.QtMultimedia import QSoundEffect

    monkeypatch.setattr(sounds, "no_speakers", lambda: False)
    ready = SimpleNamespace(status=lambda: QSoundEffect.Status.Ready)
    monkeypatch.setitem(win.chimes._effects, "done", ready)
    page._test_chime()
    qtbot.waitUntil(lambda: page.sound_problem.isHidden(), timeout=5000)


# --- the Desktop -------------------------------------------------------------------------------


def test_a_problem_report_goes_to_the_desktop_even_if_onedrive_moved_it(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QFileDialog

    from steno_dictation.gui.problems import save_report

    desktop = tmp_path / "OneDrive" / "Desktop"
    desktop.mkdir(parents=True)
    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda place: str(desktop))
    asked = []

    def cancelled(parent, title, start, kinds):
        asked.append(Path(start))
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancelled)
    assert save_report(None) is None
    assert asked[0].parent == desktop
    desktop.rmdir()  # Windows names a folder that isn't there: the user folder
    save_report(None)
    assert asked[1].parent == Path.home()


@pytest.mark.parametrize("user", ["José", "O'Brien", "Smith & Son"])
def test_the_look_survives_any_user_folder(qtbot, monkeypatch, tmp_path, user):
    """The style sheet names pictures in the user's folder; one it can't read drops all of it,
    and the app opens without its look (Windows Sandbox, 2026-12-24)."""
    from PySide6.QtCore import qInstallMessageHandler
    from PySide6.QtWidgets import QCheckBox

    from steno_dictation import _paths
    from steno_dictation.gui import theme

    monkeypatch.setattr(_paths, "CACHE_DIR", tmp_path / user)
    box = QCheckBox("x")
    qtbot.addWidget(box)
    said = []
    before = qInstallMessageHandler(lambda kind, context, message: said.append(message))
    try:
        box.setStyleSheet(theme.stylesheet(theme.THEME.palette))
        box.ensurePolished()
    finally:
        qInstallMessageHandler(before)
    assert user in box.styleSheet()
    assert not [m for m in said if "parse" in m]
