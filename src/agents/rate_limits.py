"""Safe provider rate-limit evidence parsing and classification.

Only structured scalars (error type/code/param and Retry-After) are inspected.
Raw provider messages, response bodies, credentials, and headers are never
retained or logged here.
"""

from __future__ import annotations

import math
import re
import time
from datetime import timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import Any, Mapping

MAX_RETRY_AFTER_SECONDS = 86_400.0


class RateLimitCategory(str, Enum):
    REQUEST_RATE_LIMIT = "REQUEST_RATE_LIMIT"
    TOKEN_RATE_LIMIT = "TOKEN_RATE_LIMIT"
    CONCURRENCY_LIMIT = "CONCURRENCY_LIMIT"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
    PROVIDER_CAPACITY_LIMIT = "PROVIDER_CAPACITY_LIMIT"
    UNKNOWN_RATE_LIMIT = "UNKNOWN_RATE_LIMIT"


RATE_LIMIT_CATEGORIES = frozenset(category.value for category in RateLimitCategory)
NON_RETRYABLE_RATE_LIMIT_CATEGORIES = frozenset(
    {
        RateLimitCategory.QUOTA_EXHAUSTED.value,
        RateLimitCategory.INSUFFICIENT_BALANCE.value,
    }
)

_RATE_LIMIT_MESSAGES: Mapping[str, str] = {
    RateLimitCategory.REQUEST_RATE_LIMIT.value: (
        "模型服务触发请求频率限流，请稍后重试。"
    ),
    RateLimitCategory.TOKEN_RATE_LIMIT.value: (
        "模型服务触发 Token 速率限流，请稍后重试。"
    ),
    RateLimitCategory.CONCURRENCY_LIMIT.value: (
        "模型服务当前并发请求过多，请稍后重试。"
    ),
    RateLimitCategory.QUOTA_EXHAUSTED.value: (
        "模型服务额度已用尽，请检查账户额度或补充额度后再试。"
    ),
    RateLimitCategory.INSUFFICIENT_BALANCE.value: (
        "模型服务账户余额不足，请充值或更换已配置凭据后再试。"
    ),
    RateLimitCategory.PROVIDER_CAPACITY_LIMIT.value: (
        "模型服务当前容量不足或过载，请稍后重试。"
    ),
    RateLimitCategory.UNKNOWN_RATE_LIMIT.value: (
        "模型服务触发限流，请稍后重试。"
    ),
}

_BALANCE_EVIDENCE = (
    "insufficient_balance",
    "insufficient_balance_or_quota",
    "insufficient_funds",
    "insufficient_credits",
    "insufficient_credit",
    "balance_insufficient",
    "low_balance",
    "balance_low",
    "zero_balance",
    "negative_balance",
    "credit_balance_too_low",
    "payment_required",
    "out_of_credit",
    "out_of_credits",
)
_BALANCE_PATTERN = re.compile(
    r"(?:balance|credit|funds?).{0,24}(?:insufficient|low|zero|negative|exhausted|empty)"
    r"|(?:insufficient|low|zero|negative|exhausted|empty).{0,24}(?:balance|credit|funds?)"
)
_QUOTA_EVIDENCE = (
    "quota",
    "billing_hard_limit",
    "hard_limit_reached",
    "usage_limit",
    "daily_limit",
    "monthly_limit",
    "spending_limit",
    "credit_limit",
)
_CONCURRENCY_PATTERN = re.compile(
    r"concurren|parallel_request|max_parallel|in_flight|simultaneous"
    r"|active_request_limit|too_many_parallel"
)
_TOKEN_RATE_PATTERN = re.compile(
    r"(?:token|tokens).{0,24}(?:rate|limit|per_minute|per_second|per_hour|bucket|throttle)"
    r"|(?:rate|limit).{0,24}(?:token|tokens)|(?:^|_)(?:tpm|tpd)(?:_|$)"
)
_CAPACITY_PATTERN = re.compile(
    r"capacity|overload|overloaded|server_busy|provider_busy|engine_busy"
    r"|high_demand|temporarily_unavailable|model_busy"
)
_REQUEST_RATE_PATTERN = re.compile(
    r"request_rate|requests_per_|(?:^|_)(?:rpm|rps)(?:_|$)"
    r"|rate_limit|rate_limited|too_many_requests|throttl|request_limit"
    r"|too_many_request"
)


def normalize_rate_limit_category(value: Any) -> str | None:
    """Return a finite category string, or None for missing/invalid values."""

    if isinstance(value, RateLimitCategory):
        return value.value
    if not isinstance(value, str):
        return None
    normalized = value.strip().upper()
    return normalized if normalized in RATE_LIMIT_CATEGORIES else None


def is_non_retryable_rate_limit_category(value: Any) -> bool:
    category = normalize_rate_limit_category(value)
    return category in NON_RETRYABLE_RATE_LIMIT_CATEGORIES


