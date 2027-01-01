"""Step 7, Grade transcript (rebuilt 2026-12-24): which recording a transcript is checked
against, the three grades and My rules, and saving. Shares gui_helpers' fixtures."""

import json
import os
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QFileDialog

from gui_helpers import (  # noqa: F401
    _job_file,
    _problem_titles,
    isolated,
    make_window,
)
from steno_dictation.grading import history

FIRE = """Q. Where did Mr. Alvarez keep the spare ladder that evening?
A. He kept it behind the loading dock, next to an old radio.
Q. Did anybody else open the warehouse before the alarm rang?
A. No, sir. I don't believe anybody was there every day but him.
Q. How long did the sprinklers run after the smoke cleared?
A. About twenty minutes, and then the night guard shut the valve.
"""
VAN = """Q. When was the delivery van last inspected by your mechanic?
A. In April, I think, right after we replaced its brake line.
Q. Who signed the inspection report that you brought here today?
A. My sister signed it, because our manager was away in Denver.
Q. Was there any damage to the left mirror when you returned it?
A. Only a scratch. It had been there since the winter storm.
"""


def _rec(tmp_path, job, name, key, made=None) -> Path:
    """A finished recording, its answer key in the job's media folder."""
    folder = tmp_path / "outputs" / "jobs" / job / "recordings" / name
    (folder / "details").mkdir(parents=True)
    (folder / "details" / "media.json").write_text(json.dumps({"name": name}))
    media = tmp_path / "outputs" / "jobs" / job / "media"
    media.mkdir(exist_ok=True)
    (folder / f"{name}.wav").write_bytes(b"")
    (media / f"{name} answer key.txt").write_text(key, encoding="utf-8")
    (folder / "details" / "result.json").write_text(json.dumps(
        {"target_wpm": 200, "nominal_wpm": 200, "method": "syllabic", "duration_s": 60,
         "words": len(key.split())}), encoding="utf-8")  # fmt: skip
    if made:
        os.utime(folder / f"{name}.wav", (made, made))
    return folder


def _pick(page, folder) -> None:
    page.recording.setCurrentIndex(page.recording.findData(str(folder)))
    page.recording.activated.emit(page.recording.currentIndex())


@pytest.fixture
def two(qtbot, tmp_path):
    """The Grade page of a job with a new recording (VAN), and an older job's (FIRE)."""
    fire = _rec(tmp_path, "old-job", "fire", FIRE, made=1_700_000_000)
    win = make_window(qtbot, tmp_path)
    van = _rec(tmp_path, win.state.get("name"), "van", VAN)
    win.navigate("grade")
    return SimpleNamespace(win=win, page=win.pages["grade"], fire=fire, van=van)


# --- which recording ---------------------------------------------------------------------------
def test_a_new_recordings_transcript_is_not_graded_against_the_last_job(qtbot, tmp_path):
    """What happened on 2026-12-24: Grade kept the job before's recording, and gave 3%."""
    _rec(tmp_path, "old-job", "fire", FIRE)
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    assert page.recording.currentIndex() == -1  # another job's is never picked for you
    page._run_changed(SimpleNamespace(active=True))
    van = _rec(tmp_path, win.state.get("name"), "van", VAN)
    page._run_changed(SimpleNamespace(active=False))
    win.navigate("grade")
    assert page.recording.currentData() == str(van)
    page.transcript.setPlainText(VAN)
    page.grade_btn.click()
    assert page._grade.accuracy == 100 and page.notice.isHidden()
    assert "Checked against <b>van" in page.against.text()


def test_a_run_that_ends_keeps_the_recording_of_a_transcript_already_pasted(two):
    p = two.page
    _pick(p, two.van)
    p.transcript.setPlainText(VAN)
    p._run_changed(SimpleNamespace(active=True))
    newer = _rec(two.van.parents[4], two.win.state.get("name"), "newer", FIRE + VAN[:60])
    p._run_changed(SimpleNamespace(active=False))
    assert p.recording.findData(str(newer)) == 0
    assert p.recording.currentData() == str(two.van)


