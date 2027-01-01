"""Where a job's files go. One place knows every path, so the pipeline, the CLI, and front ends
agree, and the app can show people where things are (requested 2026-10-23: "it should be
clearer in the GUI where the files are being saved", and tidier folders; 2026-10-30: "the
media output needs to be saved to one folder" with descriptive names)::

    outputs/jobs/<job>/
      job.yaml                  the job: settings and every input (idea, words, sources, writer)
      summary.md                every recording's pace check
      media/                    what students use, every recording side by side, named
                                "225wpm Q&A 4-voice Blood Spatter Expert" (``naming``):
                                <that>.mp4, <that>.mp3, "<that> answer key.txt"
      scripts/
        index.md                every draft, its temperature, length, and opening
        <draft>/                script.txt, made-from.yaml (what it was written from),
                                script.json (caption, topic, cast, word check),
                                writer-log.json (every prompt and reply)
      recordings/
        <name>/                 one recording's working files: <name>.wav (the master),
                                report.md, script.txt (the text recorded)
          pictures/             the video's pictures (scene_NN.png) and illustrations.json
          details/              timeline.json, result.json, windows.csv, script.json,
                                media.json (its name in media/), overlay.png, card.png,
                                copied-script.json (if script.txt is a copy of a draft or file)
      sources/NN.txt            source material as the writer saw it
      earlier-scripts/<stamp>/  drafts from earlier sessions, moved aside before a run
      logs/                     each run's job file and log
      rented-gpu/               only while a recording made on a rented GPU isn't finished: the
                                parts already paid for, so a stopped run picks them up

A recording outside a job (``steno take``) keeps its video, MP3, and answer key in its own
folder, named after it. Folders made by earlier versions (``drafts/``, recordings directly in
the job folder, ``take.wav``, media inside each recording's folder) are converted by
``migrate_job``.
"""

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from steno_dictation import naming
from steno_dictation._paths import OUTPUT_DIR
from steno_dictation.fileio import atomic_write_text

JOB_FILE = "job.yaml"
SUMMARY = "summary.md"
MEDIA = "media"
SCRIPTS = "scripts"
RECORDINGS = "recordings"
SOURCES = "sources"
LOGS = "logs"
EARLIER = "earlier-scripts"
SCRIPT = "script.txt"  # a script's text, in draft and recording folders alike
SCRIPT_META = "script.json"
MADE_FROM = "made-from.yaml"
WRITER_LOG = "writer-log.json"
ANSWER_KEY = " answer key.txt"  # after the recording's name
YOUTUBE = " youtube.txt"  # its title, description, and tags for YouTube (youtube.py)
_SHARED = (".mp4", ".mp3", ANSWER_KEY, YOUTUBE)  # the files that go in media/
_SUFFIXES = (ANSWER_KEY, YOUTUBE)  # multi-word endings: not part of the recording's name
RENTED = "rented-gpu"  # replies from a rented GPU for a recording that isn't finished yet
_LEGACY_DRAFTS = "drafts"
_RESERVED = {MEDIA, SCRIPTS, RECORDINGS, SOURCES, LOGS, EARLIER, RENTED, _LEGACY_DRAFTS}


def jobs_dir() -> Path:
    return OUTPUT_DIR / "jobs"


def practice_dir() -> Path:
    """Graded transcripts, one folder each (``grading.history``): outside the jobs, so a
    student's progress stays when a job is deleted."""
    return OUTPUT_DIR / "practice"


def job_dir(name: str) -> Path:
    return jobs_dir() / name


def media_dir(out_dir: Path) -> Path:
    return Path(out_dir) / MEDIA


def scripts_dir(out_dir: Path) -> Path:
    return Path(out_dir) / SCRIPTS


def draft_dir(out_dir: Path, name: str) -> Path:
    return scripts_dir(out_dir) / name


def rented_dir(out_dir: Path) -> Path:
    return Path(out_dir) / RENTED


def recordings_dir(out_dir: Path) -> Path:
    return Path(out_dir) / RECORDINGS


def recording_dir(out_dir: Path, name: str) -> Path:
    return recordings_dir(out_dir) / name


def script_meta(script: Path) -> Path:
    """The ``script.json`` that goes with a script file: next to it in a draft folder, in
    ``details/`` in a recording folder. ``steno generate`` writes many scripts in one folder,
    so there it has the script's own name (``qa_0.txt``: ``qa_0.json``)."""
    script = Path(script)
    if script.parent.parent.name == RECORDINGS:
        return Take(script.parent).meta
    own = script.with_suffix(".json")
    return own if "cast" in read_json(own) else script.with_name(SCRIPT_META)


