"""Every error reaches the user in plain English: what happened, what to do (2026-11-01)."""

import errno
import ssl
import subprocess
import sys

import httpx
import pytest

from steno_dictation import errors
from steno_dictation.errors import UserError, explain
from steno_dictation.llm.base import LLMError, LLMUnavailable, TruncatedOutput
from steno_dictation.tts.worker import EngineNotInstalled, WorkerError, WorkerTimeout


def raised(exc: BaseException, cause: BaseException | None = None) -> BaseException:
    """``exc`` as it arrives in a handler: raised (with a traceback), from ``cause``."""
    try:
        raise exc from cause
    except BaseException as e:  # noqa: BLE001
        return e


class NoIdea(UserError):
    pass


@pytest.mark.parametrize(
    "e",
    [NoIdea("Add an idea first."), LLMUnavailable("Start Ollama, then try again."),
     EngineNotInstalled("Install Qwen3-TTS in Set up.")],
)  # fmt: skip
def test_friendly_errors_pass_through_unchanged(e):
    got = explain(raised(e))
    assert got.message == str(e) and got.kind == "app"
    assert "Traceback" in got.details and "Traceback" not in got.message


@pytest.mark.parametrize(
    "exc",
    [
        type("OutOfMemoryError", (RuntimeError,), {})("Tried to allocate 2.00 GiB"),
        RuntimeError("CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling cublasCreate"),
    ],
)
def test_running_out_of_graphics_memory(exc):
    got = explain(raised(exc))
    assert got.kind == "gpu-memory" and got.message == errors.GPU_MEMORY
    assert str(exc) not in got.message


@pytest.mark.parametrize(
    ("engine", "message"),
    [("qwen3tts", errors.VOICE_MEMORY), ("chatterbox", errors.VOICE_MEMORY),
     ("omnivoice", errors.VOICE_MEMORY), ("imagegen", errors.PICTURE_MEMORY)],
)  # fmt: skip
def test_running_out_of_memory_gives_the_fix_for_that_engine(engine, message):
    """A smaller writer can't help once the writer has left memory."""
    got = explain(raised(WorkerError(f"{engine} worker: CUDA out of memory")))
    assert got.kind == "gpu-memory" and got.message == message
    assert "writer" not in message


@pytest.mark.parametrize("exc", [
    WorkerError("qwen3tts worker: RuntimeError: [enforce fail at alloc_cpu.cpp:121] "
                "DefaultCPUAllocator: not enough memory: you tried to allocate 99 bytes."),
    WorkerError("qwen3tts worker: OSError: The paging file is too small for this operation to "
                "complete. (os error 1455)"),
    MemoryError("Unable to allocate 3.1 GiB for an array"),
])  # fmt: skip
def test_the_computers_own_memory_running_out_never_blames_the_graphics_card(exc):
    got = explain(raised(exc))
    assert got.kind == "memory" and got.message == errors.COMPUTER_MEMORY
    assert "graphics card" not in got.message


def test_a_card_pytorch_has_no_code_for_is_named_as_the_problem():
    text = "qwen3tts worker: RuntimeError: CUDA error: no kernel image is available"
    got = explain(raised(WorkerError(text)))
    assert got.kind == "gpu-unsupported" and got.message == errors.GPU_UNSUPPORTED


def test_a_full_disk_behind_another_error_is_found():
    full = OSError(errno.ENOSPC, "No space left on device")
    wrapped = raised(RuntimeError("couldn't save the take"), full)
    assert explain(wrapped).kind == "disk-full"


@pytest.mark.skipif(sys.platform != "win32", reason="winerror is only set on Windows")
def test_a_full_disk_by_its_windows_error_code():
    assert explain(OSError(None, "The disk is full", None, 112)).kind == "disk-full"


def test_a_full_disk_said_only_in_a_tools_words():
    got = explain(RuntimeError("ffmpeg: There is not enough space on the disk."))
    assert got.kind == "disk-full" and got.message == errors.DISK_FULL


