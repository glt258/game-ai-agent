"""Regression cases for numeric explanations grounded in saved mechanic evidence."""

from combat_typed_fixtures import bound_draft, typed_damage, typed_skill
from test_combat_optional_r_mechanics import _followup_mark_r_intent
from test_combat_skillkit_compact_generation import _concept_v2

from character_intelligence.combat_numeric_explanations import (
    _typed_state_creation_fact,
    build_authoring_numeric_explanations,
)
from character_intelligence.combat_numeric_references import (
    NumericReferenceCatalog,
    build_authoring_numeric_catalog,
)
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    CombatAuthoringNumericProposalIRV2,
    CombatAuthoringSkillIntentIRV1,
    NumericTargetIR,
    compile_authoring_skill_intent,
    compile_reactive_damage_mechanic_program,
    numeric_action_target_id,
)
from web.services.combat_designer import _numeric_review_validation


def _r_draft() -> CombatAuthoringDraftV1:
    """Persist the compiler's cast, target mark and separate direct-hit consumer."""
    payload = _followup_mark_r_intent()
    payload["skill"]["trigger"] = "点击R键"
    payload["state_definitions"][0]["name"] = "返场残响"
    intent = CombatAuthoringSkillIntentIRV1.model_validate(payload)
    concept = _concept_v2()
    compiled, states = compile_authoring_skill_intent(intent, concept)
    program = compile_reactive_damage_mechanic_program(
        intents={"r": intent.skill},
        compiled_skills={"r": compiled.skill},
        states=states,
        resource_ids={resource.resource_id for resource in concept.resources},
    )
    draft = bound_draft(
        skills={"r": compiled.skill},
        states=[state.model_dump(mode="json") for state in states],
        mechanic_program=program,
    )
    return CombatAuthoringDraftV1.model_validate_json(draft.model_dump_json())


def _reactive_parameter(draft):
    [parameter] = [
        item for item in draft.typed_mechanic_program.parameters
        if item.skill_slot == "r" and item.unit == "percent_atk"
    ]
    return parameter.parameter_id


def _numeric(draft: CombatAuthoringDraftV1) -> CombatAuthoringNumericIRV1:
    cast = draft.skills["r"].typed_mechanic.actions[0]
    parameter_id = _reactive_parameter(draft)
    return CombatAuthoringNumericIRV1(values=[
        {
            "authoring_id": "r_throw_mult", "label": "R施放伤害倍率",
            "target_id": numeric_action_target_id("r", "main", cast),
            "value": "72", "unit": "%ATK", "level_12": "120", "level_15": "142.8",
            "level_values": [],
        },
        {
            "authoring_id": parameter_id, "label": "R返场残响追加伤害倍率",
            "target_id": f"mechanic_{parameter_id}", "value": "60", "unit": "%ATK",
            "level_12": "120", "level_15": "142.8",
            "level_values": ["60", "64", "68", "72", "76", "80", "84", "88", "92", "96", "104", "120", "125", "130", "142.8"],
        },
    ])


def test_reactive_damage_uses_direct_hit_rule_not_the_r_activation_trigger():
    draft = _r_draft()
    result = build_authoring_numeric_explanations(draft, _numeric(draft), audits=[])

    reactive = result["parameters"][_reactive_parameter(draft)]
    activation = result["parameters"]["r_throw_mult"]

    assert reactive["evidence_status"] == "MECHANIC_PROGRAM_CONSUMER"
    assert "普攻、E 或 Q" in reactive["trigger"]
    assert "直接命中" in reactive["trigger"]
    assert "返场残响" in reactive["condition"]
    assert "由R命中后建立" in reactive["condition"]
    assert "清除" in reactive["effect"]
    assert "点击R键" not in reactive["trigger"]
    assert "R技能等级" in reactive["growth_source"]
    assert "防御" in reactive["formula"] and "最终伤害" in reactive["formula"]

    assert activation["evidence_status"] == "TYPED_SKILL_ACTION"
    assert "R施放时" in activation["trigger"]
    assert "点击R键" not in activation["trigger"]


