"""Batch jobs (spec §10): set up once, then render one or many takes from the same inputs.

A job file (YAML) holds the shared inputs (idea, guidance, keywords, engine, voices, LLM)
and a list of variants (category, minutes, WPM, speakers). ``run_job`` runs in GPU-friendly
phases: all scripts with the LLM, unload it; all takes with TTS, unload it; then ASR checks.
``scripts_only`` stops after phase 1 so scripts can be reviewed or edited first; a later run
reuses scripts already on disk (``regenerate`` forces new ones).

The dataclass fields, with their metadata, are the settings registry for jobs: help text and
ranges come from here for the CLI now and the UI later.
"""

import contextlib
import functools
import hashlib
import json
import re
import shutil
import time
import types
from dataclasses import MISSING, asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import get_args, get_origin

import yaml

from steno_dictation import layout
from steno_dictation._paths import OUTPUT_DIR
from steno_dictation.credentials import looks_like_key
from steno_dictation.fileio import atomic_write_text
from steno_dictation.tts import ENGINES
from steno_dictation.vocab.check import MAX_USES, USES


def _f(default, help: str, **meta):
    if isinstance(default, (list, dict)):
        return field(
            default_factory=lambda: type(default)(default), metadata={"help": help, **meta}
        )
    return field(default=default, metadata={"help": help, **meta})


@dataclass
class KeywordSpec:
    term: str = _f("", "word or phrase; its whole word family counts")
    min: int = _f(USES, f"include: how many times it must appear (any form), 1 to {MAX_USES}",
                  lo=1, hi=MAX_USES, clamp=True)  # fmt: skip
    removed: list[str] = _f([], "forms to leave out of the family (unchecked in the UI)")


@dataclass
class SourceSpec:
    text: str | None = _f(None, "pasted source text")
    file: str | None = _f(None, "source file: .txt .md .html .pdf .docx .rtf")
    url: str | None = _f(None, "web page or PDF URL (fetched by the app; works with local LLMs)")


@dataclass
class LLMSettings:
    provider: str = _f("ollama", "ollama (local), anthropic, or openai",
                       choices=("ollama", "anthropic", "openai"))  # fmt: skip
    model: str | None = _f(None, "which model writes; empty = gemma4:26b (Ollama), "
                           "claude-sonnet-5-5, or gpt-6.1-terra")  # fmt: skip
    base_url: str | None = _f(
        None,
        "only if the writer runs on another computer: the address of its Ollama (or "
        "OpenAI-compatible) server",
    )
    think: bool = _f(
        False, "let the writer reason step by step before it writes (slower; rarely needed here)"
    )
    allow_cloud: bool = _f(
        False,
        "allow writers that Ollama runs online instead of on this computer; your topic, words, "
        "and sources are then sent off this computer",
    )


DRAFT_TEMPS = (0.6, 1.2)  # default spread for a draft set: varied but still on-format
# How a take counts words for WPM. "both" makes two takes of the same text (requested
# 2026-10-23: hear "how NCRA speed compares to the intuitive wpm speed most people think of").
METHOD_CHOICES = ("syllabic", "actual", "both")
REMAKE_SEED_STEP = 7919  # each "Make them again" of a recording gets the voice seed + n × this
SEED_DIGITS = 18  # more doesn't fit the numbers the writers and voices take


def default_temperatures(n: int) -> list[float]:
    lo, hi = DRAFT_TEMPS
    return [0.9] if n == 1 else [round(lo + (hi - lo) * i / (n - 1), 2) for i in range(n)]


@dataclass
class DraftSpec:
    name: str = _f(
        "",
        "a short name for this set of scripts; with several scripts they are called <name>-1, "
        "<name>-2, ...",
    )
    category: str = _f("qa", "Q&A testimony (questions and answers), a judge's jury charge, "
                       "or literary prose (one reader)",
                       choices=("qa", "jury_charge", "literary"))  # fmt: skip
    minutes: float = _f(
        5.0,
        "how long the script runs when read at the WPM next to it; together they set the word "
        "count (5 min at 225 WPM is about 1,125 words)",
        lo=0.5,
        hi=60,
    )
    wpm: float = _f(225.0, "the speed the length is planned for; recordings of these scripts "
                    "use it too (unless a recording's speed is unlocked)",
                    lo=60, hi=350)  # fmt: skip
    speakers: int = _f(2, "how many voices in a Q&A: 2 = attorney and witness, 3 = plus the "
                       "judge, 4 = plus opposing counsel (who objects)", lo=2, hi=4)  # fmt: skip
    count: int = _f(
        1,
        "how many different scripts to write from this setup (each with new names, events, "
        "and dates)",
        lo=1,
        hi=20,
    )
    temperatures: list[float] = _f(
        [],
        f"how adventurous each script is, one number per script (auto = spread from "
        f"{DRAFT_TEMPS[0]} to {DRAFT_TEMPS[1]}); lower = safer and more conventional, higher = "
        "more varied and surprising",
    )
    seed: int | None = _f(
        None,
        "a number that makes the drafts repeatable; the same seed and settings write the same "
        "scripts (default: the job's)",
    )

    def drafts(self) -> list[tuple[str, float, int]]:
        """(name, temperature, seed offset) for each draft in the set."""
        temps = self.temperatures or default_temperatures(self.count)
        if self.count == 1:
            return [(self.name, temps[0], 0)]
        return [(f"{self.name}-{i + 1}", t, i) for i, t in enumerate(temps)]


@dataclass
class Variant:
    name: str | None = _f(
        None, "optional name for this recording's folder (default: built from the script and WPM)"
    )
    category: str = _f("qa", "qa, jury_charge, or literary",
                       choices=("qa", "jury_charge", "literary"))  # fmt: skip
    minutes: float | None = _f(None, "length of the recording: \"whole\" uses the whole script; a "
                               "number trims a longer script to about that many minutes",
                               lo=0.5, hi=60)  # fmt: skip
    wpm: float = _f(225.0, "how fast the recording is read, in words per minute over the whole "
                    "time, pauses included (NCRA counts 1.4 syllables as one word); every 30 "
                    "seconds is held to it; a recording of one of this job's scripts uses "
                    "the script's speed unless 'wpm_locked' is off", lo=60, hi=350)  # fmt: skip
    wpm_locked: bool | None = _f(
        None,
        "a recording of one of this job's scripts reads it at the speed it was written for "
        "(the script set's WPM) while this is on; off = its own 'wpm'. Empty (job files from "
        "before 2026-12): on if 'wpm' is the script's, so older jobs record as they did",
    )
    speakers: int = _f(2, "how many voices in a Q&A: 2 = attorney and witness, 3 = plus the "
                       "judge, 4 = plus opposing counsel (who objects)", lo=2, hi=4)  # fmt: skip
    script: str | None = _f(None, "record this script file (an earlier script opened in "
                            "Review script) instead of one of this job's scripts")  # fmt: skip
    draft: str | None = _f(None, "which script to read: one script (qa-3), or a whole set "
                           "(qa = one recording of each script in it); \"a new script\" writes "
                           "one just for this recording")  # fmt: skip
    temperature: float = _f(0.9, "LLM writing temperature for this variant's script",
                            lo=0.0, hi=2.0)  # fmt: skip
    engine: str | None = _f(None, "the voice engine (the program that reads the script aloud) "
                            "for this recording; default: the job's, under Voices")  # fmt: skip
    voices: dict[str, str] = _f({}, "speaker -> voice overrides for this variant")
    seed: int | None = _f(None, "random seed (default: the job's)")
    noise_dbfs: float | None = _f(
        None,
        "adds quiet room noise, for realism: -50 is faint, -35 is noticeable (default: none)",
        lo=-80,
        hi=-30,
    )
    method: str | None = _f(
        None,
        "what counts as a word for this recording's speed: syllabic (NCRA, the court-reporting "
        "standard: 1.4 syllables = 1 word), actual (words as written, the speed most people "
        "picture), or both (two recordings of the same text, to hear the difference); default: "
        "the job's",
        choices=METHOD_CHOICES,
    )

    def label(self) -> str:
        if self.name:
            return self.name
        tail = "-actual" if self.method == "actual" else ""  # the NCRA take keeps its name
        if self.draft:
            return f"{self.draft}-{self.minutes:g}min-{self.wpm:g}wpm{tail}" if self.minutes else (
                f"{self.draft}-{self.wpm:g}wpm{tail}"
            )  # fmt: skip
        return f"{self.category}-{self.length():g}min-{self.wpm:g}wpm{tail}"

    def length(self) -> float:
        return 5.0 if self.minutes is None else self.minutes


def script_targets(job: "Job") -> list[float]:
    """Target words of every script the job writes: its drafts, then takes that write their own."""
    out = [d.minutes * d.wpm for d, _, _ in job.draft_index().values()]
    return out + [v.length() * v.wpm for v in job.variants if not (v.script or v.draft)]


# A recording read at another speed than its script was written for runs longer or shorter.
# Past 10% it gets a warning (2026-12-16): about the ±12% the pacing holds a take to, and a
# 5-minute test that runs 4:30 or 5:30 is noticeably not a 5-minute test.
WPM_MISMATCH = 0.10


def follows_script(locked: bool | None, wpm: float | None, script_wpm: float) -> bool:
    """Whether a recording of a script set reads it at the set's WPM: ``wpm_locked`` if set,
    else (job files from before the lock) whether its own WPM is the set's, so an older job
    records exactly as it did. ``wpm`` None = the default."""
    if locked is not None:
        return bool(locked)
    return (Variant.wpm if wpm is None else wpm) == script_wpm