def test_going_back_to_an_answer_key_file_after_a_switch(two, tmp_path, monkeypatch):

    p, mine = two.page, tmp_path / "mine.txt"
    mine.write_text(VAN[:150], encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(mine), ""))
    p.recording.setCurrentIndex(p.recording.count() - 1)
    p.recording.activated.emit(p.recording.currentIndex())
    assert p.recording.currentData() == str(mine)
    p.transcript.setPlainText(FIRE)
    p.grade_btn.click()
    assert p.recording.currentData() == str(two.fire)
    assert "mine" in p.notice.text.text()
    two.win.navigate("results")  # coming back lists the recordings again
    two.win.navigate("grade")
    p.notice.action.click()
    assert p.recording.currentData() == str(mine)


def test_tags_changed_in_track_progress_are_kept(two):
    p = two.page
    p.transcript.setPlainText(VAN)
    p.run_grade()
    p.save_result()
    history.update(p._attempt.folder, tags=["Serious"], note="mine")
    two.win.navigate("progress")
    two.win.navigate("grade")
    assert p.tags.selected() == ["Serious"]
    p.tags._buttons["Not serious"].click()
    saved = history.attempts()[0]
    assert (set(saved.tags), saved.note) == ({"Serious", "Not serious"}, "mine")


def test_tags_renamed_or_added_before_saving_are_the_ones_offered(two):
    """The old name stayed on the button, and Save brought it back."""
    p = two.page
    p.transcript.setPlainText(VAN)
    p.run_grade()
    p.tags.set_selected(["Serious", "Not serious"])
    two.win.navigate("progress")
    history.rename_tag("Serious", "Exam")
    history.save_tag_names([*history.tag_names(), "Tired"])
    two.win.navigate("grade")
    assert list(p.tags._buttons) == ["Exam", "Not serious", "Tired"]
    p.save_result()
    assert history.attempts()[0].tags == ("Not serious",)


def test_opening_another_job_picks_its_recording_and_drops_the_result(two, tmp_path):
    p = two.page
    p.transcript.setPlainText(VAN)
    p.run_grade()
    assert not p.result.isHidden()
    two.win.state.open(_job_file(two.win, tmp_path / "outputs/jobs/old-job/job.yaml", "old-job"))
    assert p.recording.currentData() == str(two.fire)
    assert p.result.isHidden() and not p.done()
    assert p.transcript.toPlainText() == VAN  # it may be the only copy


def test_a_picked_recording_that_was_deleted_is_not_replaced_silently(two):
    import shutil

    p = two.page
    _pick(p, two.fire)
    shutil.rmtree(two.fire)
    p.transcript.setPlainText("Q. Too short to match?")
    two.win.navigate("results")
    two.win.navigate("grade")
    assert p.recording.currentIndex() == -1
    assert "isn't there any more" in p.why_not.text()


def test_an_answer_key_moved_since_it_was_picked_is_found(two):
    """The app tidies older jobs in the background as it starts, which moves the keys."""
    p = two.page
    media = two.van.parents[1] / "media"
    (media / "van answer key.txt").rename(media / "tidied answer key.txt")
    (two.van / "details" / "media.json").write_text(json.dumps({"name": "tidied"}))
    p.transcript.setPlainText(VAN)
    p.run_grade()
    assert p._grade.errors == 0 and "<b>tidied" in p.against.text()


