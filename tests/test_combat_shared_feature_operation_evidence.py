"""Shared operations require distinct, replayed expectations and event traces."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import MechanicProgramV1
from combat_semantics.mechanic_verification import scenario_evidence, verify_mechanism


class _VerificationKit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    character_id: str = "owner"
    team_synergy: dict[str, Any] = Field(default_factory=dict)
    validation_metadata: dict[str, Any] = Field(default_factory=dict)
    mechanic_program: MechanicProgramV1


def _kit() -> _VerificationKit:
    """One state-creation operation is deliberately shared by two features."""

    return _VerificationKit(
        team_synergy={
            "core_mechanic": {
                "mechanic_features": ["feature_a", "feature_b"]
            }
        },
        mechanic_program=MechanicProgramV1.model_validate({
            "owner_actor_id": "owner",
            "states": [{
                "state_id": "mark",
                "state_type": "counter",
                "capacity_parameter_id": "capacity",
            }],
            "parameters": {"capacity": 4, "increment": 1},
            "parameter_units": {"capacity": "count", "increment": "count"},
            "rules": [{
                "rule_id": "create_mark",
                "event_type": "direct_hit",
                "operations": [{
                    "operation_id": "create_shared_mark",
                    "operation": "state_increment",
                    "state_id": "mark",
                    "amount_parameter_id": "increment",
                }],
            }],
            "feature_bindings": [
                {
                    "feature_id": "feature_a",
                    "rule_id": "create_mark",
                    "operation_ids": ["create_shared_mark"],
                    "acceptance_expectation_ids": ["mark_exists_after_event"],
                },
                {
                    "feature_id": "feature_b",
                    "rule_id": "create_mark",
                    "operation_ids": ["create_shared_mark"],
                    "acceptance_expectation_ids": ["reaction_rule_applied"],
                },
            ],
        }),
    )


def _multi_rule_resource_kit() -> _VerificationKit:
    """One typed resource feature is represented by distinct gain and spend rules."""

    return _VerificationKit(
        team_synergy={"core_mechanic": {"mechanic_features": ["resource_tracking"]}},
        mechanic_program=MechanicProgramV1.model_validate({
            "owner_actor_id": "owner",
            "resources": [{"resource_id": "charge", "cap": 100, "accumulates": True}],
            "parameters": {"gain": 10, "cost": 10},
            "parameter_units": {"gain": "resource_units", "cost": "resource_units"},
            "rules": [
                {
                    "rule_id": "typed_gain",
                    "event_type": "direct_hit",
                    "actor_scope": "owner",
                    "operations": [{
                        "operation_id": "gain_charge",
                        "operation": "resource_delta",
                        "resource_id": "charge",
                        "amount_parameter_id": "gain",
                        "direction": "gain",
                    }],
                },
                {
                    "rule_id": "typed_spend",
                    "event_type": "skill_used",
                    "actor_scope": "owner",
                    "operations": [{
                        "operation_id": "spend_charge",
                        "operation": "resource_delta",
                        "resource_id": "charge",
                        "amount_parameter_id": "cost",
                        "direction": "spend",
                    }],
                },
            ],
            "feature_bindings": [
                {
                    "feature_id": "resource_tracking",
                    "rule_id": "typed_gain",
                    "operation_ids": ["gain_charge"],
                },
                {
                    "feature_id": "resource_tracking",
                    "rule_id": "typed_spend",
                    "operation_ids": ["spend_charge"],
                },
            ],
        }),
    )


def _scenario(event_id: str, expectation: dict[str, Any]) -> dict[str, Any]:
    return {
        "events": [{
            "event_id": event_id,
            "event_type": "direct_hit",
            "at_ms": 0,
            "source": {
                "actor_id": "owner",
                "skill_slot": "e",
                "source_action_id": f"action_{event_id}",
                "target_id": "enemy",
            },
        }],
        "expected_behaviors": [expectation],
    }


def _attach_scenarios(
    kit: _VerificationKit,
    scenarios: list[dict[str, Any]],
) -> None:
    kit.validation_metadata["mechanism_scenarios"] = [
        scenario_evidence(kit, scenario)
        for scenario in scenarios
    ]


def test_shared_operation_is_a_gap_without_distinct_event_trajectories() -> None:
    kit = _kit()
    same_event = {
        "event_id": "shared_hit",
        "event_type": "direct_hit",
        "at_ms": 0,
        "source": {
            "actor_id": "owner",
            "skill_slot": "e",
            "source_action_id": "shared_action",
            "target_id": "enemy",
        },
    }
    _attach_scenarios(kit, [
        {
            "events": [same_event],
            "expected_behaviors": [{
                "expectation_id": "mark_exists_after_event",
                "feature_id": "feature_a",
                "kind": "state_exists",
                "reference_id": "mark",
                "expected_value": True,
            }],
        },
        {
            "events": [same_event],
            "expected_behaviors": [{
                "expectation_id": "reaction_rule_applied",
                "feature_id": "feature_b",
                "kind": "rule_applied",
                "reference_id": "create_mark",
                "expected_value": 1,
            }],
        },
    ])

    result = verify_mechanism(
        kit,
        lambda current, scenario: interpret_mechanic_program(
            current.mechanic_program,
            scenario["events"],
        ),
    )

    assert not result["verified"]
    assert any(
        gap["gap_id"] == "SHARED_OPERATION_DISTINCT_TRACE_EVIDENCE_MISSING"
        for gap in result["capability_gaps"]
    )
    assert all(
        item["shared_operation_evidence"] == "GAP"
        for item in result["feature_coverage"]
    )


def test_shared_operation_verifies_only_with_distinct_positive_behavior_and_traces() -> None:
    kit = _kit()
    _attach_scenarios(kit, [
        _scenario("state_event", {
            "expectation_id": "mark_exists_after_event",
            "feature_id": "feature_a",
            "kind": "state_exists",
            "reference_id": "mark",
            "expected_value": True,
        }),
        _scenario("reaction_event", {
            "expectation_id": "reaction_rule_applied",
            "feature_id": "feature_b",
            "kind": "rule_applied",
            "reference_id": "create_mark",
            "expected_value": 1,
        }),
    ])

    result = verify_mechanism(
        kit,
        lambda current, scenario: interpret_mechanic_program(
            current.mechanic_program,
            scenario["events"],
        ),
    )

    assert result["verified"]
    assert result["status"] == "MECHANISM_VERIFIED"
    assert all(
        item["shared_operation_evidence"] == "PASS"
        for item in result["feature_coverage"]
    )


def test_one_feature_can_cover_distinct_typed_rules_and_requires_each_rule_to_execute() -> None:
    kit = _multi_rule_resource_kit()
    complete_scenario = {
        "events": [
            {
                "event_id": "gain_event",
                "event_type": "direct_hit",
                "at_ms": 0,
                "source": {
                    "actor_id": "owner",
                    "skill_slot": "basic_attack",
                    "source_action_id": "basic_gain",
                    "target_id": "enemy",
                },
            },
            {
                "event_id": "spend_event",
                "event_type": "skill_used",
                "at_ms": 100,
                "source": {
                    "actor_id": "owner",
                    "skill_slot": "q",
                    "source_action_id": "q_spend",
                    "target_id": "enemy",
                },
            },
        ],
        "expected_behaviors": [
            {
                "expectation_id": "gain_rule_applied",
                "feature_id": "resource_tracking",
                "kind": "rule_applied",
                "reference_id": "typed_gain",
                "expected_value": 1,
            },
            {
                "expectation_id": "spend_rule_applied",
                "feature_id": "resource_tracking",
                "kind": "rule_applied",
                "reference_id": "typed_spend",
                "expected_value": 1,
            },
            {
                "expectation_id": "resource_returns_to_zero",
                "feature_id": "resource_tracking",
                "kind": "resource_equals",
                "reference_id": "charge",
                "expected_value": 0,
            },
        ],
    }
    _attach_scenarios(kit, [complete_scenario])

    verified = verify_mechanism(
        kit,
        lambda current, scenario: interpret_mechanic_program(
            current.mechanic_program,
            scenario["events"],
        ),
    )

    assert verified["verified"]
    assert verified["status"] == "MECHANISM_VERIFIED"
    assert verified["feature_coverage"][0]["rule_ids"] == ["typed_gain", "typed_spend"]
    assert verified["feature_coverage"][0]["status"] == "VERIFIED"

    missing_spend = _multi_rule_resource_kit()
    incomplete_scenario = {
        "events": complete_scenario["events"][:1],
        "expected_behaviors": [
            {
                "expectation_id": "gain_rule_applied",
                "feature_id": "resource_tracking",
                "kind": "rule_applied",
                "reference_id": "typed_gain",
                "expected_value": 1,
            },
            {
                "expectation_id": "resource_after_gain",
                "feature_id": "resource_tracking",
                "kind": "resource_equals",
                "reference_id": "charge",
                "expected_value": 10,
            },
        ],
    }
    _attach_scenarios(missing_spend, [incomplete_scenario])
    incomplete = verify_mechanism(
        missing_spend,
        lambda current, scenario: interpret_mechanic_program(
            current.mechanic_program,
            scenario["events"],
        ),
    )

    assert not incomplete["verified"]
    assert incomplete["status"] == "EXECUTABLE_WITH_GAPS"
    assert incomplete["feature_coverage"][0]["status"] != "VERIFIED"
