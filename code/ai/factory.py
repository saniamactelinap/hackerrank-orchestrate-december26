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
from .safety import GuardedLLMProvider, GuardedVLMProvider, LiveExecutionDisabledError, ProviderUsageGuard


def _ensure_credentials(config: AIProviderConfig) -> None:
    if not config.allow_live_calls and config.provider != ProviderKind.MOCK:
        raise LiveExecutionDisabledError(
            f"Cannot initialize live provider '{config.provider.value}': AI_ALLOW_LIVE_CALLS is disabled. "
            "Switch to mock mode or set AI_ALLOW_LIVE_CALLS=true explicitly."
        )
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
    guard: ProviderUsageGuard | None = None,
) -> LLMReasoningProvider:
    """Instantiate an LLMReasoningProvider from validated AIProviderConfig."""
    effective_guard = guard
    if effective_guard is None and (not config.allow_live_calls or config.max_live_requests is not None):
        effective_guard = ProviderUsageGuard(
            allow_live_calls=config.allow_live_calls,
            max_live_requests=config.max_live_requests,
        )

    if config.provider == ProviderKind.MOCK:
        provider: LLMReasoningProvider = MockLLMProvider(model_name=config.model)
    else:
        _ensure_credentials(config)
        if config.provider == ProviderKind.GEMINI:
            provider = GeminiLLMProvider(config, client_factory=client_factory)
        elif config.provider == ProviderKind.OPENAI:
            provider = OpenAILLMProvider(config, client_factory=client_factory)
        elif config.provider == ProviderKind.ANTHROPIC:
            provider = AnthropicLLMProvider(config, client_factory=client_factory)
        else:
            raise InvalidProviderConfigError(f"Unsupported provider: {config.provider}")

    if effective_guard is not None:
        return GuardedLLMProvider(provider, effective_guard)
    return provider


def create_vlm_provider(
    config: AIProviderConfig,
    *,
    client_factory: Callable[..., Any] | None = None,
    guard: ProviderUsageGuard | None = None,
) -> VLMInspectionProvider:
    """Instantiate a VLMInspectionProvider from validated AIProviderConfig."""
    effective_guard = guard
    if effective_guard is None and (not config.allow_live_calls or config.max_live_requests is not None):
        effective_guard = ProviderUsageGuard(
            allow_live_calls=config.allow_live_calls,
            max_live_requests=config.max_live_requests,
        )

    if config.provider == ProviderKind.MOCK:
        provider: VLMInspectionProvider = MockVLMProvider(model_name=config.model)
    else:
        _ensure_credentials(config)
        if config.provider == ProviderKind.GEMINI:
            provider = GeminiVLMProvider(config, client_factory=client_factory)
        elif config.provider == ProviderKind.OPENAI:
            provider = OpenAIVLMProvider(config, client_factory=client_factory)
        elif config.provider == ProviderKind.ANTHROPIC:
            provider = AnthropicVLMProvider(config, client_factory=client_factory)
        else:
            raise InvalidProviderConfigError(f"Unsupported provider: {config.provider}")

    if effective_guard is not None:
        return GuardedVLMProvider(provider, effective_guard)
    return provider
