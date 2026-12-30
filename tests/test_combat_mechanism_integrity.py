"""Counterexamples for truthful mechanism validation and actor ownership."""

import pytest

from character_intelligence.combat_skillkit_v2 import (
    CombatSkillKitV2, CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import MechanicProgramV1
from web.services.combat_designer import evaluate_combat_skillkit


def event(identity="event", actor="a", kind="skill_used", at=0, **extra):
    return {
        "event_id": identity,
        "event_type": kind,
        "at_ms": at,
        "source": {
            "actor_id": actor,
            "skill_slot": "e",
            "source_action_id": identity,
            "target_id": "enemy",
        },
        **extra,
    }


def program(rules=None, **extra):
    return MechanicProgramV1.model_validate({"owner_actor_id": "a", "rules": rules or [], **extra})


def rule(operations, conditions=None, identity="rule_one", kind="skill_used"):
    return {
        "rule_id": identity,
        "event_type": kind,
        "conditions": conditions or [],
        "operations": operations,
    }


def kit(mechanic=None):
    return CombatSkillKitV2.model_validate(
        {
            "character_id": "a",
            "display_name": "Synthetic",
            "design_version": "2",
            "source_world": "fixture",
            "source_fingerprint": "fixture",
            "combat_identity": {
                "element": "frost",
                "combat_profession": "guard",
                "team_role": "support",
            },
            "skills": {
                **{
                    slot: {"status": "DEFINED", "name": slot}
                    for slot in ("basic_attack", "passive", "e", "q", "support")
                },
                "r": {"status": "NO_SKILL"},
            },
            "constellations": [
                {"id": f"C{i}", **({
                    "effect": CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
                    "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R)},
                } if i == 3 else {})}
                for i in range(1, 7)
            ],
            "mechanic_program": mechanic,
        }
    )


def test_no_program_cannot_validate():
    result = evaluate_combat_skillkit(kit())
    assert result["review_state"] != "VALIDATED"
    assert result["status"] != "PASS"


def test_empty_rules_are_not_execution_success():
    result = interpret_mechanic_program(program(), [event()])
    assert result["status"] == "EXECUTED_NO_EFFECT"
    assert result["execution_evidence"]["rules_applied"] == 0


def test_other_actor_cannot_satisfy_owner_skill_condition():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "owner_e",
                        "expression": {
                            "operator": "skill_slot",
                            "actor_scope": "owner",
                            "expected_skill_slot": "e",
                        },
                    }
                ],
            )
        ],
        states=[{"state_id": "ready", "state_type": "qualification"}],
    )
    result = interpret_mechanic_program(p, [event(actor="b")])
    assert result["states"] == {}


def test_other_actor_cannot_consume_same_named_qualification():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                identity="grant_rule",
            ),
            rule(
                [
                    {
                        "operation_id": "spend",
                        "operation": "qualification_consume",
                        "state_id": "ready",
                    }
                ],
                identity="spend_rule",
                kind="direct_hit",
            ),
        ],
        states=[{"state_id": "ready", "state_type": "qualification"}],
    )
    result = interpret_mechanic_program(
        p, [event(), event("hit", actor="b", kind="direct_hit", at=1)]
    )
    assert result["states"]["ready"]["available"] is True


def grant_program(two=False):
    states = [{"state_id": "ready", "state_type": "qualification"}]
    rules = [
        rule(
            [
                {
                    "operation_id": "grant",
                    "operation": "state_create",
                    "state_id": "ready",
                    "source_field": "event_id",
                }
            ],
            [
                {
                    "condition_id": "e_only",
                    "expression": {
                        "operator": "skill_slot",
                        "actor_scope": "owner",
                        "expected_skill_slot": "e",
                    },
                }
            ],
        )
    ]
    bindings = [
        {"feature_id": "qualification_grant", "rule_id": "rule_one", "operation_ids": ["grant"]}
    ]
    if two:
        states.append({"state_id": "shield", "state_type": "qualification"})
        rules.append(
            rule(
                [
                    {
                        "operation_id": "protect",
                        "operation": "state_create",
                        "state_id": "shield",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "q_only",
                        "expression": {
                            "operator": "skill_slot",
                            "actor_scope": "owner",
                            "expected_skill_slot": "q",
                        },
                    }
                ],
                identity="protect_rule",
            )
        )
        bindings.append(
            {"feature_id": "protection", "rule_id": "protect_rule", "operation_ids": ["protect"]}
        )
    return program(rules, states=states, feature_bindings=bindings)


