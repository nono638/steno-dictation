"""Grading, from the mutation sweep of 2026-12-31 and the trials that came with it: transcript
files as other programs write them, what saved grades and the spreadsheet say, which recording
is found, and how words are lined up."""

import csv
import json
import os
from datetime import datetime

import pytest

from steno_dictation.errors import UserError
from steno_dictation.grading import PRESETS, Rules, files, grade, history, view
from steno_dictation.grading.files import check_length, check_text, read_transcript
from steno_dictation.grading.grade import analyze
from steno_dictation.grading.match import Candidate, Matcher, fingerprint, overlap
from steno_dictation.grading.rules import all_rules

EXAM, WORDS = PRESETS["exam"], PRESETS["words"]


# --- transcript files ------------------------------------------------------------------------
def _rtf(tmp_path, body, head=r"\ansi\ansicpg1252"):
    f = tmp_path / "t.rtf"
    f.write_bytes((r"{\rtf1" + head + " " + body + "}").encode("utf-8"))
    return read_transcript(f)


def test_a_transcript_exactly_at_a_limit_is_graded(monkeypatch):
    monkeypatch.setattr(files, "MAX_CHARS", 20)
    monkeypatch.setattr(files, "MAX_EXTRA_WORDS", 3)
    assert check_text("a" * 20) == "a" * 20
    check_length("one two three four five", "one two")
    with pytest.raises(UserError, match="21 characters"):
        check_text("a" * 21)
    with pytest.raises(UserError, match="has 6 words"):
        check_length("one two three four five six", "one two")


def test_rtf_with_hidden_steno_keeps_the_students_own_characters(tmp_path):
    """Only what's hidden goes: not the curly quotes and accents of the words that show."""
    text = _rtf(tmp_path, r"{\v STPH}I don\'92t know \u8212\'97 {\v TPHO}no\{1\}.\par")
    assert text == "I don’t know — no{1}.\n"


def test_rtf_hidden_steno_with_formatting_or_raw_letters_inside_stays_hidden(tmp_path):
    assert _rtf(tmp_path, r"A. {\v STPH {\b TPH} WR}Home.\par") == "A. Home.\n"
    assert _rtf(tmp_path, r"A. {\v é STPH}Home.\par") == "A. Home.\n"


def test_a_file_is_read_as_what_it_is_whatever_its_name(tmp_path):
    """Text saved as .rtf lost its line breaks ("youwhen"); RTF saved as .txt was graded with its
    control words."""
    words = "Q. Where were you\r\nwhen it happened?\r\nA. At home.\r\n"
    (tmp_path / "t.rtf").write_bytes(words.encode())
    assert read_transcript(tmp_path / "t.rtf").split() == words.split()
    (tmp_path / "t.txt").write_bytes(b"\xef\xbb\xbf" + rb"{\rtf1\ansi Q. Where?\par A. Home.\par}")
    assert read_transcript(tmp_path / "t.txt") == "Q. Where?\nA. Home.\n"
    (tmp_path / "t.txt").write_bytes(words.encode())
    assert read_transcript(tmp_path / "t.txt") == words


@pytest.mark.parametrize(
    ("page", "apostrophe", "e"),
    [("1252", "92", "e9"), ("10000", "d5", "8e"), ("99999", "92", "e9"), ("0", "92", "e9")],
)
def test_rtf_escaped_characters_in_any_code_page(tmp_path, page, apostrophe, e):
    """The Mac's, and pages that don't exist: these files couldn't be opened at all."""
    body = rf"Q. Don\'{apostrophe}t the caf\'{e}s close?\par"
    assert _rtf(tmp_path, body, rf"\ansi\ansicpg{page}") == "Q. Don’t the cafés close?\n"


def test_rtf_with_a_character_that_cant_be_read_or_an_emoji_still_opens(tmp_path):
    assert _rtf(tmp_path, r"Q. So\'9d you left?\par").replace("�", "") == "Q. So you left?\n"
    text = _rtf(tmp_path, r"A. Yes \u-10179?\u-8704? sir.\par")
    assert text == "A. Yes \U0001f600 sir.\n" and text.encode("utf-8")  # (it can be saved)


def _docx(tmp_path, build):
    import docx

    d = docx.Document()
    build(d)
    d.save(tmp_path / "t.docx")
    return read_transcript(tmp_path / "t.docx")


