"""Program-wide mutation testing with Cosmic Ray (2026-11-01).

    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py prepare --workers 12
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py baseline   # full suite in a worktree
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py coverage   # which test runs which line
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py map        # coverage contexts -> tests
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py init [--module src/steno_dictation/x]
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py run [--workers N]   # resumable
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py report     # survivors.md (+ errors)
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py tests src/steno_dictation/x.py 100-120
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py check src/steno_dictation/x.py \\
        --lines 100-120 --tests tests/test_x.py --slot v2 [--errors]   # do new tests kill them?
    .\\scripts\\uv.ps1 run python scripts/mutation/sweep.py clean      # remove the worktrees

`baseline` and `coverage` run one test file per process, several at a time (--parts). `coverage`
does the same as `.\\scripts\\uv.ps1 run pytest --cov --cov-context=test`, which also works.

Cosmic Ray mutates files in place, so it never touches this checkout: each worker is an HTTP
worker in its own git worktree under .cache/mutation/workers (HEAD plus the uncommitted changes),
importing that worktree's src/. For each mutant, scripts/mutation/run_tests.py runs only the
tests whose coverage context includes the mutated lines. Mutants on lines no test runs are
skipped and reported as uncovered, along with operators that only make noise here (see
EXCLUDED_OPERATORS). Everything is CPU-only: tests never reach real models (tests/conftest.py).
"""

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".cache" / "mutation"
WORKERS = STATE / "workers"
CONFIG = STATE / "cosmic-ray-all.toml"  # per session name: --name
SESSION = STATE / "session-all.sqlite"
MAP = STATE / "tests_by_line.json"
JUNIT = STATE / "baseline-junit.xml"
COVERAGE = ROOT / ".cache" / "coverage" / "coverage.sqlite"
PORT = 9870
CR = Path(sys.executable).with_name("cosmic-ray.exe")

EXCLUDED_OPERATORS = [
    # bitwise and shift operators: Qt flags and set unions here; swapping them is noise
    r"core/ReplaceBinaryOperator_(BitOr|BitAnd|BitXor|LShift|RShift)_",
    r"core/ReplaceBinaryOperator_\w+_(Pow|Mod|BitOr|BitAnd|BitXor|LShift|RShift)$",
    r"core/ReplaceBinaryOperator_(Add|Sub|Mul|Mod|Pow)_FloorDiv$",  # keep / <-> //
    # == <-> is on values, and is <-> ordering (a TypeError on None): noise, not test gaps
    r"core/ReplaceComparisonOperator_(Eq|NotEq|Lt|LtE|Gt|GtE)_(Is|IsNot)$",
    r"core/ReplaceComparisonOperator_(Is|IsNot)_(Eq|NotEq|Lt|LtE|Gt|GtE)$",
    r"core/ReplaceUnaryOperator_.*Invert",
    r"core/ReplaceUnaryOperator_UAdd_",
    r"core/ReplaceUnaryOperator_USub_Not$",
    r"core/Variable(Replacer|Inserter)$",  # random renames: mostly crashes or equivalents
]
# in the GUI, numbers are pixel sizes and decorators are Qt slots
GUI_SKIP = re.compile(r"core/(NumberReplacer|RemoveDecorator)$")


def sh(cmd: list, **kw) -> subprocess.CompletedProcess:
    import os

    env = {**os.environ, "PYTHONUTF8": "1"}  # Cosmic Ray's filters read sources as the locale's
    return subprocess.run([str(c) for c in cmd], check=True, text=True, env=env, **kw)


def workers() -> list[Path]:
    return sorted(p for p in WORKERS.glob("w*") if p.is_dir())


# --- prepare ----------------------------------------------------------------------------------
def prepare(n: int) -> None:
    """Worktrees at HEAD plus this checkout's uncommitted changes, with a pristine copy of src/."""
    WORKERS.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        wt = WORKERS / f"w{i:02d}"
        if not wt.exists():
            make_worktree(wt)
            print(f"prepared {wt}")
    if MAP.exists():
        copy_map()


