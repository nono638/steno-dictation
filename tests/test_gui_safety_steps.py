"""The pages where a job is set up, under rough use: long pasted sources, dozens of recordings,
files locked by other programs, jobs opened while a question is up, absurd numbers in a job file
(GUI safety audit, 2026-12-31). Fixtures: gui_helpers."""

from pathlib import Path

import pytest
import yaml
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from gui_helpers import (  # noqa: F401
    _draft,
    _job_file,
    _problem_titles,
    _state,
    isolated,
    make_window,
)
from steno_dictation.jobs import JobError, job_from_data, parse_job

LEFT = Qt.MouseButton.LeftButton
YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
LONG_TEXT = "Q. Where were you on the night of the fire?\nA. At home with my sister.\n" * 3000


def _settle():
    """Let the window catch up, with what was to be deleted gone."""
    QApplication.processEvents()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def _recordings(win, n, **more):
    win.state.set(("variants",), [{"draft": "qa", "wpm": 100 + i, "wpm_locked": False, **more}
                                  for i in range(n)], "test")  # fmt: skip


# --- typing stays quick: one parsed job per edit ------------------------------------------------


def test_a_key_press_checks_the_job_once_and_a_long_source_skips_yaml(qtbot, tmp_path, monkeypatch):
    import steno_dictation.jobs as jobs

    win = make_window(qtbot, tmp_path)
    win.state.set(("sources",), [{"text": LONG_TEXT}], "test")
    win.state.validate()
    parsed, written = [], []
    real_parse, real_dump = jobs.job_from_data, yaml.safe_dump
    monkeypatch.setattr(jobs, "job_from_data", lambda *a: parsed.append(1) or real_parse(*a))

    def dump(data, *a, **k):
        text = real_dump(data, *a, **k)
        written.append(len(text))
        return text

    monkeypatch.setattr(yaml, "safe_dump", dump)
    box = win.pages["idea"].idea.widget
    for n, key in enumerate("fire", 1):
        QTest.keyClicks(box, key)
        win.state.validate()  # (its timer does this a moment later)
        assert len(parsed) == n
    assert win.state.preflight(False) is not None and len(parsed) == 4
    assert max(written, default=0) < len(LONG_TEXT)
    assert win.state.parsed().sources[0].text == LONG_TEXT


def test_the_parsed_job_is_never_out_of_date(qtbot, tmp_path):
    state = _state(tmp_path)
    state.set(("idea",), "a fire", "test")

    def right():
        return state.parsed() == parse_job(state.job_yaml())

    state.set(("variants",), [{"wpm": 200}, {"wpm": 225}], "test")
    assert right() and state.parsed() is state.parsed()
    state.end_step()
    state.set(("variants",), [{"wpm": 180}], "test")
    assert right() and len(state.parsed().variants) == 1
    state.undo()
    assert right() and len(state.parsed().variants) == 2
    state.job["variants"][1]["wpm"] = 150  # changed in place, without telling anyone
    assert right() and state.parsed().variants[1].wpm == 150
    for name in ("illustrate", "auto_retry"):  # the app's settings that go into every job
        for value in (True, False):
            state.settings[name] = value
            assert right()
    state.job["variants"][1]["wpm"] = "fast"
    for _ in range(2):  # an error is remembered too
        with pytest.raises(JobError, match="should be a number"):
            state.parsed()
    state.job["variants"][1]["wpm"] = 1
    with pytest.raises(JobError, match="outside"):
        state.parsed()
    state.job["variants"][1]["wpm"] = True  # equal to 1 in Python, but not a number here
    with pytest.raises(JobError, match="should be a number"):
        state.parsed()
    state.replace_job({"name": "another", "idea": "a fire", "variants": [{"wpm": 200}]}, None)
    assert right() and state.parsed().name == "another"


