"""Stage B event contracts must match compiler and Runtime consumption semantics."""

import copy
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    FakeProvider,
    TestArtifactProtector,
    _authoring_ir_v1_payload,
    _create_v6_input_draft,
    _legacy_mechanics_as_intent,
    _integrated_numeric_proposal,
    _poll,
    _service,
    _start,
    _start_v6,
)
from test_combat_skillkit_compact_generation import _base_kit, _concept_v2, _mechanics_v2, _numeric

from agents.response_contracts import response_contract_for
from agents.errors import ModelMalformedResponseError
from agents.live_llm import LiveLLMAdapter, parse_stage_b_response
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    CombatSkillKitMechanicIntentIRV1,
    CombatSkillKitMechanicIRV2,
    CreativeIRValidationError,
    SkillActionIntentIRV1,
    compile_creative_ir_to_skillkit_v2,
    compile_skillkit_mechanic_intent,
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
    _safe_validation_field_errors,
    _partial_stage_b_semantic_diagnostics,
    _stage_b_field_repair_feedback,
    _stage_b_intent_field_repair_feedback,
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
    assert any(
        "FREE 表示明确没有冷却、充能或激活时资源消耗" in item
        for item in prompt.authoring_payload["mechanic_contract"]["invariants"]
    )
    assert any(
        "resource_spend 消耗 Resource，不等于 state_consume" in item
        for item in prompt.authoring_payload["mechanic_contract"]["invariants"]
    )
    assert len(json.dumps(contract, ensure_ascii=False)) < 6500
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit())
    assert kit.skills["r"].status == ("DEFINED" if has_r else "NO_SKILL")
    assert len(provider.requests) == 0


def test_stage_b_contract_binds_state_ids_and_creator_paths_to_runtime_inputs(tmp_path):
    concept = _concept_v2()
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    run = SimpleNamespace(
        run_id="namespace-contract",
        character_id="test_striker",
        source_fingerprint="synthetic",
        base_kit=_base_kit(),
        character_context={},
        brief="合成命名空间回归",
    )

    prompt = service._build_stage_b_prompt(run, concept)
    contract = prompt.authoring_payload["mechanic_contract"]
    invariant_text = "\n".join(contract["invariants"])

    assert "Stage A Resource ID 与 Stage B State ID 必须互不重复" in invariant_text
    assert "敌方行动" in invariant_text
    assert "mechanic_program.capability_gaps" in invariant_text
    assert "namespace 标签不会允许同名 Resource/State 并存" in prompt.system_contract
    assert provider.requests == []


def test_namespace_collision_repair_allows_consistent_state_reference_rename_only():
    reference = {"namespace": "state", "id": "echo_trail"}
    original = {
        "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        "states": [{"state": copy.deepcopy(reference), "name": "轨迹", "purpose": "保留最近轨迹", "lifecycle": "persistent"}],
        "skills": {
            "basic_attack": {
                "actions": [{"kind": "damage"}, {"kind": "state_apply", "state": copy.deepcopy(reference)}],
                "modes": [
                    {"name": "regular", "actions": [{"kind": "damage"}]},
                    {"name": "foldback", "actions": [{"kind": "damage"}, {"kind": "damage"}, {"kind": "state_clear", "state": copy.deepcopy(reference)}]},
                ],
            },
            "passive": {"actions": [], "reactive_damage": []},
            "e": {"actions": [{"kind": "damage"}, {"kind": "state_apply", "state": {"namespace": "state", "id": "resonance_node"}}, {"kind": "state_apply", "state": copy.deepcopy(reference)}], "modes": []},
            "q": {"actions": [], "modes": []},
            "support": {"actions": [], "modes": []},
            "r": {"status": "NO_SKILL"},
        },
        "mechanism_notes": ["原始回响设计说明"],
    }
    repaired = copy.deepcopy(original)
    for entry in repaired["states"]:
        entry["state"]["id"] = "echo_trail_state"
    for skill in repaired["skills"].values():
        for action in [
            *skill.get("actions", []),
            *(nested for mode in skill.get("modes", []) for nested in mode.get("actions", [])),
        ]:
            state = action.get("state")
            if isinstance(state, dict) and state.get("namespace") == "state" and state.get("id") == "echo_trail":
                state["id"] = "echo_trail_state"
    repaired["mechanism_notes"].append("新增的命名空间解释")
    details = {
        "field_errors": [
            {"field_path": "states[0].state.id", "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION"},
            {"field_path": "skills.basic_attack.actions[1].state", "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION"},
            {"field_path": "skills.e.actions[2].state", "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION"},
        ],
    }

    violations = _repair_scope_violation_paths("skill_mechanics", original, repaired, details)

    assert violations == ["mechanism_notes"]

    inconsistent = copy.deepcopy(repaired)
    inconsistent["mechanism_notes"] = copy.deepcopy(original["mechanism_notes"])
    inconsistent["skills"]["basic_attack"]["modes"][1]["actions"][2]["state"]["id"] = "other_state"
    violations = _repair_scope_violation_paths("skill_mechanics", original, inconsistent, details)
    assert "skills.basic_attack.modes[1].actions[2].state.id" in violations


