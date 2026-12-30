"""Exercise the Studio event adapter without a provider or a persistent world."""

from decimal import Decimal

import pytest
from test_combat_dynamic_resource_scaling_v1 import (
    _base_kit,
    _concept,
    _gated_dynamic_r_program,
    _numeric,
    _stage_b_intent_payload,
)

from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitMechanicIntentIRV1,
    CreativeIRValidationError,
    build_numeric_targets,
    compile_creative_ir_to_skillkit_v2,
    compile_skillkit_mechanic_intent,
    normalize_stage_b_response_v2,
)
from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2
from web.services.combat_designer import evaluate_combat_skillkit, simulate_combat_skillkits


def _kit(*, window=4000, charges=None, actor="synthetic_role"):
    """Use separate first-hit income and second-hit mark observers on the same E."""
    raw = _base_kit()
    raw.pop("_numeric_growth_curve_snapshot")
    program = _gated_dynamic_r_program().model_dump(mode="json")
    program["owner_actor_id"] = actor
    program["recast_window_ms"] = window
    for rule in program["rules"]:
        if rule["event_type"] != "direct_hit":
            continue
        if rule["operations"][0]["operation"] == "resource_delta":
            rule["conditions"][0]["expression"]["expected_skill_slot"] = "e"
        elif window is not None:
            rule["event_type"] = "second_hit"
    raw.update(
        character_id=actor, execution_backend="generic", mechanic_program=program,
        skills={slot: {"name": slot} for slot in ("basic_attack", "passive", "e", "q", "support", "r")},
    )
    raw["skills"]["e"].update(cooldown_seconds=8, charges=charges)
    return CombatSkillKitV2.model_validate(raw)


def _simulate(events, *kits):
    return simulate_combat_skillkits(
        list(kits) or [_kit()], events, team_rules={},
        initial_active_actor_id="synthetic_role", initial_support_meter=0, constellations={},
    )


def _cast(action_id, at, slot="e", **extra):
    return {"kind": "use_skill", "source_action_id": action_id, "skill_id": slot, "at_ms": at, **extra}


def _hit(action_id, at, target="enemy", **extra):
    return {
        "kind": "direct_hit", "source_action_id": action_id, "legal": True,
        "target_id": target, "at_ms": at, **extra,
    }


def _trace(result):
    return result["generic_mechanic"]["traces_by_actor"]["synthetic_role"]


def _two_press_intent():
    """Mirror a stored proposal without relying on any private names or samples."""
    concept = _concept()
    resource = concept.resources[0].model_copy(update={
        "spent_by_slots": ["r"], "gained_by_slots": ["basic_attack", "e"],
    })
    concept = concept.model_copy(update={"resources": [resource]})
    payload = _stage_b_intent_payload(concept, spend_slot="r")
    entry = {"namespace": "state", "id": "entry_stance"}
    mark = {"namespace": "state", "id": "recast_mark"}
    payload["states"] = [
        {"lifecycle": "persistent", "state": entry, "name": "Stance", "purpose": "Applied at entry"},
        {"lifecycle": "timed", "state": mark, "name": "Mark", "purpose": "Unlock a targeted payoff"},
    ]
    skills = payload["skills"]
    skills["passive"]["actions"] = [{
        "kind": "state_apply", "state": entry, "state_operation": "create", "target": "self",
        "trigger_text": "入战时", "timing_intent": None, "runtime_gap": "当前事件表没有独立的入战事件。",
    }]
    skills["e"].update(
        activation_cost_mode="COOLDOWN", numeric_fields=["cooldown_seconds"],
        recast_window_ms=4000, recast_repeats_gain=True,
    )
    skills["e"]["actions"].extend([
        {"kind": "resource_gain", "resource": {"namespace": "resource", "id": resource.resource_id},
         "target": "self", "trigger_text": "Gain on hit", "timing_intent": "direct_hit"},
        {"kind": "damage", "target": "selected_enemy", "unit": "percent_atk",
         "trigger_text": "Recast projectile connects", "timing_intent": "second_hit"},
        {"kind": "state_apply", "state": mark, "state_operation": "create_after_direct_hit",
         "target": "enemy", "trigger_text": "Recast projectile connects", "timing_intent": "second_hit"},
    ])
    skills["r"]["actions"][1].update(
        target="selected_enemy", timing_intent="activation", condition_state=mark,
    )
    normalized, operations = normalize_stage_b_response_v2(payload, concept)
    assert [item["rule"] for item in operations] == ["PASSIVE_COMBAT_START"]
    assert normalize_stage_b_response_v2(normalized, concept) == (normalized, [])
    return concept, normalized


