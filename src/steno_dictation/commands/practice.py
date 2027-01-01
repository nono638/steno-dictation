"""Practice: ``steno grade`` and ``steno progress``."""

import argparse
import re
import sys
from datetime import date
from pathlib import Path

from steno_dictation import layout
from steno_dictation.commands.common import csv, plain_failure, print_json, refuse
from steno_dictation.commands.library import positive
from steno_dictation.commands.steps import recording_with

AUTO = "auto"  # instead of an answer key: find it (a folder really called that: ./auto)
MEDIA = {".mp3", ".mp4", ".wav"}  # these stand for the recording they belong to


# --- steno grade -----------------------------------------------------------------------------
def _find_recording(transcript: str) -> tuple:
    """The recording ``transcript`` was written from, the others that fit just as well, and
    whether it's surely the first one. Raises ``UserError`` if nothing clearly fits."""
    from steno_dictation.errors import UserError
    from steno_dictation.grading.match import MIN_WORDS, Candidate, Matcher, fingerprint
    from steno_dictation.service.results import list_all_takes

    takes = {str(t.folder): t for t in list_all_takes(layout.jobs_dir())}
    candidates = []
    for i, t in takes.items():
        files = layout.Take(t.folder)
        candidates.append(Candidate(i, files.answer_key, made=files.wav.stat().st_mtime))
    match = Matcher().find(transcript, candidates)
    if match:
        return takes[match.id], [takes[i] for i in match.same], match.sure
    if not takes:
        why = f"there are no recordings in {layout.jobs_dir()}"
    elif fingerprint(transcript).words < MIN_WORDS:
        why = f"it has fewer than {MIN_WORDS} words, too few to tell"
    else:
        why = f"it doesn't clearly match any of the {len(takes)} you've made"
    raise UserError(f"Can't find the recording this was written from: {why}. Nothing was graded. "
                    "Give the recording's folder (steno list shows them) or its answer key "
                    "instead of auto.")  # fmt: skip


def _grade_json(g, rec, scores: dict, mismatched: bool) -> dict:
    from dataclasses import asdict

    from steno_dictation.grading.grade import shown_accuracy

    return {
        "recording": asdict(rec),
        "accuracy": shown_accuracy(g.accuracy),
        "errors": g.errors,
        "errors_allowed": g.allowed,
        "words": g.words,
        "words_from": g.words_basis,
        "passed": g.passed,
        "preset": g.rules.preset,
        "rules": g.rules.to_dict(),
        "scores": scores,
        "errors_by_kind": g.by_kind(),
        "error_list": [
            {"n": m.n, "line": g.attempt.count("\n", 0, m.attempt_span[0]) + 1, "kind": m.kind,
             "expected": m.expected, "written": m.written, "note": m.note}
            for m in g.marks if m.counted
        ],
        "notes": g.notes,
        "probably_another_recording": mismatched,
    }  # fmt: skip