def make_worktree(wt: Path) -> None:
    def git_lines(*args) -> list[str]:
        return sh(["git", "-C", ROOT, *args], capture_output=True).stdout.splitlines()

    changed = git_lines("diff", "HEAD", "--name-only", "--diff-filter=d")
    deleted = git_lines("diff", "HEAD", "--name-only", "--diff-filter=D")
    untracked = git_lines("ls-files", "--others", "--exclude-standard")
    wt.parent.mkdir(parents=True, exist_ok=True)
    sh(["git", "-C", ROOT, "worktree", "add", "--detach", "--quiet", wt, "HEAD"])
    for rel in changed + untracked:  # copied, not patched: line endings vary by file
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, wt / rel)
    for rel in deleted:
        (wt / rel).unlink(missing_ok=True)
    pristine = wt / ".mutation" / "pristine"
    for f in (wt / "src").rglob("*.py"):
        dest = pristine / f.relative_to(wt)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
    for rel in linked():
        import _winapi

        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        _winapi.CreateJunction(str(ROOT / rel), str(wt / rel))


# --- check ------------------------------------------------------------------------------------
def check(file: str, lines: str, tests: list[str], slot: str, errors: bool = False) -> None:
    """Re-try a file's surviving mutants (or, with errors, the ones the sweep couldn't finish)
    against the given tests, in a worktree of its own (this checkout's current src/ and
    tests/), to see whether new tests kill them."""
    from cosmic_ray.mutating import use_mutation
    from cosmic_ray.plugins import get_operator
    from cosmic_ray.work_db import WorkDB, use_db
    from cosmic_ray.work_item import TestOutcome, WorkerOutcome

    wt = STATE / "verify" / slot
    if not wt.exists():
        make_worktree(wt)
    for sub in ("src", "tests"):
        shutil.copytree(ROOT / sub, wt / sub, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))  # fmt: skip
    lo, _, hi = lines.partition("-")
    lo, hi = int(lo or 1), int(hi or lo or 10**9)
    target = Path(file).as_posix()
    swept = WORKERS / "w01" / ".mutation" / "pristine" / target
    if (ROOT / target).read_bytes() != swept.read_bytes():
        print("warning: the file changed since the sweep; mutant positions may have moved")
    items = []
    for session in sorted(STATE.glob("session-*.sqlite")):
        with use_db(str(session), WorkDB.Mode.open) as db:
            for item, result in db.completed_work_items:
                m = item.mutations[0]
                wanted = (result.worker_outcome in (WorkerOutcome.ABNORMAL, WorkerOutcome.EXCEPTION)
                          if errors else result.test_outcome == TestOutcome.SURVIVED)  # fmt: skip
                at = Path(m.module_path).as_posix() == target and lo <= m.start_pos[0] <= hi
                if at and wanted:
                    items.append(m)
    killed = 0
    for m in sorted(items, key=lambda m: (m.start_pos, m.operator_name)):
        with use_mutation(wt / target, get_operator(m.operator_name)(), m.occurrence) as (_, new):
            if new is None:
                print(f"line {m.start_pos[0]} {m.operator_name}: no longer applies")
                continue
            # output to a file: a test's leftover child process would hold a pipe open
            log = wt / ".mutation" / "check.log"
            start = time.monotonic()
            with open(log, "wb") as out:
                proc = subprocess.Popen([sys.executable, "-m", "pytest", "-x", "-q", "-p",
                                         "no:cacheprovider", *tests], cwd=wt, env=worker_env(wt),
                                        stdout=out, stderr=subprocess.STDOUT)  # fmt: skip
                try:
                    dead = proc.wait(timeout=300) != 0
                    how = "killed" if dead else "SURVIVED"
                except subprocess.TimeoutExpired:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                   capture_output=True)  # fmt: skip
                    proc.wait()
                    dead, how = True, "killed (timed out)"
        killed += dead
        print(f"line {m.start_pos[0]} {m.operator_name}: {how} ({time.monotonic() - start:.0f} s)")
    print(f"{killed}/{len(items)} survivors now killed")


