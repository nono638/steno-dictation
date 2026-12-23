"""What to use on this computer: TTS engines and script-writing models, with recommendations
from the hardware probe. Shared by the GUI now and a web API later.

VRAM figures are rough working sizes (model weights plus headroom), used only to recommend.
Kokoro peaks at about 1.1 GB (measured); Ollama sizes are its download sizes, which is
roughly what a model needs in VRAM at a modest context. During a run the LLM is unloaded
before TTS starts, so the two never need to fit at the same time.
"""

from dataclasses import dataclass, replace

from steno_dictation.service.system import GpuInfo, Hardware

# --- TTS engines ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class EngineSpec:
    id: str
    label: str
    license: str
    personal_only: bool
    vram_gb: float  # comfortable minimum on a GPU
    summary: str
    cpu: str  # what happens without a GPU
    env: str | None  # engines/<env> isolated environment, None = main env


ENGINE_SPECS = (
    EngineSpec("qwen3tts", "Qwen3-TTS", "Apache 2.0", False, 8,
               "Natural voices from the app's voice library. The best quality.",
               "Very slow without an NVIDIA graphics card: a recording can take hours.",
               "qwen3tts"),
    EngineSpec("chatterbox", "Chatterbox", "MIT", False, 8,
               "A second set of natural voices, for variety.",
               "Very slow without an NVIDIA graphics card.", "chatterbox"),
    EngineSpec("chatterbox-turbo", "Chatterbox Turbo", "MIT", False, 6,
               "A faster version of Chatterbox.",
               "Very slow without an NVIDIA graphics card.", "chatterbox"),
    EngineSpec("omnivoice", "OmniVoice", "CC BY-NC (weights)", True, 6,
               "Exact speed control and trained accents. Personal, non-commercial use "
               "only.", "Very slow without an NVIDIA graphics card.", "omnivoice"),
    EngineSpec("kokoro", "Kokoro", "Apache 2.0", False, 0,
               "Small and fast, and works well without a graphics card, but its voices sound "
               "canned and are widely recognized.",
               "Fine: faster than real time on most computers.", None),
)  # fmt: skip


@dataclass(frozen=True)
class EngineChoice:
    spec: EngineSpec
    installed: bool
    usable: bool  # allowed by the license mode
    recommended: bool
    note: str  # one line: why (not) recommended, install hint, or CPU warning


SETUP_ENGINES = {"qwen3tts"}  # engines the Set up page can install (pages/setup.py)


def engine_installed(spec: EngineSpec) -> bool:
    if spec.env is None:  # Kokoro, in the main env: an optional group, not in releases
        import importlib.util

        return importlib.util.find_spec("kokoro") is not None
    from steno_dictation.service.installer import engine_ready

    return engine_ready(spec.env)  # not just started: a cancelled install doesn't count


# --- the graphics card ---------------------------------------------------------------------------

DRIVER_URL = "https://www.nvidia.com/en-us/drivers/"
MIN_DRIVER = 550  # Ollama's minimum; the voice engines' is lower (525). No upper limit, on purpose
OLDEST_CAPABILITY = 7.5  # GeForce RTX 20 / GTX 16: the oldest our PyTorch builds have code for
NEWEST_CAPABILITY_MAJOR = 12  # GeForce RTX 50: the newest they have code for
SMALLEST_VOICE_CARD_GB = 4.5  # below this the voice model can't load (measured: 4 GB fails)
SUGGESTED_VRAM_GB = 12  # room to make recordings at top speed on most computers
# How much longer making a recording takes, from lines at a time. In words, not multiples: one line
# at a time measured 2-4x over a real short passage and about 8x on long lines. Never call this
# "voice speed" on screen: court reporting students would read it as how fast it plays.
_MAKING_TIME = {6: "a little longer", 4: "somewhat longer", 2: "noticeably longer",
                1: "a few times longer"}  # fmt: skip


