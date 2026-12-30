from __future__ import annotations

import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, local
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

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
    ProviderCompletion,
    invocation_context,
)
from agents.character_generation_policy import (
    BASE_OUTPUT_TOKEN_BUDGETS,
    REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS,
    resolve_character_generation_stage_reasoning,
)
from agents.character_generation_timeouts import GenerationTimeoutPolicy
from agents.errors import (
    AgentError,
    ModelAuthenticationError,
    ModelCancelledError,
    ModelConfigurationError,
    ModelContextLimitError,
    ModelMalformedResponseError,
    ModelProviderError,
    ModelReasoningBudgetExhaustedError,
    ModelUnavailableError,
)
from agents.models import ModelInvocationAudit, ModelUsage, summarize_model_usage
from agents.provider_failover import (
    BUDGET_EXHAUSTED,
    CANCELLED,
    CANON_CONFLICT,
    CONTEXT_LENGTH_EXCEEDED,
    DEADLINE_EXCEEDED,
    FULL_ATTEMPT_TIMEOUT,
    INVALID_JSON,
    PROVIDER_CONNECTION_FAILURE,
    PROVIDER_HTTP_502,
    PROVIDER_HTTP_503,
    PROVIDER_RATE_LIMITED,
    PROVIDER_UNAVAILABLE,
    QUOTA_EXHAUSTED,
    REASONING_BUDGET_EXHAUSTED,
    FailoverConfirmationStore,
    FailureCategory,
    ProviderCooldownRegistry,
    RouteAuditMetadata,
    classify_provider_failure,
    evaluate_failover,
    route_audit_scope,
    route_identity_key,
)
from agents.provider_profiles import PROVIDER_PROFILES, ProviderRoute
from character_intelligence.context import assemble_character_planning_context_v2
from character_intelligence.intent import CharacterDesignIntent
from character_intelligence.planner import CharacterDesignPlan
from character_intelligence.planner.character_planner_v2 import (
    build_character_planner_prompt,
)
from character_intelligence.planner.concept_search_v2 import (
    build_concept_search_prompt,
)
from combat_semantics import CombatRoleProfile
from web.app import create_app
from web.errors import WebApplicationError, map_generation_exception
from web.routes import characters
from web.schemas.character_proposals import CharacterDraftProposalSaveRequestDTO
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.character_draft_proposals import CharacterDraftProposalSaveService
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.character_validation import CharacterValidationApplication
from web.services.live_jobs import LiveJobRegistry
from web.services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
    ProviderConnectionTester,
    ResolvedLiveProviderConfiguration,
)


class _TestProtector:
    def protect(self, value: str) -> str:
        return base64.b64encode(("test:" + value).encode()).decode()

    def unprotect(self, value: str) -> str:
        decoded = base64.b64decode(value, validate=True).decode()
        if not decoded.startswith("test:"):
            raise ValueError("invalid secret wrapper")
        return decoded[len("test:") :]


class _VirtualClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _ScriptedProviderClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[dict[str, Any]] = []
        self.calls = 0

    def complete(self, **request: Any) -> ProviderCompletion:
        self.calls += 1
        self.requests.append(dict(request))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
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
            "request_id": "failover_test_001",
            "hard_constraints": ["faction=faction_005"],
            "soft_preferences": ["冷静但不冷漠"],
            "desired_connections": [],
            "combat_role_profile": profile.to_dict(),
        },
        canon_records={},
        project_roster_records=(),
        combat_role_profiles={},
    )


def _search_prompt(*, mode: str = "balanced", budget: int | None = None) -> AgentPrompt:
    return build_concept_search_prompt(
        _context(), reasoning_mode=mode, output_token_budget=budget
    )


def _planner_prompt(*, mode: str = "balanced", budget: int | None = None) -> AgentPrompt:
    return build_character_planner_prompt(
        _context(), reasoning_mode=mode, output_token_budget=budget
    )


def _settings_store(tmp_path: Path) -> LocalLLMProviderSettingsStore:
    return LocalLLMProviderSettingsStore(
        tmp_path / "provider-settings.json",
        protector=_TestProtector(),
        secure_directory=lambda _path: None,
    )


# ---------------------------------------------------------------------------
# P0-1 Studio primary/fallback configuration, credential isolation, migration
# ---------------------------------------------------------------------------


def test_legacy_v1_v2_v3_settings_load_without_enabling_fallback(tmp_path) -> None:
    base = {
        "provider": "deepseek",
        "model": "deepseek-v4-pro",
        "base_url": None,
        "api_key_ciphertext": None,
    }
    legacy_documents = [
        {"schema_version": 1, **base},
        {"schema_version": 2, **base, "credential_origin": None},
        {
            "schema_version": 3,
            **base,
            "credential_origin": None,
            "generation_mode": "fast",
        },
    ]
    for index, document in enumerate(legacy_documents):
        path = tmp_path / f"legacy-{index}.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        service = LLMProviderSettingsService(
            LocalLLMProviderSettingsStore(
                path,
                protector=_TestProtector(),
                secure_directory=lambda _path: None,
            ),
            environment={},
        )
        snapshot = service.snapshot()
        assert snapshot["fallback_enabled"] is False
        assert snapshot["failover_mode"] == "off"
        assert snapshot["failover_triggers"]["quota_or_balance"] is False
        assert snapshot["failover_cost_notice"]
        assert snapshot["configuration_status"] == "missing_credentials"
        if index == 2:
            assert snapshot["generation_mode"] == "fast"


def test_primary_and_fallback_saved_with_separate_bound_credentials(tmp_path) -> None:
    store = _settings_store(tmp_path)
    service = LLMProviderSettingsService(store, environment={})
    snapshot = service.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key="primary-secret-key",
        clear_api_key=False,
        generation_mode="balanced",
        fallback_enabled=True,
        fallback_provider="deepseek",
        fallback_model="deepseek-v4-pro",
        fallback_base_url=None,
        fallback_api_key="fallback-secret-key",
        fallback_clear_api_key=False,
        fallback_generation_mode="deep",
        failover_mode="auto",
        failover_triggers={"quota_or_balance": False},
    )
    assert snapshot["provider"] == "deepseek"
    assert snapshot["model"] == "deepseek-v4-flash"
    assert snapshot["api_key_configured"] is True
    assert snapshot["fallback_enabled"] is True
    assert snapshot["fallback_provider"] == "deepseek"
    assert snapshot["fallback_model"] == "deepseek-v4-pro"
    assert snapshot["fallback_api_key_configured"] is True
    assert snapshot["fallback_generation_mode"] == "deep"
    assert snapshot["failover_mode"] == "auto"
    assert snapshot["fallback_reasoning_modes"]
    raw_file = store.path.read_text(encoding="utf-8")
    assert "primary-secret-key" not in raw_file
    assert "fallback-secret-key" not in raw_file
    stored = store.load()
    assert stored is not None and stored.fallback is not None
    assert store.decrypt_api_key(stored) == "primary-secret-key"
    assert store.decrypt_fallback_api_key(stored.fallback) == "fallback-secret-key"
    assert stored.fallback.credential_origin == "https://api.deepseek.com:443"
    assert json.loads(raw_file)["schema_version"] == 5

    resolved = service.resolve_for_live()
    assert resolved.api_key == "primary-secret-key"
    assert resolved.fallback_route is not None
    assert resolved.fallback_route.model_id == "deepseek-v4-pro"
    assert resolved.fallback_api_key == "fallback-secret-key"
    assert resolved.failover_mode == "auto"
    assert "primary-secret-key" not in repr(resolved)
    assert "fallback-secret-key" not in repr(resolved)

    # Adding/changing fallback settings without re-entering the primary key
    # must never lose the existing primary credential.
    primary_only = LLMProviderSettingsService(
        _settings_store(tmp_path / "preserve-primary"), environment={}
    )
    primary_only.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key="kept-primary-key",
        clear_api_key=False,
    )
    primary_only.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key=None,
        clear_api_key=False,
        fallback_enabled=True,
        fallback_provider="deepseek",
        fallback_model="deepseek-v4-pro",
        fallback_api_key="fallback-secret-key",
        failover_mode="auto",
    )
    assert primary_only.resolve_for_live().api_key == "kept-primary-key"

    # Editing only the primary key/model keeps the existing fallback config.
    service.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key="new-primary-key",
        clear_api_key=False,
    )
    preserved = service.resolve_for_live()
    assert preserved.api_key == "new-primary-key"
    assert preserved.fallback_api_key == "fallback-secret-key"

    # Changing the fallback provider never transfers the primary or old fallback key.
    snapshot = service.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key=None,
        clear_api_key=False,
        fallback_enabled=True,
        fallback_provider="openai",
        fallback_model="gpt-4o",
        fallback_base_url=None,
        fallback_api_key=None,
        failover_mode="auto",
    )
    assert snapshot["fallback_api_key_configured"] is False
    with pytest.raises(LLMProviderSettingsError) as captured:
        service.resolve_for_live()
    assert captured.value.code == "LLM_API_KEY_MISSING"
    assert "备用模型" in captured.value.message


def test_primary_fallback_route_matrix_and_identical_route_rejection(tmp_path) -> None:
    service = LLMProviderSettingsService(_settings_store(tmp_path), environment={})
    common = dict(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="primary-key",
        clear_api_key=False,
        generation_mode="balanced",
    )
    with pytest.raises(LLMProviderSettingsError) as identical:
        service.save(
            **common,
            fallback_enabled=True,
            fallback_provider="deepseek",
            fallback_model="deepseek-v4-pro",
            fallback_base_url="https://api.deepseek.com",
            fallback_api_key="fallback-key",
            failover_mode="auto",
        )
    assert identical.value.code == "LLM_FALLBACK_ROUTE_IDENTICAL"

    # Same provider, different model.
    snapshot = service.save(
        **common,
        fallback_enabled=True,
        fallback_provider="deepseek",
        fallback_model="deepseek-v4-flash",
        fallback_api_key="fallback-key",
        failover_mode="auto",
    )
    assert snapshot["fallback_model"] == "deepseek-v4-flash"

    # Different provider, same model.
    snapshot = service.save(
        **common,
        fallback_enabled=True,
        fallback_provider="openai_compatible",
        fallback_model="deepseek-v4-pro",
        fallback_base_url="https://llm.example/v1",
        fallback_api_key="fallback-key",
        failover_mode="auto",
    )
    assert snapshot["fallback_provider"] == "openai_compatible"

    # Same model and provider, different legal endpoint.
    service.save(
        provider="openai_compatible",
        model="same-model",
        base_url="https://llm.example/v1",
        api_key="primary-key",
        clear_api_key=False,
        fallback_enabled=True,
        fallback_provider="openai_compatible",
        fallback_model="same-model",
        fallback_base_url="https://llm.example/v2",
        fallback_api_key="fallback-key",
        failover_mode="auto",
    )
    resolved = service.resolve_for_live()
    assert resolved.route.base_url == "https://llm.example/v1"
    assert resolved.fallback_route is not None
    assert resolved.fallback_route.base_url == "https://llm.example/v2"


def test_failover_mode_requires_enabled_fallback_and_triggers_validate(tmp_path) -> None:
    service = LLMProviderSettingsService(_settings_store(tmp_path), environment={})
    with pytest.raises(LLMProviderSettingsError) as captured:
        service.save(
            provider="deepseek",
            model="deepseek-v4-flash",
            base_url=None,
            api_key="primary-key",
            clear_api_key=False,
            failover_mode="auto",
        )
    assert captured.value.code == "LLM_FALLBACK_REQUIRED"
    with pytest.raises(LLMProviderSettingsError) as invalid:
        service.save(
            provider="deepseek",
            model="deepseek-v4-flash",
            base_url=None,
            api_key="primary-key",
            clear_api_key=False,
            fallback_enabled=True,
            fallback_provider="deepseek",
            fallback_model="deepseek-v4-pro",
            fallback_api_key="fallback-key",
            failover_mode="auto",
            failover_triggers={"unknown_trigger": True},
        )
    assert invalid.value.code == "LLM_FAILOVER_CONFIG_INVALID"


