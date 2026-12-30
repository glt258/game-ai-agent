"""Skill IR-level checks: does the generated skill actually do what the concept promised?

WHY these six cases: the acceptance bar for this work is not "the IR gained a
field", it is "we can now catch a concept that describes a good mechanic while
the generated skills implement none of it". Each case below is one shape of that
failure, plus one shape that must NOT be punished.

No case is written against a specific character. The Ishka interception decision
appears once as a regression sample because it is the real evidence, but every
rule here is expressed in terms of slots, action kinds, targets and conditions.
"""

from __future__ import annotations

import pytest

from character_intelligence.combat_decision_implementation import (
    IMPLEMENTED,
    INSUFFICIENT_EVIDENCE,
    NOT_IMPLEMENTED,
    assess_decision_implementation,
)

# --- fixtures ---------------------------------------------------------------


def _skill(kind: str = "damage", target: str = "enemy", modes: list | None = None) -> dict:
    return {
        "status": "DEFINED",
        "name": "s",
        "description": "",
        "input_type": "direct_action",
        "trigger": "t",
        "role_in_loop": "setup",
        "activation_cost_mode": "COOLDOWN",
        "actions": [{"kind": kind, "trigger": "t", "target": target}],
        "modes": modes or [],
        "numeric_fields": [],
    }


def _skill_ir(**slot_overrides: dict) -> dict:
    slots = {
        "basic_attack": _skill(),
        "passive": _skill(kind="trigger", target="self"),
        "e": _skill(),
        "q": _skill(),
        "support": _skill(),
        "r": _skill(),
    }
    slots.update(slot_overrides)
    return {
        "schema_version": "combat_skillkit_skill_ir_v2",
        "skills": slots,
        "states": [],
        "mechanic_program": None,
    }


def _concept(**overrides: object) -> dict:
    payload: dict = {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "combat_identity": {
            "element": "kinetic",
            "combat_profession": "breaker",
            "team_role": "sub_dps",
        },
        "core_mechanic": {
            "name": "n",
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
            "partner_ids": [],
            "trigger": "t",
            "effect": "e",
            "limitation": "l",
        },
        "design_tradeoffs": ["x"],
        "player_decision": {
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
        },
    }
    payload.update(overrides)
    return payload


# --- 1. concept promises interception, skills only deal damage --------------


def test_concept_promises_protection_but_skills_only_damage_enemies() -> None:
    """The exact failure this task exists to catch."""

    result = assess_decision_implementation(_concept(), _skill_ir())

    assert result["status"] == NOT_IMPLEMENTED
    assert "support_branch_targets_an_ally" in result["missing"]


# --- 2. concept names a cost the IR cannot express --------------------------


def test_opportunity_cost_is_reported_as_a_capability_gap() -> None:
    """"Sacrifice output" has no construct in the Skill IR, and pretending it does
    would be the same mistake one level down."""

    result = assess_decision_implementation(
        _concept(),
        _skill_ir(
            support=_skill(
                kind="shield",
                target="ally",
                modes=[
                    {
                        "name": "补位",
                        "condition": "队友已受击",
                        "actions": [{"kind": "heal", "trigger": "t", "target": "ally"}],
                        "numeric_fields": [],
                    }
                ],
            )
        ),
    )

    assert result["status"] == IMPLEMENTED
    assert "opportunity_cost_is_expressible" in result["gaps"]
    assert "opportunity_cost_is_expressible" not in result["missing"]


# --- 3. concept protects a teammate, effect only hits the enemy -------------


def test_team_decision_with_enemy_only_effects_is_not_implemented() -> None:
    concept = _concept()
    concept["team_synergy"]["partner_ids"] = ["char_office_001"]

    result = assess_decision_implementation(concept, _skill_ir())

    assert result["status"] == NOT_IMPLEMENTED
    assert "team_decision_targets_an_ally" in result["missing"]


# --- 4. same skill, different timing is a real decision ---------------------