def restore() -> None:
    """Put back any mutant a stopped run left in a worktree (its worker died mid-test)."""
    for wt in workers():
        pristine = wt / ".mutation" / "pristine"
        for old in pristine.rglob("*.py"):
            new = wt / old.relative_to(pristine)
            if new.read_bytes() != old.read_bytes():
                shutil.copy2(old, new)
                print(f"restored {new.relative_to(WORKERS)}")


def linked() -> list[Path]:
    """Read-only data the tests look at, linked into each worktree: the WordNet data and the
    engine environments (tests check that engines are installed; conftest stops real use)."""
    found = [Path(".cache/wn")] + [p.relative_to(ROOT) for p in ROOT.glob("engines/*/.venv")]
    return [p for p in found if (ROOT / p).is_dir()]


def clean() -> None:
    for wt in workers() + sorted(p for p in (STATE / "verify").glob("*") if p.is_dir()):
        # unlink first: a recursive delete would follow the link. By what's there, not by name:
        # mutated installer code renames them (".venv.old-...", 2026-12-31)
        for link in [wt / rel for rel in linked()] + list(wt.glob("engines/*/.venv*")):
            if link.is_junction():
                link.rmdir()  # removes the link only, never what it points to
        sh(["git", "-C", ROOT, "worktree", "remove", "--force", wt])
        print(f"removed {wt}")
    sh(["git", "-C", ROOT, "worktree", "prune"])


def worker_env(wt: Path) -> dict:
    import os

    env = dict(os.environ)
    env["PYTHONPATH"] = str(wt / "src")  # the worktree's (mutated) package, not this checkout's
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


# --- baseline ---------------------------------------------------------------------------------
def run_files(wt: Path, parts: int, args: list[str], out: Path, coverage: bool = False) -> list:
    """Every test file in its own pytest process, ``parts`` at a time, biggest first; each one's
    junit.xml, log, and coverage data go to ``out``. Returns the files that didn't pass."""
    from concurrent.futures import ThreadPoolExecutor

    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    files = sorted((wt / "tests").glob("test_*.py"), key=lambda f: -f.stat().st_size)

    def one(f: Path) -> tuple[str, int]:
        env = worker_env(wt)
        if coverage:
            env["COVERAGE_FILE"] = str(out / f"{COVERAGE.name}.{f.stem}")  # as combine expects
        with open(out / f"{f.stem}.log", "wb") as log:
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                f"--junitxml={out / f.stem}.xml", *args, f"tests/{f.name}"],
                               cwd=wt, env=env, stdout=log, stderr=subprocess.STDOUT)  # fmt: skip
        print(f"{f.name}: {'passed' if r.returncode in (0, 5) else 'FAILED'}", flush=True)
        return f.name, r.returncode  # 5: only tests that are deselected (gpu)

    with ThreadPoolExecutor(parts) as pool:
        return [name for name, code in pool.map(one, files) if code not in (0, 5)]


def baseline(parts: int) -> None:
    """The whole suite in the first worktree: proves the worktree works, and times every test."""
    out = STATE / "baseline"
    bad = run_files(workers()[0], parts, [], out)
    root = ET.Element("testsuites")
    for f in sorted(out.glob("*.xml")):
        root.extend(ET.parse(f).getroot().iter("testsuite"))
    ET.ElementTree(root).write(JUNIT, encoding="utf-8")
    failed = [n for n, (_, ok) in junit_results().items() if not ok]
    print(f"baseline: {len(junit_results())} tests; files that didn't pass: {bad or 'none'}; "
          f"failing tests (left out of the map): {failed or 'none'}")  # fmt: skip


def coverage(parts: int) -> None:
    """Which test runs which line, measured in this checkout, for ``map``."""
    out = STATE / "coverage-parts"
    bad = run_files(ROOT, parts, ["--cov", "--cov-context=test", "--cov-report="], out, True)
    COVERAGE.parent.mkdir(parents=True, exist_ok=True)
    COVERAGE.unlink(missing_ok=True)
    sh([sys.executable, "-m", "coverage", "combine", f"--data-file={COVERAGE}", out], cwd=ROOT)
    print(f"coverage: files that didn't pass: {bad or 'none'} -> {COVERAGE}")


