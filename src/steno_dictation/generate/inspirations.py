"""Ready-made topics for step 1, Pick a topic (2026-12-16): about 200 ideas, mostly zany, a few
classic, in ``inspirations.yaml`` next to this file. The GUI's Surprise me and Browse ideas
put one into the job's ``idea``. Pure Python: no GUI here."""

import random
from dataclasses import dataclass
from functools import cache
from importlib import resources

import yaml

TONES = ("zany", "classic")
TONE_LABELS = {"zany": "Fun", "classic": "Classic"}
FILE = "inspirations.yaml"


@dataclass(frozen=True)
class Inspiration:
    id: str
    title: str
    idea: str
    category: str  # qa | jury_charge | literary
    tone: str  # zany | classic
    tags: tuple[str, ...] = ()

    def matches(self, text: str) -> bool:
        """Every word of ``text`` appears in the title, idea, or tags (any case)."""
        hay = " ".join((self.title, self.idea, *self.tags)).lower()
        return all(word in hay for word in text.lower().split())


def _parse(entries) -> tuple[Inspiration, ...]:
    from steno_dictation.generate.script_gen import CATEGORIES

    if not isinstance(entries, list):
        raise ValueError(f"{FILE}: expected a list of ideas")
    out = []
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise ValueError(f"{FILE}: entry {i + 1} isn't a mapping")
        try:
            item = Inspiration(
                id=str(e["id"]).strip(),
                title=str(e["title"]).strip(),
                idea=" ".join(str(e["idea"]).split()),
                category=str(e["category"]).strip(),
                tone=str(e["tone"]).strip(),
                tags=tuple(str(t) for t in e.get("tags") or ()),
            )
        except KeyError as err:
            raise ValueError(f"{FILE}: entry {i + 1} has no {err.args[0]!r}") from None
        if item.category not in CATEGORIES or item.tone not in TONES:
            raise ValueError(f"{FILE}: {item.id}: unknown category or tone")
        out.append(item)
    return tuple(out)


@cache
def load() -> tuple[Inspiration, ...]:
    """Every idea, in the file's order."""
    text = (resources.files("steno_dictation.generate") / FILE).read_text(encoding="utf-8")
    return _parse(yaml.safe_load(text))


def choose(tone: str | None = None, categories=None, text: str = "") -> list[Inspiration]:
    """The ideas of this tone (None = any), in these categories (a name, several, or None =
    any), matching every word of ``text``."""
    if isinstance(categories, str):
        categories = (categories,)
    cats = set(categories) if categories else None
    return [i for i in load()
            if (tone is None or i.tone == tone) and (cats is None or i.category in cats)
            and (not text.strip() or i.matches(text))]  # fmt: skip


def random_pick(tone: str | None = None, categories=None, rng: random.Random | None = None,
                avoid: str = "") -> Inspiration:  # fmt: skip
    """A random idea. Unless asked for a tone, about one in twenty is classic, like the file.
    ``avoid``: an idea text not to give again (the one already in the box), when there's
    another to give."""
    pool = choose(tone, categories) or choose(tone) or list(load())
    avoid = " ".join(avoid.split())
    if len(pool) > 1:
        pool = [i for i in pool if i.idea != avoid] or pool
    return (rng or random).choice(pool)


def by_idea(text: str) -> Inspiration | None:
    """The library idea with exactly this text, if it is one."""
    text = " ".join(text.split())
    return next((i for i in load() if i.idea == text), None)
