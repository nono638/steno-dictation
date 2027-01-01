"""pace_take with a fake cloning engine: batched synthesis, natural-WPM start, engine limits."""

import numpy as np
import pytest

from steno_dictation.audio.vad import SpeechSegments
from steno_dictation.pipeline import pacing
from steno_dictation.pipeline.pacing import PacingConfig, coarse_speed, pace_take, speed_ratio
from steno_dictation.pipeline.script import parse_script
from steno_dictation.pipeline.validate import timeline_windows
from steno_dictation.tts.base import SynthesisResult
from steno_dictation.tts.clone import QWEN_SPEED_MODEL
from steno_dictation.wordcount import count_words

SR = 8000


class FakeClone:
    """Speaks at ``true_wpm`` x curve(speed), but reports ``claimed_wpm`` as natural pace.
    ``true_wpm`` and ``level`` (noise amplitude) may differ by voice (dicts); ``drag`` makes
    given lines that many times slower than their voice."""

    name = "fake"
    speed_model = QWEN_SPEED_MODEL

    def __init__(self, true_wpm=190.0, claimed_wpm=190.0, drag=None, level=None):
        self.true_wpm, self.claimed_wpm = true_wpm, claimed_wpm
        self.drag, self.level = drag or {}, level or {}
        self.batches: list[int] = []
        self.speeds: list[list[float]] = []  # the speeds asked for, per batch

    def natural_wpm(self, voice):
        return self.claimed_wpm

    def synthesize_many(self, reqs):
        self.batches.append(len(reqs))
        self.speeds.append([speed for _, _, speed in reqs])
        out = []
        for text, voice, speed in reqs:
            true = self.true_wpm[voice] if isinstance(self.true_wpm, dict) else self.true_wpm
            wpm = true * speed_ratio(speed, QWEN_SPEED_MODEL) / self.drag.get(text, 1.0)
            secs = count_words(text).syllabic_words / wpm * 60
            rng = np.random.default_rng(len(text))
            noise = self.level.get(voice, 0.1) * rng.standard_normal(int(secs * SR))
            out.append(SynthesisResult(noise.astype(np.float32), SR))
        return out

    def synthesize(self, text, voice, speed=1.0):
        return self.synthesize_many([(text, voice, speed)])[0]


@pytest.fixture(autouse=True)
def whole_clip_is_speech(monkeypatch):
    monkeypatch.setattr(
        pacing, "detect_speech", lambda a, sr: SpeechSegments([(0.0, len(a) / sr)], len(a) / sr)
    )


SCRIPT = parse_script(
    "\n".join(
        f"Q. Where were you on the evening of March {i}th, and who was with you at the time?\n"
        f"A. I was at my sister's apartment on Elm Street with her two kids until about nine."
        for i in range(4, 24)
    )
)
VOICES = {"Q": "prosecutor", "A": "witness"}


def test_accurate_natural_wpm_needs_one_coarse_pass():
    tts = FakeClone()
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None)
    assert tts.batches == [len(SCRIPT.utterances)]  # pass 1 batched, no pass 2
    assert take.nominal_wpm == pytest.approx(225, rel=0.01)
    assert timeline_windows(take).passed
    assert take.engine == "fake" and take.utterances[0].engine_speed > 1.2
    assert all(u.stretch == pytest.approx(1.0, abs=1e-3) for u in take.utterances)  # none needed


def test_wrong_natural_wpm_is_corrected_in_pass_two():
    tts = FakeClone(true_wpm=160.0, claimed_wpm=200.0)
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None)
    assert len(tts.batches) == 2
    assert timeline_windows(take).passed


def test_engine_limits_come_from_the_speed_model():
    cfg = PacingConfig(target_wpm=200)
    assert coarse_speed(5.0, cfg, QWEN_SPEED_MODEL) == QWEN_SPEED_MODEL.max_speed == 1.8
    assert coarse_speed(5.0, PacingConfig(target_wpm=200, max_engine_speed=1.4),
                        QWEN_SPEED_MODEL) == 1.4  # fmt: skip


# --- clone providers: what they send their engine worker --------------------------------------


