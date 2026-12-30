from __future__ import annotations

import json
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agents import (
    LiveLLMAdapter,
    ProviderCompletion,
)
from agents.character_generation_timeouts import GenerationTimeoutPolicy
from agents.errors import AgentError
from agents.models import ModelUsage
from agents.provider_failover import (
    CANON_CONFLICT,
    FROZEN_SPEC_INVALID,
    MODEL_RESPONSE_CONTRACT_INVALID,
    SCHEMA_INVALID,
    FailureCategory,
    classify_provider_failure,
    evaluate_failover,
)
from agents.provider_profiles import PROVIDER_PROFILES, ProviderRoute
from agents.provider_protocol import ProviderClientError
from character_intelligence.context import assemble_character_planning_context_v2
from character_intelligence.intent import CharacterDesignIntent
from character_intelligence.planner import CharacterDesignPlan
from character_intelligence.planner.character_concept_v2 import (
    CharacterConceptV2Error,
    validate_character_concept_search_response,
)
from character_intelligence.planner.character_generation_spec import (
    GenerationSpecFreezeError,
    GenerationSpecValidationReason,
)
from character_intelligence.planner.character_planner_v2 import (
    build_character_planner_prompt,
)
from character_intelligence.planner.concept_search_v2 import (
    build_concept_search_prompt,
)
from combat_semantics import CombatRoleProfile
from web.app import create_app
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry
from web.services.llm_provider_settings import ResolvedLiveProviderConfiguration


def _seed(concept_id: str, index: int) -> dict[str, Any]:
    return {
        "concept_id": concept_id,
        "one_line_identity": f"Role {index} is a restrained urban logistics coordinator.",
        "dramatic_axis": f"Direction {index} weighs protocol against an unspoken personal debt.",
        "character_contradiction": f"Direction {index} guards privacy while relying on a local partner.",
        "player_hook": f"Ask Direction {index} why the ledger stays open past curfew.",
        "relationship_axis": f"Direction {index} trades guarded cooperation for shared risk.",
        "gameplay_fantasy": f"Direction {index} anchors zone pressure and triggers a crisp counter window.",
        "bias_rule": (
            f"Direction {index} bias: chalk marks drawn by this character emit an audible chime "
            "whenever crossed within twenty meters, costing one breath of focus per trigger."
        ),
        "visual_anchor": f"Direction {index} wears a tailored slate coat with an asymmetrical brass clasp.",
        "differentiation_basis": [f"Direction {index} diverges through civic duty versus family obligation."],
        "major_risk": f"Direction {index} could flatten into pure procedure without a personal boundary.",
    }


def _valid_search_payload(*, include_null_intent: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "concepts": [_seed(f"concept_{index}", index) for index in range(1, 4)]
    }
    if include_null_intent:
        payload["resolved_intent"] = None
    return payload


def _valid_selector_payload() -> dict[str, Any]:
    return {
        "selected_concept_id": "concept_2",
        "selection_reasons": ["Strongest visible bias and personal dilemma."],
        "tradeoffs": ["Clarify pre-assignment cost in Planner."],
        "preserve_elements": ["dramatic_axis", "bias_rule"],
        "rejected_reasons": ["concept_1 is narrower on field pressure."],
    }


def _valid_planner_payload() -> dict[str, Any]:
    return {
        "character_core": {
            "core_desire": "Keep an unrecorded promise without sacrificing the unit.",
            "core_fear": "Being forced to sign off on a cover-up.",
        },
        "gameplay_identity": {
            "gameplay_fantasy": "Anchor a zone with audible boundary marks and detonate on breach.",
            "mechanic_identity_direction": "Timed boundary placement rewards positioning.",
        },
        "character_naming": {
            "proposal_version": "naming_proposal_v2",
            "candidates": [
                {
                    "name": "沈停云",
                    "identity_kind": "PERSONAL_NAME",
                    "identity_rationale": "平时登记用的普通名字，少有人知道背后来源。",
                    "form": "自然中文姓名",
                    "tradeoffs": "需要场景口音补足辨识度。",
                },
                {
                    "name": "Bellmark",
                    "identity_kind": "CODENAME",
                    "identity_rationale": "外勤搭档顺口喊出的无线电呼号。",
                    "form": "英文行动代号",
                    "tradeoffs": "日常文书里较少使用。",
                },
                {
                    "name": "Kestrel-V",
                    "identity_kind": "ALIAS",
                    "identity_rationale": "旧档案室留下的半正式缩写称呼。",
                    "form": "跨语种代称缩写",
                    "tradeoffs": "偏冷硬，需要反差动作软化。",
                },
            ],
            "selected_candidate_index": 2,
            "selection_rationale": "短促清亮，与声律界标意象贴合。",
            "rejected_candidates": [],
        },
    }


