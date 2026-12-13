"""Provider factory resolving mock vs. configured external provider adapters."""

from __future__ import annotations

from typing import Any, Callable

from .adapters import (
    AnthropicLLMProvider,
    AnthropicVLMProvider,
    GeminiLLMProvider,
    GeminiVLMProvider,
    OpenAILLMProvider,
    OpenAIVLMProvider,
)
from .config import AIProviderConfig, InvalidProviderConfigError, MissingCredentialsError
from .interfaces import LLMReasoningProvider, VLMInspectionProvider
from .mock_provider import MockLLMProvider, MockVLMProvider
from .models import ProviderKind


def _ensure_credentials(config: AIProviderConfig) -> None:
    if not config.has_credentials and config.api_key_env_var is not None:
        raise MissingCredentialsError(
            f"Cannot initialize provider '{config.provider.value}': missing environment variable "
            f"'{config.api_key_env_var}'. Set it in your local .env or use provider='mock'. "
            "Note: Antigravity sessions do not automatically grant external API keys or credits."
        )


def create_llm_provider(
    config: AIProviderConfig,
    *,
    client_factory: Callable[..., Any] | None = None,
) -> LLMReasoningProvider:
    """Instantiate an LLMReasoningProvider from validated AIProviderConfig."""
    if config.provider == ProviderKind.MOCK:
        return MockLLMProvider(model_name=config.model)
    _ensure_credentials(config)
    if config.provider == ProviderKind.GEMINI:
        return GeminiLLMProvider(config, client_factory=client_factory)
    if config.provider == ProviderKind.OPENAI:
        return OpenAILLMProvider(config, client_factory=client_factory)
    if config.provider == ProviderKind.ANTHROPIC:
        return AnthropicLLMProvider(config, client_factory=client_factory)
    raise InvalidProviderConfigError(f"Unsupported provider: {config.provider}")


def create_vlm_provider(
    config: AIProviderConfig,
    *,
    client_factory: Callable[..., Any] | None = None,
) -> VLMInspectionProvider:
    """Instantiate a VLMInspectionProvider from validated AIProviderConfig."""
    if config.provider == ProviderKind.MOCK:
        return MockVLMProvider(model_name=config.model)
    _ensure_credentials(config)
    if config.provider == ProviderKind.GEMINI:
        return GeminiVLMProvider(config, client_factory=client_factory)
    if config.provider == ProviderKind.OPENAI:
        return OpenAIVLMProvider(config, client_factory=client_factory)
    if config.provider == ProviderKind.ANTHROPIC:
        return AnthropicVLMProvider(config, client_factory=client_factory)
    raise InvalidProviderConfigError(f"Unsupported provider: {config.provider}")
