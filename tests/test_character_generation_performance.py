from __future__ import annotations

import base64
import json
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from agents import (
    AgentPrompt,
    CancellationToken,
    InvocationPolicy,
    LiveLLMAdapter,
    ModelDeadlineExceededError,
    ModelOutputTruncatedError,
    ModelRateLimitError,
    ModelTimeoutError,
    OperationDeadline,
    ProviderClientError,
    ProviderCompletion,
    default_invocation_context,
    invocation_context,
)
from agents.character_generation_policy import (
    BASE_OUTPUT_TOKEN_BUDGETS,
    REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS,
    character_generation_reasoning_plan,
    resolve_character_generation_stage_reasoning,
)
from agents.character_generation_v2_checkpoints import CharacterGenerationCheckpointStore
from agents.errors import ModelProviderError
from agents.models import ModelUsage, summarize_model_usage
from agents.openai_provider import OpenAIChatClient
from agents.provider_profiles import PROVIDER_PROFILES, ProviderRoute
from character_intelligence.context import assemble_character_planning_context_v2
from character_intelligence.intent import CharacterDesignIntent
from character_intelligence.planner import CharacterDesignPlan
from character_intelligence.planner.character_concept_v2 import (
    validate_character_concept_search_response,
)
from character_intelligence.planner.character_planner_v2 import build_character_planner_prompt
from character_intelligence.planner.concept_search_v2 import (
    build_concept_search_prompt,
    build_concept_selector_prompt,
)
from combat_semantics import CombatRoleProfile
from web.app import create_app
from web.errors import WebApplicationError, map_generation_exception
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry
from web.services.llm_provider_settings import (
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
    ResolvedLiveProviderConfiguration,
)


class _VirtualClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _ScriptedProviderClient:
    def __init__(
        self,
        outcomes: list[Any],
        *,
        clock: _VirtualClock | None = None,
        timeout_elapsed: float = 1.0,
    ) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[dict[str, Any]] = []
        self.calls = 0
        self.clock = clock
        self.timeout_elapsed = timeout_elapsed

    def complete(self, **request: Any) -> ProviderCompletion:
        self.calls += 1
        self.requests.append(dict(request))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            if self.clock is not None:
                self.clock.advance(self.timeout_elapsed)
            raise outcome
        if self.clock is not None:
            self.clock.advance(0.5)
        return outcome


def _context():
    profile = CombatRoleProfile(primary_role="support", secondary_roles=("control",))
    plan = CharacterDesignPlan.from_intent(
        CharacterDesignIntent(
            raw_request="设计一个冷静但不冷漠的辅助角色",
            combat_role_profile=profile,
        )
    )
    return assemble_character_planning_context_v2(
        plan,
        request={
            "request_id": "performance_test_001",
            "hard_constraints": ["faction=faction_005"],
            "soft_preferences": ["冷静但不冷漠"],
            "desired_connections": [],
            "combat_role_profile": profile.to_dict(),
        },
        canon_records={},
        project_roster_records=(),
        combat_role_profiles={},
    )


def _search_prompt(*, reasoning_mode: str = "balanced") -> AgentPrompt:
    return build_concept_search_prompt(_context(), reasoning_mode=reasoning_mode)


def _selector_prompt(*, reasoning_mode: str = "balanced") -> AgentPrompt:
    seeds = validate_character_concept_search_response(_search_output())
    return build_concept_selector_prompt(
        _context(),
        seeds,
        reasoning_mode=reasoning_mode,
    )


def _planner_prompt(*, reasoning_mode: str = "balanced") -> AgentPrompt:
    return build_character_planner_prompt(
        _context(),
        reasoning_mode=reasoning_mode,
    )


def _search_output() -> dict[str, object]:
    return {
        "concepts": [
            {
                "concept_id": f"concept_{index}",
                "one_line_identity": f"Direction {index} identity.",
                "dramatic_axis": f"Direction {index} chooses between duty and trust.",
                "character_contradiction": f"Direction {index} seeks control while fearing dependence.",
                "player_hook": f"Direction {index} invites the player to test a promise.",
                "relationship_axis": f"Direction {index} builds tension through risk.",
                "gameplay_fantasy": f"Direction {index} protects allies in a short window.",
                "bias_rule": f"Direction {index} shifts a visible local rule within sight.",
                "visual_anchor": f"Direction {index} has a clear asymmetrical silhouette.",
                "differentiation_basis": [f"Direction {index} uses a different pressure source."],
                "major_risk": f"Direction {index} could feel familiar if not sharpened.",
            }
            for index in range(1, 4)
        ]
    }


def _sse_text() -> str:
    return json.dumps(_search_output(), ensure_ascii=False)


@pytest.fixture(autouse=True)
def _isolated_provider_settings(tmp_path, monkeypatch):
    store_init = LocalLLMProviderSettingsStore.__init__

    def isolated_store(self, path=None, **kwargs):
        store_init(
            self,
            path if path is not None else tmp_path / "provider-settings.json",
            **kwargs,
        )

    monkeypatch.setattr(LocalLLMProviderSettingsStore, "__init__", isolated_store)


