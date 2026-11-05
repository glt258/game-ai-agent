"""Stage B event contracts must match compiler and Runtime consumption semantics."""

import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    FakeProvider,
    TestArtifactProtector,
    _poll,
    _service,
    _start,
)
from test_combat_skillkit_compact_generation import _base_kit, _concept_v2, _mechanics_v2, _numeric

from agents.response_contracts import response_contract_for
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    CombatSkillKitMechanicIRV2,
    CreativeIRValidationError,
    compile_creative_ir_to_skillkit_v2,
    mechanics_ir_from_payload,
    normalize_stage_b_response_v2,
    stage_b_mechanic_contract,
    stage_b_mechanic_intent_contract,
    validate_mechanics_against_concept,
)
from web.app import create_app
from web.services.combat_designer import (
    _apply_state_consumption_effects,
    _apply_state_transitions,
    _repair_scope_violation_paths,
    _safe_creative_ir_field_errors,
    _stage_b_field_repair_feedback,
)


def test_state_consumed_damage_requires_a_real_state_and_consumption_path():
    payload = _mechanics_v2().model_dump(mode="json")
    damage = payload["skills"]["e"]["actions"][0]
    damage["machine_event"] = "state_consumed"
    damage["condition_state_id"] = "uncreated_state"
    mechanics = CombatSkillKitMechanicIRV2.model_validate(payload)

    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(_concept_v2(), mechanics)

    assert "skills.e.actions[0].condition_state_id" in raised.value.field_paths


@pytest.mark.parametrize("event", ["on_use", "state_consumed", "next_actor_legal_direct_hit"])
def test_hit_damage_does_not_accept_use_or_unbound_derived_events(event):
    payload = _mechanics_v2().model_dump(mode="json")
    payload["skills"]["e"]["actions"][0]["machine_event"] = event
    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(_concept_v2(), CombatSkillKitMechanicIRV2.model_validate(payload))
    assert "skills.e.actions[0].machine_event" in raised.value.field_paths


def _state_consumption_mechanics():
    """E creates frost_line; Q consumes it and deals conditional extra damage."""
    payload = _mechanics_v2().model_dump(mode="json")
    payload["skills"]["q"]["actions"][0].update(machine_event="state_consumed", condition_state_id="frost_line")
    return CombatSkillKitMechanicIRV2.model_validate(payload)


@pytest.mark.parametrize("missing", ["creator", "consumer"])
def test_declared_state_requires_creation_and_same_skill_consumption(missing):
    payload = _state_consumption_mechanics().model_dump(mode="json")
    slot, kind = ("e", "state_apply") if missing == "creator" else ("q", "state_consume")
    payload["skills"][slot]["actions"] = [
        action for action in payload["skills"][slot]["actions"]
        if not (action["kind"] == kind and action.get("reference_id") == "frost_line")
    ]
    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(_concept_v2(), CombatSkillKitMechanicIRV2.model_validate(payload))
    codes = {issue["rule_code"] for issue in raised.value.details["issues"]}
    assert ("STATE_CREATION_PATH_REQUIRED" if missing == "creator" else "STATE_CONSUMPTION_PATH_REQUIRED") in codes


def test_mode_local_consumption_damage_is_rejected_before_runtime():
    payload = _state_consumption_mechanics().model_dump(mode="json")
    damage = payload["skills"]["q"]["actions"].pop(0)
    payload["skills"]["q"]["modes"] = [{"name": "条件模式", "condition": "有霜线时", "actions": [damage], "numeric_fields": []}]
    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(_concept_v2(), CombatSkillKitMechanicIRV2.model_validate(payload))
    assert "skills.q.modes[0].actions[0].machine_event" in raised.value.field_paths


def test_legal_state_chain_compiles_and_runtime_only_damages_after_consumption():
    concept, mechanics = _concept_v2(), _state_consumption_mechanics()
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit())
    states = {}
    kwargs = dict(time_ms=0, actor_id=kit.character_id, target_id="synthetic_target", skill_level=1, states=states, used_transitions=set(), include_marked_target_transition=True)
    _apply_state_transitions(kit.skills["e"].state_transitions, trigger="direct_hit", source_action_id="test_e", **kwargs)
    assert "frost_line" in states
    consumed, _ = _apply_state_transitions(kit.skills["q"].state_transitions, trigger="direct_hit", source_action_id="test_q", **kwargs)
    assert consumed == {"frost_line"} and "frost_line" not in states
    damage = []
    action = {"skill_level": 1, "actor_id": kit.character_id, "source_action_id": "test_q"}
    _apply_state_consumption_effects(kit.skills["q"], consumed, action, "hit_q", "synthetic_target", damage, {})
    assert len(damage) == 1 and damage[0]["amount_percent_atk"] == 30
    consumed_again, _ = _apply_state_transitions(kit.skills["q"].state_transitions, trigger="direct_hit", source_action_id="test_q_again", **kwargs)
    _apply_state_consumption_effects(kit.skills["q"], consumed_again, action, "hit_again", "synthetic_target", damage, {})
    assert len(damage) == 1


