"""OmniVoice probe: accents (designed from its trained accent labels), cloning of the
library's courtroom voices, and native speed control.

python bakeoff.py VOICELIB QA_LINES_JSON OUT_DIR
  OUT_DIR/accents/<accent>_<m|f>.wav + accents_all.wav (each accent, then the next)
  OUT_DIR/clone_speed<s>.wav    the Q&A lines in the library's court voices at speed s
  OUT_DIR/summary.md            timings and words per minute per speed
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from omnivoice import OmniVoice

ACCENTS = [
    "american",
    "british",
    "australian",
    "canadian",
    "indian",
    "chinese",
    "korean",
    "japanese",
    "portuguese",
    "russian",
]  # fmt: skip  (the labels it was trained on)
TEXT = (
    "I was standing near the corner of Fifth and Main when I heard the first shot. "
    "I turned around and saw a man running toward the parking garage."
)
SPEEDS = [1.0, 1.25, 1.5]
ROLE_VOICE = {"Q": "prosecutor", "A": "witness"}


def _join(wavs: list[np.ndarray], sr: int, gap: float = 0.6) -> np.ndarray:
    silence = np.zeros(int(gap * sr), dtype=np.float32)
    return np.concatenate([x for w in wavs for x in (w.astype(np.float32), silence)])


def _trim(w: np.ndarray, sr: int, thresh: float = 0.01) -> np.ndarray:
    idx = np.flatnonzero(np.abs(w) > thresh)
    return w[idx[0] : idx[-1] + 1] if len(idx) else w


def main(voicelib: Path, lines_path: Path, out: Path) -> None:
    (out / "accents").mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    model = OmniVoice.from_pretrained("k2-fsa/OmniVoice", device_map="cuda:0",
                                      dtype=torch.float16)  # fmt: skip
    sr = model.sampling_rate
    report = [f"# OmniVoice probe\n\nload {time.perf_counter() - t0:.1f}s, {sr} Hz\n"]

    # 1. accents: one male and one female voice per trained accent label
    instructs, names = [], []
    for a in ACCENTS:
        for g, who in (("m", "male, middle-aged, low pitch"), ("f", "female, middle-aged")):
            instructs.append(f"{who}, {a} accent")
            names.append(f"{a}_{g}")
    t0 = time.perf_counter()
    torch.manual_seed(0)
    wavs = model.generate(text=[TEXT] * len(names), language="English", instruct=instructs)
    for n, w in zip(names, wavs, strict=True):
        sf.write(out / "accents" / f"{n}.wav", w, sr)
    sf.write(out / "accents_all.wav", _join(wavs, sr), sr)
    report.append(f"accents: {len(names)} clips in {time.perf_counter() - t0:.1f}s "
                  f"(order: {', '.join(names)})\n")  # fmt: skip

    # 2. cloning the library's court voices at native speeds
    lines = json.loads(lines_path.read_text(encoding="utf-8"))
    prompts = {}
    for v in set(ROLE_VOICE.values()):
        meta = json.loads((voicelib / v / "voice.json").read_text(encoding="utf-8"))
        prompts[v] = model.create_voice_clone_prompt(
            ref_audio=str(voicelib / v / meta["file"]), ref_text=meta["ref_text"]
        )
    words = sum(len(ln["text"].split()) for ln in lines)
    report += ["| speed | synth s | speech s (trimmed) | WPM (actual words, no pauses) |",
               "|---|---|---|---|"]  # fmt: skip
    for s in SPEEDS:
        t0 = time.perf_counter()
        torch.manual_seed(0)
        wavs = model.generate(
            text=[ln["text"] for ln in lines],
            language="English",
            voice_clone_prompt=[prompts[ROLE_VOICE.get(ln["role"], "witness")] for ln in lines],
            speed=s,
        )
        took = time.perf_counter() - t0
        speech = sum(len(_trim(w, sr)) for w in wavs) / sr
        sf.write(out / f"clone_speed{s:g}.wav", _join(wavs, sr, 0.25), sr)
        report.append(f"| {s:g} | {took:.1f} | {speech:.1f} | {words / speech * 60:.0f} |")
    (out / "summary.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
