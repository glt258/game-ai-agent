"""Public synthetic world for Combat tests; never copies packaged or user Canon."""
from __future__ import annotations

from pathlib import Path

import yaml

LEVEL_KEYS = (
    "normal_attack_1", "normal_attack_2", "normal_attack_3", "e_direct", "q_direct",
    "passive_q_followup", "q_afterglow_followup", "support_entry", "c6_followup",
)

SYNTHETIC_COMBAT_VOCABULARY = {
    "schema_version": "combat-vocabulary/0.6.2-A",
    "domains": {
        "combat_role": [
            {"id": "control", "description": "Restricts enemy actions.", "aliases": ["控场"]},
            {"id": "defense", "description": "Mitigates incoming threat.", "aliases": ["坦克", "防御", "承伤"]},
            {"id": "healer", "description": "Restores ally survivability.", "aliases": ["治疗", "奶妈"]},
            {"id": "main_dps", "description": "Primary field damage role.", "aliases": ["主C", "主输出", "核心输出"]},
            {"id": "sub_dps", "description": "Damage with limited field time.", "aliases": ["副C", "副输出", "off_field_dps"]},
            {"id": "support", "description": "Enables or improves allies.", "aliases": ["辅助", "增益"]},
        ],
        "damage_pattern": [
            {"id": "burst", "description": "Concentrates damage in a short window.", "aliases": ["爆发", "高爆发", "爆发型", "爆发输出"]},
            {"id": "execute", "description": "Pays off against weakened targets.", "aliases": ["斩杀"]},
            {"id": "reaction_based", "description": "Depends on a reaction condition.", "aliases": ["反应伤害"]},
            {"id": "summon", "description": "Uses a summoned entity.", "aliases": ["召唤"]},
            {"id": "sustained", "description": "Deals damage over an extended interval.", "aliases": ["持续"]},
        ],
        "mechanic": [
            {"id": "area_effect", "description": "Affects multiple entities.", "aliases": ["范围"]},
            {"id": "buff", "description": "Improves an ally.", "aliases": ["增益机制"]},
            {"id": "charge", "description": "Requires charging before use.", "aliases": ["蓄力"]},
            {"id": "combo", "description": "Rewards an action sequence.", "aliases": ["连招"]},
            {"id": "control", "description": "Restricts or redirects a target.", "aliases": ["控制"]},
            {"id": "healing", "description": "Restores survivability.", "aliases": ["治疗机制"]},
            {"id": "reaction_trigger", "description": "Enables a reaction condition.", "aliases": ["反应触发"]},
            {"id": "resource_management", "description": "Builds or spends a resource.", "aliases": ["资源管理"]},
            {"id": "shield", "description": "Absorbs incoming damage.", "aliases": ["护盾"]},
            {"id": "summon", "description": "Creates a combat entity.", "aliases": ["召唤物"]},
        ],
        "team_position": [
            {"id": "buffer", "description": "Improves ally performance.", "aliases": ["增益位"]},
            {"id": "enabler", "description": "Creates conditions for ally payoffs.", "aliases": ["反应位"]},
            {"id": "quick_swap", "description": "Provides value with brief field time.", "aliases": ["速切"]},
            {"id": "selfish_carry", "description": "Requires substantial field time.", "aliases": ["主站场"]},
        ],
    },
}

