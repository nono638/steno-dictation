"""Grading against the examples in the exam guidelines (Arkansas "What is an Error?", adapted
from NCRA/NVRA; California CRR). See docs/findings/2026-11-01-grading-rules.md."""

import time

import pytest

from steno_dictation.grading import PRESETS, Grade, Rules, grade
from steno_dictation.grading.tokens import clean, number_values, tokenize

EXAM = PRESETS["exam"]
WORDS = PRESETS["words"]


def errors(key, attempt, rules=EXAM):
    return grade(key, attempt, rules).errors


def kinds(key, attempt, rules=EXAM):
    return [m.kind for m in grade(key, attempt, rules).marks if m.counted]


@pytest.mark.parametrize(
    ("key", "attempt", "n"),
    [
        # 1a: each wrong word; a substitution is 1 error, not 2
        ("I didn't see the car until we hit.", "I didn't notice any vehicle until we hit.", 3),
        ("Let me check the dates.", "Let me check the date.", 1),  # 1b plural
        ("In other words, you acted as a clerk.", "In other words, you act as a clerk.", 1),
        ("I drove and he slept.", "I drove. He slept.", 1),  # 2: omitted word
        ("Yes.", "Yes, sir.", 1),  # 3: added word
        ("Then when he started", "When he then started", 1),  # 4: transposition
        ("Before I went to Chicago, I went home.", "I went home before I went to Chicago.", 3),
        ("The doctor is not my doctor.", "The docter is not my docter.", 2),  # 5
        ("It would come in time.", "It would come come in time.", 1),
        ("Mr. Smith followed me home.", "Mr. Jones followed me home.", 1),  # 6
        (
            "The meeting begins at 9 a.m. in Room 101.",
            "The meeting begins at 9 am in Room 101.",
            1,
        ),  # 7: period
        ("Q. What is your name?", "Q. What is your name.", 1),  # 9: question mark
        ("I don't know.", "I do not know.", 1),  # 10: contraction as two words
        ("Q. Do you mean now?\nA. Yes.", "Q. Do you mean now?\nYes.", 1),  # 11: omitted A
        ("Cleveland, Ohio", "cleveland, Ohio", 1),  # 12: capital
        ("I didn't see the ball.", "I didnt see the ball.", 1),  # 13: apostrophe
        # not errors
        ("It was May 1.", "It was May 1st.", 0),
        ("on cross-examination", "on cross examination", 0),  # missing hyphen
        ('He said "stop" twice.', "He said stop twice.", 0),  # quotation marks
        ("Three things: a, b; c.", "Three things, a, b, c.", 0),  # colon, semicolon
        ("Ms. Lee spoke.", "Mrs. Lee spoke.", 0),
        ("Yes,  sir.\n\nNo.", "Yes, sir. No.", 0),  # spacing and line breaks
    ],
)
def test_exam_examples(key, attempt, n):
    assert errors(key, attempt) == n, grade(key, attempt).marks


def test_comma_only_when_asked():
    key, attempt = "It was September 20, 1993.", "It was September 20 1993."
    assert errors(key, attempt) == 0
    assert errors(key, attempt, Rules(punctuation="all")) == 1


def test_words_only_ignores_case_punctuation_contractions_speakers():
    key = "Q. Did you see him?\nA. I don't know, sir."
    attempt = "did you see him\ni do not know sir"
    assert errors(key, attempt, WORDS) == 0
    assert errors(key, attempt) > 0


def test_contractions_either_way():
    loose = Rules(contractions=False)
    assert errors("I can't go.", "I cannot go.", loose) == 0
    assert errors("I can't go.", "I can not go.", loose) == 0
    assert errors("He's here.", "He is here.", loose) == 0
    assert kinds("I can't go.", "I cannot go.") == ["contraction"]


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("He was 25 years old.", "He was twenty-five years old."),
        ("It cost $5.", "It cost five dollars."),
        ("At 9:30 we left.", "At nine thirty we left."),
        ("Born in 1985.", "Born in nineteen eighty-five."),
        ("About 1,200 people.", "About one thousand two hundred people."),
        ("The 3rd time.", "The third time."),
        ("At 4 o'clock.", "At four o'clock."),
    ],
)
def test_numbers_either_way(key, attempt):
    assert errors(key, attempt) == 0
    assert kinds(key, attempt, Rules(numbers=True)) == ["number"]


def test_wrong_number_is_an_error():
    assert errors("He was 25 years old.", "He was 26 years old.") == 1


def test_joined_or_split_word_is_one_error():
    """Unlike a hyphen (test_a_hyphen_joined_or_added_is_not_an_error), a joined space counts."""
    assert kinds("I go every day.", "I go everyday.") == ["split"]


def test_speaker_label_is_one_error():
    key = "THE COURT: Sustained.\nQ. Go on."
    assert kinds(key, "Sustained.\nQ. Go on.") == ["speaker"]
    assert errors(key, "Sustained.\nGo on.", Rules(speakers=False)) == 0


def test_cat_line_numbers_are_stripped():
    attempt = "1  Q. Where were you?\n2  A. At home.\n3  Q. Alone?\n4  A. Yes."
    key = "Q. Where were you?\nA. At home.\nQ. Alone?\nA. Yes."
    g = grade(key, attempt)
    assert g.errors == 0
    assert any("Line numbers" in n for n in g.notes)


def test_all_capitals_skips_capitalization():
    key = "The witness went to Cleveland on Monday and saw the doctor there."
    g = grade(key, key.upper())
    assert g.errors == 0
    assert any("capitals" in n for n in g.notes)


def test_arkansas_grading_example_with_words_only():
    """The worked example: 21 errors marked by hand (words only: the guide's example ignores
    the punctuation it changed)."""
    key = (
        "The second common mistake is usually one of selection. One can see a harried "
        "clerical person rushing to send out two overnight parcels. The contents are well "
        "marked. Yet the parcels are somehow switched. Although the worker no doubt knew "
        "where each package was to go, a selection error transpired."
    )
    attempt = (
        "The next common mistake is usually one of select. Once can be a harried clerical "
        "person running out to send two overnight parcels. The parcels and the contents "
        "are well marked, yet the contents are well marked, yet the contents are somehow "
        "switched. A selection error transpired, although the worker no doubt knew where "
        "each pckge was to go."
    )
    assert errors(key, attempt, WORDS) == 21


def test_accuracy_and_pass():
    key = " ".join(["word"] * 100)
    attempt = " ".join(["word"] * 95)
    g = grade(key, attempt, WORDS)
    assert g.errors == 5 and g.allowed == 5 and g.passed
    assert g.accuracy == pytest.approx(95.0)
    g2 = grade(key, " ".join(["word"] * 94), WORDS)
    assert not g2.passed


def test_recording_word_count_is_the_basis():
    g = grade("one two three four", "one two three", WORDS, words=10)
    assert g.words == 10 and g.words_basis == "recording"
    assert g.accuracy == pytest.approx(90.0)


def test_marks_point_into_the_texts():
    g = grade("I saw the red car.", "I saw a red car.")
    (m,) = [m for m in g.marks if m.counted]
    assert g.attempt[slice(*m.attempt_span)] == "a"
    assert g.key[slice(*m.key_span)] == "the"
    assert m.n == 1


def test_missing_designation_is_marked_at_its_line():
    g = grade("Q. Where?\nA. Home.", "Q. Where?\nHome.")
    (m,) = [m for m in g.marks if m.counted]
    assert m.kind == "speaker" and g.attempt[m.attempt_span[0] :].startswith("Home")


