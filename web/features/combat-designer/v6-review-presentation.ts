import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import type {CombatV6TypedReviewStatus} from "../../lib/api/types";

type Run = CombatDesignerGenerationRun;
type NumericEntry = NonNullable<Run["integrated_numeric_design"]>["initial"]["proposal"]["values"][number];
export type ConstellationEntry = NonNullable<Run["integrated_numeric_design"]>["initial"]["proposal"]["constellations"][number];
const slots: Record<string, string> = {basic_attack: "普通攻击", passive: "被动技能", e: "E 技能", q: "Q 技能", support: "Support 技能", r: "R 技能"};
const fields: Record<string, string> = {cooldown_seconds: "冷却时间", action_time_seconds: "动作时间", charges: "使用次数", duration_seconds: "持续时间", axis_duration_seconds: "有效持续时间", first_beat_window_seconds: "第一拍窗口", maximum_gap_after_first_beat_seconds: "两拍最大间隔", second_beat_gap_bonus_seconds: "第二拍窗口延长"};
const kinds: Record<string, string> = {damage: "伤害倍率", heal: "治疗量", shield: "护盾量", resource_gain: "资源获取量", resource_spend: "资源消耗量"};
const events: Record<string, string> = {
  combat_start: "进入战斗时", second_hit: "E 二段实际命中时",
  skill_used: "使用技能时", direct_hit: "直接命中时", damage_settled: "伤害结算后",
  resource_changed: "资源变化时", state_changed: "状态变化时", actor_switched: "角色切换时",
  support_switch: "支援切入时", reaction: "合法反应发生时", time_advanced: "时间推进时",
  target_invalidated: "目标失效时", object_invalidated: "关联对象失效时", scheduled: "预定事件到达时",
};
const typedReviewStatuses: Record<CombatV6TypedReviewStatus, string> = {
  PENDING: "待审核",
  MAPPED: "玩法效果已映射到 Typed 机制",
  PRESENTATION_ONLY: "仅表现或叙事描述",
  UNVERIFIED: "仍有未验证效果",
  UNSUPPORTED: "当前 Typed/Runtime 不支持",
};
export const COMBAT_V6_TYPED_REVIEW_STATUSES: readonly CombatV6TypedReviewStatus[] = [
  "PENDING",
  "MAPPED",
  "PRESENTATION_ONLY",
  "UNVERIFIED",
  "UNSUPPORTED",
];

export function isCombatV6TypedReviewStatus(value: string): value is CombatV6TypedReviewStatus {
  return value === "PENDING"
    || value === "MAPPED"
    || value === "PRESENTATION_ONLY"
    || value === "UNVERIFIED"
    || value === "UNSUPPORTED";
}

export function typedReviewStatusLabel(status: CombatV6TypedReviewStatus): string {
  return typedReviewStatuses[status];
}

const record = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const rows = (value: unknown): Record<string, unknown>[] => Array.isArray(value) ? value.map(record) : [];
const text = (value: unknown): string | null => typeof value === "string" && value.trim() ? value : null;
const readable = (value: unknown): string | null => typeof value === "string" && /[\u3400-\u9fff]/.test(value) && !/[a-z]+_[a-z_]+/.test(value) ? value : null;

function references(run: Run) {
  const core = record(run.core_proposal);
  const concept = record(core.core_concept ?? core);
  const mechanics = record(run.skill_proposal);
  return {resources: rows(concept.resources), states: rows(mechanics.states ?? mechanics.typed_states), mechanics};
}