def _native_profile(*, role: str, element: str, profession: str, axis: bool = False) -> dict:
    normal = {
        "id": f"{role}_normal",
        "name": "三段普攻",
        "hits": [
            {"id": "one", "multiplier_key": "normal_attack_1"},
            {"id": "two", "multiplier_key": "normal_attack_2"},
            {"id": "three", "multiplier_key": "normal_attack_3"},
        ],
    }
    passive = {
        "id": f"{role}_passive",
        "name": "衔接被动",
        "status_name": "衔接",
        "status_duration_seconds": 5,
        "created_by": "E合法命中",
        "next_e": "消费已有状态并获得额外支援条。",
        "next_q": "消费状态并追加一次伤害。",
        "one_status_one_consumption": True,
    }
    e = {
        "id": f"{role}_e",
        "name": "突进",
        "slot": "E",
        "charges": {
            "maximum": 2,
            "initial": 2,
            "recovery_seconds_per_charge": 10,
            "recovery_order": "sequential",
        },
        "action_time_seconds": 0.35,
        "multiplier_key": "e_direct",
        "support_meter_gain_per_legal_direct_hit": 30,
        "extra_support_meter_when_consuming_seam": 10,
        "valid_targets": "普通敌人或合法机制目标",
        "each_charge_use_is_a_distinct_legal_action": True,
    }
    if axis:
        e["target_mark"] = {
            "name": "排轴标记",
            "duration_seconds": 10,
            "maximum_marked_targets": 1,
            "created_only_after_legal_direct_hit": True,
        }
    q = {
        "id": f"{role}_q",
        "name": "收束",
        "slot": "Q",
        "cooldown_seconds": 12,
        "personal_resource_cost": 0,
        "multiplier_key": "q_direct",
        "afterglow": {
            "duration_seconds": 6,
            "maximum_followups": 1,
            "multiplier_key": "q_afterglow_followup",
            "no_recursive_followup": True,
            "support_meter_gain": 0,
        },
    }
    if axis:
        q.update(
            {
                "valid_e_mark_converts_to_full_axis": True,
                "full_axis_target": "E_marked_target",
                "tap": {
                    "mode": "抢轴",
                    "action_time_seconds": 0.55,
                    "axis_duration_seconds": 6.5,
                    "first_beat_damage_bonus_key": "quick_first",
                    "second_beat_damage_bonus_key": "quick_second",
                    "maximum_gap_after_first_beat_seconds": 4,
                },
                "hold": {
                    "mode": "稳轴",
                    "action_time_seconds": 0.9,
                    "axis_duration_seconds": 10.5,
                    "first_beat_damage_bonus_key": "steady_first",
                    "second_beat_damage_bonus_key": "steady_second",
                    "maximum_gap_after_first_beat_seconds": 7,
                },
                "first_beat": {"requirement": "合法动能直接命中标记目标"},
                "second_beat": {"requirement": "合法凝霜Support、E或Q命中同一目标"},
                "bonus_settlement": "第一拍、第二拍和晶裂合拍加成都进入既有伤害加成区。",
                "consumption": {"maximum_first_beats": 1, "maximum_second_beats": 1},
            }
        )
    support = {
        "id": f"{role}_support",
        "name": "接续入场",
        "slot": "Support",
        "requires_explicit_support_switch": True,
        "requires_legal_team_meter": True,
        "ordinary_switch_auto_cast": False,
        "action_time_seconds": 0.45,
        "multiplier_key": "support_entry",
        "restore_e_charges": 1,
    }
    progression = {
        "base_skill_level_min": 1,
        "base_skill_level_max": 12,
        "constellation_3_bonus_levels": 3,
        "effective_skill_level_max": 15,
        "upgradeable_skill_base_levels": {
            "normal_attack": 1,
            "passive": 1,
            "e": 1,
            "q": 1,
            "support": 1,
        },
        "damage_multiplier_percent_atk_by_effective_level": {
            level: {key: float((index + 1) * level) for index, key in enumerate(LEVEL_KEYS)}
            for level in range(1, 16)
        },
        "damage_bonus_percent_by_effective_level": {
            level: {
                "quick_first": 8.0 * level,
                "quick_second": 20.0 * level,
                "steady_first": 6.0 * level,
                "steady_second": 15.0 * level,
                "crystallize_harmony": 5.0 * level,
            }
            for level in range(1, 16)
        },
    }
    constellations = [{"id": f"C{index}", "name": f"命座{index}", "effect": "待人工审核"} for index in range(1, 7)]
    if axis:
        constellations[5]["combat_modifiers"] = {
            "axis": {
                "followup_damage": {
                    "source_multiplier_key": "q_direct",
                    "ratio": 1.0,
                    "condition": "legal_reaction_and_second_beat",
                    "maximum_triggers_per_axis": 1,
                }
            }
        }
    return {
        "element": element,
        "profession_mechanic": profession,
        "combat_role": "axis_support" if axis else role,
        "preferred_team": {"name": "测试队伍", "elements": [element]},
        "skills": {
            "normal_attack": normal,
            "passive": passive,
            "e": e,
            "q": q,
            "support": support,
            "r": {"configured": False, "input_result": "NO_SKILL", "placeholder_skill": False},
        },
        "progression": progression,
        "constellations": constellations,
        "support_meter": {
            "cap": 100,
            "normal_attack_per_legal_direct_action": 15,
            "e_legal_direct_hit": 30,
            "e_consuming_seam_bonus": 10,
            "q_legal_direct_hit": 30,
            "same_action_multi_hit_counts_once": True,
        },
    }



