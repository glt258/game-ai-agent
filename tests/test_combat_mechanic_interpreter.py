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
    execution_id: str | None = None,
    cause_event_id: str | None = None,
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
            "skill_execution_id": execution_id,
            "cause_event_id": cause_event_id,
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


def test_combat_start_initializes_only_the_owner_once_before_any_time_zero_action():
    program = _program(
        parameters={}, units={},
        states=[MechanicStateSpecV1(state_id="stance", state_type="qualification", owner_scope="owner")],
        rules=[MechanicRuleV1(
            rule_id="opening_stance", event_type="combat_start", actor_scope="owner",
            operations=[MechanicOperationV1(
                operation_id="apply_stance", operation="emit_effect",
                effect=MechanicEffectV1(
                    effect_id="stance_effect", effect_type="state_apply", target="owner", state_id="stance",
                ),
            )],
        )],
    )
    result = interpret_mechanic_program(program, [
        _event("aaa", "skill_used", 0),
        _event("again", "actor_switched", 1, actor_id="other"),
        _event("cast", "skill_used", 2, slot="passive"),
    ])
    opening = result["events"][0]
    assert opening["event_type"] == "combat_start" and opening["at_ms"] == 0
    assert opening["source"]["actor_id"] == "owner" and opening["source"]["skill_slot"] == "passive"
    assert result["states"]["stance"]["available"] is True
    assert "stance" not in result["states_by_actor"]["other"]
    assert len(result["effects"]) == 1
    assert result["execution_evidence"]["events_received"] == 3
    assert interpret_mechanic_program(program, [])["status"] == "EXECUTED"
    assert interpret_mechanic_program(_program(parameters={}, units={}, rules=[]), [])["events"] == []
    with pytest.raises(MechanicProgramExecutionError, match="MECHANIC_EXTERNAL_DERIVED_EVENT_FORBIDDEN"):
        interpret_mechanic_program(program, [_event("forged", "combat_start", 0)])


def _two_press_program():
    return MechanicProgramV1(
        owner_actor_id="owner", recast_window_ms=4000,
        states=[MechanicStateSpecV1(state_id="mark", state_type="target_mark", owner_scope="target")],
        parameters={"damage": 120}, parameter_units={"damage": "percent_atk"},
        rules=[MechanicRuleV1(
            rule_id="second_impact", event_type="second_hit", actor_scope="owner",
            conditions=[MechanicConditionBindingV1(
                condition_id="source_e", expression=MechanicConditionV1(
                    operator="skill_slot", expected_skill_slot="e", actor_scope="owner",
                ),
            )],
            operations=[
                MechanicOperationV1(
                    operation_id="apply_mark", operation="emit_effect",
                    effect=MechanicEffectV1(
                        effect_id="mark_effect", effect_type="state_apply", target="target", state_id="mark",
                    ),
                ),
                MechanicOperationV1(
                    operation_id="deal_damage", operation="emit_effect",
                    effect=MechanicEffectV1(
                        effect_id="impact", effect_type="damage", target="target",
                        amount_parameter_id="damage", unit="percent_atk",
                    ),
                ),
            ],
        )],
    )


def _recast_events(*, cast_ms=4000, hit_ms=4100, **hit_overrides):
    # The first cast is a legacy action without an explicit execution ID.
    first = _event("first", "skill_used", 0, action_id="one", target_id="first_target")
    second = _event(
        "second", "second_cast", cast_ms, action_id="two", execution_id="exec_2",
        target_id="enemy", cause_event_id="first",
    )
    source = dict(action_id="two", execution_id="exec_2", target_id="enemy", cause_event_id="second")
    source.update(hit_overrides)
    hit = _event("impact", "second_hit", hit_ms, sequence=1, **source)
    return first, second, hit


@pytest.mark.parametrize("hit_ms", [4000, 4100])
def test_second_press_uses_cast_window_and_only_real_second_hit_marks_target(hit_ms):
    first, second, hit = _recast_events(hit_ms=hit_ms)
    program = _two_press_program()
    prefix = [first, _event("first_hit", "direct_hit", 1, action_id="one"), second]
    assert not interpret_mechanic_program(program, prefix)["effects"]
    trace = interpret_mechanic_program(program, [hit, *prefix])
    assert trace["states_by_actor"]["enemy"]["mark"]["target_id"] == "enemy"
    assert len(trace["damage_intents"]) == 1
    assert trace["damage_intents"][0]["source_event_type"] == "second_hit"
    assert trace["damage_intents"][0]["skill_execution_id"] == "exec_2"
    assert trace["damage_intents"][0]["target_id"] == "enemy"


