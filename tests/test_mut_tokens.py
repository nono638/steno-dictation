"""Transcripts as tokens: what CAT programs add around the words goes and the words stay, every
token stays on its text, and one real mistake is one error in any layout (mutation sweep
2026-12-31)."""

import re
import textwrap

import pytest

from steno_dictation.grading import PRESETS, Rules, grade
from steno_dictation.grading.tokens import clean, number_values, reconcile, tokenize

EXAM = PRESETS["exam"]
WORDS = PRESETS["words"]

KEY = """BY MR. HALE:
Q. Where were you on May 5th, 2023?
A. At home. A friend came by, actually.
Q. Is that Exhibit A? Look at it.
A. Exhibit A. Yes. We called it plan A. It worked.
MS. DE LA ROSA: Objection. Calls for speculation.
THE COURT: Overruled. You may answer.
BY MR. HALE:
Q. How do you spell his name?
A. V-A-N-C-E. J.P.T. Vance. I told the court that.
Q. Who was there?
A. A man I didn't know. It was about 9:30 p.m. on a Friday.
Q. How old was he?
A. 45.
THE WITNESS: I'm sorry. Could you repeat that?
THE COURT: Go ahead, Mr. Hale.
Q. Did you sign the contract on page 12?
A. No. I signed on page 14."""


def marks(key, attempt, rules=EXAM):
    return [(m.kind, m.expected, m.written) for m in grade(key, attempt, rules).marks if m.counted]


def perfect(key, attempt):
    for name, rules in PRESETS.items():
        assert marks(key, attempt, rules) == [], name


def wrap(text, width):
    return "\n".join(ln for line in text.split("\n")
                     for ln in textwrap.wrap(line, width, break_on_hyphens=False))  # fmt: skip


def numbered(text, style="{:>2}   {}", page=25):
    return "\n".join(style.format(n % page + 1, ln) for n, ln in enumerate(text.split("\n")))


LAYOUTS = {
    "as the key": lambda s: s,
    "one line": lambda s: s.replace("\n", " "),
    "capitals": str.upper,
    "no periods after Q and A": lambda s: re.sub(r"(?m)^([QA])\.", r"\1", s),
    "numbered and wrapped": lambda s: numbered(wrap(s, 40)),
    "labels in lower case": lambda s: re.sub(r"(?m)^[A-Z. ]{4,}:", lambda m: m[0].title(), s),
}


# --- one mistake is one error, and it's the right one ----------------------------------------
def _edits():
    """(where a word of the key is, its text), without the speaker labels."""
    at = 0
    for line in KEY.split("\n"):
        said = re.match(r"[QA]\. |[A-Z. ]{4,}:", line).end()
        for m in re.compile(r"[A-Za-z0-9'.:-]*[A-Za-z0-9]").finditer(line, said):
            if "-" not in m[0]:  # (each letter of a name spelled out is a word)
                yield at + m.start(), m[0]
        at += len(line) + 1


@pytest.mark.parametrize("layout", LAYOUTS)
def test_each_wrong_or_missing_word_is_one_error_in_any_layout(layout):
    write = LAYOUTS[layout]
    perfect(KEY, write(KEY))
    for at, word in _edits():
        for new, kind in (("zebra", "wrong"), ("", "dropped")):
            found = marks(KEY, write(KEY[:at] + new + KEY[at + len(word) :]), WORDS)
            assert len(found) == 1, (word, kind, found)
            if word != "A":  # (an "A" lost next to an answer's A can be either one)
                assert found[0][0] == kind and found[0][1].strip(".") == word, found


@pytest.mark.parametrize("layout", [x for x in LAYOUTS if x != "one line"])
def test_each_missing_or_swapped_speaker_is_one_error_in_any_layout(layout):
    write = LAYOUTS[layout]
    lines = KEY.split("\n")
    for n, line in enumerate(lines):
        label = re.match(r"[QA]\.|[A-Z. ]{4,}:", line)[0]
        for new in ("", "Q." if label != "Q." else "A."):
            changed = (new + line[len(label) :]).strip()
            attempt = "\n".join([*lines[:n], *([changed] if changed else []), *lines[n + 1 :]])
            if new == "" and label in ("THE WITNESS:", "Q.") and layout == "labels in lower case":
                continue
            found = marks(KEY, write(attempt))
            assert [m[0] for m in found if m[0] != "capital"] == ["speaker"], (line, new, found)


