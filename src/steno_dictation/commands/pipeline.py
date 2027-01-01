"""The whole pipeline in one command: ``steno make`` (from options), ``steno batch`` (from a job
file), and ``steno settings`` (what a job file or ``--set`` can say).

``make`` builds the same job a job file holds and sends it through ``jobs.parse_job`` and
``jobs.run_job``, like ``batch`` and the app's window, so there is one set of rules. What it adds
is the folder: ``run_job`` reuses any script already saved under the same name, so ``make`` goes on
in a job's folder only when that job was made from the same inputs (``changed_inputs``)."""

import re
import shutil
import sys
import textwrap
from pathlib import Path

from steno_dictation import layout
from steno_dictation.commands.common import (
    add_llm_args,
    csv,
    log,
    plain_failure,
    print_json,
    refuse,
    say,
    voice_choices,
)
from steno_dictation.errors import UserError
from steno_dictation.service.compute import runpod_only
from steno_dictation.tts import ENGINES

TEST_WPM = {"qa": 225, "jury_charge": 200, "literary": 180}  # as in the app's Quick start
MINUTES, QA_SPEAKERS = 5, 3  # the same
KIND_NAMES = {"qa": "Q&A", "jury_charge": "jury charge", "literary": "literary"}


# --- shared by make and batch --------------------------------------------------------------------
def may_rent(job, yes: bool, out_dir: Path, remake: bool = False, checked: bool = False) -> bool:
    """Before ``steno batch`` or ``make`` rents a GPU (the GUI asks in
    ``runpod_card.confirm_rental``): what would stop it, roughly what it costs, and a yes, typed or
    given as --yes. A job file can come from someone else, so its ``compute: runpod`` is never
    enough by itself. ``remake``: the run makes recordings again even if they're there now.
    ``checked``: the checks before the run have said what would stop it."""
    from steno_dictation.jobs import recording_minutes
    from steno_dictation.service import rental, runpod, spend

    if not checked:
        problems, warnings = rental.check(job, out_dir, remake)
        if problems:
            refuse("\n".join(problems), sys.stdout)
            return False
        for w in warnings:
            print(f"warning: {w}")
    choices = spend.saved_choices()
    minutes = sum(recording_minutes(job, v, quick=False) for v in job.variants)
    minutes, dollars = runpod.estimate(minutes, choices)
    limit = choices["monthly_limit"]
    try:
        spent = f"${spend.month_spent():.2f}"
    except spend.LedgerUnreadable:  # only a warning above, when the recordings are made
        spent = "unknown"
    print(f"This rents a GPU from RunPod, paid from your RunPod credit: very roughly "
          f"{minutes:.0f} minutes of GPU time, ${dollars:.2f}. Spent this month: "
          f"{spent} (" + (f"limit ${limit}" if limit else "no limit") + "). "
          "The script's text and the finished sound are sent to RunPod.")  # fmt: skip
    if yes:
        return True
    if not sys.stdin.isatty():
        refuse("Add --yes to rent without being asked.", sys.stdout)
        return False
    try:
        return input("Rent it? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:  # (Windows calls NUL a terminal)
        refuse("Add --yes to rent without being asked.", sys.stdout)
        return False


def will_rent(job, args) -> bool:
    return job.compute == "runpod" and bool(job.variants) and not args.scripts_only


def nothing_to_rent(job, args, out: Path) -> bool:
    """Every recording is made and checked as this job asks: only MP3s or videos may be left, and
    this computer makes those. The run then isn't allowed to rent, so nobody has to be asked."""
    from steno_dictation.pipeline.export import read_render

    return not (args.rerecord or args.regenerate) and all(
        made_already(job, v, out) == "" and (not job.asr or read_render(
            layout.Take(layout.recording_dir(out, v.label()))).get("checked"))
        for v in job.variants)  # fmt: skip


def run(job, out: Path, args, what: str, log=say, **options) -> bool:
    """Run the job, holding the same locks the GUI takes: one run at a time, never two in one
    folder. False if another run is going."""
    from steno_dictation.jobs import run_job
    from steno_dictation.service import RunBusy
    from steno_dictation.service.jobservice import RunLocks

    locks = RunLocks(out)
    try:
        locks.acquire(what)
    except RunBusy as e:
        refuse(e, sys.stdout)
        return False
    try:
        run_job(job, out, args.scripts_only, args.regenerate, rerecord=args.rerecord, log=log,
                **options)  # fmt: skip
    finally:
        locks.release()
        if job.compute == "runpod":
            from steno_dictation.service import rental

            if rental.not_cancelled():  # after Ctrl+C too: it may still cost money
                refuse(f"warning: {rental.STILL_RUNNING}")
    return True


def apply_settings(data: dict, pairs: list[str] | None) -> None:
    """``--set KEY=VALUE``: put job settings, by name, into a job's data. ``jobs.parse_job`` checks
    the values afterwards; here only what it couldn't say plainly."""
    from dataclasses import fields

    from steno_dictation.credentials import looks_like_key
    from steno_dictation.jobs import _SECRET_KEYS, Job, LLMSettings

    known = {f.name: _type_name(f.type) for f in fields(Job)}
    known |= {f"llm.{f.name}": _type_name(f.type) for f in fields(LLMSettings)}
    for pair in pairs or []:
        key, eq, raw = pair.partition("=")
        key = key.strip()
        if _SECRET_KEYS.search(key) or looks_like_key(pair):  # never repeats what was typed
            raise UserError("--set: that looks like an API key or a password. Keys never go in a "
                           "job, which people share: `steno keys set ...` keeps them "
                           "safely.")  # fmt: skip
        if not eq or not key:
            raise UserError("--set: write it as NAME=VALUE, with no spaces around the =, e.g. "
                           "--set video=true")  # fmt: skip
        section, _, name = key.partition(".")
        if name and section in ("voices", "briefs"):  # their names are the user's, or parse_job's
            kind = "text"
        elif key in known:
            kind = known[key]
        else:
            raise UserError(_no_such_setting(key))
        value = _set_value(raw, kind, key)
        if not name:
            data[key] = value
            continue
        if data.get(section) is None:
            data[section] = {}
        if not isinstance(data[section], dict):
            raise UserError(f"The job's {section} should be a list of settings (name: value).")
        data[section][name] = value


def _set_value(raw: str, kind: str, key: str):
    """The value of a ``--set``: YAML, except that text is taken as typed ("Exhibit #4: the knife"
    would lose half of itself as YAML)."""
    import yaml

    if kind == "text":
        quoted = len(raw) > 1 and raw[0] == raw[-1] and raw[0] in "'\""
        if not quoted:
            return None if raw.strip().lower() in ("", "null", "~") else raw
        try:
            value = yaml.safe_load(raw)
        except yaml.YAMLError:  # "Fire!" she said, "Run!"
            return raw
        return value if isinstance(value, str) else raw
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        raise UserError(f"--set {key}: '{raw}' can't be read. It should be {kind}.") from None


def _no_such_setting(key: str) -> str:
    import difflib

    names = [r["name"] for r in setting_rows()]
    last = key.rpartition(".")[2]
    inner = [n for n in names if n in (f"drafts.{last}", f"variants.{last}")]
    text = f"There's no job setting called '{key}'."
    if inner:
        text += (f" Each set of scripts (drafts) or recording (variants) has its own '{last}': "
                 "change it there, in the job file, or use `steno make`'s options.")  # fmt: skip
    elif close := difflib.get_close_matches(key, names, 1):
        text += f" Did you mean '{close[0]}'?"
    return text + " `steno settings` lists them all."


def check_first(job, out: Path, args) -> bool:
    """The checks the GUI makes before a run, said on the terminal. False if one would stop it."""
    from steno_dictation.service import preflight

    found = preflight.check(job, out, args.scripts_only, will_write=args.regenerate,
                            rerecord=args.rerecord)  # fmt: skip
    problems = _missing_files(job) + _unknown_voices(job) + found.problems
    for w in found.warnings + _trimmed_words(job):
        say(f"warning: {w}")
    for p in problems:
        refuse(f"problem: {p}", sys.stdout)
    if any("Set up" in p for p in problems):
        print("(Set up is `steno setup` on the command line.)")
    if any("Cloud script writers" in p for p in problems):
        print(f"(To add a key on the command line: steno keys set {job.llm.provider}.)")
    return not problems


def _missing_files(job) -> list[str]:
    files = [v.script for v in job.variants if v.script] + [s.file for s in job.sources if s.file]
    return [f"There's no file {f}. Check its name and folder, then try again."
            for f in dict.fromkeys(files) if not Path(f).is_file()]  # fmt: skip


def _scripts(job, out: Path) -> list[tuple]:
    """The scripts a job writes: (name, file, whether it's there, kind, speakers, minutes, WPM,
    temperature)."""
    from steno_dictation.jobs import is_copy, script_source

    scripts = []
    for name, (d, temperature, _) in job.draft_index().items():
        path = layout.draft_dir(out, name) / layout.SCRIPT
        scripts.append((name, path, path.is_file(), d.category, d.speakers, d.minutes, d.wpm,
                        temperature))  # fmt: skip
    for v in job.variants:
        path = script_source(job, v, out)
        if v.draft or v.script or path.parent.name != v.label():
            continue  # reads a script from elsewhere
        there = path.is_file() and not is_copy(layout.Take(path.parent))
        scripts.append((v.label(), path, there, v.category, v.speakers, v.length(), v.wpm,
                        v.temperature))  # fmt: skip
    return scripts


def _trimmed_words(job) -> list[str]:
    """A recording that reads only the first part of its script must still have every word asked
    for (``run_job`` refuses to record it otherwise, once the script is written)."""
    cut = []
    for v in job.variants:
        spec = job.draft_index()[v.draft][0] if v.draft and v.minutes and job.include else None
        if spec and v.minutes * v.wpm < 0.95 * spec.minutes * spec.wpm:
            cut.append(v.label())
    if not cut:
        return []
    return [f"{', '.join(cut)}: read{'s' * (len(cut) == 1)} only the first part of the script, and "
            "the words to include must all be in that part. If they aren't, the run stops after "
            "the script is written and says which are missing."]  # fmt: skip


def _unknown_voices(job) -> list[str]:
    """Voices picked by a name the engine doesn't have: the run would fail only after the scripts
    are written."""
    out = []
    for engine in sorted({v.engine or job.engine for v in job.variants}):
        picked = [*job.voices.values()]
        picked += [x for v in job.variants if (v.engine or job.engine) == engine
                   for x in v.voices.values()]  # fmt: skip
        if not picked:
            continue
        if engine == "kokoro":
            from steno_dictation.tts.kokoro import KOKORO_VOICES as known
        else:
            from steno_dictation.voicelib import library

            known = library()
        out += [f"There's no voice called '{x}'. `steno voices --engine {engine}` lists them."
                for x in dict.fromkeys(picked) if x not in known]  # fmt: skip
    return out


def show_plan(job, out: Path, args) -> None:
    """What a run would do, for ``--dry-run``. (``print``, not ``say``: the idea isn't for logs.)"""
    from steno_dictation.jobs import recording_minutes, script_source

    print(f"Job: {job.name}\nFolder: {out}")
    if job.idea.strip():
        print(textwrap.fill(f"About: {' '.join(job.idea.split())}", 98, subsequent_indent="  "))
    if job.sources:
        print(f"Sources: {len(job.sources)}")

    scripts = _scripts(job, out)
    to_write = {path for _, path, there, *_ in scripts if args.regenerate or not there}
    if scripts:
        print(f"Scripts (writer: {job.llm.provider}, {job.llm.model or 'its usual model'}):")
    for name, path, there, kind, speakers, minutes, wpm, temperature in scripts:
        state = "to write" if not there else "already written, " + (
            "would be written again" if path in to_write else "used as it is")  # fmt: skip
        voices = f", {speakers} speakers" if kind == "qa" else ""
        print(f"  {name}: {KIND_NAMES[kind]}{voices}, {minutes:g} minutes at {wpm:g} WPM (about "
              f"{minutes * wpm:,.0f} words), temperature {temperature:g}: {state}")  # fmt: skip

    if args.scripts_only or not job.variants:
        print("Recordings: none in this run")
        return
    engines = ", ".join(sorted({v.engine or job.engine for v in job.variants}))
    where = ("on a rented GPU (a real run says what it costs and asks first)"
             if job.compute == "runpod" else "on this computer")  # fmt: skip
    print(f"Recordings (voices: {engines}, {where}):")
    for v in job.variants:
        there = made_already(job, v, out)
        if there is None:
            state = "to make"
        elif args.rerecord or script_source(job, v, out) in to_write:
            state = "already made, would be made again"
        else:
            state = "already made, " + ("would be made again (its " + there + " changed)" if there
                                        else "used again")  # fmt: skip
        counted = "actual words" if (v.method or job.method) == "actual" else "NCRA"
        reads = f", reads {Path(v.script).name}" if v.script else ""
        print(f"  {v.label()}: {v.wpm:g} WPM ({counted}), about "
              f"{recording_minutes(job, v, quick=False):.1f} minutes{reads}: {state}")  # fmt: skip
    extras = [name for on, name in (
        (job.introductions, "speaker introductions"), (job.asr, "speech check"), (job.mp3, "MP3s"),
        (job.video, "videos with " + ("pictures" if job.illustrate else "a title card")),
    ) if on]  # fmt: skip
    print(f"Also: {', '.join(extras) or 'nothing (WAV files and answer keys only)'}")
    print(f"Finished files go in: {layout.media_dir(out)}")


def made_already(job, v, out: Path) -> str | None:
    """None if this recording isn't there yet; "" if a run would use it again as it is; else what
    changed since ("script" or "settings"), so that a run would replace it."""
    from steno_dictation.jobs import cast_voices, recording_text, script_cast
    from steno_dictation.pipeline.export import fingerprint, read_render, reusable, text_hash
    from steno_dictation.pipeline.pacing import PacingConfig
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.wordcount import CountMethod

    files = layout.Take(layout.recording_dir(out, v.label()))
    was = read_render(files)
    if not was or not files.wav.is_file():
        return None
    try:
        text = recording_text(job, v, out)
    except OSError:  # its script is gone, and will be written again
        return "script"
    if was.get("text") != text_hash(text):
        return "script"
    engine = v.engine or job.engine  # from here on as ``run_job`` plans it
    voices = cast_voices(parse_script(text), engine, {**job.voices, **v.voices},
                         script_cast(job, v, out))  # fmt: skip
    cfg = PacingConfig(target_wpm=v.wpm, method=CountMethod(v.method or job.method),
                       noise_dbfs=v.noise_dbfs, seed=job.seed if v.seed is None else v.seed,
                       )  # fmt: skip
    same = reusable(files, fingerprint(text, voices, engine, cfg, job.introductions))
    return "" if same else "settings"


def dry_run(job, out: Path, args) -> int:
    show_plan(job, out, args)
    print()
    ready = check_first(job, out, args)
    print("Nothing was made (--dry-run). " + ("It's ready to run." if ready else
          "The problems above would stop it."))  # fmt: skip
    return 0 if ready else 1


# --- steno batch ---------------------------------------------------------------------------------
def _load_batch(args):
    """The job file, with ``--set`` applied before it's checked."""
    from steno_dictation.jobs import check_no_credentials, load_job, parse_job, read_job_text

    path = Path(args.job)
    if not args.set:
        return load_job(path)
    import yaml

    data = check_no_credentials(read_job_text(path), str(path))
    if isinstance(data, dict):  # else parse_job says what's wrong with it
        apply_settings(data, args.set)
    return parse_job(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), str(path))


