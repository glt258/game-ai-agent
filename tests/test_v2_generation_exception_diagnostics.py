from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from agents.reliability import generation_phase
from character_intelligence.naming_design import NamingDesignError, validate_character_naming_design
from character_intelligence.planner.character_planner_v2 import CharacterPlannerV1Error
from web.app import create_app
from web.errors import map_generation_exception
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    PreparedCharacterGenerationJob,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry


class _PlannerCrash(RuntimeError):
    pass


class _StageCrash(RuntimeError):
    pass


def test_naming_object_field_diagnostics_expose_only_bounded_safe_key_names(caplog):
    """JSON field names may themselves contain private text; never log those verbatim."""
    proposal = {
        "notes": "private-generated-content",
        "unexpected_field": "private-generated-content",
        "api_key_private_value": "private-generated-content",
        "private brief with spaces": "private-generated-content",
    }
    try:
        try:
            validate_character_naming_design(
                proposal, user_texts=(), canon_names=(), reference_names=()
            )
        except NamingDesignError as cause:
            raise CharacterPlannerV1Error(
                "Naming object failed",
                reason_code=cause.reason_code,
                field_path=cause.field_path,
                validation_stage="naming",
                validation_rule_id=cause.validation_rule_id,
            ) from cause
    except CharacterPlannerV1Error as error:
        mapped = map_generation_exception(error)

    assert mapped.code == "MODEL_RESPONSE_INVALID"
    assert mapped.status_code == 502
    assert mapped.stage == "planner.naming"
    assert mapped.details["missing_fields"] == [
        "candidates", "rejected_candidates", "selected_candidate_id", "selection_reasons"
    ]
    assert sorted(mapped.details["extra_fields"]) == [
        "<redacted>", "<redacted>", "notes", "unexpected_field"
    ]
    assert mapped.failure_diagnostic.to_dict()["extra_fields"] == mapped.details["extra_fields"]
    visible = json.dumps(mapped.details) + caplog.text
    for sensitive in (
        "private-generated-content", "api_key_private_value", "private brief with spaces"
    ):
        assert sensitive not in visible


class _ForbiddenPatternOutputModel(OfflineCharacterGenerationV2Model):
    def _draft_output(self, prompt):
        output = dict(super()._draft_output(prompt))
        if prompt.response_format == "character_draft":
            output["background"] = "她是秘密政府机构的特工。"
        return output


def _wait_for_terminal(client: TestClient, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("character generation job did not settle")


def _install_fake_job_preparation(generation) -> None:
    def prepare(payload):
        from web.mappers.character_generation import to_character_generation_response

        def work():
            with generation_phase("response_mapping"):
                result = generation.generate(payload)
                return to_character_generation_response(payload, result)

        return PreparedCharacterGenerationJob(
            provider="fake-provider",
            model="fake-model",
            work=work,
        )

    generation.prepare_live_job = prepare


def _inject_stage_failure(generation, stage: str) -> None:
    def fail() -> None:
        raise _StageCrash("synthetic private failure text")

    if stage == "planner":
        original_generate = generation.v2_workflow._model.generate

        def fail_during_planner(prompt):
            if prompt.response_format == "character_planner_proposal":
                fail()
            return original_generate(prompt)

        generation.v2_workflow._model.generate = fail_during_planner
    elif stage == "generator":
        generation.v2_workflow._generator.generate = lambda _finalization_input: fail()
    elif stage == "repair":
        generation.repair_agent.repair = lambda _request: fail()
    elif stage == "evaluation":
        generation.evaluation_runner.run = lambda *_args, **_kwargs: fail()
    else:
        raise AssertionError(f"unsupported synthetic failure stage: {stage}")


def test_unexpected_planner_exception_is_correlated_to_live_job_without_leaking_text(
    tmp_path,
    caplog,
) -> None:
    generation = build_character_generation_v2_application(generation_mode="offline")
    original_generate = generation.v2_workflow._model.generate

    def fail_during_planner(prompt):
        if prompt.response_format == "character_planner_proposal":
            raise _PlannerCrash("brief=PRIVATE_BRIEF api_key=PRIVATE_KEY")
        return original_generate(prompt)

    generation.v2_workflow._model.generate = fail_during_planner
    _install_fake_job_preparation(generation)
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=2,
        ttl_seconds=2,
    )
    app = create_app(
        generation_service=generation,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )

    try:
        with TestClient(app) as client:
            submitted = client.post(
                "/api/characters/generate/jobs",
                json={"brief": "synthetic test brief"},
            )
            assert submitted.status_code == 202
            job_id = submitted.json()["job_id"]
            failed = _wait_for_terminal(client, job_id)

        assert failed["status"] == "FAILED"
        error = failed["error"]
        assert error["code"] == "INTERNAL_ERROR"
        assert error["status_code"] == 500
        assert error["details"]["failure_phase"] == "planner"
        assert error["details"]["provider_call_status"] == "NO"
        assert (
            error["details"]["exception_type"]
            == "test_v2_generation_exception_diagnostics._PlannerCrash"
        )
        diagnostic_json = caplog.text
        assert '"job_id":"' + job_id + '"' in diagnostic_json
        assert '"exception_type":"test_v2_generation_exception_diagnostics._PlannerCrash"' in diagnostic_json
        assert "PRIVATE_BRIEF" not in diagnostic_json
        assert "PRIVATE_KEY" not in diagnostic_json
        assert "PRIVATE_BRIEF" not in json.dumps(failed)
        assert "PRIVATE_KEY" not in json.dumps(failed)
        log_path = tmp_path / "diagnostics" / "web-errors.jsonl"
        assert log_path.exists()
        records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
        matching = [
            item
            for item in records
            if item.get("diagnostic_reference") == error["details"]["diagnostic_reference"]
        ]
        assert matching
        assert matching[0]["event"] == "v2_generation_failure"
        assert matching[0]["exception_type"] == "test_v2_generation_exception_diagnostics._PlannerCrash"
        assert "PRIVATE_BRIEF" not in json.dumps(matching[0])
        assert "PRIVATE_KEY" not in json.dumps(matching[0])
    finally:
        registry.shutdown()


