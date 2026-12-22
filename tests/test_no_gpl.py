"""No GPL code in the app's process (2026-11-01): espeak-ng (misaki's fallback) and PyAV's
FFmpeg (x264/x265, pulled in by faster-whisper) stay out. See
docs/findings/2026-11-01-licenses-and-espeak.md."""

import subprocess
import sys

CHECK = """
import sys
import numpy as np
from steno_dictation.wordcount import count_words
from steno_dictation.asr.whisper import WhisperASR, import_whisper_model
count_words("The witness testified at 3:15 about Pringle.")
import_whisper_model()
gpl = [m for m in sys.modules if m.split(".")[0] in ("espeakng_loader", "phonemizer")]
real_av = "av" in sys.modules and hasattr(sys.modules["av"], "open")
print("GPL" if gpl or real_av else "CLEAN", gpl, real_av)
"""


def test_the_counter_and_speech_check_load_no_gpl_code():
    out = subprocess.run([sys.executable, "-c", CHECK], capture_output=True, text=True,
                         timeout=300)  # fmt: skip
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().startswith("CLEAN"), out.stdout
