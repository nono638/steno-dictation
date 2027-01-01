"""Graded attempts, kept so students can watch their progress (requested 2026-11-01: "save
results and they can plot results over time ... see if they're progressing or not").

Each attempt is a folder in ``layout.practice_dir()``::

    practice/2026-11-01 143005 200wpm Q&A 4-voice Blood Spatter Expert/
      transcript.txt   the transcript exactly as submitted
      grade.json       the score, every error, the rules, and the recording it was graded
                       against (copied, so the history survives deleting the job); also the
                       score under every other set of rules, so the spreadsheet doesn't change
                       when a later version of the app grades differently
      graded.html      the marked-up transcript, to print or send to a teacher

The progress chart reads the ``grade.json`` files; deleting a folder deletes that attempt.
What the student adds or corrects (requested 2026-11-01: tags, how they felt, a note,
discarded, a wrong speed or kind) is kept in ``grade.json`` under "user" and "recording", so
the score and the errors stay as graded (``replace_grade`` picks other rules). The tags to
choose from (made and managed by the user) are in ``practice/tags.json``. Nothing here leaves
the computer.
"""

import contextlib
import csv
import json
import logging
import shutil
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from functools import cache
from pathlib import Path

from steno_dictation import naming
from steno_dictation.errors import UserError
from steno_dictation.fileio import _replace, atomic_path, atomic_write_text
from steno_dictation.grading.grade import Analysis, Grade, analyze, percent, shown_accuracy
from steno_dictation.grading.rules import PRESET_NAMES, PRESETS, Rules, all_rules, column_name
from steno_dictation.layout import Take, category_of, practice_dir, read_json

log = logging.getLogger("steno.grading")

GRADE_FILE = "grade.json"
TRANSCRIPT = "transcript.txt"
GRADED_VIEW = "graded.html"
TAGS_FILE = "tags.json"
DEFAULT_TAGS = ("Serious", "Not serious")  # really tried / a quick check


@dataclass(frozen=True)
class Recording:
    """What was dictated, as far as grading needs it."""

    title: str  # its media name ("200wpm Q&A 4-voice Blood Spatter Expert") or the key's file
    job: str = ""
    wpm: float | None = None  # target WPM
    method: str = "syllabic"  # how its words were counted
    category: str = ""  # qa / jury_charge / literary ("" = not known)
    minutes: float | None = None
    words: float | None = None  # its word count (NCRA or actual, per ``method``)
    folder: str = ""  # the recording's folder ("" for a key file from elsewhere)
    key_file: str = ""

    @property
    def kind(self) -> str:
        return naming.KINDS.get(self.category, self.category.replace("_", " ").title())

    @property
    def speed(self) -> str:
        """ "200 WPM" or "200 WPM actual words": how attempts are grouped on the chart."""
        if not self.wpm:
            return ""
        return f"{self.wpm:g} WPM" + (" actual words" if self.method == "actual" else "")

    @classmethod
    def from_take(cls, folder: Path) -> "Recording":
        from steno_dictation.service.results import list_takes

        take = Take(folder)
        found = [t for t in list_takes(take.folder.parent.parent) if t.folder == take.folder]
        meta = read_json(take.meta)
        category = meta.get("category")
        category = category if isinstance(category, str) else ""
        if not category:
            from steno_dictation.pipeline.script import parse_script

            try:
                text = take.script.read_text(encoding="utf-8-sig")
                category = category_of(parse_script(text).speakers)
            except (OSError, ValueError):
                pass  # no script, or it can't be read: its kind isn't known
        r = found[0] if found else None
        dur = r.duration_s if r else None
        return cls(
            title=str(take.media_name or take.name),
            job=take.folder.parent.parent.name,
            wpm=r.target_wpm if r else None,
            method=r.method if r else "syllabic",
            category=category,
            minutes=round(dur / 60, 1) if dur else None,
            words=r.words if r else None,
            folder=str(take.folder),
            key_file=str(take.answer_key),
        )

    @classmethod
    def from_key_file(cls, path: Path) -> "Recording":
        path = Path(path)
        title = path.stem.removesuffix(" answer key").strip() or path.stem
        return cls(title=title, key_file=str(path))

    @classmethod
    def from_dict(cls, d: dict) -> "Recording":
        names = cls.__dataclass_fields__
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