ATTEMPTS = [
    KEY,
    KEY.replace("\n", " "),
    KEY.replace(":", ""),
    KEY.replace("J.P.T.", "J. P. T."),
    KEY.replace("J.P.T.", "\nJ. P. T."),
    KEY.replace("J.P.T. Vance.", "J. P. T., Vance."),
    KEY.replace("V-A-N-C-E", "VANCE"),
    KEY.replace("V-A-N-C-E.", "V.A.N.C.E."),
    KEY.replace("MR. HALE", "Mr. Hale").replace("THE COURT", "The Court"),
    KEY.replace("THE COURT", "COURT").replace("MR. HALE:", "HALE:"),
    KEY.replace("told the court that", "told\nthe court: that"),
    KEY.replace("BY MR. HALE:\nQ.", "Q. (BY MR. HALE)"),
]


@pytest.mark.parametrize("attempt", ATTEMPTS)
def test_every_token_stays_on_its_text_after_the_key_has_settled_it(attempt):
    text = clean(attempt)[0]
    _, at = reconcile(tokenize(clean(KEY)[0]), tokenize(text))
    for t in at:
        if t.start == t.end:
            continue  # the examiner's name, taken out of "Q. (BY MR. HALE)"
        said = " ".join(text[t.start : t.end].split())
        assert t.text in (said, said.replace(" ", "")), t  # ("J. P." is "J.P.")
        before, rest = text[: t.start].rpartition("\n")[2], text[t.end :]
        assert t.first == (not before.strip()), t
        if t.after:
            assert rest.startswith(t.after) or t.after == ".", t
        if t.last:
            assert not re.match(r"[^\n]*\w", rest), t
    assert all(x.end <= y.start for x, y in zip(at, at[1:], strict=False))


def test_a_label_that_turns_out_to_be_words_stays_on_its_text():
    key = "Q. Who was it?\nA. I know. The court reporter: that one.\nTHE COURT: Go on."
    attempt = key.replace("know. The", "know.\nThe")
    assert any(t.text == "The court reporter" for t in tokenize(attempt))  # the first guess
    perfect(key, attempt)
    _, at = reconcile(tokenize(key), tokenize(attempt))
    n = [t.text for t in at].index("court")
    assert [attempt[t.start : t.end] for t in at[n - 1 : n + 2]] == ["The", "court", "reporter"]
    assert [t.first for t in at[n - 1 : n + 2]] == [True, False, False]
    wrong = marks(key, attempt.replace("court reporter", "court recorder"))
    assert wrong == [("misspelled", "reporter", "recorder")]


def test_another_speaker_is_one_error_even_with_the_line_breaks_lost():
    key = "Q. Is it so?\nMR. HALE: Objection.\nTHE COURT: Overruled.\nA. It is."
    attempt = key.replace("MR. HALE", "MS. ROSS").replace("THE COURT", "THE CLERK")
    for gap in ("\n", " "):
        found = marks(key, gap.join(attempt.split("\n")))
        assert [m[0] for m in found] == ["speaker", "speaker"], found
        assert marks(key, gap.join(attempt.split("\n")), WORDS) == []


def test_only_words_joined_by_a_hyphen_are_marked_as_joined():
    tokens = tokenize("Q. Is my co-worker well-to-do - or not -- today?\nA. He-")
    assert [t.text for t in tokens if t.hyphen] == ["co", "well", "to"]


# --- line numbers ----------------------------------------------------------------------------
def test_line_numbers_start_over_on_every_short_page():
    text = "\n".join(
        f"Q. Was car {w} there?" for w in "red blue green black white gray".split() * 2
    )
    for style in ("{}) {}", "{}. {}", "{}: {}"):
        assert clean(numbered(text, style, page=3)) == (text, True)


def test_numbers_that_do_not_count_up_are_the_students_words():
    text = "12. Main\n4. Elm\n19. Oak\n7. Pine\n3. Birch"
    assert clean(text) == (text, False)


def test_every_fifth_line_numbered_keeps_the_students_own_numbers():
    words = [
        f"{w} {x} street"
        for x in ("north", "south", "east", "west", "old", "new")
        for w in ("Elm", "Oak", "Pine", "Main", "Park", "Lake", "Hill", "Mill", "High")
    ]
    words[2] = "5 men came"  # on line 3
    shown = {1, 5, 10, 15, 20, 25}
    attempt = "\n".join(
        f"{n % 25 or 25:>2}  {ln}" if (n % 25 or 25) in shown else f"    {ln}"
        for n, ln in enumerate(words, 1))  # fmt: skip
    text, found = clean(attempt)
    assert found and [ln.strip() for ln in text.split("\n")] == words
    # three numbers that happen to be on the right lines, or five in two pages, aren't line numbers
    words[2] = "Main north street"
    for right in ((1, 5, 10), (1, 5, 10, 15, 20)):
        few = "\n".join(f"{n}  {ln}" if n in right else ln for n, ln in enumerate(words, 1))
        assert clean(few) == (few, False)
    # nor are as many on the wrong ones
    wrong = "\n".join(f"10  {ln}" if n % 5 == 3 else ln for n, ln in enumerate(words, 1))
    assert clean(wrong) == (wrong, False)