@plain_failure
def cmd_grade(args) -> int:
    from dataclasses import replace
    from datetime import datetime

    from steno_dictation.errors import UserError
    from steno_dictation.fileio import atomic_write_text
    from steno_dictation.grading import PRESETS, analyze, history, view
    from steno_dictation.grading.files import TRANSCRIPT_TYPES, decode_text, read_transcript

    page = Path(args.html) if args.html else None
    if page and page.suffix.lower() not in (".html", ".htm"):  # not over a transcript, say
        print(f"--html makes a web page: name it something.html, not {page.name}", file=sys.stderr)
        return 1
    rec, same, sure, src = None, [], True, Path(args.key)
    if args.key != AUTO:
        if src.suffix.lower() in MEDIA and not src.is_dir():
            found = recording_with(src.resolve())
            if not found:
                refuse(f"Can't tell which recording {src} belongs to. Give the recording's folder "
                       "(steno list shows them) or its answer key instead.")  # fmt: skip
                return 1
            src = found[0]
        if src.is_dir():
            rec = history.Recording.from_take(src)
        else:
            rec = history.Recording.from_key_file(src)
        if not Path(rec.key_file).is_file():
            print(f"no answer key at {rec.key_file}", file=sys.stderr)
            return 1
    if not Path(args.transcript).is_file():
        print(f"no transcript at {args.transcript}", file=sys.stderr)
        return 1
    try:
        transcript = read_transcript(Path(args.transcript))
        if rec is None:
            take, same, sure = _find_recording(transcript)
            rec = history.Recording.from_take(take.folder)
        # an answer key can be any text file; the app's own is UTF-8, another program's may not be
        key_file = Path(rec.key_file)
        known = key_file.suffix.lower() in TRANSCRIPT_TYPES
        key = read_transcript(key_file) if known else decode_text(key_file.read_bytes())
    except UserError as e:
        print(e, file=sys.stderr)
        return 1
    changes = {k: v for k, v in {
        "capitals": False if args.no_capitals else None,
        "punctuation": args.punctuation,
        "contractions": False if args.contractions_either_way else None,
        "numbers": True if args.numbers_must_match else None,
        "speakers": False if args.no_speakers else None,
        "names": False if args.any_attorney_name else None,
        "splits": False if args.splits_either_way else None,
        "pass_percent": args.pass_percent,
    }.items() if v is not None}  # fmt: skip
    rules = replace(PRESETS[args.preset], **changes)
    analysis = analyze(key, transcript, words=rec.words)
    g = analysis.grade(rules)
    scores = history.preset_scores(analysis, rules.pass_percent)
    data = _grade_json(g, rec, scores, analysis.mismatched)
    if not args.json:
        if args.key == AUTO:
            print(f"Found the recording: {rec.title} ({rec.job})\n  {rec.folder}")
            if same:
                print("It could also be one of these. If you wrote from one of them, give its "
                      "folder instead of auto:")  # fmt: skip
                for t in same:
                    print(f"  {t.title} ({t.job})\n    {t.folder}")
            print()
        print(view.text(g, rec.title))
        print(view.scores_text(scores))
    now = datetime.now()
    html = view.html_page(g, rec.title, now)
    if page:  # before saving: if it can't be written, trying again mustn't save it twice
        atomic_write_text(page, html)
        data["html"] = page.resolve()
        if not args.json:
            print(f"marked transcript: {page.resolve()}")
    if args.save and sure:
        attempt = history.save(g, transcript, rec, html, now, analysis=analysis)
        data["saved"] = attempt.folder
        if not args.json:
            print(f"saved: {attempt.folder}")
    if args.json:
        if args.key == AUTO:
            data["fits_just_as_well"] = [
                {"title": t.title, "job": t.job, "folder": t.folder} for t in same
            ]
        print_json(data)
    if args.save and not sure:
        refuse("Not saved to your progress: more than one recording fits, and it can't be told "
               "which you wrote from. To save it, give its folder instead of auto.")  # fmt: skip
        return 1
    return 0 if g.passed else 2


# --- steno progress --------------------------------------------------------------------------
ACTIONS = {"export", "show", "edit", "delete"}
_ID_LIKE = re.compile(r"\d{4}-\d\d-\d\d")


def _slug(text: str) -> str:
    """An ID without what makes it awkward to type: "2026-11-01 143005 200wpm Q&A" ->
    "2026-11-01-143005-200wpm-q-a"."""
    return re.sub(r"[\W_]+", "-", text).strip("-").casefold()


