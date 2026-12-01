"""Structural checks that a Stage A concept kept the explored player decision.

WHY this module exists: direction exploration produced genuinely different
player decisions, but the concept contract only described how a mechanic runs.
Every final concept therefore collapsed onto the same action skeleton, and the
loss was invisible because nobody checked. This module makes the loss visible.

Scope discipline
----------------
These checks are *structural*. They answer "did the decision survive, and is the
mechanic wired to support it". They deliberately do not answer "is this fun" or
"is this creative" — those stay with human review, and turning an uncalibrated
taste judgement into a production gate would just teach authors to satisfy the
gate.

They also never match keywords. "The word 拦截 appears in the rule text" is not
evidence that the interception decision survived; the checks compare declared
structures (alternatives, rotations, partner ids) instead.
"""

from __future__ import annotations

from typing import Any, Mapping

DECISION_TRANSFER_SCHEMA = "combat_decision_transfer/1"

# Status vocabulary.
#
# WHY there is no "PRESERVED": the checks here compare declarations. Showing that
# two branches name different actions, or that one of them appears in a loop,
# proves the decision is *wired to something* — it never proves the mechanic
# actually costs the player anything. Calling that "preserved" was the same
# mistake this whole line of work exists to remove, so the strongest conclusion
# available at Concept level is STRUCTURALLY_LINKED.
#
# SEMANTIC_UNVERIFIED is reserved for a concept whose structure holds but whose
# effect cannot be checked without a Skill IR (or, beyond that, a frame loop).
#
# NOT_ASSESSABLE is a first-class result: historical concepts predate the field,
# and silently treating them as failures would be a lie.
STRUCTURALLY_LINKED = "STRUCTURALLY_LINKED"
SEMANTIC_UNVERIFIED = "SEMANTIC_UNVERIFIED"
INCOMPLETE = "INCOMPLETE"
NOT_ASSESSABLE = "NOT_ASSESSABLE"

# Kept only so previously written audit records still parse. New results never
# emit it, and nothing may treat it as a pass.
LEGACY_PRESERVED = "PRESERVED"
LEGACY_STATUSES = frozenset({LEGACY_PRESERVED})

# Every action reference the concept and rotation contracts accept.
_KNOWN_ACTIONS = frozenset(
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


def _check(name: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"check": name, "status": "PASS" if ok else "FAIL", "detail": detail}


def assess_decision_transfer(
    concept: Any,
    direction: Any | None = None,
) -> dict[str, Any]:
    """Compare one concept against the decision contract it should have inherited.

    ``concept`` is a ``CombatSkillKitConceptIRV2`` (or its dumped dict).
    ``direction`` is the explored ``MechanicDirection`` when available; without
    it, the source-direction traceability check is skipped rather than failed.
    """

    document = _as_mapping(concept)
    decision = document.get("player_decision")

    if decision is None:
        return {
            "schema_version": DECISION_TRANSFER_SCHEMA,
            "status": NOT_ASSESSABLE,
            "reason": "concept has no player_decision; nothing to compare",
            "checks": [],
            "action_relations": _relations(document),
        }

    checks: list[dict[str, Any]] = []

    decision_point = str(decision.get("decision_point") or "").strip()
    checks.append(
        _check(
            "decision_point_present",
            bool(decision_point),
            "decision_point is empty" if not decision_point else "decision_point set",
        )
    )

    alternatives = list(decision.get("alternatives") or [])
    checks.append(
        _check(
            "two_or_more_alternatives",
            len(alternatives) >= 2,
            f"{len(alternatives)} alternative(s)",
        )
    )

    actions = [str(item.get("action") or "").strip() for item in alternatives]
    costs = [str(item.get("opportunity_cost") or "").strip() for item in alternatives]
    consequences = [str(item.get("consequence") or "").strip() for item in alternatives]

    checks.append(
        _check(
            "alternatives_are_distinct",
            len(set(actions)) == len(actions) and bool(actions),
            "duplicate or empty actions" if len(set(actions)) != len(actions) else "distinct",
        )
    )
    checks.append(
        _check(
            "each_alternative_states_a_cost",
            all(costs),
            "an alternative has no opportunity_cost",
        )
    )
    checks.append(
        _check(
            "each_alternative_states_a_consequence",
            all(consequences),
            "an alternative has no consequence",
        )
    )

    # Mechanic support: the actions a player chooses between must be real actions
    # the rotation vocabulary can express. This is a structural mapping, not a
    # word search over prose.
    unmapped = [item for item in actions if item and item not in _KNOWN_ACTIONS]
    checks.append(
        _check(
            "alternatives_map_to_known_actions",
            not unmapped,
            f"unmapped actions: {unmapped}" if unmapped else "all alternatives are known actions",
        )
    )

    rotation = _rotation_actions(document)
    covered = [item for item in actions if item in rotation]
    checks.append(
        _check(
            "rotation_reflects_a_decision_branch",
            bool(covered),
            f"rotation covers {covered}" if covered else "no decision branch appears in a loop",
        )
    )

    # Team decision: when the source direction named a partner hook, the concept
    # must still name who the decision protects or works with.
    team = document.get("team_synergy") or {}
    partner_ids = [str(item) for item in (team.get("partner_ids") or [])]
    direction_had_team = bool(
        direction is not None and str(_field(direction, "team_hook") or "").strip()
    )
    checks.append(
        _check(
            "team_object_preserved",
            not direction_had_team or bool(partner_ids),
            (
                "direction named a team hook but the concept names no partner"
                if direction_had_team and not partner_ids
                else "team object present or not required"
            ),
        )
    )

    source_id = str(decision.get("source_direction_id") or "").strip()
    if direction is not None:
        expected = str(_field(direction, "direction_id") or "").strip()
        checks.append(
            _check(
                "source_direction_traceable",
                bool(source_id) and source_id == expected,
                f"source_direction_id={source_id or '<empty>'}, expected {expected}",
            )
        )

    failed = [item for item in checks if item["status"] == "FAIL"]
    return {
        "schema_version": DECISION_TRANSFER_SCHEMA,
        "status": INCOMPLETE if failed else STRUCTURALLY_LINKED,
        # Set only when the declarations line up; the effect itself still has to
        # be checked against a Skill IR before anyone may call it implemented.
        "semantic_status": None if failed else SEMANTIC_UNVERIFIED,
        "reason": (
            "declarations are linked, but no effect was verified at this level"
            if not failed
            else "; ".join(item["detail"] for item in failed)
        ),
        "checks": checks,
        "missing": [item["check"] for item in failed],
        "action_relations": _relations(document),
        "source_direction_id": source_id or None,
    }


def _field(source: Any, name: str) -> Any:
    """Read one field from either a pydantic model or a plain mapping."""

    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)


def _as_mapping(concept: Any) -> Mapping[str, Any]:
    if isinstance(concept, Mapping):
        return concept
    dump = getattr(concept, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    raise TypeError("concept must be a mapping or expose model_dump()")


def _rotation_actions(document: Mapping[str, Any]) -> set[str]:
    actions: set[str] = set()
    for key in ("normal_rotation", "advanced_rotation"):
        for item in document.get(key) or []:
            text = str(item)
            if text in _KNOWN_ACTIONS:
                actions.add(text)
    return actions


def _relations(document: Mapping[str, Any]) -> list[str]:
    core = document.get("core_mechanic") or {}
    relations = core.get("action_relations")
    return [str(item) for item in relations] if isinstance(relations, list) else []
