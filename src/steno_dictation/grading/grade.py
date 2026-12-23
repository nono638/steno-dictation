"""Grading, step 2: line the student's transcript up with the answer key and count errors.

Alignment: ``difflib`` finds the long runs that match (fast on whole transcripts), and a small
edit-distance search lines up each stretch between them. Besides one-word edits, that search
knows phrases that differ only in how they're written: a contraction ("do not" / "don't"),
a number ("25" / "twenty-five", "$5" / "five dollars"), or a word joined or split
("every day" / "everyday"); each is one difference, counted or not by the ``Rules``. A word
dropped in one place and added nearby is one transposed word.

Errors are counted per word, and accuracy is ``1 - errors / words``, where words is the
recording's word count (NCRA syllabic for an NCRA take) when known, else the key's words.
"""

import math
from bisect import bisect_left
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from steno_dictation.grading.rules import Rules
from steno_dictation.grading.tokens import (
    MONTHS,
    Token,
    clean,
    contraction_equal,
    is_numeric,
    maybe_contraction,
    mostly_capitals,
    number_values,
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
# phrase sizes tried (key words, transcript words): up to 4 a side, or up to 8 words for 1 or 2,
# a number in words for digits ("two thousand three hundred forty-five dollars" for "$2,345")
_SIZES = [(a, b) for a in range(1, 9) for b in range(1, 9) if max(a, b) <= _MAX_PHRASE or
          min(a, b) <= 2]  # fmt: skip


def percent(accuracy: float) -> str:
    """Accuracy for showing, one decimal, rounded down: 94.96% is "94.9", never "95.0" (which
    would read as a pass while the pass check says no)."""
    return f"{math.floor(accuracy * 10 + 1e-6) / 10:.1f}"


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

    @property
    def errors(self) -> int:
        return sum(m.counted for m in self.marks)

    @property
    def accuracy(self) -> float:
        """Percent, 0-100."""
        return max(0.0, 100.0 * (1 - self.errors / self.words)) if self.words else 0.0

    @property
    def allowed(self) -> int:
        """Errors allowed to pass (5% of the words at 95%)."""
        return math.floor(self.words * (100 - self.rules.pass_percent) / 100 + 1e-9)

    @property
    def passed(self) -> bool:
        return self.words > 0 and self.errors <= self.allowed

    def by_kind(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in self.marks:
            if m.counted:
                out[m.kind] = out.get(m.kind, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def to_dict(self) -> dict:
        return {
            "errors": self.errors, "words": self.words, "words_basis": self.words_basis,
            "accuracy": round(self.accuracy, 2), "allowed": self.allowed, "passed": self.passed,
            "by_kind": self.by_kind(), "rules": self.rules.to_dict(), "notes": self.notes,
            "marks": [m.to_dict() for m in self.marks], "key": self.key, "attempt": self.attempt,
        }  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict) -> "Grade":
        return cls(d["key"], d["attempt"], Rules.from_dict(d.get("rules")),
                   [Mark.from_dict(m) for m in d.get("marks", [])], d["words"],
                   d.get("words_basis", "key"), d.get("notes", []))  # fmt: skip


@dataclass(frozen=True)
class _Op:
    tag: str  # "equal", "sub", "del", "ins", "same" (a phrase written differently)
    i: tuple[int, int]  # key tokens [i0, i1)
    j: tuple[int, int]  # transcript tokens [j0, j1)
    kind: str = ""  # for "same": contraction / number / split
    counted: bool = False


def grade(key: str, attempt: str, rules: Rules | None = None,
          words: float | None = None) -> Grade:  # fmt: skip
    """Grade ``attempt`` (the student's transcript) against ``key``. ``words``: what accuracy
    is out of (the recording's word count); None = the key's words."""
    rules = rules or Rules()
    key_text, _ = clean(key)
    attempt_text, numbered = clean(attempt)
    kt, at = tokenize(key_text), tokenize(attempt_text)
    if not rules.speakers:
        kt = [t for t in kt if not t.designation]
        at = [t for t in at if not t.designation]
    notes = []
    if numbered:
        notes.append("Line numbers were removed from the transcript before grading.")
    capitals = rules.capitals
    if capitals and mostly_capitals(attempt_text):
        capitals = False
        notes.append("The transcript is in all capitals, so capitalization wasn't graded.")
    ops = _align(kt, at, rules)
    marks = _classify(ops, kt, at, rules, capitals)
    _number(marks)
    key_words = sum(not t.designation for t in kt)
    basis = "recording" if words else "key"
    g = Grade(key_text, attempt_text, rules, marks, float(words or key_words), basis, notes)
    if not at:
        g.notes.append("The transcript is empty.")
    elif (written := sum(not t.designation for t in at)) and sum(
            m.counted and m.kind not in ("dropped", "speaker") for m in g.marks
    ) > 0.5 * written:  # fmt: skip
        # (most of what was written differs; a student who stopped early isn't told this)
        g.notes.append("More than half the words differ: check that you picked the answer key "
                       "for the dictation you wrote.")  # fmt: skip
    return g


# --- alignment -------------------------------------------------------------------------------
def _canon(t: Token, rules: Rules) -> str:
    k = t.key
    return _VARIANTS.get(k, k) if rules.variants else k


def _align(kt: list[Token], at: list[Token], rules: Rules) -> list[_Op]:
    K = [_canon(t, rules) for t in kt]
    A = [_canon(t, rules) for t in at]
    hyphens = ([t.hyphen for t in kt], [t.hyphen for t in at])
    ops: list[_Op] = []
    for tag, i1, i2, j1, j2 in _open_number_anchors(_matches(K, A), K, A):
        if tag == "equal":
            ops += [_Op("equal", (i, i + 1), (j, j + 1)) for i, j in
                    zip(range(i1, i2), range(j1, j2), strict=True)]  # fmt: skip
        else:
            ops += _gap(K, A, i1, i2, j1, j2, rules, hyphens)
    return ops


def _matches(K: list[str], A: list[str]) -> list[tuple[str, int, int, int, int]]:
    """Opcodes like ``SequenceMatcher.get_opcodes`` ("equal" runs and the stretches between),
    from the longest common word sequence of the whole texts (an edit distance where a
    changed word costs a drop plus an add, so words moved elsewhere stay unpaired and become
    transpositions). difflib's longest-match-first can pair a repeated passage with the wrong
    copy of it; this can't. Rows are vectorized (numpy), so a 3,000-word transcript takes a
    fraction of a second; texts too big for that fall back to difflib."""
    n, m = len(K), len(A)
    if not n or not m:
        return SequenceMatcher(None, K, A, autojunk=False).get_opcodes()
    import numpy as np

    ids: dict[str, int] = {}
    k = np.array([ids.setdefault(w, len(ids)) for w in K], dtype=np.int32)
    a = np.array([ids.setdefault(w, len(ids)) for w in A], dtype=np.int32)
    if n * m > _FULL_CELLS:
        pairs = _banded_pairs(K, A, k, a)
        if pairs is None:  # too big even banded (hours of dictation)
            return SequenceMatcher(None, K, A, autojunk=False).get_opcodes()
        return _opcodes(pairs, n, m)
    ar = np.arange(m + 1, dtype=np.int32)
    prev = ar.copy()
    back = np.empty((n + 1, m + 1), dtype=np.uint8)  # 0 = pair, 1 = key word dropped, 2 = added
    back[0, :] = 2
    for i in range(1, n + 1):
        diag = prev[:-1] + 2 * (a != k[i - 1])
        up = prev[1:] + 1
        t = np.empty(m + 1, dtype=np.int32)
        t[0] = i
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


def _banded_pairs(K, A, k, a) -> list[tuple[int, int, bool]] | None:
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
    inf = np.int32(1_000_000_000)
    los = [max(0, round(i * m / n) - half) for i in range(n + 1)]
    his = [min(m, round(i * m / n) + half) for i in range(n + 1)]
    los = [min(lo, his[x]) for x, lo in enumerate(los)]
    his[-1], los[0] = m, 0
    prev_lo, prev = 0, np.arange(his[0] + 1, dtype=np.int32)  # row 0: every word added
    backs: list[np.ndarray] = [np.full(his[0] + 1, 2, dtype=np.uint8)]

    def prev_at(js: np.ndarray) -> np.ndarray:
        out = np.full(len(js), inf, dtype=np.int32)
        ok = (js >= prev_lo) & (js < prev_lo + len(prev))
        out[ok] = prev[js[ok] - prev_lo]
        return out

    for i in range(1, n + 1):
        lo, hi = los[i], his[i]
        js = np.arange(lo, hi + 1, dtype=np.int32)
        diag = prev_at(js - 1)
        has_left = js >= 1
        diag[~has_left] = inf
        diag[has_left] += 2 * (a[js[has_left] - 1] != k[i - 1])
        up = prev_at(js) + 1
        t = np.minimum(diag, up)
        cur = np.minimum.accumulate(t - js) + js  # cur[j] = min(t[j], cur[j-1] + 1)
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
    would otherwise cut the phrase in two before the stretch search can see it whole. That
    search still pairs the words when they really are the same."""

    def numeric(op):
        return any(is_numeric(w) for w in K[op[1] : op[2]] + A[op[3] : op[4]])

    ops = list(opcodes)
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


def _same(K: list[str], A: list[str], i0: int, i1: int, j0: int, j1: int,
          rules: Rules, hyphens: tuple[list[bool], list[bool]] | None = None,
          ) -> tuple[str, bool] | None:  # fmt: skip
    """Whether key[i0:i1] and transcript[j0:j1] are the same words written differently:
    (kind, counted), or None. ``hyphens``: whether each key / transcript word is joined to
    the next by a hyphen."""
    k, a = K[i0:i1], A[j0:j1]
    if any(w.startswith("¶") for w in k + a):
        return None
    if (len(k) == 1 or len(a) == 1) and len(k) + len(a) <= 3 and contraction_equal(k, a):
        return "contraction", rules.contractions
    if (len(k), len(a)) != (1, 1) and len(k) + len(a) <= 4 and _joined(k) == _joined(a):
        # "coworker" for "co-worker" (or the other way) is only a hyphen, and exams don't
        # count hyphens; "everyday" for "every day" joins two words and counts
        kh, ah = hyphens or ([], [])
        only_hyphens = all(kh[i0 : i1 - 1]) and all(ah[j0 : j1 - 1]) and bool(hyphens)
        return "split", not only_hyphens
    if all(is_numeric(w) for w in k + a):
        kv, av = number_values(k), number_values(a)
        if kv & av:
            return "number", rules.numbers
        # "seven a.m." for "7:00 a.m."
        if {*K[i1 : i1 + 1], *A[j1 : j1 + 1]} & {"am", "pm"} and same_whole_hour(kv, av):
            return "number", rules.numbers
        # "May 1st", "October the 14th", "the 14th of October"
        in_date = any(w in MONTHS for w in K[max(0, i0 - 2) : i0] + K[i1 : i1 + 2])
        if in_date and {n.value for n in kv} & {n.value for n in av}:
            return "number", False  # "May 1st" for "May 1": not an error on exams
    return None


_JOINED_SPELLINGS = {"alright": "allright"}  # joined with a letter fewer: still "all right"


def _joined(words: list[str]) -> str:
    joined = "".join(words)
    return _JOINED_SPELLINGS.get(joined, joined)


def _gap(K, A, i1, i2, j1, j2, rules, hyphens=None) -> list[_Op]:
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
                    if a == b == 1 and not (phrasey[i] or phrasey_a[j]):
                        continue
                    if (a > 1 or b > 1) and not (any(phrasey[i:i + a]) or any(
                            phrasey_a[j:j + b]) or a + b <= 4):  # fmt: skip
                        continue
                    same = _same(K, A, i1 + i, i1 + i + a, j1 + j, j1 + j + b, rules, hyphens)
                    if same:
                        moves.append((a, b, int(same[1]), ("same", *same)))
                eq = K[i1 + i] == A[j1 + j]
                # pair look-alike words first ("rushing" / "running", not "rushing" / "out")
                step = 0 if eq else 1 if _alike(K[i1 + i], A[j1 + j]) else 1.001
                moves.append((1, 1, step, ("equal" if eq else "sub",)))
            if i < n:
                moves.append((1, 0, 1, ("del",)))
            if j < m:
                moves.append((0, 1, 1, ("ins",)))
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
    if kl.replace("'", "") == al.replace("'", ""):
        return "misspelled"  # "didnt" for "didn't"
    for x, y in ((kl, al), (al, kl)):
        if x.startswith(y) and x[len(y) :] in _ENDINGS and len(y) >= 2:
            return "ending"
        if y.endswith("e") and x.startswith(y[:-1]) and x[len(y) - 1 :] in ("ed", "ing"):
            return "ending"
    similar = SequenceMatcher(None, kl, al).ratio() >= 0.7 and min(len(kl), len(al)) >= 3
    return "misspelled" if similar else "wrong"


def _classify(ops: list[_Op], kt: list[Token], at: list[Token], rules: Rules,
              capitals: bool) -> list[Mark]:  # fmt: skip
    marks: list[Mark] = []
    dropped: list[tuple[int, Mark]] = []  # (key index, mark) for the transposition pass
    added: list[tuple[int, Mark]] = []
    k_start, a_start = _sentence_starts(kt), _sentence_starts(at)
    paired = [op for op in ops if op.tag in ("equal", "same", "sub")]
    k_next = _next_paired(len(kt), [op.i for op in paired])
    a_next = _next_paired(len(at), [op.j for op in paired])

    def punctuation(i, j):
        _punctuation(kt, at, i, j, rules, marks, k_next, a_next)

    def mark(kind, counted, i_span, j_span, note="", j_insert=None):
        ks = _chars(kt, i_span, 0)
        if j_span[0] == j_span[1]:
            pos = _insert_at(at, j_span[0] if j_insert is None else j_insert)
            js = (pos, pos)
        else:
            js = _chars(at, j_span, 0)
        m = Mark(kind, counted, _text(kt, i_span), _text(at, j_span), ks, js, note)
        marks.append(m)
        return m

    for op in ops:
        if op.tag == "equal":
            k, a = kt[op.i[0]], at[op.j[0]]
            kn, an = without_periods(k.text), without_periods(a.text)
            if k.designation:
                # "Mr. Harris:" for "MR. HARRIS:" is fine; "mr. harris:" lacks capitals
                if capitals and any(x[:1].isupper() and y[:1].islower() for x, y in
                                    zip(k.text.split(), a.text.split(), strict=False)):  # fmt: skip
                    mark("capital", True, op.i, op.j, "Capital letter")
            elif kn.lower() != an.lower():
                pass  # a variant (Mrs. / Ms.): accepted
            elif capitals and kn != an and not (k_start[op.i[0]] != a_start[op.j[0]]
                                                 and kn[1:] == an[1:]):  # fmt: skip
                # (a first letter that follows a sentence break moved by the student: no)
                mark("capital", True, op.i, op.j, "Capital letter")
            elif rules.punctuation != "none" and k.text.lower() != a.text.lower():
                mark("punctuation", True, op.i, op.j, "Period in an abbreviation")
            punctuation(op.i[1] - 1, op.j[1] - 1)
        elif op.tag == "same":
            mark(op.kind, op.counted, op.i, op.j)
            punctuation(op.i[1] - 1, op.j[1] - 1)
        elif op.tag == "sub":
            k, a = kt[op.i[0]], at[op.j[0]]
            if k.designation or a.designation:
                # "So" for "Q.": the designation's stroke translated as a word, one error
                mark("speaker", True, op.i, op.j)
            else:
                mark(_word_kind(k.text, a.text), True, op.i, op.j)
                punctuation(op.i[0], op.j[0])
        elif op.tag == "del":
            k = kt[op.i[0]]
            m = mark("speaker" if k.designation else "dropped", True, op.i, op.j)
            # a missing Q/A goes where its line starts, and so does a missing first word of a
            # sentence (not at the end of the line before, ahead of its period)
            if (k.designation or k_start[op.i[0]]) and op.j[0] < len(at):
                m.attempt_span = (at[op.j[0]].start, at[op.j[0]].start)
            if not k.designation:
                dropped.append((op.i[0], m))
        else:
            a = at[op.j[0]]
            m = mark("speaker" if a.designation else "added", True, op.i, op.j)
            if not a.designation:
                added.append((op.i[0], m))
    # a word dropped here and added a few words away is one word out of order, not two errors
    used = set()
    for ki, d in dropped:
        want = _canon_text(d.expected, rules)
        for n, (ai, x) in enumerate(added):
            # ai: the key word it was added before, so moved past ai - ki - 1 words forward
            if n not in used and max(ki - ai, ai - ki - 1) <= _TRANSPOSE_WINDOW and \
                    _canon_text(x.written, rules) == want and \
                    _one_sentence(kt, ki, ai):  # fmt: skip
                used.add(n)
                d.kind, d.written, d.attempt_span = "transposed", x.written, x.attempt_span
                marks.remove(x)
                break
    return marks


def _one_sentence(kt: list[Token], ki: int, ai: int) -> bool:
    """Whether key word ki and the place before key word ai are in one sentence of one turn:
    a word dropped in the question and added in the answer wasn't moved, it's two errors."""
    # moved forward: the words from it up to the one it now follows (that one's period ends
    # the same sentence); moved back: the words from where it went up to it
    between = kt[ki : ai - 1] if ai > ki else kt[ai:ki]
    stop = kt[ai - 1 : ai] if ai > ki else []
    return not any(t.designation or any(c in ".?!" for c in t.after) for t in between) and \
        not any(t.designation for t in stop)  # fmt: skip


def _canon_text(text: str, rules: Rules) -> str:
    k = without_periods(text.lower())
    return _VARIANTS.get(k, k) if rules.variants else k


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


def _ending(tokens: list[Token], i: int, nxt: list[int], key: bool) -> tuple[str, bool]:
    """The sentence-ending mark after token i, or after the unpaired words that follow it
    ("Yes, sir." for "Yes.": the period moved past the added word), and whether it's an
    abbreviation's own period ("Yes. O.K." ends with the one in "O.K."). In the key, only an
    abbreviation that ends its line ends a sentence that way ("at 9 a.m. in Room 101" doesn't);
    in the transcript, any can stand for the period the key has."""
    for t in tokens[i : max(i + 1, nxt[i + 1] if i + 1 < len(nxt) else len(tokens))]:
        if e := next((c for c in t.after if c in ".?!"), ""):
            return e, False
        if t.text.endswith(".") and (t.last or not key):
            return ".", True
    return "", False


def _punctuation(kt, at, i: int, j: int, rules: Rules, marks: list[Mark], k_next: list[int],
                 a_next: list[int]) -> None:  # fmt: skip
    """Compare the punctuation after key token i and transcript token j."""
    if rules.punctuation == "none" or i < 0 or j < 0:
        return
    k, a = kt[i], at[j]
    if k.designation or a.designation:
        return
    (ke, k_own), (ae, a_own) = _ending(kt, i, k_next, True), _ending(at, j, a_next, False)
    if a_own and ke != ".":
        ae = ""  # an abbreviation's period stands only for a period
    if k_own and not ae and "." not in a.text and \
            without_periods(k.text.lower()) == a.text.lower():  # fmt: skip
        return  # "am" for "a.m." at the end: one period left out, already counted
    key_span = (k.end, k.end + len(k.after))
    note = ""
    if ke and not ae:
        note = "Missing question mark" if ke == "?" else "Missing period"
    elif ke and ae and ke != ae and "?" in (ke, ae):
        note = "Question mark instead of a period" if ae == "?" else \
            "Period instead of a question mark"  # fmt: skip
    elif not ke and ae == "?":
        note = "Added question mark"
    elif rules.punctuation == "all" and "," in k.after and not any(c in a.after for c in ",;:.?!-"):
        note = "Missing comma"
    if note:
        js = (a.end, a.end + len(a.after)) if a.after else (a.end, a.end)
        marks.append(Mark("punctuation", True, k.after.strip(), a.after.strip(), key_span, js,
                          note))  # fmt: skip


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
