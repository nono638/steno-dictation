"""LLM plugin contract (spec §12). Providers: Ollama (local, default), Anthropic, OpenAI or
any OpenAI-compatible server (llama.cpp, LM Studio)."""

import ipaddress
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

Message = dict[str, str]  # {"role": "system" | "user" | "assistant", "content": "..."}


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    """Server not running, model not installed, missing key: user-fixable, message says how."""


class TruncatedOutput(LLMError):
    """The model hit its output-token limit; the text is incomplete. ``partial`` is what it
    had written by then ("" when it was still thinking)."""

    def __init__(self, message: str = "", partial: str = ""):
        super().__init__(message)
        self.partial = partial


def url_host(url: str) -> str:
    """The host name in a server address, lower case ("" if none); a bare "host:port" works."""
    return (urlsplit(url if "//" in url else "//" + url).hostname or "").lower()


def is_loopback(url: str) -> bool:
    """True if the address is this computer (localhost, 127.x.x.x, ::1). Anything else, a LAN
    machine included, is somewhere the text leaves this computer for."""
    host = url_host(url)
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass
class ChatResult:
    text: str
    model: str
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    seconds: float | None = None
    done_reason: str | None = None


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    model: str
    local: bool  # False = text leaves this computer (privacy notice, spec §17)

    def chat(
        self,
        messages: list[Message],
        *,
        schema: dict | None = None,
        temperature: float = 0.8,
        max_tokens: int = 4096,
        seed: int | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ChatResult:
        """``schema``: JSON Schema the reply must follow (reply text is then JSON)."""
        ...

    def unload(self) -> None:
        """Free GPU memory (local providers). Called before TTS runs."""
        ...