@plain_failure
def cmd_batch(args) -> int:
    import yaml

    from steno_dictation.jobs import JobError

    try:
        if not Path(args.job).is_file():
            raise JobError(f"There's no file {args.job}. Check its name and folder.")
        job = _load_batch(args)
    except (JobError, OSError, yaml.YAMLError) as e:
        refuse(f"job file problem: {e}", sys.stdout)
        return 1
    # the run saves the job in its own folder, to be opened or run again from anywhere
    for v in job.variants:
        v.script = v.script and str(Path(v.script).resolve())
    for s in job.sources:
        s.file = s.file and str(Path(s.file).resolve())
    if args.engine:
        job.engine = args.engine
    if args.llm_provider:
        job.llm.provider = args.llm_provider
    if args.llm_model:
        job.llm.model = args.llm_model
    if args.no_asr:
        job.asr = False
    if args.compute:
        job.compute = args.compute
    elif runpod_only():
        job.compute = "runpod"  # as the window does; it still asks before renting
    out = Path(args.out) if args.out else layout.job_dir(job.name)
    _check_not_theirs(out)
    if not args.regenerate:
        _check_scripts_fit(job, out)
    if args.dry_run:
        return dry_run(job, out, args)
    rent = will_rent(job, args) and not nothing_to_rent(job, args, out)
    if rent and not may_rent(job, args.yes, out, args.rerecord or args.regenerate):
        return 1
    return 0 if run(job, out, args, f"steno batch {job.name}", rent=rent) else 1


