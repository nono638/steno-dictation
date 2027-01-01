"""AppState, the GUI's model of the job and the run, without a window (offscreen Qt)."""

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_helpers import fake_service, isolated  # noqa: E402, F401 - autouse: no real files
from steno_dictation import layout  # noqa: E402
from steno_dictation.service import RunState  # noqa: E402
from steno_dictation.service.jobservice import RunEvent, RunInfo  # noqa: E402


class Counter:
    """Counts a signal's emissions (a bound method: never a lambda on an AppState signal)."""

    def __init__(self, signal):
        self.calls = []
        signal.connect(self.hear)

    def hear(self, *args):
        self.calls.append(args)

    def __len__(self):
        return len(self.calls)


class FakeService:
    """Records what AppState asks of the service; no child processes."""

    def __init__(self):
        self.info = RunInfo()
        self.started = []
        self.listeners = []

    def subscribe(self, fn):
        self.listeners.append(fn)
        return lambda: self.listeners.remove(fn)

    def start(self, job_yaml, out_dir, scripts_only=False, regenerate=False, prepare=None,
              rerecord=False):  # fmt: skip
        self.started.append((scripts_only, regenerate, rerecord))
        return 1


@pytest.fixture
def state(qtbot):
    from steno_dictation.gui.state import AppState

    s = AppState(FakeService())
    s.set(("idea",), "a warehouse fire")
    return s


def test_service_events_from_its_reader_thread_reach_the_state_on_the_gui_thread(state, qtbot):
    """The service calls its listeners on its own thread; widgets may only be touched on the
    GUI thread, so the state hands each event across."""
    import threading

    class Threads(Counter):
        def hear(self, *args):
            self.calls.append(threading.current_thread() is threading.main_thread())

    heard = Threads(state.scripts_changed)
    (listener,) = state.service.listeners
    reader = threading.Thread(target=listener, args=(RunEvent(1, "script", {"label": "qa-1"}),))
    reader.start()
    reader.join()
    qtbot.waitUntil(lambda: len(heard) == 1, timeout=2000)
    assert heard.calls == [True]


def test_safe_job_name_never_returns_an_unusable_name():
    from steno_dictation.gui.state import safe_job_name

    assert safe_job_name("Fire drill #2") == "Fire-drill-2"
    assert safe_job_name("_draft") == ""  # must start with a letter or digit
    assert safe_job_name("!!!") == ""


@pytest.mark.parametrize("error, says", [
    ("job.variants[0]: needs a 'script' file or a 'draft'",
     "Recording 1 in Pick voices & speed has"),
    ("job.variants[2]: needs a 'script' file or a 'draft'",
     "Recording 3 in Pick voices & speed has"),
    ("job.drafts[0]: give it a 'name'", "Set 1 in step 2, Write script, needs a name"),
    ("job.drafts[1]: 2 temperatures for count 3",
     "Set 2 in step 2, Write script: 2 variety values for 3"),
])  # fmt: skip
def test_job_errors_say_which_recording_or_set_counting_from_one(error, says):
    from steno_dictation.gui.state import friendly

    assert friendly(error).startswith(says)


def test_get_reaches_into_lists_but_not_past_their_end(state):
    state.set(("variants",), [{"wpm": 180}, {"wpm": 200}])
    assert state.get("variants", 1, "wpm") == 200
    assert state.get("variants", 2, "wpm", default="none") == "none"
    assert state.get("variants", 5, "wpm", default="none") == "none"
    assert state.get("variants", "x", default="none") == "none"


def test_quick_edits_to_one_field_are_one_undo_step(state, monkeypatch):
    import steno_dictation.gui.state as state_mod

    clock = [1000.0]
    monkeypatch.setattr(state_mod.time, "monotonic", lambda: clock[0])
    state.set(("guidance",), "a")
    clock[0] += 0.5
    state.set(("guidance",), "ab")  # typing: merged
    clock[0] += 0.5
    state.set(("idea",), "a barn fire")  # another field: a step of its own
    clock[0] += 0.5
    state.set(("idea",), "a barn fire at night")
    clock[0] += 5
    state.set(("idea",), "a barn fire at dawn")  # a pause: a new step
    clock[0] += 0.5
    state.set(("exclude",), ["smoke"])  # quickly, but another field
    state.undo()
    assert state.get("exclude") == [] and state.get("idea") == "a barn fire at dawn"
    state.undo()
    assert state.get("idea") == "a barn fire at night"
    state.undo()
    assert state.get("idea") == "a warehouse fire" and state.get("guidance") == "ab"
    state.undo()
    assert state.get("guidance") == ""  # back before the first edit