def test_round_trip():
    g = grade("I saw the red car.", "I saw a red car.")
    g2 = Grade.from_dict(g.to_dict())
    assert g2.errors == g.errors and g2.marks[0].expected == "the"


def test_numbers_parse():
    assert {n.value for n in number_values(["nineteen", "eighty", "five"])} >= {"1985"}
    assert {n.value for n in number_values(["one", "hundred", "and", "five"])} == {"105"}
    assert number_values(["the"]) == set()


def test_tokens_keep_abbreviation_periods():
    toks = tokenize(clean("Mr. Smith arrived at 9 a.m. today.")[0])
    assert [t.text for t in toks] == ["Mr.", "Smith", "arrived", "at", "9", "a.m.", "today"]
    assert toks[0].after == "" and toks[-1].after == "."


def test_a_long_transcript_grades_quickly():
    words = (
        "the witness said that he saw the defendant near the store on the night of the "
        "fire and then he went home"
    ).split()
    key = " ".join(words * 120)  # about 2,600 words
    attempt_words = list(words * 120)
    for i in range(0, len(attempt_words), 37):
        attempt_words[i] = "xyz"
    t0 = time.perf_counter()
    g = grade(key, " ".join(attempt_words), WORDS)
    assert time.perf_counter() - t0 < 5
    assert g.errors == len(range(0, len(attempt_words), 37))


def test_history_saves_and_lists(tmp_path):
    from datetime import datetime, timedelta

    from steno_dictation.grading import history, view

    rec = history.Recording("200wpm Q&A 2-voice Fire", job="j", wpm=200, category="qa",
                            words=8)  # fmt: skip
    t0 = datetime(2026, 11, 1, 9, 0)
    for n, attempt in enumerate(["I saw the red car.", "I saw a red car."]):
        g = grade("I saw the red car.", attempt, words=rec.words)
        history.save(g, attempt, rec, view.html_page(g, rec.title), t0 + timedelta(days=n),
                     root=tmp_path)  # fmt: skip
    rows = history.attempts(tmp_path)
    assert [a.errors for a in rows] == [0, 1]
    assert rows[1].recording.speed == "200 WPM" and rows[1].recording.kind == "Q&A"
    assert rows[1].graded_view.exists()
    assert (rows[1].folder / history.TRANSCRIPT).read_text(encoding="utf-8") == \
        "I saw a red car."  # fmt: skip
    assert history.load(rows[1].folder).marks[0].expected == "the"


def test_windows_1252_text_transcripts(tmp_path):
    from steno_dictation.grading.files import read_transcript

    (tmp_path / "t.txt").write_bytes("Q. Caf\xe9?".encode("cp1252"))
    assert read_transcript(tmp_path / "t.txt") == "Q. Café?"


def test_one_character_text_transcript(tmp_path):
    from steno_dictation.grading.files import read_transcript

    (tmp_path / "t.txt").write_bytes(b"A")
    assert read_transcript(tmp_path / "t.txt") == "A"


def test_rtf_transcripts(tmp_path):
    from steno_dictation.grading.files import read_transcript

    (tmp_path / "t.rtf").write_text(r"{\rtf1\ansi Q.\tab Where?\par A.\tab Home.\par}",
                                    encoding="utf-8")  # fmt: skip
    assert read_transcript(tmp_path / "t.rtf").split("\n")[:2] == ["Q.\tWhere?", "A.\tHome."]


def test_word_transcripts(tmp_path):
    import docx

    from steno_dictation.grading.files import read_transcript

    d = docx.Document()
    d.add_paragraph("Q. Where?")
    p = d.add_paragraph("A. ")
    p.add_run("Home").bold = True  # a formatted run: its formatting isn't text
    p.add_run(".")
    d.save(tmp_path / "t.docx")
    assert read_transcript(tmp_path / "t.docx") == "Q. Where?\nA. Home."


def test_other_file_types_are_refused_with_what_to_do(tmp_path):
    from steno_dictation.errors import UserError
    from steno_dictation.grading.files import read_transcript

    (tmp_path / "t.odt").write_bytes(b"PK")
    with pytest.raises(UserError, match=r"Save the transcript as a text \(\.txt\), RTF"):
        read_transcript(tmp_path / "t.odt")


def test_text_report_lists_errors():
    from steno_dictation.grading import view

    out = view.text(grade("I saw the red car.", "I saw a red car."), "demo")
    assert "1." in out and "for “the”" in out and "%" in out


def _saved(tmp_path, n=2):
    from datetime import datetime, timedelta

    from steno_dictation.grading import history

    rec = history.Recording("key from elsewhere")
    for i in range(n):
        g = grade("I saw the red car.", "I saw a red car.")
        history.save(g, "I saw a red car.", rec, "", datetime(2026, 11, 1) + timedelta(hours=i),
                     root=tmp_path, tags=["Serious"] if i == 0 else ())  # fmt: skip
    return history.attempts(tmp_path)


def test_editing_a_result_keeps_the_score(tmp_path):
    from steno_dictation.grading import history

    a = _saved(tmp_path, 1)[0]
    assert a.tags == ("Serious",) and a.feeling is None and not a.discarded
    b = history.update(a.folder, tags=["Not serious", " "], feeling=14, note="tired",
                       discarded=True, wpm=180, category="literary")  # fmt: skip
    assert b.tags == ("Not serious",) and b.feeling == 10 and b.note == "tired"
    assert b.discarded and b.recording.speed == "180 WPM" and b.recording.kind == "Literary"
    assert (b.errors, b.accuracy) == (a.errors, a.accuracy)
    c = history.attempts(tmp_path)[0]
    assert c == b
    assert history.update(a.folder, feeling=None).feeling is None
    assert history.update(a.folder).tags == ("Not serious",)  # nothing given: unchanged


def test_tags_are_managed(tmp_path):
    from steno_dictation.grading import history

    _saved(tmp_path)
    assert history.tag_names(tmp_path) == ["Serious", "Not serious"]
    history.save_tag_names(["Serious", "Not serious", "Timed test"], tmp_path)
    history.rename_tag("Serious", "Real try", tmp_path)
    assert history.tag_names(tmp_path) == ["Real try", "Not serious", "Timed test"]
    assert [a.tags for a in history.attempts(tmp_path)] == [("Real try",), ()]
    assert history.remove_tag("Real try", tmp_path) == 1
    assert history.tag_names(tmp_path) == ["Not serious", "Timed test"]
    assert all(not a.tags for a in history.attempts(tmp_path))


def test_export_csv(tmp_path):
    import csv

    from steno_dictation.grading import history

    rows = _saved(tmp_path)
    out = tmp_path / "results.csv"
    history.export_csv(rows, out)
    data = list(csv.DictReader(out.open(encoding="utf-8-sig")))
    assert len(data) == 2 and data[0]["Tags"] == "Serious"
    assert data[0]["Errors with the rules the student chose"] == "1"
    assert list(data[0]) == list(history.CSV_COLUMNS)


