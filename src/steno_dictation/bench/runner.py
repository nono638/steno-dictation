"""Benchmark harness (spec §7 Phase 1): speed accuracy, WER, VRAM, latency per voice x speed.

Runs models sequentially (spec §16): all TTS first, unload, then ASR over the saved takes.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from steno_dictation.audio.vad import detect_speech
from steno_dictation.bench.passages import load_passage
from steno_dictation.textnorm import word_errors
from steno_dictation.tts.kokoro import KokoroProvider
from steno_dictation.wordcount import WordCount, count_words

TAKE_GAP_S = 0.3  # silence between utterances in the saved listening WAVs only


@dataclass
class BenchConfig:
    voices: list[str]
    speeds: list[float]
    passages: list[str]
    out_dir: Path
    asr_model: str | None = "base.en"
    min_silence_ms: int = 100


@dataclass
class UtteranceRow:
    passage: str
    voice: str
    speed: float
    index: int
    text: str
    actual_words: int
    syllables: int
    audio_s: float
    trimmed_s: float
    speech_s: float
    synth_s: float
    offset_s: float  # start of this utterance inside the take WAV
    ref_words: int | None = None
    word_errors: int | None = None
    hypothesis: str = ""


@dataclass
class BenchResult:
    config: BenchConfig
    rows: list[UtteranceRow] = field(default_factory=list)
    vram_peak_gib: dict[str, float] = field(default_factory=dict)  # per voice, torch allocator
    asr_backend: str | None = None


def _take_path(out_dir: Path, passage: str, voice: str, speed: float) -> Path:
    return out_dir / "audio" / f"{passage}__{voice}__{speed:.2f}.wav"


def run_bench(cfg: BenchConfig, log=print) -> BenchResult:
    import torch

    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    (cfg.out_dir / "audio").mkdir(exist_ok=True)
    passages = [load_passage(p) for p in cfg.passages]
    counts: dict[str, WordCount] = {}
    for p in passages:
        for u in p.utterances:
            counts.setdefault(u, count_words(u))

    result = BenchResult(cfg)
    tts = KokoroProvider()
    for voice in cfg.voices:
        tts.synthesize("Warm up.", voice)  # loads model + voice; excluded from timings
        if torch.cuda.is_available():
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()
        for speed in cfg.speeds:
            for p in passages:
                log(f"tts  {voice} x{speed:.2f} {p.name}")
                pieces, offset = [], 0.0
                for i, text in enumerate(p.utterances):
                    t0 = time.perf_counter()
                    syn = tts.synthesize(text, voice, speed)
                    synth_s = time.perf_counter() - t0
                    segs = detect_speech(syn.audio, syn.sample_rate, cfg.min_silence_ms)
                    wc = counts[text]
                    result.rows.append(
                        UtteranceRow(
                            passage=p.name,
                            voice=voice,
                            speed=speed,
                            index=i,
                            text=text,
                            actual_words=wc.actual_words,
                            syllables=wc.syllables,
                            audio_s=segs.total_s,
                            trimmed_s=segs.trimmed_s,
                            speech_s=segs.speech_s,
                            synth_s=synth_s,
                            offset_s=offset,
                        )
                    )
                    gap = np.zeros(int(TAKE_GAP_S * syn.sample_rate), np.float32)
                    pieces += [syn.audio, gap]
                    offset += segs.total_s + TAKE_GAP_S
                take = np.concatenate(pieces)
                sf.write(_take_path(cfg.out_dir, p.name, voice, speed), take, tts.sample_rate)
        if torch.cuda.is_available():
            result.vram_peak_gib[voice] = torch.cuda.max_memory_allocated() / 2**30
    tts.unload()

    if cfg.asr_model:
        _run_asr(result, log)
    return result


def _run_asr(result: BenchResult, log) -> None:
    from steno_dictation.asr.whisper import WhisperASR

    cfg = result.config
    asr = WhisperASR(cfg.asr_model)
    takes: dict[Path, tuple[np.ndarray, int]] = {}
    for row in result.rows:
        path = _take_path(cfg.out_dir, row.passage, row.voice, row.speed)
        if path not in takes:
            log(f"asr  {path.stem}")
            takes = {path: sf.read(path, dtype="float32")}  # keep one take in memory
        audio, sr = takes[path]
        start = int(row.offset_s * sr)
        clip = audio[start : start + int(row.audio_s * sr)]
        row.hypothesis = asr.transcribe(clip, sr)
        row.word_errors, row.ref_words = word_errors(row.text, row.hypothesis)
    result.asr_backend = asr.backend
    asr.unload()
