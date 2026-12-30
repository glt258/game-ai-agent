"""Evidence-based recovery must preserve valid actions, targets and unresolved intent."""

import copy

import pytest
from pydantic import ValidationError
from test_combat_dynamic_resource_scaling_v1 import _concept, _stage_b_intent_payload

from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitMechanicIntentIRV1,
    build_numeric_targets,
    compile_skillkit_mechanic_intent,
    normalize_stage_b_response_v2,
    validate_mechanics_against_concept,
)
from web.services.combat_designer import _repair_scope_violation_paths


@pytest.mark.parametrize("program_absent", [True, False])
def test_missing_program_recovers_only_the_declared_receipt_parameter(program_absent):
    concept = _concept()
    resource = concept.resources[0].model_copy(update={"spent_by_slots": ["r"]})
    concept = concept.model_copy(update={"resources": [resource]})
    source = _stage_b_intent_payload(concept)
    # R is allowed to settle the damage at activation, after the same-use spend.
    skills = source["skills"]
    skills["r"] = copy.deepcopy(skills["e"])
    skills["r"]["actions"][1]["timing_intent"] = "activation"
    skills["e"] = copy.deepcopy(skills["q"])
    if program_absent:
        source.pop("mechanic_program")
    else:
        source["mechanic_program"] = None
    original = copy.deepcopy(source)

    normalized, operations = normalize_stage_b_response_v2(source, concept)

    assert source == original
    assert normalized["skills"] == original["skills"]
    assert [item["rule"] for item in operations] == ["DECLARE_RECEIPT_PARAMETER"]
    assert operations[0]["source_path"] == "skills.r.actions[1].dynamic_scaling.coefficient_parameter_id"
    assert normalize_stage_b_response_v2(normalized, concept) == (normalized, [])
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(normalized)
    mechanics = compile_skillkit_mechanic_intent(intent, concept)
    validate_mechanics_against_concept(concept, mechanics)
    targets = [item for item in build_numeric_targets(concept, mechanics) if item.unit == "percent_atk_per_resource"]
    assert [item.key for item in targets] == ["mechanic_e_per_frost"]
    assert len(normalized["mechanic_program"]["parameters"]) == 1
    assert "value" not in normalized["mechanic_program"]["parameters"][0]


def test_dynamic_parameter_recovery_preserves_existing_targets_and_shared_receipts():
    concept = _concept()
    source = _stage_b_intent_payload(concept)
    actions = source["skills"]["e"]["actions"]
    actions[0]["minimum_spent_parameter_id"] = "required_stacks"
    actions.append(copy.deepcopy(actions[1]))
    source["mechanic_program"]["parameters"].pop(0)
    original = copy.deepcopy(source["mechanic_program"]["parameters"])

    normalized, operations = normalize_stage_b_response_v2(source, concept)

    parameters = normalized["mechanic_program"]["parameters"]
    assert parameters[:-2] == original
    assert [(item["parameter_id"], item["unit"]) for item in parameters[-2:]] == [
        ("required_stacks", "resource_units"), ("e_per_frost", "percent_atk_per_resource"),
    ]
    assert len(operations) == 2
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(normalized)
    validate_mechanics_against_concept(concept, compile_skillkit_mechanic_intent(intent, concept))


@pytest.mark.parametrize("case", [
    "opt_out", "unknown_receipt", "cross_skill", "cross_mode", "multiple_producers",
    "reversed_order", "continuous", "unassigned", "wrong_unit", "conflicting_units",
    "wrong_event", "wrong_spend", "wrong_operator", "missing_outer_version",
])
def test_dynamic_parameter_recovery_requires_unambiguous_local_receipt_evidence(case):
    concept = _concept()
    source = _stage_b_intent_payload(concept)
    program = source["mechanic_program"]
    program["parameters"] = []
    actions = source["skills"]["e"]["actions"]
    if case == "opt_out":
        program["dynamic_resource_scaling_version"] = None
    elif case == "unknown_receipt":
        actions[1]["dynamic_scaling"]["receipt_ref"] = "other_receipt"
    elif case == "cross_skill":
        source["skills"]["q"]["actions"].append(actions.pop())
    elif case == "cross_mode":
        source["skills"]["e"]["modes"] = [{"name": "Other", "actions": [actions.pop()]}]
    elif case == "multiple_producers":
        actions.append(copy.deepcopy(actions[0]))
    elif case == "reversed_order":
        actions.reverse()
    elif case in {"continuous", "unassigned"}:
        update = {"quantity_kind": "continuous"} if case == "continuous" else {"spent_by_slots": ["q"]}
        concept = concept.model_copy(update={"resources": [concept.resources[0].model_copy(update=update)]})
    elif case == "wrong_unit":
        program["parameters"].append({"parameter_id": "e_per_frost", "unit": "ratio", "purpose": "Preserve"})
        actions[0]["minimum_spent_parameter_id"] = "required_stacks"
    elif case == "conflicting_units":
        actions[0]["minimum_spent_parameter_id"] = "e_per_frost"
    elif case == "wrong_event":
        actions[1]["timing_intent"] = "activation"
    elif case == "wrong_spend":
        actions[0]["timing_intent"] = "direct_hit"
    elif case == "wrong_operator":
        actions[1]["dynamic_scaling"]["operator"] = "unsupported"
    elif case == "missing_outer_version":
        source.pop("dynamic_resource_scaling_version")
    assert normalize_stage_b_response_v2(source, concept) == (source, [])