def _check_not_theirs(out: Path) -> None:
    """A run tidies its folder (``layout.migrate_job`` moves scripts and recordings from earlier
    versions), so it never starts in a folder of the person's own files."""
    if out.is_file():
        raise UserError(f"--out: {out} is a file. Give it a folder, which can be a new one.")
    if not out.is_dir() or (out / layout.JOB_FILE).is_file() or out.parent == layout.jobs_dir():
        return
    ours = {layout.SCRIPTS, layout.RECORDINGS, layout.MEDIA, layout.SOURCES, layout.LOGS,
            layout.EARLIER}  # fmt: skip
    if any(p.name not in ours and not p.name.startswith(".") for p in out.iterdir()):
        raise UserError(f"--out: {out} has other files in it, and a job's folder gets rearranged. "
                        f"Give it a folder of its own, e.g. {out / 'dictation'}")  # fmt: skip


def _check_scripts_fit(job, out: Path) -> None:
    """``run_job`` uses the scripts it finds in the job's folder. If they're about something else
    (another job with the same name, or --set idea=...), stop; if they were written with other
    settings, say so."""
    from steno_dictation.jobs import made_from

    chosen = {"seed": job.seed, "llm": {"provider": job.llm.provider, "model": job.llm.model}}
    changed = [c for made in _script_changes(job, out, chosen).values() for c in made or []]
    for v in job.variants:
        if v.draft or v.script:
            continue
        now = made_from(job, v.category, v.length() * v.wpm, v.speakers, v.temperature, 0)
        changed += _made_changes(layout.recording_dir(out, v.label()), now, {}) or []
    written = any(there for _, _, there, *_ in _scripts(job, out))
    if written and not changed and _source_edited(job, out):
        changed = [_EDITED_SOURCE]
    changed = list(dict.fromkeys(changed))
    if about := [c for c in changed if c in _ABOUT]:
        raise UserError(
            f"The scripts already in {out} were written with a different {', '.join(about)}, so "
            "they'd be recorded instead of what this job asks for. Give this job another name (or "
            "--out folder), or add --regenerate to write its scripts again there: the old ones "
            "are kept in its earlier-scripts folder, and its recordings are replaced."
        )
    if changed:
        say(f"warning: the scripts already in {out} were written with a different "
            f"{', '.join(changed)}, and are used as they are. --regenerate writes them "
            "again.")  # fmt: skip


# --- steno make: from options to a job -----------------------------------------------------------
def _number(text: str | float, option: str) -> float | int:
    try:
        x = float(text)
    except ValueError:
        raise UserError(f"{option}: '{text}' isn't a number.") from None
    return int(x) if x.is_integer() else x


def _keyword(text: str) -> dict:
    """``testify`` or ``testify:2``."""
    from steno_dictation.jobs import MAX_USES

    term, colon, n = text.rpartition(":")
    if not (colon and n.strip().isdigit()):
        return {"term": text}
    if not 1 <= int(n) <= MAX_USES:  # (an older job file's higher number is lowered instead)
        raise UserError(f"--include: ask for '{term}' 1 to {MAX_USES} times, not {n}.")
    return {"term": term.strip(), "min": int(n)}


def _source(item: str) -> dict:
    """A source as the job holds it: a web address, a file (its full path), or text."""
    from dataclasses import asdict

    from steno_dictation.generate.sources import FILE_TYPES
    from steno_dictation.jobs import _source_spec

    item = item.strip()
    if not item:
        raise UserError("--source: it's empty. Give a web address, a file, or text.")
    try:
        there = Path(item).expanduser().is_file()
    except (OSError, ValueError):  # a long text, say
        there = False
    spec = _source_spec({"file": item} if there else item, "--source")
    if spec.file:
        if Path(spec.file).suffix.lower() not in FILE_TYPES:
            raise UserError(f"--source: {Path(spec.file).name} is a kind of file the app can't "
                            f"read. Use one of these: {', '.join(FILE_TYPES)}")  # fmt: skip
        path = Path(spec.file).expanduser().resolve()
        if not path.is_file():
            raise UserError(f"--source: there's no file {path}. Check its name and folder.")
        spec.file = str(path)
    return {k: v for k, v in asdict(spec).items() if v is not None}


def _script_file(name: str) -> Path:
    """One of the user's own scripts, or a built-in passage by name (as in ``steno take``)."""
    from steno_dictation.bench.passages import passage_path

    path = Path(name).expanduser()
    if not path.is_file() and re.fullmatch(r"\w+", name):
        path = Path(str(passage_path(name)))
    if not path.is_file():
        raise UserError(f"There's no script file (or built-in passage) {name}. Check its name and "
                       "folder.")  # fmt: skip
    return path.resolve()