def test_applied_audit_cannot_restore_old_positional_targets_or_override_current_ir():
    draft = _r_draft()
    numeric = _numeric(draft)
    skill = draft.skills["r"]
    # A matching human-readable projection does not prove the event or the rule.
    history = [{
        "stage": "authoring_skill", "target_slot": "r", "proposal_applied": True,
        "proposal_payload": skill.model_dump(mode="json"),
        "proposal_ir": {"skill": {"actions": [{"kind": "damage", "machine_event": "direct_hit"}]}},
        "proposal_mechanic_program": {"rules": []},
    }]
    expected = build_authoring_numeric_explanations(draft, numeric)
    assert build_authoring_numeric_explanations(draft, numeric, history) == expected
    legacy = CombatAuthoringNumericIRV1(values=[
        numeric.values[0].model_copy(update={"target_id": "damage_r_main_0"}),
        numeric.values[1].model_copy(update={"target_id": "damage_r_main_2", "authoring_id": "r_reactive_damage_mult"}),
    ])
    resolved, issues = build_authoring_numeric_catalog(draft, history).resolve(legacy)
    assert resolved == legacy
    assert [issue["rule_code"] for issue in issues] == ["NUMERIC_TARGET_UNKNOWN"] * 2
    skill.mechanic_binding_fingerprint = "0" * 64
    stale = build_authoring_numeric_explanations(draft, numeric, history)
    assert all(item["evidence_status"] == "UNRESOLVED" for item in stale["parameters"].values())


def test_known_reactive_damage_id_cannot_bind_to_another_valid_r_damage_event():
    draft = _r_draft()
    catalog = build_authoring_numeric_catalog(draft)
    activation, reactive = _numeric(draft).values
    assert activation.target_id != reactive.target_id
    assert {activation.target_id, reactive.target_id} <= catalog.targets.keys()
    wrong_binding = CombatAuthoringNumericIRV1(values=[reactive.model_copy(update={"target_id": activation.target_id})])

    resolved, issues = catalog.resolve(wrong_binding)

    assert resolved.values[0].target_id == activation.target_id
    assert len(issues) == 1
    assert issues[0]["rule_code"] == "NUMERIC_AUTHORING_TARGET_BINDING_MISMATCH"
    assert issues[0]["candidate_target_ids"] == [reactive.target_id]
    assert "不能仅凭单位相同接受" in issues[0]["message"]


def test_numeric_review_validation_blocks_wrong_but_existing_damage_target():
    draft = _r_draft()
    numeric = _numeric(draft)
    activation, reactive = numeric.values
    wrong_values = [
        item.model_copy(update={"target_id": activation.target_id})
        if item.authoring_id == reactive.authoring_id else item
        for item in numeric.values
    ]

    _, issues, _ = _numeric_review_validation(
        draft,
        numeric.model_copy(update={"values": wrong_values}),
        [],
    )

    mismatch = next(issue for issue in issues if issue.get("authoring_id") == reactive.authoring_id)
    assert mismatch["rule_code"] == "NUMERIC_AUTHORING_TARGET_BINDING_MISMATCH"
    assert mismatch["requires_design_confirmation"] is True


def test_old_proposal_without_rationale_is_explicitly_unexplained():
    draft = _r_draft()
    result = build_authoring_numeric_explanations(draft, _numeric(draft), audits=[])

    assert result["design_basis_status"] == "NOT_PROVIDED"
    assert result["parameters"][_reactive_parameter(draft)]["design_rationale"] is None
    assert result["assessment"]["damage_share_status"] == "NOT_COMPUTABLE"
    assert result["assessment"]["damage_share_reason"]


def test_text_only_mechanism_does_not_inherit_the_skill_button_trigger():
    draft = CombatAuthoringDraftV1.model_validate({
        "run_id": "text-only", "skills": {"e": {
            "trigger": "点击E键",
            "actions": ["damage · 文字记载的命中 · selected_enemy · percent_atk · E攻击"],
        }},
    })
    numeric = CombatAuthoringNumericIRV1(values=[{
        "authoring_id": "e_damage", "label": "E伤害倍率",
        "target_id": "damage_e_main_0", "value": "50", "unit": "%ATK",
    }])

    result = build_authoring_numeric_explanations(draft, numeric, audits=[])
    explanation = result["parameters"]["e_damage"]

    assert explanation["evidence_status"] == "AUTHORING_TEXT_ONLY"
    assert "不能确定" in explanation["trigger"]
    assert "点击E键" not in explanation["trigger"]
    assert explanation["formula"]
    assert explanation["mapping_error"] == "NUMERIC_TARGET_UNKNOWN"
    assert "damage_e_main_0" not in build_authoring_numeric_catalog(draft).targets