@pytest.fixture
def worker(tmp_path, monkeypatch):
    """Clone providers with a stand-in worker that writes a clip per item; returns its calls."""
    import soundfile as sf

    from steno_dictation.tts import clone

    calls = []

    class FakeWorker:
        def __init__(self, engine):
            self.engine, self.closed = engine, False

        def call(self, op, **kw):
            calls.append((self.engine, op, kw))
            for k, it in enumerate(kw.get("items", [])):
                if op == "synth":
                    sf.write(it["out"], np.full(100 * (k + 1), 0.1, np.float32), 24000)
            return {}

        def close(self):
            self.closed = True

    monkeypatch.setattr(clone, "EngineWorker", FakeWorker)
    monkeypatch.setattr("steno_dictation.service.system.free_vram_gb", lambda: None)
    _ram(monkeypatch, 64.0)  # not this computer's, which may be low while other tests run
    monkeypatch.setattr(clone, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(clone, "reference_audio", lambda v, speed: f"{v.id}@{speed:g}.wav")
    return calls


def test_clone_lines_go_to_the_worker_in_one_batch_with_compressed_references(worker, tmp_path):
    from steno_dictation.tts.clone import Qwen3TTSProvider
    from steno_dictation.voicelib import get_voice

    tts = Qwen3TTSProvider(seed=7, batch=4)
    out = tts.synthesize_many([("Where were you?", "prosecutor", 1.3), ("Home.", "witness", 1.0)])
    assert [len(r.audio) for r in out] == [100, 200] and out[0].sample_rate == 24000
    ((engine, op, kw),) = worker
    assert engine == "qwen3tts" and op == "synth" and kw["seed"] == 7 and kw["batch"] == 4
    assert [it["ref_audio"] for it in kw["items"]] == ["prosecutor@1.3.wav", "witness@1.wav"]
    assert kw["items"][1]["ref_text"] == get_voice("witness").ref_text  # ICL needs the transcript
    assert list(tmp_path.glob("tmp/*")) == []  # the worker's clips are cleaned up


def test_clone_voices_are_the_library_voices(worker):
    from steno_dictation.tts.clone import Qwen3TTSProvider
    from steno_dictation.voicelib import library

    assert {(v.id, v.gender) for v in Qwen3TTSProvider().voices()} == {
        (v.id, v.gender) for v in library().values()}  # fmt: skip


def test_clone_single_lines_and_empty_batches(worker):
    from steno_dictation.tts.clone import Qwen3TTSProvider

    tts = Qwen3TTSProvider()
    assert tts.synthesize_many([]) == [] and worker == []  # nothing to say: no engine call
    assert len(tts.synthesize("Yes.", "judge").audio) == 100
    assert len(worker) == 1


def test_unloading_a_clone_provider_closes_its_worker(worker):
    from steno_dictation.tts.clone import Qwen3TTSProvider

    tts = Qwen3TTSProvider()
    tts.synthesize("Yes.", "judge")
    tts.unload()
    assert tts._worker.closed


def test_clone_temp_clips_are_removed_when_the_worker_fails(worker, tmp_path, monkeypatch):
    from steno_dictation.tts.clone import ChatterboxProvider
    from steno_dictation.tts.worker import WorkerError

    tts = ChatterboxProvider()

    def broken(op, **kw):
        raise WorkerError("chatterbox worker: CUDA out of memory")

    monkeypatch.setattr(tts._worker, "call", broken)
    with pytest.raises(WorkerError):
        tts.synthesize("Hello.", "judge")
    assert list(tmp_path.glob("tmp/*")) == []


@pytest.mark.parametrize(
    "free_gb, size",
    [(None, 8), (24.0, 8), (10.8, 8), (10.79, 6), (8.8, 6), (8.79, 4), (6.8, 4), (6.79, 2),
     (5.7, 2), (5.69, 1), (2.0, 1)],
)  # fmt: skip
def test_lines_at_a_time_come_from_the_measured_table(free_gb, size):
    from steno_dictation.tts.clone import qwen_batch

    assert qwen_batch(free_gb) == size


def test_qwen_reads_the_free_memory_once_per_start_and_never_asks_for_more(worker, monkeypatch):
    from steno_dictation.tts.clone import Qwen3TTSProvider

    reads = []

    def free(gb):
        def read():
            reads.append(gb)
            return gb

        return read

    monkeypatch.setattr("steno_dictation.service.system.free_vram_gb", free(7.0))
    tts = Qwen3TTSProvider()  # asks for 8; a 7 GB card fits 4
    tts.synthesize("One.", "judge")
    tts.synthesize("Two.", "judge")
    assert [kw["batch"] for _, _, kw in worker] == [4, 4] and reads == [7.0]  # the model's loaded

    monkeypatch.setattr("steno_dictation.service.system.free_vram_gb", free(24.0))
    tts.unload()
    tts.synthesize("Three.", "judge")
    assert worker[-1][2]["batch"] == 8 and reads == [7.0, 24.0]  # a new start reads the card again

    small = Qwen3TTSProvider(batch=2)  # never more than was asked for
    small.synthesize("Four.", "judge")
    assert worker[-1][2]["batch"] == 2


def test_the_log_says_how_many_lines_fit_and_any_retry(worker, monkeypatch, caplog):
    import logging

    from steno_dictation.tts import clone

    monkeypatch.setattr("steno_dictation.service.system.free_vram_gb", lambda: 7.0)
    tts = clone.Qwen3TTSProvider()
    with caplog.at_level(logging.INFO, logger="steno.engine"):
        tts.synthesize("One.", "judge")
    assert "qwen3tts: 7.0 GB of graphics memory free, so up to 4 line(s) at a time" in caplog.text
    assert "ran out" not in caplog.text

    monkeypatch.setattr(tts._worker, "call", lambda op, **kw: {"batch": 2}, raising=False)
    monkeypatch.setattr(clone.sf, "read", lambda *a, **k: (np.zeros(10, np.float32), 24000))
    with caplog.at_level(logging.INFO, logger="steno.engine"):
        tts.synthesize("Two.", "judge")
    assert "qwen3tts: ran out of memory; retried at 2 line(s) at a time" in caplog.text


def _ram(monkeypatch, gb: float) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr("psutil.virtual_memory", lambda: SimpleNamespace(available=gb * 1024**3))


@pytest.mark.parametrize("ram_gb, size", [(64.0, 8), (21.6, 8), (14.0, 4), (8.0, 1)])
def test_without_a_card_lines_at_a_time_come_from_the_computers_free_memory(
    worker, monkeypatch, ram_gb, size
):
    from steno_dictation.tts.clone import Qwen3TTSProvider

    _ram(monkeypatch, ram_gb)  # the fixture: no reading of a graphics card
    Qwen3TTSProvider().synthesize("One.", "judge")
    assert worker[-1][2]["batch"] == size


def test_the_log_says_which_memory_was_read(worker, monkeypatch, caplog):
    import logging

    from steno_dictation.tts.clone import Qwen3TTSProvider

    _ram(monkeypatch, 64.0)
    with caplog.at_level(logging.INFO, logger="steno.engine"):
        Qwen3TTSProvider().synthesize("One.", "judge")
    assert "64.0 GB of computer memory free, so up to 8 line(s) at a time" in caplog.text


def test_chatterbox_variants_and_natural_pace_by_engine_name(worker):
    from steno_dictation.tts.clone import (
        ChatterboxProvider,
        ChatterboxTurboProvider,
        Qwen3TTSProvider,
    )
    from steno_dictation.voicelib import get_voice

    ChatterboxProvider().synthesize("Hi.", "judge")
    turbo = ChatterboxTurboProvider()
    turbo.synthesize("Hi.", "judge")
    assert [kw["variant"] for _, _, kw in worker] == ["original", "turbo"]
    assert turbo.name == "chatterbox-turbo" and turbo.engine == "chatterbox"
    assert turbo.natural_wpm("witness") == get_voice("witness").natural_wpm.get("chatterbox-turbo")
    assert Qwen3TTSProvider().natural_wpm("witness") == get_voice("witness").natural_wpm["qwen3tts"]


def test_each_engine_name_gets_its_own_provider(worker):
    from steno_dictation.tts import clone, get_provider
    from steno_dictation.tts.kokoro import KokoroProvider

    assert type(get_provider("kokoro")) is KokoroProvider
    made = {name: get_provider(name, seed=5) for name in
            ("qwen3tts", "chatterbox", "chatterbox-turbo", "omnivoice")}  # fmt: skip
    assert [type(p) for p in made.values()] == [
        clone.Qwen3TTSProvider, clone.ChatterboxProvider, clone.ChatterboxTurboProvider,
        clone.OmniVoiceProvider]  # fmt: skip
    assert all(p.seed == 5 for p in made.values())
    assert type(get_provider()) is clone.Qwen3TTSProvider
    with pytest.raises(ValueError, match="unknown engine 'xtts'"):
        get_provider("xtts")


def test_omnivoice_keeps_the_reference_and_sets_each_lines_duration(worker):
    from steno_dictation.tts.clone import OmniVoiceProvider, omnivoice_duration

    text = "My name is Dolores Whitfield, W-H-I-T-F-I-E-L-D."
    OmniVoiceProvider(num_step=16).synthesize_many([(text, "witness", 1.25), ("Yes.", "judge", 1)])
    ((_, _, kw),) = worker
    assert [it["ref_audio"] for it in kw["items"]] == ["witness@1.wav", "judge@1.wav"]
    assert kw["items"][0]["duration"] == round(omnivoice_duration(text) / 1.25, 2)
    assert kw["num_step"] == 16


def test_omnivoice_duration_is_never_too_short_to_say_anything():
    from steno_dictation.tts.clone import omnivoice_duration

    assert omnivoice_duration("Yes.") == 0.6


def test_omnivoice_duration_grows_with_syllables_and_adds_a_gap_per_spelled_letter():
    from steno_dictation.tts.clone import (
        OMNI_SECONDS_PER_SPELLED_LETTER,
        OMNI_SYLLABLES_PER_S,
        omnivoice_duration,
    )

    line = "The witness went home after the hearing ended that night."
    assert omnivoice_duration(f"{line} {line}") == pytest.approx(2 * omnivoice_duration(line))
    plain, spelled = "My name is Whitfield.", "My name is Whitfield, W-H-I-T-F-I-E-L-D."
    extra = count_words(spelled).syllables - count_words(plain).syllables
    gaps = omnivoice_duration(spelled) - omnivoice_duration(plain) - extra / OMNI_SYLLABLES_PER_S
    assert gaps == pytest.approx(9 * OMNI_SECONDS_PER_SPELLED_LETTER)


# --- pace_take: limits, trimming, and options --------------------------------------------------


def test_stretch_is_capped_at_twenty_percent_and_shortfalls_are_reported():
    tts = FakeClone(true_wpm=110.0, claimed_wpm=110.0)  # far too slow, and the speed is pinned
    cfg = PacingConfig(target_wpm=225, min_engine_speed=1.0, max_engine_speed=1.0)
    take = pace_take(SCRIPT, VOICES, cfg, tts=tts, log=lambda s: None)
    assert all(u.engine_speed == 1.0 for u in take.utterances)
    assert max(u.stretch for u in take.utterances) == pytest.approx(1.2)
    assert all(0.8 - 1e-9 <= u.stretch <= 1.2 + 1e-9 for u in take.utterances)
    assert take.stretch_clamped == len(take.utterances)
    assert not take.pauses_feasible and all(p == cfg.pauses.min_s for p in take.pauses_s)
    assert take.nominal_wpm < 225 * 0.88  # the miss is visible, not hidden


def test_pace_is_measured_on_trimmed_speech(monkeypatch):
    """Engines pad lines with silence; the pacer measures (and places) only the speech."""
    pad = 0.5

    class Padded(FakeClone):
        def synthesize_many(self, reqs):
            out = super().synthesize_many(reqs)
            z = np.zeros(int(pad * SR), np.float32)
            return [SynthesisResult(np.concatenate([z, r.audio, z]), SR) for r in out]

    def vad(a, sr):
        loud = np.flatnonzero(np.abs(a) > 0)
        return SpeechSegments([(loud[0] / sr, (loud[-1] + 1) / sr)], len(a) / sr)

    monkeypatch.setattr(pacing, "detect_speech", vad)
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=Padded(),
                     log=lambda s: None)  # fmt: skip
    assert take.nominal_wpm == pytest.approx(225, rel=0.01)
    assert timeline_windows(take).passed
    u = take.utterances[0]
    head = take.audio[int(u.start_s * SR) : int((u.start_s + 0.1) * SR)]
    assert np.abs(head).max() > 0.05  # speech starts right away, not after the engine's pad
    assert take.pauses_feasible and max(take.pauses_s) <= take.config.pauses.max_s


