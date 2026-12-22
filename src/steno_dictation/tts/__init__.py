"""TTS engine layer (spec §7): providers behind the ``TTSProvider`` protocol."""

ENGINES = ("qwen3tts", "chatterbox", "chatterbox-turbo", "omnivoice", "kokoro")
DEFAULT_ENGINE = "qwen3tts"  # the pick after the 2026-10-19 bake-off


def get_provider(name: str = DEFAULT_ENGINE, seed: int = 0, rental=None):
    """``rental`` (``service.rental.Rental``): speak on its rented GPU, not on this computer."""
    if rental is not None:
        if name != "qwen3tts":
            raise ValueError(f"engine '{name}' can't run on a rented GPU")
        from steno_dictation.tts.remote import RemoteQwen3TTSProvider

        return RemoteQwen3TTSProvider(rental, seed=seed)
    if name == "kokoro":
        from steno_dictation.tts.kokoro import KokoroProvider

        return KokoroProvider()
    from steno_dictation.tts import clone

    providers = {
        "qwen3tts": clone.Qwen3TTSProvider,
        "chatterbox": clone.ChatterboxProvider,
        "chatterbox-turbo": clone.ChatterboxTurboProvider,
        "omnivoice": clone.OmniVoiceProvider,  # personal mode only (CC-BY-NC weights)
    }
    if name not in providers:
        raise ValueError(f"unknown engine '{name}'. Choose from: {', '.join(ENGINES)}")
    return providers[name](seed=seed)
