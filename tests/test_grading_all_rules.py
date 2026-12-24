"""One comparison, every set of rules (2026-12-24): relaxing a rule never lowers a score, the
three presets are in order, saved attempts keep every grade, and the spreadsheet explains
itself. Plus the counting fixes found by the audit that came with it."""

import csv
import itertools
import json
import random
from dataclasses import replace
from datetime import datetime

import pytest

from steno_dictation.grading import (
    PRESET_NAMES,
    PRESETS,
    Rules,
    all_rules,
    analyze,
    column_name,
    grade,
    history,
)
from steno_dictation.grading.tokens import tokenize

EXAM, BALANCED, WORDS = PRESETS["exam"], PRESETS["balanced"], PRESETS["words"]
ALL = all_rules()
_LEVEL = {"none": 0, "sentence": 1, "all": 2}


def kinds(key, attempt, rules=EXAM):
    return [m.kind for m in grade(key, attempt, rules).marks if m.counted]


def notes(key, attempt, rules=EXAM):
    return [m.note for m in grade(key, attempt, rules).marks if m.counted]


def _looser(a: Rules, b: Rules) -> bool:
    """Whether every rule in b is as strict as in a, or looser."""
    return (
        all(
            getattr(b, f) <= getattr(a, f)
            for f in ("capitals", "contractions", "numbers", "speakers", "names", "splits")
        )
        and _LEVEL[b.punctuation] <= _LEVEL[a.punctuation]
        and b.variants >= a.variants
    )


# --- the rules -------------------------------------------------------------------------------
def test_every_combination_of_rules_once_strictest_first():
    assert len(ALL) == len(set(ALL)) == len({r.id for r in ALL}) == 288
    assert ALL == all_rules()
    assert ALL[0] == Rules(punctuation="all", numbers=True, variants=False)
    assert ALL[-1] == WORDS
    places = {r: n for n, r in enumerate(ALL)}
    assert all(places[a] < places[b] for a, b in itertools.product(ALL, ALL)
               if a != b and _looser(a, b))  # fmt: skip
    assert places[EXAM] < places[BALANCED] < places[WORDS]


def test_column_names_are_unique_and_say_what_counts():
    names = [column_name(r) for r in ALL]
    assert len(set(names)) == 288
    assert [n.split(" rules: ")[0] for n in names if " rules: " in n] == [
        "Certification exam", "Balanced", "Most lenient"]  # fmt: skip
    counts, ignored = column_name(BALANCED).split(" -- ")
    assert counts == (
        "Balanced rules: accuracy % when these count as errors: wrong, missing, added, "
        "misspelled, or out-of-order words; missing or wrong periods and question marks; "
        "missing or wrong Q, A, and speakers; "
        "missing or wrong bylines and attorney names (BY MR. JONES:)"
    )
    assert ignored.startswith("and these don't: wrong capital letters; missing commas; ")
    assert names[0].endswith("nothing on this list is excused")


def test_a_preset_is_the_same_with_any_pass_mark():
    assert replace(BALANCED, pass_percent=90).preset == "balanced"
    assert Rules(numbers=True).preset == "custom"
    assert list(PRESETS) == ["exam", "balanced", "words"] and set(PRESET_NAMES) > set(PRESETS)


def test_rules_saved_before_splits_was_a_rule():
    old = {"capitals": False, "punctuation": "none", "contractions": False, "numbers": False,
           "speakers": False, "variants": True, "pass_percent": 90.0}  # fmt: skip
    assert Rules.from_dict(old) == replace(WORDS, pass_percent=90)
    assert Rules.from_dict({**old, "numbers": True}).splits  # a custom set: as it was graded
    assert Rules.from_dict({**old, "splits": True}).preset == "custom"
    assert Rules.from_dict({"capitals": True}) == EXAM


def test_names_are_graded_only_when_speakers_are():
    assert Rules().names and not Rules(speakers=False).names and not WORDS.names
    assert Rules(speakers=False, names=True) == Rules(speakers=False, names=False)
    old = Rules().to_dict()
    del old["names"]  # saved before it was a rule: speakers' names were graded with the rest
    assert Rules.from_dict(old) == EXAM
    assert Rules.from_dict({**old, "speakers": False}).names is False


# --- one comparison, every grade -------------------------------------------------------------
_POOL = ("the a I do not don't it's it is 25 twenty-five five 5 dollars $5 Mrs. Ms. Miss okay OK "
         "every day everyday all right alright a.m. AM May 1st 1 first Q car red went home cannot "
         "can can't he'd he had would").split()  # fmt: skip