def test_fallback_connection_test_uses_its_own_saved_credential(tmp_path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    store = _settings_store(tmp_path)
    service = LLMProviderSettingsService(
        store,
        environment={},
        connection_tester=ProviderConnectionTester(
            transport=httpx.MockTransport(handler)
        ),
    )
    service.save(
        provider="openai_compatible",
        model="primary-model",
        base_url="https://primary.example/v1",
        api_key="primary-secret",
        clear_api_key=False,
        fallback_enabled=True,
        fallback_provider="openai_compatible",
        fallback_model="fallback-model",
        fallback_base_url="https://fallback.example/v1",
        fallback_api_key="fallback-secret",
        failover_mode="auto",
    )
    result = service.test_connection(
        provider="openai_compatible",
        model="fallback-model",
        base_url="https://fallback.example/v1",
        api_key=None,
        use_saved_fallback=True,
    )
    assert result.outcome == "SUCCEEDED"
    assert requests[-1].headers["Authorization"] == "Bearer fallback-secret"
    assert str(requests[-1].url) == "https://fallback.example/v1/chat/completions"

    primary_result = service.test_connection(
        provider="openai_compatible",
        model="primary-model",
        base_url="https://primary.example/v1",
        api_key=None,
    )
    assert primary_result.outcome == "SUCCEEDED"
    assert requests[-1].headers["Authorization"] == "Bearer primary-secret"


def test_settings_api_saves_fallback_failover_and_never_returns_secret(tmp_path) -> None:
    service = LLMProviderSettingsService(_settings_store(tmp_path), environment={})
    app = create_app(
        llm_provider_settings=service,
        database_path=tmp_path / "studio.sqlite3",
    )
    headers = {"Origin": "http://127.0.0.1:3000"}
    with TestClient(
        app,
        client=("127.0.0.1", 45555),
        base_url="http://127.0.0.1:8000",
    ) as client:
        response = client.put(
            "/api/settings/llm",
            headers=headers,
            json={
                "provider": "deepseek",
                "model": "deepseek-v4-flash",
                "api_key": "api-primary-secret",
                "generation_mode": "balanced",
                "fallback_enabled": True,
                "fallback_provider": "deepseek",
                "fallback_model": "deepseek-v4-pro",
                "fallback_api_key": "api-fallback-secret",
                "fallback_generation_mode": "deep",
                "failover_mode": "confirm",
                "failover_triggers": {
                    "reasoning_budget_exhausted": True,
                    "full_attempt_timeout": True,
                    "rate_limited": True,
                    "server_error": True,
                    "connection_failure": True,
                    "quota_or_balance": False,
                },
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["fallback_enabled"] is True
        assert body["fallback_provider"] == "deepseek"
        assert body["fallback_model"] == "deepseek-v4-pro"
        assert body["fallback_api_key_configured"] is True
        assert body["fallback_api_key_masked"] == "••••••••"
        assert body["failover_mode"] == "confirm"
        assert body["failover_triggers"]["quota_or_balance"] is False
        assert body["failover_cost_notice"]
        assert "api-primary-secret" not in response.text
        assert "api-fallback-secret" not in response.text
        # New settings apply immediately to the next resolution without restart.
        resolved = service.resolve_for_live()
        assert resolved.failover_mode == "confirm"
        assert resolved.fallback_generation_mode == "deep"

        reset = client.post(
            "/api/settings/llm/cooldown/reset",
            headers=headers,
            json={"route": "all"},
        )
        assert reset.status_code == 200


def test_running_job_snapshot_stays_stable_after_settings_change(tmp_path) -> None:
    primary_a = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-flash",
        profile=PROVIDER_PROFILES["deepseek"],
        source="test",
    )
    fallback_a = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-pro",
        profile=PROVIDER_PROFILES["deepseek"],
        source="test",
    )
    primary_b = ProviderRoute(
        operation="character_generation",
        provider_id="opencode_go",
        model_id="deepseek-v4.1-flash",
        profile=PROVIDER_PROFILES["opencode_go"],
        source="test",
    )
    holder = {
        "config": ResolvedLiveProviderConfiguration(
            route=primary_a,
            api_key="a-key",
            source="test",
            generation_mode="fast",
            fallback_route=fallback_a,
            fallback_api_key="fallback-key",
            failover_mode="auto",
        )
    }
    created: list[tuple[str, str]] = []

    def factory(**options):
        route = options.get("runtime_route")
        if route is None:
            return OfflineCharacterGenerationV2Model()
        created.append((route.provider_id, route.model_id))
        return _RouteModel(provider=route.provider_id, model=route.model_id)

    application = build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "test-key"},
        model_factory=factory,
        generation_mode="live",
        live_provider_resolver=lambda: holder["config"],
    )
    prepared = application.prepare_live_job(
        CharacterGenerationRequestDTO(brief="设计一名测试角色。", request_id="snapshot_stable")
    )
    # Change the effective configuration before the prepared job runs.
    holder["config"] = ResolvedLiveProviderConfiguration(
        route=primary_b,
        api_key="b-key",
        source="test",
        generation_mode="deep",
        failover_mode="off",
    )
    result = prepared.work()
    assert [item.provider for item in result.model_invocations] == [
        "deepseek",
        "deepseek",
        "deepseek",
        "deepseek",
    ]
    assert {item.model for item in result.model_invocations} == {"deepseek-v4-flash"}
    assert prepared.provider == "deepseek"
    assert prepared.model == "deepseek-v4-flash"
    assert created == [
        ("deepseek", "deepseek-v4-flash"),
        ("deepseek", "deepseek-v4-pro"),
    ]


# ---------------------------------------------------------------------------
# P0-4 reasoning budget exhaustion and P0-5 capability boundaries
# ---------------------------------------------------------------------------


def test_reasoning_budget_exhaustion_is_high_confidence_not_plain_truncation() -> None:
    usage = ModelUsage(
        input_tokens=14034,
        output_tokens=10000,
        total_tokens=24034,
        cached_input_tokens=0,
        reasoning_tokens=10000,
        visible_output_tokens=0,
    )
    client = _ScriptedProviderClient(
        [
            ProviderCompletion(
                text="",
                finish_reason="length",
                usage=usage,
                request_id="req_exhausted",
            )
        ]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        max_retries=2,
        sleep=lambda _seconds: None,
    )
    with pytest.raises(ModelReasoningBudgetExhaustedError) as captured:
        adapter.generate(_search_prompt(mode="balanced", budget=10000))
    assert client.calls == 1  # no blind retry for reasoning exhaustion
    error = captured.value
    assert error.reasoning_tokens == 10000
    assert error.visible_output_tokens == 0
    assert error.output_token_budget == 10000
    assert error.audit is not None
    assert error.audit.outcome == "reasoning_budget_exhausted"
    assert error.audit.usage is not None
    assert error.audit.usage.reasoning_tokens == 10000
    mapped = map_generation_exception(error)
    assert mapped.code == "REASONING_BUDGET_EXHAUSTED"
    assert mapped.status_code == 502
    assert mapped.details["reason_code"] == "REASONING_BUDGET_EXHAUSTED"
    assert mapped.details["failure_phase"] == "concept_search"
    assert mapped.details["output_token_budget"] == 10000
    assert mapped.details["reasoning_tokens"] == 10000
    assert mapped.details["visible_output_tokens"] == 0
    assert "全部用于内部推理" in mapped.message
    assert "尚未生成可用正文" in mapped.message


def test_plain_truncation_and_missing_reasoning_usage_stay_plain() -> None:
    plain = _ScriptedProviderClient(
        [
            ProviderCompletion(
                text='{"concepts": [',
                finish_reason="length",
                usage=ModelUsage(
                    input_tokens=100,
                    output_tokens=500,
                    total_tokens=600,
                    reasoning_tokens=200,
                    visible_output_tokens=300,
                ),
            )
        ]
    )
    adapter = LiveLLMAdapter(
        plain,
        provider="deepseek",
        model="deepseek-v4-pro",
        max_retries=0,
        sleep=lambda _seconds: None,
    )
    with pytest.raises(ModelOutputTruncatedError) as captured:
        adapter.generate(_search_prompt(budget=500))
    assert not isinstance(captured.value, ModelReasoningBudgetExhaustedError)
    assert captured.value.reasoning_tokens == 200
    assert captured.value.visible_output_tokens == 300
    assert captured.value.reasoning_dominant_truncation is False
    mapped = map_generation_exception(captured.value)
    assert mapped.code == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
    assert mapped.details["reasoning_tokens"] == 200
    assert mapped.details["visible_output_tokens"] == 300
    assert mapped.details["reasoning_dominant_truncation"] is False

    dominant = _ScriptedProviderClient(
        [
            ProviderCompletion(
                text='{"concepts": [',
                finish_reason="length",
                usage=ModelUsage(
                    input_tokens=100,
                    output_tokens=1000,
                    total_tokens=1100,
                    reasoning_tokens=900,
                    visible_output_tokens=100,
                ),
            )
        ]
    )
    adapter_dominant = LiveLLMAdapter(
        dominant,
        provider="deepseek",
        model="deepseek-v4-pro",
        max_retries=0,
    )
    with pytest.raises(ModelOutputTruncatedError) as dominant_error:
        adapter_dominant.generate(_search_prompt(budget=1000))
    assert not isinstance(dominant_error.value, ModelReasoningBudgetExhaustedError)
    assert dominant_error.value.reasoning_dominant_truncation is True
    mapped_dominant = map_generation_exception(dominant_error.value)
    assert mapped_dominant.code == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
    assert mapped_dominant.details["reasoning_dominant_truncation"] is True
    assert "内部推理占用了大部分输出预算" in mapped_dominant.message

    missing = _ScriptedProviderClient(
        [
            ProviderCompletion(
                text='{"concepts": [',
                finish_reason="length",
                usage=ModelUsage(
                    input_tokens=100,
                    output_tokens=500,
                    total_tokens=600,
                    reasoning_tokens=None,
                    visible_output_tokens=None,
                ),
            )
        ]
    )
    adapter_missing = LiveLLMAdapter(
        missing,
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        max_retries=0,
    )
    with pytest.raises(ModelOutputTruncatedError) as missing_error:
        adapter_missing.generate(_search_prompt(budget=500))
    assert not isinstance(missing_error.value, ModelReasoningBudgetExhaustedError)
    assert missing_error.value.reasoning_tokens is None
    assert missing_error.value.visible_output_tokens is None
    mapped_missing = map_generation_exception(missing_error.value)
    assert mapped_missing.code == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
    assert mapped_missing.details["reasoning_tokens"] is None
    assert mapped_missing.details["visible_output_tokens"] is None