def test_designations_count_only_when_asked():
    from steno_dictation.pipeline.pacing import utterance_words

    script = parse_script("Q. Where were you? Who saw you?\nA. Home.\n")
    plain = utterance_words(script, PacingConfig(target_wpm=200))
    counted = utterance_words(script, PacingConfig(target_wpm=200, count_designations=True))
    q = count_words(script.turns[0].designation).syllabic_words
    assert q > 0
    assert counted[0] == pytest.approx(plain[0] + q)  # first sentence of the turn
    assert counted[1] == plain[1]  # second sentence, same turn: no designation
    assert counted[2] > plain[2]


def test_one_word_lines_keep_their_count_and_wordless_ones_get_a_sliver():
    from steno_dictation.pipeline.pacing import utterance_words

    words = utterance_words(parse_script("Q. Yes?\nA. --\n"), PacingConfig(target_wpm=200))
    assert words == pytest.approx([1 / 1.4, 0.1])  # "--" still needs a little time


def test_pace_take_refuses_a_script_with_nothing_to_read():
    from steno_dictation.errors import UserError

    with pytest.raises(UserError, match="no lines to read"):
        pace_take(parse_script("# nothing to say\n"), {}, PacingConfig(target_wpm=200),
                  tts=FakeClone(), log=lambda s: None)  # fmt: skip