def test_margin_numbers_on_lines_of_their_own_go_past_a_page_and_stop_at_25():
    lines = [f"Was it the {w} car" for w in "red blue green black white gray pink".split()] * 5
    attempt = "\n".join(f"{n % 25 + 1}\n{ln}" for n, ln in enumerate(lines))
    assert clean(attempt) == ("\n".join(lines), True)
    past = "\n".join(f"{n}\n{ln}" for n, ln in enumerate(lines, 20))  # 26, 27, ...: no margin
    assert clean(past) == (past, False)
    two = "How many?\n1\nAnd then?\n2"
    assert clean(two) == (two, False)
    answers = "\n".join([*lines[:9], "1", *lines[9:18], "2", *lines[18:27], "3"])  # one in ten
    assert clean(answers) == (answers, False)


def test_bullets_written_as_the_letter_o():
    key = "Q. Where were you?\nA. At home.\nQ. Alone?\nA. Yes."
    perfect(key, "\n".join(f"o\t{ln}" for ln in key.split("\n")))
    once = "He sang\no Canada\nat the\nball game"
    assert clean(once)[0] == once


# --- timecodes -------------------------------------------------------------------------------
def test_times_the_student_wrote_at_the_start_of_lines_stay():
    lines = ["We got up at", "9:15 that day.", "We ate at", "10:30 or so.", "We left at",
             "11:45 and then", "drove home."]  # fmt: skip
    text = "\n".join(lines)
    assert clean(text) == (text, False)
    two = "10:15:32 was the time.\nThe next call was at\n10:15:40 exactly."
    assert clean(two) == (two, False)
    down = "11:45 we ate.\n10:30 we slept.\n9:15 we left.\n8:00 we rose."  # not a clock running
    assert clean(down) == (down, False)


def test_a_few_timecodes_are_enough_when_they_only_go_up():
    text = "\n".join(f"Was it the {w} car?" for w in "red blue green black white gray".split())
    lines = text.split("\n")
    for n, t in ((0, "10:15:32"), (2, "10:15:40"), (5, "10:16:01")):
        lines[n] = f"{t}  {lines[n]}"
    assert clean("\n".join(lines)) == (text, True)


# --- pages -----------------------------------------------------------------------------------
def dictated(n=70):
    words = "red blue green black white brown gray pink".split()
    return [f"was the {words[i % 8]} car on {words[i // 8 % 8]} street" for i in range(n)]


def pages(lines, top=None, bottom=None, size=25, gap="\n"):
    out = []
    for p, at in enumerate(range(0, len(lines), size), 1):
        out.append("\n".join([*(t.format(p) for t in top or ()), *lines[at : at + size],
                              *(b.format(p) for b in bottom or ())]))  # fmt: skip
    return gap.join(out)


def test_page_numbers_go_only_where_pages_have_them():
    lines = dictated()
    for top in ("{}", "Page {}", "- {} -", "Page {} of 3"):
        for gap in ("\n", "\n\f"):
            assert clean(pages(lines, [top], gap=gap))[0].split() == " ".join(lines).split(), top
    # a number on a line of its own inside a page is an answer
    inside = [*lines[:10], "12", *lines[10:]]
    assert clean(pages(inside, gap="\n\f"))[0].split("\n").count("12") == 1
    # so are 1 and 2 a few lines apart, and a 1 with no 2 a page later
    assert clean(pages(lines[:50], ["{}"]))[0].split("\n") == lines[:50]
    for said in (
        {3: "1", 9: "2"},
        {12: "1", 18: "2"},
        {3: "1", 40: "1"},
        {3: "1"},
        {3: "1", 40: "3"},
        {3: "2", 40: "3"},
    ):
        text = "\n".join(said.get(n, ln) for n, ln in enumerate(lines))
        assert clean(text)[0] == text, said


def test_the_number_of_an_only_page():
    for head in ("Page 1", "Page 1 of 1", "Page 2 of 7"):
        assert clean(f"{head}\nWhere were you\nAt home")[0] == "Where were you\nAt home"
        assert clean(f"Where were you\nAt home\n{head}")[0] == "Where were you\nAt home"
    for said in ("12\nWhere were you\nAt home", "How many\n12", "Turn to\nPage 2\nof it",
                 "I lost\nPage 7"):  # fmt: skip
        assert clean(said)[0] == said


