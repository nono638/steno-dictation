"""How strictly a transcript is graded (requested 2026-11-01: ignore capitalization,
punctuation, and spacing; contractions interchangeable; graded "depending upon how the student
wants to be graded").

The strictest preset follows the certification-exam guidelines the states adapted from NCRA's
and NVRA's ("What is an Error?", Arkansas 2005; California CRR): each wrong, dropped, added, or
misspelled word is one error; a substituted word is one error, not two; a transposed word is
one; a contraction written as two words is one; a missing period or question mark is one; a
missing capital that's clearly needed is one; an omitted Q or A is one. Not errors there:
missing hyphens, quotation marks, colons and semicolons, ordinal or cardinal numbers in dates,
Miss / Ms. / Mrs. used interchangeably. Spacing and line breaks never count. Passing is 95%.
Sources: docs/findings/2026-11-01-grading-rules.md.

Each rule only ever adds errors: a transcript is compared with the key once
(``grade.analyze``), and the rules pick which of the differences count. So turning a rule off
can't lower a score, and exam <= balanced <= words always.
"""

from dataclasses import asdict, dataclass, fields, replace
from itertools import product

PUNCTUATION = {
    "none": "Ignore punctuation",
    "sentence": "Periods and question marks",
    "all": "Periods, question marks, and commas",
}


@dataclass(frozen=True)
class Rules:
    capitals: bool = True  # a wrong or missing capital letter is an error
    punctuation: str = "sentence"  # "none", "sentence" (. ? !), "all" (also missing commas)
    contractions: bool = True  # "do not" for "don't" is an error (else interchangeable)
    numbers: bool = False  # "5" for "five" is an error (else either way is right)
    speakers: bool = True  # Q / A and speaker names (THE COURT:) are graded
    variants: bool = True  # accept Miss / Ms. / Mrs. and OK / okay for each other
    splits: bool = True  # "everyday" for "every day" is an error (else either way is right)
    pass_percent: float = 95.0
    # bylines (BY MR. JONES:) and which attorney a label names are graded; "BY PLAINTIFF'S
    # COUNSEL:" is as good otherwise (2026-12-24). Part of ``speakers``: off whenever that is.
    names: bool = True

    def __post_init__(self):
        object.__setattr__(self, "names", bool(self.names and self.speakers))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Rules":
        names = {f.name for f in fields(cls)}
        rules = cls(**{k: v for k, v in (data or {}).items() if k in names})
        # saved before ``splits`` (2026-12-24): "Words only" had no such choice
        if "splits" not in (data or {}) and replace(rules, splits=False).preset == "words":
            return replace(rules, splits=False)
        return rules

    @property
    def preset(self) -> str:
        """The preset these rules are (with any pass mark), or "custom"."""
        same = replace(self, pass_percent=95.0)
        return next((k for k, r in PRESETS.items() if r == same), "custom")

    @property
    def id(self) -> str:
        """These rules in a few letters, whatever the pass mark: how saved grades name them."""
        return " ".join(f"{f.name}={getattr(self, f.name)}" for f in fields(self)
                        if f.name != "pass_percent")  # fmt: skip

    def describe(self) -> str:
        """One line for reports: what was graded."""
        bits = [PUNCTUATION[self.punctuation].lower() if self.punctuation != "none"
                else "no punctuation"]  # fmt: skip
        bits.append("capitals" if self.capitals else "no capitals")
        bits.append("contractions must match" if self.contractions else
                    "contractions either way")  # fmt: skip
        bits.append("numbers must match" if self.numbers else "numbers either way")
        bits.append("no Q/A or speakers" if not self.speakers else "Q/A and speakers"
                    + ("" if self.names else " (any byline or attorney name)"))  # fmt: skip
        bits.append("joined or split words count" if self.splits else
                    "joined or split words either way")  # fmt: skip
        if not self.variants:
            bits.append("Miss/Ms./Mrs. must match")
        return f"{PRESET_NAMES[self.preset]}: " + ", ".join(bits)


# strictest first
PRESETS = {
    "exam": Rules(),
    "balanced": Rules(capitals=False, contractions=False, splits=False),
    "words": Rules(capitals=False, punctuation="none", contractions=False, speakers=False,
                   splits=False),
}  # fmt: skip
PRESET_NAMES = {"exam": "Certification exam", "balanced": "Balanced", "words": "Most lenient",
                "custom": "My rules"}  # fmt: skip


def _strictness(r: Rules) -> int:
    return (r.capitals + ("none", "sentence", "all").index(r.punctuation) + r.contractions
            + r.numbers + r.speakers + r.names + (not r.variants) + r.splits)  # fmt: skip


_SPEAKERS = ((True, True), (True, False), (False, False))  # (speakers, names)


def all_rules() -> tuple[Rules, ...]:
    """Every combination of rules (288), strictest first, always in the same order."""
    yes_no = (True, False)
    combos = [
        Rules(capitals, punctuation, contractions, numbers, speakers, variants, splits, names=names)
        for punctuation, capitals, (speakers, names), contractions, splits, numbers, variants
        in product(("all", "sentence", "none"), yes_no, _SPEAKERS, yes_no, yes_no, yes_no,
                   (False, True))
    ]
    return tuple(sorted(combos, key=_strictness, reverse=True))


def column_name(rules: Rules) -> str:
    """The heading of a spreadsheet column with the accuracy under these rules, for someone who
    has never seen the app: everything that counts as an error, and everything that doesn't."""
    items = [
        (rules.capitals, "wrong capital letters"),
        (rules.punctuation != "none", "missing or wrong periods and question marks"),
        (rules.punctuation == "all", "missing commas"),
        (rules.speakers, "missing or wrong Q, A, and speakers"),
        (rules.names, "missing or wrong bylines and attorney names (BY MR. JONES:)"),
        (rules.contractions, 'contractions written out or the reverse ("do not" for "don\'t")'),
        (rules.splits, 'words joined or split ("everyday" for "every day")'),
        (rules.numbers, 'numbers as digits or words ("5" for "five")'),
        (not rules.variants, 'Miss, Ms., or Mrs. (and "OK" or "okay") for each other'),
    ]
    counted = ["wrong, missing, added, misspelled, or out-of-order words"]
    counted += [text for on, text in items if on]
    ignored = [text for on, text in items if not on]
    name = f"{PRESET_NAMES[rules.preset]} rules: a" if rules.preset != "custom" else "A"
    return (f"{name}ccuracy % when these count as errors: " + "; ".join(counted) + " -- "
            + (f"and these don't: {'; '.join(ignored)}" if ignored else
               "and nothing on this list is excused"))  # fmt: skip
