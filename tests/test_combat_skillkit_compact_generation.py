import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from agents.response_contracts import response_contract_for
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    COMBAT_SKILLKIT_CONCEPT_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_NUMERIC_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V1,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    COMPACT_OUTPUT_CHARACTER_BUDGETS,
    COMPACT_OUTPUT_TOKEN_BUDGETS,
    CombatSkillKitConceptIRV1,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIRV1,
    CombatSkillKitMechanicIRV2,
    CombatSkillKitNumericIRV1,
    CombatSkillKitNumericIRV2,
    CreativeIRValidationError,
    GrowthCurveOverrideIR,
    build_numeric_targets,
    compile_creative_ir_to_skillkit_v2,
    normalize_numeric_ir_response,
    validate_mechanics_against_concept,
    validate_numeric_ir_v2,
)
from character_intelligence.combat_skillkit_v2 import (
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_SLOTS_WITH_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
)


def test_stage_a_response_contract_is_concept_only() -> None:
    """Keep skill, numeric, constellation, and growth payloads out of Stage A."""

    contract = response_contract_for("combat_skillkit_concept_ir_v2")

    assert contract.name == "combat_skillkit_concept_ir_v2"
    assert contract.json_schema is not None
    properties = contract.json_schema["properties"]
    assert not {
        "skills",
        "numeric_parameters",
        "level_one_multipliers",
        "growth_factors",
        "constellations",
    }.intersection(properties)


def test_stage_a_identity_schema_uses_only_canonical_enums() -> None:
    """Prevent free-form identity values from passing Stage A then failing D."""

    contract = response_contract_for(COMBAT_SKILLKIT_CONCEPT_IR_V2)
    identity_ref = contract.json_schema["properties"]["combat_identity"]["$ref"]
    identity_definition = identity_ref.rsplit("/", 1)[-1]
    identity_schema = contract.json_schema["$defs"][identity_definition]
    assert identity_schema["properties"]["element"]["enum"] == [
        "kinetic", "heat", "frost", "electromagnetic", "sonic", "interference"
    ]
    assert identity_schema["properties"]["combat_profession"]["enum"] == [
        "assault", "breaker", "catalyst", "coordinator", "amplifier", "guard"
    ]

    payload = _concept_v2().model_dump(mode="python")
    payload["combat_identity"]["element"] = "ice"
    with pytest.raises(ValidationError):
        CombatSkillKitConceptIRV2.model_validate(payload)


def _concept(*, severine: bool = False) -> CombatSkillKitConceptIRV1:
    identity = (
        {"element": "frost", "combat_profession": "amplifier", "team_role": "axis_support"}
        if severine
        else {"element": "frost", "combat_profession": "assault", "team_role": "main_dps"}
    )
    return CombatSkillKitConceptIRV1.model_validate({
        "schema_version": COMBAT_SKILLKIT_CONCEPT_IR_V1,
        "combat_identity": identity,
        "core_mechanic": {
            "name": "双层霜线" if not severine else "双拍排轴",
            "rule": "先建立短时凝霜窗口，再按行动条件兑现并交接队友。",
            "trigger": "自身技能命中或队友合法直接命中。",
            "payoff": "在窗口内完成第二段动作，强化后续队伍轮转。",
            "limitation": "错过窗口或目标无效时不重复兑现。",
        },
        "resources": [] if severine else [{
            "resource_id": "frost_momentum",
            "name": "霜势",
            "purpose": "由普通攻击和 E 累积，并由 Q 消耗完成短轴爆发。",
            "gained_by_slots": ["basic_attack", "e"],
            "spent_by_slots": ["q"],
            "accumulates": True,
        }],
        "normal_rotation": ["basic_attack", "e", "q", "support"],
        "advanced_rotation": ["basic_attack", "e", "crystal_break", "q", "support", "partner_attack"],
        "team_synergy": {
            "partner_ids": ["player_defined_protagonist", "test_support"],
            "trigger": "候选晶裂协同成立时。",
            "effect": "为队友合法切入或追击创造窗口。",
            "limitation": "仅为提案设计，不宣称新增正式反应规则。",
        },
        "design_tradeoffs": ["高收益依赖短窗口判断。", "失去目标后需要重新建立节奏。"],
    })


