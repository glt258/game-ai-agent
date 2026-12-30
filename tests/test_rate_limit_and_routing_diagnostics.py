from __future__ import annotations

import json
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import openai
import pytest

from agents import (
    AgentPrompt,
    CancellationToken,
    InvocationPolicy,
    LiveLLMAdapter,
    LiveLLMSettings,
    ModelCancelledError,
    ModelConfigurationError,
    ModelRateLimitError,
    NpcCharacterView,
    NpcRuntimeView,
    OperationDeadline,
    ProviderClientError,
    ProviderCompletion,
    classify_rate_limit_category,
    parse_retry_after,
)
from agents.models import ModelAttemptAudit, ModelInvocationAudit
from agents.provider_profiles import (
    OPENCODE_GO_BASE_URL,
    OPENCODE_GO_PROVIDER_ID,
    PROVIDER_PROFILES,
    ProviderRoute,
    resolve_provider_profile,
)
from agents.reliability import generation_phase, invocation_context
from web.errors import map_generation_exception
from web.mappers.character_generation import to_error_response


def _prompt() -> AgentPrompt:
    return AgentPrompt(
        system_contract="test",
        character=NpcCharacterView(
            "c", "C", "", (), (), "", "", (), "", ""
        ),
        runtime=NpcRuntimeView("s", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id="rate-limit-test",
        turn_number=1,
    )


def _grounded_completion() -> ProviderCompletion:
    text = json.dumps(
        {
            "segments": [
                {
                    "segment_id": "final_1",
                    "kind": "uncertain",
                    "text": "我没有这部分可核实的资料。",
                    "evidence_ids": [],
                }
            ]
        },
        ensure_ascii=False,
    )
    return ProviderCompletion(text=text, finish_reason="stop")


class _Client:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = deque(outcomes)
        self.calls = 0

    def complete(self, **_: object) -> ProviderCompletion:
        self.calls += 1
        outcome = self.outcomes.popleft()
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome  # type: ignore[return-value]


def _openai_sdk_rate_limit(
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, object] | None = None,
) -> openai.RateLimitError:
    response = httpx.Response(
        429,
        headers=headers or {},
        request=httpx.Request("POST", "https://example.test/v1/chat/completions"),
    )
    return openai.RateLimitError(
        "upstream secret message RAW_BODY_SECRET",
        response=response,
        body=body,
    )


def test_openai_rate_limit_preserves_safe_metadata_retry_after_and_category() -> None:
    from agents.openai_provider import OpenAIChatClient

    sdk_error = _openai_sdk_rate_limit(
        headers={"Retry-After": "7", "x-request-id": "req-rate-safe"},
        body={
            "error": {
                "type": "rate_limit_error",
                "code": "insufficient_balance",
                "param": "max_tokens",
                "message": "RAW_BODY_SECRET api_key=SECRET_KEY",
            }
        },
    )
    client = OpenAIChatClient(
        api_key="placeholder",
        sdk_client=_FakeSdk(sdk_error),
    )

    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="test-model",
            messages=[{"role": "user", "content": "fixture"}],
            tools=[],
            timeout_seconds=10,
        )

    error = captured.value
    assert error.kind == "rate_limit"
    assert error.status_code == 429
    assert error.provider_status_code == 429
    assert error.provider_error_type == "rate_limit_error"
    assert error.provider_error_code == "insufficient_balance"
    assert error.provider_request_id == "req-rate-safe"
    assert error.retry_after_seconds == 7.0
    assert error.rate_limit_category == "INSUFFICIENT_BALANCE"
    assert error.retryable is False
    rendered = repr(error) + repr(vars(error))
    assert "RAW_BODY_SECRET" not in rendered
    assert "SECRET_KEY" not in rendered
    assert "upstream secret message" not in rendered