def _normalize_evidence_value(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    # Split common camelCase forms before normalizing separators so structured
    # codes such as "insufficientBalance" remain inspectable.
    split_camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", stripped)
    normalized = re.sub(r"[^a-z0-9]+", "_", split_camel.lower()).strip("_")
    return normalized or None


def classify_rate_limit_category(
    *,
    error_code: Any = None,
    error_type: Any = None,
    error_param: Any = None,
) -> str:
    """Classify a 429 only from explicit structured provider evidence.

    Missing or unrecognized evidence stays ``UNKNOWN_RATE_LIMIT``. Generic
    rate-limit evidence never implies an account balance problem.
    """

    values = [
        part
        for part in (
            _normalize_evidence_value(error_code),
            _normalize_evidence_value(error_type),
            _normalize_evidence_value(error_param),
        )
        if part
    ]
    if not values:
        return RateLimitCategory.UNKNOWN_RATE_LIMIT.value
    evidence = " ".join(values)

    if any(pattern in evidence for pattern in _BALANCE_EVIDENCE) or _BALANCE_PATTERN.search(
        evidence
    ):
        return RateLimitCategory.INSUFFICIENT_BALANCE.value
    if any(pattern in evidence for pattern in _QUOTA_EVIDENCE):
        return RateLimitCategory.QUOTA_EXHAUSTED.value
    if _CONCURRENCY_PATTERN.search(evidence):
        return RateLimitCategory.CONCURRENCY_LIMIT.value
    if _TOKEN_RATE_PATTERN.search(evidence):
        return RateLimitCategory.TOKEN_RATE_LIMIT.value
    if _CAPACITY_PATTERN.search(evidence):
        return RateLimitCategory.PROVIDER_CAPACITY_LIMIT.value
    if _REQUEST_RATE_PATTERN.search(evidence):
        return RateLimitCategory.REQUEST_RATE_LIMIT.value
    return RateLimitCategory.UNKNOWN_RATE_LIMIT.value


def parse_retry_after(value: Any, *, now: float | None = None) -> float | None:
    """Parse Retry-After seconds or HTTP-date without accepting unsafe values.

    Missing, non-finite, negative, excessively large, or malformed values are
    ignored (``None``). An HTTP-date already in the past is a valid zero wait.
    """

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        if (
            not math.isfinite(numeric)
            or numeric < 0
            or numeric > MAX_RETRY_AFTER_SECONDS
        ):
            return None
        return numeric
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 128:
        return None
    try:
        numeric = float(text)
    except ValueError:
        numeric = None
    if numeric is not None:
        if (
            not math.isfinite(numeric)
            or numeric < 0
            or numeric > MAX_RETRY_AFTER_SECONDS
        ):
            return None
        return numeric
    try:
        parsed_date = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed_date is None:
        return None
    if parsed_date.tzinfo is None:
        parsed_date = parsed_date.replace(tzinfo=timezone.utc)
    timestamp = parsed_date.timestamp()
    if not math.isfinite(timestamp):
        return None
    current = time.time() if now is None else now
    delta = timestamp - current
    if not math.isfinite(delta):
        return None
    if delta <= 0:
        return 0.0
    if delta > MAX_RETRY_AFTER_SECONDS:
        return None
    return delta


def retry_after_from_headers(headers: Any, *, now: float | None = None) -> float | None:
    """Read only the Retry-After header from a provider response/error."""

    if headers is None:
        return None
    raw: Any = None
    try:
        getter = getattr(headers, "get", None)
        if callable(getter):
            raw = getter("retry-after")
    except Exception:  # noqa: BLE001 - untrusted SDK/header object
        raw = None
    if raw is None and isinstance(headers, Mapping):
        for name, candidate in headers.items():
            if isinstance(name, str) and name.lower() == "retry-after":
                raw = candidate
                break
    return parse_retry_after(raw, now=now)


def retry_after_from_error(error: Any, *, now: float | None = None) -> float | None:
    """Extract a safe Retry-After value from SDK error headers or structure."""

    response = getattr(error, "response", None)
    for headers in (getattr(response, "headers", None), getattr(error, "headers", None)):
        parsed = retry_after_from_headers(headers, now=now)
        if parsed is not None:
            return parsed
    direct = parse_retry_after(getattr(error, "retry_after", None), now=now)
    if direct is not None:
        return direct
    body = getattr(error, "body", None)
    if isinstance(body, Mapping):
        candidates: list[Any] = []
        nested = body.get("error")
        if isinstance(nested, Mapping):
            candidates.extend(
                nested.get(key)
                for key in ("retry_after", "retry_after_seconds")
                if key in nested
            )
        candidates.extend(
            body.get(key)
            for key in ("retry_after", "retry_after_seconds")
            if key in body
        )
        for candidate in candidates:
            parsed = parse_retry_after(candidate, now=now)
            if parsed is not None:
                return parsed
    return None


def rate_limit_reason_message(category: Any) -> str:
    normalized = normalize_rate_limit_category(category) or (
        RateLimitCategory.UNKNOWN_RATE_LIMIT.value
    )
    return _RATE_LIMIT_MESSAGES[normalized]


def format_suggested_wait(retry_after_seconds: float | None) -> str:
    if retry_after_seconds is None:
        return ""
    if retry_after_seconds <= 0:
        return "可立即重试"
    rounded = math.ceil(retry_after_seconds)
    return f"建议等待约 {rounded} 秒后重试"


def rate_limit_error_message(
    category: Any,
    *,
    retry_after_seconds: float | None = None,
) -> str:
    message = rate_limit_reason_message(category)
    suggestion = format_suggested_wait(retry_after_seconds)
    if not suggestion:
        return message
    return f"{message}{suggestion}。"


__all__ = [
    "MAX_RETRY_AFTER_SECONDS",
    "NON_RETRYABLE_RATE_LIMIT_CATEGORIES",
    "RATE_LIMIT_CATEGORIES",
    "RateLimitCategory",
    "classify_rate_limit_category",
    "format_suggested_wait",
    "is_non_retryable_rate_limit_category",
    "normalize_rate_limit_category",
    "parse_retry_after",
    "rate_limit_error_message",
    "rate_limit_reason_message",
    "retry_after_from_error",
    "retry_after_from_headers",
]
