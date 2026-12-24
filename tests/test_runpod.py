"""Rented cloud GPUs (RunPod): the account, the user's choices, and removing what the app made,
against the fake RunPod (tests/fake_runpod.py); then the Rent a GPU page."""

import pytest

from fake_runpod import FakeRunPod
from gui_helpers import isolated, make_window  # noqa: F401
from steno_dictation.service import runpod

STORED = "rpa_" + "X" * 46  # the key FakeRunPod.install stores
KEY = "rpa_" + "Y" * 46  # a key being tried before it's saved


@pytest.fixture
def fake(monkeypatch):
    return FakeRunPod().install(monkeypatch)


def test_checking_a_key_reports_credit_and_sends_that_key_only_to_runpod(fake):
    fake.spending = 0.69
    acct = runpod.check_account(KEY)
    assert acct.credit == pytest.approx(20.0) and acct.spend_per_hour == pytest.approx(0.69)
    assert acct.ours == 0
    assert fake.keys == {f"Bearer {KEY}"}  # the one being tried, not the stored one
    assert all(url.startswith("https://api.runpod.io/") for _, url in fake.calls)


def test_the_account_counts_only_what_this_app_made(fake):
    fake.endpoints = {"a1": {"id": "a1", "name": "steno-recordings-0.7.0"},
                      "b2": {"id": "b2", "name": "my-own"}}  # fmt: skip
    fake.templates = [{"id": "t1", "name": "steno-x"}, {"id": "t2", "name": "other"}]
    assert runpod.check_account(KEY).ours == 2


def test_a_rejected_key_says_so_plainly(fake):
    fake.faults = [["GET", "/v2/serverless", 401, 1]]
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account(KEY)
    assert e.value.kind == "key" and "didn't accept the key" in str(e.value)


def test_a_key_that_may_not_send_jobs_says_which_permission(fake):
    fake.faults = [["POST", "/run", 403, 1]]
    with pytest.raises(runpod.RunPodError) as e:
        runpod.run("abc123", {"input": {}})
    assert e.value.kind == "permission" and "Serverless endpoints to Read/Write" in str(e.value)


def test_a_missing_permission_names_the_fix(fake):
    fake.faults = [["GET", "/v2/templates", 403, 1]]
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account(KEY)
    assert e.value.kind == "permission" and "API Keys page" in str(e.value)


@pytest.mark.parametrize("code", [401, 403])  # the real service answers 401
def test_a_key_without_graphql_gets_the_credit_from_billing(fake, code):
    fake.faults = [["POST", "/graphql", code, 9]]
    acct = runpod.check_account(KEY)
    assert acct.credit == pytest.approx(20.0) and acct.spend_per_hour is None


def test_a_key_that_can_read_neither_still_connects_without_a_credit(fake):
    fake.faults = [["POST", "/graphql", 403, 9], ["GET", "/billing/", 403, 9]]
    acct = runpod.check_account(KEY)
    assert acct.credit is None and acct.ours == 0


@pytest.mark.parametrize(
    "faults, kind",
    [
        ([["POST", "/graphql", 401, 9], ["GET", "/billing/", 401, 9]], "key"),
        ([["POST", "/graphql", "drop", 9]], "offline"),
        ([["POST", "/graphql", 403, 9], ["GET", "/billing/", 401, 9]], "key"),
        ([["POST", "/graphql", 403, 9], ["GET", "/billing/", "drop", 9]], "offline"),
    ],
)
def test_a_rejected_key_or_no_internet_while_reading_the_credit_is_still_an_error(
    fake, faults, kind
):
    """The credit is optional, but not when the key itself fails or the connection drops."""
    fake.faults = faults
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account(KEY)
    assert e.value.kind == kind


def test_no_internet_is_its_own_message(fake):
    fake.faults = [["GET", "", "drop", 1]]
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account(KEY)
    assert e.value.kind == "offline" and "internet connection" in str(e.value)


def test_without_a_stored_key_nothing_is_sent(fake, monkeypatch):
    monkeypatch.delenv("RUNPOD_API_KEY")
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account()
    assert e.value.kind == "key" and fake.calls == []


