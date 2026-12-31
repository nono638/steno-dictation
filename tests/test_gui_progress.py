"""Progress, tags and editing a result, and Grade: what the student sees of their saved
grades (from test_gui_pages.py, 2026-12-17). Fixtures: gui_helpers."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from gui_helpers import (  # noqa: E402, F401
    _draft,
    _fake_recording,
    _opened_urls,
    _problem_titles,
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


def _table(page) -> list[list[str]]:
    t = page.table
    return [[t.item(r, c).text() for c in range(t.columnCount())] for r in range(t.rowCount())]


# --- Progress ---------------------------------------------------------------------------------
def test_progress_summary_counts_compares_first_and_last_and_names_the_common_error():
    from steno_dictation.gui.pages.progress import summary

    def row(acc, **kinds):
        return SimpleNamespace(accuracy=acc, by_kind=kinds, preset="exam")

    assert summary([]) == ""
    assert summary([row(97.0)]) == "1 attempt · best 97.0%"
    rows = [row(90.5, dropped=2), row(92.0, dropped=1, added=2), row(94.0, added=2), row(95.0),
            row(96.0), row(98.0), row(99.5)]  # fmt: skip
    assert summary(rows) == ("7 attempts · best 99.5% · last 3 average 97.8% (first 3: 92.2%)"
                             " · most common: added word")  # fmt: skip


def test_progress_filters_by_speed_and_kind_and_orders_speeds_by_number(qtbot, tmp_path):
    day = datetime(2026, 10, 1, 9, 0)
    _save(day, wpm=180, category="qa")
    _save(day + timedelta(days=1), wpm=90, category="literary")
    _save(day + timedelta(days=2), wpm=225, category="jury_charge")
    _save(day + timedelta(days=3), wpm=180, category="literary")
    page = _progress(qtbot, tmp_path)
    speeds = [page.speed.itemText(i) for i in range(page.speed.count())]
    assert speeds == ["All speeds", "90 WPM", "180 WPM", "225 WPM"]  # 90 before 180
    page.speed.setCurrentIndex(page.speed.findData("180 WPM"))
    assert [r[7] for r in _table(page)] == ["180 WPM", "180 WPM"]
    page.kind.setCurrentIndex(page.kind.findData("Literary"))  # the middle kind of three
    assert [(r[7], r[8]) for r in _table(page)] == [("180 WPM", "Literary")]
    page.speed.setCurrentIndex(0)
    assert [r[7] for r in _table(page)] == ["180 WPM", "90 WPM"]  # newest first
    page.speed.setCurrentIndex(page.speed.findData("90 WPM"))
    assert [r[7] for r in _table(page)] == ["90 WPM"]
    page.kind.setCurrentIndex(page.kind.findData("Q&A"))
    assert page.table.rowCount() == 0
    assert page.empty.text.text() == "No results with this speed, type, and tag."


def test_progress_discarded_results_are_counted_apart_and_shown_only_when_asked(qtbot, tmp_path):
    from steno_dictation.grading import history

    page = _progress(qtbot, tmp_path)
    assert page.empty.text.text().startswith("Nothing graded yet.") and page.stats.text() == ""
    day = datetime(2026, 10, 1, 9, 0)
    a = _save(day)
    b = _save(day + timedelta(days=1), text="I saw a red car.")  # one error: 95%
    history.update(b.folder, discarded=True)
    page = _progress(qtbot, tmp_path)
    assert page.stats.text() == "1 attempt · best 100.0% · 1 discarded, not counted"
    assert [r[2] for r in _table(page)] == ["Pass"]
    page.show_discarded.setChecked(True)
    assert [r[2] for r in _table(page)] == ["Discarded", "Pass"]
    assert len(page.chart.series()[1].points()) == 1  # the chart leaves the discarded one out
    history.update(a.folder, discarded=True)
    page.refresh()
    assert page.stats.text() == "2 discarded, not counted"
    assert not page.chart_view.isVisibleTo(page)


def test_progress_table_says_what_is_not_known_and_shows_long_text_on_hover(qtbot, tmp_path):
    from steno_dictation.gui.pages.progress import NOTE, RECORDING, RESULT

    day = datetime(2026, 10, 1, 9, 0)
    _save(day, text="I saw.", wpm=0, category="", note="tired\nafter work")  # 3 errors: fails
    page = _progress(qtbot, tmp_path)
    (cells,) = _table(page)
    assert cells[RESULT] == "Not yet" and cells[7:9] == ["—", "—"]
    assert cells[NOTE] == "tired after work"
    assert page.table.item(0, NOTE).toolTip() == "tired\nafter work"
    assert page.table.item(0, RECORDING).toolTip() == cells[RECORDING]
    assert page.table.item(0, RESULT).toolTip() == ""


def test_progress_tags_come_off_too_and_a_tag_is_never_added_twice(qtbot, tmp_path):
    from steno_dictation.grading import history

    _save(datetime(2026, 10, 1, 9, 0), tags=("Serious", "Exam"))
    page = _progress(qtbot, tmp_path)
    page.table.selectRow(0)
    page.set_tag("Serious", True)  # already there
    assert history.attempts()[0].tags == ("Serious", "Exam")
    page.set_tag("Rushed", False)  # not there: nothing to take off
    assert history.attempts()[0].tags == ("Serious", "Exam")
    page.set_tag("Exam", False)
    assert history.attempts()[0].tags == ("Serious",)
    assert page.selected() == history.attempts()  # still selected


def test_a_tag_renamed_inside_a_cancelled_edit_doesnt_come_back(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    import steno_dictation.gui.pages.progress as progress
    from steno_dictation.grading import history

    _save(datetime(2026, 10, 1, 9, 0), tags=("Serious",))
    _save(datetime(2026, 10, 2, 9, 0))
    page = _progress(qtbot, tmp_path)
    page.table.selectRow(1)

    def rename_then_cancel(dialog):
        history.rename_tag("Serious", "Exam")  # its Manage tags button
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(progress.EditResult, "exec", rename_then_cancel)
    page.edit_selected()
    page.set_tag("Tired", True)  # the same row is still picked
    assert history.attempts()[0].tags == ("Exam", "Tired")


def test_progress_delete_one_names_it_and_edit_needs_a_pick(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import steno_dictation.gui.pages.progress as progress

    _save(datetime(2026, 10, 1, 9, 0))
    _save(datetime(2026, 10, 2, 9, 0))
    page = _progress(qtbot, tmp_path)
    page.table.clearSelection()
    monkeypatch.setattr(progress, "EditResult", None)  # it must not be opened
    page.edit_selected()  # nothing picked: nothing to edit
    assert not any(b.isEnabled() for b in (page.edit_btn, page.tag_btn, page.discard_btn,
                                           page.delete_btn, page.open_btn))  # fmt: skip
    page._open_selected()  # nothing picked: nothing to open
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda parent, title, text, *a, **k: (
        asked.append(text), QMessageBox.StandardButton.No)[1])  # fmt: skip
    page.table.selectRow(1)
    assert page.edit_btn.isEnabled() and page.delete_btn.isEnabled()
    page.delete_selected()
    assert asked == ["Are you sure you want to delete the result from October 01, 2026 09:00 AM "
                     "(100.0%)? The transcript and the marked-up copy are deleted too, and this "
                     "can't be undone. (To keep a result but leave it out of the chart, use "
                     "Discard instead.)"]  # fmt: skip
    assert page.table.rowCount() == 2


def test_progress_opens_a_graded_copy_only_for_one_result(qtbot, tmp_path, monkeypatch):
    _saved_attempts(2)
    opened = _opened_urls(monkeypatch)
    page = _progress(qtbot, tmp_path)
    page.table.selectAll()
    assert not page.open_btn.isEnabled()
    page._open_selected()
    assert opened == []


def test_progress_chart_gives_one_result_a_day_and_hover_finds_the_point(qtbot, tmp_path,
                                                                        monkeypatch):  # fmt: skip
    from PySide6.QtCore import QDateTime, QPointF
    from PySide6.QtWidgets import QToolTip

    first = _save(datetime(2026, 10, 1, 9, 0))
    page = _progress(qtbot, tmp_path)
    x_axis = page.chart.axes()[0]
    assert x_axis.min().secsTo(x_axis.max()) == 24 * 3600  # one point: half a day each side
    second = _save(datetime(2026, 10, 1, 10, 0), text="I saw a red car.")  # an hour later, 95%
    page.refresh()
    x_axis = page.chart.axes()[0]
    assert x_axis.min().secsTo(x_axis.max()) == 3600 and len(page.chart.axes()) == 2
    assert all(len(s.attachedAxes()) == 2 for s in page.chart.series())
    tips = []
    monkeypatch.setattr(QToolTip, "showText", lambda pos, text, *a: tips.append(text))
    for a in (first, second):
        page._hover(QPointF(QDateTime(a.when).toMSecsSinceEpoch(), a.accuracy), True)
    assert "100.0% · 0 errors" in tips[0] and "95.0% · 1 error · passed" in tips[1]


# --- tags, editing a result -------------------------------------------------------------------
def test_tag_picker_rebuilds_its_buttons_and_setting_tags_is_not_a_change(qtbot):
    from steno_dictation.gui.grading_widgets import TagPicker

    picker = TagPicker(manage=False)
    qtbot.addWidget(picker)
    changes = []
    picker.changed.connect(lambda: changes.append(1))
    picker.set_names(["Serious", "Not serious"])
    picker._buttons["Serious"].setChecked(True)
    assert changes == [1]
    picker.set_names(["Serious", "Exam"])  # the picked tag stays picked
    assert picker.selected() == ["Serious"] and picker.flow.count() == 2
    picker.set_selected(("Exam",))  # showing a result's tags, not the user changing them
    assert picker.selected() == ["Exam"] and changes == [1]
    picker._buttons["Serious"].click()  # the user can pick again afterwards
    assert picker.selected() == ["Serious", "Exam"] and changes == [1, 1]


def test_manage_tags_numbers_new_tags_moves_within_the_list_and_counts_uses(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import ManageTags

    _save(datetime(2026, 10, 1, 9, 0), tags=("Serious",))
    _save(datetime(2026, 10, 2, 9, 0), tags=("Serious", "Not serious"))
    _save(datetime(2026, 10, 3, 9, 0), tags=("Not serious",))
    history.save_tag_names(["Serious", "Not serious", "Exam"])
    dlg = ManageTags()
    qtbot.addWidget(dlg)

    def names():
        return [dlg.list.item(i).text() for i in range(dlg.list.count())]

    for _ in range(3):
        dlg.add_tag()
    assert names()[3:] == ["New tag", "New tag 2", "New tag 3"]
    dlg.list.setCurrentRow(1)
    dlg._move(-1)
    assert names()[:3] == ["Not serious", "Serious", "Exam"]
    dlg._move(-1)  # already at the top
    dlg.list.setCurrentRow(dlg.list.count() - 1)
    dlg._move(1)  # already at the bottom
    assert names()[:3] == ["Not serious", "Serious", "Exam"] and names()[-1] == "New tag 3"
    dlg.list.setCurrentRow(0)
    dlg._move(1)
    dlg._move(-1)  # down and back up
    assert names()[:3] == ["Not serious", "Serious", "Exam"]

    asked = []

    def answer(button):
        def question(parent, title, text, *a, **k):
            asked.append(text)
            return button

        return question

    monkeypatch.setattr(QMessageBox, "question", answer(QMessageBox.StandardButton.Yes))
    for row in (1, 1, dlg.list.count() - 3):  # Serious (on 2 results), Exam (none), a new one
        dlg.list.setCurrentRow(row)
        dlg.delete_selected()
    assert asked == ["Are you sure you want to delete the tag “Serious”? It's taken off the 2 "
                     "results that have it.", "Are you sure you want to delete the tag “Exam”?",
                     "Are you sure you want to delete the tag “New tag 3”?"]  # fmt: skip
    monkeypatch.setattr(QMessageBox, "question", answer(QMessageBox.StandardButton.No))
    dlg.list.setCurrentRow(0)
    dlg.delete_selected()  # Not serious: answered No
    assert names() == ["Not serious", "New tag", "New tag 2"]
    dlg.accept()
    assert history.tag_names() == ["Not serious", "New tag", "New tag 2"]
    assert [a.tags for a in history.attempts()] == [(), ("Not serious",), ("Not serious",)]


def test_edit_result_says_the_speed_is_not_known_for_a_key_file(qtbot, tmp_path):
    from steno_dictation.gui.grading_widgets import EditResult

    a = _save(datetime(2026, 10, 1, 9, 0), wpm=None)
    dlg = EditResult(a)
    qtbot.addWidget(dlg)
    assert dlg.speed.value() == 0 and dlg.speed.text() == "Not known"


def test_editing_a_result_keeps_a_speed_the_box_cant_show(qtbot, tmp_path):
    from steno_dictation.gui.grading_widgets import EditResult

    for i, wpm in enumerate((187.5, 450)):
        dlg = EditResult(_save(datetime(2026, 10, 1 + i, 9, 0), wpm=wpm))
        qtbot.addWidget(dlg)
        dlg.note.setPlainText("tired")
        saved = dlg.save()
        assert (saved.recording.wpm, saved.note) == (wpm, "tired")
        dlg.speed.setValue(200)
        assert dlg.save().recording.wpm == 200
        dlg.speed.setValue(0)
        assert dlg.save().recording.wpm is None


# --- Grade ------------------------------------------------------------------------------------
def test_grade_picking_a_recording_opens_no_file_dialog_and_saves_once(qtbot, tmp_path,
                                                                      monkeypatch):  # fmt: skip
    from PySide6.QtWidgets import QFileDialog

    from steno_dictation.grading import history

    folder = _fake_recording(tmp_path)
    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: asked.append(a) or ("", ""))
    page._fill_recordings()
    page.recording.setCurrentIndex(0)
    page.recording.activated.emit(0)
    assert not asked and page.recording.currentData() == str(folder) and page.rec_info.text()
    assert not page.done()
    page._open_saved()  # nothing saved yet: nothing to open
    page.save_result()  # nothing graded yet: nothing to save
    assert history.attempts() == []
    page.transcript.setPlainText("Q. Where were you on the night of the fire?\nA. At home.")
    page.run_grade()
    assert page.done()
    assert page.kinds.text().startswith("Errors by kind: dropped word ")
    page.save_result()
    page.save_result()  # pressed again: still one saved result
    assert len(history.attempts()) == 1 and opened == []


def test_grade_lists_recordings_made_by_a_run_once_it_ends(qtbot, tmp_path):
    picked = _fake_recording(tmp_path)
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    page._fill_recordings(picked)
    page._run_changed(SimpleNamespace(active=True))
    folder = _fake_recording(tmp_path, job="other-job", name="new")
    assert page.recording.findData(str(folder)) < 0
    page._run_changed(SimpleNamespace(active=False))
    assert page.recording.findData(str(folder)) == 0  # the newest job comes first
    assert page.recording.currentData() == str(picked)  # what was picked stays picked
    page.transcript.setPlainText(
        "Q. Where were you on the night of the fire?\nA. I was at home with my sister.\n"
    )
    page.run_grade()
    assert page.kinds.text() == "No errors."


def test_grade_rules_restore_only_when_saved(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    page.restore_settings({"rules": {"punctuation": "none", "capitals": False}})
    assert page.punctuation.currentData() == "none" and not page.capitals.isChecked()
    page.restore_settings({})  # nothing saved yet: the rules stay
    assert page.punctuation.currentData() == "none"


def test_two_tags_can_swap_names(qtbot, tmp_path):
    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import ManageTags

    _save(datetime(2026, 10, 1, 9, 0), tags=("Serious",))
    _save(datetime(2026, 10, 2, 9, 0), tags=("Not serious",))
    dlg = ManageTags()
    qtbot.addWidget(dlg)
    dlg.list.item(0).setText("Not serious")
    dlg.list.item(1).setText("Serious")
    dlg.accept()
    assert [a.tags for a in history.attempts()] == [("Not serious",), ("Serious",)]
    assert history.tag_names() == ["Not serious", "Serious"]


# --- how the results are graded (2026-12-24) --------------------------------------------------
KEY = "I saw the red car near Main Street."


def _graded_as(preset: str, day: int, analysis=True):
    from steno_dictation.grading import PRESETS, analyze, history

    a = analyze(KEY, KEY.lower(), words=20)  # two capitals wrong
    return history.save(a.grade(PRESETS[preset]), KEY.lower(), history.Recording("r", words=20),
                        when=datetime(2026, 10, day, 9, 0),
                        analysis=a if analysis else None)  # fmt: skip


def test_progress_shows_every_result_graded_the_same_way(qtbot, tmp_path):
    exam, words = _graded_as("exam", 1), _graded_as("words", 2)
    assert exam.accuracy < words.accuracy == 100
    win = make_window(qtbot, tmp_path)
    prog = win.pages["progress"]
    win.navigate("progress")
    assert [prog.table.item(r, 3).text() for r in (0, 1)] == [
        "Most lenient", "Certification exam"]  # fmt: skip
    assert "graded different ways" in prog.stats.text()
    prog.score_as.setCurrentIndex(prog.score_as.findData("exam"))
    assert {a.accuracy for a in prog._chart_rows} == {exam.accuracy}
    assert prog.table.item(0, 1).text() == prog.table.item(1, 1).text()
    assert "graded different ways" not in prog.stats.text()
    prog.score_as.setCurrentIndex(prog.score_as.findData("words"))
    assert {a.accuracy for a in prog._chart_rows} == {100}
    saved = prog.save_settings()
    prog.score_as.setCurrentIndex(0)
    prog.restore_settings(saved)
    assert prog.score_as.currentData() == "words"


def _forget_scores(attempt) -> None:
    """As saved before 2026-12-24: only the grade it was saved with."""
    f = attempt.folder / "grade.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    for name in ("scores", "all_grades", "grades"):
        data.pop(name, None)
    f.write_text(json.dumps(data), encoding="utf-8")


def test_progress_works_out_the_other_grades_of_an_old_result(qtbot, tmp_path, monkeypatch):
    from steno_dictation.grading import history

    old, lost = _graded_as("words", 1), _graded_as("words", 2)
    for a in (old, lost):
        _forget_scores(a)
    assert not any(a.scores for a in history.attempts())
    scores_of = history.scores_of  # one of them has a file that can't be read
    monkeypatch.setattr(history, "scores_of",
                        lambda a: {} if a.folder == lost.folder else scores_of(a))  # fmt: skip
    win = make_window(qtbot, tmp_path)
    prog = win.pages["progress"]
    win.navigate("progress")
    prog.score_as.setCurrentIndex(prog.score_as.findData("exam"))
    qtbot.waitUntil(lambda: not prog._working, timeout=20000)
    assert prog._chart_rows[0].accuracy < 100 == prog._chart_rows[1].accuracy
    assert "1 can't be graded again, shown as saved" in prog.stats.text()


def test_progress_says_when_results_cant_be_deleted_or_exported(qtbot, tmp_path, monkeypatch):
    from steno_dictation.grading import history

    _saved_attempts(3)
    win = make_window(qtbot, tmp_path)
    prog = win.pages["progress"]
    win.navigate("progress")

    def locked(*a, **k):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(history, "delete", locked)
    prog.table.selectRow(0)
    prog.delete_selected()
    assert _problem_titles(win) == ["Couldn't delete every result"] and prog.table.rowCount() == 3
    monkeypatch.setattr(history, "export_csv", locked)
    prog.export_to(tmp_path / "open in Excel.csv")
    qtbot.waitUntil(prog.export_btn.isEnabled, timeout=20000)
    assert _problem_titles(win) == ["Couldn't export the results"]
    monkeypatch.setattr(win.state, "check_can_save", locked)
    prog.table.selectRow(0)
    prog.delete_selected()
    assert _problem_titles(win) == ["Couldn't delete the results"]


def test_an_edit_that_cant_be_saved_keeps_the_dialog_open(qtbot, tmp_path, monkeypatch):
    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import EditResult, ManageTags
    from steno_dictation.gui.problems import ProblemDialog

    rows = _saved_attempts(3)
    win = make_window(qtbot, tmp_path)
    prog = win.pages["progress"]
    win.navigate("progress")

    def held(*a, **k):
        raise OSError("moving")

    monkeypatch.setattr(win.state, "check_can_save", held)
    for dlg in (EditResult(rows[0], prog), ManageTags(prog)):
        dlg.show()
        if isinstance(dlg, EditResult):
            dlg.note.setPlainText("kept")
        dlg.accept()
        assert dlg.isVisible()
        (problem,) = [d for d in dlg.findChildren(ProblemDialog) if d.isVisible()]
        problem.close()
        dlg.reject()
    assert not any(a.note for a in history.attempts())


def test_a_tag_with_an_ampersand_is_shown_as_its_written(qtbot):
    from steno_dictation.gui.grading_widgets import TagPicker

    picker = TagPicker(manage=False)
    qtbot.addWidget(picker)
    picker.set_names(["Q&A"])
    shown = picker._buttons["Q&A"]
    assert shown.text() == "Q&&A" and shown.shortcut().isEmpty()  # a lone & is Alt+A, unseen
    shown.click()
    assert picker.selected() == ["Q&A"]