@pytest.mark.parametrize("exc", [
    ImportError("DLL load failed while importing cspeechkit: The specified module could not be "
                "found."),
    WorkerError("qwen3tts worker: OSError: [WinError 126] The specified module could not be "
                "found. Error loading \"c10.dll\" or one of its dependencies."),
    RuntimeError("OSError: [WinError 1114] A dynamic link library (DLL) initialization failed"),
])  # fmt: skip
def test_a_library_that_doesnt_load_names_the_runtime_and_where_to_get_it(exc):
    got = explain(raised(exc))
    assert got.kind == "library" and got.message == errors.LIBRARY_MISSING
    assert "https://aka.ms/vc14/vc_redist.x64.exe" in got.message


@pytest.mark.skipif(sys.platform != "win32", reason="winerror is only set on Windows")
@pytest.mark.parametrize("code", [126, 1114])
def test_a_library_that_doesnt_load_by_its_windows_error_code(code):
    """A translated Windows says it in another language, so the number counts."""
    error = OSError(None, "Das angegebene Modul wurde nicht gefunden", None, code)
    assert explain(raised(RuntimeError("no"), error)).kind == "library"


def test_a_library_that_ran_out_of_memory_isnt_a_missing_runtime():
    said = "DLL load failed while importing _C: The paging file is too small for this operation"
    assert explain(ImportError(said)).kind == "memory"


@pytest.mark.parametrize("exc", [
    ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
                                    "unable to get local issuer certificate"),
    httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
    RuntimeError("https://huggingface.co/x: invalid peer certificate: UnknownIssuer"),
    LLMError("Ollama couldn't download gemma4:26b: tls: failed to verify certificate: x509: "
             "certificate signed by unknown authority"),
])  # fmt: skip
def test_a_certificate_that_isnt_accepted_doesnt_blame_the_internet(exc):
    got = explain(raised(exc))
    assert got.kind == "certificate" and got.message == errors.CERTIFICATE
    assert "antivirus" in got.message and "internet connection" not in got.message


def test_steps_that_took_too_long():
    assert explain(subprocess.TimeoutExpired(["ffmpeg"], 600)).kind == "timeout"
    got = explain(WorkerTimeout("qwen3tts worker didn't answer for 600 s"))
    assert got.kind == "timeout" and got.message == errors.TIMED_OUT  # not a crashed engine


def test_ollama_failing_mid_reply():
    got = explain(LLMError("Ollama failed 3 times in a row (error 500)"))
    assert got.kind == "ollama" and got.message == errors.OLLAMA_FAILED


@pytest.mark.parametrize(
    "said",
    ["Ollama: gemma4:26b hit the 4096-token output limit",
     "gemma4:26b used its whole 8192-token budget thinking before it started answering."],
)  # fmt: skip
def test_a_reply_cut_off_at_the_limit_is_its_own_message_without_tokens(said):
    """Cut off twice (the generator doubles the room once): no token counts or model names on
    screen (2026-11-11)."""
    got = explain(TruncatedOutput(said))
    assert got.kind == "writer" and got.message == errors.WRITER_CUT_OFF
    assert "thinking option" in got.message and "token" not in got.message
    assert "token" in got.details


REQUEST = httpx.Request("POST", "http://127.0.0.1:11434/api/chat")


@pytest.mark.parametrize(
    ("cause", "message"),
    [(httpx.ConnectError("refused", request=REQUEST), errors.OLLAMA_DOWN),
     (httpx.RemoteProtocolError("peer closed", request=REQUEST), errors.OLLAMA_FAILED),
     (httpx.ReadTimeout("timed out", request=REQUEST), errors.OLLAMA_FAILED)],
)  # fmt: skip
def test_ollama_connection_errors_tell_down_from_dropped(cause, message):
    got = explain(raised(RuntimeError("ollama call failed"), cause))
    assert got.kind == "ollama" and got.message == message


@pytest.mark.parametrize(
    "e",
    [type("LocalEntryNotFoundError", (Exception,), {})(
        "cannot find the requested files in the cache"),
     RuntimeError("Couldn't reach https://huggingface.co/Qwen/..."),
     httpx.ConnectError("refused", request=httpx.Request("GET", "https://example.org/m.bin"))],
)  # fmt: skip
def test_no_internet_for_a_download(e):
    got = explain(e)
    assert got.kind == "offline" and got.message == errors.OFFLINE