def _tiny_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with a text layer (Helvetica), built by hand: no PDF library needed."""
    shown = "".join(f"({t}) Tj 0 -14 Td " for t in lines)
    stream = f"BT /F1 12 Tf 72 720 Td {shown}ET".encode() if lines else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n" % (len(objects) + 1, xref)
    return bytes(out + b"%%EOF\n")


def test_pdf_transcripts_are_read_and_scans_refused(tmp_path):
    from steno_dictation.errors import UserError
    from steno_dictation.grading.files import read_transcript

    (tmp_path / "t.pdf").write_bytes(_tiny_pdf(["Q. Where were you?", "A. At home."]))
    text = read_transcript(tmp_path / "t.pdf")
    assert "Q. Where were you?" in text and "A. At home." in text
    assert grade("Q. Where were you?\nA. At home.", text).errors == 0
    (tmp_path / "scan.pdf").write_bytes(_tiny_pdf([]))  # a page with no text layer
    with pytest.raises(UserError, match="no text"):
        read_transcript(tmp_path / "scan.pdf")


def test_transcript_files_too_big_are_refused(tmp_path, monkeypatch):
    from steno_dictation.errors import UserError
    from steno_dictation.grading import files

    monkeypatch.setattr(files, "MAX_BYTES", 10)
    (tmp_path / "t.txt").write_text("Q. A transcript longer than ten bytes.", encoding="utf-8")
    with pytest.raises(UserError, match="too big"):
        files.read_transcript(tmp_path / "t.txt")


def test_utf8_transcripts_keep_their_characters(tmp_path):
    from steno_dictation.grading.files import read_transcript

    (tmp_path / "t.txt").write_bytes("﻿A. Señor Núñez said “no.”".encode())
    assert read_transcript(tmp_path / "t.txt") == "A. Señor Núñez said “no.”"


def test_graded_view_marks_each_kind_of_error():
    from steno_dictation.grading import view

    key = "Q. Did you see the red car?\nA. I don't know.\nTHE COURT: Go on."
    attempt = "Did you see red the truck\nA. I do not know, sir.\nGo on."
    g = grade(key, attempt, Rules(contractions=False))
    out = view.text(g, "demo")
    assert out.startswith("Graded: demo\n")
    assert "1. line 1    Missing speaker “Q”" in out
    assert "“red” is out of order" in out
    assert "Wrong word: “truck” for “car”" in out
    assert "Missing question mark" in out and "line 2    Missing period" in out
    assert "do not" not in out  # a contraction either way isn't an error with these rules
    page = view.html_page(g, "demo <b>")
    assert "<title>demo &lt;b&gt;</title>" in page  # titles are escaped
    assert "[Q]</span><sup" in page  # something missing: the key's text in brackets
    assert "underline'>truck</span><span style='color:#1b7f3b'>[car]</span>" in page
    assert "underline'>red</span><sup" in page  # out of order: no bracketed fix
    assert "underline dotted'>do not</span>" in page  # not counted: dotted, unnumbered
    assert page.count("<tr>") == g.errors == 6


def test_graded_view_added_dropped_and_speakers():
    from steno_dictation.grading import view

    g = grade("I drove and he slept.", "I drove he slept, sir.")
    assert [(m.kind, m.label) for m in g.marks if m.counted][:1] == [("dropped", "Dropped word")]
    out = view.text(g)
    assert out.startswith("Graded transcript\n")
    assert "Dropped “and”" in out and "Added “sir”" in out
    page = view.html_page(g, colors={"error": "#ff0000"})
    assert "color:#ff0000; text-decoration: line-through'>sir</span>" in page
    assert "<span style='color:#1b7f3b'>[and]</span>" in page
    assert "Added speaker “A”" in view.text(grade("Yes.", "A. Yes."))
    assert "Missing speaker “A”" in view.text(grade("Q. Go?\nA. Yes.", "Q. Go?\nYes."))


def test_graded_view_for_a_perfect_transcript():
    from datetime import datetime

    from steno_dictation.grading import view

    g = grade("I saw it.", "I saw it.")
    page = view.html_page(g, "demo", when=datetime(2026, 11, 1, 14, 5))
    assert "<h3>No errors.</h3>" in page and "November 01, 2026 02:05 PM" in page
    assert "100.0%, passed: 0 errors" in page and "Errors by kind" not in page
    bare = view.html_page(g, "demo", header=False)
    assert "<h2" not in bare and "100.0%" not in bare and "No errors." in bare


@pytest.mark.parametrize(
    ("words", "values"),
    [
        ([], set()),
        (["5", "dollars"], {("5", False, "$")}),
        (["5", "percent"], {("5", False, "%")}),
        (["fifty", "percent"], {("50", False, "%")}),
        (["50%"], {("50", False, "%")}),
        (["$5", "dollars"], set()),  # the unit twice
        (["dollars"], set()),
        (["twelve", "o'clock"], {("12:00", False, "")}),
        (["thirteen", "o'clock"], set()),
        (["first"], {("1", True, "")}),
        (["twenty", "first"], {("21", True, "")}),
        (["nine", "oh", "five"], {("9:05", False, ""), ("905", False, "")}),
        (["nineteen", "oh", "five"], {("1905", False, "")}),
        (["twenty", "twenty"], {("2020", False, "")}),
        (["hundred"], {("100", False, "")}),
        (["one", "hundred", "and", "five", "thousand"], {("105000", False, "")}),
        (["five", "and"], set()),
        (["zero", "five"], set()),
        (["five", "six"], set()),
        (["one", "hundred", "hundred"], set()),
        (["hundred", "thousand"], {("100000", False, "")}),  # "a hundred thousand"
        (["two", "hundred", "three", "hundred"], set()),
        (["oh", "five"], set()),
    ],
)
def test_number_words_edge_cases(words, values):
    assert {(n.value, n.ordinal, n.unit) for n in number_values(words)} == values


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("Born in 1905.", "Born in nineteen oh five."),
        ("It went up 5%.", "It went up five percent."),
        ("It cost 5 dollars.", "It cost $5."),
        ("The 21st time.", "The twenty-first time."),
        ("At 12:00 we ate.", "At twelve o'clock we ate."),
    ],
)
def test_more_numbers_either_way(key, attempt):
    assert errors(key, attempt) == 0
    assert kinds(key, attempt, Rules(numbers=True)) == ["number"]


def test_wrong_question_mark_notes():
    def notes(key, attempt):
        return [m.note for m in grade(key, attempt).marks if m.counted]

    assert notes("He went home.", "He went home?") == ["Question mark instead of a period"]
    assert notes("He went home?", "He went home.") == ["Period instead of a question mark"]
    assert notes("He went home", "He went home?") == ["Added question mark"]
    assert notes("Then he left", "Then he left.") == []  # an added period isn't an error


def test_a_misspelling_and_drops_in_one_gap():
    assert kinds("I saw the big red car.", "I saw thee car.") == ["misspelled", "dropped",
                                                                 "dropped"]  # fmt: skip


def test_empty_transcript_is_noted():
    g = grade("I saw it.", "")
    assert g.errors == 3 and g.accuracy == 0.0 and not g.passed
    assert g.notes == ["The transcript is empty."]


def test_a_long_stretch_with_nothing_in_common_is_paired_word_by_word():
    from itertools import product

    pairs = ["".join(p) for p in product("bcdfghjklm", repeat=3)]
    key = " ".join(pairs[:260])
    attempt = " ".join(f"{w}x" for w in pairs[:250])  # every word different
    t0 = time.perf_counter()
    g = grade(key, attempt, WORDS)
    assert time.perf_counter() - t0 < 5
    assert g.errors == 260
    assert sum(m.kind == "dropped" for m in g.marks) == 10
    assert any("More than half" in n for n in g.notes)


def test_recordings_from_key_files_and_takes(tmp_path):
    import json

    from steno_dictation.grading import history

    r = history.Recording.from_key_file(tmp_path / "225wpm Q&A Fire answer key.txt")
    assert r.title == "225wpm Q&A Fire" and r.speed == "" and r.kind == "" and not r.folder
    assert history.Recording("x", wpm=180, method="actual").speed == "180 WPM actual words"

    folder = tmp_path / "jobs" / "j" / "recordings" / "r1"
    (folder / "details").mkdir(parents=True)
    (folder / "r1.wav").write_bytes(b"")
    (folder / "script.txt").write_text("THE COURT: Members of the jury, listen.\n",
                                       encoding="utf-8")  # fmt: skip
    (folder / "details" / "result.json").write_text(json.dumps(
        {"target_wpm": 200, "nominal_wpm": 200, "method": "syllabic", "words": 20,
         "duration_s": 6}), encoding="utf-8")  # fmt: skip
    r = history.Recording.from_take(folder)
    assert (r.title, r.job, r.wpm, r.category, r.kind) == ("r1", "j", 200, "jury_charge",
                                                           "Jury Charge")  # fmt: skip
    assert r.minutes == 0.1 and r.words == 20 and r.folder == str(folder)


def test_unreadable_attempts_are_skipped_and_logged(tmp_path, caplog):
    from steno_dictation.grading import history

    a = _saved(tmp_path, 1)[0]
    assert a.transcript.read_text(encoding="utf-8") == "I saw a red car."
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / history.GRADE_FILE).write_text("{not json", encoding="utf-8")
    (tmp_path / "half").mkdir()
    (tmp_path / "half" / history.GRADE_FILE).write_text('{"when": "2026-11-01"}',
                                                        encoding="utf-8")  # fmt: skip
    (tmp_path / "empty").mkdir()
    assert [x.folder for x in history.attempts(tmp_path)] == [a.folder]
    assert "can't be read: broken" in caplog.text and "can't be read: half" in caplog.text
    assert "empty" not in caplog.text  # no grade in it: not an attempt, nothing lost
    assert history.attempts(tmp_path / "nothing here") == []


@pytest.mark.parametrize(("given", "kept"), [("very", None), ("3", 3), ("", None)])
def test_how_they_felt_is_kept_only_as_a_number(tmp_path, given, kept):
    from steno_dictation.grading import history

    a = _saved(tmp_path, 1)[0]
    assert history.update(a.folder, feeling=given).feeling == kept


def test_renaming_a_tag_to_nothing_or_itself_changes_nothing(tmp_path):
    from steno_dictation.grading import history

    _saved(tmp_path, 1)
    history.rename_tag("Serious", "  ", tmp_path)
    history.rename_tag("Serious", "Serious", tmp_path)
    assert history.attempts(tmp_path)[0].tags == ("Serious",)
    assert history.tag_names(tmp_path) == ["Serious", "Not serious"]


def test_renaming_a_tag_not_in_the_list_adds_the_new_name(tmp_path):
    from steno_dictation.grading import history

    history.rename_tag("Missing", "New tag", tmp_path)
    assert history.tag_names(tmp_path) == ["Serious", "Not serious", "New tag"]


@pytest.mark.parametrize("saved", ['{"tags": "Serious"}', "[1, 2]", "{not json"])
def test_a_damaged_tag_list_gives_the_usual_tags(tmp_path, saved):
    from steno_dictation.grading import history

    (tmp_path / history.TAGS_FILE).write_text(saved, encoding="utf-8")
    assert history.tag_names(tmp_path) == ["Serious", "Not serious"]


def test_score_arithmetic_pass_mark_and_error_counts():
    from steno_dictation.grading.grade import Grade, Mark

    def mark(kind, counted=True):
        return Mark(kind, counted, "x", "y", (0, 1), (0, 1))

    marks = [mark("dropped"), mark("wrong"), mark("wrong"), mark("capital", counted=False)]
    g = Grade("k", "a", Rules(), marks, words=990, words_basis="recording")
    assert g.errors == 3 and list(g.by_kind().items()) == [("wrong", 2), ("dropped", 1)]
    assert g.allowed == 49  # 5% of 990 is 49.5: whole errors only, rounded down
    assert Grade("k", "a", Rules(), [], 1000, "recording").allowed == 50  # the help's example
    assert Grade("k", "a", Rules(pass_percent=97.5), [], 1000, "recording").allowed == 25
    # 2.8% of 1,000 words is 28 errors allowed, though 100 - 97.2 isn't exact in floating point
    assert Grade("k", "a", Rules(pass_percent=97.2), [], 1000, "recording").allowed == 28
    assert g.passed and g.accuracy == pytest.approx(100 * (1 - 3 / 990))
    assert not Grade("k", "a", Rules(), [mark("wrong")] * 50, 990, "recording").passed
    assert Grade("k", "a", Rules(), [], 1, "recording").passed  # one word, written right
    empty = Grade("", "", Rules(), [], 0, "key")
    assert not empty.passed and empty.accuracy == 0.0


# --- added from the 2026-11 mutation triage: behavior the tests above didn't pin ------------
def test_rules_describe_every_setting_and_survive_a_round_trip():
    assert EXAM.describe() == (
        "Certification exam: periods and question marks, capitals, contractions must match, "
        "numbers either way, Q/A and speakers, joined or split words count"
    )
    assert WORDS.describe() == (
        "Most lenient: no punctuation, no capitals, contractions either way, numbers either way, "
        "no Q/A or speakers, joined or split words either way"
    )
    strict = Rules(punctuation="all", numbers=True, pass_percent=97.5)
    assert strict.describe() == (
        "My rules: periods, question marks, and commas, capitals, contractions must match, "
        "numbers must match, Q/A and speakers, joined or split words count"
    )
    assert Rules.from_dict(strict.to_dict()) == strict and strict.preset == "custom"
    assert Rules.from_dict(None) == EXAM and Rules.from_dict({"bogus": 1}) == EXAM
    g = Grade.from_dict(grade("I saw it.", "I saw it", strict).to_dict())
    assert g.rules == strict and g.allowed == 0


def test_a_transcript_exactly_at_the_size_limit_is_read(tmp_path, monkeypatch):
    from steno_dictation.grading import files

    monkeypatch.setattr(files, "MAX_BYTES", 10)
    (tmp_path / "t.txt").write_bytes(b"Q. Where?!")  # 10 bytes
    assert files.read_transcript(tmp_path / "t.txt") == "Q. Where?!"


def test_score_line_words_and_plurals():
    from steno_dictation.grading import view

    one = grade("I saw the red car.", "I saw a red car.")
    assert view.score_line(one) == "80.0%, not passed yet: 1 error (0 allowed at 95%) in 5 words"
    two = grade("I saw the red car.", "I saw a red bar.", words=1000)
    assert view.score_line(two) == (
        "99.8%, passed: 2 errors (50 allowed at 95%) in 1,000 words dictated"
    )
    out = view.text(two)
    assert "Errors by kind: wrong word 2" in out
    assert "Errors by kind" not in view.text(grade("I saw it.", "I saw it."))


def test_text_report_descriptions_and_line_numbers():
    from steno_dictation.grading import view

    out = view.text(grade("At 9 a.m. Cleveland called.", "At 9 am cleveland called."))
    assert "Period in an abbreviation: “am” for “a.m.”" in out
    assert "Capital letter: “cleveland” for “Cleveland”" in out
    # line numbers count from the top of the file (a blank first line too), and a mark that
    # spans a line break is listed at the line where it starts
    g = grade("Q. Where were you?\nA. I don't know. At home.",
              "\nQ. Where were you?\nA. I do\nnot know. At hime.")  # fmt: skip
    out = view.text(g)
    assert "line 3    Contraction: “do not” for “don't”" in out
    assert "line 4    Misspelled: “hime” for “home”" in out


def test_graded_view_marks_in_place():
    from steno_dictation.grading import view

    page = view.html_page(grade("He went home?", "He went hom."))
    marked = page.split('padding: 10px">', 1)[1].split("</div>", 1)[0]
    assert marked == (
        "He went <span style='color:#c62828; text-decoration: underline'>hom</span>"
        "<span style='color:#1b7f3b'>[home]</span><sup style='color:#c62828'>1</sup>"
        "<span style='color:#c62828; text-decoration: underline'>.</span>"
        "<span style='color:#1b7f3b'>[?]</span><sup style='color:#c62828'>2</sup>"
    )
    assert 'color:#c62828"><b>' in page  # the score in the "not passed" color
    dropped = view.html_page(grade("I drove and he slept.", "I drove he slept."))
    assert "drove<span style='color:#1b7f3b'>[and]</span><sup" in dropped
    assert "underline'></span>" not in dropped  # nothing written: no empty underline
    perfect = view.html_page(grade("I saw it.", "I saw it."))
    assert 'color:#1b7f3b"><b>100.0%, passed' in perfect


def _take(job, name, wpm, duration_s):
    import json

    folder = job / "recordings" / name
    (folder / "details").mkdir(parents=True)
    (folder / f"{name}.wav").write_bytes(b"")
    (folder / "details" / "result.json").write_text(json.dumps(
        {"target_wpm": wpm, "method": "actual", "words": 100, "duration_s": duration_s}),
        encoding="utf-8")  # fmt: skip
    return folder


def test_recording_from_take_reads_its_own_result(tmp_path):
    from steno_dictation.grading import history

    job = tmp_path / "jobs" / "j"
    first, second = _take(job, "r1", 180, 605), _take(job, "r2", 225, 90)
    r1, r2 = history.Recording.from_take(first), history.Recording.from_take(second)
    assert (r1.wpm, r1.minutes, r1.speed) == (180, 10.1, "180 WPM actual words")
    assert (r2.wpm, r2.minutes) == (225, 1.5)


def test_saved_attempts_keep_their_numbers_and_unique_folders(tmp_path):
    from datetime import datetime

    from steno_dictation.grading import history

    rec = history.Recording("Fire")
    when = datetime(2026, 11, 1, 9, 0)
    g = grade("I saw the red car.", "I saw a red car.", Rules(pass_percent=90))
    saved = [history.save(g, "x", rec, when=when, root=tmp_path) for _ in range(3)]
    assert [a.folder.name for a in saved] == [
        "2026-11-01 090000 Fire",
        "2026-11-01 090000 Fire (2)",
        "2026-11-01 090000 Fire (3)",
    ]
    a = history.attempts(tmp_path)[0]
    assert a.by_kind == {"wrong": 1} and a.pass_percent == 90.0 and a.preset == "exam"
    assert history.update(a.folder, feeling=0).feeling == 1  # how they felt: 1 to 10
    assert history.update(a.folder, feeling="10").feeling == 10
    b = history.update(a.folder, method="actual", wpm=200, category="qa")
    assert b.recording.speed == "200 WPM actual words" and b.recording.kind == "Q&A"
    c = history.update(a.folder, method="", wpm=0, category="")
    assert c.recording.method == "syllabic" and c.recording.speed == "" and not c.recording.kind


def test_attempts_list_skips_bad_folders_and_reads_old_files(tmp_path):
    import json

    from steno_dictation.grading import history

    (tmp_path / "0 broken").mkdir()
    (tmp_path / "0 broken" / history.GRADE_FILE).write_text("{", encoding="utf-8")
    (tmp_path / "0 empty").mkdir()
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / history.GRADE_FILE).write_text(json.dumps(
        {"when": "2026-10-01T09:00:00", "recording": {"title": "Old"}, "errors": 2,
         "words": 100, "accuracy": 98, "passed": True}), encoding="utf-8")  # fmt: skip
    (a,) = history.attempts(tmp_path)
    assert (a.errors, a.pass_percent, a.by_kind, a.preset, a.tags) == (2, 95.0, {}, "custom",
                                                                       ())  # fmt: skip


def test_tags_change_only_the_named_tag(tmp_path):
    from steno_dictation.grading import history

    a = _saved(tmp_path, 1)[0]
    history.update(a.folder, tags=["Alpha", "Serious", "Timed"])
    history.rename_tag("Serious", "Real try", tmp_path)
    assert history.attempts(tmp_path)[0].tags == ("Alpha", "Real try", "Timed")
    assert history.remove_tag("Real try", tmp_path) == 1
    assert history.attempts(tmp_path)[0].tags == ("Alpha", "Timed")


def test_export_csv_yes_no_columns(tmp_path):
    import csv
    from datetime import datetime

    from steno_dictation.grading import history

    rec = history.Recording("Fire")
    history.save(grade("I saw it.", "I saw it."), "I saw it.", rec, when=datetime(2026, 11, 2),
                 root=tmp_path)  # fmt: skip
    failed = _saved(tmp_path, 1)[0]
    history.update(failed.folder, feeling=7, discarded=True)
    out = tmp_path / "results.csv"
    history.export_csv(history.attempts(tmp_path), out)
    rows = list(csv.DictReader(out.open(encoding="utf-8-sig")))
    got = [(r["Passed with the rules the student chose"], r["How the student felt (1 to 10)"],
            r["Discarded by the student (left out of their progress)"]) for r in rows]  # fmt: skip
    assert got == [("no", "7", "yes"), ("yes", "", "no")]


def test_delete_refuses_anything_but_a_saved_attempt(tmp_path):
    from steno_dictation.grading import history

    root = tmp_path / "practice"
    a = _saved(root, 1)[0]
    elsewhere = [tmp_path / "a" / "x", tmp_path / "z" / "x", root / "sub" / "x", root / "plain"]
    for folder in elsewhere:
        folder.mkdir(parents=True)
        if folder.name == "x":
            (folder / history.GRADE_FILE).write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError):
            history.delete(folder, root=root)
        assert folder.exists()
    history.delete(a.folder, root=root)
    assert not a.folder.exists()


def test_line_numbers_are_stripped_only_from_a_numbered_transcript():
    plain = "The hearing began at noon.\nNobody spoke.\nThen it began."
    assert clean(plain) == (plain, False)
    lines = ["The hearing began.", "25 people were there.", "Nobody spoke.", "3 sat in front.",
             "The judge came in.", "12 jurors sat down.", "Then it began.", "We waited.",
             "The witness came in.", "That was all."]  # fmt: skip
    text = "\n".join(lines)  # 3 of 10 lines start with a number: they're the student's words
    g = grade(text, text)
    assert g.errors == 0 and not g.notes and g.attempt == text


def test_a_loose_answer_designation_counts_only_in_q_and_a_text():
    key = "Q. Where were you?\nA. At home."
    assert grade(key, "Q. Where were you?\nA At home.").errors == 0
    toks = tokenize(clean("A. Yes.\nA lot of people came.")[0])
    assert [t.text for t in toks if t.designation] == ["A"]  # no Q lines: "A lot" is a word


def test_tokens_point_into_the_text():
    text = clean("Q. Did you see Mr. Smith?\nA. Yes, at 9 a.m. on Main St.\nTHE COURT: Go on."
                 "\nBY MR. JONES:\n     Q.  And then?")[0]  # fmt: skip
    toks = tokenize(text)
    assert [t.text for t in toks if t.designation] == ["Q", "A", "THE COURT", "BY MR. JONES",
                                                       "Q"]  # fmt: skip
    assert all(text[t.start : t.end] == t.text for t in toks)


def test_a_transcript_may_start_with_punctuation():
    assert grade("-- and then I left.", "-- and then I left.").errors == 0


def test_capitals_are_graded_in_a_long_mixed_case_transcript():
    key = "The witness drove to Cleveland on Monday morning."
    assert kinds(key, "The witness drove to cleveland on Monday morning.") == ["capital"]


_ORDINAL_WORDS = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
    "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth".split()
)


def test_ordinal_words():
    tens = "twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth"
    expected = {w: n for n, w in enumerate(_ORDINAL_WORDS, 1)}
    expected |= {w: 10 * n for n, w in enumerate(tens.split(), 2)} | {"hundredth": 100}
    for word, n in expected.items():
        assert {(v.value, v.ordinal) for v in number_values([word])} == {(str(n), True)}, word
    assert errors("The 14th time.", "The fourteenth time.") == 0
    assert errors("The 14th time.", "The fifteenth time.") == 1


@pytest.mark.parametrize(
    ("words", "values"),
    [
        (["two", "million"], {("2000000", False, "")}),
        (["three", "billion"], {("3000000000", False, "")}),
        (["zero"], {("0", False, "")}),
        (["twenty", "zero"], set()),
        (["five", "hundred", "dollars"], {("500", False, "$")}),
        (["5", "five", "dollars"], set()),
        (["9:30", "five"], set()),
        (["one", "o'clock"], {("1:00", False, "")}),
        (["zero", "o'clock"], set()),
        (["ten", "two", "o'clock"], set()),
        (["one", "hundred", "first"], {("101", True, "")}),
        (["one", "hundred", "five"], {("105", False, "")}),
        (["one", "hundred", "fifteen"], {("115", False, "")}),
        (["ninety", "nine", "hundred"], {("9900", False, "")}),
        (["one", "hundred", "and"], set()),
        (["one", "hundred", "and", "thousand"], set()),
        (["twenty", "nine"], {("29", False, "")}),
        # a year (or room number) said in two parts
        (["twenty", "one"], {("21", False, "")}),  # not 2001
        (["nineteen", "ten"], {("1910", False, "")}),
        (["nineteen", "ninety", "nine"], {("1999", False, "")}),
        (["twenty", "ten"], {("2010", False, "")}),
        (["twenty", "eleven"], {("2011", False, "")}),
        (["ten", "sixty"], {("1060", False, "")}),
        (["thirteen", "fifteen"], {("1315", False, "")}),
        # a time said in two parts
        (["one", "fifteen"], {("1:15", False, "")}),
        (["nine", "ten"], {("9:10", False, "")}),
        (["ten", "fifteen"], {("10:15", False, ""), ("1015", False, "")}),
        (["twelve", "fifteen"], {("12:15", False, ""), ("1215", False, "")}),
        (["eleven", "fifty", "nine"], {("11:59", False, ""), ("1159", False, "")}),
        (["five", "nine"], set()),
        (["zero", "fifteen"], set()),
        # "oh": a time, a room number, or a year
        (["one", "oh", "five"], {("1:05", False, ""), ("105", False, "")}),
        (["nine", "oh", "one"], {("9:01", False, ""), ("901", False, "")}),
        (["nine", "oh", "nine"], {("9:09", False, ""), ("909", False, "")}),
        (["twelve", "oh", "five"], {("12:05", False, ""), ("1205", False, "")}),
        (["thirteen", "oh", "five"], {("1305", False, "")}),
        (["nine", "oh", "zero"], set()),
        (["nine", "oh", "ten"], set()),
        (["zero", "oh", "five"], set()),
        (["five", "six", "oh", "five"], set()),
        (["nineteen", "six", "five"], set()),
        (["nineteen", "five", "five"], set()),
    ],
)
def test_number_words_boundaries(words, values):
    assert {(n.value, n.ordinal, n.unit) for n in number_values(words)} == values


def test_a_different_number_in_words_is_an_error():
    assert errors("In 2001 he left.", "In twenty-one he left.") > 0
    assert errors("In 1999 he left.", "In nineteen ninety-nine he left.") == 0


def test_more_than_half_wrong_is_noted_and_accuracy_stops_at_zero():
    assert not grade("red green blue gold", "red green pink gray", WORDS).notes  # half: no
    g = grade("red green blue gold", "red pink gray teal", WORDS)
    assert len(g.notes) == 1 and g.notes[0].startswith("More than half the words differ")
    assert not grade("I saw the red car.", "I saw a red car.").notes
    many = grade("Yes.", "Yes yes yes yes.", WORDS)
    assert many.errors == 3 and many.accuracy == 0.0  # not below zero


def _fill():
    return ("able baker charlie delta echo foxtrot golf hotel india juliet kilo lima mike "
            "november oscar papa quebec romeo").split()  # fmt: skip


@pytest.mark.parametrize(("hops", "n"), [(14, 1), (15, 1), (16, 2)])
def test_transposition_window_both_ways(hops, n):
    """A word moved past up to 15 others is one word out of order; farther, it's dropped
    and added (2 errors)."""
    fill = _fill()
    moved = " ".join(fill[:hops] + ["moved"] + fill[hops:])
    assert errors(" ".join(["moved", *fill]), moved, WORDS) == n
    assert errors(moved, " ".join(["moved", *fill]), WORDS) == n


def test_phrases_written_differently_in_either_direction():
    assert kinds("I do not know.", "I don't know.") == ["contraction"]
    assert kinds("I go everyday.", "I go every day.") == ["split"]
    for key, attempt in [
        ("He came nevertheless.", "He came never the less."),
        ("He came never the less.", "He came nevertheless."),
        ("There is no doubt whatsoever.", "There is no doubt what so ever."),
    ]:
        assert kinds(key, attempt) == ["split"], attempt  # fmt: skip
    # a phrase after other differences in the same stretch
    assert kinds("He said red don't go.", "He said blue do not go.") == ["wrong", "contraction"]
    # the punctuation after a phrase is the phrase's own (not the word before it)
    assert errors("He left. Do not go.", "He left. Don't go.", Rules(contractions=False)) == 0
    g = grade("I don't know.", "I do not know.", Rules(contractions=False))
    assert [(m.kind, m.counted, m.n) for m in g.marks] == [("contraction", False, 0)]


def test_ordinals_are_excused_only_in_dates():
    assert errors("May 1 was the day.", "May 1st was the day.") == 0
    assert kinds("He finished 1 race.", "He finished 1st race.") == ["wrong"]
    assert kinds("3 men came in May.", "3rd men came in May.") == ["wrong"]


@pytest.mark.parametrize(
    ("key", "attempt", "kind"),
    [
        ("I saw the red car.", "I saw a red car.", "wrong"),
        ("I saw a dog.", "I saw as dog.", "wrong"),
        ("He fell off it.", "He fell of it.", "wrong"),
        ("I hope it.", "I hosing it.", "wrong"),
        ("He will go.", "He will goes.", "ending"),
        ("Let me check the dates.", "Let me check the date.", "ending"),
        ("I hope so.", "I hoping so.", "ending"),
        ("We use it.", "We used it.", "ending"),
        ("Q. Where?", "A. Where?", "speaker"),
        ("The doctor is here.", "The docter is here.", "misspelled"),
        ("He saw the doctor.", "He saw the Doctor.", "capital"),
        ("Q. Where were you?", "So where were you?", "speaker"),
        ("Yes?", "Yes.", "punctuation"),
    ],
)
def test_kind_of_each_error(key, attempt, kind):
    assert kinds(key, attempt) == [kind]


def test_variants_and_abbreviation_periods():
    assert errors("Mrs. Lee spoke.", "Ms. Lee spoke.") == 0
    assert errors("It is OK.", "It is okay.") == 0
    assert errors("Then Ms. Lee spoke.", "Then Lee spoke Miss.") == 1  # moved, as a variant
    key, attempt = "At 9 a.m. we met.", "At 9 am we met."
    assert errors(key, attempt, Rules(punctuation="all")) == 1
    assert errors(key, attempt, WORDS) == 0


def test_a_moved_word_pairs_once_and_only_with_itself():
    assert kinds("I saw the red car.", "I saw the car blue.") == ["dropped", "added"]
    assert kinds("I saw the red car today.", "I saw the car today red red.") == [
        "transposed",
        "added",
    ]


def test_look_alike_words_are_paired():
    def marks(key, attempt):
        return [(m.kind, m.expected, m.written) for m in grade(key, attempt).marks]

    wrong = ("wrong", "big", "bog")
    assert marks("I saw a red big car.", "I saw a bog car.") == [("dropped", "red", ""), wrong]
    assert marks("I saw a big car.", "I saw a red bog car.") == [("added", "", "red"), wrong]


def test_every_mark_points_at_its_words_in_both_texts():
    g = grade("Q. Did you see the red car?\nA. I don't know. Yes.",
              "Well did you see red the truck\nA. I do not know, sir. Yes")  # fmt: skip
    assert [m.kind for m in g.marks] == ["speaker", "transposed", "wrong", "punctuation",
                                         "contraction", "added", "punctuation"]  # fmt: skip
    for m in g.marks:
        assert g.key[slice(*m.key_span)] == m.expected, m
        assert g.attempt[slice(*m.attempt_span)] == m.written, m
    assert g.key[: g.marks[5].key_span[0]].endswith("know")  # "sir" goes after "know"
    assert grade("Yes.", "Yes, sir.").marks[0].key_span == (3, 3)
    assert grade("Yes.", "Well, yes.").marks[0].key_span == (0, 0)
    # something missing goes right after the word before it
    assert grade("Well, I saw it.", "I saw it.").marks[0].attempt_span == (0, 0)
    assert grade("I really saw it.", "I saw it.").marks[0].attempt_span == (1, 1)


@pytest.mark.parametrize(("n_key", "n_attempt"), [(260, 250), (250, 260)])
def test_a_long_stretch_paired_word_by_word_keeps_each_word(n_key, n_attempt):
    from itertools import product

    words = ["".join(p) for p in product("bcdfghjklm", repeat=3)]
    key = "Start " + " ".join(words[:n_key])
    g = grade(key, "Start " + " ".join(f"{w}x" for w in words[:n_attempt]), WORDS)
    assert g.errors == 260
    for m in g.marks:
        assert g.key[slice(*m.key_span)] == m.expected and \
            g.attempt[slice(*m.attempt_span)] == m.written  # fmt: skip
    pairs = [(m.expected, m.written) for m in g.marks if m.kind == "misspelled"]
    assert pairs == [(w, f"{w}x") for w in words[:250]]
    extra = [m for m in g.marks if m.kind in ("dropped", "added")]
    assert [m.expected or m.written for m in extra] == [
        w if n_key > n_attempt else f"{w}x" for w in words[250:260]
    ]
    if n_key > n_attempt:  # the dropped words go after the last word written
        assert all(m.attempt_span == (len(g.attempt), len(g.attempt)) for m in extra)


def test_no_at_the_end_of_an_answer_is_a_word_not_an_abbreviation():
    def notes(key, attempt):
        return [m.note for m in grade(key, attempt).marks if m.counted]

    assert notes("A. No.", "A. No?") == ["Question mark instead of a period"]
    assert notes("A. No.", "A. No") == ["Missing period"]
    assert notes("Q. Did you go?\nA. No. I stayed home.",
                 "Q. Did you go?\nA. No, I stayed home.") == ["Missing period"]  # fmt: skip
    assert errors("It was No. 5.", "It was No. 5.") == 0  # "No." before a number keeps it
    assert notes("It was No. 5.", "It was No 5.") == ["Period in an abbreviation"]


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("It cost $1,500.", "It cost one thousand five hundred dollars."),
        ("About 125,000 people.", "About one hundred twenty-five thousand people."),
        ("It cost $2,345.", "It cost two thousand three hundred forty-five dollars."),
    ],
)
def test_long_numbers_in_words(key, attempt):
    assert errors(key, attempt) == 0
    assert kinds(key, attempt, Rules(numbers=True)) == ["number"]


@pytest.mark.parametrize("key, attempt", [
    ("It was nevertheless today in court.", "It was never the less yesterday in court."),
    ("It was yesterday nevertheless in court.", "It was today never the less in court."),
])  # fmt: skip
def test_a_phrase_is_found_with_a_wrong_word_beside_it(key, attempt):
    """The two words differ right next to each other, so they land in one stretch to compare: the
    phrase doesn't fill it, and still counts as the one split, plus the one wrong word."""
    kinds = sorted(m.kind for m in grade(key, attempt).marks if m.counted)
    assert kinds == ["split", "wrong"]