/** Labels use exact target paths/actions. Unknown metadata never becomes a raw ID title. */
export function v6NumericPresentation(run: Run, entry: NumericEntry, index = 0) {
  const target = run.integrated_numeric_design?.candidate_targets?.find((item) => item.key === (entry.target_id ?? entry.authoring_id));
  const {resources, states} = references(run);
  const path = target?.field_path ?? "";
  const slot = target?.skill_slot ?? /^skills\.([a-z_]+)\./.exec(path)?.[1] ?? null;
  const owner = slot ? slots[slot] : null;
  const field = path.split(".").at(-1) ?? "";
  const resourceId = /^resources\.([^.]+)\.cap$/.exec(path)?.[1];
  const stateId = /^states\.([^.]+)\.duration_seconds$/.exec(path)?.[1];
  let label: string;
  if (resourceId) label = `${readable(resources.find((item) => (item.resource_id ?? item.id) === resourceId)?.name) ?? "共享资源"} · 容量上限`;
  else if (stateId) label = `${readable(states.find((item) => (item.state_id ?? item.id) === stateId)?.name) ?? "关联状态"} · 持续时间`;
  else if (owner && fields[field]) label = `${owner} · ${fields[field]}`;
  else if (owner && target?.action_kind) {
    const kind = kinds[target.action_kind] ?? "动作数值";
    const referenceName = readable(resources.find((item) => (item.resource_id ?? item.id) === target.reference_id)?.name);
    const trigger = readable(target.trigger_text);
    const mode = readable(target.mode_name);
    const position = typeof target.action_index === "number" ? `动作 ${target.action_index + 1}` : null;
    label = [owner, mode, kind, referenceName, trigger ?? position].filter(Boolean).join(" · ");
  } else label = readable(target?.purpose) ?? `关联机制 · 数值建议 ${index + 1}（名称待确认）`;
  return {label, slot, fieldPath: path, target};
}

