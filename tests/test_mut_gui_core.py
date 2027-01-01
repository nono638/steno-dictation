"""The window's core (everything in ``gui/`` but the pages): what the mutation sweep of
2026-12-31 showed no test noticed."""

import os
import types

import pytest
import yaml
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QMessageBox, QPushButton

from gui_helpers import (  # noqa: F401 (isolated: the autouse fixture applies here too)
    _answer_questions,
    _draft,
    _job_file,
    _problem_titles,
    _save,
    _state,
    isolated,
    make_window,
)
from steno_dictation.service import RunState, runpod
from steno_dictation.service.jobservice import RunEvent, RunInfo

SB = QMessageBox.StandardButton
LEFT = Qt.MouseButton.LeftButton


def _defaults(monkeypatch, answer=SB.No) -> list:
    """Each question's default button (what Enter or Space presses), as it's asked."""
    defaults = []
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda parent, title, text, buttons=SB.Yes | SB.No, default=SB.NoButton: (
            defaults.append(default), answer)[1])  # fmt: skip
    return defaults


# --- the job's file and name ---


@pytest.mark.parametrize("unsure", [False, True])
def test_a_job_with_files_isnt_renamed_over_another_job(qtbot, tmp_path, monkeypatch, unsure):
    """``unsure``: Windows can't say whether the two folders are the same one."""
    from PySide6.QtWidgets import QInputDialog

    win = make_window(qtbot, tmp_path)
    win.state.set(("name",), "mine")
    win.state.save()
    theirs = tmp_path / "outputs" / "jobs" / "theirs"
    theirs.mkdir(parents=True)
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda p, title, text: told.append(text))
    monkeypatch.setattr(QInputDialog, "exec", lambda self: 1)
    monkeypatch.setattr(QInputDialog, "textValue", lambda self: "theirs")
    if unsure:
        monkeypatch.setattr(os.path, "samefile", lambda a, b: (_ for _ in ()).throw(OSError()))
    win.rename_job()
    assert win.state.get("name") == "mine" and "already a job called “theirs”" in told[0]


@pytest.mark.parametrize("original", ["alpha", "zulu"])
def test_a_copied_job_folder_is_a_job_of_its_own(qtbot, tmp_path, original):
    """Saving it wrote over the original's job.yaml, whichever name comes first."""
    state = _state(tmp_path)
    copied = tmp_path / "outputs" / "jobs" / "my-copy" / "job.yaml"
    copied.parent.mkdir(parents=True)
    copied.write_text(f"name: {original}\nidea: a fire\n", encoding="utf-8")
    state.open(copied)
    assert state.get("name") == "my-copy" and state.save_target() == copied


@pytest.mark.parametrize("where", ["a/job.yaml", "z/job.yaml", "outputs/jobs/x/a.yaml",
                                   "outputs/jobs/x/z.yaml"])  # fmt: skip
def test_only_a_job_folders_own_file_names_the_job(tmp_path, where):
    from steno_dictation.gui.state import job_folder_name

    path = tmp_path / where
    assert job_folder_name(path.parent / "b" / path.name) is None
    assert job_folder_name(path) is None
    assert job_folder_name(tmp_path / "outputs" / "jobs" / "x" / "job.yaml") == "x"


def test_settings_after_one_that_cant_be_read_are_kept():
    from steno_dictation.gui.state import repair_job

    data = yaml.safe_load("name: x\ninclude: {a: 1}\nguidance: [a]\nidea: a fire\n"
                          "drafts: [{minutes: lots, name: qa}]\nvariants: [{draft: qa}]\n"
                          "llm: {provider: anthropic}\n")  # fmt: skip
    job, left_out = repair_job(data)
    assert left_out == ["guidance", "include", "drafts, number 1: minutes"]
    assert job == {"name": "x", "idea": "a fire", "drafts": [{"name": "qa"}],
                   "variants": [{"draft": "qa"}], "llm": {"provider": "anthropic"}}  # fmt: skip


@pytest.mark.parametrize("changed", [0, 1])
def test_a_script_isnt_kept_because_another_recordings_still_fits(qtbot, tmp_path, changed):
    """Each recording's own script is judged by its own settings, whatever their order."""
    from steno_dictation import layout
    from steno_dictation.jobs import made_from

    state = _state(tmp_path)
    state.set_many({"idea": "a fire", "drafts": [], "variants": [
        {"category": "qa", "wpm": 200}, {"category": "literary", "wpm": 180}]})  # fmt: skip
    job = state.parsed()
    scripts = [path for _, path in state.planned_scripts()]
    for v, path in zip(job.variants, scripts, strict=True):
        path.parent.mkdir(parents=True)
        path.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
        text = made_from(job, v.category, v.length() * v.wpm, v.speakers, v.temperature, 7)
        (path.parent / layout.MADE_FROM).write_text(text, encoding="utf-8")
        os.utime(path, (1, 1))  # from an earlier session
    assert [state.script_status(p) for p in scripts] == ["session", "session"]
    (scripts[changed].parent / layout.MADE_FROM).write_text("idea: a flood\n", encoding="utf-8")
    status = [state.script_status(p) for p in scripts]
    assert status[changed] == "earlier" and status[1 - changed] == "session"


def test_problems_name_the_recording_and_bad_variety_values_are_left_out():
    from steno_dictation.gui.state import friendly, repair_job

    assert friendly("variants[1]: no draft named 'qa'").startswith("Recording 2 ")
    assert friendly("variants[2]: needs a 'script' file or a 'draft'").startswith("Recording 3 ")
    assert friendly("drafts[1]: give it a 'name'").startswith("Set 2 ")
    job, left_out = repair_job({"drafts": [{"name": "a", "temperatures": [0.7, 1]},
                                           {"name": "b", "temperatures": ["hot", 1]}]})  # fmt: skip
    assert left_out == ["drafts, number 2: temperatures"]
    assert job == {"drafts": [{"name": "a", "temperatures": [0.7, 1]}, {"name": "b"}]}