@pytest.fixture(autouse=True)
def _loopback_testclient(monkeypatch):
    from starlette.testclient import TestClient as StarletteTestClient

    original_init = StarletteTestClient.__init__

    def init(self, *args, **kwargs):
        if "client" not in kwargs and "base_url" not in kwargs:
            kwargs["client"] = ("127.0.0.1", 45555)
            kwargs["base_url"] = "http://127.0.0.1:8000"
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(StarletteTestClient, "__init__", init)


# 1. Long full attempt timeout must not repeat two more 180-second attempts.
def test_full_attempt_read_timeout_stops_without_blind_retry() -> None:
    clock = _VirtualClock()
    sleeps: list[float] = []
    client = _ScriptedProviderClient(
        [ProviderClientError("timeout", retryable=True, timeout_kind="READ_TIMEOUT")],
        clock=clock,
        timeout_elapsed=178.0,
    )
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        timeout_seconds=180.0,
        max_retries=2,
        sleep=sleeps.append,
        monotonic=clock,
    )
    with pytest.raises(ModelTimeoutError) as captured:
        with default_invocation_context(
            budget_seconds=600.0,
            max_attempts=3,
            attempt_timeout_cap=180.0,
            retry_backoff_seconds=0.5,
        ):
            adapter.generate(_search_prompt())

    assert client.calls == 1
    assert sleeps == []
    audit = captured.value.audit
    assert audit is not None
    assert audit.retry_count == 0
    assert audit.timeout_classification == "READ_TIMEOUT"
    assert audit.retry_stop_reason == "FULL_ATTEMPT_TIMEOUT"
    assert audit.attempts[0].attempt_latency_ms == pytest.approx(178_000.0)
    mapped = map_generation_exception(captured.value)
    assert mapped.code == "PROVIDER_TIMEOUT"
    assert mapped.details["retry_stop_reason"] == "FULL_ATTEMPT_TIMEOUT"
    assert mapped.details["timeout_classification"] == "READ_TIMEOUT"
    assert "没有自动重试" in mapped.message


@pytest.mark.parametrize("model", ("deepseek-v4.1-flash", "glm-5.3-flash"))
def test_slow_go_search_receives_the_spare_budget_and_respects_caps(model: str) -> None:
    from agents.character_generation_policy import initial_search_timeout

    profile = PROVIDER_PROFILES["opencode_go"]
    timeout = initial_search_timeout(
        profile, model, None, remaining_seconds=575, timeout_failover=False,
    )
    assert timeout == 215
    assert initial_search_timeout(
        profile, "unrelated-go-model", None, remaining_seconds=600, timeout_failover=False,
    ) is None
    assert initial_search_timeout(
        profile, model, "https://example.invalid", remaining_seconds=600, timeout_failover=False,
    ) is None
    clock = _VirtualClock()

    class SlowSearch(_ScriptedProviderClient):
        def complete(self, **request):
            if request["timeout_seconds"] < 205:
                clock.advance(request["timeout_seconds"])
                raise ProviderClientError("timeout", retryable=True, timeout_kind="READ_TIMEOUT")
            clock.advance(205)
            return super().complete(**request)

    client = SlowSearch([ProviderCompletion(text="{}", finish_reason="stop")])
    adapter = LiveLLMAdapter(client, provider="opencode_go", model=model, monotonic=clock)
    prompt = replace(_search_prompt(), request_timeout_seconds=timeout)
    with default_invocation_context(budget_seconds=575, attempt_timeout_cap=180):
        with pytest.raises(ModelTimeoutError):
            adapter.generate(prompt)
    with default_invocation_context(budget_seconds=575, attempt_timeout_cap=600):
        turn = adapter.generate(prompt)
    assert turn.invocation.attempts[0].effective_attempt_timeout_ms == 215000
    assert turn.invocation.retry_count == 0


def test_extended_search_does_not_retry_a_long_gateway_stall() -> None:
    clock = _VirtualClock()
    client = _ScriptedProviderClient(
        [ProviderClientError("timeout", retryable=True, timeout_kind="READ_TIMEOUT")],
        clock=clock, timeout_elapsed=181.39,
    )
    adapter = LiveLLMAdapter(
        client, provider="opencode_go", model="deepseek-v4.1-flash", monotonic=clock,
    )
    with default_invocation_context(budget_seconds=600, attempt_timeout_cap=240):
        with pytest.raises(ModelTimeoutError) as failure:
            adapter.generate(replace(_search_prompt(), request_timeout_seconds=240))
    assert client.calls == 1
    assert failure.value.audit.retry_stop_reason == "FULL_ATTEMPT_TIMEOUT"
    message = map_generation_exception(failure.value).message
    assert "181.4" in message and "240" in message


