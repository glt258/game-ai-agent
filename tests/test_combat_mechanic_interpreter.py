"""Protect the generic bounded mechanic rule interpreter without character-specific branches."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from combat_semantics.mechanic_interpreter import (
    MechanicProgramExecutionError,
    interpret_mechanic_program,
)
from combat_semantics.mechanic_ir import (
    MAX_SIMULATION_TIME_MS,
    MechanicCapabilityGapV1,
    MechanicConditionBindingV1,
    MechanicConditionV1,
    MechanicEffectV1,
    MechanicEventV1,
    MechanicOperationV1,
    MechanicProgramProposalV1,
    MechanicProgramV1,
    MechanicReferenceError,
    MechanicResourceV1,
    MechanicRuleModifierV1,
    MechanicRuleV1,
    MechanicScheduleV1,
    MechanicStateSpecV1,
    MechanicSymbolTable,
    ResourceId,
    StateId,
    validate_mechanic_program_structure,
)


def test_mechanic_symbol_table_keeps_resource_and_state_ids_disjoint() -> None:
    symbols = MechanicSymbolTable.build(
        resource_ids={"sample_stack"},
        state_ids={"frost_mark", "sample_stack"},
        parameter_ids={"damage_ratio"},
    )

    with pytest.raises(MechanicReferenceError) as collision:
        symbols.resolve_resource("sample_stack")
    assert collision.value.reason_code == "MECHANIC_ID_NAMESPACE_COLLISION"

    with pytest.raises(MechanicReferenceError) as wrong_state_domain:
        symbols.resolve_state("sample_stack")
    assert wrong_state_domain.value.reason_code == "MECHANIC_ID_NAMESPACE_COLLISION"

    with pytest.raises(MechanicReferenceError) as wrong_resource_domain:
        symbols.resolve_resource("frost_mark")
    assert wrong_resource_domain.value.reason_code == "STATE_ID_USED_AS_RESOURCE"

    unambiguous_symbols = MechanicSymbolTable.build(
        resource_ids={"sample_stack"},
        state_ids={"frost_mark"},
    )
    assert isinstance(unambiguous_symbols.resolve_resource("sample_stack"), ResourceId)
    assert isinstance(unambiguous_symbols.resolve_state("frost_mark"), StateId)

    program = MechanicProgramProposalV1(states=[
        MechanicStateSpecV1(state_id="sample_stack", state_type="boolean"),
    ])
    assert "states.sample_stack:MECHANIC_ID_NAMESPACE_COLLISION" in (
        validate_mechanic_program_structure(program, resource_ids={"sample_stack"})
    )


def _event(
    event_id: str,
    event_type: str,
    at_ms: int,
    *,
    actor_id: str = "owner",
    slot: str | None = "e",
    mode_id: str | None = None,
    action_id: str | None = "action_1",
    target_id: str | None = "target_1",
    damage_id: str | None = None,
    sequence: int = 0,
    parameters: dict | None = None,
    replacement_target_id: str | None = None,
) -> MechanicEventV1:
    return MechanicEventV1(
        event_id=event_id,
        event_type=event_type,
        at_ms=at_ms,
        source={
            "actor_id": actor_id,
            "skill_slot": slot,
            "skill_mode_id": mode_id,
            "source_action_id": action_id,
            "target_id": target_id,
            "cause_damage_id": damage_id,
        },
        parameters=parameters or {},
        replacement_target_id=replacement_target_id,
        sequence=sequence,
    )


def _damage_effect(parameter_id: str = "damage") -> MechanicEffectV1:
    return MechanicEffectV1(
        effect_id="damage_effect",
        effect_type="additional_damage",
        target="target",
        amount_parameter_id=parameter_id,
        unit="percent_atk",
    )


def _program(
    *,
    parameters: dict[str, int | float],
    units: dict[str, str],
    rules: list[MechanicRuleV1],
    states: list[MechanicStateSpecV1] | None = None,
    resources: list[MechanicResourceV1] | None = None,
    modifiers: list[MechanicRuleModifierV1] | None = None,
    owner: str = "owner",
    gaps: list[MechanicCapabilityGapV1] | None = None,
) -> MechanicProgramV1:
    return MechanicProgramV1(
        owner_actor_id=owner,
        states=states or [],
        parameters=parameters,
        parameter_units=units,
        rules=rules,
        resources=resources or [],
        constellation_modifiers=modifiers or [],
        capability_gaps=gaps or [],
    )


def test_prototype_a_direct_damage_and_cooldown_emit_typed_effect() -> None:
    """A direct action can start a cooldown and later emit damage from a numeric target."""

    program = _program(
        parameters={"damage": 120, "cooldown": 8},
        units={"damage": "percent_atk", "cooldown": "seconds"},
        rules=[
            MechanicRuleV1(
                rule_id="start_cooldown",
                event_type="skill_used",
                operations=[MechanicOperationV1(
                    operation_id="start_e_cooldown",
                    operation="cooldown_start",
                    skill_slot="e",
                    amount_parameter_id="cooldown",
                )],
            ),
            MechanicRuleV1(
                rule_id="settle_hit",
                event_type="direct_hit",
                operations=[MechanicOperationV1(
                    operation_id="emit_damage",
                    operation="emit_effect",
                    effect=_damage_effect(),
                )],
            ),
        ],
    )
    events = [
        _event("use_e", "skill_used", 0),
        _event("hit_e", "direct_hit", 10, damage_id="damage_1"),
    ]

    first = interpret_mechanic_program(program, events)
    second = interpret_mechanic_program(program, events)

    assert first == second
    assert first["effects"][0]["amount"] == 120
    assert first["events"][0]["rules"][0]["status"] == "APPLIED"


def test_prototype_b_bounded_resource_accumulates_and_is_consumed() -> None:
    """Resource gain and spending share one non-negative capped ledger."""

    program = _program(
        parameters={"gain": 2, "cost": 2},
        units={"gain": "resource_units", "cost": "resource_units"},
        resources=[MechanicResourceV1(resource_id="charge", cap=4)],
        rules=[
            MechanicRuleV1(
                rule_id="gain_charge",
                event_type="direct_hit",
                operations=[MechanicOperationV1(
                    operation_id="gain",
                    operation="resource_delta",
                    resource_id="charge",
                    amount_parameter_id="gain",
                    direction="gain",
                )],
            ),
            MechanicRuleV1(
                rule_id="spend_charge",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="enough_charge",
                    expression=MechanicConditionV1(
                        operator="resource_compare",
                        resource_id="charge",
                        comparison="gte",
                        literal_value=2,
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="spend",
                    operation="resource_delta",
                    resource_id="charge",
                    amount_parameter_id="cost",
                    direction="spend",
                )],
            ),
        ],
    )

    result = interpret_mechanic_program(
        program,
        [
            _event("hit_one", "direct_hit", 0, action_id="a1", damage_id="d1"),
            _event("use_q", "skill_used", 1, slot="q", action_id="a2"),
        ],
    )

    assert result["resources"] == {"charge": 0.0}
    assert result["events"][1]["rules"][0]["status"] == "APPLIED"


def test_prototype_c_ordered_sequence_keeps_event_order_and_consumes_selected_items() -> None:
    """Ordered samples stay ordered and a later event can consume an exact prefix."""

    program = _program(
        parameters={"capacity": 3, "two_items": 2, "damage": 50},
        units={"capacity": "count", "two_items": "count", "damage": "percent_atk"},
        states=[MechanicStateSpecV1(
            state_id="samples",
            state_type="ordered_sequence",
            capacity_parameter_id="capacity",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="sample_hit",
                event_type="direct_hit",
                operations=[MechanicOperationV1(
                    operation_id="append_sample",
                    operation="sequence_append",
                    state_id="samples",
                    source_field="event_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="settle_after_two_samples",
                event_type="time_advanced",
                conditions=[MechanicConditionBindingV1(
                    condition_id="two_samples_exist",
                    expression=MechanicConditionV1(
                        operator="sequence_length_compare",
                        state_id="samples",
                        comparison="gte",
                        literal_value=2,
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="consume_samples",
                        operation="sequence_consume",
                        state_id="samples",
                        amount_parameter_id="two_items",
                    ),
                    MechanicOperationV1(
                        operation_id="emit_settlement",
                        operation="emit_effect",
                        effect=_damage_effect("damage"),
                    ),
                ],
            ),
        ],
    )
    events = [
        _event("sample_b", "direct_hit", 10, action_id="b", damage_id="db", sequence=2),
        _event("sample_a", "direct_hit", 10, action_id="a", damage_id="da", sequence=1),
        _event("settle", "time_advanced", 11, actor_id="owner", slot=None, action_id=None, target_id=None),
    ]

    result = interpret_mechanic_program(program, events)

    consumed = result["events"][-1]["rules"][0]["operations"][0]["consumed"]
    assert [item["value"] for item in consumed] == ["sample_a", "sample_b"]
    assert result["states"]["samples"]["items"] == []


def test_prototype_d_delayed_effect_is_one_shot_and_cancelled_by_event() -> None:
    """Relative schedules preserve their source and can be cancelled before firing."""

    schedule = MechanicScheduleV1(
        schedule_id="delayed_hit",
        mode="relative_delay",
        delay_parameter_id="delay",
        cancel_on_event_types=["target_invalidated"],
        effect=MechanicEffectV1(
            effect_id="deferred_damage",
            effect_type="additional_damage",
            target="target",
            amount_parameter_id="damage",
            unit="percent_atk",
        ),
    )
    program = _program(
        parameters={"delay": 100, "damage": 75},
        units={"delay": "milliseconds", "damage": "percent_atk"},
        rules=[MechanicRuleV1(
            rule_id="schedule_damage",
            event_type="skill_used",
            operations=[MechanicOperationV1(
                operation_id="schedule",
                operation="schedule_effect",
                schedule=schedule,
            )],
        )],
    )

    settled = interpret_mechanic_program(program, [
        _event("use", "skill_used", 0),
        _event("wait", "time_advanced", 50, actor_id="owner", slot=None, action_id=None, target_id=None),
    ])
    cancelled = interpret_mechanic_program(program, [
        _event("use", "skill_used", 0),
        _event("invalid", "target_invalidated", 50, actor_id="owner", slot=None, action_id=None, target_id="target_1"),
    ])

    assert settled["effects"][0]["at_ms"] == 100
    assert settled["effects"][0]["source"]["source_action_id"] == "action_1"
    assert cancelled["effects"] == []
    assert cancelled["events"][1]["status"] == "SCHEDULE_CANCELLED"


def test_prototype_e_target_mark_can_transfer_and_only_matching_invalidation_expires_it() -> None:
    """Target bindings retain identity through transfer and event-bound expiry."""

    program = _program(
        parameters={},
        units={},
        states=[MechanicStateSpecV1(
            state_id="mark",
            owner_scope="owner",
            state_type="target_mark",
            lifecycle="event_bound",
            expires_on_event="target_invalidated",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="bind_target",
                event_type="skill_used",
                operations=[MechanicOperationV1(
                    operation_id="bind",
                    operation="target_bind",
                    state_id="mark",
                    source_field="target_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="transfer_target",
                event_type="actor_switched",
                operations=[MechanicOperationV1(
                    operation_id="transfer",
                    operation="target_transfer",
                    state_id="mark",
                    source_field="replacement_target_id",
                )],
            ),
        ],
    )

    result = interpret_mechanic_program(program, [
        _event("bind", "skill_used", 0, target_id="target_a"),
        _event("transfer", "actor_switched", 1, actor_id="ally", slot=None, action_id=None, target_id=None, replacement_target_id="target_b"),
        _event("invalidate_a", "target_invalidated", 2, actor_id="owner", slot=None, action_id=None, target_id="target_a"),
        _event("invalidate_b", "target_invalidated", 3, actor_id="owner", slot=None, action_id=None, target_id="target_b"),
    ])

    assert result["events"][1]["rules"][0]["operations"][0]["to_target_id"] == "target_b"
    assert result["events"][2]["expired_states"] == []
    assert result["events"][3]["expired_states"] == [{"state_id": "mark", "owner_id": "owner", "reason": "EVENT_BOUNDARY"}]
    assert "mark" not in result["states"]


def test_prototype_f_multi_actor_support_sequence_records_each_actor_in_order() -> None:
    """A single interpreter can record legal support events from different actors."""

    program = _program(
        parameters={"capacity": 4},
        units={"capacity": "count"},
        states=[MechanicStateSpecV1(
            state_id="handoffs",
            owner_scope="owner",
            state_type="bounded_records",
            capacity_parameter_id="capacity",
        )],
        rules=[MechanicRuleV1(
            rule_id="record_handoff",
            event_type="support_switch",
            actor_scope="other",
            operations=[MechanicOperationV1(
                operation_id="append_actor",
                operation="records_append",
                state_id="handoffs",
                source_field="source_actor_id",
            )],
        )],
    )
    events = [
        _event("support_b", "support_switch", 0, actor_id="actor_b", slot="support", action_id="support_b"),
        _event("support_a", "support_switch", 0, actor_id="actor_a", slot="support", action_id="support_a", sequence=1),
    ]

    result = interpret_mechanic_program(program, events)

    actor_values = [item["value"] for item in result["states"]["handoffs"]["items"]]
    assert actor_values == ["actor_b", "actor_a"]
    assert [item["source"]["actor_id"] for item in result["states"]["handoffs"]["items"]] == actor_values


def test_prototype_g_followup_consumes_qualification_once_per_source_action() -> None:
    """Background damage requires a qualification and source-action dedupe."""

    program = _program(
        parameters={"damage": 40},
        units={"damage": "percent_atk"},
        states=[MechanicStateSpecV1(state_id="followup_ready", state_type="qualification", owner_scope="owner")],
        rules=[
            MechanicRuleV1(
                rule_id="grant_followup",
                event_type="support_switch",
                operations=[MechanicOperationV1(
                    operation_id="grant",
                    operation="state_create",
                    state_id="followup_ready",
                    source_field="event_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="settle_followup",
                event_type="direct_hit",
                actor_scope="other",
                conditions=[MechanicConditionBindingV1(
                    condition_id="followup_qualification",
                    expression=MechanicConditionV1(
                        operator="qualification_available",
                        state_id="followup_ready",
                    ),
                )],
                operations=[
                    MechanicOperationV1(
                        operation_id="consume_qualification",
                        operation="qualification_consume",
                        state_id="followup_ready",
                    ),
                    MechanicOperationV1(
                        operation_id="emit_followup",
                        operation="emit_effect",
                        effect=_damage_effect(),
                    ),
                ],
                dedupe_scope="source_action",
                max_triggers=4,
            ),
        ],
    )
    result = interpret_mechanic_program(program, [
        _event("support", "support_switch", 0, actor_id="owner", slot="support", action_id="support_1"),
        _event("follow_hit_1", "direct_hit", 1, actor_id="ally", slot="e", action_id="ally_e", damage_id="d1"),
        _event("follow_hit_2", "direct_hit", 2, actor_id="ally", slot="e", action_id="ally_e", damage_id="d2"),
    ])

    assert len(result["effects"]) == 1
    assert result["events"][2]["rules"][0]["status"] == "DEDUPED"
    assert result["states"]["followup_ready"]["available"] is False


def test_prototype_h_constellation_modifier_changes_conditions_and_damage_consumer() -> None:
    """A stable C1 modifier changes the rule that the same interpreter consumes."""

    program = _program(
        parameters={"damage": 100},
        units={"damage": "percent_atk"},
        rules=[MechanicRuleV1(
            rule_id="settle_hit",
            event_type="direct_hit",
            operations=[MechanicOperationV1(
                operation_id="emit_damage",
                operation="emit_effect",
                effect=_damage_effect(),
            )],
        )],
        modifiers=[
            MechanicRuleModifierV1(
                modifier_id="c1_damage_up",
                constellation_id="C1",
                rule_id="settle_hit",
                operation="multiply_parameter",
                parameter_id="damage",
                value=1.5,
            ),
            MechanicRuleModifierV1(
                modifier_id="c1_e_only",
                constellation_id="C1",
                rule_id="settle_hit",
                operation="add_condition",
                condition_id="e_only",
                condition=MechanicConditionV1(
                    operator="skill_slot",
                    expected_skill_slot="e",
                    actor_scope="source",
                ),
            ),
        ],
    )
    events = [
        _event("hit_e", "direct_hit", 0, slot="e", action_id="e1", damage_id="d1"),
        _event("hit_q", "direct_hit", 1, slot="q", action_id="q1", damage_id="d2"),
    ]

    base = interpret_mechanic_program(program, events, active_constellation_level=0)
    c1 = interpret_mechanic_program(program, events, active_constellation_level=1)

    assert [item["amount"] for item in base["effects"]] == [100, 100]
    assert [item["amount"] for item in c1["effects"]] == [150]
    assert c1["events"][1]["rules"][0]["status"] == "CONDITION_FALSE"
    assert len(c1["constellation_modifications"]) == 2


def test_skill_mode_condition_distinguishes_modes_without_role_specific_logic() -> None:
    """A generic rule can select one mode of the same skill slot from event provenance."""

    program = _program(
        parameters={"damage": 45},
        units={"damage": "percent_atk"},
        rules=[MechanicRuleV1(
            rule_id="tap_mode_followup",
            event_type="skill_used",
            conditions=[MechanicConditionBindingV1(
                condition_id="tap_mode_only",
                expression=MechanicConditionV1(
                    operator="skill_mode",
                    actor_scope="source",
                    expected_mode_id="tap",
                ),
            )],
            operations=[MechanicOperationV1(
                operation_id="emit_tap_followup",
                operation="emit_effect",
                effect=_damage_effect(),
            )],
        )],
    )

    tap = interpret_mechanic_program(program, [
        _event("tap", "skill_used", 0, slot="q", mode_id="tap", action_id="tap_action"),
    ])
    hold = interpret_mechanic_program(program, [
        _event("hold", "skill_used", 0, slot="q", mode_id="hold", action_id="hold_action"),
    ])

    assert [item["amount"] for item in tap["effects"]] == [45]
    assert hold["effects"] == []


def test_growth_scaled_parameter_uses_owner_skill_level_when_triggered_by_other_slot() -> None:
    """A Q-scaled effect keeps Q's effective level when a Support event triggers it."""

    levels = [Decimal(100 + 10 * index) for index in range(15)]
    program = MechanicProgramV1(
        owner_actor_id="owner",
        parameters={"q_damage": Decimal("100")},
        parameter_units={"q_damage": "percent_atk"},
        parameter_level_scaling={"q_damage": levels},
        parameter_skill_slots={"q_damage": "q"},
        rules=[MechanicRuleV1(
            rule_id="support_triggered_q_effect",
            event_type="support_switch",
            operations=[MechanicOperationV1(
                operation_id="emit_q_damage",
                operation="emit_effect",
                effect=_damage_effect("q_damage"),
            )],
        )],
    )

    result = interpret_mechanic_program(program, [
        _event("support", "support_switch", 0, slot="support", action_id="support1").model_copy(
            update={"skill_levels": {"q": 5}}
        )
    ])

    assert result["effects"][0]["amount"] == 140


