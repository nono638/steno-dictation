"""One step at a time, on a script file (``steno take``) or on finished recordings (``check``,
``pictures``, ``video``, ``mp3``, ``youtube``). Each step does what it does in a full run
(``jobs.run_job``), with the same functions.

``recordings`` turns what people type (a folder, a job's name, an MP3) into recording folders.
"""

import argparse
import contextlib
import os
import re
import shutil
import sys
from pathlib import Path

from steno_dictation import layout
from steno_dictation.commands.common import (
    add_llm_args,
    check_limits,
    log,
    plain_failure,
    print_json,
    refuse,
    say,
    voice_choices,
)
from steno_dictation.errors import UserError
from steno_dictation.service.compute import runpod_only
from steno_dictation.tts import DEFAULT_ENGINE, ENGINES


# --- which recordings ------------------------------------------------------------------------
def recordings(args: list[str]) -> list[Path]:
    """The recording folders that ``args`` mean, in order and each once. One of ``args`` is a
    recording's folder, one of its files (its MP3 or video in the job's media folder), or a
    job's folder or name: all of its finished recordings. A folder made by an earlier version
    gets today's layout first. ``UserError`` says what to give instead of one that is none of
    these."""
    found: dict[Path, Path] = {}
    for arg in args:
        for folder in _meant_by(arg):
            found.setdefault(folder.resolve(), folder)
    return list(found.values())


def _meant_by(arg: str) -> list[Path]:
    places = [Path(os.path.abspath(arg))]
    if Path(arg).name == arg:  # not a path: it can be a job's name
        places.append(layout.job_dir(arg))
    for place in places:
        if folders := _recordings_at(place):
            return folders
    if any(_is_job(p) for p in places):
        raise UserError(f"The job ‘{Path(arg).name}’ has no finished recordings yet.")
    what = f"‘{arg}’ is not a recording folder" if places[0].is_dir() else (
        f"‘{arg}’ isn't one of a recording's files" if places[0].is_file() else
        f"There's no recording or job called ‘{arg}’")  # fmt: skip
    raise UserError(f"{what}. Give a recording's folder (outputs/jobs/<job>/recordings/<name>), "
                    "its .mp3 or .mp4, or a job's name for all of its recordings. `steno list` "
                    "shows what there is.")  # fmt: skip


def _recordings_at(place: Path) -> list[Path]:
    if place.is_file():
        return recording_with(place)
    if not place.is_dir():
        return []
    if _is_recording(place):
        return [_in_todays_layout(place)]
    job = place.parent if place.name in (layout.MEDIA, layout.RECORDINGS) else place
    _tidy(job)
    root = layout.recordings_dir(job)
    return sorted(f for f in root.iterdir() if _is_recording(f)) if root.is_dir() else []


def recording_with(file: Path) -> list[Path]:
    """The recording a file belongs to: by its name in the job's media folder, or because it's
    in the recording's own folder."""
    folder = file.parent
    if _is_recording(folder):
        return [_in_todays_layout(folder)]
    root = layout.recordings_dir(folder.parent)
    if folder.name != layout.MEDIA or not root.is_dir():
        return []
    for t in map(layout.Take, sorted(root.iterdir())):
        its = (t.video, t.mp3, t.answer_key, t.youtube)
        if file.name.casefold() in {f.name.casefold() for f in its}:
            return [t.folder]
    return []


def _is_recording(folder: Path) -> bool:
    if folder == layout.Take(folder.parent).details:
        return False  # its timeline.json makes it look like a recording from the first versions
    return layout.is_legacy_take(folder) or layout.Take(folder).timeline.is_file()


def _is_job(folder: Path) -> bool:
    """Surely a job's folder, so its contents may be moved around (``_tidy``)."""
    return folder.is_dir() and ((folder / layout.JOB_FILE).is_file()
                                or folder.parent == layout.jobs_dir())  # fmt: skip


def _in_todays_layout(folder: Path) -> Path:
    """Where the recording is after its job's folder, or it alone, gets today's layout."""
    job = folder.parent.parent if folder.parent.name == layout.RECORDINGS else folder.parent
    if _is_job(job):
        _tidy(job)
        moved = layout.recording_dir(job, folder.name)
        return moved if moved.is_dir() else folder
    if layout.is_legacy_take(folder):
        layout.migrate_take(folder)
    return folder


