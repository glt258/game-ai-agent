"""Contract tests for typed Resource receipts and bounded dynamic Damage.

The fixture is synthetic and isolated from Canon, Studio SQLite, and live
Providers. It protects the approved V1 path from Typed IR through the existing
Creative IR compiler into the deterministic mechanic interpreter.
"""

from decimal import Decimal
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    AuthoringConstellation,
    AuthoringNumericEntry,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIRV2,
    CombatAuthoringNumericProposalIRV2,
    CombatNumericCalibrationChangeV1,
    CombatNumericDesignBasisV1,
    CombatNumericParameterRationaleV1,
    CombatSkillKitNumericIRV2,
    CombatSkillKitMechanicIntentIRV1,
    CreativeIRValidationError,
    ConstellationNumericTargetModifierIRV1,
    compile_skillkit_mechanic_intent,
    authoring_numeric_ir_to_skillkit_numeric_ir_v2,
    constellation_mechanic_binding_fingerprint,
    stage_b_mechanic_contract,
    stage_b_mechanic_intent_contract,
    build_numeric_targets,
    compile_creative_ir_to_skillkit_v2,
    validate_mechanics_against_concept,
    validate_numeric_ir_v2,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import (
    MechanicEventV1,
    MechanicParameterSpecV1,
    MechanicProgramV1,
    MechanicProgramProposalV1,
)
from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2
from web.services.combat_designer import _concept_digest, _skill_mechanics_digest
from test_combat_designer_staged_generation import (
    FakeProvider,
    _create_v6_input_draft,
    _poll,
    _service,
    _start_v6,
)
from test_combat_skillkit_compact_generation import _concept_v2
from web.app import create_app
from persistence import PersistenceUnitOfWork


def _concept() -> CombatSkillKitConceptIRV2:
    return CombatSkillKitConceptIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "combat_identity": {
            "element": "kinetic",
            "combat_profession": "assault",
            "team_role": "main_dps",
        },
        "core_mechanic": {
            "name": "Frost spend payoff",
            "rule": "Spend Frost Momentum when E commits; each spent stack raises E damage.",
            "trigger": "E is committed and then hits.",
            "payoff": "The same committed spend can feed each explicitly authored hit.",
            "limitation": "The receipt is local to this E execution.",
            "mechanic_features": ["resource_tracking"],
        },
        "resources": [{
            "resource_id": "frost_momentum",
            "name": "Frost Momentum",
            "purpose": "A bounded stack resource spent by E.",
            "gained_by_slots": ["basic_attack"],
            "spent_by_slots": ["e"],
            "accumulates": True,
            "quantity_kind": "discrete_stack",
        }],
        "normal_rotation": ["basic_attack", "e"],
        "advanced_rotation": ["basic_attack", "basic_attack", "e"],
        "team_synergy": {
            "partner_ids": [],
            "trigger": "No partner action is required.",
            "effect": "The resource loop is self-contained.",
            "limitation": "No team-shared resource is implied.",
        },
        "design_tradeoffs": ["Spending all stacks commits the available resource."],
    })


def _mechanics(
    *,
    minimum: bool = False,
    spend_policy: str = "ALL_AVAILABLE",
    dynamic: bool = True,
    multiple_damage_actions: bool = False,
) -> CombatSkillKitMechanicIRV2:
    skills = {
        slot: {
            "status": "DEFINED",
            "name": f"Synthetic {slot}",
            "description": "Synthetic V1 contract fixture.",
            "input_type": "support_switch" if slot == "support" else "passive_trigger" if slot == "passive" else "direct_action",
            "trigger": "The skill is explicitly used.",
            "role_in_loop": "payoff" if slot == "e" else "resource",
            "activation_cost_mode": "RESOURCE" if slot == "e" else "FREE" if slot == "q" else None,
            "actions": [{
                "kind": "damage",
                "machine_event": "legal_support_switch" if slot == "support" else "direct_hit",
                "trigger_text": "Explicit synthetic action effect.",
                "target": "enemy",
                "unit": "percent_atk",
            }],
            "modes": [],
            "numeric_fields": [],
        }
        for slot in ("basic_attack", "passive", "e", "q", "support")
    }
    skills["basic_attack"]["actions"] = [{
        "kind": "resource_gain",
        "machine_event": "direct_hit",
        "trigger_text": "Gain one stack on a legal hit.",
        "target": "self",
        "reference_id": "frost_momentum",
    }]
    spend_action = {
        "kind": "resource_spend",
        "machine_event": "on_use",
        "trigger_text": "Spend Frost Momentum at E commit.",
        "target": "self",
        "reference_id": "frost_momentum",
        "spend_policy": spend_policy,
        **({"receipt_ref": "e_frost_spend"} if dynamic else {}),
        **({"minimum_spent_parameter_id": "e_minimum_spent"} if minimum else {}),
    }
    damage_action = {
        "kind": "damage",
        "machine_event": "direct_hit",
        "trigger_text": "Each E hit uses the committed spend receipt.",
        "target": "enemy",
        "unit": "percent_atk",
        "dynamic_scaling": {
            "operator": "PER_RESOURCE_SPENT",
            "receipt_ref": "e_frost_spend",
            "coefficient_parameter_id": "e_per_frost",
            "include_base": True,
        },
    }
    if not dynamic:
        damage_action.pop("dynamic_scaling")
        damage_action["trigger_text"] = "Static E damage remains unchanged."
    damage_actions = [damage_action]
    if multiple_damage_actions:
        second_action = {**damage_action, "trigger_text": "Second explicit E damage action."}
        if dynamic:
            second_action["dynamic_scaling"] = dict(damage_action["dynamic_scaling"])
        damage_actions.append(second_action)
    skills["e"]["actions"] = [spend_action, *damage_actions]
    parameters = [
        MechanicParameterSpecV1(
            parameter_id="e_per_frost",
            unit="percent_atk_per_resource",
            purpose="E additional percent ATK per Frost Momentum stack spent",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c1_cap_bonus",
            unit="resource_units",
            purpose="C1 Frost Momentum capacity bonus",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c2_per_frost_bonus",
            unit="percent_atk_per_resource",
            purpose="C2 additional E multiplier per Frost Momentum stack spent",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c4_gain_bonus",
            unit="resource_units",
            purpose="C4 basic attack Frost Momentum gain bonus",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c6_e_base_bonus",
            unit="percent_atk",
            purpose="C6 E base damage bonus",
            growth_scaled=False,
        ),
    ]
    if minimum:
        parameters.append(MechanicParameterSpecV1(
            parameter_id="e_minimum_spent",
            unit="resource_units",
            purpose="Minimum Frost Momentum stacks required to commit E",
            growth_scaled=False,
        ))
    program = (
        MechanicProgramProposalV1(
            dynamic_resource_scaling_version="dynamic_resource_scaling_v1",
            parameters=parameters,
        )
        if dynamic else None
    )
    skills["r"] = {"status": "NO_SKILL"}
    payload = {
        "schema_version": COMBAT_SKILLKIT_SKILL_IR_V2,
        "skills": skills,
        "states": [],
    }
    if dynamic:
        payload["dynamic_resource_scaling_version"] = "dynamic_resource_scaling_v1"
        payload["mechanic_program"] = program.model_dump(mode="python")
    return CombatSkillKitMechanicIRV2.model_validate(payload)