def _random_pair(rnd):
    key = []
    for _ in range(rnd.randrange(1, 4)):
        words = [rnd.choice(_POOL) for _ in range(rnd.randrange(2, 9))]
        start = rnd.choice(["Q. ", "A. ", "", "THE COURT: "])
        key.append(start + " ".join(words) + rnd.choice([".", "?", ""]))
    attempt = []
    for line in key:
        words = line.split(" ")
        for _ in range(rnd.randrange(4)):
            i, r = rnd.randrange(len(words)), rnd.random()
            if r < 0.3:
                words[i] = rnd.choice(_POOL)
            elif r < 0.5 and len(words) > 1:
                words.pop(i)
            elif r < 0.7:
                words.insert(i, rnd.choice(_POOL))
            else:
                words.insert(rnd.randrange(len(words)), words.pop(i))
        attempt.append(" ".join(words))
    return "\n".join(key), "\n".join(attempt)


def test_relaxing_a_rule_never_adds_an_error():
    rnd = random.Random(24)
    looser = [(x, y) for x, y in itertools.product(range(288), repeat=2) if _looser(ALL[x], ALL[y])]
    for n in range(400):
        key, attempt = _random_pair(rnd)
        a = analyze(key, attempt)
        errors = [a.errors(r) for r in ALL]
        assert all(errors[y] <= errors[x] for x, y in looser), (key, attempt)
        for r, e in list(zip(ALL, errors, strict=True))[n % 16 :: 16]:
            g = a.grade(r)
            assert g.errors == e and g.accuracy == a.accuracy(r), (key, attempt, r)
            numbers = [m.n for m in g.marks if m.counted]
            assert numbers == list(range(1, e + 1))


def test_grading_twice_from_one_analysis_changes_nothing():
    a = analyze("Q. Is it Mrs. Lee?\nA. I don't know.", "Q. is it Ms. Lee\nA. I do not know.")
    first = a.grade(EXAM).to_dict()
    a.grade(WORDS)
    assert a.grade(EXAM).to_dict() == first


@pytest.mark.parametrize(
    ("key", "attempt", "strict", "loose"),
    [  # (kinds when the rule counts, kinds when it doesn't)
        ("I go every day.", "I go everyday.", ["split"], []),
        ("Then Westside won.", "Then west side won.", ["split"], ["capital"]),
    ],
)
def test_joined_words_either_way(key, attempt, strict, loose):
    assert kinds(key, attempt) == strict
    assert kinds(key, attempt, replace(EXAM, splits=False)) == loose
    assert kinds(key, attempt, WORDS) == []


def test_a_lost_capital_shows_when_the_contraction_itself_is_fine():
    key, attempt = "He left. Do not go.", "He left. don't go."
    assert kinds(key, attempt) == ["contraction"]
    assert kinds(key, attempt, replace(EXAM, contractions=False)) == ["capital"]
    assert kinds(key, attempt, BALANCED) == []


def test_a_designation_written_as_a_word_with_speakers_off_is_an_added_word():
    key, attempt = "Q. Where were you?", "So where were you?"
    assert kinds(key, attempt) == ["speaker"]
    (m,) = grade(key, attempt, WORDS).marks
    assert (m.kind, m.expected, m.written) == ("added", "", "So")
    (m,) = grade(attempt, key, WORDS).marks
    assert (m.kind, m.expected, m.written) == ("dropped", "So", "")


ANY_NAME = replace(EXAM, names=False)
BY_KEY = ("BY MR. JONES:\nQ. Where were you?\nA. Home.\nMS. OKAFOR: Objection.\n"
          "THE COURT: Overruled.\nBY MS. OKAFOR:\nQ. Mr. Jones asked you?\nA. Yes.\n")  # fmt: skip


@pytest.mark.parametrize(
    "byline",
    ["BY PLAINTIFF'S COUNSEL:", "BY PLAINTIFF’S COUNSEL", "By plaintiff's counsel:",
     "BY THE PROSECUTOR:", "BY COUNSEL FOR THE PLAINTIFF:", "BY MR. SMITH", "BY SMITH:",
     "BY PLAINTIFFS COUNSEL:", "PLAINTIFF'S COUNSEL:", "BY ATTORNEY FOR THE STATE:", ""],
)  # fmt: skip
def test_another_byline_is_one_error_or_none(byline):
    """2026-12-24: "BY PLAINTIFF'S COUNSEL" for "BY MR. JONES", as one of the choices."""
    attempt = BY_KEY.replace("BY MR. JONES:", byline)
    assert kinds(BY_KEY, attempt) == ["speaker"]
    assert kinds(BY_KEY, attempt, ANY_NAME) == kinds(BY_KEY, attempt, WORDS) == []