def test_program_identity_and_irrelevant_names_do_not_change_mechanic_results() -> None:
    """Actor IDs and narrative labels are data, never interpreter branch keys."""

    program = _program(
        parameters={"damage": 80},
        units={"damage": "percent_atk"},
        rules=[MechanicRuleV1(
            rule_id="deal_hit",
            event_type="direct_hit",
            operations=[MechanicOperationV1(
                operation_id="emit_damage",
                operation="emit_effect",
                effect=_damage_effect(),
            )],
        )],
    )
    first = interpret_mechanic_program(program, [
        _event("hit", "direct_hit", 0, actor_id="owner", parameters={"skill_name": "Old name"})
    ])
    renamed_program = program.model_copy(update={"owner_actor_id": "different_actor"})
    renamed = interpret_mechanic_program(renamed_program, [
        _event("hit", "direct_hit", 0, actor_id="different_actor", parameters={"skill_name": "New name"})
    ])

    assert first["effects"][0]["amount"] == renamed["effects"][0]["amount"] == 80
    assert first["events"][0]["rules"][0]["status"] == renamed["events"][0]["rules"][0]["status"] == "APPLIED"
    with_unrelated_action = interpret_mechanic_program(program, [
        _event("hit", "direct_hit", 0, actor_id="owner", parameters={"skill_name": "Old name"}),
        _event("irrelevant_wait", "time_advanced", 1, slot=None, action_id=None, target_id=None),
    ])
    assert with_unrelated_action["effects"] == first["effects"]


