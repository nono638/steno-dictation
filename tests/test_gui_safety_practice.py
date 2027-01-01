"""Play recordings, Grade transcript, and Track progress under rapid clicks, long or strange
input, files that can't be read, and things that happen while a question is open (the
2026-12-31 safety audit). Fixtures: gui_helpers."""

import json
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from gui_helpers import (  # noqa: F401
    _fake_recording,
    _problem_titles,
    _progress,
    _save,
    _saved_attempts,
    isolated,
    make_window,
)
from steno_dictation.errors import UserError
from steno_dictation.grading import files, history
from steno_dictation.gui.pages import grade as grade_mod
from steno_dictation.service.results import list_all_takes, list_takes

LEFT = Qt.MouseButton.LeftButton
WORDS = ("the witness said that he was at home on the night of the fire with his sister and "
         "left her car near an old warehouse because smoke came from a window").split()  # fmt: skip


def _name(n: int) -> str:
    """A word of its own for every line: "Zaab"."""
    return "Z" + "".join(chr(97 + n // 26**i % 26) for i in (2, 1, 0))


def _script(words: int, start: int = 0) -> str:
    """A Q&A script of about ``words`` words, no two lines alike."""
    lines = []
    for n in range(words // 10):
        said = [WORDS[(start + n * 7 + i * (1 + n % 5)) % len(WORDS)] for i in range(9)]
        lines.append(f"{'QA'[n % 2]}. {_name(start + n)} {' '.join(said)}{'?.'[n % 2]}")
    return "\n".join(lines) + "\n"


SHORT, LONG = _script(300), _script(3000)  # graded at once; in the background


def _grade_page(qtbot, tmp_path, key, name="r1"):
    """The Grade page with one recording picked; its answer key is ``key``."""
    win = make_window(qtbot, tmp_path)
    folder = _fake_recording(tmp_path, job=win.state.get("name"), name=name)
    (folder / f"{name} answer key.txt").write_text(key, encoding="utf-8")
    win.show()
    win.navigate("grade")
    page = win.pages["grade"]
    assert page.recording.currentData() == str(folder)
    return SimpleNamespace(win=win, page=page, folder=folder)


class _Held:
    """Stands in for ``run_in_background``: each call waits until the test answers it."""

    def __init__(self, monkeypatch):
        self.calls = []
        monkeypatch.setattr(grade_mod, "run_in_background",
                            lambda fn, done: self.calls.append((fn, done)))  # fmt: skip

    def answer(self, n=0) -> None:
        fn, done = self.calls.pop(n)
        try:
            result, error = fn(), None
        except Exception as e:  # noqa: BLE001 - as the real one does
            result, error = None, e
        done(result, error)


# --- the tables --------------------------------------------------------------------------------
def _measurements(table, fill) -> int:
    """How many cells Qt measures (to fit the columns) while ``fill`` runs."""
    delegate, counted = table.itemDelegate(), []

    class Counting(type(delegate)):
        def sizeHint(self, option, index):  # noqa: N802 (Qt naming)
            counted.append(1)
            return super().sizeHint(option, index)

    ours = Counting(table)
    table.setItemDelegate(ours)
    QTest.qWait(1)
    counted.clear()
    fill()
    QTest.qWait(1)
    table.setItemDelegate(delegate)
    return len(counted)


def test_opening_track_progress_again_measures_each_result_a_few_times_only(qtbot, tmp_path):
    """It was once for every cell set: 100 results froze the window for 6 seconds."""
    _saved_attempts(20, html=False)
    win = make_window(qtbot, tmp_path)
    win.show()
    win.navigate("progress")
    page = win.pages["progress"]
    cells = page.table.rowCount() * page.table.columnCount()
    assert cells == 220
    assert _measurements(page.table, page.shown) <= 6 * cells
    header = page.table.horizontalHeader()
    from steno_dictation.gui.pages.progress import RECORDING

    modes = {header.sectionResizeMode(c) for c in range(11) if c != RECORDING}
    assert modes == {header.ResizeMode.ResizeToContents}
    assert header.sectionResizeMode(RECORDING) == header.ResizeMode.Interactive


def test_searching_recordings_waits_for_the_typing_and_measures_little(qtbot, tmp_path,
                                                                       monkeypatch):  # fmt: skip
    from steno_dictation.gui.pages import results as results_mod

    win = make_window(qtbot, tmp_path)
    for n in range(20):
        folder = _fake_recording(tmp_path, job=win.state.get("name"), name=f"r{n}")
        (folder / "details" / "media.json").write_text(json.dumps({"name": f"fire-{n}"}))
    win.show()
    win.navigate("results")
    page = win.pages["results"]
    looks = []
    monkeypatch.setattr(results_mod, "list_takes", lambda d: looks.append(d) or list_takes(d))
    QTest.keyClicks(page.search, "fire")
    assert looks == [] and page.table.rowCount() == 20
    qtbot.waitUntil(lambda: looks != [], timeout=10000)
    assert len(looks) == 1
    QTest.keyClicks(page.search, "-1")
    QTest.keyClick(page.search, Qt.Key.Key_Return)  # Enter: now
    assert len(looks) == 2 and page.table.rowCount() == 11
    cells = page.table.rowCount() * page.table.columnCount()
    assert _measurements(page.table, page.refresh) <= 6 * cells


def test_changing_many_results_looks_at_the_pick_once(qtbot, tmp_path, monkeypatch):
    _saved_attempts(20, html=False)
    page = _progress(qtbot, tmp_path)
    page.table.selectAll()
    looks, real = [], page.selected
    monkeypatch.setattr(page, "selected", lambda: looks.append(1) or real())
    page.set_tag("Serious", True)
    assert len(page.selected()) == 20 and all("Serious" in a.tags for a in history.attempts())
    assert len(looks) < 15  # not once a row


# --- files that can't be read ------------------------------------------------------------------
STRANGE = [b"[]", b"null", b"", b"\xff\xfe\x00\x81", b"{", b'"text"', b"{}",
           json.dumps({"target_wpm": "fast", "nominal_wpm": [1], "duration_s": "long",
                       "words": {}, "passed": "yes", "method": 5, "timeline": [1],
                       "asr": {"wer": "x", "gap_count": "two", "gaps": [1, {"audio_s": "z"}],
                               "max_abs_dev_pct": None}}).encode(),
           b'{"target_wpm": NaN, "nominal_wpm": Infinity, "duration_s": NaN, "words": NaN, '
           b'"asr": {"wer": NaN, "gap_count": 1, "gaps": [{"audio_s": NaN}]}}',
           b'{"name": ["a"], "caption": 5, "category": [], "cast": 3}']  # fmt: skip


@pytest.mark.parametrize("raw", STRANGE, ids=range(len(STRANGE)))
def test_the_app_starts_and_lists_recordings_whatever_is_in_their_files(qtbot, tmp_path, raw):
    folder = _fake_recording(tmp_path, job="other-job")
    for name in ("result.json", "script.json", "media.json"):
        (folder / "details" / name).write_bytes(raw)
    (folder / "report.md").write_bytes(b"\xff\xfe **PASS** \x81")
    (folder / "script.txt").write_bytes(b"\xff\x81")
    (folder / "r1 answer key.txt").unlink()  # (nothing for the start-up tidying to move)
    win = make_window(qtbot, tmp_path)
    page = win.pages["results"]
    page.scope.setCurrentIndex(page.scope.findData("all"))
    assert page.table.rowCount() == 1
    win.navigate("grade")
    grade = win.pages["grade"]
    grade.recording.setCurrentIndex(0)
    grade.recording.activated.emit(0)


def test_a_locked_or_vanished_recording_is_left_out_not_an_error(tmp_path, monkeypatch):
    """A file being replaced by a run, or held by another program, can't be opened for a
    moment; every letter typed in the search then showed a crash window."""
    from pathlib import Path

    folder = _fake_recording(tmp_path, job="a")
    other = _fake_recording(tmp_path, job="b")
    jobs = tmp_path / "outputs" / "jobs"
    real_read, real_stat = Path.read_text, Path.stat

    def read(self, *a, **k):
        if self.parent == folder / "details":
            raise PermissionError(13, "Permission denied")
        return real_read(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read)
    assert {t.folder for t in list_all_takes(jobs)} == {folder, other}  # (without its numbers)

    def stat(self, **k):
        if self == folder / "r1.wav":
            raise PermissionError(13, "Permission denied")
        return real_stat(self, **k)

    monkeypatch.setattr(Path, "stat", stat)
    assert [t.folder for t in list_all_takes(jobs)] == [other]
    monkeypatch.setattr(Path, "iterdir", lambda self: (_ for _ in ()).throw(
        PermissionError(13, "Permission denied")))  # fmt: skip
    assert list_all_takes(jobs) == [] and list_takes(jobs / "a") == []


def test_a_damaged_result_says_so_instead_of_crashing(qtbot, tmp_path):
    _saved_attempts(2, html=False)
    win = make_window(qtbot, tmp_path)
    win.show()
    win.navigate("progress")
    page = win.pages["progress"]
    for act in (lambda: QTest.mouseClick(page.discard_btn, LEFT),
                lambda: page.set_tag("Exam", True)):  # fmt: skip
        page.table.selectRow(0)
        (page.selected()[0].folder / "grade.json").write_text("{", encoding="utf-8")
        act()
        (title,) = _problem_titles(win)
        assert title.startswith("Couldn't change the")
    assert page.table.rowCount() == 0


# --- long and strange transcripts --------------------------------------------------------------
def test_a_long_transcript_is_graded_in_the_background(qtbot, tmp_path, monkeypatch):
    p = _grade_page(qtbot, tmp_path, LONG).page
    threads, real = [], grade_mod.analyze
    monkeypatch.setattr(grade_mod, "analyze", lambda *a, **k: (
        threads.append(threading.current_thread() is threading.main_thread()),
        real(*a, **k))[1])  # fmt: skip
    p.transcript.setPlainText(LONG)
    QTest.mouseClick(p.grade_btn, LEFT)
    assert p.grade_btn.text() == "Grading…" and p._grade is None
    QTest.mouseClick(p.grade_btn, LEFT)  # again: it's already on it
    qtbot.waitUntil(lambda: p._grade is not None, timeout=60000)
    assert p._grade.errors == 0 and p.save_btn.isEnabled() and threads == [False]
    assert p.grade_btn.text() == "Grade" and not p.result.isHidden()


def test_only_the_newest_grading_counts_and_one_runs_at_a_time(qtbot, tmp_path, monkeypatch):
    p = _grade_page(qtbot, tmp_path, LONG).page
    held = _Held(monkeypatch)
    p.transcript.setPlainText(LONG)
    QTest.mouseClick(p.grade_btn, LEFT)
    for n in (3, 5):  # edited twice while the first is being compared
        p.transcript.setPlainText(p.transcript.toPlainText().replace(_name(n), "Wrong"))
        p._settled()
    assert len(held.calls) == 1
    held.answer()  # the first: not the text in the box any more
    assert p._grade is None and p.grade_btn.text() == "Grading…" and len(held.calls) == 1
    held.answer()
    assert p._grade.errors == 2 and p.save_btn.isEnabled() and held.calls == []
    assert p.grade_btn.text() == "Grade"


def test_an_answer_that_comes_while_typing_is_worked_out_again_not_lost(qtbot, tmp_path,
                                                                        monkeypatch):  # fmt: skip
    p = _grade_page(qtbot, tmp_path, LONG).page
    held = _Held(monkeypatch)
    p.transcript.setPlainText(LONG)
    p.run_grade()
    p.transcript.setPlainText(LONG + "x")
    held.answer()  # half a second hasn't gone by
    assert p._grade is None
    p.transcript.setPlainText(LONG)  # what it was: the same text must not wait forever
    p._settled()
    held.answer()
    assert p._grade.errors == 0 and p.grade_btn.text() == "Grade"


def test_nothing_is_saved_while_an_edit_is_being_graded(qtbot, tmp_path, monkeypatch):
    p = _grade_page(qtbot, tmp_path, LONG).page
    held = _Held(monkeypatch)
    p.transcript.setPlainText(LONG)
    p.run_grade()
    held.answer()
    p.transcript.setPlainText(LONG.replace(_name(5), "Wrong"))
    p.save_result()  # before it settled: what's in the box isn't graded yet
    assert history.attempts() == [] and not p.save_btn.isEnabled()
    assert "updating the grade" in p.saves.text()
    p.tiles["words"].click()  # another tile of the old grade
    assert not p.save_btn.isEnabled()
    held.answer()
    QTest.mouseClick(p.save_btn, LEFT)
    (saved,) = history.attempts()
    assert saved.errors == 1 and "Wrong" in saved.transcript.read_text(encoding="utf-8")


def test_grading_that_fails_leaves_the_button_ready(qtbot, tmp_path, monkeypatch):
    got = _grade_page(qtbot, tmp_path, LONG)
    p, held = got.page, _Held(monkeypatch)
    p.transcript.setPlainText(LONG)
    p.run_grade()
    p.transcript.clear()
    p._settled()
    held.answer()
    assert p._grade is None and p.result.isHidden() and p.grade_btn.text() == "Grade"
    monkeypatch.setattr(grade_mod, "analyze", lambda *a, **k: 1 / 0)
    p.transcript.setPlainText(LONG)
    p.run_grade()
    held.answer()
    assert _problem_titles(got.win) == ["Couldn't grade the transcript"]
    assert p.grade_btn.isEnabled() and p.grade_btn.text() == "Grade"


def test_a_transcript_far_longer_than_its_key_is_refused_with_both_counts(qtbot, tmp_path):
    got = _grade_page(qtbot, tmp_path, SHORT)
    p = got.page
    p.transcript.setPlainText(_script(9000, start=5000))
    QTest.mouseClick(p.grade_btn, LEFT)
    (title,) = _problem_titles(got.win)
    assert title == "Couldn't grade the transcript"
    assert p.result.isHidden() and p.grade_btn.text() == "Grade" and p.grade_btn.isEnabled()
    with pytest.raises(UserError, match=r"has 9,900 words.*has only 330,"):
        files.check_length(_script(9000), SHORT)
    files.check_length(LONG, SHORT)  # longer, but it could be


@pytest.mark.parametrize("text, said", [
    ("a" * 1_000_000, "too long"), ("word " * 200_000, "too long"), ("a" * 5000, "in a row"),
    ("Q. Hi" + " " * 5000 + "x", "in a row"),
], ids=["one huge word", "too many words", "no spaces", "only spaces"])  # fmt: skip
def test_text_that_cant_be_a_transcript_isnt_opened_or_pasted(qtbot, tmp_path, text, said):
    """The box took minutes to show them."""
    got = _grade_page(qtbot, tmp_path, SHORT)
    p, f = got.page, tmp_path / "strange.txt"
    f.write_text(text, encoding="utf-8")
    p.transcript.setPlainText("what I typed")
    p.load_file(f)
    qtbot.waitUntil(lambda: p.open_btn.text() == "Open a file…", timeout=20000)
    assert _problem_titles(got.win) == ["Couldn't open the transcript"]
    data = QMimeData()
    data.setText(text)
    p.transcript.insertFromMimeData(data)
    assert _problem_titles(got.win) == ["Couldn't paste the transcript"]
    assert p.transcript.toPlainText() == "what I typed"  # whole, never cut
    with pytest.raises(UserError, match=said):
        files.check_text(text)


def test_pasting_again_and_again_stops_at_what_one_transcript_can_have(qtbot, tmp_path,
                                                                       monkeypatch):  # fmt: skip
    from steno_dictation.gui import grading_widgets

    monkeypatch.setattr(grading_widgets, "MAX_CHARS", int(len(SHORT) * 2.5))
    got = _grade_page(qtbot, tmp_path, SHORT)
    box, data = got.page.transcript, QMimeData()
    data.setText(SHORT)
    for _ in range(4):
        box.insertFromMimeData(data)
    assert box.toPlainText() == SHORT * 2 and len(_problem_titles(got.win)) == 2
    box.selectAll()
    box.insertFromMimeData(data)  # in place of it: there's room
    assert box.toPlainText() == SHORT


def _pdf(path, pages: int) -> None:
    from PySide6.QtGui import QPainter, QPdfWriter

    writer = QPdfWriter(str(path))
    writer.setResolution(96)
    paint = QPainter(writer)
    for n in range(pages):
        if n:
            writer.newPage()
        paint.drawText(60, 60, f"Q. What is on page {n + 1}?")
    paint.end()


def test_a_pdf_is_read_in_the_background_and_the_last_file_opened_counts(qtbot, tmp_path,
                                                                         monkeypatch):  # fmt: skip
    p = _grade_page(qtbot, tmp_path, SHORT).page
    _pdf(tmp_path / "mine.pdf", 2)
    p.transcript.setPlainText("what I typed")
    held = _Held(monkeypatch)
    p.load_file(tmp_path / "mine.pdf")
    assert p.open_btn.text() == "Reading…" and not p.open_btn.isEnabled()
    assert p.transcript.isReadOnly() and not p.grade_btn.isEnabled()
    assert "Reading the file" in p.why_not.text()
    (tmp_path / "other.txt").write_text(SHORT, encoding="utf-8")
    p.load_file(tmp_path / "other.txt")
    held.answer()  # the PDF, too late
    assert p.transcript.toPlainText() == SHORT and not p.transcript.isReadOnly()
    p.load_file(tmp_path / "mine.pdf")
    held.answer()
    assert "page 2?" in p.transcript.toPlainText().lower()
    assert p.open_btn.text() == "Open a file…" and p.open_btn.isEnabled()
    p.transcript.undo()  # as with any opened file
    assert p.transcript.toPlainText() == SHORT
    p.load_file(tmp_path / "mine.pdf")
    p._clear()  # Clear gives up on it
    held.answer()
    assert p.transcript.toPlainText() == "" and p.open_btn.isEnabled()


def test_a_pdf_with_hundreds_of_pages_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "MAX_PAGES", 2)
    _pdf(tmp_path / "day.pdf", 3)
    with pytest.raises(UserError, match="has 3 pages, too many"):
        files.read_transcript(tmp_path / "day.pdf")


def test_space_pressed_again_never_reaches_clear(qtbot, tmp_path, monkeypatch):
    """A button that's turned off hands the keyboard to the next one: Clear, beside it."""
    got = _grade_page(qtbot, tmp_path, LONG)
    p, held = got.page, _Held(monkeypatch)
    got.win.activateWindow()
    p.transcript.setPlainText(LONG)
    p.grade_btn.setFocus()
    qtbot.waitUntil(p.grade_btn.hasFocus, timeout=5000)
    QTest.keyClick(p.grade_btn, Qt.Key.Key_Space)
    assert p.grade_btn.hasFocus()
    held.answer()
    _pdf(tmp_path / "mine.pdf", 1)
    p.open_btn.setFocus()
    p.load_file(tmp_path / "mine.pdf")
    assert p.transcript.hasFocus()


def test_too_many_errors_to_draw_are_counted_and_the_page_says_so(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(grade_mod, "MOST_MARKS", 5)
    p = _grade_page(qtbot, tmp_path, SHORT).page
    p.transcript.setPlainText(SHORT.replace(" the ", " wrong "))
    p.run_grade()
    shown, errors = p.view.toPlainText(), p._grade.errors
    assert errors > 10 and f"{errors} errors" in p.score.text()
    assert "only the first 5 differences are marked" in shown
    assert shown.count("[the]") == 5
    assert SHORT.replace(" the ", " wrong ").split()[-1] in shown  # the transcript is whole
    p.save_result()
    page = history.attempts()[0].graded_view.read_text(encoding="utf-8")
    assert page.count("[the]") == errors and "only the first" not in page


def test_changing_a_saved_grade_doesnt_compare_the_texts_again(qtbot, tmp_path, monkeypatch):
    p = _grade_page(qtbot, tmp_path, SHORT).page
    p.transcript.setPlainText(SHORT.replace(_name(3), _name(3).lower()))
    p.run_grade()
    p.save_result()
    monkeypatch.setattr(history, "analyze", lambda *a, **k: 1 / 0)
    p.tiles["words"].click()
    p.save_result()
    (saved,) = history.attempts()
    assert saved.preset == "words" and saved.scores["exam"]["errors"] == 1


# --- while "How are you feeling?" is open ------------------------------------------------------
def _asked(p, monkeypatch, meanwhile):
    p.state.settings["ask_feeling"] = True

    def ask(_parent):
        meanwhile()
        return 7

    monkeypatch.setattr(grade_mod, "ask_feeling", ask)


def test_a_recording_made_again_while_asking_how_you_feel(qtbot, tmp_path, monkeypatch):
    """The errors were saved from one answer key and the scores from the other."""
    got = _grade_page(qtbot, tmp_path, SHORT)
    p = got.page
    p.transcript.setPlainText(SHORT.replace(_name(3), "Wrong"))
    p.run_grade()
    assert p._grade.errors == 1

    def made_again():
        key = history.Recording.from_take(got.folder).key_file
        p._run_changed(SimpleNamespace(active=True))
        with open(key, "w", encoding="utf-8") as f:
            f.write(_script(300, start=900))
        p._run_changed(SimpleNamespace(active=False))
        assert p._grade.errors > 50

    _asked(p, monkeypatch, made_again)
    QTest.mouseClick(p.save_btn, LEFT)
    (saved,) = history.attempts()
    assert saved.errors == 1 == saved.scores["exam"]["errors"] and saved.feeling == 7
    assert p.save_btn.isEnabled() and p.save_btn.text() == "Save to my progress"  # the new one


def test_a_job_opened_while_asking_how_you_feel_loses_nothing(qtbot, tmp_path, monkeypatch):
    p = _grade_page(qtbot, tmp_path, SHORT).page
    p.transcript.setPlainText(SHORT)
    p.run_grade()
    _asked(p, monkeypatch, p._job_reset)
    QTest.mouseClick(p.save_btn, LEFT)
    (saved,) = history.attempts()
    assert saved.errors == 0 and p.result.isHidden() and p._attempt is None


# --- deleting ----------------------------------------------------------------------------------
def test_deleting_results_defaults_to_no_and_leaves_nothing_picked(qtbot, tmp_path, monkeypatch):
    for n in range(4):
        _save(datetime(2026, 10, 1, 9) + timedelta(days=n))
    win = make_window(qtbot, tmp_path)
    win.show()
    win.activateWindow()
    win.navigate("progress")
    page = win.pages["progress"]
    sb, defaults = QMessageBox.StandardButton, []

    def question(parent, title, text, buttons=sb.Yes | sb.No, default=sb.NoButton):
        defaults.append(default)
        return sb.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    page.table.selectRow(2)
    gone = page.selected()[0].folder
    page.delete_btn.setFocus()
    QTest.mouseClick(page.delete_btn, LEFT)
    assert defaults == [sb.No] and not gone.exists() and page.table.rowCount() == 3
    assert page.selected() == [] and not page.delete_btn.isEnabled()
    assert page.focusWidget() is page.table  # not the button after Delete
    QTest.mouseClick(page.delete_btn, LEFT)
    assert len(defaults) == 1 and page.table.rowCount() == 3


def test_deleting_a_tag_defaults_to_no(qtbot, monkeypatch):
    from steno_dictation.gui.grading_widgets import ManageTags

    sb, defaults = QMessageBox.StandardButton, []
    monkeypatch.setattr(QMessageBox, "question", lambda parent, title, text, buttons, default: (
        defaults.append(default), sb.No)[1])  # fmt: skip
    dialog = ManageTags()
    qtbot.addWidget(dialog)
    dialog.list.setCurrentRow(0)
    dialog.delete_selected()
    assert defaults == [sb.No] and dialog.list.count() == 2
