"""The real run process with fakes only at the model boundary (2026-11-07): the writer's replies,
the voices' audio, and the speech check's words. Everything between them is the real code, so
tests/test_journey.py can follow one recording from Quick start to Progress.

python journey_runner.py <spoken.jsonl> JOB.yaml OUT_DIR [runner options]
"""

import json
import sys

import numpy as np

import steno_dictation  # noqa: F401
from steno_dictation import llm as llm_mod
from steno_dictation import tts as tts_mod
from steno_dictation.llm import ChatResult
from steno_dictation.pipeline import validate
from steno_dictation.service import runner
from steno_dictation.tts.base import SynthesisResult

spoken_log, argv = sys.argv[1], sys.argv[2:]
PLAN = {"caption": "People v. Doe", "examiner_last_name": "Dan Harris", "witness_name": "Ann Lee",
        "witness_role": "neighbor", "witness_gender": "female", "topic": "boundary dispute",
        "beats": ["background", "the night"]}  # fmt: skip


def chunk(start: int) -> str:
    return "BY MR. HARRIS:\n" + "".join(
        f"Q. Where were you at {i} o'clock on the night in question?\n"
        f"A. I was walking home along Main Street with my sister, number {i}.\n"
        for i in range(start, start + 8)
    )


class Writer:
    name, model, local, host = "fake", "fake-1", True, "http://127.0.0.1:9"
    chunks = 0

    def chat(self, messages, *, schema=None, **kw):
        if schema is not None:
            return ChatResult(json.dumps(PLAN), self.model, seconds=0.1)
        Writer.chunks += 1
        return ChatResult(chunk(8 * Writer.chunks), self.model, seconds=0.1)

    def unload(self):
        pass


class Voices:
    name, sample_rate = "fake", 24000

    def synthesize_many(self, requests):
        out = []
        with open(spoken_log, "a", encoding="utf-8") as f:
            for text, voice, _speed in requests:
                f.write(json.dumps({"text": text, "voice": voice}) + "\n")
                seconds = max(0.4, 0.3 * len(text.split()))
                t = np.arange(int(seconds * self.sample_rate)) / self.sample_rate
                tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
                out.append(SynthesisResult(tone, self.sample_rate))
        return out

    def unload(self):
        pass


def speech_check(take):
    """Hears exactly what the timeline says was spoken."""
    timeline = validate.timeline_windows(take)
    return validate.AsrValidation(timeline, 0.0, 1.0, "fake transcript", "fake")


llm_mod.get_llm = lambda *a, **k: Writer()
tts_mod.get_provider = lambda *a, **k: Voices()
validate.asr_validate = speech_check
sys.exit(runner.main(argv))