# --- reported 2026-11-11 -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        # a CAT export wraps every line: a wrapped line that starts with the article "A"
        (
            "Q. And then?\nA. I saw him. A man came in.",
            "Q. And then?\nA. I saw him.\nA man came in.",
        ),
        (
            "Q. And then?\nA. I saw him. A man came in.",
            "Q.  And then?\nA.  I saw him.\nA man came in.",
        ),
        ("A. I saw him. A man came in.", "A. I saw him.\nA man came in."),
        # ... and a question that wraps onto a line starting with "A"
        ("Q. Did you see a man come in?\nA. Yes.", "Q. Did you see\na man come in?\nA. Yes."),
    ],
)
def test_a_wrapped_line_starting_with_the_article_a_is_not_an_answer(key, attempt):
    assert errors(key, attempt) == 0, grade(key, attempt).marks


def test_a_capital_a_on_a_wrapped_question_line_is_a_capital_error_only():
    """A question broken mid-sentence: the line after it starts with a word, not an answer."""
    key = "Q. Did you see a man come in?\nA. Yes."
    attempt = "Q. Did you see\nA man come in?\nA. Yes."
    assert kinds(key, attempt) == ["capital"]  # "A" for "a", never a Q/A error
    assert errors(key, attempt, WORDS) == 0