@pytest.mark.parametrize("case", [
    "late", "same_time", "missing_first", "missing_second", "wrong_parent", "wrong_mode",
    "wrong_action", "wrong_execution", "wrong_target", "reuse_first_action", "other_actor",
])
def test_recast_requires_an_unbroken_owner_and_execution_chain(case):
    first, second, hit = _recast_events()
    if case in ("late", "same_time"):
        second = second.model_copy(update={"at_ms": 4001 if case == "late" else 0})
    if case == "reuse_first_action":
        first = _event("first", "skill_used", 0, action_id="two")
    if case == "other_actor":
        first = _event("first", "skill_used", 0, actor_id="other")
    overrides = {
        "wrong_parent": {"cause_event_id": "first"}, "wrong_mode": {"mode_id": "other"},
        "wrong_action": {"action_id": "one"}, "wrong_execution": {"execution_id": "other"},
        "wrong_target": {"target_id": "other"},
    }
    if case in overrides:
        hit = _recast_events(**overrides[case])[-1]
    events = [item for item in (first, second, hit) if case != f"missing_{item.event_id}"]
    trace = interpret_mechanic_program(_two_press_program(), events)
    assert trace["events"][-1]["status"] == "REJECTED"
    assert not trace["effects"] and not trace["damage_intents"]
    assert all("mark" not in actor for actor in trace["states_by_actor"].values())


def test_recast_replays_cannot_reopen_the_window_or_duplicate_impact():
    first, second, hit = _recast_events(cast_ms=50, hit_ms=100)
    repeated_first = first.model_copy(update={"event_id": "first_again", "at_ms": 2})
    repeated_cast = second.model_copy(update={"event_id": "second_again", "at_ms": 60})
    reopened = _event("reopen", "second_cast", 70, cause_event_id="first_again",
                      action_id="three", execution_id="exec_3")
    repeated_hit = hit.model_copy(update={"event_id": "impact_again", "at_ms": 101})
    events = [first, repeated_first, second, repeated_cast, reopened, hit, repeated_hit]
    trace = interpret_mechanic_program(_two_press_program(), events)
    rejected = {item["event_id"] for item in trace["events"] if item["status"] == "REJECTED"}
    assert rejected == {"second_again", "reopen", "impact_again"}
    assert len(trace["damage_intents"]) == 1 and len(trace["effects"]) == 2
    teammate = _two_press_program().model_copy(update={"owner_actor_id": "teammate", "recast_window_ms": None})
    other = interpret_mechanic_program(teammate, [first, second, hit])
    assert not other["effects"] and not other["execution_evidence"]["rejected_operations"]


def test_untargeted_recast_locks_only_the_first_hit_with_a_valid_damage_source():
    first, _, hit = _recast_events()
    second = _event(
        "second", "second_cast", 100, action_id="two", execution_id="exec_2",
        target_id=None, cause_event_id="first",
    )
    invalid = MechanicEventV1.model_validate({
        **hit.model_dump(), "at_ms": 120, "event_id": "forged_damage",
        "damage_application": {"damage_action_id": "unrelated", "application_id": "app_0"},
    })
    result = interpret_mechanic_program(_two_press_program(), [first, second, invalid, hit])
    assert result["events"][2]["reason_code"] == "MECHANIC_DAMAGE_ACTION_UNKNOWN"
    assert result["states_by_actor"]["enemy"]["mark"]["target_id"] == "enemy"
    assert len(result["damage_intents"]) == 1


@pytest.mark.parametrize("press", ["skill_used", "second_cast"])
def test_recast_cannot_chain_from_a_press_whose_resource_payment_was_rejected(press):
    payload = _two_press_program().model_dump()
    payload["resources"] = [{"resource_id": "charge", "cap": 1}]
    payload["parameters"]["cost"] = Decimal(1)
    payload["parameter_units"]["cost"] = "resource_units"
    payload["rules"].append({
        "rule_id": "pay_for_press", "event_type": press,
        "operations": [{
            "operation_id": "pay", "operation": "resource_delta", "resource_id": "charge",
            "amount_parameter_id": "cost", "direction": "spend",
        }],
    })
    program = MechanicProgramV1.model_validate(payload)
    events = list(_recast_events())
    blocked = interpret_mechanic_program(program, events)
    index = 0 if press == "skill_used" else 1
    # An observed event still belongs in the ordinary trace. Its rejected
    # operation cannot authorize the next part of the action, though.
    assert blocked["events"][index]["status"] == "ACCEPTED"
    assert blocked["events"][index]["rules"][0]["reason_code"] == "MECHANIC_RESOURCE_OUT_OF_RANGE"
    assert all(event["status"] == "REJECTED" for event in blocked["events"][index + 1:])
    assert not blocked["effects"] and not blocked["damage_intents"]
    assert "mark" not in blocked["states_by_actor"].get("enemy", {})
    funded = interpret_mechanic_program(program, events, initial_resources={"charge": 1})
    assert funded["resources"]["charge"] == 0
    assert len(funded["damage_intents"]) == 1


