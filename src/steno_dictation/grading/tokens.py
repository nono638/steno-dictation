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
from fractions import Fraction
from functools import lru_cache

# A line may start with a list bullet, and Q, A, or a speaker may be in bold or brackets
# ("**Q.** Where", "(Q) Where"): decoration, not words.
_START = r"^[ \t]*(?:[-*>#•·▪◦‣●○]+[ \t]+)?[*_(\[]*"
# Q or A with something after it that says it isn't a word: "Q." "Q:" "Q)" "[Q]" "Q --", also
# with the first word right against it ("Q.Where", but not "A.M." or "A.B.C.").
_QA = re.compile(
    _START + r"(?P<d>[QAqa])[*_]*(?P<m>[ \t]?[.:)\]]+(?!(?:[a-zA-Z]\.|[mM]\b))[*_)\]]*"
    r"|[ \t]?(?:-+|[/>;,])[*_)\]]*(?=\s|$)|(?=\t|  |$))"
)
_QA_LOOSE = re.compile(_START + r"(?P<d>[QAqa])(?P<m>)(?=[ \t])")  # "A Yes." among Q lines
_QA_WORD = re.compile(
    _START
    + r"(?P<d>(?i:question|ques|answer|ans))[*_]*(?P<m>[.:)\]]+[*_)\]]*|[ \t]?-+(?=\s|$)|[ \t]*$)"
)
_QA_NAMES = {"question": "Q", "ques": "Q", "answer": "A", "ans": "A"}
_INLINE_Q = re.compile(r"[.?!:][\"')\]]*[ \t]+Q[.:]")  # Q and A with the line breaks lost
_SENTENCE_END = re.compile(r"[.?!][\"')\]]*[ \t]*$")
# speaker labels as CAT software writes them (MR. HARRIS:) or as typed (Mr. Harris:)
_MORE_NAMES = r"(?:\s+[A-Z][A-Za-z'\-]*\.?){0,3}"
_TITLE = rf"(?i:(?:mr|ms|mrs|dr|miss)\.?\s+[a-z][a-z'\-]*)\.?{_MORE_NAMES}"
_COURT_ROLE = (r"court\s+reporter|court|witness|clerk|bailiff|reporter|defendant|plaintiff|"
               r"interpreter|juror|videographer|foreperson|marshal|deputy")  # fmt: skip
# an attorney by whose side they're on: "PLAINTIFF'S COUNSEL", "ATTORNEY FOR THE DEFENDANT",
# "THE PROSECUTOR" (2026-12-24)
_SIDE = (
    r"(?:plaintiff|defendant|defen[sc]e|prosecution|state|government|people|petitioner|"
    r"respondent|appellant|appellee|opposing|examining|cross[ -]examining)(?:'?s'?)?"
)
_COUNSEL = (
    r"(?i:(?:the\s+)?(?:" + _SIDE + r"\s+)?(?:counsel|attorney|lawyer|prosecutor)"
    r"(?:\s+(?:for|of)\s+(?:the\s+)?" + _SIDE + r")?)"
)
_JUROR = r"(?i:(?:prospective\s+)?juror(?:\s+(?:no\.?\s*|number\s+)?\d+)?)"
_LABEL = re.compile(
    _START + rf"(?P<d>(?:(?i:by)\s+)?(?:THE\s+[A-Z]+(?:\s+[A-Z]+)?|(?i:the\s+(?:{_COURT_ROLE}))|"
    rf"{_TITLE}|{_COUNSEL}|{_JUROR}))[*_]*\s*(?P<m>:)"
)
# a byline alone on its line, with or without its colon: "BY MR. SMITH", "By plaintiff's counsel",
# "BY JONES:" (a bare name needs the colon, and capitals)
_BYLINE = re.compile(
    _START + rf"(?P<d>(?i:by)\s+(?:(?:{_TITLE}|{_COUNSEL})(?=[*_)\]]*\s*:?[*_)\]]*\s*$)|"
    r"[A-Z][A-Z'\-]+(?:\s+[A-Z][A-Z'\-]+){0,2}(?=[*_)\]]*\s*:[*_)\]]*\s*$)))"
    r"[*_)\]]*\s*(?P<m>:?)[*_)\]]*\s*$"
)
# the same in the middle of a line: only as CAT software writes them, in capitals
_LABEL_INLINE = re.compile(
    r"(?P<d>(?:BY\s+)?(?:THE\s+[A-Z]+(?:\s+[A-Z]+)?|(?:MR|MS|MRS|DR|MISS)\.?(?:\s+[A-Z][A-Z'\-]*)"
    r"{1,3}))\s*:"
)
# a caliber: ".45-caliber" is said "forty-five caliber", so its point isn't a decimal point
_CALIBER = (r"\d{2,3}[ \-]?(?i:cal(?:iber)?|revolver|pistol|handgun|rifle|magnum|automatic|"
            r"semiautomatic|special|shells?|casings?|bullets?|rounds?|cartridges?|slugs?|gun)\b"
            r"|30-0?6\b")  # fmt: skip
# ".38" alone is a caliber too ("a .38 in his hand"), or a part of 1: written 38 or 0.38
_CALIBERS = {".22", ".32", ".38", ".44", ".45", ".223", ".270", ".308", ".357", ".380"}
_TOKEN = re.compile(
    # "1/2" (but "9/11" and "1/2/2020" are separate numbers), "$5", ".08", "1,985" (but
    # "July 5,2020" is two numbers), "9:30", "1990's", "12TH" in all capitals too
    r"(?P<num>(?:(?<![\d/.])(?:1/2|[12]/3|[13]/4|[1357]/8)(?![\d/])"
    rf"|(?:\$[ \t]?)?(?:\d+|(?<![\w.)\]])\.(?!{_CALIBER})\d+)(?:,\d{{3}}(?!\d)|[.:]\d+)*"
    r"(?i:st|nd|rd|th|'?s(?![^\W_]))?)(?:[ \t]?%)?)"
    # the same abbreviation with or without its spaces and last period
    r"|(?P<abbr>\b(?i:ph)(?:\.[ ]?(?i:d)\b\.?|[ ]?(?i:d)\b)|(?<=\d )[aApP]\. [mM]\b\.?"
    r"|\b(?:U\. S|D\. C|M\. D)\b\.?|(?:[^\W\d_]\.){2,}(?:[^\W\d_]\b(?![.']))?"
    r"|\b(?:[aApP]\.[mM]|U\.S|D\.C|M\.D)\b)"
    r"|(?P<word>[^\W\d_]+(?:'[^\W\d_]+)*'?)"
    rf"|(?P<punct>--|[?!,;:]|\.(?!{_CALIBER}))"
)
# words written with a period that isn't the end of a sentence
ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "no", "vs", "v", "inc", "co", "mt", "ave", "rd",
    "etc", "approx", "dept", "fig", "lt", "sgt", "capt", "det", "ft", "oz", "lb", "lbs",
}  # fmt: skip
# 'in single quotes' (not "'em" or "'til", nor the apostrophes in "don't" and "the boys' car")
_INSIDE = r"(?:[^'\"]|(?<=[^\W_])'(?=[^\W_])){1,300}?'(?![^\W_])"
_QUOTED = re.compile(
    r"(?<![^\W_])'(?!(?i:em|til|cause|tis|twas|n|bout|round)\b)(?=[^\W\d_])" + _INSIDE
)
_QUOTE_GOES_ON = re.compile(_INSIDE)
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
    first: bool = False  # the first thing on its line
    mark: str = ""  # what showed that a designation is one ("." in "Q."; "" for "A Yes.")
    name: str = ""  # which designation it stands for, if not its text ("Q" for "Question:")

    @property
    def key(self) -> str:
        """What the aligner compares: lower case, no periods (a.m. = am; the period is
        graded separately) except a decimal point ("3.5" isn't "35"), designations marked so
        they never match a word."""
        if self.designation:
            return "¶" + _label_name(self.name or self.text)
        return re.sub(r"\s", "", without_periods(self.text.lower()))  # "Ph. D." = "PhD"


