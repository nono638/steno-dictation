"""Probe: does OmniVoice drop words when its duration estimate is too short (spellings,
numbers)? python probe_drops.py VOICELIB OUT_DIR -> OUT_DIR/drop_<case>.wav"""

import json
import sys
from pathlib import Path

import soundfile as sf
import torch
from omnivoice import OmniVoice

LINES = {
    "spelled": "My name is Dolores Ann Whitfield, W-H-I-T-F-I-E-L-D.",
    "spelled_words": "My name is Dolores Ann Whitfield, W, H, I, T, F, I, E, L, D.",
    "address": "I live at 418 Maple Ridge Road in Saratoga Springs, New York.",
    "address_words": "I live at four eighteen Maple Ridge Road in Saratoga Springs, New York.",
}


def main(voicelib: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    model = OmniVoice.from_pretrained("k2-fsa/OmniVoice", device_map="cuda:0",
                                      dtype=torch.float16)  # fmt: skip
    meta = json.loads((voicelib / "witness" / "voice.json").read_text(encoding="utf-8"))
    prompt = model.create_voice_clone_prompt(
        ref_audio=str(voicelib / "witness" / meta["file"]), ref_text=meta["ref_text"]
    )
    for mode in ("batch", "single"):
        names = list(LINES)
        if mode == "batch":
            torch.manual_seed(0)
            wavs = model.generate(text=[LINES[n] for n in names], language="English",
                                  voice_clone_prompt=[prompt] * len(names))  # fmt: skip
        else:
            wavs = []
            for n in names:
                torch.manual_seed(0)
                wavs += model.generate(text=LINES[n], language="English",
                                       voice_clone_prompt=prompt)  # fmt: skip
        for n, w in zip(names, wavs, strict=True):
            sf.write(out / f"drop_{mode}_{n}.wav", w, model.sampling_rate)
            print(f"{mode} {n}: {len(w) / model.sampling_rate:.2f}s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
