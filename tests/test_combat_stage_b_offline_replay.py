"""Offline replay of historical V6 responses and bounded repairs."""

import copy
import json

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    FakeProvider,
    _authoring_ir_v1_payload,
    _concept_payload,
    _create_v6_input_draft,
    _integrated_numeric_proposal,
    _legacy_mechanics_as_intent,
    _poll,
    _service,
    _start_v6,
)
from test_combat_dynamic_resource_scaling_v1 import _concept, _stage_b_intent_payload

from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    CombatSkillKitMechanicIntentIRV1,
    CombatSkillKitMechanicIRV2,
    normalize_stage_b_response_v2,
    validate_mechanics_against_concept,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import _extract_stage_b_repairs, _intent_schema_issues


def _save_historical_failure(
    service, *, conflict=False, structured_copy=False, truncated=False, stage_only=False, legacy=False,
):
    """Seed the old error directly so changes to the live parser cannot erase the regression."""

    draft = _create_v6_input_draft(service)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
        "authoring_draft_id": draft.draft_id,
        "authoring_draft_revision": draft.revision,
    })
    run_id = "historical-stage-b-replay"
    intent = _authoring_ir_v1_payload()
    if not legacy:
        intent = _legacy_mechanics_as_intent(intent)
    assert intent["skills"]["basic_attack"]["actions"][0]["kind"] == "damage"
    # The last occurrence is valid. A permissive parser or an already decoded
    # structured copy would silently erase the conflict in the original text.
    first_kind = "private_conflicting_value" if conflict else "damage"
    gain = intent["skills"]["basic_attack"]["actions"][1]
    if not legacy:
        gain.pop("timing_intent")
        gain["trigger_text"] = "终结段命中时"
        intent["skills"]["support"].update(activation_cost_mode="FREE", numeric_fields=["cooldown_seconds"])
    raw = json.dumps(intent, ensure_ascii=False).replace(
        '"kind": "damage"', f'"kind": "{first_kind}", "kind": "damage"', 1
    )
    artifact = service.response_artifact_store.save(
        run_id=run_id,
        stage="skill_mechanics",
        response_contract=intent["schema_version"],
        raw_response=raw,
        structured_output=intent if structured_copy else None,
        truncated=truncated,
        finish_reason="length" if truncated else "stop",
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        runs = unit.combat_skillkit_generation_runs
        run = runs.create(
            run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all", "product_workbench_vnext"] + (["v6_stage_b_only"] if stage_only else []),
            base_kit=prepared["current_kit"],
            pipeline_version=6,
        )
        return runs.update(
            run_id,
            expected_revision=run.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status={**run.stage_status, "core_concept": "SUCCEEDED", "skill_mechanics": "FAILED"},
            core_proposal=_concept_payload(),
            audits=[
                {
                    "stage": stage,
                    "outcome": outcome,
                    "attempt_id": f"{run_id}-{stage}",
                    "attempt_kind": "INITIAL_GENERATION",
                    "attempt_state": "COMPLETED",
                    "provider_call_status": "RESPONSE_RECEIVED",
                }
                for stage, outcome in (("core_concept", "SUCCEEDED"), ("skill_mechanics", "FAILED"))
            ],
            error={
                "code": "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                "stage": "skill_mechanics",
                "reason_code": "JSON_DUPLICATE_KEY",
                "message": "本阶段模型响应无效。",
                "details": {
                    "response_contract": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
                    "reason_code": "JSON_DUPLICATE_KEY",
                    "failure_category": "response_contract",
                    "provider_call_status": "RESPONSE_RECEIVED",
                    "diagnostic_artifact_id": artifact.artifact_id,
                    "diagnostic_artifact_status": "AVAILABLE",
                    "diagnostic_artifact_stage": "skill_mechanics",
                    "diagnostic_artifact_truncated": truncated,
                },
            },
        )


def _linked_inputs():
    concept = _concept()
    resource = concept.resources[0].model_copy(update={"spent_by_slots": ["r"]})
    concept = concept.model_copy(update={"resources": [resource]})
    source = _stage_b_intent_payload(concept, spend_slot="r")
    source["mechanic_program"] = None
    source["skills"]["passive"]["actions"] = []
    mark = {"id": "synthetic_mark", "namespace": "state"}
    source["states"] = [{
        "lifecycle": "timed", "state": mark, "name": "Mark", "owner_scope": "target",
        "purpose": "Qualify the marked target for R.",
    }]
    source["skills"]["e"]["actions"].append({
        "kind": "state_apply", "state": mark, "target": "enemy", "unit": None,
        "state_operation": "create_after_direct_hit", "trigger_text": "Second hit",
        "runtime_gap": "Requires a distinct second hit event.",
    })
    source["skills"]["r"]["actions"][1].update(
        timing_intent="activation", condition_state=mark, target="selected_enemy",
    )
    repair = copy.deepcopy(source)
    repair["states"][0].pop("owner_scope")
    repair["skills"]["e"]["actions"][-1].pop("unit")
    linked = {"id": "synthetic_entry", "namespace": "state"}
    repair["skills"]["passive"]["actions"].append({
        "kind": "state_apply", "state": linked, "state_operation": "create",
        "timing_intent": "activation", "trigger_text": "入战时", "target": "self",
    })
    repair["states"].append({
        "lifecycle": "persistent", "state": linked, "name": "Entry", "purpose": "Keep entry stance.",
    })
    return concept, source, repair


@pytest.mark.parametrize("change", [
    "none", "unrelated_state", "prior_state", "skill_text", "other_run", "truncated",
    "null_states", "program_state_collision",
])
def test_linked_stage_b_pair_replays_only_provable_dependencies(tmp_path, change):
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    original = _save_historical_failure(service)
    concept, source, repair = _linked_inputs()
    if change == "unrelated_state":
        repair["states"][-1]["state"] = {"namespace": "state", "id": "unrelated"}
    elif change == "prior_state":
        repair["states"][0]["purpose"] = "Undiagnosed replacement"
    elif change == "skill_text":
        repair["skills"]["passive"]["description"] = "Unrelated rewrite"
    elif change == "null_states":
        source.pop("states")
        repair["states"] = None
    elif change == "program_state_collision":
        for doc in (source, repair):
            doc["mechanic_program"] = {
                "schema_version": "generic_mechanic_proposal_v1",
                "dynamic_resource_scaling_version": "dynamic_resource_scaling_v1",
                "states": [{"state_id": "synthetic_entry", "state_type": "target_mark", "owner_scope": "target"}],
            }

    def save(payload, *, second=False):
        return service.response_artifact_store.save(
            run_id="other" if second and change == "other_run" else original.run_id,
            stage="skill_mechanics", response_contract=COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            raw_response=json.dumps(payload), truncated=second and change == "truncated",
        ).artifact_id

    source_id, repair_id = save(source), save(repair, second=True)
    error = {
        "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID", "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
        "stage": "skill_mechanics", "details": {
            "source_artifact_id": source_id, "diagnostic_artifact_id": repair_id,
            "diagnostic_artifact_status": "AVAILABLE", "automatic_repair_status": "FAILED",
            "repair_failure": {"diagnostic_artifact_id": repair_id, "repair_scope_status": "FAILED"},
            "field_errors": [{"field_path": "skills.q", "rule_code": "STATE_REFERENCE_INVALID"}],
        },
    }
    with PersistenceUnitOfWork(service.database_path) as unit:
        saved = unit.combat_skillkit_generation_runs.update(
            original.run_id, expected_revision=original.revision, error=error,
            core_proposal=concept.model_dump(mode="json"),
        )
        drafts = unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)
    before = service.get_ai_generation_run(saved.run_id)
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(saved.run_id) == saved
    result = service.replay_stage_response(saved.run_id, "skill_mechanics")
    assert not provider.requests
    assert result["provider_transport_budget"] == before["provider_transport_budget"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID) == drafts
    if change != "none":
        assert before["failure_summary"]["next_action"]["kind"] != "OFFLINE_REPLAY"
        assert result["skill_proposal"] is None
        assert result["current_stage"] == "skill_mechanics"
        return
    assert before["failure_summary"]["next_action"]["kind"] == "OFFLINE_REPLAY"
    assert result["current_stage"] == "initial_numeric_design"
    assert result["numeric_proposal"] is None
    for state in (before, result):
        summary = state["failure_summary"]
        assert [issue["rule_code"] for issue in summary["affected_fields"]] == [
            "SKILL_MECHANIC_ACTION_REQUIRED", "FIELD_NOT_ALLOWED", "FIELD_NOT_ALLOWED",
        ]
        assert [issue["rule_code"] for issue in summary["repair"]["remaining_issues"]] == [
            "DYNAMIC_SCALING_PROGRAM_REQUIRED", "LINKED_STATE_ADDITION",
        ]
        assert summary["copy_text"].index("SKILL_MECHANIC_ACTION_REQUIRED") < summary["copy_text"].index("自动纠错稿")
        assert "STATE_REFERENCE_INVALID" not in summary["copy_text"]
    mechanics = result["skill_proposal"]
    assert mechanics["skills"]["r"]["actions"][1]["condition_state_id"] == "synthetic_mark"
    assert mechanics["skills"]["passive"]["actions"][0]["machine_event"] == "combat_start"
    assert "passive" not in result["error"]["details"]["runtime_gap_slots"]
    assert mechanics["mechanic_program"]["parameters"][0]["unit"] == "percent_atk_per_resource"
    assert result["error"]["details"]["repair_artifact_id"] == repair_id
    assert result["error"]["details"]["source_artifact_id"] == source_id