def test_intent_cost_and_version_repairs_are_lossless_and_idempotent():
    concept = _concept()
    source = _stage_b_intent_payload(concept)
    source["mechanic_program"].pop("dynamic_resource_scaling_version")
    source["skills"]["e"].update(activation_cost_mode="FREE", numeric_fields=["cooldown_seconds"])
    source["skills"]["q"].update(activation_cost_mode="FREE", numeric_fields=["charges"])
    original = copy.deepcopy(source)
    normalized, operations = normalize_stage_b_response_v2(source, concept)

    assert source == original
    assert normalized["skills"]["e"]["activation_cost_mode"] == "RESOURCE"
    assert normalized["skills"]["q"]["activation_cost_mode"] == "CHARGES"
    assert normalized["skills"]["e"]["actions"] == original["skills"]["e"]["actions"]
    assert normalized["skills"]["e"]["numeric_fields"] == ["cooldown_seconds"]
    assert normalized["mechanic_program"]["dynamic_resource_scaling_version"] == source["dynamic_resource_scaling_version"]
    assert {item["target_path"] for item in operations} == {
        "mechanic_program.dynamic_resource_scaling_version",
        "skills.e.activation_cost_mode", "skills.q.activation_cost_mode",
    }
    assert normalize_stage_b_response_v2(normalized, concept) == (normalized, [])
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(normalized)
    validate_mechanics_against_concept(concept, compile_skillkit_mechanic_intent(intent, concept))


def test_ambiguous_cost_unknown_resource_and_explicit_version_are_never_overwritten():
    concept = _concept()
    source = _stage_b_intent_payload(concept)
    source["mechanic_program"]["dynamic_resource_scaling_version"] = None
    source["skills"]["e"]["activation_cost_mode"] = "FREE"
    source["skills"]["e"]["actions"][0]["resource"]["id"] = "unassigned"
    source["skills"]["q"].update(activation_cost_mode="FREE", numeric_fields=["cooldown_seconds", "charges"])
    normalized, operations = normalize_stage_b_response_v2(source, concept)
    assert normalized == source and not operations
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIntentIRV1.model_validate(normalized)

    fixed = copy.deepcopy(normalized)
    fixed["skills"]["q"]["activation_cost_mode"] = "CHARGES"
    error = {"field_errors": [{"rule_code": "FREE_ACTIVATION_CONFLICT", "field_path": "skills.q"}]}
    assert not _repair_scope_violation_paths("skill_mechanics", source, fixed, error)
    fixed["skills"]["q"]["numeric_fields"].clear()
    assert "skills.q.numeric_fields" in _repair_scope_violation_paths("skill_mechanics", source, fixed, error)


def test_trigger_repairs_stay_in_mode_and_preserve_unrepresentable_conditions():
    concept = _concept()
    source = _stage_b_intent_payload(concept)
    skills = source["skills"]
    gain = skills["basic_attack"]["actions"][1]
    gain.pop("timing_intent")
    gain["trigger_text"] = "终结段命中时"
    skills["passive"]["actions"] = [{**gain, "trigger_text": "进入战斗时"}]
    support = skills["support"]["actions"]
    support.append({**gain, "trigger_text": "切入完成时"})
    mode_hit = {**skills["basic_attack"]["actions"][0], "trigger_text": "当前模式命中时"}
    in_mode = {**gain, "trigger_text": mode_hit["trigger_text"]}
    skills["e"]["modes"] = [{"actions": [mode_hit, in_mode]}]
    skills["q"]["actions"].append(copy.deepcopy(in_mode))
    recovered, _ = normalize_stage_b_response_v2(source, concept)
    result = recovered["skills"]
    assert result["e"]["modes"][0]["actions"][1]["timing_intent"] == "direct_hit"
    assert result["q"]["actions"][-1] == in_mode
    assert result["support"]["actions"][1]["timing_intent"] == "support_entry"
    for slot, index in (("basic_attack", 1), ("passive", 0)):
        action = result[slot]["actions"][index]
        assert action["runtime_gap"] and action.get("timing_intent") is None
        assert action["trigger_text"] == skills[slot]["actions"][index]["trigger_text"]
    skills["e"]["modes"][0]["actions"].append({**mode_hit, "timing_intent": "activation"})
    ambiguous, _ = normalize_stage_b_response_v2(source, concept)
    assert ambiguous["skills"]["e"]["modes"][0]["actions"][1] == in_mode


@pytest.mark.parametrize("other", [
    {"timing_intent": "direct_hit"},
    {"timing_intent": None, "runtime_gap": "独立切入事件无法映射"},
])
def test_uncertain_switch_trigger_and_unknown_skill_key_are_not_normalized(other):
    concept = _concept()
    source = _stage_b_intent_payload(concept)
    skills = source["skills"]
    support = skills["support"]["actions"]
    support[0].update(other, trigger_text="切入完成时")
    gain = copy.deepcopy(skills["basic_attack"]["actions"][1])
    gain.update(trigger_text="切入完成时", timing_intent=None)
    support.append(gain)
    skills["not_a_public_slot"] = {"activation_cost_mode": "FREE", "numeric_fields": ["charges"]}
    normalized, ops = normalize_stage_b_response_v2(source, concept)
    assert normalized == source
    assert not ops