def card_problem(gpu: GpuInfo) -> str | None:
    """Why the voice engines can't run on this card at all, or None. For a card the app can't
    judge (no capability reading), None: trying costs less than refusing a card that works."""
    if gpu.capability is not None and gpu.capability < OLDEST_CAPABILITY:
        return (f"The {gpu.name} is too old for the voice engine, which needs a GeForce RTX 20 "
                "or GTX 16 series card or newer.")  # fmt: skip
    if gpu.vram_total_gb < SMALLEST_VOICE_CARD_GB:
        return (f"The {gpu.name} has {gpu.vram_total_gb:.0f} GB of graphics memory, and the "
                "voice engine needs about 5 GB.")  # fmt: skip
    return None


def driver_too_old(driver: str) -> bool:
    try:
        return int(driver.split(".")[0]) < MIN_DRIVER
    except ValueError:
        return False  # an unexpected format isn't a reason to worry anyone


def gpu_advice(gpu: GpuInfo, free_gb: float | None) -> tuple[bool, str]:
    """(fine as it is, what to tell the person) for Set up. ``free_gb``: None during a run, when
    the card is busy with this app's own work and "free now" would mislead."""
    from steno_dictation.imagegen import MIN_FREE_GB
    from steno_dictation.tts.clone import QWEN_MIN_FREE_GB, qwen_batch

    memory = f"Graphics memory: {gpu.vram_total_gb:.0f} GB"
    if free_gb is not None:
        memory += f" ({free_gb:.1f} GB free now)"
    lines = [f"{gpu.name}, driver {gpu.driver}.",
             f"{memory}. Suggested: {SUGGESTED_VRAM_GB} GB or more."]  # fmt: skip
    problem = card_problem(gpu)
    if problem:
        lines.append(problem)
    elif free_gb is not None:
        if free_gb < QWEN_MIN_FREE_GB:
            voices = ("the voices need about 5 GB free, so close other programs that use the "
                      "card")  # fmt: skip
        else:
            size = qwen_batch(free_gb)
            at_once = f"{size} line{'' if size == 1 else 's'} at a time"
            if size in _MAKING_TIME:
                voices = (f"recordings take {_MAKING_TIME[size]} to make ({at_once}), and still "
                          "play at the speed you choose")  # fmt: skip
            else:
                voices = f"recordings are made as fast as this card allows ({at_once})"
        pictures = ("pictures work" if free_gb >= MIN_FREE_GB
                    else "videos use title cards instead of pictures")  # fmt: skip
        lines.append(f"Right now: {voices}; {pictures}.")
    major = int(gpu.capability) if gpu.capability is not None else 0
    if major > NEWEST_CAPABILITY_MAJOR:
        lines.append("This card is newer than this version of the app was built for. If "
                     "recordings fail, look for an app update.")  # fmt: skip
    old_driver = driver_too_old(gpu.driver)
    if old_driver:
        lines.append(f"This driver is too old: update to version {MIN_DRIVER} or newer, or the "
                     "card may not be used.")  # fmt: skip
    else:
        lines.append("Keep the driver up to date: the NVIDIA Studio driver is recommended, and "
                     "Game Ready works too.")  # fmt: skip
    return problem is None and not old_driver, "\n".join(lines)


