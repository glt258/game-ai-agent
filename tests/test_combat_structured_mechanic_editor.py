"""Regression tests for human-authored Typed IR in legacy authoring drafts."""

from __future__ import annotations

from pydantic import TypeAdapter

from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    SkillMechanicIRV2,
    StateMechanicIRV2,
    authoring_states_binding_fingerprint,
    extract_authoring_draft,
)
from web.services.combat_designer import _prepare_authoring_draft_mechanic_state


def test_explicit_structured_edit_binds_resource_action_and_state_source():
    """A text-only historical draft must accept only explicitly confirmed Typed IR."""

    current = CombatAuthoringDraftV1.model_validate({
        "run_id": "isolated_historical_run",
        "core_concept": {
            "schema_version": "combat_skillkit_concept_ir_v2",
            "combat_identity": {"element": "sonic", "combat_profession": "amplifier", "team_role": "support"},
            "core_mechanic": {
                "name": "分层回响", "rule": "按事件结算。", "trigger": "技能使用。",
                "payoff": "支援收益。", "limitation": "有限结算。", "mechanic_features": ["resource_tracking"],
            },
            "resources": [{
                "resource_id": "sample", "name": "采样", "purpose": "记录有效命中。",
                "gained_by_slots": ["e"], "spent_by_slots": ["q"], "accumulates": True,
            }],
            "normal_rotation": ["basic_attack", "e"],
            "advanced_rotation": ["e", "basic_attack"],
            "team_synergy": {"partner_ids": [], "trigger": "队友切入。", "effect": "衔接行动。", "limitation": "本轮有效。"},
            "design_tradeoffs": ["保留明确事件。"],
        },
        "skills": {
            "e": {
                "name": "凝霜采样", "description": "记录命中次数。", "trigger": "主动输入。",
                "actions": ["记录采样资源。"],
            },
        },
        "states": ["凝霜采样光环 · 待人工确认"],
    })
    proposed = current.model_copy(deep=True)
    mechanic = SkillMechanicIRV2.model_validate({
        "status": "DEFINED", "name": "凝霜采样", "description": "记录命中次数。",
        "input_type": "direct_action", "trigger": "主动输入。", "role_in_loop": "build",
        "activation_cost_mode": "COOLDOWN",
        "actions": [{
            "kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中后记录",
            "target": "self", "detail": "采样资源增加", "reference_id": "sample",
        }],
        "modes": [], "numeric_fields": ["cooldown_seconds"],
    })
    skill_projection = extract_authoring_draft({
        "schema_version": "combat_skillkit_skill_ir_v2",
        "skills": {"e": mechanic.model_dump(mode="json")},
    }, current.run_id).skills["e"]
    proposed.skills["e"] = proposed.skills["e"].model_copy(update={
        "name": mechanic.name,
        "description": mechanic.description,
        "trigger": skill_projection.trigger,
        "actions": skill_projection.actions,
        "required_numeric_fields": skill_projection.required_numeric_fields,
        "typed_mechanic": mechanic,
    })
    proposed.typed_states = [TypeAdapter(StateMechanicIRV2).validate_python({
        "state_id": "sample_aura", "name": "凝霜采样光环", "purpose": "命中后建立的状态标记。",
        "lifecycle": "persistent",
    })]
    proposed.states = ["sample_aura · 凝霜采样光环 · 命中后建立的状态标记。 · persistent"]

    bound = _prepare_authoring_draft_mechanic_state(
        current,
        proposed,
        {
            "structured_mechanic_slots": ["e"],
            "confirm_structured_mechanic_slots": ["e"],
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": 0, "kind": "state", "state_id": "sample_aura",
            }],
        },
    )

    assert bound.skills["e"].typed_mechanic == mechanic
    assert bound.skills["e"].mechanic_binding_fingerprint
    assert bound.typed_states is not None
    assert bound.typed_states_binding_fingerprint == authoring_states_binding_fingerprint(bound)