def test_stage_b_losslessly_normalizes_only_unambiguous_resource_state_id_collisions():
    """A namespace collision has one safe alias when exactly one State declares it."""

    concept = _concept_v2()
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    state_id = candidate["states"][0]["state"]["id"]
    resource_id = concept.resources[0].resource_id

    def replace_state_references(value):
        if isinstance(value, dict):
            if value.get("namespace") == "state" and value.get("id") == state_id:
                value["id"] = resource_id
            for key, child in list(value.items()):
                if key == "state_id" and child == state_id:
                    value[key] = resource_id
                else:
                    replace_state_references(child)
        elif isinstance(value, list):
            for child in value:
                replace_state_references(child)

    replace_state_references(candidate)
    candidate["mechanism_notes"] = [f"说明文字继续保留旧别名 {state_id}"]
    original = copy.deepcopy(candidate)

    normalized, operations = normalize_stage_b_response_v2(candidate, concept)

    renamed_state_id = normalized["states"][0]["state"]["id"]
    assert renamed_state_id == f"{resource_id}_state"
    assert candidate == original
    expected = copy.deepcopy(original)
    expected["states"][0]["state"]["id"] = renamed_state_id

    def rename_expected_references(value):
        if isinstance(value, dict):
            if value.get("namespace") == "state" and value.get("id") == resource_id:
                value["id"] = renamed_state_id
            for key, child in list(value.items()):
                if key == "state_id" and child == resource_id:
                    value[key] = renamed_state_id
                else:
                    rename_expected_references(child)
        elif isinstance(value, list):
            for child in value:
                rename_expected_references(child)

    rename_expected_references(expected)
    assert normalized == expected
    rename_operations = [
        operation for operation in operations
        if operation["rule"] == "RESOURCE_STATE_NAMESPACE_ID_COLLISION"
    ]
    expected_reference_paths = set()

    def display_path(parts):
        rendered = ""
        for part in parts:
            if isinstance(part, int):
                rendered += f"[{part}]"
            else:
                rendered = f"{rendered}.{part}" if rendered else str(part)
        return rendered

    def collect_state_reference_paths(value, parts=()):
        if isinstance(value, dict):
            if value.get("namespace") == "state" and value.get("id") == resource_id:
                expected_reference_paths.add(display_path((*parts, "id")))
            for key, child in value.items():
                if key == "state_id" and child == resource_id:
                    expected_reference_paths.add(display_path((*parts, key)))
                else:
                    collect_state_reference_paths(child, (*parts, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                collect_state_reference_paths(child, (*parts, index))

    collect_state_reference_paths(original)
    assert {operation["target_path"] for operation in rename_operations} == expected_reference_paths
    assert normalized["mechanism_notes"] == original["mechanism_notes"]
    normalized_intent = CombatSkillKitMechanicIntentIRV1.model_validate(normalized)
    compile_skillkit_mechanic_intent(normalized_intent, concept)

    with pytest.raises(CreativeIRValidationError) as caught:
        compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(original), concept)
    assert caught.value.details["issues"][0]["rule_code"] == "MECHANIC_ID_NAMESPACE_COLLISION"

    program_reference = copy.deepcopy(original)
    def restore_top_level_state_references(value):
        if isinstance(value, dict):
            if value.get("namespace") == "state" and value.get("id") == resource_id:
                value["id"] = state_id
            for key, child in list(value.items()):
                if key == "state_id" and child == resource_id:
                    value[key] = state_id
                else:
                    restore_top_level_state_references(child)
        elif isinstance(value, list):
            for child in value:
                restore_top_level_state_references(child)

    restore_top_level_state_references(program_reference)
    program_reference["mechanic_program"] = {
        "states": [{
            "state_id": resource_id,
            "state_type": "qualification",
            "lifecycle": "persistent",
        }],
    }
    program_normalized, program_operations = normalize_stage_b_response_v2(
        program_reference, concept
    )
    assert program_normalized["mechanic_program"]["states"][0]["state_id"] == renamed_state_id
    assert any(
        operation["target_path"] == "mechanic_program.states[0].state_id"
        for operation in program_operations
    )


def test_stage_b_does_not_rename_ambiguous_or_undeclared_state_references():
    concept = _concept_v2()
    resource_id = concept.resources[0].resource_id

    duplicate_declarations = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    duplicate_declarations["states"][0]["state"]["id"] = resource_id
    duplicate_declarations["states"].append(copy.deepcopy(duplicate_declarations["states"][0]))
    duplicate_result, duplicate_operations = normalize_stage_b_response_v2(
        duplicate_declarations, concept
    )
    assert duplicate_result["states"][0]["state"]["id"] == resource_id
    assert duplicate_result["states"][2]["state"]["id"] == resource_id
    assert not any(
        operation["rule"] == "RESOURCE_STATE_NAMESPACE_ID_COLLISION"
        for operation in duplicate_operations
    )

    multiple_definition_sources = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    multiple_definition_sources["states"][0]["state"]["id"] = resource_id
    multiple_definition_sources["mechanic_program"] = {
        "states": [{
            "state_id": resource_id,
            "state_type": "qualification",
            "lifecycle": "persistent",
        }],
    }
    multiple_result, multiple_operations = normalize_stage_b_response_v2(
        multiple_definition_sources, concept
    )
    assert multiple_result["states"][0]["state"]["id"] == resource_id
    assert multiple_result["mechanic_program"]["states"][0]["state_id"] == resource_id
    assert not any(
        operation["rule"] == "RESOURCE_STATE_NAMESPACE_ID_COLLISION"
        for operation in multiple_operations
    )

    undeclared_reference = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    undeclared_reference["skills"]["basic_attack"]["actions"].append({
        "kind": "state_apply",
        "trigger_text": "命中后尝试标记",
        "target": "enemy",
        "detail": "使用 Resource ID 冒充 State",
        "timing_intent": "direct_hit",
        "state": {"namespace": "state", "id": resource_id},
        "state_operation": "create_after_direct_hit",
    })
    undeclared_result, undeclared_operations = normalize_stage_b_response_v2(
        undeclared_reference, concept
    )
    assert undeclared_result["skills"]["basic_attack"]["actions"][-1]["state"]["id"] == resource_id
    assert not any(
        operation["rule"] == "RESOURCE_STATE_NAMESPACE_ID_COLLISION"
        for operation in undeclared_operations
    )


def test_stage_b_retains_unsupported_enemy_action_state_as_a_non_executable_gap():
    """A GAP can preserve a passive's extra effect while other passive behavior remains typed."""

    concept = _concept_v2()
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    gap = {
        "gap_id": "passive_enemy_action_mark",
        "intent": (
            "Passive consumes recent_actor_mark after Basic Attack/E/Q hits an enemy that acted recently; "
            "the mark is created by that enemy action."
        ),
        "missing_primitive": "ENEMY_ACTION_STATE_CREATION",
        "represented_part": "Passive slot, State ID, source slots, target, damage and consumption intent are retained.",
        "unrepresented_part": "The current Runtime has no enemy-action event that creates this mark.",
        "affects_numeric_simulation": True,
        "requires_human_input": True,
        "recommended_extension": "Define the event and State lifecycle or keep this proposal non-executable.",
        "field_path": "skills.passive.reactive_damage[0]",
    }
    candidate["mechanic_program"] = {"capability_gaps": [gap]}
    original_passive_actions = copy.deepcopy(candidate["skills"]["passive"]["actions"])

    compiled = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(candidate), concept
    )

    assert len(compiled.skills["passive"].actions) == len(original_passive_actions)
    assert [action.trigger_text for action in compiled.skills["passive"].actions] == [
        action["trigger_text"] for action in original_passive_actions
    ]
    retained = next(
        item for item in compiled.mechanic_program.capability_gaps
        if item.gap_id == gap["gap_id"]
    )
    assert retained.field_path == "skills.passive.reactive_damage[0]"
    assert "recent_actor_mark" in retained.intent
    assert "enemy-action event" in retained.unrepresented_part
    assert not compiled.mechanic_program.rules


