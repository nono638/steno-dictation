"""Word counting for WPM (spec §4)."""

from steno_dictation.wordcount.count import (
    NCRA_SYLLABLES_PER_WORD,
    CountMethod,
    WordCount,
    count_actual_words,
    count_words,
)
from steno_dictation.wordcount.syllables import (
    HeuristicSyllableCounter,
    MisakiSyllableCounter,
    SyllableCounter,
)

__all__ = [
    "NCRA_SYLLABLES_PER_WORD",
    "CountMethod",
    "HeuristicSyllableCounter",
    "MisakiSyllableCounter",
    "SyllableCounter",
    "WordCount",
    "count_actual_words",
    "count_words",
]