def _script_kind(path: Path) -> str:
    """What kind of script a file is: saved with it, or from who speaks."""
    from steno_dictation.jobs import read_script
    from steno_dictation.pipeline.script import parse_script

    speakers = parse_script(read_script(path)).speakers
    if not speakers:
        raise UserError(f"There's nothing to read aloud in {path}.")
    kind = layout.read_json(layout.script_meta(path)).get("category")
    return kind if kind in TEST_WPM else layout.category_of(speakers)


_SMALL_WORDS = frozenset("a an and as at by for from he her his in into is it its of on or over "
                         "she that the their they to who with about".split())  # fmt: skip


def short_name(text: str) -> str:
    """A short, safe folder name from an idea, a file's name, or a web address: "A deposition of
    a fire investigator about a warehouse fire" -> "deposition-fire-investigator-warehouse-fire"."""
    import hashlib
    import unicodedata

    from steno_dictation.jobs import _job_name_ok

    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain.replace("'", ""))
    words = [w for w in words if w not in _SMALL_WORDS] or words
    name = ""
    for w in words[:6]:
        if name and len(name) + 1 + len(w) > 48:
            break
        name = f"{name}-{w}" if name else w[:48]
    if not name:  # nothing in this alphabet: the same name for the same topic
        return f"job-{hashlib.sha256(text.encode()).hexdigest()[:8]}"
    return name if _job_name_ok(name) else f"job-{name}"  # "con" can't name a folder on Windows


def _named_after(data: dict) -> str:
    """The job's name when none was given: from its idea, its first script file, or its source."""
    if str(data.get("idea") or "").strip():
        return short_name(str(data["idea"]))
    files = [v["script"] for v in data.get("variants") or [] if v.get("script")]
    if files:
        return short_name(_file_title(Path(files[0])))
    if not data.get("sources"):
        raise UserError("Say what it's about: --set left the topic (idea) empty.")
    source = data["sources"][0]
    if source.get("url"):
        from urllib.parse import unquote, urlsplit

        parts = urlsplit(source["url"])
        last = Path(unquote(parts.path).rstrip("/")).stem
        return short_name(last.replace("_", " ") or parts.netloc)
    return short_name(Path(source["file"]).stem if source.get("file") else source["text"][:200])


def _file_title(path: Path) -> str:
    """What to call a script file: every script the app writes is a ``script.txt``, so those go by
    their folder."""
    return path.parent.name if path.name == layout.SCRIPT and path.parent.name else path.stem


def _own_scripts(args) -> list[dict]:
    """The recordings of ``--script``: each file at each speed, named after the file."""
    out, taken = [], set()
    for path in dict.fromkeys(_script_file(s) for s in args.script):
        kind = _script_kind(path)
        kind = args.category or kind
        stem = re.sub(r"[^A-Za-z0-9_]+", "-", _file_title(path)).strip("-_")[:48] or "script"
        names = (stem, *(f"{stem}-{n}" for n in range(2, 10_000)))  # two files called the same
        stem = next(n for n in names if n.casefold() not in taken)
        taken.add(stem.casefold())
        tail = "-actual" if args.method == "actual" else ""  # beside the NCRA one, not over it
        for wpm in _speeds(args, kind):
            v = {"name": f"{stem}-{wpm:g}wpm{tail}", "script": str(path), "category": kind,
                 "wpm": wpm}  # fmt: skip
            out.append(v)
    return out


def _speeds(args, kind: str) -> list[float]:
    given = [_number(x, "--wpm") for x in csv(args.wpm or [])]
    return list(dict.fromkeys(given)) or [TEST_WPM[kind]]


def _written_scripts(args) -> tuple[dict, list[dict]]:
    """The set of scripts to write and its recordings. With several speeds the scripts are written
    for the fastest, whose recording is the same as when it's the only one (so a speed can be
    added later); the slower ones read as much of it as fits in the same time."""
    kind = args.category or "qa"
    speeds = _speeds(args, kind)
    minutes = _number(MINUTES if args.minutes is None else args.minutes, "--minutes")
    draft = {"name": kind, "category": kind, "minutes": minutes, "wpm": max(speeds)}
    if kind == "qa":
        draft["speakers"] = args.speakers or QA_SPEAKERS
    temps = [_number(t, "--temperature") for t in csv(args.temperature or [])]
    draft["count"] = args.scripts if args.scripts is not None else len(temps) or 1
    if temps:
        if len(temps) == 1:
            temps *= max(1, min(draft["count"], 20))  # (a count out of range: parse_job says so)
        elif len(temps) != draft["count"]:
            raise UserError(f"--temperature: {len(temps)} numbers for {draft['count']} scripts. "
                           "Give one for all of them, or one for each.")  # fmt: skip
        draft["temperatures"] = temps
    variants = [
        {"draft": kind, "wpm_locked": True} if wpm == draft["wpm"] else
        {"draft": kind, "wpm": wpm, "wpm_locked": False, "minutes": minutes}
        for wpm in speeds
    ]  # fmt: skip
    return draft, variants


def _pick_idea(args) -> str:
    """``--surprise``: a ready-made idea of the kind asked for, said in full (it's what the job is
    about)."""
    from steno_dictation.generate.inspirations import random_pick

    pick = random_pick(categories=args.category or "qa")
    print(f"Topic: {pick.title}")
    print(textwrap.fill(pick.idea, 98, initial_indent="  ", subsequent_indent="  "))
    return pick.idea


def job_data(args) -> dict:
    """The job file these options stand for, its name left out unless it was given."""
    data = {}
    if args.name:
        data["name"] = args.name
    if args.idea or args.surprise:
        data["idea"] = _pick_idea(args) if args.surprise else args.idea.strip()
    if args.guidance:
        data["guidance"] = args.guidance
    if args.include:
        data["include"] = [_keyword(t) for t in csv(args.include)]
    if args.exclude:
        data["exclude"] = [{"term": t} for t in csv(args.exclude)]
    if args.source:
        data["sources"] = [_source(s) for s in args.source]
        data["source_mode"] = args.source_mode or "inspired"
        data["keep_names"] = args.keep_names
    llm = {"provider": args.llm_provider, "model": args.llm_model, "base_url": args.llm_url,
           "think": args.think or None}  # fmt: skip
    if any(llm.values()):
        data["llm"] = {k: v for k, v in llm.items() if v}
    for name in ("engine", "seed", "compute"):
        if getattr(args, name) is not None:
            data[name] = getattr(args, name)
    if args.compute is None and runpod_only():
        data["compute"] = "runpod"  # as the window does; it still asks before renting
    if args.voice:
        data["voices"] = voice_choices(args.voice)
    if args.method:  # what "both" compares is how one text is read; its length is NCRA's
        data["method"] = "actual" if args.method == "actual" else "syllabic"
    if args.introductions:
        data["introductions"] = True
    data |= {"asr": not args.no_asr, "mp3": not args.no_mp3, "video": args.video}
    if args.no_pictures:
        data["illustrate"] = False
    if args.script:
        data["variants"] = _own_scripts(args)
    else:
        draft, variants = _written_scripts(args)
        data |= {"drafts": [draft], "variants": variants}
    for v in data["variants"]:
        if args.method == "both":
            v["method"] = "both"
        if args.noise_dbfs is not None:
            v["noise_dbfs"] = args.noise_dbfs
    apply_settings(data, args.set)
    return data