def _action(kind: str, trigger: str, *, reference_id: str | None = None, detail: str = "") -> dict:
    action = {"kind": kind, "trigger": trigger, "target": "enemy", "detail": detail}
    if kind in {"damage", "heal", "shield"}:
        action["unit"] = "percent_atk"
    if reference_id is not None:
        action["reference_id"] = reference_id
    return action


def _skill(name: str, role: str, actions: list[dict], *, numeric_fields: list[str] | None = None,
           input_type: str = "direct_action", trigger: str = "主动使用并命中时。",
           description: str | None = None, modes: list[dict] | None = None) -> dict:
    return {
        "status": "DEFINED",
        "name": name,
        "description": description or f"{name}以明确动作推进角色核心循环。",
        "input_type": input_type,
        "trigger": trigger,
        "role_in_loop": role,
        "actions": actions,
        "modes": modes or [],
        "numeric_fields": numeric_fields or [],
    }


def _mechanics(*, severine: bool = False, has_r: bool = False) -> CombatSkillKitMechanicIRV1:
    state_records = [
        {"state_id": "frost_line", "name": "霜线", "purpose": "短时标记可供 Q 消耗。", "lifecycle": "timed"},
        {"state_id": "second_beat", "name": "第二拍资格", "purpose": "第一拍后允许一次后续攻击兑现。", "lifecycle": "event_bound", "expires_on": "下一次合法直接命中或离场。"},
    ] if not severine else [
        {"state_id": "first_beat", "name": "第一拍", "purpose": "记录 Q 第一拍及其独立窗口。", "lifecycle": "timed"},
        {"state_id": "axis_qualification", "name": "排轴资格", "purpose": "后续直接命中完成第二拍。", "lifecycle": "event_bound", "expires_on": "窗口结束或第二拍兑现。"},
        {"state_id": "handoff", "name": "交接窗口", "purpose": "允许下一名队友接续。", "lifecycle": "timed"},
    ]
    if severine:
        skills = {
            "basic_attack": _skill("闲奏", "build", [_action("damage", "direct_hit")]),
            "passive": _skill("弦外知音", "setup", [_action("state_apply", "support_entry", reference_id="handoff")], input_type="passive_trigger"),
            "e": _skill("霜落成谱", "setup", [_action("damage", "skill_hit"), _action("state_apply", "skill_hit", reference_id="first_beat")], numeric_fields=["cooldown_seconds"]),
            "q": _skill("静候开演", "payoff", [], numeric_fields=["cooldown_seconds"], modes=[
                {"name": "抢轴", "condition": "第一拍后快速进行第二拍。", "actions": [_action("damage", "first_beat"), _action("state_apply", "first_beat", reference_id="axis_qualification")], "numeric_fields": ["axis_duration_seconds", "first_beat_window_seconds", "maximum_gap_after_first_beat_seconds", "second_beat_gap_bonus_seconds"]},
                {"name": "稳轴", "condition": "延长窗口后再进行第二拍。", "actions": [_action("damage", "first_beat"), _action("state_apply", "first_beat", reference_id="axis_qualification")], "numeric_fields": ["axis_duration_seconds", "first_beat_window_seconds", "maximum_gap_after_first_beat_seconds", "second_beat_gap_bonus_seconds"]},
            ]),
            "support": _skill("如约入席", "support", [_action("team_followup", "support_entry", detail="合法支援切换入场。")], input_type="support_switch"),
            "r": _skill("终场回声", "payoff", [_action("damage", "ultimate_hit")], numeric_fields=["cooldown_seconds"], input_type="direct_action"),
        }
    else:
        skills = {
            "basic_attack": _skill("凝霜破锋", "build", [_action("damage", "direct_hit"), _action("resource_gain", "direct_hit", reference_id="frost_momentum")]),
            "passive": _skill("晶裂追势", "follow_up", [_action("state_consume", "on_crystal_break", reference_id="second_beat")], input_type="passive_trigger"),
            "e": _skill("冰棱突击", "setup", [_action("damage", "skill_hit"), _action("resource_gain", "skill_hit", reference_id="frost_momentum"), _action("state_apply", "skill_hit", reference_id="frost_line"), _action("state_apply", "skill_hit", reference_id="second_beat")], numeric_fields=["cooldown_seconds", "charges"]),
            "q": _skill("霜华终段", "payoff", [_action("damage", "skill_hit"), _action("resource_spend", "on_use", reference_id="frost_momentum"), _action("state_consume", "skill_hit", reference_id="frost_line")], numeric_fields=["cooldown_seconds"]),
            "support": _skill("协同入场", "bridge", [_action("team_followup", "support_entry")], input_type="support_switch"),
            "r": {"status": "NO_SKILL"} if not has_r else _skill("终霜", "payoff", [_action("damage", "ultimate_hit")], numeric_fields=["cooldown_seconds"]),
        }
    return CombatSkillKitMechanicIRV1.model_validate({
        "schema_version": COMBAT_SKILLKIT_SKILL_IR_V1,
        "skills": skills,
        "states": state_records,
    })


