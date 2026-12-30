from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agents.errors import AgentExecutionError
from web.app import create_app
from web.errors import WebApplicationError
from web.schemas.validation import CharacterValidationRequestDTO
from web.services.character_generation_v2_production import (
    build_character_generation_v2_application,
)
from web.services.character_validation import CharacterValidationApplication

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "web"
CANON_FIXTURES = Path(__file__).resolve().parents[1] / "evals" / "fixtures"


def _contract() -> dict:
    return json.loads((FIXTURES / "character_contract_v0_1.json").read_text(encoding="utf-8"))


def _canon_case(name: str) -> dict:
    return json.loads((CANON_FIXTURES / f"canon_checker_{name}.json").read_text(encoding="utf-8"))


def test_health_returns_stable_readiness_shape():
    client = TestClient(create_app())

    response = client.get("/api/system/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "game-ai-agent-web",
        "api_version": "v0.1",
        "character_generation_available": True,
    }


def test_readiness_reports_instance_identity_and_reads_database_without_writing(tmp_path: Path):
    import hashlib

    from persistence import CURRENT_SCHEMA_VERSION
    from runtime_paths import fingerprint_path

    app = create_app()
    database_path = app.state.database_path
    before = hashlib.sha256(database_path.read_bytes()).hexdigest()
    sidecars_before = sorted(database_path.parent.glob(f"{database_path.name}-*"))

    response = TestClient(app).get("/api/system/readiness")

    after = hashlib.sha256(database_path.read_bytes()).hexdigest()
    sidecars_after = sorted(database_path.parent.glob(f"{database_path.name}-*"))
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "ready": True,
        "service_instance_id": app.state.studio_instance_id,
        "project_fingerprint": app.state.studio_project_fingerprint,
        "database_fingerprint": fingerprint_path(Path(app.state.database_opened_path)),
        "database_configured_path": app.state.database_configured_path,
        "database_opened_path": app.state.database_opened_path,
        "database_file_identity": app.state.database_file_identity,
        "database_schema_version": CURRENT_SCHEMA_VERSION,
        "database_readable": True,
        "database_source_mode": app.state.database_source_mode,
        "diagnostic_id": None,
    }
    assert after == before
    assert sidecars_after == sidecars_before


def test_readiness_keeps_a_configured_database_source_mode(tmp_path: Path, monkeypatch) -> None:
    from web.app import create_app

    monkeypatch.delenv("GAME_AI_AGENT_DB_PATH", raising=False)
    monkeypatch.setenv("GAME_AI_AGENT_DB_SOURCE_MODE", "scheduled_snapshot")

    app = create_app(database_path=tmp_path / "studio.db")

    assert app.state.database_source_mode == "scheduled_snapshot"
    assert app.state.database_configured_path == str((tmp_path / "studio.db").absolute())
    response = TestClient(app).get("/api/system/readiness")

    assert response.status_code == 200
    assert response.json()["database_source_mode"] == "scheduled_snapshot"


def test_launcher_records_database_source_mode_for_child_processes(
    tmp_path: Path, monkeypatch
) -> None:
    from game_ai_agent.studio import StudioConfig, build_child_environment

    monkeypatch.delenv("GAME_AI_AGENT_DB_SOURCE_MODE", raising=False)
    monkeypatch.setenv("GAME_AI_AGENT_DB_PATH", "")
    environment = build_child_environment(
        StudioConfig(repository_root=tmp_path, db_path=tmp_path / "studio.db")
    )
    assert environment["GAME_AI_AGENT_DB_SOURCE_MODE"] == "explicit"

    monkeypatch.setenv("GAME_AI_AGENT_DB_SOURCE_MODE", "scheduled_snapshot")
    environment = build_child_environment(
        StudioConfig(repository_root=tmp_path, db_path=tmp_path / "studio.db")
    )
    assert environment["GAME_AI_AGENT_DB_SOURCE_MODE"] == "scheduled_snapshot"


def test_readiness_returns_diagnostic_when_database_is_missing(tmp_path: Path):
    app = create_app()
    missing_database = tmp_path / "does-not-exist.db"
    app.state.database_path = missing_database

    response = TestClient(app).get("/api/system/readiness")

    assert response.status_code == 503
    assert response.json()["ready"] is False
    assert response.json()["database_readable"] is False
    assert response.json()["diagnostic_id"]
    assert not missing_database.exists()
    assert response.json()["database_opened_path"] is None
    assert response.json()["database_file_identity"] is None