def test_pace_take_refuses_a_speed_the_pauses_leave_no_room_for():
    from steno_dictation.errors import UserError
    from steno_dictation.pipeline.pauses import PauseConfig

    cfg = PacingConfig(target_wpm=350, pauses=PauseConfig(min_s=0.9, max_s=1.0))
    with pytest.raises(UserError, match="350 WPM is too fast for this script"):
        pace_take(parse_script("Q. Yes?\nA. No.\n"), VOICES, cfg, tts=FakeClone(),
                  log=lambda s: None)  # fmt: skip


def test_engines_without_batching_are_called_line_by_line():
    inner = FakeClone()

    class OneAtATime:
        name, speed_model = "single", QWEN_SPEED_MODEL
        natural_wpm = inner.natural_wpm
        synthesize = inner.synthesize

    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=OneAtATime(),
                     log=lambda s: None)  # fmt: skip
    assert set(inner.batches) == {1} and len(inner.batches) == len(SCRIPT.utterances)
    assert take.nominal_wpm == pytest.approx(225, rel=0.01) and take.engine == "single"


def test_progress_is_reported_in_batches_and_ends_at_one():
    tts, seen = FakeClone(), []
    pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None,
              progress=seen.append)  # fmt: skip
    assert max(tts.batches) == pacing.PROGRESS_BATCH and len(tts.batches) > 1
    assert seen == sorted(seen) and seen[-1] == 1.0 and 0 < seen[0] < 0.55


