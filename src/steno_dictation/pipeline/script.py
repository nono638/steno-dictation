"""Script stage contract: speaker turns split into utterances (sentences).

Input format (plain text, one turn per line; continuation lines append to the previous turn):
    BY MR. HARRIS:                -> examiner for the Q. lines that follow (not spoken)
    Q. Where were you?            -> speaker "MR. HARRIS" (or "Q" with no BY line), role Q
    A. At home.                   -> speaker "A", role A
    THE COURT: Overruled.         -> speaker "THE COURT"
    MS. OKAFOR: Objection.        -> speaker "MS. OKAFOR"
Lines without a designation (and no previous turn) belong to speaker "NARRATOR".
Designations are not spoken; whether they count toward WPM is configurable (spec §4 open question).
"""

import re
from dataclasses import dataclass, field

# Labels are in capitals, accented ones too ("GARCÍA"), with a straight or a curly apostrophe,
# a "McCARTHY" or "DeLEON", up to three words ("VAN DER BERG"), and "JR." (2026-12-23: a label
# that didn't match was read aloud, in the voice of whoever spoke before it).
_UP = "A-Z" + "".join(c for c in map(chr, range(0xC0, 0x250)) if c.isupper())
_CAPS = rf"(?:Mc|Mac|De|Di|La|Le|Van|Von|Fitz)?[{_UP}][{_UP}'’\-]*"
NAME = rf"(?:MR|MS|MRS|DR)\.\s+{_CAPS}(?:\s+{_CAPS}){{0,2}}(?:,?\s+[JS]R\.)?"
OFFICER = rf"THE\s+{_CAPS}(?:\s+{_CAPS}){{0,2}}"  # THE COURT, THE COURT REPORTER
_DESIGNATION = re.compile(rf"^(?:(?P<qa>[QA])[.:]\s+|(?P<name>{OFFICER}|{NAME}):\s+)")
_EXAMINER = re.compile(rf"^BY\s+(?P<name>{NAME}):\s*$")
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "no", "vs", "inc", "co", "mt", "ave", "rd",
    "a.m", "p.m", "u.s", "e.g", "i.e", "etc", "approx", "dept", "fig",
}  # fmt: skip
_BOUNDARY = re.compile(r"[.?!]+[\"')\]]*\s+(?=[\"'(]?[A-Z0-9])")

NARRATOR = "NARRATOR"


@dataclass(frozen=True)
class Turn:
    speaker: str
    text: str
    designation: str = ""  # as written, e.g. "Q." or "THE COURT:"
    role: str = ""  # "Q" / "A" for examination turns, "" for colloquy and narration
    preamble: str = ""  # a "BY MR. X:" line that precedes this turn in the answer key


@dataclass(frozen=True)
class Utterance:
    turn_index: int
    speaker: str
    text: str
    first_in_turn: bool
    role: str = ""


@dataclass
class Script:
    turns: list[Turn]
    utterances: list[Utterance] = field(init=False)

    def __post_init__(self):
        self.utterances = [
            Utterance(ti, t.speaker, s, si == 0, t.role)
            for ti, t in enumerate(self.turns)
            for si, s in enumerate(split_sentences(t.text))
        ]

    @property
    def speakers(self) -> list[str]:
        return list(dict.fromkeys(t.speaker for t in self.turns))

    def answer_key(self) -> str:
        """The text students transcribe, with designations, one turn per line."""
        lines = []
        for t in self.turns:
            if t.preamble:
                lines.append(t.preamble)
            lines.append(f"{t.designation} {t.text}".strip())
        return "\n".join(lines) + "\n"


def starts_turn(line: str) -> bool:
    """True if ``parse_script`` reads ``line`` as a new turn ("A. ...", "THE COURT: ...") or
    an examiner line ("BY MR. X:"), not as words of the turn before it."""
    line = line.strip()
    return bool(_DESIGNATION.match(line) or _EXAMINER.match(line))


def speaker_name(label: str) -> str:
    """One spelling per person: "MR.  O’BRIEN" is MR. O'BRIEN, "McCARTHY" is MCCARTHY."""
    return re.sub(r"\s+", " ", label).replace("’", "'").upper()


def split_sentences(text: str) -> list[str]:
    out, start = [], 0
    for m in _BOUNDARY.finditer(text):
        prev = text[start : m.start() + 1].split()
        last = prev[-1].lower().rstrip(".?!\"')]") if prev else ""
        if text[m.start()] == "." and (last in _ABBREVIATIONS or len(last) == 1):
            continue  # "Mr. Smith", "a.m. The", initials / spelled letters
        out.append(text[start : m.end()].strip())
        start = m.end()
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out


def parse_script(text: str) -> Script:
    turns: list[Turn] = []
    examiner, preamble = None, ""
    for raw in text.lstrip("﻿").splitlines():  # BOM: Windows editors/PowerShell add one
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if m := _EXAMINER.match(line):
            examiner = speaker_name(m.group("name"))
            preamble = line
            continue
        m = _DESIGNATION.match(line)
        if m:
            body, designation = line[m.end() :].strip(), m.group(0).strip()
            if m.group("qa"):
                designation = f"{m.group('qa')}."  # "Q: Where?" too: one form in the key
            if m.group("qa") == "Q":
                turns.append(Turn(examiner or "Q", body, designation, "Q", preamble))
            elif m.group("qa") == "A":
                turns.append(Turn("A", body, designation, "A", preamble))
            else:
                speaker = speaker_name(m.group("name"))
                turns.append(Turn(speaker, body, designation, "", preamble))
            preamble = ""
        elif turns:
            prev = turns[-1]
            turns[-1] = Turn(prev.speaker, f"{prev.text} {line}", prev.designation, prev.role,
                             prev.preamble)  # fmt: skip
        else:
            turns.append(Turn(NARRATOR, line))
    return Script(turns)