def junit_results() -> dict[str, tuple[float, bool]]:
    out = {}
    for case in ET.parse(JUNIT).getroot().iter("testcase"):
        file = case.get("file") or case.get("classname", "").replace(".", "/") + ".py"
        node = f"{file}::{case.get('name')}"
        ok = not any(c.tag in ("failure", "error") for c in case)
        out[node] = (float(case.get("time") or 0.0), ok)
    return out


# --- map --------------------------------------------------------------------------------------
def build_map() -> None:
    """Per source line, the tests that run it (from pytest-cov's per-test contexts).

    A multi-line statement maps to its first line. Lines that only run at import time (a def's
    decorators and default arguments, class bodies, module constants) take the tests that run
    the function's body, or else every test that runs the file."""
    from coverage import CoverageData
    from coverage.parser import PythonParser

    times = junit_results()
    data = CoverageData(str(COVERAGE))
    data.read()
    tests: list[str] = []
    index: dict[str, int] = {}

    def tid(ctx: str) -> int | None:
        node = ctx.rsplit("|", 1)[0].replace("\\", "/")
        if not node or node not in times or not times[node][1]:
            return None  # import time, or a test that failed in the baseline
        if node not in index:
            index[node] = len(tests)
            tests.append(node)
        return index[node]

    files: dict[str, dict[str, list[int]]] = {}
    for measured in data.measured_files():
        rel = Path(measured).as_posix()
        path = ROOT / rel
        if not rel.startswith("src/") or not path.exists():
            continue
        ctx = data.contexts_by_lineno(measured)
        per_line = {n: {t for c in cs if (t := tid(c)) is not None} for n, cs in ctx.items()}
        parser = PythonParser(filename=str(path))
        parser.parse_source()
        n_lines = len(path.read_text(encoding="utf-8").splitlines())
        whole_file = set().union(*per_line.values()) if per_line else set()
        lines: dict[int, set[int]] = {}
        for n in range(1, n_lines + 1):
            first = parser.first_line(n)
            got = per_line.get(first, set()) | per_line.get(n, set())
            if got:
                lines[n] = got
        import_time = {n for n, cs in ctx.items() if cs and not per_line.get(n)}
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                head = range(min([node.lineno, *(d.lineno for d in node.decorator_list)]),
                             node.body[0].lineno)  # fmt: skip
                body = set().union(
                    *(lines.get(n, set()) for n in range(node.body[0].lineno, node.end_lineno + 1))
                )
                for n in head:
                    if not lines.get(n) and body:
                        lines[n] = body
        for n in range(1, n_lines + 1):  # the rest of import time: every test that runs the file
            if not lines.get(n) and parser.first_line(n) in import_time and whole_file:
                lines[n] = whole_file
        # A module imported during a test has its top-level lines credited to that one test, which
        # tells nothing about who uses them (RUN_LOGS's mutants "survived" that way, 2026-11-07).
        in_a_function = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                in_a_function.update(range(node.body[0].lineno, node.end_lineno + 1))
        for n in lines:
            if n not in in_a_function:
                lines[n] = lines[n] | whole_file
        files[rel] = {str(n): sorted(ts) for n, ts in lines.items() if ts}
    seconds = [times[t][0] + 0.01 for t in tests]
    MAP.write_text(json.dumps({"tests": tests, "seconds": seconds, "files": files}),
                   encoding="utf-8")  # fmt: skip
    print(f"map: {len(tests)} tests, {len(files)} files -> {MAP}")
    copy_map()


def copy_map() -> None:
    """The map, and the current test command, into every worktree."""
    for wt in workers():
        (wt / ".mutation").mkdir(exist_ok=True)
        shutil.copy2(MAP, wt / ".mutation" / "tests_by_line.json")
        shutil.copy2(ROOT / "scripts/mutation/run_tests.py", wt / "scripts/mutation/run_tests.py")


