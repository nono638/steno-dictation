"""Grading, step 1: a transcript as tokens.

A token is a word, a number, or a speaker designation (Q, A, THE COURT:, BY MR. SMITH:), with
the punctuation that follows it and its place in the text, so the graded view can mark it.
Hyphens split words ("cross-examination" is two tokens): exams don't count a missing hyphen.

Also here: which phrases mean the same thing (contractions, numbers written as digits or
words), so the aligner can count "do not" for "don't" as one difference, not two.
"""

import re
import unicodedata
from dataclasses import dataclass, replace
from decimal import Decimal

# CAT software prints line numbers (1-25) down the left margin; a transcript where most lines
# start with one has them stripped.
_LINE_NUMBER = re.compile(r"^[ \t]*\d{1,2}(?:[ \t]+|$)")
_QA = re.compile(r"^[ \t]*(?P<d>[QA])(?:[.:](?=\s|$)|(?=\t|  |$))")
_QA_LOOSE = re.compile(r"^[ \t]*(?P<d>[QA])(?=[ \t])")  # "A Yes." when the text has Q lines
_Q_LINE = re.compile(r"^[ \t]*Q(?:[.:]|(?=\s)|$)")  # "Q." or "Q Where": the text is Q and A
_SENTENCE_END = re.compile(r"[.?!][\"')\]]*[ \t]*$")
# speaker labels as CAT software writes them (MR. HARRIS:) or as typed (Mr. Harris:)
_TITLE = r"(?i:(?:mr|ms|mrs|dr|miss)\.?\s+[a-z][a-z'\-]*)"
_COURT_ROLE = r"court|witness|clerk|bailiff|reporter|defendant|plaintiff|interpreter|juror"
_LABEL = re.compile(
    rf"^[ \t]*(?P<d>(?:(?i:by)\s+)?(?:THE\s+[A-Z]+(?:\s+[A-Z]+)?|(?i:the\s+(?:{_COURT_ROLE}))|"
    rf"{_TITLE}))\s*:"
)
_TOKEN = re.compile(
    r"(?P<num>\$?\d+(?:[,.:]\d+)*(?i:st|nd|rd|th|s)?%?)"  # "12TH" in all capitals too
    r"|(?P<abbr>(?:[^\W\d_]\.){2,})"
    r"|(?P<word>[^\W\d_]+(?:'[^\W\d_]+)*'?)"
    r"|(?P<punct>--|[.?!,;:])"
)
# words written with a period that isn't the end of a sentence
ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "no", "vs", "v", "inc", "co", "mt", "ave", "rd",
    "etc", "approx", "dept", "fig", "lt", "sgt", "capt", "det", "ft", "oz", "lb", "lbs",
}  # fmt: skip
_NUMBER_NEXT = re.compile(r"[ \t]*\d")  # "No. 5" is an abbreviation; "A. No." is the answer


@dataclass(frozen=True)
class Token:
    text: str  # as written: "Don't", "a.m.", "9:30", "$5", or the designation ("Q", "THE COURT")
    start: int  # where it is in the cleaned text
    end: int
    after: str = ""  # punctuation right after it (".", "?", ",", "--", ...)
    designation: bool = False  # Q / A / a speaker label at the start of a line
    hyphen: bool = False  # joined to the next word by a hyphen ("co" in "co-worker")
    last: bool = False  # the last word on its line

    @property
    def key(self) -> str:
        """What the aligner compares: lower case, no periods (a.m. = am; the period is
        graded separately) except a decimal point ("3.5" isn't "35"), designations marked so
        they never match a word."""
        if self.designation:
            return "¶" + re.sub(r"\s+", " ", self.text.upper())
        return without_periods(self.text.lower())


_PERIOD = re.compile(r"\.(?!(?<=\d\.)\d)")  # a period, unless it's a decimal point


def without_periods(text: str) -> str:
    """ "a.m." -> "am", "Mr." -> "Mr"; a decimal point stays ("$5.00", "3.5")."""
    return _PERIOD.sub("", text)