def _numeric(concept, mechanics, *, values_override=None, constellation_modifiers=None):
    targets = build_numeric_targets(concept, mechanics)
    values = {
        target.key: (
            Decimal("180") if target.key.startswith("damage_e_")
            else Decimal("5") if target.key == "resource_frost_momentum_cap"
            else Decimal("35") if target.key == "mechanic_e_per_frost"
            else Decimal("2") if target.key == "mechanic_c1_cap_bonus"
            else Decimal("10") if target.key == "mechanic_c2_per_frost_bonus"
            else Decimal("1")
        )
        for target in targets
    }
    values.update(values_override or {})
    constellations = []
    modifiers_by_id = constellation_modifiers or {}
    for index in range(1, 7):
        constellations.append({
            "id": f"C{index}",
            "name": f"C{index}",
            "effect": f"Synthetic C{index} target modifier.",
            "mechanic_modifiers": [],
            "numeric_target_modifiers": modifiers_by_id.get(f"C{index}", []),
        })
    return CombatSkillKitNumericIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
        "values": values,
        "growth_curve_overrides": [],
        "constellations": constellations,
    }), targets


def _base_kit():
    standard_curve = {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }
    return {
        "character_id": "synthetic_role",
        "display_name": "Synthetic role",
        "design_version": "2.0.0",
        "source_world": "synthetic_fixture",
        "source_fingerprint": "synthetic-fingerprint",
        "combat_identity": {
            "element": "unresolved",
            "combat_profession": "unresolved",
            "team_role": "unresolved",
        },
        "level_scaling": {},
        "_numeric_growth_curve_snapshot": standard_curve,
    }


def _event(
    event_id,
    event_type,
    at_ms,
    *,
    actor="synthetic_role",
    slot="e",
    action_id="e-exec",
    execution_id="e-execution",
    mode_id=None,
    target=None,
    damage=None,
    sequence=0,
    damage_application=None,
):
    return MechanicEventV1(
        event_id=event_id,
        event_type=event_type,
        at_ms=at_ms,
        sequence=sequence,
        damage_application=damage_application,
        source={
            "actor_id": actor,
            "skill_slot": slot,
            "skill_mode_id": mode_id,
            "skill_execution_id": execution_id,
            "source_action_id": action_id,
            "target_id": target,
            "cause_damage_id": damage,
        },
    )


def _dynamic_damage_action_ids(program):
    return [
        operation.dynamic_damage.damage_action_id
        for rule in program.rules
        for operation in rule.operations
        if operation.operation == "emit_dynamic_damage"
    ]


