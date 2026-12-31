"""CAT exports, read and tokenized: perfect copies of the key, formatted the way CAT software
or Word writes them, must lose no points (bug hunt 2026-11-22)."""

import pytest

from steno_dictation.grading import PRESETS, grade
from steno_dictation.grading.tokens import number_values

EXAM = PRESETS["exam"]
WORDS = PRESETS["words"]


def errors(key, attempt, rules=EXAM):
    return grade(key, attempt, rules).errors


def kinds(key, attempt, rules=EXAM):
    return [m.kind for m in grade(key, attempt, rules).marks if m.counted]


def test_number_endings_in_all_capitals():
    key = "A. It was October 12th, 2023, in the 1990s, on the 2nd floor."
    assert errors(key, key.upper()) == 0
    assert errors(key, key.upper(), WORDS) == 0


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("Q. And then?\nA. I saw a man standing by a car.",
         "Q. AND THEN?\nA. I SAW A MAN STANDING BY\nA CAR."),
        ("Q. Did you see a 1985 Ford?\nA. Yes.", "Q. Did you see\nA 1985 Ford?\nA. Yes."),
        ("Q. Did you see a Ford truck?\nA. Yes.", "Q. Did you see\nA Ford truck?\nA. Yes."),
        ("Q. Tell us about the fire. A neighbor called you?\nA. Yes.",
         "Q. Tell us about the fire.\nA neighbor called you?\nA. Yes."),
    ],
)  # fmt: skip
def test_more_wrapped_lines_starting_with_the_article_a(key, attempt):
    """All capitals (case says nothing), a number or a name after "A", or a question that
    goes on: still the article, not an answer."""
    assert "speaker" not in kinds(key, attempt), grade(key, attempt).marks
    assert errors(key, attempt, WORDS) == 0


@pytest.mark.parametrize(
    ("key", "attempt", "wrong"),
    [
        ("A. It was $500,000.", "A. It was five hundred thousand dollars.",
         "A. It was six hundred thousand dollars."),
        ("A. About 100,000 people.", "A. About one hundred thousand people.",
         "A. About two hundred thousand people."),
        ("A. The loss was $2 million.", "A. The loss was two million dollars.",
         "A. The loss was three million dollars."),
        ("A. The loss was $2 million.", "A. The loss was 2 million dollars.",
         "A. The loss was 3 million dollars."),
        ("A. The loss was $2.5 million.", "A. The loss was 2.5 million dollars.",
         "A. The loss was 3.5 million dollars."),
        ("A. The loss was $2 million.", "A. The loss was $2,000,000.",
         "A. The loss was $3,000,000."),
        ("A. It was $12.50.", "A. It was twelve dollars and fifty cents.",
         "A. It was twelve dollars and sixty cents."),
        ("A. It was $5.50.", "A. It was 5 dollars and 50 cents.",
         "A. It was 5 dollars and 60 cents."),
        ("A. It was 3.5 feet.", "A. It was three point five feet.",
         "A. It was three point six feet."),
        ("A. At 9 o'clock.", "A. At 9:00.", "A. At 10:00."),
    ],
)  # fmt: skip
def test_more_numbers_written_either_way(key, attempt, wrong):
    assert errors(key, attempt) == 0, grade(key, attempt).marks
    assert errors(attempt, key) == 0, grade(attempt, key).marks
    assert errors(key, wrong, WORDS) >= 1


def test_number_values_for_scales_cents_and_points():
    def vals(words):
        return {(n.value, n.unit) for n in number_values(words)}

    assert vals(["three", "hundred", "million"]) == {("300000000", "")}
    assert vals(["$2.5", "million"]) == {("2500000", "$")}
    assert vals(["2", "million", "dollars"]) == {("2000000", "$")}
    assert vals(["twelve", "dollars", "and", "fifty", "cents"]) == {("12.50", "$")}
    assert vals(["three", "point", "one", "four"]) == {("3.14", "")}
    assert vals(["point", "five"]) == {("0.5", "")}
    assert vals(["fifty", "cents"]) == set()  # no dollars: not an amount here
    assert vals(["three", "point", "twelve"]) == set()  # digits after "point" are said alone
    assert vals(["$2", "million", "dollars"]) == set()
    assert vals(["thousand", "hundred"]) == set()