def _valid_proposal_payload() -> dict[str, Any]:
    return {
        "proposal_version": "character_draft_proposal_v1",
        "name": "Bellmark",
        "legal_age_status": "adult",
        "occupation": "Emergency Logistics Liaison",
        "social_role": "Bridges district dispatch and field containment crews.",
        "design_pitch": "A poised coordinator who turns boundary rules into resonant traps.",
        "personality": [
            "Marks every margin in blue ink before agreeing to a handoff.",
            "Keeps a thermos of bitter barley tea on standby for night crews.",
            "Refuses to raise her voice even when an inspection stalls.",
            "Memorizes shortcut stairwells rather than trusting elevator power.",
        ],
        "background": "She left a municipal archive post after a sealed manifest went missing.",
        "story_hook": "A newly flagged district dispatch carries her old archive stamp.",
        "ability_concept": "Draws visible chalk boundaries that ring when crossed and snap tight.",
        "knowledge_scope": "District dispatch routes and emergency containment protocols.",
        "relationship_ideas": [
            "A former archive mentor still holds the missing ledger page."
        ],
        "visual_direction": "Asymmetrical slate containment trench with brass resonance pins.",
    }


class _FakeOpenCodeClient:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.requests: list[dict[str, Any]] = []

    def complete(self, **request: Any) -> ProviderCompletion:
        self.requests.append(deepcopy(request))
        result = self._handler(dict(request), len(self.requests))
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, ProviderCompletion):
            return result
        return ProviderCompletion(
            text=json.dumps(result, ensure_ascii=False),
            tool_calls=(),
            finish_reason="stop",
            usage=ModelUsage(
                input_tokens=120,
                output_tokens=64,
                total_tokens=184,
                cached_input_tokens=60,
                cache_miss_input_tokens=60,
            ),
            request_id=f"fake_req_{len(self.requests)}",
            http_status=200,
        )


def _glm_route() -> ProviderRoute:
    return ProviderRoute(
        operation="character_generation",
        provider_id="opencode_go",
        model_id="glm-5.3-flash",
        profile=PROVIDER_PROFILES["opencode_go"],
        base_url="https://opencode.ai/inference/go/openai/v1",
        source="user_settings",
    )


def _fallback_route() -> ProviderRoute:
    return ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-flash",
        profile=PROVIDER_PROFILES["deepseek"],
        base_url="https://api.deepseek.com",
        source="user_settings",
    )