_OPTION_NAMES = {"minutes": "--minutes", "wpm": "--wpm", "speakers": "--speakers",
                 "count": "--scripts", "temperatures": "--temperature", "name": "--name",
                 "noise_dbfs": "--noise-dbfs", "include": "--include", "exclude": "--exclude",
                 "sources": "--source"}  # fmt: skip


def _in_options(message: str) -> str:
    """A job file's complaint in terms of the options: "job.drafts[0].minutes: 90 is outside
    0.5..60" -> "--minutes: 90 isn't between 0.5 and 60"."""
    m = re.match(r"job\.(?:(?:drafts|variants)\[\d+\]\.)?(\w+)(?:\[\d+\])?(\.\w+)?: (.*)",
                 message, re.S)  # fmt: skip
    if m is None:
        return message.removeprefix("job: ")
    rest = re.sub(r"is outside (-?[\d.]+?)\.\.(-?[\d.]+)$", r"isn't between \1 and \2", m[3])
    return f"{_OPTION_NAMES.get(m[1], f'The setting {m[1]}{m[2] or str()}')}: {rest}"


def _parse(data: dict):
    """``data`` as (job file text, checked job), with full paths: the job file must work from any
    folder."""
    import yaml

    from steno_dictation.jobs import JobError, parse_job
    from steno_dictation.service.jobservice import absolute_paths

    text = absolute_paths(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100))
    try:
        return text, parse_job(text, "job")
    except JobError as e:
        raise UserError(_in_options(str(e))) from None


# --- steno make: which folder --------------------------------------------------------------------
_INPUT_NAMES = {"idea": "topic", "guidance": "guidance", "include": "words to include",
                "exclude": "words to avoid", "sources": "sources",
                "source_mode": "way of using the sources", "keep_names": "names from the sources",
                "kind": "type", "words": "length or speed", "speakers": "number of speakers",
                "temperature": "temperature", "instructions": "writer instructions",
                "seed": "seed", "writer": "writer"}  # fmt: skip


_EDITED_SOURCE = "text in a source file"
_ABOUT = {_INPUT_NAMES["idea"], _INPUT_NAMES["sources"], _EDITED_SOURCE}  # another job altogether


def _made_changes(folder: Path, now: str, chosen: dict) -> list[str] | None:
    """What the script in ``folder`` was written from that isn't what ``now`` (a ``made_from``)
    says; None if there's no telling. ``chosen``: as in ``changed_inputs``."""
    import yaml

    from steno_dictation.jobs import _SCRIPT_INPUTS

    if not (folder / layout.SCRIPT).is_file():
        return []
    try:
        made = yaml.safe_load((folder / layout.MADE_FROM).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, yaml.YAMLError):
        made = None
    if not isinstance(made, dict):
        return None
    now = yaml.safe_load(now)
    for d in (made, now):  # the same file, however its path was written
        for s in d.get("sources") or []:
            if isinstance(s, dict) and s.get("file"):
                s["file"] = str(Path(s["file"]).expanduser().resolve())
    keys = [k for k in _SCRIPT_INPUTS if k in made] + ["seed"] * ("seed" in chosen)
    changed = [_INPUT_NAMES[k] for k in keys if made.get(k) != now[k]]
    writer = {k: v for k, v in (chosen.get("llm") or {}).items() if k in ("provider", "model")}
    made_by = made.get("writer") or {}
    if any(made_by.get(k) != v for k, v in writer.items() if v):
        changed.append(_INPUT_NAMES["writer"])
    return changed


def _script_changes(job, out: Path, chosen: dict) -> dict[str, list[str] | None]:
    """``_made_changes`` for each of the job's scripts that's written already."""
    from steno_dictation.jobs import made_from

    changes = {}
    for name, (d, temperature, k) in job.draft_index().items():
        folder = layout.draft_dir(out, name)
        if (folder / layout.SCRIPT).is_file():
            seed = (job.seed if d.seed is None else d.seed) + 1000 * k
            now = made_from(job, d.category, d.minutes * d.wpm, d.speakers, temperature, seed)
            changes[name] = _made_changes(folder, now, chosen)
    return changes


def _source_edited(job, out: Path) -> bool:
    """Does a source file say something else than when the scripts were written? (``sources/`` has
    what the writer got. Web pages aren't fetched again to see.)"""
    from steno_dictation.generate.sources import SourceError, read_file

    for i, s in enumerate(job.sources, 1):
        saved = out / layout.SOURCES / f"{i:02d}.txt"
        if not s.file or not saved.is_file():
            continue
        try:
            text = read_file(Path(s.file)).text
        except (OSError, SourceError):  # the run says so, if it needs it
            continue
        if not saved.read_text(encoding="utf-8").endswith(f"\n\n{text}\n"):
            return True
    return False


def changed_inputs(job, out: Path, chosen: dict) -> list[str] | None:
    """What the job in the folder ``out`` was made from that ``job`` isn't: [] = nothing, so this
    run goes on there (finishes it, adds a speed or a video) and reuses its scripts; None = there's
    no job there. ``chosen``: the job's data as given. Its seed and writer count only if they're in
    it: a script stays good when the usual writer changes, but someone who names a writer or a
    seed wants its script."""
    import yaml

    from steno_dictation.jobs import _SCRIPT_INPUTS, load_job, made_from, own_script_fits
    from steno_dictation.jobs import script_source as source_of

    index = job.draft_index()
    written = _script_changes(job, out, chosen)
    try:
        was = load_job(out / layout.JOB_FILE)
    except FileNotFoundError:
        if not written:
            return None
        was = None
    except (OSError, ValueError, yaml.YAMLError):  # (a JobError is a ValueError)
        return ["job file (it can't be read)"]

    def inputs(j, name) -> dict:
        d, temperature, k = index[name]
        seed = (j.seed if d.seed is None else d.seed) + 1000 * k
        return yaml.safe_load(
            made_from(j, d.category, d.minutes * d.wpm, d.speakers, temperature, seed)
        )

    changed = []
    if was is not None:
        if index and not set(index) & set(was.draft_index()):
            changed.append("kind or number of scripts")
        if index and job.method != was.method:  # (your own scripts are read whole either way)
            changed.append("way of counting words")
        for name in list(index)[:1]:  # the job's own inputs are the same for all its scripts
            before, now = inputs(was, name), inputs(job, name)
            changed += [_INPUT_NAMES[k] for k in _SCRIPT_INPUTS if before[k] != now[k]]
        files = {v.label(): Path(v.script) for v in job.variants if v.script}
        before = {v.label(): Path(v.script) for v in was.variants if v.script}
        if files and (not set(files.values()) & set(before.values())
                      or any(before.get(n, f) != f for n, f in files.items())):  # fmt: skip
            changed.append("script file")
    for made in written.values():  # can't tell: never taken for this job's
        changed += ["script (it doesn't say what it was written from)"] if made is None else made
    if written and not changed and _source_edited(job, out):
        changed.append(_EDITED_SOURCE)
    for v in job.variants:  # (only with --set variants=...)
        if not v.draft and not v.script and source_of(job, v, out).is_file():
            changed += [] if own_script_fits(job, v, out) else ["script"]
    return list(dict.fromkeys(changed))


