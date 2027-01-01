"""What the ``steno`` commands share: saying things, failing plainly, and options that several
commands have."""

import functools
import json
import logging
import sys

log = logging.getLogger("steno.cli")


def say(text) -> None:
    """Progress of a long command: on the terminal, and kept in ``cli.log``."""
    print(text)
    log.info("%s", text)


def refuse(text, stream=None) -> None:
    """Why a long command stops before it starts: on the terminal, and kept in ``cli.log``."""
    print(text, file=stream or sys.stderr)
    log.warning("%s", text)


def plain_failure(command):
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

            refuse(explain(e).message, sys.stdout)
            if not isinstance(e, (JobError, UserError)):  # those say it all
                log.error("details", exc_info=e)
                print(f"({type(e).__name__}; details are in {LOG_DIR / 'cli.log'})")
            return 1

    return run


def csv(values: str | list[str]) -> list[str]:
    """Accept "a,b", ["a", "b"], or ["a,b"] (PowerShell turns unquoted a,b into separate args)."""
    if isinstance(values, str):
        values = [values]
    return [x.strip() for v in values for x in v.split(",") if x.strip()]


def voice_choices(pairs: list[str]) -> dict[str, str]:
    """``--voice A=irish_f "THE COURT=judge"``: speaker -> voice."""
    from steno_dictation.errors import UserError

    out = {}
    for pair in csv(pairs):
        who, eq, voice = pair.partition("=")
        if not (eq and who.strip() and voice.strip()):
            raise UserError(f"--voice: write it as SPEAKER=VOICE, e.g. A=irish_f (not '{pair}').")
        out[who.strip().upper()] = voice.strip()
    return out


def check_limits(args, *names: str) -> None:
    """The limits a job has for these options (``--wpm``, ``--minutes``, ...), in a command that
    makes no job: said before any model starts."""
    from steno_dictation.errors import UserError
    from steno_dictation.jobs import Variant, settings_schema

    limits = {s["name"]: (s["lo"], s["hi"]) for s in settings_schema(Variant) if "lo" in s}
    for name in names:
        value, (lo, hi) = getattr(args, name), limits[name]
        if value is not None and not lo <= value <= hi:  # (NaN isn't either)
            option = f"--{name.replace('_', '-')}"
            raise UserError(f"{option}: {value:g} isn't between {lo:g} and {hi:g}.")


def print_json(data) -> None:
    """``--json``: for scripts. Paths, dates, and the like as text; one document, nothing else.
    Plain ASCII (\\u escapes), so it survives being piped whatever character set Windows uses."""
    print(json.dumps(data, indent=2, default=str))


def add_llm_args(p, default_provider: str | None = "ollama") -> None:
    from steno_dictation.llm import PROVIDERS

    p.add_argument("--llm-provider", choices=PROVIDERS, default=default_provider,
                   help="script writer: ollama (local, default), anthropic, openai")  # fmt: skip
    p.add_argument("--llm-model", help="model, e.g. gemma4:31b, claude-haiku-5-5")
    if default_provider:
        p.add_argument("--llm-url", help="Ollama host or OpenAI-compatible server URL")
        p.add_argument("--think", action="store_true", help="let thinking models reason first")
