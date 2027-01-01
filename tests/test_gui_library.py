"""The Library (Play recordings): listing, playing, opening and deleting recordings (from
test_gui_pages.py, 2026-12-17). Fixtures: gui_helpers."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gui_helpers import (  # noqa: E402, F401
    _draft,
    _fake_recording,
    _opened_urls,
    _progress,
    _save,
    _saved_attempts,
    _script,
    _setup_page,
    _state,
    fake_service,
    isolated,
    make_window,
)


def _take(**kw):
    from steno_dictation.gui.pages.results import TakeResult

    base = dict(
        name="t",
        folder=Path("t"),
        target_wpm=225,
        wpm=225.0,
        duration_s=300.0,
        words=1125,
        passed=None,
        wer=None,
        max_dev_pct=None,
        audio=None,
        video=None,
    )
    return TakeResult(**{**base, **kw})


def _search(page, text):
    """Type in the search box and press Enter (it looks by itself a moment after the last
    letter)."""
    page.search.setText(text)
    page.search.returnPressed.emit()


# --- Library ----------------------------------------------------------------------------------


def test_library_wpm_and_pace_say_how_words_were_counted():
    from steno_dictation.gui.pages.results import _fmt_time, pace_text, wpm_cell

    assert wpm_cell(_take(wpm=None)) == "?"
    assert wpm_cell(_take(method="actual")) == "225 actual words"
    assert wpm_cell(_take(wpm=225.04)) == "225.04 NCRA"  # within rounding of the target
    assert wpm_cell(_take(wpm=225.06)) == "225.06 NCRA (target 225)"
    assert pace_text(_take(wpm=None)) == "" and pace_text(_take(duration_s=0)) == ""
    actual = pace_text(_take(method="actual", syllabic_words=1250))
    assert "1,125 actual words (as written" in actual and "NCRA syllabic words (1,250)" in actual
    assert [_fmt_time(ms) for ms in (-5, 0, 65_000, 125_999)] == ["0:00", "0:00", "1:05", "2:05"]


# --- Library ------------------------------------------------------------------------------------
def test_library_shows_new_recordings_only_when_a_run_ends(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    page._run_changed(SimpleNamespace(active=True))
    a = _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    page._run_changed(SimpleNamespace(active=True))
    assert page.table.rowCount() == 0  # still running
    page._run_changed(SimpleNamespace(active=False))
    assert page.table.rowCount() == 1 and page._current().folder == a


def test_library_search_with_no_match_leaves_nothing_to_play_or_grade(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    page = win.pages["results"]
    page.refresh()
    _search(page, "flood")
    assert page.table.rowCount() == 0
    assert page.empty.text.text() == "No recordings match the search."
    assert page._current() is None and page.now.text() == "Pick a recording above."
    assert not page.grade_btn.isEnabled() and not page.play_btn.isEnabled()
    _search(page, "")
    assert page.table.rowCount() == 1


def test_library_keeps_the_pick_on_a_refresh_and_shows_jobs_only_for_all_jobs(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    b = _fake_recording(tmp_path, job=win.state.get("name"), name="flood-180")
    page.refresh()
    row = next(r for r in range(2) if page._takes[r].folder == b)
    page.table.selectRow(row)
    page.refresh()  # looking again keeps the pick
    assert page._current().folder == b and page.grade_btn.isEnabled()
    assert page.table.isColumnHidden(6)  # the Job column: only with All jobs
    page.scope.setCurrentIndex(page.scope.findData("all"))
    assert not page.table.isColumnHidden(6)
    page.scope.setCurrentIndex(page.scope.findData("job"))
    assert page.table.rowCount() == 2
    win.state.set(("name",), "renamed-job")  # its recordings are in another folder now
    assert page.table.rowCount() == 0


def test_library_slider_stays_put_while_it_is_dragged(qtbot, tmp_path):
    page = make_window(qtbot, tmp_path).pages["results"]
    page._duration(60_000)
    page._position(5_000)  # nothing played yet
    assert page.slider.value() == 5_000 and page.time.text() == "0:05 / 0:00"
    page.slider.setSliderDown(True)  # the user is dragging it
    page._position(9_000)
    assert page.slider.value() == 5_000 and page.time.text() == "0:09 / 0:00"


def test_library_play_button_pauses_while_playing_and_plays_while_paused(qtbot, tmp_path):
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QMediaPlayer

    win = make_window(qtbot, tmp_path)
    _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    page = win.pages["results"]
    page.refresh()
    calls = []
    playing = QMediaPlayer.PlaybackState.PlayingState
    fake = SimpleNamespace(playbackState=lambda: playing, pause=lambda: calls.append("pause"),
                           play=lambda: calls.append("play"), duration=lambda: 0,
                           source=lambda: QUrl.fromLocalFile("x.mp3"), isAvailable=lambda: True,
                           error=lambda: QMediaPlayer.Error.NoError)  # fmt: skip
    page._player = SimpleNamespace(player=fake)
    try:
        page._toggle()  # playing: Pause
        playing = QMediaPlayer.PlaybackState.PausedState
        page._toggle()
    finally:
        page._player = None
    assert calls == ["pause", "play"]


def test_library_warns_about_words_the_speech_check_missed_beside_clarity(qtbot, tmp_path):
    from steno_dictation.gui.pages.results import gap_tip

    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    job = win.state.get("name")
    gap = {"line": 37, "designation": "A.", "words": 4, "audio_s": 73.2}
    dev = {"max_abs_dev_pct": 3.0}
    for name, asr in (("gappy", {**dev, "wer": 0.05, "gap_count": 1, "gaps": [gap]}),
                      ("clean", {**dev, "wer": 0.0, "gap_count": 0, "gaps": []}),
                      ("unchecked", None)):  # fmt: skip
        folder = _fake_recording(tmp_path, job=job, name=name)
        result = folder / "details" / "result.json"
        result.write_text(json.dumps({**json.loads(result.read_text(encoding="utf-8")),
                                      "passed": True, "asr": asr}), encoding="utf-8")  # fmt: skip
    page.refresh()
    rows = {page._takes[r].name: r for r in range(page.table.rowCount())}
    cell = page.table.item(rows["gappy"], 4)
    assert cell.text() == "95.0%, ⚠ check 1 spot"
    assert "4 words in a row near line 37 (A.), about 1:13" in cell.toolTip()
    pace = page.table.item(rows["gappy"], 3).text()
    assert pace.startswith("On pace") and "⚠" not in pace  # the pace check is pace only
    assert page.table.item(rows["clean"], 4).text() == "100.0%"
    assert page.table.item(rows["unchecked"], 4).text() == "—"
    assert not page.table.item(rows["clean"], 4).toolTip()
    two = gap_tip([gap, {**gap, "line": 50, "designation": ""}])
    assert "2 places" in two and "line 50," in two


def test_a_recording_isnt_opened_while_its_job_is_being_made(qtbot, tmp_path):
    """2026-12-23: opening this page during a run took hold of the file again, so the run
    couldn't replace it. Other jobs' recordings still play."""
    from PySide6.QtCore import QUrl

    from steno_dictation.service.jobservice import RunState

    win = make_window(qtbot, tmp_path)
    folder = _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    page = win.pages["results"]
    page.refresh()
    held = [QUrl.fromLocalFile("x.wav")]
    fake = SimpleNamespace(stop=lambda: None, setSource=lambda u: held.append(u),
                           source=lambda: held[-1], play=lambda: held.append("played"),
                           duration=lambda: 0)  # fmt: skip
    page._player = SimpleNamespace(player=fake)
    run = SimpleNamespace(active=True, out_dir=folder.parent.parent, state=RunState.RUNNING)
    try:
        win.state.service._info = win.state.service.info.__class__(
            state=RunState.RUNNING, out_dir=run.out_dir)  # fmt: skip
        page._run_changed(win.state.run)
        page.shown()
        page._toggle()
        assert held[-1].isEmpty() and not page.play_btn.isEnabled()
        assert "being made" in page.play_btn.toolTip()
        win.state.service._info = win.state.service.info.__class__(
            state=RunState.RUNNING, out_dir=tmp_path / "outputs" / "jobs" / "other")  # fmt: skip
        page.shown()
        assert not held[-1].isEmpty() and page.play_btn.isEnabled()
    finally:
        win.state.service._info = win.state.service.info.__class__()
        page._player = None


class _FakePlayer:
    """Stands in for QMediaPlayer: remembers its file and whether it was stopped."""

    def __init__(self, source):
        self.file, self.stopped, self.places = source, False, []

    def source(self):
        return self.file

    def setSource(self, source):  # noqa: N802 (Qt naming)
        self.file = source

    def stop(self):
        self.stopped = True

    def setPosition(self, ms):  # noqa: N802
        self.places.append(ms)


def test_a_search_stops_what_is_playing_only_when_it_isnt_listed_any_more(qtbot, tmp_path):
    """With nothing listed, Pause is off: the recording played on with no way to stop it."""
    from PySide6.QtCore import QUrl

    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    for name in ("fire-225", "flood-180"):
        _fake_recording(tmp_path, job=win.state.get("name"), name=name)
    page.refresh()
    page.table.selectRow(next(r for r in range(2) if page._takes[r].name == "flood-180"))
    player = _FakePlayer(QUrl.fromLocalFile(str(page._current().audio)))
    page._player = SimpleNamespace(player=player)
    try:
        _search(page, "flood")  # its row moves up
        assert not player.stopped and not player.file.isEmpty()
        _search(page, "no such recording")
        assert player.stopped and player.file.isEmpty()
        _search(page, "")
        assert page.play_btn.isEnabled() and not player.file.isEmpty()
    finally:
        page._player = None


@pytest.mark.parametrize("key, start, to", [
    ("Key_Right", 60_000, 65_000), ("Key_Left", 60_000, 55_000),
    ("Key_PageUp", 60_000, 75_000), ("Key_PageDown", 60_000, 45_000),
    ("click", 0, 150_000), ("click", 290_000, 150_000),
])  # fmt: skip
def test_the_timeline_goes_where_it_is_clicked_and_steps_with_the_keys(qtbot, tmp_path, key,
                                                                       start, to):  # fmt: skip
    from PySide6.QtCore import Qt, QUrl

    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    _fake_recording(tmp_path, job=win.state.get("name"))
    page.refresh()
    player = _FakePlayer(QUrl.fromLocalFile(str(page._current().audio)))
    player.duration = lambda: 300_000
    page._player = SimpleNamespace(player=player)
    slider = page.slider
    slider.resize(400, 24)
    try:
        page._duration(300_000)
        page._position(start)
        assert player.places == []  # playing on isn't the user moving
        if key == "click":
            qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=slider.rect().center())
        else:
            qtbot.keyClick(slider, getattr(Qt.Key, key))
    finally:
        page._player = None
    assert len(player.places) == 1 and abs(player.places[0] - to) <= (key == "click") * 3_000
    assert slider.value() == player.places[0]
