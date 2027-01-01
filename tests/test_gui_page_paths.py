"""Set up, Settings, and Pick a topic: the paths fewer people take (a RunPod-only install, an
install refused or repaired, a key that can't be saved, a jobs move that fails, sources added
from dialogs or dropped on the page). Shares gui_helpers' fixtures (dialogs answered, nothing
real reached)."""

import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from gui_helpers import _setup_page, fake_service, isolated, make_window  # noqa: E402, F401


# --- Set up -------------------------------------------------------------------------------------
def _quick(tmp_path, what="Installing", code=0):
    from steno_dictation.service import installer

    return installer.Command(sys.executable, ["-c", f"raise SystemExit({code})"],
                             dict(os.environ), tmp_path, what)  # fmt: skip


def _waiting(tmp_path, what="Installing the voices"):
    """An install that runs until the test makes its ``go`` file (or 20 s pass)."""
    from steno_dictation.service import installer

    go = tmp_path / "go"
    script = tmp_path / "wait.py"
    script.write_text(
        "import pathlib, time\n"
        "print('working', flush=True)\n"
        "end = time.time() + 20\n"
        f"while not pathlib.Path({str(go)!r}).exists() and time.time() < end:\n"
        "    time.sleep(0.02)\n",
        encoding="utf-8",
    )
    cmd = installer.Command(sys.executable, [str(script)], dict(os.environ), tmp_path, what)
    return cmd, go


def _end_install(page) -> None:
    if page._proc is not None:
        page._proc.kill()
        page._proc.waitForFinished(5000)


@pytest.fixture
def runpod_only(monkeypatch, tmp_path):
    """An installed copy whose Setup was told RunPod only: no graphics card libraries."""
    from steno_dictation.service import compute, installer

    monkeypatch.setattr(installer, "installed_mode", lambda: True)
    monkeypatch.setattr(compute, "local_gpu_installed", lambda: False)
    monkeypatch.setattr(compute, "choices_path", lambda: tmp_path / "setup-choices.txt")


def test_setup_on_a_runpod_only_copy_needs_nothing_and_offers_graphics_card_support(
    qtbot, tmp_path, monkeypatch, runpod_only
):
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    r = page.rows
    assert not r["gpu_libs"].isHidden() and r["gpu_libs"].action.text() == "Add"
    assert r["gpu_libs"].status.text().startswith("Not installed: Setup was told to use RunPod")
    for key in ("ollama", "writer", "voices", "voice_model", "pictures"):
        assert r[key].status.text().startswith("Not needed for RunPod only"), key
    assert page.writer_pick.isHidden() and page.ready() and page.done()


def test_adding_graphics_card_support_says_restart_and_remembers_both(
    qtbot, tmp_path, monkeypatch, runpod_only
):
    from steno_dictation.service import compute, installer

    ran = []
    monkeypatch.setattr(installer, "local_gpu_sync", lambda: ran.append(1) or _quick(
        tmp_path, "Adding graphics card support"))  # fmt: skip
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    row = page.rows["gpu_libs"]
    row.action.click()
    try:
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _end_install(page)
    assert ran == [1] and compute.setup_choices()["compute"] == "both"
    assert row.ok and row.status.text().startswith("Added. Restart the app")
    assert not page.rows["voices"].status.text().startswith("Not needed")  # this PC's rows now
    row.action.click()  # the button still adds it (again), not something else
    try:
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _end_install(page)
    assert ran == [1, 1]


@pytest.mark.parametrize("uv, action", [(True, "Repair"), (False, "")])
def test_setup_offers_to_repair_an_unfinished_voices_install(qtbot, tmp_path, monkeypatch,
                                                             uv, action):  # fmt: skip
    from steno_dictation.service import installer

    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(installer, "engine_state", lambda engine: "repair")
    monkeypatch.setattr(installer, "uv_available", lambda: uv)
    page.refresh()
    row = page.rows["voices"]
    assert row.status.text().startswith("Needs installing again") and not row.ok
    assert row.action.text() == action
    assert ("The installer tool is missing" in row.status.text()) == (not uv)


