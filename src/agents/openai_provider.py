from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

import httpx
import openai

from .errors import ModelConfigurationError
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


def _safe_sdk_error_metadata(error: Any) -> dict[str, str | None]:
    """Copy only SDK-normalized scalars; never retain or serialize the body."""

    body = getattr(error, "body", None)
    nested = body.get("error") if isinstance(body, Mapping) else None
    if not isinstance(nested, Mapping):
        nested = {}
    values: dict[str, str | None] = {}
    for name in ("type", "code", "param"):
        value = getattr(error, name, None)
        if value is None:
            value = nested.get(name)
        values[name] = value if isinstance(value, str) else None
    request_id = getattr(error, "request_id", None)
    values["request_id"] = request_id if isinstance(request_id, str) else None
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
            extra_body = request.get("extra_body")
            if extra_body is None:
                extra_body = {}
            elif not isinstance(extra_body, Mapping):
                raise ValueError("Provider extra_body must be a mapping")
            else:
                extra_body = deepcopy(dict(extra_body))
            extra_body["thinking"] = {"type": thinking}
            request["extra_body"] = extra_body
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
                candidate_status = getattr(getattr(error, "response", None), "status_code", None)
                if isinstance(candidate_status, int) and not isinstance(candidate_status, bool):
                    status = candidate_status
            raise ProviderClientError(
                "malformed_response",
                retryable=False,
                status_code=status,
                provider_request_id=metadata["request_id"],
            ) from None
        except openai.AuthenticationError:
            raise ProviderClientError(
                "authentication", retryable=False, status_code=401
            ) from None
        except openai.APITimeoutError:
            raise ProviderClientError("timeout", retryable=True) from None
        except openai.RateLimitError:
            raise ProviderClientError(
                "rate_limit", retryable=True, status_code=429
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
            raise ProviderClientError(
                kind,
                retryable=status_code == 429 or status_code >= 500,
                status_code=status_code,
                upstream_error_type=metadata["type"],
                upstream_error_code=metadata["code"],
                upstream_error_param=metadata["param"],
                provider_request_id=metadata["request_id"],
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
            usage = ModelUsage(
                input_tokens=getattr(sdk_usage, "prompt_tokens", None),
                output_tokens=getattr(sdk_usage, "completion_tokens", None),
                total_tokens=getattr(sdk_usage, "total_tokens", None),
            )
        return ProviderCompletion(
            text=message.content,
            tool_calls=calls,
            finish_reason=choice.finish_reason,
            usage=usage,
            request_id=safe_provider_metadata(getattr(completion, "_request_id", None)),
            http_status=response_http_status,
        )