def _numeric(concept: CombatSkillKitConceptIRV1, mechanics: CombatSkillKitMechanicIRV1) -> CombatSkillKitNumericIRV2:
    severine = bool(mechanics.skills["q"].modes)
    targets = build_numeric_targets(concept, mechanics)
    values = {
        target.key: Decimal("2") if target.unit == "charges"
        else Decimal("30") if target.unit in {"percent_atk", "resource_units"}
        else Decimal("100") if target.unit == "flat"
        else Decimal("10") if "cooldown" in target.field_path or "duration" in target.field_path or "window" in target.field_path or "gap" in target.field_path or "action_time" in target.field_path or "axis_duration" in target.field_path
        else Decimal("100")
        for target in targets
    }
    q_damage_target = next((item.key for item in targets if item.key.startswith("damage_q_")), None)
    constellations = []
    for index in range(1, 7):
        constellation = {
            "id": f"C{index}",
            "name": f"霜线命座{index}",
            "effect": f"第 {index} 命座强化既有技能关系。" + ("技能等级+3。" if index == 3 else ""),
        }
        if severine and index == 1:
            constellation["q_mode_overrides"] = [{
                "mode_name": "抢轴",
                "second_beat_gap_bonus_seconds": Decimal("1"),
            }]
        if severine and index == 2:
            constellation["target_reassignment_on_invalidation"] = True
        if severine and index == 5:
            constellation["q_mode_overrides"] = [{
                "mode_name": "稳轴",
                "first_beat_window_seconds": Decimal("2"),
            }]
        if index == 6 and q_damage_target:
            constellation["axis_followup"] = {
                "source_target_id": q_damage_target,
                "ratio": Decimal("0.5"),
                "condition": "legal_reaction_and_second_beat",
                "maximum_triggers_per_axis": 1,
            }
        constellations.append(constellation)
    return CombatSkillKitNumericIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
        "values": values,
        "growth_curve_overrides": [],
        "constellations": constellations,
    })


def _concept_v2(*, severine: bool = False) -> CombatSkillKitConceptIRV2:
    payload = _concept(severine=severine).model_dump(mode="python")
    payload["schema_version"] = COMBAT_SKILLKIT_CONCEPT_IR_V2
    payload["core_mechanic"]["mechanic_features"] = (
        ["state_lifecycle", "support_axis", "two_beat_axis", "explicit_reaction"]
        if severine
        else ["resource_tracking", "state_lifecycle", "ordered_sampling", "offbeat_timing", "delayed_settlement"]
    )
    if payload["combat_identity"]["team_role"] == "axis_support":
        payload["combat_identity"]["team_role"] = "support"
    return CombatSkillKitConceptIRV2.model_validate(payload)


