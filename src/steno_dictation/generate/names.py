"""The people in a generated script, picked at random from ``names.txt`` before the writer is
asked for anything (requested 2026-12-24: left to itself, the writer calls nearly everyone Vance).
Pure Python: no model is involved."""

import random
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from importlib import resources

FILE = "names.txt"
LISTS = ("women", "men", "well-known")
OTHERS = 3  # women and men each, for everyone else in the story


@dataclass(frozen=True)
class Names:
    examiner: str  # full names; the attorneys and the judge go by their last names
    opposing: str
    judge: str
    woman: str  # the witness, as a woman or as a man
    man: str
    witness_is: str  # which of the two unless the scenario says otherwise: "female" or "male"
    women: tuple[str, ...]  # anyone else the story needs
    men: tuple[str, ...]
    known: str  # a historical figure to mention in passing


def _parse(text: str) -> dict[str, tuple[str, ...]]:
    out: dict[str, list[str]] = {name: [] for name in LISTS}
    current = None
    for line in (ln.strip() for ln in text.splitlines()):
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            current = out[line.strip("[]")]
        elif current is None:
            raise ValueError(f"{FILE}: {line!r} comes before any [heading]")
        else:
            current.append(line)
    return {name: tuple(people) for name, people in out.items()}


@cache
def load() -> dict[str, tuple[str, ...]]:
    """The three lists, by heading."""
    path = resources.files("steno_dictation.generate") / FILE
    return _parse(path.read_text(encoding="utf-8-sig"))


def last_name(name: str) -> str:
    return name.split()[-1]


def pick(seed: str, avoid: str = "", banned: Callable[[str], object] | None = None) -> Names | None:
    """Names for one script, everyone different. The same ``seed`` text picks the same ones, so
    a job can be repeated; ``avoid`` is text (the scenario, the other drafts' casts) whose
    last names aren't used again; ``banned`` says whether a name has a word the script must
    not have ("mark" and Mark Sorrell)."""
    rng, lists = random.Random(seed), load()
    used = set(re.findall(r"[a-z][a-z'\-]+", re.sub(r"['’]s\b", "", avoid.lower())))
    if banned:
        lists = {which: [p for p in every if not banned(p)] or every
                 for which, every in lists.items()}  # fmt: skip

    def some(which: str, n: int) -> list[str]:
        free = [p for p in lists[which] if last_name(p).lower() not in used]
        return rng.sample(free if len(free) >= n else list(lists[which]), n)

    men, women = some("men", 3 + OTHERS), some("women", 2 + OTHERS)
    return Names(examiner=men[0], judge=men[1], man=men[2], opposing=women[0], woman=women[1],
                 witness_is=rng.choice(("female", "male")), women=tuple(women[2:]),
                 men=tuple(men[3:]), known=rng.choice(lists["well-known"]))  # fmt: skip