def read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass(frozen=True)
class Take:
    """The files of one recording: its folder (``recordings/<name>/``), plus its video, MP3,
    and answer key in the job's ``media/`` folder under its descriptive name."""

    folder: Path

    def __post_init__(self):
        object.__setattr__(self, "folder", Path(self.folder))

    @property
    def name(self) -> str:
        return self.folder.name

    # what people use: in the job's media folder (else on top of the recording's folder)
    @property
    def media_folder(self) -> Path | None:
        """The job's ``media/`` folder; None for a recording outside a job."""
        return self.folder.parent.parent / MEDIA if self.folder.parent.name == RECORDINGS else None

    @property
    def media_name(self) -> str | None:
        """The name of its files in ``media/`` ("225wpm Q&A 4-voice Blood Spatter Expert"), set
        when it was saved; None until then and outside a job."""
        return read_json(self.media_file).get("name") or None

    @property
    def media_file(self) -> Path:
        return self.details / "media.json"

    def _own(self, suffix: str) -> Path:
        """A file named after the folder, in the folder (outside a job, and before media/)."""
        return self.folder / f"{self.name}{suffix}"

    def _shared(self, suffix: str) -> Path:
        name, media = self.media_name, self.media_folder
        return media / f"{name}{suffix}" if name and media else self._own(suffix)

    @property
    def video(self) -> Path:
        return self._shared(".mp4")

    @property
    def mp3(self) -> Path:
        return self._shared(".mp3")

    @property
    def answer_key(self) -> Path:
        return self._shared(ANSWER_KEY)

    @property
    def youtube(self) -> Path:
        return self._shared(YOUTUBE)

    @property
    def audio(self) -> Path:
        """The MP3 if there is one, else the WAV."""
        return self.mp3 if self.mp3.exists() else self.wav

    # the recording's own files
    @property
    def wav(self) -> Path:
        return self._own(".wav")

    @property
    def report(self) -> Path:
        return self.folder / "report.md"

    @property
    def script(self) -> Path:
        return self.folder / SCRIPT

    # the video's pictures
    @property
    def pictures(self) -> Path:
        return self.folder / "pictures"

    @property
    def illustrations(self) -> Path:
        return self.pictures / "illustrations.json"

    # data for the app and the curious
    @property
    def details(self) -> Path:
        return self.folder / "details"

    @property
    def timeline(self) -> Path:
        return self.details / "timeline.json"

    @property
    def result(self) -> Path:
        return self.details / "result.json"

    @property
    def windows(self) -> Path:
        return self.details / "windows.csv"

    @property
    def render(self) -> Path:
        """What the audio was made from (a fingerprint) and whether it's been checked: a later
        run reuses an unchanged recording instead of making it again."""
        return self.details / "render.json"

    @property
    def meta(self) -> Path:
        return self.details / SCRIPT_META

    @property
    def copied(self) -> Path:
        """Says ``script`` is a copy of a draft or a script file (a hash of the copied text),
        not a script written for this recording."""
        return self.details / "copied-script.json"

    @property
    def overlay(self) -> Path:
        return self.details / "overlay.png"

    @property
    def card(self) -> Path:
        return self.details / "card.png"


# --- media names -----------------------------------------------------------------------------
def category_of(speakers) -> str:
    """The kind of take from who speaks, for scripts without a saved category."""
    speakers = sorted(set(speakers))
    return {("NARRATOR",): "literary", ("THE COURT",): "jury_charge"}.get(tuple(speakers), "qa")


def describe(take: Take, wpm: float, method: str, speakers, voices: int,
             fallback: str = "") -> str:  # fmt: skip
    """A recording's media name, from its pace and voices plus its script's kind and topic
    (``details/script.json``). Scripts written before topics existed use their title (prose)
    or the witness's role (Q&A); script files supplied as-is use ``fallback``."""
    category, topic = kind_and_topic(take, speakers, fallback)
    return naming.media_name(wpm, method, category, voices, topic)


def kind_and_topic(take: Take, speakers, fallback: str = "") -> tuple[str, str]:
    """(category, topic) of a recording's script, as its media name and YouTube text use
    them: the saved topic, else (older scripts) the title (prose) or the witness's role
    (Q&A), else ``fallback``."""
    meta = read_json(take.meta)
    category = meta.get("category") or category_of(speakers)
    witness = next((c for c in meta.get("cast") or [] if c.get("designation") == "A"), {})
    topic = (meta.get("topic") or (meta.get("caption") if category != "qa" else "")
             or witness.get("role", "") or fallback)  # fmt: skip
    return category, topic


def _media_stem(filename: str) -> str:
    """The recording name a media file belongs to: "X answer key.txt", "X.mp4" -> "X"."""
    for suffix in _SUFFIXES:
        if filename.endswith(suffix):
            return filename.removesuffix(suffix)
    return Path(filename).stem


def claim_media_name(take: Take, name: str) -> str:
    """Record ``name`` (shortened if the folder's path is long, ``naming.fit_name``, and made
    unique within the job's media folder) as the recording's media name and return it. Names
    other recordings have, and files already in media/, are taken; this recording's own
    earlier files are removed when its name changes (unless a copy of its folder, made by hand,
    has that name too)."""
    media = take.media_folder
    if media is None:
        raise ValueError(f"{take.folder} is not in a job's recordings folder")
    old = take.media_name
    others = {Take(f).media_name for f in media.parent.joinpath(RECORDINGS).iterdir()
              if f.is_dir() and f != take.folder} - {None}  # fmt: skip
    taken = set(others)
    if media.is_dir():
        taken |= {_media_stem(f.name) for f in media.iterdir() if f.is_file()} - {old}
    # short enough that its longest file, while written, stays under Windows' 260 characters
    name = naming.fit_name(name, media, max(_SHARED, key=len))
    name = naming.unique_name(name, taken)
    if old and old != name and old not in others:
        for suffix in _SHARED:
            (media / f"{old}{suffix}").unlink(missing_ok=True)
    media.mkdir(parents=True, exist_ok=True)
    atomic_write_text(take.media_file, json.dumps({"name": name}, indent=2))
    return name