def test_openai_timeout_classification_uses_sdk_exception_chain() -> None:
    class _RaisingCompletions:
        def __init__(self, error: BaseException) -> None:
            self.error = error

        def create(self, **_request: Any):
            raise self.error

    request = httpx.Request("POST", "http://example.invalid/v1/chat/completions")
    sdk_timeout = openai.APITimeoutError(request=request)
    sdk_timeout.__cause__ = httpx.ReadTimeout("read timed out")
    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(completions=_RaisingCompletions(sdk_timeout))
        ),
    )
    with pytest.raises(ProviderClientError) as captured:
        client.complete(
            model="deepseek-v4-pro",
            messages=[],
            tools=[],
            timeout_seconds=180,
        )
    assert captured.value.kind == "timeout"
    assert captured.value.timeout_kind == "READ_TIMEOUT"

    connect_client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(
            chat=SimpleNamespace(
                completions=_RaisingCompletions(
                    httpx.ConnectTimeout("connect timed out")
                )
            )
        ),
    )
    with pytest.raises(ProviderClientError) as connect_captured:
        connect_client.complete(
            model="deepseek-v4-pro",
            messages=[],
            tools=[],
            timeout_seconds=180,
        )
    assert connect_captured.value.kind == "timeout"
    assert connect_captured.value.timeout_kind == "CONNECT_TIMEOUT"


# 2. Fast connection failures still get bounded retries.
def test_fast_connect_timeout_retries_bounded_then_succeeds() -> None:
    clock = _VirtualClock()
    sleeps: list[float] = []
    client = _ScriptedProviderClient(
        [
            ProviderClientError("timeout", retryable=True, timeout_kind="CONNECT_TIMEOUT"),
            ProviderClientError("timeout", retryable=True, timeout_kind="CONNECT_TIMEOUT"),
            ProviderCompletion(text=_sse_text(), finish_reason="stop"),
        ],
        clock=clock,
        timeout_elapsed=0.4,
    )
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        timeout_seconds=180.0,
        max_retries=2,
        sleep=sleeps.append,
        monotonic=clock,
    )
    turn = adapter.generate(_search_prompt())
    assert client.calls == 3
    assert sleeps == [0.5, 1.0]
    assert turn.invocation.retry_count == 2
    assert turn.invocation.retry_wait_ms == pytest.approx(1_500.0)
    assert turn.invocation.attempts[0].timeout_classification == "CONNECT_TIMEOUT"


# 3. 429 Retry-After remains intact and is recorded as retry wait.
def test_rate_limit_retry_after_is_preserved() -> None:
    clock = _VirtualClock()
    sleeps: list[float] = []
    client = _ScriptedProviderClient(
        [
            ProviderClientError(
                "rate_limit",
                retryable=True,
                status_code=429,
                retry_after_seconds=2.5,
                rate_limit_category="REQUEST_RATE_LIMIT",
            ),
            ProviderCompletion(text=_sse_text(), finish_reason="stop"),
        ],
        clock=clock,
    )
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        timeout_seconds=30.0,
        max_retries=1,
        sleep=sleeps.append,
        monotonic=clock,
    )
    turn = adapter.generate(_search_prompt())
    assert client.calls == 2
    assert sleeps == [2.5]
    assert turn.invocation.retry_count == 1
    assert turn.invocation.retry_wait_ms == pytest.approx(2500.0)


# 4. Quota exhaustion is non-recoverable and never retried.
def test_quota_exhaustion_fails_without_repeated_request() -> None:
    client = _ScriptedProviderClient(
        [
            ProviderClientError(
                "rate_limit",
                retryable=True,
                status_code=429,
                rate_limit_category="QUOTA_EXHAUSTED",
            )
        ]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        max_retries=3,
        sleep=lambda _seconds: None,
    )
    with pytest.raises(ModelRateLimitError) as captured:
        adapter.generate(_search_prompt())
    assert client.calls == 1
    assert captured.value.rate_limit_category == "QUOTA_EXHAUSTED"
    assert captured.value.audit.retry_stop_reason == "NON_RECOVERABLE_PROVIDER_ERROR"


# 5. Cancellation and deadline remain effective before dispatch.
def test_cancellation_and_deadline_stop_before_provider_call() -> None:
    clock = _VirtualClock()
    deadline = OperationDeadline(5.0, monotonic=clock)
    policy = InvocationPolicy(
        max_attempts=3,
        attempt_timeout_cap=180.0,
        retry_backoff_seconds=0.5,
        operation_deadline_seconds=1.0,
    )
    token = CancellationToken()
    client = _ScriptedProviderClient([ProviderCompletion(text=_sse_text())], clock=clock)
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        timeout_seconds=180.0,
        max_retries=2,
        monotonic=clock,
    )
    token.cancel()
    with pytest.raises(Exception):
        with invocation_context(
            deadline=deadline,
            cancellation=token,
            policy=policy,
        ):
            adapter.generate(_search_prompt())
    assert client.calls == 0

    expired = _VirtualClock()
    deadline2 = OperationDeadline(5.0, monotonic=expired)
    expired.advance(10.0)
    adapter2 = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        timeout_seconds=180.0,
        max_retries=2,
        monotonic=expired,
    )
    with pytest.raises(ModelDeadlineExceededError) as captured:
        with invocation_context(
            deadline=deadline2,
            cancellation=CancellationToken(),
            policy=policy,
        ):
            adapter2.generate(_search_prompt())
    assert client.calls == 0
    assert captured.value.audit.retry_stop_reason == "INSUFFICIENT_REMAINING_BUDGET"