def test_heads_and_feet_on_two_pages_or_two_lines():
    two = dictated(50)
    head = ["Hale - Direct Examination    {}", "Case No. 12-345"]
    for top, bottom in ((head[:1], None), (head, None), (None, head[:1]), (None, head),
                        (head, ["Acme Reporting  (555) 123-4567"])):  # fmt: skip
        assert clean(pages(two, top, bottom, gap="\n\f"))[0].split() == " ".join(two).split()


def test_a_head_missing_from_one_page_of_many_still_goes():
    lines = dictated(200)
    text = pages(lines, ["Hale - Direct    {}"], gap="\n\f").split("\f")
    text[3] = text[3].split("\n", 1)[1]
    assert clean("\f".join(text))[0].split() == " ".join(lines).split()
    # on a few of them, it's what was said there
    text = pages(lines, gap="\n\f").split("\f")
    for n in (1, 3, 4, 6, 7):
        text[n] = "Room 12 - the lab\n" + text[n]
    assert clean("\f".join(text))[0].count("Room 12 - the lab") == 5
    # and where the others have the head, a page can start with something else
    text = pages(lines, ["Hale - Direct    {}"], gap="\n\f").split("\f")
    text[3] = text[3].replace("Hale - Direct    4", "Room 12 - the lab")
    assert "Room 12 - the lab" in clean("\f".join(text))[0]


@pytest.mark.parametrize(
    "said", ["room 12 - the lab", "Q. is it room 12", "THE COURT: room 12", "Mr. Hale - room 12"]
)
def test_words_that_read_like_dictation_stay_at_the_top_of_every_page(said):
    for gap in ("\n", "\n\f"):
        text = pages(dictated(75), [said], gap=gap)
        assert clean(text)[0].count(said) == 3


def test_a_title_in_plain_words_goes_only_from_three_pages_up():
    lines = dictated(75)
    titled = pages(lines, ["Jane Doe Direct"], gap="\n\f")
    assert "Jane Doe" not in clean(titled)[0]
    assert clean(pages(lines[:50], ["Jane Doe Direct"], gap="\n\f"))[0].count("Jane Doe") == 2


def test_heads_without_page_breaks_a_page_apart():
    lines = dictated(70)
    for size in (22, 25, 28):
        attempt = pages(lines, None, ["Acme Reporting  (555) 123-4567"], size=size)
        assert clean(attempt)[0].split("\n") == lines
    # twice, or not a page apart: dictated
    for text in (pages(lines[:50], ["Room 12 - the lab"]), pages(lines, ["Jane Doe Direct"]),
                 pages(lines, ["Room 12 - the lab"], size=10)):  # fmt: skip
        assert clean(text)[0] == text


# --- Q, A, and speakers ----------------------------------------------------------------------
def test_a_speaker_on_a_wrapped_line_after_a_colon_or_a_sentence():
    for before in ("He said this:", "It was late.", "Who was it?", ""):
        tokens = tokenize(f"{before}\nThe witness: sit down.")
        assert [t.text for t in tokens if t.designation] == ["The witness"], before
    tokens = tokenize("I told\nthe witness: sit down.")
    assert not any(t.designation for t in tokens)


def test_a_wrapped_a_is_an_article_only_where_a_line_can_go_on():
    def designations(text):
        return [t.text for t in tokenize(text) if t.designation]

    assert designations("Q. Did you see\nA man come in?\nA. Yes.") == ["Q", "A"]
    assert designations("Q. Did you see\nA 1985 Ford?\nA. Yes.") == ["Q", "A"]
    assert designations("Q. Did you go?\nA No.\nQ. Why?") == ["Q", "A", "Q"]
    assert designations("Q. Did you go?\nA I did.\nQ. Why?") == ["Q", "A", "Q"]
    assert designations("Q. Was it late\nA Yes it was.\nQ. Why?") == ["Q", "A", "Q"]
    assert designations("Q. Who came?\nA. A friend.\nA neighbor too.") == ["Q", "A"]
    assert designations("A lot of people came. A verdict came.") == []
    # a question or an answer goes on, whatever the next word looks like
    assert designations("Q. Did you see\nA Ford truck?\nA. Yes.") == ["Q", "A"]
    assert designations("Q. Tell us of the fire.\nA neighbor called you?\nA. Yes.") == ["Q", "A"]
    assert designations("Q. Who?\nA. I saw\nA 1985 Ford there.\nQ. Why?") == ["Q", "A", "Q"]
    assert designations("Q. Who came?\nA neighbor did.\nQ. Why?") == ["Q", "A", "Q"]
    assert designations("Q. Where? A. Home. Q. Did you see\nA man come in? A. Yes.") == [*"QAQA"]