def _compiled_program(
    *,
    minimum=False,
    spend_policy="ALL_AVAILABLE",
    dynamic=True,
    multiple_damage_actions=False,
    initial_values=None,
    constellations=None,
):
    concept = _concept()
    mechanics = _mechanics(
        minimum=minimum,
        spend_policy=spend_policy,
        dynamic=dynamic,
        multiple_damage_actions=multiple_damage_actions,
    )
    validate_mechanics_against_concept(concept, mechanics)
    values_override = dict(initial_values or {})
    targets = build_numeric_targets(concept, mechanics)
    if spend_policy == "FIXED" and "resource_e_amount" in values_override:
        amount_target = next(target.key for target in targets if target.key.startswith("resource_e_main_"))
        values_override[amount_target] = values_override.pop("resource_e_amount")
    if minimum and "minimum_spent" in values_override:
        values_override["mechanic_e_minimum_spent"] = values_override.pop("minimum_spent")
    numeric, targets = _numeric(
        concept,
        mechanics,
        values_override=values_override,
        constellation_modifiers=constellations,
    )
    validate_numeric_ir_v2(
        numeric,
        targets,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    return CombatSkillKitV2.model_validate(kit.model_dump(mode="json")), numeric, targets


def _compiled_with_constellation_modifiers():
    """Compile five target-bound C-level numeric changes into one isolated kit."""
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    basic_gain_target = next(target.key for target in targets if target.key.startswith("resource_basic_attack_main_"))
    e_base_target = next(target.key for target in targets if target.key.startswith("damage_e_main_"))
    modifiers = {
        "C1": [{
            "modifier_id": "c1_capacity_add",
            "target_id": "resource_frost_momentum_cap",
            "operand_target_id": "mechanic_c1_cap_bonus",
        }],
        "C2": [{
            "modifier_id": "c2_per_stack_add",
            "target_id": "mechanic_e_per_frost",
            "operand_target_id": "mechanic_c2_per_frost_bonus",
        }],
        "C4": [{
            "modifier_id": "c4_gain_add",
            "target_id": basic_gain_target,
            "operand_target_id": "mechanic_c4_gain_bonus",
        }],
        "C5": [{
            "modifier_id": "c5_per_stack_add",
            "target_id": "mechanic_e_per_frost",
            "operand_target_id": "mechanic_c2_per_frost_bonus",
        }],
        "C6": [{
            "modifier_id": "c6_damage_add",
            "target_id": e_base_target,
            "operand_target_id": "mechanic_c6_e_base_bonus",
        }],
    }
    numeric, targets = _numeric(
        concept,
        mechanics,
        values_override={"mechanic_c6_e_base_bonus": Decimal("50")},
        constellation_modifiers=modifiers,
    )
    validate_mechanics_against_concept(concept, mechanics)
    validate_numeric_ir_v2(
        numeric,
        targets,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    return CombatSkillKitV2.model_validate(kit.model_dump(mode="json")), targets, modifiers


def _authoring_numeric_proposal(
    concept,
    mechanics,
    *,
    constellation_modifiers,
    values_override=None,
):
    numeric, targets = _numeric(
        concept,
        mechanics,
        values_override={"mechanic_c6_e_base_bonus": Decimal("50")},
        constellation_modifiers=constellation_modifiers,
    )
    if values_override:
        numeric = numeric.model_copy(update={"values": {**numeric.values, **values_override}})
    entries = [
        AuthoringNumericEntry(
            authoring_id=target.key,
            target_id=target.key,
            label=target.purpose,
            unit=target.unit,
            value=numeric.values[target.key],
        )
        for target in targets
    ]
    constellations = []
    for item in numeric.constellations:
        authoring_item = AuthoringConstellation(
            id=item.id,
            name=item.name,
            effect="" if item.id == "C3" else item.effect,
            q_mode_overrides=item.q_mode_overrides,
            target_reassignment_on_invalidation=item.target_reassignment_on_invalidation,
            axis_followup=item.axis_followup,
            mechanic_modifiers=item.mechanic_modifiers,
            numeric_target_modifiers=item.numeric_target_modifiers,
        )
        binding = constellation_mechanic_binding_fingerprint(authoring_item)
        if binding is not None:
            authoring_item = authoring_item.model_copy(update={"mechanic_binding_fingerprint": binding})
        constellations.append(authoring_item)
    rationales = [
        CombatNumericParameterRationaleV1(
            authoring_id=target.key,
            purpose=target.purpose,
            role_fit="Synthetic Stage C rationale tied to this skill target.",
            relative_strength="Preserves the relative strength of the current kit.",
            growth_basis="Uses the existing growth contract.",
            rotation_impact="Does not change the rotation.",
            balance_risk="Remains subject to human review.",
        )
        for target in targets
    ]
    proposal = CombatAuthoringNumericProposalIRV2(
        values=entries,
        constellations=constellations,
        design_basis=CombatNumericDesignBasisV1(
            summary="Synthetic Stage B/C target-bound values.",
            role_assessment="Synthetic role fit.",
            relative_strength_assessment="Synthetic relative strength.",
            resource_loop_assessment="Synthetic resource loop.",
            output_contribution_assessment="Synthetic output contribution.",
            growth_assessment="Synthetic growth basis.",
            constellation_assessment="Synthetic constellation relationships.",
            parameter_rationales=rationales,
        ),
    )
    return proposal, targets


def _stage_b_intent_payload(concept, *, spend_slot="e"):
    resource_id = concept.resources[0].resource_id
    receipt_ref = f"{spend_slot}_frost_spend"
    coefficient_id = f"{spend_slot}_per_frost"
    spend_timing = "support_entry" if spend_slot == "support" else "activation"
    damage_timing = "support_entry" if spend_slot == "support" else "direct_hit"
    skills = {}
    for slot in ("basic_attack", "passive", "e", "q", "support", "r"):
        skills[slot] = {
            "status": "DEFINED",
            "name": f"Synthetic {slot}",
            "description": "Synthetic action for the V6 Stage B contract.",
            "input_type": "support_switch" if slot == "support" else "passive_trigger" if slot == "passive" else "direct_action",
            "trigger": "The skill is explicitly used.",
            "role_in_loop": "resource" if slot == "basic_attack" or slot == spend_slot else "payoff",
            "activation_cost_mode": (
                "RESOURCE" if slot == spend_slot and slot in {"e", "q", "r"}
                else "FREE" if slot in {"e", "q"}
                else None
            ),
            "actions": [{
                "kind": "damage",
                "timing_intent": "support_entry" if slot == "support" else "direct_hit",
                "trigger_text": "Explicit synthetic effect.",
                "target": "enemy",
                "unit": "percent_atk",
            }],
            "modes": [],
            "numeric_fields": [],
        }
    skills["basic_attack"]["actions"] = [
        {
            "kind": "damage",
            "timing_intent": "direct_hit",
            "trigger_text": "Ordinary attack hit.",
            "target": "enemy",
            "unit": "percent_atk",
        },
        {
            "kind": "resource_gain",
            "timing_intent": "direct_hit",
            "trigger_text": "Gain one Frost Momentum stack.",
            "target": "self",
            "resource": {"namespace": "resource", "id": resource_id},
        },
    ]
    skills[spend_slot]["actions"] = [
        {
            "kind": "resource_spend",
            "timing_intent": spend_timing,
            "trigger_text": "Spend all committed Frost Momentum.",
            "target": "self",
            "resource": {"namespace": "resource", "id": resource_id},
            "spend_policy": "ALL_AVAILABLE",
            "receipt_ref": receipt_ref,
        },
        {
            "kind": "damage",
            "timing_intent": damage_timing,
            "trigger_text": f"Each stack spent raises {spend_slot} damage.",
            "target": "enemy",
            "unit": "percent_atk",
            "dynamic_scaling": {
                "operator": "PER_RESOURCE_SPENT",
                "receipt_ref": receipt_ref,
                "coefficient_parameter_id": coefficient_id,
                "include_base": True,
            },
        },
    ]
    parameters = [
        MechanicParameterSpecV1(
            parameter_id=coefficient_id,
            unit="percent_atk_per_resource",
            purpose=f"{spend_slot} damage increase per Frost Momentum actually spent",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c1_cap_bonus",
            unit="resource_units",
            purpose="C1 Frost Momentum capacity bonus",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c2_per_frost_bonus",
            unit="percent_atk_per_resource",
            purpose="C2 increase per Frost Momentum spent",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c4_gain_bonus",
            unit="resource_units",
            purpose="C4 basic attack Frost Momentum gain bonus",
            growth_scaled=False,
        ),
        MechanicParameterSpecV1(
            parameter_id="c6_e_base_bonus",
            unit="percent_atk",
            purpose="C6 base damage action bonus",
            growth_scaled=False,
        ),
    ]
    program = MechanicProgramProposalV1(
        dynamic_resource_scaling_version="dynamic_resource_scaling_v1",
        parameters=parameters,
    )
    if spend_slot != "r":
        skills["r"] = {"status": "NO_SKILL"}
    return {
        "schema_version": "combat_skillkit_mechanic_intent_ir_v1",
        "dynamic_resource_scaling_version": "dynamic_resource_scaling_v1",
        "skills": skills,
        "states": [],
        "mechanism_notes": [],
        "mechanic_program": program.model_dump(mode="json"),
    }


def _gated_dynamic_r_program(*, runtime_gap=False):
    """Compile the mark producer and the R transaction through both strict IR layers."""
    concept = _concept()
    resource = concept.resources[0].model_copy(update={"spent_by_slots": ["r"]})
    concept = concept.model_copy(update={"resources": [resource]})
    candidate = _stage_b_intent_payload(concept, spend_slot="r")
    mark = {"namespace": "state", "id": "frost_mark"}
    candidate["states"] = [{
        "state": mark, "name": "Frost mark", "lifecycle": "timed",
        "purpose": "Allow R against this target during the next second.",
    }]
    creator = {
        "kind": "state_apply", "state": mark, "state_operation": "create_after_direct_hit",
        "target": "enemy", "timing_intent": "direct_hit", "trigger_text": "Mark the enemy hit by E.",
    }
    if runtime_gap:
        creator.update(timing_intent=None, runtime_gap="The specific E hit event is unavailable.")
    candidate["skills"]["e"]["actions"].append(creator)
    candidate["skills"]["r"]["actions"][1].update(
        target="selected_enemy", timing_intent="activation", condition_state=mark,
    )
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(candidate)
    mechanics = compile_skillkit_mechanic_intent(intent, concept)
    validate_mechanics_against_concept(concept, mechanics)
    r_base = next(item.key for item in build_numeric_targets(concept, mechanics) if item.key.startswith("damage_r_"))
    numeric, targets = _numeric(concept, mechanics, values_override={
        r_base: Decimal("100"), "mechanic_r_per_frost": Decimal("35"),
        "state_frost_mark_duration_seconds": Decimal("1"),
    })
    validate_numeric_ir_v2(numeric, targets, standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"])
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    return kit.mechanic_program


@pytest.mark.parametrize("mark_applied, target, at_ms, runtime_gap", [
    (False, "enemy", 10, False),
    (True, "other_enemy", 10, False),
    (True, None, 10, False),
    (True, "enemy", 1000, False),
    (True, "enemy", 10, True),
])
def test_dynamic_r_requires_a_live_mark_on_the_actual_target(mark_applied, target, at_ms, runtime_gap):
    program = _gated_dynamic_r_program(runtime_gap=runtime_gap)
    events = [_event("mark", "direct_hit", 0, target="enemy")] if mark_applied else []
    events.append(_event(
        "cast", "skill_used", at_ms, slot="r", target=target, action_id="cast_r", execution_id="r1",
    ))
    trace = interpret_mechanic_program(program, events, initial_resources={"frost_momentum": 3})
    assert trace["resources"]["frost_momentum"] == 3
    assert trace["spend_receipts"] == []
    assert trace["damage_intents"] == []
    assert not any(item["effect_type"] == "damage" for item in trace["effects"])
    if runtime_gap:
        assert program.capability_gaps
        assert not trace["effects"]


@pytest.mark.parametrize("stacks", [1, 3, 5])
def test_dynamic_r_reads_the_mark_without_consuming_it_and_scales_from_actual_spend(stacks):
    program = _gated_dynamic_r_program()
    trace = interpret_mechanic_program(program, [
        _event("mark", "direct_hit", 0, target="enemy"),
        _event("cast", "skill_used", 999, slot="r", target="enemy", action_id="cast_r", execution_id="r1"),
    ], initial_resources={"frost_momentum": stacks})
    assert trace["states_by_actor"]["enemy"]["frost_mark"]["consumed"] is False
    assert trace["resources"]["frost_momentum"] == 0
    receipt, = trace["spend_receipts"]
    assert Decimal(receipt["actual_spent"]) == stacks
    damage, = [effect for effect in trace["effects"] if effect["effect_type"] == "damage"]
    assert damage["source"]["target_id"] == "enemy"
    assert damage["dynamic_resource_scaling"]["receipt_id"] == receipt["receipt_id"]
    assert Decimal(damage["amount"]) == 100 + 35 * stacks
    assert len(trace["damage_intents"]) == 1


def test_dynamic_r_replayed_activation_does_not_repeat_damage_or_block_a_new_execution():
    program = _gated_dynamic_r_program()
    trace = interpret_mechanic_program(program, [
        _event("mark", "direct_hit", 0, target="enemy"),
        _event("first", "skill_used", 1, slot="r", target="enemy", action_id="cast_r", execution_id="r1"),
        _event("retry", "skill_used", 2, slot="r", target="enemy", action_id="cast_r", execution_id="r1"),
        MechanicEventV1(
            event_id="grant", event_type="resource_changed", at_ms=3,
            resource_deltas={"frost_momentum": Decimal("2")},
        ),
        _event("second", "skill_used", 4, slot="r", target="enemy", action_id="cast_r", execution_id="r2"),
    ], initial_resources={"frost_momentum": 3})
    assert [Decimal(item["actual_spent"]) for item in trace["spend_receipts"]] == [3, 2]
    damage = [item for item in trace["effects"] if item["effect_type"] == "damage"]
    assert [Decimal(item["amount"]) for item in damage] == [205, 170]
    assert len(trace["damage_intents"]) == 2


def test_typed_candidate_compiles_and_same_execution_hits_reuse_one_real_spend_receipt():
    """Two explicit damage actions read one receipt without spending twice."""
    kit, _numeric_ir, targets = _compiled_program(multiple_damage_actions=True)
    assert kit.mechanic_program is not None
    assert kit.mechanic_program.schema_version == "generic_mechanic_program_v1"
    assert kit.mechanic_program.dynamic_resource_scaling_version == "dynamic_resource_scaling_v1"
    damage_action_ids = _dynamic_damage_action_ids(kit.mechanic_program)
    assert len(damage_action_ids) == 2
    assert len({target.key for target in targets if target.key.startswith("damage_e_main_")}) == 2

    # Four explicitly admitted applications preserve the two-per-action check.
    # An unbound hit can no longer fan out to both Damage Actions.
    applications = [
        _event(
            f"e_hit_{number}", "direct_hit", number, target="enemy", sequence=number,
            damage_application={"damage_action_id": action_id, "application_id": f"part-{number}"},
        )
        for number, action_id in enumerate(damage_action_ids * 2, start=1)
    ]
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [_event("e_use", "skill_used", 0), *applications],
        initial_resources={"frost_momentum": 3},
    )

    assert trace["resources"]["frost_momentum"] == 0
    receipt = trace["spend_receipts"][0]
    assert receipt["actual_spent"] == "3"
    assert receipt["commit_status"] == "COMMITTED"
    results = [item for item in trace["effects"] if item.get("dynamic_resource_scaling")]
    assert len(results) == 4
    assert len({intent["intent_id"] for intent in trace["damage_intents"]}) == 4
    assert [Decimal(item["amount"]) for item in results] == [Decimal("285")] * 4
    for action_id in damage_action_ids:
        assert sum(
            item["dynamic_resource_scaling"]["damage_action_id"] == action_id
            for item in results
        ) == 2
    assert {
        item["dynamic_resource_scaling"]["receipt_id"] for item in results
    } == {receipt["receipt_id"]}
    assert {item["dynamic_resource_scaling"]["settlement_status"] for item in results} == {"COMPUTED_NOT_SETTLED"}
    assert trace["execution_evidence"]["resource_changes"] == 1


def test_historical_skillkit_without_dynamic_opt_in_keeps_static_behavior():
    """Static fixed-spend kits remain independent of the receipt feature."""
    kit, _numeric_ir, _targets = _compiled_program(dynamic=False, spend_policy="FIXED")
    payload = kit.model_dump(mode="json")
    payload["mechanic_program"].pop("dynamic_resource_scaling_version", None)
    payload["mechanic_program"].pop("numeric_target_bindings", None)
    payload["mechanic_program"].pop("constellation_numeric_modifiers", None)
    for resource in payload.get("resources", []):
        resource.pop("quantity_kind", None)
    legacy = CombatSkillKitV2.model_validate(payload)
    assert legacy.mechanic_program.dynamic_resource_scaling_version is None
    assert all(
        operation.operation not in {"resource_spend_receipt", "emit_dynamic_damage"}
        for rule in legacy.mechanic_program.rules
        for operation in rule.operations
    )
    trace = interpret_mechanic_program(
        legacy.mechanic_program,
        [
            _event("legacy_use", "skill_used", 0),
            _event("legacy_hit", "direct_hit", 1, target="enemy", sequence=1),
        ],
        initial_resources={"frost_momentum": 3},
    )
    assert trace["resources"]["frost_momentum"] == 2
    assert trace["spend_receipts"] == []
    assert not any(item.get("dynamic_resource_scaling") for item in trace["effects"])


@pytest.mark.parametrize("invalid", [
    {"operator": "ARBITRARY_EXPRESSION", "receipt_ref": "e_frost_spend", "coefficient_parameter_id": "e_per_frost"},
    {"operator": "PER_RESOURCE_SPENT", "receipt_ref": "q_other_skill_receipt", "coefficient_parameter_id": "e_per_frost"},
])
def test_dynamic_scaling_rejects_unknown_operators_and_unbound_receipts(invalid):
    """The action schema accepts only a typed operator and later validates scope."""
    mechanics = _mechanics().model_dump(mode="python")
    mechanics["skills"]["e"]["actions"][1]["dynamic_scaling"] = invalid
    with pytest.raises((ValidationError, ValueError)):
        CombatSkillKitMechanicIRV2.model_validate(mechanics)


@pytest.mark.parametrize(
    ("available", "expected_amount"),
    [(0, Decimal("180")), (1, Decimal("215")), (5, Decimal("355"))],
)
def test_all_available_spend_uses_actual_integer_stack_count(available, expected_amount):
    kit, _numeric, _targets = _compiled_program()
    action_ids = _dynamic_damage_action_ids(kit.mechanic_program)
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("use", "skill_used", 0),
            _event("hit", "direct_hit", 1, target="enemy", sequence=1),
        ],
        initial_resources={"frost_momentum": available},
    )
    receipt = trace["spend_receipts"][0]
    result = next(item for item in trace["effects"] if item.get("dynamic_resource_scaling"))
    assert Decimal(receipt["actual_spent"]) == Decimal(available)
    assert Decimal(receipt["available_before"]) == Decimal(available)
    assert Decimal(receipt["balance_after"]) == 0
    assert Decimal(result["amount"]) == expected_amount
    assert result["dynamic_resource_scaling"]["damage_action_id"] == action_ids[0]
    assert trace["resources"]["frost_momentum"] == 0