def scene(k, events=None, expected=None, **team):
    from web.services.combat_designer import simulate_combat_skillkits

    if events is None:
        events = [
            {
                "kind": "use_skill",
                "actor_id": "a",
                "skill_id": "e",
                "at_ms": 0,
                "source_action_id": "e1",
                "target_id": "enemy",
            }
        ]
    if expected is None:
        expected = [
            {
                "expectation_id": "qualification_exists",
                "feature_id": "qualification_grant",
                "kind": "state_exists",
                "reference_id": "ready",
                "expected_value": True,
            }
        ]
    result = simulate_combat_skillkits(
        [k],
        events,
        team_rules={"expected_behaviors": expected, **team},
        initial_active_actor_id="a",
        initial_support_meter=0,
        constellations={},
    )
    evidence = result["mechanism_evidence_by_actor"]["a"]
    previous = k.validation_metadata.get("mechanism_scenarios", [])
    updated = k.model_copy(
        update={
            "validation_metadata": {
                **k.validation_metadata,
                "mechanism_scenarios": [*previous, evidence],
            }
        }
    )
    return updated, result


def test_no_trace_blocks_approval_even_with_valid_rules():
    result = evaluate_combat_skillkit(kit(grant_program()))
    assert result["mechanism_verification"]["status"] == "NOT_RUN"
    assert result["review_state"] == "REVIEW_REQUIRED"


def test_positive_pure_support_scenario_can_verify_without_damage():
    k, result = scene(kit(grant_program()))
    evaluation = evaluate_combat_skillkit(k)
    assert evaluation["mechanism_verification"]["status"] == "MECHANISM_VERIFIED"
    assert evaluation["status"] == "PASS"
    assert evaluation["human_review_state"] == "REVIEW_REQUIRED"
    trace = result["generic_mechanic"]["traces_by_actor"]["a"]
    assert trace["effects"] == []
    assert trace["execution_evidence"]["state_changes"] == 1


def test_legacy_evidence_and_canon_bookkeeping_keep_strict_design_binding():
    """Read old evidence, allow external Canon bookkeeping, reject design edits."""
    import copy
    import hashlib
    import json

    k, _ = scene(kit(grant_program()))
    payload = k.model_dump(mode="json")
    payload.pop("validation_metadata")
    legacy_digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    old_metadata = copy.deepcopy(k.validation_metadata)
    old_metadata["mechanism_scenarios"][0]["kit_digest"] = legacy_digest
    old = k.model_copy(update={"validation_metadata": old_metadata})
    assert evaluate_combat_skillkit(old)["mechanism_verification"]["verified"] is True
    reread = k.model_copy(update={"source_fingerprint": "new-registry-after-writeback"})
    assert evaluate_combat_skillkit(reread)["mechanism_verification"]["verified"] is True
    changed = reread.model_copy(deep=True)
    changed.skills["e"].description = "改变了当前设计版本"
    assert evaluate_combat_skillkit(changed)["mechanism_verification"]["verified"] is False


def test_all_false_conditions_do_not_verify():
    events = [
        {
            "kind": "use_skill",
            "actor_id": "a",
            "skill_id": "q",
            "at_ms": 0,
            "source_action_id": "q1",
        }
    ]
    k, result = scene(kit(grant_program()), events)
    assert result["generic_mechanic"]["traces_by_actor"]["a"]["status"] == "EXECUTED_NO_EFFECT"
    assert not evaluate_combat_skillkit(k)["mechanism_verification"]["verified"]


def test_no_matching_events_do_not_verify():
    k, _ = scene(kit(grant_program()), [{"kind": "wait", "at_ms": 10}])
    assert not evaluate_combat_skillkit(k)["mechanism_verification"]["verified"]


def test_illegal_hit_source_cannot_be_execution_evidence():
    k, _ = scene(
        kit(grant_program()),
        [
            {
                "kind": "direct_hit",
                "actor_id": "a",
                "source_action_id": "missing",
                "legal": True,
                "at_ms": 0,
            }
        ],
    )
    assert evaluate_combat_skillkit(k)["mechanism_verification"]["status"] == "EXECUTION_FAILED"


def test_core_gap_blocks_otherwise_successful_trace():
    p = grant_program().model_dump(mode="json")
    p["capability_gaps"] = [
        {
            "gap_id": "unresolved_core",
            "intent": "Synthetic future intent",
            "missing_primitive": "unknown_semantics",
            "represented_part": "Grant",
            "unrepresented_part": "Future behavior",
            "affects_numeric_simulation": True,
            "requires_human_input": True,
            "recommended_extension": "Define rules",
        }
    ]
    k, _ = scene(
        kit(program(**{key: value for key, value in p.items() if key != "owner_actor_id"}))
    )
    assert not evaluate_combat_skillkit(k)["mechanism_verification"]["verified"]