def test_an_a_is_an_answer_without_any_question_only_when_marked_clearly():
    def designations(text):
        return [t.text for t in tokenize(text) if t.designation]

    assert designations("A. I was home.\nA: Alone.") == ["A", "A"]  # the Q's were missed
    assert designations("a. the house\na. the car") == []
    assert designations("A) the house\nA  verdict\nA- plus") == []
    assert designations("q who came?\na lee did.\nq why") == ["q", "a", "q"]
    assert designations("Q. Who came with\na man?\nA. Lee.") == ["Q", "A"]


def test_an_abbreviations_period_is_its_own():
    got = {
        t.text: t.after for t in tokenize("Mr. Lee, Jr., saw Dr. Yu vs. Inc.. He left no. No. 5.")
    }
    assert got["Mr."] == got["Dr."] == got["vs."] == "" and got["Jr."] == ","
    assert got["Inc."] == "." and got["no"] == "." and got["No."] == ""
    perfect("A. Exhibit No. 5, from Dr. Lee.", "A. Exhibit No.5, from Dr.Lee.")
    assert [t.text for t in tokenize("No: 5 vs: 6")] == ["No", "5", "vs", "6"]


@pytest.mark.parametrize(
    ("key", "attempt", "n"),
    [
        ("A. J.P. Morgan called.", "A. J.P., Morgan called.", 0),
        ("A. Then J.P. Morgan called.", "A. Then J. P. Morgan called.", 0),
        ("J.P. Morgan called.", "J. P. Morgan called.", 0),
        ("A. J.P.T. Morgan called.", "A. J. P. T. Morgan called.", 0),
        ("A. J.P. Morgan called.", "A. J. P. T. Morgan called.", 1),
        ("Q. Who?\nA. A. Smith.\nQ. A.A.?", "Q. Who? A. A. Smith. Q. A.A.?", 0),
        ("Q. Was it J.P.T.?\nA. Yes.", "Q. Was it J. P. T.?\nA. Yes.", 0),
        ("A. We saw J.P.T.\nQ. Who?", "A. We saw J. P. T.\nQ. Who?", 0),
    ],
)  # fmt: skip
def test_initials_however_they_are_spaced(key, attempt, n):
    assert len(marks(key, attempt, WORDS)) == n, marks(key, attempt, WORDS)
    assert n or not marks(key, attempt, Rules(punctuation="all"))


def test_an_answer_before_an_initial_when_the_line_breaks_and_the_qs_are_lost():
    key = "Q. Who did?\nA. J. Smith did.\nQ. Was it A.J. himself?"
    attempt = "Who did? A. J. Smith did. Was it A. J. himself?"
    assert [m[0] for m in marks(key, attempt)] == ["speaker", "speaker"]  # the two Q's
    assert marks(key, attempt, WORDS) == []


@pytest.mark.parametrize(
    ("key", "attempt", "n"),
    [
        ("A. It is V-A-N.", "A. It is VAN.", 0),  # three letters are enough
        ("A. It is V-A-N-C-E, sir.", "A. It is VANCE, sir.", 0),
        ("A. V-A-N-C-E. H-A-L-E.", "A. VANCE. HALE.", 0),
        ("A. Vance, V-A-N-C-E.", "A. VANCE, VANCE.", 0),
        ("A. It is an I-D.", "A. It is an ID.", 0),
    ],
)
def test_names_spelled_letter_by_letter(key, attempt, n):
    assert len(marks(key, attempt, WORDS)) == n, marks(key, attempt, WORDS)


