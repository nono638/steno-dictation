"""Qwen3-TTS bake-off: design courtroom voices from text, then render lines by cloning them.

  design OUT_DIR [--set NAME] [--pace TEXT]
      VoiceDesign 1.7B -> OUT_DIR/<set>/<voice>.wav + .txt (reference clips)
  render LINES.json OUT_DIR [--set NAME] [--tag TAG] [--batch N]
      Base 1.7B clones each reference -> OUT_DIR/<tag>/<lines stem>/NNN.wav

The designed voices are synthetic (from a text description), so no real person is cloned.
ICL cloning copies the reference's delivery, including pace, so `--pace` designs a faster set.
"""

import argparse
import json
import time
from pathlib import Path

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

# speaker name in scripts -> designed voice
CAST = {
    "Q": "prosecutor",
    "MR. HARRIS": "prosecutor",
    "A": "witness",
    "THE COURT": "judge",
    "MS. OKAFOR": "defense",
}

VOICES = {
    "prosecutor": "A confident American man in his forties, a trial attorney. Clear, crisp "
    "diction, steady medium pace, neutral General American accent, professional courtroom tone.",
    "witness": "An American woman in her thirties answering questions as a witness in court. "
    "Natural and conversational, sincere, clear, General American accent.",
    "judge": "An American man in his sixties, a judge. Deep, calm, authoritative voice, "
    "deliberate and formal, General American accent.",
    "defense": "An American woman in her fifties, a defense attorney. Brisk, articulate, firm "
    "and polished, General American accent.",
}

REF_TEXT = (
    "Before we begin, I want to make sure the record is clear. I reviewed the report on the "
    "morning of the hearing, and I spoke with both officers about what they saw that night."
)


def load(repo: str) -> Qwen3TTSModel:
    return Qwen3TTSModel.from_pretrained(repo, device_map="cuda:0", dtype=torch.bfloat16)


def design(out: Path, set_name: str, pace: str) -> None:
    vdir = out / set_name
    vdir.mkdir(parents=True, exist_ok=True)
    model = load("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign")
    for name, instruct in VOICES.items():
        if pace:
            instruct = f"{instruct} {pace}"
        t0 = time.perf_counter()
        wavs, sr = model.generate_voice_design(text=REF_TEXT, instruct=instruct, language="English")
        sf.write(vdir / f"{name}.wav", wavs[0], sr)
        (vdir / f"{name}.txt").write_text(REF_TEXT, encoding="utf-8")
        print(f"designed {name}: {len(wavs[0]) / sr:.1f}s in {time.perf_counter() - t0:.1f}s")


def render(lines_path: Path, out: Path, set_name: str, tag: str, batch: int) -> None:
    lines = json.loads(lines_path.read_text(encoding="utf-8"))
    dest = out / tag / lines_path.stem
    dest.mkdir(parents=True, exist_ok=True)
    model = load("Qwen/Qwen3-TTS-12Hz-1.7B-Base")
    prompts = {}
    for name in VOICES:
        ref = out / set_name / f"{name}.wav"
        prompts[name] = model.create_voice_clone_prompt(ref_audio=str(ref), ref_text=REF_TEXT)[0]
    t0 = time.perf_counter()
    total = 0.0
    for start in range(0, len(lines), batch):
        chunk = lines[start : start + batch]
        wavs, sr = model.generate_voice_clone(
            text=[line["text"] for line in chunk],
            language=["English"] * len(chunk),
            voice_clone_prompt=[prompts[CAST.get(line["speaker"], "witness")] for line in chunk],
        )
        for i, wav in enumerate(wavs, start):
            sf.write(dest / f"{i:03d}.wav", wav, sr)
            total += len(wav) / sr
    el = time.perf_counter() - t0
    print(
        f"rendered {len(lines)} lines (batch {batch}), {total:.1f}s audio in {el:.1f}s "
        f"(RTF {el / total:.2f})"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("design")
    d.add_argument("out", type=Path)
    d.add_argument("--set", default="voices")
    d.add_argument("--pace", default="")
    r = sub.add_parser("render")
    r.add_argument("lines", type=Path)
    r.add_argument("out", type=Path)
    r.add_argument("--set", default="voices")
    r.add_argument("--tag", default="qwen3tts")
    r.add_argument("--batch", type=int, default=1)
    a = ap.parse_args()
    if a.cmd == "design":
        design(a.out, a.set, a.pace)
    else:
        render(a.lines, a.out, a.set, a.tag, a.batch)