def _settle_folder(job, args, data: dict) -> tuple[str, Path, bool]:
    """(the job's name, its folder, whether it goes on with the job that's there). ``run_job``
    reuses the scripts it finds, so a job made from something else is never taken over: an
    automatic name gets a number, a given one is refused (unless --regenerate writes them anew)."""
    if "name" not in data and not args.out:
        for name in (job.name, *(f"{job.name}-{i}" for i in range(2, 10_000))):
            folder = layout.job_dir(name)
            if not folder.exists() or not any(folder.iterdir()):
                return name, folder, False
            if changed_inputs(job, folder, data) == []:
                return name, folder, True
    folder = Path(args.out) if args.out else layout.job_dir(job.name)
    _check_not_theirs(folder)
    changed = changed_inputs(job, folder, data)
    if changed and not (args.regenerate and job.drafts):
        what = f"The folder {folder}" if args.out else f"The job '{job.name}'"
        other = "Give this one another " + ("--out folder" if args.out else "--name")
        raise UserError(
            f"{what} is there already, with a different {', '.join(changed)}. "
            + other + (", or add --regenerate to write its scripts again there (the old ones are "
                       "kept in its earlier-scripts folder; its recordings are replaced)."
                       if job.drafts else ".")
        )  # fmt: skip
    return job.name, folder, changed == []


# --- steno make: the run -------------------------------------------------------------------------
_WRITER_ONLY = ("source", "source_mode", "keep_names", "guidance", "minutes", "speakers",
                "scripts", "temperature", "scripts_only", "regenerate")  # fmt: skip


def _check_usage(args) -> None:
    """Options that don't go together: a usage error (exit code 2), before anything is read."""
    if not ((args.idea or "").strip() or args.surprise or args.source or args.script):
        args.usage_error('say what it\'s about: --idea "...", --surprise, or --source, or give '
                         "your own --script")  # fmt: skip
    if args.script:
        given = [f"--{n.replace('_', '-')}" for n in _WRITER_ONLY
                 if getattr(args, n) not in (None, False)]  # fmt: skip
        if given:
            args.usage_error(f"{', '.join(given)} can't go with --script: your own script is "
                             "recorded as it is, all of it")  # fmt: skip
    elif args.speakers and (args.category or "qa") != "qa":
        args.usage_error("--speakers is for Q&A (--category qa); the others have one reader")


def _unused_voices(job, out: Path) -> str:
    """Voices picked for people who aren't in any of the scripts. In a script the app writes the
    attorneys go by name (MR. HARRIS), so a voice for "Q" reaches nobody."""
    from steno_dictation.jobs import recording_text
    from steno_dictation.pipeline.script import parse_script

    speakers = {}
    for v in job.variants:
        try:
            speakers |= dict.fromkeys(parse_script(recording_text(job, v, out)).speakers)
        except OSError:  # not written yet
            continue
    unused = [s for s in job.voices if s not in speakers]
    if not speakers or not unused:
        return ""
    return (f"warning: nobody in the script is called {', '.join(unused)}, so that voice isn't "
            f"used. The speakers are {', '.join(speakers)}. To give one a voice: "
            f'--voice "{next(iter(speakers))}={job.voices[unused[0]]}"')  # fmt: skip


def _check_replaced(job, out: Path, args) -> None:
    """Adding a speed or a video without repeating the voices, say, would make the recordings that
    are there again with the usual ones: only if asked."""
    if args.scripts_only or args.regenerate or args.rerecord:
        return
    if other := [v.label() for v in job.variants if made_already(job, v, out) == "settings"]:
        raise UserError(
            f"{', '.join(other)}: already made, with other settings (the voices or their engine, "
            "the seed, room noise, or introductions). This would replace it. To keep it, give the "
            "same options as before. To replace it, add --rerecord. For both, give this one "
            "another --name."
        )


def _keep_job_file(job, out: Path) -> None:
    """``run_job`` writes the job file anew: one that has more in it (another speed, another set of
    scripts) is kept."""
    import time

    import yaml

    from steno_dictation.jobs import load_job

    path = out / layout.JOB_FILE
    try:
        was = load_job(path)
    except (OSError, ValueError, yaml.YAMLError):
        return
    if {v.label() for v in was.variants} <= {v.label() for v in job.variants} and set(
        was.draft_index()) <= set(job.draft_index()):  # fmt: skip
        return
    kept = out / layout.LOGS / f"job-{time.strftime('%Y%m%d-%H%M%S')}.yaml"
    kept.parent.mkdir(exist_ok=True)
    shutil.copy2(path, kept)
    print(f"(Its job file will describe this command. The one before is kept: {kept})")


def _save_job(text: str, job, args) -> int:
    path = Path(args.save_job)
    if path.exists():
        refuse(f"{path} is there already. Give --save-job another name, or delete it first.",
               sys.stdout)  # fmt: skip
        return 1
    from steno_dictation.fileio import atomic_write_text

    atomic_write_text(path, "# Written by `steno make`. Every setting it can have: `steno "
                      f"settings`.\n# To run it: steno batch {path.name}\n{text}")  # fmt: skip
    more = f' --out "{args.out}"' if args.out else ""
    for name in ("scripts_only", "regenerate", "rerecord"):  # these aren't in a job file
        more += f" --{name.replace('_', '-')}" if getattr(args, name) else ""
    print(f'saved: {path}\nEdit it if you like, then run it: steno batch "{path}"{more}')
    return 0


def _finish(job, out: Path, args) -> int:
    """Where everything is. Exit code 1 if something asked for is missing, 2 if a recording isn't on
    pace."""
    if args.scripts_only:
        print("The scripts, to read and edit:")
        for name in job.draft_index():
            print(f"  {layout.draft_dir(out, name) / layout.SCRIPT}")
        if args.surprise:  # the same command would pick another topic
            where = f' --out "{out}"' if args.out else ""
            print(f'To record them: steno batch "{out / layout.JOB_FILE}"{where}')
        else:
            print("To record them, run the same command without --scripts-only.")
        return 0
    takes = [layout.Take(layout.recording_dir(out, v.label())) for v in job.variants]
    made = [t for t in takes if t.media_name]
    print(f"Finished: {len(made)} recording{'s' * (len(made) != 1)}, with the answer key"
          f"{'s' * (len(made) != 1)}, in {layout.media_dir(out)}")  # fmt: skip
    for t in made:
        print(f"  {t.media_name}")
    off = [t for t in made if layout.read_json(t.result).get("passed") is False]
    for t in off:
        print(f"Not on pace all the way through: {t.media_name}. Its report says where: {t.report}")
    missing = [f"No video of {t.media_name}. To try again: steno video \"{t.folder}\""
               for t in made if job.video and not t.video.is_file()]  # fmt: skip
    missing += [f"The speech check hasn't listened to {t.media_name}. To check it: "
                f'steno check "{t.folder}"'
                for t in made if job.asr and not layout.read_json(t.result).get("asr")]  # fmt: skip
    for text in missing:
        print(text)
    return 1 if missing else 2 if off else 0


