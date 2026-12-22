"""Scoring fixes from the bug hunt of 2026-11-22: long takes, transpositions across turns,
"alright", ordinals in dates, the score shown at the pass mark, where a dropped first word
is shown, and the "wrong answer key" note."""

import importlib
import random

import pytest

from steno_dictation.grading import PRESETS, grade
from steno_dictation.grading.grade import percent

gm = importlib.import_module("steno_dictation.grading.grade")

EXAM = PRESETS["exam"]
WORDS = PRESETS["words"]


def errors(key, attempt, rules=EXAM):
    return grade(key, attempt, rules).errors


_QA = [
    "Q. Where were you on the night of the fire?",
    "A. I was at home with my sister.",
    "Q. Did you see anyone near the building?",
    "A. No, I didn't see anyone at all.",
    "Q. What time did you go to bed?",
    "A. About eleven, maybe a little after.",
]


@pytest.mark.parametrize("stop_early", [False, True])
def test_long_takes_use_the_same_search_as_short_ones(monkeypatch, stop_early):
    """Past the full table's size, a banded search: same result as the full one, never
    difflib's (which paired repeated passages with the wrong copy: thousands of errors)."""
    rnd = random.Random(5)
    key_lines = _QA * 40  # testimony re-asks the same questions
    att = []
    for line in key_lines:
        words = line.split(" ")
        r = rnd.random()
        if r < 0.03:
            continue
        if r < 0.3:
            words[rnd.randrange(2, len(words))] = "zzzq"
        att.append(" ".join(words))
    if stop_early:
        att = att[: len(att) // 2]
    key, attempt = "\n".join(key_lines), "\n".join(att)
    full = grade(key, attempt, WORDS)
    calls = []
    real = gm._banded_pairs
    monkeypatch.setattr(gm, "_FULL_CELLS", 1000)
    monkeypatch.setattr(gm, "_BAND", 40)
    monkeypatch.setattr(gm, "_banded_pairs", lambda *a: calls.append(1) or real(*a))
    banded = grade(key, attempt, WORDS)
    assert calls
    assert banded.errors == full.errors
    assert [(m.kind, m.key_span) for m in banded.marks] == [(m.kind, m.key_span) for m in
                                                            full.marks]  # fmt: skip


def test_a_take_too_long_even_for_the_banded_search_is_still_graded(monkeypatch):
    """Hours of dictation: difflib pairs the words then (never seen on a real transcript)."""
    key = "\n".join(_QA * 5)
    attempt = key.replace("sister", "brother", 1).replace("building", "house", 1)
    banded = []
    real = gm._banded_pairs
    monkeypatch.setattr(gm, "_FULL_CELLS", 100)
    monkeypatch.setattr(gm, "_BANDED_CELLS", 100)
    monkeypatch.setattr(gm, "_banded_pairs", lambda *a: banded.append(real(*a)) or banded[-1])
    g = grade(key, attempt, WORDS)
    assert banded == [None]  # it gave up
    assert g.errors == 2 and {m.kind for m in g.marks} == {"wrong"}


def test_a_word_dropped_in_the_question_and_added_in_the_answer_is_two_errors():
    key = "Q. Did you go there and see him?\nA. Yes, I went to the house on Main Street."
    attempt = "Q. Did you go there see him?\nA. Yes, I went to the house and on Main Street."
    assert [m.kind for m in grade(key, attempt, WORDS).marks if m.counted] == ["dropped",
                                                                               "added"]  # fmt: skip
    # within a sentence it's still one word out of order
    assert errors("Then when he started", "When he then started", WORDS) == 1
    assert errors("I saw the red car today.", "I saw the car today red.", WORDS) == 1


def test_alright_for_all_right_is_one_error():
    marks = grade("THE COURT: All right.", "THE COURT: Alright.").marks
    assert [m.kind for m in marks if m.counted] == ["split"]
    assert errors("THE COURT: Alright.", "THE COURT: All right.") == 1


@pytest.mark.parametrize(
    ("key", "attempt"),
    [
        ("It was the 14th of October.", "It was the 14 of October."),
        ("It was October the 14th.", "It was October the 14."),
        ("It was October 14th.", "It was October 14."),
    ],
)
def test_ordinal_or_cardinal_in_a_date_either_side_of_the_month(key, attempt):
    assert errors(key, attempt) == 0
    assert errors(attempt, key) == 0


def test_score_never_shows_a_pass_mark_it_did_not_reach():
    assert percent(94.99) == "94.9"
    assert percent(95.0) == "95.0"
    assert percent(100.0) == "100.0"
    assert percent(0.0) == "0.0"
    from steno_dictation.grading.view import score_line

    vocab = [a + b + c for a in "bdfgk" for b in "aeiou" for c in "lmnprst"][:100]
    key = " ".join(vocab)
    attempt = " ".join(w if n % 20 else "zzz" for n, w in enumerate(vocab))  # 5 wrong
    g = grade(key, attempt, WORDS, words=99.6)  # 4 allowed: 94.98%, not passed
    assert not g.passed
    assert score_line(g).startswith("94.9%, not passed yet")


def test_a_dropped_first_word_is_shown_where_its_sentence_starts():
    g = grade("I went home.\nThen I slept.", "I went home.\nI slept.")
    (m,) = [m for m in g.marks if m.counted]
    assert m.kind == "dropped"
    assert m.attempt_span[0] == g.attempt.index("I slept")


def test_stopping_early_is_not_taken_for_the_wrong_answer_key():
    key = "\n".join(_QA * 10)
    half = "\n".join((_QA * 10)[:30])
    assert not any("answer key" in n for n in grade(key, half).notes)
    other = "\n".join(f"A. Something else entirely, number {n}." for n in range(30))
    assert any("answer key" in n for n in grade(key, other).notes)
