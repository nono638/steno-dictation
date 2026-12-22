"""Silero's interface as audio/vad.py uses it: the whole clip is speech."""


def load_silero_vad():
    return object()


def get_speech_timestamps(audio, model, **kwargs):
    return [{"start": 0, "end": len(audio)}]