def test_readiness_rejects_a_database_file_replaced_after_app_startup(tmp_path: Path):
    app = create_app(database_path=tmp_path / "studio.sqlite3")
    app.state.database_file_identity = "wrong-volume:wrong-file"

    response = TestClient(app).get("/api/system/readiness")

    assert response.status_code == 503
    assert response.json()["ready"] is False
    assert response.json()["database_readable"] is False
    assert response.json()["database_file_identity"] is None


def test_production_app_refuses_a_missing_explicit_database(tmp_path: Path, monkeypatch):
    from web.app import create_production_app

    monkeypatch.delenv("GAME_AI_AGENT_DB_PATH", raising=False)
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)
    missing_database = tmp_path / "missing.sqlite3"

    with pytest.raises(RuntimeError, match="startup did not create or select another database"):
        create_production_app(missing_database)

    assert not missing_database.exists()


def test_generation_uses_real_offline_character_runtime_and_maps_studio_data():
    client = TestClient(create_app())

    response = client.post(
        "/api/characters/generate",
        json={
            "brief": "设计一个新的都市辅助角色。",
            "request_id": "web_test_001",
        },
    )

    assert response.status_code == 200
    body = response.json()
    contract = _contract()["generate_success"]
    assert body["schema_version"] == contract["schema_version"]
    assert body["status"] == contract["status"]
    assert set(contract["required_top_level_fields"]) <= body.keys()
    assert body["draft"]["draft_id"] == "draft_web_test_001"
    assert body["draft"]["status"] == "draft"
    assert body["plan"] is not None
    assert body["combat"]["combat_role_profile"]["primary_role"] == "support"
    assert isinstance(body["canon_basis"], list)
    assert set(contract["validator_ids"]) <= {item["name"] for item in body["validators"]}
    assert [step["id"] for step in body["pipeline"]] == contract["pipeline_ids"]
    assert all(step["status"] not in {"pending", "running"} for step in body["pipeline"])
    assert body["raw_data"]["draft"]["draft_id"] == body["draft"]["draft_id"]


def test_utf8_simplified_chinese_browser_payload_completes_generation():
    brief = (
        "设计一名临洲市公共安全联席体系所属的新角色。\n\n"
        "要求：\n"
        "- 女性\n"
        "- 25 岁左右\n"
        "- 性格冷静但并不冷漠\n"
        "- 战斗偏向辅助控制\n"
        "- 不允许新增组织\n"
        "- 与现有世界观保持一致"
    )
    client = TestClient(create_app())

    response = client.post(
        "/api/characters/generate",
        json={
            "brief": brief,
            "hard_constraints": [],
            "soft_preferences": [],
            "forbidden_elements": [],
            "desired_connections": [],
            "request_id": None,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["request"]["brief"] == brief
    assert body["draft"]["legal_age_status"] == "unknown"
    assert not {"age", "age_range", "age_band"} & body["draft"].keys()
    assert body["draft"]["gender"] == "女性"
    assert body["draft"]["faction_id"] == "faction_005"
    assert body["draft"]["combat_role_profile"]["primary_role"] == "support"


def test_utf8_chinese_punctuation_and_mixed_ascii_are_preserved_end_to_end():
    briefs = (
        "请设计一名负责‘现场协同’的辅助角色，代号 Alpha-7。",
        "设计一个新的都市辅助角色。English/ASCII mixed，保留括号（A-1）与破折号——。",
    )
    client = TestClient(create_app())

    for brief in briefs:
        response = client.post(
            "/api/characters/generate",
            json={
                "brief": brief,
                "hard_constraints": [],
                "soft_preferences": [],
                "forbidden_elements": [],
                "desired_connections": [],
                "request_id": None,
            },
        )

        assert response.status_code == 200
        body = response.json()
        assert body["request"]["brief"] == brief
        assert body["plan"]["parsed_intent"]["raw_request"] == brief
        assert body["draft"]["draft_id"].startswith("draft_web_request_")


def test_invalid_request_uses_safe_error_envelope():
    client = TestClient(create_app())

    response = client.post("/api/characters/generate", json={"brief": "   "})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert response.json()["error"]["status_code"] == 422
    assert "brief" in response.text
    assert "Traceback" not in response.text


class _ExplodingModel:
    def generate(self, _prompt):
        raise AgentExecutionError(
            "secret-value workspace/private.env Authorization: Bearer token"
        )


def test_runtime_failure_is_sanitized_without_raw_exception_text():
    service = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _ExplodingModel()
    )
    client = TestClient(create_app(service))

    response = client.post("/api/characters/generate", json={"brief": "任意角色"})

    assert response.status_code == 502
    text = response.text
    assert response.json()["error"]["code"] == "GENERATION_NOT_COMPLETED"
    details = response.json()["error"]["details"]
    assert details["reason_code"] == "generation_execution_failed"
    assert details["model_invocation_count"] == 0
    assert details["failure_phase"] == "concept_search"
    assert details["diagnostic_reason_code"] == "generation_execution_failed"
    assert details["provider_call_status"] == "UNKNOWN"
    assert isinstance(details["diagnostic_reference"], str)
    assert "secret-value" not in text
    assert "workspace/private.env" not in text
    assert "Authorization" not in text
    assert "Traceback" not in text


def test_generation_failure_contract_fixture_is_stable():
    contract = _contract()["generate_failure"]
    service = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _ExplodingModel()
    )
    response = TestClient(create_app(service)).post(
        "/api/characters/generate",
        json={"brief": "任意角色"},
    )

    assert response.status_code == contract["http_status"]
    assert set(contract["error_fields"]) <= response.json()["error"].keys()


