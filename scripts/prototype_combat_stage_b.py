"""Offline throwaway prototype for Combat Designer V6 Stage B.

Can an explicit plan commit skill roles, event order and shared references before
slot generation? B1 uses the existing Intent IR with presentation text deferred.
B2 fills one slot at a time. B3 validates the recombined document without writes.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

# WHY: the repo-root CLI runs from a source checkout with no package install.
_SOURCE_ROOT = str(Path(__file__).resolve().parents[1] / "src")
if _SOURCE_ROOT not in sys.path:
    sys.path.insert(0, _SOURCE_ROOT)

from agents.errors import ModelMalformedResponseError  # noqa: E402
from agents.live_llm import LiveLLMAdapter  # noqa: E402
from character_intelligence.combat_decision_implementation import (  # noqa: E402
    assess_decision_implementation,
)
from character_intelligence.combat_skillkit_creative_ir import (  # noqa: E402
    ALL_SKILL_SLOTS,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    OPTIONAL_R_EVENT_LOWERING,
    SKILL_TIMING_INTENT_TO_MACHINE_EVENT,
    CombatAuthoringSkillIntentIRV1,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIntentIRV1,
    CombatSkillKitMechanicIRV2,
    CreativeIRValidationError,
    SkillActionIntentIRV1,
    SkillMechanicIntentIRV1,
    StateIntentIRV1,
    _compile_state_intent,
    _mechanism_execution_summary,
    build_numeric_targets,
    compile_reactive_damage_mechanic_program,
    compile_skill_mechanic_intent,
    compile_skillkit_mechanic_intent,
    conditioned_damage_runtime_contract,
    normalize_stage_b_response_v2,
    stage_b_intent_combinations,
    stage_b_mechanic_intent_contract,
    validate_stage_b_skill_slots,
)
from combat_semantics.mechanic_ir import MechanicProgramProposalV1  # noqa: E402
from web.services.combat_designer import (  # noqa: E402
    _content_sha256,
    _partial_stage_b_semantic_diagnostics,
    _safe_creative_ir_field_errors,
    _safe_validation_field_errors,
    _support_switch_contract_issues,
)
from web.services.llm_provider_settings import WindowsDPAPISecretProtector  # noqa: E402
from web.services.stage_response_artifacts import (  # noqa: E402
    StageResponseArtifactError,
    StageResponseArtifactStore,
)

STAGE_A_RUN = "5ae0631ffc464872b234e7c48da03d2c"
FLASH_RUN = "3a0f1e9d00f048078e73e57c789ac563"
PRO_RUN = "7240b5a986b14302a8250ba24a979148"
_ACTION = TypeAdapter(SkillActionIntentIRV1)
_STATES = TypeAdapter(list[StateIntentIRV1])
_PLANNING_TEXT = "待 B2 填写"


def _actions(skill: dict, path: str) -> Iterator[tuple[str, dict]]:
    groups = [(path + ".actions", skill.get("actions"))]
    modes = skill.get("modes")
    if isinstance(modes, list):
        groups.extend(
            (f"{path}.modes[{index}].actions", mode.get("actions"))
            for index, mode in enumerate(modes)
            if isinstance(mode, dict)
        )
    for group_path, actions in groups:
        for index, action in enumerate(actions if isinstance(actions, list) else ()):
            if isinstance(action, dict):
                yield f"{group_path}[{index}]", action


def _skill_blueprint(skill: dict) -> dict:
    planned = deepcopy(skill)
    if planned.get("status") == "DEFINED":
        planned.pop("name", None)
        planned.pop("description", None)
    for _, action in _actions(planned, "skill"):
        # An unmapped action's description is part of the preserved design.
        if action.get("timing_intent") is not None and not action.get("runtime_gap"):
            action.pop("detail", None)
    return planned


def project_blueprint(document: dict) -> dict:
    """Project a saved response onto planning fields without editing the response."""
    planned = deepcopy(document)
    if isinstance(planned.get("skills"), dict):
        planned["skills"] = {
            slot: _skill_blueprint(skill) if isinstance(skill, dict) else skill
            for slot, skill in planned["skills"].items()
        }
    return planned


def _validation_input(blueprint: dict) -> dict:
    document = deepcopy(blueprint)
    for skill in _skill_objects(document).values():
        if skill.get("status") == "DEFINED":
            skill.setdefault("name", _PLANNING_TEXT)
            skill.setdefault("description", _PLANNING_TEXT)
    return document


def _skill_objects(document: dict) -> dict[str, dict]:
    skills = document.get("skills")
    return (
        {slot: skill for slot, skill in skills.items() if isinstance(skill, dict)}
        if isinstance(skills, dict)
        else {}
    )


def _issue(field_path: str, rule_code: str, message: str) -> dict:
    return {"field_path": field_path, "rule_code": rule_code, "message": message}


def _diagnostics(error: ValidationError | CreativeIRValidationError, document: dict) -> list[dict]:
    if isinstance(error, ValidationError):
        return _safe_validation_field_errors(error, document)
    return _safe_creative_ir_field_errors(error, document)


def _distinct(issues: list[dict]) -> list[dict]:
    by_location = {}
    for issue in issues:
        key = (issue["field_path"], issue["rule_code"])
        by_location.setdefault(key, issue)
    return list(by_location.values())


def _compile(document: dict, concept: CombatSkillKitConceptIRV2) -> CombatSkillKitMechanicIRV2:
    validate_stage_b_skill_slots(document)
    return compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(document), concept
    )


def _proven_order_conflict(document: dict, concept: CombatSkillKitConceptIRV2) -> list[dict]:
    """Use the real lowerer to prove same-hit conflict even with an invalid sibling slot."""
    try:
        states = [
            _compile_state_intent(state)
            for state in _STATES.validate_python(document.get("states", []))
        ]
    except ValidationError:
        return []
    resources = {item.resource_id for item in concept.resources}
    intents = {}
    compiled = {}
    for slot, skill in _skill_objects(document).items():
        if slot not in ALL_SKILL_SLOTS:
            continue
        try:
            intent = SkillMechanicIntentIRV1.model_validate(skill)
            compiled[slot], _ = compile_skill_mechanic_intent(
                intent,
                slot=slot,
                resource_ids=resources,
                existing_states=states,
            )
            intents[slot] = intent
        except (ValidationError, CreativeIRValidationError):
            # This check deliberately uses only the independently valid substructure.
            continue
    for slot, intent in intents.items():
        if not intent.reactive_damage:
            continue
        try:
            compile_reactive_damage_mechanic_program(
                intents={slot: intent},
                compiled_skills=compiled,
                states=states,
                resource_ids=resources,
            )
        except CreativeIRValidationError as error:
            # An absent creator could be in a skipped slot or program. A concrete
            # same-event producer and consumer is sufficient negative evidence.
            order_issues = [
                item
                for item in _diagnostics(error, document)
                if item["rule_code"] == "STATE_CREATION_ORDER_INVALID"
            ]
            if order_issues:
                return order_issues
    return []


def _plan_edges(document: dict) -> list[dict]:
    edges = []
    for slot, skill in _skill_objects(document).items():
        for path, raw_action in _actions(skill, f"skills.{slot}"):
            try:
                action = _ACTION.validate_python(raw_action)
            except ValidationError:
                continue  # The strict compiler reports invalid Typed Action fields.
            reference = (
                getattr(action, "resource", None)
                or getattr(action, "state", None)
                or getattr(action, "condition_state", None)
            )
            if reference is not None:
                edges.append(
                    {
                        "field_path": path,
                        "slot": slot,
                        "kind": action.kind,
                        "reference": reference.model_dump(mode="json"),
                        "state_operation": getattr(action, "state_operation", None),
                        "timing_intent": action.timing_intent,
                        "runtime_gap": action.runtime_gap,
                    }
                )
        reactive = skill.get("reactive_damage")
        for index, entry in enumerate(reactive if isinstance(reactive, list) else ()):
            if isinstance(entry, dict):
                edges.append(
                    {
                        "field_path": f"skills.{slot}.reactive_damage[{index}]",
                        "slot": slot,
                        "kind": "reactive_damage",
                        "reference": entry.get("state"),
                        "timing_intent": conditioned_damage_runtime_contract()["event_type"],
                        "source_skill_slots": entry.get("source_skill_slots"),
                        "source_mode_id": entry.get("source_mode_id"),
                        "consume_state": entry.get("consume_state", True),
                    }
                )
    return edges


def _resource_coverage(
    concept: CombatSkillKitConceptIRV2,
    edges: list[dict],
    mechanics: CombatSkillKitMechanicIRV2 | None,
    raw_program: object,
) -> tuple[list[dict], list[dict]]:
    program = mechanics.mechanic_program if mechanics is not None else None
    program_invalid = False
    if mechanics is None and raw_program is not None:
        try:
            program = MechanicProgramProposalV1.model_validate(raw_program)
        except ValidationError:
            program_invalid = True
    program_paths = set()
    if program is not None:
        # In the partial case a declared Program operation is still unverified.
        # An unrelated Program rule does not supply the missing Resource path.
        for rule in program.rules:
            for operation in rule.operations:
                if operation.operation == "resource_delta":
                    program_paths.add((operation.resource_id, operation.direction))
                if (
                    operation.effect is not None
                    and operation.effect.effect_type == "resource_delta"
                ):
                    program_paths.add((operation.effect.resource_id, operation.effect.direction))
    coverage, issues = [], []
    for resource in concept.resources:
        for direction, allowed in (
            ("gain", resource.gained_by_slots),
            ("spend", resource.spent_by_slots),
        ):
            if not allowed:
                continue
            paths = [
                edge
                for edge in edges
                if edge["slot"] in allowed
                and edge["kind"] == f"resource_{direction}"
                and edge["reference"]["id"] == resource.resource_id
            ]
            executable = any(edge["timing_intent"] is not None for edge in paths)
            in_program = (resource.resource_id, direction) in program_paths
            if executable or in_program:
                status = "MAPPED" if mechanics is not None else "DECLARED"
            elif paths:
                status = "RUNTIME_GAP"
            elif program_invalid:
                status = "UNVERIFIED"
            else:
                status = "MISSING"
                issues.append(
                    _issue(
                        f"resources.{resource.resource_id}.{direction}",
                        f"RESOURCE_{direction.upper()}_PATH_MISSING",
                        f"Stage A binds this Resource direction to {', '.join(allowed)}. No planned path.",
                    )
                )
            coverage.append(
                {
                    "resource_id": resource.resource_id,
                    "direction": direction,
                    "allowed_slots": allowed,
                    "status": status,
                    "paths": [item["field_path"] for item in paths],
                }
            )
    return coverage, issues


def _action_gaps(document: dict) -> tuple[list[dict], list[dict]]:
    gaps, issues = [], []
    for slot, skill in _skill_objects(document).items():
        for path, action in _actions(skill, f"skills.{slot}"):
            if action.get("timing_intent") is not None:
                continue
            note = action.get("runtime_gap")
            if isinstance(note, str) and note.strip():
                gaps.append(
                    {
                        "field_path": path,
                        "kind": action.get("kind"),
                        "target": action.get("target"),
                        "trigger_text": action.get("trigger_text"),
                        "detail": action.get("detail"),
                        "runtime_gap": note,
                    }
                )
            else:
                issues.append(
                    _issue(
                        path + ".runtime_gap",
                        "RUNTIME_GAP_UNRECORDED",
                        "This plan has no mapped event. Specify the missing Runtime capability.",
                    )
                )
    return gaps, issues


def _state_lifecycles(document: dict) -> list[dict]:
    try:
        states = _STATES.validate_python(document.get("states", []))
    except ValidationError:
        return []  # The unchanged strict IR will report the invalid declarations.
    lifecycles = []
    for state in states:
        expiry = getattr(state, "expires_on_intent", None)
        if state.lifecycle == "event_bound":
            machine_event = SKILL_TIMING_INTENT_TO_MACHINE_EVENT[expiry]
            lowered_expiry = OPTIONAL_R_EVENT_LOWERING.get(machine_event)
        else:
            lowered_expiry = None
        lifecycles.append(
            {
                "state_id": state.state.id,
                "lifecycle": state.lifecycle,
                "expires_on_intent": expiry,
                "generic_expiry_event": lowered_expiry,
            }
        )
    return lifecycles


def _decision_review(concept: CombatSkillKitConceptIRV2, document: dict) -> dict:
    # An invalid sibling cannot supply execution evidence. Its independently
    # parsed siblings can still show whether a branch has any planned binding.
    skills = {}
    for slot, skill in _skill_objects(document).items():
        try:
            skills[slot] = SkillMechanicIntentIRV1.model_validate(skill).model_dump(mode="json")
        except ValidationError:
            continue
    result = assess_decision_implementation(concept, {**document, "skills": skills})
    return {
        "status": result["status"],
        "branches": result["branches"],
        "missing": result.get("missing", []),
        "reason": result["reason"],
        "limits": result["evidence_scope"].get("does_not_prove", []),
    }


@dataclass(frozen=True)
class StageBPlan:
    concept: CombatSkillKitConceptIRV2
    blueprint: dict
    findings: dict


def plan_stage_b(concept: CombatSkillKitConceptIRV2, blueprint: dict) -> StageBPlan:
    """Validate a dependency blueprint before asking any slot generator for detail."""
    concept = concept.model_copy(deep=True)
    document, normalization = normalize_stage_b_response_v2(_validation_input(blueprint), concept)
    issues = []
    mechanics = None
    try:
        mechanics = _compile(document, concept)
    except (ValidationError, CreativeIRValidationError) as error:
        issues.extend(_diagnostics(error, document))
        issues.extend(_partial_stage_b_semantic_diagnostics(document, concept)["field_errors"])
        issues.extend(_proven_order_conflict(document, concept))
    else:
        issues.extend(_support_switch_contract_issues(mechanics.skills["support"]))

    edges = _plan_edges(document)
    coverage, resource_issues = _resource_coverage(
        concept, edges, mechanics, document.get("mechanic_program")
    )
    gaps, gap_issues = _action_gaps(document)
    issues.extend([*resource_issues, *gap_issues])
    locked = document
    if not issues:
        locked = CombatSkillKitMechanicIntentIRV1.model_validate(document).model_dump(mode="json")
    findings = {
        "status": "BLOCKED" if issues else "READY_FOR_SLOTS",
        "stage_a_sha256": _content_sha256(concept.model_dump(mode="json")),
        "core_mechanic": concept.core_mechanic.model_dump(mode="json"),
        "player_decision": concept.player_decision.model_dump(mode="json")
        if concept.player_decision
        else None,
        "slot_contracts": {
            slot: {
                key: skill.get(key)
                for key in ("status", "role_in_loop", "activation_cost_mode", "numeric_fields")
            }
            for slot, skill in _skill_objects(document).items()
        },
        "dependency_edges": edges,
        "resource_coverage": coverage,
        "state_lifecycles": _state_lifecycles(document),
        "declared_action_gaps": gaps,
        "decision_review": _decision_review(concept, document),
        "issues": _distinct(issues),
        "normalization": normalization,
    }
    return StageBPlan(concept, project_blueprint(locked), findings)


def validate_joint(concept: CombatSkillKitConceptIRV2, document: dict) -> dict:
    """Run the unmodified joint Stage B validators and Runtime coverage analysis."""
    normalized, operations = normalize_stage_b_response_v2(document, concept)
    try:
        mechanics = _compile(normalized, concept)
        build_numeric_targets(concept, mechanics)
    except (ValidationError, CreativeIRValidationError) as error:
        return {
            "status": "INVALID",
            "issues": _diagnostics(error, normalized),
            "normalization": operations,
        }
    _, unrecorded = _action_gaps(normalized)
    issues = _support_switch_contract_issues(mechanics.skills["support"]) + unrecorded
    if issues:
        return {"status": "INVALID", "issues": issues, "normalization": operations}
    execution = _mechanism_execution_summary(concept, mechanics)
    status = (
        "DESIGN_PROPOSAL_RUNTIME_GAP"
        if execution["status"] == "STRUCTURED_NOT_EXECUTABLE"
        else "MECHANICS_COMPILABLE"
    )
    return {
        "status": status,
        "runtime": execution,
        "normalization": operations,
        "decision_review": _decision_review(concept, normalized),
        "mechanics": mechanics,
    }


def _keeps_blueprint(skill: dict, planned: dict) -> bool:
    actual = _skill_blueprint(skill)
    planned_count = len(planned["actions"])
    local_actions = actual["actions"][planned_count:]
    actual["actions"] = actual["actions"][:planned_count]
    if actual != planned:
        return False
    # B2 may supply additional ordinary local effects. Timing-dependent and
    # shared behavior needs a B1 binding. Keep a GAP-owning slot on its exact
    # planned actions so a second, mapped copy cannot stand in for its proposal.
    if local_actions and any(action.get("runtime_gap") for _, action in _actions(planned, "skill")):
        return False
    return all(
        action["kind"] in {"damage", "heal", "shield"}
        and action["timing_intent"] in {"direct_hit", "support_entry"}
        and not action.get("condition_state")
        and not action.get("dynamic_scaling")
        for action in local_actions
    )


def generate_slots(plan: StageBPlan, generate_slot: Callable[[str, dict], dict]) -> dict:
    """Run B2 with an offline callback, then assemble and validate through B3."""
    if plan.findings["issues"]:
        return {
            "status": "INVALID",
            "stopped_at": "B1",
            "generated_slots": [],
            "issues": plan.findings["issues"],
        }
    document = deepcopy(plan.blueprint)
    generated = []
    concept = plan.concept
    legal = stage_b_mechanic_intent_contract(concept)
    combinations = stage_b_intent_combinations(legal)
    for slot in ALL_SKILL_SLOTS:
        planned = document["skills"][slot]
        if planned["status"] == "NO_SKILL":
            continue
        rules = {
            **legal,
            "combinations": [row for row in combinations if slot in row["slots"]],
        }
        request = {
            "planned_skill": planned,
            "states": document["states"],
            "core_mechanic": plan.findings["core_mechanic"],
            "player_decision": plan.findings["player_decision"],
            "dependencies": plan.findings["dependency_edges"],
            "mechanic_contract": rules,
            "response_contract": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
            "conditioned_damage_contract": conditioned_damage_runtime_contract(),
        }
        generated.append(slot)
        reply = generate_slot(slot, deepcopy(request))
        try:
            fragment = CombatAuthoringSkillIntentIRV1.model_validate(reply)
        except ValidationError as error:
            return {
                "status": "INVALID",
                "stopped_at": "B2",
                "generated_slots": generated,
                "failed_slot": slot,
                "issues": _diagnostics(error, reply),
            }
        skill = fragment.skill.model_dump(mode="json")
        if (
            fragment.slot != slot
            or fragment.state_definitions
            or not _keeps_blueprint(skill, planned)
        ):
            difference = _issue(
                f"skills.{slot}",
                "PLANNED_BINDING_CHANGED",
                "Keep planned bindings and Runtime GAPs. New shared or timing-dependent effects need planning.",
            )
            return {
                "status": "INVALID",
                "stopped_at": "B2",
                "generated_slots": generated,
                "issues": [difference],
            }
        document["skills"][slot] = skill
    return {**validate_joint(concept, document), "stopped_at": "B3", "generated_slots": generated}


def replay_mahiru(snapshot: Path, store: StageResponseArtifactStore) -> dict:
    """Replay the Flash initial/Repair and Pro responses from an immutable snapshot."""
    uri = snapshot.resolve(strict=True).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        rows = {}
        for run_id in (STAGE_A_RUN, FLASH_RUN, PRO_RUN):
            row = connection.execute(
                "SELECT character_id, source_fingerprint, core_proposal_json, error_json "
                "FROM combat_skillkit_generation_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Snapshot is missing historical Run {run_id}.")
            rows[run_id] = dict(row)

    source = rows[STAGE_A_RUN]
    for run_id in (FLASH_RUN, PRO_RUN):
        for field in ("character_id", "source_fingerprint", "core_proposal_json"):
            if source[field] != rows[run_id][field]:
                raise ValueError(f"{run_id} does not match saved Stage A field {field}.")
    concept = CombatSkillKitConceptIRV2.model_validate_json(source["core_proposal_json"])
    flash = json.loads(rows[FLASH_RUN]["error_json"])["details"]
    pro = json.loads(rows[PRO_RUN]["error_json"])["details"]
    samples = (
        ("flash_initial", FLASH_RUN, flash["source_artifact_id"]),
        ("flash_repair", FLASH_RUN, flash["diagnostic_artifact_id"]),
        ("pro_initial", PRO_RUN, pro["diagnostic_artifact_id"]),
    )
    results = {}
    for label, run_id, artifact_id in samples:
        artifact = store.load(
            artifact_id, expected_run_id=run_id, preserve_expired=True, allow_expired=True
        )
        if artifact["response_contract"] != COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
            raise ValueError(
                f"Artifact {artifact_id} did not use the current Stage B intent contract."
            )
        if artifact["truncated"] or not isinstance(artifact.get("raw_response"), str):
            raise ValueError(f"Artifact {artifact_id} has no complete original response.")
        document = LiveLLMAdapter._parse_structured_object(
            artifact["raw_response"], strict_stage_b=True
        )
        plan = plan_stage_b(concept, project_blueprint(document))
        result = validate_joint(concept, document)
        result.pop("mechanics", None)
        results[label] = {
            "run_id": run_id,
            "artifact_id": artifact_id,
            "b1": plan.findings,
            "b2": "NOT_RUN_REPLAY",
            "b3_unchanged_response": result,
        }
    return {"stage_a_run": STAGE_A_RUN, "provider_calls": 0, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    replay = commands.add_parser(
        "replay", help="read true historical responses from the local Artifact store"
    )
    replay.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        help="existing SQLite Online Backup with all three Runs",
    )
    assemble = commands.add_parser(
        "assemble", help="run B1/B2/B3 using supplied offline slot fragments"
    )
    assemble.add_argument(
        "case", type=Path, help="JSON with stage_a, plan, and fragments keyed by slot"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "replay":
            output = replay_mahiru(
                args.snapshot,
                StageResponseArtifactStore.for_current_user(WindowsDPAPISecretProtector()),
            )
        else:
            case = json.loads(args.case.read_text(encoding="utf-8"))
            plan = plan_stage_b(
                CombatSkillKitConceptIRV2.model_validate(case["stage_a"]), case["plan"]
            )
            result = generate_slots(plan, lambda slot, _: case["fragments"][slot])
            if "mechanics" in result:
                result["mechanics"] = result["mechanics"].model_dump(mode="json")
            output = {"b1": plan.findings, "result": result, "provider_calls": 0}
    except (ModelMalformedResponseError, StageResponseArtifactError) as error:
        parser.exit(2, f"Artifact replay failed with {error.reason_code}.\n")
    except (OSError, sqlite3.Error, ValidationError, ValueError, KeyError) as error:
        parser.exit(2, f"Offline case is unavailable or invalid ({type(error).__name__}).\n")
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
