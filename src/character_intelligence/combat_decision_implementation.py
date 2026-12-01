"""Check whether a Concept's player decision is actually implemented by its Skill IR.

WHY this module exists: the Concept-level transfer check can only prove that a
decision is *referenced*. It cannot tell the difference between

* a concept whose interception branch became a real ``interrupt`` action on an
  ally target, and
* a concept that says "intercept for your teammate" while the generated skills
  only deal damage to enemies.

Both look structurally fine one level up. This module compares the decision
against what the Skill IR actually declares, so that difference becomes visible
without anyone having to read two documents side by side.

What it deliberately does not do
--------------------------------
Space, timing and collision resolution need a real frame loop. When a check
would require one, the result is RUNTIME_GAP rather than a guess. Keyword
counting is never used: every finding is anchored to a declared structure
(skill slot, action kind, target, mode condition), never to prose.
"""

from __future__ import annotations

from typing import Any, Mapping

DECISION_IMPLEMENTATION_SCHEMA = "combat_decision_implementation/1"

# Everything the concept contract can name as an executable branch.
_SLOT_ACTIONS = frozenset(
    {
        "basic_attack",
        "passive",
        "e",
        "q",
        "support",
        "r",
        "crystal_break",
        "partner_attack",
        "support_switch",
    }
)

# Targets that mean "the effect reaches someone other than the enemy".
_ALLY_TARGETS = frozenset({"self", "ally", "next_ally", "team", "partner"})
# Reaching a teammate specifically: "self" alone does not count as protecting anyone.
_OTHER_TARGETS = frozenset({"ally", "next_ally", "team", "partner"})

# Branches a player picks in order to help someone else.
_SUPPORT_BRANCHES = frozenset({"support", "partner_attack", "support_switch"})

IMPLEMENTED = "IMPLEMENTED"
NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
RUNTIME_GAP = "RUNTIME_GAP"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