def _label_name(text: str) -> str:
    """ "Mr. Smith" and "MR SMITH" -> "MR SMITH": one speaker however the label is written."""
    return " ".join(text.upper().replace(".", " ").split())


_ATTORNEY = re.compile(r"BY |(?:MR|MS|MRS|DR|MISS) |.*\b(?:COUNSEL|ATTORNEY|LAWYER|PROSECUTOR)\b")


def names_an_attorney(label: str) -> bool:
    """Whether a label (as in ``Token.key``) is a byline or says which attorney is speaking, by
    name or by side: "BY MR HARRIS", "MS OKAFOR", "PLAINTIFF'S COUNSEL"."""
    return bool(_ATTORNEY.match(label))


_PERIOD = re.compile(r"\.(?!(?<![^\W\d_]\.)\d)")  # a period, unless it's a decimal point


def without_periods(text: str) -> str:
    """ "a.m." -> "am", "Mr." -> "Mr"; a decimal point stays ("$5.00", "3.5", ".5")."""
    return _PERIOD.sub("", text)


def clean(text: str) -> tuple[str, bool]:
    """Normalize what different programs write (BOM, line endings, Unicode forms, curly quotes,
    non-breaking spaces) and strip what CAT exports add around the words: page numbers, running
    heads, line numbers (beside the text or on lines of their own), timecodes. Returns the text
    and whether line numbers (or timecodes) were removed."""
    text = re.sub("\r\n|[\r\v\x85\u2028\u2029]", "\n", text)
    # before NFKC, which would make "´" a space and "3½" 31/2
    text = _FRACTION.sub(" ", text.translate(_APOSTROPHES))
    # NFKC: accents typed as two characters ("é" as e + accent), ligatures ("ﬁ"), "…", the
    # non-breaking hyphen; then characters that show nothing (soft hyphen, zero-width space)
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "\xa0": " ",
                                         "—": "--", "–": "-", "‐": "-",
                                         "\u2044": "/"}))  # fmt: skip
    lines = _drop_running_heads(_drop_page_numbers(text.split("\f")))
    numbers_alone = _line_numbers_alone(lines)
    if numbers_alone:
        lines = [ln for n, ln in enumerate(lines) if n not in numbers_alone]
    # "10:15:32  1  Q." and "1  10:15:32  Q." are both written
    lines, times = _drop_times(lines)
    lines, numbered = _drop_line_numbers(lines)
    if numbered and not times:
        lines, times = _drop_times(lines)
    # a list with "o" for its bullets (Word saved as text)
    if _mostly(lines, _O_BULLET):
        lines = [_O_BULLET.sub("", ln, count=1) for ln in lines]
    return "\n".join(lines), bool(numbers_alone) or times or numbered


_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))
_APOSTROPHES = str.maketrans(dict.fromkeys("`´′ʼ＇", "'"))
_FRACTION = re.compile(r"(?<=\d)(?=[\u00bc-\u00be\u2150-\u215e])")
_O_BULLET = re.compile(r"^[ \t]*o[ \t]+(?=\S)")

# CAT software prints line numbers (1-25) down the left margin; a transcript where most lines
# start with one has them stripped.
_LINE_NUMBER = re.compile(r"^[ \t]*(\d{1,2})(?:[ \t]+|$)")
# other ways of writing them, stripped only when they also count up: "1. Q.", "1) Q.", "1 | Q."
# or past 99; "1Q."; and at the right edge
_COUNTED_NUMBERS = (
    re.compile(r"^[ \t]*(\d{1,4})(?:[ \t]?[.):|])?(?:[ \t]+|$)"),
    re.compile(r"^[ \t]*(\d{1,2})(?=[^\W\d_]|[\"'(])"),
    re.compile(r"(?:^|[ \t]{2,})(\d{1,2})[ \t]*$"),
)
_AM_PM = r"(?P<half>[ ]?[AaPp]\.?[Mm]\b\.?)?"
_TIME = r"[\[(]?(\d{1,2}:\d{2}:\d{2})(?:[:;.,]\d{2,3})?" + _AM_PM + r"[\])]?"
_TIMECODE = re.compile(rf"^[ \t]*{_TIME}(?:[ \t]+|$)")
_TIMECODE_END = re.compile(rf"(?:^|[ \t]{{2,}}){_TIME}[ \t]*$")
_CLOCK_TIME = re.compile(  # "10:15  Q."
    rf"^[ \t]*[\[(]?(\d{{1,2}}:\d{{2}}){_AM_PM}[\])]?(?:[ \t]+|$)"
)
_NUMBER_ALONE = re.compile(r"^[ \t]*(\d{1,2})[ \t]*$")
_PAGE_NUMBER = re.compile(
    r"^[ \t]*(?:(?i:page)[ \t]+)?-?[ \t]*(\d{1,4})[ \t]*(?:(?i:of)[ \t]+\d{1,4}[ \t]*)?-?[ \t]*$"
)


def _mostly(lines: list[str], pattern: re.Pattern) -> bool:
    """Whether most lines with something on them (at least 60%, and 3) match."""
    filled = [ln for ln in lines if ln.strip()]
    n = sum(bool(pattern.search(ln)) for ln in filled)
    return n >= 3 and n >= 0.6 * len(filled)


def _counts_up(values: list[int]) -> bool:
    """1, 2, 3, ... starting over at 1 on each page, give or take a line."""
    steps = sum(b in (1, a + 1) for a, b in zip(values, values[1:], strict=False))
    return steps >= 0.8 * (len(values) - 1)


