"""Provider-neutral failover classification, cooldown and audit metadata.

This module is deliberately independent of the Web adapter and of the specific
Character Generation workflow. It provides:

* typed, structured failure classification (never message-text guesses),
* a bounded failover matrix (automatic, conditional, never),
* process-local, TTL-bounded route cooldown,
* context-local route audit metadata for existing Provider invocations,
* a bounded pending-confirmation store for explicit user-confirmed failover.

Credentials never enter this module. Route identity keys contain only provider,
model, endpoint and a non-secret configuration fingerprint.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from .errors import (
    AgentError,
    ModelAuthenticationError,
    ModelCallBudgetExhaustedError,
    ModelCancelledError,
    ModelCapabilityError,
    ModelConfigurationError,
    ModelContextLimitError,
    ModelDeadlineExceededError,
    ModelMalformedResponseError,
    ModelOutputTruncatedError,
    ModelProviderError,
    ModelRateLimitError,
    ModelReasoningBudgetExhaustedError,
    ModelRefusalError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from .models import ModelInvocationAudit
from .rate_limits import normalize_rate_limit_category


class FailoverMode(str, Enum):
    OFF = "off"
    AUTO = "auto"
    CONFIRM = "confirm"


FAILOVER_MODES = frozenset(mode.value for mode in FailoverMode)
DEFAULT_FAILOVER_MODE = FailoverMode.OFF.value


class FailureCategory(str, Enum):
    AUTO = "auto"
    CONDITIONAL = "conditional"
    NEVER = "never"


# Triggers that may be switched automatically when the user has authorized the
# corresponding trigger class and a distinct fallback route is configured.
REASONING_BUDGET_EXHAUSTED = "REASONING_BUDGET_EXHAUSTED"
FULL_ATTEMPT_TIMEOUT = "FULL_ATTEMPT_TIMEOUT"
PROVIDER_READ_TIMEOUT = "PROVIDER_READ_TIMEOUT"
PROVIDER_CONNECTION_FAILURE = "PROVIDER_CONNECTION_FAILURE"
PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
PROVIDER_CAPACITY_LIMIT = "PROVIDER_CAPACITY_LIMIT"
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
PROVIDER_HTTP_500 = "PROVIDER_HTTP_500"
PROVIDER_HTTP_502 = "PROVIDER_HTTP_502"
PROVIDER_HTTP_503 = "PROVIDER_HTTP_503"
PROVIDER_HTTP_504 = "PROVIDER_HTTP_504"

HTTP_5XX_TRIGGERS = frozenset(
    {PROVIDER_HTTP_500, PROVIDER_HTTP_502, PROVIDER_HTTP_503, PROVIDER_HTTP_504}
)
AUTO_TRIGGERS = frozenset(
    {
        REASONING_BUDGET_EXHAUSTED,
        FULL_ATTEMPT_TIMEOUT,
        PROVIDER_READ_TIMEOUT,
        PROVIDER_CONNECTION_FAILURE,
        PROVIDER_RATE_LIMITED,
        PROVIDER_CAPACITY_LIMIT,
        PROVIDER_UNAVAILABLE,
        *HTTP_5XX_TRIGGERS,
    }
)

# Conditional triggers require a confirmed capability/budget/endpoint advantage.
OUTPUT_TOKEN_BUDGET_EXCEEDED = "OUTPUT_TOKEN_BUDGET_EXCEEDED"
MODEL_OUTPUT_TRUNCATED = "MODEL_OUTPUT_TRUNCATED"
INVALID_JSON = "INVALID_JSON"
MODEL_RESPONSE_CONTRACT_INVALID = "MODEL_RESPONSE_CONTRACT_INVALID"
QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
CONTEXT_LENGTH_EXCEEDED = "CONTEXT_LENGTH_EXCEEDED"
CONDITIONAL_TRIGGERS = frozenset(
    {
        OUTPUT_TOKEN_BUDGET_EXCEEDED,
        MODEL_OUTPUT_TRUNCATED,
        INVALID_JSON,
        MODEL_RESPONSE_CONTRACT_INVALID,
        QUOTA_EXHAUSTED,
        INSUFFICIENT_BALANCE,
        CONTEXT_LENGTH_EXCEEDED,
    }
)

# Never-auto-switch triggers. These remain observable typed codes so callers
# can report or audit them without parsing exception messages.
CANCELLED = "CANCELLED"
DEADLINE_EXCEEDED = "DEADLINE_EXCEEDED"
AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
PERMISSION_DENIED = "PERMISSION_DENIED"
INVALID_REQUEST = "INVALID_REQUEST"
SCHEMA_INVALID = "SCHEMA_INVALID"
CANON_CONFLICT = "CANON_CONFLICT"
FROZEN_SPEC_INVALID = "FROZEN_SPEC_INVALID"
ENUM_OR_BUSINESS_STATE_INVALID = "ENUM_OR_BUSINESS_STATE_INVALID"
USER_HARD_REQUIREMENT_CONFLICT = "USER_HARD_REQUIREMENT_CONFLICT"
TASTE_GUARD_WARNING = "TASTE_GUARD_WARNING"
CONTENT_SAFETY_REFUSAL = "CONTENT_SAFETY_REFUSAL"
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
COOLDOWN_ACTIVE = "COOLDOWN_ACTIVE"
UNKNOWN_FAILURE = "UNKNOWN_FAILURE"
NEVER_TRIGGERS = frozenset(
    {
        CANCELLED,
        DEADLINE_EXCEEDED,
        AUTHENTICATION_FAILED,
        PERMISSION_DENIED,
        INVALID_REQUEST,
        SCHEMA_INVALID,
        CANON_CONFLICT,
        FROZEN_SPEC_INVALID,
        ENUM_OR_BUSINESS_STATE_INVALID,
        USER_HARD_REQUIREMENT_CONFLICT,
        TASTE_GUARD_WARNING,
        CONTENT_SAFETY_REFUSAL,
        BUDGET_EXHAUSTED,
        COOLDOWN_ACTIVE,
        UNKNOWN_FAILURE,
    }
)

# Trigger settings exposed by the settings API / Studio UI.
TRIGGER_SETTING_KEYS: Mapping[str, str] = MappingProxyType(
    {
        "reasoning_budget_exhausted": "推理预算耗尽（未生成任何正文）",
        "full_attempt_timeout": "长时间读取或完整超时",
        "rate_limited": "HTTP 429 限流",
        "server_error": "HTTP 5xx 服务异常",
        "connection_failure": "网络连接失败",
        "quota_or_balance": "服务额度或余额耗尽（单独授权）",
        "output_truncation": "普通正文截断（需备用模型具备不同预算或能力）",
        "context_length": "上下文长度超限（需确认备用模型容量）",
    }
)
DEFAULT_FAILOVER_TRIGGERS: Mapping[str, bool] = MappingProxyType(
    {
        "reasoning_budget_exhausted": True,
        "full_attempt_timeout": True,
        "rate_limited": True,
        "server_error": True,
        "connection_failure": True,
        "quota_or_balance": False,
        "output_truncation": False,
        "context_length": False,
    }
)
TRIGGER_TO_SETTING: Mapping[str, str] = MappingProxyType(
    {
        REASONING_BUDGET_EXHAUSTED: "reasoning_budget_exhausted",
        FULL_ATTEMPT_TIMEOUT: "full_attempt_timeout",
        PROVIDER_READ_TIMEOUT: "full_attempt_timeout",
        PROVIDER_RATE_LIMITED: "rate_limited",
        PROVIDER_CAPACITY_LIMIT: "rate_limited",
        PROVIDER_CONNECTION_FAILURE: "connection_failure",
        PROVIDER_UNAVAILABLE: "server_error",
        PROVIDER_HTTP_500: "server_error",
        PROVIDER_HTTP_502: "server_error",
        PROVIDER_HTTP_503: "server_error",
        PROVIDER_HTTP_504: "server_error",
        QUOTA_EXHAUSTED: "quota_or_balance",
        INSUFFICIENT_BALANCE: "quota_or_balance",
        OUTPUT_TOKEN_BUDGET_EXCEEDED: "output_truncation",
        MODEL_OUTPUT_TRUNCATED: "output_truncation",
        INVALID_JSON: "output_truncation",
        MODEL_RESPONSE_CONTRACT_INVALID: "output_truncation",
        CONTEXT_LENGTH_EXCEEDED: "context_length",
    }
)

TRIGGER_LABELS: Mapping[str, str] = MappingProxyType(
    {
        REASONING_BUDGET_EXHAUSTED: "模型将输出预算全部用于内部推理，未生成可用正文",
        FULL_ATTEMPT_TIMEOUT: "模型请求达到单次等待上限后超时",
        PROVIDER_READ_TIMEOUT: "模型读取响应超时",
        PROVIDER_CONNECTION_FAILURE: "无法连接模型服务或网络连接失败",
        PROVIDER_RATE_LIMITED: "模型服务限流（HTTP 429）",
        PROVIDER_CAPACITY_LIMIT: "模型服务容量不足或过载",
        PROVIDER_UNAVAILABLE: "模型服务暂时不可用",
        PROVIDER_HTTP_500: "模型服务返回 HTTP 500",
        PROVIDER_HTTP_502: "模型服务返回 HTTP 502",
        PROVIDER_HTTP_503: "模型服务返回 HTTP 503",
        PROVIDER_HTTP_504: "模型服务返回 HTTP 504",
        QUOTA_EXHAUSTED: "模型服务额度已用尽",
        INSUFFICIENT_BALANCE: "模型服务账户余额不足",
        OUTPUT_TOKEN_BUDGET_EXCEEDED: "模型达到输出 Token 上限（普通正文截断）",
        MODEL_OUTPUT_TRUNCATED: "模型正文输出被截断",
        INVALID_JSON: "模型响应不是有效 JSON",
        MODEL_RESPONSE_CONTRACT_INVALID: "模型响应未满足结构化契约要求",
        CONTEXT_LENGTH_EXCEEDED: "请求超过模型上下文长度限制",
        CANCELLED: "用户已取消本次生成",
        DEADLINE_EXCEEDED: "本次生成的总截止时间已耗尽",
        AUTHENTICATION_FAILED: "认证失败（HTTP 401）",
        PERMISSION_DENIED: "权限失败（HTTP 403）",
        INVALID_REQUEST: "请求参数或配置错误（HTTP 400）",
        SCHEMA_INVALID: "响应 Schema 或校验失败",
        CANON_CONFLICT: "Canon 硬约束冲突",
        FROZEN_SPEC_INVALID: "Frozen Spec 校验失败",
        ENUM_OR_BUSINESS_STATE_INVALID: "非法枚举或业务状态错误",
        USER_HARD_REQUIREMENT_CONFLICT: "与用户硬性要求冲突",
        TASTE_GUARD_WARNING: "TasteGuard 审美或设计告警",
        CONTENT_SAFETY_REFUSAL: "内容安全或合规拒绝",
        BUDGET_EXHAUSTED: "已超过费用或调用预算",
        COOLDOWN_ACTIVE: "主模型处于短期故障冷却中",
        UNKNOWN_FAILURE: "未知失败",
    }
)

# Conservative known context capacities for the conditional context-limit case.
# Unknown models never become context-limit failover candidates.
KNOWN_MODEL_CONTEXT_TOKENS: Mapping[str, int] = MappingProxyType(
    {
        "deepseek-v4-pro": 128_000,
        "deepseek-v4-flash": 128_000,
        "deepseek-reasoner": 128_000,
        "deepseek-chat": 128_000,
        "deepseek-flash": 128_000,
        "gpt-5": 400_000,
        "gpt-5-mini": 400_000,
        "gpt-5-nano": 400_000,
        "o1": 200_000,
        "o3": 200_000,
        "o4-mini": 200_000,
    }
)


def normalize_failover_mode(value: object) -> str:
    if value is None:
        return DEFAULT_FAILOVER_MODE
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in FAILOVER_MODES:
            return normalized
    raise ValueError("failover mode must be off, auto, or confirm")


def normalize_failover_triggers(value: object) -> dict[str, bool]:
    """Return a complete trigger map, rejecting unknown or non-boolean values."""

    result = dict(DEFAULT_FAILOVER_TRIGGERS)
    if value is None:
        return result
    if not isinstance(value, Mapping):
        raise ValueError("failover triggers must be a mapping")
    for raw_key, raw_value in value.items():
        if not isinstance(raw_key, str) or raw_key not in TRIGGER_SETTING_KEYS:
            raise ValueError("failover trigger key is invalid")
        if not isinstance(raw_value, bool):
            raise ValueError("failover trigger values must be boolean")
        result[raw_key] = raw_value
    return result


def failover_cost_notice() -> str:
    return (
        "启用自动切换后，主模型失败产生的费用可能仍然存在，"
        "备用模型会产生额外调用费用。"
    )


@dataclass(frozen=True)
class FailureClassification:
    trigger: str
    category: FailureCategory
    provider_fault: bool
    summary: str
    details: Mapping[str, Any] = field(default_factory=dict)

    @property
    def auto_eligible(self) -> bool:
        return self.category is FailureCategory.AUTO

    @property
    def conditional(self) -> bool:
        return self.category is FailureCategory.CONDITIONAL

    @property
    def never_auto(self) -> bool:
        return self.category is FailureCategory.NEVER

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger": self.trigger,
            "category": self.category.value,
            "provider_fault": self.provider_fault,
            "summary": self.summary,
            "details": dict(self.details),
        }


def _audit_for_error(error: BaseException) -> ModelInvocationAudit | None:
    audit = getattr(error, "audit", None)
    if isinstance(audit, ModelInvocationAudit):
        return audit
    invocations = getattr(error, "model_invocations", ())
    if isinstance(invocations, (list, tuple)):
        for item in reversed(invocations):
            if isinstance(item, ModelInvocationAudit):
                return item
    return None


def _classification(
    trigger: str,
    category: FailureCategory,
    *,
    provider_fault: bool,
    details: Mapping[str, Any] | None = None,
) -> FailureClassification:
    return FailureClassification(
        trigger=trigger,
        category=category,
        provider_fault=provider_fault,
        summary=TRIGGER_LABELS.get(trigger, TRIGGER_LABELS[UNKNOWN_FAILURE]),
        details=MappingProxyType(dict(details or {})),
    )


def _http_trigger(status_code: int | None) -> str | None:
    if status_code in {500, 502, 503, 504}:
        return f"PROVIDER_HTTP_{status_code}"
    return None


def classify_provider_failure(
    error: BaseException,
    *,
    failure_reason: str | None = None,
) -> FailureClassification:
    """Classify one structured failure for the failover matrix.

    Classification uses exception types, typed attributes and sanitized audit
    fields only. It never inspects exception message prose for paid-call
    decisions.
    """

    audit = _audit_for_error(error)
    status_code = None
    for candidate in (
        getattr(audit, "upstream_status", None) if audit is not None else None,
        getattr(error, "status_code", None),
        getattr(error, "provider_status_code", None),
    ):
        if isinstance(candidate, int) and not isinstance(candidate, bool) and 100 <= candidate <= 599:
            status_code = candidate
            break
    base_details: dict[str, Any] = {}
    if status_code is not None:
        base_details["http_status"] = status_code
    if audit is not None:
        if audit.timeout_classification:
            base_details["timeout_classification"] = audit.timeout_classification
        if audit.retry_stop_reason:
            base_details["retry_stop_reason"] = audit.retry_stop_reason
        if audit.rate_limit_category:
            base_details["rate_limit_category"] = audit.rate_limit_category
        if audit.retry_after_seconds is not None:
            base_details["retry_after_seconds"] = audit.retry_after_seconds

    if isinstance(error, (ModelCancelledError,)) or type(error).__name__ == "InvocationCancelledError":
        return _classification(CANCELLED, FailureCategory.NEVER, provider_fault=False, details=base_details)
    if isinstance(error, (ModelDeadlineExceededError,)) or type(error).__name__ == "DeadlineExceededError":
        return _classification(DEADLINE_EXCEEDED, FailureCategory.NEVER, provider_fault=False, details=base_details)
    if isinstance(error, ModelAuthenticationError) or status_code == 401:
        return _classification(
            AUTHENTICATION_FAILED, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if status_code == 403:
        return _classification(
            PERMISSION_DENIED, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if status_code in {400, 404, 422} and not isinstance(error, ModelContextLimitError):
        return _classification(
            INVALID_REQUEST, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if isinstance(error, ModelCallBudgetExhaustedError):
        return _classification(
            BUDGET_EXHAUSTED, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if isinstance(error, ModelConfigurationError):
        return _classification(
            INVALID_REQUEST, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if isinstance(error, ModelCapabilityError):
        return _classification(
            INVALID_REQUEST, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if isinstance(error, ModelRefusalError):
        return _classification(
            CONTENT_SAFETY_REFUSAL, FailureCategory.NEVER, provider_fault=False, details=base_details
        )
    if isinstance(error, ModelContextLimitError):
        details = dict(base_details)
        usage = audit.usage if audit is not None else None
        if usage is not None and usage.input_tokens is not None:
            details["estimated_input_tokens"] = usage.input_tokens
        return _classification(
            CONTEXT_LENGTH_EXCEEDED,
            FailureCategory.CONDITIONAL,
            provider_fault=False,
            details=details,
        )
    if isinstance(error, ModelMalformedResponseError):
        details = dict(base_details)
        details["reason_code"] = getattr(error, "reason_code", "MALFORMED_RESPONSE")
        return _classification(
            INVALID_JSON,
            FailureCategory.CONDITIONAL,
            provider_fault=False,
            details=details,
        )
    if isinstance(error, ModelReasoningBudgetExhaustedError) or (
        isinstance(error, ModelOutputTruncatedError)
        and bool(getattr(error, "reasoning_budget_exhausted", False))
    ):
        details = dict(base_details)
        details["finish_reason"] = getattr(error, "finish_reason", "length") or "length"
        details["output_token_budget"] = getattr(error, "output_token_budget", None)
        details["reasoning_tokens"] = getattr(error, "reasoning_tokens", None)
        details["visible_output_tokens"] = getattr(error, "visible_output_tokens", 0)
        return _classification(
            REASONING_BUDGET_EXHAUSTED,
            FailureCategory.AUTO,
            provider_fault=True,
            details=details,
        )
    if isinstance(error, ModelOutputTruncatedError):
        details = dict(base_details)
        details["finish_reason"] = getattr(error, "finish_reason", "length") or "length"
        details["output_token_budget"] = getattr(error, "output_token_budget", None)
        details["reasoning_tokens"] = getattr(error, "reasoning_tokens", None)
        details["visible_output_tokens"] = getattr(error, "visible_output_tokens", None)
        details["reasoning_dominant_truncation"] = bool(
            getattr(error, "reasoning_dominant_truncation", False)
        )
        return _classification(
            OUTPUT_TOKEN_BUDGET_EXCEEDED,
            FailureCategory.CONDITIONAL,
            provider_fault=False,
            details=details,
        )
    if isinstance(error, ModelTimeoutError):
        timeout_kind = (
            audit.timeout_classification
            if audit is not None and audit.timeout_classification
            else base_details.get("timeout_classification")
        )
        stop_reason = audit.retry_stop_reason if audit is not None else None
        if timeout_kind == "CONNECT_TIMEOUT":
            return _classification(
                PROVIDER_CONNECTION_FAILURE,
                FailureCategory.AUTO,
                provider_fault=True,
                details=base_details,
            )
        if stop_reason == "FULL_ATTEMPT_TIMEOUT":
            return _classification(
                FULL_ATTEMPT_TIMEOUT,
                FailureCategory.AUTO,
                provider_fault=True,
                details=base_details,
            )
        return _classification(
            PROVIDER_READ_TIMEOUT,
            FailureCategory.AUTO,
            provider_fault=True,
            details=base_details,
        )
    if isinstance(error, ModelRateLimitError):
        category = normalize_rate_limit_category(
            (audit.rate_limit_category if audit is not None else None)
            or getattr(error, "rate_limit_category", None)
        )
        details = dict(base_details)
        if category:
            details["rate_limit_category"] = category
        if category == "QUOTA_EXHAUSTED":
            return _classification(
                QUOTA_EXHAUSTED,
                FailureCategory.CONDITIONAL,
                provider_fault=False,
                details=details,
            )
        if category == "INSUFFICIENT_BALANCE":
            return _classification(
                INSUFFICIENT_BALANCE,
                FailureCategory.CONDITIONAL,
                provider_fault=False,
                details=details,
            )
        if category in {"PROVIDER_CAPACITY_LIMIT", "CONCURRENCY_LIMIT"}:
            return _classification(
                PROVIDER_CAPACITY_LIMIT,
                FailureCategory.AUTO,
                provider_fault=True,
                details=details,
            )
        return _classification(
            PROVIDER_RATE_LIMITED,
            FailureCategory.AUTO,
            provider_fault=True,
            details=details,
        )
    if isinstance(error, ModelUnavailableError):
        http_trigger = _http_trigger(status_code)
        return _classification(
            http_trigger or PROVIDER_UNAVAILABLE,
            FailureCategory.AUTO,
            provider_fault=True,
            details=base_details,
        )
    if isinstance(error, ModelProviderError):
        http_trigger = _http_trigger(status_code)
        if http_trigger is not None:
            return _classification(
                http_trigger,
                FailureCategory.AUTO,
                provider_fault=True,
                details=base_details,
            )
        outcome = audit.outcome if audit is not None else None
        if outcome == "network":
            return _classification(
                PROVIDER_CONNECTION_FAILURE,
                FailureCategory.AUTO,
                provider_fault=True,
                details=base_details,
            )
        if outcome == "unavailable":
            return _classification(
                PROVIDER_UNAVAILABLE,
                FailureCategory.AUTO,
                provider_fault=True,
                details=base_details,
            )
        if outcome == "rate_limit":
            return classify_provider_failure(
                ModelRateLimitError(
                    "rate limit",
                    rate_limit_category=audit.rate_limit_category if audit else None,
                )
            )
        if outcome == "timeout":
            return _classification(
                FULL_ATTEMPT_TIMEOUT
                if (audit is not None and audit.retry_stop_reason == "FULL_ATTEMPT_TIMEOUT")
                else PROVIDER_READ_TIMEOUT,
                FailureCategory.AUTO,
                provider_fault=True,
                details=base_details,
            )
        if outcome in {"output_truncated", "reasoning_budget_exhausted"}:
            return _classification(
                REASONING_BUDGET_EXHAUSTED
                if outcome == "reasoning_budget_exhausted"
                else OUTPUT_TOKEN_BUDGET_EXCEEDED,
                FailureCategory.AUTO
                if outcome == "reasoning_budget_exhausted"
                else FailureCategory.CONDITIONAL,
                provider_fault=outcome == "reasoning_budget_exhausted",
                details=base_details,
            )
        return _classification(
            PROVIDER_UNAVAILABLE,
            FailureCategory.AUTO,
            provider_fault=True,
            details=base_details,
        )
    if isinstance(error, AgentError):
        details = dict(base_details)
        name = type(error).__name__
        if "Canon" in name:
            return _classification(CANON_CONFLICT, FailureCategory.NEVER, provider_fault=False, details=details)
        if "Spec" in name:
            return _classification(FROZEN_SPEC_INVALID, FailureCategory.NEVER, provider_fault=False, details=details)
        return _classification(SCHEMA_INVALID, FailureCategory.NEVER, provider_fault=False, details=details)

    error_name = type(error).__name__
    if "Canon" in error_name:
        return _classification(
            CANON_CONFLICT,
            FailureCategory.NEVER,
            provider_fault=False,
            details=base_details,
        )
    if error_name in {"GenerationSpecFreezeError", "FinalizationInputError"} or "Spec" in error_name:
        return _classification(
            FROZEN_SPEC_INVALID,
            FailureCategory.NEVER,
            provider_fault=False,
            details=base_details,
        )
    if error_name in {
        "CharacterConceptV2Error",
        "CharacterPlannerV1Error",
        "NamingDesignError",
    }:
        response_format = getattr(error, "response_format", None)
        if isinstance(response_format, str) and response_format and audit is not None:
            details = dict(base_details)
            details["response_contract"] = response_format
            reason_code = getattr(error, "reason_code", None)
            if isinstance(reason_code, str) and reason_code:
                details["reason_code"] = reason_code
            contract_diag = getattr(error, "contract_diagnostics", None)
            if isinstance(contract_diag, Mapping):
                contract_reason = contract_diag.get("contract_reason")
                if isinstance(contract_reason, str) and contract_reason:
                    details["contract_reason"] = contract_reason
            return _classification(
                MODEL_RESPONSE_CONTRACT_INVALID,
                FailureCategory.CONDITIONAL,
                provider_fault=False,
                details=details,
            )
        return _classification(
            SCHEMA_INVALID,
            FailureCategory.NEVER,
            provider_fault=False,
            details=base_details,
        )
    return _classification(UNKNOWN_FAILURE, FailureCategory.NEVER, provider_fault=False, details=base_details)


def trigger_setting_key(trigger: str) -> str | None:
    return TRIGGER_TO_SETTING.get(trigger)


def trigger_label(trigger: str | None) -> str:
    if not trigger:
        return ""
    return TRIGGER_LABELS.get(trigger, trigger)


@dataclass(frozen=True)
class FailoverEvaluation:
    allowed: bool
    requires_confirmation: bool
    trigger: str
    category: FailureCategory
    reason_code: str
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)


def evaluate_failover(
    classification: FailureClassification,
    *,
    mode: str,
    triggers: Mapping[str, bool] | None,
    fallback_available: bool,
    fallback_route_distinct: bool,
    stage: str | None = None,
    failed_output_budget: int | None = None,
    fallback_output_budget: int | None = None,
    estimated_input_tokens: int | None = None,
    fallback_context_limit: int | None = None,
    deadline_remaining_seconds: float | None = None,
    cancelled: bool = False,
) -> FailoverEvaluation:
    """Decide whether one classified failure may switch to fallback."""

    normalized_mode = str(mode or "off").strip().lower()
    trigger = classification.trigger
    if cancelled:
        return FailoverEvaluation(
            False, False, CANCELLED, FailureCategory.NEVER,
            "CANCELLED", "用户已取消本次生成，不会调用备用模型。",
        )
    if deadline_remaining_seconds is not None and deadline_remaining_seconds <= 1.0:
        return FailoverEvaluation(
            False, False, DEADLINE_EXCEEDED, FailureCategory.NEVER,
            "INSUFFICIENT_DEADLINE", "本次生成的总截止时间不足，未调用备用模型。",
        )
    if normalized_mode not in {FailoverMode.AUTO.value, FailoverMode.CONFIRM.value}:
        return FailoverEvaluation(
            False, False, trigger, classification.category,
            "FAILOVER_DISABLED", "未启用故障切换。",
        )
    if not fallback_available:
        return FailoverEvaluation(
            False, False, trigger, classification.category,
            "NO_FALLBACK_CONFIGURED", "未配置可用的备用模型。",
        )
    if not fallback_route_distinct:
        return FailoverEvaluation(
            False, False, trigger, classification.category,
            "FALLBACK_ROUTE_NOT_DISTINCT",
            "备用模型与主模型解析到完全相同的实际路由，不能切换。",
        )
    if classification.never_auto:
        return FailoverEvaluation(
            False, False, trigger, classification.category,
            "TRIGGER_NEVER_AUTO",
            f"{classification.summary}；该故障类型不允许通过备用模型自动绕过。",
        )
    configured = normalize_failover_triggers(triggers)
    key = trigger_setting_key(trigger)
    if key is None or not configured.get(key, False):
        return FailoverEvaluation(
            False, False, trigger, classification.category,
            "TRIGGER_NOT_AUTHORIZED",
            f"{classification.summary}；当前配置未授权此类故障自动切换。",
        )
    if classification.conditional:
        if trigger in {OUTPUT_TOKEN_BUDGET_EXCEEDED, MODEL_OUTPUT_TRUNCATED}:
            if (
                failed_output_budget is not None
                and fallback_output_budget is not None
                and failed_output_budget == fallback_output_budget
            ):
                return FailoverEvaluation(
                    False, False, trigger, classification.category,
                    "NO_DISTINCT_FALLBACK_BUDGET",
                    "备用模型将使用相同的输出预算，不能机械重试普通正文截断。",
                    {"failed_output_budget": failed_output_budget, "fallback_output_budget": fallback_output_budget},
                )
        if trigger == CONTEXT_LENGTH_EXCEEDED:
            if (
                estimated_input_tokens is None
                or fallback_context_limit is None
                or fallback_context_limit <= estimated_input_tokens
            ):
                return FailoverEvaluation(
                    False, False, trigger, classification.category,
                    "FALLBACK_CONTEXT_UNVERIFIED",
                    "尚无法确认备用模型能够容纳当前请求，未自动切换。",
                    {
                        "estimated_input_tokens": estimated_input_tokens,
                        "fallback_context_limit": fallback_context_limit,
                    },
                )
    requires_confirmation = normalized_mode == FailoverMode.CONFIRM.value
    details = {
        "trigger": trigger,
        "category": classification.category.value,
        "stage": stage,
        "reason_code": "FAILOVER_CONFIRMATION_REQUIRED" if requires_confirmation else "FAILOVER_ALLOWED",
    }
    return FailoverEvaluation(
        True,
        requires_confirmation,
        trigger,
        classification.category,
        "FAILOVER_CONFIRMATION_REQUIRED" if requires_confirmation else "FAILOVER_ALLOWED",
        classification.summary,
        details,
    )


def _normalize_endpoint(base_url: str | None) -> str:
    if not base_url:
        return ""
    try:
        parsed = urlsplit(base_url.strip())
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
    except ValueError:
        return base_url.strip().rstrip("/")
    return f"{scheme}://{netloc}{path}"


def route_identity_key(
    *,
    provider: str | None,
    model: str | None,
    base_url: str | None,
    config_identity: str | None = None,
) -> str:
    """Non-secret isolation key for cooldown state."""

    payload = {
        "provider": (provider or "").strip().lower(),
        "model": (model or "").strip(),
        "endpoint": _normalize_endpoint(base_url),
        "config": (config_identity or "").strip(),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class CooldownSnapshot:
    route_key: str
    trigger: str
    remaining_seconds: float
    consecutive_failures: int
    http_status: int | None = None
    rate_limit_category: str | None = None
    timeout_classification: str | None = None

    @property
    def reason(self) -> str:
        summary = TRIGGER_LABELS.get(self.trigger, TRIGGER_LABELS[UNKNOWN_FAILURE])
        return f"{summary}；冷却剩余 {max(0, int(self.remaining_seconds + 0.999))} 秒"


class ProviderCooldownRegistry:
    """Process-local, bounded failure cooldown isolated by actual route."""

    _WINDOWS: Mapping[str, float] = MappingProxyType(
        {
            REASONING_BUDGET_EXHAUSTED: 120.0,
            FULL_ATTEMPT_TIMEOUT: 120.0,
            PROVIDER_READ_TIMEOUT: 120.0,
            PROVIDER_RATE_LIMITED: 60.0,
            PROVIDER_CAPACITY_LIMIT: 60.0,
            PROVIDER_CONNECTION_FAILURE: 30.0,
            PROVIDER_UNAVAILABLE: 30.0,
            PROVIDER_HTTP_500: 30.0,
            PROVIDER_HTTP_502: 30.0,
            PROVIDER_HTTP_503: 30.0,
            PROVIDER_HTTP_504: 30.0,
            QUOTA_EXHAUSTED: 300.0,
            INSUFFICIENT_BALANCE: 300.0,
        }
    )
    _IMMEDIATE_TRIGGERS = frozenset(
        {
            REASONING_BUDGET_EXHAUSTED,
            FULL_ATTEMPT_TIMEOUT,
            PROVIDER_READ_TIMEOUT,
            QUOTA_EXHAUSTED,
            INSUFFICIENT_BALANCE,
        }
    )

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        failure_threshold: int = 2,
        max_entries: int = 128,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("cooldown failure threshold must be positive")
        self._clock = clock
        self.failure_threshold = failure_threshold
        self.max_entries = max_entries
        self._lock = threading.RLock()
        self._consecutive: OrderedDict[str, int] = OrderedDict()
        self._cooldowns: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def _purge_locked(self, now: float) -> None:
        expired = [
            key
            for key, entry in self._cooldowns.items()
            if now >= float(entry["expires_at"])
        ]
        for key in expired:
            self._cooldowns.pop(key, None)

    def record_success(self, route_key: str) -> None:
        with self._lock:
            self._purge_locked(self._clock())
            self._consecutive.pop(route_key, None)
            self._cooldowns.pop(route_key, None)

    def record_failure(
        self,
        route_key: str,
        classification: FailureClassification,
    ) -> CooldownSnapshot | None:
        if not classification.provider_fault:
            return None
        details = classification.details
        trigger = classification.trigger
        retry_after = details.get("retry_after_seconds")
        if (
            trigger in {PROVIDER_RATE_LIMITED, PROVIDER_CAPACITY_LIMIT}
            and isinstance(retry_after, (int, float))
            and not isinstance(retry_after, bool)
            and retry_after > 0
        ):
            window = float(retry_after)
            immediate = True
        else:
            window = float(self._WINDOWS.get(trigger, 30.0))
            immediate = trigger in self._IMMEDIATE_TRIGGERS or trigger in {
                PROVIDER_RATE_LIMITED,
                PROVIDER_CAPACITY_LIMIT,
            }
        with self._lock:
            now = self._clock()
            self._purge_locked(now)
            count = self._consecutive.get(route_key, 0) + 1
            self._consecutive[route_key] = count
            self._consecutive.move_to_end(route_key)
            while len(self._consecutive) > self.max_entries:
                evicted, _ = self._consecutive.popitem(last=False)
                self._cooldowns.pop(evicted, None)
            if immediate and trigger not in {PROVIDER_RATE_LIMITED, PROVIDER_CAPACITY_LIMIT}:
                # Long timeout/reasoning exhaustion freezes the route immediately.
                pass
            elif trigger in {PROVIDER_RATE_LIMITED, PROVIDER_CAPACITY_LIMIT}:
                if not (
                    isinstance(retry_after, (int, float))
                    and not isinstance(retry_after, bool)
                    and retry_after > 0
                ) and count < self.failure_threshold:
                    return None
            elif count < self.failure_threshold:
                return None
            expires_at = now + window
            self._cooldowns[route_key] = {
                "trigger": trigger,
                "expires_at": expires_at,
                "consecutive_failures": count,
                "http_status": details.get("http_status"),
                "rate_limit_category": details.get("rate_limit_category"),
                "timeout_classification": details.get("timeout_classification"),
            }
            self._cooldowns.move_to_end(route_key)
            while len(self._cooldowns) > self.max_entries:
                evicted, _ = self._cooldowns.popitem(last=False)
                self._consecutive.pop(evicted, None)
            return self._snapshot_locked(route_key, self._cooldowns[route_key])

    def _snapshot_locked(self, route_key: str, entry: Mapping[str, Any]) -> CooldownSnapshot:
        remaining = max(0.0, float(entry["expires_at"]) - self._clock())
        return CooldownSnapshot(
            route_key=route_key,
            trigger=str(entry["trigger"]),
            remaining_seconds=remaining,
            consecutive_failures=int(entry.get("consecutive_failures", 1)),
            http_status=entry.get("http_status"),
            rate_limit_category=entry.get("rate_limit_category"),
            timeout_classification=entry.get("timeout_classification"),
        )

    def active(self, route_key: str) -> CooldownSnapshot | None:
        with self._lock:
            now = self._clock()
            self._purge_locked(now)
            entry = self._cooldowns.get(route_key)
            if entry is None:
                return None
            return self._snapshot_locked(route_key, entry)

    def clear(self, route_key: str | None = None) -> None:
        with self._lock:
            if route_key is None:
                self._cooldowns.clear()
                self._consecutive.clear()
                return
            self._cooldowns.pop(route_key, None)
            self._consecutive.pop(route_key, None)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            self._purge_locked(self._clock())
            return [
                {
                    "route_key": key,
                    "trigger": entry["trigger"],
                    "remaining_seconds": max(
                        0.0, float(entry["expires_at"]) - self._clock()
                    ),
                    "consecutive_failures": entry.get("consecutive_failures", 1),
                }
                for key, entry in self._cooldowns.items()
            ]


@dataclass(frozen=True)
class RouteAuditMetadata:
    logical_stage: str | None = None
    route_role: str | None = "PRIMARY"
    failover_trigger: str | None = None
    failover_count: int | None = 0
    original_provider: str | None = None
    original_model: str | None = None
    resumed_from_checkpoint: bool | None = None


_CURRENT_ROUTE_METADATA: contextvars.ContextVar[RouteAuditMetadata | None] = (
    contextvars.ContextVar("provider_route_audit_metadata", default=None)
)


def current_route_audit_metadata() -> RouteAuditMetadata | None:
    return _CURRENT_ROUTE_METADATA.get()


class route_audit_scope:
    """Bind route/failover audit metadata around one provider invocation."""

    def __init__(self, metadata: RouteAuditMetadata) -> None:
        self._metadata = metadata
        self._token: contextvars.Token[RouteAuditMetadata | None] | None = None

    def __enter__(self) -> RouteAuditMetadata:
        self._token = _CURRENT_ROUTE_METADATA.set(self._metadata)
        return self._metadata

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        if self._token is not None:
            _CURRENT_ROUTE_METADATA.reset(self._token)
            self._token = None


def apply_route_metadata(
    audit: ModelInvocationAudit,
    metadata: RouteAuditMetadata | None,
) -> ModelInvocationAudit:
    if metadata is None:
        return audit
    from dataclasses import replace

    updates: dict[str, Any] = {}
    if audit.logical_stage is None:
        updates["logical_stage"] = metadata.logical_stage
    if audit.route_role is None:
        updates["route_role"] = metadata.route_role
    if audit.failover_trigger is None:
        updates["failover_trigger"] = metadata.failover_trigger
    if audit.failover_count is None:
        updates["failover_count"] = metadata.failover_count
    if audit.original_provider is None:
        updates["original_provider"] = metadata.original_provider
    if audit.original_model is None:
        updates["original_model"] = metadata.original_model
    if audit.resumed_from_checkpoint is None:
        updates["resumed_from_checkpoint"] = metadata.resumed_from_checkpoint
    if audit.attempt_index is None:
        updates["attempt_index"] = audit.logical_invocation_index or (
            audit.attempts[0].attempt_number if audit.attempts else 1
        )
    return replace(audit, **updates) if updates else audit


@dataclass(frozen=True)
class PendingCharacterFailover:
    request_id: str
    failed_stage: str
    trigger: str
    request_metadata: Mapping[str, Any]
    primary_provider: str | None
    primary_model: str | None
    fallback_provider: str | None
    fallback_model: str | None
    fallback_config_fingerprint: str | None
    primary_failure_code: str | None = None
    primary_summary: str | None = None
    checkpoint_stage: str | None = None
    primary_invocations: tuple[ModelInvocationAudit, ...] = ()
    expires_at: float = 0.0
    source_job_id: str | None = None


class FailoverConfirmationStore:
    """Bounded TTL store for explicit CONFIRM-mode fallback requests."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 900.0,
        max_entries: int = 32,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_entries < 1:
            raise ValueError("confirmation store bounds must be positive")
        self.ttl_seconds = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, PendingCharacterFailover] = OrderedDict()
        self._claims: dict[str, str] = {}
        self._queued: set[str] = set()

    def _remove_locked(self, request_id: str) -> PendingCharacterFailover | None:
        self._claims.pop(request_id, None)
        self._queued.discard(request_id)
        return self._entries.pop(request_id, None)

    def _purge_locked(self, now: float) -> None:
        expired = [key for key, item in self._entries.items() if now >= item.expires_at]
        for key in expired:
            self._remove_locked(key)

    def put(self, pending: PendingCharacterFailover) -> PendingCharacterFailover:
        with self._lock:
            now = self._clock()
            self._purge_locked(now)
            value = PendingCharacterFailover(
                **{
                    **pending.__dict__,
                    "request_metadata": MappingProxyType(dict(pending.request_metadata)),
                    "expires_at": pending.expires_at or (now + self.ttl_seconds),
                }
            )
            self._remove_locked(value.request_id)
            self._entries[value.request_id] = value
            while len(self._entries) > self.max_entries:
                self._remove_locked(next(iter(self._entries)))
            return value

    def get(self, request_id: str) -> PendingCharacterFailover | None:
        with self._lock:
            self._purge_locked(self._clock())
            if request_id in self._queued:
                return None
            return self._entries.get(request_id)

    def pop(self, request_id: str) -> PendingCharacterFailover | None:
        with self._lock:
            self._purge_locked(self._clock())
            return self._remove_locked(request_id)

    def claim(self, pending: PendingCharacterFailover, claim_id: str) -> bool:
        """Reserve this exact generation for one submission, without holding a lock across I/O."""
        with self._lock:
            key = pending.request_id
            # put() always creates a new immutable object, even for identical input.
            if self.get(key) is not pending or key in self._claims:
                return False
            self._claims[key] = claim_id
            return True

    def rollback(self, pending: PendingCharacterFailover, claim_id: str) -> bool:
        """Only the current submitter may make this generation available again."""
        with self._lock:
            key = pending.request_id
            if self.get(key) is not pending or self._claims.get(key) != claim_id:
                return False
            del self._claims[key]
            return True

    def commit(self, pending: PendingCharacterFailover, claim_id: str) -> bool:
        """Consume the reservation without touching a replacement or expired record."""
        with self._lock:
            key = pending.request_id
            if self.get(key) is not pending or self._claims.get(key) != claim_id:
                return False
            if pending.checkpoint_stage is None:
                # With no checkpoint there is no other owner to check at worker start.
                # Hide the consumed record, retaining the same TTL and capacity bounds.
                self._queued.add(key)
            else:
                self._remove_locked(key)
            return True

    def start_without_checkpoint(self, request_id: str, job_id: str) -> bool:
        """The worker may run before submit returns, or after a newer request replaced it."""
        with self._lock:
            self._purge_locked(self._clock())
            if self._claims.get(request_id) != job_id:
                return False
            self._remove_locked(request_id)
            return True

    def dismiss(self, request_id: str, source_job_id: str | None) -> bool:
        """Dismiss only an unclaimed confirmation belonging to the failed execution."""
        with self._lock:
            pending = self.get(request_id)
            if pending is None or pending.source_job_id != source_job_id or request_id in self._claims:
                return False
            self._remove_locked(request_id)
            return True

    def delete(self, request_id: str) -> None:
        with self._lock:
            self._remove_locked(request_id)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._claims.clear()
            self._queued.clear()

    def __len__(self) -> int:
        with self._lock:
            self._purge_locked(self._clock())
            return len(self._entries) - len(self._queued)