def test_an_answer_after_a_question_starts_with_its_a_even_in_lower_case():
    assert errors("Q Where were you?\nA. home.", "Q Where were you?\nA home.") == 0


def test_q_and_a_with_one_space_are_designations():
    key = "Q. Where were you?\nA. Home.\nQ. Who was there?\nA. My wife."
    attempt = "Q Where were you?\nA Home.\nQ Who was there?\nA My wife."
    assert errors(key, attempt) == 0
    assert errors(key, attempt, WORDS) == 0
    toks = tokenize(clean(attempt)[0])
    assert [t.text for t in toks if t.designation] == ["Q", "A", "Q", "A"]
    # a dropped Q: the next answer still starts with its A
    assert kinds(key, "Q Where were you?\nA Home. Who was there?\nA My wife.") == ["speaker"]


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("My co-worker sent an e-mail.", "My coworker sent an email."),
        ("My coworker sent an email.", "My co-worker sent an e-mail."),
        ("On cross-examination he left.", "On crossexamination he left."),
    ],
)
def test_a_hyphen_joined_or_added_is_not_an_error(key, attempt):
    for rules in (EXAM, WORDS):
        g = grade(key, attempt, rules)
        assert g.errors == 0, g.marks
        assert {m.kind for m in g.marks} <= {"split"}


