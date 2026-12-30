from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import openai
import pytest

from agents import (
    NegotiatedResponseContract,
    OpenAIChatClient,
    ProviderClientError,
    ResponseMode,
    openai_provider,
)


class FakeCompletions:
    def __init__(self, response):
        self.response = response
        self.request = None
        self.requests = []

    def create(self, **request):
        self.request = request
        self.requests.append(request)
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


class FakeRawCompletions(FakeCompletions):
    @property
    def with_raw_response(self):
        return self

    def create(self, **request):
        self.request = request
        self.requests.append(request)
        if isinstance(self.response, BaseException):
            raise self.response
        return SimpleNamespace(status_code=200, parse=lambda: self.response)


def test_openai_sdk_transport_retries_are_disabled(monkeypatch):
    captured = {}

    def fake_openai(**options):
        captured.update(options)
        return SimpleNamespace()

    monkeypatch.setattr(openai_provider.openai, "OpenAI", fake_openai)
    OpenAIChatClient(api_key="test-only-key", provider="deepseek")

    assert captured["max_retries"] == 0
    assert captured["http_client"].follow_redirects is False
    captured["http_client"].close()


def test_openai_sdk_redirect_does_not_create_an_untracked_transport_send():
    received_paths: list[str] = []

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            received_paths.append(self.path)
            self.send_response(307)
            self.send_header("Location", "/redirected")
            self.end_headers()

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    client = OpenAIChatClient(
        api_key="test-only-key",
        provider="deepseek",
        base_url=f"http://127.0.0.1:{server.server_port}/v1",
        timeout_seconds=2,
    )
    try:
        with pytest.raises(ProviderClientError):
            client.complete(
                model="deepseek-flash",
                messages=[{"role": "user", "content": "offline redirect test"}],
                tools=[],
                timeout_seconds=2,
            )
        assert received_paths == ["/v1/chat/completions"]
    finally:
        client._client.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def test_openai_client_maps_chat_completion_without_sdk_leaking_upward():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            id="sdk-call",
                            function=SimpleNamespace(
                                name="search_lore",
                                arguments='{"query":"公开资料"}',
                            ),
                        )
                    ],
                ),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=4,
            total_tokens=14,
        ),
        _request_id="req_sdk",
    )
    completions = FakeCompletions(sdk_response)
    sdk_client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=sdk_client,
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search_lore",
                "parameters": {"type": "object"},
            },
        }
    ]

    result = client.complete(
        model="configured-model",
        messages=[{"role": "user", "content": "查询"}],
        tools=tools,
        timeout_seconds=12,
    )

    assert result.tool_calls[0].id == "sdk-call"
    assert result.tool_calls[0].name == "search_lore"
    assert result.tool_calls[0].arguments == '{"query":"公开资料"}'
    assert result.finish_reason == "tool_calls"
    assert result.usage is not None and result.usage.total_tokens == 14
    assert result.usage.cached_input_tokens is None
    assert result.usage.cache_miss_input_tokens is None
    assert result.request_id == "req_sdk"
    assert completions.request == {
        "model": "configured-model",
        "messages": [{"role": "user", "content": "查询"}],
        "timeout": 12,
        "tools": tools,
    }


def test_openai_client_extracts_deepseek_prompt_cache_usage() -> None:
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"ok":true}', tool_calls=None),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=8,
            total_tokens=108,
            prompt_cache_hit_tokens=72,
            prompt_cache_miss_tokens=28,
            prompt_tokens_details=SimpleNamespace(cached_tokens=70),
        ),
        _request_id="req_cache_usage",
    )
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions(sdk_response))
        ),
    )

    result = client.complete(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "fixture"}],
        tools=[],
        timeout_seconds=30,
    )

    assert result.usage is not None
    assert result.usage.cached_input_tokens == 72
    assert result.usage.cache_miss_input_tokens == 28

    fallback_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"ok":true}', tool_calls=None),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=8,
            total_tokens=108,
            prompt_tokens_details=SimpleNamespace(cached_tokens=64),
        ),
        _request_id="req_cache_details",
    )
    fallback_client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions(fallback_response))
        ),
    )

    fallback_result = fallback_client.complete(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "fixture"}],
        tools=[],
        timeout_seconds=30,
    )

    assert fallback_result.usage is not None
    assert fallback_result.usage.cached_input_tokens == 64
    assert fallback_result.usage.cache_miss_input_tokens is None


def test_openai_client_records_actual_http_status_from_sdk_raw_response():
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"ok":true}', tool_calls=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=3, total_tokens=14),
        _request_id="ds-req-http-status",
    )
    completions = FakeRawCompletions(completion)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=completions)
        ),
    )

    result = client.complete(
        model="deepseek-flash",
        messages=[{"role": "user", "content": "safe fixture"}],
        tools=[],
        timeout_seconds=30,
    )

    assert result.http_status == 200
    assert result.request_id == "ds-req-http-status"


