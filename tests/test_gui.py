import json
import os
import re
import sys
import time
import types
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_helpers import (  # noqa: E402, F401 (isolated: the autouse fixture)
    _answer_questions,
    _draft,
    _fake_recording,
    _job_file,
    _opened_urls,
    _problem_titles,
    _saved_attempts,
    _setup_page,
    fake_service,
    isolated,
    make_window,
)
from steno_dictation.layout import Take  # noqa: E402
from steno_dictation.service import RunState  # noqa: E402
from steno_dictation.service.recommend import OllamaStatus  # noqa: E402


def test_window_has_every_page_in_the_sidebar(qtbot, tmp_path):
    from steno_dictation.gui.pages import PAGES

    win = make_window(qtbot, tmp_path)
    assert set(win.pages) == set(PAGES) == set(win.nav)
    steps = [p.page_id for p in sorted(PAGES.values(), key=lambda c: c.order) if p.step]
    assert steps == [
        "idea",
        "scripts",
        "review",
        "audio",
        "make",
        "results",
        "grade",
        "progress",
    ]  # 2026-11-01
    assert [p.page_id for p in sorted(PAGES.values(), key=lambda c: c.order)
            if p.where() == "top"] == ["setup", "quick", "runpod"]  # fmt: skip


def test_navigating_checks_the_sidebar_button_and_the_tips_follow(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    topic_tips = win.tips.view.toPlainText()
    win.navigate("audio")
    assert win.current_page is win.pages["audio"] and win.nav["audio"].isChecked()
    assert not win.nav["idea"].isChecked()
    tips = win.tips.view.toPlainText()
    assert "recording" in tips.lower() and tips != topic_tips  # tips follow the page
    win.state.navigate.emit("results")
    assert win.current_page is win.pages["results"]
    win.navigate("no-such-page")  # (a page saved by another version, say): stays put
    assert win.current_page is win.pages["results"]


STEP_TITLES = {  # 2026-12-16: each step says what you do there
    "idea": "Pick a topic",
    "scripts": "Write script",
    "review": "Review script",
    "audio": "Pick voices & speed",
    "make": "Generate audio/video",
    "results": "Play recordings",
    "grade": "Grade transcript",
    "progress": "Track progress",
}


def test_step_titles_say_what_you_do(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    assert {pid: p.title for pid, p in win.pages.items() if p.step} == STEP_TITLES
    assert win.nav["audio"].text() == "  4  Pick voices && speed"  # & shown, not a mnemonic
    view = next(a.menu() for a in win.menuBar().actions() if a.menu().title() == "&View")
    assert "Pick voices && speed" in [a.text() for a in view.actions()]


def test_step_titles_fit_the_sidebar_in_bold(qtbot, tmp_path):
    """Offscreen Qt has no real fonts: measured with Windows' Segoe UI, bold (the selected
    step)."""
    from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics

    win = make_window(qtbot, tmp_path)
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if not (fonts / "seguisb.ttf").exists():
        pytest.skip("Segoe UI not installed")
    for name in ("segoeui.ttf", "seguisb.ttf"):
        QFontDatabase.addApplicationFont(str(fonts / name))
    font = QFont("Segoe UI")
    font.setPointSizeF(10.5)  # theme.py: QPushButton#nav
    font.setWeight(QFont.Weight.DemiBold)
    bold = QFontMetrics(font)
    sidebar = win.nav["make"].parentWidget()
    m = sidebar.layout().contentsMargins()
    room = sidebar.width() - m.left() - m.right()
    for pid, b in win.nav.items():
        b.ensurePolished()
        text = b.text().replace("&&", "&")
        chrome = b.sizeHint().width() - b.fontMetrics().horizontalAdvance(text)  # icon, padding
        assert bold.horizontalAdvance(text) + chrome <= room, pid


def test_a_run_that_would_fail_doesnt_start_and_says_whats_missing(qtbot, tmp_path, monkeypatch):
    """2026-11-01: checks before a run (Ollama, engines, disk, downloads) say what's missing
    first."""
    from PySide6.QtWidgets import QLabel

    import steno_dictation.service.preflight as pf
    from steno_dictation.gui.problems import ProblemDialog

    win = make_window(qtbot, tmp_path)
    monkeypatch.setattr(pf, "check", lambda *a, **k: pf.Preflight(
        problems=["Ollama, the program that writes the scripts, isn't running."]))  # fmt: skip
    assert not win.start_run(scripts_only=True)
    (dlg,) = [d for d in win.findChildren(ProblemDialog) if d.isVisible()]
    assert dlg.windowTitle() == "Not ready to start yet"
    assert "Ollama, the program that writes the scripts, isn't running." in [
        lb.text() for lb in dlg.findChildren(QLabel)]  # fmt: skip
    assert win.state.run.state is RunState.IDLE
    dlg.close()


def test_a_preflight_warning_asks_and_no_keeps_the_run_from_starting(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import steno_dictation.service.preflight as pf

    win = make_window(qtbot, tmp_path)
    asked = []
    monkeypatch.setattr(pf, "check", lambda *a, **k: pf.Preflight(warnings=["No graphics card."]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or
                        QMessageBox.StandardButton.No)  # fmt: skip
    assert not win.start_run(scripts_only=True) and "No graphics card." in asked[0]
    assert win.state.run.state is RunState.IDLE


def test_run_locks_editing_and_only_stop_works(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path, mode="hang")
    setup, scripts = win.pages["idea"], win.pages["scripts"]
    try:
        assert win.start_run(scripts_only=True)
        qtbot.waitUntil(lambda: win.state.locked, timeout=5000)
        assert not setup.idea.widget.isEnabled() and not setup.include.entry.isEnabled()
        assert not scripts.sets.add_btn.isEnabled() and not scripts.write_btn.isEnabled()
        assert not win.act_open.isEnabled() and not win.act_new.isEnabled()
        qtbot.waitUntil(win.runbar.stop_btn.isEnabled, timeout=5000)
        assert win.runbar.stop_btn.isVisibleTo(win)
        assert not win.start_run(scripts_only=False)  # nothing else can start
        before = win.state.job_yaml()
        win.state.set(("idea",), "changed during the run")  # ignored while locked
        assert win.state.job_yaml() == before
        win.runbar.stop_btn.click()
        qtbot.waitUntil(lambda: not win.state.locked, timeout=20000)
        assert win.state.run.state is RunState.STOPPED  # by the Stop button
    finally:
        win.state.service.shutdown(20)
    assert setup.idea.widget.isEnabled() and scripts.sets.add_btn.isEnabled()
    assert not win.runbar.stop_btn.isVisibleTo(win)


def test_close_during_a_run_stops_it(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path, mode="hang")
    win.state._set_dirty(False)
    try:
        win.state.start_run(scripts_only=True)
        qtbot.waitUntil(lambda: win.state.run.state is RunState.RUNNING, timeout=5000)
        asked = []
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[1]) or
                            QMessageBox.StandardButton.Yes)  # fmt: skip
        win.close()
        assert asked == ["A job is running"]
        assert win.state.run.state is RunState.STOPPED  # closing stopped it
    finally:
        win.state.service.shutdown(20)


def test_setup_edits_reach_the_job_and_validation(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    idea = win.pages["idea"].idea.widget
    idea.setPlainText("")
    assert win.state.job["idea"] == ""
    qtbot.waitUntil(lambda: "Pick a topic" in win.state.error, timeout=2000)
    assert not win.pages["scripts"].write_btn.isEnabled()
    idea.setPlainText("a lighthouse")
    qtbot.waitUntil(lambda: win.state.error == "", timeout=2000)
    assert win.isWindowModified()


def test_keyword_chips(qtbot, tmp_path):
    chips = make_window(qtbot, tmp_path).pages["idea"].include
    chips.entry.setText("blood spatter")
    chips.entry.returnPressed.emit()
    chips.entry.setText("Blood Spatter")  # duplicates are ignored
    chips.entry.returnPressed.emit()
    assert chips.state.job["include"] == [{"term": "blood spatter", "min": 3}]
    chips._set_min(0, 5)
    assert chips.state.job["include"][0]["min"] == 5
    chips._remove(0)
    assert chips.state.job["include"] == []


def test_record_rows_add_duplicate_and_remove(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    sets = win.pages["scripts"].sets
    n = len(win.state.job["drafts"])
    sets.add()
    assert len(win.state.job["drafts"]) == n + 1
    sets.duplicate(0)
    first = win.state.job["drafts"][0]["name"]
    assert win.state.job["drafts"][1]["name"] == f"{first}-copy"  # "-2" is its second script
    assert win.state.job["drafts"][0]["count"] > 1 and win.state.validate() == ""
    sets.duplicate(1)  # a copy of the copy: the next free number
    assert [d["name"] for d in win.state.job["drafts"][:3]] == [
        first, f"{first}-copy", f"{first}-copy2"]  # fmt: skip
    sets.remove(1)
    sets.remove(1)
    assert len(win.state.job["drafts"]) == n + 1


def test_record_rows_hide_the_fields_that_dont_apply_to_them(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    takes = win.pages["audio"].takes
    row = takes._rows[0]  # the default take renders a draft set: type/voices don't apply
    assert row["category"].widget.isHidden() and not row["wpm"].widget.isHidden()
    takes._changed(0, "draft", None)  # now it writes its own script: they do
    assert not row["category"].widget.isHidden()


def _probed_window(qtbot, tmp_path, monkeypatch):
    """A window whose computer check found a 24 GB card, no Ollama, a Claude key, and only
    the Qwen3-TTS voices installed (not whichever engines this computer has)."""
    from steno_dictation.service import installer
    from steno_dictation.service.system import GpuInfo, Hardware

    monkeypatch.setattr(installer, "engine_ready", lambda engine: engine == "qwen3tts")
    win = make_window(qtbot, tmp_path)
    sysinfo = win.state.system
    qtbot.waitUntil(lambda: not sysinfo.busy, timeout=20000)  # the startup probe, not over ours
    sysinfo.hw = Hardware("Windows", "cpu", 8, 16, 32, (GpuInfo(0, "Test GPU", 24.0, "1"),))
    sysinfo.ollama = OllamaStatus(False, "h", error="x")
    sysinfo.keys = {"anthropic": True}
    sysinfo.updated.emit()
    return win


def test_voices_recommend_an_engine_and_grey_out_those_not_installed(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.pickers import STAR

    engine = _probed_window(qtbot, tmp_path, monkeypatch).pages["audio"].voice.combo
    assert engine.itemText(0).startswith(STAR) and "Qwen3-TTS" in engine.itemText(0)
    assert engine.model().item(0).isEnabled()
    missing = engine.findData("chatterbox")
    assert not engine.model().item(missing).isEnabled()  # not installed


def test_writers_without_a_key_are_greyed_out(qtbot, tmp_path, monkeypatch):
    win = _probed_window(qtbot, tmp_path, monkeypatch)
    llm = win.pages["scripts"].writer.combo
    texts = [llm.itemText(i) for i in range(llm.count())]
    claude = texts.index(next(t for t in texts if "Claude" in t))
    openai = texts.index(next(t for t in texts if "ChatGPT" in t))
    model = llm.model()
    assert model.item(claude).isEnabled() and not model.item(openai).isEnabled()  # key or not
    llm.setCurrentIndex(claude)
    assert win.state.job["llm"]["provider"] == "anthropic"


def test_help_requests_open_the_topic(qtbot, tmp_path):
    from steno_dictation.gui.pages.help import TOPICS

    win = make_window(qtbot, tmp_path)
    page = win.pages["help"]
    for i, (tid, _, _) in enumerate(TOPICS):
        win.state.help_requested.emit(tid)
        assert win.current_page is page and page.topics.currentRow() == i
        assert len(page.view.toPlainText()) > 200
    win.state.help_requested.emit("ollama")
    assert "ollama pull gemma4:26b" in page.view.toPlainText()


def test_scripts_page_lists_drafts_and_edits_them(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    d = _draft(win)
    page = win.pages["review"]
    assert page.list.count() == 3  # the default job plans qa-1..qa-3; one is written
    assert page.viewer.path == d / "script.txt"
    assert page.viewer.notice.isVisibleTo(page.viewer)
    assert "not checked" in page.viewer.notice.text.text()
    assert "State v. Doe" in page.viewer.title.text()
    assert win.pages["scripts"].write_btn.text() == "Write 2 scripts"
    page.viewer.text.setPlainText("Q. Hello?\nA. Hello there.\n")
    assert page.viewer.save_btn.isEnabled()
    page.viewer.set_locked(True)
    assert page.viewer.text.isReadOnly() and not page.viewer.save_btn.isEnabled()
    page.viewer.set_locked(False)
    page.viewer.save()
    assert (d / "script.txt").read_text(encoding="utf-8").endswith("Hello there.\n")


def test_compare_panel_opens_and_closes_cleanly(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    d = _draft(win)
    dock = win.open_compare(d / "script.txt")
    assert len(win.viewers()) == 2 and dock.widget().path == d / "script.txt"
    dock.close()  # deleted on close
    qtbot.waitUntil(lambda: len(win.viewers()) == 1)
    # signals after a panel is gone must not reach it (pytest-qt fails on such exceptions)
    win.state.scripts_changed.emit()
    win.state.locked_changed.emit(False)
    win.state.set(("idea",), "another idea")
    qtbot.wait(400)  # let the delayed validation fire too


def test_results_page_lists_takes(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    take = Take(win.state.output_dir() / "recordings" / "qa-1-225wpm")
    take.details.mkdir(parents=True)
    take.wav.write_bytes(b"")
    take.media_file.write_text(json.dumps({"name": "225wpm Q&A 2-voice Boundary Dispute"}))
    take.result.write_text(json.dumps({
        "target_wpm": 225, "nominal_wpm": 225.0, "duration_s": 300.2, "words": 1125,
        "speech_wpm": 244.7, "method": "syllabic", "actual_words": 1075, "passed": True,
        "timeline": {"max_abs_dev_pct": 4.1},
        "asr": {"max_abs_dev_pct": 6.0, "wer": 0.012}}))  # fmt: skip
    page = win.pages["results"]
    win.navigate("results")
    assert page.table.rowCount() == 1
    cells = [page.table.item(0, c).text() for c in range(page.table.columnCount())]
    assert cells[:5] == [
        "225wpm Q&A 2-voice Boundary Dispute",
        "5:00",
        "225 NCRA",
        "On pace, within 6.0%",
        "98.8%",
    ]
    pace = page.pace.text()  # reported 2026-10-23: "nominal vs supposed WPM" needed explaining
    assert "225 WPM overall" in pace and "pauses" in pace and "about <b>245 WPM</b>" in pace
    assert "1,125 syllabic words" in pace and "(1,075) it's 215 WPM" in pace
    # requested 2026-10-23: "it should be clearer in the GUI where the files are being saved"
    # requested 2026-10-30: media in one folder, named by pace, kind, voices, and topic
    media = win.state.output_dir() / "media"
    assert page.where.path == media and page.where.full.endswith("media")
    assert str(media) in page.where.link.toolTip()
    assert str(take.folder) in page.folder_btn.toolTip()
    assert take.answer_key == media / "225wpm Q&A 2-voice Boundary Dispute answer key.txt"


def test_a_step_gets_a_check_mark_in_the_sidebar_once_it_is_done(qtbot, tmp_path):
    from steno_dictation.gui.theme import THEME

    def look(icon):
        return icon.pixmap(16, 16).toImage()

    check = look(THEME.icon("ph.check-circle-fill", "success", active="accent"))
    win = make_window(qtbot, tmp_path)
    assert look(win.nav["results"].icon()) != check  # nothing recorded yet
    take = Take(win.state.output_dir() / "recordings" / "qa-1-225wpm")
    take.details.mkdir(parents=True)
    take.wav.write_bytes(b"")
    take.result.write_text(json.dumps({"target_wpm": 225, "passed": True}))
    win.pages["results"].refresh()
    win.state.scripts_changed.emit()  # the sidebar looks again shortly after
    qtbot.waitUntil(lambda: look(win.nav["results"].icon()) == check, timeout=3000)
    assert look(win.nav["make"].icon()) == check
    assert look(win.nav["grade"].icon()) != check  # not graded yet


def test_new_job_asks_then_clears_every_step(qtbot, tmp_path, monkeypatch):
    """Reported 2026-10-22: File → New job cleared Setup but the Scripts page still showed the
    old drafts (the new job had the same name, so the same output folder)."""
    from PySide6.QtWidgets import QMessageBox

    sb = QMessageBox.StandardButton
    win = make_window(qtbot, tmp_path)
    win.state.set(("name",), "my-job")
    old = win.state.output_dir()
    d = _draft(win)
    take = Take(old / "recordings" / "qa-1-225wpm")
    take.details.mkdir(parents=True)
    take.wav.write_bytes(b"")
    take.result.write_text(json.dumps({"target_wpm": 225, "passed": True}))
    win.pages["results"].refresh()
    win.open_compare(d / "script.txt")
    win.log.text.setPlainText("old run log")
    scripts, results = win.pages["review"], win.pages["results"]
    assert scripts.viewer.path == d / "script.txt" and results.table.rowCount() == 1

    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda p, title, text, buttons=sb.Yes | sb.No: asked.append(text)
                        or sb.Cancel)  # fmt: skip
    win.new_btn.click()
    assert asked and "Save them first?" in asked[0]  # unsaved changes: offers to save
    assert win.state.get("name") == "my-job" and scripts.viewer.path == d / "script.txt"

    win.state._set_dirty(False)
    asked.clear()
    monkeypatch.setattr(QMessageBox, "question",
                        lambda p, title, text, buttons=sb.Yes | sb.No: asked.append(text)
                        or sb.Yes)  # fmt: skip
    win.new_btn.click()
    assert asked and asked[0].startswith("Start a new job?")  # asks even when saved
    assert win.state.get("name").startswith("job-") and win.state.output_dir() != old
    assert not win.state.output_dir().exists() and not win.state.dirty
    assert win.state.get("idea") == ""
    assert scripts.viewer.path is None
    assert all("not written yet" in scripts.list.item(i).text()
               for i in range(scripts.list.count()))  # fmt: skip
    assert results.table.rowCount() == 0 and not results.empty.isHidden()
    qtbot.waitUntil(lambda: len(win.viewers()) == 1)  # the Compare panel closed
    assert win.log.text.toPlainText() == ""
    assert win.current_page is win.pages["idea"]
    assert d.exists()  # the old job's files are kept


def test_new_job_names_skip_existing_output_folders(tmp_path, monkeypatch):
    import datetime

    import steno_dictation.gui.state as state_mod

    monkeypatch.setattr(state_mod, "OUTPUT_DIR", tmp_path)
    day = datetime.date(2026, 10, 22)
    assert state_mod.fresh_name(day) == "job-2026-10-22"
    (tmp_path / "jobs" / "job-2026-10-22").mkdir(parents=True)
    (tmp_path / "jobs" / "job-2026-10-22-2").mkdir()
    assert state_mod.fresh_name(day) == "job-2026-10-22-3"


def _age(folder, days):
    """Make a script folder look written ``days`` ago."""
    t = time.time() - days * 86400
    for p in [*folder.iterdir(), folder]:
        os.utime(p, (t, t))


def test_scripts_page_shows_this_sessions_scripts_only(qtbot, tmp_path):
    """Reported 2026-10-22: the Scripts page mixed in drafts from an earlier session (and the
    run reused them). Earlier ones are hidden, and moved aside before a run."""
    win = make_window(qtbot, tmp_path)
    old = _draft(win, "qa-1", "Q. Yesterday?\nA. Yes.\n")
    _age(old, 1)
    new = _draft(win, "qa-2")
    page = win.pages["review"]
    texts = [page.list.item(i).text() for i in range(page.list.count())]
    assert "not written yet" in texts[0] and "not written yet" not in texts[1]
    assert page.viewer.path == new / "script.txt"
    assert win.pages["scripts"].write_btn.text() == "Write 2 scripts"  # qa-1 earlier, qa-3

    assert win.start_run(scripts_only=True)  # the fake run writes nothing
    qtbot.waitUntil(lambda: not win.state.locked, timeout=20000)
    assert not old.exists() and new.exists()  # moved aside, so the run writes a new qa-1
    moved = list((win.state.output_dir() / "earlier-scripts").glob("*/qa-1/script.txt"))
    assert len(moved) == 1 and "Yesterday" in moved[0].read_text(encoding="utf-8")


def test_an_earlier_script_opened_and_recorded_is_named_with_its_date(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    earlier = win.state.output_dir() / "earlier-scripts" / "20261216-0900" / "qa-1"
    earlier.mkdir(parents=True)
    (earlier / "script.txt").write_text("Q. Yesterday?\nA. Yes.\n", encoding="utf-8")
    _age(earlier, 1)
    script = earlier / "script.txt"
    page = win.pages["review"]
    page.open_earlier(script)  # Open an earlier script…
    item = page.list.currentItem()
    assert "earlier script" in item.text() and page.viewer.path == script
    assert page.record_btn.isVisibleTo(page)
    page.set_locked(True)  # a run is going: it can't be added to the job
    assert not page.record_btn.isEnabled()
    page.set_locked(False)
    page.record_btn.click()
    take = win.state.get("variants")[-1]
    assert take["script"] == str(script) and take["category"] == "qa"
    assert win.current_page is win.pages["audio"]
    win.state.validate()
    assert win.state.error == ""
    audio = win.pages["audio"]
    row = audio.takes._rows[-1]
    day = time.strftime("%b %d", time.localtime(time.time() - 86400))
    assert row["script"].widget.currentText() == f"qa-1 ({day})"
    assert row["draft"].widget.isHidden()


def test_opening_an_earlier_draft_keeps_it_for_the_run(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    old = _draft(win, "qa-1")
    _age(old, 3)
    win.pages["review"].open_earlier(old / "script.txt")
    assert win.state.script_status(old / "script.txt") == "session"
    assert win.pages["scripts"].write_btn.text() == "Write 2 scripts"
    assert win.start_run(scripts_only=True)
    qtbot.waitUntil(lambda: not win.state.locked, timeout=20000)
    assert old.exists()  # opened again: used, not replaced


def test_make_button_counts_recordings_not_rows(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    audio = win.pages["make"]
    win.state.validate()
    audio._update()
    # the default job: one row with the whole set "qa" (3 drafts) = 3 recordings
    assert audio.make_btn.text() == "Make 3 audio recordings"
    assert audio.summary.text() == ("3 recordings: qa-1 at 225 WPM, qa-2 at 225 WPM, "
                                    "qa-3 at 225 WPM.")  # fmt: skip
    takes = win.pages["audio"].takes
    assert takes._rows[0]["draft"].widget.currentText() == "qa · all 3 scripts"
    assert "qa-2 at 225 WPM" in audio.make_btn.toolTip()
    win.state.set(("video",), True)
    audio._update()
    assert audio.make_btn.text() == "Make 3 audio recordings + videos"
    win.state.set(("variants",), [{"draft": "qa-2", "wpm": 200}])
    win.state.validate()
    audio._update()
    assert audio.make_btn.text() == "Make 1 audio recording + video"


def test_old_scripts_are_deleted_at_startup_if_enabled(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    old = _draft(win, "qa-1")
    _age(old, 200)
    recent = _draft(win, "qa-2")
    _age(recent, 30)
    take = win.state.output_dir() / "recordings" / "qa-1-225wpm"
    take.mkdir(parents=True)
    (take / "script.txt").write_text("Q. Kept?\n", encoding="utf-8")
    _age(take, 400)
    settings = win.pages["settings"]
    settings.prune.setChecked(False)
    assert win.prune_scripts() == 0 and old.exists()
    settings.prune.setChecked(True)
    settings.keep_days.setValue(180)
    assert win.state.settings == {**win.state.settings, "prune_scripts": True, "keep_days": 180}
    assert win.prune_scripts() == 1
    assert not old.exists() and recent.exists() and take.exists()  # recordings are never deleted
    assert "1 script older than 180 days was deleted" in settings.prune_note.text()


def test_the_readings_open_the_computer_panel_and_its_button_follows_it(qtbot, tmp_path):
    from steno_dictation.service.system import Sample

    win = make_window(qtbot, tmp_path)
    win.show()
    sysinfo = win.state.system
    reading = Sample(0.0, 12.0, 8.0, 32.0, None, ())
    sysinfo._monitor = types.SimpleNamespace(sample=lambda: reading)  # not this computer's
    sysinfo.tick()
    assert win.runbar.readings.text() == "Processor 12%   Memory 8/32 GB"
    win.runbar.readings.click()  # opens the detailed panel
    assert not win.docks["system"].isHidden() and win.runbar.graphs.isChecked()
    win.docks["system"].close()  # its own close button: the run bar's button goes off too
    assert not win.runbar.graphs.isChecked() and win.docks["system"].isHidden()
    win.runbar.graphs.click()
    assert not win.docks["system"].isHidden()


def test_theme_switches_and_layout_persists(qtbot, tmp_path):
    from steno_dictation.gui.theme import THEME

    win = make_window(qtbot, tmp_path)
    win.set_theme("dark")
    qtbot.waitUntil(lambda: THEME.palette.name == "dark", timeout=10000)  # in a moment
    assert win.state.settings["theme"] == "dark"
    win.navigate("results")
    win.save_layout()
    win2 = make_window(qtbot, tmp_path, restore=True)
    assert win2.current_page is win2.pages["results"]
    assert win2.state.settings.get("theme") == "dark"
    THEME.apply("light")


def test_starting_a_run_commits_the_field_being_typed_in(qtbot, tmp_path):
    from PySide6.QtCore import Qt

    win = make_window(qtbot, tmp_path)
    win.show()
    qtbot.waitExposed(win)
    scripts = win.pages["scripts"]
    scripts.options_btn.click()  # the writer options window, where the seed is
    seed = scripts.seed.editors["seed"].widget  # saves on focus-out
    seed.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(seed.hasFocus, timeout=2000)
    qtbot.keyClicks(seed, "42")
    assert win.state.get("seed") is None  # typed, not yet committed
    assert win.confirm_start()
    assert win.state.get("seed") == 42


def test_renaming_a_draft_set_renames_the_takes_that_use_it(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.set(("variants",), [{"draft": "qa", "wpm": 225}, {"draft": "qa-2", "wpm": 180}])
    name = win.pages["scripts"].sets._rows[0]["name"].widget
    name.setText("lit1")  # typing alone changes nothing yet: half-typed names are not saved
    name.textEdited.emit("lit1")
    assert win.state.job["drafts"][0]["name"] == "qa"
    name.editingFinished.emit()  # Enter or leaving the field
    assert win.state.job["drafts"][0]["name"] == "lit1"
    assert [v["draft"] for v in win.state.job["variants"]] == ["lit1", "lit1-2"]
    assert win.state.validate() == ""
    win.state.undo()  # one step: undoing only the recordings' half left a broken job
    assert win.state.job["drafts"][0]["name"] == "qa" and win.state.validate() == ""
    assert [v["draft"] for v in win.state.job["variants"]] == ["qa", "qa-2"]


def test_changing_a_set_leaves_recordings_of_another_set_named_like_its_scripts(qtbot, tmp_path):
    """A set called qa-2 isn't the second script of the set qa."""
    win = make_window(qtbot, tmp_path)
    page, state = win.pages["scripts"], win.state
    sets = [{"name": "qa", "count": 1, "wpm": 225}, {"name": "qa-2", "count": 1, "wpm": 180}]
    state.set(("drafts",), sets)
    state.set(("variants",), [{"draft": "qa", "wpm": 225}, {"draft": "qa-2", "wpm": 225}])
    page.sets.refresh()
    page.sets._changed(0, "wpm", 200.0)
    assert state.job["variants"] == [{"draft": "qa", "wpm_locked": True},
                                     {"draft": "qa-2", "wpm": 225}]  # fmt: skip
    page.sets._changed(0, "name", "lit")
    assert [v["draft"] for v in state.job["variants"]] == ["lit", "qa-2"]
    page.sets._changed(1, "name", "alt")  # its own recordings still follow it
    assert [v["draft"] for v in state.job["variants"]] == ["lit", "alt"]


def test_validation_messages_say_what_to_do_and_where(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.set(("variants",), [{"draft": "gone"}])
    msg = win.state.validate()
    assert msg.startswith("Recording 1 in Pick voices & speed uses “gone”")


def test_invalid_job_files_open_so_they_can_be_fixed(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nidea: y\ndrafts: [{name: lit}]\nvariants: [{draft: qa}]\n")
    win.state.open(bad)
    assert win.state.job["variants"] == [{"draft": "qa"}]
    assert "Pick voices & speed" in win.state.validate()


def test_job_files_with_credentials_are_refused(qtbot, tmp_path):
    from steno_dictation.jobs import JobError

    win = make_window(qtbot, tmp_path)
    before = win.state.job_yaml()
    keyed = tmp_path / "keyed.yaml"
    keyed.write_text("idea: y\nllm: {api_key: abc}\n")
    with pytest.raises(JobError, match="credential"):
        win.state.open(keyed)
    assert win.state.job_yaml() == before and win.state.path is None


def test_chips_refuse_bad_words_and_cross_list_duplicates(qtbot, tmp_path):
    idea = make_window(qtbot, tmp_path).pages["idea"]
    inc, exc = idea.include, idea.exclude
    for bad, msg in (("123", "Numbers"), ("C++", "letters only")):
        inc.entry.setText(bad)
        inc.entry.returnPressed.emit()
        assert msg in inc.problem.text() and inc.terms() == []
        assert inc.entry.text() == bad  # kept, so it can be fixed
    inc.entry.setText("testify")
    inc.entry.returnPressed.emit()
    exc.entry.setText("Testify")
    exc.entry.returnPressed.emit()
    assert "already under Must include" in exc.problem.text() and exc.terms() == []


def test_unknown_words_get_a_yellow_chip(qtbot, tmp_path):
    inc = make_window(qtbot, tmp_path).pages["idea"].include
    inc.entry.setText("flarbnog")
    inc.entry.returnPressed.emit()
    qtbot.waitUntil(lambda: inc.results.get("flarbnog") is not None, timeout=15000)
    chip = inc.flow.itemAt(0).widget()
    assert chip.property("tone") == "warn" and "dictionary" in chip.toolTip()


def test_writer_instructions_edit_restore_and_preview(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from steno_dictation.generate.prompts import CATEGORY_BRIEF

    win = make_window(qtbot, tmp_path)
    setup = win.pages["scripts"].instructions
    assert setup.brief.toPlainText() == CATEGORY_BRIEF["qa"]
    assert setup.brief_state.text() == "Default" and not setup.restore.isEnabled()
    setup.brief.setPlainText("Tense cross-examination with many objections.")
    assert win.state.job["briefs"] == {"qa": "Tense cross-examination with many objections."}
    assert setup.brief_state.text() == "Customized"
    shown = []
    monkeypatch.setattr(QDialog, "exec", lambda self: shown.append(
        self.findChildren(type(setup.brief))[0].toPlainText()))  # fmt: skip
    setup.preview_prompt()
    assert "Tense cross-examination with many objections." in shown[0]
    assert "a warehouse fire" in shown[0]
    setup.restore.click()
    assert "briefs" not in win.state.job and setup.brief.toPlainText() == CATEGORY_BRIEF["qa"]
    assert win.pages["scripts"].instructions_btn.text() == "Instructions…"


def test_run_panel_shows_steps_and_progress(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path, mode="hang")
    win.state.set(("video",), True)
    win.state.validate()
    panel = win.runbar.panel
    try:
        assert win.start_run(scripts_only=False)
        # wait for what the GUI shows: service state updates before the queued GUI event
        qtbot.waitUntil(lambda: panel.percent.text().endswith("%"), timeout=5000)
        assert not panel.isHidden()
        assert list(panel.step_labels) == ["llm", "tts", "check", "images", "video"]
        assert panel.step_labels["llm"].property("state") == "current"
        assert "Step 1 of 5 · Writing the scripts" in panel.title.text()
        # requested 2026-10-30: a timer that shows the time elapsed, updated each second
        assert re.fullmatch(r"\d+:\d\d", panel.clock.text())
        assert win.runbar.elapsed.text().endswith("elapsed") and "this step" in panel.detail.text()
        win.runbar.stop_btn.click()
        qtbot.waitUntil(lambda: not win.state.locked, timeout=20000)
    finally:
        win.state.service.shutdown(20)
    assert panel.isHidden() and win.runbar.elapsed.text().startswith("took ")
    win.runbar._job_reset()  # a new or opened job: the last run's time goes too
    assert win.runbar.elapsed.text() == ""


def test_run_clock_format():
    from steno_dictation.gui.runbar import clock

    assert [clock(s) for s in (0, 9.7, 75, 3599, 3600, 3725)] == [
        "0:00", "0:09", "1:15", "59:59", "1:00:00", "1:02:05"]  # fmt: skip


def test_chimes_mark_each_milestone_once(qtbot, tmp_path):
    from steno_dictation.gui.sounds import Chimes
    from steno_dictation.service import RunEvent

    win = make_window(qtbot, tmp_path)
    chimes = Chimes(win.state)
    played = []
    chimes.play = played.append
    for kind, data in (("phase", {"name": "llm"}), ("phase", {"name": "tts"}),
                       ("phase", {"name": "check"}), ("phase", {"name": "images"}),
                       ("phase", {"name": "video"}), ("state", {"state": "done"}),
                       ("state", {"state": "done"})):  # fmt: skip
        chimes._event(RunEvent(1, kind, data))
    assert played == ["step", "step", "done"]  # scripts written, takes saved, all done


def test_the_pace_check_is_always_on_even_for_an_old_job_that_turned_it_off(qtbot, tmp_path):
    import yaml

    win = make_window(qtbot, tmp_path)
    assert set(win.pages["make"].output.captions) == {"introductions", "video"}  # no per-job box
    win.state.set(("asr",), False)  # an old job file that turned the check off
    assert yaml.safe_load(win.state.job_yaml())["asr"] is True


def test_video_pictures_follow_settings_and_say_when_they_cant_be_drawn(
    qtbot, tmp_path, monkeypatch
):
    import yaml

    from steno_dictation import imagegen

    # not whether this computer has the picture engine
    monkeypatch.setattr(imagegen, "availability", lambda: (True, ""))
    win = make_window(qtbot, tmp_path)
    audio = win.pages["make"]
    assert yaml.safe_load(win.state.job_yaml())["illustrate"] is True
    assert "Settings" in audio.video_note.text()
    win.pages["settings"].illustrate.setChecked(False)
    assert win.state.settings["illustrate"] is False
    assert yaml.safe_load(win.state.job_yaml())["illustrate"] is False
    assert "title card" in audio.video_note.text()
    monkeypatch.setattr(imagegen, "availability", lambda: (False, "not installed (test)"))
    win.pages["settings"].illustrate.setChecked(True)
    note = audio.video_note.text()
    assert "title card for now" in note and "not installed (test)" in note


def test_script_viewer_marks_the_required_words_and_says_where(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.set(("include",), [{"term": "cranium", "min": 1}, {"term": "Saturn", "min": 1}])
    win.state.set(("exclude",), [{"term": "murder"}])
    d = _draft(win, "qa-1", "Q. Hello?\nA. My cranium hurts.\nQ. And?\nA. Saturn.\n")
    page = win.pages["review"]
    page.viewer.set_path(d / "script.txt")
    words = page.viewer.words
    qtbot.waitUntil(lambda: words.isVisibleTo(page.viewer), timeout=20000)
    assert "✓ cranium (line 2)" in words.text() and "✓ Saturn (line 4)" in words.text()
    assert words.property("tone") == "success"
    fmts = page.viewer.text.document().findBlockByNumber(1).layout().formats()
    assert any(f.start == 6 and f.length == len("cranium") for f in fmts)  # highlighted
    page.viewer.text.setPlainText("Q. Hello?\nA. It was murder.\n")
    qtbot.waitUntil(lambda: "cranium</b> is missing" in words.text(), timeout=5000)
    assert "murder</b> must be avoided (line 2)" in words.text()
    assert "Recordings won't start" in words.text() and words.property("tone") == "danger"


def test_chimes_are_off_until_turned_on(qtbot, tmp_path):
    from steno_dictation.gui.sounds import Chimes

    win = make_window(qtbot, tmp_path)
    assert not Chimes(win.state).enabled()
    assert not win.pages["settings"].sounds.isChecked()
    win.pages["settings"].sounds.setChecked(True)
    assert Chimes(win.state).enabled()


def test_job_is_renamed_from_the_sidebar(qtbot, tmp_path, monkeypatch):
    """Requested 2026-10-23: the steps group what you're doing (Idea, Scripts, Audio); the job's
    name is housekeeping, so it's in the sidebar."""
    from PySide6.QtWidgets import QInputDialog

    win = make_window(qtbot, tmp_path)

    def answer(dlg):
        dlg.setTextValue("  Fire drill #2  ")  # 2026-11-01: any name; made safe
        return 1

    monkeypatch.setattr(QInputDialog, "exec", answer)
    win.rename_btn.click()
    assert win.state.get("name") == "Fire-drill-2"
    assert "Fire-drill-2" in win.job_label.text()
    assert win.state.output_dir().name == "Fire-drill-2"


def test_the_app_shows_where_files_are_saved(qtbot, tmp_path, monkeypatch):
    """Requested 2026-10-23: "it should be clearer in the GUI where the files are being
    saved"."""
    import steno_dictation.gui.widgets as widgets_mod

    opened = []
    monkeypatch.setattr(widgets_mod.QDesktopServices, "openUrl",
                        lambda url: opened.append(Path(url.toLocalFile())))  # fmt: skip
    win = make_window(qtbot, tmp_path)
    job = win.state.output_dir()
    assert win.where.full.endswith(job.name) and str(job) in win.where.link.toolTip()
    win.where.link.click()  # nothing saved yet: opens the nearest folder that exists
    assert opened and opened[-1] in job.parents
    assert win.pages["make"].where.path == job / "media"
    assert win.pages["review"].where.path == job / "scripts"


def test_save_puts_the_job_in_its_folder_and_follows_a_rename(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    job = win.state.output_dir()
    assert win.state.save_target() == job / "job.yaml"
    assert win.save_job() and (job / "job.yaml").exists() and not win.state.dirty
    win.state.set(("name",), "renamed")  # the job file follows the job to its new folder
    assert win.state.save_target() == job.parent / "renamed" / "job.yaml"
    assert win.where.path == job.parent / "renamed"


def test_an_older_versions_job_folder_is_tidied_and_its_recording_listed(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    old = win.state.output_dir() / "qa-1-225wpm"  # a recording made by an earlier version
    old.mkdir(parents=True)
    (old / "take.wav").write_bytes(b"")
    (old / "result.json").write_text(json.dumps({"target_wpm": 225, "passed": True}))
    assert win.tidy_job_folders() == 3  # the folder, its audio, its result
    assert Take(win.state.output_dir() / "recordings" / "qa-1-225wpm").wav.exists()
    assert win.pages["results"].table.rowCount() == 1


def test_a_recording_can_be_counted_ncra_actual_or_both(qtbot, tmp_path):
    """Requested 2026-10-23: pick the WPM metric (NCRA, actual words, or both) to hear "how
    NCRA speed compares to the intuitive wpm speed most people think of". (How the Library
    shows each count: test_gui_pages.py.)"""
    win = make_window(qtbot, tmp_path)
    audio = win.pages["audio"]
    win.state.set(("variants",), [{"draft": "qa-2", "wpm": 225}])
    combo = audio.takes._rows[0]["method"].widget
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "NCRA", "Actual words", "Both (2 recordings)"]  # fmt: skip
    assert combo.currentText() == "NCRA"  # the job's own count, unless chosen
    combo.setCurrentIndex(2)
    assert win.state.get("variants")[0]["method"] == "both"
    win.state.validate()
    audio = win.pages["make"]
    audio._update()
    assert audio.make_btn.text() == "Make 2 audio recordings"
    assert audio.summary.text() == ("2 recordings: qa-2 at 225 WPM, qa-2 at 225 WPM in actual "
                                    "words.")  # fmt: skip


def test_more_options_shows_a_sections_expert_settings(qtbot, tmp_path):
    """2026-11-03 (replacing the app-wide Advanced mode, which changed three pages from one
    menu item): each section's More options shows its own expert settings, and only those.
    Write: the writer's Options… and Instructions…, a set's Variety and Name. Voices & speed:
    a recording's own Voice engine, Name, and Script file. The Job file card always shows."""
    win = make_window(qtbot, tmp_path)
    write, voices = win.pages["scripts"], win.pages["audio"]
    win.show()
    assert win.pages["settings"].job_card.isVisibleTo(win.pages["settings"])
    row = write.sets._rows[0]
    assert not write.more.isChecked() and not voices.more.isChecked()
    assert not row["temperatures"].widget.isVisibleTo(write)
    assert not write.options_btn.isVisibleTo(write)
    assert not write.instructions_btn.isVisibleTo(write)
    assert not voices.takes._rows[0]["engine"].widget.isVisibleTo(voices)
    write.more.click()
    assert write.sets._rows[0]["temperatures"].widget.isVisibleTo(write)
    assert write.options_btn.isVisibleTo(write) and write.instructions_btn.isVisibleTo(write)
    assert not voices.takes._rows[0]["engine"].widget.isVisibleTo(voices)  # its own switch
    assert win.state.settings["more_options"] == {"writer": True}
    voices.more.click()
    assert voices.takes._rows[0]["engine"].widget.isVisibleTo(voices)
    voices.takes.add()  # rows made later follow the switch too
    assert voices.takes._rows[-1]["engine"].widget.isVisibleTo(voices)
    write.more.click()
    assert not write.options_btn.isVisibleTo(write)
    assert win.state.settings["more_options"] == {"writer": False, "recordings": True}


def test_more_options_opens_where_advanced_mode_was_on(qtbot, tmp_path):
    """Someone who had Advanced mode on finds the sections open, until they choose."""
    from steno_dictation.gui.widgets import MoreOptions

    win = make_window(qtbot, tmp_path)
    win.state.settings["advanced"] = True
    assert MoreOptions(win.state, "writer", "tip").isChecked()
    win.state.settings["more_options"] = {"writer": False}
    assert not MoreOptions(win.state, "writer", "tip").isChecked()
    assert MoreOptions(win.state, "recordings", "tip").isChecked()


def test_undo_and_redo_job_edits(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.clear_undo()
    win.state.set(("idea",), "first")
    win.state._last_edit = ((), 0.0)  # a separate edit, not merged with the typing above
    win.state.set(("idea",), "second")
    assert win.act_undo.isEnabled() and not win.act_redo.isEnabled()
    win.act_undo.trigger()
    assert win.state.get("idea") == "first"
    assert win.pages["idea"].idea.widget.toPlainText() == "first"
    win.act_redo.trigger()
    assert win.state.get("idea") == "second"


def test_quick_start_fills_the_steps_and_starts(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    page = win.pages["quick"]
    started = []
    monkeypatch.setattr(win, "start_run", lambda **k: started.append(k) or True)
    page.topic.setPlainText("")
    page.go.click()
    assert not started and "first" in page.note.text()
    page.topic.setPlainText("a dog bite at a park")
    page.kind.setCurrentIndex(1)  # jury charge: 200 WPM
    page.go.click()
    assert started == [{"scripts_only": False}]
    assert win.state.get("idea") == "a dog bite at a park"
    assert win.state.get("drafts") == [{"name": "quick", "category": "jury_charge",
                                        "minutes": 5, "wpm": 200, "count": 1}]  # fmt: skip
    assert win.state.get("variants") == [{"draft": "quick", "wpm_locked": True}]  # its speed
    win.state.validate()
    assert win.state.error == ""


def test_review_says_there_is_nothing_yet_before_any_script(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    review = win.pages["review"]
    assert review.empty_box.isVisibleTo(review) and not review.next_btn.isEnabled()
    _draft(win)
    assert not review.empty_box.isVisibleTo(review)


def test_a_saved_job_is_first_in_open_recent(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    assert win.save_job()
    assert win.state.recent_jobs() == [win.state.output_dir().resolve() / "job.yaml"]
    win._fill_recent()
    first = win.recent_menu.actions()[0].text()
    assert win.state.get("name") in first


def test_setup_page_says_what_is_missing(qtbot, tmp_path, monkeypatch):
    import steno_dictation.service.recommend as rec
    from steno_dictation.service.system import GpuInfo, Hardware

    win = make_window(qtbot, tmp_path)
    page = win.pages["setup"]
    monkeypatch.setattr(rec, "engine_installed", lambda spec: False)
    qtbot.waitUntil(lambda: not win.state.system.busy, timeout=20000)  # the startup probe
    win.state.system.hw = Hardware("Windows", "cpu", 8, 16, 32.0,
                                   (GpuInfo(0, "RTX Test", 24.0, "617.42"),))  # fmt: skip
    win.state.system.ollama = OllamaStatus(False, "http://127.0.0.1:11434")
    page.refresh()
    assert page.rows["gpu"].ok and "RTX Test" in page.rows["gpu"].status.text()
    assert not page.rows["ollama"].ok and page.rows["ollama"].action.text() == "Get Ollama"
    assert not page.rows["voices"].ok and not page.done()
    win._update_steps()
    assert "missing" in win.nav["setup"].toolTip()


def test_help_search_hides_topics_without_the_words(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["help"]
    page.search.setText("answer key")
    shown = [page.topics.item(i).text() for i in range(page.topics.count())
             if not page.topics.item(i).isHidden()]  # fmt: skip
    assert "For teachers and students" in shown and "Glossary" in shown
    assert "Voice engines" not in shown
    page.search.setText("")
    assert all(not page.topics.item(i).isHidden() for i in range(page.topics.count()))


def test_files_dropped_on_the_topic_step_become_sources(qtbot, tmp_path):
    """Only files of the kinds a source can be: the program and the missing file are left
    out."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    win = make_window(qtbot, tmp_path)
    src = tmp_path / "notes.txt"
    src.write_text("Testimony notes.", encoding="utf-8")
    (tmp_path / "x.exe").write_bytes(b"MZ")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in (
        src, tmp_path / "x.exe", tmp_path / "gone.txt")])  # fmt: skip
    topic = win.pages["idea"]
    event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)  # fmt: skip
    topic.dropEvent(event)
    assert win.state.get("sources") == [{"file": str(src.resolve())}]


def test_the_library_opens_a_recordings_youtube_text(qtbot, tmp_path, monkeypatch):
    """2026-11-03: Library → YouTube… shows the selected recording's title and description
    (with Copy buttons, tests/test_youtube.py); it works for older recordings too, from their
    saved data."""
    from steno_dictation.gui import youtube_dialog

    folder = _fake_recording(tmp_path)
    shown = []
    monkeypatch.setattr(youtube_dialog.YouTubeDialog, "exec",
                        lambda self: shown.append(self) or 0)  # fmt: skip
    win = make_window(qtbot, tmp_path)
    win.navigate("results")
    lib = win.pages["results"]
    lib.scope.setCurrentIndex(lib.scope.findData("all"))
    lib.table.selectRow(0)
    assert lib.youtube_btn.isEnabled()
    lib.youtube_btn.click()
    (dlg,) = shown
    assert dlg.take.folder == folder
    assert dlg.title.text() == "200 WPM Q&A Dictation (1 min)"  # no topic saved: no topic
    assert "0:06 of dictation" in dlg.description.toPlainText()


def test_grade_a_transcript_and_see_progress(qtbot, tmp_path):
    """2026-11-01: grade a transcript against a recording's key (from the Library), save it,
    and it shows on the Progress chart and table."""
    folder = _fake_recording(tmp_path)
    win = make_window(qtbot, tmp_path)
    win.navigate("results")
    lib = win.pages["results"]
    lib.scope.setCurrentIndex(lib.scope.findData("all"))
    lib.table.selectRow(0)
    lib.grade_btn.click()
    page = win.pages["grade"]
    assert win.current_page is page
    assert page.recording.currentData() == str(folder)
    assert "200 WPM" in page.rec_info.text()
    assert not page.grade_btn.isEnabled()  # no transcript yet
    page.transcript.setPlainText("1  Q. Where were you on the night of the fire?\n"
                                 "2  A. I was at home with sister\n"
                                 "3")  # fmt: skip
    page.grade_btn.click()
    assert page.result.isVisibleTo(page)
    assert page._grade.errors == 2  # dropped "my", missing period
    assert "90.0%" in page.score.text()  # 2 errors out of the recording's 20 words
    assert "Dropped" in page.view.toPlainText()
    page.save_btn.click()
    assert not page.save_btn.isEnabled()
    win.navigate("progress")
    prog = win.pages["progress"]
    assert prog.table.rowCount() == 1
    assert prog.table.item(0, 1).text() == "90.0%"
    assert prog.speed.findData("200 WPM") > 0
    assert prog.chart.series()  # accuracy line, points, pass mark
    prog.delete_btn.click()  # QMessageBox.question is answered Yes
    assert prog.table.rowCount() == 0


def test_grading_rules_presets(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    assert page._tile == "exam"
    page.capitals.setChecked(False)
    assert page._tile == "custom"
    page.select_tile("words")
    assert not page.speakers.isChecked() and page.punctuation.currentData() == "none"
    assert page.save_settings()["rules"]["punctuation"] == "none"


def _graded(win, tmp_path, n=1):
    """Grade and save ``n`` results on the Grade page; returns the page."""
    _fake_recording(tmp_path)
    page = win.pages["grade"]
    win.navigate("grade")
    page.recording.setCurrentIndex(0)
    page._show_selected()
    for _ in range(n):
        page.transcript.setPlainText("Q. Where were you on the night of the fire?\n"
                                     "A. I was at home with sister.")  # fmt: skip
        page.run_grade()
        page.save_btn.click()
    return page


def test_tag_when_saving_and_filter_by_tag(qtbot, tmp_path):
    """2026-11-01: tags are easy to add (on the Grade page, and several at once in Progress),
    user made, and filter the chart and table."""
    from steno_dictation.grading import history

    win = make_window(qtbot, tmp_path)
    page = _graded(win, tmp_path)
    page.run_grade()
    page.tags._buttons["Serious"].setChecked(True)  # picked before saving
    page.save_btn.click()
    page.tags._buttons["Not serious"].setChecked(True)  # after saving: changes the saved one
    assert sorted(history.attempts()[-1].tags) == ["Not serious", "Serious"]
    win.navigate("progress")
    prog = win.pages["progress"]
    assert prog.table.rowCount() == 2
    prog.tag.setCurrentIndex(prog.tag.findData("Serious"))
    assert prog.table.rowCount() == 1
    prog.tag.setCurrentIndex(prog.tag.findData("\x00untagged"))
    assert prog.table.rowCount() == 1
    prog.table.selectRow(0)
    prog.set_tag("Serious", True)  # the Tag menu
    assert prog.table.rowCount() == 0  # it's tagged now, so it left the "No tag" view
    prog.tag.setCurrentIndex(prog.tag.findData("Serious"))
    assert prog.table.rowCount() == 2


def test_a_discarded_result_is_hidden_and_can_be_restored(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _graded(win, tmp_path, n=2)
    win.navigate("progress")
    prog = win.pages["progress"]
    prog.table.selectRow(0)
    prog.toggle_discard()
    assert prog.table.rowCount() == 1 and "1 discarded" in prog.stats.text()
    prog.show_discarded.setChecked(True)
    assert prog.table.rowCount() == 2
    assert prog.table.item(0, 2).text() == "Discarded"
    prog.table.selectRow(0)
    assert prog.discard_btn.text() == "Restore"
    prog.toggle_discard()
    assert "discarded" not in prog.stats.text()


def test_deleting_results_asks_first_and_no_keeps_them(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    _graded(win, tmp_path, n=2)
    win.navigate("progress")
    prog = win.pages["progress"]
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda parent, title, text, *a, **k: (
        asked.append(text), QMessageBox.StandardButton.No)[1])  # fmt: skip
    prog.table.selectAll()
    prog.delete_selected()
    assert prog.table.rowCount() == 2  # answered No
    assert asked and asked[0].startswith("Are you sure you want to delete these 2 results?")
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)  # fmt: skip
    prog.delete_selected()
    assert prog.table.rowCount() == 0


def test_edit_a_result(qtbot, tmp_path):
    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import EditResult

    win = make_window(qtbot, tmp_path)
    _graded(win, tmp_path)
    a = history.attempts()[0]
    dlg = EditResult(a)
    qtbot.addWidget(dlg)
    dlg.speed.setValue(180)
    dlg.kind.setCurrentIndex(dlg.kind.findData("literary"))
    dlg.feeling.setCurrentIndex(dlg.feeling.findData(7))
    dlg.note.setPlainText("after a long day")
    dlg.tags._buttons["Not serious"].setChecked(True)
    b = dlg.save()
    assert (b.recording.speed, b.recording.kind, b.feeling, b.note, b.tags) == (
        "180 WPM",
        "Literary",
        7,
        "after a long day",
        ("Not serious",),
    )
    win.navigate("progress")
    prog = win.pages["progress"]
    assert prog.table.item(0, 5).text() == "7"
    assert prog.table.item(0, 10).text() == "after a long day"
    out = tmp_path / "r.csv"
    prog.export_to(out)
    qtbot.waitUntil(prog.export_btn.isEnabled, timeout=20000)
    assert "after a long day" in out.read_text(encoding="utf-8-sig")


def test_feeling_is_asked_only_when_turned_on(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.pages.grade as grade_page
    from steno_dictation.grading import history

    asked = []
    monkeypatch.setattr(grade_page, "ask_feeling", lambda parent: asked.append(1) or 6)
    win = make_window(qtbot, tmp_path)
    assert not win.pages["settings"].ask_feeling.isChecked()  # off by default
    _graded(win, tmp_path)
    assert not asked and history.attempts()[0].feeling is None
    win.pages["settings"].ask_feeling.setChecked(True)
    page = win.pages["grade"]
    page.run_grade()
    page.save_btn.click()
    assert asked and history.attempts()[-1].feeling == 6


def _fake_installs(monkeypatch, tmp_path) -> tuple[dict, list]:
    """Installs run ``python -c scripts[engine]`` (set by the test); returns (scripts, the
    engines asked for). A finished install writes ``tmp_path/<engine>.ok``."""
    from steno_dictation.service import installer

    scripts, synced = {}, []

    def sync(engine):
        synced.append(engine)
        return installer.Command(sys.executable, ["-c", scripts[engine]], dict(os.environ),
                                 tmp_path, f"Installing the {engine} engine",
                                 tmp_path / f"{engine}.ok")  # fmt: skip

    monkeypatch.setattr(installer, "engine_sync", sync)
    return scripts, synced


def _kill_install(page) -> None:
    if page._proc is not None:
        page._proc.kill()
        page._proc.waitForFinished(5000)


def test_a_failed_install_says_so_and_can_be_tried_again(qtbot, tmp_path, monkeypatch):
    """2026-11-01: one click installs the voice engine; the row shows its progress, and a
    failed attempt says so. (A fake installer here.)"""
    scripts, synced = _fake_installs(monkeypatch, tmp_path)
    win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    row, model = page.rows["voices"], page.rows["voice_model"]
    assert row.action.text() == "Install" and not row.ok and not synced  # nothing yet
    assert "Install the voice engine first" in model.status.text() and model.action.isHidden()

    scripts["qwen3tts"] = "import sys; print('resolving', flush=True); sys.exit(3)"
    try:
        row.action.click()
        assert row.action.text() == "Cancel" and "this can take a while" in row.status.text()
        assert not row.bar.isHidden()
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _kill_install(page)
    assert row.bar.isHidden() and row.action.text() == "Try again"
    assert "stopped, code 3" in row.status.text() and "Try again" in row.status.text()
    assert not (tmp_path / "qwen3tts.ok").exists()  # a failed install isn't finished
    text = (tmp_path / "logs" / "setup.log").read_text(encoding="utf-8")  # the whole output
    assert text.count("Installing the qwen3tts engine: ") == 2 and "resolving" in text
    assert "stopped (exit code 3; see setup.log)" in text


def test_cancelling_an_install_stops_it_and_leaves_it_unfinished(qtbot, tmp_path, monkeypatch):
    scripts, _ = _fake_installs(monkeypatch, tmp_path)
    win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    row, done = page.rows["voices"], tmp_path / "qwen3tts.ok"
    scripts["qwen3tts"] = "import time; print('downloading torch', flush=True); time.sleep(60)"
    done.write_text("ok")  # from an earlier install: a new attempt starts by removing it
    try:
        row.action.click()
        assert not done.exists()
        qtbot.waitUntil(lambda: row.status.text() == "downloading torch", timeout=20000)
        page.refresh()  # checking again while it installs leaves the row alone
        assert row.status.text() == "downloading torch" and row.action.text() == "Cancel"
        row.action.click()  # Cancel
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _kill_install(page)
    assert "Cancelled before it finished" in row.status.text()  # 2026-11-03: not "Installed"
    assert row.action.text() == "Try again" and not done.exists()


def test_a_finished_install_is_marked_done_and_offers_the_model(qtbot, tmp_path, monkeypatch):
    scripts, synced = _fake_installs(monkeypatch, tmp_path)
    win, page, installed = _setup_page(qtbot, tmp_path, monkeypatch)
    row, model = page.rows["voices"], page.rows["voice_model"]
    scripts["qwen3tts"] = "print('installed')"
    try:
        row.action.click()
        installed["qwen3tts"] = True
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _kill_install(page)
    assert row.ok and row.status.text() == "Installed." and row.action.isHidden()
    assert (tmp_path / "qwen3tts.ok").read_text() == "ok\n"  # finished: written only now
    assert model.action.text() == "Download" and not model.action.isHidden()
    assert synced == ["qwen3tts"]
    assert "\ninstalled" in (tmp_path / "logs" / "setup.log").read_text(encoding="utf-8")


def test_pictures_install_their_engine_first_even_after_a_cancelled_install(
    qtbot, tmp_path, monkeypatch
):
    import steno_dictation.tts.worker as worker
    from steno_dictation.service import installer

    scripts, synced = _fake_installs(monkeypatch, tmp_path)
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    scripts["imagegen"] = "print('ok')"
    monkeypatch.setattr(worker, "engine_python", lambda engine: tmp_path / "no-python.exe")
    try:
        page.rows["pictures"].action.click()  # optional pictures: the engine first
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
        assert synced == ["imagegen"]

        # its Python exists, but the install was cancelled: the engine again, not the model
        (tmp_path / "python.exe").write_bytes(b"")
        monkeypatch.setattr(worker, "engine_python", lambda engine: tmp_path / "python.exe")
        monkeypatch.setattr(installer, "INSTALLED", True)
        monkeypatch.setattr(installer, "engine_done_file", lambda engine: tmp_path / "none.ok")
        page.rows["pictures"].action.click()
        qtbot.waitUntil(lambda: page._proc is None, timeout=20000)
    finally:
        _kill_install(page)
    assert synced == ["imagegen", "imagegen"]


def _fake_pull(monkeypatch, fail=False) -> list[str]:
    """A writer download that reports 50% and runs until cancelled (or fails at once, as
    when Ollama has stopped); returns the models asked for."""
    from steno_dictation.llm.base import LLMUnavailable
    from steno_dictation.service import installer

    pulls = []

    def pull(name, on_progress, host=None, cancelled=lambda: False):
        pulls.append(name)
        if fail:
            raise LLMUnavailable("Ollama isn't running. Start it, then try again.")
        on_progress("pulling manifest", None)
        on_progress("downloading", 0.5)
        deadline = time.time() + 10
        while not cancelled() and time.time() < deadline:
            time.sleep(0.01)

    monkeypatch.setattr(installer, "pull_model", pull)
    return pulls


def _writer_row(qtbot, tmp_path, monkeypatch):
    """Set up with Ollama running and the writer not downloaded yet, on a computer without a
    graphics card (not this one: the writer recommended depends on the card)."""
    from steno_dictation.service.system import Hardware

    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    win.state.system.hw = Hardware("Windows", "cpu", 8, 16, 32.0, ())
    win.state.system.ollama = OllamaStatus(True, "http://127.0.0.1:11434", version="0.12.0")
    page.refresh()
    return win, page, page.rows["writer"]


def test_setup_without_a_card_ollama_or_space_says_so_and_links_the_downloads(
    qtbot, tmp_path, monkeypatch
):
    import steno_dictation.service.preflight as pf
    from steno_dictation.gui.pages.setup import DRIVER_URL, OLLAMA_URL
    from steno_dictation.service.system import Hardware

    monkeypatch.setattr(pf, "_free_gb", lambda path: 5.0)
    opened = _opened_urls(monkeypatch)
    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    win.state.system.hw = Hardware("Windows", "cpu", 8, 16, 32.0, ())
    win.state.system.ollama = OllamaStatus(False, "http://127.0.0.1:11434")
    page.refresh()
    assert "No NVIDIA graphics card" in page.rows["gpu"].status.text()
    disk = page.rows["disk"]
    assert not disk.ok and "5 GB free" in disk.status.text() and "Free some space" in \
        disk.status.text()  # fmt: skip
    page.rows["ollama"].action.click()  # Get Ollama: the download page, in the browser
    assert opened == [OLLAMA_URL]
    opened.clear()
    page.rows["gpu"].extra.click()  # no card found: it may only be a missing driver
    assert opened == [DRIVER_URL]


def test_setup_downloads_the_writer_only_when_clicked_and_cancel_stops_it(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.service import installer

    pulls = _fake_pull(monkeypatch)
    win, page, row = _writer_row(qtbot, tmp_path, monkeypatch)
    name, _ = installer.recommended_writer(0)
    assert page.rows["ollama"].ok and "0.12.0" in page.rows["ollama"].status.text()
    assert row.action.text() == "Download" and not pulls
    row.action.click()
    qtbot.waitUntil(lambda: row.status.text() == "downloading: 50%", timeout=20000)
    assert row.bar.value() == 500 and row.action.text() == "Cancel" and pulls == [name]
    row.action.click()  # Cancel
    qtbot.waitUntil(lambda: page._pull is None, timeout=20000)
    assert row.bar.isHidden() and "Cancelled before it finished" in row.status.text()


def test_a_failed_writer_download_offers_to_try_again_or_a_cloud_writer(
    qtbot, tmp_path, monkeypatch
):
    _fake_pull(monkeypatch, fail=True)
    win, page, row = _writer_row(qtbot, tmp_path, monkeypatch)
    row.action.click()
    qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    assert not row.ok and "isn't running" in row.status.text()
    assert row.action.text() == "Try again" and row.extra.text() == "Use a cloud writer…"
    row.extra.click()
    assert win.current_page is win.pages["settings"]


def test_a_dropped_writer_download_says_the_download_stopped(qtbot, tmp_path, monkeypatch):
    """Not "the script writer returned an error": nothing was being written."""
    from steno_dictation.llm.base import LLMError
    from steno_dictation.service import installer

    def dropped(*_, **__):
        raise LLMError("The download kept stopping. Check the internet connection.")

    monkeypatch.setattr(installer, "pull_model", dropped)
    _win, page, row = _writer_row(qtbot, tmp_path, monkeypatch)
    row.action.click()
    qtbot.waitUntil(lambda: page._pull is None, timeout=5000)
    assert "The download kept stopping" in row.status.text()
    assert "instead of a reply" not in row.status.text()


KEY = "sk-ant-" + "a1b2c3d4" * 4  # an API key, in a problem's details


def _problem_dialog(qtbot, tmp_path, monkeypatch):
    """A window and a ProblemDialog with details (holding a key), a warning, and a run log."""
    from PySide6.QtWidgets import QPushButton

    import steno_dictation.service.report as report_mod
    from steno_dictation.gui.problems import ProblemDialog

    monkeypatch.setattr(report_mod, "LOG_DIR", tmp_path / "logs")
    log = tmp_path / "run.log"
    log.write_text("run log", encoding="utf-8")
    win = make_window(qtbot, tmp_path)
    dlg = ProblemDialog(win, "The run stopped", "The voice engine stopped.",
                        details=f"Traceback (most recent call last):\nkey={KEY}",
                        warnings=("No graphics card.",), log_path=log,
                        job_dir=win.state.output_dir())  # fmt: skip
    qtbot.addWidget(dlg)
    buttons = {b.text(): b for b in dlg.findChildren(QPushButton)}
    return win, dlg, buttons, log


def test_problem_dialog_says_it_plainly_with_details_copy_and_the_log(qtbot, tmp_path, monkeypatch):
    """2026-11-01: problems in plain words; details, the run log, and a report (keys masked)
    are one click away."""
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QLabel

    opened = _opened_urls(monkeypatch)
    win, dlg, buttons, log = _problem_dialog(qtbot, tmp_path, monkeypatch)
    shown = " ".join(lb.text() for lb in dlg.findChildren(QLabel))
    assert "The voice engine stopped." in shown and "• No graphics card." in shown
    assert dlg.text.isHidden()
    buttons["Technical details"].click()
    assert not dlg.text.isHidden() and "Traceback" in dlg.text.toPlainText()
    buttons["Copy details"].click()
    copied = QGuiApplication.clipboard().text()
    assert "Traceback" in copied and KEY not in copied  # keys are masked
    buttons["Open the run log"].click()
    assert opened == [log]


def test_problem_dialog_saves_a_report_with_keys_masked_and_shows_it(qtbot, tmp_path, monkeypatch):
    import zipfile

    from PySide6.QtWidgets import QFileDialog

    opened = _opened_urls(monkeypatch)
    win, dlg, buttons, log = _problem_dialog(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    buttons["Report a problem…"].click()  # cancelled: nothing saved
    assert opened == []
    out = tmp_path / "reports" / "problem.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    buttons["Report a problem…"].click()
    assert opened == [out.parent]  # shown in Explorer
    with zipfile.ZipFile(out) as z:
        problem = z.read("problem.txt").decode("utf-8")
    assert "Traceback" in problem and KEY not in problem


def test_a_report_that_cant_be_saved_says_why(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QLabel

    import steno_dictation.service.report as report_mod
    from steno_dictation.gui.problems import ProblemDialog

    win, dlg, buttons, log = _problem_dialog(qtbot, tmp_path, monkeypatch)
    out = tmp_path / "reports" / "problem.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(report_mod, "make_report", full)
    buttons["Report a problem…"].click()
    (failed,) = [d for d in dlg.findChildren(ProblemDialog)
                 if d.windowTitle() == "Couldn't save the report"]  # fmt: skip
    assert any("The disk is full" in lb.text() for lb in failed.findChildren(QLabel))
    failed.close()


def test_common_fixes_opens_troubleshooting_and_closes_the_problem(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.pages.help import TOPICS

    win, dlg, buttons, log = _problem_dialog(qtbot, tmp_path, monkeypatch)
    dlg.open()
    buttons["Common fixes"].click()
    help_page = win.pages["help"]
    assert win.current_page is help_page and not dlg.isVisible()
    assert help_page.topics.currentRow() == [t[0] for t in TOPICS].index("troubleshooting")


def _library_take(win) -> Take:
    """An off-pace recording (no video, no report) and a job summary, listed in the Library."""
    take = Take(win.state.output_dir() / "recordings" / "qa-1-225wpm")
    take.details.mkdir(parents=True)
    take.wav.write_bytes(b"")
    take.answer_key.write_text("Q. Hello?\nA. Hi.\n", encoding="utf-8")
    take.result.write_text(json.dumps({
        "target_wpm": 225, "nominal_wpm": 231.0, "duration_s": 300.0, "words": 1155,
        "method": "syllabic", "passed": False, "timeline": {"max_abs_dev_pct": 14.0}}))  # fmt: skip
    (win.state.output_dir() / "summary.md").write_text("# Summary\n", encoding="utf-8")
    win.navigate("results")
    return take


def test_library_says_off_pace_and_opens_the_recordings_files(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    take = _library_take(win)
    page = win.pages["results"]
    assert page.table.item(0, 2).text() == "231 NCRA (target 225)"
    assert page.table.item(0, 3).text() == "Off pace, up to 14.0% off"
    assert not page.video_btn.isEnabled()  # no video was made
    page.key_btn.click()
    page.report_btn.click()  # no report.md: nothing opens
    page.folder_btn.click()
    summary = next(b for b in page.findChildren(QPushButton) if b.text() == "Open the job summary")
    summary.click()
    assert opened == [take.answer_key, take.folder, win.state.output_dir() / "summary.md"]


def test_library_player_shows_the_position_and_play_or_pause(qtbot, tmp_path):
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QMediaPlayer

    win = make_window(qtbot, tmp_path)
    take = _library_take(win)
    page = win.pages["results"]
    page.play_btn.click()
    player = page._player.player
    assert player.source() == QUrl.fromLocalFile(str(take.wav))
    player.durationChanged.emit(125_000)
    player.positionChanged.emit(65_000)
    assert page.slider.maximum() == 125_000 and page.time.text().startswith("1:05 / ")
    player.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PlayingState)
    assert page.play_btn.text() == "Pause"
    player.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PausedState)
    assert page.play_btn.text() == "Play"


def test_library_hands_a_recording_to_grade_and_a_new_job_lets_go_of_it(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    take = _library_take(win)
    page = win.pages["results"]
    page.play_btn.click()
    player = page._player.player
    page.grade_btn.click()
    assert win.current_page is win.pages["grade"]
    assert win.pages["grade"].recording.currentData() == str(take.folder)
    win.new_btn.click()  # a new job: the player lets go of the old take
    assert player.source().isEmpty() and page.table.rowCount() == 0


def test_review_compare_and_open_an_earlier_script(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    win = make_window(qtbot, tmp_path)
    d = _draft(win, "qa-1")
    page = win.pages["review"]
    page.compare_btn.click()
    assert [v.path for v in win.viewers() if v is not page.viewer] == [d / "script.txt"]

    other = tmp_path / "elsewhere" / "script.txt"
    other.parent.mkdir()
    other.write_text("Q. From elsewhere?\nA. Yes.\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(other), ""))
    page.earlier_btn.click()
    assert page.viewer.path == other and "earlier script" in page.list.currentItem().text()
    assert page.record_btn.isVisibleTo(page)

    page.viewer.text.setPlainText("Q. Edited, not saved?\n")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    earlier = page.list.currentItem()
    page.list.setCurrentRow(0)  # qa-1: keep the edits instead
    assert page.viewer.path == other and page.list.currentItem() is earlier
    assert "Edited" in page.viewer.text.toPlainText()


def _grade_with_key_file(qtbot, tmp_path, monkeypatch):
    """The Grade page with an answer key file picked; returns (page, key, picked): files put
    in ``picked`` are what the next open-file dialog answers (then Cancel)."""
    from PySide6.QtWidgets import QFileDialog

    key = tmp_path / "keys" / "Fire drill answer key.txt"
    key.parent.mkdir()
    key.write_text("Q. Where were you?\nA. At home.\n", encoding="utf-8")
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    win.navigate("grade")
    picked = [str(key)]
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        lambda *a, **k: (picked.pop(0) if picked else "", ""))  # fmt: skip
    _choose_another_key(page)
    return page, key, picked


def _choose_another_key(page) -> None:
    """Grade's "Another answer key file…" choice, as a person picks it."""
    from steno_dictation.gui.pages.grade import OTHER_KEY

    page.recording.setCurrentIndex(page.recording.findData(OTHER_KEY))
    page.recording.activated.emit(page.recording.currentIndex())


def _problems(page, title):
    from steno_dictation.gui.problems import ProblemDialog

    found = [d for d in page.findChildren(ProblemDialog) if d.windowTitle() == title]
    for d in found:
        d.close()
    return found


def test_grade_against_an_answer_key_file(qtbot, tmp_path, monkeypatch):
    page, key, picked = _grade_with_key_file(qtbot, tmp_path, monkeypatch)
    assert page.recording.currentText() == "Fire drill (answer key file)"
    assert page.rec_info.isHidden()  # a key file doesn't know its speed or kind
    assert not page.grade_btn.isEnabled() and "transcript" in page.why_not.text()
    _choose_another_key(page)  # cancelled: back to the key picked before
    assert page.recording.currentData() == str(key)
    attempt = tmp_path / "transcript.txt"
    attempt.write_text("Q. Where were you?\nA. At home.\n", encoding="utf-8")
    picked.append(str(attempt))
    page._open_file()
    assert page.transcript.toPlainText() == "Q. Where were you?\nA. At home.\n"
    page.grade_btn.click()
    assert page._grade.errors == 0 and "100.0%, passed" in page.score.text()


def test_a_transcript_that_cant_be_opened_says_so(qtbot, tmp_path, monkeypatch):
    page, _, _ = _grade_with_key_file(qtbot, tmp_path, monkeypatch)
    page.load_file(tmp_path / "transcript.odt")
    qtbot.waitUntil(lambda: bool(_problems(page, "Couldn't open the transcript")), timeout=10000)
    assert page.transcript.toPlainText() == ""


def test_an_answer_key_gone_since_it_was_picked_says_so(qtbot, tmp_path, monkeypatch):
    page, key, _ = _grade_with_key_file(qtbot, tmp_path, monkeypatch)
    page.transcript.setPlainText("Q. Where were you?\nA. At home.\n")
    key.unlink()
    page.grade_btn.click()
    assert _problems(page, "Couldn't read the answer key") and page.result.isHidden()


def test_a_grade_that_cant_be_saved_says_so_and_can_be_saved_again(qtbot, tmp_path, monkeypatch):
    from steno_dictation.grading import history

    win = make_window(qtbot, tmp_path)
    page = _graded(win, tmp_path, n=0)
    page.transcript.setPlainText("Q. Where were you on the night of the fire?\nA. Home.")
    page.run_grade()
    save = history.save

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(history, "save", full)
    page.save_btn.click()
    assert _problems(page, "Couldn't save the result")
    assert page.save_btn.isEnabled() and page.open_saved.isHidden() and not history.attempts()
    monkeypatch.setattr(history, "save", save)
    page.save_btn.click()
    assert page.save_btn.text() == "Saved" and not page.open_saved.isHidden()
    assert len(history.attempts()) == 1


def test_a_saved_grades_printable_copy_opens_and_tagging_a_deleted_one_is_harmless(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.grading import history

    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    page = _graded(win, tmp_path)
    page.open_saved.click()
    (a,) = history.attempts()
    assert opened == [a.graded_view]
    history.delete(a.folder)  # deleted in Progress meanwhile
    page.tags._buttons["Serious"].setChecked(True)
    assert history.attempts() == [] and not _problems(page, "Couldn't save the result")


def _settings(qtbot, tmp_path, monkeypatch):
    """The Settings page after the startup probe; returns (window, page, refreshes asked)."""
    win = make_window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: not win.state.system.busy, timeout=20000)  # the startup probe
    refreshed = []
    monkeypatch.setattr(win.state.system, "refresh", lambda: refreshed.append(1))
    return win, win.pages["settings"], refreshed


def test_settings_shows_what_it_found_on_the_computer(qtbot, tmp_path, monkeypatch):
    from steno_dictation.llm.ollama import OllamaModel
    from steno_dictation.service.system import Hardware

    win, page, _ = _settings(qtbot, tmp_path, monkeypatch)
    sysinfo = win.state.system
    sysinfo.hw = Hardware("Windows", "Test CPU", 8, 16, 32.0, (), gpu_note="no NVIDIA driver")
    sysinfo.ollama = OllamaStatus(
        True, "h", version="0.12.0", models=(OllamaModel("gemma4:e4b", 1, "4B", "Q4", "gemma"),)
    )
    sysinfo.keys = {"anthropic": False}
    sysinfo.updated.emit()
    text = page.computer.text()
    assert "none usable (no NVIDIA driver)" in text
    assert "<b>Script writer on this computer</b>: Ollama 0.12.0, with gemma4:e4b" in text
    assert page.keys.text() == "Claude (Anthropic): no key · OpenAI: no key"


def test_settings_saves_an_api_key_only_when_it_looks_right(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit

    win, page, refreshed = _settings(qtbot, tmp_path, monkeypatch)
    good = "sk-ant-" + "k" * 32
    notes = []

    def paste(dlg):
        entry, box = dlg.findChildren(QLineEdit)[0], dlg.findChildren(QDialogButtonBox)[0]
        assert entry.echoMode() == QLineEdit.EchoMode.Password
        entry.setText("sk-proj-wrongprovider")
        box.accepted.emit()  # Save
        notes.append(" ".join(lb.text() for lb in dlg.findChildren(QLabel)))
        entry.setText(good)
        box.accepted.emit()
        return dlg.result()

    monkeypatch.setattr(QDialog, "exec", paste)
    page.key_btns["anthropic"].click()
    assert "doesn't look like a Claude key" in notes[0]
    keys_file = tmp_path / "keys.env"  # STENO_KEYS_FILE (the fixture): never the real one
    assert f"ANTHROPIC_API_KEY={good}" in keys_file.read_text(encoding="utf-8")
    assert "sk-proj-wrongprovider" not in keys_file.read_text(encoding="utf-8")
    assert refreshed == [1]  # the key list is checked again


def test_cancelling_the_key_window_saves_nothing(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    win, page, refreshed = _settings(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(QDialog, "exec", lambda dlg: 0)  # Cancel
    assert not page.ask_key("openai", "OpenAI")
    keys_file = tmp_path / "keys.env"
    assert not keys_file.exists() or not re.search(
        r"^OPENAI_API_KEY=", keys_file.read_text(encoding="utf-8"), re.M)  # fmt: skip
    assert refreshed == []


def test_settings_checks_the_computer_when_shown_only_if_not_checked_yet(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.service.system import Hardware

    win, page, refreshed = _settings(qtbot, tmp_path, monkeypatch)
    win.state.system.hw = Hardware("Windows", "Test CPU", 8, 16, 32.0, ())
    page.shown()  # already checked: nothing to do
    assert refreshed == []
    win.state.system.hw = None
    page.shown()  # not probed yet: probes
    assert refreshed == [1]


def test_settings_say_where_the_keys_file_goes_and_open_its_folder(qtbot, tmp_path, monkeypatch):
    from steno_dictation.credentials import TEMPLATE

    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    keys_file = tmp_path / "keys.env"  # STENO_KEYS_FILE (the fixture): never the real one
    assert str(keys_file) in page.keys_file_note.text()
    page.keys_folder_btn.click()  # missing: made, with the instructions and no keys
    assert keys_file.read_text(encoding="utf-8") == TEMPLATE
    assert opened == [tmp_path]
    keys_file.write_text("mine\n", encoding="utf-8")
    page.keys_folder_btn.click()  # there: left alone
    assert keys_file.read_text(encoding="utf-8") == "mine\n"


def _settings_button(page, text):
    from PySide6.QtWidgets import QPushButton

    return next(b for b in page.findChildren(QPushButton) if b.text() == text)


def test_settings_theme_and_commercial_use_are_app_choices(qtbot, tmp_path):
    from steno_dictation.gui.theme import THEME

    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    try:
        page.theme_group.button(2).click()
        qtbot.waitUntil(lambda: THEME.palette.name == "dark", timeout=10000)  # in a moment
        assert win.state.settings["theme"] == "dark"
        page.theme_group.button(1).click()
        qtbot.waitUntil(lambda: THEME.palette.name == "light", timeout=10000)
        assert win.state.settings["theme"] == "light"
    finally:
        THEME.apply("light")
    page.commercial.setChecked(True)
    assert win.state.settings["commercial"] is True


def test_settings_shows_the_job_file_and_whether_anything_is_missing(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit

    win = make_window(qtbot, tmp_path)
    shown = []
    monkeypatch.setattr(QDialog, "exec", lambda dlg: shown.append(
        (dlg.findChildren(QPlainTextEdit)[0].toPlainText(),
         [lb.text() for lb in dlg.findChildren(QLabel)])))  # fmt: skip
    _settings_button(win.pages["settings"], "View the job file").click()
    assert "a warehouse fire" in shown[0][0] and "✓ Nothing is missing." in shown[0][1][0]


def test_settings_opens_the_jobs_folder_making_it_first(qtbot, tmp_path, monkeypatch):
    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    _settings_button(win.pages["settings"], "Open the folder").click()
    assert opened == [tmp_path / "outputs" / "jobs"] and opened[0].is_dir()


def test_settings_plays_the_chime_even_with_sounds_off(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    played = []
    monkeypatch.setattr(win.chimes, "play", lambda name: played.append(
        (name, win.chimes.enabled())))  # fmt: skip
    _settings_button(win.pages["settings"], "Play it").click()
    assert played == [("done", True)] and not win.state.settings.get("sounds")


def test_settings_from_a_hand_edited_file_fall_back_to_the_defaults(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["settings"]
    page.keep_days.setValue(30)
    win.state.settings["keep_days"] = "soon"
    page.restore_settings({})
    assert page.keep_days.value() == 180


def _progress(qtbot, tmp_path, n=3):
    """Progress with ``n`` saved results (``_saved_attempts``); returns (window, page, rows)."""
    rows = _saved_attempts(n)
    win = make_window(qtbot, tmp_path)
    win.navigate("progress")
    return win, win.pages["progress"], rows


def test_progress_charts_the_results_and_hover_tells_about_one(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QDateTime, QPointF
    from PySide6.QtWidgets import QToolTip

    from steno_dictation.gui.pages.progress import summary

    win, prog, rows = _progress(qtbot, tmp_path)
    assert "most common" not in summary([rows[0]])  # a perfect result: no common error
    assert prog.table.rowCount() == 3 and prog.chart.series()
    x_axis = prog.chart.axes()[0]
    assert x_axis.min().daysTo(x_axis.max()) == 2  # three days apart: no padding needed

    tips = []
    monkeypatch.setattr(QToolTip, "showText", lambda pos, text, *a: tips.append(text))
    monkeypatch.setattr(QToolTip, "hideText", lambda: tips.append(None))
    first = rows[0]
    prog._hover(QPointF(QDateTime(first.when).toMSecsSinceEpoch(), first.accuracy), True)
    assert "200wpm Q&A Fire Drill" in tips[0] and "100.0% · 0 errors · passed" in tips[0]
    assert "Tags: Serious" in tips[0] and "Feeling: 7/10" in tips[0]
    prog._hover(QPointF(0, 0), False)
    assert tips[-1] is None


def test_progress_opens_the_picked_results_graded_copy(qtbot, tmp_path, monkeypatch):
    opened = _opened_urls(monkeypatch)
    win, prog, rows = _progress(qtbot, tmp_path)
    prog.table.selectRow(0)  # newest first
    prog.open_btn.click()
    assert opened == [rows[2].graded_view]


def test_progress_exports_the_results_unless_cancelled(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPushButton

    win, prog, rows = _progress(qtbot, tmp_path)
    export = next(b for b in prog.findChildren(QPushButton) if b.text() == "Export…")
    out = tmp_path / "exported" / "results.csv"
    out.parent.mkdir()
    answers = ["", str(out)]
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a, **k: (answers.pop(0), ""))  # fmt: skip
    export.click()  # cancelled
    assert not out.exists()
    export.click()
    qtbot.waitUntil(export.isEnabled, timeout=20000)
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 4 and "200wpm Q&A Fire Drill" in lines[1]


def test_progress_edits_a_double_clicked_result_and_only_one_at_a_time(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QDialogButtonBox

    from steno_dictation.gui.grading_widgets import EditResult
    from steno_dictation.gui.pages.progress import NOTE

    win, prog, rows = _progress(qtbot, tmp_path)
    edits = []

    def edit(dlg):
        edits.append(dlg.attempt.folder)
        dlg.note.setPlainText("  tired after work  ")
        box = dlg.findChildren(QDialogButtonBox)[0]
        box.button(QDialogButtonBox.StandardButton.Save).click()
        return dlg.result()

    monkeypatch.setattr(EditResult, "exec", edit)
    prog.table.cellDoubleClicked.emit(1, 0)  # the middle result
    assert edits == [rows[1].folder]
    assert prog.table.item(1, NOTE).text() == "tired after work"
    prog.table.selectAll()
    prog.edit_selected()  # several picked: Edit is for one result
    assert edits == [rows[1].folder] and not prog.edit_btn.isEnabled()


def test_progress_tag_menu_shows_and_changes_the_picked_results_tags(qtbot, tmp_path):
    from steno_dictation.grading import history

    win, prog, rows = _progress(qtbot, tmp_path, n=2)
    prog.table.selectRow(1)  # the older one, tagged Serious
    prog.tag_menu.aboutToShow.emit()
    acts = {a.text(): a for a in prog.tag_menu.actions() if a.text()}
    assert list(acts) == ["Serious", "Not serious", "Manage tags…"]
    assert acts["Serious"].isChecked() and not acts["Not serious"].isChecked()
    acts["Not serious"].trigger()
    assert history.attempts()[0].tags == ("Serious", "Not serious")
    assert prog.selected() == [history.attempts()[0]]  # still selected after the refresh


def test_renaming_a_tag_from_progress_renames_it_on_the_results(qtbot, tmp_path, monkeypatch):
    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import ManageTags

    win, prog, rows = _progress(qtbot, tmp_path, n=2)
    prog.tag_menu.aboutToShow.emit()
    manage = next(a for a in prog.tag_menu.actions() if a.text() == "Manage tags…")

    def rename(dlg):
        dlg.list.item(0).setText("Real try")
        dlg.accept()
        return dlg.result()

    monkeypatch.setattr(ManageTags, "exec", rename)
    manage.trigger()
    assert prog.tag.findData("Real try") > 0 and prog.tag.findData("Serious") < 0
    assert history.attempts()[0].tags == ("Real try",)


def test_progress_says_when_every_result_is_discarded_and_asks_nothing_with_none_picked(
    qtbot, tmp_path, monkeypatch
):
    win, prog, rows = _progress(qtbot, tmp_path, n=2)
    prog.table.selectAll()
    prog.toggle_discard()
    assert prog.table.rowCount() == 0 and "Every result here is discarded" in prog.empty.text.text()
    asked = _answer_questions(monkeypatch)
    prog.delete_selected()  # nothing selected: nothing asked
    assert not asked


def test_a_result_that_cant_be_deleted_leaves_the_rest_of_the_app_working(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.grading import history

    win, prog, rows = _progress(qtbot, tmp_path, n=2)
    asked = _answer_questions(monkeypatch)
    prog.table.selectAll()

    def locked(folder, root=None):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(history, "delete", locked)
    prog.delete_selected()  # asked, then a file in use
    assert len(asked) == 1 and prog.table.rowCount() == 2
    assert [a.folder for a in history.attempts()] == [r.folder for r in rows]


def test_manage_tags_buttons_move_a_tag_and_a_blank_name_is_dropped(qtbot, monkeypatch):
    """(Numbering, moving, and what Delete asks: test_gui_pages.py.)"""
    from PySide6.QtWidgets import QMessageBox, QPushButton

    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import ManageTags

    dlg = ManageTags()
    qtbot.addWidget(dlg)
    buttons = {b.text(): b for b in dlg.findChildren(QPushButton)}

    def names():
        return [dlg.list.item(i).text() for i in range(dlg.list.count())]

    dlg.add_tag()
    dlg.add_tag()
    dlg.list.item(2).setText("   ")  # emptied while renaming: dropped on Save
    dlg.list.setCurrentRow(-1)
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    buttons["Delete"].click()  # nothing picked: nothing happens
    assert not asked and dlg.list.count() == 4
    dlg.list.setCurrentRow(3)
    buttons["Delete"].click()
    assert names()[3] == "New tag 2"  # answered No

    dlg.list.setCurrentRow(0)
    buttons["Up"].click()  # already first
    buttons["Down"].click()
    assert names()[:2] == ["Not serious", "Serious"] and dlg.list.currentRow() == 1
    dlg.accept()
    assert history.tag_names() == ["Not serious", "Serious", "New tag 2"]


def test_the_tag_pickers_manage_button_adds_tags_and_keeps_the_picked_ones(qtbot, monkeypatch):
    from steno_dictation.grading import history
    from steno_dictation.gui.grading_widgets import ManageTags, TagPicker

    picker = TagPicker()
    qtbot.addWidget(picker)
    picker.set_names(history.tag_names())
    picker._buttons["Serious"].setChecked(True)
    changed = []
    picker.changed.connect(lambda: changed.append(1))  # a plain widget signal, not AppState

    def add_exam_day(d):
        d.add_tag().setText("Exam day")
        d.accept()
        return d.result()

    monkeypatch.setattr(ManageTags, "exec", add_exam_day)
    picker.manage.click()
    assert list(picker._buttons) == ["Serious", "Not serious", "Exam day"]
    assert picker.selected() == ["Serious"] and changed == [1]


def test_how_are_you_feeling_dialog(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    from steno_dictation.gui.grading_widgets import FeelingDialog, ask_feeling

    def pick(text):
        def exec_(dlg):
            next(b for b in dlg.findChildren(QPushButton) if b.text() == text).click()
            return dlg.result()

        return exec_

    monkeypatch.setattr(FeelingDialog, "exec", pick("7"))
    assert ask_feeling() == 7
    monkeypatch.setattr(FeelingDialog, "exec", pick("Skip"))
    assert ask_feeling() is None


def test_chime_is_made_once_and_played_through_a_sound_effect(qtbot, tmp_path, monkeypatch):
    """The chime is synthesized into the cache once; playing it never touches a real audio
    device here (the sound effect is a stand-in)."""
    import wave

    import PySide6.QtMultimedia as qtm

    import steno_dictation.gui.sounds as sounds
    from steno_dictation.gui.state import AppState

    monkeypatch.setattr(sounds, "CACHE_DIR", tmp_path / "cache")
    path = sounds.chime_path("done")
    assert path == tmp_path / "cache" / "gui" / "sounds" / "chime-done.wav"
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (1, 44100, 48510)
        frames = w.readframes(w.getnframes())
    peak = max(abs(int.from_bytes(frames[i:i + 2], "little", signed=True))
               for i in range(0, len(frames), 2))  # fmt: skip
    assert 1000 < peak < 0.4 * 32767  # audible but quiet
    made = path.stat().st_mtime_ns
    assert sounds.chime_path("done") == path and path.stat().st_mtime_ns == made  # reused

    class FakeEffect:
        made: list = []

        def __init__(self, parent=None):
            self.plays, self.source, self.volume = 0, None, None
            FakeEffect.made.append(self)

        def setSource(self, url):  # noqa: N802 (Qt naming)
            self.source = Path(url.toLocalFile())

        def setVolume(self, v):  # noqa: N802
            self.volume = v

        def play(self):
            self.plays += 1

    monkeypatch.setattr(qtm, "QSoundEffect", FakeEffect)
    state = AppState(fake_service("done", tmp_path))
    chimes = sounds.Chimes(state)
    chimes.play("done")  # sounds are off by default
    assert FakeEffect.made == []
    state.settings["sounds"] = True
    chimes.play("done")
    chimes.play("done")
    (effect,) = FakeEffect.made
    assert (effect.plays, effect.source, effect.volume) == (2, path, 0.6)

    def no_device(self):
        raise RuntimeError("no audio device")

    monkeypatch.setattr(FakeEffect, "play", no_device)
    chimes.play("done")  # stays silent instead of failing
    chimes.play("step")  # a new effect, same silent failure
    assert len(FakeEffect.made) == 2


def _saved_as(win, tmp_path, monkeypatch) -> Path:
    """The job saved with File → Save as… in a folder of the person's own."""
    from PySide6.QtWidgets import QFileDialog

    saved_as = tmp_path / "elsewhere" / "fire.yaml"
    saved_as.parent.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(saved_as), ""))
    assert win.save_job_as()
    return saved_as


def test_save_as_writes_the_job_where_chosen_unless_cancelled(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    win = make_window(qtbot, tmp_path)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    assert not win.save_job_as() and win.state.dirty  # cancelled
    saved_as = _saved_as(win, tmp_path, monkeypatch)
    assert saved_as.is_file() and "a warehouse fire" in saved_as.read_text(encoding="utf-8")
    assert win.windowTitle().endswith("(fire.yaml)[*]") and not win.state.dirty


def test_autosave_writes_unsaved_changes_to_the_jobs_file(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    saved_as = _saved_as(win, tmp_path, monkeypatch)
    win.state.set(("idea",), "a flooded basement")
    win._autosave()
    assert not win.state.dirty and "flooded basement" in saved_as.read_text(encoding="utf-8")


def test_opening_a_job_with_unsaved_changes_asks_cancel_or_save(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    sb = QMessageBox.StandardButton
    win = make_window(qtbot, tmp_path)
    saved_as = _saved_as(win, tmp_path, monkeypatch)
    other = _job_file(win, tmp_path / "other.yaml", "other-job")
    win.state.set(("idea",), "not saved yet")
    asked = _answer_questions(monkeypatch, sb.Cancel)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(other), ""))
    win.act_open.trigger()  # unsaved changes: Cancel keeps the job
    assert asked == ["Unsaved job"] and win.state.get("idea") == "not saved yet"
    _answer_questions(monkeypatch, sb.Save)
    win.act_open.trigger()  # Save first, then open
    assert "not saved yet" in saved_as.read_text(encoding="utf-8")
    assert win.state.get("name") == "other-job" and win.state.path == other
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    win.act_open.trigger()  # the file dialog cancelled
    assert win.state.path == other


def test_open_recent_lists_jobs_newest_first_and_opens_one(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    win._fill_recent()
    (none,) = win.recent_menu.actions()
    assert none.text() == "(none yet)" and not none.isEnabled()
    saved_as = _saved_as(win, tmp_path, monkeypatch)
    other = _job_file(win, tmp_path / "other.yaml", "other-job")
    win.open_job(other)
    win._fill_recent()
    recent = {a.text().split("   ")[0]: a for a in win.recent_menu.actions()}
    assert list(recent) == ["other", "fire"]  # newest first
    recent["fire"].trigger()
    assert win.state.path == saved_as.resolve() and win.state.get("name") != "other-job"


def test_a_job_file_that_isnt_a_job_says_so_and_the_open_job_stays(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    saved_as = _saved_as(win, tmp_path, monkeypatch)
    bad = tmp_path / "bad.yaml"
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    win.open_job(bad)
    assert _problem_titles(win) == ["Can't open bad.yaml"]
    assert win.state.path.resolve() == saved_as.resolve()


def test_a_full_disk_stops_autosave_quietly_and_save_says_so(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    win = make_window(qtbot, tmp_path)
    saved_as = _saved_as(win, tmp_path, monkeypatch)

    def disk_full(path=None):
        raise OSError(28, "No space left on device")

    win.state.set(("idea",), "changed again")
    monkeypatch.setattr(win.state, "save", disk_full)
    win._autosave()  # quietly tries again later; Save shows the problem
    assert win.state.dirty and _problem_titles(win) == []
    assert not win.save_job()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(saved_as), ""))
    assert not win.save_job_as()
    assert _problem_titles(win) == ["Can't save", "Can't save"]


def test_new_job_answered_save_saves_the_script_edits_and_the_job_first(
    qtbot, tmp_path, monkeypatch
):
    """(Answered No or Discard: test_gui_core.py.)"""
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    name = win.state.get("name")
    d = _draft(win)
    viewer = win.pages["review"].viewer
    viewer.set_path(d / "script.txt")
    viewer.text.setPlainText("Q. Edited?\nA. Yes.\n")
    win.state.set(("idea",), "unsaved idea")
    _answer_questions(monkeypatch, QMessageBox.StandardButton.Save)
    win.new_btn.click()  # Save: the script edit and the job are saved, then a new job
    assert (d / "script.txt").read_text(encoding="utf-8") == "Q. Edited?\nA. Yes.\n"
    assert "unsaved idea" in (d.parent.parent / "job.yaml").read_text(encoding="utf-8")
    assert win.state.get("name") != name and not viewer.modified


def test_new_job_stays_put_when_a_script_edit_cant_be_saved(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    name = win.state.get("name")
    d = _draft(win)
    viewer = win.pages["review"].viewer
    viewer.set_path(d / "script.txt")
    viewer.text.setPlainText("Q. Edited?\nA. Yes.\n")
    monkeypatch.setattr(viewer, "save", lambda: False)  # e.g. the file is open elsewhere
    _answer_questions(monkeypatch, QMessageBox.StandardButton.Save)
    win.new_btn.click()
    assert win.state.get("name") == name and viewer.modified


def test_rename_cancelled_or_to_the_same_name_changes_nothing(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    win = make_window(qtbot, tmp_path)
    name = win.state.get("name")
    win.state._set_dirty(False)
    answers = [0, 1]  # Cancel, then OK with the same name
    monkeypatch.setattr(QInputDialog, "exec", lambda dlg: answers.pop(0))
    win.rename_job()
    win.rename_job()
    assert win.state.get("name") == name and not answers and not win.state.dirty


def test_new_rename_and_open_leave_a_running_job_alone(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    win = make_window(qtbot, tmp_path)
    name = win.state.get("name")
    win.state.locked = True  # a run is going: none of these may touch the job
    asked = _answer_questions(monkeypatch)
    answers = [1]
    monkeypatch.setattr(QInputDialog, "exec", lambda dlg: answers.pop(0))
    try:
        win.new_job()
        win.rename_job()
        win.open_job(_job_file(win, tmp_path / "other.yaml", "other-job"))
    finally:
        win.state.locked = False
    assert not asked and answers == [1] and win.state.get("name") == name


def test_rewriting_scripts_asks_first_and_no_starts_nothing(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    assert not win.start_run(scripts_only=True, regenerate=True)
    assert asked == ["Rewrite scripts?"] and win.state.run.state is RunState.IDLE


def test_making_the_recordings_again_asks_first_and_no_starts_nothing(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(win.state, "start_run", lambda *a: started.append(a) or 1)
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    assert not win.start_run(scripts_only=False, rerecord=True)
    assert asked == ["Make the recordings again?"] and not started
    assert win.start_run(scripts_only=True, rerecord=True)  # only scripts: nothing to replace
    assert asked == ["Make the recordings again?"] and started == [(True, False, True)]


def test_starting_with_unsaved_script_edits_asks_cancel_discard_or_save(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QMessageBox

    sb = QMessageBox.StandardButton
    win = make_window(qtbot, tmp_path)
    d = _draft(win)
    viewer = win.pages["review"].viewer
    viewer.set_path(d / "script.txt")
    viewer.text.setPlainText("Q. Changed?\nA. Yes.\n")
    asked = _answer_questions(monkeypatch, sb.Cancel, sb.Discard, sb.Save)
    assert not win.confirm_start() and viewer.modified  # Cancel
    assert win.confirm_start() and not viewer.modified  # Discard: back to the saved text
    assert viewer.text.toPlainText() == "Q. Hello?\nA. Hi.\n"
    viewer.text.setPlainText("Q. Changed?\nA. Yes.\n")
    assert win.confirm_start() and not viewer.modified  # Save
    assert (d / "script.txt").read_text(encoding="utf-8") == "Q. Changed?\nA. Yes.\n"
    assert asked == ["Unsaved script edits"] * 3


def test_starting_an_invalid_job_says_why_instead_of_crashing(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.set(("name",), "")
    assert win.state.validate()
    assert not win.start_run(scripts_only=True)
    assert _problem_titles(win) == ["Can't start"] and win.state.run.state is RunState.IDLE


def test_a_failed_run_shows_what_went_wrong(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path, mode="fail")
    assert win.start_run(scripts_only=True)
    qtbot.waitUntil(lambda: win.state.run.state is RunState.FAILED, timeout=20000)
    qtbot.waitUntil(lambda: "The run didn't finish" in _problem_titles(win), timeout=5000)
    assert win.act_scripts.isEnabled() and not win.act_stop.isEnabled()


def test_a_long_run_ending_in_the_background_notifies(qtbot, tmp_path, monkeypatch):

    from PySide6 import QtWidgets

    from steno_dictation.service.jobservice import RunInfo

    real = QtWidgets.QSystemTrayIcon

    class FakeTray:
        MessageIcon = real.MessageIcon
        available = True
        made: list = []

        @staticmethod
        def isSystemTrayAvailable():  # noqa: N802 (Qt naming)
            return FakeTray.available

        def __init__(self, icon, parent):
            self.messages, self.shown = [], False
            self.messageClicked = types.SimpleNamespace(connect=lambda fn: None)
            FakeTray.made.append(self)

        def show(self):
            self.shown = True

        def showMessage(self, title, text, icon, ms):  # noqa: N802
            self.messages.append((text, icon))

    monkeypatch.setattr(QtWidgets, "QSystemTrayIcon", FakeTray)
    win = make_window(qtbot, tmp_path)
    assert not win.isActiveWindow()

    def ended(state, scripts_only=False, took=120.0, error=None):
        win._notify_done(RunInfo(state=state, scripts_only=scripts_only, started=1000.0,
                                 finished=1000.0 + took, error=error))  # fmt: skip

    ended(RunState.DONE, took=30)  # a short run: no notification
    assert FakeTray.made == []
    ended(RunState.DONE)
    ended(RunState.DONE, scripts_only=True)
    ended(RunState.FAILED, error="The voice engine stopped.")
    (tray,) = FakeTray.made
    assert tray.shown and tray.messages == [
        ("Your recordings are ready.", real.MessageIcon.Information),
        ("Your scripts are ready.", real.MessageIcon.Information),
        ("The run didn't finish. The voice engine stopped.", real.MessageIcon.Warning),
    ]
    FakeTray.available = False
    ended(RunState.DONE)  # no notification area: nothing to show
    assert len(tray.messages) == 3


def _help_menu_action(win, text):
    menu = next(a.menu() for a in win.menuBar().actions() if a.text() == "&Help")
    return next(a for a in menu.actions() if a.text() == text)


def test_check_for_updates_runs_in_the_background_and_says_what_it_found(
    qtbot, tmp_path, monkeypatch
):
    """(Each answer to "Update available": test_gui_core.py.)"""
    from PySide6.QtWidgets import QMessageBox

    import steno_dictation.gui.background as background
    from steno_dictation.service import updates

    monkeypatch.setattr(updates, "REPO", "example/steno-dictation")  # once it's published
    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    outcomes = [(None, OSError("offline")),
                (updates.Update("1.0.0", "1.2.0", "https://example.com/dl"), None),
                (updates.Update("1.2.0", "1.2.0", "https://example.com/dl"), None)]  # fmt: skip
    monkeypatch.setattr(background, "run_in_background",
                        lambda fn, done: done(*outcomes.pop(0)))  # fmt: skip
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda parent, title, text, *a: told.append(
        text))  # fmt: skip
    asked = _answer_questions(monkeypatch)
    check = _help_menu_action(win, "Check for &updates…")
    for _ in range(3):
        check.trigger()
    assert "Couldn't reach GitHub" in told[0] and "newest version (1.2.0)" in told[1]
    assert asked == ["Update available"] and opened == ["https://example.com/dl"]


def test_help_report_a_problem_asks_where_to_save_it(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    opened = _opened_urls(monkeypatch)
    win = make_window(qtbot, tmp_path)
    picked = []

    def save_as(parent, title, *a, **k):
        picked.append(title)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_as)
    _help_menu_action(win, "Report a &problem…").trigger()  # cancelled: nothing saved
    assert picked == ["Save a problem report"] and opened == []


def project_version() -> str:
    import tomllib

    from steno_dictation import _paths

    text = (_paths.APP_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["project"]["version"]


def test_help_about_says_the_version_and_scripts_arent_fact_checked(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    about = []
    monkeypatch.setattr(QMessageBox, "about", lambda parent, title, text: about.append(text))
    _help_menu_action(win, "&About").trigger()
    assert "not fact-checked" in about[0]
    assert f"</b> {project_version()}<br>" in about[0]  # pyproject.toml's, never an older one


def test_an_unexpected_error_is_said_plainly_and_the_app_goes_on(qtbot, tmp_path):
    from PySide6.QtWidgets import QLabel

    from steno_dictation.gui.problems import ProblemDialog

    win = make_window(qtbot, tmp_path)
    win.show_crash(KeyError("missing"))
    (crash,) = win.findChildren(ProblemDialog)
    assert crash.windowTitle() == "Something went wrong"
    assert "The app keeps running" in " ".join(lb.text() for lb in crash.findChildren(QLabel))
    crash.close()


def _settings_file(**values):
    """Write ``values`` (``layout/page="help"`` → ``layout/page``) to the window settings
    file (``STENO_GUI_SETTINGS``, set by the fixture), as this version's layout."""
    from steno_dictation.gui.app import LAYOUT_VERSION, load_settings

    s = load_settings()
    s.setValue("layout/version", LAYOUT_VERSION)
    for key, value in values.items():
        s.setValue(key.replace("__", "/"), value)
    s.sync()
    return s


def test_a_damaged_settings_file_still_opens_the_window(qtbot, tmp_path):
    from steno_dictation.gui.app import MainWindow
    from steno_dictation.gui.state import AppState

    _settings_file(app__settings="{not json", layout__pages="{not json either",
                   layout__page="no-such-page")  # fmt: skip
    win = MainWindow(AppState(fake_service("done", tmp_path)), restore=True)
    qtbot.addWidget(win)
    assert win.current_page is win.pages["idea"]


def test_saved_page_settings_that_arent_a_pages_are_skipped(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _settings_file(layout__pages=json.dumps({"progress": "not a dict", "gone": {}}),
                   layout__page="help")  # fmt: skip
    win.restore_layout()
    assert win.current_page is win.pages["help"]


def test_a_layout_saved_by_an_older_version_is_ignored(qtbot, tmp_path):
    from steno_dictation.gui.app import LAYOUT_VERSION

    win = make_window(qtbot, tmp_path)
    s = _settings_file(layout__page="grade")
    s.setValue("layout/version", LAYOUT_VERSION - 1)
    s.sync()
    win.restore_layout()
    assert win.current_page is win.pages["idea"]


def test_the_run_log_button_shows_and_hides_the_log_panel(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.show()
    log = win.docks["log"]
    win.runbar.toggle_log.emit()
    assert not log.isHidden()
    win.runbar.toggle_log.emit()
    assert log.isHidden()


def test_reset_layout_closes_compare_panels_and_brings_back_the_default_ones(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.show()
    win.docks["tips"].hide()
    d = _draft(win)
    win.open_compare(d / "script.txt")
    win.reset_layout()
    qtbot.waitUntil(lambda: len(win.viewers()) == 1)
    assert not win.docks["tips"].isHidden()


def test_reset_layout_asks_before_closing_an_edited_compare_panel(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win = make_window(qtbot, tmp_path)
    win.show()
    d = _draft(win)
    viewer = win.open_compare(d / "script.txt").widget()
    viewer.text.setPlainText("Q. Edited in Compare?\n")
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    win.reset_layout()
    qtbot.wait(50)
    assert asked == ["Reset the panels"] and len(win.viewers()) == 2  # kept, with its edit
    win.reset_layout()  # answered Yes
    qtbot.waitUntil(lambda: len(win.viewers()) == 1)


def test_the_system_theme_choice_is_remembered(qtbot, tmp_path):
    from steno_dictation.gui.theme import THEME

    win = make_window(qtbot, tmp_path)
    try:
        win.theme_actions["system"].trigger()
        assert THEME.mode == "system" and win.state.settings["theme"] == "system"
    finally:
        THEME.apply("light")


def test_a_script_folder_that_cant_be_read_doesnt_stop_the_startup_clean_up(
    qtbot, tmp_path, monkeypatch
):
    import steno_dictation.service.scripts as scripts_mod

    win = make_window(qtbot, tmp_path)
    win.pages["settings"].prune.setChecked(True)

    def unreadable(*a, **k):
        raise OSError(13, "Access is denied")

    monkeypatch.setattr(scripts_mod, "prune", unreadable)
    assert win.prune_scripts() == 0


def test_closing_with_a_run_going_can_be_cancelled(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation.gui.state import AppState
    from steno_dictation.service.jobservice import RunInfo

    win = make_window(qtbot, tmp_path)
    win.show()
    running = [True]  # a run is going (only as far as closing can tell)
    real = AppState.run
    monkeypatch.setattr(AppState, "run", property(
        lambda s: RunInfo(state=RunState.RUNNING) if running[0] else real.fget(s)))  # fmt: skip
    asked = _answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    win.close()
    assert asked == ["A job is running"] and win.isVisible()  # kept open
    running[0] = False


def _listening_window(qtbot, tmp_path, monkeypatch):
    """A window that later launches hand their arguments to; returns (window, jobs it was
    asked to open, times it came forward)."""
    import steno_dictation.gui.app as app_mod

    # the process in the name: tmp_path's last part is the same in every parallel pytest, and two
    # of them on one name hand each other's jobs across (false kills in the 2026-11-07 sweep)
    key = f"steno-test-{os.getpid()}-{tmp_path.name}"
    monkeypatch.setattr(app_mod, "_instance_key", lambda: key)
    assert not app_mod._pass_to_running([])  # nothing running yet
    win = make_window(qtbot, tmp_path)
    opened, raised = [], []
    monkeypatch.setattr(win, "open_job", lambda p: opened.append(p))
    monkeypatch.setattr(win, "raise_", lambda: raised.append(1))
    win._instance_server = app_mod._listen_for_others(win)
    return win, opened, raised


def test_the_one_app_name_is_per_windows_user(monkeypatch):
    import steno_dictation.gui.app as app_mod

    monkeypatch.setenv("USERNAME", "noah")
    assert app_mod._instance_key() == "steno-dictation-noah"
    monkeypatch.delenv("USERNAME")
    monkeypatch.delenv("USER", raising=False)
    assert app_mod._instance_key() == "steno-dictation-user"


def test_a_second_launch_hands_its_job_to_the_open_window(qtbot, tmp_path, monkeypatch):
    """Installer audit 2026-11-01: one window at a time (settings, autosave, recent jobs)."""
    import steno_dictation.gui.app as app_mod

    win, opened, raised = _listening_window(qtbot, tmp_path, monkeypatch)
    job = tmp_path / "other.yaml"
    assert app_mod._pass_to_running([str(job)])
    qtbot.waitUntil(lambda: opened == [job], timeout=5000)
    assert raised == [1]  # and the window comes forward first


def test_a_second_launch_without_a_job_or_with_a_garbled_message_only_comes_forward(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtNetwork import QLocalSocket

    import steno_dictation.gui.app as app_mod

    win, opened, raised = _listening_window(qtbot, tmp_path, monkeypatch)
    assert app_mod._pass_to_running([])  # launched again without a file: just come forward
    qtbot.waitUntil(lambda: len(raised) == 1, timeout=5000)
    sock = QLocalSocket()
    sock.connectToServer(app_mod._instance_key())
    assert sock.waitForConnected(1000)
    sock.write(b"not json")
    sock.flush()
    qtbot.waitUntil(lambda: len(raised) == 2, timeout=5000)
    sock.disconnectFromServer()
    assert opened == []


def test_a_second_launch_doesnt_open_its_job_over_a_running_one(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import steno_dictation.gui.app as app_mod

    win, opened, raised = _listening_window(qtbot, tmp_path, monkeypatch)
    win.state.locked = True  # a run is going
    try:
        assert app_mod._pass_to_running([str(tmp_path / "other.yaml")])
        qtbot.waitUntil(lambda: len(raised) == 1, timeout=5000)
    finally:
        win.state.locked = False
    assert opened == []
    (box,) = [b for b in win.findChildren(QMessageBox) if b.windowTitle() == "A job is running"]
    assert "other.yaml can be opened when" in box.text()  # said without blocking
    box.close()


def _fake_windll(calls, last_error=0):
    return types.SimpleNamespace(
        shell32=types.SimpleNamespace(
            SetCurrentProcessExplicitAppUserModelID=lambda app_id: calls.append(app_id)),
        kernel32=types.SimpleNamespace(CreateMutexW=lambda *a: calls.append(a) or 42,
                                       GetLastError=lambda: last_error))  # fmt: skip


@pytest.mark.parametrize("last_error, another", [(0, False), (183, True)])  # ALREADY_EXISTS
def test_windows_identity_holds_the_installers_mutex_and_sees_another_copy(
    monkeypatch, last_error, another
):
    import ctypes

    import steno_dictation.gui.app as app_mod

    calls = []
    monkeypatch.setattr(app_mod, "_mutex", None)
    monkeypatch.setattr(app_mod, "_another_copy", not another)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", _fake_windll(calls, last_error), raising=False)
    app_mod._windows_identity()
    assert calls == [app_mod.APP_ID, (None, False, app_mod.RUNNING_MUTEX)]
    assert app_mod._mutex == 42 and app_mod._another_copy is another


def test_windows_identity_carries_on_where_it_cant_or_neednt_be_set(monkeypatch):
    import ctypes

    import steno_dictation.gui.app as app_mod

    calls = []
    monkeypatch.setattr(app_mod, "_mutex", None)
    monkeypatch.setattr(app_mod, "_another_copy", False)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(), raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    app_mod._windows_identity()  # no such call on this Windows: carry on
    monkeypatch.setattr(ctypes, "windll", _fake_windll(calls), raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    app_mod._windows_identity()  # not Windows: nothing to do
    assert calls == [] and app_mod._mutex is None and app_mod._another_copy is False


def test_qt_warnings_reach_the_log_once_each(monkeypatch, caplog):
    import logging

    from PySide6.QtCore import QtMsgType

    import steno_dictation.gui.app as app_mod

    monkeypatch.setattr(app_mod, "_qt_messages_seen", set())
    with caplog.at_level(logging.INFO, logger="steno.qt"):
        app_mod._log_qt_message(QtMsgType.QtWarningMsg, None, "QFont: bad size")
        app_mod._log_qt_message(QtMsgType.QtWarningMsg, None, "QFont: bad size")  # every repaint
        app_mod._log_qt_message(QtMsgType.QtCriticalMsg, None, "out of handles")
        app_mod._log_qt_message(QtMsgType.QtDebugMsg, None, "chatter")
        app_mod._log_qt_message(QtMsgType.QtInfoMsg, None, "more chatter")
    assert [r.getMessage() for r in caplog.records] == ["QFont: bad size", "out of handles"]


def test_a_failed_autosave_is_logged(qtbot, tmp_path, monkeypatch, caplog):
    import logging

    win = make_window(qtbot, tmp_path)
    state = win.state
    state.path = tmp_path / "job.yaml"
    state.dirty = True

    def full_disk():
        raise OSError("the disk is full")

    monkeypatch.setattr(state, "save", full_disk)
    with caplog.at_level(logging.WARNING, logger="steno.gui"):
        win._autosave()
    assert "autosave failed: the disk is full" in caplog.text


@pytest.fixture
def gui_main(qtbot, tmp_path, monkeypatch):
    """``app.main`` with no real logs, event loop, or Windows calls. Yields a namespace: the
    applog calls made, crash handlers set, windows made, a job file, and ``handed``, the
    arguments given to an open window (set ``open_window`` False for none to be open)."""
    from PySide6.QtWidgets import QApplication

    import steno_dictation.applog as applog
    import steno_dictation.gui.app as app_mod
    from steno_dictation.gui.state import AppState

    ns = types.SimpleNamespace(logging=[], crash_handlers=[], made=[], handed=[],
                               open_window=True)  # fmt: skip
    for name in ("setup", "note_start", "note_closed", "watch_for_hangs",
                 "stop_watching_for_hangs"):  # fmt: skip
        monkeypatch.setattr(applog, name, lambda *a, _n=name: ns.logging.append(_n))
    monkeypatch.setattr(applog, "on_crash", ns.crash_handlers.append)
    monkeypatch.setattr(app_mod, "_windows_identity", lambda: None)
    key = f"steno-main-{os.getpid()}-{tmp_path.name}"
    monkeypatch.setattr(app_mod, "_instance_key", lambda: key)
    monkeypatch.setattr(QApplication, "exec", lambda *a: 0)  # don't block in the event loop

    def pass_to_running(args):
        return ns.open_window and (ns.handed.append(args) or True)

    monkeypatch.setattr(app_mod, "_pass_to_running", pass_to_running)
    real = app_mod.MainWindow

    def window():
        w = real(AppState(fake_service("done", tmp_path)), restore=True)
        qtbot.addWidget(w)
        ns.made.append(w)
        return w

    monkeypatch.setattr(app_mod, "MainWindow", window)
    ns.job = _job_file(types.SimpleNamespace(state=AppState(fake_service("done", tmp_path))),
                       tmp_path / "fire.yaml", "fire-job")  # fmt: skip
    app = QApplication.instance()
    names = app.applicationName(), app.organizationName()
    try:
        yield ns
    finally:
        for w in ns.made:
            w.close()
        app.setApplicationName(names[0])
        app.setOrganizationName(names[1])


def test_main_hands_the_job_to_the_open_window_and_leaves_its_log_alone(gui_main):
    import steno_dictation.gui.app as app_mod

    job = gui_main.job
    assert app_mod.main(["steno-gui", "--debug", str(job)]) == 0
    assert gui_main.handed == [[str(job)]] and gui_main.made == []
    assert gui_main.logging == []  # this launch leaves the open app's log alone


def test_main_opens_its_own_window_with_the_job_logs_and_catches_crashes(gui_main, monkeypatch):
    import steno_dictation.gui.app as app_mod

    gui_main.open_window = False
    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", None)  # pythonw: no console
        assert app_mod.main(["steno-gui", str(gui_main.job)]) == 0
        devnull = sys.stdout
    assert devnull is not None and devnull is not sys.stdout
    devnull.close()
    assert gui_main.logging == ["setup", "note_start", "watch_for_hangs",
                                "stop_watching_for_hangs", "note_closed"]  # fmt: skip
    (win,) = gui_main.made
    assert win.isVisible() and win.state.path == gui_main.job
    assert win.state.get("name") == "fire-job"
    assert gui_main.crash_handlers == [win.show_crash] and win._instance_server.isListening()


def test_main_without_a_job_opens_the_last_one_if_it_is_still_there(gui_main):
    import steno_dictation.gui.app as app_mod

    gui_main.open_window = False
    assert app_mod.main(["steno-gui", str(gui_main.job)]) == 0
    gui_main.made[0].save_layout()  # remembers the open job
    gui_main.made[0].close()
    assert app_mod.main(["steno-gui"]) == 0
    assert gui_main.made[1].state.path == gui_main.job
    gui_main.made[1].close()
    gui_main.job.unlink()  # moved or deleted since: a new job instead
    assert app_mod.main(["steno-gui"]) == 0
    assert gui_main.made[2].state.path is None


def test_main_waits_for_a_copy_still_starting_and_hands_it_the_job(gui_main, monkeypatch):
    """The installer's mutex says another copy is open, but its window isn't listening yet."""
    import steno_dictation.gui.app as app_mod

    tries = []
    monkeypatch.setattr(app_mod, "_another_copy", True)
    monkeypatch.setattr(app_mod, "_pass_to_running",
                        lambda args: tries.append(args) or len(tries) == 3)  # fmt: skip
    monkeypatch.setattr(time, "sleep", lambda s: None)
    assert app_mod.main(["steno-gui", str(gui_main.job)]) == 0
    assert tries == [[str(gui_main.job)]] * 3 and gui_main.made == []
    assert gui_main.logging == []


def test_main_opens_a_window_when_a_starting_copy_never_answers(gui_main, monkeypatch):
    import steno_dictation.gui.app as app_mod

    clock = [0.0]

    def sleep(s):
        clock[0] += s

    monkeypatch.setattr(app_mod, "_another_copy", True)
    monkeypatch.setattr(app_mod, "_pass_to_running", lambda args: False)
    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    assert app_mod.main(["steno-gui"]) == 0
    assert clock[0] >= app_mod.STARTING_WAIT_S and len(gui_main.made) == 1


def _choose_llama(dlg):
    """Browse ideas answered: any type, the llama wedding idea, Use this idea."""
    dlg.kind.setCurrentIndex(0)  # any type
    dlg.search.setText("llama wedding")
    dlg.accept()
    return dlg.DialogCode.Accepted


def test_surprise_me_fills_the_topic_with_an_idea_of_the_jobs_kind(qtbot, tmp_path):
    """2026-12-16: ready-made topics. Surprise me fills the idea with one of the job's kind,
    as one undo step."""
    from steno_dictation.generate import inspirations

    win = make_window(qtbot, tmp_path)
    page, state = win.pages["idea"], win.state
    state.set(("drafts", 0, "category"), "jury_charge")
    assert not page.from_library.isVisibleTo(page)
    page.surprise.click()
    first = state.get("idea")
    pick = inspirations.by_idea(first)
    assert pick and pick.category == "jury_charge"
    assert page.idea.widget.toPlainText() == first  # the box shows it
    assert page.from_library.isVisibleTo(page) and pick.title in page.from_library.text()
    page.surprise.click()
    assert state.get("idea") != first  # never the same one twice in a row
    state.undo()
    assert state.get("idea") == first
    state.undo()
    assert state.get("idea") == "a warehouse fire"  # each Surprise me is its own step
    assert not page.from_library.isVisibleTo(page)


def test_browse_ideas_starts_on_the_jobs_kind_and_searches_and_filters(qtbot, tmp_path):
    from steno_dictation.generate import inspirations
    from steno_dictation.gui.inspire import IdeasDialog

    win = make_window(qtbot, tmp_path)
    dlg = IdeasDialog(["jury_charge"], win.pages["idea"])
    qtbot.addWidget(dlg)
    assert dlg.kind.currentData() == "jury_charge"
    assert dlg.list.count() == len(inspirations.choose(None, "jury_charge"))
    dlg.kind.setCurrentIndex(0)  # any type
    dlg.search.setText("llama wedding")
    assert dlg.list.count() == 1 and dlg.current().id == "llama-wedding-crash"
    assert "llama" in dlg.preview.text() and dlg.note.isVisibleTo(dlg)  # a Q&A idea
    assert "step 2" in dlg.note.text()
    dlg.search.setText("zebra xylophone nothing")
    assert dlg.list.count() == 0 and not dlg.use.isEnabled() and "No ideas" in dlg.count.text()
    dlg.search.clear()
    dlg.tone.setCurrentIndex(dlg.tone.findData("classic"))
    assert {dlg.current().tone} == {"classic"} and dlg.list.count() == len(
        inspirations.choose("classic")
    )
    before = dlg.current()
    dlg.pick_random()
    assert dlg.current() != before
    dlg.reject()


def test_browse_ideas_on_the_topic_step_fills_the_idea_and_cancel_changes_nothing(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.generate import inspirations
    from steno_dictation.gui.inspire import IdeasDialog

    win = make_window(qtbot, tmp_path)
    page, state = win.pages["idea"], win.state
    monkeypatch.setattr(IdeasDialog, "exec", _choose_llama)
    page.browse.click()
    assert inspirations.by_idea(state.get("idea")).id == "llama-wedding-crash"
    state.undo()
    assert state.get("idea") == "a warehouse fire"
    monkeypatch.setattr(IdeasDialog, "exec", lambda self: IdeasDialog.DialogCode.Rejected)
    page.browse.click()
    assert state.get("idea") == "a warehouse fire"  # Cancel changes nothing


def test_quick_start_surprise_follows_its_type_and_browse_switches_the_type(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.generate import inspirations
    from steno_dictation.gui.inspire import IdeasDialog

    quick = make_window(qtbot, tmp_path).pages["quick"]
    quick.kind.setCurrentIndex(quick.kind.findData("literary"))
    quick.surprise.click()
    assert inspirations.by_idea(quick.topic.toPlainText()).category == "literary"
    monkeypatch.setattr(IdeasDialog, "exec", lambda self: IdeasDialog.DialogCode.Rejected)
    quick.browse.click()  # Cancel
    assert inspirations.by_idea(quick.topic.toPlainText()).category == "literary"
    monkeypatch.setattr(IdeasDialog, "exec", _choose_llama)
    quick.browse.click()
    assert quick.kind.currentData() == "qa" and quick.wpm.value() == 225
    assert "llama" in quick.topic.toPlainText()
    quick.topic.undo()  # one edit in the box: Ctrl+Z brings the last topic back
    assert inspirations.by_idea(quick.topic.toPlainText()).category == "literary"


def _locked_to_a_set(qtbot, tmp_path):
    """One 5-minute set at 200 WPM and one recording locked to it; returns (window, the set
    rows, the recording rows)."""
    win = make_window(qtbot, tmp_path)
    sets, takes = win.pages["scripts"].sets, win.pages["audio"].takes
    win.state.set(("drafts",), [{"name": "qa", "category": "qa", "minutes": 5, "wpm": 200,
                                 "count": 1}], "undo")  # fmt: skip
    win.state.set(("variants",), [{"draft": "qa", "wpm_locked": True}], "undo")
    return win, sets, takes


def test_write_says_what_minutes_and_wpm_ask_for_as_it_is_typed(qtbot, tmp_path):
    """2026-12-16: WPM was chosen twice (Write and Voices & speed) with nothing tying them.
    Write says what minutes × WPM asks for."""
    win, sets, takes = _locked_to_a_set(qtbot, tmp_path)
    write_note = sets._notes[0][0]
    assert write_note.text() == (
        "5 minutes at 200 WPM → 1,000 words, counted the NCRA way (1.4 syllables = 1 word). "
        "The writer is asked for about 910 written words, then the script is trimmed to "
        "1,000.")  # fmt: skip
    sets._rows[0]["minutes"].widget.setValue(6)  # live, as it's typed
    assert write_note.text().startswith("6 minutes at 200 WPM → 1,200 words")


def test_a_recording_of_a_set_reads_at_its_wpm_locked_and_follows_it(qtbot, tmp_path):
    win, sets, takes = _locked_to_a_set(qtbot, tmp_path)
    wpm, (note, lock) = takes._rows[0]["wpm"], takes._notes[0]
    assert wpm.value() == 200 and not wpm.widget.isEnabled() and lock.text() == "Unlock"
    assert note.text() == ("200 WPM, the same as the script (written for 5 minutes at 200 WPM "
                           "in step 2, Write script).")  # fmt: skip
    sets._rows[0]["wpm"].widget.setValue(240)  # the set's speed changes: the take follows
    wpm = takes._rows[0]["wpm"]
    assert wpm.value() == 240 and win.state.get("variants") == [{"draft": "qa",
                                                                 "wpm_locked": True}]  # fmt: skip


def test_an_unlocked_recording_far_from_its_scripts_speed_warns_until_locked(qtbot, tmp_path):
    win, sets, takes = _locked_to_a_set(qtbot, tmp_path)
    sets._rows[0]["wpm"].widget.setValue(240)
    wpm, (note, lock) = takes._rows[0]["wpm"], takes._notes[0]
    lock.click()  # unlocked: its own speed, starting from the script's
    assert win.state.get("variants") == [{"draft": "qa", "wpm_locked": False, "wpm": 240}]
    assert wpm.widget.isEnabled() and lock.text() == "Lock" and note.property("tone") == ""
    assert note.text() == "Your own speed. The script was written for 240 WPM."
    wpm.widget.setValue(250)  # 4% off: no warning
    assert note.property("tone") == ""
    wpm.widget.setValue(300)
    assert note.property("tone") == "warn" and note.text() == (
        "⚠ The script was written for 240 WPM (5 minutes, about 1,200 words). At 300 WPM the "
        "recording runs about 4 minutes instead of 5 minutes, and the results may not be what "
        "you expect. Press Lock to read it at the script's speed.")  # fmt: skip
    win.state.validate()
    win.pages["make"]._update()  # its plan says so
    assert "qa at 300 WPM (written for 240)" in win.pages["make"].make_btn.toolTip()
    lock.click()  # locked again: back to the script's speed
    assert win.state.get("variants") == [{"draft": "qa", "wpm_locked": True}]
    assert wpm.value() == 240 and not wpm.widget.isEnabled() and note.property("tone") == ""


def test_a_recording_that_writes_its_own_script_has_no_lock(qtbot, tmp_path):
    win, sets, takes = _locked_to_a_set(qtbot, tmp_path)
    takes._changed(0, "draft", None)  # a script written just for it: its own speed, no lock
    assert win.state.get("variants")[0]["wpm"] == 200 and takes._notes[0][1].isHidden()
    takes._changed(0, "draft", "qa")  # back to the set: locked to it
    assert win.state.get("variants") == [{"draft": "qa", "wpm_locked": True}]


def test_an_older_jobs_recording_follows_its_set_if_at_its_speed(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    sets, takes = win.pages["scripts"].sets, win.pages["audio"].takes
    win.state.set(("drafts",), [{"name": "qa", "wpm": 200}], "undo")
    old = [{"draft": "qa", "wpm": 200}, {"draft": "qa", "wpm": 180, "name": "slow"}]
    win.state.set(("variants",), old, "undo")
    assert not takes._rows[0]["wpm"].widget.isEnabled()  # at the set's speed: locked
    assert takes._rows[1]["wpm"].widget.isEnabled()  # chosen apart from it: kept
    sets._rows[0]["wpm"].widget.setValue(220)
    assert win.state.get("variants") == [
        {"draft": "qa", "wpm_locked": True},
        {"draft": "qa", "wpm": 180, "name": "slow"},
    ]