def test_numeric_explanations_use_the_saved_second_hit_for_damage_and_r_qualification():
    """A second hit can establish the target's mark without consuming it on R."""
    skill = typed_skill("e", [
        typed_damage("普通命中"),
        typed_damage("再次按键后", event="second_hit"),
        {
            "kind": "state_apply", "machine_event": "second_hit", "trigger_text": "命中目标",
            "state_operation": "create_after_direct_hit", "target": "enemy", "reference_id": "target_mark",
        },
        {
            "kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "获得能量",
            "target": "self", "reference_id": "energy",
        },
    ]).model_copy(update={"recast_window_ms": 4000, "recast_repeats_gain": True})
    payoff = typed_skill("r", [
        {
            "kind": "resource_spend", "machine_event": "on_use", "trigger_text": "使用资源",
            "target": "self", "reference_id": "energy", "receipt_ref": "r_spend", "spend_policy": "ALL_AVAILABLE",
        },
        {
            **typed_damage("查看资格", event="on_use", condition_state_id="target_mark"),
            "dynamic_scaling": {
                "operator": "PER_RESOURCE_SPENT", "receipt_ref": "r_spend",
                "coefficient_parameter_id": "r_per_energy", "include_base": True,
            },
        },
    ])
    draft = bound_draft(skills={"e": skill, "r": payoff}, resources=[{
        "resource_id": "energy", "name": "能量", "purpose": "蓄能", "quantity_kind": "discrete_stack",
        "gained_by_slots": ["e"], "spent_by_slots": ["r"], "accumulates": True,
    }], states=[{
        "state_id": "target_mark", "name": "合成标记", "purpose": "限时启动条件", "lifecycle": "timed",
    }])
    proposal = CombatAuthoringNumericIRV1(values=[
        {
            "authoring_id": label, "label": "伤害倍率", "target_id": numeric_action_target_id(slot, "main", action),
            "value": "100", "unit": "%ATK", "level_12": "120", "level_15": "142.8",
        }
        for label, slot, action in (
            ("first_damage", "e", skill.actions[0]),
            ("second_damage", "e", skill.actions[1]),
            ("payoff", "r", payoff.actions[1]),
        )
    ] + [{
        "authoring_id": "gain", "label": "获取能量", "target_id": numeric_action_target_id("e", "main", skill.actions[3]),
        "value": "1", "unit": "resource_units",
    }])
    parameters = build_authoring_numeric_explanations(draft, proposal)["parameters"]
    assert parameters["first_damage"]["trigger"] == "E 一段直接命中时"
    assert parameters["second_damage"]["trigger"] == "二段实际命中时"
    assert parameters["gain"]["trigger"] == "E 一段或二段实际命中时"
    assert "由E二段实际命中该目标后建立" in parameters["payoff"]["condition"]

    draft.skills["e"].trigger = "触发条件已变更，旧的状态产生证据不能继续用于解释。"
    after = build_authoring_numeric_explanations(draft, proposal)["parameters"]
    assert "二段实际命中" not in after["payoff"]["condition"]


def test_opening_fact_requires_a_bound_machine_event_and_never_guesses_from_prose():
    for event, expected in (("combat_start", "入战时由被动建立"), (None, None)):
        passive = typed_skill("passive", [{
            "kind": "state_apply", "machine_event": event, "trigger_text": "进入战斗时",
            "state_operation": "create", "target": "self", "reference_id": "entry",
        }]).model_copy(update={"input_type": "passive_trigger"})
        draft = bound_draft(skills={"passive": passive}, states=[{
            "state_id": "entry", "name": "准备", "purpose": "入战后启用", "lifecycle": "persistent",
        }])
        assert _typed_state_creation_fact(draft, "entry") == expected


def test_resource_parameters_use_resource_arithmetic_and_reject_damage_units():
    skill = typed_skill("e", [
        {
            "kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中获取电荷",
            "target": "self", "reference_id": "charge",
        },
        {
            "kind": "resource_spend", "machine_event": "on_use", "trigger_text": "消耗电荷",
            "target": "self", "reference_id": "charge",
        },
    ])
    draft = bound_draft(skills={"e": skill}, resources=[{
        "resource_id": "charge", "name": "电荷", "purpose": "储存和消耗电荷", "accumulates": True,
        "gained_by_slots": ["e"], "spent_by_slots": ["e"],
    }])
    gain_id, spend_id = [numeric_action_target_id("e", "main", action) for action in skill.actions]
    proposal = CombatAuthoringNumericIRV1(values=[
        {"authoring_id": "e_charge_gain", "label": "电荷获取", "target_id": gain_id, "value": "2", "unit": "resource_units"},
        {"authoring_id": "e_charge_spend", "label": "电荷消耗", "target_id": spend_id, "value": "1", "unit": "resource_units"},
    ])

    result = build_authoring_numeric_explanations(draft, proposal)

    assert "资源变化" in result["parameters"]["e_charge_gain"]["formula"]
    assert result["parameters"]["e_charge_gain"]["evidence_status"] == "TYPED_SKILL_ACTION"
    assert "直接命中" in result["parameters"]["e_charge_gain"]["trigger"]
    assert "攻击力" not in result["parameters"]["e_charge_gain"]["formula"]
    assert "资源变化" in result["parameters"]["e_charge_spend"]["formula"]
    assert "施放时" in result["parameters"]["e_charge_spend"]["trigger"]

    invalid = CombatAuthoringNumericIRV1(values=[{
        "authoring_id": "e_charge_gain", "label": "电荷获取", "target_id": gain_id,
        "value": "200", "unit": "%ATK",
    }])
    invalid_result = build_authoring_numeric_explanations(draft, invalid)
    assert invalid_result["parameters"]["e_charge_gain"]["mapping_error"]["rule_code"] == "NUMERIC_TARGET_UNIT_MISMATCH"
    assert "不能按其标签或数值推断" in invalid_result["parameters"]["e_charge_gain"]["formula"]


