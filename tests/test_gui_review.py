"""Review's script viewer: keyword highlights, editing, earlier scripts (from
test_gui_pages.py, 2026-12-17). Fixtures: gui_helpers."""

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


def _viewer(qtbot, tmp_path):
    from steno_dictation.gui.script_viewer import ScriptViewer

    viewer = ScriptViewer(_state(tmp_path))
    qtbot.addWidget(viewer)
    return viewer


def _family(*forms):
    from steno_dictation.vocab.families import WordFamily

    return WordFamily(forms[0], forms[0], (), (forms[0],), tuple(forms))


# --- script viewer ----------------------------------------------------------------------------


def test_words_report_says_where_each_word_is_and_what_is_wrong():
    from steno_dictation.gui.script_viewer import words_report
    from steno_dictation.vocab import KeywordRule

    text = "fire\nfire\nfire\nfire\nfire\nsmoke\n"
    fire, smoke = _family("fire"), _family("smoke")
    html, ok = words_report(text, [(KeywordRule("fire", 2), fire)])
    assert ok and html == "Required words: ✓ fire (lines 1, 2, 3, 4, …)"
    html, ok = words_report(text, [(KeywordRule("smoke", 1), smoke)])
    assert ok and html == "Required words: ✓ smoke (line 6)"
    html, ok = words_report("fire\n" * 4, [(KeywordRule("fire"), fire)])
    assert html == "Required words: ✓ fire (lines 1, 2, 3, 4)"
    html, ok = words_report(text, [(KeywordRule("smoke", 2), smoke),
                                   (KeywordRule("fire", 1), fire)])  # fmt: skip
    assert not ok
    assert html.startswith("⚠ <b>smoke</b> needs 2, has 1 (line 6). Recordings won't start")
    assert html.endswith("change the words in step 1, Pick a topic. · ✓ fire (lines 1, 2, 3, 4, …)")
    html, ok = words_report(text, [(KeywordRule("water", 1, True), _family("water"))])
    assert ok and html == "None of the words to avoid appear."


def test_job_rules_skip_blank_words_and_keep_include_and_avoid_apart():
    from steno_dictation.gui.script_viewer import job_rules
    from steno_dictation.vocab import KeywordRule

    job = {"include": [{"term": "fire", "min": 2}, {"term": ""}, "smoke", {"min": 3}],
           "exclude": [{"term": "murder", "removed": ["murders"]}, {"x": 1}]}  # fmt: skip
    rules = job_rules(SimpleNamespace(get=job.get))
    assert rules == (KeywordRule("fire", 2, False), KeywordRule("murder", 1, True, ("murders",)))


def test_script_viewer_marks_avoided_words_red_and_required_ones_green(qtbot, tmp_path):
    from steno_dictation.gui.theme import THEME
    from steno_dictation.vocab import KeywordRule

    viewer = _viewer(qtbot, tmp_path)
    viewer.set_path(_script(tmp_path / "s", "fire and murder\n"))
    viewer.highlighter.families = [(KeywordRule("fire"), _family("fire")),
                                   (KeywordRule("murder", 1, True), _family("murder"))]  # fmt: skip
    viewer.highlighter.rehighlight()
    fmts = {f.start: f.format.foreground().color().name()
            for f in viewer.text.document().firstBlock().layout().formats()}  # fmt: skip
    assert fmts == {0: THEME.color("success").lower(), 9: THEME.color("danger").lower()}


def test_script_viewer_shows_where_a_script_is_and_flags_ai_written_ones(qtbot, tmp_path):
    viewer = _viewer(qtbot, tmp_path)
    assert viewer.text.isReadOnly()
    assert viewer.text.placeholderText() == "Pick a script on the left."
    assert not viewer.where.isVisibleTo(viewer) and not viewer.words.isVisibleTo(viewer)
    written = _script(tmp_path / "job" / "scripts" / "qa-1")  # no script.json: still the writer's
    viewer.set_path(written)
    assert viewer.notice.isVisibleTo(viewer) and viewer.where.isVisibleTo(viewer)
    assert "made-from.yaml" not in viewer.where.link.toolTip()
    (written.parent / "made-from.yaml").write_text("idea: x\n", encoding="utf-8")
    viewer.reload()
    assert "what it was written from (made-from.yaml)" in viewer.where.link.toolTip()
    mine = _script(tmp_path / "typed" / "mine")
    viewer.set_path(mine)
    assert not viewer.notice.isVisibleTo(viewer) and not viewer.text.isReadOnly()
    viewer.set_path(_script(tmp_path / "empty", ""))
    assert viewer.text.placeholderText() == ""  # an empty script, not "pick one"