def test_opencode_go_reasoning_control_stays_unconfirmed_and_endpoint_bound() -> None:
    for mode in ("fast", "balanced", "deep"):
        decision = resolve_character_generation_stage_reasoning(
            PROVIDER_PROFILES["opencode_go"],
            "deepseek-v4.1-flash",
            "concept_search",
            mode,
        )
        assert decision.effective_thinking_mode == "provider_default"
        assert decision.fallback_reason == "OPENCODE_GO_REASONING_CONTROL_UNCONFIRMED"
        assert "OpenCode Go 未确认" in decision.note
        assert "关闭额外思考" not in decision.note
        assert decision.request_overrides == {}

    # A custom DeepSeek endpoint must not inherit the official DeepSeek toggle.
    custom = resolve_character_generation_stage_reasoning(
        PROVIDER_PROFILES["deepseek"],
        "deepseek-v4-pro",
        "concept_search",
        "deep",
        base_url="https://proxy.example/v1",
    )
    assert custom.effective_thinking_mode == "provider_default"
    assert "thinking" not in custom.request_overrides

    official = resolve_character_generation_stage_reasoning(
        PROVIDER_PROFILES["deepseek"],
        "deepseek-v4-pro",
        "concept_search",
        "deep",
        base_url="https://api.deepseek.com",
    )
    assert official.effective_thinking_mode == "enabled"
    assert official.request_overrides["thinking"] == "enabled"

    # Direct adapter never injects undocumented fields for OpenCode Go.
    client = _ScriptedProviderClient(
        [ProviderCompletion(text="{}", finish_reason="stop")]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        max_retries=0,
    )
    turn = adapter.generate(_search_prompt(mode="deep"))
    for forbidden in ("thinking", "reasoning_effort", "temperature"):
        assert forbidden not in client.requests[0]
    assert turn.invocation is not None
    assert turn.invocation.effective_thinking_mode == "provider_default"
    assert "max_output_tokens" not in client.requests[0]
    assert turn.invocation.effective_max_output_tokens is None


def test_fallback_request_recomputes_reasoning_parameters_and_budget() -> None:
    openai_route = ProviderRoute(
        operation="character_generation",
        provider_id="openai",
        model_id="gpt-5",
        profile=PROVIDER_PROFILES["openai"],
        source="test",
    )
    client = _ScriptedProviderClient(
        [ProviderCompletion(text="{}", finish_reason="stop")]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="openai",
        model="gpt-5",
        route=openai_route,
        max_retries=0,
    )
    prompt = _planner_prompt(
        mode="balanced",
        budget=REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS["planner"],
    )
    turn = adapter.generate(prompt)
    request = client.requests[0]
    assert request["reasoning_effort"] == "medium"
    assert "thinking" not in request
    assert "temperature" not in request
    assert request["max_output_tokens"] == 16000
    assert turn.invocation is not None
    assert turn.invocation.effective_thinking_mode == "enabled"
    assert turn.invocation.effective_reasoning_effort == "medium"
    assert turn.invocation.effective_max_output_tokens == 16000

    # The primary OpenCode Go route has no confirmed reasoning controls and
    # leaves its output limit to the provider.
    primary_client = _ScriptedProviderClient(
        [ProviderCompletion(text="{}", finish_reason="stop")]
    )
    primary_adapter = LiveLLMAdapter(
        primary_client,
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        max_retries=0,
    )
    primary_turn = primary_adapter.generate(_search_prompt(mode="balanced"))
    for key in ("thinking", "reasoning_effort", "temperature"):
        assert key not in primary_client.requests[0]
    assert primary_turn.invocation is not None
    assert primary_turn.invocation.effective_thinking_mode == "provider_default"
    assert "max_output_tokens" not in primary_client.requests[0]
    assert primary_turn.invocation.effective_max_output_tokens is None


def test_audit_route_metadata_is_attached_without_inventing_unknowns() -> None:
    client = _ScriptedProviderClient(
        [ProviderCompletion(text="{}", finish_reason="stop", usage=ModelUsage())]
    )
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        max_retries=0,
    )
    metadata = RouteAuditMetadata(
        logical_stage="concept_search",
        route_role="FALLBACK",
        failover_trigger=REASONING_BUDGET_EXHAUSTED,
        failover_count=1,
        original_provider="opencode_go",
        original_model="deepseek-v4.1-flash",
        resumed_from_checkpoint=True,
    )
    with route_audit_scope(metadata):
        turn = adapter.generate(_search_prompt(mode="balanced", budget=5000))
    invocation = turn.invocation
    assert invocation is not None
    assert invocation.logical_stage == "concept_search"
    assert invocation.route_role == "FALLBACK"
    assert invocation.failover_trigger == REASONING_BUDGET_EXHAUSTED
    assert invocation.failover_count == 1
    assert invocation.original_provider == "opencode_go"
    assert invocation.original_model == "deepseek-v4.1-flash"
    assert invocation.resumed_from_checkpoint is True
    assert invocation.attempt_index == 1
    assert invocation.usage is not None
    assert invocation.usage.reasoning_tokens is None
    assert invocation.usage.visible_output_tokens is None


# ---------------------------------------------------------------------------
# P0-3 failure classification and failover decision matrix
# ---------------------------------------------------------------------------


def _audit(
    *,
    outcome: str = "timeout",
    timeout_classification: str | None = None,
    retry_stop_reason: str | None = None,
    upstream_status: int | None = None,
    rate_limit_category: str | None = None,
    retry_after_seconds: float | None = None,
    input_tokens: int | None = 100,
    output_tokens: int | None = 50,
    reasoning_tokens: int | None = None,
    visible_output_tokens: int | None = None,
) -> ModelInvocationAudit:
    return ModelInvocationAudit(
        session_id="s",
        turn_number=1,
        provider="deepseek",
        model="deepseek-v4-pro",
        outcome=outcome,
        latency_ms=100.0,
        retry_count=0,
        timeout_classification=timeout_classification,
        retry_stop_reason=retry_stop_reason,
        upstream_status=upstream_status,
        rate_limit_category=rate_limit_category,
        retry_after_seconds=retry_after_seconds,
        usage=ModelUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=(
                input_tokens + output_tokens
                if input_tokens is not None and output_tokens is not None
                else None
            ),
            reasoning_tokens=reasoning_tokens,
            visible_output_tokens=visible_output_tokens,
        ),
    )


def _with_audit(error: BaseException, audit: ModelInvocationAudit) -> BaseException:
    error.audit = audit  # type: ignore[attr-defined]
    return error


def test_failure_classification_uses_structured_fields_only() -> None:
    reasoning_error = ModelReasoningBudgetExhaustedError(
        "exhausted",
        output_token_budget=10000,
        reasoning_tokens=10000,
        visible_output_tokens=0,
    )
    reasoning_audit = _audit(
        outcome="reasoning_budget_exhausted",
        reasoning_tokens=10000,
        visible_output_tokens=0,
    )
    _with_audit(reasoning_error, reasoning_audit)
    classification = classify_provider_failure(reasoning_error)
    assert classification.trigger == REASONING_BUDGET_EXHAUSTED
    assert classification.category is FailureCategory.AUTO

    long_timeout = _with_audit(
        ModelTimeoutError("timeout"),
        _audit(
            outcome="timeout",
            timeout_classification="READ_TIMEOUT",
            retry_stop_reason="FULL_ATTEMPT_TIMEOUT",
        ),
    )
    assert classify_provider_failure(long_timeout).trigger == FULL_ATTEMPT_TIMEOUT

    rate_limit = _with_audit(
        ModelRateLimitError("limited", rate_limit_category="REQUEST_RATE_LIMIT"),
        _audit(
            outcome="rate_limit",
            upstream_status=429,
            rate_limit_category="REQUEST_RATE_LIMIT",
            retry_after_seconds=2.0,
        ),
    )
    assert classify_provider_failure(rate_limit).trigger == PROVIDER_RATE_LIMITED

    quota = _with_audit(
        ModelRateLimitError("quota", rate_limit_category="QUOTA_EXHAUSTED"),
        _audit(
            outcome="rate_limit",
            upstream_status=429,
            rate_limit_category="QUOTA_EXHAUSTED",
        ),
    )
    assert classify_provider_failure(quota).trigger == QUOTA_EXHAUSTED
    assert classify_provider_failure(quota).conditional

    unavailable = _with_audit(
        ModelUnavailableError("unavailable"),
        _audit(outcome="unavailable", upstream_status=502),
    )
    assert classify_provider_failure(unavailable).trigger == PROVIDER_HTTP_502

    connection = _with_audit(
        ModelProviderError("network"), _audit(outcome="network")
    )
    assert classify_provider_failure(connection).trigger == PROVIDER_CONNECTION_FAILURE

    assert classify_provider_failure(
        _with_audit(ModelCancelledError("cancelled"), _audit(outcome="cancelled"))
    ).trigger == CANCELLED
    assert classify_provider_failure(
        ModelDeadlineExceededError("deadline")
    ).trigger == DEADLINE_EXCEEDED
    assert classify_provider_failure(
        _with_audit(ModelAuthenticationError("auth"), _audit(outcome="authentication", upstream_status=401))
    ).trigger == "AUTHENTICATION_FAILED"
    assert classify_provider_failure(
        _with_audit(ModelProviderError("forbidden"), _audit(outcome="provider", upstream_status=403))
    ).trigger == "PERMISSION_DENIED"
    assert classify_provider_failure(
        ModelContextLimitError("context")
    ).trigger == CONTEXT_LENGTH_EXCEEDED
    assert classify_provider_failure(
        ModelMalformedResponseError("bad json", reason_code="INVALID_JSON")
    ).trigger == INVALID_JSON