def test_pictures_with_the_engine_ready_download_only_the_model(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import installer

    asked = []
    monkeypatch.setattr(installer, "engine_ready", lambda engine: True)
    monkeypatch.setattr(installer, "engine_sync", lambda e: pytest.fail("installed again"))
    monkeypatch.setattr(installer, "model_download", lambda e: asked.append(e) or _quick(
        tmp_path, "Downloading the picture model"))  # fmt: skip
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    page.rows["pictures"].action.click()
    try:
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _end_install(page)
    assert asked == ["imagegen"]


def test_one_install_at_a_time_and_cancel_says_it_continues_later(qtbot, tmp_path, monkeypatch):
    _win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    cmd, _go = _waiting(tmp_path)
    voices, pictures = page.rows["voices"], page.rows["pictures"]
    page._run("voices", cmd)
    try:
        qtbot.waitUntil(lambda: voices.status.text() == "working", timeout=20000)
        page._run("pictures", _quick(tmp_path))  # a second one while the first runs: ignored
        assert page._busy_row == "voices" and not pictures.busy
        voices.action.click()  # Cancel
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _end_install(page)
    assert "Cancelled before it finished. Press the button again" in voices.status.text()
    assert "setup.log" not in voices.status.text()
    log = (tmp_path / "logs" / "setup.log").read_text(encoding="utf-8")
    assert "Installing the voices: cancelled" in log
    page._cancel()  # nothing running: nothing to cancel


def test_the_setup_log_never_stops_an_install(tmp_path, monkeypatch):
    from steno_dictation.gui.pages import setup

    blocker = tmp_path / "a-file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(setup, "LOG_DIR", blocker / "logs")  # its folder can't be made
    setup.setup_log("Installing the voices", new=True)
    setup.setup_log("a line\n")
    assert blocker.read_text(encoding="utf-8") == "x"


# --- Settings: keys -----------------------------------------------------------------------------
def _paste_key(monkeypatch, value):
    """Answer the key dialog: paste ``value``, press Save once; returns the notes shown."""
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit

    notes = []

    def paste(dlg):
        dlg.findChildren(QLineEdit)[0].setText(value)
        dlg.findChildren(QDialogButtonBox)[0].accepted.emit()
        notes.append(" ".join(lb.text() for lb in dlg.findChildren(QLabel)))
        return dlg.result()

    monkeypatch.setattr(QDialog, "exec", paste)
    return notes


@pytest.mark.parametrize("error, says", [
    (ValueError("whitespace"), "That key has a space or line break in it. Copy it again, whole."),
    (PermissionError(13, "Access is denied"), "Couldn't save it."),
])  # fmt: skip
def test_a_key_that_cant_be_saved_says_why_and_saves_nothing(qtbot, tmp_path, monkeypatch,
                                                             error, says):  # fmt: skip
    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    refreshed = []
    monkeypatch.setattr(win.state.system, "refresh", lambda: refreshed.append(1))

    def refuse(provider, value):
        raise error

    monkeypatch.setattr(page, "store_key", refuse)
    notes = _paste_key(monkeypatch, "sk-ant-" + "k" * 32)
    assert not page.ask_key("anthropic", "Claude")
    assert says in notes[0] and refreshed == []
    assert "Errno" not in notes[0] and "k" * 32 not in notes[0]


def test_a_keys_folder_that_cant_be_made_shows_a_problem(qtbot, tmp_path, monkeypatch):
    import steno_dictation.credentials as credentials
    import steno_dictation.gui.problems as problems
    import steno_dictation.gui.widgets as widgets

    def refuse():
        raise PermissionError(13, "Access is denied")

    shown, revealed = [], []
    monkeypatch.setattr(credentials, "init_keys_file", refuse)
    monkeypatch.setattr(problems, "show_problem", lambda parent, title, e: shown.append(title))
    monkeypatch.setattr(widgets, "reveal", revealed.append)
    make_window(qtbot, tmp_path).pages["settings"].open_keys_folder()
    assert shown == ["Couldn't make the keys folder"] and revealed == []


# --- Settings: where jobs are saved ------------------------------------------------------------
def _settings(qtbot, tmp_path, monkeypatch, reason="earlier", installed=False):
    from steno_dictation import _paths, jobsfolder
    from steno_dictation.gui.pages.settings import SettingsPage
    from steno_dictation.gui.state import AppState

    monkeypatch.setattr(_paths, "JOBS_FOLDER_FILE", tmp_path / "data" / "jobs-folder.txt")
    monkeypatch.setattr(_paths, "OUTPUT_DIR_REASON", reason)
    monkeypatch.setattr(_paths, "INSTALLED", installed)
    for var in _paths.ONEDRIVE_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(jobsfolder, "usual_folder", lambda: tmp_path / "usual")
    state = AppState(fake_service("done", tmp_path))
    page = SettingsPage(state)
    qtbot.addWidget(page)
    return state, page


def test_jobs_from_documents_outside_onedrive_get_a_plain_note(qtbot, tmp_path, monkeypatch):
    _state, page = _settings(qtbot, tmp_path, monkeypatch)
    usual = tmp_path / "usual"
    assert page.jobs_note.text() == (f"Earlier versions saved jobs in Documents. New installs use "
                                     f"{usual}; you can move your jobs there.")  # fmt: skip
    assert page.jobs_note.property("tone") is None
    assert page.move_usual.text() == "Move my jobs to the usual folder"


def test_an_installed_copy_says_where_earlier_jobs_were_left(qtbot, tmp_path, monkeypatch):
    from steno_dictation import _paths

    old = tmp_path / "Documents" / "Steno Dictation Generator"
    (old / "jobs" / "fire").mkdir(parents=True)
    monkeypatch.setattr(_paths, "earlier_jobs_folder", lambda: old)
    _state, page = _settings(qtbot, tmp_path, monkeypatch, reason="default", installed=True)
    assert page.jobs_note.text() == f"Jobs from an earlier version are still in {old}."
    (old / "jobs" / "fire").rmdir()  # nothing left there: nothing to say
    page._show_jobs_folder()
    assert page.jobs_note.isHidden()


def test_choosing_a_folder_moves_the_jobs_into_a_folder_of_their_own(qtbot, tmp_path,
                                                                     monkeypatch):  # fmt: skip
    from PySide6.QtWidgets import QFileDialog

    _state, page = _settings(qtbot, tmp_path, monkeypatch)
    moves, answers = [], ["", str(tmp_path / "D")]
    (tmp_path / "D").mkdir()
    (tmp_path / "D" / "photos.txt").write_text("x", encoding="utf-8")  # not empty
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: answers.pop(0))
    monkeypatch.setattr(page, "start_move", moves.append)
    page.move_other.click()  # cancelled: nothing moves
    assert moves == []
    page.move_other.click()
    assert moves == [tmp_path / "D" / "Steno Dictation Generator"]