def test_undo_is_off_while_a_run_is_active(state):
    state.set(("guidance",), "x")
    assert state.can_undo()
    state.locked = True
    assert not state.can_undo()
    state.undo()
    assert state.get("guidance") == "x"


def test_redo_is_off_while_a_run_is_active(state):
    state.set(("guidance",), "x")
    state.undo()
    state.locked = True
    assert not state.can_redo()
    state.redo()
    assert state.get("guidance") == ""


@pytest.mark.parametrize("change", ["replace_job", "new"])
def test_a_running_job_cant_be_replaced_or_cleared(state, change):
    """The run works from a snapshot, but what the window shows must stay the job running."""
    before = state.job_yaml()
    state.locked = True
    if change == "replace_job":
        state.replace_job({"name": "other", "idea": "something else"})
    else:
        state.new()
    assert state.job_yaml() == before


def test_opening_the_same_earlier_script_twice_lists_it_once(state, tmp_path):
    script = tmp_path / "elsewhere" / "script.txt"
    script.parent.mkdir()
    script.write_text("Q. Hi?\n", encoding="utf-8")
    heard = Counter(state.scripts_changed)
    state.open_script(script)
    state.open_script(tmp_path / "elsewhere" / ".." / "elsewhere" / "script.txt")
    assert state.opened_scripts == [script] and len(heard) == 2  # Review looks again anyway


def test_a_saved_job_keeps_non_ascii_text_readable(state):
    state.set(("idea",), "Café owner — cross-examination")
    assert "Café owner — cross-examination" in state.job_yaml()


def test_validation_is_announced_only_when_it_changes(state):
    assert state.validate() == ""  # the idea set by the fixture
    heard = Counter(state.validation_changed)
    assert state.validate() == "" and len(heard) == 0
    state.job["variants"] = []
    state.job["drafts"] = []
    assert state.validate() and state.validate()
    assert len(heard) == 1  # once, not on every check
    state.job["variants"] = [{"draft": "qa", "wpm": 225}]
    state.job["drafts"] = [{"name": "qa", "category": "qa", "count": 2}]
    assert state.validate() == "" and len(heard) == 2


def test_planned_scripts_lists_drafts_and_takes_that_write_their_own(state):
    out = state.output_dir()
    state.job["drafts"] = [{"name": "qa", "category": "qa", "count": 2}]
    state.job["variants"] = [{"draft": "qa-1", "wpm": 225},
                             {"category": "qa", "wpm": 200, "method": "both"}]  # fmt: skip
    planned = state.planned_scripts()
    names = [n for n, _ in planned]
    assert names[:2] == ["qa-1", "qa-2"] and len(names) == 3  # the NCRA/actual pair shares one
    name, path = planned[2]
    assert path == layout.recording_dir(out, name) / layout.SCRIPT and "actual" not in name


def test_only_earlier_scripts_are_archived_before_a_run(state):
    state.job["drafts"] = [{"name": "qa", "category": "qa", "count": 2}]
    state.job["variants"] = [{"category": "qa", "wpm": 200}]
    (_, d1), (_, d2), (label, own) = state.planned_scripts()
    old = time.time() - 3600
    for p in (d1, d2, own):
        p.parent.mkdir(parents=True)
        p.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
        os.utime(p, (old, old))
    d2.write_text("Q. Written today?\n", encoding="utf-8")  # this session's
    take = layout.Take(own.parent)
    take.details.mkdir()
    take.meta.write_text('{"topic": "Fire"}', encoding="utf-8")
    take.wav.write_bytes(b"audio")
    (own.parent / layout.MADE_FROM).write_text("idea: a fire\n", encoding="utf-8")
    heard = Counter(state.scripts_changed)
    moved = state.archive_earlier_drafts()
    assert [m.name for m in moved] == [d1.parent.name, label] and len(heard) == 1
    assert not d1.exists() and d2.exists()
    # "(a new script)" really writes one (it reused the old one, 2026-12-23); the audio stays
    assert not own.exists() and take.wav.exists() and take.meta.exists()
    assert {f.name for f in moved[1].iterdir()} == {layout.SCRIPT, layout.SCRIPT_META,
                                                    layout.MADE_FROM}  # fmt: skip
    assert state.archive_earlier_drafts() == [] and len(heard) == 1  # nothing moved: no news


