"""youtube.py and the Library's YouTube window (2026-11-03): a title, description, and tags
from a recording's own data, offline (no YouTube account or API)."""

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from steno_dictation import youtube  # noqa: E402
from steno_dictation.layout import Take, claim_media_name, recording_dir  # noqa: E402

CAST = [
    {"designation": "THE COURT", "name": "Judge Moreno", "role": "judge"},
    {"designation": "MR. HOLLOWAY", "name": "Mr. Holloway", "role": "examining attorney"},
    {"designation": "A", "name": "Elena Sterling", "role": "fire investigator"},
]


def _take(tmp_path, *, category="qa", method="syllabic", passed=True, intro_s=16.4,
          topic="blood spatter expert", llm="ollama:gemma4:26b", voices=("v1", "v2", "v3"),
          duration_s=301.0):  # fmt: skip
    t = Take(recording_dir(tmp_path, "qa-1-225wpm"))
    t.details.mkdir(parents=True)
    meta = {"caption": "State v. <Doe>", "cast": CAST if category == "qa" else [],
            "category": category, "topic": topic, **({"llm": llm} if llm else {})}  # fmt: skip
    t.meta.write_text(json.dumps(meta), encoding="utf-8")
    utterances = [{"speaker": c["designation"], "voice": v}
                  for c, v in zip(CAST, voices, strict=False)]  # fmt: skip
    t.timeline.write_text(json.dumps({"target_wpm": 225, "method": method, "intro_s": intro_s,
                                      "utterances": utterances}), encoding="utf-8")  # fmt: skip
    t.result.write_text(json.dumps({
        "target_wpm": 225, "method": method, "duration_s": duration_s, "passed": passed,
        "timeline": {"max_abs_dev_pct": 4.2}, "asr": {"max_abs_dev_pct": 6.1}}),
        encoding="utf-8")  # fmt: skip
    claim_media_name(t, "225wpm Q&A 3-voice Blood Spatter Expert")
    return t


def test_a_qa_recording_gets_a_title_description_and_tags(tmp_path):
    v = youtube.video_text(_take(tmp_path))
    assert v.title == "225 WPM Q&A Dictation: Blood Spatter Expert (5 min)"
    d = v.description
    assert d.startswith("Q&A dictation at 225 WPM for court reporting and steno practice: "
                        "5:01 of dictation, 3 voices.\nCase: State v. Doe\n")  # fmt: skip
    assert "- THE COURT: Judge Moreno\n" in d  # not "Judge Moreno, judge"
    assert "- A: Elena Sterling, fire investigator\n" in d
    assert "counted the NCRA way" in d and "within 6% of that speed" in d  # the worst check
    assert "0:00 The speakers introduce themselves\n0:16 The dictation starts" in d
    assert "The voices are AI-generated. The script was written with AI." in d
    assert d.endswith(youtube.HASHTAGS)
    assert v.tags[:3] == ["court reporting", "court reporter", "steno"]
    assert {"Q&A dictation", "225 wpm", "blood spatter expert"} <= set(v.tags)


def test_other_kinds_and_what_isnt_known_are_left_out(tmp_path):
    v = youtube.video_text(_take(tmp_path, category="literary", method="actual", passed=False,
                                 intro_s=0, llm=None, voices=("v1",)))  # fmt: skip
    assert v.title == "225 WPM (actual words) Literary Dictation: Blood Spatter Expert (5 min)"
    d = v.description
    assert d.startswith("Literary dictation at 225 WPM") and "one voice." in d
    assert "Title: State v. Doe" in d and "Speakers:" not in d
    assert "in actual words" in d and "within" not in d  # it didn't pass: no claim
    assert "introduce" not in d and "written with AI" not in d
    assert "The voice is AI-generated." in d


def test_youtubes_title_limit_is_kept(tmp_path):
    long = "Extraordinarily Lengthy Consequential Interdisciplinary " * 4
    v = youtube.video_text(_take(tmp_path, topic=long))
    assert len(v.title) <= youtube.MAX_TITLE


def test_tags_are_cleaned_and_never_repeated():
    assert youtube._fit_tags(["Steno", "steno", "a, b", "x<y>"]) == ["Steno", "a b", "xy"]


def test_the_text_is_saved_next_to_the_video(tmp_path):
    t = _take(tmp_path)
    youtube.write_video_text(t)
    assert t.youtube == tmp_path / "media" / "225wpm Q&A 3-voice Blood Spatter Expert youtube.txt"
    text = t.youtube.read_text(encoding="utf-8")
    assert text.startswith("Title:\n225 WPM Q&A Dictation: Blood Spatter Expert (5 min)\n\n"
                           "Description:\nQ&A dictation")  # fmt: skip
    assert "\n\nTags:\ncourt reporting, court reporter, steno," in text