def test_a_move_can_be_cancelled_while_it_runs(qtbot, tmp_path, monkeypatch):
    _state, page = _settings(qtbot, tmp_path, monkeypatch)
    page._cancel_move()  # nothing moving: nothing to say
    assert page.move_status.text() == ""
    page._moving = moving = threading.Event()
    page._cancel_move()
    assert moving.is_set() and page.move_status.text() == "Cancelling…"


@pytest.mark.parametrize("plain", [True, False])
def test_a_failed_move_says_the_jobs_stayed_where_they_were(qtbot, tmp_path, monkeypatch, plain):
    from steno_dictation import jobsfolder

    state, page = _settings(qtbot, tmp_path, monkeypatch)
    state.path = tmp_path / "outputs" / "jobs" / "fire" / "job.yaml"
    page._moving = threading.Event()
    error = (jobsfolder.MoveCancelled("Cancelled: your jobs are still where they were.") if plain
             else PermissionError(13, "Access is denied"))  # fmt: skip
    page._move_finished(error, (tmp_path / "outputs", tmp_path / "usual"))
    text = page.move_status.text()
    assert page._moving is None and page.move_status.property("tone") == "danger"
    assert text.startswith("Your jobs weren't moved; they're still where they were.") != plain
    assert "Errno" not in text
    assert state.path == tmp_path / "outputs" / "jobs" / "fire" / "job.yaml"  # not rebased


def test_after_a_move_the_app_closes_and_names_files_left_behind(qtbot, tmp_path,
                                                                          monkeypatch):  # fmt: skip
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation import jobsfolder

    state, page = _settings(qtbot, tmp_path, monkeypatch)
    source, dest = tmp_path / "outputs", tmp_path / "usual"
    state.path = None  # no job file yet
    state.settings["recent_jobs"] = [str(source / "jobs" / "a" / "job.yaml")]
    closed = []
    monkeypatch.setattr(page, "window", lambda: SimpleNamespace(close=lambda: closed.append(1)))
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    page._move_finished(jobsfolder.Moved(dest, 3, 100, [source / "jobs" / "locked.wav"]),
                        (source, dest))  # fmt: skip
    assert state.path is None
    assert state.settings["recent_jobs"] == [str(dest / "jobs" / "a" / "job.yaml")]
    assert f"1 old file(s) couldn't be deleted; delete {source} yourself." in (
        page.move_status.text())  # fmt: skip
    # never "later": the app would go on saving into the old folder
    assert closed == [1] and "The app closes now" in told[0]


