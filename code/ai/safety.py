"""Provider usage safety guard for free-tier protection, call budgets, and secret-free telemetry."""

from __future__ import annotations

import threading
from decimal import Decimal
from typing import Any

from .adapters.base import MAX_ALLOWED_RETRIES
from .config import InvalidProviderConfigError
from .interfaces import LLMReasoningProvider, VLMInspectionProvider
from .models import (
    ExecutionStatus,
    TextReasoningRequest,
    TextReasoningResponse,
    UsageMetadata,
    VisualInspectionRequest,
    VisualInspectionResponse,
)
from code.creative.models import InspectionStatus, VisualInspectionRecord


class LiveExecutionDisabledError(RuntimeError):
    """Raised when a live provider call is attempted while live API execution is disabled."""


class UsageLimitExceededError(RuntimeError):
    """Raised before executing a call that would exceed the configured request limit."""


class ProviderUsageGuard:
    """Thread-safe guard enforcing live-call locks, hard request ceilings, and secret-free tracking."""

    def __init__(
        self,
        *,
        allow_live_calls: bool = False,
        max_live_requests: int | None = 0,
        max_total_requests: int | None = None,
        max_retries_cap: int = MAX_ALLOWED_RETRIES,
    ) -> None:
        if max_live_requests is not None and max_live_requests < 0:
            raise InvalidProviderConfigError("max_live_requests must be >= 0 or None.")
        if max_total_requests is not None and max_total_requests < 0:
            raise InvalidProviderConfigError("max_total_requests must be >= 0 or None.")
        if max_retries_cap < 0 or max_retries_cap > MAX_ALLOWED_RETRIES:
            raise InvalidProviderConfigError(
                f"max_retries_cap must be between 0 and {MAX_ALLOWED_RETRIES}."
            )
        self.allow_live_calls = allow_live_calls
        self.max_live_requests = max_live_requests
        self.max_total_requests = max_total_requests
        self.max_retries_cap = max_retries_cap
        self._lock = threading.Lock()
        self._live_calls_attempted = 0
        self._live_calls_succeeded = 0
        self._live_calls_failed = 0
        self._mock_calls = 0
        self._blocked_calls = 0
        self._total_calls = 0
        self._by_model: dict[tuple[str, str, bool], dict[str, Any]] = {}

    @property
    def live_calls_attempted(self) -> int:
        with self._lock:
            return self._live_calls_attempted

    @property
    def remaining_live_requests(self) -> int | None:
        with self._lock:
            if not self.allow_live_calls:
                return 0
            if self.max_live_requests is None:
                return None
            return max(0, self.max_live_requests - self._live_calls_attempted)

    def acquire_call_slot(self, *, is_mock: bool, provider: str, model: str) -> None:
        """Reserve a single call slot before network execution or raise immediately."""
        with self._lock:
            if self.max_total_requests is not None and self._total_calls >= self.max_total_requests:
                self._blocked_calls += 1
                raise UsageLimitExceededError(
                    f"Blocked {provider}/{model}: reached max_total_requests={self.max_total_requests}."
                )
            if not is_mock:
                if not self.allow_live_calls:
                    self._blocked_calls += 1
                    raise LiveExecutionDisabledError(
                        f"Blocked live call to {provider}/{model}: AI_ALLOW_LIVE_CALLS is disabled. "
                        "Use offline mock mode or enable AI_ALLOW_LIVE_CALLS explicitly."
                    )
                if (
                    self.max_live_requests is not None
                    and self._live_calls_attempted >= self.max_live_requests
                ):
                    self._blocked_calls += 1
                    raise UsageLimitExceededError(
                        f"Blocked live call to {provider}/{model}: reached "
                        f"max_live_requests={self.max_live_requests}."
                    )
                self._live_calls_attempted += 1
            else:
                self._mock_calls += 1
            self._total_calls += 1

    def record_usage(self, usage: UsageMetadata, *, succeeded: bool) -> None:
        """Record token counts, status, and cost without ever converting unknown cost to $0."""
        with self._lock:
            if not usage.is_mock:
                if succeeded:
                    self._live_calls_succeeded += 1
                else:
                    self._live_calls_failed += 1

            key = (usage.provider, usage.model, usage.is_mock)
            bucket = self._by_model.setdefault(
                key,
                {
                    "provider": usage.provider,
                    "model": usage.model,
                    "is_mock": usage.is_mock,
                    "calls": 0,
                    "succeeded": 0,
                    "failed": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "known_cost_usd": Decimal("0"),
                    "cost_known_calls": 0,
                    "unknown_cost_calls": 0,
                },
            )
            bucket["calls"] += 1
            if succeeded:
                bucket["succeeded"] += 1
            else:
                bucket["failed"] += 1

            if usage.input_tokens is not None:
                bucket["input_tokens"] += usage.input_tokens
            if usage.output_tokens is not None:
                bucket["output_tokens"] += usage.output_tokens
            if usage.total_tokens is not None:
                bucket["total_tokens"] += usage.total_tokens
            elif usage.input_tokens is not None and usage.output_tokens is not None:
                bucket["total_tokens"] += usage.input_tokens + usage.output_tokens

            if usage.is_mock:
                bucket["cost_known_calls"] += 1
            elif usage.estimated_cost_usd is not None:
                bucket["known_cost_usd"] += usage.estimated_cost_usd
                bucket["cost_known_calls"] += 1
            else:
                bucket["unknown_cost_calls"] += 1

    def summary(self) -> dict[str, Any]:
        """Return a deterministic, secret-free usage and cost summary."""
        with self._lock:
            total_in = sum(b["input_tokens"] for b in self._by_model.values())
            total_out = sum(b["output_tokens"] for b in self._by_model.values())
            total_tok = sum(b["total_tokens"] for b in self._by_model.values())
            live_known_cost = sum(
                (b["known_cost_usd"] for b in self._by_model.values() if not b["is_mock"]),
                Decimal("0"),
            )
            live_cost_known_calls = sum(
                b["cost_known_calls"] for b in self._by_model.values() if not b["is_mock"]
            )
            live_unknown_cost_calls = sum(
                b["unknown_cost_calls"] for b in self._by_model.values() if not b["is_mock"]
            )

            if live_unknown_cost_calls > 0 and live_cost_known_calls == 0:
                cost_display = "Unknown"
                cost_usd: str | None = None
            elif live_unknown_cost_calls > 0 and live_cost_known_calls > 0:
                cost_display = f"${live_known_cost} (+ {live_unknown_cost_calls} Unknown)"
                cost_usd = None
            elif live_cost_known_calls > 0:
                cost_display = f"${live_known_cost}"
                cost_usd = str(live_known_cost)
            elif self._mock_calls > 0:
                cost_display = "$0.00 (mock_offline)"
                cost_usd = "0"
            else:
                cost_display = "$0.00 (0 calls)"
                cost_usd = "0"

            per_model = []
            for key in sorted(self._by_model.keys()):
                b = self._by_model[key]
                if b["is_mock"]:
                    m_cost: str = "$0.00 (mock_offline)"
                elif b["unknown_cost_calls"] > 0 and b["cost_known_calls"] == 0:
                    m_cost = "Unknown"
                elif b["unknown_cost_calls"] > 0:
                    m_cost = f"${b['known_cost_usd']} (+ {b['unknown_cost_calls']} Unknown)"
                else:
                    m_cost = f"${b['known_cost_usd']}"
                per_model.append(
                    {
                        "provider": b["provider"],
                        "model": b["model"],
                        "is_mock": b["is_mock"],
                        "calls": b["calls"],
                        "succeeded": b["succeeded"],
                        "failed": b["failed"],
                        "input_tokens": b["input_tokens"],
                        "output_tokens": b["output_tokens"],
                        "total_tokens": b["total_tokens"],
                        "estimated_cost_display": m_cost,
                    }
                )

            rem = (
                0
                if not self.allow_live_calls
                else (
                    None
                    if self.max_live_requests is None
                    else max(0, self.max_live_requests - self._live_calls_attempted)
                )
            )
            return {
                "allow_live_calls": self.allow_live_calls,
                "max_live_requests": self.max_live_requests,
                "max_total_requests": self.max_total_requests,
                "max_retries_cap": self.max_retries_cap,
                "live_calls_attempted": self._live_calls_attempted,
                "live_calls_succeeded": self._live_calls_succeeded,
                "live_calls_failed": self._live_calls_failed,
                "remaining_live_requests": rem,
                "mock_calls": self._mock_calls,
                "blocked_calls": self._blocked_calls,
                "total_calls": self._total_calls,
                "total_input_tokens": total_in,
                "total_output_tokens": total_out,
                "total_tokens": total_tok,
                "estimated_cost_usd": cost_usd,
                "estimated_cost_display": cost_display,
                "unknown_cost_calls": live_unknown_cost_calls,
                "per_model": per_model,
            }