def about_minutes(m: float) -> str:
    """'about 4 minutes', '4.5 minutes', '40 seconds'."""
    if m < 1:
        return f"{m * 60:.0f} seconds"
    r = round(m * 2) / 2 if m < 20 else round(m)
    return f"{r:g} minute{'s' * (r != 1)}"


def speed_mismatch(script_minutes: float, script_wpm: float, wpm: float,
                   take_minutes: float | None = None) -> str:  # fmt: skip
    """A warning when a recording read at ``wpm`` runs more than ``WPM_MISMATCH`` longer or
    shorter than its script was written for ("" when it doesn't). ``take_minutes``: the
    recording's own length (a longer script is trimmed to it)."""
    words = script_minutes * script_wpm
    planned = take_minutes or script_minutes
    runs = min(words / wpm, take_minutes or float("inf"))
    if abs(runs / planned - 1) <= WPM_MISMATCH:
        return ""
    return (f"The script was written for {script_wpm:g} WPM ({script_minutes:g} minutes, about "
            f"{words:,.0f} words). At {wpm:g} WPM the recording runs about "
            f"{about_minutes(runs)} instead of {about_minutes(planned)}, and the results may "
            "not be what you expect.")  # fmt: skip


def length_text(minutes: float, wpm: float, method: str = "syllabic", count: int = 1) -> str:
    """What a script set's minutes and WPM ask the writer for, for the Write step: the target
    is minutes × WPM words as the job counts them (``ScriptRequest.target_words``); with NCRA
    counting the writer is asked for fewer written words (``writer_words``), and the script is
    trimmed to the target."""
    from steno_dictation.generate.script_gen import writer_words
    from steno_dictation.wordcount import CountMethod

    target = minutes * wpm
    each = " each" if count > 1 else ""
    if method == "actual":
        return (f"{minutes:g} minutes at {wpm:g} WPM → {target:,.0f} words. The writer is "
                f"asked for about {target:,.0f} words{each}, then the script is trimmed to "
                "length.")  # fmt: skip
    asked = round(writer_words(target, CountMethod.SYLLABIC), -1)
    return (f"{minutes:g} minutes at {wpm:g} WPM → {target:,.0f} words, counted the NCRA way "
            f"(1.4 syllables = 1 word). The writer is asked for about {asked:,.0f} written "
            f"words{each}, then the script is trimmed to {target:,.0f}.")  # fmt: skip


@dataclass
class Job:
    name: str = _f("job", "a short name for this job; it also names its output folder")
    idea: str = _f("", "what the scripts are about, in a sentence or two")
    guidance: str = _f(
        "",
        "anything else the writer should know: tone, setting, details to include or avoid "
        "(it can't change the format, the length, or the word rules)",
    )
    include: list[KeywordSpec] = _f([], "words that must appear (whole family counts)")
    exclude: list[KeywordSpec] = _f([], "words that must not appear (whole family banned)")
    sources: list[SourceSpec] = _f([], "material to draw on (spec §12: inspired by / reimagine)")
    source_mode: str = _f("inspired", "inspired (loose) or reimagine (retell closely)",
                          choices=("inspired", "reimagine"))  # fmt: skip
    keep_names: bool = _f(False, "keep people's names from the sources (default: fictionalize)")
    engine: str = _f("qwen3tts", "voice engine: the program that reads the scripts aloud "
                     "(omnivoice: personal use only)", choices=ENGINES)  # fmt: skip
    voices: dict[str, str] = _f({}, "speaker -> voice overrides, e.g. {A: irish_f}")
    llm: LLMSettings = field(default_factory=LLMSettings, metadata={"help": "script writer"})
    method: str = _f("syllabic", "how words are counted for script lengths, and for WPM in "
                     "takes that don't choose (a take's 'method'): syllabic is the NCRA "
                     "standard (1.4 syllables = 1 word); actual counts written words",
                     choices=("syllabic", "actual"))  # fmt: skip
    seed: int = _f(0, "a number that makes everything repeatable: the same number and "
                   "settings give the same scripts and recordings")  # fmt: skip
    briefs: dict[str, str] = _f(
        {},
        "custom writer instructions per kind of script (qa, "
        "jury_charge, literary); empty = the built-in default",
    )
    asr: bool = _f(
        True,
        "listen to each finished take with speech recognition (Whisper) to confirm every "
        "30-second window is on pace and the words are clear",
    )
    mp3: bool = _f(
        True,
        "also save each recording as an MP3 (smaller, plays anywhere); a WAV is always saved",
    )
    video: bool = _f(
        False,
        "also make a video of each recording (MP4): title, pictures, progress bar, and timer; "
        "good for sharing or video sites",
    )
    illustrate: bool = _f(True, "videos: AI illustrations made on this computer (Z-Image-Turbo),"
                          " one per scene; off = a plain title card")  # fmt: skip
    introductions: bool = _f(
        False,
        "before a recording with several voices, each speaker slowly says who they are, then "
        "'Ready, begin.' It helps you tell the voices apart. Not timed, not in the answer key",
    )
    auto_retry: bool = _f(
        True,
        "when a step fails for a passing reason (the voice engine stops, a line comes out "
        "silent or cut short, the writer's reply is garbled, a file is busy), try it again "
        "automatically before giving up. Turn off only to see the first failure as it happens",
    )
    compute: str = _f(
        "local",
        "where the recordings are made: local (this computer's graphics card) or runpod (a "
        "rented GPU, paid from your own RunPod credit; Qwen3-TTS voices only). Scripts are "
        "written by the script writer either way",
        choices=("local", "runpod"),
    )
    drafts: list[DraftSpec] = field(default_factory=list, metadata={
        "help": "scripts to write from the same inputs (e.g. 5 at different temperatures); "
                "variants pick from them"})  # fmt: skip
    variants: list[Variant] = field(default_factory=list, metadata={"help": "takes to make"})

    def draft_index(self) -> dict[str, tuple[DraftSpec, float, int]]:
        """Every draft by name -> (its set, temperature, seed offset)."""
        return {name: (d, t, k) for d in self.drafts for name, t, k in d.drafts()}


class JobError(ValueError):
    pass


def _build(cls, data, where: str):
    if data is None:
        return cls()
    if cls is KeywordSpec and isinstance(data, str):
        return KeywordSpec(term=data)
    if not isinstance(data, dict):
        raise JobError(f"{where}: expected a mapping, got {type(data).__name__}")
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise JobError(f"{where}: unknown setting(s) {', '.join(sorted(unknown))}")
    kwargs = {}
    for k, v in data.items():
        if k in ("include", "exclude", "sources", "variants", "drafts"):
            if isinstance(v, dict) or (isinstance(v, str) and k in ("include", "exclude",
                                                                    "sources")):  # fmt: skip
                v = [v]  # one entry, written without the list ("include: testify")
            elif v is not None and not isinstance(v, list):
                raise JobError(f"{where}.{k}: '{v}' should be a list")
        if k == "llm":
            v = _build(LLMSettings, v, f"{where}.llm")
        elif k in ("include", "exclude"):
            v = [_build(KeywordSpec, x, f"{where}.{k}[{i}]") for i, x in enumerate(v or [])]
        elif k == "sources":
            v = [_source_spec(x, f"{where}.sources[{i}]") for i, x in enumerate(v or [])]
        elif k == "variants":
            v = [_build(Variant, x, f"{where}.variants[{i}]") for i, x in enumerate(v or [])]
        elif k == "drafts":
            v = [_build(DraftSpec, x, f"{where}.drafts[{i}]") for i, x in enumerate(v or [])]
        elif k == "temperatures" and v is not None:
            if not isinstance(v, list) or not all(
                isinstance(t, (int, float)) and 0 <= t <= 2 for t in v
            ):
                raise JobError(f"{where}.temperatures: give a list of numbers from 0 to 2")
            v = [float(t) for t in v]
        elif v is None:
            continue  # a setting left empty ("wpm:"): the default applies
        else:
            meta = known[k].metadata
            v = _typed(known[k], v, f"{where}.{k}")
            if k == "seed" and abs(v) >= 10**SEED_DIGITS:
                raise JobError(f"{where}.seed: the repeat number (seed) is too long. Use at most "
                               f"{SEED_DIGITS} digits.")  # fmt: skip
            if "choices" in meta and v not in meta["choices"]:
                raise JobError(f"{where}.{k}: '{v}' is not one of {', '.join(meta['choices'])}")
            if meta.get("clamp") and v > meta["hi"]:
                v = meta["hi"]  # a limit lowered since the file was saved (min: 10 -> 5)
            if "lo" in meta and not (meta["lo"] <= v <= meta["hi"]):
                raise JobError(f"{where}.{k}: {v} is outside {meta['lo']}..{meta['hi']}")
        kwargs[k] = v
    return cls(**kwargs)


def _typed(f, v, where: str):
    """``v`` checked against the field's type (a hand-edited job file can hold anything), so a
    mistake is a JobError now, not a crash or a silently wrong setting later in the run."""
    kind = f.type
    if isinstance(kind, types.UnionType):  # "float | None": None was handled by the caller
        kind = next(t for t in get_args(kind) if t is not type(None))
    kind = get_origin(kind) or kind
    if kind is str and isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)  # "name: 2024"
    number = isinstance(v, (int, float)) and not isinstance(v, bool)
    ok = {bool: isinstance(v, bool), float: number,
          int: number and (isinstance(v, int) or v.is_integer()),
          str: isinstance(v, str), list: isinstance(v, list),
          dict: isinstance(v, dict)}  # fmt: skip
    if not ok.get(kind, True):
        want = {bool: "true or false", int: "a whole number", float: "a number", str: "text",
                list: "a list", dict: "a mapping (name: value)"}[kind]  # fmt: skip
        raise JobError(f"{where}: '{v}' should be {want}")
    return int(v) if kind is int else v