def test_a_recordings_own_script_is_only_replaced_when_the_job_changed(state):
    """Adding a recording to a finished job mustn't write and record the finished ones again."""
    from steno_dictation.jobs import made_from, parse_job

    state.job.update(idea="a fire", drafts=[], variants=[{"category": "qa", "wpm": 200}])
    ((_, own),) = state.planned_scripts()
    own.parent.mkdir(parents=True)
    own.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    job = parse_job(state.job_yaml())
    v = job.variants[0]
    (own.parent / layout.MADE_FROM).write_text(made_from(
        job, v.category, v.length() * v.wpm, v.speakers, v.temperature, 7),
        encoding="utf-8")  # fmt: skip
    os.utime(own, (1, 1))
    state.job["variants"].append({"category": "literary", "wpm": 180})
    assert state.script_status(own) == "session" and state.archive_earlier_drafts() == []
    state.job["idea"] = "a flood"
    assert state.script_status(own) == "earlier"
    assert len(state.archive_earlier_drafts()) == 1 and not own.exists()


def test_a_recordings_own_earlier_script_is_kept_when_opened_and_counts_as_to_write(
        state, monkeypatch):  # fmt: skip
    import steno_dictation.service.preflight as pf

    state.job["drafts"], state.job["variants"] = [], [{"category": "qa", "wpm": 200}]
    ((_, own),) = state.planned_scripts()
    own.parent.mkdir(parents=True)
    own.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    (own.parent / layout.MADE_FROM).write_text("idea: something else\n", encoding="utf-8")
    os.utime(own, (1, 1))
    asked = []
    monkeypatch.setattr(pf, "check", lambda *a, **k: asked.append(k["will_write"]))
    state.preflight(False)
    state.open_script(own)
    state.preflight(False)
    assert asked == [True, False] and state.archive_earlier_drafts() == [] and own.exists()


@pytest.mark.parametrize("yaml_text, key, value, left_out", [
    ("idea: 5", "idea", "5", []),
    ("guidance: [a]", "guidance", None, ["guidance"]),
    ("llm: ollama", "llm", None, ["llm"]),
    ("briefs: abc", "briefs", None, ["briefs"]),
    ("briefs: {qa: 5, literary: calm}", "briefs", {"literary": "calm"}, ["briefs: qa"]),
    ("drafts: [qa, null]", "drafts", [], ["drafts, number 1", "drafts, number 2"]),
    ("variants: [qa, {wpm: 200}]", "variants", [{"wpm": 200}], ["variants, number 1"]),
    ("variants: 3", "variants", None, ["variants"]),
    ("include: [5, fire]", "include", ["5", "fire"], []),
    ("include: [{term: fire, min: lots}]", "include", [{"term": "fire"}],
     ["include, number 1: min"]),
    ("sources: [5, a fire]", "sources", ["a fire"], ["sources, number 1"]),
    ("drafts: [{name: qa, temperatures: 0.5, count: many}]", "drafts", [{"name": "qa"}],
     ["drafts, number 1: temperatures", "drafts, number 1: count"]),
    ("variants: [{wpm: 9000}]", "variants", [{"wpm": 9000}], []),  # the job's check names it
])  # fmt: skip
def test_a_job_file_with_the_wrong_kind_of_value_opens_without_it(
        state, tmp_path, yaml_text, key, value, left_out):  # fmt: skip
    path = tmp_path / "edited.yaml"
    path.write_text(f"name: edited\n{yaml_text}\n", encoding="utf-8")
    state.open(path)
    assert state.get(key) == value and state.left_out == left_out and not state.dirty


def test_opening_a_damaged_job_file_fills_every_page(qtbot, tmp_path, qapp):
    import sys

    from gui_helpers import make_window

    win = make_window(qtbot, tmp_path)
    path = tmp_path / "edited.yaml"
    path.write_text("name: edited\nidea: 5\nllm: ollama\nbriefs: abc\ndrafts: [qa, null]\n"
                    "variants: [qa]\ninclude: [5, {term: fire, min: lots}]\nsources: [5]\n",
                    encoding="utf-8")  # fmt: skip
    with qtbot.captureExceptions() as raised:
        win.state.open(path)
        qapp.processEvents()
    assert raised == [], sys.stderr
    assert win.state.get("idea") == "5"


def test_nothing_is_saved_while_the_jobs_folder_moves(state):
    state.hold_saves(True)
    assert state.locked
    for act in (state.save, state.check_can_save, lambda: state.start_run(False)):
        with pytest.raises(OSError, match="being moved"):
            act()
    state.hold_saves(False)  # it failed or was cancelled
    state.check_can_save()
    assert not state.locked and state.save().exists()