@pytest.mark.parametrize(
    "key", ["rpa_ABCDEFGH\u2026WXYZ", "rpa_ABCDEFGH\nWXYZ", "rpa_AB WXYZ", "  "]
)
def test_a_key_that_cant_be_sent_is_a_key_problem_and_is_never_repeated(fake, key):
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account(key)
    assert e.value.kind == "key" and "whole key again" in str(e.value) and fake.calls == []
    assert "WXYZ" not in str(e.value) and "ABCD" not in str(e.value)


def test_a_line_break_after_the_key_is_dropped(fake, monkeypatch):
    monkeypatch.setenv("RUNPOD_API_KEY", f" {KEY}\n")
    runpod.check_account()
    assert fake.keys == {f"Bearer {KEY}"}


def test_an_answer_that_isnt_json_is_runpod_being_busy(fake):
    """A proxy's error page, say."""
    fake.faults = [["GET", "/v2/serverless", "html", 1]]
    with pytest.raises(runpod.RunPodError) as e:
        runpod.check_account(KEY)
    assert e.value.kind == "busy" and str(e.value) == runpod.BUSY


def test_an_answer_that_isnt_json_is_asked_for_again_during_a_run(fake):
    fake.faults = [["GET", "/v2/serverless", "html", 2]]
    assert runpod.ensure_endpoint(runpod.DEFAULTS, ["AMPERE_16"]) in fake.endpoints
    assert fake.asked("GET", "/v2/serverless") == 3 and len(fake.endpoints) == 1


def test_remove_deletes_only_what_this_app_made(fake):
    fake.endpoints = {"a1": {"id": "a1", "name": "steno-recordings-0.7.0"},
                      "b2": {"id": "b2", "name": "mine"}}  # fmt: skip
    fake.templates = [{"id": "t1", "name": "steno-speech-0.7.0"}, {"id": "t2", "name": "other"}]
    assert runpod.remove_ours() == 2
    assert set(fake.endpoints) == {"b2"} and [t["id"] for t in fake.templates] == ["t2"]


def test_remove_doesnt_mind_a_template_that_went_with_its_endpoint(fake):
    fake.endpoints = {"a1": {"id": "a1", "name": "steno-recordings-0.7.0"}}
    fake.templates = [{"id": "t1", "name": "steno-recordings-0.7.0", "of": "a1"}]
    assert runpod.remove_ours() == 2
    assert fake.endpoints == {} and fake.templates == []


def test_remove_says_when_runpod_wouldnt_delete(fake):
    fake.endpoints = {"a1": {"id": "a1", "name": "steno-recordings-0.7.0"}}
    fake.faults = [["DELETE", "/serverless/a1", 403, 9]]
    with pytest.raises(runpod.RunPodError) as e:
        runpod.remove_ours()
    assert e.value.kind == "permission" and "a1" in fake.endpoints


def test_choices_fill_in_defaults_and_ignore_bad_values():
    assert runpod.choices(None) == runpod.DEFAULTS
    c = runpod.choices({"gpu": "faster", "monthly_limit": 7, "idle_s": 99999, "max_gpus": 2,
                        "job_minutes": "30", "bogus": 1})  # fmt: skip
    assert c["gpu"] == "faster" and c["max_gpus"] == 2
    assert c["monthly_limit"] == runpod.DEFAULTS["monthly_limit"]  # 7 isn't offered
    assert c["idle_s"] == runpod.DEFAULTS["idle_s"]  # out of range
    assert c["job_minutes"] == runpod.DEFAULTS["job_minutes"]  # not a number
    assert "bogus" not in c
    assert runpod.is_default({"gpu": "nope"}) and not runpod.is_default({"gpu": "faster"})


def test_the_choices_are_described_in_a_sentence():
    assert "turns off 30 seconds after its last job" in runpod.describe(runpod.DEFAULTS)
    assert "stops at $10 a month" in runpod.describe(runpod.DEFAULTS)
    assert "no monthly limit" in runpod.describe({**runpod.DEFAULTS, "monthly_limit": 0})