def _build_glm_app(
    *,
    primary_client: _FakeOpenCodeClient,
    fallback_client: _FakeOpenCodeClient | None = None,
    failover_mode: str = "off",
    failover_triggers: dict[str, bool] | None = None,
):
    primary_route = _glm_route()
    fallback_route = _fallback_route() if failover_mode != "off" or fallback_client is not None else None
    config = ResolvedLiveProviderConfiguration(
        route=primary_route,
        api_key="fake-primary-key",
        source="user_settings",
        generation_mode="balanced",
        fallback_route=fallback_route,
        fallback_api_key="fake-fallback-key" if fallback_route is not None else None,
        fallback_generation_mode="balanced",
        failover_mode=failover_mode,
        failover_triggers=failover_triggers or {
            "reasoning_budget_exhausted": True,
            "full_attempt_timeout": True,
            "rate_limited": True,
            "server_error": True,
            "connection_failure": True,
            "quota_or_balance": False,
            "output_truncation": False,
            "context_length": False,
        },
        generation_timeout=GenerationTimeoutPolicy(),
    )

    def factory(**options: Any):
        route = options.get("runtime_route")
        if route is None:
            return OfflineCharacterGenerationV2Model()
        client = (
            primary_client
            if route.provider_id == primary_route.provider_id and route.model_id == primary_route.model_id
            else fallback_client
        )
        assert client is not None
        return LiveLLMAdapter(
            client,
            provider=route.provider_id,
            model=route.model_id,
            profile=route.profile,
            route=route,
            timeout_seconds=180.0,
            max_retries=0,
        )

    return build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "fake-primary-key"},
        model_factory=factory,
        generation_mode="live",
        live_provider_resolver=lambda: config,
    )


def _wait_terminal(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("job did not reach terminal status")


def _stage_payload_router(search_payload: Any):
    def handle(request: dict[str, Any], _call_index: int) -> Any:
        user_payload = json.loads(request["messages"][1]["content"])
        task_contract = user_payload["task_contract"]
        if "Concept Search v1" in task_contract:
            return search_payload
        if "Concept Selector v1" in task_contract:
            return _valid_selector_payload()
        if "Character Planner v1" in task_contract:
            return _valid_planner_payload()
        return _valid_proposal_payload()

    return handle


def test_glm_concept_search_prompt_contract_and_kv_prefix_stay_consistent() -> None:
    profile = CombatRoleProfile(primary_role="support")
    context = assemble_character_planning_context_v2(
        CharacterDesignPlan.from_intent(
            CharacterDesignIntent(
                raw_request="设计一位冷静但不冷漠的应急联络员。",
                combat_role_profile=profile,
            )
        ),
        request={
            "request_id": "glm_prompt_check",
            "hard_constraints": [],
            "soft_preferences": [],
            "desired_connections": [],
            "combat_role_profile": profile.to_dict(),
        },
        canon_records={},
    )
    search_prompt = build_concept_search_prompt(context)
    planner_prompt = build_character_planner_prompt(context, selected_concept_seed=None)
    search_messages = LiveLLMAdapter._provider_messages(search_prompt)
    planner_messages = LiveLLMAdapter._provider_messages(planner_prompt)

    assert search_messages[0]["content"] == planner_messages[0]["content"]
    user_payload = json.loads(search_messages[1]["content"])
    keys = list(user_payload.keys())
    assert keys[:6] == [
        "task_contract",
        "task_summary",
        "task_instructions",
        "response_schema",
        "seed_fields",
        "required_concept_count",
    ]
    assert keys.index("anti_slop_guidance") < keys.index("planning_context")
    assert "'concepts'" in user_payload["task_summary"]
    assert "'resolved_intent'" in user_payload["task_summary"]
    assert "'concepts'" in user_payload["task_instructions"][0]
    assert "Top-level JSON shape" in user_payload["task_contract"]
    assert user_payload["response_schema"]["properties"]["resolved_intent"]["type"] == ["object", "null"]
    assert user_payload["response_schema"]["additionalProperties"] is False


def test_glm_valid_three_concepts_proceeds_into_selector_and_succeeds(tmp_path: Path) -> None:
    client = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload(include_null_intent=True)))
    application = _build_glm_app(primary_client=client)
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=10)
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "glm-valid.sqlite3",
    )
    try:
        with TestClient(app) as http:
            submitted = http.post(
                "/api/characters/generate/jobs",
                json={"brief": "设计一位应急联络员。", "request_id": "glm_valid_001"},
            )
            assert submitted.status_code == 202
            done = _wait_terminal(http, submitted.json()["job_id"])
    finally:
        registry.shutdown()

    assert done["status"] == "SUCCEEDED"
    assert len(client.requests) == 4
    assert all(req["response_contract"].mode.value == "json_object" for req in client.requests)
    assert client.requests[0]["model"] == "glm-5.3-flash"
    assert client.requests[0]["messages"][0]["content"] == client.requests[2]["messages"][0]["content"]
    result = done["result"]
    assert result["proposal"]["name"] == "Bellmark"
    assert len(result["concept_candidates"]) == 3
    assert result["concept_selection"]["selected_concept_id"] == "concept_2"


