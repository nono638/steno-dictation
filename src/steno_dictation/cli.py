"""Command-line entry point: ``steno <command>``."""

import argparse
import functools
import logging
import sys
import time
from pathlib import Path

from steno_dictation._paths import OUTPUT_DIR
from steno_dictation.tts import DEFAULT_ENGINE, ENGINES

DEFAULT_VOICES = "af_heart,am_michael,bf_emma,bm_george"
DEFAULT_SPEEDS = "0.8,1.0,1.2,1.4"
GPU_COMMANDS = {"bench", "take", "calibrate", "batch"}  # their logs start with the hardware

log = logging.getLogger("steno.cli")


def _say(text) -> None:
    """Progress of a long command: on the terminal, and kept in ``cli.log``."""
    print(text)
    log.info("%s", text)


def _refuse(text, stream=None) -> None:
    """Why a long command stops before it starts: on the terminal, and kept in ``cli.log``."""
    print(text, file=stream or sys.stderr)
    log.warning("%s", text)


def _plain_failure(command):
    """``command``, with a failure as a plain message and exit code 1, as the app's window shows
    it; the traceback goes to ``cli.log``."""

    @functools.wraps(command)
    def run(args) -> int:
        try:
            return command(args)
        except Exception as e:  # noqa: BLE001 - every failure gets its plain message
            from steno_dictation._paths import LOG_DIR
            from steno_dictation.errors import UserError, explain
            from steno_dictation.jobs import JobError

            _refuse(explain(e).message, sys.stdout)
            if not isinstance(e, (JobError, UserError)):  # those say it all
                log.error("details", exc_info=e)
                print(f"({type(e).__name__}; details are in {LOG_DIR / 'cli.log'})")
            return 1

    return run


def _csv(values: str | list[str]) -> list[str]:
    """Accept "a,b", ["a", "b"], or ["a,b"] (PowerShell turns unquoted a,b into separate args)."""
    if isinstance(values, str):
        values = [values]
    return [x.strip() for v in values for x in v.split(",") if x.strip()]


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
def cmd_take(args) -> int:
    import json

    from steno_dictation import layout
    from steno_dictation.bench.passages import passage_path
    from steno_dictation.jobs import cast_voices, read_script
    from steno_dictation.pipeline.cast import gender_problems
    from steno_dictation.pipeline.export import export_take
    from steno_dictation.pipeline.pacing import PacingConfig, pace_take
    from steno_dictation.pipeline.script import parse_script
    from steno_dictation.pipeline.validate import asr_validate, speech_only_wpm, timeline_windows
    from steno_dictation.tts import get_provider
    from steno_dictation.wordcount import CountMethod

    script_path = Path(args.script)
    if not script_path.exists():  # allow built-in passage names
        script_path = passage_path(args.script)
    if not script_path.is_file():
        _refuse(f"no script file or built-in passage named {args.script}")
        return 1
    script = parse_script(read_script(script_path))
    overrides = dict(kv.split("=", 1) for kv in _csv(args.voice or []))
    meta = layout.script_meta(script_path)  # a generated script's cast (names, genders)
    cast = json.loads(meta.read_text(encoding="utf-8")).get("cast") if meta.exists() else None
    voices = cast_voices(script, args.engine, overrides, cast)  # by role and gender
    mismatched = gender_problems(script, voices, args.engine, cast)
    if mismatched:
        _refuse("voices don't match the people they play: " + "; ".join(mismatched))
        return 2
    tts = get_provider(args.engine, seed=args.seed)
    cfg = PacingConfig(
        target_wpm=args.wpm,
        method=CountMethod(args.method),
        tolerance=args.tolerance,
        count_designations=args.count_designations,
        noise_dbfs=args.noise_dbfs,
        seed=args.seed,
    )
    out = (
        Path(args.out)
        if args.out
        else OUTPUT_DIR / "takes" / f"{Path(args.script).stem}_{args.wpm:g}"
    )
    _say(f"engine: {tts.name} | voices: " + ", ".join(f"{s}={v}" for s, v in voices.items()))
    try:
        take = pace_take(script, voices, cfg, tts=tts, log=_say)
    finally:
        if hasattr(tts, "unload"):
            tts.unload()  # free the GPU before ASR validation (models run sequentially)
    timeline = timeline_windows(take)
    speech_wpm = speech_only_wpm(take)
    asr = None if args.no_asr else asr_validate(take, args.asr_model)
    report = export_take(take, out, timeline, speech_wpm, asr, mp3=not args.no_mp3)
    _say(f"nominal {take.nominal_wpm:.1f} WPM | timeline windows {timeline.summary()}")
    if asr:
        _say(f"asr windows {asr.windows.summary()} | WER {asr.wer:.1%}")
    _say(f"report: {report}")
    passed = timeline.passed and (asr is None or asr.windows.passed)
    return 0 if passed else 2


