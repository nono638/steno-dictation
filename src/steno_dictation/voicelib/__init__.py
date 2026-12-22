"""Library of synthetic voices for cloning engines (Qwen3-TTS, Chatterbox).

Each voice is a directory ``<id>/`` holding ``ref.flac`` (a short reference clip),
``voice.json`` (metadata, plus the reference transcript, which ICL cloning needs). Voices are
designed from a text description with Qwen3-TTS VoiceDesign, so none is a real person.

Engine "speed" for cloning engines = how much the reference clip is time-compressed: ICL
cloning copies the reference's pace (docs/findings/2026-10-19-engine-bakeoff.md).
"""

import json
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from steno_dictation._paths import CACHE_DIR

LIBRARY_DIR = Path(__file__).parent


@dataclass(frozen=True)
class LibraryVoice:
    id: str
    name: str
    gender: str  # "male" / "female"
    accent: str  # e.g. "General American", "Scottish"
    role: str  # suggested courtroom role: attorney, witness, judge, any
    description: str  # the VoiceDesign instruction it was created from
    ref_text: str
    path: Path  # reference clip
    # engine -> syllabic speech-only WPM at speed 1.0 (`steno calibrate`)
    natural_wpm: dict[str, float] = field(default_factory=dict)
    reviewed: bool = False  # a human has listened and approved it


@cache
def library() -> dict[str, LibraryVoice]:
    out = {}
    for meta in sorted(LIBRARY_DIR.glob("*/voice.json")):
        d = json.loads(meta.read_text(encoding="utf-8"))
        out[d["id"]] = LibraryVoice(
            id=d["id"],
            name=d["name"],
            gender=d["gender"],
            accent=d["accent"],
            role=d.get("role", "any"),
            description=d["description"],
            ref_text=d["ref_text"],
            path=meta.parent / d.get("file", "ref.flac"),
            natural_wpm=d.get("natural_wpm") or {},
            reviewed=d.get("reviewed", False),
        )
    return out


def get_voice(voice_id: str) -> LibraryVoice:
    lib = library()
    if voice_id not in lib:
        raise KeyError(f"unknown voice '{voice_id}'. Known: {', '.join(sorted(lib))}")
    return lib[voice_id]


def reference_audio(voice: LibraryVoice, speed: float = 1.0) -> Path:
    """WAV reference clip time-compressed by ``speed`` (>1 = faster), cached in .cache/voices."""
    speed = round(speed, 3)
    dest = CACHE_DIR / "voices" / voice.id / f"ref_x{speed:.3f}.wav"
    if dest.exists() and dest.stat().st_mtime >= voice.path.stat().st_mtime:
        return dest
    import soundfile as sf

    from steno_dictation.fileio import atomic_path
    from steno_dictation.pipeline.mix import time_stretch

    audio, sr = sf.read(voice.path, dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    try:
        with atomic_path(dest) as tmp:  # a stopped run must not leave a truncated cached clip
            sf.write(tmp, time_stretch(audio, sr, speed), sr)
    except PermissionError:  # Windows: another process has it open; it wrote the same clip
        if not dest.exists():
            raise
    return dest


def set_natural_wpm(voice_id: str, engine: str, wpm: float) -> None:
    """Record a calibrated natural rate in the voice's voice.json."""
    meta = LIBRARY_DIR / voice_id / "voice.json"
    d = json.loads(meta.read_text(encoding="utf-8"))
    d.setdefault("natural_wpm", {})[engine] = round(wpm, 1)
    meta.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8", newline="\n")
    library.cache_clear()
