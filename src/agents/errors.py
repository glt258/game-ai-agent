from __future__ import annotations

from enum import Enum
from typing import Any

from .models import ActionTerminationDiagnostic, ModelInvocationAudit
from .rate_limits import (
    RateLimitCategory,
    normalize_rate_limit_category,
    parse_retry_after,
)


class AgentError(Exception):
    """Base error for the deterministic NPC conversation runtime."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        # Optional sanitized structural-recovery metadata.  It is attached to
        # failures so live renderers can distinguish recovery from Canon
        # repair without exposing model content.
        self.contract_recovery = None
        self.action_termination_diagnostics: ActionTerminationDiagnostic | None = None


class AgentExecutionError(AgentError):
    """Raised when the model/tool loop cannot safely finish."""


class AgentToolError(AgentError):
    """Raised for unknown tools or invalid tool arguments."""


class GroundingError(AgentError):
    """Raised when a model cites Lore not returned in the current turn."""


class SessionValidationError(AgentError):
    """Raised when a session is used with the wrong character or Story."""


class ModelError(AgentError):
    """Base error exposed by provider-neutral model adapters."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        # Optional provider-neutral failure audit attached by adapters that
        # recorded a failed model call. Holds sanitized metadata only: never
        # raw model output, prompts, tool results, or player input.
        self.audit: ModelInvocationAudit | None = None
        # Private in-memory handoff for encrypted local diagnostics only.
        # Callers must never log or serialize this value into an API response.
        self.private_raw_response: str | None = None


class ModelConfigurationError(ModelError):
    """Raised before a request when live model configuration is invalid."""


class ModelCapabilityError(ModelConfigurationError):
    """Raised before a request when a profile cannot satisfy an Agent contract."""


class ModelAuthenticationError(ModelError):
    """Raised when the provider rejects configured credentials."""


class ModelTimeoutError(ModelError):
    """Raised after bounded retries for a provider timeout."""


class ModelOutputTruncatedError(ModelError):
    """Raised when a provider stops at the bounded output-token limit."""

    def __init__(
        self,
        message: str,
        *,
        response_format: str | None = None,
        output_token_budget: int | None = None,
        finish_reason: str | None = "length",
        reasoning_tokens: int | None = None,
        visible_output_tokens: int | None = None,
        reasoning_dominant_truncation: bool = False,
    ) -> None:
        super().__init__(message)
        self.response_format = response_format
        self.output_token_budget = output_token_budget
        self.finish_reason = finish_reason
        self.reasoning_tokens = reasoning_tokens
        self.visible_output_tokens = visible_output_tokens
        self.reasoning_dominant_truncation = bool(reasoning_dominant_truncation)


class ModelReasoningBudgetExhaustedError(ModelOutputTruncatedError):
    """High-confidence case: output budget was entirely consumed by reasoning."""

    reason_code = "REASONING_BUDGET_EXHAUSTED"

    def __init__(
        self,
        message: str,
        *,
        response_format: str | None = None,
        output_token_budget: int | None = None,
        finish_reason: str | None = "length",
        reasoning_tokens: int | None = None,
        visible_output_tokens: int | None = 0,
    ) -> None:
        super().__init__(
            message,
            response_format=response_format,
            output_token_budget=output_token_budget,
            finish_reason=finish_reason,
            reasoning_tokens=reasoning_tokens,
            visible_output_tokens=visible_output_tokens,
            reasoning_dominant_truncation=False,
        )
        self.reasoning_budget_exhausted = True