def cmd_count(args) -> int:
    from steno_dictation.wordcount import count_words

    text = args.text if args.text is not None else Path(args.file).read_text(encoding="utf-8-sig")
    wc = count_words(text)
    print(f"actual words:   {wc.actual_words}")
    print(f"syllables:      {wc.syllables}")
    print(f"syllabic words: {wc.syllabic_words:.1f}  (syllables / 1.4, NCRA)")
    return 0


def cmd_grade(args) -> int:
    from dataclasses import replace
    from datetime import datetime

    from steno_dictation.errors import UserError
    from steno_dictation.grading import PRESETS, analyze, history, view
    from steno_dictation.grading.files import TRANSCRIPT_TYPES, decode_text, read_transcript

    src = Path(args.key)
    if src.is_dir():
        rec = history.Recording.from_take(src)
    else:
        rec = history.Recording.from_key_file(src)
    key_file = Path(rec.key_file)
    if not key_file.is_file():
        print(f"no answer key at {key_file}", file=sys.stderr)
        return 1
    if not Path(args.transcript).is_file():
        print(f"no transcript at {args.transcript}", file=sys.stderr)
        return 1
    try:
        # an answer key can be any text file; the app's own is UTF-8, another program's may not be
        known = key_file.suffix.lower() in TRANSCRIPT_TYPES
        key = read_transcript(key_file) if known else decode_text(key_file.read_bytes())
        transcript = read_transcript(Path(args.transcript))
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
    print(view.text(g, rec.title))
    print(view.scores_text(history.preset_scores(analysis, rules.pass_percent)))
    if args.save:
        now = datetime.now()
        attempt = history.save(g, transcript, rec, view.html_page(g, rec.title, now), now,
                               analysis=analysis)  # fmt: skip
        print(f"saved: {attempt.folder}")
    return 0 if g.passed else 2


def cmd_progress(args) -> int:
    from steno_dictation.grading import history
    from steno_dictation.grading.grade import percent

    rows = history.attempts()
    if not rows:
        print("no graded attempts yet (steno grade ... --save)")
    for a in rows:
        r = a.recording
        verdict = "pass" if a.passed else "fail"
        print(f"{a.when:%Y-%m-%d %H:%M}  {percent(a.accuracy):>5}%  {verdict}  "
              f"{a.errors:3} errors  {r.speed or '?':>18}  {r.kind:12}  {r.title}")  # fmt: skip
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


def cmd_family(args) -> int:
    from steno_dictation.vocab import expand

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


def cmd_video(args) -> int:
    from steno_dictation.layout import Take, is_legacy_take, migrate_take
    from steno_dictation.video import make_video

    ai = {"yes": True, "no": False, "auto": None}[args.ai_note]
    for d in args.takes:
        take_dir = Path(d)
        if is_legacy_take(take_dir):  # made by an earlier version: today's file names first
            migrate_take(take_dir)
        if not Take(take_dir).timeline.exists():
            print(f"{take_dir}: not a recording folder (no details/timeline.json)")
            return 1
        out = Path(args.out) if args.out and len(args.takes) == 1 else None
        make_video(take_dir, out, args.title, ai)
    return 0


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


