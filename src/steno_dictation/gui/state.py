"""Shared GUI state: the job being edited, the run service, and the run lock.

Panes never talk to each other; they read and write ``AppState`` and react to its signals.
That keeps panes independent, so new ones (or second copies of one) can be added freely.

The job is held as a plain dict shaped like the job YAML (not as a parsed ``Job``), so what the
user typed round-trips unchanged, e.g. a variant naming a draft *set* stays one entry.
``parse_job`` stays the single source of truth for validation.
"""

import copy
import datetime
import re
import time
from pathlib import Path

import yaml
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from steno_dictation import layout
from steno_dictation._paths import OUTPUT_DIR
from steno_dictation.errors import UserError
from steno_dictation.service import JobService, RunBusy, RunEvent, RunInfo

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def safe_job_name(text: str) -> str:
    """Any name people type, as a job (folder) name: "Fire drill #2" -> "Fire-drill-2"
    (2026-11-01: no rules to learn; the name is made safe behind the scenes)."""
    name = re.sub(r"\s+", "-", text.strip())
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name)
    name = re.sub(r"-{2,}", "-", name).strip("-.")[:60].rstrip("-.")
    return name if name and NAME_RE.fullmatch(name) else ""


def fresh_name(today: datetime.date | None = None) -> str:
    """A job name whose output folder doesn't exist yet (``job-2026-10-22``, then ``-2``, ...),
    so a new job never shows the scripts and takes of an earlier one."""
    return unused_name(f"job-{(today or datetime.date.today()).isoformat()}")


def unused_name(base: str) -> str:
    """``base``, else ``base-2``, ``base-3``...: the first whose output folder doesn't exist, so
    a job never takes over another job's folder (its job.yaml, scripts, and recordings)."""
    jobs = OUTPUT_DIR / "jobs"
    return next(n for n in (base, *(f"{base}-{i}" for i in range(2, 10_000)))
                if not (jobs / n).exists())  # fmt: skip


def job_folder_name(path: Path) -> str | None:
    """The folder name if ``path`` is a job folder's own file (``outputs/jobs/<name>/job.yaml``)."""
    p = Path(path)
    try:
        inside = p.name == layout.JOB_FILE and p.resolve().parent.parent == (
            OUTPUT_DIR / "jobs").resolve()  # fmt: skip
    except OSError:
        return None
    return p.parent.name if inside else None


def new_job_data(name: str = "my-job") -> dict:
    return {
        "name": name,
        "idea": "",
        "guidance": "",
        "include": [],
        "exclude": [],
        "sources": [],
        "engine": "qwen3tts",
        "llm": {"provider": "ollama"},
        "drafts": [
            {"name": "qa", "category": "qa", "minutes": 5, "wpm": 225, "speakers": 3, "count": 3}
        ],  # fmt: skip
        "variants": [{"draft": "qa", "wpm_locked": True}],  # at the script's speed
    }


FRIENDLY = (  # job-file validation messages -> what to do, and where (first match wins)
    (re.compile(r"variants\[(\d+)\]: no draft named '([^']*)'"),
     lambda m: f"Recording {int(m[1]) + 1} in Pick voices & speed uses “{m[2]}”, which isn't a "
               "script set or script (anymore). Pick its script again there."),
    (re.compile(r"drafts need the job's 'idea' or 'sources'"),
     lambda m: "Say what the scripts are about in step 1, Pick a topic (or add source material)."),
    (re.compile(r"variants\[(\d+)\]: needs a 'script' file or a 'draft'"),
     lambda m: f"Recording {int(m[1]) + 1} in Pick voices & speed has no script: pick one for "
               "it, or say what it's about in step 1, Pick a topic."),
    (re.compile(r"add at least one entry under 'variants'"),
     lambda m: "Add scripts to write (step 2, Write script) or a recording (step 4, Pick "
               "voices & speed)."),
    (re.compile(r"two drafts have the same name"),
     lambda m: "Two sets of scripts have the same name: give each its own name (step 2, "
               "Write script, under More options)."),
    (re.compile(r"drafts\[(\d+)\]: give it a 'name'"),
     lambda m: f"Set {int(m[1]) + 1} in step 2, Write script, needs a name (More "
               "options shows it)."),
    (re.compile(r"drafts\[(\d+)\]: (\d+) temperatures for count (\d+)"),
     lambda m: f"Set {int(m[1]) + 1} in step 2, Write script: {m[2]} variety values "
               f"for {m[3]} scripts. Give one per script, or leave Variety on auto."),
)  # fmt: skip