def clean(text: str) -> tuple[str, bool]:
    """Normalize what different programs write (BOM, line endings, Unicode forms, curly quotes,
    non-breaking spaces) and strip what CAT exports add around the words: page numbers, line
    numbers (beside the text or on lines of their own), realtime timecodes. Returns the text
    and whether line numbers (or timecodes) were removed."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # NFKC: accents typed as two characters ("é" as e + accent), ligatures ("ﬁ"), "…", the
    # non-breaking hyphen; then characters that show nothing (soft hyphen, zero-width space)
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "\xa0": " ",
                                         "—": "--", "–": "-", "‐": "-"}))  # fmt: skip
    lines = _drop_page_numbers(text.split("\f"))
    numbers_alone = _line_numbers_alone(lines)
    if numbers_alone:
        lines = [ln for n, ln in enumerate(lines) if n not in numbers_alone]
    filled = [ln for ln in lines if ln.strip()]
    timed = [ln for ln in filled if _TIMECODE.match(ln)]
    times_removed = bool(filled) and len(timed) >= 0.6 * len(filled) and len(timed) >= 3
    if times_removed:
        # a realtime export: "10:15:32  1  Q.  Where were you?"
        lines = [_TIMECODE.sub("", ln, count=1) for ln in lines]
        filled = [ln for ln in lines if ln.strip()]
    numbered = [ln for ln in filled if _LINE_NUMBER.match(ln)]
    if filled and len(numbered) >= 0.6 * len(filled) and len(numbered) >= 3:
        lines = [_LINE_NUMBER.sub("", ln, count=1) for ln in lines]
        return "\n".join(lines), True
    return "\n".join(lines), bool(numbers_alone) or times_removed


_INVISIBLE = dict.fromkeys(map(ord, "­​‌‍⁠﻿"))
_TIMECODE = re.compile(r"^[ \t]*\d{1,2}:\d{2}:\d{2}(?:[:;.]\d{2})?(?:[ \t]+|$)")
_NUMBER_ALONE = re.compile(r"^[ \t]*(\d{1,2})[ \t]*$")
_PAGE_NUMBER = re.compile(r"^[ \t]*(?:(?i:page)[ \t]+)?-?[ \t]*\d{1,4}[ \t]*-?[ \t]*$")


def _drop_page_numbers(pages: list[str]) -> list[str]:
    """The lines of the text, without a page number at the top or bottom of each page (a line
    with only a number or "Page N", next to a form feed) or set far to the right (a CAT export
    without form feeds)."""
    out = []
    for p, page in enumerate(pages):
        lines = page.split("\n")
        filled = [n for n, ln in enumerate(lines) if ln.strip()]
        ends = ({filled[0], filled[-1]} if filled else set()) if len(pages) > 1 else set()
        for n, ln in enumerate(lines):
            if _PAGE_NUMBER.match(ln) and (n in ends or len(ln) - len(ln.lstrip()) >= 30):
                continue
            out.append(ln)
        if p < len(pages) - 1:
            out.append("")  # a page break separates like a blank line
    return out


def _line_numbers_alone(lines: list[str]) -> set[int]:
    """Lines that are only a CAT line number (1-25), when an export put each number on its
    own line (a PDF whose margin numbers sit off the text's baseline): the numbers count up
    from 1 again and again. Their indexes, or an empty set."""
    found = [(n, int(m[1])) for n, ln in enumerate(lines) if (m := _NUMBER_ALONE.match(ln))]
    if len(found) < 3 or any(v < 1 or v > 25 for _, v in found):
        return set()
    in_order = sum(v == 1 or v == prev + 1 for (_, prev), (_, v) in
                   zip(found, found[1:], strict=False))  # fmt: skip
    filled = sum(bool(ln.strip()) for ln in lines)
    if in_order < 0.8 * (len(found) - 1) or len(found) < 0.25 * filled:
        return set()
    return {n for n, _ in found}


def tokenize(text: str) -> list[Token]:
    """Tokens of already-cleaned text (offsets point into it)."""
    out: list[Token] = []
    lines = text.split("\n")
    qa_text = any(_Q_LINE.match(ln) for ln in lines)
    capitals = mostly_capitals(text)
    pos, last_qa, prev_line = 0, "", ""
    for n_line, line in enumerate(lines):
        body = 0
        m = _QA.match(line)
        if not m and qa_text and (loose := _QA_LOOSE.match(line)) and \
                not _wrapped_article(line, loose, last_qa, prev_line, capitals):  # fmt: skip
            m = loose
        m = m or _LABEL.match(line)
        if m:
            d = m.group("d")
            out.append(Token(re.sub(r"\s+", " ", d), pos + m.start("d"), pos + m.end("d"),
                             designation=True))  # fmt: skip
            body = m.end()
            last_qa = d if d in ("Q", "A") else ""
        first = len(out)
        for t in _TOKEN.finditer(line, body):
            if t.lastgroup == "punct":
                if out and not out[-1].designation:
                    out[-1] = replace(out[-1], after=out[-1].after + t.group())
                continue
            word, start, end = t.group(), pos + t.start(), pos + t.end()
            if (t.lastgroup == "word" and word.lower() in ABBREVIATIONS
                    and line[t.end():t.end() + 1] == "."
                    and (word.lower() != "no"
                         or _NUMBER_NEXT.match(line, t.end() + 1)
                         or (not line[t.end() + 1:].strip()
                             and _NUMBER_NEXT.match(_next_filled(lines, n_line)))
                         )):  # fmt: skip
                word, end = word + ".", end + 1  # "Mr.": the period belongs to the word
            hyphen = (
                line[t.end() : t.end() + 1] == "-" and line[t.end() + 1 : t.end() + 2].isalnum()
            )
            out.append(Token(word, start, end, hyphen=hyphen))
        if len(out) > first and not out[-1].designation:
            out[-1] = replace(out[-1], last=True)
        if line.strip():
            prev_line = line
        pos += len(line) + 1
    return _drop_absorbed_periods(out)


def _next_filled(lines: list[str], n: int) -> str:
    """The next line after line n with something on it ("Exhibit No. / 12": the line wrapped)."""
    return next((ln for ln in lines[n + 1 :] if ln.strip()), "")


def _wrapped_article(line: str, m: re.Match, last_qa: str, prev_line: str,
                     capitals: bool = False) -> bool:  # fmt: skip
    """Whether a line that starts "A " is a wrapped line beginning with the article (CAT
    exports break every line) rather than an answer: the line before was an answer too or
    stopped mid-sentence ("Q. Did you see / A man come in?"), and the line reads like the
    rest of a sentence: the next word is in lower case (or a number, or the text is all
    capitals, where case says nothing), or it's still the question ("Did you see / A Ford
    truck?"). In a question, a new sentence in lower case that ends in "?" is the question
    going on ("... of the fire. / A neighbor called you?")."""
    rest = line[m.end() :].strip()
    if m.group("d") != "A" or not rest:
        return False
    asking = last_qa == "Q" and rest.endswith("?")
    reads_on = rest[:1].islower() or rest[:1].isdigit() or capitals
    if not (reads_on or asking):
        return False
    mid_sentence = not _SENTENCE_END.search(prev_line)
    return last_qa == "A" or mid_sentence or (asking and rest[:1].islower())


def _drop_absorbed_periods(tokens: list[Token]) -> list[Token]:
    """An abbreviation took its period ("Mr."), but the scanner also saw that period as
    punctuation after it: take it back off ``after``."""
    out = []
    for t in tokens:
        if t.text.endswith(".") and t.text[:-1].lower() in ABBREVIATIONS and t.after[:1] == ".":
            t = replace(t, after=t.after[1:])
        out.append(t)
    return out


def mostly_capitals(text: str) -> bool:
    """Written in all capitals (some exams allow it): capitalization can't be graded."""
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 20 and sum(c.isupper() for c in letters) >= 0.9 * len(letters)


# --- contractions ----------------------------------------------------------------------------
def _contractions() -> dict[str, set[str]]:
    """Each phrase (lower case) -> the contraction groups it belongs to. "don't", "do not" ->
    {"don't"}; "can't", "cannot", "can not" -> {"can't"}; "he's" -> "he is" or "he has"."""
    groups: dict[str, list[str]] = {
        "can't": ["can not", "cannot"], "won't": ["will not"], "shan't": ["shall not"],
        "let's": ["let us"],
    }  # fmt: skip
    for verb in ("do", "does", "did", "is", "are", "was", "were", "has", "have", "had",
                 "would", "should", "could", "must", "need", "might"):  # fmt: skip
        groups[f"{verb}n't"] = [f"{verb} not"]
    endings = {
        "'m": (["i"], ["am"]),
        "'re": (["you", "we", "they", "who", "what", "there"], ["are"]),
        "'ve": (["i", "you", "we", "they", "who", "could", "would", "should", "might", "must"],
                ["have"]),
        "'ll": (["i", "you", "he", "she", "it", "we", "they", "that", "there", "who", "what"],
                ["will", "shall"]),
        "'d": (["i", "you", "he", "she", "it", "we", "they", "that", "there", "who"],
               ["would", "had"]),
        "'s": (["he", "she", "it", "that", "there", "here", "what", "who", "where", "when",
                "how"], ["is", "has"]),
    }  # fmt: skip
    for end, (subjects, verbs) in endings.items():
        for s in subjects:
            groups[f"{s}{end}"] = [f"{s} {v}" for v in verbs]
    phrases: dict[str, set[str]] = {}
    for c, expansions in groups.items():
        for p in (c, *expansions):
            phrases.setdefault(p, set()).add(c)
    return phrases


CONTRACTION_GROUPS = _contractions()


def contraction_equal(a: list[str], b: list[str]) -> bool:
    """Whether two different phrases are the same contraction written differently."""
    pa, pb = " ".join(a), " ".join(b)
    return pa != pb and bool(CONTRACTION_GROUPS.get(pa, set()) & CONTRACTION_GROUPS.get(pb, set()))


def maybe_contraction(word: str) -> bool:
    return word in CONTRACTION_GROUPS


# --- numbers ---------------------------------------------------------------------------------
_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}  # fmt: skip
_TENS = {w: 10 * i for i, w in enumerate(
    "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}  # fmt: skip
_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000, "billion": 1_000_000_000}
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13,
    "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "thirtieth": 30, "fortieth": 40, "fiftieth": 50,
    "sixtieth": 60, "seventieth": 70, "eightieth": 80, "ninetieth": 90, "hundredth": 100,
}  # fmt: skip
_UNIT_WORDS = {"dollars": "$", "dollar": "$", "percent": "%"}
NUMBER_WORDS = set(_UNITS) | set(_TENS) | set(_SCALES) | set(_ORDINALS) | {"and", "oh"} | {
    "o'clock", "point", "cents", "cent"} | set(_UNIT_WORDS)  # fmt: skip
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"}  # fmt: skip
_DIGITS = re.compile(r"^(?P<cur>\$)?(?P<n>\d+(?:,\d{3})*(?:\.\d+)?)(?P<ord>st|nd|rd|th)?"
                     r"(?P<pct>%)?$")  # fmt: skip