@dataclass(frozen=True)
class Attempt:
    folder: Path
    when: datetime
    recording: Recording
    errors: int
    words: float
    accuracy: float
    passed: bool
    preset: str
    by_kind: dict = field(default_factory=dict)
    pass_percent: float = 95.0
    tags: tuple[str, ...] = ()
    feeling: int | None = None  # how the student felt, 1-10 (asked only if they turn it on)
    note: str = ""
    discarded: bool = False  # kept, but left out of the chart and the numbers
    # the three named grades: {"exam": {"errors", "accuracy", "passed"}, "balanced": ...,
    # "words": ...}; empty if saved by a version with other rules (``scores_of`` works them out)
    scores: dict = field(default_factory=dict)

    @property
    def graded_view(self) -> Path:
        return self.folder / GRADED_VIEW

    @property
    def transcript(self) -> Path:
        return self.folder / TRANSCRIPT


def save(grade: Grade, transcript: str, recording: Recording, html: str = "",
         when: datetime | None = None, root: Path | None = None, tags=(),
         feeling: int | None = None, note: str = "",
         analysis: Analysis | None = None) -> Attempt:  # fmt: skip
    """Keep a graded attempt. ``transcript`` is the text as submitted; ``html`` the graded
    view (``view.html_page``); ``analysis`` what ``grade`` came from (worked out again if not
    given). All of it is saved or, if anything fails, none of it."""
    when = when or datetime.now()
    root = Path(root) if root else practice_dir()
    name = naming.safe_filename(f"{when:%Y-%m-%d %H%M%S} {recording.title}")
    name = naming.fit_name(name, root, f"/{TRANSCRIPT}")  # (Windows' longest path)
    folder = root / name
    n = 2
    while folder.exists():
        folder = root / f"{name} ({n})"
        n += 1
    transcript = transcript.replace("\r\n", "\n")  # (writing puts Windows line ends back)
    analysis = analysis or _analyze(grade, transcript)
    data = {"when": when.isoformat(timespec="seconds"), "recording": asdict(recording),
            **_graded(grade, analysis), "user": _user(tags, feeling, note, False)}  # fmt: skip
    text = json.dumps(data, indent=2, ensure_ascii=False)
    unfinished = root / f"{_UNFINISHED}{uuid.uuid4().hex[:8]}"
    unfinished.mkdir(parents=True)
    try:
        atomic_write_text(unfinished / TRANSCRIPT, transcript)
        atomic_write_text(unfinished / GRADE_FILE, text)
        if html:
            atomic_write_text(unfinished / GRADED_VIEW, html)
        _replace(unfinished, folder)  # (a rename: nothing is there yet)
    except BaseException:
        shutil.rmtree(unfinished, ignore_errors=True)
        raise
    return _attempt(folder, data)


_UNFINISHED = ".saving-"  # a folder being saved; one left by a crash is never listed


def _analyze(grade: Grade, transcript: str | None) -> Analysis:
    """What ``grade`` was counted from: its key, and the transcript as submitted (the cleaned
    copy in the grade if that's all there is)."""
    raw = transcript is not None
    return analyze(grade.key, transcript if raw else grade.attempt,
                   grade.words if grade.words_basis == "recording" else None,
                   key_is_clean=True, attempt_is_clean=not raw)  # fmt: skip


def _graded(grade: Grade, analysis: Analysis) -> dict:
    """The part of grade.json that comes from grading."""
    return {
        "preset": grade.rules.preset,
        **grade.to_dict(),
        "mismatched": analysis.mismatched,
        "scores": preset_scores(analysis, grade.rules.pass_percent),
        "all_grades": {
            r.id: [analysis.errors(r), shown_accuracy(analysis.accuracy(r))] for r in all_rules()
        },
    }


def preset_scores(analysis: Analysis, pass_percent: float) -> dict:
    out = {}
    for name, rules in PRESETS.items():
        g = analysis.grade(replace(rules, pass_percent=pass_percent))
        out[name] = {"errors": g.errors, "accuracy": shown_accuracy(g.accuracy),
                     "passed": g.passed}  # fmt: skip
    return out