@plain_failure
def cmd_make(args) -> int:
    _check_usage(args)
    data = job_data(args)
    _, job = _parse({"name": _named_after(data), **data})
    wanted = job.name
    name, out, going_on = _settle_folder(job, args, data)
    text, job = _parse({"name": name, **{k: v for k, v in data.items() if k != "name"}})
    if args.save_job:
        return _save_job(text, job, args)
    _check_replaced(job, out, args)
    if args.dry_run:
        code = dry_run(job, out, args)
        if unused := _unused_voices(job, out):
            print(unused)
        if args.surprise:
            print("(--surprise picks another topic each time: use --idea to keep this one.)")
        return code
    print(f"Job: {name}, in {out}")
    if name != wanted:
        why = changed_inputs(job, layout.job_dir(wanted), data) or ["files"]
        print(f"('{wanted}' is there already, with a different {', '.join(why)}.)")
    if going_on and not args.regenerate:
        print("This continues the job that's there: its scripts, and recordings that would come "
              "out the same, are used again. (To make them anew: "
              + ("--regenerate, " if job.drafts else "") + "--rerecord.)")  # fmt: skip
    if not check_first(job, out, args):
        return 1
    rent = will_rent(job, args) and not nothing_to_rent(job, args, out)
    if rent and not may_rent(job, args.yes, out, checked=True):
        return 1

    said = set()

    def progress(line) -> None:
        """``say``, but the folder's name comes from the idea, which isn't for logs."""
        print(line)
        said.add(str(line))
        log.info("%s", str(line).replace(name, "<job>"))

    def event(kind, **about) -> None:
        if kind == "phase" and about.get("name") == "tts" and (unused := _unused_voices(job, out)):
            print(unused)  # the scripts are there now, and no voice has been used yet
        if kind == "warning" and (text := f"warning: {about['text']}") not in said:
            progress(text)  # some are only for the app's window

    _keep_job_file(job, out)
    if not run(job, out, args, "steno make", progress, events=event, rent=rent):
        return 1
    return _finish(job, out, args)


# --- steno settings ------------------------------------------------------------------------------
_SECTIONS = {
    "job": "The job itself: --set NAME=VALUE, or a line of its own in a job file",
    "llm": "The script writer: --set llm.NAME=VALUE, or under llm: in a job file",
    "drafts": "Scripts to write: each set is an entry under drafts: in a job file",
    "variants": "Recordings to make: each is an entry under variants: in a job file",
    "include": "Words that must appear: entries under include: in a job file",
    "exclude": "Words that must not appear: entries under exclude: in a job file",
    "sources": "Source material: entries under sources: in a job file (one of these each)",
}


def _type_name(kind) -> str:
    text = str(kind)
    for part, name in (("list", "a list"), ("dict", "name: value pairs"), ("bool", "true or false"),
                       ("int", "a whole number"), ("float", "a number")):  # fmt: skip
        if part in text:
            return name
    return "text"


def setting_rows() -> list[dict]:
    """Every setting of a job, from the job's own registry (``jobs.settings_schema``)."""
    from steno_dictation import jobs

    classes = {"job": jobs.Job, "llm": jobs.LLMSettings, "drafts": jobs.DraftSpec,
               "variants": jobs.Variant, "include": jobs.KeywordSpec, "exclude": jobs.KeywordSpec,
               "sources": jobs.SourceSpec}  # fmt: skip
    rows = []
    for section, cls in classes.items():
        for s in jobs.settings_schema(cls):
            if (section, s["name"]) in (("job", "llm"), ("exclude", "min")):
                continue  # a section of its own; only for words to include
            name = s["name"] if section == "job" else f"{section}.{s['name']}"
            row = {"name": name, "section": section, "type": _type_name(s["type"]),
                   "default": s["default"]}  # fmt: skip
            row |= {k: s[k] for k in ("choices", "lo", "hi") if k in s}
            rows.append(row | {"help": s["help"]})
    return rows


def _find_settings(rows: list[dict], names: list[str]) -> tuple[list[dict], list[str]]:
    """(the settings asked for, the names nothing matched): by name (wpm: everywhere it is), by
    section (llm), or by part of a name."""
    wanted, unknown = set(), []
    for n in names:
        n = n.lower().strip()
        hits = {r["name"] for r in rows if n in (r["name"], r["name"].rpartition(".")[2],
                                                 r["section"])}  # fmt: skip
        hits = hits or {r["name"] for r in rows if n in r["name"]}
        wanted |= hits
        unknown += [] if hits else [n]
    return [r for r in rows if r["name"] in wanted], unknown


def _setting_text(row: dict, width: int) -> str:
    kind = f"one of {', '.join(row['choices'])}" if "choices" in row else row["type"]
    if "lo" in row:
        kind += f", {row['lo']:g} to {row['hi']:g}"
    default = row["default"]
    if isinstance(default, bool):
        shown = str(default).lower()
    elif isinstance(default, float):
        shown = f"{default:g}"
    else:
        shown = "none" if default in (None, "", [], {}) else default
    wrap = textwrap.TextWrapper(width, initial_indent="  ", subsequent_indent=" " * 6,
                                break_on_hyphens=False)  # fmt: skip
    head = wrap.fill(f"{row['name']}: {kind} (default: {shown})")
    wrap.initial_indent = wrap.subsequent_indent
    return f"{head}\n{wrap.fill(row['help'])}"


def cmd_settings(args) -> int:
    rows, unknown = setting_rows(), []
    names = csv(args.names)
    if names:
        rows, unknown = _find_settings(rows, names)
    if unknown:
        print(f"There's no setting called {', '.join(unknown)}. `steno settings` lists them all.",
              file=sys.stderr)  # fmt: skip
        return 1
    if args.json:
        print_json(rows)
        return 0
    width = max(40, min(shutil.get_terminal_size((100, 24)).columns - 1, 99))
    section = None
    for r in rows:
        if r["section"] != section:
            print(("\n" if section else "") + textwrap.fill(_SECTIONS[r["section"]], width))
            section = r["section"]
        print(_setting_text(r, width))
    return 0


# --- the parser ----------------------------------------------------------------------------------
MAKE_EXAMPLES = """\
examples:
  steno make --idea "a deposition of a fire investigator about a warehouse fire"
      one script and one 5-minute Q&A recording at 225 WPM, with its answer key
  steno make --surprise --category literary --wpm 160 180 200 --video
      a ready-made topic, one script, three speeds, each with an MP4
  steno make --script exam.txt --wpm 200 --method both
      your own script, at 200 WPM the NCRA way and by actual words
  steno make --idea "..." --scripts 5 --scripts-only
      five scripts to read and edit; the same without --scripts-only records them

The same command again goes on where it stopped and makes only what's missing. A new topic gets a
folder of its own. Add --dry-run to see what a command would do."""


