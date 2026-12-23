"""Small parts of the main window's area (``gui/widgets.py``, ``learn.py``, ``runbar.py``):
branches the window tests in test_gui.py don't reach. Offscreen Qt, no real files."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_helpers import fake_service, isolated, make_window  # noqa: E402, F401 (autouse fixture)
from steno_dictation.service import RunState  # noqa: E402
from steno_dictation.service.jobservice import RunInfo  # noqa: E402


def _state(tmp_path):
    from steno_dictation.gui.state import AppState

    return AppState(fake_service("done", tmp_path))


class _Lookups:
    """``run_in_background`` stand-in: dictionary lookups wait until the test answers them."""

    def __init__(self, monkeypatch):
        import steno_dictation.gui.background as bg

        self.jobs = []
        monkeypatch.setattr(bg, "run_in_background", lambda fn, done: self.jobs.append(
            (fn, done)))  # fmt: skip


def _chips(qtbot, tmp_path, *terms):
    from steno_dictation.gui.widgets import ChipInput

    state = _state(tmp_path)
    chips = ChipInput(state, ("include",), True, "Type a word", "test")
    qtbot.addWidget(chips)
    for term in terms:
        chips.entry.setText(term)
        chips.entry.returnPressed.emit()
    return chips


def test_a_failed_dictionary_lookup_leaves_the_word_unchecked_not_unknown(qtbot, tmp_path,
                                                                          monkeypatch):  # fmt: skip
    from PySide6.QtWidgets import QFrame

    lookups = _Lookups(monkeypatch)
    chips = _chips(qtbot, tmp_path, "alpha")
    fn, done = lookups.jobs.pop()
    done(None, OSError("the dictionary couldn't be read"))
    assert chips.results.get("alpha") is None  # to be looked up again, not taken as known
    (chip,) = [c for c in chips.chips.findChildren(QFrame, "chip") if not c.isHidden()]
    assert "look this word up" in chip.toolTip() and chip.property("tone") != "warn"


def test_a_failed_dictionary_lookup_waits_for_the_next_change(qtbot, tmp_path, monkeypatch):
    lookups = _Lookups(monkeypatch)
    _chips(qtbot, tmp_path, "alpha")
    fn, done = lookups.jobs.pop()
    done(None, OSError("the dictionary couldn't be read"))
    assert lookups.jobs == []  # no new lookup until the words change


def test_after_a_failed_lookup_a_new_word_looks_them_up_again(qtbot, tmp_path, monkeypatch):
    import steno_dictation.vocab.check as check

    monkeypatch.setattr(check, "check_term", lambda term: term)
    lookups = _Lookups(monkeypatch)
    chips = _chips(qtbot, tmp_path, "alpha")
    fn, done = lookups.jobs.pop()
    done(None, OSError("the dictionary couldn't be read"))
    chips.entry.setText("beta")
    chips.entry.returnPressed.emit()
    (job,) = lookups.jobs
    assert set(job[0]()) == {"alpha", "beta"}


def test_a_word_that_cant_be_used_gets_a_yellow_chip_saying_why(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFrame

    from steno_dictation.vocab.check import TermCheck

    lookups = _Lookups(monkeypatch)
    chips = _chips(qtbot, tmp_path, "alpha")
    fn, done = lookups.jobs.pop()
    done({"alpha": TermCheck("alpha", error="Too common to count as a required word.")}, None)
    (chip,) = [c for c in chips.chips.findChildren(QFrame, "chip") if not c.isHidden()]
    assert chip.property("tone") == "warn"
    assert "Too common to count as a required word." in chip.toolTip()


def test_changing_a_row_past_the_end_of_the_list_changes_nothing(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    takes = win.pages["audio"].takes
    before = win.state.job_yaml()
    takes.set_fields(len(takes.records()), {"wpm": 180})  # the row was removed meanwhile
    assert win.state.job_yaml() == before


def test_the_missing_banner_says_what_is_needed_and_goes_where_it_is_fixed(qtbot, tmp_path):
    from steno_dictation.gui.widgets import Missing
    from steno_dictation.service.missing import Need

    state = _state(tmp_path)
    banner = Missing(state)
    qtbot.addWidget(banner)
    went = []
    state.navigate.connect(went.append)  # this state is the test's own: gone with it
    banner.show_need(Need("No script writer yet.", "settings", "Add a key"))
    assert banner.isHidden() is False and banner.go.text() == "Add a key"
    assert "No script writer yet." in banner.text.text()
    banner.go.click()
    assert went == ["settings"]
    banner.show_need(None)
    assert banner.isHidden()


def test_learn_more_opens_its_help_topic(qtbot, tmp_path):
    from steno_dictation.gui.learn import LearnMore

    state = _state(tmp_path)
    link = LearnMore(state, "glossary", "What is WPM?")
    qtbot.addWidget(link)
    asked = []
    state.help_requested.connect(asked.append)
    link.click()
    assert asked == ["glossary"] and link.text() == "What is WPM?"


def _run_bar(qtbot, tmp_path):
    from steno_dictation.gui.runbar import RunBar

    state = _state(tmp_path)
    bar = RunBar(state)
    qtbot.addWidget(bar)

    def show(**kw):
        state.service._info = RunInfo(**kw)
        bar.show_run(state.run)

    return state, bar, show


def test_a_video_run_without_pictures_has_no_pictures_step(qtbot, tmp_path):
    state, bar, show = _run_bar(qtbot, tmp_path)
    state.set(("video",), True)
    state.settings["illustrate"] = False  # Settings → Video pictures off
    show(run_id=1, state=RunState.RUNNING, phase="llm")
    assert list(bar.panel.step_labels) == ["llm", "tts", "check", "video"]


def test_the_next_runs_steps_replace_the_last_runs(qtbot, tmp_path):
    state, bar, show = _run_bar(qtbot, tmp_path)
    show(run_id=1, state=RunState.RUNNING, phase="llm")
    show(run_id=1, state=RunState.DONE, phase="check")
    show(run_id=2, state=RunState.RUNNING, phase="llm", scripts_only=True)
    from PySide6.QtWidgets import QLabel

    assert list(bar.panel.step_labels) == ["llm"]
    left = [w.text() for w in bar.panel.findChildren(QLabel)
            if w.text() in ("Voices", "Pace check", "›") and not w.isHidden()]  # fmt: skip
    assert left == []  # the first run's steps (and arrows) went with it


def test_the_computer_button_follows_the_panel_without_toggling_it_back(qtbot, tmp_path):
    state, bar, show = _run_bar(qtbot, tmp_path)
    toggled = []
    bar.toggle_system.connect(toggled.append)
    bar.set_graphs_shown(True)  # the panel was shown some other way (View menu, layout)
    assert bar.graphs.isChecked() and toggled == []
    bar.set_graphs_shown(False)
    assert not bar.graphs.isChecked() and toggled == []


def test_a_word_added_while_a_lookup_fails_is_still_looked_up(qtbot, tmp_path, monkeypatch):
    import steno_dictation.vocab.check as check

    monkeypatch.setattr(check, "check_term", lambda term: term)
    lookups = _Lookups(monkeypatch)
    _chips(qtbot, tmp_path, "alpha", "beta")  # beta waits for alpha's lookup
    fn, done = lookups.jobs.pop()
    done(None, OSError("the dictionary couldn't be read"))
    fn, _ = lookups.jobs.pop()
    assert set(fn()) == {"alpha", "beta"}