def _mechanics_v2(
    *, severine: bool = False, has_r: bool = False
) -> CombatSkillKitMechanicIRV2:
    payload = _mechanics(severine=severine, has_r=has_r).model_dump(mode="python")
    payload["schema_version"] = COMBAT_SKILLKIT_SKILL_IR_V2
    for slot, skill in payload["skills"].items():
        if skill["status"] == "NO_SKILL":
            continue
        skill["activation_cost_mode"] = None
        if slot in {"e", "q"}:
            if "charges" in skill["numeric_fields"]:
                skill["activation_cost_mode"] = "CHARGES"
            elif "cooldown_seconds" in skill["numeric_fields"]:
                skill["activation_cost_mode"] = "COOLDOWN"
            else:
                skill["activation_cost_mode"] = "FREE"
        for group in [skill["actions"], *(mode["actions"] for mode in skill["modes"])]:
            for action in group:
                trigger = action.pop("trigger")
                action["trigger_text"] = trigger
                if action.get("reference_id") is None:
                    action.pop("reference_id", None)
                if action.get("unit") is None:
                    action.pop("unit", None)
                if (
                    severine
                    and slot == "q"
                    and action["kind"] == "state_apply"
                    and action.get("reference_id") == "axis_qualification"
                ):
                    action["reference_id"] = "first_beat"
                action["machine_event"] = {
                    "direct_hit": "direct_hit",
                    "skill_hit": "direct_hit",
                    "ultimate_hit": "direct_hit",
                    "on_use": "on_use",
                    "support_entry": "next_actor_legal_direct_hit",
                    "first_beat": "axis_first_beat_bonus",
                    "on_crystal_break": "direct_hit",
                }.get(trigger)
                if trigger == "support_entry" and action["kind"] == "state_apply":
                    action["machine_event"] = "legal_support_switch"
                if action["kind"] == "team_followup" and slot == "support":
                    action["machine_event"] = "legal_support_switch"
                if action["kind"] == "state_apply":
                    action["state_operation"] = (
                        "create_if_marked_target_exists"
                        if slot == "q" and action["reference_id"] in {"axis_qualification", "first_beat"}
                        else "create_after_legal_hit"
                        if trigger == "support_entry"
                        else "create_after_direct_hit"
                    )
                    if action["state_operation"] == "create_if_marked_target_exists":
                        action["machine_event"] = "on_use"
                elif action["kind"] == "state_consume":
                    action["state_operation"] = "consume_on_direct_hit"
        if severine and slot == "q":
            for mode in skill["modes"]:
                if len(mode["actions"]) == 2 and mode["actions"][0]["kind"] == "damage":
                    second_beat = dict(mode["actions"][0])
                    second_beat["machine_event"] = "axis_second_beat_bonus"
                    second_beat["trigger_text"] = "合法第二拍结算增幅。"
                    mode["actions"].insert(1, second_beat)
        for state in payload["states"]:
            if state["lifecycle"] == "event_bound":
                state["expires_on"] = "next_actor_legal_direct_hit"
            else:
                state.pop("expires_on", None)
    return CombatSkillKitMechanicIRV2.model_validate(payload)


def _base_kit() -> dict:
    return {
        "character_id": "test_striker",
        "display_name": "合成突击手",
        "design_version": "2.0.0",
        "source_world": "local_canon",
        "source_fingerprint": "fingerprint-mahiru",
        "combat_identity": {"element": "unresolved", "combat_profession": "unresolved", "team_role": "unresolved"},
        "level_scaling": {},
        "_numeric_growth_curve_snapshot": {
            "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
            "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
        },
    }


def _response_size(value: dict) -> tuple[int, int]:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(encoded), len(encoded.encode("utf-8"))


def test_three_response_contracts_have_disjoint_responsibilities() -> None:
    concept_schema = response_contract_for("combat_skillkit_concept_ir_v2").json_schema
    skill_schema = response_contract_for("combat_skillkit_skill_ir_v2").json_schema
    numeric_schema = response_contract_for(COMBAT_SKILLKIT_NUMERIC_IR_V2).json_schema

    assert concept_schema and skill_schema and numeric_schema
    assert "skills" not in concept_schema["properties"]
    assert "constellations" not in concept_schema["properties"]
    assert not {"combat_identity", "core_mechanic", "constellations", "growth_anchors"}.intersection(skill_schema["properties"])
    assert not {"skills", "resources", "states", "combat_identity"}.intersection(numeric_schema["properties"])
    assert "values" in numeric_schema["properties"]
    assert "growth_curve_overrides" in numeric_schema["properties"]
    assert "growth_anchors" not in numeric_schema["properties"]


def test_complex_mahiru_ir_compiles_five_skills_r_none_six_constellations_and_curves() -> None:
    concept = _concept()
    mechanics = _mechanics()
    numeric = _numeric(concept, mechanics)
    validate_mechanics_against_concept(concept, mechanics)
    validate_numeric_ir_v2(
        numeric,
        build_numeric_targets(concept, mechanics),
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )

    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())

    assert kit.combat_identity.team_role == "main_dps"
    assert kit.skills["r"].status == "NO_SKILL"
    assert all(kit.skills[slot].effects or kit.skills[slot].resource_rules or kit.skills[slot].state_transitions for slot in ("basic_attack", "passive", "e", "q", "support"))
    assert len(kit.constellations) == 6
    assert kit.constellations[2]["progression_modifiers"]["skill_level_bonus"] == 3
    assert kit.constellations[2]["effect"] == CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    assert kit.constellations[2]["progression_modifiers"]["skill_slots"] == list(
        CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
    )
    followup = kit.constellations[5]["combat_modifiers"]["axis"]["followup_damage"]
    assert followup["source_multiplier_key"].startswith("damage_q_")
    assert kit.constellations[5]["execution_status"] == "STRUCTURED_AND_CONSUMED"
    assert len(kit.skills["q"].level_scaling["damage_q_main_0"]) == 15
    assert kit.skills["q"].level_scaling["damage_q_main_0"][-1] == 72.0
    assert kit.states[0]["duration_seconds"] == 10.0


