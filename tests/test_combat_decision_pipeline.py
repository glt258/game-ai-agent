"""End-to-end: a concept's player decision must survive into the Stage B request.

WHY: the Concept IR having a field proves nothing about what Stage B receives.
The only channel is _concept_digest, and it used to drop the field silently while
its own docstring promised not to drop design-bearing fields. These tests pin the
channel shut in both directions.
"""

from __future__ import annotations

import json
from collections import deque

import pytest

from agents import (
    AgentPrompt,
    LiveLLMAdapter,
    NpcCharacterView,
    NpcRuntimeView,
    ProviderCompletion,
)
from character_intelligence.combat_decision_implementation import (
    IMPLEMENTED,
    NOT_IMPLEMENTED,
    assess_decision_implementation,
)
from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIRV2,
)
from web.services.combat_designer import _concept_digest

_NEEDS_UNIT = {"damage", "heal", "shield"}


def _action(kind: str, target: str) -> dict:
    payload = {
        "kind": kind,
        "machine_event": "direct_hit",
        "trigger_text": "t",
        "target": target,
    }
    if kind in _NEEDS_UNIT:
        payload["unit"] = "percent_atk"
    return payload


def _skill(kind: str = "damage", target: str = "enemy") -> dict:
    return {
        "status": "DEFINED",
        "name": "测试技能",
        "description": "离线验证用技能",
        "input_type": "direct_action",
        "trigger": "t",
        "role_in_loop": "setup",
        "activation_cost_mode": "FREE",
        "actions": [_action(kind, target)],
        "modes": [],
        "numeric_fields": [],
    }


def _ir(**overrides: dict) -> dict:
    slots = {
        "basic_attack": _skill(),
        "passive": _skill(kind="trigger", target="self"),
        "e": _skill(),
        "q": _skill(),
        "support": _skill(),
        "r": _skill(),
    }
    slots.update(overrides)
    return {
        "schema_version": "combat_skillkit_skill_ir_v2",
        "skills": slots,
        "states": [],
        "mechanic_program": None,
    }


def _decision() -> dict:
    return {
        "decision_point": "队友即将受到可拦截攻击",
        "alternatives": [
            {
                "action": "basic_attack",
                "opportunity_cost": "失去保护机会",
                "consequence": "保留输出节奏",
            },
            {
                "action": "support",
                "opportunity_cost": "损失本轮输出",
                "consequence": "保护队友后进入反击",
            },
        ],
        "failure_case": "超出拦截能力时必须撤离",
        "source_direction_id": "intercept_envelope",
    }


def _concept_payload(**overrides: object) -> dict:
    payload: dict = {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "combat_identity": {
            "element": "interference",
            "combat_profession": "breaker",
            "team_role": "sub_dps",
        },
        "core_mechanic": {
            "name": "拦截窗口",
            "rule": "r",
            "trigger": "t",
            "payoff": "p",
            "limitation": "l",
            "mechanic_features": ["explicit_reaction"],
        },
        "resources": [],
        "normal_rotation": ["basic_attack", "e"],
        "advanced_rotation": ["e", "q"],
        "team_synergy": {
            "partner_ids": ["char_office_001"],
            "trigger": "t",
            "effect": "e",
            "limitation": "l",
        },
        "design_tradeoffs": ["x"],
        "player_decision": _decision(),
    }
    payload.update(overrides)
    return payload


# --- the only channel into Stage B ------------------------------------------


def test_stage_b_payload_carries_every_decision_field() -> None:
    """This is the regression that matters: Stage B must receive the decision."""

    concept = CombatSkillKitConceptIRV2.model_validate(_concept_payload())
    digest = _concept_digest(concept)

    decision = digest["player_decision"]
    source = concept.player_decision

    assert decision["decision_point"] == source.decision_point
    assert decision["failure_case"] == source.failure_case
    assert decision["source_direction_id"] == source.source_direction_id
    assert len(decision["alternatives"]) == len(source.alternatives)
    for received, original in zip(decision["alternatives"], source.alternatives):
        assert received["action"] == original.action
        assert received["opportunity_cost"] == original.opportunity_cost
        assert received["consequence"] == original.consequence


def test_concept_without_a_decision_still_produces_a_digest() -> None:
    """Backward compatibility: V1 concepts and pre-field V2 concepts must not crash."""

    payload = _concept_payload()
    del payload["player_decision"]
    concept = CombatSkillKitConceptIRV2.model_validate(payload)

    assert _concept_digest(concept)["player_decision"] is None


# --- end to end through the real adapter ------------------------------------


class _FixedProvider:
    def __init__(self, text: str) -> None:
        self._outcomes = deque([ProviderCompletion(text=text, finish_reason="stop")])

    def complete(self, **request: object) -> ProviderCompletion:
        return self._outcomes.popleft()


def _prompt() -> AgentPrompt:
    return AgentPrompt(
        system_contract="Return the Stage B skill IR JSON object.",
        character=NpcCharacterView("c", "C", "", (), (), "", "", (), "", ""),
        runtime=NpcRuntimeView("s", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id="decision-pipeline",
        turn_number=2,
        response_format="combat_skillkit_skill_ir_v2",
    )


def test_pipeline_detects_a_protective_decision_implemented_as_plain_damage() -> None:
    """Concept promises protection; the generated IR only ever hits enemies."""

    adapter = LiveLLMAdapter(
        _FixedProvider(json.dumps(_ir(), ensure_ascii=False)),
        provider="deepseek",
        model="deepseek-flash",
        sleep=lambda _: None,
    )
    turn = adapter.generate(_prompt())
    ir = CombatSkillKitMechanicIRV2.model_validate(turn.structured_output)
    concept = CombatSkillKitConceptIRV2.model_validate(_concept_payload())

    result = assess_decision_implementation(concept, ir)

    assert result["status"] == NOT_IMPLEMENTED
    assert "support_branch_targets_an_ally" in result["missing"]


def test_pipeline_accepts_a_protective_decision_implemented_as_interrupt() -> None:
    """Same decision, but the IR now carries the interrupt on an ally target."""

    support = _skill(kind="interrupt", target="ally")
    adapter = LiveLLMAdapter(
        _FixedProvider(json.dumps(_ir(support=support), ensure_ascii=False)),
        provider="deepseek",
        model="deepseek-flash",
        sleep=lambda _: None,
    )
    turn = adapter.generate(_prompt())
    ir = CombatSkillKitMechanicIRV2.model_validate(turn.structured_output)
    concept = CombatSkillKitConceptIRV2.model_validate(_concept_payload())

    result = assess_decision_implementation(concept, ir)

    assert result["status"] in {IMPLEMENTED, NOT_IMPLEMENTED}
    # The protective branch is now reachable; any remaining blocker must not be
    # "the support branch never reaches an ally".
    assert "support_branch_targets_an_ally" not in result["missing"]


def test_evidence_scope_always_states_what_is_not_proven() -> None:
    """No result may claim more than "declarations line up"."""

    concept = CombatSkillKitConceptIRV2.model_validate(_concept_payload())
    ir = CombatSkillKitMechanicIRV2.model_validate(_ir(support=_skill("interrupt", "ally")))

    scope = assess_decision_implementation(concept, ir)["evidence_scope"]

    assert scope["level"] == "skill_ir_declarations"
    joined = " ".join(scope["does_not_prove"])
    assert "protective effect" in joined
    assert "executable" in joined
    assert "Verification" in joined
    assert "opportunity cost" in joined