def friendly(message: str) -> str:
    for pattern, text in FRIENDLY:
        m = pattern.search(message)
        if m:
            return text(m)
    return message


class SavesHeld(UserError, OSError):
    """Nothing can be saved in the jobs folder now (``AppState.hold_saves``). Also an
    ``OSError``, so whatever already copes with a file that can't be written copes with this."""


class KeyInJob(UserError, OSError):
    """The job has an API key in its text: saved, it would be in a file people share, which the
    app then refuses to open. An ``OSError`` too, as ``SavesHeld`` is."""

    def __init__(self):
        super().__init__(
            "There's an API key somewhere in this job (its topic, notes, or source text), so it "
            "wasn't saved: job files get shared. Take the key out, then save again. Keys for "
            "Claude and ChatGPT go in Settings, and RunPod's on the Rent a GPU page."
        )


def repair_job(data: dict) -> tuple[dict, list[str]]:
    """``data`` (a job file, perhaps edited by hand) in the shape the pages expect, and what
    had to be left out, for the user. Only values of the wrong kind go ("drafts: [qa]"): one
    that's merely wrong (a speed of 9000) stays, and the job's own check names it."""
    from steno_dictation.jobs import DraftSpec, Job, KeywordSpec, LLMSettings, SourceSpec, Variant

    lists = {"include": KeywordSpec, "exclude": KeywordSpec, "sources": SourceSpec,
             "drafts": DraftSpec, "variants": Variant}  # fmt: skip
    out, dropped = _fit(Job, data, "", skip={*lists, "llm", "briefs"})
    for key, cls in lists.items():
        value = data.get(key)
        if value is None:
            continue
        words = key in ("include", "exclude")
        if words and isinstance(value, (str, int, float)):
            value = [value]  # "include: fire"
        if not isinstance(value, list):
            dropped.append(key)
            continue
        out[key] = []
        for i, item in enumerate(value):
            where = f"{key}, number {i + 1}"
            if isinstance(item, (int, float)) and not isinstance(item, bool) and words:
                item = str(item)
            if isinstance(item, str) and (words or key == "sources"):
                out[key].append(item)
            elif isinstance(item, dict):
                fitted, bad = _fit(cls, item, f"{where}: ")
                dropped += bad
                if words and not fitted.get("term"):
                    dropped.append(where)
                else:
                    out[key].append(fitted)
            else:
                dropped.append(where)
    for key in ("llm", "briefs"):
        value = data.get(key)
        if isinstance(value, dict):
            if key == "llm":
                out[key], bad = _fit(LLMSettings, value, "llm: ")
            else:
                out[key] = {k: v for k, v in value.items() if isinstance(v, str)}
                bad = [
                    f"briefs: {k}" for k, v in value.items() if v is not None and k not in out[key]
                ]
            dropped += bad
        elif value is not None:
            dropped.append(key)
    # in the file's own order, so a saved job reads as before
    return {k: out[k] for k in data if k in out}, dropped


def _fit(cls, data: dict, where: str, skip=()) -> tuple[dict, list[str]]:
    """``data``'s settings that are the kind of value ``cls`` (a job dataclass) wants."""
    from dataclasses import fields

    from steno_dictation.jobs import JobError, _typed

    known, out, dropped = {f.name: f for f in fields(cls)}, {}, []
    for k, v in data.items():
        if k in skip or v is None:  # left empty ("idea:"): the default applies
            continue
        if k in known:
            try:
                v = _typed(known[k], v, k)
            except JobError:
                dropped.append(f"{where}{k}")
                continue
            if k == "temperatures" and not all(type(x) in (int, float) for x in v):
                dropped.append(f"{where}{k}")
                continue
        out[k] = v
    return out, dropped