# 6 & 7. Reasoning token extraction, visible output safety and unknown values.
def _openai_usage_client(usage_obj: Any) -> OpenAIChatClient:
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"ok":true}', tool_calls=None),
            )
        ],
        usage=usage_obj,
        _request_id="req_reasoning",
    )

    class _Completions:
        def create(self, **_request):
            return completion

    return OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
    )


def test_reasoning_tokens_extract_without_double_count_or_fabrication() -> None:
    usage = SimpleNamespace(
        prompt_tokens=100,
        completion_tokens=200,
        total_tokens=300,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=70),
    )
    result = _openai_usage_client(usage).complete(
        model="deepseek-v4-pro",
        messages=[],
        tools=[],
        timeout_seconds=10,
    )
    assert result.usage is not None
    assert result.usage.reasoning_tokens == 70
    assert result.usage.visible_output_tokens == 130
    assert result.usage.output_tokens == 200

    missing = _openai_usage_client(
        SimpleNamespace(prompt_tokens=100, completion_tokens=200, total_tokens=300)
    ).complete(
        model="deepseek-v4-pro",
        messages=[],
        tools=[],
        timeout_seconds=10,
    )
    assert missing.usage is not None
    assert missing.usage.reasoning_tokens is None
    assert missing.usage.visible_output_tokens is None

    incomplete = _openai_usage_client(
        SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=None,
            total_tokens=100,
            completion_tokens_details={"reasoning_tokens": 30},
        )
    ).complete(
        model="deepseek-v4-pro",
        messages=[],
        tools=[],
        timeout_seconds=10,
    )
    assert incomplete.usage is not None
    assert incomplete.usage.reasoning_tokens == 30
    assert incomplete.usage.visible_output_tokens is None

    top_level_only = _openai_usage_client(
        SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=80,
            total_tokens=180,
            reasoning_tokens=20,
        )
    ).complete(
        model="deepseek-v4-pro",
        messages=[],
        tools=[],
        timeout_seconds=10,
    )
    assert top_level_only.usage is not None
    assert top_level_only.usage.reasoning_tokens == 20
    assert top_level_only.usage.visible_output_tokens is None

    summary = summarize_model_usage(
        (
            SimpleNamespace(usage=ModelUsage(100, 200, 300, reasoning_tokens=70, visible_output_tokens=130)),
            SimpleNamespace(usage=ModelUsage(None, None, None)),
        )
    )
    assert summary.reasoning_tokens == 70
    assert summary.visible_output_tokens == 130


# 8 & 9. Three generation modes obey provider/model capability boundaries.
def _capture_request(
    provider: str,
    model: str,
    prompt: AgentPrompt,
) -> dict[str, Any]:
    client = _ScriptedProviderClient(
        [ProviderCompletion(text=_sse_text(), finish_reason="stop")]
    )
    adapter = LiveLLMAdapter(
        client,
        provider=provider,
        model=model,
        max_retries=0,
        sleep=lambda _seconds: None,
    )
    turn = adapter.generate(prompt)
    return {"request": client.requests[0], "audit": turn.invocation}


@pytest.mark.parametrize(
    "purpose",
    ("character_concept_search_v2", "character_concept_selection_v2", "character_planner_v1", "generation"),
)
def test_go_sdk_request_omits_completion_and_reasoning_limits(purpose: str) -> None:
    requests = []

    def complete(**request):
        requests.append(request)
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content='{}', tool_calls=None), finish_reason="stop",
            )],
            usage=None,
        )

    client = OpenAIChatClient(
        api_key="placeholder-test-key",
        sdk_client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete))),
    )
    adapter = LiveLLMAdapter(client, provider="opencode_go", model="deepseek-v4.1-flash")
    turn = adapter.generate(replace(_search_prompt(), invocation_purpose=purpose))
    assert len(requests) == 1
    assert not {"max_tokens", "max_completion_tokens", "thinking", "reasoning_effort", "extra_body"} & requests[0].keys()
    assert turn.invocation.effective_thinking_mode == "provider_default"
    assert turn.invocation.effective_max_output_tokens is None


def test_unsupported_provider_receives_no_unknown_reasoning_fields() -> None:
    result = _capture_request(
        "opencode_go",
        "deepseek-v4.1-flash",
        _search_prompt(reasoning_mode="deep"),
    )
    request = result["request"]
    for forbidden in ("thinking", "reasoning_effort", "temperature"):
        assert forbidden not in request
    assert result["audit"].effective_thinking_mode == "provider_default"
    assert result["audit"].effective_reasoning_effort is None
    assert "max_output_tokens" not in request
    assert result["audit"].effective_max_output_tokens is None

    unknown = _capture_request(
        "openai_compatible",
        "custom-local-model",
        _planner_prompt(reasoning_mode="deep"),
    )
    assert "thinking" not in unknown["request"]
    assert "reasoning_effort" not in unknown["request"]
    assert "temperature" not in unknown["request"]
    assert unknown["audit"].effective_thinking_mode == "provider_default"