@pytest.mark.parametrize(
    "scripts_only, compute, rents",
    [(False, "runpod", True), (True, "runpod", False), (False, "local", False)],
)
def test_only_recordings_made_on_runpod_rent(monkeypatch, scripts_only, compute, rents):
    monkeypatch.setattr(runpod, "IMAGE", "ghcr.io/someone/steno-worker")
    assert runpod.will_rent(scripts_only, compute) is rents
    monkeypatch.setattr(runpod, "IMAGE", "")
    assert runpod.will_rent(scripts_only, compute) is False  # not published: never


def test_a_runpod_key_is_masked_in_logs():
    from steno_dictation.credentials import looks_like_key, redact

    assert KEY not in redact(f"sent {KEY} to RunPod") and looks_like_key(KEY)


# --- the Rent a GPU page
def test_the_settings_card_says_plainly_what_runpod_is(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    card = win.pages["runpod"].rented
    assert not card.connected()
    assert card.connect_btn.text() == "Connect my RunPod account…"
    assert card.choices_box.isHidden()  # nothing to choose until connected
    assert "Not connected" in card.status.text() and not card.recheck.isEnabled()


def test_connecting_saves_the_key_and_shows_credit_and_defaults(qtbot, tmp_path, monkeypatch):
    from steno_dictation.credentials import key_status
    from steno_dictation.gui import runpod_card

    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)
    win = make_window(qtbot, tmp_path)
    card = win.pages["runpod"].rented
    monkeypatch.setattr(runpod_card.runpod, "check_account",
                        lambda key=None: runpod.Account(12.5, 0.0, 0))  # fmt: skip

    def fill(dlg):
        dlg.entry.setText(KEY)
        dlg._check()
        qtbot.waitUntil(lambda: dlg.saved, timeout=3000)

    monkeypatch.setattr(runpod_card.ConnectDialog, "exec",
                        lambda self: fill(self))  # fmt: skip
    assert card.connect_account()
    assert key_status("runpod").secret.reveal() == KEY
    assert KEY not in win.state.job_yaml() and "rpa_" not in str(win.state.settings)
    assert "$12.50 of credit" in card.status.text()
    assert not card.choices_box.isHidden()
    assert card.gpu.currentData() == "cheapest" and card.limit.currentData() == 10
    assert not card.defaults.isEnabled()  # already the defaults

    card.gpu.setCurrentIndex(card.gpu.findData("fastest"))
    card.idle.setValue(120)
    assert win.state.settings["runpod"]["gpu"] == "fastest" and card.defaults.isEnabled()
    card.use_defaults()
    assert win.state.settings["runpod"] == runpod.DEFAULTS
    assert card.gpu.currentData() == "cheapest" and card.idle.value() == 30


