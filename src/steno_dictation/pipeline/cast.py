"""Speakers' genders, so every voice matches the person it plays (requested 2026-10-30: a woman's
voice saying "my name is Marcus" confuses students).

A speaker's gender comes from, in order: the title in the label (MR./MS./MRS.), the script's
cast (written with the script: the planner picks the witness's name and gender together), or,
for scripts written before that, how the attorneys address the witness ("Mr. Vance").
"""

import re

from steno_dictation.pipeline import ALIASES

GENDERS = ("female", "male")
_TITLES = {"MR.": "male", "MS.": "female", "MRS.": "female"}  # speaker labels
_ADDRESS = {"mr": "male", "ms": "female", "mrs": "female", "miss": "female"}  # in the text


def _norm(g) -> str | None:
    g = str(g or "").strip().lower()
    return {"f": "female", "woman": "female", "m": "male", "man": "male"}.get(g, g) if g else None


def _addressed_as(script, name: str) -> str | None:
    """'male'/'female' from how others address someone ("Ms. Vance"), if they do, one way."""
    words = re.findall(r"[^\W\d_](?:[^\W\d_]|['\-])*", name or "")
    if not words or words[-1].lower() in ("witness", "the"):
        return None
    pat = re.compile(rf"\b(Mr|Ms|Mrs|Miss)\.?\s+{re.escape(words[-1])}\b", re.IGNORECASE)
    found = {_ADDRESS[m.group(1).lower()] for t in script.turns for m in pat.finditer(t.text)}
    return found.pop() if len(found) == 1 else None


def speaker_genders(script, cast: list[dict] | None = None) -> dict[str, str]:
    """Known genders by speaker label (speakers whose gender isn't known are left out)."""
    by_desig = {c.get("designation"): c for c in cast or []}
    out = {}
    for s in script.speakers:
        c = by_desig.get(ALIASES.get(s, s)) or by_desig.get(s) or {}
        title = s.split(" ", 1)[0]
        g = _TITLES.get(title) or _norm(c.get("gender"))
        if g is None and ALIASES.get(s, s) == "A" and c.get("name"):
            g = _addressed_as(script, c["name"])
        if g in GENDERS:
            out[s] = g
    return out


def voice_gender(engine: str, voice: str) -> str | None:
    """A voice's gender: Kokoro names say it (af_/am_), library voices declare it."""
    if engine == "kokoro":
        return {"f": "female", "m": "male"}.get(voice[1:2]) if len(voice) > 2 else None
    from steno_dictation.voicelib import library

    v = library().get(voice)
    return v.gender if v else None


def gender_problems(script, voices: dict[str, str], engine: str,
                    cast: list[dict] | None = None) -> list[str]:  # fmt: skip
    """'MR. HARRIS is a man but voice defense is a woman's', for each mismatch."""
    genders = speaker_genders(script, cast)
    by_desig = {c.get("designation"): c for c in cast or []}
    out = []
    for s, voice in voices.items():
        if voices.get(ALIASES.get(s, s)) == voice and ALIASES.get(s, s) != s:
            continue  # the same person under a second label: reported once
        want, have = genders.get(s), voice_gender(engine, voice)
        if want and have and want != have:
            who = by_desig.get(ALIASES.get(s, s), {}).get("name") or s
            out.append(f"{who} ({s}) is a {'woman' if want == 'female' else 'man'}, but voice "
                       f"{voice} is a {'woman' if have == 'female' else 'man'}'s")  # fmt: skip
    return out