export type RelationLink = {kind: "skill" | "resource" | "state" | "numeric"; id: string; label: string; fieldPath?: string};
/** Traverse persisted references only; prose/keyword matching never establishes a binding. */
export function v6ConstellationRelation(run: Run, item: ConstellationEntry) {
  const {resources, states, mechanics} = references(run);
  const program = record(mechanics.mechanic_program);
  const links: RelationLink[] = [];
  const triggers: string[] = [];
  const effects: string[] = [];
  const gaps: string[] = [];
  const addSkill = (slot: unknown) => {
    if (typeof slot === "string" && slots[slot]) links.push({kind: "skill", id: slot, label: slots[slot], fieldPath: `skills.${slot}`});
  };
  const addReference = (kind: "resource" | "state", id: unknown) => {
    if (typeof id !== "string") return;
    const values = kind === "resource" ? resources : states;
    const found = values.find((value) => (value.resource_id ?? value.state_id ?? value.id) === id);
    const genericState = kind === "state" && rows(program.states).some((value) => value.state_id === id);
    if (!found && !genericState) { gaps.push("关联对象已不在候选中"); return; }
    links.push({kind, id, label: readable(found?.name) ?? (kind === "state" ? "已声明的独立状态" : "已声明的共享资源")});
  };
  const addNumeric = (id: unknown) => {
    const values = run.integrated_numeric_design?.initial.proposal.values ?? [];
    const valueIndex = values.findIndex((value) => (value.target_id ?? value.authoring_id) === id);
    if (valueIndex < 0) { gaps.push("关联数值目标缺失"); return; }
    const view = v6NumericPresentation(run, values[valueIndex], valueIndex);
    links.push({kind: "numeric", id: String(id), label: view.label, fieldPath: view.fieldPath});
    addSkill(view.slot);
    for (const rule of rows(program.rules)) {
      for (const operation of rows(rule.operations)) {
        const dynamic = record(operation.dynamic_damage);
        if (dynamic.coefficient_parameter_id === String(id).replace(/^mechanic_/, "")
          || dynamic.base_target_id === id) {
          addSkill(dynamic.skill_slot);
          addReference("resource", dynamic.resource_id);
        }
      }
    }
    const resourceCap = /^resources\.([^.]+)\.cap$/.exec(view.fieldPath);
    if (resourceCap) {
      addReference("resource", resourceCap[1]);
      const resource = resources.find((item) => (item.resource_id ?? item.id) === resourceCap[1]);
      const gainedSlots = Array.isArray(resource?.gained_by_slots) ? resource.gained_by_slots : [];
      const spentSlots = Array.isArray(resource?.spent_by_slots) ? resource.spent_by_slots : [];
      for (const slot of [...gainedSlots, ...spentSlots]) {
        addSkill(slot);
      }
    }
  };
  const compiled = run.final_kit?.constellations.find((value) => value.id === item.id);
  const progression = record(compiled?.progression_modifiers);
  if (Array.isArray(progression.skill_slots) && typeof progression.skill_level_bonus === "number") {
    progression.skill_slots.forEach(addSkill);
    triggers.push("解锁此命座后");
    effects.push(`关联技能等级增加 ${progression.skill_level_bonus} 级；沿用已保存的成长规则`);
  }
  for (const modifier of item.mechanic_modifiers ?? []) {
    const rule = rows(program.rules).find((value) => value.rule_id === modifier.rule_id);
    if (!rule) { gaps.push("命座引用的基础规则缺失"); continue; }
    triggers.push(events[String(rule.event_type)] ?? "触发事件尚未提供可读说明");
    for (const condition of rows(rule.conditions)) {
      const expression = record(condition.expression);
      addSkill(expression.expected_skill_slot);
      addReference("resource", expression.resource_id);
      addReference("state", expression.state_id);
    }
    const operations = [...rows(rule.operations), ...(modifier.operation_definition ? [record(modifier.operation_definition)] : [])];
    for (const operation of operations) {
      addSkill(operation.skill_slot);
      addReference("resource", operation.resource_id);
      addReference("state", operation.state_id);
      const effect = record(operation.effect);
      addReference("resource", effect.resource_id);
      addReference("state", effect.state_id);
      const parameter = operation.amount_parameter_id ?? effect.amount_parameter_id;
      if (typeof parameter === "string") addNumeric(`mechanic_${parameter}`);
    }
    if (typeof modifier.parameter_id === "string") addNumeric(`mechanic_${modifier.parameter_id}`);
    const operationLabels: Record<string, string> = {set_parameter: "将关联参数设为", add_parameter: "为关联参数增加", multiply_parameter: "将关联参数乘以", set_trigger_limit: "将该规则触发上限设为", add_condition: "增加明确触发条件", replace_condition: "替换明确触发条件", add_operation: "为基础规则增加一个动作"};
    effects.push(`${operationLabels[String(modifier.operation)] ?? "机制修改待解释"} ${modifier.value ?? modifier.trigger_limit ?? ""}`.trim());
  }
  for (const modifier of item.numeric_target_modifiers ?? []) {
    const targetEntry = (run.integrated_numeric_design?.initial.proposal.values ?? []).find(
      (value) => (value.target_id ?? value.authoring_id) === modifier.target_id,
    );
    const operandEntry = (run.integrated_numeric_design?.initial.proposal.values ?? []).find(
      (value) => (value.target_id ?? value.authoring_id) === modifier.operand_target_id,
    );
    if (!targetEntry || !operandEntry) {
      gaps.push("命座数值修饰引用的 Numeric Target 缺失");
      continue;
    }
    const targetIndex = run.integrated_numeric_design?.initial.proposal.values.indexOf(targetEntry) ?? 0;
    const operandIndex = run.integrated_numeric_design?.initial.proposal.values.indexOf(operandEntry) ?? 0;
    const targetLabel = v6NumericPresentation(run, targetEntry, targetIndex).label;
    const operandLabel = v6NumericPresentation(run, operandEntry, operandIndex).label;
    addNumeric(modifier.target_id);
    addNumeric(modifier.operand_target_id);
    triggers.push("解锁此命座后");
    effects.push(`将「${targetLabel}」增加「${operandLabel}」的数值`);
  }
  for (const mode of item.q_mode_overrides ?? []) {
    if (!rows(record(record(mechanics.skills).q).modes).some((value) => value.name === mode.mode_name)) { gaps.push("关联 Q 模式缺失"); continue; }
    addSkill("q");
    triggers.push(`Q 进入${readable(mode.mode_name) ?? "所选模式"}时`);
    for (const [key, value] of Object.entries(mode)) if (fields[key] && value != null) effects.push(`${fields[key]}调整为 ${value} 秒`);
  }
  if (item.target_reassignment_on_invalidation) {
    addSkill("q"); triggers.push("原绑定目标失效时"); effects.push("按照 Q 目标轴契约重新分配目标");
  }
  if (item.axis_followup) {
    addNumeric(item.axis_followup.source_target_id);
    triggers.push("合法反应且完成第二拍时");
    effects.push(`追加关联伤害的 ${Number(item.axis_followup.ratio) * 100}%，每轴最多 ${item.axis_followup.maximum_triggers_per_axis} 次`);
  }
  if (triggers.length === 0 || effects.length === 0) gaps.push("机制关联尚未确定：缺少可核实的触发及效果关系");
  return {triggers: [...new Set(triggers)], effects: [...new Set(effects)], links: [...new Map(links.map((link) => [`${link.kind}:${link.id}`, link])).values()], gaps: [...new Set(gaps)]};
}