def test_v6_stage_b_collision_normalization_is_audited_and_keeps_the_raw_response(tmp_path):
    concept = _concept_v2()
    raw_intent = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    source_state_id = raw_intent["states"][0]["state"]["id"]
    resource_id = concept.resources[0].resource_id

    def make_collision(value):
        if isinstance(value, dict):
            if value.get("namespace") == "state" and value.get("id") == source_state_id:
                value["id"] = resource_id
            for key, child in list(value.items()):
                if key == "state_id" and child == source_state_id:
                    value[key] = resource_id
                else:
                    make_collision(child)
        elif isinstance(value, list):
            for child in value:
                make_collision(child)

    make_collision(raw_intent)
    raw_response = json.dumps(raw_intent, ensure_ascii=False)
    normalized, operations = normalize_stage_b_response_v2(raw_intent, concept)
    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(normalized), concept
    )
    initial_numeric = _integrated_numeric_proposal(concept, mechanics)
    calibrated_numeric = _integrated_numeric_proposal(
        concept, mechanics, balance_adjustment=Decimal("10")
    )
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (raw_response, "stop"),
        (json.dumps(initial_numeric.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(calibrated_numeric.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, adapter = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    draft_before = copy.deepcopy(draft)
    canon_before = adapter.get_character(draft.character_id).kit

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, started["run_id"])

    assert result["status"] == "SUCCEEDED", result.get("error")
    assert len(provider.requests) == 4
    assert not any(
        item.get("stage") == "skill_mechanics" and item.get("attempt_kind") == "AI_REPAIR"
        for item in result["audits"]
    )
    stage_b_audit = next(
        item for item in result["audits"]
        if item.get("stage") == "skill_mechanics"
        and item.get("attempt_kind") == "INITIAL_GENERATION"
    )
    collision_operations = [
        item for item in stage_b_audit["normalization_operations"]
        if item["rule"] == "RESOURCE_STATE_NAMESPACE_ID_COLLISION"
    ]
    assert len(collision_operations) >= 2
    artifact_reference = stage_b_audit.get("normalization_source_response_artifact")
    assert artifact_reference, stage_b_audit
    assert artifact_reference["diagnostic_artifact_status"] == "AVAILABLE"
    artifact = service.response_artifact_store.load(
        artifact_reference["diagnostic_artifact_id"], expected_run_id=result["run_id"]
    )
    assert artifact["raw_response"] == raw_response
    assert artifact["structured_output"] == raw_intent
    assert result["skill_proposal"]["states"][0]["state_id"] == f"{resource_id}_state"

    from persistence.sqlite_store import PersistenceUnitOfWork

    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft_before
    assert adapter.get_character(draft.character_id).kit == canon_before


def test_state_creation_repair_feedback_explains_the_missing_cross_field_source():
    concept = _concept_v2()
    candidate = {
        "states": [{"state": {"namespace": "state", "id": "recent_actor_mark"}}],
        "skills": {
            "basic_attack": {"actions": [], "modes": []},
            "passive": {
                "actions": [{"kind": "damage", "trigger_text": "命中后", "target": "enemy", "unit": "percent_atk", "timing_intent": "direct_hit"}],
                "reactive_damage": [{
                    "state": {"namespace": "state", "id": "recent_actor_mark"},
                    "source_skill_slots": ["basic_attack", "e", "q"],
                    "trigger_text": "命中近期行动的敌人后触发",
                    "target": "enemy",
                    "unit": "percent_atk",
                    "consume_state": True,
                    "maximum_triggers": 1,
                    "growth_scaled": True,
                }],
            },
            "e": {"actions": [], "modes": []},
            "q": {"actions": [], "modes": []},
            "support": {"actions": [], "modes": []},
            "r": {"status": "NO_SKILL"},
        },
    }

    feedback = _stage_b_intent_field_repair_feedback(
        candidate,
        [{
            "field_path": "skills.passive.reactive_damage[0].state.id",
            "rule_code": "STATE_CREATION_PATH_REQUIRED",
            "message": "状态条件没有真实可执行的创建动作。",
        }],
        concept,
    )[0]

    requirement = feedback["state_creation_requirement"]
    assert requirement["state_id"] == "recent_actor_mark"
    assert "state_apply" in requirement["required_creator"]
    assert "敌方行动" in requirement["unsupported_source_guidance"]
    assert "mechanic_program.capability_gaps" in requirement["unsupported_source_guidance"]
    assert "不得仅改写 state.id" in requirement["repair_guidance"]
    assert "删除被动机制" in requirement["repair_guidance"]


def test_namespace_collision_diagnostic_points_to_the_id_value_not_the_state_object():
    candidate = {
        "skills": {
            "basic_attack": {
                "actions": [{"kind": "state_apply", "state": {"namespace": "state", "id": "echo_trail"}}],
                "modes": [],
            },
        },
    }
    error = CreativeIRValidationError(
        "CREATIVE_IR_REFERENCE_INVALID",
        ["skills.basic_attack.actions[0].state"],
        details={"issues": [{
            "field_path": "skills.basic_attack.actions[0].state",
            "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION",
        }]},
    )

    diagnostic = _safe_creative_ir_field_errors(error, candidate)[0]

    assert diagnostic["field_path"] == "skills.basic_attack.actions[0].state.id"
    assert diagnostic["actual_type"] == "string"
    assert "Resource ID" in diagnostic["expected_type"]


def test_free_activation_repair_feedback_names_cost_evidence_and_safe_choice():
    concept = _concept_v2()
    candidate = {
        "skills": {
            "support": {
                "activation_cost_mode": "FREE",
                "numeric_fields": ["cooldown_seconds"],
                "actions": [
                    {"kind": "resource_gain", "timing_intent": "support_entry"},
                ],
                "modes": [],
            },
        },
    }
    feedback = _stage_b_intent_field_repair_feedback(
        candidate,
        [{
            "field_path": "skills.support",
            "rule_code": "FREE_ACTIVATION_CONFLICT",
            "message": "技能声明为无消耗，但同时包含冷却。",
        }],
        concept,
    )

    assert len(feedback) == 1
    evidence = feedback[0]["activation_cost_evidence"]
    assert evidence["field_path"] == "skills.support.activation_cost_mode"
    assert evidence["declared_mode"] == "FREE"
    assert evidence["numeric_fields"] == ["cooldown_seconds"]
    assert evidence["mode_meanings"]["COOLDOWN"] == "使用冷却目标控制再次释放"
    assert "不得删除有效数值目标" in evidence["repair_guidance"]


def test_free_conflict_has_a_valid_narrow_repair_without_changing_e():
    concept = _concept_v2()
    initial = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    initial["skills"]["support"]["activation_cost_mode"] = "FREE"
    initial["skills"]["support"]["numeric_fields"] = ["cooldown_seconds"]
    e_before = copy.deepcopy(initial["skills"]["e"])

    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIntentIRV1.model_validate(initial)

    repaired = copy.deepcopy(initial)
    repaired["skills"]["support"]["activation_cost_mode"] = "COOLDOWN"
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(repaired)
    mechanics = compile_skillkit_mechanic_intent(intent, concept)
    validate_mechanics_against_concept(concept, mechanics)

    assert intent.skills["e"].model_dump(mode="json", exclude_unset=True) == e_before
    assert repaired["skills"]["support"]["activation_cost_mode"] == "COOLDOWN"


def test_e_repair_scope_rejects_q_support_and_resource_rewrites():
    original = _mechanics_v2().model_dump(mode="json")
    original["skills"]["e"]["actions"][0]["machine_event"] = "on_use"
    repaired = copy.deepcopy(original)
    repaired["skills"]["e"]["actions"][0]["machine_event"] = "direct_hit"
    repaired["skills"]["q"]["actions"][0]["reference_id"] = "different_resource"
    repaired["skills"]["support"]["actions"][0]["detail"] = "changed support effect"

    violations = _repair_scope_violation_paths(
        "skill_mechanics",
        original,
        repaired,
        {"field_paths": ["skills.e.actions[0].machine_event"]},
    )

    assert "skills.q.actions[0].reference_id" in violations
    assert "skills.support.actions[0].detail" in violations


def test_resource_spend_is_not_a_state_consumption_repair():
    concept = _concept_v2()
    candidate = {
        "states": [],
        "skills": {
            "e": {
                "actions": [],
                "modes": [{
                    "actions": [{
                        "kind": "damage",
                        "timing_intent": "state_consumed",
                        "condition_state": None,
                    }],
                }],
            },
        },
    }
    errors = [
        {
            "field_path": "skills.e.modes[0].actions[0].timing_intent",
            "rule_code": "ACTION_EVENT_UNSUPPORTED",
        },
        {
            "field_path": "skills.e.modes[0].actions[0].condition_state.id",
            "rule_code": "STATE_CONSUMPTION_PRECONDITION_REQUIRED",
        },
    ]

    feedback = _stage_b_intent_field_repair_feedback(candidate, errors, concept)

    assert [item["field_path"] for item in feedback] == [item["field_path"] for item in errors]
    assert all("resource_spend 消耗的是 Resource" in item["state_resource_boundary"] for item in feedback)
    assert feedback[0]["mode_constraint"].startswith("当前动作位于 SkillMode")


def test_partial_stage_b_diagnostics_reports_only_provable_e_issues():
    concept = _concept_v2()
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    candidate["skills"]["support"]["activation_cost_mode"] = "FREE"
    candidate["skills"]["support"]["numeric_fields"] = ["cooldown_seconds"]
    candidate["skills"]["basic_attack"]["actions"][1]["kind_note_ignored"] = "legacy extra"
    candidate["skills"]["passive"]["actions"][0]["kind_placeholder"] = "legacy extra"
    e_skill = candidate["skills"]["e"]
    damage = copy.deepcopy(e_skill["actions"][0])
    damage["timing_intent"] = "state_consumed"
    damage.pop("condition_state", None)
    e_skill["actions"] = e_skill["actions"][1:]
    e_skill["modes"] = [{
        "name": "提前结算",
        "condition": "消耗采样资源后结算伤害",
        "actions": [damage],
        "numeric_fields": [],
    }]
    original = copy.deepcopy(candidate)

    diagnostics = _partial_stage_b_semantic_diagnostics(candidate, concept)

    assert diagnostics is not None
    assert diagnostics["summary"]["status"] == "PARTIAL"
    assert "e" in diagnostics["summary"]["validated_skill_slots"]
    assert {item["slot"] for item in diagnostics["summary"]["skipped_skill_slots"]} >= {
        "basic_attack", "passive", "support",
    }
    assert diagnostics["summary"]["generic_program_status"] == "NOT_PRESENT"
    errors = {
        (item["field_path"], item["rule_code"], item["diagnostic_source"])
        for item in diagnostics["field_errors"]
    }
    assert any(
        path == "skills.e.modes[0].actions[0].timing_intent"
        and rule == "ACTION_EVENT_UNSUPPORTED"
        for path, rule, _source in errors
    )
    assert any(
        path == "skills.e.modes[0].actions[0].condition_state.id"
        and rule == "STATE_CONSUMPTION_PRECONDITION_REQUIRED"
        for path, rule, _source in errors
    )
    assert all(source == "PARTIAL_TYPED_SUBSTRUCTURE_VALIDATION" for _p, _r, source in errors)
    assert candidate == original
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIntentIRV1.model_validate(candidate)


def _intent_with_shared_state_consumption():
    """Multiple skills share a timed state, while passive uses a different state."""
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload(r_status="DEFINED"))
    skills = candidate["skills"]
    apply_mark = copy.deepcopy(skills["e"]["actions"][2])
    apply_mark["timing_intent"] = "support_entry"
    skills["support"]["actions"].append(apply_mark)
    damage, _, consume = skills["r"]["actions"]
    damage.update(timing_intent="state_consumed", condition_state=copy.deepcopy(consume["state"]))
    skills["r"]["actions"] = [damage, consume]
    return candidate


def test_partial_stage_b_invalid_state_does_not_make_declared_references_unknown():
    candidate = _intent_with_shared_state_consumption()
    concept = _concept_v2()
    assert _partial_stage_b_semantic_diagnostics(candidate, concept)["field_errors"] == []
    candidate["states"][0]["owner_scope"] = "target"
    original = copy.deepcopy(candidate)

    result = _partial_stage_b_semantic_diagnostics(candidate, concept)

    assert result["summary"]["state_definitions_status"] == "INCOMPLETE"
    assert "passive" in result["summary"]["validated_skill_slots"]
    assert result["field_errors"] == []
    assert candidate == original
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIntentIRV1.model_validate(candidate)


def test_partial_stage_b_still_checks_a_real_missing_reference_with_complete_states():
    candidate = _intent_with_shared_state_consumption()
    candidate["skills"]["support"]["actions"][1]["state"]["id"] = "undeclared_state"
    result = _partial_stage_b_semantic_diagnostics(candidate, _concept_v2())
    assert result["summary"]["state_definitions_status"] == "COMPLETE"
    assert [(issue["field_path"], issue["rule_code"]) for issue in result["field_errors"]] == [
        ("skills.support.actions[1].state", "STATE_REFERENCE_INVALID"),
    ]


def test_partial_stage_b_an_unrelated_invalid_state_does_not_hide_illegal_damage_condition():
    candidate = _intent_with_shared_state_consumption()
    candidate["states"][1]["owner_scope"] = "target"
    candidate["skills"]["r"]["actions"][0]["timing_intent"] = "direct_hit"

    result = _partial_stage_b_semantic_diagnostics(candidate, _concept_v2())

    assert "r" in result["summary"]["validated_skill_slots"]
    assert [(issue["field_path"], issue["rule_code"]) for issue in result["field_errors"]] == [
        ("skills.r.actions[0].condition_state.id", "DAMAGE_STATE_CONDITION_EVENT_INVALID"),
    ]


@pytest.mark.parametrize("timing, expected_rule", [
    ("direct_hit", "DAMAGE_STATE_CONDITION_EVENT_INVALID"),
    ("activation", "DAMAGE_STATE_CONDITION_EVENT_INVALID"),
    ("state_consumed", "STATE_CONSUMPTION_PRECONDITION_REQUIRED"),
])
def test_partial_stage_b_keeps_local_condition_errors_when_state_table_is_incomplete(timing, expected_rule):
    candidate = _intent_with_shared_state_consumption()
    candidate["states"][0]["owner_scope"] = "target"
    damage = candidate["skills"]["r"]["actions"][0]
    damage["timing_intent"] = timing
    if timing == "state_consumed":
        damage.pop("condition_state")
    candidate["skills"]["basic_attack"]["actions"][1]["resource"]["id"] = "unbound_resource"
    result = _partial_stage_b_semantic_diagnostics(candidate, _concept_v2())
    assert {(issue["field_path"], issue["rule_code"]) for issue in result["field_errors"]} == {
        ("skills.basic_attack.actions[1].resource", "RESOURCE_REFERENCE_INVALID"),
        ("skills.r.actions[0].condition_state.id", expected_rule),
    }


@pytest.mark.parametrize("broken_dependency", ["state", "creator", None])
def test_partial_stage_b_dynamic_r_condition_requires_complete_creator_evidence(broken_dependency):
    """An R receipt can share a target mark without consuming the mark."""
    concept = _concept_v2()
    concept.resources[0].spent_by_slots.append("r")
    concept.resources[0].quantity_kind = "discrete_stack"
    candidate = _intent_with_shared_state_consumption()
    skills = candidate["skills"]
    spend = copy.deepcopy(skills["q"]["actions"][1])
    spend.update(spend_policy="ALL_AVAILABLE", receipt_ref="r_spend")
    damage = skills["r"]["actions"][0]
    damage.update(timing_intent="activation", dynamic_scaling={
        "operator": "PER_RESOURCE_SPENT",
        "receipt_ref": "r_spend",
        "coefficient_parameter_id": "per_stack",
    })
    skills["r"].update(actions=[spend, damage], activation_cost_mode="RESOURCE")
    # E is the only creator of the timed target mark in this fixture.
    skills["support"]["actions"].pop()
    if broken_dependency == "state":
        candidate["states"][0]["owner_scope"] = "target"
    elif broken_dependency == "creator":
        skills["e"]["actions"][2]["unit"] = "percent_atk"

    result = _partial_stage_b_semantic_diagnostics(candidate, concept)
    assert result["field_errors"] == []


def test_partial_stage_b_diagnostics_marks_unrecognized_response_as_incomplete():
    diagnostics = _partial_stage_b_semantic_diagnostics(
        {"schema_version": "unknown_stage_b_version", "skills": {"e": {}}},
        _concept_v2(),
    )

    assert diagnostics is not None
    assert diagnostics["field_errors"] == []
    assert diagnostics["summary"]["status"] == "UNAVAILABLE"
    assert diagnostics["summary"]["source"] == "UNSUPPORTED_TYPED_RESPONSE_VERSION"
    assert diagnostics["summary"]["incomplete_reasons"]


def _live_stage_b_failure_shape(*, kind_note=""):
    """Copy the saved response's field shapes into the synthetic SkillKit."""
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    damage = candidate["skills"]["basic_attack"]["actions"][0]
    assert damage["kind"] == "damage"
    damage["kind_note"] = kind_note
    q = candidate["skills"]["q"]
    q["actions"] = [
        {
            "kind": "damage", "unit": "percent_atk", "target": "all_enemies",
            "timing_intent": timing, "trigger_text": trigger, "detail": trigger,
        }
        for timing, trigger in [
            ("first_axis_beat", "第一拍的独立弹道"),
            ("second_axis_beat", "第二拍的独立折返弹道"),
        ]
    ]
    return candidate


def test_live_stage_b_reports_wire_path_and_q_timing_even_with_other_schema_errors():
    concept = _concept_v2()
    candidate = _live_stage_b_failure_shape(kind_note="有内容的设计备注" * 12)
    candidate["skills"]["q"]["numeric_fields"].append("axis_duration_seconds")
    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIntentIRV1.model_validate(candidate)
    errors = _safe_validation_field_errors(raised.value, candidate)
    errors.extend(_partial_stage_b_semantic_diagnostics(candidate, concept)["field_errors"])
    feedback = {
        item["field_path"]: item
        for item in _stage_b_intent_field_repair_feedback(candidate, errors, concept)
    }
    note = feedback["skills.basic_attack.actions[0].kind_note"]
    assert note["rule_code"] == "FIELD_NOT_ALLOWED"
    assert "detail" in note["allowed_fields"] and "kind_note" not in note["allowed_fields"]
    for index, timing in enumerate(("first_axis_beat", "second_axis_beat")):
        item = feedback[f"skills.q.actions[{index}].timing_intent"]
        assert item["rule_code"] == "ACTION_EVENT_UNSUPPORTED"
        assert item["actual_value"] == timing
        assert "direct_hit" in {row["timing_intent"] for row in item["allowed_timing_combinations"]}
        assert timing not in {row["timing_intent"] for row in item["allowed_timing_combinations"]}
        assert "skills.q.modes" in item["timing_guidance"]


def test_v6_live_stage_b_repair_preserves_unmapped_q_beats(tmp_path):
    concept = _concept_v2()
    raw = _live_stage_b_failure_shape()
    repaired = copy.deepcopy(raw)
    repaired["skills"]["basic_attack"]["actions"][0].pop("kind_note")
    for action in repaired["skills"]["q"]["actions"]:
        action.update(timing_intent=None, runtime_gap="独立 Q 双拍需要可观测的弹道时序。")
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(repaired), concept)
    provider = FakeProvider([
        (json.dumps(value, ensure_ascii=False), "stop") for value in (
            concept.model_dump(mode="json"), raw, repaired,
            _numeric(concept, mechanics).model_dump(mode="json"),
        )
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, started["run_id"])

    initial_messages = provider.requests[1]["messages"]
    assert "skills.q.modes" in initial_messages[0]["content"]
    bounded = json.loads(provider.requests[2]["messages"][-1]["content"])["bounded_stage_repair"]
    assert bounded["fixed_successful_stages"]["core_concept"] == concept.model_dump(mode="json")
    assert [item["field_path"] for item in bounded["field_repairs"]] == [
        "skills.q.actions[0].timing_intent", "skills.q.actions[1].timing_intent",
    ]
    assert bounded["original_model_output"]["skills"]["basic_attack"]["actions"][0]["kind_note"] == ""
    normalized = bounded["deterministically_normalized_candidate"]["skills"]["basic_attack"]["actions"][0]
    assert "kind_note" not in normalized
    assert result["stage_status"]["skill_mechanics"] == "SUCCEEDED", result.get("error")
    assert result["core_proposal"] == concept.model_dump(mode="json")
    q_actions = result["skill_proposal"]["skills"]["q"]["actions"]
    assert [a["machine_event"] for a in q_actions] == [None, None]
    assert [a["trigger_text"] for a in q_actions] == [a["trigger_text"] for a in raw["skills"]["q"]["actions"]]
    assert result["skill_proposal"]["mechanic_program"]["capability_gaps"]
    assert result["provider_transport_budget"]["used"] <= 6


def test_live_stage_b_repair_cannot_conflate_q_beats_with_direct_hit():
    original = _live_stage_b_failure_shape()
    repaired = copy.deepcopy(original)
    repaired["skills"]["q"]["actions"][0]["timing_intent"] = "direct_hit"
    path = "skills.q.actions[0].timing_intent"
    assert path in _repair_scope_violation_paths("skill_mechanics", original, repaired, {
        "field_errors": [{"field_path": path, "rule_code": "ACTION_EVENT_UNSUPPORTED"}],
    })


def test_live_stage_b_q_mode_still_accepts_axis_rewards():
    legal = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    q = legal["skills"]["q"]
    q["actions"].append({
        "kind": "state_apply", "state": {"namespace": "state", "id": "frost_line"},
        "state_operation": "create_if_marked_target_exists", "target": "enemy",
        "trigger_text": "Q 启动有目标标记的实验排轴", "timing_intent": "activation",
    })
    q["modes"] = [{
        "name": "测试排轴", "condition": "该模式在已有目标标记时启动排轴",
        "numeric_fields": ["axis_duration_seconds", "maximum_gap_after_first_beat_seconds"],
        "actions": _live_stage_b_failure_shape()["skills"]["q"]["actions"],
    }]
    concept = _concept_v2()
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(legal), concept)
    assert [action.machine_event for action in mechanics.skills["q"].modes[0].actions] == [
        "axis_first_beat_bonus", "axis_second_beat_bonus",
    ]
    assert any(action.machine_event == "direct_hit" for action in mechanics.skills["q"].actions)


