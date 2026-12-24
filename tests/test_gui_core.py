"""The GUI's building blocks on their own: the run bar, widgets, field editors, engine pickers,
the theme, and the main window's file and run flows (2026-11-02 mutation triage)."""

import os
import time
import types
from dataclasses import dataclass, field
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_helpers import (  # noqa: E402, F401 (isolated: the autouse fixture applies here too)
    _answer_questions,
    _draft,
    _job_file,
    _problem_titles,
    fake_service,
    isolated,
    make_window,
)
from steno_dictation import layout  # noqa: E402
from steno_dictation.service import RunState  # noqa: E402
from steno_dictation.service.jobservice import RunEvent, RunInfo  # noqa: E402
from steno_dictation.service.recommend import OllamaStatus  # noqa: E402


def _state(tmp_path):
    from steno_dictation.gui.state import AppState

    return AppState(fake_service("done", tmp_path))


def _opened(monkeypatch) -> list[Path]:
    from PySide6.QtGui import QDesktopServices

    urls = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: urls.append(url) or True)
    return urls


# --- run bar -----------------------------------------------------------------------------------
def test_run_panel_counts_items_and_their_progress():
    from steno_dictation.gui.runbar import overall_fraction, phase_text

    info = RunInfo(phase="tts", item={"label": "qa-1", "index": 1, "total": 4}, fraction=0.5)
    assert phase_text(info) == "Recording the voices: qa-1 (2 of 4)"
    assert overall_fraction(info) == pytest.approx(0.375)  # one done, half of the second
    assert phase_text(RunInfo(phase="llm")) == "Writing the scripts"
    assert phase_text(RunInfo()) == "Starting"
    assert overall_fraction(RunInfo(item={"label": "x"})) is None  # no count: busy bar
    assert overall_fraction(RunInfo(item={"index": 3, "total": 3}, fraction=0.9)) == 1.0


def test_run_panel_marks_finished_and_current_steps(qtbot):
    from steno_dictation.gui.runbar import RunPanel

    panel = RunPanel()
    qtbot.addWidget(panel)
    panel.set_steps(["llm", "tts", "check"])
    box = panel.steps_box
    assert [box.itemAt(i).widget().text() for i in range(box.count())] == [
        "Scripts", "›", "Voices", "›", "Pace check"]  # fmt: skip
    panel.mark("tts")
    shown = [(lab.text(), lab.property("state")) for lab in panel.step_labels.values()]
    assert shown == [("✓ Scripts", "done"), ("Voices", "current"), ("Pace check", "")]
    panel.mark(None)  # starting: nothing is done or current yet
    shown = [(lab.text(), lab.property("state")) for lab in panel.step_labels.values()]
    assert shown == [("Scripts", ""), ("Voices", ""), ("Pace check", "")]


def _bar(qtbot, tmp_path):
    from steno_dictation.gui.runbar import RunBar

    state = _state(tmp_path)
    bar = RunBar(state)
    qtbot.addWidget(bar)

    def show(**kw):
        state.service._info = RunInfo(**kw)
        bar.show_run(state.run)

    return state, bar, show


_OUT = Path("outputs") / "jobs" / "fire"


def test_run_bar_after_writing_scripts_says_where_they_went(qtbot, tmp_path):
    from steno_dictation.gui.widgets import short_path

    _state, bar, show = _bar(qtbot, tmp_path)
    out = tmp_path / _OUT
    show(run_id=1, state=RunState.DONE, out_dir=out, scripts_only=True, started=100.0,
         finished=165.0)  # fmt: skip
    assert bar.text.text() == f"Finished. Saved in {short_path(layout.scripts_dir(out))}"
    assert bar.dot.kind == "done" and bar.details_btn.isHidden() and bar.text.toolTip() == ""
    assert bar.elapsed.text() == "took 1:05" and bar.panel.isHidden() and bar.stop_btn.isHidden()


def test_run_bar_after_a_run_with_warnings_counts_them_and_offers_details(qtbot, tmp_path):
    from steno_dictation.gui.widgets import short_path

    _state, bar, show = _bar(qtbot, tmp_path)
    out = tmp_path / _OUT
    show(run_id=2, state=RunState.DONE, out_dir=out, warnings=("No videos.", "No check."),
         started=100.0, finished=110.0)  # fmt: skip
    assert bar.text.text() == (
        "Finished, with 2 things to check (see Details). "
        f"Saved in {short_path(layout.media_dir(out))}"
    )
    assert bar.dot.kind == "stopping" and not bar.details_btn.isHidden()  # amber: look


def test_run_bar_after_a_failed_run_shows_the_error(qtbot, tmp_path):
    _state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=3, state=RunState.FAILED, out_dir=tmp_path / _OUT,
         error="Ollama isn't running.", started=100.0, finished=101.0)  # fmt: skip
    assert bar.text.text() == "Didn't finish: Ollama isn't running."
    assert bar.text.toolTip() == "Ollama isn't running." and bar.dot.kind == "failed"
    assert not bar.details_btn.isHidden()


def test_details_of_the_last_run_go_when_the_next_one_starts(qtbot, tmp_path):
    _state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=3, state=RunState.FAILED, out_dir=tmp_path / _OUT, error="No.", started=100.0,
         finished=101.0)  # fmt: skip
    show(run_id=4, state=RunState.STARTING, started=102.0)
    assert bar.details_btn.isHidden()


def test_a_new_job_clears_the_last_run_from_the_run_bar(qtbot, tmp_path):
    _state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=3, state=RunState.FAILED, out_dir=tmp_path / _OUT,
         error="Ollama isn't running.", started=100.0, finished=101.0)  # fmt: skip
    bar._job_reset()
    assert bar.text.text() == "Ready" and bar.dot.kind == "idle" and bar.text.toolTip() == ""
    assert bar.details_btn.isHidden() and bar.elapsed.text() == ""


def test_run_bar_after_a_stop_says_what_is_kept(qtbot, tmp_path):
    _state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=4, state=RunState.STOPPED, started=100.0, finished=130.0)
    assert bar.text.text() == "Stopped. Finished scripts and recordings are kept."
    assert bar.elapsed.text() == "took 0:30" and bar.details_btn.isHidden()


def test_run_bar_during_a_run_shows_the_step_and_only_stop(qtbot, tmp_path, monkeypatch):
    state, bar, show = _bar(qtbot, tmp_path)
    assert bar.readings.isHidden()  # the computer's readings: only while a run is active
    show(run_id=1, state=RunState.RUNNING, phase="tts", started=time.time() - 5)
    assert bar.text.text() == "Recording the voices…" and bar.dot.kind == "working"
    assert not bar.readings.isHidden()
    assert not bar.panel.isHidden() and not bar.stop_btn.isHidden() and bar.stop_btn.isEnabled()
    assert bar.elapsed.text().endswith("elapsed") and bar.details_btn.isHidden()
    assert list(bar.panel.step_labels) == ["llm", "tts", "check"]
    assert all(w.parent() is bar.bar for w in (bar.stop_btn, bar.log_btn, bar.readings))

    stops = []
    monkeypatch.setattr(state, "stop_run", lambda: stops.append(1) or True)
    bar.stop_btn.click()
    assert stops == [1] and not bar.stop_btn.isEnabled()  # one click is enough
    show(run_id=1, state=RunState.STOPPING, phase="tts", started=time.time() - 5)
    assert bar.text.text().startswith("Stopping") and bar.dot.kind == "stopping"
    assert not bar.stop_btn.isEnabled()