def test_fixed_spend_shortfall_rejects_atomically_without_receipt_or_damage():
    kit, _numeric, _targets = _compiled_program(
        spend_policy="FIXED",
        initial_values={"resource_e_amount": Decimal("3")},
    )
    action_id = _dynamic_damage_action_ids(kit.mechanic_program)[0]
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("use", "skill_used", 0),
            _event("hit", "direct_hit", 1, target="enemy", sequence=1),
        ],
        initial_resources={"frost_momentum": 2},
    )
    use = next(item for item in trace["events"] if item["event_id"] == "use")
    assert use["rules"][0]["status"] == "REJECTED"
    assert use["rules"][0]["reason_code"] == "MECHANIC_RESOURCE_INSUFFICIENT"
    assert trace["resources"]["frost_momentum"] == 2
    assert trace["spend_receipts"] == []
    assert trace["spend_attempts"][0]["status"] == "REJECTED"
    assert not any(item.get("dynamic_resource_scaling") for item in trace["effects"])
    assert action_id


def test_minimum_spend_shortfall_blocks_the_commit():
    kit, _numeric, _targets = _compiled_program(
        minimum=True,
        initial_values={"minimum_spent": Decimal("3")},
    )
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [_event("use", "skill_used", 0)],
        initial_resources={"frost_momentum": 2},
    )
    assert trace["resources"]["frost_momentum"] == 2
    assert trace["spend_receipts"] == []
    assert trace["spend_attempts"][0]["reason_code"] == "MECHANIC_RESOURCE_MINIMUM_NOT_MET"