# --- init -------------------------------------------------------------------------------------
def write_config(module: str, exclude: list[str]) -> None:
    python = Path(sys.executable).as_posix()
    urls = ", ".join(f'"http://localhost:{PORT + i}"' for i in range(len(workers())))
    ops = ",\n    ".join(json.dumps(o) for o in EXCLUDED_OPERATORS)
    CONFIG.write_text(
        f"""[cosmic-ray]
module-path = "{module}"
timeout = 1800.0
excluded-modules = {json.dumps(exclude)}
test-command = '"{python}" scripts/mutation/run_tests.py'

[cosmic-ray.distributor]
name = "http"

[cosmic-ray.distributor.http]
worker-urls = [{urls}]

[cosmic-ray.filters.operators-filter]
exclude-operators = [
    {ops}
]
""",
        encoding="utf-8",
    )


def init(module: str, exclude: list[str]) -> None:
    from cosmic_ray.work_db import WorkDB, use_db
    from cosmic_ray.work_item import WorkerOutcome, WorkResult

    write_config(module, exclude)
    SESSION.unlink(missing_ok=True)
    sh([CR, "init", CONFIG, SESSION], cwd=ROOT)
    sh([CR.with_name("cr-filter-operators.exe"), SESSION, CONFIG], cwd=ROOT)
    sh([CR.with_name("cr-filter-pragma.exe"), SESSION], cwd=ROOT)
    data = json.loads(MAP.read_text(encoding="utf-8"))
    uncovered, gui, cost, pending = [], [], 0.0, 0
    with use_db(str(SESSION), WorkDB.Mode.open) as db:
        for item in list(db.pending_work_items):
            m = item.mutations[0]
            rel = Path(m.module_path).as_posix()
            if rel.startswith("src/steno_dictation/gui/") and GUI_SKIP.match(m.operator_name):
                gui.append(item.job_id)
                continue
            by_line = data["files"].get(rel, {})
            picked = {t for n in range(m.start_pos[0], m.end_pos[0] + 1)
                      for t in by_line.get(str(n), [])}  # fmt: skip
            if not picked:
                uncovered.append(item.job_id)
                continue
            pending += 1
            cost += 1.0 + sum(data["seconds"][t] for t in picked)
        if gui:
            db.set_multiple_results(
                gui,
                WorkResult(
                    output="Filtered: GUI numbers/decorators", worker_outcome=WorkerOutcome.SKIPPED
                ),
            )
        if uncovered:
            db.set_multiple_results(
                uncovered,
                WorkResult(
                    output="Filtered: no test covers it", worker_outcome=WorkerOutcome.SKIPPED
                ),
            )
        total = db.num_work_items
    n = max(1, len(workers()))
    print(
        f"{total} mutants: {pending} to test, {len(uncovered)} uncovered, {len(gui)} GUI "
        f"numbers/decorators, the rest filtered operators. Worst case (every mutant "
        f"survives) ~{cost / n / 3600:.1f} h on {n} workers."
    )


# --- run --------------------------------------------------------------------------------------
def run(limit: int = 0) -> None:
    from cosmic_ray.work_db import WorkDB, use_db

    from steno_dictation import awake

    awake.start()  # hours of work: Windows drops the request when this process ends
    copy_map()
    restore()
    pool = workers()[:limit] if limit else workers()  # fewer workers: less timing noise
    urls = ", ".join(f'"http://localhost:{PORT + i}"' for i in range(len(pool)))
    CONFIG.write_text(re.sub(r"worker-urls = \[.*\]", f"worker-urls = [{urls}]",
                             CONFIG.read_text(encoding="utf-8")), encoding="utf-8")  # fmt: skip
    procs = []
    log_dir = STATE / "logs"
    log_dir.mkdir(exist_ok=True)
    try:
        for i, wt in enumerate(pool):
            log = open(log_dir / f"{wt.name}.log", "a", encoding="utf-8")  # noqa: SIM115
            procs.append(subprocess.Popen([str(CR), "http-worker", "--port", str(PORT + i)],
                                          cwd=wt, env=worker_env(wt), stdout=log,
                                          stderr=subprocess.STDOUT))  # fmt: skip
        time.sleep(5)
        execute = subprocess.Popen([str(CR), "exec", str(CONFIG), str(SESSION)], cwd=ROOT)
        while execute.poll() is None:
            time.sleep(60)
            with use_db(str(SESSION), WorkDB.Mode.open) as db:
                done, total = db.num_results, db.num_work_items
            print(f"{time.strftime('%H:%M')} {done}/{total} done", flush=True)
        print(f"exec finished with {execute.returncode}")
    finally:
        for p in procs:
            p.kill()