@pytest.mark.parametrize(
    ("bad_payload", "expected_reason_code", "expected_contract_reason", "expected_field_path", "expected_present", "expected_concept_count", "expected_unknown_count", "expected_extra_fields"),
    [
        (
            {
                "seeds": [_seed(f"c_{i}", i) for i in range(1, 4)],
                "secret_token_field": "SECRET_MISSING_CONCEPTS_BODY",
                "空间键名": "SECRET_CN",
            },
            "concept_search_missing_concepts",
            "MISSING_CONCEPTS",
            "concepts",
            {"concepts": False, "resolved_intent": False},
            None,
            3,
            ["<redacted>", "<redacted>", "seeds"],
        ),
        (
            {
                "concepts": [_seed(f"c_{i}", i) for i in range(1, 4)],
                "summary": "SECRET_EXTRA_SUMMARY",
                "api_key_note": "SECRET_KEY_NOTE",
            },
            "concept_search_extra_top_level_keys",
            "EXTRA_TOP_LEVEL_KEYS",
            "response",
            {"concepts": True, "resolved_intent": False},
            3,
            2,
            ["<redacted>", "summary"],
        ),
        (
            {"concepts": "not-an-array"},
            "concept_field_invalid",
            "FIELD_TYPE_INVALID",
            "concepts",
            {"concepts": True, "resolved_intent": False},
            None,
            0,
            [],
        ),
        (
            {"concepts": [_seed(f"c_{i}", i) for i in range(1, 4)], "resolved_intent": ["bad"]},
            "concept_field_invalid",
            "FIELD_TYPE_INVALID",
            "resolved_intent",
            {"concepts": True, "resolved_intent": True},
            3,
            0,
            [],
        ),
        (
            {
                "concepts": [
                    {**_seed("c_1", 1), "differentiation_basis": "SECRET_STRING_INSTEAD_OF_LIST"},
                    _seed("c_2", 2),
                    _seed("c_3", 3),
                ]
            },
            "concept_field_invalid",
            "FIELD_TYPE_INVALID",
            "concepts[*].differentiation_basis",
            {"concepts": True, "resolved_intent": False},
            3,
            0,
            [],
        ),
        (
            {"concepts": [_seed("c_1", 1), _seed("c_2", 2)]},
            "concept_candidate_invalid",
            "CANDIDATE_VALIDATION_FAILED",
            "concepts",
            {"concepts": True, "resolved_intent": False},
            2,
            0,
            [],
        ),
    ],
)
def test_glm_invalid_concept_search_stops_at_search_with_sanitized_audit(
    tmp_path: Path,
    caplog,
    bad_payload: dict[str, Any],
    expected_reason_code: str,
    expected_contract_reason: str,
    expected_field_path: str,
    expected_present: dict[str, bool],
    expected_concept_count: int | None,
    expected_unknown_count: int,
    expected_extra_fields: list[str],
) -> None:
    primary_client = _FakeOpenCodeClient(_stage_payload_router(bad_payload))
    fallback_client = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload()))
    application = _build_glm_app(
        primary_client=primary_client,
        fallback_client=fallback_client,
        failover_mode="off",
    )
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=10)
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "glm-invalid.sqlite3",
    )
    try:
        with TestClient(app) as http:
            submitted = http.post(
                "/api/characters/generate/jobs",
                json={"brief": "设计一位应急联络员。", "request_id": "glm_invalid_001"},
            )
            assert submitted.status_code == 202
            failed = _wait_terminal(http, submitted.json()["job_id"])
    finally:
        registry.shutdown()

    assert failed["status"] == "FAILED"
    assert len(primary_client.requests) == 1
    assert len(fallback_client.requests) == 0

    error = failed["error"]
    assert error["code"] == "MODEL_RESPONSE_INVALID"
    assert error["status_code"] == 502
    assert error["stage"] == "concept_search"
    assert error["message"] == "The model returned a response that did not satisfy the concept contract."

    details = error["details"]
    assert details["reason_code"] == expected_reason_code
    assert details["field_path"] == expected_field_path
    assert details["response_contract"] == "character_concept_search"
    assert details["response_mode"] == "json_object"
    assert details["failure_phase"] == "concept_search"
    contract_diag = details["contract_diagnostics"]
    assert contract_diag["stage"] == "concept_search"
    assert contract_diag["response_mode"] == "json_object"
    assert contract_diag["contract_reason"] == expected_contract_reason
    assert contract_diag["known_fields_present"] == expected_present
    assert contract_diag["concept_count"] == expected_concept_count
    assert contract_diag["unknown_key_count"] == expected_unknown_count
    assert contract_diag["extra_fields"] == expected_extra_fields

    invocation = error["audit"]["model_invocations"][0]
    assert invocation["logical_stage"] == "concept_search"
    assert invocation["response_contract"] == "json_object"
    assert invocation["contract_diagnostics"] == contract_diag

    serialized = json.dumps(failed, ensure_ascii=False) + caplog.text
    for secret in (
        "SECRET_MISSING_CONCEPTS_BODY",
        "SECRET_CN",
        "SECRET_EXTRA_SUMMARY",
        "SECRET_KEY_NOTE",
        "SECRET_STRING_INSTEAD_OF_LIST",
        "secret_token_field",
        "api_key_note",
        "空间键名",
    ):
        assert secret not in serialized