def test_a_locked_file_names_the_file():
    locked = PermissionError(13, "Permission denied", r"C:\jobs\a\take.mp3")
    got = explain(raised(RuntimeError("export failed"), locked))
    assert got.kind == "permission" and r"(C:\jobs\a\take.mp3)" in got.message
    assert "Close any program" in got.message


def test_a_locked_file_without_a_name_leaves_no_empty_brackets():
    bare = explain(PermissionError("Access is denied"))
    assert bare.kind == "permission" and "()" not in bare.message and "file." in bare.message


def test_a_crashed_voice_engine_is_named_without_its_exit_code():
    got = explain(WorkerError("chatterbox worker exited with code 3221225477"))
    assert got.kind == "engine" and got.message.startswith("The chatterbox voice engine stopped")
    assert "3221225477" not in got.message


@pytest.mark.parametrize("engine", ["omnivoice", "qwen3tts"])  # names after "imagegen"
def test_every_voice_engine_is_named(engine):
    named = explain(WorkerError(f"{engine} worker: RuntimeError: no"))
    assert f"The {engine} voice engine" in named.message


def test_the_picture_engine_is_not_called_a_voice():
    pictures = explain(WorkerError("imagegen worker: RuntimeError: no card"))
    assert pictures.kind == "engine" and pictures.message.startswith("The picture engine stopped")


def test_an_engine_crash_without_a_name_is_a_voice_engine():
    anon = explain(WorkerError("the process exited unexpectedly"))
    assert anon.message.startswith("A voice engine stopped")


def test_audio_and_video_tool_failures():
    called = explain(subprocess.CalledProcessError(1, ["ffmpeg", "-i", "x.wav"]))
    assert called.kind == "ffmpeg" and "audio or video file" in called.message
    assert explain(RuntimeError("ffmpeg returned an invalid frame")).kind == "ffmpeg"


def test_an_unknown_voice():
    got = explain(KeyError("voice irish_f"))
    assert got.kind == "voice" and "voice irish_f" in got.message and "step 4" in got.message
    assert explain(KeyError("speaker")).kind == "other"


def test_anything_else_gives_a_short_first_line_and_where_to_look():
    got = explain(ValueError("line one\nline two"))
    assert got.kind == "other" and "line one" not in got.message and "line one" in got.details
    assert "Report a problem" in got.message
    assert len(explain(ValueError("x" * 1000)).message) < 400
    assert "AssertionError" in explain(AssertionError()).details


def test_a_cycle_of_causes_still_gets_explained():
    a, b = ValueError("first"), ValueError("second")
    a.__cause__, b.__cause__ = b, a
    got = explain(a)
    assert got.kind == "other" and "first" in got.details


@pytest.mark.skipif(sys.platform != "win32", reason="Windows error codes")
def test_a_full_disk_handle_on_windows():
    full = OSError(None, "The disk is full", None, 39)  # ERROR_HANDLE_DISK_FULL: errno EINVAL
    assert explain(raised(RuntimeError("couldn't write the recording"), full)).kind == "disk-full"


@pytest.mark.parametrize("error", [
    type("RateLimitError", (Exception,), {})("Error code: 429"),
    type("LLMError", (Exception,), {})("the server said 429 Too Many Requests"),
    RuntimeError("you hit a rate limit"),
])  # fmt: skip
def test_a_cloud_writers_limit_gets_a_plain_message(error):
    why = explain(error)
    assert why.kind == "rate-limit" and "Wait a few minutes" in why.message


def test_a_number_429_elsewhere_isnt_a_rate_limit():
    assert explain(RuntimeError("line 429 of the script is empty")).kind == "other"


def test_a_crash_on_the_processor_is_about_the_computers_memory():
    """It said to close programs that use the graphics card, on a computer without one."""
    crash = "qwen3tts worker exited unexpectedly (exit code 0XC0000005: access violation{})"
    said = explain(WorkerError(crash.format(", on the processor")))
    assert said.kind == "memory" and said.message.startswith("This computer probably ran out")
    assert explain(WorkerError(crash.format(""))).kind != "memory"
