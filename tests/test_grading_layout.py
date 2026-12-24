"""Layout is never an error: a perfect transcript scores 100% however its Q and A, speakers,
line breaks, line numbers, and pages are written, under every preset; and forgiving the layout
never hides a wrong, missing, or added word (owner's request, 2026-12-24)."""

import re
import textwrap

import pytest

from steno_dictation.grading import PRESETS, grade
from steno_dictation.grading.tokens import clean, reconcile, tokenize

EXAM = PRESETS["exam"]
WORDS = PRESETS["words"]

KEY = """BY MR. HALE:
Q. Where were you on May 5th, 2023?
A. At home. A friend came by, actually.
Q. Is that Exhibit A? Look at it.
A. Exhibit A. Yes. We called it plan A. It worked.
MS. DE LA ROSA: Objection.
THE COURT: Overruled. You may answer.
BY MR. HALE:
Q. Who was there?
A. A man I didn't know. It was about 9:30 p.m. on a Friday."""

# no periods or capitals, as some answer keys are
PLAIN = """Q. where did you go after the fire
A. a neighbor drove me to the clinic
Q. did you see a doctor there
A. my sister was with me"""

LINES = KEY.split("\n")


def marks(key, attempt, rules=EXAM):
    g = grade(key, attempt, rules)
    return [(m.kind, m.expected, m.written) for m in g.marks if m.counted]


def perfect(key, attempt):
    for name, rules in PRESETS.items():
        assert marks(key, attempt, rules) == [], name


def qa(text, write):
    """The text with each line's Q. or A. written by ``write(letter, words)``."""
    return re.sub(r"(?m)^([QA])\. +(.*)$", lambda m: write(m[1], m[2]), text)


def speakers(write):
    return re.sub(r"(?m)^((?:BY )?(?:THE|M[RS]\.) [A-Z ]+): ?(.*)$",
                  lambda m: write(m[1], m[2]).rstrip(), KEY)  # fmt: skip


def wrap(text, width=56):
    return "\n".join(ln for line in text.split("\n")
                     for ln in textwrap.wrap(line, width, break_on_hyphens=False))  # fmt: skip


# --- Q and A ---------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [KEY, PLAIN], ids=["key", "plain"])
@pytest.mark.parametrize(
    "mark",
    ["Q", "Q.", "Q:", "Q)", "Q-", "Q -", "Q --", "Q.)", "(Q)", "[Q]", "Q/", "Q;", "Q,", "Q..",
     "**Q.**", "**Q**.", "*Q:*", "_Q._", "q.", "q:", "- Q.", "• Q.", "> Q:",
     "\t Q."],
)  # fmt: skip
def test_q_and_a_however_they_are_marked(text, mark):
    for space in (" ", "  ", " " * 10, "\t", "\xa0"):
        perfect(text, qa(text, lambda q, words, space=space: (
            mark.replace("Q", q).replace("q", q.lower()) + space + words)))  # fmt: skip


@pytest.mark.parametrize("mark", ["Q.", "Q:", "Q)", "(Q)", "[Q]", "**Q.**", "q."])
def test_no_space_after_q_or_a(mark):
    perfect(KEY, qa(KEY, lambda q, words: mark.replace("Q", q).replace("q", q.lower()) + words))


@pytest.mark.parametrize("text", [KEY, PLAIN], ids=["key", "plain"])
@pytest.mark.parametrize("names", [("Question", "Answer"), ("QUESTION", "ANSWER"), ("Ques", "Ans")])
@pytest.mark.parametrize("end", [": ", ". ", " -- ", "\n", ":\n"])
def test_question_and_answer_written_out(text, names, end):
    perfect(text, qa(text, lambda q, words: names[q == "A"] + end + words))


@pytest.mark.parametrize("end", ["\n", ".\n", ":\n\n"])
def test_q_and_a_on_their_own_lines(end):
    perfect(KEY, qa(KEY, lambda q, words: q + end + words))


@pytest.mark.parametrize("text", [KEY, PLAIN], ids=["key", "plain"])
@pytest.mark.parametrize(
    "gap", [" ", "  ", "\t", "\v", "\x85", "\u2028", "\u2029", "\r", "\r\n", "\n\n", "  \n \n"]
)
def test_line_breaks_lost_or_changed(text, gap):
    perfect(text, gap.join(text.split("\n")))
    perfect(text, gap.join(qa(text, lambda q, words: f"{q} {words}").split("\n")))