def test_fast_balanced_deep_modes_map_to_capability_safe_parameters() -> None:
    # DeepSeek reasoning model: explicit thinking toggle only; no bounded effort field.
    fast_search = _capture_request(
        "deepseek", "deepseek-v4-pro", _search_prompt(reasoning_mode="fast")
    )
    assert fast_search["request"]["thinking"] == "disabled"
    assert "temperature" not in fast_search["request"]
    assert fast_search["audit"].effective_thinking_mode == "disabled"

    balanced_planner = _capture_request(
        "deepseek", "deepseek-v4-pro", _planner_prompt(reasoning_mode="balanced")
    )
    assert balanced_planner["request"]["thinking"] == "disabled"
    assert "reasoning_effort" not in balanced_planner["request"]
    assert "temperature" not in balanced_planner["request"]
    assert balanced_planner["audit"].effective_thinking_mode == "disabled"
    decision = resolve_character_generation_stage_reasoning(
        PROVIDER_PROFILES["deepseek"], "deepseek-v4-pro", "planner", "balanced"
    )
    assert decision.fallback_reason == "BOUNDED_REASONING_UNSUPPORTED"
    assert "回退为关闭额外思考" in decision.note

    deep_search = _capture_request(
        "deepseek", "deepseek-v4-pro", _search_prompt(reasoning_mode="deep")
    )
    assert deep_search["request"]["thinking"] == "enabled"
    assert "temperature" not in deep_search["request"]
    assert deep_search["audit"].effective_thinking_mode == "enabled"

    deep_selector = _capture_request(
        "deepseek", "deepseek-v4-pro", _selector_prompt(reasoning_mode="deep")
    )
    assert deep_selector["request"]["thinking"] == "disabled"
    assert deep_selector["audit"].effective_thinking_mode == "disabled"

    deep_generator = resolve_character_generation_stage_reasoning(
        PROVIDER_PROFILES["deepseek"], "deepseek-v4-pro", "generator", "deep"
    )
    assert deep_generator.effective_thinking_mode == "disabled"
    assert deep_generator.output_token_budget == BASE_OUTPUT_TOKEN_BUDGETS["generator"]

    # OpenAI reasoning model: bounded reasoning_effort only; never with temperature.
    openai_planner = _capture_request(
        "openai", "gpt-5", _planner_prompt(reasoning_mode="balanced")
    )
    assert openai_planner["request"]["reasoning_effort"] == "medium"
    assert "temperature" not in openai_planner["request"]
    assert openai_planner["audit"].effective_reasoning_effort == "medium"

    openai_deep = _capture_request(
        "openai", "gpt-5", _search_prompt(reasoning_mode="deep")
    )
    assert openai_deep["request"]["reasoning_effort"] == "high"
    assert "temperature" not in openai_deep["request"]

    openai_selector = resolve_character_generation_stage_reasoning(
        PROVIDER_PROFILES["openai"], "gpt-5", "concept_selector", "deep"
    )
    assert openai_selector.effective_thinking_mode == "provider_default"
    assert openai_selector.request_overrides == {}

    # OpenCode Go: no assumptions; every mode stays provider default with no injected field.
    for mode in ("fast", "balanced", "deep"):
        prompt = _search_prompt(reasoning_mode=mode)
        result = _capture_request(
            "opencode_go",
            "deepseek-v4.1-flash",
            prompt,
        )
        for forbidden in ("thinking", "reasoning_effort", "temperature"):
            assert forbidden not in result["request"]
        assert result["audit"].effective_thinking_mode == "provider_default"
        assert "max_output_tokens" not in result["request"]
        assert result["audit"].effective_max_output_tokens is None

    assert character_generation_reasoning_plan(
        PROVIDER_PROFILES["deepseek"], "deepseek-v4-pro", "balanced"
    )[2]["fallback_reason"] == "BOUNDED_REASONING_UNSUPPORTED"


# 10. All four stages keep the same Provider/model and per-stage budgets in every mode.
class _ModeCaptureModel(OfflineCharacterGenerationV2Model):
    def __init__(self, *, provider: str, model: str) -> None:
        self.provider = provider
        self.model = model
        self.prompts: list[AgentPrompt] = []

    def generate(self, prompt: AgentPrompt):
        self.prompts.append(prompt)
        turn = super().generate(prompt)
        if turn.invocation is not None:
            turn = replace(
                turn,
                invocation=replace(
                    turn.invocation,
                    provider=self.provider,
                    model=self.model,
                    effective_thinking_mode=(
                        resolve_character_generation_stage_reasoning(
                            PROVIDER_PROFILES["deepseek"],
                            "deepseek-v4-pro",
                            "concept_search" if prompt.response_format == "character_concept_search"
                            else "concept_selector" if prompt.response_format == "character_concept_selection"
                            else "planner" if prompt.response_format == "character_planner_proposal"
                            else "generator",
                            prompt.reasoning_mode or "balanced",
                        ).effective_thinking_mode
                    ),
                    effective_max_output_tokens=prompt.max_output_tokens,
                ),
            )
        return turn