def test_same_time_order_is_stable_and_reversing_sample_order_changes_sequence() -> None:
    """Queue ordering is explicit, while changing the event order changes the stored sequence."""

    program = _program(
        parameters={"capacity": 3},
        units={"capacity": "count"},
        states=[MechanicStateSpecV1(
            state_id="samples",
            state_type="ordered_sequence",
            capacity_parameter_id="capacity",
        )],
        rules=[MechanicRuleV1(
            rule_id="append_sample",
            event_type="direct_hit",
            operations=[MechanicOperationV1(
                operation_id="append",
                operation="sequence_append",
                state_id="samples",
                source_field="event_id",
            )],
        )],
    )
    alpha = _event("alpha", "direct_hit", 10, action_id="a", damage_id="da", sequence=1)
    beta = _event("beta", "direct_hit", 10, action_id="b", damage_id="db", sequence=2)

    stable_a = interpret_mechanic_program(program, [beta, alpha])
    stable_b = interpret_mechanic_program(program, [alpha, beta])
    reversed_order = interpret_mechanic_program(program, [
        alpha.model_copy(update={"sequence": 2}),
        beta.model_copy(update={"sequence": 1}),
    ])

    assert stable_a["states"] == stable_b["states"]
    assert [item["value"] for item in stable_a["states"]["samples"]["items"]] == ["alpha", "beta"]
    assert [item["value"] for item in reversed_order["states"]["samples"]["items"]] == ["beta", "alpha"]