def test_live_stage_b_reactive_damage_requires_preexisting_state_at_wire_index():
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    mark = {"namespace": "state", "id": "echo_test_mark"}
    candidate["states"].append({
        "state": mark, "name": "测试标记", "purpose": "测试条件伤害的已有状态", "lifecycle": "timed",
    })
    candidate["skills"]["e"]["modes"].append({
        "name": "测试标记模式", "condition": "选择标记模式",
        "actions": [{
            "kind": "state_apply", "state": mark, "state_operation": "create_after_direct_hit",
            "target": "enemy", "trigger_text": "E 命中时标记", "timing_intent": "direct_hit",
        }],
    })
    reactive = {
        "state": mark, "source_skill_slots": ["e", "q"], "target": "enemy", "unit": "percent_atk",
        "trigger_text": "随后命中已标记目标时结算",
    }
    candidate["skills"]["passive"]["reactive_damage"] = [reactive]
    concept = _concept_v2()
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(candidate)
    with pytest.raises(CreativeIRValidationError) as raised:
        compile_skillkit_mechanic_intent(intent, concept)
    assert tuple(raised.value.field_paths) == ("skills.passive.reactive_damage[0].state.id",)
    assert raised.value.details["issues"][0]["rule_code"] == "STATE_CREATION_ORDER_INVALID"

    # Q is a separate source from the E hit that creates the mark.
    reactive["source_skill_slots"] = ["q"]
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(candidate), concept)
    assert any(rule.event_type == "direct_hit" for rule in mechanics.mechanic_program.rules)


