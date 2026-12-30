from __future__ import annotations

import copy
import json

from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    CHARACTER_ID,
    FakeProvider,
    _concept_v2,
    _poll,
    _service,
)

from persistence import PersistenceUnitOfWork
from web.app import create_app


def _failed_stage_b_payload() -> dict:
    payload = _service_mechanics_payload()
    support = payload["skills"]["support"]
    support.update({
        "name": None,
        "description": "",
        "input_type": None,
        "trigger": "",
        "role_in_loop": None,
        "actions": [],
        "modes": [],
    })
    payload["mechanic_program"] = {
        "schema_version": "generic_mechanic_proposal_v1",
        "states": [{
            "state_id": "clip_count",
            "state_type": "counter",
            "capacity_parameter_id": "clip_cap",
        }],
        "parameters": [
            {"parameter_id": "clip_cap", "unit": "count", "purpose": "clip capacity"},
            {"parameter_id": "clip_one", "unit": "count", "purpose": "one clip"},
        ],
        "rules": [{
            "rule_id": "record_clip",
            "event_type": "direct_hit",
            "conditions": [{
                "condition_id": "is_direct_hit",
                "expression": {"operator": "event_type", "expected_event_type": "direct_hit"},
            }],
            "operations": [{
                "operation_id": "gain_clip",
                "operation": "state_increment",
                "state_id": "clip_count",
                "amount_parameter_id": "clip_one",
            }],
        }],
        "capability_gaps": [],
        "represented_feature_ids": [],
        "feature_bindings": [
            {"feature_id": "state_lifecycle", "rule_id": "record_clip", "operation_ids": ["gain_clip"]},
            {"feature_id": "explicit_reaction", "rule_id": "record_clip", "operation_ids": ["gain_clip"]},
        ],
    }
    return payload


def _service_mechanics_payload() -> dict:
    from test_combat_designer_staged_generation import _mechanics_v2

    return _mechanics_v2().model_dump(mode="json")