def _run(text, wrap="{}", props=""):
    """A run of text as Word writes it, inside other elements."""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    run = f"<w:r {nsdecls('w')}>{props}<w:t>{text}</w:t></w:r>"
    return parse_xml(wrap.format(run).replace("NS", nsdecls("w"), 1))


def test_word_text_in_a_table_inside_a_table_is_read_once(tmp_path):
    def build(d):
        cell = d.add_table(1, 1).cell(0, 0)
        cell.paragraphs[0].add_run("Q. Where were you?")
        cell.add_table(1, 1).cell(0, 0).text = "A. At home."

    assert _docx(tmp_path, build).split() == "Q. Where were you? A. At home.".split()


def test_word_text_moved_with_tracked_changes_is_read_where_it_is_now(tmp_path):
    def build(d):
        p = d.add_paragraph("I ")._p
        p.append(_run("then ", '<w:moveFrom NS w:id="1" w:author="x">{}</w:moveFrom>'))
        p.append(_run("went home"))
        p.append(_run(" then", '<w:moveTo NS w:id="2" w:author="x">{}</w:moveTo>'))

    assert _docx(tmp_path, build).split() == ["I", "went", "home", "then"]


def test_word_hidden_text_is_not_the_students_words(tmp_path):
    """As in RTF: some CAT programs keep the steno there."""

    def build(d):
        p = d.add_paragraph("A. ")
        p.add_run("STKPWHR ").font.hidden = True
        p.add_run("Home").font.hidden = False
        p.add_run(" now.")

    assert _docx(tmp_path, build) == "A. Home now."


def test_word_text_box_is_read_once(tmp_path):
    """Word writes a text box twice, the second time for old versions."""
    box = (
        '<w:r NS xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        "<mc:AlternateContent><mc:Choice Requires='wps'><w:txbxContent><w:p>{0}</w:p>"
        "</w:txbxContent></mc:Choice><mc:Fallback><w:pict><w:txbxContent><w:p>{0}</w:p>"
        "</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>"
    )
    assert _docx(tmp_path, lambda d: d.add_paragraph("A. ")._p.append(_run("Yes.", box))) == (
        "A. Yes."
    )


@pytest.mark.parametrize("name", ["t.docx", "t.pdf"])
@pytest.mark.parametrize("raw", [b"", b"Not one of those at all."])
def test_a_damaged_word_or_pdf_file_says_what_to_do(tmp_path, name, raw):
    (tmp_path / name).write_bytes(raw)
    with pytest.raises(UserError, match=rf"{name} can't be read: .*as text or RTF"):
        read_transcript(tmp_path / name)
    with pytest.raises(FileNotFoundError):  # has its own message
        read_transcript(tmp_path / f"gone {name}")


# --- which recording -------------------------------------------------------------------------
_SCRIPT = (
    "Q. Did you load the gray van near the bakery?\nA. Yes, my neighbor carried the crate.\n"
    "Q. Who signed the invoice at the harbor?\nA. The clerk did, before the storm reached us.\n"
)


def test_an_unrelated_transcript_isnt_matched_to_the_only_recording(tmp_path):
    f = tmp_path / "k.txt"
    f.write_text(_SCRIPT, encoding="utf-8")
    only = [Candidate("only", f)]
    other = (
        "Members of the jury, I will now instruct you on the principles of law that apply here. "
        "The defendant is presumed innocent until the evidence says otherwise."
    )
    assert Matcher().find(other, only) is None
    found = Matcher().find(_SCRIPT, only)
    assert (found.id, found.same, found.sure) == ("only", (), True)
    assert found.selected == 0.0  # no recording was picked
    assert overlap(fingerprint(""), fingerprint(_SCRIPT)) == 0.0


def test_a_key_is_read_once_until_its_file_changes(tmp_path, monkeypatch):
    from steno_dictation.grading import match

    f = tmp_path / "k.txt"
    f.write_text("Something else entirely.", encoding="utf-8")
    os.utime(f, ns=(10**18, 10**18))
    read = []
    monkeypatch.setattr(match, "read_transcript", lambda p: read.append(p) or read_transcript(p))
    m = Matcher()
    for _ in range(3):
        assert m.find(_SCRIPT, [Candidate("k", f)]) is None
    assert len(read) == 1
    f.write_text(_SCRIPT, encoding="utf-8")
    os.utime(f, ns=(2 * 10**18, 2 * 10**18))  # made again, later
    assert m.find(_SCRIPT, [Candidate("k", f)]).id == "k"


