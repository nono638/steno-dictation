"""Finding the recording a transcript was written from (``grading.match``, 2026-12-24)."""

import os
import random
import re

import pytest

from steno_dictation.grading.match import Candidate, Matcher, fingerprint, overlap

THINGS = """ladder van invoice dock radio door brake cup ledger window forklift bandage camera
receipt fence tractor violin helmet statue boiler anchor carpet lantern pump basket telescope
mirror saddle turbine envelope piano kettle orchard ferry quarry chimney compass blanket""".split()
KINDS = """gray broken heavy borrowed silver narrow painted rusty wooden empty striped cheap
second leaking folded antique plastic frozen crooked spare""".split()
DID = """opened carried repaired photographed measured forgot delivered inspected weighed cleaned
replaced signed hid polished counted dropped rented labeled burned found""".split()
WHERE = """bakery bridge garage clinic pier library station stadium cellar farmhouse courthouse
museum hangar kitchen harbor chapel""".split()
SAID = ("I don't recall that.", "Not that I saw.", "That's correct.", "Yes, more than once.",
        "I would have to check.", "It was dark by then.")  # fmt: skip
ASKED = ("Do you recall whether you {}?", "Is it fair to say that you {}?", "When you {}, was "
         "anyone with you?", "Who asked if you {}?", "What time was it when you {}?")  # fmt: skip


def script(seed: int, lines: int = 60) -> str:
    """An invented Q&A. Scripts share their stock phrases, as real ones do."""
    r = random.Random(seed)

    def did():
        return (f"{r.choice(DID)} the {r.choice(KINDS)} {r.choice(THINGS)} near the "
                f"{r.choice(WHERE)}")  # fmt: skip

    out = []
    for _ in range(lines):
        out.append("Q. " + r.choice(ASKED).format(did()))
        out.append(f"A. {r.choice(SAID)} My {r.choice(('sister', 'manager', 'neighbor'))} {did()}.")
    return "\n".join(out) + "\n"


def poorly(text: str, wrong: float, seed: int = 0) -> str:
    """``text`` with this share of its words changed, dropped, or doubled."""
    r = random.Random(seed)
    vocab = [*THINGS, *KINDS, *DID, *WHERE, "the", "you", "was", "that"]
    out = []
    for word in re.findall(r"\S+|\n", text):
        x = r.random() if word != "\n" else 1
        if x < wrong * 0.6:
            out.append(r.choice(vocab))
        elif x >= wrong * 0.8:
            out.append(word if x >= wrong else f"{word} {r.choice(vocab)}")
    return " ".join(out)


@pytest.fixture
def keys(tmp_path):
    """Six recordings' answer keys, as candidates "0" to "5"; "0" is the oldest."""
    out = []
    for n in range(6):
        f = tmp_path / f"{n} answer key.txt"
        f.write_text(script(n), encoding="utf-8")
        out.append(Candidate(str(n), f, made=float(n)))
    return out


@pytest.mark.parametrize("wrong", [0, 0.1, 0.3, 0.5])
def test_a_poor_transcript_still_finds_its_recording(keys, wrong):
    for n in range(6):
        m = Matcher().find(poorly(script(n), wrong, seed=n), keys, selected="0")
        assert m is not None and m.id == str(n), (n, wrong, m)


def test_scripts_with_the_same_start_fit_equally_until_they_part(tmp_path):
    lines, other = script(1).split("\n"), script(2).split("\n")
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("\n".join(lines[:100]), encoding="utf-8")
    b.write_text("\n".join(lines[:70] + other[:30]), encoding="utf-8")
    both = [Candidate("a", a), Candidate("b", b)]
    m = Matcher().find("\n".join(lines[:60]), both, selected="b")
    assert m.id == "b" and m.same == ("a",)
    assert Matcher().find("\n".join(lines[:80]), both, selected="b").id == "a"
    mixed = "\n".join(lines[70:80] + other[:10])  # some of each: not clear
    assert Matcher().find(mixed, both) is None


@pytest.mark.parametrize("wrong", [0, 0.1, 0.3])
def test_the_first_tenth_of_a_transcript_is_never_matched_to_another(keys, wrong):
    found = []
    for n in range(6):
        for seed in range(5):
            start = "\n".join(script(n).split("\n")[:12])
            m = Matcher().find(poorly(start, wrong, seed), keys)
            assert m is None or m.id == str(n), (n, seed, m)
            found.append(m is not None)
    assert sum(found) >= 0.8 * len(found)


def test_a_transcript_of_none_of_them_matches_nothing(keys):
    for seed in range(50, 60):
        assert Matcher().find(script(seed), keys) is None


def test_too_few_words_say_nothing(keys):
    assert Matcher().find("Q. Do you recall whether you opened the gray ladder?", keys) is None
    assert Matcher().find("", keys) is None
    assert Matcher().find(script(1), []) is None


def test_line_numbers_capitals_and_labels_dont_matter(keys):
    lines = script(3).upper().splitlines()
    numbered = "\n".join(f"{n % 25 + 1:2}  {ln}" for n, ln in enumerate(lines))
    assert Matcher().find(numbered, keys).id == "3"
    assert overlap(fingerprint("Q. He left.\nA. Yes."), fingerprint("he left yes")) == 1.0


def test_recordings_of_one_script_keep_the_picked_one_then_the_jobs_then_the_newest(tmp_path):
    f = tmp_path / "k.txt"
    f.write_text(script(1), encoding="utf-8")
    other = tmp_path / "o.txt"
    other.write_text(script(2), encoding="utf-8")
    old, mine, new = (Candidate("old", f, made=1), Candidate("mine", f, mine=True, made=2),
                      Candidate("new", f, made=3))  # fmt: skip
    rest = Candidate("rest", other, made=9)
    m = Matcher()
    assert m.find(script(1), [old, mine, new, rest], selected="old").id == "old"
    found = m.find(script(1), [old, mine, new, rest], selected="rest")
    assert found.id == "mine" and set(found.same) == {"old", "new"}
    assert found.score == 1.0 and found.selected < found.score
    assert m.find(script(1), [old, new, rest]).id == "new"


def test_a_trimmed_recording_is_told_from_the_whole_script(tmp_path):
    whole, half = tmp_path / "w.txt", tmp_path / "h.txt"
    whole.write_text(script(1), encoding="utf-8")
    half.write_text("\n".join(script(1).split("\n")[:60]), encoding="utf-8")
    both = [Candidate("half", half), Candidate("whole", whole)]
    m = Matcher().find(script(1), both, selected="half")
    assert m.id == "whole" and m.same == ()


def test_a_key_is_read_again_when_it_changes_and_a_bad_one_is_skipped(tmp_path, keys):
    f = keys[0].key_file
    m = Matcher()
    assert m.find(script(9), keys) is None
    f.write_text(script(9), encoding="utf-8")
    os.utime(f, ns=(1, 1))
    assert m.find(script(9), keys).id == "0"
    gone = Candidate("gone", tmp_path / "gone.txt")
    folder = Candidate("folder", tmp_path)
    assert m.find(script(9), [gone, folder, *keys]).id == "0"