@pytest.mark.parametrize(
    ("key", "attempt", "error"),
    [
        # one A for the key's two: the answer's is missing, or the word
        ("Q. Who?\nA. A man.", "Q. Who? A man.", "answer"),
        ("Q. Who?\nA. A man.", "Q. Who?\nA man.", "answer"),
        ("Q. Who?\nA. A man.", "Q. Who? A. Man.", "word"),
        ("Q. Who?\nA. A man.", "Q. Who? A: man.", "word"),
        ("A. A man came.", "A man came.", "answer"),
        ("A. A man came.", "A. Man came.", "word"),
        ("Q. Exhibit A?\nA. Yes.", "Q. Exhibit?\nA. Yes.", "word"),
        ("Q. Exhibit A?\nA. Yes.", "Q. Exhibit? A. Yes.", "word"),
        ("Q. Exhibit A?\nA. Yes.", "Q. Exhibit A?\nYes.", "answer"),
        ("Q. Exhibit A?\nA. Yes.", "Q. Exhibit A? Yes.", "answer"),
        ("Q. Was it plan A?\nA. A plan, yes.", "Q. Was it plan?\nA. A plan, yes.", "word"),
        ("Q. Was it plan A?\nA. A plan, yes.", "Q. Was it plan A? A plan, yes.", "answer"),
        ("Q. Was it plan A?\nA. A plan, yes.", "Q. Was it plan A? A. Plan, yes.", "word"),
    ],
)  # fmt: skip
def test_one_a_written_for_two_is_the_one_it_looks_like(key, attempt, error):
    missing = ("speaker" if error == "answer" else "dropped", "A", "")
    assert marks(key, attempt) == [missing]
    assert marks(key, attempt, WORDS) == ([] if error == "answer" else [missing])


def test_a_speaker_broken_over_two_lines():
    key = "BY MR. HALE:\nQ. Is that the court?\nA. Yes.\nTHE COURT: Go on.\nMR. HALE: I will."
    for attempt in (key.replace("BY MR", "BY\nMR"), key.replace("THE COURT:", "THE\nCOURT:"),
                    key.replace("\nMR. HALE:", "\nMR.\nHALE:")):  # fmt: skip
        perfect(key, attempt)
    left_out = key.replace("BY MR. HALE:\n", "MR. HALE:\n")
    assert [m[0] for m in marks(key, left_out)] == ["speaker"]


def test_a_speaker_without_a_colon_is_one_only_where_it_is_set_apart():
    key = ("THE COURT: Sustained.\nQ. Did you see the court today?\nA. The court was closed.\n"
           "MR. HALE: Objection.\nTHE COURT: I see.")  # fmt: skip
    for attempt in (key.replace("COURT: ", "COURT\n"), key.replace("COURT: ", "COURT  "),
                    key.replace("COURT: ", "COURT. "), key.replace("COURT: ", "COURT "),
                    key.replace("THE COURT: ", "The Court  "),
                    key.replace("THE COURT: ", "Court: "),
                    key.replace("\n", " ").replace("COURT:", "COURT"),
                    key.replace("MR. HALE:", "Hale:")):  # fmt: skip
        perfect(key, attempt)
    # the words stay words: leaving them out is two errors, not a missing speaker
    left_out = key.replace("The court was closed", "Was closed")
    assert [m[0] for m in marks(key, left_out, WORDS)] == ["dropped", "dropped"]


# --- contractions and numbers ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("short", "ways"),
    [
        ("I'm", ["I am"]),
        ("they're", ["they are"]),
        ("we've", ["we have"]),
        ("she'll", ["she will", "she shall"]),
        ("it'd", ["it would", "it had"]),
        ("there's", ["there is", "there has"]),
        ("didn't", ["did not"]),
        ("can't", ["cannot", "can not"]),
        ("won't", ["will not"]),
        ("let's", ["let us"]),
    ],
)
def test_contractions_written_out_are_one_difference_exams_count(short, ways):
    for way in ways:
        for key, attempt in ((short, way), (way, short)):
            found = marks(f"A. Then {key} go.", f"A. Then {attempt} go.")
            assert [m[0] for m in found] == ["contraction"], (key, attempt)
            assert marks(f"A. Then {key} go.", f"A. Then {attempt} go.", WORDS) == []
    assert marks(f"A. Then {short} go.", "A. Then he was go.", WORDS)


def values(words):
    return {n.value for n in number_values(words.split())}


def test_numbers_in_scales_and_hours_the_student_can_write_either_way():
    assert values("five hundred thousand") == {"500000"}
    assert values("two million three hundred thousand") == {"2300000"}
    assert values("2.5 thousand") == {"2500"} and values("0.0005 thousand") == {"0.5"}
    assert values("1st million") == values("5% million") == values("2 five") == set()
    assert values("five hundred and hundred") == values("thousand million") == set()
    assert values("twelve dollars and zero cents") == {"12.00"}
    assert values("twelve dollars and ninety nine cents") == {"12.99"}
    assert values("twelve dollars and one hundred cents") == set()
    assert values("12 dollars and 5 cents") == {"12.05"}
    assert values("one dollar five cents") == {"1.05"}
    assert values("five six cents") == values("dollars and five cents") == set()
    assert values("zero point nine") == {"0.9"} and values("one point ten") == set()
    assert values("one point") == set()
    assert values("ten oh five") == {"10:05", "1005"}  # a time or a room
    assert values("one o'clock") == {"1:00"} and values("12 o'clock") == {"12:00"}
    assert values("five six o'clock") == values("1st o'clock") == set()


