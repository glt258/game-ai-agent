"""Phase 6 regression: normal Stage B actions must reach the Generic Runtime."""

from test_combat_authoring_names import _authoring_response
from test_combat_designer_staged_generation import _legacy_mechanics_as_intent
from test_combat_skillkit_compact_generation import (
    _base_kit,
    _concept_v2,
    _numeric,
)

from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitMechanicIntentIRV1,
    compile_creative_ir_to_skillkit_v2,
    compile_skillkit_mechanic_intent,
)
from combat_semantics.mechanic_verification import check_expectations, verify_mechanism
from web.services.combat_designer import (
    _replay_mechanism_scenario,
    simulate_combat_skillkits,
)


def _compiled_stage_b_kit():
    """Use the accepted Stage B intent fixture and the production compiler path."""

    concept = _concept_v2()
    stage_b = CombatSkillKitMechanicIntentIRV1.model_validate(
        _legacy_mechanics_as_intent(_authoring_response())
    )
    mechanics = compile_skillkit_mechanic_intent(stage_b, concept)
    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        _numeric(concept, mechanics),
        base_kit=_base_kit(),
    )
    return concept, mechanics, kit


def _simulation(kit, events, *, expected_behaviors=None):
    actor_id = kit.character_id
    team_rules = {"resource_values": {actor_id: {}}}
    if expected_behaviors is not None:
        team_rules["expected_behaviors"] = expected_behaviors
    return simulate_combat_skillkits(
        [kit],
        events,
        team_rules=team_rules,
        initial_active_actor_id=actor_id,
        initial_support_meter=0,
        constellations={},
    )