def test_declared_feature_names_do_not_replace_rule_bindings():
    k = kit(grant_program())
    k.team_synergy = {
        "core_mechanic": {"mechanic_features": ["qualification_grant", "missing_feature"]}
    }
    k, _ = scene(k)
    verification = evaluate_combat_skillkit(k)["mechanism_verification"]
    assert not verification["verified"]
    assert any(
        gap.get("feature_id") == "missing_feature" for gap in verification["capability_gaps"]
    )


def test_mapped_but_unexecuted_feature_remains_structured():
    k, _ = scene(kit(grant_program(two=True)))
    coverage = evaluate_combat_skillkit(k)["mechanism_verification"]["feature_coverage"]
    assert [item["status"] for item in coverage] == ["VERIFIED", "STRUCTURED"]


@pytest.mark.parametrize(
    "operator,operand",
    [
        ("skill_slot", {"expected_skill_slot": "e"}),
        ("skill_mode", {"expected_mode_id": "tap"}),
        ("skill_category", {"expected_skill_category": "direct_action"}),
        ("target_match", {"expected_target_id": "enemy"}),
    ],
)
def test_owner_scopes_reject_other_actor_modes_categories_and_targets(operator, operand):
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "scoped",
                        "expression": {"operator": operator, "actor_scope": "owner", **operand},
                    }
                ],
            )
        ],
        states=[{"state_id": "ready", "state_type": "qualification"}],
    )
    e = event(actor="b", parameters={"skill_category": "direct_action"})
    e["source"]["skill_mode_id"] = "tap"
    assert interpret_mechanic_program(p, [e])["states"] == {}


def test_other_actor_resources_cannot_satisfy_owner_resource_condition():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "owner_resource",
                        "expression": {
                            "operator": "resource_compare",
                            "actor_scope": "owner",
                            "resource_id": "energy",
                            "comparison": "gte",
                            "literal_value": 1,
                        },
                    }
                ],
            )
        ],
        resources=[{"resource_id": "energy", "cap": 10}],
        states=[{"state_id": "ready", "state_type": "qualification"}],
    )
    result = interpret_mechanic_program(
        p, [event(actor="b")], initial_resources_by_actor={"a": {"energy": 0}, "b": {"energy": 5}}
    )
    assert result["states_by_actor"]["b"] == {}


def transfer_program():
    return program(
        [
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                identity="grant_rule",
            ),
            rule(
                [
                    {
                        "operation_id": "transfer",
                        "operation": "qualification_transfer",
                        "state_id": "ready",
                        "recipient_field": "next_actor_id",
                    }
                ],
                identity="transfer_rule",
                kind="actor_switched",
            ),
            rule(
                [
                    {
                        "operation_id": "consume",
                        "operation": "qualification_consume",
                        "state_id": "ready",
                    }
                ],
                identity="consume_rule",
                kind="direct_hit",
            ),
        ],
        parameters={"duration": 10},
        parameter_units={"duration": "milliseconds"},
        states=[
            {
                "state_id": "ready",
                "state_type": "qualification",
                "lifecycle": "timed",
                "duration_parameter_id": "duration",
            }
        ],
    )


def test_qualification_transfer_preserves_remaining_life_and_original_source():
    result = interpret_mechanic_program(
        transfer_program(),
        [
            event(),
            event("transfer", kind="actor_switched", at=4, parameters={"next_actor_id": "b"}),
        ],
        actor_identities={"a": {}, "b": {}},
    )
    assert result["states"] == {}
    received = result["states_by_actor"]["b"]["ready"]
    assert received["owner_id"] == "b" and received["expires_at_ms"] == 10
    assert received["source"]["actor_id"] == "a"


def test_expired_qualification_cannot_transfer():
    result = interpret_mechanic_program(
        transfer_program(),
        [
            event(),
            event("transfer", kind="actor_switched", at=10, parameters={"next_actor_id": "b"}),
        ],
        actor_identities={"a": {}, "b": {}},
    )
    assert result["states_by_actor"].get("b", {}) == {}
    assert result["events"][-1]["rules"][0]["status"] == "REJECTED"


def test_transfer_failure_is_atomic_and_does_not_remove_original():
    result = interpret_mechanic_program(
        transfer_program(),
        [
            event(),
            event(
                "transfer", kind="actor_switched", at=4, parameters={"next_actor_id": "outsider"}
            ),
        ],
    )
    assert result["states"]["ready"]["available"]
    assert "outsider" not in result["states_by_actor"]


def test_transferred_qualification_consumed_only_once():
    result = interpret_mechanic_program(
        transfer_program(),
        [
            event(),
            event("transfer", kind="actor_switched", at=4, parameters={"next_actor_id": "b"}),
            event("hit", actor="b", kind="direct_hit", at=5),
            event("hit2", actor="b", kind="direct_hit", at=6),
        ],
    )
    assert result["states_by_actor"]["b"]["ready"]["consumed"]
    assert result["events"][-1]["rules"][0]["status"] == "REJECTED"