# --- matching ----------------------------------------------------------------------------------
def test_a_transcript_switches_to_its_recording_says_so_and_can_go_back(two):
    p = two.page
    assert p.recording.currentData() == str(two.van)
    p.transcript.setPlainText(FIRE)
    p.grade_btn.click()
    assert p.recording.currentData() == str(two.fire) and p._grade.errors == 0
    for n in (p.notice, p.notice2):
        assert not n.isHidden()
        assert "matches <b>fire" in n.text.text() and "instead of <b>van" in n.text.text()
    p.notice2.action.click()
    assert p.recording.currentData() == str(two.van)
    assert p._grade.accuracy < 50 and not p.mismatch.isHidden()  # graded again at once
    assert "Checked against <b>van" in p.against.text()
    p.grade_btn.click()  # turned down: not switched, and not asked again
    assert p.recording.currentData() == str(two.van) and p.notice.isHidden()
    p.transcript.setPlainText(VAN)  # another transcript starts over
    p._settled()
    p.transcript.setPlainText(FIRE)
    p._settled()
    assert p.recording.currentData() == str(two.fire)


def test_a_recording_picked_after_pasting_is_kept_and_the_match_only_offered(two):
    p = two.page
    p.transcript.setPlainText(VAN)
    _pick(p, two.fire)
    assert p.recording.currentData() == str(two.fire)
    assert "looks like <b>van" in p.notice.text.text()
    p.grade_btn.click()
    assert p.recording.currentData() == str(two.fire)
    p.notice2.action.click()
    assert p.recording.currentData() == str(two.van) and p._grade.errors == 0
    assert p.notice.isHidden() and p.notice2.isHidden() and p.mismatch.isHidden()


def test_nothing_picked_and_nothing_matching_asks_for_the_recording(qtbot, tmp_path):
    _rec(tmp_path, "old-job", "fire", FIRE)
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    win.navigate("grade")
    page.transcript.setPlainText("Q. Something else entirely?\nA. Yes.")
    page.grade_btn.click()
    assert "No recording matches" in page.why_not.text() and page.result.isHidden()
    page.transcript.setPlainText(FIRE)
    page.grade_btn.click()
    assert page._grade.errors == 0
    assert page.notice.action.isHidden()  # there was no other to go back to


# --- the grades --------------------------------------------------------------------------------
SLIPPED = VAN.replace("since the winter", "since a winter").replace("April", "april").replace(
    "It had", "It'd")  # one wrong word, a capital, a contraction  # fmt: skip


def test_three_grades_and_my_rules_update_the_score_and_the_marks(two):
    p = two.page
    p.transcript.setPlainText(SLIPPED)
    p.grade_btn.click()
    errors = {k: int(re.search(r"(\d+) error", t.detail.text())[1])
              for k, t in p.tiles.items() if k != "custom"}  # fmt: skip
    assert errors == {"exam": 3, "balanced": 1, "words": 1}
    assert p.tiles["exam"].isChecked() and p.tiles["custom"].isHidden()
    assert "[April]" in p.view.toPlainText()
    p.tiles["balanced"].click()
    assert p._grade.errors == 1 and "<b>Balanced</b>" in p.score.text()
    assert "[April]" not in p.view.toPlainText() and not p.capitals.isChecked()
    p.capitals.setChecked(True)  # a rule of one's own
    assert p._grade.errors == 2 and "<b>My rules</b>" in p.score.text()
    assert not p.tiles["custom"].isHidden() and p.tiles["custom"].isChecked()
    p.tiles["words"].click()
    p.tiles["custom"].click()  # still there, as ticked
    assert p.capitals.isChecked() and not p.contractions.isChecked() and p._grade.errors == 2
    p.contractions.setChecked(True)
    p.splits.setChecked(True)  # the exam's rules again: that tile
    assert p.tiles["exam"].isChecked()


def test_bylines_and_attorney_names_have_a_box_that_follows_the_speakers_box(two):
    p = two.page
    p.select_tile("exam")
    assert p.names.isChecked() and p.names.isEnabled() and p.rules().names
    p.names.setChecked(False)
    assert p._tile == "custom" and p.rules().speakers and not p.rules().names
    p.speakers.setChecked(False)  # nothing about speakers is graded: no names either
    assert not p.names.isEnabled()
    p.speakers.setChecked(True)
    assert p.names.isEnabled() and not p.rules().names  # as it was


