"""Recording on a rented GPU, as the window shows it: step 5's choice and estimate, the question
before a run, the cost while it runs, and the clean-up when the app opens (fake RunPod)."""

import pytest

from fake_runpod import FakeRunPod
from gui_helpers import isolated, make_window  # noqa: E402, F401
from steno_dictation.jobs import parse_job
from steno_dictation.service import runpod, spend
from test_runpod_runs import left_behind  # noqa: E402


@pytest.fixture
def fake(monkeypatch):
    return FakeRunPod().install(monkeypatch)


def rented_window(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.system.keys["runpod"] = True
    make = win.pages["make"]
    make.compute.setCurrentIndex(make.compute.findData("runpod"))
    return win, make


def test_until_the_image_is_published_the_choice_is_off_and_says_why(qtbot, tmp_path,
                                                                     monkeypatch):  # fmt: skip
    monkeypatch.setattr(runpod, "IMAGE", "")  # (what a release has until it's published)
    assert not runpod.available()
    win = make_window(qtbot, tmp_path)
    win.state.settings["compute"] = "runpod"  # a newer version's choice, say
    make = win.pages["make"]
    make._show_compute()
    assert not make.compute.isEnabled() and make.compute.currentData() == "local"
    assert "isn't available in this version" in make.compute_note.text()
    assert win.state.app_choices()["compute"] == "local"
    from PySide6.QtWidgets import QLabel

    page = " ".join(w.text() for w in win.pages["runpod"].findChildren(QLabel))
    assert "can't rent a GPU" in page and "nothing is charged until then" in page


def test_choosing_a_rented_gpu_shows_the_cost_and_reaches_the_job(fake, qtbot, tmp_path):
    win, make = rented_window(qtbot, tmp_path)
    assert parse_job(win.state.job_yaml()).compute == "runpod"
    assert "minutes of GPU time" in make.compute_note.text() and "$" in make.compute_note.text()
    assert "rented GPU" in make.make_btn.toolTip()
    win.state.system.keys["runpod"] = False
    win.state.system.updated.emit()
    assert "No RunPod account is connected" in make.compute_note.text()
    assert win.pages["audio"].missing.where == "runpod"
    make.compute.setCurrentIndex(make.compute.findData("local"))
    assert win.state.compute() == "local" and make.compute_note.text() == ""


def test_opening_someone_elses_job_never_chooses_to_rent(fake, qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    path = tmp_path / "theirs.yaml"
    path.write_text("name: theirs\nidea: x\ncompute: runpod\nvariants: [{wpm: 180}]\n")
    win.state.open(path)
    assert win.state.compute() == "local"
    assert parse_job(win.state.job_yaml()).compute == "local"


def test_the_question_names_the_cost_the_limit_and_what_is_sent(fake, qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    win, _ = rented_window(qtbot, tmp_path)
    asked, started = [], []

    def cancel(box):
        asked.append(box.text() + box.informativeText())
        box.button(QMessageBox.StandardButton.Cancel).click()

    monkeypatch.setattr(QMessageBox, "exec", cancel)
    monkeypatch.setattr(win.state.service, "start", lambda *a, **k: started.append(a) or 1)
    assert not win.start_run(scripts_only=False) and started == []
    (text,) = asked
    assert "very roughly $" in text and "monthly limit ($10)" in text
    assert "sent to RunPod" in text and "responsible" in text
    assert win.start_run(scripts_only=True) and len(asked) == 1  # writing rents nothing
    win.pages["runpod"].rented.gpu.setCurrentIndex(2)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: box.button(
        QMessageBox.StandardButton.Yes).click())  # fmt: skip
    assert win.start_run(scripts_only=False) and "compute: runpod" in started[-1][0]
    assert spend.saved_choices()["gpu"] == "fastest"  # the run's own process reads these


def test_the_run_bar_shows_the_rented_gpus_cost_so_far(fake, qtbot, tmp_path, monkeypatch):
    from steno_dictation.service.jobservice import RunEvent, RunInfo, RunState

    win, _ = rented_window(qtbot, tmp_path)
    info = RunInfo(1, RunState.RUNNING, tmp_path, started=1.0, phase="tts")
    monkeypatch.setattr(type(win.state), "run", property(lambda self: info))
    bar = win.runbar
    bar.show_run(info)
    bar._event(RunEvent(1, "rental", {"state": "starting", "dollars": 0.0}))
    assert "starting the rented GPU" in bar.panel.detail.text()
    bar._event(RunEvent(1, "rental", {"state": "working", "dollars": 0.123}))
    assert "about $0.12 so far" in bar.panel.detail.text()


def test_the_rent_page_shows_what_was_spent_or_why_it_cant(fake, qtbot, tmp_path):
    win, _ = rented_window(qtbot, tmp_path)
    card = win.pages["runpod"].rented
    assert card.spent.text() == "" and card.spent.isHidden()  # nothing rented yet
    spend.add("r", "t", 600, 0.42)
    card._show()
    assert "about $0.42 of your $10 limit" in card.spent.text()
    assert "Last run: about $0.42" in card.spent.text()
    win.state.settings["runpod"] = {**runpod.DEFAULTS, "monthly_limit": 0}
    card._show()
    assert "this month: about $0.42." in card.spent.text() and "limit" not in card.spent.text()
    spend.ledger_path().write_text("{")
    card._show()
    assert "spend.json" in card.spent.text()


def test_the_window_cancels_leftovers_when_it_opens(fake, qtbot, tmp_path):
    left_behind(fake)
    make_window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: fake.alive() == [] and spend.open_jobs() == [], timeout=5000)


def test_the_window_asks_runpod_nothing_if_it_never_rented(fake, qtbot, tmp_path, monkeypatch):
    import steno_dictation.gui.background as background

    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(background, "run_in_background", lambda fn, done: started.append(fn))
    win.check_rented()
    assert started == [] and fake.calls == []
    left_behind(fake)  # once it has rented, it does look
    win.check_rented()
    assert len(started) == 1


def test_a_runpod_only_copy_records_there_once_connected(fake, monkeypatch):
    from steno_dictation.service import missing

    assert missing.voices(runpod_only=True, connected=True) is None
    need = missing.voices(runpod_only=True)
    assert need.where == "runpod" and "no RunPod account" in need.text


def test_a_problem_report_shows_where_recordings_are_made():
    from steno_dictation.service.report import settings_only

    assert "compute: runpod" in settings_only("compute: runpod\nidea: secret\n")


# --- the Rent a GPU card: connecting, checking, removing ---------------------------------------
KEY = "rpa_" + "X" * 46


def _dialog(qtbot):
    from steno_dictation.gui.runpod_card import ConnectDialog

    dlg = ConnectDialog()
    qtbot.addWidget(dlg)
    return dlg


def test_connecting_with_nothing_pasted_asks_for_the_key(qtbot, monkeypatch):
    sent = []
    monkeypatch.setattr(runpod, "check_account", lambda key=None: sent.append(key))
    dlg = _dialog(qtbot)
    dlg.entry.setText("   ")
    dlg._check()
    assert dlg.note.text() == "Paste the key first." and sent == [] and not dlg.saved


@pytest.mark.parametrize("error, says", [
    (runpod.RunPodError("RunPod didn't accept the key.", "key"), "RunPod didn't accept the key."),
    (OSError("timed out"), "The key couldn't be checked. Try again in a minute."),
])  # fmt: skip
def test_a_key_that_fails_its_check_says_why_and_can_be_tried_again(qtbot, error, says):
    dlg = _dialog(qtbot)
    dlg.entry.setText(KEY)
    dlg.check.setEnabled(False)  # (while it was being checked)
    dlg._checking = KEY
    dlg._checked(None, error)
    assert dlg.note.text() == says and dlg.check.isEnabled() and not dlg.saved
    assert "timed out" not in dlg.note.text()  # no raw error text


def _checking(qtbot, monkeypatch):
    """The dialog while RunPod checks KEY: (dialog, what to call with the answer, saved keys)."""
    import steno_dictation.credentials as credentials
    from steno_dictation.gui import runpod_card

    answers, saved = [], []
    monkeypatch.setattr(runpod_card, "run_in_background", lambda fn, done: answers.append(done))
    monkeypatch.setattr(credentials, "store_key", lambda *a: saved.append(a))
    dlg = _dialog(qtbot)
    dlg.entry.setText(f" {KEY} ")
    dlg._check()
    return dlg, answers[0], saved


@pytest.mark.parametrize("leave", ["reject", "close"])
def test_closing_while_the_key_is_checked_saves_nothing(qtbot, monkeypatch, leave):
    dlg, answer, saved = _checking(qtbot, monkeypatch)
    dlg.show()
    getattr(dlg, leave)()
    answer(runpod.Account(5.0, 0.0, 0), None)
    assert saved == [] and not dlg.saved


def test_the_key_saved_is_the_one_that_was_checked(qtbot, monkeypatch):
    dlg, answer, saved = _checking(qtbot, monkeypatch)
    dlg.entry.setText("rpa_something-else-typed-meanwhile")
    answer(runpod.Account(5.0, 0.0, 0), None)
    assert saved == [("runpod", KEY)] and dlg.saved


def test_a_working_key_that_cant_be_saved_says_so(qtbot, monkeypatch):
    import steno_dictation.credentials as credentials

    def refuse(provider, value):
        raise OSError("Credential Manager is unavailable")

    monkeypatch.setattr(credentials, "store_key", refuse)
    dlg = _dialog(qtbot)
    dlg.entry.setText(KEY)
    dlg._checking = KEY
    dlg._checked(runpod.Account(5.0, 0.0, 0), None)
    assert dlg.note.text() == "The key works, but it couldn't be saved on this computer."
    assert not dlg.saved and dlg.entry.text() == KEY  # kept, to try again


def _card(qtbot, tmp_path, connected=True):
    win = make_window(qtbot, tmp_path)
    card = win.pages["runpod"].rented
    win.state.system.keys["runpod"] = connected
    card._show()
    return win, card


def _no_background(monkeypatch) -> list:
    from steno_dictation.gui import runpod_card

    started = []
    monkeypatch.setattr(runpod_card, "run_in_background", lambda fn, done: started.append(fn))
    return started


def test_closing_the_walkthrough_connects_nothing(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui import runpod_card

    win, card = _card(qtbot, tmp_path, connected=False)
    monkeypatch.setattr(runpod_card.ConnectDialog, "exec", lambda self: 0)
    assert not card.connect_account()
    assert not win.state.system.keys.get("runpod") and "Not connected" in card.status.text()


def test_the_credit_is_checked_once_a_session_and_only_when_connected(qtbot, tmp_path,
                                                                      monkeypatch):  # fmt: skip
    started = _no_background(monkeypatch)
    win, card = _card(qtbot, tmp_path, connected=False)
    card._checked_once = False
    card.check_once()
    assert started == []  # nothing to ask RunPod
    win.state.system.keys["runpod"] = True
    card.check_once()
    assert started == [runpod.check_account] and card.status.text() == "Checking with RunPod…"
    assert not card.recheck.isEnabled()
    card.check_once()
    assert len(started) == 1
    card.refresh()  # Test the connection asks again
    assert len(started) == 2


@pytest.mark.parametrize("error, says", [
    (runpod.RunPodError("RunPod is busy.", "busy"), "<b>Connected</b>, but: RunPod is busy."),
    (OSError("no route"), "<b>Connected.</b> RunPod couldn't be checked just now."),
])  # fmt: skip
def test_at_a_glance_says_when_runpod_couldnt_answer(qtbot, tmp_path, error, says):
    _win, card = _card(qtbot, tmp_path)
    card._checked(None, error)
    assert card.status.text() == says and card.recheck.isEnabled()


@pytest.mark.parametrize("per_hour, says, console", [
    (0.0, "Nothing is rented right now", False),
    (0.69, "is running now", True),
    (None, "didn't tell the app whether anything is running", True),
])  # fmt: skip
@pytest.mark.parametrize("credit", [20.0, None])
def test_at_a_glance_never_guesses_that_nothing_is_running(qtbot, tmp_path, per_hour, says,
                                                           console, credit):  # fmt: skip
    """A key without GraphQL permission can't see a forgotten GPU (the first real key couldn't)."""
    _win, card = _card(qtbot, tmp_path)
    card._checked(runpod.Account(credit, per_hour, 0), None)
    text = card.status.text()
    assert says in text and ("Nothing is rented" in text) == (per_hour == 0.0)
    assert card.console.isHidden() != console
    assert ("$20.00 of credit" in text) == (credit is not None)


def test_steno_batch_gets_a_new_monthly_limit_without_a_run_first(qtbot, tmp_path):
    win, card = _card(qtbot, tmp_path)
    card.limit.setCurrentIndex(card.limit.findData(5))
    assert spend.saved_choices()["monthly_limit"] == 5
    card.use_defaults()
    assert spend.saved_choices() == runpod.DEFAULTS
    win.state.settings["runpod"] = {**runpod.DEFAULTS, "monthly_limit": 20}
    card.load()  # chosen in an earlier version, which didn't pass it on
    assert spend.saved_choices()["monthly_limit"] == 20


def test_removing_waits_for_the_run_and_asks_first(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation.service.jobservice import RunInfo, RunState

    started = _no_background(monkeypatch)
    win, card = _card(qtbot, tmp_path)
    info = RunInfo(1, RunState.RUNNING, tmp_path, started=1.0)
    with monkeypatch.context() as m:
        m.setattr(type(win.state), "run", property(lambda self: info))
        card.remove_ours()
    assert card.summary.text().startswith("Wait until the run is finished") and started == []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    card.remove_ours()
    assert started == [] and card.remove.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    card.remove_ours()
    assert started == [runpod.remove_ours] and not card.remove.isEnabled()


@pytest.mark.parametrize("count, error, says", [
    (2, None, "Removed. Nothing this app made is left on RunPod."),
    (0, None, "Nothing this app made was on RunPod."),
    (None, runpod.RunPodError("RunPod didn't accept the key.", "key"),
     "RunPod didn't accept the key."),
    (None, OSError("no route"), "Couldn't remove it. Try again in a minute."),
])  # fmt: skip
def test_removing_says_what_happened(qtbot, tmp_path, count, error, says):
    _win, card = _card(qtbot, tmp_path)
    card.account = runpod.Account(5.0, 0.0, 3)
    card.remove.setEnabled(False)
    card._removed(count, error)
    assert card.summary.text() == says and card.remove.isEnabled()
    assert card.account.ours == (0 if error is None else 3)


def test_the_rental_note_without_a_length_says_only_how_its_paid(qtbot, tmp_path):
    from steno_dictation.gui.runpod_card import rental_note

    win, _card_ = _card(qtbot, tmp_path)
    assert rental_note(win.state, 0) == (
        "Paid from your RunPod credit, by the second, while the GPU works.")  # fmt: skip
    assert rental_note(win.state, 10).startswith("Roughly ")


def test_a_job_that_doesnt_parse_counts_as_no_recording_time(qtbot, tmp_path):
    from steno_dictation.gui.runpod_card import _recording_minutes

    win = make_window(qtbot, tmp_path)
    win.state.set(("variants",), [{"wpm": 200, "minutes": 2}, {"wpm": 180, "minutes": 3}])
    assert _recording_minutes(win.state) == pytest.approx(5.0)
    script = tmp_path / "long.txt"  # a whole script takes as long as it's long, not 5 minutes
    script.write_text("Q. " + "word " * 4000 + "?\n", encoding="utf-8")
    win.state.set(("variants",), [{"wpm": 200, "script": str(script)}])
    assert _recording_minutes(win.state) == pytest.approx(22, abs=0.1)
    win.pages["make"]._update()
    assert win.pages["make"]._minutes == pytest.approx(22, abs=0.1)
    win.state.set(("variants",), "not a list")
    assert _recording_minutes(win.state) == 0.0


def test_captions_under_a_step_have_room_for_all_their_lines(qtbot, tmp_path, monkeypatch):
    """In a 1366-pixel window they got one line's height for two lines of text."""
    _no_background(monkeypatch)
    win, card = _card(qtbot, tmp_path, connected=False)
    win.navigate("runpod")
    win.resize(1366, 800)
    win.show()
    qtbot.waitUntil(lambda: card.choose_first.isVisible() and card.where.isVisible())
    for caption in (card.choose_first, card.where):
        qtbot.waitUntil(lambda c=caption: c.height() >= c.heightForWidth(c.width()), timeout=2000)