def test_precommit_interruption_spends_nothing_and_postcommit_miss_does_not_refund():
    kit, _numeric, _targets = _compiled_program()
    interrupted = interpret_mechanic_program(
        kit.mechanic_program,
        [_event("interrupted", "target_invalidated", 0)],
        initial_resources={"frost_momentum": 3},
    )
    assert interrupted["resources"]["frost_momentum"] == 3
    assert interrupted["spend_receipts"] == []

    missed = interpret_mechanic_program(
        kit.mechanic_program,
        [_event("use", "skill_used", 0)],
        initial_resources={"frost_momentum": 3},
    )
    assert missed["resources"]["frost_momentum"] == 0
    assert Decimal(missed["spend_receipts"][0]["actual_spent"]) == 3
    assert not any(item.get("dynamic_resource_scaling") for item in missed["effects"])


def test_spend_idempotency_is_scoped_to_execution_not_action_definition():
    kit, _numeric, _targets = _compiled_program(
        spend_policy="FIXED",
        initial_values={"resource_e_amount": Decimal("2")},
    )
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("use_a", "skill_used", 0, action_id="same-action-definition", execution_id="exec-a"),
            _event("retry_a", "skill_used", 1, action_id="same-action-definition", execution_id="exec-a"),
            _event("use_b", "skill_used", 2, action_id="same-action-definition", execution_id="exec-b"),
        ],
        initial_resources={"frost_momentum": 5},
    )
    assert trace["resources"]["frost_momentum"] == 1
    assert [Decimal(item["actual_spent"]) for item in trace["spend_receipts"]] == [Decimal("2"), Decimal("2")]
    first_attempt = next(item for item in trace["events"] if item["event_id"] == "retry_a")
    assert first_attempt["rules"][0]["operations"][0]["status"] == "IDEMPOTENT_REPLAY"
    assert {item["skill_execution_id"] for item in trace["spend_attempts"]} == {"exec-a", "exec-b"}


def test_rejected_spend_attempt_cannot_be_replayed_after_resource_changes():
    kit, _numeric, _targets = _compiled_program(
        minimum=True,
        initial_values={"minimum_spent": Decimal("3")},
    )
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("use_first", "skill_used", 0, execution_id="same-exec"),
            MechanicEventV1(
                event_id="grant_after_reject",
                event_type="resource_changed",
                at_ms=1,
                resource_deltas={"frost_momentum": Decimal("3")},
            ),
            _event("use_replay", "skill_used", 2, execution_id="same-exec"),
        ],
        initial_resources={"frost_momentum": 2},
    )
    assert trace["resources"]["frost_momentum"] == 5
    assert trace["spend_receipts"] == []
    assert len(trace["spend_attempts"]) == 1
    assert trace["spend_attempts"][0]["reason_code"] == "MECHANIC_RESOURCE_MINIMUM_NOT_MET"
    replay = next(item for item in trace["events"] if item["event_id"] == "use_replay")
    assert replay["rules"][0]["status"] == "REJECTED"


def test_spend_receipt_cannot_cross_skill_execution_or_actor():
    kit, _numeric, _targets = _compiled_program()
    execution_mismatch = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("use", "skill_used", 0, execution_id="exec-a"),
            _event("hit", "direct_hit", 1, execution_id="exec-b", target="enemy", sequence=1),
        ],
        initial_resources={"frost_momentum": 3},
    )
    assert execution_mismatch["resources"]["frost_momentum"] == 0
    assert execution_mismatch["spend_receipts"][0]["skill_execution_id"] == "exec-a"
    assert not any(item.get("dynamic_resource_scaling") for item in execution_mismatch["effects"])

    actor_mismatch = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("other_use", "skill_used", 0, actor="partner", execution_id="partner-e"),
            _event("owner_hit", "direct_hit", 1, target="enemy", execution_id="owner-e", sequence=1),
        ],
        initial_resources={"frost_momentum": 3},
        actor_identities={"partner": {"combat_profession": "guard"}},
    )
    assert actor_mismatch["resources"]["frost_momentum"] == 3
    assert actor_mismatch["spend_receipts"] == []
    assert not any(item.get("dynamic_resource_scaling") for item in actor_mismatch["effects"])


def test_one_skill_execution_id_cannot_be_reused_for_a_different_skill_slot():
    kit, _numeric, _targets = _compiled_program()
    payload = kit.mechanic_program.model_dump(mode="python")
    payload["rules"].append({
        "rule_id": "q_receipt_probe",
        "event_type": "skill_used",
        "actor_scope": "owner",
        "conditions": [{
            "condition_id": "q_slot",
            "expression": {
                "operator": "skill_slot",
                "actor_scope": "owner",
                "expected_skill_slot": "q",
            },
        }],
        "operations": [{
            "operation_id": "q_receipt_probe_op",
            "operation": "resource_spend_receipt",
            "resource_id": "frost_momentum",
            "receipt_ref": "q_frost_spend",
            "spend_policy": "ALL_AVAILABLE",
        }],
        "dedupe_scope": "event",
    })
    program = MechanicProgramV1.model_validate(payload)
    trace = interpret_mechanic_program(
        program,
        [
            _event("e_use", "skill_used", 0, slot="e", execution_id="reused-id"),
            _event("q_use", "skill_used", 1, slot="q", execution_id="reused-id"),
        ],
        initial_resources={"frost_momentum": 3},
    )
    assert trace["resources"]["frost_momentum"] == 0
    assert len(trace["spend_receipts"]) == 1
    q_event = next(item for item in trace["events"] if item["event_id"] == "q_use")
    rejected = next(rule for rule in q_event["rules"] if rule["rule_id"] == "q_receipt_probe")
    assert rejected["status"] == "REJECTED"
    assert rejected["reason_code"] == "MECHANIC_SKILL_EXECUTION_IDENTITY_CONFLICT"


def test_support_receipt_uses_only_legal_support_entry_and_r_remains_optional():
    concept = _concept()
    support_resource = concept.resources[0].model_copy(update={"spent_by_slots": ["support"]})
    support_concept = concept.model_copy(update={"resources": [support_resource]})
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(
        _stage_b_intent_payload(support_concept, spend_slot="support")
    )
    mechanics = compile_skillkit_mechanic_intent(intent, support_concept)
    assert mechanics.skills["r"].status == "NO_SKILL"
    numeric, targets = _numeric(support_concept, mechanics)
    validate_numeric_ir_v2(
        numeric,
        targets,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )
    kit = compile_creative_ir_to_skillkit_v2(
        support_concept,
        mechanics,
        numeric,
        base_kit=_base_kit(),
    )
    program = CombatSkillKitV2.model_validate(kit.model_dump(mode="json")).mechanic_program
    legal_entry = interpret_mechanic_program(
        program,
        [_event("support_entry", "support_switch", 0, slot="support", action_id="switch-1", execution_id="support-exec", target="enemy")],
        initial_resources={"frost_momentum": 3},
    )
    assert Decimal(legal_entry["spend_receipts"][0]["actual_spent"]) == 3
    assert any(item.get("dynamic_resource_scaling") for item in legal_entry["effects"])

    ordinary_switch = interpret_mechanic_program(
        program,
        [MechanicEventV1(
            event_id="ordinary_switch",
            event_type="actor_switched",
            at_ms=0,
            source={"actor_id": "synthetic_role"},
        )],
        initial_resources={"frost_momentum": 3},
    )
    assert ordinary_switch["resources"]["frost_momentum"] == 3
    assert ordinary_switch["spend_receipts"] == []