def test_ticking_speakers_again_brings_the_names_back(two):
    p = two.page
    p.select_tile("exam")
    p.speakers.setChecked(False)
    p.select_tile("balanced")
    p.select_tile("custom")  # rules without speakers never have names
    assert not p.speakers.isChecked() and not p.names.isChecked()
    p.speakers.setChecked(True)
    assert p.rules().names and p._tile == "exam"  # what unticking took away
    p.select_tile("words")
    assert not p.names.isChecked()  # picking a grade ticks nothing by itself
    p._apply_rules(history.Rules(names=False))
    assert p.speakers.isChecked() and not p.names.isChecked()
    p.speakers.setChecked(False)
    p.speakers.setChecked(True)
    assert not p.names.isChecked()  # these rules had none to bring back


def test_the_pass_mark_is_for_every_grade_and_the_last_grade_is_remembered(two, qtbot):
    p = two.page
    assert p._tile == "exam"  # the first time
    p.select_tile("words")
    p.pass_percent.setValue(80)
    assert p._tile == "words"
    p.select_tile("exam")
    assert p.pass_percent.value() == 80
    p.numbers.setChecked(True)
    p.select_tile("balanced")
    again = type(p)(two.win.state)
    qtbot.addWidget(again)
    again.restore_settings(json.loads(json.dumps(p.save_settings())))
    assert again._tile == "balanced" and again.pass_percent.value() == 80
    again.select_tile("custom")
    assert again.numbers.isChecked()


def test_editing_after_grading_never_leaves_an_old_score_to_save(two, qtbot):
    p = two.page
    p.transcript.setPlainText(VAN)
    p.grade_btn.click()
    p.transcript.setPlainText(SLIPPED)
    assert not p.save_btn.isEnabled() and "updating" in p.saves.text()
    qtbot.waitUntil(lambda: p._grade.errors == 3, timeout=10000)
    assert p.save_btn.isEnabled()
    p.transcript.setPlainText(VAN)
    p.save_result()  # before it settled
    (a,) = history.attempts()
    assert a.errors == 0
    p.transcript.clear()
    p._settled()
    assert p.result.isHidden()


def test_grading_scrolls_to_the_result(two, qtbot):
    from PySide6.QtWidgets import QScrollArea

    two.win.resize(1100, 700)
    two.win.show()
    p = two.page
    p.transcript.setPlainText(VAN)
    p.grade_btn.click()
    bar = p.findChild(QScrollArea).verticalScrollBar()
    qtbot.waitUntil(lambda: bar.value() > 0, timeout=5000)
    top = p.tiles["exam"].mapTo(p, QPoint(0, 0)).y()
    assert 0 <= top < p.height()
    p._change_recording()
    assert bar.value() == 0


# --- saving ------------------------------------------------------------------------------------
def test_save_this_grade_instead_replaces_the_saved_one(two):
    p = two.page
    p.transcript.setPlainText(SLIPPED)
    p.grade_btn.click()
    assert "Saves <b>Certification exam" in p.saves.text()
    p.save_btn.click()
    assert p.save_btn.text() == "Saved" and not p.save_btn.isEnabled()
    p.tiles["words"].click()
    assert p.save_btn.text() == "Save this grade instead" and p.save_btn.isEnabled()
    assert "Saved as <b>Certification exam</b>" in p.saves.text()
    p.save_btn.click()
    (a,) = history.attempts()
    assert a.preset == "words" and a.errors == 1 and a.scores["exam"]["errors"] == 3
    history.delete(a.folder)  # in Track progress, meanwhile
    p.tiles["exam"].click()
    assert p.save_btn.text() == "Save to my progress"
    p.save_btn.click()
    assert [x.preset for x in history.attempts()] == ["exam"]


def test_a_grade_is_not_saved_while_the_jobs_folder_moves(two, monkeypatch):
    p = two.page
    p.transcript.setPlainText(VAN)
    p.grade_btn.click()

    def held(*a, **k):
        raise OSError("moving")

    monkeypatch.setattr(two.win.state, "check_can_save", held)
    p.save_btn.click()
    assert history.attempts() == [] and p.save_btn.isEnabled()
    assert _problem_titles(two.win) == ["Couldn't save the result"]