def _tidy(job: Path) -> None:
    """A job from an earlier version: today's layout, unless a run is using the folder (as the
    app does for every job when it starts, ``service.scripts.tidy_jobs``)."""
    from steno_dictation.service.jobservice import LOCK_NAME
    from steno_dictation.service.locks import FileLock, LockBusy

    if not _is_job(job):
        return
    lock = FileLock(job / LOCK_NAME)
    try:
        lock.acquire("tidying folders", wait_s=0)
    except (LockBusy, OSError):
        return
    try:
        with contextlib.suppress(OSError):  # a file open elsewhere: another time
            layout.migrate_job(job)
    finally:
        lock.release()


def _title(files: layout.Take) -> str:
    """What people call a recording: the name of its files in media/, else its folder's."""
    return files.media_name or files.name


# --- several recordings, one run at a time ---------------------------------------------------
def _named(args: list[str]) -> tuple[list[Path], int]:
    """(the recordings ``args`` mean, how many of ``args`` mean none). Those say why, and the
    command goes on with the rest."""
    found: dict[Path, Path] = {}
    wrong = 0
    for arg in args:
        try:
            for folder in recordings([arg]):
                found.setdefault(folder.resolve(), folder)
        except UserError as e:
            refuse(e, sys.stdout)
            wrong += 1
    return list(found.values()), wrong


def _each(folders: list[Path], wrong: int, step) -> int:
    """``step(folder)`` for every recording. One that fails says why, and the rest go on. The
    exit code: 1 if any couldn't be done, else 2 if any didn't pass its check, else 0."""
    codes = [plain_failure(step)(f) for f in folders]
    if len(folders) > 1:
        _say_undone([f for f, code in zip(folders, codes, strict=True) if code == 1])
    return 1 if wrong or 1 in codes else max(codes, default=0)


def _say_undone(folders: list[Path]) -> None:
    """Which of several recordings the failures above were about: not every message says."""
    for f in folders:
        refuse(f"Not done: ‘{_title(layout.Take(f))}’", sys.stdout)


@contextlib.contextmanager
def _run_locks(folders: list[Path], what: str):
    """What a run holds while it works: this computer's run lock (one model at a time on the
    graphics card), and the lock of each folder it writes in: the job's, or for a recording
    outside a job its own."""
    from steno_dictation.service.jobservice import LOCK_NAME, RunBusy, RunLocks
    from steno_dictation.service.locks import FileLock, LockBusy

    homes = list(dict.fromkeys(
        f.parent.parent if f.parent.name == layout.RECORDINGS else f for f in folders
    ))  # fmt: skip
    held = []
    try:
        try:
            first = RunLocks(homes[0])
            first.acquire(what)
            held.append(first)
            for home in homes[1:]:
                lock = FileLock(home / LOCK_NAME)
                lock.acquire(what)
                held.append(lock)
        except (RunBusy, LockBusy) as e:
            raise UserError(str(e)) from None
        yield
    finally:
        for lock in reversed(held):
            lock.release()


# --- recording a script ----------------------------------------------------------------------
@plain_failure
def cmd_take(args) -> int:
    if args.pictures and not args.video:
        refuse("--pictures are for the video: add --video")
        return 2
    if runpod_only():
        refuse("This copy was set up to make recordings on a rented GPU only, and steno take makes "
               f"them on this computer. Use: steno make --script \"{args.script}\" "
               f"--wpm {args.wpm:g}")  # fmt: skip
        return 1
    check_limits(args, "wpm", "noise_dbfs")
    import json

    from steno_dictation.bench.passages import passage_path
    from steno_dictation.jobs import cast_voices, read_script
    from steno_dictation.pipeline.cast import gender_problems
    from steno_dictation.pipeline.script import parse_script

    script_path = Path(args.script)
    if not script_path.exists():  # allow built-in passage names
        script_path = passage_path(args.script)
    if not script_path.is_file():
        refuse(f"no script file or built-in passage named {args.script}")
        return 1
    text = read_script(script_path)
    script = parse_script(text)
    overrides = voice_choices(args.voice or [])
    meta = layout.script_meta(script_path)  # a generated script's cast (names, genders)
    cast = json.loads(meta.read_text(encoding="utf-8")).get("cast") if meta.exists() else None
    voices = cast_voices(script, args.engine, overrides, cast)  # by role and gender
    mismatched = gender_problems(script, voices, args.engine, cast)
    if mismatched:
        refuse("voices don't match the people they play: " + "; ".join(mismatched))
        return 2
    with _run_locks([_take_folder(args)], "steno take"):
        return _record(args, script_path, text, script, voices)