def _drop_line_numbers(lines: list[str]) -> tuple[list[str], bool]:
    for pattern in _COUNTED_NUMBERS:
        if _mostly(lines, pattern) and _counts_up(
                [int(m[1]) for ln in lines if (m := pattern.search(ln))]):  # fmt: skip
            return [pattern.sub("", ln, count=1) for ln in lines], True
    if _mostly(lines, _LINE_NUMBER):
        return [_LINE_NUMBER.sub("", ln, count=1) for ln in lines], True
    return _drop_every_fifth(lines)


def _drop_every_fifth(lines: list[str]) -> tuple[list[str], bool]:
    """Line numbers printed only at lines 1, 5, 10, 15, 20, and 25: each must be on the line it
    names, counting 25 lines to the page, all the way down."""
    filled = [n for n, ln in enumerate(lines) if ln.strip()]
    found = {}
    for at, n in enumerate(filled):
        m = _LINE_NUMBER.match(lines[n])
        if m and int(m[1]) in (1, 5, 10, 15, 20, 25):
            found[n] = (at + 1 - int(m[1])) % 25
    fives = sum(shift == 0 for shift in found.values())
    if fives < 4 or fives < 0.9 * len(found) or fives < 0.9 * (len(filled) // 5):
        return lines, False
    return [_LINE_NUMBER.sub("", ln, count=1) if found.get(n) == 0 else ln
            for n, ln in enumerate(lines)], True  # fmt: skip


def _drop_times(lines: list[str]) -> tuple[list[str], bool]:
    """Without the timecodes of a realtime export: "10:15:32  Q.  Where were you?". Nobody
    dictates 9:30:15 at the start of lines, so a few are enough if they only go up; a time
    without seconds must be on most lines."""
    for pattern in (_TIMECODE, _TIMECODE_END, _CLOCK_TIME):
        found = [m[1] for ln in lines if (m := pattern.search(ln))]
        values = [[int(x) for x in t.split(":")] for t in found]
        # (1:00 comes after 12:59, and 0:00 after 23:59)
        rising = all(a <= b or (a[0], b[0]) in ((12, 1), (23, 0))
                     for a, b in zip(values, values[1:], strict=False))  # fmt: skip
        needs = {_TIMECODE: rising or _mostly(lines, pattern), _TIMECODE_END: rising,
                 _CLOCK_TIME: rising and _mostly(lines, pattern)}  # fmt: skip
        if len(found) >= 3 and needs[pattern]:
            halves = sum(bool(m and m["half"]) for m in map(pattern.search, lines))
            if halves >= 0.9 * len(found):
                return [pattern.sub("", ln, count=1) for ln in lines], True
            return [pattern.sub(_without_time, ln, count=1) for ln in lines], True
    return lines, False


def _without_time(m: re.Match) -> str:
    """Where the margin's times have no AM or PM, one after a time was dictated: "10:15:26 am not
    going", on a wrapped line."""
    half = m["half"] or ""
    return f"{half.strip()} " if half.startswith(" ") and m.group().strip()[-1] not in "])" else ""


def _drop_page_numbers(pages: list[str]) -> list[list[str]]:
    """The lines of each page, without a page number at the top or bottom (a line with only a
    number or "Page N", next to a form feed), one set far to the right, or ones that count up
    from 1 a page apart (exports without form feeds)."""
    split = [page.split("\n") for page in pages]
    places = [(p, n) for p, page in enumerate(split) for n, ln in enumerate(page) if ln.strip()]
    chain: list[tuple[int, tuple[int, int]]] = []  # the numbers 1, 2, 3, ...: (nth line, place)
    for at, (p, n) in enumerate(places):
        m = _PAGE_NUMBER.match(split[p][n])
        if not m or int(m[1]) != len(chain) + 1:
            continue
        # the foot of a short last page comes sooner
        foot = at == len(places) - 1 and (len(chain) >= 2 or not split[p][n].strip().isdigit())
        if not chain or at - chain[-1][0] >= 20 or foot:
            chain.append((at, (p, n)))
    counted = {place for _, place in chain} if len(chain) >= 2 else set()
    out = []
    for p, lines in enumerate(split):
        filled = [n for n, ln in enumerate(lines) if ln.strip()]
        edges = {filled[0], filled[-1]} if filled else set()

        def is_page_number(n, ln, edges=edges, filled=filled, p=p):
            if not (m := _PAGE_NUMBER.match(ln)):
                return False
            # the only page (in capitals, "PAGE 1" below the words can be dictated)
            said = (
                re.match(r"[ \t]*-.*-[ \t]*$", ln)
                or ln.strip(" \t-").startswith("P")
                and (" of " in ln.lower() or m[1] == "1" and ("Page" in ln or n == filled[0]))
            )
            return ((p, n) in counted or len(ln) - len(ln.lstrip()) >= 30
                    or n in edges and (len(pages) > 1 or said))  # fmt: skip

        out.append([ln for n, ln in enumerate(lines) if not is_page_number(n, ln)])
    return out


# what a running head has and a line of dictation seldom does: a number, a gap, a dash
_PRINTED = re.compile(r"\d|\S(?:[ ]{2,}|\t)\S|\s-{1,2}\s")
_SPEAKER_ALONE = re.compile(r"^\s*(?:(?:by|the)\s|(?:mr|ms|mrs|dr|miss)\b|.*:\s*$)", re.I)


def _drop_running_heads(pages: list[list[str]]) -> list[str]:
    """All the lines, without the heads and feet printed on every page ("Jane Doe - Direct",
    "Acme Reporting   Page 3"). To never lose dictated words, a line goes only if it's the same
    (but for its numbers) at the edge of nearly every page, or again and again a page apart; it
    can't be a sentence, a question or answer, somebody speaking, or anything that reads like
    plain words (a title, "Jane Doe Direct", only at the edge of three pages or more)."""

    numbered_right = _mostly([ln for p in pages for ln in p], _COUNTED_NUMBERS[2])

    def head(ln: str, printed: bool) -> str:
        said = ln  # without a line number or timecode, which make any line look printed
        for pattern in (_TIMECODE, _CLOCK_TIME, *_COUNTED_NUMBERS[:2], _TIMECODE_END,
                        *_COUNTED_NUMBERS[2:][:numbered_right]):  # fmt: skip
            said = pattern.sub("", said, count=1)
        if (not said.strip() or said.strip()[0].islower() or _SENTENCE_END.search(said)
                or _line_designation(said) or _SPEAKER_ALONE.match(said)
                or not _PRINTED.search(said.strip())
                and (printed or not said.istitle())):  # fmt: skip
            return ""
        return re.sub(r"\d+", "0", " ".join(ln.split()))

    full = [p for p in pages if any(ln.strip() for ln in p)]
    if len(full) >= 2:
        for edge in (0, -1):
            for _ in range(2):  # a head can be two lines
                spots = [[n for n, ln in enumerate(p) if ln.strip()] for p in full]
                heads = [head(p[s[edge]], len(full) < 3) if s else ""
                         for p, s in zip(full, spots, strict=True)]  # fmt: skip
                common = max(sorted(set(heads)), key=heads.count)
                if not common or heads.count(common) < max(2, 0.8 * len(full)):
                    break
                for p, s, h in zip(full, spots, heads, strict=True):
                    if h == common:
                        del p[s[edge]]
    lines = []
    for n, p in enumerate(pages):
        lines += [*([""] if n else []), *p]  # a page break separates like a blank line
    places: dict[str, list[int]] = {}
    for at, n in enumerate([n for n, ln in enumerate(lines) if ln.strip()]):
        if h := head(lines[n], True):
            places.setdefault(h, []).append(at)
    gone = set()
    end = sum(bool(ln.strip()) for ln in lines) - 1
    for h, at in places.items():
        gaps = [b - a for a, b in zip(at, at[1:], strict=False)]
        # the foot (of up to four lines) of a short last page comes sooner
        full_pages = gaps[:-1] if at[-1] >= end - 3 else gaps
        if len(gaps) >= 2 and min(full_pages) >= 20 and max(gaps) - min(full_pages) <= 2:
            gone.add(h)
    return [ln for ln in lines if not (gone and head(ln, True) in gone)]


def _line_numbers_alone(lines: list[str]) -> set[int]:
    """Lines that are only a CAT line number (1-25), when an export put each number on its
    own line (a PDF whose margin numbers sit off the text's baseline): the numbers count up
    from 1 again and again. Their indexes, or an empty set."""
    found = [(n, int(m[1])) for n, ln in enumerate(lines) if (m := _NUMBER_ALONE.match(ln))]
    if len(found) < 3 or any(v < 1 or v > 25 for _, v in found):
        return set()
    filled = sum(bool(ln.strip()) for ln in lines)
    if not _counts_up([v for _, v in found]) or len(found) < 0.25 * filled:
        return set()
    return {n for n, _ in found}


def tokenize(text: str) -> list[Token]:
    """Tokens of already-cleaned text (offsets point into it). Where a Q, an A, or a speaker
    can't be told from a word by this text alone, it's a first guess: see ``reconcile``."""
    out: list[Token] = []
    lines = text.split("\n")
    starts = [m for ln in lines if (m := _line_designation(ln)) and _is_q(m)]
    qa_text = bool(starts) or bool(_INLINE_Q.search(text))
    lower_qa = bool(starts) and all(m["d"].islower() for m in starts)  # "q where / a home"
    capitals = mostly_capitals(text)
    closing = _closing_quotes(text)
    pos, last_qa, prev_line = 0, "", ""
    for n_line, line in enumerate(lines):
        body, before = 0, len(out)
        m = _line_designation(line)
        if m and m.re in (_LABEL, _BYLINE):
            ended = (
                not prev_line or _SENTENCE_END.search(prev_line) or prev_line.rstrip()[-1] == ":"
            )
            if not m["d"].isupper() and not ended:
                m = None  # a wrapped line: "I told / the witness: sit down"
        elif m:
            clear = m["m"].strip()[:1] in (".", ":") and m["m"] and not m["d"].islower()
            if not qa_text and not _is_q(m) and not clear:
                m = None  # no questions here: "A lot of people", "A  verdict"
            elif not m["m"] and m["d"].islower() and not lower_qa:
                m = None  # "a man" on a wrapped line, among "Q."s
            elif m.re is _QA_LOOSE and _wrapped_article(
                    line, m, last_qa, prev_line, capitals):  # fmt: skip
                m = None
        if m:
            d = m["d"]
            wide = m.re is _QA and not m["m"] and line[m.end() :].strip()  # "A   Yes"
            out.append(Token(re.sub(r"\s+", " ", d), pos + m.start("d"), pos + m.end("d"),
                             designation=True, mark="\t" if wide else m["m"].strip(" \t*_"),
                             name=_QA_NAMES.get(d.lower(), "")))  # fmt: skip
            body = m.end()
            last_qa = out[-1].key[1:] if out[-1].key in ("¶Q", "¶A") else ""
        first = len(out)
        while t := _TOKEN.search(line, body):
            body = t.end()
            if t.lastgroup == "punct":
                if out and not out[-1].designation:
                    out[-1] = replace(out[-1], after=out[-1].after + t.group())
                continue
            if t.lastgroup == "word" and (d := _inline(line, t, out, qa_text, capitals)):
                name, body = d
                out.append(Token(re.sub(r"\s+", " ", name), pos + t.start(),
                                 pos + t.start() + len(name), designation=True,
                                 mark=line[body - 1]))  # fmt: skip
                last_qa = name if name in ("Q", "A") else ""
                continue
            word, start, end = t.group(), pos + t.start(), pos + t.end()
            if end - 1 in closing:
                word, end = word[:-1], end - 1  # the quotation mark in "He said 'stop' twice"
            if (t.lastgroup == "word" and word.lower() in ABBREVIATIONS
                    and line[t.end():t.end() + 1] == "."
                    and (word != "V" or capitals)  # "V. A. N. C. E.", not "Smith v. Jones"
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
        if len(out) > before:
            out[before] = replace(out[before], first=True)
        if line.strip():
            prev_line = line
        pos += len(line) + 1
    return _drop_absorbed_periods(out)


def _closing_quotes(text: str) -> set[int]:
    """Where a single quotation mark ends a quotation right after a word, as an apostrophe would
    ("stop'"): quotation marks are never graded, a possessive's apostrophe is."""
    found, at = set(), 0
    while m := _QUOTED.search(text, at):
        at = m.end()
        later = _QUOTE_GOES_ON.match(text, at) if text[at - 2] == "s" else None
        if later and text[later.end() - 2] != "s":
            at = later.end()  # "'the boys' car'": the first is the possessive's
        found.add(at - 1)
    return found


def _line_designation(line: str) -> re.Match | None:
    """The Q, A, or speaker label a line starts with, or could."""
    return (_LABEL.match(line) or _BYLINE.match(line) or _QA.match(line) or _QA_WORD.match(line)
            or _QA_LOOSE.match(line))  # fmt: skip


def _is_q(m: re.Match) -> bool:
    return m["d"][:1] in "Qq"


def _inline(line: str, t: re.Match, out: list[Token], qa_text: bool,
            capitals: bool) -> tuple[str, int] | None:  # fmt: skip
    """The Q., A., or speaker label (in capitals) at word ``t`` inside a line, and where it
    ends: a transcript whose line breaks were lost. Only where a sentence or a label just
    ended: "Vitamin A. It" is a word."""
    if not out:
        return None
    prev = out[-1]
    after_label = prev.designation and prev.key not in ("¶Q", "¶A")
    if not after_label and (prev.designation or not any(c in ".?!" for c in prev.after)):
        return None
    if qa_text and t.group() in ("Q", "A") and line[t.end() : t.end() + 1] in (".", ":"):
        return t.group(), t.end() + 1
    if not capitals and (m := _LABEL_INLINE.match(line, t.start())):
        return m["d"], m.end()
    return None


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
    going on ("... of the fire. / A neighbor called you?"). A first guess: ``reconcile``
    settles it with the answer key."""
    rest = line[m.end() :].strip()
    if m.group("d").upper() != "A" or not rest:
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


# --- the key settles what's a designation ----------------------------------------------------
def reconcile(kt: list[Token], at: list[Token]) -> tuple[list[Token], list[Token]]:
    """The two texts' tokens, with the transcript's doubtful ones read the way the answer key
    reads them, because layout alone can't tell: "A" is an answer in "Who? A. A. Smith left."
    and a word in "Look at Exhibit A. Yes." Lined up with the key's

    - Q and A, a transcript's "A" becomes a designation or a word, whichever the key has there;
    - speaker labels, "THE COURT" with no colon, "COURT:", or "Smith:" becomes the label;
      "THE WITNESS:" and "A." stand for each other;
    - spelled-out words, "VANCE" becomes the letters of "V-A-N-C-E".

    Only what the student wrote is read again: a missing, extra, or swapped Q, A, or word stays
    one, and so does a wrong letter."""
    kt = _join_initials(kt, None)
    initials = {t.key for t in kt if _capital_letters(t) and len(t.key) > 1}
    return _reconcile(kt, _join_initials(_bylines_before_q(kt, at), initials))


def _join_initials(tokens: list[Token], known: set[str] | None) -> list[Token]:
    """ "J. P. Morgan" -> "J.P. Morgan": initials are one word however they're spaced. In the
    transcript, only those the key has (``known``), because an "A." there can be an answer."""
    out: list[Token] = []
    j = 0
    while j < len(tokens):
        n = 0
        while j + n < len(tokens) and _initial(tokens[j + n]):
            n += 1
            if tokens[j + n - 1].after != ".":
                break  # "J. P., who": a comma ends them
        while n > 1 and known is not None and (
                "".join(t.text for t in tokens[j : j + n]).lower() not in known):  # fmt: skip
            n -= 1
        ends = j > 0 and any(c in ".?!" for c in tokens[j - 1].after)
        if known is not None and ends and tokens[j].text in ("Q", "A"):
            n = 1  # "Who did? A. J. Smith did."
        if n < 2:
            out.append(tokens[j])
            j += 1
            continue
        run = tokens[j : j + n]
        out.append(replace(run[-1], text="".join(f"{t.text}." for t in run), start=run[0].start,
                           end=run[-1].end + 1, after=run[-1].after[1:],
                           first=run[0].first))  # fmt: skip
        j += n
    return out


def _initial(t: Token) -> bool:
    """ "J.": a capital letter with a period."""
    return (not t.designation and len(t.text) == 1 and t.text.isupper() and t.after[:1] == "."
            and not t.after.startswith(".."))  # fmt: skip


def _bylines_before_q(kt: list[Token], at: list[Token]) -> list[Token]:
    """ "Q. (BY MR. HARRIS) Where" says what "BY MR. HARRIS:" on the line before the Q does: the
    examiner's name goes before its Q. Not where the key itself has those words after a Q."""
    names = {_words_of(t.name or t.text): t.name or t.text for t in kt
             if t.designation and t.key.startswith("¶BY ")}  # fmt: skip
    if not names:
        return at

    def words(t: Token) -> tuple[str, ...]:
        return _words_of(t.key[1:]) if t.designation else (t.key,)

    def follows(tokens: list[Token], j: int, name: tuple[str, ...]) -> int:
        """How many tokens from ``j`` spell out ``name``; 0 = they don't."""
        said: tuple[str, ...] = ()
        for n, t in enumerate(tokens[j : j + len(name)], 1):
            said += words(t)
            if said == name:
                return n
        return 0

    asked = [i + 1 for i, t in enumerate(kt) if t.key == "¶Q"]
    names = {w: label for w, label in names.items() if not any(follows(kt, i, w) for i in asked)}
    out: list[Token] = []
    j = 0
    while j < len(at):
        q = at[j]
        name, n = next(((w, n) for w in names if (n := follows(at, j + 1, w))), ((), 0))
        if q.key != "¶Q" or not n:
            out.append(q)
            j += 1
            continue
        # (it takes no room of its own, so the marks stay in the order of the text)
        out += [Token(names[name], q.start, q.start, designation=True, first=q.first, mark=":"), q]
        j += 1 + n
    return out


def _reconcile(kt: list[Token], at: list[Token]) -> tuple[list[Token], list[Token]]:
    from steno_dictation.grading.grade import _matches  # (grade imports this module)

    at, merged = _label_candidates(kt, at)
    spelled = _spelled_words(kt)
    maybe_spelled = {j for j, t in enumerate(at) if _capital_letters(t) in spelled}
    unsure = any(":" not in at[j].mark for j in merged)
    if not maybe_spelled and not unsure and _designation_order(kt) == _designation_order(at):
        return kt, at  # nothing to settle
    K, A = [_loose_key(t) for t in kt], [_loose_key(t) for t in at]
    pairs = {j1 + x: i1 + x for tag, i1, i2, j1, _ in _matches(K, A) if tag == "equal"
             for x in range(i2 - i1)}  # fmt: skip
    if to_spell := maybe_spelled - pairs.keys():
        original = [w for j, t in enumerate(at) for w in (
            _spell_out(t) if j in to_spell else merged.get(j, [t]))]  # fmt: skip
        return _reconcile(kt, original)
    _prefer_the_same_kind(kt, at, K, A, pairs)
    _prefer_the_colon(kt, at, merged, pairs)
    no_capitals = not any(c.isupper() for t in at for c in t.text)
    upcoming = [len(kt)] * (len(at) + 1)  # where the key goes on after each transcript token
    for j in range(len(at) - 1, -1, -1):
        upcoming[j] = pairs.get(j, upcoming[j + 1])
    behind = 0
    out: list[Token] = []
    for j, t in enumerate(at):
        k = kt[pairs[j]] if j in pairs else None
        if t.designation:
            as_words = merged.get(j) or _as_words(t)
            unmatched = " ".join(["", *(w.key for w in kt[behind : upcoming[j + 1]]), ""])
            if k and k.designation and j in merged and ":" not in t.mark and _spoken(
                    t, [w.key for w in as_words], kt[behind : pairs[j]], kt[pairs[j] + 1 :],
                    at[j + 1 :]):  # fmt: skip
                out += as_words
            elif k and k.designation:
                out.append(replace(t, name=k.name or k.text))
            elif k or (t.key not in ("¶Q", "¶A") or t.name) and \
                    f" {' '.join(w.key for w in as_words)} " in unmatched:  # fmt: skip
                out += as_words  # the key has these words there, not a speaker
            elif j in merged and ":" not in t.mark:
                out += as_words  # "THE COURT" with no colon, and no such speaker there
            else:
                out.append(t)  # an extra or wrong speaker, Q, or A
        elif k and k.designation and (t.text.isupper() or t.first or no_capitals
                                      or t.after[:1] in (".", ":") and t.after):  # fmt: skip
            out.append(replace(t, designation=True, mark=t.after, after="", hyphen=False,
                               last=False, name=k.name or k.text))  # fmt: skip
        else:
            out.append(t)
        behind = pairs[j] + 1 if j in pairs else behind
    return kt, out


def _spoken(t: Token, words: list[str], before: list[Token], after: list[Token],
            written: list[Token]) -> bool:  # fmt: skip
    """Whether ``t``, lined up with one of the key's labels but written without a colon, is
    that name said aloud, its label left out: at the end of what the key has ``before`` the label
    ("Ready? Mr. Harris?" / "MR. HARRIS: ..."), or first in what comes ``after`` it ("THE COURT:
    The Court is in recess.") and not in what's ``written`` next."""
    n = len(words)
    if [w.key for w in after[:n]] == words:
        said = [w for x in written[:n] for w in _words_of(x.key.removeprefix("¶"))][:n]
        return said != words
    said_before = f" {' '.join(words)} " in " ".join(["", *(w.key for w in before), ""])
    return said_before and (not t.first or t.mark[:1] in tuple("?!,"))


def _loose_key(t: Token) -> str:
    """``Token.key`` with Q and "q", A and "a", and A and THE WITNESS the same."""
    return {"¶Q": "q", "¶A": "a", "¶THE WITNESS": "a"}.get(t.key, t.key)


def _designation_order(tokens: list[Token]) -> list[str]:
    """The designations, and the words that could be one, in order."""
    return [t.key for t in tokens if t.designation or t.key in ("q", "a")]


def _prefer_the_same_kind(kt: list[Token], at: list[Token], K: list[str], A: list[str],
                          pairs: dict[int, int]) -> None:  # fmt: skip
    """Where the key has "A. A man" and the transcript has only one A, pair it with the one it
    looks like: "A." is the designation, "A man" the word. Changes ``pairs``."""
    taken = set(pairs.values())
    for j, i in list(pairs.items()):
        if A[j] not in ("q", "a"):
            continue
        t, prev = at[j], at[j - 1] if j else None
        starts = t.first or prev is None or prev.designation or any(c in ".?!" for c in prev.after)
        marked = bool(t.mark) or (starts and t.after[:1] in (".", ":") and bool(t.after))
        if kt[i].designation == marked:
            continue
        for near in (i + 1, i - 1):
            if 0 <= near < len(kt) and near not in taken and K[near] == A[j] \
                    and kt[near].designation == marked:  # fmt: skip
                taken.remove(i)
                taken.add(near)
                pairs[j] = near
                break


def _prefer_the_colon(kt: list[Token], at: list[Token], merged: dict[int, list[Token]],
                      pairs: dict[int, int]) -> None:  # fmt: skip
    """In "Ready, Mr. Harris? / MR. HARRIS: Mr. Harris. No." the one with the colon is the key's
    speaker, not the name said just before or after it. Changes ``pairs``."""
    for j, i in list(pairs.items()):
        if j not in merged or ":" in at[j].mark or not kt[i].designation:
            continue
        for step in (1, -1):
            near = j + step
            while 0 <= near < len(at) and near not in pairs and (
                    at[near].key != at[j].key or ":" not in at[near].mark):  # fmt: skip
                near += step
            if 0 <= near < len(at) and near not in pairs:
                pairs[near] = pairs.pop(j)
                break


def _label_candidates(kt: list[Token], at: list[Token],
                      ) -> tuple[list[Token], dict[int, list[Token]]]:  # fmt: skip
    """The transcript's tokens with the words that could be one of the key's speaker labels
    joined into one ("THE COURT" with no colon, "COURT:", "Smith:"), and for each of those, by
    its place in the list, the words it was made from."""
    names: dict[tuple[str, ...], str] = {}  # its words -> the label
    for t in kt:
        if t.designation and t.key != "¶Q":
            # (THE WITNESS is another way to write the key's A)
            label = "THE WITNESS" if t.key == "¶A" else t.name or t.text
            names[_words_of(label)] = label
    short = {w[1:]: name for w, name in names.items()
             if len(w) > 1 and w[0] in ("the", "mr", "mrs", "ms", "dr", "miss")}  # fmt: skip
    if not names:
        return at, {}
    longest = max(map(len, names))
    keys = [_words_of(t.key[1:]) if t.designation else (t.key,) for t in at]
    capitals = mostly_capitals(" ".join(t.text for t in at))
    out: list[Token] = []
    merged: dict[int, list[Token]] = {}
    j = 0
    while j < len(at):
        for n in range(min(longest, len(at) - j), 0, -1):
            said = tuple(w for k in keys[j : j + n] for w in k)
            label = names.get(said) or short.get(said)
            if label and _reads_as_label(at, j, n, capitals, said in names):
                break
        else:
            out.append(at[j])
            j += 1
            continue
        words = at[j : j + n]
        merged[len(out)] = words
        out.append(Token(" ".join(t.text for t in words), words[0].start, words[-1].end,
                         designation=True, first=words[0].first,
                         mark=words[-1].mark or words[-1].after or " ", name=label))  # fmt: skip
        j += n
    return out, merged


def _words_of(label: str) -> tuple[str, ...]:
    return tuple(re.split(r"[ \-]+", _label_name(label).lower()))


def _reads_as_label(at: list[Token], j: int, n: int, capitals: bool, full: bool) -> bool:
    """Whether the words at[j:j+n], one of the key's speakers, are set apart like a label: at
    the start of a line or sentence, and followed by a colon (or, for the whole name, other
    punctuation, a gap, or the end of the line, or written in capitals, or with each word's
    first letter in capitals at the start of a line: "Mr. Harris I object")."""
    words, prev = at[j : j + n], at[j - 1] if j else None
    if any(t.designation or t.after for t in words[:-1]):
        return False
    if words[-1].designation:  # "BY" / "MR. HARRIS:" broken over two lines
        return n > 1
    if words[-1].after.startswith(":"):
        return True
    shouted = not capitals and all(t.text.isupper() for t in words)
    if not (prev is None or words[0].first or prev.designation or shouted
            or any(c in ".?!" for c in prev.after)):  # fmt: skip
        return False
    last = words[-1]
    gap = j + n < len(at) and not at[j + n].first and at[j + n].start - last.end >= 2
    named = words[0].first and all(t.text[:1].isupper() for t in words)
    return full and (shouted or bool(last.after) or gap or named or (words[0].first and last.last))


def _as_words(t: Token) -> list[Token]:
    """A designation read as words after all: "THE WITNESS" -> "THE", "WITNESS"."""
    parts = t.text.split(" ")
    out, pos = [], t.start
    for part in parts:
        out.append(Token(part, pos, pos + len(part)))
        pos += len(part) + 1
    out[0] = replace(out[0], first=t.first)
    after = "".join(c for c in t.mark if c in ".:;,")
    out[-1] = replace(out[-1], end=t.end, start=t.end - len(parts[-1]), after=after)
    return out


def _capital_letters(t: Token) -> str:
    """ "vance" for "VANCE" or "V.A.N.C.E.", else ""."""
    letters = t.text.replace(".", "")
    return letters.lower() if not t.designation and letters.isupper() and letters.isalpha() else ""


def _spelled_words(tokens: list[Token]) -> set[str]:
    """The words spelled out letter by letter, three letters or more ("V-A-N-C-E")."""
    found, run, joined = set(), "", ""
    for t in [*tokens, Token("", 0, 0)]:
        if not t.designation and len(t.key) == 1 and t.key.isalpha():
            run, joined = run + t.key, joined + t.key
            if t.hyphen:
                continue
            found.add(joined)
            joined = ""
        else:
            found |= {run, joined}
            run = joined = ""
    return {w for w in found if len(w) >= 3}


def _spell_out(t: Token) -> list[Token]:
    """ "VANCE" -> a token for each letter."""
    out = [Token(c, t.start + n, t.start + n + 1) for n, c in enumerate(t.text) if c != "."]
    period = "." if t.text.endswith(".") and "." not in t.after else ""
    out[0] = replace(out[0], first=t.first)
    out[-1] = replace(out[-1], after=period + t.after, last=t.last)
    return out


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


# what these endings stand for after any other word: "John's here", "nobody'd seen it"
_ANY_WORD = {"'s": ("is", "has"), "'d": ("would", "had"), "'ll": ("will", "shall"),
             "'re": ("are",), "'ve": ("have",), "n't": ("not",)}  # fmt: skip
_QUESTION_WORDS = ("how", "what", "when", "where", "who", "why")
# what comes after "John's" when it means "John is" or "John has", and seldom when it's his
_AFTER_IS = set(
    "a an the not been got gone done here there in on at out up down under over with from to just "
    "still now already always never also very so too dead alive right wrong home back about all "
    "that what where my your his her our their no one ready sure left come seen said told known "
    "taken given made had lost found heard".split()
)


def contraction_equal(a: list[str], b: list[str], then: str = "") -> bool:
    """Whether two different phrases, the key's ``a`` and the transcript's ``b``, are the same
    contraction written differently. ``then``: the key's next word, which tells "John's here" from
    "John's car"."""
    pa, pb = " ".join(a), " ".join(b)
    if pa == pb:
        return False
    if CONTRACTION_GROUPS.get(pa, set()) & CONTRACTION_GROUPS.get(pb, set()):
        return True
    short, full = (a, b) if len(a) < len(b) else (b, a)
    if (len(short), len(full)) != (1, 2):
        return False
    word, verb = full
    end = short[0][len(word) :] if short[0].startswith(word) else ""
    if short[0] in CONTRACTION_GROUPS and not (end == "'d" and word in _QUESTION_WORDS):
        return False  # the table says all it can stand for
    if end == "'s" and short is a and then not in _AFTER_IS and not (
            len(then) > 4 and then.endswith(("ing", "ed"))):  # fmt: skip
        return False
    return verb in _ANY_WORD.get(end, ()) or \
        end == "'d" and verb == "did" and word in _QUESTION_WORDS  # fmt: skip


def maybe_contraction(word: str) -> bool:
    return word in CONTRACTION_GROUPS


# --- numbers ---------------------------------------------------------------------------------
_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}  # fmt: skip
_TENS = {w: 10 * i for i, w in enumerate(
    "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}  # fmt: skip
_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000, "billion": 1_000_000_000,
           "trillion": 1_000_000_000_000}  # fmt: skip
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13,
    "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "thirtieth": 30, "fortieth": 40, "fiftieth": 50,
    "sixtieth": 60, "seventieth": 70, "eightieth": 80, "ninetieth": 90, "hundredth": 100,
    "thousandth": 1000, "millionth": 1_000_000, "billionth": 1_000_000_000,
}  # fmt: skip
_CARDINALS = {n: w for words in (_UNITS, _TENS, _SCALES) for w, n in words.items()}
_DECADES = {f"{w[:-1]}ies": n for w, n in _TENS.items()}  # "the nineties"
_PARTS = {"half": 2, "third": 3, "thirds": 3, "quarter": 4, "quarters": 4, "fourth": 4,
          "fourths": 4, "eighth": 8, "eighths": 8}  # fmt: skip
_UNIT_WORDS = {"dollars": "$", "dollar": "$", "percent": "%"}
NUMBER_WORDS = set(_UNITS) | set(_TENS) | set(_SCALES) | set(_ORDINALS) | set(_DECADES) | set(
    _PARTS) | {"and", "oh", "a", "hundreds", "o'clock", "point", "cents", "cent"} | set(
    _UNIT_WORDS)  # fmt: skip
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"}  # fmt: skip
_DIGITS = re.compile(r"^(?P<cur>\$)?(?P<n>\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
                     r"(?:(?P<ord>st|nd|rd|th)|(?P<many>'?s))?(?P<pct>%)?$")  # fmt: skip
_DIGIT_FRACTION = re.compile(r"^(?P<n>[1-9]/[1-9])(?P<pct>%)?$")
_CLOCK = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})$")


