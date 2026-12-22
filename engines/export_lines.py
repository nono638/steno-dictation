"""Write a built-in passage's utterances as JSON lines for engine bake-off workers."""

import json
import sys

from steno_dictation.bench.passages import passage_path
from steno_dictation.pipeline import ALIASES
from steno_dictation.pipeline.script import parse_script

name, count, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
script = parse_script(passage_path(name).read_text(encoding="utf-8-sig"))
lines = [
    {"speaker": ALIASES.get(u.speaker, u.speaker), "role": u.role, "text": u.text}
    for u in script.utterances[:count]
]
with open(out, "w", encoding="utf-8") as f:
    json.dump(lines, f, indent=1)
print(f"{len(lines)} lines -> {out}")
