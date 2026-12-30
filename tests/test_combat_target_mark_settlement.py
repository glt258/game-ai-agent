"""Offline end-to-end contracts for target-scoped Q bonuses and R clear-on-success."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitMechanicIntentIRV1,
    CreativeIRValidationError,
    build_numeric_targets,
    compile_creative_ir_to_skillkit_v2,
    compile_skillkit_mechanic_intent,
    numeric_action_target_id,
    validate_numeric_ir_v2,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from test_combat_dynamic_resource_scaling_v1 import (
    _base_kit,
    _concept,
    _dynamic_damage_action_ids,
    _event,
    _numeric,
    _stage_b_intent_payload,
)
from web.services.combat_designer import _partial_stage_b_semantic_diagnostics


def _inputs():
    concept = _concept()
    resource = concept.resources[0].model_copy(update={"spent_by_slots": ["r"]})
    concept = concept.model_copy(update={"resources": [resource]})
    intent = _stage_b_intent_payload(concept, spend_slot="r")
    mark = {"namespace": "state", "id": "focus_mark"}
    stance = {"namespace": "state", "id": "focus_stance"}
    intent["states"] = [
        {"state": mark, "name": "Focus", "lifecycle": "timed", "purpose": "Qualify this enemy."},
        {"state": stance, "name": "Stance", "lifecycle": "timed", "purpose": "A separate self state."},
    ]
    skills = intent["skills"]
    for slot in ("basic_attack", "e"):
        skills[slot]["actions"].append({
            "kind": "state_apply", "state": mark, "state_operation": "create_after_direct_hit",
            "target": "enemy", "timing_intent": "direct_hit", "trigger_text": "Mark the actual target.",
        })
    skills["q"]["actions"] = [
        {"kind": "state_apply", "state": stance, "state_operation": "create_if_marked_target_exists",
         "target": "self", "timing_intent": "activation", "trigger_text": "Enter stance if a mark exists."},
        {"kind": "damage", "unit": "percent_atk", "target": "all_enemies",
         "timing_intent": "direct_hit", "trigger_text": "Hit all enemies."},
        {"kind": "damage", "unit": "percent_atk", "target": "enemy", "condition_state": mark,
         "timing_intent": "direct_hit", "trigger_text": "Bonus only against each marked target."},
    ]
    skills["r"]["actions"][1].update(timing_intent="activation", condition_state=mark)
    skills["r"]["actions"].append({
        "kind": "state_clear", "state": mark, "target": "enemy", "timing_intent": "activation",
        "state_operation": "clear", "trigger_text": "Clear the same mark after the payoff.",
    })
    return concept, intent


def _program(*, fixed_cost=None, missing_gate=False, second_mark=False):
    concept, payload = _inputs()
    if missing_gate:
        del payload["skills"]["q"]["actions"][2]["condition_state"]
    if second_mark:
        other = {"namespace": "state", "id": "other_mark"}
        payload["states"].append({**payload["states"][0], "state": other, "name": "Other"})
        actions = payload["skills"]["e"]["actions"]
        actions.append({**actions[-1], "state": other})
    if fixed_cost is not None:
        payload["skills"]["r"]["actions"][0]["spend_policy"] = "FIXED"
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept)
    bonus = numeric_action_target_id("q", "main", mechanics.skills["q"].actions[2])
    targets = build_numeric_targets(concept, mechanics)
    r_base = next(item.key for item in targets if item.key.startswith("damage_r_"))
    amounts = {
        bonus: Decimal("42"), r_base: Decimal("100"), "mechanic_r_per_frost": Decimal("35"),
        "state_focus_mark_duration_seconds": Decimal("1"),
    }
    if fixed_cost is not None:
        spend = numeric_action_target_id("r", "main", mechanics.skills["r"].actions[0])
        amounts[spend] = Decimal(fixed_cost)
    numeric, targets = _numeric(concept, mechanics, values_override=amounts)
    validate_numeric_ir_v2(numeric, targets, standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"])
    return compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit()).mechanic_program


def _strike(slot, target, at_ms, execution, **kwargs):
    return _event(
        f"{execution}_{target}_{at_ms}", "skill_used" if slot == "r" else "direct_hit", at_ms,
        target=target, slot=slot, action_id=f"{slot}_action_{execution}", execution_id=execution, **kwargs,
    )


def _damage(trace):
    return [item for item in trace["effects"] if item["effect_type"] == "damage"]


def test_bonus_resolves_once_per_marked_target_without_clearing_then_r_pays_hits_and_clears():
    program = _program()
    trace = interpret_mechanic_program(program, [
        _strike("basic_attack", "first", 0, "basic"),
        _strike("e", "second", 1, "skill"),
        _strike("q", "unmarked", 2, "area"),
        _strike("q", "first", 3, "area"),
        _strike("q", "first", 4, "area"),
        _strike("q", "second", 5, "area"),
        _strike("r", "first", 6, "finisher"),
        _strike("q", "first", 7, "later"),
    ], initial_resources={"frost_momentum": 2})
    assert [(item["source"]["target_id"], Decimal(item["amount"])) for item in _damage(trace)] == [
        ("first", 42), ("second", 42), ("first", 205),
    ]
    receipt, = trace["spend_receipts"]
    assert Decimal(receipt["actual_spent"]) == 3
    assert trace["resources"]["frost_momentum"] == 0
    assert _damage(trace)[-1]["dynamic_resource_scaling"]["receipt_id"] == receipt["receipt_id"]
    assert len(trace["damage_intents"]) == 3
    assert "focus_mark" not in trace["states_by_actor"]["first"]
    assert "focus_mark" in trace["states_by_actor"]["second"]
    assert not any(gap.field_path == "skills.q.actions[0]" for gap in program.capability_gaps)


def _activate_q(at_ms, target=None):
    return _event(
        f"activate_{at_ms}", "skill_used", at_ms, slot="q", target=target,
        action_id="activate_q", execution_id="q_cast",
    )


@pytest.mark.parametrize("target", [None, "different_enemy"])
def test_q_activation_queries_all_live_marks_without_consuming_or_retargeting(target):
    program = _program()
    trace = interpret_mechanic_program(program, [
        _strike("basic_attack", "first", 0, "basic"),
        _strike("e", "second", 1, "skill"),
        _strike("r", "first", 2, "finisher"),
        _activate_q(3, target),
    ])
    assert trace["states"]["focus_stance"]["available"] is True
    assert "focus_mark" not in trace["states_by_actor"]["first"]
    assert "focus_mark" in trace["states_by_actor"]["second"]
    stance = [item for item in trace["effects"] if item.get("state_id") == "focus_stance"]
    assert len(stance) == 1
    assert stance[0]["target"] == "synthetic_role"
    assert stance[0]["source"]["target_id"] == target


@pytest.mark.parametrize("case", ["absent", "expired", "cleared", "invalidated", "missing_gate", "second_mark"])
def test_q_activation_without_an_unambiguous_live_mark_does_not_apply_the_stance(case):
    program = _program(missing_gate=case == "missing_gate", second_mark=case == "second_mark")
    events = [] if case == "absent" else [_strike("e", "first", 0, "skill")]
    if case == "cleared":
        events.append(_strike("r", "first", 2, "finisher"))
    elif case == "invalidated":
        events.append(_event("lost", "target_invalidated", 2, slot=None, target="first"))
    events.append(_activate_q(1000 if case == "expired" else 3))
    trace = interpret_mechanic_program(program, events, initial_resources={"frost_momentum": 2})
    assert "focus_stance" not in trace["states"]
    assert not any(item.get("state_id") == "focus_stance" for item in trace["effects"])
    if case in {"missing_gate", "second_mark"}:
        assert "focus_mark" in trace["states_by_actor"]["first"]
        assert any(gap.field_path == "skills.q.actions[0]" for gap in program.capability_gaps)


def test_q_activation_observes_a_new_mark_after_invalidation():
    trace = interpret_mechanic_program(_program(), [
        _strike("e", "first", 0, "skill"),
        _event("lost", "target_invalidated", 1, slot=None, target="first"),
        _strike("e", "first", 2, "later_skill"),
        _activate_q(3),
    ])
    assert trace["states"]["focus_stance"]["available"] is True


def test_replaying_a_paid_execution_cannot_clear_a_reapplied_or_different_mark():
    trace = interpret_mechanic_program(_program(), [
        _strike("e", "first", 0, "apply"),
        _strike("r", "first", 1, "paid"),
        _strike("basic_attack", "first", 2, "reapply"),
        _strike("e", "second", 3, "other"),
        _strike("r", "first", 4, "paid"),
        _strike("r", "second", 5, "paid"),
    ], initial_resources={"frost_momentum": 3})
    assert len(_damage(trace)) == len(trace["spend_receipts"]) == len(trace["damage_intents"]) == 1
    assert trace["resources"]["frost_momentum"] == 1
    for target in ("first", "second"):
        assert "focus_mark" in trace["states_by_actor"][target]


@pytest.mark.parametrize("fault", ["missing", "other_target", "expired", "unpaid", "bad_receipt"])
def test_failed_r_never_spends_or_clears_the_mark(fault):
    program = _program(fixed_cost=4 if fault == "unpaid" else None)
    options = {}
    if fault == "bad_receipt":
        action_id, = _dynamic_damage_action_ids(program)
        options["damage_application"] = {
            "application_id": "bad-application", "damage_action_id": action_id, "expected_receipt_id": "unrelated",
        }
    target = "other" if fault == "other_target" else "first"
    events = [] if fault == "missing" else [_strike("e", "first", 0, "mark")]
    events.append(_strike("r", target, 1000 if fault == "expired" else 1, "attempt", **options))
    trace = interpret_mechanic_program(program, events, initial_resources={"frost_momentum": 2})
    assert trace["spend_receipts"] == trace["damage_intents"] == _damage(trace) == []
    assert trace["resources"]["frost_momentum"] == 2
    if fault in {"other_target", "unpaid", "bad_receipt"}:
        assert "focus_mark" in trace["states_by_actor"]["first"]


def test_partial_diagnostics_do_not_report_valid_mark_checks_as_consumption():
    concept, payload = _inputs()
    payload["skills"]["support"]["actions"] = []
    diagnostics = _partial_stage_b_semantic_diagnostics(payload, concept)
    assert diagnostics["summary"]["skipped_skill_slots"]
    assert not [item for item in diagnostics["field_errors"] if "condition_state" in item["field_path"]]


@pytest.mark.parametrize("fault", [
    "no_producer", "owner_mark", "q_wrong_target", "q_wrong_event", "wrong_clear_target",
    "different_state", "clear_before_damage", "clear_on_hit",
])
def test_ambiguous_target_or_timing_is_not_accepted(fault):
    concept, payload = _inputs()
    skills = payload["skills"]
    q = skills["q"]["actions"]
    r = skills["r"]["actions"]
    if fault in {"no_producer", "owner_mark"}:
        for slot in ("basic_attack", "e"):
            if fault == "no_producer":
                skills[slot]["actions"].pop()
            else:
                skills[slot]["actions"][-1]["target"] = "self"
    elif fault == "q_wrong_target":
        q[2]["target"] = "all_enemies"
    elif fault == "q_wrong_event":
        q[2]["timing_intent"] = "activation"
    elif fault == "wrong_clear_target":
        r[2]["target"] = "self"
    elif fault == "different_state":
        r[2]["state"] = payload["states"][1]["state"]
    elif fault == "clear_before_damage":
        r[1], r[2] = r[2], r[1]
    elif fault == "clear_on_hit":
        r[2]["timing_intent"] = "direct_hit"
    with pytest.raises(CreativeIRValidationError) as raised:
        compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept)
    assert any(
        item["rule_code"] == "DAMAGE_STATE_CONDITION_EVENT_INVALID"
        for item in raised.value.details["issues"]
    )


def test_marked_r_does_not_accept_an_unbound_payment():
    concept, payload = _inputs()
    payload["skills"]["r"]["actions"][1]["dynamic_scaling"]["receipt_ref"] = "wrong_receipt"
    with pytest.raises(ValidationError, match="unknown spend receipt"):
        compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept)


def test_unavailable_mark_producers_cannot_authorize_conditional_q_or_an_r_clear():
    concept, payload = _inputs()
    for slot in ("basic_attack", "e"):
        payload["skills"][slot]["actions"][-1].update(
            timing_intent=None, runtime_gap="The required producer event is not executable.",
        )
    with pytest.raises(CreativeIRValidationError) as raised:
        compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept)
    assert {
        issue["field_path"] for issue in raised.value.details["issues"]
        if issue["rule_code"] == "DAMAGE_STATE_CONDITION_EVENT_INVALID"
    } == {"skills.q.actions[2].condition_state.id", "skills.r.actions[1].condition_state.id"}
