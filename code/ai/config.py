"""Environment-variable configuration and secret-safe provider validation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Mapping

from .models import ProviderKind


def load_dotenv_file(dotenv_path: Path | None = None) -> None:
    """Safely load key=value pairs from .env into os.environ (without overwriting existing vars)."""
    target = dotenv_path or (Path(__file__).resolve().parents[2] / ".env")
    if not target.is_file():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(target, override=False)
        return
    except ImportError:
        pass
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ and v:
            os.environ[k] = v

_PROVIDER_KEY_ENV: dict[ProviderKind, str | None] = {
    ProviderKind.MOCK: None,
    ProviderKind.GEMINI: "GEMINI_API_KEY",
    ProviderKind.OPENAI: "OPENAI_API_KEY",
    ProviderKind.ANTHROPIC: "ANTHROPIC_API_KEY",
}

_DEFAULT_MODELS: dict[ProviderKind, str] = {
    ProviderKind.MOCK: "mock-offline-v1",
    ProviderKind.GEMINI: "gemini-3.6-flash",
    ProviderKind.OPENAI: "gpt-4o-mini",
    ProviderKind.ANTHROPIC: "claude-3-5-haiku-latest",
}


MAX_ALLOWED_RETRIES = 5


class AIConfigError(ValueError):
    """Base error for invalid or incomplete AI provider configuration."""


class InvalidProviderConfigError(AIConfigError):
    """Raised when an unsupported provider name or invalid numeric setting is supplied."""


class MissingCredentialsError(AIConfigError):
    """Raised when a non-mock provider is selected without its required API key env var."""


def _parse_optional_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    cleaned = raw.strip().lower()
    if cleaned in {"1", "true", "yes", "on"}:
        return True
    if cleaned in {"0", "false", "no", "off"}:
        return False
    raise InvalidProviderConfigError(f"Invalid boolean setting: '{raw}'.")


def _parse_optional_nonneg_int(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise InvalidProviderConfigError(f"Invalid integer setting: '{raw}'.") from exc
    if val < 0:
        raise InvalidProviderConfigError(f"Integer limit must be >= 0, got {val}.")
    return val


@dataclass(frozen=True)
class AIProviderConfig:
    """Immutable, secret-free configuration for an LLM or VLM provider."""

    provider: ProviderKind
    model: str
    api_key_env_var: str | None
    has_credentials: bool
    temperature: float = 0.0
    timeout_seconds: float = 60.0
    max_retries: int = 3
    input_cost_per_1m_usd: Decimal | None = None
    output_cost_per_1m_usd: Decimal | None = None
    allow_live_calls: bool = True
    max_live_requests: int | None = None

    def get_api_key(self, environ: Mapping[str, str] | None = None) -> str | None:
        """Read API key on demand from environment; never stored on the config object."""
        if self.api_key_env_var is None:
            return None
        env = environ if environ is not None else os.environ
        val = env.get(self.api_key_env_var, "").strip()
        return val or None


def _parse_provider(raw: str) -> ProviderKind:
    cleaned = raw.strip().lower()
    try:
        return ProviderKind(cleaned)
    except ValueError as exc:
        supported = ", ".join(p.value for p in ProviderKind)
        raise InvalidProviderConfigError(
            f"Unsupported AI provider '{raw}'. Supported providers: {supported}."
        ) from exc


def _opt_decimal(raw: str | None) -> Decimal | None:
    if raw is None or not raw.strip():
        return None
    try:
        return Decimal(raw.strip())
    except Exception as exc:
        raise InvalidProviderConfigError(f"Invalid decimal cost setting: '{raw}'.") from exc


def load_ai_config_from_env(
    *,
    role: str = "llm",
    environ: Mapping[str, str] | None = None,
    require_credentials: bool = False,
    fallback_to_mock_when_live_disabled: bool = True,
) -> AIProviderConfig:
    """Load and validate provider config from environment variables without exposing secrets.

    Note: Running inside Antigravity does NOT automatically provide external provider API
    credits or keys; users must supply their own credentials for non-mock providers.
    """
    env = environ if environ is not None else os.environ
    role_upper = role.strip().upper()
    if role_upper not in {"LLM", "VLM"}:
        raise InvalidProviderConfigError(f"Invalid AI role '{role}'. Expected 'llm' or 'vlm'.")

    allow_live = _parse_optional_bool(env.get("AI_ALLOW_LIVE_CALLS"), default=True)
    max_live_requests = _parse_optional_nonneg_int(env.get("AI_MAX_LIVE_REQUESTS"))

    raw_provider = env.get(f"{role_upper}_PROVIDER") or env.get("LLM_PROVIDER", "mock")
    provider = _parse_provider(raw_provider)

    if not allow_live and fallback_to_mock_when_live_disabled and provider != ProviderKind.MOCK:
        provider = ProviderKind.MOCK
        model = _DEFAULT_MODELS[ProviderKind.MOCK]
        key_var = None
        has_creds = True
    else:
        raw_model = env.get(f"{role_upper}_MODEL") or env.get("LLM_MODEL") or _DEFAULT_MODELS[provider]
        model = raw_model.strip()
        if not model:
            raise InvalidProviderConfigError(f"Model name cannot be empty for provider '{provider.value}'.")
        key_var = _PROVIDER_KEY_ENV[provider]
        has_creds = True if key_var is None else bool(env.get(key_var, "").strip())

    if require_credentials and not has_creds and key_var is not None:
        raise MissingCredentialsError(
            f"Provider '{provider.value}' requires environment variable '{key_var}', which is not set. "
            f"Configure '{key_var}' in your local .env (never commit it) or switch {role_upper}_PROVIDER=mock. "
            "Note: An Antigravity session does not automatically provide external API keys or credits."
        )

    try:
        temp = float(env.get("AI_TEMPERATURE", "0.0"))
        timeout = float(env.get("AI_TIMEOUT_SECONDS", "60.0"))
        retries = int(env.get("AI_MAX_RETRIES", "3"))
    except ValueError as exc:
        raise InvalidProviderConfigError("Invalid numeric AI_TEMPERATURE/AI_TIMEOUT_SECONDS/AI_MAX_RETRIES.") from exc

    if timeout <= 0 or retries < 0 or retries > MAX_ALLOWED_RETRIES or not (0.0 <= temp <= 2.0):
        raise InvalidProviderConfigError(
            f"AI_TEMPERATURE must be in [0, 2], AI_TIMEOUT_SECONDS > 0, and AI_MAX_RETRIES in [0, {MAX_ALLOWED_RETRIES}]."
        )

    return AIProviderConfig(
        provider=provider,
        model=model,
        api_key_env_var=key_var,
        has_credentials=has_creds,
        temperature=temp,
        timeout_seconds=timeout,
        max_retries=retries,
        input_cost_per_1m_usd=_opt_decimal(env.get(f"{role_upper}_INPUT_COST_PER_1M_USD")),
        output_cost_per_1m_usd=_opt_decimal(env.get(f"{role_upper}_OUTPUT_COST_PER_1M_USD")),
        allow_live_calls=allow_live,
        max_live_requests=max_live_requests,
    )
