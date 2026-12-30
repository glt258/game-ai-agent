from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal, Mapping, Protocol, Sequence

from .errors import ModelCapabilityError
from .models import ModelUsage, safe_provider_metadata
from .provider_profiles import ProviderCapabilities
from .rate_limits import (
    classify_rate_limit_category,
    is_non_retryable_rate_limit_category,
    normalize_rate_limit_category,
    parse_retry_after,
)
from .response_contracts import ResponseContract

ProviderErrorKind = Literal[
    "configuration",
    "authentication",
    "timeout",
    "rate_limit",
    "provider",
    "network",
    "unavailable",
    "malformed_response",
    "context_limit",
    "refusal",
    "cancelled",
    "deadline_exceeded",
]

class ResponseMode(str, Enum):
    TEXT = "text"
    JSON_OBJECT = "json_object"
    JSON_SCHEMA = "json_schema"


class NegotiatedResponseContract(dict[str, Any]):
    """Capability-negotiated contract consumed by a transport adapter."""

    def __init__(
        self,
        name: str,
        mode: ResponseMode,
        json_schema: Mapping[str, Any] | None = None,
    ) -> None:
        schema = deepcopy(dict(json_schema)) if json_schema is not None else None
        super().__init__(name=name, mode=mode.value, json_schema=schema)
        self.name = name
        self.mode = mode
        self.json_schema = schema


TEXT_NEGOTIATED_RESPONSE = NegotiatedResponseContract("text", ResponseMode.TEXT)


def negotiate_response_contract(
    requested: ResponseContract,
    capabilities: ProviderCapabilities,
) -> NegotiatedResponseContract:
    if not requested.strict:
        return NegotiatedResponseContract(requested.name, ResponseMode.TEXT)
    if requested.json_schema is not None and capabilities.supports_json_schema:
        return NegotiatedResponseContract(
            requested.name,
            ResponseMode.JSON_SCHEMA,
            requested.json_schema,
        )
    if capabilities.supports_json_object:
        return NegotiatedResponseContract(requested.name, ResponseMode.JSON_OBJECT)
    raise ModelCapabilityError(
        f"Provider profile cannot satisfy strict '{requested.name}' structured output: "
        "neither JSON Schema nor JSON Object mode is supported"
    )


class ProviderClientError(Exception):
    """Sanitized failure emitted by a provider client implementation."""

    def __init__(
        self,
        kind: ProviderErrorKind,
        *,
        retryable: bool,
        status_code: int | None = None,
        upstream_status: int | None = None,
        upstream_error_type: str | None = None,
        upstream_error_code: str | None = None,
        upstream_error_param: str | None = None,
        provider_request_id: str | None = None,
        retry_after_seconds: Any = None,
        rate_limit_category: str | None = None,
        timeout_kind: str | None = None,
    ) -> None:
        super().__init__(f"Provider request failed ({kind})")
        self.kind = kind
        self.retryable = retryable
        normalized_status = upstream_status if upstream_status is not None else status_code
        self.status_code = (
            normalized_status
            if isinstance(normalized_status, int)
            and not isinstance(normalized_status, bool)
            and 100 <= normalized_status <= 599
            else None
        )
        self.upstream_status = self.status_code
        self.upstream_error_type = safe_provider_metadata(upstream_error_type)
        self.upstream_error_code = safe_provider_metadata(upstream_error_code)
        self.upstream_error_param = safe_provider_metadata(upstream_error_param)
        self.provider_request_id = safe_provider_metadata(provider_request_id)
        self.retry_after_seconds = parse_retry_after(retry_after_seconds)
        normalized_timeout = (
            timeout_kind.strip().upper() if isinstance(timeout_kind, str) else None
        )
        allowed_timeout_kinds = {
            "CONNECT_TIMEOUT",
            "READ_TIMEOUT",
            "WRITE_TIMEOUT",
            "POOL_TIMEOUT",
            "PROVIDER_TIMEOUT",
            "OPERATION_DEADLINE_EXCEEDED",
            "UNKNOWN_TIMEOUT",
        }
        self.timeout_kind = (
            normalized_timeout
            if kind == "timeout" and normalized_timeout in allowed_timeout_kinds
            else None
        )
        normalized_category = normalize_rate_limit_category(rate_limit_category)
        if kind == "rate_limit":
            if normalized_category is None:
                normalized_category = classify_rate_limit_category(
                    error_code=self.upstream_error_code,
                    error_type=self.upstream_error_type,
                    error_param=self.upstream_error_param,
                )
            self.rate_limit_category = normalized_category
            if is_non_retryable_rate_limit_category(normalized_category):
                self.retryable = False
        else:
            self.rate_limit_category = normalized_category

    @property
    def provider_error_code(self) -> str | None:
        return self.upstream_error_code

    @property
    def provider_error_type(self) -> str | None:
        return self.upstream_error_type

    @property
    def provider_status_code(self) -> int | None:
        return self.status_code


@dataclass(frozen=True)
class ProviderToolCall:
    id: str | None
    name: str | None
    arguments: Any


@dataclass(frozen=True)
class ProviderCompletion:
    text: str | None = None
    tool_calls: tuple[ProviderToolCall, ...] = ()
    finish_reason: str | None = None
    usage: ModelUsage | None = None
    request_id: str | None = None
    http_status: int | None = None


class ProviderChatClient(Protocol):
    """Small provider boundary used by LiveLLMAdapter and fake clients."""

    def complete(
        self,
        *,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        timeout_seconds: float,
        response_contract: NegotiatedResponseContract = TEXT_NEGOTIATED_RESPONSE,
        max_output_tokens: int | None = None,
        tool_choice: str | None = None,
        thinking: str | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
    ) -> ProviderCompletion: ...