def engine_choices(hw: Hardware, commercial: bool = False) -> list[EngineChoice]:
    """Every engine, the recommended one first."""
    gpu_ok = hw.vram_gb >= 8 and not (hw.gpu and card_problem(hw.gpu))
    kokoro = next(s for s in ENGINE_SPECS if s.id == "kokoro")
    # Kokoro is the CPU-friendly pick, but it's development-only (it needs GPL espeak-ng):
    # without it, Qwen3-TTS (slow on a CPU, but it works)
    pick = "qwen3tts" if gpu_ok or not engine_installed(kokoro) else "kokoro"
    out = []
    for s in ENGINE_SPECS:
        installed = engine_installed(s)
        usable = not (commercial and s.personal_only)
        if not installed:
            note = ("not installed: open Set up to install it" if s.id in SETUP_ENGINES
                    else "not included in this version")  # fmt: skip
        elif not usable:
            note = "personal use only; turned off for commercial use"
        elif s.id == pick:
            note = (f"recommended for your {hw.gpu.name} ({hw.vram_gb:.0f} GB)" if gpu_ok
                    else "recommended without a suitable NVIDIA graphics card"
                    if s.id == "kokoro"
                    else "the one to use. " + s.cpu if not hw.gpus
                    else "the one to use; recordings take longer to make on this card")  # fmt: skip
        elif not hw.gpus and s.vram_gb:
            note = s.cpu
        elif s.vram_gb > hw.vram_gb:
            note = (f"needs about {s.vram_gb:g} GB of graphics memory; this card has "
                    f"{hw.vram_gb:.0f} GB")  # fmt: skip
        else:
            note = ""
        out.append(EngineChoice(s, installed, usable, s.id == pick and installed and usable,
                                note))  # fmt: skip
    return sorted(out, key=lambda c: not c.recommended)


# --- script writers (LLMs) ---------------------------------------------------------------------

# Gemma 4 in the Ollama library: name, download size (GB), what it's like. Which one suits
# which graphics card: WRITER_MIN_VRAM_GB (tested on RunPod 2026-11-21, docs/installer-plan.md).
# installer/steno-dictation.iss has the same table for Setup's suggestion: keep them together.
GEMMA_TIERS = (
    ("gemma4:26b", 18.0, "best scripts; for graphics cards with 24 GB or more"),
    ("gemma4:31b", 20.0, "a little stronger, and slower"),
    ("gemma4:26b-a4b-it-qat", 16.0, "the same writer made smaller, for 16 GB graphics cards"),
    ("gemma4:e4b-it-qat", 6.1, "smaller and faster, for 8 to 12 GB graphics cards; weaker scripts"),
    ("gemma4:e2b-it-qat", 4.3, "smallest, for small graphics cards or none; weakest scripts"),
)
# graphics memory (GiB, as NVML counts it: a "16 GB" card is 15.99) each writer needs to run
# fast; the 26B QAT loads as about 14.2 GB, so a 16 GB card holds it (measured: 98% in memory)
WRITER_MIN_VRAM_GB = {
    "gemma4:26b": 22.0,
    "gemma4:31b": 22.0,
    "gemma4:26b-a4b-it-qat": 15.0,
    "gemma4:e4b-it-qat": 7.5,
    "gemma4:e2b-it-qat": 0.0,
    "gemma4:e2b": 0.0,  # the plain build Set up suggested before 0.8, for no graphics card
}
# writers suggested by earlier versions: never suggested now, but used if already downloaded
OLDER_GEMMA = ("gemma4:e4b", "gemma4:e2b")


def writer_fits(name: str, size_gb: float, vram_gb: float) -> bool:
    """True if the writer runs from graphics memory on this card (known tiers as tested,
    others by size)."""
    need = WRITER_MIN_VRAM_GB.get(name)
    return vram_gb >= (need if need is not None else size_gb / 0.95)


CLOUD_DEFAULTS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-6.1-terra"}
CLOUD_NAMES = {"anthropic": "Claude", "openai": "ChatGPT"}  # what people call them


@dataclass(frozen=True)
class OllamaStatus:
    running: bool
    host: str
    version: str | None = None
    models: tuple = ()  # OllamaModel
    loaded: tuple = ()  # names currently in memory
    error: str | None = None


def ollama_status(host: str | None = None) -> OllamaStatus:
    """Never pulls or loads anything; takes well under a second when Ollama is local."""
    from steno_dictation.llm import LLMUnavailable
    from steno_dictation.llm.ollama import OllamaProvider, ollama_host

    o = OllamaProvider(host=host, read_timeout_s=5.0)
    try:
        version = o.version()
        models = tuple(o.list_models())
        loaded = tuple(m.get("name", "") for m in o.loaded())
        return OllamaStatus(True, o.host, version, models, loaded)
    except LLMUnavailable as e:
        return OllamaStatus(False, host or ollama_host(), error=str(e))
    except Exception as e:
        return OllamaStatus(False, host or ollama_host(), error=f"{type(e).__name__}: {e}")