def test_state_snapshots_restore_history_once():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "create",
                        "operation": "state_create",
                        "state_id": "layers",
                        "source_field": "event_value",
                    },
                    {
                        "operation_id": "snapshot",
                        "operation": "state_read",
                        "state_id": "layers",
                        "output_key": "saved_layers",
                    },
                ],
                identity="snapshot_rule",
            ),
            rule(
                [
                    {
                        "operation_id": "spend",
                        "operation": "state_decrement",
                        "state_id": "layers",
                        "amount_parameter_id": "one",
                    }
                ],
                identity="spend_rule",
                kind="direct_hit",
            ),
            rule(
                [
                    {
                        "operation_id": "restore",
                        "operation": "state_set",
                        "state_id": "layers",
                        "computed_value_key": "saved_layers",
                    }
                ],
                identity="restore_rule",
                kind="time_advanced",
            ),
        ],
        parameters={"capacity": 4, "one": 1},
        parameter_units={"capacity": "count", "one": "count"},
        states=[
            {"state_id": "layers", "state_type": "counter", "capacity_parameter_id": "capacity"}
        ],
    )
    result = interpret_mechanic_program(
        p,
        [
            event(parameters={"value": 3}),
            event("hit", kind="direct_hit", at=1),
            event("restore", kind="time_advanced", at=2),
            event("twice", kind="time_advanced", at=3),
        ],
    )
    assert result["states"]["layers"]["value"] == 3
    assert result["events"][-1]["rules"][0]["status"] == "REJECTED"


def test_resource_snapshot_restore_keeps_settled_effects_and_prevents_double_restore():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "snapshot",
                        "operation": "resource_read",
                        "resource_id": "energy",
                        "output_key": "saved_energy",
                    }
                ],
                identity="snapshot_rule",
            ),
            rule(
                [
                    {
                        "operation_id": "spend",
                        "operation": "resource_delta",
                        "resource_id": "energy",
                        "amount_parameter_id": "cost",
                        "direction": "spend",
                    },
                    {
                        "operation_id": "damage",
                        "operation": "emit_effect",
                        "effect": {
                            "effect_id": "hit_damage",
                            "effect_type": "damage",
                            "target": "target",
                            "amount_parameter_id": "damage",
                            "unit": "flat",
                        },
                    },
                ],
                identity="spend_rule",
                kind="direct_hit",
            ),
            rule(
                [
                    {
                        "operation_id": "restore",
                        "operation": "resource_set",
                        "resource_id": "energy",
                        "computed_value_key": "saved_energy",
                    }
                ],
                identity="restore_rule",
                kind="time_advanced",
            ),
        ],
        parameters={"cost": 2, "damage": 20},
        parameter_units={"cost": "resource_units", "damage": "flat"},
        resources=[{"resource_id": "energy", "cap": 10}],
    )
    result = interpret_mechanic_program(
        p,
        [
            event(),
            event("hit", kind="direct_hit", at=1),
            event("restore", kind="time_advanced", at=2),
            event("twice", kind="time_advanced", at=3),
        ],
        initial_resources={"energy": 5},
    )
    assert result["resources"]["energy"] == 5
    assert len(result["effects"]) == 1
    assert result["events"][-1]["rules"][0]["status"] == "REJECTED"


def test_two_resource_exclusive_branches_do_not_double_pay():
    rules = []
    for resource in ("alpha", "beta"):
        other = "beta" if resource == "alpha" else "alpha"
        rules.append(
            rule(
                [
                    {
                        "operation_id": "consume",
                        "operation": "resource_delta",
                        "resource_id": resource,
                        "direction": "spend",
                        "amount_parameter_id": "cost",
                    }
                ],
                [
                    {
                        "condition_id": "selected",
                        "expression": {
                            "operator": "all",
                            "conditions": [
                                {
                                    "operator": "resource_compare",
                                    "resource_id": resource,
                                    "comparison": "gte",
                                    "literal_value": 1,
                                },
                                {
                                    "operator": "resource_compare",
                                    "resource_id": other,
                                    "comparison": "eq",
                                    "literal_value": 0,
                                },
                            ],
                        },
                    }
                ],
                identity=f"branch_{resource}",
            )
        )
    p = program(
        rules,
        parameters={"cost": 1},
        parameter_units={"cost": "resource_units"},
        resources=[{"resource_id": "alpha", "cap": 5}, {"resource_id": "beta", "cap": 5}],
    )
    for selected in ("alpha", "beta"):
        result = interpret_mechanic_program(p, [event()], initial_resources={selected: 1})
        assert result["execution_evidence"]["rules_applied"] == 1
        assert result["resources"] == {"alpha": 0, "beta": 0}