def test_glm_contract_failover_respects_authorization_and_preserves_primary_audit(tmp_path: Path) -> None:
    missing_concepts_payload = {"seeds": [_seed(f"c_{i}", i) for i in range(1, 4)]}

    # 1. Failover mode auto, but output_truncation is NOT authorized -> 0 fallback calls.
    primary_unauth = _FakeOpenCodeClient(_stage_payload_router(missing_concepts_payload))
    fallback_unauth = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload()))
    app_unauth = _build_glm_app(
        primary_client=primary_unauth,
        fallback_client=fallback_unauth,
        failover_mode="auto",
        failover_triggers={
            "reasoning_budget_exhausted": True,
            "full_attempt_timeout": True,
            "rate_limited": True,
            "server_error": True,
            "connection_failure": True,
            "quota_or_balance": False,
            "output_truncation": False,
            "context_length": False,
        },
    )
    reg_unauth = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=10)
    web_unauth = create_app(
        generation_service=app_unauth,
        live_job_registry=reg_unauth,
        database_path=tmp_path / "glm-unauth.sqlite3",
    )
    try:
        with TestClient(web_unauth) as http:
            job_id = http.post(
                "/api/characters/generate/jobs",
                json={"brief": "设计一位应急联络员。", "request_id": "glm_unauth_001"},
            ).json()["job_id"]
            failed = _wait_terminal(http, job_id)
    finally:
        reg_unauth.shutdown()

    assert failed["status"] == "FAILED"
    assert len(primary_unauth.requests) == 1
    assert len(fallback_unauth.requests) == 0

    # 2. Authorized auto failover -> fallback takes over from concept_search and keeps primary audit.
    primary_auto = _FakeOpenCodeClient(_stage_payload_router(missing_concepts_payload))
    fallback_auto = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload()))
    app_auto = _build_glm_app(
        primary_client=primary_auto,
        fallback_client=fallback_auto,
        failover_mode="auto",
        failover_triggers={
            "reasoning_budget_exhausted": True,
            "full_attempt_timeout": True,
            "rate_limited": True,
            "server_error": True,
            "connection_failure": True,
            "quota_or_balance": False,
            "output_truncation": True,
            "context_length": False,
        },
    )
    reg_auto = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=10)
    web_auto = create_app(
        generation_service=app_auto,
        live_job_registry=reg_auto,
        database_path=tmp_path / "glm-auto.sqlite3",
    )
    try:
        with TestClient(web_auto) as http:
            job_id = http.post(
                "/api/characters/generate/jobs",
                json={"brief": "设计一位应急联络员。", "request_id": "glm_auto_001"},
            ).json()["job_id"]
            succeeded = _wait_terminal(http, job_id)
    finally:
        reg_auto.shutdown()

    assert succeeded["status"] == "SUCCEEDED"
    assert len(primary_auto.requests) == 1
    assert len(fallback_auto.requests) == 4
    invocations = succeeded["result"]["model_invocations"]
    assert len(invocations) == 5
    first_inv = invocations[0]
    assert first_inv["provider"] == "opencode_go"
    assert first_inv["model"] == "glm-5.3-flash"
    assert first_inv["route_role"] == "PRIMARY"
    assert first_inv["failover_trigger"] == MODEL_RESPONSE_CONTRACT_INVALID
    assert first_inv["contract_diagnostics"]["contract_reason"] == "MISSING_CONCEPTS"
    assert all(item["route_role"] == "FALLBACK" for item in invocations[1:])


