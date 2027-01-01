"""Command-line entry point: ``steno <command>``."""

import argparse
import logging
import sys
import time
from pathlib import Path

from steno_dictation import __version__
from steno_dictation._paths import OUTPUT_DIR
from steno_dictation.commands import library, pipeline, practice, setup, steps
from steno_dictation.commands.common import add_llm_args as _add_llm_args
from steno_dictation.commands.common import check_limits as _check_limits
from steno_dictation.commands.common import csv as _csv
from steno_dictation.commands.common import plain_failure as _plain_failure
from steno_dictation.commands.common import say as _say  # noqa: F401 - what tests call it
from steno_dictation.tts import DEFAULT_ENGINE, ENGINES

DEFAULT_VOICES = "af_heart,am_michael,bf_emma,bm_george"
DEFAULT_SPEEDS = "0.8,1.0,1.2,1.4"
# their logs start with the hardware
GPU_COMMANDS = {"bench", "take", "calibrate", "batch", "make", "check", "pictures"}
GROUPS = """\
the whole thing in one command:
  make       from a topic (or your own script) to finished recordings, by options
  batch      the same from a job file
one step at a time:
  generate   write a script          take       record a script at a speed
  check      check a recording       pictures   draw a recording's pictures
  video      make its MP4            mp3        make its MP3
  youtube    its title and description
practice:
  grade      grade a transcript      progress   graded transcripts
what's there, and what can be set:
  list       jobs, scripts, recordings          ideas      ready-made topics
  settings   every job setting       voices     the voice library
  setup      what's installed, and installing it

steno <command> --help lists a command's options."""

log = logging.getLogger("steno.cli")


def cmd_bench(args) -> int:
    from steno_dictation.bench.passages import available_passages
    from steno_dictation.bench.report import write_report
    from steno_dictation.bench.runner import BenchConfig, run_bench

    passages = _csv(args.passages)
    if passages == ["all"]:
        passages = available_passages()
    cfg = BenchConfig(
        voices=_csv(args.voices),
        speeds=[float(s) for s in _csv(args.speeds)],
        passages=passages,
        out_dir=Path(args.out),
        asr_model=None if args.no_asr else args.asr_model,
        min_silence_ms=args.min_silence_ms,
    )
    result = run_bench(cfg)
    print(f"report: {write_report(result)}")
    return 0


@_plain_failure
def cmd_count(args) -> int:
    from steno_dictation.errors import UserError
    from steno_dictation.jobs import read_script
    from steno_dictation.wordcount import count_words

    if args.text is None and not Path(args.file).is_file():
        raise UserError(f"There's no file {args.file}. To count words typed here: --text "
                        '"..."')  # fmt: skip
    text = args.text if args.text is not None else read_script(Path(args.file))
    wc = count_words(text)
    print(f"actual words:   {wc.actual_words}")
    print(f"syllables:      {wc.syllables}")
    print(f"syllabic words: {wc.syllabic_words:.1f}  (syllables / 1.4, NCRA)")
    return 0


def cmd_voices(args) -> int:
    if args.engine == "kokoro":
        from steno_dictation.tts.kokoro import KokoroProvider

        for v in KokoroProvider().voices():
            print(f"{v.id:12} {v.language}  {v.gender}")
        return 0
    from steno_dictation.voicelib import library

    for v in library().values():
        wpm = v.natural_wpm.get(args.engine)
        pace = f"{wpm:4.0f} WPM" if wpm else "  uncal."
        flag = "" if v.reviewed else "  (not yet reviewed)"
        print(f"{v.id:13} {v.gender:6}  {pace}  {v.role:8}  {v.accent}{flag}")
    return 0


def cmd_calibrate(args) -> int:
    from steno_dictation.bench.calibrate import calibrate, write_calibration
    from steno_dictation.tts import get_provider

    tts = get_provider(args.engine)
    try:
        cal = calibrate(
            tts,
            voices=_csv(args.voices) if args.voices else None,
            curve_voices=_csv(args.curve_voices) if args.curve_voices else [],
            lines=args.lines,
        )
    finally:
        tts.unload()
    if cal.curve:
        print("speed curve: " + ", ".join(f"{s:g}->{r:.3f}" for s, r in cal.curve.items()))
    print(f"saved natural WPM to voice.json; details: {write_calibration(cal, Path(args.out))}")
    return 0