def test_using_the_pages_leaves_the_shared_job_alone(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _recordings(win, 3)
    win.state.set(("include",), [{"term": "fire", "min": 2}], "test")
    _draft(win)
    for page in ("idea", "scripts", "review", "audio", "make", "quick"):
        win.navigate(page)
        _settle()
    win.state.preflight(False)
    assert win.state.parsed() == parse_job(win.state.job_yaml())


KEY = "sk-ant-" + "a1b2c3d4" * 4  # not a real one


@pytest.mark.parametrize("data", [
    {"idea": "x", "sources": [{"text": f"A long text.\n{KEY}\n"}]},
    {"idea": "x", "briefs": {"qa": KEY}},
    {"idea": "x", "llm": {"api_key": "abc"}},
    {"idea": "x", "variants": [{"wpm": "fast"}]},
    {"idea": "x", "variants": [{"wpm": 5}]},
    {"idea": "x", "colour": "red"},
    {"idea": "x", "drafts": 3},
    {"idea": "x", "seed": 10**400},
    {"name": "x"},
])  # fmt: skip
def test_settings_get_the_same_answer_as_a_job_file(data):
    def answer(check, what):
        try:
            return check(what)
        except JobError as e:
            return str(e)

    assert answer(job_from_data, data) == answer(parse_job, yaml.safe_dump(data))


def test_the_check_before_a_run_gets_its_own_job_and_can_go_elsewhere(qtbot, tmp_path, monkeypatch):
    import steno_dictation.service.preflight as pf

    state, got = _state(tmp_path), []
    state.set(("idea",), "a fire", "test")
    monkeypatch.setattr(pf, "check", lambda job, *a, **k: got.append(job) or "fine")
    assert state.preflight(False) == "fine"
    calls = []
    assert state.preflight(False, run=lambda check: calls.append(check) or "later") == "later"
    assert len(got) == 1  # nothing checked yet: the caller does that, on another thread
    assert calls[0]() == "fine" and got[1] == state.parsed() and got[1] is not state.parsed()


# --- rows that didn't change are left alone ----------------------------------------------------


def test_typing_elsewhere_builds_no_rows(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.widgets as widgets

    win = make_window(qtbot, tmp_path)
    _recordings(win, 5)
    built, real = [], widgets.FieldEditor
    monkeypatch.setattr(widgets, "FieldEditor", lambda *a, **k: built.append(1) or real(*a, **k))
    QTest.keyClicks(win.pages["idea"].idea.widget, "fire")
    assert not built
    takes = win.pages["audio"].takes
    before = list(takes._rows)
    qtbot.mouseClick(takes.add_btn, LEFT)
    assert len(built) == len(takes.columns)  # one row, not six
    assert takes._rows[:5] == before and len(takes._rows) == 6


def test_a_button_pressed_in_a_row_is_a_new_one_afterwards(qtbot, tmp_path):
    """So the second press of a double-click isn't taken for a press on the row now there."""
    win = make_window(qtbot, tmp_path)
    _recordings(win, 4)
    takes = win.pages["audio"].takes

    def speeds():
        return [r["wpm"] for r in win.state.get("variants")]

    def shown():
        return [row["wpm"].value() for row in takes._rows]

    was = list(takes._buttons)
    qtbot.mouseClick(was[2 * 1], LEFT)  # duplicate the second
    assert speeds() == shown() == [100, 101, 101, 102, 103]
    assert takes._buttons[:2] == was[:2] and not set(takes._buttons[2:]) & set(was)
    was = list(takes._buttons)
    qtbot.mouseClick(was[2 * 3 + 1], LEFT)  # remove the fourth
    assert speeds() == shown() == [100, 101, 101, 103]
    assert takes._buttons[:6] == was[:6] and not set(takes._buttons[6:]) & set(was)
    qtbot.mouseClick(takes._buttons[-1], LEFT)  # the right rows go on answering
    qtbot.mouseClick(takes._buttons[1], LEFT)
    takes._rows[1]["wpm"].widget.setValue(170)
    assert speeds() == shown() == [101, 170]


def test_kept_rows_follow_the_script_set_they_read(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    state, takes = win.state, win.pages["audio"].takes
    state.set(("drafts",), [{"name": "qa", "category": "qa", "wpm": 200}], "test")
    state.set(("variants",), [{"draft": "qa", "wpm_locked": True}], "test")
    row = takes._rows[0]
    assert row["wpm"].value() == 200 and not row["wpm"].widget.isEnabled()
    state.set(("drafts",), [{"name": "qa", "category": "qa", "wpm": 160}], "test")
    assert takes._rows[0] is row and row["wpm"].value() == 160
    assert "160 WPM" in takes._notes[0][0].text()
    state.set(("drafts",), [{"name": "other", "category": "qa", "wpm": 160}], "test")
    row = takes._rows[0]  # its set is gone, and so is the lock
    assert row["wpm"].widget.isEnabled() and row["wpm"].value() == 225
    names = [row["draft"].widget.itemText(i) for i in range(row["draft"].widget.count())]
    assert "other" in names  # the choices are the job's now


# --- the script viewer and Review's list -------------------------------------------------------


@pytest.fixture
def review(qtbot, tmp_path):
    """Review with qa-1 shown and qa-2 under it."""
    win = make_window(qtbot, tmp_path)
    win.state.set(("drafts",), [{"name": "qa", "category": "qa", "count": 2}], "test")
    for n in (1, 2):
        _draft(win, f"qa-{n}", f"Q. Script {n}?\nA. Yes.\n")
    win.show()
    win.navigate("review")
    page = win.pages["review"]
    page.list.setCurrentRow(0)
    return win, page, page.viewer


def _click_row(page, row):
    spot = page.list.visualItemRect(page.list.item(row)).center()
    QTest.mouseClick(page.list.viewport(), LEFT, Qt.KeyboardModifier.NoModifier, spot)
    _settle()


def _chosen(page):
    """The row marked in the list, as seen: the current one and the highlighted one."""
    rows = {page.list.row(i) for i in page.list.selectedItems()} | {page.list.currentRow()}
    return rows.pop() if len(rows) == 1 else rows


def _lock(monkeypatch, path):
    """As if another program held the file."""
    real = Path.read_bytes

    def read(self):
        if self == path:
            raise PermissionError(13, "The process cannot access the file", str(path))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read)


def test_a_locked_script_never_gets_another_scripts_text(review, monkeypatch):
    win, page, viewer = review
    first, second = viewer.path, viewer.path.parent.with_name("qa-2") / "script.txt"
    with monkeypatch.context() as m:
        _lock(m, second)
        _click_row(page, 1)
        assert _problem_titles(win) == ["Can't read the script"]
        assert viewer.path == first and "Script 1" in viewer.text.toPlainText()
        assert _chosen(page) == 0
    viewer.text.setPlainText("Q. Edited?\n")
    assert viewer.save()
    assert first.read_text(encoding="utf-8") == "Q. Edited?\n"
    assert "Script 2" in second.read_text(encoding="utf-8")
    _click_row(page, 1)  # readable again
    assert viewer.path == second and "Script 2" in viewer.text.toPlainText()


def test_revert_keeps_the_edits_when_the_file_cant_be_read(review, qtbot, monkeypatch):
    win, page, viewer = review
    viewer.text.setPlainText("Q. Edited?\n")
    with monkeypatch.context() as m:
        _lock(m, viewer.path)
        qtbot.mouseClick(viewer.revert_btn, LEFT)
        assert _problem_titles(win) == ["Can't read the script"]
        assert viewer.text.toPlainText() == "Q. Edited?\n" and viewer.modified
    qtbot.mouseClick(viewer.revert_btn, LEFT)
    assert "Script 1" in viewer.text.toPlainText() and not viewer.modified


def test_a_script_that_stays_locked_doesnt_open_a_problem_at_every_rescan(review, monkeypatch):
    win, page, viewer = review
    viewer.set_path(None)
    _lock(monkeypatch, page.viewer.state.output_dir() / "scripts" / "qa-1" / "script.txt")
    for _ in range(3):
        page.rescan()
    assert _problem_titles(win) == [] and viewer.path is None and _chosen(page) == -1


@pytest.mark.parametrize(("answer", "row"), [(YES, 1), (NO, 0)])
def test_the_list_made_again_under_the_question_goes_on_working(review, monkeypatch, answer, row):
    win, page, viewer = review
    viewer.text.setPlainText("Q. Edited?\n")

    def question(*a, **k):
        win.state.path_changed.emit()  # what an autosave does: the list is made again
        _settle()
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    _click_row(page, 1)
    assert _chosen(page) == row and viewer.path.parent.name == f"qa-{row + 1}"
    assert viewer.modified == (answer == NO)
    viewer.reload()
    _click_row(page, 1 - row)  # the list still answers
    assert viewer.path.parent.name == f"qa-{2 - row}" and not page.list.signalsBlocked()


def test_a_job_opened_under_the_question_isnt_left_showing_the_last_jobs_script(
    review, tmp_path, monkeypatch
):
    win, page, viewer = review
    old = viewer.path.parent.parent
    other = _job_file(win, tmp_path / "other.yaml", "other-job")
    viewer.text.setPlainText("Q. Edited?\n")
    asked = []

    def question(*a, **k):
        asked.append(a[1])
        if len(asked) == 1:
            win.state.open(other)
            _settle()
        return YES

    monkeypatch.setattr(QMessageBox, "question", question)
    _click_row(page, 1)
    assert win.state.get("name") == "other-job"
    assert viewer.path is None or old not in viewer.path.parents


@pytest.mark.parametrize("floating", [False, True])
def test_a_panels_question_outlives_the_panel(review, tmp_path, monkeypatch, floating):
    """Its box is destroyed with its parent, open or not: the program used to die of it."""
    win, page, viewer = review
    dock = win.open_compare(viewer.path)
    dock.setFloating(floating)
    panel, path = dock.widget(), viewer.path
    panel.text.setPlainText("Q. Edited in the panel?\n")
    path.write_text("Q. Changed meanwhile?\n", encoding="utf-8")
    parents = []

    def question(parent, *a, **k):
        parents.append(parent)
        if len(parents) > 1:  # the window closing, after the test
            return YES
        dock.setParent(None)  # another job was opened: its panels close
        dock.deleteLater()
        _settle()
        return YES

    monkeypatch.setattr(QMessageBox, "question", question)
    assert panel.save() is False
    assert parents == [win]
    assert path.read_text(encoding="utf-8") == "Q. Changed meanwhile?\n"


# --- answers that come too late -----------------------------------------------------------------


@pytest.fixture
def lookups(monkeypatch):
    """Dictionary work, held until the test does it: [(work, done), ...]."""
    import steno_dictation.gui.background as background

    held = []
    monkeypatch.setattr(
        background, "run_in_background", lambda work, done: held.append((work, done))
    )
    return held


def _last(lookups, name):
    return next(done for _, done in reversed(lookups) if done.__name__ == name)


@pytest.mark.parametrize("then", ["remove", "new job"])
def test_a_word_conflict_found_too_late_isnt_shown(qtbot, tmp_path, lookups, then):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    win.state.set(("include",), [{"term": "testify", "min": 1}], "test")
    win.state.set(("exclude",), [{"term": "testimony"}], "test")
    late = _last(lookups, "show")
    pairs = [("testify", "testimony")]
    late(pairs, None)
    assert not page.conflict.isHidden()  # in time, it shows
    if then == "remove":
        page.exclude._remove(0)
    else:
        win.state.dirty = False
        win.new_job()
    assert page.conflict.isHidden()
    late(pairs, None)
    assert page.conflict.isHidden()


def test_a_count_being_typed_survives_the_dictionarys_answer(qtbot, tmp_path, lookups):
    from steno_dictation.vocab.check import TermCheck

    win = make_window(qtbot, tmp_path)
    words = win.pages["idea"].include
    win.state.set(("include",), [{"term": "arson", "min": 3}, {"term": "zxqv", "min": 3}], "test")
    win.show()
    _settle()
    done = next(done for _, done in lookups if done == words._checked)
    (count, _) = words.chips.findChildren(QLineEdit)
    count.selectAll()
    QTest.keyClicks(count, "5")
    done({"arson": TermCheck("arson", forms=("arson", "arsons")),
          "zxqv": TermCheck("zxqv", error="Not in the dictionary.")}, None)  # fmt: skip
    _settle()
    assert words.chips.findChildren(QLineEdit)[0] is count and count.text() == "5"
    chips = [c for _, c in words._shown]
    assert "arsons" in chips[0].toolTip() and chips[1].property("tone") == "warn"
    QTest.keyClick(count, Qt.Key.Key_Return)
    assert win.state.get("include")[0] == {"term": "arson", "min": 5}


def test_the_dictionarys_answer_after_the_window_is_gone_is_dropped(qtbot, tmp_path, lookups):
    import shiboken6

    from steno_dictation.gui.widgets import ChipInput

    state = _state(tmp_path)
    state.set(("include",), [{"term": "arson", "min": 3}], "test")
    words = ChipInput(state, ("include",), True, "", "test")
    done = lookups[-1][1]
    shiboken6.delete(words)
    done({}, None)  # (not an error, which would open "Something went wrong")


# --- absurd numbers -----------------------------------------------------------------------------


def test_a_seed_too_long_is_a_problem_the_app_can_say(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    seed = win.pages["scripts"].seed.editors["seed"].widget
    seed.setText("9" * 400)
    seed.editingFinished.emit()
    assert "seed" in win.state.validate() and "18 digits" in win.state.error
    path = win.state.save()
    win.state.open(path)  # it opens again, to be put right
    seed.setText("7")
    seed.editingFinished.emit()
    assert win.state.validate() == "" and win.state.parsed().seed == 7


def test_whole_numbers_of_any_size_get_an_answer():
    job = "{idea: x, drafts: [{name: a}], seed: "
    assert parse_job(job + "3.0}").seed == 3
    assert parse_job(job + "123456789012345678}").seed == 123456789012345678
    for bad in ("3.5", ".inf", ".nan", "true"):
        with pytest.raises(JobError, match="whole number"):
            parse_job(job + bad + "}")
    for where in ("seed: ", "variants: [{seed: ", "drafts: [{name: a, seed: "):
        with pytest.raises(JobError, match="seed.* is too long"):
            parse_job("{idea: x, " + where + "9" * 30 + "}]"[: 2 * ("[" in where)] + "}")


@pytest.mark.parametrize("field", ["count: 99999999999", "speakers: 99999999999",
                                   "minutes: .nan", "wpm: 1.0e+300"])  # fmt: skip
def test_a_job_file_with_an_absurd_number_opens_and_says_so(qtbot, tmp_path, field):
    win = make_window(qtbot, tmp_path)
    path = tmp_path / "odd.yaml"
    path.write_text(f"name: odd\nidea: x\ndrafts:\n- {{name: qa, category: qa, {field}}}\n"
                    "variants:\n- {draft: qa}\n", encoding="utf-8")  # fmt: skip
    with qtbot.capture_exceptions() as errors:
        win.state.open(path)
        win.state.validate()
    assert not errors and win.state.error
    assert win.pages["audio"].takes._rows[0]["draft"].widget.count() < 30


def test_a_choice_a_job_file_made_up_goes_when_its_put_right(qtbot, tmp_path):
    from steno_dictation.gui.forms import FieldEditor
    from steno_dictation.jobs import DraftSpec

    editor = FieldEditor(DraftSpec, "category")
    qtbot.addWidget(editor.widget)
    n = editor.widget.count()
    editor.set_value("poem")
    assert editor.value() == "poem"  # shown, so it can be seen what's wrong
    editor.set_value("qa")
    assert editor.value() == "qa" and editor.widget.count() == n


# --- small things -------------------------------------------------------------------------------


def test_windows_opened_from_a_page_dont_pile_up(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    win = make_window(qtbot, tmp_path)
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)  # closed again
    _settle()
    before = len(win.findChildren(QDialog))
    for _ in range(3):
        win.pages["idea"].browse_ideas()
        win.pages["quick"].browse_ideas()
    _settle()
    assert len(win.findChildren(QDialog)) == before


def test_quick_starts_voices_stay_off_for_a_type_without_speakers(qtbot, tmp_path):
    page = make_window(qtbot, tmp_path).pages["quick"]
    page.kind.setCurrentIndex(page.kind.findData("literary"))
    assert not page.voices.isEnabled()
    page.set_locked(True)  # a run starts and ends
    page.set_locked(False)
    assert not page.voices.isEnabled() and page.wpm.isEnabled()
    page.kind.setCurrentIndex(page.kind.findData("qa"))
    assert page.voices.isEnabled()
    page.set_locked(True)
    assert not page.voices.isEnabled()
