"""Text normalization for comparing transcripts (WER / ASR validation).

Spells out numbers so "March 4th, 1985" and "March fourth nineteen eighty-five" compare equal,
lowercases, and drops punctuation. Not used for answer keys, which keep the source text.
"""

import re
import unicodedata

import numpy as np
from num2words import num2words

_ORDINAL = re.compile(r"\b(\d{1,3}(?:,\d{3})+|\d+)(st|nd|rd|th)\b", re.I)
_GLUED_AM_PM = re.compile(r"(?<=\d)(?=[ap]\.?m\b)", re.I)  # "8am"
_DECIMAL = re.compile(r"(\$)?(?<![\d.,])(\d[\d,]*)\.(\d+)(?!\.?\d)")
_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_NUMBER = re.compile(r"\b\d{1,3}(?:,\d{3})+\b|\b\d+\b")


def _spell_number(m: re.Match) -> str:
    s = m.group(0).replace(",", "")
    n = int(s)
    if "," not in m.group(0) and len(s) == 4 and 1100 <= n <= 2099:
        return num2words(n, to="year")
    return num2words(n)


def _spell_time(m: re.Match) -> str:
    hour, minute = int(m.group(1)), int(m.group(2))
    if minute == 0:
        return f"{num2words(hour)} o'clock"
    minute_words = num2words(minute) if minute >= 10 else f"oh {num2words(minute)}"
    return f"{num2words(hour)} {minute_words}"


def _spell_decimal(m: re.Match) -> str:
    dollar, whole, part = m.groups()
    if dollar and len(part) == 2:  # cents: "$5.50" is "five fifty", "$5.00" just "five"
        return f"{whole} {part.lstrip('0')}"
    return f"{whole} point {' '.join(num2words(int(d)) for d in part)}"


def normalize_words(text: str) -> list[str]:
    t = unicodedata.normalize("NFD", text)  # "José" may be heard as "Jose"
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = _GLUED_AM_PM.sub(" ", t)
    t = re.sub(r"(?<=\d) ?%", " percent", t)
    t = _ORDINAL.sub(lambda m: num2words(int(m.group(1).replace(",", "")), to="ordinal"), t)
    t = _DECIMAL.sub(_spell_decimal, t)
    t = _TIME.sub(_spell_time, t)
    t = _NUMBER.sub(_spell_number, t)
    t = t.lower().replace("’", "'")
    t = re.sub(r"(?<=\w)\.(?=\w)", "", t)  # a.m. -> am.
    t = re.sub(r"[^a-z0-9']+", " ", t)
    return [w.strip("'") for w in t.split() if w.strip("'")]


# --- alignment -------------------------------------------------------------------------------
# Long takes (2026-11-11): an hour at 350 WPM is ~21,000 words a side, and the whole table was
# ~1.8 GB and minutes of Python. Up to EXACT_CELLS the whole table is computed, a row at a time
# with numpy (the same result as always); past it, the texts are cut at words each side has
# exactly once, in the same order, and only the stretches between those are aligned exactly.
EXACT_CELLS = 4_000_000  # table cells (~16 MB) aligned in one piece


def _ids(ref: list[str], hyp: list[str]) -> tuple[np.ndarray, np.ndarray]:
    vocab: dict[str, int] = {}
    r = np.fromiter((vocab.setdefault(w, len(vocab)) for w in ref), np.int64, len(ref))
    h = np.fromiter((vocab.setdefault(w, len(vocab)) for w in hyp), np.int64, len(hyp))
    return r, h


def _rows(r: np.ndarray, h: np.ndarray):
    """The Levenshtein table a row at a time: row i holds the distances from ``ref[:i]``."""
    cols = np.arange(len(h) + 1, dtype=np.int32)
    row = cols.copy()
    yield row
    step = np.empty(len(h) + 1, np.int32)
    for i, tok in enumerate(r, 1):
        step[0] = i
        np.minimum(row[1:] + 1, row[:-1] + (h != tok), out=step[1:])  # deletion, substitution
        row = np.minimum.accumulate(step - cols) + cols  # then insertions: min over k <= j
        yield row  # of step[k] + (j - k)


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    last = None
    for row in _rows(*_ids(ref, hyp)):  # one row in memory at a time
        last = row
    return int(last[-1])


def _align_exact(ref: list[str], hyp: list[str], out: list, r0: int, h0: int) -> None:
    """Align ``ref[r0:r0+n]`` with ``hyp[h0:h0+m]`` (the slices passed) into ``out``."""
    n, m = len(ref), len(hyp)
    d = np.empty((n + 1, m + 1), dtype=np.int32)
    for i, row in enumerate(_rows(*_ids(ref, hyp))):
        d[i] = row
    i, j = n, m
    while i > 0 and j > 0:
        if d[i, j] == d[i - 1, j - 1] + (ref[i - 1] != hyp[j - 1]):
            out[r0 + i - 1] = h0 + j - 1
            i, j = i - 1, j - 1
        elif d[i, j] == d[i - 1, j] + 1:
            i -= 1
        else:
            j -= 1