# --- saved grades ----------------------------------------------------------------------------
KEY = "Q. Where were you every day?\nA. I don't know. At home."
MINE = "Q. where were you everyday\nA. I do not know. At hime."


def _save(root, rules=EXAM, words=None, method="syllabic", mine=MINE):
    rec = history.Recording("Fire", wpm=200, method=method, category="qa", words=words)
    g = grade(KEY, mine, rules, words=words)
    return g, history.save(g, mine, rec, "", datetime(2026, 12, 31, 9), root)


def _rows(tmp_path, attempts):
    history.export_csv(attempts, tmp_path / "results.csv")
    with (tmp_path / "results.csv").open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def test_every_saved_grade_is_out_of_the_recordings_word_count(tmp_path):
    g, a = _save(tmp_path, words=50)
    assert a.words == 50 and a.accuracy == a.scores["exam"]["accuracy"]
    assert a.scores["words"]["accuracy"] == 98.0  # 1 error ("hime") in 50 words
    for rules, n, accuracy in history.all_grades_of(a):
        assert accuracy == pytest.approx(100 * (1 - n / 50)), rules


def test_an_attempt_is_saved_where_the_folders_path_is_long(tmp_path):
    """Windows allows 260 characters unless it's told otherwise: the grade couldn't be saved."""
    root = tmp_path / ("p" * (150 - len(str(tmp_path))))
    rec = history.Recording("200wpm Q&A 4-voice " + "Blood Spatter Expert " * 5)
    for n in (1, 2):
        a = history.save(grade(KEY, MINE), MINE, rec, "<p>", datetime(2026, 12, 31, 9), root)
        longest = a.folder / ".transcript.12345678.tmp.txt"  # while it's being written
        assert len(str(longest)) < 260, n
        assert a.folder.name.startswith("2026-12-31 090000 200wpm Q&A 4-voice Blood")
        assert len(history.attempts(root)) == n


def test_grades_from_a_later_version_with_more_rules_are_kept_as_saved(tmp_path):
    _, a = _save(tmp_path)
    f = a.folder / history.GRADE_FILE
    d = json.loads(f.read_text(encoding="utf-8"))
    d["all_grades"]["a rule of 2028=True"] = [7, 50.0]
    d["scores"]["exam"]["errors"] = 7
    f.write_text(json.dumps(d), encoding="utf-8")
    (again,) = history.attempts(tmp_path)
    assert again.scores["exam"]["errors"] == 7


def test_the_spreadsheet_says_how_words_were_counted(tmp_path):
    attempts = [
        _save(tmp_path / "a", words=20, method="syllabic")[1],
        _save(tmp_path / "b", words=20, method="actual")[1],
        _save(tmp_path / "c")[1],
    ]
    rows = _rows(tmp_path, attempts)
    ncra = "NCRA words (1.4 syllables = 1 word)"
    assert [r["How the speed counts words"] for r in rows] == [ncra, "actual words", ncra]
    assert [r["Where that word count comes from"] for r in rows] == [
        f"the recording's own count of {ncra}",
        "the recording's own count of actual words",
        "words in the answer key",
    ]


def test_the_spreadsheet_says_when_this_version_counts_more_errors(tmp_path):
    g, a = _save(tmp_path / "p")
    f = a.folder / history.GRADE_FILE
    d = json.loads(f.read_text(encoding="utf-8"))
    del d["all_grades"], d["scores"]  # from before 2026-12-24, and it counted one fewer
    d["errors"] -= 1
    f.write_text(json.dumps(d), encoding="utf-8")
    (row,) = _rows(tmp_path, history.attempts(tmp_path / "p"))
    assert f"saved (errors: {g.errors - 1})" in row["Warning"]
    assert f"same rules: {g.errors})" in row["Warning"]


def test_the_three_grades_say_error_or_errors():
    one = {"errors": 1, "accuracy": 99.0, "passed": True}
    scores = {"exam": {**one, "errors": 2}, "balanced": one, "words": {**one, "errors": 0}}
    lines = view.scores_text(scores).split("\n")[1:]
    assert ["2 errors," in lines[0], "1 error," in lines[1], "0 errors," in lines[2]] == [True] * 3