def test_a_whole_hour_is_the_bare_number_only_with_am_or_pm():
    for hour, word in (("1:00", "one"), ("7:00", "seven"), ("12:00", "twelve")):
        perfect(f"A. At {hour} a.m. we left.", f"A. At {word} a.m. we left.")
        perfect(f"A. At {word} a.m. we left.", f"A. At {hour} a.m. we left.")
        assert len(marks(f"A. At {hour} we left.", f"A. At {word} we left.", WORDS)) == 1
    for wrong in ("eight", "$7", "7th", "7:30"):
        assert len(marks("A. At 7:00 a.m. we left.", f"A. At {wrong} a.m. we left.", WORDS)) == 1
    assert len(marks("A. At 13:00 p.m.", "A. At thirteen p.m.", WORDS)) == 1


# --- found while going through the survivors (2026-12-31) ------------------------------------
@pytest.mark.parametrize(
    ("digits", "words", "wrong"),
    [
        ("100", "a hundred", "a thousand"),
        ("125", "a hundred and twenty-five", "a hundred and thirty-five"),
        ("$100", "a hundred dollars", "a thousand dollars"),
        ("$1 million", "a million dollars", "a billion dollars"),
        ("$1.2 million", "one point two million dollars", "one point three million dollars"),
        ("$2 trillion", "two trillion dollars", "two billion dollars"),
        ("0.08", "point oh eight", "point eight"),
        (".08", "point zero eight", "point eight"),
        (".5", "point five", "five"),
        ("2 1/2", "two and a half", "three and a half"),
        ("2½", "two and a half", "two and a quarter"),
        ("3/4", "three-quarters", "two-thirds"),
        ("1/3", "one third", "one fourth"),
        ("$2.5 million", "two and a half million dollars", "three and a half million dollars"),
        ("3 1/2%", "three and a half percent", "four and a half percent"),
        ("1990s", "nineteen nineties", "nineteen eighties"),
        ("1990's", "1990s", "1980s"),
        ("1800s", "eighteen hundreds", "seventeen hundreds"),
        ("911", "nine one one", "nine one two"),
        ("200th", "two hundredth", "two hundred second"),
        ("1000th", "one thousandth", "one hundredth"),
    ],
)
def test_numbers_people_say_in_testimony_are_written_either_way(digits, words, wrong):
    say = "A. It was {} there.".format
    perfect(say(digits), say(words))
    perfect(say(words), say(digits))
    assert marks(say(digits), say(wrong), WORDS) and marks(say(wrong), say(digits), WORDS)


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("two hundredth", "102nd"),  # was read as 2 + 100
        ("one third", "4th"),
        (".5", "5"),  # was the same number with a period before it
        ("a hundred", "one hundred"),
        ("two and a half", "two and one half"),
        ("three quarters", "three fourths"),
        ("1990s", "1990"),
        ("the nineties", "the 1990s"),
    ],
)
def test_numbers_that_only_look_alike_are_one_error(said, written):
    say = "A. It was {} there.".format
    assert len(marks(say(said), say(written), WORDS)) == 1
    assert len(marks(say(written), say(said), WORDS)) == 1


def test_a_decimal_point_is_not_the_end_of_a_sentence():
    text = "A. His level was .12 then. It cost $.50, or .5 percent."
    tokens = tokenize(text)
    assert [t.text for t in tokens if t.text[-1].isdigit()] == [".12", "$.50", ".5"]
    assert [t.text for t in tokens if "." in t.after] == ["then", "percent"]


def test_a_caliber_is_said_without_its_point():
    key = "Q. Was it a .45-caliber pistol?\nA. No, a .38 Special."
    for attempt in (key.replace(".45", "45").replace(".38", "38"),
                    key.replace(".45", "forty-five").replace(".38", "thirty-eight")):  # fmt: skip
        perfect(key, attempt)
    assert len(marks(key, key.replace(".45", ".22"), WORDS)) == 1


def test_dates_and_lists_with_slashes_are_still_separate_numbers():
    for key, attempt in (("On 1/2/2020 he left.", "On 1-2-2020 he left."),
                         ("On 9/11 he left.", "On 9-11 he left.")):  # fmt: skip
        perfect(key, attempt)


