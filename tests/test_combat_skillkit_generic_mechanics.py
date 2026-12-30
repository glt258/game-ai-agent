"""Stage B/C/D and Web simulator integration for generic mechanics."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from agents.response_contracts import response_contract_for
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIRV2,
    CombatSkillKitNumericIRV2,
    build_numeric_targets,
    compile_creative_ir_to_skillkit_v2,
    validate_mechanics_against_concept,
    validate_numeric_ir_v2,
)
from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import (
    MechanicConditionBindingV1,
    MechanicConditionV1,
    MechanicEffectV1,
    MechanicEventV1,
    MechanicFeatureBindingV1,
    MechanicOperationV1,
    MechanicParameterSpecV1,
    MechanicProgramProposalV1,
    MechanicProgramV1,
    MechanicRuleModifierV1,
    MechanicRuleV1,
    MechanicScheduleV1,
    MechanicStateSpecV1,
)
from web.services.combat_designer import simulate_combat_skillkits
from web.services.combat_world import LocalCombatWorldAdapter


def _concept() -> CombatSkillKitConceptIRV2:
    return CombatSkillKitConceptIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "combat_identity": {
            "element": "kinetic",
            "combat_profession": "assault",
            "team_role": "main_dps",
        },
        "core_mechanic": {
            "name": "Order trace",
            "rule": "Legal hits append ordered records which a later event consumes.",
            "trigger": "A legal hit occurs.",
            "payoff": "A later event emits damage from the resolved numeric target.",
            "limitation": "The record list is bounded and preserves source order.",
            "mechanic_features": ["ordered_sampling"],
        },
        "resources": [],
        "normal_rotation": ["e", "q"],
        "advanced_rotation": ["e", "e", "q"],
        "team_synergy": {
            "partner_ids": [],
            "trigger": "A later ally event arrives.",
            "effect": "The sequence can be consumed by the same generic rule program.",
            "limitation": "No external reaction is assumed.",
        },
        "design_tradeoffs": ["More records improve payoff but require explicit ordering."],
    })


def _mechanics() -> CombatSkillKitMechanicIRV2:
    generic_program = MechanicProgramProposalV1(
        states=[MechanicStateSpecV1(
            state_id="ordered_hits",
            state_type="ordered_sequence",
            capacity_parameter_id="record_cap",
        )],
        parameters=[
            MechanicParameterSpecV1(
                parameter_id="record_cap",
                unit="count",
                purpose="Maximum ordered hit records",
            ),
            MechanicParameterSpecV1(
                parameter_id="settlement_damage",
                unit="percent_atk",
                purpose="Damage emitted after the condition is met",
                growth_scaled=True,
                skill_slot="q",
            ),
        ],
        rules=[
            MechanicRuleV1(
                rule_id="record_legal_hit",
                event_type="direct_hit",
                conditions=[MechanicConditionBindingV1(
                    condition_id="owner_hit_only",
                    expression=MechanicConditionV1(
                        operator="source_actor_match",
                        actor_scope="source",
                        expected_actor_id="synthetic_role",
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="append_source_event",
                    operation="sequence_append",
                    state_id="ordered_hits",
                    source_field="event_id",
                )],
                max_triggers=8,
            ),
            MechanicRuleV1(
                rule_id="settle_ordered_hits",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="two_hits_available",
                    expression=MechanicConditionV1(
                        operator="sequence_length_compare",
                        state_id="ordered_hits",
                        comparison="gte",
                        literal_value=2,
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="consume_two_hits",
                        operation="sequence_consume",
                        state_id="ordered_hits",
                        amount_parameter_id="record_cap",
                    ),
                    MechanicOperationV1(
                        operation_id="settle_numeric_damage",
                        operation="emit_effect",
                        effect=MechanicEffectV1(
                            effect_id="ordered_settlement",
                            effect_type="additional_damage",
                            target="target",
                            amount_parameter_id="settlement_damage",
                            unit="percent_atk",
                        ),
                    ),
                ],
                max_triggers=8,
            ),
        ],
        represented_feature_ids=["ordered_sampling"],
        feature_bindings=[MechanicFeatureBindingV1(feature_id="ordered_sampling", rule_id="record_legal_hit", operation_ids=["append_source_event"])],
    )
    skills = {
        slot: {
            "status": "DEFINED",
            "name": f"Synthetic {slot}",
            "description": "Discrete action input for generic event validation.",
            "input_type": "direct_action",
            "trigger": "A legal action is used.",
            "role_in_loop": "utility",
            "activation_cost_mode": "FREE" if slot in {"e", "q"} else None,
            "actions": [{
                "kind": "trigger",
                "machine_event": "next_actor_legal_direct_hit",
                "trigger_text": "The original generic mechanic rule consumes the event.",
                "target": "self",
            }],
            "modes": [],
            "numeric_fields": [],
        }
        for slot in ("basic_attack", "passive", "e", "q", "support")
    }
    skills["r"] = {"status": "NO_SKILL"}
    return CombatSkillKitMechanicIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_SKILL_IR_V2,
        "skills": skills,
        "states": [],
        "mechanic_program": generic_program.model_dump(mode="python"),
    })


def _numeric(concept, mechanics):
    targets = build_numeric_targets(concept, mechanics)
    values = {
        target.key: (
            Decimal("90") if target.key == "mechanic_settlement_damage"
            else Decimal("2") if target.unit == "count"
            else Decimal("10")
        )
        for target in targets
    }
    constellations = []
    for index in range(1, 7):
        modifiers = []
        if index == 1:
            modifiers.append(MechanicRuleModifierV1(
                modifier_id="c1_add_settlement_damage",
                constellation_id="C1",
                rule_id="settle_ordered_hits",
                operation="add_parameter",
                parameter_id="settlement_damage",
                value=Decimal("10"),
            ))
        constellations.append({
            "id": f"C{index}",
            "name": f"C{index}",
            "effect": "Synthetic generic rule modifier test.",
            "mechanic_modifiers": modifiers,
        })
    return CombatSkillKitNumericIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
        "values": values,
        "growth_curve_overrides": [],
        "constellations": constellations,
    }), targets


def test_stage_b_schema_advertises_generic_ir_and_reads_legacy_payloads() -> None:
    """The generic Stage B extension is explicit while older proposals stay readable."""

    contract = response_contract_for(COMBAT_SKILLKIT_SKILL_IR_V2)
    assert contract.json_schema is not None
    assert "mechanic_program" in contract.json_schema["properties"]
    assert "skill_mode" in str(contract.json_schema)

    legacy_payload = _mechanics().model_dump(mode="python")
    legacy_payload.pop("mechanic_program")
    legacy = CombatSkillKitMechanicIRV2.model_validate(legacy_payload)
    assert legacy.mechanic_program is None


def test_generic_stage_b_numeric_targets_compile_into_kit_v2_and_web_trace() -> None:
    """A generic proposal keeps its rules through Stage C/D and the existing simulator."""

    concept = _concept()
    mechanics = _mechanics()
    validate_mechanics_against_concept(concept, mechanics)
    numeric, targets = _numeric(concept, mechanics)
    assert {"mechanic_record_cap", "mechanic_settlement_damage"} <= {item.key for item in targets}
    standard_curve = {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }
    validate_numeric_ir_v2(numeric, targets, standard_growth_curve=standard_curve)
    base = {
        "character_id": "synthetic_role",
        "display_name": "Synthetic role",
        "design_version": "2.0.0",
        "source_world": "synthetic_fixture",
        "source_fingerprint": "synthetic-fingerprint",
        "combat_identity": {"element": "unresolved", "combat_profession": "unresolved", "team_role": "unresolved"},
        "level_scaling": {},
        "_numeric_growth_curve_snapshot": standard_curve,
    }

    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=base)
    kit = CombatSkillKitV2.model_validate(kit.model_dump(mode="json"))

    assert kit.mechanic_program is not None
    assert kit.mechanic_program.schema_version == "generic_mechanic_program_v1"
    assert kit.mechanic_program.parameters["settlement_damage"] == Decimal("90")
    assert len(kit.mechanic_program.parameter_level_scaling["settlement_damage"]) == 15
    assert kit.validation_metadata["mechanism_execution"]["status"] == "STRUCTURED_AWAITING_TRACE"
    assert kit.validation_metadata["generic_mechanic_program"]["status"] == "STRUCTURED_AWAITING_TRACE"
    assert kit.constellations[0]["execution_status"] == "STRUCTURED_AND_CONSUMED"
    assert kit.constellations[2]["progression_modifiers"]["skill_level_bonus"] == 3

    result = simulate_combat_skillkits(
        [kit],
        [
            {"kind": "use_skill", "actor_id": "synthetic_role", "skill_id": "e", "at_ms": 0, "source_action_id": "e1"},
            {"kind": "direct_hit", "actor_id": "synthetic_role", "source_action_id": "e1", "cause_damage_id": "d1", "target_id": "enemy", "at_ms": 1, "legal": True},
            {"kind": "use_skill", "actor_id": "synthetic_role", "skill_id": "e", "at_ms": 2, "source_action_id": "e2"},
            {"kind": "direct_hit", "actor_id": "synthetic_role", "source_action_id": "e2", "cause_damage_id": "d2", "target_id": "enemy", "at_ms": 3, "legal": True},
            {"kind": "use_skill", "actor_id": "synthetic_role", "skill_id": "q", "at_ms": 4, "source_action_id": "q1"},
            {"kind": "mechanic_event", "mechanic_event_type": "object_invalidated", "at_ms": 5, "mechanic_parameters": {"object_id": "target_1"}},
        ],
        team_rules={"support_meter_cap": 100, "support_meter_cost": 0},
        initial_active_actor_id="synthetic_role",
        initial_support_meter=0,
        constellations={"synthetic_role": 1},
    )

    generic_trace = result["generic_mechanic"]["traces_by_actor"]["synthetic_role"]
    assert generic_trace["status"] == "EXECUTED"
    assert [item["amount"] for item in generic_trace["effects"]] == [100]
    modification = generic_trace["constellation_modifications"][0]
    assert modification["before"]["base"] == "90"
    assert modification["after"]["base"] == "100"
    original_curve = kit.mechanic_program.parameter_level_scaling["settlement_damage"]
    assert [Decimal(value) for value in modification["before"]["level_scaling"]] == original_curve
    assert [Decimal(value) for value in modification["after"]["level_scaling"]] == [value + 10 for value in original_curve]
    assert result["status"] == "COMPLETED_WITH_SCENARIO_INPUTS"
    assert generic_trace["events"][-1]["event_type"] == "object_invalidated"
    assert generic_trace["events"][-1]["provenance_status"] == "scenario_only"


def test_missing_generic_feature_remains_structured_not_executable() -> None:
    """The new IR does not mark an unrepresented Stage A feature as validated."""

    concept = _concept().model_copy(
        update={"core_mechanic": _concept().core_mechanic.model_copy(update={"mechanic_features": ["ordered_sampling", "offbeat_timing", "temporal_resonance"]})}
    )
    mechanics = _mechanics()
    proposal = mechanics.mechanic_program.model_copy(update={"represented_feature_ids": ["ordered_sampling"]})
    mechanics = mechanics.model_copy(update={"mechanic_program": proposal})

    validate_mechanics_against_concept(concept, mechanics)
    numeric, _targets = _numeric(concept, mechanics)
    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        numeric,
        base_kit={
            "character_id": "synthetic_role",
            "display_name": "Synthetic role",
            "design_version": "2.0.0",
            "source_world": "synthetic_fixture",
            "source_fingerprint": "synthetic-fingerprint",
            "combat_identity": {"element": "unresolved", "combat_profession": "unresolved", "team_role": "unresolved"},
            "level_scaling": {},
            "_numeric_growth_curve_snapshot": {
                "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
                "factors": ["1"] * 15,
            },
        },
    )

    assert kit.validation_metadata["mechanism_execution"]["status"] == "STRUCTURED_NOT_EXECUTABLE"
    summary = kit.validation_metadata["mechanism_execution"]
    assert summary["unsupported_features"] == ["offbeat_timing", "temporal_resonance"]
    assert len(summary["capability_gaps"]) == 2
    assert all(gap["requires_human_input"] for gap in summary["capability_gaps"])


def _role_event(event_id, event_type, at_ms, actor_id, *, slot=None, action_id=None, target_id="enemy", damage_id=None, parameters=None, sequence=0):
    return MechanicEventV1(
        event_id=event_id,
        event_type=event_type,
        at_ms=at_ms,
        source={
            "actor_id": actor_id,
            "skill_slot": slot,
            "source_action_id": action_id,
            "target_id": target_id,
            "cause_damage_id": damage_id,
        },
        parameters=parameters or {},
        sequence=sequence,
    )


def test_existing_role_patterns_run_on_the_same_generic_interpreter() -> None:
    """Three existing role patterns use only IDs and data; the interpreter has no role branches."""

    protagonist_id = "player_defined_protagonist"
    protagonist = MechanicProgramV1(
        owner_actor_id=protagonist_id,
        parameters={
            "charge_cap": 2,
            "one_charge": 1,
            "seam_time": 5000,
            "followup_damage": 80,
        },
        parameter_units={
            "charge_cap": "count",
            "one_charge": "count",
            "seam_time": "milliseconds",
            "followup_damage": "percent_atk",
        },
        states=[
            MechanicStateSpecV1(
                state_id="e_charges",
                owner_scope="owner",
                state_type="counter",
                capacity_parameter_id="charge_cap",
            ),
            MechanicStateSpecV1(
                state_id="seam",
                owner_scope="owner",
                state_type="qualification",
                lifecycle="timed",
                duration_parameter_id="seam_time",
            ),
        ],
        rules=[
            MechanicRuleV1(
                rule_id="first_e",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="owner_e_without_charge_state",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(
                                operator="source_actor_match",
                                actor_scope="source",
                                expected_actor_id="owner",
                            ),
                            MechanicConditionV1(
                                operator="skill_slot",
                                expected_skill_slot="e",
                                actor_scope="source",
                            ),
                            MechanicConditionV1(
                                operator="not",
                                conditions=[MechanicConditionV1(
                                    operator="state_exists",
                                    state_id="e_charges",
                                )],
                            ),
                        ],
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="initialize_charge_counter",
                        operation="state_create",
                        state_id="e_charges",
                        source_field="event_value",
                    ),
                    MechanicOperationV1(
                        operation_id="spend_first_charge",
                        operation="state_decrement",
                        state_id="e_charges",
                        amount_parameter_id="one_charge",
                    ),
                    MechanicOperationV1(
                        operation_id="create_seam",
                        operation="state_create",
                        state_id="seam",
                        source_field="event_id",
                    ),
                ],
            ),
            MechanicRuleV1(
                rule_id="followup_e",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="owner_e_with_charge_state",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(
                                operator="source_actor_match",
                                actor_scope="source",
                                expected_actor_id="owner",
                            ),
                            MechanicConditionV1(
                                operator="skill_slot",
                                expected_skill_slot="e",
                                actor_scope="source",
                            ),
                            MechanicConditionV1(
                                operator="state_exists",
                                state_id="e_charges",
                            ),
                        ],
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="spend_followup_charge",
                        operation="state_decrement",
                        state_id="e_charges",
                        amount_parameter_id="one_charge",
                    ),
                    MechanicOperationV1(
                        operation_id="refresh_seam",
                        operation="state_refresh",
                        state_id="seam",
                    ),
                ],
            ),
            MechanicRuleV1(
                rule_id="q_consumes_seam",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="q_with_seam",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(
                                operator="source_actor_match",
                                actor_scope="source",
                                expected_actor_id="owner",
                            ),
                            MechanicConditionV1(
                                operator="skill_slot",
                                expected_skill_slot="q",
                                actor_scope="source",
                            ),
                            MechanicConditionV1(
                                operator="qualification_available",
                                state_id="seam",
                            ),
                        ],
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="consume_seam",
                        operation="qualification_consume",
                        state_id="seam",
                    ),
                    MechanicOperationV1(
                        operation_id="emit_q_followup",
                        operation="emit_effect",
                        effect=MechanicEffectV1(
                            effect_id="q_seam_followup",
                            effect_type="additional_damage",
                            target="target",
                            amount_parameter_id="followup_damage",
                            unit="percent_atk",
                        ),
                    ),
                ],
            ),
            MechanicRuleV1(
                rule_id="support_restores_e_charge",
                event_type="support_switch",
                actor_scope="other",
                conditions=[MechanicConditionBindingV1(
                    condition_id="charge_state_exists",
                    expression=MechanicConditionV1(
                        operator="state_exists",
                        state_id="e_charges",
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="restore_charge",
                    operation="state_increment",
                    state_id="e_charges",
                    amount_parameter_id="one_charge",
                )],
            ),
        ],
    )
    protagonist_result = interpret_mechanic_program(protagonist, [
        _role_event("e_1", "skill_used", 0, protagonist_id, slot="e", action_id="e1", parameters={"value": 2}),
        _role_event("e_2", "skill_used", 350, protagonist_id, slot="e", action_id="e2"),
        _role_event("q", "skill_used", 700, protagonist_id, slot="q", action_id="q1"),
        _role_event("support", "support_switch", 800, "ally", slot="support", action_id="support1"),
    ])
    assert protagonist_result["states"]["e_charges"]["value"] == 1
    assert protagonist_result["states"]["seam"]["available"] is False
    assert [item["amount"] for item in protagonist_result["effects"]] == [80]

    severine_id = "test_support"
    severine = MechanicProgramV1(
        owner_actor_id=severine_id,
        parameters={"window": 6000, "gap": 1500, "damage": 50},
        parameter_units={"window": "milliseconds", "gap": "milliseconds", "damage": "percent_atk"},
        states=[MechanicStateSpecV1(
            state_id="axis_window",
                owner_scope="owner",
            state_type="window",
            lifecycle="timed",
            duration_parameter_id="window",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="start_second_beat_window",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="owner_q_first_beat",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(operator="source_actor_match", actor_scope="source", expected_actor_id="owner"),
                            MechanicConditionV1(operator="skill_slot", actor_scope="source", expected_skill_slot="q"),
                        ],
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="create_axis_window",
                    operation="state_create",
                    state_id="axis_window",
                    source_field="event_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="resolve_second_beat",
                event_type="direct_hit",
                conditions=[MechanicConditionBindingV1(
                    condition_id="targeted_second_beat_in_window",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(operator="state_exists", state_id="axis_window"),
                            MechanicConditionV1(
                                operator="event_order",
                                earlier_event_type="skill_used",
                                later_event_type="direct_hit",
                                maximum_gap_parameter_id="gap",
                            ),
                        ],
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="emit_second_beat",
                    operation="emit_effect",
                    effect=MechanicEffectV1(
                        effect_id="second_beat_damage",
                        effect_type="additional_damage",
                        target="target",
                        amount_parameter_id="damage",
                        unit="percent_atk",
                    ),
                )],
            ),
        ],
        constellation_modifiers=[MechanicRuleModifierV1(
            modifier_id="c1_steady_gap_extension",
            constellation_id="C1",
            rule_id="resolve_second_beat",
            operation="add_parameter",
            parameter_id="gap",
            value=Decimal("1500"),
        )],
    )
    severine_late_events = [
        _role_event("q_first", "skill_used", 0, severine_id, slot="q", action_id="q1"),
        _role_event("second_beat", "direct_hit", 2500, severine_id, slot="q", action_id="q1", damage_id="q_damage"),
    ]
    base_axis = interpret_mechanic_program(severine, severine_late_events, active_constellation_level=0)
    c1_axis = interpret_mechanic_program(severine, severine_late_events, active_constellation_level=1)
    assert base_axis["effects"] == []
    assert [item["amount"] for item in c1_axis["effects"]] == [50]

    mahiru_id = "test_striker"
    mahiru = MechanicProgramV1(
        owner_actor_id=mahiru_id,
        parameters={"sample_cap": 3, "offbeat_threshold": 100, "delay": 50, "damage": 60},
        parameter_units={
            "sample_cap": "count",
            "offbeat_threshold": "milliseconds",
            "delay": "milliseconds",
            "damage": "percent_atk",
        },
        states=[MechanicStateSpecV1(
            state_id="ordered_samples",
            state_type="ordered_sequence",
            capacity_parameter_id="sample_cap",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="append_legal_sample",
                event_type="direct_hit",
                conditions=[MechanicConditionBindingV1(
                    condition_id="sample_from_owner_e",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(operator="source_actor_match", actor_scope="source", expected_actor_id="owner"),
                            MechanicConditionV1(
                                operator="any",
                                conditions=[
                                    MechanicConditionV1(operator="skill_slot", actor_scope="source", expected_skill_slot="e"),
                                    MechanicConditionV1(operator="skill_slot", actor_scope="source", expected_skill_slot="basic_attack"),
                                ],
                            ),
                        ],
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="append_sample_record",
                    operation="sequence_append",
                    state_id="ordered_samples",
                    source_field="source_action_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="schedule_offbeat_q",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="ordered_samples_and_offbeat",
                    expression=MechanicConditionV1(
                        operator="all",
                        conditions=[
                            MechanicConditionV1(operator="skill_slot", actor_scope="source", expected_skill_slot="q"),
                            MechanicConditionV1(
                                operator="sequence_length_compare",
                                state_id="ordered_samples",
                                comparison="gte",
                                literal_value=2,
                            ),
                            MechanicConditionV1(
                                operator="event_parameter_compare",
                                parameter_key="offbeat_ms",
                                comparison="gte",
                                parameter_id="offbeat_threshold",
                            ),
                        ],
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="queue_delayed_settlement",
                        operation="schedule_effect",
                        schedule=MechanicScheduleV1(
                            schedule_id="offbeat_settlement",
                            mode="relative_delay",
                            delay_parameter_id="delay",
                            cancel_on_event_types=["target_invalidated"],
                            effect=MechanicEffectV1(
                                effect_id="offbeat_damage",
                                effect_type="additional_damage",
                                target="target",
                                amount_parameter_id="damage",
                                unit="percent_atk",
                            ),
                        ),
                    ),
                    MechanicOperationV1(
                        operation_id="consume_ordered_samples",
                        operation="sequence_consume",
                        state_id="ordered_samples",
                    ),
                ],
            ),
        ],
    )
    mahiru_events = [
        _role_event("basic_sample", "direct_hit", 0, mahiru_id, slot="basic_attack", action_id="n1"),
        _role_event("e_sample", "direct_hit", 10, mahiru_id, slot="e", action_id="e1"),
        _role_event("offbeat_q", "skill_used", 20, mahiru_id, slot="q", action_id="q1", parameters={"offbeat_ms": 120}),
    ]
    delayed = interpret_mechanic_program(mahiru, mahiru_events)
    cancelled = interpret_mechanic_program(mahiru, [
        *mahiru_events,
        _role_event("target_lost", "target_invalidated", 40, mahiru_id, slot=None, action_id=None),
    ])
    assert [item["amount"] for item in delayed["effects"]] == [60], delayed["events"]
    assert delayed["effects"][0]["at_ms"] == 70
    assert cancelled["effects"] == []


def test_synthetic_role_profiles_feed_the_generic_web_simulator_read_only(tmp_path) -> None:
    """Equivalent actor/mode coverage from synthetic profiles, without local Canon."""
    import yaml
    from synthetic_combat_world import build_synthetic_combat_world

    data_root = build_synthetic_combat_world(tmp_path / "profile-world")
    registry_path = data_root / "characters/characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    striker = next(item for item in registry["characters"] if item["id"] == "test_striker")
    striker["combat"].pop("skills")
    striker["combat"].pop("progression")
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")

    character_registry = data_root / "characters" / "characters.yaml"
    protagonist_record = data_root / "characters" / "player_protagonist.yaml"
    before = {
        path: sha256(path.read_bytes()).hexdigest()
        for path in (character_registry, protagonist_record)
    }
    adapter = LocalCombatWorldAdapter(root=data_root)
    protagonist = adapter.get_character("player_defined_protagonist")
    severine = adapter.get_character("test_support")
    mahiru = adapter.get_character("test_striker")

    assert protagonist.character_id == "player_defined_protagonist"
    assert protagonist.kit["skills"]["e"]["charges"] == 2
    assert protagonist.kit["skills"]["r"]["status"] == "NO_SKILL"
    assert severine.display_name == "合成节奏师"
    assert set(severine.kit["skills"]["q"]["modes"]) == {"tap", "hold"}
    assert mahiru.display_name == "合成突击手"
    assert all(skill["status"] == "UNRESOLVED" for slot, skill in mahiru.kit["skills"].items() if slot != "r")

    damage = MechanicEffectV1(
        effect_id="generic_role_probe",
        effect_type="additional_damage",
        target="target",
        amount_parameter_id="probe_damage",
        unit="percent_atk",
    )

    def attach_probe(kit_dict, expected_mode_id=None):
        conditions = []
        if expected_mode_id is not None:
            conditions.append(MechanicConditionBindingV1(
                condition_id="selected_mode_only",
                expression=MechanicConditionV1(
                    operator="skill_mode",
                    actor_scope="source",
                    expected_mode_id=expected_mode_id,
                ),
            ))
        program = MechanicProgramV1(
            owner_actor_id=kit_dict["character_id"],
            parameters={"probe_damage": 1},
            parameter_units={"probe_damage": "percent_atk"},
            rules=[MechanicRuleV1(
                rule_id="trace_accepted_skill",
                event_type="skill_used",
                conditions=conditions,
                operations=[MechanicOperationV1(
                    operation_id="emit_probe",
                    operation="emit_effect",
                    effect=damage,
                )],
                max_triggers=8,
            )],
        )
        payload = dict(kit_dict)
        payload["mechanic_program"] = program.model_dump(mode="json")
        return CombatSkillKitV2.model_validate(payload)

    for role, slot in ((protagonist, "e"), (severine, "q")):
        mode = "tap" if slot == "q" else None
        kit = attach_probe(role.kit, expected_mode_id=mode)
        events = [
            {
                "kind": "use_skill",
                "actor_id": kit.character_id,
                "skill_id": slot,
                "mode": mode,
                "source_action_id": f"{slot}_action",
                "target_id": "generic_probe_target",
                "at_ms": 0,
            },
        ]
        result = simulate_combat_skillkits(
            [kit],
            events,
            team_rules={"support_meter_cap": 100, "support_meter_cost": 0},
            initial_active_actor_id=kit.character_id,
            initial_support_meter=0,
            constellations={kit.character_id: 0},
        )
        trace = result["generic_mechanic"]["traces_by_actor"][kit.character_id]
        assert trace["status"] == "EXECUTED"
        assert trace["events"][0]["provenance_status"] == "simulator_accepted"
        assert trace["events"][0]["source"]["skill_mode_id"] == mode
        assert trace["effects"][0]["amount"] == 1

        if slot == "q":
            hold_result = simulate_combat_skillkits(
                [kit],
                [{
                    "kind": "use_skill",
                    "actor_id": kit.character_id,
                    "skill_id": slot,
                    "mode": "hold",
                    "source_action_id": "q_hold_action",
                    "target_id": "generic_probe_target",
                    "at_ms": 0,
                }],
                team_rules={"support_meter_cap": 100, "support_meter_cost": 0},
                initial_active_actor_id=kit.character_id,
                initial_support_meter=0,
                constellations={kit.character_id: 0},
            )
            hold_trace = hold_result["generic_mechanic"]["traces_by_actor"][kit.character_id]
            assert hold_trace["events"][0]["source"]["skill_mode_id"] == "hold"
            assert hold_trace["effects"] == []

    after = {
        path: sha256(path.read_bytes()).hexdigest()
        for path in (character_registry, protagonist_record)
    }
    assert before == after