def _increasing(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The longest run of ``pairs`` (already in ref order) whose hyp positions also rise."""
    from bisect import bisect_left

    tails: list[int] = []  # smallest hyp position ending a run of each length
    ends: list[int] = []  # ...and which pair that is
    back: list[int | None] = [None] * len(pairs)
    for k, (_, j) in enumerate(pairs):
        p = bisect_left(tails, j)
        back[k] = ends[p - 1] if p else None
        if p == len(tails):
            tails.append(j)
            ends.append(k)
        else:
            tails[p], ends[p] = j, k
    out, k = [], ends[-1] if ends else None
    while k is not None:
        out.append(pairs[k])
        k = back[k]
    return out[::-1]


def _anchors(ref, hyp, r0, r1, h0, h1) -> list[tuple[int, int]]:
    """Words that occur exactly once in ``ref[r0:r1]`` and once in ``hyp[h0:h1]``, in order."""
    from collections import Counter

    rc, hc = Counter(ref[r0:r1]), Counter(hyp[h0:h1])
    where = {w: j for j, w in enumerate(hyp[h0:h1], h0) if hc[w] == 1 and rc[w] == 1}
    return _increasing([(i, where[w]) for i, w in enumerate(ref[r0:r1], r0) if w in where])


WINDOW = 1000  # ref words per window in a long stretch with no anchors


def _align_windows(ref, hyp, out, r0, r1, h0, h1) -> None:
    """A long stretch without anchors (a small vocabulary said over and over): align a window
    at a time, keep its first three quarters up to the last exact match, and go on from there.
    Linear, and right whenever the two sides stay roughly in step."""
    while (r1 - r0) * (h1 - h0) > EXACT_CELLS:
        ratio = (h1 - h0) / (r1 - r0)
        rw = min(r1, r0 + WINDOW)
        hw = min(h1, h0 + int((rw - r0) * min(ratio, 2.0)) + WINDOW // 2)
        piece: list[int | None] = [None] * (rw - r0)
        _align_exact(ref[r0:rw], hyp[h0:hw], piece, 0, 0)
        keep = max(1, 3 * (rw - r0) // 4)
        matched = [k for k in range(keep) if piece[k] is not None]
        last = next((k for k in reversed(matched) if ref[r0 + k] == hyp[h0 + piece[k]]), None)
        if last is None and matched:  # nothing in common: keep its substitutions
            last = matched[-1]
        if last is None:  # nothing heard here at all: move on in step
            r0, h0 = r0 + keep, min(h1, h0 + int(keep * ratio))
            continue
        for k in range(last + 1):
            if piece[k] is not None:
                out[r0 + k] = h0 + piece[k]
        r0, h0 = r0 + last + 1, h0 + piece[last] + 1
    _align_exact(ref[r0:r1], hyp[h0:h1], out, r0, h0)


def align(ref: list[str], hyp: list[str]) -> list[int | None]:
    """Levenshtein alignment: for each ref token, the hyp index it matched or was substituted
    by, or None if the hypothesis deleted it. Exact up to ``EXACT_CELLS``; longer texts are
    aligned piecewise between anchors (see above), in near-linear time and memory, and a
    stretch still too big with no anchors a window at a time (``_align_windows``)."""
    out: list[int | None] = [None] * len(ref)
    todo = [(0, len(ref), 0, len(hyp))]
    while todo:
        r0, r1, h0, h1 = todo.pop()
        if (r1 - r0) * (h1 - h0) <= EXACT_CELLS:
            _align_exact(ref[r0:r1], hyp[h0:h1], out, r0, h0)
            continue
        while r0 < r1 and h0 < h1 and ref[r0] == hyp[h0]:  # same start and end: matched
            out[r0] = h0
            r0, h0 = r0 + 1, h0 + 1
        while r0 < r1 and h0 < h1 and ref[r1 - 1] == hyp[h1 - 1]:
            r1, h1 = r1 - 1, h1 - 1
            out[r1] = h1
        if (r1 - r0) * (h1 - h0) <= EXACT_CELLS:
            _align_exact(ref[r0:r1], hyp[h0:h1], out, r0, h0)
            continue
        anchors = _anchors(ref, hyp, r0, r1, h0, h1)
        if not anchors:
            _align_windows(ref, hyp, out, r0, r1, h0, h1)
            continue
        for i, j in anchors:
            out[i] = j
            todo.append((r0, i, h0, j))
            r0, h0 = i + 1, j + 1
        todo.append((r0, r1, h0, h1))
    return out


def alignment_errors(ref: list[str], hyp: list[str], mapping: list[int | None]) -> int:
    """Word edits an alignment from ``align`` makes: deletions, substitutions, and the hyp
    words nothing aligned to. For an exact alignment this is the edit distance."""
    used = [j for j in mapping if j is not None]
    subs = sum(ref[i] != hyp[j] for i, j in enumerate(mapping) if j is not None)
    return (len(ref) - len(used)) + subs + (len(hyp) - len(used))


def word_errors(ref: str, hyp: str) -> tuple[int, int]:
    """(word edits, reference word count) after normalization; WER = edits / ref words."""
    r, h = normalize_words(ref), normalize_words(hyp)
    return edit_distance(r, h), len(r)