def _take_folder(args) -> Path:
    if args.out:
        return Path(args.out)
    script = Path(args.script)  # the app's own are all called script.txt: go by their folder
    name = script.parent.name if script.name == layout.SCRIPT else ""
    return layout.OUTPUT_DIR / "takes" / f"{name or script.stem}_{args.wpm:g}"


def _record(args, script_path: Path, text: str, script, voices: dict) -> int:
    from steno_dictation.errors import explain
    from steno_dictation.jobs import _render_intro
    from steno_dictation.pipeline.export import (
        export_take,
        fingerprint,
        read_render,
        write_render,
    )
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.validate import asr_validate, speech_only_wpm, timeline_windows
    from steno_dictation.tts import get_provider
    from steno_dictation.wordcount import CountMethod

    tts = get_provider(args.engine, seed=args.seed)
    cfg = PacingConfig(
        target_wpm=args.wpm,
        method=CountMethod(args.method),
        tolerance=args.tolerance,
        count_designations=args.count_designations,
        noise_dbfs=args.noise_dbfs,
        seed=args.seed,
    )
    files = layout.Take(_take_folder(args))
    say(f"engine: {tts.name} | voices: " + ", ".join(f"{s}={v}" for s, v in voices.items()))
    try:
        take = pace_take(script, voices, cfg, tts=tts, log=say)
        files.render.unlink(missing_ok=True)  # until the new files are all written
        _keep_script(files, script_path, text)
        intro = None
        if args.introductions:
            intro = _render_intro(script, files.folder, voices, tts, cfg, take, say)
    finally:
        if hasattr(tts, "unload"):
            tts.unload()  # free the GPU before ASR validation (models run sequentially)
    timeline = timeline_windows(take)
    speech_wpm = speech_only_wpm(take)
    # saved before it's listened to, as in a run: a check that can't run doesn't cost it
    report = export_take(take, files.folder, timeline, speech_wpm, None, mp3=not args.no_mp3,
                         intro=intro)  # fmt: skip
    fp = fingerprint(text, voices, args.engine, cfg, args.introductions)
    write_render(files, take, fp, text, 0 if intro is None else len(intro), checked=False)
    asr, unheard = None, False
    if not args.no_asr:
        try:
            asr = asr_validate(take, args.asr_model)
        except Exception as e:  # noqa: BLE001 - said below, and the recording is kept
            log.error("details", exc_info=e)
            refuse(f"The speech check couldn't run. {explain(e).message} The recording is saved; "
                   f'to check it: steno check "{files.folder}"', sys.stdout)  # fmt: skip
            unheard = True
        else:
            _save_check(files, read_render(files), take, intro, timeline, asr)
    say(f"nominal {take.nominal_wpm:.1f} WPM | timeline windows {timeline.summary()}")
    if asr:
        say(f"asr windows {asr.windows.summary()} | WER {asr.wer:.1%}")
    say(f"report: {report}")
    if args.video and not _take_video(args, files) or unheard:
        return 1
    passed = timeline.passed and (asr is None or asr.windows.passed)
    return 0 if passed else 2


def _keep_script(files: layout.Take, script_path: Path, text: str) -> None:
    """The text recorded, and what's known about it (its caption and cast), in the recording's
    folder, as a run keeps them for a script file: introductions, videos, and later checks
    read them there. A different script.txt already there goes to earlier-scripts/."""
    from steno_dictation.jobs import Job, Variant, _copy_script

    in_job = files.media_folder is not None
    home = files.folder.parent.parent if in_job else files.folder
    _copy_script(Job(), Variant(script=str(script_path)), home, files, text)


