"""Set up (checks and one-click installs, Ollama models) and Settings (from
test_gui_pages.py, 2026-12-17). Fixtures: gui_helpers."""

import re
import sys
from dataclasses import replace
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


def _big_card_with_ollama(win, *models):
    from steno_dictation.service.recommend import OllamaStatus
    from steno_dictation.service.system import GpuInfo, Hardware

    win.state.system.hw = Hardware("Windows", "cpu", 8, 16, 32.0,
                                   (GpuInfo(0, "RTX Test", 32.0, "1.0"),))  # fmt: skip
    win.state.system.ollama = OllamaStatus(
        True, "http://127.0.0.1:11434", version="0.12.0",
        models=tuple(SimpleNamespace(name=m) for m in models))  # fmt: skip


def _kill_install(page) -> None:
    if page._proc is not None:
        page._proc.kill()
        page._proc.waitForFinished(5000)


def _ollama_running(win, page):
    from steno_dictation.service.recommend import OllamaStatus

    win.state.system.ollama = OllamaStatus(True, "http://127.0.0.1:11434", version="0.12.0")
    page.refresh()


def _fake_sync(monkeypatch, tmp_path, scripts: dict):
    import os

    from steno_dictation.service import installer

    def sync(engine):
        return installer.Command(sys.executable, ["-c", scripts[engine]], dict(os.environ),
                                 tmp_path, f"Installing the {engine} engine")  # fmt: skip

    monkeypatch.setattr(installer, "engine_sync", sync)


def _slow_pull(monkeypatch):
    """A fake writer download that runs until cancelled; returns the names pulled."""
    import time

    from steno_dictation.service import installer

    pulls = []

    def pull(name, on_progress, host=None, cancelled=lambda: False):
        pulls.append(name)
        on_progress("downloading", 0.25)
        deadline = time.time() + 20
        while not cancelled() and time.time() < deadline:
            time.sleep(0.01)

    monkeypatch.setattr(installer, "pull_model", pull)
    return pulls


# --- Set up -----------------------------------------------------------------------------------


def test_setup_voices_install_ends_while_the_writer_downloads(qtbot, tmp_path, monkeypatch):
    """Each row shows its own progress and keeps its own Cancel."""
    pulls = _slow_pull(monkeypatch)
    _fake_sync(monkeypatch, tmp_path, {"qwen3tts": "print('voices installed', flush=True)"})
    win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    _ollama_running(win, page)
    writer, voices = page.rows["writer"], page.rows["voices"]
    writer.action.click()  # Download the writer
    try:
        qtbot.waitUntil(lambda: writer.status.text() == "downloading: 25%", timeout=5000)
        installed["qwen3tts"] = True
        voices.action.click()  # Install, meanwhile
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
        assert voices.ok and voices.status.text() == "Installed."
        assert writer.status.text() == "downloading: 25%" and writer.action.text() == "Cancel"
        assert not writer.bar.isHidden()
        writer.action.click()  # Cancel still cancels the download
        qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    finally:
        page._cancel_pull = True
        _kill_install(page)
    assert "Cancelled before it finished" in writer.status.text() and len(pulls) == 1


def test_setup_writer_download_cancelled_while_the_voices_install(qtbot, tmp_path, monkeypatch):
    """The install waits for a file the test makes, so no timing decides the order."""
    pulls = _slow_pull(monkeypatch)
    go = tmp_path / "finish"
    install = tmp_path / "install.py"
    install.write_text(
        "import pathlib, sys, time\n"
        "print('downloading torch', flush=True)\n"
        "end = time.time() + 20\n"
        f"while not pathlib.Path({str(go)!r}).exists() and time.time() < end:\n"
        "    time.sleep(0.02)\n"
        "sys.exit(4)\n",
        encoding="utf-8",
    )
    _fake_sync(monkeypatch, tmp_path, {"qwen3tts": f"exec(open({str(install)!r}).read())"})
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _ollama_running(win, page)
    writer, voices = page.rows["writer"], page.rows["voices"]
    voices.action.click()
    try:
        qtbot.waitUntil(lambda: voices.status.text() == "downloading torch", timeout=20000)
        writer.action.click()
        qtbot.waitUntil(lambda: writer.status.text() == "downloading: 25%", timeout=5000)
        writer.action.click()  # Cancel the download
        qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
        assert voices.status.text() == "downloading torch" and voices.action.text() == "Cancel"
        go.touch()
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        page._cancel_pull = True
        _kill_install(page)
    assert "stopped, code 4" in voices.status.text() and voices.action.text() == "Try again"
    assert len(pulls) == 1