# --- lining the words up ---------------------------------------------------------------------
def errors(key, attempt, rules=EXAM):
    return grade(key, attempt, rules).errors


def notes(key, attempt, rules=EXAM):
    return grade(key, attempt, rules).notes


def test_a_misplaced_q_or_a_never_costs_a_word():
    """Words are lined up first: where speakers aren't graded, they're all that counts."""
    assert errors("A. Home alone?", "Home A. alone?", WORDS) == 0
    assert errors("A. Home alone?", "Home A. alone?") == 2
    assert errors("A. Home alone.", "Home A.", WORDS) == 1


def test_a_repeated_phrase_left_out_is_the_one_whose_capitals_and_periods_are_missing():
    assert errors("And the light was on. The light stayed on.", "The light stayed on.") == 5
    assert errors("The light was on, and the light stayed on.",
                  "The light stayed on.") == 5  # fmt: skip
    assert errors("I saw him. I saw him, so I ran.", "I saw him, so I ran.") == 3
    assert errors("I saw him, and I saw him.", "I saw him.") == 4


def test_capitals_never_cost_a_word():
    """A name list in capitals once and not the other time: the words decide which is which."""
    names = "able baker charlie delta echo foxtrot golf hotel india juliet kilo lima mike"
    key = f"{names} came. {names.title()} left."
    assert errors(key, f"{names.title()} came.", WORDS) == 14
    assert errors(key, f"{names} left.", WORDS) == 14


def test_only_words_written_right_keep_a_score_above_zero():
    """A recording's count is bigger than the key's words: one wrong number isn't 98%."""
    assert grade("1985.", "Nineteen eighty-six.", WORDS, words=50).accuracy == 0.0
    assert grade("Don't.", "Do not.", WORDS, words=50).accuracy == 100.0
    assert grade("Everybody.", "Every body.", WORDS, words=50).accuracy == 100.0


def test_a_transcript_that_is_mostly_extra_words_gets_the_wrong_recording_note():
    key = "He opened the gate and walked to the barn."
    extra = " ".join(["Something else was said after that by another person."] * 2)
    assert any("check that you picked" in n for n in notes(key, f"{key} {extra}"))
    assert notes(f"{key} {key} {key}", f"{key} {key} {key} Yes.") == []


@pytest.mark.parametrize(("missing", "noted"), [(9, False), (10, True)])
def test_ten_words_missing_at_an_end_get_a_note(missing, noted):
    some = " ".join(
        "able baker charlie delta echo foxtrot golf hotel india juliet".split()[:missing]
    )
    rest = " ".join(f"word{c} then" for c in "abcdefghijklmnop")
    assert any(n.startswith(f"The first {missing} words") for n in
               notes(f"{some} {rest}", rest, WORDS)) == noted  # fmt: skip
    assert any(n.startswith(f"The last {missing} words") for n in
               notes(f"{rest} {some}", rest, WORDS)) == noted  # fmt: skip


def _marks(key, attempt, rules=EXAM):
    return [m for m in grade(key, attempt, rules).marks if m.counted]


@pytest.mark.parametrize(
    ("key", "attempt", "n"),
    [  # words wrong, whatever happened to the Qs, As, and speakers around them
        ("Q. Can't he?", "Can't Q. she?", 1),
        ("Q. One way home.", "Another way Q. home.", 1),
        ("A. Yes.\nQ. Go on.", "Yes, sir.\nGo on.", 1),
    ],
)
def test_words_are_paired_before_speakers(key, attempt, n):
    assert errors(key, attempt, WORDS) == n


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("Two hundred five dollars.", "Two hundred and five dollars."),
        ("He paid five thousand dollars.", "He paid 5 thousand dollars."),
        ("He paid $2 million for it.", "He paid two million dollars for it."),
    ],
)
def test_a_number_half_written_the_same_way_is_still_one_number(key, attempt):
    assert errors(key, attempt) == errors(attempt, key) == 0


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("He paid two hundred and five dollars.", "He paid two hundred five dollars."),
        ("There were one hundred and ten.", "There were one hundred ten."),
        ("It sold for one hundred and twenty-five thousand three hundred and forty-two dollars.",
         "It sold for $125,342."),
    ],
)  # fmt: skip
def test_a_long_number_in_words_is_right_either_way_anywhere_in_a_sentence(key, attempt):
    """The "and" was an error, except in a number that began its sentence; a number of more than
    eight words was several."""
    strict = Rules(numbers=True)
    for a, b in ((key, attempt), (attempt, key)):
        assert errors(a, b) == errors(a, b, WORDS) == 0
        assert {m.kind for m in _marks(a, b, strict)} == {"number"}
    assert errors("I saw five and he left.", "I saw five he left.") == 1  # a word like any other