def _take_video(args, files: layout.Take) -> bool:
    """Its MP4, made as a run makes it: pictures that can't be drawn cost a title card, and a
    video that can't be made doesn't cost the recording."""
    from steno_dictation.jobs import Job, LLMSettings, _make_videos

    def warn(kind: str, **data) -> None:
        if kind == "warning":
            say(f"warning: {data['text']}")

    writer = LLMSettings(args.llm_provider, args.llm_model, args.llm_url, args.think)
    job = Job(name=files.name, llm=writer, seed=args.seed, illustrate=args.pictures)
    for _, why in _make_videos(job, [files.folder], say, warn):
        refuse(f"The video couldn't be made. {why} The recording is saved: `steno video` tries "
               "its video again.", sys.stdout)  # fmt: skip
        return False
    return True


# --- checking a recording --------------------------------------------------------------------
@plain_failure
def cmd_check(args) -> int:
    folders, wrong = _named(args.recordings)
    if not folders:
        return 1
    if args.timing_only:
        return _each(folders, wrong, _check_timing)
    if runpod_only():
        refuse("This copy was set up to make recordings on a rented GPU only, so it can't listen "
               "to them here. steno check --timing-only checks their own timing. To add the rest: "
               "steno setup install graphics-card")  # fmt: skip
        return 1
    with _run_locks(folders, "steno check"):
        return _each(folders, wrong, lambda f: _check(f, args.asr_model))


def _pace(windows) -> str:
    s = windows.summary()
    return (f"{'on pace' if s['passed'] else 'off pace'}: every 30 seconds runs at "
            f"{s['min_wpm']:.0f} to {s['max_wpm']:.0f} WPM ({windows.target:g} asked "
            "for)")  # fmt: skip


def _check_timing(folder: Path) -> int:
    """The pacer's own timing, which is saved with the recording: nothing to listen to, and
    nothing new to save."""
    from steno_dictation.pipeline.validate import timeline_windows

    files = layout.Take(folder)
    take, _, _ = _saved_take(files)
    windows = timeline_windows(take)
    say(f"‘{_title(files)}’, by its own timing, {_pace(windows)}")
    return 0 if windows.passed else 2


def _check(folder: Path, model: str) -> int:
    from steno_dictation.pipeline.validate import asr_validate, gap_warning, timeline_windows

    files = layout.Take(folder)
    name = _title(files)
    take, intro, state = _saved_take(files)
    timeline = timeline_windows(take)
    say(f"‘{name}’: listening to it")
    asr = asr_validate(take, model)
    _save_check(files, state, take, intro, timeline, asr)
    say(f"  by its own timing, {_pace(timeline)}")
    say(f"  by the speech check, {_pace(asr.windows)}")
    heard = "none" if asr.wer != asr.wer else f"{max(0.0, 1 - asr.wer):.1%}"  # NaN: no words
    say(f"  words heard right: {heard}")
    if asr.gaps:
        intro_s = 0.0 if intro is None else len(intro) / take.sample_rate
        say(f"  warning: {gap_warning(name, asr.gaps, intro_s)}")
    say(f"  report: {files.report}")
    return 0 if timeline.passed and asr.windows.passed else 2


def _saved_take(files: layout.Take):
    """(the recording back in memory, its introductions, its render state)."""
    from steno_dictation.pipeline.export import load_take, read_render

    name, state = _title(files), read_render(files)
    missing = (f"‘{name}’ can't be checked: what a check needs wasn't saved with it (an earlier "
               "version of the app made it, or making it was stopped partway). Make the "
               "recording again to check it.")  # fmt: skip
    if not state or not files.wav.is_file():
        raise UserError(missing)
    text = _recorded_text(files, state)
    try:
        take, intro = load_take(files, text)
    except (KeyError, TypeError, ValueError) as e:  # settings from another version
        raise UserError(missing) from e
    return take, intro, state