def test_openai_client_keeps_http_status_for_malformed_success_envelope():
    completion = SimpleNamespace(_request_id="ds-req-envelope-safe")
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=FakeRawCompletions(completion))
        ),
    )

    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="deepseek-flash",
            messages=[{"role": "user", "content": "safe fixture"}],
            tools=[],
            timeout_seconds=30,
        )

    assert captured.value.kind == "malformed_response"
    assert captured.value.status_code == 200
    assert captured.value.provider_request_id == "ds-req-envelope-safe"


def test_openai_client_omits_tools_when_runtime_allows_none():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="你好", tool_calls=None),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=completions)
        ),
    )

    result = client.complete(
        model="configured-model",
        messages=[{"role": "user", "content": "你好"}],
        tools=[],
        timeout_seconds=30,
    )

    assert result.text == "你好"
    assert "tools" not in completions.request


def test_openai_client_translates_structured_json_intent_to_official_json_mode():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"segments":[]}', tool_calls=None),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="configured-model",
        messages=[{"role": "system", "content": "Output JSON."}],
        tools=[],
        timeout_seconds=30,
        response_mode="structured_json",
    )

    assert completions.request["response_format"] == {"type": "json_object"}


def test_openai_client_maps_bounded_stage_output_limit_to_chat_completion_parameter():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"ok":true}', tool_calls=None),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="deepseek-flash",
        messages=[{"role": "user", "content": "bounded stage fixture"}],
        tools=[],
        timeout_seconds=30,
        max_output_tokens=6144,
    )

    assert completions.request["max_tokens"] == 6144
    assert "max_output_tokens" not in completions.request


def test_openai_client_translates_negotiated_strict_json_schema():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"value":"ok"}', tool_calls=None),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"value": {"type": "string"}},
        "required": ["value"],
    }

    client.complete(
        model="configured-model",
        messages=[{"role": "system", "content": "Output JSON."}],
        tools=[],
        timeout_seconds=30,
        response_contract=NegotiatedResponseContract(
            "test_contract", ResponseMode.JSON_SCHEMA, schema
        ),
    )

    assert completions.request["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "test_contract",
            "strict": True,
            "schema": schema,
        },
    }


def test_openai_client_keeps_text_tool_round_without_response_format():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content=None, tool_calls=[]),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="configured-model",
        messages=[{"role": "user", "content": "查资料"}],
        tools=[{"type": "function", "function": {"name": "search"}}],
        timeout_seconds=30,
        response_mode="text",
    )

    assert "response_format" not in completions.request


def test_openai_client_keeps_authoring_action_tool_round_without_response_format():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content=None, tool_calls=[]),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="configured-model",
        messages=[{"role": "system", "content": "Retrieve evidence."}],
        tools=[{"type": "function", "function": {"name": "search"}}],
        timeout_seconds=30,
        response_contract=NegotiatedResponseContract(
            "character_authoring_action", ResponseMode.TEXT
        ),
    )

    assert completions.request["tools"]
    assert "response_format" not in completions.request


def test_openai_client_maps_required_tool_invocation_without_other_body_changes():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content=None, tool_calls=[]),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )
    tools = [{"type": "function", "function": {"name": "search"}}]
    messages = [{"role": "system", "content": "Retrieve evidence."}]

    client.complete(
        model="configured-model",
        messages=messages,
        tools=tools,
        timeout_seconds=30,
        response_contract=NegotiatedResponseContract(
            "character_authoring_action", ResponseMode.TEXT
        ),
        tool_choice="required",
    )

    assert completions.request == {
        "model": "configured-model",
        "messages": messages,
        "tools": tools,
        "timeout": 30,
        "tool_choice": "required",
    }


def test_deepseek_compatible_request_disables_thinking_only_via_extra_body():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="普通模式回复", tool_calls=None),
            )
        ],
        usage=None,
        _request_id="deepseek-request",
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        base_url="https://api.deepseek.com",
        request_options={"extra_body": {"thinking": {"type": "disabled"}}},
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=completions)
        ),
    )
    messages = [{"role": "user", "content": "你好"}]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search_lore",
                "parameters": {"type": "object"},
            },
        }
    ]

    client.complete(
        model="configured-deepseek-model",
        messages=messages,
        tools=tools,
        timeout_seconds=20,
    )

    assert completions.request["model"] == "configured-deepseek-model"
    assert completions.request["messages"] == messages
    assert completions.request["tools"] == tools
    assert completions.request["timeout"] == 20
    assert completions.request["extra_body"] == {
        "thinking": {"type": "disabled"}
    }
    assert client.base_url == "https://api.deepseek.com"


def test_deepseek_thinking_option_merges_with_other_request_options():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content=None, tool_calls=None),
            )
        ],
        usage=None,
        _request_id=None,
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        provider="deepseek",
        request_options={"extra_body": {"gateway_flag": "keep"}},
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="deepseek-flash",
        messages=[{"role": "system", "content": "Retrieve evidence."}],
        tools=[{"type": "function", "function": {"name": "search"}}],
        timeout_seconds=20,
        tool_choice="required",
        thinking="disabled",
    )

    assert completions.request["tool_choice"] == "required"
    assert completions.request["extra_body"] == {
        "gateway_flag": "keep",
        "thinking": {"type": "disabled"},
    }


