"""Script stage contract: speaker turns split into utterances (sentences).

Input format (plain text, one turn per line; continuation lines append to the previous turn):
    BY MR. HARRIS:                -> examiner for the Q. lines that follow (not spoken)
    Q. Where were you?            -> speaker "MR. HARRIS" (or "Q" with no BY line), role Q
    A. At home.                   -> speaker "A", role A
    THE COURT: Overruled.         -> speaker "THE COURT"
    MS. OKAFOR: Objection.        -> speaker "MS. OKAFOR"
Lines without a designation (and no previous turn) belong to speaker "NARRATOR".
A designation may stand alone, its words on the next line (see ``parse_script``).
Designations are not spoken; whether they count toward WPM is configurable (spec §4 open question).
"""

import re
from dataclasses import dataclass, field, replace

# Labels are in capitals, accented ones too ("GARCÍA"), with a straight or a curly apostrophe,
# a "McCARTHY" or "DeLEON", up to three words ("VAN DER BERG"), "ST. CLAIR", and "JR."
# (2026-12-23: a label that didn't match was read aloud, in the voice of whoever spoke before it).
_UP = "A-Z" + "".join(c for c in map(chr, range(0xC0, 0x250)) if c.isupper())
_CAPS = rf"(?:Mc|Mac|De|Di|La|Le|Van|Von|Fitz)?[{_UP}][{_UP}'’\-]*"
NAME = rf"(?:MR|MS|MRS|DR)\.\s+(?:STE?\.\s+)?{_CAPS}(?:\s+{_CAPS}){{0,2}}(?:,?\s+[JS]R\.)?"
OFFICER = rf"THE\s+{_CAPS}(?:\s+{_CAPS}){{0,2}}"  # THE COURT, THE COURT REPORTER
_DESIGNATION = re.compile(rf"^(?:(?P<qa>[QA])[.:]\s+|(?P<name>{OFFICER}|{NAME}):\s+)")
_EXAMINER = re.compile(rf"^BY\s+(?P<name>{NAME}):\s*$")
# The same on a line of their own, as people type them (2026-12-24: these were read aloud).
_BARE_NAME = re.compile(rf"^(?P<name>{OFFICER}|{NAME}):$")
_BARE_QA = re.compile(r"^(?P<qa>[QA])[.:]$")
_BARE_EXAMINER = re.compile(rf"^BY\s+(?P<name>{NAME})$")
_EXAMINER_THEN_Q = re.compile(rf"^(?P<by>BY\s+{NAME}:)\s+(?=Q[.:](?:\s|$))")
_Q_LINE, _A_LINE = re.compile(r"^Q[.:](?:\s|$)"), re.compile(r"^A[.:](?:\s|$)")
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
    an examiner line ("BY MR. X:"), not as words of the turn before it. (A lone "Q." or "A."
    and a "BY MR. X" without its colon depend on the lines around them: False here.)"""
    line = line.strip()
    return bool(_DESIGNATION.match(line) or _EXAMINER.match(line) or _BARE_NAME.match(line))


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


def _script_lines(text: str) -> list[str]:
    """The lines that count, with "BY MR. X" given its colon and "BY MR. X: Q. ..." on two
    lines. Without a colon it's a label only right before a question; anywhere else it stays
    speech, as "By Mr. Harris and others" always does."""
    lines = [ln.strip() for ln in text.lstrip("﻿").splitlines()]  # BOM: Windows editors
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    out: list[str] = []
    for i, line in enumerate(lines):
        if m := _EXAMINER_THEN_Q.match(line):
            out += [m.group("by"), line[m.end() :]]
        elif _BARE_EXAMINER.match(line) and i + 1 < len(lines) and _Q_LINE.match(lines[i + 1]):
            out.append(f"{line}:")
        else:
            out.append(line)
    return out


def _without_empty(turns: list[Turn]) -> list[Turn]:
    """Leave out labels no words followed; a "BY MR. X:" line before one goes to the next turn."""
    out, preamble = [], ""
    for t in turns:
        if not t.text:
            preamble = t.preamble or preamble
            continue
        out.append(replace(t, preamble=t.preamble or preamble) if preamble else t)
        preamble = ""
    return out


def parse_script(text: str) -> Script:
    """A label alone on its line takes the words of the lines after it. A lone "Q." or "A."
    is a label only in an examination (a text with both "Q." and "A." lines): in a jury charge
    or prose it's a lettered point."""
    turns: list[Turn] = []
    examiner, preamble = None, ""
    lines = _script_lines(text)
    examination = any(map(_Q_LINE.match, lines)) and any(map(_A_LINE.match, lines))
    for line in lines:
        if m := _EXAMINER.match(line):
            examiner = speaker_name(m.group("name"))
            preamble = line
            continue
        m = _DESIGNATION.match(line) or _BARE_NAME.match(line)
        if m is None and examination:
            m = _BARE_QA.match(line)
        if m:
            body, designation = line[m.end() :].strip(), m.group(0).strip()
            groups = m.groupdict()
            if groups.get("qa"):
                designation = f"{m.group('qa')}."  # "Q: Where?" too: one form in the key
            if groups.get("qa") == "Q":
                turns.append(Turn(examiner or "Q", body, designation, "Q", preamble))
            elif groups.get("qa") == "A":
                turns.append(Turn("A", body, designation, "A", preamble))
            else:
                speaker = speaker_name(m.group("name"))
                turns.append(Turn(speaker, body, designation, "", preamble))
            preamble = ""
        elif turns:
            prev = turns[-1]
            turns[-1] = replace(prev, text=f"{prev.text} {line}" if prev.text else line)
        else:
            turns.append(Turn(NARRATOR, line))
    return Script(_without_empty(turns))
