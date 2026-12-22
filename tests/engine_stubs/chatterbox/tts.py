"""ChatterboxTTS's interface as engines/chatterbox/worker.py uses it."""

import numpy as np
from _seen import seen


class _Wave:
    def __init__(self, data):
        self._data = data

    def squeeze(self, dim: int) -> "_Wave":
        return _Wave(self._data[0])

    def cpu(self) -> "_Wave":
        return self

    def numpy(self):
        return self._data


class ChatterboxTTS:
    variant = "original"
    sr = 24000

    @classmethod
    def from_pretrained(cls, device: str) -> "ChatterboxTTS":
        return cls()

    def prepare_conditionals(self, path: str) -> None:
        assert path, "a reference clip"

    def generate(self, text: str) -> _Wave:
        seen("chatterbox_generate", text=text, variant=self.variant)
        return _Wave(np.zeros((1, self.sr // 2), np.float32) + 0.1)