# --- the mouse and the clipboard ---------------------------------------------------------------
def _wheel(widget) -> QWheelEvent:
    from PySide6.QtWidgets import QApplication

    e = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(),
                    QPoint(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase, False)  # fmt: skip
    QApplication.sendEvent(widget, e)
    return e


def test_the_wheel_doesnt_change_the_recording_or_the_pass_mark(two):
    p = two.page
    for w in (p.recording, p.pass_percent, p.punctuation):
        w.setFocus()
        _wheel(w)
    assert p.recording.currentData() == str(two.van)
    assert p.pass_percent.value() == 95 and p._tile == "exam"


def test_only_wheel_proof_lists_and_number_boxes_are_used():
    import steno_dictation.gui as gui

    root = Path(gui.__file__).parent
    bare = [f"{f.name}: {m[0]}" for f in root.rglob("*.py")
            for m in re.finditer(r"\bQ(ComboBox|SpinBox|DoubleSpinBox)\(",
                                 f.read_text(encoding="utf-8"))]  # fmt: skip
    assert bare == []


def test_a_file_dropped_on_the_transcript_is_opened(two, tmp_path):
    f = tmp_path / "mine.txt"
    f.write_text(VAN, encoding="utf-8")
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(f))])
    box = two.page.transcript
    assert box.canInsertFromMimeData(data)
    box.insertFromMimeData(data)
    assert box.toPlainText() == VAN
    words = QMimeData()
    words.setText("Q. Typed.")
    box.selectAll()
    box.insertFromMimeData(words)
    assert box.toPlainText() == "Q. Typed."