def _recorded_text(files: layout.Take, state: dict) -> str:
    """The text that was recorded: script.txt unless it was edited, or moved to
    earlier-scripts/, since; then the answer key, which is made from the same text."""
    from steno_dictation.jobs import read_script
    from steno_dictation.pipeline.export import text_hash

    if files.script.is_file():
        text = read_script(files.script)
        if text_hash(text) == state.get("text"):
            return text
    if files.answer_key.is_file():
        return read_script(files.answer_key)
    raise UserError(f"‘{_title(files)}’ can't be checked: its script has changed since it was "
                    "recorded, and its answer key is gone, so there's nothing to compare it "
                    "with. Make the recording again.")  # fmt: skip


def _save_check(files: layout.Take, state: dict, take, intro, timeline, asr) -> None:
    """The check in the recording's report and details, as a run saves it. A run exports the
    whole recording again; that names its media files afresh, and a name that comes out
    different now (another recording had it then, say) would cost the MP3 and the video. So
    the export goes to a scratch folder, and only what a check changes comes back."""
    import json
    import tempfile

    from steno_dictation.fileio import atomic_path, atomic_write_text
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.validate import speech_only_wpm
    from steno_dictation.youtube import video_text, write_video_text

    topic = _own_script_name(files)
    # its YouTube text quotes the check; one that was edited by hand stays as it is
    as_made = (not files.youtube.is_file()
               or files.youtube.read_text(encoding="utf-8", errors="replace")
               == video_text(files, topic).file_text())  # fmt: skip
    with tempfile.TemporaryDirectory() as tmp:
        new = layout.Take(Path(tmp) / files.name)
        export_take(take, new.folder, timeline, speech_only_wpm(take), asr, mp3=False,
                    intro=intro)  # fmt: skip
        for src, dest in ((new.windows, files.windows), (new.result, files.result),
                          (new.report, files.report)):  # fmt: skip
            with atomic_path(dest) as part:
                shutil.copyfile(src, part)
    if as_made:
        write_video_text(files, topic)
    atomic_write_text(files.render, json.dumps({**state, "checked": True}, indent=1))


def _own_script_name(files: layout.Take) -> str:
    """The name of the script file a job's recording was made from: its topic in the YouTube
    text, since a script of one's own has none saved with it (``run_job`` does the same). ""
    for the app's own scripts, and outside a job."""
    import yaml

    from steno_dictation.jobs import JobError, load_job

    if files.media_folder is None:
        return ""
    try:
        job = load_job(files.media_folder.parent / layout.JOB_FILE)
    except (JobError, OSError, ValueError, yaml.YAMLError):
        return ""
    return next((Path(v.script).stem for v in job.variants
                 if v.script and v.label().casefold() == files.name.casefold()), "")  # fmt: skip


# --- pictures and videos ---------------------------------------------------------------------
@plain_failure
def cmd_pictures(args) -> int:
    import random

    from steno_dictation import illustrate
    from steno_dictation.imagegen import availability, memory_problem

    folders, wrong = _named(args.recordings)
    todo = []
    for f in folders:
        try:
            if _needs_pictures(f, args):
                todo.append(f)
        except UserError as e:
            refuse(e, sys.stdout)
            wrong += 1
    if not todo:
        return 1 if wrong else 0
    if not args.describe_only:
        ready, why = availability()
        if problem := memory_problem() if ready else why:
            raise UserError(f"The pictures can't be drawn: {problem}.")
    # the same descriptions with the same seed would only draw the same pictures again
    seed = args.seed if args.seed is not None else random.randrange(1, 10**6) if args.redo else 0
    if args.redo:
        say(f"seed: {seed}")
    finished = illustrate._current if args.describe_only else illustrate._done
    with (
        _run_locks(todo, "steno pictures"),
        _replacing(todo if args.redo else [], finished, not args.describe_only),
    ):
        _describe(todo, args, seed)
        if not args.describe_only:
            _draw(todo, seed)
        done = [f for f in todo if finished(f)]
    _say_undone([f for f in todo if f not in done])
    for files in map(layout.Take, done):
        n = len(layout.read_json(files.illustrations)["scenes"])
        if args.describe_only:
            say(f"‘{_title(files)}’: {n} picture description(s) in {files.illustrations}")
        else:
            say(f"‘{_title(files)}’: {n} picture(s) in {files.pictures}")
    if done and args.describe_only:
        say('Change any "prompt" in there if you like, then run steno pictures again, without '
            "--describe-only, to draw them.")  # fmt: skip
    elif done:
        say("Next: steno video puts them in the video.")
    return 1 if wrong or len(done) < len(todo) else 0


