"""Silence management (spec §9): pause types, skewed sampling, and the pause budget solver.

Total take time is fixed by the target WPM. Pauses are drawn first (bounded, skewed short),
which fixes the silence budget; whatever time is left is the speech budget, and that sets how
fast the speech itself must run. After speech is rendered, pauses are rescaled (within their
bounds) to absorb the residual so the take lands on the target duration.
"""

from dataclasses import dataclass
from enum import StrEnum

import numpy as np


class PauseKind(StrEnum):
    WITHIN_TURN = "within_turn"  # sentence boundary, same speaker
    Q_TO_A = "q_to_a"  # question answered
    BETWEEN_TURNS = "between_turns"  # any other speaker change


@dataclass(frozen=True)
class PauseConfig:
    min_s: float = 0.1
    max_s: float = 1.0
    # Medians: Stivers 2009 (Q->A 0-300 ms), Heldner & Edlund 2010 (mode ~200 ms).
    median_within_s: float = 0.25
    median_q_to_a_s: float = 0.20
    median_between_s: float = 0.30
    sigma: float = 0.5  # log-normal spread (skews short with a long tail)

    def median(self, kind: PauseKind) -> float:
        return {
            PauseKind.WITHIN_TURN: self.median_within_s,
            PauseKind.Q_TO_A: self.median_q_to_a_s,
            PauseKind.BETWEEN_TURNS: self.median_between_s,
        }[kind]


def pause_kind(prev_role: str, role: str, same_turn: bool) -> PauseKind:
    """Roles are "Q" / "A" for examination turns (see pipeline.script), "" otherwise."""
    if same_turn:
        return PauseKind.WITHIN_TURN
    if prev_role == "Q" and role == "A":
        return PauseKind.Q_TO_A
    return PauseKind.BETWEEN_TURNS


def sample_pauses(kinds: list[PauseKind], cfg: PauseConfig, rng: np.random.Generator) -> np.ndarray:
    medians = np.array([cfg.median(k) for k in kinds])
    draws = medians * np.exp(cfg.sigma * rng.standard_normal(len(kinds)))
    return np.clip(draws, cfg.min_s, cfg.max_s)


NO_PAUSE_SLACK_S = 0.05  # one line only: this far off its length is on time (sample rounding)


@dataclass(frozen=True)
class FitResult:
    pauses: np.ndarray
    feasible: bool  # False when the requested total was outside n*min .. n*max


def fit_pauses(pauses: np.ndarray, total_s: float, cfg: PauseConfig) -> FitResult:
    """Scale pauses by one factor k (clipped to bounds) so they sum to ``total_s``."""
    n = len(pauses)
    if n == 0:
        return FitResult(pauses, abs(total_s) < NO_PAUSE_SLACK_S)
    lo_total, hi_total = n * cfg.min_s, n * cfg.max_s
    if total_s <= lo_total:
        return FitResult(np.full(n, cfg.min_s), total_s >= lo_total - 1e-6)
    if total_s >= hi_total:
        return FitResult(np.full(n, cfg.max_s), total_s <= hi_total + 1e-6)
    lo, hi = 0.0, cfg.max_s / max(pauses.min(), 1e-9)
    for _ in range(100):
        k = (lo + hi) / 2
        if np.clip(k * pauses, cfg.min_s, cfg.max_s).sum() < total_s:
            lo = k
        else:
            hi = k
    return FitResult(np.clip((lo + hi) / 2 * pauses, cfg.min_s, cfg.max_s), True)


def smooth_pauses(
    clip_s: list[float],
    words: list[float],
    pauses: np.ndarray,
    silence_total_s: float,
    cfg: PauseConfig,
    window_s: float = 30.0,
    iterations: int = 6,
) -> FitResult:
    """Gap control: even out local WPM by lengthening pauses where the surrounding window runs
    fast and shortening them where it runs slow, then refit to the fixed silence total.

    ``clip_s[i]`` and ``words[i]`` describe utterance i; ``pauses[i]`` follows utterance i."""
    fit = fit_pauses(pauses, silence_total_s, cfg)
    if len(pauses) == 0:
        return fit
    clip = np.asarray(clip_s, dtype=np.float64)
    w = np.asarray(words, dtype=np.float64)
    for _ in range(iterations):
        p = fit.pauses
        starts = np.concatenate([[0.0], np.cumsum(clip[:-1] + p)])
        ends = starts + clip
        span = ends[-1]
        width = min(window_s, span)
        target = w.sum() / span * 60
        local = np.empty(len(p))
        for j in range(len(p)):
            t = ends[j] + p[j] / 2  # middle of pause j
            a = float(np.clip(t - width / 2, 0.0, span - width))
            overlap = np.clip(np.minimum(ends, a + width) - np.maximum(starts, a), 0, None)
            local[j] = (w * overlap / np.maximum(clip, 1e-9)).sum() / width * 60
        fit = fit_pauses(np.clip(p * local / target, cfg.min_s, cfg.max_s), silence_total_s, cfg)
    return fit


def explain_budget(words: float, target_wpm: float, pauses: np.ndarray) -> str:
    """Plain-English pause/speed tradeoff (spec §9: the UI explains this with live figures)."""
    total = words / target_wpm * 60
    silence = float(pauses.sum())
    speech = total - silence
    speech_wpm = words / speech * 60 if speech > 0 else float("inf")
    med = float(np.median(pauses)) if len(pauses) else 0.0
    return (
        f"{words:.0f} words at {target_wpm:.0f} WPM must take {total:.1f} s in total. "
        f"The {len(pauses)} pauses (typically {med * 1000:.0f} ms each) use {silence:.1f} s of "
        "that, "
        f"which leaves {speech:.1f} s for speech, so the voices actually speak at about "
        f"{speech_wpm:.0f} WPM. Longer pauses make the speech itself faster; shorter pauses "
        "make it slower."
    )
