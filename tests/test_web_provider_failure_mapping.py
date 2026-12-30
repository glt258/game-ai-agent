from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from agents.errors import ModelMalformedResponseError, ModelProviderError
from agents.models import ModelAttemptAudit, ModelInvocationAudit
from character_intelligence.planner.character_planner_v2 import CharacterPlannerV1Error
from web.app import create_app
from web.errors import map_generation_exception
from web.mappers.character_generation import to_error_response
from web.services.character_generation_v2_production import (
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry


class ProviderFailureModel:
    def generate(self, prompt):
        error = ModelProviderError("S1E_PROVIDER_FAILURE_SUPER_SECRET")
        error.audit = ModelInvocationAudit(
            session_id=prompt.session_id,
            turn_number=prompt.turn_number,
            provider="deepseek",
            model="deepseek-flash",
            outcome="provider",
            latency_ms=2875.0,
            retry_count=0,
            transport="openai_chat_completions",
            response_contract="json_object",
            error_message="provider request failed",
            provider_status_code=400,
            provider_retryable=None,
            upstream_status=400,
            upstream_error_type="invalid_request_error",
            upstream_error_code="unsupported_tool_schema",
            upstream_error_param="tools",
            provider_request_id="req-f3-safe",
            attempts=(
                ModelAttemptAudit(
                    attempt_number=1,
                    outcome="provider",
                    latency_ms=2875.0,
                    error_code="provider",
                ),
            ),
        )
        raise error


def _terminal(client: TestClient, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        body = client.get(f"/api/characters/generate/jobs/{job_id}").json()
        if body["status"] in {"SUCCEEDED", "FAILED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("character job did not reach a terminal state")


def test_model_provider_error_maps_to_typed_safe_web_failure() -> None:
    error = ModelProviderError("S1E_PROVIDER_FAILURE_SUPER_SECRET")
    mapped = map_generation_exception(error)

    assert mapped.code == "PROVIDER_FAILURE"
    assert mapped.status_code == 502
    assert mapped.stage == "generation_provider_invocation"
    assert mapped.retryable is False
    assert "S1E_PROVIDER_FAILURE_SUPER_SECRET" not in mapped.message


def test_model_response_invalid_exposes_its_mapped_status_in_error_body() -> None:
    mapped = map_generation_exception(ModelMalformedResponseError("invalid model response"))

    assert mapped.code == "MODEL_RESPONSE_INVALID"
    assert mapped.status_code == 502
    assert mapped.stage == "generation"
    assert mapped.retryable is False
    assert to_error_response(mapped).error.status_code == 502
    assert mapped.failure_diagnostic is not None
    assert mapped.failure_diagnostic.exception_type.endswith("ModelMalformedResponseError")
    assert mapped.failure_diagnostic.reason_code == "model_response_invalid"
    assert mapped.failure_diagnostic.provider_call_status == "UNKNOWN"


def test_planner_schema_error_maps_to_model_response_invalid_without_exposing_payload():
    error = CharacterPlannerV1Error(
        "character_core.core_desire must be a non-empty string"
    )
    error.audit = ModelInvocationAudit(
        session_id="planner-schema-error",
        turn_number=1,
        provider="deepseek",
        model="deepseek-flash",
        outcome="success",
        latency_ms=1.0,
        retry_count=0,
        response_contract="json_object",
        purpose="character_planner_v1",
    )

    mapped = map_generation_exception(error)

    assert mapped.code == "MODEL_RESPONSE_INVALID"
    assert mapped.status_code == 502
    assert mapped.stage == "planner"
    assert mapped.details["response_contract"] == "character_planner_proposal"
    assert mapped.retryable is False
    assert mapped.details["reason_code"] == "planner_response_contract_invalid"
    assert mapped.details["provider"] == "deepseek"
    assert mapped.details["model"] == "deepseek-flash"
    assert mapped.failure_diagnostic is not None
    assert mapped.failure_diagnostic.failed_phase == "UNKNOWN"
    assert mapped.failure_diagnostic.reason_code == "planner_response_contract_invalid"
    assert mapped.failure_diagnostic.provider_call_status == "YES"
    assert mapped.failure_diagnostic.audit_reference.startswith("provider_invocation:")
    assert "planner-schema-error" not in mapped.failure_diagnostic.audit_reference
    assert "character_core.core_desire" not in mapped.message
    assert "character_core.core_desire" not in mapped.details
    assert to_error_response(mapped).error.status_code == 502


def test_model_provider_error_preserves_known_retryability() -> None:
    error = ModelProviderError("provider request failed")
    error.audit = ModelInvocationAudit(
        session_id="retryable-provider-failure",
        turn_number=1,
        provider="deepseek",
        model="deepseek-flash",
        outcome="provider",
        latency_ms=5.0,
        retry_count=1,
        provider_retryable=True,
    )

    mapped = map_generation_exception(error)

    assert mapped.retryable is True
    assert mapped.details["provider_retryable"] is True


def test_unknown_provider_retryability_stays_unknown_in_safe_details() -> None:
    error = ModelProviderError("provider request failed")
    error.audit = ModelInvocationAudit(
        session_id="unknown-provider-retryability",
        turn_number=1,
        provider="deepseek",
        model="deepseek-flash",
        outcome="provider",
        latency_ms=5.0,
        retry_count=0,
        provider_retryable=None,
    )

    mapped = map_generation_exception(error)

    assert mapped.retryable is False
    assert mapped.details["provider_retryable"] is None


def test_failed_character_job_preserves_safe_provider_diagnostics(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-flash")
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=2,
        ttl_seconds=2,
    )
    client = TestClient(
        create_app(
            generation_service=build_character_generation_v2_application(
                generation_mode="live",
                model_factory=lambda **_kwargs: ProviderFailureModel(),
            ),
            live_job_registry=registry,
        )
    )
    try:
        accepted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "设计一名辅助角色。", "request_id": "provider_failure_fixture"},
        )
        assert accepted.status_code == 202

        failed = _terminal(client, accepted.json()["job_id"])
        assert failed["status"] == "FAILED"
        error = failed["error"]
        assert error["code"] == "PROVIDER_FAILURE"
        assert error["status_code"] == 502
        assert error["message"] == "模型服务调用失败，请稍后重试。"
        assert error["stage"] == "generation_provider_invocation"
        assert error["retryable"] is False
        expected_details = {
            "provider": "deepseek",
            "model": "deepseek-flash",
            "upstream_status": 400,
            "upstream_error_type": "invalid_request_error",
            "upstream_error_code": "unsupported_tool_schema",
            "upstream_error_param": "tools",
            "provider_request_id": "req-f3-safe",
            "provider_status_code": 400,
            "provider_retryable": None,
            "attempt_count": 1,
            "retry_count": 0,
        }
        assert {key: error["details"][key] for key in expected_details} == expected_details
        assert error["details"]["failure_phase"] == "concept_search"
        assert error["details"]["provider_call_status"] == "YES"
        assert error["details"]["diagnostic_reference"]
        audit = error["audit"]["model_invocations"][0]
        assert audit["provider"] == "deepseek"
        assert audit["model"] == "deepseek-flash"
        assert audit["outcome"] == "provider"
        assert audit["attempts"][0]["attempt_number"] == 1
        assert audit["attempts"][0]["outcome"] == "provider"
        assert audit["usage"] is None
        assert audit["provider_status_code"] == 400
        assert audit["provider_retryable"] is None
        assert audit["upstream_status"] == 400
        assert audit["upstream_error_type"] == "invalid_request_error"
        assert audit["upstream_error_code"] == "unsupported_tool_schema"
        assert audit["upstream_error_param"] == "tools"
        assert audit["provider_request_id"] == "req-f3-safe"
        assert "S1E_PROVIDER_FAILURE_SUPER_SECRET" not in json.dumps(failed)
    finally:
        registry.shutdown()


def test_v2_domain_value_errors_map_without_collapsing_to_internal_error() -> None:
    from character_intelligence.draft_proposal_v1 import CharacterDraftProposalError
    from character_intelligence.finalization_input import (
        FinalizationInputError,
        FinalizationInputFailureReason,
    )
    from character_intelligence.naming_design import NamingDesignError
    from character_intelligence.planner.character_concept_v2 import CharacterConceptV2Error
    from character_intelligence.planner.character_generation_spec import (
        GenerationSpecFreezeError,
        GenerationSpecValidationReason,
    )
    from character_intelligence.planner.decision_metadata import DecisionMetadataError

    concept_error = map_generation_exception(
        CharacterConceptV2Error("SECRET_CONCEPT_TEXT", reason_code="concept_field_invalid", field_path="concepts[0]")
    )
    assert concept_error.code == "CONCEPT_CONTRACT_INVALID"
    assert concept_error.status_code == 422
    assert concept_error.details["reason_code"] == "concept_field_invalid"
    assert concept_error.details["field_path"] == "concepts[0]"
    assert "SECRET_CONCEPT_TEXT" not in concept_error.message

    decision_error = map_generation_exception(DecisionMetadataError("SECRET_DECISION_TEXT"))
    assert decision_error.code == "DECISION_RESOLUTION_INVALID"
    assert decision_error.status_code == 422
    assert "SECRET_DECISION_TEXT" not in decision_error.message

    conflict_error = map_generation_exception(
        GenerationSpecFreezeError(
            GenerationSpecValidationReason.HARD_FORBIDDEN_CONFLICT,
            "SECRET_CONSTRAINT_TEXT",
        )
    )
    assert conflict_error.code == "GENERATION_SPEC_CONFLICT"
    assert conflict_error.status_code == 422
    assert conflict_error.details["reason_code"] == "HARD_FORBIDDEN_CONFLICT"
    assert "SECRET_CONSTRAINT_TEXT" not in conflict_error.message

    freeze_error = map_generation_exception(
        GenerationSpecFreezeError(
            GenerationSpecValidationReason.BLOCKING_GAP,
            "SECRET_GAP_TEXT",
        )
    )
    assert freeze_error.code == "GENERATION_SPEC_FREEZE_FAILED"
    assert freeze_error.status_code == 502
    assert freeze_error.details["reason_code"] == "BLOCKING_GAP"
    assert "SECRET_GAP_TEXT" not in freeze_error.message

    finalization_error = map_generation_exception(
        FinalizationInputError(
            FinalizationInputFailureReason.SPEC_INPUT_MISMATCH,
            "SECRET_FINALIZATION_TEXT",
        )
    )
    assert finalization_error.code == "FINALIZATION_INPUT_INVALID"
    assert finalization_error.status_code == 502
    assert finalization_error.details["reason_code"] == "SPEC_INPUT_MISMATCH"
    assert "SECRET_FINALIZATION_TEXT" not in finalization_error.message

    naming_error = map_generation_exception(
        NamingDesignError(
            "SECRET_NAMING_TEXT",
            reason_code="naming_contract_invalid",
            field_path="character_naming",
            validation_rule_id="NAMING.CONTRACT",
        )
    )
    assert naming_error.code == "MODEL_RESPONSE_INVALID"
    assert naming_error.status_code == 502
    assert naming_error.stage == "planner.naming"
    assert "SECRET_NAMING_TEXT" not in naming_error.message

    proposal_error = map_generation_exception(
        CharacterDraftProposalError("PROPOSAL_FIELD_INVALID", "personality")
    )
    assert proposal_error.code == "CHARACTER_PROPOSAL_CONTRACT_INVALID"
    assert proposal_error.status_code == 502
    assert proposal_error.details["reason_code"] == "PROPOSAL_FIELD_INVALID"
    assert proposal_error.details["field_path"] == "personality"
