"""D1 verification through the compiled SkillKit and its public runtime seams."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2
from combat_semantics.damage_intent import DamageIntentV1
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import MechanicProgramV1
from combat_semantics.mechanic_verification import verify_mechanism
from web.services.combat_designer import simulate_combat_skillkits
from test_combat_dynamic_resource_scaling_v1 import _compiled_program, _dynamic_damage_action_ids, _event
from test_combat_mechanism_integrity import kit as legacy_kit


def test_explicit_damage_applications_select_one_compiled_action_and_share_one_receipt():
    kit, _, targets = _compiled_program(multiple_damage_actions=True)
    program = kit.mechanic_program
    first_action, second_action = _dynamic_damage_action_ids(program)
    events = [_event("use", "skill_used", 0)]
    for action_id, segment, at_ms in ((first_action, "part-a", 1), (second_action, "part-b", 2)):
        events.append({
            **_event(segment, "direct_hit", at_ms, target="enemy").model_dump(mode="json"),
            "damage_application": {"damage_action_id": action_id, "application_id": segment},
        })

    trace = interpret_mechanic_program(program, events, initial_resources={"frost_momentum": 3})
    first, second = trace["damage_intents"]
    assert [first["damage_action_id"], second["damage_action_id"]] == [first_action, second_action]
    assert [first["application_id"], second["application_id"]] == ["part-a", "part-b"]
    assert first["intent_id"] != second["intent_id"]
    assert {first["base"]["target_id"], second["base"]["target_id"]} == {
        item.key for item in targets if item.key.startswith("damage_e_main_")
    }
    receipt, = trace["spend_receipts"]
    for intent in (first, second):
        assert intent["scaling"]["receipt_id"] == receipt["receipt_id"]
        assert Decimal(intent["scaling"]["actual_spent"]) == 3
        assert Decimal(intent["multiplier"]) == 285
        assert intent["settlement_status"] == "COMPUTED_NOT_SETTLED"
    assert trace["resources"]["frost_momentum"] == 0
    assert trace["execution_evidence"]["resource_changes"] == 1
    assert len(trace["effects"]) == 2
    assert all(event["event_type"] != "damage_settled" for event in trace["events"])


def test_historical_fixed_damage_has_an_intent_without_a_spend_receipt():
    payload = legacy_kit().model_dump(mode="json")
    payload.pop("execution_backend")
    payload["skills"]["e"].update({
        "base_level": 2,
        "level_scaling": {"old_e_ratio": [90, *([100] * 14)]},
        "effects": [{
            "effect_id": "old_e_hit", "event": "direct_hit", "operation": "deal_damage",
            "target": "event_target", "unit": "ATK_PERCENT",
            "source": {"source_skill_id": "historical_e"},
            "details": {"multiplier_key": "old_e_ratio"},
        }],
    })
    kit = CombatSkillKitV2.model_validate(payload)
    result = simulate_combat_skillkits(
        [kit],
        [
            {"kind": "use_skill", "at_ms": 0, "actor_id": "a", "skill_id": "e", "source_action_id": "cast-e"},
            {"kind": "direct_hit", "at_ms": 1, "actor_id": "a", "source_action_id": "cast-e",
             "target_id": "enemy", "legal": True, "cause_damage_id": "original_hit"},
        ],
        team_rules={}, initial_active_actor_id="a", initial_support_meter=0, constellations={},
    )
    intent, = result["damage_intents"]
    assert intent["damage_action_id"] == "old_e_hit"
    assert intent["skill_execution_id"] == "cast-e"
    assert intent["application_id"] == "original_hit"
    assert Decimal(intent["base"]["original_value"]) == 90
    assert intent["base"]["source_path"] == "skills.e.level_scaling.old_e_ratio"
    assert Decimal(intent["multiplier"]) == 100
    assert intent["unit"] == "percent_atk"
    assert intent["scaling"] is None
    assert intent["settlement_status"] == "COMPUTED_NOT_SETTLED"
    assert result["events"][1]["damage"][0]["amount_percent_atk"] == 100


def test_studio_routes_explicit_occurrences_to_the_compiled_actions():
    kit, _, _ = _compiled_program(multiple_damage_actions=True)
    first, second = _dynamic_damage_action_ids(kit.mechanic_program)
    actor_id = kit.character_id
    events = [{
        "kind": "use_skill", "at_ms": 0, "actor_id": actor_id,
        "skill_id": "e", "source_action_id": "cast-e",
    }]
    for time, action_id in ((1, second), (2, first)):
        events.append({
            "kind": "direct_hit", "at_ms": time, "actor_id": actor_id,
            "source_action_id": "cast-e", "target_id": "enemy", "legal": True,
            "damage_application": {"damage_action_id": action_id, "application_id": f"part-{time}"},
        })
    result = simulate_combat_skillkits(
        [kit], events, team_rules={"resource_values": {actor_id: {"frost_momentum": 5}}},
        initial_active_actor_id=actor_id, initial_support_meter=0, constellations={},
    )
    trace = result["generic_mechanic"]["traces_by_actor"][actor_id]
    assert result["damage_intents"] == trace["damage_intents"]
    assert [intent["damage_action_id"] for intent in result["damage_intents"]] == [second, first]
    assert [Decimal(intent["multiplier"]) for intent in result["damage_intents"]] == [355, 355]
    assert {intent["scaling"]["receipt_id"] for intent in result["damage_intents"]} == {trace["spend_receipts"][0]["receipt_id"]}
    assert result["resources"][actor_id]["frost_momentum"] == 0


def test_legacy_fixed_actions_can_be_selected_without_consuming_the_other_segment():
    payload = legacy_kit().model_dump(mode="json")
    payload["skills"]["e"]["effects"] = [
        {
            "effect_id": action_id, "event": "direct_hit", "operation": "deal_damage",
            "target": "event_target", "source": {"source_skill_id": "e"},
            "amount": amount, "unit": "percent_atk", "once_per_action": True,
        }
        for action_id, amount in (("old_e_start", 101), ("old_e_end", 105))
    ]
    kit = CombatSkillKitV2.model_validate(payload)
    events = [{"kind": "use_skill", "at_ms": 0, "actor_id": "a", "skill_id": "e", "source_action_id": "cast-e"}]
    for at_ms, action_id in enumerate(("wrong_action", "old_e_end", "old_e_start"), start=1):
        events.append({
            "kind": "direct_hit", "at_ms": at_ms, "source_action_id": "cast-e", "target_id": "enemy", "legal": True,
            "damage_application": {"damage_action_id": action_id, "application_id": f"part-{at_ms}"},
        })
    result = simulate_combat_skillkits(
        [kit], events, team_rules={}, initial_active_actor_id="a", initial_support_meter=0, constellations={},
    )
    assert result["events"][1]["reason_code"] == "MECHANIC_DAMAGE_ACTION_UNKNOWN"
    assert result["events"][1]["outcome"] == "REJECTED"
    assert [item["damage_action_id"] for item in result["damage_intents"]] == ["old_e_end", "old_e_start"]
    assert [Decimal(item["multiplier"]) for item in result["damage_intents"]] == [105, 101]
    assert all(len(event["damage"]) == 1 for event in result["events"][2:])
    assert all(item["scaling"] is None for item in result["damage_intents"])


def test_fixed_program_intent_records_the_exact_parameter_modifier():
    program = MechanicProgramV1.model_validate({
        "owner_actor_id": "synthetic_role",
        "parameters": {"impact_ratio": 120},
        "parameter_units": {"impact_ratio": "percent_atk"},
        "numeric_target_bindings": [{
            "target_id": "damage_e_impact", "binding_kind": "parameter",
            "parameter_id": "impact_ratio", "unit": "percent_atk",
        }],
        "rules": [{
            "rule_id": "fixed_impact", "event_type": "direct_hit", "actor_scope": "owner",
            "conditions": [{
                "condition_id": "e_only", "expression": {
                    "operator": "skill_slot", "actor_scope": "owner", "expected_skill_slot": "e",
                },
            }],
            "operations": [{
                "operation_id": "emit_impact", "operation": "emit_effect", "effect": {
                    "effect_id": "e_impact", "effect_type": "damage", "target": "target",
                    "amount_parameter_id": "impact_ratio", "unit": "percent_atk",
                },
            }],
        }],
        "constellation_modifiers": [{
            "modifier_id": "c1_impact_add", "constellation_id": "C1", "rule_id": "fixed_impact",
            "operation": "add_parameter", "parameter_id": "impact_ratio", "value": 5,
        }],
    })
    trace = interpret_mechanic_program(
        program, [_event("fixed-hit", "direct_hit", 0, target="enemy")], active_constellation_level=1,
    )
    intent, = trace["damage_intents"]
    assert intent["base"]["target_id"] == "damage_e_impact"
    assert intent["base"]["modifier_ids"] == ["c1_impact_add"]
    assert Decimal(intent["base"]["original_value"]) == 120
    assert Decimal(intent["multiplier"]) == 125
    assert intent["scaling"] is None
    assert trace["effects"][0]["damage_intent_id"] == intent["intent_id"]
    assert trace["spend_receipts"] == []


def test_only_bound_damage_action_records_its_constellation_modifier():
    kit, _, _ = _compiled_program(multiple_damage_actions=True)
    target_id = next(
        operation.dynamic_damage.base_target_id
        for rule in kit.mechanic_program.rules for operation in rule.operations if operation.dynamic_damage
    )
    kit, _, _ = _compiled_program(
        multiple_damage_actions=True,
        constellations={"C6": [{
            "modifier_id": "c6_one_action", "target_id": target_id,
            "operand_target_id": "mechanic_c6_e_base_bonus",
        }]},
        initial_values={"mechanic_c6_e_base_bonus": Decimal("50")},
    )
    actions = _dynamic_damage_action_ids(kit.mechanic_program)
    events = [_event("use", "skill_used", 0)] + [
        _event(f"part-{at_ms}", "direct_hit", at_ms, target="enemy", damage_application={
            "damage_action_id": action_id, "application_id": f"part-{at_ms}",
        })
        for at_ms, action_id in enumerate(actions, start=1)
    ]
    trace = interpret_mechanic_program(
        kit.mechanic_program, events, initial_resources={"frost_momentum": 3}, active_constellation_level=6,
    )
    affected, other = sorted(trace["damage_intents"], key=lambda item: item["base"]["target_id"] != target_id)
    assert affected["base"]["target_id"] == target_id
    assert affected["base"]["modifier_ids"] == ["c6_one_action"]
    assert Decimal(affected["multiplier"]) == 335
    assert other["base"]["target_id"] != target_id
    assert other["base"]["modifier_ids"] == []
    assert Decimal(other["multiplier"]) == 285


def test_unselected_multi_damage_event_is_rejected_instead_of_fanning_out():
    kit, _, _ = _compiled_program(multiple_damage_actions=True)
    trace = interpret_mechanic_program(
        kit.mechanic_program, [_event("use", "skill_used", 0), _event("ambiguous", "direct_hit", 1, target="enemy")],
        initial_resources={"frost_momentum": 3},
    )
    assert trace["spend_receipts"][0]["actual_spent"] == "3"
    assert trace["effects"] == trace["damage_intents"] == []
    assert trace["events"][1]["reason_code"] == "MECHANIC_DAMAGE_ACTION_AMBIGUOUS"


def test_replay_keeps_one_intent_per_occurrence_and_conflicts_are_not_emitted():
    kit, _, _ = _compiled_program(multiple_damage_actions=True)
    first, second = _dynamic_damage_action_ids(kit.mechanic_program)
    events = [
        _event("first-use", "skill_used", 0),
        _event("first-delivery", "direct_hit", 1, target="enemy", damage_application={
            "damage_action_id": first, "application_id": "shared-occurrence",
        }),
        _event("redelivery", "direct_hit", 2, target="enemy", damage_application={
            "damage_action_id": first, "application_id": "shared-occurrence",
        }),
        _event("conflicting-delivery", "direct_hit", 3, target="enemy", damage_application={
            "damage_action_id": second, "application_id": "shared-occurrence",
        }),
        _event("new-part", "direct_hit", 4, target="enemy", damage_application={
            "damage_action_id": first, "application_id": "different-occurrence",
        }),
        _event("new-use", "skill_used", 5, execution_id="new-execution", action_id="new-cast"),
        _event("new-use-part", "direct_hit", 6, execution_id="new-execution", action_id="new-cast", target="enemy", damage_application={
            "damage_action_id": first, "application_id": "shared-occurrence",
        }),
    ]
    trace = interpret_mechanic_program(kit.mechanic_program, events, initial_resources={"frost_momentum": 3})
    same_trace = interpret_mechanic_program(kit.mechanic_program, list(reversed(events)), initial_resources={"frost_momentum": 3})
    assert trace["damage_intents"] == same_trace["damage_intents"]
    intents = trace["damage_intents"]
    assert len({intent["intent_id"] for intent in intents}) == len(intents) == 3
    assert [Decimal(intent["multiplier"]) for intent in intents] == [285, 285, 180]
    assert intents[0]["scaling"]["receipt_id"] == intents[1]["scaling"]["receipt_id"]
    assert intents[0]["scaling"]["receipt_id"] != intents[2]["scaling"]["receipt_id"]
    assert any(rule["status"] == "IDEMPOTENT_REPLAY" for rule in trace["events"][2]["rules"])
    assert any(rule.get("reason_code") == "MECHANIC_DAMAGE_APPLICATION_CONFLICT" for rule in trace["events"][3]["rules"])


@pytest.mark.parametrize(("case", "reason"), [
    ("unknown_action", "MECHANIC_DAMAGE_ACTION_UNKNOWN"),
    ("wrong_mode", "MECHANIC_DAMAGE_ACTION_SCOPE_MISMATCH"),
    ("wrong_skill", "MECHANIC_DAMAGE_ACTION_SCOPE_MISMATCH"),
    ("wrong_receipt", "MECHANIC_SPEND_RECEIPT_ID_MISMATCH"),
    ("wrong_execution", "MECHANIC_SPEND_RECEIPT_UNAVAILABLE"),
    ("wrong_source_action", "MECHANIC_SPEND_RECEIPT_SCOPE_MISMATCH"),
    ("before_spend", "MECHANIC_SPEND_RECEIPT_UNAVAILABLE"),
])
def test_bad_damage_binding_leaves_no_claim_of_execution(case, reason):
    kit, _, _ = _compiled_program()
    action_id, = _dynamic_damage_action_ids(kit.mechanic_program)
    application = {"damage_action_id": action_id, "application_id": "part"}
    if case == "unknown_action":
        application["damage_action_id"] = "nonexistent-damage-action"
    if case == "wrong_receipt":
        application["expected_receipt_id"] = "spend_receipt_v1:unrelated"
    hit = _event(
        "hit", "direct_hit", 0 if case == "before_spend" else 2, target="enemy",
        slot="q" if case == "wrong_skill" else "e",
        mode_id="different_mode" if case == "wrong_mode" else None,
        execution_id="other-execution" if case == "wrong_execution" else "e-execution",
        action_id="other-cast" if case == "wrong_source_action" else "e-exec",
        damage_application=application,
    )
    trace = interpret_mechanic_program(kit.mechanic_program, [_event("use", "skill_used", 1), hit], initial_resources={"frost_momentum": 3})
    assert trace["damage_intents"] == trace["effects"] == []
    hit_record = next(event for event in trace["events"] if event["event_id"] == "hit")
    assert reason in {hit_record.get("reason_code"), *(rule.get("reason_code") for rule in hit_record.get("rules", []))}
    assert trace["spend_receipts"][0]["actual_spent"] == "3"
    assert trace["resources"]["frost_momentum"] == 0


@pytest.mark.parametrize(("case", "reason"), [
    ("receipt", "SPEND_RECEIPT_UNKNOWN"),
    ("resource", "SPEND_RECEIPT_RESOURCE_MISMATCH"),
    ("base_target", "DYNAMIC_DAMAGE_BASE_TARGET_INVALID"),
    ("coefficient_target", "DYNAMIC_DAMAGE_COEFFICIENT_TARGET_INVALID"),
    ("order", "SPEND_RECEIPT_OPERATION_ORDER_INVALID"),
    ("duplicate_action", "DAMAGE_ACTION_ID_DUPLICATE"),
])
def test_compiled_program_rejects_unverifiable_damage_references(case, reason):
    kit, _, _ = _compiled_program(multiple_damage_actions=(case == "duplicate_action"))
    data = kit.mechanic_program.model_dump(mode="json")
    consumers = [rule for rule in data["rules"] if any(op["operation"] == "emit_dynamic_damage" for op in rule["operations"])]
    operation, = consumers[0]["operations"]
    binding = operation["dynamic_damage"]
    if case == "receipt":
        binding["receipt_ref"] = "unknown_receipt"
    elif case == "resource":
        binding["resource_id"] = "unknown_resource"
    elif case == "base_target":
        binding["base_target_id"] = "missing_target"
    elif case == "coefficient_target":
        data["numeric_target_bindings"] = [target for target in data["numeric_target_bindings"] if target["unit"] != "percent_atk_per_resource"]
    elif case == "order":
        producer = next(rule for rule in data["rules"] if any(op["operation"] == "resource_spend_receipt" for op in rule["operations"]))
        producer["operations"].insert(0, operation)
        data["rules"].remove(consumers[0])
    else:
        consumers[1]["operations"][0]["dynamic_damage"]["damage_action_id"] = binding["damage_action_id"]
    with pytest.raises(ValidationError, match=reason):
        MechanicProgramV1.model_validate(data)


def test_computed_intent_cannot_clear_the_formal_settlement_gap():
    kit, _, _ = _compiled_program()
    action_id, = _dynamic_damage_action_ids(kit.mechanic_program)
    trace = interpret_mechanic_program(
        kit.mechanic_program,
        [_event("cast", "skill_used", 0), _event("hit", "direct_hit", 1, target="enemy")],
        initial_resources={"frost_momentum": 3},
    )
    payload, = trace["damage_intents"]
    assert DamageIntentV1.model_validate(payload).multiplier == 285
    with pytest.raises(ValidationError):
        DamageIntentV1.model_validate({**payload, "settlement_status": "DAMAGE_SETTLED"})
    with pytest.raises(ValidationError, match="multiplier does not match"):
        DamageIntentV1.model_validate({**payload, "multiplier": "286"})
    with pytest.raises(ValidationError, match="ID does not match its application binding"):
        DamageIntentV1.model_validate({**payload, "damage_action_id": "wrong_binding"})
    result = verify_mechanism(kit, replay=lambda _kit, _scenario: trace)
    assert result["verified"] is False
    assert any(
        gap["gap_id"] == "RECORD_ONLY_EFFECT" and gap.get("damage_action_id") == action_id
        and gap["missing_capability"] == "combat_damage_settlement"
        for gap in result["capability_gaps"]
    )