@pytest.mark.parametrize(("kind", "fields"), [
    ("damage", {"unit": "percent_atk"}),
    ("heal", {"unit": "flat"}),
    ("shield", {"unit": "flat"}),
    ("resource_gain", {"resource": {"namespace": "resource", "id": "echo_count"}}),
    ("resource_spend", {"resource": {"namespace": "resource", "id": "echo_count"}}),
    ("state_apply", {"state": {"namespace": "state", "id": "echo_mark"}, "state_operation": "create"}),
    ("state_consume", {"state": {"namespace": "state", "id": "echo_mark"}, "state_operation": "consume_on_direct_hit"}),
    ("state_clear", {"state": {"namespace": "state", "id": "echo_mark"}, "state_operation": "clear"}),
    ("team_followup", {}),
    ("interrupt", {}),
    ("trigger", {}),
])
def test_stage_b_round2_normalizes_only_known_blank_action_notes(kind, fields):
    action = {"kind": kind, "timing_intent": "direct_hit", "trigger_text": "实际触发", "target": "enemy", **fields}
    # The live state_apply and the old damage response used these two blank forms.
    dirty = {**action, "kind_note": None, "kind_placeholder_removed": ""}
    payload = {
        "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        "skills": {"basic_attack": {"actions": [dirty], "modes": [{"actions": [copy.deepcopy(dirty)]}]}},
    }
    normalized, operations = normalize_stage_b_response_v2(payload, _concept_v2())
    skill = normalized["skills"]["basic_attack"]
    assert skill["actions"][0] == skill["modes"][0]["actions"][0] == action
    assert len(operations) == 4
    assert payload["skills"]["basic_attack"]["actions"][0] == dirty
    TypeAdapter(SkillActionIntentIRV1).validate_python(skill["actions"][0])
    contract = stage_b_mechanic_intent_contract(_concept_v2())["action_fields"]
    assert set(action) <= set(contract["common"]) | set(contract["by_kind"][kind])