def test_line_breaks_lost_in_capitals_or_wrapped_again():
    one_line = " ".join(LINES)
    perfect(KEY, one_line.upper())
    for width in range(16, 60):
        perfect(KEY, wrap(one_line, width))
    perfect(KEY, KEY.replace("\nA. ", " A. "))  # the answer on the question's line


@pytest.mark.parametrize("width", range(16, 72, 5))
def test_wrapped_lines(width):
    for text in (KEY, PLAIN):
        perfect(text, wrap(text, width))
        perfect(text, wrap(text, width).upper())
        perfect(text, wrap(qa(text, lambda q, words: f"{q} {words}"), width))


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("Q. Look at Exhibit A.\nA. Yes.", "Q. Look at Exhibit A. A. Yes."),
        ("Q. Look at Exhibit A. Yes or no?\nA. Yes.", "Q. Look at Exhibit\nA. Yes or no?\nA. Yes."),
        ("I got an A. It was good.", "I got an\nA. It was good."),
        ("Q. Who?\nA. A. Smith left.", "Q. Who? A. A. Smith left."),
        ("Q. When?\nA. A.M. hours only.", "Q. When?\nA. A.M. hours only."),
        ("Q. What is it?\nA. A Ph.D. in physics.", "Q. What is it?\nA.\nA Ph.D. in physics."),
        ("A verdict is final.", "A  verdict is final."),
        ("Our Q and A sessions. Question the witness.",
         "Our\nQ and A sessions.\nQuestion the witness."),
        ("I need an answer. Go on.", "I need an\nanswer\n. Go on."),
    ],
)  # fmt: skip
def test_an_a_that_could_be_an_answer_or_a_word(key, attempt):
    perfect(key, attempt)
    perfect(attempt, key)


# --- speakers --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "write",
    [
        lambda who, words: f"{who}  {words}",
        lambda who, words: f"{who}\n{words}",
        lambda who, words: f"{who}:\n{words}",
        lambda who, words: f"{who}. {words}",
        lambda who, words: f"{who} -- {words}",
        lambda who, words: f"{who}; {words}",
        lambda who, words: f"{who} : {words}",
        lambda who, words: f"{who}:{words}",
        lambda who, words: f"**{who}:** {words}",
        lambda who, words: f"- {who}: {words}",
        lambda who, words: f"{who.title()}: {words}",
        lambda who, words: f"{who.lower()}: {words}",
        lambda who, words: f"{who.replace('.', '')}: {words}",
        lambda who, words: f"{who.replace('THE ', '')}: {words}",
    ],
)  # fmt: skip
def test_speaker_labels_however_they_are_written(write):
    perfect(KEY, speakers(write))


def test_a_label_and_a_question_on_one_line():
    perfect(KEY, KEY.replace("HALE:\n", "HALE:  "))


def test_last_name_alone_as_the_label():
    perfect("MR. HALE: Yes. Sit.", "HALE: Yes. Sit.")


def test_the_witness_stands_for_a_both_ways():
    answers = qa(KEY, lambda q, words: ("Q. " if q == "Q" else "THE WITNESS: ") + words)
    perfect(KEY, answers)
    perfect(answers, KEY)
    perfect(KEY, answers.replace("THE WITNESS", "The Witness"))


@pytest.mark.parametrize(
    "who", ["THE VIDEOGRAPHER", "THE COURT REPORTER", "PROSPECTIVE JUROR", "JUROR NO. 5",
            "MR. ST. JOHN", "DR. A. SMITH", "MS. SMITH-JONES", "MS. O'NEIL"]
)  # fmt: skip
def test_other_speakers_in_upper_and_lower_case(who):
    perfect(f"Q. Yes?\nA. No.\n{who}: Go on.", f"Q. Yes?\nA. No.\n{who.title()}: Go on.")


def test_a_wrapped_line_that_only_looks_like_a_speaker():
    for who in ("the witness", "Mr. Hale"):
        perfect(f"I told {who}: sit down.", f"I told\n{who}: sit down.")
        perfect(f"I told {who}: sit down right now.",
                f"I told\n{who}: sit down right now.".upper())  # fmt: skip
    perfect("THE COURT: Go on. Now the court will rise.",
            "THE COURT: Go on.\nNow\nthe court\nwill rise.")  # fmt: skip


# --- what programs add around the text -------------------------------------------------------
NUMBERED = [
    lambda n, ln: f"{n}. {ln}", lambda n, ln: f"{n}) {ln}", lambda n, ln: f"{n}: {ln}",
    lambda n, ln: f"{n} | {ln}", lambda n, ln: f"{n:>2}  {ln}", lambda n, ln: f"{n}\t{ln}",
    lambda n, ln: f"{ln:<60}{n}",
]  # fmt: skip