def test_unhandled_combat_generation_error_returns_safe_diagnostic(caplog, tmp_path):
    secret_marker = "DO_NOT_LOG_SECRET_BRIEF_OR_EXCEPTION"

    class ExplodingCombatDesigner:
        def generate_with_ai(self, _payload):
            raise RuntimeError(secret_marker)

        def recover_after_restart(self) -> int:
            return 0

        def shutdown(self) -> None:
            return None

    client = TestClient(
        create_app(
            database_path=tmp_path / "studio.db",
            combat_designer_service=ExplodingCombatDesigner(),
        ),
        raise_server_exceptions=False,
    )

    with caplog.at_level(logging.ERROR, logger="web.app"):
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={
                "character_id": "char_office_006",
                "brief": secret_marker,
                "scope": ["all"],
            },
        )

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "INTERNAL_ERROR"
    assert error["stage"] == "web"
    assert error["details"]["exception_type"] == "RuntimeError"
    assert error["details"]["provider_call_status"] == "UNKNOWN"
    assert error["details"]["attempt_count"] is None
    assert error["details"]["retry_count"] is None
    assert isinstance(error["details"]["diagnostic_reference"], str)
    assert "generate_with_ai" in caplog.text
    assert "RuntimeError" in caplog.text
    assert secret_marker not in caplog.text
    assert secret_marker not in response.text


def test_unserializable_web_error_falls_back_to_safe_internal_diagnostic(caplog, tmp_path):
    class InvalidErrorEnvelopeCombatDesigner:
        def generate_with_ai(self, _payload):
            raise WebApplicationError(
                "COMBAT_TEST_ERROR",
                "测试错误",
                status_code=502,
                stage="ai_response",
                retryable=False,
                details={"invalid": object()},
            )

        def recover_after_restart(self) -> int:
            return 0

        def shutdown(self) -> None:
            return None

    client = TestClient(
        create_app(
            database_path=tmp_path / "studio.db",
            combat_designer_service=InvalidErrorEnvelopeCombatDesigner(),
        ),
        raise_server_exceptions=False,
    )

    with caplog.at_level(logging.ERROR, logger="web.app"):
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={
                "character_id": "char_office_006",
                "brief": "没有敏感数据的测试需求。",
                "scope": ["all"],
            },
        )

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "INTERNAL_ERROR"
    assert error["details"]["reason_code"] == "ERROR_ENVELOPE_SERIALIZATION_FAILED"
    assert isinstance(error["details"]["diagnostic_reference"], str)
    assert "web_error_envelope_failed" in caplog.text
    assert "PydanticSerializationError" in caplog.text


