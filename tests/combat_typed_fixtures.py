"""Synthetic fixtures for Typed Authoring Draft and NumericTarget contract tests.

These helpers intentionally build structures without importing project-world Canon
or reading the user's Studio database; they cover the persistence boundary itself.
"""
from __future__ import annotations

from typing import Any, Mapping

from pydantic import TypeAdapter

from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    MechanicProgramProposalV1,
    SkillMechanicIRV2,
    StateMechanicIRV2,
    bind_authoring_mechanic_program,
    bind_authoring_skill_mechanic,
    bind_authoring_typed_states,
    extract_authoring_draft,
)


def synthetic_concept(resources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return a complete isolated Stage A contract with caller-controlled resources."""
    return {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "combat_identity": {"element": "sonic", "combat_profession": "amplifier", "team_role": "support"},
        "core_mechanic": {
            "name": "分层回响", "rule": "先建立条件，再按操作结算。", "trigger": "技能输入或命中。",
            "payoff": "形成清楚的队伍收益。", "limitation": "每个条件只按声明次数兑现。",
            "mechanic_features": ["resource_tracking"],
        },
        "resources": resources or [],
        "normal_rotation": ["basic_attack", "e"],
        "advanced_rotation": ["e", "basic_attack"],
        "team_synergy": {"partner_ids": [], "trigger": "队友入场。", "effect": "获得支援。", "limitation": "仅在本轮生效。"},
        "design_tradeoffs": ["保留清楚的触发条件。"],
    }


def typed_skill(
    slot: str,
    actions: list[dict[str, Any]],
    *,
    modes: list[dict[str, Any]] | None = None,
    numeric_fields: list[str] | None = None,
) -> SkillMechanicIRV2:
    """Create one valid typed skill; callers choose concrete event and action refs."""
    needs_activation = slot in {"e", "q"}
    return SkillMechanicIRV2.model_validate({
        "status": "DEFINED", "name": f"合成{slot.upper()}", "description": "用于 Typed IR 隔离测试。",
        "input_type": "direct_action", "trigger": "用户主动输入。", "role_in_loop": "payoff",
        "activation_cost_mode": "COOLDOWN" if needs_activation else None,
        "actions": actions, "modes": modes or [],
        "numeric_fields": numeric_fields or (["cooldown_seconds"] if needs_activation else []),
    })


def bound_draft(
    *,
    resources: list[dict[str, Any]] | None = None,
    skills: Mapping[str, SkillMechanicIRV2] | None = None,
    states: list[dict[str, Any]] | None = None,
    mechanic_program: MechanicProgramProposalV1 | None = None,
    run_id: str = "synthetic_typed_run",
) -> CombatAuthoringDraftV1:
    """Build and bind a draft exactly as a validated Stage B save would."""
    concept = synthetic_concept(resources)
    typed_state_values = [TypeAdapter(StateMechanicIRV2).validate_python(item) for item in (states or [])]
    raw_skills = {slot: item.model_dump(mode="json") for slot, item in (skills or {}).items()}
    draft = extract_authoring_draft({"skills": raw_skills, "states": [item.model_dump(mode="json") for item in typed_state_values]}, run_id, core_concept=concept)
    for slot, mechanic in (skills or {}).items():
        draft.skills[slot] = bind_authoring_skill_mechanic(draft.skills[slot], mechanic)
    draft = bind_authoring_typed_states(draft, typed_state_values)
    draft = bind_authoring_mechanic_program(draft, mechanic_program)
    return draft


def typed_damage(
    trigger_text: str,
    *,
    unit: str = "percent_atk",
    event: str = "direct_hit",
    target: str = "selected_enemy",
    condition_state_id: str | None = None,
) -> dict[str, Any]:
    """Return a typed, explicitly event-bound damage action."""
    return {
        "kind": "damage", "machine_event": event, "trigger_text": trigger_text,
        "target": target, "unit": unit, "condition_state_id": condition_state_id,
    }

