"""Syllable counters.

``MisakiSyllableCounter`` is the default: it runs misaki's G2P (the Apache-licensed phonemizer
Kokoro uses) and counts syllable nuclei in the phonemes: vowels and syllabic consonants
(misaki's "ᵊ" in people pˈipᵊl, and a bare n/l/m after a consonant in button bˈʌtn).
Numbers, ordinals, and abbreviations are counted as spoken ("1985" -> 5, "Mr." -> 2); clock
times are spelled out first ("3:15" -> "three fifteen", "9:00 a.m." -> "nine a.m.", "3:00" ->
"three o'clock"). Words misaki's dictionaries don't know (rare names, mostly) get the
rule-of-thumb count.

No espeak-ng fallback, on purpose (2026-11-01): espeak-ng is GPL-3.0, and loading it would put
GPL code in the app's process. Measured over 13 texts (8,309 words), 57 words reached espeak
and dropping it changed the total by -0.7%, almost all of it clock times, which espeak read
digit by digit ("3:00" -> "three zero zero") and which are now spelled out instead.
Syllabic consonants were counted from 2026-11-11 (+3.9% on the bench passages, up to +8.2%):
docs/findings/2026-11-01-licenses-and-espeak.md §3 (f).
``HeuristicSyllableCounter`` is a fast pure-Python counter.
"""

import re
from functools import cache
from typing import Protocol

from num2words import num2words

_VOWEL_GROUP = re.compile(r"[aeiouy]+")
_ALNUM = re.compile(r"[A-Za-z0-9]")
_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b(?=(\s*[ap]\.?\s?m\b\.?)?)", re.IGNORECASE)


def spoken_times(text: str) -> str:
    """Clock times as they're said: "3:15" -> "three fifteen", "10:05" -> "ten oh five",
    "9:00 a.m." -> "nine a.m.", "3:00" -> "three o'clock"."""

    def say(m: re.Match) -> str:
        h, mm = int(m.group(1)), int(m.group(2))
        if h > 24 or mm > 59:
            return m.group(0)  # not a time (a score, a verse)
        hour = num2words(h)
        if mm == 0:
            return hour if m.group(3) else f"{hour} o'clock"
        return f"{hour} {'oh ' if mm < 10 else ''}{num2words(mm)}"

    return _TIME.sub(say, text)


class SyllableCounter(Protocol):
    def count(self, text: str) -> int: ...


def heuristic_word_syllables(word: str) -> int:
    """Rule-of-thumb syllable count for one written word (digits are spelled out first)."""
    w = word.lower().replace(",", "")
    if w.isdigit():
        return sum(heuristic_word_syllables(t) for t in re.findall(r"[a-z]+", num2words(int(w))))
    w = re.sub(r"[^a-z]", "", w)
    if not w:
        return 0
    n = len(_VOWEL_GROUP.findall(w))
    # silent final e ("make"), but not consonant+le ("table") or "ee" ("free")
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    elif w.endswith("le") and len(w) > 2 and w[-3] in "aeiouy" and n > 1:
        n -= 1
    # silent -ed after a consonant other than t/d ("walked" but not "wanted", "testified")
    if w.endswith("ed") and len(w) > 2 and w[-3] not in "aeiouytd" and n > 1:
        n -= 1
    return max(n, 1)


class HeuristicSyllableCounter:
    def count(self, text: str) -> int:
        text = spoken_times(text)
        return sum(heuristic_word_syllables(t) for t in re.findall(r"[A-Za-z0-9,']+", text))


@cache
def _g2p(british: bool):
    from misaki import en

    return en.G2P(trf=False, british=british, fallback=None)  # no espeak-ng: see the docstring


_SYLLABIC = "ᵊ"  # misaki's syllabic n/l/m: people pˈipᵊl, didn't dˈɪdᵊnt, trial tɹˈIᵊl
# misaki's consonants that can carry a syllabic n/l/m written with no vowel at all
# (button bˈʌtn, Manhattan mænhˈæʔn, certainly sˈɜɹtnli). T is misaki's US flap.
_OBSTRUENTS = "pbtdkɡgʔTɾfvθðszʃʒʧʤ"


@cache
def _phoneme_syllables():
    """Phoneme string -> syllable count. 2026-11-11: the count was vowel symbols only, which
    missed every syllabic consonant (people, little, didn't, button, evidence: -1 each)."""
    from misaki.en import VOWELS

    vowels = "".join(sorted(VOWELS))
    # ᵊ after "i" (real, really, seal, feel) or after "ɜɹ" (earl, world) isn't a syllable
    # of its own in dictionary counts; everywhere else it is (trial, loyal, parent, oral).
    silent = re.compile(r"(?<=i)ᵊ|(?<=ɜɹ)ᵊ(?=l)")
    # (not a word's first consonant: smriti smɹˈɪɾi starts with a cluster, not a syllable)
    bare = re.compile(rf"(?<=\S[{_OBSTRUENTS}])[nlm](?![ˈˌ]*[{vowels}{_SYLLABIC}jw])")
    # A syllabic consonant before a vowel may start the next syllable instead: dictionaries
    # say han-dling (hˈændᵊlɪŋ, 2) but fam-i-ly (fˈæmᵊli, 3). The phonemes are the same
    # shape, so the spelling decides (the rule-of-thumb count, kept within the two readings).
    ambiguous = re.compile(rf"(?<![{vowels}]){_SYLLABIC}(?=[nlm][ˈˌ]*[{vowels}])")

    def count(ph: str, word: str) -> int:
        n = sum(ch in VOWELS for ch in ph)
        n += ph.count(_SYLLABIC) - len(silent.findall(ph)) + len(bare.findall(ph))
        if k := len(ambiguous.findall(ph)):
            n = min(max(heuristic_word_syllables(word), n - k), n)
        return n

    return count


class MisakiSyllableCounter:
    def __init__(self, british: bool = False):
        self.british = british

    def count(self, text: str) -> int:
        syllables = _phoneme_syllables()
        _, tokens = _g2p(self.british)(spoken_times(text))
        total = 0
        for tok in tokens:
            if not _ALNUM.search(tok.text):
                continue  # punctuation
            ph = tok.phonemes or ""
            n = syllables(ph, tok.text)
            if n == 0 or "❓" in ph:
                n = heuristic_word_syllables(tok.text)
            total += n
        return total
