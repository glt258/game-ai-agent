"use client";

import {useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import {AIReviewFeedback, useAIReviewNavigation, type ReviewFeedback} from "../../lib/use-ai-review-navigation";
import type {CharacterCreativeContextStatus, CombatAuthoringDraftListItem, CombatDesignerRosterResponse, CombatMechanicDecision, CombatNumericDesignBasis, CombatNumericMechanismExplanation, CombatNumericOverallAssessment, CombatNumericParameterRationale, CombatSkillKitAiResult, CombatSkillKitDraftRecord, CombatSkillKitEvaluation, CombatSkillKitGenerationRunV2, CombatSkillKitV2, CombatSkillSlotV2, LLMProviderSettingsResponse} from "../../lib/api/types";
import {DiagnosisRepairCenter} from "./DiagnosisRepairCenter";
import {PDFExportDialog} from "../pdf-export/PDFExportDialog";
import {StageBRepairWorkspace} from "./StageBRepairWorkspace";
import {StageCRepairWorkspace} from "./StageCRepairWorkspace";
import {skillLabel, type CurrentDraftValidation, type DiagnosticTarget, type RepairDiagnostic, type RepairCenterStatus} from "./diagnostics";
import {diffAuthoringActions, diffNumericLevels, diffReadableText, groupAuthoringNumbers, numericGroupId, presentActionRef, presentAuthoringAction, presentMechanicFeature, presentNumericUnit, presentStructuredEffect, readConceptSummary, type ActionPresentation, type NumericGroupId} from "./presentation";
import {authoringProviderCallsUsed, deriveGuidedAction, generationProgress, generationProviderCallsUsed} from "./workflow";

const SLOTS: Array<{id: CombatSkillSlotV2; label: string}> = [
  {id: "basic_attack", label: "普通攻击"},
  {id: "passive", label: "被动"},
  {id: "e", label: "E"},
  {id: "q", label: "Q"},
  {id: "support", label: "Support"},
  {id: "r", label: "R"},
];

const PANELS = [
  {id: "kit", label: "技能总览"},
  {id: "skills", label: "技能编辑"},
  {id: "growth", label: "成长与命座"},
  {id: "logic", label: "机制逻辑图"},
  {id: "simulation", label: "配队推演"},
  {id: "evaluation", label: "设计评估"},
] as const;

type Panel = typeof PANELS[number]["id"];
type AiCreationMode = "full" | "continue" | "scoped";
type EditorValidityChange = (editorId: string, invalid: boolean) => void;

type AuthoringDraftSkill = {name: string; description: string; trigger: string; actions: string[]; required_numeric_fields?: string[]; typed_mechanic?: Record<string, unknown> | null; mechanic_binding_fingerprint?: string | null};
type AuthoringNumeric = {schema_version: string; values: Array<{authoring_id: string; target_id?: string | null; target_fingerprint?: string | null; label: string; value: string; unit: string; level_12: string | null; level_15: string | null; level_values: string[]}>; constellations: Array<{id: string; name: string; effect: string; progression_modifiers?: unknown; q_mode_overrides?: unknown[]; target_reassignment_on_invalidation?: boolean; axis_followup?: Record<string, unknown> | null; mechanic_modifiers?: unknown[]; mechanic_binding_fingerprint?: string | null}>; rotations: string[]};
type NumericParameterRationale = CombatNumericParameterRationale;
type NumericDesignBasis = CombatNumericDesignBasis;
type NumericMechanismExplanation = CombatNumericMechanismExplanation;
type NumericOverallAssessment = CombatNumericOverallAssessment;
type AuthoringConstellationProposalItem = {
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
type AuthoringNumericProposal = {
  attempt_id?: string;
  expected_revision: number;
  numeric: AuthoringNumeric;
  target_authoring_id: string | null;
  target_constellation_id: string | null;
  proposal_scope?: "all" | "constellations" | "numbers";
  redesign_existing?: boolean;
  completion_only?: boolean;
  repair_target_id?: string | null;
  repair_source_attempt_id?: string | null;
  provider_call_count?: number;
  reused_existing_proposal?: boolean;
  compatibility_status?: "CURRENT" | "STALE";
  mapping_status?: "MAPPED" | "UNMAPPED" | "UNKNOWN";
  status?: "REVIEW_REQUIRED" | "VALIDATION_FAILED" | "STALE" | "APPLIED" | "RESOLVED" | "REJECTED";
  validation_issues?: NonNullable<CombatSkillKitGenerationRunV2["authoring_numeric_proposal"]>["validation_issues"];
  numeric_draft_saved?: boolean;
  numeric_draft_saved_value_ids?: string[];
  mechanic_decisions?: CombatMechanicDecision[];
  numeric_entry_dispositions?: Record<string, {status: "NOT_APPLICABLE"; reason: string}>;
  next_design_tasks?: string[];
  constellation_items?: AuthoringConstellationProposalItem[];
  constellation_resolutions?: Record<string, "APPLIED" | "KEPT_CURRENT" | "REJECTED">;
  design_basis_status?: "PROVIDED" | "NOT_PROVIDED";
  design_basis?: NumericDesignBasis | null;
  mechanism_explanations?: Record<string, NumericMechanismExplanation>;
  overall_assessment?: NumericOverallAssessment | null;
};
type AuthoringNumericTarget = {
  key: string;
  field_path: string;
  unit: string;
  purpose: string;
  kind: string;
  allowed_units: string[];
  eligible?: boolean;
  required?: boolean;
  growth_policy?: string;
  source_fingerprint?: string;
  skill_slot?: string;
  constellation_id?: string;
  saved_authoring_id?: string;
};
type NumericRepairOption = {
  target: AuthoringNumericTarget;
  sourceAuthoringId?: string;
  label: string;
  detail: string;
};
type NumericValidationIssue = NonNullable<AuthoringNumericProposal["validation_issues"]>[number];
type NumericIssueRoute = {
  path: string;
  step: "skills" | "constellations" | "numbers";
  label?: string;
  stateIndex?: number;
  stateEditorField?: "resource-expiry" | "state-source" | "state-description" | "state-duration";
  stateDurationTargetId?: string;
  skillSlot?: CombatSkillSlotV2;
  constellationId?: string;
  numericId?: string;
  numericField?: string;
  manualNumericTarget?: string;
  actionLabel?: string;
  lineIndex?: number;
};
type ConstellationModification = NonNullable<CombatSkillKitGenerationRunV2["authoring_constellation_modifications"]>[number];

type StateCreationSource = {stateId: string; skillSlot: CombatSkillSlotV2; target: string; action: string};

function stableMechanicId(value: string | undefined): string | null {
  return value && /^[a-z][a-z0-9_]+$/.test(value) ? value : null;
}

function stateDeclarationName(declaration: string): string {
  const parts = declaration.split(" · ");
  return stableMechanicId(parts[0]) ? parts[1] ?? parts[0] : parts[0] ?? "状态定义";
}

function stateDeclarationDescription(declaration: string): string {
  const parts = declaration.split(" · ");
  const start = stableMechanicId(parts[0]) ? 2 : 1;
  return parts.slice(start)
    .filter((part) => !["timed", "non_timed", "persistent", "event_bound"].includes(part)
      && !part.startsWith("过期条件：") && !part.startsWith("确认："))
    .join(" · ");
}

function stateExpiryCondition(declaration: string): string {
  return declaration.split(" · ").find((part) => part.startsWith("过期条件："))?.slice("过期条件：".length).trim() ?? "";
}

function isResourceDeclaration(draft: AuthoringDraftRecord["draft"], declaration: string): boolean {
  if (!declaration.includes("资源")) return false;
  const resources = Array.isArray(draft.core_concept?.resources) ? draft.core_concept.resources : [];
  return resources.some((raw) => {
    const resource = asRecord(raw);
    const name = typeof resource?.name === "string" ? resource.name.trim() : "";
    const resourceId = typeof resource?.resource_id === "string" ? resource.resource_id : "";
    return Boolean((name && declaration.includes(name)) || (resourceId && declaration.includes(resourceId)));
  });
}

function stateCreationSources(draft: AuthoringDraftRecord["draft"]): StateCreationSource[] {
  const targets = new Set(["self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "partner", "team"]);
  const resourceIds = new Set((Array.isArray(draft.core_concept?.resources) ? draft.core_concept.resources : [])
    .map((raw) => asRecord(raw)?.resource_id)
    .filter((id): id is string => typeof id === "string"));
  const sources: StateCreationSource[] = [];
  for (const {id} of SLOTS) {
    if (id === "r" && draft.r_status !== "DEFINED") continue;
    for (const action of draft.skills[id]?.actions ?? []) {
      const parts = action.split(" · ").map((part) => part.trim());
      if (parts[0] !== "state_apply") continue;
      const targetIndex = parts.findIndex((part) => targets.has(part));
      const stateId = targetIndex >= 0 ? stableMechanicId(parts[targetIndex + 1]) : null;
      const target = targetIndex >= 0 ? parts[targetIndex] : "";
      if (!stateId || resourceIds.has(stateId)) continue;
      sources.push({stateId, skillSlot: id, target, action});
    }
  }
  return sources;
}

function numericIssueRoute(issue: NumericValidationIssue, draft: AuthoringDraftRecord["draft"]): NumericIssueRoute | null {
  if (/RUNTIME_GAP|RUNTIME_UNSUPPORTED/.test(issue.rule_code)) return null;
  const path = issue.source_path ?? issue.field_path;
  const stateMatch = /^states\.(\d+)$/.exec(path);
  if (stateMatch) {
    const stateIndex = Number(stateMatch[1]);
    const declaration = draft.states[stateIndex] ?? "";
    return {
      path: "states",
      step: "skills",
      stateIndex,
      stateEditorField: isResourceDeclaration(draft, declaration) ? "resource-expiry" : "state-source",
    };
  }

  if (issue.rule_code === "NUMERIC_STATE_DURATION_REQUIRED") {
    const targetId = issue.authoring_id ?? /(?:numeric\.)?values\.(state_([a-z][a-z0-9_]+)_duration_seconds)(?:\.|$)/.exec(path)?.[1];
    const durationMatch = targetId ? /^state_([a-z][a-z0-9_]+)_duration_seconds$/.exec(targetId) : null;
    if (durationMatch) {
      const stateIndex = draft.states.findIndex((declaration) => stableMechanicId(declaration.split(" · ")[0]) === durationMatch[1]);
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

function numericTargetReadablePurpose(target: AuthoringNumericTarget, draft: AuthoringDraftRecord["draft"]): string {
  const actionMatch = /^skills\.([a-z_]+)\.actions\.(\d+)$/.exec(target.field_path);
  if (actionMatch) {
    const slot = actionMatch[1];
    const action = draft.skills[slot]?.actions[Number(actionMatch[2])];
    if (action) {
      const skillName = draft.skills[slot]?.name || slot;
      return `${skillName} · ${presentAuthoringAction(action).title}`;
    }
  }
  return target.purpose;
}

function numericIssuePresentation(issue: NumericValidationIssue, draft: AuthoringDraftRecord["draft"]) {
  const path = issue.source_path ?? issue.field_path;
  const stateMatch = /^states\.(\d+)$/.exec(path);
  if (!stateMatch && issue.rule_code === "NUMERIC_STATE_DURATION_REQUIRED") {
    const route = numericIssueRoute(issue, draft);
    if (route?.stateIndex !== undefined) {
      const name = stateDeclarationName(draft.states[route.stateIndex] ?? "");
      return {
        title: `${name} · 持续时间`,
        explanation: "该光环已能关联到真实的状态创建动作；当前结束方式按持续时间计时，但缺少用户确定的秒数。",
        resolution: "在对应规则卡填写持续时间（秒）并保存，再免费重新验证。事件结束条件不在此文本编辑器中伪装成可执行规则。",
      };
    }
  }
  if (!stateMatch) return {title: issue.parameter_label, explanation: issue.message, resolution: issue.resolution};

  const declaration = draft.states[Number(stateMatch[1])] ?? "";
  const name = stateDeclarationName(declaration);
  const isResource = isResourceDeclaration(draft, declaration);
  return isResource
    ? {
        title: `${name} · 资源时效`,
        explanation: `${name}在草稿中被描述为资源，同时又标记了定时。需要确认资源是否真的会过期；获取和消耗规则本身不等于过期规则。`,
        resolution: "在对应说明行确认真实的过期条件；如果资源没有时效，移除不适用的定时描述。保存后返回数值方案免费重验。",
      }
    : {
        title: `${name} · 持续时间`,
        explanation: `${name}的效果已有描述，但没有绑定到实际创建它的状态动作，也没有配置由秒数驱动的结束时间。`,
        resolution: "在对应规则卡选择真实的状态创建动作，填写由你决定的持续时间（秒），保存后返回数值方案免费重验。",
      };
}

function numericValuesMatch(left: AuthoringNumeric["values"][number], right: AuthoringNumeric["values"][number]): boolean {
  return left.authoring_id === right.authoring_id
    && left.value === right.value
    && left.unit === right.unit
    && left.level_12 === right.level_12
    && left.level_15 === right.level_15
    && JSON.stringify(left.level_values) === JSON.stringify(right.level_values);
}

function numericDesignTaskRoute(task: string, draft: AuthoringDraftRecord["draft"]): NumericIssueRoute | null {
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

function NumericTaskStatus({proposal, draft, currentRevision, selectedValues, numericEditsPending, savedNumericCount, generationBlockers, busy, onInspectIssue, onInspectDesignTask, onViewValues, onSaveDraft, onSaveAndContinue, onRevalidate, onReject}: {
  proposal: AuthoringNumericProposal | null;
  draft: AuthoringDraftRecord["draft"];
  currentRevision: number;
  selectedValues: Record<string, boolean>;
  numericEditsPending: boolean;
  savedNumericCount: number;
  generationBlockers: string[];
  busy: boolean;
  onInspectIssue: (issue: NumericValidationIssue) => void;
  onInspectDesignTask: (route: NumericIssueRoute, task: string) => void;
  onViewValues: () => void;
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
    else if (savedNumericCount > 0) taskDescription = "可基于当前已保存设计重新生成一份待审方案；现有数值不会提前覆盖。";
    else taskDescription = "数值为空时可直接生成；审核通过前不会写入草稿。";
  }
  const blockedStateIndices = new Set(issues.map((issue) => numericIssueRoute(issue, draft)?.stateIndex).filter((index): index is number => index !== undefined));
  const followupTasks = Array.from(new Set(proposal?.next_design_tasks ?? []))
    .map((task) => ({task, route: numericDesignTaskRoute(task, draft)}))
    .filter((item) => !item.route || item.route.stateIndex === undefined || !blockedStateIndices.has(item.route.stateIndex));

  return <section tabIndex={-1} className="combat-numeric-task-status" aria-label="当前数值任务" data-testid="numeric-task-status" data-blocker-count={issues.length} data-task-state={taskState}>
    <div>
      <p className="section-label">当前任务</p>
      <strong>{taskHeading}</strong>
      <p>{taskDescription}</p>
      {!proposal && generationBlockers.length > 0 && <ul>{generationBlockers.map((blocker) => <li key={blocker}>{blocker}</li>)}</ul>}
      {proposal && invalid && issues.length > 0 && <ol className="combat-numeric-task-issues" aria-label="当前数值阻断项">
        {issues.map((issue, index) => {
          const presentation = numericIssuePresentation(issue, draft);
          const route = numericIssueRoute(issue, draft);
          return <li key={`${issue.field_path}:${index}`}>
            <div><strong>{presentation.title}</strong><p>{presentation.explanation}</p><small>{presentation.resolution}</small></div>
            {route
              ? <button className="button-secondary" type="button" disabled={busy} onClick={() => onInspectIssue(issue)}>{route.actionLabel ?? "前往修改"}</button>
              : issue.requires_design_confirmation
                ? <small>当前没有可安全定位的编辑字段；此项不会被标记为已解决。</small>
                : null}
          </li>;
        })}
      </ol>}
      {proposal && followupTasks.length > 0 && <details className="combat-numeric-followup-tasks">
        <summary>后续设计任务（不计入当前 {issues.length} 项验证阻断）· {followupTasks.length} 项</summary>
        <ul>{followupTasks.map(({task, route}) => <li key={task}>
          <div><strong>{route?.label ?? "玩法定义提示"}</strong><p>{task}</p></div>
          {route
            ? <button className="button-secondary" type="button" disabled={busy} onClick={() => onInspectDesignTask(route, task)}>前往修改</button>
            : <small>当前没有明确对应的可编辑字段；不会计入本次验证阻断。</small>}
        </li>)}</ul>
      </details>}
      {!proposal && generationBlockers.length === 0 && <p>下一步：点击下方「AI 生成完整数值方案」，生成后在此处审核。</p>}
      {proposal && invalid && <p>接受按钮会保持禁用；缺少 AI 设计依据本身不计为机制阻断。</p>}
      {proposal && (proposal.numeric_draft_saved || savedProposalValueCount > 0) && <p data-testid="numeric-saved-draft-status">{proposal.numeric_draft_saved
        ? `待完善数值草稿已保存（${savedProposalValueCount}/${proposal.numeric.values.length} 项已选，完整提案与诊断保存在当前审核记录中）。`
        : `数值草稿已保存（${savedProposalValueCount}/${applicableValues.length} 项与当前提案一致）。`}尚未接受提案或正式定稿；{issues.length > 0 ? `当前仍有 ${issues.length} 项验证阻断。` : "提案校验通过，仍需完成审核或定稿。"}</p>}
    </div>
    {proposal && <div className="combat-numeric-task-actions">
      <button className="button-secondary" type="button" disabled={busy || proposal.numeric.values.length === 0} onClick={onViewValues}>查看并编辑数值方案</button>
      <button className="button-secondary" type="button" disabled={busy || !canSaveDraft} onClick={onSaveDraft}>保存当前数值草稿</button>
      <button className="button-primary" type="button" disabled={busy || !canSaveDraft} onClick={onSaveAndContinue}>保存并进入下一步</button>
      {needsRevalidation && <button className="button-primary" type="button" disabled={busy} onClick={onRevalidate}>免费重新验证</button>}
      <button className="button-secondary" type="button" disabled={busy || proposal.status === "REJECTED" || proposal.status === "APPLIED"} onClick={onReject}>拒绝方案</button>
    </div>}
    {generationBlockers.length > 0 && <ul className="combat-numeric-generation-blockers" role="status" aria-label="数值生成前置条件" data-testid="numeric-generation-blockers">
      {generationBlockers.map((blocker) => <li key={blocker}>{blocker}</li>)}
    </ul>}
  </section>;
}

function ConstellationDiff({label, before, after, nameOnly = false, afterLabel = "AI 修改建议"}: {
  label: string;
  before: {name: string; effect: string} | null;
  after: {name: string; effect: string};
  nameOnly?: boolean;
  afterLabel?: string;
}) {
  return <section className="combat-constellation-diff" aria-label={label}>
    <div><h5>修改前</h5><strong>{before?.name || "尚未命名"}</strong>
      {!nameOnly && <p>{before?.effect || "尚未设计机制"}</p>}
    </div>
    <div><h5>{afterLabel}</h5><strong>{after.name || "尚未命名"}</strong>
      {!nameOnly && <p className={before?.effect !== after.effect ? "combat-diff-changed" : ""}>{after.effect || "尚未设计机制"}</p>}
    </div>
    <small>{nameOnly ? "机制、数值与固定等级提升规则：保持不变。"
      : `${before?.name === after.name ? "名称保持不变；" : "名称已变化；"}未列入本次建议的数值与等级提升规则保持不变。`}</small>
  </section>;
}
const AUTHORING_SKILL_LEVEL_COUNT = 15;

function mergeMissingAuthoringNumeric(current: AuthoringNumeric | null, proposal: AuthoringNumeric): AuthoringNumeric {
  const existing = current ?? {schema_version: proposal.schema_version, values: [], constellations: [], rotations: []};
  const values = new Map(existing.values.map((item) => [item.authoring_id, item]));
  for (const proposed of proposal.values) {
    const saved = values.get(proposed.authoring_id);
    if (!saved) {
      values.set(proposed.authoring_id, proposed);
      continue;
    }
    values.set(proposed.authoring_id, {
      ...saved,
      value: saved.value || proposed.value,
      unit: saved.unit || proposed.unit,
      level_12: saved.level_12 ?? proposed.level_12,
      level_15: saved.level_15 ?? proposed.level_15,
      level_values: saved.level_values.length === AUTHORING_SKILL_LEVEL_COUNT || proposed.level_values.length === 0
        ? saved.level_values
        : proposed.level_values,
    });
  }

  const constellations = new Map(existing.constellations.map((item) => [item.id, item]));
  for (const proposed of proposal.constellations) {
    const saved = constellations.get(proposed.id);
    if (!saved) {
      constellations.set(proposed.id, proposed);
      continue;
    }
    constellations.set(proposed.id, {
      ...saved,
      name: saved.name || proposed.name,
      effect: saved.effect || proposed.effect,
    });
  }

  return {
    schema_version: existing.schema_version,
    values: [...values.values()],
    constellations: [...constellations.values()],
    rotations: existing.rotations.length > 0 ? existing.rotations : proposal.rotations,
  };
}
function numericLabel(id: string, index: number): string {
  const slot = SLOTS.find((item) => id.includes(`_${item.id}_`));
  const type = id.startsWith("damage_") ? "伤害倍率" : id.includes("cooldown") ? "冷却时间" : id.includes("charges") ? "充能" : id.startsWith("resource_") ? "资源参数" : id.startsWith("state_") ? "状态参数" : "设计数值";
  return `${slot?.label ?? "角色"} ${type} ${index + 1}`;
}

type AuthoringProductStep = "role" | "skills" | "constellations" | "numbers" | "review";
type SavedDraftKind = "authoring" | "skillkit";
type SavedDraftSelection = {kind: SavedDraftKind; draftId: string};
type DraftLoadFailure = SavedDraftSelection & {characterId: string | null};

class DraftReadHttpError extends Error {
  constructor(readonly statusCode: number) {
    super(`HTTP ${statusCode}`);
    this.name = "DraftReadHttpError";
  }
}

const AUTHORING_PRODUCT_STEPS: Array<{id: AuthoringProductStep; label: string}> = [
  {id: "role", label: "角色定位与需求"},
  {id: "skills", label: "技能设计"},
  {id: "constellations", label: "六命座"},
  {id: "numbers", label: "数值设计"},
  {id: "review", label: "审核定稿"},
];
const SELECTED_CHARACTER_STORAGE_KEY = "combat-designer:selected-character-id";
const LAST_SAVED_DRAFT_STORAGE_PREFIX = "combat-designer:last-saved-draft:";

function lastSavedDraftStorageKey(characterId: string): string {
  return `${LAST_SAVED_DRAFT_STORAGE_PREFIX}${characterId}`;
}

function readLastSavedDraft(characterId: string): SavedDraftSelection | null {
  try {
    const stored = window.localStorage.getItem(lastSavedDraftStorageKey(characterId));
    if (!stored) return null;
    const value: unknown = JSON.parse(stored);
    if (!value || typeof value !== "object") return null;
    const selection = value as Record<string, unknown>;
    if (
      (selection.kind !== "authoring" && selection.kind !== "skillkit")
      || typeof selection.draftId !== "string"
      || !selection.draftId
    ) return null;
    return {kind: selection.kind, draftId: selection.draftId};
  } catch (error) {
    console.warn(
      "Combat Designer could not restore its last opened draft from browser storage.",
      error instanceof Error ? error.name : "unknown storage error",
    );
    return null;
  }
}

function rememberLastSavedDraft(characterId: string, selection: SavedDraftSelection): void {
  try {
    window.localStorage.setItem(lastSavedDraftStorageKey(characterId), JSON.stringify(selection));
  } catch (error) {
    console.warn(
      "Combat Designer could not remember the last opened draft in browser storage.",
      error instanceof Error ? error.name : "unknown storage error",
    );
  }
}

function missingRememberedDraftSelection(
  characterId: string,
  skillKitDrafts: CombatSkillKitDraftRecord[],
  authoringDrafts: CombatAuthoringDraftListItem[],
): SavedDraftSelection | null {
  const selection = readLastSavedDraft(characterId);
  if (!selection) return null;
  const listed = selection.kind === "authoring"
    ? authoringDrafts.some((item) => item.character_id === characterId && item.draft_id === selection.draftId)
    : skillKitDrafts.some((item) => item.character_id === characterId && item.draft_id === selection.draftId);
  return listed ? null : selection;
}

function newAuthoringRequestId(): string {
  return crypto.randomUUID().replaceAll("-", "");
}

function readRememberedCharacterId(): string | null {
  try {
    return window.localStorage.getItem(SELECTED_CHARACTER_STORAGE_KEY);
  } catch (error) {
    console.warn(
      "Combat Designer could not restore its last selected character from browser storage.",
      error instanceof Error ? error.name : "unknown storage error",
    );
    return null;
  }
}

function rememberSelectedCharacter(characterId: string): void {
  try {
    window.localStorage.setItem(SELECTED_CHARACTER_STORAGE_KEY, characterId);
  } catch (error) {
    console.warn(
      "Combat Designer could not remember the selected character in browser storage.",
      error instanceof Error ? error.name : "unknown storage error",
    );
  }
}

type RecentAuthoringChange = {
  stage: "authoring_skill" | "authoring_numeric" | "authoring_name";
  target_type?: "skill" | "constellation" | "skill_group" | "constellation_group" | null;
  target_id?: string | null;
  target_slot?: string | null;
  target_authoring_id?: string | null;
  target_constellation_id?: string | null;
  proposal_scope?: "all" | "constellations" | "numbers" | null;
  applied_draft_revision: number;
  applied_at?: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown>;
};

const IDENTITY_LABELS: Record<string, Record<string, string>> = {
  element: {kinetic: "动能", heat: "热能", frost: "寒霜", electromagnetic: "电磁", sonic: "声波", interference: "干涉", unresolved: "待确定"},
  combat_profession: {assault: "强袭", breaker: "破势", catalyst: "触媒", coordinator: "协击", amplifier: "增幅", guard: "防护", unresolved: "待确定"},
  team_role: {main_dps: "主输出", sub_dps: "副输出", support: "支援", healer: "治疗", control: "控制", defense: "防护", unresolved: "待确定"},
};

function identityDisplay(field: keyof typeof IDENTITY_LABELS, value: unknown): string {
  const text = typeof value === "string" ? value : "";
  return IDENTITY_LABELS[field][text] ?? (text.includes("_") ? "待确认的既有定位" : text || "待确定");
}

function AuthoringActionSummary({action, index}: {action: string; index: number}) {
  const presentation = presentAuthoringAction(action);
  return <article className="combat-readable-action" data-testid="readable-mechanic">
    <strong>{index + 1}. {presentation.title}</strong>
    {presentation.facts.length > 0 && <ul>{presentation.facts.map((fact) => <li key={fact}>{fact}</li>)}</ul>}
    {presentation.hasUntranslatedMechanics && <p className="combat-mechanic-gap">机制说明不完整；未识别的规则保存在技术详情中，尚未作为已验证效果展示。</p>}
    <details><summary>技术详情</summary><code>{presentation.technicalText || "无"}</code></details>
  </article>;
}

function StructuredEffectSummary({effect, index}: {effect: unknown; index: number}) {
  const presentation: ActionPresentation = presentStructuredEffect(effect);
  return <article className="combat-readable-action" data-testid="readable-mechanic">
    <strong>{index + 1}. {presentation.title}</strong>
    {presentation.facts.length > 0 && <ul>{presentation.facts.map((fact) => <li key={fact}>{fact}</li>)}</ul>}
    {presentation.hasUntranslatedMechanics && <p className="combat-mechanic-gap">效果说明不完整；未识别的字段保存在技术详情中。</p>}
    <details><summary>技术详情</summary><code>{presentation.technicalText || "无"}</code></details>
  </article>;
}

function ConceptRotationRoute({title, steps}: {title: string; steps: string[]}) {
  if (steps.length === 0) return null;
  return <div className="combat-concept-route">
    <span className="combat-concept-route-label">{title}</span>
    <ol>{steps.map((step, index) => <li key={`${step}-${index}`}>{presentActionRef(step)}</li>)}</ol>
  </div>;
}

/**
 * Render the whole Stage A concept: core mechanic and its limit, both rotations,
 * tradeoffs, mechanic features, team synergy and resources.
 *
 * Shared by the authoring editor, the saved-draft review and the design review so
 * all three surfaces read the same saved fields instead of drifting apart.
 */
function AuthoringConceptSummary({concept, missingRuleText = "核心玩法构思尚未保存"}: {concept: unknown; missingRuleText?: string}) {
  const view = readConceptSummary(concept);
  const mechanicFacts: Array<{label: string; value: string}> = [
    {label: "触发", value: view.trigger ?? ""},
    {label: "兑现", value: view.payoff ?? ""},
    {label: "限制", value: view.limitation ?? ""},
  ].filter((fact) => fact.value.length > 0);
  const synergyFacts: Array<{label: string; value: string}> = [
    {label: "触发", value: view.synergyTrigger ?? ""},
    {label: "限制", value: view.synergyLimitation ?? ""},
  ].filter((fact) => fact.value.length > 0);
  const hasSynergy = Boolean(view.synergyEffect || synergyFacts.length > 0 || view.partnerIds.length > 0);
  return <div className="combat-concept-detail">
    {view.name && <p className="combat-concept-name">{view.name}</p>}
    <p>{view.rule ?? missingRuleText}</p>
    {mechanicFacts.length > 0 && <dl className="combat-concept-facts">
      {mechanicFacts.map((fact) => <div key={fact.label}>
        <dt>{fact.label}</dt>
        <dd>{fact.value}</dd>
      </div>)}
    </dl>}
    {view.mechanicFeatures.length > 0 && <div className="combat-concept-features">
      <span className="combat-concept-route-label">机制特征</span>
      <ul>{view.mechanicFeatures.map((feature, index) => {
        const presentation = presentMechanicFeature(feature);
        return <li key={`${feature}-${index}`} data-untranslated={presentation.hasUntranslatedMechanics ? "true" : "false"}>
          {presentation.label}
          {presentation.hasUntranslatedMechanics && <code>{presentation.technicalText}</code>}
        </li>;
      })}</ul>
    </div>}
    <ConceptRotationRoute title="普通循环" steps={view.normalRotation} />
    <ConceptRotationRoute title="进阶循环" steps={view.advancedRotation} />
    {view.designTradeoffs.length > 0 && <div className="combat-concept-tradeoffs">
      <span className="combat-concept-route-label">设计取舍</span>
      <ul>{view.designTradeoffs.map((tradeoff, index) => <li key={`${tradeoff}-${index}`}>{tradeoff}</li>)}</ul>
    </div>}
    {hasSynergy && <div className="combat-concept-synergy">
      {view.synergyEffect && <p>队伍协同：{view.synergyEffect}</p>}
      {synergyFacts.length > 0 && <dl className="combat-concept-facts">
        {synergyFacts.map((fact) => <div key={fact.label}>
          <dt>{fact.label}</dt>
          <dd>{fact.value}</dd>
        </div>)}
      </dl>}
      {view.partnerIds.length > 0 && <p className="combat-concept-partners">指定伙伴：{view.partnerIds.join("、")}</p>}
    </div>}
    {view.resources.length > 0 && <ul className="combat-concept-resources">
      {view.resources.map((resource, index) => <li key={`${resource.name}-${index}`}>{resource.name}：{resource.purpose}</li>)}
    </ul>}
  </div>;
}

function numericUnitLabel(unit: string): string {
  return presentNumericUnit(unit).label;
}

function formatNumericPoint(value: unknown, unit: unknown): string {
  if (value === "固定" || value === "待补充") return value;
  const unitText = typeof unit === "string" ? numericUnitLabel(unit) : "";
  return `${String(value ?? "")}${unitText ? ` ${unitText}` : ""}`;
}

function numericGenerationErrorMessage(error: {message?: string; details?: Record<string, unknown>} | undefined, fallback: string): string {
  const message = error?.message ?? fallback;
  const requirements = error?.details?.missing_requirements;
  if (!Array.isArray(requirements)) return message;
  const readable = requirements.filter((item): item is string => typeof item === "string").slice(0, 8);
  return readable.length > 0 ? `${message} 缺失项：${readable.join("；")}` : message;
}

function authoringNumericGroupLabel(authoringId: string): string {
  const groupId = numericGroupId(authoringId);
  if (groupId === "other") return "状态 / 资源 / 其他机制";
  if (groupId.startsWith("C")) return `${groupId} 命座`;
  return SLOTS.find((slot) => slot.id === groupId)?.label ?? groupId;
}

function numericProposalLabel(item: AuthoringNumeric["values"][number], draft: AuthoringDraftRecord["draft"]): string {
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
  if (id.includes("damage")) return `${group}伤害倍率`;
  if (id.includes("heal")) return `${group}治疗量`;
  if (id.includes("shield")) return `${group}护盾量`;
  const stateMatch = /^state_(.+)_duration_seconds$/.exec(id);
  if (stateMatch) {
    const state = draft.states.find((entry) => entry.startsWith(`${stateMatch[1]} · `));
    return `${state?.split(" · ")[1] ?? stateMatch[1]}持续时间`;
  }
  const resourceMatch = /^resource_(.+)_cap$/.exec(id);
  if (resourceMatch) {
    const core = asRecord(draft.core_concept);
    const resources = Array.isArray(core?.resources) ? core.resources : [];
    const resource = resources.map(asRecord).find((entry) => entry?.resource_id === resourceMatch[1]);
    return `${typeof resource?.name === "string" ? resource.name : resourceMatch[1]}容量上限`;
  }
  return /[a-z]+_[a-z]+/i.test(item.label) ? item.label.replace(/_/g, " ") : item.label;
}

function isTerminalNumericProposalStatus(status: AuthoringNumericProposal["status"]): boolean {
  return status === "APPLIED" || status === "RESOLVED" || status === "REJECTED";
}

function hasReviewableNumericProposalContent(proposal: AuthoringNumericProposal | null | undefined): boolean {
  // Empty failed responses stay auditable, but cannot be reviewed or block a new request.
  return Boolean(proposal && (
    proposal.numeric.values.length > 0
    || proposal.numeric.constellations.length > 0
    || proposal.numeric.rotations.some((rotation) => rotation.trim().length > 0)
    || proposal.mechanic_decisions?.some((decision) => decision.status === "PENDING") === true
  ));
}

function MechanicDecisionAmendments({items, busy, onReview}: {
  items: CombatMechanicDecision[]; busy: boolean;
  onReview: (item: CombatMechanicDecision, action: "APPLY" | "REJECT" | "EDIT" | "RESET", edits?: Record<string, string>) => Promise<boolean>;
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
        <ConstellationDiff afterLabel="推荐修改" label={`${item.id} ${field.label}机制新旧对比`} before={{name: field.label, effect: text(field.before)}} after={{name: field.label, effect: edits[item.id]?.[field.key] ?? text(field.after)}} />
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
        <ConstellationDiff afterLabel="推荐修改" key={field.key} label={`${item.id} 动作规则对比`} before={{name: field.label, effect: text(field.before)}} after={{name: field.label, effect: text(field.after)}} />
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

function NumericProposalReview({
  proposal,
  draft,
  currentRevision,
  busy,
  selectedValues,
  onToggleValue,
  onEditValue,
  onAccept,
  onDecisionReview,
}: {
  proposal: AuthoringNumericProposal;
  draft: AuthoringDraftRecord["draft"];
  currentRevision: number;
  busy: boolean;
  selectedValues: Record<string, boolean>;
  onToggleValue: (authoringId: string, selected: boolean) => void;
  onEditValue: (authoringId: string, field: "value" | "unit" | "level_12" | "level_15", value: string) => void;
  onAccept: () => void;
  onDecisionReview: (item: CombatMechanicDecision, action: "APPLY" | "REJECT" | "EDIT" | "RESET", edits?: Record<string, string>) => Promise<boolean>;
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
        <p className="section-label">数值提案 · 修改范围已保存</p>
        <h4 tabIndex={-1} data-ai-review-heading>数值提案 · 修改范围已保存</h4>
        <p>依据已保存的技能与命座设计。接受一次即可保存所选参数；技能和机制保持不变。</p>
      </div>
    </header>
    <p role="note" data-testid="numeric-proposal-source-version">
      本次提案依据已保存创作草稿修订 {proposal.expected_revision}。未接受的其他技能、命名或命座候选未合并。
    </p>
    {proposal.overall_assessment && proposal.proposal_scope !== "constellations" && <section className="combat-numeric-overall-assessment" aria-label="整套数值方案评价" data-testid="numeric-overall-assessment">
      <h5>整套战斗评价</h5>
      <p>{proposal.overall_assessment.role_summary}</p>
      <p><strong>输出占比与 DPS：</strong>{proposal.overall_assessment.damage_share_status === "NOT_COMPUTABLE" ? "当前无法计算。" : "可在下方查看计算状态。"} {proposal.overall_assessment.damage_share_reason}</p>
      <details>
        <summary>查看职责、资源循环、命座方向、成长观察与缺口</summary>
        <h6>技能职责（来自已保存技能描述）</h6>
        <ul>{proposal.overall_assessment.skill_responsibilities.map((item) => <li key={`${item.slot}-${item.name}`}><strong>{item.slot} · {item.name}：</strong>{item.description}</li>)}</ul>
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
      </details>
    </section>}
    {proposal.proposal_scope !== "constellations" && <section className="combat-numeric-design-basis" aria-label="AI数值设计依据" data-testid="numeric-design-basis">
      <h5>AI 数值设计依据 <small>待审核的设计假设，不代表平衡结论</small></h5>
      {proposal.design_basis
        ? <>
          <p>{proposal.design_basis.summary}</p>
          <details>
            <summary>查看角色定位、资源循环、成长依据与平衡风险</summary>
            <p><strong>角色定位：</strong>{proposal.design_basis.role_assessment}</p>
            <p><strong>相对强度：</strong>{proposal.design_basis.relative_strength_assessment}</p>
            <p><strong>资源循环：</strong>{proposal.design_basis.resource_loop_assessment}</p>
            <p><strong>输出贡献：</strong>{proposal.design_basis.output_contribution_assessment}</p>
            <p><strong>成长依据：</strong>{proposal.design_basis.growth_assessment}</p>
            <p><strong>命座方向：</strong>{proposal.design_basis.constellation_assessment}</p>
            {proposal.design_basis.balance_risks.length > 0 && <><strong>平衡风险</strong><ul>{proposal.design_basis.balance_risks.map((item) => <li key={item}>{item}</li>)}</ul></>}
            {proposal.design_basis.calculation_limits.length > 0 && <><strong>计算限制</strong><ul>{proposal.design_basis.calculation_limits.map((item) => <li key={item}>{item}</li>)}</ul></>}
          </details>
        </>
        : <p data-testid="numeric-design-basis-missing">未提供设计依据（此历史提案未保存该字段，系统不会事后补写理由）。</p>}
    </section>}
    {Boolean(proposal.mechanic_decisions?.length) && <MechanicDecisionAmendments items={proposal.mechanic_decisions ?? []} busy={busy} onReview={onDecisionReview} />}
    {invalid && <div className="combat-stage-guidance" role="alert">
      <strong>数值方案尚未通过验证；全部参数已保留，当前不能接受。</strong>
      <details><summary>查看字段级验证详情</summary>
        <table className="combat-numeric-issues" aria-label="数值提案具体问题"><thead><tr><th>参数</th><th>具体问题</th><th>解决方式</th></tr></thead><tbody>
          {proposal.validation_issues?.map((issue, index) => <tr key={`${issue.field_path}:${index}`}>
            <td>{issue.parameter_label}</td><td>{issue.message}{Boolean(issue.allowed_units?.length) && !issue.requires_design_confirmation && <small>合法单位：{Array.from(new Set(issue.allowed_units?.map((unit) => presentNumericUnit(unit).label))).join("、")}</small>}<details><summary>技术诊断</summary><small>{issue.rule_code} · {issue.source_path ?? issue.field_path}</small></details></td>
            <td>{issue.resolution}</td>
          </tr>)}
        </tbody></table>
      </details>
      <p>修正并保存草稿后，在本面板点击免费重新验证；不会调用模型。</p>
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
                <div>{linkedSkill.actions.filter(Boolean).map((action, index) => <AuthoringActionSummary key={`${item.authoring_id}-${index}`} action={action} index={index} />)}</div>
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
              <section aria-label={`${displayLabel}当前数值`}>
              <h6>修改前</h6>
              <p>{before ? formatNumericPoint(before.value, before.unit) : "未配置"}</p>
              {before && <small>12 级 {formatNumericPoint(before.level_12 ?? "未配置", before.unit)} · 15 级 {formatNumericPoint(before.level_15 ?? "未配置", before.unit)}</small>}
            </section>
              <section aria-label={`${displayLabel}AI建议`}>
              <h6>AI 建议</h6>
              <label>基础数值<input
                aria-label={`${displayLabel} AI建议基础数值`}
                value={item.value}
                onChange={(event) => onEditValue(item.authoring_id, "value", event.target.value)}
                disabled={busy || Boolean(notApplicable)}
              /></label>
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
              <small>单位：{presentNumericUnit(item.unit).label} · 与机制关联：{mechanicContext}</small>
              {invalid && <label>修正单位<input aria-label={`${displayLabel} AI建议单位`} value={item.unit} onChange={(event) => onEditValue(item.authoring_id, "unit", event.target.value)} disabled={busy || Boolean(notApplicable)} /></label>}
            </section>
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

function numericGrowthDiff(before: unknown, after: unknown): string[] {
  return diffNumericLevels(before, after).map((change) => `等级 ${change.level}：${change.before} → ${change.after}`);
}

function NumericUnitDetail({unit}: {unit: string}) {
  const presentation = presentNumericUnit(unit);
  return presentation.hasUntranslatedMechanics
    ? <details className="combat-numeric-unit-detail"><summary>单位技术值</summary><code>{presentation.technicalText}</code></details>
    : null;
}

function ReadableActionDiff({before, after}: {before: string[]; after: string[]}) {
  const changes = diffAuthoringActions(before, after);
  return <div className="combat-readable-action-diff">
    {changes.map((change, index) => <article key={`${change.kind}-${index}`} data-change-kind={change.kind}>
      <strong>{change.kind === "changed" ? "动作已修改" : change.kind === "removed" ? "已移除动作" : change.kind === "added" ? "新增动作" : "动作未变化"}</strong>
      {change.before && <div><span>修改前</span><AuthoringActionSummary action={change.before} index={change.index} /></div>}
      {change.after && <div><span>{change.kind === "unchanged" ? "保持内容" : "修改后"}</span><AuthoringActionSummary action={change.after} index={change.index} /></div>}
    </article>)}
    {!changes.length && <p>没有技能动作。</p>}
  </div>;
}

function RecentAuthoringChangeNotice({change, slot}: {change: RecentAuthoringChange | null | undefined; slot?: string}) {
  if (!change || change.stage !== "authoring_skill" || (slot && change.target_slot !== slot)) return null;
  const before = change.before as Partial<AuthoringDraftSkill> | null;
  const after = change.after as Partial<AuthoringDraftSkill>;
  return <section className="combat-recent-change" aria-label="最近已应用的 AI 修改" data-testid="recent-applied-change">
    <strong>最近已应用的 AI 修改 · 修订 {change.applied_draft_revision}</strong>
    <div className="combat-ai-scope-diff combat-repair-field-diff">
      {(["name", "description", "trigger"] as const).map((field) => {
        const oldValue = String(before?.[field] ?? "");
        const newValue = String(after[field] ?? "");
        return <article key={field} data-changed={oldValue !== newValue}>
          <strong>{field === "name" ? "技能名称" : field === "description" ? "技能说明" : "触发条件"}{oldValue !== newValue ? " · 已修改" : " · 未变化"}</strong>
          <div><span>修改前</span><p>{oldValue || "未填写"}</p></div>
          <div><span>修改后</span><p>{newValue || "未填写"}</p></div>
          {oldValue !== newValue && <p className="combat-inline-text-diff">{diffReadableText(oldValue, newValue).map((part, index) => part.kind === "removed"
            ? <del key={index}>{part.text}</del>
            : part.kind === "added" ? <ins key={index}>{part.text}</ins> : <span key={index}>{part.text}</span>)}</p>}
        </article>;
      })}
    </div>
    <ReadableActionDiff before={Array.isArray(before?.actions) ? before.actions : []} after={Array.isArray(after.actions) ? after.actions : []} />
  </section>;
}

function RecentAuthoringNameNotice({
  change,
  targetType,
  targetId,
}: {
  change: RecentAuthoringChange | null | undefined;
  targetType: "skill" | "constellation";
  targetId: string;
}) {
  if (!change || change.stage !== "authoring_name" || change.target_id !== targetId || change.target_type !== targetType) return null;
  const beforeName = String(change.before?.name ?? "");
  const afterName = String(change.after.name ?? "");
  return <section className="combat-recent-change" aria-label="最近已保存的 AI 名称修改" data-testid="recent-applied-name-change">
    <strong>名称已保存 · 修订 {change.applied_draft_revision}</strong>
    <p><del>{beforeName || "未命名"}</del> → <ins>{afterName}</ins></p>
  </section>;
}

function RecentNumericChangeNotice({change, authoringId, constellationId}: {
  change: RecentAuthoringChange | null | undefined;
  authoringId?: string;
  constellationId?: string;
}) {
  if (!change || change.stage !== "authoring_numeric") return null;
  const before = change.before as {values?: Array<Record<string, unknown>>; constellations?: Array<Record<string, unknown>>} | null;
  const after = change.after as {values?: Array<Record<string, unknown>>; constellations?: Array<Record<string, unknown>>};
  const numericId = authoringId ?? change.target_authoring_id;
  const constellation = constellationId ?? change.target_constellation_id;
  const oldValue = numericId ? before?.values?.find((item) => item.authoring_id === numericId) : undefined;
  const newValue = numericId ? after.values?.find((item) => item.authoring_id === numericId) : undefined;
  const oldConstellation = constellation ? before?.constellations?.find((item) => item.id === constellation) : undefined;
  const newConstellation = constellation ? after.constellations?.find((item) => item.id === constellation) : undefined;
  if (numericId && !oldValue && !newValue) return null;
  if (constellation && !oldConstellation && !newConstellation) return null;
  const changedLevels = oldValue && newValue
    ? numericGrowthDiff(oldValue.level_values, newValue.level_values)
    : [];
  return <section className="combat-recent-change" aria-label="最近已应用的 AI 修改" data-testid="recent-applied-change">
    <strong>最近已应用的 AI 修改 · 修订 {change.applied_draft_revision}</strong>
    {numericId && <div className="combat-ai-scope-diff combat-repair-field-diff">
      <article data-changed={JSON.stringify(oldValue) !== JSON.stringify(newValue)}>
        <strong>{String(newValue?.label ?? oldValue?.label ?? "数值参数")}{JSON.stringify(oldValue) !== JSON.stringify(newValue) ? " · 已修改" : " · 未变化"}</strong>
        <div><span>修改前</span><p>{oldValue ? `${formatNumericPoint(oldValue.value, oldValue.unit)} · 12 级 ${formatNumericPoint(oldValue.level_12 ?? "固定", oldValue.unit)} · 15 级 ${formatNumericPoint(oldValue.level_15 ?? "固定", oldValue.unit)}` : before ? "新增参数" : "历史修改已应用；修改前数据未留存。"}</p></div>
        <div><span>修改后</span><p>{newValue ? `${formatNumericPoint(newValue.value, newValue.unit)} · 12 级 ${formatNumericPoint(newValue.level_12 ?? "固定", newValue.unit)} · 15 级 ${formatNumericPoint(newValue.level_15 ?? "固定", newValue.unit)}` : "参数已移除"}</p></div>
        {newValue && <NumericUnitDetail unit={String(newValue.unit ?? "")} />}
        {changedLevels.length > 0 && <ul className="combat-numeric-level-diff">{changedLevels.map((line) => <li key={line}>{line}</li>)}</ul>}
      </article>
    </div>}
    {constellation && <div className="combat-ai-scope-diff combat-repair-field-diff">
      <article data-changed={JSON.stringify(oldConstellation) !== JSON.stringify(newConstellation)}>
        <strong>{constellation} · {String(newConstellation?.name ?? oldConstellation?.name ?? "命座效果")}{JSON.stringify(oldConstellation) !== JSON.stringify(newConstellation) ? " · 已修改" : " · 未变化"}</strong>
        <div><span>修改前</span><p>{oldConstellation ? `${String(oldConstellation.name ?? "")}：${String(oldConstellation.effect ?? "")}` : before ? "新增命座效果" : "历史修改已应用；修改前数据未留存。"}</p></div>
        <div><span>修改后</span><p>{newConstellation ? `${String(newConstellation.name ?? "")}：${String(newConstellation.effect ?? "")}` : "命座效果已移除"}</p></div>
      </article>
    </div>}
    {!numericId && !constellation && <p>最近一次数值提案已应用；该提案未限定到单个参数。</p>}
  </section>;
}

const REQUIRED_AUTHORING_CONSTELLATION_IDS = ["C1", "C2", "C3", "C4", "C5", "C6"] as const;

function derivedAuthoringProductStep(record: AuthoringDraftRecord | null): AuthoringProductStep {
  if (!record) return "skills";
  if (record.creative_finalized) return "review";
  if (record.validation.issues.some((issue) => issue.rule_code.startsWith("C3_FIXED_"))) return "constellations";
  const plan = record.completion_plan;
  if ((plan?.missing_skill_slots.length ?? record.missing_slots.length) > 0) return "skills";
  if (authoringNeedsConstellations(record)) return "constellations";
  if (authoringNeedsNumericValues(record)) return "numbers";
  return "review";
}

function authoringConstellations(draft: AuthoringDraftRecord["draft"]): AuthoringNumeric["constellations"] {
  if (draft.numeric) return draft.numeric.constellations;
  const raw = draft.stage_c_proposal?.constellations;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((value, index) => {
    const item = asRecord(value);
    if (!item) return [];
    return [{
      id: typeof item.id === "string" ? item.id : `C${index + 1}`,
      name: typeof item.name === "string" ? item.name : "",
      effect: typeof item.effect === "string" ? item.effect : "",
    }];
  });
}

function authoringNeedsConstellations(record: AuthoringDraftRecord): boolean {
  const planned = record.completion_plan?.needs_constellations;
  if (typeof planned === "boolean") return planned;
  const constellations = authoringConstellations(record.draft);
  return !REQUIRED_AUTHORING_CONSTELLATION_IDS.every((id) => {
    const item = constellations.find((entry) => entry.id === id);
    return Boolean(item?.name.trim() && item.effect.trim());
  });
}

function authoringNeedsNumericValues(record: AuthoringDraftRecord): boolean {
  const planned = record.completion_plan?.needs_numeric_values;
  if (typeof planned === "boolean") return planned;
  const savedValues = record.draft.numeric?.values.length ?? 0;
  const legacyValues = Object.keys(asRecord(record.draft.stage_c_proposal?.values) ?? {}).length;
  return savedValues === 0 && legacyValues === 0;
}

type AuthoringDraftRecord = {
  draft_id: string;
  revision: number;
  linked_generation_run?: CombatSkillKitGenerationRunV2 | null;
  draft_status: "PARTIAL_DRAFT" | "COMPLETE_DRAFT";
  product_status: "NEEDS_AI_COMPLETION" | "COMPLETE_DRAFT";
  mechanism_status: string;
  creative_status?: "DRAFT" | "FINALIZED";
  creative_finalized?: boolean;
  canon_publication_status?: "NOT_PUBLISHED" | "RUNTIME_KIT_WRITTEN" | "HISTORICAL_AUTHORING_RECORD";
  runtime_status?: "NOT_FINALIZED" | "NOT_COMPILED" | "COMPILED_NOT_VERIFIED" | "RUNTIME_GAP" | "VERIFIED" | "STALE";
  runtime_gaps?: Array<{field_path: string; rule_code: string; message: string}>;
  runtime_gap_digest?: string | null;
  runtime_candidate?: {
    draft_id: string;
    revision: number;
    review_state: string;
    status: "COMPILED_NOT_VERIFIED" | "RUNTIME_GAP" | "VERIFIED" | "STALE";
    design_id: string | null;
    source_authoring_revision: number | null;
    content_digest: string | null;
    mechanism_verification: Record<string, unknown>;
  } | null;
  typed_mechanic_sync?: {skills: Record<string, "CURRENT" | "MISSING" | "NEEDS_REVIEW">; states: "CURRENT" | "MISSING" | "NEEDS_REVIEW"; generic_program: "CURRENT" | "MISSING" | "NEEDS_REVIEW"; approved_mechanic_decisions_persisted: boolean};
  canon_finalized?: boolean;
  current_formal_combat_design?: CombatSkillKitV2 | null;
  formal_design_read_error?: string | null;
  source_compatibility?: {
    status: "MATCH" | "PROFILE_EXTENDED" | "SOURCE_VERSION_CHANGED" | "PROFILE_CONFLICT" | "UNVERIFIABLE";
    editor_available: boolean;
    can_reassociate: boolean;
    changed_fields: Array<{field_path: string; change_kind: "ADDED" | "REMOVED" | "CHANGED"}>;
    unverified_current_fields: string[];
    run_source_matches_current: boolean;
    draft_source_matches_current: boolean;
    formal_design_association: "THIS_DRAFT" | "ANOTHER_DRAFT" | "NO_FORMAL_DESIGN" | "UNAVAILABLE";
    formal_design_id: string | null;
    formal_design_source_draft_id: string | null;
    formal_design_source_revision: number | null;
  };
  missing_slots: string[];
  completion_plan?: {missing_core_concept: boolean; missing_skill_slots: string[]; needs_constellations?: boolean; needs_numeric_values?: boolean; needs_numeric?: boolean};
  numeric_target_catalog?: {
    catalog_digest: string;
    targets: AuthoringNumericTarget[];
    unresolved_targets: AuthoringNumericTarget[];
    gaps: Array<{field_path: string; target_id?: string; rule_code: string; message: string; blocking_numeric?: boolean}>;
  };
  validation: CurrentDraftValidation;
  draft: {schema_version: string; run_id: string; source_artifact_id: string | null; character_name: string; creative_brief?: string; combat_identity: Record<string, unknown>; core_concept: Record<string, unknown> | null; skills: Record<string, AuthoringDraftSkill>; mechanism_notes: string[]; states: string[]; typed_states?: unknown[] | null; typed_states_binding_fingerprint?: string | null; typed_mechanic_program?: Record<string, unknown> | null; typed_mechanic_source_fingerprint?: string | null; approved_mechanic_decisions?: Record<string, Record<string, unknown>>; mechanism_gap: boolean; r_status: string; numeric: AuthoringNumeric | null; stage_c_proposal: Record<string, unknown> | null; standard_growth_curve: Record<string, unknown> | null; skill_growth_curves: Record<string, Record<string, string[]>>; finalization?: {status: "IN_PROGRESS" | "FINALIZED"; finalized_at: string | null; finalized_revision: number | null; source_revision?: number | null; design_id?: string | null; content_version?: number | null; content_digest?: string | null; runtime_gap_acknowledgement_digest?: string | null} | null};
};

function runtimeStatusLabel(status: AuthoringDraftRecord["runtime_status"]): string {
  switch (status) {
    case "NOT_FINALIZED": return "尚未创作定稿";
    case "NOT_COMPILED": return "尚未编译或验证";
    case "COMPILED_NOT_VERIFIED": return "候选已编译，尚未验证";
    case "RUNTIME_GAP": return "Runtime 存在缺口";
    case "VERIFIED": return "Runtime 已验证";
    case "STALE": return "编译候选来源已过期";
    default: return "尚未编译或验证";
  }
}

function canonPublicationLabel(status: AuthoringDraftRecord["canon_publication_status"]): string {
  if (status === "RUNTIME_KIT_WRITTEN") return "可执行 SkillKit 已写回正式 Canon";
  if (status === "HISTORICAL_AUTHORING_RECORD") return "Canon 保留历史创作记录";
  return "尚未发布到正式 Canon";
}

function SavedAuthoringDraftEditor({
  record,
  onSaved,
  onOpenRuntimeDraft,
}: {
  record: AuthoringDraftRecord;
  onSaved: (saved: AuthoringDraftRecord) => void;
  onOpenRuntimeDraft?: (draftId: string) => void;
}) {
  const [draft, setDraft] = useState(() => record.draft);
  const [revision, setRevision] = useState(record.revision);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [compiling, setCompiling] = useState(false);
  const runtimeGapAcceptanceKey = record
    ? `${record.draft_id}:${record.revision}:${record.runtime_gap_digest ?? ""}`
    : null;
  const [acceptedRuntimeGapKey, setAcceptedRuntimeGapKey] = useState<string | null>(null);
  const acceptRuntimeGaps = runtimeGapAcceptanceKey !== null
    && acceptedRuntimeGapKey === runtimeGapAcceptanceKey;
  const setAcceptRuntimeGaps = (accepted: boolean) => {
    setAcceptedRuntimeGapKey(accepted ? runtimeGapAcceptanceKey : null);
  };
  const [message, setMessage] = useState("");
  const [confirmedMechanicTextSlots, setConfirmedMechanicTextSlots] = useState<string[]>([]);
  const [confirmStatesAsWording, setConfirmStatesAsWording] = useState(false);

  const updateSkill = (
    slot: CombatSkillSlotV2,
    field: "name" | "description" | "trigger" | "actions",
    value: string,
  ) => {
    if (field === "trigger" || field === "actions") {
      setConfirmedMechanicTextSlots((current) => current.filter((item) => item !== slot));
    }
    setDraft((current) => {
      const existing = current.skills[slot] ?? {name: "", description: "", trigger: "", actions: []};
      const updatedSkill: AuthoringDraftSkill = field === "actions"
        ? {...existing, actions: value.split("\n")}
        : {...existing, [field]: value};
      const next = {
        ...current,
        skills: {...current.skills, [slot]: updatedSkill},
      };
      if (slot === "r") {
        const complete = Boolean(
          updatedSkill.name.trim()
          && updatedSkill.description.trim()
          && updatedSkill.trigger.trim()
          && updatedSkill.actions.some((action) => action.trim()),
        );
        next.r_status = complete
          ? "DEFINED"
          : current.r_status === "NO_SKILL" ? "NO_SKILL" : "UNKNOWN";
      }
      return next;
    });
    setDirty(true);
    setMessage("");
  };

  const save = async () => {
    setSaving(true);
    setMessage("");
    try {
      const response = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`,
        {
          method: "PUT",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            expected_revision: revision,
            draft,
            confirm_mechanic_text_slots: confirmedMechanicTextSlots.filter((slot) => {
              const before = record.draft.skills[slot];
              const after = draft.skills[slot];
              return Boolean(before && after && (
                before.trigger !== after.trigger
                || JSON.stringify(before.actions) !== JSON.stringify(after.actions)
              ));
            }),
          }),
        },
      );
      if (!response.ok) {
        setMessage(response.status === 409
          ? "草稿修订已变化；当前输入仍保留，请重新载入后再保存。"
          : `保存失败（HTTP ${response.status}）；当前输入仍保留。`);
        return;
      }
      const saved = await response.json() as AuthoringDraftRecord;
      setDraft(saved.draft);
      setRevision(saved.revision);
      setDirty(false);
      setConfirmedMechanicTextSlots([]);
      setMessage(`已保存原草稿 · 修订 ${saved.revision}`);
      onSaved(saved);
    } catch {
      setMessage("保存创作草稿时连接失败；当前输入仍保留。请检查服务后重试。");
    } finally {
      setSaving(false);
    }
  };

  const finalizeCreativeDesign = async () => {
    setFinalizing(true);
    setMessage("");
    try {
      const response = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}/finalize`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({expected_revision: revision, accept_runtime_gaps: acceptRuntimeGaps}),
        },
      );
      const body = await response.json().catch(() => null) as AuthoringDraftRecord | {error?: {message?: string}} | null;
      if (!response.ok) {
        setMessage((body as {error?: {message?: string}} | null)?.error?.message ?? `创作定稿失败（HTTP ${response.status}）；草稿保持不变。`);
        return;
      }
      const finalized = body as AuthoringDraftRecord;
      setRevision(finalized.revision);
      setDirty(false);
      setAcceptRuntimeGaps(false);
      setMessage("创作已定稿并保存在 Authoring Draft；Canon 和 Runtime 状态未被改写。");
      onSaved(finalized);
    } catch {
      setMessage("创作定稿请求失败；草稿保持不变。请检查服务后重试。");
    } finally {
      setFinalizing(false);
    }
  };

  const compileRuntimeCandidate = async () => {
    setCompiling(true);
    setMessage("");
    try {
      const response = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}/compile`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({expected_revision: revision}),
        },
      );
      const body = await response.json().catch(() => null) as {runtime_draft?: {draft_id?: string}} | {error?: {message?: string}} | null;
      if (!response.ok) {
        setMessage((body as {error?: {message?: string}} | null)?.error?.message ?? `Runtime 编译失败（HTTP ${response.status}）；创作定稿保持不变。`);
        return;
      }
      const refreshed = await fetch(`/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`);
      if (refreshed.ok) {
        const updated = await refreshed.json() as AuthoringDraftRecord;
        setRevision(updated.revision);
        onSaved(updated);
      }
      const runtimeDraftId = (body as {runtime_draft?: {draft_id?: string}}).runtime_draft?.draft_id;
      setMessage(runtimeDraftId
        ? `已编译 Runtime 候选 ${runtimeDraftId}；尚未执行验证，也未写入 Canon。`
        : "Runtime 候选已编译；尚未执行验证，也未写入 Canon。");
    } catch {
      setMessage("Runtime 编译请求失败；创作定稿和原 Canon 保持不变。请检查服务后重试。");
    } finally {
      setCompiling(false);
    }
  };

  const coreConcept = draft.core_concept;

  return <section className="combat-authoring-draft" aria-label="已保存创作草稿" data-draft-id={record.draft_id}>
    <header className="combat-authoring-header">
      <div>
        <p className="section-label">已保存创作草稿</p>
        <h2>{draft.character_name || "未命名角色"} · 修订 {revision}</h2>
        <small>Draft ID：{record.draft_id}</small>
      </div>
      <span>R 状态：{draft.r_status}</span>
    </header>
    <section className="combat-creative-runtime-status" aria-label="创作定稿与 Runtime 状态">
      <strong>{record.creative_finalized ? "创作已定稿" : dirty ? "草稿有未保存修改" : "草稿已保存"}</strong>
      <p>Studio 创作状态与 Runtime：{runtimeStatusLabel(record.runtime_status)}。</p>
      <p aria-label="Canon 发布状态">{canonPublicationLabel(record.canon_publication_status)}</p>
      {record.runtime_gaps && record.runtime_gaps.length > 0 && <details>
        <summary>Runtime 缺口（{record.runtime_gaps.length}）</summary>
        <ul>{record.runtime_gaps.map((gap) => <li key={`${gap.rule_code}:${gap.field_path}`}>{gap.message}</li>)}</ul>
      </details>}
      {!record.creative_finalized && record.runtime_gaps && record.runtime_gaps.length > 0 && <label>
        <input type="checkbox" checked={acceptRuntimeGaps} disabled={saving || finalizing} onChange={(event) => setAcceptRuntimeGaps(event.target.checked)} />
        我接受以上 Runtime 缺口作为实现阶段待办；这不代表机制已执行或验证通过
      </label>}
      {!record.creative_finalized && <button className="button-primary" type="button" disabled={saving || finalizing || compiling || dirty || record.validation.status !== "PASSED" || Boolean(record.runtime_gaps?.length && !acceptRuntimeGaps)} onClick={() => void finalizeCreativeDesign()}>
        {finalizing ? "正在保存创作定稿…" : "确认创作定稿"}
      </button>}
      {record.creative_finalized && <button className="button-secondary" type="button" disabled={compiling || dirty} onClick={() => void compileRuntimeCandidate()}>
        {compiling ? "正在编译 Runtime 候选…" : record.runtime_candidate ? "重新编译 Runtime 候选" : "编译为 Runtime 候选"}
      </button>}
      {record.runtime_candidate && <button className="button-secondary" type="button" disabled={!onOpenRuntimeDraft || dirty} onClick={() => onOpenRuntimeDraft?.(record.runtime_candidate!.draft_id)}>
        打开 Runtime 验证 · {record.runtime_candidate.draft_id}
      </button>}
    </section>
    <section className="combat-review-concept" aria-label="保存的核心玩法">
      <h3>核心玩法</h3>
      <AuthoringConceptSummary concept={coreConcept} />
      <details>
        <summary>人物定位</summary>
        <p>{identityDisplay("element", draft.combat_identity.element)} · {identityDisplay("combat_profession", draft.combat_identity.combat_profession)} · {identityDisplay("team_role", draft.combat_identity.team_role)}</p>
      </details>
    </section>
    <section aria-label="保存的状态定义">
      <h3>状态 · {draft.states.length} 项</h3>
      {draft.states.length > 0
        ? <ul>{draft.states.map((state, index) => <li key={`${state}-${index}`}>{state}</li>)}</ul>
        : <p>没有已保存的状态定义。</p>}
    </section>
    <section aria-label="编辑保存的技能">
      <h3>技能编辑</h3>
      <div className="combat-authoring-skills">
        {SLOTS.map(({id, label}) => {
          const skill = draft.skills[id] ?? {name: "", description: "", trigger: "", actions: []};
          const prior = record.draft.skills[id];
          const mechanicTextChanged = Boolean(prior && (
            prior.trigger !== skill.trigger
            || JSON.stringify(prior.actions) !== JSON.stringify(skill.actions)
          ));
          return <fieldset key={id} className="combat-authoring-skill-editor">
            <legend>{label}{id === "r" ? ` · ${draft.r_status}` : ""}</legend>
            <label>技能名称<input aria-label={`${label}创作名称`} value={skill.name} onChange={(event) => updateSkill(id, "name", event.target.value)} /></label>
            <label>技能说明<textarea aria-label={`${label}创作描述`} value={skill.description} onChange={(event) => updateSkill(id, "description", event.target.value)} /></label>
            <label>触发条件<textarea aria-label={`${label}创作触发`} value={skill.trigger} onChange={(event) => updateSkill(id, "trigger", event.target.value)} /></label>
            <label>机制与效果（每行一项）<textarea aria-label={`${label}创作动作`} value={skill.actions.join("\n")} onChange={(event) => updateSkill(id, "actions", event.target.value)} /></label>
            {skill.typed_mechanic && <label><input
              type="checkbox"
              checked={confirmedMechanicTextSlots.includes(id)}
              disabled={saving || !mechanicTextChanged}
              onChange={(event) => setConfirmedMechanicTextSlots((current) => event.target.checked
                ? [...new Set([...current, id])]
                : current.filter((slot) => slot !== id))}
            />确认触发条件／动作仅为措辞调整，保留现有结构化机制</label>}
          </fieldset>;
        })}
      </div>
    </section>
    <footer className="combat-authoring-footer">
      <span>{dirty ? `修订 ${revision} · 有未保存修改` : `修订 ${revision} · 已保存`}</span>
      <button className="button-primary" type="button" disabled={saving || !dirty} onClick={() => void save()}>
        {saving ? "正在保存…" : "保存原创作草稿"}
      </button>
    </footer>
    {message && <p role={message.includes("失败") || message.includes("变化") ? "alert" : "status"}>{message}</p>}
  </section>;
}

type AuthoringNameProposal = NonNullable<CombatSkillKitGenerationRunV2["authoring_name_proposals"]>[number];
type AuthoringNameCandidate = AuthoringNameProposal["proposal"]["items"][number]["candidates"][number];

function nameCandidateAvailable(proposal: AuthoringNameProposal, candidate: AuthoringNameCandidate): boolean {
  const skillName = proposal.target_type === "skill" || proposal.target_type === "skill_group";
  return skillName ? candidate.eligibility === "AVAILABLE" : candidate.eligibility !== "INVALIDATED";
}

function constellationNameProposalForTarget(
  run: CombatSkillKitGenerationRunV2,
  targetId: string,
): AuthoringNameProposal | null {
  const proposals = run.authoring_name_proposals ?? [];
  return proposals.find((proposal) => proposal.target_type === "constellation_group"
    && proposal.proposal.items.some((item) => item.target_id === targetId))
    ?? proposals.find((proposal) => proposal.target_type === "constellation" && proposal.target_id === targetId)
    ?? null;
}

function hasAppliedConstellationName(
  run: CombatSkillKitGenerationRunV2,
  targetId: string,
  name: string,
  sourceAttemptId: string | null,
): boolean {
  if (!sourceAttemptId) return false;
  return (run.authoring_name_proposals ?? []).some((proposal) => {
    if (proposal.applied_names[targetId] !== name) return false;
    return proposal.target_type === "constellation_group"
      ? proposal.constellation_source_attempt_ids?.[targetId] === sourceAttemptId
      : proposal.target_type === "constellation"
        && proposal.target_id === targetId
        && proposal.source_constellation_proposal_attempt_id === sourceAttemptId;
  });
}

type RepairRequest = {id: string; issueId: string; slot: CombatSkillSlotV2; fieldPath: string | null; instruction: string};
type RepairEvent = {issueId: string; status: RepairCenterStatus; message: string};
type AuthoringWorkflowSnapshot = {
  runId: string;
  loading: boolean;
  hasDraft: boolean;
  creativeBrief: string;
  missingCoreConcept: boolean;
  missingSkills: string[];
  needsConstellations: boolean;
  needsNumeric: boolean;
  finalized: boolean;
  proposalPending: boolean;
  hasPendingNumericProposal: boolean;
  dirty: boolean;
  busy: boolean;
  hasUnappliedProposal: boolean;
  hasUnrecoverableNumericProposal: boolean;
  mechanismGap: boolean;
  draftRevision: number | null;
  validation: CurrentDraftValidation | null;
};
type GuidedCompletionRequest = {
  id: number;
  runId: string;
  skillSlots: string[];
  includeConstellations: boolean;
  includeNumeric: boolean;
  redesignNumeric: boolean;
  maxCalls: number;
};
type GuidedCompletionProgress = {
  status: "RUNNING" | "WAITING_REVIEW" | "COMPLETED" | "PARTIAL" | "CANCELLED";
  currentStep: string;
  nextStep: string;
  completedSteps: string[];
  totalSteps: number;
  callsUsed: number;
  maxCalls: number;
  resultMessage?: string;
};

function AuthoringDraftPanel({
  run,
  initialDraftRecord,
  repairRequest,
  focusTarget,
  onRepairEvent,
  onDraftStatus,
  providerReady,
  guidedCompletionRequest,
  guidedCancelSignal,
  onStartNumericGeneration,
  onWorkflowSnapshot,
  onCompletionProgress,
  onRunRefresh,
  onOpenRuntimeDraft,
}: {
  run: CombatSkillKitGenerationRunV2;
  initialDraftRecord?: AuthoringDraftRecord | null;
  repairRequest: RepairRequest | null;
  focusTarget: DiagnosticTarget | null;
  onRepairEvent: (event: RepairEvent) => void;
  onDraftStatus: (status: RepairCenterStatus, message: string) => void;
  providerReady: boolean;
  guidedCompletionRequest: GuidedCompletionRequest | null;
  guidedCancelSignal: number;
  onStartNumericGeneration: (redesignExisting: boolean) => void;
  onWorkflowSnapshot: (snapshot: AuthoringWorkflowSnapshot | null) => void;
  onCompletionProgress: (progress: GuidedCompletionProgress | null) => void;
  onRunRefresh: (run: CombatSkillKitGenerationRunV2) => void;
  onOpenRuntimeDraft?: (draftId: string) => void;
}) {
  const [record, setRecord] = useState<AuthoringDraftRecord | null>(initialDraftRecord ?? null);
  const [loadingDraft, setLoadingDraft] = useState(!initialDraftRecord);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const reviewNavigation = useAIReviewNavigation(run.run_id);
  const [formalDesignOpen, setFormalDesignOpen] = useState(false);
  const [proposal, setProposal] = useState<{attempt_id?: string; slot: string; expected_revision: number; skill: AuthoringDraftSkill; compatibility_status?: "CURRENT" | "STALE"; repairIssueId?: string; repairInstruction?: string; repairFieldPath?: string | null} | null>(null);
  const [syncedSkillProposalInput, setSyncedSkillProposalInput] = useState<{
    runId: string;
    proposals: CombatSkillKitGenerationRunV2["authoring_skill_proposals"];
  } | null>(null);
  const [numericProposal, setNumericProposal] = useState<AuthoringNumericProposal | null>(null);
  const [numericProposalSelections, setNumericProposalSelections] = useState<Record<string, boolean>>({});
  const [confirmedMechanicTextSlots, setConfirmedMechanicTextSlots] = useState<string[]>([]);
  const [confirmStatesAsWording, setConfirmStatesAsWording] = useState(false);

  const [proposalConstellationEdits, setProposalConstellationEdits] = useState<Record<string, Partial<{name: string; effect: string}>>>({});
  const [nameProposalOverride, setNameProposalOverride] = useState<AuthoringNameProposal | null>(null);
  const [nameSelections, setNameSelections] = useState<Record<string, number>>({});
  const [groupNameDrafts, setGroupNameDrafts] = useState<Record<string, string>>({});
  const [groupNameTargetSelection, setGroupNameTargetSelection] = useState<Record<string, boolean>>({});
  const [nameStyleTheme, setNameStyleTheme] = useState("自由发挥");
  const [namePreference, setNamePreference] = useState("");
  const [namingIntent, setNamingIntent] = useState<"REDESIGN" | "POLISH">("REDESIGN");
  const initialRequestedProductStep = (() => {
    const pendingName = run.authoring_name_proposals?.[0];
    if (pendingName?.target_type === "constellation" || pendingName?.target_type === "constellation_group") return "constellations";
    if (pendingName || run.authoring_skill_proposals?.length) return "skills";
    const numeric = run.authoring_numeric_proposal;
    if (numeric && !isTerminalNumericProposalStatus(numeric.status)) {
    if (numeric?.target_constellation_id || numeric?.proposal_scope === "constellations") return "constellations";
      return "numbers";
    }
    return null;
  })();
  const [requestedProductStepOverride, setRequestedProductStep] = useState<AuthoringProductStep | null>(null);
  const savedProductStep = useSessionStorageItem(record ? `combat-authoring-step:${record.draft_id}` : null);
  const [selectedSkillSlot, setSelectedSkillSlot] = useState<CombatSkillSlotV2>(() => {
    const target = run.authoring_name_proposals?.[0]?.target_id ?? run.authoring_skill_proposals?.[0]?.slot;
    return target && SLOTS.some((slot) => slot.id === target) ? target as CombatSkillSlotV2 : "basic_attack";
  });
  const [activeConstellationId, setActiveConstellationId] = useState(() => {
    const proposal = run.authoring_name_proposals?.[0];
    const target = proposal?.target_type === "constellation_group"
      ? proposal.proposal.items.find((item) => !proposal.applied_names[item.target_id])?.target_id
      : proposal?.target_id;
    return target?.startsWith("C") ? target : run.authoring_numeric_proposal?.target_constellation_id ?? "C1";
  });
  const [activeNumericGroupId, setActiveNumericGroupId] = useState<NumericGroupId>(() => numericGroupId(run.authoring_numeric_proposal?.target_authoring_id ?? "basic_attack"));
  const [activeNumericId, setActiveNumericId] = useState(run.authoring_numeric_proposal?.target_authoring_id ?? "");
  const [selectedNumericLevel, setSelectedNumericLevel] = useState(1);
  const [numericIssueContext, setNumericIssueContext] = useState<NumericIssueRoute | null>(null);
  const [numericRepairChoice, setNumericRepairChoice] = useState<{
    issueKey: string;
    issue: CurrentDraftValidation["issues"][number];
    options: NumericRepairOption[];
  } | null>(null);
  const [numericRepairFeedback, setNumericRepairFeedback] = useState<{issueKey: string; message: string} | null>(null);
  const [pendingNumericIssueFocus, setPendingNumericIssueFocus] = useState<NumericIssueRoute | null>(null);
  const [focusNumericTaskAfterReturn, setFocusNumericTaskAfterReturn] = useState(false);
  const [resourceExpiryDecision, setResourceExpiryDecision] = useState<"UNCONFIRMED" | "EXPIRES" | "NO_EXPIRY">("UNCONFIRMED");
  const [initializedRecentChangeRunId, setInitializedRecentChangeRunId] = useState<string | null>(null);
  const [previousCreativeFinalized, setPreviousCreativeFinalized] = useState<boolean | null>(null);
  const [previousFocusSyncKey, setPreviousFocusSyncKey] = useState<string | null>(null);
  const [manualNumericTarget, setManualNumericTarget] = useState<string>("basic_attack");
  const [manualNumericLabel, setManualNumericLabel] = useState("");
  const [manualNumericValue, setManualNumericValue] = useState("");
  const [manualNumericUnit, setManualNumericUnit] = useState("%");
  const manualNumericDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const mechanismDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const stateDescriptionsRef = useRef<HTMLTextAreaElement | null>(null);
  const stateIssueSourceRef = useRef<HTMLSelectElement | null>(null);
  const stateIssueDescriptionRef = useRef<HTMLTextAreaElement | null>(null);
  const stateExpiryDecisionRef = useRef<HTMLSelectElement | null>(null);
  const stateExpiryConditionRef = useRef<HTMLTextAreaElement | null>(null);
  const stateDurationRef = useRef<HTMLInputElement | null>(null);
  const [instruction, setInstruction] = useState("");
  const [pendingSkillRequest, setPendingSkillRequest] = useState<{slot: string; instruction: string; issueId?: string; repairFieldPath?: string | null} | null>(null);
  const [skillProposalErrors, setSkillProposalErrors] = useState<{field_path?: string; rule_code?: string; message?: string}[]>([]);
  const dirty = useRef(false);
  const numericEditsPending = useRef(false);
  const reportedDirty = useRef(false);
  const baseDraft = useRef<AuthoringDraftRecord["draft"] | null>(
    initialDraftRecord ? structuredClone(initialDraftRecord.draft) : null,
  );
  const handledRepairRequest = useRef<string | null>(null);
  const skillProposalInFlight = useRef(false);
  const [redesigningConstellations, setRedesigningConstellations] = useState(false);
  const [mechanicReviewOverride, setMechanicReviewOverride] = useState<ConstellationModification | null>(null);
  const [adjustingMechanicReview, setAdjustingMechanicReview] = useState<string | null>(null);
  const handledGuidedCompletion = useRef<number | null>(null);
  const stopGuidedCompletion = useRef(false);
  const url = `/api/combat-designer/ai/generation-runs/${encodeURIComponent(run.run_id)}/authoring-draft`;
  const nameProposal = nameProposalOverride
    && (nameProposalOverride.target_type !== "constellation" || nameProposalOverride.target_id === activeConstellationId)
    ? nameProposalOverride
    : run.authoring_name_proposals?.find((item) => item.target_type === "constellation" && item.target_id === activeConstellationId)
      ?? run.authoring_name_proposals?.find((item) => item.target_type === "constellation_group")
      ?? run.authoring_name_proposals?.[0] ?? null;
  const activeMechanicReviewOverride = mechanicReviewOverride
    && !run.authoring_constellation_modifications?.some((item) => item.attempt_id === mechanicReviewOverride.attempt_id)
    ? mechanicReviewOverride
    : null;
  const mechanicReviews = activeMechanicReviewOverride
    ? [activeMechanicReviewOverride, ...(run.authoring_constellation_modifications ?? []).filter((item) => item.attempt_id !== activeMechanicReviewOverride.attempt_id && item.target_id !== activeMechanicReviewOverride.target_id)]
    : run.authoring_constellation_modifications ?? [];
  const legacyDefaultProductStep = record
    && run.workflow_mode !== "product_workbench_vnext"
    && !run.recent_authoring_change
    && !run.authoring_skill_proposals?.length
    && !run.authoring_numeric_proposal
    && !run.authoring_name_proposals?.length
    ? derivedAuthoringProductStep(record)
    : null;
  const restoredProductStep = numericProposal?.numeric_draft_saved && savedProductStep === "review"
    ? "review"
    : null;
  const requestedProductStep = requestedProductStepOverride
    ?? restoredProductStep
    ?? initialRequestedProductStep
    ?? legacyDefaultProductStep;
  const activeProductStep = requestedProductStep ?? derivedAuthoringProductStep(record);
  useEffect(() => {
    const focus = pendingNumericIssueFocus;
    if (!focus || activeProductStep !== focus.step) return;
    const frame = window.requestAnimationFrame(() => {
      let target: HTMLElement | null = null;
      if (focus.stateIndex !== undefined) {
        if (mechanismDetailsRef.current) mechanismDetailsRef.current.open = true;
        target = focus.stateEditorField === "resource-expiry"
          ? stateExpiryDecisionRef.current
          : focus.stateEditorField === "state-duration"
            ? stateDurationRef.current
            : focus.stateEditorField === "state-source"
              ? stateIssueSourceRef.current
              : stateIssueDescriptionRef.current;
      } else if (focus.manualNumericTarget) {
        if (manualNumericDetailsRef.current) manualNumericDetailsRef.current.open = true;
        target = manualNumericDetailsRef.current?.querySelector<HTMLElement>('select[aria-label="数值关联技能或命座"]') ?? manualNumericDetailsRef.current;
      } else if (focus.numericId) {
        const card = Array.from(document.querySelectorAll<HTMLElement>("[data-numeric-id]"))
          .find((element) => element.dataset.numericId === focus.numericId && element.classList.contains("combat-numeric-proposal-item"));
        target = card
          ? focus.numericField === "unit"
            ? card.querySelector<HTMLElement>('input[aria-label$="AI建议单位"]') ?? card
            : card.querySelector<HTMLElement>('input:not([type="checkbox"])') ?? card
          : null;
      } else {
        target = Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-path]"))
          .find((element) => element.dataset.diagnosticPath === focus.path) ?? null;
      }
      if (!target) {
        setMessage("未找到对应的可编辑字段；数值提案与草稿均保持不变。请查看具体验证详情。")
        setPendingNumericIssueFocus(null);
        return;
      }
      const details = target.closest("details");
      if (details instanceof HTMLDetailsElement) details.open = true;
      target.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center"});
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) target.focus({preventScroll: true});
      if (target instanceof HTMLTextAreaElement && focus.stateIndex !== undefined && target === stateDescriptionsRef.current) {
        const lines = target.value.split(/\r?\n/);
        const start = lines.slice(0, focus.stateIndex).reduce((offset, line) => offset + line.length + 1, 0);
        target.setSelectionRange(start, start + (lines[focus.stateIndex] ?? "").length);
      }
      setPendingNumericIssueFocus(null);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pendingNumericIssueFocus, activeProductStep, record]);
  useEffect(() => {
    if (!focusNumericTaskAfterReturn || activeProductStep !== "numbers") return;
    const frame = window.requestAnimationFrame(() => {
      const task = document.querySelector<HTMLElement>('[data-testid="numeric-task-status"]');
      if (task) {
        task.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
        task.focus({preventScroll: true});
      }
      setFocusNumericTaskAfterReturn(false);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusNumericTaskAfterReturn, activeProductStep, numericProposal?.attempt_id]);
  useEffect(() => {
    let active = true;
    if (dirty.current) return () => { active = false; };
    if (initialDraftRecord?.draft.run_id === run.run_id) {
      return () => { active = false; };
    }
    const load = async () => {
      try {
        for (let attempt = 0; attempt < 20 && active && !dirty.current; attempt += 1) {
          const response = await fetch(url);
          if (!response.ok) throw new Error("draft read failed");
          let value = await response.json() as AuthoringDraftRecord | null;
          if (!value && run.status === "FAILED" && run.current_stage === "skill_mechanics") {
            const recovered = await fetch(`${url}/recover`, {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
            if (recovered.ok) value = await recovered.json() as AuthoringDraftRecord;
          }
          if (value) {
            if (active && !dirty.current) {
              baseDraft.current = structuredClone(value.draft);
              setRecord(value);
              if (value.validation.issues.some((issue) => issue.rule_code.startsWith("C3_FIXED_"))) {
                setRequestedProductStep("constellations");
                setActiveConstellationId("C3");
              }
            }
            return;
          }
          await new Promise((resolve) => window.setTimeout(resolve, 500));
        }
      } catch {
        if (active) setMessage("读取创作草稿失败。");
      } finally {
        if (active) setLoadingDraft(false);
      }
    };
    void load();
    return () => { active = false; };
  }, [url, run.run_id, run.status, run.current_stage, run.stage_status.skill_mechanics, run.stage_status.numeric_constellations, initialDraftRecord?.draft_id, initialDraftRecord?.draft.run_id, initialDraftRecord?.revision]);
  useEffect(() => {
    const recovered = run.authoring_numeric_proposal;
    if (numericEditsPending.current) return;
    // Initial view is restored by the run-keyed state initializers. Updating
    // historic proposal data must not override the user's current review tab.
    const restoredProposal = recovered
      ? {
          attempt_id: recovered.attempt_id,
          expected_revision: recovered.expected_revision,
          target_authoring_id: recovered.target_authoring_id,
          target_constellation_id: recovered.target_constellation_id,
          proposal_scope: recovered.proposal_scope,
          redesign_existing: recovered.redesign_existing,
          completion_only: recovered.completion_only,
          compatibility_status: recovered.compatibility_status,
          mapping_status: recovered.mapping_status,
          status: recovered.status,
          numeric_draft_saved: recovered.numeric_draft_saved,
          numeric_draft_saved_value_ids: recovered.numeric_draft_saved_value_ids,
          validation_issues: recovered.validation_issues,
          mechanic_decisions: recovered.mechanic_decisions,
          numeric_entry_dispositions: recovered.numeric_entry_dispositions,
          next_design_tasks: recovered.next_design_tasks,
          constellation_items: recovered.constellation_items,
          constellation_resolutions: recovered.constellation_resolutions,
          design_basis_status: recovered.design_basis_status,
          design_basis: recovered.design_basis,
          mechanism_explanations: recovered.mechanism_explanations,
          overall_assessment: recovered.overall_assessment,
          numeric: recovered.numeric as AuthoringNumeric,
        }
      : null;
    setNumericProposal(restoredProposal);
    const savedValueIds = restoredProposal?.numeric_draft_saved
      ? new Set(restoredProposal.numeric_draft_saved_value_ids ?? [])
      : null;
    setNumericProposalSelections(Object.fromEntries((restoredProposal?.numeric.values ?? []).map((item) => [
      item.authoring_id,
      savedValueIds ? savedValueIds.has(item.authoring_id) : true,
    ])));
  }, [run.run_id, run.authoring_numeric_proposal]);
  const proposalInputChanged = syncedSkillProposalInput === null
    || syncedSkillProposalInput.runId !== run.run_id
    || syncedSkillProposalInput.proposals !== run.authoring_skill_proposals;
  if (proposalInputChanged) {
    setSyncedSkillProposalInput({runId: run.run_id, proposals: run.authoring_skill_proposals});
    const recovered = run.authoring_skill_proposals?.[0];
    setProposal(recovered ? {
      attempt_id: recovered.attempt_id,
      slot: recovered.slot,
      expected_revision: recovered.expected_revision,
      skill: recovered.skill as AuthoringDraftSkill,
      compatibility_status: recovered.compatibility_status,
      ...(proposal?.attempt_id === recovered.attempt_id && proposal.repairIssueId
        ? {repairIssueId: proposal.repairIssueId, repairInstruction: proposal.repairInstruction, repairFieldPath: proposal.repairFieldPath}
        : {}),
    } : null);
  }
  if (initializedRecentChangeRunId !== run.run_id && Object.hasOwn(run, "recent_authoring_change")) {
    setInitializedRecentChangeRunId(run.run_id);
    const recent = run.recent_authoring_change;
    if (recent && !run.authoring_skill_proposals?.length && !run.authoring_numeric_proposal) {
      if (recent.stage === "authoring_skill" && SLOTS.some((slot) => slot.id === recent.target_slot)) {
        setRequestedProductStep("skills");
        setSelectedSkillSlot(recent.target_slot as CombatSkillSlotV2);
      } else if (recent.stage === "authoring_numeric") {
        setRequestedProductStep(recent.target_constellation_id ? "constellations" : "numbers");
        if (recent.target_constellation_id) {
          setActiveConstellationId(recent.target_constellation_id);
          setActiveNumericGroupId(recent.target_constellation_id as NumericGroupId);
        } else if (recent.target_authoring_id) {
          setActiveNumericId(recent.target_authoring_id);
          setActiveNumericGroupId(numericGroupId(recent.target_authoring_id));
        } else {
          const after = recent.after as {values?: Array<{authoring_id?: string}>; constellations?: Array<{id?: string}>};
          const firstValueId = after.values?.find((value) => typeof value.authoring_id === "string")?.authoring_id;
          const firstConstellationId = after.constellations?.find((value) => typeof value.id === "string")?.id;
          if (firstValueId) {
            setActiveNumericId(firstValueId);
            setActiveNumericGroupId(numericGroupId(firstValueId));
          }
          if (firstConstellationId) setActiveConstellationId(firstConstellationId);
        }
      }
    }
  }
  const creativeDesignIsFinalized = record?.creative_finalized === true;
  if (previousCreativeFinalized !== creativeDesignIsFinalized) {
    setPreviousCreativeFinalized(creativeDesignIsFinalized);
    if (creativeDesignIsFinalized) setRequestedProductStep("review");
    setFormalDesignOpen(false);
  }
  useEffect(() => {
    if (guidedCancelSignal > 0) stopGuidedCompletion.current = true;
  }, [guidedCancelSignal]);
  useEffect(() => {
    const missingSlots = record?.missing_slots ?? [];
    const missingSkills = record?.completion_plan?.missing_skill_slots
      ?? missingSlots.filter((slot) => SLOTS.some((item) => item.id === slot));
    // Product generation can be cancelled after core planning but before an editable authoring draft exists.
    const missingCoreConcept = record
      ? record.completion_plan?.missing_core_concept ?? missingSlots.includes("core_concept")
      : run.workflow_mode === "product_workbench_vnext";
    const needsNumeric = Boolean(record?.completion_plan?.needs_numeric)
      || Boolean(record && !record.completion_plan && record.product_status === "NEEDS_AI_COMPLETION" && missingSkills.length === 0 && !missingCoreConcept);
    const needsConstellations = record ? authoringNeedsConstellations(record) : false;
    const hasUnappliedSkillProposal = missingSkills.some((slot) => run.audits.some((audit) =>
      audit.stage === "authoring_skill"
      && audit.target_slot === slot
      && audit.proposal_applied !== true
      && audit.proposal_rejected !== true
      && (audit.outcome === "SUCCEEDED" || audit.attempt_state === "INTERRUPTED_UNKNOWN"),
    ));
    const hasUnappliedNumericProposal = needsNumeric && run.audits.some((audit) =>
      audit.stage === "authoring_numeric"
      && audit.proposal_applied !== true
      && audit.proposal_resolved !== true
      && audit.proposal_rejected !== true
      && (audit.outcome === "SUCCEEDED" || audit.attempt_state === "INTERRUPTED_UNKNOWN"),
    );
    const hasUnappliedProposal = hasUnappliedSkillProposal || hasUnappliedNumericProposal;
    const latestUnappliedNumericAudit = [...run.audits].reverse().find((audit) =>
      audit.stage === "authoring_numeric"
      && audit.proposal_applied !== true
      && audit.proposal_resolved !== true
      && audit.proposal_rejected !== true
      && (audit.outcome === "SUCCEEDED" || audit.attempt_state === "INTERRUPTED_UNKNOWN"),
    );
    const hasUnrecoverableNumericProposal = needsNumeric
      && latestUnappliedNumericAudit?.outcome === "SUCCEEDED"
      && !run.authoring_numeric_proposal;
    const numericProposalPending = Boolean(
      numericProposal
      && hasReviewableNumericProposalContent(numericProposal)
      && !isTerminalNumericProposalStatus(numericProposal.status),
    );
    const hasPendingNumericValues = numericProposalPending && Boolean(
      numericProposal?.proposal_scope === "numbers"
      || numericProposal?.target_authoring_id
      || numericProposal?.numeric.values.length,
    );
    onWorkflowSnapshot({
      runId: run.run_id,
      loading: loadingDraft,
      hasDraft: record !== null,
      creativeBrief: record?.draft.creative_brief ?? "",
      missingCoreConcept,
      missingSkills,
      needsConstellations,
      needsNumeric: record ? authoringNeedsNumericValues(record) : needsNumeric,
      finalized: record?.creative_finalized === true,
      proposalPending: Boolean(
        proposal
        || numericProposalPending
        || nameProposal,
      ),
      hasPendingNumericProposal: hasPendingNumericValues,
      dirty: dirty.current,
      busy,
      hasUnappliedProposal,
      hasUnrecoverableNumericProposal,
      mechanismGap: record?.mechanism_status === "WITH_GAPS",
      draftRevision: record?.revision ?? null,
      validation: record?.validation ?? null,
    });
  }, [record, proposal, numericProposal, nameProposal, busy, loadingDraft, run.run_id, run.audits, onWorkflowSnapshot]);
  const focusSyncKey = focusTarget?.source === "authoring" && record
    ? `${record.draft_id}:${focusTarget.kind}:${focusTarget.slot ?? ""}:${focusTarget.index ?? ""}:${focusTarget.fieldPath ?? ""}`
    : null;
  if (focusSyncKey !== previousFocusSyncKey) {
    setPreviousFocusSyncKey(focusSyncKey);
    if (focusSyncKey !== null && focusTarget?.source === "authoring") {
      if (focusTarget.slot) {
        setRequestedProductStep("skills");
        if (SLOTS.some((slot) => slot.id === focusTarget.slot)) setSelectedSkillSlot(focusTarget.slot as CombatSkillSlotV2);
      } else if (focusTarget.kind === "constellation") {
        setRequestedProductStep("constellations");
        if (focusTarget.index !== undefined) setActiveConstellationId(`C${focusTarget.index + 1}`);
      } else if (focusTarget.kind === "number") {
        setRequestedProductStep("numbers");
        const match = focusTarget.fieldPath?.match(/numeric\.values\.([a-z][a-z0-9_]{1,79})/);
        if (match) {
          setActiveNumericId(match[1]);
          setActiveNumericGroupId(numericGroupId(match[1]));
        }
      }
    }
  }
  useEffect(() => {
    if (!record || focusTarget?.source !== "authoring") return;
    const frame = window.requestAnimationFrame(() => {
      let target: HTMLElement | null = null;
      if (focusTarget.slot) {
        const card = Array.from(document.querySelectorAll<HTMLElement>(".combat-authoring-skill-card"))
          .find((item) => item.dataset.diagnosticSlot === focusTarget.slot);
        if (card) {
          const actionTarget = focusTarget.kind === "action" || focusTarget.fieldPath?.includes(".actions") === true;
          const field = actionTarget
            ? "actions"
            : focusTarget.fieldPath?.endsWith(".description")
              ? "description"
              : focusTarget.fieldPath?.endsWith(".trigger")
                ? "trigger"
                : "name";
          const path = `skills.${focusTarget.slot}.${field}`;
          target = Array.from(card.querySelectorAll<HTMLElement>("[data-diagnostic-path]"))
            .find((element) => element.dataset.diagnosticPath === path) ?? null;
        }
      } else if (focusTarget.fieldPath) {
        target = Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-path]"))
          .find((element) => element.dataset.diagnosticPath === focusTarget.fieldPath) ?? null;
      }
      if (!target && focusTarget.kind === "constellation" && focusTarget.index !== undefined) {
        const id = `C${focusTarget.index + 1}`;
        const card = document.querySelector<HTMLElement>(`[data-diagnostic-constellation="${id}"]`);
        if (card) {
          target = card;
        }
      }
      if (!target && focusTarget.kind === "number") {
        const match = focusTarget.fieldPath?.match(/numeric\.values\.([a-z][a-z0-9_]{1,79})/);
        if (match) {
          target = document.querySelector<HTMLElement>(`[data-diagnostic-path="${focusTarget.fieldPath}"]`)
            ?? document.querySelector<HTMLElement>(`[data-diagnostic-number="${match[1]}"]`);
        } else {
          target = document.querySelector<HTMLElement>('.combat-authoring-product-panel[aria-label="技能与命座数值设计"]');
        }
      }
      if (!target) return;
      const details = target.closest("details");
      if (details instanceof HTMLDetailsElement) details.open = true;
      target.scrollIntoView({behavior: "smooth", block: "center"});
      target.classList.add("combat-diagnostic-highlight");
      window.setTimeout(() => target.classList.remove("combat-diagnostic-highlight"), 2200);
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) target.focus();
      if (target instanceof HTMLTextAreaElement && (focusTarget.kind === "action" || focusTarget.fieldPath?.includes(".actions") === true) && focusTarget.index !== undefined) {
        const lines = target.value.split(/\r?\n/);
        const start = lines.slice(0, focusTarget.index).reduce((offset, line) => offset + line.length + 1, 0);
        const end = start + (lines[focusTarget.index] ?? "").length;
        target.setSelectionRange(start, end);
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusTarget, record]);
  async function recover() {
    setBusy(true);
    try {
      const response = await fetch(`${url}/recover`, {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      if (!response.ok) throw new Error("recover failed");
      setRecord(await response.json() as AuthoringDraftRecord);
      setMessage("已从加密响应恢复创作内容；原始响应保持不变。");
    } catch { setMessage("恢复失败：没有可读取的完整响应工件。"); } finally { setBusy(false); }
  }
  function updateStateDeclaration(index: number, build: (current: string) => string) {
    if (!record) return;
    const states = [...record.draft.states];
    states[index] = build(states[index] ?? "");
    dirty.current = true;
    if (!reportedDirty.current) {
      reportedDirty.current = true;
      onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
    }
    setRecord({...record, draft: {...record.draft, states}});
  }
  function updateStateRuleDescription(index: number, description: string) {
    updateStateDeclaration(index, (current) => {
      const pieces = current.split(" · ");
      const id = stableMechanicId(pieces[0]);
      const name = stateDeclarationName(current);
      const markers = pieces.filter((piece) => ["timed", "non_timed", "persistent", "event_bound"].includes(piece));
      const expiry = pieces.find((piece) => piece.startsWith("过期条件："));
      const confirmation = pieces.find((piece) => piece.startsWith("确认："));
      return [id, name, description.trim(), ...markers, expiry, confirmation].filter((piece): piece is string => Boolean(piece)).join(" · ");
    });
  }
  function updateStateDeclarationName(index: number, name: string) {
    updateStateDeclaration(index, (current) => {
      const pieces = current.split(" · ");
      const id = stableMechanicId(pieces[0]);
      const start = id ? 2 : 1;
      return [id, name.trim(), ...pieces.slice(start)].filter((piece): piece is string => Boolean(piece)).join(" · ");
    });
  }
  function bindStateDeclarationToCreator(index: number, stateId: string) {
    updateStateDeclaration(index, (current) => {
      const name = stateDeclarationName(current);
      const description = stateDeclarationDescription(current);
      const parts = current.split(" · ");
      const lifecycle = parts.find((part) => ["timed", "persistent", "event_bound"].includes(part)) ?? "timed";
      const expiry = parts.find((part) => part.startsWith("过期条件："));
      return [stateId, name, description, lifecycle, expiry].filter((part): part is string => Boolean(part)).join(" · ");
    });
  }
  function setResourceExpiry(index: number, decision: "EXPIRES" | "NO_EXPIRY") {
    setResourceExpiryDecision(decision);
    updateStateDeclaration(index, (current) => {
      const name = stateDeclarationName(current);
      const description = stateDeclarationDescription(current);
      if (decision === "NO_EXPIRY") return [name, description, "non_timed", "确认：不随时间过期"].filter(Boolean).join(" · ");
      const condition = stateExpiryCondition(current);
      return [name, description, "timed", condition ? `过期条件：${condition}` : ""].filter(Boolean).join(" · ");
    });
  }
  function updateResourceExpiryCondition(index: number, condition: string) {
    updateStateDeclaration(index, (current) => {
      const name = stateDeclarationName(current);
      const description = stateDeclarationDescription(current);
      return [name, description, "timed", condition.trim() ? `过期条件：${condition.trim()}` : ""].filter(Boolean).join(" · ");
    });
  }
  function updateStateDuration(stateId: string, label: string, value: string) {
    if (!record) return;
    const numeric = record.draft.numeric ?? {
      schema_version: "combat_authoring_numeric_ir_v1",
      values: [],
      constellations: [],
      rotations: [],
    };
    const authoringId = `state_${stateId}_duration_seconds`;
    const previous = numeric.values.find((entry) => entry.authoring_id === authoringId);
    const values = numeric.values.filter((entry) => entry.authoring_id !== authoringId);
    if (value.trim() || previous) {
      values.push({
        ...(previous ?? {authoring_id: authoringId, label, value: "", unit: "seconds", level_12: null, level_15: null, level_values: []}),
        authoring_id: authoringId,
        label,
        value: value.trim(),
        unit: "seconds",
      });
    }
    dirty.current = true;
    if (!reportedDirty.current) {
      reportedDirty.current = true;
      onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
    }
    setRecord({...record, draft: {...record.draft, numeric: {...numeric, values}}});
  }
  async function save() {
    if (!record) return null;
    if (numericIssueContext?.stateIndex !== undefined) {
      const index = numericIssueContext.stateIndex;
      const declaration = record.draft.states[index] ?? "";
      if (isResourceDeclaration(record.draft, declaration)) {
        if (resourceExpiryDecision === "UNCONFIRMED") {
          setMessage("请先明确该资源是否会随时间过期；未选择前不会保存为已处理。原草稿仍保留。");
          return null;
        }
        if (resourceExpiryDecision === "EXPIRES" && !stateExpiryCondition(declaration)) {
          setMessage("已选择资源会过期；请补充具体过期条件后再保存。当前资源 Runtime 仍不支持时效，重验会继续显示能力缺口。");
          return null;
        }
      } else {
        const stateId = stableMechanicId(declaration.split(" · ")[0]);
        if (!stateDeclarationName(declaration).trim()) {
          setMessage("请填写状态名称后再保存；当前规则和数值仍保留。");
          return null;
        }
        if (!stateId) {
          setMessage("请先把该光环绑定到实际的状态创建动作；没有匹配来源时不能把文字描述当作已创建状态。");
          return null;
        }
        const durationId = `state_${stateId}_duration_seconds`;
        const duration = record.draft.numeric?.values.find((entry) => entry.authoring_id === durationId);
        const seconds = Number(duration?.value);
        if (!duration || !Number.isFinite(seconds) || seconds <= 0 || duration.unit !== "seconds") {
          setMessage("请填写大于 0 的持续时间（秒）。当前可表达的结束方式是计时结束；没有选择或生成事件结束条件。");
          return null;
        }
      }
    }
    setBusy(true);
    try {
      const response = await fetch(url, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
        expected_revision: record.revision,
        base_draft: baseDraft.current ?? record.draft,
        draft: record.draft,
        confirm_mechanic_text_slots: confirmedMechanicTextSlots.filter((slot) => {
          const before = (baseDraft.current ?? record.draft).skills[slot];
          const after = record.draft.skills[slot];
          return Boolean(before && after && (
            before.trigger !== after.trigger
            || JSON.stringify(before.actions) !== JSON.stringify(after.actions)
          ));
        }),
        ...(confirmStatesAsWording ? {confirm_states_as_wording: true} : {}),
      })});
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? "保存失败，可能存在修订冲突；本地编辑仍保留。");
      }
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      setConfirmedMechanicTextSlots([]);
      setConfirmStatesAsWording(false);
      dirty.current = false;
      reportedDirty.current = false;
      const returnToNumericTask = numericIssueContext !== null;
      if (returnToNumericTask) persistProductStep("numbers");
      setRequestedProductStep(returnToNumericTask ? "numbers" : null);
      if (returnToNumericTask) {
        setNumericIssueContext(null);
        setFocusNumericTaskAfterReturn(true);
      }
      const targetSlot = focusTarget?.slot;
      const remainingForTarget = targetSlot
        ? saved.validation.issues.filter((issue) => issue.field_path === `skills.${targetSlot}` || issue.field_path.startsWith(`skills.${targetSlot}.`))
        : saved.validation.issues;
      const passed = remainingForTarget.length === 0;
      const resultMessage = passed
        ? `修改已保存；${targetSlot ? skillLabel(targetSlot) : "当前草稿"}已通过 Authoring Draft 校验。机制验证仍保持独立。`
        : `草稿已保存，但仍有 ${remainingForTarget.length} 项校验问题：${remainingForTarget.map((issue) => issue.message).join("；")}`;
      setMessage(resultMessage);
      onDraftStatus(passed ? "REVALIDATED" : "REVALIDATION_FAILED", resultMessage);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${resultMessage} 调用记录刷新失败；当前草稿已保存。`);
      }
      return saved;
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "保存失败；本地编辑仍保留，没有发送 AI 请求。");
      onDraftStatus("REVALIDATION_FAILED", "创作草稿保存失败或发生修订冲突；原草稿仍保留，诊断没有被标记为已解决。");
      return null;
    } finally { setBusy(false); }
  }
  function navigateToNumericIssueRoute(route: NumericIssueRoute, label: string) {
    const focus = {...route, label};
    if (focus.skillSlot) setSelectedSkillSlot(focus.skillSlot);
    if (focus.constellationId) setActiveConstellationId(focus.constellationId);
    if (focus.manualNumericTarget) setManualNumericTarget(focus.manualNumericTarget);
    if (focus.numericId) {
      setActiveNumericId(focus.numericId);
      setActiveNumericGroupId(numericGroupId(focus.numericId));
    }
    if (focus.stateIndex !== undefined && focus.stateEditorField === "resource-expiry") {
      setResourceExpiryDecision("UNCONFIRMED");
    }
    setNumericIssueContext(focus);
    setPendingNumericIssueFocus(focus);
    setRequestedProductStep(focus.step);
    setMessage(`正在定位到「${focus.label}」的现有编辑字段；没有调用模型。`);
  }
  function persistProductStep(step: AuthoringProductStep) {
    if (!record) return;
    window.sessionStorage.setItem(`combat-authoring-step:${record.draft_id}`, step);
    window.dispatchEvent(new Event(SESSION_STORAGE_CHANGE_EVENT));
  }
  function inspectNumericIssue(issue: NumericValidationIssue) {
    if (!record) return;
    const route = numericIssueRoute(issue, record.draft);
    if (!route) {
      setMessage("此问题没有可安全定位的编辑字段；数值提案保持不变，未将 Runtime 或系统缺口伪装为可编辑状态。");
      return;
    }
    navigateToNumericIssueRoute(route, numericIssuePresentation(issue, record.draft).title);
  }
  function inspectNumericDesignTask(route: NumericIssueRoute, task: string) {
    navigateToNumericIssueRoute(route, route.label ?? task.split(/[：:]/, 1)[0].trim());
  }
  function returnToNumericTaskWithoutSaving() {
    if (dirty.current) {
      setMessage("先保存当前修改；保存成功后会返回数值方案并保留免费重验入口。");
      return;
    }
    setNumericIssueContext(null);
    persistProductStep("numbers");
    setRequestedProductStep("numbers");
    setFocusNumericTaskAfterReturn(true);
  }
  async function proposeSkill(
    slot: string,
    requestInstruction = instruction,
    issueId?: string,
    authorized = false,
    repairFieldPath?: string | null,
    requestId = newAuthoringRequestId(),
    requestRecord = record,
  ) {
    if (skillProposalInFlight.current || busy) return false;
    if (SLOTS.some((item) => item.id === slot)) setSelectedSkillSlot(slot as CombatSkillSlotV2);
    setRequestedProductStep("skills");
    if (!requestRecord) return false;
    if (!providerReady) {
      setMessage("当前模型配置不可用；没有发送请求。请先检查模型设置。");
      return false;
    }
    if (dirty.current) {
      setPendingSkillRequest({slot, instruction: requestInstruction, issueId, repairFieldPath});
      setMessage("有未保存修改，请先保存当前编辑。点击「保存并继续 AI 设计」后将使用保存后的内容；保存失败不会发送 AI 请求。");
      if (issueId) onRepairEvent({issueId, status: "REVALIDATION_FAILED", message: "有未保存的手动修改；AI 请求未发送，也没有覆盖草稿。请先保存或取消这些修改。"});
      return false;
    }
    if (!authorized && !window.confirm(`AI 将只创建或修改 ${SLOTS.find((item) => item.id === slot)?.label ?? slot}。最多调用模型 2 次：初次提案及一次有界自动纠错。费用按 Provider 实际输入和输出用量结算，金额无法提前准确估算。继续吗？`)) return false;
    const operation = reviewNavigation.start(`skill:${slot}`, "正在生成技能修改建议，当前内容保留。");
    if (!operation) return false;
    setPendingSkillRequest(null);
    setSkillProposalErrors([]);
    skillProposalInFlight.current = true;
    setBusy(true);
    setMessage(`正在生成 ${SLOTS.find((item) => item.id === slot)?.label ?? slot} 技能提案；返回后仍需你审核，当前草稿不会被自动覆盖。`);
    try {
      const response = await fetch(`${url}/propose-skill`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({slot, instruction: requestInstruction, expected_revision: requestRecord.revision, request_id: requestId, allow_unapplied_retry: true})});
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string; details?: {field_errors?: {field_path?: string; rule_code?: string; message?: string}[]}}} | null;
        setSkillProposalErrors(body?.error?.details?.field_errors ?? []);
        throw new Error(body?.error?.message ?? `技能提案请求失败（HTTP ${response.status}）；草稿未修改。`);
      }
      const result = await response.json() as {attempt_id?: string; slot: string; expected_revision: number; skill: AuthoringDraftSkill};
      setProposal({...result, ...(issueId ? {repairIssueId: issueId, repairInstruction: requestInstruction, repairFieldPath} : {})});
      const alreadyKnown = result.attempt_id && (result.attempt_id === proposal?.attempt_id || run.authoring_skill_proposals?.some((item) => item.attempt_id === result.attempt_id));
      reviewNavigation.complete(operation, !alreadyKnown ? `skill:${result.attempt_id ?? slot}` : undefined);
      setMessage("局部提案已返回，请检查后接受或拒绝；尚未修改草稿。");
      if (result.attempt_id) {
        try {
          onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
        } catch {
          setMessage("局部提案已显示并保存；任务记录刷新失败，系统没有重复请求。");
        }
      }
      if (issueId) onRepairEvent({issueId, status: "AWAITING_ACCEPTANCE", message: "修复建议已生成，等待你检查差异；当前草稿尚未改变。"});
      return true;
    } catch (error) {
      reviewNavigation.fail(operation, error instanceof Error ? error.message : "技能提案未完成，原内容和候选保留。");
      setMessage(error instanceof Error ? error.message : "技能提案未完成；草稿未修改。请检查模型设置或连接。");
      if (issueId) onRepairEvent({issueId, status: "REVALIDATION_FAILED", message: "AI 修复建议未能生成；当前草稿和原失败提案均未改变。"});
      return false;
    } finally {
      skillProposalInFlight.current = false;
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!repairRequest || !record || handledRepairRequest.current === repairRequest.id) return;
    handledRepairRequest.current = repairRequest.id;
    void proposeSkill(repairRequest.slot, repairRequest.instruction, repairRequest.issueId, false, repairRequest.fieldPath, repairRequest.id);
    // The request ID makes this an explicit one-shot dispatch. A later draft
    // revision must not silently repeat a user-authorized Provider call.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repairRequest, record]);
  function locateCurrentIssue(issue: CurrentDraftValidation["issues"][number]) {
    if (issue.field_path === "typed_states" || issue.field_path === "typed_states_binding_fingerprint") {
      setRequestedProductStep("skills");
      setPendingNumericIssueFocus({path: "states", step: "skills", label: "结构化状态来源"});
      setMessage("状态文本与已保存 Typed State 不一致；请查看状态来源。确认恢复为原结构化语义后，数值目标才会重新启用。");
      return;
    }
    const stateMatch = /^states\.(\d+)$/.exec(issue.field_path);
    if (stateMatch && record) {
      const stateIndex = Number(stateMatch[1]);
      const declaration = record.draft.states[stateIndex] ?? "";
      setRequestedProductStep("skills");
      setNumericIssueContext({
        path: `states.${stateIndex}`,
        step: "skills",
        stateIndex,
        stateEditorField: isResourceDeclaration(record.draft, declaration) ? "resource-expiry" : "state-source",
      });
      return;
    }
    const skillMatch = /^skills\.([a-z_]+)/.exec(issue.field_path);
    if (skillMatch && SLOTS.some((slot) => slot.id === skillMatch[1])) {
      setRequestedProductStep("skills");
      setSelectedSkillSlot(skillMatch[1] as CombatSkillSlotV2);
      return;
    }
    const constellationMatch = /^numeric\.constellations\[(\d+)\]/.exec(issue.field_path);
    if (constellationMatch) {
      setRequestedProductStep("constellations");
      setActiveConstellationId(`C${Number(constellationMatch[1]) + 1}`);
      return;
    }
    if (issue.field_path.startsWith("numeric.")) setRequestedProductStep("numbers");
  }
  async function upgradeC3() {
    if (!record || busy) return false;
    if (dirty.current) {
      setMessage("请先保存当前编辑，再升级 C3。此次操作只修改 C3 固定效果。 ");
      return false;
    }
    setBusy(true);
    try {
      const response = await fetch(`${url}/upgrade-c3`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({expected_revision: record.revision}),
      });
      if (response.status === 409) {
        const latest = await fetch(url);
        if (latest.ok) {
          const refreshed = await latest.json() as AuthoringDraftRecord;
          baseDraft.current = structuredClone(refreshed.draft);
          setRecord(refreshed);
          dirty.current = false;
          reportedDirty.current = false;
        }
        setMessage("草稿修订已变化；C3 未修改。已重新读取最新草稿，请再次检查。");
        return false;
      }
      if (!response.ok) throw new Error("C3 update failed");
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      dirty.current = false;
      reportedDirty.current = false;
      setRequestedProductStep("constellations");
      setActiveConstellationId("C3");
      const sourceRebound = saved.source_compatibility?.draft_source_matches_current === true;
      const resultMessage = sourceRebound
        ? "C3 已按当前固定规则升级并保存；名称、其余技能与命座、数值成长保持不变。草稿已关联当前角色来源，正式 Canon 未修改。"
        : "C3 已按当前固定规则升级并保存；名称、其余技能与命座、数值成长保持不变。角色来源仍有未解决差异，正式 Canon 未修改。";
      setMessage(resultMessage);
      onDraftStatus(
        saved.validation.status === "PASSED" ? "REVALIDATED" : "REVALIDATION_FAILED",
        saved.validation.status === "PASSED"
          ? "固定 C3 规则已保存并通过当前草稿字段校验。"
          : `固定 C3 规则已保存；草稿仍有 ${saved.validation.issues.length} 项校验问题。`,
      );
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${resultMessage} 任务记录刷新失败；已保存草稿仍可继续编辑。`);
      }
      return true;
    } catch {
      setMessage("C3 升级保存失败；草稿与正式 Canon 均未修改，请重新读取后重试。");
      return false;
    } finally {
      setBusy(false);
    }
  }
  function currentNumericProposal(): AuthoringNumericProposal | null {
    return numericProposal ?? run.authoring_numeric_proposal as AuthoringNumericProposal | null ?? null;
  }

  function numericRepairOptions(issue: CurrentDraftValidation["issues"][number]): NumericRepairOption[] {
    if (!record?.numeric_target_catalog) return [];
    const catalog = record.numeric_target_catalog;
    const pending = currentNumericProposal();
    const groupMatch = /^numeric\.values\.(basic_attack|normal_attack|passive|support|e|q|r|c[1-6])\.(damage|heal|shield|resource_gain|resource_spend)$/.exec(issue.field_path);
    let targets: AuthoringNumericTarget[];
    if (groupMatch) {
      const slot = groupMatch[1] === "normal_attack" ? "basic_attack" : groupMatch[1];
      const kind = groupMatch[2];
      targets = catalog.targets.filter((target) => target.eligible !== false
        && target.required !== false && target.kind === kind
        && (target.skill_slot === slot || target.constellation_id?.toLowerCase() === slot));
      const savedValues = record.draft.numeric?.values ?? [];
      targets = targets.filter((target) => !savedValues.some((item) =>
        item.target_id === target.key || item.authoring_id === target.key
        || (target.saved_authoring_id && item.authoring_id === target.saved_authoring_id)));
    } else {
      const numericMatch = /^numeric\.values\.([a-z][a-z0-9_]{1,79})(?:\.[a-z_]+)?$/.exec(issue.field_path);
      if (!numericMatch) return [];
      const id = numericMatch[1];
      const savedEntry = record.draft.numeric?.values.find((item) => item.authoring_id === id);
      const targetId = savedEntry?.target_id ?? id;
      targets = catalog.targets.filter((target) => target.key === targetId || target.saved_authoring_id === id);
    }

    const unresolved = catalog.unresolved_targets;
    const pendingValues = pending?.numeric.values ?? [];
    const options: NumericRepairOption[] = [];
    for (const target of targets) {
      const exact = pendingValues.filter((item) => item.target_id === target.key || item.authoring_id === target.key);
      const readablePurpose = numericTargetReadablePurpose(target, record.draft);
      if (exact.length > 1) {
        for (const item of exact) options.push({
          target,
          sourceAuthoringId: item.authoring_id,
          label: `${readablePurpose} · 复用「${item.label}」`,
          detail: `待审值 ${item.value} ${item.unit}`,
        });
      } else if (exact.length === 1) {
        const item = exact[0];
        options.push({
          target,
          sourceAuthoringId: item.authoring_id,
          label: readablePurpose,
          detail: `找到待审参数「${item.label}」· ${item.value} ${item.unit}；将免费重新验证。`,
        });
      } else {
        options.push({
          target,
          label: readablePurpose,
          detail: `当前待审提案没有明确对应项；只为此作用点生成局部建议（${target.allowed_units.join(" / ")}）。`,
        });
      }
    }

    if (options.length > 0) return options;
    const unresolvedTarget = unresolved.find((target) => target.key === issue.field_path.split(".")[2]);
    if (unresolvedTarget) return [];
    return [];
  }

  function numericRepairBlockMessage(issue: CurrentDraftValidation["issues"][number]): string | null {
    const catalog = record?.numeric_target_catalog;
    if (!catalog) {
      locateCurrentIssue(issue);
      return "当前草稿没有可读取的数值目标目录；请重新加载草稿后再试。没有调用模型。";
    }
    const pathTargetId = /^numeric\.values\.([a-z][a-z0-9_]{1,119})/.exec(issue.field_path)?.[1];
    const gap = catalog.gaps.find((item) => item.target_id === pathTargetId
      || item.field_path === issue.field_path);
    const unresolvedTarget = catalog.unresolved_targets.find((target) => target.key === pathTargetId);
    if (gap) {
      locateCurrentIssue({...issue, field_path: gap.field_path});
      return `${gap.message}没有发起数值生成请求。`;
    }
    if (unresolvedTarget) {
      locateCurrentIssue(issue);
      return `「${unresolvedTarget.purpose}」缺少可执行的机制定义；请先处理对应机制。没有调用模型。`;
    }
    if (issue.rule_code === "NUMERIC_TARGET_DEFINITION_REQUIRED") {
      locateCurrentIssue(issue);
      return `${issue.message}没有发起数值生成请求。`;
    }
    return null;
  }

  function repairNumericTarget(issue: CurrentDraftValidation["issues"][number], option: NumericRepairOption) {
    if (!record || busy) return;
    const issueKey = `${issue.field_path}:${issue.rule_code}`;
    const pending = currentNumericProposal();
    const sourceAttemptId = pending && !isTerminalNumericProposalStatus(pending.status)
      ? pending.attempt_id ?? null
      : null;
    setNumericRepairChoice(null);
    setNumericRepairFeedback({
      issueKey,
      message: option.sourceAuthoringId
        ? `正在复用待审参数「${option.label}」并免费重新验证。`
        : `正在为「${option.target.purpose}」生成单项数值建议。`,
    });
    setActiveNumericId(option.sourceAuthoringId ?? option.target.key);
    setActiveNumericGroupId(numericGroupId(option.sourceAuthoringId ?? option.target.key));
    const requestInstruction = [
      `只修复数值作用点 ${option.target.key}（${option.target.purpose}）。`,
      `当前问题：${issue.message}`,
      "只返回这一个参数；保留其他数值、技能、机制、命座和角色资料。",
    ].join("\n");
    void proposeNumeric(
      null,
      null,
      true,
      "all",
      false,
      requestInstruction,
      null,
      `numeric-repair:${option.target.key}`,
      {
        targetId: option.target.key,
        sourceAttemptId,
        sourceAuthoringId: option.sourceAuthoringId ?? null,
      },
      issueKey,
    );
  }

  function requestCurrentIssueRepair(issue: CurrentDraftValidation["issues"][number]) {
    if (!record || busy) return;
    if (issue.rule_code.startsWith("C3_FIXED_")) {
      void upgradeC3();
      return;
    }
    const issueKey = `${issue.field_path}:${issue.rule_code}`;
    const requestInstruction = [
      `仅修复当前草稿问题，不扩大修改范围。字段：${issue.field_path}。`,
      `当前校验信息：${issue.message}`,
      "保留技能机制、数值参数 ID、其他技能、命座和角色身份；只返回供用户审核的局部提案。",
    ].join("\n");
    if (issue.field_path.startsWith("numeric.values.")) {
      const blocker = numericRepairBlockMessage(issue);
      if (blocker) {
        setNumericRepairChoice(null);
        setNumericRepairFeedback({issueKey, message: blocker});
        setMessage(blocker);
        return;
      }
      const existingId = /^numeric\.values\.([a-z][a-z0-9_]{1,79})\.(?:value|unit|level_values|level_12|level_15)$/.exec(issue.field_path)?.[1];
      const existingValue = existingId ? record.draft.numeric?.values.find((item) => item.authoring_id === existingId) : null;
      if (existingValue) {
        setNumericRepairFeedback({issueKey, message: `正在为已保存参数「${existingValue.label}」生成局部建议。`});
        void proposeNumeric(existingValue.authoring_id, null, true, "all", false, requestInstruction, null, `numeric-repair:${existingValue.target_id ?? existingValue.authoring_id}`, undefined, issueKey);
        return;
      }
      const options = numericRepairOptions(issue);
      if (options.length === 0) {
        const message = "没有找到唯一且可执行的机制作用点；为避免虚构数值目标，没有调用模型。请先查看对应机制字段。";
        locateCurrentIssue(issue);
        setNumericRepairChoice(null);
        setNumericRepairFeedback({issueKey, message});
        setMessage(message);
        return;
      }
      locateCurrentIssue(issue);
      if (options.length > 1) {
        setNumericRepairChoice({issueKey, issue, options});
        const message = `此问题包含 ${options.length} 个可能的数值作用点；请选择要处理的技能动作。`;
        setNumericRepairFeedback({issueKey, message});
        setMessage(message);
        return;
      }
      repairNumericTarget(issue, options[0]);
      return;
    }

    const requestId = newAuthoringRequestId();
    const skillMatch = /^skills\.([a-z_]+)/.exec(issue.field_path);
    if (skillMatch && SLOTS.some((slot) => slot.id === skillMatch[1])) {
      const slot = skillMatch[1];
      void proposeSkill(slot, requestInstruction, requestId, false, issue.field_path, requestId);
      return;
    }
    const constellationMatch = /^numeric\.constellations\[(\d+)\]/.exec(issue.field_path);
    if (constellationMatch) {
      const constellationId = `C${Number(constellationMatch[1]) + 1}`;
      void proposeNumeric(null, constellationId, false, "all", false, requestInstruction);
    }
  }
  function retainNumericFailure(details?: Record<string, unknown>) {
    const retained = details?.numeric_proposal as AuthoringNumericProposal | undefined;
    if (!retained?.numeric?.values) return;
    setNumericProposal(retained);
    setNumericProposalSelections(Object.fromEntries(retained.numeric.values.map((item) => [item.authoring_id, true])));
  }

  async function proposeNumeric(
    targetAuthoringId: string | null = null,
    targetConstellationId: string | null = null,
    authorized = false,
    proposalScope: "all" | "constellations" | "numbers" = "all",
    redesignExisting = false,
    requestInstruction = instruction,
    candidateParentAttemptId: string | null = null,
    originSource?: string,
    targetRepair?: {targetId: string; sourceAttemptId: string | null; sourceAuthoringId: string | null},
    repairIssueKey?: string,
  ): Promise<boolean> {
    if (!record || busy) return false;
    setRequestedProductStep(targetConstellationId || proposalScope === "constellations" ? "constellations" : "numbers");
    if (targetConstellationId) setActiveConstellationId(targetConstellationId);
    if (targetAuthoringId) {
      setActiveNumericId(targetAuthoringId);
      setActiveNumericGroupId(numericGroupId(targetAuthoringId));
    }
    if (!providerReady && !targetRepair) { setMessage("当前模型配置不可用；没有发送请求。请先检查模型设置。"); return false; }
    const workLabel = candidateParentAttemptId
      ? `${targetConstellationId} 待审机制重设计`
      : redesignExisting ? "整组六命座重设计" : proposalScope === "constellations" ? "六命座" : proposalScope === "numbers" ? "数值与成长" : "数值或命座修改";
    if (!authorized && !targetRepair && !window.confirm(`AI 将按当前创作草稿提出${workLabel}方案，最多调用模型 1 次。费用按 Provider 实际输入和输出用量结算，金额无法提前准确估算。继续吗？`)) return false;
    if (dirty.current) { setMessage("请先保存当前编辑，再请求数值提案。"); return false; }
    const candidateEditKey = candidateParentAttemptId && targetConstellationId
      ? `${candidateParentAttemptId}:${targetConstellationId}`
      : null;
    if (candidateEditKey && proposalConstellationEdits[candidateEditKey]) {
      setMessage("请先保存这条待审命座的手动修改，再请求 AI 重设计机制。");
      return false;
    }
    const operation = reviewNavigation.start(originSource ?? (targetConstellationId ? `mechanic:${targetConstellationId}` : `numeric:${targetRepair?.targetId ?? targetAuthoringId ?? proposalScope}`), "正在生成修改建议，当前内容和已有候选保留。");
    if (!operation) return false;
    if (redesignExisting) {
      setRedesigningConstellations(true);
      setMessage("正在基于当前角色与已完成技能设计新的 C1–C6；当前命座和数值不会被自动覆盖。");
    } else if (targetRepair) {
      setMessage(`正在处理「${targetRepair.targetId}」：优先核对已保存的待审参数；缺少时只生成这一项。`);
    }
    setBusy(true);
    try {
      const response = await fetch(`${url}/propose-numeric`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({instruction: requestInstruction, target_authoring_id: targetRepair ? null : targetAuthoringId, target_constellation_id: targetConstellationId, proposal_scope: proposalScope, redesign_existing: redesignExisting, candidate_parent_attempt_id: candidateParentAttemptId, repair_target_id: targetRepair?.targetId ?? null, repair_source_attempt_id: targetRepair?.sourceAttemptId ?? null, repair_source_authoring_id: targetRepair?.sourceAuthoringId ?? null, expected_revision: record.revision, allow_unapplied_retry: true})});
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string; details?: Record<string, unknown>}} | null;
        retainNumericFailure(body?.error?.details);
        const errorMessage = numericGenerationErrorMessage(body?.error, "提案未完成。");
        if (targetRepair && repairIssueKey) setNumericRepairFeedback({issueKey: repairIssueKey, message: errorMessage});
        throw new Error(errorMessage);
      }
      const result = await response.json() as AuthoringNumericProposal;
      if (candidateParentAttemptId) {
        setMechanicReviewOverride(result as unknown as ConstellationModification);
      } else {
        setNumericProposal(result);
        setNumericProposalSelections(Object.fromEntries(result.numeric.values.map((item) => [item.authoring_id, true])));
      }
      if (repairIssueKey) {
        setNumericRepairFeedback({
          issueKey: repairIssueKey,
          message: targetRepair && result.reused_existing_proposal
            ? "已找到严格匹配的待审参数，免费重新验证完成；没有调用模型。请在数值审核区确认后写入草稿。"
            : result.provider_call_count === 0
              ? "已复用当前数值参数，免费验证完成；没有调用模型。请在数值审核区审核。"
              : "单项 AI 数值建议已生成并进入审核；其他参数与机制未修改。",
        });
      }
      const previousAttempt = candidateParentAttemptId ? mechanicReviews.find((item) => item.target_id === targetConstellationId)?.attempt_id : numericProposal?.attempt_id;
      reviewNavigation.complete(operation, result.attempt_id !== previousAttempt ? `${candidateParentAttemptId ? "mechanic" : "numeric"}:${result.attempt_id}` : undefined);
      setMessage(candidateParentAttemptId
        ? `${workLabel}已保存为修改建议；请对比后接受或拒绝，原候选尚未改变。`
        : `${workLabel}提案已返回并保存，检查修改后可直接接受。`);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${workLabel}提案已显示；任务记录刷新失败，系统没有重复请求。`);
      }
      return true;
    } catch (caught) {
      reviewNavigation.fail(operation, caught instanceof Error ? caught.message : "修改提案未完成，原内容和候选保留。");
      setMessage(caught instanceof Error ? caught.message : "数值提案未完成；草稿未修改。");
      if (repairIssueKey) {
        setNumericRepairFeedback({issueKey: repairIssueKey, message: caught instanceof Error ? caught.message : "局部数值修复失败；草稿与已有提案均保留。"});
      }
      return false;
    } finally {
      setBusy(false);
      if (redesignExisting) setRedesigningConstellations(false);
    }
  }
  async function reviewConstellationMechanic(review: ConstellationModification, decision: "APPLY" | "REJECT") {
    if (!record || busy) return;
    if (dirty.current) { setMessage("请先保存当前手动编辑；机制修改建议仍保留。"); return; }
    setBusy(true);
    try {
      const response = await fetch(`${url}/proposals/${review.attempt_id}/constellations/review`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({expected_revision: record.revision, decision}),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.error?.message ?? "修改审核失败；原候选和建议均已保留。");
      }
      const result = await response.json() as {draft: AuthoringDraftRecord; generation_run: CombatSkillKitGenerationRunV2};
      setMechanicReviewOverride(null);
      onRunRefresh(result.generation_run);
      setMessage(decision === "APPLY" ? `${review.target_id} 机制修改已更新到原待审候选；未接受整条命座。` : "已拒绝机制修改；原待审候选保持不变。");
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "机制修改审核失败；原内容仍保留。");
    } finally { setBusy(false); }
  }
  async function acceptDraft(
    nextDraft: AuthoringDraftRecord["draft"],
    expectedRevision: number,
    repairContext?: {issueId: string; slot: string; fieldPath: string | null},
    returnTo?: {step: AuthoringProductStep; slot?: CombatSkillSlotV2; numericId?: string; constellationId?: string},
    numericAcceptance?: {attemptId: string; valueIds: string[]},
  ) {
    if (!record || record.revision !== expectedRevision || dirty.current) { setMessage("草稿已变化，请先保存并重新生成提案。"); return false; }
    setBusy(true);
    try {
      const response = await fetch(url, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
        expected_revision: expectedRevision,
        base_draft: baseDraft.current ?? record.draft,
        draft: nextDraft,
        confirm_mechanic_text_slots: confirmedMechanicTextSlots.filter((slot) => {
          const before = (baseDraft.current ?? record.draft).skills[slot];
          const after = nextDraft.skills[slot];
          return Boolean(before && after && (
            before.trigger !== after.trigger
            || JSON.stringify(before.actions) !== JSON.stringify(after.actions)
          ));
        }),
        ...(confirmStatesAsWording ? {confirm_states_as_wording: true} : {}),
        ...(numericAcceptance ? {
          accepted_numeric_proposal_id: numericAcceptance.attemptId,
          accepted_numeric_value_ids: numericAcceptance.valueIds,
        } : {}),
      })});
      if (!response.ok) throw new Error("conflict");
      const checked = await response.json() as AuthoringDraftRecord;
      const slotLabel = repairContext ? SLOTS.find((slot) => slot.id === repairContext.slot)?.label ?? repairContext.slot : null;
      const slotIssues = repairContext
        ? checked.validation.issues.filter((issue) => issue.field_path === `skills.${repairContext.slot}` || issue.field_path.startsWith(`skills.${repairContext.slot}.`))
        : [];
      const targetPassed = repairContext ? slotIssues.length === 0 : checked.validation.status === "PASSED";
      const validationStatus: RepairCenterStatus = repairContext
        ? targetPassed ? "REVALIDATED" : "REVALIDATION_FAILED"
        : checked.validation.status === "PASSED" ? "REVALIDATED" : "REVALIDATION_FAILED";
      const nextProductAction = checked.completion_plan?.needs_constellations
        ? "生成六命座"
        : checked.completion_plan?.needs_numeric_values ? "设计数值" : "进入审核定稿";
      const remaining = checked.validation.issues.map((issue) => issue.message);
      const remainingSummary = remaining.map((message) => message.replace(/[。.!?！？]+$/u, "")).join("；");
      const validationMessage = repairContext
        ? !targetPassed
          ? `修改已保存，但${slotLabel}仍有校验问题：${slotIssues.map((issue) => issue.message).join("；") || "原失败字段仍未通过"}`
          : `修改已保存，${slotLabel}已通过当前 Authoring Draft 校验。${checked.validation.status === "PASSED" ? `可以${nextProductAction}。` : `当前草稿仍有 ${remaining.length} 项实际问题：${remainingSummary}。`}${repairContext.fieldPath ? "历史生成阶段失败仍保留在任务历史中；机制 GAP 状态独立。" : ""}`
        : checked.validation.status === "PASSED"
          ? "提案已接受并自动保存；当前创作草稿契约校验通过。最终设计审核与机制验证保持独立。"
          : `提案已接受并自动保存；当前草稿仍有 ${remaining.length} 项未通过：${remaining.join("；")}`;
      baseDraft.current = structuredClone(checked.draft);
      dirty.current = false;
      reportedDirty.current = false;
      setConfirmedMechanicTextSlots([]);
      setConfirmStatesAsWording(false);
      setRecord(checked);
      setRequestedProductStep(returnTo?.step ?? (repairContext ? "skills" : null));
      if (returnTo?.slot) setSelectedSkillSlot(returnTo.slot);
      if (returnTo?.numericId) {
        setActiveNumericId(returnTo.numericId);
        setActiveNumericGroupId(numericGroupId(returnTo.numericId));
      }
      if (returnTo?.constellationId) setActiveConstellationId(returnTo.constellationId);
      setMessage(validationMessage);
      onCompletionProgress(null);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${validationMessage} 调用历史刷新失败；草稿和校验结果已保存。`);
      }
      if (repairContext) onRepairEvent({issueId: repairContext.issueId, status: validationStatus, message: validationMessage});
      return true;
    } catch {
      setMessage("草稿已变化或保存失败；提案没有应用。");
      if (repairContext) onRepairEvent({issueId: repairContext.issueId, status: "REVALIDATION_FAILED", message: "草稿保存发生修订冲突或服务错误；请重新读取草稿。系统没有宣称校验通过。"});
      return false;
    } finally { setBusy(false); }
  }

  async function resolveConstellationItems(
    resolutions: Record<string, "apply_ai" | "keep_current" | "reject">,
  ) {
    if (!record || !numericProposal?.attempt_id || dirty.current || busy) {
      if (dirty.current) setMessage("请先保存当前草稿修改，再处理命座提案。");
      return false;
    }
    if (Object.keys(resolutions).some((id) => proposalConstellationEdits[`${numericProposal.attempt_id}:${id}`])) {
      setMessage("请先保存对应命座的候选修改，再接受或拒绝提案。");
      return false;
    }
    setBusy(true);
    try {
      const response = await fetch(
        `${url}/proposals/${encodeURIComponent(numericProposal.attempt_id)}/constellations/resolve`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({expected_revision: record.revision, resolutions}),
        },
      );
      if (response.status === 409) {
        const refreshedDraft = await fetch(url);
        if (refreshedDraft.ok) {
          const latest = await refreshedDraft.json() as AuthoringDraftRecord;
          baseDraft.current = structuredClone(latest.draft);
          setRecord(latest);
          dirty.current = false;
          reportedDirty.current = false;
        }
        try {
          onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
        } catch {
          setMessage("草稿刚刚发生并发更新；当前版本已重新读取，提案仍保留。请检查最新差异后再选择。");
          return false;
        }
        setMessage("草稿刚刚发生并发更新；当前版本已重新读取，提案仍保留。请检查最新差异后再选择。");
        return false;
      }
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {detail?: string; error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? body?.detail ?? "命座处理未完成；当前草稿保持不变。");
      }

      const saved = await response.json() as AuthoringDraftRecord & {
        constellation_resolution?: {resolutions?: Record<string, "APPLIED" | "KEPT_CURRENT" | "REJECTED">};
      };
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      dirty.current = false;
      reportedDirty.current = false;
      setRequestedProductStep("constellations");
      const choices = Object.entries(resolutions).map(([id, choice]) =>
        choice === "keep_current" ? `${id} 保留当前内容`
          : choice === "reject" ? `${id} 已拒绝建议`
            : `${id} 已应用 AI 建议`,
      );
      setProposalConstellationEdits((current) => {
        const next = {...current};
        for (const id of Object.keys(resolutions)) delete next[`${numericProposal.attempt_id}:${id}`];
        return next;
      });
      setMessage(`${choices.join("；")}，已自动保存。`);
      try {
        const refreshedRun = await apiClient.getCombatSkillKitGenerationRun(run.run_id);
        setNameProposalOverride(constellationNameProposalForTarget(refreshedRun, activeConstellationId));
        onRunRefresh(refreshedRun);
      } catch {
        setNameProposalOverride(null);
        setMessage(`${choices.join("；")}，草稿已自动保存；提案状态刷新失败，刷新页面即可恢复。`);
      }
      return true;
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "命座处理未完成；草稿保持不变。");
      return false;
    } finally {
      setBusy(false);
    }
  }

  function editProposalConstellation(
    targetId: string,
    field: "name" | "effect",
    value: string,
  ) {
    if (!numericProposal?.attempt_id) return;
    const key = `${numericProposal.attempt_id}:${targetId}`;
    setProposalConstellationEdits((current) => ({
      ...current,
      [key]: {...current[key], [field]: value},
    }));
    setNumericProposal((current) => current ? {
      ...current,
      numeric: {
        ...current.numeric,
        constellations: current.numeric.constellations.map((item) =>
          item.id === targetId ? {...item, [field]: value} : item,
        ),
      },
    } : current);
  }

  async function saveProposalConstellation(targetId: string) {
    if (!record || !numericProposal?.attempt_id || busy) return false;
    const key = `${numericProposal.attempt_id}:${targetId}`;
    const edits = proposalConstellationEdits[key];
    if (!edits || Object.keys(edits).length === 0) return true;
    setBusy(true);
    try {
      const response = await fetch(
        `${url}/proposals/${encodeURIComponent(numericProposal.attempt_id)}/constellations/${encodeURIComponent(targetId)}`,
        {
          method: "PUT",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({expected_revision: record.revision, ...edits}),
        },
      );
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}; detail?: string} | null;
        throw new Error(body?.error?.message ?? body?.detail ?? "候选修改未保存；草稿没有变化。");
      }
      const saved = await response.json() as AuthoringNumericProposal;
      setNumericProposal(saved);
      setProposalConstellationEdits((current) => {
        const next = {...current};
        delete next[key];
        return next;
      });
      setMessage(`${targetId} 的待审候选已保存；正式草稿尚未改变。`);
      try {
        const refreshedRun = await apiClient.getCombatSkillKitGenerationRun(run.run_id);
        setNameProposalOverride(constellationNameProposalForTarget(refreshedRun, targetId));
        onRunRefresh(refreshedRun);
      } catch {
        setNameProposalOverride(null);
        setMessage(`${targetId} 的待审候选已保存；刷新任务记录失败，刷新页面后可恢复。`);
      }
      return true;
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "候选修改保存失败；正式草稿保持不变。请刷新后检查修订。 ");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function finalizeDesign(acceptRuntimeGaps: boolean) {
    if (!record || dirty.current) {
      setMessage("先保存当前修改，再确认创作定稿；草稿没有定稿。 ");
      return;
    }
    setBusy(true);
    let fieldIssueMessage: string | null = null;
    try {
      const draftUrl = `/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`;
      const response = await fetch(`${draftUrl}/finalize`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({expected_revision: record.revision, accept_runtime_gaps: acceptRuntimeGaps}),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {
          error?: {message?: string; details?: {issues?: Array<{field_path?: string; message?: string}>}};
        } | null;
        const issue = body?.error?.details?.issues?.[0];
        if (issue?.field_path) {
          fieldIssueMessage = issue.message ?? null;
          if (issue.field_path.startsWith("skills.")) {
            setRequestedProductStep("skills");
            const slot = issue.field_path.split(".")[1];
            if (SLOTS.some((item) => item.id === slot)) setSelectedSkillSlot(slot as CombatSkillSlotV2);
          } else if (issue.field_path.includes("constellations")) {
            setRequestedProductStep("constellations");
            const constellation = issue.field_path.match(/C[1-6]/)?.[0];
            if (constellation) setActiveConstellationId(constellation);
          } else if (issue.field_path.startsWith("numeric.")) {
            setRequestedProductStep("numbers");
          } else if (issue.field_path === "core_concept") {
            setRequestedProductStep("role");
          } else {
            setRequestedProductStep("review");
          }
        }
        throw new Error(body?.error?.message ?? "作品还未满足创作定稿条件。请处理当前未完成项后重试。");
      }
      const finalized = await response.json() as AuthoringDraftRecord;
      if (!finalized.creative_finalized || finalized.draft.finalization?.status !== "FINALIZED") {
        throw new Error("服务未返回与当前修订绑定的创作定稿；Authoring Draft 保持可恢复。");
      }
      baseDraft.current = structuredClone(finalized.draft);
      dirty.current = false;
      reportedDirty.current = false;
      setRecord(finalized);
      setRequestedProductStep("review");
      setFormalDesignOpen(false);
      setMessage("创作设计已定稿并保存在 Authoring Draft；尚未编译或验证，正式 Canon 未改变。");
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage("创作设计已定稿并保存在 Authoring Draft；任务历史刷新失败，定稿仍可读取。");
      }
    } catch (caught) {
      const failureMessage = caught instanceof Error ? caught.message : "设计定稿失败。";
      try {
        const refreshedResponse = await fetch(`/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`);
        if (refreshedResponse.ok) {
          const refreshed = await refreshedResponse.json() as AuthoringDraftRecord;
          if (refreshed.creative_finalized) {
            baseDraft.current = structuredClone(refreshed.draft);
            dirty.current = false;
            reportedDirty.current = false;
            setRecord(refreshed);
            setRequestedProductStep("review");
            setMessage("已恢复当前 Authoring Draft 的创作定稿状态；Runtime 仍待单独编译和验证。");
            return;
          }
        }
      } catch {
        // Keep the original request failure visible when a read-back is unavailable.
      }
      const detail = fieldIssueMessage ?? failureMessage;
      setMessage(`${detail} 创作草稿保持可恢复，Canon 未修改。`);
    } finally {
      setBusy(false);
    }
  }

  async function compileRuntimeCandidate() {
    if (!record || dirty.current) {
      setMessage("先保存当前修改并完成创作定稿，再编译 Runtime 候选。");
      return;
    }
    setBusy(true);
    try {
      const response = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}/compile`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({expected_revision: record.revision}),
        },
      );
      const body = await response.json().catch(() => null) as {
        runtime_draft?: {draft_id: string};
        error?: {message?: string};
      } | null;
      if (!response.ok) {
        throw new Error(body?.error?.message ?? `Runtime 编译失败（HTTP ${response.status}）；创作定稿保持不变。`);
      }
      const refreshedResponse = await fetch(`/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`);
      if (refreshedResponse.ok) {
        const refreshed = await refreshedResponse.json() as AuthoringDraftRecord;
        setRecord(refreshed);
      }
      setMessage(body?.runtime_draft?.draft_id
        ? `Runtime 候选已编译：${body.runtime_draft.draft_id}。尚未验证，也未写入 Canon。`
        : "Runtime 候选已编译。尚未验证，也未写入 Canon。");
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "Runtime 编译失败；创作定稿保持不变。");
    } finally {
      setBusy(false);
    }
  }

  async function continueEditing() {
    if (!record) return;
    const reopened = await acceptDraft({...record.draft}, record.revision);
    if (reopened) {
      setRequestedProductStep("skills");
      setMessage("作品已重新打开为可编辑草稿；原有设计内容保持不变。保存修改后需重新确认定稿。");
    }
  }

  async function runGuidedCompletion(request: GuidedCompletionRequest) {
    if (request.runId !== run.run_id) return;
    if (!providerReady || dirty.current) {
      const message = !providerReady
        ? "当前模型配置不可用；没有发送请求。请先检查模型设置。"
        : "当前有未保存的手动修改。先保存后再继续，避免覆盖正在编辑的内容。";
      setMessage(message);
      onCompletionProgress({
        status: "PARTIAL",
        currentStep: "生成未启动",
        nextStep: "处理当前草稿状态",
        completedSteps: [],
        totalSteps: request.skillSlots.length + Number(request.includeConstellations) + Number(request.includeNumeric),
        callsUsed: 0,
        maxCalls: request.maxCalls,
        resultMessage: message,
      });
      return;
    }
    if (!record) {
      const message = "当前创作草稿尚未载入；没有发送请求。请重新读取草稿后继续。";
      setMessage(message);
      onCompletionProgress({
        status: "PARTIAL",
        currentStep: "草稿未载入",
        nextStep: "重新读取草稿",
        completedSteps: [],
        totalSteps: request.skillSlots.length + Number(request.includeConstellations) + Number(request.includeNumeric),
        callsUsed: 0,
        maxCalls: request.maxCalls,
        resultMessage: message,
      });
      return;
    }

    stopGuidedCompletion.current = false;
    setBusy(true);
    const completedSteps: string[] = [];
    let callsUsed = 0;
    const callsBefore = authoringProviderCallsUsed(run.audits);
    let totalSteps = request.skillSlots.length + Number(request.includeConstellations) + Number(request.includeNumeric);
    let currentStep = "正在检查已保存的设计";
    let activePlanIndex: number | null = null;
    const plannedSteps = [
      ...request.skillSlots.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot),
      ...(request.includeConstellations ? ["六命座"] : []),
      ...(request.includeNumeric ? ["数值设计"] : []),
    ];
    const reportProgress = (status: GuidedCompletionProgress["status"], resultMessage?: string) => {
      const nextStep = status === "WAITING_REVIEW"
        ? "审核数值与命座提案"
        : status === "COMPLETED"
          ? "审核完整角色设计"
          : status === "CANCELLED"
            ? "继续处理剩余内容"
            : status === "PARTIAL"
              ? "查看保留成果与诊断"
              : plannedSteps[activePlanIndex === null ? completedSteps.length : activePlanIndex + 1]
                ?? "检查已保存成果";
      onCompletionProgress({status, currentStep, nextStep, completedSteps: [...completedSteps], totalSteps, callsUsed, maxCalls: request.maxCalls, resultMessage});
    };
    let numericReviewOperation: ReturnType<typeof reviewNavigation.start> = null;
    const loadDraft = async () => {
      const response = await fetch(url);
      if (!response.ok) throw new Error("无法重新读取创作草稿；没有发起新的生成请求。");
      return await response.json() as AuthoringDraftRecord;
    };
    const refreshRun = async () => {
      try {
        const latest = await apiClient.getCombatSkillKitGenerationRun(run.run_id);
        onRunRefresh(latest);
        callsUsed = Math.max(0, authoringProviderCallsUsed(latest.audits) - callsBefore);
        return latest;
      } catch {
        setMessage("草稿已保存，但调用记录暂时无法刷新；系统没有重复发送请求。");
        return null;
      }
    };
    const saveAndVerify = async (current: AuthoringDraftRecord, nextDraft: AuthoringDraftRecord["draft"]) => {
      const response = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({expected_revision: current.revision, base_draft: current.draft, draft: nextDraft}),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? "草稿保存冲突；没有覆盖较新的编辑。已完成内容仍保留。");
      }
      const saved = await loadDraft();
      baseDraft.current = structuredClone(saved.draft);
      dirty.current = false;
      reportedDirty.current = false;
      setRecord(saved);
      return saved;
    };

    reportProgress("RUNNING");
    try {
      let current = await loadDraft();
      const missingSkills = current.completion_plan?.missing_skill_slots
        ?? current.missing_slots.filter((slot) => SLOTS.some((item) => item.id === slot));
      const missingCoreConcept = current.completion_plan?.missing_core_concept ?? current.missing_slots.includes("core_concept");
      const needsConstellations = current.completion_plan?.needs_constellations ?? false;
      const needsNumeric = current.completion_plan?.needs_numeric_values
        ?? (current.product_status === "NEEDS_AI_COMPLETION" && missingSkills.length === 0 && !missingCoreConcept);
      const notAuthorizedSkills = missingSkills.filter((slot) => !request.skillSlots.includes(slot));
      if (missingCoreConcept || notAuthorizedSkills.length > 0 || (request.includeNumeric && needsConstellations)) {
        setMessage("草稿在授权后发生变化；本次没有扩大生成范围。请检查最新计划后再继续。");
        reportProgress("PARTIAL");
        return;
      }
      if (request.redesignNumeric && !(current.draft.numeric?.values.length)) {
        setMessage("当前草稿没有已保存的数值参数可供重设计；草稿保持不变，没有发送请求。");
        reportProgress("PARTIAL");
        return;
      }
      if (request.includeConstellations && !needsConstellations) {
        setMessage("C1–C6 已由其他操作补齐；本次没有发起模型调用。");
        reportProgress("COMPLETED");
        return;
      }
      if (request.includeNumeric && !needsNumeric && !request.redesignNumeric) {
        setMessage("技能与命座数值已由其他操作补齐；本次没有发起模型调用。");
        reportProgress("COMPLETED");
        return;
      }
      totalSteps = missingSkills.length
        + Number(needsConstellations && request.includeConstellations)
        + Number((needsNumeric && request.includeNumeric) || request.redesignNumeric);
      if (totalSteps === 0) {
        setMessage("草稿已由其他操作补齐；没有产生新的模型调用。");
        reportProgress("COMPLETED");
        return;
      }

      for (const [planIndex, slot] of request.skillSlots.entries()) {
        if (stopGuidedCompletion.current) {
          currentStep = "已停止后续补全";
          setMessage(`已停止后续请求；已保存：${completedSteps.join("、") || "本次没有新增内容"}。`);
          reportProgress("CANCELLED");
          return;
        }
        current = await loadDraft();
        if (!current.missing_slots.includes(slot)) {
          completedSteps.push(`${SLOTS.find((item) => item.id === slot)?.label ?? slot}（已存在）`);
          continue;
        }
        if (dirty.current) throw new Error("你在生成期间修改了草稿；系统停止后续请求，避免覆盖未保存编辑。");
        const label = SLOTS.find((item) => item.id === slot)?.label ?? slot;
        activePlanIndex = planIndex;
        currentStep = `正在补全 ${label}`;
        reportProgress("RUNNING");
        const response = await fetch(`${url}/propose-skill`, {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({slot, instruction, expected_revision: current.revision, allow_unapplied_retry: true}),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => null) as {error?: {message?: string; details?: Record<string, unknown>}} | null;
          const reportedCalls = body?.error?.details?.provider_call_count;
          retainNumericFailure(body?.error?.details);
          if (typeof reportedCalls === "number" && Number.isInteger(reportedCalls) && reportedCalls > 0) {
            callsUsed = Math.min(request.maxCalls, callsUsed + reportedCalls);
          }
          await refreshRun();
          throw new Error(body?.error?.message ?? `${label} 未能生成；已保存内容仍保留。`);
        }
        const proposal = await response.json() as {skill: AuthoringDraftSkill; provider_call_count?: number};
        const successfulCalls = typeof proposal.provider_call_count === "number" && Number.isInteger(proposal.provider_call_count) && proposal.provider_call_count > 0
          ? proposal.provider_call_count
          : 1;
        callsUsed = Math.min(request.maxCalls, callsUsed + successfulCalls);
        await refreshRun();
        if (dirty.current) {
          setProposal({slot, expected_revision: current.revision, skill: proposal.skill});
          throw new Error(`${label} 生成期间草稿有修改；提案保留供检查，没有应用或覆盖编辑。`);
        }
        const latest = await loadDraft();
        if (!latest.missing_slots.includes(slot)) {
          current = latest;
          baseDraft.current = structuredClone(latest.draft);
          setRecord(latest);
          completedSteps.push(`${label}（已有内容未覆盖）`);
          activePlanIndex = null;
          continue;
        }
        current = await saveAndVerify(latest, {
          ...latest.draft,
          skills: {...latest.draft.skills, [slot]: proposal.skill},
        });
        completedSteps.push(label);
        activePlanIndex = null;
        currentStep = `已保存 ${label}`;
        setMessage(`${label} 已生成并保存到可编辑草稿；其他技能保持不变。`);
        reportProgress("RUNNING");
        await refreshRun();
      }

      current = await loadDraft();
      const constellationsStillMissing = current.completion_plan?.needs_constellations ?? false;
      const numericStillMissing = current.completion_plan?.needs_numeric_values
        ?? (current.product_status === "NEEDS_AI_COMPLETION" && current.missing_slots.length === 0);
      const proposalScope = request.includeConstellations
        ? "constellations"
        : request.includeNumeric ? "numbers" : null;
      const requestedStageStillMissing = proposalScope === "constellations"
        ? constellationsStillMissing
        : proposalScope === "numbers" && (numericStillMissing || request.redesignNumeric);
      if (proposalScope && requestedStageStillMissing) {
        if (stopGuidedCompletion.current) {
          currentStep = "已停止后续补全";
          setMessage(`已停止后续请求；已保存：${completedSteps.join("、") || "此前草稿内容"}。`);
          reportProgress("CANCELLED");
          return;
        }
        activePlanIndex = request.skillSlots.length;
        currentStep = proposalScope === "constellations" ? "正在设计 C1–C6" : "正在设计数值与成长";
        reportProgress("RUNNING");
        numericReviewOperation = reviewNavigation.start(
          `guided-${proposalScope}`,
          `正在依据已保存修订 ${current.revision} 生成${proposalScope === "numbers" ? "数值" : "命座"}提案；当前草稿和其他待审候选保持不变。`,
        );
        if (!numericReviewOperation) {
          throw new Error("已有审核导航正在处理其他结果；本次数值提案没有发送。");
        }
        const response = await fetch(`${url}/propose-numeric`, {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({instruction, expected_revision: current.revision, allow_unapplied_retry: true, proposal_scope: proposalScope, redesign_existing: request.redesignNumeric}),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => null) as {error?: {message?: string; details?: Record<string, unknown>}} | null;
          const reportedCalls = body?.error?.details?.provider_call_count;
          if (typeof reportedCalls === "number" && Number.isInteger(reportedCalls) && reportedCalls > 0) {
            callsUsed = Math.min(request.maxCalls, callsUsed + reportedCalls);
          }
          await refreshRun();
          throw new Error(numericGenerationErrorMessage(
            body?.error,
            `${proposalScope === "constellations" ? "六命座" : "数值设计"}未能生成；已保存内容仍保留。`,
          ));
        }
        const numericResult = await response.json() as {attempt_id: string; expected_revision: number; numeric: AuthoringNumeric; target_authoring_id: string | null; target_constellation_id: string | null; proposal_scope: "constellations" | "numbers"; completion_only: boolean; provider_call_count?: number};
        const successfulCalls = typeof numericResult.provider_call_count === "number" && Number.isInteger(numericResult.provider_call_count) && numericResult.provider_call_count > 0
          ? numericResult.provider_call_count
          : 1;
        callsUsed = Math.min(request.maxCalls, callsUsed + successfulCalls);
        setNumericProposal(numericResult);
        setNumericProposalSelections(Object.fromEntries(numericResult.numeric.values.map((item) => [item.authoring_id, true])));
        setRequestedProductStep(proposalScope === "constellations" ? "constellations" : "numbers");
        const refreshed = await refreshRun();
        reviewNavigation.complete(numericReviewOperation, `numeric:${numericResult.attempt_id}`);
        numericReviewOperation = null;
        activePlanIndex = null;
        currentStep = proposalScope === "constellations" ? "六命座提案等待审核" : "数值提案等待审核";
        const resultMessage = refreshed
          ? `${proposalScope === "constellations" ? "C1–C6" : "数值与成长"}提案已生成并显示；接受后只保存对应内容并自动校验。`
          : `${proposalScope === "constellations" ? "C1–C6" : "数值与成长"}提案已显示；调用记录刷新失败，未重复请求。接受后会自动保存。`;
        setMessage(resultMessage);
        reportProgress("WAITING_REVIEW", resultMessage);
        return;
      }

      currentStep = "角色草稿已补齐";
      setMessage(current.mechanism_status === "WITH_GAPS"
        ? "角色技能、数值与命座已补齐，可进入审核。机制 GAP 会保留展示，不会阻止审核。"
        : "角色技能、数值与命座已补齐，可进入审核与修改。草稿仍不等同于 Canon 写回。");
      reportProgress("COMPLETED");
      await refreshRun();
    } catch (caught) {
      currentStep = "补全已停止";
      const detail = caught instanceof Error ? caught.message : "当前步骤失败；已保存内容仍保留。";
      const resultMessage = caught instanceof TypeError
        ? "网络连接中断或服务无响应；系统没有自动重试。请先查看最新调用记录，再决定是否重新授权。已保存内容保留。"
        : `${detail}${completedSteps.length > 0 ? ` 已完成并保存：${completedSteps.join("、")}。` : ""}`;
      if (numericReviewOperation) reviewNavigation.fail(numericReviewOperation, detail);
      setMessage(resultMessage);
      reportProgress("PARTIAL", resultMessage);
      await refreshRun();
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!guidedCompletionRequest || guidedCompletionRequest.runId !== run.run_id || !record) return;
    if (handledGuidedCompletion.current === guidedCompletionRequest.id) return;
    handledGuidedCompletion.current = guidedCompletionRequest.id;
    void runGuidedCompletion(guidedCompletionRequest);
    // A request ID makes the paid dispatch one-shot across rerenders and draft refreshes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guidedCompletionRequest, record, run.run_id]);
  function updateSkill(slot: string, field: "name" | "description" | "trigger" | "actions", value: string) {
    dirty.current = true;
    if (!reportedDirty.current) {
      reportedDirty.current = true;
      onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
    }
    if (field === "trigger" || field === "actions") {
      setConfirmedMechanicTextSlots((current) => current.filter((item) => item !== slot));
    }
    setRecord((current) => {
      if (!current) return current;
      const prior = current.draft.skills[slot] ?? {name: "", description: "", trigger: "", actions: []};
      const skill = {...prior, [field]: field === "actions" ? value.split("\n") : value};
      let rStatus = current.draft.r_status;
      if (slot === "r") {
        const complete = skill.name.trim() && skill.description.trim() && skill.trigger.trim() && skill.actions.some((action) => action.trim());
        rStatus = complete ? "DEFINED" : "UNKNOWN";
      }
      return {...current, draft: {...current.draft, r_status: rStatus, skills: {...current.draft.skills, [slot]: skill}}};
    });
  }
  function updateConstellationField(id: string, field: "name" | "effect", value: string) {
    dirty.current = true;
    if (!reportedDirty.current) {
      reportedDirty.current = true;
      onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
    }
    setRecord((current) => {
      if (!current) return current;
      if (!current.draft.numeric && current.draft.stage_c_proposal) {
        const stageC = current.draft.stage_c_proposal;
        const entries = Array.isArray(stageC.constellations) ? [...stageC.constellations] : [];
        const existingIndex = entries.findIndex((item) => asRecord(item)?.id === id);
        const existing = existingIndex >= 0 ? asRecord(entries[existingIndex]) : null;
        const next = {...(existing ?? {id, name: "", effect: ""}), [field]: value};
        if (existingIndex >= 0) entries[existingIndex] = next;
        else entries.push(next);
        return {...current, draft: {...current.draft, stage_c_proposal: {...stageC, constellations: entries}}};
      }
      const numeric = current.draft.numeric ?? {
        schema_version: "combat_authoring_numeric_ir_v1",
        values: [],
        constellations: [],
        rotations: [],
      };
      const existing = numeric.constellations.find((item) => item.id === id) ?? {id, name: "", effect: ""};
      const nextConstellation = {...existing, [field]: value};
      const constellations = numeric.constellations.filter((item) => item.id !== id);
      constellations.push(nextConstellation);
      const order = new Map(Array.from({length: 6}, (_, index) => [`C${index + 1}`, index]));
      const nextNumeric = {
        ...numeric,
        constellations: constellations.sort((left, right) => (order.get(left.id) ?? 99) - (order.get(right.id) ?? 99)),
      };
      return {...current, draft: {...current.draft, numeric: nextNumeric}};
    });
  }
  function draftWithName(
    source: AuthoringDraftRecord["draft"],
    targetType: "skill" | "constellation",
    targetId: string,
    name: string,
  ): AuthoringDraftRecord["draft"] {
    const next = structuredClone(source);
    if (targetType === "skill") {
      const skill = next.skills[targetId] ?? {name: "", description: "", trigger: "", actions: []};
      next.skills = {...next.skills, [targetId]: {...skill, name}};
      return next;
    }
    if (!next.numeric && next.stage_c_proposal) {
      const stageC = next.stage_c_proposal;
      const constellations = Array.isArray(stageC.constellations) ? [...stageC.constellations] : [];
      const index = constellations.findIndex((value) => asRecord(value)?.id === targetId);
      const current = index >= 0 ? asRecord(constellations[index]) : null;
      const replacement = {...(current ?? {id: targetId, name: "", effect: ""}), name};
      if (index >= 0) constellations[index] = replacement;
      else constellations.push(replacement);
      next.stage_c_proposal = {...stageC, constellations};
      return next;
    }
    const numeric = next.numeric ?? {schema_version: "combat_authoring_numeric_ir_v1", values: [], constellations: [], rotations: []};
    const existing = numeric.constellations.find((item) => item.id === targetId) ?? {id: targetId, name: "", effect: ""};
    const constellations = numeric.constellations.filter((item) => item.id !== targetId);
    constellations.push({...existing, name});
    const order = new Map(Array.from({length: 6}, (_, index) => [`C${index + 1}`, index]));
    next.numeric = {...numeric, constellations: constellations.sort((left, right) => (order.get(left.id) ?? 99) - (order.get(right.id) ?? 99))};
    return next;
  }
  async function saveNameOnly(targetType: "skill" | "constellation", targetId: string, name: string) {
    if (!record || busy || !baseDraft.current) return;
    const savedBase = baseDraft.current;
    const nextSavedDraft = draftWithName(savedBase, targetType, targetId, name);
    if (JSON.stringify(nextSavedDraft) === JSON.stringify(savedBase)) return;
    setBusy(true);
    try {
      const response = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({expected_revision: record.revision, base_draft: savedBase, draft: nextSavedDraft}),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? "名称保存失败；当前其他设计保持不变。");
      }
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      const localDraft = draftWithName(record.draft, targetType, targetId, name);
      const stillDirty = JSON.stringify(localDraft) !== JSON.stringify(saved.draft);
      dirty.current = stillDirty;
      if (stillDirty && !reportedDirty.current) {
        reportedDirty.current = true;
        onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
      } else if (!stillDirty) {
        reportedDirty.current = false;
      }
      setRecord({...saved, draft: localDraft});
      setMessage(stillDirty
        ? "名称已保存；其他未保存修改仍留在编辑器中，请保存后继续。"
        : "名称已保存；技能机制、效果、数值和稳定 ID 保持不变。");
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage("名称已保存并更新；任务记录刷新失败，草稿内容仍已持久化。");
      }
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "名称保存失败；当前草稿保持不变。");
    } finally {
      setBusy(false);
    }
  }
  async function proposeName(
    targetType: "skill" | "constellation" | "skill_group" | "constellation_group",
    targetId: string | null,
    sourceConstellationProposalAttemptId: string | null = null,
    replacePending = false,
    originSource?: string,
  ) {
    if (!record || busy) return;
    const targetLabel = targetType === "skill_group"
      ? "整组技能名称"
      : targetType === "constellation_group"
        ? "整组六命座名称"
        : targetType === "constellation"
        ? `${targetId} 命座名称`
        : `${SLOTS.find((slot) => slot.id === targetId)?.label ?? targetId} 技能名称`;
    if (!providerReady) {
      setMessage("当前模型配置不可用；没有发送名称请求。请先检查模型设置。");
      return;
    }
    if (dirty.current) {
      setMessage("请先保存当前修改，再生成名称候选；名称提案不会覆盖未保存内容。");
      return;
    }
    if (targetType === "constellation_group" && Object.keys(proposalConstellationEdits).length > 0) {
      setMessage("待审命座还有未保存的手动修改，请先保存对应候选；整组命名没有发起请求。");
      return;
    }
    if (
      sourceConstellationProposalAttemptId
      && targetId
      && proposalConstellationEdits[`${sourceConstellationProposalAttemptId}:${targetId}`]
    ) {
      setMessage(`请先保存 ${targetId} 的待审候选修改，再请求 AI 重新命名。`);
      return;
    }
    const skillNaming = targetType === "skill" || targetType === "skill_group";
    const callLimit = skillNaming ? 2 : 1;
    const regenerationNotice = skillNaming ? "仅在无合法候选且命中技能名硬禁止规则时，追加一次重新生成。" : "";
    if (!window.confirm(`AI 将为${targetLabel}生成候选名称，最多调用模型 ${callLimit} 次。${regenerationNotice}不会修改技能效果、机制、触发条件或数值。费用按 Provider 实际用量结算。继续吗？`)) return;
    const operation = reviewNavigation.start(originSource ?? `name:${targetId ?? targetType}`, `正在生成${targetLabel}建议，当前名称和已有候选保留。`);
    if (!operation) return;
    setBusy(true);
    try {
      const result = await apiClient.proposeCombatAuthoringName(run.run_id, {
        target_type: targetType,
        target_id: targetId,
        expected_revision: record.revision,
        style_theme: nameStyleTheme,
        preference: namePreference,
        naming_intent: namingIntent,
        ...(replacePending && nameProposal ? {replace_attempt_id: nameProposal.attempt_id} : {}),
        ...(sourceConstellationProposalAttemptId
          ? {source_constellation_proposal_attempt_id: sourceConstellationProposalAttemptId}
          : {}),
      });
      setNameProposalOverride(result);
      setNameSelections(Object.fromEntries(result.proposal.items.map((item) => [item.target_id, 0])));
      setGroupNameDrafts({});
      setGroupNameTargetSelection(Object.fromEntries(result.proposal.items.map((item) => [item.target_id, true])));
      const isConstellationTarget = targetType === "constellation" || targetType === "constellation_group";
      if (reviewNavigation.isCurrent(operation)) {
        setRequestedProductStep(isConstellationTarget ? "constellations" : "skills");
        if (targetType === "skill" && targetId && SLOTS.some((slot) => slot.id === targetId)) setSelectedSkillSlot(targetId as CombatSkillSlotV2);
        if (targetType === "constellation" && targetId) setActiveConstellationId(targetId);
      }
      if (targetType === "constellation_group" && reviewNavigation.isCurrent(operation)) {
        const firstTarget = result.proposal.items[0]?.target_id;
        if (firstTarget) setActiveConstellationId(firstTarget);
      }
      const alreadyKnown = nameProposalOverride?.attempt_id === result.attempt_id
        || run.authoring_name_proposals?.some((item) => item.attempt_id === result.attempt_id);
      reviewNavigation.complete(operation, !alreadyKnown ? `name:${result.attempt_id}:${targetId ?? "group"}` : undefined);
      setMessage("名称候选已保存，可在当前技能或命座区域预览并选择；作品尚未改变。");
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage("名称候选已持久化并显示；任务记录刷新失败，系统没有重复调用模型。");
      }
    } catch (caught) {
      reviewNavigation.fail(operation, caught instanceof Error ? caught.message : "名称建议生成失败，原候选保留。");
      setMessage(caught instanceof Error ? caught.message : "名称候选生成失败；当前作品未修改。");
    } finally {
      setBusy(false);
    }
  }
  async function applyNameCandidate(targetId: string) {
    if (!record || !nameProposal || busy) return;
    if (nameProposal.target_type === "constellation_group") {
      const item = nameProposal.proposal.items.find((entry) => entry.target_id === targetId);
      if (!item) return;
      const preferredIndex = nameSelections[targetId] ?? 0;
      const candidateIndex = item.candidates[preferredIndex] && nameCandidateAvailable(nameProposal, item.candidates[preferredIndex])
        ? preferredIndex
        : item.candidates.findIndex((candidate) => nameCandidateAvailable(nameProposal, candidate));
      if (candidateIndex < 0) {
        setMessage(`${targetId} 没有可应用的名称候选。`);
        return;
      }
      await applyNameSelections([{
        target_id: targetId,
        candidate_index: candidateIndex,
        decision: "APPLY",
      }]);
      return;
    }
    const pendingConstellationTarget = nameProposal.source_constellation_proposal_attempt_id !== null
      && nameProposal.source_constellation_proposal_attempt_id !== undefined;
    const nameProposalRevision = pendingConstellationTarget
      ? nameProposal.current_draft_revision
      : nameProposal.latest_applied_revision;
    if (nameProposal.compatibility_status !== "CURRENT" || record.revision !== nameProposalRevision || dirty.current) {
      setMessage("名称提案绑定的草稿修订已变化；请先保存或重新生成，避免覆盖已有设计。");
      return;
    }
    const item = nameProposal.proposal.items.find((entry) => entry.target_id === targetId);
    if (!item) return;
    const preferredIndex = nameSelections[targetId] ?? 0;
    const candidateIndex = item.candidates[preferredIndex] && nameCandidateAvailable(nameProposal, item.candidates[preferredIndex])
      ? preferredIndex
      : item.candidates.findIndex((candidate) => nameCandidateAvailable(nameProposal, candidate));
    if (candidateIndex < 0) {
      setMessage("这组名称已失效，不能应用。可直接点击重新生成名称。");
      return;
    }
    setBusy(true);
    try {
      const result = await apiClient.applyCombatAuthoringName(run.run_id, nameProposal.attempt_id, {
        target_id: targetId,
        candidate_index: candidateIndex,
        expected_revision: record.revision,
      });
      const saved = result.draft as unknown as AuthoringDraftRecord;
      setNameProposalOverride(targetId.startsWith("C")
        ? constellationNameProposalForTarget(result.generation_run, targetId)
        : result.generation_run.authoring_name_proposals?.find((item) => item.attempt_id === nameProposal.attempt_id) ?? null);
      if (pendingConstellationTarget) {
        setNumericProposal(result.generation_run.authoring_numeric_proposal as AuthoringNumericProposal | null);
        setMessage(`名称“${item.candidates[candidateIndex].name}”已更新到待审 ${targetId}；创作草稿尚未接受此命座。`);
      } else {
        baseDraft.current = structuredClone(saved.draft);
        dirty.current = false;
        reportedDirty.current = false;
        setRecord(saved);
        setMessage(`名称“${saved.draft.skills[targetId]?.name ?? saved.draft.numeric?.constellations.find((entry) => entry.id === targetId)?.name ?? targetId}”已应用并保存。`);
        onDraftStatus(saved.validation.status === "PASSED" ? "REVALIDATED" : "REVALIDATION_FAILED",
          saved.validation.status === "PASSED" ? "名称已保存；当前草稿已重新校验通过。" : "名称已保存；校验结果已更新，机制与数值内容未改动。");
      }
      onRunRefresh(result.generation_run);
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "名称应用失败；现有草稿保持不变。");
    } finally {
      setBusy(false);
    }
  }

  function constellationNameSource(targetId: string): string | null {
    if (!nameProposal) return null;
    const sources = nameProposal.constellation_source_attempt_ids;
    if (sources && Object.prototype.hasOwnProperty.call(sources, targetId)) {
      return sources[targetId] ?? null;
    }
    return nameProposal.source_constellation_proposal_attempt_id ?? null;
  }

  function groupNameDraftKey(targetId: string): string {
    return `${nameProposal?.attempt_id ?? ""}:${targetId}`;
  }

  async function saveGroupNameCandidate(targetId: string, candidateIndex: number, value: string) {
    if (!record || !nameProposal || busy) return false;
    if (dirty.current) {
      setMessage("请先保存当前草稿修改，再保存命名候选。候选内容没有改变。");
      return false;
    }
    if (nameProposal.compatibility_status !== "CURRENT") {
      setMessage("批量命名绑定的内容已变化；请重新载入并重新生成名称建议。");
      return false;
    }
    const name = value.trim();
    if (!name) {
      setMessage(`${targetId} 名称不能为空。`);
      return false;
    }
    setBusy(true);
    try {
      const updated = await apiClient.updateCombatAuthoringNameCandidate(
        run.run_id,
        nameProposal.attempt_id,
        targetId,
        {expected_revision: record.revision, candidate_index: candidateIndex, name},
      );
      setNameProposalOverride(updated);
      setGroupNameDrafts((current) => ({...current, [groupNameDraftKey(targetId)]: name}));
      setMessage(`${targetId} 名称候选已保存到命名提案；待审机制和正式草稿均未改变。`);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${targetId} 名称候选已保存；任务记录刷新失败，草稿与命机制内容未改变。`);
      }
      return true;
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : `${targetId} 名称候选保存失败；现有内容保持不变。`);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function applyNameSelections(
    selections: Array<{target_id: string; candidate_index?: number; decision?: "APPLY" | "KEEP_CURRENT"}>,
  ) {
    if (!record || !nameProposal || nameProposal.target_type !== "constellation_group" || busy) return;
    if (dirty.current) {
      setMessage("请先保存当前草稿修改，再处理批量命名。现有候选保持不变。");
      return;
    }
    if (nameProposal.compatibility_status !== "CURRENT" || record.revision !== nameProposal.latest_applied_revision) {
      setMessage("批量命名绑定的草稿修订已变化；请重新载入后处理候选。");
      return;
    }
    if (!selections.length) {
      setMessage("请至少选择一个新名称，或逐项选择保留当前名称。");
      return;
    }
    setBusy(true);
    try {
      // Accepting an edited suggestion persists that proposal text first. A
      // later revision conflict leaves it reviewable, never writes a mechanism.
      for (const selection of selections) {
        if (selection.decision === "KEEP_CURRENT" || selection.candidate_index === undefined) continue;
        const item = nameProposal.proposal.items.find((entry) => entry.target_id === selection.target_id);
        const candidate = item?.candidates[selection.candidate_index];
        const editedName = groupNameDrafts[groupNameDraftKey(selection.target_id)];
        if (candidate && editedName !== undefined && editedName.trim() !== candidate.name) {
          const updated = await apiClient.updateCombatAuthoringNameCandidate(run.run_id, nameProposal.attempt_id, selection.target_id, {
            expected_revision: record.revision, candidate_index: selection.candidate_index, name: editedName.trim(),
          });
          setNameProposalOverride(updated);
        }
      }
      const result = await apiClient.applyCombatAuthoringNameSelections(run.run_id, nameProposal.attempt_id, {
        expected_revision: record.revision,
        selections,
      });
      const wroteSavedDraft = selections.some((selection) =>
        selection.decision !== "KEEP_CURRENT" && constellationNameSource(selection.target_id) === null,
      );
      if (wroteSavedDraft) {
        const saved = result.draft as unknown as AuthoringDraftRecord;
        baseDraft.current = structuredClone(saved.draft);
        dirty.current = false;
        reportedDirty.current = false;
        setRecord(saved);
        onDraftStatus(
          saved.validation.status === "PASSED" ? "REVALIDATED" : "REVALIDATION_FAILED",
          saved.validation.status === "PASSED"
            ? "已保存选中的命座名称；机制与数值保持不变。"
            : "命座名称已保存；机制与数值保持不变，校验结果已更新。",
        );
      }
      const refreshedNameProposal = result.generation_run.authoring_name_proposals?.find(
        (item) => item.attempt_id === nameProposal.attempt_id,
      ) ?? null;
      setNameProposalOverride(refreshedNameProposal);
      setNumericProposal(result.generation_run.authoring_numeric_proposal as AuthoringNumericProposal | null);
      setGroupNameTargetSelection((current) => Object.fromEntries([
        ...Object.entries(current),
        ...selections.map((selection) => [selection.target_id, false] as const),
      ]));
      onRunRefresh(result.generation_run);
      setMessage(wroteSavedDraft
        ? "选中的名称已写入对应草稿或待审提案；命座效果、数值与 C3 progression 未改变。"
        : "选中的名称已更新到待审命座提案；Authoring Draft 尚未接受这些机制。",
      );
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "批量名称处理失败；现有草稿与提案保持不变。");
    } finally {
      setBusy(false);
    }
  }

  function groupNameSelections(onlyChecked: boolean) {
    if (!nameProposal || nameProposal.target_type !== "constellation_group") return [];
    return nameProposal.proposal.items.flatMap((item) => {
      if (nameProposal.applied_names[item.target_id] || nameProposal.kept_names?.[item.target_id]) return [];
      if (onlyChecked && !(groupNameTargetSelection[item.target_id] ?? true)) return [];
      const selectedIndex = nameSelections[item.target_id] ?? 0;
      const candidateIndex = item.candidates[selectedIndex] && nameCandidateAvailable(nameProposal, item.candidates[selectedIndex])
        ? selectedIndex
        : item.candidates.findIndex((candidate) => nameCandidateAvailable(nameProposal, candidate));
      return candidateIndex >= 0
        ? [{target_id: item.target_id, candidate_index: candidateIndex, decision: "APPLY" as const}]
        : [];
    });
  }
  async function rejectNameProposal() {
    if (!nameProposal || busy) return;
    setBusy(true);
    try {
      const refreshed = await apiClient.rejectCombatAuthoringProposal(run.run_id, nameProposal.attempt_id);
      setNameProposalOverride(null);
      onRunRefresh(refreshed);
      setMessage("已关闭剩余名称建议；当前草稿保持不变，已接受的名称继续保留。");
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "名称提案关闭失败；当前草稿保持不变。");
    } finally {
      setBusy(false);
    }
  }
  function addManualNumeric() {
    if (!record) return;
    const label = manualNumericLabel.trim();
    const unit = manualNumericUnit.trim();
    const value = manualNumericValue.trim();
    if (!label || !unit || !value || !Number.isFinite(Number(value)) || Number(value) < 0) {
      setMessage("请填写参数名称、非负数值和单位后再添加。");
      return;
    }
    const numeric = record.draft.numeric ?? {
      schema_version: "combat_authoring_numeric_ir_v1",
      values: [],
      constellations: [],
      rotations: [],
    };
    let suffix = 1;
    let authoringId = `${manualNumericTarget}_manual_${suffix}`;
    while (numeric.values.some((item) => item.authoring_id === authoringId)) {
      suffix += 1;
      authoringId = `${manualNumericTarget}_manual_${suffix}`;
    }
    dirty.current = true;
    if (!reportedDirty.current) {
      reportedDirty.current = true;
      onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
    }
    setRecord({...record, draft: {
      ...record.draft,
      numeric: {
        ...numeric,
        values: [...numeric.values, {authoring_id: authoringId, label, value, unit, level_12: null, level_15: null, level_values: []}],
      },
    }});
    setManualNumericLabel("");
    setManualNumericValue("");
    setMessage(`${label} 已加入当前草稿；保存后可在技能关联参数中继续调整。`);
  }
  async function rejectSkillProposal() {
    if (proposal?.attempt_id) {
      try {
        onRunRefresh(await apiClient.rejectCombatAuthoringProposal(run.run_id, proposal.attempt_id));
      } catch {
        setMessage("提案拒绝状态未能保存；请检查连接后重试。当前草稿没有改变。");
        return;
      }
    }
    if (proposal?.repairIssueId) {
      onRepairEvent({issueId: proposal.repairIssueId, status: "REJECTED", message: "已拒绝修复建议；该提案没有保存，原草稿保持不变。"});
    }
    setProposal(null);
    setMessage("已拒绝此提案；草稿保持不变。");
  }

  async function rejectNumericProposal() {
    if (numericProposal?.attempt_id) {
      try {
        onRunRefresh(await apiClient.rejectCombatAuthoringProposal(run.run_id, numericProposal.attempt_id));
      } catch {
        setMessage("提案拒绝状态未能保存；请检查连接后重试。当前草稿没有改变。");
        return;
      }
    }
    setNumericProposal(null);
    numericEditsPending.current = false;
    setNumericProposalSelections({});
    setMessage("已拒绝此提案；当前草稿保持不变。");
  }

  function editNumericProposalValue(
    authoringId: string,
    field: "value" | "unit" | "level_12" | "level_15",
    value: string,
  ) {
    numericEditsPending.current = true;
    setNumericProposal((current) => current ? {
      ...current,
      numeric: {
        ...current.numeric,
        values: current.numeric.values.map((item) => item.authoring_id === authoringId
          ? {...item, [field]: value || null, level_values: []}
          : item),
      },
    } : current);
  }

  async function reviewMechanicDecision(item: CombatMechanicDecision, action: "APPLY" | "REJECT" | "EDIT" | "RESET", edits?: Record<string, string>): Promise<boolean> {
    if (!record || !numericProposal?.attempt_id || busy) return false;
    if (dirty.current || numericEditsPending.current) {
      setMessage("请先保存草稿编辑，并重新验证以保留当前数值修改，再审核机制建议。");
      return false;
    }
    setBusy(true);
    try {
      const response = await fetch(`${url}/numeric-proposals/${numericProposal.attempt_id}/decisions/${item.id}`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({action, expected_revision: record.revision, source_fingerprint: item.source_fingerprint, edits}),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body?.error?.message ?? "机制审核失败；原草稿与提案保留。");
      const updated = body.draft as AuthoringDraftRecord;
      setRecord(updated);
      baseDraft.current = structuredClone(updated.draft);
      onRunRefresh(body.generation_run as CombatSkillKitGenerationRunV2);
      setNumericProposal(body.generation_run.authoring_numeric_proposal as AuthoringNumericProposal);
      setMessage(action === "APPLY" ? `${item.id} 已应用；仅更新该项机制，原数值已免费重新验证。剩余问题仍需审核。` : action === "REJECT" ? `${item.id} 已拒绝；草稿保持不变。` : "推荐描述已保存；尚未接受机制，没有调用模型。");
      return true;
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "机制审核失败；原内容保留。");
      return false;
    } finally { setBusy(false); }
  }

  async function revalidateNumericProposal() {
    if (!record || !numericProposal?.attempt_id || busy) return;
    if (dirty.current) { setMessage("请先保存机制编辑，再重新验证；数值提案保留。"); return; }
    setBusy(true);
    try {
      const response = await fetch(`${url}/numeric-proposals/${numericProposal.attempt_id}/validate`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({expected_revision: record.revision, numeric: numericProposal.numeric}),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body?.error?.message ?? "重新验证失败；当前方案保留。");
      setNumericProposal(body as AuthoringNumericProposal);
      numericEditsPending.current = false;
      setMessage(body.status === "REVIEW_REQUIRED" ? "整份数值方案已通过验证；请审核后接受。没有调用模型。" : "整份方案仍有未解决问题；所有参数和修正均已保留，没有调用模型。");
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "重新验证失败；方案保留。");
    } finally { setBusy(false); }
  }

  async function saveNumericProposalDraft(nextStep: "numbers" | "review") {
    if (!record || !numericProposal || !numericProposal.attempt_id || busy) return;
    if (dirty.current) {
      setMessage("先保存当前技能、命座或角色机制编辑，再保存数值提案；当前提案和数值编辑均保留。 ");
      return;
    }
    const selectedValueIds = numericProposal.numeric.values
      .filter((item) => !numericProposal.numeric_entry_dispositions?.[item.authoring_id]
        && (numericProposalSelections[item.authoring_id] ?? true))
      .map((item) => item.authoring_id);
    const savedValueIds = numericProposal.numeric_draft_saved_value_ids ?? [];
    const selectionMatchesSaved = savedValueIds.length === selectedValueIds.length
      && savedValueIds.every((id) => selectedValueIds.includes(id));
    const alreadySavedWithoutChanges = numericProposal.numeric_draft_saved
      && !numericEditsPending.current
      && selectionMatchesSaved;
    if (alreadySavedWithoutChanges) {
      persistProductStep(nextStep);
      setRequestedProductStep(nextStep);
      const staleNote = numericProposal.compatibility_status === "STALE" || numericProposal.expected_revision !== record.revision
        ? "提案绑定较早修订，审核页会保留并标注旧版验证状态。"
        : "无需重复保存。";
      setMessage(`待完善数值草稿已保存。${staleNote}${nextStep === "review" ? "已进入审核定稿。" : "当前数值未变化。"}`);
      return;
    }
    if (numericProposal.compatibility_status === "STALE" || numericProposal.expected_revision !== record.revision) {
      setMessage("这份数值提案基于旧修订；为保护较新的草稿，未将提案写入。当前草稿仍可继续编辑。 ");
      return;
    }
    if (selectedValueIds.length === 0 && !numericProposal.numeric_draft_saved) {
      setMessage("没有选中的可保存数值；当前提案与草稿保持不变。 ");
      return;
    }

    numericEditsPending.current = true;
    setBusy(true);
    try {
      const response = await fetch(`${url}/numeric-proposals/${numericProposal.attempt_id}/validate`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          expected_revision: record.revision,
          numeric: numericProposal.numeric,
          save_as_draft: true,
          selected_value_ids: selectedValueIds,
        }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body?.error?.message ?? `数值草稿保存失败（HTTP ${response.status}）；原草稿与提案保留。`);

      const refreshedProposal = body as AuthoringNumericProposal;
      setNumericProposal(refreshedProposal);
      setNumericProposalSelections(Object.fromEntries(refreshedProposal.numeric.values.map((item) => [
        item.authoring_id,
        selectedValueIds.includes(item.authoring_id),
      ])));
      numericEditsPending.current = false;
      persistProductStep(nextStep);
      setRequestedProductStep(nextStep);
      const issueCount = refreshedProposal.validation_issues?.length ?? 0;
      setMessage(`待完善数值草稿已保存（${selectedValueIds.length} 项已选；原提案与当前验证诊断保留）。${issueCount > 0
        ? `仍有 ${issueCount} 项验证阻断；没有写入正式数值，也没有接受提案。`
        : "当前验证已通过，但尚未接受提案或写入 Canon。"}${nextStep === "review" ? "已进入审核定稿。" : "可以继续检查数值。"}`);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage((current) => `${current} 审核状态刷新失败；已保存的待完善数值草稿仍可读取。`);
      }
    } catch (caught) {
      numericEditsPending.current = false;
      setMessage(caught instanceof Error ? caught.message : "待完善数值草稿保存失败；原草稿和提案保留。没有调用模型。 ");
    } finally {
      setBusy(false);
    }
  }

  async function acceptNumericProposalValues() {
    if (!record || !numericProposal || busy) return false;
    if (!numericProposal.attempt_id) {
      setMessage("数值提案缺少审核标识；没有写入草稿。请重新读取或重新生成提案。");
      return false;
    }
    if (dirty.current) {
      setMessage("请先保存当前草稿编辑，再接受数值提案；本次数值建议仍保留。");
      return false;
    }
    if (numericProposal.status === "VALIDATION_FAILED" || numericProposal.validation_issues?.length
      || numericProposal.compatibility_status === "STALE"
      || numericProposal.mapping_status === "UNMAPPED"
      || numericProposal.expected_revision !== record.revision) {
      setMessage("草稿修订已变化，数值提案没有写入。请重新载入并基于最新版本生成。");
      return false;
    }
    const selected = numericProposal.numeric.values.filter((item) => !numericProposal.numeric_entry_dispositions?.[item.authoring_id] && (numericProposalSelections[item.authoring_id] ?? true));
    if (!selected.length) {
      setMessage("没有选择要写入的数值；当前草稿保持不变。");
      return false;
    }
    const current = record.draft.numeric;
    const numericBase = current ?? {
      schema_version: numericProposal.numeric.schema_version,
      values: [],
      constellations: [],
      rotations: [],
    };
    let numeric: AuthoringNumeric;
    if (numericProposal.target_authoring_id) {
      const proposed = selected.find((item) => item.authoring_id === numericProposal.target_authoring_id);
      if (!proposed) {
        setMessage("当前数值提案没有包含所选参数；草稿保持不变。");
        return false;
      }
      numeric = {
        ...numericBase,
        values: [...numericBase.values.filter((item) => item.authoring_id !== proposed.authoring_id), proposed],
      };
    } else if (numericProposal.redesign_existing && numericProposal.proposal_scope === "numbers") {
      const proposedById = new Map(selected.map((item) => [item.authoring_id, item]));
      const values = numericBase.values.map((saved) => {
        const proposed = proposedById.get(saved.authoring_id);
        return proposed
          ? {...saved, value: proposed.value, level_12: proposed.level_12, level_15: proposed.level_15, level_values: proposed.level_values}
          : saved;
      });
      const savedIds = new Set(values.map((item) => item.authoring_id));
      numeric = {...numericBase, values: [...values, ...selected.filter((item) => !savedIds.has(item.authoring_id))]};
    } else {
      numeric = mergeMissingAuthoringNumeric(current, {
        ...numericProposal.numeric,
        values: selected,
        constellations: [],
        rotations: [],
      });
    }
    const saved = await acceptDraft(
      {...record.draft, numeric},
      numericProposal.expected_revision,
      undefined,
      {step: "numbers"},
      {
        attemptId: numericProposal.attempt_id,
        valueIds: selected.map((item) => item.authoring_id),
      },
    );
    if (!saved) return false;
    setNumericProposal(null);
    numericEditsPending.current = false;
    setNumericProposalSelections({});
    setMessage("所选数值已一次写入 Authoring Draft；技能、命座与机制内容保持不变。");
    return true;
  }
  const proposalBefore = proposal && record
    ? record.draft.skills[proposal.slot] ?? {name: "", description: "", trigger: "", actions: []}
    : null;
  const proposalDiff = proposal && proposalBefore ? ([
    {key: "name", label: "技能名称", before: proposalBefore.name, after: proposal.skill.name},
    {key: "description", label: "技能说明", before: proposalBefore.description, after: proposal.skill.description},
    {key: "trigger", label: "触发条件", before: proposalBefore.trigger, after: proposal.skill.trigger},
  ]) : [];
  const selectedSkill = record?.draft.skills[selectedSkillSlot] ?? {name: "", description: "", trigger: "", actions: []};
  const selectedSkillInfo = SLOTS.find((slot) => slot.id === selectedSkillSlot) ?? SLOTS[0];
  const selectedMechanicStatus = record?.typed_mechanic_sync?.skills[selectedSkillSlot] ?? (selectedSkill.typed_mechanic ? "NEEDS_REVIEW" : "MISSING");
  const selectedSkillBase = baseDraft.current?.skills[selectedSkillSlot];
  const selectedMechanicTextChanged = Boolean(selectedSkillBase && (
    selectedSkill.trigger !== selectedSkillBase.trigger
    || JSON.stringify(selectedSkill.actions) !== JSON.stringify(selectedSkillBase.actions)
  ));
  const roleFields = ["element", "combat_profession", "team_role"] as const;
  const productStepDone = {
    role: Boolean(record && record.draft.character_name.trim() && roleFields.every((field) => {
      const value = record.draft.combat_identity[field];
      return typeof value === "string" && value.trim() && value !== "unresolved";
    })),
    skills: Boolean(record && !(record.completion_plan?.missing_skill_slots.length ?? record.missing_slots.filter((slot) => SLOTS.some((item) => item.id === slot)).length)),
    constellations: Boolean(record && !authoringNeedsConstellations(record)),
    numbers: Boolean(record && !authoringNeedsNumericValues(record)),
    review: record?.creative_finalized === true,
  };
  const productStepAvailable = {
    role: true,
    skills: true,
    constellations: productStepDone.skills || Boolean(numericProposal),
    numbers: true,
    // Review is a safe inspection step; only its finalization action requires
    // complete validation. Authors must be able to carry unfinished work into it.
    review: Boolean(record),
  };
  const visibleConstellations = record ? authoringConstellations(record.draft) : [];
  const isConstellationGroupProposal = numericProposal?.proposal_scope === "constellations"
    && numericProposal.target_constellation_id === null
    && numericProposal.target_authoring_id === null;
  const hasCurrentPendingMechanicDecision = Boolean(
    numericProposal
    && record
    && numericProposal.expected_revision === record.revision
    && numericProposal.mechanic_decisions?.some((decision) => decision.status === "PENDING"),
  );
  const numericProposalIsActive = Boolean(
    numericProposal
    && (hasCurrentPendingMechanicDecision || (
      hasReviewableNumericProposalContent(numericProposal)
      && !isTerminalNumericProposalStatus(numericProposal.status)
    )),
  );
  const numericProposalBelongsToNumbers = Boolean(
    numericProposalIsActive
    && numericProposal
    && !numericProposal.target_constellation_id
    && (numericProposal.target_authoring_id
      || numericProposal.proposal_scope === "numbers"
      || (numericProposal.numeric.values.length > 0 && numericProposal.numeric.constellations.length === 0)),
  );
  const numericProposalBelongsToConstellations = Boolean(
    numericProposalIsActive
    && numericProposal
    && !numericProposalBelongsToNumbers
    && (numericProposal.target_constellation_id
      || numericProposal.proposal_scope === "constellations"
      || numericProposal.numeric.constellations.length > 0),
  );
  const constellationProposalItems = numericProposal?.numeric.constellations.length
    ? numericProposal.constellation_items ?? []
    : [];
  const availableConstellationItems = constellationProposalItems.filter(
    (item) => item.status === "AVAILABLE" && (item.rule_issues?.length ?? 0) === 0,
  );
  const conflictingConstellationItems = constellationProposalItems.filter((item) => item.status === "CONFLICT");
  const hasFixedConstellationRuleIssues = constellationProposalItems.some((item) => (item.rule_issues?.length ?? 0) > 0);
  const currentNumeric = record?.draft.numeric ?? {
    schema_version: "combat_authoring_numeric_ir_v1",
    values: [],
    constellations: [],
    rotations: [],
  };
  const savedNumericProposal = numericProposal ?? run.authoring_numeric_proposal as AuthoringNumericProposal | null | undefined;
  const savedPendingMechanicDecision = Boolean(
    savedNumericProposal
    && record
    && savedNumericProposal.expected_revision === record.revision
    && savedNumericProposal.mechanic_decisions?.some((decision) => decision.status === "PENDING"),
  );
  const savedNumericProposalPending = Boolean(
    savedNumericProposal
    && (savedPendingMechanicDecision || (
      hasReviewableNumericProposalContent(savedNumericProposal)
      && !isTerminalNumericProposalStatus(savedNumericProposal.status)
    ))
    && (savedNumericProposal.proposal_scope === "numbers"
      || savedNumericProposal.target_authoring_id
      || savedNumericProposal.numeric.values.length > 0),
  );
  const numericBlockers: string[] = [];
  if (record) {
    if (record.creative_finalized) numericBlockers.push("当前作品已创作定稿；请先重新打开为可编辑草稿。");
    if (record.completion_plan?.missing_core_concept ?? record.missing_slots.includes("core_concept")) {
      numericBlockers.push("核心玩法构思尚未保存。");
    }
    const missingNumericSkills = record.completion_plan?.missing_skill_slots
      ?? record.missing_slots.filter((slot) => SLOTS.some((item) => item.id === slot));
    if (missingNumericSkills.length > 0) {
      const labels = missingNumericSkills.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot);
      numericBlockers.push(`技能尚未保存完整：${labels.join("、")}。`);
    }
    if (authoringNeedsConstellations(record)) numericBlockers.push("C1–C6 尚未全部保存。");
    if (dirty.current) numericBlockers.push("存在未保存编辑；先保存草稿，再生成数值提案。");
    if (savedNumericProposalPending) numericBlockers.push("已有数值提案正在审核；请先处理该提案。");
    if (!providerReady) numericBlockers.push("当前模型配置不可用；检查模型设置后即可生成。");
    if (busy) numericBlockers.push("当前创作操作正在处理；完成后可继续生成。");
  }
  const hasSavedNumericValues = currentNumeric.values.length > 0;
  const numericGroups = groupAuthoringNumbers(currentNumeric.values);
  const redesignedConstellationImpacts = numericProposal?.redesign_existing && numericProposal.proposal_scope === "constellations"
    ? numericProposal.numeric.constellations.flatMap((proposed) => {
        const before = visibleConstellations.find((item) => item.id === proposed.id);
        if (before && before.effect === proposed.effect) return [];
        return [{
          id: proposed.id,
          references: currentNumeric.values.filter((item) => numericGroupId(item.authoring_id) === proposed.id),
        }];
      })
    : [];
  const selectedNumericGroup = numericGroups.find((group) => group.id === activeNumericGroupId) ?? numericGroups[0] ?? null;
  const selectedNumericEntry = selectedNumericGroup?.values.find((item) => item.authoring_id === activeNumericId)
    ?? selectedNumericGroup?.values[0]
    ?? null;
  const issueStateIndex = numericIssueContext?.stateIndex;
  const issueStateDeclaration = issueStateIndex !== undefined ? record?.draft.states[issueStateIndex] ?? "" : "";
  const issueStateIsResource = Boolean(record && issueStateIndex !== undefined && isResourceDeclaration(record.draft, issueStateDeclaration));
  const issueStateId = stableMechanicId(issueStateDeclaration.split(" · ")[0]);
  const issueStateName = issueStateDeclaration ? stateDeclarationName(issueStateDeclaration) : "";
  const issueStateCreatorSources = record && issueStateId
    ? stateCreationSources(record.draft).filter((source) => source.stateId === issueStateId)
    : [];
  const issueStateSourceOptions = record
    ? Array.from(new Map(stateCreationSources(record.draft).map((source) => [source.stateId, source])).values())
    : [];
  const issueStateDurationId = numericIssueContext?.stateDurationTargetId
    ?? (issueStateId ? `state_${issueStateId}_duration_seconds` : null);
  const issueStateDuration = issueStateDurationId
    ? record?.draft.numeric?.values.find((entry) => entry.authoring_id === issueStateDurationId)
    : undefined;
  return <section ref={reviewNavigation.rootRef} className={`combat-authoring-draft${numericProposalBelongsToNumbers ? " combat-numeric-review-open" : ""}`} aria-label="可编辑创作草稿" data-draft-id={record?.draft_id ?? initialDraftRecord?.draft_id} onClickCapture={(event) => {
    const target = event.target as HTMLElement;
    const productStepButton = target.closest<HTMLElement>("[data-product-step]");
    if (productStepButton?.dataset.productStep && AUTHORING_PRODUCT_STEPS.some((step) => step.id === productStepButton.dataset.productStep)) {
      persistProductStep(productStepButton.dataset.productStep as AuthoringProductStep);
      reviewNavigation.cancel();
    } else if (target.closest(".combat-authoring-skill-rail button, .combat-constellation-selector button, .combat-numeric-group-selector button")) {
      reviewNavigation.cancel();
    }
  }}>
    <header className="combat-authoring-heading">
      <div><p className="section-label">当前作品</p><h3>角色设计工作台</h3></div>
      {record && <span className="combat-authoring-revision">修订 {record.revision}</span>}
    </header>
    {message && <p className="combat-authoring-feedback" role="status">{message}</p>}
    {record && numericIssueContext && activeProductStep !== "numbers" && <aside className="combat-numeric-issue-edit-context" aria-label="数值问题处理导航" data-testid="numeric-issue-edit-context">
      <strong>正在处理：{numericIssueContext.label ?? "数值验证问题"}</strong>
      <p>保存成功会返回数值方案；原提案和参数会保留，之后可免费重新验证。</p>
      {dirty.current
        ? <button className="button-primary" type="button" disabled={busy} onClick={() => void save()}>保存并返回数值审核</button>
        : <button className="button-secondary" type="button" disabled={busy} onClick={returnToNumericTaskWithoutSaving}>返回数值审核</button>}
    </aside>}
    {!record && run.status === "FAILED" && run.current_stage === "skill_mechanics" && <button className="button-secondary" type="button" disabled={busy} onClick={() => void recover()}>从响应恢复技能草稿</button>}
    {record && <>
      <div className="combat-authoring-status" data-status={record.product_status}>
        <span data-testid="current-authoring-validation" data-validation={record.validation.status}>{record.validation.status === "PASSED" ? "当前草稿字段完整" : `当前草稿有 ${record.validation.issues.length} 项未通过`}</span>
        <span>{runtimeStatusLabel(record.runtime_status)}</span>
      </div>
      {record.source_compatibility && (
        (record.source_compatibility.status !== "MATCH"
          || record.source_compatibility.formal_design_association === "ANOTHER_DRAFT")
        && <section
          className="combat-authoring-source-compatibility"
          role="status"
          data-source-compatibility={record.source_compatibility.status}
          data-testid="authoring-source-compatibility"
        >
          <strong>
            {record.source_compatibility.status === "PROFILE_EXTENDED"
              ? "角色档案有新增字段；历史草稿可继续编辑。"
              : record.source_compatibility.status === "SOURCE_VERSION_CHANGED"
                ? "角色来源版本已更新；已保存的角色事实未发现差异。"
                : record.source_compatibility.status === "PROFILE_CONFLICT"
                  ? "角色档案的既有字段已变化；历史草稿仍可编辑，来源不会被静默重关联。"
                  : record.source_compatibility.status === "UNVERIFIABLE"
                    ? "当前角色来源无法完整比对；草稿仍可编辑，来源保持原样。"
                    : "当前正式 Canon 关联到另一份设计；本草稿未被视为已定稿。"}
          </strong>
          {record.source_compatibility.changed_fields.length > 0 && <ul aria-label="角色来源变化字段">
            {record.source_compatibility.changed_fields.map((change) => <li key={`${change.field_path}:${change.change_kind}`}>
              <code>{change.field_path}</code> · {change.change_kind === "ADDED" ? "新增" : change.change_kind === "REMOVED" ? "已移除" : "已变化"}
            </li>)}
          </ul>}
          {record.source_compatibility.unverified_current_fields.length > 0 && <p>
            因上下文预算未能核验：{record.source_compatibility.unverified_current_fields.join("、")}
          </p>}
          {record.source_compatibility.formal_design_association === "ANOTHER_DRAFT" && <p>
            正式设计 {record.source_compatibility.formal_design_id ?? "（版本未知）"} 来自另一份草稿；本草稿的修改不会自动写入正式 Canon。
          </p>}
          {record.source_compatibility.can_reassociate && !record.source_compatibility.draft_source_matches_current && <p>
            下一次明确保存可将草稿重新关联到当前角色来源；正式 Canon 仍需单独确认定稿。
          </p>}
        </section>
      )}
      <p className="combat-authoring-semantic-review-note" data-testid="combat-authoring-semantic-review-note">
        字段校验只检查完整性，不代表机制语义与数值合理性已验证。请核对触发、目标、效果和机制来源；可直接编辑或发起局部 AI 提案，此审阅提示不阻断保存。
      </p>
      <nav className="combat-product-step-nav" aria-label="角色设计流程">
        {AUTHORING_PRODUCT_STEPS.map((step) => <button
          key={step.id}
          type="button"
          data-product-step={step.id}
          aria-current={activeProductStep === step.id ? "step" : undefined}
          data-complete={productStepDone[step.id] ? "true" : "false"}
          disabled={!productStepAvailable[step.id]}
          onClick={() => setRequestedProductStep(step.id)}
        >
          <span>{step.label}</span>
          <small>{productStepDone[step.id] ? "已完成" : activeProductStep === step.id ? "当前" : "待处理"}</small>
        </button>)}
      </nav>
      {record.validation.issues.length > 0 && <section className="combat-authoring-current-issues" aria-label="当前草稿问题" data-validation-revision={record.validation.revision}>
        <header><div><p className="section-label">当前草稿校验</p><strong>待处理 {record.validation.issues.length} 项</strong><small>这些问题来自当前已保存修订；历史任务失败状态不会加入此列表。</small></div></header>
        <ul>{record.validation.issues.map((issue, index) => {
          const issueKey = `${issue.field_path}:${issue.rule_code}`;
          const repairable = issue.field_path.startsWith("skills.")
            || /^numeric\.constellations\[\d+\]/.test(issue.field_path)
            || /^numeric\.values\.[a-z0-9_]+/.test(issue.field_path);
          return <li key={`${issue.field_path}:${issue.rule_code}:${index}`}>
            <div><strong>{issue.message}</strong><small>{issue.field_path}</small></div>
            {numericRepairFeedback?.issueKey === issueKey && <p className="combat-numeric-repair-feedback" role="status">{numericRepairFeedback.message}</p>}
            {numericRepairChoice?.issueKey === issueKey && <div className="combat-numeric-repair-choices" role="group" aria-label="选择要修复的数值作用点">
              <strong>请选择一个具体作用点</strong>
              {numericRepairChoice.options.map((option, optionIndex) => <button
                key={`${option.target.key}:${option.sourceAuthoringId ?? optionIndex}`}
                className="button-secondary"
                type="button"
                disabled={busy}
                onClick={() => repairNumericTarget(issue, option)}
              >
                <span>{option.label}</span><small>{option.detail}</small>
              </button>)}
            </div>}
            <div className="combat-authoring-current-issue-actions">
              <button className="button-ghost" type="button" onClick={() => locateCurrentIssue(issue)}>查看字段</button>
              {issue.rule_code.startsWith("C3_FIXED_")
                ? <button className="button-secondary" type="button" disabled={busy || dirty.current} onClick={() => void upgradeC3()}>更新为当前 C3 等级规则</button>
                : repairable && <button className="button-ghost combat-inline-ai" type="button" disabled={busy} onClick={() => requestCurrentIssueRepair(issue)}>AI 修复此问题</button>}
            </div>
          </li>;
        })}</ul>
      </section>}
      <details className="combat-authoring-advanced combat-authoring-ai-instruction">
        <summary>可选的 AI 修改要求</summary>
        <label>本阶段修改说明<textarea aria-label="局部 AI 修改要求" value={instruction} onChange={(event) => setInstruction(event.target.value)} placeholder="仅在发起 AI 提案时使用" /></label>
      </details>
      <details className="combat-authoring-advanced combat-authoring-name-preferences">
        <summary>命名偏好（可选）</summary>
        <div className="combat-authoring-name-preference-fields">
          <label>命名意图<select aria-label="AI 命名意图" value={namingIntent} onChange={(event) => setNamingIntent(event.target.value as "REDESIGN" | "POLISH")}>
            <option value="REDESIGN">重新设计 · 新的表达角度</option><option value="POLISH">润色 · 明确保留原意象</option>
          </select></label>
          <label>风格<select aria-label="AI 命名风格" value={nameStyleTheme} onChange={(event) => setNameStyleTheme(event.target.value)}>
            {["诗意与文学", "神话与典故", "现代都市", "音乐与艺术", "冷峻简洁", "自由发挥"].map((style) => <option key={style} value={style}>{style}</option>)}
          </select></label>
          <label>补充偏好<input aria-label="AI 命名补充偏好" value={namePreference} onChange={(event) => setNamePreference(event.target.value)} placeholder="例如：不要太长，和节拍有关但别重复用‘回响’" /></label>
        </div>
      </details>
      {activeProductStep === "role" && <section className="combat-authoring-role-panel" aria-label="角色定位与需求">
        <header className="combat-authoring-section-heading"><div><p className="section-label">第一步</p><h4>角色定位与需求</h4><p>确认角色职责与设计目标，再进入技能机制。</p></div></header>
        <p className="combat-authoring-brief">{run.brief?.trim() || "本任务没有单独保存的设计需求说明。"}</p>
        <label>角色名称<input aria-label="创作角色名称" value={record.draft.character_name} onChange={(event) => {
          dirty.current = true;
          if (!reportedDirty.current) {
            reportedDirty.current = true;
            onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
          }
          setRecord({...record, draft: {...record.draft, character_name: event.target.value}});
        }} /></label>
        <div className="combat-identity-grid">{(["element", "combat_profession", "team_role"] as const).map((field) => {
          const current = String(record.draft.combat_identity[field] ?? "unresolved");
          const options = Object.entries(IDENTITY_LABELS[field]);
          const updateIdentity = (value: string) => {
            dirty.current = true;
            if (!reportedDirty.current) {
              reportedDirty.current = true;
              onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
            }
            setRecord({...record, draft: {...record.draft, combat_identity: {...record.draft.combat_identity, [field]: value}}});
          };
          return <label key={field}>{field === "element" ? "属性" : field === "combat_profession" ? "战斗职业" : "队伍职责"}
            <select aria-label={field === "element" ? "角色属性" : field === "combat_profession" ? "角色战斗职业" : "角色队伍职责"} value={current} onChange={(event) => updateIdentity(event.target.value)}>
              {!IDENTITY_LABELS[field][current] && <option value={current}>{identityDisplay(field, current)}</option>}
              {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>;
        })}</div>
        {record.draft.core_concept && <section className="combat-authoring-concept" aria-label="核心玩法构思">
          <p className="section-label">核心玩法构思</p>
          <AuthoringConceptSummary concept={record.draft.core_concept} missingRuleText="待补充" />
        </section>}
      </section>}
      {activeProductStep === "skills" && record.missing_slots.length > 0 && <p className="combat-authoring-missing">待补全：{record.missing_slots.join("、")}</p>}
      {activeProductStep === "skills" && <section className="combat-authoring-skill-workspace" aria-label="角色技能组">
        <header className="combat-authoring-section-heading combat-authoring-name-group-heading">
          <div><p className="section-label">名称工作流</p><h4>技能命名</h4><p>仅修改名称字段；技能效果与机制保持不变。</p></div>
          <button className="button-secondary" type="button" disabled={busy} onClick={() => void proposeName("skill_group", null)}>AI 优化整组名称</button>
        </header>
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="name:skill_group" />
        {nameProposal?.target_type === "skill_group" && <section className="combat-authoring-name-group-proposal" aria-label="整组技能名称协调建议" data-ai-review-key={`name:${nameProposal.attempt_id}:group`}>
          <header><div><p className="section-label">已保存的命名提案</p><h4 tabIndex={-1} data-ai-review-heading>整组技能名称协调建议</h4><p>逐项接受；未接受的名称与全部技能机制保持原样。</p></div>
            <button className="button-ghost" type="button" disabled={busy} onClick={() => void rejectNameProposal()}>关闭未接受建议</button>
          </header>
          {nameProposal.proposal.items.map((item) => <details key={item.target_id} className="combat-authoring-name-group-item" open={item.target_id === selectedSkillSlot}>
            <summary>{SLOTS.find((slot) => slot.id === item.target_id)?.label ?? item.target_id} · {nameProposal.applied_names[item.target_id] ? "已应用" : "待选择"}</summary>
            <AuthoringNameProposalCard
              proposal={nameProposal}
              targetId={item.target_id}
              currentRevision={record.revision}
              selectedIndex={nameSelections[item.target_id] ?? 0}
              busy={busy}
              onSelect={(index) => setNameSelections((current) => ({...current, [item.target_id]: index}))}
              onApply={() => void applyNameCandidate(item.target_id)}
              onRegenerate={() => void proposeName("skill_group", null, null, true, `name-review:${nameProposal.attempt_id}:${item.target_id}`)}
              feedback={reviewNavigation.feedback}
              beforeName={nameProposal.original_names?.[item.target_id] ?? record.draft.skills[item.target_id as CombatSkillSlotV2]?.name}
              onReject={() => void rejectNameProposal()}
              onEditCandidate={(index, name) => saveGroupNameCandidate(item.target_id, index, name)}
              preference={namePreference}
              onPreferenceChange={setNamePreference}
            />
          </details>)}
        </section>}
        <nav className="combat-authoring-skill-rail" aria-label="选择技能">
          {SLOTS.map(({id, label}) => {
            const skill = record.draft.skills[id];
            const optional = id === "r" && record.draft.r_status === "NO_SKILL";
            const complete = Boolean(skill?.name.trim() && skill.description.trim() && skill.actions.length) || optional;
            return <button key={id} type="button" aria-pressed={selectedSkillSlot === id} data-status={optional ? "optional" : complete ? "complete" : "incomplete"} onClick={() => setSelectedSkillSlot(id)}>
              <span>{label}</span><strong>{skill?.name || (optional ? "未配置" : "待补全")}</strong>
            </button>;
          })}
        </nav>
        <section className="combat-authoring-skill-card" data-status={selectedSkill.name && selectedSkill.description ? "complete" : "incomplete"} data-diagnostic-slot={selectedSkillSlot}>
          <header className="combat-authoring-section-heading">
            <div><p className="section-label">{selectedSkillInfo.label}</p><h4>{selectedSkill.name || "待补全"}</h4><p>{selectedSkill.description || "先补充技能说明和触发条件。"}</p></div>
            <span className="combat-status-pill" data-status={selectedSkillSlot === "r" && record.draft.r_status === "NO_SKILL" ? "optional" : selectedSkill.name && selectedSkill.actions.length ? "complete" : "incomplete"}>{selectedSkillSlot === "r" && record.draft.r_status === "NO_SKILL" ? "可选" : selectedSkill.name && selectedSkill.actions.length ? "已填写" : "待补全"}</span>
          </header>
          <div className="combat-authoring-skill-fields">
            <div className="combat-authoring-name-field">
              <label>技能名称<input data-diagnostic-path={`skills.${selectedSkillSlot}.name`} aria-label={`${selectedSkillInfo.label}创作名称`} value={selectedSkill.name} onChange={(event) => updateSkill(selectedSkillSlot, "name", event.target.value)} onBlur={(event) => void saveNameOnly("skill", selectedSkillSlot, event.currentTarget.value)} /></label>
              <button className="button-ghost combat-inline-ai" type="button" disabled={busy} onClick={() => void proposeName("skill", selectedSkillSlot)}>AI 重新命名</button>
            </div>
            <AIReviewFeedback feedback={reviewNavigation.feedback} source={`name:${selectedSkillSlot}`} />
            {nameProposal?.target_type === "skill" && nameProposal.target_id === selectedSkillSlot && <>
              <AuthoringNameProposalCard
                proposal={nameProposal}
                targetId={selectedSkillSlot}
                currentRevision={record.revision}
                selectedIndex={nameSelections[selectedSkillSlot] ?? 0}
                busy={busy}
                onSelect={(index) => setNameSelections((current) => ({...current, [selectedSkillSlot]: index}))}
                onApply={() => void applyNameCandidate(selectedSkillSlot)}
                onRegenerate={() => void proposeName("skill", selectedSkillSlot, null, true, `name-review:${nameProposal.attempt_id}:${selectedSkillSlot}`)}
                feedback={reviewNavigation.feedback}
                beforeName={nameProposal.original_names?.[selectedSkillSlot] ?? selectedSkill.name}
                onReject={() => void rejectNameProposal()}
                onEditCandidate={(index, name) => saveGroupNameCandidate(selectedSkillSlot, index, name)}
                preference={namePreference}
                onPreferenceChange={setNamePreference}
              />
              {nameProposal.eligibility_status !== "INVALIDATED" && <button className="button-ghost" type="button" disabled={busy} onClick={() => void rejectNameProposal()}>拒绝名称候选</button>}
            </>}
            <RecentAuthoringNameNotice change={run.recent_authoring_change as RecentAuthoringChange} targetType="skill" targetId={selectedSkillSlot} />
            <label>技能说明<textarea data-diagnostic-path={`skills.${selectedSkillSlot}.description`} aria-label={`${selectedSkillInfo.label}创作描述`} value={selectedSkill.description} onChange={(event) => updateSkill(selectedSkillSlot, "description", event.target.value)} /></label>
            <label>何时触发<textarea data-diagnostic-path={`skills.${selectedSkillSlot}.trigger`} aria-label={`${selectedSkillInfo.label}创作触发`} value={selectedSkill.trigger} onChange={(event) => updateSkill(selectedSkillSlot, "trigger", event.target.value)} /></label>
            {selectedSkill.typed_mechanic && <section className="combat-typed-mechanic-sync" aria-label={`${selectedSkillInfo.label}结构化机制状态`}>
              <p>结构化机制：{selectedMechanicStatus === "CURRENT" ? "与已保存字段一致" : selectedMechanicStatus === "NEEDS_REVIEW" ? "待确认与当前文字一致" : "缺少可靠来源"}</p>
              <label><input
                type="checkbox"
                checked={confirmedMechanicTextSlots.includes(selectedSkillSlot)}
                disabled={!selectedMechanicTextChanged || busy}
                onChange={(event) => setConfirmedMechanicTextSlots((current) => event.target.checked
                  ? [...new Set([...current, selectedSkillSlot])]
                  : current.filter((slot) => slot !== selectedSkillSlot))}
              />我确认本次触发条件／动作修改只调整措辞，保留原结构化机制</label>
              {selectedMechanicTextChanged && !confirmedMechanicTextSlots.includes(selectedSkillSlot)
                && <small>不确认也可保存文本；数值目录会暂停复用这份旧机制，直到你更新结构化机制或确认措辞。</small>}
            </section>}
            <section className="combat-readable-mechanics" aria-label={`${selectedSkillInfo.label}效果说明`}>
              <h5>效果说明</h5>
              {selectedSkill.actions.length
                ? selectedSkill.actions.filter(Boolean).map((action, index) => <AuthoringActionSummary key={`${selectedSkillSlot}-${index}`} action={action} index={index} />)
                : <p>尚未填写技能效果。</p>}
            </section>
            <details className="combat-authoring-advanced combat-technical-editor">
              <summary>编辑机制字段（技术详情）</summary>
              <label>每行一条机制字段<textarea data-diagnostic-path={`skills.${selectedSkillSlot}.actions`} aria-label={`${selectedSkillInfo.label}创作动作`} value={selectedSkill.actions.join("\n")} onChange={(event) => updateSkill(selectedSkillSlot, "actions", event.target.value)} /></label>
            </details>
            <div className="combat-authoring-skill-actions">
              <button className="button-secondary" type="button" disabled={busy} onClick={() => void proposeSkill(selectedSkillSlot)}>{selectedSkillSlot === "r" && (record.draft.r_status === "NO_SKILL" || !selectedSkill.actions.length) ? "AI 创建此技能" : "AI 修改此技能"}</button>
              <AIReviewFeedback feedback={reviewNavigation.feedback} source={`skill:${selectedSkillSlot}`} />
              {selectedSkillSlot === "r" && <button className="button-ghost" type="button" disabled={busy} onClick={() => {
                dirty.current = true;
                if (!reportedDirty.current) {
                  reportedDirty.current = true;
                  onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
                }
                const skills = {...record.draft.skills};
                const enabling = record.draft.r_status === "NO_SKILL";
                if (!enabling) delete skills.r;
                setRecord({...record, draft: {...record.draft, skills, r_status: enabling ? "UNKNOWN" : "NO_SKILL"}});
              }}>{record.draft.r_status === "NO_SKILL" ? "启用 R 技能槽" : "标记为未配置"}</button>}
            </div>
          </div>
          <RecentAuthoringChangeNotice change={run.recent_authoring_change as RecentAuthoringChange} slot={selectedSkillSlot} />
        </section>
      </section>}
      {activeProductStep === "skills" && <details className="combat-authoring-advanced" ref={mechanismDetailsRef}>
        <summary>机制说明与设计边界</summary>
        <small>点击局部技能 AI 设计最多请求当前模型两次（初次生成及一次自动纠错），可能产生费用；数值提案请求一次。提案需你接受，不会自动替换草稿。</small>
      {record && issueStateIndex !== undefined && <section className="combat-state-issue-editor" aria-label={`${issueStateName}机制规则编辑`} data-testid={`numeric-state-issue-${issueStateIndex}`} data-state-index={issueStateIndex}>
        <header>
          <p className="section-label">正在处理数值阻断</p>
          <h4>{issueStateName} · 机制规则</h4>
          <p>修改会写入本草稿的“状态与时效”来源；保存后数值审核会返回当前任务，可免费重新验证。</p>
        </header>
        <p><strong>当前规则：</strong>{issueStateDeclaration || "尚未填写"}</p>
        {issueStateIsResource ? <>
          <p>该条规则引用了已声明的 Resource。资源获得和消耗本身不意味着它会随时间过期。</p>
          <label>{issueStateName}是否随时间过期
            <select ref={stateExpiryDecisionRef} aria-label={`${issueStateName}是否随时间过期`} value={resourceExpiryDecision === "UNCONFIRMED" ? "" : resourceExpiryDecision}
              onChange={(event) => {
                if (event.target.value === "NO_EXPIRY" || event.target.value === "EXPIRES") {
                  setResourceExpiry(issueStateIndex, event.target.value);
                }
              }}>
              <option value="">请确认真实规则</option>
              <option value="NO_EXPIRY">不会随时间过期</option>
              <option value="EXPIRES">会过期</option>
            </select>
          </label>
          <label>资源用途与规则说明<textarea ref={stateIssueDescriptionRef} aria-label={`${issueStateName}资源规则说明`} value={stateDeclarationDescription(issueStateDeclaration)} onChange={(event) => updateStateRuleDescription(issueStateIndex, event.target.value)} /></label>
          {resourceExpiryDecision === "EXPIRES" && <>
            <label>过期条件（必填）<textarea ref={stateExpiryConditionRef} aria-label={`${issueStateName}过期条件`} value={stateExpiryCondition(issueStateDeclaration)} onChange={(event) => updateResourceExpiryCondition(issueStateIndex, event.target.value)} placeholder="写明什么条件使资源过期；不要只写“定时”。" /></label>
            <p role="note">当前 Resource/Runtime 只表达获取、消耗和容量，没有资源按时间过期的执行语义。填写条件会保留设计并让 Validator 明确报告该能力缺口，不会伪装为已通过。</p>
          </>}
        </> : <>
          <p>该光环由一个具体的状态创建动作建立。选择实际来源后，Validator 会用此状态 ID 关联创建动作和持续时间参数。</p>
          <label>状态创建来源
            <select ref={stateIssueSourceRef} aria-label={`${issueStateName}状态创建来源`} value={issueStateId ?? ""} onChange={(event) => {
              const selected = event.target.value;
              if (selected) bindStateDeclarationToCreator(issueStateIndex, selected);
            }}>
              <option value="">请选择已保存的状态创建动作</option>
              {issueStateId && !issueStateSourceOptions.some((source) => source.stateId === issueStateId) && <option value={issueStateId}>当前已保存 ID：{issueStateId}</option>}
              {issueStateSourceOptions.map((source) => <option key={source.stateId} value={source.stateId}>{source.stateId} · {source.skillSlot.toUpperCase()} · {source.target}</option>)}
            </select>
          </label>
          {issueStateCreatorSources.length > 0
            ? <ul aria-label={`${issueStateName}实际创建动作`}>{issueStateCreatorSources.map((source, index) => <li key={`${source.skillSlot}:${index}`}>{SLOTS.find((slot) => slot.id === source.skillSlot)?.label ?? source.skillSlot}：{source.action}</li>)}</ul>
            : <p role="status">当前尚未绑定创建动作。可选 ID 来自已保存的 state_apply 动作；没有候选时不会把描述文本当成创建证据。</p>}
          <label>状态名称<input aria-label="待处理状态名称" value={issueStateName} onChange={(event) => updateStateDeclarationName(issueStateIndex, event.target.value)} /></label>
          <label>光环效果与结束说明<textarea ref={stateIssueDescriptionRef} aria-label={`${issueStateName}状态规则说明`} value={stateDeclarationDescription(issueStateDeclaration)} onChange={(event) => updateStateRuleDescription(issueStateIndex, event.target.value)} /></label>
          <p role="note">当前可由此规则与 NumericTargetIR 表达的结束方式：持续设定秒数后结束。event-bound 结束需要明确的受支持机器事件；此编辑器不把自由文本冒充事件引用。</p>
          <label>持续时间（秒）<input ref={stateDurationRef} aria-label={`${issueStateName}持续时间秒`} type="number" min="0.1" step="any"
            disabled={!issueStateId}
            value={issueStateDuration?.value ?? ""}
            onChange={(event) => issueStateId && updateStateDuration(issueStateId, `${issueStateName}持续时间`, event.target.value)} /></label>
        </>}
        <button className="button-primary" type="button" disabled={busy || (issueStateIsResource
          ? resourceExpiryDecision === "UNCONFIRMED" || (resourceExpiryDecision === "EXPIRES" && !stateExpiryCondition(issueStateDeclaration))
          : !issueStateId || !issueStateName.trim() || (issueStateDuration ? !Number.isFinite(Number(issueStateDuration.value)) || Number(issueStateDuration.value) <= 0 || issueStateDuration.unit !== "seconds" : true))}
          onClick={() => void save()}>{busy ? "正在保存…" : "保存规则并返回数值审核"}</button>
      </section>}
      <label>机制说明（每行一项）<textarea aria-label="创作机制说明" value={record.draft.mechanism_notes.join("\n")} onChange={(event) => {
        dirty.current = true;
        if (!reportedDirty.current) {
          reportedDirty.current = true;
          onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
        }
        setRecord({...record, draft: {...record.draft, mechanism_notes: event.target.value.split("\n")}});
      }} /></label>
      <label>状态与时效说明（每行一项）<textarea ref={stateDescriptionsRef} data-diagnostic-path="states" aria-label="创作状态说明" value={record.draft.states.join("\n")} onChange={(event) => {
        dirty.current = true;
        if (!reportedDirty.current) {
          reportedDirty.current = true;
          onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
        }
        setConfirmStatesAsWording(false);
        setRecord({...record, draft: {...record.draft, states: event.target.value.split("\n")}});
      }} /></label>
      {record.draft.typed_states && <label><input type="checkbox" checked={confirmStatesAsWording} disabled={JSON.stringify(record.draft.states) === JSON.stringify(baseDraft.current?.states ?? record.draft.states)} onChange={(event) => setConfirmStatesAsWording(event.target.checked)} />确认状态文本仅为措辞调整，保留已保存的 Typed State</label>}
      {record.draft.mechanism_gap && <p>机制缺口：原响应包含尚未恢复的内部规则；原始内容保存在加密工件中，尚未验证。</p>}
      </details>}
      {proposal && activeProductStep === "skills" && proposal.slot === selectedSkillSlot && <section className="combat-authoring-proposal" data-ai-review-key={`skill:${proposal.attempt_id ?? proposal.slot}`} aria-label={proposal.repairIssueId ? "AI 修复差异预览" : "局部 AI 提案"}>
        <h4 tabIndex={-1} data-ai-review-heading>{proposal.repairIssueId ? `${SLOTS.find((slot) => slot.id === proposal.slot)?.label} · 修复建议差异` : `${SLOTS.find((slot) => slot.id === proposal.slot)?.label} 的局部提案`}</h4>
        {proposal.repairIssueId && <div className="combat-repair-plan">
          <strong>修复计划</strong>
          <ul>
            <li>只修改 {SLOTS.find((slot) => slot.id === proposal.slot)?.label} 的名称、说明、触发条件或动作。</li>
            <li>其他技能、数值和命座保持不变；接受时使用当前修订号保存。</li>
            <li>保存后重新读取并检查创作草稿结构；机制执行仍需单独验证。</li>
          </ul>
          {proposal.repairInstruction && <p>{proposal.repairInstruction}</p>}
        </div>}
        <div className="combat-ai-scope-diff combat-repair-field-diff">
          {proposalDiff.map((item) => <article key={item.key} data-changed={item.before !== item.after}>
            <strong>{item.label}{item.before !== item.after ? " · 已修改" : " · 未变化"}</strong>
            <div><span>修复前</span><p>{item.before || "未填写"}</p></div>
            <div><span>建议内容</span><p>{item.after || "未填写"}</p></div>
            {item.before !== item.after && <p className="combat-inline-text-diff">{diffReadableText(item.before, item.after).map((part, index) => part.kind === "removed"
              ? <del key={index}>{part.text}</del>
              : part.kind === "added" ? <ins key={index}>{part.text}</ins> : <span key={index}>{part.text}</span>)}</p>}
          </article>)}
        </div>
        <ReadableActionDiff before={proposalBefore?.actions ?? []} after={proposal.skill.actions} />
        {proposal.repairIssueId && <p className="combat-repair-preserved-content">未修改：其他 5 个技能槽、核心玩法、数值和六命座。</p>}
        <div className="combat-proposal-actions">
          <button className="button-primary" type="button" onClick={() => {
            void acceptDraft(
              {...record.draft, r_status: proposal.slot === "r" ? "DEFINED" : record.draft.r_status, skills: {...record.draft.skills, [proposal.slot]: proposal.skill}},
              proposal.expected_revision,
              proposal.repairIssueId ? {issueId: proposal.repairIssueId, slot: proposal.slot, fieldPath: proposal.repairFieldPath ?? null} : undefined,
              {step: "skills", slot: proposal.slot as CombatSkillSlotV2},
            ).then((saved) => { if (saved) setProposal(null); });
          }}>{proposal.repairIssueId ? "接受并保存修复建议" : "接受局部提案"}</button>
          <button className="button-secondary" type="button" onClick={rejectSkillProposal}>{proposal.repairIssueId ? "拒绝修复建议" : "拒绝局部提案"}</button>
        </div>
      </section>}
      {activeProductStep === "constellations" && <section className="combat-authoring-product-panel" aria-label="六命座设计">
        <header className="combat-authoring-section-heading">
          <div><h4>六命座设计</h4><p>先确定 C1–C6 的机制与效果；数值在下一步统一设计。</p></div>
          <div className="combat-authoring-constellation-actions">
            <button className="button-secondary" type="button" disabled={busy} onClick={() => void proposeName("constellation_group", null)}>AI 优化整组六命座名称</button>
            {run.authoring_name_proposals?.some((item) => item.target_type === "constellation_group" && item.attempt_id !== nameProposal?.attempt_id) && <button className="button-secondary" type="button" onClick={() => setNameProposalOverride(run.authoring_name_proposals?.find((item) => item.target_type === "constellation_group") ?? null)}>查看待审整组名称</button>}
            <button className="button-secondary" type="button" disabled={busy || dirty.current} onClick={() => void proposeNumeric(null, null, false, "constellations", true)}>
              {redesigningConstellations ? "正在生成新方案…" : "AI 重新设计六命座"}
            </button>
          </div>
          <span>{visibleConstellations.filter((item) => item.name.trim() && item.effect.trim()).length}/6 已写入草稿</span>
        </header>
        {redesigningConstellations && <p className="combat-stage-guidance" role="status">正在为 C1–C6 生成新方案；已有命座和数值尚未修改。</p>}
        <nav className="combat-constellation-selector" aria-label="选择命座">
          {Array.from({length: 6}, (_, index) => {
            const id = `C${index + 1}`;
            const pending = constellationProposalItems.find((entry) => entry.id === id && ["AVAILABLE", "CONFLICT"].includes(entry.status));
            const item = pending?.proposed ?? visibleConstellations.find((entry) => entry.id === id);
            return <button key={id} type="button" aria-pressed={activeConstellationId === id} data-status={item?.name && item.effect ? "complete" : "incomplete"} onClick={() => {setActiveConstellationId(id); setNameProposalOverride(null);}}>
              <strong>{id}</strong><span>{item?.name || "待设计"}{pending ? " · 待审" : ""}</span>
            </button>;
          })}
        </nav>
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="name:constellation_group" />
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="numeric:constellations" />
        {nameProposal?.target_type === "constellation_group" && <section className="combat-authoring-name-group-proposal" aria-label="整组六命座名称协调建议" data-ai-review-key={`name:${nameProposal.attempt_id}:group`}>
          <header><div><p className="section-label">整组命名提案 · 仅修改名称</p><h4 tabIndex={-1} data-ai-review-heading>整组六命座名称协调建议</h4><p>当前名称可能来自待审命座或已保存草稿；命座效果、数值和 C3 progression 不会因命名改变。</p></div></header>
          <div className="combat-authoring-constellation-actions">
            <button className="button-primary" type="button" disabled={busy || !groupNameSelections(false).length} onClick={() => void applyNameSelections(groupNameSelections(false))}>接受全部新名称</button>
            <button className="button-secondary" type="button" disabled={busy || !groupNameSelections(true).length} onClick={() => void applyNameSelections(groupNameSelections(true))}>只接受选中的新名称</button>
            <button className="button-ghost" type="button" disabled={busy} onClick={() => void rejectNameProposal()}>拒绝整组命名建议</button>
          </div>
          {Object.keys(nameProposal.unavailable_constellation_targets ?? {}).length > 0 && <p className="combat-stage-guidance" role="status">
            以下命座缺少可命名的机制，本次没有生成名称：{Object.entries(nameProposal.unavailable_constellation_targets ?? {}).map(([id, reason]) => `${id}：${reason}`).join("；")}
          </p>}
          <table className="combat-constellation-name-table" aria-label="六命座名称新旧对比">
            <thead><tr><th>命座</th><th>当前名称</th><th>AI 建议名称</th><th>审核操作</th></tr></thead>
            <tbody>{nameProposal.proposal.items.map((entry) => {
              const selectedIndex = nameSelections[entry.target_id] ?? 0;
              const candidateIndex = entry.candidates[selectedIndex] && nameCandidateAvailable(nameProposal, entry.candidates[selectedIndex])
                ? selectedIndex : entry.candidates.findIndex((candidate) => nameCandidateAvailable(nameProposal, candidate));
              const candidate = candidateIndex >= 0 ? entry.candidates[candidateIndex] : null;
              const appliedName = nameProposal.applied_names[entry.target_id];
              const keptName = nameProposal.kept_names?.[entry.target_id];
              const sourceAttemptId = constellationNameSource(entry.target_id);
              const originalName = nameProposal.constellation_original_names?.[entry.target_id] || "未命名";
              const key = groupNameDraftKey(entry.target_id);
              const resolved = Boolean(appliedName || keptName);
              return <tr key={entry.target_id} data-name-target={entry.target_id}>
                <th scope="row"><label className="combat-name-batch-select">
                  <input type="checkbox" aria-label={`选择接受${entry.target_id}新名称`}
                    checked={groupNameTargetSelection[entry.target_id] ?? true} disabled={busy || resolved || !candidate}
                    onChange={(event) => setGroupNameTargetSelection((current) => ({...current, [entry.target_id]: event.target.checked}))} />
                  {entry.target_id}
                </label></th>
                <td data-column="当前名称" data-name-source={sourceAttemptId ? "pending_proposal" : "saved_draft"}>
                  <strong>{originalName}</strong><small>{sourceAttemptId ? "待审候选" : "已保存草稿"} · 机制保持不变</small>
                </td>
                <td data-column="AI 建议名称">
                  {candidate ? <>
                    <input aria-label={`${entry.target_id}批量建议名称`} value={groupNameDrafts[key] ?? candidate.name}
                      disabled={busy || resolved} onChange={(event) => setGroupNameDrafts((current) => ({...current, [key]: event.target.value}))} />
                    {entry.candidates.length > 1 && !resolved && <select aria-label={`${entry.target_id}批量名称候选`} value={candidateIndex} onChange={(event) => {
                      const index = Number(event.target.value);
                      setNameSelections((current) => ({...current, [entry.target_id]: index}));
                      setGroupNameDrafts((current) => ({...current, [key]: entry.candidates[index].name}));
                    }}>{entry.candidates.map((option, index) => nameCandidateAvailable(nameProposal, option)
                      ? <option key={index} value={index}>{option.name}</option> : null)}</select>}
                    <details><summary>命名思路</summary><p>{candidate.rationale}</p><p>{candidate.theme_association}</p></details>
                  </> : <p>没有可用名称；历史候选仅保留作审计。</p>}
                </td>
                <td data-column="审核操作">
                  {resolved ? <p role="status">{appliedName ? `已接受：${appliedName}` : `保留原名：${keptName}`}</p> : candidate && <div className="combat-proposal-actions">
                    <button type="button" className="button-primary" disabled={busy} onClick={() => void applyNameSelections([{target_id: entry.target_id, candidate_index: candidateIndex, decision: "APPLY"}])}>接受此名称</button>
                    <button type="button" className="button-secondary" disabled={busy} onClick={() => void applyNameSelections([{target_id: entry.target_id, decision: "KEEP_CURRENT"}])}>保留当前名称</button>
                    <button type="button" className="button-ghost" disabled={busy} onClick={() => void saveGroupNameCandidate(entry.target_id, candidateIndex, groupNameDrafts[key] ?? candidate.name)}>保存名称修改</button>
                  </div>}
                </td>
              </tr>;
            })}</tbody>
          </table>
        </section>}
        {(() => {
          const index = Number(activeConstellationId.slice(1)) - 1;
          const pendingState = constellationProposalItems.find((entry) => entry.id === activeConstellationId
            && (entry.status === "AVAILABLE" || entry.status === "CONFLICT") && !entry.rule_issues?.length);
          const pendingItem = pendingState ? numericProposal?.numeric.constellations.find((entry) => entry.id === activeConstellationId) : null;
          const sourceAttemptId = pendingItem ? numericProposal?.attempt_id ?? null : null;
          const item = pendingItem ?? visibleConstellations.find((entry) => entry.id === activeConstellationId) ?? {id: activeConstellationId, name: "", effect: ""};
          const complete = Boolean(item.name.trim() && item.effect.trim());
          const linkedNumbers = numericGroups.find((group) => group.id === activeConstellationId)?.values ?? [];
          return <section className="combat-constellation-card" data-diagnostic-constellation={activeConstellationId} data-status={complete ? "complete" : "incomplete"}>
            <header><div><p className="section-label">{activeConstellationId} · {sourceAttemptId ? "待审候选" : "已保存草稿"} · {complete ? "已填写" : "待设计"}</p><h5>{item.name || "命座名称待补充"}</h5></div>
              {linkedNumbers.length > 0 && <button className="button-ghost" type="button" onClick={() => {
                setRequestedProductStep("numbers");
                setActiveNumericGroupId(activeConstellationId as NumericGroupId);
                setActiveNumericId(linkedNumbers[0].authoring_id);
              }}>查看 {linkedNumbers.length} 项关联数值</button>}
            </header>
            <div className="combat-constellation-fields">
              <div className="combat-authoring-name-field">
                <label>命座名称<input aria-label={`${activeConstellationId}命座名称`} data-diagnostic-path={`numeric.constellations[${index}].name`} value={item.name}
                  onChange={(event) => sourceAttemptId ? editProposalConstellation(activeConstellationId, "name", event.target.value) : updateConstellationField(activeConstellationId, "name", event.target.value)}
                  onBlur={sourceAttemptId ? undefined : (event) => void saveNameOnly("constellation", activeConstellationId, event.currentTarget.value)} /></label>
                <button className="button-ghost combat-inline-ai" type="button" disabled={busy} onClick={() => void proposeName("constellation", activeConstellationId, sourceAttemptId)}>AI 重新命名</button>
              </div>
              {nameProposal?.target_type === "constellation" && nameProposal.target_id === activeConstellationId && <>
                <AuthoringNameProposalCard
                  proposal={nameProposal}
                  targetId={activeConstellationId}
                  currentRevision={record.revision}
                  selectedIndex={nameSelections[activeConstellationId] ?? 0}
                  busy={busy}
                  applyLabel="接受修改"
                  beforeName={nameProposal.constellation_original_names?.[activeConstellationId] ?? item.name}
                  onReject={() => void rejectNameProposal()}
                  onRegenerate={() => void proposeName("constellation", activeConstellationId, sourceAttemptId, true, `name-review:${nameProposal.attempt_id}:${activeConstellationId}`)}
                  feedback={reviewNavigation.feedback}
                  preference={namePreference}
                  onPreferenceChange={setNamePreference}
                  onSelect={(candidateIndex) => setNameSelections((current) => ({...current, [activeConstellationId]: candidateIndex}))}
                  onApply={() => void applyNameCandidate(activeConstellationId)}
                  onEditCandidate={(index, name) => saveGroupNameCandidate(activeConstellationId, index, name)}
                />
              </>}
              <RecentAuthoringNameNotice change={run.recent_authoring_change as RecentAuthoringChange} targetType="constellation" targetId={activeConstellationId} />
              <label>效果说明<textarea aria-label={`${activeConstellationId}命座效果`} data-diagnostic-path={`numeric.constellations[${index}].effect`} rows={5} value={item.effect} readOnly={activeConstellationId === "C3"}
                onChange={(event) => sourceAttemptId ? editProposalConstellation(activeConstellationId, "effect", event.target.value) : updateConstellationField(activeConstellationId, "effect", event.target.value)} /></label>
              {sourceAttemptId && <button className="button-secondary" type="button" disabled={busy || !proposalConstellationEdits[`${sourceAttemptId}:${activeConstellationId}`]} onClick={() => void saveProposalConstellation(activeConstellationId)}>保存当前候选修改</button>}
              {activeConstellationId === "C3" && <>
                <p className="combat-stage-guidance">C3 的效果由程序固定组装：普通攻击、E、Q 等级 +3；配置 R 时也提升 R；最高 15 级。被动与 Support 不受影响。AI 只提供 C3 名称。</p>
                {record.validation.issues.some((issue) => issue.rule_code.startsWith("C3_FIXED_")) && <button
                  className="button-secondary"
                  type="button"
                  disabled={busy || dirty.current}
                  onClick={() => void upgradeC3()}
                  data-testid="upgrade-current-c3-rule"
                >更新为当前 C3 等级规则</button>}
              </>}
            </div>
            {item.effect && <button className="button-ghost combat-inline-ai" type="button" disabled={busy || dirty.current} onClick={() => activeConstellationId === "C3"
              ? void proposeName("constellation", activeConstellationId, sourceAttemptId)
              : void proposeNumeric(null, activeConstellationId, false, "all", false, instruction, sourceAttemptId)}>{activeConstellationId === "C3" ? "AI 重新设计 C3 名称" : `AI 修改 ${activeConstellationId}`}</button>}
            <RecentNumericChangeNotice change={run.recent_authoring_change as RecentAuthoringChange} constellationId={activeConstellationId} />
            <AIReviewFeedback feedback={reviewNavigation.feedback} source={`name:${activeConstellationId}`} />
            <AIReviewFeedback feedback={reviewNavigation.feedback} source={`mechanic:${activeConstellationId}`} />
          </section>;
        })()}
        <p className="combat-stage-guidance">保存后会检查 C1–C6 是否齐全、名称和效果是否完整。还没有完成的命座可以直接手动填写。</p>
      </section>}

      {activeProductStep === "numbers" && <section className="combat-authoring-product-panel" aria-label="技能与命座数值设计">
        <header className="combat-authoring-section-heading"><div><h4>数值与成长</h4><p>基础技能等级上限 12，三命有效等级上限 15；已有参数可直接编辑。</p></div></header>
        <NumericTaskStatus
          proposal={numericProposalBelongsToNumbers ? numericProposal : null}
          draft={record.draft}
          currentRevision={record.revision}
          selectedValues={numericProposalSelections}
          numericEditsPending={numericEditsPending.current}
          savedNumericCount={currentNumeric.values.length}
          generationBlockers={numericBlockers}
          busy={busy}
          onInspectIssue={inspectNumericIssue}
          onInspectDesignTask={inspectNumericDesignTask}
          onViewValues={() => {
            const list = document.querySelector<HTMLElement>(".combat-numeric-proposal-list");
            if (!list) return;
            list.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
            list.querySelector<HTMLInputElement>('input:not([type="checkbox"])')?.focus({preventScroll: true});
          }}
          onSaveDraft={() => void saveNumericProposalDraft("numbers")}
          onSaveAndContinue={() => void saveNumericProposalDraft("review")}
          onRevalidate={() => void revalidateNumericProposal()}
          onReject={() => void rejectNumericProposal()}
        />
        <div className="combat-numeric-primary-actions" data-testid="numeric-generation-actions">
          <button
            className="button-primary combat-numeric-generate-primary"
            type="button"
            disabled={numericBlockers.length > 0}
            onClick={() => onStartNumericGeneration(hasSavedNumericValues)}
          >
            {busy ? "正在生成数值方案…" : hasSavedNumericValues ? "AI 重新设计数值方案" : "AI 生成完整数值方案"}
          </button>
          <button
            className="button-secondary"
            type="button"
            onClick={() => {
              if (!manualNumericDetailsRef.current) return;
              manualNumericDetailsRef.current.open = true;
              manualNumericDetailsRef.current.scrollIntoView({behavior: "smooth", block: "center"});
            }}
          >手动添加参数</button>
        </div>
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="guided-numbers" />
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="numeric:numbers" />
        {record.draft.standard_growth_curve && <p className="combat-growth-note">成长基线：项目确认的等级成长数据；自定义 12/15 级锚点按既有规则展开。</p>}
        {numericProposalBelongsToNumbers && numericProposal && numericProposal.numeric.values.length > 0 && <NumericProposalReview
          proposal={numericProposal}
          draft={record.draft}
          currentRevision={record.revision}
          busy={busy}
          selectedValues={numericProposalSelections}
          onToggleValue={(authoringId, selected) => setNumericProposalSelections((current) => ({...current, [authoringId]: selected}))}
          onEditValue={editNumericProposalValue}
          onAccept={() => void acceptNumericProposalValues()}
          onDecisionReview={reviewMechanicDecision}
        />}
        {numericGroups.length > 0 && <>
          <nav className="combat-numeric-group-selector" aria-label="按技能和命座筛选数值">
            {numericGroups.map((group) => <button key={group.id} type="button" aria-pressed={selectedNumericGroup?.id === group.id} onClick={() => {
              setActiveNumericGroupId(group.id);
              setActiveNumericId(group.values[0]?.authoring_id ?? "");
            }}><span>{group.label}</span><small>{group.values.length} 项</small></button>)}
          </nav>
          {selectedNumericGroup && <>
            <nav className="combat-numeric-parameter-selector" aria-label={`${selectedNumericGroup.label}参数`}>
              {selectedNumericGroup.values.map((entry) => <button key={entry.authoring_id} type="button" aria-pressed={selectedNumericEntry?.authoring_id === entry.authoring_id} onClick={() => setActiveNumericId(entry.authoring_id)}>{entry.label}</button>)}
            </nav>
            {selectedNumericEntry && <article className="combat-numeric-card combat-numeric-focus" data-diagnostic-number={selectedNumericEntry.authoring_id} data-ai-changed={numericProposal?.numeric.values.some((item) => item.authoring_id === selectedNumericEntry.authoring_id && item.value !== selectedNumericEntry.value) ? "true" : "false"}>
              <header><div><p className="section-label">{selectedNumericGroup.label}</p><h5>{selectedNumericEntry.label}</h5><p>当前值：{formatNumericPoint(selectedNumericEntry.value, selectedNumericEntry.unit)}</p><NumericUnitDetail unit={selectedNumericEntry.unit} /></div></header>
              <label>查看等级<select aria-label={`${selectedNumericEntry.label}成长等级`} value={selectedNumericLevel} onChange={(event) => setSelectedNumericLevel(Number(event.target.value))}>{Array.from({length: 15}, (_, index) => <option key={index + 1} value={index + 1}>等级 {index + 1}</option>)}</select></label>
              <p className="combat-numeric-level-readout" data-testid="selected-numeric-value">等级 {selectedNumericLevel}：{selectedNumericEntry.level_values.length === 15
                ? formatNumericPoint(selectedNumericEntry.level_values[selectedNumericLevel - 1], selectedNumericEntry.unit)
                : selectedNumericLevel === 1
                  ? formatNumericPoint(selectedNumericEntry.value, selectedNumericEntry.unit)
                  : selectedNumericLevel === 12 && selectedNumericEntry.level_12 !== null
                    ? formatNumericPoint(selectedNumericEntry.level_12, selectedNumericEntry.unit)
                    : selectedNumericLevel === 15 && selectedNumericEntry.level_15 !== null
                      ? formatNumericPoint(selectedNumericEntry.level_15, selectedNumericEntry.unit)
                      : "当前没有该等级的已展开成长值"}</p>
              <label>基础数值<input aria-label={`数值 ${selectedNumericEntry.label}`} data-diagnostic-path={`numeric.values.${selectedNumericEntry.authoring_id}.value`} value={selectedNumericEntry.value} onChange={(event) => {
                dirty.current = true;
                if (!reportedDirty.current) {
                  reportedDirty.current = true;
                  onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
                }
                const numeric = record.draft.numeric ?? currentNumeric;
                setRecord({...record, draft: {...record.draft, numeric: {...numeric, values: numeric.values.map((item) => item.authoring_id === selectedNumericEntry.authoring_id ? {...item, value: event.target.value} : item)}}});
              }} /></label>
              {(["level_12", "level_15"] as const).map((field) => <label key={field}>{field === "level_12" ? "12 级锚点" : "15 级锚点"}<input aria-label={`${selectedNumericEntry.label} ${field === "level_12" ? "12级" : "15级"}`} data-diagnostic-path={`numeric.values.${selectedNumericEntry.authoring_id}.${field}`} value={selectedNumericEntry[field] ?? ""} onChange={(event) => {
                dirty.current = true;
                if (!reportedDirty.current) {
                  reportedDirty.current = true;
                  onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
                }
                const numeric = record.draft.numeric ?? currentNumeric;
                setRecord({...record, draft: {...record.draft, numeric: {...numeric, values: numeric.values.map((item) => item.authoring_id === selectedNumericEntry.authoring_id ? {...item, [field]: event.target.value || null} : item)}}});
              }} /></label>)}
              <RecentNumericChangeNotice change={run.recent_authoring_change as RecentAuthoringChange} authoringId={selectedNumericEntry.authoring_id} />
              <button className="button-ghost combat-inline-ai" type="button" disabled={busy || dirty.current} onClick={() => void proposeNumeric(selectedNumericEntry.authoring_id, null)}>AI 修改此参数</button>
              <AIReviewFeedback feedback={reviewNavigation.feedback} source={`numeric:${selectedNumericEntry.authoring_id}`} />
            </article>}
          </>}
        </>}
        {record.draft.stage_c_proposal && !record.draft.numeric && <details className="combat-authoring-advanced" open>
          <summary>已保存的旧版数值内容</summary>
          <div className="combat-stage-c-fields">
            {Object.entries(asRecord(record.draft.stage_c_proposal.values) ?? {}).map(([key, value], index) => <label key={key}>{numericLabel(key, index)}<input aria-label={`已保存数值 ${numericLabel(key, index)}`} data-diagnostic-path={`numeric.values.${key}`} value={String(value)} onChange={(event) => {
              dirty.current = true;
              if (!reportedDirty.current) {
                reportedDirty.current = true;
                onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
              }
              const stageC = record.draft.stage_c_proposal!;
              setRecord({...record, draft: {...record.draft, stage_c_proposal: {...stageC, values: {...asRecord(stageC.values), [key]: event.target.value}}}});
            }} /></label>)}
          </div>
        </details>}
        <details className="combat-authoring-advanced" ref={manualNumericDetailsRef}>
          <summary>手动添加固定数值参数</summary>
          <div className="combat-manual-numeric-form">
            <label>关联技能或命座<select aria-label="数值关联技能或命座" value={manualNumericTarget} onChange={(event) => setManualNumericTarget(event.target.value)}>
              {SLOTS.filter((slot) => slot.id !== "r" || record.draft.r_status === "DEFINED").map((slot) => <option key={slot.id} value={slot.id}>{slot.label}</option>)}
              {Array.from({length: 6}, (_, index) => <option key={`C${index + 1}`} value={`c${index + 1}`}>C{index + 1} 命座</option>)}
            </select></label>
            <label>参数名称<input aria-label="新数值参数名称" value={manualNumericLabel} onChange={(event) => setManualNumericLabel(event.target.value)} placeholder="例如：回响折击伤害倍率" /></label>
            <label>数值<input aria-label="新数值参数值" type="number" min="0" step="any" value={manualNumericValue} onChange={(event) => setManualNumericValue(event.target.value)} /></label>
            <label>单位<input aria-label="新数值参数单位" value={manualNumericUnit} onChange={(event) => setManualNumericUnit(event.target.value)} /></label>
            <button className="button-secondary" type="button" disabled={busy} onClick={addManualNumeric}>添加数值参数</button>
          </div>
        </details>
        <details className="combat-authoring-advanced">
          <summary>输出循环与数值高级内容</summary>
          {record.draft.numeric && <label className="combat-authoring-rotations">输出循环（每行一项）<textarea aria-label="数值输出循环" value={record.draft.numeric.rotations.join("\n")} onChange={(event) => {
            dirty.current = true;
            if (!reportedDirty.current) {
              reportedDirty.current = true;
              onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
            }
            setRecord({...record, draft: {...record.draft, numeric: {...record.draft.numeric!, rotations: event.target.value.split("\n")}}});
          }} /></label>}
        </details>
      </section>}

      {activeProductStep === "review" && <AuthoringReviewPanel
        record={record}
        pendingNumericDraft={numericProposal?.numeric_draft_saved ? numericProposal : null}
        brief={run.brief ?? ""}
        recentChange={run.recent_authoring_change as RecentAuthoringChange}
        busy={busy}
        unsavedChanges={dirty.current}
        formalDesignOpen={formalDesignOpen}
        onToggleFormalDesign={() => setFormalDesignOpen((open) => !open)}
        onNavigate={(step) => { persistProductStep(step); setRequestedProductStep(step); }}
        onSelectConstellation={(id) => { setActiveConstellationId(id); setRequestedProductStep("constellations"); }}
        onFinalize={(accept) => void finalizeDesign(accept)}
        onCompileRuntime={() => void compileRuntimeCandidate()}
        onOpenRuntimeDraft={onOpenRuntimeDraft}
        onContinueEditing={() => { persistProductStep("skills"); void continueEditing(); }}
      />}

      {activeProductStep === "constellations" && mechanicReviews.map((review) => <section
        key={review.attempt_id} id={`constellation-review-${review.attempt_id}`} data-ai-review-key={`mechanic:${review.attempt_id}`} className="combat-constellation-mechanic-review" aria-label={`${review.target_id}命座机制修改对比`}>
        <header><h4 tabIndex={-1} data-ai-review-heading>{review.target_id} · 待审命座机制修改</h4><p>接受后只更新原待审候选的机制；该命座仍等待你决定是否写入草稿。</p></header>
        <ConstellationDiff label={`${review.target_id}机制前后内容`} before={review.before} after={review.after} />
        {review.compatibility_status === "STALE" && <p role="alert">原候选或草稿修订已变化；建议仍保留，请重新载入并核对后继续。</p>}
        <div className="combat-proposal-actions">
          <button type="button" className="button-primary" disabled={busy || review.compatibility_status !== "CURRENT"} onClick={() => void reviewConstellationMechanic(review, "APPLY")}>接受修改</button>
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void reviewConstellationMechanic(review, "REJECT")}>拒绝修改</button>
          <button type="button" className="button-ghost" disabled={busy} onClick={() => setAdjustingMechanicReview(adjustingMechanicReview === review.attempt_id ? null : review.attempt_id)}>继续调整</button>
        </div>
        {adjustingMechanicReview === review.attempt_id && <label>调整要求<textarea aria-label={`${review.target_id}机制调整要求`} value={instruction} onChange={(event) => setInstruction(event.target.value)} />
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void proposeNumeric(null, review.target_id, false, "all", false, instruction, review.parent_attempt_id)}>生成新的机制建议</button>
        </label>}
      </section>)}
      {numericProposal && activeProductStep === "constellations" && numericProposalBelongsToConstellations
        && (!numericProposal.target_authoring_id || selectedNumericEntry?.authoring_id === numericProposal.target_authoring_id)
        && (!numericProposal.target_constellation_id || activeConstellationId === numericProposal.target_constellation_id)
        && <section data-ai-review-key={`numeric:${numericProposal.attempt_id}`} className="combat-numeric-proposal" aria-label="数值与命座提案" data-testid="authoring-proposal-diff" data-redesign-existing={numericProposal.redesign_existing ? "true" : "false"}>
        {isConstellationGroupProposal && (numericProposal.compatibility_status === "STALE" || numericProposal.expected_revision !== record.revision)
          ? <p role="status">整组提案来自修订 {numericProposal.expected_revision}，当前草稿为修订 {record.revision}。C1–C6 已逐项比较：空缺项可以补全，已变化项需要选择保留或覆盖。</p>
          : !isConstellationGroupProposal && (numericProposal.compatibility_status === "STALE" || numericProposal.mapping_status === "UNMAPPED" || numericProposal.expected_revision !== record.revision)
            ? <p role="alert">此提案绑定修订 {numericProposal.expected_revision}，当前草稿为修订 {record.revision}；{numericProposal.mapping_status === "UNMAPPED" ? "参数 ID 无法映射到当前草稿。" : "草稿已变化，无法确认提案目标未被用户修改。"}为保护现有内容，已停用接受操作。</p>
            : null}
        <p className="section-label" role="heading" aria-level={4} tabIndex={-1} data-ai-review-heading>{numericProposal.proposal_scope === "constellations" ? "六命座提案" : numericProposal.proposal_scope === "numbers" ? "数值提案" : "局部数值或命座提案"} · 修改范围已保存</p>
        {numericProposal.proposal_scope === "numbers" && <p role="note" data-testid="numeric-proposal-source-version">
          本次数值提案依据已保存创作草稿修订 {numericProposal.expected_revision} 中的技能、C1–C6 与机制生成。其他待审技能、命名或命座候选未被合并、接受或写入。
        </p>}
        {numericProposal.redesign_existing && numericProposal.proposal_scope === "numbers" && <p role="note">完整数值方案重设计：接受后只更新这些数值与成长参数；技能、C1–C6、机制和其他草稿内容保持不变。</p>}
        {numericProposal.redesign_existing && numericProposal.proposal_scope === "constellations" && <aside className="combat-constellation-numeric-impact" aria-label="命座重设计关联数值检查">
          <strong>命座机制变更与数值引用</strong>
          {redesignedConstellationImpacts.length > 0
            ? <ul>{redesignedConstellationImpacts.map((impact) => <li key={impact.id}>
              <span>{impact.id} 的效果发生变化。</span>
              {impact.references.length > 0
                ? <small>关联数值保留供复核：{impact.references.map((item) => `${item.label}（${item.authoring_id}）`).join("、")}</small>
                : <small>当前没有使用 {impact.id.toLowerCase()}_ 参数前缀的已保存数值。</small>}
            </li>)}</ul>
            : <p>未发现因效果变化需要复核的现有数值；所有已保存数值都保持原样。</p>}
        </aside>}
        <div className={`combat-ai-scope-diff combat-repair-field-diff${numericProposal.numeric.constellations.length ? " combat-constellation-review-list" : ""}`}>
          {numericProposal.numeric.values.map((item) => {
            const before = record.draft.numeric?.values.find((saved) => saved.authoring_id === item.authoring_id);
            const changed = !before || before.label !== item.label || before.value !== item.value || before.unit !== item.unit
              || before.level_12 !== item.level_12 || before.level_15 !== item.level_15
              || JSON.stringify(before.level_values) !== JSON.stringify(item.level_values);
            const changedLevels = before ? numericGrowthDiff(before.level_values, item.level_values) : [];
            return <article key={item.authoring_id} data-changed={changed}>
              <strong>{item.label} · {numericUnitLabel(item.unit)}{changed ? " · 已修改" : " · 未变化"}</strong>
              <div><span>当前值</span><p>{before ? `${formatNumericPoint(before.value, before.unit)} · 12 级 ${formatNumericPoint(before.level_12 ?? "固定", before.unit)} · 15 级 ${formatNumericPoint(before.level_15 ?? "固定", before.unit)}` : "尚未保存"}</p></div>
              <div><span>AI 建议</span><p>{`${formatNumericPoint(item.value, item.unit)} · 12 级 ${formatNumericPoint(item.level_12 ?? "固定", item.unit)} · 15 级 ${formatNumericPoint(item.level_15 ?? "固定", item.unit)}`}</p></div>
              {changed && <p className="combat-inline-text-diff"><del>{before ? formatNumericPoint(before.value, before.unit) : "未填写"}</del><ins>{formatNumericPoint(item.value, item.unit)}</ins></p>}
              <NumericUnitDetail unit={item.unit} />
              {changedLevels.length > 0 && <ul className="combat-numeric-level-diff">{changedLevels.map((line) => <li key={line}>{line}</li>)}</ul>}
            </article>;
          })}
          {numericProposal.numeric.constellations.map((item) => {
            const proposalState = constellationProposalItems.find((entry) => entry.id === item.id);
            const editKey = `${numericProposal.attempt_id ?? ""}:${item.id}`;
            const candidateEdits = proposalConstellationEdits[editKey];
            const candidateName = candidateEdits?.name ?? item.name;
            const candidateEffect = candidateEdits?.effect ?? item.effect;
            const hasUnsavedCandidateEdit = Boolean(candidateEdits && Object.keys(candidateEdits).length > 0);
            const current = proposalState?.current ?? visibleConstellations.find((saved) => saved.id === item.id) ?? null;
            const status = proposalState?.status ?? (
              current && current.name === item.name && current.effect === item.effect
                ? "APPLIED"
                : numericProposal.compatibility_status === "CURRENT" ? "AVAILABLE" : "CONFLICT"
            );
            const ruleIssues = proposalState?.rule_issues ?? [];
            const statusLabel = ruleIssues.length > 0
              ? "固定规则不符合"
              : status === "APPLIED"
              ? "已应用"
              : status === "KEPT_CURRENT" ? "已保留当前内容"
                : status === "REJECTED" ? "已拒绝建议"
                  : status === "CONFLICT" ? "存在修改冲突" : "待审核候选";
            const currentText = current && (current.name || current.effect)
              ? `${current.name}：${current.effect}`
              : "尚未设计";
            const baseText = proposalState?.base_known
              ? proposalState.base
                ? `${proposalState.base.name}：${proposalState.base.effect}`
                : "生成时尚未配置"
              : "没有可恢复的生成前版本";
            const nameAlreadyApplied = hasAppliedConstellationName(
              run,
              item.id,
              candidateName,
              numericProposal.attempt_id ?? null,
            );
            return <article key={item.id} data-changed={status !== "APPLIED"} data-constellation-id={item.id} data-constellation-status={status}>
              <strong>{item.id} · {candidateName} · {statusLabel}</strong>
              <ConstellationDiff label={`${item.id}命座内容对比`} before={current} after={{name: candidateName, effect: candidateEffect}} />
              {nameAlreadyApplied && status !== "APPLIED" && <p role="status">名称“{candidateName}”已同步应用；本条命座机制仍按上方状态单独审核。</p>}
              <details><summary>查看生成时的原始版本</summary><p>{baseText}</p></details>
              <div className="combat-constellation-proposal-editor">
                <label>{item.id} 待审名称<input
                  aria-label={`${item.id}待审命座名称`}
                  value={candidateName}
                  onChange={(event) => editProposalConstellation(item.id, "name", event.target.value)}
                  disabled={busy || status === "APPLIED" || status === "KEPT_CURRENT" || status === "REJECTED"}
                /></label>
                <label>{item.id} 待审机制<textarea
                  aria-label={`${item.id}待审命座机制`}
                  rows={4}
                  value={candidateEffect}
                  readOnly={item.id === "C3"}
                  onChange={(event) => editProposalConstellation(item.id, "effect", event.target.value)}
                  disabled={busy || item.id === "C3" || status === "APPLIED" || status === "KEPT_CURRENT" || status === "REJECTED"}
                /></label>
                {item.id === "C3" && <p className="combat-stage-guidance">C3 固定为程序定义的技能等级提升；待审阶段只能改名。</p>}
                <div className="combat-proposal-actions">
                  <button className="button-secondary" type="button" disabled={busy || !hasUnsavedCandidateEdit} onClick={() => void saveProposalConstellation(item.id)}>
                    {busy && hasUnsavedCandidateEdit ? "正在保存候选…" : "保存候选修改"}
                  </button>
                  {status !== "APPLIED" && status !== "KEPT_CURRENT" && status !== "REJECTED" && <>
                    <button className="button-ghost" type="button" disabled={busy || hasUnsavedCandidateEdit || ruleIssues.length > 0} onClick={() => void proposeName("constellation", item.id, numericProposal.attempt_id ?? null, false, `pending-name:${item.id}`)}>AI 重新命名 {item.id}</button>
                    {item.id !== "C3" && <button className="button-ghost" type="button" disabled={busy || hasUnsavedCandidateEdit || ruleIssues.length > 0} onClick={() => void proposeNumeric(null, item.id, false, "all", false, `只重新设计 ${item.id} 的机制，保留当前候选名称。`, numericProposal.attempt_id ?? null, `pending-mechanic:${item.id}`)}>AI 重设计 {item.id} 机制</button>}
                    <AIReviewFeedback feedback={reviewNavigation.feedback} source={`pending-name:${item.id}`} />
                    <AIReviewFeedback feedback={reviewNavigation.feedback} source={`pending-mechanic:${item.id}`} />
                  </>}
                </div>
                {hasUnsavedCandidateEdit && <small role="status">此修改仅属于待审提案；保存前刷新会丢失。</small>}
              </div>
              {ruleIssues.length > 0 && <aside role="alert" className="combat-stage-guidance">
                <strong>{item.id} 未通过固定命座规则，不能应用。</strong>
                <ul>{ruleIssues.map((issue) => <li key={`${issue.code}-${issue.field_path}`}>{issue.message} {issue.suggestion}</li>)}</ul>
                <button className="button-secondary" type="button" onClick={() => {
                  setRequestedProductStep("constellations");
                  setActiveConstellationId(item.id);
                  setMessage(`已定位 ${item.id}。检查当前草稿和固定规则后，可单独重新设计或修复。`);
                }}>前往 {item.id} 工作区</button>
              </aside>}
              {status === "CONFLICT" && <>
                <p role="alert">此项与生成后的草稿修改冲突{proposalState?.conflict_fields.length ? `：${proposalState.conflict_fields.map((field) => field === "name" ? "名称" : "效果").join("、")}` : "。"}</p>
                <div className="combat-proposal-actions">
                  <button className="button-secondary" type="button" disabled={busy || dirty.current || hasUnsavedCandidateEdit} onClick={() => void resolveConstellationItems({[item.id]: "keep_current"})}>保留当前内容 {item.id}</button>
                  {ruleIssues.length === 0 && <button className="button-primary" type="button" disabled={busy || dirty.current || hasUnsavedCandidateEdit} onClick={() => void resolveConstellationItems({[item.id]: "apply_ai"})}>使用 AI 版本 {item.id}</button>}
                  <button className="button-ghost" type="button" disabled={busy || dirty.current} onClick={() => void resolveConstellationItems({[item.id]: "reject"})}>拒绝 {item.id} 建议</button>
                </div>
              </>}
              {status === "AVAILABLE" && constellationProposalItems.length > 0 && <div className="combat-proposal-actions">
                {ruleIssues.length === 0 && <button className="button-primary" type="button" disabled={busy || dirty.current || hasUnsavedCandidateEdit || numericProposal.mapping_status === "UNMAPPED"} onClick={() => void resolveConstellationItems({[item.id]: "apply_ai"})}>使用 {item.id} 建议</button>}
                <button className="button-ghost" type="button" disabled={busy || dirty.current} onClick={() => void resolveConstellationItems({[item.id]: "reject"})}>拒绝 {item.id} 建议</button>
              </div>}
              {status === "APPLIED" && ruleIssues.length === 0 && <p className="combat-stage-guidance">此项已与当前草稿一致，不会重复接受。</p>}
              {status === "KEPT_CURRENT" && <p className="combat-stage-guidance">已保留当前内容；刷新后仍会保持此选择。</p>}
              {status === "REJECTED" && <p className="combat-stage-guidance">已拒绝此命座候选；原草稿内容未改变。</p>}
            </article>;
          })}
        </div>
        <div className="combat-proposal-actions">
          {isConstellationGroupProposal
            ? availableConstellationItems.length > 0 && <button className="button-primary" type="button" disabled={busy || dirty.current || numericProposal.mapping_status === "UNMAPPED"} onClick={() => {
              const resolutions = Object.fromEntries(availableConstellationItems.map((item) => [item.id, "apply_ai" as const]));
              void resolveConstellationItems(resolutions);
            }}>
              {numericProposal.compatibility_status === "STALE" || numericProposal.expected_revision !== record.revision
                ? `应用全部无冲突建议（${availableConstellationItems.length} 项）`
                : "接受并保存六命座"}
            </button>
            : <button className="button-primary" type="button" onClick={() => {
            if (numericProposal.target_constellation_id) {
              if (hasFixedConstellationRuleIssues) {
                setMessage("此命座未通过固定规则；提案仍已保存，请先修复 C3 或保留当前内容。未修改草稿。");
                return;
              }
              void resolveConstellationItems({[numericProposal.target_constellation_id]: "apply_ai"});
              return;
            }
            if (hasFixedConstellationRuleIssues) {
              setMessage("提案包含未通过固定规则的命座；可逐项使用合法建议，错误 C3 保持在提案中供查看和修复。");
              return;
            }
            if (numericProposal.compatibility_status === "STALE" || numericProposal.mapping_status === "UNMAPPED" || numericProposal.expected_revision !== record.revision || dirty.current) {
              setMessage("提案对应旧修订或当前有未保存修改；没有覆盖草稿。请保存并基于最新内容重新生成。");
              return;
            }
            const current = record.draft.numeric;
            let numeric: AuthoringNumeric;
            if (numericProposal.target_authoring_id && current) {
              const proposed = numericProposal.numeric.values[0];
              numeric = {...current, values: [...current.values.filter((item) => item.authoring_id !== proposed.authoring_id), proposed]};
            } else if (numericProposal.target_constellation_id) {
              const proposed = numericProposal.numeric.constellations[0];
              const base = current ?? {schema_version: numericProposal.numeric.schema_version, values: [], constellations: [], rotations: []};
              numeric = {...base, constellations: [...base.constellations.filter((item) => item.id !== proposed.id), proposed]};
            } else if (numericProposal.redesign_existing && numericProposal.proposal_scope === "constellations") {
              const base = current ?? {schema_version: numericProposal.numeric.schema_version, values: [], constellations: [], rotations: []};
              numeric = {...base, constellations: numericProposal.numeric.constellations};
            } else if (numericProposal.redesign_existing && numericProposal.proposal_scope === "numbers") {
              const base = current ?? {schema_version: numericProposal.numeric.schema_version, values: [], constellations: [], rotations: []};
              const proposedById = new Map(numericProposal.numeric.values.map((item) => [item.authoring_id, item]));
              numeric = {
                ...base,
                values: base.values.map((saved) => {
                  const proposed = proposedById.get(saved.authoring_id);
                  return proposed
                    ? {...saved, value: proposed.value, level_12: proposed.level_12, level_15: proposed.level_15, level_values: proposed.level_values}
                    : saved;
                }),
              };
            } else {
              numeric = mergeMissingAuthoringNumeric(current, numericProposal.numeric);
            }
            void acceptDraft({...record.draft, numeric}, numericProposal.expected_revision, undefined, {
              step: numericProposal.target_constellation_id || numericProposal.proposal_scope === "constellations" ? "constellations" : "numbers",
              ...(numericProposal.target_constellation_id ? {constellationId: numericProposal.target_constellation_id} : {}),
              ...(numericProposal.target_authoring_id ? {numericId: numericProposal.target_authoring_id} : {}),
            }).then((saved) => {
              if (!saved) return;
              setNumericProposal(null);
              if (numericProposal.redesign_existing && numericProposal.proposal_scope === "numbers") {
                setMessage("完整数值方案已保存；技能、C1–C6、机制和其他草稿字段保持不变。");
              } else if (numericProposal.redesign_existing && redesignedConstellationImpacts.length > 0) {
                const impactedReferences = redesignedConstellationImpacts.flatMap((impact) => impact.references.map((item) => item.label));
                setMessage(`新 C1–C6 已覆盖并保存。受命座效果变化影响的数值引用已保留，待复核：${impactedReferences.join("、") || "无已识别的数值参数"}。`);
              }
            });
            }} disabled={busy || dirty.current || numericProposal.compatibility_status === "STALE" || numericProposal.mapping_status === "UNMAPPED" || numericProposal.expected_revision !== record.revision}>
              接受并保存{numericProposal.proposal_scope === "numbers" ? "数值" : "修改"}
            </button>}
          <button className="button-secondary" type="button" disabled={busy || numericProposal.status === "APPLIED"} onClick={() => void rejectNumericProposal()}>{numericProposal.target_constellation_id ? "拒绝修改" : "拒绝提案"}</button>
          {numericProposal.target_constellation_id && <button className="button-ghost" type="button" disabled={busy} onClick={() => {
            setActiveConstellationId(numericProposal.target_constellation_id!);
            const input = document.querySelector<HTMLTextAreaElement>(`textarea[aria-label="${numericProposal.target_constellation_id}待审命座机制"]`);
            input?.focus();
            input?.scrollIntoView({block: "center"});
            setMessage("可直接调整当前建议并保存候选修改，再决定是否接受；原草稿尚未改变。");
          }}>继续调整</button>}
        </div>
      </section>}
      <div className="combat-authoring-footer"><span>{dirty.current ? "有未保存修改" : `修订 ${record.revision} · 已保存`}</span><button className="button-primary" type="button" disabled={busy || !dirty.current} onClick={() => void save()}>{busy ? "正在保存…" : "保存创作草稿"}</button></div>
    </>}
    {pendingSkillRequest && <div role="group" aria-label="保存后继续技能设计">
      <button className="button-primary" type="button" disabled={busy} onClick={() => {
        const pending = pendingSkillRequest;
        void save().then((saved) => {
          if (saved) return proposeSkill(pending.slot, pending.instruction, pending.issueId, false, pending.repairFieldPath, newAuthoringRequestId(), saved);
          return false;
        });
      }}>保存并继续 AI 设计</button>
      <button className="button-secondary" type="button" disabled={busy} onClick={() => setPendingSkillRequest(null)}>取消 AI 请求，保留编辑</button>
    </div>}
    {skillProposalErrors.length > 0 && <details><summary>查看技能提案错误字段</summary><ul>{skillProposalErrors.map((error, index) => <li key={index}>{error.field_path} · {error.rule_code}：{error.message}</li>)}</ul></details>}
  </section>;
}

function FormalCombatDesignView({kit}: {kit: CombatSkillKitV2}) {
  const design = kit.authoring_design;
  if (!design) return <p role="alert">正式读取结果中没有 VNext 战斗设计记录。</p>;
  const snapshot = design.authoring_snapshot;
  const savedSkills = asRecord(snapshot.skills) ?? {};
  const numeric = asRecord(snapshot.numeric);
  const values = Array.isArray(numeric?.values) ? numeric.values : [];
  const constellations = [...kit.constellations].sort((left, right) =>
    String(left.id).localeCompare(String(right.id), "en", {numeric: true}),
  );
  return <section className="combat-canon-formal-design" aria-label="正式战斗设计内容" data-testid="formal-combat-design">
    <header>
      <div><p className="section-label">正式战斗设计 · v{design.content_version}</p><h5>{kit.display_name} · 已写入 Canon</h5></div>
      <small>角色 ID：{kit.character_id}</small>
    </header>
    <p>来源草稿修订 {design.source_authoring_revision} · {new Date(design.finalized_at).toLocaleString()}</p>
    <p>{design.runtime_validation_status === "GAPS_UNVERIFIED" || design.mechanism_gap
      ? "机制 GAP 保持未验证；本次定稿没有把 GAP 标成 Runtime PASS。"
      : "Runtime 机制验证尚未运行。"}</p>
    <section aria-label="正式技能组">
      <h6>技能设计</h6>
      <div className="combat-canon-formal-skills">{SLOTS.map(({id, label}) => {
        const skill = asRecord(savedSkills[id]);
        const optionalR = id === "r" && design.r_status === "NO_SKILL";
        const actions = Array.isArray(skill?.actions) ? skill.actions.filter((item): item is string => typeof item === "string" && Boolean(item.trim())) : [];
        return <article key={id}>
          <span>{label}{optionalR ? " · 可选未配置" : ""}</span>
          <strong>{typeof skill?.name === "string" ? skill.name : optionalR ? "未配置" : kit.skills[id].name ?? "待补充"}</strong>
          {typeof skill?.description === "string" && <p>{skill.description}</p>}
          {typeof skill?.trigger === "string" && <small>触发：{skill.trigger}</small>}
          {actions.length > 0 && <ul>{actions.map((action, index) => <li key={`${id}-${index}`}>{action}</li>)}</ul>}
          {design.skill_ids[id] && <small>稳定 ID：{design.skill_ids[id]}</small>}
        </article>;
      })}</div>
    </section>
    <section aria-label="正式六命座">
      <h6>C1–C6</h6>
      <div className="combat-canon-formal-constellations">{constellations.map((item) => <article key={String(item.id)}>
        <strong>{String(item.id)} · {String(item.name ?? "")}</strong>
        <p>{String(item.effect ?? "")}</p>
      </article>)}</div>
    </section>
    <section aria-label="正式数值与成长">
      <h6>数值与等级成长</h6>
      {values.length === 0 && <p>当前设计没有保存数值参数。</p>}
      {values.map((value, index) => {
        const item = asRecord(value);
        if (!item) return null;
        const label = String(item.label ?? item.authoring_id ?? `数值 ${index + 1}`);
        const unit = String(item.unit ?? "");
        const levels = Array.isArray(item.level_values) ? item.level_values : [];
        return <details key={String(item.authoring_id ?? index)}>
          <summary>{label} · {formatNumericPoint(String(item.value ?? ""), unit)}</summary>
          {typeof item.authoring_id === "string" && <small>参数 ID：{item.authoring_id}</small>}
          {levels.length === 15
            ? <ol>{levels.map((level, levelIndex) => <li key={levelIndex}>等级 {levelIndex + 1}：{formatNumericPoint(String(level), unit)}</li>)}</ol>
            : <p>成长锚点：12 级 {String(item.level_12 ?? "固定")} · 15 级 {String(item.level_15 ?? "固定")}</p>}
        </details>;
      })}
    </section>
  </section>;
}

function AuthoringReviewPanel({
  record,
  pendingNumericDraft,
  brief,
  recentChange,
  busy,
  unsavedChanges,
  formalDesignOpen,
  onToggleFormalDesign,
  onNavigate,
  onSelectConstellation,
  onFinalize,
  onCompileRuntime,
  onOpenRuntimeDraft,
  onContinueEditing,
}: {
  record: AuthoringDraftRecord;
  pendingNumericDraft: AuthoringNumericProposal | null;
  brief: string;
  recentChange: RecentAuthoringChange | null | undefined;
  busy: boolean;
  unsavedChanges: boolean;
  formalDesignOpen: boolean;
  onToggleFormalDesign: () => void;
  onNavigate: (step: AuthoringProductStep) => void;
  onSelectConstellation: (id: string) => void;
  onFinalize: (acceptRuntimeGaps: boolean) => void;
  onCompileRuntime: () => void;
  onOpenRuntimeDraft?: (draftId: string) => void;
  onContinueEditing: () => void;
}) {
  const runtimeGapAcceptanceKey = `${record.draft_id}:${record.revision}:${record.runtime_gap_digest ?? ""}`;
  const [acceptedRuntimeGapKey, setAcceptedRuntimeGapKey] = useState<string | null>(null);
  const acceptRuntimeGaps = acceptedRuntimeGapKey === runtimeGapAcceptanceKey;
  const setAcceptRuntimeGaps = (accepted: boolean) => {
    setAcceptedRuntimeGapKey(accepted ? runtimeGapAcceptanceKey : null);
  };
  const complete = record.validation.status === "PASSED"
    && !authoringNeedsConstellations(record)
    && !authoringNeedsNumericValues(record);
  const constellations = authoringConstellations(record.draft);
  const numericGroups = groupAuthoringNumbers(record.draft.numeric?.values ?? []);
  const finalized = record.creative_finalized === true;
  const formalDesign = record.current_formal_combat_design;
  const coreConcept = record.draft.core_concept;
  const savedNumericCount = record.draft.numeric?.values.length ?? 0;
  const numericIssueCount = record.validation.issues.filter((issue) => issue.field_path.startsWith("numeric.") || issue.field_path.startsWith("states.")).length;
  const pendingNumericIds = new Set(pendingNumericDraft?.numeric_draft_saved_value_ids ?? []);
  const pendingNumericValues = pendingNumericDraft?.numeric.values.filter((entry) => pendingNumericIds.has(entry.authoring_id)) ?? [];
  const pendingNumericIssueCount = pendingNumericDraft?.validation_issues?.length ?? 0;
  const recentAfter = recentChange?.after as {values?: Array<{authoring_id?: string}>; constellations?: Array<{id?: string}>} | undefined;
  const recentNumericId = recentChange?.target_authoring_id ?? recentAfter?.values?.find((item) => item.authoring_id)?.authoring_id;
  const recentConstellationId = recentChange?.target_constellation_id ?? recentAfter?.constellations?.find((item) => item.id)?.id;
  return <section className="combat-authoring-review" aria-label="完整角色设计审核">
    <header className="combat-authoring-section-heading">
      <div><p className="section-label">完整作品</p><h4>{record.draft.character_name || "未命名角色"} · 设计审核</h4></div>
      <span className="combat-status-pill" data-status={finalized ? record.runtime_status === "VERIFIED" ? "complete" : "review" : complete ? "review" : "incomplete"}>
        {finalized ? record.runtime_status === "VERIFIED" ? "创作已定稿 · Runtime 已验证" : "创作已定稿" : complete ? "草稿已保存 · 可创作定稿" : "内容未完成"}
      </span>
    </header>
    {finalized && <section className="combat-canon-finalized-banner" aria-label="创作定稿与 Runtime 状态">
      <p role="status"><strong>创作设计已在 Studio 内定稿并保存在 Authoring Draft</strong></p>
      <p>设计 v{record.draft.finalization?.content_version ?? "—"} · 设计 ID {record.draft.finalization?.design_id ?? "—"} · 草稿修订 {record.revision}</p>
      <p>Runtime 状态：{runtimeStatusLabel(record.runtime_status)}。</p>
      <p aria-label="Canon 发布状态">{canonPublicationLabel(record.canon_publication_status)}</p>
      {record.runtime_gaps && record.runtime_gaps.length > 0 && <details>
        <summary>已接受的 Runtime 缺口（{record.runtime_gaps.length}）</summary>
        <ul>{record.runtime_gaps.map((gap) => <li key={`${gap.rule_code}:${gap.field_path}`}>{gap.message}</li>)}</ul>
      </details>}
      <div className="combat-review-actions">
        <button className="button-primary" type="button" disabled={busy || unsavedChanges} onClick={onCompileRuntime}>
          {record.runtime_candidate ? "重新编译 Runtime 候选" : "编译为 Runtime 候选"}
        </button>
        {record.runtime_candidate && <button className="button-secondary" type="button" disabled={!onOpenRuntimeDraft || busy || unsavedChanges} onClick={() => onOpenRuntimeDraft?.(record.runtime_candidate!.draft_id)}>
          打开 Runtime 验证 · 修订 {record.runtime_candidate.revision}
        </button>}
      </div>
      {record.runtime_candidate && <p role="status">Runtime 候选 {record.runtime_candidate.draft_id} · {runtimeStatusLabel(record.runtime_candidate.status)}。只有实际验证通过后才可写回 Canon。</p>}
      {formalDesign?.authoring_design && <details className="combat-legacy-canon-design">
        <summary>查看 Canon 中保留的历史创作记录</summary>
        <p>这是旧写回路径留下的兼容记录；当前创作定稿不会再覆盖或依赖它。</p>
        <button className="button-secondary" type="button" disabled={!formalDesign} onClick={onToggleFormalDesign}>
          {formalDesignOpen ? "收起历史记录" : "查看历史记录"}
        </button>
        {formalDesignOpen && formalDesign && <FormalCombatDesignView kit={formalDesign} />}
      </details>}
    </section>}
    {!finalized && <aside className="combat-canon-current-version" aria-label="当前正式版本状态">
      <p>当前保存的是创作草稿。创作定稿只更新这份 Authoring Draft；正式 Canon 的 SkillKit 保持不变，只有 Runtime 验证通过后的显式写回才会更新它。</p>
    </aside>}
    {!finalized && (savedNumericCount > 0 || pendingNumericDraft?.numeric_draft_saved) && <aside className="combat-saved-numeric-draft-status" aria-label="已保存数值草稿状态" data-testid="saved-numeric-draft-status">
      <strong>{pendingNumericDraft?.numeric_draft_saved
        ? `待完善数值草稿已保存 · ${pendingNumericValues.length}/${pendingNumericDraft.numeric.values.length} 项已选`
        : `已接受数值保存在草稿中 · ${savedNumericCount} 项`}</strong>
      <p>{pendingNumericDraft?.numeric_draft_saved
        ? `完整提案与验证诊断保存在当前作品关联的审核记录中；尚未写入 Authoring Draft 数值或 Canon。${pendingNumericIssueCount > 0 ? `仍有 ${pendingNumericIssueCount} 项待处理阻断。` : "当前提案通过验证，仍需用户明确接受。"}`
        : `这些数值保存在当前 Authoring Draft，尚未写入正式 Canon。${numericIssueCount > 0 ? `当前有 ${numericIssueCount} 项数值或机制问题；创作定稿仍被完整性检查阻止。` : complete ? "当前校验已通过，可以完成创作审核。" : "仍有其他完整性问题，创作定稿会继续执行严格校验。"}`}</p>
      {pendingNumericIssueCount > 0 && <details>
        <summary>查看待完善数值问题（{pendingNumericIssueCount} 项）</summary>
        <ul>{pendingNumericDraft?.validation_issues?.map((issue, index) => <li key={`${issue.field_path}:${index}`}>
          <strong>{issue.parameter_label}</strong> · {issue.message}
        </li>)}</ul>
      </details>}
      <button className="button-secondary" type="button" onClick={() => onNavigate("numbers")}>返回数值设计继续修改</button>
    </aside>}
    <nav className="combat-review-chapter-nav" aria-label="设计文档章节">
      <button type="button" onClick={() => onNavigate("role")}>角色定位</button>
      <button type="button" onClick={() => onNavigate("skills")}>技能设计</button>
      <button type="button" onClick={() => onNavigate("constellations")}>C1–C6</button>
      <button type="button" onClick={() => onNavigate("numbers")}>关键数值</button>
    </nav>
    <section className="combat-review-section" aria-label="角色定位与需求">
      <h5>角色定位与需求</h5>
      <p>{brief || "未提供单独的设计需求说明。"}</p>
      <p>定位：{identityDisplay("element", record.draft.combat_identity.element)} · {identityDisplay("combat_profession", record.draft.combat_identity.combat_profession)} · {identityDisplay("team_role", record.draft.combat_identity.team_role)}</p>
    </section>
    <section className="combat-review-concept" aria-label="角色核心玩法">
      <h5>核心玩法</h5>
      <AuthoringConceptSummary concept={coreConcept} missingRuleText="核心玩法构思尚未恢复" />
    </section>
    <section className="combat-review-section" aria-label="技能作品">
      <h5>技能设计</h5>
      <div className="combat-review-skill-list">{SLOTS.map(({id, label}) => {
        const skill = record.draft.skills[id];
        const optionalR = id === "r" && record.draft.r_status === "NO_SKILL";
        return <article key={id} data-status={skill ? "complete" : "incomplete"}>
          <span>{label}{optionalR ? " · 可选未配置" : ""}</span>
          <strong>{skill?.name || (optionalR ? "未配置" : "待补全")}</strong>
          {skill?.description && <p>{skill.description}</p>}
          {skill?.trigger && <small>触发：{skill.trigger}</small>}
          {skill?.actions.length ? skill.actions.filter(Boolean).map((action, index) => <AuthoringActionSummary key={`${id}-${index}`} action={action} index={index} />) : <p>技能效果尚未填写。</p>}
        </article>;
      })}</div>
    </section>
    <RecentAuthoringChangeNotice change={recentChange} />
    <section className="combat-review-section" aria-label="六命座作品">
      <h5>六命座</h5>
      <div className="combat-review-constellations">{Array.from({length: 6}, (_, index) => {
        const id = `C${index + 1}`;
        const item = constellations.find((entry) => entry.id === id);
        return <article key={id} data-status={item?.name && item.effect ? "complete" : "incomplete"}>
          <button className="combat-review-link" type="button" onClick={() => onSelectConstellation(id)}><strong>{id} · {item?.name || "待补充"}</strong><span>编辑此命座</span></button>
          <p>{item?.effect || "命座效果尚未填写。"}</p>
        </article>;
      })}</div>
    </section>
    <section className="combat-review-section" aria-label="关键数值与成长">
      <h5>关键数值与成长</h5>
      {numericGroups.length > 0
        ? <div className="combat-review-numeric-list">{numericGroups.map((group) => <details key={group.id}>
          <summary>{group.label} · {group.values.length} 项</summary>
          <div>{group.values.map((entry) => <article key={entry.authoring_id}>
            <strong>{entry.label}</strong><span>{formatNumericPoint(entry.value, entry.unit)}</span>
            <NumericUnitDetail unit={entry.unit} />
            {entry.level_values.length === 15 && <details><summary>查看等级 1–15 成长</summary><ol>{entry.level_values.map((value, level) => <li key={level}>等级 {level + 1}：{formatNumericPoint(value, entry.unit)}</li>)}</ol></details>}
            {entry.level_values.length !== 15 && (entry.level_12 !== null || entry.level_15 !== null) && <small>成长锚点：12 级 {entry.level_12 ?? "待补充"} · 15 级 {entry.level_15 ?? "待补充"}</small>}
          </article>)}</div>
        </details>)}</div>
        : pendingNumericValues.length > 0
          ? <p>Authoring Draft 中尚无已接受数值；另有 {pendingNumericValues.length} 项待完善方案，详情见下方折叠列表。</p>
          : record.draft.stage_c_proposal
          ? <p>数值：{Object.entries(asRecord(record.draft.stage_c_proposal.values) ?? {}).map(([key, value]) => `${numericLabel(key, 0)} ${String(value)}`).join("；")}</p>
          : <p>尚未保存数值参数。</p>}
      {pendingNumericValues.length > 0 && <details className="combat-review-pending-numeric" data-testid="pending-numeric-values">
        <summary>查看待完善数值方案 · {pendingNumericValues.length} 项 · 未接受</summary>
        <div className="combat-review-numeric-list">{pendingNumericValues.map((entry) => <article key={entry.authoring_id}>
          <strong>{entry.label}</strong><span>{formatNumericPoint(entry.value, entry.unit)}</span>
          <NumericUnitDetail unit={entry.unit} />
          {entry.level_values.length === 15
            ? <details><summary>查看等级 1–15 成长</summary><ol>{entry.level_values.map((value, level) => <li key={level}>等级 {level + 1}：{formatNumericPoint(value, entry.unit)}</li>)}</ol></details>
            : <small>成长锚点：12 级 {entry.level_12 ?? "未配置"} · 15 级 {entry.level_15 ?? "未配置"}</small>}
        </article>)}</div>
      </details>}
    </section>
    {recentChange?.stage === "authoring_numeric" && <RecentNumericChangeNotice
      change={recentChange}
      authoringId={recentNumericId}
      constellationId={recentConstellationId}
    />}
    <section className="combat-review-mechanism" aria-label="机制验证状态">
      <h5>机制与验证边界</h5>
      <p>创作定稿只确认人类审核的设计内容。Runtime 需要单独编译、运行场景验证并保存可追溯证据。</p>
      {record.runtime_gaps && record.runtime_gaps.length > 0 && <ul>{record.runtime_gaps.map((gap) => <li key={`${gap.rule_code}:${gap.field_path}`}>{gap.message}</li>)}</ul>}
      {record.draft.mechanism_notes.length > 0 && <ul>{record.draft.mechanism_notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
    </section>
    {!complete && <section className="combat-review-open-issues" aria-label="尚未完成内容">
      <h5>尚未完成</h5>
      <ul>{record.validation.issues.map((issue, index) => <li key={`${issue.field_path}:${index}`}>{issue.message}</li>)}</ul>
    </section>}
    {record.formal_design_read_error && <p role="alert">正式战斗设计读取失败：{record.formal_design_read_error}</p>}
    {unsavedChanges && <p role="alert">当前有未保存修改。先保存草稿，再继续审核或确认定稿。</p>}
    {!finalized && record.runtime_gaps && record.runtime_gaps.length > 0 && <label className="combat-runtime-gap-acknowledgement">
      <input type="checkbox" checked={acceptRuntimeGaps} disabled={busy || unsavedChanges} onChange={(event) => setAcceptRuntimeGaps(event.target.checked)} />
      我接受以上 Runtime 缺口作为后续实现待办；这不代表这些机制已编译或验证通过
    </label>}
    <div className="combat-review-actions">
      <button className="button-secondary" type="button" disabled={busy} onClick={onContinueEditing}>继续修改设计</button>
      {!finalized && <button className="button-primary" type="button" disabled={!complete || busy || unsavedChanges || Boolean(record.runtime_gaps?.length && !acceptRuntimeGaps)} onClick={() => onFinalize(acceptRuntimeGaps)}>{busy ? "正在保存创作定稿…" : "确认创作定稿"}</button>}
      {finalized && <strong>创作定稿已保存；Runtime 状态单独跟踪</strong>}
      <a href="/studio">返回角色工作区</a>
    </div>
  </section>;
}

const EMPTY_SKILL = {
  status: "UNRESOLVED" as const,
  name: null,
  description: "",
  input_type: null,
  conditions: [],
  target: null,
  effects: [],
  resource_rules: [],
  state_transitions: [],
  cooldown_seconds: null,
  charges: null,
  base_level: 1,
  modes: {},
  level_scaling: {},
  source_details: {},
};

function blankKit(characterId: string, name: string, fingerprint: string, sourceWorld = "new_character"): CombatSkillKitV2 {
  return {
    schema_version: "combat-skillkit/2.0",
    character_id: characterId,
    display_name: name,
    design_version: "2.0.0",
    source_world: sourceWorld,
    source_fingerprint: fingerprint,
    combat_identity: {element: "unresolved", combat_profession: "unresolved", team_role: "unresolved"},
    skills: {
      basic_attack: structuredClone(EMPTY_SKILL),
      passive: structuredClone(EMPTY_SKILL),
      e: structuredClone(EMPTY_SKILL),
      q: structuredClone(EMPTY_SKILL),
      support: structuredClone(EMPTY_SKILL),
      r: {...structuredClone(EMPTY_SKILL), status: "NO_SKILL", name: null},
    },
    resources: [], states: [], triggers: [], timelines: [], level_scaling: {},
    constellations: [], team_synergy: {},
    validation_metadata: {review_state: "REVIEW_REQUIRED", findings: []},
  };
}

function safeMessage(error: unknown, fallback: string): string {
  return error instanceof ApiClientError ? error.message : fallback;
}

function safeSavedDraftLoadMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiClientError && error.statusCode === 404) {
    return "所选 SkillKit 草稿不存在或当前服务无法读取（HTTP 404）。请从已保存草稿列表选择其他草稿；系统没有创建空草稿。";
  }
  if (error instanceof ApiClientError && error.statusCode >= 500) {
    return `读取 SkillKit 草稿时后端发生错误（HTTP ${error.statusCode}）。草稿选择已保留，可重试；系统没有创建空草稿。`;
  }
  if (error instanceof Error && error.message === "所选草稿与当前角色不匹配；已阻止读取其他角色的草稿。") {
    return error.message;
  }
  return safeMessage(error, fallback);
}

function safeAuthoringDraftLoadMessage(error: unknown): string {
  if (error instanceof DraftReadHttpError && error.statusCode === 404) {
    return "该创作草稿不存在或当前服务无法读取（HTTP 404）。请从已保存草稿列表选择其他草稿；系统没有创建空草稿。";
  }
  if (error instanceof DraftReadHttpError && error.statusCode >= 500) {
    return `创作草稿读取时后端发生错误（HTTP ${error.statusCode}）。草稿选择已保留，可重试；系统没有创建空草稿。`;
  }
  if (error instanceof DraftReadHttpError) {
    return `创作草稿读取失败（HTTP ${error.statusCode}）。请检查草稿 ID 与角色关联后重试。`;
  }
  if (error instanceof TypeError) return "创作草稿读取失败（网络连接错误）。";
  if (error instanceof SyntaxError) return "创作草稿响应格式无效；旧角色资料未加载为草稿。";
  if (error instanceof Error && error.message === "草稿读取接口返回的角色或草稿 ID 不匹配。") {
    return error.message;
  }
  if (error instanceof Error && error.message === "所选草稿与当前角色不匹配；已阻止读取其他角色的草稿。") {
    return error.message;
  }
  return "无法按草稿 ID 打开已保存创作草稿；旧角色资料未作为草稿显示。";
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function asSafeText(value: unknown): string | null {
  return typeof value === "string" && value.length <= 256 ? value : null;
}

function asSafeNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function skillStatusLabel(slotId: CombatSkillSlotV2, skill: CombatSkillKitV2["skills"][CombatSkillSlotV2]): string {
  if (slotId === "r" && skill.status === "NO_SKILL") return "未配置 · 可选";
  if (skill.status === "DEFINED") return "已生成";
  return "待补全";
}

function AuthoringNameProposalCard({
  proposal,
  targetId,
  currentRevision,
  selectedIndex,
  busy,
  applyLabel = "应用并保存此名称",
  onSelect,
  onApply,
  onRegenerate,
  beforeName,
  onReject,
  preference,
  onPreferenceChange,
  onEditCandidate,
  feedback,
}: {
  proposal: AuthoringNameProposal;
  targetId: string;
  currentRevision: number;
  selectedIndex: number;
  busy: boolean;
  applyLabel?: string;
  onSelect: (index: number) => void;
  onApply: () => void;
  onRegenerate?: () => void;
  beforeName?: string;
  onReject?: () => void;
  preference?: string;
  onPreferenceChange?: (value: string) => void;
  onEditCandidate?: (index: number, name: string) => Promise<boolean>;
  feedback?: ReviewFeedback | null;
}) {
  const item = proposal.proposal.items.find((entry) => entry.target_id === targetId);
  const [expandedCandidateName, setExpandedCandidateName] = useState<string | null>(null);
  const [adjusting, setAdjusting] = useState(false);
  const [manualNames, setManualNames] = useState<Record<string, string>>({});
  if (!item) return null;
  const appliedName = proposal.applied_names[targetId];
  const sourceAttemptId = proposal.constellation_source_attempt_ids?.[targetId]
    ?? proposal.source_constellation_proposal_attempt_id;
  const availableIndices = item.candidates.flatMap((candidate, index) => nameCandidateAvailable(proposal, candidate) ? [index] : []);
  const selectedAvailableIndex = availableIndices.includes(selectedIndex) ? selectedIndex : availableIndices[0];
  const invalidatedCandidates = item.candidates.filter((candidate) => !nameCandidateAvailable(proposal, candidate));
  const stale = proposal.compatibility_status !== "CURRENT" || currentRevision !== proposal.latest_applied_revision;
  const label = SLOTS.find((slot) => slot.id === targetId)?.label ?? targetId;
  const manualKey = `${proposal.attempt_id}:${targetId}:${selectedAvailableIndex}`;
  const manualName = manualNames[manualKey] ?? null;
  const hasManualEdits = Object.keys(manualNames).some((key) => key.startsWith(`${proposal.attempt_id}:${targetId}:`));
  const isConstellation = proposal.target_type === "constellation";
  const sourceLabels = proposal.context_source_labels?.length
    ? proposal.context_source_labels.join("、")
    : "角色档案";
  return <section data-ai-review-key={`name:${proposal.attempt_id}:${targetId}`} className="combat-authoring-name-proposal" data-testid={`authoring-name-proposal-${targetId}`}>
    <header><div><p className="section-label">{proposal.target_type.endsWith("_group") ? "整组协调候选" : "独立命名候选"}</p><h5 tabIndex={-1} data-ai-review-heading>{label} · 名称建议</h5></div>
      {appliedName && <span className="combat-status-pill" data-status="complete">{sourceAttemptId ? "已更新待审提案" : "已写入草稿"}：{appliedName}</span>}
    </header>
    <p className="combat-stage-guidance">{proposal.character_context_used
      ? `本次候选参考了${sourceLabels}与当前作品；技能效果用于约束含义，不要求名称逐字解释机制。${proposal.private_profile_document_used ? "本机指南仅作创作参考，不代表正式 Canon。" : ""}`
      : `角色人设资料有限；候选依据现有战斗定位和机制生成。${proposal.missing_context_domains?.length ? `缺少：${proposal.missing_context_domains.join("、")}。` : ""}`}</p>
    {proposal.creative_context_limited && <p className="combat-stage-guidance">本次创作上下文有部分资料缺失或因长度预算省略；不会影响已保存设计。</p>}
    {proposal.eligibility_policy_version && <p className="combat-stage-guidance">已按当前规则重新校验候选可用性；只有合格项可以选择。历史正式技能名称保持原样。</p>}
    {proposal.name_policy_version === "skill-name-no-segments/1" && <p className="combat-stage-guidance">已请求模型 {proposal.provider_calls_started ?? 1} / {proposal.max_provider_calls ?? 2} 次。</p>}
    {proposal.hard_errors?.length ? <div role="alert" className="error-text">
      <strong>HARD_ERROR：已拒绝 {proposal.hard_errors.length} 项违规候选，不可选择或应用。</strong>
      <details><summary>查看硬错误原因</summary><ul>{proposal.hard_errors.map((error, index) => <li key={index}>{error.field_path}：{error.message}</li>)}</ul></details>
    </div> : null}
    {availableIndices.length > 0 && proposal.validation_warnings?.length ? <div className="combat-stage-guidance" role="status">
      <p>候选检查提示，供审阅参考，不代表审美评分：</p>
      <ul>{proposal.validation_warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
    </div> : null}
    {stale && !appliedName && <p role="alert">候选绑定修订 {proposal.expected_revision}，当前可应用修订为 {proposal.latest_applied_revision}；草稿已变化，应用已停用。</p>}
    {!appliedName && <>
      <ConstellationDiff label={`${targetId}${isConstellation ? "命座" : "技能"}名称修改对比`}
        before={{name: beforeName ?? proposal.original_names?.[targetId] ?? proposal.constellation_original_names?.[targetId] ?? "历史名称未留存", effect: ""}}
        after={{name: item.candidates[selectedAvailableIndex]?.name ?? "没有可用建议", effect: ""}} nameOnly />
      {invalidatedCandidates.length > 0 && <details aria-label="已失效名称审计">
        <summary>已失效候选（{invalidatedCandidates.length}）· 仅供审计，不可应用</summary>
        <ul>{invalidatedCandidates.map((candidate, index) => <li key={index}>已失效：{candidate.name} — {candidate.invalidation_reason ?? "尚未通过当前规则校验，不可应用。"}</li>)}</ul>
      </details>}
      {availableIndices.length === 0 && <p role="status">当前候选全部已失效，没有可应用名称。历史记录已保留。</p>}
      {availableIndices.length > 0 && <div className="combat-name-candidate-list" role="group" aria-label={`${label}名称候选`}>
        {item.candidates.map((candidate, index) => {
          if (!nameCandidateAvailable(proposal, candidate)) return null;
          const expanded = expandedCandidateName === candidate.name;
          const explanationId = `authoring-name-explanation-${proposal.attempt_id}-${targetId}-${index}`;
          return <div className="combat-name-candidate-option" key={`${targetId}:${candidate.name}`}>
            <label className="combat-name-candidate">
              <input type="radio" name={`authoring-name-${proposal.attempt_id}-${targetId}`} checked={selectedAvailableIndex === index} onChange={() => onSelect(index)} />
              <span className="combat-name-candidate-copy"><strong>{candidate.name}</strong><small>{candidate.style}</small></span>
            </label>
            <button
              className="combat-name-candidate-explanation-toggle"
              type="button"
              aria-expanded={expanded}
              aria-controls={explanationId}
              onClick={() => setExpandedCandidateName(expanded ? null : candidate.name)}
            >
              {expanded ? "收起命名思路" : "查看命名思路"}
            </button>
            <div className="combat-name-candidate-explanation" id={explanationId} hidden={!expanded}>
              <p><strong>人物气质</strong><span>{candidate.theme_association}</span></p>
              <p><strong>语言与意象</strong><span>{candidate.rationale}</span></p>
              {candidate.quality_diagnostics?.filter((issue) => issue.severity === "DESIGN_WARNING").map((issue) => <p key={issue.rule_code}>DESIGN_WARNING：{issue.message}</p>)}
            </div>
          </div>;
        })}
      </div>}
      {onEditCandidate && availableIndices.length > 0 && <label>调整所选候选名称<input aria-label={`${targetId}候选名称手动调整`} value={manualName ?? item.candidates[selectedAvailableIndex]?.name ?? ""} onChange={(event) => setManualNames((current) => ({...current, [manualKey]: event.target.value}))} />
        <button className="button-secondary" type="button" disabled={busy || stale || manualName === null} onClick={() => void onEditCandidate(selectedAvailableIndex, manualName ?? "").then((saved) => {if (saved) setManualNames((current) => {const remaining = {...current}; delete remaining[manualKey]; return remaining;});})}>保存候选名称</button>
      </label>}
      {hasManualEdits && <p role="status">候选有未保存的手动调整，请先保存对应名称，再应用或继续生成。</p>}
      {availableIndices.length > 0 && <button className="button-primary" type="button" disabled={busy || stale || hasManualEdits} onClick={onApply}>{applyLabel}</button>}
      {onReject && <button className="button-secondary" type="button" disabled={busy} onClick={onReject}>拒绝修改</button>}
      <AIReviewFeedback feedback={feedback ?? null} source={`name-review:${proposal.attempt_id}:${targetId}`} />
      {onRegenerate && onPreferenceChange && <>
        <button className="button-ghost" type="button" disabled={busy} onClick={() => setAdjusting(!adjusting)}>继续调整</button>
        {adjusting && <label>调整要求<input aria-label={`${targetId}名称调整要求`} value={preference ?? ""} onChange={(event) => onPreferenceChange(event.target.value)} />
          <button type="button" className="button-secondary" disabled={busy || hasManualEdits} onClick={onRegenerate}>生成新的名称建议</button>
        </label>}
      </>}
      {proposal.eligibility_status === "INVALIDATED" && onRegenerate && <button className="button-primary" type="button" disabled={busy} onClick={onRegenerate}>重新生成名称</button>}
    </>}
  </section>;
}

function CharacterCreativeContextNotice({
  status,
  context,
}: {
  status: CharacterCreativeContextStatus;
  context: Record<string, unknown> | null;
}) {
  const document = status.private_profile_document;
  const weapon = context?.weapon_design && typeof context.weapon_design === "object"
    ? context.weapon_design as Record<string, unknown>
    : null;
  const combatContext = context?.combat_context && typeof context.combat_context === "object"
    ? context.combat_context as Record<string, unknown>
    : null;
  const combatNotes = typeof combatContext?.notes === "string" ? combatContext.notes : "";
  const guideSummary = document.available
    ? `${document.source_label}已关联，作为非 Canon 创作参考`
    : document.status === "ACCESS_DENIED"
      ? "本机人物指南当前无法读取；将继续使用角色档案"
      : document.status === "NO_MATCH" || document.status === "AMBIGUOUS_MATCH"
        ? "未能唯一关联本机人物指南；将继续使用角色档案"
        : "未关联本机人物指南；将继续使用角色档案";

  return <div className="combat-context-readiness" role="status" data-guide-status={document.status}>
    <strong>AI 人物设定上下文</strong>
    <span>当前角色：{status.display_name}</span>
    <span>{status.available_domains.length
      ? `结构化档案已提供：${status.available_domains.join("、")}`
      : document.available ? "已取得该角色专属指南章节" : "结构化档案中没有可用的人物设定字段"}</span>
    {weapon && typeof weapon.name === "string" && (
      <div className="combat-weapon-context" data-weapon-status={String(weapon.design_status ?? "UNREVIEWED")}>
        <strong>当前人物武器 · {weapon.name}</strong>
        {typeof weapon.category === "string" && <span>{weapon.category}</span>}
        {typeof weapon.form === "string" && <p>{weapon.form}</p>}
        {typeof weapon.combat_expression === "string" && <p><b>动作依据</b>{weapon.combat_expression}</p>}
      </div>
    )}
    {combatNotes.includes("冲突") && <p className="combat-stage-guidance" role="status">{combatNotes}本次技能生成会读取该差异，但不会自动改写已有技能。</p>}
    <span>{guideSummary}</span>
    {status.missing_domains.length > 0 && <small>结构化档案未提供：{status.missing_domains.join("、")}；若指南已关联，相关段落仍会作为非 Canon 参考参与创作。资料缺失不会阻断创作。</small>}
    {document.available && document.truncated && <small>指南章节按相关段落选择，省略 {document.omitted_unit_count} 段。</small>}
    <small>数值任务只读取机制与参数，不发送人设；本次补充偏好只影响当前提案，不会写回 Canon。</small>
  </div>;
}

function scopeLabel(scope: string): string {
  if (scope.startsWith("skills.")) {
    const slotId = scope.slice("skills.".length);
    return SLOTS.find((slot) => slot.id === slotId)?.label ?? "目标技能";
  }
  return ({
    all: "完整技能组",
    constellations: "六命座",
    level_scaling: "成长曲线",
    team_synergy: "队伍协同",
  } as Record<string, string>)[scope] ?? "设计内容";
}

function scopedKitValue(kit: CombatSkillKitV2, scope: string): unknown {
  if (scope.startsWith("skills.")) {
    const slotId = scope.slice("skills.".length) as CombatSkillSlotV2;
    return SLOTS.some((slot) => slot.id === slotId) ? kit.skills[slotId] : null;
  }
  switch (scope) {
    case "constellations": return kit.constellations;
    case "level_scaling": return kit.level_scaling;
    case "team_synergy": return kit.team_synergy;
    default: return null;
  }
}

function mergeScopedKit(current: CombatSkillKitV2, proposed: CombatSkillKitV2, scope: string): CombatSkillKitV2 {
  if (scope.startsWith("skills.")) {
    const slotId = scope.slice("skills.".length) as CombatSkillSlotV2;
    if (!SLOTS.some((slot) => slot.id === slotId)) return current;
    return {...current, skills: {...current.skills, [slotId]: structuredClone(proposed.skills[slotId])}};
  }
  switch (scope) {
    case "constellations": return {...current, constellations: structuredClone(proposed.constellations)};
    case "level_scaling": return {...current, level_scaling: structuredClone(proposed.level_scaling)};
    case "team_synergy": return {...current, team_synergy: structuredClone(proposed.team_synergy)};
    default: return current;
  }
}

function generationResult(run: CombatSkillKitGenerationRunV2): CombatSkillKitAiResult | null {
  if (run.status !== "SUCCEEDED" || !run.final_kit) return null;
  const audits = run.audits.filter((audit) => audit.provider_call_status !== "NOT_CALLED");
  const tokens = ["input_tokens", "output_tokens", "total_tokens"] as const;
  const usage = audits.length === 0
    ? null
    : Object.fromEntries(tokens.map((key) => {
      const values = audits.map((audit) => asSafeNumber(asRecord(audit.usage)?.[key]));
      return [key, values.every((value) => value !== null)
        ? values.reduce<number>((sum, value) => sum + (value ?? 0), 0)
        : null];
    })) as {input_tokens: number | null; output_tokens: number | null; total_tokens: number | null};
  return {
    schema_version: "combat-skillkit-ai-result/2.0",
    kit: run.final_kit,
    review_state: "REVIEW_REQUIRED",
    provider_audit: {
      provider: run.provider,
      model: run.model,
      invocation_id: null,
      response_contract: String(asRecord(audits[audits.length - 1])?.response_contract ?? "unknown"),
      usage,
    },
  };
}

function generationStageLabel(stage: string): string {
  if (stage === "core_concept") return "核心玩法构思";
  if (stage === "skill_mechanics") return "技能机制展开";
  if (stage === "numeric_constellations") return "数值与六命座";
  if (stage === "core_design") return "核心机制创作";
  if (stage === "numeric_detail") return "技能与命座细化";
  if (stage === "compile") return "数值编译";
  if (stage === "mechanism_validation") return "机制验证";
  if (stage === "human_review") return "待人工审核";
  return stage;
}

function generationStageStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    QUEUED: "排队中",
    RUNNING: "生成中",
    VALIDATING: "正在校验",
    DETERMINISTIC_REPAIR: "正在无损规范化",
    AI_REPAIRING: "发现错误，AI 正在自动纠错",
    REVALIDATING: "正在复核纠错结果",
    NOT_ATTEMPTED: "未执行",
    IN_PROGRESS: "执行中",
    SUCCEEDED: "已通过",
    FAILED: "未通过",
    CANCELLED: "已取消",
    NOT_STARTED: "未开始",
    NOT_RUN: "未运行",
    REVIEW_REQUIRED: "待人工审核",
    MECHANISM_VERIFIED: "机制验证通过",
    INTERRUPTED_UNKNOWN: "中断，调用状态未知",
  };
  return labels[status] ?? status;
}

function generationStatusLabel(status: CombatSkillKitGenerationRunV2["status"]): string {
  if (status === "QUEUED") return "排队中";
  if (status === "RUNNING") return "生成中";
  if (status === "FAILED") return "失败，可检查后恢复";
  if (status === "CANCELLED") return "已取消，已完成阶段保留";
  if (status === "INTERRUPTED_UNKNOWN") return "服务中断，模型调用状态待核实";
  return "已完成，待人工审核";
}

function generationRunStatusLabel(run: CombatSkillKitGenerationRunV2): string {
  if (run.status === "FAILED" && ["skill_mechanics", "numeric_constellations", "compile", "mechanism_validation"].includes(run.current_stage)) {
    return "部分成果可查看，后续阶段未完成";
  }
  if (run.status === "FAILED" && run.pipeline_version >= 4 && !run.resume_available) {
    return "失败，自动纠错额度已用完";
  }
  return generationStatusLabel(run.status);
}

function CombatAiFailureDetails({error}: {error: ApiClientError}) {
  const body = error.payload.error;
  const details = body.details;
  const invocations = body.audit?.model_invocations ?? [];
  const invocation = invocations.length > 0 ? invocations[invocations.length - 1] : null;
  const attempts = invocation?.attempts ?? [];
  const attempt = attempts.length > 0 ? attempts[attempts.length - 1] : null;
  const usage = asRecord(details.usage)
    ?? attempt?.usage
    ?? invocation?.usage
    ?? null;
  const provider = asSafeText(details.provider) ?? invocation?.provider ?? "未知";
  const model = asSafeText(details.model) ?? invocation?.model ?? "未知";
  const providerHttpStatus = asSafeNumber(details.provider_http_status)
    ?? attempt?.http_status
    ?? invocation?.provider_status_code
    ?? null;
  const responseContract = asSafeText(details.response_contract)
    ?? invocation?.response_contract
    ?? "未知";
  const requestId = asSafeText(details.provider_request_id)
    ?? attempt?.provider_request_id
    ?? invocation?.provider_request_id
    ?? null;
  const finishReason = asSafeText(details.finish_reason)
    ?? attempt?.finish_reason
    ?? invocation?.finish_reason
    ?? "未知";
  const responseMode = asSafeText(details.response_mode)
    ?? invocation?.response_contract
    ?? "未知";
  const requestElapsedMs = asSafeNumber(details.request_elapsed_ms)
    ?? invocation?.latency_ms
    ?? null;
  const providerCallStatusCode = asSafeText(details.provider_call_status);
  const providerCallStatus = providerCallStatusCode === "RESPONSE_RECEIVED"
    ? "已收到响应"
    : providerCallStatusCode === "FAILED"
      ? "调用失败"
      : "未知";
  const reasonCode = asSafeText(details.reason_code) ?? "未知";
  const attemptCount = asSafeNumber(details.attempt_count)
    ?? (attempts.length > 0 ? attempts.length : null);
  const retryCount = asSafeNumber(details.retry_count)
    ?? invocation?.retry_count
    ?? null;
  const diagnosticReference = asSafeText(details.diagnostic_reference);
  const inputTokens = asSafeNumber(usage?.input_tokens);
  const outputTokens = asSafeNumber(usage?.output_tokens);
  const totalTokens = asSafeNumber(usage?.total_tokens);
  const fieldErrors = Array.isArray(details.field_errors)
    ? details.field_errors.flatMap((item) => {
      const field = asRecord(item);
      const path = asSafeText(field?.field_path);
      const errorType = asSafeText(field?.error_type);
      const ruleCode = asSafeText(field?.rule_code);
      const message = asSafeText(field?.message);
      const expectedType = asSafeText(field?.expected_type);
      const actualType = asSafeText(field?.actual_type);
      const repairability = asSafeText(field?.repairability);
      const automaticRepair = asSafeText(field?.automatic_repair);
      const allowedValues = Array.isArray(field?.allowed_values)
        ? field.allowed_values.filter((value): value is string => typeof value === "string").slice(0, 16)
        : [];
      return path && errorType
        ? [{path, errorType, ruleCode, message, expectedType, actualType, repairability, automaticRepair, allowedValues}]
        : [];
    })
    : [];
  return (
    <details className="combat-ai-error-diagnostics" data-testid="combat-ai-error-diagnostics">
      <summary>查看安全诊断</summary>
      <dl>
        <dt>错误码 / 阶段</dt><dd>{body.code} · {body.stage ?? "未知"}</dd>
        <dt>HTTP 状态</dt><dd>Web HTTP {error.statusCode} · Provider HTTP {providerHttpStatus ?? "未知"}</dd>
        <dt>Provider / 模型</dt><dd>{provider} / {model}</dd>
        <dt>Provider 调用</dt><dd>{providerCallStatus} · {requestElapsedMs === null ? "耗时未知" : `${requestElapsedMs.toFixed(0)} ms`}</dd>
        <dt>响应契约 / 模式</dt><dd>{responseContract} / {responseMode}</dd>
        <dt>响应原因：</dt><dd>{reasonCode}</dd>
        <dt>输出结束标记</dt><dd>{finishReason}</dd>
        <dt>调用</dt><dd>{attemptCount === null ? "调用次数未知" : "调用 " + String(attemptCount) + " 次"}，{retryCount === null ? "重试次数未知" : "重试 " + String(retryCount) + " 次"}</dd>
        <dt>Token 用量</dt>
        <dd>输入 {inputTokens ?? "未知"} / 输出 {outputTokens ?? "未知"} / 合计 {totalTokens ?? "未知"} tokens</dd>
        {requestId && <><dt>Provider 请求 ID</dt><dd>{requestId}</dd></>}
        {diagnosticReference && <><dt>服务诊断编号</dt><dd>{diagnosticReference}</dd></>}
      </dl>
      {fieldErrors.length > 0 && <ul aria-label="结构字段错误">
        {fieldErrors.map((item, index) => <li key={`${item.path}:${index}`}>
          <strong>{item.path}</strong> · {item.message ?? "原任务未保存具体规则说明，无法判断是否能无损自动修复。"}
          {(item.expectedType || item.actualType) && <small>期望：{item.expectedType ?? "未记录"} · 实际：{item.actualType ?? "未记录"}</small>}
          <small>{item.ruleCode ?? item.errorType}{item.repairability ? ` · ${item.repairability}` : ""}{item.automaticRepair === "NOT_ATTEMPTED" ? " · 自动修复未执行" : ""}</small>
        </li>)}
      </ul>}
    </details>
  );
}

function GenerationRunPanel({
  run,
  historyOnly = false,
  busy,
  onReplay,
  onResume,
  onDeleteArtifact,
  onRefresh,
  onRepairApplied,
  providerReady,
  guidedCompletionRequest,
  guidedCancelSignal,
  onStartNumericGeneration,
  onWorkflowSnapshot,
  onCompletionProgress,
  onRunRefresh,
  currentDraftValidation,
}: {
  run: CombatSkillKitGenerationRunV2;
  historyOnly?: boolean;
  busy: boolean;
  onReplay: () => void;
  onResume: () => void;
  onDeleteArtifact: () => void;
  onRefresh: () => void;
  onRepairApplied: (run: CombatSkillKitGenerationRunV2) => void;
  providerReady: boolean;
  guidedCompletionRequest: GuidedCompletionRequest | null;
  guidedCancelSignal: number;
  onStartNumericGeneration: (redesignExisting: boolean) => void;
  onWorkflowSnapshot: (snapshot: AuthoringWorkflowSnapshot | null) => void;
  onCompletionProgress: (progress: GuidedCompletionProgress | null) => void;
  onRunRefresh: (run: CombatSkillKitGenerationRunV2) => void;
  currentDraftValidation: CurrentDraftValidation | null;
}) {
  const [repairOpen, setRepairOpen] = useState(false);
  const [numericRepairOpen, setNumericRepairOpen] = useState(false);
  const [diagnosisOpen, setDiagnosisOpen] = useState(false);
  const [diagnosticTarget, setDiagnosticTarget] = useState<RepairDiagnostic | null>(null);
  const [repairRequest, setRepairRequest] = useState<RepairRequest | null>(null);
  const [repairEvents, setRepairEvents] = useState<Record<string, {status: RepairCenterStatus; message: string}>>({});
  const [stageBDiagnosticState, setStageBDiagnosticState] = useState<{
    runId: string;
    status: "LOADING" | "READY" | "UNAVAILABLE";
    capabilityGaps: Array<Record<string, unknown>>;
    message: string;
  } | null>(null);
  const requestedStageBDiagnostic = useRef<string | null>(null);
  const technicalDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const historyDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const active = run.status === "QUEUED" || run.status === "RUNNING";
  const authoringWorkspace = run.workflow_mode === "product_workbench_vnext" || run.pipeline_version >= 4;
  const hasSavedDesignContent = Boolean(run.core_proposal || run.skill_proposal || run.numeric_proposal || run.final_kit);
  const authoringOpenByDefault = active
    || authoringWorkspace
    || (run.status === "FAILED" && hasSavedDesignContent);
  const [authoringView, setAuthoringView] = useState<{runId: string; open: boolean; touched: boolean} | null>(null);
  const authoringViewIsCurrent = authoringView?.runId === run.run_id;
  const authoringOpen = authoringViewIsCurrent && authoringView.touched
    ? authoringView.open
    : authoringOpenByDefault;
  const setAuthoringOpen = useCallback((open: boolean) => {
    setAuthoringView({runId: run.run_id, open, touched: true});
  }, [run.run_id]);
  const setAuthoringTouched = useCallback((touched: boolean) => {
    setAuthoringView((current) => {
      const base = current?.runId === run.run_id
        ? current
        : {runId: run.run_id, open: authoringOpenByDefault, touched: false};
      return {...base, touched};
    });
  }, [authoringOpenByDefault, run.run_id]);
  const handleRepairEvent = useCallback((event: RepairEvent) => {
    setRepairEvents((current) => ({...current, [event.issueId]: {status: event.status, message: event.message}}));
    if (event.status === "AWAITING_ACCEPTANCE") {
      setDiagnosisOpen(false);
    }
  }, []);
  const reportCurrentDiagnostic = useCallback((status: RepairCenterStatus, message: string) => {
    if (diagnosticTarget) handleRepairEvent({issueId: diagnosticTarget.id, status, message});
  }, [diagnosticTarget, handleRepairEvent]);
  const locateDiagnostic = useCallback((issue: RepairDiagnostic) => {
    setDiagnosticTarget(issue);
    if (issue.target.source === "stage_b") {
      setRepairOpen(true);
      setNumericRepairOpen(false);
      setAuthoringOpen(true);
    } else if (issue.target.source === "stage_c") {
      setNumericRepairOpen(true);
      setRepairOpen(false);
    } else if (issue.target.source === "authoring") {
      setAuthoringOpen(true);
      setAuthoringTouched(true);
    } else {
      if (technicalDetailsRef.current) technicalDetailsRef.current.open = true;
      if (historyDetailsRef.current) historyDetailsRef.current.open = true;
      technicalDetailsRef.current?.scrollIntoView({behavior: "smooth", block: "center"});
    }
  }, [setAuthoringOpen, setAuthoringTouched]);
  const openManualRepair = useCallback((issue: RepairDiagnostic) => {
    setDiagnosisOpen(false);
    locateDiagnostic(issue);
  }, [locateDiagnostic]);
  const requestAiRepair = useCallback((issue: RepairDiagnostic) => {
    if (!issue.target.slot) return;
    const slot = issue.target.slot;
    const instruction = [
      `请仅为${skillLabel(slot)}提供一份局部修复建议。`,
      `目标问题：${issue.title}。`,
      issue.explanation,
      "保留既有玩法意图，不修改其他技能、机制、数值或命座；不要声称机制已经验证。",
    ].join("\n");
    setAuthoringOpen(true);
    setAuthoringTouched(true);
    setRepairRequest({
      id: newAuthoringRequestId(),
      issueId: issue.id,
      slot,
      fieldPath: typeof issue.technicalDetails.field_path === "string" ? issue.technicalDetails.field_path : null,
      instruction,
    });
    handleRepairEvent({issueId: issue.id, status: "REQUESTED", message: "已发起用户授权的局部修复请求；尚未更改草稿。"});
  }, [handleRepairEvent, run.run_id, setAuthoringOpen, setAuthoringTouched]);

  useEffect(() => {
    if (!diagnosticTarget) return;
    if (diagnosticTarget.target.source === "task") {
      const details = technicalDetailsRef.current;
      if (details) {
        details.open = true;
        details.scrollIntoView({behavior: "smooth", block: "center"});
      }
      return;
    }

    let attempts = 0;
    let timer = 0;
    const findTarget = () => {
      const fieldPath = diagnosticTarget.technicalDetails.field_path;
      const candidate = typeof fieldPath === "string"
        ? Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-path]"))
          .find((element) => element.dataset.diagnosticPath === fieldPath)
        : undefined;
      const fallback = diagnosticTarget.target.slot
        ? Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-slot]"))
          .find((element) => element.dataset.diagnosticSlot === diagnosticTarget.target.slot
            && (diagnosticTarget.target.index === undefined || element.dataset.diagnosticIndex === String(diagnosticTarget.target.index)))
        : undefined;
      const element = candidate ?? fallback;
      if (element) {
        const details = element.closest("details");
        if (details) details.open = true;
        element.scrollIntoView({behavior: "smooth", block: "center"});
        element.classList.add("combat-diagnostic-highlight");
        window.setTimeout(() => element.classList.remove("combat-diagnostic-highlight"), 2200);
        return;
      }
      attempts += 1;
      if (attempts < 25) timer = window.setTimeout(findTarget, 100);
    };
    timer = window.setTimeout(findTarget, 0);
    return () => window.clearTimeout(timer);
  }, [diagnosticTarget, repairOpen, numericRepairOpen]);
  const modelStages = new Set(["core_concept", "skill_mechanics", "numeric_constellations"]);
  const stageFieldErrors = Array.isArray(run.error?.details.field_errors)
    ? run.error.details.field_errors.flatMap((item) => {
      const field = asRecord(item);
      const path = asSafeText(field?.field_path);
      const errorType = asSafeText(field?.error_type);
      const ruleCode = asSafeText(field?.rule_code);
      const message = asSafeText(field?.message);
      const expectedType = asSafeText(field?.expected_type);
      const actualType = asSafeText(field?.actual_type);
      const repairability = asSafeText(field?.repairability);
      const automaticRepair = asSafeText(field?.automatic_repair);
      const allowedValues = Array.isArray(field?.allowed_values)
        ? field.allowed_values.filter((value): value is string => typeof value === "string").slice(0, 16)
        : [];
      return path && errorType
        ? [{path, errorType, ruleCode, message, expectedType, actualType, repairability, automaticRepair, allowedValues}]
        : [];
    })
    : [];
  const repairFieldErrors = Array.isArray(run.error?.details.repair_field_errors)
    ? run.error.details.repair_field_errors.flatMap((item) => {
      const field = asRecord(item);
      const path = asSafeText(field?.field_path);
      const errorType = asSafeText(field?.error_type);
      const ruleCode = asSafeText(field?.rule_code);
      const message = asSafeText(field?.message);
      const expectedType = asSafeText(field?.expected_type);
      const actualType = asSafeText(field?.actual_type);
      return path && errorType ? [{path, errorType, ruleCode, message, expectedType, actualType}] : [];
    })
    : [];
  const artifactStatus = asSafeText(run.error?.details.diagnostic_artifact_status);
  const hasArtifact = typeof run.error?.details.diagnostic_artifact_id === "string"
    && artifactStatus === "AVAILABLE";
  const runHeadingStatus = run.status === "FAILED" && currentDraftValidation?.status === "PASSED"
    ? "历史任务失败；当前草稿校验通过"
    : generationRunStatusLabel(run);
  const stageBResponseContract = asSafeText(run.error?.details.response_contract);
  const stageBRepairSupported = stageBResponseContract === "combat_skillkit_skill_ir_v2"
    || (!stageBResponseContract && run.pipeline_version === 3);
  const unsupportedStageBDiagnosticMessage = stageBResponseContract === "combat_skillkit_authoring_ir_v1"
    ? "此失败响应使用创作草稿契约；请在可视化创作草稿中修复。机制 GAP 与执行状态仍需分别判断。"
    : "此失败响应契约没有匹配的离线 Stage B 修复工作区；系统不会推断机制 GAP 或要求填写内部字段。";
  const stageBDiagnostic = stageBDiagnosticState?.runId === run.run_id
    ? stageBDiagnosticState
    : diagnosisOpen && run.error && run.current_stage === "skill_mechanics" && hasArtifact
      ? stageBRepairSupported
        ? {runId: run.run_id, status: "LOADING" as const, capabilityGaps: [], message: "正在读取本机加密 Stage B 诊断；没有调用模型。"}
        : {runId: run.run_id, status: "UNAVAILABLE" as const, capabilityGaps: [], message: unsupportedStageBDiagnosticMessage}
      : null;
  useEffect(() => {
    if (!diagnosisOpen || !run.error || run.current_stage !== "skill_mechanics" || !hasArtifact) return;
    if (requestedStageBDiagnostic.current === run.run_id) return;
    requestedStageBDiagnostic.current = run.run_id;
    if (!stageBRepairSupported) return;
    void apiClient.getCombatSkillKitStageBRepairWorkspace(run.run_id).then((workspace) => {
      const capabilityGaps = workspace.validation.capability_gaps;
      setStageBDiagnosticState({
        runId: run.run_id,
        status: "READY",
        capabilityGaps,
        message: capabilityGaps.length > 0
          ? `读取到 ${capabilityGaps.length} 项机制能力 GAP。它们保持为未验证状态，不会被当作错误设计删除。`
          : "此 Stage B 工件没有报告机制能力 GAP；执行验证仍未运行。",
      });
    }).catch(() => {
      setStageBDiagnosticState({
        runId: run.run_id,
        status: "UNAVAILABLE",
        capabilityGaps: [],
        message: "暂时无法读取加密 Stage B 诊断；系统不会推断是否存在机制 GAP。",
      });
    });
  }, [diagnosisOpen, hasArtifact, run.current_stage, run.error, run.run_id, stageBRepairSupported, stageBResponseContract]);
  const authoringPanel = <details
    className="combat-authoring-container"
    open={authoringOpen}
    onToggle={(event) => setAuthoringOpen(event.currentTarget.open)}
  >
    <summary onClick={() => setAuthoringTouched(true)}>
      <span><strong>{authoringWorkspace ? "角色作品" : "创作草稿"}</strong><small>{authoringWorkspace ? "技能、六命座、数值和审核定稿共用这份已保存作品。" : currentDraftValidation?.status === "PASSED" ? "当前草稿已通过创作契约校验；历史生成记录仍保留。" : run.status === "FAILED" && hasSavedDesignContent ? "部分技能已保存，可继续编辑和补全。" : run.status === "SUCCEEDED" ? "查看可编辑技能、成长数值与六命座。" : "查看当前已生成的角色技能内容。"}</small></span>
      <span>{currentDraftValidation?.status === "PASSED" ? "当前草稿已校验" : run.status === "FAILED" && hasSavedDesignContent ? "部分内容已保留" : run.status === "SUCCEEDED" ? "生成完成" : generationRunStatusLabel(run)}</span>
    </summary>
    <AuthoringDraftPanel
      key={run.run_id}
      run={run}
      repairRequest={repairRequest}
      focusTarget={diagnosticTarget?.target.source === "authoring" ? diagnosticTarget.target : null}
      onRepairEvent={handleRepairEvent}
      onDraftStatus={reportCurrentDiagnostic}
      providerReady={providerReady}
      guidedCompletionRequest={guidedCompletionRequest}
      guidedCancelSignal={guidedCancelSignal}
      onStartNumericGeneration={onStartNumericGeneration}
      onWorkflowSnapshot={onWorkflowSnapshot}
      onCompletionProgress={onCompletionProgress}
      onRunRefresh={onRunRefresh}
    />
  </details>;
  return (
    <section className="field-card full combat-generation-run" aria-label={authoringWorkspace ? "角色设计工作台" : "AI 创作任务状态"} data-testid="combat-generation-run">
      <details className="combat-run-history" ref={historyDetailsRef} open={historyOnly || !authoringWorkspace}>
      <summary>{historyOnly ? "历史任务与技术诊断" : "高级信息 · 历史任务与技术诊断"}</summary>
      <div className="combat-generation-run-heading">
        <div>
          <p className="section-label">AI 创作任务 · {runHeadingStatus}</p>
          <strong>{authoringWorkspace
            ? active ? "正在生成战斗技能" : "技能设计任务记录"
            : generationStageLabel(run.current_stage)}</strong>
          {run.status === "FAILED" && run.resume_available && <small>系统已保存进度；使用页面上方的继续操作恢复，不会重跑已成功内容。</small>}
        </div>
        <div className="combat-proposal-actions">
          {active && <button className="button-secondary" disabled={busy} onClick={onRefresh}>查询任务状态</button>}
          {run.error && !historyOnly && <button className="button-secondary" type="button" onClick={() => setDiagnosisOpen(true)}>
            问题诊断与修复{stageFieldErrors.length > 0 ? ` · ${stageFieldErrors.length}` : ""}
          </button>}
        </div>
      </div>
      {run.status === "FAILED" && (run.core_proposal || run.skill_proposal || run.numeric_proposal || run.final_kit)
        && <p className="combat-run-retained-work">技能设计已保存，部分内容需要继续完善。你可以编辑现有草稿、继续补全，或展开任务详情查看诊断。</p>}
      {run.status === "FAILED" && !(run.core_proposal || run.skill_proposal || run.numeric_proposal || run.final_kit)
        && <p className="combat-run-retained-work">本次生成未产出可用技能内容；当前草稿仍可编辑，失败原因收在任务详情中。</p>}
      {run.status === "FAILED" && currentDraftValidation && <p className="combat-run-retained-work" data-testid="current-draft-validation-state">
        历史任务仍记录为失败；当前 Authoring Draft 修订 {currentDraftValidation.revision}
        {currentDraftValidation.status === "PASSED" ? " 已通过当前创作契约校验。" : ` 仍有 ${currentDraftValidation.issues.length} 项校验问题。`}
        {authoringWorkspace ? "历史任务失败保留在审计中，不代表当前作品失败。" : "Stage B 原失败记录保留在任务历史中。"}
      </p>}
      <ol className="combat-generation-stages">
        {(run.pipeline_version >= 2
          ? ["core_concept", "skill_mechanics", "numeric_constellations", "compile", "mechanism_validation", "human_review"]
          : ["core_design", "numeric_detail", "compile", "mechanism_validation", "human_review"]
        ).map((stage) => (
          <li key={stage} data-status={run.stage_status[stage] ?? "NOT_STARTED"}>
            <span>{generationStageLabel(stage)}</span>
            <strong>{run.status === "FAILED" && run.stage_status[stage] === "FAILED"
              ? currentDraftValidation?.status === "PASSED" && stage === "skill_mechanics"
                ? "历史失败 · 当前草稿已通过"
                : "历史失败"
              : generationStageStatusLabel(run.stage_status[stage] ?? "NOT_STARTED")}</strong>
          </li>
        ))}
      </ol>
      <details className="combat-run-technical" ref={technicalDetailsRef}>
      <summary>调用记录、失败诊断与技术详情</summary>
      <div className="combat-generation-advanced-actions">
        {run.status === "FAILED" && run.current_stage === "skill_mechanics" && run.resume_available && <button className="button-secondary" disabled={busy || !providerReady} onClick={onResume}>仅重试技能机制展开</button>}
        {run.status === "FAILED" && hasArtifact && <button className="button-secondary" disabled={busy} onClick={onReplay}>离线重放此阶段（不调用模型）</button>}
        {run.status === "FAILED" && run.pipeline_version >= 3 && run.current_stage === "skill_mechanics" && hasArtifact && stageBRepairSupported && <button className="button-secondary" disabled={busy} onClick={() => setRepairOpen((open) => !open)}>{repairOpen ? "关闭人工修复" : "检查并人工修复技能内容"}</button>}
        {run.status === "FAILED" && run.pipeline_version >= 3 && run.current_stage === "numeric_constellations" && hasArtifact && <button className="button-secondary" disabled={busy} onClick={() => setNumericRepairOpen((open) => !open)}>{numericRepairOpen ? "关闭数值修复" : "检查并人工补充数值与命座"}</button>}
        {hasArtifact && <button className="button-secondary" disabled={busy} onClick={onDeleteArtifact}>删除加密诊断副本</button>}
      </div>
      <div className="combat-generation-audits" aria-label="分阶段调用审计">
        {run.audits.length === 0
          ? <small>Provider 尚无可确认的调用记录。</small>
          : run.audits.map((audit, index) => {
            const usage = asRecord(audit.usage);
            const input = asSafeNumber(usage?.input_tokens);
            const output = asSafeNumber(usage?.output_tokens);
            const status = asSafeNumber(audit.provider_http_status);
            const requestId = asSafeText(audit.provider_request_id);
            return <small key={`${String(audit.stage)}:${index}`}>
              {audit.attempt_kind === "AI_REPAIR" ? `自动纠错 · ${generationStageLabel(String(audit.stage))}` : generationStageLabel(String(audit.stage))}：{String(audit.outcome ?? "UNKNOWN")} · HTTP {status ?? "未知"} · 输入 {input ?? "未知"} / 输出 {output ?? "未知"} tokens · finish {String(audit.finish_reason ?? "未知")}{requestId ? ` · ${requestId}` : ""}
            </small>;
          })}
      </div>
      {run.error && <details className="combat-generation-error"><summary>查看阶段诊断</summary>
        <strong>{run.error.code} · {generationStageLabel(run.error.stage)}</strong>
        <p>{run.error.message}</p>
        <small>原因：{run.error.reason_code} · 契约：{String(run.error.details.response_contract ?? "未知")}</small>
        {Boolean(run.error.details.automatic_repair_status) && <small>自动纠错：{generationStageStatusLabel(String(run.error.details.automatic_repair_status))}{run.error.details.automatic_repair_reason ? ` · ${String(run.error.details.automatic_repair_reason)}` : ""}</small>}
        {stageFieldErrors.length > 0
          ? <ul aria-label="阶段字段校验错误">
            {stageFieldErrors.map((item, index) => <li key={`${item.path}:${index}`}>
              <strong>{item.path}</strong> · {item.message ?? "原任务未保存具体规则说明，不能据此判断无损修复方式。"}
              {(item.expectedType || item.actualType) && <small>期望：{item.expectedType ?? "未记录"} · 实际：{item.actualType ?? "未记录"}</small>}
              {item.allowedValues.length > 0 && <small>允许值：{item.allowedValues.join("、")}</small>}
              <small>{item.ruleCode ?? item.errorType}{item.repairability ? ` · ${item.repairability}` : ""}{item.automaticRepair === "NOT_ATTEMPTED" ? " · 自动修复未执行" : ""}</small>
            </li>)}
          </ul>
          : Array.isArray(run.error.details.field_paths) && run.error.details.field_paths.length > 0
            && <small>字段：{run.error.details.field_paths.map(String).join("、")} · 本次任务未保存具体字段规则说明。</small>}
        {repairFieldErrors.length > 0 && <details>
          <summary>查看自动纠错结果字段问题</summary>
          <ul aria-label="自动纠错结果字段错误">
            {repairFieldErrors.map((item, index) => <li key={`${item.path}:${index}`}>
              <strong>{item.path}</strong> · {item.message ?? "修复结果未通过严格校验。"}
              {(item.expectedType || item.actualType) && <small>期望：{item.expectedType ?? "未记录"} · 实际：{item.actualType ?? "未记录"}</small>}
              <small>{item.ruleCode ?? item.errorType}</small>
            </li>)}
          </ul>
        </details>}
        {run.status === "FAILED" && run.resume_available && modelStages.has(run.current_stage)
          && <small>{run.pipeline_version >= 4
            ? "手动恢复只重新请求当前失败阶段，并可能产生新的 Provider 用量。技能阶段允许在一次自动纠错后明确重试一次；不会重跑已成功的核心构思，也不会再自动纠错。整次任务最多 6 次。"
            : "没有自动修改技能。恢复会重新请求当前失败阶段，最多一次，并可能产生新的 Provider 用量。"}</small>}
        {run.status === "FAILED" && artifactStatus === "AVAILABLE"
          && <small>失败阶段响应已在本机加密保存。普通离线重放有 14 天有效期；历史副本不会自动删除，可手动删除。</small>}
        {run.status === "FAILED" && artifactStatus === "NOT_SAVED"
          && <small>本次失败没有可用的离线响应副本；重新恢复失败阶段会产生一次新的 Provider 调用。</small>}
        {run.status === "FAILED" && ["EXPIRED", "DELETED", "MISSING", "UNAVAILABLE", "STORE_FAILED"].includes(artifactStatus ?? "")
          && <small>诊断副本状态：{artifactStatus}。离线重放不可用；重新恢复可能再次请求当前阶段。</small>}
        {asSafeText(run.error.details.offline_replay_status) === "FAILED"
          && <small>离线重放未能无损修复；本次没有新增模型调用。可检查字段规则，或在确认用量后重新请求当前阶段。</small>}
        {run.status === "FAILED" && run.resume_available && !modelStages.has(run.current_stage)
          && <small>没有自动修改技能。恢复只重新运行确定性编译或校验，不调用模型。</small>}
        {run.status === "INTERRUPTED_UNKNOWN" && run.error.details.provider_call_status === "UNKNOWN"
          && <small>中断时 Provider 调用结果未知；恢复可能产生一次新的有界调用，请先核对审计。</small>}
      </details>}
      {repairOpen && run.pipeline_version >= 3 && run.current_stage === "skill_mechanics" && <StageBRepairWorkspace
        run={run}
        coreProposal={run.core_proposal}
        onApplied={onRepairApplied}
        focusTarget={diagnosticTarget?.target.source === "stage_b" ? diagnosticTarget.target : null}
        onDiagnosticStatus={reportCurrentDiagnostic}
      />}
      {numericRepairOpen && run.pipeline_version >= 3 && run.current_stage === "numeric_constellations" && <StageCRepairWorkspace
        run={run}
        onApplied={onRepairApplied}
        focusTarget={diagnosticTarget?.target.source === "stage_c" ? diagnosticTarget.target : null}
        onDiagnosticStatus={reportCurrentDiagnostic}
      />}
      {run.status === "FAILED" && run.current_stage === "numeric_constellations" && run.stage_status.numeric_constellations === "NOT_STARTED"
        && <small>技能内容已完成。继续生成数值与命座会发起新的模型调用，并可能产生费用；页面上方会显示本次上限并要求授权。</small>}
      {active && <small>停止操作只阻止尚未开始的后续步骤；当前模型请求会先结束。每项失败阶段最多执行一次有界恢复。</small>}
      <div className="combat-generation-raw-proposals">
      {run.core_proposal && <details>
        <summary>查看已保存的核心玩法构思</summary>
        <pre className="combat-proposal-json">{JSON.stringify(run.core_proposal, null, 2)}</pre>
      </details>}
      {run.skill_proposal && <details>
        <summary>查看已保存的技能机制展开</summary>
        <pre className="combat-proposal-json">{JSON.stringify(run.skill_proposal, null, 2)}</pre>
      </details>}
      {run.numeric_proposal && run.status !== "SUCCEEDED" && <details>
        <summary>查看已保存的数值与命座结果</summary>
        <pre className="combat-proposal-json">{JSON.stringify(run.numeric_proposal, null, 2)}</pre>
      </details>}
      {run.final_kit && run.status !== "SUCCEEDED" && <details>
        <summary>查看未通过最终验证的 SkillKit 候选</summary>
        <pre className="combat-proposal-json">{JSON.stringify(run.final_kit, null, 2)}</pre>
      </details>}
      </div>
      </details>
      </details>
      {!historyOnly && authoringPanel}
      {!historyOnly && diagnosisOpen && <DiagnosisRepairCenter
        run={run}
        onClose={() => setDiagnosisOpen(false)}
        onLocate={locateDiagnostic}
        onManualRepair={openManualRepair}
        onAiRepair={requestAiRepair}
        repairEvents={repairEvents}
        capabilityGaps={stageBDiagnostic?.runId === run.run_id && stageBDiagnostic.status === "READY" ? stageBDiagnostic.capabilityGaps : []}
        gapReadMessage={stageBDiagnostic?.runId === run.run_id ? stageBDiagnostic.message : null}
        currentDraftValidation={currentDraftValidation}
      />}
    </section>
  );
}

function modeLabel(mode: string): string {
  if (mode === "tap") return "抢轴";
  if (mode === "hold") return "稳轴";
  return mode;
}

function getNestedText(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function editorKey(editorId: string, value: unknown): string {
  return `${editorId}:${JSON.stringify(value) ?? "undefined"}`;
}

function creativeBriefStorageKey(characterId: string): string {
  return `combat-designer-creative-brief:${characterId}`;
}

const SESSION_STORAGE_CHANGE_EVENT = "combat-designer:session-storage-change";
const CREATIVE_BRIEF_STORAGE_CHANGE_EVENT = "combat-designer:creative-brief-change";
const CREATIVE_BRIEF_STORAGE_ERROR = Symbol("creative-brief-storage-error");

function subscribeToSessionStorage(onChange: () => void): () => void {
  window.addEventListener(SESSION_STORAGE_CHANGE_EVENT, onChange);
  return () => window.removeEventListener(SESSION_STORAGE_CHANGE_EVENT, onChange);
}

function readSessionStorageItem(key: string | null): string | null {
  if (!key) return null;
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function useSessionStorageItem(key: string | null): string | null {
  const getSnapshot = useCallback(() => readSessionStorageItem(key), [key]);
  return useSyncExternalStore(subscribeToSessionStorage, getSnapshot, () => null);
}

function subscribeToCreativeBriefStorage(onChange: () => void): () => void {
  window.addEventListener("storage", onChange);
  window.addEventListener(CREATIVE_BRIEF_STORAGE_CHANGE_EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(CREATIVE_BRIEF_STORAGE_CHANGE_EVENT, onChange);
  };
}

function readCreativeBriefSnapshot(characterId: string): string | null | typeof CREATIVE_BRIEF_STORAGE_ERROR {
  if (!characterId) return null;
  try {
    return window.localStorage.getItem(creativeBriefStorageKey(characterId));
  } catch {
    return CREATIVE_BRIEF_STORAGE_ERROR;
  }
}

function useCreativeBriefStorage(characterId: string): string | null | typeof CREATIVE_BRIEF_STORAGE_ERROR {
  const getSnapshot = useCallback(() => readCreativeBriefSnapshot(characterId), [characterId]);
  return useSyncExternalStore(subscribeToCreativeBriefStorage, getSnapshot, () => null);
}

function replaceAuthoringDraftQuery(draftId: string | null): void {
  const url = new URL(window.location.href);
  if (draftId) url.searchParams.set("draft_id", draftId);
  else url.searchParams.delete("draft_id");
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

export function CombatDesigner() {
  const [roster, setRoster] = useState<CombatDesignerRosterResponse | null>(null);
  const [drafts, setDrafts] = useState<CombatSkillKitDraftRecord[]>([]);
  const [authoringDrafts, setAuthoringDrafts] = useState<CombatAuthoringDraftListItem[]>([]);
  const [authoringDraftListStatus, setAuthoringDraftListStatus] = useState<"loading" | "loaded" | "error">("loading");
  const [authoringDraftListError, setAuthoringDraftListError] = useState<string | null>(null);
  const [selectedAuthoringDraftId, setSelectedAuthoringDraftId] = useState("");
  const [draftLoadFailure, setDraftLoadFailure] = useState<DraftLoadFailure | null>(null);
  const [staleRememberedDraft, setStaleRememberedDraft] = useState<{
    characterId: string;
    selection: SavedDraftSelection;
  } | null>(null);
  const [directAuthoringDraft, setDirectAuthoringDraft] = useState<AuthoringDraftRecord | null>(null);
  const [selectedCharacterId, setSelectedCharacterId] = useState("");
  const [characterContext, setCharacterContext] = useState<Record<string, unknown>>({});
  const [creativeContextStatus, setCreativeContextStatus] = useState<CharacterCreativeContextStatus | null>(null);
  const [kit, setKit] = useState<CombatSkillKitV2 | null>(null);
  const [baselineKit, setBaselineKit] = useState<CombatSkillKitV2 | null>(null);
  const [draftRecord, setDraftRecord] = useState<CombatSkillKitDraftRecord | null>(null);
  const [activePanel, setActivePanel] = useState<Panel>("kit");
  const [activeSkill, setActiveSkill] = useState<CombatSkillSlotV2>("basic_attack");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [aiFailure, setAiFailure] = useState<ApiClientError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [evaluation, setEvaluation] = useState<CombatSkillKitEvaluation | null>(null);
  const [aiResult, setAiResult] = useState<CombatSkillKitAiResult | null>(null);
  const [pendingAiResult, setPendingAiResult] = useState<CombatSkillKitAiResult | null>(null);
  const [legacyReviewKey, setLegacyReviewKey] = useState("legacy:restored");
  const {
    rootRef: legacyReviewRootRef,
    start: startLegacyReview,
    complete: completeLegacyReview,
    fail: failLegacyReview,
    cancel: cancelLegacyReview,
    feedback: legacyReviewFeedback,
  } = useAIReviewNavigation(kit?.character_id ?? "no-combat-character");
  const [pendingAiScope, setPendingAiScope] = useState<string | null>(null);
  const [pendingAiBaseKit, setPendingAiBaseKit] = useState<CombatSkillKitV2 | null>(null);
  const [generationRun, setGenerationRun] = useState<CombatSkillKitGenerationRunV2 | null>(null);
  const [authoringWorkflow, setAuthoringWorkflow] = useState<AuthoringWorkflowSnapshot | null>(null);
  const [guidedCompletionRequest, setGuidedCompletionRequest] = useState<GuidedCompletionRequest | null>(null);
  const [guidedProgress, setGuidedProgress] = useState<GuidedCompletionProgress | null>(null);
  const [guidedCancelSignal, setGuidedCancelSignal] = useState(0);
  const [aiBriefOverride, setAiBriefOverride] = useState<{characterId: string; value: string} | null>(null);
  const [aiScope, setAiScope] = useState("all");
  const [continueScope, setContinueScope] = useState("");
  const [aiMode, setAiMode] = useState<AiCreationMode>("full");
  const [saveState, setSaveState] = useState<"idle" | "saving" | "failed" | "conflict">("idle");
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [pdfExportOpen, setPdfExportOpen] = useState(false);
  const [providerSettings, setProviderSettings] = useState<LLMProviderSettingsResponse | null>(null);
  const [providerSettingsError, setProviderSettingsError] = useState<string | null>(null);
  const [eventsJson, setEventsJson] = useState("[]");
  const [teamRulesJson, setTeamRulesJson] = useState("{\n  \"support_meter_cap\": 100,\n  \"support_meter_cost\": null,\n  \"skill_levels\": {},\n  \"constellations\": {},\n  \"reaction_rule_version\": null,\n  \"allowed_reaction_rule_ids\": []\n}");
  const [initialMeter, setInitialMeter] = useState("0");
  const [simulation, setSimulation] = useState<Record<string, unknown> | null>(null);
  const [writebackPreview, setWritebackPreview] = useState<Record<string, unknown> | null>(null);
  const [writebackConfirmed, setWritebackConfirmed] = useState(false);
  const [teamCharacterIds, setTeamCharacterIds] = useState<string[]>([]);
  const [invalidEditorIds, setInvalidEditorIds] = useState<Set<string>>(() => new Set());
  const kitRef = useRef<CombatSkillKitV2 | null>(null);
  const hasUnsavedWorkRef = useRef(false);
  const kitEditRevisionRef = useRef(0);
  const selectedCharacterIdRef = useRef("");
  const mountedRef = useRef(true);
  const generationPollsRef = useRef(new Set<string>());
  const authoringDraftLoadRef = useRef<string | null>(null);
  const draftLoadOperationRef = useRef(0);
  const draftAutoRestoreRef = useRef<string | null>(null);
  const applyingPendingAiResultRef = useRef(false);
  const guidedCompletionStartingRef = useRef(false);
  const guidedCompletionRequestSequence = useRef(0);
  const creativeBriefSavePromiseRef = useRef<Promise<boolean> | null>(null);

  const reportAuthoringWorkflow = useCallback((snapshot: AuthoringWorkflowSnapshot | null) => {
    setAuthoringWorkflow(snapshot);
  }, []);
  const reportGuidedProgress = useCallback((progress: GuidedCompletionProgress | null) => {
    setGuidedProgress(progress);
    if (progress) setBusy(progress.status === "RUNNING");
    if (!progress || progress.status !== "RUNNING") guidedCompletionStartingRef.current = false;
  }, []);
  useEffect(() => {
    if (guidedProgress?.status !== "RUNNING") guidedCompletionStartingRef.current = false;
  }, [guidedProgress?.status]);
  const refreshGenerationRun = useCallback((run: CombatSkillKitGenerationRunV2) => {
    setGenerationRun(run);
  }, []);

  const hasEdits = Boolean(kit && baselineKit && JSON.stringify(kit) !== JSON.stringify(baselineKit));
  const hasInvalidEditor = invalidEditorIds.size > 0;
  const providerReady = providerSettings?.configuration_status === "ready";
  const generationActive = Boolean(
    generationRun
    && generationRun.character_id === selectedCharacterId
    && (generationRun.status === "QUEUED" || generationRun.status === "RUNNING"),
  );
  const rosterItems = roster?.characters ?? [];
  const currentGenerationRun = generationRun?.character_id === selectedCharacterId ? generationRun : null;
  const productWorkflowRun = Boolean(currentGenerationRun
    && (currentGenerationRun.workflow_mode === "product_workbench_vnext" || currentGenerationRun.pipeline_version >= 4));

  const storedCreativeBrief = useCreativeBriefStorage(selectedCharacterId);
  const draftCreativeBrief = authoringWorkflow
    && currentGenerationRun
    && authoringWorkflow.runId === currentGenerationRun.run_id
    && authoringWorkflow.hasDraft
    ? authoringWorkflow.creativeBrief
    : "";
  const fallbackCreativeBrief = selectedCharacterId
    ? draftCreativeBrief || currentGenerationRun?.brief || ""
    : "";
  const aiBrief = aiBriefOverride?.characterId === selectedCharacterId
    ? aiBriefOverride.value
    : typeof storedCreativeBrief === "string"
      ? storedCreativeBrief
      : fallbackCreativeBrief;
  const setAiBrief = (value: string) => setAiBriefOverride({characterId: selectedCharacterId, value});
  const creativeBriefStorageUnavailable = storedCreativeBrief === CREATIVE_BRIEF_STORAGE_ERROR;
  const missingSkillSlots = kit
    ? SLOTS.filter(({id}) => {
      const status = kit.skills[id].status;
      return id === "r" ? status !== "DEFINED" && status !== "NO_SKILL" : status !== "DEFINED";
    })
    : [];
  const hasAnyDefinedKitSkill = Boolean(kit && SLOTS.some(({id}) => id !== "r" && kit.skills[id].status === "DEFINED"));
  const missingKitNumericTargets = kit
    ? [
      ...SLOTS.filter(({id}) => id !== "r" && kit.skills[id].status === "DEFINED")
        .filter(({id}) => {
          const curves = Object.values(kit.skills[id].level_scaling);
          return curves.length === 0 || curves.some((curve) => !Array.isArray(curve) || curve.length !== 15);
        })
        .map(({label}) => `${label}成长曲线`),
      ...Array.from({length: 6}, (_, index) => `C${index + 1}`)
        .filter((id) => !kit.constellations.some((item) => item.id === id))
        .map((id) => `${id}命座`),
    ]
    : [];
  const selectedContinueScope = missingSkillSlots.some(({id}) => `skills.${id}` === continueScope)
    ? continueScope
    : missingSkillSlots[0] ? `skills.${missingSkillSlots[0].id}` : "";
  const requestedAiScope = aiMode === "full" ? "all" : aiMode === "continue" ? selectedContinueScope : aiScope;
  const saveStateLabel = saveState === "saving"
    ? "正在保存"
    : saveState === "conflict"
      ? "修订冲突"
      : saveState === "failed"
        ? "保存失败"
        : hasEdits
          ? "有未保存修改"
          : draftRecord?.review_state === "VALIDATED"
            ? `审核记录已保存 · 修订 ${draftRecord.revision}`
          : authoringWorkflow && !authoringWorkflow.loading
            ? `创作草稿已保存 · 修订 ${authoringWorkflow.draftRevision ?? "未知"}`
          : draftRecord
            ? `已保存 · 修订 ${draftRecord.revision}`
            : authoringDraftListError && kit?.source_world === "local_canon"
              ? "草稿列表读取失败 · 当前仅显示正式 Canon"
            : kit
              ? "尚未保存"
              : "未载入草稿";
  const guidedAction = deriveGuidedAction({
    hasKit: Boolean(kit),
    isNewCharacterDraft: kit?.source_world === "new_character",
    busy,
    guidedOperationActive: guidedProgress?.status === "RUNNING",
    providerReady,
    aiBriefPresent: Boolean(aiBrief.trim()),
    hasUnsavedEdits: hasEdits,
    hasInvalidEditor,
    hasPendingKitProposal: Boolean(pendingAiResult),
    hasPendingAuthoringProposal: Boolean(authoringWorkflow?.proposalPending),
    hasPendingNumericProposal: Boolean(authoringWorkflow?.hasPendingNumericProposal),
    missingKitSkills: missingSkillSlots.map(({label}) => label),
    hasAnyDefinedKitSkill,
    missingKitNumericTargets,
    generation: currentGenerationRun
      ? productWorkflowRun
        ? ["QUEUED", "RUNNING"].includes(currentGenerationRun.status)
          ? {status: currentGenerationRun.status, resumeAvailable: false}
          : null
        : {status: currentGenerationRun.status, resumeAvailable: currentGenerationRun.resume_available}
      : null,
    authoring: currentGenerationRun
      ? authoringWorkflow
        ? {
        loading: authoringWorkflow.loading,
        missingCoreConcept: authoringWorkflow.missingCoreConcept,
        missingSkills: authoringWorkflow.missingSkills.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot),
        needsConstellations: authoringWorkflow.needsConstellations,
        needsNumeric: authoringWorkflow.needsNumeric,
        draftRevision: authoringWorkflow.draftRevision,
        finalized: authoringWorkflow.finalized,
      }
        : {loading: true, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: false, finalized: false}
      : null,
  });

  useEffect(() => {
    hasUnsavedWorkRef.current = hasEdits || hasInvalidEditor;
  }, [hasEdits, hasInvalidEditor]);

  useEffect(() => {
    const protectUnsavedWork = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedWorkRef.current) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", protectUnsavedWork);
    return () => window.removeEventListener("beforeunload", protectUnsavedWork);
  }, []);

  const confirmDiscardUnsavedWork = useCallback(() => !hasUnsavedWorkRef.current
    || window.confirm("当前草稿有未保存修改。切换后这些修改将丢失，仍要继续吗？"), []);

  const replaceKit = (next: CombatSkillKitV2) => {
    kitEditRevisionRef.current += 1;
    kitRef.current = next;
    setKit(next);
    setSaveState("idle");
  };

  const refreshDrafts = useCallback(async () => {
    setAuthoringDraftListStatus("loading");
    setAuthoringDraftListError(null);
    try {
      const response = await apiClient.listCombatSkillKitDrafts();
      setDrafts(response.drafts);
      setAuthoringDrafts(response.authoring_drafts ?? []);
      setAuthoringDraftListStatus("loaded");
      return response;
    } catch (caught) {
      setAuthoringDraftListStatus("error");
      setAuthoringDraftListError(safeMessage(caught, "已保存草稿列表读取失败。"));
      throw caught;
    }
  }, []);

  const retryDraftList = useCallback(async () => {
    setError(null);
    setNotice(null);
    try {
      const response = await refreshDrafts();
      const characterId = selectedCharacterIdRef.current;
      if (characterId) {
        const staleSelection = missingRememberedDraftSelection(
          characterId,
          response.drafts,
          response.authoring_drafts ?? [],
        );
        setStaleRememberedDraft(staleSelection ? {characterId, selection: staleSelection} : null);
      }
      setNotice("已重新读取已保存草稿列表。");
    } catch (caught) {
      setError(safeMessage(caught, "已保存草稿列表读取失败；请检查连接后重试。"));
    }
  }, [refreshDrafts]);

  const updateEditorValidity = useCallback<EditorValidityChange>((editorId, invalid) => {
    setInvalidEditorIds((current) => {
      const next = new Set(current);
      if (invalid) next.add(editorId);
      else next.delete(editorId);
      return next;
    });
  }, []);

  const pollGenerationRun = useCallback(async (
    runId: string,
    expectedCharacterId: string,
    shouldContinue: () => boolean,
  ): Promise<CombatSkillKitGenerationRunV2> => {
    const deadline = Date.now() + 10 * 60 * 1000;
    let delayMs = 900;
    let latest: CombatSkillKitGenerationRunV2 | null = null;
    while (Date.now() < deadline && shouldContinue()) {
      latest = await apiClient.getCombatSkillKitGenerationRun(runId);
      if (
        mountedRef.current
        && shouldContinue()
        && latest.character_id === expectedCharacterId
      ) {
        setGenerationRun(latest);
      }
      if (latest.status !== "QUEUED" && latest.status !== "RUNNING") return latest;
      await new Promise((resolve) => window.setTimeout(resolve, delayMs));
      delayMs = Math.min(4000, Math.round(delayMs * 1.5));
    }
    if (latest) return latest;
    return apiClient.getCombatSkillKitGenerationRun(runId);
  }, []);

  const acceptGenerationRun = useCallback((
    run: CombatSkillKitGenerationRunV2,
    expectedCharacterId: string,
    expectedFingerprint: string,
    expectedEditRevision: number,
  ) => {
    setGenerationRun(run);
    const result = generationResult(run);
    if (result) {
      setAiResult(result);
      const current = kitRef.current;
      if (
        selectedCharacterIdRef.current !== expectedCharacterId
        || !current
        || current.character_id !== expectedCharacterId
        || current.source_fingerprint !== expectedFingerprint
      ) {
        setNotice("分阶段提案已完成，但角色或 Canon 版本已变化；没有应用到当前草稿。可在任务详情中查看结果。 ");
        return;
      }
      setPendingAiResult(result);
      setPendingAiScope("all");
      const executionStatus = run.stage_status.mechanism_validation;
      const executionNotice = executionStatus === "MECHANISM_VERIFIED"
        ? "完整技能组已有匹配当前版本的机制验证证据，仍待人工审核。"
        : "完整技能组结构已生成；机制验证尚未通过，请声明预期行为并运行推演。";
       setNotice(kitEditRevisionRef.current !== expectedEditRevision
         ? `提案已完成；生成期间草稿有修改。${executionNotice}接受后会按完整范围替换并保存当前工作草稿。`
         : `${executionNotice}接受后会替换并保存整个工作草稿。`);
      return;
    }
    if (run.status === "FAILED" || run.status === "INTERRUPTED_UNKNOWN") {
      if (["skill_mechanics", "numeric_constellations", "compile", "mechanism_validation"].includes(run.current_stage)) {
        setError(null);
      } else {
        setError(run.error?.message ?? "生成阶段失败；已完成内容仍保留。请检查诊断后再恢复。");
      }
      setAiFailure(null);
      setNotice(null);
    } else if (run.status === "CANCELLED") {
      setNotice("后续生成阶段已取消；已完成内容仍保留，当前草稿未修改。 ");
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  const loadCharacter = useCallback(async (characterId: string) => {
    if (!confirmDiscardUnsavedWork()) return;
    draftLoadOperationRef.current += 1;
    authoringDraftLoadRef.current = null;
    selectedCharacterIdRef.current = characterId;
    kitEditRevisionRef.current += 1;
    setBusy(true);
    setError(null);
    setNotice(null);
    setDraftLoadFailure(null);
    setDraftRecord(null);
    setDirectAuthoringDraft(null);
    setSelectedAuthoringDraftId("");
    setKit(null);
    kitRef.current = null;
    setBaselineKit(null);
    setSaveState("idle");
    setPendingAiResult(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setGenerationRun(null);
    setAuthoringWorkflow(null);
    setGuidedCompletionRequest(null);
    setGuidedProgress(null);
    setGuidedCancelSignal(0);
    setCharacterContext({});
    setCreativeContextStatus(null);
    try {
      const response = await apiClient.getCombatDesignerCharacter(characterId);
      if (selectedCharacterIdRef.current !== characterId) return;
      setSelectedCharacterId(characterId);
      rememberSelectedCharacter(characterId);
      replaceKit(response.kit);
      setBaselineKit(response.kit);
      setCharacterContext(response.character_context);
      setCreativeContextStatus(response.creative_context_status ?? null);
      setDraftRecord(null);
      setInvalidEditorIds(new Set());
      setEvaluation(null);
      setWritebackPreview(null);
      setWritebackConfirmed(false);
      setAiResult(null);
      setTeamCharacterIds([characterId]);
      setNotice(`已读取 ${response.display_name} · Canon ${response.source_fingerprint.slice(0, 12)}`);
    } catch (caught) {
      if (selectedCharacterIdRef.current !== characterId) return;
      try {
        const saved = (await apiClient.listCombatSkillKitDrafts()).drafts.find((item) => item.character_id === characterId && characterId.startsWith("combat_candidate_"));
        if (!saved) throw caught;
        const record = await apiClient.getCombatSkillKitDraft(saved.draft_id);
        if (selectedCharacterIdRef.current !== characterId) return;
        setSelectedCharacterId(characterId);
        rememberSelectedCharacter(characterId);
        replaceKit(record.kit);
        setBaselineKit(record.kit);
        setDraftRecord(record);
        setCharacterContext({});
        setCreativeContextStatus(null);
        setInvalidEditorIds(new Set());
        setEvaluation(record.review);
        setWritebackPreview(null);
        setWritebackConfirmed(false);
        setAiResult(null);
        setTeamCharacterIds([characterId]);
        setNotice(`已重新打开本地新角色草稿 · 修订 ${record.revision}`);
      } catch {
        setError(safeMessage(caught, "无法读取角色战斗资料或本地草稿。"));
      }
    } finally {
      // Publish the role only after its Canon read settles, so the draft-ID
      // restore effect cannot race a late Canon response into the editor.
      if (selectedCharacterIdRef.current === characterId) {
        setSelectedCharacterId(characterId);
        setBusy(false);
      }
    }
  }, []);

  useEffect(() => {
    let active = true;
    void apiClient.getLLMProviderSettings()
      .then((settings) => {
        if (active) setProviderSettings(settings);
      })
      .catch((caught: unknown) => {
        if (active) setProviderSettingsError(safeMessage(caught, "无法读取真实模型配置。"));
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!selectedCharacterId || !baselineKit) return;
    // A failed list read does not prove that no saved work exists. Restoring a
    // task at that point can race the independent draft recovery after retry.
    if (authoringDraftListStatus !== "loaded") return;
    const requestedDraftId = new URLSearchParams(window.location.search).get("draft_id");
    if (
      requestedDraftId
      || selectedAuthoringDraftId
      || authoringDrafts.some((item) => item.character_id === selectedCharacterId)
    ) return;
    let active = true;
    const characterId = selectedCharacterId;
    const fingerprint = baselineKit.source_fingerprint;
    const revisionAtRestore = kitEditRevisionRef.current;
    const key = `combat-skillkit-generation:${characterId}`;
    const savedRunId = sessionStorage.getItem(key);
    const restore = async () => {
      let record: CombatSkillKitGenerationRunV2 | null = null;
      if (savedRunId) {
        try {
          record = await apiClient.getCombatSkillKitGenerationRun(savedRunId);
        } catch {
          record = null;
        }
      }
      const matchesCurrentCharacterVersion = async (candidate: CombatSkillKitGenerationRunV2 | null) => {
        if (!candidate || candidate.character_id !== characterId) return false;
        if (candidate.source_fingerprint === fingerprint) return true;
        if (candidate.pipeline_version < 4) return false;

        // A persisted Authoring Draft remains an editable artifact when its
        // source version changes. The API classifies profile-field differences
        // and controls source rebinding separately; loading never writes Canon.
        const draftResponse = await fetch(
          `/api/combat-designer/ai/generation-runs/${encodeURIComponent(candidate.run_id)}/authoring-draft`,
        );
        if (!draftResponse.ok) {
          throw new Error("无法核对已定稿草稿与当前正式角色版本；没有恢复旧版生成任务。");
        }
        const authoringDraft = await draftResponse.json() as AuthoringDraftRecord | null;
        if (
          authoringDraft?.draft.run_id === candidate.run_id
          && authoringDraft.source_compatibility?.editor_available === true
        ) return true;

        // Compatibility fallback for a server version that predates the
        // explicit source comparison payload.
        const formalKit = authoringDraft?.current_formal_combat_design;
        return Boolean(
          authoringDraft?.canon_finalized
          && authoringDraft.draft.run_id === candidate.run_id
          && formalKit?.character_id === characterId
          && formalKit.authoring_design?.source_authoring_draft_id === authoringDraft.draft_id,
        );
      };
      let sourceMatches = await matchesCurrentCharacterVersion(record);
      if (!record || !sourceMatches) {
        record = await apiClient.getLatestCombatSkillKitGenerationRun(characterId);
        sourceMatches = await matchesCurrentCharacterVersion(record);
      }
      if (!active || !record) {
        if (active && savedRunId) {
          sessionStorage.removeItem(key);
          setNotice("已跳过失效任务缓存；当前没有可恢复的生成任务，没有发起新请求。");
        }
        return;
      }
      if (!sourceMatches) {
        if (savedRunId) sessionStorage.removeItem(key);
        setNotice("最近的生成任务基于不同的角色版本；当前草稿没有被覆盖，也没有发起新请求。");
        return;
      }
      sessionStorage.setItem(key, record.run_id);
      setGenerationRun(record);
      if (record.status === "QUEUED" || record.status === "RUNNING") {
        if (generationPollsRef.current.has(record.run_id)) return;
        generationPollsRef.current.add(record.run_id);
        const latest = await pollGenerationRun(
          record.run_id,
          characterId,
          () => active && mountedRef.current && selectedCharacterIdRef.current === characterId,
        );
        if (active && latest.status !== "QUEUED" && latest.status !== "RUNNING") {
          acceptGenerationRun(latest, characterId, fingerprint, revisionAtRestore);
        }
        generationPollsRef.current.delete(record.run_id);
      } else if (sessionStorage.getItem(`${key}:dismissed`) !== record.run_id) {
        acceptGenerationRun(record, characterId, fingerprint, revisionAtRestore);
      }
    };
    void restore().catch((caught: unknown) => {
      if (active) setNotice(safeMessage(caught, "未能恢复上次生成任务状态；没有重新提交模型请求。"));
    });
    return () => {
      active = false;
    };
  }, [selectedCharacterId, baselineKit?.source_fingerprint, pollGenerationRun, acceptGenerationRun, authoringDraftListStatus, authoringDrafts, selectedAuthoringDraftId]);

  useEffect(() => {
    let activeRequest = true;
    const requestedId = new URLSearchParams(window.location.search).get("character_id");
    const rememberedId = requestedId ? null : readRememberedCharacterId();
    const requestedLocalCandidate = requestedId?.startsWith("combat_candidate_") ?? false;
    const rememberedLocalCandidate = rememberedId?.startsWith("combat_candidate_") ?? false;
    const rosterController = new AbortController();
    // Bound the independent Canon read so a recoverable local draft is not blocked by a slow roster.
    const rosterTimeout = window.setTimeout(() => rosterController.abort(), 12000);
    Promise.allSettled([
      requestedLocalCandidate
        ? Promise.resolve({schema_version: "combat-designer-roster/2.0" as const, characters: []})
        : apiClient.listCombatDesignerCharacters(rosterController.signal),
      apiClient.listCombatSkillKitDrafts(),
    ]).then(
      ([rosterResult, draftsResult]) => {
        if (!activeRequest) return;
        window.clearTimeout(rosterTimeout);
        const loadedRoster = rosterResult.status === "fulfilled"
          ? rosterResult.value
          : {schema_version: "combat-designer-roster/2.0" as const, characters: []};
        const loadedDrafts = draftsResult.status === "fulfilled"
          ? draftsResult.value
          : {drafts: [], authoring_drafts: []};
        setRoster(loadedRoster);
        setDrafts(loadedDrafts.drafts);
        if (draftsResult.status === "fulfilled") {
          setAuthoringDrafts(loadedDrafts.authoring_drafts ?? []);
          setAuthoringDraftListStatus("loaded");
          setAuthoringDraftListError(null);
        } else {
          setAuthoringDrafts([]);
          setAuthoringDraftListStatus("error");
          setAuthoringDraftListError(safeMessage(draftsResult.reason, "已保存草稿列表读取失败。"));
        }
        const localDraftId = requestedLocalCandidate
          ? loadedDrafts.drafts.find((item) => item.character_id === requestedId)?.character_id
          : null;
        const rememberedDraftId = rememberedLocalCandidate
          ? loadedDrafts.drafts.find((item) => item.character_id === rememberedId)?.character_id
          : null;
        const rosterCharacterIds = new Set(loadedRoster.characters.map((item) => item.character_id));
        const firstId = requestedLocalCandidate
          ? localDraftId
          : requestedId && rosterCharacterIds.has(requestedId)
            ? requestedId
            : rememberedLocalCandidate
              ? rememberedDraftId ?? loadedRoster.characters[0]?.character_id ?? loadedDrafts.drafts[0]?.character_id
              : rememberedId && rosterCharacterIds.has(rememberedId)
                ? rememberedId
                : loadedRoster.characters[0]?.character_id ?? loadedDrafts.drafts[0]?.character_id;
        if (firstId && draftsResult.status === "fulfilled" && !new URLSearchParams(window.location.search).get("draft_id")) {
          const staleSelection = missingRememberedDraftSelection(
            firstId,
            loadedDrafts.drafts,
            loadedDrafts.authoring_drafts ?? [],
          );
          setStaleRememberedDraft(staleSelection ? {characterId: firstId, selection: staleSelection} : null);
        }
        if (firstId) {
          void loadCharacter(firstId).then(() => {
            if (!activeRequest) return;
            if (rosterResult.status === "rejected" && firstId.startsWith("combat_candidate_")) {
              setNotice("世界观角色列表暂不可用；已从本地草稿恢复当前作品。");
            } else if (draftsResult.status === "rejected") {
              setNotice("角色已读取；本地草稿列表暂不可用。");
            }
          });
        } else if (requestedId?.startsWith("combat_candidate_")) {
          setError(draftsResult.status === "rejected"
            ? "本地草稿列表读取失败；没有改选其他角色。请检查连接后重试。"
            : "没有找到这个本地角色草稿；没有改选其他角色。");
        } else if (rosterResult.status === "rejected" && draftsResult.status === "rejected") {
          setError("无法读取世界观角色或本地草稿列表。请检查连接后重试。");
        } else if (rosterResult.status === "rejected") {
          setError("世界观角色列表暂不可用；没有自动切换到其他角色。");
        }
        setLoading(false);
      },
    ).catch((caught: unknown) => {
      if (!activeRequest) return;
      setError(safeMessage(caught, "无法读取角色与草稿列表。"));
      setLoading(false);
    });
    return () => {
      activeRequest = false;
      window.clearTimeout(rosterTimeout);
      rosterController.abort();
    };
  }, [loadCharacter]);

  const openDraft = useCallback(async (draftId: string) => {
    if (!confirmDiscardUnsavedWork()) return;
    const operationId = ++draftLoadOperationRef.current;
    const expectedCharacterId = selectedCharacterIdRef.current || null;
    const isCurrentOperation = () => draftLoadOperationRef.current === operationId;
    setDraftLoadFailure({kind: "skillkit", draftId, characterId: expectedCharacterId});
    kitEditRevisionRef.current += 1;
    setBusy(true);
    setError(null);
    setPendingAiResult(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setGenerationRun(null);
    setAuthoringWorkflow(null);
    setDirectAuthoringDraft(null);
    setSelectedAuthoringDraftId("");
    setKit(null);
    kitRef.current = null;
    setBaselineKit(null);
    replaceAuthoringDraftQuery(null);
    authoringDraftLoadRef.current = null;
    setGuidedCompletionRequest(null);
    setGuidedProgress(null);
    setGuidedCancelSignal(0);
    setCharacterContext({});
    setCreativeContextStatus(null);
    try {
      const record = await apiClient.getCombatSkillKitDraft(draftId);
      if (!isCurrentOperation()) return;
      if (expectedCharacterId && record.character_id !== expectedCharacterId) {
        throw new Error("所选草稿与当前角色不匹配；已阻止读取其他角色的草稿。");
      }
      let characterContext: Record<string, unknown> = {};
      let creativeContextStatus: CharacterCreativeContextStatus | null = null;
      let profileStatusNotice: string | null = null;
      if (!record.character_id.startsWith("combat_candidate_")) {
        try {
          const character = await apiClient.getCombatDesignerCharacter(record.character_id);
          characterContext = character.character_context;
          creativeContextStatus = character.creative_context_status ?? null;
        } catch {
          profileStatusNotice = "已打开草稿；当前角色的人设资料状态暂时无法读取。";
        }
      }
      if (!isCurrentOperation()) return;
      setDraftRecord(record);
      setInvalidEditorIds(new Set());
      selectedCharacterIdRef.current = record.character_id;
      replaceKit(record.kit);
      setBaselineKit(record.kit);
      setSelectedCharacterId(record.character_id);
      rememberSelectedCharacter(record.character_id);
      setCharacterContext(characterContext);
      setCreativeContextStatus(creativeContextStatus);
      setEvaluation(record.review);
      setAiResult(null);
      setWritebackPreview(null);
      setWritebackConfirmed(false);
      setStaleRememberedDraft(null);
      rememberLastSavedDraft(record.character_id, {kind: "skillkit", draftId: record.draft_id});
      setDraftLoadFailure(null);
      setNotice(profileStatusNotice ?? `已打开草稿 · 修订 ${record.revision} · ${record.review_state}`);
    } catch (caught) {
      if (isCurrentOperation()) {
        setError(safeSavedDraftLoadMessage(caught, "无法打开战斗技能组草稿。"));
      }
    } finally {
      if (isCurrentOperation()) setBusy(false);
    }
  }, [confirmDiscardUnsavedWork]);

  const openAuthoringDraft = useCallback(async (
    draftId: string,
    expectedCharacterId?: string | null,
  ) => {
    if (!confirmDiscardUnsavedWork()) return;
    const operationId = ++draftLoadOperationRef.current;
    const expectedCharacter = expectedCharacterId === undefined
      ? selectedCharacterIdRef.current || null
      : expectedCharacterId;
    const isCurrentOperation = () => draftLoadOperationRef.current === operationId;
    setDraftLoadFailure({kind: "authoring", draftId, characterId: expectedCharacter});
    authoringDraftLoadRef.current = draftId;
    replaceAuthoringDraftQuery(draftId);
    kitEditRevisionRef.current += 1;
    setBusy(true);
    setError(null);
    setNotice(null);
    setDraftRecord(null);
    setGenerationRun(null);
    setAuthoringWorkflow(null);
    setDirectAuthoringDraft(null);
    setSelectedAuthoringDraftId("");
    setKit(null);
    kitRef.current = null;
    setBaselineKit(null);
    setEvaluation(null);
    setPendingAiResult(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setGuidedCompletionRequest(null);
    setGuidedProgress(null);
    try {
      const response = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(draftId)}`,
        {cache: "no-store"},
      );
      if (!response.ok) {
        throw new DraftReadHttpError(response.status);
      }
      const record = await response.json() as AuthoringDraftRecord & {
        character_id: string;
        run_id: string | null;
      };
      if (record.draft_id !== draftId || !record.character_id || !record.draft) {
        throw new Error("草稿读取接口返回的角色或草稿 ID 不匹配。");
      }
      if (expectedCharacter && record.character_id !== expectedCharacter) {
        throw new Error("所选草稿与当前角色不匹配；已阻止读取其他角色的草稿。");
      }
      if (!isCurrentOperation()) return;

      // Keep Canon as reference context only after the saved artifact has been
      // read. A failed draft read must never leave that kit in the editor.
      let contextUnavailable = false;
      let characterResponse: Awaited<ReturnType<typeof apiClient.getCombatDesignerCharacter>> | null = null;
      try {
        characterResponse = await apiClient.getCombatDesignerCharacter(record.character_id);
      } catch {
        contextUnavailable = true;
      }
      if (!isCurrentOperation()) return;

      selectedCharacterIdRef.current = record.character_id;
      setSelectedCharacterId(record.character_id);
      rememberSelectedCharacter(record.character_id);
      if (characterResponse) {
        replaceKit(characterResponse.kit);
        setBaselineKit(characterResponse.kit);
      } else {
        setKit(null);
        kitRef.current = null;
        setBaselineKit(null);
      }
      setCharacterContext(characterResponse?.character_context ?? {});
      setCreativeContextStatus(characterResponse?.creative_context_status ?? null);

      setSelectedAuthoringDraftId(draftId);
      setDirectAuthoringDraft(record);
      setStaleRememberedDraft(null);
      rememberLastSavedDraft(record.character_id, {kind: "authoring", draftId});
      setDraftLoadFailure(null);
      setInvalidEditorIds(new Set());
      setEvaluation(null);
      setWritebackPreview(null);
      setWritebackConfirmed(false);
      setAiResult(null);
      setTeamCharacterIds([record.character_id]);
      const candidate = record.linked_generation_run;
      let linkedRun: CombatSkillKitGenerationRunV2 | null = null;
      if (
        candidate
        && candidate.character_id === record.character_id
        && candidate.run_id === record.draft.run_id
      ) {
        try {
          // The embedded run is a compact history projection. Hydrate its full
          // review proposal so pending mechanic decisions remain independently reviewable.
          const fullRun = await apiClient.getCombatSkillKitGenerationRun(candidate.run_id);
          if (fullRun.character_id === record.character_id && fullRun.run_id === record.draft.run_id) {
            linkedRun = fullRun;
          }
        } catch {
          // Keep the saved draft editable if optional history hydration fails.
          linkedRun = candidate;
        }
      }
      setGenerationRun(linkedRun);
      const draftNotice = linkedRun
        ? `已打开原创作草稿 · 修订 ${record.revision} · ${record.draft_id}`
        : `已按草稿 ID 恢复内容 · 修订 ${record.revision}；历史任务不可用，仍可继续手动编辑并保存。`;
      setNotice(contextUnavailable
        ? `${draftNotice} 当前人物参考资料暂不可用；原草稿仍可继续编辑。`
        : draftNotice);
    } catch (caught) {
      if (isCurrentOperation()) {
        setDraftRecord(null);
        setDirectAuthoringDraft(null);
        setSelectedAuthoringDraftId("");
        setKit(null);
        kitRef.current = null;
        setBaselineKit(null);
        setGenerationRun(null);
        setAuthoringWorkflow(null);
        setError(safeAuthoringDraftLoadMessage(caught));
      }
    } finally {
      if (isCurrentOperation()) setBusy(false);
    }
  }, [confirmDiscardUnsavedWork]);

  useEffect(() => {
    if (!selectedCharacterId) return;
    const requestedDraftId = new URLSearchParams(window.location.search).get("draft_id");
    if (!requestedDraftId || selectedAuthoringDraftId === requestedDraftId) return;
    if (authoringDraftLoadRef.current === requestedDraftId) return;
    authoringDraftLoadRef.current = requestedDraftId;
    const requestedCharacterId = new URLSearchParams(window.location.search).get("character_id");
    void openAuthoringDraft(requestedDraftId, requestedCharacterId).finally(() => {
      if (authoringDraftLoadRef.current === requestedDraftId) {
        authoringDraftLoadRef.current = null;
      }
    });
  }, [openAuthoringDraft, selectedAuthoringDraftId, selectedCharacterId]);

  const updateKit = (transform: (current: CombatSkillKitV2) => CombatSkillKitV2) => {
    const current = kitRef.current;
    if (!current) return;
    const edited = transform(current);
    replaceKit({...edited, validation_metadata: {...edited.validation_metadata,
      review_state: "REVIEW_REQUIRED", mechanism_verification: {status: "NOT_RUN", verified: false}}});
    setSimulation(null);
    setEvaluation(null);
    setWritebackPreview(null);
    setWritebackConfirmed(false);
  };

  const saveDraft = async () => {
    if (!kit) return;
    setSaveState("saving");
    setBusy(true);
    setError(null);
    try {
      const saved = draftRecord
        ? await apiClient.updateCombatSkillKitDraft(draftRecord.draft_id, draftRecord.revision, kit)
        : await apiClient.createCombatSkillKitDraft(kit);
      setDraftRecord(saved);
      replaceKit(saved.kit);
      setBaselineKit(saved.kit);
      await refreshDrafts();
      setNotice(`草稿已保存 · 修订 ${saved.revision}；尚未写入正式世界观。`);
    } catch (caught) {
      setSaveState(caught instanceof ApiClientError && caught.message.includes("COMBAT_SKILLKIT_CONFLICT") ? "conflict" : "failed");
      setError(safeMessage(caught, "战斗技能组草稿保存失败。"));
    } finally {
      setBusy(false);
    }
  };

  const evaluate = async () => {
    if (!kit) return;
    const requestedRevision = kitEditRevisionRef.current;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.evaluateCombatSkillKit(kit, draftRecord?.draft_id, draftRecord?.revision);
      if (kitEditRevisionRef.current !== requestedRevision || kitRef.current?.character_id !== kit.character_id) {
        setNotice("检查期间技能已修改；旧版本检查结论未应用。 ");
        return;
      }
      // Evaluation is a preview. Keep derived validation metadata out of the
      // editable Kit so a read-only check cannot create unsaved draft changes.
      setEvaluation(result);
      if (result.draft) {
        setDraftRecord(result.draft);
        setBaselineKit(result.draft.kit);
      }
      setWritebackPreview(null);
      if (result.draft) await refreshDrafts();
      setNotice(result.status === "PASS" ? "结构与机制检查通过；仍需人工确认。" : "发现待处理或待确认项，草稿仍可编辑。 ");
    } catch (caught) {
      setError(safeMessage(caught, "设计评估未完成。"));
    } finally {
      setBusy(false);
    }
  };

  const persistReview = async () => {
    const requestedDraft = draftRecord;
    if (!requestedDraft || !evaluation || hasEdits || hasInvalidEditor) return;
    const requestedCharacterId = requestedDraft.character_id;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.persistCombatSkillKitDraftReview(
        requestedDraft.draft_id,
        requestedDraft.revision,
      );
      if (kitRef.current?.character_id !== requestedCharacterId) {
        setNotice("审核记录已保存到原角色草稿；当前角色未切换。 ");
        return;
      }
      setEvaluation(result);
      const saved = result.draft ?? null;
      if (saved) {
        setDraftRecord(saved);
        setBaselineKit(saved.kit);
        replaceKit(saved.kit);
        await refreshDrafts();
      }
      setWritebackPreview(null);
      setWritebackConfirmed(false);
      setNotice("审核记录已保存。这只保存检查证据，不会写入 Canon。");
    } catch (caught) {
      setError(safeMessage(caught, "审核记录保存失败；草稿和正式 Canon 保持不变。"));
    } finally {
      setBusy(false);
    }
  };

  const persistCreativeBriefToAuthoringDraft = async (brief: string): Promise<boolean> => {
    const run = currentGenerationRun;
    if (!run || authoringWorkflow?.runId !== run.run_id || !authoringWorkflow.hasDraft) return true;
    if (authoringWorkflow.creativeBrief === brief) return true;

    const url = `/api/combat-designer/ai/generation-runs/${encodeURIComponent(run.run_id)}/authoring-draft`;
    try {
      const currentResponse = await fetch(url);
      if (!currentResponse.ok) throw new Error("authoring draft read failed");
      const current = await currentResponse.json() as AuthoringDraftRecord | null;
      if (!current) throw new Error("authoring draft missing");
      if ((current.draft.creative_brief ?? "") === brief) return true;

      const baseDraft = current.draft;
      const updatedResponse = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          expected_revision: current.revision,
          base_draft: baseDraft,
          draft: {...baseDraft, creative_brief: brief},
        }),
      });
      if (!updatedResponse.ok) throw new Error("authoring draft update failed");
      const updated = await updatedResponse.json() as AuthoringDraftRecord;
      if (selectedCharacterIdRef.current === run.character_id) {
        setAuthoringWorkflow((snapshot) => snapshot?.runId === run.run_id
          ? {...snapshot, draftRevision: updated.revision, creativeBrief: brief, finalized: false}
          : snapshot);
        setError(null);
        setNotice("角色战斗设计要求已保存到当前创作草稿。 ");
      }
      return true;
    } catch {
      setError("角色战斗设计要求未能保存到 Authoring Draft；文本仍保留在本机，且没有开始新一轮生成。请检查连接后重试。");
      return false;
    }
  };

  const saveCreativeBriefOnBlur = (brief: string) => {
    const previousSave = creativeBriefSavePromiseRef.current;
    const save = previousSave
      ? previousSave.then(
        () => persistCreativeBriefToAuthoringDraft(brief),
        () => persistCreativeBriefToAuthoringDraft(brief),
      )
      : persistCreativeBriefToAuthoringDraft(brief);
    creativeBriefSavePromiseRef.current = save;
    void save.finally(() => {
      if (creativeBriefSavePromiseRef.current === save) creativeBriefSavePromiseRef.current = null;
    });
  };

  const requestAiDesign = async (scopeOverride?: string, authorized = false, productFlow = false) => {
    if (!kit || !aiBrief.trim()) return;
    const requestedScope = scopeOverride ?? requestedAiScope;
    let requestKit = kit;
    if (!requestedScope) {
      setError("当前没有待补全的必备技能；可在局部修改中选择其他设计内容。R 未配置是合法状态。");
      return;
    }
    if (!providerReady) {
      setError("当前没有可用的真实模型配置。请先在“模型 / API 设置”中保存有效服务商、模型和凭据。");
      return;
    }
    let maxCalls = requestedScope.startsWith("skills.") ? 2 : 1;
    let workDescription = `只处理${scopeLabel(requestedScope)}`;
    if (requestedScope === "all") {
      maxCalls = productFlow ? 4 : 6;
      workDescription = productFlow
        ? "生成角色核心玩法与五项战斗技能"
        : "完成整套角色技能、数值与六命座";
    }
    let budgetExplanation = "";
    if (requestedScope === "all") {
      budgetExplanation = productFlow
        ? "核心玩法与技能各含一次提案及一次有界纠错"
        : "三项创作步骤各最多一次自动纠错";
    } else if (requestedScope.startsWith("skills.")) {
      budgetExplanation = "一次提案及一次有界自动纠错";
    }
    const consentMessage = `本次将${workDescription}，最多调用模型 ${maxCalls} 次${budgetExplanation ? `（${budgetExplanation}）` : ""}。实际费用按 Provider 输入和输出用量结算，金额无法提前准确估算。继续吗？`;
    if (!authorized && !window.confirm(consentMessage)) return;
    const pendingBriefSave = creativeBriefSavePromiseRef.current;
    if (pendingBriefSave) {
      if (!(await pendingBriefSave)) return;
    } else if (!(await persistCreativeBriefToAuthoringDraft(aiBrief))) return;
    if (requestedScope === "all" && hasEdits) {
      if (hasInvalidEditor) {
        setError("当前草稿存在格式错误；修正后才能保存并开始完整创作。没有发送模型请求。");
        return;
      }
      setBusy(true);
      try {
        const saved = draftRecord
          ? await apiClient.updateCombatSkillKitDraft(draftRecord.draft_id, draftRecord.revision, requestKit)
          : await apiClient.createCombatSkillKitDraft(requestKit);
        requestKit = saved.kit;
        setDraftRecord(saved);
        setBaselineKit(saved.kit);
        kitRef.current = saved.kit;
        setKit(saved.kit);
        kitEditRevisionRef.current += 1;
        setSaveState("idle");
        await refreshDrafts();
        setNotice("已先保存当前角色修改到本地工作草稿；正式 Canon 未改变。");
      } catch (caught) {
        setError(safeMessage(caught, "当前修改未能安全保存；没有发送模型请求。"));
        return;
      } finally {
        setBusy(false);
      }
    }
    if (requestedScope === "all") {
      setAuthoringWorkflow(null);
      setGuidedProgress(null);
      setGuidedCompletionRequest(null);
    }
    const scope = requestedScope === "all" ? ["all"] : [requestedScope];
    const requestedCharacterId = requestKit.character_id;
    const requestedFingerprint = requestKit.source_fingerprint;
    const requestedEditRevision = kitEditRevisionRef.current;
    const reviewOperation = requestedScope !== "all" ? startLegacyReview("legacy-design", "正在生成局部修改建议，已有内容和方案保留。") : null;
    if (requestedScope !== "all" && !reviewOperation) return;
    if (requestedScope === "all") {
      setPendingAiScope(requestedScope);
      setPendingAiBaseKit(structuredClone(requestKit));
      setPendingAiResult(null);
    }
    setBusy(true);
    setError(null);
    setAiFailure(null);
    setAiResult(null);
    try {
      const request = {
        character_id: requestKit.character_id,
        brief: aiBrief,
        scope,
        ...(requestedScope === "all" && productFlow ? {workflow_mode: "product_workbench_vnext" as const} : {}),
        current_kit: requestKit.source_world === "new_character" ? requestKit : undefined,
        character_context: requestKit.source_world === "new_character" ? characterContext : undefined,
      };
      if (requestedScope !== "all") {
        const result = await apiClient.generateCombatSkillKitWithAI(request);
        setAiResult(result);
        const currentKit = kitRef.current;
        if (
          selectedCharacterIdRef.current === requestedCharacterId
          && currentKit?.character_id === requestedCharacterId
          && currentKit.source_fingerprint === requestedFingerprint
        ) {
          setPendingAiResult(result);
          setPendingAiScope(requestedScope);
          setPendingAiBaseKit(structuredClone(requestKit));
          if (reviewOperation) {
            const key = `legacy:${reviewOperation.id}`;
            setLegacyReviewKey(key);
            completeLegacyReview(reviewOperation, key);
          }
          setNotice(kitEditRevisionRef.current !== requestedEditRevision
            ? `AI 提案已返回。接受后会替换${scopeLabel(requestedScope)}，并保留其它当前修改。`
            : `AI 提案已返回。接受后会替换${scopeLabel(requestedScope)}，其它设计内容保持不变。`);
        } else {
          setNotice("AI 提案已返回，但当前角色或 Canon 版本已变化；没有应用到当前草稿。 ");
        }
        return;
      }

      const accepted = await apiClient.startCombatSkillKitGeneration(request);
      sessionStorage.removeItem(`combat-skillkit-generation:${requestedCharacterId}:dismissed`);
      sessionStorage.setItem(`combat-skillkit-generation:${requestedCharacterId}`, accepted.run_id);
      setGenerationRun(accepted);
      setNotice("任务已接受：AI 会完成角色设计并检查草稿；已完成内容会保留，可随时停止后续步骤。");
      const completed = await pollGenerationRun(
        accepted.run_id,
        requestedCharacterId,
        () => mountedRef.current && selectedCharacterIdRef.current === requestedCharacterId,
      );
      if (completed.status === "QUEUED" || completed.status === "RUNNING") {
        setNotice("任务仍在运行；本页已暂停轮询。可继续查询或取消，不要重复提交。 ");
        return;
      }
      acceptGenerationRun(completed, requestedCharacterId, requestedFingerprint, requestedEditRevision);
    } catch (caught) {
      if (reviewOperation) failLegacyReview(reviewOperation, safeMessage(caught, "局部修改失败，原方案保留。"));
      if (caught instanceof ApiClientError) {
        setAiFailure(caught);
        setError(caught.message);
      } else {
        setAiFailure(null);
        setError(safeMessage(caught, "AI 技能组设计失败；原草稿保持不变。"));
      }
    } finally {
      setBusy(false);
    }
  };

  const cancelGeneration = async () => {
    if (!generationRun || (generationRun.status !== "QUEUED" && generationRun.status !== "RUNNING")) return;
    try {
      const updated = await apiClient.cancelCombatSkillKitGenerationRun(generationRun.run_id);
      setGenerationRun(updated);
      setNotice("已请求取消后续阶段；当前正在进行的模型请求会先结束，已完成内容会保留。 ");
    } catch (caught) {
      setError(safeMessage(caught, "取消请求失败；任务状态仍可查询。"));
    }
  };

  const refreshGenerationStatus = async () => {
    if (!generationRun) return;
    try {
      const current = await apiClient.getCombatSkillKitGenerationRun(generationRun.run_id);
      setGenerationRun(current);
      if (current.status !== "QUEUED" && current.status !== "RUNNING") {
        acceptGenerationRun(
          current,
          current.character_id,
          current.source_fingerprint,
          kitEditRevisionRef.current,
        );
      }
    } catch (caught) {
      setError(safeMessage(caught, "无法读取任务状态；系统没有重新提交请求。"));
    }
  };

  const resumeGeneration = async () => {
    if (!generationRun || !generationRun.resume_available) return;
    const providerStage = ["core_concept", "skill_mechanics", "numeric_constellations"]
      .includes(generationRun.current_stage);
    const remainingCalls = Math.max(0, generationRun.max_provider_calls - generationProviderCallsUsed(generationRun.audits));
    if (providerStage && !window.confirm(
      `将从已保存的内容继续；已完成的步骤不会重跑。本次最多再调用模型 ${remainingCalls} 次（整项任务上限 ${generationRun.max_provider_calls} 次）。费用按 Provider 实际输入和输出用量结算，金额无法提前准确估算。确认授权继续吗？`,
    )) return;
    setBusy(true);
    setError(null);
    try {
      const resumed = await apiClient.resumeCombatSkillKitGenerationRun(generationRun.run_id);
      setGenerationRun(resumed);
      setNotice(resumed.current_stage === "skill_mechanics"
        ? "正在补全技能内容；已保存的核心玩法不会重做。"
        : resumed.current_stage === "numeric_constellations"
          ? "正在补全数值与命座；已保存的技能不会重做。"
        : resumed.current_stage === "compile" || resumed.current_stage === "mechanism_validation"
          ? "正在检查已保存内容；这一步不会调用模型。"
          : "正在恢复尚未完成的角色设计；不会重跑已成功步骤。 ");
      const completed = await pollGenerationRun(
        resumed.run_id,
        resumed.character_id,
        () => mountedRef.current && selectedCharacterIdRef.current === resumed.character_id,
      );
      if (completed.status === "QUEUED" || completed.status === "RUNNING") {
        setNotice("恢复任务仍在运行；请检查当前阶段或取消后续步骤，不要重复提交。 ");
        return;
      }
      const currentKit = kitRef.current;
      acceptGenerationRun(
        completed,
        resumed.character_id,
        resumed.source_fingerprint,
        kitEditRevisionRef.current,
      );
      if (currentKit && currentKit.character_id !== resumed.character_id) {
        setNotice("恢复任务已完成；当前选中的是另一个角色，未应用任何内容。 ");
      }
    } catch (caught) {
      if (caught instanceof ApiClientError) {
        setAiFailure(caught);
        setError(caught.message);
      } else {
        setError(safeMessage(caught, "恢复任务失败；已保存的阶段内容仍在。"));
      }
    } finally {
      setBusy(false);
    }
  };

  const replayFailedStage = async () => {
    if (!generationRun || !["core_concept", "skill_mechanics", "numeric_constellations"].includes(generationRun.current_stage)) return;
    setBusy(true);
    setError(null);
    try {
      const replayed = await apiClient.replayCombatSkillKitStage(
        generationRun.run_id,
        generationRun.current_stage as "core_concept" | "skill_mechanics" | "numeric_constellations",
      );
      setGenerationRun(replayed);
      if (asSafeText(replayed.error?.details.offline_replay_status) === "SUCCEEDED") {
        setNotice("已离线验证保存的阶段响应；后续阶段没有自动运行，也没有调用模型。 ");
      }
      if (replayed.status === "QUEUED" || replayed.status === "RUNNING") {
        setNotice("已用本机加密保存的响应开始离线重放；没有调用模型。 ");
        const completed = await pollGenerationRun(
          replayed.run_id,
          replayed.character_id,
          () => mountedRef.current && selectedCharacterIdRef.current === replayed.character_id,
        );
        setGenerationRun(completed);
        if (completed.status === "SUCCEEDED") {
          acceptGenerationRun(
            completed,
            completed.character_id,
            completed.source_fingerprint,
            kitEditRevisionRef.current,
          );
        } else if (asSafeText(completed.error?.details.offline_replay_status) === "FAILED") {
          setNotice("离线重放未能无损修复，没有新增模型调用；请查看字段诊断。 ");
        }
      }
    } catch (caught) {
      setError(safeMessage(caught, "当前阶段离线重放失败；没有重新调用模型。"));
    } finally {
      setBusy(false);
    }
  };

  const deleteNumericDiagnosticArtifact = async () => {
    if (!generationRun) return;
    try {
      const updated = await apiClient.deleteCombatSkillKitDiagnosticArtifact(generationRun.run_id);
      setGenerationRun(updated);
      setNotice("本机加密的阶段诊断副本已删除。 ");
    } catch (caught) {
      setError(safeMessage(caught, "诊断副本删除失败；任务阶段和草稿未改变。"));
    }
  };

  const applyPendingAiResult = async () => {
    const current = kitRef.current;
    const proposal = pendingAiResult;
    const scope = pendingAiScope ?? "all";
    if (!proposal || !current || applyingPendingAiResultRef.current || busy) return;
    if (
      current.character_id !== proposal.kit.character_id
      || current.source_fingerprint !== proposal.kit.source_fingerprint
    ) {
      setError("AI 提案与当前角色或 Canon 版本不一致，未应用。请重新生成。");
      return;
    }
    if (scope !== "all" && scopedKitValue(proposal.kit, scope) === null) {
      setError("AI 提案范围无效；草稿没有修改。");
      return;
    }

    const mergedKit = scope === "all" ? proposal.kit : mergeScopedKit(current, proposal.kit, scope);
    const acceptedKit: CombatSkillKitV2 = {
      ...mergedKit,
      validation_metadata: {
        ...mergedKit.validation_metadata,
        review_state: "REVIEW_REQUIRED",
        mechanism_verification: {status: "NOT_RUN", verified: false},
      },
    };

    applyingPendingAiResultRef.current = true;
    setBusy(true);
    setSaveState("saving");
    setError(null);
    setNotice("正在保存并自动校验接受的提案…");
    setSimulation(null);
    setWritebackPreview(null);
    setWritebackConfirmed(false);

    let saved: CombatSkillKitDraftRecord;
    try {
      saved = draftRecord
        ? await apiClient.updateCombatSkillKitDraft(draftRecord.draft_id, draftRecord.revision, acceptedKit)
        : await apiClient.createCombatSkillKitDraft(acceptedKit);
    } catch (caught) {
      setSaveState(caught instanceof ApiClientError && caught.message.includes("COMBAT_SKILLKIT_CONFLICT") ? "conflict" : "failed");
      setError(safeMessage(caught, "提案保存失败；当前草稿未被覆盖，提案仍可重新处理。"));
      setBusy(false);
      applyingPendingAiResultRef.current = false;
      return;
    }

    setDraftRecord(saved);
    setBaselineKit(saved.kit);
    replaceKit(saved.kit);
    setPendingAiResult(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setEvaluation(null);
    if (generationRun) {
      sessionStorage.setItem(
        `combat-skillkit-generation:${generationRun.character_id}:dismissed`,
        generationRun.run_id,
      );
    }

    let listRefreshFailed = false;
    try {
      await refreshDrafts();
    } catch {
      listRefreshFailed = true;
    }

    try {
      const result = await apiClient.evaluateCombatSkillKit(saved.kit, saved.draft_id, saved.revision);
      const evaluatedDraft = result.draft ?? null;
      const evaluatedKit = evaluatedDraft?.kit ?? result.kit ?? saved.kit;
      setEvaluation(result);
      setDraftRecord(evaluatedDraft ?? saved);
      setBaselineKit(evaluatedKit);
      replaceKit(evaluatedKit);
      try {
        await refreshDrafts();
      } catch {
        listRefreshFailed = true;
      }

      const validationDetails = result.findings.length > 0
        ? `仍有 ${result.findings.length} 项实际问题：${result.findings.map((finding) => finding.message).join("；")}`
        : result.status === "PASS"
          ? "自动校验通过；完整角色的最终设计审核仍是独立步骤。"
          : `自动校验已完成，当前状态为 ${result.status}：${result.summary}`;
      const refreshNote = listRefreshFailed ? " 草稿已保存，但列表暂时未能刷新。" : "";
      const scopeMessage = scope === "all" ? "完整提案已覆盖并自动保存。" : `${scopeLabel(scope)}已替换并自动保存。`;
      setNotice(`${scopeMessage}${validationDetails}${refreshNote}`);
    } catch (caught) {
      const refreshNote = listRefreshFailed ? " 草稿列表暂时未能刷新。" : "";
      const proposalName = scope === "all" ? "完整提案" : `${scopeLabel(scope)}提案`;
      setNotice(`${proposalName}已覆盖并保存；自动校验未完成，草稿没有被标记为通过。${safeMessage(caught, "请稍后重新运行校验。")}${refreshNote}`);
    } finally {
      setSaveState("idle");
      setBusy(false);
      applyingPendingAiResultRef.current = false;
    }
  };

  const discardPendingAiResult = () => {
    if (generationRun) {
      sessionStorage.setItem(
        `combat-skillkit-generation:${generationRun.character_id}:dismissed`,
        generationRun.run_id,
      );
    }
    setPendingAiResult(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setNotice("AI 提案已丢弃；当前工作草稿未改变。 ");
  };

  const runSimulation = async () => {
    if (!kit) return;
    const requestedRevision = kitEditRevisionRef.current;
    let events: unknown;
    let teamRules: unknown;
    try {
      events = JSON.parse(eventsJson);
      teamRules = JSON.parse(teamRulesJson);
      if (!Array.isArray(events) || !isObject(teamRules)) throw new Error("invalid");
    } catch {
      setError("事件脚本或实验规则必须是合法 JSON。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const extraKits = await Promise.all(teamCharacterIds.filter((id) => id !== kit.character_id).map(async (id) => (await apiClient.getCombatDesignerCharacter(id)).kit));
      const teamKits = [kit, ...extraKits];
      const ruleObject = teamRules as Record<string, unknown>;
      const constellationSelection = isObject(ruleObject.constellations)
        ? ruleObject.constellations
        : Object.fromEntries(teamKits.map((item) => [item.character_id, 0]));
      const response = await apiClient.simulateCombatSkillKit({
        kits: teamKits, events,
        initial_active_actor_id: kit.character_id,
        initial_support_meter: Number(initialMeter) || 0,
        team_rules: ruleObject,
        constellations: constellationSelection,
      });
      if (kitEditRevisionRef.current !== requestedRevision || kitRef.current?.character_id !== kit.character_id) {
        setNotice("推演期间技能已修改；旧版本轨迹未应用到当前草稿。 ");
        return;
      }
      setSimulation(response as unknown as Record<string, unknown>);
      const evidence = response.mechanism_evidence_by_actor?.[kit.character_id];
      if (evidence) {
        const previous = kit.validation_metadata.mechanism_scenarios;
        const scenarios = Array.isArray(previous) ? previous.filter((item) => isObject(item) && item.kit_digest === evidence.kit_digest && item.scenario_id !== evidence.scenario_id) : [];
        replaceKit({...kit, validation_metadata: {...kit.validation_metadata, review_state: "REVIEW_REQUIRED",
          mechanism_scenarios: [...scenarios, evidence].slice(-8), mechanism_verification: {status: "NOT_RUN", verified: false}}});
        setEvaluation(null);
        setWritebackPreview(null);
      }
      setNotice("事件推演已处理。请运行设计检查以重放场景、核对预期行为和核心 Feature 覆盖；任务结束不表示机制验证通过。 ");
    } catch (caught) {
      setError(safeMessage(caught, "轮转推演失败。"));
    } finally {
      setBusy(false);
    }
  };

  const previewWriteback = async () => {
    if (!draftRecord) return;
    setBusy(true);
    setError(null);
    try {
      const preview = await apiClient.previewCombatSkillKitWriteback(draftRecord.draft_id, draftRecord.revision);
      setWritebackPreview(preview);
      setWritebackConfirmed(false);
      setNotice("正式写回差异已生成。未点击确认前不会修改 Canon。 ");
    } catch (caught) {
      setError(safeMessage(caught, "无法生成正式写回预览。"));
    } finally {
      setBusy(false);
    }
  };

  const confirmWriteback = async () => {
    if (!draftRecord || !writebackConfirmed) return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.writebackCombatSkillKit(draftRecord.draft_id, draftRecord.revision, "CONFIRM_COMBAT_SKILLKIT_V2_CANON_WRITEBACK");
      replaceKit(result.kit);
      setBaselineKit(result.kit);
      setDraftRecord(null);
      setWritebackPreview(null);
      setWritebackConfirmed(false);
      setNotice("已写回正式角色战斗资料，并重新读取确认。 ");
      await refreshDrafts();
    } catch (caught) {
      setError(safeMessage(caught, "正式世界观写回失败。"));
    } finally {
      setBusy(false);
    }
  };

  const newDraft = async () => {
    if (!confirmDiscardUnsavedWork()) return;
    setDraftLoadFailure(null);
    authoringDraftLoadRef.current = null;
    setDirectAuthoringDraft(null);
    setSelectedAuthoringDraftId("");
    setError(null);
    const id = `combat_candidate_${crypto.randomUUID().replaceAll("-", "").slice(0, 12)}`;
    const created = blankKit(id, "新角色战斗设计", `new-character:${id}`);
    selectedCharacterIdRef.current = id;
    setSelectedCharacterId(id);
    rememberSelectedCharacter(id);
    replaceKit(created);
    setBaselineKit(created);
    setDraftRecord(null);
    setInvalidEditorIds(new Set());
    setCharacterContext({});
    setCreativeContextStatus(null);
    setEvaluation(null);
    setAiResult(null);
    setPendingAiResult(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setGenerationRun(null);
    setAuthoringWorkflow(null);
    setGuidedCompletionRequest(null);
    setGuidedProgress(null);
    setGuidedCancelSignal(0);
    setAiMode("full");
    setAiScope("all");
    setActivePanel("kit");
    setNotice("已建立新角色的本地战斗设计草稿。它尚无 Canon 角色记录。 ");
    window.history.replaceState(null, "", `/skills?character_id=${encodeURIComponent(id)}`);
    setBusy(true);
    try {
      const saved = await apiClient.createCombatSkillKitDraft(created);
      setDraftRecord(saved);
      setBaselineKit(saved.kit);
      await refreshDrafts();
      setNotice("空白角色草稿已保存；可填写角色需求并启动 AI 创作。不会写入正式 Canon。 ");
    } catch (caught) {
      setError(safeMessage(caught, "空白角色草稿保存失败。"));
    } finally {
      setBusy(false);
    }
  };

  const startGuidedCompletion = (
    requestedStage: "skills" | "constellations" | "numbers",
    redesignNumeric = false,
  ) => {
    if (guidedCompletionStartingRef.current || guidedProgress?.status === "RUNNING") return;
    if (!authoringWorkflow || !currentGenerationRun || authoringWorkflow.loading) {
      setNotice("正在读取当前草稿和任务状态；没有发送生成请求。读取完成后再继续。");
      return;
    }
    const latestNumericProposal = currentGenerationRun?.authoring_numeric_proposal as AuthoringNumericProposal | null | undefined;
    const hasPendingNumericReview = hasReviewableNumericProposalContent(latestNumericProposal)
      && !isTerminalNumericProposalStatus(latestNumericProposal?.status);
    if (requestedStage === "numbers" && hasPendingNumericReview) {
      setNotice("已有数值提案正在审核；请先接受或拒绝该提案，再生成新的数值方案。");
      return;
    }
    guidedCompletionStartingRef.current = true;
    const skillSlots = requestedStage === "skills" ? [...authoringWorkflow.missingSkills] : [];
    const includeConstellations = requestedStage === "constellations" && authoringWorkflow.needsConstellations;
    const includeNumeric = requestedStage === "numbers" && (authoringWorkflow.needsNumeric || redesignNumeric);
    const maxCalls = skillSlots.length * 2 + Number(includeConstellations) + Number(includeNumeric);
    if (maxCalls < 1) {
      guidedCompletionStartingRef.current = false;
      setNotice("当前草稿已经没有需要生成的内容；已根据最新状态更新下一步。");
      return;
    }
    const plannedItems = [
      ...skillSlots.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot),
      ...(includeConstellations ? ["C1–C6 命座"] : []),
      ...(includeNumeric ? [redesignNumeric ? "完整数值方案重设计" : "技能与命座数值"] : []),
    ];
    const pendingProposalSourceNote = requestedStage === "numbers"
      && authoringWorkflow.proposalPending
      && !authoringWorkflow.hasPendingNumericProposal
      ? `本次数值只依据已保存创作草稿修订 ${authoringWorkflow.draftRevision ?? "当前"}；待审技能、命名或命座候选不会参与，也不会被接受或写入。`
      : null;
    const recoveryNote = pendingProposalSourceNote ?? (authoringWorkflow.hasUnrecoverableNumericProposal
      ? "历史记录显示上次数值请求成功，但旧记录没有保存提案正文，无法恢复。确认后会重新发起一次明确授权的请求。"
      : authoringWorkflow.hasUnappliedProposal
        ? "上次有提案未保存或调用结果未知；本次会明确发起新的有界请求。"
      : "每项完成后会立即保存到可编辑草稿；机制 GAP 不会阻止继续。");
    const confirmed = window.confirm(
      `本次计划：${plannedItems.join("、")}。最多调用模型 ${maxCalls} 次（每项技能最多 2 次；命座或数值各最多 1 次）。${redesignNumeric ? "数值结果会作为新提案展示；审核前不会覆盖现有参数。" : ""}${recoveryNote}费用按 Provider 实际输入和输出用量结算，金额无法提前准确估算。确认授权这项操作吗？`,
    );
    if (!confirmed) {
      guidedCompletionStartingRef.current = false;
      return;
    }
    const request = {
      id: ++guidedCompletionRequestSequence.current,
      runId: currentGenerationRun.run_id,
      skillSlots,
      includeConstellations,
      includeNumeric,
      redesignNumeric,
      maxCalls,
    };
    setGuidedProgress({status: "RUNNING", currentStep: "正在检查已保存的设计", nextStep: plannedItems[0] ?? "检查已保存成果", completedSteps: [], totalSteps: skillSlots.length + Number(includeConstellations) + Number(includeNumeric), callsUsed: 0, maxCalls});
    setGuidedCompletionRequest(request);
    setNotice("已授权这组有界补全操作；系统会逐项保存结果，停止后不会启动下一项调用。");
  };

  const runNextGuidedAction = () => {
    switch (guidedAction.kind) {
      case "SAVE_DRAFT":
        void saveDraft();
        return;
      case "RESUME_RUN":
        void resumeGeneration();
        return;
      case "START_SKILL_DESIGN":
        setAiMode("full");
        void requestAiDesign("all", false, true);
        return;
      case "CONTINUE_AUTHORING_SKILLS":
        startGuidedCompletion("skills");
        return;
      case "CONTINUE_AUTHORING_CONSTELLATIONS":
        startGuidedCompletion("constellations");
        return;
      case "CONTINUE_AUTHORING_NUMERIC":
        startGuidedCompletion("numbers");
        return;
      case "CONTINUE_SKILLKIT": {
        const slot = missingSkillSlots[0];
        if (slot) void requestAiDesign(`skills.${slot.id}`);
        return;
      }
      case "CONTINUE_SKILLKIT_NUMERIC": {
        const target = missingKitNumericTargets[0] ?? "";
        const scope = target.endsWith("命座") ? "constellations" : "level_scaling";
        void requestAiDesign(scope);
        return;
      }
      case "REVIEW_DESIGN": {
        document.querySelector<HTMLButtonElement>('[data-product-step="review"]')?.click();
        const authoring = document.querySelector<HTMLDetailsElement>(".combat-authoring-container");
        if (authoring) {
          authoring.open = true;
          authoring.scrollIntoView({behavior: "smooth", block: "start"});
        } else {
          setActivePanel("kit");
        }
        return;
      }
      case "VIEW_FINAL_DESIGN": {
        document.querySelector<HTMLButtonElement>('[data-product-step="review"]')?.click();
        const authoring = document.querySelector<HTMLDetailsElement>(".combat-authoring-container");
        if (authoring) {
          authoring.open = true;
          authoring.scrollIntoView({behavior: "smooth", block: "start"});
        }
        return;
      }
      case "RECOVERY_DETAILS": {
        const history = document.querySelector<HTMLDetailsElement>(".combat-run-history");
        if (history) history.open = true;
        const details = document.querySelector<HTMLDetailsElement>(".combat-run-technical");
        if (details) {
          details.open = true;
          details.scrollIntoView({behavior: "smooth", block: "start"});
        }
        return;
      }
      case "NONE":
        return;
      case "REVIEW_PROPOSAL": {
        const proposal = document.querySelector<HTMLElement>("[data-testid='ai-proposal-preview']");
        if (pendingAiResult && proposal) {
          proposal.scrollIntoView({behavior: "smooth", block: "start"});
          return;
        }
        const nameProposal = document.querySelector<HTMLElement>(".combat-authoring-name-proposal");
        if (nameProposal) {
          nameProposal.scrollIntoView({behavior: "smooth", block: "center"});
          return;
        }
        const authoring = document.querySelector<HTMLDetailsElement>(".combat-authoring-container");
        if (authoring) {
          authoring.open = true;
          authoring.scrollIntoView({behavior: "smooth", block: "start"});
        }
        return;
      }
    }
  };

  const stopGuidedCompletion = () => {
    setGuidedCancelSignal((current) => current + 1);
    setNotice("已请求停止后续补全。当前单项请求完成后会保存结果，并且不会开始下一次模型调用。");
  };

  const professionLabels: Record<string, string> = {assault: "强袭", breaker: "破势", catalyst: "触媒", coordinator: "协击", amplifier: "增幅", guard: "防护", unresolved: "待确定"};
  const pendingScope = pendingAiScope ?? "all";
  const pendingSkillSlot = SLOTS.find((slot) => pendingScope === `skills.${slot.id}`) ?? null;
  const originalPendingSkill = pendingSkillSlot && pendingAiBaseKit ? pendingAiBaseKit.skills[pendingSkillSlot.id] : null;
  const proposedPendingSkill = pendingSkillSlot && pendingAiResult ? pendingAiResult.kit.skills[pendingSkillSlot.id] : null;
  const currentGenerationProgress = currentGenerationRun ? generationProgress(currentGenerationRun.stage_status) : null;
  const currentProviderCalls = currentGenerationRun ? generationProviderCallsUsed(currentGenerationRun.audits) : 0;
  const currentKnownTokens = currentGenerationRun?.audits.reduce((total, audit) => {
    const usage = asRecord(audit.usage);
    const value = asSafeNumber(usage?.total_tokens);
    return value === null ? total : total + value;
  }, 0) ?? 0;
  const authoritativeAuthoringDraftLoaded = Boolean(
    currentGenerationRun
    && authoringWorkflow?.runId === currentGenerationRun.run_id
    && !authoringWorkflow.loading
    && authoringWorkflow.draftRevision !== null,
  );
  const authoringDraftsForSelectedCharacter = authoringDrafts.filter(
    (item) => item.character_id === selectedCharacterId,
  );
  const skillKitDraftsForSelectedCharacter = drafts.filter(
    (item) => item.character_id === selectedCharacterId,
  );
  const selectedSavedDraftValue = selectedAuthoringDraftId
    ? `authoring:${selectedAuthoringDraftId}`
    : draftRecord ? `skillkit:${draftRecord.draft_id}` : "";

  useEffect(() => {
    if (
      !selectedCharacterId
      || authoringDraftListStatus === "loading"
      || busy
      || selectedSavedDraftValue
      || directAuthoringDraft
      || draftRecord
      || draftLoadFailure
    ) return;
    if (new URLSearchParams(window.location.search).get("draft_id")) return;

    const remembered = readLastSavedDraft(selectedCharacterId);
    const rememberedExists = remembered && (remembered.kind === "authoring"
      ? authoringDrafts.some((item) => item.character_id === selectedCharacterId && item.draft_id === remembered.draftId)
      : drafts.some((item) => item.character_id === selectedCharacterId && item.draft_id === remembered.draftId));
    if (remembered && !rememberedExists) {
      return;
    }
    const newestAuthoringDraft = authoringDraftListStatus === "loaded"
      ? authoringDrafts
        .filter((item) => item.character_id === selectedCharacterId)
        .sort((left, right) => right.updated_at.localeCompare(left.updated_at) || right.revision - left.revision)[0]
      : undefined;
    const selection = remembered ?? (newestAuthoringDraft
      ? {kind: "authoring" as const, draftId: newestAuthoringDraft.draft_id}
      : null);
    if (!selection) return;

    const restoreKey = `${selectedCharacterId}:${selection.kind}:${selection.draftId}`;
    if (draftAutoRestoreRef.current === restoreKey) return;
    draftAutoRestoreRef.current = restoreKey;
    const restore = selection.kind === "authoring"
      ? openAuthoringDraft(selection.draftId, selectedCharacterId)
      : openDraft(selection.draftId);
    void restore.finally(() => {
      if (draftAutoRestoreRef.current === restoreKey) draftAutoRestoreRef.current = null;
    });
  }, [
    authoringDraftListStatus,
    authoringDrafts,
    busy,
    drafts,
    directAuthoringDraft,
    draftLoadFailure,
    draftRecord,
    openAuthoringDraft,
    openDraft,
    selectedCharacterId,
    selectedSavedDraftValue,
  ]);

  const retryDraftLoad = useCallback(() => {
    if (!draftLoadFailure) return;
    if (draftLoadFailure.kind === "authoring") {
      void openAuthoringDraft(draftLoadFailure.draftId, draftLoadFailure.characterId);
    } else {
      void openDraft(draftLoadFailure.draftId);
    }
  }, [draftLoadFailure, openAuthoringDraft, openDraft]);

  const authoringRunUnavailable = Boolean(directAuthoringDraft && !currentGenerationRun);
  const showLegacyKitViews = !directAuthoringDraft && !productWorkflowRun && !authoritativeAuthoringDraftLoaded;
  let currentWorkStatus: string;
  if (generationActive) {
    if (productWorkflowRun) {
      currentWorkStatus = currentGenerationRun?.current_stage === "core_concept"
        ? "正在构思角色核心玩法"
        : "正在生成普通攻击、被动、E、Q 与 Support";
    } else {
      currentWorkStatus = `正在${currentGenerationProgress?.currentLabel ?? "完成角色设计"}`;
    }
  } else if (guidedProgress?.status === "RUNNING") {
    currentWorkStatus = guidedProgress.currentStep;
  } else if (guidedProgress?.status === "WAITING_REVIEW") {
    currentWorkStatus = guidedProgress.resultMessage ?? "AI 提案等待审核";
  } else if (guidedProgress?.status === "CANCELLED") {
    currentWorkStatus = "已停止后续请求；已保存内容仍可审核";
  } else if (guidedProgress?.status === "PARTIAL") {
    currentWorkStatus = guidedProgress.resultMessage ?? "部分完成，已保存成果；可以继续设计";
  } else if (authoringWorkflow && !authoringWorkflow.loading) {
    if (authoringWorkflow.finalized) currentWorkStatus = "创作设计已定稿；机制验证状态仍单独展示";
    else if (
      authoringWorkflow.proposalPending
      && authoringWorkflow.needsNumeric
      && !authoringWorkflow.hasPendingNumericProposal
      && !authoringWorkflow.missingCoreConcept
      && authoringWorkflow.missingSkills.length === 0
      && !authoringWorkflow.needsConstellations
    ) currentWorkStatus = `有其他提案待审；数值生成使用已保存修订 ${authoringWorkflow.draftRevision ?? "当前"}`;
    else if (authoringWorkflow.proposalPending) currentWorkStatus = "有提案等待审核";
    else if (authoringWorkflow.missingSkills.length > 0) currentWorkStatus = `当前草稿仍缺 ${authoringWorkflow.missingSkills.length} 项必需技能`;
    else if (authoringWorkflow.missingCoreConcept) currentWorkStatus = "技能已保存；核心玩法构思尚未恢复";
    else if (authoringWorkflow.needsConstellations) currentWorkStatus = "技能机制已保存；下一步设计 C1–C6 命座";
    else if (authoringWorkflow.needsNumeric) currentWorkStatus = "技能和命座已保存；下一步设计数值";
    else currentWorkStatus = "当前作品完整，可以进入审核定稿";
  } else if (directAuthoringDraft) {
    currentWorkStatus = `已恢复原创作草稿 · 修订 ${directAuthoringDraft.revision}`;
  } else if (productWorkflowRun) {
    currentWorkStatus = "正在读取当前已保存作品";
  } else if (currentGenerationRun?.status === "CANCELLED") {
    currentWorkStatus = "已停止后续步骤，已完成内容保留";
  } else if (currentGenerationRun?.status === "FAILED" || currentGenerationRun?.status === "INTERRUPTED_UNKNOWN") {
    currentWorkStatus = currentGenerationRun.core_proposal || currentGenerationRun.skill_proposal || currentGenerationRun.numeric_proposal
      ? "部分完成，已有内容已保留"
      : "当前操作失败，正在显示恢复信息";
  } else if (authoringWorkflow?.loading) {
    currentWorkStatus = "正在读取已保存草稿";
  } else if (kit && missingSkillSlots.length > 0) {
    currentWorkStatus = `${5 - missingSkillSlots.filter(({id}) => id !== "r").length}/5 个必需技能已生成`;
  } else {
    currentWorkStatus = "初稿已就绪，可审核与修改";
  }
  const needsDesignBrief = ["START_SKILL_DESIGN", "CONTINUE_SKILLKIT", "CONTINUE_SKILLKIT_NUMERIC"].includes(guidedAction.kind);
  const changedCreativeBrief = Boolean(
    currentGenerationRun
    && aiBrief.trim()
    && aiBrief.trim() !== (currentGenerationRun.brief ?? "").trim(),
  );
  const showCreativeGenerationAction = Boolean(!authoringRunUnavailable && kit && (!currentGenerationRun || (!generationActive && changedCreativeBrief)));
  const sidebarOwnsInitialGeneration = !directAuthoringDraft && !currentGenerationRun && guidedAction.kind === "START_SKILL_DESIGN";
  const authoringPlanSteps = (authoringWorkflow?.missingSkills.length ?? 0)
    + Number(Boolean(authoringWorkflow?.needsConstellations))
    + Number(Boolean(authoringWorkflow?.needsNumeric));
  const authoringPlanCalls = (authoringWorkflow?.missingSkills.length ?? 0) * 2
    + Number(Boolean(authoringWorkflow?.needsConstellations))
    + Number(Boolean(authoringWorkflow?.needsNumeric));
  let currentTaskProgress: string | null = null;
  if (guidedProgress) {
    currentTaskProgress = guidedProgress.status === "WAITING_REVIEW"
      ? `已生成 ${Math.min(guidedProgress.totalSteps, guidedProgress.completedSteps.length + 1)}/${guidedProgress.totalSteps} 项 · 等待接受 · 调用 ${guidedProgress.callsUsed}/${guidedProgress.maxCalls} 次`
      : `已完成 ${guidedProgress.completedSteps.length}/${guidedProgress.totalSteps} 项 · 调用 ${guidedProgress.callsUsed}/${guidedProgress.maxCalls} 次`;
  } else if (authoringWorkflow && !authoringWorkflow.loading) {
    if (authoringWorkflow.proposalPending) currentTaskProgress = "提案已保存待审核 · 不会自动发起新调用";
    else if (authoringWorkflow.missingCoreConcept) currentTaskProgress = "核心玩法构思尚未恢复";
    else if (authoringWorkflow.finalized) currentTaskProgress = `创作定稿已保存 · 修订 ${authoringWorkflow.draftRevision ?? "未知"}`;
    else if (authoringPlanSteps > 0) currentTaskProgress = `待完成 ${authoringPlanSteps} 项 · 当前操作最多调用 ${authoringPlanCalls} 次`;
    else currentTaskProgress = `当前作品修订 ${authoringWorkflow.draftRevision ?? "未知"} 完整 · 可审核定稿`;
  } else if (currentGenerationRun) {
    if (productWorkflowRun) {
      currentTaskProgress = generationActive
        ? `当前生成阶段：${generationStageLabel(currentGenerationRun.current_stage)} · 调用 ${currentProviderCalls}/${currentGenerationRun.max_provider_calls} 次`
        : "当前状态依据已保存的创作草稿读取";
    } else {
      currentTaskProgress = `已完成 ${currentGenerationProgress?.completed ?? 0}/${currentGenerationProgress?.total ?? 6} 步 · 调用 ${currentProviderCalls}/${currentGenerationRun.max_provider_calls} 次 · ${currentKnownTokens > 0 ? `${currentKnownTokens} tokens` : "用量未知"}`;
    }
  }
  const generationRunPanel = currentGenerationRun && <GenerationRunPanel
    run={currentGenerationRun}
    historyOnly={productWorkflowRun}
    busy={busy}
    onReplay={() => void replayFailedStage()}
    onResume={() => void resumeGeneration()}
    onDeleteArtifact={() => void deleteNumericDiagnosticArtifact()}
    onRefresh={() => void refreshGenerationStatus()}
    providerReady={providerReady}
    guidedCompletionRequest={guidedCompletionRequest}
    guidedCancelSignal={guidedCancelSignal}
    onStartNumericGeneration={(redesignExisting) => startGuidedCompletion("numbers", redesignExisting)}
    onWorkflowSnapshot={reportAuthoringWorkflow}
    onCompletionProgress={reportGuidedProgress}
    onRunRefresh={refreshGenerationRun}
    currentDraftValidation={authoringWorkflow?.validation ?? null}
    onRepairApplied={(run) => {
      setGenerationRun(run);
      setNotice(run.current_stage === "compile"
        ? "数值修复已应用；现在只运行确定性结构检查，不会调用模型。"
        : "技能修复已应用；数值与命座尚未开始。页面上方会显示下一步和调用预算。");
    }}
  />;

  return (
    <main ref={legacyReviewRootRef} className="combat-designer-shell" onClickCapture={(event) => {
      if ((event.target as HTMLElement).closest('[role="tablist"][aria-label="战斗技能设计工作台"] button')) cancelLegacyReview();
    }}>
      <header className="combat-designer-header">
        <div className="combat-header-identity">
          <p className="section-label">Combat Designer</p>
          <h1 aria-label="战斗技能设计台">战斗技能设计</h1>
          {kit || directAuthoringDraft
            ? <div className="combat-current-draft">
              <strong>{directAuthoringDraft?.draft.character_name || kit?.display_name || "角色创作"}</strong>
              <span>{directAuthoringDraft
                ? `创作草稿 · 修订 ${authoringWorkflow && !authoringWorkflow.loading ? authoringWorkflow.draftRevision ?? directAuthoringDraft.revision : directAuthoringDraft.revision} · ${directAuthoringDraft.draft_id}`
                : authoringWorkflow && !authoringWorkflow.loading
                  ? `创作草稿 · 修订 ${authoringWorkflow.draftRevision ?? "未知"}`
                  : draftRecord
                    ? `${draftRecord.canon_publication_status === "RUNTIME_KIT_WRITTEN" ? "Runtime 已验证 · 已写回 Canon" : "本地草稿"} · 修订 ${draftRecord.revision}`
                    : authoringDraftListError
                      ? "草稿列表读取失败"
                      : authoringDraftListStatus === "loading"
                        ? "正在读取已保存草稿"
                        : authoringDraftsForSelectedCharacter.length > 0
                          ? `${authoringDraftsForSelectedCharacter.length} 份创作草稿可打开`
                          : kit?.source_world === "local_canon" ? "世界观角色 · 尚未保存设计草稿" : "本地角色草稿"}</span>
            </div>
            : <p>选择角色或新建草稿，开始设计技能组。</p>}
        </div>
        <div className="combat-designer-header-actions">
          <span className="combat-save-state" data-status={saveState === "failed" || saveState === "conflict" ? "error" : saveState === "saving" ? "saving" : hasEdits ? "dirty" : "saved"}>{saveStateLabel}</span>
          <button className="button-secondary" disabled={loading || busy} onClick={() => void newDraft()}>新建角色草稿</button>
          {kit && <button className="button-secondary" type="button" aria-expanded={inspectorOpen} aria-controls="combat-design-inspector" onClick={() => setInspectorOpen(true)}>设计详情</button>}
          {kit && <button className="button-secondary" type="button" onClick={() => setPdfExportOpen(true)}>导出 PDF</button>}
          <button className="button-secondary" disabled={!kit || busy || !hasEdits || hasInvalidEditor} onClick={() => void saveDraft()}>{saveState === "saving" ? "正在保存…" : draftRecord ? "保存草稿" : "保存为草稿"}</button>
        </div>
      </header>
      <section className={`combat-current-task${productWorkflowRun ? " combat-workbench-next-action" : ""}`} aria-label={productWorkflowRun ? "工作台下一步" : "当前任务"} data-next-action={guidedAction.kind} data-status={generationActive || guidedProgress?.status === "RUNNING" ? "running" : authoringWorkflow && !authoringWorkflow.loading ? authoringWorkflow.needsNumeric || authoringWorkflow.validation?.status === "INCOMPLETE" ? "partial" : "ready" : productWorkflowRun ? "ready" : currentGenerationRun?.status === "FAILED" ? "partial" : "ready"}>
        <div className="combat-current-task-heading">
          <div>
            <p className="section-label">{productWorkflowRun ? "工作台下一步" : "当前任务"}</p>
            <h2>{productWorkflowRun ? "按当前作品状态继续" : kit?.display_name ?? "角色创作"}</h2>
            <p role="status">{currentWorkStatus}</p>
          </div>
          <div className="combat-current-task-meta">
            <span>草稿：{saveStateLabel}</span>
            <span>{authoringWorkflow && !authoringWorkflow.loading
              ? authoringWorkflow.finalized
                ? "作品已定稿"
                : authoringWorkflow.missingSkills.length > 0
                  ? `待补全 ${authoringWorkflow.missingSkills.length} 项技能`
                  : authoringWorkflow.needsConstellations
                    ? "六命座待设计"
                    : authoringWorkflow.needsNumeric ? "数值待设计" : "设计已齐，可审核定稿"
              : kit ? `${5 - missingSkillSlots.filter(({id}) => id !== "r").length}/5 个必需技能已生成` : "尚未选择草稿"}</span>
          </div>
        </div>
        {currentTaskProgress && <div className="combat-current-task-progress" aria-label="生成进度">
          <span>{currentTaskProgress}</span>
          {guidedProgress && guidedProgress.completedSteps.length > 0
            ? <small>已保存：{guidedProgress.completedSteps.join("、")}</small>
            : currentGenerationRun && currentGenerationProgress && <small>已完成：{currentGenerationProgress.completedLabels.join("、") || "正在准备"} · 当前：{currentGenerationProgress.currentLabel}</small>}
          {guidedProgress && <small>下一步：{guidedProgress.nextStep}</small>}
          {!guidedProgress && generationActive && currentGenerationProgress && <small>下一步：{currentGenerationProgress.nextLabel}</small>}
        </div>}
        <div className="combat-current-task-actions">
          {!sidebarOwnsInitialGeneration && !authoringRunUnavailable && <button className="button-primary" type="button" disabled={guidedAction.disabled} onClick={runNextGuidedAction}>{guidedAction.label}</button>}
          {generationActive && <button className="button-secondary" type="button" disabled={currentGenerationRun?.cancel_requested} onClick={() => void cancelGeneration()}>{currentGenerationRun?.cancel_requested ? "已请求停止后续步骤" : "停止后续生成"}</button>}
          {guidedProgress?.status === "RUNNING" && <button className="button-secondary" type="button" disabled={guidedCancelSignal > 0} onClick={stopGuidedCompletion}>{guidedCancelSignal > 0 ? "当前步骤结束后停止" : "停止后续补全"}</button>}
          {providerSettings && <span className="combat-current-provider">{providerSettings.provider} / {providerSettings.model}</span>}
          {needsDesignBrief && !sidebarOwnsInitialGeneration && !providerReady && <a href="/studio/settings">检查模型配置</a>}
        </div>
        <p className="combat-current-task-guidance">{guidedAction.description}</p>
        {creativeContextStatus
          ? <CharacterCreativeContextNotice status={creativeContextStatus} context={characterContext} />
          : kit?.source_world === "new_character"
            ? <p className="combat-current-task-guidance" role="status">新角色没有正式人物档案；AI 使用当前需求和草稿，缺失的人设不会被编造或写入 Canon。</p>
            : null}
          {authoringWorkflow?.hasUnrecoverableNumericProposal && !authoringWorkflow.proposalPending && <p className="combat-current-task-guidance" role="status">历史记录显示上次数值调用成功，但旧记录没有保存提案正文，无法恢复。系统没有自动重调；重新生成前会说明 1 次调用并要求授权。</p>}
          {authoringWorkflow?.hasUnappliedProposal && !authoringWorkflow.hasUnrecoverableNumericProposal && !authoringWorkflow.proposalPending && <p className="combat-current-task-guidance">上次有提案未保存，或调用结果未知；系统不会自动重调。再次生成前会要求明确授权。</p>}
      </section>
      {error && <div className="combat-feedback combat-feedback-error notice error" role="alert">
        <span>{error}</span>
        {draftLoadFailure && <button className="button-secondary" type="button" disabled={busy} onClick={retryDraftLoad}>重试加载草稿</button>}
      </div>}
      {aiFailure && error === aiFailure.message && <CombatAiFailureDetails error={aiFailure} />}
      {creativeBriefStorageUnavailable && <div className="combat-feedback" role="status">无法读取本机保存的设计要求；系统会尝试从已保存创作草稿恢复。</div>}
      {notice && <div className="combat-feedback" role="status">{notice}</div>}
      {hasInvalidEditor && <div className="combat-feedback combat-feedback-error notice error" role="alert">有结构内容格式错误。修正后才能保存草稿。</div>}
      <div className={`combat-designer-layout${productWorkflowRun && authoritativeAuthoringDraftLoaded ? " combat-workbench-focused" : ""}`}>
        <aside className="combat-designer-sidebar">
          <section className="combat-library-panel" aria-label="角色与草稿">
            <p className="section-label">角色与草稿</p>
            <label className="skill-field"><span>世界观角色</span><select aria-label="选择世界观角色" value={rosterItems.some((item) => item.character_id === selectedCharacterId) ? selectedCharacterId : ""} onChange={(event) => {
              const characterId = event.target.value;
              if (!characterId) return;
              replaceAuthoringDraftQuery(null);
              authoringDraftLoadRef.current = null;
              setSelectedAuthoringDraftId("");
              setDirectAuthoringDraft(null);
              const staleSelection = missingRememberedDraftSelection(characterId, drafts, authoringDrafts);
              setStaleRememberedDraft(staleSelection ? {characterId, selection: staleSelection} : null);
              void loadCharacter(characterId);
            }}><option value="">选择角色</option>{rosterItems.map((item) => <option key={item.character_id} value={item.character_id}>{item.display_name} · {professionLabels[item.combat_identity.combat_profession] ?? item.combat_identity.combat_profession}</option>)}</select></label>
            <label className="skill-field"><span>已保存草稿</span><select id="combat-saved-draft-picker" aria-label="打开已保存的战斗设计草稿" value={selectedSavedDraftValue} onChange={(event) => {
              const [kind, draftId] = event.target.value.split(":", 2);
              if (kind === "authoring" && draftId) void openAuthoringDraft(draftId);
              else if (kind === "skillkit" && draftId) void openDraft(draftId);
            }}>
              <option value="">{authoringDraftListStatus === "loading" ? "正在读取草稿…" : authoringDraftListError ? "草稿列表读取失败" : "选择草稿"}</option>
              {skillKitDraftsForSelectedCharacter.map((item) => <option key={`skillkit:${item.draft_id}`} value={`skillkit:${item.draft_id}`}>{item.kit.display_name} · SkillKit · {item.review_state} · r{item.revision}</option>)}
              {authoringDraftsForSelectedCharacter.map((item) => <option key={`authoring:${item.draft_id}`} value={`authoring:${item.draft_id}`}>{item.character_name || "未命名角色"} · 创作草稿 · r{item.revision}</option>)}
            </select></label>
            {authoringDraftListError && <div className="error-text" role="alert">
              <p>已保存草稿列表读取失败：{authoringDraftListError}</p>
              <button className="button-secondary" type="button" disabled={authoringDraftListStatus === "loading"} onClick={() => void retryDraftList()}>重试读取草稿列表</button>
              {kit?.source_world === "local_canon" && <p>当前显示的是正式 Canon 起始资料，不是已保存创作草稿。</p>}
            </div>}
            {staleRememberedDraft?.characterId === selectedCharacterId && <p className="context-notice" role="status">
              上次记住的{staleRememberedDraft.selection.kind === "authoring" ? "创作草稿" : "SkillKit 草稿"}不在当前角色的已保存列表中（{staleRememberedDraft.selection.draftId}）。选择记录已保留；请从上方列表选择，或检查后端连接。
            </p>}
            {authoringDraftListStatus === "loaded"
              && selectedCharacterId
              && !draftLoadFailure
              && staleRememberedDraft?.characterId !== selectedCharacterId
              && skillKitDraftsForSelectedCharacter.length === 0
              && authoringDraftsForSelectedCharacter.length === 0
              && <p role="status">该角色目前没有已保存设计草稿。</p>}
          </section>
          <section className="combat-ai-card combat-creative-brief-card" aria-label="AI 创作工作台">
            <header className="combat-ai-heading"><div><p className="section-label">AI 创作工作台</p><h2>角色战斗设计要求</h2></div></header>
            <label className="combat-ai-brief-label"><span>告诉 AI 你希望如何设计</span><textarea id="combat-ai-brief" aria-label="角色战斗设计要求" rows={6} maxLength={12000} value={aiBrief} disabled={!kit || authoringRunUnavailable || generationActive || (busy && pendingAiScope === "all")} onChange={(event) => {
              const value = event.target.value;
              setAiBrief(value);
              try {
                if (selectedCharacterId) {
                  window.localStorage.setItem(creativeBriefStorageKey(selectedCharacterId), value);
                  window.dispatchEvent(new Event(CREATIVE_BRIEF_STORAGE_CHANGE_EVENT));
                }
              } catch {
                setError("浏览器暂时无法保存这条设计要求；生成后仍会随创作任务保存。请保持页面打开直到任务接受。");
              }
            }} onBlur={() => saveCreativeBriefOnBlur(aiBrief)} placeholder="描述你希望这个角色具备的战斗定位、强度、玩法、队伍配合和技能风格。AI 将结合现有角色档案及战斗规则进行设计。" />
            </label>
            <small className="combat-creative-brief-help">支持长篇自然语言，可换行并滚动编辑。{aiBrief.length}/12000</small>
            <div className="combat-provider-status" role="status" data-testid="combat-creative-brief-provider-status">
              <strong>当前模型</strong>
              <span>{providerSettingsError
                ? providerSettingsError
                : !providerSettings
                  ? "正在读取模型配置…"
                  : providerReady
                    ? `${providerSettings.provider} / ${providerSettings.model}`
                    : "未配置可用的真实模型"}</span>
              <a href="/studio/settings">模型 / API 设置</a>
            </div>
            {showCreativeGenerationAction && <button className="button-primary combat-ai-submit" type="button" disabled={!aiBrief.trim() || busy || generationActive || !providerReady} onClick={() => void requestAiDesign("all", false, true)}>
              {currentGenerationRun ? "按新要求重新生成技能" : "AI 生成技能"}
            </button>}
            {authoringRunUnavailable && <p role="status">已按稳定草稿 ID 恢复作品。关联任务记录不可用；可手动编辑并保存本草稿，系统不会另建任务或草稿。</p>}
            <p className="combat-creative-brief-status" role="status">{directAuthoringDraft
              ? `当前打开原创作草稿 · 修订 ${authoringWorkflow && !authoringWorkflow.loading ? authoringWorkflow.draftRevision ?? directAuthoringDraft.revision : directAuthoringDraft.revision}`
              : generationActive
              ? `正在生成：${generationStageLabel(currentGenerationRun?.current_stage ?? "core_concept")}`
              : authoringWorkflow && currentGenerationRun && authoringWorkflow.runId === currentGenerationRun.run_id && authoringWorkflow.hasDraft
                ? `创作草稿已自动保存 · 修订 ${authoringWorkflow.draftRevision ?? "未知"}`
                : currentGenerationRun
                  ? "当前设计已保存；修改要求后可生成新的技能提案。"
                  : "首次生成将创建并自动保存该角色的 Authoring Draft。"}</p>
            {!providerReady && <small className="error-text">{providerSettingsError ?? (providerSettings ? "没有可用的模型配置；请先完成模型设置。" : "正在读取模型配置；配置确认前不能生成。")}</small>}
          </section>
          {!authoringRunUnavailable && !productWorkflowRun && hasAnyDefinedKitSkill && <details className="combat-ai-card combat-ai-advanced" id="combat-ai-creation" aria-label="高级 AI 操作">
            <summary>高级 AI 操作</summary>
            <div className="combat-ai-advanced-body">
            <header className="combat-ai-heading"><div><p className="section-label">高级入口</p><h2>局部修改与完整重提案</h2></div></header>
            <div className="combat-ai-mode-switch" role="group" aria-label="AI 创作方式">
              <button type="button" aria-pressed={aiMode === "full"} onClick={() => {setAiMode("full"); setAiScope("all");}}>生成技能初稿</button>
              <button type="button" aria-pressed={aiMode === "continue"} onClick={() => setAiMode("continue")}>继续补全</button>
              <button type="button" aria-pressed={aiMode === "scoped"} onClick={() => {setAiMode("scoped"); if (aiScope === "all") setAiScope(`skills.${activeSkill}`);}}>局部修改</button>
            </div>
            {aiMode === "continue" && <p className="combat-ai-hint">只补全待设计内容；现有技能和已配置的 R 不会作为缺失项。</p>}
            {aiMode === "continue" && missingSkillSlots.length === 0 && <p className="combat-ai-empty">没有待补全技能。R 未配置属于合法状态。</p>}
            <div className="combat-provider-status" role="status" data-testid="combat-provider-status">
              <strong>当前模型</strong>
              <span>{providerSettingsError
                ? providerSettingsError
                : !providerSettings
                  ? "正在读取模型配置…"
                  : providerReady
                    ? `${providerSettings.provider} / ${providerSettings.model}`
                    : "未配置可用的真实模型"}</span>
              <a href="/studio/settings">模型 / API 设置</a>
            </div>
            <label className="skill-field combat-ai-scope-field"><span>{aiMode === "continue" ? "待补全内容" : "AI 修改范围"}</span><select aria-label="AI 修改范围" value={aiMode === "continue" ? selectedContinueScope : aiScope} disabled={aiMode === "continue" && missingSkillSlots.length === 0} onChange={(event) => {
              if (aiMode === "continue") setContinueScope(event.target.value);
              else {
                setAiScope(event.target.value);
                setAiMode(event.target.value === "all" ? "full" : "scoped");
              }
            }}>
              {aiMode === "continue"
                ? missingSkillSlots.length > 0
                  ? missingSkillSlots.map((slot) => <option key={slot.id} value={`skills.${slot.id}`}>{slot.label} · 待补全</option>)
                  : <option value="">当前没有待补全技能</option>
                : <>
                  {aiMode === "full" && <option value="all">完整技能组</option>}
                  {SLOTS.map((slot) => <option key={slot.id} value={`skills.${slot.id}`}>{slot.label}</option>)}
                  <option value="constellations">六命座</option>
                  <option value="level_scaling">成长曲线</option>
                  <option value="team_synergy">队伍协同</option>
                </>}
            </select></label>
            <button className="button-secondary combat-ai-submit" disabled={!kit || !aiBrief.trim() || busy || generationActive || !providerReady || (aiMode === "continue" && missingSkillSlots.length === 0)} onClick={() => void requestAiDesign(undefined, false, aiMode === "full")}>
              {busy ? "AI 处理中…" : aiMode === "full" ? "生成技能初稿" : aiMode === "continue" ? `补全${scopeLabel(requestedAiScope)}` : `修改${scopeLabel(requestedAiScope)}`}
            </button>
            {!providerReady && <small className="error-text">{providerSettingsError ?? (providerSettings ? "没有可用的真实模型配置；请先完成模型设置。系统不会改用 Mock。" : "正在读取模型配置；配置确认前不能生成。")}</small>}
            <details className="combat-ai-cost-details"><summary>模型调用与费用说明</summary>
              {aiMode === "full"
                ? <p>技能初稿最多 4 次模型调用：核心玩法与技能各一次提案及一次有界纠错。命座与数值会在后续分别授权。</p>
                : <p>单项技能最多 2 次调用（提案及一次有界自动纠错）；其他局部范围最多 1 次。实际费用按 Provider 用量结算。</p>}
              <p>提案只会在你接受后应用；局部提案仅更新所选范围。保存草稿不会写入正式世界观。</p>
              {aiResult?.provider_audit && <p>最近调用：{aiResult.provider_audit.provider} / {aiResult.provider_audit.model} · {aiResult.provider_audit.usage?.total_tokens ?? "用量未知"} tokens</p>}
            </details>
            </div>
          </details>}
        </aside>
        <section className="combat-designer-main">
          {!kit && !directAuthoringDraft ? <div className="empty-state"><strong>{loading ? "正在读取角色与草稿…" : "选择一个角色或新建草稿"}</strong></div> : <>
            {productWorkflowRun && currentGenerationRun && <AuthoringDraftPanel
              key={`${currentGenerationRun.run_id}:${directAuthoringDraft?.draft_id ?? ""}`}
              run={currentGenerationRun}
              initialDraftRecord={directAuthoringDraft}
              repairRequest={null}
              focusTarget={null}
              onRepairEvent={() => {}}
              onDraftStatus={(_status, message) => setNotice(message)}
              providerReady={providerReady}
              guidedCompletionRequest={guidedCompletionRequest}
              guidedCancelSignal={guidedCancelSignal}
              onStartNumericGeneration={(redesignExisting) => startGuidedCompletion("numbers", redesignExisting)}
              onWorkflowSnapshot={reportAuthoringWorkflow}
              onCompletionProgress={reportGuidedProgress}
              onRunRefresh={refreshGenerationRun}
              onOpenRuntimeDraft={(runtimeDraftId) => { void openDraft(runtimeDraftId); }}
            />}
            {directAuthoringDraft && (!productWorkflowRun || !currentGenerationRun) && <SavedAuthoringDraftEditor
              key={directAuthoringDraft.draft_id}
              record={directAuthoringDraft}
              onOpenRuntimeDraft={(runtimeDraftId) => { void openDraft(runtimeDraftId); }}
              onSaved={(saved) => {
                setDirectAuthoringDraft(saved);
                void refreshDrafts().catch((caught) => {
                  setNotice(safeMessage(caught, "草稿已保存，但列表刷新失败。"));
                });
              }}
            />}
            {productWorkflowRun && generationRunPanel
              ? <details className="combat-authoring-advanced combat-workbench-history" aria-label="高级信息">
                <summary>高级信息</summary>
                {generationRunPanel}
              </details>
              : !productWorkflowRun && generationRunPanel}
            <AIReviewFeedback feedback={legacyReviewFeedback} source="legacy-design" />
            {pendingAiResult && <section className="field-card full combat-ai-proposal" data-ai-review-key={legacyReviewKey} aria-label="AI 提案预览" data-testid="ai-proposal-preview">
              <div>
                <p className="section-label">AI 提案</p>
                <strong role="heading" aria-level={2} tabIndex={-1} data-ai-review-heading>{pendingScope === "all" ? `${pendingAiResult.kit.display_name} · 完整技能组` : `${scopeLabel(pendingScope)}提案`}</strong>
              </div>
              {pendingScope === "all" && <div className="combat-proposal-skills">
                {SLOTS.map((slot) => {
                  const skill = pendingAiResult.kit.skills[slot.id];
                  const mechanicCount = skill.effects.length + skill.resource_rules.length + skill.state_transitions.length
                    + Object.values(skill.modes).reduce((total, mode) => total + mode.effects.length + mode.resource_rules.length + mode.state_transitions.length, 0);
                  return <article key={slot.id}>
                    <strong>{slot.label} · {skill.status === "DEFINED" ? skill.name : skill.status === "NO_SKILL" ? "不配置" : "待设计"}</strong>
                    <p>{skill.description || "无描述"}</p>
                    <small>机制：{mechanicCount} 项 · 冷却：{skill.cooldown_seconds ?? "无"} 秒 · 充能：{skill.charges ?? "无"}</small>
                  </article>;
                })}
              </div>}
              {pendingSkillSlot && originalPendingSkill && proposedPendingSkill && <div className="combat-ai-scope-diff" aria-label={`${pendingSkillSlot.label}修改前后对比`}>
                <article><span>当前内容</span><h3>{originalPendingSkill.name || "待补全"}</h3><p>{originalPendingSkill.description || "当前没有技能描述。"}</p></article>
                <article><span>AI 新提案</span><h3>{proposedPendingSkill.name || "待补全"}</h3><p>{proposedPendingSkill.description || "提案没有提供技能描述。"}</p></article>
                <p>接受后只更新 {pendingSkillSlot.label}；其它技能和当前无关修改会保留。</p>
              </div>}
              {pendingScope !== "all" && !pendingSkillSlot && <div className="combat-ai-scope-diff" aria-label="设计范围修改前后对比">
                <article><span>当前内容</span><pre className="combat-json-readonly">{JSON.stringify(pendingAiBaseKit ? scopedKitValue(pendingAiBaseKit, pendingScope) : null, null, 2)}</pre></article>
                <article><span>AI 新提案</span><pre className="combat-json-readonly">{JSON.stringify(scopedKitValue(pendingAiResult.kit, pendingScope), null, 2)}</pre></article>
                <p>接受后只更新 {scopeLabel(pendingScope)}；其它设计内容保持不变。</p>
              </div>}
              {pendingScope === "all" && <details className="combat-proposal-details">
                <summary>查看完整结构化提案（含机制、成长、队伍循环和命座）</summary>
                <pre className="combat-proposal-json">{JSON.stringify(pendingAiResult.kit, null, 2)}</pre>
              </details>}
              <div className="combat-proposal-actions">
                <button className="button-primary" disabled={busy} onClick={() => void applyPendingAiResult()}>{pendingScope === "all" ? "接受并保存完整提案" : `接受并保存${scopeLabel(pendingScope)}`}</button>
                <button className="button-secondary" disabled={busy} onClick={discardPendingAiResult}>丢弃提案</button>
                <small>{pendingScope === "all" ? "接受即覆盖并保存整个工作草稿，随后自动运行结构校验；不会写入正式世界观。" : "接受即替换并保存所选范围，随后自动运行结构校验；其他内容保持不变。"}</small>
              </div>
            </section>}
            {kit && showLegacyKitViews && <>
            <div className="tabs" role="tablist" aria-label="战斗技能设计工作台">{PANELS.map((panel) => <button key={panel.id} className="tab" role="tab" aria-selected={activePanel === panel.id} onClick={() => setActivePanel(panel.id)}>{panel.label}</button>)}</div>
            {activePanel === "kit" && <KitPanel
              kit={kit}
              context={characterContext}
              updateKit={updateKit}
              baseline={baselineKit}
              onEditSkill={(slot) => {setActiveSkill(slot); setActivePanel("skills");}}
              onAskAi={(slot) => {
                setActiveSkill(slot);
                setActivePanel("skills");
                setAiMode("scoped");
                setAiScope(`skills.${slot}`);
                setNotice(`已选择 ${SLOTS.find((item) => item.id === slot)?.label ?? "技能"} 作为 AI 修改范围。其它技能不会被替换。`);
                window.requestAnimationFrame(() => document.getElementById("combat-ai-brief")?.focus({preventScroll: true}));
              }}
            />}
            {activePanel === "skills" && <SkillPanel kit={kit} activeSkill={activeSkill} setActiveSkill={setActiveSkill} updateKit={updateKit} onEditorValidityChange={updateEditorValidity} />}
            {activePanel === "growth" && <GrowthPanel kit={kit} activeSkill={activeSkill} setActiveSkill={setActiveSkill} updateKit={updateKit} onEditorValidityChange={updateEditorValidity} />}
            {activePanel === "logic" && <LogicPanel kit={kit} activeSkill={activeSkill} setActiveSkill={setActiveSkill} updateKit={updateKit} onEditorValidityChange={updateEditorValidity} />}
            {activePanel === "simulation" && <SimulationPanel roster={roster} teamCharacterIds={teamCharacterIds} setTeamCharacterIds={setTeamCharacterIds} kit={kit} eventsJson={eventsJson} setEventsJson={setEventsJson} teamRulesJson={teamRulesJson} setTeamRulesJson={setTeamRulesJson} initialMeter={initialMeter} setInitialMeter={setInitialMeter} simulation={simulation} busy={busy} runSimulation={runSimulation} />}
            {activePanel === "evaluation" && <EvaluationPanel kit={kit} evaluation={evaluation} busy={busy} onEvaluate={() => void evaluate()} draft={draftRecord} hasUnsavedChanges={hasEdits || hasInvalidEditor} onPersistReview={() => void persistReview()} onPreview={() => void previewWriteback()} preview={writebackPreview} confirmed={writebackConfirmed} setConfirmed={setWritebackConfirmed} onWriteback={() => void confirmWriteback()} />}
            </>}
          </>}
        </section>
      </div>
      {inspectorOpen && kit && <div className="combat-inspector-backdrop">
        <button className="combat-inspector-scrim" type="button" aria-label="关闭设计详情" onClick={() => setInspectorOpen(false)} />
        <aside className="combat-inspector-drawer" id="combat-design-inspector" aria-label="设计详情">
          <header><div><p className="section-label">辅助信息</p><h2>设计详情</h2></div><button className="button-secondary" type="button" onClick={() => setInspectorOpen(false)}>关闭</button></header>
          <section className="combat-inspector-section"><h3>当前角色</h3><strong>{kit.display_name}</strong><p>{identityDisplay("element", kit.combat_identity.element)} · {identityDisplay("combat_profession", kit.combat_identity.combat_profession)} · {identityDisplay("team_role", kit.combat_identity.team_role)}</p><small>{kit.character_id}</small><small>{kit.source_world === "local_canon" ? `世界观版本 ${kit.source_fingerprint.slice(0, 12)}` : "本地新角色草稿"}</small></section>
          <section className="combat-inspector-section"><h3>草稿状态</h3><p>{draftRecord ? `修订 ${draftRecord.revision} · ${draftRecord.review_state === "VALIDATED" ? "待人工确认" : "待审核"}` : kit.source_world === "local_canon" ? "尚未保存设计草稿" : "本地角色草稿"}</p><p>{hasEdits ? "存在未保存修改" : draftRecord ? "当前修改已保存" : "尚未保存"}</p></section>
          <section className="combat-inspector-section"><h3>机制验证</h3><p>{kit.validation_metadata.mechanism_verification ? String(asRecord(kit.validation_metadata.mechanism_verification)?.status ?? "状态未知") : "未运行"}</p>{evaluation && <p>{evaluation.summary}</p>}</section>
          {draftRecord?.review?.findings && <section className="combat-inspector-section"><h3>设计评估</h3><p>{draftRecord.review.findings.length} 项发现</p><ul>{draftRecord.review.findings.slice(0, 8).map((finding, index) => <li key={`${String(finding.code ?? "finding")}:${index}`}>{String(finding.message ?? finding.code ?? "待查看")}</li>)}</ul></section>}
          <details className="combat-inspector-section"><summary>角色上下文与来源</summary><pre className="combat-json-readonly">{JSON.stringify(characterContext, null, 2)}</pre></details>
          {generationRun?.character_id === selectedCharacterId && <details className="combat-inspector-section"><summary>生成任务</summary><p>{generationStageLabel(generationRun.current_stage)} · {generationRunStatusLabel(generationRun)}</p><p>{generationRun.provider} / {generationRun.model}</p></details>}
        </aside>
      </div>}
      {pdfExportOpen && <PDFExportDialog
        open
        characterId={selectedCharacterId || null}
        origin="combat"
        preferredCombatDraftId={draftRecord?.draft_id ?? null}
        preferredAuthoringRunId={authoringWorkflow?.runId ?? null}
        hasUnsavedEdits={hasEdits || Boolean(authoringWorkflow?.dirty)}
        onClose={() => setPdfExportOpen(false)}
      />}
    </main>
  );
}

function KitPanel({kit, context, updateKit, baseline, onEditSkill, onAskAi}: {kit: CombatSkillKitV2; context: Record<string, unknown>; updateKit: (fn: (kit: CombatSkillKitV2) => CombatSkillKitV2) => void; baseline: CombatSkillKitV2 | null; onEditSkill: (slot: CombatSkillSlotV2) => void; onAskAi: (slot: CombatSkillSlotV2) => void}) {
  const changedFields = useMemo(() => {
    if (!baseline) return [];
    return ["combat_identity", "skills", "resources", "states", "triggers", "timelines", "level_scaling", "constellations", "team_synergy"].filter((key) => JSON.stringify((kit as unknown as Record<string, unknown>)[key]) !== JSON.stringify((baseline as unknown as Record<string, unknown>)[key]));
  }, [baseline, kit]);
  const requiredSlots = SLOTS.filter((slot) => slot.id !== "r");
  const completedCount = requiredSlots.filter((slot) => kit.skills[slot.id].status === "DEFINED").length;
  const verification = asRecord(kit.validation_metadata.mechanism_verification)
    ?? asRecord(kit.validation_metadata.mechanism_execution);
  const verificationStatus = asSafeText(verification?.status) ?? "NOT_RUN";
  const verificationGaps = Array.isArray(verification?.capability_gaps) ? verification.capability_gaps : [];
  const verificationLabel = verification?.verified === true || verificationStatus === "MECHANISM_VERIFIED"
    ? "已验证"
    : verificationStatus.includes("PARTIAL")
      ? "部分验证"
      : verificationGaps.length > 0 || verificationStatus.includes("GAP")
        ? "存在机制 GAP"
        : verificationStatus.includes("FAIL")
          ? "验证失败"
          : "未运行";
  return <>
    <section className="combat-skill-overview" aria-label="角色技能组">
      <header className="combat-overview-heading">
        <div>
          <p className="section-label">当前设计作品</p>
          <h2>角色技能组</h2>
          <p>{kit.display_name} · {completedCount}/{requiredSlots.length} 个必备技能已生成</p>
        </div>
        <span className="combat-status-pill" data-status={verificationLabel === "已验证" ? "complete" : verificationLabel === "存在机制 GAP" || verificationLabel === "验证失败" ? "warning" : "pending"}>机制验证 · {verificationLabel}</span>
      </header>
      <div className="combat-skill-overview-grid">
        {SLOTS.map((slot) => {
          const skill = kit.skills[slot.id];
          const noSkill = slot.id === "r" && skill.status === "NO_SKILL";
          const status = skillStatusLabel(slot.id, skill);
          const readableEffects = [
            ...skill.effects.map((effect, index) => ({key: `base-${index}`, effect})),
            ...Object.entries(skill.modes).flatMap(([modeId, mode]) => mode.effects.map((effect, index) => ({key: `${modeId}-${index}`, effect}))),
          ];
          return <article className="combat-skill-overview-card" key={slot.id} data-status={noSkill ? "optional" : skill.status === "DEFINED" ? "complete" : "incomplete"}>
            <div className="combat-skill-overview-card-heading"><span>{slot.label}</span><span className="combat-status-pill" data-status={noSkill ? "optional" : skill.status === "DEFINED" ? "complete" : "incomplete"}>{status}</span></div>
            <h3>{skill.status === "DEFINED" ? skill.name : slot.label}</h3>
            <p>{skill.description.trim() || (noSkill ? "R 是可选技能槽；当前未配置动作。" : "这项技能还没有可展示的设计内容。")}</p>
            {readableEffects.length > 0 && <div className="combat-readable-mechanics" aria-label={`${slot.label}效果说明`}>
              {readableEffects.slice(0, 3).map((item, index) => <StructuredEffectSummary key={item.key} effect={item.effect} index={index} />)}
              {readableEffects.length > 3 && <details><summary>查看其余 {readableEffects.length - 3} 项效果</summary>{readableEffects.slice(3).map((item, index) => <StructuredEffectSummary key={item.key} effect={item.effect} index={index + 3} />)}</details>}
            </div>}
            <div className="combat-skill-facts">
              {skill.status === "DEFINED" && <>
                <span>{Object.keys(skill.modes).length} 个模式</span>
                {skill.cooldown_seconds !== null && <span>冷却 {skill.cooldown_seconds} 秒</span>}
                {skill.charges !== null && <span>{skill.charges} 次充能</span>}
              </>}
              {noSkill && <span>不会作为缺失技能报错</span>}
            </div>
            <div className="combat-skill-card-actions">
              <button className="button-secondary" type="button" onClick={() => onEditSkill(slot.id)}>编辑技能</button>
              <button className="button-ghost" type="button" onClick={() => onAskAi(slot.id)}>AI 定向修改</button>
            </div>
          </article>;
        })}
      </div>
    </section>
    <details className="field-card full combat-character-details">
      <summary>角色身份、来源与修改记录</summary>
      <div className="combat-form-grid">
        <label className="skill-field"><span>角色名称</span><input value={kit.display_name} onChange={(event) => updateKit((current) => ({...current, display_name: event.target.value}))} /></label>
        <label className="skill-field"><span>属性</span><select value={kit.combat_identity.element} onChange={(event) => updateKit((current) => ({...current, combat_identity: {...current.combat_identity, element: event.target.value}}))}>{[["kinetic","动能"],["heat","灼热"],["frost","凝霜"],["electromagnetic","电磁"],["sonic","声振"],["interference","干涉"],["unresolved","待确定"]].map(([id,label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label className="skill-field"><span>六职业</span><select value={kit.combat_identity.combat_profession} onChange={(event) => updateKit((current) => ({...current, combat_identity: {...current.combat_identity, combat_profession: event.target.value}}))}>{[["assault","强袭"],["breaker","破势"],["catalyst","触媒"],["coordinator","协击"],["amplifier","增幅"],["guard","防护"],["unresolved","待确定"]].map(([id,label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label className="skill-field"><span>队伍职责</span><input value={kit.combat_identity.team_role} onChange={(event) => updateKit((current) => ({...current, combat_identity: {...current.combat_identity, team_role: event.target.value}}))} placeholder="main_dps / sub_dps / support…" /></label>
      </div>
      <p className="combat-source-meta">{kit.character_id} · {kit.source_world === "local_canon" ? `本地世界观版本 ${kit.source_fingerprint.slice(0, 12)}` : "本地角色草稿 · 尚无正式世界观来源"}</p>
      <details className="combat-technical-context"><summary>查看角色上下文技术详情</summary><pre className="combat-json-readonly">{JSON.stringify(context, null, 2)}</pre></details>
      <div className="combat-change-summary"><span>修改差异</span>{changedFields.length ? <div className="tag-row">{changedFields.map((field) => <span className="tag" key={field}>{field}</span>)}</div> : <p>当前内容与载入版本一致。</p>}</div>
    </details>
  </>;
}

function SkillPanel({kit, activeSkill, setActiveSkill, updateKit, onEditorValidityChange}: {kit: CombatSkillKitV2; activeSkill: CombatSkillSlotV2; setActiveSkill: (slot: CombatSkillSlotV2) => void; updateKit: (fn: (kit: CombatSkillKitV2) => CombatSkillKitV2) => void; onEditorValidityChange: EditorValidityChange}) {
  const skill = kit.skills[activeSkill];
  const mutateSkill = (field: string, value: unknown) => updateKit((current) => ({...current, skills: {...current.skills, [activeSkill]: {...current.skills[activeSkill], [field]: value} as CombatSkillKitV2["skills"][CombatSkillSlotV2]}}));
  const updateMode = (modeId: string, sourceDetails: Record<string, unknown>) => updateKit((current) => {
    const currentSkill = current.skills[activeSkill];
    const modes = {
      ...currentSkill.modes,
      [modeId]: {...currentSkill.modes[modeId], source_details: sourceDetails},
    };
    const stateTransitions = currentSkill.state_transitions.map((transition) => {
      if (transition.state_id !== "axis" || !isObject(transition.modes)) return transition;
      return {
        ...transition,
        modes: {...transition.modes, [modeId]: sourceDetails},
      };
    });
    return {
      ...current,
      skills: {
        ...current.skills,
        [activeSkill]: {...currentSkill, modes, state_transitions: stateTransitions},
      },
    };
  });
  const changeStatus = (status: string) => updateKit((current) => {
    if (status === "NO_SKILL") {
      return {...current, skills: {...current.skills, [activeSkill]: {...structuredClone(EMPTY_SKILL), status: "NO_SKILL", name: null}}};
    }
    if (status === "UNRESOLVED") {
      return {...current, skills: {...current.skills, [activeSkill]: {...structuredClone(EMPTY_SKILL), status: "UNRESOLVED"}}};
    }
    return {...current, skills: {...current.skills, [activeSkill]: {...current.skills[activeSkill], status: "DEFINED", name: current.skills[activeSkill].name ?? ""}}};
  });
  return <div className="combat-skill-editor-layout">
    <nav className="combat-slot-list" aria-label="技能槽">{SLOTS.map((slot) => <button type="button" key={slot.id} className={activeSkill === slot.id ? "selected" : ""} aria-current={activeSkill === slot.id ? "page" : undefined} onClick={() => setActiveSkill(slot.id)}><span className="combat-slot-label">{slot.label}</span><span className="combat-slot-name">{skillStatusLabel(slot.id, kit.skills[slot.id]) === "已生成" ? kit.skills[slot.id].name : skillStatusLabel(slot.id, kit.skills[slot.id])}</span></button>)}</nav>
    <div className="combat-skill-form">
      <section className="combat-skill-editor-card">
        <header className="combat-skill-editor-heading"><div><p className="section-label">技能详情</p><h2>{skill.status === "DEFINED" ? skill.name : SLOTS.find((slot) => slot.id === activeSkill)?.label}</h2></div><span className="combat-status-pill" data-status={activeSkill === "r" && skill.status === "NO_SKILL" ? "optional" : skill.status === "DEFINED" ? "complete" : "incomplete"}>{skillStatusLabel(activeSkill, skill)}</span></header>
        <div className="combat-skill-quick-fields">
          <label className="skill-field"><span>状态</span><select value={skill.status} onChange={(event) => changeStatus(event.target.value)}><option value="DEFINED">已生成</option><option value="UNRESOLVED">待补全</option>{activeSkill === "r" && <option value="NO_SKILL">不配置技能</option>}</select></label>
          <label className="skill-field"><span>技能名称</span><input aria-label="技能名称" value={skill.name ?? ""} disabled={skill.status !== "DEFINED"} onChange={(event) => mutateSkill("name", event.target.value || null)} /></label>
          <label className="skill-field"><span>输入类型</span><input value={skill.input_type ?? ""} onChange={(event) => mutateSkill("input_type", event.target.value || null)} placeholder="tap / hold / support_switch" /></label>
          <label className="skill-field"><span>冷却时间（秒）</span><input type="number" min="0" step="0.1" value={skill.cooldown_seconds ?? ""} onChange={(event) => mutateSkill("cooldown_seconds", event.target.value === "" ? null : Number(event.target.value))} /></label>
          <label className="skill-field"><span>充能次数</span><input type="number" min="1" step="1" value={skill.charges ?? ""} onChange={(event) => mutateSkill("charges", event.target.value === "" ? null : Number(event.target.value))} /></label>
          <label className="skill-field"><span>基础等级</span><input type="number" min="1" max="12" step="1" value={skill.base_level} onChange={(event) => mutateSkill("base_level", Number(event.target.value))} /></label>
        </div>
        <label className="skill-field combat-skill-description-field"><span>设计描述</span><textarea aria-label="技能描述" rows={5} value={skill.description} onChange={(event) => mutateSkill("description", event.target.value)} /></label>
      </section>
      {Object.keys(skill.modes).length > 0 && <details className="combat-skill-advanced"><summary>技能模式 · {Object.keys(skill.modes).length}</summary>{Object.entries(skill.modes).map(([modeId, mode]) => {const editorId=`skills.${activeSkill}.modes.${modeId}`; return <article className="combat-mode-card" key={modeId}><strong>{modeLabel(modeId)} · {mode.name}</strong><p>{mode.description}</p><RuleEditor key={editorKey(editorId,mode.source_details)} editorId={editorId} onValidityChange={onEditorValidityChange} title={`${modeLabel(modeId)} 参数`} value={mode.source_details} object onChange={(value) => {if (isObject(value)) updateMode(modeId, value);}} /></article>;})}</details>}
      <details className="combat-skill-advanced"><summary>触发条件与目标选择</summary>
        <RuleEditor key={editorKey(`skills.${activeSkill}.conditions`,skill.conditions)} editorId={`skills.${activeSkill}.conditions`} onValidityChange={onEditorValidityChange} title="释放条件" value={skill.conditions} onChange={(value) => mutateSkill("conditions", value)} />
        <RuleEditor key={editorKey(`skills.${activeSkill}.target`,skill.target)} editorId={`skills.${activeSkill}.target`} onValidityChange={onEditorValidityChange} title="目标选择" value={skill.target} onChange={(value) => mutateSkill("target", value)} object />
      </details>
      <details className="combat-skill-advanced"><summary>效果、资源与状态变化</summary>
        <RuleEditor key={editorKey(`skills.${activeSkill}.effects`,skill.effects)} editorId={`skills.${activeSkill}.effects`} onValidityChange={onEditorValidityChange} title="效果" value={skill.effects} onChange={(value) => mutateSkill("effects", value)} />
        <RuleEditor key={editorKey(`skills.${activeSkill}.resource_rules`,skill.resource_rules)} editorId={`skills.${activeSkill}.resource_rules`} onValidityChange={onEditorValidityChange} title="资源收支" value={skill.resource_rules} onChange={(value) => mutateSkill("resource_rules", value)} />
        <RuleEditor key={editorKey(`skills.${activeSkill}.state_transitions`,skill.state_transitions)} editorId={`skills.${activeSkill}.state_transitions`} onValidityChange={onEditorValidityChange} title="状态变化" value={skill.state_transitions} onChange={(value) => mutateSkill("state_transitions", value)} />
      </details>
      <details className="combat-skill-advanced"><summary>原始正式技能字段（只读参考）</summary><pre className="combat-json-readonly">{JSON.stringify(skill.source_details, null, 2)}</pre></details>
    </div>
  </div>;
}

function RuleEditor({title, value, onChange, object = false, editorId, onValidityChange}: {title: string; value: unknown; onChange: (value: unknown) => void; object?: boolean; editorId?: string; onValidityChange?: EditorValidityChange}) {
  const [text, setText] = useState(getNestedText(value));
  const [invalid, setInvalid] = useState(false);
  useEffect(() => () => {
    if (editorId) onValidityChange?.(editorId, false);
  }, [editorId, onValidityChange]);
  const commit = (next: string) => {
    setText(next);
    try {
      const parsed = JSON.parse(next);
      if (object ? !isObject(parsed) : !Array.isArray(parsed)) throw new Error("shape");
      setInvalid(false);
      if (editorId) onValidityChange?.(editorId, false);
      onChange(parsed);
    } catch {
      setInvalid(true);
      if (editorId) onValidityChange?.(editorId, true);
    }
  };
  return <section className="field-card full"><p className="field-name">{title}</p><textarea className="combat-structured-editor" aria-label={title} value={text} onChange={(event) => commit(event.target.value)} rows={Math.min(12, Math.max(3, text.split("\n").length))} />{invalid && <small className="error-text">请输入合法的{object ? "JSON 对象" : "JSON 数组"}。</small>}</section>;
}

function GrowthPanel({kit, activeSkill, setActiveSkill, updateKit, onEditorValidityChange}: {kit: CombatSkillKitV2; activeSkill: CombatSkillSlotV2; setActiveSkill: (slot: CombatSkillSlotV2) => void; updateKit: (fn: (kit: CombatSkillKitV2) => CombatSkillKitV2) => void; onEditorValidityChange: EditorValidityChange}) {
  const skill = kit.skills[activeSkill];
  const keys = Object.keys(skill.level_scaling);
  return <section className="combat-growth-workspace" aria-label="成长与命座工作区">
    <header className="combat-section-heading"><div><p className="section-label">角色成长</p><h2>成长与命座</h2><p>等级曲线和 C1–C6 均使用当前草稿数据。</p></div></header>
    <section className="combat-growth-summary field-card">
      <label className="skill-field"><span>查看技能成长</span><select value={activeSkill} onChange={(event) => setActiveSkill(event.target.value as CombatSkillSlotV2)}>{SLOTS.map((slot) => <option key={slot.id} value={slot.id}>{slot.label}</option>)}</select></label>
      <p>基础等级 {skill.base_level} · 三命后有效等级 {Math.min(15, skill.base_level + (skill.status === "DEFINED" ? 3 : 0))} · 上限 15</p>
    </section>
    <section className="combat-growth-curves" aria-label="1 到 15 级成长曲线">
      <header><h3>等级成长</h3><span>{keys.length} 条曲线</span></header>
      {keys.length === 0 && <p className="combat-empty-inline">当前技能没有等级曲线数据。可在 AI 创作面板中请求成长曲线提案。</p>}
      {keys.map((key) => {
        const values = skill.level_scaling[key];
        const maximum = Math.max(1, ...values);
        return <article className="combat-growth-curve-card" key={key}>
          <header><h4>{key}</h4><span>等级 1–{values.length}</span></header>
          <div className="combat-level-chart">{values.map((value, index) => <label className="combat-level-column" key={index}><span style={{height: `${Math.max(4, Math.min(100, value / maximum * 100))}%`}} /><small>{index + 1}级</small><input aria-label={`${key} 等级 ${index + 1}`} type="number" step="0.1" value={value} onChange={(event) => {const next = [...skill.level_scaling[key]]; next[index] = Number(event.target.value); updateKit((current) => ({...current, skills: {...current.skills, [activeSkill]: {...current.skills[activeSkill], level_scaling: {...current.skills[activeSkill].level_scaling, [key]: next}}}}));}} /></label>)}</div>
        </article>;
      })}
    </section>
    <section className="combat-constellation-workspace" aria-label="六命座 C1 到 C6">
      <header><div><h3>六命座</h3><p>逐项展开查看与编辑；空项保持空白，不自动补造内容。</p></div><span>{kit.constellations.length}/6</span></header>
      {kit.constellations.length === 0
        ? <p className="combat-empty-inline">当前草稿没有命座数据。</p>
        : kit.constellations.map((constellation, index) => {
          const id = asSafeText(constellation.id) ?? `C${index + 1}`;
          const name = asSafeText(constellation.name) ?? "";
          const effect = asSafeText(constellation.effect) ?? "";
          return <details className="combat-constellation-card" key={`${id}:${index}`}>
            <summary><span><strong>{id}</strong> · {name || "未命名"}</span><span>{effect ? "已填写" : "待补全"}</span></summary>
            <div className="combat-constellation-fields">
              <label>命座名称<input aria-label={`${id}名称`} value={name} onChange={(event) => updateKit((current) => ({...current, constellations: current.constellations.map((item, itemIndex) => itemIndex === index ? {...item, name: event.target.value} : item)}))} /></label>
              <label>设计效果<textarea aria-label={`${id}效果`} rows={4} value={effect} onChange={(event) => updateKit((current) => ({...current, constellations: current.constellations.map((item, itemIndex) => itemIndex === index ? {...item, effect: event.target.value} : item)}))} /></label>
            </div>
          </details>;
        })}
    </section>
    <details className="combat-skill-advanced"><summary>成长曲线规则与来源</summary><RuleEditor key={editorKey("level_scaling",kit.level_scaling)} editorId="level_scaling" onValidityChange={onEditorValidityChange} title="成长规则与来源" value={kit.level_scaling} onChange={(value) => {if (isObject(value)) updateKit((current) => ({...current, level_scaling: value}));}} object /></details>
  </section>;
}

function LogicPanel({kit, activeSkill, setActiveSkill, updateKit, onEditorValidityChange}: {kit: CombatSkillKitV2; activeSkill: CombatSkillSlotV2; setActiveSkill: (slot: CombatSkillSlotV2) => void; updateKit: (fn: (kit: CombatSkillKitV2) => CombatSkillKitV2) => void; onEditorValidityChange: EditorValidityChange}) {
  const skill = kit.skills[activeSkill];
  const genericProgram = isObject(kit.mechanic_program) ? kit.mechanic_program : null;
  const genericRules = genericProgram && Array.isArray(genericProgram.rules) ? genericProgram.rules.filter(isObject) : [];
  const genericStates = genericProgram && Array.isArray(genericProgram.states) ? genericProgram.states.filter(isObject) : [];
  const capabilityGaps = genericProgram && Array.isArray(genericProgram.capability_gaps) ? genericProgram.capability_gaps.filter(isObject) : [];
  const genericModifiers = genericProgram && Array.isArray(genericProgram.constellation_modifiers) ? genericProgram.constellation_modifiers.filter(isObject) : [];
  const executionSummary = isObject(kit.validation_metadata.mechanism_execution) ? kit.validation_metadata.mechanism_execution : null;
  const executionGaps = executionSummary && Array.isArray(executionSummary.capability_gaps) ? executionSummary.capability_gaps.filter(isObject) : [];
  const update = (field: "conditions" | "effects" | "resource_rules" | "state_transitions", value: unknown) => updateKit((current) => ({...current, skills: {...current.skills, [activeSkill]: {...current.skills[activeSkill], [field]: value} as CombatSkillKitV2["skills"][CombatSkillSlotV2]}}));
  return <div className="combat-panel-grid"><div className="field-card full"><label className="skill-field"><span className="section-label">查看技能</span><select value={activeSkill} onChange={(event) => setActiveSkill(event.target.value as CombatSkillSlotV2)}>{SLOTS.map((slot) => <option key={slot.id} value={slot.id}>{slot.label}</option>)}</select></label><p>节点内容直接编辑结构化 SkillKit；每次保存的数据就是图中显示的数据。</p></div>
    <div className="combat-logic-flow" aria-label="技能机制事件流" data-testid="combat-logic-graph"><GraphNode editorId={`logic.${activeSkill}.conditions`} title="触发事件" kind="trigger" value={skill.conditions} field="conditions" onChange={update} onEditorValidityChange={onEditorValidityChange} /><span className="combat-graph-arrow">→</span><GraphNode editorId={`logic.${activeSkill}.state_transitions`} title="状态与分支" kind="state" value={skill.state_transitions} field="state_transitions" onChange={update} onEditorValidityChange={onEditorValidityChange} /><span className="combat-graph-arrow">→</span><GraphNode editorId={`logic.${activeSkill}.resource_rules`} title="资源账本" kind="resource" value={skill.resource_rules} field="resource_rules" onChange={update} onEditorValidityChange={onEditorValidityChange} /><span className="combat-graph-arrow">→</span><GraphNode editorId={`logic.${activeSkill}.effects`} title="效果结算" kind="effect" value={skill.effects} field="effects" onChange={update} onEditorValidityChange={onEditorValidityChange} /></div>
    {genericProgram && <section className="field-card full" data-testid="generic-mechanic-program"><p className="section-label">通用机制规则 · {String(genericProgram.schema_version ?? "版本未知")}</p><p>规则由事件、条件、状态和操作组成；下方读取的是当前 SkillKit 中实际保存的数据。</p><h3>状态</h3>{genericStates.length ? genericStates.map((state, index) => <pre className="combat-json-readonly" key={String(state.state_id ?? index)}>{JSON.stringify(state, null, 2)}</pre>) : <p>未声明通用状态。</p>}<h3>规则</h3>{genericRules.length ? genericRules.map((rule, index) => <article className="field-card full" data-testid="generic-mechanic-rule" key={String(rule.rule_id ?? index)}><strong>{String(rule.rule_id ?? "未命名规则")}</strong><div className="combat-logic-flow"><div className="combat-graph-node trigger"><strong>触发事件</strong><p>{String(rule.event_type ?? "未知事件")}</p></div><span className="combat-graph-arrow">→</span><div className="combat-graph-node state"><strong>条件</strong><pre className="combat-json-readonly">{JSON.stringify(rule.conditions ?? [], null, 2)}</pre></div><span className="combat-graph-arrow">→</span><div className="combat-graph-node effect"><strong>状态／资源／效果操作</strong><pre className="combat-json-readonly">{JSON.stringify(rule.operations ?? [], null, 2)}</pre></div></div></article>) : <p>没有可执行规则；不能据此报告机制已执行。</p>}<h3>命座规则修饰</h3>{genericModifiers.length ? genericModifiers.map((modifier, index) => <article className="combat-finding warning" key={String(modifier.modifier_id ?? index)}><strong>{String(modifier.constellation_id ?? "C?")} · {String(modifier.modifier_id ?? "修饰")}</strong><p>规则 {String(modifier.rule_id ?? "")} · {String(modifier.operation ?? "")}</p><pre className="combat-json-readonly">{JSON.stringify(modifier, null, 2)}</pre></article>) : <p>没有通用规则命座修饰。</p>}<h3>能力缺口</h3>{capabilityGaps.length ? capabilityGaps.map((gap, index) => <article className="combat-finding warning" key={String(gap.gap_id ?? index)}><strong>{String(gap.gap_id ?? "机制缺口")}</strong><p>{String(gap.intent ?? "")}</p><p>未表达部分：{String(gap.unrepresented_part ?? "")}</p><p>Feature：{String(gap.feature_id ?? "未声明")} · Rule：{String(gap.rule_id ?? "未声明")} · 字段：{String(gap.field_path ?? "未声明")}</p><pre className="combat-json-readonly">{JSON.stringify(gap.evidence ?? [], null, 2)}</pre><small>缺少：{String(gap.missing_primitive ?? "未知原语")} · 是否影响数值推演：{gap.affects_numeric_simulation === true ? "是" : "否"}</small></article>) : <p>未登记机制程序内缺口。</p>}<p>规则结构通过只表示可解析；必须在离散事件推演中观察到规则轨迹，才有执行证据。</p></section>}
    {executionSummary && <section className="field-card full" data-testid="mechanic-capability-summary"><p className="section-label">机制状态：{String(executionSummary.status ?? "NOT_EVALUATED")}</p><p>未映射特征：{JSON.stringify(executionSummary.unsupported_features ?? [])}</p>{executionGaps.map((gap, index) => <article className="combat-finding warning" key={String(gap.gap_id ?? index)}><strong>能力缺口 · {String(gap.gap_id ?? "")}</strong><p>{String(gap.intent ?? "")}</p><p>{String(gap.unrepresented_part ?? "")}</p><small>缺少原语：{String(gap.missing_primitive ?? "")}</small></article>)}</section>}
    <div className="field-card full"><p className="field-name">来源身份约束</p><p>每项派生效果都应声明 owner_actor_id 与 source_skill_id；直接命中还应关联 actor_id、target_id、source_action_id 和 cause_damage_id。多段攻击按动作奖励时需设置 once_per_action。</p></div>
  </div>;
}

function GraphNode({editorId, title, kind, value, field, onChange, onEditorValidityChange}: {editorId: string; title: string; kind: string; value: unknown; field: "conditions" | "effects" | "resource_rules" | "state_transitions"; onChange: (field: "conditions" | "effects" | "resource_rules" | "state_transitions", value: unknown) => void; onEditorValidityChange: EditorValidityChange}) {
  return <div className={`combat-graph-node ${kind}`}><strong>{title}</strong><RuleEditor key={editorKey(editorId,value)} editorId={editorId} onValidityChange={onEditorValidityChange} title={title} value={value} onChange={(next) => onChange(field, next)} /></div>;
}

function SimulationPanel(props: {roster: CombatDesignerRosterResponse | null; teamCharacterIds: string[]; setTeamCharacterIds: (ids: string[]) => void; kit: CombatSkillKitV2; eventsJson: string; setEventsJson: (value: string) => void; teamRulesJson: string; setTeamRulesJson: (value: string) => void; initialMeter: string; setInitialMeter: (value: string) => void; simulation: Record<string, unknown> | null; busy: boolean; runSimulation: () => Promise<void>}) {
  const toggleTeam = (characterId: string) => props.setTeamCharacterIds(props.teamCharacterIds.includes(characterId) ? props.teamCharacterIds.filter((item) => item !== characterId) : [...props.teamCharacterIds, characterId]);
  const genericTrace = props.simulation && isObject(props.simulation.generic_mechanic) ? props.simulation.generic_mechanic : null;
  return <div className="combat-panel-grid"><section className="field-card full"><p className="section-label">队伍角色</p><div className="tag-row">{props.roster?.characters.map((item) => <label className="combat-team-check" key={item.character_id}><input type="checkbox" checked={props.teamCharacterIds.includes(item.character_id)} onChange={() => toggleTeam(item.character_id)} />{item.display_name}</label>)}</div><label className="skill-field"><span className="section-label">初始支援条</span><input type="number" min="0" value={props.initialMeter} onChange={(event) => props.setInitialMeter(event.target.value)} /></label></section>
    <RuleEditor key={editorKey("simulation.events",parseJson(props.eventsJson, []))} title="离散事件序列（at_ms 单调；命中必须引用真实 use_skill。可用 mechanic_event_type 输入 resource_changed、state_changed、object_invalidated 情景事件；它们不构成正式战斗事实）" value={parseJson(props.eventsJson, [])} onChange={(value) => props.setEventsJson(JSON.stringify(value, null, 2))} />
    <section className="field-card full"><p className="field-name">实验规则（可选）</p><p>Support 消耗和反应规则没有正式契约时保持 null。实验反应需要版本号、白名单规则 ID、真实前置动作和 cause_damage_id。</p><textarea className="combat-structured-editor" aria-label="实验推演规则" value={props.teamRulesJson} onChange={(event) => props.setTeamRulesJson(event.target.value)} rows={7} /></section>
    <RuleEditor title="预期行为（feature_id、kind、reference_id、expected_value；负控使用 forbidden_effect）" value={isObject(parseJson(props.teamRulesJson, {})) ? (parseJson(props.teamRulesJson, {}) as Record<string, unknown>).expected_behaviors ?? [] : []} onChange={(value) => props.setTeamRulesJson(JSON.stringify({...parseJson(props.teamRulesJson, {}) as Record<string, unknown>, expected_behaviors: value}, null, 2))} />
    <div className="field-card full"><button className="button-primary" disabled={props.busy} onClick={() => void props.runSimulation()}>{props.busy ? "正在推演…" : "运行确定性推演"}</button>{genericTrace && <section data-testid="generic-mechanic-trace"><p className="section-label">通用机制推演：{String(genericTrace.status ?? "未知")}</p><p>这里显示由已接受的离散事件驱动的规则轨迹；结构校验本身不会被标为执行通过。</p><pre className="combat-json-readonly">{JSON.stringify(genericTrace, null, 2)}</pre></section>}{props.simulation && <pre className="combat-json-readonly">{JSON.stringify(props.simulation, null, 2)}</pre>}</div>
  </div>;
}

function EvaluationPanel(props: {
  kit: CombatSkillKitV2;
  evaluation: CombatSkillKitEvaluation | null;
  busy: boolean;
  onEvaluate: () => void;
  draft: CombatSkillKitDraftRecord | null;
  hasUnsavedChanges: boolean;
  onPersistReview: () => void;
  onPreview: () => void;
  preview: Record<string, unknown> | null;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
  onWriteback: () => void;
}) {
  return <div className="combat-panel-grid">
    <div className="field-card full">
      <p className="section-label">确定性检查</p>
      <p>检查必备技能、NO_SKILL、资源金额、状态生命周期、事件来源、动作去重、命座数量、职业/队伍职责分离与 1–15 级表。</p>
      <button className="button-primary" disabled={props.busy} onClick={props.onEvaluate}>运行设计检查</button>
      {props.evaluation && <>
        <h3>{props.evaluation.summary}</h3>
        <p>结构：{props.evaluation.structure_status ?? "尚未报告"} · 机制推演：{props.evaluation.mechanism_verification?.status ?? "NOT_RUN"} · 人工审核：{props.evaluation.human_review_state ?? "REVIEW_REQUIRED"} · 设计门禁：{props.evaluation.review_state}</p>
        <section data-testid="mechanism-verification">
          <p>机制覆盖：{props.evaluation.mechanism_verification?.feature_coverage.filter((item) => item.status === "VERIFIED").length ?? 0} / {props.evaluation.mechanism_verification?.feature_coverage.length ?? 0}</p>
          <pre className="combat-json-readonly">{JSON.stringify(props.evaluation.mechanism_verification ?? {status: "NOT_RUN"}, null, 2)}</pre>
        </section>
        {props.evaluation.findings.map((finding, index) => <article className={`combat-finding ${finding.blocking ? "blocking" : "warning"}`} key={`${finding.code}-${index}`}>
          <strong>{finding.code} · {finding.field_path}</strong>
          <p>{finding.message}</p>
          <small>建议：{finding.suggestion}</small>
        </article>)}
      </>}
    </div>
    <section className="field-card full" aria-label="保存审核记录">
      <p className="section-label">正式审核记录</p>
      <p>这会把检查结果保存到当前草稿修订并更新审核状态；它不会写入 Canon。</p>
      <button
        className="button-secondary"
        type="button"
        disabled={!props.draft || !props.evaluation || props.hasUnsavedChanges || props.busy}
        onClick={props.onPersistReview}
      >
        保存本次审核记录
      </button>
      {props.draft?.review_state === "VALIDATED" && <p role="status">审核记录已保存 · 修订 {props.draft.revision}</p>}
    </section>
    <div className="field-card full">
      <p className="section-label">正式世界观写回</p>
      <p>草稿保存和 Canon 写回分开。写回仅接受 allowlist 中的既有角色记录；不会创建角色 Registry 条目。</p>
      <button className="button-secondary" disabled={!props.draft || props.draft.review_state !== "VALIDATED" || props.evaluation?.mechanism_verification?.verified !== true || props.busy || props.kit.source_world !== "local_canon"} onClick={props.onPreview}>预览正式写回差异</button>
      {props.preview && <>
        <pre className="combat-json-readonly">{JSON.stringify({target_section: props.preview.target_section, source_fingerprint: props.preview.source_fingerprint, previous_v2_kit: props.preview.previous_v2_kit, proposed_v2_kit: props.preview.proposed_v2_kit}, null, 2)}</pre>
        <label className="combat-confirm-writeback">
          <input type="checkbox" checked={props.confirmed} onChange={(event) => props.setConfirmed(event.target.checked)} />我已检查差异，确认写入正式角色战斗资料
        </label>
        <button className="button-primary" disabled={!props.confirmed || props.busy} onClick={props.onWriteback}>确认写入世界观</button>
      </>}
    </div>
  </div>;
}

function parseJson(value: string, fallback: unknown): unknown {
  try {return JSON.parse(value);} catch {return fallback;}
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