def test_utf16_text_transcripts(tmp_path):
    from steno_dictation.grading.files import read_transcript

    text = "Q. Where were you?\r\nA. At the café."
    for name, data in [
        ("bom-le.txt", text.encode("utf-16")),  # Notepad "Unicode", PowerShell 5.1 Out-File
        ("bom-be.txt", "﻿".encode("utf-16-be") + text.encode("utf-16-be")),
        ("le.txt", text.encode("utf-16-le")),
        ("be.txt", text.encode("utf-16-be")),
    ]:
        (tmp_path / name).write_bytes(data)
        assert read_transcript(tmp_path / name).lstrip("﻿") == text, name


def test_rtf_with_raw_8_bit_characters(tmp_path):
    from steno_dictation.grading.files import read_transcript

    rtf = r"{\rtf1\ansi\ansicpg1252\deff0 Q.\tab Caf" + "\xe9" + r" owner?\par}"
    (tmp_path / "t.rtf").write_bytes(rtf.encode("cp1252"))
    assert "Café owner?" in read_transcript(tmp_path / "t.rtf")
    rtf = r"{\rtf1\ansi Q.\tab Caf" + "\xe9" + r" owner?\par}"  # no \ansicpg: cp1252
    (tmp_path / "t.rtf").write_bytes(rtf.encode("cp1252"))
    assert "Café owner?" in read_transcript(tmp_path / "t.rtf")
    rtf = r"{\rtf1\ansi\ansicpg1251 Q.\tab " + "Привет" + r"?\par}"
    (tmp_path / "t.rtf").write_bytes(rtf.encode("cp1251"))
    assert "Привет?" in read_transcript(tmp_path / "t.rtf")
    rtf = r"{\rtf1\ansi Q.\tab Caf" + "\xe9" + r" owner?\par}"  # UTF-8 as some programs write
    (tmp_path / "t.rtf").write_bytes(rtf.encode("utf-8"))
    assert "Café owner?" in read_transcript(tmp_path / "t.rtf")


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("A. It was a $5.00 fee.", "A. It was a $5 fee."),
        ("A. It was a $5 fee.", "A. It was a $5.00 fee."),
        ("A. It cost $5.00.", "A. It cost five dollars."),
        ("A. It cost five dollars.", "A. It cost $5.00."),
        ("A. It cost $1,500.00.", "A. It cost fifteen hundred dollars."),
    ],
)
def test_zero_cents_is_the_whole_amount(key, attempt):
    assert errors(key, attempt) == 0, grade(key, attempt).marks
    assert errors(key, attempt, WORDS) == 0
    assert kinds(key, attempt, Rules(numbers=True)) == ["number"]


