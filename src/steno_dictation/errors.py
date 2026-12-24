"""Errors in plain English (requested 2026-11-01: the app's users aren't technical).

``explain(exc)`` turns any exception into a short message that says what happened and what to
do next, plus the technical details for a "Copy details" button or a bug report. Errors the
app raises on purpose with a friendly message already (``UserError``, and ``JobError``,
``SourceError``, ``LLMUnavailable``...) pass through as they are; known failures from
libraries and the system (out of graphics memory, disk full, no internet, Ollama gone) get a
message of their own; anything else says something went wrong and where the details are.
"""

import errno
import re
import traceback
from dataclasses import dataclass

from steno_dictation._vcruntime import VC_URL


class UserError(RuntimeError):
    """An error whose message is written for the user (what happened, what to do)."""


@dataclass(frozen=True)
class Explained:
    message: str  # for the user: one or two sentences
    details: str  # for "Copy details" and bug reports: the exception and traceback
    kind: str  # a short tag: gpu-memory, disk-full, offline, ollama, engine, ... or other


GPU_MEMORY = (
    "The graphics card ran out of memory. Close other programs that use it (games, video "
    "editors, other AI apps), or pick a smaller writer in step 2, Write script, then try again."
)
VOICE_MEMORY = (
    "The graphics card ran out of memory while recording the voices, which need about 5 GB "
    "free. Close other programs that use it (games, video editors, other AI apps), then try "
    "again. Recordings already made are kept."
)
COMPUTER_MEMORY = (
    "This computer ran out of memory. Close other programs, then try again. Recordings already "
    "made are kept. If it keeps happening, this computer may not have enough memory for this "
    "step; recordings can also be made on a rented GPU."
)
PICTURE_MEMORY = (
    "The graphics card ran out of memory while drawing the pictures. Close other programs that "
    "use it (games, video editors, other AI apps), then make the recordings again."
)
GPU_UNSUPPORTED = (
    "This version of the app can't use this graphics card. It needs a GeForce RTX 20 or GTX 16 "
    "series card or newer; a card much newer than the app may need an app update. Set up shows "
    "which card it found."
)
DISK_FULL = (
    "The disk is full. Free some space (or delete old recordings in the job folders), then "
    "try again."
)
OFFLINE = (
    "A download didn't work. Check the internet connection, then try again. It continues "
    "where it stopped. (Each download happens once, the first time it's needed.)"
)
CERTIFICATE = (
    "The app couldn't make a secure connection, because a website's certificate wasn't "
    "accepted. Usually antivirus or the network (a school's or company's, say) inspects "
    "connections, or Windows couldn't check the certificate. Check that this computer's date "
    "and time are right, then try again or try another network. If it keeps happening, ask "
    "whoever manages the antivirus or the network."
)
LIBRARY_MISSING = (
    "A part of the app couldn't start. The Microsoft Visual C++ Runtime, which it needs, is "
    f"probably missing or too old: install it from {VC_URL}, restart Windows, then try again. "
    "If it's already installed, antivirus may be blocking the app's files: run the app's Setup "
    "again."
)
OLLAMA_DOWN = (
    "Ollama, the program that writes the scripts, isn't answering. Start Ollama (it's in the "
    "Start menu), then try again."
)
OLLAMA_FAILED = (
    "Ollama, the program that writes the scripts, stopped in the middle of a reply. This is "
    "usually brief: try again. If it keeps happening, restart Ollama or pick a smaller writer."
)
TIMED_OUT = (
    "A step took far longer than it should and was stopped. Try again. If it happens again, "
    "restart the computer."
)
WRITER_CUT_OFF = (
    "The script writer ran out of room before it finished a reply, twice in a row. Try again. "
    "If it keeps happening, turn off the writer's thinking option or pick another writer in "
    "step 2, Write script."
)
WRITER_TOO_BIG = (
    "This computer doesn't have enough memory for this script writer. Close other programs, or "
    "pick a smaller writer in step 2, Write script, then try again."
)
WRITER_FAILED = (
    "The script writer returned an error instead of a reply. Try again in a minute. If it "
    "keeps happening, pick another writer in step 2, Write script."
)
ENGINE_FAILED = (
    "{who} stopped with an error, and starting it again didn't help. Close other programs that "
    "use the graphics card, then try again. If it happens again, restart the computer. "
    "Recordings already made are kept."
)
FILE_MAKING = (
    "Making an audio or video file didn't work, even on a second try. Check there's free disk "
    "space and that the file isn't open in another program, then try again."
)
OTHER = (
    "Something unexpected went wrong. Try again. If it happens again, use Help → Report a "
    "problem: it collects the details."
)

RATE_LIMITED = (
    "The cloud script writer says this account has sent too much for now, or has used up its "
    "plan. Wait a few minutes and try again; if it keeps happening, check the plan on the "
    "provider's website, or pick another writer."
)

# what Python, OpenSSL, uv, and Ollama say about a certificate they don't accept
_CERTIFICATE = ("certificate_verify_failed", "certificate verify failed", "unknownissuer",
                "invalid peer certificate", "unable to get local issuer certificate",
                "x509: ", "failed to verify certificate")  # fmt: skip
# a library (.dll) that isn't there, or that couldn't start
_LIBRARY = ("dll load failed", "winerror 126]", "winerror 1114]", "os error 126)",
            "os error 1114)")  # fmt: skip