def test_timed_state_expires_and_duplicate_event_identity_never_repeats_rewards() -> None:
    """State expiry is observable and duplicate input IDs fail closed."""

    program = _program(
        parameters={"duration": 20},
        units={"duration": "milliseconds"},
        states=[MechanicStateSpecV1(
            state_id="window",
            state_type="window",
            lifecycle="timed",
            duration_parameter_id="duration",
        )],
        rules=[MechanicRuleV1(
            rule_id="open_window",
            event_type="skill_used",
            operations=[MechanicOperationV1(
                operation_id="open",
                operation="state_create",
                state_id="window",
                source_field="event_id",
            )],
        )],
    )
    result = interpret_mechanic_program(program, [
        _event("use", "skill_used", 0),
        _event("late", "time_advanced", 20, actor_id="owner", slot=None, action_id=None, target_id=None),
    ])

    assert result["events"][1]["expired_states"] == [{"state_id": "window", "owner_id": "owner", "reason": "TIMEOUT"}]
    assert result["states"] == {}
    with pytest.raises(MechanicProgramExecutionError, match="MECHANIC_EVENT_ID_DUPLICATE"):
        interpret_mechanic_program(program, [
            _event("same", "skill_used", 0),
            _event("same", "skill_used", 1, action_id="action_2"),
        ])


