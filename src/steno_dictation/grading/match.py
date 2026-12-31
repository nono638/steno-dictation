"""Which recording was a transcript written from? (Requested 2026-12-24: a transcript graded
against the job before's answer key got 3%.)

What's compared is word order: pairs of words and three in a row. Single words don't work: any
two Q&A scripts share more than half of them. Two tests, both needed:

- enough of the transcript is in the best key (``MIN_SCORE``);
- against every other key, what tells the two scripts apart (the pairs and runs only one of them
  has) points clearly to the best one (``EDGE``, ``CLEAR``). Stock phrases, which every script
  shares, count for nothing here.

Tried on 14 real answer keys and invented ones, with words changed, dropped, and added: a whole
transcript with half its words wrong always found its recording; the first tenth of one, half
wrong, nine times in ten (four in five for the invented ones), and was matched to another
recording once in about a hundred tries. When it isn't clear, nothing is matched.
"""

import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from steno_dictation.grading.files import read_transcript
from steno_dictation.grading.tokens import clean

MIN_WORDS = 20  # shorter transcripts say too little ("Good morning. Please state your name")
MIN_SCORE = 0.15  # below this nothing is recognized
EDGE = 4  # pairs and runs that only one of two scripts has: fewer say nothing
CLEAR = 2.0  # the best match needs this many times the other's
TIE = 0.95  # recordings this close to the best, with nothing to tell them apart: equally good
WHOLE = 0.9  # a transcript this long, against its key, wasn't stopped early
AHEAD = 0.02  # how much better the chosen one of several must cover the transcript to be sure

_LABEL = re.compile(r"^[ \t]*[QA](?:[.:]|(?=[ \t]{2}|\t))", re.M)
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


@dataclass(frozen=True)
class Fingerprint:
    words: int
    pairs: Counter
    runs: Counter  # three words in a row

    @cached_property
    def marks(self) -> frozenset:
        return frozenset(self.pairs) | frozenset(self.runs)


@dataclass(frozen=True)
class Candidate:
    id: str
    key_file: Path
    mine: bool = False  # one of the open job's recordings
    made: float = 0.0


@dataclass(frozen=True)
class Match:
    id: str  # the recording it was written from
    score: float
    selected: float  # the picked recording's score
    same: tuple[str, ...] = ()  # other recordings it fits just as well
    sure: bool = True  # False: it could as well be one of ``same`` (the same text, or cut short)


def fingerprint(text: str) -> Fingerprint:
    words = _WORD.findall(_LABEL.sub(" ", clean(text)[0]).lower())
    return Fingerprint(len(words), Counter(zip(words, words[1:], strict=False)),
                       Counter(zip(words, words[1:], words[2:], strict=False)))  # fmt: skip


def overlap(written: Fingerprint, key: Fingerprint) -> float:
    """0 to 1: how much of ``written`` is in ``key``, in the same order."""

    def share(a: Counter, b: Counter) -> float:
        total = sum(a.values())
        return sum(min(n, b[g]) for g, n in a.items()) / total if total else 0.0

    return (share(written.pairs, key.pairs) + share(written.runs, key.runs)) / 2


class Matcher:
    """Finds the recording; remembers each answer key's fingerprint until the file changes."""

    def __init__(self):
        self._keys: dict[Path, tuple[tuple, Fingerprint | None]] = {}

    def key(self, path: Path) -> Fingerprint | None:
        """None for a key that can't be read."""
        path = Path(path)
        try:
            st = path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
            if path not in self._keys or self._keys[path][0] != stamp:
                self._keys[path] = (stamp, fingerprint(read_transcript(path)))
        except Exception:  # noqa: BLE001 - one bad file must not stop the others
            return None
        return self._keys[path][1]

    def find(self, transcript: str, candidates: list[Candidate],
             selected: str | None = None) -> Match | None:  # fmt: skip
        """The recording ``transcript`` was written from, or None if that isn't clear. If
        several recordings fit equally (one script, read twice): the selected one, else the
        open job's, else the one that ends where the transcript does (one script trimmed for
        several speeds: the slow one's text is the start of the fast one's), else the newest."""
        written = fingerprint(transcript)
        if written.words < MIN_WORDS:
            return None
        keys = {c.id: k for c in candidates if (k := self.key(c.key_file)) is not None}
        scores = {i: overlap(written, k) for i, k in keys.items()}
        if not scores:
            return None
        best = max(scores, key=scores.get)
        top = scores[best]
        if top < MIN_SCORE:
            return None
        ours = written.marks & keys[best].marks
        equal = []
        for c in candidates:
            if c.id not in keys:
                continue
            theirs = keys[c.id].marks
            for_best = len(ours - theirs)
            for_other = len((written.marks & theirs) - ours)
            if max(for_best, for_other) < EDGE and scores[c.id] >= TIE * top:
                equal.append(c)  # another recording of the script, or of the same part of it
            elif for_best < max(EDGE, CLEAR * for_other):
                return None
        # both ways: how much of the transcript is in the key, and of the key in the transcript
        fit = {c.id: scores[c.id] + overlap(keys[c.id], written) for c in equal}
        chosen = max(equal, key=lambda c: (c.id == selected, c.mine, fit[c.id], c.made)).id
        same = tuple(c.id for c in equal if c.id != chosen)
        sure = not same or (written.words >= WHOLE * keys[chosen].words
                            and all(fit[chosen] >= fit[i] + AHEAD for i in same))  # fmt: skip
        return Match(chosen, scores[chosen], scores.get(selected, 0.0), same, sure)
