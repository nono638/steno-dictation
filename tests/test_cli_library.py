"""``steno list``, ``ideas``, ``grade auto``, and ``progress``: what's been made, ready-made
topics, and practice. Real job folders, real grading, and a real history in ``tmp_path``."""

import csv
import io
import json
import os
import re
from datetime import datetime

import pytest

from steno_dictation import layout
from steno_dictation.cli import main
from steno_dictation.generate import inspirations
from steno_dictation.grading import analyze, history, view

FIRE = """BY MR. HALE:
Q. Where were you when the warehouse fire started?
A. I was on the loading dock, moving pallets of paint thinner.
Q. Who else was in the building that evening?
A. The night guard, and two drivers I had never met before.
Q. Did you smell anything unusual before the alarm rang?
A. Yes. Burnt plastic, near the electrical panel by the freezer.
"""
BOAT = """BY MS. ORTIZ:
Q. How long had the ferry been out of service in March?
A. Eleven days. The port engine needed a new fuel pump.
Q. Were the passengers told about the delay in writing?
A. We posted a notice at the ticket window every morning.
Q. Who signed the inspection report for the harbor master?
A. My supervisor did, after the second sea trial.
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(layout, "OUTPUT_DIR", tmp_path / "outputs")
    return tmp_path


def recording(job, name, text, title=None, made=0.0, copied=False, **result):
    """A finished recording as ``export_take`` leaves it, without the sound."""
    take = layout.Take(layout.recording_dir(layout.job_dir(job), name))
    take.details.mkdir(parents=True)
    title = title or name
    take.media_file.write_text(json.dumps({"name": title}), encoding="utf-8")
    take.answer_key.parent.mkdir(parents=True, exist_ok=True)
    take.answer_key.write_text(text, encoding="utf-8")
    take.script.write_text(text, encoding="utf-8")
    take.wav.write_bytes(b"RIFF")
    if made:
        os.utime(take.wav, (made, made))
    data = {"target_wpm": 200, "nominal_wpm": 199.6, "words": 60.0, "duration_s": 18.4,
            "passed": True, "method": "syllabic", "timeline": {"max_abs_dev_pct": 3.2},
            "asr": {"max_abs_dev_pct": 4.1, "wer": 0.013}, **result}  # fmt: skip
    take.result.write_text(json.dumps(data), encoding="utf-8")
    if copied:
        from steno_dictation.jobs import _script_hash

        take.copied.write_text(json.dumps({"text": _script_hash(text)}), encoding="utf-8")
    return take


def script(folder, text=FIRE, **meta):
    folder.mkdir(parents=True)
    (folder / layout.SCRIPT).write_text(text, encoding="utf-8")
    if meta:
        (folder / layout.SCRIPT_META).write_text(json.dumps(meta), encoding="utf-8")
    return folder / layout.SCRIPT


def run(capsys, *argv, code=0):
    """What the command printed; it must end with ``code``."""
    capsys.readouterr()
    assert main([str(a) for a in argv]) == code
    return capsys.readouterr()


# --- list ------------------------------------------------------------------------------------
def test_nothing_made_yet_says_how_to_start(capsys):
    for what in ("recordings", "scripts", "jobs"):
        assert run(capsys, "list", what).out.startswith(f"No {what} yet. Make some: steno make")
    assert json.loads(run(capsys, "list", "--json").out) == []


def test_list_shows_each_recording_and_a_folder_that_other_commands_take(capsys, tmp_path):
    fire = recording("fire-case", "qa-200", FIRE, "200wpm Q&A 2-voice Warehouse Fire")
    slow = recording("ferry", "qa-180", BOAT, "180wpm actual Q&A 2-voice Ferry Delay",
                     nominal_wpm=161.0, target_wpm=180, method="actual", passed=False,
                     timeline={"max_abs_dev_pct": 17.5},
                     asr={"max_abs_dev_pct": 9.0, "wer": 0.08, "gap_count": 2})  # fmt: skip
    out = run(capsys, "list").out
    rows = out.splitlines()
    good = next(r for r in rows if "Warehouse Fire" in r)
    assert re.search(r"fire-case +200 NCRA +0:18 +on pace, within 4.1% +98.7%$", good)
    bad = next(r for r in rows if "Ferry Delay" in r)
    assert re.search(r"ferry +161 actual +0:18 +OFF PACE, up to 17.5% +92.0%, check 2 spots$", bad)
    assert "2 recordings" in rows[-2]
    # the folder under a row, pasted as it is, is what steno grade takes
    folder = rows[rows.index(good) + 1].strip()
    assert folder == f'"{fire.folder}"'
    mine = tmp_path / "mine.txt"
    mine.write_text(FIRE, encoding="utf-8")
    assert "Warehouse Fire" in run(capsys, "grade", folder.strip('"'), mine).out

    found = {r["name"]: r for r in json.loads(run(capsys, "list", "--json").out)}
    assert found["qa-180"]["folder"] == str(slow.folder)
    assert found["qa-180"]["on_pace"] is False and found["qa-180"]["spots_to_check"] == 2
    assert found["qa-200"]["answer_key"] == str(fire.answer_key)
    assert found["qa-200"]["mp3"] is None and found["qa-200"]["words_heard_percent"] == 98.7


def test_a_long_table_stays_within_120_columns_and_keeps_the_whole_folder(capsys):
    name = "a-job-with-a-very-long-name-about-the-warehouse-fire"
    title = "200wpm Q&A 4-voice " + "Extraordinarily Long Topic " * 3
    take = recording(name, "qa-200", FIRE, title.strip(), nominal_wpm=199.123456)
    script(layout.draft_dir(layout.job_dir(name), "qa-1"), caption=title * 2, words=1125.4)
    for what in ("recordings", "scripts", "jobs"):
        lines = run(capsys, "list", what).out.splitlines()
        assert all(len(ln) < 120 for ln in lines if not ln.startswith("    ")), what
    assert f'    "{take.folder}"' in run(capsys, "list").out


def test_list_narrows_to_a_job_and_to_words_in_any_order(capsys):
    recording("fire-case", "a", FIRE, "200wpm Q&A 2-voice Warehouse Fire")
    recording("fire-case", "b", FIRE, "225wpm Q&A 2-voice Warehouse Fire")
    recording("ferry", "c", BOAT, "180wpm Q&A 2-voice Ferry Delay")

    def names(*argv):
        return {r["name"] for r in json.loads(run(capsys, "list", *argv, "--json").out)}

    assert names("--job", "FIRE-CASE") == {"a", "b"}
    assert names("--job", str(layout.job_dir("ferry"))) == {"c"}  # its folder will do
    assert names("--search", "fire 225WPM") == {"b"}
    assert names("--search", "ferry") == {"c"}
    assert "No recordings match 'zeppelin'" in run(capsys, "list", "--search", "zeppelin").out
    refused = run(capsys, "list", "--job", "gone", code=1)
    assert "no job called gone" in refused.err and refused.out == ""


def test_list_scripts_shows_drafts_earlier_ones_and_a_recordings_own_but_no_copies(capsys):
    job = layout.job_dir("fire-case")
    draft = script(layout.draft_dir(job, "qa-1"), category="qa", topic="Warehouse Fire",
                   caption="Hale v. Dockside Storage", words=1125.4)  # fmt: skip
    old = script(job / layout.EARLIER / "20261201-101500" / "qa-1", BOAT)  # no script.json
    recording("fire-case", "from-draft", FIRE)  # the draft's text: not another script
    recording("fire-case", "from-file", "Q. Trimmed?\nA. Yes.\n", copied=True)
    own = recording("fire-case", "own", "The harbor was quiet that night.\n")
    found = json.loads(run(capsys, "list", "scripts", "--json").out)
    assert [(s["script"], s["where"]) for s in found] == [
        (str(draft), "scripts"),
        (str(own.script), "recordings"),
        (str(old), "earlier"),
    ]
    assert [s["category"] for s in found] == ["qa", "literary", "qa"]  # read from the text
    assert (found[0]["words"], found[2]["words"]) == (1125.4, None)
    out = run(capsys, "list", "scripts", "--search", "dockside").out
    assert re.search(
        r"Warehouse Fire +qa-1 +fire-case +Q&A +1,125 +\d{4}-\d\d-\d\d \d\d:\d\d\n", out
    )
    assert f'"{draft}"' in out and "earlier" not in out
    assert "qa-1 (earlier)" in run(capsys, "list", "scripts").out


def test_list_jobs_counts_what_is_in_each_newest_first(capsys):
    recording("fire-case", "a", FIRE)
    recording("fire-case", "b", BOAT, passed=False)
    (layout.job_dir("fire-case") / layout.JOB_FILE).write_text("name: fire-case\n")
    script(layout.draft_dir(layout.job_dir("ferry"), "qa-1"), BOAT, topic="Harbor Master")
    script(layout.job_dir("ferry") / layout.EARLIER / "20261201-101500" / "qa-1")
    os.utime(layout.job_dir("fire-case"), (1_700_000_000, 1_700_000_000))
    ferry, fire = json.loads(run(capsys, "list", "jobs", "--json").out)
    assert (ferry["name"], ferry["scripts"], ferry["earlier_scripts"], ferry["recordings"]) == (
        "ferry", 1, 1, 0)  # fmt: skip
    assert (fire["scripts"], fire["recordings"], fire["off_pace"]) == (2, 2, 1)
    assert fire["job_file"].endswith("job.yaml") and ferry["job_file"] is None
    out = run(capsys, "list", "jobs", "--search", "harbor").out  # a script's topic
    assert "ferry" in out and "fire-case" not in out and "1 job." in out


# --- ideas -----------------------------------------------------------------------------------
def test_ideas_are_shown_whole_and_filtered(capsys):
    out = run(capsys, "ideas").out
    assert all(i.idea in out for i in inspirations.load())
    out = run(capsys, "ideas", "--category", "jury_charge", "--tone", "classic").out
    wanted = inspirations.choose("classic", "jury_charge")
    assert wanted and f"{len(wanted)} idea" in out
    assert [i for i in inspirations.load() if i.idea in out] == wanted
    for tone in inspirations.TONES:
        assert run(capsys, "ideas", "--tone", tone, "--json").out != "[]\n"
    assert "No ideas match" in run(capsys, "ideas", "--search", "zxqv").out


def test_random_ideas_come_from_what_the_filters_leave(capsys):
    pool = {i.id for i in inspirations.choose("zany", "literary")}
    argv = ("ideas", "--category", "literary", "--tone", "zany", "--json", "--random")
    assert len(json.loads(run(capsys, *argv).out)) == 1
    five = json.loads(run(capsys, *argv, 5).out)
    assert len({i["id"] for i in five}) == 5 and {i["id"] for i in five} <= pool
    assert {i["id"] for i in json.loads(run(capsys, *argv, 9999).out)} == pool
    with pytest.raises(SystemExit) as e:
        main(["ideas", "--random", "0"])
    assert e.value.code == 2 and "from 1 up" in capsys.readouterr().err


# --- grade -----------------------------------------------------------------------------------
@pytest.fixture
def mine(tmp_path):
    f = tmp_path / "mine.txt"
    f.write_text(BOAT.replace("fuel pump", "fuel pipe"), encoding="utf-8")
    return f


def test_grade_auto_finds_the_recording_and_says_which(capsys, mine):
    recording("fire-case", "qa-200", FIRE)
    ferry = recording("ferry", "qa-180", BOAT, "180wpm Q&A 2-voice Ferry Delay", target_wpm=180)
    out = run(capsys, "grade", "auto", mine, "--save").out
    assert out.startswith("Found the recording: 180wpm Q&A 2-voice Ferry Delay (ferry)\n  "
                          f"{ferry.folder}\n")  # fmt: skip
    assert "1 error" in out and "just as well" not in out
    (saved,) = history.attempts()
    assert saved.recording.folder == str(ferry.folder) and saved.recording.speed == "180 WPM"


def test_grade_auto_doesnt_save_a_guess_between_recordings_of_the_same_text(capsys, mine):
    recording("fire-case", "qa-200", FIRE, made=3_000_000_000)
    slow = recording("ferry", "slow", BOAT, "160wpm Ferry", made=1_000_000_000)
    fast = recording("ferry", "fast", BOAT, "200wpm Ferry", made=2_000_000_000)
    out = run(capsys, "grade", "auto", mine).out
    assert "Found the recording: 200wpm Ferry" in out  # the newest
    also = out.split("could also be one of these")[1].split("Graded:")[0]
    assert "160wpm Ferry" in also and str(slow.folder) in also and "fire" not in also
    said = run(capsys, "grade", "auto", mine, "--json", "--save", code=1)
    data = json.loads(said.out)
    assert data["recording"]["folder"] == str(fast.folder) and "saved" not in data
    assert [t["folder"] for t in data["fits_just_as_well"]] == [str(slow.folder)]
    assert "Not saved" in said.err and history.attempts() == []
    run(capsys, "grade", slow.folder, mine, "--save")
    assert [a.recording.title for a in history.attempts()] == ["160wpm Ferry"]


def test_grade_auto_tells_the_speeds_of_one_trimmed_script_apart(capsys, tmp_path):
    """``steno make --wpm 180 200 225``: each speed's text is the start of the next one's."""
    lines = [f"{'QA'[n % 2]}. Exhibit {n} shows mooring line {n * 7} beside piling {n * 13}, and "
             f"inspector {n * 3} measured it again on day {n * 5}."
             for n in range(1, 51)]  # fmt: skip
    for made, (wpm, n) in enumerate(((180, 40), (200, 44), (225, 50))):
        recording("ferry", f"qa-{wpm}", "\n".join(lines[:n]), f"{wpm}wpm Ferry", made=made + 1e9,
                  target_wpm=wpm)  # fmt: skip
    f = tmp_path / "written.txt"
    for wpm, n in ((180, 40), (200, 44), (225, 50)):
        f.write_text("\n".join(lines[:n]).replace("measured", "treasured", 5), encoding="utf-8")
        out = run(capsys, "grade", "auto", f, "--pass-percent", 90, "--save").out
        assert f"Found the recording: {wpm}wpm Ferry" in out
    assert [a.recording.speed for a in history.attempts()] == ["180 WPM", "200 WPM", "225 WPM"]
    f.write_text("\n".join(lines[:20]), encoding="utf-8")  # stopped early: could be any
    assert "Not saved" in run(capsys, "grade", "auto", f, "--save", code=1).err
    assert len(history.attempts()) == 3


def test_grade_takes_a_recordings_mp3_and_never_reads_one_as_text(capsys, mine, tmp_path):
    take = recording("ferry", "qa-180", BOAT, "180wpm Ferry")
    take.mp3.write_bytes(bytes(range(256)) * 50)
    out = run(capsys, "grade", take.mp3, mine).out
    assert "1 error" in out
    stray = tmp_path / "copy.mp3"
    stray.write_bytes(take.mp3.read_bytes())
    said = run(capsys, "grade", stray, mine, "--save", code=1)
    assert "Can't tell which recording" in said.err and history.attempts() == []


def test_a_web_page_that_cant_be_written_leaves_nothing_saved(capsys, mine, tmp_path):
    take = recording("ferry", "qa-180", BOAT)
    page = tmp_path / "marked.html"
    page.mkdir()
    run(capsys, "grade", take.folder, mine, "--save", "--html", page, code=1)
    assert history.attempts() == []


@pytest.mark.parametrize(
    "written, why",
    [(None, "there are no recordings"),
     ("Q. How long had the ferry been out?\n", "fewer than 20 words"),
     ("The orchestra rehearsed a waltz while snow fell softly on the empty street outside, and "
      "nobody noticed the clock had stopped at a quarter past nine.", "doesn't clearly match")],
)  # fmt: skip
def test_grade_auto_grades_nothing_when_it_cant_tell(capsys, mine, written, why):
    if written:
        recording("fire-case", "qa-200", FIRE)
        recording("ferry", "qa-180", BOAT)
        mine.write_text(written, encoding="utf-8")
    said = run(capsys, "grade", "auto", mine, "--save", "--json", code=1)
    assert why in said.err and "Nothing was graded" in said.err and "steno list" in said.err
    assert said.out == "" and history.attempts() == []


def test_grade_html_and_json_agree_with_the_printed_grade(capsys, mine, tmp_path):
    take = recording("ferry", "qa-180", BOAT, "180wpm Ferry")
    page = tmp_path / "for my teacher" / "marked.html"
    text = run(capsys, "grade", take.folder, mine, "--html", page).out
    assert f"marked transcript: {page}" in text and "Found the recording" not in text
    html = page.read_text(encoding="utf-8")
    assert "180wpm Ferry" in html and "[pump]" in html  # what the key has
    assert not (layout.OUTPUT_DIR / "practice").exists()  # nothing saved without --save

    said = run(capsys, "grade", take.folder, mine, "--json", "--save", "--pass-percent", 99, code=2)
    data = json.loads(said.out)
    assert (data["errors"], data["passed"], data["words"]) == (1, False, 60.0)
    assert set(data["scores"]) == {"exam", "balanced", "words"}
    assert data["accuracy"] == data["scores"]["exam"]["accuracy"] == 98.33
    assert data["recording"]["title"] == "180wpm Ferry"
    (error,) = data["error_list"]
    assert (error["line"], error["expected"], error["written"]) == (3, "pump", "pipe")
    assert data["saved"] == str(history.attempts()[0].folder)


def test_grade_html_never_replaces_a_transcript(capsys, mine):
    take, before = recording("ferry", "qa-180", BOAT), mine.read_bytes()
    said = run(capsys, "grade", take.folder, mine, "--html", mine, code=1)
    assert "something.html" in said.err and mine.read_bytes() == before


# --- progress --------------------------------------------------------------------------------
@pytest.fixture
def graded():
    """Three saved results, oldest first; the second one is discarded."""
    out = []
    for day, wrong, tags in ((1, 0, ["Serious"]), (5, 2, []), (9, 1, ["Not serious"])):
        text = BOAT
        for word in ("ferry", "engine")[:wrong]:
            text = text.replace(word, "zebra")
        analysis = analyze(BOAT, text)
        rec = history.Recording(f"{day}80wpm Q&A Ferry", "ferry", 180.0, category="qa")
        when = datetime(2026, 11, day, 14, 30, 5)
        g = analysis.grade()
        out.append(history.save(g, text, rec, view.html_page(g, rec.title, when), when, tags=tags,
                                analysis=analysis))  # fmt: skip
    out[1] = history.update(out[1].folder, discarded=True)
    return out


def _ids(capsys, *argv):
    return [a["id"] for a in json.loads(run(capsys, "progress", *argv, "--json").out)]


def test_progress_lists_as_before_and_marks_the_discarded(capsys, graded):
    assert run(capsys, "progress").out.splitlines() == [
        "2026-11-01 14:30  100.0%  pass    0 errors             180 WPM  Q&A           "
        "180wpm Q&A Ferry",
        "2026-11-05 14:30   96.4%  pass    2 errors             180 WPM  Q&A           "
        "580wpm Q&A Ferry  (discarded)",
        "2026-11-09 14:30   98.2%  pass    1 errors             180 WPM  Q&A           "
        "980wpm Q&A Ferry",
    ]


def test_progress_filters(capsys, graded):
    one, two, three = (a.folder.name for a in graded)
    assert _ids(capsys) == [one, two, three]
    assert _ids(capsys, "--last", 2) == [two, three]
    assert _ids(capsys, "--since", "2026-11-05") == [two, three]
    assert _ids(capsys, "--tag", "serious") == [one]  # not "Not serious"
    assert _ids(capsys, "--tag", "Serious,Not serious", "--last", 1) == [three]
    assert _ids(capsys, "--tag", "Serious", "Not serious") == [one, three]
    said = run(capsys, "progress", "--tag", "Morning").out
    assert "none of the 3 graded attempts match" in said and "Not serious" in said
    data = json.loads(run(capsys, "progress", "--last", 1, "--json").out)[0]
    assert data["errors"] == 1 and data["scores"]["words"]["errors"] == 1
    assert data["recording"]["wpm"] == 180 and data["tags"] == ["Not serious"]
    with pytest.raises(SystemExit) as e:
        main(["progress", "--since", "last week"])
    assert e.value.code == 2 and "2026-11-30" in capsys.readouterr().err


def test_an_id_can_be_its_beginning_or_the_folder_but_never_a_guess(capsys, graded):
    first = graded[0].folder
    out = run(capsys, "progress", "--ids").out
    assert first.name in out and "steno progress show 2026-11-09-143005" in out
    for typed in (first.name, "2026-11-01", "2026-11-01 1430", "2026-11-01-143005", str(first),
                  f"{first}\\"):  # fmt: skip
        assert "Graded: 180wpm Q&A Ferry" in run(capsys, "progress", "show", typed).out
    said = run(capsys, "progress", "show", "2026-11", code=1).out
    assert "could be any of these" in said and all(a.folder.name in said for a in graded)
    for typed in ("2025", "2026-1-1", "", " ", "&"):
        assert "No graded transcript has an ID" in run(capsys, "progress", "show", typed,
                                                       code=1).out  # fmt: skip


def test_the_whole_id_wins_over_a_longer_one_that_starts_the_same(capsys, graded):
    a = graded[2]
    twin = history.save(history.load(a.folder), BOAT, a.recording, when=a.when)
    assert twin.folder.name.startswith(a.folder.name)
    assert run(capsys, "progress", "delete", a.folder.name, "--yes").out
    assert not a.folder.exists() and twin.folder.exists()


def test_show_prints_every_error_and_where_the_marked_copy_is(capsys, graded):
    out = run(capsys, "progress", "show", "2026-11-05").out
    assert "2 errors" in out and "“zebra” for “engine”" in out and "Most lenient" in out
    assert str(graded[1].graded_view) in out


def test_edit_changes_only_what_is_asked_and_never_the_score(capsys, graded):
    before = [(a.errors, a.accuracy, a.passed) for a in history.attempts()]
    out = run(capsys, "progress", "edit", "2026-11-01", "2026-11-09", "--add-tag",
              "serious,Morning", "--feeling", 7, "--note", "Tired, =but fine").out  # fmt: skip
    assert "new tag: Morning" in out and "feeling: 7/10" in out
    one, two, three = history.attempts()
    assert one.tags == ("Serious", "Morning") and three.tags == (
        "Not serious",
        "Serious",
        "Morning",
    )
    assert (one.feeling, one.note, one.discarded) == (7, "Tired, =but fine", False)
    assert (two.tags, two.feeling, two.note, two.discarded) == ((), None, "", True)

    run(capsys, "progress", "edit", "2026-11-09", "--remove-tag", "Not serious", "morning",
        "--discard", "--feeling", "none", "--note")  # fmt: skip
    three = history.attempts()[2]
    assert three.tags == ("Serious",) and three.discarded
    assert three.feeling is None and three.note == ""
    run(capsys, "progress", "edit", "2026-11-05", "--restore")
    assert [a.discarded for a in history.attempts()] == [False, False, True]
    assert [(a.errors, a.accuracy, a.passed) for a in history.attempts()] == before


@pytest.mark.parametrize(
    "argv, said",
    [(["2026-11-01"], "Say what to change"),
     (["2026-11-01", "nope", "--discard"], "'nope'"),
     (["2026-11-01", "--remove-tag", "Srious"], "Not tagged Srious"),
     (["2026-11-01", "--add-tag", "A", "2026-11-05"], "is a result's ID, not a tag"),
     (["2026-11-01", "--add-tag", "A", "--remove-tag", "a", "A"], "to be added or removed")],
)  # fmt: skip
def test_an_edit_that_cant_be_done_changes_nothing(capsys, graded, argv, said):
    before = [a.folder.joinpath("grade.json").read_bytes() for a in graded]
    assert said in run(capsys, "progress", "edit", *argv, code=1).out
    assert [a.folder.joinpath("grade.json").read_bytes() for a in graded] == before


def _rows(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


def test_export_has_the_apps_columns_and_leaves_out_discarded_ones(capsys, graded, tmp_path):
    f = tmp_path / "grades.csv"
    out = run(capsys, "progress", "export", f).out
    assert "exported 2 graded attempts" in out and "--discarded" in out
    rows = _rows(f)
    assert tuple(rows[0]) == history.CSV_COLUMNS
    assert [r["Folder of the saved attempt"] for r in rows] == [
        graded[0].folder.name, graded[2].folder.name]  # fmt: skip
    run(capsys, "progress", "export", f, "--discarded", "--since", "2026-11-05")
    assert [r["Date and time"][:10] for r in _rows(f)] == ["2026-11-05", "2026-11-09"]
    run(capsys, "progress", "--last", 1, "export", f)  # a filter given first counts too
    assert [r["Date and time"][:10] for r in _rows(f)] == ["2026-11-09"]


def test_export_that_has_nothing_or_nowhere_to_go_writes_nothing(capsys, graded, tmp_path, mine):
    before = mine.read_bytes()
    assert "something.csv" in run(capsys, "progress", "export", mine, code=1).err
    assert mine.read_bytes() == before
    f = tmp_path / "grades.csv"
    assert "none of the 3" in run(capsys, "progress", "export", f, "--tag", "Morning", code=1).err
    # argparse reads what follows --tag as tags: said, not taken for an empty list
    assert "Put export before --tag" in run(capsys, "progress", "--tag", "Serious", "export", f,
                                            code=1).out  # fmt: skip
    run(capsys, "progress", "edit", *(a.folder.name for a in graded), "--discard")
    assert "Add --discarded" in run(capsys, "progress", "export", f, code=1).err
    assert not f.exists()


@pytest.mark.parametrize("given", [["--json"], ["--last", 1], ["--since", "2026-11-05"]])
def test_options_an_action_would_ignore_are_refused(capsys, graded, given):
    said = run(capsys, "progress", *given, "show", "2026-11-01", code=1).out
    assert f"{given[0]} can't be used with show" in said


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize(
    "answer, gone", [("y\n", True), ("n\n", False), ("\n", False), ("", False)]
)
def test_delete_asks_first(capsys, monkeypatch, graded, answer, gone):
    monkeypatch.setattr("sys.stdin", Terminal(answer))
    out = run(capsys, "progress", "delete", "2026-11-01", code=0 if gone else 1).out
    assert "Are you sure you want to delete this result?" in out and "can't be undone" in out
    assert graded[0].folder.name in out and "--discard" in out
    assert graded[0].folder.exists() is not gone
    assert graded[1].folder.exists() and graded[2].folder.exists()


def test_ctrl_c_at_the_question_deletes_nothing(capsys, monkeypatch, graded):
    monkeypatch.setattr("sys.stdin", Terminal(""))
    monkeypatch.setattr("builtins.input", lambda q: (_ for _ in ()).throw(KeyboardInterrupt))
    assert "Nothing was deleted" in run(capsys, "progress", "delete", "2026-11-01", code=1).out
    assert len(history.attempts()) == 3


def test_delete_without_a_terminal_needs_yes(capsys, monkeypatch, graded):
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert "Add --yes" in run(capsys, "progress", "delete", "2026-11-01", code=1).err
    assert len(history.attempts()) == 3
    said = run(capsys, "progress", "delete", "2026-11-01", "2026-11-05", "--yes").out
    assert "deleted 2 results" in said
    assert [a.folder for a in history.attempts()] == [graded[2].folder]


def test_delete_says_which_result_windows_kept_and_deletes_the_rest(capsys, monkeypatch, graded):
    kept, delete = graded[0].folder, history.delete

    def busy(folder):
        if folder == kept:
            raise PermissionError(13, "in use", str(folder))
        delete(folder)

    monkeypatch.setattr(history, "delete", busy)
    said = run(capsys, "progress", "delete", "2026-11-01", "2026-11-05", "--yes", code=1)
    assert kept.name in said.err and "deleted 1 result\n" in said.out
    assert kept.exists() and not graded[1].folder.exists()


# --- from the 2026-12-31 mutation sweep ------------------------------------------------------
def test_the_jobs_table_shows_what_each_has(capsys):
    for job, passed in (("apiary", True), ("zoo", False)):
        recording(job, "a", FIRE, passed=passed)
        recording(job, "b", BOAT, passed=passed).video.write_bytes(b"mp4")
        recording(job, "c", FIRE + BOAT).video.write_bytes(b"mp4")
        script(layout.draft_dir(layout.job_dir(job), "qa-1"), FIRE)
        for n in range(4):
            script(layout.job_dir(job) / layout.EARLIER / "20261201-101500" / f"qa-{n}")
    found = {j["name"]: j for j in json.loads(run(capsys, "list", "jobs", "--json").out)}
    for job, off in (("apiary", 0), ("zoo", 2)):
        counts = ("scripts", "earlier_scripts", "recordings", "off_pace", "videos")
        # (recording a reads the draft's text, so that's one script, and b's and c's two more)
        assert [found[job][k] for k in counts] == [3, 4, 3, off, 2], job
    out = run(capsys, "list", "jobs").out
    assert re.search(r"^zoo +3 +3 +2 +2 +\d{4}-\d\d-\d\d \d\d:\d\d$", out, re.M)
    assert re.search(r"^apiary +3 +3 +2 +\d{4}-\d\d-\d\d \d\d:\d\d$", out, re.M)  # none off pace


def test_a_job_that_doesnt_match_doesnt_hide_the_ones_after_it(capsys):
    for n, job in enumerate(("ferry-a", "fire", "ferry-b")):
        recording(job, "a", BOAT if "ferry" in job else FIRE)
        os.utime(layout.job_dir(job), (1_700_000_000 + n, 1_700_000_000 + n))
    found = json.loads(run(capsys, "list", "jobs", "--search", "ferry", "--json").out)
    assert [j["name"] for j in found] == ["ferry-b", "ferry-a"]


def test_scripts_without_a_topic_show_their_caption_or_say_so(capsys):
    job = layout.job_dir("fire-case")
    script(layout.draft_dir(job, "qa-1"), FIRE, caption="Hale v. Dockside Storage")
    script(layout.draft_dir(job, "qa-2"), BOAT)
    out = run(capsys, "list", "scripts").out
    assert re.search(r"^Hale v\. Dockside Storage +qa-1 ", out, re.M)
    assert re.search(r"^\(no topic saved\) +qa-2 ", out, re.M)
    (layout.jobs_dir() / "empty").mkdir()
    assert "No scripts yet in empty." in run(capsys, "list", "scripts", "--job", "empty").out


def test_a_long_job_name_makes_room_for_the_recordings_name(capsys):
    """The whole job name is in the folder under it."""
    title = "225wpm actual Q&A 4-voice Warehouse Fire Expert"
    recording("a-long-name-about-a-warehouse", "a", FIRE, title)
    assert title in run(capsys, "list").out


def test_a_grades_errors_say_which_line_they_are_on(capsys, tmp_path):
    take = recording("ferry", "qa-180", BOAT)
    f = tmp_path / "mine.txt"
    f.write_text(BOAT.replace("pump", "pipe").replace("window", "widow"), encoding="utf-8")
    capsys.readouterr()
    main(["grade", str(take.folder), str(f), "--json"])
    errors = json.loads(capsys.readouterr().out)["error_list"]
    assert [e["line"] for e in errors] == [3, 5]


def test_any_attorney_name_is_a_choice(capsys, tmp_path):
    take = recording("ferry", "qa-180", BOAT)
    f = tmp_path / "mine.txt"
    f.write_text(BOAT.replace("MS. ORTIZ", "PLAINTIFF'S COUNSEL"), encoding="utf-8")
    errors = []
    for more in ([], ["--any-attorney-name"]):
        capsys.readouterr()
        main(["grade", str(take.folder), str(f), "--json", *more])
        errors.append(json.loads(capsys.readouterr().out)["errors"])
    assert errors[0] > 0 and errors[1] == 0


def test_an_answer_key_can_be_a_word_document(capsys, tmp_path):
    import docx

    doc = docx.Document()
    for line in BOAT.splitlines():
        doc.add_paragraph(line)
    doc.save(tmp_path / "key.docx")
    f = tmp_path / "mine.txt"
    f.write_text(BOAT, encoding="utf-8")
    assert "100.0%" in run(capsys, "grade", tmp_path / "key.docx", f).out


@pytest.mark.parametrize("n, more", [(10, ""), (11, "and 1 more"), (13, "and 3 more")])
def test_an_unclear_id_shows_ten_that_it_could_be(capsys, n, more):
    analysis = analyze(BOAT, BOAT)
    for i in range(n):
        history.save(analysis.grade(), BOAT, history.Recording(f"R{i}", "ferry", 180.0), "",
                     datetime(2026, 11, 1, 10, i), analysis=analysis)  # fmt: skip
    said = run(capsys, "progress", "show", "2026-11-01", code=1).out
    assert said.count("2026-11-01 10") == 10
    assert said.rstrip().endswith(more) and bool(more) == ("\n  and " in said)


def test_two_results_that_an_id_could_be_are_never_deleted(capsys, graded):
    run(capsys, "progress", "delete", "2026-11-09", "--yes")
    said = run(capsys, "progress", "delete", "2026-11", "--yes", code=1).out
    assert "could be any of these" in said and len(history.attempts()) == 2


def test_what_an_edit_prints_is_how_the_result_is_now(capsys, graded):
    name = graded[1].folder.name  # no tags, feeling, or note
    out = run(capsys, "progress", "edit", name, "--restore").out
    assert name in out and not any(w in out for w in ("tag", "feeling", "note", "discarded"))
    for feeling in (1, 10):
        out = run(capsys, "progress", "edit", name, "--feeling", feeling).out
        assert f"feeling: {feeling}/10" in out
    out = run(capsys, "progress", "edit", name, "--note", "Tired", "--add-tag", "A,B").out
    assert "new tags: A, B" in out and "tags: A, B\n" in out and "note: Tired\n" in out
    assert "new tag" not in run(capsys, "progress", "edit", name, "--add-tag", "b").out
    run(capsys, "progress", "edit", name, "--remove-tag", "A")  # alone, it's a change too
    assert history.attempts()[1].tags == ("B",)
    for wrong in ("0", "11", "good", "5.5"):
        with pytest.raises(SystemExit) as e:
            main(["progress", "edit", name, "--feeling", wrong])
        assert e.value.code == 2 and "1 to 10" in capsys.readouterr().err
    assert history.attempts()[1].feeling == 10


def test_a_tag_may_look_like_a_date_if_no_result_has_it(capsys, graded):
    run(capsys, "progress", "edit", "2026-11-01", "--add-tag", "2026-12-24")
    run(capsys, "progress", "edit", "2026-11-01", "--add-tag", "Morning")
    assert history.attempts()[0].tags == ("Serious", "2026-12-24", "Morning")


def test_an_export_says_only_what_is_so(capsys, graded, tmp_path):
    f = tmp_path / "grades.csv"
    assert "exported 1 graded attempt: " in run(capsys, "progress", "export", f, "--last", 1).out
    run(capsys, "progress", "edit", "2026-11-05", "--restore")
    assert "Discarded" not in run(capsys, "progress", "export", f).out  # there are none


def test_every_option_of_the_same_name_counts(capsys, graded):
    """A repeated option replaced the one before it, without a word."""
    run(capsys, "progress", "edit", "2026-11-05", "--add-tag", "A", "--add-tag", "B")
    assert history.attempts()[1].tags == ("A", "B")
    run(capsys, "progress", "edit", "2026-11-05", "--remove-tag", "A", "--remove-tag", "B")
    assert history.attempts()[1].tags == ()
    ids = [graded[0].folder.name, graded[2].folder.name]
    assert _ids(capsys, "--tag", "Serious", "--tag", "Not serious") == ids


@pytest.mark.parametrize("percent", ["200", "-5", "0", "nan", "most"])
def test_a_pass_mark_that_makes_no_sense_grades_nothing(capsys, mine, percent):
    """200 was "not passed yet: 0 errors (-10 allowed at 200%)", and -5 passed anything."""
    take = recording("ferry", "qa-180", BOAT)
    with pytest.raises(SystemExit) as e:
        main(["grade", str(take.folder), str(mine), "--save", f"--pass-percent={percent}"])
    assert e.value.code == 2 and history.attempts() == []
    assert f"'{percent}' isn't a percentage" in capsys.readouterr().err


@pytest.mark.parametrize("percent, code", [("98.5", 2), ("100", 2), ("50", 0)])
def test_a_pass_mark_that_makes_sense_is_used(capsys, mine, percent, code):
    take = recording("ferry", "qa-180", BOAT)  # mine: 98.2%
    run(capsys, "grade", take.folder, mine, "--pass-percent", percent, code=code)


@pytest.mark.parametrize("name", ["notes", "notes.bak", "notes.docx"])
def test_an_export_never_replaces_a_file_that_isnt_a_spreadsheet(capsys, graded, tmp_path, name):
    (tmp_path / name).write_text("my notes", encoding="utf-8")
    assert "something.csv" in run(capsys, "progress", "export", tmp_path / name, code=1).err
    assert (tmp_path / name).read_text(encoding="utf-8") == "my notes"


def test_the_question_before_deleting_says_how_many(capsys, monkeypatch, graded):
    asked = []
    monkeypatch.setattr("sys.stdin", type("Terminal", (), {"isatty": lambda self: True})())
    monkeypatch.setattr("builtins.input", lambda text: asked.append(text) or "")
    run(capsys, "progress", "delete", "2026-11-01", code=1)
    run(capsys, "progress", "delete", "2026-11-01", "2026-11-09", code=1)
    assert "delete this result?" in asked[0] and "delete these 2 results?" in asked[1]
    assert len(history.attempts()) == 3


def test_a_scripts_type_is_the_one_it_was_written_as(capsys):
    script(layout.draft_dir(layout.job_dir("charge"), "jury-1"), FIRE, category="jury_charge")
    (found,) = json.loads(run(capsys, "list", "scripts", "--json").out)
    assert found["category"] == "jury_charge"  # not guessed from its lines