def _add_make(sub) -> None:
    import argparse

    mk = sub.add_parser(
        "make", help="topic (or your own script) to finished recordings, by options",
        usage='steno make (--idea "..." | --surprise | --source ... | --script FILE ...) '
              "[options]",
        description="Writes a script about your topic, records it at the speed you ask for, checks "
        "the speed,\nand saves the recording with its answer key.",
        epilog=MAKE_EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter,
    )  # fmt: skip
    g = mk.add_argument_group("what it's about")
    one = g.add_mutually_exclusive_group()
    one.add_argument("--idea", help="the topic, in a sentence or two; the writer invents the rest")
    one.add_argument("--surprise", action="store_true", help="a random ready-made topic")
    one.add_argument("--script", nargs="+", metavar="FILE",
                     help="record your own script files instead of writing any")  # fmt: skip
    g.add_argument("--source", nargs="+", action="extend",
                   help="material to draw on: web address, file (.txt .md .html .pdf .docx .rtf), "
                   "or text")  # fmt: skip
    g.add_argument("--source-mode", choices=["inspired", "reimagine"],
                   help="inspired (default): borrow subject and facts; reimagine: retell it "
                   "closely")  # fmt: skip
    g.add_argument("--keep-names", action="store_true",
                   help="keep people's names from the source (default: fictionalize)")  # fmt: skip
    g.add_argument("--guidance", help="anything else the writer should know: tone, setting, "
                   "details")  # fmt: skip
    g.add_argument("--include", nargs="+", action="extend", metavar="WORD[:TIMES]",
                   help="words that must appear, in any form, 3 times each unless you say: "
                   'testify "blood spatter:2"')  # fmt: skip
    g.add_argument("--exclude", nargs="+", action="extend", metavar="WORD",
                   help="words that must not appear, in any form")  # fmt: skip

    g = mk.add_argument_group("the script")
    g.add_argument("--category", choices=list(TEST_WPM),
                   help="Q&A testimony (qa, the default), a judge's jury charge, or prose with one "
                   "reader (literary); your own script's is told from who speaks")  # fmt: skip
    g.add_argument(
        "--minutes", type=float, help=f"how long each recording runs (default {MINUTES})"
    )
    g.add_argument("--speakers", type=int, choices=[2, 3, 4],
                   help="voices in a Q&A: 2 = attorney and witness, 3 = plus the judge (default), "
                   "4 = plus the other attorney")  # fmt: skip
    g.add_argument("--scripts", type=int, metavar="N",
                   help="how many different scripts to write and record (default 1)")  # fmt: skip
    g.add_argument("--temperature", nargs="+", action="extend", metavar="T",
                   help="how adventurous the writing is, 0 to 2 (0.6-1.2 typical): one number, or "
                   "one per script")  # fmt: skip
    g.add_argument("--seed", type=int, help="another number gives another script from the same "
                   "topic (default 0)")  # fmt: skip
    add_llm_args(g, default_provider=None)
    g.add_argument("--llm-url", help="Ollama host or OpenAI-compatible server URL")
    g.add_argument("--think", action="store_true", help="let thinking models reason first")

    g = mk.add_argument_group("the recording")
    g.add_argument("--wpm", nargs="+", action="extend",
                   help="words per minute; several numbers make a recording at each (default: the "
                   "test speed, 225 for qa, 200 for jury_charge, 180 for literary)")  # fmt: skip
    g.add_argument("--method", choices=["syllabic", "actual", "both"],
                   help="what counts as a word: syllabic (NCRA, 1.4 syllables, the default), "
                   "actual, or both (two recordings)")  # fmt: skip
    g.add_argument("--engine", choices=ENGINES, help="the voice engine")
    g.add_argument("--voice", nargs="+", action="extend", metavar="SPEAKER=VOICE",
                   help='voices you pick, e.g. A=irish_f "THE COURT=judge" (`steno voices` lists '
                   "them); an attorney goes by the name in the script")  # fmt: skip
    g.add_argument("--introductions", action="store_true",
                   help="each speaker says who they are first (not timed)")  # fmt: skip
    g.add_argument("--noise-dbfs", type=float,
                   help="quiet room noise: -50 is faint, -35 noticeable")  # fmt: skip
    g.add_argument("--no-asr", action="store_true",
                   help="skip the speech check that confirms the pace")  # fmt: skip
    g.add_argument("--no-mp3", action="store_true", help="WAV only")

    g = mk.add_argument_group("video")
    g.add_argument("--video", action="store_true", help="also make an MP4 of each recording")
    g.add_argument("--no-pictures", action="store_true",
                   help="a plain title card instead of AI pictures")  # fmt: skip

    g = mk.add_argument_group("the run")
    g.add_argument("--name", help="the job's name, and its folder's (default: from the topic)")
    g.add_argument("--out", help="output folder (default outputs/jobs/<name>)")
    g.add_argument("--scripts-only", action="store_true", help="write scripts, stop for review")
    g.add_argument("--regenerate", action="store_true", help="rewrite scripts already on disk")
    g.add_argument("--rerecord", action="store_true",
                   help="make every recording again, even ones already made from the same script "
                   "and settings")  # fmt: skip
    g.add_argument("--compute", choices=("local", "runpod"),
                   help="where recordings are made: this computer (default), or a GPU rented from "
                   "RunPod (needs `steno keys set runpod`; the limits set in the app "
                   "apply)")  # fmt: skip
    g.add_argument("--yes", action="store_true", help="rent a GPU without asking first")
    g.add_argument("--set", nargs="+", action="extend", metavar="NAME=VALUE",
                   help="any other job setting by name, e.g. auto_retry=false llm.allow_cloud=true "
                   "(`steno settings` lists them)")  # fmt: skip
    stop = g.add_mutually_exclusive_group()
    stop.add_argument("--dry-run", action="store_true",
                      help="show what would be made and if it could be; make nothing")  # fmt: skip
    stop.add_argument("--save-job", metavar="FILE",
                      help="write the job file and stop, to edit it and give it to `steno "
                      "batch`")  # fmt: skip
    mk.set_defaults(func=cmd_make, usage_error=mk.error)


def add(sub) -> None:
    _add_make(sub)

    bt = sub.add_parser("batch", help="run a job file: many scripts/takes from one setup")
    bt.add_argument("job", help="job YAML (see examples/jobs/)")
    bt.add_argument("--out", help="output folder (default outputs/jobs/<name>)")
    bt.add_argument("--scripts-only", action="store_true", help="write scripts, stop for review")
    bt.add_argument("--regenerate", action="store_true", help="rewrite scripts already on disk")
    bt.add_argument("--rerecord", action="store_true",
                    help="make every recording again, even ones already made from the same "
                    "script and settings (those are reused otherwise)")  # fmt: skip
    bt.add_argument("--engine", choices=ENGINES, help="override the job's TTS engine")
    bt.add_argument("--no-asr", action="store_true", help="skip ASR pace checks")
    bt.add_argument("--compute", choices=("local", "runpod"),
                    help="where recordings are made: this computer, or a GPU rented from RunPod "
                    "(needs `steno keys set runpod`; the limits set in the app apply)")  # fmt: skip
    bt.add_argument("--yes", action="store_true", help="rent a GPU without asking first")
    bt.add_argument("--set", nargs="+", action="extend", metavar="NAME=VALUE",
                    help="change any of the job's settings by name for this run, e.g. video=true "
                    "llm.model=gemma4:31b (`steno settings` lists them)")  # fmt: skip
    bt.add_argument("--dry-run", action="store_true",
                    help="show what would be made and if it could be; make nothing")  # fmt: skip
    add_llm_args(bt, default_provider=None)
    bt.set_defaults(func=cmd_batch)

    st = sub.add_parser("settings", help="every setting a job can have, with its range and default")
    st.add_argument("names", nargs="*", metavar="name",
                    help="only these: a setting (wpm) or a group (llm, drafts...)")  # fmt: skip
    st.add_argument("--json", action="store_true", help="as JSON, for scripts")
    st.set_defaults(func=cmd_settings)