def covering(file: str, lines: str) -> None:
    """The tests that ran the given lines in the baseline, fastest first, with their seconds."""
    data = json.loads(MAP.read_text(encoding="utf-8"))
    lo, _, hi = lines.partition("-")
    by_line = data["files"].get(Path(file).as_posix(), {})
    found = {t for n in range(int(lo), int(hi or lo) + 1) for t in by_line.get(str(n), [])}
    for t in sorted(found, key=lambda t: data["seconds"][t]):
        print(f"{data['tests'][t]}  {data['seconds'][t]:.1f} s")
    print(f"{len(found)} tests, {sum(data['seconds'][t] for t in found):.0f} s in all")


# --- report -----------------------------------------------------------------------------------
def report(known: list[str]) -> None:
    """Every session's results in one survivors.md; with earlier sweeps' survivors.md files
    (``known``), the survivors that aren't in them also go to fresh-survivors.md."""
    from collections import Counter, defaultdict

    stats: dict[str, Counter] = defaultdict(Counter)
    survivors: dict[str, list] = defaultdict(list)
    for session in sorted(STATE.glob("session-*.sqlite")):
        report_session(session, stats, survivors)
    _write_report(stats, survivors)
    if known:
        _write_fresh([Path(k) for k in known])


def _survivor_keys(report: Path) -> list[tuple[str, str, str]]:
    """(file, the change without its line number and flag, the report's line) per survivor."""
    rel, out = "", []
    for text in report.read_text(encoding="utf-8").splitlines():
        if text.startswith("## "):
            rel = text[3:]
        elif m := re.match(r"- line \d+ (`\S+`).*?: (`.*)", text):
            out.append((rel, f"{m[1]} {m[2]}", text))
    return out


def _write_fresh(known: list[Path]) -> None:
    seen = {(rel, change) for k in known for rel, change, _ in _survivor_keys(k)}
    fresh: dict[str, list[str]] = {}
    for rel, change, text in _survivor_keys(STATE / "survivors.md"):
        if (rel, change) not in seen:
            fresh.setdefault(rel, []).append(text)
    out = STATE / "fresh-survivors.md"
    parts = [f"## {rel}\n\n" + "\n".join(lines) + "\n" for rel, lines in fresh.items()]
    out.write_text("\n".join(parts), encoding="utf-8")
    print(f"{sum(map(len, fresh.values()))} not in earlier reports -> {out}")


def report_session(session: Path, stats, survivors) -> None:
    from cosmic_ray.work_db import WorkDB, use_db
    from cosmic_ray.work_item import TestOutcome, WorkerOutcome

    with use_db(str(session), WorkDB.Mode.open) as db:
        for item, result in db.completed_work_items:
            m = item.mutations[0]
            rel = Path(m.module_path).as_posix()
            if result.worker_outcome == WorkerOutcome.SKIPPED:
                kind = "uncovered" if "no test" in (result.output or "") else "filtered"
            elif result.worker_outcome != WorkerOutcome.NORMAL:
                kind = "error"  # listed with the survivors: check --errors re-tries them
                survivors[rel].append(
                    (
                        m.start_pos[0],
                        m.operator_name,
                        result.diff,
                        f" (ERROR: {result.worker_outcome.value})",
                    )
                )
            elif result.test_outcome == TestOutcome.SURVIVED:
                kind = "survived"
                out = result.output or ""
                flag = (" (NO TESTS RAN)" if "NO TESTS RAN" in out
                        else " (budget: some covering tests not run)" if "budget:" in out
                        else "")  # fmt: skip
                survivors[rel].append((m.start_pos[0], m.operator_name, result.diff, flag))
            elif result.test_outcome == TestOutcome.KILLED:
                kind = "killed"
            else:
                kind = "incompetent"
            stats[rel][kind] += 1