def test_openai_rate_limit_supports_http_date_retry_after() -> None:
    from agents.openai_provider import OpenAIChatClient

    target = datetime.now(timezone.utc) + timedelta(seconds=12)
    sdk_error = _openai_sdk_rate_limit(
        headers={"Retry-After": format_datetime(target, usegmt=True)},
        body={"error": {"type": "rate_limit_error", "code": "rate_limit_exceeded"}},
    )
    client = OpenAIChatClient(
        api_key="placeholder",
        sdk_client=_FakeSdk(sdk_error),
    )

    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="test-model",
            messages=[{"role": "user", "content": "fixture"}],
            tools=[],
            timeout_seconds=10,
        )

    error = captured.value
    assert error.rate_limit_category == "REQUEST_RATE_LIMIT"
    assert error.retryable is True
    assert error.retry_after_seconds is not None
    assert 1.0 <= error.retry_after_seconds <= 15.0


class _FakeSdk:
    def __init__(self, error: BaseException) -> None:
        self.chat = type(
            "_Chat",
            (),
            {
                "completions": type(
                    "_Completions",
                    (),
                    {"create": lambda self, **request: (_ for _ in ()).throw(error)},
                )()
            },
        )()


@pytest.mark.parametrize(
    ("code", "error_type", "expected"),
    [
        (None, None, "UNKNOWN_RATE_LIMIT"),
        ("rate_limit_exceeded", "rate_limit_error", "REQUEST_RATE_LIMIT"),
        ("requests_per_minute", None, "REQUEST_RATE_LIMIT"),
        ("tokens_per_minute", None, "TOKEN_RATE_LIMIT"),
        ("unrecognized_provider_error", None, "UNKNOWN_RATE_LIMIT"),
        ("concurrency_limit_exceeded", None, "CONCURRENCY_LIMIT"),
        ("quota_exhausted", None, "QUOTA_EXHAUSTED"),
        ("insufficient_quota", None, "QUOTA_EXHAUSTED"),
        ("insufficient_balance", "rate_limit_error", "INSUFFICIENT_BALANCE"),
        ("provider_capacity_exceeded", None, "PROVIDER_CAPACITY_LIMIT"),
        ("server_overloaded", None, "PROVIDER_CAPACITY_LIMIT"),
        (None, "unknown_error", "UNKNOWN_RATE_LIMIT"),
    ],
)
def test_rate_limit_classification_requires_explicit_structured_evidence(
    code: str | None,
    error_type: str | None,
    expected: str,
) -> None:
    assert (
        classify_rate_limit_category(error_code=code, error_type=error_type)
        == expected
    )


@pytest.mark.parametrize(
    "raw",
    [None, "", "-1", "not-a-date", "nan", "inf", "999999999", True],
)
def test_retry_after_invalid_values_are_ignored(raw: object) -> None:
    assert parse_retry_after(raw) is None


def test_retry_after_parses_seconds_http_date_negative_and_past() -> None:
    now = 1_800_000_000.0
    future = datetime.fromtimestamp(now + 30, tz=timezone.utc)
    past = datetime.fromtimestamp(now - 30, tz=timezone.utc)
    assert parse_retry_after("12.5", now=now) == pytest.approx(12.5)
    assert parse_retry_after("0", now=now) == 0.0
    assert parse_retry_after(format_datetime(future, usegmt=True), now=now) == pytest.approx(
        30.0, abs=0.01
    )
    assert parse_retry_after(format_datetime(past, usegmt=True), now=now) == 0.0
    assert parse_retry_after(-1, now=now) is None


def test_live_adapter_honors_valid_retry_after_before_generic_backoff() -> None:
    delays: list[float] = []
    client = _Client(
        [
            ProviderClientError(
                "rate_limit",
                retryable=True,
                status_code=429,
                retry_after_seconds=2.5,
                upstream_error_code="rate_limit_exceeded",
            ),
            _grounded_completion(),
        ]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="openai",
        model="test-model",
        max_retries=1,
        sleep=delays.append,
    )

    turn = adapter.generate(_prompt())

    assert delays == [2.5]
    assert client.calls == 2
    assert turn.invocation.retry_count == 1