def cmd_keys(args) -> int:
    import getpass

    from steno_dictation import credentials as cr

    if args.action == "help":
        print(cr.keys_help())
        return 0
    if args.action == "path":
        print(cr.keys_file())
        return 0
    if args.action == "init":
        path, created = cr.init_keys_file()
        print(f"{'created' if created else 'already exists'}: {path}")
        print("Prefer `steno keys set anthropic|openai`; see `steno keys help` for safe use.")
        return 0
    if args.action == "set":
        if args.provider not in cr.KEY_SPECS:
            print(f"usage: steno keys set {{{','.join(cr.KEY_SPECS)}}}")
            return 1
        spec = cr.KEY_SPECS[args.provider]
        print(f"Paste your {args.provider} API key (input is hidden). Create one at {spec.console}")
        value = getpass.getpass("key: ")
        if not value.strip():
            print("nothing entered; unchanged")
            return 1
        try:
            path = cr.store_key(args.provider, value)
        except ValueError as e:
            print(f"not saved: {e}; paste the whole key again")
            return 1
        st = cr.key_status(args.provider)
        print(f"saved {st.secret.masked() if st.secret else ''} to {path}")
        for w in st.warnings:
            print(f"  warning: {w}")
        return 0
    print(
        f"keys file: {cr.keys_file()}  ({'exists' if cr.keys_file().exists() else 'not created'})"
    )
    for provider in cr.KEY_SPECS:
        st = cr.key_status(provider)
        shown = st.secret.masked() if st.secret else "-"
        print(f"  {provider:10} {shown:16} {st.source}")
        for w in st.warnings:
            print(f"    warning: {w}")
    print("Setup and safety tips: steno keys help")
    return 0


def cmd_llm(args) -> int:
    from steno_dictation.llm import LLMUnavailable
    from steno_dictation.llm.ollama import OllamaProvider

    o = OllamaProvider(model=args.model, host=args.host)
    try:
        print(f"Ollama {o.version()} at {o.host}")
        for m in o.list_models():
            tag = "  (cloud: text leaves this computer)" if m.cloud else ""
            print(f"  {m.name:28} {m.parameters:>7} {m.quantization:8} "
                  f"{m.size_bytes / 1e9:5.1f} GB{tag}")  # fmt: skip
        print(f"would use: {o.model} (context up to {o.context_length() or '?'} tokens)")
        loaded = o.loaded()
        if loaded:
            for m in loaded:
                frac = m.get("size_vram", 0) / max(1, m.get("size", 1))
                print(f"  loaded now: {m['name']} ({frac:.0%} on GPU)")
    except LLMUnavailable as e:
        print(e)
        return 1
    free = _gpu_free_mb()
    if free is not None:
        free *= 2**20 / 1e9  # nvidia-smi counts MiB; GB here, as in the model list above
        need = next((m.size_bytes for m in o.list_models() if m.name == o.model), 0) / 1e9
        note = (
            "" if free > need * 1.1 else "  -> may spill to CPU (slower) while other GPU work runs"
        )
        print(f"GPU free: {free:.1f} GB, model needs ~{need:.1f} GB{note}")
    print("Cloud providers (anthropic, openai) need a key: steno keys")
    return 0