def test_a_key_that_isnt_a_runpod_key_is_refused_before_sending(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui.runpod_card import ConnectDialog

    sent = []
    monkeypatch.setattr(runpod, "check_account", lambda key=None: sent.append(key))
    dlg = ConnectDialog()
    qtbot.addWidget(dlg)
    for wrong in ("sk-ant-not-runpod-key-123456", "rpa_ABCDEFGH\u2026WXYZ"):  # copied shortened
        dlg.note.clear()
        dlg.entry.setText(wrong)
        dlg._check()
        assert "starts with rpa_" in dlg.note.text() and sent == [] and not dlg.saved


def test_help_has_the_runpod_topic(qtbot, tmp_path):
    from steno_dictation.gui.pages.help import topic_text

    text = topic_text("runpod")
    assert "Rented cloud GPUs" in text and "turns itself off" in text
    win = make_window(qtbot, tmp_path)
    win.state.help_requested.emit("runpod")
    assert win.current_page is win.pages["help"]


def test_rent_a_gpu_is_its_own_page_and_explains_time_cost_and_stopping(qtbot, tmp_path,
                                                                        monkeypatch):  # fmt: skip
    from PySide6.QtWidgets import QLabel

    from steno_dictation.gui import runpod_card

    opened = []
    monkeypatch.setattr(runpod_card, "_open", opened.append)
    win = make_window(qtbot, tmp_path)
    page = win.pages["runpod"]
    assert page.title == "Rent a GPU" and page.where() == "top"
    win.navigate("runpod")  # not connected: nothing is asked of RunPod
    assert win.current_page is page
    text = " ".join(w.text() for w in page.findChildren(QLabel))
    assert "10 to 20 minutes" in text and "well under a dollar" in text
    assert "your own RunPod account" in text and runpod.PRICES_AS_OF in text
    assert "Pods" in text and "Serverless" in text  # a forgotten Pod keeps costing
    for n in range(1, 6):
        assert f"{n}." in text  # the numbered steps
    page.pricing.click()
    assert opened == ["https://www.runpod.io/pricing"]
    assert "RunPod" in win.tips.view.toPlainText()  # tips follow the page


def test_at_a_glance_warns_when_something_on_runpod_is_running(qtbot, tmp_path, monkeypatch):
    from steno_dictation.credentials import store_key

    store_key("runpod", KEY)
    win = make_window(qtbot, tmp_path)
    card = win.pages["runpod"].rented
    win.state.system.keys["runpod"] = True
    card._checked(runpod.Account(4.0, 0.69, 0), None)
    assert "$4.00 of credit" in card.status.text() and "running now" in card.status.text()
    assert not card.console.isHidden() and card.recheck.isEnabled()
    card._checked(None, runpod.RunPodError("RunPod didn't accept the key.", "key"))
    assert "Key not accepted" in card.status.text()


def test_settings_and_setup_point_to_rent_a_gpu(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    settings = win.pages["settings"]
    assert not hasattr(settings, "rented")  # the card moved; Settings keeps a pointer
    assert "Not connected" in settings.rented_status.text()
    settings.open_rented.click()
    assert win.current_page is win.pages["runpod"]
    win.navigate("setup")
    win.pages["setup"]._open_rent_gpu()
    assert win.current_page is win.pages["runpod"]


def _answer_rental_question(monkeypatch, shown: list, yes: bool, tick: bool):
    from PySide6.QtWidgets import QMessageBox

    def answer(box):
        shown.append(box.text())
        box.checkBox().setChecked(tick)
        box.button(QMessageBox.StandardButton.Yes if yes else
                   QMessageBox.StandardButton.Cancel).click()  # fmt: skip

    monkeypatch.setattr(QMessageBox, "exec", answer)


def test_renting_is_asked_about_and_a_no_rents_nothing(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui import runpod_card

    win = make_window(qtbot, tmp_path)
    shown = []
    _answer_rental_question(monkeypatch, shown, yes=False, tick=True)
    assert not runpod_card.confirm_rental(win, win.state)
    assert "RunPod" in shown[0] and "credit" in shown[0]
    assert win.state.settings.get(runpod_card.CONFIRM_SETTING) is not False  # a No isn't kept


def test_dont_ask_again_is_kept_and_then_not_asked(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from steno_dictation.gui import runpod_card

    win = make_window(qtbot, tmp_path)
    _answer_rental_question(monkeypatch, [], yes=True, tick=True)
    assert runpod_card.confirm_rental(win, win.state)
    assert win.state.settings[runpod_card.CONFIRM_SETTING] is False
    monkeypatch.setattr(QMessageBox, "exec", lambda box: pytest.fail("asked again"))
    assert runpod_card.confirm_rental(win, win.state)


def test_a_run_that_would_rent_doesnt_start_without_a_yes(qtbot, tmp_path, monkeypatch):
    from steno_dictation.gui import runpod_card

    win = make_window(qtbot, tmp_path)
    started = []
    monkeypatch.setattr(win.state.service, "start", lambda *a, **k: started.append(a) or 1)
    monkeypatch.setattr(runpod, "will_rent", lambda scripts_only, compute="local": True)
    monkeypatch.setattr(runpod_card, "confirm_rental", lambda parent, state: False)
    assert not win.start_run(scripts_only=False) and started == []
    monkeypatch.setattr(runpod_card, "confirm_rental", lambda parent, state: True)
    assert win.start_run(scripts_only=False) and len(started) == 1
