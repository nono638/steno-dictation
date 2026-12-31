"""WPM word counts (spec §4): NCRA syllabic (1.4 syllables = 1 word) and actual words.

1.4, not 1.5 (changed 2026-11-01): state rules for NCRA-prepared exams (Idaho, Missouri),
NCRA-approved school catalogs (College of Court Reporting, Tri-C), and RPR prep material say
1.4; the only source found for 1.5 was a blog. NCRA's own published pages give no figure.
Sources: docs/findings/2026-11-01-licenses-and-espeak.md, section 4."""

import re
from dataclasses import dataclass
from enum import StrEnum

from steno_dictation.wordcount.syllables import MisakiSyllableCounter, SyllableCounter

NCRA_SYLLABLES_PER_WORD = 1.4

# A written word: letters (accented ones too) and digits joined by internal ' . : , -
# ("don't", "a.m", "10:30", "1,000", "García")
_WORD = re.compile(r"[^\W_]+(?:['’.:,\-][^\W_]+)*")


class CountMethod(StrEnum):
    SYLLABIC = "syllabic"  # NCRA default
    ACTUAL = "actual"


@dataclass(frozen=True)
class WordCount:
    actual_words: int
    syllables: int

    @property
    def syllabic_words(self) -> float:
        return self.syllables / NCRA_SYLLABLES_PER_WORD

    def words(self, method: CountMethod = CountMethod.SYLLABIC) -> float:
        if method is CountMethod.SYLLABIC:
            return self.syllabic_words
        return float(self.actual_words)

    def __add__(self, other: "WordCount") -> "WordCount":
        return WordCount(self.actual_words + other.actual_words, self.syllables + other.syllables)


def count_actual_words(text: str) -> int:
    return len(_WORD.findall(text))


_default_counter: SyllableCounter | None = None


def count_words(text: str, counter: SyllableCounter | None = None) -> WordCount:
    """Count ``text`` both ways. Callers decide whether speaker designations are included
    (open question, spec §4): pass only the text that should count."""
    global _default_counter
    if counter is None:
        if _default_counter is None:
            _default_counter = MisakiSyllableCounter()
        counter = _default_counter
    return WordCount(actual_words=count_actual_words(text), syllables=counter.count(text))
