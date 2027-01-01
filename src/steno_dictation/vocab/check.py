"""Checks for required / forbidden words before they reach the writer (requested 2026-10-22).

``check_format`` is instant (runs as you type); ``check_term`` also looks the word up in the
dictionary (Open English WordNet; the first lookup loads it, ~3 s) and says which forms will
count. ``conflicts`` catches a word that is both required and forbidden (whole families).
"""

import re
from dataclasses import dataclass

MAX_WORDS, MAX_CHARS = 4, 40
# How many times each required word appears (2026-11-02 test with the local writer, findings
# 2026-11-02-required-word-counts.md): 3 by default, at most 5; off-topic words sound forced
# past that. Past 1 required use per 40 script words, scripts also run longer than planned.
USES, MAX_USES = 3, 5
USES_PER_WORD = 1 / 40
# letters, joined by a space, ' - or . ("o'clock", "a.m."), or a period and a space ("Dr. Bell")
_ALLOWED = re.compile(r"^[^\W\d_]+(?:(?:[ '’\-.]|\. )[^\W\d_]+)*\.?$")


@dataclass(frozen=True)
class TermCheck:
    term: str
    error: str | None = None  # can't be used
    warning: str | None = None  # usable, but probably not what was meant
    forms: tuple[str, ...] = ()  # every form that counts (lowercase)
    name: bool = False  # treated as a name: exact spelling only


def check_format(term: str) -> str | None:
    """Why ``term`` can't be a keyword, or None."""
    t = " ".join(term.split())
    if not t:
        return "Type a word or a short phrase."
    if len(t) > MAX_CHARS:
        return f"Too long: keep it to {MAX_CHARS} characters (a word or a short phrase)."
    if len(t.split()) > MAX_WORDS:
        return f"Use at most {MAX_WORDS} words; for longer ideas, use the writer guidance."
    if any(c.isdigit() for c in t):
        return "Numbers can't be keywords (they are written out in many ways); use words."
    if not _ALLOWED.match(t):
        return "Use letters only (spaces, hyphens, and apostrophes are fine)."
    return None


def check_term(term: str) -> TermCheck:
    from steno_dictation.vocab.families import expand

    t = " ".join(term.split())
    error = check_format(t)
    if error:
        return TermCheck(t, error=error)
    fam = expand(t)
    lead = " ".join(fam.prefix)
    forms = tuple(f"{lead} {f}".strip() for f in fam.forms)
    if fam.in_dictionary:
        return TermCheck(t, forms=forms)
    if t.split()[-1][0].isupper():
        return TermCheck(t, forms=forms, name=True)
    return TermCheck(
        t,
        warning=(
            f"“{fam.head}” isn't in the dictionary. Only this spelling (and simple -s/-ed/-ing "
            "endings) will count, and the writer may struggle to use a made-up or misspelled "
            "word naturally. Check the spelling, or capitalize it if it is a name."
        ),
        forms=forms,
    )


def use_budget(words: float) -> int:
    """The most required-word uses a script of ``words`` words takes well."""
    return max(MAX_USES, int(words * USES_PER_WORD))


def conflicts(include: list, exclude: list) -> list[tuple[str, str]]:
    """(required, forbidden) pairs that no script can satisfy: the forbidden word's family
    turns up in the required one, as the same word ("testify", "testimony") or inside the
    phrase ("blood spatter", "spatter") or hyphenated word ("knife-wielding", "knife"). Items
    are words or ``KeywordRule``s (forms the user unchecked don't count)."""
    from steno_dictation.vocab.families import expand

    def family(x):
        return x.family() if hasattr(x, "family") else expand(x)

    out = []
    for a in include:
        if check_format(getattr(a, "term", a)):
            continue
        fa = family(a)
        phrases = [" ".join((*fa.prefix, f)) for f in fa.forms]
        for b in exclude:
            if check_format(getattr(b, "term", b)):
                continue
            if any(family(b).to_avoid().find(p) for p in phrases):
                out.append((getattr(a, "term", a), getattr(b, "term", b)))
    return out


def conflict_message(pairs: list[tuple[str, str]]) -> str:
    text = "; ".join(f"“{a}” (must include) and “{b}” (must avoid)" for a, b in pairs)
    return (f"These share a word family, so no script can do both: {text}. Remove one of each "
            "pair.")  # fmt: skip