@pytest.mark.parametrize(("field", "value"), [
    ("kind_note", "分裂弹道每张牌各自保留击中资格"),
    ("kind_placeholder_removed", {"state": "echo_mark"}),
    ("kind_note", False),
    ("undocumented_marker", None),
])
def test_stage_b_round2_does_not_erase_nonempty_or_unknown_fields(field, value):
    payload = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    action = payload["skills"]["basic_attack"]["actions"][0]
    action[field] = value
    normalized, operations = normalize_stage_b_response_v2(payload, _concept_v2())
    assert normalized == payload and operations == []
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIntentIRV1.model_validate(normalized)


@pytest.mark.parametrize(("raw", "reason"), [
    ('{"skills":{}}, "mechanic_program":null}', "JSON_TRAILING_CONTENT"),
    ('{"skills":{}} {"skills":{}}', "JSON_TRAILING_CONTENT"),
    ('{"skills":{},"skills":{"q":{}}}', "JSON_DUPLICATE_KEY"),
    ('{"skills":{"q":{"target":"enemy","target":"self"}}}', "JSON_DUPLICATE_KEY"),
    ('{"skills":', "INVALID_JSON"),
    ('{"skills":{},"mechanism_notes":[NaN]}', "INVALID_JSON"),
    ('{"skills":{},"mechanism_notes":[Infinity]}', "INVALID_JSON"),
    ('{"skills":{},"mechanism_notes":[1e999]}', "INVALID_JSON"),
    ('["skills"]', "WRONG_TOP_LEVEL_TYPE"),
])
def test_stage_b_round2_requires_a_single_complete_json_object(raw, reason):
    with pytest.raises(ModelMalformedResponseError) as raised:
        LiveLLMAdapter._parse_structured_object(raw, strict_stage_b=True)
    assert raised.value.reason_code == reason