def _names_a_file(text: str) -> bool:
    """A source given as plain text that is a file's path: it ends like a kind the app reads,
    or it looks like a path to some other kind (so the run can say it can't read that). Text
    with a period in it ("Testimony of Dr. Smith about the fire") is text."""
    from steno_dictation.generate.sources import FILE_TYPES

    if "\n" in text:
        return False
    if Path(text).suffix.lower() in FILE_TYPES:
        return True
    pathlike = not re.search(r"\s", text) or re.match(r"(?:[A-Za-z]:)?[\\/]|[.~]", text)
    return bool(pathlike and re.search(r"\.\w{1,5}$", text))


def _source_spec(data, where: str) -> SourceSpec:
    if isinstance(data, str):  # shorthand: a URL, a file path, or text
        data = {"url": data} if re.match(r"^https?://", data, re.I) else (
            {"file": data} if _names_a_file(data) else {"text": data}
        )  # fmt: skip
    spec = _build(SourceSpec, data, where)
    if sum(x is not None for x in (spec.text, spec.file, spec.url)) != 1:
        raise JobError(f"{where}: give exactly one of text, file, or url")
    return spec


_SECRET_KEYS = re.compile(r"(api[_-]?key|secret|token|password)", re.I)


def check_no_credentials(text: str, where: str = "job"):
    """Refuse job text holding an API key or a credential-like setting; return the parsed
    YAML. Job files get shared, so this runs even before a job is validated."""
    _refuse_keys(text)
    data = yaml.safe_load(text) or {}
    _refuse_secret_settings(data, where)
    return data


def _refuse_keys(text: str) -> None:
    if looks_like_key(text):
        raise JobError(
            "this job file appears to contain an API key. Remove it: keys belong in the keys "
            "file (`steno keys set ...`), never in job files, which get shared."
        )


def _refuse_secret_settings(data, where: str) -> None:
    if isinstance(data, dict):
        for k in _walk_keys(data):
            if _SECRET_KEYS.search(k):
                raise JobError(f"{where}: '{k}' looks like a credential; use `steno keys` instead")


def parse_job(text: str, where: str = "job") -> Job:
    return _checked_job(check_no_credentials(text, where), where)


def job_from_data(data: dict, where: str = "job") -> Job:
    """``parse_job`` for settings that aren't text yet (the window's job, checked at every key
    press): the same checks, without writing and reading YAML, which takes seconds once a long
    source text is pasted in. The job may share lists with ``data``: give it a copy."""
    for text in _strings(data):
        _refuse_keys(text)
    _refuse_secret_settings(data, where)
    return _checked_job(data, where)


def _strings(value):
    """Every text in job data, names of settings included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _checked_job(data, where: str) -> Job:
    job = _build(Job, data, where)
    if not _job_name_ok(job.name):
        raise JobError(f"{where}.name: '{job.name}' can't name the job's folder. Leave out "
                       '< > : " / \\ | ? * and a period or space at the end.')  # fmt: skip
    from steno_dictation.vocab.check import check_format

    for kind in ("include", "exclude"):
        for i, k in enumerate(getattr(job, kind)):
            problem = check_format(k.term)
            if problem:
                raise JobError(f"{where}.{kind}[{i}]: '{k.term}': {problem}")
    avoid = {" ".join(k.term.lower().split()) for k in job.exclude}
    for i, k in enumerate(job.include):  # a shared family needs the dictionary: word_conflicts
        if " ".join(k.term.lower().split()) in avoid:
            raise JobError(f"{where}.include[{i}]: '{k.term}' is also a word to avoid; a word "
                           "can't be both. Remove it from one list.")  # fmt: skip
    unknown_briefs = set(job.briefs) - {"qa", "jury_charge", "literary"}
    if unknown_briefs:
        raise JobError(f"{where}.briefs: unknown kind(s) {', '.join(sorted(unknown_briefs))}; "
                       "use qa, jury_charge, literary")  # fmt: skip
    if not job.variants and not job.drafts:
        raise JobError(f"{where}: add at least one entry under 'variants' (or 'drafts')")
    for i, d in enumerate(job.drafts):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", d.name):
            raise JobError(f"{where}.drafts[{i}]: give it a 'name' (letters, digits, - _ .)")
        if d.temperatures and len(d.temperatures) != d.count:
            if d.count != 1:
                raise JobError(f"{where}.drafts[{i}]: {len(d.temperatures)} temperatures for "
                               f"count {d.count}; give one per draft")  # fmt: skip
            d.count = len(d.temperatures)  # count omitted: one draft per temperature
    for i, v in enumerate(job.variants):
        if v.name is not None and not _folder_name_ok(v.name):
            raise JobError(
                f"{where}.variants[{i}]: '{v.name}' can't name a folder. Use letters, digits, "
                "spaces, and - _ . (not at the start or end)."
            )
    if job.drafts and not job.idea.strip() and not job.sources:
        raise JobError(f"{where}: drafts need the job's 'idea' or 'sources'")
    index = job.draft_index()
    if len({n.casefold() for n in index}) != sum(d.count for d in job.drafts):  # as folders do
        raise JobError(f"{where}: two drafts have the same name")
    sets = {d.name.casefold(): d.name for d in job.drafts}
    for n, (d, _, _) in index.items():  # "qa-2" can't be both a set and qa's second script
        if d.count > 1 and n.casefold() in sets:
            raise JobError(
                f"{where}: the set of scripts '{sets[n.casefold()]}' has the same name as one of "
                f"the scripts in the set '{d.name}'. Give one of the two sets another name (in "
                "step 2, Write script; More options shows the names)."
            )
    job.variants = [y for i, v in enumerate(job.variants)
                    for x in _expand_variant(job, v, index, f"{where}.variants[{i}]")
                    for y in _expand_method(job, x)]  # fmt: skip
    labels = [v.label().casefold() for v in job.variants]  # Windows folders ignore case
    dupes = sorted({v.label() for v, x in zip(job.variants, labels, strict=True)
                    if labels.count(x) > 1})  # fmt: skip
    if dupes:
        raise JobError(f"{where}: two recordings would have the same name ({', '.join(dupes)}). "
                       "Give one of them a name of its own.")  # fmt: skip
    for i, v in enumerate(job.variants):
        if not v.script and not v.draft and not job.idea.strip() and not job.sources:
            raise JobError(
                f"{where}.variants[{i}]: needs a 'script' file or a 'draft', or set the job's "
                "'idea' or 'sources'"
            )
    return job


_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                    *(f"LPT{i}" for i in range(1, 10))}  # fmt: skip


def _folder_name_ok(name: str) -> bool:
    """A take's name names its folder: no path or reserved characters, nothing Windows trims
    off the end (a dot or a space), and no device name (2026-11-11: "Smith v. Jones: cross"
    couldn't be saved, "direct/redirect" made a nested folder, "Trial 1." became "Trial 1")."""
    ok = re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9 _.-]*[A-Za-z0-9_-])?", name)
    return bool(ok) and name.split(".")[0].strip().upper() not in _WINDOWS_DEVICES


def _job_name_ok(name: str) -> bool:
    """A job's name names its folder under ``jobs``: any language, but nothing that Windows
    can't save or that leads to another folder. (The app's window makes names safe itself.)"""
    if not name.strip(" .") or name != name.strip() or name.endswith("."):
        return False
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        return False
    return name.split(".")[0].strip().upper() not in _WINDOWS_DEVICES


def _expand_variant(job: Job, v: Variant, index: dict, where: str) -> list[Variant]:
    """A variant naming a draft set becomes one variant per draft in it; draft variants take
    their category and speakers from the draft, and its WPM while the speed is locked
    (``follows_script``; ``wpm_locked`` comes out settled, True or False)."""
    if not v.draft:
        return [v]
    if v.script:
        raise JobError(f"{where}: give either 'script' or 'draft', not both")
    sets = {d.name: d for d in job.drafts}
    if v.draft in sets:
        names = [n for n, _, _ in sets[v.draft].drafts()]
    elif v.draft in index:
        names = [v.draft]
    else:
        known = ", ".join(list(sets) + [n for n in index if n not in sets]) or "none"
        raise JobError(f"{where}: no draft named '{v.draft}' (drafts: {known})")
    out = []
    for n in names:
        spec = index[n][0]
        name = v.name and (v.name if len(names) == 1 else f"{v.name}-{n}")
        locked = follows_script(v.wpm_locked, v.wpm, spec.wpm)
        out.append(replace(v, draft=n, name=name, category=spec.category,
                           speakers=spec.speakers, wpm=spec.wpm if locked else v.wpm,
                           wpm_locked=locked))  # fmt: skip
    return out


def _expand_method(job: Job, v: Variant) -> list[Variant]:
    """Settle how the take counts words (empty = the job's); "both" becomes an NCRA take and an
    actual-words take of the same text, at the same WPM."""
    method = v.method or job.method
    if method != "both":
        return [replace(v, method=method)]
    return [replace(v, method=m, name=v.name and f"{v.name}-{tag}")
            for m, tag in (("syllabic", "ncra"), ("actual", "actual"))]  # fmt: skip


def _walk_keys(d):
    for k, v in d.items():
        yield str(k)
        if isinstance(v, dict):
            yield from _walk_keys(v)
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    yield from _walk_keys(x)


def read_job_text(path: Path) -> str:
    """A job file's text, whichever program saved it (Notepad and PowerShell can make UTF-16)."""
    from steno_dictation.grading.files import decode_text

    return decode_text(Path(path).read_bytes())


def load_job(path: Path) -> Job:
    return parse_job(read_job_text(path), str(path))