@pytest.mark.parametrize("shared", [True, False])
def test_typed_entry_and_second_hit_run_end_to_end_with_exact_resource_binding(shared):
    concept, payload = _two_press_intent()
    payload["skills"]["e"]["recast_repeats_gain"] = shared
    mechanics = compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept)
    targets = build_numeric_targets(concept, mechanics)
    r_base = next(item.key for item in targets if item.key.startswith("damage_r_"))
    numeric, _ = _numeric(concept, mechanics, values_override={
        "skill_e_cooldown_seconds": Decimal(8), r_base: Decimal(100),
        "mechanic_r_per_frost": Decimal(35), "state_recast_mark_duration_seconds": Decimal(2),
    })
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    assert kit.mechanic_program.recast_window_ms == 4000
    # The same kit must also survive the Studio gate before simulation.
    assert any(state.state_id == "entry_stance" and state.lifecycle == "persistent"
               for state in kit.mechanic_program.states)
    assert not any(finding["code"] == "SKILL_STATE_EXPIRY_MISSING"
                   for finding in evaluate_combat_skillkit(kit)["findings"])
    for state_id in ("undeclared", "recast_mark"):
        invalid = kit.model_copy(deep=True)
        invalid.skills["passive"].state_transitions[0]["state_id"] = state_id
        assert any(finding["code"] == "SKILL_STATE_EXPIRY_MISSING"
                   for finding in evaluate_combat_skillkit(invalid)["findings"])
    assert kit.skills["e"].source_details["recast_window_ms"] == 4000
    assert not any(gap.field_path and ".timing_intent" in gap.field_path for gap in kit.mechanic_program.capability_gaps)
    steps = [_cast("first", 0), _hit("first", 50), _cast("second", 4000, recast_of="first")]
    early = _trace(_simulate([*steps, _cast("blocked", 4100, "r", target_id="boss")], kit))
    assert [event["event_type"] for event in early["events"]].count("combat_start") == 1
    assert "entry_stance" in early["states"]
    assert early["resources"]["frost_momentum"] == 1
    assert not early["spend_receipts"]
    result = _simulate([
        *steps, _hit("second", 4300, "boss"), _hit("second", 4301, "boss"),
        _cast("wrong", 4400, "r", target_id="other"), _cast("payoff", 4500, "r", target_id="boss"),
    ], kit)
    trace = _trace(result)
    assert result["events"][4]["outcome"] == "REJECTED"
    assert [item["event_type"] for item in trace["events"]].count("second_hit") == 1
    receipt, = trace["spend_receipts"]
    assert receipt["source_action_id"] == "payoff"
    assert Decimal(receipt["actual_spent"]) == (2 if shared else 1)
    assert trace["resources"]["frost_momentum"] == 0
    assert [effect["target"] for effect in trace["effects"] if effect.get("state_id") == "recast_mark"] == ["boss"]
    assert [Decimal(str(effect["amount"])) for effect in trace["effects"] if effect["effect_type"] == "damage"] == [
        180, 170 if shared else 135,
    ]


@pytest.mark.parametrize("case", ["no_window", "no_gain", "wrong_target", "wrong_slot", "entry_enemy"])
def test_typed_recast_rejects_missing_or_ambiguous_evidence(case):
    concept, payload = _two_press_intent()
    skills = payload["skills"]
    if case == "no_window":
        skills["e"].pop("recast_window_ms")
    elif case == "no_gain":
        skills["e"]["actions"].pop(1)
    elif case == "wrong_target":
        skills["e"]["actions"][2]["target"] = "all_enemies"
    elif case == "wrong_slot":
        skills["q"]["actions"][0]["timing_intent"] = "second_hit"
    else:
        skills["passive"]["actions"][0]["target"] = "enemy"
    with pytest.raises(CreativeIRValidationError):
        compile_skillkit_mechanic_intent(CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept)


@pytest.mark.parametrize("charges", [None, 1])
def test_second_press_shares_cooldown_and_only_its_legal_hit_opens_r(charges):
    result = _simulate([
        _cast("first", 0), _hit("first", 1), _cast("early_r", 2, "r", target_id="enemy"),
        _cast("throw", 4000, recast_of="first"), _hit("throw", 4200),
        _cast("wrong_r", 4300, "r", target_id="another"),
        _cast("qualified_r", 4400, "r", target_id="enemy"),
        _cast("too_soon", 7999), _cast("fresh", 8000),
    ], _kit(charges=charges))
    assert [item["outcome"] for item in result["events"]] == ["ACCEPTED"] * 7 + ["REJECTED", "ACCEPTED"]
    assert result["events"][2]["settlement_status"] == "NOT_QUALIFIED"
    assert result["events"][5]["settlement_status"] == "NOT_QUALIFIED"
    assert result["events"][6]["settlement_status"] == "APPLIED"
    trace = _trace(result)
    receipt, = trace["spend_receipts"]
    assert receipt["source_action_id"] == "qualified_r"
    assert Decimal(receipt["actual_spent"]) == 1
    assert [Decimal(item["amount"]) for item in trace["effects"] if item["effect_type"] == "damage"] == [135]
    by_type = {item["event_type"]: item for item in trace["events"]}
    assert by_type["second_cast"]["source"]["cause_event_id"] == "sim:0:skill_used"
    assert by_type["second_hit"]["source"]["cause_event_id"] == "sim:3:second_cast"
    assert by_type["second_hit"]["source"]["target_id"] == "enemy"