def test_live_adapter_uses_bounded_jittered_rate_limit_backoff_without_header() -> None:
    delays_a: list[float] = []
    delays_b: list[float] = []
    outcomes = [
        ProviderClientError(
            "rate_limit",
            retryable=True,
            status_code=429,
            upstream_error_code="rate_limit_exceeded",
        ),
        ProviderClientError(
            "rate_limit",
            retryable=True,
            status_code=429,
            upstream_error_code="rate_limit_exceeded",
        ),
        _grounded_completion(),
    ]
    for delays, random_value in ((delays_a, 0.0), (delays_b, 1.0)):
        client = _Client(list(outcomes))
        adapter = LiveLLMAdapter(
            client,
            provider="openai",
            model="test-model",
            max_retries=2,
            sleep=delays.append,
            random_source=lambda value=random_value: value,
        )
        adapter.generate(_prompt())
        assert client.calls == 3
    assert delays_a == pytest.approx([0.5, 1.0])
    assert delays_b == pytest.approx([1.0, 2.0])
    assert delays_a != delays_b
    assert all(0 < delay <= 8.0 for delay in (*delays_a, *delays_b))


@pytest.mark.parametrize(
    "code",
    ["insufficient_balance", "quota_exhausted"],
)
def test_live_adapter_stops_immediately_for_nonrecoverable_rate_limits(
    code: str,
) -> None:
    delays: list[float] = []
    client = _Client(
        [
            ProviderClientError(
                "rate_limit",
                retryable=True,
                status_code=429,
                upstream_error_code=code,
            )
        ]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="openai",
        model="test-model",
        max_retries=3,
        sleep=delays.append,
    )

    with pytest.raises(ModelRateLimitError) as captured:
        adapter.generate(_prompt())

    error = captured.value
    assert client.calls == 1
    assert delays == []
    assert error.rate_limit_category in {"INSUFFICIENT_BALANCE", "QUOTA_EXHAUSTED"}
    assert error.audit is not None
    assert error.audit.provider_retryable is False
    assert error.audit.rate_limit_category == error.rate_limit_category
    assert error.audit.retry_count == 0


def test_unknown_rate_limit_does_not_claim_insufficient_balance_in_web_error() -> None:
    client = _Client(
        [
            ProviderClientError(
                "rate_limit",
                retryable=False,
                status_code=429,
            )
        ]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        max_retries=0,
    )

    with generation_phase("planner"):
        with pytest.raises(ModelRateLimitError) as captured:
            adapter.generate(_prompt())
        mapped = map_generation_exception(captured.value)

    assert captured.value.rate_limit_category == "UNKNOWN_RATE_LIMIT"
    assert mapped.code == "PROVIDER_RATE_LIMITED"
    assert mapped.status_code == 503
    assert mapped.stage == "provider"
    assert mapped.retryable is True
    assert "余额不足" not in mapped.message
    assert mapped.details["failure_phase"] == "planner"
    assert mapped.details["rate_limit_category"] == "UNKNOWN_RATE_LIMIT"
    assert mapped.details["provider"] == "opencode_go"
    assert mapped.details["model"] == "deepseek-v4.1-flash"
    assert mapped.details["provider_status_code"] == 429
    assert mapped.details["retry_count"] == 0
    assert mapped.details["attempt_count"] == 1


def test_live_adapter_returns_rate_limit_without_waiting_when_deadline_is_insufficient() -> None:
    delays: list[float] = []
    client = _Client(
        [
            ProviderClientError(
                "rate_limit",
                retryable=True,
                status_code=429,
                retry_after_seconds=30.0,
                upstream_error_code="rate_limit_exceeded",
            )
        ]
    )
    deadline = OperationDeadline(1.0)
    policy = InvocationPolicy(
        max_attempts=3,
        attempt_timeout_cap=1.0,
        retry_backoff_seconds=0.5,
        operation_deadline_seconds=1.0,
    )
    with invocation_context(
        deadline=deadline,
        cancellation=CancellationToken(),
        policy=policy,
    ):
        with pytest.raises(ModelRateLimitError) as captured:
            LiveLLMAdapter(
                client,
                provider="openai",
                model="test-model",
                max_retries=2,
                sleep=delays.append,
            ).generate(_prompt())

    error = captured.value
    assert client.calls == 1
    assert delays == []
    assert error.retry_after_seconds == 30.0
    assert error.suggested_wait_seconds == 30.0
    assert error.audit is not None
    assert error.audit.retry_after_seconds == 30.0
    assert error.audit.suggested_wait_seconds == 30.0