def test_new_generation_accepts_only_one_bounded_repair_for_missing_action_and_its_state(tmp_path):
    concept, source, repair = _linked_inputs()
    provider = FakeProvider([
        (concept.model_dump_json(), "stop"), ('{"skills":{}} trailing', "stop"),
        (json.dumps(source), "stop"), (json.dumps(repair), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    url = "/api/combat-designer/ai/generation-runs"
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        previous = _start_v6(client, draft.draft_id, draft.revision)
        assert _poll(client, previous["run_id"])["status"] == "FAILED"
        response = client.post(url, json={
            "character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"],
            "workflow_mode": "product_workbench_vnext", "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": draft.draft_id, "authoring_draft_revision": draft.revision,
            "reuse_core_from_run_id": previous["run_id"], "stop_after_stage": "skill_mechanics",
        })
        assert response.status_code == 202
        result = _poll(client, response.json()["run_id"])
    assert result["status"] == "SUCCEEDED", result.get("error")
    assert len(provider.requests) == 4
    assert result["provider_transport_budget"]["used"] == 2
    assert result["skill_proposal"]["skills"]["passive"]["actions"][0]["reference_id"] == "synthetic_entry"
    assert len(result["skill_proposal"]["states"]) == 2


def test_real_units_and_conflicting_ownership_are_never_stripped():
    concept, source, _ = _linked_inputs()
    source["states"][0]["owner_scope"] = "owner"
    source["skills"]["e"]["actions"][-1]["unit"] = "percent_atk"
    normalized, _ = normalize_stage_b_response_v2(source, concept)
    assert normalized["states"][0]["owner_scope"] == "owner"
    assert normalized["skills"]["e"]["actions"][-1]["unit"] == "percent_atk"


def test_rule_only_passive_and_receipt_gate_survive_offline_replay(tmp_path):
    """A failed manual attempt may have valid damage rules and two calls left."""
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    run = _save_historical_failure(service)
    concept, source, _ = _linked_inputs()
    # The receipt fixture and the synthetic Canon role have different elements.
    concept.combat_identity = type(concept.combat_identity).model_validate(run.core_proposal["combat_identity"])
    basic = source["skills"]["basic_attack"]
    basic.pop("trigger")
    for action in basic["actions"]:
        action["trigger_text"] = "On hit"
    source["skills"]["support"]["activation_cost_mode"] = "COOLDOWN"
    mark = source["states"][0]["state"]
    source["skills"]["passive"]["reactive_damage"] = [{
        "state": mark, "target": "enemy", "unit": "percent_atk",
        "trigger_text": "On a marked hit", "source_skill_slots": ["basic_attack"], "consume_state": False,
    }]
    producer = source["skills"]["e"]["actions"][-1]
    producer.pop("runtime_gap")
    producer["timing_intent"] = "direct_hit"
    artifact = service.response_artifact_store.save(
        run_id=run.run_id, stage="skill_mechanics", response_contract=source["schema_version"],
        raw_response=json.dumps(source),
    )
    error = copy.deepcopy(run.error)
    error.update(code="COMBAT_SKILLKIT_AI_FAILED", reason_code="CALL_BUDGET_EXHAUSTED")
    error["details"].update(
        diagnostic_artifact_id=artifact.artifact_id, reason_code="CALL_BUDGET_EXHAUSTED",
        failure_category="provider", automatic_repair_status="NOT_ATTEMPTED",
        field_errors=[{"field_path": "skills.basic_attack", "rule_code": "DEFINED_SKILL_TRIGGER_REQUIRED"}],
    )
    audits = [*run.audits, *[
        {**run.audits[-1], "attempt_id": kind, "attempt_kind": kind}
        for kind in ("AI_REPAIR", "USER_RESUME")
    ]]
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_generation_runs.update(
            run.run_id, expected_revision=run.revision, core_proposal=concept.model_dump(mode="json"),
            error=error, audits=audits, resume_count=1,
        )
    before = service.get_ai_generation_run(run.run_id)
    assert before["failure_summary"]["next_action"]["kind"] == "OFFLINE_REPLAY"
    result = service.replay_stage_response(run.run_id, "skill_mechanics")
    assert result["current_stage"] == "initial_numeric_design", result["error"]
    assert result["resume_available"] and result["provider_transport_budget"]["remaining"] == 2
    assert result["failure_summary"]["next_action"]["kind"] == "EXPLICIT_RESUME"
    assert provider.requests == []
    restored = CombatSkillKitMechanicIRV2.model_validate(service.get_ai_generation_run(run.run_id)["skill_proposal"])
    validate_mechanics_against_concept(concept, restored)
    assert restored.skills["basic_attack"].trigger == "On hit"
    assert restored.skills["support"].numeric_fields == ["cooldown_seconds"]
    assert restored.skills["r"].actions[1].condition_state_id == mark["id"]
    assert restored.skills["passive"].actions == []
    assert restored.skills["passive"].reactive_rule_ids == [restored.mechanic_program.rules[0].rule_id]
    invalid = restored.model_dump(mode="json")
    invalid["mechanic_program"]["rules"] = []
    with pytest.raises(ValueError, match="bound conditional damage"):
        CombatSkillKitMechanicIRV2.model_validate(invalid)

    # Spend only the final two *fake* calls, and prove that the compiler
    # recognizes a program-backed passive without a duplicate direct effect.
    numeric = _integrated_numeric_proposal(concept, restored)
    provider.responses.extend([(numeric.model_dump_json(), "stop")] * 2)
    url = f"/api/combat-designer/ai/generation-runs/{run.run_id}"
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        assert client.post(url + "/resume").status_code == 202
        completed = _poll(client, run.run_id)
        assert completed["status"] == "SUCCEEDED", completed["error"]
        assert client.post(url + "/resume").status_code == 409
    assert completed["provider_transport_budget"]["remaining"] == 0
    assert len(provider.requests) == 2
    assert completed["final_kit"]["skills"]["passive"]["source_details"]["reactive_rule_ids"] == restored.skills["passive"].reactive_rule_ids
    assert completed["skill_proposal"] == result["skill_proposal"]


def test_scoped_repair_preserves_other_skills_and_uses_wire_action_path():
    source = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    source["skills"]["passive"]["actions"][0]["kind_note"] = None
    errors = _intent_schema_issues(source)
    assert [item["field_path"] for item in errors] == ["skills.passive.actions[0].kind_note"]
    candidate = copy.deepcopy(source)
    candidate["skills"]["passive"]["actions"][0].pop("kind_note")
    candidate["skills"]["basic_attack"]["name"] = "Unrequested rewrite"
    merged = _extract_stage_b_repairs(source, candidate, {"field_errors": errors})
    assert merged["skills"]["basic_attack"] == source["skills"]["basic_attack"]
    assert merged["skills"]["passive"] == candidate["skills"]["passive"]
    assert _intent_schema_issues(merged) == []


def test_trigger_inference_requires_unanimous_evidence():
    concept, source, _ = _linked_inputs()
    source["skills"]["basic_attack"].pop("trigger")
    normalized, _ = normalize_stage_b_response_v2(source, concept)
    assert "trigger" not in normalized["skills"]["basic_attack"]
    with pytest.raises(ValueError, match="trigger"):
        CombatSkillKitMechanicIntentIRV1.model_validate(normalized)


def _replay_saved_response(tmp_path, **options):
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    original = _save_historical_failure(service, **options)
    with PersistenceUnitOfWork(service.database_path) as unit:
        drafts_before = unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)
    assert len(drafts_before) == 1
    url = f"/api/combat-designer/ai/generation-runs/{original.run_id}"
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        loaded = client.get(url)
        assert loaded.status_code == 200, loaded.text
        before = loaded.json()
        assert before["provider_transport_budget"]["used"] == 2
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert unit.combat_skillkit_generation_runs.get(original.run_id) == original
        replay = client.post(f"{url}/replay-stage", json={"stage": "skill_mechanics"})
        assert replay.status_code == 200, replay.text
        after = replay.json()
    with PersistenceUnitOfWork(service.database_path) as unit:
        persisted = unit.combat_skillkit_generation_runs.get(original.run_id)
        assert unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID) == drafts_before
    assert provider.requests == []
    assert after["provider_transport_budget"] == before["provider_transport_budget"]
    assert after["error"]["details"]["offline_replay_provider_call_status"] == "NOT_CALLED"
    assert after["status"] == persisted.status == "FAILED"
    assert after["current_stage"] == persisted.current_stage
    assert after["core_proposal"] == persisted.core_proposal == original.core_proposal
    assert after["skill_proposal"] == persisted.skill_proposal
    assert persisted.resume_count == original.resume_count == 0
    return before, after