class GuardedLLMProvider:
    """Enforces ProviderUsageGuard before every LLMReasoningProvider call with zero paid fallback."""

    def __init__(
        self,
        inner: LLMReasoningProvider,
        guard: ProviderUsageGuard,
        *,
        raise_on_block: bool = True,
    ) -> None:
        self._inner = inner
        self.guard = guard
        self.raise_on_block = raise_on_block
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.is_mock = inner.is_mock

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        try:
            self.guard.acquire_call_slot(
                is_mock=self.is_mock,
                provider=self.provider_name,
                model=self.model_name,
            )
        except (LiveExecutionDisabledError, UsageLimitExceededError) as exc:
            if self.raise_on_block:
                raise
            return TextReasoningResponse(
                status=ExecutionStatus.UNAVAILABLE,
                raw_text=None,
                structured_json=None,
                usage=UsageMetadata(
                    provider=self.provider_name,
                    model=self.model_name,
                    execution_status=ExecutionStatus.UNAVAILABLE,
                    is_mock=self.is_mock,
                ),
                is_mock=self.is_mock,
                error_message=str(exc),
            )

        resp = self._inner.reason(request)
        self.guard.record_usage(
            resp.usage,
            succeeded=(resp.status in (ExecutionStatus.SUCCESS, ExecutionStatus.MOCK_RESULT)),
        )
        return resp