@pytest.mark.parametrize("mode", ["fast", "balanced", "deep"])
def test_four_stage_unified_route_and_budgets_for_each_mode(tmp_path, mode: str) -> None:
    route = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-pro",
        profile=PROVIDER_PROFILES["deepseek"],
        source="test",
    )
    configuration = ResolvedLiveProviderConfiguration(
        route=route,
        api_key="test-key",
        source="test",
        generation_mode=mode,
    )
    models: list[_ModeCaptureModel] = []

    def factory(**options):
        if options.get("runtime_route") is None:
            return OfflineCharacterGenerationV2Model()
        model = _ModeCaptureModel(provider=route.provider_id, model=route.model_id)
        models.append(model)
        return model

    application = build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "test-key"},
        model_factory=factory,
        generation_mode="live",
        live_provider_resolver=lambda: configuration,
    )
    response = application.prepare_live_job(
        CharacterGenerationRequestDTO(
            brief="设计一名都市辅助角色。",
            request_id=f"mode_{mode}",
        )
    ).work()

    assert len(models) == 1
    prompts = models[0].prompts
    assert [prompt.response_format for prompt in prompts] == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert all((item.provider, item.model) == ("deepseek", "deepseek-v4-pro") for item in response.model_invocations)
    assert {item.purpose for item in response.model_invocations} == {
        "character_concept_search_v2",
        "character_concept_selection_v2",
        "character_planner_v1",
        "generation",
    }
    decisions = {
        prompt.response_format: resolve_character_generation_stage_reasoning(
            PROVIDER_PROFILES["deepseek"],
            "deepseek-v4-pro",
            "concept_search" if prompt.response_format == "character_concept_search"
            else "concept_selector" if prompt.response_format == "character_concept_selection"
            else "planner" if prompt.response_format == "character_planner_proposal"
            else "generator",
            mode,
        )
        for prompt in prompts
    }
    for prompt in prompts:
        assert prompt.max_output_tokens == decisions[prompt.response_format].output_token_budget
        assert prompt.reasoning_mode == mode
        assert prompt.timeout_retry_policy == "character_generation_v2"
    assert decisions["character_concept_search"].output_token_budget == (
        REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS["concept_search"]
        if mode == "deep"
        else BASE_OUTPUT_TOKEN_BUDGETS["concept_search"]
    )
    assert decisions["character_planner_proposal"].output_token_budget == (
        REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS["planner"]
        if mode == "deep"
        else BASE_OUTPUT_TOKEN_BUDGETS["planner"]
    )


# 11. Truncation is classified as OUTPUT_TOKEN_BUDGET_EXCEEDED with stage and budget.
def test_output_truncation_reports_budget_stage_and_no_expansion_retry() -> None:
    prompt = replace(_search_prompt(), max_output_tokens=5000)
    client = _ScriptedProviderClient(
        [ProviderCompletion(text='{"concepts": [', finish_reason="length")]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        max_retries=2,
        sleep=lambda _seconds: None,
    )
    with pytest.raises(ModelOutputTruncatedError) as captured:
        adapter.generate(prompt)
    assert client.calls == 1
    assert captured.value.output_token_budget == prompt.max_output_tokens
    mapped = map_generation_exception(captured.value)
    assert mapped.code == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
    assert mapped.status_code == 502
    assert mapped.retryable is False
    assert mapped.details["reason_code"] == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
    assert mapped.details["failure_phase"] == "concept_search"
    assert mapped.details["output_token_budget"] == prompt.max_output_tokens
    assert mapped.details["finish_reason"] == "length"


# 12. High-fidelity legal fixture sizes fit the configured budgets.
def test_legal_fixture_shapes_fit_stage_output_budgets() -> None:
    search_fixture = json.dumps(_search_output(), ensure_ascii=False, separators=(",", ":"))
    assert len(search_fixture) / 4 < BASE_OUTPUT_TOKEN_BUDGETS["concept_search"]
    for stage, minimum in {
        "concept_search": 4000,
        "concept_selector": 1000,
        "planner": 5000,
        "generator": 3000,
    }.items():
        assert BASE_OUTPUT_TOKEN_BUDGETS[stage] >= minimum
        assert REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS[stage] > BASE_OUTPUT_TOKEN_BUDGETS[stage]
    decision = resolve_character_generation_stage_reasoning(
        PROVIDER_PROFILES["deepseek"], "deepseek-v4-pro", "concept_search", "balanced"
    )
    assert decision.output_token_budget == BASE_OUTPUT_TOKEN_BUDGETS["concept_search"]


