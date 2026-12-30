"""Regression tests for lossless Stage B normalizations and strict diagnostics."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2

from character_intelligence.combat_skillkit_creative_ir import (
    ALL_SKILL_SLOTS,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    CombatSkillKitAuthoringIRV1,
    CombatSkillKitMechanicIRV2,
    CreativeIRValidationError,
    authoring_to_mechanics,
    normalize_stage_b_response_v2,
    validate_mechanics_against_concept,
    validate_stage_b_skill_slots,
)
from web.services.combat_designer import _safe_validation_field_errors


def _stage_b_payload_with_grammar_drift() -> tuple[dict, object]:
    """Build one valid proposal with only the observed no-loss drifts injected."""

    concept = _concept_v2()
    payload = _mechanics_v2().model_dump(mode="python")
    payload["skills"]["q"]["activation_cost_mode"] = "FREE"
    payload["mechanic_program"] = {
        "schema_version": "generic_mechanic_proposal_v1",
        "states": [{
            "state_id": "sample_count",
            "state_type": "counter",
            "capacity_parameter_id": "capacity",
        }],
        "parameters": [
            {
                "parameter_id": "capacity",
                "unit": "count",
                "purpose": "bounded sample count",
                "growth_scaled": False,
                "skill_slot": "q",
            },
            {
                "parameter_id": "increment",
                "unit": "count",
                "purpose": "sample count increase",
                "growth_scaled": False,
                "skill_slot": "q",
            },
        ],
        "rules": [{
            "rule_id": "increment_after_replay",
            "event_type": "direct_hit",
            "actor_scope": "owner",
            "conditions": [
                {
                    "condition_id": "q_slot",
                    "expression": {
                        "operator": "skill_slot",
                        "expected_skill_slot": "q",
                    },
                },
                {
                    "condition_id": "replay_phase",
                    "expression": {
                        "operator": "event_parameter_compare",
                        "parameter_key": "phase",
                        "comparison": "eq",
                        "literal_value": "replay",
                    },
                },
            ],
            "operations": [{
                "operation_id": "increment_samples",
                "operation": "state_increment",
                "state_id": "sample_count",
                "amount_parameter_id": "increment",
                "direction": "increase",
            }],
        }],
        "capability_gaps": [],
        "represented_feature_ids": [],
        "feature_bindings": [],
    }
    return payload, concept


def _authoring_ir_v1_payload() -> dict:
    mechanics = _mechanics_v2().model_dump(mode="json")
    return {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": mechanics["skills"],
        "states": mechanics["states"],
        "mechanism_notes": [],
    }


def test_only_an_empty_extra_slot_placeholder_can_be_removed():
    source = {"schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
              "skills": {**_mechanics_v2().model_dump(mode="json")["skills"], "extra": None}}
    normalized, operations = normalize_stage_b_response_v2(source, _concept_v2())
    validate_stage_b_skill_slots(normalized)
    assert "extra" not in normalized["skills"] and source["skills"]["extra"] is None
    assert any(op["source_path"] == "skills.extra" for op in operations)
    for value in ({}, {"name": "another slot"}, False):
        source["skills"]["extra"] = value
        normalized, _ = normalize_stage_b_response_v2(source, _concept_v2())
        with pytest.raises(CreativeIRValidationError) as blocked:
            validate_stage_b_skill_slots(normalized)
        assert any(issue["rule_code"] == "SKILL_SLOT_UNKNOWN" for issue in blocked.value.details["issues"])


def test_stage_b_normalizer_applies_only_lossless_mechanic_field_rewrites() -> None:
    payload, concept = _stage_b_payload_with_grammar_drift()
    original = copy.deepcopy(payload)

    normalized, operations = normalize_stage_b_response_v2(payload, concept)
    proposal = CombatSkillKitMechanicIRV2.model_validate(normalized)
    validate_mechanics_against_concept(concept, proposal)

    assert payload == original
    assert proposal.skills["q"].activation_cost_mode == "RESOURCE"
    mechanic_program = proposal.mechanic_program
    assert mechanic_program is not None
    assert all(parameter.skill_slot is None for parameter in mechanic_program.parameters)
    expression = mechanic_program.rules[0].conditions[0].expression
    assert expression.actor_scope == "owner"
    string_match = mechanic_program.rules[0].conditions[1].expression
    assert string_match.operator == "event_parameter_match"
    assert string_match.comparison == "eq"
    assert string_match.expected_value == "replay"
    assert mechanic_program.rules[0].operations[0].direction is None
    assert {item["rule"] for item in operations} == {
        "DROP_NON_GROWTH_SKILL_SLOT",
        "FREE_TO_RESOURCE_FROM_STAGE_A_COST",
        "INHERIT_ENCLOSING_RULE_ACTOR_SCOPE",
        "STRING_EVENT_PARAMETER_TO_EXACT_MATCH",
        "DROP_REDUNDANT_STATE_DIRECTION",
    }


def test_authoring_ir_normalizes_saved_normal_attack_alias_and_preserves_no_r() -> None:
    payload = _authoring_ir_v1_payload()
    original_basic_attack = copy.deepcopy(payload["skills"]["basic_attack"])
    payload["skills"]["r"] = {"status": "NO_SKILL"}
    payload["skills"]["normal_attack"] = payload["skills"].pop("basic_attack")
    source = copy.deepcopy(payload)

    normalized, operations = normalize_stage_b_response_v2(payload, _concept_v2())
    validate_stage_b_skill_slots(normalized)
    authoring = CombatSkillKitAuthoringIRV1.model_validate(normalized)
    mechanics = authoring_to_mechanics(authoring)

    assert payload == source
    assert normalized["skills"]["basic_attack"] == original_basic_attack
    assert "normal_attack" not in normalized["skills"]
    assert mechanics.skills["basic_attack"].name == original_basic_attack["name"]
    assert mechanics.skills["r"].status == "NO_SKILL"
    assert [operation["rule"] for operation in operations] == ["NORMAL_ATTACK_SLOT_ALIAS"]


@pytest.mark.parametrize("r_status", ["NO_SKILL", "DEFINED"])
def test_stage_b_requires_a_valid_explicit_r_decision(r_status: str) -> None:
    payload = _authoring_ir_v1_payload()
    if r_status == "NO_SKILL":
        payload["skills"]["r"] = {"status": "NO_SKILL"}
    else:
        payload["skills"]["r"] = copy.deepcopy(payload["skills"]["q"])
        payload["skills"]["r"]["name"] = "测试 R"

    validate_stage_b_skill_slots(payload)
    authoring = CombatSkillKitAuthoringIRV1.model_validate(payload)
    assert authoring.skills["r"].status == r_status


def test_stage_b_reports_missing_required_slot_and_r_decision_paths() -> None:
    payload = _authoring_ir_v1_payload()
    payload["skills"].pop("support")
    payload["skills"].pop("r")

    with pytest.raises(CreativeIRValidationError) as raised:
        validate_stage_b_skill_slots(payload)

    assert raised.value.reason_code == "STAGE_B_SKILL_SLOT_CONTRACT_INVALID"
    assert raised.value.field_paths == ("skills.support", "skills.r")
    assert [issue["rule_code"] for issue in raised.value.details["issues"]] == [
        "SKILL_SLOT_REQUIRED",
        "OPTIONAL_R_DECISION_REQUIRED",
    ]


@pytest.mark.parametrize(
    ("mutate", "expected_path", "expected_type"),
    [
        (lambda payload: payload.update(skills=[]), "skills", "array"),
        (lambda payload: payload["skills"].update(support="not-an-object"), "skills.support", "string"),
        (lambda payload: payload["skills"].update(r={"status": "UNKNOWN"}), "skills.r.status", "string"),
    ],
)
def test_stage_b_reports_slot_shape_errors_at_field_paths(mutate, expected_path: str, expected_type: str) -> None:
    payload = _authoring_ir_v1_payload()
    mutate(payload)

    with pytest.raises(CreativeIRValidationError) as raised:
        validate_stage_b_skill_slots(payload)

    assert expected_path in raised.value.field_paths
    issue = next(item for item in raised.value.details["issues"] if item["field_path"] == expected_path)
    assert issue["actual_type"] == expected_type


def test_stage_b_schema_enumerates_canonical_skill_slot_keys() -> None:
    schema = CombatSkillKitAuthoringIRV1.model_json_schema()

    assert schema["properties"]["skills"]["propertyNames"]["enum"] == list(ALL_SKILL_SLOTS)


def test_reference_validation_keeps_event_and_resource_direction_failures_precise() -> None:
    payload = _authoring_ir_v1_payload()
    gain = copy.deepcopy(payload["skills"]["basic_attack"]["actions"][1])
    gain["machine_event"] = "next_actor_legal_direct_hit"
    payload["skills"]["passive"]["actions"] = [gain]
    payload["skills"]["e"]["actions"][0]["machine_event"] = "on_use"
    mechanics = authoring_to_mechanics(CombatSkillKitAuthoringIRV1.model_validate(payload))

    with pytest.raises(CreativeIRValidationError) as raised:
        validate_mechanics_against_concept(_concept_v2(), mechanics)

    issues = {(issue["field_path"], issue["rule_code"]) for issue in raised.value.details["issues"]}
    assert ("skills.passive.actions[0].machine_event", "ACTION_EVENT_UNSUPPORTED") in issues
    assert ("skills.passive.actions[0].kind", "RESOURCE_DIRECTION_CONFLICT") in issues
    assert ("skills.e.actions[0].machine_event", "ACTION_EVENT_UNSUPPORTED") in issues


def test_numeric_looking_event_string_remains_an_exact_string_match() -> None:
    payload, concept = _stage_b_payload_with_grammar_drift()
    expression = payload["mechanic_program"]["rules"][0]["conditions"][1]["expression"]
    expression["literal_value"] = "3"

    normalized, operations = normalize_stage_b_response_v2(payload, concept)

    match = normalized["mechanic_program"]["rules"][0]["conditions"][1]["expression"]
    assert match["operator"] == "event_parameter_match"
    assert match["comparison"] == "eq"
    assert match["expected_value"] == "3"
    assert not any(item["rule"] == "NUMERIC_STRING_TO_NUMBER" for item in operations)


def test_defined_support_without_a_mechanic_stays_a_hard_failure() -> None:
    payload = _mechanics_v2().model_dump(mode="python")
    payload["skills"]["support"]["actions"] = []
    payload["skills"]["support"]["modes"] = []

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    errors = _safe_validation_field_errors(raised.value, payload)
    support_error = next(item for item in errors if item["field_path"] == "skills.support")
    assert support_error["rule_code"] == "DEFINED_SKILL_MECHANIC_REQUIRED"
    assert support_error["missing_fields"] == "actions_or_modes"
    assert support_error["repairability"] == "MANUAL_REVIEW_REQUIRED"


def test_nested_operation_and_effect_diagnostics_identify_missing_operands() -> None:
    """Preserve precise errors for the observed Stage B operation/effect shapes."""

    payload, _ = _stage_b_payload_with_grammar_drift()
    rule = payload["mechanic_program"]["rules"][0]
    rule["operations"] = [
        {"operation_id": "create", "operation": "state_create", "state_id": "sample_count"},
        {"operation_id": "read", "operation": "sequence_read", "state_id": "sample_count", "output_key": "samples"},
        {
            "operation_id": "emit",
            "operation": "emit_effect",
            "effect": {
                "effect_id": "damage",
                "effect_type": "additional_damage",
                "target": "target",
                "unit": "percent_atk",
            },
        },
    ]

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    errors = {item["field_path"]: item for item in _safe_validation_field_errors(raised.value, payload)}
    prefix = "mechanic_program.rules[0].operations"
    assert errors[f"{prefix}[0]"]["rule_code"] == "OPERATION_REQUIRED_OPERAND_MISSING"
    assert errors[f"{prefix}[0]"]["missing_fields"] == "source_field"
    assert errors[f"{prefix}[1]"]["rule_code"] == "OPERATION_REQUIRED_OPERAND_MISSING"
    assert errors[f"{prefix}[1]"]["missing_fields"] == "amount_parameter_id"
    assert errors[f"{prefix}[2].effect"]["rule_code"] == "EFFECT_NUMERIC_OPERAND_REQUIRED"
    assert errors[f"{prefix}[2].effect"]["missing_fields"] == "amount_parameter_id"


def test_q_mode_accepts_four_actions_within_the_total_stage_b_cap() -> None:
    payload = _mechanics_v2(severine=True).model_dump(mode="python")
    second_mode_actions = payload["skills"]["q"]["modes"][1]["actions"]
    assert len(second_mode_actions) <= 4
    while len(second_mode_actions) < 4:
        second_mode_actions.append(copy.deepcopy(second_mode_actions[-1]))

    proposal = CombatSkillKitMechanicIRV2.model_validate(payload)

    assert len(proposal.skills["q"].modes[1].actions) == 4


def test_q_mode_diagnostics_report_actual_and_allowed_action_counts() -> None:
    payload = _mechanics_v2(severine=True).model_dump(mode="python")
    actions = payload["skills"]["q"]["modes"][1]["actions"]
    while len(actions) < 5:
        actions.append(copy.deepcopy(actions[-1]))

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    errors = _safe_validation_field_errors(raised.value, payload)
    action_error = next(
        item for item in errors
        if item["field_path"] == "skills.q.modes[1].actions"
    )
    assert action_error["rule_code"] == "COLLECTION_LIMIT_EXCEEDED"
    assert action_error["actual_count"] == "5"
    assert action_error["maximum_count"] == "4"


def test_nested_condition_and_operation_errors_name_required_and_extra_fields() -> None:
    payload, _concept = _stage_b_payload_with_grammar_drift()
    payload["skills"]["q"]["activation_cost_mode"] = "COOLDOWN"
    program = payload["mechanic_program"]
    for parameter in program["parameters"]:
        parameter.pop("skill_slot")
    program["rules"][0]["conditions"][0]["expression"].pop("actor_scope", None)
    string_condition = program["rules"][0]["conditions"][1]["expression"]
    string_condition["comparison"] = "gte"
    string_condition["literal_value"] = 2
    string_condition.pop("expected_value", None)

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    errors = _safe_validation_field_errors(raised.value, payload)
    condition_error = next(
        item for item in errors
        if item["field_path"] == "mechanic_program.rules[0].conditions[0].expression"
    )
    operation_error = next(
        item for item in errors
        if item["field_path"] == "mechanic_program.rules[0].operations[0]"
    )
    assert condition_error["rule_code"] == "CONDITION_REQUIRED_OPERAND_MISSING"
    assert condition_error["discriminator_member"] == "operator=skill_slot"
    assert condition_error["missing_fields"] == "actor_scope"
    assert operation_error["rule_code"] == "OPERATION_OPERAND_NOT_ALLOWED"
    assert operation_error["discriminator_member"] == "operation=state_increment"
    assert operation_error["extra_fields"] == "direction"


def test_string_in_numeric_condition_reports_exact_field_and_safe_repairability() -> None:
    payload, _concept = _stage_b_payload_with_grammar_drift()

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    errors = _safe_validation_field_errors(raised.value, payload)
    literal_error = next(
        item for item in errors
        if item["field_path"]
        == "mechanic_program.rules[0].conditions[1].expression.literal_value"
    )
    assert literal_error["rule_code"] == "NUMERIC_CONDITION_LITERAL_TYPE_INVALID"
    assert literal_error["expected_type"] == "数字"
    assert literal_error["actual_type"] == "string"
    assert literal_error["discriminator_member"] == "operator=event_parameter_compare"
    assert literal_error["repairability"] == "DETERMINISTIC_NORMALIZATION_AVAILABLE"
    assert literal_error["automatic_repair"] == "AVAILABLE"


def test_shared_feature_operation_requires_distinct_acceptance_ids() -> None:
    payload = _mechanics_v2().model_dump(mode="python")
    payload["mechanic_program"] = {
        "schema_version": "generic_mechanic_proposal_v1",
        "states": [{"state_id": "marked", "state_type": "boolean"}],
        "parameters": [],
        "rules": [{
            "rule_id": "clear_mark",
            "event_type": "direct_hit",
            "operations": [{
                "operation_id": "clear",
                "operation": "state_clear",
                "state_id": "marked",
            }],
        }],
        "capability_gaps": [],
        "represented_feature_ids": [],
        "feature_bindings": [
            {
                "feature_id": "state_lifecycle",
                "rule_id": "clear_mark",
                "operation_ids": ["clear"],
            },
            {
                "feature_id": "explicit_reaction",
                "rule_id": "clear_mark",
                "operation_ids": ["clear"],
            },
        ],
    }

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    diagnostics = _safe_validation_field_errors(raised.value, payload)
    duplicate_errors = [
        item for item in diagnostics
        if item["rule_code"] == "SHARED_OPERATION_EXPECTATION_IDS_REQUIRED"
    ]
    assert len(duplicate_errors) == 1
    assert duplicate_errors[0]["related_field_paths"] == (
        "mechanic_program.feature_bindings[0].acceptance_expectation_ids,"
        "mechanic_program.feature_bindings[1].acceptance_expectation_ids"
    )
    assert "state_lifecycle" not in str(duplicate_errors)
    assert "explicit_reaction" not in str(duplicate_errors)

    bindings = payload["mechanic_program"]["feature_bindings"]
    bindings[0]["acceptance_expectation_ids"] = ["expect_state_lifecycle"]
    bindings[1]["acceptance_expectation_ids"] = ["expect_explicit_reaction"]
    proposal = CombatSkillKitMechanicIRV2.model_validate(payload)
    assert [
        binding.acceptance_expectation_ids
        for binding in proposal.mechanic_program.feature_bindings
    ] == [["expect_state_lifecycle"], ["expect_explicit_reaction"]]


def test_shared_feature_operation_rejects_reused_expectation_ids() -> None:
    payload = _mechanics_v2().model_dump(mode="python")
    payload["mechanic_program"] = {
        "schema_version": "generic_mechanic_proposal_v1",
        "states": [{"state_id": "marked", "state_type": "boolean"}],
        "parameters": [],
        "rules": [{
            "rule_id": "clear_mark",
            "event_type": "direct_hit",
            "operations": [{
                "operation_id": "clear",
                "operation": "state_clear",
                "state_id": "marked",
            }],
        }],
        "capability_gaps": [],
        "represented_feature_ids": [],
        "feature_bindings": [
            {
                "feature_id": "state_lifecycle",
                "rule_id": "clear_mark",
                "operation_ids": ["clear"],
                "acceptance_expectation_ids": ["same_expectation"],
            },
            {
                "feature_id": "explicit_reaction",
                "rule_id": "clear_mark",
                "operation_ids": ["clear"],
                "acceptance_expectation_ids": ["same_expectation"],
            },
        ],
    }

    with pytest.raises(ValidationError) as raised:
        CombatSkillKitMechanicIRV2.model_validate(payload)

    assert "SHARED_OPERATION_EXPECTATION_IDS_NOT_DISTINCT" in str(
        raised.value.errors(include_input=False, include_context=True, include_url=False)
    )