_FRIENDLY = ("JobError", "SourceError", "LLMUnavailable", "EngineNotInstalled", "LockBusy",
             "RunBusy", "UserError", "WriterReplyError")  # fmt: skip


def _chain(exc: BaseException):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def details(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc)).strip()


def explain(exc: BaseException) -> Explained:
    """``exc`` as a message for the user (see the module docstring)."""
    full = details(exc)
    chain = list(_chain(exc))
    names = {type(e).__name__ for e in chain}
    text = " ".join(str(e) for e in chain)
    low = text.lower()

    def out(message: str, kind: str) -> Explained:
        return Explained(message, full, kind)

    # the order matters: a friendly message wins, and memory before generic worker failures
    if type(exc).__name__ in _FRIENDLY or isinstance(exc, UserError):
        return out(str(exc), getattr(exc, "error_kind", "app"))
    # the computer's own memory: PyTorch on the processor, Windows (error 1455), Python, NumPy
    if (names & {"MemoryError", "_ArrayMemoryError"} or "defaultcpuallocator" in low
            or "paging file is too small" in low or "os error 1455" in low):  # fmt: skip
        return out(COMPUTER_MEMORY, "memory")
    # a voice model loading on the processor without enough memory ends in a crash, not in an
    # error (Windows Sandbox with 16 GB and a small page file, 2026-12-24)
    if re.search(r"(access violation|out of memory), on the processor", low):
        return out(COMPUTER_MEMORY.replace("ran out", "probably ran out", 1), "memory")
    if "OutOfMemoryError" in names or "out of memory" in low or "CUBLAS_STATUS_ALLOC" in text:
        worker = re.match(r"(\w+) worker", text)  # which engine: the fix differs
        if not worker:
            return out(GPU_MEMORY, "gpu-memory")
        return out(PICTURE_MEMORY if worker.group(1) == "imagegen" else VOICE_MEMORY, "gpu-memory")
    if "more system memory" in low:  # Ollama: the model doesn't fit in the computer's memory
        return out(WRITER_TOO_BIG, "memory")
    if "no kernel image" in low:  # PyTorch has no code for this card: too old, or far newer
        return out(GPU_UNSUPPORTED, "gpu-unsupported")
    if any(s in low for s in _LIBRARY) or any(getattr(e, "winerror", 0) in (126, 1114)
                                              for e in chain):  # fmt: skip
        return out(LIBRARY_MISSING, "library")
    # before Ollama's errors and "no internet": the connection works, its certificate doesn't
    if "SSLCertVerificationError" in names or any(s in low for s in _CERTIFICATE):
        return out(CERTIFICATE, "certificate")
    for e in chain:
        if isinstance(e, OSError) and (e.errno == errno.ENOSPC or getattr(e, "winerror", 0)
                                       in (39, 112)):  # fmt: skip
            return out(DISK_FULL, "disk-full")
    if "no space left" in low or "not enough space on the disk" in low:
        return out(DISK_FULL, "disk-full")
    if "TimeoutExpired" in names or "WorkerTimeout" in names:
        return out(TIMED_OUT, "timeout")
    if "TruncatedOutput" in names:
        return out(WRITER_CUT_OFF, "writer")
    if names & {"LLMError", "TruncatedOutput"} and "ollama" in low:
        return out(OLLAMA_FAILED, "ollama")
    if "ollama" in low and names & {"ConnectError", "ConnectTimeout", "RemoteProtocolError",
                                    "ReadError", "ReadTimeout"}:  # fmt: skip
        return out(OLLAMA_FAILED if "Read" in str(names) or "Remote" in str(names)
                   else OLLAMA_DOWN, "ollama")  # fmt: skip
    if (names & {"LocalEntryNotFoundError", "ConnectError", "ConnectTimeout", "ConnectionError",
                 "gaierror", "NameResolutionError", "MaxRetryError"}
            or "huggingface.co" in low or "couldn't connect" in low
            or "getaddrinfo failed" in low):  # fmt: skip
        return out(OFFLINE, "offline")
    for e in chain:
        if isinstance(e, PermissionError):
            where = f" ({e.filename})" if getattr(e, "filename", None) else ""
            msg = (f"Windows wouldn't let the app change a file{where}. Close any program "
                   "that has it open (a media player, say), then try again. If nothing has it "
                   "open, antivirus may be blocking the app's folder.")  # fmt: skip
            return out(msg, "permission")
    if "WorkerError" in names:
        engine = re.match(r"(\w+) worker", text)
        who = f"The {engine.group(1)} voice engine" if engine else "A voice engine"
        if engine and engine.group(1) == "imagegen":
            who = "The picture engine"
        return out(ENGINE_FAILED.format(who=who), "engine")
    if (
        "RateLimitError" in names
        or "rate limit" in low
        or (
            re.search(r"\b429\b", text)
            and names & {"LLMError", "HTTPStatusError", "APIStatusError"}
        )
    ):
        return out(RATE_LIMITED, "rate-limit")
    if "LLMError" in names:  # a cloud writer's error, or one from Ollama that isn't known above
        return out(WRITER_FAILED, "writer")
    if "CalledProcessError" in names or "ffmpeg" in low:
        return out(FILE_MAKING, "ffmpeg")
    if isinstance(exc, KeyError) and "voice" in low:
        return out(f"A voice in this job doesn't exist ({exc.args[0] if exc.args else ''}). "
                   "Pick another in step 4, Pick voices & speed, then try again.",
                   "voice")  # fmt: skip
    return out(OTHER, "other")  # what it was is in the details, never on screen