def test_any_attorney_name_will_do_but_who_speaks_still_counts():
    def loose(old, new):
        return kinds(BY_KEY, BY_KEY.replace(old, new, 1), ANY_NAME)

    assert loose("MS. OKAFOR: Obj", "DEFENSE COUNSEL: Obj") == []
    assert loose("MS. OKAFOR: Obj", "MS. OKAFER: Obj") == []
    assert loose("A. Home", "BY MR. JONES:\nA. Home") == []  # one too many
    assert loose("MS. OKAFOR: Obj", "Obj") == ["speaker"]
    assert loose("MS. OKAFOR: Obj", "THE COURT: Obj") == ["speaker"]
    assert loose("MS. OKAFOR: Obj", "Q. Obj") == ["speaker"]
    assert loose("THE COURT:", "MS. OKAFOR:") == ["speaker"]
    assert loose("Q. Where", "Where") == ["speaker"]
    assert loose("Q. Mr. Jones asked", "Q. Mr. Smith asked") == ["wrong"]  # said out loud


def test_words_that_only_look_like_a_byline_stay_words():
    key = "THE COURT: The fire was seen\nby Mr. Lee and by counsel for the state. It burned.\n"
    for attempt in (key, key.replace("\n", " "), key.replace("Lee and", "Lee\nand"),
                    key.replace("by counsel", "\nby counsel").replace("state.", "state.\n"),
                    key.upper()):  # fmt: skip
        assert kinds(key, attempt, replace(EXAM, capitals=False)) == [], attempt


def test_miss_ms_and_mrs_only_when_they_must_match():
    strict = replace(EXAM, variants=False)
    assert kinds("Then Mrs. Lee spoke.", "Then Ms. Lee spoke.") == []
    assert len(kinds("Then Mrs. Lee spoke.", "Then Ms. Lee spoke.", strict)) == 1
    # moved, and written the other way: one word out of order, or one dropped and one added
    key, attempt = "Then Ms. Lee spoke.", "Then Lee spoke Miss."
    assert kinds(key, attempt) == ["transposed"]
    assert sorted(kinds(key, attempt, strict)) == ["added", "dropped"]


def test_long_transcripts_get_every_grade_fast():
    import time

    line = "Q. Where were you on the night of the fire, sir?\nA. I was at home with my sister.\n"
    key = line * 150  # 2,550 words
    attempt = key.replace("sister", "brother", 40)
    t0 = time.perf_counter()
    a = analyze(key, attempt)
    assert {a.errors(r) for r in ALL} == {40}
    assert time.perf_counter() - t0 < 5


# --- counting fixes --------------------------------------------------------------------------
_QA = [
    "Q. Did you check the lights before you went to enter the building?",
    "A. Yes. I went in to enter the north side.",
    "Q. And who was with you when you got to the building?",
    "A. My partner was there. He had the keys to the building.",
    "Q. What did he say about the building?",
    "A. He said nothing.",
]


@pytest.mark.parametrize("line", range(1, 5))
def test_a_line_left_out_or_written_twice_costs_its_own_words_only(line):
    """The words around the gap often repeat ("enter ... enter"): the gap must not slide into
    the next sentence and add a missing period."""
    toks = tokenize(_QA[line])
    key = "\n".join(_QA)
    left_out = "\n".join(_QA[:line] + _QA[line + 1 :])
    twice = "\n".join(_QA[: line + 1] + _QA[line:])
    for attempt, kind in [(left_out, "dropped"), (twice, "added")]:
        assert set(kinds(key, attempt)) == {"speaker", kind}, attempt
        assert len(kinds(key, attempt)) == len(toks)
        assert kinds(key, attempt, WORDS) == [kind] * (len(toks) - 1)


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("In 1985 he left.", "In nineteen eighty-six he left."),
        ("In nineteen eighty-five he left.", "In 1986 he left."),
        ("It was $25.", "It was twenty-six dollars."),
        ("In 1985 he left.", "In 1986 he left."),
    ],
)
def test_a_wrong_number_is_one_wrong_word_however_its_written(key, attempt):
    for rules in (EXAM, WORDS):
        assert kinds(key, attempt, rules) == ["wrong"]