def test_script_viewer_follows_the_file_on_disk_and_asks_before_overwriting(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QMessageBox

    viewer = _viewer(qtbot, tmp_path)
    path = _script(tmp_path / "s", "Q. One?\n")
    viewer.set_path(path)
    path.write_text("Q. Two?\n", encoding="utf-8")  # a run rewrote it
    viewer.state.scripts_changed.emit()
    assert viewer.text.toPlainText() == "Q. Two?\n"
    path.unlink()
    viewer.state.scripts_changed.emit()
    assert viewer.text.toPlainText() == ""

    path.write_text("Q. Three?\n", encoding="utf-8")
    viewer.reload()
    viewer.text.setPlainText("Q. Mine?\n")
    path.write_text("A. Changed meanwhile.\n", encoding="utf-8")  # sorts before the original
    no, yes = QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes
    answers, asked = [no, yes, no], []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[1]) or
                        answers.pop(0))  # fmt: skip
    viewer.save()
    assert path.read_text(encoding="utf-8") == "A. Changed meanwhile.\n" and asked
    viewer.save()
    assert path.read_text(encoding="utf-8") == "Q. Mine?\n" and len(asked) == 2
    viewer.text.setPlainText("Q. Mine again?\n")
    viewer.save()  # unchanged on disk since: nothing to ask
    assert path.read_text(encoding="utf-8") == "Q. Mine again?\n" and len(asked) == 2
    path.write_text("Z. Changed again.\n", encoding="utf-8")  # sorts after it this time
    viewer.text.setPlainText("Q. Mine, third?\n")
    viewer.save()
    assert path.read_text(encoding="utf-8") == "Z. Changed again.\n" and len(asked) == 3


def test_script_viewer_doesnt_take_a_no_break_space_for_an_edit(qtbot, tmp_path):
    """The editor gives U+00A0 back as an ordinary space."""
    viewer = _viewer(qtbot, tmp_path)
    path = _script(tmp_path / "s", "Q. Mr.\u00a0Jones?\n")
    viewer.set_path(path)
    assert not viewer.modified and not viewer.save_btn.isEnabled()
    assert viewer.status.text() == ""
    path.write_text("Q. Mr. Jones?\n", encoding="utf-8")  # only that space changed on disk
    viewer.state.scripts_changed.emit()
    assert viewer._disk == "Q. Mr. Jones?\n"
    path.write_text("Q. Mr.\u00a0Smith?\n", encoding="utf-8")
    viewer.state.scripts_changed.emit()
    assert "Smith" in viewer.text.toPlainText() and not viewer.modified
    viewer.text.setPlainText("Q. Edited?\n")
    assert viewer.modified and viewer.save() and not viewer.modified
    assert path.read_text(encoding="utf-8") == "Q. Edited?\n"


def test_script_viewer_saves_nothing_while_locked_and_switches_after_discarding(qtbot, tmp_path):
    viewer = _viewer(qtbot, tmp_path)
    path = _script(tmp_path / "s", "Q. One?\n")
    viewer.set_path(path)
    viewer.text.setPlainText("Q. Edited?\n")
    viewer.set_locked(True)
    viewer.save()
    assert path.read_text(encoding="utf-8") == "Q. One?\n"
    viewer.set_locked(False)
    other = _script(tmp_path / "t")
    assert viewer.set_path(other) and viewer.path == other  # the fixture answers Yes: discard
    assert path.read_text(encoding="utf-8") == "Q. One?\n"


def test_script_viewer_ignores_word_families_for_words_since_changed(qtbot, tmp_path):
    from steno_dictation.vocab import KeywordRule

    viewer = _viewer(qtbot, tmp_path)
    viewer.set_path(_script(tmp_path / "s", "fire\n"))
    stale = (KeywordRule("fire"),)
    viewer._got_families([(stale[0], _family("fire"))], None, stale)  # the job has no words now
    assert viewer.highlighter.families == [] and not viewer.words.isVisibleTo(viewer)
