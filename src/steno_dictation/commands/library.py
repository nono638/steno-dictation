"""What's been made, and ideas for more: ``steno list`` and ``steno ideas``."""

import argparse
from datetime import datetime
from pathlib import Path

from steno_dictation import layout, naming
from steno_dictation.commands.common import plain_failure, print_json, refuse

WIDTH = 118  # characters a table may take, so that a 120-column window doesn't wrap it
MAX_COLUMN = 24  # any column but the first; --json has the whole text
MIN_JOB = 14  # the job's name makes room for the first column: the path under it has it whole
MIN_FIRST = 24
INDENT = "    "


def positive(text: str) -> int:
    """An argparse type: 1, 2, 3, ..."""
    if not text.isdecimal() or not int(text):
        raise argparse.ArgumentTypeError(f"{text!r} isn't a whole number from 1 up")
    return int(text)


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def _print_table(headers: tuple, rows: list[tuple], paths: list[Path]) -> None:
    """The rows as columns, the first one cut to what fits; under each row its path, in quotes
    (the usual folders have spaces), ready to paste into another command."""
    rows = [tuple(" ".join(str(c).split()) for c in row) for row in rows]
    widths = [max(len(r[i]) for r in (headers, *rows)) for i in range(len(headers))]
    widths[1:] = [min(w, MAX_COLUMN) for w in widths[1:]]
    room = WIDTH - sum(widths[1:]) - 2 * len(widths[1:])
    if "Job" in headers[1:] and widths[0] > room:
        job = headers.index("Job")
        spare = min(widths[0] - room, max(widths[job] - MIN_JOB, 0))
        widths[job] -= spare
        room += spare
    widths[0] = min(widths[0], max(room, MIN_FIRST))

    def line(cells) -> str:
        return "  ".join(_cut(c, w).ljust(w) for c, w in zip(cells, widths, strict=True)).rstrip()

    print(line(headers))
    for row, path in zip(rows, paths, strict=True):
        print(line(row))
        print(f'{INDENT}"{path}"')


def _count(n: int, one: str) -> str:
    return f"{n} {one}{'s' * (n != 1)}"


def _found(text: str, *fields: str) -> bool:
    """Every word of ``text`` is in the fields (any case), as the app's search boxes work."""
    hay = " ".join(f or "" for f in fields).lower()
    return all(word in hay for word in text.lower().split())


# --- steno list ------------------------------------------------------------------------------
def _job_dirs(name: str | None) -> list[Path] | None:
    """The job folders, the one changed last first, or only the one called ``name`` (or its
    folder's path); None if there's no such job."""
    root = layout.jobs_dir()
    found = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    if name:
        wanted = Path(name).name.lower()
        found = [p for p in found if p.name.lower() == wanted]
        if not found:
            return None
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _pace(t) -> str:
    if t.passed is None:
        return "not checked"
    if t.max_dev_pct is None:
        return "on pace" if t.passed else "OFF PACE"
    return f"{'on pace, within' if t.passed else 'OFF PACE, up to'} {t.max_dev_pct:.1f}%"


def _heard(t) -> str:
    if t.wer is None:
        return "not checked"
    text = f"{_heard_percent(t):.1f}%"
    return f"{text}, check {_count(t.gaps, 'spot')}" if t.gaps else text


def _heard_percent(t) -> float | None:
    return None if t.wer is None else round(100 - 100 * t.wer, 1)


def _recordings(jobs: list[Path], search: str) -> list:
    from steno_dictation.service.results import list_takes

    return [t for job in jobs for t in list_takes(job) if _found(search, t.title, t.caption, t.job)]


def _list_recordings(jobs: list[Path], search: str, as_json: bool) -> int:
    takes = _recordings(jobs, search)
    if as_json:
        print_json([_recording_json(t) for t in takes])
        return len(takes)
    if takes:
        rows = []
        for t in takes:
            wpm = t.wpm if t.wpm is not None else t.target_wpm
            counted = "NCRA" if t.method == "syllabic" else "actual"
            speed = f"{wpm:.0f} {counted}" if wpm is not None else "?"
            rows.append((t.title, t.job, speed, t.duration_text, _pace(t), _heard(t)))
        _print_table(("Recording", "Job", "WPM", "Length", "Pace check", "Words heard"), rows,
                     [t.folder for t in takes])  # fmt: skip
        print(f"{_count(len(takes), 'recording')}. The folder under each one is what steno grade, "
              "check, pictures, video, mp3,\nand youtube take.")  # fmt: skip
    return len(takes)