def _resolve(ids: list[str]) -> list:
    """The saved attempts these IDs (whole, their beginning, or the attempt's folder) mean, each
    once. Raises ``UserError`` before anything is done if one is unknown or could be several."""
    from steno_dictation.errors import UserError
    from steno_dictation.grading import history

    rows, found = history.attempts(), []
    for text in ids:
        name = text.strip().rstrip("/\\")
        folder = Path(name).resolve()  # "saved: <folder>" may be pasted whole
        if name and folder.parent == layout.practice_dir().resolve():
            name = folder.name
        fits = [a for a in rows if a.folder.name.casefold() == name.casefold()] or [
            a for a in rows if _slug(name) and _slug(a.folder.name).startswith(_slug(name))
        ]
        if not fits:
            raise UserError(f"No graded transcript has an ID that starts with {text!r}. "
                            "See them all: steno progress --ids")  # fmt: skip
        if len(fits) > 1:
            shown = "\n".join(f"  {a.folder.name}" for a in fits[:10])
            more = f"\n  and {len(fits) - 10} more" if len(fits) > 10 else ""
            raise UserError(f"{text!r} could be any of these; type more of the ID:\n{shown}{more}")
        found += [a for a in fits if a not in found]
    return found


def _tags(values: list[str] | None, known) -> list[str]:
    """Tags as typed: separate, or "a,b"; spelled as the user's own tags are if it's one."""
    known = {k.casefold(): k for k in known}
    out = []
    for v in values or []:
        for t in [v.strip()] if v.strip().casefold() in known else csv(v):
            out.append(known.get(t.casefold(), t))
    return list(dict.fromkeys(out))


def _known_tags(rows) -> list[str]:
    from steno_dictation.grading import history

    names = history.tag_names()
    return names + sorted({t for a in rows for t in a.tags} - set(names))


def _only_for_the_list(args) -> None:
    """Options before an action that lists nothing (``steno progress --json show ID``) would be
    ignored: say so."""
    from steno_dictation.errors import UserError

    given = {"--tag": args.tag, "--since": args.since, "--last": args.last, "--json": args.json,
             "--ids": args.ids is True}  # fmt: skip
    if names := [n for n, v in given.items() if v]:
        raise UserError(f"{' and '.join(names)} can't be used with {args.action}: steno progress "
                        f"{args.action} ID")  # fmt: skip


def _filtered(rows: list, args) -> list:
    """The attempts --tag, --since, and --last pick, oldest first."""
    if args.tag:
        wanted = set(_tags(args.tag, _known_tags(rows)))
        rows = [a for a in rows if wanted & set(a.tags)]
    if args.since:
        rows = [a for a in rows if a.when.date() >= args.since]
    return rows[-args.last :] if args.last else rows


def _line(a, ids: bool = False) -> str:
    from steno_dictation.grading.grade import percent

    r = a.recording
    verdict = "pass" if a.passed else "fail"
    return (f"{a.when:%Y-%m-%d %H:%M}  {percent(a.accuracy):>5}%  {verdict}  "
            f"{a.errors:3} errors  {r.speed or '?':>18}  {r.kind:12}  "
            f"{a.folder.name if ids else r.title}"
            + ("  (discarded)" if a.discarded else ""))  # fmt: skip


def _attempt_json(a) -> dict:
    from dataclasses import asdict

    from steno_dictation.grading import history

    return {
        "id": a.folder.name, "when": a.when.isoformat(timespec="seconds"),
        "accuracy": a.accuracy, "errors": a.errors, "words": a.words, "passed": a.passed,
        "pass_percent": a.pass_percent, "preset": a.preset, "errors_by_kind": a.by_kind,
        "scores": history.scores_of(a), "tags": a.tags, "feeling": a.feeling, "note": a.note,
        "discarded": a.discarded, "recording": asdict(a.recording), "folder": a.folder,
    }  # fmt: skip


@plain_failure
def cmd_progress(args) -> int:
    from steno_dictation.errors import UserError
    from steno_dictation.grading import history

    every = history.attempts()
    if swallowed := set(args.tag or ()) & ACTIONS - set(_known_tags(every)):
        action = min(swallowed)  # argparse took it, and what follows it, for more tags
        raise UserError(f"Put {action} before --tag: steno progress {action} ... --tag TAG")
    rows = _filtered(every, args)
    if args.json:
        print_json([_attempt_json(a) for a in rows])
        return 0
    if not every:
        print("no graded attempts yet (steno grade ... --save)")
    elif not rows:
        print(_none_match(every, args))
    for a in rows:
        print(_line(a, args.ids))
    if rows and args.ids:
        start = "-".join(rows[-1].folder.name.split()[:2])
        print("\nThe ID is the last column. Its beginning is enough, with - for spaces: "
              f"steno progress show {start}")  # fmt: skip
    return 0