def test_opening_a_job_file_makes_it_this_jobs_file(state, tmp_path):
    job = tmp_path / "fire.yaml"
    job.write_text("name: fire\nidea: x\nvariants: [{category: qa}]\n", encoding="utf-8")
    state.open(job)
    assert state.path == job and state.save_target() == job
    assert state.recent_jobs() == [job.resolve()]
    state.open(job, template=True)  # an example: Save goes to the job's folder
    assert state.path is None and state.save_target() == state.output_dir() / layout.JOB_FILE


@pytest.mark.parametrize("where", [
    "C:/aaa/folder/job.yaml", "C:/zzz/folder/job.yaml",  # someone's own job.yaml
    "OUT/jobs/other/custom.yaml", "OUT/jobs/other/zz.yaml",  # another name in a job folder
])  # fmt: skip
def test_save_goes_to_the_file_the_job_came_from(state, tmp_path, where):
    import steno_dictation.gui.state as state_mod

    state.path = Path(where.replace("OUT", str(state_mod.OUTPUT_DIR)))
    assert state.save_target() == state.path


def test_save_follows_a_renamed_job_to_its_new_folder(state):
    import steno_dictation.gui.state as state_mod

    state.path = state_mod.OUTPUT_DIR / "jobs" / "old-name" / layout.JOB_FILE
    assert state.save_target() == state.output_dir() / layout.JOB_FILE


def test_recent_jobs_move_to_the_top_without_losing_others(state, tmp_path):
    files = [tmp_path / f"{n}.yaml" for n in ("b", "a", "c")]
    for f in files:
        f.write_text("name: x\n", encoding="utf-8")
        state.remember_recent(f)
    state.remember_recent(files[0])  # b again
    assert state.recent_jobs() == [p.resolve() for p in (files[0], files[2], files[1])]


def test_a_run_starts_with_writing_and_recording_as_usual(state):
    assert state.start_run(scripts_only=False) == 1
    assert state.service.started == [(False, False, False)]


def test_service_events_refresh_scripts_and_the_lock(state):
    scripts = Counter(state.scripts_changed)
    locked = Counter(state.locked_changed)
    state._on_service_event(RunEvent(1, "log", {"text": "hi"}))
    assert len(scripts) == 0
    state._on_service_event(RunEvent(1, "script", {"label": "qa-1"}))
    assert len(scripts) == 1  # a new script: Review refreshes
    state.service.info = RunInfo(run_id=1, state=RunState.RUNNING)
    state._on_service_event(RunEvent(1, "state", {"state": "running"}))
    assert state.locked and locked.calls == [(True,)] and len(scripts) == 1
    state.service.info = RunInfo(run_id=1, state=RunState.DONE)
    state._on_service_event(RunEvent(1, "state", {"state": "done"}))
    assert not state.locked and len(scripts) == 2  # finished: everything it wrote shows
    state._on_service_event(RunEvent(1, "warning", {"text": "no videos"}))
    assert len(scripts) == 2 and len(locked) == 2


# --- SystemInfo and the GUI-thread garbage collector -----------------------------------------
def test_a_failed_probe_keeps_what_was_known_and_says_why(qtbot):
    from steno_dictation.gui.system_info import SystemInfo

    info = SystemInfo()
    info._probed(("hw", "ollama", {"anthropic": True}), None)
    assert (info.hw, info.ollama, info.keys, info.error) == (
        "hw", "ollama", {"anthropic": True}, None)  # fmt: skip
    info._probed(None, RuntimeError("NVML exploded"))
    assert "couldn't be checked" in info.error and "NVML" not in info.error and info.hw == "hw"


def test_sampling_starts_one_monitor_and_reports_each_reading(qtbot, monkeypatch):
    import steno_dictation.service.system as system
    from steno_dictation.gui.system_info import SystemInfo

    made = []

    class Monitor:
        def __init__(self):
            made.append(self)

        def sample(self):
            return "reading"

    monkeypatch.setattr(system, "SystemMonitor", Monitor)
    info = SystemInfo()
    readings = Counter(info.sampled)
    info.tick()  # not started: nothing to read
    assert len(readings) == 0
    try:
        info.start_sampling()
        info.start_sampling()
    finally:
        info._timer.stop()
    assert len(made) == 1 and info.sample == "reading" and len(readings) == 2


def test_a_sensor_hiccup_skips_one_reading_and_keeps_the_last(qtbot):
    from steno_dictation.gui.system_info import SystemInfo

    class Monitor:
        fail = False

        def sample(self):
            if self.fail:
                raise OSError("NVML: GPU is lost")
            return "reading"

    info = SystemInfo()
    readings = Counter(info.sampled)
    info._monitor = Monitor()
    info.tick()
    info._monitor.fail = True
    info.tick()  # never breaks the window
    assert info.sample == "reading" and len(readings) == 1