def test_run_panel_names_a_local_writer_and_its_progress(qtbot, tmp_path):
    from steno_dictation.gui.runbar import DETAILS

    _state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.RUNNING, phase="llm", started=time.time() - 200,
         item={"label": "qa-1", "index": 0, "total": 2}, fraction=0.5,
         llm={"provider": "ollama", "model": "gemma4:26b", "local": True})  # fmt: skip
    bar._phase_started["llm"] = time.time() - 100  # a quarter done in 100 s
    bar._tick()
    p = bar.panel
    assert p.title.text() == "Step 1 of 3 · Writing the scripts: qa-1 (1 of 2)"
    assert p.percent.text() == "25%" and p.progress.value() == 250
    assert p.detail.text() == " · ".join([
        DETAILS["llm"], "this step 1:40", "about 5 min left in this step"])  # fmt: skip
    # which writer: one hover away, not in the user's face
    assert p.detail.toolTip() == "Script writer: gemma4:26b, on this computer."


def test_run_panel_says_when_the_writer_is_in_the_cloud(qtbot, tmp_path):
    _state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.RUNNING, phase="llm", started=time.time() - 200,
         llm={"provider": "anthropic", "model": "claude-sonnet-5-5", "local": False})  # fmt: skip
    p = bar.panel
    assert p.detail.text().startswith("written in the cloud (anthropic) · ")  # it leaves the PC
    assert "claude-sonnet-5-5, in the cloud (anthropic)" in p.detail.toolTip()
    assert p.percent.text() == "" and p.progress.maximum() == 0  # no count: a busy bar


def test_run_panel_names_this_runs_voice_engine_until_the_voices_are_done(qtbot, tmp_path):
    _state, bar, show = _bar(qtbot, tmp_path)
    p = bar.panel
    show(run_id=1, state=RunState.RUNNING, phase="tts", started=time.time() - 200,
         llm={"provider": "ollama", "model": "gemma4:26b", "local": True})  # fmt: skip
    bar._event(RunEvent(1, "engine", {"name": "Qwen3-TTS"}))
    bar._event(RunEvent(2, "engine", {"name": "From another run"}))  # not this run's
    bar._event(RunEvent(0, "engine", {"name": "From the last run"}))  # (arrived late)
    bar._event(RunEvent(1, "phase", {"name": "tts"}))
    assert p.detail.toolTip() == "Voice engine: Qwen3-TTS, on this computer."
    assert "this step 0:00" in p.detail.text() and "gemma4" not in p.detail.toolTip()
    bar._event(RunEvent(1, "item", {"label": "qa-1", "index": 0, "total": 1}))
    assert "Qwen3-TTS" in p.detail.toolTip()  # still known
    show(run_id=1, state=RunState.RUNNING, phase="check", started=time.time() - 200)
    assert "Qwen3-TTS" not in p.detail.toolTip()  # the voices are done


def test_run_panel_guesses_the_time_left_only_once_it_can_tell(qtbot, tmp_path):
    _state, bar, _show = _bar(qtbot, tmp_path)
    bar._phase_started = {"tts": time.time() - 100}  # (the writing step never ran)
    assert bar._time_left("tts", 0.9) == "less than a minute left in this step"
    assert bar._time_left("tts", 0.5) == "about 2 min left in this step"
    assert bar._time_left("tts", 0.03) == ""  # too early to tell
    assert bar._time_left("tts", None) == "" and bar._time_left("llm", 0.5) == ""
    bar._phase_started["tts"] = time.time() - 10
    assert bar._time_left("tts", 0.5) == ""  # not enough time spent yet


def test_run_details_show_the_message_and_the_technical_details(qtbot, tmp_path):
    from PySide6.QtWidgets import QLabel

    from steno_dictation.gui.problems import ProblemDialog

    state, bar, show = _bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.FAILED, error="The writer stopped.",
         error_details="Traceback: boom", started=1.0, finished=2.0)  # fmt: skip
    bar.details_btn.click()
    (dlg,) = bar.findChildren(ProblemDialog)
    texts = [lab.text() for lab in dlg.findChildren(QLabel)]
    assert "The writer stopped." in texts and dlg.text.toPlainText() == "Traceback: boom"
    assert dlg.windowTitle() == "The run didn't finish"
    message = next(lab for lab in dlg.findChildren(QLabel) if lab.text() == "The writer stopped.")
    assert message.textInteractionFlags() & message.textInteractionFlags().TextSelectableByMouse
    assert dlg.text.isReadOnly()  # the details can be copied, not edited
    dlg.close()
    warned = ProblemDialog(None, "Finished", "", warnings=("No videos were made.",))
    (bullet,) = [lab for lab in warned.findChildren(QLabel) if lab.text().startswith("•")]
    assert bullet.textInteractionFlags() & bullet.textInteractionFlags().TextSelectableByMouse
    warned.deleteLater()


def test_run_bar_readings_leave_out_what_the_gpu_doesnt_report(qtbot, tmp_path):
    from steno_dictation.service.system import GpuSample, Sample

    state, bar, show = _bar(qtbot, tmp_path)
    full = GpuSample(0, 40.0, 3.5, 24.0, 65.0, 120.0)
    state.system.sampled.emit(Sample(0.0, 12.0, 8.0, 32.0, None, (full,)))
    assert bar.readings.text() == (
        "Processor 12%   Memory 8/32 GB   Graphics card 40%   its memory 3.5/24 GB   65 °C"
    )
    bare = GpuSample(0, None, None, None, None, None)
    state.system.sampled.emit(Sample(0.0, 12.0, 8.0, 32.0, None, (bare,)))
    assert bar.readings.text() == "Processor 12%   Memory 8/32 GB"
    state.system.sampled.emit(Sample(0.0, 12.0, 8.0, 32.0, None, ()))
    assert bar.readings.text() == "Processor 12%   Memory 8/32 GB"


# --- widgets -----------------------------------------------------------------------------------
def test_reveal_opens_the_nearest_folder_that_exists(monkeypatch, tmp_path):
    from steno_dictation.gui.widgets import reveal

    urls = _opened(monkeypatch)
    reveal(tmp_path / "jobs" / "fire" / "media")  # nothing saved there yet
    reveal(tmp_path)
    assert [Path(u.toLocalFile()) for u in urls] == [tmp_path, tmp_path]


