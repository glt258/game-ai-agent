/** Numeric candidate review and issue routing for Authoring Drafts. */

import {useState} from "react";
import type {ComponentType} from "react";
import type {
  CombatMechanicDecision,
  CombatNumericDesignBasis,
  CombatNumericMechanismExplanation,
  CombatNumericOverallAssessment,
  CombatNumericParameterRationale,
  CombatSkillSlotV2,
} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {diffNumericLevels, numericGroupId, presentAuthoringAction, presentNumericUnit} from "./presentation";

export const AUTHORING_SKILL_LEVEL_COUNT = 15;
export const COMBAT_SKILL_SLOTS: Array<{id: CombatSkillSlotV2; label: string}> = [
  {id: "basic_attack", label: "普通攻击"},
  {id: "passive", label: "被动"},
  {id: "e", label: "E"},
  {id: "q", label: "Q"},
  {id: "support", label: "Support"},
  {id: "r", label: "R"},
];
const SLOTS = COMBAT_SKILL_SLOTS;

export type AuthoringNumeric = {
  schema_version: string;
  values: Array<{
    authoring_id: string;
    target_id?: string | null;
    target_fingerprint?: string | null;
    label: string;
    value: string;
    unit: string;
    level_12: string | null;
    level_15: string | null;
    level_values: string[];
  }>;
  constellations: Array<{
    id: string;
    name: string;
    effect: string;
    progression_modifiers?: unknown;
    q_mode_overrides?: unknown[];
    target_reassignment_on_invalidation?: boolean;
    axis_followup?: Record<string, unknown> | null;
    mechanic_modifiers?: unknown[];
    mechanic_binding_fingerprint?: string | null;
  }>;
  rotations: string[];
};

export type AuthoringConstellationProposalItem = {
  id: string;
  status: "AVAILABLE" | "CONFLICT" | "APPLIED" | "KEPT_CURRENT" | "REJECTED";
  base_known: boolean;
  base: {id: string; name: string; effect: string; progression_modifiers?: unknown} | null;
  current: {id: string; name: string; effect: string; progression_modifiers?: unknown} | null;
  proposed: {id: string; name: string; effect: string; progression_modifiers?: unknown};
  conflict_fields: Array<"name" | "effect">;
  rule_issues?: Array<{code: string; field_path: string; message: string; suggestion: string}>;
  decision: "APPLIED" | "KEPT_CURRENT" | "REJECTED" | null;
};

export type AuthoringNumericProposal = {
  attempt_id?: string;
  expected_revision: number;
  numeric: AuthoringNumeric;
  target_authoring_id: string | null;
  target_constellation_id: string | null;
  proposal_scope?: "all" | "constellations" | "numbers";
  redesign_existing?: boolean;
  completion_only?: boolean;
  repair_target_id?: string | null;
  repair_target_ids?: string[] | null;
  repair_source_attempt_id?: string | null;
  provider_call_count?: number;
  reused_existing_proposal?: boolean;
  compatibility_status?: "CURRENT" | "STALE";
  mapping_status?: "MAPPED" | "UNMAPPED" | "UNKNOWN";
  status?: "REVIEW_REQUIRED" | "VALIDATION_FAILED" | "STALE" | "APPLIED" | "RESOLVED" | "REJECTED";
  validation_issues?: NonNullable<CombatDesignerGenerationRun["authoring_numeric_proposal"]>["validation_issues"];
  numeric_draft_saved?: boolean;
  numeric_draft_saved_value_ids?: string[];
  mechanic_decisions?: CombatMechanicDecision[];
  numeric_entry_dispositions?: Record<string, {status: "NOT_APPLICABLE"; reason: string}>;
  next_design_tasks?: string[];
  constellation_items?: AuthoringConstellationProposalItem[];
  constellation_resolutions?: Record<string, "APPLIED" | "KEPT_CURRENT" | "REJECTED">;
  design_basis_status?: "PROVIDED" | "NOT_PROVIDED";
  design_basis?: CombatNumericDesignBasis | null;
  mechanism_explanations?: Record<string, CombatNumericMechanismExplanation>;
  overall_assessment?: CombatNumericOverallAssessment | null;
  parameter_rationales?: Record<string, CombatNumericParameterRationale>;
};

export type NumericReviewDraft = {
  states: string[];
  typed_states?: unknown[] | null;
  skills: Record<string, {name: string; description: string; trigger: string; actions: string[]}>;
  core_concept?: Record<string, unknown> | null;
  numeric: AuthoringNumeric | null;
};