@pytest.mark.parametrize("has_r", [False, True])
def test_shared_contract_prompt_schema_and_full_compiler_agree(tmp_path, has_r):
    concept, mechanics = _concept_v2(), _mechanics_v2(has_r=has_r)
    contract = stage_b_mechanic_contract(concept)
    schema = response_contract_for(COMBAT_SKILLKIT_AUTHORING_IR_V1).json_schema
    for combination in contract["combinations"]:
        assert ",".join(combination["kind"]) in schema["description"]
        assert ",".join(combination["machine_event"]) in schema["description"]
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    run = SimpleNamespace(run_id="synthetic", character_id="test_striker", source_fingerprint="synthetic", base_kit=_base_kit(), character_context={}, brief="合成测试")
    prompt = service._build_stage_b_prompt(run, concept)
    # The model receives semantic timing intent; the compiler owns runtime events.
    assert prompt.authoring_payload["mechanic_contract"] == stage_b_mechanic_intent_contract(concept)
    assert "character_creative_context" in prompt.authoring_payload
    assert len(json.dumps(contract, ensure_ascii=False)) < 6500
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit())
    assert kit.skills["r"].status == ("DEFINED" if has_r else "NO_SKILL")
    assert len(provider.requests) == 0


@pytest.mark.parametrize("slot", ["passive", "support"])
def test_resource_conflict_identifies_stage_a_binding_without_changing_it(slot):
    concept = _concept_v2()
    original = concept.model_dump(mode="json")
    payload = _mechanics_v2().model_dump(mode="json")
    gain = copy.deepcopy(payload["skills"]["basic_attack"]["actions"][1])
    gain["machine_event"] = "legal_support_switch" if slot == "support" else "direct_hit"
    payload["skills"][slot]["actions"] = [gain]
    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(concept, CombatSkillKitMechanicIRV2.model_validate(payload))
    safe = _safe_creative_ir_field_errors(raised.value, payload)
    assert safe[0]["rule_code"] == "RESOURCE_DIRECTION_CONFLICT"
    assert "Stage A/B" in safe[0]["message"]
    repair = _stage_b_field_repair_feedback(payload, safe, concept)[0]
    assert repair["actual_value"] == "resource_gain"
    assert repair["fixed_resource_bindings"][0]["gained_by_slots"] == ["basic_attack", "e"]
    assert concept.model_dump(mode="json") == original
    assert "actual_value" not in json.dumps(safe)


def test_auto_repair_cannot_replace_an_invalid_event_with_null():
    original = _mechanics_v2().model_dump(mode="json")
    original["skills"]["e"]["actions"][0]["machine_event"] = "on_use"
    repaired = copy.deepcopy(original)
    repaired["skills"]["e"]["actions"][0]["machine_event"] = None
    path = "skills.e.actions[0].machine_event"
    assert path in _repair_scope_violation_paths("skill_mechanics", original, repaired, {"field_paths": [path]})


def test_action_schema_event_enum_is_derived_from_kind_rules():
    schema = response_contract_for(COMBAT_SKILLKIT_AUTHORING_IR_V1).json_schema
    damage = schema["$defs"]["DamageActionIRV2"]["properties"]["machine_event"]
    spend = schema["$defs"]["ResourceSpendActionIRV2"]["properties"]["machine_event"]
    rules = stage_b_mechanic_contract()["combinations"]
    assert set(damage["anyOf"][0]["enum"]) == {
        event for rule in rules if "damage" in rule["kind"] for event in rule["machine_event"]
    }
    # R now lowers cast-time damage to Generic Runtime skill_used. The union
    # schema admits it; the slot-aware validator must still reject it for E.
    cast_damage = [rule for rule in rules if "damage" in rule["kind"] and "on_use" in rule["machine_event"]]
    assert cast_damage and all(rule["slots"] == ["r"] for rule in cast_damage)
    payload = _mechanics_v2().model_dump(mode="json")
    payload["skills"]["e"]["actions"][0]["machine_event"] = "on_use"
    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(_concept_v2(), CombatSkillKitMechanicIRV2.model_validate(payload))
    assert "skills.e.actions[0].machine_event" in raised.value.field_paths
    assert "on_use" in spend["anyOf"][0]["enum"]
    assert "state_consumed" not in spend["anyOf"][0]["enum"]


