"""Accent probe: design accented English voices from text, then check that cloning keeps them.

python accents.py OUT_DIR   -> OUT_DIR/accents/<accent>.wav (designed), <accent>_clone.wav
"""

import sys
import time
from pathlib import Path

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

BASE = "A man in his forties, a witness testifying in court. Clear, natural delivery."
BASE_F = "A woman in her forties, a witness testifying in court. Clear, natural delivery."
ACCENTS = {
    "british_rp": (BASE, "Speaks with a British Received Pronunciation accent."),
    "scottish": (BASE, "Speaks with a Scottish accent from Glasgow."),
    "irish": (BASE_F, "Speaks with an Irish accent from Dublin."),
    "australian": (BASE_F, "Speaks with an Australian accent."),
    "us_southern": (BASE, "Speaks with a Southern American accent from Texas."),
    "new_york": (BASE, "Speaks with a strong New York City accent from Brooklyn."),
    "indian": (BASE, "Speaks English with an Indian accent."),
    "nigerian": (BASE_F, "Speaks English with a Nigerian accent."),
    "jamaican": (BASE_F, "Speaks English with a Jamaican accent."),
    "spanish": (
        BASE_F,
        "A native Spanish speaker from Mexico, speaking English with a Mexican accent.",
    ),
    "chinese": (BASE, "A native Mandarin speaker, speaking English with a Chinese accent."),
    "russian": (BASE, "A native Russian speaker, speaking English with a Russian accent."),
}
REF_TEXT = (
    "I was standing near the corner of Fifth and Main when I heard the first shot. "
    "I turned around and saw a man running toward the parking garage."
)
CLONE_TEXT = "No, sir. I didn't see his face, but he was wearing a dark jacket and carrying a bag."
CLONE = ["us_southern", "indian", "scottish", "nigerian"]


def main(out: Path) -> None:
    dest = out / "accents"
    dest.mkdir(parents=True, exist_ok=True)
    kw = dict(device_map="cuda:0", dtype=torch.bfloat16)
    design = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", **kw)
    names = list(ACCENTS)
    t0 = time.perf_counter()
    wavs, sr = design.generate_voice_design(
        text=[REF_TEXT] * len(names),
        instruct=[f"{who} {accent}" for who, accent in ACCENTS.values()],
        language=["English"] * len(names),
    )
    for name, wav in zip(names, wavs, strict=True):
        sf.write(dest / f"{name}.wav", wav, sr)
    print(f"designed {len(names)} accents in {time.perf_counter() - t0:.1f}s")
    del design
    torch.cuda.empty_cache()

    base = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-Base", **kw)
    prompts = [
        base.create_voice_clone_prompt(ref_audio=str(dest / f"{n}.wav"), ref_text=REF_TEXT)[0]
        for n in CLONE
    ]
    wavs, sr = base.generate_voice_clone(
        text=[CLONE_TEXT] * len(CLONE),
        language=["English"] * len(CLONE),
        voice_clone_prompt=prompts,
    )
    for name, wav in zip(CLONE, wavs, strict=True):
        sf.write(dest / f"{name}_clone.wav", wav, sr)
    print(f"cloned {len(CLONE)} accents")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
