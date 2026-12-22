"""Assemble engine bake-off clips (run in the main env) and measure them.

  python engines/assemble_bakeoff.py OUT_DIR [--speech-wpm 251]

For every OUT_DIR/<engine>/<lines>/NNN.wav set (plus Kokoro rendered here for reference):
  <engine>_<lines>_natural.wav  trimmed lines, 0.3 s gaps, loudness-matched
  <engine>_<lines>_225wpm.wav   each line time-stretched to the speech-only rate a 225 WPM
                                take needs (~251 WPM), unclamped, so engines are judged at speed
and a summary table: natural speech-only WPM, stretch needed, WER at natural and at speed.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

import steno_dictation  # noqa: F401  (project-local caches, CUDA DLLs)
from steno_dictation.asr.whisper import WhisperASR
from steno_dictation.audio.vad import detect_speech
from steno_dictation.pipeline.mix import fade, normalize_take, time_stretch, trim
from steno_dictation.textnorm import word_errors
from steno_dictation.wordcount.count import count_words

SR = 24000
GAP_S = 0.3
KOKORO_CAST = {
    "Q": "am_michael",
    "MR. HARRIS": "am_michael",
    "A": "af_heart",
    "THE COURT": "bm_george",
    "MS. OKAFOR": "bf_emma",
}


def load_lines(out: Path) -> dict[str, list[dict]]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*_lines.json")}


def render_kokoro(out: Path, all_lines: dict[str, list[dict]]) -> None:
    from steno_dictation.tts.kokoro import KokoroProvider

    tts = KokoroProvider()
    for stem, lines in all_lines.items():
        dest = out / "kokoro" / stem
        dest.mkdir(parents=True, exist_ok=True)
        for i, line in enumerate(lines):
            r = tts.synthesize(line["text"], KOKORO_CAST.get(line["speaker"], "af_heart"), 1.0)
            sf.write(dest / f"{i:03d}.wav", r.audio, r.sample_rate)
    tts.unload()


def read_clip(path: Path) -> np.ndarray:
    audio, sr = sf.read(path, dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != SR:
        audio = soxr.resample(audio, sr, SR).astype(np.float32)
    return fade(trim(audio, SR, detect_speech(audio, SR)), SR)


def join(clips: list[np.ndarray]) -> np.ndarray:
    gap = np.zeros(int(GAP_S * SR), np.float32)
    parts = []
    for c in clips:
        parts += [c, gap]
    return normalize_take(np.concatenate(parts[:-1]), SR, -18.0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--speech-wpm", type=float, default=251.0)
    args = ap.parse_args()
    out: Path = args.out
    all_lines = load_lines(out)
    if not (out / "kokoro").exists():
        render_kokoro(out, all_lines)

    asr = WhisperASR()
    rows = []
    for engine_dir in sorted(
        p for p in out.iterdir() if p.is_dir() and not p.name.startswith("voices")
    ):
        for stem, lines in all_lines.items():
            src = engine_dir / stem
            if len(list(src.glob("*.wav"))) < len(lines):  # missing or still rendering
                continue
            clips = [read_clip(src / f"{i:03d}.wav") for i in range(len(lines))]
            words = [count_words(line["text"]).syllabic_words for line in lines]
            speech_s = sum(len(c) for c in clips) / SR
            natural_wpm = sum(words) / speech_s * 60
            factor = args.speech_wpm / natural_wpm
            fast = [time_stretch(c, SR, factor) for c in clips]
            ref = " ".join(line["text"] for line in lines)
            row = {
                "engine": engine_dir.name,
                "lines": stem,
                "natural_wpm": natural_wpm,
                "stretch": factor,
            }
            for label, cs in (("natural", clips), ("225wpm", fast)):
                audio = join(cs)
                sf.write(out / f"{engine_dir.name}_{stem}_{label}.wav", audio, SR)
                errs, n = word_errors(ref, asr.transcribe(audio, SR))
                row[f"wer_{label}"] = errs / n
            rows.append(row)
            print(row)

    md = [
        "| engine | lines | natural speech WPM | stretch to 251 | WER natural | WER at speed |",
        "|---|---|---|---|---|---|",
    ]
    md += [
        f"| {r['engine']} | {r['lines']} | {r['natural_wpm']:.0f} | {r['stretch']:.2f}× | "
        f"{r['wer_natural']:.1%} | {r['wer_225wpm']:.1%} |"
        for r in rows
    ]
    (out / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