def test_background_noise_is_seeded_and_at_the_requested_level():
    def render(**kw):
        cfg = PacingConfig(target_wpm=225, **kw)
        return pace_take(SCRIPT, VOICES, cfg, tts=FakeClone(), log=lambda s: None).audio

    quiet, a, b = render(), render(noise_dbfs=-40), render(noise_dbfs=-40)
    assert np.array_equal(a, b)
    lead = slice(0, int(0.4 * SR))  # the silence before the first word
    assert np.abs(quiet[lead]).max() == 0
    assert np.sqrt(np.mean(a[lead] ** 2)) == pytest.approx(10 ** (-40 / 20), rel=0.35)


def test_a_repeat_number_below_zero_records_too():
    """The writer takes one, so the run used to fail only after writing the scripts."""
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225, seed=-5, noise_dbfs=-60),
                     tts=FakeClone(), log=lambda s: None)  # fmt: skip
    assert take.nominal_wpm == pytest.approx(225, rel=1e-3)


# --- pace_take: how each stage reaches the target -----------------------------------------------


def test_take_spans_exactly_the_target_time():
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=FakeClone(),
                     log=lambda s: None)  # fmt: skip
    lead = take.config.lead_s
    assert take.span_s == pytest.approx(len(take.audio) / SR - 2 * lead, abs=1e-3)
    assert take.span_s == pytest.approx(take.words / 225 * 60, rel=1e-3)
    assert take.nominal_wpm == pytest.approx(225, rel=1e-3)


