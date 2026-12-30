from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

import httpx
import openai

from .models import ModelUsage, safe_provider_metadata
from .provider_protocol import (
    TEXT_NEGOTIATED_RESPONSE,
    NegotiatedResponseContract,
    ProviderChatClient,
    ProviderClientError,
    ProviderCompletion,
    ProviderToolCall,
    ResponseMode,
)
from .rate_limits import (
    classify_rate_limit_category,
    is_non_retryable_rate_limit_category,
    retry_after_from_error,
)


def _usage_value(usage: Any, field_name: str) -> Any:
    if isinstance(usage, Mapping):
        return usage.get(field_name)
    return getattr(usage, field_name, None)


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _extract_reasoning_usage(
    sdk_usage: Any,
    output_tokens: int | None,
) -> tuple[int | None, int | None]:
    """Extract reasoning tokens and derive visible output only when confirmed.

    ``completion_tokens_details.reasoning_tokens`` is part of the OpenAI
    completion usage where ``completion_tokens`` includes reasoning tokens.
    A bare legacy ``reasoning_tokens`` field is accepted as a reported count,
    but visible output stays unknown unless the provider-details contract
    confirms inclusion.
    """

    completion_details = _usage_value(sdk_usage, "completion_tokens_details")
    reasoning_from_details = None
    if completion_details is not None:
        reasoning_from_details = _non_negative_int(
            _usage_value(completion_details, "reasoning_tokens")
        )
    reasoning_tokens = reasoning_from_details
    confirmed_in_output = reasoning_from_details is not None
    if reasoning_tokens is None:
        reasoning_tokens = _non_negative_int(
            _usage_value(sdk_usage, "reasoning_tokens")
        )
    visible_output_tokens = None
    if (
        confirmed_in_output
        and reasoning_tokens is not None
        and output_tokens is not None
        and reasoning_tokens <= output_tokens
    ):
        visible_output_tokens = output_tokens - reasoning_tokens
    return reasoning_tokens, visible_output_tokens


def _timeout_kind_from_exception(error: BaseException | None) -> str:
    """Classify a timeout from the SDK/httpx exception chain without guessing."""

    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        # Most specific httpx timeout subclasses first.
        if isinstance(current, httpx.ConnectTimeout):
            return "CONNECT_TIMEOUT"
        if isinstance(current, httpx.ReadTimeout):
            return "READ_TIMEOUT"
        if isinstance(current, httpx.WriteTimeout):
            return "WRITE_TIMEOUT"
        if isinstance(current, httpx.PoolTimeout):
            return "POOL_TIMEOUT"
        if isinstance(current, httpx.TimeoutException):
            return "PROVIDER_TIMEOUT"
        if isinstance(current, openai.APITimeoutError):
            # The SDK wrapper itself is a provider request timeout. More
            # specific httpx causes are examined above and later in the chain.
            next_error = current.__cause__ or current.__context__
            if next_error is None:
                return "PROVIDER_TIMEOUT"
            current = next_error
            continue
        next_error = current.__cause__ or current.__context__
        current = next_error
    return "UNKNOWN_TIMEOUT"


def _safe_sdk_error_metadata(error: Any) -> dict[str, Any]:
    """Copy only SDK-normalized scalars; never retain or serialize the body."""

    body = getattr(error, "body", None)
    nested = body.get("error") if isinstance(body, Mapping) else None
    if not isinstance(nested, Mapping):
        nested = {}
    values: dict[str, Any] = {}
    for name in ("type", "code", "param"):
        value = getattr(error, name, None)
        if value is None:
            value = nested.get(name)
        if value is None and isinstance(body, Mapping):
            value = body.get(name)
        values[name] = (
            safe_provider_metadata(value) if isinstance(value, str) else None
        )
    request_id = getattr(error, "request_id", None)
    values["request_id"] = (
        safe_provider_metadata(request_id) if isinstance(request_id, str) else None
    )
    status_code = getattr(error, "status_code", None)
    if (
        isinstance(status_code, bool)
        or not isinstance(status_code, int)
        or not 100 <= status_code <= 599
    ):
        response = getattr(error, "response", None)
        status_code = getattr(response, "status_code", None)
    values["status_code"] = (
        status_code
        if isinstance(status_code, int)
        and not isinstance(status_code, bool)
        and 100 <= status_code <= 599
        else None
    )
    values["retry_after_seconds"] = retry_after_from_error(error)
    values["rate_limit_category"] = classify_rate_limit_category(
        error_code=values["code"],
        error_type=values["type"],
        error_param=values["param"],
    )
    return values