def test_negative_control_passes_without_becoming_full_verification():
    k = kit(grant_program())
    k, _ = scene(
        k,
        [{"kind": "wait", "at_ms": 1}],
        [
            {
                "expectation_id": "no_damage",
                "kind": "forbidden_effect",
                "reference_id": "unexpected",
                "expected_value": 0,
            }
        ],
    )
    verification = evaluate_combat_skillkit(k)["mechanism_verification"]
    assert verification["scenarios"][0]["status"] == "PASSED"
    assert not verification["verified"]


def test_modifying_any_skill_invalidates_old_trace():
    k, _ = scene(kit(grant_program()))
    k.skills["e"].description = "Different skill contents"
    verification = evaluate_combat_skillkit(k)["mechanism_verification"]
    assert not verification["verified"]
    assert verification["scenarios"][0]["status"] == "STALE"


def test_forged_trace_metadata_does_not_grant_verification():
    k = kit(grant_program())
    k.validation_metadata = {
        "mechanism_verification": {"status": "MECHANISM_VERIFIED", "verified": True},
        "mechanism_execution": {"status": "EXECUTABLE"},
    }
    assert evaluate_combat_skillkit(k)["status"] != "PASS"


def test_resource_bridge_uses_one_ledger_for_gain_and_q_cost():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "resource_ready",
                        "expression": {
                            "operator": "resource_compare",
                            "resource_id": "energy",
                            "comparison": "gte",
                            "literal_value": 1,
                        },
                    }
                ],
            )
        ],
        resources=[{"resource_id": "energy", "cap": 10}],
        states=[{"state_id": "ready", "state_type": "qualification"}],
    )
    k = kit(p)
    k.resources = [{"resource_id": "energy", "cap": 10}]
    k.skills["e"].resource_rules = [
        {"trigger": "on_use", "operation": "gain", "resource_id": "energy", "amount": 2}
    ]
    k.skills["q"].resource_rules = [
        {"trigger": "on_use", "operation": "cost", "resource_id": "energy", "amount": 2}
    ]
    k, result = scene(
        k,
        [
            {
                "kind": "use_skill",
                "actor_id": "a",
                "skill_id": slot,
                "at_ms": index,
                "source_action_id": f"{slot}1",
            }
            for index, slot in enumerate(("e", "q"))
        ],
        [],
        resource_values={"a": {"energy": 1}},
    )
    trace = result["generic_mechanic"]["traces_by_actor"]["a"]
    assert result["resources"]["a"]["energy"] == trace["resources"]["energy"] == 1
    assert trace["execution_evidence"]["resource_changes"] == 2


def test_generic_state_names_do_not_activate_legacy_special_cases():
    k = kit(grant_program())
    k.skills["e"].state_transitions = [
        {"event": "on_use", "operation": "create", "state_id": "axis", "duration_seconds": 5}
    ]
    _, result = scene(k)
    assert "axis" not in result["states"]
    assert result["generic_mechanic"]["traces_by_actor"]["a"]["states"]["ready"]


def test_unverified_drafts_save_reopen_and_writeback_is_denied(tmp_path):
    from types import SimpleNamespace

    from web.errors import WebApplicationError
    from web.services.combat_designer import CombatSkillKitDesignerApplication

    k = kit()
    source = SimpleNamespace(source_fingerprint=k.source_fingerprint, kit=k.model_dump(mode="json"))
    world = SimpleNamespace(get_character=lambda _: source)
    service = CombatSkillKitDesignerApplication(tmp_path / "isolated.sqlite3", world_adapter=world)
    saved = service.create_draft(
        {"kit": k.model_dump(mode="json"), "source_fingerprint": k.source_fingerprint}
    )
    restarted = CombatSkillKitDesignerApplication(
        tmp_path / "isolated.sqlite3", world_adapter=world
    )
    assert restarted.get_draft(saved["draft_id"])["review_state"] == "REVIEW_REQUIRED"
    preview = restarted.evaluate(k.model_dump(mode="json"))
    assert "draft" not in preview
    assert restarted.get_draft(saved["draft_id"])["revision"] == saved["revision"]
    review = restarted.persist_review(saved["draft_id"], saved["revision"])
    assert review["review_state"] == "REVIEW_REQUIRED"
    assert review["draft"]["revision"] == saved["revision"] + 1
    with pytest.raises(WebApplicationError):
        restarted.preview_writeback(
            saved["draft_id"], {"expected_revision": review["draft"]["revision"]}
        )
    with pytest.raises(WebApplicationError):
        restarted.writeback(saved["draft_id"], {"expected_revision": review["draft"]["revision"]})