@dataclass(frozen=True)
class Number:
    value: str  # "1985", "9:30", "3.5", "1/3", "1990s"
    ordinal: bool = False
    unit: str = ""  # "$" or "%"
    # Which words, where there are several for it: "a" ("a hundred"), "digits" ("nine one one"),
    # "a half". Digits stand for any of them, but "a hundred" isn't "one hundred".
    way: str = ""


def is_numeric(word: str) -> bool:
    return word in NUMBER_WORDS or word[:1].isdigit() or word[:1] in ("$", ".")


def number_values(words: list[str]) -> set[Number]:
    """What a run of tokens (lower case) can mean as a number: digits ("$5", "1,985", "9:30",
    "1st", "2 1/2") or words ("five dollars", "nineteen eighty-five", "nine thirty", "first",
    "two and a half"). Empty if it isn't a number."""
    if not words:
        return set()
    if words[0] == "a" and words[1:2] and (words[1] in _SCALES or words[1] == "dollar"):
        return {replace(n, way="a") for n in number_values(["one", *words[1:]])}
    if len(words) == 1 and (m := _CLOCK.match(words[0])):
        h, mi = int(m["h"]), int(m["m"])
        return {Number(f"{h}:{mi:02d}")}
    if len(words) == 1 and (m := _DIGITS.match(words[0])):
        unit = "$" if m["cur"] else "%" if m["pct"] else ""
        if m["many"]:
            return {Number(f"{_amount(m['n'], '')}s", False, unit)}
        caliber = {Number(words[0][1:])} if words[0] in _CALIBERS else set()
        return _in_digits(_amount(m["n"], unit), bool(m["ord"]), unit) | caliber
    if words[-1] in ("cents", "cent"):
        return _dollars_and_cents(words)
    unit = ""
    if words[-1] in _UNIT_WORDS:
        unit, words = _UNIT_WORDS[words[-1]], words[:-1]
        if len(words) == 1 and (m := _DIGITS.match(words[0])) and not (
                m["cur"] or m["pct"] or m["many"]):  # fmt: skip
            return _in_digits(_amount(m["n"], unit), False, unit)  # "5 dollars"
    if len(words) == 2 and words[1] in _SCALES and words[1] != "hundred" and \
            (m := _DIGITS.match(words[0])) and not (
                m["ord"] or m["pct"] or m["many"]):  # fmt: skip
        # "$2 million", "2.5 million dollars"
        if m["cur"] and unit:
            return set()
        value = Fraction(m["n"].replace(",", "")) * _SCALES[words[1]]
        unit = unit or ("$" if m["cur"] else "")
        return _in_digits(_fraction_text(value), False, unit)
    # "one point two million", "two and a half million"
    times = _SCALES[words[-1]] if words[1:] and words[-1] in _SCALES else 1
    part = words[:-1] if times > 1 else words
    said = _decimal_words(part, unit) if "point" in part else _fraction(part, unit)
    if said or "point" in words:
        return {replace(n, value=_fraction_text(Fraction(n.value) * times)) for n in said} \
            if times > 1 else said  # fmt: skip
    if words and words[-1] in (*_DECADES, "hundreds"):
        return _decade(words, unit)
    if len(words) >= 3 and all(_UNITS.get(w, 10) < 10 for w in words):
        return {Number("".join(str(_UNITS[w]) for w in words), False, unit, "digits")}
    if words and words[-1] == "o'clock":
        h = _count(words[:-1])  # "nine o'clock", "9 o'clock"
        return {Number(f"{h}:00")} if h is not None and 1 <= h <= 12 else set()
    if not words or any(w not in NUMBER_WORDS or w in _UNIT_WORDS for w in words):
        return set()
    if words[-1] in _ORDINALS:
        # "twenty-first" as "twenty one": "two hundredth" is the 200th, "one third" none
        n = _cardinal([*words[:-1], _CARDINALS[_ORDINALS[words[-1]]]])
        return {Number(str(n), True, unit)} if n is not None else set()
    out = set()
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