def test_live_adapter_can_be_cancelled_during_rate_limit_backoff() -> None:
    client = _Client(
        [
            ProviderClientError(
                "rate_limit",
                retryable=True,
                status_code=429,
                retry_after_seconds=5.0,
                upstream_error_code="rate_limit_exceeded",
            )
        ]
    )
    token = CancellationToken()
    timer = threading.Timer(0.05, token.cancel)
    timer.start()
    try:
        started = time.monotonic()
        with pytest.raises(ModelCancelledError):
            LiveLLMAdapter(
                client,
                provider="openai",
                model="test-model",
                max_retries=1,
                cancellation=token,
            ).generate(_prompt())
        elapsed = time.monotonic() - started
    finally:
        timer.cancel()

    assert client.calls == 1
    assert elapsed < 1.5


def test_web_rate_limit_error_preserves_metadata_audit_and_safe_diagnostics() -> None:
    error = ModelRateLimitError(
        "RAW_PROVIDER_BODY_SECRET",
        rate_limit_category="TOKEN_RATE_LIMIT",
        retry_after_seconds=4.0,
        suggested_wait_seconds=4.0,
    )
    error.audit = ModelInvocationAudit(
        session_id="rate-limit-session",
        turn_number=1,
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        outcome="rate_limit",
        latency_ms=12.0,
        retry_count=1,
        provider_status_code=429,
        provider_retryable=True,
        upstream_status=429,
        upstream_error_type="rate_limit_error",
        upstream_error_code="tokens_per_minute",
        provider_request_id="req-token-safe",
        retry_after_seconds=4.0,
        suggested_wait_seconds=4.0,
        rate_limit_category="TOKEN_RATE_LIMIT",
        attempts=(
            ModelAttemptAudit(1, "rate_limit", 3.0, error_code="rate_limit"),
            ModelAttemptAudit(2, "rate_limit", 3.0, error_code="rate_limit"),
        ),
    )

    with generation_phase("planner"):
        mapped = map_generation_exception(error)

    assert mapped.code == "PROVIDER_RATE_LIMITED"
    assert mapped.status_code == 503
    assert mapped.retryable is True
    assert "Token" in mapped.message
    assert "4" in mapped.message
    expected = {
        "failure_phase": "planner",
        "provider": "opencode_go",
        "model": "deepseek-v4.1-flash",
        "provider_status_code": 429,
        "provider_error_code": "tokens_per_minute",
        "provider_error_type": "rate_limit_error",
        "provider_request_id": "req-token-safe",
        "rate_limit_category": "TOKEN_RATE_LIMIT",
        "retry_after_seconds": 4.0,
        "suggested_wait_seconds": 4.0,
        "retry_count": 1,
        "attempt_count": 2,
    }
    assert {key: mapped.details[key] for key in expected} == expected
    response = to_error_response(mapped)
    projection = response.error.audit.model_invocations[0] if response.error.audit else None
    assert projection is not None
    assert projection.rate_limit_category == "TOKEN_RATE_LIMIT"
    assert projection.retry_after_seconds == 4.0
    assert projection.suggested_wait_seconds == 4.0
    assert "RAW_PROVIDER_BODY_SECRET" not in json.dumps(response.model_dump())
    assert "RAW_PROVIDER_BODY_SECRET" not in json.dumps(mapped.details)
    assert mapped.failure_diagnostic is not None
    diagnostic = mapped.failure_diagnostic
    assert diagnostic.rate_limit_category == "TOKEN_RATE_LIMIT"
    assert diagnostic.retry_after_seconds == 4.0
    assert diagnostic.provider_error_code == "tokens_per_minute"
    assert "RAW_PROVIDER_BODY_SECRET" not in json.dumps(diagnostic.to_dict())


def _saved_opencode_route() -> ProviderRoute:
    profile = resolve_provider_profile(OPENCODE_GO_PROVIDER_ID, "deepseek-v4.1-flash")
    return ProviderRoute(
        operation="character_generation",
        provider_id=OPENCODE_GO_PROVIDER_ID,
        model_id="deepseek-v4.1-flash",
        profile=profile,
        base_url=OPENCODE_GO_BASE_URL,
        source="user_settings",
    )