def test_sequence_read_exposes_a_selected_item_to_later_rule_conditions() -> None:
    """Indexed reads preserve an ordered record and expose it through a named value."""

    program = _program(
        parameters={"capacity": 3, "read_index": 1, "damage": 55},
        units={"capacity": "count", "read_index": "count", "damage": "percent_atk"},
        states=[MechanicStateSpecV1(
            state_id="samples",
            state_type="ordered_sequence",
            capacity_parameter_id="capacity",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="append_sample",
                event_type="direct_hit",
                operations=[MechanicOperationV1(
                    operation_id="append",
                    operation="sequence_append",
                    state_id="samples",
                    source_field="event_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="read_second_sample",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="two_samples_ready",
                    expression=MechanicConditionV1(
                        operator="sequence_length_compare",
                        state_id="samples",
                        comparison="gte",
                        literal_value=2,
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="read_sample",
                    operation="sequence_read",
                    state_id="samples",
                    amount_parameter_id="read_index",
                    output_key="selected_sample",
                )],
            ),
            MechanicRuleV1(
                rule_id="settle_selected_sample",
                event_type="skill_used",
                conditions=[MechanicConditionBindingV1(
                    condition_id="selected_sample_matches",
                    expression=MechanicConditionV1(
                        operator="computed_value_match",
                        computed_value_key="selected_sample",
                        expected_value="sample_beta",
                    ),
                )],
                operations=[MechanicOperationV1(
                    operation_id="emit_read_result",
                    operation="emit_effect",
                    effect=_damage_effect(),
                )],
            ),
        ],
    )
    result = interpret_mechanic_program(program, [
        _event("sample_alpha", "direct_hit", 0, action_id="a", damage_id="da"),
        _event("sample_beta", "direct_hit", 1, action_id="b", damage_id="db"),
        _event("read", "skill_used", 2, slot="q", action_id="q1"),
    ])

    read_operation = next(
        op
        for rule in result["events"][-1]["rules"]
        if rule.get("rule_id") == "read_second_sample"
        for op in rule.get("operations", [])
    )
    assert read_operation["item"]["value"] == "sample_beta"
    assert result["effects"][0]["amount"] == 55


def test_timed_window_adjustment_extends_then_expires_at_the_new_deadline() -> None:
    """Window changes operate on the actual expiry time and remain time bounded."""

    program = _program(
        parameters={"duration": 100, "extension": 50},
        units={"duration": "milliseconds", "extension": "milliseconds"},
        states=[MechanicStateSpecV1(
            state_id="timed_window",
            owner_scope="owner",
            state_type="window",
            lifecycle="timed",
            duration_parameter_id="duration",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="open_window",
                event_type="skill_used",
                operations=[MechanicOperationV1(
                    operation_id="create_window",
                    operation="state_create",
                    state_id="timed_window",
                    source_field="event_id",
                )],
            ),
            MechanicRuleV1(
                rule_id="extend_window",
                event_type="actor_switched",
                operations=[MechanicOperationV1(
                    operation_id="extend",
                    operation="window_adjust",
                    state_id="timed_window",
                    amount_parameter_id="extension",
                    direction="increase",
                )],
            ),
        ],
    )
    result = interpret_mechanic_program(program, [
        _event("open", "skill_used", 0),
        _event("switch", "actor_switched", 50, actor_id="ally", slot=None, action_id=None, target_id=None),
        _event("before_deadline", "time_advanced", 149, slot=None, action_id=None, target_id=None),
        _event("at_deadline", "time_advanced", 150, slot=None, action_id=None, target_id=None),
    ])

    adjusted = result["events"][1]["rules"][0]["operations"][0]
    assert adjusted["previous_expires_at_ms"] == 100
    assert adjusted["expires_at_ms"] == 150
    assert result["events"][2]["expired_states"] == []
    assert result["events"][3]["expired_states"] == [{"state_id": "timed_window", "owner_id": "owner", "reason": "TIMEOUT"}]
    assert result["states"] == {}


def test_counter_decrement_rejects_underflow_without_partial_mutation() -> None:
    """Counter state supports partial consumption and leaves the prior value on underflow."""

    program = _program(
        parameters={"capacity": 4, "amount": 2},
        units={"capacity": "count", "amount": "count"},
        states=[MechanicStateSpecV1(
            state_id="layers",
            state_type="counter",
            capacity_parameter_id="capacity",
        )],
        rules=[
            MechanicRuleV1(
                rule_id="increment",
                event_type="skill_used",
                operations=[MechanicOperationV1(
                    operation_id="add_layer",
                    operation="state_increment",
                    state_id="layers",
                    amount_parameter_id="amount",
                )],
            ),
            MechanicRuleV1(
                rule_id="consume_layers",
                event_type="time_advanced",
                operations=[MechanicOperationV1(
                    operation_id="consume",
                    operation="state_decrement",
                    state_id="layers",
                    amount_parameter_id="amount",
                )],
            ),
        ],
    )
    result = interpret_mechanic_program(program, [
        _event("add", "skill_used", 0),
        _event("consume", "time_advanced", 1, slot=None, action_id=None, target_id=None),
        _event("consume_again", "time_advanced", 2, slot=None, action_id=None, target_id=None),
    ])

    assert result["states"]["layers"]["value"] == 0
    assert result["events"][2]["rules"][0]["status"] == "REJECTED"
    assert result["events"][2]["rules"][0]["reason_code"] == "MECHANIC_STATE_UNDERFLOW"


def test_invalid_reference_resource_overflow_and_unknown_primitive_fail_closed() -> None:
    """Malformed programs and resource overflow are not silently normalized."""

    with pytest.raises(ValidationError):
        _program(
            parameters={},
            units={},
            rules=[MechanicRuleV1(
                rule_id="bad_reference",
                event_type="direct_hit",
                conditions=[MechanicConditionBindingV1(
                    condition_id="unknown_state",
                    expression=MechanicConditionV1(operator="state_exists", state_id="missing_state"),
                )],
                operations=[MechanicOperationV1(
                    operation_id="clear_unknown",
                    operation="state_clear",
                    state_id="missing_state",
                )],
            )],
        )
    with pytest.raises(ValidationError):
        MechanicOperationV1(operation_id="unknown", operation="teleport")

    gap = MechanicCapabilityGapV1(
        gap_id="gap_unknown_primitive",
        intent="原始创意保留供人工评审。",
        missing_primitive="teleport_without_motion_model",
        represented_part="触发事件和目标仍可记录。",
        unrepresented_part="无法确定性推导移动轨迹。",
        affects_numeric_simulation=True,
        requires_human_input=True,
        recommended_extension="补充受控的位移目标与路径条件原语。",
    )
    proposal = MechanicProgramProposalV1(capability_gaps=[gap])
    assert proposal.capability_gaps[0].gap_id == gap.gap_id

    overflowing = _program(
        parameters={"gain": 2, "damage": 10},
        units={"gain": "resource_units", "damage": "percent_atk"},
        resources=[MechanicResourceV1(resource_id="charge", cap=1)],
        rules=[MechanicRuleV1(
            rule_id="overflow",
            event_type="direct_hit",
            operations=[
                MechanicOperationV1(
                    operation_id="too_much",
                    operation="resource_delta",
                    resource_id="charge",
                    amount_parameter_id="gain",
                    direction="gain",
                ),
                MechanicOperationV1(
                    operation_id="must_rollback",
                    operation="emit_effect",
                    effect=_damage_effect(),
                ),
            ],
        )],
    )
    result = interpret_mechanic_program(overflowing, [_event("hit", "direct_hit", 0)])
    assert result["resources"]["charge"] == 0
    assert result["effects"] == []
    assert result["events"][0]["rules"][0]["reason_code"] == "MECHANIC_RESOURCE_OUT_OF_RANGE"


def test_event_and_initial_state_limits_fail_closed() -> None:
    """Initial test state and external events obey the interpreter resource bounds."""

    program = _program(
        parameters={"record_cap": 300},
        units={"record_cap": "count"},
        rules=[],
        states=[MechanicStateSpecV1(
            state_id="records",
            state_type="bounded_records",
            capacity_parameter_id="record_cap",
        )],
    )
    oversized_state = {"items": [{"value": str(index)} for index in range(257)]}
    with pytest.raises(MechanicProgramExecutionError, match="MECHANIC_STATE_LIMIT"):
        interpret_mechanic_program(program, [], initial_states={"records": oversized_state})

    too_many_events = [
        _event(f"wait_{index}", "time_advanced", index, slot=None, action_id=None, target_id=None)
        for index in range(301)
    ]
    with pytest.raises(MechanicProgramExecutionError, match="MECHANIC_EXTERNAL_EVENT_LIMIT"):
        interpret_mechanic_program(program, too_many_events)

    with pytest.raises(ValidationError):
        MechanicEventV1(
            event_id="beyond_time_limit",
            event_type="time_advanced",
            at_ms=MAX_SIMULATION_TIME_MS + 1,
        )


def test_recursive_zero_delay_schedule_stops_at_derived_depth_limit() -> None:
    """A zero-delay rule loop cannot run without bound."""

    recursive_schedule = MechanicScheduleV1(
        schedule_id="loop",
        mode="relative_delay",
        delay_parameter_id="delay",
        effect=MechanicEffectV1(
            effect_id="loop_effect",
            effect_type="additional_damage",
            target="owner",
            amount_parameter_id="damage",
            unit="percent_atk",
        ),
    )
    program = _program(
        parameters={"delay": 0, "damage": 1},
        units={"delay": "milliseconds", "damage": "percent_atk"},
        rules=[
            MechanicRuleV1(
                rule_id="start_loop",
                event_type="skill_used",
                operations=[MechanicOperationV1(
                    operation_id="start",
                    operation="schedule_effect",
                    schedule=recursive_schedule,
                )],
            ),
            MechanicRuleV1(
                rule_id="continue_loop",
                event_type="scheduled",
                operations=[MechanicOperationV1(
                    operation_id="again",
                    operation="schedule_effect",
                    schedule=recursive_schedule,
                )],
            ),
        ],
    )

    with pytest.raises(MechanicProgramExecutionError, match="MECHANIC_DERIVED_DEPTH_LIMIT"):
        interpret_mechanic_program(program, [_event("start", "skill_used", 0)])


def test_unknown_ir_is_a_capability_gap_and_not_a_successful_execution() -> None:
    """A typed gap can preserve unrepresented design intent without claiming it ran."""

    gap = MechanicCapabilityGapV1(
        gap_id="gap_new_primitive",
        intent="在多个目标间分配标记后按优先级移动。",
        missing_primitive="priority_target_reassignment",
        represented_part="目标标记可以创建和消费。",
        unrepresented_part="优先级排序规则未定义。",
        affects_numeric_simulation=True,
        requires_human_input=True,
        recommended_extension="先定义有限排序字段和确定性并列规则。",
    )
    program = _program(parameters={}, units={}, rules=[], gaps=[gap])

    result = interpret_mechanic_program(program, [])

    assert result["status"] == "NOT_RUN"
    assert result["capability_gaps"][0]["gap_id"] == gap.gap_id
    assert result["events"] == []


def test_event_parameter_match_evaluates_exact_strings() -> None:
    """String-valued event selectors must never be parsed as numeric literals."""

    rule = MechanicRuleV1(
        rule_id="replay_phase_only",
        event_type="direct_hit",
        conditions=[MechanicConditionBindingV1(
            condition_id="phase_is_replay",
            expression=MechanicConditionV1(
                operator="event_parameter_match",
                parameter_key="phase",
                comparison="eq",
                expected_value="replay",
            ),
        )],
        operations=[MechanicOperationV1(
            operation_id="emit_replay_damage",
            operation="emit_effect",
            effect=_damage_effect(),
        )],
    )
    program = _program(
        parameters={"damage": 45},
        units={"damage": "percent_atk"},
        rules=[rule],
    )

    replay = interpret_mechanic_program(
        program,
        [_event("replay_hit", "direct_hit", 0, parameters={"phase": "replay"})],
    )
    sample = interpret_mechanic_program(
        program,
        [_event("sample_hit", "direct_hit", 0, parameters={"phase": "sample"})],
    )

    assert replay["events"][0]["rules"][0]["status"] == "APPLIED"
    assert replay["effects"][0]["amount"] == 45
    assert sample["events"][0]["rules"][0]["status"] == "CONDITION_FALSE"