def _in_digits(value: str, ordinal: bool, unit: str) -> set[Number]:
    """A number written in digits: whoever says it can choose the words."""
    return {Number(value, ordinal, unit, way) for way in ("", "a", "digits", *_parts_of(value))}


@lru_cache(maxsize=1000)
def _parts_of(value: str) -> tuple[str, ...]:
    """What can be said for the fraction in "2.5" or "1/4", or in 2,500,000 as so many millions:
    "a half", "one half", "two quarters", ..."""
    found = []
    for scale in (1, *(n for w, n in _SCALES.items() if w != "hundred")):
        part = Fraction(value) / scale % 1
        for name, of in _PARTS.items():
            n = part * of
            if n.denominator == 1 and n and (n > 1) == (name.endswith("s")):
                found += [f"{_CARDINALS[int(n)]} {name}", *([f"a {name}"] if n == 1 else [])]
    return tuple(dict.fromkeys(found))


def _fraction(words: list[str], unit: str) -> set[Number]:
    """ "two and a half", "three quarters", "one third", "2 1/2"."""
    if not words:
        return set()
    if (m := _DIGIT_FRACTION.match(words[-1])) and not (unit and m["pct"]):
        part, rest, unit = Fraction(m["n"]), words[:-1], "%" if m["pct"] else unit
        ways = ("", *_parts_of(m["n"]))
    elif words[-1] in _PARTS and words[1:]:
        n, of = 1 if words[-2] == "a" else _UNITS.get(words[-2], 0), _PARTS[words[-1]]
        if not 0 < n < of or (n > 1) != words[-1].endswith("s") or words[-3:-2] not in (
                [], ["and"]):  # fmt: skip
            return set()
        part, rest, ways = Fraction(n, of), words[:-2], (" ".join(words[-2:]),)
    else:
        return set()
    if rest[1:] and rest[-1] == "and":
        rest = rest[:-1]
    whole = _count(rest) if rest else 0
    if whole is None:
        return set()
    return {Number(_fraction_text(whole + part), False, unit, way) for way in ways}


