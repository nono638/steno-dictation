import pytest

from steno_dictation.wordcount import (
    HeuristicSyllableCounter,
    MisakiSyllableCounter,
    WordCount,
    count_actual_words,
    count_words,
)
from steno_dictation.wordcount.syllables import heuristic_word_syllables


@pytest.mark.parametrize(
    ("word", "n"),
    [
        ("cat", 1),
        ("make", 1),
        ("table", 2),
        ("free", 1),
        ("the", 1),
        ("walked", 1),
        ("wanted", 2),
        ("testified", 3),
        ("beautiful", 3),
        ("objection", 3),
        ("whale", 1),
        ("12", 1),  # twelve
        ("1985", 9),  # one thousand nine hundred and eighty-five (not year-aware)
    ],
)
def test_heuristic_syllables(word, n):
    assert heuristic_word_syllables(word) == n


@pytest.mark.parametrize(
    ("text", "n"),
    [
        ("Please state your name.", 4),
        ("Q. Yes, I don't know.", 5),  # Q, Yes, I, don't, know
        ("At 10:30 a.m. on 1,000 acres", 6),
        ("W-H-I-T-F-I-E-L-D", 1),
        ("well-known", 1),
        ("", 0),
    ],
)
def test_actual_words(text, n):
    assert count_actual_words(text) == n


def test_syllabic_words_ncra_ratio():
    """1.4 syllables = 1 word (2026-11-01: state rules for NCRA exams and NCRA-approved schools)."""
    wc = WordCount(actual_words=10, syllables=14)
    assert wc.syllabic_words == 10.0
    assert (wc + wc).syllables == 28 and (wc + WordCount(3, 4)).actual_words == 13


def test_count_words_with_heuristic_counter():
    wc = count_words("The table is free.", HeuristicSyllableCounter())
    assert (wc.actual_words, wc.syllables) == (4, 5)


@pytest.fixture(scope="module")
def misaki():
    return MisakiSyllableCounter()


@pytest.mark.parametrize(
    ("text", "n"),
    [
        ("The witness testified.", 6),  # ðə wˈɪtnəs tˈɛstᵻfˌId
        ("Objection, Your Honor.", 6),
        ("1985", 5),  # nineteen eighty-five, as spoken
        ("Mr. Smith", 3),
    ],
)
def test_misaki_syllables(misaki, text, n):
    assert misaki.count(text) == n


def test_clock_times_are_counted_as_spoken(misaki):
    """2026-11-01: without espeak-ng, times are spelled out before counting (espeak read
    "3:00" digit by digit, "three zero zero")."""
    from steno_dictation.wordcount.syllables import HeuristicSyllableCounter, spoken_times

    assert spoken_times("at 3:15 and 10:05") == "at three fifteen and ten oh five"
    assert spoken_times("9:00 a.m.") == "nine a.m."
    assert spoken_times("at 3:00") == "at three o'clock"
    assert spoken_times("John 3:16 and 31:99") == "John three sixteen and 31:99"
    assert misaki.count("3:15") == 3 and HeuristicSyllableCounter().count("3:15") == 3
    assert misaki.count("at 3:00") == 4  # at three o'clock


def test_no_gpl_espeak_in_the_counter():
    """The counter must work without espeak-ng (GPL-3.0), which a release doesn't ship."""
    import sys

    from steno_dictation.wordcount.syllables import MisakiSyllableCounter

    MisakiSyllableCounter().count("Pringle testified about the Zyzzogeton.")
    assert "espeakng_loader" not in sys.modules and "phonemizer" not in sys.modules


@pytest.mark.parametrize(
    ("word", "n"),
    [
        ("Ed", 1),  # too short for a silent -ed
        ("le", 1),
        ("ale", 1),  # vowel + le: the e is silent
        ("be", 1),
        ("hmm", 1),  # no vowels still says something
        ("loved", 1),
        ("rhyme", 1),
        ("complete", 2),
        ("evidence", 3),
        ("allowed", 2),
        ("--", 0),  # no letters: nothing to say
    ],
)
def test_heuristic_syllables_short_words(word, n):
    assert heuristic_word_syllables(word) == n


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("10:10", "ten ten"),
        ("9:09", "nine oh nine"),
        ("12:59", "twelve fifty-nine"),
        ("24:00", "twenty-four o'clock"),
        ("25:30", "25:30"),  # not a time
        ("3:60", "3:60"),
        ("23:59", "twenty-three fifty-nine"),
        ("10:00 p.m.", "ten p.m."),
    ],
)
def test_spoken_times_edges(text, said):
    from steno_dictation.wordcount.syllables import spoken_times

    assert spoken_times(text) == said