@_plain_failure
def cmd_generate(args) -> int:
    from steno_dictation.generate import ScriptGenerator, ScriptRequest
    from steno_dictation.vocab import KeywordRule
    from steno_dictation.vocab.check import USES, conflict_message, conflicts
    from steno_dictation.wordcount import CountMethod

    rules = tuple(KeywordRule(t, USES) for t in args.include or []) + tuple(
        KeywordRule(t, exclude=True) for t in args.exclude or []
    )
    if args.include and args.exclude:
        pairs = conflicts(list(args.include), list(args.exclude))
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
    if docs and not llm.local:
        print(f"note: the source text is sent to {llm.name} ({llm.model}) to write the script")
    try:
        res = ScriptGenerator(llm).generate(req)
    finally:
        llm.unload()
    out = (
        Path(args.out) if args.out else OUTPUT_DIR / "scripts" / f"{args.category}_{args.seed}.txt"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(res.text, encoding="utf-8")
    import json

    out.with_suffix(".llm.json").write_text(json.dumps(res.calls, indent=1), encoding="utf-8")
    print(f"{res.words:.0f} words ({args.method}); {res.keywords.summary()}")
    for n in res.notes:
        print(f"  note: {n}")
    print(f"script: {out}  (render: steno take {out} --wpm {args.wpm:g})")
    return 0


def _may_rent(job, yes: bool, out_dir: Path, remake: bool = False) -> bool:
    """Before ``steno batch`` rents a GPU (the GUI asks in ``runpod_card.confirm_rental``): what
    would stop it, roughly what it costs, and a yes, typed or given as --yes. A job file can come
    from someone else, so its ``compute: runpod`` is never enough by itself. ``remake``: the run
    makes recordings again even if they're there now."""
    from steno_dictation.service import rental, runpod, spend

    problems, warnings = rental.check(job, out_dir, remake)
    if problems:
        _refuse("\n".join(problems), sys.stdout)
        return False
    for w in warnings:
        print(f"warning: {w}")
    choices = spend.saved_choices()
    minutes, dollars = runpod.estimate(sum(v.length() for v in job.variants), choices)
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
        _refuse("Add --yes to rent without being asked.", sys.stdout)
        return False
    return input("Rent it? [y/N] ").strip().lower() in ("y", "yes")


@_plain_failure
def cmd_batch(args) -> int:
    import yaml

    from steno_dictation.jobs import JobError, load_job, run_job

    try:
        job = load_job(Path(args.job))
    except (JobError, OSError, yaml.YAMLError) as e:
        _refuse(f"job file problem: {e}", sys.stdout)
        return 1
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
    from steno_dictation._paths import OUTPUT_DIR

    out = Path(args.out) if args.out else OUTPUT_DIR / "jobs" / job.name
    if (job.compute == "runpod" and job.variants and not args.scripts_only
            and not _may_rent(job, args.yes, out, args.rerecord or args.regenerate)):  # fmt: skip
        return 1
    from steno_dictation.service import RunBusy
    from steno_dictation.service.jobservice import RunLocks

    locks = RunLocks(out)
    try:  # the same locks the GUI takes: one run at a time, never two in one folder
        locks.acquire(f"steno batch {job.name}")
    except RunBusy as e:
        _refuse(e, sys.stdout)
        return 1
    try:
        run_job(job, out, args.scripts_only, args.regenerate, rerecord=args.rerecord, log=_say)
    finally:
        locks.release()
    return 0


def _add_llm_args(p, default_provider: str | None = "ollama") -> None:
    from steno_dictation.llm import PROVIDERS

    p.add_argument("--llm-provider", choices=PROVIDERS, default=default_provider,
                   help="script writer: ollama (local, default), anthropic, openai")  # fmt: skip
    p.add_argument("--llm-model", help="model, e.g. gemma4:31b, claude-haiku-5-5")
    if default_provider:
        p.add_argument("--llm-url", help="Ollama host or OpenAI-compatible server URL")
        p.add_argument("--think", action="store_true", help="let thinking models reason first")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="steno", description="Steno dictation generator")
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("bench", help="benchmark TTS speed accuracy, WER, VRAM, latency")
    b.add_argument("--voices", nargs="+", default=DEFAULT_VOICES, help="Kokoro voice ids")
    b.add_argument("--speeds", nargs="+", default=DEFAULT_SPEEDS, help="engine speeds")
    b.add_argument("--passages", nargs="+", default="all", help="passage names, or 'all'")
    b.add_argument("--asr-model", default="base.en", help="faster-whisper model for WER")
    b.add_argument("--no-asr", action="store_true", help="skip ASR/WER")
    b.add_argument("--min-silence-ms", type=int, default=100, help="VAD pause threshold")
    b.add_argument("--out", default=str(OUTPUT_DIR / "bench"), help="output directory")
    b.set_defaults(func=cmd_bench)

    t = sub.add_parser("take", help="render a script to a paced dictation take")
    t.add_argument("script", help="script file (Q./A./THE COURT: lines) or built-in passage name")
    t.add_argument("--wpm", type=float, required=True, help="target words per minute")
    t.add_argument("--method", choices=["syllabic", "actual"], default="syllabic")
    t.add_argument("--tolerance", type=float, default=0.12, help="window tolerance (0.12 = 12%%)")
    t.add_argument("--engine", choices=ENGINES, default=DEFAULT_ENGINE, help="TTS engine")
    t.add_argument(
        "--voice", nargs="+", help="speaker=voice overrides, e.g. Q=prosecutor A=irish_f"
    )
    t.add_argument("--count-designations", action="store_true", help="count Q/A etc. as words")
    t.add_argument("--noise-dbfs", type=float, help="add light pink noise at this RMS level")
    t.add_argument("--seed", type=int, default=0, help="random seed for pause jitter")
    t.add_argument("--asr-model", default="base.en")
    t.add_argument("--no-asr", action="store_true", help="skip ASR validation")
    t.add_argument("--no-mp3", action="store_true")
    t.add_argument("--out", help="output directory (default outputs/takes/<script>_<wpm>)")
    t.set_defaults(func=cmd_take)

    c = sub.add_parser("count", help="count words (NCRA syllabic and actual)")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("file", nargs="?", help="text file")
    g.add_argument("--text", help="inline text")
    c.set_defaults(func=cmd_count)

    gr = sub.add_parser("grade", help="grade a transcript against a recording's answer key")
    gr.add_argument("key", help="a recording's folder (outputs/jobs/<job>/recordings/<name>) "
                    "or an answer key .txt")  # fmt: skip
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
    gr.add_argument("--pass-percent", type=float, help="passing accuracy (default 95)")
    gr.add_argument("--save", action="store_true", help="keep it in the progress history")
    gr.set_defaults(func=cmd_grade)

    pr = sub.add_parser("progress", help="list graded attempts (the progress history)")
    pr.set_defaults(func=cmd_progress)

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
    k.add_argument("provider", nargs="?", help="anthropic or openai (for 'set')")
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

    vd = sub.add_parser("video", help="make an MP4 from a take: title card, progress bar, timer")
    vd.add_argument("takes", nargs="+", help="take folder(s), e.g. outputs/takes/qa_testimony_225")
    vd.add_argument(
        "--out",
        help="output file (one take only; default: next to its MP3, in the job's media folder)",
    )
    vd.add_argument("--title", help="title on the card (default: the script's caption)")
    vd.add_argument(
        "--ai-note",
        choices=["auto", "yes", "no"],
        default="auto",
        help="show the 'AI-written, facts not checked' note (auto: if generated)",
    )
    vd.set_defaults(func=cmd_video)

    gen = sub.add_parser("generate", help="write a script from an idea (no audio)")
    gen.add_argument("--idea", help='scenario / main idea, or with --source an instruction like'
                     ' "courtroom testimony based on this"')  # fmt: skip
    gen.add_argument(
        "--source",
        nargs="+",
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
    gen.add_argument("--include", nargs="+", help="words that must appear (any form), 3 times each")
    gen.add_argument("--exclude", nargs="+", help="words that must not appear (any form)")
    gen.add_argument("--guidance", help="extra content guidance")
    gen.add_argument("--method", choices=["syllabic", "actual"], default="syllabic")
    gen.add_argument("--seed", type=int, default=0)
    gen.add_argument(
        "--temperature",
        type=float,
        default=0.9,
        help="LLM writing temperature (higher = more varied; 0.6-1.2 typical)",
    )
    gen.add_argument("--out", help="script file to write")
    _add_llm_args(gen)
    gen.set_defaults(func=cmd_generate)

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
    _add_llm_args(bt, default_provider=None)
    bt.set_defaults(func=cmd_batch)

    args = p.parse_args(argv)
    return args.func(args)


def _command_for_log(argv: list[str]) -> str:
    """The command and its option names, without their values: a pasted source or an idea doesn't
    belong in a log that Report a problem collects."""
    return " ".join(argv[:1] + [a.split("=", 1)[0] for a in argv[1:] if a.startswith("--")])


def entry(argv: list[str] | None = None) -> int:
    """The ``steno`` program: ``main``, with what it did kept in ``cli.log``. A command that fails
    or dies with an unexpected error leaves its traceback and hardware there, not only on a
    terminal that may be gone. ``steno gui`` keeps its own log, ``app.log``."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["gui"]:
        return main(argv)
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