def job_to_yaml(job: Job) -> str:
    return yaml.safe_dump(asdict(job), sort_keys=False, allow_unicode=True)


def settings_schema(cls=Job) -> list[dict]:
    """Field registry for UIs: name, type, default, help, ranges/choices."""
    out = []
    for f in fields(cls):
        default = f.default if f.default is not MISSING else f.default_factory()  # type: ignore
        out.append({"name": f.name, "type": str(f.type), "default": default, **f.metadata})
    return out


# --- running ---------------------------------------------------------------------------------
_CLONE_ROLE_VOICES = {"THE COURT": "judge", "A": "witness", "THE WITNESS": "witness",
                      "NARRATOR": "defense"}  # fmt: skip
_MALE_SPARES = ("prosecutor", "southern_m", "newyork_m", "british_m")
_FEMALE_SPARES = ("defense", "irish_f", "australian_f", "witness")
# a male witness: the library has no General American man besides the attorney and the judge
_WITNESSES = {"female": ("witness", "irish_f", "australian_f"),
              "male": ("newyork_m", "southern_m", "british_m", "scottish_m")}  # fmt: skip


def cast_voices(script, engine: str, overrides: dict[str, str],
                cast: list[dict] | None = None) -> dict[str, str]:  # fmt: skip
    """Voices by role and gender: the examiner gets the prosecutor (MR.) or defense (MS.) voice,
    other attorneys the next free voice of their gender, and the witness a voice of the
    witness's gender (from ``cast``, the script's cast). Overrides are used as given;
    ``pipeline.cast.gender_problems`` reports any that don't match."""
    from steno_dictation.pipeline import ALIASES, voices_for
    from steno_dictation.pipeline.cast import speaker_genders, voice_gender
    from steno_dictation.pipeline.script import NARRATOR
    from steno_dictation.tts import get_provider

    genders = speaker_genders(script, cast)
    if engine == "kokoro":
        from steno_dictation.tts.kokoro import KOKORO_VOICES

        out = voices_for(get_provider("kokoro"), script.speakers, overrides)
        for s, v in out.items():
            want = genders.get(s)
            if s in overrides or s == "THE WITNESS" or not want or voice_gender(engine, v) == want:
                continue
            free = [x for x in KOKORO_VOICES if x not in out.values()
                    and voice_gender(engine, x) == want and x[0] == v[0]]  # fmt: skip
            out[s] = free[0] if free else v
    else:
        out, used = {}, set(overrides.values())
        # hand-picked voices of the people in this script: nobody else gets one by default
        picked = {}
        for s in script.speakers:
            if s in overrides:
                picked.setdefault(overrides[s], ALIASES.get(s, s))
        examiners = [t.speaker for t in script.turns if t.role == "Q"]
        order = sorted(script.speakers, key=lambda s: (s not in examiners, s))
        for s in order:
            if s in overrides:
                out[s] = overrides[s]
                continue
            want = genders.get(s)
            role_voice = _CLONE_ROLE_VOICES.get(s)
            me = ALIASES.get(s, s)
            free = picked.get(role_voice, me) == me
            if s == NARRATOR and role_voice in out.values():
                free = False  # a woman attorney has it (2026-12-24)
            if role_voice and free and want in (None, voice_gender(engine, role_voice)):
                out[s] = role_voice
            else:
                if s in ("A", "THE WITNESS"):
                    pool = _WITNESSES.get(want) or _WITNESSES["female"] + _WITNESSES["male"]
                elif s == NARRATOR:
                    pool = _MALE_SPARES + _FEMALE_SPARES
                else:
                    pool = _FEMALE_SPARES if want == "female" else _MALE_SPARES
                out[s] = next((v for v in pool if v not in used), pool[0])
            used.add(out[s])
    if "THE WITNESS" in out and "A" in out and "THE WITNESS" not in overrides:
        out["THE WITNESS"] = out["A"]
    return {s: out[s] for s in script.speakers}


def load_job_sources(job: Job, out_dir: Path, log=print) -> list:
    """Load each source once and save its extracted text to ``out_dir/sources/`` so users
    can see exactly what the LLM was given."""
    from steno_dictation.generate.sources import load_source, pasted_text, read_file

    docs = []
    for i, spec in enumerate(job.sources, 1):
        if spec.file:
            doc = read_file(Path(spec.file))
        elif spec.url:
            doc = load_source(spec.url)
        else:  # only ever text, even if it starts with a web address or names a file
            doc = pasted_text(spec.text or "")
        sdir = Path(out_dir) / layout.SOURCES
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / f"{i:02d}.txt").write_text(f"# {doc.title}\n# {doc.origin}\n\n{doc.text}\n",
                                           encoding="utf-8")  # fmt: skip
        # what it's called and where it's from stay out of the log: Report a problem collects it
        log(f"source {i}: {doc.words} words (saved in {layout.SOURCES}/{i:02d}.txt)")
        docs.append(doc)
    return docs


LLM_NOTICE = (
    "Scripts were written by an AI language model. Facts, names, dates, and legal procedure "
    "are not checked, so treat the content as practice material, not as a reference."
)


def _draft_summary(ddir: Path) -> str | None:
    """'caption (names)' of an existing draft, so sibling drafts can be told to differ."""
    meta_path = ddir / layout.SCRIPT_META
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    names = ", ".join(c["name"] for c in meta.get("cast", []) if c.get("name"))
    script = ddir / layout.SCRIPT
    text = read_script(script) if script.exists() else ""
    stamps = list(dict.fromkeys(m.group() for m in _DATE_OR_TIME.finditer(text)))[:6]
    return (f"{meta.get('caption', '')}" + (f"; people: {names}" if names else "")
            + (f"; dates/times: {', '.join(stamps)}" if stamps else ""))  # fmt: skip


_DATE_OR_TIME = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December) \d{1,2}(?:st|nd|rd|th)?(?:, \d{4})?|\b\d{1,2}:\d{2} ?[ap]\.?m\.?",
    re.IGNORECASE,
)


def _write_draft_index(job: Job, drafts_dir: Path) -> None:
    """scripts/index.md: every draft with its temperature, length, keyword check, and opening,
    so users can pick which ones to render."""
    out = [f"# Drafts: {job.name}\n", f"> {LLM_NOTICE}\n",
           "Render any of them by adding variants, e.g. `- {draft: <name>, wpm: 225}`, or a "
           "set name to render every draft in it. Each draft's folder also has "
           "made-from.yaml (what it was written from) and writer-log.json (every prompt and "
           "reply).\n"]  # fmt: skip
    for name, (d, temp, _) in job.draft_index().items():
        ddir = drafts_dir / name
        if not (ddir / layout.SCRIPT).exists():
            continue
        meta = json.loads((ddir / layout.SCRIPT_META).read_text(encoding="utf-8")) if (
            ddir / layout.SCRIPT_META).exists() else {}  # fmt: skip
        lines = read_script(ddir / layout.SCRIPT).splitlines()
        opening = " / ".join(ln for ln in lines if ln.strip() and not ln.startswith("BY "))[:300]
        out += [
            f"## {name}: {meta.get('caption', '')}",
            f"- {d.category}, temperature {temp:g}, {meta.get('words', '?')} words "
            f"({d.minutes:g} min at {d.wpm:g} WPM), {meta.get('llm', '')}",
            f"- keywords: {meta.get('keywords', '—')}",
            *[f"- note: {n}" for n in meta.get("notes", [])],
            f"- opening: {opening}…",
            f"- file: `{(ddir / layout.SCRIPT).as_posix()}`",
            "",
        ]
    drafts_dir.mkdir(parents=True, exist_ok=True)
    (drafts_dir / "index.md").write_text("\n".join(out), encoding="utf-8")


def _fmt_duration(s: float) -> str:
    s = round(s, 1)  # first: 119.97 s is 2:00.0, not 1:60.0
    return f"{int(s // 60)}:{s % 60:04.1f}"


def keyword_rules(job: Job) -> tuple:
    """The job's words to include and to avoid, as keyword rules."""
    from steno_dictation.vocab import KeywordRule

    return tuple(
        [KeywordRule(k.term, k.min, False, tuple(k.removed)) for k in job.include]
        + [KeywordRule(k.term, 1, True, tuple(k.removed)) for k in job.exclude]
    )


def word_conflicts(job: Job) -> str:
    """Why no script can follow the job's word rules (a word to include shares a family with
    one to avoid), or "". Loads the dictionary the first time (~3 s), so only when both lists
    have words."""
    from steno_dictation.vocab.check import conflict_message, conflicts

    if not (job.include and job.exclude):
        return ""
    rules = keyword_rules(job)
    pairs = conflicts([r for r in rules if not r.exclude], [r for r in rules if r.exclude])
    return conflict_message(pairs) if pairs else ""