def build_synthetic_combat_world(root: Path) -> Path:
    """Write a bounded standalone world, with explicit synthetic identities and policies."""
    root.mkdir(parents=True, exist_ok=True)
    characters = []
    for identifier, name, role, element, profession, axis in [
        ("test_striker", "合成突击手", "main_dps", "frost", "assault", False),
        ("test_support", "合成节奏师", "support", "frost", "amplifier", True),
        ("test_vanguard", "合成领队", "sub_dps", "kinetic", "coordinator", False),
    ]:
        characters.append({
            "id": identifier, "name": {"display_name": name},
            "identity": {"faction_id": "test_guild", "public": "synthetic researcher"},
            "basic_profile": {"occupation": "合成测试员"},
            "personality": {"surface_traits": ["善于观察"], "underlying_traits": ["保持好奇"]},
            "life": {"hobbies": ["整理地图"], "social_connections": ["测试队友"]},
            "ability": {"confirmed_direction": "有限的战斗支援"},
            "weapon_design": {**{key: "合成测试媒介" for key in (
                "name", "form", "category", "operation", "combat_expression",
                "special_properties", "character_connection", "limitations")}, "design_status": "CONFIRMED"},
            "combat": _native_profile(role=role, element=element, profession=profession, axis=axis),
        })
    protagonist = {"id": "player_defined_protagonist", "title": "测试旅人",
        "identity": {"default_names": {"male": "测试甲", "female": "测试乙"}},
        "combat_profile": _native_profile(role="sub_dps", element="kinetic", profession="coordinator")}
    documents = {
        "characters/characters.yaml": {"version": "synthetic-1", "characters": characters},
        "characters/player_protagonist.yaml": protagonist,
        "factions/factions.yaml": {"factions": [{"id": "test_guild", "name": "合成研究会"}]},
        "lore/lore.yaml": {"lore": [{"id": "test_lore", "name": "合成观察规则", "statement": "仅为测试而存在。", "sensitivity": "public"}]},
        "knowledge/knowledge_rules.yaml": {"rules": [], "vocabulary": {}},
        "knowledge/condition_scopes.yaml": {"bindings": []},
        "knowledge/authorizations.yaml": {"version": "0.1", "authorizations": []},
        "projects/projects.yaml": {"version": "0.1", "projects": []},
        "cases/cases.yaml": {"version": "0.1", "cases": []},
        "incidents/incidents.yaml": {"version": "0.1", "incidents": []},
        "stories/story_canon.yaml": {"version": "0.1", "stories": []},
        "stories/story_definitions.yaml": {"version": "0.1", "story_definitions": []},
        "locations/cities.yaml": {"cities": []},
    }
    for relative, document in documents.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8")
    (root / "reference_corpus/characters").mkdir(parents=True, exist_ok=True)
    (root / "reference_corpus/combat_vocabulary.yaml").write_text(
        yaml.safe_dump(SYNTHETIC_COMBAT_VOCABULARY, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    (root / "canon").mkdir(exist_ok=True)
    (root / "canon/world_bible.md").write_text(
        "# Synthetic test world\nCharacters and organizations here are test fixtures only.\n"
        "## 15. 创作规范：底层规则严格，局部表现自由\n"
        "- **ID：** `AUTHORING-GUIDELINE-001`\n"
        "- **分类：** `AUTHORING_GUIDELINE`\n"
        "Use only the explicitly supplied synthetic facts.\n"
        "## World Scope / Geographic Scope\nSynthetic fixtures only.\n",
        encoding="utf-8",
    )
    return root