def test_play_recordings_copies_the_answer_key(two, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    copied = []  # (never the real clipboard)
    monkeypatch.setattr(QGuiApplication, "clipboard",
                        lambda: SimpleNamespace(setText=copied.append))  # fmt: skip
    two.win.navigate("results")
    page = two.win.pages["results"]
    page.table.selectRow(0)
    page.copy_btn.click()
    assert copied[0].splitlines() == VAN.splitlines()
    assert page.copy_btn.text() == "Copied"
    page._copied_shown()
    assert page.copy_btn.text() == "Copy answer key"
    (two.van.parents[1] / "media" / "van answer key.txt").unlink()
    page.copy_btn.click()
    assert len(copied) == 1 and _problem_titles(two.win) == ["Couldn't read the answer key"]


def test_opening_a_file_can_be_undone_and_an_empty_one_changes_nothing(two, tmp_path,
                                                                       monkeypatch):  # fmt: skip
    from steno_dictation.gui.pages import grade

    problems = []
    monkeypatch.setattr(grade, "show_problem", lambda *a, **k: problems.append(str(a[2])))
    box = two.page.transcript
    box.setPlainText("what I typed")
    for name, data in (("empty.txt", b""), ("empty.rtf", rb"{\rtf1\ansi\pard\par}")):
        (tmp_path / name).write_bytes(data)
        two.page.load_file(tmp_path / name)
        assert box.toPlainText() == "what I typed" and f"{name} is empty" in problems[-1]
    (tmp_path / "mine.txt").write_text("Q. Hello?\nA. Hi.\n", encoding="utf-8")
    two.page.load_file(tmp_path / "mine.txt")
    assert box.toPlainText() == "Q. Hello?\nA. Hi.\n"
    box.undo()
    assert box.toPlainText() == "what I typed"


# --- from the 2026-12-31 mutation sweep: which recording ----------------------------
def _run_ends(page) -> None:
    page._run_changed(SimpleNamespace(active=True))
    page._run_changed(SimpleNamespace(active=False))


def _list_again(two) -> None:
    two.win.navigate("results")
    two.win.navigate("grade")


def test_with_nothing_written_a_new_recording_is_picked_even_over_a_choice(two):
    """They'll write from the one just made; a run that made nothing leaves the choice alone."""
    p = two.page
    _pick(p, two.fire)
    _run_ends(p)
    assert p.recording.currentData() == str(two.fire)
    p._run_changed(SimpleNamespace(active=True))
    newer = _rec(two.van.parents[4], two.win.state.get("name"), "newer", FIRE, made=4_000_000_000)
    p._run_changed(SimpleNamespace(active=False))
    assert p.recording.currentData() == str(newer)
    assert "made Oct 02, 2096" in p.rec_info.text()


def test_the_recording_a_transcript_matched_stays_picked(two):
    p = two.page
    p.transcript.setPlainText(FIRE)
    p._settled()  # switched to it
    _list_again(two)
    assert p.recording.currentData() == str(two.fire)
    p.notice.action.click()  # back to the other
    _list_again(two)
    assert p.recording.currentData() == str(two.van)
    _rec(two.van.parents[4], two.win.state.get("name"), "newer", FIRE, made=4_000_000_000)
    for _ in range(2):  # a newer one comes first in the list: still the one picked
        _list_again(two)
        assert p.recording.currentData() == str(two.van)


def test_another_jobs_recording_stays_picked_even_as_the_newest_of_all(two):
    p = two.page
    newest = _rec(two.van.parents[4], "old-job", "newest", FIRE, made=4_000_000_000)
    _list_again(two)
    assert p.recording.currentData() == str(two.van)  # only this job's is picked for you
    _pick(p, newest)
    _list_again(two)
    assert p.recording.currentIndex() == 0 and p.recording.currentData() == str(newest)


def test_a_deleted_choice_stays_gone_until_another_is_picked(two):
    import shutil

    p = two.page
    _pick(p, two.fire)
    shutil.rmtree(two.fire)
    p.transcript.setPlainText("Q. Too short to match?")
    for _ in range(2):  # however often the list is made again
        _list_again(two)
        assert p.recording.currentIndex() == -1 and "isn't there any more" in p.why_not.text()
    _pick(p, two.van)
    assert p.why_not.isHidden()


def test_cancelling_the_answer_key_dialog_goes_back_to_what_was_picked(
    two, tmp_path, monkeypatch
):  # fmt: skip
    p = two.page
    answers = [("", ""), (str(tmp_path / "my answer key.txt"), ""), ("", "")]
    (tmp_path / "my answer key.txt").write_text(VAN, encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: answers.pop(0))

    def other_key():
        p.recording.setCurrentIndex(p.recording.findText("Another answer key file…"))
        p.recording.activated.emit(p.recording.currentIndex())

    _pick(p, two.fire)
    other_key()
    assert p.recording.currentData() == str(two.fire)
    other_key()
    assert p.recording.currentText() == "my (answer key file)"
    other_key()
    assert p.recording.currentText() == "my (answer key file)"
    p.recording.setCurrentIndex(-1)  # nothing picked
    p._recording, answers[:] = None, [("", "")]
    other_key()
    assert p.recording.currentIndex() == -1 and p._recording is None


@pytest.mark.parametrize("other", ["a-job", "zz-job"])
def test_recordings_with_the_same_name_are_told_apart_by_their_job(qtbot, tmp_path, other):
    """Two jobs' recordings of one script: this job's is meant, though the other is newer, and
    the notice says which job and names the other one."""
    win = make_window(qtbot, tmp_path)
    job = win.state.get("name")
    _rec(tmp_path, job, "van", VAN)
    fire = _rec(tmp_path, job, "fire", FIRE, made=1_700_000_000)
    _rec(tmp_path, other, "fire", FIRE, made=1_800_000_000)
    win.navigate("grade")
    p = win.pages["grade"]
    p.transcript.setPlainText(FIRE)
    p._settled()
    assert p.recording.currentData() == str(fire)
    said = p.notice.text.text()
    assert f"matches <b>fire ({job})</b>" in said and "instead of <b>van</b>" in said
    assert f"It fits <b>fire ({other})</b> just as well" in said


def test_an_answer_key_file_is_called_by_its_title(two, tmp_path, monkeypatch):
    p, mine = two.page, tmp_path / "mine answer key.txt"
    mine.write_text(VAN[:150], encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(mine), ""))
    p.recording.setCurrentIndex(p.recording.count() - 1)
    p.recording.activated.emit(p.recording.currentIndex())
    p.transcript.setPlainText(FIRE)
    p._settled()
    said = p.notice.text.text()
    assert "matches <b>fire</b>" in said and "instead of <b>mine</b>" in said
    assert "just as well" not in said