def test_a_word_moved_to_another_sentence_or_speaker_is_two_errors():
    assert errors("I then left. He came.", "I left. He then came.", WORDS) == 2
    assert errors("He came. I left then.", "He then came. I left.", WORDS) == 2
    # also where the first speaker was cut off, so no period says so
    assert errors("Q. So he then --\nA. Yes, I went.", "Q. So then --\nA. He yes, I went.",
                  WORDS) == 2  # fmt: skip
    assert errors("I left then. He came.", "I then left. He came.", WORDS) == 1


def test_a_speaker_written_as_a_word_is_marked_at_that_word_only():
    key, attempt = "Q. Where were you?", "So where were you?"
    for m in _marks(key, attempt, WORDS):  # an added word: nothing of the key's is missing
        assert (m.kind, m.expected, m.key_span) == ("added", "", (0, 0))
        assert attempt[slice(*m.attempt_span)] == m.written == "So"
    (m,) = _marks(attempt, key, WORDS)  # and the other way: "So" is missing, before "Q."
    assert (m.kind, m.written, m.attempt_span) == ("dropped", "", (0, 0))
    assert attempt[slice(*m.key_span)] == m.expected == "So"


def test_a_byline_written_as_a_word_is_a_names_error_or_an_added_word():
    from dataclasses import replace

    key, attempt = "BY MR. HARRIS:\nQ. How are you?", "So\nQ. How are you?"
    any_name = replace(EXAM, names=False)
    assert [m.kind for m in _marks(key, attempt)] == ["speaker"]
    assert [m.kind for m in _marks(key, attempt, any_name)] == ["added"]
    assert [m.kind for m in _marks(attempt, key)] == ["speaker"]
    assert [m.kind for m in _marks(attempt, key, any_name)] == ["dropped"]


def test_words_missing_before_the_first_one_written_are_marked_at_the_top():
    assert [m.attempt_span for m in _marks("Well then, I saw it.", "I saw it.")] == [(0, 0)] * 2
    assert {m.attempt_span for m in _marks("A. No, I was alone.", "")} == {(0, 0)}


def test_a_wrong_mark_is_shown_where_it_is_past_an_added_word():
    attempt = "I went home now? Then I slept."
    added, mark = _marks("I went home. Then I slept.", attempt)
    assert (added.kind, added.written) == ("added", "now")
    assert mark.note == "Question mark instead of a period"
    assert attempt[slice(*mark.attempt_span)] == mark.written == "?" and mark.expected == "."


def test_an_abbreviations_period_stands_for_the_sentences_but_not_for_a_question_mark():
    (m,) = _marks("We met at nine. Then we left.", "We met at nine a.m. Then we left.")
    assert (m.kind, m.written) == ("added", "a.m.")
    asked = _marks("Was it at nine? I forget.", "Was it at nine a.m. I forget.")
    assert [m.note for m in asked if m.kind == "punctuation"] == ["Missing question mark"]


def test_a_capital_inside_a_name_counts_even_where_the_student_began_a_sentence():
    assert [m.kind for m in _marks("He saw McDonald there.", "He saw. Mcdonald there.")] == [
        "capital"
    ]
    assert errors("He saw the man there.", "He saw. The man there.") == 0


def test_missing_words_are_counted_up_to_the_first_one_tried():
    missed = "able baker charlie delta echo foxtrot golf hotel india juliet"
    said = notes(f"{missed} doctor window opened it and left.", "docter windou opened it and left.")
    assert [n[:21] for n in said] == ["The first 10 words of"]


