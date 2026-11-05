"""Bind mechanism conclusions to replayed scenarios, never to model self-reports."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

EXECUTOR_VERSION = "generic-mechanic-interpreter/1.1"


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
    bindings = {binding.feature_id: binding for binding in program.feature_bindings}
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
    for feature, binding in bindings.items():
        rule = rule_map[binding.rule_id]
        operations = {
            op.operation for op in rule.operations if op.operation_id in binding.operation_ids
        }

        operations.update(
            op.effect.effect_type
            for op in rule.operations
            if op.operation_id in binding.operation_ids and op.effect is not None
        )

        def operators(condition):
            return {
                condition.operator,
                *(op for nested in condition.conditions for op in operators(nested)),
            }

        conditions = {op for condition in rule.conditions for op in operators(condition.expression)}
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
        if feature not in bindings:
            gaps.append(
                {
                    "gap_id": "FEATURE_RULE_MAPPING_MISSING",
                    "feature_id": feature,
                    "field_path": "mechanic_program.feature_bindings",
                    "missing_capability": "traceable_rule_mapping",
                }
            )
    # These effects are currently ledger records, not implemented numeric consumers.
    for rule in program.rules:
        for operation in rule.operations:
            effect = operation.effect or (operation.schedule.effect if operation.schedule else None)
            if effect and effect.effect_type in {"numeric_modifier", "followup"}:
                gaps.append(
                    {
                        "gap_id": "RECORD_ONLY_EFFECT",
                        "rule_id": rule.rule_id,
                        "field_path": f"mechanic_program.rules.{rule.rule_id}.{operation.operation_id}",
                    }
                )
    result["capability_gaps"] = gaps
    records = kit.validation_metadata.get("mechanism_scenarios", [])
    if not isinstance(records, list) or len(records) > 8:
        result["status"] = "EXECUTION_FAILED"
        return result
    applied: dict[str, set[str]] = {}
    positive_features: set[str] = set()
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
            binding = bindings.get(check["feature_id"])
            if not binding or not check["passed"] or not check["positive"]:
                continue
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
                            operation.schedule.schedule_id if operation.schedule else None,
                        )
                        if value
                    )
            if check["reference_id"] in references:
                positive_features.add(check["feature_id"])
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
        binding = bindings.get(feature)
        executed = bool(
            binding and set(binding.operation_ids) <= applied.get(binding.rule_id, set())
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
            and feature in positive_features
            and shared_evidence_status != "GAP"
        )
        result["feature_coverage"].append(
            {
                "feature_id": feature,
                "rule_id": binding.rule_id if binding else None,
                "operation_ids": binding.operation_ids if binding else [],
                "acceptance_expectation_ids": (
                    binding.acceptance_expectation_ids if binding else []
                ),
                "shared_operation_evidence": shared_evidence_status,
                "status": "VERIFIED" if verified else "STRUCTURED" if binding else "UNMAPPED",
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