def _recording_json(t) -> dict:
    files = layout.Take(t.folder)

    def there(path: Path) -> Path | None:
        return path if path.is_file() else None

    return {
        "title": t.title, "job": t.job, "name": t.name, "caption": t.caption,
        "wpm": t.wpm, "target_wpm": t.target_wpm, "speech_wpm": t.speech_wpm,
        "method": t.method, "words": t.words, "duration_s": t.duration_s,
        "on_pace": t.passed, "max_off_pace_percent": t.max_dev_pct,
        "words_heard_percent": _heard_percent(t), "spots_to_check": t.gaps,
        "folder": t.folder, "wav": files.wav, "mp3": there(files.mp3), "video": t.video,
        "answer_key": there(files.answer_key), "script": there(files.script),
    }  # fmt: skip


def _script_files(jobs: list[Path]) -> list[tuple[Path, str]]:
    """Each script of these jobs and where it is: "scripts", "recordings" (written for that one
    recording), or "earlier" (moved aside by a later run). A recording's copy of a script that's
    listed already isn't another script."""
    from steno_dictation.jobs import is_copy
    from steno_dictation.service.scripts import script_folders

    by_job: dict[str, list[tuple[Path, str]]] = {job.name: [] for job in jobs}
    root = layout.jobs_dir()
    for folder in script_folders(root):
        job, place = folder.relative_to(root).parts[:2]
        if job in by_job:
            where = "earlier" if place == layout.EARLIER else "scripts"
            by_job[job].append((folder / layout.SCRIPT, where))
    for job in jobs:
        found = by_job[job.name]
        seen = {f.read_bytes() for f, where in found if where == "scripts"}
        recordings = layout.recordings_dir(job)
        for folder in sorted(recordings.iterdir()) if recordings.is_dir() else []:
            own = layout.Take(folder)
            if not own.script.is_file() or is_copy(own):
                continue
            text = own.script.read_bytes()
            if text not in seen:  # (older versions didn't mark their copies)
                seen.add(text)
                found.append((own.script, "recordings"))
        order = ("scripts", "recordings", "earlier")
        found.sort(key=lambda f: order.index(f[1]))  # (stable: by name within each)
    return [f for job in jobs for f in by_job[job.name]]


def _script_json(script: Path, where: str) -> dict:
    from steno_dictation.pipeline.script import parse_script

    meta = layout.read_json(layout.script_meta(script))
    category = meta.get("category") or ""
    if not category:
        text = script.read_text(encoding="utf-8-sig", errors="replace")
        category = layout.category_of(parse_script(text).speakers)
    words = meta.get("words")
    return {
        "name": script.parent.name,
        "job": script.relative_to(layout.jobs_dir()).parts[0],
        "topic": meta.get("topic") or "",
        "caption": meta.get("caption") or "",
        "category": category,
        "words": words if isinstance(words, (int, float)) else None,
        "written": datetime.fromtimestamp(script.stat().st_mtime).isoformat(timespec="seconds"),
        "where": where,
        "folder": script.parent,
        "script": script,
    }


def _scripts(jobs: list[Path], search: str) -> list[dict]:
    rows = [_script_json(script, where) for script, where in _script_files(jobs)]
    return [r for r in rows if _found(search, r["name"], r["job"], r["topic"], r["caption"],
                                      _kind(r["category"]))]  # fmt: skip


def _kind(category: str) -> str:
    return naming.KINDS.get(category, category)


def _list_scripts(jobs: list[Path], search: str, as_json: bool) -> int:
    found = _scripts(jobs, search)
    if as_json:
        print_json(found)
        return len(found)
    if found:
        rows = [(s["topic"] or s["caption"] or "(no topic saved)",
                 s["name"] + (" (earlier)" if s["where"] == "earlier" else ""), s["job"],
                 _kind(s["category"]), "?" if s["words"] is None else f"{s['words']:,.0f}",
                 s["written"][:16].replace("T", " "))
                for s in found]  # fmt: skip
        _print_table(("Topic", "Script", "Job", "Type", "Words", "Written"), rows,
                     [s["script"] for s in found])  # fmt: skip
        print(f"{_count(len(found), 'script')}. Record one: "
              'steno take "<the file under it>" --wpm 225')  # fmt: skip
    return len(found)