def test_approved_percent_and_per_resource_formulas_keep_their_distinct_semantics():
    draft = _r_draft()
    catalog = NumericReferenceCatalog()
    catalog.add(
        NumericTargetIR("q_window", "skills.q.window_bonus", "percent", "安可窗口乘算"),
        kind="damage_bonus", units={"percent"}, skill_slot="q", growth_skill_slot="q",
        approved_formula="window_multiplier", numeric_semantics={"formula": "base*(1+p/100)"},
    )
    catalog.aliases["q_window_multiplier"].add("q_window")
    catalog.add(
        NumericTargetIR("e_per_stack", "skills.e.per_stack", "percent_atk_per_resource", "E每层采样倍率", True),
        kind="damage", units={"percent_atk_per_resource"}, skill_slot="e", growth_skill_slot="e",
        approved_formula="linear_per_resource", numeric_semantics={"formula": "n*k", "n": "actual_spent_before_refund"},
    )
    catalog.aliases["e_per_stack"].add("e_per_stack")
    proposal = CombatAuthoringNumericIRV1(values=[
        {"authoring_id": "q_window_multiplier", "label": "窗口增幅", "target_id": "q_window", "value": "30", "unit": "percent"},
        {"authoring_id": "e_per_stack", "label": "E每层倍率", "target_id": "e_per_stack", "value": "20", "unit": "percent_atk_per_resource"},
    ])

    explanations = build_authoring_numeric_explanations(draft, proposal, catalog=catalog)["parameters"]

    assert "基础倍率 × (1 + 本参数/100)" in explanations["q_window_multiplier"]["formula"]
    assert "不是独立攻击力倍率" in explanations["q_window_multiplier"]["formula"]
    assert "返还前实际消耗层数" in explanations["e_per_stack"]["formula"]


def test_v2_numeric_contract_requires_one_rationale_per_returned_value():
    from agents.response_contracts import response_contract_for

    rationale = {
        "authoring_id": "e_damage",
        "purpose": "补足E的直接命中伤害。",
        "role_fit": "保持角色主输出职责。",
        "relative_strength": "低于终结技能单次倍率。",
        "growth_basis": "按E有效等级成长。",
        "rotation_impact": "用于E进入输出循环时的单次伤害。",
        "balance_risk": "连续施放频率仍需结合冷却确认。",
    }
    overall = {
        "summary": "按已保存技能作用点提出待审核数值。",
        "role_assessment": "角色定位来自当前存档。",
        "relative_strength_assessment": "只描述当前技能组的相对设计假设。",
        "resource_loop_assessment": "依据已声明的资源产生和消耗槽位。",
        "output_contribution_assessment": "缺少循环频率，不能计算伤害占比。",
        "growth_assessment": "依据等级锚点插值，仍需人工审阅。",
        "constellation_assessment": "不改变已保存命座机制。",
        "balance_risks": ["冷却未定义时不能判断循环强度。"],
        "calculation_limits": ["没有可执行循环事件序列。"],
        "parameter_rationales": [rationale],
    }
    valid = {
        "schema_version": COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        "values": [{"authoring_id": "e_damage", "label": "E伤害", "target_id": "damage_e_main_0", "value": "120", "unit": "%ATK"}],
        "constellations": [], "rotations": [], "design_basis": overall,
    }
    parsed = CombatAuthoringNumericProposalIRV2.model_validate(valid)
    assert parsed.numeric_ir().schema_version == "combat_authoring_numeric_ir_v1"
    assert parsed.numeric_ir().values[0].value == 120
    contract = response_contract_for(COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2)
    assert contract.name == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
    assert contract.strict is True
    assert "design_basis" in contract.json_schema["properties"]

    valid["design_basis"] = {**overall, "parameter_rationales": []}
    try:
        CombatAuthoringNumericProposalIRV2.model_validate(valid)
    except ValueError as error:
        assert "exactly one matching design rationale" in str(error)
    else:
        raise AssertionError("numeric values without matching rationale must be rejected")