def test_folder_link_fits_its_width_and_opens_the_folder(qtbot, monkeypatch, tmp_path):
    from steno_dictation.gui.widgets import FolderLink

    urls = _opened(monkeypatch)
    link = FolderLink("Saved in")
    qtbot.addWidget(link)
    folder = tmp_path / ("a-rather-long-job-folder-name-" * 3) / "media"
    link.resize(260, 30)
    link.set_path(folder)
    assert "(made by the first run)" in link.link.toolTip()
    assert "…" in link.link.text() and link.link.width() <= 260  # shortened in the middle
    link.link.click()
    assert [Path(u.toLocalFile()) for u in urls] == [tmp_path]  # its nearest existing parent

    folder.mkdir(parents=True)
    # 2026-11-02 fix: the line break showed as "<br><br>" (the whole tip was escaped)
    link.set_path(folder, "Video & MP3 go here.")
    assert "Video &amp; MP3 go here.<br><br>Open in File Explorer" in link.link.toolTip()
    assert "made by the first run" not in link.link.toolTip()
    link.show()
    link.resize(3000, 30)  # a resize fits the text again
    qtbot.waitUntil(lambda: link.link.text() == link.full)
    assert link.link.text() == link.full  # room for all of it
    fm = link.link.fontMetrics()
    assert link.link.width() < fm.horizontalAdvance(link.full) + 80


def test_a_card_gets_a_header_for_a_title_or_an_action(qtbot):
    from PySide6.QtWidgets import QLabel, QPushButton

    from steno_dictation.gui.widgets import Card

    action = QPushButton("Do it")
    card = Card(action=action)  # an action without a title still gets a header
    qtbot.addWidget(card)
    assert action.parent() is card and not hasattr(card, "subtitle")
    titled = Card("Title", "More words")
    qtbot.addWidget(titled)
    assert [lab.text() for lab in titled.findChildren(QLabel)] == ["Title", "More words"]
    assert titled.subtitle.text() == "More words"


def test_a_banner_hides_when_empty_and_opens_links_in_the_browser(qtbot):
    from steno_dictation.gui.widgets import Banner, button

    assert button("Go", "primary", "ph.play", "Starts the run.").toolTip() == "Starts the run."
    banner = Banner("See <a href='https://example.com'>the help</a>.", "warn")
    qtbot.addWidget(banner)
    assert banner.text.openExternalLinks()  # links open in the browser
    banner.set_text("")
    assert banner.isHidden()
    banner.set_text("Back")
    assert not banner.isHidden()


def test_an_expander_starts_closed_and_opens_on_a_click(qtbot):
    from PySide6.QtWidgets import QWidget

    from steno_dictation.gui.widgets import Expander

    content = QWidget()
    exp = Expander("More settings", content)
    qtbot.addWidget(exp)
    seen = []
    exp.toggled.connect(seen.append)
    assert content.isHidden()  # rarely needed settings start closed
    exp.head.click()
    assert not content.isHidden() and seen == [True]


