"""Built-in passages (also usable as `steno take` scripts). Format: see pipeline.script.

The benchmark reads each turn as one utterance with a single voice; designations and
"BY MR. X:" lines are not spoken.
"""

from dataclasses import dataclass
from importlib import resources

from steno_dictation.pipeline.script import parse_script


@dataclass(frozen=True)
class Passage:
    name: str
    utterances: list[str]


def parse_passage(name: str, text: str) -> Passage:
    return Passage(name, [t.text for t in parse_script(text).turns])


def passage_path(name: str):
    return resources.files("steno_dictation.bench") / "passages" / f"{name}.txt"


def available_passages() -> list[str]:
    root = resources.files("steno_dictation.bench") / "passages"
    return sorted(p.name.removesuffix(".txt") for p in root.iterdir() if p.name.endswith(".txt"))


def load_passage(name: str) -> Passage:
    return parse_passage(name, passage_path(name).read_text(encoding="utf-8"))