@pytest.mark.parametrize("number", NUMBERED)
def test_line_numbers_in_other_styles(number):
    attempt = "\n".join(number(n % 25 + 1, ln) for n, ln in enumerate(wrap(KEY, 30).split("\n")))
    perfect(KEY, attempt)
    assert grade(KEY, attempt).notes  # says they were taken out


def long_key(n=60):
    """Different questions and answers, enough for several pages."""
    words = "red blue green black white brown gray pink".split()
    return "\n".join(f"Q. Was the {words[i % 8]} car on {words[i // 8]} street?\n"
                     f"A. It was near the {words[i // 8]} house." for i in range(n))  # fmt: skip


def test_line_numbers_past_99_and_only_every_fifth():
    lines = long_key().split("\n")
    perfect(long_key(), "\n".join(f"{n:>4} {ln}" for n, ln in enumerate(lines, 1)))
    perfect(long_key(), "\n".join(
        f"{n % 25 or 25:>2}  {ln}" if n % 5 == 0 else f"    {ln}"
        for n, ln in enumerate(lines, 1)))  # fmt: skip


def stamp(n):
    return f"10:{n // 60:02d}:{n % 60:02d}"


@pytest.mark.parametrize(
    "write",
    [
        lambda n, ln: f"[{stamp(n)}] {ln}",
        lambda n, ln: f"({stamp(n)}) {ln}",
        lambda n, ln: f"{stamp(n)}.123  {ln}",
        lambda n, ln: f"{stamp(n * 20)[:5]}  {ln}",
        lambda n, ln: f"{stamp(n)}  {ln}" if n % 4 == 0 else ln,
        lambda n, ln: f"{ln:<60}{stamp(n)}",
        lambda n, ln: f"{n % 25 + 1:>2}  {stamp(n)}  {ln}",
        lambda n, ln: f"{stamp(n)}  {n % 25 + 1:>2}  {ln}",
    ],
)
def test_timecodes(write):
    key = long_key(20)
    perfect(key, "\n".join(write(n, ln) for n, ln in enumerate(key.split("\n"))))


@pytest.mark.parametrize("break_", ["\n", "\n\f"])
@pytest.mark.parametrize(
    ("top", "bottom"),
    [
        ("Page {}", None),
        ("Page {} of 9", None),
        ("{}", None),
        ("- {} -", None),
        ("Jane Doe    12/24/2026", None),
        ("JANE DOE - DIRECT EXAMINATION", "Acme Court Reporting, Inc.  (555) 123-4567"),
        (None, "Jane Doe        Page {}"),
    ],
)
def test_page_numbers_and_running_heads(top, bottom, break_):
    lines = long_key().split("\n")
    pages = []
    for p in range(0, len(lines), 25):
        page = [f"{n:>2}  {ln}" for n, ln in enumerate(lines[p : p + 25], 1)]
        number = p // 25 + 1
        pages.append("\n".join([*([top.format(number)] if top else []), *page,
                                *([bottom.format(number)] if bottom else [])]))  # fmt: skip
    perfect(long_key(), break_.join(pages))


def test_repeated_dictated_lines_are_never_taken_for_running_heads():
    """The same words on every page, unpunctuated, at the page's edge or a page apart."""
    filler = [f"then we saw house number {n} hundred" for n in range(24)]
    for said in ("the fire", "Q. thank you", "THE COURT: overruled", "MS. OKAFOR", "Thank you.",
                 "Thank you",
                 "Q. Was it 5?"):  # fmt: skip
        text = "\n".join("\n".join([said, *filler]) for _ in range(5))
        assert clean(text)[0] == text
        assert clean(text.replace(f"\n{said}", f"\n\f{said}"))[0].count(said) == 5
        timed = "\n".join(f"{stamp(n)}  {ln}" for n, ln in enumerate(text.split("\n")))
        assert clean(timed)[0] == text
        numbered = "\n".join(f"{n % 25 + 1}) {ln}" for n, ln in enumerate(text.split("\n")))
        assert clean(numbered)[0] == text


def test_numbers_the_student_wrote_stay():
    for text in (
        "The time is 5.\n12 people came.\n3 left.",
        "Q. How many?\nA. 12\nQ. And then?\nA. 7",
        "It began at\n10:15 that day and ended\n9:30 the next.",
        "Turn to page\n5\nof the book.",
    ):
        assert clean(text) == (text, False)


# --- characters, abbreviations, numbers ------------------------------------------------------
@pytest.mark.parametrize("mark", "`´′ʼ＇’‘")
def test_apostrophes(mark):
    perfect(KEY, KEY.replace("'", mark))


