"""What the 2026-12-31 mutation sweep found nobody checked on the pages: what Set up
asks for, the words of Play recordings' checks, moving the jobs, switching scripts and speeds, and
Quick start's plans. (Grade's are in test_gui_grade.py.) Fixtures: gui_helpers."""

import json
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from gui_helpers import (  # noqa: F401
    _answer_questions,
    _draft,
    _fake_recording,
    _setup_page,
    _state,
    isolated,
    make_window,
)
from steno_dictation.grading import history


# --- Play recordings --------------------------------------------------------------------------
def _gap(n, at=125.0):
    return {"line": n, "designation": "A.", "words": 3, "audio_s": at}


def test_where_to_listen_is_in_minutes_and_lists_eight_places_at_most():
    from steno_dictation.gui.pages.results import gap_tip

    assert "line 7 (A.), about 2:05 into the recording" in gap_tip([_gap(7)])
    assert "about 0:59 into" in gap_tip([_gap(7, 59.4)])
    assert "; ..." not in gap_tip([_gap(1), _gap(2)])
    eight = gap_tip([_gap(n) for n in range(1, 9)])
    assert "in 8 places" in eight and "line 8 (A.)" in eight and "; ..." not in eight
    nine = gap_tip([_gap(n) for n in range(1, 10)])
    assert "in 9 places" in nine and "line 8 (A.)" in nine and "line 9 (A.)" not in nine
    assert "; ..." in nine