def _same(a, b) -> bool:
    """The same job settings, exactly: 1, 1.0, and True are equal in Python, but not to
    ``parse_job``, and its first complaint depends on the order."""
    if a is b:
        return True
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(a) == list(b) and all(_same(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return a == b


class AppState(QObject):
    job_changed = Signal(str)  # who changed it (a pane's object name), so it can skip the echo
    job_reset = Signal()  # a new or opened job replaced the whole job: start every page over
    path_changed = Signal()
    dirty_changed = Signal(bool)
    validation_changed = Signal(str)  # "" when the job is valid
    run_event = Signal(object)  # RunEvent, delivered on the GUI thread
    run_changed = Signal(object)  # RunInfo, whenever the run's state may have changed
    locked_changed = Signal(bool)  # True while a run is active: job editing is off
    scripts_changed = Signal()  # script files in the output folder appeared or changed
    help_requested = Signal(str)  # a help topic id
    navigate = Signal(str)  # a page id: any part of the app can send the user to a page
    settings_changed = Signal()  # app-level settings (e.g. commercial use) changed
    undo_changed = Signal()  # what Undo / Redo would do changed
    _from_reader = Signal(object)  # internal: service thread -> GUI thread

    def __init__(self, service: JobService | None = None, parent=None):
        super().__init__(parent)
        self.service = service or JobService()
        self.job: dict = new_job_data(fresh_name())
        # Review shows this session's scripts: written since the app started, or
        # opened from an earlier session (``open_script``). Older ones stay on disk.
        self.session_start = time.time()
        self.opened_scripts: list[Path] = []
        self.path: Path | None = None
        self.dirty = False
        self.error = ""
        self.locked = False
        self._holding = ""  # why nothing can be saved now ("" = it can): ``hold_saves``
        self._moved: tuple[Path, Path] | None = None  # the jobs folder: from, to
        self.left_out: list[str] = []  # what ``open`` couldn't read in the job file
        # Service listeners run on its reader thread. A queued connection hands each event to
        # the GUI thread, the only thread allowed to touch widgets.
        self._from_reader.connect(self._on_service_event, Qt.ConnectionType.QueuedConnection)
        self._unsubscribe = self.service.subscribe(self._from_reader.emit)
        from steno_dictation.gui.system_info import SystemInfo

        self.system = SystemInfo(self)  # hardware, Ollama, keys; live readings
        self.settings: dict = {}  # app-level choices (theme, commercial use), saved by the window
        self.grade_request: Path | None = None  # a recording the Grade page should open
        # Undo/redo of job edits: snapshots of the whole job (it's small). Rapid edits to the
        # same field (typing) merge into one step.
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._last_edit: tuple = ((), 0.0)
        self._parsed: tuple | None = None  # (settings, their Job, or its error): ``parsed``
        self._validate_timer = QTimer(self, singleShot=True, interval=250)
        self._validate_timer.timeout.connect(self.validate)
        self.validate()

    # --- the job --------------------------------------------------------------------------
    def get(self, *path, default=None):
        node = self.job
        for key in path:
            if isinstance(node, dict):
                node = node.get(key, default)
            elif isinstance(node, list) and isinstance(key, int) and key < len(node):
                node = node[key]
            else:
                return default
        return node

    def set(self, path: tuple, value, source: str = "", with_last: bool = False) -> None:
        """Set a value (None removes the key, so the job's default applies). The value it has
        already is no edit: leaving a field untouched mustn't mark the job unsaved or clear
        Redo. So give it a changed copy, never the job's own list or dict changed in place.
        ``with_last``: it follows from the edit just made, and Undo takes both back at once."""
        if self.locked:
            return  # belt and braces: editors are disabled while a run is active
        if self._has(path, value):
            return
        if not with_last:
            self._remember(path)
        node = self.job
        for key in path[:-1]:
            node = node.setdefault(key, {}) if isinstance(node, dict) else node[key]
        if value is None and isinstance(node, dict):
            node.pop(path[-1], None)
        else:
            node[path[-1]] = value
        self._changed(source)

    def set_many(self, values: dict, source: str = "") -> None:
        """Set several of the job's settings at once ({key: value}), as one undo step."""
        changed = {k: v for k, v in values.items() if not self._has((k,), v)}
        if self.locked or not changed:
            return
        self.end_step()
        self._remember(tuple(changed))
        self.end_step()
        for key, value in changed.items():
            if value is None:
                self.job.pop(key, None)
            else:
                self.job[key] = value
        self._changed(source)

    def _has(self, path: tuple, value) -> bool:
        """Whether the job has this value there (None: nothing there)."""
        now = self.get(*path)
        # (the very same list or dict may have been changed in place: that can't be told)
        return now == value and not (now is value and isinstance(value, (list, dict)))

    def replace_job(self, data: dict, source: str = "") -> None:
        if self.locked:
            return
        self.job = copy.deepcopy(data)
        self._changed(source)

    UNDO_LIMIT = 200
    MERGE_S = 1.5  # edits to one field this close together are one undo step

    def _remember(self, path: tuple) -> None:
        now = time.monotonic()
        last_path, last_t = self._last_edit
        if not (path == last_path and now - last_t < self.MERGE_S and self._undo):
            self._undo.append(copy.deepcopy(self.job))
            del self._undo[: -self.UNDO_LIMIT]
        self._last_edit = (path, now)
        if self._redo:
            self._redo.clear()
        self.undo_changed.emit()

    def end_step(self) -> None:
        """The next edit is an undo step of its own, even right after typing in the same
        field (a button that replaces the whole field, such as Surprise me)."""
        self._last_edit = ((), 0.0)

    def can_undo(self) -> bool:
        return bool(self._undo) and not self.locked

    def can_redo(self) -> bool:
        return bool(self._redo) and not self.locked

    def undo(self) -> None:
        if self.can_undo():
            self._redo.append(copy.deepcopy(self.job))
            self._restore(self._undo.pop())

    def redo(self) -> None:
        if self.can_redo():
            self._undo.append(copy.deepcopy(self.job))
            self._restore(self._redo.pop())

    def _restore(self, data: dict) -> None:
        self.job = data
        self._last_edit = ((), 0.0)
        self._changed("undo")  # "undo" is no page's source: every page refreshes
        self.undo_changed.emit()

    def clear_undo(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self.undo_changed.emit()

    def _changed(self, source: str) -> None:
        self._set_dirty(True)
        self.job_changed.emit(source)
        self._validate_timer.start()

    def _set_dirty(self, dirty: bool) -> None:
        if dirty != self.dirty:
            self.dirty = dirty
            self.dirty_changed.emit(dirty)

    def app_choices(self) -> dict:
        """Job options the app sets for every job: the pace check always runs (it's how a
        recording is known to be at the right speed), videos get AI pictures unless Settings
        turns them off, and recordings are made where step 5 says (``compute``)."""
        return {
            "asr": True,
            "illustrate": bool(self.settings.get("illustrate", True)),
            "auto_retry": bool(self.settings.get("auto_retry", True)),
            "compute": self.compute(),
        }

    def compute(self) -> str:
        """Where recordings are made: "local", or "runpod" when chosen in step 5 (or when this
        copy has no graphics card libraries). It's this person's choice for every job, never a
        job file's: opening someone else's file mustn't spend money."""
        from steno_dictation.service import runpod
        from steno_dictation.service.compute import runpod_only

        chosen = self.settings.get("compute") == "runpod" and runpod.available()
        return "runpod" if chosen or runpod_only() else "local"

    def save_rental_choices(self) -> None:
        """Give the run's own process the RunPod choices (``service.spend``)."""
        from steno_dictation.service import runpod, spend

        spend.save_choices(runpod.choices(self.settings.get("runpod")))

    def parsed(self):
        """The job as run (``parse_job(job_yaml())``), worked out once per change: every page
        asks at every key press. Everyone gets the same ``Job``: read it, never change it.
        Raises ``JobError``. It's compared with the settings it came from each time, so it
        can't be out of date, whoever changed them (comparing texts that are the same object,
        such as a long pasted source, takes no time)."""
        from steno_dictation.jobs import JobError, job_from_data

        data = {**self.job, **self.app_choices()}
        if self._parsed is None or not _same(self._parsed[0], data):
            data, job, error = copy.deepcopy(data), None, ""
            try:
                job = job_from_data(copy.deepcopy(data))
            except JobError as e:
                error = str(e)
            self._parsed = (data, job, error)
        _, job, error = self._parsed
        if job is None:
            raise JobError(error)
        return job

    def job_yaml(self) -> str:
        """The job as run and saved: its settings plus the app's (``app_choices``)."""
        data = {**self.job, **self.app_choices()}
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)

    def validate(self) -> str:
        from steno_dictation.jobs import JobError

        name = str(self.job.get("name") or "")
        try:
            if not NAME_RE.fullmatch(name):
                raise JobError(
                    "job name: use letters, digits, - _ . (it names the output folder); "
                    "rename the job with the pencil next to its name"
                )
            self.parsed()
            error = ""
        except JobError as e:
            error = friendly(str(e))
        if error != self.error:
            self.error = error
            self.validation_changed.emit(error)
        return error

    def output_dir(self) -> Path:
        return OUTPUT_DIR / "jobs" / str(self.job.get("name") or "job")

    def request_grade(self, recording: Path) -> None:
        """Open the Grade page with ``recording`` (a recording's folder) picked."""
        self.grade_request = Path(recording)
        self.navigate.emit("grade")

    # --- scripts ----------------------------------------------------------------------------
    def planned_scripts(self) -> list[tuple[str, Path]]:
        """Every script the job asks for (drafts, then takes that write their own), by name
        and where it is (or will be) on disk."""
        from steno_dictation.jobs import JobError

        out_dir = self.output_dir()
        try:
            job = self.parsed()
        except JobError:
            found = sorted(layout.scripts_dir(out_dir).glob(f"*/{layout.SCRIPT}"))
            return [(p.parent.name, p) for p in found if self.script_status(p) == "session"]
        from steno_dictation.jobs import script_source

        items = [(n, layout.draft_dir(out_dir, n) / layout.SCRIPT) for n in job.draft_index()]
        for v in job.variants:  # takes that write their own (an NCRA/actual pair shares one)
            path = None if v.draft or v.script else script_source(job, v, out_dir)
            if path is not None and path.parent.name == v.label():
                items.append((v.label(), path))
        return items

    def script_status(self, path: Path) -> str:
        """Is a script "session" (in use: written or opened in this session, or a recording's own
        that still fits the job), "earlier" (a run writes a new one), or "missing"?"""
        path = Path(path)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return "missing"
        from steno_dictation.jobs import is_copy

        if path.parent.parent == layout.recording_dir(self.output_dir(), "x").parent and is_copy(
                layout.Take(path.parent)):  # fmt: skip
            return "earlier"  # a draft's or a file's: a recording never takes it for its own
        if mtime >= self.session_start or path.resolve() in self._opened():
            return "session"
        return "session" if self._own_script_fits(path) else "earlier"

    def _own_script_fits(self, path: Path) -> bool:
        """A script a recording of this job wrote for itself, from the topic and settings the
        job still has: it stays in use (a new one would replace the finished recording)."""
        if path.parent.parent != layout.recording_dir(self.output_dir(), "x").parent:
            return False
        from steno_dictation.jobs import JobError, own_script_fits, script_source

        try:
            job = self.parsed()
        except JobError:
            return False
        out_dir = self.output_dir()
        return any(own_script_fits(job, v, out_dir) for v in job.variants
                   if not v.draft and not v.script
                   and script_source(job, v, out_dir) == path)  # fmt: skip

    def _opened(self) -> "set[Path]":  # (the class defines set())
        return {p.resolve() for p in self.opened_scripts}

    def open_script(self, path: Path) -> None:
        """Bring a script from an earlier session into this one: it shows in Review,
        and (if it's one of this job's drafts) runs use it instead of writing a new one."""
        path = Path(path)
        if path.resolve() not in self._opened():
            self.opened_scripts.append(path)
        self.scripts_changed.emit()

    def archive_earlier_drafts(self) -> list[Path]:
        """Move this job's scripts from earlier sessions (not opened again) out of the way, so
        a run writes new ones: drafts, and the scripts recordings wrote for themselves if the
        topic or settings changed since (their audio stays). Returns where they went."""
        from steno_dictation.service.scripts import archive

        old = [p.parent for _, p in self.planned_scripts() if self.script_status(p) == "earlier"]
        moved = archive(old, self.output_dir())
        if moved:
            self.scripts_changed.emit()
        return moved

    # --- files ----------------------------------------------------------------------------
    def new(self) -> None:
        """A blank job with its own (empty) output folder: nothing from the last job shows."""
        if self.locked:
            return
        self.replace_job(new_job_data(fresh_name()))
        self.clear_undo()
        self.opened_scripts = []
        self.path = None
        self._set_dirty(False)
        self.job_reset.emit()
        self.path_changed.emit()
        self.scripts_changed.emit()

    def open(self, path: Path, template: bool = False) -> None:
        """Load a job file. Refuses files with credentials or that aren't job files; anything
        else loads, even if invalid, so it can be fixed here (the problems show as usual).
        Settings of the wrong kind are left out and named in ``left_out`` (``repair_job``).
        ``template`` (an example): it isn't this job's file, so Save goes to the job folder."""
        from steno_dictation.jobs import check_no_credentials, read_job_text

        text = read_job_text(path)
        data = check_no_credentials(text, str(path))
        if not isinstance(data, dict):
            raise ValueError(f"{path} is not a job file (expected a mapping)")
        data, self.left_out = repair_job(data)
        folder = None if template else job_folder_name(Path(path))
        if folder and data.get("name") != folder:
            data["name"] = folder  # a copied job folder: it's this folder's job, not the original's
        elif template and data.get("name"):
            data["name"] = unused_name(str(data["name"]))  # an example opened again: a new job
        self.replace_job(data)
        self.clear_undo()
        self.opened_scripts = []
        self.path = None if template else Path(path)
        if not template:
            self.remember_recent(Path(path))
        self._set_dirty(False)
        self.job_reset.emit()
        self.path_changed.emit()
        self.scripts_changed.emit()

    def save_target(self) -> Path:
        """Where Save writes: the job's own folder (``outputs/jobs/<name>/job.yaml``, next to
        its scripts and recordings; it follows a rename), unless the job was opened from or
        saved as a file somewhere else."""
        own = self.output_dir() / layout.JOB_FILE
        if self.path is None:
            return own
        p = Path(self.path)
        if p.name == layout.JOB_FILE and p.resolve().parent.parent == own.resolve().parent.parent:
            return own  # another job folder's file: the job was renamed since
        return p

    def save(self, path: Path | None = None) -> Path:
        self.check_can_save(moved_ok=True)
        from steno_dictation.credentials import looks_like_key

        text = self.job_yaml()
        if looks_like_key(text):
            raise KeyInJob
        path = Path(path) if path else self.save_target()
        if self._moved:  # the folder in use now is the old one: save in the new one
            from steno_dictation.jobsfolder import rebase

            path = rebase(path, *self._moved)
        from steno_dictation.fileio import atomic_write_text

        atomic_write_text(path, text)
        self.path = path
        self._set_dirty(False)
        self.path_changed.emit()
        self.remember_recent(path)
        return path

    def hold_saves(self, on: bool, moved: tuple[Path, Path] | None = None) -> None:
        """While the jobs folder is being moved (``on``), nothing is saved in it, edited, or
        run. ``moved`` (from, to): it was moved, so that lasts until the app starts again,
        except that the job file itself saves in the new folder."""
        self._moved = moved
        self._holding = (
            f"Your jobs were moved to {moved[1]}. Close the app and open it again to go on."
            if moved
            else "Your jobs are being moved to another folder. Try again when that's done."
            if on
            else ""
        )
        self._set_locked()

    def check_can_save(self, moved_ok: bool = False) -> None:
        """Raises ``SavesHeld`` if a file saved in the jobs folder now would be lost
        (``hold_saves``). Call it before saving a grade, a script, or anything else there."""
        if self._holding and not (moved_ok and self._moved):
            raise SavesHeld(self._holding)

    RECENT_LIMIT = 8

    def recent_jobs(self) -> list[Path]:
        """Job files opened or saved lately, newest first, that still exist."""
        return [Path(p) for p in self.settings.get("recent_jobs", []) if Path(p).is_file()]

    def remember_recent(self, path: Path) -> None:
        p = str(Path(path).resolve())
        recent = [x for x in self.settings.get("recent_jobs", []) if x != p]
        self.settings["recent_jobs"] = [p, *recent][: self.RECENT_LIMIT]

    # --- runs -----------------------------------------------------------------------------
    @property
    def run(self) -> RunInfo:
        return self.service.info

    def preflight(self, scripts_only: bool, regenerate: bool = False, rerecord: bool = False,
                  run=None):  # fmt: skip
        """What would stop (or slow) a run now: ``service.preflight.check`` on this job.
        Scripts will be written (so the writer must be there) when they're rewritten, or when
        earlier-session scripts are about to be moved away (``archive_earlier_drafts``).
        ``run(check)`` makes the check, a call without arguments, and returns its answer: the
        window makes it on another thread, so the check gets a parsed job of its own, and
        everything read from this object is read first."""
        from steno_dictation.service import preflight

        job = copy.deepcopy(self.parsed())
        if job.compute == "runpod":
            self.save_rental_choices()
        writes = regenerate or any(
            self.script_status(p) == "earlier" for _, p in self.planned_scripts()
        )
        out_dir, hardware = self.output_dir(), self.system.hw

        def check():
            return preflight.check(job, out_dir, scripts_only, rerecord=rerecord,
                                   hardware=hardware, will_write=writes)  # fmt: skip

        return run(check) if run else check()

    def start_run(self, scripts_only: bool, regenerate: bool = False,
                  rerecord: bool = False) -> int:  # fmt: skip
        """Raises JobError / RunBusy / OSError for the caller to show."""
        self.check_can_save()
        if self.validate():
            from steno_dictation.jobs import JobError

            raise JobError(self.error)
        if self.compute() == "runpod":
            self.save_rental_choices()
        # never reuse an earlier session's scripts silently (done under the run's locks)
        run_id = self.service.start(self.job_yaml(), self.output_dir(), scripts_only, regenerate,
                                    prepare=self.archive_earlier_drafts,
                                    rerecord=rerecord)  # fmt: skip
        self._refresh_lock()  # now, not when the queued "starting" event arrives
        return run_id

    def stop_run(self) -> bool:
        return self.service.stop()

    def shutdown(self, timeout: float = 30.0) -> None:
        self._unsubscribe()
        self.service.shutdown(timeout)

    def _on_service_event(self, ev: RunEvent) -> None:
        if ev.type == "script":
            self.scripts_changed.emit()
        self.run_event.emit(ev)
        if ev.type == "state":
            # Events from a finished run can arrive after a new one started, so the state
            # always comes from the service's current snapshot, never from the event.
            self._refresh_lock()
            if not self.run.active:
                self.scripts_changed.emit()

    def _refresh_lock(self) -> None:
        info = self.run
        self.run_changed.emit(info)
        self._set_locked()

    def _set_locked(self) -> None:
        locked = self.run.active or bool(self._holding)
        if locked != self.locked:
            self.locked = locked
            self.locked_changed.emit(locked)


__all__ = ["AppState", "RunBusy", "SavesHeld", "fresh_name", "job_folder_name", "new_job_data",
           "repair_job", "unused_name"]  # fmt: skip