@pytest.mark.parametrize("ending", ["fails", "is cancelled", "can't start"])
def test_setup_other_installs_wait_for_the_one_running(qtbot, tmp_path, monkeypatch, ending):
    """A second Install did nothing, and said nothing."""
    from steno_dictation.service import installer

    code = "import sys; sys.exit(4)" if ending == "fails" else "import time; time.sleep(30)"
    _fake_sync(monkeypatch, tmp_path, {"qwen3tts": code})
    if ending == "can't start":
        real = installer.engine_sync
        monkeypatch.setattr(installer, "engine_sync", lambda e: replace(
            real(e), program=str(tmp_path / "missing.exe")))  # fmt: skip
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _ollama_running(win, page)
    voices, others = page.rows["voices"], [page.rows["pictures"], page.rows["gpu_libs"]]
    seen = []
    monkeypatch.setattr("steno_dictation.gui.pages.setup.awake.start", lambda: seen.extend(
        (r.action.isEnabled(), "Wait for" in r.action.toolTip()) for r in others))  # fmt: skip
    try:
        voices.action.click()
        assert seen == [(False, True)] * 2
        assert page.rows["writer"].action.isEnabled()  # Ollama's download is separate
        if ending == "is cancelled":
            assert voices.action.isEnabled() and voices.action.text() == "Cancel"
            voices.action.click()
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _kill_install(page)
    assert all(r.action.isEnabled() and not r.action.toolTip() for r in [voices, *others])


def test_setup_keeps_why_an_install_stopped_until_the_next_try(qtbot, tmp_path, monkeypatch):
    """2026-12-24: the check that follows a failed install wiped its reason at once."""
    code = {"qwen3tts": "import sys; sys.exit(4)"}
    _fake_sync(monkeypatch, tmp_path, code)
    _win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    row = page.rows["voices"]

    def install():
        row.action.click()
        busy = row.status.text()
        try:
            qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
        finally:
            _kill_install(page)
        return busy

    install()
    for _ in range(2):
        page.refresh()  # the check that follows, and every later one
        assert "stopped, code 4" in row.status.text() and row.action.text() == "Try again"
    assert "stopped" not in page.rows["pictures"].status.text()  # its own row only
    assert "stopped" not in install()  # the next try starts clean, and fails too
    installed["qwen3tts"] = True  # installed some other way
    page.refresh()
    assert row.ok and row.status.text() == "Installed."
    installed["qwen3tts"] = False
    page.refresh()
    assert "stopped" not in row.status.text() and row.action.text() == "Install"


def test_setup_keeps_why_a_writer_download_stopped(qtbot, tmp_path, monkeypatch):
    from steno_dictation.llm.base import LLMUnavailable
    from steno_dictation.service import installer
    from steno_dictation.service.recommend import OllamaStatus

    def fail(*a, **k):
        raise LLMUnavailable("Ollama isn't running. Start it, then try again.")

    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(installer, "pull_model", fail)
    _ollama_running(win, page)
    row = page.rows["writer"]
    row.action.click()
    qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    page.refresh()
    assert "Ollama isn't running" in row.status.text() and row.action.text() == "Try again"
    win.state.system.ollama = OllamaStatus(False, "http://127.0.0.1:11434", error="stopped")
    page.refresh()  # the check found out too
    assert "Ollama isn't running" in row.status.text() and row.action.text() == "Try again"

    _slow_pull(monkeypatch)
    _ollama_running(win, page)
    row.action.click()
    try:
        assert "isn't running" not in row.status.text()
        row.action.click()  # Cancel
        qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    finally:
        page._cancel_pull = True
    page.refresh()
    assert "Cancelled before it finished" in row.status.text()
    _big_card_with_ollama(win, "gemma4:e4b")
    page.refresh()
    assert row.ok and row.status.text() == "Downloaded: gemma4:e4b."