__all__ = [
    "AUTO_TRIGGERS",
    "BUDGET_EXHAUSTED",
    "CANCELLED",
    "CANON_CONFLICT",
    "CONDITIONAL_TRIGGERS",
    "CONTEXT_LENGTH_EXCEEDED",
    "CONTENT_SAFETY_REFUSAL",
    "COOLDOWN_ACTIVE",
    "DEFAULT_FAILOVER_MODE",
    "DEFAULT_FAILOVER_TRIGGERS",
    "DEADLINE_EXCEEDED",
    "ENUM_OR_BUSINESS_STATE_INVALID",
    "FAILOVER_MODES",
    "FULL_ATTEMPT_TIMEOUT",
    "FROZEN_SPEC_INVALID",
    "FailureCategory",
    "FailureClassification",
    "FailoverConfirmationStore",
    "FailoverEvaluation",
    "FailoverMode",
    "HTTP_5XX_TRIGGERS",
    "INVALID_JSON",
    "INVALID_REQUEST",
    "KNOWN_MODEL_CONTEXT_TOKENS",
    "MODEL_OUTPUT_TRUNCATED",
    "MODEL_RESPONSE_CONTRACT_INVALID",
    "NEVER_TRIGGERS",
    "OUTPUT_TOKEN_BUDGET_EXCEEDED",
    "PROVIDER_CAPACITY_LIMIT",
    "PROVIDER_CONNECTION_FAILURE",
    "PROVIDER_HTTP_500",
    "PROVIDER_HTTP_502",
    "PROVIDER_HTTP_503",
    "PROVIDER_HTTP_504",
    "PROVIDER_RATE_LIMITED",
    "PROVIDER_READ_TIMEOUT",
    "PROVIDER_UNAVAILABLE",
    "PendingCharacterFailover",
    "ProviderCooldownRegistry",
    "QUOTA_EXHAUSTED",
    "REASONING_BUDGET_EXHAUSTED",
    "RouteAuditMetadata",
    "SCHEMA_INVALID",
    "TASTE_GUARD_WARNING",
    "TRIGGER_LABELS",
    "TRIGGER_SETTING_KEYS",
    "TRIGGER_TO_SETTING",
    "UNKNOWN_FAILURE",
    "USER_HARD_REQUIREMENT_CONFLICT",
    "AUTHENTICATION_FAILED",
    "INSUFFICIENT_BALANCE",
    "PERMISSION_DENIED",
    "apply_route_metadata",
    "classify_provider_failure",
    "current_route_audit_metadata",
    "evaluate_failover",
    "failover_cost_notice",
    "normalize_failover_mode",
    "normalize_failover_triggers",
    "route_audit_scope",
    "route_identity_key",
    "trigger_label",
    "trigger_setting_key",
]