def test_generic_environment_key_is_not_borrowed_across_providers() -> None:
    deepseek_route = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-pro",
        profile=PROVIDER_PROFILES["deepseek"],
        base_url=PROVIDER_PROFILES["deepseek"].default_base_url,
        source="user_settings",
    )
    environment = {
        "NPC_LLM_PROVIDER": "opencode_go",
        "NPC_LLM_MODEL": "deepseek-v4.1-flash",
        "NPC_LLM_API_KEY": "opencode-only-key",
    }
    with pytest.raises(ModelConfigurationError, match="no API key"):
        LiveLLMSettings.from_environment(
            environment,
            runtime_route=deepseek_route,
        )

    bound = LiveLLMSettings.from_environment(
        {**environment, "DEEPSEEK_API_KEY": "deepseek-bound-key"},
        runtime_route=deepseek_route,
    )
    assert bound.api_key == "deepseek-bound-key"


def test_opencode_go_connection_probe_and_real_client_share_endpoint_model_auth_and_header() -> None:
    from agents.openai_provider import OpenAIChatClient
    from web.services.llm_provider_settings import ProviderConnectionTester

    route = _saved_opencode_route()
    probe_capture: dict[str, object] = {}

    def probe_handler(request: httpx.Request) -> httpx.Response:
        probe_capture["url"] = str(request.url)
        probe_capture["headers"] = {k.lower(): v for k, v in request.headers.items()}
        probe_capture["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    result = ProviderConnectionTester(
        transport=httpx.MockTransport(probe_handler)
    ).test(route, "placeholder-key")
    assert result.outcome == "SUCCEEDED"

    sdk_capture: dict[str, object] = {}

    class _FakeOpenAI:
        def __init__(self, **options: object) -> None:
            sdk_capture.update(options)
            self.chat = type(
                "_Chat",
                (),
                {
                    "completions": type(
                        "_Completions",
                        (),
                        {
                            "create": lambda self, **request: _simple_response(
                                request, sdk_capture
                            )
                        },
                    )()
                },
            )()

    import agents.openai_provider as provider_module

    original_openai = provider_module.openai.OpenAI
    provider_module.openai.OpenAI = _FakeOpenAI
    try:
        client = OpenAIChatClient(
            api_key="placeholder-key",
            provider=route.provider_id,
            base_url=route.base_url,
            timeout_seconds=5,
            request_options=dict(route.profile.provider_options),
            default_headers=dict(route.profile.default_headers),
        )
        client.complete(
            model=route.model_id,
            messages=[{"role": "user", "content": "Reply with OK."}],
            tools=[],
            timeout_seconds=5,
        )
    finally:
        provider_module.openai.OpenAI = original_openai

    assert probe_capture["url"] == (
        "https://opencode.ai/inference/go/openai/v1/chat/completions"
    )
    assert str(sdk_capture["base_url"]) == OPENCODE_GO_BASE_URL.rstrip("/")
    sdk_default_headers = {
        k.lower(): v for k, v in dict(sdk_capture["default_headers"]).items()
    }
    assert probe_capture["headers"]["x-opencode-session"] == (
        sdk_default_headers["x-opencode-session"]
    )
    assert probe_capture["headers"]["authorization"] == "Bearer placeholder-key"
    assert sdk_capture["api_key"] == "placeholder-key"
    assert probe_capture["body"]["model"] == route.model_id
    assert sdk_capture["request"]["model"] == route.model_id


def _simple_response(request: dict[str, object], capture: dict[str, object]):
    capture["request"] = request
    return type(
        "_Response",
        (),
        {
            "choices": [
                type(
                    "_Choice",
                    (),
                    {
                        "finish_reason": "stop",
                        "message": type(
                            "_Message", (), {"content": "OK", "tool_calls": None}
                        )(),
                    },
                )()
            ],
            "usage": None,
            "_request_id": "synthetic",
        },
    )()
