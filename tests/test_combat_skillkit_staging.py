from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from character_intelligence.combat_skillkit_staging import (
    COMBAT_SKILLKIT_CORE_PROPOSAL_V1,
    COMBAT_SKILLKIT_NUMERIC_PROPOSAL_V1,
    CombatSkillKitCompilationError,
    CombatSkillKitCoreProposalV1,
    CombatSkillKitNumericProposalV1,
    compile_combat_skillkit_v2,
)
from character_intelligence.combat_skillkit_v2 import (
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_SLOTS_WITH_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
)

CHARACTER_ID = "test_striker"
SLOTS = ("basic_attack", "passive", "e", "q", "support", "r")


def _core_payload() -> dict:
    skills = {}
    numeric_parameters = []
    for slot in SLOTS:
        if slot == "r":
            skills[slot] = {"status": "NO_SKILL"}
            continue
        key = f"{slot}_damage"
        skills[slot] = {
            "status": "DEFINED",
            "name": f"合成突击手{slot}技能",
            "description": f"{slot} 的完整机制描述。",
            "input_type": "direct_action",
            "effects": [{
                "effect_id": f"mahiru_{slot}_hit",
                "event": "direct_hit",
                "operation": "deal_damage",
                "target": "enemy",
                "amount": None,
                "unit": "percent_atk",
                "source": {
                    "actor_id": CHARACTER_ID,
                    "owner_actor_id": CHARACTER_ID,
                    "target_id": "enemy_primary",
                    "source_action_id": None,
                    "source_skill_id": slot,
                    "cause_damage_id": None,
                },
                "once_per_action": True,
                "details": {"multiplier_key": key, "mechanic": f"{slot} 机制"},
            }],
        }
    for slot, cooldown, charges in (("e", 9, 2), ("q", 12, None)):
        numeric_parameters.append({
            "parameter_id": f"param_{slot}_cooldown",
            "target_kind": "skill",
            "target_id": slot,
            "field_name": "cooldown_seconds",
            "unit": "seconds",
            "purpose": f"{slot} 冷却时间",
        })
        if charges is not None:
            numeric_parameters.append({
                "parameter_id": "param_e_charges",
                "target_kind": "skill",
                "target_id": "e",
                "field_name": "charges",
                "unit": "charges",
                "purpose": "E 充能次数",
            })
    return {
        "schema_version": COMBAT_SKILLKIT_CORE_PROPOSAL_V1,
        "core_mechanic": "合成突击手通过短窗口内的凝霜攻击建立晶裂协同，再兑现强化输出。",
        "combat_identity": {
            "element": "frost",
            "combat_profession": "assault",
            "team_role": "main_dps",
        },
        "skills": skills,
        "resources": [],
        "states": [],
        "triggers": [],
        "timelines": [],
        "team_synergy": {
            "core_loop": "普通攻击 → E → Q → 支援切换",
            "partners": ["player_defined_protagonist", "test_support"],
        },
        "numeric_parameters": numeric_parameters,
    }


def _numeric_payload(core: CombatSkillKitCoreProposalV1) -> dict:
    multipliers = {
        f"{slot}_damage": Decimal("100.05") if slot == "basic_attack" else Decimal("80")
        for slot in SLOTS
        if slot != "r"
    }
    values = {
        item.parameter_id: (
            Decimal("12") if "q_" in item.parameter_id else Decimal("9")
        )
        for item in core.numeric_parameters
    }
    values["param_e_charges"] = Decimal("2")
    return {
        "schema_version": COMBAT_SKILLKIT_NUMERIC_PROPOSAL_V1,
        "parameter_values": values,
        "level_one_multipliers": multipliers,
        "growth_factors": [Decimal("1") + Decimal(index) / Decimal("10") for index in range(15)],
        "constellations": [
            {
                "id": f"C{index}",
                "name": f"命座{index}",
                "effect": "" if index == 3 else f"第 {index} 命座的待审核效果。",
                "progression_modifiers": {},
            }
            for index in range(1, 7)
        ],
        "normal_rotation": ["basic_attack", "e", "q"],
        "advanced_rotation": ["support_switch", "e", "q"],
    }


def _base_kit() -> dict:
    return {
        "character_id": CHARACTER_ID,
        "display_name": "合成突击手",
        "design_version": "2.0.0",
        "source_world": "local_canon",
        "source_fingerprint": "fingerprint-v1",
        "skills": {"r": {"status": "NO_SKILL"}},
        "level_scaling": {"existing_profile": "preserved"},
    }