def test_stage_b_state_and_resource_actions_execute_and_wrong_resource_is_rejected():
    """Generated typed E/Q actions settle real state/resources and reject a bad result."""

    concept, mechanics, kit = _compiled_stage_b_kit()
    actor_id = kit.character_id
    resource_id = concept.resources[0].resource_id

    assert mechanics.mechanic_program is not None
    assert mechanics.mechanic_program.rules == []
    assert kit.mechanic_program is not None
    assert kit.mechanic_program.rules, "typed E/Q actions must produce generic rules"
    runtime_gap_paths = {
        gap.get("field_path")
        for gap in kit.validation_metadata["mechanism_execution"]["capability_gaps"]
        if gap.get("field_path")
    }
    assert "skills.e.actions[3]" in runtime_gap_paths
    assert "skills.passive.actions[0]" in runtime_gap_paths

    e_state_rule = next(
        rule
        for rule in kit.mechanic_program.rules
        if rule.event_type == "direct_hit"
        and any(
            operation.effect
            and operation.effect.effect_type == "state_apply"
            and operation.effect.state_id == "frost_line"
            for operation in rule.operations
        )
    )
    e_resource_rule = next(
        rule
        for rule in kit.mechanic_program.rules
        if rule.event_type == "direct_hit"
        and any(
            binding.expression.operator == "skill_slot"
            and binding.expression.expected_skill_slot == "e"
            for binding in rule.conditions
        )
        and any(
            operation.operation == "resource_delta"
            and operation.resource_id == resource_id
            and operation.direction == "gain"
            for operation in rule.operations
        )
    )
    q_resource_rule = next(
        rule
        for rule in kit.mechanic_program.rules
        if rule.event_type == "skill_used"
        and any(
            operation.operation == "resource_delta"
            and operation.resource_id == resource_id
            and operation.direction == "spend"
            for operation in rule.operations
        )
    )
    q_consume_rule = next(
        rule
        for rule in kit.mechanic_program.rules
        if rule.event_type == "direct_hit"
        and any(
            operation.effect
            and operation.effect.effect_type == "state_consume"
            and operation.effect.state_id == "frost_line"
            for operation in rule.operations
        )
    )
    basic_resource_rule = next(
        rule
        for rule in kit.mechanic_program.rules
        if rule.event_type == "direct_hit"
        and any(
            binding.expression.operator == "skill_slot"
            and binding.expression.expected_skill_slot == "basic_attack"
            for binding in rule.conditions
        )
        and any(
            operation.operation == "resource_delta"
            and operation.resource_id == resource_id
            and operation.direction == "gain"
            for operation in rule.operations
        )
    )

    typed_feature_bindings = {
        (binding.feature_id, binding.rule_id): set(binding.operation_ids)
        for binding in kit.mechanic_program.feature_bindings
    }
    assert typed_feature_bindings[("resource_tracking", e_resource_rule.rule_id)] == {
        e_resource_rule.operations[0].operation_id
    }
    assert typed_feature_bindings[("resource_tracking", q_resource_rule.rule_id)] == {
        q_resource_rule.operations[0].operation_id
    }
    assert typed_feature_bindings[("state_lifecycle", e_state_rule.rule_id)] == {
        next(
            operation.operation_id
            for operation in e_state_rule.operations
            if operation.effect and operation.effect.state_id == "frost_line"
        )
    }
    assert typed_feature_bindings[("state_lifecycle", q_consume_rule.rule_id)] == {
        next(
            operation.operation_id
            for operation in q_consume_rule.operations
            if operation.effect and operation.effect.state_id == "frost_line"
        )
    }
    supported_feature_gaps = [
        gap
        for gap in kit.validation_metadata["mechanism_execution"]["capability_gaps"]
        if gap.get("gap_id") == "FEATURE_RULE_MAPPING_MISSING"
        and gap.get("feature_id") in {"resource_tracking", "state_lifecycle"}
    ]
    assert supported_feature_gaps == []

    # Stable IDs bind generated operations to their typed source actions.
    first_program = kit.mechanic_program.model_dump(mode="json")
    second_kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        _numeric(concept, mechanics),
        base_kit=_base_kit(),
    )
    assert [rule["rule_id"] for rule in first_program["rules"]] == [
        rule.rule_id for rule in second_kit.mechanic_program.rules
    ]
    assert [
        operation["operation_id"]
        for rule in first_program["rules"]
        for operation in rule["operations"]
    ] == [
        operation.operation_id
        for rule in second_kit.mechanic_program.rules
        for operation in rule.operations
    ]

    setup_events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": actor_id, "skill_id": "e", "source_action_id": "e_setup", "target_id": "enemy_1"},
        {"at_ms": 350, "kind": "direct_hit", "source_action_id": "e_setup", "target_id": "enemy_1", "legal": True, "cause_damage_id": "e_hit"},
    ]
    setup_expected = [
        {"expectation_id": "frost_line_created", "feature_id": "state_lifecycle", "kind": "state_exists", "reference_id": "frost_line", "actor_id": "enemy_1", "expected_value": True},
        {"expectation_id": "e_resource_gained", "feature_id": "resource_tracking", "kind": "resource_equals", "reference_id": resource_id, "expected_value": 30},
        {"expectation_id": "e_resource_rule_applied", "feature_id": "resource_tracking", "kind": "rule_applied", "reference_id": e_resource_rule.rule_id, "expected_value": 1},
    ]
    basic_events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": actor_id, "skill_id": "basic_attack", "source_action_id": "basic_setup", "target_id": "enemy_1"},
        {"at_ms": 250, "kind": "direct_hit", "source_action_id": "basic_setup", "target_id": "enemy_1", "legal": True, "cause_damage_id": "basic_hit"},
    ]
    basic_expected = [
        {"expectation_id": "basic_resource_gained", "feature_id": "resource_tracking", "kind": "resource_equals", "reference_id": resource_id, "expected_value": 30},
        {"expectation_id": "basic_resource_rule_applied", "feature_id": "resource_tracking", "kind": "rule_applied", "reference_id": basic_resource_rule.rule_id, "expected_value": 1},
    ]
    basic = _simulation(kit, basic_events, expected_behaviors=basic_expected)
    basic_trace = basic["generic_mechanic"]["traces_by_actor"][actor_id]
    assert basic_trace["resources_by_actor"][actor_id][resource_id] == 30
    assert basic_trace["execution_evidence"]["rejected_operations"] == 0
    basic_checks = check_expectations(basic_trace, basic_expected, actor_id)
    assert all(item["passed"] for item in basic_checks), basic_checks

    setup = _simulation(kit, setup_events, expected_behaviors=setup_expected)
    setup_trace = setup["generic_mechanic"]["traces_by_actor"][actor_id]
    assert setup_trace["resources_by_actor"][actor_id][resource_id] == 30
    assert "frost_line" in setup_trace["states_by_actor"]["enemy_1"]
    assert setup_trace["execution_evidence"]["rejected_operations"] == 0
    assert any(
        effect["effect_id"]
        == next(
            operation.effect.effect_id
            for operation in e_state_rule.operations
            if operation.effect and operation.effect.state_id == "frost_line"
        )
        and effect["source"]["source_action_id"] == "e_setup"
        for effect in setup_trace["effects"]
    )
    setup_checks = check_expectations(
        setup_trace,
        [
            *setup_expected,
        ],
        actor_id,
    )
    assert all(item["passed"] for item in setup_checks), setup_checks

    full_events = [
        *setup_events,
        {"at_ms": 500, "kind": "use_skill", "actor_id": actor_id, "skill_id": "q", "source_action_id": "q_payoff", "target_id": "enemy_1"},
        {"at_ms": 1050, "kind": "direct_hit", "source_action_id": "q_payoff", "target_id": "enemy_1", "legal": True, "cause_damage_id": "q_hit"},
    ]
    completion_expected = [
        {"expectation_id": "resource_spent", "feature_id": "resource_tracking", "kind": "resource_equals", "reference_id": resource_id, "expected_value": 0},
        {"expectation_id": "q_resource_rule_applied", "feature_id": "resource_tracking", "kind": "rule_applied", "reference_id": q_resource_rule.rule_id, "expected_value": 1},
        {"expectation_id": "q_state_consumed", "feature_id": "state_lifecycle", "kind": "effect_count", "reference_id": next(operation.effect.effect_id for operation in q_consume_rule.operations if operation.effect and operation.effect.state_id == "frost_line"), "expected_value": 1},
    ]
    completed = _simulation(kit, full_events, expected_behaviors=completion_expected)
    completed_trace = completed["generic_mechanic"]["traces_by_actor"][actor_id]
    assert completed_trace["resources_by_actor"][actor_id][resource_id] == 0
    assert "frost_line" not in completed_trace["states_by_actor"].get("enemy_1", {})
    assert completed_trace["execution_evidence"]["resource_changes"] == 2
    assert completed_trace["execution_evidence"]["rejected_operations"] == 0
    assert any(
        effect["effect_id"]
        == next(
            operation.effect.effect_id
            for operation in q_consume_rule.operations
            if operation.effect and operation.effect.state_id == "frost_line"
        )
        and effect["source"]["source_action_id"] == "q_payoff"
        for effect in completed_trace["effects"]
    )
    completion_checks = check_expectations(
        completed_trace,
        [
            *completion_expected,
        ],
        actor_id,
    )
    assert all(item["passed"] for item in completion_checks), completion_checks

    candidate_with_evidence = kit.model_dump(mode="json")
    candidate_with_evidence["validation_metadata"]["mechanism_scenarios"] = [
        basic["mechanism_evidence_by_actor"][actor_id],
        setup["mechanism_evidence_by_actor"][actor_id],
        completed["mechanism_evidence_by_actor"][actor_id],
    ]
    verified = verify_mechanism(
        kit.__class__.model_validate(candidate_with_evidence),
        replay=_replay_mechanism_scenario,
    )
    assert verified["scenarios"] and all(
        scenario["status"] == "PASSED" for scenario in verified["scenarios"]
    )
    assert verified["verified"] is False
    assert verified["status"] == "EXECUTABLE_WITH_GAPS"
    feature_coverage = {
        item["feature_id"]: item
        for item in verified["feature_coverage"]
    }
    assert feature_coverage["resource_tracking"]["status"] == "VERIFIED"
    assert feature_coverage["state_lifecycle"]["status"] == "VERIFIED"

    # A deliberately wrong compiled spend direction must fail the real expectation.
    corrupted_payload = kit.model_dump(mode="json")
    for rule in corrupted_payload["mechanic_program"]["rules"]:
        if rule["rule_id"] != q_resource_rule.rule_id:
            continue
        for operation in rule["operations"]:
            if operation.get("operation") == "resource_delta" and operation.get("resource_id") == resource_id:
                operation["direction"] = "gain"
    for resource_rule in corrupted_payload["skills"]["q"]["resource_rules"]:
        if resource_rule["resource_id"] == resource_id:
            resource_rule["operation"] = "gain"
    corrupted_kit = kit.__class__.model_validate(corrupted_payload)
    corrupted = _simulation(
        corrupted_kit, full_events, expected_behaviors=completion_expected
    )
    corrupted_trace = corrupted["generic_mechanic"]["traces_by_actor"][actor_id]
    negative_check = check_expectations(
        corrupted_trace,
        [{"expectation_id": "resource_spent", "kind": "resource_equals", "reference_id": resource_id, "expected_value": 0}],
        actor_id,
    )
    assert corrupted_trace["resources_by_actor"][actor_id][resource_id] != 0
    assert negative_check[0]["passed"] is False
    corrupted_with_evidence = corrupted_kit.model_dump(mode="json")
    corrupted_with_evidence["validation_metadata"]["mechanism_scenarios"] = [
        corrupted["mechanism_evidence_by_actor"][actor_id]
    ]
    negative_verification = verify_mechanism(
        corrupted_kit.__class__.model_validate(corrupted_with_evidence),
        replay=_replay_mechanism_scenario,
    )
    assert negative_verification["verified"] is False
    assert negative_verification["status"] == "EXECUTION_FAILED"