def _needs_pictures(folder: Path, args) -> bool:
    """Whether there's something to describe or draw; says so if there isn't."""
    from steno_dictation import illustrate

    files = layout.Take(folder)
    if files.illustrations.is_file() and not (args.redo and args.describe_only):
        _check_descriptions(files)
    if args.redo:
        return True
    if illustrate._done(folder):
        say(f"‘{_title(files)}’ already has its pictures (--redo draws new ones)")
        return False
    if args.describe_only and illustrate._current(folder):
        say(f"‘{_title(files)}’ already has its descriptions, in {files.illustrations} "
            "(--redo writes new ones)")  # fmt: skip
        return False
    return True


def _check_descriptions(files: layout.Take) -> None:
    """Descriptions someone changed by hand must still be whole: ones that can't be read count
    as none, so new ones would be written over the changes."""
    import json

    where = ""
    try:
        scenes = json.loads(files.illustrations.read_text(encoding="utf-8"))["scenes"]
        whole = all(str(s["prompt"]).strip() and s["image"] for s in scenes)
    except (ValueError, KeyError, TypeError) as e:
        whole = False
        if isinstance(e, json.JSONDecodeError):
            where = f" (line {e.lineno})"
    if not whole:
        raise UserError(f"The picture descriptions in {files.illustrations} can't be read{where}. "
                        "Correct the file, or have new ones written with --redo "
                        "--describe-only.")  # fmt: skip


def _describe(folders: list[Path], args, seed: int) -> None:
    """The writer describes the scenes of the recordings that have no descriptions (or ones for
    another text), then leaves the graphics card."""
    from steno_dictation import illustrate
    from steno_dictation.llm import get_llm

    todo = [f for f in folders if illustrate._current(f) is None]
    if not todo:
        return
    llm = get_llm(args.llm_provider, args.llm_model, args.llm_url,
                  **({"think": args.think} if args.llm_provider == "ollama" else {}))  # fmt: skip
    if not llm.local:
        say(f"note: the script's text is sent to {llm.name} ({llm.model}) to describe the pictures")

    def one(folder: Path) -> int:
        illustrate.describe_scenes([folder], llm, seed, say)
        return 0

    try:
        for f in todo:
            plain_failure(one)(f)
    finally:
        llm.unload()


def _draw(folders: list[Path], seed: int) -> None:
    from steno_dictation import illustrate
    from steno_dictation.imagegen import ImageGenerator

    left = [f for f in folders if illustrate._current(f)]
    if not left:
        return
    images = ImageGenerator()

    def draw(todo: list[Path]) -> int:
        illustrate.draw_scenes(todo, images, seed, say)
        return 0

    try:  # all in one go: the text encoder loads once. A failure costs the one being drawn
        while left and plain_failure(draw)(left):
            failed = next((f for f in left if not illustrate._done(f)), left[-1])
            left = left[left.index(failed) + 1 :]
    finally:
        images.unload()


@contextlib.contextmanager
def _replacing(folders: list[Path], finished, keep_descriptions: bool):
    """--redo: the recordings' pictures out of the way, and back where they were unless
    ``finished(folder)`` says the new ones are all there."""
    aside: dict[Path, Path] = {}
    try:
        for f in folders:
            files, old = layout.Take(f), f / "pictures-old"
            if not files.pictures.is_dir():
                continue
            shutil.rmtree(old, ignore_errors=True)
            files.pictures.replace(old)
            aside[f] = old
            plan = old / files.illustrations.name
            if keep_descriptions and plan.is_file():
                files.pictures.mkdir()
                shutil.copy2(plan, files.illustrations)
        yield
    finally:
        for f, old in aside.items():
            if finished(f):
                shutil.rmtree(old, ignore_errors=True)
            else:
                shutil.rmtree(layout.Take(f).pictures, ignore_errors=True)
                old.replace(layout.Take(f).pictures)