export type NumericReviewTarget = {
  key: string;
  field_path: string;
  unit: string;
  purpose: string;
  kind: string;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

export function authoringNumericGroupLabel(authoringId: string): string {
  const groupId = numericGroupId(authoringId);
  if (groupId === "other") return "状态 / 资源 / 其他机制";
  if (groupId.startsWith("C")) return `${groupId} 命座`;
  return SLOTS.find((slot) => slot.id === groupId)?.label ?? groupId;
}

export function numericUnitLabel(unit: string): string {
  return presentNumericUnit(unit).label;
}

export function numericProposalLabel(
  item: AuthoringNumeric["values"][number],
  draft: unknown,
): string {
  const groupId = numericGroupId(item.authoring_id);
  const group = authoringNumericGroupLabel(item.authoring_id).replace(" 技能", "");
  const id = item.authoring_id.toLowerCase();
  if (id.includes("cooldown_seconds")) return `${group}冷却时间`;
  if (id.includes("charges")) return `${group}可用次数`;
  if (id.includes("maximum_gap_after_first_beat_seconds")) return `${group}第一拍最大间隔`;
  if (id.includes("first_beat_window_seconds")) return `${group}第一拍窗口`;
  if (id.includes("second_beat_gap_bonus_seconds")) return `${group}第二拍间隔加成`;
  if (id.includes("axis_duration_seconds")) return `${group}节拍持续时间`;
  if (id.includes("action_time_seconds")) return `${group}动作时间`;
  if (id.includes("resource_gain")) return `${group}资源获取量`;
  if (id.includes("resource_spend")) return `${group}资源消耗量`;
  if (id.startsWith("resource_") && groupId !== "other") {
    const resourceAction = item.label.includes("消耗") ? "资源消耗量"
      : item.label.includes("获得") ? "资源获取量" : "资源数值";
    const detail = item.label.split(" · ").slice(1).join(" · ");
    return `${group} · ${resourceAction}${detail && /[\u3400-\u9fff]/.test(detail) ? ` · ${detail}` : ""}`;
  }
  if (id.includes("damage")) return `${group}伤害倍率`;
  if (id.includes("heal")) return `${group}治疗量`;
  if (id.includes("shield")) return `${group}护盾量`;
  const stateMatch = /^state_(.+)_duration_seconds$/.exec(id);
  if (stateMatch) {
    const states = asRecord(draft)?.states;
    const stateValues = Array.isArray(states)
      ? states.filter((entry): entry is string => typeof entry === "string" && entry.startsWith(`${stateMatch[1]} · `))
      : [];
    return `${stateValues[0]?.split(" · ")[1] ?? stateMatch[1]}持续时间`;
  }
  const resourceMatch = /^resource_(.+)_cap$/.exec(id);
  if (resourceMatch) {
    const resources = asRecord(asRecord(draft)?.core_concept)?.resources;
    const resource = (Array.isArray(resources) ? resources : [])
      .map(asRecord)
      .find((entry) => entry?.resource_id === resourceMatch[1]);
    return `${asText(resource?.name) ?? resourceMatch[1]}容量上限`;
  }
  return /[a-z]+_[a-z]+/i.test(item.label) ? item.label.replace(/_/g, " ") : item.label;
}

export type NumericReviewDiffProps = {
  label: string;
  before: {name: string; effect: string} | null;
  after: {name: string; effect: string};
  nameOnly?: boolean;
  afterLabel?: string;
};
type NumericReviewDiffComponent = ComponentType<NumericReviewDiffProps>;
export type NumericRepairOption = {
  target: NumericReviewTarget;
  sourceAuthoringId?: string;
  label: string;
  detail: string;
};

export type NumericValidationIssue = NonNullable<AuthoringNumericProposal["validation_issues"]>[number] & {
  candidate_target_ids?: string[];
};

export type NumericIssueRoute = {
  path: string;
  step: "skills" | "constellations" | "numbers";
  label?: string;
  stateIndex?: number;
  stateEditorField?: "structured-source" | "state-duration" | "resource-expiry" | "state-source" | "state-description";
  stateDurationTargetId?: string;
  skillSlot?: CombatSkillSlotV2;
  constellationId?: string;
  numericId?: string;
  numericField?: string;
  manualNumericTarget?: string;
  actionLabel?: string;
  lineIndex?: number;
};

export type NumericProposalIssueGroup = {
  id: string;
  title: string;
  summary: string;
  issues: NumericValidationIssue[];
};

export function stableMechanicId(value: string | undefined): string | null {
  return value && /^[a-z][a-z0-9_]+$/.test(value) ? value : null;
}

export function stateDeclarationName(declaration: string): string {
  const parts = declaration.split(" · ");
  return stableMechanicId(parts[0]) ? parts[1] ?? parts[0] : parts[0] ?? "状态定义";
}

export function isResourceDeclaration(draft: NumericReviewDraft, declaration: string): boolean {
  if (!declaration.includes("资源")) return false;
  const resources = Array.isArray(draft.core_concept?.resources) ? draft.core_concept.resources : [];
  return resources.some((raw) => {
    const resource = asRecord(raw);
    const name = typeof resource?.name === "string" ? resource.name.trim() : "";
    const resourceId = typeof resource?.resource_id === "string" ? resource.resource_id : "";
    return Boolean((name && declaration.includes(name)) || (resourceId && declaration.includes(resourceId)));
  });
}

export function numericIssueRoute(issue: NumericValidationIssue, draft: NumericReviewDraft): NumericIssueRoute | null {
  if (/RUNTIME_GAP|RUNTIME_UNSUPPORTED/.test(issue.rule_code)) return null;
  const path = issue.source_path ?? issue.field_path;
  const stateMatch = /^states\.(\d+)$/.exec(path);
  if (stateMatch) {
    const stateIndex = Number(stateMatch[1]);
    const declaration = draft.states[stateIndex] ?? "";
    const typedState = Array.isArray(draft.typed_states)
      ? asRecord(draft.typed_states[stateIndex])
      : null;
    return {
      path: "states",
      step: "skills",
      stateIndex,
      stateEditorField: typedState
        ? "structured-source"
        : isResourceDeclaration(draft, declaration) ? "resource-expiry" : "state-source",
    };
  }

  if (issue.rule_code === "NUMERIC_STATE_DURATION_REQUIRED") {
    const targetId = issue.authoring_id ?? /(?:numeric\.)?values\.(state_([a-z][a-z0-9_]+)_duration_seconds)(?:\.|$)/.exec(path)?.[1];
    const durationMatch = targetId ? /^state_([a-z][a-z0-9_]+)_duration_seconds$/.exec(targetId) : null;
    if (durationMatch) {
      const typedStates = Array.isArray(draft.typed_states)
        ? draft.typed_states.map((item) => asRecord(item)).filter((item): item is Record<string, unknown> => item !== null)
        : [];
      const typedStateIndex = typedStates.findIndex((state) => state.state_id === durationMatch[1]);
      const stateIndex = typedStateIndex >= 0
        ? typedStateIndex
        : draft.states.findIndex((declaration) => stableMechanicId(declaration.split(" · ")[0]) === durationMatch[1]);
      if (stateIndex >= 0) {
        return {path: `states.${stateIndex}`, step: "skills", stateIndex, stateEditorField: "state-duration", stateDurationTargetId: targetId};
      }
    }
  }

  const skillMatch = /^skills\.([a-z_]+)\.(.*)$/.exec(path);
  if (skillMatch && SLOTS.some((slot) => slot.id === skillMatch[1])) {
    const rest = skillMatch[2];
    const field = rest.includes("actions") ? "actions" : rest.endsWith(".description") ? "description" : rest.endsWith(".trigger") ? "trigger" : "name";
    const lineMatch = field === "actions" ? /actions(?:\.(\d+)|\[(\d+)\])/.exec(rest) : null;
    return {
      path: `skills.${skillMatch[1]}.${field}`,
      step: "skills",
      skillSlot: skillMatch[1] as CombatSkillSlotV2,
      lineIndex: lineMatch ? Number(lineMatch[1] ?? lineMatch[2]) : undefined,
    };
  }

  const constellationMatch = /(?:^|\.)constellations\.(C[1-6])(?:\.|$)/.exec(path)
    ?? /numeric\.constellations\[(\d+)\]/.exec(path);
  if (constellationMatch) {
    const id = constellationMatch[1].startsWith("C")
      ? constellationMatch[1]
      : `C${Number(constellationMatch[1]) + 1}`;
    const index = Number(id.slice(1)) - 1;
    return {path: `numeric.constellations[${index}].effect`, step: "constellations", constellationId: id};
  }

  const missingCoverage = /^numeric\.values\.([a-z_]+)\.[a-z_]+$/.exec(path);
  if (issue.rule_code === "NUMERIC_MECHANIC_COVERAGE_REQUIRED" && missingCoverage) {
    const target = missingCoverage[1] === "normal_attack" ? "basic_attack" : missingCoverage[1];
    if (SLOTS.some((slot) => slot.id === target) || /^c[1-6]$/.test(target)) {
      return {path: "manual-numeric", step: "numbers", manualNumericTarget: target, actionLabel: "前往添加参数"};
    }
  }
  const numericId = issue.authoring_id ?? /(?:numeric\.)?values\.([a-z][a-z0-9_]{1,79})/.exec(path)?.[1];
  if (numericId) {
    const numericField = issue.field_path.endsWith(".unit") ? "unit" : "value";
    return {path: `numeric.values.${numericId}.${numericField}`, step: "numbers", numericId, numericField};
  }
  return null;
}

export function groupNumericProposalIssues(issues: NumericValidationIssue[]): NumericProposalIssueGroup[] {
  const groups = new Map<string, NumericProposalIssueGroup>();
  for (const issue of issues) {
    const requiresMechanicSource = issue.rule_code === "NUMERIC_TARGET_DEFINITION_REQUIRED"
      || issue.rule_code === "NUMERIC_TARGET_UNKNOWN" && (issue.candidate_target_ids?.length ?? 0) === 0;
    const id = requiresMechanicSource
      ? "mechanism-source"
      : issue.rule_code === "NUMERIC_TARGET_SOURCE_CHANGED"
        ? "source-changed"
        : issue.rule_code === "NUMERIC_RESOURCE_CAP_REQUIRED"
          ? "resource-cap"
          : `${issue.rule_code}:${issue.source_path ?? issue.field_path}`;
    let group = groups.get(id);
    if (!group) {
      const labels: Record<string, {title: string; summary: string}> = {
        "mechanism-source": {
          title: "机制来源或参数绑定尚未确认",
          summary: "这些数值目前没有唯一、可验证的机制目标。先恢复结构化机制来源或重新确认参数绑定；系统不会根据名称或自然语言猜测，因此整份提案仍不可接受。",
        },
        "source-changed": {
          title: "数值引用的设计来源已变化",
          summary: "该参数基于的机制字段已变化。请回到当前草稿确认来源，再重新生成或手动修正对应参数。",
        },
        "resource-cap": {
          title: "资源容量数值尚未填写",
          summary: "资源容量有独立的目录目标；补充其数值后仍需通过当前草稿的确定性检查。",
        },
      };
      const label = labels[id] ?? {
        title: "其他数值验证问题",
        summary: "以下字段仍有单独的验证原因；原始参数和解决方式保留在技术详情中。",
      };
      group = {id, title: label.title, summary: label.summary, issues: []};
      groups.set(id, group);
    }
    group.issues.push(issue);
  }
  return [...groups.values()];
}

export function numericIssuePresentation(issue: NumericValidationIssue, draft: NumericReviewDraft) {
  const path = issue.source_path ?? issue.field_path;
  const stateMatch = /^states\.(\d+)$/.exec(path);
  if (!stateMatch && issue.rule_code === "NUMERIC_STATE_DURATION_REQUIRED") {
    const route = numericIssueRoute(issue, draft);
    if (route?.stateIndex !== undefined) {
      const name = stateDeclarationName(draft.states[route.stateIndex] ?? "");
      return {
        title: `${name} · 持续时间`,
        explanation: "这是已确认的计时状态，但还没有填写持续秒数。",
        resolution: "在该状态的结构化规则卡填写持续时间（秒），保存后重新检查。",
      };
    }
  }
  if (!stateMatch) return {title: issue.parameter_label, explanation: issue.message, resolution: issue.resolution};

  const stateIndex = Number(stateMatch[1]);
  return {
    title: `历史机制「${(draft.states[stateIndex] ?? "原文缺失").slice(0, 70)}」 · 需要结构化确认`,
    explanation: "这条历史说明还没有对应的 Typed State 或角色资源来源。文字中的 timed 标记本身不会决定资源是否过期。",
    resolution: "先从已有证据恢复候选；缺少匹配证据时可授权批量 AI 建议。确认 Resource/State 分类及生命周期后保存，资源按时间过期仍受当前执行规则限制。",
  };
}

export function numericValuesMatch(left: AuthoringNumeric["values"][number], right: AuthoringNumeric["values"][number]): boolean {
  return left.authoring_id === right.authoring_id
    && left.value === right.value
    && left.unit === right.unit
    && left.level_12 === right.level_12
    && left.level_15 === right.level_15
    && JSON.stringify(left.level_values) === JSON.stringify(right.level_values);
}

export function numericDesignTaskRoute(task: string, draft: NumericReviewDraft): NumericIssueRoute | null {
  const title = task.split(/[：:]/, 1)[0].trim();
  const skill = Object.entries(draft.skills).find(([, item]) => item.name.trim() === title);
  if (skill && SLOTS.some((slot) => slot.id === skill[0])) {
    const slot = skill[0] as CombatSkillSlotV2;
    return {path: `skills.${slot}.description`, step: "skills", skillSlot: slot, label: title};
  }

  const stateIndex = draft.states.findIndex((state) => state.split(" · ")[0].trim() === title);
  if (stateIndex >= 0) return {path: "states", step: "skills", stateIndex, label: title};

  if (/\bQ\b/.test(task) && /冷却/.test(task)) {
    return {path: "skills.q.description", step: "skills", skillSlot: "q", label: "Q 技能冷却规则"};
  }
  return null;
}

export function NumericTaskStatus({proposal, draft, currentRevision, selectedValues, numericEditsPending, savedNumericCount, generationBlockers, busy, reusableTargetIds = [], missingTargets, onRepairMissingTarget, onQuickAddMissingTarget, onInspectIssue, onInspectDesignTask, onViewValues, onAccept, onSaveDraft, onSaveAndContinue, onRevalidate, onReject}: {
  proposal: AuthoringNumericProposal | null;
  draft: NumericReviewDraft;
  currentRevision: number;
  selectedValues: Record<string, boolean>;
  numericEditsPending: boolean;
  savedNumericCount: number;
  generationBlockers: string[];
  busy: boolean;
  reusableTargetIds?: string[];
  missingTargets?: Array<{key: string; purpose: string; unit: string; skill_slot?: string | null}>;
  onRepairMissingTarget?: (targetId: string) => void;
  onQuickAddMissingTarget?: (target: {key: string; purpose: string; unit: string; skill_slot?: string | null}) => void;
  onInspectIssue: (issue: NumericValidationIssue) => void;
  onInspectDesignTask: (route: NumericIssueRoute, task: string) => void;
  onViewValues: () => void;
  onAccept?: () => void;
  onSaveDraft: () => void;
  onSaveAndContinue: () => void;
  onRevalidate: () => void;
  onReject: () => void;
}) {
  const issues = proposal?.validation_issues ?? [];
  const invalid = Boolean(proposal && (proposal.status === "VALIDATION_FAILED" || issues.length > 0));
  const stale = Boolean(proposal && (proposal.status === "STALE" || proposal.compatibility_status === "STALE" || proposal.expected_revision !== currentRevision));
  const unmapped = proposal?.mapping_status === "UNMAPPED";
  const needsRevalidation = Boolean(proposal && (invalid || stale || unmapped));
  const applicableValues = proposal?.numeric.values.filter((item) => !proposal.numeric_entry_dispositions?.[item.authoring_id]) ?? [];
  const selectedProposalValues = applicableValues.filter((item) => selectedValues[item.authoring_id] ?? true);
  const savedValues = draft.numeric?.values ?? [];
  const savedProposalValueCount = proposal?.numeric_draft_saved
    ? (proposal.numeric_draft_saved_value_ids ?? []).filter((id) => applicableValues.some((item) => item.authoring_id === id)).length
    : applicableValues.filter((item) => {
        const saved = savedValues.find((value) => value.authoring_id === item.authoring_id);
        return saved ? numericValuesMatch(saved, item) : false;
      }).length;
  const selectedValueIds = selectedProposalValues.map((item) => item.authoring_id);
  const savedValueIds = proposal?.numeric_draft_saved_value_ids ?? [];
  const selectionMatchesSaved = savedValueIds.length === selectedValueIds.length
    && savedValueIds.every((id) => selectedValueIds.includes(id));
  const alreadySavedWithoutChanges = Boolean(proposal?.numeric_draft_saved && !numericEditsPending && selectionMatchesSaved);
  const canSaveDraft = Boolean(proposal && (!stale || alreadySavedWithoutChanges)
    && (selectedProposalValues.length > 0 || savedProposalValueCount > 0 || savedValues.length > 0));
  const savedIncomplete = Boolean(proposal && invalid && (proposal.numeric_draft_saved || savedProposalValueCount > 0));
  let taskState: "saved-incomplete" | "blocked" | "review" | "saved" | "empty";
  let taskHeading: string;
  let taskDescription: string;
  if (proposal) {
    taskState = savedIncomplete ? "saved-incomplete" : needsRevalidation ? "blocked" : "review";
    if (savedIncomplete) taskHeading = "数值草稿已保存，待完善";
    else if (invalid) taskHeading = "数值方案等待处理";
    else if (needsRevalidation) taskHeading = "数值方案需要重新验证";
    else taskHeading = "数值方案已通过验证，等待审核";

    if (invalid && proposal.numeric_draft_saved) {
      taskDescription = `当前提案有 ${issues.length} 项验证阻断；${savedProposalValueCount} 项已选参数已保存为待完善数值草稿，仍保存在关联提案中，尚未写入 Authoring Draft 数值或 Canon。处理下列问题后可免费重验。`;
    } else if (invalid && savedProposalValueCount > 0) {
      taskDescription = `当前提案有 ${issues.length} 项验证阻断；${savedProposalValueCount} 项参数与当前草稿一致。处理下列问题后可免费重验。`;
    } else if (invalid) {
      taskDescription = `当前提案有 ${issues.length} 项验证阻断；${proposal.numeric.values.length} 项参数仍完整保留在待审提案中，尚未写入数值草稿。处理下列问题后可免费重验。`;
    } else if (stale) {
      taskDescription = `提案依据修订 ${proposal.expected_revision}，当前草稿为修订 ${currentRevision}；先免费重验，再决定是否接受。`;
    } else if (unmapped) {
      taskDescription = "部分参数仍无法关联当前机制；请查看问题并重验。没有发起模型请求。";
    } else {
      taskDescription = "检查数值对比后，可一次接受并保存；技能与命座机制不会随数值一起修改。";
    }
  } else {
    taskState = savedNumericCount > 0 ? "saved" : "empty";
    taskHeading = savedNumericCount > 0 ? `已有 ${savedNumericCount} 项数值保存在草稿中` : "尚未生成数值方案";
    if (generationBlockers.length > 0) taskDescription = "当前还不能发起数值生成：";
    else if (missingTargets && missingTargets.length > 0) taskDescription = "当前有 " + missingTargets.length + " 个明确目标待补齐；已有参数会保留。";
    else if (savedNumericCount > 0) taskDescription = "可基于当前已保存设计重新生成一份待审方案；现有数值不会提前覆盖。";
    else taskDescription = "数值为空时可直接生成；审核通过前不会写入草稿。";
  }
  const blockedStateIndices = new Set(issues.map((issue) => numericIssueRoute(issue, draft)?.stateIndex).filter((index): index is number => index !== undefined));
  const followupTasks = Array.from(new Set(proposal?.next_design_tasks ?? []))
    .map((task) => ({task, route: numericDesignTaskRoute(task, draft)}))
    .filter((item) => !item.route || item.route.stateIndex === undefined || !blockedStateIndices.has(item.route.stateIndex));

  if (!proposal && savedNumericCount > 0 && (!missingTargets || missingTargets.length === 0) && generationBlockers.length === 0) {
    return null;
  }

  return <section tabIndex={-1} className="combat-numeric-task-status" aria-label="当前数值任务" data-testid="numeric-task-status" data-blocker-count={issues.length} data-task-state={taskState}>
    <div>
      <p className="section-label">当前任务</p>
      <strong>{taskHeading}</strong>
      <p>{taskDescription}</p>
      {proposal && invalid && issues.length > 0 && <div className="combat-numeric-root-cause-groups" aria-label="数值阻断根因分组" data-testid="numeric-task-root-cause-groups">
        {groupNumericProposalIssues(issues).map((group) => {
          return <section key={group.id}>
            <h5>{group.title} · {group.issues.length} 项</h5>
            <p>{group.summary}</p>
            {group.id === "mechanism-source" && <small>当前没有可直接确认的参数绑定入口；先恢复结构化机制来源。原始字段明细保留在技术详情中。</small>}
            {group.id !== "mechanism-source" && <ul>{group.issues.map((issue, index) => (
              <li key={`summary:${issue.field_path}:${index}`}>
                <strong>{issue.message}</strong>
              </li>
            ))}</ul>}
            {group.id !== "mechanism-source" && missingTargets && missingTargets.length > 0 && (onRepairMissingTarget || onQuickAddMissingTarget) && (
              <div className="combat-numeric-missing-actions">
                {missingTargets.map((target) => (
                  <div key={target.key} className="combat-numeric-missing-row">
                    <span>缺失目标：{target.purpose}（{target.unit}）</span>
                    <div>
                      {onRepairMissingTarget && <button className="button-primary" type="button" disabled={busy} onClick={() => onRepairMissingTarget(target.key)}>
                        {reusableTargetIds.includes(target.key) ? "免费重验已存建议" : "AI 补齐此项"}
                      </button>}
                      {onQuickAddMissingTarget && <button className="button-secondary" type="button" disabled={busy} onClick={() => onQuickAddMissingTarget(target)}>手动填写此项</button>}
                    </div>
                  </div>
                ))}
              </div>
            )}
            <details><summary>原始字段诊断与技术路径（{group.issues.length} 项）</summary>
              <ul>{group.issues.map((issue, index) => {
                const route = issue.requires_design_confirmation === true
                  ? null
                  : numericIssueRoute(issue, draft);
                return <li key={`${issue.field_path}:${index}`}>
                  <strong>{issue.parameter_label}</strong><p>{issue.message}</p>
                  <small>{issue.rule_code} · {issue.source_path ?? issue.field_path} · {issue.resolution}</small>
                  {route && <button className="button-secondary" type="button" disabled={busy} onClick={() => onInspectIssue(issue)}>
                    {route.actionLabel ?? "定位对应字段"}
                  </button>}
                </li>;
              })}</ul>
            </details>
          </section>;
        })}
      </div>}
      {proposal && followupTasks.length > 0 && <details className="combat-numeric-followup-tasks">
        <summary>后续设计任务（不计入当前 {issues.length} 项验证阻断）· {followupTasks.length} 项</summary>
        <ul>{followupTasks.map(({task, route}) => <li key={task}>
          <div><strong>{route?.label ?? "玩法定义提示"}</strong><p>{task}</p></div>
          {route
            ? <button className="button-secondary" type="button" disabled={busy} onClick={() => onInspectDesignTask(route, task)}>前往修改</button>
            : <small>当前没有明确对应的可编辑字段；不会计入本次验证阻断。</small>}
        </li>)}</ul>
      </details>}
      {!proposal && generationBlockers.length === 0 && (
        missingTargets && missingTargets.length > 0
          ? <p>下一步：点击下方「AI 补齐缺失项」补齐剩余目标，已有参数保持不变。</p>
          : <p>下一步：点击下方「AI 生成完整数值方案」，生成后在此处审核。</p>
      )}
      {proposal && invalid && <p>接受按钮会保持禁用；缺少 AI 设计依据本身不计为机制阻断。</p>}
      {proposal && (proposal.numeric_draft_saved || savedProposalValueCount > 0) && <p data-testid="numeric-saved-draft-status">{proposal.numeric_draft_saved
        ? `待完善数值草稿已保存（${savedProposalValueCount}/${proposal.numeric.values.length} 项已选，完整提案与诊断保存在当前审核记录中）。`
        : `数值草稿已保存（${savedProposalValueCount}/${applicableValues.length} 项与当前提案一致）。`}尚未接受提案或正式定稿；{issues.length > 0 ? `当前仍有 ${issues.length} 项验证阻断。` : "提案校验通过，仍需完成审核或定稿。"}</p>}
    </div>
    {proposal && <div className="combat-numeric-task-actions">
      {!needsRevalidation && onAccept && (
        <button
          className="button-primary"
          type="button"
          data-testid="numeric-task-accept-primary"
          disabled={busy || selectedProposalValues.length === 0}
          onClick={onAccept}
        >接受并保存数值（共 {selectedProposalValues.length} 项）</button>
      )}
      <button className="button-secondary" type="button" disabled={busy || proposal.numeric.values.length === 0} onClick={onViewValues}>查看并编辑数值方案</button>
      {needsRevalidation && <button className="button-primary" type="button" disabled={busy} onClick={onRevalidate}>免费重新验证</button>}
      {needsRevalidation && <button className="button-secondary" type="button" disabled={busy || !canSaveDraft} onClick={onSaveDraft}>暂存待完善数值草稿</button>}
      {needsRevalidation && <button className="button-secondary" type="button" disabled={busy || !canSaveDraft} onClick={onSaveAndContinue}>暂存并查看审核页</button>}
      <button className="button-secondary" type="button" disabled={busy || proposal.status === "REJECTED" || proposal.status === "APPLIED"} onClick={onReject}>拒绝方案</button>
    </div>}
    {generationBlockers.length > 0 && <ul className="combat-numeric-generation-blockers" role="status" aria-label="数值生成前置条件" data-testid="numeric-generation-blockers">
      {generationBlockers.map((blocker) => <li key={blocker}>{blocker}</li>)}
    </ul>}
  </section>;
}

export function formatNumericPoint(value: unknown, unit: unknown): string {
  if (value === "固定" || value === "待补充") return value;
  const unitText = typeof unit === "string" ? numericUnitLabel(unit) : "";
  return `${String(value ?? "")}${unitText ? ` ${unitText}` : ""}`;
}

export function numericGenerationErrorMessage(error: {message?: string; details?: Record<string, unknown>} | undefined, fallback: string): string {
  const message = error?.message ?? fallback;
  const requirements = error?.details?.missing_requirements;
  if (!Array.isArray(requirements)) return message;
  const readable = requirements.filter((item): item is string => typeof item === "string").slice(0, 8);
  return readable.length > 0 ? `${message} 缺失项：${readable.join("；")}` : message;
}

export function isTerminalNumericProposalStatus(status: AuthoringNumericProposal["status"]): boolean {
  return status === "APPLIED" || status === "RESOLVED" || status === "REJECTED";
}

export function hasReviewableNumericProposalContent(proposal: AuthoringNumericProposal | null | undefined): boolean {
  // Empty failed responses stay auditable, but cannot be reviewed or block a new request.
  return Boolean(proposal && (
    proposal.numeric.values.length > 0
    || proposal.numeric.constellations.length > 0
    || proposal.numeric.rotations.some((rotation) => rotation.trim().length > 0)
    || proposal.mechanic_decisions?.some((decision) => decision.status === "PENDING") === true
  ));
}

export function isCurrentPendingNumericProposal(
  proposal: AuthoringNumericProposal | null | undefined,
  currentRevision: number | null | undefined,
): boolean {
  return Boolean(
    proposal
    && typeof currentRevision === "number"
    && proposal.expected_revision === currentRevision
    && proposal.status !== "VALIDATION_FAILED"
    && proposal.status !== "STALE"
    && proposal.compatibility_status !== "STALE"
    && hasReviewableNumericProposalContent(proposal)
    && !isTerminalNumericProposalStatus(proposal.status),
  );
}

export function MechanicDecisionAmendments({items, busy, onReview, DiffComponent}: {
  items: CombatMechanicDecision[]; busy: boolean;
  onReview: (item: CombatMechanicDecision, action: "APPLY" | "REJECT" | "EDIT" | "RESET", edits?: Record<string, string>) => Promise<boolean>;
  DiffComponent: NumericReviewDiffComponent;
}) {
  const [selected, setSelected] = useState("1A");
  const [edits, setEdits] = useState<Record<string, Record<string, string>>>({});
  const [editSources, setEditSources] = useState<Record<string, string>>({});
  const item = items.find((entry) => entry.id === selected) ?? items[0];
  if (!item) return null;
  const text = (value: unknown) => {
    if (Array.isArray(value)) return value.map((slot) => SLOTS.find((entry) => entry.id === slot)?.label ?? String(slot)).join("、");
    const raw = String(value ?? "未配置");
    if (raw.includes(" · ")) { const action = presentAuthoringAction(raw); return [action.title, ...action.facts].join("；"); }
    return raw;
  };
  const pending = item.status === "PENDING";
  const manualStale = Boolean(edits[item.id] && editSources[item.id] && editSources[item.id] !== item.source_fingerprint);
  const submit = async (action: "APPLY" | "REJECT" | "EDIT" | "RESET") => {
    const sourceItem = edits[item.id] && editSources[item.id] && action !== "RESET" ? {...item, source_fingerprint: editSources[item.id]} : item;
    if (await onReview(sourceItem, action, action === "REJECT" || action === "RESET" ? undefined : edits[item.id])) {
      setEdits((current) => { const next = {...current}; delete next[item.id]; return next; });
      setEditSources((current) => { const next = {...current}; delete next[item.id]; return next; });
    }
  };
  return <section className="combat-mechanic-decisions" aria-label="机制决策修正审核">
    <h4>先审核玩法规则，再复用已有数值</h4>
    <p>以下六项均是推荐方案。接受某项才修改对应机制，并免费重验原数值；不会调用模型或写入正式 Canon。</p>
    <nav className="combat-constellation-selector" aria-label="选择机制决策">
      {items.map((entry) => <button type="button" key={entry.id} aria-pressed={entry.id === item.id} onClick={() => setSelected(entry.id)}>
        {entry.id} · {entry.status === "APPLIED" ? "已应用" : entry.status === "REJECTED" ? "已拒绝" : "待审核"}
      </button>)}
    </nav>
    <article data-decision-id={item.id}>
      <h5>{item.id} · {item.title}</h5><p>{item.impact}</p>
      <p role="status">{item.status === "APPLIED" ? "已应用；关联数值已免费重新验证。" : item.status === "REJECTED" ? "已拒绝；该项原机制保持不变。" : "待审核；尚未写入草稿。"}</p>
      {(item.conflict || manualStale) && <p role="alert">手动描述基于旧内容。请复制需要保留的措辞后，按最新草稿刷新建议；原手动记录仍保留。</p>}
      {item.fields.filter((field) => !field.key.includes(".actions.")).map((field) => <div key={field.key}>
        <DiffComponent afterLabel="推荐修改" label={`${item.id} ${field.label}机制新旧对比`} before={{name: field.label, effect: text(field.before)}} after={{name: field.label, effect: edits[item.id]?.[field.key] ?? text(field.after)}} />
        {pending && field.editable && <label>手动修改描述（保留已列明的公式与触发规则）<textarea
          aria-label={`${item.id} ${field.label}建议描述`} rows={5} disabled={busy}
          value={edits[item.id]?.[field.key] ?? text(field.after)}
          onChange={(event) => {
            setEditSources((current) => ({...current, [item.id]: current[item.id] ?? item.source_fingerprint}));
            setEdits((current) => ({...current, [item.id]: {...current[item.id], [field.key]: event.target.value}}));
          }}
        /></label>}
      </div>)}
      <details><summary>查看具体动作修正</summary>{item.fields.filter((field) => field.key.includes(".actions.")).map((field) =>
        <DiffComponent afterLabel="推荐修改" key={field.key} label={`${item.id} 动作规则对比`} before={{name: field.label, effect: text(field.before)}} after={{name: field.label, effect: text(field.after)}} />
      )}</details>
      <p>{item.local_review}</p>
      <table className="combat-numeric-issues" aria-label={`${item.id}可保留数值`}><thead><tr><th>原参数</th><th>保留数值</th><th>成长锚点</th></tr></thead><tbody>
        {item.preserved_numbers.map((entry) => <tr key={entry.authoring_id}><td>{entry.label}</td><td>{entry.value} {presentNumericUnit(entry.unit).label}</td><td>12级 {entry.level_12 ?? "固定"} · 15级 {entry.level_15 ?? "固定"}</td></tr>)}
      </tbody></table>
      {pending && <div className="combat-proposal-actions">
        <button type="button" className="button-primary" disabled={busy || item.conflict || manualStale} onClick={() => void submit("APPLY")}>接受 {item.id} 修改</button>
        <button type="button" className="button-secondary" disabled={busy} onClick={() => void submit("REJECT")}>拒绝 {item.id} 修改</button>
        <button type="button" className="button-secondary" disabled={busy || !edits[item.id] || item.conflict || manualStale} onClick={() => void submit("EDIT")}>保存 {item.id} 描述修改</button>
        {(item.conflict || manualStale) && <button type="button" className="button-secondary" disabled={busy} onClick={() => void submit("RESET")}>按最新草稿刷新建议</button>}
      </div>}
    </article>
  </section>;
}

export function NumericProposalReview({
  proposal,
  draft,
  currentRevision,
  busy,
  selectedValues,
  onToggleValue,
  onEditValue,
  onAccept,
  onDecisionReview,
  DiffComponent,
  ActionSummaryComponent,
}: {
  proposal: AuthoringNumericProposal;
  draft: NumericReviewDraft;
  currentRevision: number;
  busy: boolean;
  selectedValues: Record<string, boolean>;
  onToggleValue: (authoringId: string, selected: boolean) => void;
  onEditValue: (authoringId: string, field: "value" | "unit" | "level_12" | "level_15", value: string) => void;
  onAccept: () => void;
  onDecisionReview: (item: CombatMechanicDecision, action: "APPLY" | "REJECT" | "EDIT" | "RESET", edits?: Record<string, string>) => Promise<boolean>;
  DiffComponent: NumericReviewDiffComponent;
  ActionSummaryComponent: ComponentType<{action: string; index: number}>;
}) {
  const savedValues = draft.numeric?.values ?? [];
  const invalid = proposal.status === "VALIDATION_FAILED" || Boolean(proposal.validation_issues?.length);
  const stale = proposal.status === "STALE" || proposal.compatibility_status === "STALE" || proposal.expected_revision !== currentRevision;
  const mappingBlocked = proposal.mapping_status === "UNMAPPED";
  const hasSelectedValues = proposal.numeric.values.some((item) => !proposal.numeric_entry_dispositions?.[item.authoring_id] && (selectedValues[item.authoring_id] ?? true));
  const acceptDisabled = busy || invalid || stale || mappingBlocked || !hasSelectedValues;

  return <section
    className="combat-numeric-proposal"
    aria-label="数值方案审核"
    data-testid="authoring-proposal-diff"
    data-ai-review-key={`numeric:${proposal.attempt_id}`}
    data-redesign-existing={proposal.redesign_existing ? "true" : "false"}
  >
    {(stale || mappingBlocked) && <p role="alert">
      此提案绑定了已变化的草稿或无法映射到当前机制；为保护已保存内容，接受操作已停用。
    </p>}
    <header className="combat-authoring-section-heading">
      <div>
        <p className="section-label">数值提案</p>
        <h4 tabIndex={-1} data-ai-review-heading>待审核数值对比（共 {proposal.numeric.values.length} 项）</h4>
        <p>核对数值后点「接受并保存数值」写入草稿；技能与命座机制保持不变。</p>
      </div>
    </header>
    <p role="note" data-testid="numeric-proposal-source-version">
      本次提案依据已保存创作草稿修订 {proposal.expected_revision}。未接受的其他技能、命名或命座候选未合并。
    </p>
    {proposal.overall_assessment && proposal.proposal_scope !== "constellations" && <details className="combat-numeric-overall-assessment" aria-label="整套数值方案评价" data-testid="numeric-overall-assessment">
      <summary>整套战斗评价（展开查看定位、循环与成长观察）</summary>
      <p>{proposal.overall_assessment.role_summary}</p>
      <p><strong>输出占比与 DPS：</strong>{proposal.overall_assessment.damage_share_status === "NOT_COMPUTABLE" ? "当前无法计算。" : "可在下方查看计算状态。"} {proposal.overall_assessment.damage_share_reason}</p>
      <h6>技能职责（来自已保存技能描述）</h6>
      <ul>{proposal.overall_assessment.skill_responsibilities.map((item) => <li key={`${item.slot}-${item.name}`}><strong>{SLOTS.find((slot) => slot.id === item.slot)?.label ?? item.slot} · {item.name}：</strong>{item.description}</li>)}</ul>
      <h6>资源循环</h6>
      {proposal.overall_assessment.resource_cycles.length
        ? <ul>{proposal.overall_assessment.resource_cycles.map((item) => <li key={item.name}><strong>{item.name}：</strong>{item.summary}</li>)}</ul>
        : <p>当前草稿没有可追踪的已声明资源循环。</p>}
      <h6>C1–C6 强化方向</h6>
      <ul>{proposal.overall_assessment.constellation_directions.map((item) => <li key={item.id}><strong>{item.id}：</strong>{item.effect}</li>)}</ul>
      <h6>等级成长观察</h6>
      <p>{proposal.overall_assessment.growth_judgment}</p>
      {proposal.overall_assessment.growth_observations.length > 0 && <ul>{proposal.overall_assessment.growth_observations.map((item) => <li key={item}>{item}</li>)}</ul>}
      <h6>无法计算的原因与待补定义</h6>
      <p>{proposal.overall_assessment.rotation_and_frequency}</p>
      {proposal.overall_assessment.mechanism_gaps.length > 0 && <ul>{proposal.overall_assessment.mechanism_gaps.map((item) => <li key={item}>{item}</li>)}</ul>}
      {proposal.overall_assessment.uncovered_numeric_targets.length > 0 && <ul>{proposal.overall_assessment.uncovered_numeric_targets.map((item) => <li key={item}>尚未覆盖：{item}</li>)}</ul>}
    </details>}
    {proposal.proposal_scope !== "constellations" && <details className="combat-numeric-design-basis" aria-label="AI数值设计依据" data-testid="numeric-design-basis">
      <summary>AI 数值设计依据（待审核假设，点击展开）</summary>
      {proposal.design_basis
        ? <>
          <p>{proposal.design_basis.summary}</p>
          <p><strong>角色定位：</strong>{proposal.design_basis.role_assessment}</p>
          <p><strong>相对强度：</strong>{proposal.design_basis.relative_strength_assessment}</p>
          <p><strong>资源循环：</strong>{proposal.design_basis.resource_loop_assessment}</p>
          <p><strong>输出贡献：</strong>{proposal.design_basis.output_contribution_assessment}</p>
          <p><strong>成长依据：</strong>{proposal.design_basis.growth_assessment}</p>
          <p><strong>命座方向：</strong>{proposal.design_basis.constellation_assessment}</p>
          {proposal.design_basis.balance_risks.length > 0 && <><strong>平衡风险</strong><ul>{proposal.design_basis.balance_risks.map((item) => <li key={item}>{item}</li>)}</ul></>}
          {proposal.design_basis.calculation_limits.length > 0 && <><strong>计算限制</strong><ul>{proposal.design_basis.calculation_limits.map((item) => <li key={item}>{item}</li>)}</ul></>}
        </>
        : <p data-testid="numeric-design-basis-missing">未提供设计依据（此历史提案未保存该字段，系统不会事后补写理由）。</p>}
    </details>}
    {Boolean(proposal.mechanic_decisions?.length) && <MechanicDecisionAmendments items={proposal.mechanic_decisions ?? []} busy={busy} onReview={onDecisionReview} DiffComponent={DiffComponent} />}
    {invalid && <div className="combat-stage-guidance" role="alert">
      <strong>数值方案尚未通过验证；全部参数已保留，当前不能接受。</strong>
      <p>当前数值任务顶部已按根因归组；展开对应技术详情可查看全部原始字段、错误码和解决方式。保存后可免费重新验证，不会调用模型。</p>
    </div>}
    {proposal.redesign_existing && <p role="note">完整数值方案重设计：仅修改你选择接受的参数；其他数值、技能、C1–C6 与机制保持不变。</p>}
    <div className="combat-numeric-proposal-list" role="list" aria-label="数值新旧对比">
      {proposal.numeric.values.map((item) => {
        const notApplicable = proposal.numeric_entry_dispositions?.[item.authoring_id];
        const before = savedValues.find((saved) => saved.authoring_id === item.authoring_id);
        const groupLabel = authoringNumericGroupLabel(item.authoring_id);
        const displayLabel = numericProposalLabel(item, draft);
        const levelRows = item.level_values.length === AUTHORING_SKILL_LEVEL_COUNT
          ? item.level_values
          : [];
        const linkedSkill = Object.entries(draft.skills).find(([slot]) =>
          numericGroupId(item.authoring_id) === slot,
        )?.[1];
        const linkedConstellation = item.authoring_id.match(/^c([1-6])_/i)?.[1];
        const mechanismKind = /(?:^|_)(damage|heal|shield|resource_gain|resource_spend)(?:_|$)/i.exec(item.authoring_id)?.[1]?.toLowerCase();
        const mechanismLabel = mechanismKind ? ({
          damage: "伤害",
          heal: "治疗",
          shield: "护盾",
          resource_gain: "资源获取",
          resource_spend: "资源消耗",
        } as Record<string, string>)[mechanismKind] : null;
        const mechanismExplanation = proposal.mechanism_explanations?.[item.authoring_id];
        const parameterRationale = mechanismExplanation?.design_rationale
          ?? proposal.design_basis?.parameter_rationales.find((rationale) => rationale.authoring_id === item.authoring_id);
        const mechanicContext = linkedSkill
          ? mechanismExplanation?.mechanism || `${linkedSkill.name || groupLabel}${mechanismLabel ? ` · ${mechanismLabel}` : ""}`
          : linkedConstellation
            ? draft.numeric?.constellations.find((entry) => entry.id === `C${linkedConstellation}`)?.effect ?? groupLabel
            : item.label;
        const selected = selectedValues[item.authoring_id] ?? true;

        return <article key={item.authoring_id} className="combat-numeric-proposal-item" data-numeric-id={item.authoring_id} role="listitem">
          <header>
            <div>
              <p className="section-label">{groupLabel}</p>
              <h5>{displayLabel}</h5>
              <p className="combat-numeric-proposal-mechanic">关联机制：{mechanicContext}</p>
              {mechanismExplanation && <section className="combat-numeric-mechanism-explanation" aria-label={`${displayLabel}战斗机制解释`} data-testid="numeric-mechanism-explanation">
                <p><strong>何时生效：</strong>{mechanismExplanation.trigger}</p>
                <p><strong>前置条件：</strong>{mechanismExplanation.condition}</p>
                <p><strong>作用目标：</strong>{mechanismExplanation.target}</p>
                <p><strong>实际效果：</strong>{mechanismExplanation.effect}</p>
                <p><strong>结算方式：</strong>{mechanismExplanation.formula}</p>
                <p><strong>成长来源：</strong>{mechanismExplanation.growth_source}</p>
                <small>{mechanismExplanation.evidence_status === "MECHANIC_PROGRAM_CONSUMER" ? "机制证据：已接受 Mechanic Program 中存在此数值消费者；未据此计算整轮输出。"
                  : mechanismExplanation.evidence_status === "TYPED_SKILL_ACTION" ? "机制证据：已接受的 Typed Skill IR 动作。"
                  : mechanismExplanation.evidence_status === "AUTHORING_TEXT_ONLY" ? "机制证据：仅有创作文本，尚无结构化 Runtime 事件证明。"
                  : mechanismExplanation.evidence_status === "UNRESOLVED" ? "机制证据：目标关联失败，不能依据格式推断。"
                  : mechanismExplanation.evidence}</small>
              </section>}
              {parameterRationale
                ? <details className="combat-numeric-parameter-rationale"><summary>查看此数值的设计依据（待审核假设）</summary>
                  <p><strong>设计目的：</strong>{parameterRationale.purpose}</p>
                  <p><strong>角色定位：</strong>{parameterRationale.role_fit}</p>
                  <p><strong>相对强度：</strong>{parameterRationale.relative_strength}</p>
                  <p><strong>成长依据：</strong>{parameterRationale.growth_basis}</p>
                  <p><strong>循环影响：</strong>{parameterRationale.rotation_impact}</p>
                  <p><strong>平衡风险：</strong>{parameterRationale.balance_risk}</p>
                </details>
                : proposal.design_basis && <small className="combat-numeric-rationale-missing">此参数未提供单项设计依据。</small>}
              {linkedSkill && <details className="combat-numeric-mechanic-detail">
                <summary>查看已保存技能动作文本</summary>
                <div>{linkedSkill.actions.filter(Boolean).map((action, index) => <ActionSummaryComponent key={`${item.authoring_id}-${index}`} action={action} index={index} />)}</div>
              </details>}
            </div>
            <label className="combat-numeric-proposal-select">
              <input
                type="checkbox"
                aria-label={`接受${displayLabel}建议`}
                checked={selected && !notApplicable}
                onChange={(event) => onToggleValue(item.authoring_id, event.target.checked)}
                disabled={busy || Boolean(notApplicable)}
              />
              {selected ? "接受此项" : "保留当前值"}
            </label>
          </header>
          {notApplicable && <p role="status">不适用（已审核）：{notApplicable.reason} 原条目保留在提案审计中。</p>}
          <div className="combat-numeric-proposal-comparison">
            {(() => {
              const isFixedEntry = Boolean(
                mechanismExplanation?.growth_source?.includes("固定值")
                || (
                  item.level_12 === null
                  && item.level_15 === null
                  && levelRows.length === 0
                  && ["seconds", "stacks", "resource_units", "count", "charges"].includes(item.unit)
                ),
              );
              return <>
                <section aria-label={`${displayLabel}当前数值`}>
                  <h6>修改前</h6>
                  <p>{before ? formatNumericPoint(before.value, before.unit) : "未配置"}</p>
                  {before && (isFixedEntry
                    ? <small>固定值 · 1–15 级同值</small>
                    : <small>12 级 {formatNumericPoint(before.level_12 ?? "未配置", before.unit)} · 15 级 {formatNumericPoint(before.level_15 ?? "未配置", before.unit)}</small>)}
                </section>
                <section aria-label={`${displayLabel}AI建议`}>
                  <h6>AI 建议</h6>
                  <label>基础数值<input
                    aria-label={`${displayLabel} AI建议基础数值`}
                    value={item.value}
                    onChange={(event) => onEditValue(item.authoring_id, "value", event.target.value)}
                    disabled={busy || Boolean(notApplicable)}
                  /></label>
                  {isFixedEntry ? (
                    <small>固定机制参数（冷却 / 持续时间 / 资源层数），1–15 级统一使用基础数值。</small>
                  ) : <>
                    <label>12 级锚点<input
                      aria-label={`${displayLabel} AI建议12级锚点`}
                      value={item.level_12 ?? ""}
                      onChange={(event) => onEditValue(item.authoring_id, "level_12", event.target.value)}
                      disabled={busy || Boolean(notApplicable)}
                    /></label>
                    <label>15 级锚点<input
                      aria-label={`${displayLabel} AI建议15级锚点`}
                      value={item.level_15 ?? ""}
                      onChange={(event) => onEditValue(item.authoring_id, "level_15", event.target.value)}
                      disabled={busy || Boolean(notApplicable)}
                    /></label>
                  </>}
                  <small>单位：{presentNumericUnit(item.unit).label} · 与机制关联：{mechanicContext}</small>
                  {invalid && <label>修正单位<input aria-label={`${displayLabel} AI建议单位`} value={item.unit} onChange={(event) => onEditValue(item.authoring_id, "unit", event.target.value)} disabled={busy || Boolean(notApplicable)} /></label>}
                </section>
              </>;
            })()}
          </div>
          {levelRows.length > 0
              ? <details className="combat-numeric-growth-table">
              <summary>查看等级 1–15 成长值（共 15 级）</summary>
              <table aria-label={`${displayLabel}等级成长表`}>
                <thead><tr><th>等级</th><th>数值</th><th>等级</th><th>数值</th><th>等级</th><th>数值</th></tr></thead>
                <tbody>{Array.from({length: 5}, (_, row) => <tr key={row}>
                  {[0, 1, 2].map((column) => {
                    const level = row + column * 5;
                    return [
                      <th key={`level-${level}`} scope="row">{level + 1}</th>,
                      <td key={`value-${level}`}>{formatNumericPoint(levelRows[level], item.unit)}</td>,
                    ];
                  })}
                </tr>)}</tbody>
              </table>
            </details>
            : (mechanismExplanation?.growth_source?.includes("固定值")
              || (item.level_12 === null && item.level_15 === null && ["seconds", "stacks", "resource_units", "count", "charges"].includes(item.unit)))
              ? <p className="combat-stage-guidance">固定值参数：1–15 级均保持基础数值，无需展开成长曲线。</p>
              : <p className="combat-stage-guidance">当前没有展开 1–15 级成长；接受后按已保存的成长规则展开，缺少成长曲线时仍不能定稿。</p>}
        </article>;
      })}
    </div>
    <div className="combat-proposal-actions">
      <button className="button-primary" type="button" disabled={acceptDisabled} onClick={onAccept}>
        接受并保存数值
      </button>
      {invalid && <small>当前有 {proposal.validation_issues?.length ?? 0} 项验证阻断；请先处理并重验。</small>}
      {stale && <small>草稿修订已变化；免费重验后才能接受。</small>}
      {mappingBlocked && <small>仍有参数映射问题；系统不会把未验证的方案写入草稿。</small>}
    </div>
  </section>;
}

export function numericGrowthDiff(before: unknown, after: unknown): string[] {
  return diffNumericLevels(before, after).map((change) => `等级 ${change.level}：${change.before} → ${change.after}`);
}

export function NumericUnitDetail({unit}: {unit: string}) {
  const presentation = presentNumericUnit(unit);
  return presentation.hasUntranslatedMechanics
    ? <details className="combat-numeric-unit-detail"><summary>单位技术值</summary><code>{presentation.technicalText}</code></details>
    : null;
}
