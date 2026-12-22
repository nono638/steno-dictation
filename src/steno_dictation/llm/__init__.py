"""LLM layer (spec §12). Default: local Ollama with Gemma 4; user-configurable per job or flag."""

from steno_dictation.llm.base import (
    ChatResult,
    LLMError,
    LLMProvider,
    LLMUnavailable,
    Message,
    TruncatedOutput,
)

PROVIDERS = ("ollama", "anthropic", "openai")
DEFAULT_PROVIDER = "ollama"


def get_llm(
    provider: str = DEFAULT_PROVIDER,
    model: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> LLMProvider:
    if provider == "ollama":
        from steno_dictation.llm.ollama import OllamaProvider

        return OllamaProvider(model=model, host=base_url, **kwargs)
    if provider == "anthropic":
        from steno_dictation.llm.cloud import AnthropicProvider

        return AnthropicProvider(model=model)
    if provider == "openai":
        from steno_dictation.llm.cloud import OpenAIProvider

        return OpenAIProvider(model=model, base_url=base_url)
    raise ValueError(f"unknown LLM provider '{provider}'. Choose from: {', '.join(PROVIDERS)}")


__all__ = [
    "DEFAULT_PROVIDER",
    "PROVIDERS",
    "ChatResult",
    "LLMError",
    "LLMProvider",
    "LLMUnavailable",
    "Message",
    "TruncatedOutput",
    "get_llm",
]