@pytest.mark.parametrize("bad_cast", [
    _cast("bad", 10, recast_of="unknown"),
    _cast("bad", 0, recast_of="first"),
    _cast("bad", 4001, recast_of="first"),
    _cast("bad", 10, "q", recast_of="first"),
    _cast("bad", 10, mode="another", recast_of="first"),
    _cast("first", 10, recast_of="first"),
    _cast("bad", 10, recast_of="first", damage_application={"application_id": "unsafe"}),
])
def test_invalid_recast_never_unlocks_the_mark(bad_cast):
    result = _simulate([_cast("first", 0), bad_cast])
    assert result["events"][-1]["outcome"] == "REJECTED"
    assert not any(item["event_type"] == "second_cast" for item in _trace(result)["events"])


def test_recast_is_owner_bound_and_unavailable_to_old_programs():
    result = _simulate([
        _cast("first", 0), {"kind": "switch", "actor_id": "other", "at_ms": 1},
        _cast("other_second", 2, recast_of="first"),
    ], _kit(), _kit(actor="other"))
    assert result["events"][-1]["outcome"] == "REJECTED"
    ordinary = _simulate([
        _cast("first", 0), _cast("bad", 8000, recast_of="first"), _cast("fresh", 8000),
    ], _kit(window=None))
    assert [row["outcome"] for row in ordinary["events"]] == ["ACCEPTED", "REJECTED", "ACCEPTED"]


def test_duplicate_presses_spoofed_hits_and_misses_do_not_create_or_refresh_a_mark():
    result = _simulate([
        _cast("first", 0), _hit("first", 1, mechanic_parameters={"second_hit": True}),
        _cast("second", 2, recast_of="first", target_id="enemy"),
        _cast("third", 3, recast_of="first"), _cast("fourth", 4, recast_of="second"),
        _hit("second", 5, legal=False), _hit("second", 6, target=None), _hit("second", 7, target="wrong"),
        _cast("missed", 8, "r", target_id="enemy"), _hit("second", 9),
        _hit("second", 800, cause_damage_id="different"), _cast("expired", 1010, "r", target_id="enemy"),
    ])
    assert [row["outcome"] for row in result["events"]] == (
        ["ACCEPTED"] * 3 + ["REJECTED"] * 5 + ["ACCEPTED"] * 2 + ["REJECTED", "ACCEPTED"]
    )
    trace = _trace(result)
    assert not trace["spend_receipts"]
    assert trace["resources"]["frost_momentum"] == 1
    assert sum(row["event_type"] == "second_hit" for row in trace["events"]) == 1


def _custom_e_income(event_type):
    """Both the explicit parameter and the typed first-hit amount start at one."""
    concept, payload = _two_press_intent()
    # Isolate the two competing E bindings. The optional R gate deliberately
    # disallows any hand-written rules on the same mechanic program.
    payload["skills"]["r"]["actions"][1].pop("condition_state")
    program = payload["mechanic_program"]
    program["parameters"].append({
        "parameter_id": "explicit_income", "unit": "resource_units", "purpose": "Gain per E hit.",
    })
    program["rules"].append({
        "rule_id": "explicit_income_rule", "event_type": event_type, "actor_scope": "owner",
        "conditions": [{
            "condition_id": "source_e",
            "expression": {"operator": "skill_slot", "actor_scope": "owner", "expected_skill_slot": "e"},
        }],
        "operations": [{
            "operation_id": "explicit_gain", "operation": "resource_delta", "direction": "gain",
            "resource_id": "frost_momentum", "amount_parameter_id": "explicit_income",
        }],
    })
    intent = CombatSkillKitMechanicIntentIRV1.model_validate(payload)
    mechanics = compile_skillkit_mechanic_intent(intent, concept)
    numeric, _ = _numeric(concept, mechanics)
    return compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())


def test_recast_reuses_the_explicit_first_hit_parameter_even_if_the_first_press_misses():
    kit = _custom_e_income("direct_hit")
    steps = [_cast("first", 0), _cast("second", 200, recast_of="first"), _hit("second", 300)]
    assert _trace(_simulate(steps, kit))["resources"]["frost_momentum"] == 1
    steps.insert(1, _hit("first", 100))
    assert _trace(_simulate(steps, kit))["resources"]["frost_momentum"] == 2
    parameter_ids = [
        op.amount_parameter_id for rule in kit.mechanic_program.rules if rule.event_type == "second_hit"
        for op in rule.operations if op.operation == "resource_delta"
    ]
    assert parameter_ids == ["explicit_income"]


def test_recast_rejects_a_second_resource_parameter_even_when_its_current_value_matches():
    # The numeric phase can change the two targets independently. Resolving
    # both on the second hit silently doubled the authored resource gain.
    with pytest.raises(CreativeIRValidationError) as failure:
        _custom_e_income("second_hit")
    assert failure.value.reason_code == "TYPED_RESOURCE_PROGRAM_CONFLICT"