def test_going_back_to_an_older_pick_lasts(two):
    p = two.page
    _pick(p, two.fire)
    p.transcript.setPlainText(VAN)
    p._settled()
    assert p.recording.currentData() == str(two.van)  # switched
    p.notice.action.click()
    _list_again(two)  # this job's newest isn't put back in its place
    assert p.recording.currentData() == str(two.fire)


def test_a_graded_recording_stays_picked_when_a_newer_one_is_made(two):
    p = two.page
    kept = p.recording.currentData()
    text = FIRE if kept == str(two.fire) else VAN
    p.transcript.setPlainText(text)
    p.run_grade()
    _rec(two.van.parents[4], two.win.state.get("name"), "newer", text, made=4_000_000_000)
    _list_again(two)
    assert p.recording.currentData() == kept


def test_grade_my_transcript_keeps_the_recording_it_was_pressed_on(two):
    """An earlier transcript may still be in the box: it's only said to match another."""
    p = two.page
    p.transcript.setPlainText(VAN)
    p._settled()
    two.win.state.request_grade(two.fire)
    p.shown()
    assert p.recording.currentData() == str(two.fire)
    assert "looks like <b>van" in p.notice.text.text() and not p.notice.isHidden()
    p.shown()  # asked once: coming back later doesn't pick it again
    assert p.recording.currentData() == str(two.fire)
    _pick(p, two.van)
    p.shown()
    assert p.recording.currentData() == str(two.van)


def test_an_answer_key_file_that_fits_is_kept(two, tmp_path, monkeypatch):
    p, mine = two.page, tmp_path / "from my teacher.txt"
    mine.write_text(VAN, encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(mine), ""))
    p.recording.setCurrentIndex(p.recording.count() - 1)
    p.recording.activated.emit(p.recording.currentIndex())
    p.transcript.setPlainText(VAN)
    p._settled()  # the recording of the same script fits just as well
    assert p.recording.currentData() == str(mine) and p.notice.isHidden()


def test_the_notice_stays_while_its_true_and_no_longer(two):
    p = two.page
    p.transcript.setPlainText(FIRE)
    p._settled()
    p.transcript.setPlainText(FIRE.replace("old radio", "older radio"))
    p._settled()  # still matches: still says it switched
    assert "matches <b>fire" in p.notice.text.text() and not p.notice.isHidden()
    p.transcript.setPlainText(VAN)
    _pick(p, two.fire)
    assert "looks like <b>van" in p.notice.text.text() and not p.notice2.isHidden()
    p.transcript.setPlainText(VAN.splitlines()[0])  # too little left to tell
    p._settled()
    assert p.notice.isHidden() and p.notice2.isHidden()


def test_grade_says_what_is_missing(qtbot, tmp_path):
    """The line under Grade, and whether the button works."""
    win = make_window(qtbot, tmp_path)
    win.navigate("grade")
    p = win.pages["grade"]
    assert p.why_not.text() == "Paste or open your transcript." and not p.grade_btn.isEnabled()
    p.transcript.setPlainText(VAN)
    assert p.why_not.text() == "Pick the recording you wrote from, in step 1."
    assert not p.grade_btn.isEnabled()  # no recording at all: nothing to look through
    _rec(tmp_path, "old-job", "fire", FIRE)
    _list_again(SimpleNamespace(win=win))
    assert p.recording.currentIndex() == -1 and p.grade_btn.isEnabled()  # it can be looked for
    van = _rec(tmp_path, win.state.get("name"), "van", VAN)
    _list_again(SimpleNamespace(win=win))
    assert p.recording.currentData() == str(van)
    assert p.why_not.isHidden() and p.why_not.text() == "" and p.grade_btn.isEnabled()
    p._set_reading(object())
    assert p.why_not.text() == "Reading the file… Press Clear to stop."
    assert not p.grade_btn.isEnabled()