# 13-15 helpers for API recovery tests.
class _FailOnceModel(OfflineCharacterGenerationV2Model):
    def __init__(self, fail_format: str) -> None:
        self.fail_format = fail_format
        self.failed = False
        self.formats: list[str] = []

    def generate(self, prompt: AgentPrompt):
        self.formats.append(prompt.response_format)
        if prompt.response_format == self.fail_format and not self.failed:
            self.failed = True
            raise ModelProviderError("synthetic provider failure")
        return super().generate(prompt)


def _live_api_application(tmp_path, model: OfflineCharacterGenerationV2Model, *, mode: str = "balanced"):
    route = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-flash",
        profile=PROVIDER_PROFILES["deepseek"],
        source="test",
    )
    configuration = ResolvedLiveProviderConfiguration(
        route=route,
        api_key="test-key",
        source="test",
        generation_mode=mode,
    )
    service = build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "test-key"},
        model_factory=lambda **_kwargs: model,
        generation_mode="live",
        live_provider_resolver=lambda: configuration,
    )
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=2,
        timeout_seconds=10,
        ttl_seconds=120,
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    app = create_app(
        generation_service=service,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )
    return service, app, registry


def _wait_terminal(client: TestClient, job_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"FAILED", "SUCCEEDED", "CANCELLED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("live job did not settle")


def _resume_after_failure(tmp_path, fail_format: str):
    model = _FailOnceModel(fail_format)
    service, app, registry = _live_api_application(tmp_path, model)
    request_id = f"resume_{fail_format}"
    with TestClient(app) as client:
        submitted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "设计一名测试角色。", "request_id": request_id},
        )
        assert submitted.status_code == 202
        job_id = submitted.json()["job_id"]
        failed = _wait_terminal(client, job_id)
        assert failed["status"] == "FAILED"
        assert failed["resume_available"] is True
        expected_stage = "planner" if fail_format == "character_planner_proposal" else "generator"
        assert failed["resume_stage"] == expected_stage
        formats_before = list(model.formats)
        resumed = client.post(f"/api/characters/generate/jobs/{job_id}/resume")
        assert resumed.status_code == 202
        completed = _wait_terminal(client, resumed.json()["job_id"])
        assert completed["status"] == "SUCCEEDED"
        result = completed["result"]
        assert result["audit"]["resumed_from_stage"] == expected_stage
        # Only stages at/after the failed stage run again.
        formats_after = model.formats[len(formats_before):]
        if expected_stage == "planner":
            assert formats_after == [
                "character_planner_proposal",
                "character_draft_proposal_v1",
            ]
        else:
            assert formats_after == ["character_draft_proposal_v1"]
        assert [item["purpose"] for item in result["model_invocations"]] == [
            "character_concept_search_v2",
            "character_concept_selection_v2",
            "character_planner_v1",
            "generation",
        ]
    registry.shutdown()
    return service, failed, result


def test_planner_and_generator_resume_do_not_repeat_completed_stages(tmp_path) -> None:
    service, _failed, _result = _resume_after_failure(tmp_path / "planner", "character_planner_proposal")
    assert service.checkpoint_store.get("resume_character_planner_proposal") is None
    service2, _failed2, _result2 = _resume_after_failure(tmp_path / "generator", "character_draft_proposal_v1")
    assert service2.checkpoint_store.get("resume_character_draft_proposal_v1") is None


def test_checkpoint_binding_mismatch_rejects_reuse_without_provider_call(tmp_path) -> None:
    model = _FailOnceModel("character_planner_proposal")
    service, app, registry = _live_api_application(tmp_path, model)
    request_id = "checkpoint_mismatch"
    with TestClient(app) as client:
        submitted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "设计一名检查点测试角色。", "request_id": request_id},
        )
        assert submitted.status_code == 202
        failed = _wait_terminal(client, submitted.json()["job_id"])
        assert failed["resume_available"] is True
    checkpoint = service.checkpoint_store.get(request_id)
    assert checkpoint is not None
    calls_before = len(model.formats)

    tampered_cases = [
        ("contract_version", replace(checkpoint, contract_version="future-contract/9")),
        ("request_id", replace(checkpoint, request_id="other_request")),
        ("user_requirement_fingerprint", replace(checkpoint, user_requirement_fingerprint="bad")),
        ("context_fingerprint", replace(checkpoint, context_fingerprint="bad")),
        ("authorization_fingerprint", replace(checkpoint, authorization_fingerprint="bad")),
        ("model_config_fingerprint", replace(checkpoint, model_config_fingerprint="bad")),
        ("selected_concept_id", replace(checkpoint, selected_concept_id="other_concept")),
    ]
    for name, tampered in tampered_cases:
        with pytest.raises(WebApplicationError) as captured:
            service.prepare_resume_live_job(tampered)
        assert captured.value.code == "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE", name
        assert captured.value.status_code == 409
        assert captured.value.details["reason_code"].startswith("CHECKPOINT_")
    assert len(model.formats) == calls_before
    registry.shutdown()