def test_stage_b_intent_and_contract_compile_dynamic_receipt_without_changing_r_boundary():
    concept = _concept()
    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(_stage_b_intent_payload(concept)),
        concept,
    )
    assert mechanics.dynamic_resource_scaling_version == "dynamic_resource_scaling_v1"
    assert mechanics.mechanic_program.dynamic_resource_scaling_version == "dynamic_resource_scaling_v1"
    assert mechanics.skills["e"].actions[0].receipt_ref == "e_frost_spend"
    assert mechanics.skills["e"].actions[0].spend_policy == "ALL_AVAILABLE"
    assert mechanics.skills["e"].actions[1].dynamic_scaling.coefficient_parameter_id == "e_per_frost"
    assert mechanics.skills["r"].status == "NO_SKILL"
    assert concept.resources[0].quantity_kind == "discrete_stack"

    prompt_contract = stage_b_mechanic_intent_contract(concept)
    assert prompt_contract["resource_bindings"][0]["quantity_kind"] == "discrete_stack"
    assert prompt_contract["dynamic_resource_scaling_v1"]["formal_damage_settlement"] == "NOT_IMPLEMENTED"
    assert stage_b_mechanic_contract(concept)["dynamic_resource_scaling_v1"]["resource_quantity_kind"] == "discrete_stack"
    assert _concept_digest(concept)["resources"][0]["quantity_kind"] == "discrete_stack"
    digest_action = _skill_mechanics_digest(mechanics)["skills"]["e"]["actions"]
    assert digest_action[0]["receipt_ref"] == "e_frost_spend"
    assert digest_action[1]["dynamic_scaling"]["operator"] == "PER_RESOURCE_SPENT"


def test_stage_a_quantity_kind_must_be_discrete_for_receipt_spend_and_unit_targets_are_separate():
    concept = _concept()
    continuous = concept.model_copy(update={
        "resources": [concept.resources[0].model_copy(update={"quantity_kind": "continuous"})]
    })
    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(_stage_b_intent_payload(concept)),
        concept,
    )
    with pytest.raises(Exception):
        validate_mechanics_against_concept(continuous, mechanics)

    targets = build_numeric_targets(concept, mechanics)
    coefficient = next(item for item in targets if item.key == "mechanic_e_per_frost")
    damage_targets = [item for item in targets if item.key.startswith("damage_e_main_")]
    assert coefficient.unit == "percent_atk_per_resource"
    assert len(damage_targets) == 1
    assert damage_targets[0].unit == "percent_atk"
    assert coefficient.key != damage_targets[0].key


def test_dynamic_receipt_rejects_cross_skill_and_wrong_coefficient_unit():
    payload = _mechanics().model_dump(mode="python")
    payload["skills"]["q"]["actions"][0]["dynamic_scaling"] = {
        "operator": "PER_RESOURCE_SPENT",
        "receipt_ref": "e_frost_spend",
        "coefficient_parameter_id": "e_per_frost",
        "include_base": True,
    }
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIRV2.model_validate(payload)

    payload = _mechanics().model_dump(mode="python")
    payload["mechanic_program"]["parameters"][0]["unit"] = "percent_atk"
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIRV2.model_validate(payload)


def test_constellation_numeric_modifiers_target_capacity_coefficient_gain_and_damage_separately():
    kit, targets, modifier_map = _compiled_with_constellation_modifiers()
    program = kit.mechanic_program
    action_id = _dynamic_damage_action_ids(program)[0]
    trace = interpret_mechanic_program(
        program,
        [
            _event("basic_hit", "direct_hit", 0, slot="basic_attack", action_id="basic-hit", target="enemy"),
            _event("e_use", "skill_used", 1, execution_id="e-execution"),
            _event("e_hit", "direct_hit", 2, target="enemy", sequence=1, execution_id="e-execution"),
        ],
        initial_resources={"frost_momentum": 5},
        active_constellation_level=6,
    )
    assert trace["resources"]["frost_momentum"] == 0
    assert Decimal(trace["spend_receipts"][0]["actual_spent"]) == 7
    effect = next(item for item in trace["effects"] if item.get("dynamic_resource_scaling"))
    assert Decimal(effect["amount"]) == 615
    assert effect["dynamic_resource_scaling"]["damage_action_id"] == action_id
    applied_targets = {
        item.get("target_id") for item in trace["constellation_modifications"]
    }
    expected_targets = {
        "resource_frost_momentum_cap",
        "mechanic_e_per_frost",
        modifier_map["C4"][0]["target_id"],
        modifier_map["C6"][0]["target_id"],
    }
    assert expected_targets.issubset(applied_targets)
    assert any(
        item.get("constellation_id") == "C5"
        and item.get("target_id") == "mechanic_e_per_frost"
        for item in trace["constellation_modifications"]
    )


@pytest.mark.parametrize(
    ("active_level", "expected_spent", "expected_multiplier"),
    [
        (0, 5, 355),
        (1, 6, 390),
        (2, 6, 450),
        (3, 6, 450),  # C3 retains the existing skill-level progression contract.
        (4, 7, 495),
        (5, 7, 565),
        (6, 7, 615),
    ],
)
def test_constellation_unlock_levels_apply_their_bound_resource_scaling_effects(
    active_level: int,
    expected_spent: int,
    expected_multiplier: int,
):
    """Protect the numeric effect at each unlock level without simulating D damage settlement."""
    kit, _numeric, _targets = _compiled_with_constellation_modifiers()
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [
            _event("basic_hit", "direct_hit", 0, slot="basic_attack", action_id="basic-hit", target="enemy"),
            _event("e_use", "skill_used", 1, execution_id="e-execution"),
            _event("e_hit", "direct_hit", 2, target="enemy", sequence=1, execution_id="e-execution"),
        ],
        initial_resources={"frost_momentum": 5},
        active_constellation_level=active_level,
    )
    effect = next(item for item in trace["effects"] if item.get("dynamic_resource_scaling"))
    assert Decimal(trace["spend_receipts"][0]["actual_spent"]) == expected_spent
    assert Decimal(effect["amount"]) == expected_multiplier


def test_stage_c_authoring_proposal_preserves_c_numeric_target_links_through_skillkit_compiler():
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    basic_gain_target = next(target.key for target in targets if target.key.startswith("resource_basic_attack_main_"))
    e_base_target = next(target.key for target in targets if target.key.startswith("damage_e_main_"))
    modifier_map = {
        "C1": [{
            "modifier_id": "c1_capacity_add",
            "target_id": "resource_frost_momentum_cap",
            "operand_target_id": "mechanic_c1_cap_bonus",
        }],
        "C2": [{
            "modifier_id": "c2_per_stack_add",
            "target_id": "mechanic_e_per_frost",
            "operand_target_id": "mechanic_c2_per_frost_bonus",
        }],
        "C4": [{
            "modifier_id": "c4_gain_add",
            "target_id": basic_gain_target,
            "operand_target_id": "mechanic_c4_gain_bonus",
        }],
        "C5": [{
            "modifier_id": "c5_per_stack_add",
            "target_id": "mechanic_e_per_frost",
            "operand_target_id": "mechanic_c2_per_frost_bonus",
        }],
        "C6": [{
            "modifier_id": "c6_damage_add",
            "target_id": e_base_target,
            "operand_target_id": "mechanic_c6_e_base_bonus",
        }],
    }
    proposal, numeric_targets = _authoring_numeric_proposal(
        concept,
        mechanics,
        constellation_modifiers=modifier_map,
    )
    stage_c_numeric = authoring_numeric_ir_to_skillkit_numeric_ir_v2(
        proposal.numeric_ir(),
        concept,
        mechanics,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )
    validate_numeric_ir_v2(
        stage_c_numeric,
        numeric_targets,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )
    for constellation in stage_c_numeric.constellations:
        if constellation.id in {"C1", "C2", "C4", "C5", "C6"}:
            assert len(constellation.numeric_target_modifiers) == 1

    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        stage_c_numeric,
        base_kit=_base_kit(),
    )
    program = CombatSkillKitV2.model_validate(kit.model_dump(mode="json")).mechanic_program
    trace = interpret_mechanic_program(
        program,
        [
            _event("basic_hit", "direct_hit", 0, slot="basic_attack", action_id="basic-hit", target="enemy"),
            _event("e_use", "skill_used", 1, execution_id="e-execution"),
            _event("e_hit", "direct_hit", 2, target="enemy", sequence=1, execution_id="e-execution"),
        ],
        initial_resources={"frost_momentum": 5},
        active_constellation_level=6,
    )
    result = next(item for item in trace["effects"] if item.get("dynamic_resource_scaling"))
    assert Decimal(trace["spend_receipts"][0]["actual_spent"]) == 7
    assert Decimal(result["amount"]) == 615