def _gpu_free_mb() -> float | None:
    import shutil
    import subprocess

    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout  # fmt: skip
        return float(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


@_plain_failure
def cmd_family(args) -> int:
    from steno_dictation.errors import UserError
    from steno_dictation.vocab import expand

    if not all(t.strip() for t in args.terms):
        raise UserError("Type a word or a short phrase.")
    for term in args.terms:
        fam = expand(term)
        lead = " ".join(fam.prefix)
        forms = ", ".join(f"{lead} {f}".strip() for f in fam.forms)
        note = "" if fam.in_dictionary else "  [not in dictionary: exact/regular forms only]"
        print(f"{term}: {forms}{note}")
    return 0


def cmd_gui(args) -> int:
    from steno_dictation.gui.app import main as gui_main

    return gui_main(["steno-gui", *([str(args.job)] if args.job else [])])


@_plain_failure
def cmd_source(args) -> int:
    from steno_dictation.generate.sources import SourceError, load_source

    code = 0
    for item in args.items:
        try:
            d = load_source(item)
        except SourceError as e:
            print(f"{item}: {e}")
            code = 1
            continue
        print(f"== {d.title} ({d.words} words) from {d.origin}")
        print(d.text[: args.chars] + (" ..." if len(d.text) > args.chars else ""))
    return code


def _llm_from_args(args):
    from steno_dictation.llm import get_llm

    kw = {"think": args.think} if args.llm_provider == "ollama" else {}
    return get_llm(args.llm_provider, args.llm_model, args.llm_url, **kw)


def _script_file(args) -> Path:
    """Where the script goes: the file named, or a new one (in the folder named, or in
    outputs/scripts), so another idea's script, maybe changed by hand, is never replaced unasked."""
    folder = Path(args.out) if args.out else OUTPUT_DIR / "scripts"
    if args.out and not folder.is_dir():
        return folder
    name, n = f"{args.category}_{args.seed}", 1
    while (path := folder / f"{name}{f'-{n}' if n > 1 else ''}.txt").exists():
        n += 1
    return path


def _check_can_save(out: Path) -> None:
    """Found out before the writing, which takes minutes and may cost money."""
    import json
    import uuid

    from steno_dictation.errors import UserError

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        probe = out.with_name(f".{out.stem}.{uuid.uuid4().hex[:8]}.tmp")
        probe.write_bytes(b"")
        probe.unlink()
        for f in (out, out.with_suffix(".json"), out.with_suffix(".llm.json")):
            if f.exists():
                f.replace(f)  # refused while another program has it open...
                f.open("r+b").close()  # ...or if it's read-only
    except OSError as e:
        log.warning("can't write %s", out, exc_info=e)
        raise UserError(f"--out: {out} can't be written. Another program may have it open, or it "
                        "may be read-only or not a name Windows allows. Close that program or give "
                        "another name. Nothing was written.") from e  # fmt: skip
    about = out.with_suffix(".json")  # the script's cast goes here
    if about.is_file() and not out.exists():
        try:
            ours = "cast" in json.loads(about.read_text(encoding="utf-8-sig"))
        except (ValueError, TypeError):
            ours = False
        if not ours:
            raise UserError(f"--out: {about} is another file, and the script's details would "
                            "replace it. Give another name.")  # fmt: skip


@_plain_failure
def cmd_generate(args) -> int:
    from steno_dictation.errors import UserError
    from steno_dictation.generate import ScriptGenerator, ScriptRequest
    from steno_dictation.vocab import KeywordRule
    from steno_dictation.vocab.check import USES, check_format, conflict_message, conflicts
    from steno_dictation.wordcount import CountMethod

    _check_limits(args, "minutes", "wpm", "temperature")
    include, exclude = _csv(args.include or []), _csv(args.exclude or [])
    for option, terms in (("--include", include), ("--exclude", exclude)):
        for t in terms:
            if problem := check_format(t):
                raise UserError(f"{option}: '{t}': {problem}")
    rules = tuple(KeywordRule(t, USES) for t in include) + tuple(
        KeywordRule(t, exclude=True) for t in exclude
    )
    if include and exclude:
        pairs = conflicts(include, exclude)
        if pairs:
            print(conflict_message(pairs))
            return 1
    from steno_dictation.generate.sources import SourceError, load_source

    if not args.idea and not args.source:
        print("give --idea, --source, or both")
        return 1
    try:
        docs = tuple(load_source(s) for s in args.source or [])
    except SourceError as e:
        print(f"source problem: {e}")
        return 1
    for d in docs:
        print(f"source: {d.title!r} ({d.words} words) from {d.origin}")
    req = ScriptRequest(args.idea or "", args.category, args.minutes * args.wpm,
                        CountMethod(args.method), args.speakers, rules, args.guidance or "",
                        args.seed, docs, args.source_mode, args.keep_names,
                        temperature=args.temperature)  # fmt: skip
    llm = _llm_from_args(args)
    out = _script_file(args)
    _check_can_save(out)
    if docs and not llm.local:
        print(f"note: the source text is sent to {llm.name} ({llm.model}) to write the script")
    try:
        res = ScriptGenerator(llm).generate(req)
    finally:
        llm.unload()
    import json

    from steno_dictation.fileio import atomic_write_text

    # who's who, so `steno take` gives each person a voice of the right gender (script_meta)
    meta = {"caption": res.caption, "cast": res.cast, "topic": res.topic, "llm": res.llm,
            "category": args.category, "seed": args.seed, "words": round(res.words, 1)}  # fmt: skip
    try:
        atomic_write_text(out, res.text)
    except OSError as e:  # opened by another program while the script was written
        log.warning("can't write %s", out, exc_info=e)
        was, args.out = out, None
        out = _script_file(args)
        print(f"{was} can't be written now (another program may have it open), so the script is "
              "in a file of its own.")  # fmt: skip
        atomic_write_text(out, res.text)
    atomic_write_text(out.with_suffix(".json"), json.dumps(meta, indent=2))
    atomic_write_text(out.with_suffix(".llm.json"), json.dumps(res.calls, indent=1))
    print(f"{res.words:.0f} words ({args.method}); {res.keywords.summary()}")
    for n in res.notes:
        print(f"  note: {n}")
    print(f'script: {out}  (render: steno take "{out}" --wpm {args.wpm:g})')
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="steno", description="Steno dictation generator", epilog=GROUPS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )  # fmt: skip
    p.add_argument("--version", action="version", version=f"steno {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")
    for module in (pipeline, steps, practice, library, setup):
        module.add(sub)

    b = sub.add_parser("bench", help="benchmark TTS speed accuracy, WER, VRAM, latency")
    b.add_argument("--voices", nargs="+", default=DEFAULT_VOICES, help="Kokoro voice ids")
    b.add_argument("--speeds", nargs="+", default=DEFAULT_SPEEDS, help="engine speeds")
    b.add_argument("--passages", nargs="+", default="all", help="passage names, or 'all'")
    b.add_argument("--asr-model", default="base.en", help="faster-whisper model for WER")
    b.add_argument("--no-asr", action="store_true", help="skip ASR/WER")
    b.add_argument("--min-silence-ms", type=int, default=100, help="VAD pause threshold")
    b.add_argument("--out", default=str(OUTPUT_DIR / "bench"), help="output directory")
    b.set_defaults(func=cmd_bench)

    c = sub.add_parser("count", help="count words (NCRA syllabic and actual)")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("file", nargs="?", help="text file")
    g.add_argument("--text", help="inline text")
    c.set_defaults(func=cmd_count)

    v = sub.add_parser("voices", help="list available voices")
    v.add_argument("--engine", choices=ENGINES, default=DEFAULT_ENGINE)
    v.set_defaults(func=cmd_voices)

    cal = sub.add_parser("calibrate", help="measure library voices' natural pace and speed curve")
    cal.add_argument(
        "--engine", choices=[e for e in ENGINES if e != "kokoro"], default=DEFAULT_ENGINE
    )
    cal.add_argument("--voices", nargs="+", help="voice ids (default: whole library)")
    cal.add_argument("--curve-voices", nargs="+", help="also measure the speed curve on these")
    cal.add_argument("--lines", type=int, default=8, help="calibration sentences per voice")
    cal.add_argument("--out", default=str(OUTPUT_DIR / "calibration"))
    cal.set_defaults(func=cmd_calibrate)

    k = sub.add_parser("keys", help="API keys for cloud LLMs: status, set, help")
    k.add_argument("action", nargs="?", default="status",
                   choices=["status", "set", "init", "path", "help"])  # fmt: skip
    k.add_argument("provider", nargs="?", help="anthropic, openai, or runpod (for 'set')")
    k.set_defaults(func=cmd_keys)

    lm = sub.add_parser("llm", help="check Ollama: server, installed models, GPU fit")
    lm.add_argument("--model", help="model to check (default: Gemma 4 auto-pick)")
    lm.add_argument("--host", help="Ollama URL (default: OLLAMA_HOST or 127.0.0.1:11434)")
    lm.set_defaults(func=cmd_llm)

    fa = sub.add_parser("family", help="show a keyword's word family")
    fa.add_argument("terms", nargs="+", help='words or quoted phrases, e.g. "blood spatter"')
    fa.set_defaults(func=cmd_family)

    so = sub.add_parser("source", help="preview the text extracted from a URL or file")
    so.add_argument("items", nargs="+", help="URLs or files")
    so.add_argument("--chars", type=int, default=600, help="how much text to show")
    so.set_defaults(func=cmd_source)

    gu = sub.add_parser("gui", help="open the desktop app (Qt): set up, run, and stop jobs")
    gu.add_argument("job", nargs="?", type=Path, help="job file to open")
    gu.set_defaults(func=cmd_gui)

    gen = sub.add_parser("generate", help="write a script from an idea (no audio)")
    gen.add_argument("--idea", help='scenario / main idea, or with --source an instruction like'
                     ' "courtroom testimony based on this"')  # fmt: skip
    gen.add_argument(
        "--source",
        nargs="+",
        action="extend",
        help="material to draw on: URL, file (.txt .md .html .pdf .docx .rtf), or text",
    )
    gen.add_argument(
        "--source-mode",
        choices=["inspired", "reimagine"],
        default="inspired",
        help="inspired: borrow subject and facts; reimagine: retell it closely",
    )
    gen.add_argument(
        "--keep-names",
        action="store_true",
        help="keep people's names from the source (default: fictionalize)",
    )
    gen.add_argument("--category", choices=["qa", "jury_charge", "literary"], default="qa")
    gen.add_argument("--minutes", type=float, default=5.0)
    gen.add_argument("--wpm", type=float, default=225.0)
    gen.add_argument("--speakers", type=int, default=2, choices=[2, 3, 4])
    gen.add_argument("--include", nargs="+", action="extend",
                     help="words that must appear (any form), 3 times each")  # fmt: skip
    gen.add_argument("--exclude", nargs="+", action="extend",
                     help="words that must not appear (any form)")  # fmt: skip
    gen.add_argument("--guidance", help="extra content guidance")
    gen.add_argument("--method", choices=["syllabic", "actual"], default="syllabic")
    gen.add_argument("--seed", type=int, default=0)
    gen.add_argument(
        "--temperature",
        type=float,
        default=0.9,
        help="LLM writing temperature (higher = more varied; 0.6-1.2 typical)",
    )
    gen.add_argument(
        "--out",
        help="script file to write (replaced if it's there), or a folder "
        "(default outputs/scripts, under a new name each time)",
    )
    _add_llm_args(gen)
    gen.set_defaults(func=cmd_generate)

    args = p.parse_args(argv)
    return args.func(args)