def test_each_voice_is_sped_up_by_its_own_measured_pace():
    """A slow and a fast voice get different engine speeds; the slow one past the preferred
    max is reported, and stretch is left only small corrections."""
    tts = FakeClone(true_wpm={"prosecutor": 140.0, "witness": 160.0}, claimed_wpm=190.0)
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None)
    speed = {u.voice: u.engine_speed for u in take.utterances}
    assert speed["prosecutor"] > QWEN_SPEED_MODEL.preferred_max
    assert speed["witness"] == QWEN_SPEED_MODEL.preferred_max  # stretch covers the rest
    assert take.high_speed_voices == ["prosecutor"]
    assert all(abs(u.stretch - 1) <= pacing.STRETCH_HEADROOM + 0.005 for u in take.utterances)
    assert take.stretch_clamped == 0
    assert timeline_windows(take).passed


def test_a_fast_voice_needs_no_stretch_beside_a_slow_one():
    """Its speed comes from its own lines alone, not from the slow voice's."""
    tts = FakeClone(true_wpm={"prosecutor": 140.0, "witness": 215.0}, claimed_wpm=190.0)
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None)
    assert take.high_speed_voices == ["prosecutor"]
    assert all(u.stretch == pytest.approx(1, abs=0.01) for u in take.utterances if u.speaker == "A")


def test_voices_are_matched_in_loudness():
    tts = FakeClone(level={"prosecutor": 0.3, "witness": 0.03})  # 20 dB apart
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None)

    def rms(speaker):
        parts = [take.audio[int(u.start_s * SR) : int(u.end_s * SR)]
                 for u in take.utterances if u.speaker == speaker]  # fmt: skip
        return float(np.sqrt(np.mean(np.concatenate(parts) ** 2)))

    assert 20 * np.log10(rms("Q") / rms("A")) == pytest.approx(0, abs=0.5)
    first = take.utterances[0]
    assert take.audio[int(first.start_s * SR)] == 0  # each line fades in


def test_a_voice_close_to_its_budget_is_not_recorded_again():
    tts = FakeClone(true_wpm=185.0, claimed_wpm=190.0)  # 3% slow: stretch takes care of it
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None)
    assert tts.batches == [len(SCRIPT.utterances)]
    assert all(u.stretch == pytest.approx(190 / 185, rel=0.01) for u in take.utterances)
    assert take.nominal_wpm == pytest.approx(225, rel=1e-3)


def test_an_engine_without_a_natural_pace_starts_at_speed_one():
    inner = FakeClone()

    class Uncalibrated:
        name, speed_model = "uncalibrated", QWEN_SPEED_MODEL
        synthesize_many = inner.synthesize_many

    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=Uncalibrated(),
                     log=lambda s: None)  # fmt: skip
    assert set(inner.speeds[0]) == {1.0} and len(inner.batches) == 2
    assert take.utterances[0].engine_speed > 1.2
    assert timeline_windows(take).passed


def test_progress_stays_in_order_when_a_second_pass_is_needed():
    tts, seen = FakeClone(true_wpm=160.0, claimed_wpm=200.0), []
    pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=tts, log=lambda s: None,
              progress=seen.append)  # fmt: skip
    assert len(tts.batches) > 3  # both passes, in batches
    assert seen == sorted(seen) and all(0 < f <= 1 for f in seen) and seen[-1] == 1.0
    assert any(0.55 < f < 1 for f in seen)


def test_the_callers_engine_stays_loaded_and_the_pacers_own_is_unloaded(monkeypatch):
    from steno_dictation.tts import kokoro

    class Unloadable(FakeClone):
        unloaded = 0

        def unload(self):
            type(self).unloaded += 1

    pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=Unloadable(), log=lambda s: None)
    assert Unloadable.unloaded == 0
    monkeypatch.setattr(kokoro, "KokoroProvider", Unloadable)
    take = pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), log=lambda s: None)
    assert Unloadable.unloaded == 1 and take.engine == "fake"


def test_pause_kinds_follow_turns_and_speakers():
    from steno_dictation.pipeline.pauses import PauseKind

    script = parse_script(
        "Q. Where were you that night? Were you at home?\n"
        "A. I was at home with my sister.\n"
        "THE COURT: Please speak up for the jury.\n"
        "Q. Who else was there?\n"
    )
    voices = {"Q": "prosecutor", "A": "witness", "THE COURT": "judge"}
    take = pace_take(script, voices, PacingConfig(target_wpm=180), tts=FakeClone(),
                     log=lambda s: None)  # fmt: skip
    assert take.pause_kinds == [
        PauseKind.WITHIN_TURN, PauseKind.Q_TO_A, PauseKind.BETWEEN_TURNS, PauseKind.BETWEEN_TURNS
    ]  # fmt: skip