def test_zero_cents_only_for_money():
    assert errors("A. It cost $5.50.", "A. It cost $5.") == 1
    # a decimal point isn't an abbreviation's period: "$500" isn't "$5.00", "35" isn't "3.5"
    assert errors("A. It cost $5.00.", "A. It cost $500.", WORDS) == 1
    assert errors("A. It was 3.5 feet.", "A. It was 35 feet.", WORDS) == 1
    assert errors("A. It was 3.5 feet.", "A. It was 3.5 feet.") == 0
    assert {(v.value, v.unit) for v in number_values(["$5.00"])} == {("5", "$")}
    assert {(v.value, v.unit) for v in number_values(["5.0"])} == {("5.0", "")}


def test_an_abbreviation_can_end_a_sentence():
    assert errors("A. Yes. Okay.", "A. Yes. O.K.") == 0
    assert errors("A. Yes. O.K.", "A. Yes. Okay.") == 0
    assert errors("A. He works at Acme Inc.", "A. He works at Acme Inc.") == 0
    assert [m.note for m in grade("A. Yes. O.K.", "A. Yes. Okay").marks if m.counted] == [
        "Missing period"
    ]
    # the period is the abbreviation's own: one error for leaving it out, not two
    assert errors("A. We met at 9 a.m.", "A. We met at 9 am") == 1
    assert errors("A. We met at 9 a.m.", "A. We met at 9 am.") == 1