# --- folders from earlier versions ---------------------------------------------------------
def _move(src: Path, dest: Path, moved: list) -> None:
    if src.exists() and not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        moved.append(dest)


def migrate_take(folder: Path) -> list[Path]:
    """Rename an old-style recording folder's files (``take.wav``, ``answer_key.txt``, data
    and pictures loose in the folder) to the folder's name. Returns what moved."""
    t, moved = Take(folder), []
    _move(t.folder / "take.wav", t.wav, moved)
    _move(t.folder / "take.mp3", t._own(".mp3"), moved)
    _move(t.folder / "take.mp4", t._own(".mp4"), moved)
    _move(t.folder / "answer_key.txt", t._own(ANSWER_KEY), moved)
    for name in ("timeline.json", "result.json", "windows.csv", SCRIPT_META, "overlay.png",
                 "card.png"):  # fmt: skip
        _move(t.folder / name, t.details / name, moved)
    _move(t.folder / "illustrations.json", t.illustrations, moved)
    for png in sorted(t.folder.glob("scene_*.png")):
        _move(png, t.pictures / png.name, moved)
    return moved


def migrate_media(folder: Path) -> list[Path]:
    """Move a recording's video, MP3, and answer key from its folder (before 2026-10-30) into
    the job's media folder under a descriptive name. Returns what moved."""
    t, moved = Take(folder), []
    if t.media_folder is None or not any(t._own(s).exists() for s in _SHARED):
        return moved
    name = t.media_name
    if name is None:
        tl = read_json(t.timeline) or read_json(t.result)
        if "target_wpm" not in tl:
            return moved  # not a finished recording
        utts = tl.get("utterances") or []
        voices = len({u.get("voice") for u in utts})  # 0 (unknown) leaves it out of the name
        name = claim_media_name(t, describe(t, tl["target_wpm"], tl.get("method", "syllabic"),
                                            [u.get("speaker") for u in utts], voices))  # fmt: skip
    for suffix in _SHARED:
        _move(t._own(suffix), t.media_folder / f"{name}{suffix}", moved)
    return moved


def is_legacy_take(folder: Path) -> bool:
    return (Path(folder) / "take.wav").exists() or (Path(folder) / "timeline.json").exists()


def migrate_job(out_dir: Path) -> list[Path]:
    """Convert a job folder made by an earlier version: ``drafts/`` becomes ``scripts/``,
    recordings move into ``recordings/``, their files get this layout's names, and their
    videos, MP3s, and answer keys move to ``media/``. Nothing is overwritten or deleted.
    Returns what moved (empty when it's already in shape)."""
    out_dir, moved = Path(out_dir), []
    if not out_dir.is_dir() or Take(out_dir).timeline.is_file():
        return moved  # a recording kept here itself (steno take --out), not a job: leave it whole
    old = out_dir / _LEGACY_DRAFTS
    if old.is_dir():
        for child in sorted(old.iterdir()):
            _move(child, scripts_dir(out_dir) / child.name, moved)
        if not any(old.iterdir()):
            old.rmdir()
    for log in [*out_dir.glob(f"{SCRIPTS}/*/llm_log.json"),
                *out_dir.glob(f"{EARLIER}/*/*/llm_log.json")]:  # fmt: skip
        _move(log, log.with_name(WRITER_LOG), moved)
    for child in sorted(out_dir.iterdir()):
        if child.is_dir() and child.name not in _RESERVED and not child.name.startswith("."):
            if is_legacy_take(child) or (child / SCRIPT).exists():
                _move(child, recording_dir(out_dir, child.name), moved)
    if recordings_dir(out_dir).is_dir():
        for take in sorted(recordings_dir(out_dir).iterdir()):
            if take.is_dir():
                moved += migrate_take(take)
                moved += migrate_media(take)
    return moved


__all__ = [
    "ANSWER_KEY", "EARLIER", "JOB_FILE", "LOGS", "MADE_FROM", "MEDIA", "RECORDINGS", "SCRIPT",
    "SCRIPTS", "SCRIPT_META", "SOURCES", "SUMMARY", "WRITER_LOG", "YOUTUBE", "Take", "category_of",
    "claim_media_name", "describe", "draft_dir", "is_legacy_take", "job_dir", "jobs_dir",
    "media_dir", "migrate_job", "migrate_media", "migrate_take", "recording_dir",
    "recordings_dir", "script_meta", "scripts_dir",
]  # fmt: skip