@pytest.mark.parametrize("attempt_kind", ["initial", "repair"])
def test_saved_synthetic_responses_locate_all_nine_errors_without_writes(tmp_path, attempt_kind):
    """Round-trip the nine-error shape through the real artifact reader, offline.

    Both attempts are constructed from public synthetic IR, not sanitized copies
    of a user's model output. Replaying must leave the saved envelope unchanged.
    """
    from web.services.stage_response_artifacts import StageResponseArtifactStore
    concept = _concept_v2()
    broken = _mechanics_v2().model_dump(mode="json")
    gain = copy.deepcopy(broken["skills"]["basic_attack"]["actions"][1])
    gain["machine_event"] = "on_use"
    broken["skills"]["passive"]["actions"] = [gain]
    broken["skills"]["passive"]["modes"] = [{"name": "合成条件", "condition": "测试条件", "actions": [copy.deepcopy(gain)]}]
    broken["skills"]["support"]["actions"] = [copy.deepcopy(gain)]
    broken["skills"]["e"]["actions"][0]["machine_event"] = "on_use"
    damage = copy.deepcopy(broken["skills"]["e"]["actions"][0])
    damage["machine_event"] = "state_consumed"
    state = copy.deepcopy(broken["skills"]["e"]["actions"][2])
    state.update(machine_event="state_consumed", reference_id="missing_test_state")
    broken["skills"]["e"]["modes"] = [{"name": "合成分支", "condition": "测试条件", "actions": [damage, state]}]
    broken["skills"]["q"]["actions"][0]["machine_event"] = "on_use"
    broken["skills"]["q"]["actions"][1]["machine_event"] = "state_consumed"
    # The correction attempt changes prose, but still contains all semantic faults.
    broken["skills"]["e"]["description"] = f"Synthetic {attempt_kind} attempt"
    store = StageResponseArtifactStore(tmp_path / "artifacts", TestArtifactProtector())
    run_id = "synthetic-stage-b"
    saved = store.save(run_id=run_id, stage="skill_mechanics", response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1, structured_output=broken)
    path = store.root / f"{saved.artifact_id}.dpapi"
    before = path.read_bytes()
    artifact = store.load(saved.artifact_id, expected_run_id=run_id, preserve_expired=True, allow_expired=True)
    payload, _ = normalize_stage_b_response_v2(artifact["structured_output"], concept)
    mechanics = mechanics_ir_from_payload(payload)
    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(concept, mechanics)
    paths = set(raised.value.field_paths)
    expected = {
        "skills.passive.actions[0].machine_event", "skills.passive.modes[0].actions[0].machine_event",
        "skills.e.actions[0].machine_event", "skills.e.modes[0].actions[0].machine_event",
        "skills.e.modes[0].actions[1].machine_event", "skills.q.actions[0].machine_event",
        "skills.q.actions[1].machine_event", "skills.passive.actions[0].kind", "skills.support.actions[0].kind",
    }
    assert expected <= paths
    assert "skills.e.modes[0].actions[0].condition_state_id" in paths
    assert "skills.e.modes[0].actions[1].reference_id" in paths
    assert mechanics.skills["r"].status == "NO_SKILL"
    assert path.read_bytes() == before


@pytest.mark.parametrize("repair_success", [True, False])
def test_fake_provider_field_repair_keeps_stage_a_and_compiles_or_fails_honestly(tmp_path, repair_success):
    concept, valid = _concept_v2(), _mechanics_v2()
    invalid = valid.model_dump(mode="json")
    invalid["skills"]["e"]["actions"][0]["machine_event"] = "on_use"
    repaired = valid.model_dump(mode="json") if repair_success else invalid
    responses = [
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(invalid), "stop"),
        (json.dumps(repaired), "stop"),
    ]
    if repair_success:
        responses.append((json.dumps(_numeric(concept, valid).model_dump(mode="json")), "stop"))
    provider = FakeProvider(responses)
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])
    assert result["core_proposal"] == concept.model_dump(mode="json")
    request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "field_repairs" in request and "actual_value" in request
    assert "allowed_timing_combinations" in request and "fixed_successful_stages" in request
    assert "namespace_rule" in request
    assert "ACTION_EVENT_UNSUPPORTED" in request
    if repair_success:
        assert result["stage_status"]["skill_mechanics"] == "SUCCEEDED"
        assert result["final_kit"]["skills"]["e"]["effects"][0]["event"] == "direct_hit"
        assert result["status"] == "SUCCEEDED"
        assert len(provider.requests) == 4
    else:
        assert result["status"] == "FAILED"
        assert result["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert result["skill_proposal"] is None
        assert result["error"]["details"]["automatic_repair_status"] == "FAILED"
        assert len(provider.requests) == 3
