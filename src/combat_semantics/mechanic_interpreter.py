"""Interpret the bounded generic Combat Mechanic IR as a discrete event trace.

This module is an authoring simulator, not a frame loop. It accepts only the
versioned typed IR, runs deterministic operations over bounded state, and
records effects instead of applying game physics.
"""

from __future__ import annotations

import heapq
import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from math import isfinite
from typing import Any, Mapping

from .damage_intent import (
    DamageApplicationKey, DamageIntentV1, DamageNumericSourceV1, DamageSpendScalingV1,
    compute_intent_multiplier, make_damage_intent,
)
from .mechanic_ir import (
    MAX_DERIVED_DEPTH,
    MAX_DERIVED_EVENTS,
    MAX_EXTERNAL_EVENTS,
    MAX_SCHEDULED_EFFECTS,
    MAX_SIMULATION_TIME_MS,
    MAX_STATE_RECORDS,
    MAX_TRACE_RECORDS,
    MechanicConditionV1,
    MechanicEventV1,
    MechanicOperationV1,
    MechanicProgramV1,
    MechanicRuleV1,
    MechanicSpendReceiptV1,
    MechanicScheduleV1,
    MechanicStateSpecV1,
    mechanic_rule_order,
)


class MechanicProgramExecutionError(ValueError):
    """Raised when an input or program cannot be safely interpreted."""


@dataclass
class _Runtime:
    program: MechanicProgramV1
    original_program: MechanicProgramV1
    constellation_modifications: list[dict[str, Any]]
    states: dict[str, Any]
    computed_values: dict[str, Any]
    resources: dict[str, Decimal]
    cooldown_ready_at: dict[tuple[str, str], int]
    schedules: dict[str, dict[str, Any]]
    fired_schedule_payloads: dict[str, dict[str, Any]]
    effects: list[dict[str, Any]]
    damage_intents: dict[DamageApplicationKey, DamageIntentV1]
    event_history: list[MechanicEventV1]
    recast_sources: dict[str, MechanicEventV1]
    actor_identities: Mapping[str, Mapping[str, str]]
    constellation_levels: Mapping[str, int]
    rule_triggers: dict[str, int]
    used_events: set[str]
    used_rule_sources: set[tuple[str, Any]]
    used_effects: set[tuple[str, str]]
    spend_receipts: dict[tuple[str, str, str, str | None, str], MechanicSpendReceiptV1]
    spend_outcomes: dict[tuple[str, str, str, str | None, str], dict[str, Any]]
    actor_states: dict[str, dict[str, Any]]
    actor_resources: dict[str, dict[str, Decimal]]
    computed_by_actor: dict[str, dict[str, Any]]
    team_actor_ids: set[str]
    current_actor_id: str
    schedule_order: int = 0


