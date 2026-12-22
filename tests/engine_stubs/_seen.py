"""Records what a stubbed library was asked to do, for tests/test_engine_contract.py."""

import json
import os


def seen(op: str, **data) -> None:
    with open(os.environ["STUB_SEEN"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"op": op, **data}) + "\n")


seen("started", env=sorted(os.environ))
