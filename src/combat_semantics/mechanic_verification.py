"""Bind mechanism conclusions to replayed scenarios, never to model self-reports."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

EXECUTOR_VERSION = "generic-mechanic-interpreter/1.1"

# Effects the interpreter only writes into the trace ledger; none of them settles
# a value. The interpreter itself settles resources, states, qualifications and
# cooldowns, and that is all: when a kit carries a mechanic_program,
# simulate_combat_skillkits replays an admission-only copy whose slot-level skill
# effects are cleared ("generic programs own all settlement"), so no second
# consumer settles these either.
#
# WHY this list is exhaustive: claiming execution here would let a record-only
# mechanic reach MECHANISM_VERIFIED while no damage, healing or shield value was
# ever produced. numeric_modifier and followup stay in the list so their existing
# RECORD_ONLY_EFFECT gap_id and field_path shape do not change.
RECORD_ONLY_EFFECT_TYPES = frozenset(
    {
        "damage",
        "additional_damage",
        "heal",
        "shield",
        "numeric_modifier",
        "followup",
    }
)


def record_only_effect_gap(
    effect_type: str,
    *,
    field_path: str,
    rule_id: str | None = None,
    operation_id: str | None = None,
    event_type: str | None = None,
    target: str | None = None,
    feature_ids: list[str] | None = None,
) -> dict[str, Any] | None:
    """Describe an admitted effect that the interpreter only records.

    This shares the verifier's authoritative effect classification with the
    authoring Runtime-gap projection so a Typed action cannot hide the same
    unimplemented settlement behind a separate response path.
    """

    if effect_type not in RECORD_ONLY_EFFECT_TYPES:
        return None

    settlement_names = {
        "damage": "combat_damage_settlement",
        "additional_damage": "additional_damage_settlement",
        "heal": "healing_settlement",
        "shield": "shield_settlement",
        "numeric_modifier": "stat_modifier_application",
        "followup": "followup_action_execution",
    }
    return {
        "gap_id": "RECORD_ONLY_EFFECT",
        "rule_id": rule_id,
        "operation_id": operation_id,
        "field_path": field_path,
        "effect_type": effect_type,
        "event_type": event_type,
        "target": target,
        "feature_ids": list(feature_ids or []),
        "missing_capability": settlement_names[effect_type],
        "message": (
            f"Runtime 仅记录 {effect_type} 效果及其来源；当前没有消费者结算该效果。"
        ),
        "represented_part": "触发、来源和效果类型可进入离散事件追踪。",
        "unrepresented_part": "对应战斗效果值或后续动作没有被 Runtime 实际结算。",
        "static_review_allowed": True,
        "runtime_executable": False,
        "requires_runtime_extension": True,
        "design_decision_required": "UNKNOWN",
        "recommended_extension": (
            "先定义并实现该效果的有界 Runtime 消费者，再用确定性事件轨迹证明其状态变化。"
        ),
        "evidence": [
            "src/combat_semantics/mechanic_verification.py:RECORD_ONLY_EFFECT_TYPES",
            "src/combat_semantics/mechanic_interpreter.py:_apply_effect",
            "src/web/services/combat_designer.py:simulate_combat_skillkits",
            "tests/test_combat_record_only_effect_coverage.py",
        ],
    }


def record_only_operation_gap(operation, *, field_path, rule, feature_ids):
    """Classify both the original effects and bound damage without a consumer."""
    dynamic = operation.dynamic_damage
    effect = operation.effect or (operation.schedule.effect if operation.schedule else None)
    if effect is None and dynamic is None:
        return None
    gap = record_only_effect_gap(
        "damage" if dynamic is not None else effect.effect_type,
        field_path=field_path,
        rule_id=rule.rule_id,
        operation_id=operation.operation_id,
        event_type=rule.event_type,
        target=dynamic.target if dynamic is not None else effect.target,
        feature_ids=feature_ids,
    )
    if gap is not None and dynamic is not None:
        gap["damage_action_id"] = dynamic.damage_action_id
        gap["represented_part"] = "消费回执、动作绑定和倍率可进入离散事件追踪。"
        gap["unrepresented_part"] = "尚无正式伤害消费者处理该倍率。"
    return gap


class MechanicExpectationV1(BaseModel):
    """A bounded assertion over an actual trace; negative controls are distinct."""

    model_config = ConfigDict(extra="forbid")
    expectation_id: str = Field(min_length=1, max_length=64)
    feature_id: str | None = Field(default=None, max_length=64)
    kind: Literal[
        "rule_applied",
        "effect_count",
        "resource_equals",
        "state_exists",
        "state_consumed",
        "state_expired",
        "scheduled_count",
        "forbidden_effect",
    ]
    reference_id: str = Field(min_length=1, max_length=100)
    actor_id: str | None = Field(default=None, max_length=100)
    expected_value: float | bool = 1


def content_digest(kit: Any) -> str:
    """Hash design content independently of review and Canon file bookkeeping.

    Canon writeback changes its containing registry's fingerprint. That external
    context is checked by the application write gate; it is not a combat effect
    change. Authoring source ID/revision and all actual design fields stay hashed.
    """

    payload = kit.model_dump(mode="json") if hasattr(kit, "model_dump") else dict(kit)
    payload.pop("validation_metadata", None)
    payload.pop("source_fingerprint", None)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def _legacy_content_digest(kit: Any) -> str:
    """Read old evidence only when its original, full source identity still matches."""
    payload = kit.model_dump(mode="json") if hasattr(kit, "model_dump") else dict(kit)
    payload.pop("validation_metadata", None)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def scenario_evidence(kit: Any, scenario: dict[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(scenario, sort_keys=True, ensure_ascii=False, default=str)
    return {
        "schema_version": "mechanism-scenario-evidence/1.0",
        "kit_digest": content_digest(kit),
        "program_version": kit.mechanic_program.schema_version if kit.mechanic_program else None,
        "executor_version": EXECUTOR_VERSION,
        "scenario_id": hashlib.sha256(encoded.encode()).hexdigest(),
        "scenario": scenario,
    }


def check_expectations(trace: dict[str, Any], raw: list[Any], owner: str) -> list[dict[str, Any]]:
    """Evaluate expectations from their declared type; damage is not mandatory."""

    results = []
    for item in raw:
        expectation = MechanicExpectationV1.model_validate(item)
        actor = expectation.actor_id or owner
        states = trace.get("states_by_actor", {}).get(actor, {})
        state = states.get(expectation.reference_id)
        rules = [rule for event in trace.get("events", []) for rule in event.get("rules", [])]
        if expectation.kind == "rule_applied":
            actual = sum(
                rule.get("rule_id") == expectation.reference_id and rule.get("status") == "APPLIED"
                for rule in rules
            )
        elif expectation.kind in {"effect_count", "forbidden_effect"}:
            actual = sum(
                effect.get("effect_id") == expectation.reference_id
                for effect in trace.get("effects", [])
            )
        elif expectation.kind == "resource_equals":
            actual = (
                trace.get("resources_by_actor", {}).get(actor, {}).get(expectation.reference_id)
            )
        elif expectation.kind == "state_exists":
            actual = state is not None
        elif expectation.kind == "state_consumed":
            actual = isinstance(state, dict) and state.get("consumed") is True
        elif expectation.kind == "state_expired":
            actual = any(
                record.get("state_id") == expectation.reference_id
                and record.get("owner_id") == actor
                for event in trace.get("events", [])
                for record in event.get("expired_states", [])
            )
        else:
            actual = trace.get("execution_evidence", {}).get("scheduled_events", 0)
        expected = 0 if expectation.kind == "forbidden_effect" else expectation.expected_value
        results.append(
            {
                **expectation.model_dump(mode="json"),
                "actual": actual,
                "passed": actual == expected,
                "positive": expectation.kind != "forbidden_effect"
                and (expectation.kind == "resource_equals" or expected not in (False, 0)),
            }
        )
    return results


def verify_mechanism(
    kit: Any, replay: Callable[[Any, dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    """Replay content-bound evidence and require coverage of every core feature."""

    program = kit.mechanic_program
    result: dict[str, Any] = {
        "structure_status": "STRUCTURE_VALID",
        "status": "NOT_RUN",
        "verified": False,
        "feature_coverage": [],
        "scenarios": [],
        "capability_gaps": [],
    }
    if program is None or not program.rules:
        result["status"] = "STRUCTURAL_ONLY"
        result["capability_gaps"] = [
            {"gap_id": "EXECUTABLE_PROGRAM_MISSING", "field_path": "mechanic_program.rules"}
        ]
        return result
    core = kit.team_synergy.get("core_mechanic", {})
    requested = core.get("mechanic_features", []) if isinstance(core, dict) else []
    metadata = kit.validation_metadata.get("mechanism_execution", {})
    if not requested and isinstance(metadata, dict):
        requested = metadata.get("requested_features", [])
    if not requested:
        requested = [binding.feature_id for binding in program.feature_bindings]
    # A historical self-report can add verification obligations, never evidence.
    # Otherwise a legacy kit could silently hide its second, unmapped feature.
    requested = list(dict.fromkeys([*requested, *program.represented_feature_ids]))
    bindings_by_feature: dict[str, list[Any]] = {}
    for binding in program.feature_bindings:
        bindings_by_feature.setdefault(binding.feature_id, []).append(binding)
    gaps = [gap.model_dump(mode="json") for gap in program.capability_gaps]
    if isinstance(metadata, dict):
        gaps.extend(metadata.get("capability_gaps", []))
    if not requested:
        gaps.append(
            {
                "gap_id": "FEATURE_EXPECTATIONS_MISSING",
                "field_path": "mechanic_program.feature_bindings",
            }
        )
    rule_map = {rule.rule_id: rule for rule in program.rules}
    operation_claims: dict[tuple[str, str], list[Any]] = {}
    for binding in program.feature_bindings:
        for operation_id in binding.operation_ids:
            operation_claims.setdefault((binding.rule_id, operation_id), []).append(binding)
    shared_claims = {
        claim: claim_bindings
        for claim, claim_bindings in operation_claims.items()
        if len(claim_bindings) > 1
    }
    shared_features = {
        binding.feature_id
        for claim_bindings in shared_claims.values()
        for binding in claim_bindings
    }
    shared_evidence_by_claim: dict[
        tuple[tuple[str, str], str], list[dict[str, str]]
    ] = {}
    shared_evidence_ok_by_feature = {feature: True for feature in shared_features}
    def operators(condition):
        return {
            condition.operator,
            *(op for nested in condition.conditions for op in operators(nested)),
        }

    for feature, feature_bindings in bindings_by_feature.items():
        for binding in feature_bindings:
            rule = rule_map[binding.rule_id]
            operations = {
                op.operation for op in rule.operations if op.operation_id in binding.operation_ids
            }
            operations.update(
                op.effect.effect_type
                for op in rule.operations
                if op.operation_id in binding.operation_ids and op.effect is not None
            )
            conditions = {
                op for condition in rule.conditions for op in operators(condition.expression)
            }
            mismatch = (
                feature in {"ordered_sampling", "sequence_stack"}
                and not operations.intersection(
                    {"sequence_append", "sequence_read", "sequence_consume"}
                )
                or feature == "offbeat_timing"
                and not conditions.intersection(
                    {"event_order", "time_since_event", "event_parameter_compare"}
                )
                or feature == "delayed_settlement"
                and "schedule_effect" not in operations
                or feature == "resource_tracking"
                and not operations.intersection({"resource_delta", "resource_set"})
                or feature == "state_lifecycle"
                and not operations.intersection(
                    {
                        "state_create",
                        "state_apply",
                        "state_consume",
                        "qualification",
                        "state_replace",
                        "state_clear",
                        "state_set",
                        "qualification_consume",
                        "sequence_consume",
                        "window_adjust",
                    }
                )
                or feature == "cooldown_charge"
                and not operations.intersection({"cooldown_start", "cooldown_adjust"})
                or feature == "explicit_reaction"
                and "reaction_evidence" not in conditions
                or feature in {"support_axis", "two_beat_axis"}
                and not conditions.intersection(
                    {"event_order", "state_count_compare", "qualification_available"}
                )
            )
            if mismatch:
                gaps.append(
                    {
                        "gap_id": "FEATURE_SEMANTIC_EVIDENCE_MISSING",
                        "feature_id": feature,
                        "rule_id": binding.rule_id,
                        "field_path": f"mechanic_program.feature_bindings.{feature}",
                    }
                )
    for feature in requested:
        if feature not in bindings_by_feature:
            gaps.append(
                {
                    "gap_id": "FEATURE_RULE_MAPPING_MISSING",
                    "feature_id": feature,
                    "field_path": "mechanic_program.feature_bindings",
                    "missing_capability": "traceable_rule_mapping",
                }
            )
    # One gap shape for every effect without a numeric consumer, so a record-only
    # mechanic can never be certified as fully executed. Membership is decided by
    # RECORD_ONLY_EFFECT_TYPES, not by an inline literal, so the interpreter and
    # this verifier cannot drift apart silently.
    for rule in program.rules:
        for operation in rule.operations:
            gap = record_only_operation_gap(
                operation,
                field_path=f"mechanic_program.rules.{rule.rule_id}.{operation.operation_id}",
                rule=rule,
                feature_ids=[
                    binding.feature_id
                    for binding in program.feature_bindings
                    if binding.rule_id == rule.rule_id
                    and operation.operation_id in binding.operation_ids
                ],
            )
            if gap is not None:
                gaps.append(gap)
    result["capability_gaps"] = gaps
    records = kit.validation_metadata.get("mechanism_scenarios", [])
    if not isinstance(records, list) or len(records) > 8:
        result["status"] = "EXECUTION_FAILED"
        return result
    applied: dict[str, set[str]] = {}
    positive_bindings: set[tuple[str, str, tuple[str, ...]]] = set()
    any_effect = False
    any_replay = False
    failed = False
    for record in records:
        if (
            not isinstance(record, dict)
            or record.get("kit_digest") not in {content_digest(kit), _legacy_content_digest(kit)}
            or record.get("executor_version") != EXECUTOR_VERSION
            or record.get("program_version") != program.schema_version
        ):
            result["scenarios"].append(
                {"status": "STALE", "reason_code": "MECHANISM_EVIDENCE_STALE"}
            )
            failed = True
            continue
        try:
            scenario = record["scenario"]
            if scenario_evidence(kit, scenario)["scenario_id"] != record.get("scenario_id"):
                raise ValueError("scenario identity mismatch")
            try:
                trace = replay(kit, scenario)
            except Exception as error:
                # Replay is a validation boundary: retain the safe type, never accept
                # the scenario or expose user content from an arbitrary exception.
                result["scenarios"].append(
                    {
                        "status": "FAILED",
                        "reason_code": "MECHANISM_REPLAY_FAILED",
                        "exception_type": type(error).__name__,
                    }
                )
                failed = True
                continue
            gaps.extend(trace.get("capability_gaps", []))
            checks = check_expectations(
                trace, scenario.get("expected_behaviors", []), kit.character_id
            )
        except (ValueError, TypeError, KeyError) as error:
            result["scenarios"].append(
                {
                    "status": "FAILED",
                    "reason_code": "MECHANISM_REPLAY_INVALID",
                    "exception_type": type(error).__name__,
                }
            )
            failed = True
            continue
        any_replay = True
        counters = trace.get("execution_evidence", {})
        any_effect |= counters.get("rules_applied", 0) > 0
        failed |= (
            counters.get("rejected_operations", 0) > 0
            or any(not check["passed"] for check in checks)
            or trace.get("status") in {"NOT_EXECUTED", "EXECUTION_FAILED"}
        )
        for event in trace.get("events", []):
            for rule in event.get("rules", []):
                if rule.get("status") == "APPLIED":
                    applied.setdefault(rule["rule_id"], set()).update(
                        op["operation_id"]
                        for op in rule.get("operations", [])
                        if op.get("status") == "APPLIED" and op.get("changed") is True
                    )
        changed_operations = {
            (rule.get("rule_id"), operation.get("operation_id"))
            for event in trace.get("events", [])
            for rule in event.get("rules", [])
            for operation in rule.get("operations", [])
            if rule.get("status") == "APPLIED"
            and operation.get("status") == "APPLIED"
            and operation.get("changed") is True
        }
        trace_digest = _trace_evidence_digest(trace)
        for check in checks:
            feature_bindings = bindings_by_feature.get(check["feature_id"], [])
            if not feature_bindings or not check["passed"] or not check["positive"]:
                continue
            for binding in feature_bindings:
                declared_expectations = set(binding.acceptance_expectation_ids)
                if declared_expectations and check["expectation_id"] not in declared_expectations:
                    continue
                references = {binding.rule_id}
                for operation in rule_map[binding.rule_id].operations:
                    if operation.operation_id in binding.operation_ids:
                        references.update(
                            value
                            for value in (
                                operation.state_id,
                                operation.resource_id,
                                operation.effect.effect_id if operation.effect else None,
                                operation.effect.state_id if operation.effect else None,
                                operation.effect.resource_id if operation.effect else None,
                                operation.schedule.schedule_id if operation.schedule else None,
                            )
                            if value
                        )
                if check["reference_id"] in references:
                    positive_bindings.add((
                        binding.feature_id,
                        binding.rule_id,
                        tuple(binding.operation_ids),
                    ))
                    expectation_behavior = _expectation_behavior_signature(check)
                    for operation_id in binding.operation_ids:
                        claim = (binding.rule_id, operation_id)
                        if claim not in shared_claims or claim not in changed_operations:
                            continue
                        shared_evidence_by_claim.setdefault(
                            (claim, binding.feature_id), []
                        ).append({
                            "expectation_id": check["expectation_id"],
                            "scenario_id": record["scenario_id"],
                            "trace_digest": trace_digest,
                            "behavior_signature": expectation_behavior,
                        })
        result["scenarios"].append(
            {
                "scenario_id": record["scenario_id"],
                "status": "PASSED"
                if checks and all(c["passed"] for c in checks)
                else "OBSERVED_ONLY",
                "execution_evidence": counters,
                "expectations": checks,
            }
        )
    for claim, claim_bindings in shared_claims.items():
        claim_has_distinct_evidence = True
        for left_index, left_binding in enumerate(claim_bindings):
            left_evidence = shared_evidence_by_claim.get(
                (claim, left_binding.feature_id),
                [],
            )
            for right_binding in claim_bindings[left_index + 1:]:
                right_evidence = shared_evidence_by_claim.get(
                    (claim, right_binding.feature_id),
                    [],
                )
                distinguishable = any(
                    left["expectation_id"] != right["expectation_id"]
                    and left["scenario_id"] != right["scenario_id"]
                    and left["trace_digest"] != right["trace_digest"]
                    and left["behavior_signature"] != right["behavior_signature"]
                    for left in left_evidence
                    for right in right_evidence
                )
                if not distinguishable:
                    claim_has_distinct_evidence = False
                    shared_evidence_ok_by_feature[left_binding.feature_id] = False
                    shared_evidence_ok_by_feature[right_binding.feature_id] = False
        if not claim_has_distinct_evidence:
            gaps.append({
                "gap_id": "SHARED_OPERATION_DISTINCT_TRACE_EVIDENCE_MISSING",
                "rule_id": claim[0],
                "operation_id": claim[1],
                "feature_ids": [binding.feature_id for binding in claim_bindings],
                "field_path": "mechanic_program.feature_bindings",
                "missing_capability": "distinct_positive_expectations_and_event_traces",
            })
    for feature in requested:
        feature_bindings = bindings_by_feature.get(feature, [])
        binding_coverage = []
        for binding in feature_bindings:
            operation_ids = tuple(binding.operation_ids)
            executed = bool(
                set(operation_ids) <= applied.get(binding.rule_id, set())
            )
            positive = (feature, binding.rule_id, operation_ids) in positive_bindings
            binding_coverage.append({
                "rule_id": binding.rule_id,
                "operation_ids": list(binding.operation_ids),
                "acceptance_expectation_ids": list(binding.acceptance_expectation_ids),
                "status": "VERIFIED" if executed and positive else "STRUCTURED",
            })
        executed = bool(feature_bindings) and all(
            item["status"] == "VERIFIED" for item in binding_coverage
        )
        shared_evidence_status = (
            "NOT_REQUIRED"
            if feature not in shared_features
            else "PASS"
            if shared_evidence_ok_by_feature.get(feature, False)
            else "GAP"
        )
        verified = (
            executed
            and shared_evidence_status != "GAP"
        )
        result["feature_coverage"].append(
            {
                "feature_id": feature,
                "rule_id": feature_bindings[0].rule_id if len(feature_bindings) == 1 else None,
                "rule_ids": [binding.rule_id for binding in feature_bindings],
                "operation_ids": [
                    operation_id
                    for binding in feature_bindings
                    for operation_id in binding.operation_ids
                ],
                "acceptance_expectation_ids": [
                    expectation_id
                    for binding in feature_bindings
                    for expectation_id in binding.acceptance_expectation_ids
                ],
                "bindings": binding_coverage,
                "shared_operation_evidence": shared_evidence_status,
                "status": "VERIFIED" if verified else "STRUCTURED" if feature_bindings else "UNMAPPED",
            }
        )
    complete = bool(requested) and all(
        item["status"] == "VERIFIED" for item in result["feature_coverage"]
    )
    result["status"] = (
        "EXECUTION_FAILED"
        if failed
        else "MECHANISM_VERIFIED"
        if complete and not gaps
        else "NOT_RUN"
        if not any_replay
        else "EXECUTED_NO_EFFECT"
        if not any_effect
        else "EXECUTABLE_WITH_GAPS"
    )
    result["verified"] = result["status"] == "MECHANISM_VERIFIED"
    return result


def _trace_evidence_digest(trace: dict[str, Any]) -> str:
    """Bind shared-feature evidence to the actual replay trace, not its declaration."""

    trace_events = trace.get("events", [])
    encoded = json.dumps(
        trace_events,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _expectation_behavior_signature(check: dict[str, Any]) -> str:
    """Return a stable fingerprint of an asserted behavior without trace content."""

    behavior = {
        "kind": check.get("kind"),
        "reference_id": check.get("reference_id"),
        "expected_value": check.get("expected_value"),
        "actor_id": check.get("actor_id"),
    }
    encoded = json.dumps(
        behavior,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