def test_user_candidate_canon_and_frozen_spec_errors_stay_non_failover(tmp_path: Path) -> None:
    user_concept_error = CharacterConceptV2Error(
        "user supplied seed missing field",
        reason_code="concept_candidate_invalid",
        field_path="concepts",
    )
    assert classify_provider_failure(user_concept_error).category is FailureCategory.NEVER
    assert classify_provider_failure(user_concept_error).trigger == SCHEMA_INVALID

    class CanonViolationError(AgentError):
        pass

    assert classify_provider_failure(CanonViolationError("canon")).trigger == CANON_CONFLICT
    assert classify_provider_failure(CanonViolationError("canon")).category is FailureCategory.NEVER

    spec_error = GenerationSpecFreezeError(
        GenerationSpecValidationReason.HARD_FORBIDDEN_CONFLICT,
        "conflict",
    )
    assert classify_provider_failure(spec_error).trigger == FROZEN_SPEC_INVALID
    assert classify_provider_failure(spec_error).category is FailureCategory.NEVER

    for error in (user_concept_error, CanonViolationError("canon"), spec_error):
        evaluation = evaluate_failover(
            classify_provider_failure(error),
            mode="auto",
            triggers={"output_truncation": True, "reasoning_budget_exhausted": True},
            fallback_available=True,
            fallback_route_distinct=True,
        )
        assert not evaluation.allowed

    primary_client = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload()))
    fallback_client = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload()))
    application = _build_glm_app(
        primary_client=primary_client,
        fallback_client=fallback_client,
        failover_mode="auto",
        failover_triggers={"output_truncation": True},
    )
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=10)
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "glm-user-seed.sqlite3",
    )
    bad_user_seed = _seed("user_bad", 1)
    bad_user_seed["dramatic_axis"] = "   "
    try:
        with TestClient(app) as http:
            submitted = http.post(
                "/api/characters/generate/jobs",
                json={
                    "brief": "设计一位应急联络员。",
                    "request_id": "glm_user_seed_001",
                    "selected_concept_seed": bad_user_seed,
                    "concept_candidates": [
                        bad_user_seed,
                        _seed("user_2", 2),
                        _seed("user_3", 3),
                    ],
                },
            )
            assert submitted.status_code == 202
            failed = _wait_terminal(http, submitted.json()["job_id"])
    finally:
        registry.shutdown()

    assert failed["status"] == "FAILED"
    assert failed["error"]["code"] == "CONCEPT_CONTRACT_INVALID"
    assert failed["error"]["status_code"] == 422
    assert len(primary_client.requests) == 0
    assert len(fallback_client.requests) == 0


