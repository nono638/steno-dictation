"""Validate stage (spec §6, §8 acceptance): rolling 30 s windows within tolerance of target.

Two independent measurements:
  - timeline: words placed by the pacer, spread evenly over each utterance's span (exact, cheap)
  - ASR: faster-whisper word timestamps on the rendered audio, aligned to the answer key so
    counts come from the key and timing from what was actually heard (see check_heard)
The ASR side also finds gaps: key words in a row it didn't hear (a warning, never a failure).
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np

from steno_dictation.audio.vad import detect_speech
from steno_dictation.pipeline.pacing import Take
from steno_dictation.textnorm import align, alignment_errors, normalize_words

WINDOW_S = 30.0
STEP_S = 1.0


@dataclass(frozen=True)
class WindowStats:
    starts: np.ndarray
    wpm: np.ndarray
    target: float
    tolerance: float

    @property
    def deviation(self) -> np.ndarray:
        return self.wpm / self.target - 1

    @property
    def in_tolerance_frac(self) -> float:
        return float(np.mean(np.abs(self.deviation) <= self.tolerance)) if len(self.wpm) else 0.0

    @property
    def passed(self) -> bool:
        return len(self.wpm) > 0 and bool(np.all(np.abs(self.deviation) <= self.tolerance))

    def summary(self) -> dict:
        return {
            "windows": len(self.wpm),
            "min_wpm": round(float(self.wpm.min()), 1),
            "max_wpm": round(float(self.wpm.max()), 1),
            "mean_wpm": round(float(self.wpm.mean()), 1),
            "max_abs_dev_pct": round(100 * float(np.abs(self.deviation).max()), 1),
            "in_tolerance_pct": round(100 * self.in_tolerance_frac, 1),
            "passed": self.passed,
        }


def rolling_wpm(
    events: list[tuple[float, float, float]],
    span: tuple[float, float],
    window_s: float = WINDOW_S,
    step_s: float = STEP_S,
) -> tuple[np.ndarray, np.ndarray]:
    """``events`` = (start_s, end_s, words); each event's words are spread evenly over it.
    Spans shorter than one window yield a single window covering the whole span."""
    t0, t1 = span
    width = min(window_s, t1 - t0)
    starts = np.arange(t0, t1 - width + 1e-9, step_s) if width > 0 else np.array([t0])
    ev = np.array(events, dtype=np.float64).reshape(-1, 3)
    s, e, w = ev[:, 0], ev[:, 1], ev[:, 2]
    dur = np.maximum(e - s, 1e-9)
    wpm = []
    for a in starts:
        b = a + width
        overlap = np.clip(np.minimum(e, b) - np.maximum(s, a), 0, None)
        frac = np.where(e - s > 1e-9, overlap / dur, ((s >= a) & (s < b)).astype(float))
        wpm.append(float((w * frac).sum()) / width * 60)
    return starts, np.array(wpm)


def timeline_windows(take: Take, window_s: float = WINDOW_S, step_s: float = STEP_S) -> WindowStats:
    events = [(u.start_s, u.end_s, u.words) for u in take.utterances]
    span = (take.utterances[0].start_s, take.utterances[-1].end_s)
    starts, wpm = rolling_wpm(events, span, window_s, step_s)
    return WindowStats(starts, wpm, take.config.target_wpm, take.config.tolerance)


def speech_only_wpm(take: Take) -> float:
    """For the report only. Without the graphics card libraries (a RunPod-only install has no
    Silero), the lines' own lengths stand in: the pacer trimmed them, so they're nearly all
    speech."""
    try:
        speech_s = detect_speech(take.audio, take.sample_rate).speech_s
    except ImportError:
        speech_s = sum(u.end_s - u.start_s for u in take.utterances)
    return take.words / speech_s * 60 if speech_s else float("nan")


GAP_TEXT_WORDS = 25  # when nothing at all was heard, the report quotes this much of the key
MIN_GAP_WORDS = 3  # key words in a row not heard: fewer is Whisper slipping on a name/number
SLIP_SIMILARITY = 0.8  # a run spelled this much like what was heard there is the same words


@dataclass(frozen=True)
class Gap:
    """Answer-key words in a row the speech check didn't hear (deleted or heard as something
    else): the voice may have skipped or garbled them, so the key has words the audio lacks.
    ``line``: the answer key's line (1 = first); ``at_s``: from the dictation's start. ``text``
    is the user's own script: their report may show it, logs and warnings never do."""

    line: int
    designation: str  # "Q.", "A.", "THE COURT:", ... ("" for narration)
    words: int
    at_s: float
    text: str