def _file_named(out: Path, usual: str) -> Path:
    """The file --out means: in a folder, the usual name; without its extension, with it."""
    kind = Path(usual).suffix
    if out.is_dir():
        return out / usual
    return out if out.suffix.lower() == kind else out.with_name(out.name + kind)


@plain_failure
def cmd_video(args) -> int:
    from steno_dictation.video import make_video

    ai = {"yes": True, "no": False, "auto": None}[args.ai_note]
    plain = {"scenes": []} if args.no_pictures else {}
    folders, wrong = _named(args.takes)
    out = None
    if args.out and len(folders) == 1:
        out = _file_named(Path(args.out), layout.Take(folders[0]).video.name)
    if args.out and len(folders) > 1:
        say("(--out is for one recording: each of these videos goes with its own recording.)")

    def video(folder: Path) -> int:
        make_video(folder, out, args.title, ai, **plain)
        return 0

    return _each(folders, wrong, video)


# --- the MP3 and the YouTube text ------------------------------------------------------------
def _bitrate(text: str) -> str:
    m = re.fullmatch(r"(\d+)k?", text.strip().lower())
    if not m or not 32 <= int(m[1]) <= 320:
        raise argparse.ArgumentTypeError(f"'{text}' won't do: 32k to 320k, e.g. 96k")
    return f"{m[1]}k"


@plain_failure
def cmd_mp3(args) -> int:
    from steno_dictation.pipeline.export import write_mp3

    folders, wrong = _named(args.recordings)
    if args.out and len(folders) > 1:
        refuse("--out is for one recording; without it, each MP3 goes in its job's media folder")
        return 2

    def mp3(folder: Path) -> int:
        files = layout.Take(folder)
        if not files.wav.is_file():
            raise UserError(f"‘{_title(files)}’ has no WAV file ({files.wav.name}) in its "
                            "folder, so there's nothing to make the MP3 from.")  # fmt: skip
        out = _file_named(Path(args.out), files.mp3.name) if args.out else files.mp3
        write_mp3(files.wav, out, args.bitrate)
        say(f"mp3: {out}")
        return 0

    return _each(folders, wrong, mp3)


@plain_failure
def cmd_youtube(args) -> int:
    from steno_dictation.youtube import video_text, write_video_text

    texts = []

    def youtube(folder: Path) -> int:
        files = layout.Take(folder)
        topic = _own_script_name(files)
        text = (write_video_text if args.save else video_text)(files, topic)
        texts.append({"recording": _title(files), "folder": folder, "title": text.title,
                      "description": text.description, "tags": text.tags,
                      "saved": files.youtube if args.save else None})  # fmt: skip
        if len(folders) > 1:
            print(f"== {_title(files)}")
        print(text.file_text())  # not `say`: the caption is the script's, not for the log
        if args.save:
            print(f"saved: {files.youtube}")
        return 0

    # with --json, the texts and any problem go to the terminal's error stream, not into it
    with contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext():
        folders, wrong = _named(args.recordings)
        code = _each(folders, wrong, youtube)
    if args.json:
        print_json(texts)
    return code


def _add_recordings(p, name: str = "recordings") -> None:
    p.add_argument(name, nargs="+", metavar="recording",
                   help="a recording's folder (outputs/jobs/<job>/recordings/<name>, or one made "
                   "by steno take), its .mp3 or .mp4, or a job's folder or name (all of its "
                   "recordings)")  # fmt: skip


