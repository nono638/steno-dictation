"""Pace stage (spec §6): render a Script to a Take at a target WPM.

Speed is enforced by the pipeline, not trusted to the engine:
  1. Word-count each utterance; fix total time T = words / target WPM.
  2. Draw pauses (bounded, skewed short) -> silence budget -> speech budget per utterance.
  3. Pass 1 at each voice's starting speed (1.0, or predicted from the voice's calibrated
     natural WPM when the engine knows it), VAD-trim, measure each voice's rate.
  4. Coarse: re-synthesize each voice at the engine speed its measured rate calls for, via
     the engine's measured ``SpeedModel`` (Kokoro's is non-linear, see docs/findings).
     Renders are batched when the engine supports ``synthesize_many``.
  5. Fine: per-utterance time-stretch (<= +/-20%). Short utterances lean on their voice's
     average factor, since their own rate is too noisy to judge (findings: < 20 words).
  6. Voice loudness match, 8 ms fades, then pauses are rescaled to absorb the residual so the
     take lands on T.
"""

import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from steno_dictation.audio.vad import detect_speech
from steno_dictation.errors import UserError
from steno_dictation.pipeline import mix
from steno_dictation.pipeline.pauses import (
    PauseConfig,
    PauseKind,
    explain_budget,
    pause_kind,
    sample_pauses,
    smooth_pauses,
)
from steno_dictation.pipeline.script import Script
from steno_dictation.tts.base import SpeedModel, TTSProvider
from steno_dictation.wordcount import CountMethod, count_words

# Kokoro speech rate relative to speed 1.0, averaged over 4 voices x 3 passages
# (docs/findings/2026-10-19-kokoro-benchmark.md). Note the ~15% jump between 1.3 and 1.35.
KOKORO_SPEED_CURVE = ((0.8, 0.804), (0.9, 0.937), (1.0, 1.0), (1.1, 1.053), (1.2, 1.116),
                      (1.25, 1.153), (1.3, 1.190), (1.35, 1.381), (1.4, 1.429),
                      (1.5, 1.476))  # fmt: skip
PREFERRED_MAX_SPEED = 1.3  # above this WER rises (bench: ~3% -> 5-8%); used only when needed
KOKORO_JUMP = (1.3, 1.35)  # all voices: ~15% WPM step inside this interval
KOKORO_SPEED_MODEL = SpeedModel(KOKORO_SPEED_CURVE, PREFERRED_MAX_SPEED, KOKORO_JUMP)
COARSE_DEADBAND = 0.04  # skip re-synthesis when a voice is already within 4% of its budget
STRETCH_HEADROOM = 0.10  # stretch kept in reserve for per-utterance variation
SNAP_MARGIN = 0.02  # stretch left unused when snapping down out of the jump


@dataclass(frozen=True)
class PacingConfig:
    target_wpm: float
    method: CountMethod = CountMethod.SYLLABIC
    tolerance: float = 0.12  # spec §2: +/-12% acceptable
    pauses: PauseConfig = field(default_factory=PauseConfig)
    max_stretch: float = mix.MAX_STRETCH
    min_engine_speed: float | None = None  # None: the engine SpeedModel's range
    max_engine_speed: float | None = None  # e.g. 1.3 keeps Kokoro below its intelligibility knee
    reliable_words: float = 20.0  # utterances shorter than this lean on their voice's factor
    count_designations: bool = False  # spec §4 open question
    voice_lufs: float = -20.0
    take_lufs: float = -18.0
    lead_s: float = 0.5  # silence before/after (not counted in WPM)
    noise_dbfs: float | None = None
    seed: int = 0


@dataclass
class PlacedUtterance:
    index: int
    turn_index: int
    speaker: str
    voice: str
    text: str
    words: float
    engine_speed: float
    stretch: float  # time factor applied (>1 = faster)
    start_s: float  # position in the take audio
    end_s: float