def test_glm_contract_failover_confirm_mode_pauses_then_resumes_from_search(tmp_path: Path) -> None:
    extra_keys_payload = {
        "concepts": [_seed(f"c_{i}", i) for i in range(1, 4)],
        "summary": "extra prose",
    }
    primary_client = _FakeOpenCodeClient(_stage_payload_router(extra_keys_payload))
    fallback_client = _FakeOpenCodeClient(_stage_payload_router(_valid_search_payload()))
    application = _build_glm_app(
        primary_client=primary_client,
        fallback_client=fallback_client,
        failover_mode="confirm",
        failover_triggers={
            "reasoning_budget_exhausted": True,
            "full_attempt_timeout": True,
            "rate_limited": True,
            "server_error": True,
            "connection_failure": True,
            "quota_or_balance": False,
            "output_truncation": True,
            "context_length": False,
        },
    )
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=10)
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "glm-confirm.sqlite3",
    )
    try:
        with TestClient(app) as http:
            submitted = http.post(
                "/api/characters/generate/jobs",
                json={"brief": "设计一位应急联络员。", "request_id": "glm_confirm_001"},
            )
            assert submitted.status_code == 202
            paused = _wait_terminal(http, submitted.json()["job_id"])
            assert paused["status"] == "FAILED"
            assert paused["error"]["code"] == "FALLBACK_CONFIRMATION_REQUIRED"
            assert paused["error"]["status_code"] == 409
            assert paused["error"]["stage"] == "concept_search"
            assert len(primary_client.requests) == 1
            assert len(fallback_client.requests) == 0

            confirmed = http.post(
                f"/api/characters/generate/jobs/{submitted.json()['job_id']}/confirm-fallback"
            )
            assert confirmed.status_code == 202
            resumed = _wait_terminal(http, confirmed.json()["job_id"])
    finally:
        registry.shutdown()

    assert resumed["status"] == "SUCCEEDED"
    assert len(primary_client.requests) == 1
    assert len(fallback_client.requests) == 4
    invocations = resumed["result"]["model_invocations"]
    assert len(invocations) == 5
    assert invocations[0]["provider"] == "opencode_go"
    assert invocations[0]["model"] == "glm-5.3-flash"
    assert invocations[0]["route_role"] == "PRIMARY"
    assert invocations[0]["failover_trigger"] == MODEL_RESPONSE_CONTRACT_INVALID
    assert invocations[0]["contract_diagnostics"]["contract_reason"] == "EXTRA_TOP_LEVEL_KEYS"


def test_glm_search_timeout_stops_after_single_full_attempt_without_retry() -> None:
    clock = [0.0]

    def raise_timeout(_request: dict[str, Any], _call_index: int) -> Any:
        clock[0] += 180.0
        raise ProviderClientError(
            "timeout",
            retryable=True,
            timeout_kind="READ_TIMEOUT",
        )

    primary_client = _FakeOpenCodeClient(raise_timeout)
    route = _glm_route()
    adapter = LiveLLMAdapter(
        primary_client,
        provider=route.provider_id,
        model=route.model_id,
        profile=route.profile,
        route=route,
        timeout_seconds=180.0,
        max_retries=2,
        monotonic=lambda: clock[0],
    )
    context = assemble_character_planning_context_v2(
        CharacterDesignPlan.from_intent(CharacterDesignIntent(raw_request="测试超时"))
    )
    prompt = build_concept_search_prompt(context)
    with pytest.raises(Exception) as raised:
        adapter.generate(prompt)
    assert len(primary_client.requests) == 1
    assert raised.value.audit.retry_stop_reason == "FULL_ATTEMPT_TIMEOUT"
    assert raised.value.audit.attempts[0].timeout_classification == "READ_TIMEOUT"


def test_validate_character_concept_search_response_never_unwraps_unverified_wrappers() -> None:
    wrapped = {"data": _valid_search_payload()}
    with pytest.raises(CharacterConceptV2Error) as raised:
        validate_character_concept_search_response(wrapped)
    assert raised.value.reason_code == "concept_search_missing_concepts"
    assert raised.value.contract_diagnostics["contract_reason"] == "MISSING_CONCEPTS"
    assert raised.value.contract_diagnostics["unknown_key_count"] == 1
    assert raised.value.contract_diagnostics["extra_fields"] == ["data"]