def test_background_work_finishing_after_its_receiver_was_deleted_is_dropped(qtbot):
    from steno_dictation.gui.background import run_in_background

    calls = []

    def deleted_widget(result, error):
        calls.append(result)
        raise RuntimeError("Internal C++ object (QLabel) already deleted.")

    run_in_background(lambda: 42, deleted_widget)
    qtbot.waitUntil(lambda: calls == [42], timeout=5000)  # and no error reaches Qt


def test_any_other_error_in_the_receiver_is_not_hidden(qtbot):
    from steno_dictation.gui.background import run_in_background

    def broken(result, error):
        raise RuntimeError("a real bug")

    with qtbot.capture_exceptions() as caught:
        run_in_background(lambda: 42, broken)
        qtbot.waitUntil(lambda: bool(caught), timeout=5000)
    assert "a real bug" in str(caught[0][1])


def test_the_gc_guard_collects_the_oldest_generation_that_is_due(qtbot):
    import gc

    from steno_dictation.gui.background import GarbageCollector

    was_enabled = gc.isenabled()
    guard = GarbageCollector()
    guard._timer.stop()
    if was_enabled:
        gc.enable()
    collected = []
    counts = [(0, 0, 0)]
    guard._gc = SimpleNamespace(get_count=lambda: counts[0], collect=collected.append)
    guard._threshold = (700, 10, 10)
    for c in [(0, 0, 0), (700, 10, 10), (701, 0, 0), (701, 11, 0), (701, 11, 11)]:
        counts[0] = c
        guard.check()
    assert collected == [0, 1, 2]  # at the threshold isn't due yet; one collection per check


def test_asking_again_during_a_check_of_the_computer_starts_no_second_one(qtbot, monkeypatch):
    import steno_dictation.gui.system_info as mod

    started = []
    monkeypatch.setattr(mod, "run_in_background", lambda work, done: started.append(work))
    info = mod.SystemInfo()
    info.refresh()
    info.refresh()
    assert len(started) == 1 and info.busy
    info._probed(("hw", "ollama", {}), None)
    assert len(started) == 2 and info.busy  # that look started too early: another follows it
    info._probed(("hw", "ollama", {}), None)
    assert len(started) == 2 and not info.busy
    info.refresh()
    assert len(started) == 3


def test_a_copy_of_a_draft_written_today_isnt_the_recordings_own_script(state):
    from steno_dictation.jobs import _script_hash, read_script

    state.job.update(drafts=[], variants=[{"category": "qa", "wpm": 200}])
    ((_, own),) = state.planned_scripts()
    take = layout.Take(own.parent)
    take.details.mkdir(parents=True)
    own.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    assert state.script_status(own) == "session"
    layout.Take(own.parent).copied.write_text(
        f'{{"text": "{_script_hash(read_script(own))}"}}', encoding="utf-8"
    )
    assert state.script_status(own) == "earlier"


@pytest.mark.parametrize("path, value", [
    (("idea",), "a barn fire"), (("drafts",), [{"name": "a", "minutes": 5.0}]),
    (("drafts", 0, "name"), "a"), (("llm", "model"), None),
])  # fmt: skip
def test_setting_the_value_already_there_is_no_edit(state, path, value):
    """Leaving a field untouched marked the job unsaved and cleared Redo."""
    state.set(("drafts",), [{"name": "a", "minutes": 5.0}])
    state.set(("idea",), "a barn fire")
    state.set(("guidance",), "short answers")
    state.undo()
    state._set_dirty(False)
    steps = len(state._undo)
    state.set(path, value)
    assert not state.dirty and state.can_redo() and len(state._undo) == steps


def test_a_list_changed_in_place_still_counts_as_an_edit(state):
    state._set_dirty(False)
    drafts = state.get("drafts")
    drafts[0]["minutes"] = 9
    state.set(("drafts",), drafts)
    assert state.dirty and state.can_undo()


def test_a_job_with_an_api_key_in_it_isnt_saved(state, tmp_path):
    """It was written to a file people share, which the app then refused to open."""
    from steno_dictation.errors import UserError

    path = tmp_path / "job.yaml"
    state.save(path)
    before = path.read_bytes()
    state.set_many({"idea": "a fire sk-ant-" + "x" * 30})
    with pytest.raises(OSError, match="API key") as e:
        state.save()
    assert isinstance(e.value, UserError) and path.read_bytes() == before and state.dirty