_CLOCK = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})$")


@dataclass(frozen=True)
class Number:
    value: str  # "1985", "9:30", "3.5"
    ordinal: bool = False
    unit: str = ""  # "$" or "%"


def is_numeric(word: str) -> bool:
    return word in NUMBER_WORDS or word[:1].isdigit() or word[:2].startswith("$")


def number_values(words: list[str]) -> set[Number]:
    """What a run of tokens (lower case) can mean as a number: digits ("$5", "1,985", "9:30",
    "1st") or words ("five dollars", "nineteen eighty-five", "nine thirty", "first").
    Empty if it isn't a number."""
    if not words:
        return set()
    if len(words) == 1 and (m := _CLOCK.match(words[0])):
        h, mi = int(m["h"]), int(m["m"])
        return {Number(f"{h}:{mi:02d}")}
    if len(words) == 1 and (m := _DIGITS.match(words[0])):
        unit = "$" if m["cur"] else "%" if m["pct"] else ""
        return {Number(_amount(m["n"], unit), bool(m["ord"]), unit)}
    if words[-1] in ("cents", "cent"):
        return _dollars_and_cents(words)
    unit = ""
    if words[-1] in _UNIT_WORDS:
        unit, words = _UNIT_WORDS[words[-1]], words[:-1]
        if len(words) == 1 and (m := _DIGITS.match(words[0])) and not m["cur"] and not m["pct"]:
            return {Number(_amount(m["n"], unit), False, unit)}  # "5 dollars"
    if len(words) == 2 and words[1] in _SCALES and words[1] != "hundred" and \
            (m := _DIGITS.match(words[0])) and not m["ord"] and not m["pct"]:  # fmt: skip
        # "$2 million", "2.5 million dollars"
        if m["cur"] and unit:
            return set()
        value = Decimal(m["n"].replace(",", "")) * _SCALES[words[1]]
        unit = unit or ("$" if m["cur"] else "")
        return {Number(_decimal_text(value), False, unit)}
    if "point" in words:
        return _decimal_words(words, unit)
    if words and words[-1] == "o'clock":
        h = _count(words[:-1])  # "nine o'clock", "9 o'clock"
        return {Number(f"{h}:00")} if h is not None and 1 <= h <= 12 else set()
    if not words or any(w not in NUMBER_WORDS or w in _UNIT_WORDS for w in words):
        return set()
    out = set()
    ordinal = words[-1] in _ORDINALS
    if ordinal:
        base = _cardinal(words[:-1]) if len(words) > 1 else 0
        if base is not None:
            out.add(Number(str(base + _ORDINALS[words[-1]]), True, unit))
        return out
    n = _cardinal(words)
    if n is not None:
        out.add(Number(str(n), False, unit))
    # a year said in two parts: "nineteen eighty five", "twenty twenty" (not "twenty one":
    # that's 21; 2001 is "twenty oh one")
    for cut in range(1, len(words)):
        hi, lo = _cardinal(words[:cut]), _cardinal(words[cut:])
        if hi is not None and lo is not None and 10 <= hi <= 99 and 10 <= lo <= 99 and \
                words[cut] != "and":  # fmt: skip
            out.add(Number(str(hi * 100 + lo), False, unit))
        if hi is not None and lo is not None and 1 <= hi <= 12 and 10 <= lo <= 59 and not unit:
            out.add(Number(f"{hi}:{lo:02d}"))  # "nine thirty"
        elif hi is not None and 1 <= hi <= 99 and words[cut : cut + 1] == ["oh"]:
            lo2 = _cardinal(words[cut + 1 :])
            if lo2 is not None and 1 <= lo2 <= 9:
                if hi <= 12:
                    out.add(Number(f"{hi}:{lo2:02d}"))  # "nine oh five"
                    out.add(Number(f"{hi}0{lo2}"))  # "nine oh five" -> 905
                if hi >= 10:
                    out.add(Number(str(hi * 100 + lo2)))  # "nineteen oh five" -> 1905
    return out