def _none_match(every: list, args) -> str:
    text = f"none of the {len(every)} graded attempts match"
    if args.tag:
        text += f" (your tags: {', '.join(_known_tags(every))})"
    return text


@plain_failure
def cmd_export(args) -> int:
    from steno_dictation.grading import history

    path = Path(args.file)
    if path.suffix.lower() != ".csv":  # it would replace a transcript, say
        refuse(f"The export is a spreadsheet: name it something.csv, not {path.name}")
        return 1
    every = history.attempts()
    kept = [a for a in every if args.discarded or not a.discarded]
    rows = _filtered(kept, args)
    if not rows:
        refuse(_none_match(every, args) if kept else
               "Every graded attempt is discarded. Add --discarded to export them." if every else
               "no graded attempts yet (steno grade ... --save)")  # fmt: skip
        return 1
    history.export_csv(rows, path)
    print(f"exported {len(rows)} graded attempt{'s' * (len(rows) != 1)}: {path.resolve()}")
    if len(kept) < len(every):
        print("Discarded ones are left out, as in the app; --discarded includes them.")
    return 0


@plain_failure
def cmd_show(args) -> int:
    from steno_dictation.grading import history, view

    _only_for_the_list(args)
    (a,) = _resolve([args.id])
    print(view.text(history.load(a.folder), a.recording.title))
    if scores := history.scores_of(a):
        print(view.scores_text(scores))
    if a.graded_view.is_file():
        print(f"marked transcript, to print: {a.graded_view}")
    return 0


@plain_failure
def cmd_edit(args) -> int:
    from steno_dictation.errors import UserError
    from steno_dictation.grading import history

    _only_for_the_list(args)
    rows = _resolve(args.ids)
    every = history.attempts()
    known = _known_tags(every)
    add, remove = _tags(args.add_tag, known), _tags(args.remove_tag, known)
    if both := set(add) & set(remove):
        raise UserError(f"{', '.join(sorted(both))}: to be added or removed? Give one of them.")
    slugs = [_slug(a.folder.name) for a in every]
    for t in add:  # argparse took an ID after --add-tag for one more tag
        if t not in known and _ID_LIKE.match(t) and any(s.startswith(_slug(t)) for s in slugs):
            raise UserError(f"{t} is a result's ID, not a tag, so nothing was changed. Put the IDs "
                            "first: steno progress edit ID ID --add-tag TAG")  # fmt: skip
    if missing := [t for t in remove if not any(t in a.tags for a in rows)]:
        raise UserError(f"Not tagged {', '.join(missing)}, so nothing was changed.")
    changes = {}
    if args.feeling is not None:
        changes["feeling"] = args.feeling or None
    if args.note is not None:
        changes["note"] = args.note.strip()
    if args.discarded is not None:
        changes["discarded"] = args.discarded
    if not (changes or add or remove):
        raise UserError("Say what to change: --add-tag, --remove-tag, --feeling, --note, "
                        "--discard, or --restore. (The score stays as graded.)")  # fmt: skip
    if new := [t for t in add if t not in known]:
        print(f"new tag{'s' * (len(new) != 1)}: {', '.join(new)}")
    for a in rows:
        tags = [t for t in dict.fromkeys([*a.tags, *add]) if t not in remove]
        a = history.update(a.folder, tags=tags, **changes)
        about = [f"tags: {', '.join(a.tags)}" if a.tags else "",
                 f"feeling: {a.feeling}/10" if a.feeling else "",
                 f"note: {a.note}" if a.note else ""]  # fmt: skip
        print(_line(a, ids=True))
        for text in filter(None, about):
            print(f"    {text}")
    return 0