def test_chips_wrap_onto_more_lines_when_narrow(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QWidget

    from steno_dictation.gui.widgets import FlowLayout

    host = QWidget()
    qtbot.addWidget(host)
    flow = FlowLayout(host, spacing=6)
    chips = []
    for _ in range(3):
        w = QWidget()
        w.setFixedSize(50, 20)
        flow.addWidget(w)
        chips.append(w)
    assert flow.count() == 3 and flow.itemAt(3) is None and flow.itemAt(-1) is None
    assert flow.takeAt(3) is None and flow.minimumSize().width() == 50
    assert flow.itemAt(1).widget() is chips[1] and flow.itemAt(5) is None and flow.takeAt(5) is None
    assert flow.hasHeightForWidth() and flow.heightForWidth(1000) == 20  # one line
    assert flow.heightForWidth(120) == 20 + 6 + 20  # two fit, the third wraps
    flow.setGeometry(QRect(0, 0, 120, 46))
    a, b, c = (w.geometry() for w in chips)
    assert (a.x(), a.y(), b.x(), b.y(), c.x(), c.y()) == (0, 0, 56, 0, 0, 26)
    assert flow.heightForWidth(40) == 20 * 3 + 6 * 2  # each on its own line, none lost
    assert flow.takeAt(0).widget() is chips[0] and flow.count() == 2
    assert flow.takeAt(1).widget() is chips[2] and flow.count() == 1


class _NoLookups:
    """``run_in_background`` stand-in: dictionary lookups wait until the test answers them."""

    def __init__(self, monkeypatch):
        import steno_dictation.gui.background as bg

        self.jobs = []
        monkeypatch.setattr(bg, "run_in_background", lambda fn, done: self.jobs.append(
            (fn, done)))  # fmt: skip


def _chip_input(qtbot, monkeypatch, tmp_path):
    from steno_dictation.gui.widgets import ChipInput
    from steno_dictation.vocab import check

    lookups = _NoLookups(monkeypatch)
    monkeypatch.setattr(check, "check_term", lambda t: check.TermCheck(t, forms=(t,)))
    state = _state(tmp_path)
    chips = ChipInput(state, ("include",), True, "Type a word", "test")
    qtbot.addWidget(chips)

    def add(term):
        chips.entry.setText(term)
        chips.entry.returnPressed.emit()

    return state, chips, lookups, add


def _shown_chips(chips):
    from PySide6.QtWidgets import QFrame

    return [c for c in chips.chips.findChildren(QFrame, "chip") if not c.isHidden()]


def test_chips_add_distinct_words_and_look_them_up_once(qtbot, monkeypatch, tmp_path):
    _state, chips, lookups, add = _chip_input(qtbot, monkeypatch, tmp_path)
    add("alpha")
    assert len(lookups.jobs) == 1
    add("beta")  # the first lookup is still running: no second one at the same time
    add("aardvark")
    assert chips.terms() == ["alpha", "beta", "aardvark"] and len(lookups.jobs) == 1
    fn, done = lookups.jobs.pop()
    assert list(fn()) == ["alpha"]
    done(fn(), None)  # then the words that waited, in one lookup
    fn, done = lookups.jobs.pop()
    assert list(fn()) == ["beta", "aardvark"]
    done(fn(), None)
    assert all(chips.results[t] is not None for t in chips.terms()) and not lookups.jobs
    add("gamma")
    fn, done = lookups.jobs.pop()
    assert list(fn()) == ["gamma"]  # only the word not looked up yet
    assert len(_shown_chips(chips)) == 4


def test_a_chips_count_and_x_change_only_their_own_word(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QLineEdit

    state, chips, _lookups, add = _chip_input(qtbot, monkeypatch, tmp_path)
    for term in ("alpha", "beta", "aardvark"):
        add(term)
    count = _shown_chips(chips)[1].findChild(QLineEdit)
    count.setText("4")
    count.editingFinished.emit()
    assert state.job["include"][1] == {"term": "beta", "min": 4}
    chips._remove(3)  # a stale chip's index (the list changed under it): ignored
    chips._remove(9)
    chips._set_min(3, 2)
    chips._set_min(9, 2)
    assert state.job["include"] == [{"term": "alpha", "min": 3}, {"term": "beta", "min": 4},
                                    {"term": "aardvark", "min": 3}]  # fmt: skip
    chips._remove(0)
    assert chips.terms() == ["beta", "aardvark"] and len(_shown_chips(chips)) == 2


def test_chip_hover_text_lists_the_forms_that_count(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFrame, QLineEdit

    from steno_dictation.gui.widgets import ChipInput
    from steno_dictation.vocab.check import TermCheck

    _NoLookups(monkeypatch)
    state = _state(tmp_path)
    state.set(("include",), [{"term": "testify", "min": 1}, {"term": "Smith", "min": 1},
                             {"term": "word", "min": 1}])  # fmt: skip
    state.set(("exclude",), [{"term": "blood"}])
    include = ChipInput(state, ("include",), True, "", "test")
    exclude = ChipInput(state, ("exclude",), False, "", "test")
    for w in (include, exclude):
        qtbot.addWidget(w)
    forms = tuple(f"form{i}" for i in range(16))
    include._checked({"testify": TermCheck("testify", forms=forms),
                      "Smith": TermCheck("Smith", name=True, forms=("Smith",)),
                      "word": TermCheck("word", forms=forms[:14])}, None)  # fmt: skip
    exclude._checked({"blood": TermCheck("blood", forms=("blood", "bloody"))}, None)

    def chips(w):
        return [c for c in w.chips.findChildren(QFrame, "chip") if not c.isHidden()]

    testify, smith, word = (c.toolTip() for c in chips(include))
    assert "Must appear, in any of these forms: form0" in testify
    assert "form13 and 2 more." in testify and "form14" not in testify
    assert "Treated as a name" in smith
    assert word.endswith("form13.</qt>") and "more" not in word  # exactly 14: all shown
    (blood,) = chips(exclude)
    assert "Must not appear, in any of these forms: blood, bloody." in blood.toolTip()
    assert blood.property("tone") == "danger" and chips(include)[0].property("tone") == ""
    assert blood.findChild(QLineEdit) is None  # no "at least N times" for a banned word
    assert chips(include)[0].findChild(QLineEdit).text() == "1"


def _record_list(qtbot, tmp_path, changes=None):
    from steno_dictation.gui.widgets import RecordList
    from steno_dictation.jobs import DraftSpec

    changes = [] if changes is None else changes
    state = _state(tmp_path)
    state.set(("drafts",), [{"name": "a", "minutes": 5.0}, {"name": "b"}, {"name": "c"}])
    rows = RecordList(state, DraftSpec, ("drafts",),
                      [("name", "Name", 0), ("minutes", "Minutes", 80), ("seed", "Seed", 0)],
                      lambda: {"name": "new"}, "test", advanced=("seed",),
                      on_change=lambda *a: changes.append(a))  # fmt: skip
    qtbot.addWidget(rows)
    return state, rows


def test_record_rows_duplicate_below_and_report_real_changes(qtbot, tmp_path):
    changes = []
    state, rows = _record_list(qtbot, tmp_path, changes)
    rows.duplicate(0)
    assert [r["name"] for r in state.job["drafts"]] == ["a", "a-copy", "b", "c"]
    rows._changed(0, "minutes", 5.0)  # the same value: nothing to rename
    rows._changed(0, "minutes", 10.0)
    assert changes == [(0, "minutes", 5.0, 10.0)] and state.job["drafts"][0]["minutes"] == 10.0
    rows._changed(4, "name", "x")  # a row that's gone (removed while its editor was open)
    rows._changed(9, "name", "x")
    assert len(state.job["drafts"]) == 4 and changes == [(0, "minutes", 5.0, 10.0)]


def test_record_rows_hide_expert_fields_and_lock_during_a_run(qtbot, tmp_path):
    _state, rows = _record_list(qtbot, tmp_path)
    seed = rows._rows[0]["seed"].widget
    assert seed.isHidden() and not rows._rows[0]["minutes"].widget.isHidden()  # More options off
    rows.set_advanced(True)
    assert not seed.isHidden()
    rows.set_editable(False)  # a run is going
    assert not rows.add_btn.isEnabled() and not any(b.isEnabled() for b in rows._buttons)
    assert not any(ed.widget.isEnabled() for row in rows._rows for ed in row.values())
    rows.set_editable(True)
    assert all(b.isEnabled() for b in rows._buttons) and seed.isEnabled()


# --- field editors -----------------------------------------------------------------------------
@dataclass
class _Settings:
    level: float = field(default=60.0, metadata={"help": "how loud", "lo": 50, "hi": 120})
    pace: float = field(default=6.0, metadata={"help": "how fast", "lo": 5, "hi": 10})
    voice: str | None = field(default=None, metadata={
        "help": "a voice", "choices": ("a", "b"), "editable_choices": True})  # fmt: skip


def _editor(qtbot, cls, name, **kw):
    from steno_dictation.gui.forms import FieldEditor

    ed = FieldEditor(cls, name, **kw)
    qtbot.addWidget(ed.widget)
    return ed


def test_number_editors_take_their_range_and_step_from_the_setting(qtbot):
    from PySide6.QtWidgets import QSpinBox

    from steno_dictation.jobs import DraftSpec, Variant

    def spin(cls, name, **kw):
        w = _editor(qtbot, cls, name, **kw).widget
        return w.minimum(), w.maximum(), w.singleStep()

    assert spin(DraftSpec, "wpm") == (60, 350, 5)
    assert spin(DraftSpec, "minutes") == (0.5, 60, 0.5)
    assert spin(Variant, "temperature") == (0.0, 2.0, pytest.approx(0.1))
    assert spin(_Settings, "level") == (50, 120, 0.5)
    assert spin(_Settings, "pace") == (5, 10, pytest.approx(0.1))
    speakers = _editor(qtbot, DraftSpec, "speakers")
    assert isinstance(speakers.widget, QSpinBox) and spin(DraftSpec, "speakers") == (2, 4, 1)
    speakers.set_value(3.0)
    assert speakers.value() == 3 and isinstance(speakers.value(), int)

    wpm = _editor(qtbot, DraftSpec, "wpm")
    wpm.set_value(None)  # not optional: the default shows
    assert wpm.value() == 225.0 and wpm.widget.text() == "225"
    # an optional number shows "default" one step below its minimum
    minutes = _editor(qtbot, Variant, "minutes")
    assert spin(Variant, "minutes") == (0.0, 60, 0.5)
    assert minutes.widget.specialValueText() == "default"
    minutes.set_value(10)
    assert minutes.value() == 10.0
    minutes.set_value(None)
    assert minutes.value() is None and minutes.widget.text() == "default"
    minutes.set_value("whole")  # not a number: back to the default
    assert minutes.value() is None
    noise = _editor(qtbot, Variant, "noise_dbfs", none_label="none")
    assert spin(Variant, "noise_dbfs") == (-80.5, -30, 0.5)
    assert noise.widget.specialValueText() == "none"


def test_a_number_list_editor_shows_and_reads_space_separated_numbers(qtbot):
    from steno_dictation.jobs import DraftSpec

    temps = _editor(qtbot, DraftSpec, "temperatures")
    assert temps.widget.placeholderText() == "auto"
    temps.set_value([0.7, 0.95])
    assert temps.widget.text() == "0.7 0.95" and temps.value() == [0.7, 0.95]
    temps.set_value(None)
    assert temps.widget.text() == "" and temps.value() is None
    temps.widget.setText("0.7, x")
    assert temps.value() == "0.7, x"  # left as typed: validation says what's wrong
    temps.set_value("0.7, x")  # (a job file with that in it shows it as it is)
    assert temps.widget.text() == "0.7, x"


def test_an_optional_whole_number_is_blank_for_the_default(qtbot):
    from PySide6.QtWidgets import QLineEdit

    from steno_dictation.jobs import DraftSpec

    seed = _editor(qtbot, DraftSpec, "seed")
    assert isinstance(seed.widget, QLineEdit) and seed.widget.placeholderText() == "default"
    seed.set_value(None)
    assert seed.widget.text() == "" and seed.value() is None
    seed.set_value(42)
    assert seed.widget.text() == "42" and seed.value() == 42
    seed.widget.setText("forty")
    assert seed.value() == "forty"  # left as typed: validation says what's wrong


def test_a_hand_edited_number_that_isnt_one_reads_as_the_default():
    from steno_dictation.gui.forms import number

    assert number("2.5", 1.0) == 2.5 and number(3, 0, int) == 3
    assert number(None, 1.0) == 1.0 and number("fast", 1.0) == 1.0
    assert number(True, 7) == 7  # YAML's yes/no is not a count


def test_text_editors_report_as_typed_or_when_done(qtbot):
    from PySide6.QtWidgets import QLineEdit, QPlainTextEdit

    from steno_dictation.jobs import DraftSpec, Job, Variant

    name = _editor(qtbot, Variant, "name")  # optional text: blank = the default
    assert isinstance(name.widget, QLineEdit) and name.widget.placeholderText() == "default"
    typed = []
    name.changed.connect(typed.append)
    qtbot.keyClicks(name.widget, "ab")
    assert typed == ["a", "ab"]  # reported as it's typed
    name.widget.setText("  ")
    assert name.value() is None
    set_name = _editor(qtbot, DraftSpec, "name", live=False)  # others depend on it
    assert set_name.widget.placeholderText() == ""
    later = []
    set_name.changed.connect(later.append)
    qtbot.keyClicks(set_name.widget, "qa")
    assert later == []
    set_name.widget.editingFinished.emit()
    assert later == ["qa"]
    set_name.widget.setText(" ")
    assert set_name.value() == ""

    idea = _editor(qtbot, Job, "idea", multiline=True)
    assert isinstance(idea.widget, QPlainTextEdit) and idea.widget.tabChangesFocus()
    assert isinstance(_editor(qtbot, Job, "name").widget, QLineEdit)  # one line by default


def test_choice_editors_offer_the_default_and_keep_unknown_values(qtbot):
    from PySide6.QtWidgets import QComboBox

    from steno_dictation.jobs import Variant

    method = _editor(qtbot, Variant, "method")
    assert isinstance(method.widget, QComboBox) and method.widget.itemText(0) == "(default)"
    method.set_value("actual")
    assert method.value() == "actual"
    picked = []
    method.changed.connect(picked.append)
    method.widget.setCurrentIndex(0)
    assert picked == [None] and method.value() is None
    method.set_value("from-a-newer-version")  # kept visible; validation flags it
    assert method.widget.currentText() == "from-a-newer-version"
    assert method.value() == "from-a-newer-version"

    voice = _editor(qtbot, _Settings, "voice")  # a list to pick from, or type your own
    voice.set_value(None)
    voice.widget.setEditText("my-voice")
    assert voice.value() == "my-voice"
    voice.widget.setEditText("")
    assert voice.value() is None


def test_hover_text_is_wrapped_rich_text():
    from steno_dictation.gui.forms import rich_tip

    assert rich_tip("") == ""
    assert rich_tip("<b>Already rich</b>") == "<b>Already rich</b>"
    assert rich_tip("words & <things>") == "<qt>Words &amp; &lt;things&gt;</qt>"


def test_field_form_labels_and_writes_each_field(qtbot, tmp_path):
    from PySide6.QtWidgets import QCheckBox, QLabel

    from steno_dictation.gui.forms import FieldForm
    from steno_dictation.jobs import Job

    state = _state(tmp_path)
    state.set(("mp3",), True)
    form = FieldForm(state, Job, (), ["seed", "keep_names", "mp3"],
                     labels={"seed": "Random seed"})  # fmt: skip
    qtbot.addWidget(form)
    assert [lab.text() for lab in form.findChildren(QLabel)] == ["Random seed"]
    boxes = {b.text(): b for b in form.findChildren(QCheckBox)}
    assert set(boxes) == {"Keep names", "Mp3"} and boxes["Mp3"].isChecked()
    boxes["Keep names"].setChecked(True)
    assert state.job["keep_names"] is True
    form.set_editable(False)
    assert not any(ed.widget.isEnabled() for ed in form.editors.values())


# --- pickers -----------------------------------------------------------------------------------
def _hardware(vram=24.0):
    from steno_dictation.service.system import GpuInfo, Hardware

    return Hardware("Windows", "cpu", 8, 16, 32, (GpuInfo(0, "Test GPU", vram, "1"),))


def _model(name, gb):
    from steno_dictation.llm.ollama import OllamaModel

    return OllamaModel(name, int(gb * 1e9), "x", "Q4", "gemma4")


def _writer(qtbot, tmp_path, **status):
    from steno_dictation.gui.pickers import WriterPicker

    state = _state(tmp_path)
    picker = WriterPicker(state)
    for w in (picker.combo, picker.note, picker.vram):
        qtbot.addWidget(w)
    state.system.hw = status.pop("hw", _hardware())
    state.system.keys = status.pop("keys", {})
    state.system.updated.emit()  # the hardware is known before Ollama is
    assert picker.combo.count() == 0
    state.system.ollama = OllamaStatus(status.pop("running", True), "h", **status)
    state.system.updated.emit()
    return state, picker


def _pick(picker, text):
    combo = picker.combo
    combo.setCurrentIndex(next(i for i in range(combo.count()) if text in combo.itemText(i)))


def test_writer_picker_automatic_and_a_model_both_write_the_job(qtbot, tmp_path):
    from steno_dictation.gui.pickers import AUTO

    state, picker = _writer(qtbot, tmp_path, models=(_model("gemma4:26b", 18),))
    combo = picker.combo
    assert combo.itemData(0) == AUTO and combo.currentIndex() == 0
    assert "Recommended here: gemma4:26b." in combo.toolTip() and picker.note.isHidden()
    n = combo.count()
    state.set(("llm",), {"provider": "ollama", "think": True})
    _pick(picker, "gemma4:26b (")
    assert combo.count() == n  # a listed model: no "from the job file" entry
    openai = next(i for i in range(n) if "ChatGPT" in combo.itemText(i))
    assert not combo.model().item(openai).isEnabled()  # no key: greyed out
    assert state.job["llm"] == {"provider": "ollama", "think": True, "model": "gemma4:26b"}
    assert "18.0 GB, fits your graphics card" in combo.toolTip() and picker.note.isHidden()
    combo.setCurrentIndex(0)  # back to Automatic: the model goes, other settings stay
    assert state.job["llm"] == {"provider": "ollama", "think": True}


def test_writer_picker_keeps_a_model_from_the_job_file_and_says_it_isnt_here(qtbot, tmp_path):
    state, picker = _writer(qtbot, tmp_path, models=(_model("gemma4:26b", 18),))
    state.set(("llm",), {"provider": "ollama", "model": "mystery:7b"}, "undo")
    assert picker.combo.currentText() == "mystery:7b (ollama, from the job file)"
    assert picker.note.text() == "⚠ This writer isn't set up on this computer. Pick another."
    assert not picker.note.isHidden()


CLOUD_WRITERS = [("anthropic", "Claude"), ("openai", "gpt")]


@pytest.mark.parametrize("provider, shown", CLOUD_WRITERS)
def test_a_cloud_writer_needs_no_ollama(qtbot, tmp_path, provider, shown):
    state, picker = _writer(qtbot, tmp_path, running=False, keys={provider: True})
    assert picker.note.text().startswith("⚠ Ollama isn't running.") and not picker.note.isHidden()
    _pick(picker, shown)
    assert state.job["llm"]["provider"] == provider and picker.note.isHidden()


@pytest.mark.parametrize("provider", [p for p, _ in CLOUD_WRITERS])
def test_automatic_names_no_ollama_model_when_a_cloud_writer_is_recommended(qtbot, tmp_path,
                                                                           provider):  # fmt: skip
    """Nothing local fits this card, so the cloud writer is the one recommended."""
    _state, picker = _writer(qtbot, tmp_path, hw=_hardware(8.0), keys={provider: True},
                             models=(_model("gemma4:26b", 18),))  # fmt: skip
    _pick(picker, "Automatic")
    assert "Uses the best writer" in picker.combo.toolTip()
    assert "Recommended here" not in picker.combo.toolTip()


def test_writer_picker_warns_when_other_programs_fill_the_graphics_memory(qtbot, tmp_path):
    from steno_dictation.service.system import GpuSample, Sample

    models = (_model("gemma4:1b", 1), _model("gemma4:e2b", 7.2), _model("gemma4:26b", 18))
    state, picker = _writer(qtbot, tmp_path, models=models)

    def sample(used):
        state.system.sample = Sample(0, 1, 1, 32, None, (GpuSample(0, 1, used, 24.0, 50, 1),))
        picker.show()

    sample(10.0)  # 14 GB free, Automatic (gemma4:26b) needs 18
    assert not picker.vram.isHidden()
    assert "using 10.0 GB" in picker.vram.text.text() and "gemma4:26b (18 GB)" in (
        picker.vram.text.text())  # fmt: skip
    sample(2.0)
    assert picker.vram.isHidden()
    sample(None)  # not reported
    assert picker.vram.isHidden()
    sample(10.0)
    _pick(picker, "gemma4:e2b")  # small enough
    assert picker.vram.isHidden()
    _pick(picker, "gemma4:26b (")
    assert not picker.vram.isHidden()
    state.system.keys = {"anthropic": True}
    state.system.updated.emit()
    _pick(picker, "Claude")  # cloud: no graphics memory here
    assert picker.vram.isHidden()


def _voice_picker(qtbot, tmp_path, monkeypatch, hw=True):
    import steno_dictation.service.recommend as rec
    from steno_dictation.gui.pickers import VoicePicker

    monkeypatch.setattr(rec, "engine_installed", lambda spec: spec.id != "kokoro")
    state = _state(tmp_path)
    picker = VoicePicker(state)
    for w in (picker.combo, picker.note):
        qtbot.addWidget(w)
    if hw:
        state.system.hw = _hardware()
        state.system.updated.emit()
    return state, picker


def test_voice_picker_waits_for_the_computer_check_and_shows_its_error(qtbot, tmp_path,
                                                                       monkeypatch):  # fmt: skip
    state, picker = _voice_picker(qtbot, tmp_path, monkeypatch, hw=False)
    assert picker.note.text() == "Checking this computer…" and picker.combo.count() == 0
    state.system.error = "The graphics card and Ollama couldn't be checked."
    state.system.updated.emit()
    assert picker.note.text() == "The graphics card and Ollama couldn't be checked."
    assert picker.combo.count() == 0


def test_voice_picker_stars_the_recommended_engine_and_greys_out_missing_ones(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.gui.pickers import STAR

    _state, picker = _voice_picker(qtbot, tmp_path, monkeypatch)
    combo = picker.combo
    assert combo.itemText(0) == STAR + "Qwen3-TTS" and combo.currentData() == "qwen3tts"
    assert "Recommended for your Test GPU" in picker.note.text()
    kokoro = combo.findData("kokoro")
    assert not combo.model().item(kokoro).isEnabled()  # not installed


def test_voice_picker_follows_the_job_and_turns_off_personal_engines_for_commercial_use(
    qtbot, tmp_path, monkeypatch
):
    state, picker = _voice_picker(qtbot, tmp_path, monkeypatch)
    combo = picker.combo
    state.set(("engine",), "omnivoice", "undo")  # changed elsewhere: the picker follows
    assert combo.currentData() == "omnivoice"
    combo.setCurrentIndex(0)  # the top row is a choice like any other
    assert state.get("engine") == combo.itemData(0)
    state.set(("engine",), "omnivoice", "undo")
    assert not picker.note.text().endswith("Turned off for commercial use.")
    state.settings["commercial"] = True
    state.settings_changed.emit()
    assert not combo.model().item(combo.findData("omnivoice")).isEnabled()
    assert picker.note.text().endswith("Turned off for commercial use.")


def test_voice_picker_names_an_engine_from_a_job_file_that_isnt_here(qtbot, tmp_path,
                                                                     monkeypatch):  # fmt: skip
    state, picker = _voice_picker(qtbot, tmp_path, monkeypatch)
    combo = picker.combo
    state.set(("engine",), "vibevoice")  # from a job file: not an engine here
    assert picker.note.text() == "The voice engine “vibevoice” isn't available on this computer."
    combo.setCurrentIndex(combo.findData("chatterbox"))
    assert state.job["engine"] == "chatterbox"


def test_writer_instructions_per_kind_customize_and_restore(qtbot, tmp_path):
    from steno_dictation.generate.prompts import CATEGORY_BRIEF
    from steno_dictation.gui.pickers import WriterInstructions

    state = _state(tmp_path)
    w = WriterInstructions(state)
    qtbot.addWidget(w)
    for key in ("jury_charge", "literary", "qa", "literary"):
        w.kind.setCurrentIndex(w.kind.findData(key))
        assert w.brief.toPlainText() == CATEGORY_BRIEF[key]
    w.brief.setPlainText("zany, dreamlike prose.")
    w.kind.setCurrentIndex(w.kind.findData("qa"))
    w.brief.setPlainText(CATEGORY_BRIEF["qa"])  # the default again: nothing custom saved
    assert state.job["briefs"] == {"literary": "zany, dreamlike prose."}
    w.brief.setPlainText("A tense cross-examination.")
    assert state.job["briefs"]["qa"] == "A tense cross-examination."
    w.restore.click()  # only this kind goes back to the default
    assert state.job["briefs"] == {"literary": "zany, dreamlike prose."}
    assert w.brief.toPlainText() == CATEGORY_BRIEF["qa"] and w.brief_state.text() == "Default"
    state.set(
        ("briefs",),
        {"qa": "Changed elsewhere (Undo).", "literary": "zany, dreamlike prose."},
        "undo",
    )
    assert w.brief.toPlainText() == "Changed elsewhere (Undo)." and w.restore.isEnabled()
    w.restore.click()
    assert state.job["briefs"] == {"literary": "zany, dreamlike prose."}


def test_the_prompt_preview_has_the_sets_length_the_notes_and_the_custom_brief(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QDialog, QPlainTextEdit

    from steno_dictation.gui.pickers import WriterInstructions

    state = _state(tmp_path)
    w = WriterInstructions(state)
    qtbot.addWidget(w)
    state.set(("briefs",), {"literary": "zany, dreamlike prose."}, "undo")
    state.set(("drafts",), [
        {"name": "j", "category": "jury_charge", "minutes": 1, "wpm": 110},
        {"name": "q", "category": "qa", "minutes": 5, "wpm": 225},
        {"name": "l", "category": "literary", "minutes": 2, "wpm": 110}])  # fmt: skip
    state.set(("guidance",), "Keep it calm.")
    shown = []
    monkeypatch.setattr(QDialog, "exec", lambda self: shown.append(self.findChild(QPlainTextEdit)))
    w.kind.setCurrentIndex(w.kind.findData("literary"))
    w.preview_prompt()
    text = shown[0].toPlainText()
    assert "200 words" in text  # the literary set's length: 2 min at 110 WPM, NCRA words
    assert "Keep it calm." in text and "zany, dreamlike prose." in text
    assert shown[0].isReadOnly()


# --- theme -------------------------------------------------------------------------------------
def test_the_system_theme_follows_windows_and_the_others_dont(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from steno_dictation.gui.theme import DARK, LIGHT, THEME

    scheme = [Qt.ColorScheme.Dark]
    hints = types.SimpleNamespace(colorScheme=lambda: scheme[0])
    monkeypatch.setattr(QApplication, "styleHints", staticmethod(lambda: hints))
    try:
        THEME.mode = "system"
        assert THEME.resolve() is DARK
        scheme[0] = Qt.ColorScheme.Light
        assert THEME.resolve() is LIGHT
        THEME.mode = "dark"
        assert THEME.resolve() is DARK
        scheme[0] = Qt.ColorScheme.Dark
        THEME.mode = "light"
        assert THEME.resolve() is LIGHT
    finally:
        THEME.apply("light")


def test_a_theme_change_redraws_live_icons_and_drops_deleted_ones(qtbot):
    import shiboken6
    from PySide6.QtWidgets import QToolButton

    from steno_dictation.gui.theme import THEME

    try:
        THEME.apply("light")
        gone = QToolButton()  # dropped by Python: its entry is skipped
        THEME.bind_icon(gone, "ph.x")
        del gone
        deleted = QToolButton()  # deleted on the C++ side only
        THEME.bind_icon(deleted, "ph.x")
        shiboken6.delete(deleted)
        live = QToolButton()
        qtbot.addWidget(live)
        THEME.bind_icon(live, "ph.x")
        rows = [QToolButton() for _ in range(410)]  # rows rebuilt many times
        for b in rows:
            THEME.bind_icon(b, "ph.x")  # past 400 entries the dead ones are dropped
        before = live.icon().pixmap(16, 16).toImage()
        THEME.apply("dark")
        assert live.icon().pixmap(16, 16).toImage() != before  # redrawn in the dark colors
        kept = [ref() for ref, *_ in THEME._icons]
        assert any(w is live for w in kept) and not any(w is deleted for w in kept)
        assert all(w is not None for w in kept)
    finally:
        THEME.apply("light")


def test_qss_images_are_made_once_in_the_cache(monkeypatch, tmp_path):
    import steno_dictation._paths as paths
    from steno_dictation.gui.theme import asset

    monkeypatch.setattr(paths, "CACHE_DIR", tmp_path)
    p = Path(asset("check", "#AA00ff"))
    assert p == tmp_path / "gui" / "assets" / "check-aa00ff.svg"
    assert "stroke='#AA00ff'" in p.read_text(encoding="utf-8")
    p.write_text("<svg/>", encoding="utf-8")
    asset("check", "#AA00ff")
    assert p.read_text(encoding="utf-8") == "<svg/>"  # kept, not rewritten


# --- main window: files, runs, settings --------------------------------------------------------
def test_new_job_answered_no_or_discard_keeps_or_drops_the_edits(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    sb = QMessageBox.StandardButton
    win = make_window(qtbot, tmp_path)
    win.state.set(("name",), "fire-drill")
    win.state._set_dirty(False)
    texts = []
    monkeypatch.setattr(QMessageBox, "question", lambda p, title, text, *a: texts.append(text)
                        or sb.No)  # fmt: skip
    win.new_job()
    assert win.state.get("idea") == "a warehouse fire"  # answered No: the job stays
    assert "“fire-drill” made" in texts[0]

    d = _draft(win)
    viewer = win.pages["review"].viewer
    viewer.set_path(d / "script.txt")
    viewer.text.setPlainText("Q. Edited?\nA. Yes.\n")
    win.state.set(("idea",), "unsaved idea")
    _answer_questions(monkeypatch, sb.Discard)
    win.new_job()
    assert (d / "script.txt").read_text(encoding="utf-8") == "Q. Hello?\nA. Hi.\n"
    assert not (d.parent.parent / "job.yaml").exists()  # nothing saved
    assert win.state.get("idea") != "unsaved idea" and not viewer.modified


def test_rename_starts_from_the_current_name(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    win = make_window(qtbot, tmp_path)
    win.state.set(("name",), "alpha-job")
    offered = []
    names = ["zulu job", " ### "]  # one sorting after the old name, then nothing usable

    def answer(dlg):
        offered.append(dlg.textValue())
        dlg.setTextValue(names.pop(0))
        return 1

    monkeypatch.setattr(QInputDialog, "exec", answer)
    win.rename_job()
    assert offered == ["alpha-job"] and win.state.get("name") == "zulu-job"
    win.rename_job()
    assert win.state.get("name") == "zulu-job"  # nothing left of " ### ": kept


def test_starting_asks_only_what_it_must_and_passes_the_choices(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import steno_dictation.service.preflight as pf

    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(win.state, "start_run", lambda *a: started.append(a) or 1)
    asked = _answer_questions(monkeypatch)
    assert win.start_run(scripts_only=True)
    assert asked == [] and started == [(True, False, False)]
    assert win.start_run(scripts_only=False, regenerate=True)  # answered Yes
    assert asked == ["Rewrite scripts?"] and started[-1] == (False, True, False)
    monkeypatch.setattr(pf, "check", lambda *a, **k: pf.Preflight(warnings=["No GPU."]))
    assert win.start_run(scripts_only=True)  # the warning answered Yes: it starts
    assert asked[-1] == "Before you start" and len(started) == 3

    d = _draft(win)
    viewer = win.pages["review"].viewer
    viewer.set_path(d / "script.txt")
    viewer.text.setPlainText("Q. Changed?\nA. Yes.\n")
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.Cancel)
    assert not win.start_run(scripts_only=True)  # unsaved script edits: asked, cancelled
    assert asked == ["Unsaved script edits"] and len(started) == 3


def test_open_starts_in_the_jobs_folder_and_keeps_the_file(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    win = make_window(qtbot, tmp_path)
    win.state._set_dirty(False)
    job = _job_file(win, tmp_path / "fire.yaml", "fire-job")
    starts = []
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda parent, title, start, *a: starts.append(start) or (str(job), ""),
    )
    jobs = win.state.output_dir().parent
    win.open_job()
    assert starts == [str(jobs)]  # no job file yet: the jobs folder
    assert win.state.path == job and win.state.get("name") == "fire-job"
    win.open_job()
    assert starts[1] == str(job.parent)  # next to the open job


def test_update_check_opens_the_page_only_when_asked(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    urls = _opened(monkeypatch)
    info = []
    monkeypatch.setattr(QMessageBox, "information", lambda p, title, text: info.append(text))
    newer = types.SimpleNamespace(newer=True, latest="2.0", current="1.0",
                                  url="https://example.com/download")  # fmt: skip
    _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    win._updates_checked(newer, None)
    assert urls == []
    _answer_questions(monkeypatch, QMessageBox.StandardButton.Yes)
    win._updates_checked(newer, None)
    assert [u.toString() for u in urls] == ["https://example.com/download"]
    win._updates_checked(types.SimpleNamespace(newer=False, current="2.0"), None)
    win._updates_checked(None, OSError("offline"))
    assert "newest version (2.0)" in info[0] and "Couldn't reach GitHub" in info[1]


def test_windows_theme_change_only_matters_in_system_mode(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.theme import THEME

    win = make_window(qtbot, tmp_path)
    applied = []
    with monkeypatch.context() as m:  # (undo() would also drop the dialog answers)
        m.setattr(THEME, "apply", lambda mode=None: applied.append(mode))
        for mode in ("light", "dark"):
            THEME.mode = mode
            win._system_theme_changed()
        assert applied == []
        THEME.mode = "system"
        win._system_theme_changed()
        assert applied == [None]
    THEME.apply("light")


def test_layout_and_page_settings_come_back_next_time(qtbot, tmp_path):
    from steno_dictation.gui.app import LAYOUT_VERSION, MainWindow, load_settings
    from steno_dictation.gui.pages.help import TOPICS
    from steno_dictation.gui.state import AppState

    win = make_window(qtbot, tmp_path)
    win.pages["audio"].more.setChecked(True)  # More options on Recordings, left open
    win.navigate("help")
    win.pages["help"].show_topic("ollama")
    win.save_layout()
    again = MainWindow(AppState(fake_service("done", tmp_path)))  # restores by default
    qtbot.addWidget(again)
    help_page = again.pages["help"]
    assert again.current_page is help_page
    assert again.pages["audio"].more.isChecked() and not again.pages["scripts"].more.isChecked()
    assert help_page.topics.currentRow() == [t[0] for t in TOPICS].index("ollama")

    s = load_settings()
    s.remove("layout/geometry")
    s.remove("layout/state")
    s.setValue("layout/page", "audio")
    s.sync()
    again.restore_layout()  # no window geometry saved: the rest still comes back
    assert again.current_page is again.pages["audio"]
    s.setValue("layout/version", LAYOUT_VERSION + 1)  # from a newer version: not used
    s.setValue("layout/page", "grade")
    s.sync()
    again.restore_layout()
    assert again.current_page is again.pages["audio"]


def test_a_failure_in_background_work_reaches_the_log(qtbot, caplog):
    """Update checks and hardware probes fail quietly on screen: the log is the only record."""
    from steno_dictation.gui.background import run_in_background

    got = []

    def check_for_updates():
        raise OSError("no route to host")

    run_in_background(check_for_updates, lambda result, error: got.append(error))
    qtbot.waitUntil(lambda: bool(got), timeout=5000)
    assert isinstance(got[0], OSError)
    assert "check_for_updates failed: OSError: no route to host" in caplog.text


def _checks(monkeypatch, *outcomes) -> list:
    """GitHub's answers to the update checks, in turn; returns the checks made."""
    import steno_dictation.gui.background as background

    queue, made = list(outcomes), []

    def run(fn, done):
        made.append(fn)
        done(*queue.pop(0))

    monkeypatch.setattr(background, "run_in_background", run)
    return made


def test_a_new_version_shows_in_the_menu_bar_until_it_is_installed(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import updates

    monkeypatch.setattr(updates, "current_version", lambda: "1.0.0")
    win = make_window(qtbot, tmp_path)
    assert win.update_btn.isHidden()
    page = "https://example.com/dl"
    made = _checks(monkeypatch, (updates.Update("1.0.0", "v1.1.0", page), None))
    win.auto_check_updates()
    win.auto_check_updates()  # an hour later: not due
    assert made == [updates.check]
    assert not win.update_btn.isHidden()
    assert win.update_btn.text() == "Update available: 1.1.0"
    urls = _opened(monkeypatch)
    win.update_btn.click()  # (the question is answered Yes)
    assert [u.toString() for u in urls] == [page]

    win.save_layout()  # the next start shows it without asking GitHub
    again = make_window(qtbot, tmp_path, restore=True)
    assert not again.update_btn.isHidden()
    monkeypatch.setattr(updates, "current_version", lambda: "1.1.0")
    updated = make_window(qtbot, tmp_path, restore=True)
    assert updated.update_btn.isHidden()


def test_a_failed_automatic_check_is_silent_and_tried_again(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation.service import updates

    win = make_window(qtbot, tmp_path)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: pytest.fail("a dialog opened"))
    made = _checks(monkeypatch, (None, OSError("offline")), (updates.Update("1", "1", ""), None))
    for _ in range(3):
        win.auto_check_updates()
    assert len(made) == 2 and win.update_btn.isHidden()


def test_settings_turn_the_automatic_check_and_its_notice_off(qtbot, tmp_path, monkeypatch):
    from steno_dictation.service import updates

    monkeypatch.setattr(updates, "current_version", lambda: "1.0.0")
    win = make_window(qtbot, tmp_path)
    win._remember_update(updates.Update("1.0.0", "1.1.0", "https://example.com/dl"))
    assert not win.update_btn.isHidden()
    box = win.pages["settings"].check_updates
    assert box.isChecked()
    box.click()
    assert win.update_btn.isHidden()
    win.state.settings["updates_checked"] = None  # due
    made = _checks(monkeypatch)
    win.auto_check_updates()
    assert made == []
    box.click()
    assert not win.update_btn.isHidden()


def test_the_window_checks_by_itself_soon_after_it_starts(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.app as app_mod
    from steno_dictation.service import updates

    monkeypatch.setattr(app_mod, "UPDATE_CHECK_DELAY_MS", 0)
    monkeypatch.setattr(updates, "current_version", lambda: "1.0.0")
    monkeypatch.setattr(updates, "check", lambda: updates.Update("1.0.0", "1.1.0", "https://x.y"))
    win = make_window(qtbot, tmp_path, restore=True)
    qtbot.waitUntil(lambda: not win.update_btn.isHidden())


def test_leaving_an_untouched_field_with_its_default_is_no_edit(qtbot, tmp_path):
    """A job without a seed shows 0; clicking in and out of the box wrote that 0 as an edit."""
    from steno_dictation.gui.forms import FieldForm
    from steno_dictation.jobs import Job

    state = _state(tmp_path)
    form = FieldForm(state, Job, (), ["seed"])
    qtbot.addWidget(form)
    box = form.editors["seed"].widget
    box.editingFinished.emit()
    assert "seed" not in state.job and not state.dirty
    box.setText("7")
    box.editingFinished.emit()
    box.setText("0")  # back to the default, on purpose
    box.editingFinished.emit()
    assert state.job["seed"] == 0 and state.dirty