def test_opening_a_long_file_keeps_the_keyboard_off_clear(two, tmp_path, qtbot, monkeypatch):
    """Open and Grade are off while it's read: a second Space would press Clear instead."""
    from steno_dictation.gui.pages import grade

    monkeypatch.setattr(grade, "run_in_background", lambda fn, done: None)
    two.win.show()
    two.win.activateWindow()
    p = two.page
    for w in (p.open_btn, p.grade_btn):
        p._set_reading(None)
        p.transcript.setPlainText(VAN)
        w.setFocus()
        qtbot.waitUntil(w.hasFocus, timeout=5000)
        p.load_file(tmp_path / "long.pdf")
        assert p.focusWidget() is p.transcript and p.transcript.isReadOnly()
    p._set_reading(None)
    p.recording.setFocus()
    p.load_file(tmp_path / "long.pdf")  # dropped on the box: the keyboard stays where it was
    assert p.focusWidget() is p.recording


# --- from the 2026-12-31 mutation sweep: the grades ----------------------------
def test_miss_for_ms_counts_only_when_its_box_is_ticked(two):
    p = two.page
    assert not p.titles.isChecked() and p.rules().variants  # as on certification exams
    p.titles.setChecked(True)
    assert not p.rules().variants and p._tile == "custom"
    p.select_tile("balanced")
    assert not p.titles.isChecked()
    p.select_tile("custom")
    assert p.titles.isChecked() and not p.rules().variants


def test_my_rules_are_only_the_ones_ticked_by_hand(two):
    p = two.page
    p.transcript.setPlainText(SLIPPED)
    p.run_grade()
    for key in ("balanced", "words", "exam"):
        p.select_tile(key)
        assert p._mine is None and p.tiles["custom"].isHidden()
        assert [k for k, t in p.tiles.items() if t.isChecked()] == [key]
    p.select_tile("custom")  # there are none yet: nothing changes
    assert p._tile == "exam"
    p.numbers.setChecked(not p.numbers.isChecked())
    mine = p._mine
    assert mine == p.rules() and not p.tiles["custom"].isHidden()
    p.select_tile("words")
    assert p._mine == mine  # picking a grade leaves them


def test_the_result_names_the_job_and_says_a_mismatch_once(two):
    p = two.page
    p.transcript.setPlainText(VAN)
    _pick(p, two.fire)
    p.run_grade()
    assert p.against.text() == "Checked against <b>fire</b> · old-job"
    assert "more than half the words differ" in p.mismatch.text.text()
    assert "More than half" not in p.notes.text.text()  # the same thing, in the notes
    assert "fire" not in p.view.toPlainText().splitlines()[0]  # the page's heading has it
    g = p._grade
    p._grade = None
    notes = ["More than half the words differ.", "The transcript stops early."]
    p._analysis = SimpleNamespace(mismatched=True, grade=lambda rules: replace(g, notes=notes))
    p._render()
    assert p.notes.text.text() == "The transcript stops early."


def test_pressing_grade_again_is_a_new_try_and_coming_back_isnt(two):
    p = two.page
    p.transcript.setPlainText(VAN)
    p.run_grade()
    p.save_result()
    (first,) = history.attempts()
    _list_again(two)  # nothing changed: still the saved result
    assert p.save_btn.text() == "Saved" and p._attempt.folder == first.folder
    p.run_grade()  # Grade pressed again: a new try, to save on its own
    assert p.save_btn.text() == "Save to my progress" and p.save_btn.isEnabled()
