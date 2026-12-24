"""GUI pages, page by page (2026-11-02, from the mutation sweep; split 2026-12-17): the
chimes, the side panels, Topic, Help, Write, Review, Voices & speed, Make, Quick start, and the
2026-11-07 sweep's second pass. Progress, Grade, the Library, Set up and Settings, and the
script viewer have their own files (test_gui_*.py). Fixtures: gui_helpers."""

import json
from datetime import datetime
from types import SimpleNamespace

from gui_helpers import (  # noqa: E402, F401
    _draft,
    _fake_recording,
    _opened_urls,
    _progress,
    _save,
    _saved_attempts,
    _script,
    _setup_page,
    _state,
    fake_service,
    isolated,
    make_window,
)


def _menus(win) -> dict:
    return {m.title(): m for m in (a.menu() for a in win.menuBar().actions())}


def _source_rows(editor) -> list[str]:
    from PySide6.QtWidgets import QLabel

    out = []
    for i in range(editor.rows.count()):
        row = editor.rows.itemAt(i).widget()
        out += [w.text() for w in row.findChildren(QLabel)]
    return out


# --- chimes -----------------------------------------------------------------------------------
def test_chimes_start_loud_fade_and_the_done_chime_rises_twice(tmp_path, monkeypatch):
    import wave

    import steno_dictation.gui.sounds as sounds

    monkeypatch.setattr(sounds, "CACHE_DIR", tmp_path / "cache")

    def peaks(name, *windows):
        with wave.open(str(sounds.chime_path(name))) as w:
            frames = w.readframes(w.getnframes())
        v = [int.from_bytes(frames[i:i + 2], "little", signed=True)
             for i in range(0, len(frames), 2)]  # fmt: skip
        return [max(abs(x) for x in v[int(a * sounds.SR) : int(b * sounds.SR)]) for a, b in windows]

    start, end = peaks("step", (0.0, 0.1), (1.0, 1.1))
    assert start > 5 * end  # a soft attack, then it fades
    before, after = peaks("done", (0.13, 0.155), (0.17, 0.2))  # both made in one folder
    assert after > 1.3 * before  # the second, higher note starts at 0.16 s


def test_chimes_play_again_in_the_next_run_and_only_at_milestones(qtbot, tmp_path):
    from steno_dictation.gui.sounds import Chimes
    from steno_dictation.service import RunEvent

    chimes = Chimes(_state(tmp_path))
    played = []
    chimes.play = played.append

    def run(run_id, *events):
        for kind, data in events:
            chimes._event(RunEvent(run_id, kind, data))

    run(1, ("state", {"state": "starting"}), ("phase", {"name": "llm"}), ("log", {"text": "x"}))
    assert played == []  # still writing
    run(1, ("phase", {"name": "tts"}), ("phase", {"name": "check"}), ("state", {"state": "done"}))
    assert played == ["step", "done"]  # no video: the takes are saved when it's done
    played.clear()
    # the next run has scripts already: it starts with the voices
    run(2, ("state", {"state": "starting"}), ("phase", {"name": "tts"}),
        ("phase", {"name": "check"}), ("phase", {"name": "video"}),
        ("state", {"state": "done"}))  # fmt: skip
    assert played == ["step", "done"]


# --- side panels ------------------------------------------------------------------------------
def test_log_panel_shows_this_runs_log_and_errors_only(qtbot):
    from PySide6.QtCore import QObject, Signal

    from steno_dictation.gui.panels import LogPanel
    from steno_dictation.service import RunEvent

    class FakeState(QObject):
        run_event = Signal(object)
        job_reset = Signal()

    state = FakeState()
    state.run = SimpleNamespace(run_id=2)
    panel = LogPanel(state)
    qtbot.addWidget(panel)
    for ev in (RunEvent(1, "log", {"text": "an earlier run"}), RunEvent(2, "log", {"text": "one"}),
               RunEvent(2, "phase", {"name": "tts"}), RunEvent(2, "state", {"state": "running"}),
               RunEvent(2, "engine", {"name": "qwen3tts"}), RunEvent(2, "done", {}),
               RunEvent(2, "error", {"message": "out of memory"}),
               RunEvent(2, "state", {"state": "stopping"})):  # fmt: skip
        state.run_event.emit(ev)
    assert panel.text.toPlainText() == "one\nProblem: out of memory"
    state.run_event.emit(RunEvent(2, "state", {"state": "starting"}))
    assert panel.text.toPlainText() == ""