def add(sub) -> None:
    t = sub.add_parser("take", help="render a script to a paced dictation take")
    t.add_argument("script", help="script file (Q./A./THE COURT: lines) or built-in passage name")
    t.add_argument("--wpm", type=float, required=True, help="target words per minute")
    t.add_argument("--method", choices=["syllabic", "actual"], default="syllabic")
    t.add_argument("--tolerance", type=float, default=0.12, help="window tolerance (0.12 = 12%%)")
    t.add_argument("--engine", choices=ENGINES, default=DEFAULT_ENGINE, help="TTS engine")
    t.add_argument(
        "--voice",
        nargs="+",
        action="extend",
        help="speaker=voice overrides, e.g. A=irish_f (an attorney goes by the name in the script)",
    )
    t.add_argument("--count-designations", action="store_true", help="count Q/A etc. as words")
    t.add_argument("--noise-dbfs", type=float, help="add light pink noise at this RMS level")
    t.add_argument("--seed", type=int, default=0, help="random seed for pause jitter")
    t.add_argument("--asr-model", default="base.en")
    t.add_argument("--no-asr", action="store_true", help="skip ASR validation")
    t.add_argument("--no-mp3", action="store_true")
    t.add_argument("--introductions", action="store_true",
                   help="each speaker says who they are first (not timed, not in the answer "
                   "key)")  # fmt: skip
    t.add_argument("--video", action="store_true", help="also make its MP4, with a title card")
    t.add_argument("--pictures", action="store_true",
                   help="with --video: AI pictures instead of the title card, if this computer "
                   "can draw them (the --llm options pick what describes them)")  # fmt: skip
    t.add_argument("--out", help="output directory (default outputs/takes/<script>_<wpm>)")
    add_llm_args(t)
    t.set_defaults(func=cmd_take)

    ch = sub.add_parser(
        "check",
        help="listen to finished recordings again: their pace, and whether words were skipped",
        description="Runs the speech check on finished recordings and saves it in their "
        "reports; the recordings themselves aren't changed. Exit code 2: a recording is off "
        "pace.",
    )
    _add_recordings(ch)
    ch.add_argument("--asr-model", default="base.en",
                    help="the speech recognition (faster-whisper) model that listens")  # fmt: skip
    ch.add_argument("--timing-only", action="store_true",
                    help="only the timing saved with the recording, without listening to it "
                    "(quick; saves nothing)")  # fmt: skip
    ch.set_defaults(func=cmd_check)

    pc = sub.add_parser(
        "pictures",
        help="draw AI pictures for finished recordings' videos",
        description="The script writer describes a picture for about every 45 seconds, then the "
        "picture engine draws them. Then make the video with steno video.",
    )
    _add_recordings(pc)
    pc.add_argument("--describe-only", action="store_true",
                    help="write the descriptions and stop, so you can change them before they "
                    "are drawn")  # fmt: skip
    pc.add_argument("--redo", action="store_true",
                    help="replace the pictures with new ones, from the same descriptions (with "
                    "--describe-only: replace the descriptions too)")  # fmt: skip
    pc.add_argument("--seed", type=int,
                    help="a number that makes the pictures repeatable (default 0; with --redo, "
                    "a new one)")  # fmt: skip
    add_llm_args(pc)
    pc.set_defaults(func=cmd_pictures)

    vd = sub.add_parser(
        "video", help="make a recording's MP4: pictures or a title card, progress bar, timer"
    )
    _add_recordings(vd, "takes")
    vd.add_argument(
        "--out",
        help="output file (one recording only; default: next to its MP3, in the job's media "
        "folder)",
    )
    vd.add_argument("--title", help="title on the card (default: the script's caption)")
    vd.add_argument(
        "--ai-note",
        choices=["auto", "yes", "no"],
        default="auto",
        help="show the 'AI-written, facts not checked' note (auto: if generated)",
    )
    vd.add_argument("--no-pictures", action="store_true",
                    help="a title card, even if the recording has pictures")  # fmt: skip
    vd.set_defaults(func=cmd_video)

    m = sub.add_parser("mp3", help="make recordings' MP3s from their WAV files")
    _add_recordings(m)
    m.add_argument("--bitrate", type=_bitrate, default="128k",
                   help="128k (default) is plenty for speech, and 160k is the most the "
                   "voices' sound can use")  # fmt: skip
    m.add_argument("--out", help="output file or folder (one recording only; default: next to "
                   "its answer key, in the job's media folder)")  # fmt: skip
    m.set_defaults(func=cmd_mp3)

    y = sub.add_parser("youtube", help="a title, description, and tags for a recording's video")
    _add_recordings(y)
    y.add_argument("--save", action="store_true",
                   help="also write them to its youtube.txt, next to the video")  # fmt: skip
    y.add_argument("--json", action="store_true", help="as a JSON list, for scripts")
    y.set_defaults(func=cmd_youtube)