def test_failover_matrix_auto_conditional_confirm_and_never() -> None:
    auto_classification = classify_provider_failure(
        _with_audit(
            ModelTimeoutError("timeout"),
            _audit(
                outcome="timeout",
                timeout_classification="READ_TIMEOUT",
                retry_stop_reason="FULL_ATTEMPT_TIMEOUT",
            ),
        )
    )
    flags = {"full_attempt_timeout": True}
    allowed = evaluate_failover(
        auto_classification,
        mode="auto",
        triggers=flags,
        fallback_available=True,
        fallback_route_distinct=True,
    )
    assert allowed.allowed and not allowed.requires_confirmation
    confirm = evaluate_failover(
        auto_classification,
        mode="confirm",
        triggers=flags,
        fallback_available=True,
        fallback_route_distinct=True,
    )
    assert confirm.allowed and confirm.requires_confirmation
    assert not evaluate_failover(
        auto_classification,
        mode="off",
        triggers=flags,
        fallback_available=True,
        fallback_route_distinct=True,
    ).allowed
    assert not evaluate_failover(
        auto_classification,
        mode="auto",
        triggers=flags,
        fallback_available=False,
        fallback_route_distinct=False,
    ).allowed
    assert not evaluate_failover(
        auto_classification,
        mode="auto",
        triggers={"full_attempt_timeout": False},
        fallback_available=True,
        fallback_route_distinct=True,
    ).allowed
    assert not evaluate_failover(
        auto_classification,
        mode="auto",
        triggers=flags,
        fallback_available=True,
        fallback_route_distinct=False,
    ).allowed

    # Never-auto triggers remain unsafe to bypass with a fallback.
    never_errors = [
        _with_audit(ModelCancelledError("cancel"), _audit(outcome="cancelled")),
        ModelDeadlineExceededError("deadline"),
        _with_audit(ModelAuthenticationError("auth"), _audit(upstream_status=401)),
        _with_audit(ModelProviderError("forbidden"), _audit(upstream_status=403)),
        ModelConfigurationError("config"),
        ModelMalformedResponseError("bad request", reason_code="INVALID_JSON"),
        _with_audit(ModelProviderError("sdk"), _audit(outcome="provider")),
    ]
    for error in never_errors[:4]:
        classification = classify_provider_failure(error)
        result = evaluate_failover(
            classification,
            mode="auto",
            triggers={key: True for key in flags} | {
                "reasoning_budget_exhausted": True,
                "rate_limited": True,
                "server_error": True,
                "connection_failure": True,
                "quota_or_balance": True,
                "output_truncation": True,
                "context_length": True,
            },
            fallback_available=True,
            fallback_route_distinct=True,
        )
        assert not result.allowed, classification.trigger
    # Canon conflict is explicitly classified as never-auto.
    class CanonConflictError(AgentError):
        pass
    assert classify_provider_failure(CanonConflictError("canon")).trigger == CANON_CONFLICT
    # Budget exhaustion is also never auto.
    from agents.errors import ModelCallBudgetExhaustedError

    assert classify_provider_failure(
        ModelCallBudgetExhaustedError("budget")
    ).trigger == BUDGET_EXHAUSTED

    # Quota is conditional and default-off in trigger settings.
    quota_classification = classify_provider_failure(
        _with_audit(
            ModelRateLimitError("quota", rate_limit_category="QUOTA_EXHAUSTED"),
            _audit(rate_limit_category="QUOTA_EXHAUSTED", upstream_status=429),
        )
    )
    assert not evaluate_failover(
        quota_classification,
        mode="auto",
        triggers=None,
        fallback_available=True,
        fallback_route_distinct=True,
    ).allowed
    assert evaluate_failover(
        quota_classification,
        mode="auto",
        triggers={"quota_or_balance": True},
        fallback_available=True,
        fallback_route_distinct=True,
    ).allowed

    # Plain truncation needs a different fallback budget; identical retry is forbidden.
    truncated = classify_provider_failure(
        ModelOutputTruncatedError(
            "truncated", output_token_budget=5000, response_format="character_concept_search"
        )
    )
    same_budget = evaluate_failover(
        truncated,
        mode="auto",
        triggers={"output_truncation": True},
        fallback_available=True,
        fallback_route_distinct=True,
        failed_output_budget=5000,
        fallback_output_budget=5000,
    )
    assert not same_budget.allowed
    assert same_budget.reason_code == "NO_DISTINCT_FALLBACK_BUDGET"
    different_budget = evaluate_failover(
        truncated,
        mode="auto",
        triggers={"output_truncation": True},
        fallback_available=True,
        fallback_route_distinct=True,
        failed_output_budget=5000,
        fallback_output_budget=10000,
    )
    assert different_budget.allowed

    # Context length can only switch when fallback capacity is confirmed.
    context = classify_provider_failure(
        _with_audit(ModelContextLimitError("too long"), _audit(input_tokens=120000))
    )
    assert not evaluate_failover(
        context,
        mode="auto",
        triggers={"context_length": True},
        fallback_available=True,
        fallback_route_distinct=True,
        estimated_input_tokens=120000,
        fallback_context_limit=None,
    ).allowed
    assert not evaluate_failover(
        context,
        mode="auto",
        triggers={"context_length": True},
        fallback_available=True,
        fallback_route_distinct=True,
        estimated_input_tokens=120000,
        fallback_context_limit=64000,
    ).allowed
    assert evaluate_failover(
        context,
        mode="auto",
        triggers={"context_length": True},
        fallback_available=True,
        fallback_route_distinct=True,
        estimated_input_tokens=120000,
        fallback_context_limit=128000,
    ).allowed

    # Insufficient deadline and cancellation never trigger fallback.
    assert not evaluate_failover(
        auto_classification,
        mode="auto",
        triggers=flags,
        fallback_available=True,
        fallback_route_distinct=True,
        deadline_remaining_seconds=0.4,
    ).allowed
    assert not evaluate_failover(
        auto_classification,
        mode="auto",
        triggers=flags,
        fallback_available=True,
        fallback_route_distinct=True,
        cancelled=True,
    ).allowed


def test_provider_cooldown_is_route_isolated_and_respects_retry_after() -> None:
    clock = _VirtualClock()
    registry = ProviderCooldownRegistry(clock=clock)
    route_a = route_identity_key(
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        base_url="https://opencode.ai/inference/go/openai/v1",
    )
    route_b = route_identity_key(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url="https://api.deepseek.com",
    )

    timeout_classification = classify_provider_failure(
        _with_audit(
            ModelTimeoutError("timeout"),
            _audit(
                outcome="timeout",
                timeout_classification="READ_TIMEOUT",
                retry_stop_reason="FULL_ATTEMPT_TIMEOUT",
            ),
        )
    )
    snapshot = registry.record_failure(route_a, timeout_classification)
    assert snapshot is not None
    assert snapshot.trigger == FULL_ATTEMPT_TIMEOUT
    assert registry.active(route_a) is not None
    assert registry.active(route_b) is None
    clock.advance(121)
    assert registry.active(route_a) is None

    # Non-provider faults never count toward cooldown.
    schema = classify_provider_failure(ModelMalformedResponseError("bad"))
    assert registry.record_failure(route_b, schema) is None

    # Repeated 5xx enters cooldown only after threshold; a legal Retry-After
    # controls 429 cooldown duration.
    server = classify_provider_failure(
        _with_audit(ModelUnavailableError("503"), _audit(outcome="unavailable", upstream_status=503))
    )
    assert registry.record_failure(route_b, server) is None
    second = registry.record_failure(route_b, server)
    assert second is not None and second.remaining_seconds == pytest.approx(30.0)
    clock.advance(31)
    assert registry.active(route_b) is None

    rate = classify_provider_failure(
        _with_audit(
            ModelRateLimitError("rate", rate_limit_category="REQUEST_RATE_LIMIT"),
            _audit(
                outcome="rate_limit",
                upstream_status=429,
                rate_limit_category="REQUEST_RATE_LIMIT",
                retry_after_seconds=5.0,
            ),
        )
    )
    retry = registry.record_failure(route_b, rate)
    assert retry is not None and retry.remaining_seconds == pytest.approx(5.0)
    clock.advance(4)
    assert registry.active(route_b) is not None
    clock.advance(2)
    assert registry.active(route_b) is None
    registry.record_success(route_b)


# ---------------------------------------------------------------------------
# Workflow failover, checkpoint recovery, UI/API confirmation and audit
# ---------------------------------------------------------------------------


class CanonConflictError(AgentError):
    pass


class _RouteModel(OfflineCharacterGenerationV2Model):
    def __init__(
        self,
        *,
        provider: str,
        model: str,
        failures: dict[str, str] | None = None,
        on_failure: Any | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.failures = dict(failures or {})
        self.on_failure = on_failure
        self.calls: list[str] = []
        self.prompts: list[AgentPrompt] = []

    def _failure(self, kind: str, prompt: AgentPrompt) -> BaseException:
        budget = prompt.max_output_tokens
        base_usage = ModelUsage(
            input_tokens=100,
            output_tokens=100,
            total_tokens=200,
            cached_input_tokens=25,
        )
        if kind == "reasoning":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="reasoning_budget_exhausted",
                latency_ms=90282.0,
                retry_count=0,
                finish_reason="length",
                purpose=prompt.invocation_purpose,
                usage=ModelUsage(
                    input_tokens=14034,
                    output_tokens=10000,
                    total_tokens=24034,
                    reasoning_tokens=10000,
                    visible_output_tokens=0,
                ),
                effective_thinking_mode="provider_default",
                effective_max_output_tokens=budget,
            )
            error: BaseException = ModelReasoningBudgetExhaustedError(
                "reasoning exhausted",
                response_format=prompt.response_format,
                output_token_budget=budget,
                reasoning_tokens=10000,
                visible_output_tokens=0,
            )
        elif kind == "truncated":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="output_truncated",
                latency_ms=100.0,
                retry_count=0,
                finish_reason="length",
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                effective_max_output_tokens=budget,
            )
            error = ModelOutputTruncatedError(
                "truncated",
                response_format=prompt.response_format,
                output_token_budget=budget,
            )
        elif kind == "full_timeout":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="timeout",
                latency_ms=181270.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                timeout_classification="READ_TIMEOUT",
                retry_stop_reason="FULL_ATTEMPT_TIMEOUT",
                provider_retryable=True,
            )
            error = ModelTimeoutError("full timeout")
        elif kind in {"rate_limit", "quota"}:
            category = "QUOTA_EXHAUSTED" if kind == "quota" else "REQUEST_RATE_LIMIT"
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="rate_limit",
                latency_ms=100.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                upstream_status=429,
                rate_limit_category=category,
                retry_after_seconds=3.0,
            )
            error = ModelRateLimitError(
                "rate limited",
                rate_limit_category=category,
                retry_after_seconds=3.0,
            )
        elif kind == "http_502":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="unavailable",
                latency_ms=100.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                upstream_status=502,
                provider_retryable=True,
            )
            error = ModelUnavailableError("unavailable")
        elif kind == "connection":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="network",
                latency_ms=100.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                provider_retryable=True,
            )
            error = ModelProviderError("network failed")
        elif kind == "auth":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="authentication",
                latency_ms=100.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                upstream_status=401,
            )
            error = ModelAuthenticationError("auth failed")
        elif kind == "permission":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="provider",
                latency_ms=100.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
                upstream_status=403,
            )
            error = ModelProviderError("forbidden")
        elif kind == "cancel":
            audit = ModelInvocationAudit(
                session_id="s",
                turn_number=1,
                provider=self.provider,
                model=self.model,
                outcome="cancelled",
                latency_ms=100.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
                usage=base_usage,
            )
            error = ModelCancelledError("cancelled")
        elif kind == "canon":
            error = CanonConflictError("canon conflict")
            audit = None
        else:
            raise AssertionError(kind)
        if audit is not None:
            error.audit = audit  # type: ignore[attr-defined]
        if self.on_failure is not None:
            self.on_failure()
        return error

    def generate(self, prompt: AgentPrompt):
        self.calls.append(prompt.response_format)
        self.prompts.append(prompt)
        kind = self.failures.get(prompt.response_format)
        if kind is not None:
            raise self._failure(kind, prompt)
        turn = super().generate(prompt)
        usage = ModelUsage(
            input_tokens=200,
            output_tokens=100,
            total_tokens=300,
            cached_input_tokens=50,
            cache_miss_input_tokens=150,
            reasoning_tokens=20,
            visible_output_tokens=80,
        )
        decision = resolve_character_generation_stage_reasoning(
            PROVIDER_PROFILES.get(self.provider),
            self.model,
            {
                "character_concept_search": "concept_search",
                "character_concept_selection": "concept_selector",
                "character_planner_proposal": "planner",
                "character_draft_proposal_v1": "generator",
                "character_draft": "generator",
            }.get(prompt.response_format, "generator"),
            prompt.reasoning_mode or "balanced",
        )
        audit = replace(
            turn.invocation,
            provider=self.provider,
            model=self.model,
            latency_ms=123.0,
            usage=usage,
            effective_thinking_mode=decision.effective_thinking_mode,
            effective_reasoning_effort=decision.effective_reasoning_effort,
            effective_max_output_tokens=prompt.max_output_tokens,
        )
        return replace(turn, invocation=audit)


PRIMARY_ROUTE = ProviderRoute(
    operation="character_generation",
    provider_id="opencode_go",
    model_id="deepseek-v4.1-flash",
    profile=PROVIDER_PROFILES["opencode_go"],
    base_url=PROVIDER_PROFILES["opencode_go"].default_base_url,
    source="test",
)
FALLBACK_ROUTE = ProviderRoute(
    operation="character_generation",
    provider_id="deepseek",
    model_id="deepseek-v4-pro",
    profile=PROVIDER_PROFILES["deepseek"],
    base_url=PROVIDER_PROFILES["deepseek"].default_base_url,
    source="test",
)