def test_setup_can_cancel_a_writer_download_during_a_run(qtbot, tmp_path, monkeypatch):
    pulls = _slow_pull(monkeypatch)
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _ollama_running(win, page)
    row = page.rows["writer"]
    row.action.click()
    try:
        run = SimpleNamespace(active=True)
        page._run_changed(run)
        assert row.action.text() == "Cancel" and row.action.isEnabled()
        assert not page.rows["voices"].action.isEnabled()
        monkeypatch.setattr(type(win.state), "run", run)
        row.action.click()
        qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    finally:
        page._cancel_pull = True
    assert len(pulls) == 1 and not row.action.isEnabled()  # Try again waits for the run


# --- Settings -----------------------------------------------------------------------------------
def test_settings_say_whether_pictures_can_be_drawn(qtbot, tmp_path, monkeypatch):
    import steno_dictation.imagegen as imagegen

    page = make_window(qtbot, tmp_path).pages["settings"]
    monkeypatch.setattr(imagegen, "availability", lambda: (True, ""))
    page.shown_pictures()
    assert page.pictures.text() == "Ready to draw pictures." and page.pictures.toolTip()
    monkeypatch.setattr(imagegen, "availability", lambda: (False, "not installed"))
    page.shown_pictures()
    assert page.pictures.text() == ("Pictures can't be drawn yet: not installed. Until then, "
                                    "videos show a plain title card.")  # fmt: skip


def test_settings_look_at_the_computer_once_and_open_the_jobs_folder(qtbot, tmp_path,
                                                                     monkeypatch):  # fmt: skip
    from steno_dictation.gui.state import OUTPUT_DIR

    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    probes = []
    monkeypatch.setattr(win.state.system, "refresh", lambda: probes.append(1))
    win.state.system.hw, win.state.system.busy = None, True
    page.shown()  # already looking
    win.state.system.busy = False
    page.shown()
    assert probes == [1]
    opened = _opened_urls(monkeypatch)
    (OUTPUT_DIR / "jobs").mkdir(parents=True, exist_ok=True)  # already there: still opens
    page._open_jobs()
    assert opened == [OUTPUT_DIR / "jobs"]


