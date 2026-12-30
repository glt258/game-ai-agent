from __future__ import annotations

import copy
import json

from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    FakeProvider,
    _concept_v2,
    _mechanics_v2,
    _numeric,
    _poll,
    _service,
)

from persistence import PersistenceUnitOfWork
from web.app import create_app


def test_saved_numeric_v2_repair_distinguishes_null_from_a_missing_target(tmp_path):
    """Use an actual V4 numeric artifact, independent of the current generation pipeline."""
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    concept, mechanics = _concept_v2(), _mechanics_v2()
    proposal = _numeric(concept, mechanics).model_dump(mode="json")
    target = next(iter(proposal["values"]))
    proposal["values"].pop(target)
    run_id = "repair-numeric-v2-null"
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"],
    })
    source = service.response_artifact_store.save(
        run_id=run_id, stage="numeric_constellations",
        response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2, structured_output=proposal,
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        runs = unit.combat_skillkit_generation_runs
        run = runs.create(
            run_id, character_id=CHARACTER_ID, brief=BRIEF, scope=["all"],
            source_fingerprint=prepared["source_fingerprint"],
            character_context=prepared["character_context"], base_kit=prepared["current_kit"],
            provider="offline", model="fixture", pipeline_version=4,
        )
        runs.update(
            run_id, expected_revision=run.revision, status="FAILED",
            current_stage="numeric_constellations",
            stage_status={
                **run.stage_status, "core_concept": "SUCCEEDED", "skill_mechanics": "SUCCEEDED",
                "numeric_constellations": "FAILED",
            },
            core_proposal=concept.model_dump(mode="json"), skill_proposal=mechanics.model_dump(mode="json"),
            error={"details": {"diagnostic_artifact_id": source.artifact_id}},
        )
    workspace = service.get_stage_c_repair_workspace(run_id)
    candidate = copy.deepcopy(workspace["working_proposal"])
    candidate["values"][target] = None
    saved = service.save_stage_c_repair_workspace(run_id, {
        "expected_run_revision": workspace["run_revision"],
        "expected_repair_revision": workspace["repair_revision"],
        "source_digest": workspace["source_digest"],
        "base_digest": workspace["base_digest"],
        "working_proposal": candidate,
    })
    path = f"values.{target}"
    assert saved["diff"] == [{"field_path": path, "after": None}]
    assert saved["validation"]["status"] == "FAILED"
    reopened = service.get_stage_c_repair_workspace(run_id)
    assert reopened["diff"] == saved["diff"]
    assert reopened["change_history"][-1]["changed_paths"] == [path]
    assert target not in reopened["base_proposal"]["values"]
    assert provider.requests == []


def _incomplete_numeric_generation(tmp_path):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    complete_numeric = _numeric(concept, mechanics).model_dump(mode="python")
    missing_value_id = next(iter(complete_numeric["values"]))
    missing_value = complete_numeric["values"].pop(missing_value_id)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(complete_numeric, ensure_ascii=False, default=str), "stop"),
        (json.dumps(complete_numeric, ensure_ascii=False, default=str), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    return service, provider, concept, mechanics, missing_value_id, missing_value


def test_integrated_calibration_cannot_be_edited_as_legacy_numeric_ir(tmp_path):
    service, provider, concept, mechanics, _, _ = _incomplete_numeric_generation(tmp_path)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        accepted = client.post(
            "/api/combat-designer/ai/generation-runs",
            json={"character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"]},
        )
        assert accepted.status_code == 202
        failed = _poll(client, accepted.json()["run_id"])
        run_id = failed["run_id"]
        assert failed["pipeline_version"] == 5
        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "numeric_constellations"
        assert failed["core_proposal"] == concept.model_dump(mode="json")
        assert failed["skill_proposal"] == mechanics.model_dump(mode="json")
        assert failed["numeric_proposal"] is None
        calls = len(provider.requests)
        rejected = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair")
        assert rejected.status_code == 409
        error = rejected.json()["error"]
        assert error["code"] == "COMBAT_SKILLKIT_REPAIR_SOURCE_UNAVAILABLE"
        assert error["details"]["reason_code"] == "NUMERIC_REPAIR_SOURCE_ARTIFACT_INVALID"
        assert _poll(client, run_id)["revision"] == failed["revision"]
        assert len(provider.requests) == calls