def _build_live_application(
    *,
    primary_failures: dict[str, str] | None = None,
    fallback_failures: dict[str, str] | None = None,
    mode: str = "auto",
    triggers: dict[str, bool] | None = None,
    primary_mode: str = "balanced",
    fallback_mode: str = "balanced",
    primary_route: ProviderRoute = PRIMARY_ROUTE,
    fallback_route: ProviderRoute | None = FALLBACK_ROUTE,
    cooldown_registry: ProviderCooldownRegistry | None = None,
    on_primary_failure: Any | None = None,
    generation_timeout: GenerationTimeoutPolicy | None = None,
):
    configuration = ResolvedLiveProviderConfiguration(
        route=primary_route,
        api_key="primary-secret-key",
        source="test",
        generation_mode=primary_mode,
        fallback_route=fallback_route,
        fallback_api_key="fallback-secret-key",
        fallback_generation_mode=fallback_mode,
        failover_mode=mode,
        failover_triggers=triggers,
        generation_timeout=(
            generation_timeout
            if generation_timeout is not None
            else GenerationTimeoutPolicy()
        ),
    )
    models: dict[tuple[str, str, str | None], _RouteModel] = {}

    def factory(**options):
        route = options.get("runtime_route")
        if route is None:
            return OfflineCharacterGenerationV2Model()
        key = (route.provider_id, route.model_id, route.base_url)
        if key not in models:
            is_primary = route.provider_id == primary_route.provider_id and route.model_id == primary_route.model_id and route.base_url == primary_route.base_url
            models[key] = _RouteModel(
                provider=route.provider_id,
                model=route.model_id,
                failures=primary_failures if is_primary else fallback_failures,
                on_failure=on_primary_failure if is_primary else None,
            )
        return models[key]

    application = build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "placeholder"},
        model_factory=factory,
        generation_mode="live",
        live_provider_resolver=lambda: configuration,
        cooldown_registry=cooldown_registry,
    )
    return application, models, configuration


def _model_for(models, route: ProviderRoute) -> _RouteModel | None:
    return models.get((route.provider_id, route.model_id, route.base_url))


def _request(request_id: str) -> CharacterGenerationRequestDTO:
    return CharacterGenerationRequestDTO(
        brief="设计一名冷静但不冷漠的都市辅助角色。",
        request_id=request_id,
    )


def _run_generated(application, request_id: str):
    return application.prepare_live_job(_request(request_id)).work()


@pytest.mark.parametrize(("mode", "budget", "expected"), [
    ("off", 600, 240), ("off", 400, 180), ("auto", 600, 180), ("confirm", 600, 180),
])
@pytest.mark.parametrize("model", ("deepseek-v4.1-flash", "glm-5.3-flash"))
def test_go_buffered_search_borrows_only_spare_job_time(mode, budget, expected, model):
    route = replace(PRIMARY_ROUTE, model_id=model)
    app, models, _ = _build_live_application(
        primary_route=route,
        mode=mode, fallback_route=None if mode == "off" else FALLBACK_ROUTE,
    )
    with invocation_context(
        deadline=OperationDeadline(budget, monotonic=lambda: 0.0),
        cancellation=CancellationToken(),
        policy=InvocationPolicy(attempt_timeout_cap=budget),
    ):
        _run_generated(app, "buffered_search")
    primary = _model_for(models, route)
    assert [p.request_timeout_seconds for p in primary.prompts] == [expected, 180, 180, 180]
    assert all(prompt.max_output_tokens is None for prompt in primary.prompts)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert fallback is None or not fallback.calls


def test_primary_search_reasoning_exhaustion_fails_over_and_audits_all_calls() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "reasoning"},
        fallback_mode="balanced",
    )
    response = _run_generated(application, "failover_search")
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.calls == ["character_concept_search"]
    assert fallback.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    # Primary failed with provider-default reserve; fallback recomputes its own
    # capability-based budget: DeepSeek balanced search base 5000.
    assert primary.prompts[0].max_output_tokens is None
    assert [prompt.max_output_tokens for prompt in fallback.prompts] == [
        BASE_OUTPUT_TOKEN_BUDGETS["concept_search"],
        BASE_OUTPUT_TOKEN_BUDGETS["concept_selector"],
        BASE_OUTPUT_TOKEN_BUDGETS["planner"],
        BASE_OUTPUT_TOKEN_BUDGETS["generator"],
    ]
    invocations = response.model_invocations
    assert len(invocations) == 5
    failed = invocations[0]
    assert failed.provider == "opencode_go"
    assert failed.outcome == "reasoning_budget_exhausted"
    assert failed.route_role == "PRIMARY"
    assert failed.failover_trigger == REASONING_BUDGET_EXHAUSTED
    assert failed.failover_count == 1
    assert failed.original_provider == "opencode_go"
    assert failed.original_model == "deepseek-v4.1-flash"
    for item in invocations[1:]:
        assert item.provider == "deepseek"
        assert item.model == "deepseek-v4-pro"
        assert item.route_role == "FALLBACK"
        assert item.failover_trigger == REASONING_BUDGET_EXHAUSTED
        assert item.failover_count == 1
    summary = response.usage_summary
    assert summary.complete is True
    assert summary.invocation_count == 5
    assert summary.known_input_tokens == 14034 + 4 * 200
    assert summary.known_output_tokens == 10000 + 4 * 100
    assert summary.known_total_tokens == 24034 + 4 * 300
    assert summary.reasoning_tokens == 10000 + 4 * 20
    assert summary.visible_output_tokens == 0 + 4 * 80
    assert response.audit["failover"] == {
        "trigger": REASONING_BUDGET_EXHAUSTED,
        "count": 1,
        "original_provider": "opencode_go",
        "original_model": "deepseek-v4.1-flash",
        "fallback_provider": "deepseek",
        "fallback_model": "deepseek-v4-pro",
    }
    assert len(response.concept_candidates) == 3
    assert "primary-secret-key" not in str(response.model_dump())
    assert "fallback-secret-key" not in str(response.model_dump())


def test_primary_selector_failure_reuses_validated_candidates() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "rate_limit"},
    )
    response = _run_generated(application, "failover_selector")
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.calls == [
        "character_concept_search",
        "character_concept_selection",
    ]
    assert fallback.calls == [
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert len(response.model_invocations) == 5
    failed_selector = response.model_invocations[1]
    assert failed_selector.purpose == "character_concept_selection_v2"
    assert failed_selector.outcome == "rate_limit"
    assert failed_selector.failover_trigger == PROVIDER_RATE_LIMITED
    assert len(response.concept_candidates) == 3
    assert response.usage_summary.known_input_tokens == 200 + 100 + 3 * 200


def test_primary_planner_timeout_does_not_repeat_search_or_selector() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_planner_proposal": "full_timeout"},
    )
    response = _run_generated(application, "failover_planner")
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
    ]
    assert fallback.calls == [
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    failed_planner = response.model_invocations[2]
    assert failed_planner.purpose == "character_planner_v1"
    assert failed_planner.outcome == "timeout"
    assert failed_planner.timeout_classification == "READ_TIMEOUT"
    assert failed_planner.retry_stop_reason == "FULL_ATTEMPT_TIMEOUT"
    assert failed_planner.failover_trigger == FULL_ATTEMPT_TIMEOUT


def test_generator_failure_reuses_frozen_spec_and_only_regenerates() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_draft_proposal_v1": "reasoning"},
        fallback_mode="deep",
    )
    response = _run_generated(application, "failover_generator")
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert fallback.calls == ["character_draft_proposal_v1"]
    primary_prompt = primary.prompts[-1]
    fallback_prompt = fallback.prompts[-1]
    assert primary_prompt.authoring_payload == fallback_prompt.authoring_payload
    assert isinstance(response.audit["spec_digest"], str)
    assert len(response.audit["spec_digest"]) == 64
    assert fallback_prompt.reasoning_mode == "deep"
    assert fallback_prompt.max_output_tokens == BASE_OUTPUT_TOKEN_BUDGETS["generator"]
    failed_generator = response.model_invocations[3]
    assert failed_generator.outcome == "reasoning_budget_exhausted"
    assert failed_generator.route_role == "PRIMARY"
    assert response.model_invocations[4].route_role == "FALLBACK"


def test_fallback_failure_stops_without_loop_and_keeps_both_failed_costs() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "reasoning"},
        fallback_failures={"character_concept_search": "rate_limit"},
    )
    with pytest.raises(WebApplicationError) as captured:
        application.generate(_request("failover_both_fail"))
    error = captured.value
    assert error.code == "PROVIDER_FAILOVER_FAILED"
    assert error.status_code == 502
    assert error.details["failover_trigger"] == REASONING_BUDGET_EXHAUSTED
    assert error.details["primary_failure_code"] == REASONING_BUDGET_EXHAUSTED
    assert error.details["fallback_failure_code"] == PROVIDER_RATE_LIMITED
    assert error.details["primary_provider"] == "opencode_go"
    assert error.details["fallback_provider"] == "deepseek"
    assert error.details["failover_count"] == 1
    summary = summarize_model_usage(error.model_invocations)
    assert summary.invocation_count == 2
    assert summary.known_input_tokens == 14034 + 100
    assert summary.known_output_tokens == 10000 + 100
    assert summary.known_total_tokens == 24034 + 200
    assert "primary-secret-key" not in json.dumps(error.details)
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.calls == ["character_concept_search"]
    assert fallback.calls == ["character_concept_search"]


@pytest.mark.parametrize("failure_kind,error_code", [
    ("auth", "PROVIDER_AUTHENTICATION_FAILED"),
    ("cancel", "PROVIDER_CANCELLED"),
])
def test_auth_and_cancellation_never_trigger_fallback_calls(
    failure_kind: str, error_code: str
) -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": failure_kind},
    )
    with pytest.raises(WebApplicationError) as captured:
        application.generate(_request(f"no_failover_{failure_kind}"))
    assert captured.value.code == error_code
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert fallback is not None
    assert fallback.calls == []


def test_permission_403_and_canon_conflict_never_trigger_fallback() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "permission"},
    )
    with pytest.raises(WebApplicationError) as captured:
        application.generate(_request("no_failover_permission"))
    assert captured.value.code == "PROVIDER_FAILURE"
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert fallback is not None and fallback.calls == []

    application2, models2, _ = _build_live_application(
        primary_failures={"character_planner_proposal": "canon"},
    )
    with pytest.raises(WebApplicationError):
        application2.generate(_request("no_failover_canon"))
    fallback2 = _model_for(models2, FALLBACK_ROUTE)
    assert fallback2 is not None and fallback2.calls == []


def test_cancelled_token_and_insufficient_deadline_do_not_call_fallback() -> None:
    token = CancellationToken()

    def cancel_token() -> None:
        token.cancel()

    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "full_timeout"},
        on_primary_failure=cancel_token,
    )
    context = invocation_context(
        deadline=OperationDeadline(600.0),
        cancellation=token,
        policy=InvocationPolicy(max_attempts=3, attempt_timeout_cap=180.0),
    )
    with pytest.raises(WebApplicationError) as captured:
        with context:
            application.generate(_request("cancelled_token"))
    assert captured.value.code == "PROVIDER_TIMEOUT"
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert fallback is not None and fallback.calls == []

    # Virtual-clock expired deadline after the primary failure.
    clock = _VirtualClock()

    def advance_clock() -> None:
        clock.advance(5.0)

    application2, models2, _ = _build_live_application(
        primary_failures={"character_concept_search": "full_timeout"},
        on_primary_failure=advance_clock,
    )
    context2 = invocation_context(
        deadline=OperationDeadline(2.0, monotonic=clock),
        cancellation=CancellationToken(),
        policy=InvocationPolicy(max_attempts=3, attempt_timeout_cap=2.0),
    )
    with pytest.raises(WebApplicationError) as deadline_error:
        with context2:
            application2.generate(_request("deadline_short"))
    assert deadline_error.value.code in {"PROVIDER_TIMEOUT", "PROVIDER_DEADLINE_EXCEEDED"}
    fallback2 = _model_for(models2, FALLBACK_ROUTE)
    assert fallback2 is not None and fallback2.calls == []