@pytest.mark.parametrize("ordinary_first", [False, True])
def test_second_cast_execution_cannot_reenter_first_segment_by_relabelling_hit(ordinary_first):
    payload = _two_press_program().model_dump()
    payload["resources"] = [{"resource_id": "charge", "cap": 3}]
    payload["parameters"]["gain"] = Decimal(1)
    payload["parameter_units"]["gain"] = "resource_units"
    payload["rules"].append({
        "rule_id": "ordinary_gain", "event_type": "direct_hit", "actor_scope": "owner",
        "operations": [{
            "operation_id": "gain", "operation": "resource_delta", "resource_id": "charge",
            "amount_parameter_id": "gain", "direction": "gain",
        }],
    })
    program = MechanicProgramV1.model_validate(payload)
    first, second, hit = _recast_events(cast_ms=50, hit_ms=100)
    spoofed = hit.model_copy(update={
        "event_type": "direct_hit", "event_id": "relabelled", "at_ms": 75 if ordinary_first else 125,
    })
    trace = interpret_mechanic_program(program, [first, second, hit, spoofed])
    rejected = next(item for item in trace["events"] if item["event_id"] == "relabelled")
    assert rejected["status"] == "REJECTED"
    assert trace["resources"]["charge"] == 0
    assert len(trace["damage_intents"]) == 1
    # The action label can recur in a genuinely new execution.
    other = _event("different", "direct_hit", 130, action_id="two", execution_id="exec_3")
    valid = interpret_mechanic_program(program, [first, second, hit, other])
    assert valid["resources"]["charge"] == 1
    assert len(valid["damage_intents"]) == 1


def test_ordinary_hit_execution_cannot_later_be_claimed_as_a_second_cast():
    first, second, hit = _recast_events(cast_ms=50, hit_ms=100)
    earlier = _event("ordinary", "direct_hit", 10, action_id="two", execution_id="exec_2")
    result = interpret_mechanic_program(_two_press_program(), [first, earlier, second, hit])
    assert result["events"][2]["reason_code"] == "MECHANIC_RECAST_EXECUTION_MISMATCH"
    assert not result["effects"] and not result["damage_intents"]


def test_scheduled_or_extra_events_cannot_impersonate_a_recast_source():
    program = _two_press_program()
    first, second, hit = _recast_events()
    for event in (
        _event("first", "scheduled", 0), first.model_copy(update={"derived_depth": 1}),
        second.model_copy(update={"derived_depth": 1}), hit.model_copy(update={"derived_depth": 1}),
    ):
        with pytest.raises(MechanicProgramExecutionError, match="MECHANIC_EXTERNAL_DERIVED_EVENT_FORBIDDEN"):
            interpret_mechanic_program(program, [event])
    forged = _event("first", "time_advanced", 0, action_id="one")
    trace = interpret_mechanic_program(program, [forged, second, hit])
    assert trace["events"][1]["reason_code"] == "MECHANIC_RECAST_SOURCE_MISMATCH"
    assert not trace["effects"] and not trace["damage_intents"]


def test_recast_requires_an_opted_in_program_and_explicit_source_fields():
    first, second, hit = _recast_events()
    legacy = _program(parameters={}, units={}, rules=[])
    assert "recast_window_ms" not in legacy.model_dump(mode="json")
    trace = interpret_mechanic_program(legacy, [first, second, hit])
    assert [event["reason_code"] for event in trace["events"][1:]] == ["MECHANIC_RECAST_UNAVAILABLE"] * 2
    for field in ("skill_execution_id", "source_action_id", "cause_event_id", "target_id", "actor_id"):
        payload = hit.model_dump()
        payload["source"].pop(field)
        with pytest.raises(ValidationError):
            MechanicEventV1.model_validate(payload)


@pytest.mark.parametrize("window", [0, -1, 60001, 1.5, True, "4000"])
def test_recast_window_is_a_strict_bounded_millisecond_count(window):
    with pytest.raises(ValidationError):
        MechanicProgramV1(owner_actor_id="owner", recast_window_ms=window)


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


@pytest.mark.parametrize(
    "event_type",
    ["area_enter", "area_exit", "distance_threshold", "waypoint_reached", "target_range_enter"],
)
def test_unimplemented_spatial_event_types_are_rejected(event_type: str) -> None:
    """No movement or geometry producer exists for these candidate event names."""

    with pytest.raises(ValidationError):
        MechanicEventV1(
            event_id="unsupported_spatial_event",
            event_type=event_type,
            at_ms=0,
        )


def test_state_owner_scope_cannot_select_another_teammate() -> None:
    """The IR cannot directly bind a timed State store to an arbitrary teammate."""

    with pytest.raises(ValidationError):
        MechanicStateSpecV1(
            state_id="ally_window",
            state_type="window",
            lifecycle="timed",
            duration_parameter_id="duration",
            owner_scope="other",
        )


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

