"""A record-only effect must never be reported as settled combat arithmetic.

WHY these tests exist: the generic mechanic interpreter settles resources,
states, qualifications and cooldowns. It also accepts damage, healing, shield,
additional-damage, numeric-modifier and followup effects, but those are only
appended to the trace ledger; no value is computed. A kit that carries a
mechanic_program is replayed through an admission-only copy whose slot-level
skill effects are cleared ("generic programs own all settlement"), so nothing
else settles them either.

That makes three distinct states worth keeping apart:

- structure exists            -> the kit validates and is saveable
- mechanism rules execute     -> replay produces trace evidence
- combat arithmetic settled   -> a value actually changed

Before RECORD_ONLY_EFFECT_TYPES covered damage/heal/shield/additional_damage,
the third state could be reported for a program that only ever reached the
second. These tests pin the boundary so it cannot regress silently.
"""

from typing import get_args

import pytest

from test_combat_mechanism_integrity import event, kit, program, rule, scene

from combat_semantics.mechanic_ir import MechanicEffectV1
from combat_semantics.mechanic_verification import (
    RECORD_ONLY_EFFECT_TYPES,
    verify_mechanism,
)
from web.services.combat_designer import evaluate_combat_skillkit


# Effect types the interpreter settles through an explicit branch in
# mechanic_interpreter.py:_apply_effect. Kept explicit on purpose: if the
# interpreter grows a branch, the drift guard below fails and forces a decision
# instead of letting the verifier silently over- or under-report.
SETTLED_EFFECT_TYPES = frozenset(
    {
        "resource_delta",
        "state_apply",
        "state_consume",
        "qualification",
        "cooldown_adjust",
    }
)

STATE_BEARING_EFFECTS = frozenset({"state_apply", "state_consume", "qualification"})


def effect_payload(effect_type: str) -> dict:
    """Build the minimal legal payload for one effect type."""
    effect: dict = {
        "effect_id": f"{effect_type}_effect",
        "effect_type": effect_type,
        "target": "target",
    }
    if effect_type in STATE_BEARING_EFFECTS:
        effect["state_id"] = "mark"
    if effect_type not in STATE_BEARING_EFFECTS | {"followup"}:
        effect["amount_parameter_id"] = "amount"
        effect["unit"] = "flat"
    if effect_type == "resource_delta":
        effect["resource_id"] = "energy"
        effect["direction"] = "gain"
    if effect_type == "cooldown_adjust":
        effect["direction"] = "decrease"
    return effect


def program_emitting(effect_type: str):
    """A rule that always really creates a state, then emits one probe effect.

    The state creation keeps the replay genuinely executable, so a gap reported by
    these tests can only come from the probe effect and not from "nothing ran".
    """
    return program(
        [
            rule(
                [
                    {
                        "operation_id": "create",
                        "operation": "state_create",
                        "state_id": "mark",
                        "source_field": "event_id",
                    },
                    {
                        "operation_id": "emit",
                        "operation": "emit_effect",
                        "effect": effect_payload(effect_type),
                    },
                ],
                identity="probe_rule",
                kind="skill_used",
            )
        ],
        parameters={"amount": 10},
        parameter_units={"amount": "flat"},
        states=[{"state_id": "mark", "state_type": "qualification"}],
        resources=[{"resource_id": "energy", "cap": 10}],
        feature_bindings=[
            {"feature_id": "state_lifecycle", "rule_id": "probe_rule", "operation_ids": ["create"]}
        ],
    )


def verified_program(mechanic):
    """Replay a content-bound scenario and evaluate the resulting kit."""
    k, simulation = scene(
        kit(mechanic),
                expected=[
            {
                "expectation_id": "mark_exists",
                "feature_id": "state_lifecycle",
                "kind": "state_exists",
                "reference_id": "mark",
                "expected_value": True,
            }
        ],
    )
    return evaluate_combat_skillkit(k), simulation


def record_only_gaps(verification: dict) -> list[dict]:
    return [
        gap for gap in verification["capability_gaps"] if gap["gap_id"] == "RECORD_ONLY_EFFECT"
    ]


def test_settled_effects_are_not_reported_as_record_only():
    """Resource and state settlement is real, so it must not be flagged as a gap."""
    verification = verified_program(
        program(
            [
                rule(
                    [
                        {
                            "operation_id": "create",
                            "operation": "state_create",
                            "state_id": "mark",
                            "source_field": "event_id",
                        },
                        {
                            "operation_id": "grant",
                            "operation": "resource_delta",
                            "resource_id": "energy",
                            "amount_parameter_id": "amount",
                            "direction": "gain",
                        },
                    ],
                    identity="settle_rule",
                    kind="skill_used",
                )
            ],
            parameters={"amount": 2},
            parameter_units={"amount": "resource_units"},
            states=[{"state_id": "mark", "state_type": "qualification"}],
            resources=[{"resource_id": "energy", "cap": 10}],
            feature_bindings=[
                {
                    "feature_id": "state_lifecycle",
                    "rule_id": "settle_rule",
                    "operation_ids": ["create"],
                }
            ],
        )
    )[0]["mechanism_verification"]

    assert record_only_gaps(verification) == []
    assert verification["verified"] is True
    assert verification["status"] == "MECHANISM_VERIFIED"