def test_deepseek_structured_request_combines_json_mode_with_disabled_thinking():
    sdk_response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"segments":[]}', tool_calls=None),
            )
        ],
        usage=None,
        _request_id="deepseek-json-request",
    )
    completions = FakeCompletions(sdk_response)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        base_url="https://api.deepseek.com",
        request_options={"extra_body": {"thinking": {"type": "disabled"}}},
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="configured-deepseek-model",
        messages=[{"role": "system", "content": "Output JSON."}],
        tools=[],
        timeout_seconds=20,
        response_mode="structured_json",
    )

    assert completions.request["response_format"] == {"type": "json_object"}
    assert completions.request["extra_body"] == {
        "thinking": {"type": "disabled"}
    }


def test_provider_request_options_cannot_override_core_fields():
    with pytest.raises(ValueError, match="core request fields"):
        OpenAIChatClient(
            api_key="placeholder-test-key",
            request_options={"model": "unsafe-override"},
            sdk_client=SimpleNamespace(),
        )


def test_direct_provider_needs_no_gateway_session_context():
    completions = FakeCompletions(
        SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="ok", tool_calls=None))],
            usage=None,
            _request_id=None,
        )
    )
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        provider="deepseek",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=completions)),
    )

    client.complete(
        model="deepseek-flash",
        messages=[{"role": "user", "content": "hello"}],
        tools=[],
        timeout_seconds=10,
    )

    assert "extra_headers" not in completions.request


def test_provider_request_options_cannot_inject_headers():
    with pytest.raises(ValueError, match="core request fields"):
        OpenAIChatClient(
            api_key="placeholder-test-key",
            request_options={"extra_headers": {"x-custom-session": "unsafe"}},
            sdk_client=SimpleNamespace(),
        )


@pytest.mark.parametrize(
    ("sdk_error", "kind", "retryable"),
    [
        (
            openai.AuthenticationError(
                "credential-secret",
                response=httpx.Response(
                    401, request=httpx.Request("POST", "https://example.test")
                ),
                body=None,
            ),
            "authentication",
            False,
        ),
        (
            openai.APITimeoutError(
                request=httpx.Request("POST", "https://example.test")
            ),
            "timeout",
            True,
        ),
        (
            openai.RateLimitError(
                "limited",
                response=httpx.Response(
                    429, request=httpx.Request("POST", "https://example.test")
                ),
                body=None,
            ),
            "rate_limit",
            True,
        ),
        (
            openai.InternalServerError(
                "provider body",
                response=httpx.Response(
                    500, request=httpx.Request("POST", "https://example.test")
                ),
                body=None,
            ),
            "provider",
            True,
        ),
    ],
)
def test_openai_sdk_errors_are_sanitized(sdk_error, kind, retryable):
    completions = FakeCompletions(sdk_error)
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=completions)
        ),
    )

    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="configured-model",
            messages=[{"role": "user", "content": "你好"}],
            tools=[],
            timeout_seconds=30,
        )

    assert captured.value.kind == kind
    assert captured.value.retryable is retryable
    assert "credential-secret" not in str(captured.value)
    assert "provider body" not in str(captured.value)


def test_openai_status_error_extracts_only_structured_safe_metadata():
    sdk_error = openai.BadRequestError(
        "F3_SUPER_SECRET_VALUE raw message",
        response=httpx.Response(
            400,
            headers={"x-request-id": "req-f3-safe"},
            request=httpx.Request("POST", "https://example.test"),
        ),
        body={
            "error": {
                "type": "invalid_request_error",
                "code": "unsupported_tool_schema",
                "param": "tools",
                "message": "F3_SUPER_SECRET_VALUE body message",
            },
            "extra": "F3_SUPER_SECRET_VALUE",
        },
    )
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions(sdk_error))
        ),
    )

    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="configured-model",
            messages=[{"role": "user", "content": "你好"}],
            tools=[],
            timeout_seconds=30,
        )

    error = captured.value
    assert error.status_code == 400
    assert error.upstream_status == 400
    assert error.upstream_error_type == "invalid_request_error"
    assert error.upstream_error_code == "unsupported_tool_schema"
    assert error.upstream_error_param == "tools"
    assert error.provider_request_id == "req-f3-safe"
    assert "F3_SUPER_SECRET_VALUE" not in repr(error)
    assert "F3_SUPER_SECRET_VALUE" not in repr(vars(error))


def test_openai_status_error_rejects_malicious_structured_metadata():
    sdk_error = openai.BadRequestError(
        "safe",
        response=httpx.Response(
            400, request=httpx.Request("POST", "https://example.test")
        ),
        body={
            "error": {
                "type": "invalid_request_error",
                "code": "abc\nAuthorization: Bearer SECRET",
                "param": "tools",
            }
        },
    )
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions(sdk_error))
        ),
    )

    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="configured-model",
            messages=[{"role": "user", "content": "你好"}],
            tools=[],
            timeout_seconds=30,
        )

    assert captured.value.upstream_error_code is None
    assert captured.value.upstream_error_type == "invalid_request_error"
    assert captured.value.upstream_error_param == "tools"