def same_whole_hour(a: set[Number], b: set[Number]) -> bool:
    """ "7:00" and "seven" (or "7"): the same time, when a.m. or p.m. follows."""
    plain = {f"{n.value}:00" for n in a | b
             if not n.ordinal and not n.unit and n.value in _HOURS}  # fmt: skip
    clock_a, clock_b = ({n.value for n in s if n.value.endswith(":00")} for s in (a, b))
    # one side is written as a clock time, the other as the bare hour
    return bool(plain & (clock_a ^ clock_b))


_HOURS = {str(h) for h in range(1, 13)}


def _decimal_text(value: Decimal) -> str:
    """2500000 for 2.5 million; "2500000.5" keeps its fraction."""
    return str(int(value)) if value == value.to_integral_value() else format(value.normalize(), "f")


def _decimal_words(words: list[str], unit: str) -> set[Number]:
    """ "three point five" -> 3.5; "point five" -> 0.5. Each digit after "point" is said
    alone ("three point one four")."""
    cut = words.index("point")
    whole = _cardinal(words[:cut]) if cut else 0
    digits = [_UNITS.get(w) for w in words[cut + 1 :]]
    if whole is None or not digits or any(d is None or d > 9 for d in digits):
        return set()
    return {Number(f"{whole}." + "".join(map(str, digits)), False, unit)}


