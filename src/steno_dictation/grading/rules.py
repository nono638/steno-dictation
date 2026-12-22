"""How strictly a transcript is graded (requested 2026-11-01: ignore capitalization,
punctuation, and spacing; contractions interchangeable; graded "depending upon how the student
wants to be graded").

The default follows the certification-exam guidelines the states adapted from NCRA's and NVRA's
("What is an Error?", Arkansas 2005; California CRR): each wrong, dropped, added, or misspelled
word is one error; a substituted word is one error, not two; a transposed word is one; a
contraction written as two words is one; a missing period or question mark is one; a missing
capital that's clearly needed is one; an omitted Q or A is one. Not errors there: missing
hyphens, quotation marks, colons and semicolons, ordinal or cardinal numbers in dates, Miss / Ms.
/ Mrs. used interchangeably. Spacing and line breaks never count. Passing is 95%.
Sources: docs/findings/2026-11-01-grading-rules.md.
"""

from dataclasses import asdict, dataclass, fields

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
    pass_percent: float = 95.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Rules":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in names})

    @property
    def preset(self) -> str:
        """The preset these rules are, or "custom"."""
        return next((k for k, r in PRESETS.items() if r == self), "custom")

    def describe(self) -> str:
        """One line for reports: what was graded."""
        bits = [PUNCTUATION[self.punctuation].lower() if self.punctuation != "none"
                else "no punctuation"]  # fmt: skip
        bits.append("capitals" if self.capitals else "no capitals")
        bits.append("contractions must match" if self.contractions else
                    "contractions either way")  # fmt: skip
        bits.append("numbers must match" if self.numbers else "numbers either way")
        bits.append("Q/A and speakers" if self.speakers else "no Q/A or speakers")
        return f"{PRESET_NAMES.get(self.preset, 'Custom')}: " + ", ".join(bits)


PRESETS = {
    "exam": Rules(),
    "words": Rules(capitals=False, punctuation="none", contractions=False, speakers=False),
}
PRESET_NAMES = {"exam": "Like a certification exam", "words": "Words only", "custom": "Custom"}