def test_severine_double_beat_modes_and_r_compile_without_repeated_skillkit_fields() -> None:
    concept = _concept(severine=True)
    mechanics = _mechanics(severine=True, has_r=True)
    numeric = _numeric(concept, mechanics)
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())

    q = kit.skills["q"]
    assert list(q.modes) == ["抢轴", "稳轴"]
    assert q.modes["抢轴"].source_details["maximum_gap_after_first_beat_seconds"] == 10.0
    assert q.modes["稳轴"].source_details["maximum_gap_after_first_beat_seconds"] == 10.0
    assert kit.skills["r"].status == "DEFINED"
    assert kit.constellations[2]["effect"] == CONSTELLATION_3_FIXED_EFFECT_WITH_R
    assert kit.constellations[2]["progression_modifiers"]["skill_slots"] == list(
        CONSTELLATION_3_SKILL_SLOTS_WITH_R
    )
    assert len(kit.states) == 3
    assert len(kit.constellations) == 6
    assert kit.constellations[0]["combat_modifiers"]["q"]["modes"]["抢轴"]["second_beat_gap_bonus_seconds"] == 1.0
    assert kit.constellations[1]["combat_modifiers"]["axis"]["target_reassignment_on_target_invalidated"] is True
    assert kit.constellations[4]["combat_modifiers"]["q"]["modes"]["稳轴"]["first_beat_window_seconds"] == 2.0


def test_standard_growth_curve_is_reused_without_model_anchor_output() -> None:
    concept = _concept()
    mechanics = _mechanics()
    numeric = _numeric(concept, mechanics)
    targets = build_numeric_targets(concept, mechanics)

    assert numeric.growth_curve_overrides == []
    assert len([target for target in targets if target.growth_scaled]) == 3
    validate_numeric_ir_v2(
        numeric,
        targets,
        standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"],
    )

    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())

    expected_factors = [1.0 + index / 10 for index in range(15)]
    assert kit.skills["basic_attack"].level_scaling["damage_basic_attack_main_0"] == [
        round(30 * factor, 1) for factor in expected_factors
    ]
    assert kit.level_scaling["growth_profile"]["standard_curve_id"] == CANON_STANDARD_GROWTH_CURVE_ID


def test_resource_numeric_targets_use_compiled_rule_indices() -> None:
    """Typed target identity survives compaction; V1 keeps its historical paths."""
    from character_intelligence.combat_skillkit_creative_ir import numeric_action_target_id, stable_mechanic_action_id

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    targets = {item.key: item for item in build_numeric_targets(concept, mechanics)}

    numeric = _numeric(concept, mechanics)
    compiled = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    for slot in ("basic_attack", "e"):
        action = mechanics.skills[slot].actions[1]
        target_id = numeric_action_target_id(slot, "main", action)
        action_id = stable_mechanic_action_id(slot, "main", action)
        assert targets[target_id].field_path == f"skills.{slot}.mechanic_ir.main.actions.{action_id}.amount"
        assert Decimal(str(compiled.skills[slot].resource_rules[0]["amount"])) == numeric.values[target_id]
    legacy = {item.key: item for item in build_numeric_targets(_concept(), _mechanics())}
    assert legacy["resource_basic_attack_main_1"].field_path == "skills.basic_attack.resource_rules[0].amount"
    assert legacy["resource_e_main_1"].field_path == "skills.e.resource_rules[0].amount"