def test_the_checks_say_what_is_known_about_each_recording(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    for name, passed, asr in (
        ("a", True, {"wer": 0.05, "gap_count": 2, "gaps": [_gap(1), _gap(2)]}),
        ("b", False, {"wer": 0.0, "gap_count": 0, "gaps": []}),
    ):
        folder = _fake_recording(tmp_path, job=win.state.get("name"), name=name)
        result = folder / "details" / "result.json"
        result.write_text(json.dumps({**json.loads(result.read_text(encoding="utf-8")),
                                      "passed": passed, "asr": asr}), encoding="utf-8")  # fmt: skip
    page = win.pages["results"]
    page.refresh()
    assert [page.table.item(r, 3).text() for r in (0, 1)] == ["On pace", "Off pace"]
    assert page.table.item(0, 4).text() == "95.0%, ⚠ check 2 spots"


def test_only_what_a_recording_has_can_be_opened(qtbot, tmp_path):
    from steno_dictation.layout import Take

    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    buttons = (page.play_btn, page.key_btn, page.copy_btn, page.report_btn, page.folder_btn,
               page.grade_btn, page.youtube_btn)  # fmt: skip
    page.refresh()
    assert not any(b.isEnabled() for b in (*buttons, page.video_btn, page.slider))
    folder = _fake_recording(tmp_path, job=win.state.get("name"), name="fire")
    page.refresh()
    assert all(b.isEnabled() for b in (*buttons, page.slider)) and not page.video_btn.isEnabled()
    assert "This recording has no video" in page.video_btn.toolTip()
    Take(folder).video.write_bytes(b"x")
    page.refresh()
    assert page.video_btn.isEnabled() and "Open the video" in page.video_btn.toolTip()


def test_play_goes_off_as_soon_as_its_job_is_being_made(qtbot, tmp_path):
    from steno_dictation.service.jobservice import RunState

    win = make_window(qtbot, tmp_path)
    folder = _fake_recording(tmp_path, job=win.state.get("name"), name="fire-225")
    page, service = win.pages["results"], win.state.service
    page.refresh()
    assert page.play_btn.isEnabled()
    info = service.info.__class__
    try:
        service._info = info(state=RunState.RUNNING, out_dir=folder.parent.parent)
        page._run_changed(win.state.run)
        assert not page.play_btn.isEnabled()
    finally:
        service._info = info()
    page._run_changed(win.state.run)
    assert page.play_btn.isEnabled()


def test_the_pick_follows_its_recording_when_others_appear_around_it(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page, job = win.pages["results"], win.state.get("name")
    for name in ("b", "d", "f"):
        _fake_recording(tmp_path, job=job, name=name)
    page.refresh()
    page.table.selectRow(next(r for r, t in enumerate(page._takes) if t.folder.name == "d"))
    for name in ("a", "e", "g"):
        _fake_recording(tmp_path, job=job, name=name)
    page.refresh()
    assert len(page._takes) == 6 and page._current().folder.name == "d"


def test_a_search_isnt_blamed_when_nothing_has_been_recorded(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    page.search.setText("fire")
    page.refresh()
    assert page.empty.text.text().startswith("No recordings yet")
    _fake_recording(tmp_path, job=win.state.get("name"), name="van")
    page.search.setText("zzz")
    page.refresh()
    assert page.empty.text.text() == "No recordings match the search."


def test_a_recording_that_cant_be_played_offers_to_open_it_unless_its_gone(qtbot, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer

    win = make_window(qtbot, tmp_path)
    _fake_recording(tmp_path, job=win.state.get("name"))
    page = win.pages["results"]
    page.refresh()
    page._play_failed(QMediaPlayer.Error.FormatError, "codec")
    assert not page.sound_problem.isHidden() and not page.open_sound.isHidden()
    page._play_failed(QMediaPlayer.Error.ResourceError, "not found")
    assert not page.sound_problem.isHidden() and page.open_sound.isHidden()


# --- Set up -----------------------------------------------------------------------------------
def test_a_runpod_only_copy_says_something_in_every_row(qtbot, tmp_path, monkeypatch):
    """Its graphics card and disk rows showed a name and nothing else."""
    import steno_dictation.service.preflight as pf
    from steno_dictation.service import compute, installer

    monkeypatch.setattr(installer, "installed_mode", lambda: True)
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    monkeypatch.setattr(pf, "_free_gb", lambda path: 12.0)
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    assert [k for k, row in page.rows.items() if not row.status.text()] == []
    assert "12 GB free" in page.rows["disk"].status.text()
    assert page.rows["gpu"].status.text().startswith("Not needed for RunPod only")
    assert page.ready()
    page._check_again()
    assert not page.refresh_btn.isEnabled()
    page.refresh()
    assert page.refresh_btn.isEnabled()


def test_the_writers_list_marks_one_recommended_and_waits_for_ollama(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import installer
    from steno_dictation.service.recommend import GEMMA_TIERS
    from test_gui_setup import _big_card_with_ollama

    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    assert page.writer_pick.isHidden()  # no Ollama: nothing could be downloaded
    assert not page.rows["ollama"].ok and page.rows["ollama"].action.text() == "Get Ollama"
    assert not page.rows["writer"].ok and page.rows["writer"].action.isHidden()
    _big_card_with_ollama(win)
    page.refresh()
    name, _size = installer.recommended_writer(32.0)
    texts = [page.writer_pick.itemText(i) for i in range(page.writer_pick.count())]
    assert len(texts) == len(GEMMA_TIERS)
    assert [t.startswith("Recommended: ") for t in texts] == [n == name for n, *_ in GEMMA_TIERS]
    assert not page.writer_pick.isHidden()
    _big_card_with_ollama(win, "gemma4:e4b")  # there is one: no more to pick
    page.refresh()
    assert page.writer_pick.isHidden()


def test_voice_data_waits_for_the_voice_engine(qtbot, tmp_path, monkeypatch):
    _win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    row = page.rows["voice_model"]
    assert "Install the voice engine first." in row.status.text() and row.action.isHidden()
    installed["qwen3tts"] = True
    page.refresh()
    assert "engine first" not in row.status.text() and row.action.text() == "Download"
    assert not row.ok and not page.ready()


def test_the_pictures_row_says_how_much_is_still_to_download(qtbot, tmp_path, monkeypatch):
    """It said "Not installed (the picture engine isn't installed (open Set up to install it))",
    and counted the program's 7 GB again once that was there."""
    from steno_dictation.service import installer

    there = []
    monkeypatch.setattr(installer, "engine_ready", lambda engine: bool(there))
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    row = page.rows["pictures"]
    assert row.status.text().startswith("Not installed. About 38 GB to download")
    assert row.action.text() == "Install"
    there.append(1)
    page.refresh()
    assert "its picture data is still missing. About 31 GB to download" in row.status.text()
    assert row.action.text() == "Download" and not row.ok


@pytest.mark.parametrize("card_gb", [32.0, None])
def test_a_writer_is_downloaded_even_with_none_picked(qtbot, tmp_path, monkeypatch, card_gb):
    """The size that suits this computer, or the smallest if it isn't known."""
    from steno_dictation.service import installer
    from test_gui_setup import _big_card_with_ollama

    pulls = []
    monkeypatch.setattr(installer, "pull_model", lambda name, *a, **k: pulls.append(name))
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _big_card_with_ollama(win)
    if card_gb is None:
        win.state.system.hw = None
    page.writer_pick.clear()
    page._pull_writer()
    qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    assert pulls == [installer.recommended_writer(card_gb or 0)[0]]


@pytest.mark.parametrize("how", ["cancelled", "closed", "no mark"])
def test_an_install_stopped_before_it_began_never_counts_as_installed(
    qtbot, tmp_path, monkeypatch, how
):
    """While the old environment is cleared out: Cancel, closing the app, or a full disk."""
    import sys
    from dataclasses import replace

    from steno_dictation.gui.pages import setup
    from steno_dictation.service import installer

    ended, held = [], []
    cmd = installer.Command(sys.executable, ["-c", "raise SystemExit(0)"], {}, tmp_path,
                            "Installing the voices")  # fmt: skip
    monkeypatch.setattr(installer, "finished", lambda c, ok: ended.append(ok))
    monkeypatch.setattr(setup, "run_in_background", lambda fn, done: held.append(done))
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    row, looked = page.rows["voices"], []
    monkeypatch.setattr(page.state.system, "refresh", lambda: looked.append(1))
    page._run("voices", replace(cmd, fresh=tmp_path / "old-env"))
    assert row.status.text() == "Clearing out the old one first…" and page.downloading()
    if how == "cancelled":
        row.action.click()
        assert row.status.text() == "Cancelling…"
    elif how == "closed":
        page.stop_downloads()
    held[0](OSError(28, "No space left on device") if how == "no mark" else None, None)
    assert ended == [False] and not page.downloading() and not row.busy
    said = "It couldn't start." if how == "no mark" else "Cancelled before it finished."
    assert said in row.status.text()
    assert len(looked) == (how != "closed")  # closing starts nothing new


@pytest.mark.parametrize("key, code", [("gpu_libs", 3), ("voices", 0)])
def test_graphics_card_support_is_added_only_when_its_own_install_worked(
    qtbot, tmp_path, monkeypatch, key, code
):
    from steno_dictation.service import compute, installer
    from test_gui_page_paths import _end_install, _quick

    monkeypatch.setattr(installer, "installed_mode", lambda: True)
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    monkeypatch.setattr(installer, "finished", lambda c, ok: None)
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    page._run(key, _quick(tmp_path, code=code))
    try:
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _end_install(page)
    row = page.rows["gpu_libs"]
    assert not row.ok and row.status.text().startswith("Not installed")


def test_an_installed_copy_with_graphics_card_support_needs_the_rest(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import compute, installer

    monkeypatch.setattr(installer, "installed_mode", lambda: True)
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: True)
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    assert page.rows["gpu_libs"].isHidden() and page.rows["gpu_libs"].ok
    assert page.rows["voices"].status.text().startswith("Not installed yet")
    assert not page.ready()


def test_a_cancelled_writer_download_stops_reporting_progress(qtbot, tmp_path, monkeypatch):
    from test_gui_setup import _big_card_with_ollama, _slow_pull

    _slow_pull(monkeypatch)
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _big_card_with_ollama(win)
    page.refresh()
    row = page.rows["writer"]
    row.action.click()
    pull = page._pull
    try:
        page._pull_progress(pull, "downloading", 0.5)
        assert row.status.text() == "downloading: 50%" and row.bar.value() == 500
        row.action.click()  # Cancel
        page._pull_progress(pull, "downloading", 0.6)  # one that was on its way
        assert row.status.text() == "Cancelling…"
    finally:
        page._cancel_pull = True
    qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    page._pull_progress(pull, "downloading", 0.7)
    assert "Cancelled before it finished" in row.status.text()


# --- Settings ---------------------------------------------------------------------------------
def _settings_page(qtbot, tmp_path):
    from steno_dictation.gui.pages.settings import SettingsPage

    page = SettingsPage(_state(tmp_path))
    qtbot.addWidget(page)
    return page


def test_moving_says_how_much_is_copied_until_its_cancelled(qtbot, tmp_path):
    page, gb = _settings_page(qtbot, tmp_path), 1024**3
    page._moving = threading.Event()
    page._move_progress(3 * gb, 12 * gb)
    assert page.move_status.text() == "Copying 3.0 of 12.0 GB…" and page.move_bar.value() == 250
    page._cancel_move()
    page._move_progress(6 * gb, 12 * gb)
    assert page.move_status.text() == "Cancelling…" and page.move_bar.value() == 500
    page._move_progress(0, 0)  # only empty files
    assert page.move_bar.value() == 1000


@pytest.mark.parametrize("answer, goes_on, kept", [
    ("Save", True, True), ("Discard", True, False), ("Cancel", False, None),
])  # fmt: skip
def test_script_edits_are_saved_or_dropped_as_asked_before_a_move(
    qtbot, tmp_path, monkeypatch, answer, goes_on, kept
):
    page, did = _settings_page(qtbot, tmp_path), []
    viewer = SimpleNamespace(modified=True, save=lambda: did.append("saved") or True,
                             reload=lambda: did.append("dropped"))  # fmt: skip
    monkeypatch.setattr(page, "window", lambda: SimpleNamespace(viewers=lambda: [viewer]))
    _answer_questions(monkeypatch, getattr(QMessageBox.StandardButton, answer))
    assert page._keep_script_edits() is goes_on
    assert did == {True: ["saved"], False: ["dropped"], None: []}[kept]


def test_a_second_move_can_be_cancelled_too_and_leftovers_are_named(qtbot, tmp_path, monkeypatch):
    from steno_dictation import jobsfolder

    page = _settings_page(qtbot, tmp_path)
    monkeypatch.setattr(jobsfolder, "problem", lambda source, dest: None)
    goes = threading.Event()

    def move(source, dest, progress, cancelled):
        goes.wait(10)
        raise jobsfolder.MoveCancelled("Cancelled: your jobs are still where they were.")

    monkeypatch.setattr(jobsfolder, "move_jobs", move)
    for _ in range(2):
        goes.clear()
        try:
            assert page.start_move(tmp_path / "new") is True
            assert page.move_cancel.isEnabled()
            assert not any(
                w.isHidden() for w in (page.move_status, page.move_bar, page.move_cancel)
            )
            assert not page.start_move(tmp_path / "other")  # one at a time
            assert not page.move_other.isEnabled()
        finally:
            goes.set()
        qtbot.waitUntil(lambda: page._moving is None, timeout=10000)
        assert page.move_other.isEnabled() and not page.state.locked
        assert page._move_dialog is None and page.move_bar.isHidden()

    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(page, "window", lambda: SimpleNamespace(close=lambda: None))
    for aside in (None, tmp_path / "new.earlier"):
        moved = SimpleNamespace(left_behind=[], not_copied=[], set_aside=aside)
        page._move_finished(moved, (tmp_path / "old", tmp_path / "new"))
        assert ("cut short" in page.move_status.text()) == (aside is not None)


def test_settings_say_whether_runpod_is_connected(qtbot, tmp_path):
    page = _settings_page(qtbot, tmp_path)
    for key, said in ((True, "Your RunPod account is connected."), (False, "Not connected.")):
        page.state.system.keys["runpod"] = key
        page._show_system()
        assert page.rented_status.text() == said


def test_settings_say_which_writers_have_a_key(qtbot, tmp_path):
    from test_gui_setup import _big_card_with_ollama

    page = _settings_page(qtbot, tmp_path)
    _big_card_with_ollama(page)  # the computer's been looked at
    page.state.system.keys = {"anthropic": True, "openai": False}
    page._show_system()
    assert page.keys.text() == "Claude (Anthropic): key set up · OpenAI: no key"


@pytest.mark.parametrize("removed, said", [
    (1, "1 script older than 90 days was deleted."),
    (3, "3 scripts older than 90 days were deleted."),
])  # fmt: skip
def test_settings_say_how_many_earlier_scripts_were_deleted(qtbot, tmp_path, removed, said):
    page = _settings_page(qtbot, tmp_path)
    page.keep_days.setValue(90)
    page.show_prune_result(removed)
    assert said in page.prune_note.text() and not page.prune_note.isHidden()
    page.show_prune_result(0)
    assert page.prune_note.isHidden()


@pytest.mark.parametrize("saved, shown", [("dark", "dark"), ("light", "light"), ("?", "system")])
def test_settings_show_the_saved_look(qtbot, tmp_path, saved, shown):
    from steno_dictation.gui.pages.settings import THEMES

    page = _settings_page(qtbot, tmp_path)
    page.state.settings["theme"] = saved
    page.restore_settings({})
    assert THEMES[page.theme_group.checkedId()][0] == shown


def test_settings_show_what_was_saved_and_keep_what_is_changed(qtbot, tmp_path):
    """Filling the boxes changes nothing; a click after that is saved, and announced."""
    page = _settings_page(qtbot, tmp_path)
    saved, told = page.state.settings, []
    boxes = {"illustrate": page.illustrate, "auto_retry": page.auto_retry,
             "check_updates": page.check_updates}  # fmt: skip
    saved.clear()
    page.restore_settings({})
    assert all(b.isChecked() for b in boxes.values())  # on unless turned off
    page.state.settings_changed.connect(lambda: told.append(1))
    for value in (False, True):
        saved.update(dict.fromkeys(boxes, value))
        page.restore_settings({})
        assert [b.isChecked() for b in boxes.values()] == [value] * 3 and not told
    for key, box in boxes.items():
        box.click()
        assert saved[key] is False
    assert len(told) == 3


# --- Write script, Pick voices & speed --------------------------------------------------------
def test_the_write_button_says_what_it_writes_only_when_there_is_something(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["scripts"]
    win.state.set(("llm",), {"provider": "ollama", "model": "gemma4:e4b"})
    for name in ("qa-1", "qa-2"):
        _draft(win, name)
    page._update_action()
    assert page.write_btn.text() == "Write 1 script with gemma4:e4b"
    win.state.set(("llm",), {"provider": "ollama", "model": "m" * 22})  # too long for the button
    page._update_action()
    assert page.write_btn.text() == "Write 1 script" and "m" * 22 in page.write_btn.toolTip()
    win.state.set(("llm",), {})  # an emptied setting: the usual writer
    page._update_action()
    assert "the best writer on this computer" in page.write_btn.toolTip()
    _draft(win, "qa-3")
    page._update_action()
    assert page.write_btn.text() == "All scripts written" and not page.write_btn.isEnabled()
    assert page.write_btn.toolTip() == ""  # it still listed qa-3 as about to be written
    script = str(_draft(win, "elsewhere") / "script.txt")
    win.state.set(("drafts",), [])
    win.state.set(("variants",), [{"script": script, "wpm": 200}])  # nothing to write for it
    win.state.validate()
    page._update_action()
    assert "Add more scripts" in page.action_note.text() and page.write_btn.toolTip() == ""


def test_the_make_button_promises_nothing_without_recordings(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["make"]
    page._update()
    tip = page.make_btn.toolTip()
    assert "Recordings:" in tip and "rented GPU" not in tip
    win.state.set(("variants",), [])
    win.state.validate()
    page._update()
    assert page.make_btn.toolTip() == "" and page.summary.text() == ""
    for n, more in ((6, False), (7, True)):
        win.state.set(("variants",), [{"draft": "qa-1", "wpm": 200 + i} for i in range(n)])
        win.state.validate()
        page._update()
        assert page.summary.text().startswith(f"{n} recordings: qa-1 at 200 WPM")
        assert page.summary.text().endswith(", and 1 more.") == more


@pytest.mark.parametrize("wanted, ready, said", [
    (False, True, "AI pictures are off"),
    (True, True, "With AI pictures drawn on this computer"),
    (True, False, "AI pictures aren't available yet"),
])  # fmt: skip
def test_the_video_box_says_what_the_pictures_will_be(
    qtbot, tmp_path, monkeypatch, wanted, ready, said
):
    import steno_dictation.imagegen as imagegen

    monkeypatch.setattr(imagegen, "availability", lambda: (ready, "not installed"))
    win = make_window(qtbot, tmp_path)
    win.state.settings["illustrate"] = wanted
    win.state.settings_changed.emit()
    assert said in win.pages["make"].video_note.text()


def test_switching_a_recordings_script_keeps_or_follows_its_speed(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page, state = win.pages["audio"], win.state
    state.set(("drafts",), [{"name": "a", "count": 1, "wpm": 180},
                            {"name": "b", "count": 1, "wpm": 240}], "undo")  # fmt: skip

    def switch(before: dict, field: str, new) -> dict:
        state.set(("variants",), [before], "undo")
        page.takes._changed(0, field, new)
        return state.get("variants")[0]

    assert switch({"wpm": 150}, "draft", "a") == {"draft": "a", "wpm_locked": True}
    assert switch({"draft": "a", "wpm_locked": True}, "draft", "b") == {
        "draft": "b", "wpm_locked": True}  # fmt: skip
    own = {"draft": "a", "wpm_locked": False, "wpm": 150}
    assert switch(own, "draft", "b") == {**own, "draft": "b"}  # its own speed: kept
    assert switch({"draft": "a", "wpm_locked": True}, "draft", None)["wpm"] == 180
    assert switch(own, "draft", None)["wpm"] == 150
    old = {"draft": "a", "wpm": 150}  # from a job saved before speeds could be locked
    for field, new in (("minutes", 4), ("category", "qa")):  # not the script: its speed stays
        assert switch(old, field, new) == {**old, field: new}
    assert switch({"draft": "gone", "wpm": 150}, "draft", None) == {"wpm": 150}
    assert switch({"wpm": 150, "minutes": 3}, "minutes", 4) == {"wpm": 150, "minutes": 4}
    page._toggle_lock(0)  # no script's speed to lock to
    page._toggle_lock(1)  # a row that was just removed
    assert state.get("variants") == [{"wpm": 150, "minutes": 4}]


def test_renaming_a_set_leaves_references_it_doesnt_own(qtbot, tmp_path):
    """Recordings that name no script, or one of another set, and a set beside it."""
    win = make_window(qtbot, tmp_path)
    page, state = win.pages["scripts"], win.state
    state.set(("drafts",), [{"name": "b", "count": 2, "wpm": 200}, {"count": 1, "wpm": 200},
                            {"name": "a", "count": 2, "wpm": 200}], "undo")  # fmt: skip
    takes = [{"wpm": 200}, {"draft": "a-2", "wpm": 200}, {"draft": "b-2", "wpm": 200}]
    state.set(("variants",), takes, "undo")
    page.sets._changed(0, "minutes", 7)
    page.sets._changed(1, "wpm", 210)  # a set with no name: nothing reads it
    assert state.get("variants") == takes
    page.sets._changed(2, "wpm", 210)
    assert state.get("variants") == [takes[0], {"draft": "a-2", "wpm_locked": True}, takes[2]]


def test_a_new_speed_for_a_set_reaches_recordings_that_read_it_at_the_usual_one(qtbot, tmp_path):
    """A set with no speed saved is at 225; and a set called a-2 above it isn't a's second."""
    win = make_window(qtbot, tmp_path)
    page, state = win.pages["scripts"], win.state
    state.set(("drafts",), [{"name": "a-2", "count": 1}, {"name": "a", "count": 3}], "undo")
    names = ("a", "a-2", "a-3")
    state.set(("variants",), [{"draft": n, "wpm": 225} for n in names], "undo")
    page.sets._changed(1, "wpm", 200)
    assert state.get("variants") == [
        {"draft": "a", "wpm_locked": True},
        {"draft": "a-2", "wpm": 225},
        {"draft": "a-3", "wpm_locked": True},
    ]
    page.sets._changed(1, "name", "b")
    assert [v["draft"] for v in state.get("variants")] == ["b", "a-2", "b-3"]


def test_the_line_under_a_set_counts_its_scripts_the_jobs_way(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    note = lambda **rec: win.pages["scripts"]._length_note({"minutes": 5, "wpm": 200, **rec})[0]  # noqa: E731
    assert "counted the NCRA way" in note() and "words each" not in note(count=1)
    assert "words each" in note(count=3)
    assert "words each" in note(temperatures=[0.7, 0.9])  # one script for each
    win.state.set(("method",), "actual")
    assert "about 1,000 words, then" in note() and "NCRA" not in note()


def test_a_recording_is_described_against_its_scripts_speed():
    from steno_dictation.gui.pages.audio import describe_take, script_set
    from steno_dictation.jobs import parse_job

    job = parse_job(
        "idea: y\ndrafts: [{name: qa, count: 2, wpm: 225}]\n"
        "variants: [{draft: qa-1, wpm: 180}, {draft: qa-1, wpm: 225}, {draft: qa-2, wpm: 260}]\n"
    )
    assert [describe_take(v, job) for v in job.variants] == [
        "qa-1 at 180 WPM (written for 225)",
        "qa-1 at 225 WPM (the script's speed)",
        "qa-2 at 260 WPM (written for 225)",
    ]
    a, twin, z = {"name": "a"}, {"name": "a-2"}, {"name": "z"}
    sets = [{"count": 1}, a, twin, z]  # the first has no name yet
    assert script_set(sets, "a-2") is twin and script_set(sets, "a-3") is a
    assert script_set(sets, "a") is a and script_set(sets, "b") is None
    assert script_set(sets, None) is None and script_set(None, "a") is None


def test_where_to_record_cant_be_changed_during_a_run_or_on_a_runpod_only_copy(
    qtbot, tmp_path, monkeypatch
):
    from fake_runpod import FakeRunPod
    from steno_dictation.service import compute

    FakeRunPod().install(monkeypatch)
    win = make_window(qtbot, tmp_path)
    page = win.pages["make"]
    page.shown()
    assert page.compute.isEnabled() and page.compute.currentData() == "local"
    assert page.compute_note.isHidden()  # nothing about cost
    win.state.locked = True
    page.set_locked(True)
    assert not page.compute.isEnabled()
    win.state.locked = False
    page.set_locked(False)
    assert page.compute.isEnabled()
    monkeypatch.setattr(compute, "runpod_only", lambda: True)
    page.shown()
    assert not page.compute.isEnabled() and page.compute.currentData() == "runpod"
    assert "RunPod" in page.compute_note.text()


def test_the_voices_step_asks_for_an_account_only_to_rent(qtbot, tmp_path, monkeypatch):
    import steno_dictation.service.recommend as rec
    from fake_runpod import FakeRunPod
    from steno_dictation.service import installer

    FakeRunPod().install(monkeypatch)
    monkeypatch.setattr(rec, "engine_installed", lambda spec: True)
    monkeypatch.setattr(installer, "model_downloaded", lambda engine: True)
    win = make_window(qtbot, tmp_path)
    page, state = win.pages["audio"], win.state
    state.system.keys["runpod"] = False
    for choice, asks in (("local", False), ("runpod", True), ("local", False)):
        state.settings["compute"] = choice
        state.settings_changed.emit()
        assert page.missing.isHidden() != asks
    state.settings["compute"] = "runpod"
    state.system.keys["runpod"] = True
    state.settings_changed.emit()
    assert page.missing.isHidden()


# --- Quick start ------------------------------------------------------------------------------
def test_quick_start_writes_a_new_script_when_its_setup_changes(qtbot, tmp_path):
    from test_gui_sweep import _quick_script

    win = make_window(qtbot, tmp_path)
    page = win.pages["quick"]
    page.topic.setPlainText("a warehouse fire")
    page.kind.setCurrentIndex(page.kind.findData("jury_charge"))
    page.minutes.setValue(5)
    _quick_script(win, "quick", "a warehouse fire", words=1000, kind="jury_charge")

    def name():
        return page.plan()["drafts"][0]["name"]

    assert name() == "quick"
    for minutes in (4, 6):
        page.minutes.setValue(minutes)
        assert name() == "quick-2"
    page.minutes.setValue(5)
    for kind in ("literary", "qa"):  # one before it in the alphabet's order, one after
        page.kind.setCurrentIndex(page.kind.findData(kind))
        page.wpm.setValue(200)
        assert name() == "quick-2"
    _quick_script(win, "quick", "a warehouse fire", words=1000, kind="qa", speakers=3)
    for voices, want in ((2, "quick-2"), (3, "quick"), (4, "quick-2")):
        page.voices.setValue(voices)
        assert name() == want


@pytest.mark.parametrize("drafts, variants, asks", [
    ([], [], False),
    ([{"name": "quick"}], [{"draft": "quick"}], False),
    ([{"name": "quick-2"}], [{"draft": "quick-2"}], False),
    ([{"name": "quick"}, {"name": "qa"}], [{"draft": "quick"}], True),
    ([{"name": "quick"}], [{"draft": "quick"}, {"wpm": 200}], True),
    ([{"name": "quick"}], [{"draft": "qa"}], True),
    ([{"name": "quick witness"}], [], True),
])  # fmt: skip
def test_quick_start_knows_its_own_plans_from_yours(qtbot, tmp_path, drafts, variants, asks):
    win = make_window(qtbot, tmp_path)
    win.state.set(("drafts",), drafts)
    win.state.set(("variants",), variants)
    assert win.pages["quick"]._replaces_plans() is asks


def test_enter_doesnt_replace_a_jobs_plans(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    page, asked = win.pages["quick"], []

    def question(parent, title, text, buttons=None, default=None):
        asked.append(default)
        return default

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(win, "start_run", lambda **k: pytest.fail("started"))
    page.topic.setPlainText("a dog bite")
    page.go.click()
    assert asked == [QMessageBox.StandardButton.No]
    assert win.state.get("drafts")[0]["name"] == "qa"


def test_a_ready_made_idea_is_named_until_its_edited(qtbot, tmp_path):
    from steno_dictation.generate.inspirations import random_pick

    win = make_window(qtbot, tmp_path)
    page, pick = win.pages["idea"], random_pick(categories="qa")
    win.state.set(("idea",), "A van hit a fence.", "test")
    assert page.from_library.isHidden()
    page.use_idea(pick.idea)
    assert pick.title in page.from_library.text() and not page.from_library.isHidden()
    win.state.set(("idea",), pick.idea + " In the rain.", "test")
    assert page.from_library.isHidden()


# --- Track progress ---------------------------------------------------------------------------
def test_the_pass_line_says_when_the_marks_differ_and_hover_counts_errors(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtCore import QDateTime, QPointF
    from PySide6.QtWidgets import QToolTip

    from gui_helpers import _progress
    from steno_dictation.grading.grade import grade

    rec = history.Recording("r", wpm=200, category="qa", words=20)
    shown = []
    monkeypatch.setattr(QToolTip, "showText", lambda pos, text: shown.append(text))

    def names(page):
        return [s.name() for s in page.chart.series() if s.name().endswith("%)")]

    for day, text, mark in ((1, "I saw the red car.", 95), (2, "I saw a red car.", 95),
                            (3, "I saw red.", 90)):  # fmt: skip
        g = grade("I saw the red car.", text, history.Rules(pass_percent=mark), words=20)
        history.save(g, text, rec, "", datetime(2026, 10, day, 9, 0))
        page = _progress(qtbot, tmp_path)
        assert names(page) == (["Latest pass mark (90%)"] if day == 3 else ["Pass mark (95%)"])
    for a in page._chart_rows:
        x = QDateTime(a.when).toMSecsSinceEpoch()
        page._hover(QPointF(x, a.accuracy), True)
    counts = [next(ln for ln in t.splitlines() if "%" in ln).split(" · ")[1] for t in shown]
    assert counts == ["0 errors", "1 error", f"{page._chart_rows[2].errors} errors"]


@pytest.mark.parametrize("wrong", [0, 2, 20])
def test_the_chart_reaches_down_to_the_lowest_result(qtbot, tmp_path, wrong):
    from gui_helpers import _progress
    from steno_dictation.grading.grade import grade

    key = " ".join(["word"] * 20)
    text = " ".join(["word"] * (20 - wrong) + ["other"] * wrong)
    history.save(grade(key, text, words=20), text, history.Recording("r", words=20), "",
                 datetime(2026, 10, 1, 9, 0))  # fmt: skip
    page = _progress(qtbot, tmp_path)
    low, y = page._chart_rows[0].accuracy, page.chart.axes()[1]
    assert low == 100 - 5 * wrong
    assert 0 <= y.min() <= min(low, page._chart_rows[0].pass_percent) < y.max() + 1 == 101
    assert low - y.min() <= 10 or low == 100  # and no lower than it needs


def test_an_old_result_whose_grade_fails_is_shown_as_saved_and_not_tried_again(
    qtbot, tmp_path, monkeypatch
):
    from gui_helpers import _progress, _save
    from steno_dictation.gui.pages import progress
    from test_gui_progress import _forget_scores

    _forget_scores(_save(datetime(2026, 10, 1)))
    tries = []
    page = _progress(qtbot, tmp_path)

    def fail(fn, done):
        tries.append(1)
        done(None, OSError("gone"))

    monkeypatch.setattr(progress, "run_in_background", fail)
    page.score_as.setCurrentIndex(page.score_as.findData("exam"))
    page.refresh()
    assert tries == [1] and page.table.rowCount() == 1 and not page._working
    assert "1 can't be graded again, shown as saved" in page.stats.text()


def test_opening_what_isnt_there_says_so(qtbot, tmp_path, monkeypatch):
    """The answer key, report, and summary buttons did nothing if the file was gone."""
    from gui_helpers import _opened_urls, _problem_titles

    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    page.refresh()
    assert not page.summary_btn.isEnabled()  # nothing made yet
    folder = _fake_recording(tmp_path, job=win.state.get("name"))
    summary = win.state.output_dir() / "summary.md"
    summary.write_text("made", encoding="utf-8")
    page.refresh()
    page.summary_btn.click()
    page.folder_btn.click()
    assert opened == [summary, folder] and _problem_titles(win) == []
    page.report_btn.click()  # this recording has none
    assert opened == [summary, folder] and _problem_titles(win) == ["Couldn't open it"]