def replace_grade(folder: Path, grade: Grade, html: str = "",
                  analysis: Analysis | None = None) -> Attempt:  # fmt: skip
    """Make ``grade`` (the same transcript by other rules) the saved one. The transcript, the
    date, the recording, and what the student added stay. ``analysis``: see ``save``."""
    folder = Path(folder)
    d = _to_change(folder)
    d.update(_graded(grade, analysis or _analyze(grade, _raw_transcript(folder))))
    text = json.dumps(d, indent=2, ensure_ascii=False)
    view = folder / GRADED_VIEW
    before = view.read_bytes() if view.is_file() else None
    if html:
        atomic_write_text(view, html)
    try:
        atomic_write_text(folder / GRADE_FILE, text)
    except BaseException:
        if html and before is not None:
            view.write_bytes(before)  # the page still shows the grade that's saved
        elif html:
            view.unlink(missing_ok=True)
        raise
    return _attempt(folder, d)


def _to_change(folder: Path) -> dict:
    """An attempt's ``grade.json``, about to be changed. OSError if it's gone or locked;
    UserError if it's damaged (changing it then would lose what's left)."""
    try:
        d = json.loads((folder / GRADE_FILE).read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except ValueError:
        pass
    raise UserError("This saved result's file is damaged, so it can't be changed. It isn't "
                    f"listed any more. It's in this folder: {folder}")  # fmt: skip


def _raw_transcript(folder: Path) -> str | None:
    try:
        return (folder / TRANSCRIPT).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _user(tags, feeling, note, discarded) -> dict:
    return {
        "tags": list(dict.fromkeys(t.strip() for t in tags if t.strip())),
        "feeling": _feeling(feeling),
        "note": note or "",
        "discarded": bool(discarded),
    }


def _feeling(value) -> int | None:
    try:
        return min(10, max(1, int(value))) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _attempt(folder: Path, d: dict) -> Attempt:
    u = d.get("user") or {}
    return Attempt(folder, datetime.fromisoformat(d["when"]),
                   Recording.from_dict(d.get("recording")),
                   int(d["errors"]), float(d["words"]), float(d["accuracy"]), bool(d["passed"]),
                   d.get("preset", "custom"), d.get("by_kind") or {},
                   float((d.get("rules") or {}).get("pass_percent", 95.0)),
                   tuple(u.get("tags") or ()), _feeling(u.get("feeling")), u.get("note") or "",
                   bool(u.get("discarded")), d["scores"] if _up_to_date(d) else {})  # fmt: skip


def attempts(root: Path | None = None) -> list[Attempt]:
    """Every saved attempt, oldest first. Folders that can't be read are skipped."""
    root = Path(root) if root else practice_dir()
    if not root.is_dir():
        return []
    out = []
    for folder in root.iterdir():
        f = folder / GRADE_FILE
        if folder.name.startswith(_UNFINISHED) or not f.is_file():
            continue
        try:
            out.append(_attempt(folder, json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("skipping a graded attempt that can't be read: %s: %s", folder.name, e)
    return sorted(out, key=lambda a: a.when)


_UNSET = object()


def reread(attempt: Attempt) -> Attempt:
    """The saved attempt as it is now; the same one if its file can't be read."""
    try:
        return _attempt(attempt.folder, json.loads(
            (attempt.folder / "grade.json").read_text(encoding="utf-8")))  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return attempt


def update(folder: Path, *, tags=_UNSET, feeling=_UNSET, note=_UNSET, discarded=_UNSET,
           wpm=_UNSET, category=_UNSET, method=_UNSET) -> Attempt:  # fmt: skip
    """Change what the student can edit about an attempt: its tags, how they felt, a note,
    whether it's discarded, and the recording's speed, kind, or word count method (an answer
    key from elsewhere doesn't know them). The score and the errors aren't editable: grade
    again to change those."""
    f = Path(folder) / GRADE_FILE
    d = _to_change(Path(folder))
    u = d.get("user") or {}

    def pick(new, old):
        return old if new is _UNSET else new

    d["user"] = _user(pick(tags, u.get("tags") or ()), pick(feeling, u.get("feeling")),
                      pick(note, u.get("note")), pick(discarded, u.get("discarded")))  # fmt: skip
    rec = d.setdefault("recording", {})
    if wpm is not _UNSET:
        rec["wpm"] = float(wpm) if wpm else None
    if category is not _UNSET:
        rec["category"] = category or ""
    if method is not _UNSET:
        rec["method"] = method or "syllabic"
    atomic_write_text(f, json.dumps(d, indent=2, ensure_ascii=False))
    return _attempt(Path(folder), d)


# --- tags ------------------------------------------------------------------------------------
def tag_names(root: Path | None = None) -> list[str]:
    """The tags to choose from, in the user's order ("Serious", "Not serious" until changed)."""
    f = (Path(root) if root else practice_dir()) / TAGS_FILE
    try:
        names = json.loads(f.read_text(encoding="utf-8")).get("tags")
        if isinstance(names, list):
            return [str(n) for n in names if str(n).strip()]
    except (OSError, ValueError, AttributeError):
        pass
    return list(DEFAULT_TAGS)


def save_tag_names(names: list[str], root: Path | None = None) -> None:
    root = Path(root) if root else practice_dir()
    clean = list(dict.fromkeys(n.strip() for n in names if n.strip()))
    atomic_write_text(root / TAGS_FILE, json.dumps({"tags": clean}, indent=2,
                                                   ensure_ascii=False))  # fmt: skip


def rename_tag(old: str, new: str, root: Path | None = None) -> None:
    """Rename a tag in the list and on every attempt that has it."""
    rename_tags({old: new}, root)


def rename_tags(renamed: dict[str, str], root: Path | None = None) -> None:
    """Rename several tags (old -> new) at once, so two tags can swap names: one after the
    other would merge them on every attempt. All or nothing: if one can't be saved, the ones
    before it get their old tags back, so doing it again doesn't swap those twice."""
    renamed = {o: n.strip() for o, n in renamed.items() if n.strip() and n.strip() != o}
    if not renamed:
        return
    names = tag_names(root)
    save_tag_names([renamed.get(n, n) for n in names]
                   + [new for old, new in renamed.items() if old not in names], root)  # fmt: skip
    done = []
    try:
        for a in attempts(root):
            if renamed.keys() & set(a.tags):
                update(a.folder, tags=[renamed.get(t, t) for t in a.tags])
                done.append(a)
    except OSError:
        for a in done:
            with contextlib.suppress(OSError):
                update(a.folder, tags=a.tags)
        with contextlib.suppress(OSError):
            save_tag_names(names, root)
        raise


def remove_tag(name: str, root: Path | None = None) -> int:
    """Take a tag off the list and off every attempt; returns how many attempts had it."""
    save_tag_names([n for n in tag_names(root) if n != name], root)
    n = 0
    for a in attempts(root):
        if name in a.tags:
            update(a.folder, tags=[t for t in a.tags if t != name])
            n += 1
    return n


# --- export ----------------------------------------------------------------------------------
CSV_COLUMNS = (
    "Date and time",
    "Recording",
    "Job (the project the recording belongs to)",
    "Dictation speed (words per minute)",
    "How the speed counts words",
    "Type of dictation",
    "Length (minutes)",
    "Tags",
    "How the student felt (1 to 10)",
    "Student's note",
    "Discarded by the student (left out of their progress)",
    "Folder of the saved attempt",
    "Warning",
    "Words the accuracy is out of",
    "Where that word count comes from",
    "Pass mark (accuracy % needed)",
    "Rules the student chose",
    "Accuracy % with the rules the student chose",
    "Errors with the rules the student chose",
    "Passed with the rules the student chose",
    *(f"{PRESET_NAMES[p]} grade: {what}" for p in PRESETS for what in
      ("accuracy %", "errors", "passed")),
    *(column_name(r) for r in all_rules()),
)  # fmt: skip
_WRONG_RECORDING = (
    "More than half the words differ from the answer key: it may have been graded against "
    "a different recording."
)
_REGRADED = (
    "Graded by an earlier version of the app, which counted errors differently. The columns for "
    "the rules the student chose show the grade as it was saved (errors: {then}); the other "
    "grades were worked out by this version (errors with the same rules: {now})."
)


@dataclass(frozen=True)
class _Full:
    scores: dict
    grades: list[tuple[Rules, int, float]]  # in ``all_rules`` order
    mismatched: bool
    words_basis: str
    rules: Rules


@cache
def _rule_ids() -> frozenset[str]:
    return frozenset(r.id for r in all_rules())


def _up_to_date(d: dict) -> bool:
    """Whether a saved ``grade.json`` has every grade this version gives. If not, it came from
    a version with other rules, which may also have read the transcript differently."""
    saved, scores = d.get("all_grades") or {}, d.get("scores") or {}
    return all(p in scores for p in PRESETS) and _rule_ids() <= saved.keys()


def _full(a: Attempt) -> _Full:
    """Every grade of an attempt: as saved, or (saved by an older version) graded now from
    the saved transcript and key. Reads only."""
    d = json.loads((a.folder / GRADE_FILE).read_text(encoding="utf-8"))
    rules = Rules.from_dict(d.get("rules"))
    saved, scores = d.get("all_grades"), d.get("scores")
    if not _up_to_date(d):
        grade = Grade.from_dict(d)
        fresh = _graded(grade, _analyze(grade, _raw_transcript(a.folder)))
        saved, scores = fresh["all_grades"], fresh["scores"]
        d["mismatched"] = fresh["mismatched"]
    return _Full(scores, [(r, *saved[r.id]) for r in all_rules()], bool(d.get("mismatched")),
                 d.get("words_basis", "key"), rules)  # fmt: skip


def scores_of(attempt: Attempt) -> dict:
    """The three named grades (see ``Attempt.scores``), worked out now for an attempt saved
    by a version with other rules; {} if its files can't be read."""
    if attempt.scores:
        return attempt.scores
    full = _try_full(attempt)
    return full.scores if full else {}


def all_grades_of(attempt: Attempt) -> list[tuple[Rules, int, float]]:
    """(rules, errors, accuracy) for every combination of rules, strictest first; [] if the
    attempt's files can't be read."""
    full = _try_full(attempt)
    return full.grades if full else []


def _try_full(a: Attempt) -> _Full | None:
    try:
        return _full(a)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("can't read every grade of %s: %s", a.folder.name, type(e).__name__)
        return None


def _basis_text(a: Attempt, basis: str) -> str:
    if basis != "recording":
        return "words in the answer key"
    if a.recording.method == "actual":
        return "the recording's own count of actual words"
    return "the recording's own count of NCRA words (1.4 syllables = 1 word)"


def _cell(value):
    """Text that a spreadsheet would run as a formula ("=...", "+...") is kept as text."""
    text = isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@")
    return f"'{value}" if text else value


def _yes(value: bool) -> str:
    return "yes" if value else "no"


def _csv_row(a: Attempt) -> list:
    r, full = a.recording, _try_full(a)
    basis = _basis_text(a, full.words_basis) if full else ""
    warning = _WRONG_RECORDING if full and full.mismatched else ""
    now = next((n for r, n, _ in full.grades if r.id == full.rules.id), None) if full else None
    if now is not None and now != a.errors:
        warning = f"{warning} {_REGRADED.format(now=now, then=a.errors)}".strip()
    if not full:
        warning = "The saved files couldn't be read, so the other grades are missing."
    row = [a.when.isoformat(sep=" ", timespec="minutes"), r.title, r.job,
           f"{r.wpm:g}" if r.wpm else "",
           "actual words" if r.method == "actual" else "NCRA words (1.4 syllables = 1 word)",
           r.kind, f"{r.minutes:g}" if r.minutes else "", "; ".join(a.tags), a.feeling or "",
           a.note, _yes(a.discarded), a.folder.name, warning, f"{a.words:g}", basis,
           f"{a.pass_percent:g}", full.rules.describe() if full else "", percent(a.accuracy),
           a.errors, _yes(a.passed)]  # fmt: skip
    for p in PRESETS:
        s = full.scores[p] if full else None
        row += [percent(s["accuracy"]), s["errors"], _yes(s["passed"])] if s else ["", "", ""]
    row += [percent(acc) for _, _, acc in full.grades] if full else [""] * len(all_rules())
    return [_cell(v) for v in row]


def export_csv(rows: list[Attempt], path: Path) -> None:
    """The attempts as a spreadsheet for Excel or a teacher: one row each, with the grade the
    student chose, the three named grades, and the accuracy under every combination of rules."""
    with atomic_path(path) as tmp:  # an export that fails leaves the last one as it was
        with open(tmp, "w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel reads UTF-8
            w = csv.writer(fh)
            w.writerow(CSV_COLUMNS)
            w.writerows(_csv_row(a) for a in rows)


def load(folder: Path) -> Grade:
    return Grade.from_dict(json.loads((Path(folder) / GRADE_FILE).read_text(encoding="utf-8")))


def delete(folder: Path, root: Path | None = None) -> None:
    """Remove one attempt (only folders inside the practice folder)."""
    root = (Path(root) if root else practice_dir()).resolve()
    folder = Path(folder).resolve()
    if folder.parent != root or not (folder / GRADE_FILE).is_file():
        raise ValueError(f"{folder} is not a saved attempt")
    shutil.rmtree(folder)