def test_confirm_mode_calls_no_fallback_until_user_confirms(tmp_path) -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"},
        mode="confirm",
    )
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=2,
        timeout_seconds=15,
        ttl_seconds=120,
    )
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )
    with TestClient(
        app,
        client=("127.0.0.1", 45555),
        base_url="http://127.0.0.1:8000",
    ) as client:
        submitted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "设计一名确认切换角色。", "request_id": "confirm_selector_job"},
        )
        assert submitted.status_code == 202
        job_id = submitted.json()["job_id"]
        failed = _wait_terminal(client, job_id)
        assert failed["status"] == "FAILED"
        assert failed["error"]["code"] == "FALLBACK_CONFIRMATION_REQUIRED"
        assert failed["fallback_confirmation_required"] is True
        assert failed["failover"]["state"] == "CONFIRMATION_REQUIRED"
        assert failed["failover"]["trigger"] == REASONING_BUDGET_EXHAUSTED
        assert failed["failover"]["primary_provider"] == "opencode_go"
        assert failed["failover"]["fallback_provider"] == "deepseek"
        primary = _model_for(models, PRIMARY_ROUTE)
        fallback = _model_for(models, FALLBACK_ROUTE)
        assert primary is not None and fallback is not None
        assert primary.calls == [
            "character_concept_search",
            "character_concept_selection",
        ]
        assert fallback.calls == []

        # Cancel can now dismiss a failed source's authorization. Cross-origin
        # callers must not be able to invalidate a local Studio confirmation.
        pending = application.failover_confirmation_store.get("confirm_selector_job")
        assert pending is not None
        denied = client.post(
            f"/api/characters/generate/jobs/{job_id}/cancel",
            headers={"Origin": "https://outside.invalid"},
        )
        assert denied.status_code == 403
        assert application.failover_confirmation_store.get("confirm_selector_job") is pending
        assert fallback.calls == []

        confirmed = client.post(
            f"/api/characters/generate/jobs/{job_id}/confirm-fallback"
        )
        assert confirmed.status_code == 202, confirmed.text
        new_job_id = confirmed.json()["job_id"]
        assert confirmed.json()["provider"] == "deepseek"
        assert confirmed.json()["model"] == "deepseek-v4-pro"
        completed = _wait_terminal(client, new_job_id)
        assert completed["status"] == "SUCCEEDED"
        result = completed["result"]
        assert result["audit"]["resumed_from_stage"] == "selector"
        # Search is reused from checkpoint; only selector/planner/generator run.
        assert fallback.calls == [
            "character_concept_selection",
            "character_planner_proposal",
            "character_draft_proposal_v1",
        ]
        purposes = [item["purpose"] for item in result["model_invocations"]]
        assert purposes == [
            "character_concept_search_v2",
            "character_concept_selection_v2",
            "character_concept_selection_v2",
            "character_planner_v1",
            "generation",
        ]
        roles = [item.get("route_role") for item in result["model_invocations"]]
        assert roles == ["PRIMARY", "PRIMARY", "FALLBACK", "FALLBACK", "FALLBACK"]
        summary = result["usage_summary"]
        assert summary["complete"] is True
        assert summary["invocation_count"] == 5
        # Failed primary selector call from the confirmation step is preserved.
        assert summary["known_input_tokens"] == 200 + 14034 + 3 * 200
        stored = application.failover_confirmation_store.get("confirm_selector_job")
        assert stored is None
    registry.shutdown()


_CONFIRMED_STAGES = [
    "character_concept_selection",
    "character_planner_proposal",
    "character_draft_proposal_v1",
]


def _finished_job(registry, job_id):
    # Join the actual Future before counting invocations, including late duplicates.
    future = registry._jobs[job_id].future
    assert future is not None
    future.result(timeout=30)
    return registry.get(job_id)


@contextmanager
def _confirmation_request(
    *, capacity=2, workers=1, fallback_failures=None, clock=None, on_primary_failure=None,
    failed_stage="character_concept_selection",
):
    application, models, _ = _build_live_application(
        primary_failures={failed_stage: "reasoning"},
        fallback_failures=fallback_failures,
        on_primary_failure=on_primary_failure,
        mode="confirm",
    )
    if clock is not None:
        application.failover_confirmation_store = FailoverConfirmationStore(clock=clock)
    registry = LiveJobRegistry(max_workers=workers, max_in_flight=capacity)
    state = SimpleNamespace(character_generation=application, live_jobs=registry)
    request = Request({"type": "http", "app": SimpleNamespace(state=state)})
    try:
        yield request, models
    finally:
        registry.shutdown()


@contextmanager
def _pending_confirmation(**options):
    with _confirmation_request(**options) as (request, models):
        registry = request.app.state.live_jobs
        source = characters.submit_generation_job(_request("confirm_race"), request)
        failed = _finished_job(registry, source.job_id)
        assert failed.status == "FAILED"
        assert failed.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
        fallback = _model_for(models, FALLBACK_ROUTE)
        assert fallback is not None and fallback.calls == []
        yield request, failed, fallback


def _verify_saved_confirmation(request, database_path, generation):
    """Studio saves explicitly after confirming. Replays must reopen one draft."""
    application = request.app.state.character_generation
    request.app.state.character_draft_proposals = CharacterDraftProposalSaveService(
        database_path,
        CharacterValidationApplication(
            checker=application.checker,
            evaluation_runner=application.evaluation_runner,
        ),
    )
    payload = CharacterDraftProposalSaveRequestDTO(
        schema_version="web-character-draft-proposal-save/0.1",
        generation=generation,
        proposal=generation.proposal,
    )
    saved = characters.save_proposal(payload, request)
    assert characters.save_proposal(payload, request).proposal_id == saved.proposal_id
    assert characters.list_saved_proposals(request).total == 1
    reopened = characters.open_saved_proposal(saved.proposal_id, request)
    assert reopened.generation.request.request_id == generation.request.request_id
    assert reopened.generation.model_invocations == generation.model_invocations
    assert reopened.proposal.draft_id == generation.proposal.draft_id


@pytest.mark.parametrize(("callers", "failed_stage"), [
    pytest.param(1, "character_concept_selection", id="1"),
    pytest.param(2, "character_concept_selection", id="2"),
    pytest.param(12, "character_concept_selection", id="12"),
    pytest.param(2, "character_concept_search", id="without_checkpoint"),
])
def test_fallback_confirmation_runs_once_per_generation(monkeypatch, tmp_path, callers, failed_stage):
    """Force every contender to decide before the first real submission."""
    with _pending_confirmation(capacity=callers, failed_stage=failed_stage) as (request, source, fallback):
        registry = request.app.state.live_jobs
        application = request.app.state.character_generation
        expected = _CONFIRMED_STAGES
        resumed_from = "selector"
        if failed_stage == "character_concept_search":
            # No checkpoint reservation can mask a broken confirmation claim.
            assert application.checkpoint_store.get(source.request_id) is None
            expected = [failed_stage, *_CONFIRMED_STAGES]
            resumed_from = None
        submit = registry.submit
        start = Barrier(callers, timeout=30)
        decided = Barrier(callers, timeout=30)
        caller = local()

        def submit_together(**options):
            caller.submitting = True
            decided.wait()
            return submit(**options)

        def confirm():
            start.wait()
            try:
                return characters.confirm_generation_fallback(source.job_id, request)
            except WebApplicationError as error:
                return error
            finally:
                # A loser must be able to return while the winner is still
                # outside submit. No thread scheduling or sleeps are assumed.
                if not getattr(caller, "submitting", False):
                    decided.wait()

        monkeypatch.setattr(registry, "submit", submit_together)
        with ThreadPoolExecutor(max_workers=callers) as pool:
            replies = list(pool.map(lambda _: confirm(), range(callers)))
        submitted = set(registry._jobs) - {source.job_id}
        completed = [_finished_job(registry, job_id) for job_id in submitted]
        assert fallback.calls == expected, (len(submitted), len(fallback.calls))
        assert len(submitted) == 1
        assert completed[0].status == "SUCCEEDED"
        assert completed[0].result.audit.get("resumed_from_stage") == resumed_from
        assert completed[0].result.usage_summary.invocation_count == 5
        assert completed[0].result.request.request_id == source.request_id
        assert application.failover_confirmation_store.get(source.request_id) is None
        accepted = set()
        for reply in replies:
            if isinstance(reply, WebApplicationError):
                assert reply.status_code == 409 and reply.retryable
                assert reply.code == "FALLBACK_CONFIRMATION_IN_PROGRESS"
            else:
                accepted.add(reply.job_id)
        assert accepted == submitted
        _verify_saved_confirmation(request, tmp_path / "confirmed.sqlite3", completed[0].result)


def _assert_confirmation_unavailable(request, source):
    with pytest.raises(WebApplicationError) as rejected:
        characters.confirm_generation_fallback(source.job_id, request)
    assert rejected.value.status_code == 409
    assert rejected.value.code == "FALLBACK_CONFIRMATION_NOT_AVAILABLE"
    assert not rejected.value.retryable


@contextmanager
def _pause_fallback_stage(monkeypatch, fallback, stage):
    """Keep one real workflow invocation in the selected offline model stage."""
    entered = Event()
    release = Event()
    generate = fallback.generate

    def paused(prompt):
        if prompt.response_format == stage:
            entered.set()
            assert release.wait(30)
        return generate(prompt)

    with monkeypatch.context() as patch:
        patch.setattr(fallback, "generate", paused)
        try:
            yield entered
        finally:
            release.set()


def test_fallback_confirmation_double_click_and_completed_replay(monkeypatch):
    with _pending_confirmation() as (request, source, fallback):
        registry = request.app.state.live_jobs
        with _pause_fallback_stage(monkeypatch, fallback, _CONFIRMED_STAGES[0]) as entered:
            accepted = characters.confirm_generation_fallback(source.job_id, request)
            assert entered.wait(30)
            _assert_confirmation_unavailable(request, source)
        completed = _finished_job(registry, accepted.job_id)
        assert completed.status == "SUCCEEDED"
        _assert_confirmation_unavailable(request, source)
        assert set(registry._jobs) == {source.job_id, accepted.job_id}
        assert fallback.calls == _CONFIRMED_STAGES
        assert registry.get(accepted.job_id).result == completed.result


@pytest.mark.parametrize("withdraw", [
    characters.cancel_generation_job, characters.dismiss_generation_fallback,
])
def test_fallback_confirmation_withdrawn_before_claim(withdraw):
    with _pending_confirmation() as (request, source, fallback):
        withdrawn = withdraw(source.job_id, request)
        assert not withdrawn.fallback_confirmation_required
        _assert_confirmation_unavailable(request, source)
        assert set(request.app.state.live_jobs._jobs) == {source.job_id}
        assert fallback.calls == []


@pytest.mark.parametrize("withdraw", [
    characters.cancel_generation_job, characters.dismiss_generation_fallback,
])
def test_fallback_confirmation_withdraw_during_submission(monkeypatch, withdraw):
    """Withdrawal cannot steal an existing claim or enable a second submission."""
    with _pending_confirmation() as (request, source, fallback):
        registry = request.app.state.live_jobs
        submit = registry.submit
        entered = Event()
        release = Event()

        def paused_submit(**options):
            entered.set()
            assert release.wait(30)
            return submit(**options)

        monkeypatch.setattr(registry, "submit", paused_submit)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(characters.confirm_generation_fallback, source.job_id, request)
            try:
                assert entered.wait(30)
                withdraw(source.job_id, request)
                with pytest.raises(WebApplicationError) as duplicate:
                    characters.confirm_generation_fallback(source.job_id, request)
                assert duplicate.value.code == "FALLBACK_CONFIRMATION_IN_PROGRESS"
            finally:
                release.set()
            accepted = first.result(timeout=30)
        assert _finished_job(registry, accepted.job_id).status == "SUCCEEDED"
        assert fallback.calls == _CONFIRMED_STAGES
        assert set(registry._jobs) == {source.job_id, accepted.job_id}


