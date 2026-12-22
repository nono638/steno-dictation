"""End-to-end smoke test of the GPU/TTS stack.

Run:  .\\scripts\\uv.ps1 run python scripts/smoke_gpu.py

Checks torch/CUDA, Kokoro synthesis, python-stretch time-stretching,
faster-whisper round-trip transcription, and MP3 export via bundled ffmpeg.
"""

import re
import subprocess
import sys
import time

import numpy as np
import soundfile as sf

from steno_dictation._paths import OUTPUT_DIR

TEXT = (
    "Question: Where were you on the evening of March fourth? Answer: I was at home with my sister."
)


def step(name: str) -> None:
    print(f"\n== {name}")


def words(s: str) -> list[str]:
    return re.findall(r"[a-z']+", s.lower())


def wer(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
    d = np.zeros((len(r) + 1, len(h) + 1), dtype=int)
    d[:, 0] = range(len(r) + 1)
    d[0, :] = range(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            cost = 0 if r[i - 1] == h[j - 1] else 1
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + cost)
    return d[len(r), len(h)] / max(len(r), 1)


def main() -> int:
    OUTPUT_DIR.mkdir(exist_ok=True)

    step("torch / CUDA")
    import torch

    print("torch", torch.__version__, "| cuda available:", torch.cuda.is_available())
    if not torch.cuda.is_available():
        print("FAIL: CUDA not available")
        return 1
    print(
        "device:",
        torch.cuda.get_device_name(0),
        "| capability:",
        torch.cuda.get_device_capability(0),
    )
    x = torch.randn(2048, 2048, device="cuda")
    print("matmul ok:", float((x @ x).sum().item()) != 0.0)

    step("Kokoro synthesis")
    from kokoro import KPipeline

    t0 = time.perf_counter()
    pipe = KPipeline(lang_code="a", device="cuda")
    chunks = [
        r.audio.cpu().numpy()
        for r in pipe(TEXT, voice="af_heart", speed=1.0)
        if r.audio is not None
    ]
    audio = np.concatenate(chunks).astype(np.float32)
    sr = 24000
    print(f"synthesized {len(audio) / sr:.2f}s of audio in {time.perf_counter() - t0:.2f}s")
    print(f"VRAM peak: {torch.cuda.max_memory_allocated() / 2**30:.2f} GiB")
    sf.write(OUTPUT_DIR / "smoke.wav", audio, sr)

    step("python-stretch (Signalsmith) time-stretch, 1.1x faster")
    import python_stretch as ps

    stretch = ps.Signalsmith.Stretch()
    stretch.preset(1, sr)
    stretch.setTimeFactor(1.1)
    fast = stretch.process(audio[np.newaxis, :])[0]
    print(f"length ratio: {len(fast) / len(audio):.3f} (expected ~{1 / 1.1:.3f})")
    sf.write(OUTPUT_DIR / "smoke_fast.wav", fast, sr)

    step("faster-whisper round trip")
    import soxr

    from steno_dictation.asr.whisper import import_whisper_model  # PyAV isn't installed

    WhisperModel = import_whisper_model()

    # Pass a 16 kHz array, not a path: faster-whisper's file decoder breaks on PyAV >= 17.
    audio16k = soxr.resample(audio, sr, 16000).astype(np.float32)
    try:
        model = WhisperModel("base.en", device="cuda", compute_type="float16")
        segments, _ = model.transcribe(audio16k)
        hyp = " ".join(s.text for s in segments)
        backend = "cuda"
    except Exception as e:  # ctranslate2 may lack CUDA 12 DLLs on Windows
        print(f"GPU whisper failed ({type(e).__name__}: {e}); falling back to CPU int8")
        model = WhisperModel("base.en", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(audio16k)
        hyp = " ".join(s.text for s in segments)
        backend = "cpu"
    print(f"[{backend}] transcript: {hyp.strip()}")
    print(f"WER: {wer(TEXT, hyp):.1%}")

    step("MP3 export via imageio-ffmpeg")
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    mp3 = OUTPUT_DIR / "smoke.mp3"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(OUTPUT_DIR / "smoke.wav"),
            "-b:a",
            "128k",
            str(mp3),
        ],
        check=True,
    )
    print(f"wrote {mp3} ({mp3.stat().st_size} bytes)")

    print("\nSMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