def test_invalid_constellation_numeric_target_or_unit_is_rejected_before_runtime():
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    bad_numeric, _ = _numeric(
        concept,
        mechanics,
        constellation_modifiers={"C2": [{
            "modifier_id": "bad_unit",
            "target_id": "mechanic_e_per_frost",
            "operand_target_id": "mechanic_c1_cap_bonus",
        }]},
    )
    with pytest.raises(CreativeIRValidationError):
        validate_numeric_ir_v2(
            bad_numeric,
            targets,
            standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
        )

    unknown_numeric, _ = _numeric(
        concept,
        mechanics,
        constellation_modifiers={"C2": [{
            "modifier_id": "unknown_target",
            "target_id": "missing_target",
            "operand_target_id": "mechanic_e_per_frost",
        }]},
    )
    with pytest.raises(CreativeIRValidationError):
        validate_numeric_ir_v2(
            unknown_numeric,
            targets,
            standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
        )


def test_receipt_commit_requires_an_explicit_skill_execution_identity():
    kit, _numeric, _targets = _compiled_program()
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [_event("use_without_execution", "skill_used", 0, execution_id=None)],
        initial_resources={"frost_momentum": 3},
    )
    assert trace["resources"]["frost_momentum"] == 3
    assert trace["spend_receipts"] == []
    result = trace["events"][0]["rules"][0]
    assert result["status"] == "REJECTED"
    assert result["reason_code"] == "MECHANIC_SPEND_EXECUTION_IDENTITY_REQUIRED"


def test_receipt_cannot_cross_a_skill_mode_and_stack_resource_cannot_be_fractional():
    payload = _mechanics().model_dump(mode="python")
    damage_action = payload["skills"]["e"]["actions"].pop()
    payload["skills"]["e"]["modes"] = [{
        "name": "charged_mode",
        "condition": "Synthetic alternate mode.",
        "actions": [damage_action],
        "numeric_fields": [],
    }]
    with pytest.raises(ValidationError):
        CombatSkillKitMechanicIRV2.model_validate(payload)

    kit, _numeric, _targets = _compiled_program()
    fractional = interpret_mechanic_program(
        kit.mechanic_program,
        [MechanicEventV1(
            event_id="fractional_stack",
            event_type="resource_changed",
            at_ms=0,
            resource_deltas={"frost_momentum": Decimal("1.5")},
        )],
    )
    assert fractional["resources"]["frost_momentum"] == 0
    assert fractional["events"][0]["status"] == "REJECTED"
    assert fractional["events"][0]["reason_code"] == "MECHANIC_STACK_RESOURCE_AMOUNT_INVALID"


def test_unknown_resource_reference_fails_typed_validation_before_compilation():
    concept = _concept()
    mechanics_payload = _mechanics().model_dump(mode="python")
    mechanics_payload["skills"]["e"]["actions"][0]["reference_id"] = "missing_resource"
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    with pytest.raises(CreativeIRValidationError):
        validate_mechanics_against_concept(concept, mechanics)


