import {skillLabel, skillSlotFromDiagnosticPath, type CurrentDraftValidation} from "./diagnostics";
import type {AuthoringDraftRecord} from "./draft-types";

export type DraftIssue = CurrentDraftValidation["issues"][number];
export type RepairScope = Pick<DraftIssue, "field_path" | "rule_code">;
export type ProblemRepairPlan = {
  kind: "review" | "bridge" | "candidate";
  offlineSourceRunId?: string;
  scope?: RepairScope;
  slots: string[];
  items: string[];
  skipped: number;
  calls: number;
  explanation: string;
};

const mechanismRules = new Set([
  "TYPED_MECHANIC_SOURCE_MISSING", "TYPED_MECHANIC_SOURCE_STALE", "TYPED_MECHANIC_CONTRACT_INVALID",
  "NUMERIC_TARGET_DEFINITION_REQUIRED",
]);
const numericRules = new Set([
  "FIELD_REQUIRED", "NUMERIC_MECHANIC_COVERAGE_REQUIRED", "NUMERIC_GROWTH_COVERAGE_REQUIRED",
  "NUMERIC_DECLARED_FIELD_REQUIRED", "NUMERIC_RESOURCE_CAP_REQUIRED", "NUMERIC_STATE_DURATION_REQUIRED",
  "NUMERIC_TARGET_SOURCE_CHANGED", "NUMERIC_TARGET_GROWTH_UNSUPPORTED",
]);

export function pendingRepairProposal(record: AuthoringDraftRecord) {
  return record.finalization_blockers?.find(item => item.rule_code === "PROPOSAL_REVIEW_REQUIRED"
    && (item.proposal_kind === "numeric" ? item.status === "REVIEW_REQUIRED" : item.compatibility_status === "CURRENT"));
}

export function issueRepairLabel(issue: DraftIssue): string {
  const slot = skillSlotFromDiagnosticPath(issue.field_path);
  const constellation = /^numeric\.constellations\[([0-5])\]/.exec(issue.field_path);
  if (constellation) {
    const fields: Record<string, string> = {name: "名称", effect: "效果", progression_modifiers: "等级规则"};
    const field = fields[issue.field_path.split(".").at(-1) ?? ""];
    return `C${Number(constellation[1]) + 1} 命座` + (field ? " · " + field : "");
  }
  if (issue.field_path === "core_concept") return "核心玩法";
  if (issue.parameter_label) return issue.parameter_label;
  if (slot) {
    const field = issue.field_path.split(".").at(-1) ?? "";
    const suffix: Record<string, string> = {name: "名称", description: "说明", trigger: "触发条件", actions: "动作"};
    const action = /\.actions(?:\[|\.)(\d+)/.exec(issue.field_path);
    return skillLabel(slot) + (action ? ` · 第 ${Number(action[1]) + 1} 个动作` : "")
      + (suffix[field] ? " · " + suffix[field] : "");
  }
  return issue.message;
}

function repairKind(issue: DraftIssue): "skill" | "core" | "mechanic" | "numeric" | "constellation" | null {
  const {field_path: path, rule_code: code} = issue;
  if (path === "core_concept" && code === "FIELD_REQUIRED") return "core";
  if (path.startsWith("skills.") && skillSlotFromDiagnosticPath(path)) {
    if (code === "FIELD_REQUIRED" && /^skills\.[a-z_]+(?:\.(?:name|description|trigger|actions))?$/.test(path)) return "skill";
    if (mechanismRules.has(code)) return "mechanic";
  }
  if (/^states\.\d+(?:\.|$)/.test(path) && mechanismRules.has(code)) return "mechanic";
  if (/^numeric\.constellations\[[0-5]\](?:\.(?:name|effect|progression_modifiers))?$/.test(path)
      && (code === "FIELD_REQUIRED" || code.startsWith("C3_FIXED_"))) return "constellation";
  if ((path === "numeric.values" || path.startsWith("numeric.values.")) && numericRules.has(code)) return "numeric";
  return null;
}

/** Classify only current draft diagnostics. Task history and runtime limitations never grant a repair scope. */
export function planProblemRepair(
  record: AuthoringDraftRecord, selected: DraftIssue | null, canReview: boolean, transportLimit: number,
): ProblemRepairPlan | null {
  const issues = record.validation.issues;
  const matches = selected ? issues.filter(issue =>
    issue.field_path === selected.field_path && issue.rule_code === selected.rule_code) : issues;
  const fixable = matches.filter(issue => repairKind(issue));
  if (!fixable.length || (selected && matches.length !== 1)) return null;
  if (selected && repairKind(selected) === "numeric" && record.completion_plan?.needs_constellations) return null;
  const hasCore = Boolean(record.draft.core_concept) && !record.completion_plan?.missing_core_concept;
  const missingSkills = fixable.filter(issue => repairKind(issue) === "skill");
  const slots = [...new Set(missingSkills.flatMap(issue => {
    const slot = skillSlotFromDiagnosticPath(issue.field_path);
    return slot ? [slot] : [];
  }))];
  const scope = selected ? {field_path: selected.field_path, rule_code: selected.rule_code} : undefined;
  const items = [...new Set(fixable.map(issueRepairLabel))];
  const skipped = matches.length - fixable.length;
  const base = {scope, items, skipped, slots};
  if (selected && slots.length === 1) {
    if (!canReview) return null;
    return {...base, kind: "review", calls: 1,
      explanation: "只补齐这一个技能的缺失内容和直接引用的状态。保留已填写的内容，不生成其他技能、核心玩法或数值。"};
  }
  if (!hasCore || slots.length || fixable.some(issue => repairKind(issue) === "core")) {
    // Only the explicit whole-draft choice may rebuild the entire kit.
    if (selected) return null;
    return {...base, kind: "candidate", calls: transportLimit,
      explanation: "草稿缺少核心玩法或必需技能。将沿用已保存的设计要求和策划原稿，生成包含技能、数值、成长与命座的完整待审候选。"};
  }
  if (!canReview) {
    if (!selected && fixable.every(issue => repairKind(issue) === "mechanic") && record.draft.creative_brief?.trim()) {
      const allowed = fixable.map(issue => skillSlotFromDiagnosticPath(issue.field_path));
      if (allowed.every(slot => slot !== null)) {
        return {...base, kind: "bridge", slots: [...new Set(allowed)], calls: transportLimit,
          explanation: "仅对所列技能生成机制与数值候选，其他技能不在采纳范围内。"};
      }
    }
    return null;
  }
  return {...base, kind: "review", calls: selected ? 1 : 8,
    explanation: selected
      ? "只修复选中的问题及必要依赖，先尝试本地校正。"
      : "先尝试本地校正，再按依赖顺序修复机制、命座和数值。遇到冲突会停止并保留有效建议。"};
}