def test_files_only_the_old_folder_has_are_never_called_leftovers(qtbot, tmp_path, monkeypatch):
    """2027-01-01: "delete the old folder yourself" would have deleted a grade's only copy."""
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation import jobsfolder

    _, page = _settings(qtbot, tmp_path, monkeypatch)
    source, dest = tmp_path / "outputs", tmp_path / "usual"
    monkeypatch.setattr(page, "window", lambda: SimpleNamespace(close=lambda: None))
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    grade, wav = source / "practice" / "grade.json", source / "jobs" / "locked.wav"
    page._move_finished(jobsfolder.Moved(dest, 3, 100, [grade, wav], not_copied=[grade]),
                        (source, dest))  # fmt: skip
    for text in (page.move_status.text(), told[0]):
        assert str(grade.relative_to(source)) in text and "before you delete" in text
        assert "locked.wav" not in text and "yourself" not in text


# --- Pick a topic: adding sources -------------------------------------------------------------
def _sources(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    return win, win.pages["idea"].sources


def test_a_web_page_source_is_added_trimmed_and_never_blank(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    win, editor = _sources(qtbot, tmp_path)
    answers = [("https://example.com/x", False), ("   ", True),
               ("  https://example.com/a  ", True)]  # fmt: skip
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: answers.pop(0))
    for _ in range(3):
        editor.add_url()
    assert win.state.get("sources") == [{"url": "https://example.com/a"}]


def test_a_file_source_is_added_from_the_file_dialog(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    win, editor = _sources(qtbot, tmp_path)
    notes = tmp_path / "notes.txt"
    notes.write_text("x", encoding="utf-8")
    answers = [("", ""), (str(notes), "")]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: answers.pop(0))
    editor.add_file()  # cancelled
    assert not win.state.get("sources")
    editor.add_file()
    assert win.state.get("sources") == [{"file": str(notes.resolve())}]


def test_pasted_source_text_is_kept_as_pasted_unless_blank(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    win, editor = _sources(qtbot, tmp_path)
    answers = [("A story.", False), ("\n  \n", True), ("  A story.\n", True)]
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: answers.pop(0))
    for _ in range(3):
        editor.add_text()
    assert win.state.get("sources") == [{"text": "  A story.\n"}]


def _drop_events(paths):
    """A drag entering the page and the drop, carrying ``paths``; neither accepted yet."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    events = []
    for _ in range(2):  # (a drag-enter event is a drop event to the page's handlers)
        e = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.NoButton,
                       Qt.KeyboardModifier.NoModifier)  # fmt: skip
        e.ignore()
        events.append(e)
    return (*events, mime)


def test_files_dropped_on_the_topic_page_become_sources(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    notes = tmp_path / "case.md"
    notes.write_text("x", encoding="utf-8")
    enter, drop, _mime = _drop_events([notes])
    page.dragEnterEvent(enter)
    assert enter.isAccepted()
    page.dropEvent(drop)
    assert drop.isAccepted() and win.state.get("sources") == [{"file": str(notes.resolve())}]


def test_nothing_can_be_dropped_on_the_topic_page_during_a_run(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    notes = tmp_path / "case.md"
    notes.write_text("x", encoding="utf-8")
    win.state.locked = True
    enter, drop, _mime = _drop_events([notes])
    page.dragEnterEvent(enter)
    page.dropEvent(drop)
    assert not enter.isAccepted() and not drop.isAccepted()
    assert not win.state.get("sources")


def test_only_local_files_count_as_dropped():
    from PySide6.QtCore import QMimeData, QUrl

    from steno_dictation.gui.pages.idea import IdeaPage

    mime = QMimeData()
    mime.setUrls([QUrl("https://example.com/a"), QUrl.fromLocalFile(str(Path.cwd() / "x.txt"))])
    event = SimpleNamespace(mimeData=lambda: mime)
    assert IdeaPage._dropped(event) == [Path.cwd() / "x.txt"]
    assert IdeaPage._dropped(SimpleNamespace(mimeData=lambda: QMimeData())) == []
