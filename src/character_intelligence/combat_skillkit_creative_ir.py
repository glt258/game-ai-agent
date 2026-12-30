"""Compact Creative IR for staged Combat SkillKit V2 authoring.

The model proposes only creative decisions and numeric inputs. Stable identities,
effect envelopes, source attribution, growth expansion, and the formal SkillKit
remain deterministic compiler responsibilities.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Annotated, Any, Literal, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from combat_semantics.mechanic_ir import (
    MECHANIC_PROGRAM_PROPOSAL_V1,
    MAX_MECHANIC_CAPABILITY_GAPS,
    MAX_MECHANIC_PARAMETERS,
    MAX_MECHANIC_RULES,
    MAX_MECHANIC_STATES,
    MAX_MECHANIC_FEATURE_BINDINGS,
    MAX_MECHANIC_RULE_TRIGGERS,
    MechanicFeatureBindingV1,
    MechanicConstellationNumericModifierV1,
    MechanicDynamicDamageV1,
    MECHANIC_SKILL_SLOT_IDS,
    MechanicCapabilityGapV1,
    MechanicNumericTargetBindingV1,
    MechanicParameterSpecV1,
    MechanicProgramProposalV1,
    MechanicProgramV1,
    MechanicResourceV1,
    MechanicRuleV1,
    MechanicRuleModifierV1,
    MechanicSkillSlot,
    MechanicSymbolTable,
    StateId,
    validate_mechanic_program_structure,
)
from combat_semantics.roles import CombatRole

from .combat_skillkit_v2 import (
    ALL_SKILL_SLOTS,
    COMBAT_SKILLKIT_V2,
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_LEVEL_BONUS,
    CONSTELLATION_3_SKILL_SLOTS_WITH_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
    MAX_SKILL_LEVEL,
    REQUIRED_SKILL_SLOTS,
    CombatEffectV2,
    CombatIdentityV2,
    CombatSkillKitV2,
    CombatSkillV2,
    EventSourceIdentityV2,
)

COMBAT_SKILLKIT_CONCEPT_IR_V1 = "combat_skillkit_concept_ir_v1"
COMBAT_SKILLKIT_CONCEPT_IR_V2 = "combat_skillkit_concept_ir_v2"
COMBAT_SKILLKIT_SKILL_IR_V1 = "combat_skillkit_skill_ir_v1"
COMBAT_SKILLKIT_SKILL_IR_V2 = "combat_skillkit_skill_ir_v2"
COMBAT_SKILLKIT_AUTHORING_IR_V1 = "combat_skillkit_authoring_ir_v1"
COMBAT_SKILLKIT_NUMERIC_IR_V1 = "combat_skillkit_numeric_ir_v1"
COMBAT_SKILLKIT_NUMERIC_IR_V2 = "combat_skillkit_numeric_ir_v2"
COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2 = "combat_authoring_numeric_proposal_ir_v2"
COMBAT_AUTHORING_NAME_IR_V1 = "combat_authoring_name_ir_v1"
COMBAT_AUTHORING_CREATIVE_KIT_V1 = "combat_authoring_creative_kit_v1"
COMBAT_AUTHORING_CREATIVE_NUMERIC_V1 = "combat_authoring_creative_numeric_v1"
CANON_STANDARD_GROWTH_CURVE_ID = "canon_level_scale_v1"

# Caps are independent and measured against the complex synthetic response
# fixtures in tests/test_combat_skillkit_compact_generation.py. The request
# payloads remain compact and each output budget has headroom over that fixture.
COMPACT_OUTPUT_TOKEN_BUDGETS = {
    "core_concept": 3072,
    "skill_mechanics": 8192,
    "numeric_constellations": 8192,
    "initial_numeric_design": 8192,
}
COMPACT_OUTPUT_CHARACTER_BUDGETS = {
    "core_concept": 5000,
    "skill_mechanics": 14000,
    "numeric_constellations": 20000,
    "initial_numeric_design": 20000,
}

_RESOURCE_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_STATE_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_ACTION_REFS = Literal[
    "basic_attack", "passive", "e", "q", "support", "r",
    "crystal_break", "partner_attack", "support_switch",
]
_PARTNER_ID = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$"),
]
_NUMERIC_VALUE_ID = Annotated[str, StringConstraints(min_length=1, max_length=100)]
_BOUNDED_DECIMAL = Annotated[Decimal, Field(max_digits=12, decimal_places=4)]
_SHORT_TRADEOFF = Annotated[str, StringConstraints(min_length=1, max_length=160)]
# Mirrors the exploration direction id shape so a concept can name its source
# direction without importing the exploration module (avoids a cycle).
_SOURCE_DIRECTION_ID = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,39}$")
]
_MAGNITUDE_KINDS = frozenset({"damage", "heal", "shield"})
_RESOURCE_KINDS = frozenset({"resource_gain", "resource_spend"})
_STATE_KINDS = frozenset({"state_apply", "state_consume", "state_clear"})
COMBAT_SKILLKIT_ELEMENTS = (
    "kinetic", "heat", "frost", "electromagnetic", "sonic", "interference"
)
COMBAT_SKILLKIT_PROFESSIONS = (
    "assault", "breaker", "catalyst", "coordinator", "amplifier", "guard"
)
COMBAT_SKILLKIT_ROLE_LABELS = {
    "main_dps": "主输出",
    "sub_dps": "副输出",
    "support": "辅助",
    "healer": "治疗",
    "control": "控制",
    "defense": "防护",
}
COMBAT_SKILLKIT_SLOT_LABELS = {
    "basic_attack": "普通攻击",
    "passive": "被动技能",
    "e": "E 技能",
    "q": "Q 技能",
    "support": "Support 技能",
    "r": "R 技能",
}
COMBAT_SKILLKIT_ELEMENT_LABELS = {
    "kinetic": "动能",
    "heat": "灼热",
    "frost": "凝霜",
    "electromagnetic": "电磁",
    "sonic": "声振",
    "interference": "干涉",
}
COMBAT_SKILLKIT_PROFESSION_LABELS = {
    "assault": "强袭",
    "breaker": "破势",
    "catalyst": "触媒",
    "coordinator": "协击",
    "amplifier": "增幅",
    "guard": "防护",
}

MachineEventIRV2 = Literal[
    "on_use",
    "combat_start",
    "second_hit",
    "direct_hit",
    "legal_support_switch",
    "state_consumed",
    "next_actor_legal_direct_hit",
    "target_invalidated",
    "axis_first_beat_bonus",
    "axis_second_beat_bonus",
]


@dataclass(frozen=True)
class StageBEventRule:
    """One admitted typed-action/event combination and its lowering boundary."""

    kinds: tuple[str, ...]
    events: tuple[str, ...]
    slots: tuple[str, ...] = ALL_SKILL_SLOTS
    mode: str = "any"
    state_operations: tuple[str, ...] = ()
    requires_consumed_state: bool = False
    consumer: str = "typed_action"


# This is the shared authoring admission table, not a new Runtime event system.
# `on_use` damage is admitted only for R because the existing optional-R lowerer
# emits it on Generic Runtime `skill_used`; other direct damage needs a hit event.
# state_consumed is a consequence of a real direct-hit state consumption.
STAGE_B_EVENT_RULES = (
    StageBEventRule(("state_apply",), ("combat_start",), ("passive",), "main", ("create",), consumer="state_transition"),
    StageBEventRule(("damage",), ("second_hit",), ("e",), "main", consumer="recast_hit_effect"),
    StageBEventRule(("state_apply",), ("second_hit",), ("e",), "main", ("create_after_direct_hit",), consumer="state_transition"),
    StageBEventRule(("damage", "heal", "shield"), ("direct_hit",), consumer="direct_hit_effect"),
    StageBEventRule(("damage",), ("on_use",), ("r",), consumer="generic_skill_used_effect"),
    StageBEventRule(("damage", "heal", "shield"), ("legal_support_switch",), ("support",), consumer="support_effect"),
    StageBEventRule(("damage",), ("next_actor_legal_direct_hit",), ("q",), "main", consumer="q_afterglow"),
    StageBEventRule(("damage",), ("state_consumed",), mode="main", requires_consumed_state=True, consumer="state_consumption_effect"),
    StageBEventRule(("damage",), ("axis_first_beat_bonus", "axis_second_beat_bonus"), ("q",), "required", consumer="q_axis_mode"),
    StageBEventRule(("resource_gain", "resource_spend"), ("direct_hit",), consumer="resource_ledger"),
    StageBEventRule(("resource_gain", "resource_spend"), ("legal_support_switch",), ("support",), consumer="resource_ledger"),
    StageBEventRule(("resource_spend",), ("on_use",), consumer="activation_cost"),
    StageBEventRule(("state_apply",), ("on_use",), ("q",), state_operations=("create_if_marked_target_exists",), consumer="marked_target_state"),
    StageBEventRule(("state_apply",), ("on_use", "direct_hit"), state_operations=("create", "create_after_direct_hit", "create_after_legal_hit"), consumer="state_transition"),
    StageBEventRule(("state_apply",), ("legal_support_switch",), ("support",), state_operations=("create", "create_after_direct_hit", "create_after_legal_hit"), consumer="state_transition"),
    StageBEventRule(("state_consume",), ("direct_hit",), consumer="state_consumption"),
    StageBEventRule(("state_clear",), ("on_use", "direct_hit", "target_invalidated"), consumer="state_transition"),
    StageBEventRule(("state_clear",), ("legal_support_switch",), ("support",), consumer="state_transition"),
    StageBEventRule(("team_followup", "trigger"), ("next_actor_legal_direct_hit",), consumer="followup_intent"),
    StageBEventRule(("team_followup",), ("legal_support_switch",), ("support",), consumer="support_followup_intent"),
    StageBEventRule(("interrupt",), (), consumer="intent_only"),
)

Q_AXIS_TIMING_GUIDANCE = (
    "first_axis_beat / second_axis_beat 只用于 skills.q.modes[*].actions[*] 的实验排轴 damage 奖励。"
    "Q 主动作或当前模式必须有 activation 下的 state_apply/create_if_marked_target_exists，使用已有目标标记启动排轴。"
    "在该模式的 numeric_fields 声明 axis_duration_seconds，第二拍还需 maximum_gap_after_first_beat_seconds；"
    "排轴奖励等待符合时窗的动能第一拍和霜凝第二拍。"
    "它们不能表示 Q 主动作自身的两段命中、折返或延迟弹道。不能忠实表示这些独立时点时，"
    "在原动作设置 timing_intent=null 和具体 runtime_gap，保留目标、触发描述和效果。"
)

# This is event encoding for the existing generic interpreter, not a permission
# table. State-consumed bonuses are lowered with their real consumer transaction.
OPTIONAL_R_EVENT_LOWERING = {
    "on_use": "skill_used", "direct_hit": "direct_hit",
    "combat_start": "combat_start", "second_hit": "second_hit",
    "legal_support_switch": "support_switch", "target_invalidated": "target_invalidated",
}


def stage_b_mechanic_contract(concept: Any = None) -> dict[str, Any]:
    """Expose the validator's compact table to generation and bounded repair."""
    return {
        "version": "stage-b-action-event/1",
        "required_slots": list(REQUIRED_SKILL_SLOTS),
        "optional_r": {"slot": "r", "status": ["DEFINED", "NO_SKILL"], "omission_allowed": False},
        "combinations": [
            {"kind": list(rule.kinds), "machine_event": list(rule.events),
             "slots": list(rule.slots), "mode": rule.mode,
             "state_operations": list(rule.state_operations),
             "requires_consumed_state": rule.requires_consumed_state,
             "consumer": rule.consumer}
            for rule in STAGE_B_EVENT_RULES
        ],
        "resource_bindings": [
            {"resource_id": item.resource_id, "gained_by_slots": item.gained_by_slots,
             "spent_by_slots": item.spent_by_slots,
             "quantity_kind": item.quantity_kind}
            for item in concept.resources
        ] if concept is not None else [],
        "dynamic_resource_scaling_v1": {
            "opt_in_only_when_stage_a_explicitly_says_actual_spend_changes_damage": True,
            "resource_quantity_kind": "discrete_stack",
            "formula": "optional_base_percent_atk + actual_spent * percent_atk_per_resource",
            "receipt_scope": "same actor, skill slot, mode, and skill execution",
            "each_damage_action_has_its_own_compiler_assigned_identity": True,
            "formal_damage_settlement": "NOT_IMPLEMENTED",
        },
        "invariants": [
            "资源绑定来自已保存 Stage A，不得在 Stage B 扩大或改写。",
            "state_consumed 伤害必须引用已声明且可创建的状态，并在同一技能具有合法 direct_hit 消费动作；该伤害放在主 actions。",
            "on_use 表示使用/费用结算，不等同于命中；伤害必须使用其真实命中或派生事件。",
            "Support 通过 support_switch 输入和 legal_support_switch 事件独立入场，不等于普通换人或队友直接命中。",
            "null 仅保留无法表达的设计意图，不代表可执行，不可把非法事件机械替换为 null 来伪造修复。",
            "事件结构通过不等于机制验证；followup_intent 等意图仍需真实执行证据。",
            "仅当 Stage A 明确要求按实际消费层数改变攻击倍率时，才启用 dynamic_resource_scaling_v1；不得从普通资源消费推测动态伤害。",
            "动态资源必须由 Stage A 明确声明 quantity_kind=discrete_stack；连续资源不得按层数计算。",
            "每个 receipt_ref 只能有一个同技能、同模式消费来源；伤害必须只读引用同一 Actor、技能、模式和执行中的回执。",
            "动态伤害只支持可选基础 percent_atk + 实际消费数量 × percent_atk_per_resource；不同伤害动作使用独立 Numeric Target。",
            "消费只在技能使用或已授权的 Support 合法切入事件提交；Support、普通换人和队友伤害的既有边界保持独立。",
            "R 仍是可选技能且必须显式定义；V1 不自动新增 R 或改变 R 的既有边界。",
        ],
    }


def _decision_implementation_requirement(concept: Any = None) -> dict[str, Any] | None:
    """Ask for the concrete statements that make a decision reach actual skills.

    WHY: Stage A can describe a tradeoff in prose while Stage B still ships only
    marks and damage. These are authoring instructions, not a validation gate: a
    gate would punish simple skills that legitimately carry no tradeoff, and the
    project has no calibrated threshold for "the design is fun".
    """

    decision = getattr(concept, "player_decision", None) if concept is not None else None
    if decision is None:
        return None
    return {
        "required_when": "player_decision 存在时",
        "must_state": [
            "执行该取舍的技能槽与时机",
            "不执行保留的收益、执行放弃的收益",
            "成功后与继续输出的差异、失败时的结果",
            "Runtime 无法执行的部分（写 runtime_gap）",
        ],
        "rules": (
            "不得用新增资源或叠层凑条件，简单技能保持简单；"
            "无法表达的效果必须写进 runtime_gap，不能改写成普通伤害冒充已实现。"
        ),
    }


def stage_b_mechanic_intent_contract(concept: Any = None) -> dict[str, Any]:
    """Expose semantic trigger choices derived from the shared event table.

    Provider-facing content deliberately omits Runtime event IDs. The compiler
    maps each intent back through this same admission table before Skill IR V2.
    """

    event_to_intent = {event: intent for intent, event in SKILL_TIMING_INTENT_TO_MACHINE_EVENT.items()}
    # The prompt only needs one copy of these common admission values. Consumers
    # that filter by slot or operation must expand each row before applying it.
    defaults = {
        "slots": list(ALL_SKILL_SLOTS),
        "mode": "any",
        "state_operations": [],
        "requires_consumed_state": False,
    }
    combinations = []
    for rule in STAGE_B_EVENT_RULES:
        intents = [event_to_intent[event] for event in rule.events if event in event_to_intent]
        if not intents:
            intents = [None]
        for timing_intent in intents:
            row = {
                "kind": list(rule.kinds),
                "timing_intent": timing_intent,
                "slots": list(rule.slots),
                "mode": rule.mode,
                "state_operations": list(rule.state_operations),
                "requires_consumed_state": rule.requires_consumed_state,
                "consumer": rule.consumer,
            }
            combinations.append({
                key: value for key, value in row.items()
                if key not in defaults or value != defaults[key]
            })
    return {
        "version": "skill-mechanic-intent/1",
        "required_slots": list(REQUIRED_SKILL_SLOTS),
        "optional_r": {"slot": "r", "status": ["DEFINED", "NO_SKILL"], "omission_allowed": False},
        "timing_intents": [
            {"intent": intent, "purpose": purpose}
            for intent, purpose in (
                ("activation", "技能使用或激活费用结算"),
                ("combat_start", "开战时被动向自身施加一次状态"),
                ("second_hit", "E 在 recast_window_ms 内再次施放后的单目标实际命中"),
                ("direct_hit", "该技能自身命中"),
                ("support_entry", "Support 合法切入"),
                ("state_consumed", "同技能消费状态后"),
                ("next_actor_direct_hit", "下一行动者命中"),
                ("target_invalidated", "目标失效清理状态"),
                ("first_axis_beat", "已启动的实验排轴中，Q 模式的合法动能第一拍奖励"),
                ("second_axis_beat", "已启动的实验排轴中，Q 模式的合法霜凝第二拍奖励"),
            )
        ],
        "combination_defaults": defaults,
        "combinations": combinations,
        "action_fields": {
            "common": sorted(_STAGE_B_COMMON_ACTION_FIELDS),
            "by_kind": {
                kind: sorted(fields - _STAGE_B_COMMON_ACTION_FIELDS)
                for kind, fields in _STAGE_B_ACTION_FIELDS.items()
            },
        },
        "action_event_rules": (
            "combinations 是白名单，行内省略字段取 combination_defaults。kind、timing_intent、slots 须匹配同一行。"
            "mode=main 仅主动作，required 仅 modes[*].actions。state_apply 须匹配 state_operations。"
            "reactive_damage 的状态须先由受支持的动作或 Generic Mechanic Program 事件创建，仅声明无效。"
        ),
        "q_axis_timing": Q_AXIS_TIMING_GUIDANCE,
        "runtime_gap_rule": (
            "弹道交叉、单独分裂命中与独立双拍不能用普通 direct_hit 表示。"
            "Runtime 无法观测时，保留原 kind、目标、触发与效果，设 timing_intent=null 并用 runtime_gap 注明缺少的事件或顺序。"
        ),
        "resource_bindings": [
            {"resource_id": item.resource_id, "gained_by_slots": item.gained_by_slots,
             "spent_by_slots": item.spent_by_slots,
             "quantity_kind": item.quantity_kind}
            for item in concept.resources
        ] if concept is not None else [],
        "dynamic_resource_scaling_v1": {
            "opt_in_only_when_stage_a_explicitly_says_actual_spend_changes_damage": True,
            "resource_quantity_kind": "discrete_stack",
            "formula": "optional_base_percent_atk + actual_spent * percent_atk_per_resource",
            "receipt_scope": "same actor, skill slot, mode, and skill execution",
            "receipt_producer_timings": ["activation", "support_entry"],
            "damage_timings": ["direct_hit", "activation_for_explicit_R", "support_entry_for_support"],
            "each_damage_action_has_its_own_compiler_assigned_identity": True,
            "formal_damage_settlement": "NOT_IMPLEMENTED",
        },
        "invariants": [
            "ResourceReference 与 StateReference 须带对应 namespace，不可互换。Stage A Resource ID 与 Stage B State ID 必须互不重复。",
            "编译器映射 timing_intent，勿输出 machine_event。FREE 表示明确没有冷却、充能或激活时资源消耗。",
            "二段 E 在主动作设置 second_hit 并明确 recast_window_ms。只有两段命中获取同一份资源时才设置 recast_repeats_gain=true。",
            "resource_spend 消耗 Resource，不等于 state_consume。state_consumed 需本技能真实消费；状态必须先创建，跨技能来源须验证可触发。",
            "Q 主动作的单目标 direct_hit 固定倍率伤害可用 condition_state 读取其他技能施加的限时敌方标记，不清除标记。若整套只有这个敌方标记，Q 的 activation self create_if_marked_target_exists 会检查所有目标。",
            "R 主动作依次为 activation 资源扣费、同回执的 activation 动态伤害时，condition_state 可要求目标有其他技能施加的限时标记。若需清除，最后追加同一目标、同一标记的 activation state_clear，结算成功才清除。",
            "敌方行动等无执行路径的机制保留触发、State、目标、效果及顺序至 mechanic_program.capability_gaps；禁止伪造或删除。用 feature_bindings 逐项绑定 mechanic_feature。",
            "遵守 Stage A 的资源方向和槽位。仅明确要求实际消费影响倍率且 quantity_kind=discrete_stack 时使用动态伤害，每个动作保留独立 Numeric Target。",
            "回执消费用 spend_policy=ALL_AVAILABLE 或 FIXED 及同次 receipt_ref，最低消费取同一 Program 的 resource_units 参数。",
            "Support 只认合法切入和自身回执；R 可不使用资源或 NO_SKILL，只认自身回执。Program 声明动态参数 ID、单位、用途及成长，数值和 C1–C6 留待后续阶段。",
        ],
        "decision_implementation_requirement": (
            _decision_implementation_requirement(concept)
        ),
    }


def stage_b_intent_combinations(contract: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Expand the prompt's shared defaults before filtering or validating timing options."""
    defaults = contract["combination_defaults"]
    return [{**defaults, **row} for row in contract["combinations"]]


def _event_schema_description() -> str:
    return "合法 kind×event 组合（还须满足槽位、模式和状态前置条件）：" + "; ".join(
        f"{','.join(rule.kinds)}:{','.join(rule.events)}[{','.join(rule.slots)};mode={rule.mode}]"
        for rule in STAGE_B_EVENT_RULES
    )


def _action_event_schema(schema: dict[str, Any]) -> None:
    """Narrow each action's generated event enum from the same admission table."""
    properties = schema.get("properties", {})
    kind = properties.get("kind", {}).get("const")
    events = sorted({event for rule in STAGE_B_EVENT_RULES if kind in rule.kinds for event in rule.events})
    event_schema = properties.get("machine_event", {})
    event_schema["anyOf"] = ([{"type": "string", "enum": events}] if events else []) + [{"type": "null"}]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CoreMechanicIR(_StrictModel):
    name: str = Field(min_length=1, max_length=32)
    rule: str = Field(min_length=1, max_length=180)
    trigger: str = Field(min_length=1, max_length=120)
    payoff: str = Field(min_length=1, max_length=120)
    limitation: str = Field(min_length=1, max_length=120)


MechanicExecutionFeatureIRV2 = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$", min_length=2, max_length=64),
]


class CoreMechanicIRV2(CoreMechanicIR):
    """Adds explicit execution features so unsupported mechanics stay visible."""

    mechanic_features: list[MechanicExecutionFeatureIRV2] = Field(
        min_length=1, max_length=10
    )

    @model_validator(mode="after")
    def validate_unique_features(self) -> "CoreMechanicIRV2":
        if len(set(self.mechanic_features)) != len(self.mechanic_features):
            raise ValueError("mechanic_features must be unique")
        return self


class ResourceConceptIR(_StrictModel):
    resource_id: str = Field(pattern=_RESOURCE_ID.pattern)
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=100)
    # Optional R may be explicitly authorized by a reviewed concept. Adding it
    # to the vocabulary never grants permission to an existing saved binding.
    gained_by_slots: list[Literal["basic_attack", "passive", "e", "q", "support", "r"]] = Field(
        min_length=1, max_length=6
    )
    spent_by_slots: list[Literal["basic_attack", "passive", "e", "q", "support", "r"]] = Field(
        min_length=1, max_length=6
    )
    accumulates: bool = True
    quantity_kind: Literal["continuous", "discrete_stack"] = "continuous"

    @model_validator(mode="after")
    def validate_resource_slots(self) -> "ResourceConceptIR":
        if len(set(self.gained_by_slots)) != len(self.gained_by_slots):
            raise ValueError("gained_by_slots must be unique")
        if len(set(self.spent_by_slots)) != len(self.spent_by_slots):
            raise ValueError("spent_by_slots must be unique")
        return self


class TeamSynergyIR(_StrictModel):
    partner_ids: list[_PARTNER_ID] = Field(default_factory=list, max_length=4)
    trigger: str = Field(min_length=1, max_length=120)
    effect: str = Field(min_length=1, max_length=160)
    limitation: str = Field(min_length=1, max_length=120)


class CombatSkillKitConceptIRV1(_StrictModel):
    """Stage A contract: concept, resource direction, loops, synergy and tradeoff only."""

    schema_version: Literal["combat_skillkit_concept_ir_v1"] = COMBAT_SKILLKIT_CONCEPT_IR_V1
    combat_identity: CombatIdentityV2
    core_mechanic: CoreMechanicIR
    resources: list[ResourceConceptIR] = Field(default_factory=list, max_length=2)
    normal_rotation: list[_ACTION_REFS] = Field(min_length=2, max_length=8)
    advanced_rotation: list[_ACTION_REFS] = Field(min_length=2, max_length=8)
    team_synergy: TeamSynergyIR
    design_tradeoffs: list[_SHORT_TRADEOFF] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def validate_concept_loop(self) -> "CombatSkillKitConceptIRV1":
        if self.normal_rotation == self.advanced_rotation:
            raise ValueError("normal and advanced loops must differ")
        resource_ids = [item.resource_id for item in self.resources]
        if len(set(resource_ids)) != len(resource_ids):
            raise ValueError("resource IDs must be unique")
        return self


class CombatIdentityProposalIRV2(_StrictModel):
    """Stage A identity uses the project's fixed attribute, profession and role IDs."""

    element: Literal[
        "kinetic", "heat", "frost", "electromagnetic", "sonic", "interference"
    ]
    combat_profession: Literal[
        "assault", "breaker", "catalyst", "coordinator", "amplifier", "guard"
    ]
    team_role: CombatRole


class DecisionAlternativeIR(_StrictModel):
    """One selectable branch of a player-facing decision."""

    action: str = Field(min_length=1, max_length=60)
    opportunity_cost: str = Field(min_length=1, max_length=120)
    consequence: str = Field(min_length=1, max_length=120)


class PlayerDecisionIR(_StrictModel):
    """The player choice a mechanic is organised around.

    WHY: a concept used to describe only how a mechanic runs
    (trigger/payoff/limitation), never what the player must give up. Direction
    exploration produced genuinely different decisions, but they had nowhere to
    land, so every concept collapsed onto the same action skeleton. This gives
    the decision a first-class home.

    It is optional so every historical concept stays readable.
    """

    decision_point: str = Field(min_length=1, max_length=120)
    alternatives: list[DecisionAlternativeIR] = Field(min_length=2, max_length=3)
    failure_case: str = Field(min_length=1, max_length=120)
    # Kept so a reviewer can trace the final concept back to the explored direction.
    source_direction_id: _SOURCE_DIRECTION_ID | None = None

    @model_validator(mode="after")
    def validate_distinct_alternatives(self) -> "PlayerDecisionIR":
        actions = [item.action for item in self.alternatives]
        if len(set(actions)) != len(actions):
            raise ValueError("decision alternatives must be distinct actions")
        return self


class CombatSkillKitConceptIRV2(_StrictModel):
    """Current Stage A contract with canonical combat identity enums."""

    schema_version: Literal["combat_skillkit_concept_ir_v2"] = COMBAT_SKILLKIT_CONCEPT_IR_V2
    combat_identity: CombatIdentityProposalIRV2
    core_mechanic: CoreMechanicIRV2
    resources: list[ResourceConceptIR] = Field(default_factory=list, max_length=2)
    normal_rotation: list[_ACTION_REFS] = Field(min_length=2, max_length=8)
    advanced_rotation: list[_ACTION_REFS] = Field(min_length=2, max_length=8)
    team_synergy: TeamSynergyIR
    design_tradeoffs: list[_SHORT_TRADEOFF] = Field(min_length=1, max_length=2)
    # Optional so historical concepts remain valid; the exploration path asks for it.
    player_decision: PlayerDecisionIR | None = None

    @model_validator(mode="after")
    def validate_concept_loop(self) -> "CombatSkillKitConceptIRV2":
        if self.normal_rotation == self.advanced_rotation:
            raise ValueError("normal and advanced loops must differ")
        resource_ids = [item.resource_id for item in self.resources]
        if len(set(resource_ids)) != len(resource_ids):
            raise ValueError("resource IDs must be unique")
        return self


class SkillActionIR(_StrictModel):
    kind: Literal[
        "damage",
        "heal",
        "shield",
        "resource_gain",
        "resource_spend",
        "state_apply",
        "state_consume",
        "state_clear",
        "team_followup",
        "interrupt",
        "trigger",
    ]
    trigger: str = Field(min_length=1, max_length=72)
    target: Literal["self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"]
    reference_id: str | None = Field(default=None, max_length=40)
    unit: Literal["percent_atk", "flat"] | None = None
    detail: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def validate_action_shape(self) -> "SkillActionIR":
        if self.kind in _MAGNITUDE_KINDS and self.unit is None:
            raise ValueError("damage, heal, and shield actions require a unit")
        if self.kind not in _MAGNITUDE_KINDS and self.unit is not None:
            raise ValueError("only magnitude actions may declare a unit")
        if self.kind in _RESOURCE_KINDS | _STATE_KINDS and not self.reference_id:
            raise ValueError("resource and state actions require a reference_id")
        if self.kind not in _RESOURCE_KINDS | _STATE_KINDS and self.reference_id is not None:
            raise ValueError("this action kind cannot carry a reference_id")
        return self


class SkillModeIR(_StrictModel):
    name: str = Field(min_length=1, max_length=24)
    condition: str = Field(min_length=1, max_length=100)
    actions: list[SkillActionIR] = Field(min_length=1, max_length=3)
    numeric_fields: list[Literal[
        "action_time_seconds",
        "axis_duration_seconds",
        "first_beat_window_seconds",
        "maximum_gap_after_first_beat_seconds",
        "second_beat_gap_bonus_seconds",
    ]] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_mode_numeric_fields(self) -> "SkillModeIR":
        if len(set(self.numeric_fields)) != len(self.numeric_fields):
            raise ValueError("mode numeric fields must be unique")
        return self


class SkillMechanicIR(_StrictModel):
    status: Literal["DEFINED", "NO_SKILL"]
    name: str | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=160)
    input_type: Literal["direct_action", "passive_trigger", "support_switch", "reaction"] | None = None
    trigger: str = Field(default="", max_length=80)
    role_in_loop: Literal[
        "setup", "build", "payoff", "bridge", "follow_up", "support", "utility", "defense", "control", "resource"
    ] | None = None
    actions: list[SkillActionIR] = Field(default_factory=list, max_length=4)
    modes: list[SkillModeIR] = Field(default_factory=list, max_length=2)
    numeric_fields: list[Literal["cooldown_seconds", "charges", "action_time_seconds"]] = Field(
        default_factory=list, max_length=3
    )

    @model_validator(mode="after")
    def validate_skill_shape(self) -> "SkillMechanicIR":
        if self.status == "NO_SKILL":
            if any((self.name, self.input_type, self.trigger, self.role_in_loop, self.actions, self.modes, self.numeric_fields)):
                raise ValueError("NO_SKILL cannot contain a designed action")
            return self
        if not self.name or not self.name.strip() or not self.description.strip():
            raise ValueError("defined skills require a name and concise description")
        if self.input_type is None or not self.trigger.strip() or self.role_in_loop is None:
            raise ValueError("defined skills require input, trigger, and loop role")
        if not self.actions and not self.modes:
            raise ValueError("defined skills require at least one executable mechanic")
        mode_names = [mode.name for mode in self.modes]
        if len(set(mode_names)) != len(mode_names):
            raise ValueError("skill mode names must be unique")
        if len(set(self.numeric_fields)) != len(self.numeric_fields):
            raise ValueError("skill numeric fields must be unique")
        return self


class StateMechanicIR(_StrictModel):
    state_id: str = Field(pattern=_STATE_ID.pattern)
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=100)
    lifecycle: Literal["timed", "event_bound"]
    expires_on: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_lifecycle(self) -> "StateMechanicIR":
        if self.lifecycle == "event_bound" and not (self.expires_on and self.expires_on.strip()):
            raise ValueError("event-bound states require an explicit exit event")
        if self.lifecycle == "timed" and self.expires_on is not None:
            raise ValueError("timed state expiry is supplied by Stage C")
        return self


class CombatSkillKitMechanicIRV1(_StrictModel):
    """Stage B contract: named skill mechanics reference Stage A resources."""

    schema_version: Literal["combat_skillkit_skill_ir_v1"] = COMBAT_SKILLKIT_SKILL_IR_V1
    skills: dict[str, SkillMechanicIR] = Field(
        min_length=6,
        max_length=6,
        json_schema_extra={"propertyNames": {"enum": list(ALL_SKILL_SLOTS)}},
    )
    states: list[StateMechanicIR] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def validate_skill_slots(self) -> "CombatSkillKitMechanicIRV1":
        unknown = set(self.skills) - set(ALL_SKILL_SLOTS)
        missing = set(ALL_SKILL_SLOTS) - set(self.skills)
        if unknown or missing:
            raise ValueError("Stage B must define all five required slots and an explicit R decision")
        if any(self.skills[slot].status != "DEFINED" for slot in REQUIRED_SKILL_SLOTS):
            raise ValueError("all five required slots must be designed")
        state_ids = [state.state_id for state in self.states]
        if len(set(state_ids)) != len(state_ids):
            raise ValueError("state IDs must be unique")
        action_count = sum(
            len(skill.actions) + sum(len(mode.actions) for mode in skill.modes)
            for skill in self.skills.values()
        )
        mode_count = sum(len(skill.modes) for skill in self.skills.values())
        if action_count > 18 or mode_count > 6:
            raise ValueError("Stage B exceeds its bounded action or mode count")
        return self


class _SkillActionBaseIRV2(_StrictModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra=_action_event_schema)

    """Keep descriptive trigger text separate from the machine event ID."""

    machine_event: MachineEventIRV2 | None = Field(
        description="按 mechanic_contract 选择与 kind、槽位及状态前置条件兼容的事件。null 仅表示未实现意图。"
    )
    trigger_text: str = Field(min_length=1, max_length=64)
    target: Literal[
        "self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"
    ]
    detail: str = Field(default="", max_length=64)


class DamageActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["damage"]
    unit: Literal["percent_atk", "flat"]
    condition_state_id: str | None = Field(default=None, max_length=40)
    dynamic_scaling: "DynamicResourceScalingIRV1 | None" = None

    @model_validator(mode="after")
    def validate_dynamic_scaling_unit(self) -> "DamageActionIRV2":
        if self.dynamic_scaling is not None and self.unit != "percent_atk":
            raise ValueError("PER_RESOURCE_SPENT V1 only supports percent_atk Damage")
        return self


class HealActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["heal"]
    unit: Literal["percent_atk", "flat"]


class ShieldActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["shield"]
    unit: Literal["percent_atk", "flat"]


class ResourceGainActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["resource_gain"]
    reference_id: str = Field(min_length=1, max_length=40)


class ResourceSpendActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["resource_spend"]
    reference_id: str = Field(min_length=1, max_length=40)
    spend_policy: Literal["FIXED", "ALL_AVAILABLE"] = "FIXED"
    receipt_ref: str | None = Field(default=None, pattern=_RESOURCE_ID.pattern, max_length=64)
    minimum_spent_parameter_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,63}$", max_length=64)

    @model_validator(mode="after")
    def validate_receipt_policy(self) -> "ResourceSpendActionIRV2":
        if self.spend_policy == "ALL_AVAILABLE" and self.receipt_ref is None:
            raise ValueError("ALL_AVAILABLE requires a same-execution spend receipt")
        if self.minimum_spent_parameter_id is not None and self.receipt_ref is None:
            raise ValueError("minimum spend requires a receipt-bound resource spend")
        return self


class DynamicResourceScalingIRV1(_StrictModel):
    """A single bounded multiplier term driven by one committed spend receipt."""

    operator: Literal["PER_RESOURCE_SPENT"]
    receipt_ref: str = Field(pattern=_RESOURCE_ID.pattern, min_length=2, max_length=64)
    coefficient_parameter_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$", max_length=64)
    include_base: bool = True


DamageActionIRV2.model_rebuild()


class StateApplyActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["state_apply"]
    reference_id: str = Field(min_length=1, max_length=40)
    state_operation: Literal[
        "create", "create_if_marked_target_exists", "create_after_direct_hit", "create_after_legal_hit"
    ]


class StateConsumeActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["state_consume"]
    reference_id: str = Field(min_length=1, max_length=40)
    state_operation: Literal["consume_on_direct_hit", "consume_then_refresh"]


class StateClearActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["state_clear"]
    reference_id: str = Field(min_length=1, max_length=40)
    state_operation: Literal["clear"]


class TeamFollowupActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["team_followup"]


class InterruptActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["interrupt"]


class TriggerActionIRV2(_SkillActionBaseIRV2):
    kind: Literal["trigger"]


SkillActionIRV2 = Annotated[
    DamageActionIRV2
    | HealActionIRV2
    | ShieldActionIRV2
    | ResourceGainActionIRV2
    | ResourceSpendActionIRV2
    | StateApplyActionIRV2
    | StateConsumeActionIRV2
    | StateClearActionIRV2
    | TeamFollowupActionIRV2
    | InterruptActionIRV2
    | TriggerActionIRV2,
    Field(discriminator="kind"),
]


class PersistentStateIRV2(_StrictModel):
    state_id: str = Field(pattern=_STATE_ID.pattern)
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=80)
    lifecycle: Literal["persistent"]


class TimedStateIRV2(_StrictModel):
    state_id: str = Field(pattern=_STATE_ID.pattern)
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=80)
    lifecycle: Literal["timed"]


class EventBoundStateIRV2(_StrictModel):
    state_id: str = Field(pattern=_STATE_ID.pattern)
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=80)
    lifecycle: Literal["event_bound"]
    expires_on: MachineEventIRV2


StateMechanicIRV2 = Annotated[
    PersistentStateIRV2 | TimedStateIRV2 | EventBoundStateIRV2,
    Field(discriminator="lifecycle"),
]


class SkillModeIRV2(_StrictModel):
    name: str = Field(min_length=1, max_length=24)
    condition: str = Field(min_length=1, max_length=80)
    actions: list[SkillActionIRV2] = Field(min_length=1, max_length=4)
    numeric_fields: list[Literal[
        "action_time_seconds",
        "axis_duration_seconds",
        "first_beat_window_seconds",
        "maximum_gap_after_first_beat_seconds",
        "second_beat_gap_bonus_seconds",
    ]] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_mode_fields(self) -> "SkillModeIRV2":
        if len(set(self.numeric_fields)) != len(self.numeric_fields):
            raise ValueError("mode numeric fields must be unique")
        return self


class SkillMechanicIRV2(_StrictModel):
    # A passive can be implemented entirely by event rules. Keep the binding
    # through serialization instead of inventing a second, unconditional hit.
    reactive_rule_ids: list[str] = Field(default_factory=list, max_length=4, exclude_if=lambda ids: not ids)
    recast_window_ms: int | None = Field(default=None, strict=True, ge=1, le=60_000, exclude_if=lambda v: v is None)
    recast_repeats_gain: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    status: Literal["DEFINED", "NO_SKILL"]
    name: str | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=120)
    input_type: Literal["direct_action", "passive_trigger", "support_switch", "reaction"] | None = None
    trigger: str = Field(default="", max_length=64)
    role_in_loop: Literal[
        "setup", "build", "payoff", "bridge", "follow_up", "support", "utility", "defense", "control", "resource"
    ] | None = None
    activation_cost_mode: Literal["COOLDOWN", "CHARGES", "RESOURCE", "FREE"] | None = None
    actions: list[SkillActionIRV2] = Field(default_factory=list, max_length=4)
    modes: list[SkillModeIRV2] = Field(default_factory=list, max_length=2)
    numeric_fields: list[Literal["cooldown_seconds", "charges", "action_time_seconds"]] = Field(
        default_factory=list, max_length=3
    )

    @model_validator(mode="after")
    def validate_skill_shape(self) -> "SkillMechanicIRV2":
        if self.status == "NO_SKILL":
            if any((self.name, self.input_type, self.trigger, self.role_in_loop,
                    self.recast_window_ms, self.recast_repeats_gain,
                    self.activation_cost_mode, self.actions, self.modes, self.numeric_fields, self.reactive_rule_ids)):
                raise ValueError("NO_SKILL cannot contain a designed action")
            return self
        if not self.name or not self.name.strip() or not self.description.strip():
            raise ValueError("defined skills require a name and concise description")
        if self.input_type is None or not self.trigger.strip() or self.role_in_loop is None:
            raise ValueError("defined skills require input, trigger, and loop role")
        if self.reactive_rule_ids and (self.status != "DEFINED" or self.input_type != "passive_trigger"
                                       or self.actions or self.modes):
            raise ValueError("only a rule-only passive can bind reactive rules")
        if not self.actions and not self.modes and not self.reactive_rule_ids:
            raise ValueError("defined skills require at least one structured mechanic")
        if len(set(self.numeric_fields)) != len(self.numeric_fields):
            raise ValueError("skill numeric fields must be unique")
        if self.activation_cost_mode is not None:
            if self.activation_cost_mode == "COOLDOWN" and "cooldown_seconds" not in self.numeric_fields:
                raise ValueError("COOLDOWN activation requires cooldown_seconds")
            if self.activation_cost_mode == "CHARGES" and "charges" not in self.numeric_fields:
                raise ValueError("CHARGES activation requires charges")
            if self.activation_cost_mode == "RESOURCE" and not any(
                action.kind == "resource_spend" and action.machine_event == "on_use"
                for action in [*self.actions, *(nested for mode in self.modes for nested in mode.actions)]
            ):
                raise ValueError("RESOURCE activation requires an on_use resource spend")
            if self.activation_cost_mode == "FREE" and (
                {"cooldown_seconds", "charges"}.intersection(self.numeric_fields)
                or any(
                    action.kind == "resource_spend" and action.machine_event == "on_use"
                    for action in [*self.actions, *(nested for mode in self.modes for nested in mode.actions)]
                )
            ):
                raise ValueError("FREE activation cannot also declare cooldown, charges, or an on_use cost")
        return self


class CombatSkillKitMechanicIRV2(_StrictModel):
    """Current Stage B contract: typed actions and explicit machine events."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"description": _event_schema_description()})

    schema_version: Literal["combat_skillkit_skill_ir_v2"] = COMBAT_SKILLKIT_SKILL_IR_V2
    dynamic_resource_scaling_version: Literal["dynamic_resource_scaling_v1"] | None = None
    skills: dict[str, SkillMechanicIRV2] = Field(
        min_length=6,
        max_length=6,
        json_schema_extra={"propertyNames": {"enum": list(ALL_SKILL_SLOTS)}},
    )
    states: list[StateMechanicIRV2] = Field(default_factory=list, max_length=6)
    mechanic_program: MechanicProgramProposalV1 | None = None

    @model_validator(mode="after")
    def validate_skill_slots(self) -> "CombatSkillKitMechanicIRV2":
        unknown = set(self.skills) - set(ALL_SKILL_SLOTS)
        missing = set(ALL_SKILL_SLOTS) - set(self.skills)
        if unknown or missing:
            raise ValueError("Stage B must define all five required slots and an explicit R decision")
        if any(self.skills[slot].status != "DEFINED" for slot in REQUIRED_SKILL_SLOTS):
            raise ValueError("all five required slots must be designed")
        for slot in ("e", "q"):
            if self.skills[slot].activation_cost_mode is None:
                raise ValueError(f"skills.{slot}.activation_cost_mode must be explicit")
        state_ids = [state.state_id for state in self.states]
        if len(set(state_ids)) != len(state_ids):
            raise ValueError("state IDs must be unique")
        action_groups = [
            action
            for skill in self.skills.values()
            for action in [*skill.actions, *(nested for mode in skill.modes for nested in mode.actions)]
        ]
        if len(action_groups) > 18 or sum(len(skill.modes) for skill in self.skills.values()) > 6:
            raise ValueError("Stage B exceeds its bounded action or mode count")
        program = self.mechanic_program
        for slot, skill in self.skills.items():
            if skill.reactive_rule_ids and (slot != "passive" or not has_bound_passive_damage(skill.reactive_rule_ids, program)):
                raise ValueError("passive requires a bound conditional damage rule")
        if program is not None and program.dynamic_resource_scaling_version != self.dynamic_resource_scaling_version:
            raise ValueError("Stage B and Mechanic Program dynamic scaling versions must match")
        parameter_units = {
            item.parameter_id: item.unit for item in program.parameters
        } if program is not None else {}
        receipt_sources: dict[str, tuple[str, str | None, str]] = {}
        dynamic_consumers: list[tuple[str, str | None, DynamicResourceScalingIRV1]] = []
        for slot, skill in self.skills.items():
            groups = [(None, skill.actions), *((mode.name, mode.actions) for mode in skill.modes)]
            for mode_name, actions in groups:
                for action in actions:
                    if isinstance(action, ResourceSpendActionIRV2) and action.receipt_ref:
                        if self.dynamic_resource_scaling_version != "dynamic_resource_scaling_v1" or program is None:
                            raise ValueError("receipt-bound spends require explicit dynamic_resource_scaling_v1 opt-in")
                        if action.machine_event not in {"on_use", "legal_support_switch"}:
                            raise ValueError("receipt-bound spends must commit at skill use or legal Support switch")
                        if action.machine_event == "legal_support_switch" and slot != "support":
                            raise ValueError("legal_support_switch receipts are restricted to Support")
                        if action.minimum_spent_parameter_id is not None and parameter_units.get(action.minimum_spent_parameter_id) != "resource_units":
                            raise ValueError("minimum spend targets must use resource_units")
                        if action.receipt_ref in receipt_sources:
                            raise ValueError("spend receipt references must have one producer")
                        receipt_sources[action.receipt_ref] = (slot, mode_name, action.reference_id)
                    if isinstance(action, DamageActionIRV2) and action.dynamic_scaling is not None:
                        if self.dynamic_resource_scaling_version != "dynamic_resource_scaling_v1" or program is None:
                            raise ValueError("dynamic Damage requires explicit dynamic_resource_scaling_v1 opt-in")
                        if parameter_units.get(action.dynamic_scaling.coefficient_parameter_id) != "percent_atk_per_resource":
                            raise ValueError("PER_RESOURCE_SPENT requires a percent_atk_per_resource coefficient target")
                        if action.machine_event not in {"direct_hit", "on_use", "legal_support_switch"}:
                            raise ValueError("PER_RESOURCE_SPENT Damage requires a supported execution event")
                        if action.machine_event == "on_use" and slot != "r":
                            raise ValueError("on_use Damage is restricted to the explicitly configured R slot")
                        if action.machine_event == "legal_support_switch" and slot != "support":
                            raise ValueError("legal_support_switch Damage is restricted to Support")
                        dynamic_consumers.append((slot, mode_name, action.dynamic_scaling))
        for slot, mode_name, dynamic in dynamic_consumers:
            producer = receipt_sources.get(dynamic.receipt_ref)
            if producer is None:
                raise ValueError("dynamic Damage references an unknown spend receipt")
            if producer[:2] != (slot, mode_name):
                raise ValueError("spend receipts cannot cross skills or skill modes")
        return self


class CombatSkillKitAuthoringIRV1(_StrictModel):
    """Stage B creative proposal, independent of the interpreter's rule program.

    Notes preserve relationships that cannot be represented by the typed action
    vocabulary. They are design intent, not executable rules or evidence.
    """

    model_config = ConfigDict(extra="forbid", json_schema_extra={"description": _event_schema_description()})

    schema_version: Literal["combat_skillkit_authoring_ir_v1"] = COMBAT_SKILLKIT_AUTHORING_IR_V1
    skills: dict[str, SkillMechanicIRV2] = Field(
        min_length=6,
        max_length=6,
        json_schema_extra={"propertyNames": {"enum": list(ALL_SKILL_SLOTS)}},
    )
    states: list[StateMechanicIRV2] = Field(default_factory=list, max_length=6)
    mechanism_notes: list[str] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def validate_creative_content(self) -> "CombatSkillKitAuthoringIRV1":
        # Reuse the existing skill-content boundary, never the generic AST.
        authoring_to_mechanics(self)
        if any(not note.strip() or len(note) > 500 for note in self.mechanism_notes):
            raise ValueError("mechanism notes must be non-empty and at most 500 characters")
        return self


class RequestedSkillMechanicIRV2(SkillMechanicIRV2):
    """An explicit single-slot design request cannot repeat a NO_SKILL decision."""

    status: Literal["DEFINED"]


class CombatAuthoringSkillIRV1(_StrictModel):
    """One explicitly requested skill; application to a draft requires review."""

    schema_version: Literal["combat_authoring_skill_ir_v1"] = "combat_authoring_skill_ir_v1"
    slot: Literal["basic_attack", "passive", "e", "q", "support", "r"]
    skill: RequestedSkillMechanicIRV2 = Field(description="完整单技能设计，说明最多120字。用户主动创建R时返回DEFINED；R无需依赖核心资源，资源动作须符合Stage A绑定；R动作须有可执行的非null事件，状态消费须具备真实来源。不能仅返回触发意图。")

    @model_validator(mode="after")
    def require_design(self) -> "CombatAuthoringSkillIRV1":
        if self.skill.status != "DEFINED":
            raise ValueError("the requested skill must contain a design")
        return self


COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1 = "combat_skillkit_mechanic_intent_ir_v1"
COMBAT_AUTHORING_SKILL_INTENT_IR_V1 = "combat_authoring_skill_intent_ir_v1"

SkillTimingIntentIRV1 = Literal[
    "combat_start", "second_hit",
    "activation", "direct_hit", "support_entry", "state_consumed",
    "next_actor_direct_hit", "target_invalidated", "first_axis_beat", "second_axis_beat",
]

SKILL_TIMING_INTENT_TO_MACHINE_EVENT: dict[str, MachineEventIRV2] = {
    "combat_start": "combat_start",
    "second_hit": "second_hit",
    "activation": "on_use",
    "direct_hit": "direct_hit",
    "support_entry": "legal_support_switch",
    "state_consumed": "state_consumed",
    "next_actor_direct_hit": "next_actor_legal_direct_hit",
    "target_invalidated": "target_invalidated",
    "first_axis_beat": "axis_first_beat_bonus",
    "second_axis_beat": "axis_second_beat_bonus",
}
MACHINE_EVENT_TO_SKILL_TIMING_INTENT: dict[str, str] = {
    event: intent for intent, event in SKILL_TIMING_INTENT_TO_MACHINE_EVENT.items()
}

CONDITIONED_DAMAGE_RUNTIME_EVENT = "direct_hit"
AUTHORING_TARGET_TO_RUNTIME_TARGET = {
    "self": "owner",
    "enemy": "target",
    "selected_enemy": "target",
    "all_enemies": "all_enemies",
    "ally": "next_actor",
    "next_ally": "next_actor",
    "partner": "target",
    "team": "team",
}


def conditioned_damage_runtime_contract() -> dict[str, Any]:
    """Return the executable event boundary shared by prompts and validation."""

    return {
        "event_type": CONDITIONED_DAMAGE_RUNTIME_EVENT,
        "condition": "state_exists",
        "source_filters": ["skill_slot", "skill_mode"],
        "supported_source_skill_slots": list(MECHANIC_SKILL_SLOT_IDS),
        "source_event_semantics": (
            "Only accepted direct_hit events can trigger this rule. Each event identifies one target; "
            "a multi-target action must provide one direct_hit event per affected target."
        ),
        "operations": ["emit_effect:damage", "state_clear"],
        "target_mapping": dict(AUTHORING_TARGET_TO_RUNTIME_TARGET),
        "consume_semantics": (
            "When consume_state is true, each target-owned State is consumed at most once; "
            "the Generic Runtime still caps one rule at its bounded trigger ceiling."
        ),
        "mode_rule": "A skill Mode only qualifies the current source skill event; it cannot subscribe to a later slot's hit.",
        "expiry_rule": "Generic Runtime expires event_bound states before evaluating conditions on that event.",
        "creation_order": (
            "The State must already exist before the incoming direct_hit. A hit from a declared source slot/mode "
            "must not also create the State that the same event reads."
        ),
        "required_intent": "skill.reactive_damage with a namespaced State and explicit source_skill_slots",
    }


class ResourceReferenceIRV1(_StrictModel):
    """A wire-level Resource ID carrying an explicit namespace tag."""

    namespace: Literal["resource"]
    id: Annotated[str, StringConstraints(pattern=_RESOURCE_ID.pattern, min_length=2, max_length=40)]


class StateReferenceIRV1(_StrictModel):
    """A wire-level State ID carrying an explicit namespace tag."""

    namespace: Literal["state"]
    id: Annotated[str, StringConstraints(pattern=_STATE_ID.pattern, min_length=2, max_length=40)]


class _SkillActionIntentBaseIRV1(_StrictModel):
    """Creative action intent; runtime events are assigned by the compiler."""

    timing_intent: SkillTimingIntentIRV1 | None = None
    runtime_gap: str | None = Field(default=None, max_length=240)
    trigger_text: str = Field(min_length=1, max_length=64)
    target: Literal[
        "self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"
    ]
    detail: str = Field(default="", max_length=64, description="动作表现或效果的简短说明。")

    @model_validator(mode="after")
    def require_explicit_gap_without_timing(self) -> "_SkillActionIntentBaseIRV1":
        if (
            self.timing_intent is None
            and getattr(self, "kind", None) not in {"interrupt", "trigger"}
            and not (self.runtime_gap or "").strip()
        ):
            raise ValueError("an unmapped skill action requires an explicit Runtime gap")
        if self.timing_intent is not None and self.runtime_gap:
            raise ValueError("a Runtime-mapped action cannot also declare a mapping gap")
        return self


class DamageActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["damage"]
    timing_intent: SkillTimingIntentIRV1 | None = Field(
        default=None,
        description="按 mechanic_contract 选择真实触发时机。" + Q_AXIS_TIMING_GUIDANCE,
    )
    unit: Literal["percent_atk", "flat"]
    condition_state: StateReferenceIRV1 | None = None
    dynamic_scaling: DynamicResourceScalingIRV1 | None = None


class HealActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["heal"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    unit: Literal["percent_atk", "flat"]


class ShieldActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["shield"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    unit: Literal["percent_atk", "flat"]


class ResourceGainActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["resource_gain"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    resource: ResourceReferenceIRV1


class ResourceSpendActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["resource_spend"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    resource: ResourceReferenceIRV1
    spend_policy: Literal["FIXED", "ALL_AVAILABLE"] = "FIXED"
    receipt_ref: str | None = Field(default=None, pattern=_RESOURCE_ID.pattern, max_length=64)
    minimum_spent_parameter_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,63}$", max_length=64)

    @model_validator(mode="after")
    def validate_receipt_policy(self) -> "ResourceSpendActionIntentIRV1":
        if self.spend_policy == "ALL_AVAILABLE" and self.receipt_ref is None:
            raise ValueError("ALL_AVAILABLE requires a same-execution spend receipt")
        if self.minimum_spent_parameter_id is not None and self.receipt_ref is None:
            raise ValueError("minimum spend requires a receipt-bound Resource spend")
        return self


class StateApplyActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["state_apply"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    state: StateReferenceIRV1
    state_operation: Literal[
        "create", "create_if_marked_target_exists", "create_after_direct_hit", "create_after_legal_hit"
    ]


class StateConsumeActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["state_consume"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    state: StateReferenceIRV1
    state_operation: Literal["consume_on_direct_hit", "consume_then_refresh"]


class StateClearActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["state_clear"]
    timing_intent: SkillTimingIntentIRV1 | None = None
    state: StateReferenceIRV1
    state_operation: Literal["clear"]


class TeamFollowupActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["team_followup"]
    timing_intent: SkillTimingIntentIRV1 | None = None


class InterruptActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["interrupt"]


class TriggerActionIntentIRV1(_SkillActionIntentBaseIRV1):
    kind: Literal["trigger"]
    timing_intent: SkillTimingIntentIRV1 | None = None


SkillActionIntentIRV1 = Annotated[
    DamageActionIntentIRV1
    | HealActionIntentIRV1
    | ShieldActionIntentIRV1
    | ResourceGainActionIntentIRV1
    | ResourceSpendActionIntentIRV1
    | StateApplyActionIntentIRV1
    | StateConsumeActionIntentIRV1
    | StateClearActionIntentIRV1
    | TeamFollowupActionIntentIRV1
    | InterruptActionIntentIRV1
    | TriggerActionIntentIRV1,
    Field(
        discriminator="kind",
        description=(
            "一个动作是由 kind 判别的扁平对象；将 kind、触发、目标和该动作类型允许的字段直接放在同一对象中，"
            "不得再包入 damage 等嵌套对象，也不得添加未声明字段。"
        ),
    ),
]

# The normalizer and Provider guidance use the same discriminator branches as
# strict validation. No separate action type or field vocabulary is maintained.
_STAGE_B_ACTION_SCHEMA = TypeAdapter(SkillActionIntentIRV1).json_schema()
_STAGE_B_ACTION_FIELDS = {
    kind: frozenset(_STAGE_B_ACTION_SCHEMA["$defs"][ref.removeprefix("#/$defs/")]["properties"])
    for kind, ref in _STAGE_B_ACTION_SCHEMA["discriminator"]["mapping"].items()
}
_STAGE_B_COMMON_ACTION_FIELDS = frozenset.intersection(*_STAGE_B_ACTION_FIELDS.values())


class _StateIntentBaseIRV1(_StrictModel):
    """Shared identity and authoring text for a typed state declaration."""

    state: StateReferenceIRV1
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=80)


class TimedStateIntentIRV1(_StateIntentBaseIRV1):
    """A timed state; its duration is supplied by the numeric design stage."""

    lifecycle: Literal["timed"]
    expires_on_intent: None = Field(
        default=None,
        description="Timed states receive their duration parameter in Stage C; no event expiry is allowed.",
    )


class PersistentStateIntentIRV1(_StateIntentBaseIRV1):
    """A state retained until a declared action consumes or clears it."""

    lifecycle: Literal["persistent"]
    expires_on_intent: None = Field(
        default=None,
        description="Persistent states have no expiry event; a concrete action must consume or clear them.",
    )


class EventBoundStateIntentIRV1(_StateIntentBaseIRV1):
    """An event-bound state with one semantic expiry intent."""

    lifecycle: Literal["event_bound"]
    expires_on_intent: SkillTimingIntentIRV1 = Field(
        description="The semantic event that ends this state; slot-specific Runtime support is checked after parsing.",
    )


StateIntentIRV1 = Annotated[
    PersistentStateIntentIRV1 | TimedStateIntentIRV1 | EventBoundStateIntentIRV1,
    Field(discriminator="lifecycle"),
]


class SkillModeIntentIRV1(_StrictModel):
    name: str = Field(min_length=1, max_length=24)
    condition: str = Field(min_length=1, max_length=80)
    actions: list[SkillActionIntentIRV1] = Field(min_length=1, max_length=4)
    numeric_fields: list[Literal[
        "action_time_seconds", "axis_duration_seconds", "first_beat_window_seconds",
        "maximum_gap_after_first_beat_seconds", "second_beat_gap_bonus_seconds",
    ]] = Field(default_factory=list, max_length=5)


class ReactiveDamageIntentIRV1(_StrictModel):
    """Damage bound to a later direct-hit event and an existing state condition."""

    state: StateReferenceIRV1
    source_skill_slots: list[MechanicSkillSlot] = Field(
        min_length=1,
        max_length=6,
        description="Only these actual source skill slots can trigger this damage.",
    )
    source_mode_id: str | None = Field(default=None, min_length=1, max_length=24)
    target: Literal[
        "self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"
    ]
    unit: Literal["percent_atk", "flat"]
    growth_scaled: bool = True
    consume_state: bool = True
    maximum_triggers: int = Field(default=1, ge=1, le=32)
    trigger_text: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_event_binding(self) -> "ReactiveDamageIntentIRV1":
        if len(set(self.source_skill_slots)) != len(self.source_skill_slots):
            raise ValueError("reactive damage source skill slots must be unique")
        if self.consume_state and self.maximum_triggers != 1:
            raise ValueError("consuming reactive damage can trigger only once per state")
        if self.source_mode_id is not None and len(self.source_skill_slots) != 1:
            raise ValueError("a source mode must identify exactly one source skill slot")
        return self


class SkillMechanicIntentIRV1(_StrictModel):
    """High-level skill design separated from its Runtime event protocol."""

    recast_window_ms: int | None = Field(default=None, strict=True, ge=1, le=60_000, exclude_if=lambda v: v is None)
    recast_repeats_gain: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    status: Literal["DEFINED", "NO_SKILL"]
    name: str | None = Field(default=None, max_length=32)
    description: str = Field(
        default="",
        max_length=120,
        description=(
            "不超过 120 个字符的简短玩家可见规则摘要；完整机制应分解到触发条件、动作、模式和状态字段，"
            "不得截断原设计来满足上限。"
        ),
    )
    input_type: Literal["direct_action", "passive_trigger", "support_switch", "reaction"] | None = None
    trigger: str = Field(default="", max_length=64)
    role_in_loop: Literal[
        "setup", "build", "payoff", "bridge", "follow_up", "support", "utility", "defense", "control", "resource"
    ] | None = None
    activation_cost_mode: Literal["COOLDOWN", "CHARGES", "RESOURCE", "FREE"] | None = None
    actions: list[SkillActionIntentIRV1] = Field(default_factory=list, max_length=4)
    modes: list[SkillModeIntentIRV1] = Field(default_factory=list, max_length=2)
    reactive_damage: list[ReactiveDamageIntentIRV1] = Field(
        default_factory=list,
        max_length=4,
        description=(
            "State-conditioned damage triggered by a later direct-hit event. "
            "Use this for another skill's future hit; a Mode only selects actions for the current skill use."
        ),
    )
    numeric_fields: list[Literal["cooldown_seconds", "charges", "action_time_seconds"]] = Field(
        default_factory=list, max_length=3
    )

    @model_validator(mode="after")
    def validate_skill_intent(self) -> "SkillMechanicIntentIRV1":
        if self.status == "NO_SKILL":
            if any((self.name, self.input_type, self.trigger, self.role_in_loop,
                    self.recast_window_ms, self.recast_repeats_gain,
                    self.activation_cost_mode, self.actions, self.modes, self.reactive_damage,
                    self.numeric_fields)):
                raise ValueError("NO_SKILL cannot contain a designed action")
            return self
        if not self.name or not self.name.strip() or not self.description.strip():
            raise ValueError("defined skills require a name and concise description")
        if self.input_type is None or not self.trigger.strip() or self.role_in_loop is None:
            raise ValueError("defined skills require input, trigger, and loop role")
        if not self.actions and not self.modes and not self.reactive_damage:
            raise ValueError("defined skills require at least one structured mechanic intent")
        groups = [*self.actions, *(action for mode in self.modes for action in mode.actions)]
        if self.activation_cost_mode == "RESOURCE" and not any(
            isinstance(action, ResourceSpendActionIntentIRV1) and action.timing_intent == "activation"
            for action in groups
        ):
            raise ValueError("RESOURCE activation requires an activation-time resource spend intent")
        if self.activation_cost_mode == "FREE" and (
            {"cooldown_seconds", "charges"}.intersection(self.numeric_fields)
            or any(isinstance(action, ResourceSpendActionIntentIRV1) and action.timing_intent == "activation" for action in groups)
        ):
            raise ValueError("FREE activation cannot also declare cooldown, charges, or an activation resource cost")
        return self


class CombatSkillKitMechanicIntentIRV1(_StrictModel):
    """Stage B authoring intent compiled into the existing typed Skill IR V2."""

    schema_version: Literal["combat_skillkit_mechanic_intent_ir_v1"] = COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    dynamic_resource_scaling_version: Literal["dynamic_resource_scaling_v1"] | None = None
    skills: dict[str, SkillMechanicIntentIRV1] = Field(
        min_length=6, max_length=6,
        json_schema_extra={"propertyNames": {"enum": list(ALL_SKILL_SLOTS)}},
    )
    states: list[StateIntentIRV1] = Field(default_factory=list, max_length=6)
    mechanism_notes: list[str] = Field(default_factory=list, max_length=24)
    mechanic_program: MechanicProgramProposalV1 | None = None

    @model_validator(mode="after")
    def validate_complete_slots(self) -> "CombatSkillKitMechanicIntentIRV1":
        if set(self.skills) != set(ALL_SKILL_SLOTS):
            raise ValueError("Stage B must define five required slots and an explicit R decision")
        if any(self.skills[slot].status != "DEFINED" for slot in REQUIRED_SKILL_SLOTS):
            raise ValueError("all required slots must contain a design")
        if len({item.state.id for item in self.states}) != len(self.states):
            raise ValueError("Stage B state IDs must be unique")
        has_receipt_action = any(
            isinstance(action, ResourceSpendActionIntentIRV1) and action.receipt_ref is not None
            or isinstance(action, DamageActionIntentIRV1) and action.dynamic_scaling is not None
            for skill in self.skills.values()
            for action in [*skill.actions, *(nested for mode in skill.modes for nested in mode.actions)]
        )
        program_version = self.mechanic_program.dynamic_resource_scaling_version if self.mechanic_program else None
        if has_receipt_action and self.dynamic_resource_scaling_version != "dynamic_resource_scaling_v1":
            raise ValueError("receipt-bound actions require explicit dynamic_resource_scaling_v1 opt-in")
        if self.dynamic_resource_scaling_version != program_version:
            raise ValueError("Stage B Intent and Mechanic Program scaling versions must match")
        if has_receipt_action and self.mechanic_program is None:
            raise ValueError("receipt-bound actions require a Mechanic Program parameter contract")
        return self


class RequestedSkillMechanicIntentIRV1(SkillMechanicIntentIRV1):
    status: Literal["DEFINED"]


class CombatAuthoringSkillIntentIRV1(_StrictModel):
    """One scoped skill intent; semantic references compile before review."""

    schema_version: Literal["combat_authoring_skill_intent_ir_v1"] = COMBAT_AUTHORING_SKILL_INTENT_IR_V1
    slot: Literal["basic_attack", "passive", "e", "q", "support", "r"]
    skill: SkillMechanicIntentIRV1
    state_definitions: list[StateIntentIRV1] = Field(default_factory=list, max_length=6)


class CombatAuthoringNameCandidateV1(_StrictModel):
    """One reviewable display-name suggestion; it contains no design fields."""

    name: str = Field(min_length=1, max_length=80, description="可直接展示的名称；不限制常见长度、标点、语言或构词方式，不得把解释或战斗字段塞入名称。")
    rationale: str = Field(min_length=1, max_length=240, description="简短备注即可；不要求典故、人物关联、机制解释或完整论证。没有特定解释时可写“纯语感选择”。")
    style: str = Field(min_length=1, max_length=80, description="可简短标注风格；没有特定风格时可写“未指定”。不要求候选之间相同或不同。")
    theme_association: str = Field(min_length=1, max_length=160, description="关联备注；名称不必关联人物、文化或机制。没有特定关联时可写“无特定关联”。")


class CombatAuthoringNameItemV1(_StrictModel):
    """Name candidates for one stable skill slot or constellation ID."""

    target_id: str = Field(min_length=1, max_length=32)
    # A single useful candidate is reviewable; the model must not pad a weak set.
    candidates: list[CombatAuthoringNameCandidateV1] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def require_distinct_names(self) -> "CombatAuthoringNameItemV1":
        names = [candidate.name.strip().casefold() for candidate in self.candidates]
        if len(set(names)) != len(names):
            raise ValueError("name candidates must be distinct")
        return self


class CombatAuthoringNameIRV1(_StrictModel):
    """Strict output contract for independent, display-name-only proposals."""

    schema_version: Literal["combat_authoring_name_ir_v1"] = COMBAT_AUTHORING_NAME_IR_V1
    target_type: Literal["skill", "constellation", "skill_group", "constellation_group"]
    target_id: str | None = Field(default=None, max_length=32)
    items: list[CombatAuthoringNameItemV1] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def require_unique_targets(self) -> "CombatAuthoringNameIRV1":
        target_ids = [item.target_id for item in self.items]
        if len(set(target_ids)) != len(target_ids):
            raise ValueError("name proposal target IDs must be unique")
        is_group = self.target_type in {"skill_group", "constellation_group"}
        if is_group and self.target_id is not None:
            raise ValueError("group proposals must not set a single target ID")
        if not is_group and (self.target_id is None or len(self.items) != 1):
            raise ValueError("single-target proposals must contain exactly one item")
        return self


class AuthoringDraftSkill(_StrictModel):
    """Editable text recovered even when a containing response is invalid."""

    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=4000)
    trigger: str = Field(default="", max_length=1000)
    actions: list[str] = Field(default_factory=list, max_length=24)
    required_numeric_fields: list[str] = Field(default_factory=list, max_length=24)
    typed_mechanic: SkillMechanicIRV2 | None = None
    mechanic_binding_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_required_numeric_fields(self) -> "AuthoringDraftSkill":
        if len(set(self.required_numeric_fields)) != len(self.required_numeric_fields):
            raise ValueError("authoring skill numeric field requirements must be unique")
        if any(not re.fullmatch(
            r"(?:skill|mode)_(?:basic_attack|normal_attack|passive|e|q|support|r)_[a-z0-9_]+",
            item,
        ) for item in self.required_numeric_fields):
            raise ValueError("authoring skill numeric field requirement has an invalid stable ID")
        return self


class AuthoringNumericEntry(_StrictModel):
    """A stable, explicitly named design value; no implied runtime semantics."""

    authoring_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,79}$")
    label: str = Field(min_length=1, max_length=120)
    value: _BOUNDED_DECIMAL
    unit: str = Field(min_length=1, max_length=40)
    # A catalog target binds a new authoring value to a saved mechanism, not to its display name.
    target_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,159}$")
    target_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    level_12: _BOUNDED_DECIMAL | None = None
    level_15: _BOUNDED_DECIMAL | None = None
    level_values: list[_BOUNDED_DECIMAL] = Field(default_factory=list, max_length=15)

    @model_validator(mode="after")
    def validate_curve_anchors(self) -> "AuthoringNumericEntry":
        if self.level_values and len(self.level_values) != MAX_SKILL_LEVEL:
            raise ValueError("expanded authoring curve must cover levels 1–15")
        if self.level_12 is not None and self.level_12 < 0 or self.level_15 is not None and self.level_15 < 0:
            raise ValueError("growth anchor values must be non-negative")
        return self


class AuthoringConstellation(_StrictModel):
    id: Literal["C1", "C2", "C3", "C4", "C5", "C6"]
    name: str = Field(default="", max_length=120)
    effect: str = Field(default="", max_length=2000)
    progression_modifiers: Any = None
    q_mode_overrides: list["AxisModeOverrideIRV2"] = Field(default_factory=list, max_length=2)
    target_reassignment_on_invalidation: bool = False
    axis_followup: "AxisFollowupIRV2 | None" = None
    mechanic_modifiers: list[MechanicRuleModifierV1] = Field(default_factory=list, max_length=8)
    numeric_target_modifiers: list["ConstellationNumericTargetModifierIRV1"] = Field(default_factory=list, max_length=8)
    mechanic_binding_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_numeric_target_modifiers(self) -> "AuthoringConstellation":
        modifier_ids = [item.modifier_id for item in self.numeric_target_modifiers]
        target_ids = [item.target_id for item in self.numeric_target_modifiers]
        if len(set(modifier_ids)) != len(modifier_ids) or len(set(target_ids)) != len(target_ids):
            raise ValueError("Stage C numeric modifiers must use unique IDs and targets per constellation")
        return self


class CombatAuthoringNumericIRV1(_StrictModel):
    schema_version: Literal["combat_authoring_numeric_ir_v1"] = "combat_authoring_numeric_ir_v1"
    values: list[AuthoringNumericEntry] = Field(default_factory=list, max_length=80)
    constellations: list[AuthoringConstellation] = Field(default_factory=list, max_length=6)
    rotations: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def unique_ids(self) -> "CombatAuthoringNumericIRV1":
        if len({item.authoring_id for item in self.values}) != len(self.values):
            raise ValueError("numeric authoring IDs must be unique")
        if len({item.id for item in self.constellations}) != len(self.constellations):
            raise ValueError("constellation IDs must be unique")
        return self


class CombatNumericParameterRationaleV1(_StrictModel):
    """A concise, reviewable design hypothesis for one proposed numeric value."""

    authoring_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,79}$")
    purpose: str = Field(min_length=1, max_length=320)
    role_fit: str = Field(min_length=1, max_length=320)
    relative_strength: str = Field(min_length=1, max_length=320)
    growth_basis: str = Field(min_length=1, max_length=320)
    rotation_impact: str = Field(min_length=1, max_length=320)
    balance_risk: str = Field(min_length=1, max_length=320)


class CombatNumericCalibrationChangeV1(_StrictModel):
    """An explicit Stage C change to one balance-only target."""

    target_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,159}$")
    before: _BOUNDED_DECIMAL
    after: _BOUNDED_DECIMAL
    reason: str = Field(min_length=1, max_length=320)
    affected_design: str = Field(min_length=1, max_length=320)
    mechanism_impact: Literal["NONE"] = "NONE"

    @model_validator(mode="after")
    def require_actual_change(self) -> "CombatNumericCalibrationChangeV1":
        if self.before == self.after:
            raise ValueError("calibration change must alter its target value")
        return self


class CombatNumericDesignBasisV1(_StrictModel):
    """Model-authored design hypotheses, kept separate from accepted numeric data."""

    summary: str = Field(min_length=1, max_length=800)
    role_assessment: str = Field(min_length=1, max_length=600)
    relative_strength_assessment: str = Field(min_length=1, max_length=600)
    resource_loop_assessment: str = Field(min_length=1, max_length=600)
    output_contribution_assessment: str = Field(min_length=1, max_length=600)
    growth_assessment: str = Field(min_length=1, max_length=600)
    constellation_assessment: str = Field(min_length=1, max_length=600)
    balance_risks: list[str] = Field(default_factory=list, max_length=8)
    calculation_limits: list[str] = Field(default_factory=list, max_length=12)
    parameter_rationales: list[CombatNumericParameterRationaleV1] = Field(default_factory=list, max_length=80)
    calibration_changes: list[CombatNumericCalibrationChangeV1] = Field(default_factory=list, max_length=40)
    mechanism_adjustment_suggestions: list[str] = Field(default_factory=list, max_length=8)


class CombatAuthoringNumericProposalIRV2(_StrictModel):
    """Numeric proposal contract with explicit design rationale, not draft state."""

    schema_version: Literal["combat_authoring_numeric_proposal_ir_v2"] = COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
    values: list[AuthoringNumericEntry] = Field(default_factory=list, max_length=80)
    constellations: list[AuthoringConstellation] = Field(default_factory=list, max_length=6)
    rotations: list[str] = Field(default_factory=list, max_length=8)
    design_basis: CombatNumericDesignBasisV1

    @model_validator(mode="after")
    def validate_rationale_targets(self) -> "CombatAuthoringNumericProposalIRV2":
        value_ids = [item.authoring_id for item in self.values]
        rationale_ids = [item.authoring_id for item in self.design_basis.parameter_rationales]
        if len(set(value_ids)) != len(value_ids):
            raise ValueError("numeric authoring IDs must be unique")
        if len(set(rationale_ids)) != len(rationale_ids):
            raise ValueError("numeric design rationale IDs must be unique")
        if set(value_ids) != set(rationale_ids):
            raise ValueError("every numeric proposal value must have exactly one matching design rationale")
        if len({item.id for item in self.constellations}) != len(self.constellations):
            raise ValueError("constellation IDs must be unique")
        return self

    def numeric_ir(self) -> CombatAuthoringNumericIRV1:
        """Strip proposal-only explanation before it can enter the saved draft."""

        return CombatAuthoringNumericIRV1(
            values=self.values,
            constellations=self.constellations,
            rotations=self.rotations,
        )


class CombatAuthoringFinalizationV1(_StrictModel):
    """Persist creative sign-off separately from Runtime compilation and evidence."""

    status: Literal["IN_PROGRESS", "FINALIZED"] = "IN_PROGRESS"
    finalized_at: str | None = None
    finalized_revision: int | None = None
    source_revision: int | None = None
    design_id: str | None = None
    content_version: int | None = None
    content_digest: str | None = None
    runtime_gap_acknowledgement_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class CombatAuthoringSavedDesignPlanV1(_StrictModel):
    """Persist one reviewed prose plan without implying Typed or Runtime completion."""

    schema_version: Literal["combat_design_first_saved_plan_v1"] = "combat_design_first_saved_plan_v1"
    source_run_id: str = Field(min_length=1, max_length=64)
    source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    original_markdown: str = Field(min_length=1)
    reviewed_markdown: str = Field(min_length=1)
    saved_at: str = Field(min_length=1, max_length=64)
    engineering_status: Literal["NOT_ENGINEERED"] = "NOT_ENGINEERED"
    draft_revision: int | None = Field(default=None, ge=1)


class AuthoringCreativeSkillV1(BaseModel):
    """Tolerant human-readable skill entry for creative-only authoring (no Runtime DSL)."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=4000)
    trigger: str = Field(min_length=1, max_length=1000)
    actions: list[str] = Field(min_length=1, max_length=16)
    numeric_hints: list[str] = Field(default_factory=list, max_length=12)


class AuthoringCreativeResourceV1(BaseModel):
    model_config = ConfigDict(extra="ignore")

    resource_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    purpose: str = Field(min_length=1, max_length=320)
    capacity_hint: str = Field(default="", max_length=120)


class AuthoringCreativeCoreMechanicV1(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=120)
    rule: str = Field(min_length=1, max_length=600)
    trigger: str = Field(min_length=1, max_length=320)
    payoff: str = Field(min_length=1, max_length=320)
    limitation: str = Field(min_length=1, max_length=320)


class AuthoringCreativeConstellationV1(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Literal["C1", "C2", "C3", "C4", "C5", "C6"]
    name: str = Field(min_length=1, max_length=120)
    effect: str = Field(min_length=1, max_length=2000)


class AuthoringCreativeCombatIdentityV1(BaseModel):
    model_config = ConfigDict(extra="ignore")

    element: str = Field(min_length=1, max_length=40)
    combat_profession: str = Field(min_length=1, max_length=40)
    team_role: str = Field(min_length=1, max_length=80)
    rarity_tier: str = Field(default="", max_length=24)


class CombatAuthoringCreativeKitV1(BaseModel):
    """Step 1 creative-only full kit proposal (skills + C1-C6 + core concept, no Runtime DSL)."""

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["combat_authoring_creative_kit_v1"] = COMBAT_AUTHORING_CREATIVE_KIT_V1
    combat_identity: AuthoringCreativeCombatIdentityV1
    core_mechanic: AuthoringCreativeCoreMechanicV1
    core_loop: str = Field(min_length=1, max_length=800)
    resources: list[AuthoringCreativeResourceV1] = Field(default_factory=list, max_length=6)
    design_tradeoffs: list[str] = Field(default_factory=list, max_length=6)
    r_status: Literal["DEFINED", "NO_SKILL"] = "NO_SKILL"
    skills: dict[str, AuthoringCreativeSkillV1] = Field(min_length=5, max_length=6)
    states: list[str] = Field(default_factory=list, max_length=16)
    constellations: list[AuthoringCreativeConstellationV1] = Field(min_length=6, max_length=6)
    rotations: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_creative_kit_completeness(self) -> "CombatAuthoringCreativeKitV1":
        unknown = set(self.skills) - set(ALL_SKILL_SLOTS)
        if unknown:
            raise ValueError(f"unknown skill slots: {sorted(unknown)}")
        missing = [slot for slot in REQUIRED_SKILL_SLOTS if slot not in self.skills]
        if missing:
            raise ValueError(f"missing required skill slots: {missing}")
        if self.r_status == "DEFINED" and "r" not in self.skills:
            raise ValueError("r_status is DEFINED but skills.r is missing")
        if self.r_status == "NO_SKILL" and "r" in self.skills:
            self.skills.pop("r", None)
        ids = [item.id for item in self.constellations]
        if set(ids) != {"C1", "C2", "C3", "C4", "C5", "C6"}:
            raise ValueError("constellations must contain each of C1 through C6 exactly once")
        return self


class AuthoringCreativeNumericItemV1(BaseModel):
    """One creative numeric parameter (expanded to 1-15 deterministically on server)."""

    model_config = ConfigDict(extra="ignore")

    authoring_id: str = Field(min_length=1, max_length=80)
    skill_slot: str | None = Field(default=None, max_length=32)
    label: str = Field(min_length=1, max_length=120)
    value: Decimal
    unit: str = Field(min_length=1, max_length=40)
    growth_scaled: bool = False
    level_12: Decimal | None = None
    level_15: Decimal | None = None
    rationale: str = Field(default="", max_length=400)


class CombatAuthoringCreativeNumericV1(BaseModel):
    """Step 2 creative-only single-pass V1.1 numeric proposal."""

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["combat_authoring_creative_numeric_v1"] = COMBAT_AUTHORING_CREATIVE_NUMERIC_V1
    values: list[AuthoringCreativeNumericItemV1] = Field(min_length=1, max_length=60)
    rotations: list[str] = Field(default_factory=list, max_length=8)
    design_notes: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_unique_ids(self) -> "CombatAuthoringCreativeNumericV1":
        seen: set[str] = set()
        deduped: list[AuthoringCreativeNumericItemV1] = []
        for item in self.values:
            key = item.authoring_id
            if key in seen:
                suffix = 2
                while f"{key}_{suffix}" in seen:
                    suffix += 1
                item = item.model_copy(update={"authoring_id": f"{key}_{suffix}"})
            seen.add(item.authoring_id)
            deduped.append(item)
        self.values = deduped
        return self


_V1_1_LEVEL_RATIO = Decimal("1.06")
_V1_1_LV12_FACTOR = _V1_1_LEVEL_RATIO ** 11


def expand_v1_1_creative_numeric_entry(item: AuthoringCreativeNumericItemV1) -> AuthoringNumericEntry:
    """Deterministically expand one creative numeric item with V1.1 1.06^(Lv-1) curve."""
    unit_clean = item.unit.strip() or "flat"
    unit_lower = unit_clean.lower()
    is_scaled = item.growth_scaled or (
        unit_lower in {"%atk", "percent_atk", "%攻击力", "%atk/层", "percent_atk_per_resource"}
        and item.level_12 is not None
    )
    if not is_scaled or item.value <= 0:
        return AuthoringNumericEntry(
            authoring_id=item.authoring_id,
            label=item.label,
            value=item.value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            if item.value != item.value.to_integral_value()
            else item.value,
            unit=unit_clean,
            level_12=None,
            level_15=None,
            level_values=[],
        )

    base_lv1 = item.value
    if item.level_12 is not None and item.level_12 > 0:
        ratio = item.level_12 / base_lv1 if base_lv1 > 0 else Decimal("0")
        if ratio < Decimal("1.80") or ratio > Decimal("2.10"):
            base_lv1 = item.level_12 / _V1_1_LV12_FACTOR
    levels = [
        (base_lv1 * (_V1_1_LEVEL_RATIO ** (lv - 1))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        for lv in range(1, MAX_SKILL_LEVEL + 1)
    ]
    return AuthoringNumericEntry(
        authoring_id=item.authoring_id,
        label=item.label,
        value=levels[0],
        unit=unit_clean,
        level_12=levels[11],
        level_15=levels[14],
        level_values=levels,
    )


def normalize_creative_kit_payload(payload: Any) -> Any:
    """Normalize harmless formatting variations before CombatAuthoringCreativeKitV1 validation."""
    if not isinstance(payload, Mapping):
        return payload
    data = copy.deepcopy(dict(payload))
    data["schema_version"] = COMBAT_AUTHORING_CREATIVE_KIT_V1

    if isinstance(data.get("r_status"), str):
        raw_r = data["r_status"].strip().upper()
        data["r_status"] = "DEFINED" if raw_r in {"DEFINED", "ENABLED", "YES", "TRUE"} else "NO_SKILL"

    skills = data.get("skills")
    if isinstance(skills, dict):
        cleaned_skills: dict[str, Any] = {}
        for slot, raw in skills.items():
            if slot not in ALL_SKILL_SLOTS or not isinstance(raw, Mapping):
                continue
            item = dict(raw)
            if slot == "r" and (
                data.get("r_status") == "NO_SKILL"
                or not str(item.get("name") or "").strip()
                or str(item.get("status") or "").strip().upper() == "NO_SKILL"
            ):
                continue
            raw_actions = item.get("actions")
            if isinstance(raw_actions, str):
                item["actions"] = [line.strip(" -•·") for line in raw_actions.splitlines() if line.strip()]
            elif isinstance(raw_actions, list):
                item["actions"] = [str(line).strip() for line in raw_actions if str(line).strip()]
            if not item.get("actions") and str(item.get("description") or "").strip():
                item["actions"] = [str(item["description"]).strip()[:300]]
            if not str(item.get("trigger") or "").strip():
                item["trigger"] = "按技能操作时机触发。"
            cleaned_skills[slot] = item
        if "r" in cleaned_skills and data.get("r_status") != "DEFINED":
            data["r_status"] = "DEFINED"
        elif "r" not in cleaned_skills:
            data["r_status"] = "NO_SKILL"
        data["skills"] = cleaned_skills

    include_r = data.get("r_status") == "DEFINED"
    c3_fixed = (
        CONSTELLATION_3_FIXED_EFFECT_WITH_R
        if include_r
        else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    )
    raw_constellations = data.get("constellations")
    if isinstance(raw_constellations, list):
        by_id: dict[str, dict[str, Any]] = {}
        for idx, item in enumerate(raw_constellations):
            if not isinstance(item, Mapping):
                continue
            entry = dict(item)
            cid = str(entry.get("id") or f"C{idx + 1}").strip().upper()
            if cid not in {"C1", "C2", "C3", "C4", "C5", "C6"}:
                continue
            entry["id"] = cid
            if cid == "C3":
                entry["effect"] = c3_fixed
                if not str(entry.get("name") or "").strip():
                    entry["name"] = "三命·核心精进"
            by_id[cid] = entry
        if "C3" not in by_id and len(by_id) == 5:
            by_id["C3"] = {"id": "C3", "name": "三命·核心精进", "effect": c3_fixed}
        ordered = [by_id[f"C{i}"] for i in range(1, 7) if f"C{i}" in by_id]
        if len(ordered) == 6:
            data["constellations"] = ordered

    for list_key in ("states", "rotations", "design_tradeoffs"):
        raw_list = data.get(list_key)
        if isinstance(raw_list, str):
            data[list_key] = [line.strip(" -•·") for line in raw_list.splitlines() if line.strip()]
        elif isinstance(raw_list, list):
            data[list_key] = [str(line).strip() for line in raw_list if str(line).strip()]
    return data


def normalize_creative_numeric_payload(payload: Any) -> Any:
    """Normalize harmless formatting variations before CombatAuthoringCreativeNumericV1 validation."""
    if not isinstance(payload, Mapping):
        return payload
    data = copy.deepcopy(dict(payload))
    data["schema_version"] = COMBAT_AUTHORING_CREATIVE_NUMERIC_V1
    raw_values = data.get("values")
    if isinstance(raw_values, list):
        cleaned: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_values):
            if not isinstance(item, Mapping):
                continue
            entry = dict(item)
            raw_id = str(entry.get("authoring_id") or entry.get("target_id") or f"param_{idx + 1}").strip()
            slug = re.sub(r"[^A-Za-z0-9_]+", "_", raw_id).strip("_").lower() or f"param_{idx + 1}"
            entry["authoring_id"] = slug[:80]
            if not str(entry.get("label") or "").strip():
                entry["label"] = entry["authoring_id"]
            if not str(entry.get("unit") or "").strip():
                entry["unit"] = "flat"
            for num_key in ("value", "level_12", "level_15"):
                raw_num = entry.get(num_key)
                if isinstance(raw_num, str):
                    stripped = raw_num.strip().rstrip("%s秒层点次xX").strip()
                    try:
                        entry[num_key] = Decimal(stripped)
                    except Exception:
                        if num_key != "value":
                            entry[num_key] = None
            cleaned.append(entry)
        data["values"] = cleaned
    for list_key in ("rotations", "design_notes"):
        raw_list = data.get(list_key)
        if isinstance(raw_list, str):
            data[list_key] = [line.strip(" -•·") for line in raw_list.splitlines() if line.strip()]
        elif isinstance(raw_list, list):
            data[list_key] = [str(line).strip() for line in raw_list if str(line).strip()]
    return data


def build_creative_only_authoring_draft_payload(
    *,
    run_id: str,
    character_name: str,
    creative_brief: str,
    creative_kit: CombatAuthoringCreativeKitV1,
    creative_numeric: CombatAuthoringCreativeNumericV1,
    existing_display_name: str = "",
) -> dict[str, Any]:
    """Assemble a complete, editable CombatAuthoringDraftV1 payload on the CREATIVE_ONLY track."""
    skills: dict[str, AuthoringDraftSkill] = {}
    for slot, item in creative_kit.skills.items():
        skills[slot] = AuthoringDraftSkill(
            name=item.name.strip(),
            description=item.description.strip(),
            trigger=item.trigger.strip(),
            actions=[action.strip() for action in item.actions if action.strip()],
            required_numeric_fields=[],
        )
    expanded_values = [expand_v1_1_creative_numeric_entry(item) for item in creative_numeric.values]
    constellations = [
        AuthoringConstellation(id=item.id, name=item.name.strip(), effect=item.effect.strip())
        for item in creative_kit.constellations
    ]
    rotations = creative_numeric.rotations or creative_kit.rotations
    numeric_ir = CombatAuthoringNumericIRV1(
        values=expanded_values,
        constellations=constellations,
        rotations=rotations[:8],
    )
    core_concept = {
        "schema_version": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "combat_identity": creative_kit.combat_identity.model_dump(mode="json"),
        "core_mechanic": creative_kit.core_mechanic.model_dump(mode="json"),
        "core_loop": creative_kit.core_loop.strip(),
        "resources": [
            {
                "resource_id": res.resource_id.strip(),
                "name": res.name.strip(),
                "purpose": res.purpose.strip(),
                "capacity_hint": res.capacity_hint.strip(),
            }
            for res in creative_kit.resources
        ],
        "design_tradeoffs": list(creative_kit.design_tradeoffs[:4]),
    }
    draft = CombatAuthoringDraftV1(
        run_id=run_id,
        character_name=character_name,
        display_name=existing_display_name or f"{character_name} · 策划直出方案",
        creative_brief=creative_brief[:12000],
        authoring_track="CREATIVE_ONLY",
        combat_identity=creative_kit.combat_identity.model_dump(mode="json"),
        skills=skills,
        core_concept=core_concept,
        mechanism_notes=list(creative_numeric.design_notes[:24]),
        states=list(creative_kit.states[:24]),
        r_status=creative_kit.r_status,
        numeric=numeric_ir,
        standard_growth_curve={
            "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
            "formula": "1.06^(Lv-1)",
            "lv12_multiplier": "1.898",
            "lv15_multiplier": "2.261",
        },
    )
    return draft.model_dump(mode="json")


class CombatAuthoringDraftV1(_StrictModel):
    schema_version: Literal["combat_authoring_draft_v1"] = "combat_authoring_draft_v1"
    run_id: str = Field(min_length=1, max_length=64)
    character_name: str = Field(default="", max_length=120)
    display_name: str = Field(default="", max_length=80)
    creative_brief: str = Field(default="", max_length=12000)
    authoring_track: Literal["TYPED_RUNTIME", "CREATIVE_ONLY"] | None = None
    combat_identity: dict[str, Any] = Field(default_factory=dict)
    skills: dict[str, AuthoringDraftSkill] = Field(default_factory=dict)
    core_concept: dict[str, Any] | None = None
    design_first_plan: CombatAuthoringSavedDesignPlanV1 | None = None
    design_first_plan_history: list[CombatAuthoringSavedDesignPlanV1] = Field(default_factory=list)
    mechanism_notes: list[str] = Field(default_factory=list, max_length=24)
    states: list[str] = Field(default_factory=list, max_length=24)
    typed_states: list[StateMechanicIRV2] | None = None
    typed_states_binding_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    typed_mechanic_program: MechanicProgramProposalV1 | None = None
    typed_mechanic_source_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    approved_mechanic_decisions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    mechanism_gap: bool = False
    r_status: Literal["DEFINED", "NO_SKILL", "UNKNOWN"] = "UNKNOWN"
    numeric: CombatAuthoringNumericIRV1 | None = None
    stage_c_proposal: dict[str, Any] | None = None
    skill_growth_curves: dict[str, dict[str, list[Decimal]]] = Field(default_factory=dict)
    standard_growth_curve: dict[str, Any] | None = None
    source_artifact_id: str | None = Field(default=None, max_length=32)
    finalization: CombatAuthoringFinalizationV1 = Field(default_factory=CombatAuthoringFinalizationV1)

    @model_validator(mode="after")
    def validate_slots(self) -> "CombatAuthoringDraftV1":
        if set(self.skills) - set(ALL_SKILL_SLOTS):
            raise ValueError("draft contains an unknown skill slot")
        for slot, curves in self.skill_growth_curves.items():
            if slot not in ALL_SKILL_SLOTS or any(len(values) != MAX_SKILL_LEVEL for values in curves.values()):
                raise ValueError("expanded skill curves must use known slots and levels 1–15")
        return self

    def missing_slots(self) -> list[str]:
        return [
            slot for slot in REQUIRED_SKILL_SLOTS
            if slot not in self.skills
            or not self.skills[slot].name.strip()
            or not self.skills[slot].description.strip()
            or not self.skills[slot].trigger.strip()
            or not any(action.strip() for action in self.skills[slot].actions)
        ]


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def authoring_skill_mechanic_binding_fingerprint(skill: AuthoringDraftSkill) -> str | None:
    """Bind machine semantics to the trigger/action text shown to the author.

    Skill names and descriptions are presentation fields. Editing either does
    not change mechanics; editing the trigger or action projection requires an
    explicit structure update or a human confirmation that the change is only
    wording.
    """
    if skill.typed_mechanic is None:
        return None
    mechanic = skill.typed_mechanic.model_dump(mode="json", exclude={"name", "description"})
    return _fingerprint({
        "mechanic": mechanic,
        "trigger": skill.trigger,
        "actions": skill.actions,
        "required_numeric_fields": skill.required_numeric_fields,
    })


def authoring_skill_mechanic_status(skill: AuthoringDraftSkill) -> str:
    """Return current/missing/stale without mutating or migrating a saved draft."""
    if skill.typed_mechanic is None:
        return "MISSING"
    fingerprint = authoring_skill_mechanic_binding_fingerprint(skill)
    if fingerprint is None or fingerprint != skill.mechanic_binding_fingerprint:
        return "NEEDS_REVIEW"
    return "CURRENT"


def bind_authoring_skill_mechanic(
    skill: AuthoringDraftSkill,
    mechanic: SkillMechanicIRV2,
) -> AuthoringDraftSkill:
    """Persist one validated compiler result against the current readable projection."""
    bound = skill.model_copy(update={"typed_mechanic": mechanic, "mechanic_binding_fingerprint": None})
    return bound.model_copy(update={
        "mechanic_binding_fingerprint": authoring_skill_mechanic_binding_fingerprint(bound),
    })


def authoring_states_binding_fingerprint(draft: CombatAuthoringDraftV1) -> str | None:
    if draft.typed_states is None:
        return None
    return _fingerprint({
        "typed_states": [item.model_dump(mode="json") for item in draft.typed_states],
        "readable_states": draft.states,
    })


def bind_authoring_typed_states(
    draft: CombatAuthoringDraftV1,
    states: list[StateMechanicIRV2],
) -> CombatAuthoringDraftV1:
    """Attach validated State IR to the existing human-readable draft snapshot."""
    bound = draft.model_copy(update={"typed_states": states, "typed_states_binding_fingerprint": None})
    return bound.model_copy(update={
        "typed_states_binding_fingerprint": authoring_states_binding_fingerprint(bound),
    })


def bind_authoring_mechanic_program(
    draft: CombatAuthoringDraftV1,
    program: MechanicProgramProposalV1 | None,
) -> CombatAuthoringDraftV1:
    """Store the validated program and bind it to the current structured sources."""
    bound = draft.model_copy(update={"typed_mechanic_program": program, "typed_mechanic_source_fingerprint": None})
    return bound.model_copy(update={
        "typed_mechanic_source_fingerprint": authoring_mechanic_source_fingerprint(bound),
    })


def authoring_mechanic_source_fingerprint(draft: CombatAuthoringDraftV1) -> str:
    """Bind the generic program to typed sources and their current text bindings."""
    return _fingerprint({
        "skills": {
            slot: {
                "mechanic": skill.typed_mechanic.model_dump(mode="json"),
                "saved_binding": skill.mechanic_binding_fingerprint,
                "current_binding": authoring_skill_mechanic_binding_fingerprint(skill),
            }
            for slot, skill in sorted(draft.skills.items())
            if skill.typed_mechanic is not None
        },
        "states": {
            "definitions": [item.model_dump(mode="json") for item in draft.typed_states or []],
            "saved_binding": draft.typed_states_binding_fingerprint,
            "current_binding": authoring_states_binding_fingerprint(draft),
        },
    })


def authoring_mechanic_program_status(draft: CombatAuthoringDraftV1) -> str:
    """Report whether the saved generic program still matches typed draft sources."""
    if draft.typed_mechanic_program is None:
        return "MISSING"
    if draft.typed_mechanic_source_fingerprint != authoring_mechanic_source_fingerprint(draft):
        return "NEEDS_REVIEW"
    if any(
        authoring_skill_mechanic_status(skill) != "CURRENT"
        for skill in draft.skills.values()
        if skill.typed_mechanic is not None
    ):
        return "NEEDS_REVIEW"
    if draft.typed_states is not None and (
        authoring_states_binding_fingerprint(draft) != draft.typed_states_binding_fingerprint
    ):
        return "NEEDS_REVIEW"
    return "CURRENT"


def constellation_mechanic_binding_fingerprint(item: AuthoringConstellation) -> str | None:
    """Fingerprint structured constellation mechanics against their displayed text."""
    structured = {
        "q_mode_overrides": [entry.model_dump(mode="json") for entry in item.q_mode_overrides],
        "target_reassignment_on_invalidation": item.target_reassignment_on_invalidation,
        "axis_followup": item.axis_followup.model_dump(mode="json") if item.axis_followup else None,
        "mechanic_modifiers": [entry.model_dump(mode="json") for entry in item.mechanic_modifiers],
    }
    if item.numeric_target_modifiers:
        # COMPAT: empty target lists must not change fingerprints for historical
        # constellations that were authored before this optional relation existed.
        structured["numeric_target_modifiers"] = [
            entry.model_dump(mode="json") for entry in item.numeric_target_modifiers
        ]
    if not any((structured["q_mode_overrides"], structured["target_reassignment_on_invalidation"],
                structured["axis_followup"], structured["mechanic_modifiers"],
                structured.get("numeric_target_modifiers", []))):
        return None
    return _fingerprint({"id": item.id, "effect": item.effect, **structured})


def constellation_mechanic_status(item: AuthoringConstellation) -> str:
    fingerprint = constellation_mechanic_binding_fingerprint(item)
    if fingerprint is None:
        return "MISSING"
    return "CURRENT" if fingerprint == item.mechanic_binding_fingerprint else "NEEDS_REVIEW"


def extract_authoring_draft(payload: Mapping[str, Any], run_id: str, *, source_artifact_id: str | None = None, core_concept: Mapping[str, Any] | None = None, base_kit: Mapping[str, Any] | None = None) -> CombatAuthoringDraftV1:
    """Extract bounded creative text; do not interpret or repair machine rules."""

    skills: dict[str, AuthoringDraftSkill] = {}
    source_skills = payload.get("skills")
    if isinstance(source_skills, Mapping):
        for slot in ALL_SKILL_SLOTS:
            value = source_skills.get(slot)
            if not isinstance(value, Mapping) or value.get("status") == "NO_SKILL":
                continue
            def safe_text(name: str, limit: int) -> str:
                item = value.get(name)
                return item[:limit] if isinstance(item, str) else ""
            actions: list[str] = []
            groups = [value.get("actions")]
            modes = value.get("modes")
            if isinstance(modes, list):
                for mode in modes[:6]:
                    if isinstance(mode, Mapping):
                        mode_name, condition = mode.get("name"), mode.get("condition")
                        if isinstance(mode_name, str) and isinstance(condition, str):
                            actions.append(f"{mode_name}: {condition}"[:1000])
                        groups.append(mode.get("actions"))
            for group in groups:
                if not isinstance(group, list):
                    continue
                for action in group[:24]:
                    if isinstance(action, Mapping):
                        timing_intent = action.get("timing_intent")
                        if not isinstance(timing_intent, str):
                            timing_intent = MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(action.get("machine_event"))
                        reference_id = action.get("reference_id")
                        if not isinstance(reference_id, str):
                            typed_reference = action.get("resource", action.get("state"))
                            reference_id = typed_reference.get("id") if isinstance(typed_reference, Mapping) else None
                        condition_state_id = action.get("condition_state_id")
                        if not isinstance(condition_state_id, str):
                            typed_condition = action.get("condition_state")
                            condition_state_id = typed_condition.get("id") if isinstance(typed_condition, Mapping) else None
                        parts = [
                            action.get("kind"), timing_intent, action.get("trigger_text"), action.get("trigger"),
                            action.get("target"), reference_id, action.get("state_operation"),
                            condition_state_id, action.get("unit"), action.get("detail"), action.get("runtime_gap"),
                        ]
                        text = " · ".join(part for part in parts if isinstance(part, str) and part.strip())
                        if text:
                            actions.append(text[:1000])
            required_numeric_fields: list[str] = []
            raw_numeric_fields = value.get("numeric_fields")
            if isinstance(raw_numeric_fields, list):
                for field_name in raw_numeric_fields:
                    if field_name in {"cooldown_seconds", "charges", "action_time_seconds"}:
                        required_numeric_fields.append(f"skill_{slot}_{field_name}")
            if isinstance(modes, list):
                for mode_index, mode in enumerate(modes[:6]):
                    mode_fields = mode.get("numeric_fields") if isinstance(mode, Mapping) else None
                    if not isinstance(mode_fields, list):
                        continue
                    if payload.get("schema_version") == COMBAT_SKILLKIT_SKILL_IR_V2:
                        try:
                            typed_mode = SkillModeIRV2.model_validate(mode)
                        except ValidationError:
                            mode_id = str(mode_index)
                        else:
                            mode_id = stable_mechanic_mode_id(typed_mode)
                    else:
                        mode_id = str(mode_index)
                    for field_name in mode_fields:
                        if field_name in {
                            "action_time_seconds", "axis_duration_seconds", "first_beat_window_seconds",
                            "maximum_gap_after_first_beat_seconds", "second_beat_gap_bonus_seconds",
                        }:
                            required_numeric_fields.append(f"mode_{slot}_{mode_id}_{field_name}")
            draft_skill = AuthoringDraftSkill(
                name=safe_text("name", 120),
                description=safe_text("description", 4000),
                trigger=safe_text("trigger", 1000),
                actions=actions[:24],
                required_numeric_fields=required_numeric_fields,
            )
            if draft_skill.name or draft_skill.description or draft_skill.trigger or draft_skill.actions:
                skills[slot] = draft_skill
    notes = payload.get("mechanism_notes")
    recovered_notes = [note[:500] for note in notes[:24] if isinstance(note, str) and note.strip()] if isinstance(notes, list) else []
    program = payload.get("mechanic_program")
    if isinstance(program, Mapping) and isinstance(program.get("rules"), list):
        # Recover only explicit labels from the legacy program. This is a
        # readable inventory, not a claim that its rules can be executed.
        labels = {"event_type": "事件", "operator": "条件", "operation": "操作", "effect_type": "效果", "state_id": "状态", "resource_id": "资源", "expected_mode_id": "模式", "source_field": "来源", "target": "目标"}
        def describe(node: Any, parts: list[str], depth: int = 0) -> None:
            if depth > 10 or len(parts) >= 40:
                return
            if isinstance(node, Mapping):
                for key, value in node.items():
                    if key in labels and isinstance(value, str) and value:
                        parts.append(f"{labels[key]}: {value[:80]}")
                    elif isinstance(value, (Mapping, list)):
                        describe(value, parts, depth + 1)
            elif isinstance(node, list):
                for child in node[:24]:
                    describe(child, parts, depth + 1)
        for rule in program["rules"][:24]:
            parts: list[str] = []
            describe(rule, parts)
            if parts and len(recovered_notes) < 24:
                recovered_notes.append("；".join(parts)[:500])
    state_values = payload.get("states")
    state_descriptions = []
    if isinstance(state_values, list):
        for state in state_values[:24]:
            if isinstance(state, Mapping):
                state_ref = state.get("state")
                state_id = state_ref.get("id") if isinstance(state_ref, Mapping) else state.get("state_id")
                expiry_intent = state.get("expires_on_intent")
                if not isinstance(expiry_intent, str):
                    expiry_intent = MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(state.get("expires_on"))
                parts = [state_id, state.get("name"), state.get("purpose"), state.get("lifecycle"), expiry_intent]
                description = " · ".join(part for part in parts if isinstance(part, str) and part.strip())
                if description:
                    state_descriptions.append(description[:1000])
    return CombatAuthoringDraftV1(
        run_id=run_id,
        character_name=str(base_kit.get("display_name", ""))[:120] if isinstance(base_kit, Mapping) else "",
        combat_identity=copy.deepcopy(dict(base_kit.get("combat_identity", {}))) if isinstance(base_kit, Mapping) and isinstance(base_kit.get("combat_identity"), Mapping) else {},
        skills=skills,
        core_concept=copy.deepcopy(dict(core_concept)) if core_concept is not None else None,
        mechanism_notes=recovered_notes,
        states=state_descriptions,
        mechanism_gap=(
            payload.get("mechanism_gap") is True
            or bool(
                isinstance(payload.get("mechanic_program"), Mapping)
                and payload["mechanic_program"].get("capability_gaps")
            )
        ),
        r_status=(source_skills.get("r", {}).get("status") if isinstance(source_skills, Mapping) and isinstance(source_skills.get("r"), Mapping) and source_skills.get("r", {}).get("status") in {"DEFINED", "NO_SKILL"} else "UNKNOWN"),
        source_artifact_id=source_artifact_id,
    )


def authoring_to_mechanics(authoring: CombatSkillKitAuthoringIRV1) -> CombatSkillKitMechanicIRV2:
    """Map declared skill actions without inventing executable generic rules."""

    gaps = [
        MechanicCapabilityGapV1(
            gap_id=f"authoring_intent_{index + 1}",
            intent=note[:240],
            missing_primitive="UNMAPPED_AUTHORING_INTENT",
            represented_part="Skill actions and the original authoring note are retained.",
            unrepresented_part=note[:160],
            affects_numeric_simulation=True,
            requires_human_input=True,
            recommended_extension="Specify an unambiguous rule mapping and validate it with execution evidence.",
        )
        for index, note in enumerate(authoring.mechanism_notes[:16])
    ]
    return CombatSkillKitMechanicIRV2.model_validate({
        "schema_version": COMBAT_SKILLKIT_SKILL_IR_V2,
        "skills": {key: value.model_dump(mode="json") for key, value in authoring.skills.items()},
        "states": [state.model_dump(mode="json") for state in authoring.states],
        "mechanic_program": MechanicProgramProposalV1(capability_gaps=gaps).model_dump(mode="json") if gaps else None,
    })


def _compile_state_intent(state: StateIntentIRV1) -> StateMechanicIRV2:
    """Map a semantic state lifecycle to the existing Skill IR state contract."""

    state_id = StateId(state.state.id).value
    if state.lifecycle == "persistent":
        return PersistentStateIRV2(
            state_id=state_id,
            name=state.name,
            purpose=state.purpose,
            lifecycle="persistent",
        )
    if state.lifecycle == "timed":
        return TimedStateIRV2(
            state_id=state_id,
            name=state.name,
            purpose=state.purpose,
            lifecycle="timed",
        )
    expiry = SKILL_TIMING_INTENT_TO_MACHINE_EVENT.get(state.expires_on_intent or "")
    if expiry is None:
        raise CreativeIRValidationError(
            "STATE_EXPIRY_INTENT_UNSUPPORTED",
            ["states.expires_on_intent"],
        )
    return EventBoundStateIRV2(
        state_id=state_id,
        name=state.name,
        purpose=state.purpose,
        lifecycle="event_bound",
        expires_on=expiry,
    )


def _compile_action_intent(
    action: SkillActionIntentIRV1,
    *,
    symbols: MechanicSymbolTable,
    path: str,
) -> SkillActionIRV2:
    """Resolve typed references and let the compiler assign the Runtime event."""

    payload = action.model_dump(mode="json")
    timing_intent = payload.pop("timing_intent", None)
    payload.pop("runtime_gap", None)
    event = (
        SKILL_TIMING_INTENT_TO_MACHINE_EVENT.get(timing_intent)
        if timing_intent is not None
        else None
    )
    if timing_intent is not None and event is None:
        raise CreativeIRValidationError(
            "SKILL_TIMING_INTENT_UNSUPPORTED",
            [f"{path}.timing_intent"],
        )
    payload["machine_event"] = event

    resource_ref = payload.pop("resource", None)
    if resource_ref is not None:
        try:
            payload["reference_id"] = symbols.resolve_resource(resource_ref["id"]).value
        except ValueError as error:
            reason_code = getattr(error, "reason_code", "RESOURCE_REFERENCE_INVALID")
            field_path = f"{path}.resource"
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID", [field_path],
                details={"issues": [{"field_path": field_path, "rule_code": reason_code}]},
            ) from None

    state_ref = payload.pop("state", None)
    if state_ref is not None:
        try:
            payload["reference_id"] = symbols.resolve_state(state_ref["id"]).value
        except ValueError as error:
            reason_code = getattr(error, "reason_code", "STATE_REFERENCE_INVALID")
            field_path = f"{path}.state"
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID", [field_path],
                details={"issues": [{"field_path": field_path, "rule_code": reason_code}]},
            ) from None

    condition_state_ref = payload.pop("condition_state", None)
    if condition_state_ref is not None:
        try:
            payload["condition_state_id"] = symbols.resolve_state(condition_state_ref["id"]).value
        except ValueError as error:
            reason_code = getattr(error, "reason_code", "STATE_REFERENCE_INVALID")
            if reason_code == "UNKNOWN_STATE":
                reason_code = "STATE_CONSUMPTION_PRECONDITION_REQUIRED"
            field_path = f"{path}.condition_state"
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID", [field_path],
                details={"issues": [{"field_path": field_path, "rule_code": reason_code}]},
            ) from None

    try:
        return TypeAdapter(SkillActionIRV2).validate_python(payload)
    except ValidationError as error:
        raise CreativeIRValidationError(
            "SKILL_MECHANIC_INTENT_COMPILE_INVALID",
            [path + ("." + ".".join(str(item) for item in error.errors()[0].get("loc", ())) if error.errors() else "")],
        ) from None


def compile_skill_mechanic_intent(
    skill: SkillMechanicIntentIRV1,
    *,
    slot: str,
    resource_ids: set[str],
    existing_states: list[StateMechanicIRV2] | None = None,
    state_definitions: list[StateIntentIRV1] | None = None,
) -> tuple[SkillMechanicIRV2, list[StateMechanicIRV2]]:
    """Resolve one creative skill intent into the existing strict Skill IR V2.

    The conversion is deliberately lossless for skill content. It only resolves
    namespaced references and assigns one Runtime event from the bounded timing
    table; slot/event legality and state lifecycle are checked immediately after.
    """

    states = list(existing_states or [])
    declared_ids = {state.state_id for state in states}
    for index, state_intent in enumerate(state_definitions or []):
        if state_intent.state.id in resource_ids:
            path = f"state_definitions[{index}].state.id"
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID", [path],
                details={"issues": [{"field_path": path, "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION"}]},
            )
        state = _compile_state_intent(state_intent)
        if state.state_id in declared_ids:
            raise CreativeIRValidationError(
                "MECHANIC_STATE_ID_DUPLICATE",
                [f"state_definitions[{index}].state.id"],
            )
        declared_ids.add(state.state_id)
        states.append(state)

    symbols = MechanicSymbolTable.build(
        resource_ids=resource_ids,
        state_ids=declared_ids,
    )
    slot = symbols.resolve_skill_slot(slot).value

    def compile_actions(actions: list[SkillActionIntentIRV1], path: str) -> list[SkillActionIRV2]:
        return [
            _compile_action_intent(action, symbols=symbols, path=f"{path}[{index}]")
            for index, action in enumerate(actions)
        ]

    for index, reactive in enumerate(skill.reactive_damage):
        try:
            symbols.resolve_state(reactive.state.id)
        except ValueError as error:
            field_path = f"skills.{slot}.reactive_damage[{index}].state"
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID",
                [field_path],
                details={"issues": [{
                    "field_path": field_path,
                    "rule_code": getattr(error, "reason_code", "STATE_REFERENCE_INVALID"),
                }]},
            ) from None

    mechanics_payload = skill.model_dump(mode="json", exclude={"reactive_damage"})
    if slot == "passive" and skill.reactive_damage and not skill.actions and not skill.modes:
        mechanics_payload["reactive_rule_ids"] = [
            f"{slot}_reactive_damage_{_fingerprint(item.model_dump(mode='json'))[:16]}"
            for item in skill.reactive_damage
        ]
    mechanics_payload["actions"] = compile_actions(skill.actions, f"skills.{slot}.actions")
    mechanics_payload["modes"] = [
        {
            **mode.model_dump(mode="json", exclude={"actions"}),
            "actions": compile_actions(mode.actions, f"skills.{slot}.modes[{index}].actions"),
        }
        for index, mode in enumerate(skill.modes)
    ]
    try:
        mechanics = SkillMechanicIRV2.model_validate(mechanics_payload)
    except ValidationError:
        raise CreativeIRValidationError(
            "SKILL_MECHANIC_INTENT_COMPILE_INVALID",
            [f"skills.{slot}"],
        ) from None
    return mechanics, states


def stage_b_q_axis_binding_issues(skill: SkillMechanicIntentIRV1) -> list[dict[str, str]]:
    """Verify that Q's existing axis consumer can start in the bonus's mode."""
    issues = []
    for mode_index, mode in enumerate(skill.modes):
        can_start_axis = any(
            isinstance(action, StateApplyActionIntentIRV1)
            and action.state_operation == "create_if_marked_target_exists"
            and action.timing_intent == "activation"
            for action in [*skill.actions, *mode.actions]
        )
        for index, action in enumerate(mode.actions):
            if not isinstance(action, DamageActionIntentIRV1) or action.timing_intent not in (
                "first_axis_beat", "second_axis_beat",
            ):
                continue
            missing = []
            if not can_start_axis:
                missing.append("Q activation/create_if_marked_target_exists")
            if "axis_duration_seconds" not in mode.numeric_fields:
                missing.append("axis_duration_seconds")
            if (
                action.timing_intent == "second_axis_beat"
                and "maximum_gap_after_first_beat_seconds" not in mode.numeric_fields
            ):
                missing.append("maximum_gap_after_first_beat_seconds")
            if missing:
                issues.append({
                    "field_path": f"skills.q.modes[{mode_index}].actions[{index}].timing_intent",
                    "rule_code": "Q_AXIS_PREREQUISITES_MISSING",
                    "message": "缺少排轴启动或时窗声明：" + "、".join(missing),
                })
    return issues


def compile_skillkit_mechanic_intent(
    intent: CombatSkillKitMechanicIntentIRV1,
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
) -> CombatSkillKitMechanicIRV2:
    """Compile Stage B intent through the existing Skill IR and validate it."""

    resource_ids = {resource.resource_id for resource in concept.resources}
    states = [_compile_state_intent(item) for item in intent.states]
    if len({state.state_id for state in states}) != len(states):
        raise CreativeIRValidationError("MECHANIC_STATE_ID_DUPLICATE", ["states"])
    for index, state in enumerate(states):
        if state.state_id in resource_ids:
            path = f"states[{index}].state.id"
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID", [path],
                details={"issues": [{"field_path": path, "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION"}]},
            )
    skills: dict[str, SkillMechanicIRV2] = {}
    for slot, skill_intent in intent.skills.items():
        skills[slot], _ = compile_skill_mechanic_intent(
            skill_intent,
            slot=slot,
            resource_ids=resource_ids,
            existing_states=states,
        )
    mechanic_program = compile_reactive_damage_mechanic_program(
        intents=intent.skills,
        compiled_skills=skills,
        states=states,
        resource_ids=resource_ids,
        base_program=intent.mechanic_program,
    )

    axis_issues = stage_b_q_axis_binding_issues(intent.skills["q"])
    if axis_issues:
        raise CreativeIRValidationError(
            "CREATIVE_IR_REFERENCE_INVALID",
            [issue["field_path"] for issue in axis_issues],
            details={"issues": axis_issues},
        )

    # Keep author-declared capability gaps and per-action gaps ahead of free
    # text. The latter still has its complete source in the Stage B audit.
    declared_gaps = list(mechanic_program.capability_gaps) if mechanic_program else []
    action_gaps: list[tuple[str, str]] = []
    for slot, skill in intent.skills.items():
        groups = [(f"skills.{slot}.actions", skill.actions)]
        groups.extend(
            (f"skills.{slot}.modes[{index}].actions", mode.actions)
            for index, mode in enumerate(skill.modes)
        )
        for path, actions in groups:
            for index, action in enumerate(actions):
                note = (action.runtime_gap or "").strip()
                if note:
                    action_gaps.append((f"{path}[{index}].timing_intent", note))
    remaining = MAX_MECHANIC_CAPABILITY_GAPS - len(declared_gaps) - len(action_gaps)
    if remaining < 0:
        raise CreativeIRValidationError(
            "CAPABILITY_GAP_LIMIT_EXCEEDED", ["mechanic_program.capability_gaps"],
        )
    gap_entries: list[tuple[str | None, str]] = list(action_gaps)
    gap_entries.extend((None, note) for note in intent.mechanism_notes[:remaining])
    used_ids = {gap.gap_id for gap in declared_gaps}
    new_gaps = []
    for path, note in gap_entries:
        index = len(new_gaps) + 1
        while f"authoring_intent_{index}" in used_ids:
            index += 1
        gap_id = f"authoring_intent_{index}"
        used_ids.add(gap_id)
        new_gaps.append(MechanicCapabilityGapV1(
            gap_id=gap_id,
            intent=note[:240],
            missing_primitive="UNMAPPED_AUTHORING_INTENT",
            represented_part="Skill actions and the original authoring note are retained.",
            unrepresented_part=note[:160],
            affects_numeric_simulation=True,
            requires_human_input=True,
            recommended_extension="Specify an unambiguous rule mapping and validate it with execution evidence.",
            field_path=path,
        ))
    if mechanic_program is None and new_gaps:
        mechanic_program = MechanicProgramProposalV1(
            dynamic_resource_scaling_version=intent.dynamic_resource_scaling_version,
            capability_gaps=new_gaps,
        )
    elif mechanic_program is not None and new_gaps:
        mechanic_program = mechanic_program.model_copy(update={
            "capability_gaps": [*declared_gaps, *new_gaps]
        })
    mechanics_payload = {
        "schema_version": COMBAT_SKILLKIT_SKILL_IR_V2,
        "dynamic_resource_scaling_version": intent.dynamic_resource_scaling_version,
        "skills": {slot: skill.model_dump(mode="json") for slot, skill in skills.items()},
        "states": [state.model_dump(mode="json") for state in states],
        "mechanic_program": mechanic_program.model_dump(mode="json") if mechanic_program else None,
    }
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    try:
        validate_mechanics_against_concept(concept, mechanics)
    except CreativeIRValidationError as error:
        _raise_intent_paths_for_compiled_errors(error, intent.skills)
    return mechanics


def _raise_intent_paths_for_compiled_errors(
    error: CreativeIRValidationError,
    skills: Mapping[str, SkillMechanicIntentIRV1],
) -> None:
    """Translate compiler paths back to the semantic response contract."""

    def translate(path: str) -> str:
        match = re.fullmatch(
            r"skills\.([a-z_]+)(?:\.modes\[(\d+)\])?\.actions\[(\d+)\]\.(machine_event|reference_id|condition_state_id)",
            path,
        )
        if not match:
            return path
        slot, mode_index, action_index, field_name = match.groups()
        skill = skills.get(slot)
        if skill is None:
            return path
        if mode_index is None:
            actions = skill.actions
        else:
            mode = int(mode_index)
            if mode >= len(skill.modes):
                return path
            actions = skill.modes[mode].actions
        index = int(action_index)
        if index >= len(actions):
            return path
        action = actions[index]
        if field_name == "machine_event":
            return path[:-len("machine_event")] + "timing_intent"
        if field_name == "condition_state_id":
            return path[:-len("condition_state_id")] + "condition_state.id"
        reference = "resource" if isinstance(action, (ResourceGainActionIntentIRV1, ResourceSpendActionIntentIRV1)) else "state"
        return path[:-len("reference_id")] + f"{reference}.id"

    paths = [translate(path) for path in error.field_paths]
    raw_issues = error.details.get("issues")
    details = dict(error.details)
    if isinstance(raw_issues, list):
        details["issues"] = [
            {**issue, "field_path": translate(issue["field_path"])}
            if isinstance(issue, Mapping) and isinstance(issue.get("field_path"), str)
            else issue
            for issue in raw_issues
        ]
    raise CreativeIRValidationError(error.reason_code, paths, details=details) from None


def compile_authoring_skill_intent(
    intent: CombatAuthoringSkillIntentIRV1,
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    *,
    existing_states: list[StateMechanicIRV2] | None = None,
) -> tuple[CombatAuthoringSkillIRV1, list[StateMechanicIRV2]]:
    """Compile one scoped intent without changing the other saved skill slots."""

    prior_states = list(existing_states or [])
    if intent.skill.status != "DEFINED":
        raise CreativeIRValidationError("SKILL_INTENT_REQUIRES_DEFINED", ["skill.status"])
    skill, combined_states = compile_skill_mechanic_intent(
        intent.skill,
        slot=intent.slot,
        resource_ids={resource.resource_id for resource in concept.resources},
        existing_states=prior_states,
        state_definitions=intent.state_definitions,
    )
    proposal = CombatAuthoringSkillIRV1.model_validate({
        "schema_version": "combat_authoring_skill_ir_v1",
        "slot": intent.slot,
        "skill": skill.model_dump(mode="json"),
    })
    added_ids = {item.state.id for item in intent.state_definitions}
    added_states = [state for state in combined_states if state.state_id in added_ids]
    return proposal, added_states


def compile_reactive_damage_mechanic_program(
    *,
    intents: Mapping[str, SkillMechanicIntentIRV1],
    compiled_skills: Mapping[str, SkillMechanicIRV2],
    states: list[StateMechanicIRV2],
    resource_ids: set[str],
    base_program: MechanicProgramProposalV1 | Mapping[str, Any] | None = None,
    state_creation_paths: list[Mapping[str, Any]] | None = None,
    blocked_state_creation_paths: list[Mapping[str, Any]] | None = None,
) -> MechanicProgramProposalV1 | None:
    """Compile state-conditioned damage into the existing Generic Runtime IR.

    A Mode selects the current skill event. It cannot subscribe to a later
    direct hit from another slot. This typed event binding therefore carries
    its source slots explicitly and is lowered to `state_exists` plus the
    Runtime's existing `direct_hit` event before SkillKit compilation.
    """

    base = (
        MechanicProgramProposalV1.model_validate(base_program)
        if isinstance(base_program, Mapping)
        else base_program
    )
    if base is not None and not isinstance(base, MechanicProgramProposalV1):
        raise TypeError("base_program must be a mechanic proposal mapping or typed proposal")
    reactive_items = [
        (slot, index, item)
        for slot, skill in intents.items()
        for index, item in enumerate(skill.reactive_damage)
    ]
    if not reactive_items:
        return base

    state_by_id = {state.state_id: state for state in states}
    base_state_by_id = {state.state_id: state for state in base.states} if base else {}
    program_paths: list[dict[str, Any]] = []
    if base is not None:
        for rule in base.rules:
            for operation in rule.operations:
                state_id = operation.state_id
                if operation.operation == "emit_effect" and operation.effect is not None:
                    if operation.effect.effect_type == "state_apply":
                        state_id = operation.effect.state_id
                    else:
                        continue
                elif operation.operation not in {"state_create", "state_replace", "state_refresh"}:
                    continue
                if state_id is None:
                    continue
                state_spec = base_state_by_id.get(state_id)
                if state_spec is None:
                    continue
                program_paths.append({
                    "state_id": state_id,
                    "slot": None,
                    "mode": None,
                    "runtime_event": rule.event_type,
                    "owner_scope": state_spec.owner_scope,
                    "lifecycle": state_spec.lifecycle,
                    "expires_on": state_spec.expires_on_event,
                    "state_type": state_spec.state_type,
                })

    action_paths: list[dict[str, Any]] = []
    # WHY: when a state_apply cannot act as a creator because its machine_event is
    # not receivable by Runtime, the eventual error surfaces on the conditioned
    # damage instead of on the action. Recording the reason here lets the check
    # below report the real cause rather than a misleading "no creation path".
    rejected_creators: dict[str, str] = {}
    for slot, skill in compiled_skills.items():
        groups = [(None, skill.actions), *((mode.name, mode.actions) for mode in skill.modes)]
        for mode_name, actions in groups:
            for action in actions:
                if action.kind != "state_apply":
                    continue
                path = _optional_r_runtime_state_creator(action, slot, mode_name, states)
                if path is not None:
                    path["state_type"] = "target_mark" if path["owner_scope"] == "target" else "qualification"
                    action_paths.append(path)
                    continue
                rejected_state = getattr(action, "reference_id", None)
                rejected_event = getattr(action, "machine_event", None)
                if isinstance(rejected_state, str) and isinstance(rejected_event, str):
                    if rejected_event not in OPTIONAL_R_EVENT_LOWERING:
                        rejected_creators[rejected_state] = (
                            f"技能槽 {slot} 的 state_apply 使用了 {rejected_event}；"
                            "该事件不接收状态创建，只有 "
                            + "、".join(sorted(OPTIONAL_R_EVENT_LOWERING))
                            + " 可以创建状态。"
                        )

    explicit_paths = list(state_creation_paths or [])
    blocked_paths = list(blocked_state_creation_paths or [])
    generated_states: list[dict[str, Any]] = []
    generated_parameters: list[dict[str, Any]] = []
    generated_rules: list[dict[str, Any]] = []

    def fail(path: str, rule_code: str, message: str) -> None:
        reason_code = "RUNTIME_GAP" if rule_code == "RUNTIME_GAP" else "CONDITIONAL_DAMAGE_CONTRACT_INVALID"
        raise CreativeIRValidationError(
            reason_code,
            [path],
            details={"issues": [{"field_path": path, "rule_code": rule_code, "message": message}]},
        )

    def normalized_saved_path(path: Mapping[str, Any]) -> dict[str, Any] | None:
        timing = path.get("timing_intent")
        machine_event = SKILL_TIMING_INTENT_TO_MACHINE_EVENT.get(timing)
        runtime_event = path.get("runtime_event") or OPTIONAL_R_EVENT_LOWERING.get(machine_event)
        if not isinstance(path.get("state_id"), str) or not isinstance(runtime_event, str):
            return None
        return {
            **dict(path),
            "runtime_event": runtime_event,
            "expires_on": path.get("expires_on") or OPTIONAL_R_EVENT_LOWERING.get(
                SKILL_TIMING_INTENT_TO_MACHINE_EVENT.get(path.get("expires_on_intent"))
            ),
            "state_type": "target_mark" if path.get("owner_scope") == "target" else "qualification",
        }

    known_paths = [*action_paths, *program_paths]
    known_paths.extend(
        normalized for item in explicit_paths
        if isinstance(item, Mapping)
        for normalized in [normalized_saved_path(item)]
        if normalized is not None
    )

    def merge_unique(existing: list[dict[str, Any]], additions: list[dict[str, Any]], key: str, path: str) -> list[dict[str, Any]]:
        def normalized(value: Any) -> Any:
            if isinstance(value, Mapping):
                return {
                    name: normalized(item)
                    for name, item in value.items()
                    if item is not None and item != [] and item != {}
                }
            if isinstance(value, list):
                return [normalized(item) for item in value]
            return value

        merged = [dict(item) for item in existing]
        by_key = {item[key]: item for item in merged}
        for addition in additions:
            existing_item = by_key.get(addition[key])
            if existing_item is None:
                merged.append(addition)
                by_key[addition[key]] = addition
            elif normalized(existing_item) != normalized(addition):
                fail(path, "MECHANIC_PROGRAM_ID_CONFLICT", f"{key} 已被不同机制占用。")
        return merged

    for owner_slot, index, reactive in reactive_items:
        reactive_id = _fingerprint(reactive.model_dump(mode="json"))[:16]
        path = f"skills.{owner_slot}.reactive_damage[{index}]"
        state_id = reactive.state.id
        symbols = MechanicSymbolTable.build(
            resource_ids=resource_ids,
            state_ids=set(state_by_id) | set(base_state_by_id),
        )
        try:
            symbols.resolve_state(state_id)
        except ValueError as error:
            rule_code = getattr(error, "reason_code", "STATE_REFERENCE_INVALID")
            fail(f"{path}.state.id", rule_code, "条件伤害必须引用已声明且不与 Resource 冲突的 State。")

        candidates = [item for item in known_paths if item.get("state_id") == state_id]
        blocked = [item for item in blocked_paths if item.get("state_id") == state_id]
        if not candidates:
            # WHY check rejected creators first: if a state_apply exists but its
            # event cannot carry state creation, the actionable cause is that
            # action, not the conditioned damage that merely cites the state.
            rejected_reason = rejected_creators.get(state_id)
            if rejected_reason is not None:
                fail(f"{path}.state.id", "ACTION_EVENT_UNSUPPORTED", rejected_reason)
            message = (
                str(blocked[0].get("reason", "状态创建路径无效。"))
                if blocked else "状态只有在存在可执行创建动作时才能作为条件；文字声明不构成来源。"
            )
            fail(f"{path}.state.id", "STATE_CREATION_PATH_REQUIRED", message)
        signatures = {
            (
                item.get("owner_scope"), item.get("lifecycle"), item.get("expires_on"),
                item.get("state_type"),
            )
            for item in candidates
        }
        if len(signatures) != 1:
            fail(f"{path}.state.id", "STATE_BINDING_CONFLICT", "同一状态存在互相冲突的创建范围或生命周期。")
        creator = candidates[0]
        lifecycle = creator.get("lifecycle")
        owner_scope = creator.get("owner_scope")
        expiry_event = creator.get("expires_on")
        for candidate in candidates:
            producer_slot = candidate.get("slot")
            producer_mode = candidate.get("mode")
            same_trigger_event = candidate.get("runtime_event") == CONDITIONED_DAMAGE_RUNTIME_EVENT
            same_source_slot = producer_slot is None or producer_slot in reactive.source_skill_slots
            same_mode = (
                reactive.source_mode_id is None
                or producer_mode is None
                or producer_mode == reactive.source_mode_id
            )
            if same_trigger_event and same_source_slot and same_mode:
                fail(
                    f"{path}.state.id",
                    "STATE_CREATION_ORDER_INVALID",
                    "状态创建与条件伤害处于同一 direct_hit 事件；Runtime 不保证条件求值前已经创建状态。",
                )
        if lifecycle == "event_bound" and expiry_event == CONDITIONED_DAMAGE_RUNTIME_EVENT:
            fail(
                f"{path}.state.id",
                "STATE_LIFECYCLE_TRIGGER_CONFLICT",
                "Runtime 在 direct_hit 条件求值前清除该状态，不能用它触发 direct_hit 伤害。",
            )

        for source_slot in reactive.source_skill_slots:
            try:
                symbols.resolve_skill_slot(source_slot)
            except ValueError:
                fail(
                    f"{path}.source_skill_slots",
                    "RUNTIME_GAP",
                    f"{source_slot} 不是 Generic Runtime 支持的技能来源槽。",
                )
            source_skill = compiled_skills.get(source_slot)
            if reactive.source_mode_id is not None and source_skill is not None and not any(
                mode.name == reactive.source_mode_id for mode in source_skill.modes
            ):
                fail(
                    f"{path}.source_mode_id",
                    "RUNTIME_GAP",
                    f"{source_slot} 的已保存技能定义没有模式 {reactive.source_mode_id}。",
                )

        state = state_by_id.get(state_id)
        base_state = base_state_by_id.get(state_id)
        if state is not None and state.lifecycle != lifecycle:
            fail(f"{path}.state.id", "STATE_LIFECYCLE_BINDING_CONFLICT", "条件状态的声明生命周期与其实际创建路径不一致。")
        state_type = creator.get("state_type") or ("target_mark" if owner_scope == "target" else "qualification")
        if base_state is not None:
            if (
                base_state.lifecycle != lifecycle
                or base_state.owner_scope != owner_scope
                or base_state.state_type != state_type
            ):
                fail(f"{path}.state.id", "STATE_BINDING_CONFLICT", "Generic Runtime 状态定义与真实创建路径不一致。")
            state_spec = base_state.model_dump(mode="json")
        else:
            state_spec = {
                "state_id": state_id,
                "state_type": state_type,
                "lifecycle": lifecycle,
                "owner_scope": owner_scope,
            }
            if lifecycle == "timed":
                duration_parameter_id = f"state_{state_id}_duration"
                state_spec["duration_parameter_id"] = duration_parameter_id
                generated_parameters.append({
                    "parameter_id": duration_parameter_id,
                    "unit": "seconds",
                    "purpose": f"状态 {state_id} 的持续时间",
                    "growth_scaled": False,
                })
            elif lifecycle == "event_bound":
                if not isinstance(expiry_event, str):
                    fail(f"{path}.state.id", "RUNTIME_GAP", "该状态的事件失效条件不能映射到 Generic Runtime。")
                state_spec["expires_on_event"] = expiry_event
            generated_states.append(state_spec)

        parameter_id = f"{owner_slot}_reactive_damage_{reactive_id}_amount"
        generated_parameters.append({
            "parameter_id": parameter_id,
            "unit": reactive.unit,
            "purpose": reactive.trigger_text,
            "growth_scaled": reactive.growth_scaled,
            **({"skill_slot": owner_slot} if reactive.growth_scaled else {}),
        })

        state_actor_scope = {
            "owner": "owner",
            "legacy_global": "owner",
            "target": "target",
            "source": "source",
        }.get(owner_scope)
        if state_actor_scope is None:
            fail(f"{path}.state.id", "RUNTIME_GAP", "状态持有者范围无法映射到 Runtime 条件。")
        source_condition = {
            "operator": "skill_slot",
            "actor_scope": "source",
            "expected_skill_slot": reactive.source_skill_slots[0],
        }
        if len(reactive.source_skill_slots) > 1:
            source_condition = {
                "operator": "any",
                "conditions": [
                    {
                        "operator": "skill_slot",
                        "actor_scope": "source",
                        "expected_skill_slot": source_slot,
                    }
                    for source_slot in reactive.source_skill_slots
                ],
            }
        conditions = [
            {
                "condition_id": "state_available",
                "expression": {
                    "operator": "state_exists",
                    "state_id": state_id,
                    "actor_scope": state_actor_scope,
                },
            },
            {"condition_id": "source_skill_slots", "expression": source_condition},
        ]
        if reactive.source_mode_id is not None:
            conditions.append({
                "condition_id": "source_mode",
                "expression": {
                    "operator": "skill_mode",
                    "expected_mode_id": reactive.source_mode_id,
                    "actor_scope": "source",
                },
            })

        effect_target = AUTHORING_TARGET_TO_RUNTIME_TARGET.get(reactive.target)
        if effect_target is None:
            fail(f"{path}.target", "RUNTIME_GAP", "伤害目标无法映射到 Generic Runtime。")

        rule_id = f"{owner_slot}_reactive_damage_{reactive_id}"
        operations = [{
            "operation_id": f"emit_{rule_id}",
            "operation": "emit_effect",
            "effect": {
                "effect_id": rule_id,
                "effect_type": "damage",
                "target": effect_target,
                "amount_parameter_id": parameter_id,
                "unit": reactive.unit,
                # Consuming the target-owned State is the per-target duplicate
                # guard; action-wide effect dedupe would suppress other targets.
                "once_per_source_action": not reactive.consume_state,
            },
        }]
        if reactive.consume_state:
            operations.append({
                "operation_id": f"clear_{rule_id}",
                "operation": "state_clear",
                "state_id": state_id,
            })
        generated_rules.append({
            "rule_id": rule_id,
            "event_type": CONDITIONED_DAMAGE_RUNTIME_EVENT,
            "conditions": conditions,
            "operations": operations,
            "actor_scope": "owner",
            "priority": 0,
            "dedupe_scope": "event",
            # The typed maximum is one trigger per State. The Runtime rule limit
            # is global, so allow the bounded ceiling and rely on atomic clearing
            # to enforce the per-State limit.
            "max_triggers": (
                MAX_MECHANIC_RULE_TRIGGERS
                if reactive.consume_state
                else reactive.maximum_triggers
            ),
        })

    base_payload = base.model_dump(mode="json") if base is not None else {
        "schema_version": "generic_mechanic_proposal_v1",
        "states": [],
        "parameters": [],
        "rules": [],
        "capability_gaps": [],
        "represented_feature_ids": [],
        "feature_bindings": [],
    }
    base_payload["states"] = merge_unique(
        base_payload["states"], generated_states, "state_id", "mechanic_program.states"
    )
    base_payload["parameters"] = merge_unique(
        base_payload["parameters"], generated_parameters, "parameter_id", "mechanic_program.parameters"
    )
    base_payload["rules"] = merge_unique(
        base_payload["rules"], generated_rules, "rule_id", "mechanic_program.rules"
    )
    try:
        return MechanicProgramProposalV1.model_validate(base_payload)
    except ValidationError as error:
        path = "mechanic_program"
        if error.errors():
            path += "." + ".".join(str(item) for item in error.errors()[0].get("loc", ()))
        raise CreativeIRValidationError(
            "CONDITIONAL_DAMAGE_PROGRAM_INVALID",
            [path],
            details={"issues": [{"field_path": path, "rule_code": "RUNTIME_GAP"}]},
        ) from None


class GrowthAnchorsIR(_StrictModel):
    """Legacy V1 global curve. New proposals use the Canon curve by default."""

    level_1: Decimal
    level_6: Decimal
    level_12: Decimal
    level_15: Decimal

    @model_validator(mode="after")
    def validate_anchor_values(self) -> "GrowthAnchorsIR":
        if self.level_1 != Decimal("1"):
            raise ValueError("level_1 growth anchor must equal one")
        values = (self.level_1, self.level_6, self.level_12, self.level_15)
        if any(not value.is_finite() or value <= 0 for value in values):
            raise ValueError("growth anchors must be finite positive decimals")
        return self


class ConstellationModifierIR(_StrictModel):
    field_path: str = Field(min_length=1, max_length=180)
    operation: Literal["add", "multiply"]
    value: Decimal
    effect: str = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_modifier_value(self) -> "ConstellationModifierIR":
        if not self.value.is_finite():
            raise ValueError("constellation modifier value must be finite")
        if self.operation == "multiply" and self.value < 0:
            raise ValueError("multiplicative modifier must be non-negative")
        return self


class ConstellationIR(_StrictModel):
    id: Literal["C1", "C2", "C3", "C4", "C5", "C6"]
    name: str = Field(min_length=1, max_length=28)
    effect: str = Field(default="", max_length=150)
    modifiers: list[ConstellationModifierIR] = Field(default_factory=list, max_length=2)


_AXIS_MODE_MODIFIER_FIELDS = frozenset({
    "action_time_seconds",
    "axis_duration_seconds",
    "first_beat_window_seconds",
    "maximum_gap_after_first_beat_seconds",
    "second_beat_gap_bonus_seconds",
})


class AxisModeOverrideIRV2(_StrictModel):
    mode_name: str = Field(min_length=1, max_length=24)
    action_time_seconds: _BOUNDED_DECIMAL | None = None
    axis_duration_seconds: _BOUNDED_DECIMAL | None = None
    first_beat_window_seconds: _BOUNDED_DECIMAL | None = None
    maximum_gap_after_first_beat_seconds: _BOUNDED_DECIMAL | None = None
    second_beat_gap_bonus_seconds: _BOUNDED_DECIMAL | None = None

    @model_validator(mode="after")
    def validate_override(self) -> "AxisModeOverrideIRV2":
        values = [getattr(self, field) for field in _AXIS_MODE_MODIFIER_FIELDS]
        present = [value for value in values if value is not None]
        if not present:
            raise ValueError("axis mode override must change at least one timing field")
        if any(not value.is_finite() or value < 0 for value in present):
            raise ValueError("axis mode timing modifiers must be finite and non-negative")
        return self


class AxisFollowupIRV2(_StrictModel):
    source_target_id: _NUMERIC_VALUE_ID
    ratio: _BOUNDED_DECIMAL = Field(gt=0, le=2)
    condition: Literal["legal_reaction_and_second_beat"]
    maximum_triggers_per_axis: Literal[1] = 1

    @model_validator(mode="after")
    def validate_ratio(self) -> "AxisFollowupIRV2":
        if not self.ratio.is_finite():
            raise ValueError("axis follow-up ratio must be finite")
        return self


class ConstellationNumericTargetModifierIRV1(_StrictModel):
    """A Stage C constellation adds one declared target to another typed target."""

    modifier_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    target_id: _NUMERIC_VALUE_ID
    operand_target_id: _NUMERIC_VALUE_ID
    operation: Literal["ADD"] = "ADD"


class ConstellationIRV2(_StrictModel):
    """Stage C v2 constellation effects name a runtime consumer explicitly."""

    id: Literal["C1", "C2", "C3", "C4", "C5", "C6"]
    name: str = Field(min_length=1, max_length=28)
    effect: str = Field(default="", max_length=150)
    q_mode_overrides: list[AxisModeOverrideIRV2] = Field(default_factory=list, max_length=2)
    target_reassignment_on_invalidation: bool = False
    axis_followup: AxisFollowupIRV2 | None = None
    mechanic_modifiers: list[MechanicRuleModifierV1] = Field(default_factory=list, max_length=8)
    numeric_target_modifiers: list[ConstellationNumericTargetModifierIRV1] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_constellation_scope(self) -> "ConstellationIRV2":
        if self.id != "C3" and not self.effect.strip():
            raise ValueError("non-C3 constellations require an effect")
        if self.q_mode_overrides and self.id not in {"C1", "C5"}:
            raise ValueError("Q mode timing overrides are supported by C1 or C5 only")
        if self.target_reassignment_on_invalidation and self.id != "C2":
            raise ValueError("target reassignment is a C2 modifier")
        if self.axis_followup is not None and self.id != "C6":
            raise ValueError("axis follow-up damage is a C6 modifier")
        if any(item.constellation_id != self.id for item in self.mechanic_modifiers):
            raise ValueError("generic mechanic modifiers must name their containing constellation")
        modifier_ids = [item.modifier_id for item in self.numeric_target_modifiers]
        target_ids = [item.target_id for item in self.numeric_target_modifiers]
        if len(set(modifier_ids)) != len(modifier_ids) or len(set(target_ids)) != len(target_ids):
            raise ValueError("constellation numeric target modifiers must be unique by ID and target")
        if len({item.mode_name for item in self.q_mode_overrides}) != len(self.q_mode_overrides):
            raise ValueError("Q mode overrides must name unique modes")
        for override in self.q_mode_overrides:
            if override.second_beat_gap_bonus_seconds is not None and self.id != "C1":
                raise ValueError("second-beat delay is a C1 modifier")
        return self


# AuthoringConstellation references these existing Stage C structures. Rebuild
# the wrappers once the forward types are defined; no duplicate IR schema is
# introduced for persistence.
AuthoringConstellation.model_rebuild()
CombatAuthoringNumericIRV1.model_rebuild()
CombatAuthoringNumericProposalIRV2.model_rebuild()


class GrowthAnchorPointIR(_StrictModel):
    level: Literal[6, 12, 15]
    factor: _BOUNDED_DECIMAL

    @model_validator(mode="after")
    def validate_factor(self) -> "GrowthAnchorPointIR":
        if not self.factor.is_finite() or self.factor <= 0:
            raise ValueError("growth anchor factors must be finite positive decimals")
        return self


class GrowthCurveOverrideIR(_StrictModel):
    curve_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    target_ids: list[_NUMERIC_VALUE_ID] = Field(min_length=1, max_length=74)
    anchors: list[GrowthAnchorPointIR] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def validate_curve_shape(self) -> "GrowthCurveOverrideIR":
        if self.curve_id == CANON_STANDARD_GROWTH_CURVE_ID:
            raise ValueError("custom growth curves cannot replace the standard curve ID")
        levels = [point.level for point in self.anchors]
        if set(levels) != {6, 12, 15}:
            raise ValueError("custom growth anchors must include levels 6, 12, and 15 exactly once")
        if len(set(self.target_ids)) != len(self.target_ids):
            raise ValueError("custom growth target IDs must be unique")
        return self


class CombatSkillKitNumericIRV1(_StrictModel):
    """Stage C contract: numeric inputs, sparse growth anchors, and C1–C6."""

    schema_version: Literal["combat_skillkit_numeric_ir_v1"] = COMBAT_SKILLKIT_NUMERIC_IR_V1
    values: dict[str, Decimal] = Field(max_length=74)
    growth_anchors: GrowthAnchorsIR
    constellations: list[ConstellationIR] = Field(min_length=6, max_length=6)

    @model_validator(mode="after")
    def validate_constellations(self) -> "CombatSkillKitNumericIRV1":
        ids = [item.id for item in self.constellations]
        if set(ids) != {f"C{number}" for number in range(1, 7)}:
            raise ValueError("Stage C must include C1 through C6 exactly once")
        if any(item.id != "C3" and not item.effect.strip() for item in self.constellations):
            raise ValueError("non-C3 constellations require an effect")
        if any(not key or len(key) > 100 for key in self.values):
            raise ValueError("numeric keys must be compact identifiers")
        if any(not value.is_finite() or value < 0 for value in self.values.values()):
            raise ValueError("numeric values must be finite and non-negative")
        return self


class CombatSkillKitNumericIRV2(_StrictModel):
    """Stage C contract with Canon growth as the default and sparse overrides."""

    schema_version: Literal["combat_skillkit_numeric_ir_v2"] = COMBAT_SKILLKIT_NUMERIC_IR_V2
    values: dict[_NUMERIC_VALUE_ID, _BOUNDED_DECIMAL] = Field(max_length=74)
    growth_curve_overrides: list[GrowthCurveOverrideIR] = Field(default_factory=list, max_length=16)
    constellations: list[ConstellationIRV2] = Field(min_length=6, max_length=6)

    @model_validator(mode="after")
    def validate_constellations(self) -> "CombatSkillKitNumericIRV2":
        ids = [item.id for item in self.constellations]
        if set(ids) != {f"C{number}" for number in range(1, 7)}:
            raise ValueError("Stage C must include C1 through C6 exactly once")
        if any(item.id != "C3" and not item.effect.strip() for item in self.constellations):
            raise ValueError("non-C3 constellations require an effect")
        if any(not key or len(key) > 100 for key in self.values):
            raise ValueError("numeric keys must be compact identifiers")
        if any(not value.is_finite() or value < 0 for value in self.values.values()):
            raise ValueError("numeric values must be finite and non-negative")
        return self


@dataclass(frozen=True)
class NumericTargetIR:
    key: str
    field_path: str
    unit: str
    purpose: str
    growth_scaled: bool = False
    skill_slot: str | None = None
    mode_name: str | None = None
    calibration_role: Literal["MECHANISM", "BALANCE"] = "MECHANISM"

    def as_prompt_value(
        self,
        *,
        default_growth_curve_id: str | None,
        include_calibration_role: bool = False,
    ) -> dict[str, Any]:
        value = {
            "key": self.key,
            "field_path": self.field_path,
            "unit": self.unit,
            "purpose": self.purpose,
            "growth_curve_id": (
                default_growth_curve_id or "CUSTOM_CURVE_REQUIRED"
                if self.growth_scaled
                else None
            ),
        }
        if include_calibration_role:
            value["calibration_role"] = self.calibration_role
        return value


def stable_mechanic_mode_id(mode: SkillModeIRV2) -> str:
    """Derive a stable mode identity from the persisted declaration."""
    return f"m_{_fingerprint({'name': mode.name, 'condition': mode.condition})[:16]}"


def stable_mechanic_group_id(mode: SkillModeIRV2 | None) -> str:
    return "main" if mode is None else f"mode_{stable_mechanic_mode_id(mode)}"


def stable_mechanic_action_id(
    slot: str,
    group_id: str,
    action: SkillActionIRV2,
) -> str:
    """Use typed content rather than list position as the action identity."""
    return f"a_{_fingerprint({'slot': slot, 'group_id': group_id, 'action': action.model_dump(mode='json')})[:16]}"


def numeric_action_target_id(
    slot: str,
    group_id: str,
    action: SkillActionIRV2,
) -> str:
    prefix = "resource" if action.kind in _RESOURCE_KINDS else action.kind
    return f"{prefix}_{slot}_{group_id}_{stable_mechanic_action_id(slot, group_id, action)}"


class CreativeIRValidationError(ValueError):
    """A compact, value-free validation failure with safe field paths."""

    def __init__(
        self,
        reason_code: str,
        field_paths: list[str],
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.field_paths = tuple(field_paths)
        self.details = dict(details or {})


def validate_stage_b_skill_slots(payload: Mapping[str, Any]) -> None:
    """Report Stage B slot and optional-R errors at their actual field paths."""

    issues: list[dict[str, str]] = []
    skills = payload.get("skills") if isinstance(payload, Mapping) else None
    if not isinstance(skills, Mapping):
        issues.append({
            "field_path": "skills",
            "rule_code": "FIELD_TYPE_OBJECT",
            "actual_type": _json_value_type(skills),
        })
    else:
        has_alias = "normal_attack" in skills
        has_canonical_attack = "basic_attack" in skills
        if has_alias and has_canonical_attack:
            issues.append({
                "field_path": "skills.basic_attack",
                "rule_code": "SKILL_SLOT_ALIAS_CONFLICT",
                "actual_type": "object",
            })

        known_slots = set(ALL_SKILL_SLOTS)
        unknown_slots = set(skills) - known_slots - {"normal_attack"}
        if unknown_slots:
            issues.append({
                "field_path": "skills",
                "rule_code": "SKILL_SLOT_UNKNOWN",
                "actual_type": "object",
            })

        present_slots = set(skills)
        if has_alias and not has_canonical_attack:
            present_slots.add("basic_attack")
        for slot in REQUIRED_SKILL_SLOTS:
            if slot not in present_slots:
                issues.append({
                    "field_path": f"skills.{slot}",
                    "rule_code": "SKILL_SLOT_REQUIRED",
                    "actual_type": "missing",
                })
                continue
            value = skills.get("normal_attack") if slot == "basic_attack" and has_alias else skills.get(slot)
            if not isinstance(value, Mapping):
                issues.append({
                    "field_path": f"skills.{slot}",
                    "rule_code": "FIELD_TYPE_OBJECT",
                    "actual_type": _json_value_type(value),
                })
            elif value.get("status") != "DEFINED":
                issues.append({
                    "field_path": f"skills.{slot}.status",
                    "rule_code": "REQUIRED_SKILL_UNRESOLVED",
                    "actual_type": _json_value_type(value.get("status")),
                })

        r_skill = skills.get("r")
        if "r" not in skills:
            issues.append({
                "field_path": "skills.r",
                "rule_code": "OPTIONAL_R_DECISION_REQUIRED",
                "actual_type": "missing",
            })
        elif not isinstance(r_skill, Mapping):
            issues.append({
                "field_path": "skills.r",
                "rule_code": "FIELD_TYPE_OBJECT",
                "actual_type": _json_value_type(r_skill),
            })
        elif r_skill.get("status") not in {"DEFINED", "NO_SKILL"}:
            issues.append({
                "field_path": "skills.r.status",
                "rule_code": "OPTIONAL_R_DECISION_REQUIRED",
                "actual_type": _json_value_type(r_skill.get("status")),
            })

    if issues:
        paths = list(dict.fromkeys(item["field_path"] for item in issues))
        raise CreativeIRValidationError(
            "STAGE_B_SKILL_SLOT_CONTRACT_INVALID",
            paths,
            details={"issues": issues[:16]},
        )


def _json_value_type(value: Any) -> str:
    if value is None:
        return "missing"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float, Decimal)):
        return "number"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, list):
        return "array"
    return "unknown"


def _q_direct_hit_mark(mechanics: Any) -> str | None:
    """Admit one fixed Q bonus gated by a timed mark from another skill."""
    skill = mechanics.skills.get("q")
    program = getattr(mechanics, "mechanic_program", None)
    if (not isinstance(skill, SkillMechanicIRV2) or skill.modes
            or (program is not None and program.rules)):
        return None
    bonuses = [
        action for action in skill.actions
        if isinstance(action, DamageActionIRV2) and action.condition_state_id
    ]
    if len(bonuses) != 1:
        return None
    bonus = bonuses[0]
    state_id = bonus.condition_state_id
    if (bonus.machine_event != "direct_hit" or bonus.target not in {"enemy", "selected_enemy"}
            or bonus.unit != "percent_atk" or bonus.dynamic_scaling is not None):
        return None
    # A mark created/cleared by Q itself would require explicit same-hit
    # ordering. Never infer that order or read a mark owned by the caster.
    if any(action.kind in _STATE_KINDS and action.reference_id == state_id for action in skill.actions):
        return None
    return state_id if _is_timed_enemy_mark(mechanics, state_id, require_executable=True) else None


def _is_timed_enemy_mark(mechanics: Any, state_id: str, *, require_executable: bool) -> bool:
    """Reject mixed ownership and require a real producer for newly supported actions."""
    if not any(state.state_id == state_id and state.lifecycle == "timed" for state in mechanics.states):
        return False
    has_creator = False
    for slot, source in mechanics.skills.items():
        for group in (source, *source.modes):
            for action in group.actions:
                if action.kind != "state_apply" or action.reference_id != state_id:
                    continue
                if action.target not in {"enemy", "selected_enemy", "all_enemies"}:
                    return False
                mode_name = None if group is source else group.name
                if not require_executable or _optional_r_runtime_state_creator(action, slot, mode_name, mechanics.states):
                    has_creator = True
    return has_creator


def _q_marked_target_grant(mechanics: Any, mark_id: str | None) -> StateApplyActionIRV2 | None:
    """Bind a Q self grant only when its implicit enemy mark has one possible ID."""
    if mark_id is None:
        return None
    candidates = [
        action for action in mechanics.skills["q"].actions
        if isinstance(action, StateApplyActionIRV2) and action.state_operation == "create_if_marked_target_exists"
    ]
    if len(candidates) != 1:
        return None
    grant = candidates[0]
    if grant.machine_event != "on_use" or grant.target != "self" or grant.reference_id == mark_id:
        return None
    # Several attacks may apply the same mark. A second enemy state makes
    # the unnamed gate ambiguous, even if its description sounds unrelated.
    enemy_marks = {
        action.reference_id
        for skill in mechanics.skills.values()
        for group in (skill, *skill.modes)
        for action in group.actions
        if action.kind == "state_apply" and action.target in {"enemy", "selected_enemy", "all_enemies"}
    }
    return grant if enemy_marks == {mark_id} else None


def has_bound_passive_damage(rule_ids: Any, program: MechanicProgramProposalV1 | MechanicProgramV1 | None) -> bool:
    """Check the same typed damage bindings before and after numeric compilation."""
    if not isinstance(rule_ids, list) or not rule_ids or not all(isinstance(item, str) for item in rule_ids):
        return False
    rules = {rule.rule_id: rule for rule in program.rules} if program else {}
    if len(set(rule_ids)) != len(rule_ids):
        return False
    for rule_id in rule_ids:
        rule = rules.get(rule_id)
        if (not rule_id.startswith("passive_reactive_damage_") or rule is None
                or rule.event_type != CONDITIONED_DAMAGE_RUNTIME_EVENT or rule.actor_scope != "owner"
                or not any(c.expression.operator == "state_exists" and
                           any(s.state_id == c.expression.state_id for s in program.states) for c in rule.conditions)
                or not any(c.condition_id == "source_skill_slots" and c.expression.operator in {"skill_slot", "any"}
                           for c in rule.conditions)
                or not any(op.operation == "emit_effect" and op.effect and op.effect.effect_type == "damage"
                           for op in rule.operations)):
            return False
    return True


def _dynamic_r_activation_state(mechanics: Any) -> str | None:
    """Recognize a target-mark gate shared by a receipt, damage and optional clear.

    A presence check never implies consumption. An explicit trailing clear
    must address the very same mark and target as the receipt-scaled hit.
    """
    skill = mechanics.skills.get("r")
    program = getattr(mechanics, "mechanic_program", None)
    if not isinstance(skill, SkillMechanicIRV2) or skill.modes or len(skill.actions) not in (2, 3):
        return None
    # A basic-hit passive that only emits damage cannot change R's payment
    # gate. Continue rejecting state mutations and rules that can fire on R.
    if program is not None and program.rules:
        passive = mechanics.skills.get("passive")
        for rule in program.rules:
            if (not passive or rule.rule_id not in passive.reactive_rule_ids
                    or any(op.operation != "emit_effect" or not op.effect or op.effect.effect_type != "damage"
                           for op in rule.operations)
                    or not any(c.expression.operator == "skill_slot" and c.expression.actor_scope == "source"
                               and c.expression.expected_skill_slot == "basic_attack" for c in rule.conditions)):
                return None
    spend, damage = skill.actions[:2]
    if (not isinstance(spend, ResourceSpendActionIRV2) or not isinstance(damage, DamageActionIRV2)
            or spend.machine_event != "on_use" or damage.machine_event != "on_use"
            or damage.target not in ("selected_enemy", "enemy") or not damage.condition_state_id
            or damage.dynamic_scaling is None or spend.receipt_ref != damage.dynamic_scaling.receipt_ref):
        return None
    state_id = damage.condition_state_id
    if len(skill.actions) == 3:
        clear = skill.actions[2]
        if (not isinstance(clear, StateClearActionIRV2) or clear.machine_event != "on_use"
                or clear.target not in {"enemy", "selected_enemy"} or clear.reference_id != state_id):
            return None
    # Existing two-action designs can retain an explicitly declared gap;
    # their payment gate stays closed until the mark can actually be applied.
    if not _is_timed_enemy_mark(mechanics, state_id, require_executable=len(skill.actions) == 3):
        return None
    return state_id


def validate_mechanics_against_concept(
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
) -> None:
    resource_map = {item.resource_id: item for item in concept.resources}
    state_ids = {item.state_id for item in mechanics.states}
    mechanic_program = getattr(mechanics, "mechanic_program", None)
    symbols = MechanicSymbolTable.build(
        resource_ids=set(resource_map),
        state_ids=state_ids,
        parameter_ids={item.parameter_id for item in mechanic_program.parameters} if mechanic_program else set(),
    )
    errors: list[str] = []
    reference_issues: list[dict[str, str]] = []
    # A declared state alone is not an executable precondition. The Runtime
    # emits state_consumed damage only after an actual direct-hit consumption.
    state_creators: set[str] = set()
    state_creator_positions: dict[str, list[tuple[str, str | None, int, str]]] = {}
    for slot, skill in mechanics.skills.items():
        groups = [(None, skill.actions), *((mode.name, mode.actions) for mode in skill.modes)]
        for mode_name, actions in groups:
            for action_index, action in enumerate(actions):
                if (
                    action.kind == "state_apply"
                    and getattr(action, "machine_event", None) is not None
                    and _machine_event_is_supported(action, slot=slot, mode_name=mode_name)
                ):
                    try:
                        state_id = symbols.resolve_state(action.reference_id).value
                    except ValueError:
                        continue
                    state_creators.add(state_id)
                    state_creator_positions.setdefault(state_id, []).append(
                        (slot, mode_name, action_index, action.machine_event)
                    )
    for slot, skill in mechanics.skills.items():
        if isinstance(skill, SkillMechanicIRV2):
            # A second press has one shared cooldown and one actual target.
            # A number in skill prose never authorizes another cast.
            second_hits = [action for action in skill.actions if action.machine_event == "second_hit"]
            if (bool(second_hits) != (skill.recast_window_ms is not None)
                    or (second_hits and (slot != "e" or skill.modes or skill.input_type != "direct_action"))
                    or sum(action.kind == "damage" for action in second_hits) > 1):
                errors.append(f"skills.{slot}.recast_window_ms")
                reference_issues.append({"field_path": errors[-1], "rule_code": "RECAST_WINDOW_INVALID"})
            if skill.recast_repeats_gain:
                direct_gains = [
                    action for action in skill.actions
                    if action.kind == "resource_gain" and action.machine_event == "direct_hit" and action.target == "self"
                ]
                if not second_hits or len(direct_gains) != 1:
                    errors.append(f"skills.{slot}.recast_repeats_gain")
                    reference_issues.append({"field_path": errors[-1], "rule_code": "RECAST_GAIN_INVALID"})
        action_groups = [(None, f"skills.{slot}.actions", skill.actions), *((mode.name, f"skills.{slot}.modes[{index}].actions", mode.actions) for index, mode in enumerate(skill.modes))]
        for mode_name, group_path, actions in action_groups:
            for index, action in enumerate(actions):
                path = f"{group_path}[{index}]"
                machine_event = getattr(action, "machine_event", None)
                if machine_event is not None and not _machine_event_is_supported(
                    action,
                    slot=slot,
                    mode_name=mode_name,
                ):
                    errors.append(f"{path}.machine_event")
                    reference_issues.append({"field_path": f"{path}.machine_event", "rule_code": "ACTION_EVENT_UNSUPPORTED"})
                if action.kind == "damage" and machine_event == "state_consumed":
                    state_id = getattr(action, "condition_state_id", None)
                    condition_path = f"{path}.condition_state_id"
                    rule_code = None
                    if state_id not in state_ids:
                        rule_code = "RESOURCE_ID_USED_AS_STATE" if state_id in resource_map else "STATE_CONSUMPTION_PRECONDITION_REQUIRED"
                    elif state_id in resource_map:
                        rule_code = "MECHANIC_ID_NAMESPACE_COLLISION"
                    elif state_id not in state_creators:
                        rule_code = "STATE_CREATION_PATH_REQUIRED"
                    elif not any(
                        candidate.kind == "state_consume"
                        and candidate.reference_id == state_id
                        and getattr(candidate, "machine_event", None) == "direct_hit"
                        for _, _, candidates in action_groups
                        for candidate in candidates
                    ):
                        rule_code = "STATE_CONSUMPTION_PATH_REQUIRED"
                    if rule_code:
                        errors.append(condition_path)
                        reference_issues.append({"field_path": condition_path, "rule_code": rule_code})
                elif action.kind == "damage" and getattr(action, "condition_state_id", None):
                    q_bonus = slot == "q" and _q_direct_hit_mark(mechanics) == action.condition_state_id
                    r_gate = slot == "r" and _dynamic_r_activation_state(mechanics) == action.condition_state_id
                    if not q_bonus and not r_gate:
                        errors.append(f"{path}.condition_state_id")
                        reference_issues.append({"field_path": f"{path}.condition_state_id", "rule_code": "DAMAGE_STATE_CONDITION_EVENT_INVALID"})
                if (
                    action.kind == "state_consume"
                    and machine_event is not None
                    and action.reference_id in state_ids
                    and action.reference_id not in state_creators
                ):
                    errors.append(f"{path}.reference_id")
                    reference_issues.append({"field_path": f"{path}.reference_id", "rule_code": "STATE_CREATION_PATH_REQUIRED"})
                elif action.kind == "state_consume" and machine_event is not None and action.reference_id in state_ids:
                    creators = state_creator_positions.get(action.reference_id, [])
                    local_precedes = any(
                        creator_slot == slot
                        and creator_mode == mode_name
                        and (
                            (creator_event == "on_use" and machine_event == "direct_hit")
                            or (creator_event == "direct_hit" and machine_event == "direct_hit" and creator_index < index)
                        )
                        for creator_slot, creator_mode, creator_index, creator_event in creators
                    )
                    cross_skill_source = any(creator_slot != slot for creator_slot, _, _, _ in creators)
                    if not local_precedes and not cross_skill_source:
                        errors.append(f"{path}.reference_id")
                        reference_issues.append({"field_path": f"{path}.reference_id", "rule_code": "STATE_CREATION_ORDER_INVALID"})
                if action.kind in _RESOURCE_KINDS:
                    reference_id = action.reference_id or ""
                    try:
                        resolved_resource_id = symbols.resolve_resource(reference_id)
                    except ValueError as error:
                        errors.append(f"{path}.reference_id")
                        reference_issues.append({"field_path": f"{path}.reference_id", "rule_code": getattr(error, "reason_code", "RESOURCE_REFERENCE_INVALID")})
                        resource = None
                    else:
                        resource = resource_map[resolved_resource_id.value]
                    if resource is not None and action.kind == "resource_gain" and slot not in resource.gained_by_slots:
                        errors.append(f"{path}.kind")
                        reference_issues.append({"field_path": f"{path}.kind", "rule_code": "RESOURCE_DIRECTION_CONFLICT"})
                    elif resource is not None and action.kind == "resource_spend" and slot not in resource.spent_by_slots:
                        errors.append(f"{path}.kind")
                        reference_issues.append({"field_path": f"{path}.kind", "rule_code": "RESOURCE_DIRECTION_CONFLICT"})
                    elif (
                        resource is not None
                        and isinstance(action, ResourceSpendActionIRV2)
                        and action.receipt_ref is not None
                        and resource.quantity_kind != "discrete_stack"
                    ):
                        errors.append(f"{path}.reference_id")
                        reference_issues.append({"field_path": f"{path}.reference_id", "rule_code": "SPEND_RECEIPT_REQUIRES_DISCRETE_STACK_RESOURCE"})
                elif action.kind in _STATE_KINDS:
                    try:
                        symbols.resolve_state(action.reference_id)
                    except ValueError as error:
                        errors.append(f"{path}.reference_id")
                        reference_issues.append({"field_path": f"{path}.reference_id", "rule_code": getattr(error, "reason_code", "STATE_REFERENCE_INVALID")})
    if mechanic_program is not None:
        requested_features = (
            set(concept.core_mechanic.mechanic_features)
            if isinstance(concept, CombatSkillKitConceptIRV2)
            else set()
        )
        unrequested = set(mechanic_program.represented_feature_ids) - requested_features
        if unrequested:
            errors.append("mechanic_program.represented_feature_ids")
        for issue in validate_mechanic_program_structure(
            mechanic_program,
            resource_ids=set(resource_map),
        ):
            path, separator, remainder = issue.partition(":")
            error_path = f"mechanic_program.{path}"
            errors.append(error_path)
            rule_code = remainder.split(":", 1)[0] if separator else "CREATIVE_IR_REFERENCE_INVALID"
            reference_issues.append({"field_path": error_path, "rule_code": rule_code})

        all_slots = set(ALL_SKILL_SLOTS)

        def possible_slots(expression: Any) -> set[str]:
            if expression.operator == "skill_slot" and expression.actor_scope in {"owner", "source"}:
                return {expression.expected_skill_slot} if expression.expected_skill_slot else all_slots
            if expression.operator in {"all", "any"} and expression.conditions:
                children = [possible_slots(child) for child in expression.conditions]
                if expression.operator == "all":
                    return set.intersection(all_slots, *children)
                return set.union(*children)
            if expression.operator == "not" and expression.conditions:
                child = expression.conditions[0]
                if child.operator == "skill_slot" and child.actor_scope in {"owner", "source"} and child.expected_skill_slot:
                    return all_slots - {child.expected_skill_slot}
            return all_slots

        for rule in mechanic_program.rules:
            candidate_slots = set(all_slots)
            for binding in rule.conditions:
                candidate_slots.intersection_update(possible_slots(binding.expression))
            for operation_index, operation in enumerate(rule.operations):
                directions = []
                if operation.operation == "resource_delta" and operation.resource_id:
                    directions.append((operation.resource_id, operation.direction, "resource_id"))
                effect = operation.effect
                if effect is not None and effect.effect_type == "resource_delta" and effect.resource_id:
                    directions.append((effect.resource_id, effect.direction, "effect.resource_id"))
                for resource_id, direction, operand in directions:
                    resource = resource_map.get(resource_id)
                    allowed_slots = set(resource.gained_by_slots if direction == "gain" else resource.spent_by_slots) if resource else set()
                    if resource is None or not candidate_slots or not candidate_slots.issubset(allowed_slots):
                        field_path = f"mechanic_program.rules.{rule.rule_id}.operations[{operation_index}].{operand}"
                        errors.append(field_path)
                        reference_issues.append({"field_path": field_path, "rule_code": "RESOURCE_DIRECTION_CONFLICT"})
    if errors:
        described_paths = {issue["field_path"] for issue in reference_issues}
        reference_issues.extend({"field_path": path, "rule_code": "CREATIVE_IR_REFERENCE_INVALID"} for path in errors if path not in described_paths)
        raise CreativeIRValidationError("CREATIVE_IR_REFERENCE_INVALID", errors, details={"issues": reference_issues})


@dataclass(frozen=True)
class _AuthoringMechanicSourceFragment:
    """Validated subset of a still-incomplete Authoring Draft."""

    skills: Mapping[str, SkillMechanicIRV2]
    states: list[StateMechanicIRV2]
    mechanic_program: None = None


def validate_authoring_mechanic_sources(
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    skills: Mapping[str, SkillMechanicIRV2],
    states: list[StateMechanicIRV2],
) -> None:
    """Validate saved manual source fragments with the normal Stage B rules.

    Authoring Drafts are intentionally saveable while incomplete, so this
    checks the submitted Typed IR subset without requiring all six skill slots.
    Final compilation still validates the complete mechanic contract.
    """

    validate_mechanics_against_concept(
        concept,
        _AuthoringMechanicSourceFragment(skills=skills, states=states),  # type: ignore[arg-type]
    )


def _machine_event_is_supported(action: Any, *, slot: str, mode_name: str | None) -> bool:
    """Use the same admission table exposed in Stage B prompts and schemas."""
    if action.machine_event is None:
        return True
    if action.machine_event == "combat_start" and action.target != "self":
        return False
    if action.machine_event == "second_hit" and (
        action.target not in ("enemy", "selected_enemy")
        or (action.kind == "damage" and action.unit != "percent_atk")
    ):
        return False
    for rule in STAGE_B_EVENT_RULES:
        if action.kind not in rule.kinds or action.machine_event not in rule.events or slot not in rule.slots:
            continue
        if rule.mode == "required" and mode_name is None:
            continue
        if rule.mode == "main" and mode_name is not None:
            continue
        if rule.state_operations and getattr(action, "state_operation", None) not in rule.state_operations:
            continue
        if rule.requires_consumed_state and not getattr(action, "condition_state_id", None):
            continue
        return True
    return False


def _optional_r_runtime_state_creator(action: Any, slot: str, mode_name: str | None, states: list[Any]) -> dict[str, Any] | None:
    """Return a state producer only when Stage B admits it and Runtime can receive it."""
    event = getattr(action, "machine_event", None)
    state_id = getattr(action, "reference_id", None)
    if action.kind != "state_apply" or event not in OPTIONAL_R_EVENT_LOWERING:
        return None
    if not _machine_event_is_supported(action, slot=slot, mode_name=mode_name):
        return None
    state = next((item for item in states if item.state_id == state_id), None)
    if state is None or action.state_operation not in {"create", "create_after_direct_hit", "create_after_legal_hit"}:
        return None
    if state.lifecycle == "event_bound" and state.expires_on not in OPTIONAL_R_EVENT_LOWERING:
        return None
    owner_scope = "owner" if action.target == "self" else "target"
    return {
        "state_id": state_id,
        "slot": slot,
        "mode": mode_name,
        "machine_event": event,
        "runtime_event": OPTIONAL_R_EVENT_LOWERING[event],
        "target": action.target,
        "owner_scope": owner_scope,
        "state_type": "qualification" if owner_scope == "owner" else "target_mark",
        "lifecycle": state.lifecycle,
        "expires_on": getattr(state, "expires_on", None),
    }


def concept_ir_from_payload(payload: dict[str, Any]) -> CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2:
    """Read the current Stage A contract and legacy saved proposals by version."""

    version = payload.get("schema_version")
    if version == COMBAT_SKILLKIT_CONCEPT_IR_V2:
        return CombatSkillKitConceptIRV2.model_validate(payload)
    if version == COMBAT_SKILLKIT_CONCEPT_IR_V1:
        return CombatSkillKitConceptIRV1.model_validate(payload)
    raise CreativeIRValidationError("CONCEPT_IR_VERSION_UNSUPPORTED", ["schema_version"])


def mechanics_ir_from_payload(
    payload: dict[str, Any],
    *,
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2 | None = None,
) -> CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2:
    """Read saved Stage B intent, current typed IR, or legacy contracts."""

    version = payload.get("schema_version")
    if version == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
        if concept is None:
            raise CreativeIRValidationError("MECHANIC_INTENT_CONCEPT_REQUIRED", ["schema_version"])
        intent = CombatSkillKitMechanicIntentIRV1.model_validate(payload)
        return compile_skillkit_mechanic_intent(intent, concept)
    if version == COMBAT_SKILLKIT_AUTHORING_IR_V1:
        return authoring_to_mechanics(CombatSkillKitAuthoringIRV1.model_validate(payload))
    if version == COMBAT_SKILLKIT_SKILL_IR_V2:
        return CombatSkillKitMechanicIRV2.model_validate(payload)
    if version == COMBAT_SKILLKIT_SKILL_IR_V1:
        return CombatSkillKitMechanicIRV1.model_validate(payload)
    raise CreativeIRValidationError("SKILL_IR_VERSION_UNSUPPORTED", ["schema_version"])


def _missing_action_timing(
    action: dict[str, Any], group: list[Any], *, slot: str, input_type: Any,
) -> tuple[str, str, str] | None:
    """Use only a shared trigger in this exact mode, or a known event boundary."""
    if (action.get("timing_intent") is not None or action.get("runtime_gap") not in (None, "")
            or action.get("kind") not in ("resource_gain", "state_apply")):
        return None
    trigger = action.get("trigger_text")
    if not isinstance(trigger, str) or not trigger.strip():
        return None
    # A generic direct_hit would fire on every strike. Preserve narrower
    # conditions as visible capability gaps instead of widening their effects.
    if slot == "basic_attack" and trigger in ("终结段命中时", "最后一段命中时", "末段命中时"):
        return "runtime_gap", "当前命中事件无法单独识别普攻的最后一段。", "FINAL_HIT_RUNTIME_GAP"
    if slot == "passive" and trigger in ("进入战斗时", "战斗开始时", "入战时"):
        if (input_type == "passive_trigger" and action.get("kind") == "state_apply"
                and action.get("target") == "self" and action.get("state_operation") == "create"):
            return "timing_intent", "combat_start", "PASSIVE_COMBAT_START"
        return "runtime_gap", "该入战动作暂不支持自动执行。", "COMBAT_START_RUNTIME_GAP"

    switch_entry = (
        slot == "support" and input_type == "support_switch"
        and trigger in ("切入完成时", "支援切入时", "支援切入完成时")
    )
    timings = []
    for peer in group:
        if not isinstance(peer, dict) or peer.get("trigger_text") != trigger:
            continue
        if peer.get("runtime_gap"):
            return None
        if peer.get("timing_intent") is not None:
            timings.append(peer["timing_intent"])
    if timings:
        timing = timings[0]
        if any(other != timing for other in timings) or (switch_entry and timing != "support_entry"):
            return None
        if timing == "direct_hit" or (timing == "support_entry" and slot == "support"):
            return "timing_intent", timing, "SAME_TRIGGER_TIMING"
    elif switch_entry:
        return "timing_intent", "support_entry", "SUPPORT_SWITCH_TIMING"
    return None


def _activation_from_cost_evidence(
    skill: dict[str, Any], actions: list[dict[str, Any]], authorized_resources: set[str],
) -> str | None:
    """Prefer explicit cost data over FREE. Never remove a numeric target or guess a spend."""
    fields = skill.get("numeric_fields", [])
    if skill.get("activation_cost_mode") != "FREE" or not isinstance(fields, list):
        return None
    spends = [
        action.get("resource") for action in actions
        if action.get("kind") == "resource_spend" and action.get("timing_intent") == "activation"
    ]
    if spends:
        if all(
            isinstance(ref, dict) and ref.get("namespace") == "resource"
            and isinstance(ref.get("id"), str) and ref["id"] in authorized_resources
            for ref in spends
        ):
            return "RESOURCE"
        return None
    if ("cooldown_seconds" in fields) != ("charges" in fields):
        return "COOLDOWN" if "cooldown_seconds" in fields else "CHARGES"
    return None


def _missing_receipt_parameters(
    skills: Mapping[str, Any],
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    program: Mapping[str, Any],
) -> list[tuple[str, dict[str, Any]]]:
    """Recover declarations from typed receipt links. Numeric values still belong to Stage C."""
    resources = {resource.resource_id: resource for resource in concept.resources}
    producers: set[str] = set()
    required: list[tuple[str, MechanicParameterSpecV1]] = []
    for slot, skill in skills.items():
        if slot not in ALL_SKILL_SLOTS or not isinstance(skill, dict):
            return []
        modes = skill.get("modes", [])
        if not isinstance(modes, list):
            return []
        for index, group in enumerate([skill, *modes]):
            if not isinstance(group, dict) or not isinstance(group.get("actions", []), list):
                return []
            group_path = f"skills.{slot}" if index == 0 else f"skills.{slot}.modes[{index - 1}]"
            # The lowerer requires the producer before its consumers. No receipt
            # may cross skill/mode boundaries or acquire a second producer.
            committed: set[str] = set()
            for position, action in enumerate(group.get("actions", [])):
                if not isinstance(action, dict):
                    return []
                path = f"{group_path}.actions[{position}]"
                if action.get("kind") == "resource_spend" and action.get("receipt_ref") is not None:
                    spend = ResourceSpendActionIntentIRV1.model_validate(action)
                    resource = resources.get(spend.resource.id)
                    can_commit = spend.timing_intent == "activation" or (
                        slot == "support" and spend.timing_intent == "support_entry"
                    )
                    if (not can_commit or spend.receipt_ref is None or spend.receipt_ref in producers
                            or resource is None or resource.quantity_kind != "discrete_stack"
                            or slot not in resource.spent_by_slots):
                        return []
                    producers.add(spend.receipt_ref)
                    committed.add(spend.receipt_ref)
                    if spend.minimum_spent_parameter_id:
                        required.append((f"{path}.minimum_spent_parameter_id", MechanicParameterSpecV1(
                            parameter_id=spend.minimum_spent_parameter_id, unit="resource_units",
                            purpose="本次需要实际消耗的最低资源数量",
                        )))
                if action.get("dynamic_scaling") is not None:
                    damage = DamageActionIntentIRV1.model_validate(action)
                    scaling = damage.dynamic_scaling
                    can_settle = (
                        damage.timing_intent == "direct_hit"
                        or (slot == "support" and damage.timing_intent == "support_entry")
                        or (slot == "r" and damage.timing_intent == "activation")
                    )
                    if (not can_settle or damage.unit != "percent_atk" or scaling is None
                            or scaling.receipt_ref not in committed):
                        return []
                    required.append((f"{path}.dynamic_scaling.coefficient_parameter_id", MechanicParameterSpecV1(
                        parameter_id=scaling.coefficient_parameter_id, unit="percent_atk_per_resource",
                        purpose="每实际消耗一单位资源追加的攻击力倍率",
                    )))

    existing = program.get("parameters", [])
    if not required or not isinstance(existing, list):
        return []
    declared = [MechanicParameterSpecV1.model_validate(item) for item in existing]
    units = {item.parameter_id: item.unit for item in declared}
    additions = []
    for path, parameter in required:
        if parameter.parameter_id in units:
            if units[parameter.parameter_id] != parameter.unit:
                return []
            continue
        units[parameter.parameter_id] = parameter.unit
        additions.append((path, parameter.model_dump(mode="json", exclude_none=True)))
    if additions:
        MechanicProgramProposalV1.model_validate({
            **program, "parameters": [*existing, *(item for _, item in additions)],
        })
    return additions


def normalize_stage_b_response_v2(
    payload: Mapping[str, Any],
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Apply only lossless Stage B normalizations with explicit source evidence."""

    result = copy.deepcopy(dict(payload))
    operations: list[dict[str, str]] = []

    def record(path: str, rule: str, target: str, basis: str) -> None:
        operations.append({
            "source_path": path,
            "rule": rule,
            "target_path": target,
            "semantic_basis": basis,
        })

    skills = result.get("skills")
    if isinstance(skills, dict) and "normal_attack" in skills and "basic_attack" not in skills:
        skills["basic_attack"] = skills.pop("normal_attack")
        record(
            "skills.normal_attack",
            "NORMAL_ATTACK_SLOT_ALIAS",
            "skills.basic_attack",
            "Both names refer to the same ordinary-attack slot; the skill object is moved without changing its content.",
        )

    if result.get("schema_version") == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1 and isinstance(skills, dict):
        if "extra" in skills and skills["extra"] is None:
            del skills["extra"]
            record("skills.extra", "REMOVE_NULL_SLOT_PLACEHOLDER", "skills",
                   "A null extra slot has no skill content. Non-null unknown slots still fail validation.")
        program = result.get("mechanic_program")
        version = "dynamic_resource_scaling_version"
        # Only the outer contract may opt in. Explicit nulls or mismatched
        # versions still have to pass the unmodified strict validators.
        if (isinstance(program, dict) and version not in program
                and result.get(version) == "dynamic_resource_scaling_v1"):
            program[version] = result[version]
            record(version, "INHERIT_SCALING_VERSION", f"mechanic_program.{version}",
                   "The parent intent explicitly opted in to the same scaling contract.")
        if result.get(version) == "dynamic_resource_scaling_v1":
            if program is None:
                program = {"schema_version": MECHANIC_PROGRAM_PROPOSAL_V1, version: result[version]}
            if isinstance(program, dict) and program.get(version) == result[version]:
                try:
                    additions = _missing_receipt_parameters(skills, concept, program)
                except ValidationError:
                    # Malformed evidence stays intact for the strict validation
                    # below. Never replace an invalid binding with a guessed one.
                    additions = []
                for source_path, declaration in additions:
                    parameters = program.setdefault("parameters", [])
                    record(source_path, "DECLARE_RECEIPT_PARAMETER", f"mechanic_program.parameters[{len(parameters)}]",
                           "Same-group spend receipt determines the parameter ID and unit without assigning a value.")
                    parameters.append(declaration)
                    result["mechanic_program"] = program
        state_scopes: dict[str, set[str]] = {}
        for slot, skill in skills.items():
            if slot not in ALL_SKILL_SLOTS or not isinstance(skill, dict):
                continue
            if skill.get("status") == "DEFINED":
                actions = skill.get("actions")
                if (slot == "basic_attack" and not skill.get("trigger") and not skill.get("modes")
                        and isinstance(actions, list) and actions and all(isinstance(item, dict)
                        and item.get("timing_intent") == "direct_hit" for item in actions)):
                    trigger = actions[0].get("trigger_text")
                    if (isinstance(trigger, str) and trigger.strip()
                            and all(item.get("trigger_text") == trigger for item in actions)):
                        skill["trigger"] = trigger
                        record("skills.basic_attack.actions", "INHERIT_COMMON_HIT_TRIGGER", "skills.basic_attack.trigger",
                               "Every direct-hit action has the same explicit trigger.")
                fields = skill.get("numeric_fields", [])
                if (skill.get("activation_cost_mode") == "COOLDOWN" and isinstance(fields, list)
                        and "cooldown_seconds" not in fields and "charges" not in fields and len(fields) < 3):
                    skill["numeric_fields"] = [*fields, "cooldown_seconds"]
                    record(f"skills.{slot}.activation_cost_mode", "DECLARE_COOLDOWN_TARGET",
                           f"skills.{slot}.numeric_fields", "Explicit cooldown requires a target, not an invented value.")
            groups = [(f"skills.{slot}.actions", skill.get("actions"))]
            modes = skill.get("modes")
            if isinstance(modes, list):
                groups.extend(
                    (f"skills.{slot}.modes[{index}].actions", mode.get("actions"))
                    for index, mode in enumerate(modes) if isinstance(mode, dict)
                )
            skill_actions = []
            for group_path, actions in groups:
                for index, action in enumerate(actions if isinstance(actions, list) else []):
                    if not isinstance(action, dict):
                        continue
                    kind = action.get("kind")
                    if not isinstance(kind, str) or kind not in _STAGE_B_ACTION_FIELDS:
                        continue
                    skill_actions.append(action)
                    if kind == "state_apply":
                        reference = action.get("state")
                        if (isinstance(reference, dict) and reference.get("namespace") == "state"
                                and isinstance(reference.get("id"), str)):
                            target = action.get("target")
                            scope = "owner" if target == "self" else "unknown"
                            if target in ("enemy", "selected_enemy", "all_enemies"):
                                scope = "target"
                            state_scopes.setdefault(reference["id"], set()).add(scope)
                        if "unit" in action and action["unit"] is None:
                            del action["unit"]
                            path = f"{group_path}[{index}]"
                            record(f"{path}.unit", "REMOVE_NULL_STATE_UNIT", path,
                                   "A state application has no quantity unit. Only a null placeholder is discarded.")
                        if (slot == "passive" and group_path == "skills.passive.actions"
                                and skill.get("input_type") == "passive_trigger"
                                and action.get("trigger_text") in ("入战时", "进入战斗时", "战斗开始时")
                                and action.get("target") == "self" and action.get("state_operation") == "create"
                                and action.get("timing_intent") in ("activation", None)
                                and action.get("runtime_gap") in (None, "", "当前事件表没有独立的入战事件。")):
                            # Also accept the exact historical placeholder generated here.
                            action.pop("runtime_gap", None)
                            action["timing_intent"] = None
                    timing = _missing_action_timing(action, actions, slot=slot, input_type=skill.get("input_type"))
                    if timing is not None and not (timing[1] == "combat_start" and group_path != "skills.passive.actions"):
                        key, value, rule = timing
                        action[key] = value
                        path = f"{group_path}[{index}]"
                        record(f"{path}.trigger_text", rule, f"{path}.{key}",
                               "Preserve the explicit trigger and its runtime limits within this action group.")
                    # These two keys were observed as empty placeholders on the wire.
                    # Keep nonempty or wrongly typed extras for strict validation.
                    for key in ("kind_note", "kind_placeholder_removed"):
                        if key in _STAGE_B_ACTION_FIELDS[kind] or key not in action:
                            continue
                        if action[key] not in (None, ""):
                            continue
                        action.pop(key)
                        action_path = f"{group_path}[{index}]"
                        record(
                            f"{action_path}.{key}",
                            "REMOVE_EMPTY_ACTION_NOTE",
                            action_path,
                            "An observed empty action note has no design or execution data.",
                        )

            cost_mode = _activation_from_cost_evidence(
                skill, skill_actions,
                {resource.resource_id for resource in concept.resources if slot in resource.spent_by_slots},
            )
            if cost_mode:
                skill["activation_cost_mode"] = cost_mode
                path = f"skills.{slot}.activation_cost_mode"
                record(path, f"FREE_TO_{cost_mode}_FROM_COST_EVIDENCE", path,
                       "Keep the assigned activation spend or the single declared cost target.")

        states = result.get("states")
        for index, state in enumerate(states if isinstance(states, list) else []):
            if not isinstance(state, dict) or state.get("lifecycle") != "timed":
                continue
            reference = state.get("state")
            if not isinstance(reference, dict) or reference.get("namespace") != "state":
                continue
            state_id = reference.get("id")
            scope = state.get("owner_scope")
            # Intent state ownership is derived from the creating actions.
            # An unknown, contradictory or unbound scope needs explicit review.
            if (isinstance(state_id, str) and scope in ("target", "owner")
                    and state_scopes.get(state_id) == {scope}):
                del state["owner_scope"]
                path = f"states[{index}]"
                record(f"{path}.owner_scope", "STATE_SCOPE_FROM_APPLY_TARGET", path,
                       "All typed creators already specify the same owner through their target.")

        # INVARIANT: namespace tags make Resource and State ownership explicit,
        # but the current typed IR also requires globally distinct identifier
        # strings. Rename only a uniquely declared State that collides with a
        # Stage A Resource; every typed reference is updated together, while
        # prose and Resource references stay byte-for-byte unchanged.
        try:
            validated_intent = CombatSkillKitMechanicIntentIRV1.model_validate(result)
        except ValidationError:
            return result, operations

        resource_ids = {resource.resource_id for resource in concept.resources}
        state_declaration_paths: dict[str, list[str]] = {}
        for index, state in enumerate(validated_intent.states):
            state_declaration_paths.setdefault(state.state.id, []).append(
                f"states[{index}].state.id"
            )
        if validated_intent.mechanic_program is not None:
            for index, state in enumerate(validated_intent.mechanic_program.states):
                state_declaration_paths.setdefault(state.state_id, []).append(
                    f"mechanic_program.states[{index}].state_id"
                )

        occupied_ids = resource_ids | set(state_declaration_paths)

        def new_state_id_for(colliding_id: str) -> str:
            stem = colliding_id[:34].rstrip("_") or "state"
            candidate = f"{stem}_state"
            suffix = 2
            while candidate in occupied_ids or not _STATE_ID.fullmatch(candidate):
                suffix_text = f"_state_{suffix}"
                candidate = f"{colliding_id[:40 - len(suffix_text)].rstrip('_')}{suffix_text}"
                suffix += 1
            return candidate

        def display_path(parts: tuple[Any, ...]) -> str:
            rendered = ""
            for part in parts:
                if isinstance(part, int):
                    rendered += f"[{part}]"
                else:
                    rendered = f"{rendered}.{part}" if rendered else str(part)
            return rendered or "$root"

        def rename_state_references(
            value: Any,
            parts: tuple[Any, ...],
            old_id: str,
            replacement_id: str,
            source_path: str,
        ) -> None:
            if isinstance(value, dict):
                if value.get("namespace") == "state" and value.get("id") == old_id:
                    value["id"] = replacement_id
                    record(
                        source_path,
                        "RESOURCE_STATE_NAMESPACE_ID_COLLISION",
                        display_path((*parts, "id")),
                        (
                            f"Stage A owns {old_id!r} as a Resource and exactly one declared Stage B State owns the same "
                            f"identifier. Only typed State references were renamed to {replacement_id!r}; mechanics and prose are unchanged."
                        ),
                    )
                for key, child in list(value.items()):
                    child_parts = (*parts, key)
                    if key == "state_id" and child == old_id:
                        value[key] = replacement_id
                        record(
                            source_path,
                            "RESOURCE_STATE_NAMESPACE_ID_COLLISION",
                            display_path(child_parts),
                            (
                                f"Stage A owns {old_id!r} as a Resource and exactly one declared Stage B State owns the same "
                                f"identifier. Only typed State references were renamed to {replacement_id!r}; mechanics and prose are unchanged."
                            ),
                        )
                    else:
                        rename_state_references(child, child_parts, old_id, replacement_id, source_path)
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    rename_state_references(child, (*parts, index), old_id, replacement_id, source_path)

        for state_id, declaration_paths in state_declaration_paths.items():
            if state_id not in resource_ids or len(declaration_paths) != 1:
                continue
            replacement_id = new_state_id_for(state_id)
            source_path = declaration_paths[0]
            rename_state_references(result, (), state_id, replacement_id, source_path)
            occupied_ids.add(replacement_id)
        return result, operations

    if result.get("schema_version") != COMBAT_SKILLKIT_SKILL_IR_V2:
        return result, operations

    stage_a_spends = {
        item.resource_id: set(item.spent_by_slots)
        for item in concept.resources
    }
    if not isinstance(skills, dict):
        return result, operations

    # The slot summary is metadata only for growth-scaled mechanic parameters.
    program = result.get("mechanic_program")
    parameters = program.get("parameters") if isinstance(program, dict) else None
    if isinstance(parameters, list):
        for index, parameter in enumerate(parameters):
            if (
                isinstance(parameter, dict)
                and parameter.get("growth_scaled") is False
                and "skill_slot" in parameter
            ):
                parameter.pop("skill_slot")
                record(
                    f"mechanic_program.parameters[{index}].skill_slot",
                    "DROP_NON_GROWTH_SKILL_SLOT",
                    f"mechanic_program.parameters[{index}]",
                    "skill_slot affects level lookup only when growth_scaled is true; the interpreter ignores it otherwise.",
                )

    for slot, skill in skills.items():
        if not isinstance(slot, str) or not isinstance(skill, dict):
            continue
        action_groups = [skill.get("actions", [])]
        modes = skill.get("modes", [])
        if isinstance(modes, list):
            action_groups.extend(
                mode.get("actions", []) for mode in modes if isinstance(mode, dict)
            )

        # An explicit on-use resource spend is stronger evidence than a
        # contradictory FREE summary, and Stage A must assign that resource to
        # this skill slot before the summary may be normalized.
        if skill.get("activation_cost_mode") == "FREE":
            stage_a_resource_ids = {
                resource_id
                for resource_id, spent_slots in stage_a_spends.items()
                if slot in spent_slots
            }
            matching_cost = any(
                isinstance(group, list)
                and any(
                    isinstance(action, dict)
                    and action.get("kind") == "resource_spend"
                    and action.get("machine_event") == "on_use"
                    and action.get("reference_id") in stage_a_resource_ids
                    for action in group
                )
                for group in action_groups
            )
            if matching_cost:
                skill["activation_cost_mode"] = "RESOURCE"
                record(
                    f"skills.{slot}.activation_cost_mode",
                    "FREE_TO_RESOURCE_FROM_STAGE_A_COST",
                    f"skills.{slot}.activation_cost_mode",
                    "The existing on-use spend references a Stage A resource explicitly spent by this slot.",
                )

    def normalize_condition(condition: Any, rule_scope: str, path: str) -> None:
        if not isinstance(condition, dict):
            return
        if condition.get("operator") == "skill_slot" and "actor_scope" not in condition:
            # The enclosing rule already filters to this scope. Repeating it on
            # the nested slot predicate leaves the accepted event set unchanged.
            if rule_scope in {"any", "owner", "other"}:
                condition["actor_scope"] = rule_scope
                record(
                    path,
                    "INHERIT_ENCLOSING_RULE_ACTOR_SCOPE",
                    f"{path}.actor_scope",
                    "The condition is nested under a rule with the same explicit actor filter.",
                )
        if condition.get("operator") == "event_parameter_compare":
            literal = condition.get("literal_value")
            comparison = condition.get("comparison")
            if (
                isinstance(literal, str)
                and isinstance(condition.get("parameter_key"), str)
                and condition.get("parameter_id") is None
                and condition.get("expected_value") is None
                and comparison in {"eq", "ne"}
            ):
                condition["operator"] = "event_parameter_match"
                condition["expected_value"] = literal
                condition.pop("literal_value", None)
                condition.pop("parameter_id", None)
                record(
                    path,
                    "STRING_EVENT_PARAMETER_TO_EXACT_MATCH",
                    path,
                    "The source value is a string and the operator uses exact string equality/inequality.",
                )
        nested = condition.get("conditions")
        if isinstance(nested, list):
            for index, child in enumerate(nested):
                normalize_condition(child, rule_scope, f"{path}.conditions[{index}]")

    if isinstance(program, dict):
        rules = program.get("rules")
        if isinstance(rules, list):
            for rule_index, rule in enumerate(rules):
                if not isinstance(rule, dict):
                    continue
                rule_scope = rule.get("actor_scope", "any")
                conditions = rule.get("conditions", [])
                if isinstance(conditions, list):
                    for condition_index, binding in enumerate(conditions):
                        if isinstance(binding, dict):
                            normalize_condition(
                                binding.get("expression"),
                                rule_scope,
                                f"mechanic_program.rules[{rule_index}].conditions[{condition_index}].expression",
                            )
                rule_operations = rule.get("operations", [])
                if isinstance(rule_operations, list):
                    for operation_index, operation in enumerate(rule_operations):
                        if not isinstance(operation, dict):
                            continue
                        expected_direction = {
                            "state_increment": "increase",
                            "state_decrement": "decrease",
                        }.get(operation.get("operation"))
                        if expected_direction is not None and operation.get("direction") == expected_direction:
                            operation.pop("direction")
                            record(
                                f"mechanic_program.rules[{rule_index}].operations[{operation_index}].direction",
                                "DROP_REDUNDANT_STATE_DIRECTION",
                                f"mechanic_program.rules[{rule_index}].operations[{operation_index}]",
                                "state_increment/state_decrement already encode the matching direction.",
                            )

    return result, operations


def build_numeric_targets(
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
) -> list[NumericTargetIR]:
    targets: list[NumericTargetIR] = []
    for slot in ALL_SKILL_SLOTS:
        skill = mechanics.skills[slot]
        if skill.status != "DEFINED":
            continue
        targets.extend(_numeric_targets_for_skill(slot, skill))

    for resource in concept.resources:
        if resource.accumulates:
            targets.append(NumericTargetIR(
                key=f"resource_{resource.resource_id}_cap",
                field_path=f"resources.{resource.resource_id}.cap",
                unit="resource_units",
                purpose=f"{resource.name} 的容量上限",
            ))
    mechanic_program = getattr(mechanics, "mechanic_program", None)
    generic_timed_state_ids = {
        state.state_id
        for state in mechanic_program.states
        if state.lifecycle == "timed"
    } if mechanic_program is not None else set()
    for state in mechanics.states:
        if state.lifecycle == "timed" and state.state_id not in generic_timed_state_ids:
            targets.append(NumericTargetIR(
                key=f"state_{state.state_id}_duration_seconds",
                field_path=f"states.{state.state_id}.duration_seconds",
                unit="seconds",
                purpose=f"状态「{state.name}」的持续时间",
            ))
    if mechanic_program is not None:
        for parameter in mechanic_program.parameters:
            semantic_purpose = parameter.purpose.casefold()
            mechanism_markers = (
                "threshold", "trigger", "cooldown", "duration", "interval", "window",
                "resource", "state", "cap", "cost", "threshold", "上限", "阈值", "触发",
                "冷却", "持续", "间隔", "窗口", "资源", "状态", "消耗", "获取",
            )
            mechanism_deciding = any(marker in semantic_purpose for marker in mechanism_markers)
            targets.append(NumericTargetIR(
                key=f"mechanic_{parameter.parameter_id}",
                field_path=f"mechanic_program.parameters.{parameter.parameter_id}",
                unit=parameter.unit,
                purpose=parameter.purpose,
                growth_scaled=parameter.growth_scaled,
                calibration_role=(
                    "BALANCE"
                    if parameter.unit == "percent_atk_per_resource"
                    or (
                        not mechanism_deciding
                        and (
                            parameter.growth_scaled
                            or parameter.unit in {"percent_atk", "percent_hp", "percent_def", "flat"}
                        )
                    )
                    else "MECHANISM"
                ),
            ))

    keys = [item.key for item in targets]
    paths = [item.field_path for item in targets]
    if len(set(keys)) != len(keys) or len(set(paths)) != len(paths):
        raise CreativeIRValidationError("NUMERIC_TARGET_COLLISION", ["numeric_targets"])
    if len(targets) > 74:
        raise CreativeIRValidationError("NUMERIC_TARGET_LIMIT_EXCEEDED", ["numeric_targets"])
    return targets


def validate_numeric_ir(
    numeric: CombatSkillKitNumericIRV1,
    targets: list[NumericTargetIR],
) -> None:
    expected = {item.key for item in targets}
    supplied = set(numeric.values)
    errors = [*(f"values.{key}" for key in sorted(expected - supplied)),
              *(f"values.{key}" for key in sorted(supplied - expected))]
    allowed_paths = {item.field_path for item in targets}
    for constellation_index, constellation in enumerate(numeric.constellations):
        seen: set[str] = set()
        for modifier_index, modifier in enumerate(constellation.modifiers):
            prefix = f"constellations.{constellation.id}.modifiers[{modifier_index}]"
            if modifier.field_path not in allowed_paths:
                errors.append(f"{prefix}.field_path")
            if modifier.field_path in seen:
                errors.append(f"{prefix}.field_path")
            seen.add(modifier.field_path)
            base_key = next((item.key for item in targets if item.field_path == modifier.field_path), None)
            if base_key is not None and modifier.operation == "add" and numeric.values.get(base_key) is not None:
                if numeric.values[base_key] + modifier.value < 0:
                    errors.append(f"{prefix}.value")
    if errors:
        raise CreativeIRValidationError("NUMERIC_IR_TARGET_INVALID", errors)
    for target in targets:
        if target.unit == "charges" and target.key in numeric.values:
            if numeric.values[target.key] != numeric.values[target.key].to_integral_value():
                raise CreativeIRValidationError("NUMERIC_IR_INTEGER_REQUIRED", [f"values.{target.key}"])


def validate_numeric_ir_v2(
    numeric: CombatSkillKitNumericIRV2,
    targets: list[NumericTargetIR],
    *,
    standard_growth_curve: dict[str, Any] | None,
) -> None:
    """Validate exact numeric IDs and sparse nonstandard growth assignments."""

    expected = {item.key for item in targets}
    supplied = set(numeric.values)
    missing_values = sorted(expected - supplied)
    extra_values = sorted(supplied - expected)
    errors = [
        *(f"values.{key}" for key in missing_values),
        *(f"values.{key}" for key in extra_values),
    ]
    targets_by_id = {item.key: item for item in targets}
    assignments: dict[str, str] = {}
    curve_ids: set[str] = set()

    for curve_index, curve in enumerate(numeric.growth_curve_overrides):
        prefix = f"growth_curve_overrides[{curve_index}]"
        if curve.curve_id in curve_ids:
            errors.append(f"{prefix}.curve_id")
        curve_ids.add(curve.curve_id)
        for target_index, target_id in enumerate(curve.target_ids):
            target_path = f"{prefix}.target_ids[{target_index}]"
            target = targets_by_id.get(target_id)
            if target is None or not target.growth_scaled:
                errors.append(target_path)
                continue
            if target_id in assignments:
                errors.append(target_path)
                continue
            assignments[target_id] = curve.curve_id

    for constellation in numeric.constellations:
        seen_numeric_targets: set[str] = set()
        for modifier_index, modifier in enumerate(constellation.numeric_target_modifiers):
            prefix = f"constellations.{constellation.id}.numeric_target_modifiers[{modifier_index}]"
            target = targets_by_id.get(modifier.target_id)
            operand = targets_by_id.get(modifier.operand_target_id)
            if target is None:
                errors.append(f"{prefix}.target_id")
            if operand is None or not modifier.operand_target_id.startswith("mechanic_"):
                errors.append(f"{prefix}.operand_target_id")
            if target is not None and operand is not None and target.unit != operand.unit:
                errors.append(f"{prefix}.operand_target_id")
            if modifier.target_id in seen_numeric_targets:
                errors.append(f"{prefix}.target_id")
            seen_numeric_targets.add(modifier.target_id)
        if constellation.q_mode_overrides:
            for override_index, override in enumerate(constellation.q_mode_overrides):
                path_prefix = f"constellations.{constellation.id}.q_mode_overrides[{override_index}]"
                declared_fields = {
                    item.field_path.rsplit(".", 1)[-1]
                    for item in targets
                    if (
                        (item.skill_slot == "q" and item.mode_name == override.mode_name)
                        or item.field_path.startswith(
                            f"skills.q.modes.{override.mode_name}.source_details."
                        )
                    )
                }
                if not declared_fields:
                    errors.append(f"{path_prefix}.mode_name")
                for field_name in _AXIS_MODE_MODIFIER_FIELDS:
                    if getattr(override, field_name) is not None and field_name not in declared_fields:
                        errors.append(f"{path_prefix}.{field_name}")

        followup = constellation.axis_followup
        if followup is not None:
            target = targets_by_id.get(followup.source_target_id)
            if target is None or not target.growth_scaled or not followup.source_target_id.startswith("damage_q_"):
                errors.append(f"constellations.{constellation.id}.axis_followup.source_target_id")

    missing_growth_targets: list[str] = []
    if standard_growth_curve is None:
        missing_growth_targets = sorted(
            item.key for item in targets
            if item.growth_scaled and item.key not in assignments
        )
        if missing_growth_targets:
            errors.append("growth_curve_overrides")
    else:
        _standard_growth_factors(standard_growth_curve)

    if errors:
        if missing_growth_targets:
            reason_code = "NUMERIC_GROWTH_CURVE_REQUIRED"
        elif any(path.startswith("growth_curve_overrides") for path in errors):
            reason_code = "NUMERIC_GROWTH_TARGET_INVALID"
        else:
            reason_code = "NUMERIC_IR_TARGET_INVALID"
        error_details = (
            {"missing_growth_targets": missing_growth_targets}
            if missing_growth_targets
            else None
        )
        raise CreativeIRValidationError(reason_code, errors, details=error_details)

    for target in targets:
        if target.unit == "charges" and target.key in numeric.values:
            if numeric.values[target.key] != numeric.values[target.key].to_integral_value():
                raise CreativeIRValidationError(
                    "NUMERIC_IR_INTEGER_REQUIRED", [f"values.{target.key}"]
                )


def authoring_numeric_ir_to_skillkit_numeric_ir_v2(
    authoring_numeric: CombatAuthoringNumericIRV1,
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
    *,
    standard_growth_curve: Mapping[str, Any] | None,
) -> CombatSkillKitNumericIRV2:
    """Lower saved authoring values into the existing executable numeric contract.

    Authoring target IDs are already stable references to the current typed
    mechanism. This conversion refuses missing, duplicate, or unrepresentable
    targets instead of guessing from labels or prose.
    """

    targets = build_numeric_targets(concept, mechanics)
    targets_by_id = {target.key: target for target in targets}
    entries_by_target: dict[str, AuthoringNumericEntry] = {}
    values: dict[str, Decimal] = {}
    for entry in authoring_numeric.values:
        target_id = entry.target_id
        if target_id is None or target_id not in targets_by_id:
            raise CreativeIRValidationError(
                "AUTHORING_NUMERIC_TARGET_UNRESOLVED",
                [f"values.{entry.authoring_id}.target_id"],
            )
        if target_id in entries_by_target:
            raise CreativeIRValidationError(
                "AUTHORING_NUMERIC_TARGET_DUPLICATE",
                [f"values.{entry.authoring_id}.target_id"],
            )
        entries_by_target[target_id] = entry
        values[target_id] = entry.value

    missing_targets = sorted(set(targets_by_id) - set(entries_by_target))
    if missing_targets:
        raise CreativeIRValidationError(
            "AUTHORING_NUMERIC_TARGETS_INCOMPLETE",
            [f"values.{target_id}" for target_id in missing_targets],
        )

    standard_factors = (
        _standard_growth_factors(dict(standard_growth_curve))
        if standard_growth_curve is not None
        else None
    )
    custom_curve_targets: dict[tuple[str, str, str], list[str]] = {}
    for target_id, target in targets_by_id.items():
        entry = entries_by_target[target_id]
        if not target.growth_scaled:
            expanded_values = entry.level_values
            if expanded_values and any(value != entry.value for value in expanded_values):
                raise CreativeIRValidationError(
                    "AUTHORING_NUMERIC_FIXED_TARGET_HAS_GROWTH",
                    [f"values.{entry.authoring_id}.level_values"],
                )
            continue

        if not entry.level_values:
            if standard_factors is None:
                raise CreativeIRValidationError(
                    "AUTHORING_NUMERIC_GROWTH_CURVE_REQUIRED",
                    [f"values.{entry.authoring_id}.level_values"],
                )
            continue
        if len(entry.level_values) != MAX_SKILL_LEVEL:
            raise CreativeIRValidationError(
                "AUTHORING_NUMERIC_GROWTH_CURVE_INCOMPLETE",
                [f"values.{entry.authoring_id}.level_values"],
            )

        if entry.value == 0:
            if any(value != 0 for value in entry.level_values):
                raise CreativeIRValidationError(
                    "AUTHORING_NUMERIC_GROWTH_BASE_ZERO",
                    [f"values.{entry.authoring_id}.value"],
                )
            continue

        factors = tuple(value / entry.value for value in entry.level_values)
        if entry.level_values[0] != entry.value or factors[0] != Decimal("1"):
            raise CreativeIRValidationError(
                "AUTHORING_NUMERIC_GROWTH_LEVEL_ONE_MISMATCH",
                [f"values.{entry.authoring_id}.level_values[0]"],
            )
        expected_levels = list(entry.level_values)
        if standard_factors is not None and (
            tuple(standard_factors) == factors
            or [Decimal(str(v)) for v in _expand_curve(entry.value, standard_factors)] == expected_levels
        ):
            continue
        candidate_anchors: list[tuple[Decimal, Decimal, Decimal]] = []
        if entry.level_12 is not None and entry.level_15 is not None:
            anchor_f12 = entry.level_12 / entry.value
            anchor_f15 = entry.level_15 / entry.value
            anchor_f6 = (
                standard_factors[5]
                if standard_factors is not None
                else Decimal("1") + (anchor_f12 - Decimal("1")) * Decimal("5") / Decimal("11")
            )
            candidate_anchors.append((anchor_f6, anchor_f12, anchor_f15))
        candidate_anchors.append((factors[5], factors[11], factors[14]))
        matched_anchors: tuple[Decimal, Decimal, Decimal] | None = None
        for anchors in candidate_anchors:
            if any(not value.is_finite() or value <= 0 for value in anchors):
                continue
            interpolated = _interpolate_growth_points([
                (1, Decimal("1")),
                (6, anchors[0]),
                (12, anchors[1]),
                (15, anchors[2]),
            ])
            if (
                tuple(interpolated) == factors
                or [Decimal(str(v)) for v in _expand_curve(entry.value, interpolated)] == expected_levels
            ):
                matched_anchors = anchors
                break
        if matched_anchors is None:
            raise CreativeIRValidationError(
                "AUTHORING_NUMERIC_GROWTH_CURVE_UNREPRESENTABLE",
                [f"values.{entry.authoring_id}.level_values"],
            )
        quantized_anchors = tuple(
            value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            for value in matched_anchors
        )
        signature = tuple(str(value) for value in quantized_anchors)
        custom_curve_targets.setdefault(signature, []).append(target_id)

    growth_overrides = [
        GrowthCurveOverrideIR(
            curve_id=f"curve_{_fingerprint({'anchors': signature})[:12]}",
            target_ids=sorted(target_ids),
            anchors=[
                GrowthAnchorPointIR(level=level, factor=Decimal(factor))
                for level, factor in zip((6, 12, 15), signature, strict=True)
            ],
        )
        for signature, target_ids in sorted(custom_curve_targets.items())
    ]
    constellations = [
        ConstellationIRV2.model_validate({
            "id": item.id,
            "name": item.name,
            "effect": item.effect,
            "q_mode_overrides": [mode.model_dump(mode="json") for mode in item.q_mode_overrides],
            "target_reassignment_on_invalidation": item.target_reassignment_on_invalidation,
            "axis_followup": item.axis_followup.model_dump(mode="json") if item.axis_followup else None,
            "mechanic_modifiers": [modifier.model_dump(mode="json") for modifier in item.mechanic_modifiers],
            "numeric_target_modifiers": [modifier.model_dump(mode="json") for modifier in item.numeric_target_modifiers],
        })
        for item in authoring_numeric.constellations
    ]
    if set(item.id for item in constellations) != {f"C{index}" for index in range(1, 7)}:
        raise CreativeIRValidationError(
            "AUTHORING_CONSTELLATIONS_INCOMPLETE",
            ["constellations"],
        )
    return CombatSkillKitNumericIRV2(
        values=values,
        growth_curve_overrides=growth_overrides,
        constellations=constellations,
    )


def numeric_ir_from_payload(
    payload: dict[str, Any],
) -> CombatSkillKitNumericIRV1 | CombatSkillKitNumericIRV2:
    """Parse a current or persisted legacy numeric proposal by its version tag."""

    version = payload.get("schema_version")
    if version == COMBAT_SKILLKIT_NUMERIC_IR_V1:
        return CombatSkillKitNumericIRV1.model_validate(payload)
    if version == COMBAT_SKILLKIT_NUMERIC_IR_V2:
        return CombatSkillKitNumericIRV2.model_validate(payload)
    raise CreativeIRValidationError("NUMERIC_IR_VERSION_UNSUPPORTED", ["schema_version"])


def normalize_numeric_ir_response(
    payload: dict[str, Any],
    targets: list[NumericTargetIR],
) -> tuple[CombatSkillKitNumericIRV2, list[str]]:
    """Apply only versioned, lossless shape conversions before strict validation."""

    version = payload.get("schema_version")
    operations: list[str] = []
    if version == COMBAT_SKILLKIT_NUMERIC_IR_V1:
        raise CreativeIRValidationError(
            "LEGACY_NUMERIC_IR_READ_ONLY",
            ["schema_version"],
            details={"legacy_contract": COMBAT_SKILLKIT_NUMERIC_IR_V1},
        )

    normalized_payload = copy.deepcopy(payload)
    curves = normalized_payload.get("growth_curve_overrides")
    if isinstance(curves, list):
        for curve in curves:
            anchors = curve.get("anchors") if isinstance(curve, dict) else None
            if not isinstance(anchors, list) or len(anchors) != 4:
                continue
            level_one = [point for point in anchors if isinstance(point, dict) and point.get("level") == 1]
            levels = [point.get("level") for point in anchors if isinstance(point, dict)]
            if len(level_one) != 1 or set(levels) != {1, 6, 12, 15}:
                continue
            try:
                level_one_factor = Decimal(str(level_one[0].get("factor")))
            except (InvalidOperation, TypeError, ValueError):
                continue
            if level_one_factor != Decimal("1"):
                continue
            curve["anchors"] = [point for point in anchors if point.get("level") != 1]
            operations.append("REMOVED_REDUNDANT_LEVEL_1_ANCHOR")
    numeric = CombatSkillKitNumericIRV2.model_validate(normalized_payload)
    return numeric, operations


def compile_creative_ir_to_skillkit_v2(
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
    numeric: CombatSkillKitNumericIRV1 | CombatSkillKitNumericIRV2,
    *,
    base_kit: dict[str, Any],
) -> CombatSkillKitV2:
    """Compile the three Creative IR proposals into the existing formal SkillKit."""

    validate_mechanics_against_concept(concept, mechanics)
    targets = build_numeric_targets(concept, mechanics)
    if isinstance(numeric, CombatSkillKitNumericIRV1):
        validate_numeric_ir(numeric, targets)
        legacy_growth_factors = _interpolate_growth_factors(numeric.growth_anchors)
        growth_factors_by_target = {
            target.key: legacy_growth_factors
            for target in targets
            if target.growth_scaled
        }
        growth_profile = {
            "version": "combat-skillkit-growth-anchors/1.0",
            "anchors": {
                "1": str(numeric.growth_anchors.level_1),
                "6": str(numeric.growth_anchors.level_6),
                "12": str(numeric.growth_anchors.level_12),
                "15": str(numeric.growth_anchors.level_15),
            },
            "factors": [float(value) for value in legacy_growth_factors],
            "rounding": "ROUND_HALF_UP",
            "decimal_places": 1,
            "interpolation": "piecewise_linear",
        }
    else:
        standard_curve = base_kit.get("_numeric_growth_curve_snapshot")
        validate_numeric_ir_v2(
            numeric,
            targets,
            standard_growth_curve=(
                standard_curve if isinstance(standard_curve, dict) else None
            ),
        )
        growth_factors_by_target, growth_profile = _growth_factors_for_numeric_ir_v2(
            numeric,
            targets,
            standard_curve=(standard_curve if isinstance(standard_curve, dict) else None),
        )
    _validate_confirmed_identity(concept, base_kit)

    values = numeric.values
    states_by_id = {item.state_id: item for item in mechanics.states}
    resources = [
        {
            "resource_id": item.resource_id,
            "name": item.name,
            "purpose": item.purpose,
            "accumulates": item.accumulates,
            "quantity_kind": item.quantity_kind,
            **({"cap": float(values[f"resource_{item.resource_id}_cap"])} if item.accumulates else {}),
        }
        for item in concept.resources
    ]
    states = []
    # COMPAT: V1 predates the optional Generic Mechanic Program. Its states
    # still use the legacy duration targets; do not synthesize a V2 program.
    mechanic_proposal = getattr(mechanics, "mechanic_program", None)
    program_state_specs = {
        state.state_id: state
        for state in mechanic_proposal.states
    } if mechanic_proposal is not None else {}
    state_duration_target_keys = {
        state_id: f"mechanic_{state.duration_parameter_id}"
        for state_id, state in program_state_specs.items()
        if state.lifecycle == "timed" and state.duration_parameter_id
    }
    for item in mechanics.states:
        state_payload = {
            "state_id": item.state_id,
            "name": item.name,
            "purpose": item.purpose,
        }
        if item.lifecycle == "timed":
            program_state = program_state_specs.get(item.state_id)
            numeric_key = (
                f"mechanic_{program_state.duration_parameter_id}"
                if program_state is not None and program_state.duration_parameter_id
                else f"state_{item.state_id}_duration_seconds"
            )
            state_payload["duration_seconds"] = float(values[numeric_key])
        elif item.lifecycle == "event_bound":
            state_payload["expires_on"] = item.expires_on
        states.append(state_payload)
    skills = {
        slot: _compile_skill(
            slot,
            skill,
            values,
            growth_factors_by_target,
            states_by_id,
            state_duration_target_keys,
        )
        for slot, skill in mechanics.skills.items()
    }
    target_multiplier_keys = _compiled_multiplier_keys(skills)
    r_skill = skills.get("r")
    r_configured = isinstance(r_skill, Mapping) and r_skill.get("status") == "DEFINED"
    c3_effect = (
        CONSTELLATION_3_FIXED_EFFECT_WITH_R
        if r_configured
        else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    )
    c3_skill_slots = (
        CONSTELLATION_3_SKILL_SLOTS_WITH_R
        if r_configured
        else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
    )
    constellations = []
    for item in numeric.constellations:
        progression_modifiers: dict[str, Any] = {}
        combat_modifiers: dict[str, Any] = {}
        if item.id == "C3":
            progression_modifiers.update({
                "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                "skill_slots": list(c3_skill_slots),
            })
        elif isinstance(item, ConstellationIR):
            if item.modifiers:
                progression_modifiers["proposal_only_modifiers"] = [
                    {
                        "field_path": modifier.field_path,
                        "operation": modifier.operation,
                        "value": float(modifier.value),
                        "effect": modifier.effect,
                        "execution_status": "PROPOSAL_ONLY",
                    }
                    for modifier in item.modifiers
                ]
        elif item.id != "C3":
            combat_modifiers = _compile_constellation_combat_modifiers(
                item,
                target_multiplier_keys,
            )
            generic_modifiers = getattr(item, "mechanic_modifiers", [])
            if generic_modifiers:
                combat_modifiers["generic_mechanics"] = {
                    "schema_version": "generic_mechanic_constellation_modifiers/1.0",
                    "modifier_ids": [modifier.modifier_id for modifier in generic_modifiers],
                    "execution_status": "STRUCTURED_AND_CONSUMED",
                }
        constellations.append({
            "id": item.id,
            "name": item.name,
            "effect": c3_effect if item.id == "C3" else item.effect,
            "combat_modifiers": combat_modifiers,
            "progression_modifiers": progression_modifiers,
            "execution_status": (
                "STRUCTURED_AND_CONSUMED"
                if item.id == "C3" or combat_modifiers
                else "PROPOSAL_ONLY"
            ),
        })

    mechanic_program = None
    mechanic_proposal = getattr(mechanics, "mechanic_program", None)
    if mechanic_proposal is not None:
        mechanic_program = _compile_generic_mechanic_program(
            mechanic_proposal,
            concept,
            numeric,
            values,
            growth_factors_by_target,
            character_id=base_kit["character_id"],
        )
    mechanic_program = _lower_optional_r_to_generic(
        mechanics, mechanic_program, resources=resources, values=values,
        growth_factors=growth_factors_by_target, character_id=base_kit["character_id"],
    )
    mechanic_program, typed_action_gaps = _lower_typed_actions_to_generic(
        mechanics,
        mechanic_program,
        resources=resources,
        values=values,
        growth_factors_by_target=growth_factors_by_target,
        numeric_targets=targets,
        numeric_constellations=(numeric.constellations if isinstance(numeric, CombatSkillKitNumericIRV2) else []),
        character_id=base_kit["character_id"],
        requested_features=(
            set(concept.core_mechanic.mechanic_features)
            if isinstance(concept, CombatSkillKitConceptIRV2)
            else set()
        ),
    )

    mechanism_execution = _mechanism_execution_summary(
        concept,
        mechanics,
        mechanic_program=mechanic_program,
    )
    if typed_action_gaps:
        known_gap_ids = {
            item.get("gap_id")
            for item in mechanism_execution["capability_gaps"]
            if isinstance(item, Mapping)
        }
        mechanism_execution["capability_gaps"].extend(
            gap.model_dump(mode="json")
            for gap in typed_action_gaps
            if gap.gap_id not in known_gap_ids
        )
        mechanism_execution["unmapped_action_paths"] = list(dict.fromkeys([
            *mechanism_execution["unmapped_action_paths"],
            *(gap.field_path for gap in typed_action_gaps if gap.field_path),
        ]))
        if mechanism_execution["status"] != "STRUCTURAL_ONLY":
            mechanism_execution["status"] = "STRUCTURED_NOT_EXECUTABLE"

    base_identity = base_kit.get("combat_identity", {})
    identity = {
        field: _normalized_identity_value(
            field,
            getattr(concept.combat_identity, field)
            if base_identity.get(field, "unresolved") == "unresolved"
            else base_identity[field],
        )
        for field in ("element", "combat_profession", "team_role")
    }
    kit_payload = {
        "schema_version": COMBAT_SKILLKIT_V2,
        "character_id": base_kit["character_id"],
        "execution_backend": "generic",
        "display_name": base_kit["display_name"],
        "design_version": base_kit["design_version"],
        "source_world": base_kit["source_world"],
        "source_fingerprint": base_kit["source_fingerprint"],
        "combat_identity": identity,
        "skills": skills,
        "resources": resources,
        "states": states,
        "triggers": [],
        "timelines": [],
        "level_scaling": {
            **copy.deepcopy(base_kit.get("level_scaling", {})),
            "growth_profile": growth_profile,
        },
        "constellations": constellations,
        "team_synergy": {
            "status": "PROPOSAL_ONLY",
            "partners": list(concept.team_synergy.partner_ids),
            "mechanism": copy.deepcopy(concept.team_synergy.model_dump(mode="json")),
            "core_mechanic": copy.deepcopy(concept.core_mechanic.model_dump(mode="json")),
            "design_tradeoffs": list(concept.design_tradeoffs),
            "core_loop": concept.core_mechanic.rule,
            "rotation_variants": {
                "normal": list(concept.normal_rotation),
                "advanced": list(concept.advanced_rotation),
            },
        },
        **(
            {"mechanic_program": mechanic_program.model_dump(mode="json")}
            if mechanic_program is not None
            else {}
        ),
        "validation_metadata": {
            "review_state": "REVIEW_REQUIRED",
            "findings": [],
            "mechanism_execution": mechanism_execution,
            **(
                {
                    "generic_mechanic_program": {
                        "schema_version": mechanic_program.schema_version,
                        "rule_count": len(mechanic_program.rules),
                        "state_count": len(mechanic_program.states),
                        "represented_feature_ids": list(mechanic_program.represented_feature_ids),
                        "capability_gaps": [item.model_dump(mode="json") for item in mechanic_program.capability_gaps],
                        "status": "STRUCTURED_NOT_EXECUTABLE" if not mechanic_program.rules else (
                            "EXECUTABLE_WITH_GAPS" if mechanic_program.capability_gaps else "STRUCTURED_AWAITING_TRACE"
                        ),
                    }
                }
                if mechanic_program is not None
                else {}
            ),
            "constellation_execution": {
                item["id"]: item["execution_status"] for item in constellations
            },
        },
    }
    _validate_compiled_event_sources(skills, base_kit["character_id"])
    try:
        return CombatSkillKitV2.model_validate(kit_payload)
    except Exception as error:
        field_paths = _safe_error_paths(error)
        raise CreativeIRValidationError("COMPILED_SKILLKIT_SCHEMA_INVALID", field_paths) from None


def _lower_optional_r_to_generic(
    mechanics: Any, program: MechanicProgramV1 | None, *, resources: list[dict[str, Any]],
    values: Mapping[str, Decimal], growth_factors: Mapping[str, list[Decimal]], character_id: str,
) -> MechanicProgramV1 | None:
    """Lower typed R into the existing generic interpreter, never legacy fallback.

    Typed resource actions already enter the generic ledger through the Web
    event adapter, so they must not be settled a second time here. Explicit R
    rules remain authoritative. Other slots and unrepresented core features are
    left alone; executing R does not certify the rest of the kit's capability gaps.
    """
    skill = mechanics.skills.get("r")
    if not isinstance(skill, SkillMechanicIRV2) or skill.status != "DEFINED":
        return program
    data = program.model_dump(mode="python") if program is not None else {
        "owner_actor_id": character_id,
        "resources": [{key: resource[key] for key in ("resource_id", "cap", "accumulates") if key in resource} for resource in resources],
        "states": [], "rules": [],
        "parameters": {}, "parameter_units": {}, "parameter_level_scaling": {}, "parameter_skill_slots": {},
    }
    # A caller supplying an explicit generic R implementation owns its lowering.
    def references_r(expression: Mapping[str, Any]) -> bool:
        if expression.get("operator") == "not":
            return False
        if expression.get("operator") == "skill_slot" and expression.get("expected_skill_slot") == "r" and expression.get("actor_scope") != "other":
            return True
        return any(references_r(child) for child in expression.get("conditions", []))

    if any(
        references_r(binding["expression"])
        for rule in data["rules"]
        if rule["actor_scope"] != "other"
        and not rule["rule_id"].startswith("r_reactive_damage_")
        for binding in rule["conditions"]
    ):
        return program
    state_specs = {state["state_id"]: state for state in data["states"]}
    source_states = {state.state_id: state for state in mechanics.states}
    groups = [
        (None, "main", skill.actions),
        *((mode, stable_mechanic_group_id(mode), mode.actions) for mode in skill.modes),
    ]
    generated_parameters: set[str] = set()

    def add_parameter(key: str, value: Decimal, unit: str, *, factors: list[Decimal] | None = None) -> None:
        if key in generated_parameters:
            return
        if key in data["parameters"]:
            raise CreativeIRValidationError("R_COMPILED_PARAMETER_CONFLICT", ["skills.r.actions"])
        generated_parameters.add(key)
        data["parameters"][key] = value
        data["parameter_units"][key] = unit
        if factors is not None:
            data["parameter_level_scaling"][key] = [Decimal(str(item)) for item in _expand_curve(value, factors)]
            data["parameter_skill_slots"][key] = "r"

    def numeric_effect(action: Any, group: str, index: int) -> dict[str, Any]:
        action_identity = stable_mechanic_action_id("r", group, action)
        value_key = _action_value_key("r", group, index, action.kind, action)
        parameter = f"typed_r_{group}_{action_identity}_{action.kind}"
        add_parameter(parameter, values[value_key], action.unit, factors=growth_factors.get(value_key) if action.kind == "damage" else None)
        if action.kind == "damage":
            bindings = data.setdefault("numeric_target_bindings", [])
            binding = {
                "target_id": value_key, "unit": action.unit,
                "binding_kind": "parameter", "parameter_id": parameter,
            }
            if binding not in bindings:
                bindings.append(binding)
        target = AUTHORING_TARGET_TO_RUNTIME_TARGET[action.target]
        return {"operation_id": f"emit_{group}_{action_identity}", "operation": "emit_effect", "effect": {
            "effect_id": f"typed_r_{group}_{action_identity}", "effect_type": action.kind, "target": target,
            "amount_parameter_id": parameter, "unit": action.unit,
            "once_per_source_action": action.kind == "damage",
        }}

    def require_state(state_id: str, target: str) -> str:
        owner_scope = "owner" if target == "self" else "target"
        state_type = "qualification" if owner_scope == "owner" else "target_mark"
        if state_id in state_specs:
            if (
                state_specs[state_id]["owner_scope"] != owner_scope
                or state_specs[state_id]["state_type"] != state_type
                or state_specs[state_id]["lifecycle"] != source_states[state_id].lifecycle
            ):
                raise CreativeIRValidationError("R_STATE_BINDING_CONFLICT", ["skills.r.actions"])
            return state_id
        state = source_states[state_id]
        spec = {
            "state_id": state_id,
            "state_type": state_type,
            "lifecycle": state.lifecycle,
            "owner_scope": owner_scope,
        }
        if state.lifecycle == "timed":
            key = f"typed_r_{state_id}_duration"
            add_parameter(key, values[f"state_{state_id}_duration_seconds"], "seconds")
            spec["duration_parameter_id"] = key
        elif state.lifecycle == "event_bound":
            expiry = OPTIONAL_R_EVENT_LOWERING.get(state.expires_on)
            if expiry is None:
                raise CreativeIRValidationError("R_STATE_EXPIRY_NOT_REPRESENTABLE", ["skills.r.actions"])
            spec["expires_on_event"] = expiry
        state_specs[state_id] = spec
        data["states"].append(spec)
        return state_id

    def state_effect(
        state_id: str,
        effect_type: str,
        identity: str,
        target: str,
        *,
        per_target: bool = False,
    ) -> dict[str, Any]:
        return {"operation_id": identity, "operation": "emit_effect", "effect": {
            "effect_id": f"typed_r_{identity}", "effect_type": effect_type,
            "target": "owner" if target == "self" else "target", "state_id": state_id,
            "once_per_source_action": not per_target,
        }}

    # The same character can create a target-scoped state with a valid existing
    # skill (for example, Support on a legal support switch) and consume it with
    # R later. Lower only producers for states R actually references; preserve
    # the other slots' SkillKit data and their unrelated mechanics.
    def generic_state_creator_exists(state_id: str, runtime_event: str) -> bool:
        for rule in data["rules"]:
            if rule["event_type"] != runtime_event:
                continue
            for operation in rule["operations"]:
                if operation["operation"] in {"state_create", "state_replace", "state_refresh"} and operation["state_id"] == state_id:
                    return True
                effect = operation.get("effect")
                if operation["operation"] == "emit_effect" and isinstance(effect, Mapping) and effect.get("effect_type") == "state_apply" and effect.get("state_id") == state_id:
                    return True
        return False

    source_state_groups = {
        source_slot: [(None, "main", source_skill.actions),
                      *((mode.name, f"mode_{mode_index}", mode.actions) for mode_index, mode in enumerate(source_skill.modes))]
        for source_slot, source_skill in mechanics.skills.items()
        if source_slot != "r"
    }
    r_state_ids = {
        action.reference_id for action in [*skill.actions, *(nested for mode in skill.modes for nested in mode.actions)]
        if action.kind in _STATE_KINDS
    }
    r_state_ids.update(
        action.condition_state_id for action in [*skill.actions, *(nested for mode in skill.modes for nested in mode.actions)]
        if isinstance(action, DamageActionIRV2) and action.condition_state_id
    )
    for rule in data["rules"]:
        if not isinstance(rule.get("rule_id"), str) or not rule["rule_id"].startswith("r_reactive_damage_"):
            continue
        for binding in rule.get("conditions", []):
            expression = binding.get("expression") if isinstance(binding, Mapping) else None
            if isinstance(expression, Mapping) and expression.get("operator") == "state_exists":
                state_id = expression.get("state_id")
                if isinstance(state_id, str):
                    r_state_ids.add(state_id)
        for operation in rule.get("operations", []):
            if not isinstance(operation, Mapping):
                continue
            state_id = operation.get("state_id")
            if isinstance(state_id, str):
                r_state_ids.add(state_id)
            effect = operation.get("effect")
            effect_state_id = effect.get("state_id") if isinstance(effect, Mapping) else None
            if isinstance(effect_state_id, str):
                r_state_ids.add(effect_state_id)
    gate = _dynamic_r_activation_state(mechanics)
    if gate:
        # A missing producer event (e.g. an unsupported second hit) must
        # leave this gate closed. Never promote it to a generic first hit.
        require_state(gate, "selected_enemy")
    for source_slot, source_skill in mechanics.skills.items():
        if source_slot == "r":
            continue
        for source_mode, source_group, source_actions in source_state_groups[source_slot]:
            for source_index, source_action in enumerate(source_actions):
                creator = _optional_r_runtime_state_creator(source_action, source_slot, source_mode, mechanics.states)
                if creator is None or creator["state_id"] not in r_state_ids or generic_state_creator_exists(creator["state_id"], creator["runtime_event"]):
                    continue
                state_id = creator["state_id"]
                if state_id not in state_specs:
                    require_state(source_action.reference_id, source_action.target)
                elif (
                    state_specs[state_id]["lifecycle"] != creator["lifecycle"]
                    or state_specs[state_id]["owner_scope"] != creator["owner_scope"]
                    or state_specs[state_id]["state_type"] != creator["state_type"]
                ):
                    raise CreativeIRValidationError("R_STATE_BINDING_CONFLICT", [f"skills.{source_slot}.{source_group}.actions[{source_index}]"])
                rule_id = f"typed_r_closure_{source_slot}_{source_group}_{source_index}"
                conditions = [{"condition_id": "producer_slot", "expression": {"operator": "skill_slot", "actor_scope": "owner", "expected_skill_slot": source_slot}}]
                if source_mode is not None:
                    conditions.append({"condition_id": "producer_mode", "expression": {"operator": "skill_mode", "actor_scope": "owner", "expected_mode_id": source_mode}})
                data["rules"].append({
                    "rule_id": rule_id,
                    "event_type": creator["runtime_event"],
                    "actor_scope": "owner",
                    "conditions": conditions,
                    "operations": [state_effect(
                        state_id,
                        "state_apply",
                        rule_id,
                        source_action.target,
                        per_target=source_action.target == "all_enemies",
                    )],
                    "dedupe_scope": (
                        "source_action_target"
                        if source_action.target == "all_enemies"
                        else "source_action"
                    ),
                })

    for mode, group, actions in groups:
        mode_name = mode.name if mode is not None else None
        for index, action in enumerate(actions):
            event = _machine_event(action)
            if event not in {"direct_hit", "on_use", "target_invalidated"}:
                # state_consumed damage is emitted atomically with its consumer
                # below; null/unsupported intents remain visible capability gaps.
                continue
            if action.kind in _RESOURCE_KINDS:
                continue
            if isinstance(action, DamageActionIRV2) and action.dynamic_scaling is not None:
                # Receipt-bound Damage has a single consumer in the typed
                # lowerer. The optional R path must not emit a fixed duplicate.
                continue
            if gate and action.kind == "state_clear":
                # A standalone clear would run before dynamic damage and even
                # after a failed payment. The typed receipt owns all three.
                continue
            conditions = [{"condition_id": "owner_r", "expression": {"operator": "skill_slot", "actor_scope": "owner", "expected_skill_slot": "r"}}]
            if event == "target_invalidated":
                # Target invalidation is not a fresh R use/hit. Its target-scoped
                # state identifies what may be cleared; no skill-slot forgery.
                conditions = []
            if mode_name is not None and event != "target_invalidated":
                conditions.append({"condition_id": "r_mode", "expression": {"operator": "skill_mode", "actor_scope": "owner", "expected_mode_id": mode_name}})
            operations = []
            if action.kind in _MAGNITUDE_KINDS:
                operations.append(numeric_effect(action, group, index))
            elif action.kind in _STATE_KINDS:
                state_id = require_state(action.reference_id, action.target)
                per_target = action.target == "all_enemies"
                if action.kind == "state_consume":
                    conditions.append({"condition_id": "state_available", "expression": {"operator": "state_exists", "state_id": state_id}})
                    # The bonus and consumption share one conditional transaction.
                    # No state means neither bonus nor a fabricated consumption.
                    for bonus_index, bonus in enumerate(skill.actions):
                        if bonus.kind == "damage" and bonus.machine_event == "state_consumed" and bonus.condition_state_id == state_id:
                            operations.append(numeric_effect(bonus, "main", bonus_index))
                    operations.append(state_effect(
                        state_id,
                        "state_consume",
                        f"consume_{group}_{index}",
                        action.target,
                        per_target=per_target,
                    ))
                    if action.state_operation == "consume_then_refresh":
                        operations.append(state_effect(
                            state_id,
                            "state_apply",
                            f"refresh_{group}_{index}",
                            action.target,
                            per_target=per_target,
                        ))
                elif action.kind == "state_clear":
                    operations.append({"operation_id": f"clear_{group}_{index}", "operation": "state_clear", "state_id": state_id})
                else:
                    operations.append(state_effect(
                        state_id,
                        "state_apply",
                        f"create_{group}_{index}",
                        action.target,
                        per_target=per_target,
                    ))
            if operations:
                data["rules"].append({"rule_id": f"typed_r_{group}_{index}", "event_type": OPTIONAL_R_EVENT_LOWERING[event],
                    "actor_scope": "any" if event == "target_invalidated" else "owner", "conditions": conditions, "operations": operations,
                    "dedupe_scope": (
                        "source_action_target"
                        if action.kind in _STATE_KINDS and action.target == "all_enemies"
                        else "event" if action.kind in {"heal", "shield"} else "source_action"
                    ), "priority": 100 - index})
    return MechanicProgramV1.model_validate(data)


def _lower_typed_actions_to_generic(
    mechanics: Any,
    program: MechanicProgramV1 | None,
    *,
    resources: list[dict[str, Any]],
    values: Mapping[str, Decimal],
    growth_factors_by_target: Mapping[str, list[Decimal]],
    numeric_targets: list[NumericTargetIR],
    numeric_constellations: list[Any],
    character_id: str,
    requested_features: set[str],
) -> tuple[MechanicProgramV1 | None, list[MechanicCapabilityGapV1]]:
    """Lower supported Typed resource and state actions into Generic Runtime.

    This uses only typed action kinds, explicit event IDs, references and the
    declared state lifecycle. Creative prose never supplies missing semantics.
    Other magnitude settlement, follow-up scheduling and unsupported state relations
    remain capability gaps.
    """

    if program is None:
        data: dict[str, Any] = {
            "owner_actor_id": character_id,
            "states": [],
            "parameters": {},
            "parameter_units": {},
            "parameter_level_scaling": {},
            "parameter_skill_slots": {},
            "resources": [
                {
                    key: resource[key]
                    for key in ("resource_id", "cap", "accumulates", "quantity_kind")
                    if key in resource
                }
                for resource in resources
            ],
            "dynamic_resource_scaling_version": getattr(
                getattr(mechanics, "mechanic_program", None),
                "dynamic_resource_scaling_version",
                None,
            ),
            "numeric_target_bindings": [],
            "constellation_numeric_modifiers": [],
            "rules": [],
            "capability_gaps": [],
            "represented_feature_ids": [],
            "feature_bindings": [],
        }
    else:
        data = program.model_dump(mode="python")

    numeric_targets_by_id = {item.key: item for item in numeric_targets}
    target_bindings = {
        item["target_id"]: item for item in data.get("numeric_target_bindings", [])
    }

    def bind_numeric_target(
        target_id: str,
        unit: str,
        *,
        binding_kind: str,
        parameter_id: str | None = None,
        resource_id: str | None = None,
        path: str,
    ) -> None:
        target = numeric_targets_by_id.get(target_id)
        if target is None or target_id not in values:
            raise CreativeIRValidationError("NUMERIC_TARGET_BINDING_UNKNOWN", [path])
        if target.unit != unit:
            raise CreativeIRValidationError("NUMERIC_TARGET_BINDING_UNIT_MISMATCH", [path])
        binding = {
            "target_id": target_id,
            "unit": unit,
            "binding_kind": binding_kind,
            "parameter_id": parameter_id,
            "resource_id": resource_id,
        }
        previous = target_bindings.get(target_id)
        if previous is not None and previous != binding:
            raise CreativeIRValidationError("NUMERIC_TARGET_BINDING_CONFLICT", [path])
        if previous is None:
            data["numeric_target_bindings"].append(binding)
            target_bindings[target_id] = binding

    generated_action_ids: set[str] = set()
    typed_feature_candidates: list[dict[str, Any]] = []
    seen_action_ids: set[str] = set()
    gaps: list[MechanicCapabilityGapV1] = []
    state_specs = {item["state_id"]: item for item in data["states"]}

    def current_rules() -> list[MechanicRuleV1]:
        return [
            rule if isinstance(rule, MechanicRuleV1) else MechanicRuleV1.model_validate(rule)
            for rule in data["rules"]
        ]

    def action_path(slot: str, mode_index: int | None, action_index: int) -> str:
        if mode_index is None:
            return f"skills.{slot}.actions[{action_index}]"
        return f"skills.{slot}.modes[{mode_index}].actions[{action_index}]"

    def action_identity(slot: str, group_id: str, action: SkillActionIRV2) -> str:
        return stable_mechanic_action_id(slot, group_id, action)

    def source_rule_matches(
        rule: Any,
        *,
        slot: str,
        mode_name: str | None,
        allow_state_condition: str | None = None,
        state_actor_scope: str | None = None,
    ) -> bool:
        if rule.actor_scope != "owner":
            return False
        conditions = [binding.expression for binding in rule.conditions]
        slot_conditions = [item for item in conditions if item.operator == "skill_slot"]
        mode_conditions = [item for item in conditions if item.operator == "skill_mode"]
        state_conditions = [item for item in conditions if item.operator == "state_exists"]
        if len(slot_conditions) != 1 or slot_conditions[0].expected_skill_slot != slot or slot_conditions[0].actor_scope != "owner":
            return False
        if mode_name is None:
            if mode_conditions:
                return False
        elif len(mode_conditions) != 1 or mode_conditions[0].expected_mode_id != mode_name or mode_conditions[0].actor_scope != "owner":
            return False
        if allow_state_condition is None:
            return not state_conditions and len(conditions) == 1 + len(mode_conditions)
        return (
            len(state_conditions) == 1
            and state_conditions[0].state_id == allow_state_condition
            and state_conditions[0].actor_scope in {None, state_actor_scope}
            and len(conditions) == 2 + len(mode_conditions)
        )

    def source_rule_overlaps(
        rule: Any,
        *,
        slot: str,
        mode_name: str | None,
    ) -> bool:
        if rule.actor_scope == "other":
            return False

        def condition_can_match_source(expression: Any) -> bool:
            if expression.operator == "skill_slot":
                return (
                    expression.expected_skill_slot == slot
                    and expression.actor_scope != "other"
                )
            if expression.operator == "skill_mode":
                return (
                    expression.expected_mode_id == mode_name
                    and expression.actor_scope != "other"
                )
            if expression.operator == "all":
                return all(condition_can_match_source(item) for item in expression.conditions)
            if expression.operator == "any":
                return any(condition_can_match_source(item) for item in expression.conditions)
            # State, resource and timing predicates may be true for this event.
            # Keep overlap conservative unless a source predicate excludes it.
            return True

        return all(
            condition_can_match_source(binding.expression)
            for binding in rule.conditions
        )

    def existing_state_action(
        *,
        action: SkillActionIRV2,
        slot: str,
        mode_name: str | None,
        event_type: str,
        state_spec: Mapping[str, Any],
    ) -> tuple[MechanicRuleV1, list[str]] | None:
        """Return the exact rule and operation IDs for an existing Typed state action."""

        matching_rules = []
        for rule in current_rules():
            if rule.event_type != event_type or not source_rule_overlaps(
                rule, slot=slot, mode_name=mode_name
            ):
                continue
            represents_action = any(
                (
                    action.kind == "state_apply"
                    and (
                        operation.operation in {"state_create", "state_replace", "state_refresh"}
                        and operation.state_id == action.reference_id
                        or operation.effect
                        and operation.effect.effect_type == "state_apply"
                        and operation.effect.state_id == action.reference_id
                    )
                )
                or (
                    action.kind == "state_consume"
                    and operation.effect
                    and operation.effect.effect_type == "state_consume"
                    and operation.effect.state_id == action.reference_id
                )
                or (
                    action.kind == "state_clear"
                    and operation.operation == "state_clear"
                    and operation.state_id == action.reference_id
                )
                for operation in rule.operations
            )
            if represents_action:
                if (
                    rule.rule_id.startswith("typed_rule_")
                    and all(
                        operation.operation_id.startswith("typed_action_op_")
                        for operation in rule.operations
                    )
                    and not source_rule_matches(
                        rule, slot=slot, mode_name=mode_name
                    )
                ):
                    # A main-action rule intentionally also applies inside a
                    # Mode; it does not replace that Mode's distinct typed action.
                    continue
                if rule.rule_id.startswith("typed_r_") and not source_rule_matches(
                    rule, slot=slot, mode_name=mode_name
                ):
                    # The Optional-R lowerer can emit both main and Mode
                    # actions for one state without one replacing the other.
                    continue
                matching_rules.append(rule)
        if not matching_rules:
            return None
        if len(matching_rules) != 1:
            raise CreativeIRValidationError(
                "TYPED_ACTION_PROGRAM_CONFLICT",
                [f"skills.{slot}.actions"],
            )

        rule = matching_rules[0]
        program_state = state_specs.get(action.reference_id or "")
        if program_state is None or any(
            program_state.get(key) != value for key, value in state_spec.items()
        ):
            raise CreativeIRValidationError(
                "TYPED_ACTION_STATE_BINDING_CONFLICT",
                [f"skills.{slot}.actions"],
            )
        if action.kind == "state_apply":
            matching_operations = [
                operation
                for operation in rule.operations
                if operation.effect
                and operation.effect.effect_type == "state_apply"
                and operation.effect.state_id == action.reference_id
                and operation.effect.target == ("owner" if action.target == "self" else "target")
            ]
            conditions_exact = source_rule_matches(
                rule, slot=slot, mode_name=mode_name
            )
        elif action.kind == "state_consume":
            matching_operations = [
                operation
                for operation in rule.operations
                if operation.effect
                and operation.effect.effect_type == "state_consume"
                and operation.effect.state_id == action.reference_id
                and operation.effect.target == ("owner" if action.target == "self" else "target")
            ]
            if action.state_operation == "consume_then_refresh":
                matching_operations.extend(
                    operation
                    for operation in rule.operations
                    if operation.effect
                    and operation.effect.effect_type == "state_apply"
                    and operation.effect.state_id == action.reference_id
                )
            conditions_exact = source_rule_matches(
                rule,
                slot=slot,
                mode_name=mode_name,
                allow_state_condition=action.reference_id,
                state_actor_scope=state_spec["owner_scope"],
            )
        else:
            matching_operations = [
                operation
                for operation in rule.operations
                if operation.operation == "state_clear"
                and operation.state_id == action.reference_id
            ]
            conditions_exact = source_rule_matches(
                rule, slot=slot, mode_name=mode_name
            )
        exact_operations = bool(matching_operations)
        if not exact_operations or not conditions_exact:
            raise CreativeIRValidationError(
                "TYPED_ACTION_PROGRAM_CONFLICT",
                [f"skills.{slot}.actions"],
                details={
                    "typed_action_kind": action.kind,
                    "typed_state_id": action.reference_id,
                    "rule_id": rule.rule_id,
                    "program_operations": [operation.operation for operation in rule.operations],
                    "condition_operators": [
                        binding.expression.operator for binding in rule.conditions
                    ],
                },
            )
        return rule, list(dict.fromkeys(operation.operation_id for operation in matching_operations))

    def add_parameter(parameter_id: str, value: Decimal, unit: str, path: str) -> bool:
        if parameter_id in data["parameters"]:
            if (
                Decimal(str(data["parameters"][parameter_id])) != value
                or data["parameter_units"].get(parameter_id) != unit
                or parameter_id in data["parameter_level_scaling"]
            ):
                raise CreativeIRValidationError("TYPED_ACTION_PARAMETER_CONFLICT", [path])
            return True
        if len(data["parameters"]) >= MAX_MECHANIC_PARAMETERS:
            return False
        data["parameters"][parameter_id] = value
        data["parameter_units"][parameter_id] = unit
        return True

    def state_spec_for(
        action: SkillActionIRV2,
        *,
        path: str,
    ) -> dict[str, Any] | None:
        if action.target == "self":
            owner_scope, state_type = "owner", "qualification"
        elif action.target in {"enemy", "selected_enemy", "all_enemies"}:
            owner_scope, state_type = "target", "target_mark"
        else:
            return None

        state = next(
            (item for item in mechanics.states if item.state_id == action.reference_id),
            None,
        )
        if state is None:
            return None
        existing = state_specs.get(state.state_id)
        if existing is None and len(state_specs) >= MAX_MECHANIC_STATES:
            return None

        identity_fields = {
            "state_id": state.state_id,
            "state_type": state_type,
            "lifecycle": state.lifecycle,
            "owner_scope": owner_scope,
        }
        if existing is not None:
            if any(existing.get(key) != value for key, value in identity_fields.items()):
                raise CreativeIRValidationError("TYPED_ACTION_STATE_BINDING_CONFLICT", [path])
            if state.lifecycle == "timed":
                parameter_id = existing.get("duration_parameter_id")
                value_key = f"mechanic_{parameter_id}" if parameter_id else None
                if not value_key or value_key not in values:
                    value_key = f"state_{state.state_id}_duration_seconds"
                if (
                    not parameter_id
                    or value_key not in values
                    or Decimal(str(data["parameters"].get(parameter_id))) != Decimal(str(values[value_key]))
                    or data["parameter_units"].get(parameter_id) != "seconds"
                ):
                    raise CreativeIRValidationError("TYPED_ACTION_STATE_BINDING_CONFLICT", [path])
            elif state.lifecycle == "event_bound":
                expires_on = OPTIONAL_R_EVENT_LOWERING.get(state.expires_on)
                if expires_on is None or existing.get("expires_on_event") != expires_on:
                    return None
            return existing

        spec = dict(identity_fields)
        if state.lifecycle == "timed":
            parameter_id = f"typed_state_duration_{state.state_id}"
            value_key = f"state_{state.state_id}_duration_seconds"
            if value_key not in values:
                raise CreativeIRValidationError("MECHANIC_NUMERIC_TARGET_MISSING", [path])
            if not add_parameter(parameter_id, values[value_key], "seconds", path):
                return None
            spec["duration_parameter_id"] = parameter_id
        elif state.lifecycle == "event_bound":
            expires_on = OPTIONAL_R_EVENT_LOWERING.get(state.expires_on)
            if expires_on is None:
                return None
            spec["expires_on_event"] = expires_on
        data["states"].append(spec)
        state_specs[state.state_id] = spec
        return spec

    def capability_gap(
        *,
        slot: str,
        group_id: str,
        action: SkillActionIRV2,
        path: str,
        reason: str,
    ) -> None:
        identity = action_identity(slot, group_id, action)
        gaps.append(MechanicCapabilityGapV1(
            gap_id=f"typed_gap_{slot}_{identity[2:]}",
            intent=f"技能 {slot} 的 Typed {action.kind} 动作需要 {action.machine_event or '明确触发事件'}。",
            missing_primitive="TYPED_ACTION_RUNTIME_MAPPING_MISSING",
            represented_part="Typed 动作、引用和来源标识仍保留在设计草稿中。",
            unrepresented_part=reason[:160],
            affects_numeric_simulation=True,
            requires_human_input=True,
            recommended_extension="保留创作设计；待现有 Runtime 能表达该语义后重新编译并验证。",
            field_path=path,
            evidence=[f"action_id={identity}; machine_event={action.machine_event or 'none'}"],
        ))

    def remember_typed_feature_candidate(
        *,
        feature_id: str,
        rule_id: str,
        operation_ids: list[str],
        slot: str,
        group_id: str,
        action: SkillActionIRV2,
        path: str,
    ) -> None:
        if not operation_ids:
            return
        typed_feature_candidates.append({
            "feature_id": feature_id,
            "rule_id": rule_id,
            "operation_ids": operation_ids,
            "slot": slot,
            "group_id": group_id,
            "action": action,
            "path": path,
        })

    def bind_recast_gain(resource_id: str, parameter_id: str, identity: str, path: str) -> None:
        """Share the exact first-hit parameter, including an existing authored rule."""
        matches = [
            (rule, operation)
            for rule in current_rules()
            if rule.event_type == "second_hit" and source_rule_overlaps(rule, slot="e", mode_name=None)
            for operation in rule.operations
            if operation.resource_id == resource_id
            and operation.operation in {"resource_delta", "resource_set", "resource_spend_receipt"}
        ]
        if matches:
            rule, operation = matches[0]
            if (len(matches) != 1 or not source_rule_matches(rule, slot="e", mode_name=None)
                    or operation.operation != "resource_delta" or operation.direction != "gain"
                    or operation.amount_parameter_id != parameter_id):
                raise CreativeIRValidationError("TYPED_RESOURCE_PROGRAM_CONFLICT", [path])
            return
        if len(data["rules"]) >= MAX_MECHANIC_RULES:
            raise CreativeIRValidationError("MECHANIC_RULE_LIMIT_EXCEEDED", [path])
        data["rules"].append({
            "rule_id": f"typed_recast_gain_{identity}",
            "event_type": "second_hit", "actor_scope": "owner",
            "conditions": [{"condition_id": "source_e", "expression": {
                "operator": "skill_slot", "actor_scope": "owner", "expected_skill_slot": "e",
            }}],
            "operations": [{
                "operation_id": f"recast_gain_{identity}", "operation": "resource_delta",
                "resource_id": resource_id, "amount_parameter_id": parameter_id, "direction": "gain",
            }],
            "dedupe_scope": "source_action",
        })

    r_gate = _dynamic_r_activation_state(mechanics)
    r_transaction: dict[str, Any] | None = None
    q_mark = _q_direct_hit_mark(mechanics)
    q_grant = _q_marked_target_grant(mechanics, q_mark)
    recast = mechanics.skills.get("e")
    if isinstance(recast, SkillMechanicIRV2) and recast.recast_window_ms is not None:
        data["recast_window_ms"] = recast.recast_window_ms
    gate_condition = {
        "condition_id": "r_target_qualified",
        "expression": {"operator": "state_exists", "state_id": r_gate, "actor_scope": "target"},
    }
    for slot in ALL_SKILL_SLOTS:
        skill = mechanics.skills.get(slot)
        if not isinstance(skill, SkillMechanicIRV2) or skill.status != "DEFINED":
            continue
        action_groups = [
            (None, None, "main", skill.actions),
            *(
                (mode_index, mode.name, stable_mechanic_group_id(mode), mode.actions)
                for mode_index, mode in enumerate(skill.modes)
            ),
        ]
        for mode_index, mode_name, group_id, actions in action_groups:
            for index, action in enumerate(actions):
                path = action_path(slot, mode_index, index)
                event_type = OPTIONAL_R_EVENT_LOWERING.get(action.machine_event)
                identity = action_identity(slot, group_id, action)
                action_key = f"{slot}:{identity}"
                if action.kind in _RESOURCE_KINDS | _STATE_KINDS or (
                    isinstance(action, DamageActionIRV2) and action.dynamic_scaling is not None
                ):
                    if action_key in seen_action_ids:
                        raise CreativeIRValidationError("TYPED_ACTION_ID_DUPLICATE", [path])
                    seen_action_ids.add(action_key)

                if action.kind in _RESOURCE_KINDS:
                    if event_type is None:
                        capability_gap(
                            slot=slot,
                            group_id=group_id,
                            action=action,
                            path=path,
                            reason="资源动作的触发事件没有对应的 Generic Runtime 事件。",
                        )
                        continue
                    resource_id = action.reference_id
                    value_key = _resource_value_key(slot, group_id, index, action)
                    receipt_spend = (
                        isinstance(action, ResourceSpendActionIRV2)
                        and action.receipt_ref is not None
                    )
                    fixed_amount = not (
                        isinstance(action, ResourceSpendActionIRV2)
                        and action.spend_policy == "ALL_AVAILABLE"
                    )
                    amount = values.get(value_key) if fixed_amount else None
                    if fixed_amount and amount is None:
                        raise CreativeIRValidationError("MECHANIC_NUMERIC_TARGET_MISSING", [path])
                    direction = "gain" if action.kind == "resource_gain" else "spend"
                    if receipt_spend:
                        resource_spec = next((item for item in data["resources"] if item.get("resource_id") == resource_id), None)
                        if resource_spec is None or resource_spec.get("quantity_kind") != "discrete_stack":
                            raise CreativeIRValidationError("SPEND_RECEIPT_REQUIRES_DISCRETE_STACK_RESOURCE", [path])
                    repeat_gain = (
                        slot == "e" and skill.recast_repeats_gain and action.kind == "resource_gain"
                        and action.target == "self" and event_type == "direct_hit"
                    )
                    overlaps: list[tuple[Any, Any]] = []
                    for existing_rule in current_rules():
                        if existing_rule.event_type != event_type:
                            continue
                        for operation in existing_rule.operations:
                            if operation.resource_id == resource_id and operation.operation in {
                                "resource_delta", "resource_set", "resource_spend_receipt"
                            }:
                                if source_rule_overlaps(
                                    existing_rule,
                                    slot=slot,
                                    mode_name=mode_name,
                                ):
                                    overlaps.append((existing_rule, operation))
                    exact_existing = len(overlaps) == 1 and (
                        source_rule_matches(
                            overlaps[0][0],
                            slot=slot,
                            mode_name=mode_name,
                        )
                        and
                        (
                            (
                                not overlaps[0][1].operation_id.startswith("typed_action_op_")
                                or overlaps[0][1].operation_id
                                == f"typed_action_op_{slot}_{identity[2:]}_{action.kind}"
                            )
                            and (
                                (
                                    not receipt_spend
                                    and overlaps[0][1].operation == "resource_delta"
                                    and overlaps[0][1].direction == direction
                                    and overlaps[0][1].amount_parameter_id is not None
                                    and Decimal(str(data["parameters"].get(overlaps[0][1].amount_parameter_id))) == amount
                                    and data["parameter_units"].get(overlaps[0][1].amount_parameter_id) == "resource_units"
                                    and overlaps[0][1].amount_parameter_id not in data["parameter_level_scaling"]
                                )
                                or (
                                    receipt_spend
                                    and overlaps[0][1].operation == "resource_spend_receipt"
                                    and overlaps[0][1].receipt_ref == action.receipt_ref
                                    and overlaps[0][1].spend_policy == action.spend_policy
                                    and overlaps[0][1].minimum_spent_parameter_id == action.minimum_spent_parameter_id
                                    and (
                                        not fixed_amount
                                        or overlaps[0][1].amount_parameter_id is not None
                                        and Decimal(str(data["parameters"].get(overlaps[0][1].amount_parameter_id))) == amount
                                    )
                                )
                            )
                        )
                    )
                    if overlaps:
                        if exact_existing:
                            existing_rule, existing_operation = overlaps[0]
                            if repeat_gain:
                                bind_recast_gain(resource_id, existing_operation.amount_parameter_id, identity, path)
                            remember_typed_feature_candidate(
                                feature_id="resource_tracking",
                                rule_id=existing_rule.rule_id,
                                operation_ids=[existing_operation.operation_id],
                                slot=slot,
                                group_id=group_id,
                                action=action,
                                path=path,
                            )
                            generated_action_ids.add(action_key)
                            continue
                        if all(
                            rule.rule_id.startswith("typed_rule_")
                            and operation.operation_id.startswith("typed_action_op_")
                            for rule, operation in overlaps
                        ):
                            # Main and Mode resource actions can both apply to a
                            # Mode event; each keeps its own source-bound rule.
                            pass
                        else:
                            raise CreativeIRValidationError("TYPED_RESOURCE_PROGRAM_CONFLICT", [path])
                    if len(data["rules"]) >= MAX_MECHANIC_RULES:
                        capability_gap(
                            slot=slot,
                            group_id=group_id,
                            action=action,
                            path=path,
                            reason="Generic Runtime 的规则容量已满，无法加入该资源结算。",
                        )
                        continue
                    parameter_id = None
                    if fixed_amount:
                        parameter_id = f"typed_action_amount_{slot}_{identity[2:]}"
                        if not add_parameter(parameter_id, Decimal(str(amount)), "resource_units", path):
                            raise CreativeIRValidationError("MECHANIC_PARAMETER_LIMIT_EXCEEDED", [path])
                        bind_numeric_target(
                            value_key,
                            "resource_units",
                            binding_kind="parameter",
                            parameter_id=parameter_id,
                            path=path,
                        )
                    condition_payload = [{
                        "condition_id": "typed_source_slot",
                        "expression": {
                            "operator": "skill_slot",
                            "actor_scope": "owner",
                            "expected_skill_slot": slot,
                        },
                    }]
                    if mode_name is not None:
                        condition_payload.append({
                            "condition_id": "typed_source_mode",
                            "expression": {
                                "operator": "skill_mode",
                                "actor_scope": "owner",
                                "expected_mode_id": mode_name,
                            },
                        })
                    if slot == "r" and r_gate and receipt_spend:
                        condition_payload.append(gate_condition)
                    rule_id = f"typed_rule_{slot}_{identity[2:]}"
                    operation_id = f"typed_action_op_{slot}_{identity[2:]}_{action.kind}"
                    operation_payload = (
                        {
                            "operation_id": operation_id,
                            "operation": "resource_spend_receipt",
                            "resource_id": resource_id,
                            "receipt_ref": action.receipt_ref,
                            "spend_policy": action.spend_policy,
                            **({"amount_parameter_id": parameter_id} if parameter_id else {}),
                            **({"minimum_spent_parameter_id": action.minimum_spent_parameter_id}
                               if action.minimum_spent_parameter_id else {}),
                        }
                        if receipt_spend else {
                            "operation_id": operation_id,
                            "operation": "resource_delta",
                            "resource_id": resource_id,
                            "amount_parameter_id": parameter_id,
                            "direction": direction,
                        }
                    )
                    data["rules"].append({
                        "rule_id": rule_id,
                        "event_type": event_type,
                        "actor_scope": "owner",
                        "conditions": condition_payload,
                        "operations": [operation_payload],
                        # Receipt idempotency is keyed by skill_execution_id,
                        # which is independent of the stable action definition ID.
                        "dedupe_scope": "event" if receipt_spend else "source_action",
                        "priority": 100 - index,
                    })
                    if slot == "r" and r_gate and receipt_spend and len(skill.actions) == 3:
                        # Keep the optional clear in the payment transaction.
                        # Generic rules roll back together only within a rule.
                        r_transaction = data["rules"][-1]
                    if repeat_gain:
                        bind_recast_gain(resource_id, parameter_id, identity, path)
                    remember_typed_feature_candidate(
                        feature_id="resource_tracking",
                        rule_id=rule_id,
                        operation_ids=[operation_id],
                        slot=slot,
                        group_id=group_id,
                        action=action,
                        path=path,
                    )
                    generated_action_ids.add(action_key)
                    continue

                marked_hit = (
                    slot == "q" and q_mark is not None and isinstance(action, DamageActionIRV2)
                    and action.condition_state_id == q_mark
                )
                if isinstance(action, DamageActionIRV2) and (event_type == "second_hit" or marked_hit):
                    # Conditional hits read their own numeric target and curve.
                    # An AoE Q can report several targets for one source action.
                    binding = "marked_hit" if marked_hit else "recast"
                    value_key = _action_value_key(slot, group_id, index, action.kind, action)
                    parameter = f"typed_{binding}_damage_{identity}"
                    if len(data["rules"]) >= MAX_MECHANIC_RULES:
                        raise CreativeIRValidationError("MECHANIC_RULE_LIMIT_EXCEEDED", [path])
                    if not add_parameter(parameter, values[value_key], action.unit, path):
                        raise CreativeIRValidationError("MECHANIC_PARAMETER_LIMIT_EXCEEDED", [path])
                    factors = growth_factors_by_target.get(value_key)
                    if factors is not None:
                        data["parameter_level_scaling"][parameter] = _expand_curve(values[value_key], factors)
                        data["parameter_skill_slots"][parameter] = slot
                    bind_numeric_target(value_key, action.unit, binding_kind="parameter", parameter_id=parameter, path=path)
                    conditions = [{"condition_id": f"source_{slot}", "expression": {
                        "operator": "skill_slot", "actor_scope": "owner", "expected_skill_slot": slot,
                    }}]
                    if marked_hit:
                        conditions.append({"condition_id": "target_mark", "expression": {
                            "operator": "state_exists", "state_id": q_mark, "actor_scope": "target",
                        }})
                    data["rules"].append({
                        "rule_id": f"typed_{binding}_{identity}",
                        "event_type": event_type, "actor_scope": "owner",
                        "conditions": conditions,
                        "operations": [{
                            "operation_id": f"emit_{binding}_{identity}", "operation": "emit_effect",
                            "effect": {"effect_id": identity, "effect_type": "damage", "target": "target",
                                       "amount_parameter_id": parameter, "unit": action.unit,
                                       "once_per_source_action": not marked_hit},
                        }],
                        "dedupe_scope": "source_action_target" if marked_hit else "source_action",
                        "priority": 100 - index,
                    })
                    generated_action_ids.add(action_key)
                    continue
                if isinstance(action, DamageActionIRV2) and action.dynamic_scaling is not None:
                    if event_type is None:
                        raise CreativeIRValidationError("DYNAMIC_DAMAGE_EVENT_UNSUPPORTED", [path])
                    if data.get("dynamic_resource_scaling_version") != "dynamic_resource_scaling_v1":
                        raise CreativeIRValidationError("DYNAMIC_RESOURCE_SCALING_OPT_IN_REQUIRED", [path])
                    if r_transaction is None and len(data["rules"]) >= MAX_MECHANIC_RULES:
                        raise CreativeIRValidationError("MECHANIC_RULE_LIMIT_EXCEEDED", [path])
                    receipt_operation = next((
                        operation
                        for rule in current_rules()
                        for operation in rule.operations
                        if operation.operation == "resource_spend_receipt"
                        and operation.receipt_ref == action.dynamic_scaling.receipt_ref
                    ), None)
                    if receipt_operation is None:
                        raise CreativeIRValidationError("SPEND_RECEIPT_UNKNOWN", [path])
                    if receipt_operation.resource_id not in {item.get("resource_id") for item in data["resources"]}:
                        raise CreativeIRValidationError("RESOURCE_REFERENCE_UNKNOWN", [path])
                    coefficient_id = action.dynamic_scaling.coefficient_parameter_id
                    if data["parameter_units"].get(coefficient_id) != "percent_atk_per_resource":
                        raise CreativeIRValidationError("DYNAMIC_DAMAGE_COEFFICIENT_UNIT_INVALID", [path])

                    identity = action_identity(slot, group_id, action)
                    base_target_id = None
                    base_parameter_id = None
                    if action.dynamic_scaling.include_base:
                        base_target_id = _action_value_key(slot, group_id, index, action.kind, action)
                        if base_target_id not in values:
                            raise CreativeIRValidationError("NUMERIC_TARGET_BINDING_UNKNOWN", [path])
                        base_parameter_id = f"typed_damage_base_{slot}_{identity[2:]}"
                        if not add_parameter(
                            base_parameter_id,
                            Decimal(str(values[base_target_id])),
                            "percent_atk",
                            path,
                        ):
                            raise CreativeIRValidationError("MECHANIC_PARAMETER_LIMIT_EXCEEDED", [path])
                        base_curve = growth_factors_by_target.get(base_target_id)
                        if base_curve is not None:
                            data["parameter_level_scaling"][base_parameter_id] = [
                                Decimal(str(value))
                                for value in _expand_curve(Decimal(str(values[base_target_id])), base_curve)
                            ]
                            data["parameter_skill_slots"][base_parameter_id] = slot
                        bind_numeric_target(
                            base_target_id,
                            "percent_atk",
                            binding_kind="parameter",
                            parameter_id=base_parameter_id,
                            path=path,
                        )

                    damage_binding = MechanicDynamicDamageV1(
                        effect_id=f"dynamic_{slot}_{identity[2:]}"[:64],
                        damage_action_id=identity,
                        receipt_ref=action.dynamic_scaling.receipt_ref,
                        resource_id=receipt_operation.resource_id,
                        skill_slot=slot,
                        skill_mode_id=mode_name,
                        target={
                            "self": "owner",
                            "enemy": "target",
                            "selected_enemy": "target",
                            "all_enemies": "all_enemies",
                            "ally": "target",
                            "next_ally": "next_actor",
                            "team": "team",
                            "partner": "next_actor",
                        }[action.target],
                        base_parameter_id=base_parameter_id,
                        base_target_id=base_target_id,
                        coefficient_parameter_id=coefficient_id,
                    )
                    dynamic_operation = {
                        "operation_id": f"typed_dynamic_op_{slot}_{identity[2:]}"[:64],
                        "operation": "emit_dynamic_damage",
                        "dynamic_damage": damage_binding.model_dump(mode="python"),
                    }
                    if slot == "r" and r_transaction is not None:
                        r_transaction["operations"].append(dynamic_operation)
                        generated_action_ids.add(action_key)
                        continue
                    condition_payload = [{
                        "condition_id": "typed_source_slot",
                        "expression": {
                            "operator": "skill_slot",
                            "actor_scope": "owner",
                            "expected_skill_slot": slot,
                        },
                    }]
                    if mode_name is not None:
                        condition_payload.append({
                            "condition_id": "typed_source_mode",
                            "expression": {
                                "operator": "skill_mode",
                                "actor_scope": "owner",
                                "expected_mode_id": mode_name,
                            },
                        })
                    if slot == "r" and r_gate:
                        condition_payload.append(gate_condition)
                    rule_id = f"typed_dynamic_damage_{slot}_{identity[2:]}"[:64]
                    data["rules"].append({
                        "rule_id": rule_id,
                        "event_type": event_type,
                        "actor_scope": "owner",
                        "conditions": condition_payload,
                        "operations": [dynamic_operation],
                        "dedupe_scope": "event",
                        "priority": 100 - index,
                    })
                    generated_action_ids.add(f"{slot}:{identity}")
                    continue

                if action.kind not in _STATE_KINDS:
                    continue

                if slot == "r" and r_transaction is not None and action.kind == "state_clear":
                    operation_id = f"typed_action_op_{slot}_{identity[2:]}_state_clear"
                    r_transaction["operations"].append({
                        "operation_id": operation_id, "operation": "state_clear", "state_id": r_gate,
                    })
                    remember_typed_feature_candidate(
                        feature_id="state_lifecycle", rule_id=r_transaction["rule_id"],
                        operation_ids=[operation_id], slot=slot, group_id=group_id, action=action, path=path,
                    )
                    generated_action_ids.add(action_key)
                    continue

                # Optional R's established lowerer may already have emitted the
                # exact producer required by a cross-skill R state dependency.
                source_group = "main" if mode_index is None else f"mode_{mode_index}"
                if action.kind == "state_apply" and any(
                    rule.rule_id == f"typed_r_closure_{slot}_{source_group}_{index}"
                    for rule in current_rules()
                ):
                    generated_action_ids.add(action_key)
                    continue

                supported_state_operations = {
                    "state_apply": {"create", "create_after_direct_hit", "create_after_legal_hit"},
                    "state_consume": {"consume_on_direct_hit", "consume_then_refresh"},
                    "state_clear": {"clear"},
                }
                if (
                    event_type is None
                    or (action is not q_grant and action.state_operation not in supported_state_operations[action.kind])
                ):
                    reason = (
                        "无法唯一确定 Q 激活时需要检查的敌方标记或自身状态，已保留原动作。"
                        if action.kind == "state_apply" and action.state_operation == "create_if_marked_target_exists"
                        else "该状态动作的触发事件或操作尚无对应的 Generic Runtime 转换。"
                    )
                    capability_gap(slot=slot, group_id=group_id, action=action, path=path, reason=reason)
                    continue
                if len(data["rules"]) >= MAX_MECHANIC_RULES:
                    capability_gap(
                        slot=slot,
                        group_id=group_id,
                        action=action,
                        path=path,
                        reason="Generic Runtime 的规则容量已满，无法加入该状态转换。",
                    )
                    continue
                spec = state_spec_for(action, path=path)
                if spec is None:
                    state = next((item for item in mechanics.states if item.state_id == action.reference_id), None)
                    reason = (
                        f"状态生命周期依赖的终止事件 {state.expires_on} 尚未被 Generic Runtime 表达。"
                        if state is not None and state.lifecycle == "event_bound"
                        and OPTIONAL_R_EVENT_LOWERING.get(state.expires_on) is None
                        else "该状态目标或生命周期无法由当前 Generic Runtime 表达。"
                    )
                    capability_gap(slot=slot, group_id=group_id, action=action, path=path, reason=reason)
                    continue
                existing_state_mapping = existing_state_action(
                    action=action,
                    slot=slot,
                    mode_name=mode_name,
                    event_type=event_type,
                    state_spec=spec,
                )
                if existing_state_mapping is not None:
                    existing_rule, operation_ids = existing_state_mapping
                    remember_typed_feature_candidate(
                        feature_id="state_lifecycle",
                        rule_id=existing_rule.rule_id,
                        operation_ids=operation_ids,
                        slot=slot,
                        group_id=group_id,
                        action=action,
                        path=path,
                    )
                    generated_action_ids.add(action_key)
                    continue
                if slot == "r":
                    capability_gap(
                        slot=slot,
                        group_id=group_id,
                        action=action,
                        path=path,
                        reason="该 R 状态动作不在现有 Optional-R Generic Runtime 转换范围内。",
                    )
                    continue
                if event_type == "target_invalidated":
                    if action.kind != "state_clear" or spec["owner_scope"] != "target":
                        capability_gap(
                            slot=slot,
                            group_id=group_id,
                            action=action,
                            path=path,
                            reason="当前失效事件只能确定性清理绑定到该目标的状态。",
                        )
                        continue
                    actor_scope = "any"
                    conditions = []
                else:
                    actor_scope = "owner"
                    conditions = [{
                        "condition_id": "typed_source_slot",
                        "expression": {
                            "operator": "skill_slot",
                            "actor_scope": "owner",
                            "expected_skill_slot": slot,
                        },
                    }]
                    if mode_name is not None:
                        conditions.append({
                            "condition_id": "typed_source_mode",
                            "expression": {
                                "operator": "skill_mode",
                                "actor_scope": "owner",
                                "expected_mode_id": mode_name,
                            },
                        })
                if action is q_grant:
                    conditions.append({
                        "condition_id": "any_marked_target",
                        "expression": {"operator": "state_exists", "state_id": q_mark, "actor_scope": "any"},
                    })
                if action.kind == "state_consume":
                    conditions.append({
                        "condition_id": "typed_state_available",
                        "expression": {
                            "operator": "state_exists",
                            "state_id": action.reference_id,
                            "actor_scope": spec["owner_scope"],
                        },
                    })

                effect_target = (
                    "owner" if action.target == "self"
                    else "target"
                )
                operation_id = f"typed_action_op_{slot}_{identity[2:]}_{action.kind}"
                operations: list[dict[str, Any]]
                if action.kind == "state_clear":
                    operations = [{
                        "operation_id": operation_id,
                        "operation": "state_clear",
                        "state_id": action.reference_id,
                    }]
                else:
                    operations = [{
                        "operation_id": operation_id,
                        "operation": "emit_effect",
                        "effect": {
                            "effect_id": f"typed_action_effect_{slot}_{identity[2:]}_{action.kind}",
                            "effect_type": action.kind,
                            "target": effect_target,
                            "state_id": action.reference_id,
                            "once_per_source_action": action.target != "all_enemies",
                        },
                    }]
                    if action.kind == "state_consume" and action.state_operation == "consume_then_refresh":
                        operations.append({
                            "operation_id": f"typed_action_refresh_{slot}_{identity[2:]}",
                            "operation": "emit_effect",
                            "effect": {
                                "effect_id": f"typed_action_effect_{slot}_{identity[2:]}_refresh",
                                "effect_type": "state_apply",
                                "target": effect_target,
                                "state_id": action.reference_id,
                                "once_per_source_action": action.target != "all_enemies",
                            },
                        })
                rule_id = f"typed_rule_{slot}_{identity[2:]}"
                if any(rule.rule_id == rule_id for rule in current_rules()):
                    raise CreativeIRValidationError("TYPED_ACTION_ID_DUPLICATE", [path])
                data["rules"].append({
                    "rule_id": rule_id,
                    "event_type": event_type,
                    "actor_scope": actor_scope,
                    "conditions": conditions,
                    "operations": operations,
                    "dedupe_scope": (
                        "source_action_target"
                        if action.kind in _STATE_KINDS and action.target == "all_enemies"
                        else "source_action"
                    ),
                    "priority": 100 - index,
                })
                remember_typed_feature_candidate(
                    feature_id="state_lifecycle",
                    rule_id=rule_id,
                    operation_ids=[item["operation_id"] for item in operations],
                    slot=slot,
                    group_id=group_id,
                    action=action,
                    path=path,
                )
                generated_action_ids.add(action_key)

    for candidate in typed_feature_candidates:
        feature_id = candidate["feature_id"]
        if feature_id not in requested_features:
            continue

        rule_id = candidate["rule_id"]
        operation_ids = candidate["operation_ids"]
        slot = candidate["slot"]
        group_id = candidate["group_id"]
        action = candidate["action"]
        path = candidate["path"]

        conflicting_claim = any(
            isinstance(binding, Mapping)
            and binding.get("rule_id") == rule_id
            and binding.get("feature_id") != feature_id
            and set(binding.get("operation_ids", [])).intersection(operation_ids)
            for binding in data["feature_bindings"]
        )
        if conflicting_claim:
            capability_gap(
                slot=slot,
                group_id=group_id,
                action=action,
                path=path,
                reason="该规则操作已由其他 Feature 声明；需要各 Feature 提供独立的验收期望。",
            )
            continue

        existing_index = next(
            (
                index
                for index, binding in enumerate(data["feature_bindings"])
                if isinstance(binding, Mapping)
                and binding.get("feature_id") == feature_id
                and binding.get("rule_id") == rule_id
            ),
            None,
        )
        if existing_index is not None:
            binding = data["feature_bindings"][existing_index]
            merged_operation_ids = list(dict.fromkeys([
                *binding.get("operation_ids", []),
                *operation_ids,
            ]))
            if len(merged_operation_ids) > 8:
                capability_gap(
                    slot=slot,
                    group_id=group_id,
                    action=action,
                    path=path,
                    reason="该 Feature 与同一规则关联的可追踪操作超过现有绑定容量。",
                )
                continue
            data["feature_bindings"][existing_index] = {
                **binding,
                "operation_ids": merged_operation_ids,
            }
            continue

        if len(data["feature_bindings"]) >= MAX_MECHANIC_FEATURE_BINDINGS:
            capability_gap(
                slot=slot,
                group_id=group_id,
                action=action,
                path=path,
                reason="Generic Runtime 的 Feature 绑定容量已满，无法登记该 Typed 动作。",
            )
            continue
        binding = MechanicFeatureBindingV1(
            feature_id=feature_id,
            rule_id=rule_id,
            operation_ids=operation_ids,
        )
        data["feature_bindings"].append(binding.model_dump(mode="python"))

    # Keep historical typed proposals intact and attach generated rules only
    # when their typed sources are not already represented by an explicit rule.
    if program is None and not generated_action_ids:
        return None, gaps
    for constellation in numeric_constellations:
        for modifier in getattr(constellation, "numeric_target_modifiers", []):
            operand_binding = target_bindings.get(modifier.operand_target_id)
            if operand_binding is None or operand_binding.get("binding_kind") != "parameter":
                raise CreativeIRValidationError(
                    "CONSTELLATION_NUMERIC_OPERAND_INVALID",
                    [f"constellations.{constellation.id}.numeric_target_modifiers.{modifier.modifier_id}.operand_target_id"],
                )
            if modifier.target_id not in target_bindings:
                raise CreativeIRValidationError(
                    "CONSTELLATION_NUMERIC_TARGET_INVALID",
                    [f"constellations.{constellation.id}.numeric_target_modifiers.{modifier.modifier_id}.target_id"],
                )
            data["constellation_numeric_modifiers"].append({
                "modifier_id": modifier.modifier_id,
                "constellation_id": constellation.id,
                "target_id": modifier.target_id,
                "operand_parameter_id": operand_binding["parameter_id"],
                "operation": modifier.operation,
            })
    if data["rules"]:
        compiled = MechanicProgramV1.model_validate(data)
    elif program is not None:
        compiled = MechanicProgramV1.model_validate(data)
    else:
        compiled = None

    if compiled is not None and gaps:
        program_payload = compiled.model_dump(mode="python")
        current_gap_ids = {item["gap_id"] for item in program_payload["capability_gaps"]}
        for gap in gaps:
            if len(program_payload["capability_gaps"]) >= 16:
                break
            if gap.gap_id not in current_gap_ids:
                program_payload["capability_gaps"].append(gap.model_dump(mode="python"))
                current_gap_ids.add(gap.gap_id)
        compiled = MechanicProgramV1.model_validate(program_payload)

    return compiled, gaps


def _compile_generic_mechanic_program(
    proposal: MechanicProgramProposalV1,
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    numeric: CombatSkillKitNumericIRV1 | CombatSkillKitNumericIRV2,
    values: dict[str, Decimal],
    growth_factors_by_target: dict[str, list[Decimal]],
    *,
    character_id: str,
) -> MechanicProgramV1:
    """Resolve Stage B's rule program against Stage A resources and Stage C values."""

    parameters: dict[str, Decimal] = {}
    parameter_units: dict[str, str] = {}
    parameter_level_scaling: dict[str, list[Decimal]] = {}
    parameter_skill_slots: dict[str, str] = {}
    numeric_target_bindings: list[MechanicNumericTargetBindingV1] = []
    for item in proposal.parameters:
        target_id = f"mechanic_{item.parameter_id}"
        if target_id not in values:
            raise CreativeIRValidationError(
                "MECHANIC_NUMERIC_TARGET_MISSING",
                [f"mechanic_program.parameters.{item.parameter_id}"],
            )
        base_value = values[target_id]
        parameters[item.parameter_id] = base_value
        parameter_units[item.parameter_id] = item.unit
        numeric_target_bindings.append(MechanicNumericTargetBindingV1(
            target_id=target_id,
            unit=item.unit,
            binding_kind="parameter",
            parameter_id=item.parameter_id,
        ))
        if item.growth_scaled:
            factors = growth_factors_by_target.get(target_id)
            if factors is None:
                raise CreativeIRValidationError(
                    "MECHANIC_GROWTH_CURVE_MISSING",
                    [f"mechanic_program.parameters.{item.parameter_id}"],
                )
            parameter_level_scaling[item.parameter_id] = [
                Decimal(str(value)) for value in _expand_curve(base_value, factors)
            ]
            parameter_skill_slots[item.parameter_id] = item.skill_slot or "e"

    resource_values = []
    for resource in concept.resources:
        cap = values.get(f"resource_{resource.resource_id}_cap") if resource.accumulates else None
        resource_values.append(MechanicResourceV1(
            resource_id=resource.resource_id,
            cap=float(cap) if cap is not None else None,
            accumulates=resource.accumulates,
            quantity_kind=resource.quantity_kind,
        ))
        if resource.accumulates:
            numeric_target_bindings.append(MechanicNumericTargetBindingV1(
                target_id=f"resource_{resource.resource_id}_cap",
                unit="resource_units",
                binding_kind="resource_cap",
                resource_id=resource.resource_id,
            ))

    constellation_modifiers: list[MechanicRuleModifierV1] = []
    if isinstance(numeric, CombatSkillKitNumericIRV2):
        for constellation in numeric.constellations:
            constellation_modifiers.extend(constellation.mechanic_modifiers)

    return MechanicProgramV1(
        owner_actor_id=character_id,
        dynamic_resource_scaling_version=proposal.dynamic_resource_scaling_version,
        states=proposal.states,
        parameters=parameters,
        parameter_units=parameter_units,
        parameter_level_scaling=parameter_level_scaling,
        parameter_skill_slots=parameter_skill_slots,
        resources=resource_values,
        numeric_target_bindings=numeric_target_bindings,
        rules=proposal.rules,
        constellation_modifiers=constellation_modifiers,
        capability_gaps=proposal.capability_gaps,
        represented_feature_ids=proposal.represented_feature_ids,
        feature_bindings=proposal.feature_bindings,
    )


def _compiled_multiplier_keys(skills: dict[str, Any]) -> dict[str, str]:
    """Map stable Stage C target IDs to the formal SkillKit damage curve key."""

    result: dict[str, str] = {}
    for skill in skills.values():
        for effect in skill.get("effects", []):
            details = effect.get("details") if isinstance(effect, dict) else None
            if isinstance(details, dict):
                target_id = details.get("numeric_value_key")
                multiplier_key = details.get("multiplier_key")
                if isinstance(target_id, str) and isinstance(multiplier_key, str):
                    result[target_id] = multiplier_key
        for mode in skill.get("modes", {}).values():
            for effect in mode.get("effects", []):
                details = effect.get("details") if isinstance(effect, dict) else None
                if isinstance(details, dict):
                    target_id = details.get("numeric_value_key")
                    multiplier_key = details.get("multiplier_key")
                    if isinstance(target_id, str) and isinstance(multiplier_key, str):
                        result[target_id] = multiplier_key
    return result


def _compile_constellation_combat_modifiers(
    constellation: ConstellationIRV2,
    multiplier_keys_by_target: dict[str, str],
) -> dict[str, Any]:
    combat_modifiers: dict[str, Any] = {}
    if constellation.q_mode_overrides:
        combat_modifiers["q"] = {
            "modes": {
                override.mode_name: {
                    field_name: float(value)
                    for field_name in _AXIS_MODE_MODIFIER_FIELDS
                    if (value := getattr(override, field_name)) is not None
                }
                for override in constellation.q_mode_overrides
            }
        }
    if constellation.target_reassignment_on_invalidation:
        combat_modifiers["axis"] = {
            "target_reassignment_on_target_invalidated": True,
        }
    if constellation.axis_followup is not None:
        multiplier_key = multiplier_keys_by_target.get(
            constellation.axis_followup.source_target_id
        )
        if multiplier_key is None:
            raise CreativeIRValidationError(
                "CONSTELLATION_FOLLOWUP_TARGET_INVALID",
                [f"constellations.{constellation.id}.axis_followup.source_target_id"],
            )
        axis_modifiers = combat_modifiers.setdefault("axis", {})
        axis_modifiers["followup_damage"] = {
            "source_multiplier_key": multiplier_key,
            "ratio": float(constellation.axis_followup.ratio),
            "condition": constellation.axis_followup.condition,
            "maximum_triggers_per_axis": 1,
        }
    return combat_modifiers


def _normalized_identity_value(field_name: str, value: str) -> str:
    """Map the one historical axis-duty label into the canonical support role."""

    if field_name == "team_role" and value == "axis_support":
        return "support"
    return value


def _compile_skill(
    slot: str,
    skill: SkillMechanicIR | SkillMechanicIRV2,
    values: dict[str, Decimal],
    growth_factors_by_target: dict[str, list[Decimal]],
    states_by_id: dict[str, StateMechanicIR],
    state_duration_target_keys: Mapping[str, str],
) -> dict[str, Any]:
    if skill.status == "NO_SKILL":
        return CombatSkillV2(status="NO_SKILL").model_dump(mode="json")

    level_scaling: dict[str, list[float]] = {}
    main = _compile_action_group(
        slot,
        "main",
        skill.actions,
        values,
        growth_factors_by_target,
        states_by_id,
        state_duration_target_keys,
    )
    modes: dict[str, dict[str, Any]] = {}
    for mode_index, mode in enumerate(skill.modes):
        mode_group_id = stable_mechanic_group_id(mode) if isinstance(skill, SkillMechanicIRV2) else f"mode_{mode_index}"
        mode_numeric_prefix = f"mode_{slot}_{stable_mechanic_mode_id(mode)}" if isinstance(skill, SkillMechanicIRV2) else f"mode_{slot}_{mode_index}"
        compiled = _compile_action_group(
            slot,
            mode_group_id,
            mode.actions,
            values,
            growth_factors_by_target,
            states_by_id,
            state_duration_target_keys,
        )
        level_scaling.update(compiled.pop("level_scaling"))
        compiled["name"] = mode.name
        compiled["description"] = mode.condition
        compiled["conditions"] = [{"condition": mode.condition}]
        mode_details = {
            field: float(values[f"{mode_numeric_prefix}_{field}"])
            for field in mode.numeric_fields
        }
        for action_index, action in enumerate(mode.actions):
            if action.kind != "damage":
                continue
            machine_event = _machine_event(action)
            if machine_event == "axis_first_beat_bonus":
                mode_details["first_beat_damage_bonus_key"] = _damage_curve_key(
                    slot, mode_group_id, action_index, action
                )
            elif machine_event == "axis_second_beat_bonus":
                mode_details["second_beat_damage_bonus_key"] = _damage_curve_key(
                    slot, mode_group_id, action_index, action
                )
        compiled["source_details"] = mode_details
        modes[mode.name] = compiled
    level_scaling.update(main.pop("level_scaling"))

    numeric_fields = {
        field: values[f"skill_{slot}_{field}"]
        for field in skill.numeric_fields
    }
    payload = {
        "status": "DEFINED",
        "name": skill.name,
        "description": skill.description,
        "input_type": skill.input_type,
        "conditions": [{"trigger": skill.trigger}],
        "effects": main["effects"],
        "resource_rules": main["resource_rules"],
        "state_transitions": main["state_transitions"],
        "cooldown_seconds": float(numeric_fields["cooldown_seconds"])
        if "cooldown_seconds" in numeric_fields else None,
        "charges": int(numeric_fields["charges"])
        if "charges" in numeric_fields else None,
        "base_level": 1,
        "modes": modes,
        "level_scaling": level_scaling,
        "source_details": {
            "role_in_loop": skill.role_in_loop,
            **(
                {"activation_cost_mode": skill.activation_cost_mode}
                if isinstance(skill, SkillMechanicIRV2)
                else {}
            ),
            "mechanism_execution_status": _skill_mechanism_execution_status(skill),
            **({"reactive_rule_ids": list(skill.reactive_rule_ids)}
               if isinstance(skill, SkillMechanicIRV2) and skill.reactive_rule_ids else {}),
            **({"recast_window_ms": skill.recast_window_ms, "recast_repeats_gain": skill.recast_repeats_gain}
               if isinstance(skill, SkillMechanicIRV2) and skill.recast_window_ms is not None else {}),
            **({"action_time_seconds": float(numeric_fields["action_time_seconds"])}
               if "action_time_seconds" in numeric_fields else {}),
        },
    }
    return payload


def _compile_action_group(
    slot: str,
    group_key: str,
    actions: list[SkillActionIR | SkillActionIRV2],
    values: dict[str, Decimal],
    growth_factors_by_target: dict[str, list[Decimal]],
    states_by_id: dict[str, StateMechanicIR],
    state_duration_target_keys: Mapping[str, str],
) -> dict[str, Any]:
    effects: list[dict[str, Any]] = []
    resource_rules: list[dict[str, Any]] = []
    state_transitions: list[dict[str, Any]] = []
    level_scaling: dict[str, list[float]] = {}
    for action_index, action in enumerate(actions):
        source = EventSourceIdentityV2(
            actor_id=None,
            owner_actor_id=None,
            target_id=action.target,
            source_action_id=None,
            source_skill_id=slot,
            cause_damage_id=None,
        ).model_dump(mode="json")
        trigger_text = _action_trigger_text(action)
        machine_event = _machine_event(action)
        execution_status = "EXECUTABLE" if machine_event is not None else "DESIGN_INTENT_ONLY"
        detail = {
            **({"detail": action.detail} if action.detail else {}),
            "trigger_text": trigger_text,
            "execution_status": execution_status,
        }
        if action.kind in _MAGNITUDE_KINDS:
            has_numeric_base = not (
                isinstance(action, DamageActionIRV2)
                and action.dynamic_scaling is not None
                and not action.dynamic_scaling.include_base
            )
            value_key = _action_value_key(slot, group_key, action_index, action.kind, action) if has_numeric_base else None
            multiplier_key = _damage_curve_key(slot, group_key, action_index, action)
            amount = float(values[value_key]) if value_key is not None else None
            effects.append(CombatEffectV2(
                effect_id=f"{slot}_{group_key}_{action_index}_{action.kind}",
                event=machine_event or "proposal_only",
                operation={"damage": "deal_damage"}.get(action.kind, action.kind),
                target=action.target,
                amount=None if action.kind == "damage" else amount,
                unit="percent_atk" if action.kind == "damage" else action.unit,
                source=EventSourceIdentityV2(**source),
                once_per_action=action.kind == "damage",
                details={
                    **detail,
                    "multiplier_key": multiplier_key if action.kind == "damage" and value_key is not None else None,
                    "numeric_value_key": value_key,
                    **(
                        {"state_id": action.condition_state_id}
                        if isinstance(action, DamageActionIRV2) and action.condition_state_id
                        else {}
                    ),
                },
            ).model_dump(mode="json"))
            if action.kind == "damage" and value_key is not None:
                level_scaling[multiplier_key] = _expand_curve(
                    values[value_key], growth_factors_by_target[value_key]
                )
            continue
        if action.kind in _RESOURCE_KINDS:
            if (
                isinstance(action, ResourceSpendActionIRV2)
                and action.spend_policy == "ALL_AVAILABLE"
                and action.receipt_ref is not None
            ):
                # Generic Mechanic Program owns the committed actual-amount receipt.
                continue
            value_key = _resource_value_key(slot, group_key, action_index, action)
            operation = "cost" if action.kind == "resource_spend" and machine_event == "on_use" else (
                "spend" if action.kind == "resource_spend" else "gain"
            )
            resource_rules.append({
                "resource_id": action.reference_id,
                "operation": operation,
                "trigger": machine_event or "proposal_only",
                "execution_status": execution_status,
                "trigger_text": trigger_text,
                "amount": float(values[value_key]),
                "target": action.target,
                **detail,
            })
            continue
        if action.kind in _STATE_KINDS:
            state = states_by_id[action.reference_id or ""]
            state_operation = (
                action.state_operation
                if isinstance(action, (StateApplyActionIRV2, StateConsumeActionIRV2, StateClearActionIRV2))
                else {
                    "state_apply": "create",
                    "state_consume": "consume_on_direct_hit",
                    "state_clear": "clear",
                }[action.kind]
            )
            transition = {
                "state_id": state.state_id,
                "operation": state_operation,
                "event": machine_event or "proposal_only",
                "execution_status": execution_status,
                "trigger_text": trigger_text,
                **detail,
            }
            if action.kind == "state_apply":
                if state.lifecycle == "timed":
                    duration_key = state_duration_target_keys.get(
                        state.state_id,
                        f"state_{state.state_id}_duration_seconds",
                    )
                    transition["duration_seconds"] = float(values[duration_key])
                elif state.lifecycle == "event_bound":
                    transition["expires_on"] = state.expires_on
            state_transitions.append(transition)
            continue
        effects.append(CombatEffectV2(
            effect_id=f"{slot}_{group_key}_{action_index}_{action.kind}",
                event=machine_event or "proposal_only",
            operation={"team_followup": "trigger"}.get(action.kind, action.kind),
            target=action.target,
            amount=None,
            unit=None,
            source=EventSourceIdentityV2(**source),
            once_per_action=action.kind in {"team_followup", "trigger"},
            details=detail,
        ).model_dump(mode="json"))
    return {
        "effects": effects,
        "resource_rules": resource_rules,
        "state_transitions": state_transitions,
        "level_scaling": level_scaling,
    }


def _machine_event(action: Any) -> str | None:
    if isinstance(action, _SkillActionBaseIRV2):
        return action.machine_event
    # Legacy stage responses are read-only compatible. Exact known event IDs
    # remain executable; natural-language trigger text is never treated as one.
    return action.trigger if action.trigger in _MACHINE_EVENT_IDS else None


def _action_trigger_text(action: Any) -> str:
    return action.trigger_text if isinstance(action, _SkillActionBaseIRV2) else action.trigger


_MACHINE_EVENT_IDS = frozenset({
    "on_use", "direct_hit", "legal_support_switch", "state_consumed",
    "next_actor_legal_direct_hit", "target_invalidated",
    "axis_first_beat_bonus", "axis_second_beat_bonus",
})


def _skill_mechanism_execution_status(skill: SkillMechanicIR | SkillMechanicIRV2) -> str:
    if skill.status == "NO_SKILL":
        return "NOT_APPLICABLE"
    actions = [*skill.actions, *(item for mode in skill.modes for item in mode.actions)]
    return "EXECUTABLE" if all(_machine_event(action) is not None for action in actions) else "STRUCTURED_NOT_EXECUTABLE"


def _mechanism_execution_summary(
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
    *,
    mechanic_program: MechanicProgramV1 | None = None,
) -> dict[str, Any]:
    paths = []
    for slot, skill in mechanics.skills.items():
        for group_name, actions in [("actions", skill.actions), *((f"modes.{mode.name}.actions", mode.actions) for mode in skill.modes)]:
            for index, action in enumerate(actions):
                if _machine_event(action) is None:
                    paths.append(f"skills.{slot}.{group_name}[{index}]")
    requested_features = (
        list(concept.core_mechanic.mechanic_features)
        if isinstance(concept, CombatSkillKitConceptIRV2)
        else []
    )
    mechanic_program = mechanic_program or getattr(mechanics, "mechanic_program", None)
    generic_features = {binding.feature_id for binding in mechanic_program.feature_bindings} if mechanic_program else set()
    unsupported_features = sorted(set(requested_features) - generic_features)
    capability_gap_models = list(mechanic_program.capability_gaps) if mechanic_program else []
    known_gap_features = {
        feature
        for gap in capability_gap_models
        for feature in gap.affected_mechanisms
    }
    for feature in unsupported_features:
        if feature in known_gap_features:
            continue
        gap_id = f"gap_{hashlib.sha1(feature.encode('utf-8')).hexdigest()[:12]}"
        capability_gap_models.append(MechanicCapabilityGapV1(
            gap_id=gap_id,
            intent=concept.core_mechanic.rule,
            missing_primitive="generic_rule_program_missing",
            represented_part="Stage A 创意、循环和限制仍保留在待审核 SkillKit。",
            unrepresented_part=f"feature '{feature}' has no executable generic rule representation",
            affects_numeric_simulation=True,
            requires_human_input=True,
            recommended_extension="在 Stage B 使用现有原语表达规则，或记录所需的最小通用原语缺口。",
            affected_mechanisms=[feature],
        ))
    capability_gaps = [item.model_dump(mode="json") for item in capability_gap_models]
    experimental_prerequisites = (
        ["reaction_rule_version", "allowed_reaction_rule_ids"]
        if "explicit_reaction" in requested_features
        else []
    )
    fully_structured = not paths and not unsupported_features and not capability_gaps
    status = (
        "STRUCTURED_NOT_EXECUTABLE"
        if not fully_structured
        else "STRUCTURED_AWAITING_TRACE"
        if mechanic_program is not None and mechanic_program.rules
        else "STRUCTURAL_ONLY"
    )
    return {
        "status": status,
        "unmapped_action_paths": paths,
        "requested_features": requested_features,
        "unsupported_features": unsupported_features,
        "capability_gaps": capability_gaps,
        "generic_program_version": mechanic_program.schema_version if mechanic_program else None,
        "experimental_prerequisites": experimental_prerequisites,
        "simulation_scope": "DISCRETE_RULE_EVENTS_ONLY",
    }


def _action_numeric_target(
    slot: str,
    group_key: str,
    action_index: int,
    action: SkillActionIR | SkillActionIRV2,
    *,
    compiled_index: int,
    mode_name: str | None = None,
) -> list[NumericTargetIR]:
    if action.kind in _MAGNITUDE_KINDS:
        if (
            isinstance(action, DamageActionIRV2)
            and action.dynamic_scaling is not None
            and not action.dynamic_scaling.include_base
        ):
            return []
        if isinstance(action, _SkillActionBaseIRV2):
            action_id = stable_mechanic_action_id(slot, group_key, action)
            value_path = f"skills.{slot}.mechanic_ir.{group_key}.actions.{action_id}.value"
        else:
            value_path = (
                f"skills.{slot}.level_scaling.{_damage_curve_key(slot, group_key, action_index, action)}"
                if action.kind == "damage"
                else f"skills.{slot}.modes.{mode_name}.effects[{compiled_index}].amount"
                if mode_name is not None
                else f"skills.{slot}.effects[{compiled_index}].amount"
            )
        return [NumericTargetIR(
            key=_action_value_key(slot, group_key, action_index, action.kind, action),
            field_path=value_path,
            unit=action.unit or "percent_atk",
            purpose=f"{slot} {group_key} {action.kind} · {_action_trigger_text(action)}",
            growth_scaled=action.kind == "damage",
            calibration_role="BALANCE",
        )]
    if action.kind in _RESOURCE_KINDS:
        if (
            isinstance(action, ResourceSpendActionIRV2)
            and action.spend_policy == "ALL_AVAILABLE"
        ):
            return []
        if isinstance(action, _SkillActionBaseIRV2):
            action_id = stable_mechanic_action_id(slot, group_key, action)
            value_path = f"skills.{slot}.mechanic_ir.{group_key}.actions.{action_id}.amount"
        else:
            value_path = (
                f"skills.{slot}.modes.{mode_name}.resource_rules[{compiled_index}].amount"
                if mode_name is not None
                else f"skills.{slot}.resource_rules[{compiled_index}].amount"
            )
        return [NumericTargetIR(
            key=_resource_value_key(slot, group_key, action_index, action),
            field_path=value_path,
            unit="resource_units",
            purpose=f"{slot} {group_key} resource · {_action_trigger_text(action)}",
        )]
    return []


def _numeric_targets_for_skill(
    slot: str,
    skill: SkillMechanicIR | SkillMechanicIRV2,
) -> list[NumericTargetIR]:
    """Build the slot's exact targets from the same Skill IR used by its compiler."""
    targets: list[NumericTargetIR] = []
    for field_name in skill.numeric_fields:
        path = (
            f"skills.{slot}.source_details.action_time_seconds"
            if field_name == "action_time_seconds"
            else f"skills.{slot}.{field_name}"
        )
        targets.append(NumericTargetIR(
            key=f"skill_{slot}_{field_name}",
            field_path=path,
            unit="charges" if field_name == "charges" else "seconds",
            purpose=f"{slot} 的 {field_name}",
        ))
    targets.extend(_numeric_targets_for_action_group(slot, "main", skill.actions))
    for mode_index, mode in enumerate(skill.modes):
        is_typed = isinstance(skill, SkillMechanicIRV2)
        group_id = stable_mechanic_group_id(mode) if is_typed else f"mode_{mode_index}"
        numeric_prefix = f"mode_{slot}_{stable_mechanic_mode_id(mode)}" if is_typed else f"mode_{slot}_{mode_index}"
        for field_name in mode.numeric_fields:
            targets.append(NumericTargetIR(
                key=f"{numeric_prefix}_{field_name}",
                field_path=(
                    f"skills.{slot}.mechanic_ir.modes.{stable_mechanic_mode_id(mode)}.numeric_fields.{field_name}"
                    if is_typed
                    else f"skills.{slot}.modes.{mode.name}.source_details.{field_name}"
                ),
                unit="seconds",
                purpose=f"{slot}「{mode.name}」的 {field_name}",
                skill_slot=slot,
                mode_name=mode.name,
            ))
        targets.extend(_numeric_targets_for_action_group(
            slot,
            group_id,
            mode.actions,
            mode_name=mode.name,
        ))
    return targets


def _numeric_targets_for_action_group(
    slot: str,
    group_key: str,
    actions: list[SkillActionIR] | list[SkillActionIRV2],
    *,
    mode_name: str | None = None,
) -> list[NumericTargetIR]:
    """Use the post-compile list index for field paths, not the source action index."""

    targets: list[NumericTargetIR] = []
    effect_index = 0
    resource_rule_index = 0
    state_transition_index = 0
    for action_index, action in enumerate(actions):
        if action.kind in _MAGNITUDE_KINDS or action.kind not in _RESOURCE_KINDS | _STATE_KINDS:
            compiled_index = effect_index
            effect_index += 1
        elif action.kind in _RESOURCE_KINDS:
            compiled_index = resource_rule_index
            resource_rule_index += 1
        else:
            compiled_index = state_transition_index
            state_transition_index += 1
        targets.extend(_action_numeric_target(
            slot,
            group_key,
            action_index,
            action,
            compiled_index=compiled_index,
            mode_name=mode_name,
        ))
    return targets


def _action_value_key(
    slot: str,
    group_key: str,
    action_index: int,
    kind: str,
    action: SkillActionIR | SkillActionIRV2 | None = None,
) -> str:
    identity = (
        stable_mechanic_action_id(slot, group_key, action)
        if isinstance(action, _SkillActionBaseIRV2)
        else str(action_index)
    )
    return f"{kind}_{slot}_{group_key}_{identity}"


def _resource_value_key(
    slot: str,
    group_key: str,
    action_index: int,
    action: SkillActionIR | SkillActionIRV2 | None = None,
) -> str:
    identity = (
        stable_mechanic_action_id(slot, group_key, action)
        if isinstance(action, _SkillActionBaseIRV2)
        else str(action_index)
    )
    return f"resource_{slot}_{group_key}_{identity}"


def _damage_curve_key(
    slot: str,
    group_key: str,
    action_index: int,
    action: SkillActionIR | SkillActionIRV2 | None = None,
) -> str:
    return _action_value_key(slot, group_key, action_index, "damage", action)


def _validate_confirmed_identity(
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    base_kit: dict[str, Any],
) -> None:
    confirmed = base_kit.get("combat_identity", {})
    for field_name in ("element", "combat_profession", "team_role"):
        value = confirmed.get(field_name, "unresolved") if isinstance(confirmed, dict) else "unresolved"
        proposed_value = _normalized_identity_value(
            field_name, getattr(concept.combat_identity, field_name)
        )
        confirmed_value = _normalized_identity_value(field_name, value)
        if value != "unresolved" and proposed_value != confirmed_value:
            raise CreativeIRValidationError(
                "CONFIRMED_IDENTITY_CHANGED", [f"combat_identity.{field_name}"]
            )


def _interpolate_growth_factors(anchors: GrowthAnchorsIR) -> list[Decimal]:
    return _interpolate_growth_points([
        (1, anchors.level_1),
        (6, anchors.level_6),
        (12, anchors.level_12),
        (15, anchors.level_15),
    ])


def _interpolate_growth_points(
    points: list[tuple[int, Decimal]],
) -> list[Decimal]:
    factors: list[Decimal] = []
    with localcontext() as context:
        context.prec = 28
        for level in range(1, MAX_SKILL_LEVEL + 1):
            left, right = next(
                (left, right)
                for left, right in zip(points, points[1:])
                if left[0] <= level <= right[0]
            )
            ratio = Decimal(level - left[0]) / Decimal(right[0] - left[0])
            factors.append(left[1] + (right[1] - left[1]) * ratio)
    return factors


def _growth_factors_for_numeric_ir_v2(
    numeric: CombatSkillKitNumericIRV2,
    targets: list[NumericTargetIR],
    *,
    standard_curve: dict[str, Any] | None,
) -> tuple[dict[str, list[Decimal]], dict[str, Any]]:
    target_ids_by_curve: dict[str, list[str]] = {}
    factors_by_curve: dict[str, list[Decimal]] = {}
    growth_target_ids = sorted(item.key for item in targets if item.growth_scaled)
    assigned_custom: set[str] = set()

    for override in numeric.growth_curve_overrides:
        factors = _interpolate_custom_growth_factors(override.anchors)
        factors_by_curve[override.curve_id] = factors
        target_ids_by_curve[override.curve_id] = sorted(override.target_ids)
        assigned_custom.update(override.target_ids)

    standard_curve_id: str | None = None
    if standard_curve is not None:
        standard_factors = _standard_growth_factors(standard_curve)
        default_target_ids = sorted(set(growth_target_ids) - assigned_custom)
        if default_target_ids:
            standard_curve_id = str(standard_curve["curve_id"])
            factors_by_curve[standard_curve_id] = standard_factors
            target_ids_by_curve[standard_curve_id] = default_target_ids

    factors_by_target = {
        target_id: factors_by_curve[curve_id]
        for curve_id, target_ids in target_ids_by_curve.items()
        for target_id in target_ids
    }
    curve_records = [
        {
            "curve_id": curve_id,
            "target_ids": target_ids_by_curve[curve_id],
            "factors": [float(value) for value in factors_by_curve[curve_id]],
            "source": "canon_standard" if curve_id == standard_curve_id else "proposal_override",
        }
        for curve_id in sorted(factors_by_curve)
    ]
    return factors_by_target, {
        "version": "combat-skillkit-growth-profile/2.0",
        "standard_curve_id": standard_curve_id,
        "curves": curve_records,
        "rounding": "ROUND_HALF_UP",
        "decimal_places": 1,
        "interpolation": "piecewise_linear_for_overrides",
    }


def _standard_growth_factors(snapshot: dict[str, Any]) -> list[Decimal]:
    if snapshot.get("curve_id") != CANON_STANDARD_GROWTH_CURVE_ID:
        raise CreativeIRValidationError(
            "STANDARD_GROWTH_CURVE_ID_INVALID", ["growth_curve_id"]
        )
    raw_factors = snapshot.get("factors")
    if not isinstance(raw_factors, list) or len(raw_factors) != MAX_SKILL_LEVEL:
        raise CreativeIRValidationError(
            "STANDARD_GROWTH_CURVE_INVALID", ["growth_curve.factors"]
        )
    try:
        factors = [Decimal(str(value)) for value in raw_factors]
    except Exception:
        raise CreativeIRValidationError(
            "STANDARD_GROWTH_CURVE_INVALID", ["growth_curve.factors"]
        ) from None
    if (
        factors[0] != Decimal("1")
        or any(not value.is_finite() or value <= 0 for value in factors)
    ):
        raise CreativeIRValidationError(
            "STANDARD_GROWTH_CURVE_INVALID", ["growth_curve.factors"]
        )
    return factors


def _interpolate_custom_growth_factors(
    anchors: list[GrowthAnchorPointIR],
) -> list[Decimal]:
    anchor_by_level = {point.level: point.factor for point in anchors}
    points = [
        (1, Decimal("1")),
        (6, anchor_by_level[6]),
        (12, anchor_by_level[12]),
        (15, anchor_by_level[15]),
    ]
    return _interpolate_growth_points(points)


def _expand_curve(base: Decimal, factors: list[Decimal]) -> list[float]:
    return [
        float((base * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        for factor in factors
    ]


def rebuild_level_twelve_base(entry: AuthoringNumericEntry) -> AuthoringNumericEntry:
    """Propose a level-one base from an explicit, increasing 15-level table.

    This is an opt-in repair, never part of validation. Only the specific
    duplicated level-12 base is unambiguous. Rebuilding the intermediate
    levels uses the same four anchors and rounding as the skill compiler.
    """
    levels = entry.level_values
    if (
        len(levels) != MAX_SKILL_LEVEL or levels[0] <= 0 or levels[0] >= entry.value
        or entry.value != entry.level_12 or levels[11] != entry.level_12
        or levels[14] != entry.level_15 or levels != sorted(levels)
    ):
        raise CreativeIRValidationError(
            "AUTHORING_NUMERIC_GROWTH_LEVEL_ONE_MISMATCH", [f"values.{entry.authoring_id}.level_values[0]"],
        )
    points = [(level, levels[level - 1] / levels[0]) for level in (1, 6, 12, 15)]
    expanded = _expand_curve(levels[0], _interpolate_growth_points(points))
    rebuilt = [Decimal(str(value)) for value in expanded]
    if any(rebuilt[index] != levels[index] for index in (0, 5, 11, 14)):
        raise CreativeIRValidationError(
            "AUTHORING_NUMERIC_GROWTH_CURVE_UNREPRESENTABLE", [f"values.{entry.authoring_id}.level_values"],
        )
    return entry.model_copy(update={"value": levels[0], "level_values": rebuilt})


def expand_authoring_numeric_curve(
    proposal: CombatAuthoringNumericIRV1,
    standard_curve: Mapping[str, Any] | None,
) -> CombatAuthoringNumericIRV1:
    """Expand complete authoring anchors to effective levels 1–15 with shared rules."""

    standard_factors = _standard_growth_factors(dict(standard_curve)) if standard_curve is not None else None
    expanded_entries = []
    for entry in proposal.values:
        factors: list[Decimal] | None = None
        if entry.level_12 is not None and entry.level_15 is not None:
            if entry.value <= 0:
                raise ValueError(f"{entry.authoring_id} needs a positive level-1 value for growth anchors")
            factor_12 = entry.level_12 / entry.value
            factor_15 = entry.level_15 / entry.value
            if factor_12 <= 0 or factor_15 <= 0:
                raise ValueError(f"{entry.authoring_id} growth anchors must be positive")
            factor_6 = (
                standard_factors[5]
                if standard_factors is not None
                else Decimal("1") + (factor_12 - Decimal("1")) * Decimal("5") / Decimal("11")
            )
            factors = _interpolate_growth_points([
                (1, Decimal("1")), (6, factor_6), (12, factor_12), (15, factor_15)
            ])
        elif entry.level_12 is None and entry.level_15 is None and standard_factors is not None:
            factors = standard_factors
        if factors is None:
            expanded_entries.append(entry.model_copy(update={"level_values": []}))
        else:
            levels = [Decimal(str(value)) for value in _expand_curve(entry.value, factors)]
            expanded_entries.append(entry.model_copy(update={"level_values": levels}))
    return proposal.model_copy(update={"values": expanded_entries})


def _validate_compiled_event_sources(skills: dict[str, Any], character_id: str) -> None:
    effect_ids: set[str] = set()
    for slot, skill in skills.items():
        groups = [("effects", skill.get("effects", []))]
        groups.extend(
            (f"modes.{mode_name}.effects", mode.get("effects", []))
            for mode_name, mode in skill.get("modes", {}).items()
        )
        for location, effects in groups:
            for index, effect in enumerate(effects):
                path = f"skills.{slot}.{location}[{index}]"
                effect_id = effect.get("effect_id")
                source = effect.get("source")
                if not isinstance(effect_id, str) or effect_id in effect_ids:
                    raise CreativeIRValidationError("COMPILED_EFFECT_ID_INVALID", [f"{path}.effect_id"])
                effect_ids.add(effect_id)
                if not isinstance(source, dict) or source.get("owner_actor_id") not in {None, character_id}:
                    raise CreativeIRValidationError("COMPILED_EVENT_SOURCE_INVALID", [f"{path}.source"])
                source["actor_id"] = character_id
                source["owner_actor_id"] = character_id


def _safe_error_paths(error: Exception) -> list[str]:
    errors = getattr(error, "errors", None)
    if not callable(errors):
        return ["$root"]
    paths = []
    for item in errors(include_input=False, include_context=False, include_url=False)[:32]:
        parts = [str(part) for part in item.get("loc", ())[:12]]
        paths.append(".".join(parts) or "$root")
    return paths or ["$root"]


__all__ = [
    "COMBAT_AUTHORING_CREATIVE_KIT_V1",
    "COMBAT_AUTHORING_CREATIVE_NUMERIC_V1",
    "COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2",
    "COMBAT_SKILLKIT_CONCEPT_IR_V1",
    "COMBAT_SKILLKIT_SKILL_IR_V1",
    "COMBAT_SKILLKIT_NUMERIC_IR_V1",
    "COMBAT_SKILLKIT_NUMERIC_IR_V2",
    "CANON_STANDARD_GROWTH_CURVE_ID",
    "COMPACT_OUTPUT_TOKEN_BUDGETS",
    "COMPACT_OUTPUT_CHARACTER_BUDGETS",
    "CombatAuthoringCreativeKitV1",
    "CombatAuthoringCreativeNumericV1",
    "CombatSkillKitConceptIRV1",
    "CombatSkillKitMechanicIRV1",
    "CombatSkillKitNumericIRV1",
    "CombatSkillKitNumericIRV2",
    "CreativeIRValidationError",
    "CombatAuthoringNumericProposalIRV2",
    "CombatNumericDesignBasisV1",
    "CombatNumericCalibrationChangeV1",
    "CombatNumericParameterRationaleV1",
    "NumericTargetIR",
    "build_creative_only_authoring_draft_payload",
    "expand_v1_1_creative_numeric_entry",
    "normalize_creative_kit_payload",
    "normalize_creative_numeric_payload",
    "numeric_ir_from_payload",
    "normalize_numeric_ir_response",
    "build_numeric_targets",
    "authoring_numeric_ir_to_skillkit_numeric_ir_v2",
    "compile_creative_ir_to_skillkit_v2",
    "validate_authoring_mechanic_sources",
    "validate_mechanics_against_concept",
    "validate_stage_b_skill_slots",
    "validate_numeric_ir",
    "validate_numeric_ir_v2",
    "normalize_stage_b_response_v2",
    "stage_b_mechanic_contract",
]