@pytest.mark.parametrize("band", [300, 30])
def test_long_takes_are_lined_up_as_short_ones_are(monkeypatch, band):
    """The banded search (long takes) against the full one: the same score, whatever was
    dropped, added, or moved at either end."""
    import importlib
    import random

    gm = importlib.import_module("steno_dictation.grading.grade")
    rnd = random.Random(31)
    vocab = "the a I he was it then and car red home gate yes no".split()
    pairs = []
    for n in range(60):
        key = [rnd.choice(vocab) for _ in range(rnd.randrange(1, 90))]
        attempt = [w for w in key if rnd.random() > 0.1]
        for _ in range(rnd.randrange(6)):
            attempt.insert(rnd.randrange(len(attempt) + 1), rnd.choice(vocab))
        attempt = attempt[rnd.randrange(3) :] or ["the"]
        half = [attempt, attempt[: len(attempt) // 2 + 1], [*vocab, *attempt]][n % 3]
        pairs.append(("Q. " + " ".join(key) + ".", " ".join(half)))
    full = [errors(k, a, WORDS) for k, a in pairs]
    monkeypatch.setattr(gm, "_FULL_CELLS", 0)
    monkeypatch.setattr(gm, "_BAND", band)
    assert [errors(k, a, WORDS) for k, a in pairs] == full


@pytest.mark.parametrize(
    "key, written",
    [
        ("It cost $5 then.", "It cost $ 5 then."),
        ("It was 10% of it.", "It was 10 % of it."),
        ("At 9 p.m. he left.", "At 9 p. m. he left."),
        ("He has a Ph.D. in it.", "He has a Ph. D. in it."),
    ],
)
def test_spacing_inside_a_word_is_never_an_error_whatever_the_rules(key, written):
    for k, a in ((key, written), (written, key)):
        analysis = analyze(k, a)
        assert {analysis.grade(r).errors for r in all_rules()} == {0}


@pytest.mark.parametrize(
    "said, label, exam, words",
    [
        ("Ready? Mr. Harris?", "", 1, 0),
        ("Ready. Mr. Harris, go ahead.", "", 1, 0),
        ("Ready. Mr. Harris.", "", 1, 0),
        ("Ready? Mr. Harris?", "MR. JONES: ", 1, 0),
        ("Ready? Mr. Harris?", "MR. HARRIS: ", 0, 0),
    ],
)
def test_a_name_said_just_before_its_label_isnt_taken_for_the_label(said, label, exam, words):
    """With the label left out, the spoken name stood in for it and counted as two words
    dropped."""
    key = f"THE COURT: {said}\nMR. HARRIS: The People call Ann Lee.\nTHE COURT: Very well."
    written = key.replace("MR. HARRIS: ", label)
    assert (errors(key, written, EXAM), errors(key, written, WORDS)) == (exam, words)


def test_a_label_without_its_colon_is_still_a_label():
    key = "THE COURT: Ready? Mr. Harris?\nMR. HARRIS: The People call Ann Lee."
    assert errors(key, key.replace("MR. HARRIS: ", "MR. HARRIS\n"), EXAM) == 0


@pytest.mark.parametrize("rules", [EXAM, WORDS])
def test_a_perfect_copy_has_no_errors_with_a_name_on_both_sides_of_its_label(rules):
    for key in (
        "Q. Ready? Mr. Harris?\nMR. HARRIS: Mr. Harris. No.\nMR. HARRIS: Thank you.",
        "A. A man was there. Mr. Harris.\nMR. HARRIS: Mr. Harris. I saw him.\nQ. Mr. Harris.",
    ):
        assert errors(key, key, rules) == 0


def test_a_speakers_name_in_small_letters_with_no_colon_is_still_the_label():
    key = "MR. HARRIS: I object.\nTHE COURT: Ready? Mr. Harris?\nMR. HARRIS: Yes, Your Honor."
    written = "Mr. Harris I object.\nThe Court Ready? Mr. Harris?\nMr. Harris Yes, Your Honor."
    assert errors(key, written, EXAM) == 0


@pytest.mark.parametrize("opening", ["The Court is in recess.", "The Court, I think, is right."])
def test_speech_that_opens_with_the_speakers_name_isnt_the_label_left_out(opening):
    key = f"MR. HARRIS: I object.\nTHE COURT: {opening}\nMR. HARRIS: Thank you."
    assert errors(key, key, EXAM) == 0
    left_out = key.replace("THE COURT: ", "")
    assert errors(key, left_out, EXAM) == 1
    assert errors(key, left_out, WORDS) == 0


# --- from the sweep before 0.19.0: what the fixes above had made worse --------------------------
@pytest.mark.parametrize("seconds", [":26", ""])
def test_margin_times_take_no_am_or_pm_that_was_dictated(seconds):
    key = (
        "Q. Where were you?\nA. I said that I\nam not going there at 9\na.m. that day.\n"
        "Q. Why is that?\nA. I was ill."
    )
    lines = key.split("\n")
    plain = "\n".join(f"10:{15 + n}{seconds} {ln}" for n, ln in enumerate(lines))
    halves = "\n".join(f"10:{15 + n}{seconds} AM {ln}" for n, ln in enumerate(lines))
    boxed = "\n".join(f"[10:{15 + n}{seconds} a.m.] {ln}" for n, ln in enumerate(lines))
    assert [errors(key, t, EXAM) for t in (plain, halves, boxed)] == [0, 0, 0]


@pytest.mark.parametrize("foot", [
    ["Smith Reporting   555-1234"],
    ["Smith Reporting   555-1234", "1 Main Street, Springfield 12345", "Job 4455"],
    ["Smith Reporting   555-1234", "1 Main Street, Springfield 12345", "Job 4455", "Page {}"],
])  # fmt: skip
def test_a_printed_foot_of_several_lines_goes_from_a_short_last_page_too(foot):
    said = [f"The witness walked past house {n} and saw nobody at all" for n in range(83)]
    pages = [said[:25], said[25:50], said[50:75], said[75:]]
    written = [ln for n, p in enumerate(pages, 1) for ln in [*p, *(f.format(n) for f in foot)]]
    assert errors("\n".join(said), "\n".join(written), WORDS) == 0


def test_a_caliber_can_be_written_without_its_point():
    for said in ("He had a .38 in his hand.", "It was a .38 Smith and Wesson.",
                 "I found .22 shell casings.", "The .45 bullets were mine."):  # fmt: skip
        number = said[said.index(".") + 1 :][:2]
        words = {"38": "thirty-eight", "22": "twenty-two", "45": "forty-five"}[number]
        for written in (number, words):
            assert errors(said, said.replace(f".{number}", written, 1), WORDS) == 0, said
    assert errors("It was .38 of an inch.", "It was point three eight of an inch.", WORDS) == 0
    assert errors("The level was .08 then.", "The level was 8 then.", WORDS) == 1


def test_a_possessive_isnt_john_is():
    for key, written in (("I saw the witness's car.", "I saw the witness is car."),
                         ("That is John's book.", "That is John is book.")):  # fmt: skip
        assert errors(key, written, WORDS) == 2 == errors(key, written, PRESETS["balanced"])
    for key, written in (("John's here now.", "John is here now."),
                         ("The officer's been told.", "The officer has been told."),
                         ("John is late again.", "John's late again.")):  # fmt: skip
        assert errors(key, written, WORDS) == 0


def test_a_long_stretch_of_numbers_is_graded_in_seconds():
    import random
    import time

    rnd = random.Random(1)
    words = "one two three twenty hundred thousand and a five point oh million half third".split()
    key, written = ([rnd.choice(words) for _ in range(240)] for _ in range(2))
    began = time.perf_counter()
    errors(" ".join(key), " ".join(written), WORDS)
    assert time.perf_counter() - began < 8


def test_tags_that_swap_names_swap_once_even_after_a_failed_save(tmp_path, monkeypatch):
    """Saved again, the results done the first time were swapped back."""
    g = grade("Where were you?", "Where were you?", EXAM)
    for n, tag in enumerate(("Serious", "Serious", "Not serious")):
        history.save(g, "x", history.Recording(title=f"r{n}"), tags=[tag], root=tmp_path)

    def tags():
        return {a.recording.title: list(a.tags) for a in history.attempts(tmp_path)}

    before, names, real, calls = tags(), history.tag_names(tmp_path), history.update, []

    def update(*a, **k):
        calls.append(a)
        if len(calls) == 2:
            raise PermissionError(13, "in use")
        return real(*a, **k)

    monkeypatch.setattr(history, "update", update)
    swap = {"Serious": "Not serious", "Not serious": "Serious"}
    with pytest.raises(PermissionError):
        history.rename_tags(swap, tmp_path)
    assert tags() == before and history.tag_names(tmp_path) == names
    history.rename_tags(swap, tmp_path)
    assert tags() == {"r0": ["Not serious"], "r1": ["Not serious"], "r2": ["Serious"]}