# how RTF, Word (.docx and .doc), and PDF files start
_NOT_TEXT = (b"{\\rtf", b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF")


def read_script(path: Path, ours: bool = False) -> str:
    """A script file's text, whichever program saved it: people's own files and hand-edited
    drafts can be Windows-1252 or UTF-16 (older Windows programs, Notepad's "Unicode").
    ``ours``: the copy in a recording's folder, only compared. Version 0.17.0 and before copied
    a Word or RTF file's codes there; the person can't fix that file, so it isn't refused."""
    from steno_dictation.grading.files import decode_text

    data = Path(path).read_bytes()
    if not ours and data.startswith(_NOT_TEXT):  # its codes would be read aloud
        raise JobError(f"{Path(path).name} is a word processor file or a PDF, not plain text. Open "
                       "it, save it as plain text (.txt), and use that file.")  # fmt: skip
    return decode_text(data).replace("\r\n", "\n").replace("\r", "\n")


def recording_minutes(job: Job, v: Variant, quick: bool = True) -> float:
    """About how long a recording runs, for costs and disk space. (``Variant.length`` says 5 for
    one that reads a whole script, whatever the script's length.) ``quick``: a script file's
    words by their usual ratio, not counted sound by sound, which is slow for the window."""
    if v.draft and v.draft in (index := job.draft_index()):
        spec = index[v.draft][0]
        whole = spec.minutes * spec.wpm / v.wpm
        return min(whole, v.minutes) if v.minutes else whole
    if v.script and Path(v.script).is_file():
        from steno_dictation.generate.script_gen import script_words, writer_words
        from steno_dictation.pipeline.script import parse_script
        from steno_dictation.wordcount import CountMethod

        method = CountMethod(v.method or job.method)
        try:
            if quick:
                turns = parse_script(read_script(v.script)).turns
                words = sum(len(t.text.split()) for t in turns) / writer_words(1.0, method)
            else:
                words = script_words(read_script(v.script), method)
        except (JobError, OSError, ValueError):  # the run says what's wrong with it
            return v.length()
        return words / v.wpm
    return v.length()


def script_source(job: Job, v: Variant, out_dir: Path) -> Path:
    """The script file a variant reads: its draft, its script file, or the script written for
    it in its recording folder. The actual-words half of an NCRA/actual pair (``method: both``)
    reads its NCRA twin's script, so the two differ only in pacing."""
    if v.draft:
        return layout.draft_dir(out_dir, v.draft) / layout.SCRIPT
    if v.script:
        return Path(v.script)
    if v.method == "actual":
        # a named pair is <name>-ncra and <name>-actual (``_expand_method``); job.yaml saves
        # the pair expanded, so this finds it again after the job is saved and opened
        name = v.name and v.name.removesuffix("-actual") + "-ncra"
        twin = replace(v, method="syllabic", name=name)
        if (not v.name or v.name.endswith("-actual")) and twin in job.variants:
            v = twin
    return layout.recording_dir(out_dir, v.label()) / layout.SCRIPT


def recording_text(job: Job, v: Variant, out_dir: Path) -> str:
    """The exact script a variant records: its draft (trimmed if ``minutes`` asks; by the job's
    word count, so an NCRA/actual pair reads the same text), its script file, or the script
    written for it."""
    from steno_dictation.generate.script_gen import trim_script_text
    from steno_dictation.wordcount import CountMethod

    text = read_script(script_source(job, v, out_dir))
    if v.draft and v.minutes:
        text = trim_script_text(text, v.category, v.minutes * v.wpm, CountMethod(job.method))
    return text


def made_from(job: Job, category: str, words: float, speakers: int, temperature: float,
              seed: int) -> str:  # fmt: skip
    """``made-from.yaml``: what a script was written from (the job's inputs at the time), so
    it still says so after the job changes or the script moves to earlier-scripts."""
    data = _made_from_data(job, category, words, speakers, temperature, seed)
    head = ("# What this script was written from: the job's inputs when it was written.\n"
            "# The exact prompts and replies are in writer-log.json.\n")  # fmt: skip
    return head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def _made_from_data(job: Job, category: str, words: float, speakers: int, temperature: float,
                    seed: int) -> dict:  # fmt: skip
    return {
        "written": time.strftime("%Y-%m-%d %H:%M"),
        "job": job.name,
        "idea": job.idea,
        "guidance": job.guidance,
        "include": [asdict(k) for k in job.include],
        "exclude": [asdict(k) for k in job.exclude],
        "sources": [{k: v for k, v in asdict(s).items() if v} for s in job.sources],
        "source_mode": job.source_mode,
        "keep_names": job.keep_names,
        "writer": {"provider": job.llm.provider, "model": job.llm.model or "(default)"},
        "kind": category,
        "words": round(words),
        "speakers": speakers,
        "temperature": temperature,
        "seed": seed,
        "instructions": job.briefs.get(category) or "(the standard ones)",
    }


# What decides whether a recording's own script still fits the job. The writer and the seed
# don't: another writer picked for the next script is no reason to throw this one away.
_SCRIPT_INPUTS = ("idea", "guidance", "include", "exclude", "sources", "source_mode",
                  "keep_names", "kind", "words", "speakers", "temperature",
                  "instructions")  # fmt: skip


def _nameless(speaker: str) -> str:
    """A speaker for the log, which goes into problem reports: "MR. ROE" -> "MR."."""
    return re.sub(r"^((?:MR|MRS|MS|MISS|DR|JUDGE)\b\.?) .+", r"\1", speaker, flags=re.I)


def _script_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def is_copy(files: layout.Take) -> bool:
    """Is the script in a recording's folder a copy of a draft or of a script file, and not one
    written for the recording? Only if the run that copied it said so (``Take.copied``) and
    nobody has changed it since: anything else counts as the recording's own."""
    mark = layout.read_json(files.copied).get("text")
    return bool(mark) and files.script.is_file() and mark == _script_hash(
        read_script(files.script, ours=True))  # fmt: skip


def _copy_script(job: Job, v: Variant, out_dir: Path, files: layout.Take, text: str) -> bool:
    """Put the script a recording reads from elsewhere (a draft, a script file, or its NCRA
    twin's) in its folder, with that script's own ``script.json`` (caption, topic, cast) or
    none: an earlier script's would name and introduce the wrong case. True if the text is new
    there. A script of the recording's own that it replaces goes to ``earlier-scripts/``."""
    source = script_source(job, v, out_dir)
    if source.resolve() == files.script.resolve():
        return False
    twins = not v.draft and not v.script
    new = not files.script.is_file() or read_script(files.script, ours=True) != text
    if new and not twins and not is_copy(files):
        _OldScript(files.folder, out_dir, time.strftime("%Y%m%d-%H%M%S"))
    if not twins:  # before the text: a copy never lies there unmarked
        atomic_write_text(files.copied, json.dumps({"text": _script_hash(text)}))
    if new:
        atomic_write_text(files.script, text)
    copies = [(layout.script_meta(source), files.meta)]
    if twins:  # written for this recording too: it keeps the script if the NCRA half goes
        copies.append((source.parent / layout.MADE_FROM, files.folder / layout.MADE_FROM))
        files.copied.unlink(missing_ok=True)
    for src, dest in copies:
        if src.is_file():
            atomic_write_text(dest, src.read_text(encoding="utf-8-sig"))
        else:
            dest.unlink(missing_ok=True)
    return new


def own_script_fits(job: Job, v: Variant, out_dir: Path) -> bool:
    """Was the script this recording wrote for itself made from the job as it is now? True if
    nothing says otherwise (no ``made-from.yaml``, or one from before a setting existed), so a
    finished recording is never replaced on a guess. A copy of another script isn't its own."""
    path = script_source(job, v, out_dir).parent / layout.MADE_FROM
    if is_copy(layout.Take(path.parent)):
        return False
    try:
        stat = path.stat()
        was = _read_made_from(path, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, yaml.YAMLError):
        return True
    if not isinstance(was, dict):
        return True
    now = _made_from_data(job, v.category, v.length() * v.wpm, v.speakers, v.temperature, 0)
    # (YAML changes a few odd characters: compare what the file would say)
    return all(was[k] == _as_saved(now[k]) for k in _SCRIPT_INPUTS if k in was)


@functools.lru_cache(maxsize=32)
def _read_made_from(path: Path, _changed: int, _size: int):
    """A ``made-from.yaml``, read once while it stays the same: the window asks at every key
    press, and one with a long source takes a second."""
    return yaml.safe_load(path.read_text(encoding="utf-8-sig"))


def _as_saved(value):
    """``value`` as it comes back from ``made-from.yaml``."""
    if isinstance(value, str):
        return _text_as_saved(value)
    if isinstance(value, dict):
        return {k: _as_saved(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_saved(v) for v in value]
    return value


@functools.lru_cache(maxsize=256)
def _text_as_saved(text: str) -> str:
    return yaml.safe_load(yaml.safe_dump([text], allow_unicode=True, width=100))[0]


class _OldScript:
    """The script a rewrite replaces, kept in ``earlier-scripts/<stamp>/<name>/`` (it may have
    been edited by hand). It leaves its place first, so a run stopped midway doesn't take it
    for the new one; ``restore`` puts it back when the rewrite fails."""

    def __init__(self, folder: Path, out_dir: Path, stamp: str):
        self.script, self.kept = folder / layout.SCRIPT, None
        if not self.script.is_file():
            return
        root = Path(out_dir) / layout.EARLIER / stamp
        self.kept, n = root / folder.name, 2
        while self.kept.exists():
            self.kept, n = root / f"{folder.name}-{n}", n + 1
        self.kept.mkdir(parents=True)
        for src in (self.script, folder / layout.MADE_FROM, folder / layout.WRITER_LOG):
            if src.is_file():
                shutil.copy2(src, self.kept / src.name)
        if layout.script_meta(self.script).is_file():
            shutil.copy2(layout.script_meta(self.script), self.kept / layout.SCRIPT_META)
        self.script.unlink()

    def restore(self) -> None:
        if self.kept is None or self.script.exists():
            return
        # its other files are still in place: a rewrite saves nothing until it has a script
        (self.kept / layout.SCRIPT).replace(self.script)
        shutil.rmtree(self.kept, ignore_errors=True)
        with contextlib.suppress(OSError):
            self.kept.parent.rmdir()  # only if nothing else was moved there


def script_cast(job: Job, v: Variant, out_dir: Path) -> list[dict] | None:
    """The cast saved with a variant's script (names, roles, genders), if there is one."""
    meta = layout.script_meta(script_source(job, v, out_dir))
    if not meta.exists():
        return None
    return json.loads(meta.read_text(encoding="utf-8")).get("cast") or None


def voice_problems(job: Job, out_dir: Path) -> list[tuple[str, str]]:
    """[(variant label, what's wrong)] for recordings where a voice chosen in the job's
    ``voices`` doesn't match the gender of the person it plays. Missing scripts are skipped."""
    from steno_dictation.pipeline.cast import gender_problems
    from steno_dictation.pipeline.script import parse_script

    out = []
    for v in job.variants:
        try:
            script = parse_script(recording_text(job, v, out_dir))
        except OSError:
            continue
        cast = script_cast(job, v, out_dir)
        engine = v.engine or job.engine
        voices = cast_voices(script, engine, {**job.voices, **v.voices}, cast)
        out += [(v.label(), p) for p in gender_problems(script, voices, engine, cast)]
    return out


def word_rule_problems(job: Job, out_dir: Path, rules: tuple | None = None):
    """[(variant label, what's wrong)] for recordings whose script lacks a required word or
    has a forbidden one. Scripts that don't exist yet are skipped."""
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.vocab import check_keywords

    rules = keyword_rules(job) if rules is None else rules
    if not rules:
        return []
    out = []
    for v in job.variants:
        try:
            text = recording_text(job, v, out_dir)
        except OSError:
            continue
        report = check_keywords(" ".join(t.text for t in parse_script(text).turns), list(rules))
        if not report.ok:
            why = report.summary()
            if v.draft and v.minutes:
                why += f" (in the first {v.minutes:g} minutes)"
            out.append((v.label(), why))
    return out


def run_job(
    job: Job,
    out_dir: Path | None = None,
    scripts_only: bool = False,
    regenerate: bool = False,
    log=print,
    events=None,
    rerecord: bool = False,
    rent: bool = True,
) -> Path:
    """``rerecord`` makes every recording again, even ones already made from the same script
    and settings (those are reused otherwise). ``events(kind, **data)``, if given, gets
    structured progress for front ends: ``phase`` (name: llm/tts/check, items), ``llm``
    (provider, model, host, local), ``engine`` (name), ``item`` (phase, label, index, total),
    ``script`` (label, path) when one is written, and ``warning`` (text) for problems the run
    survives (a speech check that couldn't run, videos that couldn't be made), and ``rental``
    (state: starting/working, dollars, seconds) while a rented GPU is used.

    ``job.compute: runpod`` makes the recordings and checks them on a rented GPU
    (``service.rental``); everything else is the same. However the run ends, what it still has
    running there is cancelled. ``rent=False``: nobody was asked (every recording is made), so
    nothing may be rented, whatever the job says."""
    rental = None
    if job.compute == "runpod" and job.variants and not scripts_only and rent:
        rental = _rent(job, Path(out_dir or OUTPUT_DIR / "jobs" / job.name), log, events)
    try:
        out = _run_job(job, out_dir, scripts_only, regenerate, log, events, rerecord, rental)
        # parts kept for a recording the job no longer makes; a check that failed partway goes on
        # from its own the next time
        if rental is not None and not rental.unfinished:
            shutil.rmtree(layout.rented_dir(out), ignore_errors=True)
        return out
    finally:
        if rental is not None:
            rental.close()


def _rent(job: Job, out_dir: Path, log, events):
    """The run's use of a rented GPU. Asks RunPod nothing yet; refuses what can't work before
    any script is written for it."""
    from steno_dictation.service import rental, runpod

    runpod.require_available()
    other = sorted({v.engine or job.engine for v in job.variants} - {"qwen3tts"})
    if other:
        raise JobError(f"A rented GPU can only use the qwen3tts voices, not {', '.join(other)}. "
                       "Change the voice engine, or make the recordings on this "
                       "computer.")  # fmt: skip
    r = rental.Rental(job.name, layout.rented_dir(out_dir), log=log, events=events)
    _set_retries(job, r)
    return r


def _run_job(job: Job, out_dir: Path | None, scripts_only: bool, regenerate: bool, log, events,
             rerecord: bool, rental) -> Path:  # fmt: skip
    from steno_dictation.errors import explain
    from steno_dictation.generate import ScriptGenerator, ScriptRequest
    from steno_dictation.generate.script_gen import SHORT_SCRIPT_FRACTION
    from steno_dictation.llm import get_llm
    from steno_dictation.pipeline.export import (
        export_take,
        fingerprint,
        load_take,
        read_render,
        reusable,
        text_hash,
        write_mp3,
        write_render,
    )
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.pipeline.validate import (
        asr_validate,
        gap_warning,
        speech_only_wpm,
        timeline_windows,
    )
    from steno_dictation.tts import get_provider
    from steno_dictation.wordcount import CountMethod

    emit = events or (lambda kind, **data: None)

    def warn(text: str) -> None:
        log(f"warning: {text}")
        emit("warning", text=text)

    from steno_dictation.tts import worker as worker_mod

    worker_mod.warning_hooks[:] = [warn]  # an engine on the processor: say so (this run only)
    no_mp3: set[str] = set()  # recordings whose MP3 couldn't be made this run (said once)

    def make_mp3(files: layout.Take) -> None:
        """The recording's MP3, if MP3s are wanted and it has none. A recording is never lost
        to its MP3: if ffmpeg fails (after its own second try), the run goes on with a
        warning, and any later run makes the MP3 from the saved WAV."""
        if not job.mp3 or files.mp3.is_file():
            return
        try:
            write_mp3(files.wav, files.mp3, **({} if job.auto_retry else {"tries": 1}))
        except Exception as e:  # noqa: BLE001 - reported; the WAV and answer key are saved
            no_mp3.add(files.folder.name.casefold())
            log(f"[{files.folder.name}] MP3 not made: {e}")
            warn(
                f"The MP3 of ‘{files.media_name or files.folder.name}’ couldn't be made. "
                f"{explain(e).message} The recording itself is saved (a WAV file, in its "
                "folder under recordings); make the recordings again to try the MP3 again."
            )

    out_dir = Path(out_dir or OUTPUT_DIR / "jobs" / job.name)
    out_dir.mkdir(parents=True, exist_ok=True)
    layout.migrate_job(out_dir)  # a folder from an earlier version: today's layout first
    atomic_write_text(out_dir / layout.JOB_FILE, job_to_yaml(job))
    method = CountMethod(job.method)
    rules = keyword_rules(job)
    labels = [v.label().casefold() for v in job.variants]
    if len(set(labels)) != len(labels):
        raise JobError("Two recordings have the same name. Give each a name of its own.")
    clash = word_conflicts(job)
    if clash:  # every script would be refused before recording: don't write any
        raise JobError(clash)

    # Phase 1: scripts (LLM), then unload it before any TTS model loads.
    # Work items: (label, folder, category, target words, speakers, temperature, seed).
    drafts_dir = layout.scripts_dir(out_dir)
    index = job.draft_index()
    needs = []
    for name, (d, temp, k) in index.items():
        if regenerate or not (drafts_dir / name / layout.SCRIPT).exists():
            seed = (job.seed if d.seed is None else d.seed) + 1000 * k  # distinct per draft
            needs.append((name, drafts_dir / name, d.category, d.minutes * d.wpm, d.speakers,
                          temp, seed))  # fmt: skip
    for v in job.variants:
        if v.script or v.draft:
            continue
        vdir = layout.recording_dir(out_dir, v.label())
        if script_source(job, v, out_dir).parent != vdir:
            continue  # reads its NCRA twin's script
        if regenerate or not (vdir / layout.SCRIPT).exists() or is_copy(layout.Take(vdir)):
            seed = job.seed if v.seed is None else v.seed
            needs.append((v.label(), vdir, v.category, v.length() * v.wpm, v.speakers,
                          v.temperature, seed))  # fmt: skip
    if needs:
        emit("phase", name="llm", items=len(needs))
        docs = load_job_sources(job, out_dir, log)
        llm = get_llm(job.llm.provider, job.llm.model, job.llm.base_url,
                      **({"think": job.llm.think, "allow_cloud": job.llm.allow_cloud}
                         if job.llm.provider == "ollama" else {}))  # fmt: skip
        emit("llm", provider=job.llm.provider, model=llm.model, host=getattr(llm, "host", None),
             local=llm.local)  # fmt: skip
        if not llm.local:
            sent = "idea, guidance, keywords" + (" and source text" if docs else "")
            log(f"note: scripts are written by {llm.name} ({llm.model}); the {sent} are sent to"
                " that provider")  # fmt: skip
        stamp = time.strftime("%Y%m%d-%H%M%S")
        gen = ScriptGenerator(llm, log=log, progress=lambda f: emit(
            "progress", phase="llm", fraction=round(f, 3)))  # fmt: skip
        _set_retries(job, llm, gen)
        try:
            for i, (label, vdir, category, words, speakers, temp, seed) in enumerate(needs):
                emit("item", phase="llm", label=label, index=i, total=len(needs))
                siblings = [n for n, (d, _, _) in index.items()
                            if label in index and d is index[label][0] and n != label]  # fmt: skip
                others = tuple(filter(None, (_draft_summary(drafts_dir / n) for n in siblings)))
                req = ScriptRequest(job.idea, category, words, method, speakers, rules,
                                    job.guidance, seed, tuple(docs), job.source_mode,
                                    job.keep_names, temperature=temp, others=others,
                                    brief=job.briefs.get(category, ""))  # fmt: skip
                log(f"[{label}] writing script ({words:.0f} words, temperature {temp:g})")
                # when rewriting, move the old one out first: if this run is stopped midway, the
                # draft counts as missing (rewritten next time), never as an old/new mix
                script = vdir / layout.SCRIPT
                old = _OldScript(vdir, out_dir, stamp)
                gen.calls, gen.seconds = [], 0.0  # per-script log and timing
                try:
                    res = gen.generate(req)
                except BaseException:
                    old.restore()
                    raise
                if i == 0 and hasattr(llm, "memory_problem"):  # once: the model is loaded now
                    if problem := llm.memory_problem():
                        warn(problem)
                meta = {"caption": res.caption, "cast": res.cast, "llm": res.llm,
                        "category": category, "topic": res.topic, "temperature": temp, "seed": seed,
                        "words": round(res.words, 1), "keywords": res.keywords.summary(),
                        "notes": res.notes, "llm_seconds": round(res.llm_seconds, 1),
                        "sources": [d.origin for d in docs],
                        "verbatim_runs": res.verbatim}  # fmt: skip
                # script.txt last and atomically: its presence means the draft is complete,
                # and a later run reuses it, so a stopped run must not leave half of one
                atomic_write_text(vdir / layout.WRITER_LOG, json.dumps(res.calls, indent=1))
                atomic_write_text(
                    vdir / layout.MADE_FROM, made_from(job, category, words, speakers, temp, seed)
                )
                atomic_write_text(layout.script_meta(script), json.dumps(meta, indent=2))
                atomic_write_text(script, res.text)
                emit("script", label=label, path=str(script))
                rules_met = "word rules met" if res.keywords.ok else "word rules not all met"
                log(f"[{label}] {res.words:.0f} words; {rules_met}")
                if res.words < SHORT_SCRIPT_FRACTION * words:
                    warn(f"The script ‘{label}’ came out short: {res.words:.0f} of {words:.0f} "
                         "words, so its recording will be shorter than you asked. Write it "
                         "again, or pick a stronger writer in step 2, Write script.")  # fmt: skip
        finally:
            llm.unload()
    if index:
        _write_draft_index(job, drafts_dir)
        log(f"drafts: {drafts_dir / 'index.md'}")
    if not job.variants:
        log("no variants yet: add some with `draft: <name>` (or a set name for all of them) "
            "and run again")  # fmt: skip
        return out_dir
    if scripts_only:
        log(
            f"scripts written to {out_dir}; review/edit them, then run again without --scripts-only"
        )
        return out_dir

    # Every recording uses the required words and none of the forbidden ones, or none starts.
    broken = word_rule_problems(job, out_dir, rules)
    if broken:
        raise JobError(
            "No recordings made: the words to include or avoid aren't all in these scripts: "
            + "; ".join(f"{label}: {why}" for label, why in broken)
            + ". Edit the scripts (or "
            "change the words), then make the recordings again."
        )
    # ...and every voice matches the gender of the person it plays (names, titles, cast).
    mismatched = voice_problems(job, out_dir)
    if mismatched:
        raise JobError(
            "No recordings made: a voice doesn't match the person it plays: "
            + "; ".join(f"{label}: {why}" for label, why in mismatched)
            + ". Pick a voice of the right gender in the job's voices (or remove it to let "
            "the app choose), then make the recordings again."
        )

    # Phase 2: takes (TTS), grouped by engine so each model loads once. Each recording is saved
    # as soon as it's made, so a later failure (or Stop) keeps it, and a recording whose inputs
    # haven't changed since the last run is reused instead of made again (``rerecord`` forces).
    plans = []  # (variant, engine, files, text, script, voices, cfg, fingerprint)
    for v in job.variants:
        engine = v.engine or job.engine
        files = layout.Take(layout.recording_dir(out_dir, v.label()))
        text = recording_text(job, v, out_dir)
        # a draft's (trimmed if `minutes` asks), a script file's, or an NCRA twin's script
        if _copy_script(job, v, out_dir, files, text) and not v.script:
            emit("script", label=v.label(), path=str(files.script))
        script = parse_script(text)
        voices = cast_voices(script, engine, {**job.voices, **v.voices},
                             script_cast(job, v, out_dir))  # fmt: skip
        cfg = PacingConfig(target_wpm=v.wpm, method=CountMethod(v.method or job.method),
                           noise_dbfs=v.noise_dbfs,
                           seed=job.seed if v.seed is None else v.seed)  # fmt: skip
        fp = fingerprint(text, voices, engine, cfg, job.introductions)
        plans.append((v, engine, files, text, script, voices, cfg, fp))

    takes = {}  # label -> (take, intro) for recordings made this run
    todo: dict[str, list] = {}
    for p in plans:
        if not rerecord and reusable(p[2], p[7]):
            log(f"[{p[0].label()}] already made from this script and these settings: reusing it")
        else:
            todo.setdefault(p[1], []).append(p)
    total = sum(len(ps) for ps in todo.values())
    emit("phase", name="tts", items=total)
    for engine, group in todo.items():
        emit("engine", name=engine)
        tts = get_provider(engine, seed=job.seed, **({"rental": rental} if rental else {}))
        _set_retries(job, tts)
        try:
            for v, _, files, text, script, voices, cfg, fp in group:
                emit("item", phase="tts", label=v.label(), index=len(takes), total=total)
                old = read_render(files)
                if old.get("text") not in (None, text_hash(text)) and files.pictures.exists():
                    shutil.rmtree(files.pictures, ignore_errors=True)  # pictures of old text
                # "Make them again" on a recording that exists: a new voice seed, or the engine
                # (seeded per batch) would skip the same words again; ordinary runs repeat exactly
                remakes = int(old.get("remakes") or 0) + 1 if rerecord and old else 0
                if hasattr(tts, "seed"):
                    tts.seed = job.seed + REMAKE_SEED_STEP * remakes
                log(f"[{v.label()}] rendering with {engine}: "
                    + ", ".join(f"{_nameless(s)}={x}" for s, x in voices.items()))  # fmt: skip
                take = pace_take(script, voices, cfg, tts=tts, log=log, progress=lambda f: emit(
                    "progress", phase="tts", fraction=round(f, 3)),
                    **({} if job.auto_retry else {"retry": False}))  # fmt: skip
                intro = None
                if job.introductions:
                    intro = _render_intro(script, files.folder, voices, tts, cfg, take, log)
                files.render.unlink(missing_ok=True)  # until the new files are all written
                windows = timeline_windows(take)
                export_take(take, files.folder, windows, speech_only_wpm(take),
                            None, mp3=False, intro=intro,
                            topic=Path(v.script).stem if v.script else "")  # fmt: skip
                write_render(files, take, fp, text, 0 if intro is None else len(intro),
                             checked=not job.asr, remakes=remakes)  # fmt: skip
                if rental:
                    rental.saved()
                make_mp3(files)  # after the recording counts as made: an MP3 never costs one
                log(f"[{v.label()}] saved: {files.media_name or files.folder.name}")
                if not windows.passed:  # the pacer's own timing: exact, so worth saying
                    s = windows.summary()
                    warn(
                        f"‘{files.media_name or v.label()}’ isn't at {cfg.target_wpm:g} WPM all "
                        f"the way through: its 30-second stretches run from {s['min_wpm']:.0f} "
                        f"to {s['max_wpm']:.0f} WPM. It's saved, and its report says more. A "
                        "voice with a natural pace nearer this speed usually fits better."
                    )
                takes[v.label()] = (take, intro)
        finally:
            if hasattr(tts, "unload"):
                tts.unload()
    made = set(takes)

    # Phase 3: the speech check (ASR) for recordings that haven't had one. A check that can't
    # run (no model download, say) is a warning: the recordings are already saved.
    checks = [p for p in plans if not read_render(p[2]).get("checked")] if job.asr else []
    if checks:
        emit("phase", name="check", items=len(checks))
        if rental:
            from steno_dictation.asr.remote import RemoteWhisperASR
    for i, (v, _, files, text, *_) in enumerate(checks):
        label = v.label()
        emit("item", phase="check", label=label, index=i, total=len(checks))
        just_made = takes.pop(label, None)
        if rental:  # as it's saved: a later run finds the pieces already paid for by their sound
            just_made = None
        take, intro = just_made or load_take(files, text)
        asr = None
        for attempt in range(1, (CHECK_TRIES if job.auto_retry else 1) + 1):
            try:
                asr = asr_validate(take, **({"asr": RemoteWhisperASR(rental)} if rental else {}))
                break
            except Exception as e:  # noqa: BLE001 - reported, and the recording is kept
                why = explain(e)
                if attempt < CHECK_TRIES and job.auto_retry and why.kind not in _NO_USE_AGAIN:
                    log(f"[{label}] speech check didn't work ({why.kind}); trying once more")
                    time.sleep(CHECK_RETRY_PAUSE_S)
                    continue
                log(f"[{label}] speech check skipped: {why.message}")
                emit("warning", text=f"{label}: the speech check couldn't run. {why.message} "
                     "The recording is saved; make the recordings again to check it.")  # fmt: skip
                break
        if asr is None:
            if rental:  # it tried again already, and each failed try can be paid for
                rental.unfinished = True
                if rest := len(checks) - i - 1:
                    log(f"speech checks: {rest} more skipped, because the rented GPU failed")
                    emit("warning", text=f"The speech check of {rest} more recording(s) was "
                         "skipped too, so that no more of your RunPod credit goes to a GPU that "
                         "isn't working. They're saved; make the recordings again to check "
                         "them.")  # fmt: skip
                break
            continue
        export_take(take, files.folder, timeline_windows(take), speech_only_wpm(take), asr,
                    mp3=False, intro=intro,
                    topic=Path(v.script).stem if v.script else "")  # fmt: skip
        make_mp3(files)
        state = read_render(files)
        write_render(files, take, state.get("fingerprint", ""), text,
                     int(state.get("intro_samples", 0)), checked=True,
                     remakes=int(state.get("remakes") or 0))  # fmt: skip
        if rental:
            rental.saved()
        if asr.gaps:  # words the voice may have skipped: a warning, never a failed recording
            intro_s = 0.0 if intro is None else len(intro) / take.sample_rate
            warn(gap_warning(files.media_name or label, asr.gaps, intro_s))
    takes.clear()  # the audio is on disk: free the memory before the videos
    for p in plans:  # MP3s turned on since the recording was made, or that failed last time
        if p[2].wav.is_file() and p[2].folder.name.casefold() not in no_mp3:
            make_mp3(p[2])

    summary = [
        f"# Job: {job.name}\n",
        f"Idea: {job.idea or '(scripts supplied)'}\n",
        *([f"> {LLM_NOTICE}\n"] if any(not v.script for v in job.variants) else []),
        "| recording | files in media/ | type | script | words | length | speed (WPM) "
        "| pace check | words heard right | word rules |",
        "|---|---|---|---|---|---|---|---|---|---|",
        *[_summary_row(p[0], p[2], p[3], index, rules) for p in plans],
        "",
        "Pace check: every 30 seconds of the recording is within 12% of its speed (on pace), "
        "or some part isn't (off pace); the recording's report.md says where. Words heard "
        "right: how much of the answer key the speech check heard exactly as written when it "
        "listened to the recording. It makes small mistakes of its own, so a few percent "
        "short of 100 is normal.\n",
        "Every recording's video, MP3, and answer key are in `media/`, named by pace, kind, "
        "voices, and topic. Its working files are in `recordings/<recording>/`: the WAV master, "
        "report.md, and script.txt (the text recorded); its pictures in `pictures/`, the "
        "timing data in `details/`.",
        *(["", rental.cost_text()] if rental and rental.cost_text() else []),
    ]
    atomic_write_text(out_dir / layout.SUMMARY, "\n".join(summary) + "\n")
    log(f"summary: {out_dir / layout.SUMMARY}")
    if job.video:
        need = [p[2].folder for p in plans if p[0].label() in made or not p[2].video.is_file()]
        saved = "The MP3s and answer keys are saved; make the recordings again to try the " \
                "videos again."  # fmt: skip
        try:
            failed = _make_videos(job, need, log, emit) or []
        except Exception as e:  # noqa: BLE001 - the MP3s and answer keys are already saved
            why = explain(e).message
            log(f"videos: not made: {why}")
            emit("warning", text=f"The videos couldn't be made. {why} {saved}")
        else:
            if failed and len(failed) == len(need):
                emit("warning", text=f"The videos couldn't be made. {failed[0][1]} {saved}")
            elif failed:
                names = ", ".join(f"‘{name}’" for name, _ in failed)
                emit("warning", text=f"The videos couldn't be made for {names}. {failed[0][1]} "
                     f"The others were made. {saved}")  # fmt: skip
    log(f"recordings: {layout.media_dir(out_dir)}")
    return out_dir


CHECK_TRIES = 2  # the speech check: one more try (its model's download dropped, say)
CHECK_RETRY_PAUSE_S = 3.0
# would fail the same way ("rented": the rental tried again already)
_NO_USE_AGAIN = ("disk-full", "permission", "gpu-unsupported", "rented")


def _set_retries(job: Job, *parts) -> None:
    """Turn automatic second tries off in the run's writer and engines when the job says so
    (``auto_retry``); by default each keeps its own count (``ollama.RETRIES``,
    ``script_gen.JSON_TRIES`` and ``SCRIPT_TRIES``, ``worker.ENGINE_RESTARTS``)."""
    if job.auto_retry:
        return
    for part in parts:
        for name, off in (("retries", 0), ("restarts", 0), ("auto_retry", False)):
            if hasattr(part, name):
                setattr(part, name, off)


def _draw_pictures(job: Job, take_dirs: list[Path], log, emit) -> None:
    """The pictures are a nice extra, so nothing here may stop a run or cost a video: whatever
    goes wrong, a take without all its pictures gets a title card."""
    from steno_dictation.errors import explain
    from steno_dictation.imagegen import ImageGenerator, availability, memory_problem

    ready, why = availability()
    if not ready:
        log(f"videos: no illustrations ({why}); using title cards")
        return
    short = memory_problem()
    if short:
        log(f"videos: no illustrations ({short}); using title cards")
        emit("warning", text=f"The videos use title cards this time: {short}.")
        return
    try:
        from steno_dictation import illustrate
        from steno_dictation.llm import get_llm

        emit("phase", name="images", items=2)
        llm = get_llm(job.llm.provider, job.llm.model, job.llm.base_url,
                      **({"think": False, "allow_cloud": job.llm.allow_cloud}
                         if job.llm.provider == "ollama" else {}))  # fmt: skip
        emit("llm", provider=job.llm.provider, model=llm.model,
             host=getattr(llm, "host", None), local=llm.local)  # fmt: skip
        try:
            emit("item", phase="images", label="describing scenes", index=0, total=2)
            illustrate.describe_scenes(take_dirs, llm, job.seed, log, progress=lambda f: emit(
                "progress", phase="images", fraction=round(f, 3)))  # fmt: skip
        finally:
            llm.unload()
        images = ImageGenerator()
        try:
            emit("item", phase="images", label="drawing pictures", index=1, total=2)
            illustrate.draw_scenes(take_dirs, images, job.seed, log, progress=lambda f: emit(
                "progress", phase="images", fraction=round(f, 3)))  # fmt: skip
        finally:
            images.unload()
    except Exception as e:  # noqa: BLE001 - optional, and the videos can do without
        why = explain(e).message
        log(f"videos: pictures not finished: {why}; using title cards where any are missing")
        emit("warning", text="The pictures couldn't all be drawn, so videos without all of "
             f"theirs use a title card. {why}")  # fmt: skip


def _summary_row(v: Variant, files: layout.Take, text: str, index: dict, rules) -> str:
    """One recording's row in summary.md, from what's saved on disk (made now or earlier)."""
    from steno_dictation.naming import KINDS
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.vocab import check_keywords

    kind = KINDS.get(v.category, v.category)
    r = layout.read_json(files.result)
    if not r:
        return f"| {v.label()} | — | {kind} | — | — | — | — | not made | — | — |"
    kw = check_keywords(" ".join(t.text for t in parse_script(text).turns), list(rules))
    source = v.script or (f"draft {v.draft}" if v.draft else "written for it")
    heard = "—"  # no speech check
    if r.get("asr") and r["asr"].get("wer") is not None:
        heard = f"{max(0.0, 1 - r['asr']['wer']):.1%}"
    return (
        f"| {v.label()} | {files.media_name} | {kind} | {source} | {r['words']:.0f} | "
        f"{_fmt_duration(r['duration_s'])} | {r['nominal_wpm']:.1f} "
        f"{'actual words' if r.get('method') == 'actual' else 'NCRA'} | "
        f"{'on pace' if r.get('passed') else 'off pace'} | {heard} | "
        f"{'OK' if kw.ok else kw.summary()} |"
    )


def _render_intro(script, take_dir: Path, voices: dict, tts, cfg, take, log):
    """Speaker introductions for one take, at the take's sample rate (None if one voice)."""
    from steno_dictation.pipeline.intro import intro_lines, render_intro

    meta = layout.Take(take_dir).meta
    cast = json.loads(meta.read_text(encoding="utf-8")).get("cast") if meta.exists() else None
    lines = intro_lines(script, cast)
    if not lines:
        return None
    audio, sr = render_intro(lines, voices, tts, cfg.take_lufs, cfg.voice_lufs)
    if sr != take.sample_rate:
        import soxr

        audio = soxr.resample(audio, sr, take.sample_rate)
    log(f"[{take_dir.name}] speaker introductions: {len(lines) - 1} speakers, "
        f"{len(audio) / take.sample_rate:.1f} s (not timed)")  # fmt: skip
    return audio


def _make_videos(job: Job, take_dirs: list[Path], log, emit) -> list[tuple[str, str]]:
    """Phases 4-5: illustrations (the LLM describes scenes, the image model draws them; one
    model on the GPU at a time), then the videos. One video that can't be made doesn't cost
    the others: a video with pictures is tried again as a title card, and what still fails
    comes back as [(recording, why in plain words)] for the run's warning."""
    from steno_dictation.errors import explain
    from steno_dictation.video import make_video

    if job.illustrate:
        _draw_pictures(job, take_dirs, log, emit)
    emit("phase", name="video", items=len(take_dirs))
    once = {} if job.auto_retry else {"retry": False}
    failed = []
    for i, take_dir in enumerate(take_dirs):
        take_dir = Path(take_dir)
        emit("item", phase="video", label=take_dir.name, index=i, total=len(take_dirs))
        try:
            make_video(take_dir, log=log, **once)
            continue
        except Exception as e:  # noqa: BLE001 - reported below; the other videos still get made
            first = e
            log(f"[{take_dir.name}] video not made: {e}")
        name = layout.Take(take_dir).media_name or take_dir.name
        try:  # the pictures may be the trouble (a damaged file, too many for ffmpeg)
            if job.auto_retry and job.illustrate:
                log(f"[{take_dir.name}] trying the video again with a title card")
                make_video(take_dir, log=log, scenes=[])
                emit("warning", text=f"The video of ‘{name}’ has a title card instead of its "
                     "pictures: the video with the pictures couldn't be made.")  # fmt: skip
                continue
        except Exception as e:  # noqa: BLE001
            log(f"[{take_dir.name}] video with a title card not made either: {e}")
        failed.append((name, explain(first).message))
    return failed