def test_speaker_labels_in_upper_and_lower_case():
    key = "MR. HARRIS: Objection.\nBY MR. HARRIS:\nQ. Where?"
    assert errors(key, "Mr. Harris: Objection.\nBy Mr. Harris:\nQ. Where?") == 0
    assert errors(key, "Mr. Harris: Objection.\nBy Mr. Harris:\nQ. Where?", WORDS) == 0
    toks = tokenize(clean("Mr. Harris: Objection.\nDr. O'Neil: Yes.")[0])
    assert [t.text for t in toks if t.designation] == ["Mr. Harris", "Dr. O'Neil"]
    # how a speaker's name is capitalized is layout, not an error (2026-12-24)
    assert errors(key, "mr. harris: Objection.\nBY MR. HARRIS:\nQ. Where?") == 0
    assert errors(key, "mr. harris: Objection.\nBY MR. HARRIS:\nQ. Where?", WORDS) == 0


@pytest.mark.parametrize("rules", [Rules(), WORDS])
@pytest.mark.parametrize(
    ("key", "attempt", "n"),
    [
        ("We left at seven a.m. today.", "We left at 7:00 a.m. today.", 0),
        ("We left at 7 p.m. today.", "We left at 7:00 p.m. today.", 0),
        ("We left at 12:00 p.m. today.", "We left at twelve p.m. today.", 0),
        ("We left at seven a.m. today.", "We left at 8:00 a.m. today.", 1),
        ("We left at seven a.m. today.", "We left at 7:30 a.m. today.", 1),
        ("He had seven dogs.", "He had 7:00 dogs.", 1),  # not a time
    ],
)
def test_a_whole_hour_with_am_or_pm_is_written_either_way(key, attempt, n, rules):
    assert errors(key, attempt, rules) == n


@pytest.mark.parametrize("damaged", ["null", "[]", '"text"', '{"recording": 5}'])
def test_a_damaged_saved_grade_is_skipped(tmp_path, damaged):
    from steno_dictation.grading import history

    folder = tmp_path / "2026-12-01 090000 broken"
    folder.mkdir()
    (folder / history.GRADE_FILE).write_text(damaged, encoding="utf-8")
    assert history.attempts(tmp_path) == []