def test_generator_checkpoint_spec_digest_mismatch_is_rejected(tmp_path) -> None:
    model = _FailOnceModel("character_draft_proposal_v1")
    service, app, registry = _live_api_application(tmp_path, model)
    request_id = "spec_mismatch"
    with TestClient(app) as client:
        submitted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "设计一名 Spec 测试角色。", "request_id": request_id},
        )
        assert submitted.status_code == 202
        failed = _wait_terminal(client, submitted.json()["job_id"])
        assert failed["resume_stage"] == "generator"
    checkpoint = service.checkpoint_store.get(request_id)
    assert checkpoint is not None and checkpoint.next_stage == "generator"
    with pytest.raises(WebApplicationError) as captured:
        service.prepare_resume_live_job(replace(checkpoint, spec_digest="bad_digest"))
    assert captured.value.code == "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE"
    assert captured.value.details["reason_code"] == "CHECKPOINT_SPEC_MISMATCH"
    registry.shutdown()


# 16. KV Cache shared prefix remains byte-identical across modes and Search/Planner.
def test_kv_cache_shared_prefix_is_byte_identical_across_modes() -> None:
    prefixes = []
    for mode in ("fast", "balanced", "deep"):
        search = _search_prompt(reasoning_mode=mode)
        planner = _planner_prompt(reasoning_mode=mode)
        assert search.shared_system_prefix is not None
        assert planner.shared_system_prefix is not None
        assert search.shared_system_prefix.encode("utf-8") == planner.shared_system_prefix.encode("utf-8")
        prefixes.append(search.shared_system_prefix.encode("utf-8"))
    assert prefixes[0] == prefixes[1] == prefixes[2]


# 17. Normal path still performs exactly four stages and leaves no checkpoint behind.
def test_normal_path_keeps_four_calls_and_clears_checkpoint(tmp_path) -> None:
    calls: list[str] = []

    class _CountingModel(OfflineCharacterGenerationV2Model):
        def generate(self, prompt: AgentPrompt):
            calls.append(prompt.response_format)
            return super().generate(prompt)

    application = build_character_generation_v2_application(
        generation_mode="offline",
        model_factory=lambda **_kwargs: _CountingModel(),
    )
    result = application.generate(
        CharacterGenerationRequestDTO(
            brief="设计一名普通角色。",
            request_id="normal_path_calls",
        )
    )
    assert calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft",
    ]
    assert len(result.model_invocations) == 4
    assert len(application.checkpoint_store) == 0


# Checkpoint store TTL/capacity bound.
def test_checkpoint_store_enforces_ttl_and_capacity() -> None:
    now = [0.0]
    store = CharacterGenerationCheckpointStore(
        ttl_seconds=5.0,
        max_entries=2,
        clock=lambda: now[0],
    )
    store.put(SimpleNamespace(request_id="a"))  # type: ignore[arg-type]
    store.put(SimpleNamespace(request_id="b"))  # type: ignore[arg-type]
    store.put(SimpleNamespace(request_id="c"))  # type: ignore[arg-type]
    assert len(store) == 2
    assert store.get("a") is None
    assert store.get("c") is not None
    now[0] = 10.0
    assert len(store) == 0
    assert store.get("c") is None


# Settings persistence for fast/balanced/deep and legacy v2 compatibility.
class _TestProtector:
    def protect(self, value: str) -> str:
        return base64.b64encode(("test:" + value).encode()).decode()

    def unprotect(self, value: str) -> str:
        decoded = base64.b64decode(value, validate=True).decode()
        if not decoded.startswith("test:"):
            raise ValueError("invalid secret wrapper")
        return decoded[len("test:") :]


def test_settings_persist_generation_mode_and_legacy_v2_defaults_to_balanced(tmp_path) -> None:
    path = tmp_path / "provider-settings.json"
    store = LocalLLMProviderSettingsStore(
        path,
        protector=_TestProtector(),
        secure_directory=lambda _path: None,
    )
    service = LLMProviderSettingsService(store, environment={})
    snapshot = service.save(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="test-key",
        clear_api_key=False,
        generation_mode="fast",
    )
    assert snapshot["generation_mode"] == "fast"
    assert snapshot["reasoning_modes"]
    assert snapshot["reasoning_modes"][0]["effective_thinking_mode"] == "disabled"
    resolved = service.resolve_for_live()
    assert resolved.generation_mode == "fast"

    legacy_path = tmp_path / "legacy-v2.json"
    legacy_path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "deepseek",
                "model": "deepseek-v4-pro",
                "base_url": None,
                "api_key_ciphertext": None,
                "credential_origin": None,
            }
        ),
        encoding="utf-8",
    )
    legacy_store = LocalLLMProviderSettingsStore(
        legacy_path,
        protector=_TestProtector(),
        secure_directory=lambda _path: None,
    )
    legacy_service = LLMProviderSettingsService(legacy_store, environment={})
    loaded = legacy_service.snapshot()
    assert loaded["generation_mode"] == "balanced"
    assert loaded["reasoning_modes"]
