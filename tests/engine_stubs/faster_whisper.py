"""WhisperModel's interface as asr/whisper.py uses it: hears one word."""

from types import SimpleNamespace as Obj


class WhisperModel:
    def __init__(self, name: str, device: str, compute_type: str):
        pass

    def transcribe(self, audio, **kwargs):
        word = Obj(start=0.5, end=0.9, word=" hello")
        return [Obj(text="hello", words=[word])], None