def test_mode_modifiers_resolve_stable_targets_and_reject_unknown_modes():
    """C1/C5 names resolve through typed mode metadata, never purpose text."""
    concept, mechanics = _concept_v2(severine=True), _mechanics_v2(severine=True)
    targets = build_numeric_targets(concept, mechanics)
    numeric = _numeric(concept, mechanics)
    curve = _base_kit()["_numeric_growth_curve_snapshot"]
    validate_numeric_ir_v2(numeric, targets, standard_growth_curve=curve)
    payload = numeric.model_dump(mode="json")
    payload["constellations"][0]["q_mode_overrides"][0]["mode_name"] = "不存在的模式"
    with pytest.raises(CreativeIRValidationError) as caught:
        validate_numeric_ir_v2(CombatSkillKitNumericIRV2.model_validate(payload), targets, standard_growth_curve=curve)
    assert "constellations.C1.q_mode_overrides[0].mode_name" in caught.value.field_paths


def test_identical_typed_actions_cannot_claim_two_distinct_numeric_identities():
    concept = _concept_v2()
    payload = _mechanics_v2().model_dump(mode="json")
    action = payload["skills"]["basic_attack"]["actions"][0]
    payload["skills"]["basic_attack"]["actions"] = [action, dict(action)]
    with pytest.raises(CreativeIRValidationError, match="NUMERIC_TARGET_COLLISION"):
        build_numeric_targets(concept, CombatSkillKitMechanicIRV2.model_validate(payload))


def test_custom_curve_targets_only_selected_damage_item_and_preserves_c3() -> None:
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    q_target = next(target.key for target in targets if target.key == "damage_q_main_0")
    payload = _numeric(concept, mechanics).model_dump(mode="python")
    payload["growth_curve_overrides"] = [{
        "curve_id": "q_special_growth",
        "target_ids": [q_target],
        "anchors": [
            {"level": 6, "factor": Decimal("1.5")},
            {"level": 12, "factor": Decimal("2.0")},
            {"level": 15, "factor": Decimal("3.0")},
        ],
    }]
    numeric = CombatSkillKitNumericIRV2.model_validate(payload)

    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())

    assert kit.skills["q"].level_scaling["damage_q_main_0"][-1] == 90.0
    assert kit.skills["basic_attack"].level_scaling["damage_basic_attack_main_0"][-1] == 72.0
    assert kit.constellations[2]["progression_modifiers"]["skill_level_bonus"] == 3
    assert kit.level_scaling["growth_profile"]["curves"][-1]["curve_id"] == "q_special_growth"


def test_custom_curve_rejects_duplicate_anchor_levels() -> None:
    with pytest.raises(ValidationError) as caught:
        GrowthCurveOverrideIR.model_validate({
            "curve_id": "invalid_growth",
            "target_ids": ["damage_q_main_0"],
            "anchors": [
                {"level": 6, "factor": "1.4"},
                {"level": 6, "factor": "1.8"},
                {"level": 15, "factor": "2.5"},
            ],
        })

    assert any(item["type"] == "value_error" for item in caught.value.errors())


def test_custom_curve_rejects_non_numeric_anchor_type() -> None:
    with pytest.raises(ValidationError) as caught:
        GrowthCurveOverrideIR.model_validate({
            "curve_id": "invalid_growth",
            "target_ids": ["damage_q_main_0"],
            "anchors": [
                {"level": 6, "factor": "one point four"},
                {"level": 12, "factor": "2.0"},
                {"level": 15, "factor": "2.5"},
            ],
        })

    assert caught.value.errors()[0]["loc"] == ("anchors", 0, "factor")


