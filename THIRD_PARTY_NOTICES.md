# Third-party notices

This app is built on other people's work. Nothing below is bundled in this repository except
the synthetic voice clips in `src/steno_dictation/voicelib/`; packages and models are
downloaded when the app is installed or first used. Details and sources:
`docs/findings/2026-11-01-licenses-and-espeak.md` (in the development repository).

## Models and data (downloaded at first use)

- **Qwen3-TTS** (Qwen/Qwen3-TTS-12Hz-1.7B-Base, -VoiceDesign): Apache 2.0. The voices in
  `src/steno_dictation/voicelib/` were generated with VoiceDesign from text descriptions
  (synthetic; no real person's voice) and are distributed with this project.
- **Whisper base.en** (faster-whisper / CTranslate2 conversion): MIT. Speech recognition for
  the pace check.
- **Silero VAD**: MIT.
- **Open English WordNet** (2024 edition): word-family derivations (`vocab/`).
  © the Open English WordNet community, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  Based on Princeton WordNet 3.0 (© Princeton University, WordNet License). https://en-word.net/
- **lemminflect**: English inflection data and rules (MIT).
- **spaCy en_core_web_sm**: MIT.
- **Gemma 4** (via Ollama, the default script writer): runs from the user's own Ollama install
  and is not redistributed. Check Google's current terms on the model card before commercial use.
- **Z-Image-Turbo** (Tongyi-MAI/Z-Image-Turbo, optional, video pictures): Apache 2.0, run with
  diffusers (Apache 2.0) in `engines/imagegen`.
- **Chatterbox** (Resemble AI, optional engine): MIT. Its output carries Resemble's inaudible
  Perth watermark.
- **OmniVoice** (k2-fsa/OmniVoice, optional, development only): code Apache 2.0; model weights
  **CC BY-NC**; its audio tokenizer (Higgs Audio v2) is under the Boson Higgs Audio 2 Community
  License. **Personal, non-commercial use only**: marked `LicenseClass.PERSONAL`, filtered out
  in commercial mode, and not installed by default.
- **Kokoro-82M** (optional, development only): Apache 2.0. It needs espeak-ng (see below), so
  releases don't include it.

## Software with license obligations

- **PySide6 / Qt 6**: LGPL v3, used as the unmodified wheels from PyPI and dynamically linked;
  you may replace them with your own build. Source: https://download.qt.io/official_releases/QtForPython/
- **FFmpeg** (the `imageio-ffmpeg` package's executable, used to write MP3 and MP4 files): a
  GPL v3 build, run as a separate program (not linked). Its license and source are at
  https://github.com/imageio/imageio-binaries and https://ffmpeg.org/.
- **PyAV** (a faster-whisper dependency) is deliberately **not installed**: its wheels bundle
  FFmpeg with x264/x265 (GPL), which would load into the app. The app passes audio to Whisper
  as arrays, so it never needs PyAV (`asr/whisper.py`, `override-dependencies`).
- **libsndfile** (via soundfile), **soxr**, **num2words**: LGPL, used unmodified.
- **NVIDIA CUDA / cuDNN runtime libraries** (inside the PyTorch wheels and the
  `nvidia-*-cu12` packages): NVIDIA's license; downloaded from PyPI at install time.
- **espeak-ng** (GPL v3): used only by the optional Kokoro engine in development checkouts
  (via `misaki[en]`). The released app's word counter runs without it, and releases don't
  install it.
- **certifi, tqdm, orjson, tld**: MPL 2.0, used unmodified.

## The rented GPU's image (`engines/runpod`)

The container image the app runs on RunPod holds unmodified builds of PyTorch with NVIDIA's CUDA
and cuDNN libraries (NVIDIA's license), Qwen3-TTS and its weights (Apache 2.0), faster-whisper and
the Whisper base.en weights (MIT), Silero VAD (MIT), and RunPod's Python SDK (MIT), which brings
paramiko (LGPL 2.1, used unmodified). PyAV and espeak-ng are not in it. `engines/runpod/uv.lock`
lists every package.

## Permissive

Everything else the app uses is under permissive licenses (MIT, BSD, Apache 2.0, ISC),
including PyTorch, transformers, faster-whisper, CTranslate2, misaki, python-stretch,
pyloudnorm, trafilatura, pdfplumber, python-docx, httpx, the Anthropic and OpenAI SDKs,
QtAwesome with the Phosphor icon font, and psutil.