def test_failed_stage_b_can_be_human_repaired_offline_without_overwriting_source_or_draft(tmp_path) -> None:
    concept = _concept_v2()
    original_stage_b = _failed_stage_b_payload()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(original_stage_b, ensure_ascii=False), "stop"),
        (json.dumps(original_stage_b, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        accepted = client.post(
            "/api/combat-designer/ai/generation-runs",
            json={"character_id": CHARACTER_ID, "brief": "synthetic repair fixture", "scope": ["all"]},
        )
        assert accepted.status_code == 202
        failed = _poll(client, accepted.json()["run_id"])
        run_id = failed["run_id"]
        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "skill_mechanics"
        assert failed["core_proposal"] == concept.model_dump(mode="json")
        assert failed["skill_proposal"] is None
        # Legacy partial Stage B capture creates a readable review draft; the
        # offline repair operation must leave that draft unchanged.
        drafts_before_repair = client.get("/api/combat-designer/drafts").json()

        workspace_response = client.get(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair"
        )
        assert workspace_response.status_code == 200, workspace_response.text
        workspace = workspace_response.json()
        assert workspace["validation"]["status"] == "FAILED"
        assert any("skills.support" in item["field_path"] for item in workspace["validation"]["field_errors"])
        assert any("feature_bindings" in item["field_path"] for item in workspace["validation"]["field_errors"])
        assert len(workspace["validation"]["feature_binding_review"]) == 2
        assert workspace["validation"]["feature_binding_review"][0]["rule_id"] == "record_clip"
        assert workspace["validation"]["feature_binding_review"][0]["operations"][0]["operation"] == "state_increment"
        assert all(item["execution_evidence_status"] == "GAP" for item in workspace["validation"]["feature_binding_review"])
        assert workspace["working_proposal"]["skills"]["basic_attack"] == original_stage_b["skills"]["basic_attack"]

        source_artifact_id = workspace["source_artifact_id"]
        source_before = service.response_artifact_store.load(source_artifact_id, expected_run_id=run_id)
        source_snapshot = copy.deepcopy(source_before)
        repaired = copy.deepcopy(workspace["working_proposal"])
        repaired_support = repaired["skills"]["support"]
        repaired_support.update({
            "name": "接步",
            "description": "经合法支援切入后，为下一位队员建立一次协击机会。",
            "input_type": "support_switch",
            "trigger": "合法支援切换入场",
            "role_in_loop": "support",
            "actions": [{
                "kind": "team_followup",
                "machine_event": "legal_support_switch",
                "trigger_text": "合法支援切入",
                "target": "next_ally",
                "detail": "建立一次可审查的协击机会",
            }],
        })
        bindings = repaired["mechanic_program"]["feature_bindings"]
        bindings[0]["acceptance_expectation_ids"] = ["lifecycle_after_hit"]
        bindings[1]["acceptance_expectation_ids"] = ["reaction_after_hit"]
        save_response = client.put(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair",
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
        assert workspace["diff"]
        changes = {item["field_path"]: item for item in workspace["diff"]}
        assert changes["skills.support.name"]["before"] is None
        assert changes["skills.support.name"]["after"] == repaired_support["name"]
        assert "before" not in changes["skills.support.actions[0]"]
        with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
            saved = unit.combat_skillkit_generation_runs.get(run_id)
        history = saved.error["details"]["stage_b_repair"]["history"]
        assert history == workspace["change_history"]
        assert history[-1]["changed_paths"] == list(changes)
        assert workspace["working_artifact_id"] != source_artifact_id
        assert workspace["validation"]["status"] == "STRUCTURE_VALIDATED"
        assert workspace["validation"]["feature_coverage_status"] == "GAP"
        assert workspace["validation"]["execution_status"] == "NOT_RUN"
        assert workspace["validation"]["support_boundary_check"] == {
            "status": "STRUCTURE_VALIDATED",
            "input_type": "support_switch",
            "legal_support_switch_event_present": True,
            "ordinary_switch_auto_trigger": False,
            "reaction_trigger_used": False,
            "execution_status": "NOT_RUN",
        }
        assert workspace["validation"]["feature_binding_review"][0]["conditions"]
        assert workspace["validation"]["feature_binding_review"][0]["operations"][0]["shared_operation"] is True

        rejected_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair/apply",
            json={
                "confirmed": False,
                "expected_run_revision": workspace["run_revision"],
                "expected_repair_revision": workspace["repair_revision"],
                "working_digest": workspace["working_digest"],
            },
        )
        assert rejected_apply.status_code == 422
        assert _poll(client, run_id)["skill_proposal"] is None

        validation_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair/validate",
            json={
                "run_revision": workspace["run_revision"],
                "repair_revision": workspace["repair_revision"],
                "working_digest": workspace["working_digest"],
            },
        )
        assert validation_response.status_code == 200, validation_response.text
        assert validation_response.json()["validation"]["status"] == "STRUCTURE_VALIDATED"

        applied_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/stage-b-repair/apply",
            json={
                "confirmed": True,
                "expected_run_revision": workspace["run_revision"],
                "expected_repair_revision": workspace["repair_revision"],
                "working_digest": workspace["working_digest"],
            },
        )
        assert applied_response.status_code == 200, applied_response.text
        applied = applied_response.json()
        assert client.get("/api/combat-designer/drafts").json() == drafts_before_repair

    assert applied["status"] == "FAILED"
    assert applied["current_stage"] == "numeric_constellations"
    assert applied["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert applied["stage_status"]["numeric_constellations"] == "NOT_STARTED"
    assert applied["numeric_proposal"] is None
    assert applied["skill_proposal"]["skills"]["support"]["name"] == "接步"
    assert applied["skill_proposal"]["skills"]["basic_attack"] == original_stage_b["skills"]["basic_attack"]
    assert len(provider.requests) == 3
    assert service.response_artifact_store.load(source_artifact_id, expected_run_id=run_id) == source_snapshot