def test_system_panel_shows_readings_with_or_without_a_gpu(qtbot, tmp_path):
    from steno_dictation.gui.panels import SystemPanel
    from steno_dictation.service.system import GpuSample, Sample

    panel = SystemPanel(_state(tmp_path))
    qtbot.addWidget(panel)
    panel._sample(Sample(0, 12.4, 10.5, 32.0, None, ()))
    texts = {k: v.text() for k, v in panel.values.items()}
    assert texts == {
        "cpu": "12%",
        "ram": "10.5 / 32 GB",
        "gpu": "no NVIDIA graphics card",
        "vram": "no NVIDIA graphics card",
        "gtemp": "no NVIDIA graphics card",
        "power": "no NVIDIA graphics card",
    }
    panel._sample(Sample(1, 50.0, 11.0, 32.0, None, (GpuSample(0, 87.0, 20.5, 32.0, 64.0, None),)))
    texts = {k: v.text() for k, v in panel.values.items()}
    assert texts["gpu"] == "87%" and texts["vram"] == "20.5 / 32 GB"
    assert texts["gtemp"] == "64 °C" and texts["power"] == "n/a"
    assert panel.lines["vram"].maximum == 32.0 and panel.lines["ram"].maximum == 32.0


# --- Topic --------------------------------------------------------------------------------------


def test_topic_sources_list_add_files_and_remove_one(qtbot, tmp_path):
    from PySide6.QtWidgets import QToolButton

    win = make_window(qtbot, tmp_path)
    editor = win.pages["idea"].sources
    notes = tmp_path / "notes.TXT"
    notes.write_text("x", encoding="utf-8")
    (tmp_path / "tool.exe").write_bytes(b"")
    editor.add_files([notes, tmp_path / "tool.exe", tmp_path / "missing.txt"])
    assert win.state.get("sources") == [{"file": str(notes.resolve())}]
    win.state.set(("sources",), ["https://example.com/a", {"text": "A long\nstory " * 20},
                                 {"url": "https://example.com/b"}])  # fmt: skip
    editor.refresh()
    shown = _source_rows(editor)
    assert shown[0] == "https://example.com/a" and shown[2] == "https://example.com/b"
    assert shown[1].startswith("A long story A long") and shown[1].endswith("…")
    assert len(shown[1]) == 141
    remove = [b for b in editor.findChildren(QToolButton) if b.toolTip() == "Remove this source"
              and b.isVisibleTo(editor)]  # fmt: skip
    remove[1].click()
    assert win.state.get("sources") == ["https://example.com/a", {"url": "https://example.com/b"}]
    editor.set_editable(False)
    assert not any(b.isEnabled() for b in editor.buttons)


def test_topic_says_when_include_and_avoid_words_clash(qtbot, tmp_path, monkeypatch):
    import steno_dictation.vocab.check as check

    asked = []

    def conflicts(inc, exc):
        asked.append(([r.term for r in inc], [r.term for r in exc]))
        return [("fire", "fires")]

    monkeypatch.setattr(check, "conflicts", conflicts)
    win = make_window(qtbot, tmp_path)
    win.state.set(("include",), [{"term": "fire"}], "undo")
    win.state.set(("exclude",), [{"term": "fires"}], "undo")
    page = win.pages["idea"]
    page.exclude.checked.emit()  # the avoid list was checked: look for clashes
    qtbot.waitUntil(lambda: page.conflict.isVisibleTo(page), timeout=5000)
    assert asked[-1] == (["fire"], ["fires"])
    assert "“fire” (must include) and “fires” (must avoid)" in page.conflict.text.text()
    page._show_conflicts([("fire", "fires")], RuntimeError("no dictionary"))
    assert not page.conflict.isVisibleTo(page)  # a failed lookup claims no clash