LONG_A = (
    "A. I drove north on the interstate for about forty minutes, then took the exit near the "
    "old mill and followed the river road past the church and the school until I finally "
    "reached the farmhouse where my cousin lived with his wife and their three young children."
)
LONG_B = LONG_A.replace("north", "south").replace("cousin", "brother")


def test_short_lines_lean_on_their_voices_pace_and_long_lines_on_their_own():
    """Stretch per line: a line spoken at its voice's pace gets the voice's factor, whatever
    its length; a short line that came out slow still gets about the voice's factor (its own
    rate is too noisy to judge); a long line that came out fast is corrected on its own."""
    lines = []
    for i in range(6):
        lines += [f"Q. And what did you do after that, on the {i + 2}th of June?", "A. No.",
                  "Q. Tell the jury where you went.", LONG_A if i % 2 else LONG_B]  # fmt: skip
    script = parse_script("\n".join(lines))
    drag = {"No.": 1.5, LONG_B[3:]: 0.95}
    tts = FakeClone(true_wpm=225.0, claimed_wpm=225.0, drag=drag)
    cfg = PacingConfig(target_wpm=225, min_engine_speed=1.0, max_engine_speed=1.0)
    take = pace_take(script, VOICES, cfg, tts=tts, log=lambda s: None)
    assert take.stretch_clamped == 0
    by_text: dict[str, set[float]] = {}
    for u in take.utterances:
        by_text.setdefault(u.text, set()).add(u.stretch)
    q_factor = take.utterances[0].stretch
    assert 1.05 < q_factor < 1.18  # the speed is pinned, so stretch does the work
    assert all(len(s) == 1 for s in by_text.values())  # same line, same treatment
    for u in take.utterances:
        if u.speaker == "Q":
            assert u.stretch == pytest.approx(q_factor, rel=1e-3)  # long or short
    a_factor = by_text[LONG_A[3:]].pop()
    assert by_text["No."].pop() == pytest.approx(a_factor, rel=0.03)  # not its own 1.5x
    long_rates = [u.words / (u.end_s - u.start_s) for u in take.utterances if u.words > 40]
    assert max(long_rates) == pytest.approx(min(long_rates), rel=0.005)


def test_a_line_with_nothing_to_say_is_placed_silent():
    """2026-11-11 review: "A. --" (an answer cut off) came back from the engine with no audio,
    and the pace math failed with "math domain error"."""
    script = parse_script(SCRIPT.answer_key() + "Q. And then what happened next, exactly?\n"
                          "A. --\nQ. Please go on and tell the jury.\nA. I saw it.\n")  # fmt: skip
    take = pace_take(script, VOICES, PacingConfig(target_wpm=225), tts=FakeClone(),
                     log=lambda s: None)  # fmt: skip
    dash = next(u for u in take.utterances if u.text == "--")
    assert dash.end_s == dash.start_s and dash.stretch == 1.0
    assert take.nominal_wpm == pytest.approx(225, rel=0.03)


def test_a_speaker_whose_only_line_is_silent_doesnt_upset_the_others():
    """Its voice has nothing to measure: its speed stays where it started."""
    script = parse_script(SCRIPT.answer_key() + "THE COURT: --\n")
    voices = {**VOICES, "THE COURT": "judge"}
    take = pace_take(script, voices, PacingConfig(target_wpm=225), tts=FakeClone(),
                     log=lambda s: None)  # fmt: skip
    (court,) = [u for u in take.utterances if u.speaker == "THE COURT"]
    assert court.end_s == court.start_s
    assert take.nominal_wpm == pytest.approx(225, rel=0.01)


def test_a_line_with_words_but_no_audio_stops_with_a_plain_message():
    """Words in the answer key that aren't in the recording: never a recording."""
    from steno_dictation.errors import UserError

    muted = SCRIPT.utterances[1].text  # the first answer: line 2

    class Mute(FakeClone):
        def synthesize_many(self, reqs):
            out = super().synthesize_many(reqs)
            empty = SynthesisResult(np.zeros(0, np.float32), SR)
            return [empty if r[0] == muted else o for r, o in zip(reqs, out, strict=True)]

    with pytest.raises(UserError, match=r"no sound for line 2\b.*try again"):
        pace_take(SCRIPT, VOICES, PacingConfig(target_wpm=225), tts=Mute(), log=lambda s: None)