@plain_failure
def cmd_delete(args) -> int:
    from steno_dictation.errors import explain
    from steno_dictation.grading import history

    _only_for_the_list(args)
    rows = _resolve(args.ids)
    for a in rows:
        print(_line(a, ids=True))
    if not args.yes:
        what = "this result" if len(rows) == 1 else f"these {len(rows)} results"
        if not (sys.stdin and sys.stdin.isatty()):
            refuse(f"Add --yes to delete {what} without being asked. Nothing was deleted.")
            return 1
        print("The transcript and the marked-up copy are deleted too, and this can't be undone. "
              "(steno progress edit --discard\nleaves a result out of the numbers but keeps "
              "it.)")  # fmt: skip
        try:
            answer = input(f"Are you sure you want to delete {what}? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            print()
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was deleted.")
            return 1
    failed = 0
    for a in rows:
        try:
            history.delete(a.folder)
        except (OSError, ValueError) as e:
            if a.folder.exists():  # (already gone is what was asked for)
                refuse(f"Couldn't delete {a.folder.name}: {explain(e).message}")
                failed += 1
    done = len(rows) - failed
    print(f"deleted {done} result{'s' * (done != 1)}")
    return 1 if failed else 0


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a date like 2026-11-30") from None


def _feeling(text: str) -> int:
    """1 to 10, or 0 for "none"."""
    if text.lower() == "none":
        return 0
    if not text.isdecimal() or not 1 <= int(text) <= 10:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a number from 1 to 10 (or none)")
    return int(text)


def _percent(text: str) -> float:
    """A pass mark: more than 0, at most 100."""
    try:
        percent = float(text)
    except ValueError:
        percent = 0.0
    if not 0 < percent <= 100:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a percentage, e.g. 95")
    return percent


def _add_filters(p, **kw) -> None:
    p.add_argument("--tag", nargs="+", action="extend", metavar="TAG",
                   help="only those with one of these tags", **kw)  # fmt: skip
    p.add_argument("--since", type=_date, metavar="DATE",
                   help="only those graded on this day (2026-11-30) or later", **kw)  # fmt: skip
    p.add_argument("--last", type=positive, metavar="N", help="only the latest N", **kw)


def _add_progress(sub) -> None:
    pr = sub.add_parser(
        "progress", help="graded transcripts (the progress history): list, export, edit",
        usage="steno progress [--tag TAG ...] [--since DATE] [--last N] [--ids] [--json]\n"
        "       steno progress {export,show,edit,delete} ...",
        description="Without an action: list the graded transcripts you saved, oldest first "
        "(steno grade ... --save, or Save to my progress in the app).",
    )  # fmt: skip
    _add_filters(pr)
    pr.add_argument("--ids", action="store_true",
                    help="show each one's ID (its folder's name) instead of the recording: what "
                    "show, edit, and delete take")  # fmt: skip
    pr.add_argument("--json", action="store_true", help="everything about each, for scripts")
    pr.set_defaults(func=cmd_progress)
    actions = pr.add_subparsers(title="actions", dest="action", metavar="action",
                                prog="steno progress")  # fmt: skip
    an_id = ("an ID from steno progress --ids, or its beginning (2026-11-30-1430): as much as it "
             "takes to tell it from the others")  # fmt: skip

    ex = actions.add_parser("export", help="save them as a spreadsheet (CSV)",
                            description="Save the graded transcripts as a spreadsheet for Excel or "
                            "a teacher: one row each, with every way of grading it, tags, and "
                            "notes; not the transcripts.")  # fmt: skip
    ex.add_argument("file", metavar="FILE.csv", help="where to save it (replaced if it's there)")
    # given before "export", they count too: a default here would undo them
    _add_filters(ex, default=argparse.SUPPRESS)
    ex.add_argument("--discarded", action="store_true", help="also the discarded ones")
    ex.set_defaults(func=cmd_export)

    sh = actions.add_parser("show", help="show one: its score and every error")
    sh.add_argument("id", metavar="ID", help=an_id)
    sh.set_defaults(func=cmd_show)

    ed = actions.add_parser("edit", help="change tags, how you felt, a note, or discard it",
                            description="Change what you can say about a result. The score and "
                            "the errors stay as graded.")  # fmt: skip
    ed.add_argument("ids", nargs="+", metavar="ID", help=an_id)
    ed.add_argument("--add-tag", nargs="+", action="extend", metavar="TAG",
                    help="tags to add, e.g. Serious")  # fmt: skip
    ed.add_argument("--remove-tag", nargs="+", action="extend", metavar="TAG",
                    help="tags to take off")  # fmt: skip
    ed.add_argument("--feeling", type=_feeling, metavar="N",
                    help="how you felt, 1 (rough) to 10 (great); none removes it")  # fmt: skip
    ed.add_argument("--note", metavar="TEXT", nargs="?", const="",
                    help="your note, in place of the old one; --note alone removes it")  # fmt: skip
    keep = ed.add_mutually_exclusive_group()
    keep.add_argument("--discard", dest="discarded", action="store_const", const=True,
                      help="keep it, but leave it out of the chart and the numbers")  # fmt: skip
    keep.add_argument("--restore", dest="discarded", action="store_const", const=False,
                      help="count a discarded one again")  # fmt: skip
    ed.set_defaults(func=cmd_edit)

    de = actions.add_parser("delete", help="delete for good, with the transcript (asks first)",
                            description="Delete results for good, with the transcript and the "
                            "marked-up copy. It asks first. To leave a result out of the numbers "
                            "and be able to change your mind, use steno progress edit ID "
                            "--discard: --restore undoes it.")  # fmt: skip
    de.add_argument("ids", nargs="+", metavar="ID", help=an_id)
    de.add_argument("--yes", action="store_true", help="delete without asking")
    de.set_defaults(func=cmd_delete)


def add(sub) -> None:
    gr = sub.add_parser("grade", help="grade a transcript against a recording's answer key")
    gr.add_argument("key", help="a recording's folder (outputs/jobs/<job>/recordings/<name>) "
                    "or its MP3, an answer key .txt, or auto: find which of your jobs' "
                    "recordings it was written from")  # fmt: skip
    gr.add_argument("transcript", help="the student's transcript (.txt .rtf .docx .pdf)")
    gr.add_argument(
        "--preset",
        choices=("exam", "balanced", "words"),
        default="exam",
        help="exam: like a certification exam (default); balanced: words, speakers, periods, "
        "and question marks; words: only the words (most lenient)",
    )
    gr.add_argument("--no-capitals", action="store_true", help="don't grade capitalization")
    gr.add_argument("--punctuation", choices=("none", "sentence", "all"),
                    help="none, sentence (. ? !), or all (also missing commas)")  # fmt: skip
    gr.add_argument("--contractions-either-way", action="store_true",
                    help="\"do not\" for \"don't\" is fine")  # fmt: skip
    gr.add_argument("--numbers-must-match", action="store_true",
                    help="\"5\" for \"five\" is an error")  # fmt: skip
    gr.add_argument("--splits-either-way", action="store_true",
                    help="\"everyday\" for \"every day\" is fine")  # fmt: skip
    gr.add_argument("--no-speakers", action="store_true", help="don't grade Q/A and speakers")
    gr.add_argument("--any-attorney-name", action="store_true",
                    help="bylines and attorney names don't count (\"BY PLAINTIFF'S COUNSEL:\" "
                    "for \"BY MR. JONES:\")")  # fmt: skip
    gr.add_argument("--pass-percent", type=_percent, help="passing accuracy (default 95)")
    gr.add_argument("--save", action="store_true", help="keep it in the progress history")
    gr.add_argument("--html", metavar="FILE.html", help="also save the transcript with every error "
                    "marked, as a web page to read or print (replaced if it's there)")  # fmt: skip
    gr.add_argument("--json", action="store_true",
                    help="the score, every error, the three presets' scores, and the recording as "
                    "data, for scripts")  # fmt: skip
    gr.set_defaults(func=cmd_grade)
    _add_progress(sub)