@dataclass
class Take:
    audio: np.ndarray
    sample_rate: int
    script: Script
    config: PacingConfig
    utterances: list[PlacedUtterance]
    pause_kinds: list[PauseKind]
    pauses_s: list[float]
    words: float
    budget_text: str
    pauses_feasible: bool
    stretch_clamped: int  # utterances whose wanted stretch exceeded the limit
    high_speed_voices: list[str]  # voices pushed past the engine's preferred max speed
    engine: str = "kokoro"

    @property
    def span_s(self) -> float:
        """First word onset to last word offset, the interval WPM is measured over."""
        return self.utterances[-1].end_s - self.utterances[0].start_s

    @property
    def nominal_wpm(self) -> float:
        return self.words / self.span_s * 60


def speed_for_ratio(ratio: float, model: SpeedModel = KOKORO_SPEED_MODEL) -> float:
    """Engine speed expected to make speech ``ratio`` times faster than speed 1.0."""
    speeds, ratios = zip(*model.curve, strict=True)
    return float(np.interp(ratio, ratios, speeds))


def speed_ratio(speed: float, model: SpeedModel = KOKORO_SPEED_MODEL) -> float:
    """Inverse of speed_for_ratio: expected rate at ``speed`` relative to speed 1.0."""
    speeds, ratios = zip(*model.curve, strict=True)
    return float(np.interp(speed, speeds, ratios))


def coarse_speed(
    ratio: float, cfg: "PacingConfig", model: SpeedModel = KOKORO_SPEED_MODEL
) -> float:
    """Pick the engine speed for a voice that measured ``ratio`` x too slow at speed 1.0.

    Stays at or below ``model.preferred_max`` when stretch can cover the rest. Otherwise it
    goes only as far past it as needed, leaving STRETCH_HEADROOM for per-utterance correction.
    Never lands inside ``model.jump``, where the curve is unreliable."""
    usable_stretch = 1 + cfg.max_stretch - STRETCH_HEADROOM
    s = speed_for_ratio(ratio, model)
    if s > model.preferred_max:
        s = max(model.preferred_max, speed_for_ratio(ratio / usable_stretch, model))
    if model.jump:
        lo, hi = model.jump
        if lo < s < hi:
            # Prefer the lower edge: stretch costs less intelligibility than Kokoro above 1.3
            # (qa_testimony @225: speed 1.3 + ~15% stretch -> WER 3.1%; speed 1.35 -> 5.9%).
            fits = ratio / speed_ratio(lo, model) <= 1 + cfg.max_stretch - SNAP_MARGIN
            s = lo if fits else hi
    lo = model.min_speed if cfg.min_engine_speed is None else cfg.min_engine_speed
    hi = model.max_speed if cfg.max_engine_speed is None else cfg.max_engine_speed
    return float(np.clip(s, lo, hi))


def utterance_words(script: Script, cfg: PacingConfig) -> list[float]:
    out = []
    for u in script.utterances:
        w = count_words(u.text).words(cfg.method)
        if cfg.count_designations and u.first_in_turn:
            w += count_words(script.turns[u.turn_index].designation).words(cfg.method)
        out.append(max(w, 0.1))
    return out


PROGRESS_BATCH = 16  # lines per synthesis call when progress is reported
# Lines recorded again by themselves (2026-11-11). A voice engine now and then returns a line
# with no sound, or drops part of one; another sample (a new seed, when the engine has one)
# usually comes out whole. Without sound: up to SILENT_LINE_TRIES more samples, then the run
# stops (the key would have words the audio lacks). Cut short: a line of SHORT_LINE_MIN_WORDS or
# more that goes by SHORT_LINE_FACTOR times faster than its voice's median line (judged only
# when the voice has SHORT_LINE_MIN_LINES such lines) gets SHORT_LINE_TRIES more, and the sample
# nearest the voice's usual rate is kept. These choose between samples; they change no pacing.
SILENT_LINE_TRIES = 2
SHORT_LINE_TRIES = 1
SHORT_LINE_MIN_WORDS = 8.0
SHORT_LINE_MIN_LINES = 4
SHORT_LINE_FACTOR = 1.6
RETRY_SEED_STEP = 104729  # added to the engine's seed for each new sample of a line