def test_generation_uses_v2_repair_stage_and_preserves_user_name_and_gender():
    response = TestClient(create_app()).post(
        "/api/characters/generate",
        json={
            "brief": "Create a female support character named Alice.",
            "request_id": "web_v2_name_gender_001",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["draft"]["name"] == "Alice"
    assert body["draft"]["gender"] == "女性"
    assert body["repair"]["repair_performed"] is False
    assert body["repair"]["final_status"] == "pass"
    assert [step["id"] for step in body["pipeline"]] == [
        "concept_search",
        "concept_selector",
        "planner",
        "naming",
        "spec_freeze",
        "generation",
        "evaluation",
        "canon",
        "repair",
        "final",
    ]


def test_validate_pass_contract_fixture_reuses_deterministic_checker_and_evaluator():
    case = _canon_case("good")
    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json={"request": case["request"], "draft": case["draft"]},
    )

    contract = _contract()["validate"]
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == contract["schema_version"]
    assert body["status"] in contract["status_values"]
    assert set(contract["required_top_level_fields"]) <= body.keys()
    assert [step["id"] for step in body["pipeline"]] == contract["pipeline_ids"]
    assert body["status"] == "passed"
    assert {item["name"] for item in body["validators"]} >= {
        "evaluation_runner",
        "canon_checker",
    }
    assert not any(field in body for field in contract["generation_only_fields"])


def _affiliation_validation_payload(
    *, draft_faction_id: str | None, correct_basis: bool = False
) -> dict:
    case = _canon_case("good")
    case["request"] = {
        "brief": "设计一个必须属于临洲市公共安全联席体系的女性辅助角色。",
        "hard_constraints": [],
        "soft_preferences": [],
        "forbidden_elements": [],
        "desired_connections": [],
        "request_id": "affiliation_web_test",
    }
    case["draft"]["faction_id"] = draft_faction_id
    if correct_basis:
        for entry in case["draft"]["canon_basis"]:
            if entry["source_id"] == "faction_002":
                entry["source_id"] = "faction_005"
        case["draft"]["occupation"] = "公共安全协作员"
        case["draft"]["social_role"] = "参与公共安全联席事项的现场协作员"
    return {"request": case["request"], "draft": case["draft"]}


@pytest.mark.parametrize(
    ("draft_faction_id", "correct_basis", "expected_canon_status"),
    [(None, False, "passed"), ("faction_002", False, "passed"), ("faction_005", True, "passed")],
)
def test_validate_explicit_affiliation_is_checked_separately_from_canon(
    draft_faction_id, correct_basis, expected_canon_status
):
    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json=_affiliation_validation_payload(
            draft_faction_id=draft_faction_id,
            correct_basis=correct_basis,
        ),
    )

    assert response.status_code == 200
    body = response.json()
    alignment = [item for item in body["validators"] if item["name"] == "request_alignment"]
    assert body["canon"]["status"] == expected_canon_status
    if draft_faction_id == "faction_005":
        assert body["status"] == "passed"
        assert alignment == []
    else:
        assert body["status"] == "failed"
        assert alignment == [
            {
                "name": "request_alignment",
                "status": "failed",
                "code": "AFFILIATION_CONSTRAINT_UNSATISFIED",
                "severity": "ERROR",
                "blocking": True,
                "field_path": "faction_id",
                "message": "Generated draft does not satisfy the requested affiliation.",
                "evidence_ids": [],
            }
        ]


def test_validate_rejects_campus_identity_even_when_affiliation_id_matches():
    payload = _affiliation_validation_payload(
        draft_faction_id="faction_005",
        correct_basis=True,
    )
    payload["draft"].update(
        {
            "occupation": "临洲大学学生助理",
            "social_role": "校园活动与社区安全志愿协调者",
            "background": "她在校园与社区活动中逐渐形成了谨慎处理复杂关系的习惯。",
        }
    )

    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["canon"]["status"] == "passed"
    assert body["status"] == "failed"
    assert any(
        item["name"] == "identity_coherence"
        and item["code"] == "IDENTITY_AFFILIATION_INCONSISTENT"
        and item["field_path"] == "occupation"
        and item["blocking"] is True
        for item in body["validators"]
    )