def test_stage_b_same_value_duplicates_preserve_the_first_object_and_report_paths():
    raw = (
        '{"skills":{"e":{"modes":[{"actions":[{"kind":"state_apply","kind":"state_apply",'
        '"timing_intent":null,"timing_intent":null}]}]}},'
        '"mechanism_notes":["a",true,1,1.5],"mechanism_notes":["a",true,1,1.5],'
        '"mechanic_program":{"states":[],"rules":[]},"mechanic_program":{"rules":[],"states":[]}}'
    )
    payload, paths = parse_stage_b_response(raw)
    assert paths == (
        "skills.e.modes[0].actions[0].kind", "skills.e.modes[0].actions[0].timing_intent",
        "mechanism_notes", "mechanic_program",
    )
    assert payload == LiveLLMAdapter._parse_structured_object(raw, strict_stage_b=True)
    assert payload["skills"]["e"]["modes"][0]["actions"] == [{"kind": "state_apply", "timing_intent": None}]
    assert list(payload["mechanic_program"]) == ["states", "rules"]
    assert type(payload["mechanism_notes"][-1]) is float
    assert parse_stage_b_response('{"skills":{},"skills":{},"skills":{}}') == (
        {"skills": {}}, ("skills", "skills"),
    )


@pytest.mark.parametrize(("first", "second"), [
    ("true", "1"), ("false", "0"), ("1", "1.0"), ("null", "false"),
    ('{"states":[true]}', '{"states":[1]}'), ("[1,2]", "[2,1]"),
    ("1.00000000000000000001", "1.0"),
])
def test_stage_b_duplicate_conflicts_are_type_exact_even_after_identical_repeats(first, second):
    raw = '{"skills":{"q":{"actions":[{"kind":%s,"kind":%s,"kind":%s}]}}}' % (first, first, second)
    with pytest.raises(ModelMalformedResponseError) as raised:
        LiveLLMAdapter._parse_structured_object(raw, strict_stage_b=True)
    assert raised.value.reason_code == "JSON_DUPLICATE_KEY"
    assert raised.value.stage_b_conflict_path == "skills.q.actions[0].kind"


def test_stage_b_diagnostic_paths_never_copy_arbitrary_response_keys_or_values():
    raw = '{"skills":{"private_note":{"kind":"private_text","kind":"private_text"}}}'
    assert parse_stage_b_response(raw)[1] == ("skills.unknown_field.kind",)
    with pytest.raises(ModelMalformedResponseError) as raised:
        parse_stage_b_response(raw.replace("private_text", "changed", 1))
    assert raised.value.stage_b_conflict_path == "skills.unknown_field.kind"
    assert "private" not in str(raised.value)
    assert "changed" not in str(raised.value)


def test_stage_b_duplicate_handling_uses_one_provider_call_and_keeps_the_private_original(tmp_path, caplog):
    same = '{"skills":{"q":{"target":"enemy","target":"enemy"}}}'
    conflict = same.replace("enemy", "private_value", 1)
    provider = FakeProvider([(same, "stop"), (conflict, "stop")])
    service, _ = _service(tmp_path, provider)
    run = SimpleNamespace(
        run_id="synthetic", character_id="test_striker", source_fingerprint="synthetic",
        base_kit=_base_kit(), character_context={}, brief="合成测试",
    )
    prompt = service._build_stage_b_prompt(run, _concept_v2())
    model = service.model_factory(None)
    turn = model.generate(prompt)
    assert turn.structured_output == {"skills": {"q": {"target": "enemy"}}}
    assert turn.text == same
    assert len(provider.requests) == 1
    with pytest.raises(ModelMalformedResponseError) as raised:
        model.generate(prompt)
    error = raised.value
    assert len(provider.requests) == 2
    assert error.reason_code == "JSON_DUPLICATE_KEY"
    assert error.stage_b_conflict_path == "skills.q.target"
    assert error.audit is not None
    assert error.private_raw_response == conflict
    assert "private_value" not in caplog.text
    assert "private_value" not in repr(error.audit)


def test_stage_b_round2_normalizes_only_a_complete_outer_json_fence():
    fence = chr(96) * 3
    payload = {"skills": {}, "mechanism_notes": ["备注内允许文字标记 " + fence + "json"]}
    raw = json.dumps(payload, ensure_ascii=False)
    fenced = "\n  " + fence + "JSON\r\n" + raw + "\r\n" + fence + " \n"
    assert LiveLLMAdapter._parse_structured_object(raw, strict_stage_b=True) == payload
    assert LiveLLMAdapter._parse_structured_object(fenced, strict_stage_b=True) == payload
    for wrapped in (fenced + "多余说明", "说明\n" + fenced, fenced + fenced):
        with pytest.raises(ModelMalformedResponseError):
            LiveLLMAdapter._parse_structured_object(wrapped, strict_stage_b=True)


