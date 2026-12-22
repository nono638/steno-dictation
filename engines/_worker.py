"""JSON-lines request loop shared by engine workers. Each worker runs in its own env.

Protocol: one JSON request per line on stdin, {"op": name, ...kwargs}; one JSON reply per
line on the protocol stream, {"ok": true, ...} or {"ok": false, "error": "..."}. Audio is
exchanged as file paths, never inline.

Call ``claim_stdout()`` before importing anything heavy: it moves the protocol onto a private
copy of fd 1 and points fd 1 at stderr, so library prints, C-level output, and child
processes (e.g. the ``sox`` probe qwen-tts runs at import) can't corrupt replies.

The worker's log is its stderr, one file across its starts: what Python writes there gets the
date and time, each request gets a line with how long it took (never its text), and a native
crash leaves its stack (2026-11-04).
"""

import faulthandler
import json
import os
import sys
import time
import traceback


class _Stamped:
    """A text stream that starts every line with the date and time, like the app's own logs."""

    def __init__(self, stream):
        self._stream, self._fresh = stream, True

    def write(self, s: str) -> int:
        out = []
        for part in s.splitlines(keepends=True):
            if self._fresh:
                out.append(time.strftime("%Y-%m-%d %H:%M:%S "))
            out.append(part)
            self._fresh = part.endswith("\n")
        try:
            self._stream.write("".join(out))
        except (OSError, ValueError):
            pass  # a full disk, say: the log must not turn a good recording into a failure
        return len(s)

    def flush(self) -> None:
        try:
            self._stream.flush()
        except (OSError, ValueError):
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


def claim_stdout():
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    sys.stdout.flush()
    os.dup2(2, 1)
    sys.stdout = sys.stderr = _Stamped(sys.stderr)
    faulthandler.enable()
    return proto


def render_in_batches(items, size, render, out_of_memory, free_memory) -> int:
    """Call ``render(chunk, start)`` over ``items``, ``size`` at a time. When a batch runs out of
    graphics memory (a long line, or another program took some), free what's cached, halve the
    size, and retry the same lines. One line that doesn't fit is a real failure. Returns the size
    that worked, so the next call can start there."""
    start = 0
    while start < len(items):
        chunk = items[start : start + size]
        try:
            render(chunk, start)
        except Exception as e:
            if size == 1 or not out_of_memory(e):
                raise
        else:
            start += len(chunk)
            continue
        free_memory()  # out here: the exception no longer holds the failed batch's tensors
        size = max(1, size // 2)
        print(f"out of graphics memory: now {size} line(s) at a time", file=sys.stderr, flush=True)
    return size


def serve(handlers: dict, out) -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        op = None
        started = time.monotonic()
        try:
            req = json.loads(line)
            op = req.pop("op")
            if op == "shutdown":
                reply = {"ok": True}
            else:
                what = f"{len(req['items'])} item(s)" if "items" in req else ""
                print(f"{op}: starting {what}".rstrip(), file=sys.stderr, flush=True)
                reply = {"ok": True, **(handlers[op](**req) or {})}
                print(f"{op}: done in {time.monotonic() - started:.1f} s", file=sys.stderr,
                      flush=True)  # fmt: skip
        except Exception as e:  # report and keep serving
            traceback.print_exc()
            reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            print(f"{op}: failed after {time.monotonic() - started:.1f} s", file=sys.stderr,
                  flush=True)  # fmt: skip
        out.write(json.dumps(reply) + "\n")
        out.flush()
        if op == "shutdown":
            break
