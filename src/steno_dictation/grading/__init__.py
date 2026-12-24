"""Grading a student's transcript against the answer key (requested 2026-11-01).

``analyze(key, transcript)`` lines the two up once and records every difference; its
``grade(rules)`` counts the ones those rules call errors, the way certification exams do
(``rules``: what's graded; ``grade``: alignment and error kinds). ``grade(key, transcript,
rules)`` does both. ``history`` saves each graded attempt and lists them for the progress chart.
Student transcripts are graded as written: nothing here corrects them, and they never leave the
computer.
"""

from steno_dictation.grading.grade import KINDS, Analysis, Grade, Mark, analyze, grade
from steno_dictation.grading.rules import (
    PRESET_NAMES,
    PRESETS,
    PUNCTUATION,
    Rules,
    all_rules,
    column_name,
)

__all__ = [
    "KINDS",
    "PRESETS",
    "PRESET_NAMES",
    "PUNCTUATION",
    "Analysis",
    "Grade",
    "Mark",
    "Rules",
    "all_rules",
    "analyze",
    "column_name",
    "grade",
]