@pytest.mark.parametrize("written", ["VANCE", "V.A.N.C.E.", "V A N C E", "V, A, N, C, E",
                                     "V. A. N. C. E."])  # fmt: skip
def test_spelled_out_names(written):
    key = "Q. How do you spell Vance?\nA. V-A-N-C-E. Vance."
    perfect(key, f"Q. How do you spell Vance?\nA. {written.rstrip('.')}. Vance.")


def test_a_wrong_letter_is_one_error():
    key = "Q. Spell it.\nA. V-A-N-C-E."
    assert marks(key, "Q. Spell it.\nA. V-A-N-S-E.") == [("wrong", "C", "S")]
    assert len(marks(key, "Q. Spell it.\nA. V-A-C-E.")) == 1


@pytest.mark.parametrize(
    ("key", "ways"),
    [
        ("A. A Ph.D. in physics.", ["PhD", "Ph.D", "Ph. D.", "Ph D"]),
        ("A. The U.S. attorney.", ["US", "U.S", "U. S."]),
        ("A. At 9 p.m. on Friday.", ["pm", "p.m", "p. m.", "PM", "P.M."]),
    ],
)
def test_abbreviations_are_one_word(key, ways):
    said = re.search(r"\S*\.\w\.", key)[0]
    for way in ways:
        attempt = key.replace(said, way)
        assert marks(key, attempt, WORDS) == [], way
        # an exam counts a missing period, never more than once
        assert len(marks(key, attempt)) <= (way.count(".") < 2), way


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("On July 5, 2020, he left.", "On July 5,2020, he left."),
        ("It cost $5.", "It cost $ 5."),
        ("About 10% off.", "About 10 % off."),
        ("It was 3 1/2 feet.", "It was 3½ feet."),
        ("It was 1,250,000 people.", "It was 1250000 people."),
    ],
)
def test_numbers_and_their_symbols(key, attempt):
    perfect(key, attempt)


# --- forgiving the layout hides no real error ------------------------------------------------
@pytest.mark.parametrize("gap", ["\n", " ", "\n\n"])
@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("plan A.", "plan B.", ("wrong", "A", "B")),
        ("called it plan A.", "called it plan.", ("dropped", "A", "")),
        ("A friend came", "Friend came", ("dropped", "A", "")),
        ("at it.", "at a it.", ("added", "", "a")),
        ("Overruled", "Sustained", ("wrong", "Overruled", "Sustained")),
        ("Exhibit A? Look", "Exhibit? Look", ("dropped", "A", "")),
        ("on a Friday", "on Friday", ("dropped", "a", "")),
        ("9:30", "9:50", ("wrong", "9:30", "9:50")),
    ],
)
def test_word_errors_still_count_once(gap, old, new, error):
    attempt = gap.join(KEY.replace(old, new).split("\n"))
    for rules in PRESETS.values():
        assert marks(KEY, attempt, rules) == [error]


@pytest.mark.parametrize("gap", ["\n", " "])
def test_a_missing_swapped_or_extra_q_or_a_still_counts(gap):
    key = "Q. Where?\nA. Home.\nQ. When?\nA. Noon."
    for attempt in (key.replace("A. Home", "Home"), key.replace("A. Home", "Q. Home"),
                    key.replace("Q. When", "When")):  # fmt: skip
        attempt = gap.join(attempt.split("\n"))
        assert [m[0] for m in marks(key, attempt)] == ["speaker"], attempt
        assert marks(key, attempt, WORDS) == []
    # an A written once, where the key has both the designation and the word
    assert len(marks("Q. Who?\nA. A man.", "Q. Who?\nA man.")) == 1
    assert marks("Q. Who?\nA. A man.", "Q. Who?\nA man.", WORDS) == []
    assert marks("Q. Who?\nA. A man.", "Q. Who?\nA. Man.", WORDS) == [("dropped", "A", "")]


def test_the_wrong_speaker_still_counts():
    key = "MR. HALE: Objection.\nTHE COURT: Overruled."
    assert [m[0] for m in marks(key, "MS. ROSS: Objection.\nTHE COURT: Overruled.")] == ["speaker"]
    assert [m[0] for m in marks(key, "MR. HALE: Objection.\nOverruled.")] == ["speaker"]