def _write_report(stats, survivors) -> None:
    from collections import Counter

    total = sum(stats.values(), Counter())
    tested = total["killed"] + total["survived"]
    lines = ["# Mutation survivors", "",
             f"Tested {tested}: killed {total['killed']}, survived {total['survived']} "
             f"({100 * total['killed'] / max(tested, 1):.1f}% killed). Uncovered "
             f"{total['uncovered']}, filtered {total['filtered']}, errors {total['error']}, "
             f"incompetent {total['incompetent']}.", "",
             "| File | Killed | Survived | Score |", "|---|---|---|---|"]  # fmt: skip
    for rel, c in sorted(stats.items(), key=lambda kv: -kv[1]["survived"]):
        t = c["killed"] + c["survived"]
        if t:
            lines.append(f"| {rel} | {c['killed']} | {c['survived']} | "
                         f"{100 * c['killed'] / t:.0f}% |")  # fmt: skip
    for rel in sorted(survivors, key=lambda r: -len(survivors[r])):
        lines += ["", f"## {rel}", ""]
        for line, op, diff, flag in sorted(survivors[rel], key=lambda s: s[:2]):
            changed = [d for d in (diff or "").splitlines()
                       if d[:1] in "+-" and not d.startswith(("+++", "---"))]  # fmt: skip
            lines.append(
                f"- line {line} `{op}`{flag}: " + " / ".join(f"`{d.strip()}`" for d in changed[:2])
            )
    out = STATE / "survivors.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:4]))
    print(f"-> {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--workers", type=int, default=12)
    for name in ("baseline", "coverage", "map", "run", "report", "clean"):
        sub.add_parser(name)
    sub.choices["report"].add_argument("--known", nargs="*", default=[], metavar="SURVIVORS.MD",
                                       help="earlier reports: list what isn't in them")  # fmt: skip
    for name in ("baseline", "coverage"):
        sub.choices[name].add_argument("--parts", type=int, default=8, help="files at a time")
    p = sub.add_parser("init")
    p.add_argument("--module", default="src/steno_dictation")
    p.add_argument("--exclude", nargs="*", default=[], help="globs: src/steno_dictation/gui/*")
    for name in ("init", "run"):
        sub.choices[name].add_argument("--name", default="all", help="session name")
    sub.choices["run"].add_argument("--workers", type=int, default=0, help="only the first N")
    p = sub.add_parser("check", help="re-try a file's survivors against the given tests")
    p.add_argument("file", help="src/steno_dictation/grading/grade.py")
    p.add_argument("--lines", default="", help="e.g. 100-120 (default: the whole file)")
    p.add_argument("--tests", nargs="+", required=True, help="test files or node ids")
    p.add_argument("--slot", default="v1", help="verification worktree (one per parallel user)")
    p.add_argument("--errors", action="store_true", help="re-try the sweep's errors instead")
    p = sub.add_parser("tests", help="the tests that cover a file's lines, fastest first")
    p.add_argument("file")
    p.add_argument("lines", help="e.g. 120 or 100-120")
    args = ap.parse_args()
    global CONFIG, SESSION
    if getattr(args, "name", None):
        CONFIG = STATE / f"cosmic-ray-{args.name}.toml"
        SESSION = STATE / f"session-{args.name}.sqlite"
    STATE.mkdir(parents=True, exist_ok=True)
    {"prepare": lambda: prepare(args.workers), "map": build_map,
     "baseline": lambda: baseline(args.parts), "coverage": lambda: coverage(args.parts),
     "init": lambda: init(args.module, args.exclude), "run": lambda: run(args.workers),
     "report": lambda: report(args.known), "clean": clean,
     "tests": lambda: covering(args.file, args.lines),
     "check": lambda: check(args.file, args.lines, args.tests, args.slot, args.errors),
     }[args.cmd]()  # fmt: skip


if __name__ == "__main__":
    main()
