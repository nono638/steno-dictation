"""Qwen3TTSModel's interface as engines/qwen3tts/worker.py uses it."""

import os

import numpy as np
import torch
from _seen import seen

RATE = 24000


def _wav():
    return np.zeros(RATE // 2, np.float32) + 0.1


class Qwen3TTSModel:
    @classmethod
    def from_pretrained(cls, repo: str, device_map: str, dtype) -> "Qwen3TTSModel":
        # transformers 4.57 looks up a model given by name on the Hub, "offline" or not
        if os.environ.get("HF_HUB_OFFLINE") and not os.path.isdir(repo):
            raise ConnectionError("Cannot reach https://huggingface.co: offline mode is enabled")
        return cls()

    def create_voice_clone_prompt(self, ref_audio: str, ref_text: str) -> list:
        return [(ref_audio, ref_text)]

    def generate_voice_clone(self, text: list, language: list, voice_clone_prompt: list):
        limit = int(os.environ.get("STUB_OOM_ABOVE", "0"))
        if limit and len(text) > limit:
            raise (
                RuntimeError(os.environ["STUB_OOM_TEXT"])  # the processor's own message
                if os.environ.get("STUB_OOM_TEXT")
                else torch.cuda.OutOfMemoryError("CUDA out of memory")
            )
        assert len(text) == len(language) == len(voice_clone_prompt)
        seen("generate_voice_clone", text=text, language=language)
        return [_wav() for _ in text], RATE

    def generate_voice_design(self, text: list, instruct: list, language: list):
        seen("generate_voice_design", text=text, instruct=instruct)
        return [_wav() for _ in text], RATE