def test_two_numbers_both_in_words_are_compared_word_by_word():
    assert kinds("He is twenty-five.", "He is thirty-six.") == ["wrong", "wrong"]


def test_a_phrase_does_not_cross_the_end_of_a_sentence():
    key, attempt = "It was all. Right after, he left.", "It was alright after, he left."
    assert "split" not in kinds(key, attempt)
    assert len(kinds(key, attempt, WORDS)) == 2
    assert kinds("It was all right after.", "It was alright after.") == ["split"]


def test_am_and_pm_in_capitals_are_no_capital_error():
    assert notes("At 9 a.m. we met.", "At 9 A.M. we met.") == []
    assert notes("At 9 a.m. we met.", "At 9 AM we met.") == ["Period in an abbreviation"]
    assert notes("Yes, I am here.", "Yes, I AM here.") == ["Capital letter"]


def test_a_missing_period_points_at_the_period_after_the_dropped_words():
    g = grade("I drove and left. He stayed.", "I drove He stayed.")
    marks = [(m.kind, m.expected, m.n) for m in g.marks if m.counted]
    assert marks == [("dropped", "and", 1), ("dropped", "left", 2), ("punctuation", ".", 3)]
    for m in g.marks:
        assert g.key[slice(*m.key_span)] == m.expected


def test_stopping_mid_sentence_is_only_the_missing_words_with_a_note():
    key = "\n".join(_QA)
    attempt = key[: key.index(" was with you")]
    g = grade(key, attempt)
    assert "punctuation" not in g.by_kind()
    missed = sum(not t.designation for t in tokenize(key[len(attempt) :]))
    assert g.notes == [f"The last {missed} words of the dictation aren't in the transcript. "
                       "Each one is an error."]  # fmt: skip
    # the last sentence of all, stopped: its period is missing too
    assert kinds("I drove and left.", "I drove") == ["dropped", "dropped", "punctuation"]


def test_starting_late_gets_a_note():
    g = grade("\n".join(_QA), "\n".join(_QA[2:]))
    assert any(n.startswith("The first 2") and "aren't in the transcript" in n for n in g.notes)


# --- the score -------------------------------------------------------------------------------
@pytest.mark.parametrize("attempt", ["", "Q.\nA.", "zebra quilt"])
def test_nothing_right_scores_zero_whatever_the_word_count(attempt):
    """An NCRA count is bigger than the number of words: a blank page scored 12%."""
    a = analyze("Q. Where were you?\nA. Home.", attempt, words=1000)
    assert a.matched == 0
    for r in ALL[::20]:
        g = a.grade(r)
        assert g.accuracy == a.accuracy(r) == 0.0 and not g.passed
    assert type(g).from_dict(g.to_dict()).accuracy == 0.0


def test_the_recordings_count_is_what_accuracy_is_out_of():
    a = analyze("one two three four", "one two three", words=10)
    assert a.matched == 3 and a.accuracy(WORDS) == pytest.approx(90)
    assert analyze("one two", "two one").matched == 2  # out of order is still written


def test_a_saved_score_is_never_rounded_up_to_the_pass_mark():
    key = " ".join(f"w{chr(97 + n // 26)}{chr(97 + n % 26)}" for n in range(200))
    attempt = " ".join(key.split()[:-6]) + " zz" * 6
    g = grade(key, attempt, WORDS, words=119.9)
    assert not g.passed and 94.99 < g.accuracy < 95  # 94.9958
    assert g.to_dict()["accuracy"] == 94.99


def test_a_different_recordings_key_is_noticed_under_any_rules():
    key = "\n".join(_QA)
    other = "The lighthouse keeper lit his lamp each evening and wrote down every passing ship."
    a = analyze(key, other)
    assert a.mismatched
    assert all(any("More than half" in n for n in a.grade(r).notes) for r in ALL[::40])
    assert not analyze(key, "\n".join(_QA[:3])).mismatched
    # many small errors in the right transcript aren't a wrong key
    assert not analyze(key, key.lower().replace("?", "").replace(".", "")).mismatched


# --- saved attempts --------------------------------------------------------------------------
KEY = "Q. Where were you every day?\nA. I don't know. At home."
MINE = "Q. where were you everyday\nA. I do not know. At hime."


def _save(root, name="Fire", key=KEY, mine=MINE, words=None, **more):
    rec = history.Recording(name, wpm=200, category="qa", words=words)
    g = grade(key, mine, more.pop("rules", EXAM), words=words)
    return history.save(g, mine, rec, "<p>page</p>", datetime(2026, 12, 24, 9), root, **more)