def test_damage_is_recorded_but_never_reported_as_settled():
    """A ledgered hit must not be certified as completed combat arithmetic."""
    evaluation, simulation = verified_program(program_emitting("damage"))
    verification = evaluation["mechanism_verification"]

    # The effect really was recorded: this is not "nothing executed".
    trace = simulation["generic_mechanic"]["traces_by_actor"]["a"]
    assert [item["effect_type"] for item in trace["effects"]] == ["damage"]

    gaps = record_only_gaps(verification)
    assert len(gaps) == 1
    assert gaps[0]["field_path"] == "mechanic_program.rules.probe_rule.emit"
    assert gaps[0]["effect_type"] == "damage"
    assert gaps[0]["missing_capability"] == "combat_damage_settlement"
    assert gaps[0]["runtime_executable"] is False
    assert gaps[0]["static_review_allowed"] is True
    assert "mechanic_interpreter.py:_apply_effect" in " ".join(gaps[0]["evidence"])
    assert verification["verified"] is False
    assert verification["status"] == "EXECUTABLE_WITH_GAPS"
    assert verification["status"] != "MECHANISM_VERIFIED"


@pytest.mark.parametrize(
    "effect_type",
    ["damage", "additional_damage", "heal", "shield"],
)
def test_value_effects_without_a_consumer_gain_the_record_only_gap(effect_type):
    verification = verified_program(program_emitting(effect_type))[0]["mechanism_verification"]

    assert [gap["gap_id"] for gap in record_only_gaps(verification)] == ["RECORD_ONLY_EFFECT"]
    assert verification["verified"] is False
    assert verification["status"] == "EXECUTABLE_WITH_GAPS"


@pytest.mark.parametrize("effect_type", ["numeric_modifier", "followup"])
def test_legacy_record_only_effects_keep_their_existing_gap(effect_type):
    """Regression guard: the two historical gaps must not disappear."""
    verification = verified_program(program_emitting(effect_type))[0]["mechanism_verification"]

    assert [gap["gap_id"] for gap in record_only_gaps(verification)] == ["RECORD_ONLY_EFFECT"]
    assert verification["verified"] is False


def test_record_only_program_stays_structurally_legal():
    """An unexecutable effect is a capability gap, not an invalid skill kit."""
    mechanic = program_emitting("damage")
    verification = verified_program(mechanic)[0]["mechanism_verification"]

    assert verification["structure_status"] == "STRUCTURE_VALID"
    # The one declared feature still binds, so the gap is about settlement only.
    assert [item["feature_id"] for item in verification["feature_coverage"]] == ["state_lifecycle"]


def test_runtime_gaps_are_reported_separately_from_record_only_effects():
    """Missing program and missing binding must not be confused with ledger-only."""
    no_program = verify_mechanism(
        kit(None),
        lambda current, scenario: {"status": "NOT_EXECUTED"},
    )
    assert [gap["gap_id"] for gap in no_program["capability_gaps"]] == [
        "EXECUTABLE_PROGRAM_MISSING"
    ]
    assert no_program["status"] == "STRUCTURAL_ONLY"
    assert record_only_gaps(no_program) == []

    unmapped = verify_mechanism(
        kit(
            program(
                [
                    rule(
                        [
                            {
                                "operation_id": "create",
                                "operation": "state_create",
                                "state_id": "mark",
                                "source_field": "event_id",
                            }
                        ],
                        identity="orphan_rule",
                        kind="skill_used",
                    )
                ],
                states=[{"state_id": "mark", "state_type": "qualification"}],
                feature_bindings=[],
                represented_feature_ids=["state_lifecycle"],
            )
        ),
        lambda current, scenario: {"status": "NOT_EXECUTED"},
    )
    gap_ids = [gap["gap_id"] for gap in unmapped["capability_gaps"]]
    assert "FEATURE_RULE_MAPPING_MISSING" in gap_ids
    assert "RECORD_ONLY_EFFECT" not in gap_ids


def test_record_only_set_tracks_the_interpreter_settlement_branches():
    """The verifier list must stay the exact complement of what the interpreter settles."""
    declared = set(get_args(MechanicEffectV1.model_fields["effect_type"].annotation))

    assert declared - SETTLED_EFFECT_TYPES == set(RECORD_ONLY_EFFECT_TYPES)
    assert not SETTLED_EFFECT_TYPES & set(RECORD_ONLY_EFFECT_TYPES)