def interpret_mechanic_program(
    program: MechanicProgramV1 | Mapping[str, Any],
    events: list[MechanicEventV1 | Mapping[str, Any]],
    *,
    initial_resources: Mapping[str, int | float | Decimal] | None = None,
    initial_states: Mapping[str, Any] | None = None,
    actor_identities: Mapping[str, Mapping[str, str]] | None = None,
    constellation_levels: Mapping[str, int] | None = None,
    active_constellation_level: int = 0,
    initial_resources_by_actor: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a deterministic trace for bounded, provenance-carrying events.

    Input event order at the same logical timestamp is normalized by
    ``(at_ms, sequence, event_id)``. Scheduled effects use the same ordering
    contract and are represented as derived ``scheduled`` events.
    """

    if not isinstance(program, MechanicProgramV1):
        program = MechanicProgramV1.model_validate(program)
    if len(events) > MAX_EXTERNAL_EVENTS:
        raise MechanicProgramExecutionError("MECHANIC_EXTERNAL_EVENT_LIMIT")
    if active_constellation_level < 0 or active_constellation_level > 6:
        raise MechanicProgramExecutionError("MECHANIC_CONSTELLATION_LEVEL_INVALID")

    normalized_events = [
        item if isinstance(item, MechanicEventV1) else MechanicEventV1.model_validate(item)
        for item in events
    ]
    if any(item.derived_depth != 0 or item.event_type in {"scheduled", "combat_start"} for item in normalized_events):
        raise MechanicProgramExecutionError("MECHANIC_EXTERNAL_DERIVED_EVENT_FORBIDDEN")
    normalized_events.sort(key=lambda item: (item.at_ms, item.sequence, item.event_id))
    if len({item.event_id for item in normalized_events}) != len(normalized_events):
        raise MechanicProgramExecutionError("MECHANIC_EVENT_ID_DUPLICATE")
    if normalized_events and normalized_events[-1].at_ms > MAX_SIMULATION_TIME_MS:
        raise MechanicProgramExecutionError("MECHANIC_TIME_LIMIT")

    effective_program, modifier_trace = _apply_constellation_modifiers(
        program,
        active_constellation_level,
    )
    resources = {item.resource_id: Decimal("0") for item in effective_program.resources}
    for resource_id, value in (initial_resources or {}).items():
        if resource_id not in resources:
            raise MechanicProgramExecutionError(f"MECHANIC_UNKNOWN_INITIAL_RESOURCE:{resource_id}")
        resources[resource_id] = _decimal(value, "MECHANIC_INITIAL_RESOURCE_INVALID")
        resource_spec = next(item for item in effective_program.resources if item.resource_id == resource_id)
        if resources[resource_id] < 0 or (
            resource_spec.cap is not None and resources[resource_id] > Decimal(str(resource_spec.cap))
        ):
            raise MechanicProgramExecutionError(f"MECHANIC_INITIAL_RESOURCE_OUT_OF_RANGE:{resource_id}")
        if (
            program.dynamic_resource_scaling_version is not None
            and resource_spec.quantity_kind == "discrete_stack"
            and resources[resource_id] != resources[resource_id].to_integral_value()
        ):
            raise MechanicProgramExecutionError(f"MECHANIC_STACK_RESOURCE_MUST_BE_INTEGER:{resource_id}")

    states: dict[str, Any] = {}
    for state_id, value in (initial_states or {}).items():
        if state_id not in {item.state_id for item in effective_program.states}:
            raise MechanicProgramExecutionError(f"MECHANIC_UNKNOWN_INITIAL_STATE:{state_id}")
        states[state_id] = deepcopy(value)
    try:
        _check_state_limit(states)
    except _OperationFailure as error:
        raise MechanicProgramExecutionError(error.reason_code) from None

    runtime = _Runtime(
        program=effective_program,
        original_program=program,
        constellation_modifications=modifier_trace,
        states=states,
        computed_values={},
        resources=resources,
        cooldown_ready_at={},
        schedules={},
        fired_schedule_payloads={},
        effects=[],
        damage_intents={},
        event_history=[],
        recast_sources={},
        actor_identities=actor_identities or {},
        constellation_levels=constellation_levels or {},
        rule_triggers={},
        used_events=set(),
        used_rule_sources=set(),
        used_effects=set(),
        spend_receipts={},
        spend_outcomes={},
        actor_states={program.owner_actor_id: states},
        actor_resources={program.owner_actor_id: resources},
        computed_by_actor={},
        team_actor_ids={program.owner_actor_id, *(actor_identities or {}), *(e.source.actor_id for e in normalized_events if e.source.actor_id)},
        current_actor_id=program.owner_actor_id,
    )
    for actor_id, values in (initial_resources_by_actor or {}).items():
        if actor_id not in runtime.team_actor_ids:
            raise MechanicProgramExecutionError("MECHANIC_RESOURCE_ACTOR_UNKNOWN")
        ledger = runtime.actor_resources.setdefault(actor_id, {key: Decimal("0") for key in resources})
        for key, value in values.items():
            if key not in resources:
                continue
            ledger[key] = _decimal(value, "MECHANIC_INITIAL_RESOURCE_INVALID")
            spec = next(item for item in program.resources if item.resource_id == key)
            if ledger[key] < 0 or (spec.cap is not None and ledger[key] > Decimal(str(spec.cap))):
                raise MechanicProgramExecutionError("MECHANIC_INITIAL_RESOURCE_OUT_OF_RANGE")
            if (
                program.dynamic_resource_scaling_version is not None
                and spec.quantity_kind == "discrete_stack"
                and ledger[key] != ledger[key].to_integral_value()
            ):
                raise MechanicProgramExecutionError("MECHANIC_STACK_RESOURCE_MUST_BE_INTEGER")
    pending: list[tuple[int, int, str, MechanicEventV1]] = []
    for event in normalized_events:
        heapq.heappush(pending, (event.at_ms, event.sequence, event.event_id, event))
    if any(rule.event_type == "combat_start" for rule in effective_program.rules):
        # A simulation is one battle. Initialize its owner once, before even
        # sequence-zero actions, without adding an external action to the log.
        start = MechanicEventV1(
            event_id="runtime:combat_start",
            event_type="combat_start",
            at_ms=0,
            source={
                "actor_id": effective_program.owner_actor_id,
                "skill_slot": "passive",
                "source_action_id": "runtime:combat_start",
            },
            derived_depth=1,
            provenance_status="simulator_accepted",
        )
        if any(event.event_id == start.event_id for event in normalized_events):
            raise MechanicProgramExecutionError("MECHANIC_EVENT_ID_DUPLICATE")
        heapq.heappush(pending, (0, -1, start.event_id, start))

    trace: list[dict[str, Any]] = []
    derived_count = 0
    last_time_ms = 0
    receipt_ordering = effective_program.dynamic_resource_scaling_version is not None
    rules = sorted(
        effective_program.rules,
        key=lambda rule: mechanic_rule_order(rule, receipt_ordering=receipt_ordering),
    )
    damage_actions, fixed_damage_actions = _damage_action_scopes(rules)
    state_specs = {item.state_id: item for item in effective_program.states}
    resources_by_id = {item.resource_id: item for item in effective_program.resources}

    while pending:
        at_ms, sequence, event_id, event = heapq.heappop(pending)
        if len(trace) >= MAX_TRACE_RECORDS:
            raise MechanicProgramExecutionError("MECHANIC_TRACE_LIMIT")
        if at_ms < last_time_ms or at_ms > MAX_SIMULATION_TIME_MS:
            raise MechanicProgramExecutionError("MECHANIC_TIME_LIMIT")
        if event.derived_depth > MAX_DERIVED_DEPTH:
            raise MechanicProgramExecutionError("MECHANIC_DERIVED_DEPTH_LIMIT")
        if event.derived_depth == 0 and event.event_type == "scheduled":
            raise MechanicProgramExecutionError("MECHANIC_EXTERNAL_SCHEDULED_EVENT_FORBIDDEN")
        if event.derived_depth > 0:
            derived_count += 1
            if derived_count > MAX_DERIVED_EVENTS:
                raise MechanicProgramExecutionError("MECHANIC_DERIVED_EVENT_LIMIT")
        last_time_ms = at_ms
        if (effective_program.recast_window_ms is not None and event.event_type == "direct_hit"
                and event.source.skill_slot == "e" and event.source.actor_id == effective_program.owner_actor_id
                and any(prior.event_type == "second_cast" and _same_execution(prior, event)
                        for prior in runtime.event_history)):
            # A new event ID cannot turn the projectile into a first-segment
            # hit and earn a second resource gain, even before it lands.
            trace.append(_event_trace(event, "REJECTED", reason_code="MECHANIC_RECAST_HIT_MISMATCH", rejected_operations=1))
            continue
        if event.event_type in {"second_cast", "second_hit"}:
            # Team simulations feed the same event stream to each owner. Only
            # the program owning this E can authorize its recast and effects.
            if event.source.actor_id != effective_program.owner_actor_id:
                trace.append(_event_trace(event, "IGNORED", reason_code="MECHANIC_RECAST_OTHER_ACTOR"))
                continue
            rejection = _recast_rejection_reason(runtime, event)
            if rejection is not None:
                trace.append(_event_trace(event, "REJECTED", reason_code=rejection, rejected_operations=1))
                continue
        try:
            damage_action_id = _select_damage_action(
                event, effective_program.owner_actor_id, damage_actions, fixed_damage_actions.values(),
            )
        except _OperationFailure as error:
            trace.append(_event_trace(event, "REJECTED", reason_code=error.reason_code, rejected_operations=1))
            continue
        _bind_actor(runtime, event.source.actor_id or program.owner_actor_id)
        expired_states = _expire_timed_states(runtime, state_specs, at_ms, event)
        _advance_schedules(runtime, at_ms, event, pending, trace)
        scheduled_effect = _settle_scheduled_event(
            runtime,
            event,
            state_specs,
            resources_by_id,
        )

        _annotate_states(runtime, event)

        if event.event_id in runtime.used_events:
            trace.append(_event_trace(event, "REJECTED", reason_code="MECHANIC_EVENT_DUPLICATE"))
            continue
        runtime.used_events.add(event.event_id)
        if event.resource_deltas:
            resource_snapshot = deepcopy(runtime.resources)
            try:
                for resource_id, delta in event.resource_deltas.items():
                    if resource_id not in resources_by_id:
                        raise _OperationFailure("MECHANIC_UNKNOWN_RESOURCE", resource_id)
                    _change_resource(runtime, resource_id, delta, resources_by_id, resource_id)
            except _OperationFailure as error:
                runtime.resources.clear()
                runtime.resources.update(resource_snapshot)
                trace.append(_event_trace(event, "REJECTED", reason_code=error.reason_code, rejected_operations=1))
                continue
        matching_rules: list[dict[str, Any]] = []
        for rule in rules:
            if rule.event_type != event.event_type or not _actor_scope_matches(rule, event, effective_program.owner_actor_id):
                continue
            if runtime.rule_triggers.get(rule.rule_id, 0) >= rule.max_triggers:
                matching_rules.append({"rule_id": rule.rule_id, "status": "LIMIT_REACHED"})
                continue
            if not _passes_dedupe(runtime, rule, event):
                matching_rules.append({"rule_id": rule.rule_id, "status": "DEDUPED"})
                continue
            conditions_passed = all(
                _evaluate_condition(
                    binding.expression,
                    runtime,
                    event,
                    state_specs,
                    active_constellation_level,
                )
                for binding in rule.conditions
            )
            if not conditions_passed:
                matching_rules.append({"rule_id": rule.rule_id, "status": "CONDITION_FALSE"})
                continue

            snapshot = _snapshot_runtime(runtime)
            pending_snapshot = list(pending)
            rule_effects_start = len(runtime.effects)
            operation_records: list[dict[str, Any]] = []
            replayed_transaction = False
            try:
                for operation in rule.operations:
                    before_operation = _snapshot_runtime(runtime)
                    record = _execute_operation(
                        operation, runtime, event, state_specs, resources_by_id, pending,
                        damage_action_id=damage_action_id,
                        fixed_damage_action_id=fixed_damage_actions.get((rule.rule_id, operation.operation_id)),
                    )
                    record["changed"] = any(getattr(runtime, key) != before_operation[key] for key in (
                        "actor_states", "actor_resources", "computed_by_actor", "cooldown_ready_at",
                        "schedules", "effects", "spend_receipts", "spend_outcomes"
                    ))
                    operation_records.append(record)
                    # A receipt and its same-rule payoff commit together. A
                    # replay must not run a trailing clear against a new mark.
                    if (operation is rule.operations[0] and operation.operation == "resource_spend_receipt"
                            and event.event_type == "skill_used" and event.source.skill_slot == "r"
                            and record["status"] == "IDEMPOTENT_REPLAY"
                            and any(op.dynamic_damage and op.dynamic_damage.receipt_ref == operation.receipt_ref
                                    for op in rule.operations)):
                        replayed_transaction = True
                        break
            except _OperationFailure as error:
                _restore_runtime(runtime, snapshot)
                if error.spend_attempt_key is not None:
                    operation = next(
                        (item for item in rule.operations if item.operation_id == error.operation_id),
                        None,
                    )
                    runtime.spend_outcomes.setdefault(error.spend_attempt_key, {
                        "spend_action_id": error.operation_id,
                        "resource_id": operation.resource_id if operation is not None else None,
                        "status": "REJECTED",
                        "receipt_id": None,
                        "reason_code": error.reason_code,
                    })
                pending[:] = pending_snapshot
                heapq.heapify(pending)
                matching_rules.append({
                    "rule_id": rule.rule_id,
                    "status": "REJECTED",
                    "reason_code": error.reason_code,
                    "operation_id": error.operation_id,
                })
                continue

            if replayed_transaction or (operation_records and all(
                record["status"] == "NOT_SELECTED"
                or (record["status"] == "IDEMPOTENT_REPLAY" and "damage_intent_id" in record)
                for record in operation_records
            )):
                # Nonselected or replayed damage must not use a rule's trigger budget.
                matching_rules.append({
                    "rule_id": rule.rule_id,
                    "status": operation_records[0]["status"],
                    "operations": operation_records,
                })
                continue
            _annotate_states(runtime, event)
            runtime.rule_triggers[rule.rule_id] = runtime.rule_triggers.get(rule.rule_id, 0) + 1
            _record_dedupe(runtime, rule, event)
            matching_rules.append({
                "rule_id": rule.rule_id,
                "status": "APPLIED",
                "operations": operation_records,
                "effect_ids": [item["effect_id"] for item in runtime.effects[rule_effects_start:]],
                "state_changes": int(runtime.actor_states != snapshot["actor_states"]),
                "resource_changes": int(runtime.actor_resources != snapshot["actor_resources"]),
            })

        # Event history includes observed inputs with rejected operations.
        # Only settled presses may authorize a following press or hit.
        if (effective_program.recast_window_ms is not None and event.event_type in {"skill_used", "second_cast"}
                and event.source.actor_id == effective_program.owner_actor_id and event.source.skill_slot == "e"
                and not any(rule["status"] == "REJECTED" for rule in matching_rules)):
            runtime.recast_sources[event.event_id] = event
        runtime.event_history.append(event)
        trace.append(_event_trace(
            event,
            "ACCEPTED",
            rules=matching_rules,
            scheduled_effect=scheduled_effect,
            expired_states=expired_states,
        ))

    evidence = _execution_counts(trace, runtime.effects, len(normalized_events))
    return {
        "schema_version": "generic_mechanic_trace/1.0",
        "executor_version": "generic-mechanic-interpreter/1.1",
        "execution_evidence": evidence,
        "program_version": effective_program.schema_version,
        "status": (
            "NOT_RUN"
            if not trace
            else "EXECUTABLE_WITH_GAPS"
            if effective_program.capability_gaps
            else "EXECUTED" if evidence["observable_operations"] or evidence["effects_emitted"] or evidence["resource_changes"] else "EXECUTED_NO_EFFECT"
        ),
        "simulation_scope": "DISCRETE_RULE_EVENTS_ONLY",
        "events": trace,
        "resources": {key: float(value) for key, value in sorted(runtime.actor_resources.get(program.owner_actor_id, {}).items())},
        "resources_by_actor": {actor: {key: float(value) for key, value in ledger.items()} for actor, ledger in runtime.actor_resources.items()},
        "states": deepcopy(runtime.actor_states.get(program.owner_actor_id, {})),
        "states_by_actor": deepcopy(runtime.actor_states),
        "computed_values_by_actor": deepcopy(runtime.computed_by_actor),
        "effects": deepcopy(runtime.effects),
        "damage_intents": [intent.model_dump(mode="json") for intent in runtime.damage_intents.values()],
        "spend_receipts": [
            receipt.model_dump(mode="json")
            for receipt in sorted(
                runtime.spend_receipts.values(),
                key=lambda item: (item.committed_at_ms, item.receipt_id),
            )
        ],
        "spend_attempts": [
            {
                "actor_id": key[0],
                "skill_execution_id": key[1],
                "skill_slot": key[2],
                "skill_mode_id": key[3],
                "receipt_ref": key[4],
                **deepcopy(outcome),
            }
            for key, outcome in sorted(
                runtime.spend_outcomes.items(),
                key=lambda item: (
                    item[0][0], item[0][1], item[0][2], item[0][3] or "", item[0][4]
                ),
            )
        ],
        "scheduled_effects": [
            {"schedule_id": key, **{name: value for name, value in schedule.items() if name != "definition"}}
            for key, schedule in sorted(runtime.schedules.items())
        ],
        "constellation_modifications": modifier_trace,
        "capability_gaps": [item.model_dump(mode="json") for item in effective_program.capability_gaps],
        "limits": {
            "external_events": MAX_EXTERNAL_EVENTS,
            "derived_events": MAX_DERIVED_EVENTS,
            "states": MAX_STATE_RECORDS,
            "scheduled_effects": MAX_SCHEDULED_EFFECTS,
            "derived_depth": MAX_DERIVED_DEPTH,
            "simulation_time_ms": MAX_SIMULATION_TIME_MS,
            "trace_records": MAX_TRACE_RECORDS,
        },
    }


def _same_execution(first: MechanicEventV1, second: MechanicEventV1) -> bool:
    """Legacy presses can identify an execution only by their action ID."""
    left, right = first.source, second.source
    if left.actor_id != right.actor_id or left.skill_slot != right.skill_slot:
        return False
    if left.skill_execution_id and right.skill_execution_id:
        return left.skill_execution_id == right.skill_execution_id
    return left.source_action_id == right.source_action_id


def _recast_rejection_reason(runtime: _Runtime, event: MechanicEventV1) -> str | None:
    """Validate an explicit press → recast → hit chain against accepted events only."""
    window = runtime.program.recast_window_ms
    if window is None:
        return "MECHANIC_RECAST_UNAVAILABLE"
    source = event.source
    parent = runtime.recast_sources.get(source.cause_event_id or "")
    is_cast = event.event_type == "second_cast"
    if (parent is None or parent.event_type != ("skill_used" if is_cast else "second_cast")
            or parent.source.actor_id != source.actor_id or parent.source.skill_slot != "e"
            or parent.source.skill_mode_id != source.skill_mode_id):
        return "MECHANIC_RECAST_SOURCE_MISMATCH"
    if any(
        prior.event_type == event.event_type and prior.source.cause_event_id == parent.event_id
        for prior in runtime.event_history
    ):
        return "MECHANIC_RECAST_ALREADY_RESOLVED"

    if is_cast:
        # The window limits the press. A projectile can land after the window.
        if not 0 < event.at_ms - parent.at_ms <= window:
            return "MECHANIC_RECAST_OUTSIDE_WINDOW"
        initial_execution = parent.source.skill_execution_id or parent.source.source_action_id
        if source.source_action_id == parent.source.source_action_id or source.skill_execution_id == initial_execution:
            return "MECHANIC_RECAST_EXECUTION_MISMATCH"
        # A replay of the first press with a fresh event ID cannot reopen the
        # window. A recast execution cannot be shared across two first presses.
        before_parent = True
        for prior in runtime.event_history:
            if prior is parent:
                before_parent = False
                continue
            if prior.source.actor_id != source.actor_id or prior.source.skill_slot != "e":
                continue
            if prior.event_type in {"skill_used", "second_cast", "direct_hit"} and _same_execution(prior, event):
                return "MECHANIC_RECAST_EXECUTION_MISMATCH"
            if before_parent and prior.event_type == "skill_used" and _same_execution(prior, parent):
                return "MECHANIC_RECAST_ALREADY_RESOLVED"
    elif (source.source_action_id != parent.source.source_action_id
          or source.skill_execution_id != parent.source.skill_execution_id
          or (parent.source.target_id is not None and parent.source.target_id != source.target_id)):
        return "MECHANIC_RECAST_HIT_MISMATCH"
    return None


def _apply_constellation_modifiers(
    program: MechanicProgramV1,
    active_level: int,
) -> tuple[MechanicProgramV1, list[dict[str, Any]]]:
    # Preserve explicit-field sets used by operator-specific validation.
    data = program.model_dump(mode="python", exclude_unset=True)
    for key, default in {
        "states": [],
        "parameter_level_scaling": {},
        "parameter_skill_slots": {},
        "resources": [],
        "numeric_target_bindings": [],
        "constellation_numeric_modifiers": [],
        "rules": [],
        "constellation_modifiers": [],
        "capability_gaps": [],
        "represented_feature_ids": [],
    }.items():
        data.setdefault(key, deepcopy(default))
    rules = {item["rule_id"]: item for item in data["rules"]}
    applied: list[dict[str, Any]] = []
    modifiers = sorted(
        (item for item in data["constellation_modifiers"] if int(item["constellation_id"][1:]) <= active_level),
        key=lambda item: (int(item["constellation_id"][1:]), item["modifier_id"]),
    )
    for modifier in modifiers:
        rule = rules[modifier["rule_id"]]
        before: Any
        after: Any
        operation = modifier["operation"]
        if operation in {"set_parameter", "add_parameter", "multiply_parameter"}:
            parameter_id = modifier["parameter_id"]
            old = Decimal(str(data["parameters"][parameter_id]))
            value = Decimal(str(modifier["value"]))
            old_curve = data["parameter_level_scaling"].get(parameter_id)
            before = {
                "base": str(old),
                "level_scaling": [str(item) for item in old_curve] if old_curve else None,
            }
            if operation == "set_parameter":
                updated = value
            elif operation == "add_parameter":
                updated = old + value
            else:
                updated = old * value
            data["parameters"][parameter_id] = updated
            curve = old_curve
            if curve:
                if operation == "set_parameter":
                    ratios = [item / old for item in curve] if old else [Decimal("1")] * 15
                    data["parameter_level_scaling"][parameter_id] = [updated * ratio for ratio in ratios]
                elif operation == "add_parameter":
                    data["parameter_level_scaling"][parameter_id] = [item + value for item in curve]
                else:
                    data["parameter_level_scaling"][parameter_id] = [item * value for item in curve]
            updated_curve = data["parameter_level_scaling"].get(parameter_id)
            after = {
                "base": str(updated),
                "level_scaling": [str(item) for item in updated_curve] if updated_curve else None,
            }
        elif operation == "set_trigger_limit":
            before, after = rule["max_triggers"], modifier["trigger_limit"]
            rule["max_triggers"] = after
        elif operation == "add_operation":
            operation_definition = modifier["operation_definition"]
            existing_ids = {item["operation_id"] for item in rule["operations"]}
            if operation_definition["operation_id"] in existing_ids:
                raise MechanicProgramExecutionError("MECHANIC_MODIFIER_OPERATION_CONFLICT")
            before = sorted(existing_ids)
            rule["operations"].append(deepcopy(operation_definition))
            after = sorted(item["operation_id"] for item in rule["operations"])
        else:
            conditions = rule.setdefault("conditions", [])
            condition_id = modifier["condition_id"]
            target = next((item for item in conditions if item["condition_id"] == condition_id), None)
            if operation == "replace_condition":
                if target is None:
                    raise MechanicProgramExecutionError("MECHANIC_MODIFIER_CONDITION_UNKNOWN")
                before, after = deepcopy(target["expression"]), modifier["condition"]
                target["expression"] = deepcopy(modifier["condition"])
            else:
                if target is not None:
                    raise MechanicProgramExecutionError("MECHANIC_MODIFIER_CONDITION_CONFLICT")
                before, after = None, modifier["condition"]
                conditions.append({"condition_id": condition_id, "expression": deepcopy(after)})
        applied.append({
            "modifier_id": modifier["modifier_id"],
            "constellation_id": modifier["constellation_id"],
            "rule_id": modifier["rule_id"],
            "operation": operation,
            "before": before,
            "after": after,
        })
        if operation in {"set_parameter", "add_parameter", "multiply_parameter"}:
            applied[-1]["parameter_id"] = modifier["parameter_id"]

    target_bindings = {
        item.target_id: item
        for item in program.numeric_target_bindings
    }
    for modifier in sorted(
        (
            item for item in program.constellation_numeric_modifiers
            if int(item.constellation_id[1:]) <= active_level
        ),
        key=lambda item: (int(item.constellation_id[1:]), item.modifier_id),
    ):
        binding = target_bindings.get(modifier.target_id)
        if binding is None:
            raise MechanicProgramExecutionError("MECHANIC_NUMERIC_TARGET_BINDING_UNKNOWN")
        operand = Decimal(str(data["parameters"][modifier.operand_parameter_id]))
        if binding.binding_kind == "resource_cap":
            resource = next(
                (item for item in data["resources"] if item["resource_id"] == binding.resource_id),
                None,
            )
            if resource is None or resource.get("cap") is None:
                raise MechanicProgramExecutionError("MECHANIC_RESOURCE_CAP_TARGET_UNAVAILABLE")
            before = Decimal(str(resource["cap"]))
            after = before + operand
            if after < 0:
                raise MechanicProgramExecutionError("MECHANIC_RESOURCE_CAP_OUT_OF_RANGE")
            resource["cap"] = float(after)
        else:
            parameter_id = binding.parameter_id or ""
            before = Decimal(str(data["parameters"][parameter_id]))
            after = before + operand
            data["parameters"][parameter_id] = after
            levels = data["parameter_level_scaling"].get(parameter_id)
            if levels:
                data["parameter_level_scaling"][parameter_id] = [
                    Decimal(str(value)) + operand for value in levels
                ]
        applied.append({
            "modifier_id": modifier.modifier_id,
            "constellation_id": modifier.constellation_id,
            "target_id": modifier.target_id,
            "operand_parameter_id": modifier.operand_parameter_id,
            "operation": modifier.operation,
            "before": str(before),
            "after": str(after),
        })
    data["constellation_modifiers"] = []
    data["constellation_numeric_modifiers"] = []
    return MechanicProgramV1.model_validate(data), applied


def _has_live_target_mark(runtime: _Runtime, state_id: str) -> bool:
    """Read current marks without selecting a target or mutating its state."""
    # Timers were expired before rule selection. Match each remaining mark
    # to its creation event in reverse order so a later invalidation wins,
    # even when both events share a timestamp. Reapplication starts anew.
    candidates = {}
    for target_id, states in runtime.actor_states.items():
        mark = states.get(state_id)
        if target_id == runtime.program.owner_actor_id or not isinstance(mark, dict):
            continue
        source = mark.get("source")
        if (mark.get("target_id") == target_id and isinstance(source, dict)
                and source.get("actor_id") == runtime.program.owner_actor_id):
            candidates[target_id] = source.get("event_id")
    for prior in reversed(runtime.event_history):
        if not candidates:
            return False
        target_id = prior.source.target_id
        if prior.event_type == "target_invalidated":
            candidates.pop(target_id, None)
        elif candidates.get(target_id) == prior.event_id:
            return True
    return False


def _evaluate_condition(
    condition: MechanicConditionV1,
    runtime: _Runtime,
    event: MechanicEventV1,
    state_specs: Mapping[str, MechanicStateSpecV1],
    active_level: int,
) -> bool:
    op = condition.operator
    if op == "all":
        return all(_evaluate_condition(item, runtime, event, state_specs, active_level) for item in condition.conditions)
    if op == "any":
        return any(_evaluate_condition(item, runtime, event, state_specs, active_level) for item in condition.conditions)
    if op == "not":
        return not _evaluate_condition(condition.conditions[0], runtime, event, state_specs, active_level)
    if op == "event_type":
        return event.event_type == condition.expected_event_type
    if op == "event_parameter_match":
        raw_value = event.parameters.get(condition.parameter_key or "")
        if not isinstance(raw_value, str):
            return False
        if condition.comparison == "eq":
            return raw_value == condition.expected_value
        if condition.comparison == "ne":
            return raw_value != condition.expected_value
        return False
    if op in {"resource_compare", "state_count_compare", "sequence_length_compare", "time_since_event", "event_parameter_compare", "computed_value_compare"}:
        if op == "resource_compare":
            actual = runtime.actor_resources.get(_actor_for_scope(condition.actor_scope or "source", event, runtime.program.owner_actor_id) or "", {}).get(condition.resource_id or "", Decimal("0"))
        elif op == "state_count_compare":
            value = _state_store(runtime, event, state_specs.get(condition.state_id or ""), condition.actor_scope).get(condition.state_id or "")
            actual = _state_count(value)
        elif op == "sequence_length_compare":
            value = _state_store(runtime, event, state_specs.get(condition.state_id or ""), condition.actor_scope).get(condition.state_id or "")
            actual = Decimal(len(value.get("items", []))) if isinstance(value, dict) else Decimal("0")
        elif op == "computed_value_compare":
            computed = runtime.computed_values.get(condition.computed_value_key or "")
            raw = computed.get("value") if isinstance(computed, dict) else computed
            if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
                return False
            actual = Decimal(str(raw))
        elif op == "event_parameter_compare":
            raw_value = event.parameters.get(condition.parameter_key or "")
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                return False
            actual = Decimal(str(raw_value))
        else:
            matches = [item for item in runtime.event_history if item.event_type == condition.reference_event_type]
            actual = Decimal(event.at_ms - matches[-1].at_ms) if matches else Decimal("Infinity")
            if matches and condition.parameter_id:
                actual = Decimal(event.at_ms - matches[-1].at_ms)
            if matches and condition.literal_value is not None:
                actual = Decimal(event.at_ms - matches[-1].at_ms)
        expected = (
            _parameter_value(runtime.program, condition.parameter_id, event)
            if condition.parameter_id
            else Decimal(str(condition.literal_value))
        )
        if op == "time_since_event" and condition.parameter_id:
            unit = runtime.program.parameter_units[condition.parameter_id]
            if unit == "seconds":
                expected *= 1000
        return _compare(actual, condition.comparison or "eq", expected)
    if op == "state_exists":
        spec = state_specs.get(condition.state_id or "")
        if (condition.actor_scope == "any" and event.event_type == "skill_used" and event.source.skill_slot == "q"
                and spec is not None and spec.owner_scope == "target"
                and spec.state_type == "target_mark" and spec.lifecycle == "timed"):
            return _has_live_target_mark(runtime, spec.state_id)
        return condition.state_id in _state_store(runtime, event, spec, condition.actor_scope)
    if op == "identity_match":
        actor = _actor_for_scope(condition.actor_scope or "source", event, runtime.program.owner_actor_id)
        return runtime.actor_identities.get(actor or "", {}).get(condition.identity_key or "") == condition.expected_value
    if op == "skill_slot":
        return _event_scope_matches(condition.actor_scope or "source", event, runtime.program.owner_actor_id) and event.source.skill_slot == condition.expected_skill_slot
    if op == "skill_mode":
        return (
            _event_scope_matches(condition.actor_scope or "source", event, runtime.program.owner_actor_id)
            and event.source.skill_mode_id == condition.expected_mode_id
        )
    if op == "skill_category":
        return (
            _event_scope_matches(condition.actor_scope or "source", event, runtime.program.owner_actor_id)
            and event.parameters.get("skill_category") == condition.expected_skill_category
        )
    if op == "computed_value_match":
        return runtime.computed_values.get(condition.computed_value_key or "") == condition.expected_value
    if op == "target_match":
        return (condition.actor_scope == "target" or _event_scope_matches(condition.actor_scope or "source", event, runtime.program.owner_actor_id)) and event.source.target_id == condition.expected_target_id
    if op == "event_order":
        ordered = [*runtime.event_history, event]
        earlier = [item for item in ordered if item.event_type == condition.earlier_event_type]
        later = [item for item in ordered if item.event_type == condition.later_event_type]
        if not earlier or not later or earlier[-1].at_ms > later[-1].at_ms:
            return False
        if condition.maximum_gap_parameter_id:
            gap = _parameter_value(runtime.program, condition.maximum_gap_parameter_id, event)
            if runtime.program.parameter_units[condition.maximum_gap_parameter_id] == "seconds":
                gap *= 1000
            return later[-1].at_ms - earlier[-1].at_ms <= gap
        return True
    if op == "source_actor_match":
        actual = _actor_for_scope(condition.actor_scope or "source", event, runtime.program.owner_actor_id)
        expected = (
            runtime.program.owner_actor_id
            if condition.expected_actor_id == "owner"
            else condition.expected_actor_id
        )
        return actual == expected
    if op == "qualification_available":
        state = _state_store(runtime, event, state_specs.get(condition.state_id or ""), condition.actor_scope).get(condition.state_id or "")
        return isinstance(state, dict) and state.get("available") is True
    if op == "reaction_evidence":
        return (
            event.event_type == "reaction"
            and event.evidence_status == "validated"
            and event.parameters.get("reaction_rule_id") == condition.reaction_rule_id
            and event.parameters.get("reaction_rule_version") == condition.reaction_rule_version
            and event.source.cause_damage_id is not None
        )
    if op == "constellation_level_at_least":
        actor_id = _actor_for_scope(condition.actor_scope or "owner", event, runtime.program.owner_actor_id)
        level = runtime.constellation_levels.get(actor_id or "", active_level if actor_id == runtime.program.owner_actor_id else 0)
        return level >= (condition.minimum_level or 1)
    if op == "cooldown_ready":
        actor_id = _actor_for_scope(condition.actor_scope or "owner", event, runtime.program.owner_actor_id)
        return event.at_ms >= runtime.cooldown_ready_at.get((actor_id or runtime.program.owner_actor_id, condition.expected_skill_slot or "e"), 0)
    return False


def _damage_action_scopes(rules: list[MechanicRuleV1]):
    scopes = {}
    fixed = {}
    for rule in rules:
        for operation in rule.operations:
            if (damage := operation.dynamic_damage) is not None:
                scopes[damage.damage_action_id] = (rule.event_type, damage.skill_slot, damage.skill_mode_id)
                continue
            effect = operation.effect
            if not (
                operation.operation == "emit_effect" and effect is not None
                and effect.effect_type == "damage" and effect.unit in {"percent_atk", "flat"}
                and rule.actor_scope == "owner"
                and rule.event_type in {"skill_used", "direct_hit", "support_switch", "second_hit"}
            ):
                continue
            expressions = [condition.expression for condition in rule.conditions]
            slots = [condition for condition in expressions if condition.operator == "skill_slot"]
            modes = [condition for condition in expressions if condition.operator == "skill_mode"]
            if len(slots) != 1 or len(modes) > 1 or any(
                condition.actor_scope != "owner" for condition in slots + modes
            ):
                continue
            scope = (rule.event_type, slots[0].expected_skill_slot, modes[0].expected_mode_id if modes else None)
            fixed.setdefault(effect.effect_id, []).append((scope, (rule.rule_id, operation.operation_id)))
    # Historical record-only effects can have shared IDs. They are only
    # selectable when one authored operation owns the ID for this program.
    fixed_actions = {}
    for action_id, definitions in fixed.items():
        if len(definitions) == 1 and action_id not in scopes:
            scope, origin = definitions[0]
            scopes[action_id] = scope
            fixed_actions[origin] = action_id
    return scopes, fixed_actions


def _select_damage_action(event, owner_actor_id, damage_actions, fixed_damage_ids) -> str | None:
    """Admit an exact action, or the sole bound action for a historical event."""
    if event.source.actor_id != owner_actor_id:
        return None
    scope = (event.event_type, event.source.skill_slot, event.source.skill_mode_id)
    candidates = [action_id for action_id, bound_scope in damage_actions.items() if bound_scope == scope]
    requested = event.damage_application.damage_action_id if event.damage_application else None
    if requested is not None:
        if requested not in damage_actions:
            raise _OperationFailure("MECHANIC_DAMAGE_ACTION_UNKNOWN", requested)
        if requested not in candidates:
            raise _OperationFailure("MECHANIC_DAMAGE_ACTION_SCOPE_MISMATCH", requested)
        return requested
    if len(candidates) > 1:
        if all(action_id in fixed_damage_ids for action_id in candidates):
            # Legacy fixed effects may still preview; they cannot yield an
            # intent from an application that selected no individual action.
            return None
        raise _OperationFailure("MECHANIC_DAMAGE_ACTION_AMBIGUOUS", event.event_id)
    return candidates[0] if candidates else None


def _damage_numeric_source(
    runtime: _Runtime, parameter_id: str, event: MechanicEventV1, *, target_id: str | None = None,
) -> DamageNumericSourceV1:
    if target_id is None:
        bindings = [
            binding.target_id for binding in runtime.program.numeric_target_bindings
            if binding.parameter_id == parameter_id
        ]
        target_id = bindings[0] if len(bindings) == 1 else None
    value = _parameter_value(runtime.program, parameter_id, event)
    if value < 0:
        raise _OperationFailure("MECHANIC_DYNAMIC_DAMAGE_AMOUNT_INVALID", parameter_id)
    return DamageNumericSourceV1(
        target_id=target_id,
        source_path=f"mechanic_program.parameters.{parameter_id}",
        unit=runtime.program.parameter_units[parameter_id],
        original_value=runtime.original_program.parameters[parameter_id],
        effective_value=value,
        modifier_ids=tuple(
            item["modifier_id"] for item in runtime.constellation_modifications
            if item.get("parameter_id") == parameter_id
            or (target_id is not None and item.get("target_id") == target_id)
        ),
    )


def _record_damage_intent(runtime: _Runtime, intent: DamageIntentV1, operation_id: str) -> bool:
    prior = runtime.damage_intents.get(intent.application_key)
    if prior is None:
        runtime.damage_intents[intent.application_key] = intent
        return True
    if not intent.matches_replay(prior):
        raise _OperationFailure("MECHANIC_DAMAGE_APPLICATION_CONFLICT", operation_id)
    return False


def _execute_operation(
    operation: MechanicOperationV1,
    runtime: _Runtime,
    event: MechanicEventV1,
    state_specs: Mapping[str, MechanicStateSpecV1],
    resources_by_id: Mapping[str, Any],
    pending: list[tuple[int, int, str, MechanicEventV1]],
    *,
    damage_action_id: str | None,
    fixed_damage_action_id: str | None,
) -> dict[str, Any]:
    operation_id = operation.operation_id
    state_id = operation.state_id or ""
    state_spec = state_specs.get(state_id)
    state_store = _state_store(runtime, event, state_spec)
    if operation.operation in {"state_create", "state_replace", "state_refresh", "state_increment", "state_decrement", "sequence_append", "sequence_read", "sequence_consume", "records_append", "records_read", "records_consume", "state_clear", "target_bind", "target_transfer", "qualification_consume", "window_adjust"} and state_spec is None:
        raise _OperationFailure("MECHANIC_UNKNOWN_STATE", operation_id)
    if operation.operation in {"resource_delta", "resource_spend_receipt"} and operation.resource_id not in resources_by_id:
        raise _OperationFailure("MECHANIC_UNKNOWN_RESOURCE", operation_id)

    if operation.operation == "resource_spend_receipt":
        resource_id = operation.resource_id or ""
        resource_spec = resources_by_id.get(resource_id)
        if resource_spec is None or resource_spec.quantity_kind != "discrete_stack":
            raise _OperationFailure("MECHANIC_STACK_RESOURCE_REQUIRED", operation_id)
        source_action_id = event.source.source_action_id
        skill_execution_id = event.source.skill_execution_id
        actor_id = event.source.actor_id or runtime.program.owner_actor_id
        skill_slot = event.source.skill_slot
        if not source_action_id or not skill_execution_id or skill_slot is None:
            raise _OperationFailure("MECHANIC_SPEND_EXECUTION_IDENTITY_REQUIRED", operation_id)
        if any(
            prior_actor == actor_id
            and prior_execution == skill_execution_id
            and (prior_slot != skill_slot or prior_mode != event.source.skill_mode_id)
            for prior_actor, prior_execution, prior_slot, prior_mode, _prior_receipt in runtime.spend_outcomes
        ):
            raise _OperationFailure("MECHANIC_SKILL_EXECUTION_IDENTITY_CONFLICT", operation_id)
        receipt_key = (
            actor_id,
            skill_execution_id,
            skill_slot,
            event.source.skill_mode_id,
            operation.receipt_ref or "",
        )
        existing_receipt = runtime.spend_receipts.get(receipt_key)
        existing_outcome = runtime.spend_outcomes.get(receipt_key)
        if existing_outcome is not None and (
            existing_outcome.get("spend_action_id") != operation.operation_id
            or existing_outcome.get("resource_id") != resource_id
        ):
            raise _OperationFailure("MECHANIC_SPEND_RECEIPT_IDEMPOTENCY_CONFLICT", operation_id)
        if existing_receipt is not None:
            if (
                existing_receipt.spend_action_id != operation.operation_id
                or existing_receipt.resource_id != resource_id
                or existing_receipt.source_action_id != source_action_id
            ):
                raise _OperationFailure("MECHANIC_SPEND_RECEIPT_IDEMPOTENCY_CONFLICT", operation_id)
            return {
                "operation_id": operation_id,
                "status": "IDEMPOTENT_REPLAY",
                "receipt_id": existing_receipt.receipt_id,
                "actual_spent": str(existing_receipt.actual_spent),
            }
        if existing_outcome is not None:
            raise _OperationFailure(
                existing_outcome.get("reason_code") or "MECHANIC_SPEND_ATTEMPT_ALREADY_REJECTED",
                operation_id,
                spend_attempt_key=receipt_key,
            )

        available_before = runtime.resources.get(resource_id, Decimal("0"))
        minimum_spent = (
            _parameter_value(runtime.program, operation.minimum_spent_parameter_id, event)
            if operation.minimum_spent_parameter_id else Decimal("0")
        )
        requested_amount = (
            _parameter_value(runtime.program, operation.amount_parameter_id, event)
            if operation.spend_policy == "FIXED" else available_before
        )
        if any(value < 0 or value != value.to_integral_value() for value in (
            available_before, minimum_spent, requested_amount
        )):
            raise _OperationFailure("MECHANIC_STACK_RESOURCE_AMOUNT_INVALID", operation_id, spend_attempt_key=receipt_key)
        if available_before < minimum_spent or requested_amount < minimum_spent:
            raise _OperationFailure("MECHANIC_RESOURCE_MINIMUM_NOT_MET", operation_id, spend_attempt_key=receipt_key)
        if requested_amount > available_before:
            raise _OperationFailure("MECHANIC_RESOURCE_INSUFFICIENT", operation_id, spend_attempt_key=receipt_key)

        # WHY: the receipt records the directly selected spend quantity inside
        # the same rule transaction as the ledger update; consumers never infer
        # it later from a possibly changed Resource balance.
        actual_spent = requested_amount
        try:
            _change_resource(runtime, resource_id, -actual_spent, resources_by_id, operation_id)
        except _OperationFailure as error:
            raise _OperationFailure(
                error.reason_code,
                operation_id,
                spend_attempt_key=receipt_key,
            ) from error
        balance_after = runtime.resources.get(resource_id, Decimal("0"))
        receipt_digest = hashlib.sha256(json.dumps(
            [
                actor_id,
                skill_execution_id,
                skill_slot,
                event.source.skill_mode_id,
                operation.operation_id,
                operation.receipt_ref,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        receipt = MechanicSpendReceiptV1(
            receipt_id=f"spend_receipt_v1:{receipt_digest}",
            skill_execution_id=skill_execution_id,
            source_action_id=source_action_id,
            actor_id=actor_id,
            skill_slot=skill_slot,
            skill_mode_id=event.source.skill_mode_id,
            spend_action_id=operation.operation_id,
            receipt_ref=operation.receipt_ref or "",
            resource_id=resource_id,
            available_before=available_before,
            actual_spent=actual_spent,
            balance_after=balance_after,
            event_id=event.event_id,
            committed_at_ms=event.at_ms,
        )
        runtime.spend_receipts[receipt_key] = receipt
        runtime.spend_outcomes[receipt_key] = {
            "spend_action_id": operation.operation_id,
            "resource_id": resource_id,
            "status": "COMMITTED",
            "receipt_id": receipt.receipt_id,
            "reason_code": None,
        }
        return {
            "operation_id": operation_id,
            "status": "APPLIED",
            "receipt": receipt.model_dump(mode="json"),
        }

    if operation.operation == "emit_dynamic_damage":
        binding = operation.dynamic_damage
        if binding is None:
            raise _OperationFailure("MECHANIC_DYNAMIC_DAMAGE_BINDING_MISSING", operation_id)
        if binding.damage_action_id != damage_action_id:
            return {"operation_id": operation_id, "status": "NOT_SELECTED"}
        skill_execution_id = event.source.skill_execution_id
        actor_id = event.source.actor_id or runtime.program.owner_actor_id
        receipt_key = (
            actor_id,
            skill_execution_id or "",
            event.source.skill_slot or "",
            event.source.skill_mode_id,
            binding.receipt_ref,
        )
        receipt = runtime.spend_receipts.get(receipt_key)
        if receipt is None:
            raise _OperationFailure("MECHANIC_SPEND_RECEIPT_UNAVAILABLE", operation_id)
        if (
            receipt.commit_status != "COMMITTED"
            or receipt.resource_id != binding.resource_id
            or receipt.actor_id != actor_id
            or receipt.skill_slot != binding.skill_slot
            or receipt.skill_mode_id != binding.skill_mode_id
            or receipt.skill_execution_id != skill_execution_id
            or receipt.source_action_id != event.source.source_action_id
        ):
            raise _OperationFailure("MECHANIC_SPEND_RECEIPT_SCOPE_MISMATCH", operation_id)
        application = event.damage_application
        if application and application.expected_receipt_id not in (None, receipt.receipt_id):
            raise _OperationFailure("MECHANIC_SPEND_RECEIPT_ID_MISMATCH", operation_id)
        # R's on-use payoff belongs to the committed execution, even when a
        # second skill_used notification has a new event ID. Hit-based effects
        # remain per event so separate applications can reuse the receipt.
        on_use = binding.skill_slot == "r" and event.event_type == "skill_used"
        dedupe_key = (binding.effect_id, receipt.receipt_id if on_use else event.event_id)
        if on_use and dedupe_key in runtime.used_effects:
            return {"operation_id": operation_id, "status": "IDEMPOTENT_REPLAY", "receipt_id": receipt.receipt_id}
        coefficient = _damage_numeric_source(runtime, binding.coefficient_parameter_id, event)
        base = (
            _damage_numeric_source(runtime, binding.base_parameter_id, event, target_id=binding.base_target_id)
            if binding.base_parameter_id else None
        )
        target_id = _effect_target(binding.target, runtime.program.owner_actor_id, event)
        scaling = DamageSpendScalingV1(
            resource_id=receipt.resource_id,
            receipt_id=receipt.receipt_id,
            spend_event_id=receipt.event_id,
            actual_spent=int(receipt.actual_spent),
            coefficient=coefficient,
        )
        if isinstance(target_id, str) and target_id and binding.target not in {"team", "all_enemies"}:
            intent = make_damage_intent(
                event,
                owner_actor_id=runtime.program.owner_actor_id,
                damage_action_id=binding.damage_action_id, target_id=target_id,
                base=base, scaling=scaling, unit="percent_atk",
            )
            provenance = {"damage_intent_id": intent.intent_id}
            if not _record_damage_intent(runtime, intent, operation_id):
                return {"operation_id": operation_id, "status": "IDEMPOTENT_REPLAY", **provenance}
            amount = intent.multiplier
        else:
            # Preserve A–C previews for symbolic recipients. D1 requires an
            # actual recipient ID and must not invent one or expand a group.
            provenance = {"damage_intent_rejection": "MECHANIC_DAMAGE_TARGET_UNBOUND"}
            amount = compute_intent_multiplier(base, scaling)
        if len(runtime.effects) >= MAX_TRACE_RECORDS:
            raise _OperationFailure("MECHANIC_EFFECT_TRACE_LIMIT", operation_id)
        if dedupe_key in runtime.used_effects:
            raise _OperationFailure("MECHANIC_DYNAMIC_DAMAGE_DUPLICATE", operation_id)
        runtime.used_effects.add(dedupe_key)
        effect = {
            "effect_id": binding.effect_id,
            "effect_type": "damage",
            "target": target_id,
            "amount": str(amount),
            "unit": "percent_atk",
            "settlement_status": "COMPUTED_NOT_SETTLED",
            **provenance,
            "source": _source_record(event),
            "dynamic_resource_scaling": {
                "operator": "PER_RESOURCE_SPENT",
                "damage_action_id": binding.damage_action_id,
                "receipt_id": receipt.receipt_id,
                "actual_spent": str(receipt.actual_spent),
                "base": str(base.effective_value) if base is not None else "0",
                "coefficient": str(coefficient.effective_value),
                "settlement_status": "COMPUTED_NOT_SETTLED",
            },
        }
        runtime.effects.append(effect)
        return {
            "operation_id": operation_id,
            "status": "COMPUTED_NOT_SETTLED",
            "receipt_id": receipt.receipt_id,
            **provenance,
            "amount": str(amount),
            "unit": "percent_atk",
        }

    if operation.operation in {"resource_read", "state_read"}:
        value = runtime.resources.get(operation.resource_id) if operation.operation == "resource_read" else deepcopy(state_store.get(state_id))
        if value is None:
            raise _OperationFailure("MECHANIC_SNAPSHOT_SOURCE_MISSING", operation_id)
        if sum(len(values) for values in runtime.computed_by_actor.values()) >= 128 or (len(runtime.computed_values) >= 32 and operation.output_key not in runtime.computed_values):
            raise _OperationFailure("MECHANIC_COMPUTED_VALUE_LIMIT", operation_id)
        if operation.output_key in runtime.computed_values:
            raise _OperationFailure("MECHANIC_SNAPSHOT_ALREADY_EXISTS", operation_id)
        runtime.computed_values[operation.output_key] = {"value": deepcopy(value), "source": _source_record(event), "consumed": False, "value_kind": "resource" if operation.operation == "resource_read" else "state", "state_type": state_spec.state_type if state_spec else None}
        return {"operation_id": operation_id, "status": "APPLIED", "snapshot_key": operation.output_key}
    if operation.operation in {"resource_set", "state_set"}:
        snapshot = runtime.computed_values.get(operation.computed_value_key)
        if not isinstance(snapshot, dict) or snapshot.get("consumed") is not False:
            raise _OperationFailure("MECHANIC_SNAPSHOT_UNAVAILABLE", operation_id)
        value = deepcopy(snapshot["value"])
        if operation.operation == "resource_set":
            if snapshot.get("value_kind") != "resource" or isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
                raise _OperationFailure("MECHANIC_SNAPSHOT_TYPE_INVALID", operation_id)
            _change_resource(runtime, operation.resource_id, Decimal(str(value)) - runtime.resources.get(operation.resource_id, Decimal("0")), resources_by_id, operation_id)
        else:
            if state_spec is None or snapshot.get("value_kind") != "state" or snapshot.get("state_type") != state_spec.state_type or state_spec.state_type == "qualification" or not isinstance(value, dict):
                raise _OperationFailure("MECHANIC_SNAPSHOT_TYPE_INVALID", operation_id)
            if value.get("owner_id") not in {None, runtime.current_actor_id}:
                raise _OperationFailure("MECHANIC_SNAPSHOT_OWNER_MISMATCH", operation_id)
            if value.get("consumed") or (value.get("available") is False):
                raise _OperationFailure("MECHANIC_SNAPSHOT_CONSUMED", operation_id)
            deadline = value.get("expires_at_ms")
            if deadline is not None and deadline <= event.at_ms:
                raise _OperationFailure("MECHANIC_SNAPSHOT_EXPIRED", operation_id)
            state_store[state_id] = value
            _check_all_state_limits(runtime)
        snapshot["consumed"] = True
        return {"operation_id": operation_id, "status": "APPLIED", "restored": operation.computed_value_key}
    if operation.operation == "qualification_transfer":
        current = state_store.get(state_id)
        if state_spec is None or state_spec.state_type != "qualification" or not isinstance(current, dict) or current.get("available") is not True:
            raise _OperationFailure("MECHANIC_QUALIFICATION_UNAVAILABLE", operation_id)
        recipient = event.parameters.get("next_actor_id") if operation.recipient_field == "next_actor_id" else _event_field_value(event, operation.recipient_field)
        original_owner = current.get("owner_id", runtime.current_actor_id)
        if recipient not in runtime.team_actor_ids or recipient == original_owner:
            raise _OperationFailure("MECHANIC_TRANSFER_RECIPIENT_INVALID", operation_id)
        destination = runtime.actor_states.setdefault(recipient, {})
        if state_id in destination:
            raise _OperationFailure("MECHANIC_TRANSFER_DESTINATION_OCCUPIED", operation_id)
        transferred = deepcopy(current)
        transferred.update({"owner_id": recipient, "transferred_at_ms": event.at_ms, "transfer_source": _source_record(event)})
        destination[state_id] = transferred
        state_store.pop(state_id)
        return {"operation_id": operation_id, "status": "APPLIED", "from_actor_id": original_owner, "to_actor_id": recipient, "state_id": state_id}
    if operation.operation == "resource_delta":
        amount = _parameter_value(runtime.program, operation.amount_parameter_id or "", event)
        signed = amount if operation.direction == "gain" else -amount
        _change_resource(runtime, operation.resource_id or "", signed, resources_by_id, operation_id)
        return {"operation_id": operation_id, "status": "APPLIED", "resource": operation.resource_id, "delta": float(signed)}
    if operation.operation == "state_create":
        if state_id in state_store:
            raise _OperationFailure("MECHANIC_STATE_ALREADY_EXISTS", operation_id)
        value = _event_field_value(event, operation.source_field or "event_id")
        state_store[state_id] = _new_state_value(state_spec, value, event, runtime.program)
        _check_all_state_limits(runtime)
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "lifecycle": "created"}
    if operation.operation == "state_replace":
        if state_id not in state_store:
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", operation_id)
        value = _event_field_value(event, operation.source_field or "event_id")
        state_store[state_id] = _new_state_value(state_spec, value, event, runtime.program)
        _check_all_state_limits(runtime)
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "lifecycle": "replaced"}
    if operation.operation == "state_refresh":
        current = state_store.get(state_id)
        if current is None:
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", operation_id)
        if not isinstance(current, dict):
            raise _OperationFailure("MECHANIC_STATE_SHAPE_INVALID", operation_id)
        current["expires_at_ms"] = _expiry_time(state_spec, event.at_ms, runtime.program)
        current["last_refreshed_at_ms"] = event.at_ms
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "lifecycle": "refreshed"}
    if operation.operation == "state_increment":
        if state_spec.state_type != "counter":
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        current = state_store.setdefault(state_id, _new_state_value(state_spec, 0, event, runtime.program))
        if not isinstance(current, dict) or isinstance(current.get("value"), bool) or not isinstance(current.get("value"), (int, float)):
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        amount = _parameter_value(runtime.program, operation.amount_parameter_id or "", event)
        updated = Decimal(str(current["value"])) + amount
        cap = _parameter_value(runtime.program, state_spec.capacity_parameter_id, event) if state_spec.capacity_parameter_id else None
        if cap is not None and updated > cap:
            raise _OperationFailure("MECHANIC_STATE_CAPACITY_EXCEEDED", operation_id)
        current["value"] = float(updated)
        current["updated_at_ms"] = event.at_ms
        current["source"] = _source_record(event)
        _check_all_state_limits(runtime)
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "value": float(updated)}
    if operation.operation == "state_decrement":
        if state_spec.state_type != "counter":
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        current = state_store.get(state_id)
        if not isinstance(current, dict) or isinstance(current.get("value"), bool) or not isinstance(current.get("value"), (int, float)):
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", operation_id)
        amount = _parameter_value(runtime.program, operation.amount_parameter_id or "", event)
        updated = Decimal(str(current["value"])) - amount
        if updated < 0:
            raise _OperationFailure("MECHANIC_STATE_UNDERFLOW", operation_id)
        current["value"] = float(updated)
        current["updated_at_ms"] = event.at_ms
        current["source"] = _source_record(event)
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "value": float(updated)}
    if operation.operation in {"sequence_append", "records_append"}:
        if state_spec.state_type not in {"ordered_sequence", "bounded_records"}:
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        current = state_store.setdefault(state_id, {"items": [], "source": _source_record(event)})
        if not isinstance(current, dict) or not isinstance(current.get("items"), list):
            raise _OperationFailure("MECHANIC_STATE_SHAPE_INVALID", operation_id)
        items = current["items"]
        capacity = int(_parameter_value(runtime.program, state_spec.capacity_parameter_id or "", event))
        if len(items) >= capacity:
            if state_spec.overflow_policy == "drop_oldest" and items:
                items.pop(0)
            else:
                raise _OperationFailure("MECHANIC_STATE_CAPACITY_EXCEEDED", operation_id)
        item = {"value": _event_field_value(event, operation.source_field or "event_id"), "at_ms": event.at_ms, "source": _source_record(event)}
        items.append(item)
        current["updated_at_ms"] = event.at_ms
        current["source"] = _source_record(event)
        _check_all_state_limits(runtime)
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "length": len(items)}
    if operation.operation in {"sequence_consume", "records_consume"}:
        expected_type = "ordered_sequence" if operation.operation == "sequence_consume" else "bounded_records"
        if state_spec.state_type != expected_type:
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        current = state_store.get(state_id)
        if not isinstance(current, dict) or not isinstance(current.get("items"), list):
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", operation_id)
        amount = len(current["items"]) if operation.amount_parameter_id is None else int(_parameter_value(runtime.program, operation.amount_parameter_id, event))
        if amount < 0:
            raise _OperationFailure("MECHANIC_CONSUME_AMOUNT_INVALID", operation_id)
        consumed = current["items"][:amount]
        current["items"] = current["items"][amount:]
        current["updated_at_ms"] = event.at_ms
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "consumed": deepcopy(consumed)}
    if operation.operation in {"sequence_read", "records_read"}:
        expected_type = "ordered_sequence" if operation.operation == "sequence_read" else "bounded_records"
        if state_spec.state_type != expected_type:
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        current = state_store.get(state_id)
        if not isinstance(current, dict) or not isinstance(current.get("items"), list):
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", operation_id)
        index = int(_parameter_value(runtime.program, operation.amount_parameter_id or "", event))
        if index < 0 or index >= len(current["items"]):
            raise _OperationFailure("MECHANIC_SEQUENCE_INDEX_OUT_OF_RANGE", operation_id)
        item = deepcopy(current["items"][index])
        if sum(len(values) for values in runtime.computed_by_actor.values()) >= 128 or (len(runtime.computed_values) >= 32 and operation.output_key not in runtime.computed_values):
            raise _OperationFailure("MECHANIC_COMPUTED_VALUE_LIMIT", operation_id)
        runtime.computed_values[operation.output_key or ""] = item.get("value")
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "index": index, "item": item}
    if operation.operation == "state_clear":
        existed = state_store.pop(state_id, None) is not None
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "cleared": existed}
    if operation.operation == "target_bind":
        if state_spec.state_type != "target_mark":
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", operation_id)
        target_id = _event_field_value(event, operation.source_field or "target_id")
        if not isinstance(target_id, str) or not target_id:
            raise _OperationFailure("MECHANIC_TARGET_BINDING_MISSING", operation_id)
        state_store[state_id] = {"target_id": target_id, "bound_at_ms": event.at_ms, "source": _source_record(event), "expires_at_ms": _expiry_time(state_spec, event.at_ms, runtime.program)}
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "target_id": target_id}
    if operation.operation == "target_transfer":
        current = state_store.get(state_id)
        if state_spec.state_type != "target_mark" or not isinstance(current, dict):
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", operation_id)
        target_id = _event_field_value(event, operation.source_field or "replacement_target_id")
        if not isinstance(target_id, str) or not target_id:
            raise _OperationFailure("MECHANIC_TARGET_TRANSFER_MISSING", operation_id)
        old_target = current.get("target_id")
        current.update({"target_id": target_id, "transferred_from": old_target, "transferred_at_ms": event.at_ms, "transfer_source": _source_record(event)})
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "from_target_id": old_target, "to_target_id": target_id}
    if operation.operation == "qualification_consume":
        current = state_store.get(state_id)
        if state_spec.state_type != "qualification" or not isinstance(current, dict) or current.get("available") is not True:
            raise _OperationFailure("MECHANIC_QUALIFICATION_UNAVAILABLE", operation_id)
        current["available"] = False
        current["consumed"] = True
        current["consumed_at_ms"] = event.at_ms
        current["consumed_by_event_id"] = event.event_id
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "consumed": True}
    if operation.operation == "emit_effect":
        effect = operation.effect
        provenance = {}
        if fixed_damage_action_id is not None and effect is not None:
            if damage_action_id not in (None, fixed_damage_action_id):
                return {"operation_id": operation_id, "status": "NOT_SELECTED"}
            target = _effect_target(effect.target, runtime.program.owner_actor_id, event)
            if (
                damage_action_id == fixed_damage_action_id and event.source.skill_execution_id
                and isinstance(target, str) and target and effect.target not in {"team", "all_enemies"}
            ):
                if event.damage_application and event.damage_application.expected_receipt_id is not None:
                    raise _OperationFailure("MECHANIC_SPEND_RECEIPT_ID_MISMATCH", operation_id)
                intent = make_damage_intent(
                    event,
                    owner_actor_id=runtime.program.owner_actor_id,
                    damage_action_id=fixed_damage_action_id,
                    target_id=target,
                    base=_damage_numeric_source(runtime, effect.amount_parameter_id, event),
                    scaling=None,
                    unit=effect.unit,
                )
                provenance = {"damage_intent_id": intent.intent_id}
                if not _record_damage_intent(runtime, intent, operation_id):
                    return {"operation_id": operation_id, "status": "IDEMPOTENT_REPLAY", **provenance}
            else:
                provenance = {"damage_intent_rejection": "MECHANIC_DAMAGE_ACTION_UNBOUND"}
            provenance["settlement_status"] = "COMPUTED_NOT_SETTLED"
        record = _apply_effect(operation.effect, runtime, event, resources_by_id, state_specs, pending)
        record.update(provenance)
        return {"operation_id": operation_id, "status": "APPLIED", "effect": record}
    if operation.operation == "schedule_effect":
        _create_schedule(operation.schedule, runtime, event, pending)
        return {"operation_id": operation_id, "status": "APPLIED", "schedule_id": operation.schedule.schedule_id}
    if operation.operation == "cancel_schedule":
        removed = runtime.schedules.pop(operation.schedule_id or "", None) is not None
        return {"operation_id": operation_id, "status": "APPLIED", "schedule_id": operation.schedule_id, "cancelled": removed}
    if operation.operation in {"cooldown_start", "cooldown_adjust"}:
        slot = operation.skill_slot or "e"
        actor_id = event.source.actor_id or runtime.program.owner_actor_id
        parameter_id = operation.amount_parameter_id or ""
        amount = _duration_ms(
            _parameter_value(runtime.program, parameter_id, event),
            runtime.program.parameter_units[parameter_id],
        )
        key = (actor_id, slot)
        previous = runtime.cooldown_ready_at.get(key, event.at_ms)
        if operation.operation == "cooldown_start":
            next_ready = event.at_ms + amount
        elif operation.direction == "increase":
            next_ready = previous + amount
        else:
            next_ready = max(event.at_ms, previous - amount)
        runtime.cooldown_ready_at[key] = next_ready
        return {"operation_id": operation_id, "status": "APPLIED", "skill_slot": slot, "ready_at_ms": next_ready}
    if operation.operation == "window_adjust":
        current = state_store.get(state_id)
        if state_spec.state_type != "window" or state_spec.lifecycle != "timed" or not isinstance(current, dict):
            raise _OperationFailure("MECHANIC_WINDOW_NOT_ACTIVE", operation_id)
        if not isinstance(current.get("expires_at_ms"), int):
            raise _OperationFailure("MECHANIC_WINDOW_EXPIRY_MISSING", operation_id)
        parameter_id = operation.amount_parameter_id or ""
        delta = _duration_ms(
            _parameter_value(runtime.program, parameter_id, event),
            runtime.program.parameter_units[parameter_id],
        )
        previous = current["expires_at_ms"]
        updated = min(
            MAX_SIMULATION_TIME_MS,
            previous + delta if operation.direction == "increase" else max(event.at_ms, previous - delta),
        )
        current["expires_at_ms"] = updated
        current["window_adjusted_at_ms"] = event.at_ms
        return {"operation_id": operation_id, "status": "APPLIED", "state_id": state_id, "previous_expires_at_ms": previous, "expires_at_ms": updated}
    raise _OperationFailure("MECHANIC_OPERATION_UNSUPPORTED", operation_id)


def _apply_effect(effect, runtime, event, resources_by_id, state_specs, pending) -> dict[str, Any]:
    if effect is None:
        raise _OperationFailure("MECHANIC_EFFECT_MISSING", "unknown")
    state_store = _state_store(runtime, event, state_specs.get(effect.state_id or ""))
    amount = None
    if effect.amount_parameter_id:
        amount = _parameter_value(runtime.program, effect.amount_parameter_id, event)
    dedupe_key = (effect.effect_id, event.source.source_action_id or event.event_id)
    if effect.once_per_source_action and dedupe_key in runtime.used_effects:
        raise _OperationFailure("MECHANIC_EFFECT_DUPLICATE", effect.effect_id)
    if effect.effect_type == "resource_delta":
        if effect.resource_id not in resources_by_id or amount is None:
            raise _OperationFailure("MECHANIC_UNKNOWN_RESOURCE", effect.effect_id)
        signed_amount = amount if effect.direction == "gain" else -amount
        _change_resource(runtime, effect.resource_id, signed_amount, resources_by_id, effect.effect_id)
    elif effect.effect_type == "state_apply":
        spec = state_specs.get(effect.state_id or "")
        if spec is None:
            raise _OperationFailure("MECHANIC_UNKNOWN_STATE", effect.effect_id)
        state_store[spec.state_id] = _new_state_value(spec, event.source.target_id or event.event_id, event, runtime.program)
        _check_all_state_limits(runtime)
    elif effect.effect_type == "state_consume":
        if effect.state_id not in state_store:
            raise _OperationFailure("MECHANIC_STATE_NOT_FOUND", effect.effect_id)
        state_store.pop(effect.state_id, None)
    elif effect.effect_type == "qualification":
        spec = state_specs.get(effect.state_id or "")
        if spec is None or spec.state_type != "qualification":
            raise _OperationFailure("MECHANIC_STATE_TYPE_INVALID", effect.effect_id)
        state_store[spec.state_id] = {"available": True, "granted_at_ms": event.at_ms, "source": _source_record(event), "expires_at_ms": _expiry_time(spec, event.at_ms, runtime.program)}
        _check_all_state_limits(runtime)
    elif effect.effect_type == "cooldown_adjust":
        if amount is None:
            raise _OperationFailure("MECHANIC_EFFECT_AMOUNT_MISSING", effect.effect_id)
        key = (event.source.actor_id or runtime.program.owner_actor_id, event.source.skill_slot or "e")
        amount_ms = _duration_ms(amount, effect.unit or "seconds")
        previous = runtime.cooldown_ready_at.get(key, event.at_ms)
        runtime.cooldown_ready_at[key] = (
            previous + amount_ms if effect.direction == "increase"
            else max(event.at_ms, previous - amount_ms)
        )

    record = {
        "effect_id": effect.effect_id,
        "effect_type": effect.effect_type,
        "target": _effect_target(effect.target, runtime.program.owner_actor_id, event),
        "amount": float(amount) if amount is not None else None,
        "unit": effect.unit,
        "resource_id": effect.resource_id,
        "state_id": effect.state_id,
        "source": event.source.model_dump(mode="json"),
        "cause_event_id": event.event_id,
        "at_ms": event.at_ms,
    }
    runtime.effects.append(record)
    runtime.used_effects.add(dedupe_key)
    if len(runtime.effects) > MAX_TRACE_RECORDS:
        raise _OperationFailure("MECHANIC_EFFECT_TRACE_LIMIT", effect.effect_id)
    return record


def _create_schedule(
    schedule: MechanicScheduleV1 | None,
    runtime: _Runtime,
    event: MechanicEventV1,
    pending: list[tuple[int, int, str, MechanicEventV1]],
) -> None:
    if schedule is None:
        raise _OperationFailure("MECHANIC_SCHEDULE_MISSING", "unknown")
    if schedule.schedule_id in runtime.schedules:
        raise _OperationFailure("MECHANIC_SCHEDULE_DUPLICATE", schedule.schedule_id)
    if len(runtime.schedules) >= MAX_SCHEDULED_EFFECTS:
        raise _OperationFailure("MECHANIC_SCHEDULE_LIMIT", schedule.schedule_id)
    if schedule.mode == "relative_delay":
        delay_id = schedule.delay_parameter_id or ""
        delay = _duration_ms(_parameter_value(runtime.program, delay_id, event), runtime.program.parameter_units[delay_id])
        due = event.at_ms + delay
        expires = _schedule_expiry(schedule.expires_after_parameter_id, runtime, event) if schedule.expires_after_parameter_id else None
    elif schedule.mode == "absolute_time":
        due = int(_parameter_value(runtime.program, schedule.absolute_time_parameter_id or "", event))
        expires = _schedule_expiry(schedule.expires_after_parameter_id, runtime, event) if schedule.expires_after_parameter_id else None
    else:
        due = None
        expires = _schedule_expiry(schedule.expires_after_parameter_id, runtime, event)
    if due is not None and (due < event.at_ms or due > MAX_SIMULATION_TIME_MS):
        raise _OperationFailure("MECHANIC_SCHEDULE_TIME_INVALID", schedule.schedule_id)
    if expires is not None and expires > MAX_SIMULATION_TIME_MS:
        raise _OperationFailure("MECHANIC_SCHEDULE_TIME_INVALID", schedule.schedule_id)
    runtime.schedule_order += 1
    runtime.schedules[schedule.schedule_id] = {
        "definition": schedule.model_dump(mode="python"),
        "mode": schedule.mode,
        "due_at_ms": due,
        "expires_at_ms": expires,
        "trigger_event_type": schedule.trigger_event_type,
        "cancel_on_event_types": list(schedule.cancel_on_event_types),
        "source": event.source.model_dump(mode="json"),
        "provenance_status": event.provenance_status,
        "cause_event_id": event.event_id,
        "order": runtime.schedule_order,
    }
    if due is not None and (expires is None or due < expires):
        _enqueue_scheduled_event(runtime, schedule.schedule_id, due, event, pending)


def _advance_schedules(runtime, at_ms, event, pending, trace) -> None:
    completed: list[str] = []
    for schedule_id, item in sorted(runtime.schedules.items(), key=lambda pair: (pair[1]["due_at_ms"] or MAX_SIMULATION_TIME_MS + 1, pair[1]["order"], pair[0])):
        if item["expires_at_ms"] is not None and at_ms >= item["expires_at_ms"]:
            completed.append(schedule_id)
            trace.append(_event_trace(event, "SCHEDULE_EXPIRED", schedule_id=schedule_id))
            continue
        if event.event_type in item["cancel_on_event_types"]:
            completed.append(schedule_id)
            trace.append(_event_trace(event, "SCHEDULE_CANCELLED", schedule_id=schedule_id))
            continue
        if item["mode"] == "on_event" and event.event_type == item["trigger_event_type"]:
            _enqueue_scheduled_event(runtime, schedule_id, at_ms, event, pending)
    for schedule_id in completed:
        runtime.schedules.pop(schedule_id, None)


def _enqueue_scheduled_event(runtime, schedule_id, at_ms, cause_event, pending) -> None:
    item = runtime.schedules.get(schedule_id)
    if item is None:
        return
    definition = item["definition"]
    effect = definition["effect"]
    if cause_event.derived_depth >= MAX_DERIVED_DEPTH:
        raise MechanicProgramExecutionError("MECHANIC_DERIVED_DEPTH_LIMIT")
    runtime.fired_schedule_payloads[schedule_id] = deepcopy(effect)
    event_id = f"scheduled:{schedule_id}:{item['order']}"
    derived = MechanicEventV1(
        event_id=event_id,
        event_type="scheduled",
        at_ms=at_ms,
        source={**item["source"], "cause_event_id": item["cause_event_id"]},
        parameters={"schedule_id": schedule_id, "effect_id": effect["effect_id"]},
        skill_level=cause_event.skill_level,
        skill_levels=cause_event.skill_levels,
        sequence=min(cause_event.sequence + item["order"], MAX_EXTERNAL_EVENTS + MAX_DERIVED_EVENTS),
        derived_depth=cause_event.derived_depth + 1,
        provenance_status=item["provenance_status"],
    )
    heapq.heappush(pending, (derived.at_ms, derived.sequence, derived.event_id, derived))


def _settle_scheduled_event(runtime, event, state_specs, resources_by_id):
    if event.event_type != "scheduled":
        return None
    schedule_id = event.parameters.get("schedule_id")
    effect_data = runtime.fired_schedule_payloads.pop(str(schedule_id), None)
    scheduled = runtime.schedules.pop(str(schedule_id), None)
    if not isinstance(effect_data, dict) or not isinstance(scheduled, dict):
        return {"status": "CANCELLED_OR_EXPIRED", "schedule_id": schedule_id}
    from .mechanic_ir import MechanicEffectV1

    effect = MechanicEffectV1.model_validate(effect_data)
    snapshot = _snapshot_runtime(runtime)
    try:
        result = _apply_effect(effect, runtime, event, resources_by_id, state_specs, [])
    except _OperationFailure as error:
        _restore_runtime(runtime, snapshot)
        return {
            "status": "REJECTED",
            "schedule_id": schedule_id,
            "reason_code": error.reason_code,
        }
    return {"status": "APPLIED", "schedule_id": schedule_id, "effect": result}


def _new_state_value(spec, value, event, program):
    expires_at = _expiry_time(spec, event.at_ms, program)
    source = _source_record(event) if spec.retain_source else None
    common = {"created_at_ms": event.at_ms, "source": source, "expires_at_ms": expires_at}
    if spec.state_type == "boolean":
        if not isinstance(value, bool):
            raise _OperationFailure("MECHANIC_STATE_VALUE_TYPE_INVALID", spec.state_id)
        return {**common, "value": value}
    if spec.state_type == "counter":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise _OperationFailure("MECHANIC_STATE_VALUE_TYPE_INVALID", spec.state_id)
        if spec.capacity_parameter_id and Decimal(str(value)) > _parameter_value(program, spec.capacity_parameter_id, event):
            raise _OperationFailure("MECHANIC_STATE_CAPACITY_EXCEEDED", spec.state_id)
        return {**common, "value": value}
    if spec.state_type == "ordered_sequence":
        if spec.capacity_parameter_id and _parameter_value(program, spec.capacity_parameter_id, event) < 1:
            raise _OperationFailure("MECHANIC_STATE_CAPACITY_EXCEEDED", spec.state_id)
        return {**common, "items": [{"value": value, "at_ms": event.at_ms, "source": source}]}
    if spec.state_type == "bounded_records":
        if spec.capacity_parameter_id and _parameter_value(program, spec.capacity_parameter_id, event) < 1:
            raise _OperationFailure("MECHANIC_STATE_CAPACITY_EXCEEDED", spec.state_id)
        return {**common, "items": [{"value": value, "at_ms": event.at_ms, "source": source}]}
    if spec.state_type == "target_mark":
        target_id = value if isinstance(value, str) else event.source.target_id
        if not target_id:
            raise _OperationFailure("MECHANIC_TARGET_BINDING_MISSING", spec.state_id)
        return {**common, "target_id": target_id}
    if spec.state_type == "qualification":
        return {**common, "available": True, "consumed": False}
    return {**common, "opened_at_ms": event.at_ms}


def _expiry_time(spec, at_ms, program):
    if spec.lifecycle != "timed" or spec.duration_parameter_id is None:
        return None
    duration = _parameter_value(program, spec.duration_parameter_id, None)
    unit = program.parameter_units[spec.duration_parameter_id]
    return at_ms + _duration_ms(duration, unit)


def _schedule_expiry(parameter_id, runtime, event):
    value = _parameter_value(runtime.program, parameter_id or "", event)
    return event.at_ms + _duration_ms(value, runtime.program.parameter_units[parameter_id])


def _duration_ms(value: Decimal, unit: str) -> int:
    milliseconds = value * 1000 if unit == "seconds" else value
    return int(milliseconds.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _expire_timed_states(runtime, state_specs, at_ms, event):
    expired: list[dict[str, str]] = []
    for actor_id, store in runtime.actor_states.items():
        for state_id, value in list(store.items()):
            spec = state_specs[state_id]
            timed_out = (
                isinstance(value, dict)
                and isinstance(value.get("expires_at_ms"), int)
                and value["expires_at_ms"] <= at_ms
            )
            event_expired = (
                isinstance(value, dict)
                and spec.lifecycle == "event_bound"
                and spec.expires_on_event == event.event_type
                and (
                    spec.state_type == "target_mark"
                    or spec.owner_scope == "legacy_global"
                    or actor_id == _actor_for_scope(spec.owner_scope, event, runtime.program.owner_actor_id)
                )
                and (
                    spec.state_type != "target_mark"
                    or value.get("target_id") == event.source.target_id
                )
            )
            if timed_out or event_expired:
                store.pop(state_id, None)
                expired.append({"state_id": state_id, "owner_id": actor_id, "reason": "TIMEOUT" if timed_out else "EVENT_BOUNDARY"})
    return expired


def _event_field_value(event: MechanicEventV1, field: str) -> Any:
    if field == "event_id":
        return event.event_id
    if field == "event_type":
        return event.event_type
    if field == "event_time_ms":
        return event.at_ms
    if field == "source_actor_id":
        return event.source.actor_id
    if field == "source_skill_slot":
        return event.source.skill_slot
    if field == "source_action_id":
        return event.source.source_action_id
    if field == "target_id":
        return event.source.target_id
    if field == "replacement_target_id":
        return event.replacement_target_id
    if field == "cause_event_id":
        return event.source.cause_event_id
    if field == "cause_damage_id":
        return event.source.cause_damage_id
    return event.parameters.get("value")


def _parameter_value(program: MechanicProgramV1, parameter_id: str | None, event: MechanicEventV1 | None) -> Decimal:
    if not parameter_id or parameter_id not in program.parameters:
        raise _OperationFailure("MECHANIC_PARAMETER_UNKNOWN", parameter_id or "unknown")
    levels = program.parameter_level_scaling.get(parameter_id)
    if levels:
        configured_slot = program.parameter_skill_slots.get(parameter_id)
        level = (
            event.skill_level
            if event and event.source.skill_slot == configured_slot and event.skill_level
            else event.skill_levels.get(configured_slot, 1)
            if event and configured_slot
            else 1
        )
        return Decimal(str(levels[level - 1]))
    return Decimal(str(program.parameters[parameter_id]))


def _change_resource(runtime, resource_id, delta, resource_specs, operation_id):
    if not delta.is_finite():
        raise _OperationFailure("MECHANIC_RESOURCE_AMOUNT_INVALID", operation_id)
    updated = runtime.resources.get(resource_id, Decimal("0")) + delta
    spec = resource_specs[resource_id]
    if (
        runtime.program.dynamic_resource_scaling_version is not None
        and spec.quantity_kind == "discrete_stack"
        and (
            delta != delta.to_integral_value()
            or updated != updated.to_integral_value()
        )
    ):
        raise _OperationFailure("MECHANIC_STACK_RESOURCE_AMOUNT_INVALID", operation_id)
    if updated < 0 or (spec.cap is not None and updated > Decimal(str(spec.cap))):
        raise _OperationFailure("MECHANIC_RESOURCE_OUT_OF_RANGE", operation_id)
    runtime.resources[resource_id] = updated


def _state_count(value):
    if isinstance(value, dict):
        if isinstance(value.get("value"), (int, float)) and not isinstance(value.get("value"), bool):
            return Decimal(str(value["value"]))
        if isinstance(value.get("items"), list):
            return Decimal(len(value["items"]))
        return Decimal("1")
    return Decimal("0")


def _compare(actual, operator, expected):
    return {
        "eq": actual == expected,
        "ne": actual != expected,
        "lt": actual < expected,
        "lte": actual <= expected,
        "gt": actual > expected,
        "gte": actual >= expected,
    }[operator]


def _actor_scope_matches(rule, event, owner_id):
    actor = event.source.actor_id
    if rule.actor_scope == "owner":
        return actor == owner_id
    if rule.actor_scope == "other":
        return actor is not None and actor != owner_id
    return True


def _actor_for_scope(scope, event, owner_id):
    if scope == "owner":
        return owner_id
    if scope == "target":
        return event.source.target_id
    if scope == "other" and event.source.actor_id == owner_id:
        return None
    return event.source.actor_id


def _passes_dedupe(runtime, rule, event):
    if rule.dedupe_scope == "none":
        return True
    key = _dedupe_key(rule, event)
    return key not in runtime.used_rule_sources


def _record_dedupe(runtime, rule, event):
    if rule.dedupe_scope != "none":
        runtime.used_rule_sources.add(_dedupe_key(rule, event))


def _dedupe_key(rule, event):
    if rule.dedupe_scope == "event":
        identity = event.event_id
    elif rule.dedupe_scope == "source_action_target":
        # A single AoE source action can emit one hit event per target. Deduping
        # only by action suppresses valid per-target state applications.
        identity = (event.source.source_action_id or event.event_id, event.source.target_id)
    else:
        identity = event.source.source_action_id or event.event_id
    return (rule.rule_id, identity)


def _snapshot_runtime(runtime):
    return deepcopy({
        "actor_states": runtime.actor_states,
        "actor_resources": runtime.actor_resources,
        "computed_by_actor": runtime.computed_by_actor,
        "states": runtime.states,
        "computed_values": runtime.computed_values,
        "resources": runtime.resources,
        "cooldown_ready_at": deepcopy(runtime.cooldown_ready_at),
        "schedules": deepcopy(runtime.schedules),
        "fired_schedule_payloads": deepcopy(runtime.fired_schedule_payloads),
        "effects": deepcopy(runtime.effects),
        "used_rule_sources": set(runtime.used_rule_sources),
        "used_effects": set(runtime.used_effects),
        "spend_receipts": runtime.spend_receipts,
        "spend_outcomes": runtime.spend_outcomes,
        "damage_intents": runtime.damage_intents,
        "schedule_order": runtime.schedule_order,
    })


def _restore_runtime(runtime, snapshot):
    for key, value in snapshot.items():
        setattr(runtime, key, value)


def _source_record(event):
    return {"event_id": event.event_id, **event.source.model_dump(mode="json")}


def _effect_target(target, owner, event):
    if target == "all_enemies":
        return "all_enemies"
    if target == "owner":
        return owner
    if target == "source":
        return event.source.actor_id
    if target == "target":
        return event.source.target_id
    if target == "next_actor":
        return event.parameters.get("next_actor_id")
    return "team"


def _check_state_limit(states):
    record_count = sum(
        len(value.get("items", [])) if isinstance(value, dict) and isinstance(value.get("items"), list) else 1
        for value in states.values()
    )
    if record_count > MAX_STATE_RECORDS:
        raise _OperationFailure("MECHANIC_STATE_LIMIT", "state")


def _decimal(value, reason_code):
    if isinstance(value, bool):
        raise MechanicProgramExecutionError(reason_code)
    try:
        result = Decimal(str(value))
    except Exception as error:
        raise MechanicProgramExecutionError(reason_code) from error
    if not result.is_finite() or not isfinite(float(result)):
        raise MechanicProgramExecutionError(reason_code)
    return result


def _event_trace(event, status, **details):
    return {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "at_ms": event.at_ms,
        "sequence": event.sequence,
        "derived_depth": event.derived_depth,
        "source": event.source.model_dump(mode="json"),
        **({"damage_application": event.damage_application.model_dump(mode="json")} if event.damage_application else {}),
        "provenance_status": event.provenance_status,
        "evidence_status": event.evidence_status,
        "resource_deltas": {key: float(value) for key, value in event.resource_deltas.items()},
        "status": status,
        **details,
    }


class _OperationFailure(Exception):
    def __init__(
        self,
        reason_code: str,
        operation_id: str,
        *,
        spend_attempt_key: tuple[str, str, str, str | None, str] | None = None,
    ):
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.operation_id = operation_id
        self.spend_attempt_key = spend_attempt_key


__all__ = ["MechanicProgramExecutionError", "interpret_mechanic_program"]


def _bind_actor(runtime, actor_id):
    runtime.current_actor_id = actor_id
    runtime.states = runtime.actor_states.setdefault(actor_id, {})
    runtime.resources = runtime.actor_resources.setdefault(actor_id, {item.resource_id: Decimal("0") for item in runtime.program.resources})
    runtime.computed_values = runtime.computed_by_actor.setdefault(actor_id, {})


def _state_store(runtime, event, spec, scope=None):
    selected_scope = scope or (spec.owner_scope if spec else "source")
    actor = runtime.program.owner_actor_id if selected_scope == "legacy_global" else _actor_for_scope(selected_scope, event, runtime.program.owner_actor_id)
    return runtime.actor_states.setdefault(actor, {}) if actor is not None else {}


def _event_scope_matches(scope, event, owner):
    actor = event.source.actor_id
    if scope in {"source", "any"}:
        return actor is not None
    if scope == "other":
        return actor is not None and actor != owner
    return actor is not None and actor == _actor_for_scope(scope, event, owner)


def _annotate_states(runtime, event):
    for owner, states in runtime.actor_states.items():
        for state_id, value in states.items():
            if isinstance(value, dict):
                value.setdefault("owner_id", owner)
                value.setdefault("state_id", state_id)
                value.setdefault("source_actor_id", event.source.actor_id)
                value.setdefault("created_at_ms", event.at_ms)
                value.setdefault("consumed", False)


def _check_all_state_limits(runtime):
    _check_state_limit({f"{owner}:{key}": value for owner, states in runtime.actor_states.items() for key, value in states.items()})


def _execution_counts(trace, effects, received):
    rules = [rule for event in trace for rule in event.get("rules", [])]
    applied = [rule for rule in rules if rule.get("status") == "APPLIED"]
    return {
        "events_received": received,
        "events_accepted": sum(event.get("status") == "ACCEPTED" for event in trace),
        "rules_matched": sum(rule.get("status") in {"APPLIED", "REJECTED"} for rule in rules),
        "rules_applied": len(applied),
        "effects_emitted": len(effects),
        "state_changes": sum(rule.get("state_changes", 0) for rule in applied) + sum(len(event.get("expired_states", [])) for event in trace),
        "resource_changes": sum(rule.get("resource_changes", 0) for rule in applied) + sum(bool(event.get("resource_deltas")) for event in trace if event.get("status") == "ACCEPTED"),
        "observable_operations": sum(op.get("changed", False) for rule in applied for op in rule.get("operations", [])),
        "scheduled_events": sum(op.get("schedule_id") is not None and op.get("cancelled") is None for rule in applied for op in rule.get("operations", [])),
        "rejected_operations": sum(rule.get("status") == "REJECTED" for rule in rules) + sum(event.get("rejected_operations", 0) for event in trace),
    }