def test_validate_fail_contract_returns_validation_status_not_http_500():
    case = _canon_case("bad")
    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json={"request": case["request"], "draft": case["draft"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert body["canon"]["status"] == "failed"
    assert any(
        item["name"] == "canon_checker" and item["status"] == "failed"
        for item in body["validators"]
    )


def test_validate_does_not_call_generation_provider_or_repair():
    service = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _ExplodingModel()
    )
    case = _canon_case("good")

    response = TestClient(create_app(service)).post(
        "/api/characters/validate",
        json={"request": case["request"], "draft": case["draft"]},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "passed"


def test_validate_malformed_request_uses_safe_error_envelope():
    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json={"request": {"brief": "编辑角色"}},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert "Traceback" not in response.text


def test_validate_domain_contract_failure_is_not_a_runtime_error():
    case = _canon_case("good")
    case["draft"]["status"] = "published"
    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json={"request": case["request"], "draft": case["draft"]},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "DRAFT_CONTRACT_INVALID"
    assert "published" not in response.text


class _ExplodingChecker:
    def check(self, *_args, **_kwargs):
        raise RuntimeError("secret workspace/private.env Authorization: Bearer token")


def test_validate_runtime_failure_is_sanitized():
    case = _canon_case("good")
    service = CharacterValidationApplication(checker=_ExplodingChecker())
    payload = CharacterValidationRequestDTO(request=case["request"], draft=case["draft"])

    response = TestClient(create_app(validation_service=service)).post(
        "/api/characters/validate",
        json=payload.model_dump(mode="json"),
    )

    assert response.status_code == 500
    assert response.json()["error"]["status_code"] == 500
    text = response.text
    assert response.json()["error"]["code"] == "VALIDATION_RUNTIME_ERROR"
    assert "secret" not in text
    assert "workspace/private.env" not in text
    assert "Authorization" not in text
    assert "Traceback" not in text


def test_validate_preserves_user_text_but_does_not_expose_server_diagnostics():
    case = _canon_case("good")
    case["draft"]["background"] = "用户创作文本 fake/path Authorization: abc"
    response = TestClient(create_app()).post(
        "/api/characters/validate",
        json={"request": case["request"], "draft": case["draft"]},
    )

    assert response.status_code == 200
    assert response.json()["status"] in {"passed", "failed"}
    assert "Traceback" not in response.text


def test_openapi_freezes_web_routes_and_public_error_models():
    schema = create_app().openapi()

    assert sorted(schema["paths"]) == [
        "/api/art-assets",
        "/api/art-assets/characters",
        "/api/art-assets/versions/{version_id}",
        "/api/art-assets/versions/{version_id}/image",
        "/api/art-assets/versions/{version_id}/notes",
        "/api/art-assets/versions/{version_id}/review",
        "/api/art-assets/{asset_id}/versions",
        "/api/calculator/compare",
        "/api/calculator/options",
        "/api/canon/entities",
        "/api/canon/entities/{entity_id}",
        "/api/characters/generate",
        "/api/characters/generate/jobs",
        "/api/characters/generate/jobs/{job_id}",
        "/api/characters/generate/jobs/{job_id}/cancel",
        "/api/characters/generate/jobs/{job_id}/confirm-fallback",
        "/api/characters/generate/jobs/{job_id}/dismiss-fallback",
        "/api/characters/generate/jobs/{job_id}/resume",
        "/api/characters/proposals",
        "/api/characters/proposals/validate",
        "/api/characters/proposals/{proposal_id}",
        "/api/characters/proposals/{proposal_id}/create-canon",
        "/api/characters/proposals/{proposal_id}/edit-suggestions/jobs",
        "/api/characters/proposals/{proposal_id}/reject",
        "/api/characters/proposals/{proposal_id}/update-canon",
        "/api/characters/proposals/{proposal_id}/validate",
        "/api/characters/validate",
        "/api/combat-designer/ai/generate",
        "/api/combat-designer/ai/generation-runs",
        "/api/combat-designer/ai/generation-runs/history",
        "/api/combat-designer/ai/generation-runs/latest",
        "/api/combat-designer/ai/generation-runs/{run_id}",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/apply-candidate",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/candidate-impact",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/finalize",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{attempt_id}/apply",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{attempt_id}/items/{target_id}",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/numeric-proposals/{attempt_id}/decisions/{decision_id}",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/numeric-proposals/{attempt_id}/validate",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/constellations/resolve",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/constellations/review",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/constellations/{target_id}",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/reject",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/typed-review",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/propose-mechanic-recovery",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/propose-name",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/propose-numeric",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/propose-skill",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/recover",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/review-repair",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/review-repair/{repair_id}/apply",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/review-repair/{repair_id}/discard",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/review-repair/{repair_id}/step",
        "/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/upgrade-c3",
        "/api/combat-designer/ai/generation-runs/{run_id}/cancel",
        "/api/combat-designer/ai/generation-runs/{run_id}/design-first-aesthetic-proposals",
        "/api/combat-designer/ai/generation-runs/{run_id}/design-first-review",
        "/api/combat-designer/ai/generation-runs/{run_id}/design-first-revise",
        "/api/combat-designer/ai/generation-runs/{run_id}/diagnostic-artifact",
        "/api/combat-designer/ai/generation-runs/{run_id}/recover-authoring-name-attempts",
        "/api/combat-designer/ai/generation-runs/{run_id}/replay-stage",
        "/api/combat-designer/ai/generation-runs/{run_id}/replay-stage-c",
        "/api/combat-designer/ai/generation-runs/{run_id}/resume",
        "/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair",
        "/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair/apply",
        "/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair/validate",
        "/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair",
        "/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair/apply",
        "/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair/validate",
        "/api/combat-designer/ai/generation-runs/{run_id}/transport-budget/extend",
        "/api/combat-designer/authoring-drafts",
        "/api/combat-designer/authoring-drafts/{draft_id}",
        "/api/combat-designer/authoring-drafts/{draft_id}/compile",
        "/api/combat-designer/authoring-drafts/{draft_id}/copy",
        "/api/combat-designer/authoring-drafts/{draft_id}/finalize",
        "/api/combat-designer/authoring-drafts/{draft_id}/name",
        "/api/combat-designer/authoring-drafts/{draft_id}/publish-creative-design",
        "/api/combat-designer/characters",
        "/api/combat-designer/characters/{character_id}",
        "/api/combat-designer/design-guide",
        "/api/combat-designer/drafts",
        "/api/combat-designer/drafts/{draft_id}",
        "/api/combat-designer/drafts/{draft_id}/review",
        "/api/combat-designer/drafts/{draft_id}/writeback",
        "/api/combat-designer/drafts/{draft_id}/writeback-preview",
        "/api/combat-designer/evaluate",
        "/api/combat-designer/provider-budget",
        "/api/combat-designer/simulate",
        "/api/dev/live-acceptance/runs",
        "/api/dev/live-acceptance/runs/{acceptance_run_id}",
        "/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
        "/api/pdf-export",
        "/api/pdf-export/characters/{character_id}/sources",
        "/api/reference-characters",
        "/api/reference-characters/{reference_id}",
        "/api/saved-characters",
        "/api/saved-characters/{character_id}",
        "/api/settings/llm",
        "/api/settings/llm/cooldown/reset",
        "/api/settings/llm/test",
        "/api/story-drafts",
        "/api/story-drafts/{draft_id}",
        "/api/story-drafts/{draft_id}/versions",
        "/api/story-drafts/{draft_id}/versions/{revision}",
        "/api/system/health",
        "/api/system/readiness",
    ]
    assert not any(
        "/skill-" in path or "character-kit/evaluate" in path
        for path in schema["paths"]
    )
    models = schema["components"]["schemas"]
    assert {
        "CharacterValidationRequestDTO",
        "CharacterValidationResponseDTO",
        "CharacterDraftProposalRecordDTO",
        "CharacterDraftProposalListResponseDTO",
        "CharacterDraftProposalSaveRequestDTO",
        "CharacterDraftProposalUpdateRequestDTO",
        "LiveJobAcceptedDTO",
        "LiveJobStatusDTO",
        "CanonEntityDetailDTO",
        "CanonEntityListDTO",
        "ErrorResponseDTO",
        "ReadinessResponseDTO",
        "ReferenceCharacterDetailDTO",
        "ReferenceCharacterListDTO",
    } <= models.keys()