def test_legacy_duplicate_replays_without_regenerating_skills_or_skipping_initial_numbers(tmp_path):
    before, after = _replay_saved_response(tmp_path)

    action = before["failure_summary"]["next_action"]
    assert action["kind"] == "OFFLINE_REPLAY"
    assert action["provider_call_may_occur"] is False
    assert before["error"]["details"]["identical_duplicate_count"] == 1
    reason = before["failure_summary"]["reason"]
    assert "1 处同值重复字段" in reason and "1 个动作缺少触发时机" in reason
    assert "1 个技能标为免费" in reason and "普攻终结段命中" in reason
    assert after["error"]["code"] == "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED"
    assert after["error"]["details"]["offline_replay_status"] == "SUCCEEDED"
    assert after["error"]["details"]["identical_duplicate_count"] == 1
    assert after["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert after["skill_proposal"]["skills"]["basic_attack"]["actions"][0]["kind"] == "damage"
    assert after["skill_proposal"]["skills"]["basic_attack"]["actions"][1]["machine_event"] is None
    assert after["skill_proposal"]["skills"]["support"]["activation_cost_mode"] == "COOLDOWN"
    assert after["current_stage"] == "initial_numeric_design"
    assert after["stage_status"]["numeric_constellations"] == "NOT_STARTED"
    assert after["resume_available"] is True
    assert after["failure_summary"]["next_action"]["kind"] == "EXPLICIT_RESUME"
    assert "已离线修复" in after["failure_summary"]["progress_text"]
    assert "失败" not in after["failure_summary"]["progress_text"]
    assert after["failure_summary"]["repair"]["status"] == "SUCCEEDED"


@pytest.mark.parametrize("legacy", [False, True])
def test_v6_mechanics_only_requires_intent_and_never_starts_numbers(tmp_path, legacy):
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    original = _save_historical_failure(service, stage_only=True, legacy=legacy)
    result = service.replay_stage_response(original.run_id, "skill_mechanics")
    assert provider.requests == []
    assert result["numeric_proposal"] is None
    assert not result["resume_available"]
    if legacy:
        assert result["skill_proposal"] is None
        assert result["error"]["details"]["offline_replay_reason_code"] == "ARTIFACT_STAGE_CONTRACT_MISMATCH"
    else:
        assert result["status"] == "SUCCEEDED"
        assert result["stage_status"]["human_review"] == "REVIEW_REQUIRED"
        assert result["current_stage"] == "human_review"


@pytest.mark.parametrize("structured_copy", [False, True])
def test_conflicting_raw_values_block_replay_even_if_structured_copy_looks_valid(tmp_path, structured_copy):
    before, after = _replay_saved_response(tmp_path, conflict=True, structured_copy=structured_copy)

    assert before["failure_summary"]["next_action"]["kind"] != "OFFLINE_REPLAY"
    assert after["current_stage"] == "skill_mechanics"
    assert after["skill_proposal"] is None
    assert after["error"]["details"]["offline_replay_status"] == "FAILED"
    for state in (before, after):
        assert any(
            issue["rule_code"] == "JSON_DUPLICATE_KEY"
            and issue["field_path"] == "skills.basic_attack.actions[0].kind"
            for issue in state["error"]["details"]["field_errors"]
        )
        assert "private_conflicting_value" not in json.dumps(state)


def test_truncation_blocks_replay_even_if_saved_json_would_parse(tmp_path):
    _, after = _replay_saved_response(tmp_path, truncated=True)

    assert after["current_stage"] == "skill_mechanics"
    assert after["skill_proposal"] is None
    details = after["error"]["details"]
    assert details["offline_replay_status"] == "FAILED"
    assert details["offline_replay_reason_code"] == "TRUNCATED_RESPONSE_CANNOT_BE_REPLAYED"


def test_stale_conflicting_replay_cannot_overwrite_newer_failure_at_same_stage(tmp_path, monkeypatch):
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    original = _save_historical_failure(service, conflict=True)
    store = service.response_artifact_store
    load = store.load
    newer = None

    def load_during_another_update(*args, **kwargs):
        nonlocal newer
        artifact = load(*args, **kwargs)
        # Interleave an independent commit after replay read the Run but before
        # it validates the old bytes. Status and stage alone cannot detect it.
        if newer is None:
            with PersistenceUnitOfWork(service.database_path) as unit:
                newer = unit.combat_skillkit_generation_runs.update(
                    original.run_id,
                    expected_revision=original.revision,
                    error={
                        "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID",
                        "stage": "skill_mechanics",
                        "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
                        "message": "新一轮校验未通过。",
                        "details": {"field_paths": ["skills.e.activation_cost_mode"]},
                    },
                )
        return artifact

    monkeypatch.setattr(store, "load", load_during_another_update)
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        response = client.post(
            f"/api/combat-designer/ai/generation-runs/{original.run_id}/replay-stage",
            json={"stage": "skill_mechanics"},
        )
    assert newer is not None
    assert response.status_code == 409
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(original.run_id) == newer
    assert provider.requests == []