def test_same_state_id_has_two_independent_actor_instances():
    p = grant_program().model_dump(mode="json")
    p["rules"][0]["conditions"] = []
    result = interpret_mechanic_program(p, [event("a_grant"), event("b_grant", actor="b", at=1)])
    assert result["states_by_actor"]["a"]["ready"]["source_actor_id"] == "a"
    assert result["states_by_actor"]["b"]["ready"]["source_actor_id"] == "b"


def test_protection_and_expiry_verified_without_damage():
    k = kit(grant_program(two=True))
    k, _ = scene(
        k,
        [
            {
                "kind": "use_skill",
                "actor_id": "a",
                "skill_id": slot,
                "source_action_id": f"{slot}1",
                "at_ms": i,
            }
            for i, slot in enumerate(("e", "q"))
        ],
        [
            {
                "expectation_id": "grant",
                "feature_id": "qualification_grant",
                "kind": "state_exists",
                "reference_id": "ready",
                "expected_value": True,
            },
            {
                "expectation_id": "protect",
                "feature_id": "protection",
                "kind": "state_exists",
                "reference_id": "shield",
                "expected_value": True,
            },
        ],
    )
    assert evaluate_combat_skillkit(k)["mechanism_verification"]["verified"]


def test_snapshot_value_can_drive_numeric_condition():
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "read",
                        "operation": "resource_read",
                        "resource_id": "energy",
                        "output_key": "old_energy",
                    }
                ]
            ),
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "past_energy",
                        "expression": {
                            "operator": "computed_value_compare",
                            "computed_value_key": "old_energy",
                            "comparison": "gte",
                            "literal_value": 3,
                        },
                    }
                ],
                identity="restore_rule",
                kind="direct_hit",
            ),
        ],
        resources=[{"resource_id": "energy", "cap": 10}],
        states=[{"state_id": "ready", "state_type": "qualification"}],
    )
    result = interpret_mechanic_program(
        p, [event(), event("hit", kind="direct_hit", at=1)], initial_resources={"energy": 3}
    )
    assert result["states"]["ready"]["available"]


def test_noop_rule_does_not_verify():
    p = program(
        [rule([{"operation_id": "clear", "operation": "state_clear", "state_id": "ready"}])],
        states=[{"state_id": "ready", "state_type": "qualification"}],
        feature_bindings=[
            {"feature_id": "cleanup", "rule_id": "rule_one", "operation_ids": ["clear"]}
        ],
    )
    k, result = scene(
        kit(p),
        expected=[
            {
                "expectation_id": "ran",
                "feature_id": "cleanup",
                "kind": "rule_applied",
                "reference_id": "rule_one",
                "expected_value": 1,
            }
        ],
    )
    assert result["generic_mechanic"]["traces_by_actor"]["a"]["status"] == "EXECUTED_NO_EFFECT"
    assert not evaluate_combat_skillkit(k)["mechanism_verification"]["verified"]


def test_other_scope_on_owner_event_cannot_read_owner_state():
    p = grant_program().model_dump(mode="json")
    p["rules"].append(
        rule(
            [{"operation_id": "clear", "operation": "state_clear", "state_id": "ready"}],
            [
                {
                    "condition_id": "not_owner",
                    "expression": {
                        "operator": "state_exists",
                        "state_id": "ready",
                        "actor_scope": "other",
                    },
                }
            ],
            identity="other_rule",
            kind="direct_hit",
        )
    )
    result = interpret_mechanic_program(p, [event(), event("hit", kind="direct_hit", at=1)])
    assert result["states"]["ready"]["available"]
    assert result["events"][-1]["rules"][0]["status"] == "CONDITION_FALSE"


def test_record_only_numeric_effect_is_explicit_gap():
    p = grant_program().model_dump(mode="json")
    p["parameters"] = {"bonus": 1}
    p["parameter_units"] = {"bonus": "ratio"}
    p["rules"][0]["operations"].append(
        {
            "operation_id": "modifier",
            "operation": "emit_effect",
            "effect": {
                "effect_id": "bonus",
                "effect_type": "numeric_modifier",
                "target": "owner",
                "amount_parameter_id": "bonus",
                "unit": "ratio",
            },
        }
    )
    k, _ = scene(kit(MechanicProgramV1.model_validate(p)))
    verification = evaluate_combat_skillkit(k)["mechanism_verification"]
    assert not verification["verified"]
    assert any(gap["gap_id"] == "RECORD_ONLY_EFFECT" for gap in verification["capability_gaps"])


