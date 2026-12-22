"""Cosmic Ray's test command (see scripts/mutation/sweep.py): runs only the tests that cover the
mutated lines, fastest first, stopping at the first failure.

Runs in a worker's worktree, where Cosmic Ray has just mutated one file under src/. The mutated
lines are found by comparing src/ with the pristine copy in .mutation/pristine; the tests come
from .mutation/tests_by_line.json (per-test coverage contexts). A mutant that hangs is stopped by
a watchdog, which counts as killed (the tests noticed something).
"""

import difflib
import json
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path.cwd()
STATE = ROOT / ".mutation"
BUDGET_S = 30.0  # survivors cut short say "budget:"; triage re-checks them with whole files


def mutated_lines() -> tuple[str, set[int]]:
    pristine = STATE / "pristine"
    for old in pristine.rglob("*.py"):
        rel = old.relative_to(pristine)
        new = ROOT / rel
        a, b = old.read_bytes(), new.read_bytes()
        if a == b:
            continue
        a_lines = a.decode("utf-8").splitlines()
        b_lines = b.decode("utf-8").splitlines()
        if a_lines == b_lines:  # only line endings differ
            continue
        lines: set[int] = set()
        sm = difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "equal":  # line numbers in the mutated file (and the original's, if gone)
                lines.update(range(j1 + 1, j2 + 1) or [j1 + 1])
                lines.update(range(i1 + 1, i2 + 1))
        return rel.as_posix(), lines
    return "", set()


def watchdog(seconds: float) -> None:
    """Exit after ``seconds`` whatever the tests are doing. Not faulthandler's timer: pytest
    cancels that one when a test fails (``pytest_exception_interact``), and a mutant that fails
    a test can then hang in a fixture's teardown."""

    def fire():
        print(f"WATCHDOG: still running after {seconds:.0f} s; stopped (counts as killed)",
              flush=True)  # fmt: skip
        os._exit(3)

    timer = threading.Timer(seconds, fire)
    timer.daemon = True
    timer.start()


def kill_children_on_exit() -> None:
    """Put this process in a kill-on-close Job Object, so whatever a test leaves running (a
    mutant can break the code that stops a child) dies with us. Otherwise a leftover child
    keeps our output pipe open and Cosmic Ray waits for it until its HTTP request times out."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]  # fmt: skip

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]  # fmt: skip

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(k32.GetCurrentProcess()))


def main() -> int:
    if sys.platform == "win32":
        kill_children_on_exit()
    data = json.loads((STATE / "tests_by_line.json").read_text(encoding="utf-8"))
    path, lines = mutated_lines()
    by_line = data["files"].get(path, {})
    picked = sorted({t for n in lines for t in by_line.get(str(n), [])},
                    key=lambda t: data["seconds"][t])  # fmt: skip
    if not picked:
        print(f"NO TESTS RAN: nothing covers {path} lines {sorted(lines)}")
        return 0
    # The fastest tests up to a budget: Cosmic Ray's HTTP client gives up on a worker after
    # 5 minutes, and a line every GUI test runs would otherwise take them all.
    expected, kept = 0.0, []
    for t in picked:
        if kept and expected + data["seconds"][t] > BUDGET_S:
            break
        kept.append(t)
        expected += data["seconds"][t]
    if len(kept) < len(picked):
        print(f"(budget: the fastest {len(kept)} of {len(picked)} covering tests)")
    picked = kept
    watchdog(min(240, 60 + 4 * expected))  # hung: killed
    ids = [data["tests"][t] for t in picked]
    print(f"{path} lines {sorted(lines)}: {len(ids)} tests (~{expected:.0f} s)")
    code = pytest.main(["-x", "-q", "-p", "no:cacheprovider", *ids])
    if code == pytest.ExitCode.NO_TESTS_COLLECTED:
        print("NO TESTS RAN: the selected tests weren't collected")
        return 0
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