def test_unicode_written_differently_is_the_same_text():
    assert errors("A. Well...", "A. Well…") == 0
    assert errors("A. For their cooperation.", "A. For their co­operation.") == 0
    assert errors("A. My co-worker.", "A. My co‑worker.") == 0
    assert errors("A. José and the café.", "A. José and the café.") == 0
    assert errors("A. The fire office.", "A. The ﬁre oﬃce.") == 0
    assert errors("A. In the house.", "A. In the​ house.") == 0


def test_line_numbers_on_their_own_lines_are_removed():
    key = "Q. What did you see?\nA. Smoke.\nQ. Then what?\nA. I ran.\nQ. Where?\nA. Outside."
    attempt = "\n".join(f"{n}\n{line}" for n, line in enumerate(key.split("\n"), 1))
    g = grade(key, attempt)
    assert g.errors == 0, g.marks
    assert any("Line numbers" in n for n in g.notes)
    # an answer that's only a number stays
    assert errors("Q. How many?\nA. 12", "Q. How many?\nA.\n12") == 0


def test_page_numbers_are_removed():
    key = "Q. What did you see?\nA. Smoke.\nQ. Then what?\nA. I ran."
    lines = key.split("\n")
    pad = " " * 60
    by_form_feed = f"{pad}1\n{lines[0]}\n{lines[1]}\n\f{pad}2\n{lines[2]}\n{lines[3]}\n\f"
    assert errors(key, by_form_feed) == 0
    page_word = f"{lines[0]}\n{lines[1]}\n\nPage 1\n\f{lines[2]}\n{lines[3]}\n\nPage 2\n"
    assert errors(key, page_word) == 0
    # far to the right with no form feeds (an export that doesn't write them)
    assert errors(key, f"{lines[0]}\n{lines[1]}\n{pad}2\n{lines[2]}\n{lines[3]}") == 0


def test_realtime_timecodes_are_removed():
    key = "Q. Where were you?\nA. At home.\nQ. Alone?\nA. Yes."
    attempt = "\n".join(f"10:15:{30 + n}  {n}  {line}" for n, line in
                        enumerate(key.split("\n"), 1))  # fmt: skip
    g = grade(key, attempt)
    assert g.errors == 0, g.marks


def test_no_wrapped_before_its_number_keeps_its_period():
    key = "Q. Is that Exhibit No. 12?\nA. Yes."
    assert errors(key, "Q. Is that Exhibit No.\n12?\nA. Yes.") == 0


def test_word_tables_tracked_changes_and_content_controls(tmp_path):
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    from steno_dictation.errors import UserError
    from steno_dictation.grading.files import read_transcript

    d = docx.Document()
    table = d.add_table(rows=2, cols=2)
    for r, (n, text) in enumerate([("1", "Q. Where were you?"), ("2", "A. I was at home.")]):
        table.cell(r, 0).text, table.cell(r, 1).text = n, text
    p = d.add_paragraph("Q. ")
    w = nsdecls("w")
    p._p.append(parse_xml(f'<w:ins {w} w:id="1" w:author="x"><w:r><w:t>When</w:t></w:r></w:ins>'))
    p._p.append(parse_xml(f'<w:del {w} w:id="2" w:author="x"><w:r><w:delText> not</w:delText>'
                          "</w:r></w:del>"))  # fmt: skip
    p.add_run("?")
    sdt = parse_xml(f"<w:sdt {w}><w:sdtContent><w:p><w:r><w:t>A. At noon.</w:t></w:r></w:p>"
                    "</w:sdtContent></w:sdt>")  # fmt: skip
    d.element.body.insert(len(d.element.body) - 1, sdt)  # before the section settings
    d.save(tmp_path / "t.docx")
    text = read_transcript(tmp_path / "t.docx")
    assert text.split("\n")[-4:] == ["1\tQ. Where were you?", "2\tA. I was at home.",
                                     "Q. When?", "A. At noon."]  # fmt: skip
    docx.Document().save(tmp_path / "empty.docx")
    with pytest.raises(UserError):
        read_transcript(tmp_path / "empty.docx")