def test_settings_move_the_jobs_out_of_onedrive_in_the_background(qtbot, tmp_path,
                                                                    monkeypatch):  # fmt: skip
    """2026-11-11: jobs from earlier versions are in Documents, often in OneDrive. Settings
    says so, refuses during a run, moves them (copy, check, delete), points the open job and
    the recent jobs at their new place, and offers to close the app (the folder is read at
    start)."""
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation import _paths, jobsfolder
    from steno_dictation.gui.pages.settings import SettingsPage
    from steno_dictation.gui.state import OUTPUT_DIR as old  # tmp_path/outputs (test_gui)

    new = tmp_path / "home" / "Steno Dictation Generator"
    monkeypatch.setattr(_paths, "JOBS_FOLDER_FILE", tmp_path / "data" / "jobs-folder.txt")
    monkeypatch.setattr(_paths, "OUTPUT_DIR_REASON", "earlier")
    monkeypatch.setattr(_paths, "INSTALLED", False)
    monkeypatch.setattr(jobsfolder, "RUN_LOCK", tmp_path / "move-run.lock")
    monkeypatch.setattr(jobsfolder, "usual_folder", lambda: new)
    monkeypatch.setenv("OneDrive", str(tmp_path))
    job = old / "jobs" / "fire" / "job.yaml"
    job.parent.mkdir(parents=True)
    job.write_text("name: fire\n", encoding="utf-8")
    state = _state(tmp_path)
    state.path = job
    state.settings["recent_jobs"] = [str(job), str(tmp_path / "elsewhere.yaml")]
    page = SettingsPage(state)
    qtbot.addWidget(page)
    assert page.jobs_where.text() == str(old)
    assert "OneDrive" in page.jobs_note.text() and str(new) in page.jobs_note.text()
    assert page.move_usual.text() == "Move my jobs out of OneDrive"
    assert page.move_usual.isVisibleTo(page) and page.move_usual.isEnabled()

    state.locked = True  # a run: no moving
    page.set_locked(True)
    assert not page.move_usual.isEnabled() and not page.move_other.isEnabled()
    assert not page.start_move(new)
    assert "Recordings are being made" in page.move_status.text()
    state.locked = False
    page.set_locked(False)
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "x.txt").write_text("x", encoding="utf-8")
    assert not page.start_move(tmp_path / "taken")
    assert "already has files" in page.move_status.text()

    asked = []
    monkeypatch.setattr(QMessageBox, "information",
                        lambda parent, title, text, *a, **k: asked.append(text))  # fmt: skip
    page.move_usual.click()
    # nothing behind it can be used or saved until it's done (2026-12-23)
    assert page._move_dialog.isVisible() and page._move_dialog.isModal() and state.locked
    qtbot.waitUntil(lambda: page._moving is None and bool(asked), timeout=10_000)
    assert (new / "jobs" / "fire" / "job.yaml").read_text(encoding="utf-8") == "name: fire\n"
    assert not old.exists()
    assert state.path == new / "jobs" / "fire" / "job.yaml"
    assert state.settings["recent_jobs"] == [str(state.path), str(tmp_path / "elsewhere.yaml")]
    assert "closes now" in asked[0] and page._move_dialog is None
    # until the app starts again, nothing goes into the old folder
    with pytest.raises(OSError, match="were moved"):
        state.check_can_save()
    assert state.locked and state.save() == new / "jobs" / "fire" / "job.yaml"
    state.path = None  # a job not saved before
    assert new in state.save().parents and not old.exists()
    assert str(new) in page.move_status.text() and "open it again" in page.move_status.text()
    assert "From the next start" in page.jobs_note.text()  # the app still uses the old one
    assert not page.move_usual.isVisibleTo(page) and not page.move_other.isEnabled()
    assert not page.move_bar.isVisibleTo(page)


def test_settings_show_a_jobs_folder_set_by_the_environment_as_fixed(qtbot, tmp_path,
                                                                     monkeypatch):  # fmt: skip
    from steno_dictation import _paths
    from steno_dictation.gui.pages.settings import SettingsPage

    monkeypatch.setattr(_paths, "OUTPUT_DIR_REASON", "env")
    page = SettingsPage(_state(tmp_path))
    qtbot.addWidget(page)
    assert "STENO_OUTPUT_DIR" in page.jobs_note.text()
    assert not page.move_usual.isVisibleTo(page) and not page.move_other.isVisibleTo(page)