def test_missing_stage_c_value_can_be_filled_and_compiled_offline(tmp_path) -> None:
    """V4 failures use Numeric IR V2. New full requests use the integrated V5 contract."""
    service, provider, concept, mechanics, missing_value_id, missing_value = _incomplete_numeric_generation(tmp_path)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"],
    })
    run_id = "historical-v4-stage-c-repair"
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_generation_runs.create(
            run_id, character_id=CHARACTER_ID, source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF, character_context=prepared["character_context"],
            provider="deepseek", model="deepseek-flash", scope=["all"],
            base_kit=prepared["current_kit"], pipeline_version=4,
        )
    service._run_staged_generation(run_id, service._provider_configuration(), start_stage="core_concept")
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        failed = _poll(client, run_id)
        assert failed["pipeline_version"] == 4
        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "numeric_constellations"
        assert failed["core_proposal"] == concept.model_dump(mode="json")
        assert failed["skill_proposal"] == mechanics.model_dump(mode="json")
        assert failed["numeric_proposal"] is None
        assert len(provider.requests) == 4
        assert provider.requests[-1]["response_contract"].name == COMBAT_SKILLKIT_NUMERIC_IR_V2

        workspace_response = client.get(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair"
        )
        assert workspace_response.status_code == 200, workspace_response.text
        workspace = workspace_response.json()
        assert workspace["validation"]["status"] == "FAILED"
        assert f"values.{missing_value_id}" in {
            item["field_path"] for item in workspace["validation"]["field_errors"]
        }
        assert missing_value_id in {item["key"] for item in workspace["targets"]}
        source_artifact_id = workspace["source_artifact_id"]
        source_before = service.response_artifact_store.load(source_artifact_id, expected_run_id=run_id)
        source_snapshot = copy.deepcopy(source_before)
        with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
            before_record = unit.combat_skillkit_generation_runs.get(run_id)
        base_kit_before = copy.deepcopy(before_record.base_kit)

        repaired = copy.deepcopy(workspace["working_proposal"])
        repaired["values"][missing_value_id] = str(missing_value)
        save_response = client.put(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair",
            json={
                "expected_run_revision": workspace["run_revision"],
                "expected_repair_revision": workspace["repair_revision"],
                "source_digest": workspace["source_digest"],
                "base_digest": workspace["base_digest"],
                "working_proposal": repaired,
            },
        )
        assert save_response.status_code == 200, save_response.text
        workspace = save_response.json()
        assert workspace["status"] == "DRAFT"
        assert workspace["working_artifact_id"] != source_artifact_id
        assert workspace["validation"]["status"] == "STRUCTURE_VALIDATED"
        assert workspace["diff"]

        validation_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair/validate",
            json={
                "run_revision": workspace["run_revision"],
                "repair_revision": workspace["repair_revision"],
                "working_digest": workspace["working_digest"],
            },
        )
        assert validation_response.status_code == 200, validation_response.text

        rejected_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair/apply",
            json={
                "confirmed": False,
                "expected_run_revision": workspace["run_revision"],
                "expected_repair_revision": workspace["repair_revision"],
                "working_digest": workspace["working_digest"],
            },
        )
        assert rejected_apply.status_code == 422
        assert client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["numeric_proposal"] is None

        apply_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-c-repair/apply",
            json={
                "confirmed": True,
                "expected_run_revision": workspace["run_revision"],
                "expected_repair_revision": workspace["repair_revision"],
                "working_digest": workspace["working_digest"],
            },
        )
        assert apply_response.status_code in {200, 202}, apply_response.text
        completed = _poll(client, run_id)

    assert completed["stage_status"]["numeric_constellations"] == "SUCCEEDED"
    assert completed["numeric_proposal"]["values"][missing_value_id] == str(missing_value)
    assert any(
        audit.get("outcome") == "OFFLINE_REPAIR_APPLIED"
        and audit.get("provider_call_status") == "NOT_CALLED"
        for audit in completed["audits"]
    )
    assert len(provider.requests) == 4
    assert service.response_artifact_store.load(source_artifact_id, expected_run_id=run_id) == source_snapshot
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        after_record = unit.combat_skillkit_generation_runs.get(run_id)
    assert after_record.base_kit == base_kit_before
    assert after_record.core_proposal == concept.model_dump(mode="json")
    assert after_record.skill_proposal == mechanics.model_dump(mode="json")

