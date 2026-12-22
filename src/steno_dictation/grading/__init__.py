"""Grading a student's transcript against the answer key (requested 2026-11-01).

``grade(key, transcript, rules)`` lines the two up and counts errors the way certification
exams do (``rules``: what's graded; ``grade``: alignment and error kinds); ``history`` saves
each graded attempt and lists them for the progress chart. Student transcripts are graded as
written: nothing here corrects them, and they never leave the computer.
"""

from steno_dictation.grading.grade import KINDS, Grade, Mark, grade
from steno_dictation.grading.rules import PRESET_NAMES, PRESETS, PUNCTUATION, Rules

__all__ = ["KINDS", "PRESETS", "PRESET_NAMES", "PUNCTUATION", "Grade", "Mark", "Rules", "grade"]