def test_multiple_programs_do_not_claim_shared_resource_verification():
    from web.services.combat_designer import simulate_combat_skillkits

    a = kit(grant_program())
    b = a.model_copy(deep=True)
    b.character_id = "b"
    b.mechanic_program.owner_actor_id = "b"
    result = simulate_combat_skillkits(
        [a, b],
        [
            {
                "kind": "use_skill",
                "actor_id": "a",
                "skill_id": "e",
                "at_ms": 0,
                "source_action_id": "e1",
            }
        ],
        team_rules={},
        initial_active_actor_id="a",
        initial_support_meter=0,
        constellations={},
    )
    a.validation_metadata["mechanism_scenarios"] = [result["mechanism_evidence_by_actor"]["a"]]
    verification = evaluate_combat_skillkit(a)["mechanism_verification"]
    assert not verification["verified"]
    assert any(
        gap["gap_id"] == "MULTI_PROGRAM_SHARED_RUNTIME_UNAVAILABLE"
        for gap in verification["capability_gaps"]
    )


def test_verified_scenario_persists_across_service_restart(tmp_path):
    from types import SimpleNamespace

    from web.services.combat_designer import CombatSkillKitDesignerApplication

    k, _ = scene(kit(grant_program()))
    world = SimpleNamespace(
        get_character=lambda _: SimpleNamespace(
            source_fingerprint=k.source_fingerprint, kit=k.model_dump(mode="json")
        )
    )
    service = CombatSkillKitDesignerApplication(tmp_path / "isolated.sqlite3", world_adapter=world)
    saved = service.create_draft(
        {"kit": k.model_dump(mode="json"), "source_fingerprint": k.source_fingerprint}
    )
    restarted = CombatSkillKitDesignerApplication(
        tmp_path / "isolated.sqlite3", world_adapter=world
    )
    loaded = restarted.get_draft(saved["draft_id"])
    preview = restarted.evaluate(loaded["kit"])
    assert preview["mechanism_verification"]["verified"]
    assert restarted.get_draft(saved["draft_id"])["revision"] == loaded["revision"]
    result = restarted.persist_review(saved["draft_id"], loaded["revision"])
    assert result["mechanism_verification"]["verified"]
    assert result["review_state"] == "VALIDATED"


def test_replay_exception_does_not_become_pass_or_leak_message():
    from combat_semantics.mechanic_verification import verify_mechanism

    k, _ = scene(kit(grant_program()))

    def broken_replay(*_):
        raise RuntimeError("private fixture content must not appear")

    result = verify_mechanism(k, broken_replay)
    assert result["status"] == "EXECUTION_FAILED"
    assert result["scenarios"][0]["exception_type"] == "RuntimeError"
    assert "private fixture" not in str(result)


def test_historical_validated_record_without_evidence_cannot_writeback(tmp_path):
    from types import SimpleNamespace

    from persistence import PersistenceUnitOfWork
    from web.errors import WebApplicationError
    from web.services.combat_designer import CombatSkillKitDesignerApplication

    k = kit(grant_program())
    world = SimpleNamespace(
        get_character=lambda _: SimpleNamespace(
            source_fingerprint=k.source_fingerprint, kit=k.model_dump(mode="json")
        )
    )
    service = CombatSkillKitDesignerApplication(tmp_path / "isolated.sqlite3", world_adapter=world)
    saved = service.create_draft(
        {"kit": k.model_dump(mode="json"), "source_fingerprint": k.source_fingerprint}
    )
    # Reproduce a historical structure-only PASS stored by the old evaluator.
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_drafts.save_review(
            saved["draft_id"],
            saved["revision"],
            payload=saved["kit"],
            review={"status": "PASS"},
            review_state="VALIDATED",
        )
    record = service.get_draft(saved["draft_id"])
    assert record["review_state"] == "VALIDATED"
    for operation in (service.preview_writeback, service.writeback):
        with pytest.raises(WebApplicationError):
            operation(saved["draft_id"], {"expected_revision": record["revision"]})


def test_program_owner_cannot_impersonate_another_character():
    from pydantic import ValidationError

    payload = kit(grant_program()).model_dump(mode="json")
    payload["mechanic_program"]["owner_actor_id"] = "b"
    with pytest.raises(ValidationError, match="owner must match"):
        CombatSkillKitV2.model_validate(payload)


def test_other_actor_boundary_does_not_expire_owner_state():
    p = grant_program().model_dump(mode="json")
    p["states"][0].update({"lifecycle": "event_bound", "expires_on_event": "direct_hit"})
    result = interpret_mechanic_program(
        p, [event(), event("b_hit", actor="b", kind="direct_hit", at=1)]
    )
    assert result["states_by_actor"]["a"]["ready"]["available"]
    assert result["events"][-1]["expired_states"] == []


def test_generic_resource_rejection_reaches_web_event_and_final_status():
    k = kit(program([], resources=[{"resource_id": "energy", "cap": 10}]))
    k.skills["q"].resource_rules = [
        {"trigger": "on_use", "operation": "cost", "resource_id": "energy", "amount": 2}
    ]
    k, result = scene(
        k,
        [
            {
                "kind": "use_skill",
                "actor_id": "a",
                "skill_id": "q",
                "at_ms": 0,
                "source_action_id": "q1",
            }
        ],
        [],
    )
    assert result["status"] == "COMPLETED_WITH_REJECTIONS"
    assert result["events"][0]["outcome"] == "REJECTED"
    assert result["resources"]["a"]["energy"] == 0