def test_core_proposal_requires_mechanics_for_all_five_required_slots() -> None:
    payload = _core_payload()
    payload["skills"]["passive"]["effects"] = []

    with pytest.raises(ValidationError):
        CombatSkillKitCoreProposalV1.model_validate(payload)


def test_stage_b_program_builds_c3_effect_and_progression_rule() -> None:
    core = CombatSkillKitCoreProposalV1.model_validate(_core_payload())
    numeric = _numeric_payload(core)
    numeric["constellations"][2]["effect"] = "模型临时尝试了另一种效果"
    numeric["constellations"][2]["progression_modifiers"] = {
        "skill_level_bonus": 99,
    }

    proposal = CombatSkillKitNumericProposalV1.model_validate(numeric)
    kit = compile_combat_skillkit_v2(core, proposal, base_kit=_base_kit())
    c3 = kit.constellations[2]
    assert c3["effect"] == CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    assert c3["progression_modifiers"] == {
        "skill_level_bonus": 3,
        "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R),
    }


def test_stage_b_program_includes_r_only_when_configured() -> None:
    core_payload = _core_payload()
    core_payload["skills"]["r"] = {
        "status": "DEFINED",
        "name": "R 技能",
        "description": "已配置的 R 技能槽。",
        "input_type": "direct_action",
    }
    core = CombatSkillKitCoreProposalV1.model_validate(core_payload)
    numeric = CombatSkillKitNumericProposalV1.model_validate(_numeric_payload(core))

    kit = compile_combat_skillkit_v2(core, numeric, base_kit=_base_kit())

    assert kit.constellations[2]["effect"] == CONSTELLATION_3_FIXED_EFFECT_WITH_R
    assert kit.constellations[2]["progression_modifiers"]["skill_slots"] == list(
        CONSTELLATION_3_SKILL_SLOTS_WITH_R
    )


def test_stage_b_does_not_allow_skill_level_rules_on_c5() -> None:
    core = CombatSkillKitCoreProposalV1.model_validate(_core_payload())
    numeric = _numeric_payload(core)
    numeric["constellations"][4]["progression_modifiers"] = {
        "skill_level_bonus": 3,
    }

    with pytest.raises(ValidationError):
        CombatSkillKitNumericProposalV1.model_validate(numeric)


def test_compiler_expands_all_damage_curves_and_rounds_half_up() -> None:
    core = CombatSkillKitCoreProposalV1.model_validate(_core_payload())
    numeric = CombatSkillKitNumericProposalV1.model_validate(_numeric_payload(core))

    kit = compile_combat_skillkit_v2(core, numeric, base_kit=_base_kit())

    assert kit.combat_identity.team_role == "main_dps"
    assert kit.skills["e"].charges == 2
    assert kit.skills["e"].cooldown_seconds == 9
    assert kit.skills["r"].status == "NO_SKILL"
    assert kit.skills["basic_attack"].level_scaling["basic_attack_damage"][0] == 100.1
    assert kit.skills["basic_attack"].level_scaling["basic_attack_damage"][14] == 240.1
    assert all(
        len(curve) == 15
        for skill in kit.skills.values()
        for curve in skill.level_scaling.values()
    )
    assert len(kit.constellations) == 6
    assert kit.constellations[2]["progression_modifiers"]["skill_level_bonus"] == 3
    assert kit.constellations[2]["effect"] == CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    assert kit.constellations[2]["progression_modifiers"]["skill_slots"] == list(
        CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
    )
    assert kit.team_synergy["rotation_variants"]["normal"] == ["basic_attack", "e", "q"]
    assert kit.level_scaling["existing_profile"] == "preserved"
    assert kit.level_scaling["growth_profile"]["factors"][0] == 1.0
    assert kit.level_scaling["growth_profile"]["factors"][-1] == 2.4


def test_compiler_rejects_missing_numeric_parameter_without_filling_it() -> None:
    core = CombatSkillKitCoreProposalV1.model_validate(_core_payload())
    numeric_payload = _numeric_payload(core)
    numeric_payload["parameter_values"].pop("param_e_charges")
    numeric = CombatSkillKitNumericProposalV1.model_validate(numeric_payload)

    with pytest.raises(CombatSkillKitCompilationError) as caught:
        compile_combat_skillkit_v2(core, numeric, base_kit=_base_kit())

    assert caught.value.reason_code == "STAGE_B_NUMERIC_INPUT_SET_MISMATCH"
    assert "parameter_values.param_e_charges" in caught.value.field_paths