def pace_take(
    script: Script,
    voices: dict[str, str],
    cfg: PacingConfig,
    tts: TTSProvider | None = None,
    log=print,
    progress=None,
    retry: bool = True,
) -> Take:
    """``progress(fraction)``, if given, is called as rendering advances (0..1), for front
    ends; synthesis then runs in batches of ``PROGRESS_BATCH`` lines. ``retry``: record a line
    again when it came back without sound or cut short (see ``SILENT_LINE_TRIES``)."""
    owns_tts = tts is None
    report = progress or (lambda f: None)
    if tts is None:
        from steno_dictation.tts.kokoro import KokoroProvider

        tts = KokoroProvider()
    model: SpeedModel = getattr(tts, "speed_model", KOKORO_SPEED_MODEL)
    rng = np.random.default_rng(abs(cfg.seed))  # (numpy takes none below 0)
    utts = script.utterances
    if not utts:
        raise UserError(
            "The script has no lines to read (no Q., A., or speaker lines). "
            "Check the script, then try again."
        )
    voice_of = [voices[u.speaker] for u in utts]

    # 1-2. time budget
    words = utterance_words(script, cfg)
    total_words = sum(words)
    total_s = total_words / cfg.target_wpm * 60
    kinds = [
        pause_kind(a.role, b.role, a.turn_index == b.turn_index)
        for a, b in zip(utts, utts[1:], strict=False)
    ]
    pauses0 = sample_pauses(kinds, cfg.pauses, rng)
    speech_budget = total_s - float(pauses0.sum())
    if speech_budget <= 0:
        raise UserError(
            f"{cfg.target_wpm:g} WPM is too fast for this script: the pauses between "
            "its lines alone would take longer than the whole recording. Choose a "
            "slower speed, or a script with longer lines."
        )
    budget = [speech_budget * w / total_words for w in words]
    speech_wpm = total_words / speech_budget * 60

    cache: dict[tuple[str, str, float], tuple[np.ndarray, int]] = {}

    def render_all(speed_of: dict[str, float], which: list[int], lo: float, hi: float) -> None:
        """Synthesize (and VAD-trim) utterances ``which`` at their voice's speed, batched;
        progress goes from ``lo`` to ``hi`` meanwhile."""
        todo = [i for i in which if (utts[i].text, voice_of[i], speed_of[voice_of[i]]) not in cache]
        reqs = [(utts[i].text, voice_of[i], speed_of[voice_of[i]]) for i in todo]
        step = PROGRESS_BATCH if progress else max(1, len(reqs))
        for k in range(0, len(reqs), step):
            chunk = reqs[k : k + step]
            if hasattr(tts, "synthesize_many"):
                results = tts.synthesize_many(chunk)
            else:
                results = [tts.synthesize(*r) for r in chunk]
            for r, syn in zip(chunk, results, strict=True):
                segs = syn.speech or detect_speech(syn.audio, syn.sample_rate)
                cache[r] = (mix.trim(syn.audio, syn.sample_rate, segs), syn.sample_rate)
            report(lo + (hi - lo) * min(1.0, (k + len(chunk)) / len(reqs)))

    def clip(i: int, speed_of: dict[str, float]) -> tuple[np.ndarray, int]:
        return cache[(utts[i].text, voice_of[i], speed_of[voice_of[i]])]

    def key(i: int, speed_of: dict[str, float]) -> tuple[str, str, float]:
        return (utts[i].text, voice_of[i], speed_of[voice_of[i]])

    def render_again(which: list[int], speed_of: dict[str, float], attempt: int, at: float):
        """New samples of lines ``which``, by themselves and with another seed if the engine
        has one."""
        for i in which:
            cache.pop(key(i, speed_of), None)
        once = list({key(i, speed_of): i for i in which}.values())  # the same line once
        seed = getattr(tts, "seed", None)
        seeded = isinstance(seed, int) and not isinstance(seed, bool)
        if seeded:
            tts.seed = seed + RETRY_SEED_STEP * attempt
        try:
            render_all(speed_of, once, at, at)
        finally:
            if seeded:
                tts.seed = seed

    def silent(speed_of: dict[str, float]) -> list[int]:
        """Lines with words that came back without sound ("A. --" has nothing to say)."""
        return [
            i
            for i, u in enumerate(utts)
            if mix.is_silent(clip(i, speed_of)[0]) and any(c.isalnum() for c in u.text)
        ]

    def check_sound(speed_of: dict[str, float], at: float) -> None:
        """A line with nothing to say ("A. --") may come back empty; one with words may not:
        the recording would miss words that are in the answer key (2026-11-11). Such a line is
        recorded again first; if it stays silent, the run stops and says which line."""
        for attempt in range(1, SILENT_LINE_TRIES + 1 if retry else 1):
            quiet = silent(speed_of)
            if not quiet:
                return
            log(f"pace: {len(quiet)} line(s) came back without sound; recording them again "
                f"(try {attempt + 1} of {SILENT_LINE_TRIES + 1})")  # fmt: skip
            render_again(quiet, speed_of, attempt, at)
        for i in silent(speed_of)[:1]:
            u = utts[i]
            turns = script.turns[: u.turn_index + 1]
            line = sum(1 + bool(t.preamble) for t in turns)  # as in the answer key
            raise UserError(
                f"The voice made no sound for line {line} of the script "
                f"({script.turns[u.turn_index].designation or 'narration'})"
                + (", even after trying again" if retry else "")
                + ", so the recording would leave out words that are in the answer key. "
                "Change that line a little or choose another voice, then try again."
            )

    def fix_short(speed_of: dict[str, float], at: float) -> None:
        """Record again any line that went by far faster than its voice's other lines: part of
        it is probably missing. Whichever sample is nearest the voice's usual rate is kept."""
        for attempt in range(1, SHORT_LINE_TRIES + 1):
            rate: dict[int, float] = {}
            typical: dict[str, float] = {}
            for v in speed_of:
                idx = [i for i, vi in enumerate(voice_of) if vi == v and len(clip(i, speed_of)[0])
                       and words[i] >= SHORT_LINE_MIN_WORDS]  # fmt: skip
                if len(idx) >= SHORT_LINE_MIN_LINES:
                    for i in idx:
                        audio, hz = clip(i, speed_of)
                        rate[i] = words[i] / (len(audio) / hz)
                    typical[v] = float(np.median([rate[i] for i in idx]))
            short = [i for i, r in rate.items() if r > SHORT_LINE_FACTOR * typical[voice_of[i]]]
            if not short:
                return
            log(f"pace: {len(short)} line(s) sound cut short; recording them again")
            old = {key(i, speed_of): cache[key(i, speed_of)] for i in short}
            render_again(short, speed_of, attempt, at)
            for i in short:
                k, usual = key(i, speed_of), typical[voice_of[i]]

                def off(c, n=words[i], usual=usual) -> float:  # from the usual rate, either way
                    return abs(math.log(n / (len(c[0]) / c[1]) / usual)) if len(c[0]) else math.inf

                if off(old[k]) <= off(cache[k]):
                    cache[k] = old[k]

    # 3. pass 1: speed 1.0, or the speed a calibrated natural rate predicts
    log(f"pace: {len(utts)} utterances, {total_words:.0f} words, target {cfg.target_wpm:g} WPM")
    natural = getattr(tts, "natural_wpm", lambda v: None)
    speed_of: dict[str, float] = {}
    for v in dict.fromkeys(voice_of):
        nat = natural(v)
        speed_of[v] = round(coarse_speed(speech_wpm / nat, cfg, model), 3) if nat else 1.0
    render_all(speed_of, list(range(len(utts))), 0.0, 0.55)
    check_sound(speed_of, 0.55)

    # 4. coarse speed per voice. Utterances are weighted by reliability: short ones carry fixed
    # onset/offset time that would otherwise drag the whole voice faster (findings: < 20 words).
    reliability = [min(1.0, w / cfg.reliable_words) for w in words]

    def voice_ratio(v: str, speeds: dict[str, float]) -> float:
        """How many times too slow voice ``v`` is at its current speed (lines without sound,
        like "A. --", say nothing about it)."""
        idx = [i for i, vi in enumerate(voice_of) if vi == v and len(clip(i, speeds)[0])]
        if not idx:
            return 1.0
        have = sum(reliability[i] * len(clip(i, speeds)[0]) / clip(i, speeds)[1] for i in idx)
        return have / sum(reliability[i] * budget[i] for i in idx)

    new_speed = dict(speed_of)
    for v, s in speed_of.items():
        ratio = voice_ratio(v, speed_of)
        if abs(ratio - 1) > COARSE_DEADBAND:
            # rate needed relative to speed 1.0 = (too slow at s) x (rate at s)
            new_speed[v] = round(coarse_speed(ratio * speed_ratio(s, model), cfg, model), 3)
            if new_speed[v] != s:
                log(f"pace: {v} at speed {s:g} is {ratio:.3f}x slow -> speed {new_speed[v]:g}")
    speed_of = new_speed
    render_all(speed_of, list(range(len(utts))), 0.55, 0.92)
    check_sound(speed_of, 0.92)
    if retry:
        fix_short(speed_of, 0.92)
    if owns_tts and hasattr(tts, "unload"):
        tts.unload()
    clips = [clip(i, speed_of) for i in range(len(utts))]
    sr = clips[0][1]

    # 5. fine stretch, blending short utterances toward their voice's factor
    voice_factor = {v: voice_ratio(v, speed_of) for v in speed_of}
    stretched, factors, clamped = [], [], 0
    for i, (audio, _) in enumerate(clips):
        if not len(audio):  # nothing to say ("A. --"): nothing to stretch
            factors.append(1.0)
            stretched.append(audio)
            continue
        own = len(audio) / sr / budget[i]
        alpha = reliability[i]
        wanted = math.exp((1 - alpha) * math.log(voice_factor[voice_of[i]]) + alpha * math.log(own))
        f = mix.clamp_stretch(wanted, cfg.max_stretch)
        clamped += abs(f - wanted) > 1e-9
        factors.append(f)
        stretched.append(mix.time_stretch(audio, sr, f))

    # 6. loudness per voice, fades, pause fit, assembly
    by_voice: dict[str, list[int]] = defaultdict(list)
    for i, v in enumerate(voice_of):
        by_voice[v].append(i)
    for idx in by_voice.values():
        g = mix.loudness_gain([stretched[i] for i in idx], sr, cfg.voice_lufs)
        for i in idx:
            stretched[i] = mix.fade(stretched[i] * g, sr)
    clip_s = [len(c) / sr for c in stretched]
    fit = smooth_pauses(clip_s, words, pauses0, total_s - sum(clip_s), cfg.pauses)
    audio = mix.assemble(stretched, list(fit.pauses), sr, cfg.lead_s)
    audio = mix.normalize_take(audio, sr, cfg.take_lufs)
    report(1.0)
    if cfg.noise_dbfs is not None:
        audio = mix.add_noise(audio, cfg.noise_dbfs, rng)

    placed, t = [], cfg.lead_s
    for i, u in enumerate(utts):
        dur = len(stretched[i]) / sr
        placed.append(
            PlacedUtterance(
                index=i,
                turn_index=u.turn_index,
                speaker=u.speaker,
                voice=voice_of[i],
                text=u.text,
                words=words[i],
                engine_speed=speed_of[voice_of[i]],
                stretch=round(factors[i], 4),
                start_s=t,
                end_s=t + dur,
            )
        )
        t += dur + (int(round(fit.pauses[i] * sr)) / sr if i < len(fit.pauses) else 0.0)

    return Take(
        audio=audio,
        sample_rate=sr,
        script=script,
        config=cfg,
        utterances=placed,
        pause_kinds=kinds,
        pauses_s=[float(p) for p in fit.pauses],
        words=total_words,
        budget_text=explain_budget(total_words, cfg.target_wpm, pauses0),
        pauses_feasible=fit.feasible,
        stretch_clamped=int(clamped),
        high_speed_voices=sorted(v for v, s in speed_of.items() if s > model.preferred_max),
        engine=getattr(tts, "name", "kokoro"),
    )