def _command_for_log(argv: list[str]) -> str:
    """The command and its option names, without their values: a pasted source or an idea doesn't
    belong in a log that Report a problem collects."""
    return " ".join(argv[:1] + [a.split("=", 1)[0] for a in argv[1:] if a.startswith("--")])


RUNNING_MUTEX = "StenoDictation.Command"  # Setup waits for it, as for the window's (AppMutex)
_mutex = None


def _tell_setup() -> None:
    """Hold a named mutex, so Setup knows a command is running and doesn't replace its files. Not
    the window's own: a second start of the app would take this for the app still opening."""
    global _mutex
    if sys.platform == "win32":
        import ctypes

        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, RUNNING_MUTEX)


def entry(argv: list[str] | None = None) -> int:
    """The ``steno`` program: ``main``, with what it did kept in ``cli.log``. A command that fails
    or dies with an unexpected error leaves its traceback and hardware there, not only on a
    terminal that may be gone. ``steno gui`` keeps its own log, ``app.log``."""
    argv = sys.argv[1:] if argv is None else list(argv)
    # output sent to a file or another program is in Windows' old character set, which lacks
    # some letters (Łódź) and arrows: print a ? for those, not an error
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # None or a plain object when there's no terminal
            stream.reconfigure(errors="replace")
    from steno_dictation.launch import UNFINISHED, setup_unfinished

    if setup_unfinished():  # half-installed, or its files are being replaced right now
        print(UNFINISHED, file=sys.stderr)
        return 1
    if argv[:1] == ["gui"]:
        return main(argv)
    _tell_setup()
    from steno_dictation import applog
    from steno_dictation.awake import awake

    applog.setup("cli")
    log.info("steno %s", _command_for_log(argv))
    if argv[:1] and argv[0] in GPU_COMMANDS:
        try:
            from steno_dictation.service.system import describe_hardware

            log.info("%s", "\n".join(describe_hardware()))
        except Exception as e:  # noqa: BLE001 - a sensor hiccup must not stop the command
            log.warning("couldn't describe the hardware: %s: %s", type(e).__name__, e)
    started, outcome = time.monotonic(), "an unexpected error, or Ctrl+C"
    try:
        with awake():  # recordings and drafts can take an hour with nobody at the computer
            code = main(argv)
        outcome = f"exit code {code}"
        return code
    except SystemExit as e:  # argparse: --help, or a mistyped option
        outcome = f"exit code {e.code}"
        raise
    finally:
        log.info("finished after %.0f s: %s", time.monotonic() - started, outcome)


if __name__ == "__main__":
    sys.exit(entry())