def test_dynamic_damage_base_can_be_omitted_without_creating_a_fake_target():
    payload = _mechanics().model_dump(mode="python")
    payload["skills"]["e"]["actions"][1]["dynamic_scaling"]["include_base"] = False
    mechanics = CombatSkillKitMechanicIRV2.model_validate(payload)
    concept = _concept()
    validate_mechanics_against_concept(concept, mechanics)
    targets = build_numeric_targets(concept, mechanics)
    assert not any(target.key.startswith("damage_e_main_") for target in targets)
    assert any(target.key == "mechanic_e_per_frost" for target in targets)
    numeric, targets = _numeric(concept, mechanics)
    validate_numeric_ir_v2(
        numeric,
        targets,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    program = CombatSkillKitV2.model_validate(kit.model_dump(mode="json")).mechanic_program
    action_id = _dynamic_damage_action_ids(program)[0]
    trace = interpret_mechanic_program(
        program,
        [
            _event("use", "skill_used", 0),
            _event("hit", "direct_hit", 1, target="enemy", sequence=1),
        ],
        initial_resources={"frost_momentum": 2},
    )
    effect = next(item for item in trace["effects"] if item.get("dynamic_resource_scaling"))
    assert effect["dynamic_resource_scaling"]["damage_action_id"] == action_id
    assert Decimal(effect["amount"]) == Decimal("70")


def test_v6_fake_provider_stage_b_stage_c_and_runtime_keep_dynamic_targets_bound(tmp_path):
    concept_payload = _concept_v2().model_dump(mode="json")
    concept_payload["resources"][0]["quantity_kind"] = "discrete_stack"
    concept_payload["core_mechanic"]["rule"] = (
        "Q 消耗当前全部霜势；每实际消耗一层，Q 命中倍率增加一项独立的每层系数。"
    )
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)
    intent_payload = _stage_b_intent_payload(concept, spend_slot="q")
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(intent_payload)
    mechanics = compile_skillkit_mechanic_intent(intent, concept)
    target_catalog = build_numeric_targets(concept, mechanics)
    gain_target_id = next(
        target.key for target in target_catalog
        if target.key.startswith("resource_basic_attack_main_")
    )
    q_base_target_id = next(
        target.key for target in target_catalog
        if target.key.startswith("damage_q_main_")
    )
    c_modifiers = {
        "C1": [{"modifier_id": "c1_cap_add", "target_id": "resource_frost_momentum_cap", "operand_target_id": "mechanic_c1_cap_bonus"}],
        "C2": [{"modifier_id": "c2_q_coefficient_add", "target_id": "mechanic_q_per_frost", "operand_target_id": "mechanic_c2_per_frost_bonus"}],
        "C4": [{"modifier_id": "c4_basic_gain_add", "target_id": gain_target_id, "operand_target_id": "mechanic_c4_gain_bonus"}],
        "C5": [{"modifier_id": "c5_q_coefficient_add", "target_id": "mechanic_q_per_frost", "operand_target_id": "mechanic_c2_per_frost_bonus"}],
        "C6": [{"modifier_id": "c6_q_damage_add", "target_id": q_base_target_id, "operand_target_id": "mechanic_c6_e_base_bonus"}],
    }
    initial, _targets = _authoring_numeric_proposal(
        concept,
        mechanics,
        constellation_modifiers=c_modifiers,
        values_override={
            q_base_target_id: Decimal("180"),
            "mechanic_q_per_frost": Decimal("35"),
        },
    )
    calibration_values = [
        entry.model_copy(update={"value": Decimal("40")})
        if entry.target_id == "mechanic_q_per_frost"
        else entry
        for entry in initial.values
    ]
    calibration_change = CombatNumericCalibrationChangeV1(
        target_id="mechanic_q_per_frost",
        before=Decimal("35"),
        after=Decimal("40"),
        reason="Synthetic Stage C adjustment of the per-spent-stack coefficient.",
        affected_design="Q damage per Frost Momentum actually spent.",
        mechanism_impact="NONE",
    )
    calibrated = initial.model_copy(update={
        "values": calibration_values,
        "design_basis": initial.design_basis.model_copy(update={
            "calibration_changes": [calibration_change],
        }),
    })
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(intent.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(calibrated.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _world = _service(tmp_path, provider)
    input_draft = _create_v6_input_draft(service)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start_v6(client, input_draft.draft_id, input_draft.revision)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "SUCCEEDED", json.dumps(result.get("error"), ensure_ascii=False)
    assert len(provider.requests) == 4
    skill_context = json.loads(provider.requests[1]["messages"][-1]["content"])
    assert skill_context["core_concept"]["resources"][0]["quantity_kind"] == "discrete_stack"
    assert skill_context["mechanic_contract"]["dynamic_resource_scaling_v1"]["formula"].startswith("optional_base_percent_atk")
    initial_context = json.loads(provider.requests[2]["messages"][-1]["content"])
    calibration_context = json.loads(provider.requests[3]["messages"][-1]["content"])
    assert "mechanic_q_per_frost" in {item["key"] for item in initial_context["numeric_targets"]}
    assert calibration_context["calibration_rules"]["dynamic_resource_scaling_v1"]["base_and_per_resource_targets_are_distinct"]
    assert calibration_context["initial_numeric_design"]["values"]

    kit = CombatSkillKitV2.model_validate(result["final_kit"])
    program = kit.mechanic_program
    assert program.dynamic_resource_scaling_version == "dynamic_resource_scaling_v1"
    coefficient_binding = next(item for item in program.numeric_target_bindings if item.target_id == "mechanic_q_per_frost")
    assert program.parameters[coefficient_binding.parameter_id] == Decimal("40")
    assert {item.constellation_id for item in program.constellation_numeric_modifiers} == {"C1", "C2", "C4", "C5", "C6"}
    c3 = next(item for item in kit.constellations if item["id"] == "C3")
    assert c3["progression_modifiers"]["skill_level_bonus"] == 3

    damage_action_id = _dynamic_damage_action_ids(program)[0]
    trace = interpret_mechanic_program(
        program,
        [
            _event("basic_hit", "direct_hit", 0, actor=kit.character_id, slot="basic_attack", action_id="ba-use", execution_id="ba-exec", target="enemy"),
            _event("q_use", "skill_used", 1, actor=kit.character_id, slot="q", action_id="q-use", execution_id="q-exec"),
            _event("q_hit", "direct_hit", 2, actor=kit.character_id, slot="q", action_id="q-use", execution_id="q-exec", target="enemy", sequence=1),
        ],
        initial_resources={"frost_momentum": 5},
        active_constellation_level=6,
    )
    dynamic_effects = [item for item in trace["effects"] if item.get("dynamic_resource_scaling")]
    assert dynamic_effects, json.dumps(trace, ensure_ascii=False, default=str)
    result_effect = dynamic_effects[0]
    assert result_effect["dynamic_resource_scaling"]["damage_action_id"] == damage_action_id
    assert Decimal(trace["spend_receipts"][0]["actual_spent"]) == Decimal("7")
    assert Decimal(result_effect["amount"]) == Decimal("650")
    receipt, = trace["spend_receipts"]
    damage_intent, = trace["damage_intents"]
    assert damage_intent["intent_id"] == result_effect["damage_intent_id"]
    assert damage_intent["damage_action_id"] == damage_action_id
    assert damage_intent["source_skill_id"] == receipt["skill_slot"] == "q"
    assert damage_intent["skill_execution_id"] == receipt["skill_execution_id"] == "q-exec"
    assert damage_intent["source_event_id"] == "q_hit"
    assert damage_intent["target_id"] == "enemy"
    assert damage_intent["scaling"]["receipt_id"] == receipt["receipt_id"]
    assert damage_intent["scaling"]["spend_event_id"] == receipt["event_id"] == "q_use"
    assert damage_intent["scaling"]["actual_spent"] == 7
    assert trace["resources"]["frost_momentum"] == 0
    assert damage_intent["base"]["target_id"] == q_base_target_id
    assert Decimal(damage_intent["base"]["original_value"]) == 180
    assert Decimal(damage_intent["base"]["effective_value"]) == 230
    assert damage_intent["base"]["modifier_ids"] == ["c6_q_damage_add"]
    coefficient = damage_intent["scaling"]["coefficient"]
    assert coefficient["target_id"] == "mechanic_q_per_frost"
    assert coefficient["unit"] == "percent_atk_per_resource"
    assert Decimal(coefficient["original_value"]) == 40
    assert Decimal(coefficient["effective_value"]) == 60
    assert coefficient["modifier_ids"] == ["c2_q_coefficient_add", "c5_q_coefficient_add"]
    assert Decimal(damage_intent["multiplier"]) == 650
    assert damage_intent["unit"] == "percent_atk"
    assert damage_intent["settlement_status"] == "COMPUTED_NOT_SETTLED"
    assert all(event["event_type"] != "damage_settled" for event in trace["events"])

    # Use the persisted Fake Provider candidate and actual D1 trace to enter
    # the isolated D2 store. The authoring database and Resource ledger are
    # upstream evidence and must not take part in the HP transaction.
    from test_combat_damage_settlement import _battle

    battle = _battle(tmp_path, kit, trace, atk=120_000, hp=1_000_000)
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_milli == 1_000_000
    _, attack = battle.admit()
    result = battle.store.settle(battle.battle_id, damage_intent["intent_id"])
    assert result.attack == attack and attack.atk_milli == 120_000
    assert (result.raw_milli, result.applied_milli, result.hp_before_milli, result.hp_after_milli) == (
        780_000, 780_000, 1_000_000, 220_000,
    )
    assert result.spend_receipt_id == receipt["receipt_id"]
    assert result.hit.damage_action_id == damage_action_id
    assert battle.store.receipt(battle.battle_id, damage_intent["intent_id"]) == result
    assert battle.store.settle(battle.battle_id, damage_intent["intent_id"]) == result
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 1
    event, = battle.store.events(battle.battle_id)
    assert event["receipt_id"] == result.receipt_id
    assert len(trace["spend_receipts"]) == 1 and trace["resources"]["frost_momentum"] == 0

    with PersistenceUnitOfWork(service.database_path) as unit:
        after_draft = unit.combat_skillkit_drafts.get(input_draft.draft_id)
    assert after_draft.revision == input_draft.revision
    assert after_draft.payload == input_draft.payload


@pytest.mark.parametrize(("field", "value"), [
    ("operator", "ARBITRARY_EXPRESSION"),
    ("receipt_ref", "unknown_receipt"),
])
def test_invalid_stage_b_dynamic_operator_never_becomes_a_draft_candidate(tmp_path, field, value):
    """An invalid dynamic damage binding fails the Run without touching its Draft."""
    concept_payload = _concept_v2().model_dump(mode="json")
    concept_payload["resources"][0]["quantity_kind"] = "discrete_stack"
    concept_payload["core_mechanic"]["rule"] = (
        "Q 消耗霜势；每实际消耗一层，Q 命中倍率增加每层系数。"
    )
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)
    invalid_intent = _stage_b_intent_payload(concept, spend_slot="q")
    invalid_intent["skills"]["q"]["actions"][1]["dynamic_scaling"][field] = value
    invalid_response = json.dumps(invalid_intent, ensure_ascii=False)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (invalid_response, "stop"),
        (invalid_response, "stop"),
    ])
    service, _world = _service(tmp_path, provider)
    input_draft = _create_v6_input_draft(service)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start_v6(client, input_draft.draft_id, input_draft.revision)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "FAILED"
    assert result.get("final_kit") is None
    assert len(provider.requests) == 3
    with PersistenceUnitOfWork(service.database_path) as unit:
        after_draft = unit.combat_skillkit_drafts.get(input_draft.draft_id)
    assert after_draft.revision == input_draft.revision
    assert after_draft.payload == input_draft.payload