def test_fallback_confirmation_expiry_prevents_submission():
    clock = _VirtualClock()
    with _pending_confirmation(clock=clock) as (request, source, fallback):
        application = request.app.state.character_generation
        clock.advance(application.failover_confirmation_store.ttl_seconds)
        assert application.checkpoint_store.get(source.request_id) is not None
        _assert_confirmation_unavailable(request, source)
        status = characters.get_generation_job(source.job_id, request)
        assert not status.fallback_confirmation_required
        assert set(request.app.state.live_jobs._jobs) == {source.job_id}
        assert fallback.calls == []


def test_fallback_confirmation_queue_full_then_retry():
    with _pending_confirmation(capacity=1) as (request, source, fallback):
        registry = request.app.state.live_jobs
        entered = Event()
        release = Event()

        def occupy_only_slot():
            entered.set()
            assert release.wait(30)

        blocker = registry.submit(
            kind="character_generation", provider="offline", model="offline",
            work=occupy_only_slot,
        )
        try:
            assert entered.wait(30)
            with pytest.raises(WebApplicationError) as busy:
                characters.confirm_generation_fallback(source.job_id, request)
            assert busy.value.status_code == 429
            assert busy.value.code == "LIVE_EXECUTION_BUSY"
            assert characters.get_generation_job(source.job_id, request).fallback_confirmation_required
            assert set(registry._jobs) == {source.job_id, blocker.job_id}
            assert fallback.calls == []
        finally:
            release.set()
        assert _finished_job(registry, blocker.job_id).status == "SUCCEEDED"
        accepted = characters.confirm_generation_fallback(source.job_id, request)
        assert _finished_job(registry, accepted.job_id).status == "SUCCEEDED"
        assert set(registry._jobs) == {source.job_id, blocker.job_id, accepted.job_id}
        assert fallback.calls == _CONFIRMED_STAGES
        _assert_confirmation_unavailable(request, source)


def test_fallback_confirmation_shutdown_rolls_back_claim():
    with _pending_confirmation() as (request, source, fallback):
        registry = request.app.state.live_jobs
        registry.shutdown()
        for _ in range(2):
            with pytest.raises(WebApplicationError) as closed:
                characters.confirm_generation_fallback(source.job_id, request)
            assert closed.value.status_code == 503
            assert closed.value.code == "LIVE_EXECUTION_SHUTDOWN"
            assert characters.get_generation_job(source.job_id, request).fallback_confirmation_required
        assert set(registry._jobs) == {source.job_id}
        assert fallback.calls == []


def test_fallback_confirmation_model_failure_consumes_authorization():
    failures = {"character_concept_selection": "rate_limit"}
    with _pending_confirmation(fallback_failures=failures) as (request, source, fallback):
        registry = request.app.state.live_jobs
        accepted = characters.confirm_generation_fallback(source.job_id, request)
        failed = _finished_job(registry, accepted.job_id)
        assert failed.status == "FAILED" and failed.result is None
        assert failed.error.code == "PROVIDER_FAILOVER_FAILED"
        assert failed.error.details["fallback_failure_code"] == PROVIDER_RATE_LIMITED
        _assert_confirmation_unavailable(request, source)
        assert set(registry._jobs) == {source.job_id, accepted.job_id}
        assert fallback.calls == ["character_concept_selection"]


def _next_confirmation(request, source):
    """A fresh primary failure with a new job and batch under one business ID."""
    registry = request.app.state.live_jobs
    application = request.app.state.character_generation
    application.cooldown_registry.clear()
    previous = application.checkpoint_store.get(source.request_id)
    payload = _request(source.request_id)
    accepted = application.submit_live_job(payload, registry, job_id="next_primary_job")
    next_source = _finished_job(registry, accepted.job_id)
    assert next_source.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
    checkpoint = application.checkpoint_store.get(source.request_id)
    assert checkpoint.next_stage == "selector"
    if previous is not None:
        assert checkpoint.concept_batch_id != previous.concept_batch_id
    return next_source, checkpoint


def _confirm_replacement(request, source, next_source, checkpoint):
    """Old URLs cannot confirm, withdraw, or hide the new generation."""
    application = request.app.state.character_generation
    registry = request.app.state.live_jobs
    assert application.checkpoint_store.get(source.request_id) is checkpoint
    pending = application.failover_confirmation_store.get(source.request_id)
    assert pending.source_job_id == next_source.job_id
    assert not characters.get_generation_job(source.job_id, request).fallback_confirmation_required
    _assert_confirmation_unavailable(request, source)
    characters.cancel_generation_job(source.job_id, request)
    characters.dismiss_generation_fallback(source.job_id, request)
    assert characters.get_generation_job(next_source.job_id, request).fallback_confirmation_required
    accepted = characters.confirm_generation_fallback(next_source.job_id, request)
    completed = _finished_job(registry, accepted.job_id)
    assert completed.status == "SUCCEEDED"
    assert completed.result.concept_batch_id == checkpoint.concept_batch_id
    assert application.failover_confirmation_store.get(source.request_id) is None
    assert application.checkpoint_store.get(source.request_id) is None
    return accepted.job_id


def test_fallback_confirmation_old_submit_failure_preserves_new_claim(monkeypatch):
    with _pending_confirmation() as (request, source, fallback):
        registry = request.app.state.live_jobs
        store = request.app.state.character_generation.failover_confirmation_store
        entered = Event()
        release = Event()

        def reject_old_submission(**options):
            entered.set()
            assert release.wait(30)
            raise WebApplicationError(
                "LIVE_EXECUTION_BUSY", "queue full", status_code=429,
                stage="live_execution", retryable=True,
            )

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                with monkeypatch.context() as patch:
                    patch.setattr(registry, "submit", reject_old_submission)
                    old = pool.submit(characters.confirm_generation_fallback, source.job_id, request)
                    assert entered.wait(30)
                next_source, checkpoint = _next_confirmation(request, source)
                current = store.get(source.request_id)
                assert store.claim(current, "owner")
            finally:
                release.set()
            with pytest.raises(WebApplicationError) as busy:
                old.result(timeout=30)
            assert busy.value.code == "LIVE_EXECUTION_BUSY"
        assert not store.rollback(current, "stranger")
        assert not store.commit(current, "stranger")
        assert not store.claim(current, "stranger")
        assert store.rollback(current, "owner")
        assert fallback.calls == []
        job_id = _confirm_replacement(request, source, next_source, checkpoint)
        assert set(registry._jobs) == {source.job_id, next_source.job_id, job_id}
        assert fallback.calls == _CONFIRMED_STAGES


def test_fallback_confirmation_late_success_preserves_new_checkpoint(monkeypatch):
    with _pending_confirmation(workers=2) as (request, source, fallback):
        registry = request.app.state.live_jobs
        with _pause_fallback_stage(monkeypatch, fallback, _CONFIRMED_STAGES[-1]) as entered:
            accepted = characters.confirm_generation_fallback(source.job_id, request)
            assert entered.wait(30)
            next_source, checkpoint = _next_confirmation(request, source)
        assert _finished_job(registry, accepted.job_id).status == "SUCCEEDED"
        assert fallback.calls == _CONFIRMED_STAGES
        job_id = _confirm_replacement(request, source, next_source, checkpoint)
        assert set(registry._jobs) == {source.job_id, accepted.job_id, next_source.job_id, job_id}
        assert fallback.calls == _CONFIRMED_STAGES * 2


def test_fallback_confirmation_late_primary_failure_cannot_replace_newer_request():
    """A superseded primary may fail after another primary has already failed."""
    entered = Event()
    release = Event()

    def delay_first_failure():
        if not entered.is_set():
            entered.set()
            assert release.wait(30)

    with _confirmation_request(workers=2, on_primary_failure=delay_first_failure) as (request, models):
        registry = request.app.state.live_jobs
        first = characters.submit_generation_job(_request("confirm_race"), request)
        try:
            assert entered.wait(30)
            next_source, checkpoint = _next_confirmation(request, registry.get(first.job_id))
        finally:
            release.set()
        source = _finished_job(registry, first.job_id)
        assert source.status == "FAILED"
        fallback = _model_for(models, FALLBACK_ROUTE)
        assert fallback.calls == []
        job_id = _confirm_replacement(request, source, next_source, checkpoint)
        assert set(registry._jobs) == {source.job_id, next_source.job_id, job_id}
        assert fallback.calls == _CONFIRMED_STAGES


def test_fallback_confirmation_without_checkpoint_cannot_start_after_replacement(monkeypatch):
    """An accepted fallback delayed before its body must still respect a newer primary."""
    entered = Event()
    release = Event()
    with _confirmation_request(workers=2, failed_stage="character_concept_search") as (request, models):
        registry = request.app.state.live_jobs
        application = request.app.state.character_generation
        first = characters.submit_generation_job(_request("confirm_race"), request)
        source = _finished_job(registry, first.job_id)
        assert source.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
        assert application.checkpoint_store.get(source.request_id) is None
        submit = registry.submit

        def delay_fallback(*, work, **options):
            def paused_work():
                entered.set()
                assert release.wait(30)
                return work()

            return submit(work=paused_work, **options)

        try:
            with monkeypatch.context() as patch:
                patch.setattr(registry, "submit", delay_fallback)
                accepted = characters.confirm_generation_fallback(source.job_id, request)
                assert entered.wait(30)
            primary = _model_for(models, PRIMARY_ROUTE)
            primary.failures = {"character_concept_selection": "reasoning"}
            next_source, checkpoint = _next_confirmation(request, source)
        finally:
            release.set()
        stale = _finished_job(registry, accepted.job_id)
        fallback = _model_for(models, FALLBACK_ROUTE)
        assert fallback.calls == []
        assert stale.status == "FAILED" and stale.result is None
        assert stale.error.code == "FALLBACK_CONFIRMATION_NOT_AVAILABLE"
        job_id = _confirm_replacement(request, source, next_source, checkpoint)
        assert set(registry._jobs) == {source.job_id, accepted.job_id, next_source.job_id, job_id}
        assert fallback.calls == _CONFIRMED_STAGES


def test_confirm_dismiss_clears_confirmation_without_fallback_call(tmp_path) -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "reasoning"},
        mode="confirm",
    )
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=2,
        timeout_seconds=15,
        ttl_seconds=120,
    )
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )
    with TestClient(
        app,
        client=("127.0.0.1", 45555),
        base_url="http://127.0.0.1:8000",
    ) as client:
        submitted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "设计一名取消切换角色。", "request_id": "dismiss_job"},
        )
        job_id = submitted.json()["job_id"]
        failed = _wait_terminal(client, job_id)
        assert failed["error"]["code"] == "FALLBACK_CONFIRMATION_REQUIRED"
        dismissed = client.post(
            f"/api/characters/generate/jobs/{job_id}/dismiss-fallback"
        )
        assert dismissed.status_code == 200
        assert dismissed.json()["fallback_confirmation_required"] is False
        fallback = _model_for(models, FALLBACK_ROUTE)
        assert fallback is not None and fallback.calls == []
    registry.shutdown()


