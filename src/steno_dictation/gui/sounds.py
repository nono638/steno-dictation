"""Soft chimes when a step finishes (requested 2026-10-22): after the scripts are written,
after the audio is saved, and when the run is done (videos included). Off by default (2026-10-23:
"a bit annoying"); Settings → Sounds turns them on. Synthesized once into the
project cache as tiny WAVs: two sine partials with a gentle attack and decay, quiet."""

import math
import struct
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QUrl

from steno_dictation._paths import CACHE_DIR

SR = 44100
CHIMES = {  # name -> notes (Hz, start s); a step: one soft note; done: two rising notes
    "step": [(1046.5, 0.0)],
    "done": [(880.0, 0.0), (1318.5, 0.16)],
}


def _write_chime(path: Path, notes, length_s: float = 1.1, level: float = 0.16) -> None:
    n = int(SR * length_s)
    out = [0.0] * n
    for freq, start in notes:
        s0 = int(start * SR)
        for i in range(n - s0):
            t = i / SR
            env = min(1.0, t / 0.008) * math.exp(-t * 5.0)  # 8 ms attack, soft decay
            v = env * (math.sin(2 * math.pi * freq * t) + 0.25 * math.sin(4 * math.pi * freq * t))
            out[s0 + i] += v * level
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.wav")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, v)) * 32767)) for v in out))
    tmp.replace(path)


def chime_path(name: str) -> Path:
    path = CACHE_DIR / "gui" / "sounds" / f"chime-{name}.wav"
    if not path.exists():
        _write_chime(path, CHIMES[name])
    return path


class Chimes(QObject):
    """Plays a chime as each milestone of a run is reached, at most once per run."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._effects = {}
        self._run = None
        self._phase = None
        self._played: set[str] = set()
        state.run_event.connect(self._event)

    def enabled(self) -> bool:
        return bool(self.state.settings.get("sounds", False))

    def play(self, name: str) -> None:
        if not self.enabled():
            return
        try:
            effect = self._effects.get(name)
            if effect is None:
                from PySide6.QtMultimedia import QSoundEffect

                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(str(chime_path(name))))
                effect.setVolume(0.6)
                self._effects[name] = effect
            effect.play()
        except Exception:  # no audio device: stay silent
            pass

    def _milestone(self, key: str, sound: str) -> None:
        if key not in self._played:
            self._played.add(key)
            self.play(sound)

    def _event(self, ev) -> None:
        if ev.run_id != self._run:
            self._run, self._phase, self._played = ev.run_id, None, set()
        if ev.type == "phase":
            new = ev.data.get("name")
            if self._phase == "llm" and new != "llm":
                self._milestone("scripts", "step")  # all scripts written
            if self._phase == "check" and new != "check":
                self._milestone("audio", "step")  # takes saved; videos follow
            self._phase = new
        elif ev.type == "state" and ev.data.get("state") == "done":
            self._milestone("done", "done")
