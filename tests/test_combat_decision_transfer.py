"""Decision-transfer contract tests.

WHY these exist: exploration produced three genuinely different player
decisions, but the final concept kept collapsing onto one action skeleton and
nothing detected the loss. These tests pin the new contract in both directions:
a concept that keeps its decision must read as STRUCTURALLY_LINKED, and a concept that
drops it must read as INCOMPLETE for a stated structural reason — never because
a keyword happened to be missing or present.

Historical evidence is checked too, because it must report NOT_ASSESSABLE rather
than a fabricated pass or a fabricated failure.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from character_intelligence.combat_decision_transfer import (
    INCOMPLETE,
    NOT_ASSESSABLE,
    STRUCTURALLY_LINKED,
    assess_decision_transfer,
)
from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitConceptIRV2,
    PlayerDecisionIR,
)


def _concept(**overrides: object) -> dict:
    """A minimal concept that satisfies the production contract."""

    payload: dict = {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "combat_identity": {
            "element": "kinetic",
            "combat_profession": "breaker",
            "team_role": "sub_dps",
        },
        "core_mechanic": {
            "name": "拦截窗口",
            "rule": "伊斯卡在来袭攻击结算前展开护臂刃拦截，成功则转入反击。",
            "trigger": "队友即将受到可拦截攻击且自身站位允许介入。",
            "payoff": "拦截成功后被保护目标获得一次反击起点。",
            "limitation": "超出拦截能力时必须撤离，不能硬挡。",
            "mechanic_features": ["explicit_reaction", "state_lifecycle"],
        },
        "resources": [],
        "normal_rotation": ["basic_attack", "e", "basic_attack", "support"],
        "advanced_rotation": ["e", "support", "basic_attack", "q"],
        "team_synergy": {
            "partner_ids": ["char_office_001"],
            "trigger": "队友进入可拦截位置",
            "effect": "拦截后队友获得反击窗口",
            "limitation": "队友不在危险位置时不生效",
        },
        "design_tradeoffs": ["拦截成功即进入反击，代价是放弃本轮输出。"],
    }
    payload.update(overrides)
    return payload


def _decision(**overrides: object) -> dict:
    payload: dict = {
        "decision_point": "队友即将受到可拦截攻击",
        "alternatives": [
            {
                "action": "basic_attack",
                "opportunity_cost": "失去保护队友的机会",
                "consequence": "保留当前输出节奏",
            },
            {
                "action": "support",
                "opportunity_cost": "损失本轮输出并承担站位风险",
                "consequence": "成功保护队友后进入反击",
            },
        ],
        "failure_case": "超出拦截能力时必须撤离",
        "source_direction_id": "intercept_envelope",
    }
    payload.update(overrides)
    return payload


def _direction(**overrides: object) -> dict:
    payload = {
        "direction_id": "intercept_envelope",
        "team_hook": "队友需要明确自己何时进入危险位置",
        "player_decision": "是否放弃本轮输出截下攻击",
    }
    payload.update(overrides)
    return payload


# --- 1. a concept that keeps its decision -----------------------------------


def test_concept_that_keeps_its_decision_is_structurally_linked() -> None:
    result = assess_decision_transfer(_concept(player_decision=_decision()), _direction())

    assert result["status"] == STRUCTURALLY_LINKED, result["reason"]
    assert result["missing"] == []


# --- 2. the loss this task exists to detect ---------------------------------


def test_historical_concept_without_the_field_is_not_assessable() -> None:
    """Old A/B concepts predate the field. Reporting them as failures would be a
    fabricated verdict; reporting them as passes would hide the real gap."""

    result = assess_decision_transfer(_concept(), _direction())

    assert result["status"] == NOT_ASSESSABLE
    assert result["checks"] == []


def test_decision_that_no_loop_reflects_is_incomplete() -> None:
    """The player is asked to choose, but neither loop lets them do it."""

    decision = _decision(
        alternatives=[
            {"action": "r", "opportunity_cost": "放弃终极技能", "consequence": "保留能量"},
            {"action": "passive", "opportunity_cost": "放弃被动收益", "consequence": "维持站位"},
        ]
    )

    result = assess_decision_transfer(_concept(player_decision=decision), _direction())

    assert result["status"] == INCOMPLETE
    assert "rotation_reflects_a_decision_branch" in result["missing"]


def test_alternative_without_stated_cost_is_incomplete() -> None:
    decision = _decision()
    decision["alternatives"][0]["opportunity_cost"] = ""

    result = assess_decision_transfer(_concept(player_decision=decision), _direction())

    assert result["status"] == INCOMPLETE
    assert "each_alternative_states_a_cost" in result["missing"]


def test_team_hook_without_partner_is_incomplete() -> None:
    concept = _concept(
        player_decision=_decision(),
        team_synergy={
            "partner_ids": [],
            "trigger": "队友进入可拦截位置",
            "effect": "拦截后队友获得反击窗口",
            "limitation": "不生效",
        },
    )

    result = assess_decision_transfer(concept, _direction())

    assert result["status"] == INCOMPLETE
    assert "team_object_preserved" in result["missing"]


def test_source_direction_mismatch_is_incomplete() -> None:
    decision = _decision(source_direction_id="detach_return")

    result = assess_decision_transfer(_concept(player_decision=decision), _direction())

    assert result["status"] == INCOMPLETE
    assert "source_direction_traceable" in result["missing"]


def test_unknown_action_name_is_incomplete() -> None:
    """A decision branch must name a real action, not free prose."""

    decision = _decision(
        alternatives=[
            {"action": "继续输出", "opportunity_cost": "失去保护", "consequence": "保留节奏"},
            {"action": "support", "opportunity_cost": "损失输出", "consequence": "进入反击"},
        ]
    )

    result = assess_decision_transfer(_concept(player_decision=decision), _direction())

    assert result["status"] == INCOMPLETE
    assert "alternatives_map_to_known_actions" in result["missing"]


# --- 3. the schema itself ---------------------------------------------------


@pytest.mark.parametrize("count", [1, 4])
def test_decision_requires_between_two_and_three_alternatives(count: int) -> None:
    alternatives = [
        {"action": f"branch_{index}", "opportunity_cost": "c", "consequence": "k"}
        for index in range(count)
    ]

    with pytest.raises(ValidationError):
        PlayerDecisionIR(
            decision_point="p", alternatives=alternatives, failure_case="f"
        )


def test_duplicate_alternative_actions_are_rejected() -> None:
    with pytest.raises(ValidationError) as captured:
        PlayerDecisionIR(
            decision_point="p",
            alternatives=[
                {"action": "e", "opportunity_cost": "a", "consequence": "b"},
                {"action": "e", "opportunity_cost": "c", "consequence": "d"},
            ],
            failure_case="f",
        )

    assert "distinct" in str(captured.value)


def test_concept_remains_valid_without_the_optional_field() -> None:
    """Backward compatibility: every historical concept must still validate."""

    concept = CombatSkillKitConceptIRV2.model_validate(_concept())

    assert concept.player_decision is None


def test_concept_with_decision_round_trips() -> None:
    concept = CombatSkillKitConceptIRV2.model_validate(_concept(player_decision=_decision()))

    assert concept.player_decision is not None
    assert concept.player_decision.source_direction_id == "intercept_envelope"
    payload = concept.model_dump(mode="json")
    assert len(payload["player_decision"]["alternatives"]) == 2


# --- 4. real evidence from the A/B experiment -------------------------------


def test_real_a_and_b_concepts_are_not_assessable(tmp_path) -> None:
    """The two real concepts predate the field; neither may be scored."""

    evidence = tmp_path
    del evidence  # documentation only: these payloads are inlined below

    concept_a = {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "core_mechanic": {"name": "折刃归锋"},
        "normal_rotation": ["basic_attack", "e", "basic_attack", "support", "q"],
        "advanced_rotation": ["e", "basic_attack", "partner_attack"],
        "team_synergy": {"partner_ids": ["char_office_001", "char_office_002"]},
    }
    concept_b = {
        "schema_version": "combat_skillkit_concept_ir_v2",
        "core_mechanic": {"name": "受力判读·折返截断"},
        "normal_rotation": ["basic_attack", "basic_attack", "e"],
        "advanced_rotation": ["basic_attack", "e", "basic_attack", "e", "q"],
        "team_synergy": {"partner_ids": []},
    }

    direction = _direction(team_hook="队友制造可介入的碰撞方向")

    assert assess_decision_transfer(concept_a, direction)["status"] == NOT_ASSESSABLE
    assert assess_decision_transfer(concept_b, direction)["status"] == NOT_ASSESSABLE


# --- 5. end to end through the real adapter with a fake provider ------------

from collections import deque  # noqa: E402

from agents import (  # noqa: E402
    AgentPrompt,
    LiveLLMAdapter,
    NpcCharacterView,
    NpcRuntimeView,
    ProviderCompletion,
)


class _FixedProvider:
    def __init__(self, text: str) -> None:
        self._outcomes = deque([ProviderCompletion(text=text, finish_reason="stop")])

    def complete(self, **request: object) -> ProviderCompletion:
        return self._outcomes.popleft()


def test_fake_provider_produces_a_concept_whose_decision_survives() -> None:
    """The full path: provider text → adapter → concept contract → transfer check."""

    payload = _concept(player_decision=_decision())
    adapter = LiveLLMAdapter(
        _FixedProvider(json.dumps(payload, ensure_ascii=False)),
        provider="deepseek",
        model="deepseek-flash",
        sleep=lambda _: None,
    )
    prompt = AgentPrompt(
        system_contract="Return the Stage A concept JSON object.",
        character=NpcCharacterView("c", "C", "", (), (), "", "", (), "", ""),
        runtime=NpcRuntimeView("s", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id="decision",
        turn_number=1,
        response_format="combat_skillkit_concept_ir_v2",
    )

    turn = adapter.generate(prompt)
    concept = CombatSkillKitConceptIRV2.model_validate(turn.structured_output)
    result = assess_decision_transfer(concept, _direction())

    assert concept.player_decision is not None
    assert result["status"] == STRUCTURALLY_LINKED, result["reason"]


def test_fake_provider_concept_without_decision_is_flagged_not_scored() -> None:
    """The A-group shape: valid concept, no decision field, reported honestly."""

    adapter = LiveLLMAdapter(
        _FixedProvider(json.dumps(_concept(), ensure_ascii=False)),
        provider="deepseek",
        model="deepseek-flash",
        sleep=lambda _: None,
    )
    prompt = AgentPrompt(
        system_contract="Return the Stage A concept JSON object.",
        character=NpcCharacterView("c", "C", "", (), (), "", "", (), "", ""),
        runtime=NpcRuntimeView("s", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id="decision",
        turn_number=1,
        response_format="combat_skillkit_concept_ir_v2",
    )

    turn = adapter.generate(prompt)
    concept = CombatSkillKitConceptIRV2.model_validate(turn.structured_output)

    assert assess_decision_transfer(concept, _direction())["status"] == NOT_ASSESSABLE