@pytest.mark.parametrize(
    ("short", "full"),
    [
        ("John's gone", "John is gone"),
        ("everybody's left", "everybody has left"),
        ("the doctor'll see", "the doctor will see"),
        ("how'd he get in", "how did he get in"),
        ("who'd he see", "who did he see"),
        ("there've been", "there have been"),
        ("how're they", "how are they"),
        ("oughtn't go", "ought not go"),
        ("shouldn't've gone", "shouldn't have gone"),
    ],
)
def test_any_contraction_written_out_is_one_difference(short, full):
    """Exams count it once, as a contraction; it was a wrong word and an added one."""
    for key, attempt in ((short, full), (full, short)):
        assert [m[0] for m in marks(f"Q. Well, {key}?", f"Q. Well, {attempt}?")] == ["contraction"]
        assert marks(f"Q. Well, {key}?", f"Q. Well, {attempt}?", WORDS) == []


def test_words_that_are_no_contraction_of_each_other_still_count():
    for key, attempt in (("I'd go.", "I did go."), ("Let's go.", "Let is go."),
                         ("John's gone.", "John was gone."), ("The cars stop.", "The car is stop."),
                         ("John's gone.", "Tom is gone.")):  # fmt: skip
        assert len(marks(key, attempt, WORDS)) >= 2, attempt


def test_a_clock_in_the_margin_past_one_oclock_or_with_am_and_pm():
    lines = [f"Was it the {w} car?" for w in "red blue green black white gray pink tan".split()]
    text = "\n".join(lines)
    for start, style in ((12 * 60 + 57, "{}:{:02d}  {}"), (23 * 60 + 57, "{}:{:02d}  {}"),
                         (600, "{}:{:02d} AM  {}"), (600, "[{}:{:02d} a.m.]  {}"),
                         (600, "{}:{:02d}:12 a.m.  {}"), (600, "{}:{:02d}:12 pm  {}")):  # fmt: skip
        hours = 24 if start > 1000 else 12
        timed = []
        for n, ln in enumerate(lines):
            h, m = divmod(start + n, 60)
            timed.append(style.format(h % hours or (12 if hours == 12 else 0), m, ln))
        assert clean("\n".join(timed)) == (text, True), timed[0]


def test_page_numbers_at_the_foot_of_a_short_last_page():
    lines = dictated(57)
    for foot in ("{}", "- {} -", "Page {}"):
        assert clean(pages(lines, None, [foot]))[0].split() == " ".join(lines).split(), foot
    assert clean(pages(lines[:30], None, ["- {} -"]))[0].split() == " ".join(lines[:30]).split()
    # a last answer that happens to be the next number isn't one
    said = [*lines[:30], "1", *lines[30:35], "2"]
    assert clean("\n".join(said))[0].split("\n") == said


def test_the_number_of_an_only_page_in_capitals_or_dashes():
    for head in ("PAGE 1", "PAGE 1 OF 1", "- 1 -"):
        assert clean(f"{head}\nWHERE WERE YOU\nAT HOME")[0] == "WHERE WERE YOU\nAT HOME"
    for foot in ("PAGE 1 OF 1", "- 1 -"):
        assert clean(f"WHERE WERE YOU\nAT HOME\n{foot}")[0] == "WHERE WERE YOU\nAT HOME"
    said = "WOULD YOU TURN TO\nPAGE 1"
    assert clean(said)[0] == said


def test_a_line_said_three_times_is_not_a_running_head():
    """It went if only the second gap was shorter than the first, wherever it was said."""
    lines = dictated(70)
    said = [*lines[:5], "October 12, 2020", *lines[5:40], "October 12, 2020", *lines[40:45],
            "October 12, 2020", *lines[45:]]  # fmt: skip
    assert clean("\n".join(said))[0].split("\n") == said


def test_single_quotation_marks_are_not_apostrophes():
    """Quotation marks are never graded; "stop'" was a misspelling of "stop"."""
    plain = "A. He said stop twice, and I said don't go on, and she said yes. I left."
    for quoted in (plain.replace("stop", "'stop'").replace("don't go on", "'don't go on'"),
                   plain.replace("don't go on,", "‘don’t go\non,’").replace("yes", "'yes'"),
                   plain.replace("don't go on", "'don't\ngo on'")):  # fmt: skip
        perfect(plain, quoted)
        perfect(quoted, plain)
    # a possessive's apostrophe still counts, in a quotation or not
    for key in ("A. The boys' car was there.", "A. She said 'the boys' car is here' to me.",
                "A. Get 'em to the boys' car.", "A. I said 'yes' in the boys' car."):  # fmt: skip
        perfect(key, key)
        assert len(marks(key, key.replace("boys'", "boys"), WORDS)) == 1, key