def test_unknown_growth_target_and_missing_custom_curves_fail_with_target_ids() -> None:
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    numeric = _numeric(concept, mechanics)

    with pytest.raises(CreativeIRValidationError) as missing:
        validate_numeric_ir_v2(numeric, targets, standard_growth_curve=None)
    assert missing.value.reason_code == "NUMERIC_GROWTH_CURVE_REQUIRED"
    assert len(missing.value.details["missing_growth_targets"]) == 3

    payload = numeric.model_dump(mode="python")
    payload["growth_curve_overrides"] = [{
        "curve_id": "bad_target_curve",
        "target_ids": ["damage_not_in_stage_b"],
        "anchors": [
            {"level": 6, "factor": "1.4"},
            {"level": 12, "factor": "2.0"},
            {"level": 15, "factor": "2.5"},
        ],
    }]
    invalid = CombatSkillKitNumericIRV2.model_validate(payload)
    with pytest.raises(CreativeIRValidationError) as unknown:
        validate_numeric_ir_v2(invalid, targets, standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"])
    assert unknown.value.reason_code == "NUMERIC_GROWTH_TARGET_INVALID"
    assert unknown.value.field_paths == ("growth_curve_overrides[0].target_ids[0]",)


def test_round_half_up_and_legacy_numeric_ir_compilation_remain_supported() -> None:
    concept = _concept()
    mechanics = _mechanics()
    numeric_payload = _numeric(concept, mechanics).model_dump(mode="python")
    numeric_payload["values"]["damage_basic_attack_main_0"] = Decimal("100.05")
    numeric = CombatSkillKitNumericIRV2.model_validate(numeric_payload)
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    assert kit.skills["basic_attack"].level_scaling["damage_basic_attack_main_0"][0] == 100.1

    legacy_payload = {
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V1,
        "values": numeric.values,
        "growth_anchors": {"level_1": "1", "level_6": "1.4", "level_12": "2", "level_15": "2.5"},
        "constellations": [
            {"id": f"C{index}", "name": f"legacy-{index}", "effect": "legacy text", "modifiers": []}
            for index in range(1, 7)
        ],
    }
    legacy = CombatSkillKitNumericIRV1.model_validate(legacy_payload)
    legacy_kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, legacy, base_kit=_base_kit())
    assert legacy_kit.skills["q"].level_scaling["damage_q_main_0"][-1] == 75.0


def test_numeric_v1_response_is_read_only_but_legacy_run_still_compiles() -> None:
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    legacy_payload = {
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V1,
        "values": _numeric(concept, mechanics).values,
        "growth_anchors": {"level_1": "1", "level_6": "1.4", "level_12": "2", "level_15": "2.5"},
        "constellations": [
            {"id": f"C{index}", "name": f"legacy-{index}", "effect": "legacy text", "modifiers": []}
            for index in range(1, 7)
        ],
    }

    with pytest.raises(CreativeIRValidationError) as read_only:
        normalize_numeric_ir_response(legacy_payload, targets)
    assert read_only.value.reason_code == "LEGACY_NUMERIC_IR_READ_ONLY"
    legacy = CombatSkillKitNumericIRV1.model_validate(legacy_payload)
    legacy_kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, legacy, base_kit=_base_kit())
    assert legacy_kit.skills["q"].level_scaling["damage_q_main_0"][-1] == 75.0


def test_numeric_v2_replay_removes_only_a_redundant_level_one_anchor() -> None:
    concept = _concept()
    mechanics = _mechanics()
    targets = build_numeric_targets(concept, mechanics)
    payload = _numeric(concept, mechanics).model_dump(mode="python")
    payload["growth_curve_overrides"] = [{
        "curve_id": "q_special_growth",
        "target_ids": ["damage_q_main_0"],
        "anchors": [
            {"level": 1, "factor": "1"},
            {"level": 6, "factor": "1.4"},
            {"level": 12, "factor": "2"},
            {"level": 15, "factor": "2.5"},
        ],
    }]

    normalized, operations = normalize_numeric_ir_response(payload, targets)

    assert operations == ["REMOVED_REDUNDANT_LEVEL_1_ANCHOR"]
    assert [point.level for point in normalized.growth_curve_overrides[0].anchors] == [6, 12, 15]


def test_compact_ir_fixture_sizes_have_budget_headroom() -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _numeric(concept, mechanics)
    concept_chars, concept_bytes = _response_size(concept.model_dump(mode="json"))
    skill_chars, skill_bytes = _response_size(mechanics.model_dump(mode="json"))
    numeric_chars, numeric_bytes = _response_size(numeric.model_dump(mode="json"))

    assert concept_chars < COMPACT_OUTPUT_CHARACTER_BUDGETS["core_concept"]
    assert skill_chars < COMPACT_OUTPUT_CHARACTER_BUDGETS["skill_mechanics"]
    assert numeric_chars < COMPACT_OUTPUT_CHARACTER_BUDGETS["numeric_constellations"]
    # One token per serialized character is a conservative upper bound for
    # these JSON fixtures; the real provider's usage remains separately audited.
    assert concept_chars < COMPACT_OUTPUT_TOKEN_BUDGETS["core_concept"]
    assert skill_chars < COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"]
    assert numeric_chars < COMPACT_OUTPUT_TOKEN_BUDGETS["numeric_constellations"]
    assert concept_bytes > concept_chars
    assert skill_bytes > skill_chars
    assert numeric_bytes > numeric_chars