def _dollars_and_cents(words: list[str]) -> set[Number]:
    """ "twelve dollars and fifty cents" (or "12 dollars 50 cents") -> $12.50."""
    if "dollars" in words:
        cut = words.index("dollars")
    elif "dollar" in words:
        cut = words.index("dollar")
    else:
        return set()
    dollars, cents = words[:cut], words[cut + 1 : -1]
    if cents[:1] == ["and"]:
        cents = cents[1:]
    d, c = _count(dollars), _count(cents)
    if d is None or c is None or not 0 <= c <= 99:
        return set()
    return {Number(f"{d}.{c:02d}", False, "$")}


def _count(words: list[str]) -> int | None:
    """A whole number written as one run of digits ("12", "1,500") or in words."""
    if len(words) == 1 and re.fullmatch(r"\d+(?:,\d{3})*", words[0]):
        return int(words[0].replace(",", ""))
    if not words or any(w not in NUMBER_WORDS for w in words):
        return None
    return _cardinal(words)


def _amount(digits: str, unit: str) -> str:
    """ "1,500" -> "1500"; dollars with no cents are the whole amount ("$5.00" = "$5", said
    "five dollars"). Other decimals keep their zeros: "5.0" may be a measurement's precision."""
    n = digits.replace(",", "")
    return n.split(".")[0] if unit == "$" and re.fullmatch(r"\d+\.0+", n) else n


def _cardinal(words: list[str]) -> int | None:
    """ "one hundred and twenty five" -> 125; None if it isn't a plain cardinal."""
    if not words or words[0] in ("and", "oh"):
        return None
    total, current, last = 0, 0, ""
    for w in words:
        if w == "and":
            if last not in _SCALES:
                return None
        elif w in _UNITS:
            if last in _UNITS or (last in _TENS and _UNITS[w] >= 10):
                return None
            if w == "zero" and len(words) > 1:
                return None
            current += _UNITS[w]
        elif w in _TENS:
            if last in _UNITS or last in _TENS:
                return None
            current += _TENS[w]
        elif w in _SCALES:
            if last == "":
                current = 1  # "hundred" = 100
            elif last == "and" or (last in _SCALES and not (last == "hundred"
                                                            and _SCALES[w] > 100)):  # fmt: skip
                return None  # "five hundred thousand" is fine; "thousand hundred" isn't
            if _SCALES[w] == 100:
                if current >= 100:
                    return None
                current *= 100
            else:
                total += current * _SCALES[w]
                current = 0
        else:
            return None
        last = w
    return None if last == "and" else total + current