def test_the_youtube_window_copies_and_opens_studio(qtbot, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices, QGuiApplication

    from steno_dictation.gui.youtube_dialog import YouTubeDialog

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    t = _take(tmp_path)
    dlg = YouTubeDialog(t)
    qtbot.addWidget(dlg)
    assert not dlg.no_video.isHidden() and not dlg.folder.isEnabled()  # no video yet
    dlg.title.setText("My own title")  # edited before copying
    dlg.copy_buttons["title"].click()
    assert QGuiApplication.clipboard().text() == "My own title"
    assert dlg.copy_buttons["title"].text() == "Copied"
    dlg.copy_buttons["description"].click()
    assert QGuiApplication.clipboard().text().startswith("Q&A dictation at 225 WPM")
    dlg.copy_buttons["tags"].click()
    assert QGuiApplication.clipboard().text().startswith("court reporting, court reporter")
    dlg.studio.click()
    assert opened == [youtube.STUDIO_UPLOAD_URL]

    t.video.write_bytes(b"mp4")
    dlg = YouTubeDialog(t)
    qtbot.addWidget(dlg)
    assert dlg.no_video.isHidden() and dlg.folder.isEnabled()
    dlg.folder.click()
    assert opened[-1].endswith("/media")


def test_tags_fill_youtubes_500_characters_exactly_and_no_further():
    """It counts the separators, and quotes around a tag with spaces."""
    assert len(youtube._fit_tags(["a" * 497, "b"])) == 2  # 497 + 2 + 1 = 500
    assert len(youtube._fit_tags(["a" * 498, "b"])) == 1  # one over
    assert len(youtube._fit_tags(["a" * 493, "b c"])) == 2  # 493 + 2 + 3 + 2 quotes = 500
    assert len(youtube._fit_tags(["a" * 494, "b c"])) == 1
    assert len(youtube._fit_tags(["a b" + "c" * 495])) == 1  # 498 + 2 quotes, no comma on the first
    assert youtube._fit_tags(["a b" + "c" * 496]) == []


def test_a_title_too_long_for_its_topic_keeps_the_rest(tmp_path, monkeypatch):
    t = _take(tmp_path)
    whole = "225 WPM Q&A Dictation: Blood Spatter Expert (5 min)"
    monkeypatch.setattr(youtube, "MAX_TITLE", len(whole))
    assert youtube.video_text(t).title == whole  # exactly fits
    monkeypatch.setattr(youtube, "MAX_TITLE", len(whole) - 1)
    assert youtube.video_text(t).title == "225 WPM Q&A Dictation (5 min)"


def test_a_case_is_a_case_except_in_a_reading(tmp_path):
    d = youtube.video_text(_take(tmp_path, category="jury_charge")).description
    assert "Case: State v. Doe" in d


def test_a_recording_with_no_voice_data_doesnt_claim_any(tmp_path):
    d = youtube.video_text(_take(tmp_path, voices=())).description
    assert "steno practice: 5:01 of dictation.\n" in d  # no "0 voices"
    assert "The voices are AI-generated." in d


def test_the_speed_method_can_come_from_the_result_alone(tmp_path):
    t = _take(tmp_path, method="actual")
    timeline = json.loads(t.timeline.read_text(encoding="utf-8"))
    del timeline["method"]
    t.timeline.write_text(json.dumps(timeline), encoding="utf-8")
    assert "(actual words)" in youtube.video_text(t).title
    result = json.loads(t.result.read_text(encoding="utf-8"))
    del result["method"]
    t.result.write_text(json.dumps(result), encoding="utf-8")
    assert "(actual words)" not in youtube.video_text(t).title  # unknown: no claim


def test_a_recording_with_no_speed_or_length_saved_claims_neither(tmp_path):
    t = _take(tmp_path)
    t.result.unlink()  # a stopped run: no result.json
    timeline = json.loads(t.timeline.read_text(encoding="utf-8"))
    del timeline["target_wpm"]
    t.timeline.write_text(json.dumps(timeline), encoding="utf-8")
    v = youtube.video_text(t)
    assert v.title == "Q&A Dictation: Blood Spatter Expert"
    assert v.description.startswith("Q&A dictation for court reporting and steno practice: "
                                     "3 voices.\n")  # fmt: skip
    assert "Speed:" not in v.description and "WPM" not in v.description
    assert not any("wpm" in tag for tag in v.tags)


def test_minutes_and_clock_times_round_the_way_they_read():
    assert youtube._minutes(359) == "6 min" and youtube._minutes(None) == "1 min"
    assert youtube._clock(3599) == "59:59"


@pytest.mark.parametrize("intro, said", [(1.0, True), (0.9, False)])
def test_chapters_are_for_a_real_introduction(tmp_path, intro, said):
    d = youtube.video_text(_take(tmp_path, intro_s=intro)).description
    assert ("The speakers introduce themselves" in d) is said


@pytest.mark.parametrize("missing", ["result", "timeline"])
def test_the_speed_can_come_from_either_file(tmp_path, missing):
    t = _take(tmp_path)
    path = getattr(t, missing)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["target_wpm"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert youtube.video_text(t).title.startswith("225 WPM ")
