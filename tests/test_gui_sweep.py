"""Bugs found by the 2026-11-11 pre-release sweep (GUI and service), each pinned by a test.
Shares gui_helpers' fixtures (dialogs answered, nothing real reached)."""

import yaml

from gui_helpers import (  # noqa: E402, F401
    _answer_questions,
    _fake_recording,
    _job_file,
    fake_service,
    isolated,
    make_window,
)


def test_a_grade_is_saved_under_the_recording_it_was_made_against(qtbot, tmp_path):
    """Grade A, pick B in the list, Save: the grade shown is worked out again against B, and
    that is what's saved (2026-12-24; before, A's stayed on screen beside B's name)."""
    from steno_dictation.grading import history

    a = _fake_recording(tmp_path, name="alpha")
    b = _fake_recording(tmp_path, name="beta")
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    win.navigate("grade")
    page.recording.setCurrentIndex(page.recording.findData(str(a)))
    page.recording.activated.emit(page.recording.currentIndex())
    page.transcript.setPlainText("Q. Where were you on the night of the fire?\nA. I was home.\n")
    page.run_grade()
    assert page._graded.folder == str(a)
    page.recording.setCurrentIndex(page.recording.findData(str(b)))
    page.recording.activated.emit(page.recording.currentIndex())
    page.save_result()
    (saved,) = history.attempts()
    assert saved.recording.folder == str(b) and saved.recording.title == (
        history.Recording.from_take(b).title)  # fmt: skip


def test_grade_starts_on_the_newest_recording_not_the_last_by_name(qtbot, tmp_path):
    import os

    win = make_window(qtbot, tmp_path)
    job = win.state.get("name")
    old = _fake_recording(tmp_path, job=job, name="zz-older")
    new = _fake_recording(tmp_path, job=job, name="aa-newer")
    os.utime(old / "zz-older.wav", (1_000_000_000, 1_000_000_000))
    page = win.pages["grade"]
    page._fill_recordings()
    assert page.recording.currentData() == str(new)


def _quick_script(win, name: str, idea: str, kind="qa", words=1125, speakers=3) -> None:
    d = win.state.output_dir() / "scripts" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "script.txt").write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    (d / "made-from.yaml").write_text(
        yaml.safe_dump({"idea": idea, "kind": kind, "words": words, "speakers": speakers}),
        encoding="utf-8",
    )


def test_quick_start_with_a_new_topic_writes_a_new_script(qtbot, tmp_path):
    """The run skips a draft whose script exists, so a second Quick start used to reuse the
    first topic's script (and recording)."""
    win = make_window(qtbot, tmp_path)
    page = win.pages["quick"]
    page.topic.setPlainText("a warehouse fire")
    assert page.plan()["drafts"][0]["name"] == "quick"
    _quick_script(win, "quick", "a warehouse fire", words=page.minutes.value() * page.wpm.value(),
                  speakers=page.voices.value())  # fmt: skip
    assert page.plan()["drafts"][0]["name"] == "quick"  # same setup: carry on with it
    page.topic.setPlainText("a medical malpractice case")
    plan = page.plan()
    assert plan["drafts"][0]["name"] == "quick-2"
    assert plan["variants"] == [{"draft": "quick-2", "wpm_locked": True}]  # at its speed


