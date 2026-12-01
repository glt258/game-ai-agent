"""Explain numeric proposal values from the same saved targets used for validation.

The explanation layer is deliberately evidence-first: it can describe a typed
Runtime consumer or a typed skill action, but it never infers a trigger from a
skill's button text. Text-only legacy actions remain visible as text-only evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from .combat_mechanic_decisions import active_decision_rules
from .combat_numeric_references import NumericReferenceCatalog, build_authoring_numeric_catalog
from .combat_skillkit_creative_ir import (
    AuthoringNumericEntry,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
)


_SLOT_LABELS = {
    "basic_attack": "普攻",
    "passive": "被动",
    "e": "E",
    "q": "Q",
    "support": "Support",
    "r": "R",
}
_EVENT_LABELS = {
    "direct_hit": "直接命中",
    "damage_settled": "伤害结算",
    "on_use": "技能施放",
    "support_entry": "支援切入",
    "on_crystal_break": "晶裂触发",
    "target_invalidated": "目标失效",
    "legal_support_switch": "合法支援切换",
}
_EFFECT_LABELS = {
    "damage": "伤害",
    "heal": "治疗",
    "shield": "护盾",
    "resource_delta": "资源变化",
    "state_create": "创建状态",
    "state_clear": "清除状态",
}
_ROLE_LABELS = {
    "main_dps": "主输出",
    "sub_dps": "副输出",
    "support": "辅助",
    "sustain": "生存辅助",
    "assault": "突击",
}


def build_authoring_numeric_explanations(
    draft: CombatAuthoringDraftV1,
    proposal: CombatAuthoringNumericIRV1,
    audits: list[Any] | None = None,
    *,
    design_basis: Mapping[str, Any] | None = None,
    catalog: NumericReferenceCatalog | None = None,
) -> dict[str, Any]:
    """Build readable, source-linked explanations and a cautious plan assessment.

    An unresolved or ambiguous numeric target is reported as such. This function
    does not modify the proposal or the draft and does not treat prose as proof of
    a Runtime event.
    """

    audit_records = audits if isinstance(audits, list) else []
    target_catalog = catalog or build_authoring_numeric_catalog(draft, audit_records)
    not_applicable = {
        rule["parameter_id"]: rule
        for rule in active_decision_rules(draft, audit_records)
        if rule.get("kind") == "not_applicable_fixed_cost" and isinstance(rule.get("parameter_id"), str)
    }
    active_proposal = proposal.model_copy(update={
        "values": [item for item in proposal.values if item.authoring_id not in not_applicable],
    })
    bound_active, mapping_errors = target_catalog.resolve(active_proposal)
    bound_by_id = {item.authoring_id: item for item in bound_active.values}
    bound_proposal = proposal.model_copy(update={
        "values": [bound_by_id.get(item.authoring_id, item) for item in proposal.values],
    })
    error_by_id = {
        item["authoring_id"]: item
        for item in mapping_errors
        if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
    }
    rationale_by_id = _rationales_by_authoring_id(design_basis)
    parameters: dict[str, dict[str, Any]] = {}

    for entry in bound_proposal.values:
        fixed_rule = not_applicable.get(entry.authoring_id)
        if fixed_rule is not None:
            reason = fixed_rule.get("reason", "该历史参数不适用于当前已审核机制。")
            parameters[entry.authoring_id] = {
                "evidence_status": "NOT_APPLICABLE",
                "mechanism": "经用户审核的机制规则不需要该数值参数。",
                "trigger": "不适用",
                "condition": str(reason),
                "target": "无数值作用点",
                "effect": "原条目保留在历史提案审计中，不参与当前技能结算。",
                "formula": "不参与公式计算。",
                "growth_source": "不参与技能等级成长。",
                "evidence": "来自已接受的机制决策；不是本函数推断。",
                "design_rationale": rationale_by_id.get(entry.authoring_id),
            }
            continue
        target = target_catalog.targets.get(entry.target_id or "")
        if target is None:
            parameters[entry.authoring_id] = _unresolved_explanation(entry, mapping_errors)
            continue
        source_audit = _matching_skill_audit(target, draft, audit_records)
        runtime_match = _matching_runtime_consumer(target, source_audit)
        typed_action = _matching_typed_action(target, source_audit)
        state_names = _state_names(draft, source_audit)

        if runtime_match is not None:
            evidence = _runtime_rule_explanation(target, runtime_match, state_names, source_audit)
        elif typed_action is not None:
            evidence = _typed_action_explanation(target, typed_action, state_names)
        else:
            evidence = _text_only_explanation(target)

        evidence.update({
            "formula": _formula_for_entry(entry, target, error_by_id.get(entry.authoring_id)),
            "growth_source": _growth_source(target),
            "design_rationale": rationale_by_id.get(entry.authoring_id),
            "mapping_error": error_by_id.get(entry.authoring_id),
        })
        parameters[entry.authoring_id] = evidence

    return {
        "design_basis_status": "PROVIDED" if isinstance(design_basis, Mapping) else "NOT_PROVIDED",
        "design_basis": dict(design_basis) if isinstance(design_basis, Mapping) else None,
        "parameters": parameters,
        "assessment": _overall_assessment(draft, bound_proposal, target_catalog),
    }


def _rationales_by_authoring_id(design_basis: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(design_basis, Mapping):
        return {}
    rationales = design_basis.get("parameter_rationales")
    if not isinstance(rationales, list):
        return {}
    return {
        item["authoring_id"]: dict(item)
        for item in rationales
        if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
    }


def _matching_skill_audit(
    target: Mapping[str, Any],
    draft: CombatAuthoringDraftV1,
    audits: list[Any],
) -> Mapping[str, Any] | None:
    slot = target.get("skill_slot")
    skill = draft.skills.get(slot) if isinstance(slot, str) else None
    if skill is None:
        return None
    source_attempt_id = target.get("source_attempt_id")
    for audit in reversed(audits):
        if not isinstance(audit, Mapping) or audit.get("stage") != "authoring_skill":
            continue
        if audit.get("target_slot") != slot or audit.get("proposal_applied") is not True:
            continue
        if source_attempt_id and audit.get("attempt_id") != source_attempt_id:
            continue
        saved = audit.get("proposal_payload")
        if not isinstance(saved, Mapping):
            continue
        if all(saved.get(key) == getattr(skill, key) for key in ("description", "trigger", "actions")):
            return audit
    return None


def _matching_runtime_consumer(
    target: Mapping[str, Any], audit: Mapping[str, Any] | None,
) -> tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]] | None:
    parameter_id = target.get("runtime_parameter_id")
    if not isinstance(parameter_id, str) or audit is None:
        return None
    program = audit.get("proposal_mechanic_program")
    if not isinstance(program, Mapping):
        return None
    rules = program.get("rules")
    if not isinstance(rules, list):
        return None
    for rule in rules:
        if not isinstance(rule, Mapping):
            continue
        operations = rule.get("operations")
        if not isinstance(operations, list):
            continue
        for operation in operations:
            if not isinstance(operation, Mapping):
                continue
            effect = operation.get("effect")
            if isinstance(effect, Mapping) and effect.get("amount_parameter_id") == parameter_id:
                return program, rule, operation
    return None


def _matching_typed_action(
    target: Mapping[str, Any], audit: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    field_path = target.get("field_path")
    if not isinstance(field_path, str) or audit is None:
        return None
    parts = field_path.split(".")
    if len(parts) != 4 or parts[0] != "skills" or parts[2] != "actions" or not parts[3].isdigit():
        return None
    proposal_ir = audit.get("proposal_ir")
    skill_ir = proposal_ir.get("skill") if isinstance(proposal_ir, Mapping) else None
    actions = skill_ir.get("actions") if isinstance(skill_ir, Mapping) else None
    index = int(parts[3])
    if not isinstance(actions, list) or index >= len(actions) or not isinstance(actions[index], Mapping):
        return None
    return actions[index]


def _state_names(draft: CombatAuthoringDraftV1, audit: Mapping[str, Any] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for declaration in draft.states:
        parts = declaration.split(" · ")
        if len(parts) < 2:
            continue
        if parts[0] and "_" in parts[0]:
            result[parts[0]] = parts[1]
    program = audit.get("proposal_mechanic_program") if isinstance(audit, Mapping) else None
    states = program.get("states") if isinstance(program, Mapping) else None
    if isinstance(states, list):
        for state in states:
            if not isinstance(state, Mapping):
                continue
            identifier = state.get("state_id") or state.get("id")
            state_data = state.get("state")
            if isinstance(state_data, Mapping):
                identifier = identifier or state_data.get("id")
            label = state.get("name") or state.get("display_name")
            if isinstance(state_data, Mapping):
                label = label or state_data.get("name") or state_data.get("display_name")
            if isinstance(identifier, str) and isinstance(label, str) and label.strip():
                result[identifier] = label.strip()
    definitions = audit.get("proposal_state_definitions") if isinstance(audit, Mapping) else None
    if isinstance(definitions, list):
        for state in definitions:
            if not isinstance(state, Mapping):
                continue
            identifier = state.get("state_id")
            label = state.get("name")
            if isinstance(identifier, str) and isinstance(label, str) and label.strip():
                result[identifier] = label.strip()
    return result


def _condition_expressions(rule: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    expressions: list[Mapping[str, Any]] = []

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if not isinstance(value, Mapping):
            return
        expression = value.get("expression")
        if isinstance(expression, Mapping):
            visit(expression)
        elif isinstance(value.get("operator"), str):
            expressions.append(value)
        nested = value.get("conditions")
        if isinstance(nested, list):
            visit(nested)

    visit(rule.get("conditions"))
    return expressions


def _runtime_rule_explanation(
    target: Mapping[str, Any],
    match: tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]],
    state_names: Mapping[str, str],
    audit: Mapping[str, Any] | None,
) -> dict[str, Any]:
    _, rule, operation = match
    effect = operation.get("effect")
    effect = effect if isinstance(effect, Mapping) else {}
    expressions = _condition_expressions(rule)
    source_slots = sorted({
        expression["expected_skill_slot"]
        for expression in expressions
        if expression.get("operator") == "skill_slot"
        and expression.get("actor_scope") == "source"
        and isinstance(expression.get("expected_skill_slot"), str)
    })
    states = [
        expression for expression in expressions
        if expression.get("operator") == "state_exists" and isinstance(expression.get("state_id"), str)
    ]
    event = rule.get("event_type")
    event_label = _EVENT_LABELS.get(event, "事件条件")
    slot_labels = [_SLOT_LABELS[slot] for slot in source_slots if slot in _SLOT_LABELS]
    source_label = "、".join(slot_labels[:-1]) + f" 或 {slot_labels[-1]}" if len(slot_labels) > 1 else "、".join(slot_labels)
    trigger = f"{source_label} 的{event_label}时" if slot_labels else f"{event_label}时"
    condition_facts = []
    for state in states:
        state_id = state["state_id"]
        state_label = state_names.get(state_id, "指定状态")
        producer = _typed_state_creation_fact(audit, state_id, target.get("skill_slot"))
        condition_facts.append(
            f"作用目标持有“{state_label}”状态" + (f"（{producer}）" if producer else "")
        )
    condition = "；".join(condition_facts) if condition_facts else "未保存额外状态前置条件"
    target_label = _runtime_target_label(effect.get("target"))
    effect_kind = effect.get("effect_type")
    effect_label = _EFFECT_LABELS.get(effect_kind, "机制效果")
    tail = ""
    cleared_states = [
        item.get("state_id") for item in rule.get("operations", [])
        if isinstance(item, Mapping) and item.get("operation") == "state_clear" and isinstance(item.get("state_id"), str)
    ]
    if cleared_states:
        clear_labels = "、".join(state_names.get(identifier, "对应状态") for identifier in cleared_states)
        tail = f"；结算后清除“{clear_labels}”，同一状态不会被后续命中重复结算"
    status = "MECHANIC_PROGRAM_CONSUMER" if target.get("runtime_status") == "DECLARED_CONSUMER" else "TYPED_RUNTIME_RULE"
    owner = _SLOT_LABELS.get(str(target.get("skill_slot")), "技能")
    return {
        "evidence_status": status,
        "mechanism": f"{owner}的{effect_label}作用点",
        "trigger": trigger,
        "condition": condition,
        "target": target_label,
        "effect": f"{effect_label}，使用此参数作为效果数值{tail}。",
        "evidence": "关联到已接受的 Mechanic Program 规则及其数值消费者。",
    }


def _typed_state_creation_fact(
    audit: Mapping[str, Any] | None,
    state_id: str,
    owner_slot: Any,
) -> str | None:
    if audit is None:
        return None
    proposal_ir = audit.get("proposal_ir")
    skill_ir = proposal_ir.get("skill") if isinstance(proposal_ir, Mapping) else None
    actions = skill_ir.get("actions") if isinstance(skill_ir, Mapping) else None
    if not isinstance(actions, list):
        return None
    owner = _SLOT_LABELS.get(str(owner_slot), "技能")
    for action in actions:
        if not isinstance(action, Mapping):
            continue
        if action.get("kind") != "state_apply" or action.get("reference_id") != state_id:
            continue
        if action.get("state_operation") != "create_after_direct_hit":
            continue
        detail = action.get("detail")
        wording = f"（{detail.strip()}）" if isinstance(detail, str) and detail.strip() else ""
        return f"由{owner}命中后建立{wording}"
    return None


def _typed_action_explanation(
    target: Mapping[str, Any], action: Mapping[str, Any], state_names: Mapping[str, str],
) -> dict[str, Any]:
    event = action.get("machine_event")
    trigger_text = action.get("trigger_text")
    event_label = _EVENT_LABELS.get(event, "事件条件")
    if event == "on_use":
        trigger = "R施放时" if target.get("skill_slot") == "r" else "该技能施放时"
    elif event_label != "事件条件":
        trigger = f"{event_label}时"
    else:
        trigger = "已保存的 Typed IR 没有可识别的事件，不能确定触发时机。"
    condition_state_id = action.get("condition_state_id")
    condition = (
        f"需满足“{state_names.get(condition_state_id, '指定状态')}”状态条件"
        if isinstance(condition_state_id, str) else "无额外状态前置条件"
    )
    kind = action.get("kind")
    effect = _EFFECT_LABELS.get(kind, "机制效果")
    detail = action.get("detail")
    if isinstance(detail, str) and detail.strip():
        effect = f"{effect}：{detail.strip()}"
    return {
        "evidence_status": "TYPED_SKILL_ACTION",
        "mechanism": effect,
        "trigger": trigger,
        "condition": condition,
        "target": _runtime_target_label(action.get("target")),
        "effect": effect,
        "evidence": "关联到当前已接受的 Typed Skill IR 动作事件。",
        "source_input": trigger_text if isinstance(trigger_text, str) else None,
    }


def _text_only_explanation(target: Mapping[str, Any]) -> dict[str, Any]:
    purpose = target.get("purpose")
    mechanism = purpose.strip() if isinstance(purpose, str) and purpose.strip() else "已保存的机制文本"
    return {
        "evidence_status": "AUTHORING_TEXT_ONLY",
        "mechanism": mechanism,
        "trigger": "没有已保存的结构化事件证据，不能确定触发时机。",
        "condition": "没有已保存的结构化条件证据，不能推断状态或资源前置。",
        "target": "请对照当前已保存的机制描述确认作用目标。",
        "effect": mechanism,
        "evidence": "仅有创作文本目标；没有对应的 Typed Skill IR 动作或 Mechanic Program 消费者。",
    }


def _unresolved_explanation(
    entry: AuthoringNumericEntry, mapping_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    matching_error = next((item for item in mapping_errors if item.get("authoring_id") == entry.authoring_id), None)
    return {
        "evidence_status": "UNRESOLVED",
        "mechanism": "参数未能关联到当前已保存机制。",
        "trigger": "无法确定；不从技能按钮或文字猜测。",
        "condition": "无法确定。",
        "target": "无法确定。",
        "effect": "无法提供有证据支持的战斗解释。",
        "formula": "无法确定公式，不能按格式合法推断机制含义。",
        "growth_source": "无法确定成长来源。",
        "evidence": "参数目标映射未通过验证。",
        "mapping_error": matching_error.get("rule_code") if isinstance(matching_error, Mapping) else "NUMERIC_TARGET_UNRESOLVED",
        "design_rationale": None,
    }


def _runtime_target_label(target: Any) -> str:
    return {
        "target": "触发事件的同一目标",
        "selected_enemy": "当前选中的敌人",
        "all_enemies": "所有敌人",
        "self": "角色自身",
        "team": "全队",
    }.get(target, "目标未明确")


def _growth_source(target: Mapping[str, Any]) -> str:
    if target.get("growth_policy") == "FIXED" or target.get("growth_scaled") is False:
        return "该参数按目标目录标记为固定值，不随技能等级成长。"
    slot = target.get("growth_skill_slot") or target.get("skill_slot")
    if isinstance(slot, str) and slot in _SLOT_LABELS:
        return f"该数值目标归属{_SLOT_LABELS[slot]}技能，按{_SLOT_LABELS[slot]}技能等级成长；触发该效果的其他技能等级不会替代成长来源。"
    if target.get("growth_policy") == "REQUIRED":
        return "目标目录要求等级成长，但没有明确的成长技能来源；需要补充机制定义。"
    return "目标目录未声明必须按技能等级成长；不从数值锚点自行推断成长规则。"


def _formula_for_entry(
    entry: AuthoringNumericEntry,
    target: Mapping[str, Any],
    mapping_error: Mapping[str, Any] | None = None,
) -> str:
    if mapping_error is not None:
        return "当前单位或目标映射未通过校验；参数不可应用，不能按其标签或数值推断计算公式。"
    if entry.unit not in target.get("allowed_units", []):
        return "当前单位不在该机制作用点允许范围内；不提供推测公式。"
    kind = target.get("kind")
    unit = str(target.get("unit") or entry.unit).lower()
    value = entry.value
    approved_formula = target.get("approved_formula")
    semantics = target.get("numeric_semantics")
    semantics = semantics if isinstance(semantics, Mapping) else {}
    if approved_formula == "additive_q_body":
        return (
            "Q本体增加的攻击力倍率 = 实际消耗层数 × C5每层加算倍率；基础伤害 = 攻击力 × 该增加倍率。按Q有效技能等级成长。"
            "返还资源不计入消耗层数；该项不作用于迟响、R或C6伤害。"
        )
    if approved_formula == "linear_per_resource":
        formula = semantics.get("formula")
        if formula == "n*k":
            return "每层额外倍率 = 返还前实际消耗层数 × 每层倍率；额外基础伤害 = 攻击力 × 每层额外倍率。"
        if formula == "base+n*k":
            return "结算倍率 = 技能基础倍率 + 返还前实际消耗层数 × 每层倍率；基础伤害 = 攻击力 × 结算倍率，返还资源不计入消耗层数。"
        return "这是资源层数相关的线性系数，但保存的公式不足以确定加算项；需补齐公式后再计算。"
    if approved_formula == "window_multiplier":
        if semantics.get("formula") == "base*(1+p/100)":
            return "窗口内倍率 = 基础倍率 × (1 + 本参数/100)；这是乘算增幅，不是独立攻击力倍率。"
        return "这是已审核的窗口乘算参数；具体倍率表达式没有完整保存，不能换算成伤害数值。"
    semantic_role = target.get("semantic_role")
    if semantic_role == "trigger_interval" and unit in {"seconds", "秒", "s"}:
        return f"两次有效触发之间至少间隔 {value} 秒；该数值限制触发频率，不是伤害。"
    if semantic_role == "duration_delta" and unit in {"seconds", "秒", "s"}:
        return f"该值是持续时间增量 {value} 秒；它作用于已定义的原时长，不等于完整持续时间。"
    if semantic_role == "spend_limit" and unit in {"resource_units", "charges", "stacks", "层", "点", "次"}:
        return f"本次消费上限为 {value} 个资源单位；实际消耗仍受当前持有量及技能规则限制。"
    if semantic_role == "trigger_limit" and unit in {"resource_units", "charges", "stacks", "层", "点", "次"}:
        return f"该规则最多允许触发 {value} 次；它约束触发次数，不是伤害。"
    if kind == "damage" and unit in {"percent_atk", "%atk", "%攻击力"}:
        return (
            f"基础伤害 = 攻击力 × 当前技能等级对应倍率；当前基础建议为 {value}%ATK。"
            "这是基础伤害项，尚未计入防御、抗性、暴击及其他最终修正，不等于最终伤害或最终扣血。"
        )
    if kind == "damage_bonus":
        return "这是伤害修正项而非独立攻击力倍率；当前目标没有足够公式证据，不能换算为最终伤害。"
    if kind == "damage" and unit in {"percent_atk_per_resource", "%atk/层"}:
        return "这是每层攻击力倍率系数；仅在目标目录明确的资源公式下结合实际层数结算，不自动视为独立攻击倍率。"
    if kind == "damage" and unit == "flat":
        return f"基础固定伤害 = {value}；尚未计入防御、抗性、暴击及其他最终修正，不等于最终伤害或扣血。"
    if kind in {"heal", "shield"}:
        effect = "基础治疗量" if kind == "heal" else "基础护盾量"
        if unit in {"percent_atk", "%atk", "%攻击力"}:
            return f"{effect} = 攻击力 × 当前技能等级对应倍率；当前基础建议为 {value}%ATK。它不是伤害。"
        if unit in {"percent_max_hp", "%生命"}:
            return f"{effect} = 最大生命值 × {value}%；不套用攻击力伤害公式。"
        if unit == "flat":
            return f"{effect} = 固定值 {value}；不套用攻击力倍率或伤害减伤公式。"
    if kind == "resource_gain":
        return f"资源变化 = 当前层数 + {value} 个资源单位；它改变资源库存，不是伤害。"
    if kind == "resource_spend":
        return f"资源变化 = 当前层数 − {value} 个资源单位；实际消费规则以绑定机制为准，不是伤害。"
    if kind == "resource_cap":
        return f"资源持有上限为 {value} 个资源单位；超过上限的获取如何处理由资源规则决定。"
    if kind == "skill_field":
        key = target.get("key", "")
        if isinstance(key, str) and key.endswith("_cooldown_seconds"):
            return f"技能再次可用时间 = 本次施放时刻 + {value} 秒；这是冷却参数，不是伤害倍率。"
        if isinstance(key, str) and key.endswith("_charges"):
            return f"该技能的充能/使用次数参数为 {value}；是否恢复及恢复时机需由已保存的技能规则决定。"
    if kind == "state_duration":
        return f"状态有效期 = 创建时刻 + {value} 秒；不代表伤害倍率。"
    if isinstance(target.get("field_path"), str) and "cooldown" in target["field_path"]:
        return f"下次可用时刻 = 本次施放时刻 + {value} 秒；不代表伤害倍率。"
    if unit in {"seconds", "秒", "s"}:
        return f"该参数表示 {value} 秒的时间量；具体是持续时间或间隔由目标定义决定，不代表伤害倍率。"
    if unit in {"resource_units", "charges", "stacks", "层", "点", "次"}:
        return f"该参数表示 {value} 个资源、层数或次数；不套用伤害公式。"
    if unit in {"percent", "%"}:
        return "这是百分比修正而非攻击力倍率；没有明确的目标计算公式时，不换算为伤害值。"
    return f"该参数单位为 {entry.unit}；当前目标没有提供可验证的数值作用公式。"


def _overall_assessment(
    draft: CombatAuthoringDraftV1,
    proposal: CombatAuthoringNumericIRV1,
    catalog: NumericReferenceCatalog,
) -> dict[str, Any]:
    skill_responsibilities = [
        {
            "slot": _SLOT_LABELS.get(slot, slot),
            "name": skill.name or _SLOT_LABELS.get(slot, "技能"),
            "description": skill.description or "未提供技能职责描述。",
        }
        for slot, skill in draft.skills.items()
        if slot in _SLOT_LABELS and (slot != "r" or draft.r_status == "DEFINED")
    ]
    resource_cycles = []
    for resource in catalog.objects:
        if resource.get("type") != "resource":
            continue
        name = resource.get("name") if isinstance(resource.get("name"), str) else "已声明资源"
        gains = [_SLOT_LABELS.get(slot, slot) for slot in resource.get("gained_by_slots", []) if slot in _SLOT_LABELS]
        spends = [_SLOT_LABELS.get(slot, slot) for slot in resource.get("spent_by_slots", []) if slot in _SLOT_LABELS]
        resource_cycles.append({
            "name": name,
            "summary": f"可由{'、'.join(gains) if gains else '未明确授权的技能'}获取；由{'、'.join(spends) if spends else '未明确授权的技能'}消耗。",
        })
    constellations = [
        {"id": item.id, "effect": item.effect or "未保存机制效果。"}
        for item in (draft.numeric.constellations if draft.numeric is not None else [])
    ]
    supplied_targets = {entry.target_id for entry in proposal.values if entry.target_id}
    missing_required = [
        target.get("purpose", "未命名作用点")
        for key, target in catalog.targets.items()
        if target.get("required") and target.get("eligible", True) and key not in supplied_targets
    ]
    gaps = [
        gap.get("message", "存在尚未定义的机制作用点。")
        for gap in catalog.gaps
        if gap.get("blocking_numeric") or gap.get("rule_code") in {"UNTYPED_TIMING_RULE", "PER_RESOURCE_FORMULA_UNDECLARED"}
    ]
    growth_observations = _growth_observations(proposal.values)
    rotation_summary = (
        "当前数据没有 Generic Mechanic Interpreter 可执行的技能循环事件序列；自然语言循环不能替代事件顺序、频率和初始状态。"
    )
    damage_share_reasons = [rotation_summary]
    if gaps:
        damage_share_reasons.append(f"另有 {len(gaps)} 项机制/时间定义缺口，不能补造循环触发频率或结算条件。")
    if missing_required:
        damage_share_reasons.append(f"还有 {len(missing_required)} 个必需数值作用点未覆盖。")
    role_summary = _saved_role_summary(draft.combat_identity)
    return {
        "status": "QUALITATIVE_ONLY",
        "role_summary": role_summary,
        "skill_responsibilities": skill_responsibilities,
        "resource_cycles": resource_cycles,
        "constellation_directions": constellations,
        "damage_share_status": "NOT_COMPUTABLE",
        "damage_share_reason": " ".join(damage_share_reasons),
        "rotation_and_frequency": rotation_summary,
        "growth_observations": growth_observations,
        "growth_judgment": "这里只列出曲线变化事实；当前没有统一的平衡阈值，不能据此自动判定数值合理或异常。",
        "uncovered_numeric_targets": missing_required,
        "mechanism_gaps": list(dict.fromkeys(gaps)),
    }


def _saved_role_summary(identity: Mapping[str, Any]) -> str:
    for key in ("team_role", "primary_role", "combat_role", "role", "position", "combat_position"):
        value = identity.get(key)
        if isinstance(value, str) and value.strip():
            return f"依据已保存定位：{_ROLE_LABELS.get(value.strip(), value.strip())}。"
    return "当前草稿没有可识别的结构化角色定位文本；不从技能倍率反推角色职责。"


def _growth_observations(entries: list[AuthoringNumericEntry]) -> list[str]:
    observations: list[str] = []
    for entry in entries:
        if len(entry.level_values) != 15:
            continue
        parsed: list[Decimal] = []
        try:
            parsed = [Decimal(value) for value in entry.level_values]
        except (InvalidOperation, TypeError):
            continue
        changes: list[tuple[Decimal, int, Decimal]] = []
        for index, (before, after) in enumerate(zip(parsed, parsed[1:])):
            if before == 0:
                continue
            change = (after - before) / abs(before) * Decimal("100")
            changes.append((abs(change), index + 1, change))
        if changes:
            _, level, change = max(changes)
            observations.append(
                f"{entry.label}：最大相邻相对变化出现在等级 {level}→{level + 1}，{change:+.2f}%；此为曲线事实，不是平衡结论。"
            )
    return observations