def _list_jobs(jobs: list[Path], search: str, as_json: bool) -> int:
    from steno_dictation.service.results import list_takes

    found, by_job = [], {}
    for s in _scripts(jobs, ""):
        by_job.setdefault(s["job"], []).append(s)
    for job in jobs:
        takes, scripts = list_takes(job), by_job.get(job.name, [])
        about = [t.title for t in takes] + [s["topic"] or s["caption"] for s in scripts]
        if not _found(search, job.name, *about):
            continue
        job_file = job / layout.JOB_FILE
        found.append({
            "name": job.name,
            "scripts": sum(s["where"] != "earlier" for s in scripts),
            "earlier_scripts": sum(s["where"] == "earlier" for s in scripts),
            "recordings": len(takes),
            "off_pace": sum(t.passed is False for t in takes),
            "videos": sum(t.video is not None for t in takes),
            "changed": datetime.fromtimestamp(job.stat().st_mtime).isoformat(timespec="seconds"),
            "folder": job,
            "job_file": job_file if job_file.is_file() else None,
        })  # fmt: skip
    if as_json:
        print_json(found)
    elif found:
        rows = [(j["name"], j["scripts"], j["recordings"], j["off_pace"] or "", j["videos"],
                 j["changed"][:16].replace("T", " ")) for j in found]  # fmt: skip
        _print_table(("Job", "Scripts", "Recordings", "Off pace", "Videos", "Changed"), rows,
                     [j["folder"] for j in found])  # fmt: skip
        print(f"{_count(len(found), 'job')}. See inside one: steno list recordings --job <job>")
    return len(found)


LISTS = {"recordings": _list_recordings, "scripts": _list_scripts, "jobs": _list_jobs}


@plain_failure
def cmd_list(args) -> int:
    jobs = _job_dirs(args.job)
    if jobs is None:
        refuse(f"There's no job called {args.job}. See them all: steno list jobs")
        return 1
    if not LISTS[args.what](jobs, args.search, args.json) and not args.json:
        if args.search:
            print(f"No {args.what} match {args.search!r}.")
        else:
            print(f"No {args.what} yet" + (f" in {jobs[0].name}." if args.job else
                  '. Make some: steno make --idea "..." (steno ideas has topics).'))  # fmt: skip
    return 0


# --- steno ideas -----------------------------------------------------------------------------
@plain_failure
def cmd_ideas(args) -> int:
    import random
    from dataclasses import asdict

    from steno_dictation.generate import inspirations

    found = inspirations.choose(args.tone, args.category, args.search)
    if args.random:
        found = random.sample(found, min(args.random, len(found)))
    if args.json:
        print_json([asdict(i) for i in found])
        return 0
    if not found:
        print("No ideas match. Try fewer words, or leave out --category or --tone.")
        return 0
    for i in found:
        # the idea stays on one line: wrapped, it couldn't be copied into --idea in one piece
        print(f"{i.title}  ({_kind(i.category)}, {inspirations.TONE_LABELS[i.tone].lower()})\n"
              f"{INDENT}{i.idea}")  # fmt: skip
    print(f'{_count(len(found), "idea")}. Use one: steno make --idea "<its text>"')
    return 0


def add(sub) -> None:
    ls = sub.add_parser(
        "list", help="list what's been made: recordings, scripts, or jobs",
        description="What's been made, with the folder or file that other commands take.",
    )  # fmt: skip
    ls.add_argument("what", nargs="?", choices=tuple(LISTS), default="recordings",
                    help="what to list (default: recordings)")  # fmt: skip
    ls.add_argument("--job", metavar="NAME", help="only this job's")
    ls.add_argument("--search", metavar="TEXT", default="", help="only those with every one of "
                    "these words in their name, topic, or job")  # fmt: skip
    ls.add_argument("--json", action="store_true", help="everything known about each, for scripts")
    ls.set_defaults(func=cmd_list)

    ide = sub.add_parser(
        "ideas", help="ready-made topics to write a script from",
        description="Ready-made topics (the app's Browse ideas and Surprise me). Copy one into "
        'steno make --idea "..." or steno generate --idea "...".',
    )  # fmt: skip
    ide.add_argument("--category", choices=("qa", "jury_charge", "literary"),
                     help="only this type of dictation")  # fmt: skip
    ide.add_argument("--tone", choices=("zany", "classic"), help="zany (called Fun in the app) "
                     "or classic (like exam material)")  # fmt: skip
    ide.add_argument("--search", metavar="TEXT", default="", help="only those with every one of "
                     'these words, e.g. "patent expert"')  # fmt: skip
    ide.add_argument("--random", metavar="N", type=positive, nargs="?", const=1,
                     help="pick N of them at random (default 1)")  # fmt: skip
    ide.add_argument("--json", action="store_true", help="the same as data, for scripts")
    ide.set_defaults(func=cmd_ideas)