class OpenAIChatClient(ProviderChatClient):
    """OpenAI-compatible Chat Completions transport with SDK retries disabled."""

    def __init__(
        self,
        *,
        api_key: str,
        provider: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float = 30.0,
        request_options: Mapping[str, Any] | None = None,
        default_headers: Mapping[str, str] | None = None,
        sdk_client: Any | None = None,
    ) -> None:
        self.base_url = base_url
        self.provider = provider.strip().lower() if isinstance(provider, str) else None
        self.request_options = deepcopy(dict(request_options or {}))
        reserved = {
            "model",
            "messages",
            "tools",
            "timeout",
            "response_format",
            "extra_headers",
            "tool_choice",
            "max_tokens",
            "max_completion_tokens",
            "max_output_tokens",
        }
        if reserved & set(self.request_options):
            raise ValueError(
                "Provider request options cannot override core request fields"
            )
        if sdk_client is not None:
            self._client = sdk_client
            return
        # WHY: the budget is reserved per request before entering the SDK.
        # The SDK's default client follows redirects, which can issue another
        # HTTP request inside one counted call. Return redirects to the adapter
        # as ordinary HTTP responses so no hidden transport send can bypass
        # the Run-level attempt reservation.
        http_client = httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
        )
        options: dict[str, Any] = {
            "api_key": api_key,
            "max_retries": 0,
            "timeout": timeout_seconds,
            "http_client": http_client,
        }
        if base_url is not None:
            options["base_url"] = base_url
        # WHY: some OpenAI-compatible gateways need a routing header before they
        # will serve a completion. These come from the trusted provider profile,
        # never from request_options, so the "options cannot inject headers"
        # invariant above still holds. The API key header stays SDK-owned.
        if default_headers:
            options["default_headers"] = dict(default_headers)
        try:
            self._client = openai.OpenAI(**options)
        except Exception:
            http_client.close()
            raise

    def complete(
        self,
        *,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        timeout_seconds: float,
        response_contract: NegotiatedResponseContract = TEXT_NEGOTIATED_RESPONSE,
        max_output_tokens: int | None = None,
        response_mode: str | None = None,
        tool_choice: str | None = None,
        thinking: str | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
    ) -> ProviderCompletion:
        # Preserve the v0.2 client API for direct callers while the runtime now
        # uses the richer negotiated contract.
        if response_mode is not None:
            legacy_modes = {
                "text": TEXT_NEGOTIATED_RESPONSE,
                "structured_json": NegotiatedResponseContract(
                    "structured_json", ResponseMode.JSON_OBJECT
                ),
            }
            try:
                response_contract = legacy_modes[response_mode]
            except KeyError:
                raise ValueError(
                    f"Unsupported provider response mode: {response_mode}"
                ) from None
        request: dict[str, Any] = deepcopy(self.request_options)
        request.update(
            {
                "model": model,
                "messages": list(messages),
                "timeout": timeout_seconds,
            }
        )
        if max_output_tokens is not None:
            if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or max_output_tokens < 1:
                raise ValueError("max_output_tokens must be a positive integer")
            request["max_tokens"] = max_output_tokens
        if temperature is not None:
            if (
                isinstance(temperature, bool)
                or not isinstance(temperature, (int, float))
                or not 0 <= temperature <= 2
            ):
                raise ValueError("temperature must be between 0 and 2")
            request["temperature"] = temperature
        if tools:
            request["tools"] = list(tools)
        if tool_choice is not None:
            if tool_choice not in {"required", "auto", "none"}:
                raise ValueError(
                    "tool_choice must be required, auto, none, or omitted"
                )
            if not tools:
                raise ValueError("tool_choice requires provider tools")
            request["tool_choice"] = tool_choice
        if thinking is not None:
            if thinking not in {"enabled", "disabled"}:
                raise ValueError("thinking must be enabled, disabled, or omitted")
            if temperature is not None:
                raise ValueError("thinking and temperature cannot be combined")
            if reasoning_effort is not None:
                raise ValueError("thinking and reasoning_effort cannot be combined")
            extra_body = request.get("extra_body")
            if extra_body is None:
                extra_body = {}
            elif not isinstance(extra_body, Mapping):
                raise ValueError("Provider extra_body must be a mapping")
            else:
                extra_body = deepcopy(dict(extra_body))
            extra_body["thinking"] = {"type": thinking}
            request["extra_body"] = extra_body
        if reasoning_effort is not None:
            if reasoning_effort not in {"low", "medium", "high"}:
                raise ValueError("reasoning_effort must be low, medium, high, or omitted")
            if temperature is not None:
                raise ValueError("reasoning_effort and temperature cannot be combined")
            request["reasoning_effort"] = reasoning_effort
        if response_contract.mode is ResponseMode.JSON_OBJECT:
            request["response_format"] = {"type": "json_object"}
        elif response_contract.mode is ResponseMode.JSON_SCHEMA:
            if response_contract.json_schema is None:
                raise ValueError("JSON Schema response contract requires a schema")
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_contract.name,
                    "strict": True,
                    "schema": deepcopy(dict(response_contract.json_schema)),
                },
            }
        elif response_contract.mode is not ResponseMode.TEXT:
            raise ValueError(
                f"Unsupported provider response mode: {response_contract.mode}"
            )
        response_http_status: int | None = None
        try:
            completions = self._client.chat.completions
            raw_create = getattr(
                getattr(completions, "with_raw_response", None), "create", None
            )
            if callable(raw_create):
                raw_response = raw_create(**request)
                candidate_status = getattr(raw_response, "status_code", None)
                if (
                    isinstance(candidate_status, int)
                    and not isinstance(candidate_status, bool)
                    and 100 <= candidate_status <= 599
                ):
                    response_http_status = candidate_status
                completion = raw_response.parse()
            else:
                completion = completions.create(**request)
        except openai.APIResponseValidationError as error:
            metadata = _safe_sdk_error_metadata(error)
            status = response_http_status
            if status is None:
                status = metadata["status_code"]
            raise ProviderClientError(
                "malformed_response",
                retryable=False,
                status_code=status,
                provider_request_id=metadata["request_id"],
            ) from None
        except openai.AuthenticationError as error:
            metadata = _safe_sdk_error_metadata(error)
            raise ProviderClientError(
                "authentication",
                retryable=False,
                status_code=401,
                upstream_error_type=metadata["type"],
                upstream_error_code=metadata["code"],
                upstream_error_param=metadata["param"],
                provider_request_id=metadata["request_id"],
            ) from None
        except openai.APITimeoutError as error:
            raise ProviderClientError(
                "timeout",
                retryable=True,
                timeout_kind=_timeout_kind_from_exception(error),
            ) from None
        except httpx.TimeoutException as error:
            raise ProviderClientError(
                "timeout",
                retryable=True,
                timeout_kind=_timeout_kind_from_exception(error),
            ) from None
        except openai.RateLimitError as error:
            metadata = _safe_sdk_error_metadata(error)
            category = metadata["rate_limit_category"]
            raise ProviderClientError(
                "rate_limit",
                retryable=not is_non_retryable_rate_limit_category(category),
                status_code=metadata["status_code"] or 429,
                upstream_status=metadata["status_code"] or 429,
                upstream_error_type=metadata["type"],
                upstream_error_code=metadata["code"],
                upstream_error_param=metadata["param"],
                provider_request_id=metadata["request_id"],
                retry_after_seconds=metadata["retry_after_seconds"],
                rate_limit_category=category,
            ) from None
        except openai.APIConnectionError:
            raise ProviderClientError("network", retryable=True) from None
        except openai.APIStatusError as error:
            status_code = error.status_code
            # Keep the SDK's concrete 5xx error compatibility while exposing
            # generic status failures as the typed unavailable category.
            concrete_server_error = type(error).__name__ == "InternalServerError"
            metadata = _safe_sdk_error_metadata(error)
            error_code = metadata["code"]
            if status_code == 401:
                kind = "authentication"
            elif status_code == 429:
                kind = "rate_limit"
            elif error_code in {"context_length_exceeded", "max_context_length"}:
                kind = "context_limit"
            elif error_code in {"content_filter", "refusal"}:
                kind = "refusal"
            elif status_code >= 500 and not concrete_server_error:
                kind = "unavailable"
            else:
                kind = "provider"
            retryable = status_code == 429 or status_code >= 500
            if kind == "rate_limit":
                metadata_category = metadata["rate_limit_category"]
                retryable = not is_non_retryable_rate_limit_category(metadata_category)
            else:
                metadata_category = None
            raise ProviderClientError(
                kind,
                retryable=retryable,
                status_code=status_code,
                upstream_error_type=metadata["type"],
                upstream_error_code=metadata["code"],
                upstream_error_param=metadata["param"],
                provider_request_id=metadata["request_id"],
                retry_after_seconds=metadata["retry_after_seconds"],
                rate_limit_category=metadata_category,
            ) from None
        except openai.APIError as error:
            metadata = _safe_sdk_error_metadata(error)
            raise ProviderClientError(
                "provider",
                retryable=False,
                upstream_error_type=metadata["type"],
                upstream_error_code=metadata["code"],
                upstream_error_param=metadata["param"],
                provider_request_id=metadata["request_id"],
            ) from None
        except openai.OpenAIError:
            raise ProviderClientError("provider", retryable=False) from None

        try:
            choice = completion.choices[0]
            message = choice.message
        except (AttributeError, IndexError, TypeError):
            raise ProviderClientError(
                "malformed_response",
                retryable=False,
                status_code=response_http_status,
                provider_request_id=safe_provider_metadata(
                    getattr(completion, "_request_id", None)
                ),
            ) from None
        calls = tuple(
            ProviderToolCall(
                id=getattr(call, "id", None),
                name=getattr(call.function, "name", None),
                arguments=getattr(call.function, "arguments", None),
            )
            for call in (message.tool_calls or ())
        )
        sdk_usage = completion.usage
        usage = None
        if sdk_usage is not None:
            cached_input_tokens = _usage_value(sdk_usage, "prompt_cache_hit_tokens")
            if cached_input_tokens is None:
                prompt_details = _usage_value(sdk_usage, "prompt_tokens_details")
                cached_input_tokens = _usage_value(prompt_details, "cached_tokens")
            output_tokens = _usage_value(sdk_usage, "completion_tokens")
            reasoning_tokens, visible_output_tokens = _extract_reasoning_usage(
                sdk_usage,
                _non_negative_int(output_tokens),
            )
            usage = ModelUsage(
                input_tokens=_usage_value(sdk_usage, "prompt_tokens"),
                output_tokens=output_tokens,
                total_tokens=_usage_value(sdk_usage, "total_tokens"),
                cached_input_tokens=cached_input_tokens,
                cache_miss_input_tokens=_usage_value(
                    sdk_usage,
                    "prompt_cache_miss_tokens",
                ),
                reasoning_tokens=reasoning_tokens,
                visible_output_tokens=visible_output_tokens,
            )
        return ProviderCompletion(
            text=message.content,
            tool_calls=calls,
            finish_reason=choice.finish_reason,
            usage=usage,
            request_id=safe_provider_metadata(getattr(completion, "_request_id", None)),
            http_status=response_http_status,
        )