# Standard dictionary syllable counts (Merriam-Webster). 2026-11-11: misaki marks syllabic
# n/l/m with "ᵊ" (people pˈipᵊl) or writes no vowel at all (button bˈʌtn); the counter
# missed both, so NCRA takes ran 2-8% faster than their label.
DICTIONARY_SYLLABLES = {
    # syllabic consonant written "ᵊ"
    "didn't": 2,
    "couldn't": 2,
    "wouldn't": 2,
    "shouldn't": 2,
    "isn't": 2,
    "wasn't": 2,
    "doesn't": 2,
    "hadn't": 2,
    "haven't": 2,
    "hasn't": 2,
    "mustn't": 2,
    "people": 2,
    "little": 2,
    "thousand": 2,
    "listen": 2,
    "hidden": 2,
    "sudden": 2,
    "mountain": 2,
    "evidence": 3,
    "important": 3,
    "student": 2,
    "Britain": 2,
    "sentence": 2,
    "children": 2,
    "parent": 2,
    "natural": 3,
    "Bible": 2,
    "middle": 2,
    "handle": 2,
    "battle": 2,
    "single": 2,
    "simple": 2,
    "possible": 3,
    "oral": 2,
    "moral": 2,
    "mineral": 3,
    "signal": 2,
    "normal": 2,
    "troubled": 2,
    "principles": 3,
    # "ᵊ" + n/l/m + vowel: the spelling decides (han-dling, but fam-i-ly)
    "family": 3,
    "chocolate": 3,
    "bachelor": 3,
    "Catholic": 3,
    "definite": 3,
    "handling": 2,
    "cycling": 2,
    "simpler": 2,
    "toddler": 2,
    "gambling": 2,
    # after a vowel ("trial" trˈIᵊl)
    "trial": 2,
    "denial": 3,
    "loyal": 2,
    "royal": 2,
    "violent": 3,
    "cruel": 2,
    "jewel": 2,
    "towel": 2,
    "portrayal": 3,
    "violence": 3,
    "jewelry": 3,
    # no vowel symbol at all
    "button": 2,
    "certain": 2,
    "cotton": 2,
    "written": 2,
    "kitten": 2,
    "certainly": 3,
    "Manhattan": 3,
    # must not gain a syllable
    "aren't": 1,
    "weren't": 1,
    "won't": 1,
    "can't": 1,
    "don't": 1,
    "world": 1,
    "girl": 1,
    "earl": 1,
    "real": 1,
    "really": 2,
    "seal": 1,
    "feel": 1,
    "file": 1,
    "school": 1,
    "oil": 1,
    "owl": 1,
    "film": 1,
    "kiln": 1,
    "smile": 1,
    "snow": 1,
    "lightning": 2,
    "witness": 2,
    "fitness": 2,
    "partner": 2,
    "rhythm": 2,
    "prism": 2,
    "garden": 2,
    "bottle": 2,
    "Atlanta": 3,
    "acknowledge": 3,
    "outnumber": 3,
    "probably": 3,
    "smriti": 2,
}


@pytest.mark.parametrize(("word", "n"), sorted(DICTIONARY_SYLLABLES.items()))
def test_misaki_matches_dictionary_syllables(misaki, word, n):
    assert misaki.count(word) == n


def test_syllabic_consonants_in_a_sentence(misaki):
    # I(1) didn't(2) see(1) the(1) button(2) on(1) the(1) little(2) bottle(2)
    assert misaki.count("I didn't see the button on the little bottle.") == 13


def test_a_sound_without_a_vowel_still_counts(misaki):
    assert misaki.count("Psst") == 1 and misaki.count("Pfft, he said.") == 3


def test_fire_and_hour_keep_their_counts(misaki):
    """Dictionaries disagree (1 or 2); the counter says 2, as before 2026-11-11."""
    assert (misaki.count("fire"), misaki.count("hour")) == (2, 2)


def test_an_accented_name_is_one_word():
    assert count_words("José García’s naïve résumé").actual_words == 4