def test_rtf_hidden_text_deletions_and_table_cells(tmp_path):
    from steno_dictation.grading.files import read_transcript

    rtf = (r"{\rtf1\ansi Q.\tab Where were you?\par A.\tab I was {\deleted not }at "
           r"{\v STPH-FPL }home\v  HOEPL\v0 .\par}")  # fmt: skip
    (tmp_path / "t.rtf").write_text(rtf, encoding="ascii")
    assert read_transcript(tmp_path / "t.rtf").split("\n")[:2] == [
        "Q.\tWhere were you?", "A.\tI was at home."]  # fmt: skip
    rtf = (r"{\rtf1\ansi\trowd 1\cell Q.\tab Where?\cell\row\trowd 2\cell A.\tab Home.\cell\row"
           r"\trowd 3\cell Q.\tab Alone?\cell\row}")  # fmt: skip
    (tmp_path / "t.rtf").write_text(rtf, encoding="ascii")
    text = read_transcript(tmp_path / "t.rtf")
    assert errors("Q. Where?\nA. Home.\nQ. Alone?", text) == 0, text


def test_rtf_hidden_text_drops_its_escaped_characters_too(tmp_path):
    from steno_dictation.grading.files import read_transcript

    rtf = r"{\rtf1\ansi A.\tab I was at {\v STPH\u1234?\'e9 }home.\par}"
    (tmp_path / "t.rtf").write_text(rtf, encoding="ascii")
    assert read_transcript(tmp_path / "t.rtf").split("\n")[0] == "A.\tI was at home."


def test_rtf_naming_a_code_page_python_doesnt_know_is_read_as_windows_1252(tmp_path):
    from steno_dictation.grading.files import read_transcript

    rtf = r"{\rtf1\ansi\ansicpg99999 Q.\tab Caf" + "\xe9" + r" owner?\par}"
    (tmp_path / "t.rtf").write_bytes(rtf.encode("cp1252"))
    assert "Café owner?" in read_transcript(tmp_path / "t.rtf")


def test_numbers_alone_on_lines_that_dont_count_up_are_the_students_words():
    key = "Q. How many cars?\nA. 12\nQ. How many people?\nA. 7\nQ. How many dogs?\nA. 3"
    attempt = key.replace("A. ", "A.\n")
    g = grade(key, attempt)
    assert g.errors == 0, g.marks
    assert not any("Line numbers" in n for n in g.notes)


def test_text_file_with_one_stray_windows_byte(tmp_path):
    from steno_dictation.grading.files import read_transcript

    raw = "A. I don’t know. Café.".encode() + b" \x96 end."
    (tmp_path / "t.txt").write_bytes(raw)
    assert read_transcript(tmp_path / "t.txt") == "A. I don’t know. Café. – end."


def test_rtf_plain_ends_hidden_text(tmp_path):
    """2026-12-31: everything after it was dropped, and graded as not written."""
    from steno_dictation.grading.files import read_transcript

    rtf = (r"{\rtf1\ansi\pard\plain {\v STKPWHR}Q.\tab Where?\par \pard\plain\v TPHO\plain "
           r"A.\tab Home.\par Q.\tab And then?\par}")  # fmt: skip
    (tmp_path / "t.rtf").write_text(rtf, encoding="ascii")
    lines = read_transcript(tmp_path / "t.rtf").split("\n")
    assert lines[:3] == ["Q.\tWhere?", "A.\tHome.", "Q.\tAnd then?"]
    # nor does the word after it join the code before it
    rtf = r"{\rtf1\ansi\pard Q.\tab\v WR-\v0 Where?\par\v H-PL\v0 A. Home.\par}"
    (tmp_path / "t.rtf").write_text(rtf, encoding="ascii")
    assert read_transcript(tmp_path / "t.rtf").split("\n")[:2] == ["Q.\tWhere?", "A. Home."]
