"""Grading, step 2: line the student's transcript up with the answer key and count errors.

``analyze`` compares the two once and keeps every ``Difference`` with the rule that makes it an
error; ``Analysis.grade(rules)`` counts the ones those rules count. The alignment never depends
on the rules, so all 288 combinations cost no more than one, and turning a rule off can't lower
a score.

Alignment: the longest common word sequence of the whole texts (``_matches``), then a small
edit-distance search lines up each stretch between. Besides one-word edits, that search knows
phrases that differ only in how they're written: a contraction ("do not" / "don't"), a number
("25" / "twenty-five", "$5" / "five dollars"), or a word joined or split ("every day" /
"everyday"); each is one difference. A word dropped in one place and added nearby is one
transposed word.

Errors are counted per word, and accuracy is ``1 - errors / words``, where words is the
recording's word count (NCRA syllabic for an NCRA take) when known, else the key's words. A
transcript with none of the key's words right scores 0, whatever that count is.
"""

import math
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from functools import lru_cache

from steno_dictation.grading.rules import PRESETS, Rules
from steno_dictation.grading.tokens import (
    MONTHS,
    Token,
    clean,
    contraction_equal,
    is_numeric,
    maybe_contraction,
    mostly_capitals,
    names_an_attorney,
    number_values,
    reconcile,
    same_whole_hour,
    tokenize,
    without_periods,
)

KINDS = {
    "wrong": "Wrong word",
    "misspelled": "Misspelled",
    "ending": "Word ending (plural, tense)",
    "dropped": "Dropped word",
    "added": "Added word",
    "transposed": "Word out of order",
    "contraction": "Contraction",
    "number": "Number written differently",
    "split": "Word joined or split",
    "capital": "Capitalization",
    "punctuation": "Punctuation",
    "speaker": "Q, A, or speaker",
}
_VARIANTS = {"okay": "ok", "miss": "ms", "mrs": "ms"}
_ENDINGS = ("s", "es", "ed", "ing", "'s", "s'")
_TRANSPOSE_WINDOW = 15  # a dropped word that turns up past at most this many words: out of order
_MAX_GAP_CELLS = 60_000  # bigger unmatched stretches are paired word by word (fast)
_FULL_CELLS = 40_000_000  # key words x transcript words: past this, the banded search
_BAND = 1500  # words each way beyond the length difference: how far the banded search looks
_BANDED_CELLS = 250_000_000  # bytes: a 60-minute take at 225 WPM with half of it written fits
_MAX_PHRASE = 4
# phrase sizes tried (key words, transcript words): up to 4 a side, or up to 12 words for 1 or 2,
# a number in words for digits ("one hundred and twenty-five thousand three hundred and forty-two
# dollars" for "$125,342")
_SIZES = [(a, b) for a in range(1, 13) for b in range(1, 13) if max(a, b) <= _MAX_PHRASE or
          min(a, b) <= 2]  # fmt: skip


def _accuracy(errors: int, words: float, matched: int | None) -> float:
    """Percent, 0-100. ``matched``: the key's words written right; with none, the score is 0
    (an NCRA count is bigger than the number of words, so a blank page would score 12%)."""
    return max(0.0, 100.0 * (1 - errors / words)) if words and matched != 0 else 0.0


def percent(accuracy: float) -> str:
    """Accuracy for showing, one decimal, rounded down: 94.96% is "94.9", never "95.0" (which
    would read as a pass while the pass check says no)."""
    return f"{math.floor(accuracy * 10 + 1e-6) / 10:.1f}"


def shown_accuracy(accuracy: float) -> float:
    """Accuracy for saving, two decimals, rounded down for the same reason as ``percent``."""
    return math.floor(accuracy * 100 + 1e-6) / 100


@dataclass
class Mark:
    """One difference between the transcript and the key."""

    kind: str  # a KINDS key
    counted: bool
    expected: str  # what the key has ("" for an added word)
    written: str  # what the transcript has ("" for a dropped word)
    key_span: tuple[int, int]  # in Grade.key
    attempt_span: tuple[int, int]  # in Grade.attempt (empty = where something is missing)
    note: str = ""  # e.g. "missing question mark"
    n: int = 0  # error number, in transcript order (counted errors only)

    @property
    def label(self) -> str:
        return self.note or KINDS.get(self.kind, self.kind)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "counted": self.counted, "expected": self.expected,
                "written": self.written, "key_span": list(self.key_span),
                "attempt_span": list(self.attempt_span), "note": self.note,
                "n": self.n}  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict) -> "Mark":
        return cls(d["kind"], d["counted"], d["expected"], d["written"], tuple(d["key_span"]),
                   tuple(d["attempt_span"]), d.get("note", ""), d.get("n", 0))  # fmt: skip