def _strip_to_old_format(a):
    """grade.json as the app wrote it before 2026-12-24."""
    f = a.folder / history.GRADE_FILE
    d = json.loads(f.read_text(encoding="utf-8"))
    for k in ("scores", "all_grades", "mismatched", "matched"):
        del d[k]
    del d["rules"]["splits"]
    f.write_text(json.dumps(d), encoding="utf-8")
    return next(x for x in history.attempts(a.folder.parent) if x.folder == a.folder)


def test_a_saved_attempt_keeps_every_grade(tmp_path):
    a = _save(tmp_path)
    analysis = analyze(KEY, MINE)
    assert [a.scores[p]["errors"] for p in PRESETS] == [analysis.errors(r) for r in
                                                        PRESETS.values()]  # fmt: skip
    assert history.attempts(tmp_path) == [a] and history.scores_of(a) == a.scores
    got = history.all_grades_of(a)
    assert [r for r, _, _ in got] == list(ALL)
    assert [e for _, e, _ in got] == [analysis.errors(r) for r in ALL]


def test_saved_grades_are_read_not_worked_out_again(tmp_path, monkeypatch):
    a = _save(tmp_path)
    monkeypatch.setattr(history, "analyze", lambda *a, **k: pytest.fail("graded again"))
    history.scores_of(a)
    assert len(history.all_grades_of(a)) == 288


def test_an_older_attempt_is_graded_again_without_changing_its_files(tmp_path):
    new = _save(tmp_path, words=20)
    old = _strip_to_old_format(new)
    before = (old.folder / history.GRADE_FILE).read_bytes()
    assert old.scores == {}
    assert history.scores_of(old) == new.scores
    assert history.all_grades_of(old) == history.all_grades_of(new)
    assert (old.folder / history.GRADE_FILE).read_bytes() == before


def test_an_attempt_saved_with_fewer_rules_gets_the_same_grade_everywhere(tmp_path):
    """0.15.0 had 192 combinations: its grades aren't mixed with this version's."""
    new = _save(tmp_path, words=20)
    path = new.folder / history.GRADE_FILE
    d = json.loads(path.read_text(encoding="utf-8"))
    d["all_grades"].popitem()
    d["scores"]["exam"]["errors"] = 99
    path.write_text(json.dumps(d), encoding="utf-8")
    old = history.attempts(tmp_path)[0]
    assert old.scores == {}  # Track progress works them out, as the export does
    assert history.scores_of(old) == new.scores


def test_an_older_attempts_text_is_not_cleaned_twice(tmp_path):
    """Its key and transcript lost their line numbers when it was graded; a number that now
    starts a line is the student's."""
    key = "1  25 men.\n2  12 jurors sat.\n3  14 people came.\n4  30 more left."
    old = _strip_to_old_format(_save(tmp_path, key=key, mine=key))
    assert history.scores_of(old)["exam"]["errors"] == 0
    (old.folder / history.TRANSCRIPT).unlink()  # only the cleaned copy is left
    assert history.scores_of(old)["exam"]["errors"] == 0
    assert history.load(old.folder).key.startswith("25 men.\n12 jurors")


def test_choosing_other_rules_for_a_saved_attempt(tmp_path):
    a = _save(tmp_path, tags=["Serious"], note="tired")
    g = grade(KEY, MINE, replace(BALANCED, pass_percent=50))
    b = history.replace_grade(a.folder, g, "<p>new page</p>")
    assert (b.preset, b.errors, b.pass_percent) == ("balanced", g.errors, 50.0)
    assert (b.when, b.recording, b.tags, b.note) == (a.when, a.recording, a.tags, a.note)
    assert b.graded_view.read_text(encoding="utf-8") == "<p>new page</p>"
    assert b.scores["words"]["passed"] and not a.scores["words"]["passed"]  # the new pass mark
    assert history.attempts(tmp_path) == [b]
    assert history.load(b.folder).rules == g.rules


def test_other_rules_that_cant_be_saved_leave_the_old_grade(tmp_path, monkeypatch):
    a = _save(tmp_path)
    real = history.atomic_write_text

    def full(dest, text):
        if dest.name == history.GRADE_FILE:
            raise OSError(28, "No space left on device")
        real(dest, text)

    monkeypatch.setattr(history, "atomic_write_text", full)
    with pytest.raises(OSError):
        history.replace_grade(a.folder, grade(KEY, MINE, WORDS), "<p>new page</p>")
    assert history.attempts(tmp_path) == [a]
    assert a.graded_view.read_text(encoding="utf-8") == "<p>page</p>"