def test_a_speaker_written_twice_is_one_error_and_never_words():
    """The extra label stays a label, even where the key has "the court" as words elsewhere."""
    key = ("MS. OKAFOR: Objection, relevance.\nTHE COURT: Overruled.\nQ. Go on.\n"
           "A. I told the court already.")  # fmt: skip
    lines = key.split("\n")
    for label in ("THE COURT:", "The Court:", "COURT:"):
        attempt = "\n".join([lines[0], f"{label} Overruled.", *lines])
        g = marks(key, attempt)
        assert [m[0] for m in g].count("speaker") == 2 and len(g) == 5, g  # 3 added words
        assert len(marks(key, attempt, WORDS)) == 3
        for gap in ("\n", " "):
            attempt = gap.join([*lines[:2], label, *lines[2:]])
            assert [m[0] for m in marks(key, attempt)] == ["speaker"]
            assert marks(key, attempt, WORDS) == []


def test_reconcile_keeps_tokens_on_their_text():
    for attempt in (" ".join(LINES), KEY.replace(":", ""),
                    KEY.replace("BY MR. HALE", "By Mr. Hale"),
                    "A. VANCE. The\nwitness: sat."):  # fmt: skip
        text = clean(attempt)[0]
        key = KEY + "\nA. V-A-N-C-E. The witness: sat."
        kt, at = reconcile(tokenize(clean(key)[0]), tokenize(text))
        assert [t.text for t in at] == [" ".join(text[t.start : t.end].split()) for t in at]
        assert all(x.end <= y.start for x, y in zip(at, at[1:], strict=False))


# --- files -----------------------------------------------------------------------------------
def test_rtf_list_bullets_are_not_words(tmp_path):
    from steno_dictation.grading.files import read_transcript

    rtf = r"{\rtf1\ansi " + "".join(
        rf"{{\listtext\f1 {b}\tab}}{line}\par " for b, line in
        zip(("\\'b7", "2.", "{\\b 3.}"), ("Q. Where?", "A. Home.", "Q. Alone?"), strict=True)
    ) + "}"  # fmt: skip
    (tmp_path / "t.rtf").write_text(rtf, encoding="ascii")
    text = read_transcript(tmp_path / "t.rtf")
    assert text.split("\n")[:3] == ["Q. Where?", "A. Home.", "Q. Alone?"]


def test_pdf_pages_stay_apart(tmp_path, monkeypatch):
    import pdfplumber

    from steno_dictation.grading.files import read_transcript

    class Page:
        def __init__(self, text):
            self.extract_text = lambda: text

    class Pdf:
        pages = [Page("Page 1\nQ. Where?"), Page("Page 2\nA. Home.")]
        __enter__ = lambda self: self  # noqa: E731
        __exit__ = lambda self, *a: None  # noqa: E731

    monkeypatch.setattr(pdfplumber, "open", lambda path: Pdf())
    (tmp_path / "t.pdf").write_bytes(b"%PDF")
    perfect("Q. Where?\nA. Home.", read_transcript(tmp_path / "t.pdf"))


@pytest.mark.parametrize("key, attempt", [
    ("A. J.P. Morgan called.", "A. J. P. Morgan called."),
    ("A. J. P. Morgan called.", "A. J.P. Morgan called."),
    ("A. He went to L.A. today.", "A. He went to L. A. today."),
    ("A. The F.B.I. came.", "A. The F. B. I. came."),
    ("Q. Did A.J. leave?\nA. A.J. did.", "Q. Did A. J. leave?\nA. A. J. did."),
    ("Q. Who did?\nA. J. Smith did.\nQ. A.J.?", "Q. Who did? A. J. Smith did. Q. A.J.?"),
])  # fmt: skip
def test_the_spaces_inside_initials_never_count(key, attempt):
    perfect(key, attempt)


def test_wrong_initials_still_count():
    for attempt in ("A. J. D. Morgan called.", "A. J. Morgan called."):
        assert grade("A. J.P. Morgan called.", attempt, PRESETS["words"]).errors >= 1


BYLINE = "BY MR. HARRIS:\nQ. Where do you live?\nA. In town."


@pytest.mark.parametrize("first", ["Q. (BY MR. HARRIS) Where", "Q. (By Mr. Harris) Where",
                                   "Q. (BY MR. HARRIS:) Where", "Q. BY MR. HARRIS: Where"])
def test_the_examiner_named_on_the_q_line(first):
    perfect(BYLINE, f"{first} do you live?\nA. In town.")


def test_the_examiners_name_spoken_after_a_q_stays_words():
    key = "BY MR. HARRIS:\nQ. By Mr. Harris you mean the lawyer?\nA. Yes."
    perfect(key, key)
    left_out = grade(key, key.replace("By Mr. Harris you", "You"), PRESETS["words"])
    assert left_out.errors == 3