def assess_decision_implementation(
    concept: Any,
    skill_ir: Any | None,
) -> dict[str, Any]:
    """Compare one concept's decision against the skills it produced.

    ``concept`` is a ``CombatSkillKitConceptIRV2`` (or dumped dict).
    ``skill_ir`` is a ``CombatSkillKitMechanicIRV2`` (or dumped dict), or None
    when the run never reached Stage B.
    """

    concept_doc = _as_mapping(concept)
    decision = concept_doc.get("player_decision")

    if decision is None:
        return _result(
            INSUFFICIENT_EVIDENCE,
            "concept has no player_decision; nothing to implement",
        )
    if skill_ir is None:
        return _result(
            INSUFFICIENT_EVIDENCE,
            "no Skill IR was produced for this concept",
        )

    skill_doc = _as_mapping(skill_ir)
    skills = skill_doc.get("skills") or {}
    if not isinstance(skills, Mapping) or not skills:
        return _result(INSUFFICIENT_EVIDENCE, "Skill IR declares no skills")

    alternatives = list(decision.get("alternatives") or [])
    findings: list[dict[str, Any]] = []

    # 1. Every branch the player can pick must exist as a designed skill slot.
    branches: list[dict[str, Any]] = []
    for item in alternatives:
        action = str(item.get("action") or "").strip()
        skill = skills.get(action) if action in _SLOT_ACTIONS else None
        defined = bool(skill) and str(skill.get("status") or "") == "DEFINED"
        branches.append(
            {
                "action": action,
                "skill_defined": defined,
                "action_kinds": _action_kinds(skill),
            }
        )
        findings.append(
            _finding(
                "decision_branch_has_designed_skill",
                defined,
                f"branch «{action}» has no DEFINED skill" if not defined else "ok",
            )
        )

    # 2. At least one branch must carry a real effect. A branch that exists but
    #    does nothing is the "concept promised, IR ignored" case.
    has_effect = any(branch["action_kinds"] for branch in branches)
    findings.append(
        _finding(
            "at_least_one_branch_has_an_effect",
            has_effect,
            "no branch declares any action; declared kinds are also not proof of a resolved effect" if not has_effect else "ok",
        )
    )

    # 3. Protective / supportive decisions must reach a non-enemy target.
    team = concept_doc.get("team_synergy") or {}
    partner_ids = [str(item) for item in (team.get("partner_ids") or [])]
    if partner_ids:
        ally_targets = _ally_targets(skills)
        findings.append(
            _finding(
                "team_decision_targets_an_ally",
                bool(ally_targets & _OTHER_TARGETS),
                (
                    "concept names partners but no skill targets an ally/team/partner"
                    if not ally_targets
                    else f"ally-facing targets: {sorted(ally_targets)}"
                ),
            )
        )

    # 3b. A branch the player picks *to help someone* must actually reach them.
    #     This is the structural form of "concept said protect, IR only hurt the
    #     enemy" — it never inspects prose.
    for branch in branches:
        if branch["action"] not in _SUPPORT_BRANCHES or not branch["skill_defined"]:
            continue
        targets = _skill_targets(skills.get(branch["action"]))
        findings.append(
            _finding(
                "support_branch_targets_an_ally",
                bool(targets & _OTHER_TARGETS),
                (
                    f"branch «{branch['action']}» declares no ally-facing target "
                    f"(targets: {sorted(targets) or 'none'}); a target alone does not "
                    f"prove a protective effect"
                    if not (targets & _OTHER_TARGETS)
                    else f"branch «{branch['action']}» reaches {sorted(targets & _ALLY_TARGETS)}"
                ),
            )
        )

    # 4. Failure handling. A concept that names a failure case must express it as
    #    a mode condition or a program branch; RNG-free text alone is not enough.
    failure_case = str(decision.get("failure_case") or "").strip()
    if failure_case:
        has_condition = _has_any_mode_condition(skills) or bool(
            skill_doc.get("mechanic_program")
        )
        findings.append(
            _finding(
                "failure_case_has_a_branch",
                has_condition,
                (
                    "failure_case declared but no mode condition or mechanic program exists (a condition existing is likewise not proof it is executable)"
                    if not has_condition
                    else "ok"
                ),
            )
        )

    # 5. Opportunity cost is the heart of the decision, and the Skill IR has no
    #    field that can express "you give this up". Report it as a capability gap
    #    instead of silently passing.
    findings.append(
        {
            "check": "opportunity_cost_is_expressible",
            "status": "GAP",
            "detail": (
                "Skill IR has no opportunity-cost construct; the cost of a branch "
                "can only be inferred from activation cost or rotating away from "
                "another action, which requires a frame loop to confirm"
            ),
        }
    )

    # 6. Whether Mechanic Verification can even run on this IR. The program is
    #    optional, so its absence is a capability gap, not an implementation
    #    failure — otherwise every simple design would be punished for it.
    program = skill_doc.get("mechanic_program")
    findings.append(
        {
            "check": "mechanic_program_present",
            "status": "PASS" if program else "GAP",
            "detail": (
                "ok"
                if program
                else "no mechanic_program; feature declarations cannot be verified. A program that `exists` is still not a program that `passed` verification"
            ),
        }
    )

    failed = [item for item in findings if item["status"] == "FAIL"]
    gaps = [item for item in findings if item["status"] == "GAP"]

    if failed:
        status = NOT_IMPLEMENTED
        reason = "; ".join(item["detail"] for item in failed)
    else:
        # A capability gap does not undo a structure that is genuinely present.
        # It is reported alongside so nobody mistakes "implemented" for "playable
        # today": the effect still needs a frame loop the engine does not have.
        status = IMPLEMENTED
        reason = (
            "every checked relationship is present in the Skill IR"
            if not gaps
            else "structure present; " + "; ".join(item["detail"] for item in gaps)
        )

    return {
        "schema_version": DECISION_IMPLEMENTATION_SCHEMA,
        "status": status,
        "reason": reason,
        # Explicit evidence boundary. Without this, "IMPLEMENTED" reads as "the
        # player will feel the cost", which is not something this module can know.
        "evidence_scope": {
            "level": "skill_ir_declarations",
            "compares": "declared slots, action kinds, targets, mode conditions",
            "does_not_prove": [
                "that a protective effect actually applies",
                "that a declared condition is executable",
                "that a mechanic passed Mechanic Verification",
                "that the player experiences the intended opportunity cost",
            ],
            "runtime_gaps": [item["check"] for item in gaps],
        },
        "checks": findings,
        "missing": [item["check"] for item in failed],
        "gaps": [item["check"] for item in gaps],
        "branches": branches,
    }


def _result(status: str, reason: str) -> dict[str, Any]:
    return {
        "schema_version": DECISION_IMPLEMENTATION_SCHEMA,
        "status": status,
        "reason": reason,
        "evidence_scope": {
            "level": "no_evidence",
            "compares": "nothing",
            "does_not_prove": ["any implementation claim"],
            "runtime_gaps": [],
        },
        "checks": [],
        "missing": [],
        "gaps": [],
        "branches": [],
    }


def _finding(name: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"check": name, "status": "PASS" if ok else "FAIL", "detail": detail}


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    raise TypeError("expected a mapping or a model exposing model_dump()")


def _skill_actions(skill: Any) -> list[Mapping[str, Any]]:
    if not isinstance(skill, Mapping):
        return []
    actions = list(skill.get("actions") or [])
    for mode in skill.get("modes") or []:
        if isinstance(mode, Mapping):
            actions.extend(mode.get("actions") or [])
    return [item for item in actions if isinstance(item, Mapping)]


def _action_kinds(skill: Any) -> list[str]:
    return [str(item.get("kind") or "") for item in _skill_actions(skill) if item.get("kind")]


def _ally_targets(skills: Mapping[str, Any]) -> set[str]:
    targets: set[str] = set()
    for skill in skills.values():
        for action in _skill_actions(skill):
            target = str(action.get("target") or "")
            if target in _ALLY_TARGETS:
                targets.add(target)
    return targets


def _skill_targets(skill: Any) -> set[str]:
    return {str(item.get("target") or "") for item in _skill_actions(skill)}


def _has_any_mode_condition(skills: Mapping[str, Any]) -> bool:
    for skill in skills.values():
        if not isinstance(skill, Mapping):
            continue
        for mode in skill.get("modes") or []:
            if isinstance(mode, Mapping) and str(mode.get("condition") or "").strip():
                return True
    return False