class ModelRateLimitError(ModelError):
    """Raised after bounded retries or an unrecoverable provider rate limit."""

    def __init__(
        self,
        message: str,
        *,
        rate_limit_category: str | None = None,
        retry_after_seconds: float | None = None,
        suggested_wait_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.rate_limit_category = normalize_rate_limit_category(
            rate_limit_category
        ) or RateLimitCategory.UNKNOWN_RATE_LIMIT.value
        self.retry_after_seconds = parse_retry_after(retry_after_seconds)
        self.suggested_wait_seconds = (
            parse_retry_after(suggested_wait_seconds)
            if suggested_wait_seconds is not None
            else self.retry_after_seconds
        )


class ModelProviderError(ModelError):
    """Raised for normalized provider or network failures."""


class ModelCallBudgetExhaustedError(ModelProviderError):
    """Raised before transport when a generation Run has used its hard cap."""

    reason_code = "CALL_BUDGET_EXHAUSTED"


class ModelMalformedResponseError(ModelError):
    """Raised when a provider response cannot become a safe ModelTurn."""

    def __init__(
        self,
        message: str,
        *,
        finalization_diagnostics: dict[str, Any] | None = None,
        action_termination_diagnostics: ActionTerminationDiagnostic | None = None,
        reason_code: str | None = None,
    ) -> None:
        super().__init__(message)
        # Shape-only metadata populated by the finalization parser.  It never
        # contains response values, raw JSON, or arbitrary model-generated keys.
        self.finalization_diagnostics = finalization_diagnostics
        self.action_termination_diagnostics = action_termination_diagnostics
        self.action_termination_reason = None
        # A conflicting Stage B field may be named only through the contract allowlist.
        self.stage_b_conflict_path: str | None = None
        supported_reason_codes = {
            "INVALID_JSON",
            "JSON_TRAILING_CONTENT",
            "JSON_DUPLICATE_KEY",
            "WRONG_TOP_LEVEL_TYPE",
            "EMPTY_COMPLETION",
            "PROVIDER_RESPONSE_ENVELOPE_INVALID",
            "MALFORMED_RESPONSE",
        }
        self.reason_code = (
            reason_code
            if isinstance(reason_code, str) and reason_code in supported_reason_codes
            else "MALFORMED_RESPONSE"
        )


class FinalizationContextFailureReason(str, Enum):
    """Finite, content-free reasons for finalization-context rejection."""

    HISTORY_PAIRING_MISMATCH = "HISTORY_PAIRING_MISMATCH"
    TOOL_AUDIT_MISMATCH = "TOOL_AUDIT_MISMATCH"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    UNKNOWN_SOURCE = "UNKNOWN_SOURCE"
    MISSING_OBSERVATION = "MISSING_OBSERVATION"
    CANON_TYPE_MISMATCH = "CANON_TYPE_MISMATCH"
    RESTRICTED_LORE = "RESTRICTED_LORE"
    EMPTY_FACTUAL_PAYLOAD = "EMPTY_FACTUAL_PAYLOAD"
    SOURCE_RECONSTRUCTION_FAILED = "SOURCE_RECONSTRUCTION_FAILED"


class FinalizationContextError(ModelMalformedResponseError):
    """Raised when finalization evidence fails a deterministic invariant."""

    def __init__(
        self,
        reason: FinalizationContextFailureReason,
        message: str,
    ) -> None:
        super().__init__(message)
        self.context_failure_reason = reason


class ModelUnavailableError(ModelError):
    """Raised when a provider is temporarily unavailable."""


class ModelContextLimitError(ModelError):
    """Raised when the provider rejects an over-long request."""


class ModelRefusalError(ModelError):
    """Raised when the provider refuses a request under its contract."""


class ModelCancelledError(ModelError):
    """Raised when cooperative cancellation stops an invocation."""


class ModelDeadlineExceededError(ModelError):
    """Raised when an invocation's absolute deadline is exhausted."""


class CharacterGenerationCheckpointError(ValueError):
    """Raised when a stored Character V2 stage checkpoint cannot be resumed."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


class ProviderFailoverFailedError(ModelProviderError):
    """Primary and fallback both failed; never loops into another switch."""

    def __init__(
        self,
        message: str,
        *,
        trigger: str,
        failed_stage: str,
        primary_provider: str | None,
        primary_model: str | None,
        fallback_provider: str | None,
        fallback_model: str | None,
        primary_failure_code: str | None = None,
        fallback_failure_code: str | None = None,
        primary_invocations: tuple[Any, ...] = (),
        fallback_invocations: tuple[Any, ...] = (),
    ) -> None:
        super().__init__(message)
        self.trigger = trigger
        self.failed_stage = failed_stage
        self.primary_provider = primary_provider
        self.primary_model = primary_model
        self.fallback_provider = fallback_provider
        self.fallback_model = fallback_model
        self.primary_failure_code = primary_failure_code
        self.fallback_failure_code = fallback_failure_code
        self.primary_invocations = tuple(primary_invocations)
        self.fallback_invocations = tuple(fallback_invocations)


class ProviderFailoverConfirmationRequiredError(AgentError):
    """CONFIRM mode stopped after a primary failure without calling fallback."""

    def __init__(
        self,
        message: str,
        *,
        trigger: str,
        failed_stage: str,
        primary_provider: str | None,
        primary_model: str | None,
        fallback_provider: str | None,
        fallback_model: str | None,
        primary_failure_code: str | None = None,
        primary_invocations: tuple[Any, ...] = (),
        checkpoint_stage: str | None = None,
    ) -> None:
        super().__init__(message)
        self.trigger = trigger
        self.failed_stage = failed_stage
        self.primary_provider = primary_provider
        self.primary_model = primary_model
        self.fallback_provider = fallback_provider
        self.fallback_model = fallback_model
        self.primary_failure_code = primary_failure_code
        self.primary_invocations = tuple(primary_invocations)
        self.checkpoint_stage = checkpoint_stage


class ProviderCooldownActiveError(ModelProviderError):
    """The selected primary route is temporarily cooling down."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None,
        model: str | None,
        trigger: str | None,
        remaining_seconds: float,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.trigger = trigger
        self.remaining_seconds = max(0.0, float(remaining_seconds))