def test_quick_start_shows_the_topic_edited_in_step_1(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["quick"]
    win.state.set(("idea",), "a dog bite", "page:idea")
    assert page.topic.toPlainText() == "a dog bite"
    page.topic.setPlainText("a dog bite at the park")  # typing here isn't overwritten
    win.state.set(("guidance",), "short answers", "page:idea")
    assert page.topic.toPlainText() == "a dog bite at the park"


def test_quick_start_asks_before_replacing_a_jobs_own_plans(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)  # the default job plans the qa set
    started = []
    monkeypatch.setattr(win, "start_run", lambda **k: started.append(k) or True)
    page = win.pages["quick"]
    page.topic.setPlainText("a warehouse fire")
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    page.go.click()
    assert asked == ["Replace this job's plans?"] and not started
    assert win.state.get("drafts")[0]["name"] == "qa"
    page.go.click()  # Yes
    assert started and win.state.get("drafts")[0]["name"] == "quick"
    asked.clear()
    page.go.click()  # its own plans now: no question
    assert asked == []


def test_one_undo_brings_back_the_plans_quick_start_replaced(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    monkeypatch.setattr(win, "start_run", lambda **k: True)
    before = yaml.safe_dump(win.state.job)
    page = win.pages["quick"]
    page.topic.setPlainText("a barn fire")
    page.video.setChecked(True)
    page.go.click()
    after = yaml.safe_dump(win.state.job)
    assert win.state.get("drafts")[0]["name"] == "quick" and win.state.get("video") is True
    win.state.undo()
    assert yaml.safe_dump(win.state.job) == before
    win.state.redo()
    assert yaml.safe_dump(win.state.job) == after


def test_step_1_warnings_dont_carry_over_to_a_new_job(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    page.crowded.set_text("too many uses")
    page.conflict.set_text("testify conflicts with testimony")
    win.state.new()
    assert page.crowded.isHidden() and page.conflict.isHidden()


def test_a_copied_job_folder_saves_into_its_own_folder(qtbot, tmp_path):
    """A job.yaml copied with its folder still names the original job; Save went there."""
    import steno_dictation.gui.state as state_mod

    win = make_window(qtbot, tmp_path)
    jobs = state_mod.OUTPUT_DIR / "jobs"
    original = jobs / "fire-drill" / "job.yaml"
    original.parent.mkdir(parents=True)
    _job_file(win, original, "fire-drill")
    copy = jobs / "fire-drill-copy" / "job.yaml"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(original.read_bytes())
    before = original.read_text(encoding="utf-8")
    win.state.open(copy)
    assert win.state.get("name") == "fire-drill-copy"
    win.state.set(("idea",), "changed in the copy")
    win.state.save()
    assert original.read_text(encoding="utf-8") == before
    assert "changed in the copy" in copy.read_text(encoding="utf-8")


def test_an_example_opened_twice_becomes_a_second_job(qtbot, tmp_path):
    import steno_dictation.gui.state as state_mod

    win = make_window(qtbot, tmp_path)
    example = _job_file(win, tmp_path / "demo.yaml", "demo-qa")
    (state_mod.OUTPUT_DIR / "jobs" / "demo-qa").mkdir(parents=True)  # opened and run before
    win.state.open(example, template=True)
    assert win.state.get("name") == "demo-qa-2"


def test_renaming_a_job_to_another_jobs_name_is_refused(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    import steno_dictation.gui.state as state_mod

    win = make_window(qtbot, tmp_path)
    (state_mod.OUTPUT_DIR / "jobs" / "taken").mkdir(parents=True)
    told = []
    monkeypatch.setattr(QInputDialog, "exec", lambda self: 1)
    monkeypatch.setattr(QInputDialog, "textValue", lambda self: "taken")
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[1]))
    name = win.state.get("name")
    win.rename_job()
    assert win.state.get("name") == name and told == ["Rename the job"]
    monkeypatch.setattr(QInputDialog, "textValue", lambda self: "free name")
    win.rename_job()
    assert win.state.get("name") == "free-name"


def test_a_renamed_tag_stays_picked(qtbot, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from steno_dictation.gui import grading_widgets as gw

    picker = gw.TagPicker()
    qtbot.addWidget(picker)
    picker.set_names(["Serious", "Quick"])
    picker._buttons["Serious"].setChecked(True)

    class Renamed:
        renamed, deleted = {"Serious": "Exam"}, []

        def __init__(self, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(gw, "ManageTags", Renamed)
    monkeypatch.setattr(gw.history, "tag_names", lambda: ["Exam", "Quick"])
    picker._manage()
    assert picker.selected() == ["Exam"]


def _typing_into(widget, text: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    widget.window().show()
    widget.window().activateWindow()
    widget.setFocus(Qt.FocusReason.MouseFocusReason)
    QApplication.processEvents()
    widget.selectAll()
    QTest.keyClicks(widget, text)


def test_removing_a_chip_while_its_count_is_typed_keeps_counts_on_their_words(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QLineEdit

    from steno_dictation.gui import widgets

    monkeypatch.setattr(widgets.ChipInput, "_check_pending", lambda self: None)  # no WordNet
    state = make_window(qtbot, tmp_path).state
    state.set(("include",), [{"term": t, "min": 2} for t in ("alpha", "beta", "gamma")])
    chips = widgets.ChipInput(state, ("include",), True, "x", "page:idea")
    qtbot.addWidget(chips)
    chips.refresh()
    _typing_into(chips.chips.findChildren(QLineEdit)[1], "3")  # beta: 3, no Enter
    chips._remove(1)  # then beta's X
    assert state.get("include") == [{"term": "alpha", "min": 2}, {"term": "gamma", "min": 2}]


def test_saving_takes_the_value_still_being_typed(qtbot, tmp_path):
    from steno_dictation.gui.app import commit_typing

    win = make_window(qtbot, tmp_path)
    box = win.pages["scripts"].seed.editors["seed"].widget  # saves when editing finishes
    win.navigate("scripts")
    _typing_into(box, "1234")
    commit_typing()
    assert win.state.get("seed") == 1234


def test_opening_another_job_asks_about_unsaved_script_edits(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from gui_helpers import _draft

    win = make_window(qtbot, tmp_path)
    win.state._set_dirty(False)
    viewer = win.pages["review"].viewer
    viewer.set_path(_draft(win) / "script.txt")
    viewer.text.setPlainText("Q. Changed?\nA. Yes.\n")
    other = _job_file(win, tmp_path / "other.yaml", "other-job")
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.Cancel)
    win.open_job(other)
    assert asked == ["Unsaved script edits"] and win.state.get("name") != "other-job"
    assert viewer.modified


def test_a_script_that_cant_be_saved_says_so_and_doesnt_start_the_run(qtbot, tmp_path,
                                                                     monkeypatch):  # fmt: skip
    from PySide6.QtWidgets import QMessageBox

    import steno_dictation.fileio as fileio
    import steno_dictation.gui.problems as problems
    from gui_helpers import _draft

    win = make_window(qtbot, tmp_path)
    viewer = win.pages["review"].viewer
    viewer.set_path(_draft(win) / "script.txt")
    viewer.text.setPlainText("Q. Changed?\nA. Yes.\n")

    def locked(path, text):
        raise PermissionError(13, "Access is denied", str(path))

    shown = []
    monkeypatch.setattr(fileio, "atomic_write_text", locked)
    monkeypatch.setattr(problems, "show_problem", lambda parent, title, e: shown.append(title))
    _answer_questions(monkeypatch, QMessageBox.StandardButton.Save)
    assert not win.confirm_start()
    assert shown == ["Can't save the script"] and viewer.modified


def test_the_library_lets_go_of_the_audio_when_a_run_starts(qtbot, tmp_path):
    from types import SimpleNamespace

    from PySide6.QtCore import QUrl

    win = make_window(qtbot, tmp_path)
    lib = win.pages["results"]

    class FakePlayer:
        def __init__(self):
            self.player = self
            self.src = QUrl.fromLocalFile(str(tmp_path / "x.mp3"))
            self.stopped = 0

        def stop(self):
            self.stopped += 1

        def setSource(self, url):  # noqa: N802 (Qt naming)
            self.src = url

        def source(self):
            return self.src

    lib._player = FakePlayer()
    lib._was_active = False
    lib._run_changed(SimpleNamespace(active=True))
    assert lib._player.src.isEmpty() and lib._player.stopped == 1


def test_the_library_keeps_playing_through_a_refresh(qtbot, tmp_path):
    from PySide6.QtCore import QUrl

    win = make_window(qtbot, tmp_path)
    _fake_recording(tmp_path, job=win.state.get("name"), name="r1")
    lib = win.pages["results"]
    lib.refresh()
    t = lib._current()
    stops = []

    class FakePlayer:
        def __init__(self):
            self.player = self

        def stop(self):
            stops.append(1)

        def setSource(self, url):  # noqa: N802
            pass

        def source(self):
            return QUrl.fromLocalFile(str(t.audio))

    lib._player = FakePlayer()
    lib.refresh()
    assert stops == [] and lib._current().folder == t.folder


def test_settings_can_turn_off_automatic_retries(qtbot, tmp_path):
    """The Settings switch reaches the job a run gets; it's on unless turned off."""
    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    assert page.auto_retry.isChecked()
    assert win.state.app_choices()["auto_retry"] is True
    page.auto_retry.setChecked(False)
    assert win.state.app_choices()["auto_retry"] is False
    assert "auto_retry: false" in win.state.job_yaml()


def _edited_compare(qtbot, tmp_path, monkeypatch, answer):
    """A Compare panel with an unsaved edit, closed with its X. Returns (window, dock, file)."""
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    script = win.state.output_dir() / "scripts" / "qa" / "script.txt"
    script.parent.mkdir(parents=True)
    script.write_text("Q. As written?\n", encoding="utf-8")
    dock = win.open_compare(script)
    dock.widget().text.setPlainText("Q. Edited?\n")
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[1]) or answer)
    dock.close()
    qtbot.wait(20)
    assert asked == ["Unsaved script edits"]
    return win, script


def test_closing_a_compare_panel_asks_about_unsaved_edits(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    sb = QMessageBox.StandardButton
    win, script = _edited_compare(qtbot, tmp_path, monkeypatch, sb.Cancel)
    assert len(win.viewers()) == 2 and "As written" in script.read_text(encoding="utf-8")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: sb.Save)
    next(v for v in win.viewers() if v.modified).parent().close()
    qtbot.waitUntil(lambda: len(win.viewers()) == 1)
    assert script.read_text(encoding="utf-8") == "Q. Edited?\n"


def test_discarding_a_compare_panels_edits_closes_it(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win, script = _edited_compare(qtbot, tmp_path, monkeypatch, QMessageBox.StandardButton.Discard)
    assert len(win.viewers()) == 1 and "As written" in script.read_text(encoding="utf-8")


def test_renaming_says_files_already_made_stay(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    win = make_window(qtbot, tmp_path)
    shown = []
    monkeypatch.setattr(QInputDialog, "exec", lambda dlg: shown.append(dlg.labelText()) or 0)
    win.rename_job()
    win.state.output_dir().mkdir(parents=True)
    win.rename_job()
    assert "aren't moved" not in shown[0] and "aren't moved" in shown[1]
    assert "gets the same name" not in win.rename_btn.toolTip()


ANSI = "Q. Wasn\u2019t he home?\r\nA. No.\r\n".encode("cp1252")  # an older Windows program's file


def test_an_answer_key_that_isnt_utf8_is_graded(qtbot, tmp_path):
    from steno_dictation.grading import history

    key = tmp_path / "key.txt"
    key.write_bytes(ANSI)
    page = make_window(qtbot, tmp_path).pages["grade"]
    page._recording = history.Recording.from_key_file(key)
    page.transcript.setPlainText("Q. Wasn't he home?\nA. No.\n")
    page.run_grade()
    assert page._grade is not None and page._grade.errors == 0


def test_a_script_that_isnt_utf8_opens_and_saves(qtbot, tmp_path):
    script = tmp_path / "old" / "script.txt"
    script.parent.mkdir()
    script.write_bytes(ANSI)
    win = make_window(qtbot, tmp_path)
    win.pages["review"].open_earlier(script)
    viewer = win.open_compare(script).widget()
    assert "Wasn\u2019t he" in viewer.text.toPlainText() and not viewer.modified
    win.state.scripts_changed.emit()
    viewer.text.setPlainText("Q. Edited?\n")
    assert viewer.save() and script.read_text(encoding="utf-8") == "Q. Edited?\n"
