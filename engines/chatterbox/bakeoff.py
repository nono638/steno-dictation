"""Chatterbox bake-off: render lines with the Qwen-designed reference voices (zero-shot clone).

  render LINES.json OUT_DIR [original|turbo]  -> OUT_DIR/chatterbox-<variant>/<stem>/NNN.wav

Reference clips come from engines/qwen3tts/bakeoff.py design (OUT_DIR/voices/*.wav).
Output carries Resemble's inaudible Perth watermark.
"""

import json
import sys
import time
from pathlib import Path

import soundfile as sf
import torch

CAST = {
    "Q": "prosecutor",
    "MR. HARRIS": "prosecutor",
    "A": "witness",
    "THE COURT": "judge",
    "MS. OKAFOR": "defense",
}


def load(variant: str):
    if variant == "turbo":
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        return ChatterboxTurboTTS.from_pretrained(device="cuda")
    from chatterbox.tts import ChatterboxTTS

    return ChatterboxTTS.from_pretrained(device="cuda")


def render(lines_path: Path, out: Path, variant: str) -> None:
    lines = json.loads(lines_path.read_text(encoding="utf-8"))
    dest = out / f"chatterbox-{variant}" / lines_path.stem
    dest.mkdir(parents=True, exist_ok=True)
    model = load(variant)
    t0 = time.perf_counter()
    total = 0.0
    current = None
    for i, line in enumerate(lines):
        voice = CAST.get(line["speaker"], "witness")
        if voice != current:
            model.prepare_conditionals(str(out / "voices" / f"{voice}.wav"))
            current = voice
        with torch.inference_mode():
            wav = model.generate(line["text"])
        audio = wav.squeeze(0).cpu().numpy()
        sf.write(dest / f"{i:03d}.wav", audio, model.sr)
        total += len(audio) / model.sr
    el = time.perf_counter() - t0
    print(f"rendered {len(lines)} lines, {total:.1f}s audio in {el:.1f}s (RTF {el / total:.2f})")


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[1] != "render":
        sys.exit(__doc__)
    render(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else "original")