def test_same_skill_different_timing_is_implemented_through_modes() -> None:
    """A decision expressed as two modes of one skill is a legitimate design, so it
    must not be failed for lacking a second button."""

    timed_support = _skill(
        kind="shield",
        target="ally",
        modes=[
            {
                "name": "抢先",
                "condition": "敌方攻击结算前",
                "actions": [{"kind": "interrupt", "trigger": "t", "target": "enemy"}],
                "numeric_fields": [],
            },
            {
                "name": "补位",
                "condition": "队友已受击",
                "actions": [{"kind": "heal", "trigger": "t", "target": "ally"}],
                "numeric_fields": [],
            },
        ],
    )

    result = assess_decision_implementation(_concept(), _skill_ir(support=timed_support))

    assert result["status"] == IMPLEMENTED, result["reason"]
    assert result["missing"] == []


# --- 5. legal IR but the required condition branch is missing ---------------


def test_failure_case_without_any_condition_branch_is_not_implemented() -> None:
    concept = _concept()
    concept["player_decision"]["failure_case"] = "无法拦截时必须撤离"

    result = assess_decision_implementation(
        concept,
        _skill_ir(support=_skill(kind="shield", target="ally")),
    )

    assert result["status"] == NOT_IMPLEMENTED
    assert "failure_case_has_a_branch" in result["missing"]


# --- 6. a simple design must not be punished for being simple ---------------


def test_simple_design_is_not_penalised_for_having_no_resources_or_layers() -> None:
    """No partners, no states, no extra stacks — and it still passes, because the
    checks only require what the concept actually claimed."""

    simple = {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "combat_identity": {
            "element": "heat",
            "combat_profession": "assault",
            "team_role": "main_dps",
        },
        "core_mechanic": {
            "name": "蓄力斩",
            "rule": "按住更久则伤害更高",
            "trigger": "施放时",
            "payoff": "更高伤害",
            "limitation": "蓄力期间无法移动",
            "mechanic_features": ["delayed_settlement"],
        },
        "resources": [],
        "normal_rotation": ["basic_attack", "e"],
        "advanced_rotation": ["e", "q"],
        "team_synergy": {
            "partner_ids": [],
            "trigger": "无",
            "effect": "无",
            "limitation": "无",
        },
        "design_tradeoffs": ["蓄力越久收益越高但越危险"],
        "player_decision": {
            "decision_point": "蓄力到多长才放手",
            "alternatives": [
                {
                    "action": "basic_attack",
                    "opportunity_cost": "放弃高伤",
                    "consequence": "留在安全位置",
                },
                {
                    "action": "e",
                    "opportunity_cost": "放弃机动",
                    "consequence": "换取更高伤害",
                },
            ],
            "failure_case": "蓄力被打断则空放",
            "source_direction_id": "charge_window",
        },
    }
    charge_skill = _skill(
        kind="damage",
        target="enemy",
        modes=[
            {
                "name": "蓄满",
                "condition": "按住超过阈值",
                "actions": [{"kind": "damage", "trigger": "t", "target": "enemy"}],
                "numeric_fields": [],
            }
        ],
    )

    result = assess_decision_implementation(simple, _skill_ir(e=charge_skill))

    assert result["status"] == IMPLEMENTED, result["reason"]
    assert result["missing"] == []


# --- boundary: missing evidence is not a failure ---------------------------


def test_missing_skill_ir_is_insufficient_evidence_not_failure() -> None:
    assert assess_decision_implementation(_concept(), None)["status"] == INSUFFICIENT_EVIDENCE


def test_concept_without_decision_is_insufficient_evidence() -> None:
    concept = _concept()
    del concept["player_decision"]

    assert assess_decision_implementation(concept, _skill_ir())["status"] == INSUFFICIENT_EVIDENCE


def test_branch_naming_an_undefined_skill_is_not_implemented() -> None:
    ir = _skill_ir()
    ir["skills"]["support"] = {
        "status": "NO_SKILL",
        "name": None,
        "description": "",
        "input_type": None,
        "trigger": "",
        "role_in_loop": None,
        "activation_cost_mode": None,
        "actions": [],
        "modes": [],
        "numeric_fields": [],
    }

    result = assess_decision_implementation(_concept(), ir)

    assert result["status"] == NOT_IMPLEMENTED
    assert "decision_branch_has_designed_skill" in result["missing"]