def test_primary_cooldown_switches_auto_and_recovers_after_expiry(tmp_path) -> None:
    clock = _VirtualClock()
    registry = ProviderCooldownRegistry(clock=clock)
    application, models, configuration = _build_live_application(
        primary_failures={"character_concept_search": "full_timeout"},
        cooldown_registry=registry,
    )
    first = _run_generated(application, "cooldown_first")
    assert first.audit["failover"]["trigger"] == FULL_ATTEMPT_TIMEOUT
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.calls == ["character_concept_search"]
    assert fallback.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    key = route_identity_key(
        provider=PRIMARY_ROUTE.provider_id,
        model=PRIMARY_ROUTE.model_id,
        base_url=PRIMARY_ROUTE.base_url,
    )
    assert registry.active(key) is not None

    # Next fresh job during cooldown uses fallback without calling primary again.
    primary.calls.clear()
    fallback.calls.clear()
    second = _run_generated(application, "cooldown_second")
    assert primary.calls == []
    assert fallback.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert second.audit["failover"]["trigger"] == FULL_ATTEMPT_TIMEOUT
    assert second.model_invocations[0].route_role == "FALLBACK"
    assert second.model_invocations[0].failover_trigger == FULL_ATTEMPT_TIMEOUT

    # After cooldown expiry a new task tries the primary model again.
    clock.advance(121)
    primary.calls.clear()
    primary.failures.clear()
    fallback.calls.clear()
    third = _run_generated(application, "cooldown_third")
    assert primary.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert fallback.calls == []
    assert "failover" not in third.audit


def test_primary_cooldown_without_fallback_reports_reason_and_remaining_time(tmp_path) -> None:
    clock = _VirtualClock()
    registry = ProviderCooldownRegistry(clock=clock)
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "full_timeout"},
        fallback_route=None,
        mode="off",
        cooldown_registry=registry,
    )
    with pytest.raises(WebApplicationError) as first:
        application.generate(_request("cooldown_no_fallback_1"))
    assert first.value.code == "PROVIDER_TIMEOUT"
    primary = _model_for(models, PRIMARY_ROUTE)
    assert primary is not None
    primary.calls.clear()
    # Avoid failing on retry so we can observe the cooldown gate only.
    primary.failures.clear()
    with pytest.raises(WebApplicationError) as blocked:
        application.generate(_request("cooldown_no_fallback_2"))
    assert blocked.value.code == "PROVIDER_COOLDOWN_ACTIVE"
    assert blocked.value.details["cooldown_trigger"] == FULL_ATTEMPT_TIMEOUT
    assert blocked.value.details["cooldown_remaining_seconds"] == pytest.approx(120.0)
    assert "冷却" in blocked.value.message
    assert primary.calls == []


def test_confirm_mode_cooldown_gate_requires_confirmation_without_primary_call(tmp_path) -> None:
    clock = _VirtualClock()
    registry = ProviderCooldownRegistry(clock=clock)
    application, models, _ = _build_live_application(
        mode="confirm",
        cooldown_registry=registry,
    )
    key = route_identity_key(
        provider=PRIMARY_ROUTE.provider_id,
        model=PRIMARY_ROUTE.model_id,
        base_url=PRIMARY_ROUTE.base_url,
    )
    classification = classify_provider_failure(
        _with_audit(
            ModelTimeoutError("timeout"),
            _audit(retry_stop_reason="FULL_ATTEMPT_TIMEOUT"),
        )
    )
    registry.record_failure(key, classification)
    with pytest.raises(WebApplicationError) as captured:
        application.generate(_request("cooldown_confirm"))
    assert captured.value.code == "FALLBACK_CONFIRMATION_REQUIRED"
    assert captured.value.details["fallback_confirmation_required"] is True
    assert captured.value.details["fallback_called"] is False
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and primary.calls == []
    assert fallback is not None and fallback.calls == []


def test_checkpoint_rejects_changed_fallback_route_without_provider_call(tmp_path) -> None:
    configuration_holder: dict[str, Any] = {}
    primary = PRIMARY_ROUTE
    fallback = FALLBACK_ROUTE
    configuration = ResolvedLiveProviderConfiguration(
        route=primary,
        api_key="primary-secret-key",
        source="test",
        generation_mode="balanced",
        fallback_route=fallback,
        fallback_api_key="fallback-secret-key",
        fallback_generation_mode="balanced",
        failover_mode="off",
    )
    configuration_holder["config"] = configuration
    models: dict[tuple[str, str, str | None], _RouteModel] = {}

    def factory(**options):
        route = options.get("runtime_route")
        if route is None:
            return OfflineCharacterGenerationV2Model()
        key = (route.provider_id, route.model_id, route.base_url)
        if key not in models:
            models[key] = _RouteModel(
                provider=route.provider_id,
                model=route.model_id,
                failures=(
                    {"character_concept_selection": "reasoning"}
                    if route.provider_id == primary.provider_id
                    else None
                ),
            )
        return models[key]

    application = build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "placeholder"},
        model_factory=factory,
        generation_mode="live",
        live_provider_resolver=lambda: configuration_holder["config"],
    )
    with pytest.raises(WebApplicationError) as first:
        application.generate(_request("checkpoint_fallback_change"))
    assert first.value.code == "REASONING_BUDGET_EXHAUSTED"
    checkpoint = application.checkpoint_store.get("checkpoint_fallback_change")
    assert checkpoint is not None
    assert checkpoint.next_stage == "selector"
    assert checkpoint.fallback_model_config_fingerprint is not None
    calls_before = sum(len(model.calls) for model in models.values())

    changed_fallback = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-flash",
        profile=PROVIDER_PROFILES["deepseek"],
        base_url=PROVIDER_PROFILES["deepseek"].default_base_url,
        source="test",
    )
    configuration_holder["config"] = replace(
        configuration,
        fallback_route=changed_fallback,
        fallback_generation_mode="fast",
    )
    with pytest.raises(WebApplicationError) as changed:
        application.prepare_resume_live_job(checkpoint)
    assert changed.value.code == "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE"
    assert changed.value.details["reason_code"] == "CHECKPOINT_MODEL_CONFIG_CHANGED"
    assert sum(len(model.calls) for model in models.values()) == calls_before


def test_kv_cache_static_prefix_remains_byte_identical_after_failover_switch() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "reasoning"},
    )
    _run_generated(application, "failover_kv_cache")
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    primary_search = primary.prompts[0]
    fallback_search = fallback.prompts[0]
    fallback_planner = fallback.prompts[2]
    assert primary_search.shared_system_prefix is not None
    assert (
        primary_search.shared_system_prefix.encode("utf-8")
        == fallback_search.shared_system_prefix.encode("utf-8")
        == fallback_planner.shared_system_prefix.encode("utf-8")
    )


def test_generator_reasoning_exhaustion_without_fallback_returns_chinese_message() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_draft_proposal_v1": "reasoning"},
        fallback_route=None,
        mode="off",
    )
    with pytest.raises(WebApplicationError) as captured:
        application.generate(_request("reasoning_no_fallback"))
    error = captured.value
    assert error.code == "REASONING_BUDGET_EXHAUSTED"
    assert error.details["reasoning_tokens"] == 10000
    assert error.details["visible_output_tokens"] == 0
    assert "内部推理" in error.message
    assert "尚未生成可用正文" in error.message
    assert "调整生成模式" in error.message
    primary = _model_for(models, PRIMARY_ROUTE)
    assert primary is not None
    assert primary.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]


def test_quota_switch_requires_separate_authorization_and_default_off(tmp_path) -> None:
    # Default off: quota failure does not switch.
    application_off, models_off, _ = _build_live_application(
        primary_failures={"character_concept_search": "quota"},
    )
    with pytest.raises(WebApplicationError) as captured:
        application_off.generate(_request("quota_default_off"))
    assert captured.value.code == "PROVIDER_RATE_LIMITED"
    fallback_off = _model_for(models_off, FALLBACK_ROUTE)
    assert fallback_off is not None and fallback_off.calls == []

    # Explicit authorization allows conditional switch.
    application_on, models_on, _ = _build_live_application(
        primary_failures={"character_concept_search": "quota"},
        triggers={"quota_or_balance": True},
    )
    response = _run_generated(application_on, "quota_authorized")
    fallback_on = _model_for(models_on, FALLBACK_ROUTE)
    assert fallback_on is not None
    assert len(fallback_on.calls) == 4
    assert response.audit["failover"]["trigger"] == QUOTA_EXHAUSTED


def test_fallback_401_or_403_after_switch_reports_both_failures_without_request_retry() -> None:
    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "reasoning"},
        fallback_failures={"character_concept_search": "auth"},
    )
    with pytest.raises(WebApplicationError) as captured:
        application.generate(_request("fallback_auth_fail"))
    assert captured.value.code == "PROVIDER_FAILOVER_FAILED"
    assert captured.value.details["fallback_failure_code"] == "AUTHENTICATION_FAILED"
    fallback = _model_for(models, FALLBACK_ROUTE)
    primary = _model_for(models, PRIMARY_ROUTE)
    assert fallback is not None and primary is not None
    assert primary.calls == ["character_concept_search"]
    assert fallback.calls == ["character_concept_search"]


def test_usage_summary_remains_incomplete_when_usage_is_missing() -> None:
    summary = summarize_model_usage(
        (
            _audit(input_tokens=None, output_tokens=None),
            _audit(input_tokens=200, output_tokens=100, reasoning_tokens=20, visible_output_tokens=80),
        )
    )
    assert summary.incomplete if hasattr(summary, "incomplete") else True
    assert summary.complete is False
    assert summary.invocation_count == 2
    assert summary.reported_usage_count == 2
    assert summary.known_input_tokens == 200
    assert summary.known_output_tokens == 100
    assert summary.reasoning_tokens == 20


# ---------------------------------------------------------------------------
# Eligibility trigger categories used by settings/UI
# ---------------------------------------------------------------------------


def test_capacity_503_and_connection_classes_are_allowed_by_trigger_settings() -> None:
    for trigger in (PROVIDER_CONNECTION_FAILURE, PROVIDER_UNAVAILABLE, PROVIDER_HTTP_503, PROVIDER_HTTP_502):
        if trigger == PROVIDER_CONNECTION_FAILURE:
            error = _with_audit(ModelProviderError("network"), _audit(outcome="network"))
            setting = "connection_failure"
        elif trigger == PROVIDER_HTTP_503:
            error = _with_audit(
                ModelUnavailableError("503"),
                _audit(outcome="unavailable", upstream_status=503),
            )
            setting = "server_error"
        elif trigger == PROVIDER_HTTP_502:
            error = _with_audit(
                ModelUnavailableError("502"),
                _audit(outcome="unavailable", upstream_status=502),
            )
            setting = "server_error"
        else:
            error = _with_audit(
                ModelUnavailableError("unavailable"),
                _audit(outcome="unavailable", upstream_status=None),
            )
            setting = "server_error"
        classification = classify_provider_failure(error)
        assert classification.trigger == trigger
        assert evaluate_failover(
            classification,
            mode="auto",
            triggers={setting: True},
            fallback_available=True,
            fallback_route_distinct=True,
        ).allowed


def test_model_context_limit_and_malformed_conditional_only_when_authorized() -> None:
    malformed = classify_provider_failure(ModelMalformedResponseError("bad reason", reason_code="INVALID_JSON"))
    assert malformed.trigger == INVALID_JSON
    assert not evaluate_failover(
        malformed,
        mode="auto",
        triggers=None,
        fallback_available=True,
        fallback_route_distinct=True,
    ).allowed
    assert evaluate_failover(
        malformed,
        mode="auto",
        triggers={"output_truncation": True},
        fallback_available=True,
        fallback_route_distinct=True,
    ).allowed


def _wait_terminal(client: TestClient, job_id: str, timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("live job did not settle")