class GuardedVLMProvider:
    """Enforces ProviderUsageGuard before every VLMInspectionProvider call with zero false compliance."""

    def __init__(
        self,
        inner: VLMInspectionProvider,
        guard: ProviderUsageGuard,
        *,
        raise_on_block: bool = True,
    ) -> None:
        self._inner = inner
        self.guard = guard
        self.raise_on_block = raise_on_block
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.is_mock = inner.is_mock

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        try:
            self.guard.acquire_call_slot(
                is_mock=self.is_mock,
                provider=self.provider_name,
                model=self.model_name,
            )
        except (LiveExecutionDisabledError, UsageLimitExceededError) as exc:
            if self.raise_on_block:
                raise
            rec = VisualInspectionRecord(
                relative_path=request.asset.relative_path,
                asset_sha256=request.asset.sha256 or "",
                media_type=request.asset.media_type,
                status=InspectionStatus.FAILED,
                inspector_provider=self.provider_name,
                inspector_model=self.model_name,
                error_message=str(exc),
            )
            return VisualInspectionResponse(
                status=ExecutionStatus.UNAVAILABLE,
                record=rec,
                usage=UsageMetadata(
                    provider=self.provider_name,
                    model=self.model_name,
                    execution_status=ExecutionStatus.UNAVAILABLE,
                    is_mock=self.is_mock,
                ),
                is_mock=self.is_mock,
                error_message=str(exc),
            )

        resp = self._inner.inspect(request)
        self.guard.record_usage(
            resp.usage,
            succeeded=(resp.status in (ExecutionStatus.SUCCESS, ExecutionStatus.MOCK_RESULT)),
        )
        return resp
