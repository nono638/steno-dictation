"""Generation pipeline: Script -> Pace -> Mix -> Export -> Validate (spec §3).

Stage contracts: ``Script`` (pipeline.script) -> ``Take`` (pipeline.pacing) ->
files on disk (pipeline.export); ``WindowStats`` / ``AsrValidation`` (pipeline.validate).
"""

# Kokoro defaults; other engines declare ``default_cast`` / ``spare_voices`` (tts.clone).
DEFAULT_VOICES = {"Q": "am_michael", "A": "af_heart", "THE COURT": "bm_george"}
SPARE_VOICES = ("bf_emma", "am_adam", "bf_isabella", "am_eric", "af_sarah", "bm_lewis")
# Speakers that are the same person under two labels: the witness answers as "A." during
# examination and speaks as "THE WITNESS:" in colloquy.
ALIASES = {"THE WITNESS": "A"}


def assign_voices(
    speakers: list[str],
    overrides: dict[str, str] | None = None,
    defaults: dict[str, str] | None = None,
    spares: tuple[str, ...] | None = None,
) -> dict[str, str]:
    """Overrides first, then the engine's defaults, then spare voices in order (no repeats)."""
    overrides = overrides or {}
    defaults = DEFAULT_VOICES if defaults is None else defaults
    spares = SPARE_VOICES if spares is None else spares
    picked = {}  # a voice chosen by hand -> who has it: nobody else gets it by default
    for s in speakers:
        if overrides.get(s):
            picked.setdefault(overrides[s], ALIASES.get(s, s))
    out = {}
    for s in speakers:
        d = defaults.get(s)
        free = picked.get(d, ALIASES.get(s, s)) == ALIASES.get(s, s)
        out[s] = overrides.get(s) or (d if free else None)
    for alias, canonical in ALIASES.items():
        if alias in out and canonical in out and alias not in overrides:
            out[alias] = out[canonical]
    used = {v for v in out.values() if v}
    pool = [v for v in (*spares, *defaults.values()) if v not in used]
    spare = iter(pool)
    for s in speakers:
        if out[s] is None:
            out[s] = next(spare, pool[0] if pool else next(iter(defaults.values())))
    return out


def voices_for(provider, speakers: list[str], overrides: dict[str, str] | None = None):
    """``assign_voices`` using the provider's own cast when it declares one."""
    return assign_voices(
        speakers,
        overrides,
        getattr(provider, "default_cast", None),
        getattr(provider, "spare_voices", None),
    )