def test_v6_round2_repair_rejects_the_real_trailing_field_shape(tmp_path):
    concept = _concept_v2()
    before = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    invalid = copy.deepcopy(before)
    invalid["skills"]["basic_attack"]["actions"][0]["unexpected_note"] = None
    repaired = copy.deepcopy(before)
    repaired["skills"]["e"]["description"] = "越界改写了 E"
    provider = FakeProvider([
        (concept.model_dump_json(), "stop"),
        (json.dumps(invalid, ensure_ascii=False), "stop"),
        (json.dumps(repaired, ensure_ascii=False) + ',"mechanic_program":null}', "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, started["run_id"])
    assert result["status"] == "FAILED"
    assert result["core_proposal"] == concept.model_dump(mode="json")
    assert result["skill_proposal"] is None
    assert result["error"]["details"]["repair_failure"]["reason_code"] == "JSON_TRAILING_CONTENT"
    assert len(provider.requests) == 3
    assert "最后一个 } 后立即结束" in provider.requests[2]["messages"][0]["content"]
    # A parsed root still cannot pass if the Repair changed unrelated design.
    assert "skills.e.description" in _repair_scope_violation_paths(
        "skill_mechanics", invalid, repaired,
        {"field_errors": [{
            "field_path": "skills.basic_attack.actions[0].unexpected_note", "rule_code": "FIELD_NOT_ALLOWED",
        }]},
    )


def test_stage_b_round2_repair_cannot_discard_a_nonempty_illegal_mechanic():
    original = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    original["skills"]["basic_attack"]["actions"][0]["projectile_window"] = "分裂弹道只在回响存续期间触发"
    repaired = copy.deepcopy(original)
    repaired["skills"]["basic_attack"]["actions"][0].pop("projectile_window")
    path = "skills.basic_attack.actions[0].projectile_window"
    details = {"field_errors": [{"field_path": path, "rule_code": "FIELD_NOT_ALLOWED"}]}
    assert _repair_scope_violation_paths("skill_mechanics", original, repaired, details) == [path]


def test_v6_round2_unparseable_initial_reply_has_no_safe_repair_baseline(tmp_path):
    concept = _concept_v2()
    provider = FakeProvider([
        (concept.model_dump_json(), "stop"),
        ('{"skills":{}} followed by prose', "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, started["run_id"])
    details = result["error"]["details"]
    assert result["status"] == "FAILED"
    assert result["core_proposal"] == concept.model_dump(mode="json")
    assert result["skill_proposal"] is None
    assert details["reason_code"] == "JSON_TRAILING_CONTENT"
    assert details["automatic_repair_reason"] == "REPAIR_SCOPE_UNVERIFIABLE"
    assert details["diagnostic_artifact_status"] == "AVAILABLE"
    assert len(provider.requests) == 2


def test_stage_b_round2_axis_without_a_real_activation_stays_a_structured_gap():
    concept = _concept_v2()
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    q = candidate["skills"]["q"]
    q["modes"] = [{
        "name": "折返两拍", "condition": "纸牌穿过回响再折返",
        "numeric_fields": ["axis_duration_seconds", "maximum_gap_after_first_beat_seconds"],
        "actions": _live_stage_b_failure_shape()["skills"]["q"]["actions"],
    }]
    with pytest.raises(CreativeIRValidationError) as raised:
        compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(candidate), concept)
    assert {i["rule_code"] for i in raised.value.details["issues"]} == {"Q_AXIS_PREREQUISITES_MISSING"}
    assert len(raised.value.field_paths) == 2
    errors = _safe_creative_ir_field_errors(raised.value, candidate)
    feedback = _stage_b_intent_field_repair_feedback(candidate, errors, concept)
    assert all("runtime_gap" in item["timing_guidance"] for item in feedback)
    assert all(
        row["consumer"] != "q_axis_mode" for item in feedback for row in item["allowed_timing_combinations"]
    )
    original = copy.deepcopy(candidate)
    q["modes"][0]["actions"][0]["timing_intent"] = "direct_hit"
    assert _repair_scope_violation_paths(
        "skill_mechanics", original, candidate, {"field_errors": errors}
    ) == [raised.value.field_paths[0]]
    for action in q["modes"][0]["actions"]:
        action.update(timing_intent=None, runtime_gap="Runtime 无法观察穿过回响后的独立折返弹道。")
    assert not _repair_scope_violation_paths(
        "skill_mechanics", original, candidate, {"field_errors": errors}
    )
    candidate["mechanism_notes"] = [f"背景说明 {i}" for i in range(17)]
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(candidate), concept)
    assert [a.machine_event for a in mechanics.skills["q"].modes[0].actions] == [None, None]
    gaps = list(mechanics.mechanic_program.capability_gaps)
    assert {g.field_path for g in gaps if g.field_path} == {
        "skills.q.modes[0].actions[0].timing_intent",
        "skills.q.modes[0].actions[1].timing_intent",
    }
    numeric = _numeric(concept, mechanics)
    numeric.constellations = [item.model_copy(update={"q_mode_overrides": []}) for item in numeric.constellations]
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    mode = kit.skills["q"].modes["折返两拍"]
    assert {effect.event for effect in mode.effects} == {"proposal_only"}


def test_stage_b_round2_keeps_unobservable_projectile_and_same_hit_state_as_proposals():
    concept = _concept_v2()
    candidate = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    basic = candidate["skills"]["basic_attack"]
    basic["actions"].append({
        "kind": "damage", "unit": "percent_atk", "target": "enemy",
        "trigger_text": "分裂纸牌独立命中", "detail": "两张分裂牌各自结算命中",
        "timing_intent": None, "runtime_gap": "运行时无独立分裂弹道命中事件。",
    })
    order_gap = {
        "gap_id": "echo_same_hit_order",
        "intent": "分裂牌命中后创建回响 State，并在同次命中读取它，结算额外伤害。",
        "missing_primitive": "SAME_HIT_STATE_CREATION_THEN_READ",
        "represented_part": "已保留普攻命中、回响状态和分裂伤害提案。",
        "unrepresented_part": "同事件内读取新建回响状态的条件伤害。",
        "affects_numeric_simulation": True,
        "requires_human_input": True,
        "recommended_extension": "需要有明确先后顺序的事件和分裂弹道证据。",
        "field_path": "skills.support.reactive_damage",
    }
    candidate["mechanic_program"] = {"capability_gaps": [order_gap]}
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(candidate), concept)
    projectile = mechanics.skills["basic_attack"].actions[-1]
    assert projectile.machine_event is None
    assert projectile.trigger_text == basic["actions"][-1]["trigger_text"]
    assert projectile.detail == basic["actions"][-1]["detail"]
    assert not mechanics.mechanic_program.rules
    retained = mechanics.mechanic_program.capability_gaps
    assert retained[0].intent == order_gap["intent"]
    assert retained[1].intent == basic["actions"][-1]["runtime_gap"]
    assert retained[1].field_path == f"skills.basic_attack.actions[{len(basic['actions']) - 1}].timing_intent"


def test_auto_repair_preserves_unrelated_mechanism_notes():
    original = _mechanics_v2().model_dump(mode="json")
    original["mechanism_notes"] = ["原始资源机制", "原始状态机制"]
    repaired = copy.deepcopy(original)
    repaired["mechanism_notes"][0] = "被改写的资源机制"

    violations = _repair_scope_violation_paths(
        "skill_mechanics",
        original,
        repaired,
        {"field_paths": ["skills.support"]},
    )

    assert "mechanism_notes[0]" in violations


def test_scope_guard_matches_pydantic_action_branch_path_and_omitted_null():
    original = _mechanics_v2().model_dump(mode="json")
    original["mechanic_program"] = None
    original["skills"]["basic_attack"]["actions"][1]["kind_note_ignored"] = ""
    repaired = copy.deepcopy(original)
    repaired.pop("mechanic_program")
    repaired["skills"]["basic_attack"]["actions"][1].pop("kind_note_ignored")

    violations = _repair_scope_violation_paths(
        "skill_mechanics",
        original,
        repaired,
        {
            "field_paths": [
                "skills.basic_attack.actions[1].resource_gain.kind_note_ignored",
            ],
        },
    )

    assert violations == []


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
    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service),
        client=("127.0.0.1", 8000),
    ) as client:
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
        assert [request["response_contract"].name for request in provider.requests] == [
            COMBAT_SKILLKIT_CONCEPT_IR_V2,
            COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
            COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        ]
    else:
        assert result["status"] == "FAILED"
        assert result["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert result["skill_proposal"] is None
        assert result["error"]["details"]["automatic_repair_status"] == "FAILED"
        assert len(provider.requests) == 3