def test_several_settings_change_together_only_when_they_may(qtbot, tmp_path):
    state = _state(tmp_path)
    before = dict(state.job)
    state.set_many({"idea": state.get("idea"), "name": state.get("name")})
    assert not state.dirty and not state.can_undo()  # the same values: no edit
    state.locked = True  # a run is going
    state.set_many({"idea": "another fire"})
    assert state.job == before and not state.dirty
    state.locked = False
    state.set_many({"idea": "another fire", "engine": "kokoro"})
    state.undo()
    assert state.job == before  # one step


def test_autosave_tries_a_locked_file_again_after_a_while(qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.app as app_mod

    win = make_window(qtbot, tmp_path)
    win.state.save()
    win.state.set(("idea",), "typed since")
    now, tries = [1000.0], []
    monkeypatch.setattr(app_mod, "time", types.SimpleNamespace(monotonic=lambda: now[0]))

    def locked():
        tries.append(now[0])
        raise PermissionError("in use")

    monkeypatch.setattr(win.state, "save", locked)
    for now[0] in (1000.0, 1030.0, 1290.0, 1301.0):
        win._autosave()
    assert tries == [1000.0, 1301.0]


# --- the questions before a job goes ---


def _edited_script(win):
    viewer = win.pages["review"].viewer
    viewer.set_path(_draft(win) / "script.txt")
    viewer.text.setPlainText("Q. Edited?\nA. Yes.\n")
    return viewer


@pytest.mark.parametrize("dirty, edited, title", [
    (False, False, None), (True, False, "Unsaved job"), (False, True, "Unsaved script edits"),
    (True, True, "Unsaved changes")])  # fmt: skip
@pytest.mark.parametrize("answer", [SB.Save, SB.Discard, SB.Cancel])
def test_what_isnt_saved_is_asked_about_and_the_answer_is_done(
        qtbot, tmp_path, monkeypatch, dirty, edited, title, answer):  # fmt: skip
    win = make_window(qtbot, tmp_path)
    win.state._set_dirty(False)
    viewer = _edited_script(win) if edited else None
    if dirty:
        win.state.set(("idea",), "typed since")
    asked = _answer_questions(monkeypatch, answer)
    assert win._ok_to_discard() is (answer != SB.Cancel or title is None)
    assert asked == ([title] if title else [])
    saved = win.state.save_target()
    assert saved.exists() == (dirty and answer == SB.Save)
    if edited:
        on_disk = viewer.path.read_text(encoding="utf-8")
        assert ("Edited" in on_disk) == (answer == SB.Save)
        assert ("Edited" in viewer.text.toPlainText()) == (answer != SB.Discard)
        assert viewer.modified == (answer == SB.Cancel)


def test_closing_asks_only_about_what_would_be_lost(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    win.show()
    asked = _answer_questions(monkeypatch, SB.Cancel, SB.No)
    assert not win.close() and asked == ["Unsaved job"] and win.isVisible()
    win.state.save()
    assert win.close() and asked == ["Unsaved job"]  # nothing running, downloading, or unsaved


def test_a_new_job_asks_once_about_script_edits(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    viewer = _edited_script(win)
    asked = _answer_questions(monkeypatch, SB.Discard)
    win.new_job()
    assert asked == ["New job"] and not viewer.modified


def test_a_script_isnt_saved_while_its_locked_and_the_caller_is_told(qtbot, tmp_path):
    """Told it was saved, the window would drop the edits."""
    win = make_window(qtbot, tmp_path)
    viewer = _edited_script(win)
    viewer.set_locked(True)
    assert viewer.save() is False and viewer.modified
    assert "Edited" not in viewer.path.read_text(encoding="utf-8")


def test_dropping_or_replacing_a_script_isnt_what_enter_answers(qtbot, tmp_path, monkeypatch):
    """A second Enter or Space would answer a question nobody has read."""
    win = make_window(qtbot, tmp_path)
    viewer = _edited_script(win)
    other = _draft(win, "qa-2") / "script.txt"
    defaults = _defaults(monkeypatch)
    assert not viewer.set_path(other) and viewer.modified
    viewer.path.write_text("Q. Somebody else's?\nA. Yes.\n", encoding="utf-8")
    assert not viewer.save() and "else's" in viewer.path.read_text(encoding="utf-8")
    assert defaults == [SB.No, SB.No]


def test_resetting_the_panels_keeps_an_edited_script_unless_told(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.app import CompareDock

    win = make_window(qtbot, tmp_path)
    dock = win.open_compare(_draft(win) / "script.txt")
    dock.widget().text.setPlainText("Q. Edited?\nA. Yes.\n")
    defaults = _defaults(monkeypatch)
    win.reset_layout()
    assert win.findChildren(CompareDock) == [dock] and not dock.isHidden()
    assert defaults == [SB.No]


def test_the_script_viewers_buttons_follow_the_edits_and_a_file_it_cant_read_is_said(
        qtbot, tmp_path):  # fmt: skip
    from steno_dictation.gui.script_viewer import script_meta

    win = make_window(qtbot, tmp_path)
    viewer = win.pages["review"].viewer
    first, second = (_draft(win, n) / "script.txt" for n in ("qa-1", "qa-2"))
    assert script_meta(first)["caption"] == "State v. Doe"
    assert script_meta(first.parent.parent / "none" / "script.txt") == {}

    def can():
        return viewer.save_btn.isEnabled(), viewer.revert_btn.isEnabled()

    assert viewer.set_path(first) and can() == (False, False)
    viewer.text.setPlainText("Q. Edited?\nA. Yes.\n")
    assert can() == (True, True)
    viewer.set_locked(True)
    assert not can()[0]
    viewer.set_locked(False)
    assert viewer.save() and can() == (False, False)
    win.show()
    second.unlink()
    second.mkdir()  # can't be read
    assert not viewer.set_path(second) and viewer.path == first
    assert "Edited" in viewer.text.toPlainText()
    assert _problem_titles(win) == ["Can't read the script"]
    assert not viewer.set_path(second, quiet=True) and _problem_titles(win) == []


def test_compare_opens_the_script_asked_for(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    second, first = (_draft(win, n) / "script.txt" for n in ("qa-2", "qa-1"))
    a, b = win.open_compare(second), win.open_compare(first)
    assert a is not b and b.widget().path == first
    assert win.open_compare(second) is a


# --- the window ---


def test_an_update_notice_needs_a_version_and_an_address(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    for found in (None, [], {}, {"latest": "99.0"}, {"url": "https://x"}):  # cut short, say
        win.state.settings["update_found"] = found
        win.state.settings_changed.emit()
        assert win.update_btn.isHidden()
    win.state.settings["update_found"] = {"latest": "v99.0", "url": "https://x"}
    win.state.settings_changed.emit()
    assert not win.update_btn.isHidden() and win.update_btn.text() == "Update available: 99.0"
    win.state.settings["check_updates"] = False
    win.state.settings_changed.emit()
    assert win.update_btn.isHidden()


def test_menu_entries_explain_themselves_when_pointed_at(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    menus = {a.text(): a.menu() for a in win.menuBar().actions()}
    for name, entry in (("&View", "&Reset the panels"), ("&Help", "Report a &problem…")):
        (action,) = [a for a in menus[name].actions() if a.text() == entry]
        assert menus[name].toolTipsVisible() and len(action.toolTip()) > 30


def test_every_menu_entry_leads_where_it_says(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.pages.help import TOPICS
    from steno_dictation.gui.theme import THEME
    from steno_dictation.service import updates

    win = make_window(qtbot, tmp_path)
    menus = {a.text(): a.menu() for a in win.menuBar().actions()}
    view = menus["&View"].actions()
    for i, page in enumerate(win.pages.values()):
        assert view[i].text().replace("&&", "&") == page.title
        assert view[i].shortcut().toString() == (f"Ctrl+{i + 1}" if i < 9 else "")
        view[i].trigger()
        assert win.stack.currentWidget() is page
    shown = []
    monkeypatch.setattr(win.pages["help"], "show_topic", shown.append)
    topics = {title: tid for tid, title, _ in TOPICS}
    for a in menus["&Help"].actions():
        if a.text() in topics:
            a.trigger()
    assert shown == [tid for tid, _, _ in TOPICS]
    assert any("updates" in a.text() for a in menus["&Help"].actions()) == bool(updates.REPO)
    monkeypatch.setattr(THEME, "apply_soon", lambda mode: shown.append(mode))
    for mode in ("light", "dark", "system"):
        win.theme_actions[mode].trigger()
        assert win.state.settings["theme"] == shown[-1] == mode
        assert [m for m, a in win.theme_actions.items() if a.isChecked()] == [mode]


def test_a_new_jobs_recording_is_at_its_scripts_speed(qtbot, tmp_path):
    state = _state(tmp_path)
    state.set(("idea",), "a fire")
    state.set(("drafts", 0, "wpm"), 140)
    assert {v.wpm for v in state.parsed().variants} == {140}


# --- runs ---


@pytest.mark.parametrize("compute", ["local", "runpod"])
def test_only_a_run_that_rents_hands_on_the_rental_choices(qtbot, tmp_path, monkeypatch, compute):
    import steno_dictation.service.compute as where
    import steno_dictation.service.preflight as pf

    monkeypatch.setattr(where, "runpod_only", lambda: False)
    state = _state(tmp_path)
    state.set(("idea",), "a fire")
    assert state.compute() == "local"  # until it's chosen, even if this version can rent
    state.settings["compute"] = compute
    assert state.compute() == state.app_choices()["compute"] == compute
    given, asked = [], []
    monkeypatch.setattr(state, "save_rental_choices", lambda: given.append("choices"))
    monkeypatch.setattr(pf, "check", lambda *a, **k: asked.append(k["rerecord"]))
    monkeypatch.setattr(state.service, "start", lambda *a, **k: given.append("started") or 1)
    state.preflight(False)
    state.start_run(False)
    assert given == (["started"] if compute == "local" else ["choices", "choices", "started"])
    assert asked == [False]  # recordings already made aren't made again


def _bar(qtbot, tmp_path):
    from steno_dictation.gui.runbar import RunBar

    state = _state(tmp_path)
    bar = RunBar(state)
    qtbot.addWidget(bar)

    def show(**kw):
        state.service._info = RunInfo(**kw)
        bar.show_run(state.run)

    return state, bar, show


def test_the_run_bar_says_rented_only_when_a_gpu_is(qtbot, tmp_path):
    _state_, bar, show = _bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.RUNNING, phase="tts", started=1.0)
    for kind in ("item", "llm", "log", "progress", "script", "state", "warning"):
        bar._event(RunEvent(1, kind, {"name": "x", "state": "running"}))
        bar._tick()
        assert "rented" not in bar.panel.detail.text(), kind

    def said(**data):
        bar._event(RunEvent(1, "rental", data))
        return bar.panel.detail.text()

    assert "starting the rented GPU" in said(state="starting", dollars=0.0)
    assert "about $0.30 so far" in said(state="starting", dollars=0.3)  # a second start
    assert "about $0.00 so far" in said(state="working", dollars=0.0)
    assert "about $0.00 so far" in said(state="ended", dollars=0.0)


def test_one_warning_is_one_thing_and_one_step_isnt_counted(qtbot, tmp_path):
    _state_, bar, show = _bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.RUNNING, phase="llm", scripts_only=True, started=1.0)
    assert bar.panel.title.text() == "Writing the scripts"  # not "Step 1 of 1"
    show(run_id=1, state=RunState.DONE, out_dir=tmp_path, warnings=("No videos.",),
         started=1.0, finished=2.0)  # fmt: skip
    assert "with 1 thing to check" in bar.text.text()


def test_the_run_bar_shows_as_many_readings_as_fit(qtbot, tmp_path):
    _state_, bar, show = _bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.RUNNING, phase="tts", started=1.0)
    bar._readings = ["Processor 12%", "Memory 8/32 GB", "Graphics card 40%", "65 °C"]
    bar.show()
    row = bar.bar.layout()
    counts = set()
    for width in range(500, 2400, 7):
        bar.resize(width, bar.height())
        bar._fit_readings()

        def needs(text):
            bar.readings.setText(text)
            widgets = [row.itemAt(i).widget() for i in range(row.count())]
            shown = [w for w in widgets if w is bar.readings or not w.isHidden()]
            m = row.contentsMargins()
            return (m.left() + m.right() + row.spacing() * (len(shown) - 1)
                    + sum(bar.text.minimumWidth() if w is bar.text else w.sizeHint().width()
                          for w in shown))  # fmt: skip

        text = bar.readings.text()
        n = len([t for t in text.split("   ") if t])
        assert bar.readings.isHidden() == (n == 0)
        if n:
            assert needs(text) <= width  # nothing cut off
        if n < 4:
            assert needs("   ".join(bar._readings[: n + 1])) > width  # no room for another
        bar.readings.setText(text)
        counts.add(n)
    assert counts == {0, 1, 2, 3, 4}


# --- Rent a GPU ---


@pytest.fixture
def card(qtbot, tmp_path, monkeypatch):
    """The Rent a GPU card, connected; what it asks RunPod waits in ``card.asked``."""
    from steno_dictation.gui import runpod_card

    asked = []
    monkeypatch.setattr(runpod_card, "run_in_background", lambda fn, done: asked.append(done))
    state = _state(tmp_path)
    state.system.keys = {"runpod": True}
    card = runpod_card.RentedGpuCard(state)
    card.asked = asked
    qtbot.addWidget(card)
    qtbot.addWidget(card.glance)
    return card


def test_every_step_of_renting_has_its_button(card):
    """A button that isn't on the page is a window of its own, never shown."""
    for w in (card.connect_btn, card.recheck, card.choices_box, card.choose_first, card.where):
        assert card.isAncestorOf(w)
    texts = [b.text() for b in card.findChildren(QPushButton)]
    assert "Open runpod.io" in texts and "Open RunPod's API Keys page" in texts


def test_the_choices_offer_every_gpu_and_limit_with_their_prices(card):
    tip = Qt.ItemDataRole.ToolTipRole
    for i, g in enumerate(runpod.GPU_CHOICES.values()):
        assert card.gpu.itemText(i) == g["label"] and card.gpu.itemData(i, tip) == g["tip"]
        assert f"${g['per_hour']:.2f} an hour" in card.gpu.itemText(i)
    assert card.gpu.count() == len(runpod.GPU_CHOICES)
    assert [card.limit.itemText(i) for i in range(card.limit.count())] == [
        "$5 a month", "$10 a month", "$20 a month", "$50 a month", "No limit"]  # fmt: skip


def test_each_rental_choice_is_kept_and_described(card, monkeypatch):
    settings = card.state.settings
    handed_on = []
    monkeypatch.setattr(card.state, "save_rental_choices", lambda: handed_on.append(1))
    assert settings.get("runpod") is None and not card.defaults.isEnabled()
    assert card.defaults_note.text().startswith("In use")
    card.load()
    assert settings.get("runpod") is None and handed_on == []  # only showing them chose nothing
    for widget, value, key in ((card.idle, 60, "idle_s"), (card.max_gpus, 2, "max_gpus"),
                               (card.job_minutes, 45, "job_minutes")):  # fmt: skip
        widget.setValue(value)
        assert settings["runpod"][key] == value
    card.gpu.setCurrentIndex(card.gpu.findData("fastest"))
    card.limit.setCurrentIndex(card.limit.findData(0))
    assert settings["runpod"] == {"gpu": "fastest", "monthly_limit": 0, "idle_s": 60,
                                  "max_gpus": 2, "job_minutes": 45}  # fmt: skip
    assert len(handed_on) == 5
    assert "$1.34 an hour" in card.summary.text() and "no monthly limit" in card.summary.text()
    assert card.defaults.isEnabled() and card.defaults_note.text() == ""
    card.load()  # shown again, not changed
    assert settings["runpod"]["gpu"] == card.gpu.currentData() == "fastest"
    assert len(handed_on) == 6
    card.defaults.click()
    assert settings["runpod"] == runpod.DEFAULTS and "$10 a month" in card.summary.text()


def test_what_the_rent_page_offers_follows_the_connection(card):
    assert card.connect_btn.text() == "Change the key…" and card.recheck.isEnabled()
    assert "still works" in card.recheck.toolTip() and card.choose_first.isHidden()
    assert not card.choices_box.isHidden() and not card.remove.isHidden()
    card.account = runpod.Account(12.5, 0.69, 1)
    card.state.system.keys = {}  # the key was removed in Settings
    card._show()
    assert card.connect_btn.text() == "Connect my RunPod account…"
    assert not card.recheck.isEnabled() and "Connect your account first" in card.recheck.toolTip()
    assert not card.choose_first.isHidden() and card.choices_box.isHidden()
    assert card.remove.isHidden() and card.console.isHidden()
    assert "Not connected" in card.status.text()


def test_the_credit_is_asked_for_when_the_page_opens_not_before(card):
    assert card.asked == [] and "Press Test the connection" in card.status.text()
    card.check_once()
    assert len(card.asked) == 1 and card.status.text() == "Checking with RunPod…"
    card.asked[0](runpod.Account(12.5, 0.0, 0), None)
    assert "$12.50 of credit left" in card.status.text()


def test_a_new_key_isnt_checked_twice(card, monkeypatch):
    from steno_dictation.gui import runpod_card

    def connects(dlg):
        dlg.saved, dlg.account = True, runpod.Account(7.0, 0.0, 0)

    monkeypatch.setattr(runpod_card.ConnectDialog, "exec", connects)
    monkeypatch.setattr(card.state.system, "refresh", lambda: None)
    assert card.connect_account() and "$7.00" in card.status.text()
    card.check_once()  # the page is opened again
    assert card.asked == []


def test_something_running_on_the_account_is_said_and_the_console_offered(card):
    for per_hour, says, console in ((0.69, "costing about $0.69 an hour", True),
                                    (0.0, "Nothing is rented right now", False),
                                    (None, "Pods and Serverless", True)):  # fmt: skip
        card._checked(runpod.Account(12.5, per_hour, 0), None)
        assert says in card.status.text() and card.console.isHidden() != console


def test_only_a_refused_key_is_called_refused(card):
    for kind, says in (("key", "<b>Key not accepted.</b>"), ("offline", "<b>Connected</b>, but:"),
                       ("permission", "<b>Connected</b>, but:")):  # fmt: skip
        card._checked(None, runpod.RunPodError("It says why.", kind))
        assert card.status.text() == f"{says} It says why."


def test_removing_the_runpod_setup_isnt_what_enter_answers(card, monkeypatch):
    defaults = _defaults(monkeypatch)
    card.remove_ours()
    assert defaults == [SB.No] and card.asked == []


@pytest.mark.parametrize("minutes, says", [(1, 5), (5, 15), (20, 50), (60, 150)])
def test_the_rental_note_rounds_the_time_and_says_what_was_spent(card, monkeypatch, minutes, says):
    from steno_dictation.gui.runpod_card import rental_note
    from steno_dictation.service import spend

    spend.add("r", "t", 600, 0.42)
    note = rental_note(card.state, minutes)
    _, dollars = runpod.estimate(minutes, runpod.DEFAULTS)
    assert f"Roughly {says} minutes of GPU time, about ${max(0.05, dollars):.2f}" in note
    assert note.endswith("this month: about $0.42 of your $10 limit.")  # the long version is
    card._show()  # on the Rent a GPU page
    assert "Last run: about $0.42" in card.spent.text()


# --- tags and grades ---


def test_cancelling_manage_tags_changes_no_picked_tag(qtbot, monkeypatch):
    from steno_dictation.grading import history
    from steno_dictation.gui import grading_widgets as gw

    history.save_tag_names(["Serious", "Exam"])
    picker, changes = gw.TagPicker(), []
    qtbot.addWidget(picker)
    picker.set_names(["Serious", "Exam"])
    picker.set_selected(["Exam"])
    picker.changed.connect(lambda: changes.append(1))

    def delete_then_cancel(dlg):
        dlg.list.setCurrentRow(1)
        dlg.delete_selected()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(gw.ManageTags, "exec", delete_then_cancel)
    picker.manage.click()
    assert picker.selected() == ["Exam"] and changes == []
    assert history.tag_names() == ["Serious", "Exam"]


def test_a_rename_taken_back_after_a_failed_save_isnt_made(qtbot, monkeypatch):
    from datetime import datetime

    from steno_dictation.grading import history
    from steno_dictation.gui import grading_widgets as gw
    from steno_dictation.gui import problems

    _save(datetime(2026, 10, 1, 9, 0), tags=("Serious",))
    history.save_tag_names(["Serious", "Exam"])
    dlg = gw.ManageTags()
    qtbot.addWidget(dlg)
    shown = []
    monkeypatch.setattr(problems, "show_problem", lambda *a: shown.append(a[1]))

    def locked(renamed):
        raise PermissionError("tags.json is in use")

    with monkeypatch.context() as m:
        m.setattr(history, "rename_tags", locked)
        dlg.list.item(0).setText("Real")
        dlg.accept()
    assert shown == ["Couldn't save the changes"] and dlg.result() == 0
    dlg.list.item(0).setText("Serious")  # on second thought
    dlg.accept()
    assert dlg.result() == 1 and history.tag_names() == ["Serious", "Exam"]
    assert [a.tags for a in history.attempts()] == [("Serious",)] and dlg.renamed == {}


def test_a_grades_tile_says_the_score_and_whether_it_passes(qtbot):
    from steno_dictation.gui.grading_widgets import GradeTile

    tile = GradeTile("Exam", "How exams are graded")
    qtbot.addWidget(tile)
    grades = [((95.0, 1, True), "success", "Pass · 1 error"),
              ((94.0, 0, False), "danger", "Not yet · 0 errors"),
              ((80.0, 1234, False), "danger", "Not yet · 1,234 errors")]  # fmt: skip
    for args, tone, detail in grades:
        tile.show_grade(*args)
        assert tile.detail.text() == detail and tile.score.property("tone") == tone
    assert tile.check.pixmap().isNull()
    tile.show()
    child = tile.score.geometry().center()
    QTest.mouseClick(tile.window().windowHandle(), LEFT, pos=child)  # on its text
    assert tile.isChecked() and not tile.check.pixmap().isNull()  # the one shown has the mark


def _columns(qtbot, n, cell=100):
    from steno_dictation.gui.grading_widgets import Columns

    boxes = [QFrame() for _ in range(n)]
    columns = Columns(boxes, cell, spacing=10)
    qtbot.addWidget(columns)
    columns.show()

    def places(width):
        columns.resize(width, 200)
        QApplication.processEvents()
        grid = columns.grid
        return [grid.getItemPosition(grid.indexOf(b))[:2] if grid.indexOf(b) >= 0 else None
                for b in boxes]  # fmt: skip

    return columns, boxes, places


def test_tiles_use_as_many_columns_as_fit(qtbot):
    columns, boxes, places = _columns(qtbot, 4)
    one, two = [(r, 0) for r in range(4)], [(0, 0), (0, 1), (1, 0), (1, 1)]
    four = [(0, c) for c in range(4)]
    assert places(60) == places(209) == one
    assert places(210) == places(319) == two  # 100 + 10 + 100
    assert places(320) == places(429) == two  # never three and one left over
    assert places(430) == places(2000) == four
    assert places(210) == two  # and back
    widths = [b.width() for b in boxes]
    assert max(widths) - min(widths) <= 1 and min(widths) >= 99  # the whole width is used
    assert columns.minimumSizeHint().width() == 100  # it never makes the page wider


def test_two_or_three_tiles_wrap_one_by_one(qtbot):
    _, _, places = _columns(qtbot, 3)
    assert places(210) == [(0, 0), (0, 1), (1, 0)]
    assert places(320) == [(0, 0), (0, 1), (0, 2)]
    _, _, places = _columns(qtbot, 5)
    assert places(320) == [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1)]
    assert places(430) == [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1)]  # 3 + 2, not 4 + 1


def test_a_hidden_tile_leaves_no_gap(qtbot):
    columns, boxes, places = _columns(qtbot, 4)
    columns.set_shown(boxes[1], True)  # it's there already
    assert places(430) == [(0, 0), (0, 1), (0, 2), (0, 3)]
    columns.set_shown(boxes[1], False)
    columns.set_shown(boxes[1], False)
    assert places(430) == [(0, 0), None, (0, 1), (0, 2)] and boxes[1].isHidden()
    assert all(b.width() > 130 for b in boxes if b is not boxes[1])  # the room is shared
    columns.set_shown(boxes[1], True)
    assert places(430) == [(0, 0), (0, 1), (0, 2), (0, 3)] and not boxes[1].isHidden()


def test_filling_a_table_puts_its_columns_back(qtbot):
    from PySide6.QtWidgets import QHeaderView, QTableWidget

    from steno_dictation.gui.grading_widgets import filling

    table = QTableWidget(1, 2)
    qtbot.addWidget(table)
    header, mode = table.horizontalHeader(), QHeaderView.ResizeMode
    header.setSectionResizeMode(0, mode.ResizeToContents)
    header.setSectionResizeMode(1, mode.Stretch)
    with filling(table):
        assert header.sectionResizeMode(0) == mode.Fixed
    modes = [header.sectionResizeMode(c) for c in (0, 1)]
    assert modes == [mode.ResizeToContents, mode.Stretch]


# --- rows and chips ---


def _rows(qtbot, tmp_path, names="abc", **kw):
    from steno_dictation.gui.widgets import RecordList
    from steno_dictation.jobs import DraftSpec

    state = _state(tmp_path)
    state.set(("drafts",), [{"name": n, "minutes": 5.0} for n in names])
    rows = RecordList(state, DraftSpec, ("drafts",),
                      [("name", "Name", 0), ("minutes", "Minutes", 80)],
                      lambda: {"name": "new"}, "test", **kw)  # fmt: skip
    qtbot.addWidget(rows)
    return state, rows


def _typed(widget, text):
    widget.window().show()
    widget.window().activateWindow()
    widget.setFocus(Qt.FocusReason.MouseFocusReason)
    QApplication.processEvents()
    widget.selectAll()
    QTest.keyClicks(widget, text)
    assert widget.hasFocus()


@pytest.mark.parametrize("press, names", [
    (lambda r: r.add(), ["a", "typed", "c", "new"]),
    (lambda r: r.duplicate(0), ["a", "a-copy", "typed", "c"]),
    (lambda r: r.remove(0), ["typed", "c"])])  # fmt: skip
def test_a_name_still_being_typed_goes_to_its_own_row(qtbot, tmp_path, press, names):
    state, rows = _rows(qtbot, tmp_path, commit_on_finish=("name",))
    _typed(rows._rows[1]["name"].widget, "typed")
    press(rows)  # by the keyboard, say: the focus stays where it is
    assert [r["name"] for r in state.get("drafts")] == names
    assert [r["name"].widget.text() for r in rows._rows] == names


def test_an_edit_keeps_the_rows_above_it(qtbot, tmp_path):
    state, rows = _rows(qtbot, tmp_path)
    before = [row["name"].widget for row in rows._rows]
    state.set(("drafts", 2, "minutes"), 9.0, "elsewhere")
    rows.refresh()
    after = [row["name"].widget for row in rows._rows]
    assert after[:2] == before[:2] and after[2] is not before[2]
    assert rows._rows[2]["minutes"].value() == 9.0
    state.set(("drafts",), state.get("drafts")[:1])
    rows.refresh()
    assert [row["name"].widget for row in rows._rows] == before[:1]
    assert rows.rows_box.count() == 1 and len(rows._buttons) == 2
    rows.add()
    rows.set_editable(False)  # a run starts: every row's buttons go off, old and new
    for r in range(2):
        frame = rows.rows_box.itemAt(r).widget()
        buttons = [b for b in frame.findChildren(type(rows._buttons[0])) if b.toolTip()]
        assert len(buttons) == 2 and not any(b.isEnabled() for b in buttons)


def test_several_fields_change_at_once_and_show(qtbot, tmp_path):
    state, rows = _rows(qtbot, tmp_path, names="a")
    rows.set_fields(0, {"name": "b", "minutes": None, "count": 2})
    assert state.get("drafts") == [{"name": "b", "count": 2}]
    assert rows._rows[0]["name"].value() == "b"
    assert rows._rows[0]["minutes"].value() == rows._rows[0]["minutes"].default
    # more records than rows shown yet (an edit elsewhere): saved, shown with the next refresh
    state.set(("drafts",), [{"name": n} for n in "xyz"], "test")
    for r in (1, 2):
        rows.set_fields(r, {"minutes": 7.0})
        rows._changed(r, "count", 3)
    assert state.get("drafts")[1:] == [{"name": n, "minutes": 7.0, "count": 3} for n in "yz"]


def test_a_rows_note_and_button_follow_its_record(qtbot, tmp_path):
    pressed = []
    _, rows = _rows(
        qtbot, tmp_path, names=["fine", "long"],
        row_note=lambda r: (("Too long.", "warn") if r["name"] == "long" else ("", None)),
        row_action=lambda r: ("Shorten", "ph.scissors", "make it fit") if r["name"] == "long"
        else None, on_row_action=pressed.append)  # fmt: skip
    (quiet, none), (note, act) = rows._notes
    assert quiet.isHidden() and none.isHidden()
    assert note.text() == "Too long." and note.property("tone") == "warn" and not note.isHidden()
    assert act.text() == "Shorten" and not act.isHidden() and not act.icon().isNull()
    act.click()
    assert pressed == [1]
    rows.set_fields(1, {"name": "fine"})
    assert note.isHidden() and act.isHidden() and not note.property("tone")
    _, only_note = _rows(qtbot, tmp_path, row_note=lambda r: ("Hello.", None))
    assert [n.text() for n, _ in only_note._notes] == ["Hello."] * 3
    assert all(only_note.isAncestorOf(n) for n, _ in only_note._notes)


class _Lookups:
    def __init__(self, monkeypatch):
        import steno_dictation.gui.background as bg

        self.jobs = []
        monkeypatch.setattr(bg, "run_in_background",
                            lambda fn, done: self.jobs.append(done))  # fmt: skip


def test_a_new_word_is_being_checked_and_a_failure_forgets_no_other(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.widgets import ChipInput
    from steno_dictation.vocab.check import TermCheck

    lookups = _Lookups(monkeypatch)
    chips = ChipInput(_state(tmp_path), ("include",), True, "Type a word", "test")
    qtbot.addWidget(chips)

    def add(word):
        chips.entry.setText(word)
        chips.entry.returnPressed.emit()

    def tips():
        return {term: chip.toolTip() for term, chip in chips._shown}

    add("testify")
    assert "Checking the dictionary" in tips()["testify"]
    lookups.jobs.pop()({"testify": TermCheck("testify", forms=("testify", "testimony"))}, None)
    add("spatter")
    lookups.jobs.pop()(None, OSError("the dictionary couldn't be read"))
    assert "testimony" in tips()["testify"]  # known already
    assert "look this word up" in tips()["spatter"]


@pytest.mark.parametrize("typed, left", [("", 4), ("0", 4), ("2", 2), ("9", 4)])
def test_a_words_count_never_shows_what_the_job_doesnt_have(
        qtbot, tmp_path, monkeypatch, typed, left):  # fmt: skip
    """Cleared and left, the box stayed blank while the job kept the old number."""
    from PySide6.QtWidgets import QLineEdit

    from steno_dictation.gui.widgets import ChipInput

    _Lookups(monkeypatch)
    state = _state(tmp_path)
    state.set(("include",), [{"term": "alpha", "min": 4}])
    chips = ChipInput(state, ("include",), True, "Type a word", "test")
    qtbot.addWidget(chips)

    def box():
        return chips.chips.findChildren(QLineEdit)[-1]

    _typed(box(), "1")
    QTest.keyClick(box(), Qt.Key.Key_Backspace)
    QTest.keyClicks(box(), typed)
    chips.entry.setFocus(Qt.FocusReason.MouseFocusReason)
    QApplication.processEvents()
    assert state.get("include")[0]["min"] == left and box().text() == str(left)


@pytest.mark.parametrize("by", ["its x", "an undo"])
def test_a_word_can_go_while_its_count_is_blank(qtbot, tmp_path, monkeypatch, by):
    from PySide6.QtWidgets import QLineEdit, QToolButton

    from steno_dictation.gui.widgets import ChipInput

    _Lookups(monkeypatch)
    state = _state(tmp_path)
    state.set(("include",), [{"term": "alpha", "min": 4}, {"term": "beta", "min": 2}])
    chips = ChipInput(state, ("include",), True, "Type a word", "test")
    qtbot.addWidget(chips)
    _typed(chips.chips.findChildren(QLineEdit)[1], "1")
    QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Backspace)
    with qtbot.captureExceptions() as errors:
        if by == "its x":
            chips.chips.findChildren(QToolButton)[1].click()  # the focus stays in the box
        else:
            state.set(("include",), [{"term": "alpha", "min": 4}])
            chips.refresh()
        QApplication.processEvents()
    assert errors == [] and state.get("include") == [{"term": "alpha", "min": 4}]


def test_more_options_opens_and_closes(qtbot, tmp_path):
    from steno_dictation.gui.widgets import MoreOptions

    state = _state(tmp_path)
    more = MoreOptions(state, "writer", "expert settings")
    qtbot.addWidget(more)
    for on in (True, False):
        more.click()
        assert more.isChecked() is on and state.settings["more_options"] == {"writer": on}
    assert MoreOptions(state, "writer", "x").isChecked() is False


def _painted(line, width=110):
    """For each column of a sparkline: the top pixel of its line or fill, or None."""
    from PySide6.QtGui import QColor

    from steno_dictation.gui.theme import THEME

    line.resize(width, 40)
    image, back = line.grab().toImage(), QColor(THEME.color("raised"))
    return [next((y for y in range(3, 40) if image.pixelColor(x, y) != back), None)
            for x in range(width)]  # fmt: skip


def test_the_graphs_end_with_the_newest_reading_at_the_right(qtbot):
    from steno_dictation.gui.theme import THEME
    from steno_dictation.gui.widgets import Sparkline

    THEME.apply("light")
    line = Sparkline(maximum=100.0, history=11)
    qtbot.addWidget(line)
    assert set(_painted(line)[5:105]) == {None}  # nothing read yet
    for v in (0.0, 50.0, 100.0):  # 11 pixels apart: at 88, 99, and 110
        line.add(v)
    tops = _painted(line)
    assert set(tops[5:86]) == {None}
    assert tops[89] >= 32 and 15 <= tops[99] <= 22 and tops[108] <= 6
    for v in (None, 250.0, *[100.0] * 10):  # full: what's over the top stays at the top
        line.add(v)
    tops = _painted(line, 105)
    assert all(t is not None and t <= 6 for t in tops[2:102])


# --- small pieces ---


def test_the_kinds_a_job_writes_are_listed_once_each():
    from steno_dictation.gui.inspire import job_categories

    def kinds(*drafts):
        return job_categories({"drafts": list(drafts)})

    literary, qa = {"category": "literary"}, {"category": "qa"}
    assert kinds(literary, qa, literary, {}, "qa", {"category": "opera"}) == ["literary", "qa"]


def test_browse_ideas_counts_and_explains_only_what_it_should(qtbot, monkeypatch):
    import random

    from steno_dictation.generate import inspirations
    from steno_dictation.gui.inspire import IdeasDialog

    both = IdeasDialog(["jury_charge", "qa"])
    qtbot.addWidget(both)
    assert both.kind.currentData() is None  # several kinds: none picked for them
    dlg = IdeasDialog(["jury_charge"])
    qtbot.addWidget(dlg)
    assert dlg.count.text() == f"{dlg.list.count()} ideas" and dlg.random.isEnabled()
    assert dlg.note.isHidden()  # written for this kind
    first, second = dlg.shown()[:2]
    assert dlg.title.text() == first.title
    dlg.list.setCurrentRow(1)
    assert dlg.title.text() == second.title and dlg.preview.text() == second.idea
    offered = []
    monkeypatch.setattr(random, "choice", lambda rows: offered.append(rows) or rows[0])
    dlg.pick_random()
    assert offered == [[0, *range(2, dlg.list.count())]] and dlg.list.currentRow() == 0
    monkeypatch.setattr(inspirations, "choose", lambda *a: [second])
    dlg.refresh()
    assert dlg.count.text() == "1 idea" and not dlg.random.isEnabled()
    dlg.pick_random()
    assert dlg.current() == second
    monkeypatch.setattr(inspirations, "choose", lambda *a: [])
    dlg.refresh()
    assert dlg.title.text() == dlg.meta.text() == dlg.preview.text() == ""
    dlg.show()
    dlg.accept()
    assert dlg.isVisible() and dlg.chosen is None  # nothing to use
    assert not dlg.random.isEnabled()
    qa = IdeasDialog(["literary"])
    qtbot.addWidget(qa)
    monkeypatch.undo()
    qa.kind.setCurrentIndex(qa.kind.findData("qa"))
    assert "this job writes a literary reading" in qa.note.text() and not qa.note.isHidden()
    nothing = IdeasDialog()
    qtbot.addWidget(nothing)
    assert nothing.kind.currentData() is None and nothing.note.isHidden()


def test_problems_lists_what_to_check_under_the_right_heading(qtbot):
    from steno_dictation.gui.problems import ProblemDialog

    def texts(message):
        dlg = ProblemDialog(None, "Title", message, warnings=("No videos were made.",))
        qtbot.addWidget(dlg)
        return [w.text() for w in dlg.findChildren(QLabel)]

    assert texts("It stopped.") == ["It stopped.", "Also worth knowing", "• No videos were made."]
    assert texts("") == ["Things to check", "• No videos were made."]


def test_a_choice_already_offered_isnt_added_again(qtbot):
    from steno_dictation.gui.forms import FieldEditor
    from steno_dictation.jobs import DraftSpec

    ed = FieldEditor(DraftSpec, "category")
    qtbot.addWidget(ed.widget)
    offered = ed.widget.count()
    for i in range(offered):
        ed.set_value(ed.widget.itemData(i))
        assert ed.widget.count() == offered and ed.widget.currentIndex() == i
    ed.set_value("opera")
    assert ed.widget.count() == offered + 1 and ed.value() == "opera"
    ed.set_value("qa")
    assert ed.widget.count() == offered


def test_only_a_left_click_or_a_drag_moves_the_place_in_a_recording(qtbot):
    from steno_dictation.gui.inputs import Timeline

    line = Timeline()
    qtbot.addWidget(line)
    line.setRange(0, 100_000)
    line.resize(300, 24)
    line.show()
    seeks = []
    line.seek.connect(seeks.append)
    QTest.mouseClick(line, Qt.MouseButton.RightButton, pos=QPoint(200, 12))
    line.setValue(5_000)  # the player moves it
    line.setSliderPosition(6_000)
    assert seeks == []
    line.setSliderDown(True)
    line.setSliderPosition(50_000)
    line.setSliderDown(False)
    assert seeks == [50_000]  # once


def test_learn_more_says_it_opens_help_unless_told_otherwise(qtbot, tmp_path):
    from steno_dictation.gui.learn import LearnMore

    plain = LearnMore(_state(tmp_path), "glossary")
    told = LearnMore(_state(tmp_path), "glossary", tip="What WPM means. Opens Help.")
    assert plain.toolTip() == "Opens Help." and told.toolTip() == "What WPM means. Opens Help."


def test_enter_doesnt_cancel_the_check_before_a_run(qtbot, tmp_path):
    """Pressed again, or held down, on the button that started the run."""
    import time

    from steno_dictation.gui.background import wait_for

    parent = QPushButton("Make")
    qtbot.addWidget(parent)
    parent.show()
    pressed = []

    def press():
        dlg = QApplication.activeModalWidget()
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Space):
            QTest.keyClick(dlg.focusWidget() or dlg, key)
        pressed.append(dlg.windowTitle())

    QTimer.singleShot(200, press)
    assert wait_for(parent, lambda: time.sleep(0.6) or "ready", "Checking…") == "ready"
    assert pressed == ["One moment"]


# --- double-clicks ---


@pytest.fixture
def guarded(qtbot):
    from PySide6.QtWidgets import QWidget

    from steno_dictation.gui.guard import DoubleClickGuard

    win = QWidget()
    qtbot.addWidget(win)
    win.resize(200, 200)
    win.button = QPushButton("Install", win)
    win.button.setGeometry(0, 0, 100, 40)
    win.pressed = []
    win.button.clicked.connect(lambda: win.pressed.append(win.button.text()))
    win.show()
    win.guard = DoubleClickGuard(win)
    return win


def _press_twice(win):
    QTest.mouseDClick(win.windowHandle(), LEFT, pos=QPoint(50, 20))


def test_install_double_clicked_doesnt_press_the_cancel_it_became(guarded):
    guarded.button.clicked.connect(lambda: guarded.button.setText("Cancel"))
    _press_twice(guarded)
    assert guarded.pressed == ["Install"]


def test_a_press_on_something_that_isnt_a_button_holds_nothing_back(guarded):
    cover = QFrame(guarded)
    cover.setGeometry(0, 0, 100, 40)
    cover.mousePressEvent = lambda event: cover.hide()
    cover.show()
    _press_twice(guarded)
    assert guarded.pressed == ["Install"]


def test_a_press_on_a_picture_in_a_button_is_a_press_on_the_button(guarded):
    picture = QLabel("x", guarded.button)
    picture.setGeometry(20, 5, 60, 30)
    picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
    picture.show()
    assert guarded.guard._button_at(QPointF(50, 20)) is guarded.button
    assert guarded.guard._button_at(QPointF(150, 150)) is None