def _fraction_text(value: Fraction) -> str:
    """2500000 for 2.5 million; "2500000.5" keeps its fraction; "1/3" has no last decimal."""
    if value.denominator == 1:
        return str(value.numerator)
    if 10**12 % value.denominator:
        return str(value)
    return format((Decimal(value.numerator) / value.denominator).normalize(), "f")


def _decade(words: list[str], unit: str) -> set[Number]:
    """ "the nineties", "nineteen nineties", "eighteen hundreds" -> 90s, 1990s, 1800s."""
    before = _cardinal(words[:-1]) if words[1:] else None
    if words[1:] and (before is None or not 10 <= before <= 99) or words == ["hundreds"]:
        return set()
    return {Number(f"{before or ''}{_DECADES.get(words[-1], '00')}s", False, unit)}


def _decimal_words(words: list[str], unit: str) -> set[Number]:
    """ "three point five" -> 3.5; "point five" -> 0.5. Each digit after "point" is said
    alone ("three point one four", "point oh eight")."""
    cut = words.index("point")
    whole = _cardinal(words[:cut]) if cut else 0
    digits = [0 if w == "oh" else _UNITS.get(w) for w in words[cut + 1 :]]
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
    n = f"0{n}" if n.startswith(".") else n  # ".08" is "0.08"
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