@dataclass
class Grade:
    key: str  # the answer key, cleaned
    attempt: str  # the transcript, cleaned (CAT line numbers removed)
    rules: Rules
    marks: list[Mark]
    words: float  # what accuracy is out of
    words_basis: str  # "recording" (its NCRA or actual word count) or "key" (the key's words)
    notes: list[str] = field(default_factory=list)
    matched: int | None = None  # the key's words written right (None: saved before this)

    @property
    def errors(self) -> int:
        return sum(m.counted for m in self.marks)

    @property
    def accuracy(self) -> float:
        """Percent, 0-100."""
        return _accuracy(self.errors, self.words, self.matched)

    @property
    def allowed(self) -> int:
        """Errors allowed to pass (5% of the words at 95%)."""
        return math.floor(self.words * (100 - self.rules.pass_percent) / 100 + 1e-9)

    @property
    def passed(self) -> bool:
        return self.words > 0 and self.matched != 0 and self.errors <= self.allowed

    def by_kind(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in self.marks:
            if m.counted:
                out[m.kind] = out.get(m.kind, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def to_dict(self) -> dict:
        return {
            "errors": self.errors, "words": self.words, "words_basis": self.words_basis,
            "accuracy": shown_accuracy(self.accuracy), "matched": self.matched,
            "allowed": self.allowed, "passed": self.passed,
            "by_kind": self.by_kind(), "rules": self.rules.to_dict(), "notes": self.notes,
            "marks": [m.to_dict() for m in self.marks], "key": self.key, "attempt": self.attempt,
        }  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict) -> "Grade":
        return cls(d["key"], d["attempt"], Rules.from_dict(d.get("rules")),
                   [Mark.from_dict(m) for m in d.get("marks", [])], d["words"],
                   d.get("words_basis", "key"), d.get("notes", []), d.get("matched"))  # fmt: skip


@dataclass(frozen=True)
class _Op:
    tag: str  # "equal", "sub", "del", "ins", "same" (a phrase written differently)
    i: tuple[int, int]  # key tokens [i0, i1)
    j: tuple[int, int]  # transcript tokens [j0, j1)
    kind: str = ""  # for "same": contraction / number / split
    gate: str = ""  # the rule that counts it


@dataclass(frozen=True)
class Difference:
    """One difference and the ways it can count, strictest first: (the rules that must all be
    on, joined by "+"; the errors it is then). The first whose rules are on applies; if none
    is, it isn't an error, and ``shown`` (if any) marks it in gray. Later cases never have more
    errors than earlier ones, so relaxing a rule can't add any."""

    cases: tuple[tuple[str, tuple[Mark, ...]], ...]
    shown: Mark | None = None

    def marks(self, on: dict[str, bool]) -> tuple[Mark, ...]:
        """Copies: ``_number`` numbers them for one grade."""
        for gate, marks in self.cases:
            if _is_on(gate, on):
                return tuple(replace(m, counted=True) for m in marks)
        return (replace(self.shown, counted=False),) if self.shown else ()


def _is_on(gate: str, on: dict[str, bool]) -> bool:
    return all(on[g] for g in gate.split("+"))


def _gates(rules: Rules, all_capitals: bool) -> dict[str, bool]:
    """Which differences these rules count ("": always, whatever the rules)."""
    return {
        "": True,
        "capitals": rules.capitals and not all_capitals,
        "sentence": rules.punctuation != "none",
        "commas": rules.punctuation == "all",
        "contractions": rules.contractions,
        "numbers": rules.numbers,
        "speakers": rules.speakers,
        "names": rules.names,
        "variants": not rules.variants,
        "splits": rules.splits,
    }


_STOPPED_EARLY = 10  # words missing at the start or the end that get a note


@dataclass
class Analysis:
    """A transcript compared with its key, ready to be graded by any rules."""

    key: str  # cleaned
    attempt: str  # cleaned
    differences: list[Difference]
    words: float  # what accuracy is out of
    words_basis: str  # see ``Grade``
    written: int  # words in the transcript
    matched: int  # the key's words written right (or as an accepted way of writing them)
    numbered: bool = False  # line numbers were removed
    all_capitals: bool = False
    missed_start: int = 0  # words of the key before the first one written, and after the last
    missed_end: int = 0

    def __post_init__(self):
        self._shapes = Counter(tuple((g, len(m)) for g, m in d.cases) for d in self.differences)

    def errors(self, rules: Rules) -> int:
        """The same count as ``grade(rules).errors``, without building the marks."""
        on = _gates(rules, self.all_capitals)
        return sum(times * next((n for gate, n in shape if _is_on(gate, on)), 0)
                   for shape, times in self._shapes.items())  # fmt: skip

    def accuracy(self, rules: Rules) -> float:
        return _accuracy(self.errors(rules), self.words, self.matched)

    @property
    def mismatched(self) -> bool:
        """Most of what was written differs from the key: probably the key of another
        recording (a student who stopped early only misses words)."""
        extra = sum(m.kind != "dropped" for d in self.differences
                    for m in d.marks(_gates(PRESETS["words"], True)) if m.counted)  # fmt: skip
        return extra > 0.5 * self.written if self.written else False

    def grade(self, rules: Rules | None = None) -> Grade:
        rules = rules or Rules()
        on = _gates(rules, self.all_capitals)
        marks = [m for d in self.differences for m in d.marks(on)]
        _number(marks)
        return Grade(self.key, self.attempt, rules, marks, self.words, self.words_basis,
                     self._notes(rules), self.matched)  # fmt: skip

    def _notes(self, rules: Rules) -> list[str]:
        notes = []
        if self.numbered:
            notes.append("Line numbers were removed from the transcript before grading.")
        if rules.capitals and self.all_capitals:
            notes.append("The transcript is in all capitals, so capitalization wasn't graded.")
        if not self.written:
            notes.append("The transcript is empty.")
        elif self.mismatched:
            notes.append("More than half the words differ: check that you picked the answer key "
                         "for the dictation you wrote.")  # fmt: skip
        else:
            if self.missed_start >= _STOPPED_EARLY:
                notes.append(f"The first {self.missed_start:,} words of the dictation aren't in "
                             "the transcript. Each one is an error.")  # fmt: skip
            if self.missed_end >= _STOPPED_EARLY:
                notes.append(f"The last {self.missed_end:,} words of the dictation aren't in "
                             "the transcript. Each one is an error.")  # fmt: skip
        return notes


def analyze(key: str, attempt: str, words: float | None = None, *,
            key_is_clean: bool = False, attempt_is_clean: bool = False) -> Analysis:  # fmt: skip
    """Compare ``attempt`` (the student's transcript) with ``key``. ``words``: what accuracy
    is out of (the recording's word count); None = the key's words. ``..._is_clean``: the text
    comes from a saved grade; cleaning it again could take a number that starts a line for a
    line number."""
    key_text = key if key_is_clean else clean(key)[0]
    attempt_text, numbered = (attempt, False) if attempt_is_clean else clean(attempt)
    kt, at = tokenize(key_text), tokenize(attempt_text)
    key_words = sum(not t.designation for t in kt)
    written = sum(not t.designation for t in at)
    kt, at = reconcile(kt, at)
    ops = _align(kt, at)
    right = [x for op in ops if op.tag == "equal" or (op.tag == "same" and op.kind != "wrong")
             for x in range(*op.i) if not kt[x].designation]  # fmt: skip
    differences = _classify(ops, kt, at)
    moved = sum(d.cases[-1][1][0].kind == "transposed" for d in differences if d.cases)
    paired = [x for op in ops if op.tag != "del" for x in range(*op.i) if not kt[x].designation]
    return Analysis(
        key_text, attempt_text, differences,
        words=float(words or key_words), words_basis="recording" if words else "key",
        written=written, matched=len(right) + moved, numbered=numbered,
        all_capitals=mostly_capitals(attempt_text),
        missed_start=sum(not t.designation for t in kt[: paired[0]]) if paired else 0,
        missed_end=sum(not t.designation for t in kt[paired[-1] + 1 :]) if paired else 0,
    )  # fmt: skip


def grade(key: str, attempt: str, rules: Rules | None = None,
          words: float | None = None) -> Grade:  # fmt: skip
    """Grade ``attempt`` against ``key`` by one set of rules (see ``analyze``)."""
    return analyze(key, attempt, words).grade(rules)


# --- alignment -------------------------------------------------------------------------------
def _canon(t: Token) -> str:
    """What the aligner compares. Miss, Ms., and Mrs. always line up; ``_classify`` marks the
    difference for rules that don't accept them for each other."""
    return _VARIANTS.get(t.key, t.key)


def _stop(t: Token) -> str:
    """The sentence-ending mark after a word: "?", "." (also for "!"), or ""."""
    return "?" if "?" in t.after else "." if any(c in ".!" for c in t.after) else ""


def _align(kt: list[Token], at: list[Token]) -> list[_Op]:
    K = [_canon(t) for t in kt]
    A = [_canon(t) for t in at]
    # beside each word, what else should agree: its sentence mark and its capital
    side = (
        [(_stop(t), t.text[:1].isupper()) for t in kt],
        [(_stop(t), t.text[:1].isupper()) for t in at],
    )
    hyphens = ([t.hyphen for t in kt], [t.hyphen for t in at])
    ops: list[_Op] = []
    for tag, i1, i2, j1, j2 in _open_number_anchors(_matches(K, A, side), K, A):
        if tag == "equal":
            ops += [_Op("equal", (i, i + 1), (j, j + 1)) for i, j in
                    zip(range(i1, i2), range(j1, j2), strict=True)]  # fmt: skip
        else:
            ops += _gap(K, A, i1, i2, j1, j2, hyphens, side)
    return ops


def _matches(
    K: list[str], A: list[str], side: tuple[list, list] | None = None
) -> list[tuple[str, int, int, int, int]]:
    """Opcodes like ``SequenceMatcher.get_opcodes`` ("equal" runs and the stretches between),
    from the longest common word sequence of the whole texts (an edit distance where a
    changed word costs a drop plus an add, so words moved elsewhere stay unpaired and become
    transpositions). difflib's longest-match-first can pair a repeated passage with the wrong
    copy of it; this can't. Rows are vectorized (numpy), so a 3,000-word transcript takes a
    fraction of a second; texts too big for that fall back to difflib.

    ``side`` ((sentence mark, capital) for each key / transcript word) breaks ties: a whole
    line left out is that line, not the end of the one before it plus most of itself when both
    end in the same word."""
    n, m = len(K), len(A)
    if not n or not m:
        return SequenceMatcher(None, K, A, autojunk=False).get_opcodes()
    import numpy as np

    ids: dict[str, int] = {}
    k = np.array([ids.setdefault(w, len(ids)) for w in K], dtype=np.int32)
    a = np.array([ids.setdefault(w, len(ids)) for w in A], dtype=np.int32)
    # costs: a word 3 units, a designation 2 (words are lined up first), and a tie-breaker of 1
    # or 2 for the same word with another sentence mark or capital
    unit = 2 * min(n, m) + 1
    marks = {"": 0, ".": 1, "?": 2}
    side = side or ([("", False)] * n, [("", False)] * m)
    ks, as_ = (np.array([marks[x] for x, _ in s], dtype=np.int32) for s in side)
    kc, ac = (np.array([x for _, x in s], dtype=bool) for s in side)
    kw, aw = (
        np.array([unit * (2 if w[0] == "¶" else 3) for w in ws], dtype=np.int64) for ws in (K, A)
    )

    def pair(i, cols=slice(None)):
        """What pairing key word i with each transcript word costs."""
        same = (as_[cols] != ks[i]).astype(np.int64) + (ac[cols] != kc[i])
        return np.where(a[cols] == k[i], same, kw[i] + aw[cols])

    if n * m > _FULL_CELLS:
        pairs = _banded_pairs(K, A, pair, kw, aw)
        if pairs is None:  # too big even banded (hours of dictation)
            return SequenceMatcher(None, K, A, autojunk=False).get_opcodes()
        return _opcodes(pairs, n, m)
    ar = np.concatenate([[0], np.cumsum(aw)])
    prev = ar.copy()
    back = np.empty((n + 1, m + 1), dtype=np.uint8)  # 0 = pair, 1 = key word dropped, 2 = added
    back[0, :] = 2
    for i in range(1, n + 1):
        diag = prev[:-1] + pair(i - 1)
        up = prev[1:] + kw[i - 1]
        t = np.empty(m + 1, dtype=np.int64)
        t[0] = prev[0] + kw[i - 1]
        np.minimum(diag, up, out=t[1:])
        cur = np.minimum.accumulate(t - ar) + ar  # cur[j] = min(t[j], cur[j-1] + 1)
        row = np.full(m + 1, 2, dtype=np.uint8)
        row[1:][cur[1:] == up] = 1
        row[1:][cur[1:] == diag] = 0
        row[0] = 1
        back[i] = row
        prev = cur
    pairs: list[tuple[int, int, bool]] = []  # (i, j, equal) for paired words, in reverse
    i, j = n, m
    while i or j:
        b = back[i, j]
        if b == 0:
            pairs.append((i - 1, j - 1, K[i - 1] == A[j - 1]))
            i, j = i - 1, j - 1
        elif b == 1:
            i -= 1
        else:
            j -= 1
    return _opcodes(pairs, n, m)


def _banded_pairs(K, A, pair, kw, aw) -> list[tuple[int, int, bool]] | None:
    """The same search as ``_matches`` for long takes, in a band around the diagonal: the
    full table would be n x m bytes (13,500 words a side: 180 MB). The band is as wide as the
    difference in length plus ``_BAND`` words each way, more than any real transcript strays
    (a student who stops early makes the texts' lengths differ, which widens it). None if
    even the band is too big."""
    import numpy as np

    n, m = len(K), len(A)
    half = abs(n - m) + _BAND
    if (n + 1) * (2 * half + 1) > _BANDED_CELLS:
        return None
    inf = np.int64(1 << 60)
    ca = np.concatenate([[0], np.cumsum(aw)])
    los = [max(0, round(i * m / n) - half) for i in range(n + 1)]
    his = [min(m, round(i * m / n) + half) for i in range(n + 1)]
    los = [min(lo, his[x]) for x, lo in enumerate(los)]
    his[-1], los[0] = m, 0
    prev_lo, prev = 0, ca[: his[0] + 1]  # row 0: every word added
    backs: list[np.ndarray] = [np.full(his[0] + 1, 2, dtype=np.uint8)]

    def prev_at(js: np.ndarray) -> np.ndarray:
        out = np.full(len(js), inf, dtype=np.int64)
        ok = (js >= prev_lo) & (js < prev_lo + len(prev))
        out[ok] = prev[js[ok] - prev_lo]
        return out

    for i in range(1, n + 1):
        lo, hi = los[i], his[i]
        js = np.arange(lo, hi + 1)
        diag = prev_at(js - 1)
        has_left = js >= 1
        diag[~has_left] = inf
        diag[has_left] += pair(i - 1, js[has_left] - 1)
        up = prev_at(js) + kw[i - 1]
        t = np.minimum(diag, up)
        cur = np.minimum.accumulate(t - ca[js]) + ca[js]  # cur[j] = min(t[j], cur[j-1] + 1)
        row = np.full(len(js), 2, dtype=np.uint8)
        row[cur == up] = 1
        row[cur == diag] = 0
        if lo == 0:
            row[0] = 1
        backs.append(row)
        prev_lo, prev = lo, cur
    pairs: list[tuple[int, int, bool]] = []
    i, j = n, m
    while i or j:
        b = backs[i][j - los[i]] if i else 2
        if b == 0:
            pairs.append((i - 1, j - 1, K[i - 1] == A[j - 1]))
            i, j = i - 1, j - 1
        elif b == 1:
            i -= 1
        else:
            j -= 1
    return pairs


def _opcodes(pairs: list[tuple[int, int, bool]], n: int, m: int) -> list[tuple]:
    """``get_opcodes``-style runs from the paired words (in reverse order)."""
    out: list[tuple[str, int, int, int, int]] = []
    ci = cj = 0
    for pi, pj, equal in reversed(pairs):
        if not equal:
            continue
        if (pi, pj) != (ci, cj):
            out.append(("replace", ci, pi, cj, pj))
        if out and out[-1][0] == "equal" and out[-1][2] == pi and out[-1][4] == pj:
            out[-1] = ("equal", out[-1][1], pi + 1, out[-1][3], pj + 1)
        else:
            out.append(("equal", pi, pi + 1, pj, pj + 1))
        ci, cj = pi + 1, pj + 1
    if (ci, cj) != (n, m):
        out.append(("replace", ci, n, cj, m))
    return out


def _open_number_anchors(opcodes: list[tuple], K: list[str], A: list[str]) -> list[tuple]:
    """A short exact match made only of number words, next to a stretch with a number in it,
    goes back into that stretch: in "$2 million" / "two million dollars" the shared "million"
    would otherwise cut the phrase in two before the stretch search can see it whole. So would
    the number words beside an "and" only one of them has, in "He paid two hundred and five" /
    "He paid two hundred five". That search still pairs the words when they really are the
    same."""

    def numeric(op):
        return any(is_numeric(w) for w in K[op[1] : op[2]] + A[op[3] : op[4]])

    ands = {x for x, op in enumerate(opcodes) if op[0] != "equal" and
            K[op[1] : op[2]] + A[op[3] : op[4]] == ["and"]}  # fmt: skip
    ops: list[tuple] = []
    for x, op in enumerate(opcodes):
        tag, i1, i2, j1, _ = op
        if tag != "equal" or i2 - i1 <= 2 or not {x - 1, x + 1} & ands:
            ops.append(op)
            continue
        # apart from the rest: its number words (two at most) right after and before the "and"
        first = _leading_numbers(K[i1 : i1 + 2]) if x - 1 in ands else 0
        last = _leading_numbers(K[i2 - 2 : i2][::-1]) if x + 1 in ands else 0
        cuts = sorted({0, first, max(first, i2 - i1 - last), i2 - i1})
        ops += [(tag, i1 + c, i1 + d, j1 + c, j1 + d)
                for c, d in zip(cuts, cuts[1:], strict=False)]  # fmt: skip
    opened = set()
    for x, (tag, i1, i2, _, _) in enumerate(ops):
        if tag == "equal" and i2 - i1 <= 2 and all(is_numeric(w) for w in K[i1:i2]):
            near = [ops[y] for y in (x - 1, x + 1) if 0 <= y < len(ops)]
            if any(o[0] != "equal" and numeric(o) for o in near):
                opened.add(x)
    if not opened:
        return ops
    out: list[tuple] = []
    group: list[int] = []  # a run of stretches and opened matches, merged into one stretch

    def flush():
        if not group:
            return
        first, last = ops[group[0]], ops[group[-1]]
        merged = ("replace", first[1], last[2], first[3], last[4])
        cells = (merged[2] - merged[1]) * (merged[4] - merged[3])
        if any(x in opened for x in group) and cells <= _MAX_GAP_CELLS:
            out.append(merged)
        else:
            out.extend(ops[x] for x in group)
        group.clear()

    for x, op in enumerate(ops):
        if op[0] != "equal" or x in opened:
            group.append(x)
        else:
            flush()
            out.append(op)
    flush()
    return out


def _leading_numbers(words: list[str]) -> int:
    return next((n for n, w in enumerate(words) if not is_numeric(w)), len(words))


def _same(K: list[str], A: list[str], i0: int, i1: int, j0: int, j1: int,
          hyphens: tuple[list[bool], list[bool]] | None = None,
          side: tuple[list, list] | None = None,
          ) -> tuple[str, str] | None:  # fmt: skip
    """Whether key[i0:i1] and transcript[j0:j1] are the same words written differently:
    (kind, the rule that counts it: "" always, "never"), or None. ``hyphens``: whether each key
    / transcript word is joined to the next by a hyphen; ``side``: see ``_matches``."""
    k, a = K[i0:i1], A[j0:j1]
    if any(w.startswith("¶") for w in k + a):
        return None
    if side and any(mark for mark, _ in side[0][i0 : i1 - 1] + side[1][j0 : j1 - 1]):
        return None  # "It was all. Right after": a sentence ends inside, so it isn't a phrase
    if (len(k) == 1 or len(a) == 1) and len(k) + len(a) <= 3 and contraction_equal(
            k, a, K[i1] if i1 < len(K) else ""):  # fmt: skip
        return "contraction", "contractions"
    if (len(k), len(a)) != (1, 1) and len(k) + len(a) <= 4 and _joined(k) == _joined(a):
        # "coworker" for "co-worker" (or the other way) is only a hyphen, and exams don't
        # count hyphens; "everyday" for "every day" joins two words and counts
        kh, ah = hyphens or ([], [])
        only_hyphens = all(kh[i0 : i1 - 1]) and all(ah[j0 : j1 - 1]) and bool(hyphens)
        return "split", "never" if only_hyphens else "splits"
    if all(is_numeric(w) for w in k + a):
        kv, av = _values(tuple(k)), _values(tuple(a))
        if kv & av:
            return "number", "numbers"
        # "seven a.m." for "7:00 a.m."
        if {*K[i1 : i1 + 1], *A[j1 : j1 + 1]} & {"am", "pm"} and same_whole_hour(kv, av):
            return "number", "numbers"
        # "May 1st", "October the 14th", "the 14th of October"
        in_date = any(w in MONTHS for w in K[max(0, i0 - 2) : i0] + K[i1 : i1 + 2])
        if in_date and {n.value for n in kv} & {n.value for n in av}:
            return "number", "never"  # "May 1st" for "May 1": not an error on exams
        if (
            kv
            and av
            and (len(k) > 1 or len(a) > 1)
            and any(len(x) == 1 and any(c.isdigit() for c in x[0]) for x in (k, a))
        ):
            return "wrong", ""  # "nineteen eighty-six" for "1985": one wrong number
    return None


@lru_cache(maxsize=50_000)
def _values(words: tuple[str, ...]) -> frozenset:
    """``number_values``: each phrase is compared with many, and reading it takes longest."""
    return frozenset(number_values(list(words)))


def _number_lengths(words: list[str]) -> list[set[int]]:
    """For each word, how many words from there on can be read as one number (1 to 12)."""
    out = []
    for i in range(len(words)):
        run = _leading_numbers(words[i : i + _SIZES[-1][0]])
        out.append({n for n in range(1, run + 1) if _values(tuple(words[i : i + n]))})
    return out


_JOINED_SPELLINGS = {"alright": "allright"}  # joined with a letter fewer: still "all right"


def _joined(words: list[str]) -> str:
    joined = "".join(words)
    return _JOINED_SPELLINGS.get(joined, joined)


_W = 1e-3  # added for an error that counts in a words-only grade too: ties go the other way


def _gap(K, A, i1, i2, j1, j2, hyphens, side) -> list[_Op]:
    n, m = i2 - i1, j2 - j1
    if n == 0:
        return [_Op("ins", (i1, i1), (j, j + 1)) for j in range(j1, j2)]
    if m == 0:
        return [_Op("del", (i, i + 1), (j1, j1)) for i in range(i1, i2)]
    if n * m > _MAX_GAP_CELLS:  # a long stretch with nothing in common: pair word by word
        k = min(n, m)
        out = [_Op("sub", (i1 + x, i1 + x + 1), (j1 + x, j1 + x + 1)) for x in range(k)]
        out += [_Op("del", (i, i + 1), (j1 + k, j1 + k)) for i in range(i1 + k, i2)]
        out += [_Op("ins", (i2, i2), (j, j + 1)) for j in range(j1 + k, j2)]
        return out
    phrasey = [is_numeric(w) or maybe_contraction(w) for w in K[i1:i2]]
    phrasey_a = [is_numeric(w) or maybe_contraction(w) for w in A[j1:j2]]
    # a phrase of more than 4 words in all can only be a number: where it starts, and how long
    numbers, numbers_a = _number_lengths(K[i1:i2]), _number_lengths(A[j1:j2])
    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0
    for i in range(n + 1):
        for j in range(m + 1):
            c = cost[i][j]
            if c == inf:
                continue
            # forward moves from (i, j); ties keep the first: same-phrase, then pairing words
            moves = []
            if i < n and j < m:
                for a, b in _SIZES:
                    if a > n - i or b > m - j:
                        continue
                    if a + b > 4 and not (a in numbers[i] and b in numbers_a[j]):
                        continue
                    if a == b == 1 and not (phrasey[i] or phrasey_a[j]):
                        continue
                    if (a > 1 or b > 1) and not (any(phrasey[i:i + a]) or any(
                            phrasey_a[j:j + b]) or a + b <= 4):  # fmt: skip
                        continue
                    same = _same(K, A, i1 + i, i1 + i + a, j1 + j, j1 + j + b, hyphens, side)
                    if same:
                        moves.append(
                            (a, b, {"never": 0, "": 1 + _W}.get(same[1], 1), ("same", *same))
                        )
                eq = K[i1 + i] == A[j1 + j]
                # pair look-alike words first ("rushing" / "running", not "rushing" / "out")
                x, y = K[i1 + i], A[j1 + j]
                names = (x[0] == "¶") + (y[0] == "¶")
                step = (
                    0
                    if eq
                    else 1
                    if names == 2
                    else 1 + 1.5 * _W
                    if names
                    else 1 + _W + (0 if _alike(x, y) else 1e-6)
                )
                step += 1e-7 * (side[1][j1 + j][0] not in ("", side[0][i1 + i][0]))
                moves.append((1, 1, step, ("equal" if eq else "sub",)))
            if i < n:
                moves.append((1, 0, 1 + _W * (K[i1 + i][0] != "¶"), ("del",)))
            if j < m:
                moves.append((0, 1, 1 + _W * (A[j1 + j][0] != "¶"), ("ins",)))
            for a, b, step, how in moves:
                if c + step < cost[i + a][j + b]:
                    cost[i + a][j + b] = c + step
                    back[i + a][j + b] = (a, b, how)
    out: list[_Op] = []
    i, j = n, m
    while i or j:
        a, b, how = back[i][j]
        span_i, span_j = (i1 + i - a, i1 + i), (j1 + j - b, j1 + j)
        if how[0] == "same":
            out.append(_Op("same", span_i, span_j, how[1], how[2]))
        elif how[0] in ("equal", "sub"):
            out.append(_Op(how[0], span_i, span_j))
        elif how[0] == "del":
            out.append(_Op("del", span_i, (span_j[1], span_j[1])))
        else:
            out.append(_Op("ins", (span_i[1], span_i[1]), span_j))
        i, j = i - a, j - b
    return out[::-1]


def _alike(x: str, y: str) -> bool:
    return SequenceMatcher(None, x, y).quick_ratio() >= 0.6


# --- what each difference is -----------------------------------------------------------------
def _text(tokens: list[Token], span: tuple[int, int]) -> str:
    return " ".join(t.text for t in tokens[span[0] : span[1]])


def _chars(tokens: list[Token], span: tuple[int, int], fallback: int) -> tuple[int, int]:
    if span[0] == span[1]:
        pos = tokens[span[0] - 1].end if span[0] > 0 and tokens else fallback
        return pos, pos
    return tokens[span[0]].start, tokens[span[1] - 1].end


def _insert_at(tokens: list[Token], j: int) -> int:
    """Where something missing goes in the transcript: after token j-1."""
    if j > 0 and tokens:
        return tokens[min(j, len(tokens)) - 1].end
    return 0


def _word_kind(k: str, a: str) -> str:
    kl, al = k.lower().replace(".", ""), a.lower().replace(".", "")
    if any(c.isdigit() for c in kl + al):
        return "wrong"  # "1986" for "1985"
    if kl.replace("'", "") == al.replace("'", ""):
        return "misspelled"  # "didnt" for "didn't"
    for x, y in ((kl, al), (al, kl)):
        if x.startswith(y) and x[len(y) :] in _ENDINGS and len(y) >= 2:
            return "ending"
        if y.endswith("e") and x.startswith(y[:-1]) and x[len(y) - 1 :] in ("ed", "ing"):
            return "ending"
    similar = SequenceMatcher(None, kl, al).ratio() >= 0.7 and min(len(kl), len(al)) >= 3
    return "misspelled" if similar else "wrong"


def _classify(ops: list[_Op], kt: list[Token], at: list[Token]) -> list[Difference]:
    """What each step of the alignment is, and which rules make it an error."""
    out: list[Difference | None] = []
    dropped: list[tuple[int, int, Mark]] = []  # (index in out, key index, mark)
    added: list[tuple[int, int, Mark]] = []
    k_start, a_start = _sentence_starts(kt), _sentence_starts(at)
    paired = [op for op in ops if op.tag in ("equal", "same", "sub")]
    k_next = _next_paired(len(kt), [op.i for op in paired])
    a_next = _next_paired(len(at), [op.j for op in paired])

    def mark(kind, i_span, j_span, note="", key=True, written=True):
        ks = _chars(kt, i_span, 0)
        if j_span[0] == j_span[1]:
            pos = _insert_at(at, j_span[0])
            js = (pos, pos)
        else:
            js = _chars(at, j_span, 0)
        if not key:
            ks = (ks[0], ks[0])
        if not written:
            js = (js[0], js[0])
        return Mark(kind, True, _text(kt, i_span) if key else "", _text(at, j_span) if
                    written else "", ks, js, note)  # fmt: skip

    def add(*cases, shown=None):
        if cases or shown:
            out.append(Difference(tuple((g, (m,)) for g, m in cases), shown))

    def lost_capital(op):
        k, a = kt[op.i[0]].text, at[op.j[0]].text
        return k[:1].isupper() != a[:1].isupper() and k[:1].isalpha() and a[:1].isalpha() and \
            k_start[op.i[0]] == a_start[op.j[0]]  # fmt: skip

    def punctuation(i, j):
        if found := _punctuation(kt, at, i, j, k_next, a_next):
            add(found)

    def label_gate(i=None, j=None):
        """The rule that counts a label that's wrong (key token i, transcript token j), missing
        (only i), or extra (only j). Who is named is a rule of its own: another attorney's name,
        or a byline missing or extra. An attorney's label left out altogether isn't: nothing
        then says that someone else is speaking."""
        labels = [t.key[1:] for t in ([kt[i]] if i is not None else [])
                  + ([at[j]] if j is not None else [])]  # fmt: skip
        if len(labels) == 2:
            return "names" if all(map(names_an_attorney, labels)) else "speakers"
        return "names" if labels[0].startswith("BY ") else "speakers"

    for op in ops:
        if op.tag == "equal":
            k, a = kt[op.i[0]], at[op.j[0]]
            # ("$ 5" for "$5", "p. m." for "p.m.": spacing is never an error)
            k_text, a_text = ("".join(t.text.split()) for t in (k, a))
            kn, an = without_periods(k_text), without_periods(a_text)
            cases = []
            if k.designation:
                pass  # how a speaker's name is written ("Mr. Harris:") is layout, never an error
            elif kn.lower() != an.lower():
                add(("variants", mark(_word_kind(k.text, a.text), op.i, op.j)))
            else:
                # (a first letter that follows a sentence break moved by the student is no error,
                # and neither is "9 AM" for "9 a.m.")
                moved_start = k_start[op.i[0]] != a_start[op.j[0]] and kn[1:] == an[1:]
                if kn != an and not moved_start and not _clock(k.text):
                    cases.append(("capitals", mark("capital", op.i, op.j, "Capital letter")))
                if k_text.lower() != a_text.lower():
                    cases.append(("sentence", mark("punctuation", op.i, op.j,
                                                   "Period in an abbreviation")))  # fmt: skip
                add(*cases)
            punctuation(op.i[1] - 1, op.j[1] - 1)
        elif op.tag == "same":
            m = mark(op.kind, op.i, op.j)
            cases = [] if op.gate == "never" else [(op.gate, m)]
            if op.kind in ("contraction", "split") and op.gate and lost_capital(op):
                cases.append(("capitals", mark("capital", op.i, op.j, "Capital letter")))
            add(*cases, shown=m if op.gate else None)
            punctuation(op.i[1] - 1, op.j[1] - 1)
        elif op.tag == "sub":
            k, a = kt[op.i[0]], at[op.j[0]]
            if k.designation and a.designation:
                add((label_gate(op.i[0], op.j[0]), mark("speaker", op.i, op.j)))
            elif k.designation:  # "So" for "Q.": one error; with speakers not graded, a word added
                add((label_gate(i=op.i[0]), mark("speaker", op.i, op.j)),
                    ("", mark("added", op.i, op.j, key=False)))  # fmt: skip
            elif a.designation:
                add((label_gate(j=op.j[0]), mark("speaker", op.i, op.j)),
                    ("", mark("dropped", op.i, op.j, written=False)))  # fmt: skip
            else:
                add(("", mark(_word_kind(k.text, a.text), op.i, op.j)))
                punctuation(op.i[0], op.j[0])
        elif op.tag == "del":
            k = kt[op.i[0]]
            m = mark("speaker" if k.designation else "dropped", op.i, op.j)
            if (k.designation or k_start[op.i[0]]) and op.j[0] < len(at):
                m.attempt_span = (at[op.j[0]].start, at[op.j[0]].start)
            if not k.designation:
                dropped.append((len(out), op.i[0], m))
            add((label_gate(i=op.i[0]) if k.designation else "", m))
        else:
            a = at[op.j[0]]
            m = mark("speaker" if a.designation else "added", op.i, op.j)
            if not a.designation:
                added.append((len(out), op.i[0], m))
            add((label_gate(j=op.j[0]) if a.designation else "", m))
    # a word dropped here and added a few words away is one word out of order, not two errors:
    # the same word first, then Miss / Ms. / Mrs. for each other (where they're accepted)
    for canon in (_plain, _canon_text):
        places: dict[str, list] = {}
        for x in added:
            if out[x[0]]:
                places.setdefault(canon(x[2].written), []).append(x)
        for at_out, ki, d in dropped:
            if len(out[at_out].cases) > 1 or out[at_out].cases[0][1][0] is not d:
                continue
            for x_out, ai, x in places.get(canon(d.expected), []):
                if out[x_out] and max(ki - ai, ai - ki - 1) <= _TRANSPOSE_WINDOW and \
                        _one_sentence(kt, ki, ai):  # fmt: skip
                    moved = replace(d, kind="transposed", written=x.written,
                                    attempt_span=x.attempt_span)  # fmt: skip
                    out[at_out] = Difference(((("variants", (d, x)),) if canon is _canon_text
                                              else ()) + (("", (moved,)),))  # fmt: skip
                    out[x_out] = None
                    break
    return [d for d in out if d]


def _clock(text: str) -> bool:
    """ "a.m." or "AM" (not the word "am", as in "I am")."""
    return text.lower().replace(".", "") in ("am", "pm") and text != "am"


def _one_sentence(kt: list[Token], ki: int, ai: int) -> bool:
    """Whether key word ki and the place before key word ai are in one sentence of one turn:
    a word dropped in the question and added in the answer wasn't moved, it's two errors."""
    # moved forward: the words from it up to the one it now follows (that one's period ends
    # the same sentence); moved back: the words from where it went up to it
    between = kt[ki : ai - 1] if ai > ki else kt[ai:ki]
    stop = kt[ai - 1 : ai] if ai > ki else []
    return not any(t.designation or any(c in ".?!" for c in t.after) for t in between) and \
        not any(t.designation for t in stop)  # fmt: skip


def _plain(text: str) -> str:
    return without_periods(text.lower())


def _canon_text(text: str) -> str:
    return _VARIANTS.get(_plain(text), _plain(text))


def _sentence_starts(tokens: list[Token]) -> list[bool]:
    """Whether each token begins a sentence (or a speaker's turn)."""
    out, start = [], True
    for t in tokens:
        out.append(start)
        start = t.designation or any(c in ".?!" for c in t.after)
    return out


def _next_paired(n: int, spans: list[tuple[int, int]]) -> list[int]:
    """For each token, the index of the next token that's lined up with one on the other side
    (n if none): the tokens in between were dropped or added."""
    starts = sorted(s for s, _ in spans)
    out = []
    for x in range(n):
        k = bisect_left(starts, x)
        out.append(starts[k] if k < len(starts) else n)
    return out


def _ending(tokens: list[Token], i: int, nxt: list[int], key: bool) -> tuple[str, bool, int]:
    """The sentence-ending mark after token i, or after the unpaired words that follow it
    ("Yes, sir." for "Yes.": the period moved past the added word); whether it's an
    abbreviation's own period ("Yes. O.K." ends with the one in "O.K."); and the token it
    follows. In the key, only an abbreviation that ends its line ends a sentence that way ("at
    9 a.m. in Room 101" doesn't); in the transcript, any can stand for the period the key has."""
    end = max(i + 1, nxt[i + 1] if i + 1 < len(nxt) else len(tokens))
    for x in range(i, min(end, len(tokens))):
        t = tokens[x]
        if e := next((c for c in t.after if c in ".?!"), ""):
            return e, False, x
        if t.text.endswith(".") and (t.last or not key):
            return ".", True, x
    return "", False, i


def _punctuation(kt, at, i: int, j: int, k_next: list[int],
                 a_next: list[int]) -> tuple[str, Mark] | None:  # fmt: skip
    """The punctuation after key token i and transcript token j: (its rule, the mark) if they
    differ."""
    k, a = kt[i], at[j]
    if k.designation or a.designation:
        return None
    ke, k_own, kx = _ending(kt, i, k_next, True)
    ae, a_own, ax = _ending(at, j, a_next, False)
    if a_own and ke != ".":
        ae = ""  # an abbreviation's period stands only for a period
    if k_own and not ae and "." not in a.text and \
            without_periods(k.text.lower()) == a.text.lower():  # fmt: skip
        return None  # "am" for "a.m." at the end: one period left out, already counted
    gate, note = "sentence", ""
    if ke and not ae:
        if j == len(at) - 1 and not _stop(k) and _stops_early(kt, i):
            return None  # stopped writing mid-sentence: the words not written say it all
        note = "Missing question mark" if ke == "?" else "Missing period"
    elif ke and ae and ke != ae and "?" in (ke, ae):
        note = "Question mark instead of a period" if ae == "?" else \
            "Period instead of a question mark"  # fmt: skip
    elif not ke and ae == "?":
        note = "Added question mark"
    elif "," in k.after and not any(c in a.after for c in ",;:.?!-"):
        gate, note, kx, ax = "commas", "Missing comma", i, j
    if not note:
        return None
    # point at the marks themselves, past words dropped or added before them
    k, a = kt[kx], at[ax] if ae else a
    return gate, Mark("punctuation", True, k.after.strip(), a.after.strip(),
                      (k.end, k.end + len(k.after)), (a.end, a.end + len(a.after)),
                      note)  # fmt: skip


def _stops_early(kt: list[Token], i: int) -> bool:
    """Whether more than the rest of its sentence comes after key token i."""
    end = next((x for x in range(i, len(kt)) if _stop(kt[x])), len(kt))
    return end < len(kt) - 1


def _number(marks: list[Mark]) -> None:
    """Sort marks into transcript order and number the counted ones 1, 2, ..."""
    marks.sort(key=lambda m: (m.attempt_span[0], m.attempt_span[1], m.key_span[0]))
    n = 0
    for m in marks:
        if m.counted:
            n += 1
            m.n = n
        else:
            m.n = 0