def test_records_read_numeric_comparison_and_consume_have_real_consumers():
    from agents.response_contracts import response_contract_for

    # The Provider schema and interpreter share the same typed primitives;
    # records are readable numeric inputs, not write-only success markers.
    p = program(
        [
            rule(
                [
                    {
                        "operation_id": "append",
                        "operation": "records_append",
                        "state_id": "history",
                        "source_field": "event_value",
                    }
                ]
            ),
            rule(
                [
                    {
                        "operation_id": "read",
                        "operation": "records_read",
                        "state_id": "history",
                        "amount_parameter_id": "index",
                        "output_key": "recorded_value",
                    },
                    {
                        "operation_id": "consume",
                        "operation": "records_consume",
                        "state_id": "history",
                        "amount_parameter_id": "one",
                    },
                ],
                identity="read_rule",
                kind="direct_hit",
            ),
            rule(
                [
                    {
                        "operation_id": "grant",
                        "operation": "state_create",
                        "state_id": "ready",
                        "source_field": "event_id",
                    }
                ],
                [
                    {
                        "condition_id": "read_numeric",
                        "expression": {
                            "operator": "computed_value_compare",
                            "computed_value_key": "recorded_value",
                            "comparison": "eq",
                            "literal_value": 7,
                        },
                    }
                ],
                identity="value_rule",
                kind="time_advanced",
            ),
        ],
        parameters={"cap": 3, "index": 0, "one": 1},
        parameter_units={"cap": "count", "index": "count", "one": "count"},
        states=[
            {
                "state_id": "history",
                "state_type": "bounded_records",
                "capacity_parameter_id": "cap",
            },
            {"state_id": "ready", "state_type": "qualification"},
        ],
    )
    result = interpret_mechanic_program(
        p,
        [
            event(parameters={"value": 7}),
            event("read", kind="direct_hit", at=1),
            event("compare", kind="time_advanced", at=2),
            event("read_twice", kind="direct_hit", at=3),
        ],
    )
    assert result["states"]["history"]["items"] == []
    assert result["states"]["ready"]["available"]
    assert result["events"][-1]["rules"][0]["status"] == "REJECTED"
    schema = str(response_contract_for("combat_skillkit_skill_ir_v2").json_schema)
    assert "records_read" in schema and "records_consume" in schema


def test_mixed_backend_resource_changes_cannot_claim_complete_verification():
    from web.services.combat_designer import simulate_combat_skillkits

    a = kit(
        program(
            [
                rule(
                    [
                        {
                            "operation_id": "gain",
                            "operation": "resource_delta",
                            "resource_id": "energy",
                            "amount_parameter_id": "one",
                            "direction": "gain",
                        }
                    ]
                )
            ],
            parameters={"one": 1},
            parameter_units={"one": "resource_units"},
            resources=[{"resource_id": "energy", "cap": 10}],
            feature_bindings=[
                {
                    "feature_id": "resource_tracking",
                    "rule_id": "rule_one",
                    "operation_ids": ["gain"],
                }
            ],
        )
    )
    b = kit()
    b.character_id = "b"
    result = simulate_combat_skillkits(
        [a, b],
        [
            {
                "kind": "use_skill",
                "actor_id": "b",
                "skill_id": "e",
                "at_ms": 0,
                "source_action_id": "b_e",
            }
        ],
        team_rules={
            "expected_behaviors": [
                {
                    "expectation_id": "energy",
                    "feature_id": "resource_tracking",
                    "kind": "resource_equals",
                    "reference_id": "energy",
                    "actor_id": "b",
                    "expected_value": 1,
                }
            ]
        },
        initial_active_actor_id="b",
        initial_support_meter=0,
        constellations={},
    )
    a.validation_metadata["mechanism_scenarios"] = [result["mechanism_evidence_by_actor"]["a"]]
    check = evaluate_combat_skillkit(a)["mechanism_verification"]
    assert not check["verified"]
    assert any(
        gap["gap_id"] == "CROSS_ACTOR_RESOURCE_SETTLEMENT_UNAVAILABLE"
        for gap in check["capability_gaps"]
    )



def test_legacy_feature_self_report_cannot_hide_an_unmapped_core_feature():
    p = grant_program().model_dump(mode="json")
    p["represented_feature_ids"] = ["qualification_grant", "missing_feature"]
    k, _ = scene(kit(MechanicProgramV1.model_validate(p)))
    assert not evaluate_combat_skillkit(k)["mechanism_verification"]["verified"]