def test_review_offers_record_only_for_an_earlier_script(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["review"]
    page.open_earlier(_script(tmp_path / "elsewhere"))
    assert page.record_btn.isVisibleTo(page)
    _draft(win, "qa-1")
    page.list.setCurrentRow(0)  # this job's own draft: it's recorded from Voices & speed
    assert page.viewer.path.parent.name == "qa-1" and not page.record_btn.isVisibleTo(page)


def test_voices_page_lists_the_recordings_and_how_many_more(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["audio"]
    win.state.set(("variants",), [{"draft": f"qa-{i % 3 + 1}", "wpm": 200 + i} for i in range(7)])
    win.state.validate()
    page._update()
    assert page.summary.text().startswith("7 recordings: qa-1 at 200 WPM, qa-2 at 201 WPM")
    assert page.summary.text().endswith(", and 1 more.") and page.next_btn.isEnabled()
    win.state.set(("variants",), [{"draft": "qa-2", "wpm": 200, "method": "actual"}])
    win.state.validate()
    page._update()
    assert page.summary.text() == "1 recording: qa-2 at 200 WPM in actual words."


def test_write_button_counts_what_will_be_written_and_names_the_writer(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _draft(win, "qa-1")
    page = win.pages["scripts"]
    win.state.set(("llm",), {"provider": "ollama", "model": "gemma4:e4b"})
    page._update_action()
    assert page.write_btn.text() == "Write 2 scripts with gemma4:e4b"
    assert "qa-2, qa-3" in page.write_btn.toolTip() and page.write_btn.isEnabled()
    page.rewrite.setChecked(True)
    assert page.write_btn.text() == "Write 3 scripts with gemma4:e4b"
    assert "qa-1, qa-2, qa-3" in page.write_btn.toolTip()


def test_setup_without_the_installer_tool_offers_no_install(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import installer

    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    r = page.rows
    monkeypatch.setattr(installer, "uv_available", lambda: False)  # a broken install
    page.refresh()
    assert "The installer tool is missing: reinstall the app." in r["voices"].status.text()
    assert r["voices"].action.isHidden() and r["pictures"].action.isHidden()


def test_setup_is_ready_when_everything_is_there(qtbot, tmp_path, monkeypatch):
    import steno_dictation.imagegen as imagegen
    import steno_dictation.service.preflight as pf
    from steno_dictation.service import installer

    win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    r = page.rows
    monkeypatch.setattr(installer, "model_downloaded", lambda engine: True)
    monkeypatch.setattr(imagegen, "availability", lambda: (True, ""))
    monkeypatch.setattr(pf, "_free_gb", lambda path: 500.0)
    installed["qwen3tts"] = True
    _big_card_with_ollama(win, "gemma4:26b", "llama3:8b")
    page.refresh()
    assert r["writer"].ok and r["writer"].status.text() == "Downloaded: gemma4:26b."
    assert r["voice_model"].ok and r["voice_model"].status.text() == "Downloaded."
    assert r["pictures"].status.text().startswith("Installed")
    assert "500 GB free" in r["disk"].status.text() and "Free some" not in r["disk"].status.text()
    assert page.ready() and page.done()


def test_setup_offers_the_writer_size_that_suits_the_card(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import installer

    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _big_card_with_ollama(win)
    page.refresh()
    name, _ = installer.recommended_writer(32.0)
    assert page.rows["writer"].action.text() == "Download" and not page.ready()
    assert page.writer_pick.currentData() == name and page.writer_pick.isVisibleTo(page)
    names = [page.writer_pick.itemData(i) for i in range(page.writer_pick.count())]
    other = next(n for n in names if n != name)
    page.writer_pick.setCurrentIndex(names.index(other))
    page.writer_pick.activated.emit(names.index(other))  # picked by the person
    page.refresh()  # the person's own pick wins over the suggestion
    assert page.writer_pick.currentData() == other


def test_setup_offers_no_downloads_while_a_job_runs(qtbot, tmp_path, monkeypatch):
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    _big_card_with_ollama(win)
    page.refresh()
    r = page.rows
    page._run_changed(SimpleNamespace(active=True))
    assert not r["writer"].action.isEnabled() and not r["voices"].action.isEnabled()
    page._run_changed(SimpleNamespace(active=False))
    assert r["writer"].action.isEnabled()


def test_setup_install_that_ends_well_says_nothing_about_stopping(qtbot, tmp_path, monkeypatch):
    seen = []
    script = "import os; print(os.environ.get('STENO_TEST_FLAG', 'missing'), flush=True)"
    _fake_sync(monkeypatch, tmp_path, {"qwen3tts": script})
    monkeypatch.setenv("STENO_TEST_FLAG", "passed through")
    win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    row = page.rows["voices"]
    show = row.status.setText
    row.status.setText = lambda text: (seen.append(text), show(text))  # what the row showed
    row.action.click()
    qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    assert "passed through" in seen  # the installer gets its environment
    assert "stopped" not in row.status.text()  # finished fine, though not installed (fake)
    page._output()  # a late read after it ended: ignored


def test_an_install_that_cant_start_says_so_and_can_be_tried_again(qtbot, tmp_path, monkeypatch):
    """Antivirus blocked it, say: Qt reports that only as an error, never as finished, so the row
    used to stay busy for good with nothing in the log (2026-11-07 audit)."""
    from steno_dictation.service import installer

    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    cmd = installer.Command(str(tmp_path / "no-such-program.exe"), [], {}, tmp_path,
                            "Installing the voices", tmp_path / "done")  # fmt: skip
    page._run("voices", cmd)
    qtbot.waitUntil(lambda: page._proc is None, timeout=10000)
    assert page._busy_row is None and not page.rows["voices"].busy
    text = (tmp_path / "logs" / "setup.log").read_text(encoding="utf-8")
    assert "couldn't start" in text and "stopped (exit code -1" in text
    assert re.search(r"\d\d:\d\d:\d\d .*couldn't start", text)  # each with its time
    assert re.search(r"\d\d:\d\d:\d\d .*stopped \(exit code -1", text)


def test_setup_log_moves_aside_only_between_installs(tmp_path, monkeypatch):
    """Lines from a running install must stay together, however big the file has got."""
    from steno_dictation.gui.pages import setup

    monkeypatch.setattr(setup, "LOG_DIR", tmp_path / "new" / "logs")
    monkeypatch.setattr(setup, "SETUP_LOG_MAX", 50)
    log, older = tmp_path / "new" / "logs" / "setup.log", tmp_path / "new" / "logs" / "setup.log.1"
    setup.setup_log("Installing the voices", new=True)
    setup.setup_log("x" * 100 + "\n")  # a line of output, past the limit
    assert not older.exists()
    assert log.read_text(encoding="utf-8").endswith("Installing the voices\n" + "x" * 100 + "\n")
    setup.setup_log("Installing the pictures", new=True)
    assert "x" * 100 in older.read_text(encoding="utf-8")
    text = log.read_text(encoding="utf-8")
    assert "Installing the pictures" in text and "voices" not in text
    assert re.match(r"\n\d{4}-\d\d-\d\d \d\d:\d\d:\d\d Installing", text)  # a section has a time
    setup.setup_log("small\n", new=True)  # under the limit again: added to it
    text = log.read_text(encoding="utf-8")
    assert "small" in text and "pictures" in text


def test_a_new_recording_uses_the_first_draft_set(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    voices = win.pages["audio"]
    win.state.set(("drafts",), [{"count": 1}, {"name": "qa", "count": 2}, {"name": "b"}], "undo")
    assert voices._new_take() == {"draft": "qa", "wpm_locked": True}  # at the set's speed
    win.state.set(("drafts",), [], "undo")
    assert voices._new_take() == {"wpm": 225}


def test_scripts_being_edited_are_saved_before_the_jobs_move(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    from steno_dictation import jobsfolder
    from steno_dictation.gui.pages.settings import SettingsPage

    monkeypatch.setattr(jobsfolder, "problem", lambda source, dest: None)
    page = SettingsPage(_state(tmp_path))
    qtbot.addWidget(page)
    saves = []
    viewer = SimpleNamespace(modified=True, save=lambda: bool(saves.append(1)))  # it fails
    monkeypatch.setattr(page, "window", lambda: SimpleNamespace(viewers=lambda: [viewer]))
    for answer in (QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save):
        monkeypatch.setattr(QMessageBox, "question", lambda *a, r=answer, **k: r)
        assert not page.start_move(tmp_path / "new")
    assert saves == [1] and page._moving is None and not page.state.locked


def test_the_move_window_stays_until_the_move_has_stopped(qtbot, tmp_path):
    from PySide6.QtWidgets import QProgressBar, QPushButton, QWidget

    from steno_dictation.gui.pages.settings import _MoveDialog

    parent, asked = QWidget(), []
    qtbot.addWidget(parent)
    dialog = _MoveDialog(parent, tmp_path, QProgressBar(), QPushButton("Cancel"),
                         lambda: asked.append(1))  # fmt: skip
    dialog.open()
    dialog.reject()  # Esc
    dialog.close()  # X
    assert asked == [1, 1] and dialog.isVisible()
    dialog.finish()
    assert not dialog.isVisible()