@dataclass(frozen=True)
class LLMChoice:
    provider: str  # ollama / anthropic / openai
    model: str
    label: str
    installed: bool  # Ollama: pulled; cloud: key configured
    recommended: bool
    note: str
    local: bool = True


def suggested_ollama_model(hw: Hardware) -> tuple[str, float, str]:
    """The Gemma 4 tier that fits this GPU (the user pulls it themselves)."""
    for name, size, desc in GEMMA_TIERS:
        if name != "gemma4:31b" and writer_fits(name, size, hw.vram_gb):
            return name, size, desc
    return GEMMA_TIERS[-1]


def llm_choices(hw: Hardware, status: OllamaStatus, keys: dict[str, bool]) -> list[LLMChoice]:
    """Installed Ollama models (fit-checked), the suggested Gemma tier if not installed, then
    cloud providers. Exactly one is recommended."""
    out: list[LLMChoice] = []
    suggest, ssize, sdesc = suggested_ollama_model(hw)
    installed = {m.name: m for m in status.models} if status.running else {}
    fits = {n: writer_fits(n, m.size_bytes / 1e9, hw.vram_gb) for n, m in installed.items()}
    names = [n for n, _, _ in GEMMA_TIERS] + list(OLDER_GEMMA)
    preferred = [n for n in names if n in installed and fits[n]]
    pick = preferred[0] if preferred else None
    for name, m in installed.items():
        size = m.size_bytes / 1e9
        if m.cloud:
            note = ("runs online through Ollama: your text leaves this computer (off unless "
                    "you allow it in the writer's Options)")  # fmt: skip
        elif not hw.gpus:
            note = f"{size:.1f} GB; no NVIDIA graphics card, so it writes slowly"
        elif not fits[name]:
            note = (f"{size:.1f} GB: bigger than your {hw.vram_gb:.0f} GB graphics card, so it "
                    "writes slowly")  # fmt: skip
        else:
            note = f"{size:.1f} GB, fits your graphics card"
        label = f"{name} (online)" if m.cloud else f"{name} ({size:.0f} GB, on this computer)"
        out.append(LLMChoice("ollama", name, label, True, name == pick, note, not m.cloud))
    if suggest not in installed:
        how = (f"not downloaded yet (about {ssize:g} GB): get it in Set up, or see Help → "
               "Using Ollama"
               if status.running else "needs Ollama: get it in Set up")  # fmt: skip
        out.append(LLMChoice("ollama", suggest, f"{suggest} ({sdesc})", False, False, how))
    for provider, model in CLOUD_DEFAULTS.items():
        has = keys.get(provider, False)
        note = ("key added; your topic, words, and sources are sent to that company"
                if has
                else "needs an API key: add one in Settings → Cloud script writers")  # fmt: skip
        out.append(LLMChoice(provider, model, f"{CLOUD_NAMES[provider]}: {model} (cloud)", has,
                             False, note, local=False))  # fmt: skip
    if pick is None:  # nothing local fits: a configured cloud provider, else the suggestion
        cloud = next((c for c in out if not c.local and c.installed), None)
        target = cloud or next(c for c in out if c.provider == "ollama" and c.model == suggest)
        out = [replace(c, recommended=c is target) for c in out]
    return sorted(out, key=lambda c: not c.recommended)


def keys_configured() -> dict[str, bool]:
    """Whether each cloud provider has a key (never the key itself)."""
    from steno_dictation.credentials import KEY_SPECS, key_status

    out = {}
    for p in KEY_SPECS:
        try:
            out[p] = key_status(p).secret is not None
        except Exception:
            out[p] = False
    return out