@pytest.mark.parametrize("stage", ("generator", "repair", "evaluation"))
def test_stage_failure_keeps_its_failure_phase_through_the_job_registry(
    tmp_path,
    stage,
) -> None:
    def model_factory(**_kwargs):
        if stage == "repair":
            return _ForbiddenPatternOutputModel()
        return OfflineCharacterGenerationV2Model()

    generation = build_character_generation_v2_application(
        generation_mode="offline",
        model_factory=model_factory,
    )
    _inject_stage_failure(generation, stage)
    _install_fake_job_preparation(generation)
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=2,
        ttl_seconds=2,
    )
    app = create_app(
        generation_service=generation,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )

    try:
        with TestClient(app) as client:
            submitted = client.post(
                "/api/characters/generate/jobs",
                json={"brief": "synthetic test brief"},
            )
            assert submitted.status_code == 202
            failed = _wait_for_terminal(client, submitted.json()["job_id"])

        assert failed["status"] == "FAILED"
        assert failed["error"]["code"] == "INTERNAL_ERROR"
        assert failed["error"]["status_code"] == 500
        assert failed["error"]["details"]["failure_phase"] == stage
        assert failed["error"]["details"]["provider_call_status"] == "NO"
    finally:
        registry.shutdown()


def test_diagnostic_phase_context_preserves_unknown_provider_call_status() -> None:
    from web.errors import map_generation_exception

    mapped = map_generation_exception(RuntimeError("synthetic"))

    assert mapped.code == "INTERNAL_ERROR"
    assert mapped.failure_diagnostic is not None
    assert mapped.failure_diagnostic.provider_call_status == "UNKNOWN"


def test_successful_v2_job_preserves_http_202_and_terminal_success(tmp_path) -> None:
    generation = build_character_generation_v2_application(generation_mode="offline")
    _install_fake_job_preparation(generation)
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=2,
        ttl_seconds=2,
    )
    app = create_app(
        generation_service=generation,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )

    try:
        with TestClient(app) as client:
            submitted = client.post(
                "/api/characters/generate/jobs",
                json={"brief": "Create a female support character named Alice."},
            )
            assert submitted.status_code == 202
            completed = _wait_for_terminal(client, submitted.json()["job_id"])

        assert completed["status"] == "SUCCEEDED"
        assert completed["error"] is None
        assert completed["result"] is not None
    finally:
        registry.shutdown()


def test_acceptance_persists_failure_diagnostic_after_job_ttl_expiry(tmp_path) -> None:
    generation = build_character_generation_v2_application(generation_mode="offline")
    _inject_stage_failure(generation, "planner")
    _install_fake_job_preparation(generation)
    database_path = tmp_path / "acceptance.sqlite3"
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=2,
        ttl_seconds=0.05,
    )
    app = create_app(
        generation_service=generation,
        live_job_registry=registry,
        live_acceptance_enabled=True,
        database_path=database_path,
    )

    try:
        with TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 50000),
        ) as client:
            acceptance_run_id = client.post(
                "/api/dev/live-acceptance/runs"
            ).json()["acceptance_run_id"]
            submitted = client.post(
                f"/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
                json={
                    "mode": "live",
                    "confirmation": "I_CONFIRM_ONE_LIVE_ROLE_GENERATION",
                    "request": {"brief": "synthetic acceptance brief"},
                },
            )
            assert submitted.status_code == 202
            job_id = submitted.json()["job_id"]

            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                status = client.get(
                    f"/api/dev/live-acceptance/runs/{acceptance_run_id}"
                ).json()
                if status["status"] == "FAILED":
                    break
                time.sleep(0.01)
            assert status["status"] == "FAILED"
            assert status["job_id"] == job_id
            assert status["failure_diagnostic"]["job_id"] == job_id
            assert status["failure_diagnostic"]["acceptance_run_id"] == acceptance_run_id
            assert status["failure_diagnostic"]["failed_phase"] == "planner"
            assert (
                status["failure_diagnostic"]["exception_type"]
                == "test_v2_generation_exception_diagnostics._StageCrash"
            )
            assert status["failure_diagnostic"]["provider_call_status"] == "NO"
            assert status["failure_diagnostic"]["diagnostic_reference"]
            assert status["failure_diagnostic"]["reason_code"] == (
                "unhandled_generation_exception"
            )
            assert status["failure_diagnostic"]["occurred_at"].endswith("+00:00")
            assert "synthetic private failure text" not in json.dumps(status)

            time.sleep(0.08)
            after_expiry = client.get(
                f"/api/dev/live-acceptance/runs/{acceptance_run_id}"
            ).json()
            assert after_expiry["status"] == "FAILED"
            assert after_expiry["diagnostic_state"] == "TRACKED"
            assert after_expiry["failure_diagnostic"]["job_id"] == job_id

    finally:
        registry.shutdown()