@pytest.mark.parametrize("fails_on", [history.TRANSCRIPT, history.GRADE_FILE, history.GRADED_VIEW])
def test_an_attempt_is_saved_whole_or_not_at_all(tmp_path, monkeypatch, fails_on):
    real = history.atomic_write_text

    def full(dest, text):
        if dest.name == fails_on:
            raise OSError(28, "No space left on device")
        real(dest, text)

    monkeypatch.setattr(history, "atomic_write_text", full)
    with pytest.raises(OSError):
        _save(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_save_cut_short_by_a_crash_is_not_listed(tmp_path):
    a = _save(tmp_path)
    a.folder.rename(tmp_path / f"{history._UNFINISHED}abc")
    assert history.attempts(tmp_path) == []


# --- the spreadsheet -------------------------------------------------------------------------
def _export(tmp_path, rows):
    out = tmp_path / "results.csv"
    history.export_csv(rows, out)
    with out.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def test_the_spreadsheet_has_every_grade_and_no_repeated_heading(tmp_path):
    assert len(set(history.CSV_COLUMNS)) == len(history.CSV_COLUMNS)
    a = _save(tmp_path / "p", words=20, rules=BALANCED)
    (row,) = _export(tmp_path, [a])
    assert row["Rules the student chose"].startswith("Balanced: ")
    assert row["Words the accuracy is out of"] == "20"
    assert "NCRA" in row["Where that word count comes from"]
    for p, name in [("exam", "Certification exam"), ("balanced", "Balanced"),
                    ("words", "Most lenient")]:  # fmt: skip
        assert row[f"{name} grade: errors"] == str(a.scores[p]["errors"])
        assert row[f"{name} grade: accuracy %"] == row[column_name(PRESETS[p])]
    scores = [float(row[column_name(r)]) for r in ALL]
    assert scores[0] == min(scores) and scores[-1] == max(scores)
    assert row["Warning"] == ""


def test_the_spreadsheet_is_safe_and_private(tmp_path):
    a = _save(tmp_path / "p", name="=cmd|'/c calc'!A1", note="  @SUM(1)", tags=["-1", "ok"])
    (row,) = _export(tmp_path, [a])
    assert row["Recording"].startswith("'=") and row["Student's note"].startswith("'")
    assert row["Tags"].startswith("'-1")
    assert row["Folder of the saved attempt"].lstrip("'") == a.folder.name
    assert str(tmp_path) not in (tmp_path / "results.csv").read_text(encoding="utf-8-sig")


def test_the_spreadsheet_flags_a_wrong_recording_and_missing_files(tmp_path):
    wrong = _save(tmp_path / "p", mine="Nothing here is like the dictation that was played.")
    old = _strip_to_old_format(_save(tmp_path / "q", mine="Something else was said that day."))
    gone = _save(tmp_path / "r")
    (gone.folder / history.GRADE_FILE).unlink()
    rows = _export(tmp_path, [wrong, old, gone])
    assert ["different recording" in r["Warning"] for r in rows] == [True, True, False]
    assert "couldn't be read" in rows[2]["Warning"]
    assert rows[2]["Errors with the rules the student chose"] == str(gone.errors)
    assert history.scores_of(replace(gone, scores={})) == {}
    assert history.all_grades_of(gone) == []


def test_the_spreadsheet_says_when_an_older_grade_no_longer_adds_up(tmp_path):
    """The student's own columns show the grade as saved; the others are graded today."""
    same = _strip_to_old_format(_save(tmp_path / "same", words=20, rules=EXAM))
    old = _strip_to_old_format(_save(tmp_path / "old", words=20, rules=EXAM))
    path = old.folder / history.GRADE_FILE
    d = json.loads(path.read_text(encoding="utf-8"))
    d["errors"] += 3  # that version counted three more
    path.write_text(json.dumps(d), encoding="utf-8")
    (old,) = history.attempts(tmp_path / "old")
    row, unchanged = _export(tmp_path, [old, same])
    assert row["Errors with the rules the student chose"] == str(same.errors + 3)
    assert row["Certification exam grade: errors"] == str(same.errors)
    assert "earlier version" in row["Warning"]
    assert f"saved (errors: {same.errors + 3})" in row["Warning"]
    assert f"same rules: {same.errors})" in row["Warning"]
    assert unchanged["Warning"] == ""