def test_topic_source_mode_and_names_follow_the_job_both_ways(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    win.state.set(("source_mode",), "reimagine")
    win.state.set(("keep_names",), True)
    assert page.mode_retell.isChecked() and page.keep_names.isChecked()
    page.mode_inspired.click()
    assert win.state.get("source_mode") == "inspired"


def test_the_topic_step_is_done_with_a_source_alone(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    win.state.set(("idea",), "")
    assert not page.done()
    win.state.set(("sources",), [{"url": "https://example.com/a"}])
    assert page.done()


def test_topic_warns_when_required_words_crowd_the_shortest_script(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["idea"]
    six = [{"term": w, "min": 5} for w in ("alpha", "beta", "gamma", "delta", "kappa", "sigma")]
    win.state.set(("include",), six[:5])  # 25 uses in 5 minutes at 225 WPM (1,125 words)
    assert not page.crowded.isVisibleTo(page)
    win.state.set(("include",), six)
    assert page.crowded.isVisibleTo(page)
    assert ("30 required uses in a script of about 1,125 words. Past about 28"
            in page.crowded.text.text())  # fmt: skip
    win.state.set(("drafts", 0, "minutes"), 10)  # set on Write: a longer script takes them
    assert not page.crowded.isVisibleTo(page)
    win.state.set(("variants",), [{"wpm": 225, "minutes": 2}])  # a 2-minute take writes its own
    assert "about 450 words. Past about 11" in page.crowded.text.text()
    win.state.set(("variants",), "not a list")  # a broken job: the run bar says so
    assert page.crowded.isVisibleTo(page)


def test_required_word_counts_run_from_1_to_5(qtbot, tmp_path):
    from PySide6.QtWidgets import QFrame, QLineEdit

    from steno_dictation.gui.script_viewer import job_rules
    from steno_dictation.vocab import KeywordRule

    win = make_window(qtbot, tmp_path)
    chips = win.pages["idea"].include
    win.state.set(("include",), [{"term": "ash", "min": 9}, {"term": "soot"}])  # an older job
    boxes = [c.findChild(QLineEdit) for c in chips.chips.findChildren(QFrame, "chip")
             if not c.isHidden()]  # fmt: skip
    assert [b.text() for b in boxes] == ["5", "3"] and boxes[0].validator().top() == 5
    assert job_rules(win.state) == (KeywordRule("ash", 5), KeywordRule("soot", 3))


def test_editors_on_editing_pages_lock_during_a_run(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    win.state.locked_changed.emit(True)
    assert not win.pages["idea"].keep_names.isEnabled()
    assert not win.pages["audio"].voice.combo.isEnabled()
    assert not win.pages["quick"].topic.isEnabled()
    assert [b.text() for b in win.pages["idea"].sources.buttons if b.isEnabled()] == []
    win.state.locked_changed.emit(False)
    assert win.pages["quick"].topic.isEnabled() and win.pages["idea"].keep_names.isEnabled()


# --- Help ---------------------------------------------------------------------------------------
def test_help_engine_table_marks_personal_use_and_no_graphics_memory():
    from steno_dictation.gui.pages.help import HELP_DIR, _engines, topic_text
    from steno_dictation.service.recommend import ENGINE_SPECS

    table = _engines()
    for s in ENGINE_SPECS:
        row = next(line for line in table.splitlines() if line.startswith(f"| {s.label} |"))
        assert ("(personal use only)" in row) == s.personal_only
        assert ("none needed" in row) == (not s.vram_gb)
    assert topic_text("glossary") == (HELP_DIR / "glossary.md").read_text(encoding="utf-8")


def test_help_search_shows_matching_topics_and_finds_the_word(qtbot, tmp_path):
    from PySide6.QtCore import Qt

    from steno_dictation.gui.pages.help import topic_text

    win = make_window(qtbot, tmp_path)
    page = win.pages["help"]
    page.show_topic("glossary")
    page.search.setText("Gemma")  # in some topics, not in the glossary
    current = page.topics.currentItem()
    tid = current.data(Qt.ItemDataRole.UserRole)
    assert not current.isHidden() and "gemma" in topic_text(tid).lower()
    hits = [i for i in range(page.topics.count()) if not page.topics.item(i).isHidden()]
    assert len(hits) > 1 and page.topics.currentRow() == hits[0]  # the first match
    assert page.view.textCursor().selectedText().lower() == "gemma"  # and the word found
    page.topics.setCurrentRow(hits[-1])  # another match: the word is found there too
    assert page.view.textCursor().selectedText().lower() == "gemma"
    page.search.setText("gemma ")  # still a match: it stays on this topic
    assert page.topics.currentRow() == hits[-1]


def test_a_help_link_can_open_a_topic_at_a_heading(qtbot, tmp_path):
    """2026-11-12: "topic#Heading text" opens the topic and puts that heading in view. The
    headings below are the ones the screens' links are meant to land on: renaming one in a
    help file must not go unnoticed."""
    from steno_dictation.gui.pages.help import TOPICS

    win = make_window(qtbot, tmp_path)
    page = win.pages["help"]
    ids = [t[0] for t in TOPICS]
    for anchor in (
        "start#What Set up downloads",
        "troubleshooting#The graphics card",
        "troubleshooting#What the app retries by itself",
        "troubleshooting#When a run doesn't finish",
        "glossary#How speed is counted",
        "glossary#The checks on each recording",
        "ai#How the writer uses sources",
        "ai#What to check before you record",
        "engines#Why there are two downloads",
        "engines#Commercial use",
        "grading#How the score is worked out",
        "running#The steps, in order",
        "ollama#Online writers and the Allow switch",
        "how#Why the speed is exact",
    ):
        topic, _, heading = anchor.partition("#")
        win.state.help_requested.emit(anchor)  # the way a link asks (app._help)
        assert win.current_page is page and page.topics.currentRow() == ids.index(topic)
        block = page.view.textCursor().block()
        assert block.text() == heading and block.blockFormat().headingLevel(), anchor
    page.search.setText("zzzz")  # a search that hides every topic doesn't hide a link's
    page.show_topic("glossary#the CHECKS on EACH recording")  # case doesn't matter
    assert page.topics.currentRow() == ids.index("glossary") and not page.search.text()
    assert page.view.textCursor().block().text() == "The checks on each recording"
    page.show_topic("glossary#No such heading")  # unknown heading: the topic, at its start
    assert page.topics.currentRow() == ids.index("glossary")
    page.show_topic("nothing#Anything")  # unknown topic: nothing changes
    assert page.topics.currentRow() == ids.index("glossary")


# --- Write, Review, Voices & speed, Make, Quick start -------------------------------------------
def test_recording_an_earlier_script_matches_its_cast_and_kind(tmp_path):
    from steno_dictation.gui.pages.scripts import take_for_script

    def script(meta):
        d = tmp_path / f"s{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        (d / "script.txt").write_text("Q. Hi?\n", encoding="utf-8")
        if meta is not None:
            (d / "script.json").write_text(json.dumps(meta), encoding="utf-8")
        return d / "script.txt"

    def take(meta):
        t = take_for_script(script(meta))
        return t["category"], t.get("speakers")

    assert take(None) == ("qa", 2)  # nothing known: a Q&A with two voices
    assert take({"category": "qa", "cast": [{}, {}, {}]}) == ("qa", 3)
    assert take({"category": "qa", "cast": [{}] * 6}) == ("qa", 4)
    assert take({"category": "literary", "cast": [{}] * 3}) == ("literary", None)
    assert take({"category": "nonsense"}) == ("qa", 2)


def test_a_new_draft_set_gets_a_free_name(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["scripts"]
    win.state.set(("drafts",), [{"name": "set1"}, {"name": "set2"}, {"name": "qa"}])
    assert page._new_set()["name"] == "set3"
    win.state.set(("drafts",), None)
    assert page._new_set()["name"] == "set1"


def test_review_record_adds_a_recording_and_keeps_the_others(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["review"]
    other = _script(tmp_path / "elsewhere")
    page.open_earlier(other)
    before = list(win.state.get("variants"))
    page._record()
    assert win.state.get("variants")[:-1] == before
    assert win.state.get("variants")[-1]["script"] == str(other)
    assert win.current_page is win.pages["audio"]


def test_make_button_text_and_a_recordings_description():
    from steno_dictation.gui.pages.audio import describe_take
    from steno_dictation.gui.pages.make import make_text

    assert make_text(0, True) == "Make recordings"
    assert make_text(1, True) == "Make 1 audio recording + video"
    assert make_text(2, False) == "Make 2 audio recordings"
    v = SimpleNamespace(draft="qa-2", script=None, minutes=0, method="actual", wpm=225.0)
    assert describe_take(v) == "qa-2 at 225 WPM in actual words"
    v.method = "syllabic"
    assert describe_take(v) == "qa-2 at 225 WPM"


def test_the_make_plan_draws_pictures_only_when_settings_allow(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["make"]
    win.state.set(("video",), True)
    win.state.settings["illustrate"] = False  # Settings → Video pictures
    page._update()
    assert "Describe a picture per scene" not in page.make_btn.toolTip()
    assert "Draw a picture for each scene" not in page.make_btn.toolTip()
    assert "Make a video of each recording" in page.make_btn.toolTip()
    win.state.settings["illustrate"] = True
    page._update()
    assert "Draw a picture for each scene" in page.make_btn.toolTip()


def test_the_make_summary_lists_the_first_recordings_and_counts_missing_scripts(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["make"]
    win.state.set(("variants",), [{"draft": f"qa-{i % 3 + 1}", "wpm": 200 + i} for i in range(13)])
    win.state.validate()
    page._update()
    assert page.summary.text().startswith("13 recordings: qa-1 at 200 WPM, qa-2 at 201 WPM")
    assert page.summary.text().endswith(", and 7 more.") and page.make_btn.isEnabled()
    tip = page.make_btn.toolTip()
    assert "<li>and 1 more</li>" in tip and "Write 3 missing script(s)" in tip
    _draft(win, "qa-1")
    page._update()
    assert "Write 2 missing script(s)" in page.make_btn.toolTip()


def test_quick_start_voices_only_for_qa_and_stops_during_a_run(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["quick"]
    page.kind.setCurrentIndex(page.kind.findData("literary"))
    assert not page.voices.isEnabled() and page.wpm.value() == 180
    assert "speakers" not in page.plan()["drafts"][0]
    page.kind.setCurrentIndex(page.kind.findData("qa"))
    assert page.voices.isEnabled() and page.plan()["drafts"][0]["speakers"] == page.voices.value()
    page._run_changed(SimpleNamespace(active=True))
    assert not page.go.isEnabled()
    page._run_changed(SimpleNamespace(active=False))
    assert page.go.isEnabled()


def test_step_pages_are_numbered_in_their_titles(qtbot, tmp_path):
    from PySide6.QtWidgets import QLabel

    win = make_window(qtbot, tmp_path)
    titles = {pid: [w.text() for w in page.findChildren(QLabel)]
              for pid, page in win.pages.items()}  # fmt: skip
    assert "1. Pick a topic" in titles["idea"] and "8. Track progress" in titles["progress"]
    assert "Help" in titles["help"] and not any(t.endswith(". Help") for t in titles["help"])


# --- from the 2026-11-07 sweep's second pass: decisions no test was looking at -----------------
def test_making_and_rewriting_are_off_without_recordings_and_during_a_run(qtbot, tmp_path):
    from steno_dictation.service import RunState

    win = make_window(qtbot, tmp_path, mode="hang")
    make, write = win.pages["make"], win.pages["scripts"]
    make._update()
    write._update_action()
    assert make.make_btn.isEnabled() and write.rewrite.isEnabled()

    variants = win.state.get("variants")
    win.state.set(("variants",), [])
    win.state.validate()
    make._update()
    assert not make.make_btn.isEnabled()
    win.state.set(("variants",), variants)
    win.state.validate()

    win.state._set_dirty(False)
    win.state.start_run(scripts_only=True)
    try:
        qtbot.waitUntil(lambda: win.state.run.state is RunState.RUNNING, timeout=5000)
        make._update()
        write._update_action()
        assert not make.make_btn.isEnabled() and not write.rewrite.isEnabled()
    finally:
        win.close()
    assert win.state.run.state is RunState.STOPPED


def test_the_make_plan_says_only_what_this_job_will_do(qtbot, tmp_path):
    from steno_dictation.jobs import parse_job

    page = make_window(qtbot, tmp_path).pages["make"]
    base = "idea: y\nvariants: [{wpm: 200, minutes: 1}]\n"
    plain = page._plan_text(parse_job(base + "introductions: false\nasr: false\nmp3: false\n"))
    assert "introductions" not in plain and "speech recognition" not in plain
    assert "Save WAV, the answer key" in plain
    full = page._plan_text(parse_job(base + "introductions: true\nasr: true\nmp3: true\n"))
    assert "speaker introductions" in full and "speech recognition" in full
    assert "Save WAV and MP3, the answer key" in full
    takes = ", ".join(f"{{name: t{i}, wpm: 200, minutes: 1}}" for i in range(12))
    assert "more</li>" not in page._plan_text(parse_job(f"idea: y\nvariants: [{takes}]\n"))


def test_the_write_plan_warns_before_replacing_and_mentions_required_words(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _draft(win, "qa-1")
    page = win.pages["scripts"]
    tip = page.write_btn.toolTip()
    assert "Replace the existing" not in tip and "required words" not in tip
    win.state.set(("include",), [{"term": "cranium"}])
    page._update_action()
    assert "revised until it uses your words" in page.write_btn.toolTip()
    page.rewrite.setChecked(True)
    assert "kept under Earlier scripts" in page.write_btn.toolTip()

    scripts = [(f"s{i}", tmp_path / f"s{i}") for i in range(9)]
    assert "s7 …" not in page._plan_text(scripts[:8], "x", False) and "s7" in page._plan_text(
        scripts[:8], "x", False)  # fmt: skip
    assert "s0, s1, s2, s3, s4, s5, s6, s7 …" in page._plan_text(scripts, "x", False)
    assert "…" not in page._plan_text(scripts[:2], "x", False)


def test_the_write_button_names_a_cloud_writer_by_its_provider(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["scripts"]
    win.state.set(("llm",), {"provider": "openai"})
    page._update_action()
    assert page.write_btn.text() == "Write 3 scripts with openai"
    win.state.set(("llm",), {"provider": "anthropic"})
    page._update_action()
    assert page.write_btn.text() == "Write 3 scripts with anthropic"


def test_closing_with_unsaved_script_edits_asks_and_no_keeps_it_open(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    sb = QMessageBox.StandardButton
    win = make_window(qtbot, tmp_path)
    win.state._set_dirty(False)
    viewer = win.pages["review"].viewer
    viewer.set_path(_draft(win) / "script.txt")
    viewer.text.setPlainText("Q. Changed?\nA. Yes.\n")
    answers = {"Unsaved script edits": sb.Cancel}
    asked = []

    def answer(parent, title, text, buttons=sb.Yes | sb.No, *a, **k):
        asked.append(title)
        return answers.get(title, sb.Discard if buttons & sb.Discard else sb.Yes)

    monkeypatch.setattr(QMessageBox, "question", answer)
    assert not win.close() and asked == ["Unsaved script edits"]  # asked once, not twice
    answers["Unsaved script edits"] = sb.Discard
    assert win.close()


def test_the_script_viewer_knows_an_edit_either_way_and_says_when_its_locked(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    viewer = win.pages["review"].viewer
    path = _draft(win) / "script.txt"
    viewer.set_path(path)
    assert viewer.set_path(path) is True  # already showing it: nothing to ask or do
    assert not viewer.modified and viewer.status.text() == ""
    for text in ("A. sorts before the saved text", "Z. sorts after it"):
        viewer.text.setPlainText(text)
        assert viewer.modified and viewer.status.text() == "Edited, not saved yet."
    viewer.set_locked(True)
    assert viewer.status.text() == "Can't be edited while scripts or recordings are being made."
    viewer.set_locked(False)
    assert viewer.status.text() == "Edited, not saved yet."


def test_a_job_that_doesnt_parse_still_lists_only_this_sessions_scripts(qtbot, tmp_path):
    import os

    win = make_window(qtbot, tmp_path)
    new = _draft(win, "new") / "script.txt"
    old = _draft(win, "old") / "script.txt"
    long_ago = win.state.session_start - 1000
    os.utime(old, (long_ago, long_ago))
    win.state.set(("wpm",), "fast")  # no longer a job
    assert win.state.planned_scripts() == [("new", new)]


def test_review_is_done_only_when_there_are_scripts_and_all_are_written(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["review"]
    page._planned = []
    assert not page.done()
    page.rescan()
    assert not page.done()
    _draft(win, "qa-1")
    page.rescan()
    assert not page.done()
    _draft(win, "qa-2")
    _draft(win, "qa-3")
    page.rescan()
    assert page.done()


def test_review_keeps_the_picked_script_when_the_list_is_rebuilt(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["review"]
    for name in ("qa-1", "qa-2", "qa-3"):
        _draft(win, name)
    page.rescan()
    page.list.setCurrentRow(1)  # the middle one: neither the first nor the last written
    assert page.viewer.path.parent.name == "qa-2"
    page.rescan()
    assert page.list.currentRow() == 1


def test_with_nothing_picked_progress_offers_discard_not_restore(qtbot, tmp_path):
    _save(datetime(2026, 10, 1, 9, 0))
    page = _progress(qtbot, tmp_path)
    page.table.clearSelection()
    page._selection_changed()
    assert page.discard_btn.text() == "Discard"


def test_settings_says_what_it_knows_about_this_computer(qtbot, tmp_path):
    from steno_dictation.service.recommend import OllamaStatus
    from steno_dictation.service.system import Hardware

    win = make_window(qtbot, tmp_path)
    page, info = win.pages["settings"], win.state.system
    info.hw, info.error, info.keys = None, "", {}
    page._show_system()
    assert page.computer.text() == "Checking this computer…"
    info.error = "The graphics card and Ollama couldn't be checked."
    page._show_system()
    assert page.computer.text() == "The graphics card and Ollama couldn't be checked."

    info.hw = Hardware("Windows", "cpu", 8, 16, 32.0, ())
    info.ollama = None  # not asked yet: no claim either way
    page._show_system()
    assert "Ollama" not in page.computer.text()
    info.ollama = OllamaStatus(False, "h")
    page._show_system()
    assert "not running or not installed" in page.computer.text()
    info.ollama = OllamaStatus(True, "h", version="0.12.0")
    page._show_system()
    assert "Ollama 0.12.0, with nothing downloaded yet" in page.computer.text()


def test_grade_starts_on_this_jobs_newest_recording_and_nothing_without_one(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["grade"]
    page._fill_recordings()
    assert page._recording is None  # only "Another answer key file…" is there
    import os

    job = win.state.get("name")
    _fake_recording(tmp_path, job=job, name="mine1")
    _fake_recording(tmp_path, job=job, name="mine2")
    mine = _fake_recording(tmp_path, job=job, name="mine3")  # a job's recordings go by name
    for other in ("a-other-job", "zz-other-job"):  # older jobs: listed after this one
        _fake_recording(tmp_path, job=other, name="r1")
        os.utime(tmp_path / "outputs" / "jobs" / other, (1_000_000, 1_000_000))
    page._fill_recordings()
    assert page.recording.currentData() == str(mine)


def test_the_script_list_offers_each_draft_and_whole_sets(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    page = win.pages["audio"]
    drafts = [{"name": "a"}, {"name": "b", "count": 3},
              {"name": "c", "temperatures": [0.5, 1.0]}, {"count": 2}]  # fmt: skip
    win.state.set(("drafts",), drafts)
    assert page._script_choices() == ["a", "b", "b-1", "b-2", "b-3", "c", "c-1", "c-2"]
    assert page._draft_labels() == {"b": "b · all 3 scripts", "c": "c · all 2 scripts"}
    win.state.set(("variants",), [{"script": "x.txt"}, {"script": "x.txt"}, {"wpm": 200}])
    assert page._file_choices() == ["x.txt"]


def test_a_set_only_asks_for_speakers_when_it_writes_q_and_a(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    sets = win.pages["scripts"].sets
    win.state.set(("drafts",), [{"name": "a", "category": "qa"},
                                {"name": "b", "category": "literary"}])  # fmt: skip
    sets.refresh()
    assert not sets._rows[0]["speakers"].widget.isHidden()
    assert sets._rows[1]["speakers"].widget.isHidden()


def test_the_sidebar_numbers_the_steps_and_only_set_up_speaks_for_the_computer(
    qtbot, tmp_path, monkeypatch
):
    from steno_dictation.service.system import Hardware

    win = make_window(qtbot, tmp_path)
    win.state.system.hw = None
    win.nav["setup"].setToolTip("")
    win._update_steps()
    assert win.nav["idea"].text() == "  1  Pick a topic"
    assert win.nav["settings"].text() == "  Settings"
    assert win.nav["setup"].toolTip() == ""  # not checked yet: no claim either way
    win.state.system.hw = Hardware("Windows", "cpu", 8, 16, 32.0, ())
    win.nav["idea"].setToolTip("")
    for ready, tip in ((False, "Something this computer needs is missing: open Set up."),
                       (True, "Everything needed is ready.")):  # fmt: skip
        monkeypatch.setattr(win.pages["setup"], "done", lambda ready=ready: ready)
        win._update_steps()
        assert win.nav["setup"].toolTip() == tip
    assert win.nav["idea"].toolTip() == ""


def test_the_run_menu_follows_whether_the_job_can_run(qtbot, tmp_path):
    """A new job has no topic, so these start off grey: filling it in has to turn them on,
    with no run having started (they only followed runs until 2026-11-07)."""
    win = make_window(qtbot, tmp_path)
    assert win.act_scripts.isEnabled() and win.act_takes.isEnabled()
    win.state.set(("idea",), "")
    win.state.validate()
    assert not win.act_scripts.isEnabled() and not win.act_takes.isEnabled()
    win.state.set(("idea",), "a warehouse fire")
    win.state.validate()
    assert win.act_scripts.isEnabled() and win.act_takes.isEnabled()


def test_the_run_menu_writes_scripts_or_makes_recordings(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    runs = []
    monkeypatch.setattr(win, "start_run", lambda *a, **k: runs.append((a, k)))
    win.act_scripts.trigger()
    win.act_takes.trigger()
    assert runs == [((), {"scripts_only": True}), ((False,), {})]


def test_the_view_menu_goes_to_the_pages_and_shows_panels_and_the_theme(qtbot, tmp_path):
    from PySide6.QtGui import QKeySequence

    win = make_window(qtbot, tmp_path)
    view = _menus(win)["&View"].actions()
    first, second, *_ = list(win.pages)
    by_key = {a.shortcut().toString(): a for a in view if not a.shortcut().isEmpty()}
    assert by_key[QKeySequence("Ctrl+1").toString()].text() == win.pages[first].title
    by_key[QKeySequence("Ctrl+2").toString()].trigger()
    assert win.current_page is win.pages[second]
    assert len(by_key) == 9 and QKeySequence("Ctrl+9").toString() in by_key  # Ctrl+1 to 9 only
    assert win.docks["tips"].toggleViewAction() in view  # the panels can be shown again
    assert all(a.isCheckable() for a in win.theme_actions.values())
    assert win.theme_actions["light"].isChecked()  # the theme in use is ticked


def test_the_help_menu_opens_its_topic(qtbot, tmp_path):
    from steno_dictation.gui.pages.help import TOPICS

    win = make_window(qtbot, tmp_path)
    _last_id, last_title, _ = TOPICS[-1]
    helps = {a.text(): a for a in _menus(win)["&Help"].actions()}
    helps[last_title].trigger()
    assert win.current_page is win.pages["help"]
    assert win.pages["help"].topics.currentRow() == len(TOPICS) - 1


def test_an_example_from_the_menu_opens_as_a_template(qtbot, tmp_path, monkeypatch):
    win = make_window(qtbot, tmp_path)
    opened = []
    monkeypatch.setattr(win, "open_job", lambda *a, **k: opened.append((a, k)))
    win.examples.actions()[0].trigger()
    assert opened[0][1] == {"template": True} and opened[0][0][0].suffix == ".yaml"


def test_the_library_slider_works_only_with_a_recording_picked(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)
    _fake_recording(tmp_path, job=win.state.get("name"), name="fire")
    page = win.pages["results"]
    page.refresh()
    page.table.clearSelection()
    page._selected()
    assert not page.slider.isEnabled()
    page.table.selectRow(0)
    assert page.slider.isEnabled()


def test_the_topic_step_is_done_with_a_topic_alone(qtbot, tmp_path):
    win = make_window(qtbot, tmp_path)  # it fills in the idea, and there are no sources
    assert not win.state.get("sources") and win.pages["idea"].done()


def test_the_disk_row_warns_below_20_gb_and_otherwise_only_informs(qtbot, tmp_path, monkeypatch):
    import steno_dictation.service.preflight as pf
    from steno_dictation.service.recommend import OllamaStatus
    from steno_dictation.service.system import Hardware

    win, page, _ = _setup_page(qtbot, tmp_path, monkeypatch)
    win.state.system.hw = Hardware("Windows", "cpu", 8, 16, 32.0, ())
    win.state.system.ollama = OllamaStatus(False, "h")
    seen = []
    monkeypatch.setattr(page.rows["disk"], "set", lambda ok, status: seen.append(ok))
    for free in (5.0, 19.9, 20.0, 500.0):
        monkeypatch.setattr(pf, "_free_gb", lambda path, free=free: free)
        page.refresh()
    assert seen == [False, False, None, None]


def test_the_voice_engine_is_behind_more_options_and_learn_more_links_open_help(qtbot, tmp_path):
    """2026-11-11: the engine choice is an expert setting (its note still shows), and every
    "learn more" link on the steps names a real Help topic."""
    from steno_dictation.gui.learn import HelpDot, LearnMore
    from steno_dictation.gui.pages.help import TOPICS

    win = make_window(qtbot, tmp_path)
    page = win.pages["audio"]
    page.voice_more.setChecked(False)
    assert page.voice.combo.isHidden() and not page.voice.note.isHidden()
    page.voice_more.setChecked(True)
    assert not page.voice.combo.isHidden() and not page.engine_help.isHidden()
    links = [w for p in win.pages.values() for kind in (LearnMore, HelpDot)
             for w in p.findChildren(kind)]  # fmt: skip
    assert len(links) >= 10 and {w.topic.partition("#")[0] for w in links} <= {t[0] for t in TOPICS}
    asked = []
    win.state.help_requested.connect(asked.append)
    page.engine_help.click()
    assert asked == ["engines"]