@dataclass
class AsrValidation:
    windows: WindowStats
    wer: float
    matched_frac: float  # reference tokens ASR heard exactly (the rest are interpolated)
    transcript: str
    backend: str | None
    gaps: list[Gap] = field(default_factory=list)


@dataclass
class HeardCheck:
    events: list[tuple[float, float, float]]  # point events for rolling_wpm
    wer: float
    matched: float  # exact-match fraction of the key's tokens
    gaps: list[Gap]


def _key_lines(take: Take) -> list[int]:
    """Each turn's line in the answer key (``Script.answer_key``: "BY MR. X:" lines count)."""
    lines, n = [], 0
    for t in take.script.turns:
        n += 2 if t.preamble else 1
        lines.append(n)
    return lines


_REST_OF_WORD = re.compile(r"%|[.,:/]\w")


def whole_words(heard: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """Whisper's words with the pieces of a number or abbreviation together again: it cuts "3.5"
    into "3" and ".5", "50%" into "50" and "%", and "a.m." into "a" and ".m."."""
    out: list[tuple[float, float, str]] = []
    for s, e, w in heard:
        if out and _REST_OF_WORD.match(w):
            start, _, first = out.pop()
            s, w = start, first + w
        out.append((s, e, w))
    return out


def check_heard(take: Take, heard: list[tuple[float, float, str]]) -> HeardCheck:
    """Place the answer key's word counts at the times ASR heard them, and find the gaps.

    Reference and ASR tokens are normalized and aligned; each reference token carries an even
    share of its utterance's word count and takes the midpoint time of the ASR token it aligned
    to. Tokens ASR deleted are interpolated between their timed neighbours. Counting stays exact
    (from the key) while timing comes from the rendered audio, independent of the pacer.

    Gaps are counted in the key's own words, so "1985" (three words spelled out) is one: a
    word is missed when none of its tokens was heard exactly, and ``MIN_GAP_WORDS`` missed in a
    row are a gap, unless what was heard there is spelled almost the same ("Vanderberg")."""
    ref, ref_w, word_of = [], [], []  # word_of: the token's index in ``words``
    words: list[tuple[str, int]] = []  # (key word as written, turn index)
    for u in take.utterances:
        toks = normalize_words(u.text)
        ref += toks
        ref_w += [u.words / len(toks)] * len(toks) if toks else []
        written = u.text.split()
        per_word = [normalize_words(w) for w in written]
        if [t for p in per_word for t in p] != toks:  # can't split by word: a token each
            written, per_word = toks, [[t] for t in toks]
        for w, p in zip(written, per_word, strict=True):
            if p:  # "--" and the like: nothing to hear
                word_of += [len(words)] * len(p)
                words.append((w, u.turn_index))
    hyp, hyp_t = [], []
    for s, e, w in whole_words(heard):
        for tok in normalize_words(w):
            hyp.append(tok)
            hyp_t.append((s + e) / 2)
    mapping = align(ref, hyp)
    known = [(i, hyp_t[j]) for i, j in enumerate(mapping) if j is not None]
    if not known:  # nothing of it was heard: one gap, the whole key
        if len(words) < MIN_GAP_WORDS:
            return HeardCheck([], float("nan"), 0.0, [])
        turn = words[0][1]
        text = " ".join(w for w, _ in words[:GAP_TEXT_WORDS])
        text += " …" if len(words) > GAP_TEXT_WORDS else ""
        whole = Gap(_key_lines(take)[turn], take.script.turns[turn].designation, len(words),
                    round(take.utterances[0].start_s, 1), text)  # fmt: skip
        return HeardCheck([], 1.0, 0.0, [whole])
    idx, times = zip(*known, strict=True)
    t = np.interp(np.arange(len(ref)), idx, times)
    events = [(float(ti), float(ti), w) for ti, w in zip(t, ref_w, strict=True)]
    exact = [j is not None and ref[i] == hyp[j] for i, j in enumerate(mapping)]
    gaps = _gaps(take, ref, hyp, mapping, exact, word_of, words, t)
    errs = alignment_errors(ref, hyp, mapping)
    return HeardCheck(events, errs / len(ref), sum(exact) / len(ref), gaps)


def _gaps(take, ref, hyp, mapping, exact, word_of, words, t) -> list[Gap]:
    heard_word = [False] * len(words)
    first_tok: dict[int, int] = {}
    for i, w in enumerate(word_of):
        heard_word[w] |= exact[i]
        first_tok.setdefault(w, i)
    runs, start = [], None
    for w in range(len(words) + 1):
        if w < len(words) and not heard_word[w]:
            start = w if start is None else start
        elif start is not None:
            runs.append((start, w))
            start = None
    runs = [(a, b) for a, b in runs if b - a >= MIN_GAP_WORDS]
    if not runs:
        return []
    # what was heard between a run's neighbours: after the last exact match before it and
    # before the first one after it
    after_prev, upto, h = [0] * (len(ref) + 1), [len(hyp)] * (len(ref) + 1), 0
    for i in range(len(ref)):
        after_prev[i] = h
        h = mapping[i] + 1 if exact[i] else h
    h = len(hyp)
    for i in range(len(ref) - 1, -1, -1):
        h = mapping[i] if exact[i] else h
        upto[i] = h
    lines = _key_lines(take)
    out = []
    for a, b in runs:
        r0, r1 = first_tok[a], first_tok.get(b, len(ref))
        h0, h1 = after_prev[r0], upto[r1]
        said = SequenceMatcher(None, "".join(ref[r0:r1]), "".join(hyp[h0:h1]), autojunk=False)
        if said.ratio() >= SLIP_SIMILARITY:
            continue
        turn = words[a][1]
        out.append(Gap(lines[turn], take.script.turns[turn].designation, b - a,
                       round(float(t[r0]), 1), " ".join(w for w, _ in words[a:b])))  # fmt: skip
    return out


def heard_times(
    take: Take, heard: list[tuple[float, float, str]]
) -> tuple[list[tuple[float, float, float]], float, float]:
    """``check_heard`` without the gaps: (point events, WER, exact-match fraction)."""
    c = check_heard(take, heard)
    return c.events, c.wer, c.matched


def _clock(s: float) -> str:
    s = max(0, int(round(s)))
    return f"{s // 60}:{s % 60:02d}"


def gap_warning(name: str, gaps: list[Gap], offset_s: float = 0.0) -> str:
    """The run warning for one recording's gaps, in plain words, without the script's words
    (warnings go to the run log). ``offset_s``: the speaker introductions before the dictation,
    so the time is where to listen in the recording's audio."""

    def where(g: Gap) -> str:
        what = f" ({g.designation})" if g.designation else ""
        return f"near line {g.line}{what}, about {_clock(g.at_s + offset_s)} into the recording"

    if len(gaps) == 1:
        said = f"didn't hear {gaps[0].words} words in a row {where(gaps[0])}"
    else:
        shown = "; ".join(f"{g.words} {where(g)}" for g in gaps[:5])
        more = f"; and {len(gaps) - 5} more (see its report)" if len(gaps) > 5 else ""
        said = f"didn't hear several words in a row in {len(gaps)} places: {shown}{more}"
    return (f"‘{name}’: the speech check {said}. Listen there; if words are missing, make that "
            "recording again (the answer key has them).")  # fmt: skip


def asr_validate(take: Take, model: str = "base.en", asr=None) -> AsrValidation:
    """``asr``: something with ``WhisperASR``'s interface to listen with (a rented GPU's);
    default: Whisper on this computer."""
    if asr is None:
        from steno_dictation.asr.whisper import WhisperASR

        asr = WhisperASR(model)
    heard = asr.transcribe_words(take.audio, take.sample_rate)
    backend = asr.backend
    asr.unload()

    c = check_heard(take, heard)
    span = (take.utterances[0].start_s, take.utterances[-1].end_s)
    starts, wpm = rolling_wpm(c.events, span)
    return AsrValidation(
        windows=WindowStats(starts, wpm, take.config.target_wpm, take.config.tolerance),
        wer=c.wer,
        matched_frac=c.matched,
        transcript=" ".join(w for _, _, w in heard),
        backend=backend,
        gaps=c.gaps,
    )
