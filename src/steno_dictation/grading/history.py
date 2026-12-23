"""Graded attempts, kept so students can watch their progress (requested 2026-11-01: "save
results and they can plot results over time ... see if they're progressing or not").

Each attempt is a folder in ``layout.practice_dir()``::

    practice/2026-11-01 143005 200wpm Q&A 4-voice Blood Spatter Expert/
      transcript.txt   the transcript exactly as submitted
      grade.json       the score, every error, the rules, and the recording it was graded
                       against (copied, so the history survives deleting the job)
      graded.html      the marked-up transcript, to print or send to a teacher

The progress chart reads the ``grade.json`` files; deleting a folder deletes that attempt.
What the student adds or corrects (requested 2026-11-01: tags, how they felt, a note,
discarded, a wrong speed or kind) is kept in ``grade.json`` under "user" and "recording", so
the score and the errors stay as graded. The tags to choose from (made and managed by the
user) are in ``practice/tags.json``. Nothing here leaves the computer.
"""

import csv
import json
import logging
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from steno_dictation import naming
from steno_dictation.fileio import atomic_write_text
from steno_dictation.grading.grade import Grade, percent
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
        category = meta.get("category", "")
        if not category and take.script.exists():
            from steno_dictation.pipeline.script import parse_script

            text = take.script.read_text(encoding="utf-8-sig")
            category = category_of(parse_script(text).speakers)
        r = found[0] if found else None
        dur = r.duration_s if r else None
        return cls(
            title=take.media_name or take.name,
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

    @property
    def graded_view(self) -> Path:
        return self.folder / GRADED_VIEW

    @property
    def transcript(self) -> Path:
        return self.folder / TRANSCRIPT


def save(grade: Grade, transcript: str, recording: Recording, html: str = "",
         when: datetime | None = None, root: Path | None = None, tags=(),
         feeling: int | None = None, note: str = "") -> Attempt:  # fmt: skip
    """Keep a graded attempt. ``transcript`` is the text as submitted; ``html`` the graded
    view (``view.html_page``)."""
    when = when or datetime.now()
    root = Path(root) if root else practice_dir()
    name = naming.safe_filename(f"{when:%Y-%m-%d %H%M%S} {recording.title}")
    folder = root / name
    n = 2
    while folder.exists():
        folder = root / f"{name} ({n})"
        n += 1
    folder.mkdir(parents=True)
    atomic_write_text(folder / TRANSCRIPT, transcript)
    data = {"when": when.isoformat(timespec="seconds"), "recording": asdict(recording),
            "preset": grade.rules.preset, **grade.to_dict(),
            "user": _user(tags, feeling, note, False)}  # fmt: skip
    atomic_write_text(folder / GRADE_FILE, json.dumps(data, indent=2, ensure_ascii=False))
    if html:
        atomic_write_text(folder / GRADED_VIEW, html)
    return _attempt(folder, data)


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
                   bool(u.get("discarded")))  # fmt: skip


def attempts(root: Path | None = None) -> list[Attempt]:
    """Every saved attempt, oldest first. Folders that can't be read are skipped."""
    root = Path(root) if root else practice_dir()
    if not root.is_dir():
        return []
    out = []
    for folder in root.iterdir():
        f = folder / GRADE_FILE
        if not f.is_file():
            continue
        try:
            out.append(_attempt(folder, json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("skipping a graded attempt that can't be read: %s: %s", folder.name, e)
    return sorted(out, key=lambda a: a.when)


_UNSET = object()


def update(folder: Path, *, tags=_UNSET, feeling=_UNSET, note=_UNSET, discarded=_UNSET,
           wpm=_UNSET, category=_UNSET, method=_UNSET) -> Attempt:  # fmt: skip
    """Change what the student can edit about an attempt: its tags, how they felt, a note,
    whether it's discarded, and the recording's speed, kind, or word count method (an answer
    key from elsewhere doesn't know them). The score and the errors aren't editable: grade
    again to change those."""
    f = Path(folder) / GRADE_FILE
    d = json.loads(f.read_text(encoding="utf-8"))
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
    other would merge them on every attempt."""
    renamed = {o: n.strip() for o, n in renamed.items() if n.strip() and n.strip() != o}
    if not renamed:
        return
    names = tag_names(root)
    save_tag_names([renamed.get(n, n) for n in names]
                   + [new for old, new in renamed.items() if old not in names], root)  # fmt: skip
    for a in attempts(root):
        if renamed.keys() & set(a.tags):
            update(a.folder, tags=[renamed.get(t, t) for t in a.tags])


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
CSV_COLUMNS = ("when", "recording", "job", "speed_wpm", "counted_as", "kind", "minutes",
               "accuracy_percent", "errors", "words", "passed", "tags", "feeling", "note",
               "discarded", "folder")  # fmt: skip


def export_csv(rows: list[Attempt], path: Path) -> None:
    """The attempts as a spreadsheet (one row each), for Excel or a teacher."""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel reads UTF-8
        w = csv.writer(fh)
        w.writerow(CSV_COLUMNS)
        for a in rows:
            r = a.recording
            w.writerow([a.when.isoformat(sep=" ", timespec="minutes"), r.title, r.job,
                        f"{r.wpm:g}" if r.wpm else "", r.method, r.kind,
                        f"{r.minutes:g}" if r.minutes else "", percent(a.accuracy), a.errors,
                        f"{a.words:g}", "yes" if a.passed else "no", "; ".join(a.tags),
                        a.feeling or "", a.note, "yes" if a.discarded else "",
                        str(a.folder)])  # fmt: skip


def load(folder: Path) -> Grade:
    return Grade.from_dict(json.loads((Path(folder) / GRADE_FILE).read_text(encoding="utf-8")))


def delete(folder: Path, root: Path | None = None) -> None:
    """Remove one attempt (only folders inside the practice folder)."""
    root = (Path(root) if root else practice_dir()).resolve()
    folder = Path(folder).resolve()
    if folder.parent != root or not (folder / GRADE_FILE).is_file():
        raise ValueError(f"{folder} is not a saved attempt")
    shutil.rmtree(folder)