def test_numeric_ir_schema_supports_the_proven_74_target_bound() -> None:
    constellations = [
        {"id": f"C{index}", "name": f"命座{index}", "effect": "待审核"}
        for index in range(1, 7)
    ]
    values_74 = {f"numeric_target_{index}": Decimal("1.25") for index in range(74)}
    accepted = CombatSkillKitNumericIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
        "values": values_74,
        "growth_curve_overrides": [],
        "constellations": constellations,
    })
    assert len(accepted.values) == 74

    values_75 = {**values_74, "numeric_target_74": Decimal("1.25")}
    with pytest.raises(ValidationError):
        CombatSkillKitNumericIRV2.model_validate({
            "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
            "values": values_75,
            "growth_curve_overrides": [],
            "constellations": constellations,
        })


def test_full_target_builder_compiles_74_numeric_targets_within_stage_c_cap() -> None:
    """Exercise the maximum legal target count through validation and compilation."""

    concept_payload = _concept_v2().model_dump(mode="python")
    concept_payload["resources"].append({
        "resource_id": "relay_charge",
        "name": "接续值",
        "purpose": "为合法切换积累的第二项测试资源。",
        "gained_by_slots": ["basic_attack"],
        "spent_by_slots": ["q"],
        "accumulates": True,
    })
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)

    mechanics_payload = _mechanics_v2().model_dump(mode="python")
    mechanics_payload["states"] = [
        {
            "state_id": f"sample_state_{index}",
            "name": f"采样状态{index}",
            "purpose": "定时状态，用于最大数值目标压力测试。",
            "lifecycle": "timed",
        }
        for index in range(6)
    ]
    for slot, skill in mechanics_payload["skills"].items():
        skill.update({
            "status": "DEFINED",
            "name": f"技能{slot}",
            "description": "完整技能机制压力测试。",
            "input_type": "support_switch" if slot == "support" else "direct_action",
            "trigger": "合法使用时。",
            "role_in_loop": "payoff",
            "numeric_fields": ["cooldown_seconds", "charges", "action_time_seconds"],
            "activation_cost_mode": "CHARGES" if slot in {"e", "q"} else None,
            "actions": [],
            "modes": [],
        })
        for action_index in range(2):
            skill["actions"].append({
                "kind": "damage",
                "machine_event": "direct_hit",
                "trigger_text": f"本次压力测试第{action_index + 1}段独立合法命中。",
                "target": "enemy",
                "unit": "percent_atk",
            })
        skill["modes"].append({
            "name": f"模式_{slot}",
            "condition": "满足所选技能模式条件。",
            "actions": [{
                "kind": "damage",
                "machine_event": "direct_hit",
                "trigger_text": "模式内的合法命中。",
                "target": "enemy",
                "unit": "percent_atk",
            }],
            "numeric_fields": [
                "action_time_seconds",
                "axis_duration_seconds",
                "first_beat_window_seconds",
                "maximum_gap_after_first_beat_seconds",
                "second_beat_gap_bonus_seconds",
            ],
        })
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    targets = build_numeric_targets(concept, mechanics)
    assert len(targets) == 74

    values = {
        item.key: (
            Decimal("2") if item.unit == "charges"
            else Decimal("10") if item.unit == "seconds"
            else Decimal("80")
        )
        for item in targets
    }
    damage_targets = [item.key for item in targets if item.growth_scaled]
    numeric = CombatSkillKitNumericIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
        "values": values,
        "growth_curve_overrides": [{
            "curve_id": "proposal_curve_all_damage",
            "target_ids": damage_targets,
            "anchors": [
                {"level": 6, "factor": Decimal("1.4")},
                {"level": 12, "factor": Decimal("2")},
                {"level": 15, "factor": Decimal("2.5")},
            ],
        }],
        "constellations": [
            {"id": f"C{index}", "name": f"命座{index}", "effect": "待审核"}
            for index in range(1, 7)
        ],
    })
    validate_numeric_ir_v2(numeric, targets, standard_growth_curve=None)

    response_characters = len(json.dumps(
        numeric.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    ))
    assert response_characters < COMPACT_OUTPUT_CHARACTER_BUDGETS["numeric_constellations"]

    compiled = compile_creative_ir_to_skillkit_v2(
        concept, mechanics, numeric, base_kit=_base_kit()
    )
    assert len(compiled.constellations) == 6
    assert all(
        len(curve) == 15
        for skill in compiled.skills.values()
        for curve in skill.level_scaling.values()
    )
