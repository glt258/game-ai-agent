"use client";

import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent as ReactKeyboardEvent} from "react";
import Link from "next/link";

import {ApiClientError, apiClient} from "../../lib/api/client";
import {AIReviewFeedback, useAIReviewNavigation, type ReviewFeedback} from "../../lib/use-ai-review-navigation";
import type {CharacterCreativeContextStatus, CombatAuthoringDraftListItem, CombatDesignerRosterResponse, CombatMechanicDecision, CombatNumericDesignBasis, CombatNumericMechanismExplanation, CombatNumericOverallAssessment, CombatNumericParameterRationale, CombatSkillKitAiResult, CombatSkillKitDraftRecord, CombatSkillKitEvaluation, CombatSkillKitV2, CombatSkillRevisionScopeConflict, CombatSkillSlotV2, CombatV6CandidateImpact, CombatV6CandidateSelection, CombatV6TypedReviewStatus, CombatV6TypedTextReview, LLMProviderSettingsResponse} from "../../lib/api/types";
import type {CombatDesignerGenerationRun, CombatMechanicRecoveryProposal, CombatMechanicRecoveryReviewItem, CombatProviderBudgetStatus} from "../../lib/api/combat-designer-types";
import type {CombatDesignFirstDeliverableScope} from "../../lib/api/types";
import {DiagnosisRepairCenter} from "./DiagnosisRepairCenter";
import styles from "./CombatDesigner.module.css";
import {designFirstReuseIssue, DesignFirstFailureDiagnostics, DesignFirstGenerationWorkspace, DesignFirstReviewWorkspace, SavedDesignFirstPlanWorkspace} from "./DesignFirstWorkspace";
import {PDFExportDialog} from "../pdf-export/PDFExportDialog";
import {StageBRepairWorkspace} from "./StageBRepairWorkspace";
import {StageCRepairWorkspace} from "./StageCRepairWorkspace";
import {acceptedDraftRunMatches, V6SkillRevisionWorkspace} from "./V6SkillRevisionWorkspace";
import {useGenerationTasks} from "../generation-tasks/GenerationTaskProvider";
import {isFailedFullSkillRun, skillOfflineRecovery, skillRunErrorText} from "../generation-tasks/generation-task-state";
import {FullKitFailureActions} from "./FullKitFailureActions";
import {typedReviewStatusLabel} from "./v6-review-presentation";
import {
  currentSkillDesignLabel, draftSourceNotices, savedDesignContentStatus,
  skillDesignLabels, skillDesignStatus, type SkillDesignStatus,
} from "./skill-design-status";
import {
  AUTHORING_SKILL_LEVEL_COUNT,
  authoringNumericGroupLabel,
  formatNumericPoint,
  hasReviewableNumericProposalContent,
  isCurrentPendingNumericProposal,
  isTerminalNumericProposalStatus,
  numericGenerationErrorMessage,
  numericGrowthDiff,
  numericIssuePresentation,
  numericIssueRoute,
  numericProposalLabel,
  numericUnitLabel,
  NumericProposalReview,
  NumericTaskStatus,
  NumericUnitDetail,
  type AuthoringNumeric,
  type AuthoringNumericProposal,
  type NumericIssueRoute,
  type NumericRepairOption,
  type NumericValidationIssue,
} from "./NumericReviewWorkspace";
import {V6CandidateAcceptancePanel} from "./V6CandidateAcceptancePanel";
import {AuthoringDirectReviewPanel} from "./AuthoringDirectReviewPanel";
import {AuthoringReviewRepair} from "./AuthoringReviewRepair";
import {DraftAiFill, useDraftAiFill, type DraftFillController} from "./DraftAiFill";
import {mechanismNotesForRun} from "./diagnostics";
import {pendingRepairProposal, type DraftIssue, type ProblemRepairPlan} from "./problem-repair";
import {
  COMBAT_IDENTITY_LABELS,
  COMBAT_SKILL_SLOTS as SLOTS,
  STATE_EXPIRY_EVENT_LABELS,
  STRUCTURED_EVENT_LABELS,
  STRUCTURED_TARGET_OPTIONS,
} from "./combat-labels";
import {buildRepairCenterModel, groupCurrentDraftIssues, normalizeGenerationFailureSummaryForDisplay, presentCombatDiagnosticMessage, skillLabel, skillSlotFromDiagnosticPath, type CurrentDraftValidation, type DiagnosticTarget, type RepairDiagnostic, type RepairCenterStatus} from "./diagnostics";
import {expandNumericLevelsPreview, numericTargetReadableLabel, numericTargetReadablePurpose, readableCandidateSlotText} from "./draft-presentation";
import type {AuthoringDraftRecord, AuthoringDraftSkill, AuthoringNumericTarget, RuntimeCapabilityGap, StructuredMechanicContract} from "./draft-types";
import {evaluationEditTarget, mechanismStatusLabel, presentEvaluationFinding, type EvaluationFinding} from "./evaluation-presentation";
import {compareSkillKits, diffAuthoringActions, diffNumericLevels, diffReadableText, groupAuthoringNumbers, numericGroupId, presentActionRef, presentAuthoringAction, presentMechanicFeature, presentNumericUnit, presentSkillNamingReview, presentStructuredEffect, readConceptSummary, type ActionPresentation, type NumericGroupId, type SkillKitComparison, type SkillSlotComparison} from "./presentation";
import {authoringProviderCallsUsed, canOfferGenerationResume, deriveGuidedAction, generationProgress, generationRequestBudget, generationRunStatusUnconfirmed, hasUnsavedCreativeBrief, resolveProposalReviewDestination} from "./workflow";
import {combatDesignerModuleSearch, parseCombatDesignerModuleRoute, type CombatDesignerModuleIntent, type CombatDesignerModuleRoute, type CombatDesignerModuleView} from "./module-navigation";
import {v6NumericPresentation, v6ConstellationRelation} from "./v6-review-presentation";
import {
  designFirstRunCanBeViewedForCharacter,
  deriveV6CandidateUiState,
  selectV6ReviewRun,
  summarizeV6CandidateAcceptance,
  v6ReviewRunMatchesScope,
  type CandidateLookupStatus,
  type V6CandidateUiState,
} from "./v6-candidate-ui-state";

const STRUCTURED_ACTION_OPTIONS = [
  {id: "damage", label: "造成伤害"},
  {id: "heal", label: "治疗"},
  {id: "shield", label: "提供护盾"},
  {id: "resource_gain", label: "获取资源"},
  {id: "resource_spend", label: "消耗资源"},
  {id: "state_apply", label: "施加状态"},
  {id: "state_consume", label: "消耗状态"},
  {id: "state_clear", label: "清除状态"},
  {id: "team_followup", label: "触发队伍追击"},
  {id: "interrupt", label: "打断意图"},
  {id: "trigger", label: "其他触发效果"},
] as const;
const STRUCTURED_INPUT_OPTIONS = [
  ["direct_action", "直接动作"], ["passive_trigger", "被动触发"],
  ["support_switch", "合法支援切入"], ["reaction", "反应触发"],
] as const;
const STRUCTURED_ROLE_OPTIONS = [
  ["setup", "铺垫"], ["build", "积累"], ["payoff", "兑现"], ["bridge", "衔接"],
  ["follow_up", "追击"], ["support", "支援"], ["utility", "功能"],
  ["defense", "防护"], ["control", "控制"], ["resource", "资源管理"],
] as const;
const STRUCTURED_OPERATION_LABELS: Record<string, string> = {
  create: "创建状态",
  create_if_marked_target_exists: "标记目标存在时创建",
  create_after_direct_hit: "直接命中后创建",
  create_after_legal_hit: "合法命中后创建",
  consume_on_direct_hit: "直接命中时消耗",
  consume_then_refresh: "消耗后刷新",
  clear: "清除状态",
};
type StructuredStateRow = {
  sourceIndex: number | null;
  kind: "UNRESOLVED" | "RESOURCE" | "STATE";
  resourceId: string;
  state: Record<string, unknown>;
};

type MechanicRecoveryReviewItem = CombatMechanicRecoveryReviewItem;
type MechanicRecoveryProposal = CombatMechanicRecoveryProposal;

type MechanicRecoveryDecision = "UNDECIDED" | "EDITING" | "ACCEPTED" | "REJECTED" | "KEEP_TEXT";

const PANELS = [
  {id: "kit", label: "技能总览"},
  {id: "skills", label: "技能编辑"},
  {id: "growth", label: "成长与命座"},
  {id: "logic", label: "机制工程化"},
  {id: "simulation", label: "配队推演"},
  {id: "evaluation", label: "设计评估"},
] as const;

type Panel = typeof PANELS[number]["id"];
function moduleViewForPanel(panel: Panel): CombatDesignerModuleView {
  switch (panel) {
    case "kit": return "overview";
    case "skills": return "skill_editor";
    case "growth": return "growth";
    case "logic": return "logic";
    case "simulation": return "simulation";
    case "evaluation": return "evaluation";
  }
}

const COMBAT_DESIGNER_MODULE_TABS: Array<{id: CombatDesignerModuleView; label: string}> = [
  {id: "overview", label: "技能总览"},
  {id: "generation", label: "AI 创作"},
  {id: "skill_editor", label: "技能编辑"},
  {id: "growth", label: "成长与命座"},
  {id: "review", label: "方案审核"},
  {id: "repair", label: "问题处理"},
  {id: "logic", label: "机制逻辑图"},
  {id: "simulation", label: "配队推演"},
  {id: "evaluation", label: "设计评估"},
];

const PRIMARY_COMBAT_MODULE_VIEWS: readonly CombatDesignerModuleView[] = ["overview", "generation", "skill_editor", "growth", "review"];

function focusCombatModuleTab(event: ReactKeyboardEvent<HTMLButtonElement>) {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const {currentTarget} = event;
  const tabs = Array.from(currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('button[role="tab"]') ?? []);
  const currentIndex = tabs.indexOf(currentTarget);
  if (currentIndex < 0) return;

  let nextIndex: number;
  switch (event.key) {
    case "ArrowLeft": nextIndex = (currentIndex - 1 + tabs.length) % tabs.length; break;
    case "ArrowRight": nextIndex = (currentIndex + 1) % tabs.length; break;
    case "Home": nextIndex = 0; break;
    case "End": nextIndex = tabs.length - 1; break;
    default: return;
  }
  // Only Enter or Space activates a focused tab so scanning choices never triggers the draft guard.
  event.preventDefault();
  tabs[nextIndex].focus();
}

type AiCreationMode = "full" | "continue" | "scoped";
type EditorValidityChange = (editorId: string, invalid: boolean) => void;









type ConstellationModification = NonNullable<CombatDesignerGenerationRun["authoring_constellation_modifications"]>[number];







function missingNumericCatalogTargetsForIssue(
  record: AuthoringDraftRecord,
  issue: CurrentDraftValidation["issues"][number],
): AuthoringNumericTarget[] {
  const catalog = record.numeric_target_catalog;
  if (!catalog) return [];
  const savedValues = record.draft.numeric?.values ?? [];
  const eligibleMissing = catalog.targets.filter((target) => {
    if (target.eligible === false || target.required === false || target.fixed_value != null) return false;
    return !savedValues.some((value) =>
      value.target_id === target.key
      || value.authoring_id === target.key
      || (target.saved_authoring_id && value.authoring_id === target.saved_authoring_id),
    );
  });

  if (issue.rule_code === "NUMERIC_STATE_DURATION_REQUIRED") {
    return eligibleMissing.filter((target) =>
      target.kind === "state_duration"
      && (target.key === issue.target_id || target.field_path === issue.field_path || target.field_path === issue.source_path),
    );
  }
  if (!["NUMERIC_RESOURCE_CAP_REQUIRED", "NUMERIC_MECHANIC_COVERAGE_REQUIRED"].includes(issue.rule_code)) return [];

  return eligibleMissing.filter((target) => {
    if (target.kind === "resource_cap") {
      return issue.rule_code === "NUMERIC_RESOURCE_CAP_REQUIRED"
        && issue.field_path === `numeric.values.${target.key}`;
    }
    const match = /^numeric\.values\.([a-z_]+)\.([a-z_]+)$/.exec(issue.field_path);
    if (!match || issue.rule_code !== "NUMERIC_MECHANIC_COVERAGE_REQUIRED") return false;
    const slot = match[1] === "normal_attack" ? "basic_attack" : match[1];
    return target.skill_slot === slot && target.kind === match[2];
  });
}

function missingNumericCatalogTargets(record: AuthoringDraftRecord): AuthoringNumericTarget[] {
  const savedValues = record.draft.numeric?.values ?? [];
  return (record.numeric_target_catalog?.targets ?? []).filter((target) => {
    if (target.eligible === false || target.required === false || target.fixed_value != null) return false;
    return !savedValues.some((value) =>
      value.target_id === target.key
      || value.authoring_id === target.key
      || (target.saved_authoring_id && value.authoring_id === target.saved_authoring_id),
    );
  });
}

type NumericGapGroup = {
  id: string;
  label: string;
  targets: AuthoringNumericTarget[];
  issues: CurrentDraftValidation["issues"];
};

function groupMissingNumericTargets(
  record: AuthoringDraftRecord,
  issues: CurrentDraftValidation["issues"],
): NumericGapGroup[] {
  const groups = new Map<string, NumericGapGroup>();
  const targetsForIssue = new Map<string, AuthoringNumericTarget[]>();

  for (const issue of issues) {
    const issueTargets = missingNumericCatalogTargetsForIssue(record, issue);
    targetsForIssue.set(`${issue.field_path}:${issue.rule_code}`, issueTargets);
    for (const target of issueTargets) {
      const slot = SLOTS.find((item) => item.id === target.skill_slot);
      const groupId = target.constellation_id
        ? `constellation:${target.constellation_id}`
        : slot
          ? `skill:${slot.id}`
          : target.state_id
            ? `state:${target.state_id}`
          : target.kind === "resource_cap"
            ? "shared-resource"
            : "mechanism-source";
      const label = target.constellation_id
        ? `${target.constellation_id} 命座`
        : slot
          ? `${slot.label} · ${record.draft.skills[slot.id]?.name || "技能数值"}`
          : target.state_id
            ? `状态 · ${/「([^」]+)」/.exec(target.purpose)?.[1] ?? "持续时间待确认"}`
          : target.kind === "resource_cap"
            ? "共享资源容量"
            : "待确认的机制数值";
      const group = groups.get(groupId) ?? {id: groupId, label, targets: [], issues: []};
      if (!group.targets.some((item) => item.key === target.key)) group.targets.push(target);
      groups.set(groupId, group);
    }
  }

  const groupedTargetIds = new Set([...groups.values()].flatMap((group) => group.targets.map((target) => target.key)));
  for (const target of missingNumericCatalogTargets(record)) {
    if (groupedTargetIds.has(target.key)) continue;
    const slot = SLOTS.find((item) => item.id === target.skill_slot);
    const groupId = target.constellation_id
      ? `constellation:${target.constellation_id}`
      : slot
        ? `skill:${slot.id}`
        : target.state_id
          ? `state:${target.state_id}`
          : target.kind === "resource_cap"
            ? "shared-resource"
            : "mechanism-source";
    const label = target.constellation_id
      ? `${target.constellation_id} 命座`
      : slot
        ? `${slot.label} · ${record.draft.skills[slot.id]?.name || "技能数值"}`
        : target.state_id
          ? `状态 · ${/「([^」]+)」/.exec(target.purpose)?.[1] ?? "持续时间待确认"}`
          : target.kind === "resource_cap"
            ? "共享资源容量"
            : "待确认的机制数值";
    const group = groups.get(groupId) ?? {id: groupId, label, targets: [], issues: []};
    group.targets.push(target);
    groups.set(groupId, group);
  }

  for (const issue of issues) {
    const key = `${issue.field_path}:${issue.rule_code}`;
    if ((targetsForIssue.get(key) ?? []).length > 0) continue;
    const slot = skillSlotFromDiagnosticPath(issue.field_path);
    const groupId = slot ? `skill:${slot}` : `unmapped:${issue.rule_code}`;
    const label = slot ? `${skillLabel(slot)} · 待补数值` : "需要先确认机制来源";
    const group = groups.get(groupId) ?? {id: groupId, label, targets: [], issues: []};
    group.issues.push(issue);
    groups.set(groupId, group);
  }

  // Keep the order aligned with the existing skill rail, then show shared and
  // unresolved targets. Stable catalog order is retained inside each group.
  const groupOrder = new Map(SLOTS.map((slot, index) => [`skill:${slot.id}`, index]));
  return [...groups.values()].sort((left, right) =>
    (groupOrder.get(left.id) ?? SLOTS.length + (left.id === "shared-resource" ? 0 : 1))
      - (groupOrder.get(right.id) ?? SLOTS.length + (right.id === "shared-resource" ? 0 : 1)),
  );
}

type V6NumericSuggestion = {
  targetId: string;
  authoringId: string;
  label: string;
  value: string | number;
  unit: string;
  calibratedValue?: string | number;
  rationale?: string;
};

function candidateLookupKey(characterId: string, draftId: string | null, sourceFingerprint: string | null, requestedDraftId: string | null): string {
  return JSON.stringify([characterId, draftId, sourceFingerprint, requestedDraftId]);
}

function currentV6NumericSuggestions(
  run: CombatDesignerGenerationRun,
  record: AuthoringDraftRecord,
): V6NumericSuggestion[] {
  const design = run.integrated_numeric_design;
  const bridge = run.authoring_bridge;
  const bridgeMatches = bridge?.source_draft_id === record.draft_id
    && bridge.source_revision === record.revision;
  const inputMatches = run.input_authoring_draft?.draft_id === record.draft_id
    && run.input_authoring_draft.revision === record.revision;
  if (
    run.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
    || run.status !== "SUCCEEDED"
    || !design
    || (!bridgeMatches && !inputMatches)
  ) return [];

  const calibrated = new Map((design.calibrated?.proposal.values ?? []).map((item) => [
    item.target_id ?? item.authoring_id,
    item,
  ]));
  const basis = asRecord(design.initial.proposal.design_basis);
  const rationales = Array.isArray(basis?.parameter_rationales) ? basis.parameter_rationales : [];
  const rationaleByAuthoringId = new Map(rationales.flatMap((item) => {
    const rationale = asRecord(item);
    return typeof rationale?.authoring_id === "string"
      ? [[rationale.authoring_id, asSafeText(rationale.role_fit) ?? asSafeText(rationale.purpose) ?? "AI 初始设计建议"] as const]
      : [];
  }));

  return design.initial.proposal.values.flatMap((item) => {
    const targetId = item.target_id ?? item.authoring_id;
    return [{
      targetId,
      authoringId: item.authoring_id,
      label: item.label,
      value: item.value,
      unit: item.unit,
      calibratedValue: calibrated.get(targetId)?.value,
      rationale: rationaleByAuthoringId.get(item.authoring_id),
    }];
  });
}

function numericSuggestionForTarget(
  suggestions: readonly V6NumericSuggestion[],
  target: AuthoringNumericTarget,
): V6NumericSuggestion | null {
  const identifiers = new Set([target.key, target.saved_authoring_id].filter((value): value is string => Boolean(value)));
  return suggestions.find((suggestion) =>
    identifiers.has(suggestion.targetId) || identifiers.has(suggestion.authoringId),
  ) ?? null;
}

function recommendedAuthoringBridgeSlots(record: AuthoringDraftRecord | null): CombatSkillSlotV2[] {
  if (!record) return [];
  const recommended = new Set<CombatSkillSlotV2>();
  const knownSlot = (value: unknown): value is CombatSkillSlotV2 =>
    typeof value === "string" && SLOTS.some((slot) => slot.id === value);

  for (const value of record.completion_plan?.missing_skill_slots ?? record.missing_slots) {
    if (knownSlot(value) && !(value === "r" && record.draft.r_status === "NO_SKILL")) recommended.add(value);
  }
  for (const source of record.mechanic_recovery_sources ?? []) {
    if (source.source_type === "skill" && knownSlot(source.slot)) recommended.add(source.slot);
  }
  for (const [slot, status] of Object.entries(record.typed_mechanic_sync?.skills ?? {})) {
    if (knownSlot(slot) && status !== "CURRENT" && !(slot === "r" && record.draft.r_status === "NO_SKILL")) {
      recommended.add(slot);
    }
  }
  for (const target of missingNumericCatalogTargets(record)) {
    if (knownSlot(target.skill_slot) && !(target.skill_slot === "r" && record.draft.r_status === "NO_SKILL")) {
      recommended.add(target.skill_slot);
    }
  }

  const resourceBindings = record.mechanic_contract?.resource_bindings ?? [];
  const stateOwners = new Map<string, Set<CombatSkillSlotV2>>();
  for (const slot of SLOTS) {
    if (slot.id === "r" && record.draft.r_status === "NO_SKILL") continue;
    const visit = (value: unknown) => {
      if (Array.isArray(value)) {
        value.forEach(visit);
        return;
      }
      const row = asRecord(value);
      if (!row) return;
      if (typeof row.reference_id === "string" && typeof row.kind === "string" && row.kind.startsWith("state_")) {
        const owners = stateOwners.get(row.reference_id) ?? new Set<CombatSkillSlotV2>();
        owners.add(slot.id);
        stateOwners.set(row.reference_id, owners);
      }
      Object.values(row).forEach(visit);
    };
    visit(record.draft.skills[slot.id]?.typed_mechanic);
  }

  // Close the recommendation over dependencies already established by the
  // saved Draft. This only recommends a review scope; it does not accept it.
  let changed = true;
  while (changed) {
    changed = false;
    for (const binding of resourceBindings) {
      const owners = new Set([...binding.gained_by_slots, ...binding.spent_by_slots].filter(knownSlot));
      if ([...owners].some((slot) => recommended.has(slot))) {
        for (const slot of owners) {
          if (!recommended.has(slot)) {
            recommended.add(slot);
            changed = true;
          }
        }
      }
    }
    for (const owners of stateOwners.values()) {
      if ([...owners].some((slot) => recommended.has(slot))) {
        for (const slot of owners) {
          if (!recommended.has(slot)) {
            recommended.add(slot);
            changed = true;
          }
        }
      }
    }
  }

  return SLOTS.filter((slot) => recommended.has(slot.id)).map((slot) => slot.id);
}

function authoringBridgeDependencyNotes(
  record: AuthoringDraftRecord | null,
  selectedSlots: readonly string[],
): string[] {
  if (!record || selectedSlots.length === 0) return [];
  const selected = new Set(selectedSlots);
  const notes: string[] = [];
  const core = asRecord(record.draft.core_concept);
  const resources = Array.isArray(core?.resources) ? core.resources : [];
  const resourceNames = new Map(resources.flatMap((item) => {
    const resource = asRecord(item);
    const id = asSafeText(resource?.resource_id) ?? asSafeText(resource?.id);
    const name = asSafeText(resource?.name);
    return id && name ? [[id, name] as const] : [];
  }));

  for (const binding of record.mechanic_contract?.resource_bindings ?? []) {
    const owners = [...new Set([...binding.gained_by_slots, ...binding.spent_by_slots])];
    if (!owners.some((slot) => selected.has(slot))) continue;
    const missing = owners.filter((slot) => !selected.has(slot));
    const resourceName = resourceNames.get(binding.resource_id) ?? "共享资源";
    const ownerLabels = owners.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? "相关技能");
    const missingLabels = missing.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? "相关技能");
    notes.push(missing.length > 0
      ? `共享资源「${resourceName}」涉及${ownerLabels.join("、")}；当前范围缺少${missingLabels.join("、")}，建议一并纳入审核。`
      : `共享资源「${resourceName}」涉及${ownerLabels.join("、")}；相关技能已纳入本次审核。`);
  }

  for (const [decisionId, decisionValue] of Object.entries(record.draft.approved_mechanic_decisions ?? {})) {
    const decision = asRecord(decisionValue);
    const rules = Array.isArray(decision?.rules) ? decision.rules : [];
    for (const value of rules) {
      const rule = asRecord(value);
      const sources = Array.isArray(rule?.sources) ? rule.sources : [];
      const sourceSlots = new Set<string>();
      if (typeof rule?.skill_slot === "string") sourceSlots.add(rule.skill_slot);
      for (const sourceValue of sources) {
        const source = asRecord(sourceValue);
        const path = Array.isArray(source?.path) ? source.path : [];
        if (path[0] === "skills" && typeof path[1] === "string") sourceSlots.add(path[1]);
      }
      const affected = [...sourceSlots].filter((slot) => selected.has(slot));
      if (affected.length === 0) continue;
      const constellation = asSafeText(rule?.constellation_id);
      const affectedLabels = affected.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? "相关技能");
      notes.push(
        `${constellation ? `${constellation} ` : "已批准的"}机制决定引用${affectedLabels.join("、")}的来源文本；如内容变化，来源指纹会重新校验，旧决定不会被静默沿用。`,
      );
      // One representative rule is enough to explain the dependency group.
      break;
    }
    void decisionId;
  }

  return [...new Set(notes)];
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
type DraftLoadFailure = SavedDraftSelection & {
  characterId: string | null;
  status: "loading" | "failed";
  message?: string;
};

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
  {id: "numbers", label: "数值校准与待设计目标"},
  {id: "review", label: "审核定稿"},
];

type AuthoringProductStepStatus =
  | "NOT_DESIGNED"
  | "AI_PENDING_REVIEW"
  | "FILLED_WITH_ISSUES"
  | "PASSED_CURRENT_VALIDATION"
  | "RUNTIME_VALIDATION_REQUIRED"
  | "WAITING_CALIBRATION"
  | "WAITING_HUMAN_REVIEW"
  | "FINALIZED";

const AUTHORING_PRODUCT_STEP_STATUS_LABELS: Record<AuthoringProductStepStatus, string> = {
  NOT_DESIGNED: "待设计",
  AI_PENDING_REVIEW: "AI 已生成 · 待审核",
  FILLED_WITH_ISSUES: "已填写 · 有问题",
  PASSED_CURRENT_VALIDATION: "通过当前校验",
  RUNTIME_VALIDATION_REQUIRED: "仍需 Runtime 验证",
  WAITING_CALIBRATION: "初始值已生成 · 待校准",
  WAITING_HUMAN_REVIEW: "待人工审核",
  FINALIZED: "已定稿",
};
const COMBAT_ROSTER_TIMEOUT_MS = 12_000;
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
  typed_text_review?: CombatV6TypedTextReview;
};

function identityDisplay(field: keyof typeof COMBAT_IDENTITY_LABELS, value: unknown): string {
  const text = typeof value === "string" ? value : "";
  return COMBAT_IDENTITY_LABELS[field][text] ?? (text.includes("_") ? "待确认的既有定位" : text || "待确定");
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

const COMPARISON_KIND_LABELS: Record<SkillSlotComparison["kind"], string> = {
  unchanged: "未变化",
  changed: "已变化",
  only_before: "仅当前设计有",
  only_after: "仅 AI 方案有",
};

function SkillComparisonColumn({title, side}: {title: string; side: SkillSlotComparison["before"]}) {
  const stateLabel = side.state === "DEFINED" ? side.name || "未命名"
    : side.state === "NO_SKILL" ? "未配置"
      : side.state === "UNRESOLVED" ? "待设计" : "未提供";
  return <article>
    <span>{title}</span>
    <h3>{stateLabel}</h3>
    {side.description && <p>{side.description}</p>}
    {side.effectLines.length > 0 && <ul>{side.effectLines.map((line) => <li key={line}>{line}</li>)}</ul>}
    {side.parameterLines.length > 0 && <small>{side.parameterLines.join(" · ")}</small>}
  </article>;
}

function SkillKitComparisonView({
  comparison,
  beforeTitle = "当前设计",
}: {
  comparison: SkillKitComparison;
  beforeTitle?: string;
}) {
  return <div aria-label="技能组对比" data-testid="skillkit-comparison">
    <p className="combat-stage-guidance">左右两侧是同一角色的{beforeTitle}与 AI 提案。这里只列出字段差异，不判断强度、手感或契合度。</p>
    {comparison.slots.map((slot) => {
      const label = SLOTS.find((item) => item.id === slot.slot)?.label ?? slot.slot;
      return <section key={slot.slot} className="combat-kit-comparison-slot" data-change={slot.kind}>
        <header>
          <h4>{label}</h4>
          <span>{COMPARISON_KIND_LABELS[slot.kind]}</span>
          {slot.changedFields.length > 0 && <small>变化字段：{slot.changedFields.join("、")}</small>}
        </header>
        <div className="combat-ai-scope-diff">
          <SkillComparisonColumn title={beforeTitle} side={slot.before} />
          <SkillComparisonColumn title="AI 方案" side={slot.after} />
        </div>
        {slot.parameterChanges.length > 0 && <ul className="combat-kit-comparison-params">
          {slot.parameterChanges.map((change) => <li key={change.label}>{change.label}：{change.before} → {change.after}</li>)}
        </ul>}
        {slot.kind !== "unchanged" && <details><summary>技术详情</summary>
          <p>{beforeTitle}</p><code>{slot.technicalText.before}</code>
          <p>AI 方案</p><code>{slot.technicalText.after}</code>
        </details>}
      </section>;
    })}
  </div>;
}

function SkillNamingReviewList({skills}: {skills: ReadonlyArray<{label: string; name: string | null}>}) {
  const notices = presentSkillNamingReview(skills);
  if (notices.length === 0) return null;
  return <aside className="combat-stage-guidance" role="status" aria-label="技能命名质量提示">
    <strong>命名质量提示（仅供参考，不影响校验与定稿）</strong>
    <ul>{notices.map((notice) => <li key={notice.code}>
      <strong>{notice.title}</strong>：{notice.message} {notice.suggestion}
    </li>)}</ul>
  </aside>;
}

function StructuredEffectSummary({effect, index, label}: {effect: unknown; index: number; label?: string}) {
  const presentation: ActionPresentation = presentStructuredEffect(effect);
  return <article className="combat-readable-action" data-testid="readable-mechanic">
    <strong>{index + 1}. {label ? `${label} · ` : ""}{presentation.title}</strong>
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
    {change.typed_text_review && <section className="combat-review-section" aria-label="采纳时的人工审核记录" data-testid="applied-typed-review">
      <strong>采纳时的人工审核记录：{typedReviewStatusLabel(change.typed_text_review.status)}</strong>
      {change.typed_text_review.typed_mappings.map((mapping, index) => <article key={index}>
        <p>核对的玩法效果：{mapping.claim}</p>
        <p>对应 Typed 字段：{mapping.typed_paths.map((path) => <code key={path}>{path}</code>)}</p>
        <p>审核依据：{mapping.evidence}</p>
      </article>)}
      {change.typed_text_review.rationale && <p>{change.typed_text_review.rationale}</p>}
      <small>提案审核绑定 Draft r{change.typed_text_review.draft_revision}；这是只读历史记录。</small>
    </section>}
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
  const hasMechanicSourceIssues = record.validation.issues.some((issue) =>
    issue.field_path.startsWith("skills.")
    || issue.field_path.startsWith("states.")
    || ["states", "typed_states", "typed_states_binding_fingerprint"].includes(issue.field_path),
  );
  if (
    currentStageBMechanicPreview(record)
    || unresolvedMechanicRecoverySources(record).length > 0
    || hasMechanicSourceIssues
  ) return "skills";
  if (record.validation.issues.some((issue) => issue.rule_code.startsWith("C3_FIXED_"))) return "constellations";
  const plan = record.completion_plan;
  if ((plan?.missing_skill_slots.length ?? record.missing_slots.length) > 0) return "skills";
  if (authoringNeedsConstellations(record)) return "constellations";
  if (
    authoringNeedsNumericValues(record)
    || (record.numeric_target_catalog?.unresolved_targets.length ?? 0) > 0
    || record.validation.issues.some((issue) => issue.field_path.startsWith("numeric."))
  ) return "numbers";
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

function runtimeGapDetailText(value: unknown): string | null {
  if (typeof value === "string") return value.trim() || null;
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) {
    const items = value.filter((item) => typeof item === "string" && item.trim());
    return items.length ? items.join("、") : null;
  }
  return null;
}

function legalQuickBindEventsForAction(slot: CombatSkillSlotV2, kind: string): string[] {
  if (slot === "support") {
    return ["damage", "heal", "shield", "resource_gain", "resource_spend", "state_apply", "state_clear"].includes(kind)
      ? ["legal_support_switch"]
      : [];
  }
  if (["damage", "heal", "shield", "resource_gain", "state_consume"].includes(kind)) {
    return slot === "r" && kind === "damage" ? ["on_use", "direct_hit"] : ["direct_hit"];
  }
  if (kind === "resource_spend" || kind === "state_apply") {
    return ["on_use", "direct_hit"];
  }
  if (kind === "state_clear") {
    return ["target_invalidated", "direct_hit", "on_use"];
  }
  return [];
}

function RuntimeGapList({
  gaps,
  onSelectSkill,
  draftSkills,
  busy = false,
  onQuickFixGap,
}: {
  gaps: unknown[];
  onSelectSkill?: (slot: CombatSkillSlotV2) => void;
  draftSkills?: Record<string, AuthoringDraftSkill | undefined>;
  busy?: boolean;
  onQuickFixGap?: (slot: CombatSkillSlotV2, actionIndex: number, eventKey: string) => void;
}) {
  return <ul>{gaps.map((rawGap, index) => {
    const gap = isObject(rawGap) ? rawGap : {};
    const fieldPath = typeof gap.field_path === "string" ? gap.field_path : "";
    const ruleCode = String(gap.rule_code ?? gap.gap_id ?? "RUNTIME_GAP");
    const message = typeof gap.message === "string" ? gap.message : "当前 Runtime 无法执行或验证该机制。";
    const slot = skillSlotFromDiagnosticPath(fieldPath);
    const slotEntry = slot ? SLOTS.find((item) => item.id === slot) : null;
    const actionIndexMatch = fieldPath.match(/\.actions\[(\d+)\]/);
    const actionIndex = actionIndexMatch ? Number(actionIndexMatch[1]) : null;
    const mainActionList = slot && draftSkills?.[slot]?.typed_mechanic
      ? (asRecord(draftSkills[slot]?.typed_mechanic)?.actions)
      : null;
    const actionRecord = actionIndex !== null && Array.isArray(mainActionList)
      ? asRecord(mainActionList[actionIndex])
      : null;
    const actionKind = typeof actionRecord?.kind === "string" ? actionRecord.kind : "";
    const isMainGap = ruleCode === "ACTION_RUNTIME_EVENT_GAP" && slot !== null && actionIndex !== null && fieldPath.includes(".main.actions[");
    const quickBindEvents = isMainGap ? legalQuickBindEventsForAction(slot, actionKind) : [];
    const hint = ruleCode === "GENERIC_MECHANIC_PROGRAM_MISSING"
      ? "处理方式：不影响创作定稿，勾选下方接受缺口即可继续；Runtime 编译是独立后续步骤。"
      : ruleCode === "ACTION_RUNTIME_EVENT_GAP"
        ? "处理方式：可直接一键绑定合法触发事件并保存（0 次模型调用），也可先勾选下方接受缺口直接定稿。"
        : null;
    const detailFields: Array<[string, unknown]> = [
      ["缺失能力", gap.missing_capability],
      ["关联机制", gap.affected_mechanisms ?? gap.feature_ids],
      ["技能位置", gap.affected_skill_paths ?? gap.skill_slot],
      ["触发事件", gap.event_type],
      ["缺失动作或事件", gap.missing_event_or_action ?? gap.unrepresented_part],
      ["静态审核", gap.static_review_allowed === true ? "可以继续；这不代表 Runtime 已通过" : gap.static_review_allowed],
      ["Runtime 状态", gap.runtime_status],
      ["需要 Runtime 扩展", gap.requires_runtime_extension],
      ["需要设计决策", gap.design_decision_required],
      ["提案标记需要人工输入", gap.declared_human_input_required],
      ["建议", gap.recommended_extension],
      ["代码与测试证据", gap.evidence],
    ];
    const details = detailFields.flatMap(([label, rawValue]) => {
      const value = runtimeGapDetailText(rawValue);
      return value ? [{label, value}] : [];
    });
    return <li key={`${ruleCode}:${fieldPath}:${index}`}>
      <p>{message}</p>
      {hint && <p className="combat-runtime-gap-hint">
        <span>{hint}</span>
        <span style={{display: "inline-flex", flexWrap: "wrap", gap: "8px", alignItems: "center"}}>
          {isMainGap && onQuickFixGap && quickBindEvents.map((eventKey, eventIdx) => (
            <button
              key={eventKey}
              className={eventIdx === 0 ? "button-primary" : "button-secondary"}
              type="button"
              disabled={busy}
              data-testid={`review-quick-fix-gap-${slot}-${actionIndex}-${eventKey}`}
              onClick={() => onQuickFixGap(slot, actionIndex, eventKey)}
            >{quickBindEvents.length === 1
              ? `一键修复并保存（${STRUCTURED_EVENT_LABELS[eventKey] ?? eventKey}）`
              : `一键设为「${STRUCTURED_EVENT_LABELS[eventKey] ?? eventKey}」并保存`}</button>
          ))}
          {slotEntry && onSelectSkill && <button className="button-ghost" type="button" onClick={() => onSelectSkill(slotEntry.id)}>前往{slotEntry.label}</button>}
        </span>
      </p>}
      {details.length > 0 && <details>
        <summary>能力缺口、审核边界与证据</summary>
        <dl>{details.map((item) => <div key={item.label}><dt>{item.label}</dt><dd>{item.value}</dd></div>)}</dl>
      </details>}
    </li>;
  })}</ul>;
}

type ReviewIssueGuidance = {
  location: string;
  howToFix: string;
  actionLabel?: string;
  onAction?: () => void;
};

function describeReviewIssue(
  issue: {field_path: string; rule_code: string; message: string},
  record: AuthoringDraftRecord,
  handlers: {
    onNavigate: (step: AuthoringProductStep) => void;
    onSelectConstellation: (id: string) => void;
    onSelectSkill?: (slot: CombatSkillSlotV2) => void;
  },
): ReviewIssueGuidance {
  const path = issue.field_path || "";
  const code = issue.rule_code || "";
  const slot = skillSlotFromDiagnosticPath(path);
  const slotEntry = slot ? SLOTS.find((item) => item.id === slot) : null;
  const skillName = slot ? record.draft.skills[slot]?.name : null;
  const constellationMatch = path.match(/\b(C[1-6])\b/i);
  const constellationId = constellationMatch ? constellationMatch[1].toUpperCase() : null;

  if (code === "TYPED_MECHANIC_CONTRACT_INVALID") {
    const isReceiptIssue = issue.message.includes("receipt_ref")
      || issue.message.includes("dynamic_resource_scaling_v1")
      || issue.message.includes("ALL_AVAILABLE");
    return {
      location: slotEntry ? `${slotEntry.label}${skillName ? ` · ${skillName}` : ""}` : "结构化机制",
      howToFix: isReceiptIssue
        ? "打开该技能的「专业详情 → 机制动作」：在「消耗策略」切换为「固定消耗（清除收据）」并保存（零调用）；或点「AI 补全结构化字段」重生成合规动作（需确认模型调用）。"
        : "打开对应技能的「专业详情 → 机制动作」修正冲突字段并保存，或点「AI 补全结构化字段」重新生成。",
      actionLabel: slotEntry && handlers.onSelectSkill ? `前往${slotEntry.label}修复` : "前往技能编辑",
      onAction: () => {
        if (slotEntry && handlers.onSelectSkill) handlers.onSelectSkill(slotEntry.id);
        else handlers.onNavigate("skills");
      },
    };
  }

  if (code === "TYPED_MECHANIC_SOURCE_MISSING" || code === "TYPED_MECHANIC_SOURCE_STALE" || code === "FIELD_REQUIRED") {
    if (slotEntry) {
      return {
        location: `${slotEntry.label}${skillName ? ` · ${skillName}` : ""}`,
        howToFix: "打开该技能补全或重新确认结构化机制动作，并点击「保存草稿」。",
        actionLabel: `前往${slotEntry.label}`,
        onAction: () => handlers.onSelectSkill ? handlers.onSelectSkill(slotEntry.id) : handlers.onNavigate("skills"),
      };
    }
  }

  if (code.startsWith("TYPED_STATES_") || path.startsWith("states.")) {
    return {
      location: "状态定义",
      howToFix: "打开技能编辑器底部「状态与资源结构」，补全或重新确认对应状态定义并保存。",
      actionLabel: "前往状态定义",
      onAction: () => handlers.onNavigate("skills"),
    };
  }

  if (constellationId || path.includes("constellations")) {
    return {
      location: constellationId ? `六命座 · ${constellationId}` : "六命座",
      howToFix: "打开对应命座补全或按提示修改名称/效果并保存。",
      actionLabel: constellationId ? `前往 ${constellationId}` : "前往六命座",
      onAction: () => constellationId ? handlers.onSelectConstellation(constellationId) : handlers.onNavigate("constellations"),
    };
  }

  if (
    code.startsWith("NUMERIC_")
    || code === "GROWTH_CURVE_INCOMPLETE"
    || code === "ACCEPTED_NUMERIC_DRAFT_REQUIRED"
    || path.startsWith("numeric.")
  ) {
    return {
      location: slotEntry ? `数值参数 · ${slotEntry.label}` : "数值参数",
      howToFix: "前往「成长与命座 → 数值参数」补齐缺失数值、重新生成或核对参数绑定。",
      actionLabel: "前往数值参数",
      onAction: () => handlers.onNavigate("numbers"),
    };
  }

  if (slotEntry) {
    return {
      location: `${slotEntry.label}${skillName ? ` · ${skillName}` : ""}`,
      howToFix: "前往对应技能检查相关文字与结构化机制并保存。",
      actionLabel: `前往${slotEntry.label}`,
      onAction: () => handlers.onSelectSkill ? handlers.onSelectSkill(slotEntry.id) : handlers.onNavigate("skills"),
    };
  }

  return {
    location: path || "当前草稿",
    howToFix: "展开下方技术路径查看具体字段，回到对应标签页修改并保存。",
    actionLabel: "返回技能编辑",
    onAction: () => handlers.onNavigate("skills"),
  };
}

type SavedAuthoringDraftCommands = {
  save: () => Promise<boolean>;
  discard: () => void;
};

function currentStageBMechanicPreview(record: AuthoringDraftRecord): NonNullable<AuthoringDraftRecord["typed_mechanic_preview"]> | null {
  const preview = record.typed_mechanic_preview;
  return preview
    && preview.run_id === record.draft.run_id
    && preview.source_revision === record.revision
    ? preview
    : null;
}

function historicalSourceExcerpt(sourceText: string, maxCharacters = 48): string {
  const normalized = sourceText.replace(/\s+/g, " ").trim();
  const characters = Array.from(normalized);
  return characters.length > maxCharacters
    ? `${characters.slice(0, maxCharacters).join("")}…`
    : normalized;
}

function unresolvedMechanicRecoverySources(record: AuthoringDraftRecord): NonNullable<AuthoringDraftRecord["mechanic_recovery_sources"]> {
  const preview = currentStageBMechanicPreview(record);
  const previewedSourceIds = new Set([
    ...Object.keys(preview?.skills ?? {}).map((slot) => `skills.${slot}`),
    ...(preview?.states ?? []).map((item) => `states.${item.source_index}`),
  ]);
  return (record.mechanic_recovery_sources ?? [])
    .filter((source) => !previewedSourceIds.has(source.source_id));
}

function createStructuredStateRows(draft: AuthoringDraftRecord["draft"]): StructuredStateRow[] {
  const typedStates = Array.isArray(draft.typed_states)
    ? draft.typed_states.map((item) => asRecord(item)).filter((item): item is Record<string, unknown> => item !== null)
    : [];
  const decisions = draft.approved_mechanic_decisions ?? {};
  const usedIndexes = new Set<number>();
  const stateRows: StructuredStateRow[] = [];
  const newStateRows: StructuredStateRow[] = [];
  for (const state of typedStates) {
    const stateId = typeof state.state_id === "string" ? state.state_id : "";
    const priorStateSource = Object.entries(decisions).find(([, decision]) =>
      decision.decision_type === "HISTORICAL_STATE_SOURCE"
      && decision.status === "APPLIED"
      && decision.kind === "state"
      && decision.state_id === stateId,
    );
    const decisionIndex = priorStateSource
      ? Number(priorStateSource[0].slice("historical_state_source:".length))
      : Number.NaN;
    const projection = structuredStateReadableProjection(state);
    const matchingIndex = Number.isInteger(decisionIndex) && draft.states[decisionIndex] === projection
      ? decisionIndex
      : draft.states.findIndex((text, index) => !usedIndexes.has(index) && text === projection);
    if (matchingIndex >= 0 && matchingIndex < draft.states.length && !usedIndexes.has(matchingIndex)) {
      usedIndexes.add(matchingIndex);
      stateRows.push({sourceIndex: matchingIndex, kind: "STATE", resourceId: "", state: structuredClone(state)});
    } else {
      newStateRows.push({sourceIndex: null, kind: "STATE", resourceId: "", state: structuredClone(state)});
    }
  }
  const historicalRows = draft.states.map((_, sourceIndex): StructuredStateRow => {
    const mappedState = stateRows.find((row) => row.sourceIndex === sourceIndex);
    if (mappedState) return mappedState;
    const decision = decisions[`historical_state_source:${sourceIndex}`];
    if (decision?.decision_type === "HISTORICAL_STATE_SOURCE" && decision.status === "APPLIED" && decision.kind === "resource") {
      return {sourceIndex, kind: "RESOURCE", resourceId: typeof decision.resource_id === "string" ? decision.resource_id : "", state: {state_id: "", name: "", purpose: "", lifecycle: ""}};
    }
    return {sourceIndex, kind: "UNRESOLVED", resourceId: "", state: {state_id: "", name: "", purpose: "", lifecycle: ""}};
  });
  return [...historicalRows, ...newStateRows];
}

function structuredStateReadableProjection(state: Record<string, unknown>): string {
  const eventToIntent: Record<string, string> = {
    on_use: "activation", direct_hit: "direct_hit", legal_support_switch: "support_entry",
    state_consumed: "state_consumed", next_actor_legal_direct_hit: "next_actor_direct_hit",
    target_invalidated: "target_invalidated", axis_first_beat_bonus: "first_axis_beat",
    axis_second_beat_bonus: "second_axis_beat",
  };
  const expiresOn = typeof state.expires_on === "string" ? state.expires_on : "";
  return [
    state.state_id,
    state.name,
    state.purpose,
    state.lifecycle,
    typeof state.expires_on_intent === "string" ? state.expires_on_intent : eventToIntent[expiresOn],
  ].filter((part): part is string => typeof part === "string" && part.trim().length > 0).join(" · ");
}

function nextStructuredStateId(draft: AuthoringDraftRecord["draft"], rows: StructuredStateRow[]): string {
  const resources = Array.isArray(draft.core_concept?.resources) ? draft.core_concept.resources : [];
  const resourceIds = resources.map((item) => asRecord(item)?.resource_id).filter((id): id is string => typeof id === "string");
  const usedIds = new Set([
    ...resourceIds,
    ...rows.map((row) => row.state.state_id).filter((id): id is string => typeof id === "string"),
  ]);
  let ordinal = 1;
  while (usedIds.has(`manual_state_${ordinal}`)) ordinal += 1;
  return `manual_state_${ordinal}`;
}

function initialStructuredMechanic(skill: AuthoringDraftSkill | undefined): Record<string, unknown> {
  const saved = skill?.typed_mechanic ? asRecord(skill.typed_mechanic) : null;
  if (saved) return structuredClone(saved);
  const readableTrigger = skill?.trigger ?? "";
  const readableDescription = skill?.description ?? "";
  return {
    status: "DEFINED",
    name: skill?.name ?? "",
    description: readableDescription.length <= 120 ? readableDescription : "",
    input_type: null,
    trigger: readableTrigger.length <= 64 ? readableTrigger : "",
    role_in_loop: null,
    activation_cost_mode: null,
    actions: [],
    modes: [],
    numeric_fields: [],
  };
}

function requiredMechanicNumericField(activationCostMode: unknown): string | null {
  if (activationCostMode === "COOLDOWN") return "cooldown_seconds";
  if (activationCostMode === "CHARGES") return "charges";
  return null;
}

function mechanicNumericFields(mechanic: Record<string, unknown>): string[] {
  const declared = Array.isArray(mechanic.numeric_fields)
    ? mechanic.numeric_fields.filter((field): field is string => typeof field === "string")
    : [];
  const required = requiredMechanicNumericField(mechanic.activation_cost_mode);
  return [...new Set(required ? [...declared, required] : declared)];
}

function structuredEventsForAction(
  record: AuthoringDraftRecord,
  slot: CombatSkillSlotV2,
  action: Record<string, unknown>,
): string[] {
  const kind = typeof action.kind === "string" ? action.kind : "";
  if (!kind) return [];
  const operation = typeof action.state_operation === "string" ? action.state_operation : "";
  const contract = record.mechanic_contract;
  if (!contract) return [];
  const eventIds = contract.combinations.flatMap((combination) => {
    if (!combination.kind.includes(kind) || !combination.slots.includes(slot) || combination.mode === "required") return [];
    if (combination.state_operations.length && !combination.state_operations.includes(operation)) return [];
    // The legacy editor cannot supply the recast window or opening binding.
    // Keep an already bound event visible without enabling new partial bindings.
    return combination.machine_event.filter((event) =>
      (event !== "second_hit" && event !== "combat_start") || action.machine_event === event
    );
  });
  return [...new Set(eventIds)];
}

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

function skillKitReviewStateLabel(status: CombatSkillKitDraftRecord["review_state"]): string {
  if (status === "VALIDATED") return "审核记录已保存";
  if (status === "REJECTED") return "审核未通过";
  return "等待审核";
}

function rSkillStatusLabel(status: string): string {
  if (status === "DEFINED") return "已配置";
  if (status === "NO_SKILL") return "可选，未配置";
  return "待确认";
}

function savedDateLabel(value: string): string {
  return new Date(value).toLocaleString("zh-CN");
}

function characterSourceLabel(sourceWorld: string | undefined): string {
  if (sourceWorld === "local_canon") return "世界观正式角色";
  if (sourceWorld === "new_character") return "本机创作角色";
  if (sourceWorld) return "本地或测试角色";
  return "角色来源暂不可用";
}

function canonPublicationLabel(status: AuthoringDraftRecord["canon_publication_status"] | "UNAVAILABLE"): string {
  if (status === "RUNTIME_KIT_WRITTEN") return "可执行 SkillKit 已写回正式 Canon";
  if (status === "CREATIVE_DESIGN_WRITTEN") return "策划定稿已写入正式角色库（Canon）";
  if (status === "HISTORICAL_AUTHORING_RECORD") return "Canon 保留历史创作记录";
  if (status === "UNAVAILABLE") return "Canon 状态不可用";
  return "当前草稿尚未发布到正式 Canon";
}

function DraftSourceNotice({source}: {source: AuthoringDraftRecord["source_compatibility"]}) {
  if (!source) return null;
  const {profileNotice, associationNotice} = draftSourceNotices(source);
  if (!profileNotice && !associationNotice) return null;
  return <section
    className="combat-authoring-source-compatibility"
    role="status"
    data-source-compatibility={source.status}
    data-testid="authoring-source-compatibility"
  >
    <strong>{profileNotice ?? associationNotice}</strong>
    {source.changed_fields.length > 0 && <ul aria-label="角色来源变化字段">
      {source.changed_fields.map((change) => <li key={`${change.field_path}:${change.change_kind}`}>
        <code>{change.field_path}</code> · {change.change_kind === "ADDED" ? "新增" : change.change_kind === "REMOVED" ? "已移除" : "已变化"}
      </li>)}
    </ul>}
    {source.unverified_current_fields.length > 0 && <p>
      受上下文长度限制，以下字段未核验：{source.unverified_current_fields.join("、")}
    </p>}
    {profileNotice && associationNotice && <p>{associationNotice}</p>}
  </section>;
}

function SavedAuthoringDraftEditor({
  record,
  onSaved,
  onDirtyChange,
  onOpenRuntimeDraft,
  activeSkill,
  onSelectSkill,
  panel,
  onRegisterCommands,
  skillRevisionRun,
  skillRevisionSlot,
  skillRevisionProviderReady,
  skillRevisionProviderLabel,
  skillRevisionBlocked,
  onRunRefresh,
}: {
  record: AuthoringDraftRecord;
  onSaved: (saved: AuthoringDraftRecord) => void;
  onDirtyChange: (dirty: boolean) => void;
  onOpenRuntimeDraft?: (draftId: string) => void;
  activeSkill: CombatSkillSlotV2;
  onSelectSkill: (slot: CombatSkillSlotV2) => void;
  panel: "skills" | "growth";
  onRegisterCommands: (commands: SavedAuthoringDraftCommands | null) => void;
  skillRevisionRun: CombatDesignerGenerationRun | null;
  skillRevisionSlot: CombatSkillSlotV2;
  skillRevisionProviderReady: boolean;
  skillRevisionProviderLabel: string;
  skillRevisionBlocked: boolean;
  onRunRefresh: (run: CombatDesignerGenerationRun) => void;
}) {
  const [draftState, setDraftState] = useState(() => record.draft);
  const [revisionState, setRevisionState] = useState(record.revision);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [compiling, setCompiling] = useState(false);
  const [revisingSkill, setRevisingSkill] = useState(false);
  const [acceptedRuntimeGapKey, setAcceptedRuntimeGapKey] = useState<string | null>(null);
  const runtimeGapKey = `${record?.revision ?? ""}:${record?.runtime_gap_digest ?? ""}`;
  const acceptRuntimeGaps = acceptedRuntimeGapKey === runtimeGapKey;
  const setAcceptRuntimeGaps = (accepted: boolean) => setAcceptedRuntimeGapKey(accepted ? runtimeGapKey : null);
  const [message, setMessage] = useState("");
  const [confirmedMechanicTextSlots, setConfirmedMechanicTextSlots] = useState<string[]>([]);
  const [confirmStatesAsWording, setConfirmStatesAsWording] = useState(false);

  const draft = dirty ? draftState : record.draft;
  const revision = dirty ? revisionState : record.revision;

  function syncSavedRevision(saved: AuthoringDraftRecord) {
    setDraftState(saved.draft);
    setRevisionState(saved.revision);
    setDirty(false);
    onDirtyChange(false);
    setConfirmedMechanicTextSlots([]);
    onSaved({...record, ...saved});
  }

  const updateSkill = (
    slot: CombatSkillSlotV2,
    field: "name" | "description" | "trigger" | "actions",
    value: string,
  ) => {
    if (field === "trigger" || field === "actions") {
      setConfirmedMechanicTextSlots((current) => current.filter((item) => item !== slot));
    }
    setDraftState((current) => {
      const base = dirty ? current : record.draft;
      const existing = base.skills[slot] ?? {name: "", description: "", trigger: "", actions: []};
      const updatedSkill: AuthoringDraftSkill = field === "actions"
        ? {...existing, actions: value.split("\n")}
        : {...existing, [field]: value};
      const next = {
        ...base,
        skills: {...base.skills, [slot]: updatedSkill},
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
          : base.r_status === "NO_SKILL" ? "NO_SKILL" : "UNKNOWN";
      }
      return next;
    });
    setDirty(true);
    onDirtyChange(true);
    setMessage("");
  };

  const updateGrowthDraft = (update: (current: AuthoringDraftRecord["draft"]) => AuthoringDraftRecord["draft"]) => {
    setDraftState((current) => update(dirty ? current : record.draft));
    setDirty(true);
    onDirtyChange(true);
    setMessage("");
  };

  const save = async () => {
    if (!dirty) return true;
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
        return false;
      }
      const saved = await response.json() as AuthoringDraftRecord;
      syncSavedRevision(saved);
      setMessage(`已保存原草稿 · 修订 ${saved.revision}`);
      return true;
    } catch {
      setMessage("保存创作草稿时连接失败；当前输入仍保留。请检查服务后重试。");
      return false;
    } finally {
      setSaving(false);
    }
  };

  const discard = () => {
    setDraftState(record.draft);
    setRevisionState(record.revision);
    setDirty(false);
    onDirtyChange(false);
    setConfirmedMechanicTextSlots([]);
    setMessage("");
  };

  useEffect(() => {
    onRegisterCommands({save, discard});
    return () => onRegisterCommands(null);
  }, [onRegisterCommands, record, revision, draft, dirty, confirmedMechanicTextSlots]);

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
      setRevisionState(finalized.revision);
      setDirty(false);
      onDirtyChange(false);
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
        setRevisionState(updated.revision);
        onSaved(updated);
      }
      const runtimeDraftId = (body as {runtime_draft?: {draft_id?: string}}).runtime_draft?.draft_id;
      setMessage(runtimeDraftId
        ? "Runtime 候选已编译；尚未执行验证，也未写入 Canon。"
        : "Runtime 候选已编译；尚未执行验证，也未写入 Canon。");
    } catch {
      setMessage("Runtime 编译请求失败；创作定稿和原 Canon 保持不变。请检查服务后重试。");
    } finally {
      setCompiling(false);
    }
  };

  const coreConcept = draft.core_concept;

  return <section className="combat-authoring-draft" aria-label="已保存创作草稿" data-draft-id={record.draft_id} data-workspace-panel={panel}>
    <header className="combat-authoring-header">
      <div>
        <p className="section-label">已保存创作草稿</p>
        <h2>{draft.character_name || "未命名角色"} · Combat 创作草稿</h2>
        <details>
          <summary>高级信息</summary>
          <dl>
            <dt>草稿 ID</dt><dd>{record.draft_id}</dd>
            <dt>修订</dt><dd>{revision}</dd>
            <dt>数据格式</dt><dd>{draft.schema_version}</dd>
          </dl>
        </details>
      </div>
      <span>R 技能：{rSkillStatusLabel(draft.r_status)}</span>
    </header>
    <DraftSourceNotice source={record.source_compatibility} />
    <section className="combat-creative-runtime-status" aria-label="创作定稿与 Runtime 状态">
      <strong>{record.creative_finalized ? "创作已定稿" : dirty ? "草稿有未保存修改" : "草稿已保存"}</strong>
      <p>Studio 创作状态与 Runtime：{runtimeStatusLabel(record.runtime_status)}。</p>
      <p aria-label="Canon 发布状态">{canonPublicationLabel(record.canon_publication_status)}</p>
      {record.runtime_gaps && record.runtime_gaps.length > 0 && <details>
        <summary>Runtime 缺口（{record.runtime_gaps.length}）</summary>
        <RuntimeGapList gaps={record.runtime_gaps} />
      </details>}
      {!record.creative_finalized && record.runtime_gaps && record.runtime_gaps.length > 0 && <label>
        <input type="checkbox" checked={acceptRuntimeGaps} disabled={saving || finalizing} onChange={(event) => setAcceptRuntimeGaps(event.target.checked)} />
        我接受以上 Runtime 缺口作为实现阶段待办；这不代表机制已执行或验证通过
      </label>}
      {!record.creative_finalized && <button className="button-primary" type="button" disabled={saving || finalizing || compiling || revisingSkill || dirty || record.validation.status !== "PASSED" || Boolean(record.runtime_gaps?.length && !acceptRuntimeGaps)} onClick={() => void finalizeCreativeDesign()}>
        {finalizing ? "正在保存创作定稿…" : "确认创作定稿"}
      </button>}
      {record.creative_finalized && <details className="combat-runtime-advanced-actions">
        <summary>高级操作 · Runtime 候选</summary>
        <p>编译会创建独立的 Runtime 候选；实际验证与正式 Canon 写回仍需分别完成。</p>
        <div className="combat-review-actions">
          <button className="button-secondary" type="button" disabled={compiling || dirty || revisingSkill} onClick={() => void compileRuntimeCandidate()}>
            {compiling ? "正在编译 Runtime 候选…" : record.runtime_candidate ? "重新编译 Runtime 候选" : "编译为 Runtime 候选"}
          </button>
          {record.runtime_candidate && <button className="button-secondary" type="button" disabled={!onOpenRuntimeDraft || dirty} onClick={() => onOpenRuntimeDraft?.(record.runtime_candidate!.draft_id)}>
            打开 Runtime 验证
          </button>}
        </div>
      </details>}
    </section>
    <section className="combat-review-concept" aria-label="保存的核心玩法">
      <h3>核心玩法</h3>
      <AuthoringConceptSummary concept={coreConcept} />
      <details>
        <summary>人物定位</summary>
        <p>{identityDisplay("element", draft.combat_identity.element)} · {identityDisplay("combat_profession", draft.combat_identity.combat_profession)} · {identityDisplay("team_role", draft.combat_identity.team_role)}</p>
      </details>
    </section>
    <section className="combat-authoring-saved-states" aria-label="保存的状态定义">
      <h3>状态 · {draft.states.length} 项</h3>
      {draft.states.length > 0
        ? <ul>{draft.states.map((state, index) => <li key={`${state}-${index}`}>{state}</li>)}</ul>
        : <p>没有已保存的状态定义。</p>}
    </section>
    {skillRevisionRun && <V6SkillRevisionWorkspace
      key={skillRevisionRun.run_id}
      draft={record}
      run={skillRevisionRun}
      preferredSlot={skillRevisionSlot}
      providerReady={skillRevisionProviderReady}
      providerLabel={skillRevisionProviderLabel}
      disabled={dirty || saving || finalizing || compiling || skillRevisionBlocked}
      onBusyChange={setRevisingSkill}
      onSaved={syncSavedRevision}
      onRunRefresh={onRunRefresh}
    />}
    {panel === "skills" ? <section aria-label="编辑保存的技能" data-testid="authoring-skill-editor">
      <div className="combat-skill-editor-layout">
        <nav className="combat-slot-list" aria-label="技能槽">
          {SLOTS.map(({id, label}) => {
            const skill = draft.skills[id];
            const complete = Boolean(skill?.name.trim() && skill.description.trim() && skill.trigger.trim() && skill.actions.some((action) => action.trim()));
            const status = id === "r" && draft.r_status === "NO_SKILL" ? "不配置"
              : complete ? skill?.name || "已填写" : "待设计";
            return <button type="button" key={id} className={activeSkill === id ? "selected" : ""} aria-current={activeSkill === id ? "page" : undefined} onClick={() => onSelectSkill(id)}>
              <span className="combat-slot-label">{label}</span><span className="combat-slot-name">{status}</span>
            </button>;
          })}
        </nav>
        {(() => {
          const {label} = SLOTS.find((slot) => slot.id === activeSkill) ?? SLOTS[0];
          const skill = draft.skills[activeSkill] ?? {name: "", description: "", trigger: "", actions: []};
          const prior = record.draft.skills[activeSkill];
          const mechanicTextChanged = Boolean(prior && (
            prior.trigger !== skill.trigger
            || JSON.stringify(prior.actions) !== JSON.stringify(skill.actions)
          ));
          return <fieldset className="combat-authoring-skill-editor combat-skill-editor-card" disabled={saving || revisingSkill}>
            <legend>{label}{activeSkill === "r" ? ` · ${draft.r_status}` : ""}</legend>
            <label>技能名称<input aria-label={`${label}创作名称`} data-diagnostic-path={`skills.${activeSkill}.name`} value={skill.name} onChange={(event) => updateSkill(activeSkill, "name", event.target.value)} /></label>
            <label>技能说明<textarea aria-label={`${label}创作描述`} data-diagnostic-path={`skills.${activeSkill}.description`} value={skill.description} onChange={(event) => updateSkill(activeSkill, "description", event.target.value)} /></label>
            <label>触发条件<textarea aria-label={`${label}创作触发`} data-diagnostic-path={`skills.${activeSkill}.trigger`} value={skill.trigger} onChange={(event) => updateSkill(activeSkill, "trigger", event.target.value)} /></label>
            <label>机制与效果（每行一项）<textarea aria-label={`${label}创作动作`} data-diagnostic-path={`skills.${activeSkill}.actions`} value={skill.actions.join("\n")} onChange={(event) => updateSkill(activeSkill, "actions", event.target.value)} /></label>
            {skill.typed_mechanic && <label><input
              type="checkbox"
              checked={confirmedMechanicTextSlots.includes(activeSkill)}
              disabled={saving || !mechanicTextChanged}
              onChange={(event) => setConfirmedMechanicTextSlots((current) => event.target.checked
                ? [...new Set([...current, activeSkill])]
                : current.filter((slot) => slot !== activeSkill))}
            />确认触发条件／动作仅为措辞调整，保留现有结构化机制</label>}
          </fieldset>;
        })()}
      </div>
    </section> : <AuthoringGrowthWorkspace draft={draft} updateDraft={updateGrowthDraft} disabled={saving || revisingSkill} />}
    <footer className="combat-authoring-footer">
      <span>{dirty ? `修订 ${revision} · 有未保存修改` : `修订 ${revision} · 已保存`}</span>
      <button className="button-primary" type="button" disabled={saving || revisingSkill || !dirty} onClick={() => void save()}>
        {saving ? "正在保存…" : "保存原创作草稿"}
      </button>
    </footer>
    {message && <p role={message.includes("失败") || message.includes("变化") ? "alert" : "status"}>{message}</p>}
  </section>;
}

function formatConstellation3FixedEffect(draft: AuthoringDraftRecord["draft"]): string {
  const includeR = draft.r_status === "DEFINED";
  const labelFor = (slot: CombatSkillSlotV2, fallback: string) => {
    const name = draft.skills[slot]?.name?.trim();
    return name ? `「${name}」` : fallback;
  };
  const boosted = includeR
    ? [
      labelFor("basic_attack", "普通攻击"),
      labelFor("e", "E 技能"),
      labelFor("q", "Q 技能"),
      labelFor("r", "R 技能"),
    ]
    : [
      labelFor("basic_attack", "普通攻击"),
      labelFor("e", "E 技能"),
      labelFor("q", "Q 技能"),
    ];
  // Match format_constellation_3_fixed_effect: the empty template uses the canonical spaced slot labels.
  const blankSkills = Object.keys(draft.skills).length === 0;
  const joiner = blankSkills ? "和 " : "和";
  const joinedBoosted = `${boosted.slice(0, -1).join("、")}${joiner}${boosted[boosted.length - 1]}`;
  const excluded = blankSkills ? "被动与 Support " : `${labelFor("passive", "被动")}与${labelFor("support", "Support")}`;
  return `${joinedBoosted}的等级分别提高 3 级；技能等级最高不超过 15 级。${excluded}不受影响。`;
}

function initializeConstellationTemplates(draft: AuthoringDraftRecord["draft"]): AuthoringDraftRecord["draft"] {
  if (authoringConstellations(draft).length > 0) return draft;
  const includeR = draft.r_status === "DEFINED";
  const numeric = draft.numeric ?? {schema_version: "combat_authoring_numeric_ir_v1" as const, values: [], constellations: [], rotations: []};
  const c3Effect = formatConstellation3FixedEffect(draft);
  return {
    ...draft,
    numeric: {
      ...numeric,
      constellations: REQUIRED_AUTHORING_CONSTELLATION_IDS.map((id) => ({
        id,
        name: "",
        effect: id === "C3" ? c3Effect : "",
        ...(id === "C3" ? {progression_modifiers: {skill_level_bonus: 3, skill_slots: includeR ? ["basic_attack", "e", "q", "r"] : ["basic_attack", "e", "q"]}} : {}),
      })),
    },
  };
}

function AuthoringGrowthWorkspace({
  draft,
  updateDraft,
  disabled,
}: {
  draft: AuthoringDraftRecord["draft"];
  updateDraft: (update: (current: AuthoringDraftRecord["draft"]) => AuthoringDraftRecord["draft"]) => void;
  disabled: boolean;
}) {
  const constellations = draft.numeric?.constellations ?? [];
  return <section className="combat-growth-workspace" aria-label="Authoring Draft 成长与命座" data-testid="authoring-growth-workspace">
    <header className="combat-module-section-heading">
      <div><p className="section-label">成长与命座</p><h2>当前策划草稿的成长设计</h2></div>
      <span className="combat-status-pill">{constellations.length}/6 命座</span>
    </header>
    {draft.standard_growth_curve && <details className="combat-growth-curves">
      <summary>等级成长规则</summary>
      <pre className="combat-json-readonly">{JSON.stringify(draft.standard_growth_curve, null, 2)}</pre>
    </details>}
    {Object.keys(draft.skill_growth_curves).length > 0 && <details className="combat-growth-curves">
      <summary>技能成长曲线 · {Object.keys(draft.skill_growth_curves).length} 项</summary>
      <pre className="combat-json-readonly">{JSON.stringify(draft.skill_growth_curves, null, 2)}</pre>
    </details>}
    {constellations.length > 0 ? <div className="combat-constellation-workspace">
      {constellations.map((item, index) => <article className="combat-constellation-card" key={`${item.id}:${index}`}>
        <header><strong>{item.id || `C${index + 1}`}</strong><span>已保存策划效果</span></header>
        <label>命座名称<input
          aria-label={`${item.id || `C${index + 1}`}命座名称`}
          value={item.name}
          disabled={disabled}
          onChange={(event) => updateDraft((current) => ({
            ...current,
            numeric: current.numeric ? {
              ...current.numeric,
              constellations: current.numeric.constellations.map((value, valueIndex) => valueIndex === index ? {...value, name: event.target.value} : value),
            } : null,
          }))}
        /></label>
        <label>设计效果<textarea
          aria-label={`${item.id || `C${index + 1}`}命座效果`}
          rows={4}
          value={item.effect}
          readOnly={item.id === "C3"}
          disabled={disabled}
          onChange={(event) => updateDraft((current) => ({
            ...current,
            numeric: current.numeric ? {
              ...current.numeric,
              constellations: current.numeric.constellations.map((value, valueIndex) => valueIndex === index ? {...value, effect: event.target.value} : value),
            } : null,
          }))}
        /></label>
      </article>)}
    </div> : <div className="combat-empty-inline">
      <p>当前草稿尚无命座。完整策划文本可在方案审核中查看。</p>
      <button className="button-secondary" type="button" disabled={disabled} onClick={() => updateDraft(initializeConstellationTemplates)}>手动初始化 C1–C6 模板</button>
      <p>AI 命座与数值设计需要可校验的已采纳 Run 和结构化机制。关联任务不可用时仍可手动填写并保存。</p>
    </div>}
  </section>;
}

type AuthoringNameProposal = NonNullable<CombatDesignerGenerationRun["authoring_name_proposals"]>[number];
type AuthoringNameCandidate = AuthoringNameProposal["proposal"]["items"][number]["candidates"][number];

function nameCandidateAvailable(proposal: AuthoringNameProposal, candidate: AuthoringNameCandidate): boolean {
  const skillName = proposal.target_type === "skill" || proposal.target_type === "skill_group";
  return skillName ? candidate.eligibility === "AVAILABLE" : candidate.eligibility !== "INVALIDATED";
}

function constellationNameProposalForTarget(
  run: CombatDesignerGenerationRun,
  targetId: string,
): AuthoringNameProposal | null {
  const proposals = run.authoring_name_proposals ?? [];
  return proposals.find((proposal) => proposal.target_type === "constellation_group"
    && proposal.proposal.items.some((item) => item.target_id === targetId))
    ?? proposals.find((proposal) => proposal.target_type === "constellation" && proposal.target_id === targetId)
    ?? null;
}

function hasAppliedConstellationName(
  run: CombatDesignerGenerationRun,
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
type ProblemValidationLoadState = "READY" | "LOADING" | "FAILED" | "NOT_REQUIRED";
type AuthoringWorkflowSnapshot = {
  runId: string;
  draftId: string | null;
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
  unresolvedMechanicSourceCount: number;
  hasPendingStageBMechanicCandidate: boolean;
  hasPendingMechanicRecoveryProposal: boolean;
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
type MechanicRecoveryRequest = {
  id: number;
  runId: string;
  draftId: string;
  revision: number;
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
  generationBlocked,
  repairRequest,
  focusTarget,
  onRepairEvent,
  onDraftStatus,
  providerReady,
  guidedCompletionRequest,
  mechanicRecoveryRequest,
  onMechanicRecoveryRequestHandled,
  guidedCancelSignal,
  onStartNumericGeneration,
  onWorkflowSnapshot,
  onCompletionProgress,
  onRunRefresh,
  onOpenRuntimeDraft,
  onOpenGeneration,
  professionalDetailsInitiallyOpen = true,
  minimalWorkspace = false,
  moduleView,
  moduleFocus,
  onSavedRecord,
  onRegisterCommands,
  skillRevisionProviderLabel,
}: {
  run: CombatDesignerGenerationRun;
  moduleView?: CombatDesignerModuleView;
  moduleFocus?: string | null;
  minimalWorkspace?: boolean;
  onSavedRecord?: (saved: AuthoringDraftRecord) => void;
  onRegisterCommands?: (commands: SavedAuthoringDraftCommands | null) => void;
  skillRevisionProviderLabel?: string;
  initialDraftRecord?: AuthoringDraftRecord | null;
  generationBlocked: boolean;
  repairRequest: RepairRequest | null;
  focusTarget: DiagnosticTarget | null;
  onRepairEvent: (event: RepairEvent) => void;
  onDraftStatus: (status: RepairCenterStatus, message: string) => void;
  providerReady: boolean;
  guidedCompletionRequest: GuidedCompletionRequest | null;
  mechanicRecoveryRequest: MechanicRecoveryRequest | null;
  onMechanicRecoveryRequestHandled: (requestId: number) => void;
  guidedCancelSignal: number;
  onStartNumericGeneration: (redesignExisting: boolean) => void;
  onWorkflowSnapshot: (snapshot: AuthoringWorkflowSnapshot | null) => void;
  onCompletionProgress: (progress: GuidedCompletionProgress | null) => void;
  onRunRefresh: (run: CombatDesignerGenerationRun) => void;
  onOpenRuntimeDraft?: (draftId: string) => void;
  onOpenGeneration?: () => void;
  professionalDetailsInitiallyOpen?: boolean;
}) {
  const [record, setRecord] = useState<AuthoringDraftRecord | null>(initialDraftRecord ?? null);
  const [loadingDraft, setLoadingDraft] = useState(!initialDraftRecord);
  const [message, setMessage] = useState("");
  const [finalizeError, setFinalizeError] = useState("");
  const [busy, setBusy] = useState(false);
  const reviewNavigation = useAIReviewNavigation(run.run_id);
  const [formalDesignOpen, setFormalDesignOpen] = useState(false);
  const [acceptedRuntimeGapKey, setAcceptedRuntimeGapKey] = useState<string | null>(null);
  const runtimeGapKey = `${record?.revision ?? ""}:${record?.runtime_gap_digest ?? ""}`;
  const acceptRuntimeGaps = acceptedRuntimeGapKey === runtimeGapKey;
  const setAcceptRuntimeGaps = (accepted: boolean) => setAcceptedRuntimeGapKey(accepted ? runtimeGapKey : null);
  const [proposal, setProposal] = useState<{attempt_id?: string; slot: string; expected_revision: number; skill: AuthoringDraftSkill; compatibility_status?: "CURRENT" | "STALE"; repairIssueId?: string; repairInstruction?: string; repairFieldPath?: string | null} | null>(null);
  const [numericProposal, setNumericProposal] = useState<AuthoringNumericProposal | null>(null);
  const [numericProposalSelections, setNumericProposalSelections] = useState<Record<string, boolean>>({});
  const [confirmedMechanicTextSlots, setConfirmedMechanicTextSlots] = useState<string[]>([]);
  const [confirmStatesAsWording, setConfirmStatesAsWording] = useState(false);
  const [structuredMechanics, setStructuredMechanics] = useState<Record<string, Record<string, unknown>>>({});
  const [structuredMechanicSlots, setStructuredMechanicSlots] = useState<string[]>([]);
  const [confirmedStructuredMechanicSlots, setConfirmedStructuredMechanicSlots] = useState<string[]>([]);
  const [structuredStateRows, setStructuredStateRows] = useState<StructuredStateRow[]>([]);
  const [structuredStatesEdited, setStructuredStatesEdited] = useState(false);
  const [mechanicRecoveryProposalState, setMechanicRecoveryProposalState] = useState<MechanicRecoveryProposal | null>(null);
  const [dismissedMechanicRecoveryAttemptId, setDismissedMechanicRecoveryAttemptId] = useState<string | null>(null);
  const [mechanicRecoveryDecisions, setMechanicRecoveryDecisions] = useState<Record<string, MechanicRecoveryDecision>>({});
  const mechanicRecoveryProposal = record
    && mechanicRecoveryProposalState?.expected_revision === record.revision
    ? mechanicRecoveryProposalState
    : record
      && run.authoring_mechanic_recovery_proposal?.expected_revision === record.revision
      && run.authoring_mechanic_recovery_proposal.attempt_id !== dismissedMechanicRecoveryAttemptId
      ? run.authoring_mechanic_recovery_proposal
      : null;
  const setMechanicRecoveryProposal = (proposal: MechanicRecoveryProposal | null) => {
    if (!proposal) {
      setMechanicRecoveryProposalState(null);
      setDismissedMechanicRecoveryAttemptId(mechanicRecoveryProposal?.attempt_id ?? null);
      setMechanicRecoveryDecisions({});
      return;
    }
    setMechanicRecoveryProposalState(proposal);
    setDismissedMechanicRecoveryAttemptId(null);
    const previous = new Map(
      [...(mechanicRecoveryProposal?.skill_suggestions ?? []), ...(mechanicRecoveryProposal?.state_suggestions ?? [])]
        .map((item) => [item.source_id, JSON.stringify(item)]),
    );
    setMechanicRecoveryDecisions((decisions) => Object.fromEntries(
      [...proposal.skill_suggestions, ...proposal.state_suggestions].map((item) => [
        item.source_id,
        previous.get(item.source_id) === JSON.stringify(item) ? decisions[item.source_id] ?? "UNDECIDED" : "UNDECIDED",
      ]),
    ));
  };
  const [selectedMechanicAiField, setSelectedMechanicAiField] = useState<"role_in_loop" | "description" | "actions">("role_in_loop");
  const [stageBPreviewSlots, setStageBPreviewSlots] = useState<string[]>([]);
  const [stageBPreviewStateSourceIndexes, setStageBPreviewStateSourceIndexes] = useState<number[]>([]);
  const [stageBPreviewStatesConfirmed, setStageBPreviewStatesConfirmed] = useState(false);
  const structuredEditorRevision = useRef<string | null>(null);
  const stageBPreviewRunId = useRef<string | null>(null);
  const recordRef = useRef(record);
  recordRef.current = record;

  const [proposalConstellationEdits, setProposalConstellationEdits] = useState<Record<string, Partial<{name: string; effect: string}>>>({});
  const [nameProposalOverride, setNameProposalOverride] = useState<AuthoringNameProposal | null>(null);
  const [nameSelections, setNameSelections] = useState<Record<string, number>>({});
  const [groupNameDrafts, setGroupNameDrafts] = useState<Record<string, string>>({});
  const [groupNameTargetSelection, setGroupNameTargetSelection] = useState<Record<string, boolean>>({});
  const [nameStyleTheme, setNameStyleTheme] = useState("自由发挥");
  const [namePreference, setNamePreference] = useState("");
  const [namingIntent, setNamingIntent] = useState<"REDESIGN" | "POLISH">("REDESIGN");
  const [requestedProductStep, setRequestedProductStep] = useState<AuthoringProductStep | null>(() => {
    const pendingName = run.authoring_name_proposals?.[0];
    if (pendingName?.target_type === "constellation" || pendingName?.target_type === "constellation_group") return "constellations";
    if (pendingName || run.authoring_skill_proposals?.length) return "skills";
    const numeric = run.authoring_numeric_proposal;
    if (numeric && !isTerminalNumericProposalStatus(numeric.status)) {
    if (numeric?.target_constellation_id || numeric?.proposal_scope === "constellations") return "constellations";
      return "numbers";
    }
    return null;
  });
  const [professionalDetailsForcedSlot, setProfessionalDetailsForcedSlot] = useState<CombatSkillSlotV2 | null>(null);
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [selectedSkillSlot, setSelectedSkillSlot] = useState<CombatSkillSlotV2>(() => {
    const target = run.authoring_name_proposals?.[0]?.target_id ?? run.authoring_skill_proposals?.[0]?.slot;
    return target && SLOTS.some((slot) => slot.id === target) ? target as CombatSkillSlotV2 : "basic_attack";
  });
  const selectedSkillSlotRef = useRef(selectedSkillSlot);
  selectedSkillSlotRef.current = selectedSkillSlot;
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
  const initializedLegacyStageRun = useRef<string | null>(null);
  const initializedRecentChangeRun = useRef<string | null>(null);
  const [manualNumericTarget, setManualNumericTarget] = useState<string>("basic_attack");
  const [manualNumericCatalogTargetId, setManualNumericCatalogTargetId] = useState<string>("");
  const [manualNumericLabel, setManualNumericLabel] = useState("");
  const [manualNumericValue, setManualNumericValue] = useState("");
  const [manualNumericUnit, setManualNumericUnit] = useState("%");
  const manualNumericDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const diagnosticHighlightTimer = useRef<number | null>(null);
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
  const [mechanicReviewOverrideState, setMechanicReviewOverride] = useState<ConstellationModification | null>(null);
  const mechanicReviewOverride = mechanicReviewOverrideState
    && !run.authoring_constellation_modifications?.some((item) => item.attempt_id === mechanicReviewOverrideState.attempt_id)
    ? mechanicReviewOverrideState
    : null;
  const [adjustingMechanicReview, setAdjustingMechanicReview] = useState<string | null>(null);
  const handledGuidedCompletion = useRef<number | null>(null);
  const stopGuidedCompletion = useRef(false);
  const url = `/api/combat-designer/ai/generation-runs/${encodeURIComponent(run.run_id)}/authoring-draft`;
  useEffect(() => {
    if (!record) return;
    const revisionKey = `${record.draft_id}:${record.revision}`;
    if (structuredEditorRevision.current === revisionKey) return;
    structuredEditorRevision.current = revisionKey;
    setStructuredMechanics({});
    setStructuredMechanicSlots([]);
    setConfirmedStructuredMechanicSlots([]);
    setStructuredStateRows(createStructuredStateRows(record.draft));
    setStructuredStatesEdited(false);
    setStageBPreviewSlots([]);
    setStageBPreviewStateSourceIndexes([]);
    setStageBPreviewStatesConfirmed(false);
  }, [record?.draft_id, record?.revision]);
  useEffect(() => {
    const preview = record?.typed_mechanic_preview;
    if (
      !record
      || !preview
      || preview.run_id !== record.draft.run_id
      || preview.source_revision !== record.revision
      || stageBPreviewRunId.current === preview.run_id
    ) return;
    const frame = window.requestAnimationFrame(() => {
      if (dirty.current) {
        setMessage("Stage B 结构化候选已生成，但当前还有未保存编辑；保存或重新载入后再查看候选。");
        return;
      }
      const suggestions = Object.entries(preview.skills).filter(([slot]) => {
      const savedSkill = record.draft.skills[slot];
      return Boolean(savedSkill && savedSkill.typed_mechanic === null);
    });
    const candidateSlots = suggestions.map(([slot]) => slot);
    stageBPreviewRunId.current = preview.run_id;
    setStructuredMechanics((current) => ({
      ...current,
      ...Object.fromEntries(suggestions),
    }));
    setStructuredMechanicSlots((current) => [...new Set([...current, ...candidateSlots])]);
    setConfirmedStructuredMechanicSlots((current) => current.filter((slot) => !candidateSlots.includes(slot)));
    setStageBPreviewSlots(candidateSlots);

    if (preview.states.length > 0) {
      setStructuredStateRows((current) => {
        const suggestionsByIndex = new Map(preview.states.map((item) => [item.source_index, item]));
        const seenIndexes = new Set<number>();
        const rows = current.map((row) => {
          if (row.sourceIndex === null) return row;
          const suggestion = suggestionsByIndex.get(row.sourceIndex);
          if (!suggestion) return row;
          seenIndexes.add(row.sourceIndex);
          return {
            sourceIndex: row.sourceIndex,
            kind: "STATE" as const,
            resourceId: "",
            state: structuredClone(suggestion.typed_state),
          };
        });
        for (const suggestion of preview.states) {
          if (seenIndexes.has(suggestion.source_index)) continue;
          rows.push({
            sourceIndex: suggestion.source_index,
            kind: "STATE",
            resourceId: "",
            state: structuredClone(suggestion.typed_state),
          });
        }
        return rows;
      });
      setStageBPreviewStateSourceIndexes(preview.states.map((item) => item.source_index));
      setStageBPreviewStatesConfirmed(false);
      setStructuredStatesEdited(false);
    }
    dirty.current = candidateSlots.length > 0 || preview.states.length > 0;
    setMessage("Stage B 已生成结构化候选。候选只填入当前编辑器；请核对后显式确认并保存。");
    });
    return () => window.cancelAnimationFrame(frame);
  }, [record?.draft_id, record?.revision, record?.typed_mechanic_preview]);
  useEffect(() => {
    if (!onRegisterCommands) return;
    onRegisterCommands({
      save: async () => !dirty.current || Boolean(await save(true)),
      discard: () => {
        const saved = baseDraft.current;
        if (!saved) return;
        dirty.current = false;
        setRecord((current) => current ? {...current, draft: structuredClone(saved)} : current);
        setStructuredMechanics({});
        setStructuredMechanicSlots([]);
        setConfirmedStructuredMechanicSlots([]);
        setConfirmedMechanicTextSlots([]);
        setConfirmStatesAsWording(false);
        setStructuredStateRows(createStructuredStateRows(saved));
        setStructuredStatesEdited(false);
      },
    });
    return () => onRegisterCommands(null);
  });
  const nameProposal = nameProposalOverride
    && (nameProposalOverride.target_type !== "constellation" || nameProposalOverride.target_id === activeConstellationId)
    ? nameProposalOverride
    : run.authoring_name_proposals?.find((item) => item.target_type === "constellation" && item.target_id === activeConstellationId)
      ?? run.authoring_name_proposals?.find((item) => item.target_type === "constellation_group")
      ?? run.authoring_name_proposals?.[0] ?? null;
  const mechanicReviews = mechanicReviewOverride
    ? [mechanicReviewOverride, ...(run.authoring_constellation_modifications ?? []).filter((item) => item.attempt_id !== mechanicReviewOverride.attempt_id && item.target_id !== mechanicReviewOverride.target_id)]
    : run.authoring_constellation_modifications ?? [];
  const activeProductStep = requestedProductStep ?? derivedAuthoringProductStep(record);
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      if (moduleView === "skill_editor") {
        setRequestedProductStep("skills");
        if (moduleFocus === "mechanic-recovery") {
          (document.querySelector('[data-testid="mechanic-recovery-review"]')
            ?? document.querySelector('[data-testid="mechanic-recovery-entry"]'))?.scrollIntoView({block: "center"});
        } else if (typeof moduleFocus === "string") {
          const focusedSlot = skillSlotFromDiagnosticPath(moduleFocus);
          if (focusedSlot && SLOTS.some((item) => item.id === focusedSlot)) {
            setSelectedSkillSlot(focusedSlot as CombatSkillSlotV2);
            if (/(mechanic_ir|typed_mechanic|actions\[)/.test(moduleFocus)) {
              setProfessionalDetailsForcedSlot(focusedSlot as CombatSkillSlotV2);
            }
          }
        }
      } else if (moduleView === "growth") {
        setRequestedProductStep(moduleFocus === "authoring-numeric" || (
          moduleFocus !== "authoring-constellations" && record && !authoringNeedsConstellations(record)
        ) ? "numbers" : "constellations");
      } else if (moduleView === "review") setRequestedProductStep("review");
    });
    return () => window.cancelAnimationFrame(frame);
  }, [moduleView, moduleFocus]);
  useEffect(() => {
    if (!initialDraftRecord || dirty.current || initialDraftRecord.draft_id !== record?.draft_id
      || initialDraftRecord.revision <= record.revision) return;
    baseDraft.current = structuredClone(initialDraftRecord.draft);
    setRecord(initialDraftRecord);
  }, [initialDraftRecord, record?.draft_id, record?.revision]);
  // Publishing reports immediately. The revision effect also handles ordinary
  // saves, but the parent may have navigated away and never echo this revision.
  const lastNotifiedSave = useRef<{draftId: string; revision: number} | null>(null);
  const notifySavedRecord = useCallback((saved: AuthoringDraftRecord) => {
    if (!onSavedRecord) return;
    const last = lastNotifiedSave.current;
    if (last?.draftId === saved.draft_id && last.revision >= saved.revision) return;
    lastNotifiedSave.current = {draftId: saved.draft_id, revision: saved.revision};
    onSavedRecord(saved);
  }, [onSavedRecord]);
  useEffect(() => {
    if (record && initialDraftRecord?.draft_id === record.draft_id
      && record.revision > initialDraftRecord.revision && !dirty.current) notifySavedRecord(record);
  }, [record, initialDraftRecord?.draft_id, initialDraftRecord?.revision, notifySavedRecord]);
  useEffect(() => {
    if (!record || !numericProposal?.numeric_draft_saved) return;
    const frame = window.requestAnimationFrame(() => {
      const savedStep = window.sessionStorage.getItem(`combat-authoring-step:${record.draft_id}`);
      if (savedStep === "review") setRequestedProductStep("review");
    });
    return () => window.cancelAnimationFrame(frame);
  }, [record?.draft_id, numericProposal?.numeric_draft_saved]);
  useEffect(() => {
    const focus = pendingNumericIssueFocus;
    if (!focus || activeProductStep !== focus.step) return;
    const frame = window.requestAnimationFrame(() => {
      let target: HTMLElement | null = null;
      if (focus.stateIndex !== undefined) {
        const row = document.querySelector<HTMLElement>(`[data-state-source-index="${focus.stateIndex}"]`);
        target = row?.querySelector<HTMLElement>(
          focus.stateEditorField === "state-duration"
            ? '[data-diagnostic-path$="duration_seconds"]'
            : "[data-diagnostic-path]",
        ) ?? row;
      } else if (focus.path === "typed_states") {
        const editor = document.querySelector<HTMLElement>('[data-testid="structured-state-editor"]');
        target = editor?.querySelector<HTMLElement>('select[data-diagnostic-path]') ?? editor;
      } else if (focus.path.includes(".typed_mechanic")) {
        const slot = /^skills\.([a-z_]+)/.exec(focus.path)?.[1];
        if (slot) {
          const card = Array.from(document.querySelectorAll<HTMLElement>(".combat-authoring-skill-card"))
            .find((item) => item.dataset.diagnosticSlot === slot);
          target = card?.querySelector<HTMLElement>('[data-diagnostic-path*=".typed_mechanic"]') ?? null;
        }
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
        target ??= Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-path]"))
          .find((element) => element.dataset.diagnosticPath === focus.path) ?? null;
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
      if (diagnosticHighlightTimer.current !== null) window.clearTimeout(diagnosticHighlightTimer.current);
      target.classList.add("combat-diagnostic-highlight");
      diagnosticHighlightTimer.current = window.setTimeout(() => {
        target.classList.remove("combat-diagnostic-highlight");
        diagnosticHighlightTimer.current = null;
      }, 3200);
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) target.focus({preventScroll: true});
      setPendingNumericIssueFocus(null);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pendingNumericIssueFocus, activeProductStep, record]);
  useEffect(() => () => {
    if (diagnosticHighlightTimer.current !== null) window.clearTimeout(diagnosticHighlightTimer.current);
  }, []);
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
    if (initialDraftRecord && (initialDraftRecord.draft.run_id === run.run_id
      || acceptedDraftRunMatches(run, initialDraftRecord))) {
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
          repair_target_id: recovered.repair_target_id,
          repair_target_ids: recovered.repair_target_ids,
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
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const recovered = run.authoring_skill_proposals?.[0];
      if (!recovered) {
        setProposal(null);
        return;
      }
      setProposal((current) => ({
        attempt_id: recovered.attempt_id,
        slot: recovered.slot,
        expected_revision: recovered.expected_revision,
        skill: recovered.skill,
        compatibility_status: recovered.compatibility_status,
        ...(current?.attempt_id === recovered.attempt_id && current.repairIssueId
          ? {repairIssueId: current.repairIssueId, repairInstruction: current.repairInstruction, repairFieldPath: current.repairFieldPath}
          : {}),
      }));
    });
    return () => window.cancelAnimationFrame(frame);
  }, [run.run_id, run.authoring_skill_proposals]);
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      if (initializedRecentChangeRun.current === run.run_id || !Object.hasOwn(run, "recent_authoring_change")) return;
      initializedRecentChangeRun.current = run.run_id;
      if (moduleView) return;
      const recent = run.recent_authoring_change;
      if (!recent || run.authoring_skill_proposals?.length || run.authoring_numeric_proposal) return;
      const recentSlot = SLOTS.find((slot) => slot.id === recent.target_slot)?.id;
      if (recent.stage === "authoring_skill" && recentSlot) {
        setRequestedProductStep("skills");
        setSelectedSkillSlot(recentSlot);
      } else if (recent.stage === "authoring_numeric") {
        setRequestedProductStep(recent.target_constellation_id ? "constellations" : "numbers");
        if (recent.target_constellation_id) {
          setActiveConstellationId(recent.target_constellation_id);
          setActiveNumericGroupId(numericGroupId(recent.target_constellation_id));
        } else if (recent.target_authoring_id) {
          setActiveNumericId(recent.target_authoring_id);
          setActiveNumericGroupId(numericGroupId(recent.target_authoring_id));
        } else {
          const after = asRecord(recent.after);
          const values = Array.isArray(after?.values) ? after.values : [];
          const constellations = Array.isArray(after?.constellations) ? after.constellations : [];
          const firstValueId = values.map(asRecord).find((value) => typeof value?.authoring_id === "string")?.authoring_id;
          const firstConstellationId = constellations.map(asRecord).find((value) => typeof value?.id === "string")?.id;
          if (typeof firstValueId === "string") {
            setActiveNumericId(firstValueId);
            setActiveNumericGroupId(numericGroupId(firstValueId));
          }
          if (typeof firstConstellationId === "string") setActiveConstellationId(firstConstellationId);
        }
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [run.run_id, run.recent_authoring_change, run.authoring_skill_proposals, run.authoring_numeric_proposal]);
  useEffect(() => {
    if (!record || initializedLegacyStageRun.current === run.run_id) return;
    const frame = window.requestAnimationFrame(() => {
      initializedLegacyStageRun.current = run.run_id;
      if (run.workflow_mode === "product_workbench_vnext"
        || run.recent_authoring_change
        || run.authoring_skill_proposals?.length
        || run.authoring_numeric_proposal
        || run.authoring_name_proposals?.length) return;
      setRequestedProductStep(derivedAuthoringProductStep(record));
    });
    return () => window.cancelAnimationFrame(frame);
  }, [record, run.run_id, run.workflow_mode, run.recent_authoring_change, run.authoring_skill_proposals, run.authoring_numeric_proposal, run.authoring_name_proposals]);
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      if (record?.creative_finalized) setRequestedProductStep("review");
      setFormalDesignOpen(false);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [record?.creative_finalized]);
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
    const stageBMechanicPreview = record ? currentStageBMechanicPreview(record) : null;
    onWorkflowSnapshot({
      runId: run.run_id,
      draftId: record?.draft_id ?? null,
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
        || nameProposal
        || mechanicRecoveryProposal,
      ),
      hasPendingNumericProposal: hasPendingNumericValues,
      dirty: dirty.current,
      busy,
      hasUnappliedProposal,
      hasUnrecoverableNumericProposal,
      mechanismGap: record?.mechanism_status === "WITH_GAPS",
      unresolvedMechanicSourceCount: record
        ? unresolvedMechanicRecoverySources(record).length
        : 0,
      hasPendingStageBMechanicCandidate: Boolean(
        stageBMechanicPreview
        && (Object.keys(stageBMechanicPreview.skills).length > 0
          || stageBMechanicPreview.states.length > 0),
      ),
      hasPendingMechanicRecoveryProposal: mechanicRecoveryProposal !== null,
      draftRevision: record?.revision ?? null,
      validation: record?.validation ?? null,
    });
  }, [record, proposal, numericProposal, mechanicRecoveryProposal, nameProposal, busy, loadingDraft, run.run_id, run.audits, onWorkflowSnapshot]);
  useEffect(() => {
    if (!record || focusTarget?.source !== "authoring") return;
    let focusFrame: number | null = null;
    const frame = window.requestAnimationFrame(() => {
      const focusSlot = focusTarget.slot ? SLOTS.find((slot) => slot.id === focusTarget.slot)?.id : null;
      if (focusSlot) {
        setRequestedProductStep("skills");
        setSelectedSkillSlot(focusSlot);
      } else if (focusTarget.kind === "constellation") {
        setRequestedProductStep("constellations");
        if (focusTarget.index !== undefined) setActiveConstellationId(`C${focusTarget.index + 1}`);
      } else if (focusTarget.kind === "number") {
        setRequestedProductStep("numbers");
      }
      focusFrame = window.requestAnimationFrame(() => {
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
          const path = "skills." + focusTarget.slot + "." + field;
          const diagnosticFields = Array.from(card.querySelectorAll<HTMLElement>("[data-diagnostic-path]"));
          target = diagnosticFields.find((element) => element.dataset.diagnosticPath === focusTarget.fieldPath)
            ?? diagnosticFields.find((element) => element.dataset.diagnosticPath === path)
            ?? (actionTarget
              ? diagnosticFields.find((element) => element.dataset.diagnosticPath?.startsWith("skills." + focusTarget.slot + ".typed_mechanic.actions"))
              : null)
            ?? diagnosticFields.find((element) => element.dataset.diagnosticPath?.startsWith("skills." + focusTarget.slot + ".typed_mechanic"))
            ?? null;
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
          setActiveNumericId(match[1]);
          setActiveNumericGroupId(numericGroupId(match[1]));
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
      if (diagnosticHighlightTimer.current !== null) window.clearTimeout(diagnosticHighlightTimer.current);
      target.classList.add("combat-diagnostic-highlight");
      diagnosticHighlightTimer.current = window.setTimeout(() => {
        target.classList.remove("combat-diagnostic-highlight");
        diagnosticHighlightTimer.current = null;
      }, 3200);
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) target.focus();
      });
    });
    return () => {
      window.cancelAnimationFrame(frame);
      if (focusFrame !== null) window.cancelAnimationFrame(focusFrame);
    };
  }, [focusTarget, record]);
  useEffect(() => {
    if (dirty.current && !reportedDirty.current) {
      reportedDirty.current = true;
      onDraftStatus("STALE", "当前创作草稿已修改；原生成诊断仍保留为历史，尚未重新校验这份草稿。");
    } else if (!dirty.current) {
      reportedDirty.current = false;
    }
  }, [record, onDraftStatus]);
  async function recover() {
    setBusy(true);
    try {
      const response = await fetch(`${url}/recover`, {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      if (!response.ok) throw new Error("recover failed");
      setRecord(await response.json() as AuthoringDraftRecord);
      setMessage("已从加密响应恢复创作内容；原始响应保持不变。");
    } catch { setMessage("恢复失败：没有可读取的完整响应工件。"); } finally { setBusy(false); }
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
    setRecord({...record, draft: {...record.draft, numeric: {...numeric, values}}});
  }
  function updateStructuredMechanic(slot: CombatSkillSlotV2, patch: Record<string, unknown>) {
    if (!record) return;
    setStructuredMechanics((previous) => {
      const current = previous[slot] ?? initialStructuredMechanic(record.draft.skills[slot]);
      return {...previous, [slot]: {...current, ...patch}};
    });
    setStructuredMechanicSlots((previous) => previous.includes(slot) ? previous : [...previous, slot]);
    setConfirmedStructuredMechanicSlots((previous) => previous.filter((item) => item !== slot));
    setConfirmedMechanicTextSlots((previous) => previous.filter((item) => item !== slot));
    dirty.current = true;
  }
  function updateStructuredActivationCost(slot: CombatSkillSlotV2, activationCostMode: string) {
    if (!record) return;
    const mechanic = structuredMechanics[slot] ?? initialStructuredMechanic(record.draft.skills[slot]);
    const previousRequired = requiredMechanicNumericField(mechanic.activation_cost_mode);
    const nextRequired = requiredMechanicNumericField(activationCostMode);
    const existingFields = Array.isArray(mechanic.numeric_fields)
      ? mechanic.numeric_fields.filter((field): field is string => typeof field === "string")
      : [];
    const retainedFields = previousRequired
      ? existingFields.filter((field) => field !== previousRequired)
      : existingFields;
    const numericFields = nextRequired
      ? [...new Set([...retainedFields, nextRequired])]
      : retainedFields;
    updateStructuredMechanic(slot, {
      activation_cost_mode: activationCostMode || null,
      numeric_fields: numericFields,
    });
  }
  async function rebindNumericTargetFingerprint(targetId: string, authoringId: string) {
    if (!record || busy) return;
    if (dirty.current) {
      setMessage("当前有未保存修改。请先点击「保存草稿」，再重新确认来源绑定。");
      return;
    }
    const target = record.numeric_target_catalog?.targets.find((item) => item.key === targetId);
    if (!target || !record.draft.numeric) {
      setMessage("未找到对应数值目标目录；草稿未修改。");
      return;
    }
    const draftToSave = structuredClone(record.draft);
    const values = draftToSave.numeric!.values.map((entry) =>
      entry.authoring_id === authoringId
        ? {...entry, target_id: target.key, target_fingerprint: target.source_fingerprint}
        : entry,
    );
    draftToSave.numeric = {...draftToSave.numeric!, values};
    setBusy(true);
    try {
      const response = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          expected_revision: record.revision,
          base_draft: baseDraft.current ?? record.draft,
          draft: draftToSave,
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? "来源指纹确认保存失败，草稿未修改。");
      }
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      dirty.current = false;
      const resultMessage = `已重新确认「${authoringId}」的来源绑定（保留原数值，0 次模型调用）。`;
      setMessage(resultMessage);
      onDraftStatus("REVALIDATED", resultMessage);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${resultMessage}（运行记录刷新失败，但草稿已保存。）`);
      }
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "来源指纹确认保存失败，草稿未修改。");
    } finally {
      setBusy(false);
    }
  }

  async function quickFixRuntimeGap(slot: CombatSkillSlotV2, actionIndex: number, eventKey: string) {
    if (!record || busy) return;
    if (dirty.current) {
      setMessage("当前有未保存修改。请先点击「保存草稿」，再一键修复触发时机。");
      return;
    }
    const draftToSave = structuredClone(record.draft);
    const storedSkill = draftToSave.skills[slot];
    const typedMechanic = storedSkill ? asRecord(storedSkill.typed_mechanic) : null;
    const actions = Array.isArray(typedMechanic?.actions)
      ? typedMechanic.actions.map((item) => asRecord(item) ?? {})
      : [];
    if (!storedSkill || !typedMechanic || !actions[actionIndex]) {
      setMessage("未找到对应动作结构；草稿未修改。");
      return;
    }
    actions[actionIndex] = {...actions[actionIndex], machine_event: eventKey};
    const nextMechanic = {...typedMechanic, actions};
    draftToSave.skills[slot] = {
      ...storedSkill,
      typed_mechanic: nextMechanic,
    };
    setBusy(true);
    try {
      const response = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          expected_revision: record.revision,
          base_draft: baseDraft.current ?? record.draft,
          draft: draftToSave,
          structured_mechanic_slots: [slot],
          confirm_structured_mechanic_slots: [slot],
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? "一键修复保存失败，草稿未修改。");
      }
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      setStructuredMechanics((previous) => {
        const next = {...previous};
        delete next[slot];
        return next;
      });
      setStructuredMechanicSlots((previous) => previous.filter((item) => item !== slot));
      setConfirmedStructuredMechanicSlots((previous) => previous.filter((item) => item !== slot));
      dirty.current = false;
      const resultMessage = `已一键修复并保存：${skillLabel(slot)} 动作 ${actionIndex + 1} 已绑定为「${STRUCTURED_EVENT_LABELS[eventKey] ?? eventKey}」（0 次模型调用）。`;
      setMessage(resultMessage);
      onDraftStatus("REVALIDATED", resultMessage);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${resultMessage}（运行记录刷新失败，但草稿已保存。）`);
      }
    } catch (caught) {
      const failure = caught instanceof Error ? caught.message : "一键修复保存失败，草稿未修改。";
      setMessage(failure);
    } finally {
      setBusy(false);
    }
  }

  function countDeterministicReviewFixes(targetRecord: AuthoringDraftRecord): number {
    let count = 0;
    for (const gap of targetRecord.runtime_gaps ?? []) {
      if (gap.rule_code !== "ACTION_RUNTIME_EVENT_GAP") continue;
      const match = /^skills\.([a-z_]+)\.mechanic_ir\.main\.actions\[(\d+)\]$/.exec(gap.field_path ?? "");
      if (!match) continue;
      const slot = match[1] as CombatSkillSlotV2;
      const actionIndex = Number(match[2]);
      const typedMechanic = asRecord(targetRecord.draft.skills[slot]?.typed_mechanic);
      const actions = Array.isArray(typedMechanic?.actions) ? typedMechanic.actions : [];
      const action = asRecord(actions[actionIndex]);
      const kind = typeof action?.kind === "string" ? action.kind : "";
      if (legalQuickBindEventsForAction(slot, kind).length > 0) count += 1;
    }
    for (const issue of targetRecord.validation.issues) {
      const issueRecord = issue as unknown as Record<string, unknown>;
      if (
        issue.rule_code === "NUMERIC_TARGET_SOURCE_CHANGED"
        && typeof issueRecord.target_id === "string"
        && typeof issueRecord.authoring_id === "string"
        && targetRecord.numeric_target_catalog?.targets.some((item) => item.key === issueRecord.target_id)
      ) {
        count += 1;
      } else if (issue.rule_code === "TYPED_MECHANIC_CONTRACT_INVALID" && issue.message.includes("dynamic_resource_scaling_v1")) {
        const match = /^skills\.([a-z_]+)\.mechanic_ir\./.exec(issue.field_path ?? "");
        if (match && targetRecord.draft.skills[match[1] as CombatSkillSlotV2]?.typed_mechanic) count += 1;
      }
    }
    return count;
  }

  async function quickFixAllDeterministicIssues() {
    if (!record || busy) return;
    if (dirty.current) {
      setMessage("当前有未保存修改。请先点击「保存草稿」，再一键程序修正。");
      return;
    }
    const draftToSave = structuredClone(record.draft);
    const modifiedSlots = new Set<CombatSkillSlotV2>();
    const appliedNotes: string[] = [];

    for (const gap of record.runtime_gaps ?? []) {
      if (gap.rule_code !== "ACTION_RUNTIME_EVENT_GAP") continue;
      const match = /^skills\.([a-z_]+)\.mechanic_ir\.main\.actions\[(\d+)\]$/.exec(gap.field_path ?? "");
      if (!match) continue;
      const slot = match[1] as CombatSkillSlotV2;
      const actionIndex = Number(match[2]);
      const storedSkill = draftToSave.skills[slot];
      const typedMechanic = storedSkill ? asRecord(storedSkill.typed_mechanic) : null;
      const actions = Array.isArray(typedMechanic?.actions)
        ? typedMechanic.actions.map((item) => asRecord(item) ?? {})
        : [];
      const targetAction = actions[actionIndex];
      if (!storedSkill || !typedMechanic || !targetAction) continue;
      const kind = typeof targetAction.kind === "string" ? targetAction.kind : "";
      const legalEvents = legalQuickBindEventsForAction(slot, kind);
      if (legalEvents.length === 0) continue;
      actions[actionIndex] = {...targetAction, machine_event: legalEvents[0]};
      draftToSave.skills[slot] = {...storedSkill, typed_mechanic: {...typedMechanic, actions}};
      modifiedSlots.add(slot);
      appliedNotes.push(`${skillLabel(slot)} 动作 ${actionIndex + 1} → ${STRUCTURED_EVENT_LABELS[legalEvents[0]] ?? legalEvents[0]}`);
    }

    for (const issue of record.validation.issues) {
      if (issue.rule_code === "TYPED_MECHANIC_CONTRACT_INVALID" && issue.message.includes("dynamic_resource_scaling_v1")) {
        const match = /^skills\.([a-z_]+)\.mechanic_ir\./.exec(issue.field_path ?? "");
        if (!match) continue;
        const slot = match[1] as CombatSkillSlotV2;
        const storedSkill = draftToSave.skills[slot];
        const typedMechanic = storedSkill ? asRecord(storedSkill.typed_mechanic) : null;
        if (!storedSkill || !typedMechanic) continue;
        const fixActionList = (list: unknown[]) => list.map((raw) => {
          const act = asRecord(raw);
          if (!act) return raw;
          if (act.receipt_ref == null && act.spend_policy !== "ALL_AVAILABLE" && act.dynamic_scaling == null) return act;
          const next = {...act};
          if (next.spend_policy === "ALL_AVAILABLE") next.spend_policy = "FIXED";
          if ("receipt_ref" in next) next.receipt_ref = null;
          if ("dynamic_scaling" in next) next.dynamic_scaling = null;
          return next;
        });
        const nextMechanic: Record<string, unknown> = {...typedMechanic};
        if (Array.isArray(typedMechanic.actions)) nextMechanic.actions = fixActionList(typedMechanic.actions);
        if (Array.isArray(typedMechanic.modes)) {
          nextMechanic.modes = typedMechanic.modes.map((modeRaw) => {
            const mode = asRecord(modeRaw);
            if (!mode || !Array.isArray(mode.actions)) return modeRaw;
            return {...mode, actions: fixActionList(mode.actions)};
          });
        }
        draftToSave.skills[slot] = {...storedSkill, typed_mechanic: nextMechanic};
        modifiedSlots.add(slot);
        appliedNotes.push(`${skillLabel(slot)}：动态消耗切换为固定消耗并清除收据`);
      }
    }

    const fingerprintRebinds = new Map<string, {targetId: string; fingerprint: string}>();
    for (const issue of record.validation.issues) {
      const issueRecord = issue as unknown as Record<string, unknown>;
      if (
        issue.rule_code === "NUMERIC_TARGET_SOURCE_CHANGED"
        && typeof issueRecord.target_id === "string"
        && typeof issueRecord.authoring_id === "string"
      ) {
        const target = record.numeric_target_catalog?.targets.find((item) => item.key === issueRecord.target_id);
        if (target?.source_fingerprint) {
          fingerprintRebinds.set(issueRecord.authoring_id, {
            targetId: target.key,
            fingerprint: target.source_fingerprint,
          });
        }
      }
    }
    if (fingerprintRebinds.size > 0 && draftToSave.numeric) {
      draftToSave.numeric = {
        ...draftToSave.numeric,
        values: draftToSave.numeric.values.map((entry) => {
          const rebind = fingerprintRebinds.get(entry.authoring_id);
          return rebind ? {...entry, target_id: rebind.targetId, target_fingerprint: rebind.fingerprint} : entry;
        }),
      };
      appliedNotes.push(`重新确认 ${fingerprintRebinds.size} 项数值来源指纹（保留原数值）`);
    }

    if (appliedNotes.length === 0) {
      setMessage("当前没有可程序直接修正的确定性问题。");
      return;
    }

    setBusy(true);
    try {
      const slotList = Array.from(modifiedSlots);
      const response = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          expected_revision: record.revision,
          base_draft: baseDraft.current ?? record.draft,
          draft: draftToSave,
          ...(slotList.length > 0 ? {
            structured_mechanic_slots: slotList,
            confirm_structured_mechanic_slots: slotList,
          } : {}),
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {error?: {message?: string}} | null;
        throw new Error(body?.error?.message ?? "一键程序修正保存失败，草稿未修改。");
      }
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      if (slotList.length > 0) {
        setStructuredMechanics((previous) => {
          const next = {...previous};
          for (const slot of slotList) delete next[slot];
          return next;
        });
        setStructuredMechanicSlots((previous) => previous.filter((item) => !modifiedSlots.has(item as CombatSkillSlotV2)));
        setConfirmedStructuredMechanicSlots((previous) => previous.filter((item) => !modifiedSlots.has(item as CombatSkillSlotV2)));
      }
      dirty.current = false;
      const resultMessage = `已完成一键程序修正（0 次模型调用）：${appliedNotes.join("；")}。`;
      setMessage(resultMessage);
      onDraftStatus("REVALIDATED", resultMessage);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${resultMessage}（运行记录刷新失败，但草稿已保存。）`);
      }
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "一键程序修正保存失败，草稿未修改。");
    } finally {
      setBusy(false);
    }
  }

  function updateStructuredAction(slot: CombatSkillSlotV2, index: number, patch: Record<string, unknown>) {
    const mechanic = structuredMechanics[slot]
      ?? (record ? initialStructuredMechanic(record.draft.skills[slot]) : null);
    if (!mechanic) return;
    const actions = Array.isArray(mechanic.actions)
      ? mechanic.actions.map((item) => asRecord(item) ?? {})
      : [];
    if (!actions[index]) return;
    actions[index] = {...actions[index], ...patch};
    updateStructuredMechanic(slot, {actions});
  }
  function changeStructuredActionKind(slot: CombatSkillSlotV2, index: number, kind: string) {
    const mechanic = structuredMechanics[slot]
      ?? (record ? initialStructuredMechanic(record.draft.skills[slot]) : null);
    if (!mechanic) return;
    const actions = Array.isArray(mechanic.actions)
      ? mechanic.actions.map((item) => asRecord(item) ?? {})
      : [];
    const current = actions[index];
    if (!current) return;
    const next: Record<string, unknown> = {
      kind,
      machine_event: "",
      trigger_text: typeof current.trigger_text === "string" ? current.trigger_text : "",
      target: typeof current.target === "string" ? current.target : "self",
      detail: typeof current.detail === "string" ? current.detail : "",
    };
    if (["damage", "heal", "shield"].includes(kind)) next.unit = "percent_atk";
    if (["resource_gain", "resource_spend", "state_apply", "state_consume", "state_clear"].includes(kind)) next.reference_id = "";
    if (kind === "state_apply") next.state_operation = "create";
    if (kind === "state_consume") next.state_operation = "consume_on_direct_hit";
    if (kind === "state_clear") next.state_operation = "clear";
    actions[index] = next;
    updateStructuredMechanic(slot, {actions});
  }
  function addStructuredAction(slot: CombatSkillSlotV2) {
    const mechanic = structuredMechanics[slot]
      ?? (record ? initialStructuredMechanic(record.draft.skills[slot]) : null);
    if (!mechanic) return;
    const actions = Array.isArray(mechanic.actions)
      ? mechanic.actions.map((item) => asRecord(item) ?? {})
      : [];
    updateStructuredMechanic(slot, {
      actions: [...actions, {kind: "", machine_event: "", trigger_text: "", target: "", detail: ""}],
    });
  }
  function removeStructuredAction(slot: CombatSkillSlotV2, index: number) {
    const mechanic = structuredMechanics[slot]
      ?? (record ? initialStructuredMechanic(record.draft.skills[slot]) : null);
    if (!mechanic) return;
    const actions = Array.isArray(mechanic.actions)
      ? mechanic.actions.filter((_, actionIndex) => actionIndex !== index)
      : [];
    updateStructuredMechanic(slot, {actions});
  }
  function updateStructuredStateRow(index: number, patch: Partial<StructuredStateRow>) {
    setStructuredStateRows((previous) => previous.map((row, rowIndex) => rowIndex === index
      ? {...row, ...patch, state: patch.state ? {...row.state, ...patch.state} : row.state}
      : row));
    setStructuredStatesEdited(true);
    setStageBPreviewStatesConfirmed(false);
    setConfirmStatesAsWording(false);
    dirty.current = true;
  }
  function loadMechanicRecoveryItem(item: MechanicRecoveryReviewItem, acceptImmediately: boolean) {
    if (!record) return;
    if (item.source_type === "skill" && item.slot && item.projected_skill && item.typed_mechanic) {
      const slot = item.slot as CombatSkillSlotV2;
      const projected = structuredClone(item.projected_skill);
      const typedMechanic = structuredClone(item.typed_mechanic);
      setRequestedProductStep("skills");
      setSelectedSkillSlot(slot);
      setStructuredMechanics((previous) => ({...previous, [slot]: typedMechanic}));
      setStructuredMechanicSlots((previous) => previous.includes(slot) ? previous : [...previous, slot]);
      setConfirmedStructuredMechanicSlots((previous) => acceptImmediately
        ? [...new Set([...previous, slot])]
        : previous.filter((candidate) => candidate !== slot));
      setRecord((current) => current ? {
        ...current,
        draft: {
          ...current.draft,
          skills: {...current.draft.skills, [slot]: projected},
        },
      } : current);
      dirty.current = true;
      setMechanicRecoveryDecisions((previous) => ({...previous, [item.source_id]: acceptImmediately ? "ACCEPTED" : "EDITING"}));
      setMessage(acceptImmediately
        ? `${skillLabel(slot)} 建议已载入并标记为待保存确认；草稿尚未写入。`
        : `${skillLabel(slot)} 建议已载入现有编辑器。修改字段后，请回到此卡片确认采用，再保存草稿。`);
      window.setTimeout(() => {
        const target = document.querySelector<HTMLElement>(`[data-diagnostic-path="skills.${slot}.typed_mechanic.actions"]`);
        target?.scrollIntoView({behavior: "smooth", block: "center"});
      }, 0);
      return;
    }
    if (item.source_type === "state" && typeof item.source_index === "number" && item.typed_state) {
      const sourceIndex = item.source_index;
      const typedState = structuredClone(item.typed_state);
      setRequestedProductStep("skills");
      setStructuredStateRows((previous) => {
        const rowIndex = previous.findIndex((row) => row.sourceIndex === sourceIndex);
        const nextRow: StructuredStateRow = {
          sourceIndex,
          kind: "STATE",
          resourceId: "",
          state: typedState,
        };
        if (rowIndex < 0) return [...previous, nextRow];
        return previous.map((row, index) => index === rowIndex ? nextRow : row);
      });
      setStructuredStatesEdited(true);
      dirty.current = true;
      setMechanicRecoveryDecisions((previous) => ({...previous, [item.source_id]: acceptImmediately ? "ACCEPTED" : "EDITING"}));
      const sourceText = record.draft.states[sourceIndex];
      const sourceLabel = sourceText
        ? `历史机制原文「${historicalSourceExcerpt(sourceText)}」`
        : `历史机制来源 ${sourceIndex + 1}`;
      setMessage(acceptImmediately
        ? `${sourceLabel} 的 Typed State 候选已载入并标记为待保存确认；草稿尚未写入。`
        : `状态建议已载入现有编辑器。修改字段后，请回到此卡片确认采用，再保存草稿。`);
      window.setTimeout(() => {
        const issue = record.validation.issues.find((candidate) => candidate.field_path === `states.${sourceIndex}`)
          ?? {field_path: `states.${sourceIndex}`, rule_code: "NUMERIC_TARGET_DEFINITION_REQUIRED", message: "状态来源待确认"};
        locateCurrentIssue(issue);
      }, 0);
    }
  }
  function clearMechanicRecoveryItem(item: MechanicRecoveryReviewItem, decision: "UNDECIDED" | "REJECTED" | "KEEP_TEXT") {
    if (!record) return;
    const previousDecision = mechanicRecoveryDecisions[item.source_id] ?? "UNDECIDED";
    const wasLoaded = previousDecision === "EDITING" || previousDecision === "ACCEPTED";
    if (!wasLoaded) {
      setMechanicRecoveryDecisions((previous) => ({...previous, [item.source_id]: decision}));
      setMessage(decision === "KEEP_TEXT"
        ? "已保留原有历史文字；这条建议不会写入 Typed IR。"
        : decision === "REJECTED"
          ? "已拒绝这条建议；原始草稿没有变化。"
          : "已标记暂不确定；原始草稿没有变化。历史文字仍保留。");
      return;
    }
    if (item.source_type === "skill" && item.slot) {
      const slot = item.slot as CombatSkillSlotV2;
      const original = baseDraft.current?.skills[slot] ?? record.draft.skills[slot];
      setRecord((current) => current ? {
        ...current,
        draft: {
          ...current.draft,
          skills: original
            ? {...current.draft.skills, [slot]: structuredClone(original)}
            : Object.fromEntries(Object.entries(current.draft.skills).filter(([key]) => key !== slot)),
        },
      } : current);
      setStructuredMechanics((previous) => Object.fromEntries(Object.entries(previous).filter(([key]) => key !== slot)));
      setStructuredMechanicSlots((previous) => previous.filter((candidate) => candidate !== slot));
      setConfirmedStructuredMechanicSlots((previous) => previous.filter((candidate) => candidate !== slot));
    } else if (item.source_type === "state" && typeof item.source_index === "number") {
      const sourceIndex = item.source_index;
      setStructuredStateRows((previous) => previous.map((row) => row.sourceIndex === sourceIndex
        ? {sourceIndex, kind: "UNRESOLVED", resourceId: "", state: {state_id: "", name: "", purpose: "", lifecycle: ""}}
        : row));
      const stateId = typeof item.typed_state?.state_id === "string" ? item.typed_state.state_id : "";
      const durationId = stateId ? `state_${stateId}_duration_seconds` : "";
      if (durationId && record.draft.numeric) {
        setRecord((current) => current?.draft.numeric ? {
          ...current,
          draft: {
            ...current.draft,
            numeric: {
              ...current.draft.numeric,
              values: current.draft.numeric.values.filter((value) => value.authoring_id !== durationId),
            },
          },
        } : current);
      }
    }
    setMechanicRecoveryDecisions((previous) => ({...previous, [item.source_id]: decision}));
    dirty.current = true;
    setMessage(decision === "KEEP_TEXT"
      ? "已保留原有历史文字；这条建议不会写入 Typed IR。"
      : decision === "REJECTED"
        ? "已拒绝这条建议并恢复其历史来源；其他来源保持不变。"
        : "已标记暂不确定；历史来源保留，建议不会写入 Typed IR。");
  }
  function confirmEditedMechanicRecoveryItem(item: MechanicRecoveryReviewItem) {
    if (item.source_type === "skill" && item.slot) {
      const slot = item.slot as CombatSkillSlotV2;
      setConfirmedStructuredMechanicSlots((previous) => [...new Set([...previous, slot])]);
    }
    setMechanicRecoveryDecisions((previous) => ({...previous, [item.source_id]: "ACCEPTED"}));
    dirty.current = true;
    setMessage("当前编辑已确认采用，尚未保存；保存后才会写入 Typed IR。");
  }
  function addStructuredStateRow() {
    if (!record) return;
    const stateId = nextStructuredStateId(record.draft, structuredStateRows);
    setStructuredStateRows((previous) => [...previous, {
      sourceIndex: null,
      kind: "STATE",
      resourceId: "",
      state: {state_id: stateId, name: "", purpose: "", lifecycle: ""},
    }]);
    setStructuredStatesEdited(true);
    dirty.current = true;
  }
  function updateCatalogNumericValue(target: AuthoringNumericTarget, value: string) {
    if (!record) return;
    const numeric = record.draft.numeric ?? {
      schema_version: "combat_authoring_numeric_ir_v1",
      values: [],
      constellations: [],
      rotations: [],
    };
    const index = numeric.values.findIndex((entry) =>
      entry.target_id === target.key
      || entry.authoring_id === target.key
      || (target.saved_authoring_id && entry.authoring_id === target.saved_authoring_id),
    );
    const existing = index >= 0 ? numeric.values[index] : null;
    let values = numeric.values;

    if (value.trim() === "") {
      if (!existing) return;
      values = numeric.values.filter((_, entryIndex) => entryIndex !== index);
    } else {
      const parsed = Number(value);
      if (!Number.isFinite(parsed) || parsed < 0) {
        setMessage("请输入 0 或更大的有效数值；草稿尚未保存。 ");
        return;
      }
      const entry = {
        authoring_id: existing?.authoring_id ?? target.saved_authoring_id ?? target.key,
        target_id: existing?.target_id ?? target.key,
        target_fingerprint: existing?.target_fingerprint ?? target.source_fingerprint ?? null,
        label: existing?.label ?? numericTargetReadablePurpose(target, record.draft),
        value,
        unit: existing?.unit ?? target.unit,
        level_12: existing?.level_12 ?? null,
        level_15: existing?.level_15 ?? null,
        level_values: existing?.level_values ?? [],
      };
      values = existing
        ? numeric.values.map((item, entryIndex) => entryIndex === index ? entry : item)
        : [...numeric.values, entry];
    }

    dirty.current = true;
    setRecord({...record, draft: {...record.draft, numeric: {...numeric, values}}});
  }

  function reportValidationFailure(fieldPath: string, messageText: string) {
    const slot = skillSlotFromFieldPath(fieldPath);
    const actionMatch = /\.actions(?:\[(\d+)\])?(?:\.([a-z_]+))?/i.exec(fieldPath);
    const stateMatch = /^(?:typed_states|states)(?:\[(\d+)\]|\.(\d+))(?:\.([a-z_]+))?/i.exec(fieldPath);
    const constellationMatch = fieldPath.match(/C[1-6]/i);
    const numericMatch = /^numeric\.values\.([a-z][a-z0-9_]{1,79})(?:\.|$)/.exec(fieldPath);
    const fieldLabels: Record<string, string> = {
      kind: "机制类型", target: "作用对象", trigger_text: "动作条件", machine_event: "触发事件",
      detail: "效果说明", unit: "数值单位", reference_id: "关联项", state_operation: "状态变化",
      name: "名称", description: "说明", trigger: "触发条件", input_type: "输入方式",
      role_in_loop: "循环职责", activation_cost_mode: "消耗方式", state_id: "状态编号",
      purpose: "状态用途", lifecycle: "生命周期", expires_on: "结束事件",
    };
    let location = "创作内容";
    if (slot) {
      const slotLabel = SLOTS.find((item) => item.id === slot)?.label ?? slot;
      const field = fieldPath.split(".").at(-1)?.replace(/\[\d+\]$/, "") ?? "";
      location = actionMatch?.[1] !== undefined
        ? slotLabel + "第 " + (Number(actionMatch[1]) + 1) + " 个机制动作"
          + (actionMatch[2] ? " · " + (fieldLabels[actionMatch[2]] ?? "字段") : "")
        : slotLabel + (field && fieldLabels[field] ? " · " + fieldLabels[field] : "");
    } else if (stateMatch) {
      const index = Number(stateMatch[1] ?? stateMatch[2] ?? 0) + 1;
      const field = stateMatch[3];
      location = "第 " + index + " 条状态或资源"
        + (field ? " · " + (fieldLabels[field] ?? "字段") : "");
    } else if (constellationMatch) {
      location = constellationMatch[0].toUpperCase() + " 命座";
    } else if (numericMatch) {
      const target = record?.numeric_target_catalog?.targets.find((item) => item.key === numericMatch[1]);
      location = target ? numericTargetReadableLabel(target, record?.draft) : "数值参数";
    }
    setMessage(location + "：" + messageText);
    const productStep: AuthoringProductStep = slot || stateMatch ? "skills"
      : constellationMatch ? "constellations"
        : numericMatch || fieldPath.startsWith("numeric.") ? "numbers"
          : fieldPath === "core_concept" ? "role" : "review";
    if (productStep !== "review") {
      const focusStep: NumericIssueRoute["step"] = productStep === "constellations"
        ? "constellations" : productStep === "numbers" ? "numbers" : "skills";
      const path = stateMatch
        ? "typed_states." + (stateMatch[1] ?? stateMatch[2]) + (stateMatch[3] ? "." + stateMatch[3] : "")
        : fieldPath;
      setPendingNumericIssueFocus({
        path, step: focusStep, ...(slot ? {skillSlot: slot} : {}),
        ...(stateMatch ? {stateIndex: Number(stateMatch[1] ?? stateMatch[2])} : {}),
        ...(constellationMatch ? {constellationId: constellationMatch[0].toUpperCase()} : {}),
        ...(numericMatch ? {numericId: numericMatch[1]} : {}),
        label: location,
      });
    }
    setRequestedProductStep(productStep);
  }

  async function save(keepCurrentStep = false) {
    if (!record) return null;
    const unconfirmedStructuredSlots = structuredMechanicSlots.filter((slot) => !confirmedStructuredMechanicSlots.includes(slot));
    if (unconfirmedStructuredSlots.length) {
      const labels = unconfirmedStructuredSlots.map((slot) => skillLabel(slot as CombatSkillSlotV2));
      setMessage(`请逐项确认 ${labels.join("、")} 的结构化动作与原有说明对应，再保存。`);
      return null;
    }
    if (stageBPreviewStateSourceIndexes.length > 0 && !stageBPreviewStatesConfirmed) {
      setMessage("Stage B 的状态候选还未确认；先检查所有状态与来源，再显式勾选确认并保存。草稿未写入 Typed State。");
      return null;
    }
    const draftToSave = structuredClone(record.draft);
    const sourceResources = Array.isArray(draftToSave.core_concept?.resources)
      ? draftToSave.core_concept.resources.map((item) => asRecord(item)).filter((item): item is Record<string, unknown> => item !== null)
      : [];
    const stateSourceConfirmations: Array<Record<string, unknown>> = [];

    const editingRecoveryItem = mechanicRecoveryProposal
      ? [...mechanicRecoveryProposal.skill_suggestions, ...mechanicRecoveryProposal.state_suggestions]
        .find((item) => mechanicRecoveryDecisions[item.source_id] === "EDITING")
      : undefined;
    if (editingRecoveryItem) {
      setMessage(`请先在审核区确认“${editingRecoveryItem.source_id}”是否采用当前编辑；未确认的 AI 建议不会写入。`);
      return null;
    }

    if (structuredStatesEdited || stageBPreviewStatesConfirmed) {
      const typedStates: Record<string, unknown>[] = [];
      const seenStateIds = new Set<string>();
      const resourceIds = new Set(sourceResources.map((item) => item.resource_id).filter((id): id is string => typeof id === "string"));
      const readableStates = [...draftToSave.states];
      const newStateProjections: string[] = [];
      for (const [rowIndex, row] of structuredStateRows.entries()) {
        if (row.kind === "UNRESOLVED") {
          if (row.sourceIndex === null) {
            setMessage(`状态与来源第 ${rowIndex + 1} 项是新条目，必须明确填写结构化状态；旧历史文字可以暂时保留。`);
            return null;
          }
          continue;
        }
        if (row.sourceIndex !== null) {
          if (row.kind === "RESOURCE") {
            if (!resourceIds.has(row.resourceId)) {
              reportValidationFailure(`states.${row.sourceIndex}`, "请选择角色核心构思中已有的资源。");
              return null;
            }
            stateSourceConfirmations.push({source_index: row.sourceIndex, kind: "resource", resource_id: row.resourceId});
          } else {
            const stateId = typeof row.state.state_id === "string" ? row.state.state_id : "";
            stateSourceConfirmations.push({source_index: row.sourceIndex, kind: "state", state_id: stateId});
          }
        }
        if (row.kind !== "STATE") continue;
        const stateId = typeof row.state.state_id === "string" ? row.state.state_id.trim() : "";
        const name = typeof row.state.name === "string" ? row.state.name.trim() : "";
        const purpose = typeof row.state.purpose === "string" ? row.state.purpose.trim() : "";
        const lifecycle = typeof row.state.lifecycle === "string" ? row.state.lifecycle : "";
        if (!/^[a-z][a-z0-9_]{1,39}$/.test(stateId) || resourceIds.has(stateId) || seenStateIds.has(stateId)) {
          reportValidationFailure(`typed_states[${rowIndex}].state_id`, "状态标识无效、重复或与角色资源冲突。");
          return null;
        }
        if (!name || name.length > 24) {
          reportValidationFailure(`typed_states[${rowIndex}].name`, "状态名称必须填写且不超过 24 个字符。");
          return null;
        }
        if (!purpose || purpose.length > 80) {
          reportValidationFailure(`typed_states[${rowIndex}].purpose`, "状态用途必须填写且不超过 80 个字符。");
          return null;
        }
        if (!["persistent", "timed", "event_bound"].includes(lifecycle)) {
          reportValidationFailure(`typed_states[${rowIndex}].lifecycle`, "请选择持续、计时或事件结束。");
          return null;
        }
        const typedState: Record<string, unknown> = {state_id: stateId, name, purpose, lifecycle};
        if (lifecycle === "event_bound") {
          const expiresOn = typeof row.state.expires_on === "string" ? row.state.expires_on : "";
          if (!expiresOn) {
            reportValidationFailure(`typed_states[${rowIndex}].expires_on`, "请选择结束事件。");
            return null;
          }
          typedState.expires_on = expiresOn;
        }
        // WHY: The Typed State lifecycle and its numeric duration are reviewed
        // separately. An unset duration remains a numeric gap, not a reason to
        // discard an otherwise confirmed mechanic source.
        seenStateIds.add(stateId);
        typedStates.push(typedState);
        const projection = structuredStateReadableProjection(typedState);
        if (row.sourceIndex === null) newStateProjections.push(projection);
        else readableStates[row.sourceIndex] = projection;
      }
      draftToSave.typed_states = typedStates;
      draftToSave.states = [...readableStates, ...newStateProjections];
    }

    for (const slot of structuredMechanicSlots) {
      const mechanic = structuredMechanics[slot]
        ?? initialStructuredMechanic(record.draft.skills[slot]);
      const name = typeof mechanic.name === "string" ? mechanic.name.trim() : "";
      const description = typeof mechanic.description === "string" ? mechanic.description.trim() : "";
      const inputType = typeof mechanic.input_type === "string" ? mechanic.input_type : "";
      const trigger = typeof mechanic.trigger === "string" ? mechanic.trigger.trim() : "";
      const role = typeof mechanic.role_in_loop === "string" ? mechanic.role_in_loop : "";
      const activationCost = typeof mechanic.activation_cost_mode === "string" ? mechanic.activation_cost_mode : null;
      const actions = Array.isArray(mechanic.actions)
        ? mechanic.actions.map((item) => asRecord(item) ?? {})
        : [];
      const storedSkill = draftToSave.skills[slot];

      if (!storedSkill) {
        reportValidationFailure(`skills.${slot}`, "请先在角色草稿中保存技能名称和说明，再确认机制规则。");
        return null;
      }
      if (!name || name.length > 32 || !description || description.length > 120 || !inputType || !trigger || trigger.length > 64 || !role) {
        reportValidationFailure(`skills.${slot}.typed_mechanic`, "请填写名称、120 字以内说明、输入方式、64 字以内触发条件和循环职责。");
        return null;
      }
      if ((slot === "e" || slot === "q") && !activationCost) {
        reportValidationFailure(`skills.${slot}.typed_mechanic.activation_cost_mode`, "E/Q 必须明确选择冷却、次数、资源或无消耗。");
        return null;
      }
      if (!actions.length || actions.length > 4) {
        reportValidationFailure(`skills.${slot}.typed_mechanic.actions`, "技能需要 1 至 4 个结构化动作。");
        return null;
      }
      const savedStates = structuredStatesEdited || stageBPreviewStatesConfirmed
        ? structuredStateRows.filter((row) => row.kind === "STATE").map((row) => row.state)
        : (Array.isArray(draftToSave.typed_states) ? draftToSave.typed_states.map((item) => asRecord(item)).filter((item): item is Record<string, unknown> => item !== null) : []);
      const validStateIds = new Set(savedStates.map((state) => state.state_id).filter((id): id is string => typeof id === "string"));
      for (const [actionIndex, action] of actions.entries()) {
        const kind = typeof action.kind === "string" ? action.kind : "";
        const path = `skills.${slot}.typed_mechanic.actions[${actionIndex}]`;
        if (!STRUCTURED_ACTION_OPTIONS.some((item) => item.id === kind)) {
          reportValidationFailure(`${path}.kind`, "请选择机制动作类型。");
          return null;
        }
        const target = typeof action.target === "string" ? action.target : "";
        if (!STRUCTURED_TARGET_OPTIONS.some(([id]) => id === target)) {
          reportValidationFailure(`${path}.target`, "请选择作用对象。");
          return null;
        }
        const triggerText = typeof action.trigger_text === "string" ? action.trigger_text.trim() : "";
        if (!triggerText || triggerText.length > 64) {
          reportValidationFailure(`${path}.trigger_text`, "请填写不超过 64 字的动作条件。");
          return null;
        }
        const detail = typeof action.detail === "string" ? action.detail.trim() : "";
        if (detail.length > 64) {
          reportValidationFailure(`${path}.detail`, "效果说明不能超过 64 个字符。");
          return null;
        }
        const event = typeof action.machine_event === "string" ? action.machine_event : "";
        const allowedEvents = structuredEventsForAction(record, slot as CombatSkillSlotV2, action);
        if (event && !allowedEvents.includes(event)) {
          reportValidationFailure(`${path}.machine_event`, "所选触发时机不适用于此动作和技能槽；请从允许选项中选择。");
          return null;
        }
        if (["damage", "heal", "shield"].includes(kind) && !["percent_atk", "flat"].includes(String(action.unit))) {
          reportValidationFailure(`${path}.unit`, "请选择攻击力百分比或固定数值。");
          return null;
        }
        if (["resource_gain", "resource_spend"].includes(kind)) {
          const referenceId = typeof action.reference_id === "string" ? action.reference_id : "";
          const resource = sourceResources.find((item) => item.resource_id === referenceId);
          const allowedSlots = kind === "resource_gain" ? resource?.gained_by_slots : resource?.spent_by_slots;
          if (!resource || !Array.isArray(allowedSlots) || !allowedSlots.includes(slot)) {
            reportValidationFailure(`${path}.reference_id`, "请选择 Stage A 已授权此技能槽获取或消耗的资源。");
            return null;
          }
        }
        if (["state_apply", "state_consume", "state_clear"].includes(kind)) {
          const referenceId = typeof action.reference_id === "string" ? action.reference_id : "";
          if (!validStateIds.has(referenceId)) {
            reportValidationFailure(`${path}.reference_id`, "请选择已确认的结构化状态。");
            return null;
          }
          const operation = typeof action.state_operation === "string" ? action.state_operation : "";
          const validOperations = kind === "state_apply"
            ? ["create", "create_if_marked_target_exists", "create_after_direct_hit", "create_after_legal_hit"]
            : kind === "state_consume" ? ["consume_on_direct_hit", "consume_then_refresh"] : ["clear"];
          if (!validOperations.includes(operation)) {
            reportValidationFailure(`${path}.state_operation`, "请选择该状态动作支持的变化方式。");
            return null;
          }
        }
      }
      const numericFields = mechanicNumericFields(mechanic);
      const topLevelNumericIds = new Set(
        ["cooldown_seconds", "charges", "action_time_seconds"].map((field) => `skill_${slot}_${field}`),
      );
      const requiredNumericFields = [...new Set([
        ...(storedSkill.required_numeric_fields ?? []).filter((field) => !topLevelNumericIds.has(field)),
        ...numericFields.map((field) => `skill_${slot}_${field}`),
      ])];
      const typedMechanic: Record<string, unknown> = {
        ...mechanic,
        status: "DEFINED",
        name,
        description,
        input_type: inputType,
        trigger,
        role_in_loop: role,
        activation_cost_mode: activationCost,
        actions: actions.map((action) => ({
          ...action,
          machine_event: typeof action.machine_event === "string" && action.machine_event ? action.machine_event : null,
          trigger_text: typeof action.trigger_text === "string" ? action.trigger_text.trim() : "",
          target: typeof action.target === "string" ? action.target : "",
          detail: typeof action.detail === "string" ? action.detail.trim() : "",
        })),
        numeric_fields: numericFields,
      };
      draftToSave.skills[slot] = {
        ...storedSkill,
        trigger,
        required_numeric_fields: requiredNumericFields,
        typed_mechanic: typedMechanic,
      };
      if (slot === "r") draftToSave.r_status = "DEFINED";
    }
    setBusy(true);
    try {
      const response = await fetch(url, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
        expected_revision: record.revision,
        base_draft: baseDraft.current ?? record.draft,
        draft: draftToSave,
        ...(structuredMechanicSlots.length ? {
          structured_mechanic_slots: structuredMechanicSlots,
          confirm_structured_mechanic_slots: confirmedStructuredMechanicSlots.filter((slot) => structuredMechanicSlots.includes(slot)),
        } : {}),
        ...(structuredStatesEdited || stageBPreviewStatesConfirmed ? {
          confirm_structured_states: true,
          structured_state_sources: stateSourceConfirmations,
        } : {}),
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
      setConfirmedStructuredMechanicSlots([]);
      setConfirmStatesAsWording(false);
      dirty.current = false;
      const returnToNumericTask = numericIssueContext !== null || keepCurrentStep;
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
    setNumericIssueContext(focus);
    setPendingNumericIssueFocus(focus);
    setRequestedProductStep(focus.step);
    setMessage(`正在定位到「${focus.label}」的现有编辑字段；没有调用模型。`);
  }
  function persistProductStep(step: AuthoringProductStep) {
    if (!record) return;
    window.sessionStorage.setItem(`combat-authoring-step:${record.draft_id}`, step);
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
    if (generationBlocked) {
      setMessage("任务状态未确认；没有发送新的模型请求。请先检查任务记录。");
      return false;
    }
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
      await refreshAfterProviderFailure(error instanceof Error ? error.message : "技能提案未完成；草稿未修改。请检查模型设置或连接。");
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
  async function refreshAfterProviderFailure(message: string) {
    setMessage(message);
    try {
      onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
    } catch {
      setMessage(`${message} 调用记录刷新失败；请刷新页面核对额度与已保存建议。`);
    }
  }

  async function extendTransportBudget() {
    const budget = run.provider_transport_budget;
    if (!budget || typeof run.revision !== "number" || budget.remaining > 0 || !budget.extension_step || !budget.max_limit || busy
        || budget.limit + budget.extension_step > budget.max_limit) return;
    if (!window.confirm(
      `当前已用 ${budget.used} / ${budget.limit} 次传输。追加 ${budget.extension_step} 次后上限为 ${budget.limit + budget.extension_step}，整条 Run 最多 ${budget.max_limit} 次。后续模型请求可能产生费用；本次只追加额度，不会自动调用模型。确认追加？`,
    )) return;
    setBusy(true);
    try {
      const updated = await apiClient.extendCombatProviderTransportBudget(run.run_id, run.revision, budget.extension_step);
      onRunRefresh(updated);
      setMessage("额度已追加。请按需重新发起机制补全或数值设计；本次未调用模型。");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "额度未追加，请重新核对 Run 调用记录。");
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage("额度追加未获确认，调用记录刷新失败；请重新加载页面核对。");
      }
    } finally {
      setBusy(false);
    }
  }

  async function proposeMechanicRecovery(scope: {sourceId?: string; fields?: string[]; existingEvidence?: boolean} = {}) {
    if (generationBlocked) {
      setMessage("任务状态未确认；机制恢复请求没有发送。请先检查任务记录。");
      return;
    }
    if (!record || busy) return;
    if (!providerReady && !scope.existingEvidence) {
      setMessage("当前模型配置不可用；没有发送请求。请先检查模型设置，手动结构化编辑仍可使用。");
      return;
    }
    if (dirty.current) {
      setMessage("当前有未保存修改。先保存草稿，再生成建议；没有调用模型。");
      return;
    }
    const stageBPreview = record.typed_mechanic_preview;
    const previewedSources = new Set([
      ...Object.keys(stageBPreview?.skills ?? {}).map((slot) => `skills.${slot}`),
      ...(stageBPreview?.states ?? []).map((item) => `states.${item.source_index}`),
    ]);
    const pendingSourceIds = new Set([
      ...(mechanicRecoveryProposal?.skill_suggestions ?? []).map((item) => item.source_id),
      ...(mechanicRecoveryProposal?.state_suggestions ?? []).map((item) => item.source_id),
    ]);
    const allSources = (record.mechanic_recovery_sources ?? []).filter((source) =>
      scope.existingEvidence || (!previewedSources.has(source.source_id) && !pendingSourceIds.has(source.source_id)),
    );
    const sourceIds = scope.sourceId
      ? [scope.sourceId]
      : allSources.map((source) => source.source_id);
    const sourceCount = sourceIds.length;
    if (sourceCount === 0) {
      setMessage("当前没有缺少有效建议的来源；请先审核现有建议，或单独选择技能重新设计。");
      return;
    }
    const requestId = crypto.randomUUID().replaceAll("-", "").toLowerCase();
    const confirmed = scope.existingEvidence || window.confirm(
      `本次将处理 ${sourceCount} 个${scope.sourceId ? "技能来源" : "技能或状态来源"}，默认调用模型 1 次（如遇纯格式契约报错最多自动修正 1 次，总计最多 2 次）。该调用可能产生费用，按当前模型和 Provider 计费。建议只会显示供你审核，不会自动修改草稿、编译 Runtime 或写入 Canon。是否继续？`,
    );
    if (!confirmed) {
      setMessage("已取消机制识别；没有调用模型，草稿未改变。");
      return;
    }
    setBusy(true);
    const requestedDraftId = record.draft_id;
    const requestedRevision = record.revision;
    const requestedSkillSlot = scope.sourceId?.startsWith("skills.")
      ? scope.sourceId.slice("skills.".length)
      : null;
    setMessage(`正在${scope.existingEvidence ? "无费用核对已有证据" : "一次性识别"} ${sourceCount} 个历史来源；草稿不会被自动修改。`);
    try {
      const response = await fetch(`${url}/propose-mechanic-recovery`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          authorized_provider_call: true,
          ...(scope.existingEvidence ? {recovery_mode: "EXISTING_EVIDENCE", authorized_provider_call: false} : {}),
          expected_revision: requestedRevision,
          expected_source_count: sourceCount,
          source_ids: sourceIds,
          ...(scope.sourceId && scope.fields?.length
            ? {fields_by_source: {[scope.sourceId]: scope.fields}}
            : {}),
          ...(!scope.existingEvidence ? {allow_contract_self_heal: true} : {}),
          request_id: requestId,
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {
          error?: {code?: string; message?: string; details?: {field_errors?: Array<{field_path?: string; message?: string}>}};
        } | null;
        const fieldErrors = body?.error?.details?.field_errors ?? [];
        const detail = fieldErrors.length
          ? ` ${fieldErrors.map((item) => `${item.field_path ?? "response"}：${item.message ?? "无法校验"}`).join("；")}`
          : "";
        throw new Error(`${body?.error?.message ?? `机制建议请求失败（HTTP ${response.status}）`}${detail} 原草稿和已有建议保持不变。`);
      }
      const result = await response.json() as MechanicRecoveryProposal;
      const latest = recordRef.current;
      if (
        !latest
        || latest.draft_id !== requestedDraftId
        || latest.revision !== requestedRevision
        || dirty.current
        || (requestedSkillSlot !== null && selectedSkillSlotRef.current !== requestedSkillSlot)
      ) {
        setMessage("模型建议已返回，但期间草稿或当前技能发生变化；旧响应未载入。请先保存或重新选择后重试。");
        return;
      }
      let refreshed: CombatDesignerGenerationRun;
      try {
        refreshed = await apiClient.getCombatSkillKitGenerationRun(run.run_id);
      } catch {
        setMessage("本次建议已保存；历史待审记录暂时无法读取，现有建议仍保留。请刷新页面后继续审核，无需重新生成。");
        return;
      }
      onRunRefresh(refreshed);
      const combined = refreshed.authoring_mechanic_recovery_proposal ?? result;
      if (recordRef.current?.revision !== requestedRevision || dirty.current || combined.expected_revision !== requestedRevision) {
        setMessage("机制建议已保存；草稿修订变化，请重新载入当前建议。");
        return;
      }
      setMechanicRecoveryProposal(combined);
      setDiagnosticsOpen(true);
      window.requestAnimationFrame(() => {
        (document.querySelector('[data-testid="mechanic-recovery-review"]')
          ?? document.querySelector(".combat-minimal-diagnostics"))?.scrollIntoView({block: "center", behavior: "smooth"});
      });
      const errorCount = combined.source_errors?.length ?? 0;
      setMessage(`当前共有 ${combined.skill_suggestions.length + combined.state_suggestions.length} 项有效待审建议${errorCount ? `，另有 ${errorCount} 项缺少可靠证据` : ""}。请逐项审核；未确认内容不会写入。`);
    } catch (error) {
      await refreshAfterProviderFailure(error instanceof Error ? error.message : "机制建议未完成；原草稿、历史文字和已有建议均保留。可继续手动编辑。");
    } finally {
      setBusy(false);
    }
  }
  const handledMechanicRecoveryRequest = useRef<number | null>(null);
  useEffect(() => {
    const request = mechanicRecoveryRequest;
    if (
      !request
      || !record
      || request.runId !== run.run_id
      || request.draftId !== record.draft_id
      || request.revision !== record.revision
      || handledMechanicRecoveryRequest.current === request.id
    ) return;
    handledMechanicRecoveryRequest.current = request.id;
    onMechanicRecoveryRequestHandled(request.id);
    void proposeMechanicRecovery();
  }, [mechanicRecoveryRequest, record, run.run_id, onMechanicRecoveryRequestHandled]);
  function locateCurrentIssue(issue: CurrentDraftValidation["issues"][number]) {
    if (issue.field_path === "typed_states" || issue.field_path === "typed_states_binding_fingerprint" || issue.field_path === "states") {
      setNumericIssueContext(null);
      setRequestedProductStep("skills");
      setPendingNumericIssueFocus({path: "typed_states", step: "skills", label: "状态和资源来源编辑器"});
      setMessage("已打开结构化来源编辑器。请逐条选择已有角色资源，或明确填写状态类型、用途和生命周期；旧文本不会被自动解释。");
      return;
    }
    const stateMatch = /^states\.(\d+)$/.exec(issue.field_path);
    if (stateMatch && record) {
      const stateIndex = Number(stateMatch[1]);
      navigateToNumericIssueRoute({
        path: `states.${stateIndex}`,
        step: "skills",
        stateIndex,
        stateEditorField: "structured-source",
      }, `历史来源第 ${stateIndex + 1} 项`);
      return;
    }
    const skillMatch = /^skills\.([a-z_]+)/.exec(issue.field_path);
    if (skillMatch && SLOTS.some((slot) => slot.id === skillMatch[1])) {
      const slot = skillMatch[1] as CombatSkillSlotV2;
      setNumericIssueContext(null);
      setRequestedProductStep("skills");
      setSelectedSkillSlot(slot);
      setPendingNumericIssueFocus({path: `skills.${slot}.typed_mechanic.actions`, step: "skills", skillSlot: slot, label: `${skillLabel(slot)}结构化机制`});
      setMessage(stageBPreviewSlots.includes(slot)
        ? `${skillLabel(slot)}的 Stage B 结构化候选已预填；请检查技能动作与状态来源，显式确认后再保存。`
        : `${skillLabel(slot)}缺少 Typed 机制来源。请在下方选择动作、事件、目标及资源/状态引用，再显式保存；不会调用模型。`);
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
        }
        setMessage("草稿修订已变化；C3 未修改。已重新读取最新草稿，请再次检查。");
        return false;
      }
      if (!response.ok) throw new Error("C3 update failed");
      const saved = await response.json() as AuthoringDraftRecord;
      baseDraft.current = structuredClone(saved.draft);
      setRecord(saved);
      dirty.current = false;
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
    if (isMechanicDecisionIssue(issue)) {
      const sourcePath = issue.source_path ?? issue.field_path;
      locateCurrentIssue({...issue, field_path: sourcePath});
      const scope = issue.decision_constellation_id
        ? `${issue.decision_constellation_id} 命座`
        : issue.decision_skill_slot
          ? `${skillLabel(issue.decision_skill_slot as CombatSkillSlotV2)}技能`
          : "关联机制";
      return `${issue.message}请查看${scope}效果与已批准机制决定；来源不匹配时需要人工重新审核。没有调用模型或改动既有数值。`;
    }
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
    targetRepair?: {targetId?: string; targetIds?: string[]; sourceAttemptId: string | null; sourceAuthoringId: string | null},
    repairIssueKey?: string,
  ): Promise<boolean> {
    if (generationBlocked) {
      setMessage("任务状态未确认；没有发送新的数值或命座模型请求。请先检查任务记录。");
      return false;
    }
    if (!record || busy) return false;
    setRequestedProductStep(targetConstellationId || proposalScope === "constellations" ? "constellations" : "numbers");
    if (targetConstellationId) setActiveConstellationId(targetConstellationId);
    if (targetAuthoringId) {
      setActiveNumericId(targetAuthoringId);
      setActiveNumericGroupId(numericGroupId(targetAuthoringId));
    }
    const batchTargetIds = targetRepair?.targetIds && targetRepair.targetIds.length > 1
      ? targetRepair.targetIds
      : null;
    const singleTargetId = batchTargetIds ? null : (targetRepair?.targetId ?? targetRepair?.targetIds?.[0] ?? null);
    const hasTargetRepair = Boolean(batchTargetIds || singleTargetId);
    const currentTargetRepairProposal = Boolean(hasTargetRepair && [
      numericProposal,
      run.authoring_numeric_proposal as AuthoringNumericProposal | null | undefined,
    ].some((candidate) => candidate
      && (batchTargetIds
        ? JSON.stringify(candidate.repair_target_ids ?? []) === JSON.stringify(batchTargetIds)
        : candidate.repair_target_id === singleTargetId)
      && candidate.expected_revision === record.revision
      && !["REJECTED", "APPLIED", "RESOLVED"].includes(candidate.status ?? "")));
    if (!providerReady && (!hasTargetRepair || !currentTargetRepairProposal)) {
      setMessage("当前模型配置不可用；没有发送请求。请先检查模型设置。");
      return false;
    }
    const workLabel = candidateParentAttemptId
      ? `${targetConstellationId} 待审机制重设计`
      : redesignExisting ? "整组六命座重设计" : proposalScope === "constellations" ? "六命座" : proposalScope === "numbers" ? "数值与成长" : "数值或命座修改";
    if (!authorized && (!hasTargetRepair || !currentTargetRepairProposal)) {
      const providerLabel = skillRevisionProviderLabel ?? (run.provider + " / " + run.model);
      const taskLabel = batchTargetIds
        ? `全部 ${batchTargetIds.length} 项缺失数值目标`
        : singleTargetId
          ? "当前缺失数值目标"
          : workLabel;
      const confirmed = window.confirm(
        "使用 " + providerLabel + " 为" + taskLabel + "生成提案，默认调用模型 1 次（如遇纯格式契约报错最多自动修正 1 次，总计最多 2 次）。费用按 Provider 实际输入和输出用量结算，金额无法提前准确估算。继续吗？",
      );
      if (!confirmed) return false;
    }
    if (dirty.current) { setMessage("请先保存当前编辑，再请求数值提案。"); return false; }
    const candidateEditKey = candidateParentAttemptId && targetConstellationId
      ? `${candidateParentAttemptId}:${targetConstellationId}`
      : null;
    if (candidateEditKey && proposalConstellationEdits[candidateEditKey]) {
      setMessage("请先保存这条待审命座的手动修改，再请求 AI 重设计机制。");
      return false;
    }
    const operation = reviewNavigation.start(originSource ?? (targetConstellationId ? `mechanic:${targetConstellationId}` : `numeric:${batchTargetIds ? "batch" : singleTargetId ?? targetAuthoringId ?? proposalScope}`), "正在生成修改建议，当前内容和已有候选保留。");
    if (!operation) return false;
    if (redesignExisting) {
      setRedesigningConstellations(true);
      setMessage("正在基于当前角色与已完成技能设计新的 C1–C6；当前命座和数值不会被自动覆盖。");
    } else if (batchTargetIds) {
      setMessage(`正在一次批量补齐 ${batchTargetIds.length} 项缺失数值目标（其他已保存参数保持不变）。`);
    } else if (singleTargetId) {
      setMessage(`正在处理「${singleTargetId}」：优先核对已保存的待审参数；缺少时只生成这一项。`);
    }
    setBusy(true);
    try {
      const response = await fetch(`${url}/propose-numeric`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({instruction: requestInstruction, target_authoring_id: hasTargetRepair ? null : targetAuthoringId, target_constellation_id: targetConstellationId, proposal_scope: proposalScope, redesign_existing: redesignExisting, candidate_parent_attempt_id: candidateParentAttemptId, repair_target_id: singleTargetId, ...(batchTargetIds ? {repair_target_ids: batchTargetIds} : {}), repair_source_attempt_id: batchTargetIds ? null : (targetRepair?.sourceAttemptId ?? null), repair_source_authoring_id: batchTargetIds ? null : (targetRepair?.sourceAuthoringId ?? null), expected_revision: record.revision, allow_unapplied_retry: true, allow_contract_self_heal: true})});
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
      if (!candidateParentAttemptId && !targetConstellationId) {
        window.requestAnimationFrame(() => {
          document.querySelector<HTMLElement>('[data-testid="numeric-task-status"]')
            ?.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
        });
      }
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        setMessage(`${workLabel}提案已显示；任务记录刷新失败，系统没有重复请求。`);
      }
      return true;
    } catch (caught) {
      reviewNavigation.fail(operation, caught instanceof Error ? caught.message : "修改提案未完成，原内容和候选保留。");
      await refreshAfterProviderFailure(caught instanceof Error ? caught.message : "数值提案未完成；草稿未修改。");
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
      const result = await response.json() as {draft: AuthoringDraftRecord; generation_run: CombatDesignerGenerationRun};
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
      if (!response.ok) {
        const body = await response.json().catch(() => null) as {
          error?: {message?: string; details?: {issues?: Array<{field_path?: string; message?: string}>}};
        } | null;
        const error = body?.error;
        const issues = error?.details?.issues ?? [];
        if (response.status === 409) {
          try {
            const latestResponse = await fetch("/api/combat-designer/authoring-drafts/" + encodeURIComponent(record.draft_id));
            if (latestResponse.ok) {
              const latest = await latestResponse.json() as AuthoringDraftRecord;
              baseDraft.current = structuredClone(latest.draft);
              dirty.current = false;
              setRecord(latest);
            }
          } catch {
            // Keep the conflict visible when the latest revision cannot be reloaded.
          }
          setMessage((error?.message ?? "草稿修订已变化。") + " 已尝试重新读取最新草稿；请核对后再应用提案。");
        } else if (response.status === 422 && issues.length > 0) {
          const first = issues[0];
          if (first.field_path) reportValidationFailure(first.field_path, first.message ?? "此字段未通过校验。");
          else setMessage(error?.message ?? "提案未通过校验；草稿保持不变。");
          if (issues.length > 1) setMessage((current) => current + " 另有 " + (issues.length - 1) + " 项问题。");
        } else {
          const detail = typeof error?.message === "string" ? error.message : "";
          const failure = response.status >= 500
            ? "保存服务发生错误（HTTP " + response.status + "）；草稿未修改。"
            : "保存失败（HTTP " + response.status + "）；草稿未修改。";
          setMessage(detail ? detail + " " + failure : failure);
        }
        if (repairContext) onRepairEvent({
          issueId: repairContext.issueId,
          status: "REVALIDATION_FAILED",
          message: error?.message ?? "草稿保存失败（HTTP " + response.status + "）；草稿未修改。",
        });
        return false;
      }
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
    } catch (error) {
      setMessage(error instanceof Error
        ? "无法读取保存结果：" + error.message + "。提案没有应用，草稿保持可恢复。"
        : "无法读取保存结果；提案没有应用，草稿保持可恢复。");
      if (repairContext) onRepairEvent({issueId: repairContext.issueId, status: "REVALIDATION_FAILED", message: "无法确认草稿保存结果；请重新读取草稿。"});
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
    setFinalizeError("");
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
          reportValidationFailure(issue.field_path, issue.message ?? "此内容还没有通过定稿校验。");
        }
        throw new Error(body?.error?.message ?? "作品还未满足创作定稿条件。请处理当前未完成项后重试。");
      }
      const finalized = await response.json() as AuthoringDraftRecord;
      if (!finalized.creative_finalized || finalized.draft.finalization?.status !== "FINALIZED") {
        throw new Error("服务未返回与当前修订绑定的创作定稿；Authoring Draft 保持可恢复。");
      }
      baseDraft.current = structuredClone(finalized.draft);
      dirty.current = false;
      setRecord(finalized);
      setRequestedProductStep("review");
      setFormalDesignOpen(false);
      setAcceptRuntimeGaps(false);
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
          if (refreshed.draft_id === record.draft_id) {
            baseDraft.current = structuredClone(refreshed.draft);
            dirty.current = false;
            setRecord(refreshed);
          }
          if (refreshed.creative_finalized) {
            baseDraft.current = structuredClone(refreshed.draft);
            dirty.current = false;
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
      const visibleError = detail + " 创作草稿未定稿，Canon 未修改。";
      setFinalizeError(visibleError);
      setMessage(visibleError);
      window.requestAnimationFrame(() => {
        document.querySelector<HTMLElement>('[data-testid="authoring-finalize-error"]')
          ?.scrollIntoView({behavior: "smooth", block: "center"});
      });
    } finally {
      setBusy(false);
    }
  }

  async function publishCreativeDesignToCanon() {
    if (!record || dirty.current) {
      setMessage("请先保存修改并完成创作定稿，再写入正式角色库（Canon）。");
      return;
    }
    const roleName = record.draft.character_name || "当前角色";
    if (!window.confirm(
      `确认将「${roleName}」当前已定稿的战斗定位、技能设计、六命座与 1–15 级数值写入正式角色库（characters.yaml 的 combat.creative_design）？\n\n此操作只写入已审核的策划定稿（显式标记 Runtime 未验证），不会覆盖或伪造可执行 Runtime 代码。`,
    )) return;
    setBusy(true);
    try {
      const response = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}/publish-creative-design`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            expected_revision: record.revision,
            confirmation: "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
          }),
        },
      );
      const body = await response.json().catch(() => null) as (AuthoringDraftRecord & {error?: {message?: string}}) | null;
      if (!response.ok || !body || !("draft_id" in body)) {
        throw new Error(body?.error?.message ?? `写入正式角色库失败（HTTP ${response.status}）；原 Canon 未修改。`);
      }
      setFinalizeError("");
      baseDraft.current = structuredClone(body.draft);
      dirty.current = false;
      setRecord(body);
      notifySavedRecord(body);
      const successMsg = `已将「${roleName}」的策划定稿写入正式角色库（Canon）！定位、技能、六命座与 1–15 级数值均已落盘。`;
      setMessage(successMsg);
      onDraftStatus("REVALIDATED", successMsg);
    } catch (caught) {
      const failure = caught instanceof Error ? caught.message : "写入正式角色库失败；原 Canon 未修改。";
      setFinalizeError(failure);
      setMessage(failure);
    } finally {
      setBusy(false);
    }
  }

  async function finalizeAndPublishCreativeDesignToCanon() {
    if (!record || dirty.current) {
      setMessage("请先保存修改，再执行一键定稿并写入正式角色库（Canon）。");
      return;
    }
    const roleName = record.draft.character_name || "当前角色";
    if (!window.confirm(
      `确认完成「${roleName}」的创作定稿，并立即写入正式角色库（characters.yaml 的 combat.creative_design）？\n\n注：Runtime 缺口将记为后续工程化待办，不会覆盖或伪造可执行 Runtime 代码。`,
    )) return;
    setFinalizeError("");
    setBusy(true);
    try {
      let current = record;
      if (!current.creative_finalized) {
        const finResp = await fetch(
          `/api/combat-designer/authoring-drafts/${encodeURIComponent(current.draft_id)}/finalize`,
          {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              expected_revision: current.revision,
              accept_runtime_gaps: true,
            }),
          },
        );
        const finBody = await finResp.json().catch(() => null) as (AuthoringDraftRecord & {
          error?: {message?: string; details?: {issues?: Array<{field_path?: string; message?: string}>}};
        }) | null;
        if (!finResp.ok || !finBody || !("draft_id" in finBody)) {
          const issue = finBody?.error?.details?.issues?.[0];
          if (issue?.field_path) {
            reportValidationFailure(issue.field_path, issue.message ?? "此内容还没有通过定稿校验。");
          }
          throw new Error(finBody?.error?.message ?? `创作定稿失败（HTTP ${finResp.status}）；Canon 未修改。`);
        }
        current = finBody;
        baseDraft.current = structuredClone(current.draft);
        dirty.current = false;
        setRecord(current);
        notifySavedRecord(current);
      }
      const pubResp = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(current.draft_id)}/publish-creative-design`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            expected_revision: current.revision,
            confirmation: "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
          }),
        },
      );
      const pubBody = await pubResp.json().catch(() => null) as (AuthoringDraftRecord & {error?: {message?: string}}) | null;
      if (!pubResp.ok || !pubBody || !("draft_id" in pubBody)) {
        throw new Error(pubBody?.error?.message ?? `写入正式角色库失败（HTTP ${pubResp.status}）；创作定稿已保存，可再次点击写入。`);
      }
      setFinalizeError("");
      baseDraft.current = structuredClone(pubBody.draft);
      dirty.current = false;
      setRecord(pubBody);
      notifySavedRecord(pubBody);
      setRequestedProductStep("review");
      const successMsg = `已完成「${roleName}」创作定稿并写入正式角色库（Canon）！定位、技能、六命座与 1–15 级数值均已落盘。`;
      setMessage(successMsg);
      onDraftStatus("REVALIDATED", successMsg);
      try {
        onRunRefresh(await apiClient.getCombatSkillKitGenerationRun(run.run_id));
      } catch {
        // Keep the saved Canon publication result even if run history refresh fails.
      }
    } catch (caught) {
      const failure = caught instanceof Error ? caught.message : "定稿或写入正式角色库失败。";
      setFinalizeError(failure);
      setMessage(failure);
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
        error?: {
          message?: string;
          details?: {
            reason_code?: string;
            reason?: string;
            field_paths?: string[];
            issues?: Array<{field_path?: string; message?: string}>;
          };
        };
      } | null;
      if (!response.ok) {
        const baseMsg = body?.error?.message ?? `Runtime 编译失败（HTTP ${response.status}）；创作定稿保持不变。`;
        const details = body?.error?.details;
        const extraParts = [
          details?.reason_code ? `原因：${details.reason_code}` : "",
          details?.field_paths?.length ? `字段：${details.field_paths.join("、")}` : "",
          details?.reason ? `详情：${details.reason}` : "",
          details?.issues?.length ? details.issues.map((item) => item.message || item.field_path).filter(Boolean).join("；") : "",
        ].filter(Boolean);
        throw new Error(extraParts.length ? `${baseMsg}（${extraParts.join(" · ")}）` : baseMsg);
      }
      setFinalizeError("");
      const refreshedResponse = await fetch(`/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`);
      if (refreshedResponse.ok) {
        const refreshed = await refreshedResponse.json() as AuthoringDraftRecord;
        setRecord(refreshed);
      }
      setMessage(body?.runtime_draft?.draft_id
        ? `Runtime 候选已编译：${body.runtime_draft.draft_id}。尚未验证，也未写入 Canon。`
        : "Runtime 候选已编译。尚未验证，也未写入 Canon。");
    } catch (caught) {
      const failure = caught instanceof Error ? caught.message : "Runtime 编译失败；创作定稿保持不变。";
      setFinalizeError(failure);
      setMessage(failure);
    } finally {
      setBusy(false);
    }
  }

  async function continueEditing() {
    if (!record) return;
    if (!record.creative_finalized) {
      persistProductStep("skills");
      setRequestedProductStep("skills");
      return;
    }
    if (!window.confirm("该作品已创作定稿；继续修改会将其重新打开为可编辑草稿，完成后需要重新确认定稿。确定继续吗？")) {
      return;
    }
    const reopened = await acceptDraft({...record.draft}, record.revision);
    if (reopened) {
      persistProductStep("skills");
      setRequestedProductStep("skills");
      setMessage("作品已重新打开为可编辑草稿；原有设计内容保持不变。保存修改后需重新确认定稿。");
    }
  }

  async function runGuidedCompletion(request: GuidedCompletionRequest) {
    if (request.runId !== run.run_id) return;
    if (generationBlocked) {
      const message = "任务状态未确认；没有发送新的模型请求。请先检查任务记录。";
      setMessage(message);
      onCompletionProgress({
        status: "PARTIAL",
        currentStep: "任务状态未确认",
        nextStep: "检查任务记录",
        completedSteps: [],
        totalSteps: request.skillSlots.length + Number(request.includeConstellations) + Number(request.includeNumeric),
        callsUsed: 0,
        maxCalls: request.maxCalls,
        resultMessage: message,
      });
      return;
    }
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
      await refreshAfterProviderFailure(caught instanceof Error ? caught.message : "名称候选生成失败；当前作品未修改。");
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
      const saved = result.draft;
      setNameProposalOverride(targetId.startsWith("C")
        ? constellationNameProposalForTarget(result.generation_run, targetId)
        : result.generation_run.authoring_name_proposals?.find((item) => item.attempt_id === nameProposal.attempt_id) ?? null);
      if (pendingConstellationTarget) {
        setNumericProposal(result.generation_run.authoring_numeric_proposal as AuthoringNumericProposal | null);
        setMessage(`名称“${item.candidates[candidateIndex].name}”已更新到待审 ${targetId}；创作草稿尚未接受此命座。`);
      } else {
        baseDraft.current = structuredClone(saved.draft);
        dirty.current = false;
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
        const saved = result.draft;
        baseDraft.current = structuredClone(saved.draft);
        dirty.current = false;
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
    const selectedCatalogTarget = manualNumericCatalogTargetId
      ? (record.numeric_target_catalog?.targets ?? []).find((item) => item.key === manualNumericCatalogTargetId)
      : undefined;
    setRecord({...record, draft: {
      ...record.draft,
      numeric: {
        ...numeric,
        values: [...numeric.values, {
          authoring_id: selectedCatalogTarget ? selectedCatalogTarget.key : authoringId,
          ...(selectedCatalogTarget ? {target_id: selectedCatalogTarget.key} : {}),
          label,
          value,
          unit,
          level_12: null,
          level_15: null,
          level_values: [],
        }],
      },
    }});
    setManualNumericCatalogTargetId("");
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
        values: current.numeric.values.map((item) => {
          if (item.authoring_id !== authoringId) return item;
          const next = {...item, [field]: value || null};
          const target = record?.numeric_target_catalog?.targets.find((entry) => entry.key === (item.target_id ?? ""));
          const nextLevels = target?.growth_policy === "FIXED"
            ? []
            : expandNumericLevelsPreview(
              String(next.value ?? ""),
              next.level_12,
              next.level_15,
            );
          return {...next, level_values: nextLevels};
        }),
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
      onRunRefresh(body.generation_run as CombatDesignerGenerationRun);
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
  const selectedSkillSavedNumbers = record?.draft.numeric?.values.filter((entry) => numericGroupId(entry.authoring_id) === selectedSkillSlot) ?? [];
  const selectedSkillTargetIds = new Set(
    (record?.numeric_target_catalog?.targets ?? []).filter((target) => target.skill_slot === selectedSkillSlot).map((target) => target.key),
  );
  const selectedSkillIssues = record?.validation.issues.filter((issue) =>
    issue.field_path.startsWith(`skills.${selectedSkillSlot}.`) || issue.field_path === `skills.${selectedSkillSlot}`,
  ) ?? [];
  const selectedSkillRuntimeGaps = (record?.runtime_gaps ?? []).filter((gap) =>
    gap.rule_code === "ACTION_RUNTIME_EVENT_GAP"
    && skillSlotFromDiagnosticPath(String(gap.field_path ?? "")) === selectedSkillSlot,
  );
  const selectedSkillIssueCount = selectedSkillIssues.length;
  const selectedSkillConstellations = record?.draft.numeric?.constellations.filter((item) =>
    (item.mechanic_modifiers ?? []).some((value) => {
      const modifier = asRecord(value);
      return modifier?.skill_slot === selectedSkillSlot
        || (typeof modifier?.parameter_id === "string" && selectedSkillSavedNumbers.some((entry) => entry.authoring_id === modifier.parameter_id))
        || (typeof modifier?.target_id === "string" && selectedSkillTargetIds.has(modifier.target_id));
    }),
  ) ?? [];
  const selectedSkillBase = baseDraft.current?.skills[selectedSkillSlot];
  const selectedMechanicTextChanged = Boolean(selectedSkillBase && (
    selectedSkill.trigger !== selectedSkillBase.trigger
    || JSON.stringify(selectedSkill.actions) !== JSON.stringify(selectedSkillBase.actions)
  ));
  const mechanicRecoverySourceCount = record
    ? unresolvedMechanicRecoverySources(record).length
    : 0;
  const mechanicRecoveryItems = mechanicRecoveryProposal
    ? [...mechanicRecoveryProposal.skill_suggestions, ...mechanicRecoveryProposal.state_suggestions]
    : [];
  const mechanicRecoveryMissingSuggestionCount = record
    ? unresolvedMechanicRecoverySources(record).filter((source) =>
      !mechanicRecoveryItems.some((item) => item.source_id === source.source_id),
    ).length
    : 0;
  const roleFields = ["element", "combat_profession", "team_role"] as const;
  const stepIssues = record?.validation.issues ?? [];
  const roleIsFilled = Boolean(record && record.draft.character_name.trim() && roleFields.every((field) => {
    const value = record.draft.combat_identity[field];
    return typeof value === "string" && value.trim() && value !== "unresolved";
  }));
  const skillValidationIssues = stepIssues.some((issue) =>
    issue.field_path.startsWith("skills.")
    || issue.field_path.startsWith("states.")
    || ["states", "typed_states", "typed_states_binding_fingerprint"].includes(issue.field_path),
  );
  const constellationValidationIssues = stepIssues.some((issue) =>
    issue.field_path.startsWith("numeric.constellations")
    || issue.rule_code.startsWith("C3_FIXED_"),
  );
  const numericValidationIssues = stepIssues.some((issue) =>
    issue.field_path.startsWith("numeric.")
    || issue.rule_code.startsWith("NUMERIC_"),
  );
  const pendingMechanicReview = stageBPreviewSlots.length > 0
    || mechanicRecoveryItems.some((item) => {
      const decision = mechanicRecoveryDecisions[item.source_id] ?? "UNDECIDED";
      return decision === "UNDECIDED" || decision === "EDITING" || decision === "ACCEPTED";
    });
  const activeNumericProposalForStep = numericProposal ?? run.authoring_numeric_proposal as AuthoringNumericProposal | null | undefined;
  const pendingNumericReview = isCurrentPendingNumericProposal(
    activeNumericProposalForStep,
    record?.revision,
  );
  const missingSkillSlots = record?.completion_plan?.missing_skill_slots
    ?? record?.missing_slots.filter((slot) => SLOTS.some((item) => item.id === slot))
    ?? [];
  const numericTargetGaps = record?.numeric_target_catalog?.unresolved_targets.length ?? 0;
  const initialNumbersNeedCalibration = Boolean(
    record?.draft.numeric?.values.length
    && record.draft.stage_c_proposal === null
    && run.integrated_numeric_design?.status !== "CALIBRATED",
  );
  const hasRuntimeVerificationGap = Boolean(
    record?.runtime_gaps?.length
    || (record?.runtime_status && record.runtime_status !== "VERIFIED"),
  );
  const productStepStatus: Record<AuthoringProductStep, AuthoringProductStepStatus> = {
    role: !record || !roleIsFilled
      ? "NOT_DESIGNED"
      : stepIssues.some((issue) => issue.field_path === "character_name" || issue.field_path.startsWith("combat_identity."))
        ? "FILLED_WITH_ISSUES"
        : "PASSED_CURRENT_VALIDATION",
    skills: !record
      ? "NOT_DESIGNED"
      : pendingMechanicReview
        ? "AI_PENDING_REVIEW"
        : missingSkillSlots.length > 0
          ? "NOT_DESIGNED"
          : skillValidationIssues || mechanicRecoverySourceCount > 0
            ? "FILLED_WITH_ISSUES"
            : hasRuntimeVerificationGap
              ? "RUNTIME_VALIDATION_REQUIRED"
              : "PASSED_CURRENT_VALIDATION",
    constellations: !record || authoringNeedsConstellations(record)
      ? "NOT_DESIGNED"
      : constellationValidationIssues
        ? "FILLED_WITH_ISSUES"
        : "PASSED_CURRENT_VALIDATION",
    numbers: !record
      ? "NOT_DESIGNED"
      : pendingNumericReview
        ? "AI_PENDING_REVIEW"
        : numericValidationIssues || numericTargetGaps > 0
          ? "FILLED_WITH_ISSUES"
          : authoringNeedsNumericValues(record)
            ? "NOT_DESIGNED"
            : initialNumbersNeedCalibration
              ? "WAITING_CALIBRATION"
              : hasRuntimeVerificationGap
                ? "RUNTIME_VALIDATION_REQUIRED"
                : "PASSED_CURRENT_VALIDATION",
    review: !record
      ? "NOT_DESIGNED"
      : record.creative_finalized
      ? "FINALIZED"
      : stepIssues.length > 0
        ? "FILLED_WITH_ISSUES"
        : "WAITING_HUMAN_REVIEW",
  };
  const productStepDone = Object.fromEntries(
    Object.entries(productStepStatus).map(([step, status]) => [
      step,
      status === "PASSED_CURRENT_VALIDATION" || status === "FINALIZED",
    ]),
  ) as Record<AuthoringProductStep, boolean>;
  const productStepAvailable = {
    role: true,
    skills: true,
    constellations: Boolean(record),
    numbers: true,
    // Review is a safe inspection step; only its finalization action requires
    // complete validation. Authors must be able to carry unfinished work into it.
    review: Boolean(record),
  };
  const visibleConstellations = record ? authoringConstellations(record.draft) : [];
  const isConstellationGroupProposal = numericProposal?.proposal_scope === "constellations"
    && numericProposal.target_constellation_id === null
    && numericProposal.target_authoring_id === null;
  const numericProposalIsActive = Boolean(
    numericProposal
    && hasReviewableNumericProposalContent(numericProposal)
    && !isTerminalNumericProposalStatus(numericProposal.status),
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
  const savedNumericProposalPending = isCurrentPendingNumericProposal(savedNumericProposal, record?.revision)
    && Boolean(savedNumericProposal && (
      savedNumericProposal.proposal_scope === "numbers"
      || savedNumericProposal.target_authoring_id
      || savedNumericProposal.numeric.values.length > 0
    ));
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
    if (run.generation_mode === "design_first" && mechanicRecoverySourceCount > 0) numericBlockers.push("请先审核并保存结构化机制，再设计数值。");
    if (dirty.current) numericBlockers.push("存在未保存编辑；先保存草稿，再生成数值提案。");
    if (savedNumericProposalPending) numericBlockers.push("已有数值提案正在审核；请先处理该提案。");
    if (!providerReady) numericBlockers.push("当前模型配置不可用；检查模型设置后即可生成。");
    if (run.generation_mode !== "design_first" && run.provider_transport_budget?.remaining === 0) numericBlockers.push("当前 Run 调用额度已用完；请先点击上方「追加调用额度（+3 次）」。");
    if (busy) numericBlockers.push("当前创作操作正在处理；完成后可继续生成。");
  }
  const hasSavedNumericValues = currentNumeric.values.length > 0;
  const savedNumericTargetIds = new Set(currentNumeric.values.map((item) => item.target_id).filter((id): id is string => typeof id === "string" && id.length > 0));
  const missingRequiredNumericTargets = (record?.numeric_target_catalog?.targets ?? [])
    .filter((target) => target.eligible !== false && target.required !== false && target.fixed_value == null && !savedNumericTargetIds.has(target.key))
    .map((target) => ({key: target.key, purpose: target.purpose, unit: target.unit, skill_slot: target.skill_slot ?? null}));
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
  const currentDraftIssues = record?.validation.issues ?? [];
  const mechanismSourceIssues = currentDraftIssues.filter((issue) =>
    issue.rule_code === "NUMERIC_TARGET_DEFINITION_REQUIRED"
    && (/^skills\.[a-z_]+$/.test(issue.field_path)
      || /^states\.\d+$/.test(issue.field_path)
      || ["states", "typed_states", "typed_states_binding_fingerprint"].includes(issue.field_path)),
  );
  const numericCoverageIssues = currentDraftIssues.filter((issue) =>
    issue.rule_code === "NUMERIC_RESOURCE_CAP_REQUIRED"
    || issue.rule_code === "NUMERIC_MECHANIC_COVERAGE_REQUIRED"
    || issue.rule_code === "NUMERIC_STATE_DURATION_REQUIRED",
  );
  const editableMissingNumericTargets = record ? missingNumericCatalogTargets(record) : [];
  const numericGapGroups = record ? groupMissingNumericTargets(record, numericCoverageIssues) : [];
  const currentNumericSuggestions = record ? currentV6NumericSuggestions(run, record) : [];
  const groupedCurrentIssues = new Set([...mechanismSourceIssues, ...numericCoverageIssues]);
  const otherCurrentIssues = currentDraftIssues.filter((issue) => !groupedCurrentIssues.has(issue));
  const selectedMechanicDraft = record
    ? structuredMechanics[selectedSkillSlot] ?? initialStructuredMechanic(record.draft.skills[selectedSkillSlot])
    : {};
  const selectedMechanicActions = Array.isArray(selectedMechanicDraft.actions)
    ? selectedMechanicDraft.actions.map((item) => asRecord(item) ?? {})
    : [];
  const selectedMechanicNumericFields = Array.isArray(selectedMechanicDraft.numeric_fields)
    ? selectedMechanicDraft.numeric_fields.filter((item): item is string => typeof item === "string")
    : [];
  const sourceResourceOptions = record && Array.isArray(record.draft.core_concept?.resources)
    ? record.draft.core_concept.resources.map((item) => asRecord(item)).filter((item): item is Record<string, unknown> => item !== null)
    : [];
  const structuredStateOptions = structuredStateRows.filter((row) => row.kind === "STATE");
  function mechanicRecoveryDecisionLabel(item: MechanicRecoveryReviewItem): string {
    const decision = mechanicRecoveryDecisions[item.source_id] ?? "UNDECIDED";
    return ({
      UNDECIDED: "待审核",
      EDITING: "已载入编辑器，尚未确认",
      ACCEPTED: "已确认，待保存",
      REJECTED: "已拒绝",
      KEEP_TEXT: "保留历史文字",
    } as Record<MechanicRecoveryDecision, string>)[decision];
  }
  function mechanicRecoveryOriginLabel(value: string): string {
    if (value === "EXACT_HISTORICAL_PROJECTION") return "历史结构与当前设计逐字段匹配（待确认）";
    if (value === "REUSED_FROM_SAVED_DRAFT") return "沿用已保存字段";
    if (value === "PRESERVED_FROM_EXISTING_TYPED_MECHANIC") return "保留已有结构化字段";
    if (value === "MODEL_INFERENCE_REQUIRES_CONFIRMATION") return "模型推断，待你确认";
    if (value === "DETERMINISTICALLY_DERIVED_FROM_TYPED_MECHANIC") return "按 Typed 机制确定";
    if (value === "DETERMINISTICALLY_DERIVED_FROM_TYPED_STATE") return "按 Typed State 确定";
    if (value === "DETERMINISTICALLY_COMPILED_FROM_TIMING_INTENT") return "由编译器根据建议时机确定";
    if (value === "SYSTEM_RESERVED_FOR_SOURCE") return "系统为原始来源分配";
    return "不适用";
  }
  function mechanicRecoveryFieldLabel(field: string): string {
    const labels: Record<string, string> = {
      name: "技能名称",
      description: "Typed 技能说明",
      trigger: "技能触发条件",
      input_type: "输入方式",
      role_in_loop: "技能循环职责",
      activation_cost_mode: "技能使用消耗方式",
      actions: "机制动作",
      numeric_fields: "所需数值参数",
      all: "全部结构化字段",
      purpose: "状态用途",
      lifecycle: "状态生命周期",
      expires_on: "状态结束条件",
      "actions.kind": "机制类型",
      "actions.trigger_text": "动作说明",
      "actions.timing_intent": "触发时机",
      "actions.target": "作用对象",
      "actions.resource_reference": "资源引用",
      "actions.state_reference": "状态引用",
      "actions.state_operation": "状态操作",
      "actions.runtime_gap": "Runtime 能力缺口",
    };
    return labels[field] ?? field;
  }
  function mechanicRecoverySourceLabel(sourceId: string): string {
    const skillSource = /^skills\.([a-z_]+)$/.exec(sourceId);
    if (skillSource && record) {
      const slot = skillSource[1] as CombatSkillSlotV2;
      const name = record.draft.skills[slot]?.name.trim();
      return `${skillLabel(slot)}${name ? ` · ${name}` : ""}`;
    }
    const stateSource = /^states\.(\d+)$/.exec(sourceId);
    if (stateSource && record) {
      const sourceIndex = Number(stateSource[1]);
      const sourceText = record.draft.states[sourceIndex];
      return sourceText
        ? `历史机制原文「${historicalSourceExcerpt(sourceText)}」`
        : `历史机制来源 ${sourceIndex + 1} · 原文不可读`;
    }
    return "无法识别的历史来源";
  }
  function mechanicRecoveryStateLabel(stateId: string): string {
    const savedStates = Array.isArray(record?.draft.typed_states)
      ? record.draft.typed_states.map((state) => asRecord(state)).filter((state): state is Record<string, unknown> => state !== null)
      : [];
    const proposedState = mechanicRecoveryProposal?.state_suggestions.find((item) =>
      item.typed_state?.state_id === stateId,
    )?.typed_state;
    const state = savedStates.find((candidate) => candidate.state_id === stateId) ?? proposedState;
    if (!state || typeof state.name !== "string" || !state.name) return "尚未确认的状态";
    const sourceItem = mechanicRecoveryProposal?.state_suggestions.find((item) =>
      item.typed_state?.state_id === stateId,
    );
    const sourceText = typeof sourceItem?.source_text === "string" ? sourceItem.source_text : "";
    return sourceText
      ? `${state.name} · 原文「${historicalSourceExcerpt(sourceText)}」`
      : state.name;
  }
  function renderMechanicRecoveryItem(item: MechanicRecoveryReviewItem) {
    const typedMechanic = item.typed_mechanic ?? {};
    const roleLabels: Record<string, string> = {
      setup: "铺垫", build: "积累", payoff: "兑现", bridge: "衔接", follow_up: "追击",
      support: "支援", utility: "功能", defense: "防护", control: "控制", resource: "资源管理",
    };
    const actions = Array.isArray(typedMechanic.actions)
      ? typedMechanic.actions.map((action) => asRecord(action)).filter((action): action is Record<string, unknown> => action !== null)
      : [];
    const numericFieldLabels: Record<string, string> = {
      cooldown_seconds: "冷却时间",
      charges: "使用次数",
      action_time_seconds: "动作时长",
      axis_duration_seconds: "双拍持续时间",
      first_beat_window_seconds: "第一拍判定窗口",
      maximum_gap_after_first_beat_seconds: "两拍最大间隔",
      second_beat_gap_bonus_seconds: "第二拍额外间隔",
    };
    const numericFields = Array.isArray(typedMechanic.numeric_fields)
      ? typedMechanic.numeric_fields.filter((field): field is string => typeof field === "string")
      : [];
    const sourceText = typeof item.source_text === "string"
      ? item.source_text
      : [item.source_text.name, item.source_text.description, item.source_text.trigger,
        ...(Array.isArray(item.source_text.actions) ? item.source_text.actions : [])]
        .filter((part): part is string => typeof part === "string" && part.length > 0).join("；");
    const decision = mechanicRecoveryDecisions[item.source_id] ?? "UNDECIDED";
    const skillLabelText = item.slot ? skillLabel(item.slot as CombatSkillSlotV2) : "";
    const typedState = item.typed_state ?? {};
    const stateId = typeof typedState.state_id === "string" ? typedState.state_id : "";
    const relatedSkillLabels = stateId
      ? mechanicRecoveryProposal?.skill_suggestions
        .filter((suggestion) => suggestion.required_state_ids?.includes(stateId))
        .map((suggestion) => suggestion.slot && SLOTS.some((slot) => slot.id === suggestion.slot)
          ? skillLabel(suggestion.slot as CombatSkillSlotV2)
          : null)
        .filter((label): label is string => Boolean(label)) ?? []
      : [];
    return <article className="combat-mechanic-recovery-suggestion" key={item.source_id} data-testid={`mechanic-recovery-${item.source_id.replaceAll(".", "-")}`}>
      <header>
        <div><h5>{item.source_type === "skill"
          ? `${skillLabelText}机制建议`
          : `历史机制原文「${sourceText ? historicalSourceExcerpt(sourceText) : "原文缺失"}」 · Typed State 候选`}</h5>
          <small>{mechanicRecoveryDecisionLabel(item)}</small></div>
      </header>
      <p><strong>历史设计：</strong>{sourceText || "没有可读的历史文字"}</p>
      {item.source_type === "skill" ? <>
        <p><strong>结构化说明：</strong>{String(typedMechanic.description ?? "未填写")}</p>
        <p><strong>输入方式与循环职责：</strong>{String(typedMechanic.input_type ?? "待确认")} · {roleLabels[String(typedMechanic.role_in_loop ?? "")] ?? "待确认"}</p>
        <p><strong>建议动作：</strong>{actions.length
          ? actions.map((action, index) => {
            const kind = STRUCTURED_ACTION_OPTIONS.find((option) => option.id === action.kind)?.label ?? "其他动作";
            const event = typeof action.machine_event === "string" ? STRUCTURED_EVENT_LABELS[action.machine_event] ?? action.machine_event : "未绑定事件";
            const target = STRUCTURED_TARGET_OPTIONS.find(([id]) => id === action.target)?.[1] ?? "作用对象待确认";
            const reference = typeof action.reference_id === "string" ? ` · 引用 ${action.reference_id}` : "";
            return `${index ? "；" : ""}${kind} · ${event} · ${target}${reference}`;
          })
          : "建议未包含结构化动作"}</p>
        <p><strong>需要数值参数：</strong>{numericFields.length
          ? numericFields.map((field) => numericFieldLabels[field] ?? field).join("、")
          : "当前建议没有额外的数值字段声明"}</p>
        {(item.required_state_ids?.length ?? 0) > 0 && <p role="note">此技能依赖状态：{item.required_state_ids?.map(mechanicRecoveryStateLabel).join("、")}。请同时确认对应状态建议，或在手动编辑器中选择已确认状态。</p>}
      </> : <>
        <p role="note">本次候选将该历史来源解释为 Typed State；原文未被自动认定为正式状态。请确认分类，Resource 必须继续引用 Stage A 资源目录。</p>
        <p><strong>建议状态：</strong>{String(typedState.name ?? "")} · {String(typedState.purpose ?? "")}</p>
        <p><strong>生命周期：</strong>{typedState.lifecycle === "timed" ? "计时" : typedState.lifecycle === "persistent" ? "持续到被消费或清除" : typedState.lifecycle === "event_bound" ? `事件结束（${String(typedState.expires_on ?? "事件待确认")}）` : "待确认"}</p>
        <p role="note"><strong>AI 建议关联技能：</strong>{relatedSkillLabels.length > 0 ? `${relatedSkillLabels.join("、")}（来自本批动作引用，待你确认）` : "本批候选没有建立可验证的技能引用；所属技能待确认"}</p>
        {(item.required_numeric_parameters?.length ?? 0) > 0 && <p role="note">所需数值参数：{item.required_numeric_parameters?.map((parameter) => `${parameter.label}（${parameter.unit}）`).join("、")}</p>}
      </>}
      <p role="status">{item.runtime_check.status === "RUNTIME_GAP" ? "Runtime 能力缺口" : "尚未做 Runtime 验证"}：{item.runtime_check.message}</p>
      {(item.schema_gap_reasons?.length ?? 0) > 0 && <p role="alert"><strong>当前 Typed Schema 无法保存：</strong>{item.schema_gap_reasons?.map((gap) => `${gap.field_path}：${gap.message}`).join("；")}</p>}
      {(item.fields_requiring_confirmation?.length ?? 0) > 0 && <p role="note"><strong>需要你确认：</strong>{item.fields_requiring_confirmation?.map(mechanicRecoveryFieldLabel).join("、")}</p>}
      {(item.runtime_gap_reasons?.length ?? 0) > 0 && <p role="note"><strong>缺口说明：</strong>{item.runtime_gap_reasons?.map((gap) => gap.message).join("；")}</p>}
      <details><summary>字段来源与技术详情</summary>
        <p>历史来源 ID：{item.source_id}</p>
        <ul>{Object.entries(item.field_origins).map(([field, origin]) => <li key={field}>{mechanicRecoveryFieldLabel(field)}：{mechanicRecoveryOriginLabel(origin)}</li>)}</ul>
        <pre>{JSON.stringify(item.source_type === "skill" ? item.typed_mechanic : item.typed_state, null, 2)}</pre>
      </details>
      <div className="combat-mechanic-recovery-actions">
        {decision === "EDITING"
          ? <button className="button-primary" type="button" disabled={busy} onClick={() => confirmEditedMechanicRecoveryItem(item)}>确认采用当前编辑</button>
          : decision !== "ACCEPTED" && <button className="button-primary" type="button" disabled={busy} onClick={() => loadMechanicRecoveryItem(item, true)}>接受此建议</button>}
        <button className="button-secondary" type="button" disabled={busy || decision === "EDITING"} onClick={() => loadMechanicRecoveryItem(item, false)}>载入编辑器修改</button>
        <button className="button-secondary" type="button" disabled={busy} onClick={() => clearMechanicRecoveryItem(item, "REJECTED")}>拒绝建议</button>
        <button className="button-secondary" type="button" disabled={busy} onClick={() => clearMechanicRecoveryItem(item, "KEEP_TEXT")}>保留历史文字</button>
        <button className="button-secondary" type="button" disabled={busy} onClick={() => clearMechanicRecoveryItem(item, "UNDECIDED")}>暂不确定</button>
      </div>
    </article>;
  }
  const compactStatusLabel = !record
    ? "读取中"
    : record.validation.status === "PASSED"
      ? "字段完整"
      : authoringNeedsConstellations(record)
        ? `缺命座与数值 · ${record.validation.issues.length} 项待办`
        : record.validation.issues.length > 0
          ? `${record.validation.issues.length} 项待办`
          : "草稿已保存";
  return <section ref={reviewNavigation.rootRef} className={`combat-authoring-draft${minimalWorkspace ? " combat-authoring-draft-minimal" : ""}${numericProposalBelongsToNumbers ? " combat-numeric-review-open" : ""}`} aria-label="可编辑创作草稿" data-draft-id={record?.draft_id ?? initialDraftRecord?.draft_id} onClickCapture={(event) => {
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
      <div>{!minimalWorkspace && <p className="section-label">当前作品</p>}<h3>{minimalWorkspace ? `${record?.draft.character_name || "角色"} · ${moduleView === "growth" ? "命座与数值" : moduleView === "review" ? "审核与定稿" : "技能编辑"}` : "角色设计工作台"}</h3></div>
      <div className="combat-authoring-heading-actions">
        {record && <span className="combat-authoring-revision">{minimalWorkspace ? `${compactStatusLabel} · r${record.revision}` : `修订 ${record.revision}`}</span>}
        {minimalWorkspace && record && (dirty.current || moduleView !== "review") && (
          <button
            className={dirty.current ? "button-primary" : "button-secondary"}
            type="button"
            disabled={busy || !dirty.current}
            onClick={() => void save()}
          >
            {busy ? "正在保存…" : dirty.current ? "保存草稿" : "已保存"}
          </button>
        )}
      </div>
    </header>
    {minimalWorkspace && run.generation_mode !== "design_first" && run.provider_transport_budget?.remaining === 0 && <aside role="status" className="combat-stage-guidance">
      <p>该 Run 调用额度已用完（{run.provider_transport_budget.used} / {run.provider_transport_budget.limit} 次）。已保存草稿和建议可继续审核。</p>
      {run.provider_transport_budget.extension_step && run.provider_transport_budget.max_limit
        && run.provider_transport_budget.limit + run.provider_transport_budget.extension_step <= run.provider_transport_budget.max_limit
        ? <button className="button-secondary" type="button" disabled={busy || generationBlocked || typeof run.revision !== "number"} onClick={() => void extendTransportBudget()}>
          追加调用额度（+{run.provider_transport_budget.extension_step} 次）
        </button>
        : <small>已达到可追加的硬上限。</small>}
    </aside>}
    {message && <p className="combat-authoring-feedback" role="status">{message}</p>}
    {record && numericIssueContext && activeProductStep !== "numbers" && <aside className="combat-numeric-issue-edit-context" aria-label="数值问题处理导航" data-testid="numeric-issue-edit-context">
      <strong>正在处理：{numericIssueContext.label ?? "数值验证问题"}</strong>
          <p>使用右上角「保存草稿」写入草稿；保存后会返回数值方案并重新读取诊断。</p>
      {!dirty.current && <button className="button-secondary" type="button" disabled={busy} onClick={returnToNumericTaskWithoutSaving}>返回数值审核</button>}
    </aside>}
    {!record && run.status === "FAILED" && run.current_stage === "skill_mechanics" && <button className="button-secondary" type="button" disabled={busy} onClick={() => void recover()}>从响应恢复技能草稿</button>}
    {record && <>
      {!minimalWorkspace && <div className="combat-authoring-status" data-status={record.product_status}>
        <span data-testid="current-authoring-validation" data-validation={record.validation.status}>{record.validation.status === "PASSED" ? "当前草稿字段完整" : `当前草稿有 ${record.validation.issues.length} 项未通过`}</span>
        <span>{runtimeStatusLabel(record.runtime_status)}</span>
      </div>}
      <DraftSourceNotice source={record.source_compatibility} />
      {!minimalWorkspace && <>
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
          data-step-status={productStepStatus[step.id]}
          disabled={!productStepAvailable[step.id]}
          onClick={() => setRequestedProductStep(step.id)}
        >
          <span>{step.label}</span>
          <small>{AUTHORING_PRODUCT_STEP_STATUS_LABELS[productStepStatus[step.id]]}</small>
        </button>)}
      </nav>
      </>}
      {minimalWorkspace && moduleView === "growth" && (
        <nav className="combat-minimal-growth-switch" aria-label="命座与数值切换">
          <button
            type="button"
            className={activeProductStep === "constellations" ? "button-primary" : "button-secondary"}
            aria-pressed={activeProductStep === "constellations"}
            onClick={() => setRequestedProductStep("constellations")}
          >
            六命座（{visibleConstellations.filter((item) => item.name.trim() && item.effect.trim()).length}/6）
          </button>
          <button
            type="button"
            className={activeProductStep === "numbers" ? "button-primary" : "button-secondary"}
            aria-pressed={activeProductStep === "numbers"}
            onClick={() => setRequestedProductStep("numbers")}
          >
            数值参数（{currentNumeric.values.length}）
          </button>
        </nav>
      )}
      {(record.validation.issues.length > 0 || mechanicRecoverySourceCount > 0 || Boolean(mechanicRecoveryProposal)) && (() => { const issuesNode = <section className="combat-authoring-current-issues" aria-label="当前草稿问题" data-validation-revision={record.validation.revision}>
        <header><div><p className="section-label">当前草稿校验</p><strong>待处理 {record.validation.issues.length} 项</strong><small>这些问题来自当前已保存修订；另有 {stageBPreviewSlots.length} 个当前 Stage B 候选待审核，以及 {mechanicRecoverySourceCount} 个没有候选的历史来源。</small></div></header>
        {(mechanismSourceIssues.length > 0 || mechanicRecoverySourceCount > 0 || Boolean(mechanicRecoveryProposal)) && <section className="combat-authoring-issue-group" aria-label="技能机制来源需要确认" data-testid="diagnostic-group-mechanism-source">
          <header><h4>技能机制来源需要确认</h4><p>{mechanismSourceIssues.length} 条诊断，{stageBPreviewSlots.length} 个 Stage B 候选待审核，{mechanicRecoverySourceCount} 个历史来源可用 AI 补全。文字内容保留；不会从自然语言静默重建机制。</p></header>
          <section className="combat-mechanic-recovery" aria-label="AI 批量机制建议" data-testid="mechanic-recovery-entry">
            {minimalWorkspace ? (
              <>
                <button className="button-primary" type="button" disabled={busy || !providerReady || dirty.current || mechanicRecoveryMissingSuggestionCount === 0} onClick={() => void proposeMechanicRecovery()}>
                  {busy ? "当前操作处理中…" : `AI 识别待补全机制（${mechanicRecoveryMissingSuggestionCount} 项）`}
                </button>
                <details className="combat-authoring-advanced">
                  <summary>更多恢复选项</summary>
                  <button className="button-secondary" type="button" disabled={busy || dirty.current} onClick={() => void proposeMechanicRecovery({existingEvidence: true})}>从已有证据恢复候选（无费用）</button>
                  {!dirty.current && <a className="button-secondary" href={`/skills?character_id=${encodeURIComponent(run.character_id)}&draft_id=${encodeURIComponent(record.draft_id)}&view=generation&from=studio`}>前往当前 Draft 的 V6 联合补全</a>}
                </details>
              </>
            ) : (
              <>
                <p>先核对已有证据：只恢复与当前技能原文逐字段匹配的历史结构。缺少事件、状态归属或数值依据时保留未知，随后可授权一次批量 AI 补全。</p>
                <button className="button-secondary" type="button" disabled={busy || dirty.current} onClick={() => void proposeMechanicRecovery({existingEvidence: true})}>从已有证据恢复候选（无费用）</button>
                <p>需要同时重新提出机制、初始数值与命座时，可使用当前 Draft 的 V6 联合候选。生成仍需模型授权；审核前保持原作品，局部采纳继续检查共享资源与状态依赖。</p>
                {!dirty.current && <a className="button-secondary" href={`/skills?character_id=${encodeURIComponent(run.character_id)}&draft_id=${encodeURIComponent(record.draft_id)}&view=generation&from=studio`}>前往当前 Draft 的 V6 联合补全</a>}
                {stageBPreviewSlots.length > 0
                  ? <p>本次 Stage B 已提供 {stageBPreviewSlots.length} 个结构化候选；这些内容只填入当前编辑器。先检查并显式确认后才能写入草稿。</p>
                  : <p>预计处理 {mechanicRecoveryMissingSuggestionCount} 个尚无有效建议的来源（包含技能和状态），最多 1 次模型调用。可能产生费用；取消确认不会发起请求。AI 只预填供审核的建议，只有你确认并保存的项目才写入 Typed IR。</p>}
                <button className="button-primary" type="button" disabled={busy || !providerReady || dirty.current || mechanicRecoveryMissingSuggestionCount === 0} onClick={() => void proposeMechanicRecovery()}>
                  {busy ? "当前操作处理中…" : "AI 批量补全结构化机制"}
                </button>
              </>
            )}
            {!providerReady && <small className="error-text">模型未配置或当前离线；没有调用 Provider。手动编辑器仍可用。<a href="/studio/settings">前往模型设置</a></small>}
            {dirty.current && <small role="status">存在未保存修改；先保存草稿再运行 AI 识别，没有发起模型请求。</small>}
            {busy && <small role="status">当前操作正在执行；等待完成后再提交，避免重复请求。</small>}
            {mechanicRecoverySourceCount === 0 && stageBPreviewSlots.length === 0 && <small>当前没有待补全来源；需要时仍可在下方手动编辑。</small>}
          </section>
          {mechanicRecoveryProposal && <section className="combat-mechanic-recovery-review" aria-label="批量机制建议审核" data-testid="mechanic-recovery-review">
            <header><h4>批量建议审核</h4><p>{mechanicRecoveryProposal.history_review ? "历史有效建议 · 读取不产生模型调用" : mechanicRecoveryProposal.recovery_mode === "EXISTING_EVIDENCE" ? "已有来源确定性恢复 · 0 次模型调用" : "本次最多 1 次模型调用"}，共有 {mechanicRecoveryItems.length} 条有效待审建议（含历史保留项）；草稿当前仍未写入。先逐条审核，再保存已确认项。</p></header>
            {mechanicRecoveryProposal.recovery_mode === "EXISTING_EVIDENCE" && <section aria-label="已有数值证据">
              <h5>已有数值与命座</h5>
              {mechanicRecoveryProposal.numeric_evidence
                ? <><ul>{mechanicRecoveryProposal.numeric_evidence.values.map((item) => <li key={item.authoring_id}>{item.label}：{item.value} {item.unit} · 已有 Draft 值 · {item.target_id ?? item.authoring_id}</li>)}</ul><p>已保留 {mechanicRecoveryProposal.numeric_evidence.constellations.length} 项命座。机制接受后按当前 Numeric Target 重新校验。</p></>
                : <p>未保存数值依据：冷却、动作时间、倍率与资源数量仍为未知；本次没有生成占位值。</p>}
              <button className="button-secondary" type="button" onClick={() => setRequestedProductStep("numbers")}>查看或修改已有数值</button>
            </section>}
            {mechanicRecoveryProposal.warnings.map((warning, index) => <p role="note" key={index}>{warning}</p>)}
            {mechanicRecoveryProposal.historical_stage_b_source && <details>
              <summary>历史 Stage B 响应 · {mechanicRecoveryProposal.historical_stage_b_source.status === "AVAILABLE" ? "可读取，尚未采纳" : "不可用或未保存"}</summary>
              <p>历史响应只作为来源证据；它与当前草稿不一致时不会覆盖当前设计。</p>
              {mechanicRecoveryProposal.historical_stage_b_source.skills
                && Object.entries(mechanicRecoveryProposal.historical_stage_b_source.skills).map(([slot, evidence]) => <article key={slot}>
                  <strong>{skillLabel(slot as CombatSkillSlotV2)} · 历史 Stage B 证据</strong>
                  <pre className="combat-json-readonly">{JSON.stringify(evidence, null, 2)}</pre>
                </article>)}
              {mechanicRecoveryProposal.historical_stage_b_source.states.length > 0
                && <pre className="combat-json-readonly">{JSON.stringify(mechanicRecoveryProposal.historical_stage_b_source.states, null, 2)}</pre>}
            </details>}
            {mechanicRecoveryProposal.current_numeric_target_catalog && <details>
              <summary>当前 Numeric Target 目录 · {mechanicRecoveryProposal.current_numeric_target_catalog.targets.length} 个目标 · {mechanicRecoveryProposal.current_numeric_target_catalog.gaps.length} 个结构缺口</summary>
              <ul>{mechanicRecoveryProposal.current_numeric_target_catalog.targets.map((target, index) => <li key={`${String(target.target_id ?? "target")}:${index}`}>
                {String(target.purpose ?? "未命名数值目标")} · {String(target.unit ?? "单位待确认")}
                <details><summary>目标来源</summary><code>{String(target.target_id ?? "目标 ID 未知")}</code> · {String(target.field_path ?? "来源字段未知")}</details>
              </li>)}</ul>
              {mechanicRecoveryProposal.current_numeric_target_catalog.gaps.length > 0 && <ul aria-label="数值目标结构缺口">
                {mechanicRecoveryProposal.current_numeric_target_catalog.gaps.map((gap, index) => <li key={`${String(gap.field_path ?? "gap")}:${index}`}>
                  {String(gap.message ?? "数值目标缺少可验证的机制来源。")}
                </li>)}
              </ul>}
              <p>本次机制建议不会更改数值；接受结构化机制后，数值目标会按同一目录重新核对。</p>
            </details>}
            {mechanicRecoveryProposal.coverage.unmatched_state_source_ids.length > 0 && <p role="note">以下历史机制来源没有形成可直接关联的 Typed State 建议，原文字保留并继续显示待确认：{mechanicRecoveryProposal.coverage.unmatched_state_source_ids.map(mechanicRecoverySourceLabel).join("；")}。可用手动编辑器选择 Stage A 资源或填写状态。</p>}
            {mechanicRecoveryItems.length > 0
              ? <div className="combat-mechanic-recovery-list">{mechanicRecoveryItems.map(renderMechanicRecoveryItem)}</div>
              : <p>{mechanicRecoveryProposal.recovery_mode === "EXISTING_EVIDENCE"
                ? "没有找到与当前原文一致的历史结构；请查看下方具体缺口，可授权一次批量 AI 补全或补充来源证据。"
                : "模型没有返回可关联的结构化建议；查看具体缺口后补充约束，再决定是否重新授权。原文保持不变。"}</p>}
            {(mechanicRecoveryProposal.source_errors?.length ?? 0) > 0 && <section aria-label="未能结构化的来源" className="combat-mechanic-recovery-errors">
              <h5>部分来源需要人工处理</h5>
              {mechanicRecoveryProposal.source_errors?.map((sourceError) => <article key={sourceError.source_id}>
                <strong>{mechanicRecoverySourceLabel(sourceError.source_id)}</strong>
                <small>来源 ID：{sourceError.source_id}</small>
                {sourceError.field_errors.map((fieldError, index) => <p key={`${fieldError.field_path ?? "source"}-${index}`} role={fieldError.rule_code === "SCHEMA_GAP" ? "note" : "alert"}>
                  {fieldError.rule_code === "SCHEMA_GAP" ? "Schema 缺口" : "未能补全"}{fieldError.field_path ? ` · ${fieldError.field_path}` : ""}：{presentCombatDiagnosticMessage(fieldError.message, fieldError.rule_code) || "当前内容无法通过 Typed 校验。"}
                </p>)}
              </article>)}
            </section>}
            {mechanicRecoveryItems.some((item) => mechanicRecoveryDecisions[item.source_id] === "ACCEPTED") && <button className="button-primary" type="button" disabled={busy || !dirty.current} onClick={() => void save(true)}>保存已确认项并重新检查</button>}
          </section>}
          <ul>
            {mechanismSourceIssues.map((issue) => {
              const stateIndexMatch = /^states\.(\d+)$/.exec(issue.field_path);
              const stateIndex = stateIndexMatch ? Number(stateIndexMatch[1]) : null;
              const stateSourceText = stateIndex !== null ? record.draft.states[stateIndex] : null;
              const stateRoot = Boolean(stateIndexMatch)
                || ["states", "typed_states", "typed_states_binding_fingerprint"].includes(issue.field_path);
              const slot = /^skills\.([a-z_]+)$/.exec(issue.field_path)?.[1];
              return <li key={`${issue.field_path}:${issue.rule_code}`}>
                {stateRoot
                  ? <div className="combat-authoring-issue-locations">
                    <strong>{stateSourceText
                      ? `历史机制原文「${historicalSourceExcerpt(stateSourceText)}」`
                      : "历史机制来源 · 需要选择具体条目"}</strong>
                    {stateSourceText && <p>{stateSourceText}</p>}
                    {stateIndexMatch
                      ? <button
                        className="button-secondary"
                        type="button"
                        onClick={() => locateCurrentIssue(issue)}
                      >定位这段原文</button>
                      : record.draft.states.length > 0
                      ? record.draft.states.map((declaration, stateIndex) => <button
                        key={`${stateIndex}:${declaration}`}
                        className="button-secondary"
                        type="button"
                        onClick={() => locateCurrentIssue({...issue, field_path: `states.${stateIndex}`})}
                      >定位「{historicalSourceExcerpt(declaration)}」</button>)
                      : <p>没有保存的状态条目可定位；当前没有可编辑来源。</p>}
                  </div>
                  : <button className="combat-authoring-issue-locator" type="button" onClick={() => locateCurrentIssue(issue)}>
                    前往 {slot ? `${skillLabel(slot as CombatSkillSlotV2)} · ${record.draft.skills[slot]?.name || "机制来源"}` : "对应技能来源"}
                  </button>}
                <details><summary>技术详情</summary><p>{issue.field_path} · {issue.rule_code}</p><p>{issue.message}</p></details>
              </li>;
            })}
          </ul>
        </section>}
        {numericCoverageIssues.length > 0 && <section className="combat-authoring-issue-group combat-numeric-gap-summary" aria-label="按技能汇总的数值缺口" data-testid="diagnostic-group-numeric-targets">
          <header>
            <div>
              <h4>按技能汇总待设计数值</h4>
              <p>{editableMissingNumericTargets.length} 个缺失目标，归入 {numericGapGroups.length} 组。Draft 中已有的数值保持原样；当前没有绑定到 revision {record.revision} 的 V6 候选时，不显示或制造建议值。</p>
            </div>
            <small>{numericCoverageIssues.length} 条校验诊断</small>
          </header>
          <p role="note">没有可信来源的目标保持未知，不使用占位值。让现有 V6 联合流程按完整技能组生成机制与初始数值提案，再在统一候选审核页编辑并选择采纳。调用前会显示 Provider、模型和预算并要求你确认。</p>
          <a
            className="button-primary combat-numeric-gap-ai-entry"
            data-testid="design-missing-numeric-values"
            href={`/skills?character_id=${encodeURIComponent(record.character_id ?? run.character_id)}&draft_id=${encodeURIComponent(record.draft_id)}&view=generation&from=studio`}
          >让 AI 设计缺失数值</a>
          {numericGapGroups.map((group) => <section className="combat-authoring-numeric-issue" key={group.id} data-testid={`numeric-gap-group-${group.id}`}>
            <header><h5>{group.label}</h5><small>{group.targets.length > 0 ? `${group.targets.length} 项` : "机制来源待确认"}</small></header>
            {group.targets.length > 0
              ? <ul className="combat-authoring-numeric-target-list combat-numeric-gap-read-list">{group.targets.map((target) => {
                const label = numericTargetReadableLabel(target, record.draft);
                const suggestion = numericSuggestionForTarget(currentNumericSuggestions, target);
                const suggestionReviewHref = `/skills?character_id=${encodeURIComponent(record.character_id ?? run.character_id)}&draft_id=${encodeURIComponent(record.draft_id)}&view=review&focus=numeric&from=studio`;
                return <li key={target.key} data-testid={`numeric-target-${target.key}`}>
                  <strong>{label}</strong>
                  {suggestion
                    ? <p className="combat-ai-suggestion-state"><b>AI 建议 · 未确认</b>：{String(suggestion.value)} {numericUnitLabel(suggestion.unit)} · Stage B 初始值
                      {suggestion.calibratedValue !== undefined && String(suggestion.calibratedValue) !== String(suggestion.value)
                        ? `；Stage C 校准建议 ${String(suggestion.calibratedValue)} ${numericUnitLabel(suggestion.unit)}`
                        : ""}
                      {suggestion.rationale && <small>依据：{suggestion.rationale}</small>}
                      <a href={suggestionReviewHref}>在同一 V6 候选审核页编辑并选择采纳</a>
                    </p>
                    : <p className="combat-numeric-gap-status">待 AI 设计 · 暂无可信数值</p>}
                  <details><summary>专业详情</summary>
                    <dl>
                      <dt>Numeric Target ID</dt><dd>{target.key}</dd>
                      <dt>字段来源</dt><dd>{target.field_path}</dd>
                      <dt>单位与范围</dt><dd>{target.unit} · {numericUnitLabel(target.unit)} · {target.allowed_units.join(" / ")}</dd>
                      <dt>目标来源</dt><dd>{target.source_fingerprint ?? "当前目录未提供来源指纹"}</dd>
                      <dt>Runtime</dt><dd>{target.runtime_status === "AUTHORING_ONLY" ? "仅创作侧；数值填写不会验证 Runtime" : "仍需独立核验"}</dd>
                    </dl>
                  </details>
                </li>;
              })}</ul>
              : <div role="note"><p>{group.issues.map((issue) => issue.message).join("；") || "当前目录尚未建立安全可编辑的目标。"}</p>
                <p>请先确认对应技能或机制来源；不会为通过校验创建虚假参数。</p></div>}
          </section>)}
          <details className="combat-numeric-gap-manual-fallback">
            <summary>手动补充数值（仅当你已有可信依据时）</summary>
            <p>这里的保存只写入 Authoring Draft，并重新运行现有校验；不知道的值应留空。成长要求、机制绑定和 Runtime 能力仍由原校验器处理。</p>
            {numericGapGroups.flatMap((group) => group.targets).map((target) => {
              const savedValue = record.draft.numeric?.values.find((entry) =>
                entry.target_id === target.key
                || entry.authoring_id === target.key
                || (target.saved_authoring_id && entry.authoring_id === target.saved_authoring_id),
              );
              const label = numericTargetReadableLabel(target, record.draft);
              return <label className="combat-numeric-manual-value" key={`manual:${target.key}`}>{label} · 基础数值
                <input
                  type="number"
                  min="0"
                  step="any"
                  data-diagnostic-path={`numeric.values.${target.key}.value`}
                  aria-label={`${label}基础数值`}
                  value={savedValue?.value ?? ""}
                  onChange={(event) => updateCatalogNumericValue(target, event.target.value)}
                />
                <small>{target.growth_policy === "REQUIRED" ? "还需满足目录要求的等级成长曲线。" : "保存后仍需通过机制绑定和 Runtime 边界校验。"}</small>
              </label>;
            })}
            {numericGapGroups.flatMap((group) => group.issues).length > 0 && <details>
              <summary>没有可安全编辑目标的诊断</summary>
              <ul>{numericGapGroups.flatMap((group) => group.issues).map((issue, index) => <li key={`${issue.field_path}:${issue.rule_code}:${index}`}>
                {issue.message}<small>{issue.rule_code} · {issue.field_path}</small>
              </li>)}</ul>
            </details>}
            <button className="button-secondary" type="button" disabled={busy || !dirty.current} onClick={() => void save(true)}>
              {busy ? "正在保存…" : "保存可信手工值并重新检查"}
            </button>
          </details>
        </section>}
        {otherCurrentIssues.length > 0 && <section className="combat-authoring-issue-group" aria-label="其他草稿问题">
          <header><h4>其他待处理问题</h4><p>{otherCurrentIssues.length} 项需要分别核对。</p></header>
          <ul>{otherCurrentIssues.map((issue, index) => <li key={`${issue.field_path}:${issue.rule_code}:${index}`}>
            <button className="combat-authoring-issue-locator" type="button" onClick={() => locateCurrentIssue(issue)}>{issue.message}</button>
            <details><summary>技术详情</summary><p>{issue.field_path} · {issue.rule_code}</p></details>
          </li>)}</ul>
        </section>}
      </section>; return minimalWorkspace ? (
        record.validation.issues.length === 0 && mechanicRecoverySourceCount === 0 && !mechanicRecoveryProposal ? null : (
          <details
            className="combat-minimal-diagnostics"
            open={diagnosticsOpen || moduleFocus === "mechanic-recovery" || Boolean(mechanicRecoveryProposal && mechanicRecoveryItems.length > 0)}
            onToggle={(event) => setDiagnosticsOpen(event.currentTarget.open)}
          >
            <summary>
              <strong>检查与待办（{record.validation.issues.length} 项{mechanicRecoverySourceCount > 0 ? ` · ${mechanicRecoverySourceCount} 项待识别机制` : ""}）</strong>
              <small>展开查看明细与高级工具</small>
            </summary>
            {issuesNode}
          </details>
        )
      ) : issuesNode; })()}
      {!minimalWorkspace && <>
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
      </>}
      {activeProductStep === "role" && <section className="combat-authoring-role-panel" aria-label="角色定位与需求">
        <header className="combat-authoring-section-heading"><div><p className="section-label">第一步</p><h4>角色定位与需求</h4><p>确认角色职责与设计目标，再进入技能机制。</p></div></header>
        <p className="combat-authoring-brief">{run.brief?.trim() || "本任务没有单独保存的设计需求说明。"}</p>
        <label>角色名称<input aria-label="创作角色名称" value={record.draft.character_name} onChange={(event) => {
          dirty.current = true;
          setRecord({...record, draft: {...record.draft, character_name: event.target.value}});
        }} /></label>
        <div className="combat-identity-grid">{(["element", "combat_profession", "team_role"] as const).map((field) => {
          const current = String(record.draft.combat_identity[field] ?? "unresolved");
          const options = Object.entries(COMBAT_IDENTITY_LABELS[field]);
          const updateIdentity = (value: string) => {
            dirty.current = true;
            setRecord({...record, draft: {...record.draft, combat_identity: {...record.draft.combat_identity, [field]: value}}});
          };
          return <label key={field}>{field === "element" ? "属性" : field === "combat_profession" ? "战斗职业" : "队伍职责"}
            <select aria-label={field === "element" ? "角色属性" : field === "combat_profession" ? "角色战斗职业" : "角色队伍职责"} value={current} onChange={(event) => updateIdentity(event.target.value)}>
              {!COMBAT_IDENTITY_LABELS[field][current] && <option value={current}>{identityDisplay(field, current)}</option>}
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
      {activeProductStep === "skills" && run.generation_mode === "design_first" && acceptedDraftRunMatches(run, record) && (
        minimalWorkspace ? (
          <details className="combat-minimal-subdrawer">
            <summary><strong>AI 微调当前技能</strong><small>仅按意见修改单槽位，不动其他技能</small></summary>
            <V6SkillRevisionWorkspace
              draft={record}
              run={run}
              preferredSlot={selectedSkillSlot}
              providerReady={providerReady}
              providerLabel={skillRevisionProviderLabel ?? (run.provider + " / " + run.model)}
              disabled={dirty.current || busy || generationBlocked}
              onBusyChange={setBusy}
              onSaved={(saved) => {
                baseDraft.current = structuredClone(saved.draft);
                dirty.current = false;
                setRecord(saved as AuthoringDraftRecord);
              }}
              onRunRefresh={onRunRefresh}
            />
          </details>
        ) : (
          <V6SkillRevisionWorkspace
            draft={record}
            run={run}
            preferredSlot={selectedSkillSlot}
            providerReady={providerReady}
            providerLabel={skillRevisionProviderLabel ?? (run.provider + " / " + run.model)}
            disabled={dirty.current || busy || generationBlocked}
            onBusyChange={setBusy}
            onSaved={(saved) => {
              baseDraft.current = structuredClone(saved.draft);
              dirty.current = false;
              setRecord(saved as AuthoringDraftRecord);
            }}
            onRunRefresh={onRunRefresh}
          />
        )
      )}
      {activeProductStep === "skills" && <section className="combat-authoring-skill-workspace" aria-label="角色技能组">
        {!minimalWorkspace && <header className="combat-authoring-section-heading combat-authoring-name-group-heading">
          <div><p className="section-label">名称工作流</p><h4>技能命名</h4><p>仅修改名称字段；技能效果与机制保持不变。</p></div>
          <button className="button-secondary" type="button" disabled={busy} onClick={() => void proposeName("skill_group", null)}>AI 优化整组名称</button>
        </header>}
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
            <div><p className="section-label">{selectedSkillInfo.label}</p><h4>{selectedSkill.name || "待补全"}</h4>{!minimalWorkspace && <p>{selectedSkill.description || "先补充技能说明和触发条件。"}</p>}</div>
            <span className="combat-status-pill" data-status={selectedSkillSlot === "r" && record.draft.r_status === "NO_SKILL" ? "optional" : selectedSkill.name && selectedSkill.description ? "complete" : "incomplete"}>
              {selectedSkillSlot === "r" && record.draft.r_status === "NO_SKILL"
                ? "R 未配置 · 可选"
                : !selectedSkill.name || !selectedSkill.description
                  ? "设计内容待补全"
                  : selectedSkillIssueCount > 0
                    ? `${selectedSkillIssueCount} 项待处理`
                    : selectedMechanicStatus === "CURRENT"
                      ? "结构化来源已保存 · Runtime 未验证"
                      : selectedMechanicStatus === "NEEDS_REVIEW"
                        ? "结构化内容待审核"
                        : "技能说明已保存 · 机制来源待确认"}
            </span>
          </header>
          {selectedSkillIssues.length > 0 && <section className="combat-skill-inline-issue" aria-label={`${selectedSkillInfo.label}待处理问题`} data-testid="skill-inline-issue-bar">
            {selectedSkillIssues.map((issue, idx) => {
              const actionIndexMatch = issue.field_path.match(/\.actions\[(\d+)\]/);
              const actionIndex = actionIndexMatch ? Number(actionIndexMatch[1]) : null;
              const isReceiptIssue = issue.rule_code === "TYPED_MECHANIC_CONTRACT_INVALID" && (
                issue.message.includes("receipt_ref")
                || issue.message.includes("ALL_AVAILABLE")
                || issue.message.includes("dynamic_resource_scaling_v1")
              );
              const targetAction = actionIndex !== null ? selectedMechanicActions[actionIndex] : null;
              const canSwitchToFixed = Boolean(
                isReceiptIssue
                && actionIndex !== null
                && targetAction
                && targetAction.kind === "resource_spend"
                && (targetAction.spend_policy === "ALL_AVAILABLE" || typeof targetAction.receipt_ref === "string"),
              );
              return <div key={`${issue.field_path}:${idx}`} className="combat-skill-inline-issue-row">
                <p>{issue.message}</p>
                <div className="combat-skill-inline-issue-actions">
                  {canSwitchToFixed && actionIndex !== null && <button
                    className="button-primary"
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      setProfessionalDetailsForcedSlot(selectedSkillSlot);
                      updateStructuredAction(selectedSkillSlot, actionIndex, {
                        spend_policy: "FIXED",
                        receipt_ref: null,
                        minimum_spent_parameter_id: null,
                      });
                      setConfirmedStructuredMechanicSlots((current) => [...new Set([...current, selectedSkillSlot])]);
                      setMessage(`已将 ${selectedSkillInfo.label} 动作 ${actionIndex + 1} 切换为「固定消耗并清除收据」；请点击顶部「保存草稿」生效。`);
                    }}
                  >改为固定消耗并清除收据</button>}
                  <button
                    className="button-secondary"
                    type="button"
                    onClick={() => {
                      setProfessionalDetailsForcedSlot(selectedSkillSlot);
                      window.requestAnimationFrame(() => {
                        const targetEl = (actionIndex !== null
                          ? document.querySelector(`[data-diagnostic-path="skills.${selectedSkillSlot}.typed_mechanic.actions[${actionIndex}].spend_policy"]`)
                            ?? document.querySelector(`[data-diagnostic-path="skills.${selectedSkillSlot}.typed_mechanic.actions[${actionIndex}].kind"]`)
                          : null)
                          ?? document.querySelector(`[data-structured-slot="${selectedSkillSlot}"]`);
                        targetEl?.scrollIntoView({block: "center", behavior: "smooth"});
                      });
                    }}
                  >展开并定位修复</button>
                  {selectedSkill.typed_mechanic && <button
                    className="button-secondary"
                    type="button"
                    disabled={busy || !providerReady || dirty.current}
                    onClick={() => void proposeMechanicRecovery({
                      sourceId: `skills.${selectedSkillSlot}`,
                      fields: ["actions"],
                    })}
                  >{actionIndex !== null ? `AI 修复动作 ${actionIndex + 1}` : "AI 修复此问题"}</button>}
                </div>
              </div>;
            })}
          </section>}
          {selectedSkillIssues.length === 0 && selectedSkillRuntimeGaps.length > 0 && <section className="combat-skill-inline-issue" aria-label={`${selectedSkillInfo.label}触发时机缺口`} data-testid="skill-inline-runtime-gap-bar">
            {selectedSkillRuntimeGaps.map((gap, idx) => {
              const gapPath = String(gap.field_path ?? "");
              const actionIndexMatch = gapPath.match(/\.actions\[(\d+)\]/);
              const actionIndex = actionIndexMatch ? Number(actionIndexMatch[1]) : null;
              const targetAction = actionIndex !== null ? selectedMechanicActions[actionIndex] : null;
              const targetKind = typeof targetAction?.kind === "string" ? targetAction.kind : "";
              const quickBindEvents = gapPath.includes(".main.actions[")
                ? legalQuickBindEventsForAction(selectedSkillSlot, targetKind)
                : [];
              return <div key={`${gapPath}:${idx}`} className="combat-skill-inline-issue-row">
                <p><strong>可选 · 不阻断定稿：</strong>{gap.message}</p>
                <div className="combat-skill-inline-issue-actions">
                  {actionIndex !== null && quickBindEvents.map((eventKey, eventIdx) => (
                    <button
                      key={eventKey}
                      className={eventIdx === 0 ? "button-primary" : "button-secondary"}
                      type="button"
                      disabled={busy}
                      data-testid={`quick-bind-event-${selectedSkillSlot}-${actionIndex}-${eventKey}`}
                      onClick={() => void quickFixRuntimeGap(selectedSkillSlot, actionIndex, eventKey)}
                    >{quickBindEvents.length === 1
                      ? `一键修复并保存（${STRUCTURED_EVENT_LABELS[eventKey] ?? eventKey}）`
                      : `一键设为「${STRUCTURED_EVENT_LABELS[eventKey] ?? eventKey}」并保存`}</button>
                  ))}
                  {selectedSkill.typed_mechanic && <button
                    className={quickBindEvents.length > 0 ? "button-secondary" : "button-primary"}
                    type="button"
                    disabled={busy || !providerReady || dirty.current}
                    onClick={() => void proposeMechanicRecovery({
                      sourceId: `skills.${selectedSkillSlot}`,
                      fields: ["actions"],
                    })}
                  >{actionIndex !== null ? `AI 修复动作 ${actionIndex + 1} 触发时机` : "AI 修复触发时机"}</button>}
                  <button
                    className="button-secondary"
                    type="button"
                    onClick={() => {
                      setProfessionalDetailsForcedSlot(selectedSkillSlot);
                      window.requestAnimationFrame(() => {
                        const targetEl = (actionIndex !== null
                          ? document.querySelector(`[data-diagnostic-path="skills.${selectedSkillSlot}.typed_mechanic.actions[${actionIndex}].machine_event"]`)
                            ?? document.querySelector(`[data-diagnostic-path="skills.${selectedSkillSlot}.typed_mechanic.actions[${actionIndex}].kind"]`)
                          : null)
                          ?? document.querySelector(`[data-structured-slot="${selectedSkillSlot}"]`);
                        targetEl?.scrollIntoView({block: "center", behavior: "smooth"});
                      });
                    }}
                  >展开并定位</button>
                </div>
              </div>;
            })}
          </section>}
          {!minimalWorkspace && selectedMechanicStatus === "MISSING" && <p className="combat-authoring-semantic-review-note" role="note" data-testid="typed-mechanic-source-missing">
            这项技能目前只有历史说明。可先阅读原设计；结构化来源缺失时，系统会保留未知，不会把文字自动标记为已验证。
          </p>}
          {!minimalWorkspace && <section className="combat-readable-skill-overview" aria-label={`${selectedSkillInfo.label}技能说明`}>
            <p><strong>何时触发</strong>：{selectedSkill.trigger || "触发条件待确认"}</p>
            <section className="combat-readable-mechanics" aria-label={`${selectedSkillInfo.label}效果说明`}>
              <h5>效果说明</h5>
              {selectedSkill.actions.length
                ? selectedSkill.actions.filter(Boolean).map((action, index) => <AuthoringActionSummary key={`${selectedSkillSlot}-${index}`} action={action} index={index} />)
                : <p>尚未填写技能效果。</p>}
            </section>
            <section aria-label={`${selectedSkillInfo.label}已保存数值`}>
              <h5>已保存数值</h5>
              {selectedSkillSavedNumbers.length > 0
                ? <ul>{selectedSkillSavedNumbers.map((entry) => <li key={entry.authoring_id}>
                  {entry.label}：{entry.value} {numericUnitLabel(entry.unit)} · 已保存到当前 Draft
                </li>)}</ul>
                : <p>当前没有已保存的技能数值；缺失目标按技能汇总，待有依据的候选或人工确认。</p>}
            </section>
            <section aria-label={`${selectedSkillInfo.label}相关命座`}>
              <h5>明确关联的命座</h5>
              {selectedSkillConstellations.length > 0
                ? <ul>{selectedSkillConstellations.map((item) => <li key={item.id}>{item.id} · {item.name || "未命名"}：{item.effect}</li>)}</ul>
                : <p>当前数据没有明确的技能—命座绑定；没有根据相似文本推断关联。</p>}
            </section>
            <p><strong>机制审核状态</strong>：{selectedMechanicStatus === "CURRENT"
              ? "Typed 来源与已保存说明匹配；Runtime 仍需独立验证。"
              : selectedMechanicStatus === "NEEDS_REVIEW"
                ? "结构化来源待与当前说明核对。"
                : "只有历史文本，没有可依赖的结构化来源。"}</p>
          </section>}
          <details className="combat-readable-skill-edit" open={professionalDetailsInitiallyOpen || minimalWorkspace}>
            <summary>{minimalWorkspace ? "技能文案" : "编辑技能说明与触发文字"}</summary>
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
            {minimalWorkspace && <label>机制与效果（每行一项）<textarea data-diagnostic-path={`skills.${selectedSkillSlot}.actions`} aria-label={`${selectedSkillInfo.label}创作动作`} rows={Math.max(4, selectedSkill.actions.length + 1)} value={selectedSkill.actions.join("\n")} onChange={(event) => updateSkill(selectedSkillSlot, "actions", event.target.value)} /></label>}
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
          </div>
          </details>
          {!(selectedSkillSlot === "r" && record.draft.r_status === "NO_SKILL") && <details className="combat-professional-skill-details" open={professionalDetailsInitiallyOpen || professionalDetailsForcedSlot === selectedSkillSlot}>
            <summary>专业详情 · Typed Mechanic、结构化动作、来源与校验</summary>
            <section
              className="combat-repair-actions combat-structured-mechanic-editor"
              aria-label={`${selectedSkillInfo.label}结构化机制编辑器`}
              data-testid="typed-mechanic-editor"
              data-structured-slot={selectedSkillSlot}
            >
              <header className="combat-repair-actions-heading">
                <div>
                  <strong>{selectedSkillInfo.label} · 结构化规则</strong>
                  <p>选择实际动作、时机和引用。保存后会建立 Typed 来源；这不会编译或验证 Runtime。</p>
                  {run.stage_status.skill_mechanics === "SUCCEEDED"
                    && record.draft.run_id === run.run_id
                    && (selectedSkill.typed_mechanic || stageBPreviewSlots.includes(selectedSkillSlot))
                    && <small role="status">AI 已预填结构化候选。请核对原始技能说明与下方 Typed 字段；预填不代表创作定稿或 Runtime 已验证。</small>}
                </div>
                <div className="combat-mechanic-ai-completion" aria-label={`${selectedSkillInfo.label} AI 结构化补全`}>
                  <button className="button-secondary" type="button" disabled={busy || !providerReady || dirty.current || (run.generation_mode !== "design_first" && run.provider_transport_budget?.remaining === 0)} onClick={() => void proposeMechanicRecovery({
                    sourceId: `skills.${selectedSkillSlot}`,
                    ...(selectedSkill.typed_mechanic ? {fields: ["all"]} : {}),
                  })}>AI 补全结构化字段</button>
                  <select aria-label="选择要重新生成的结构化字段" value={selectedMechanicAiField} disabled={busy || !providerReady || dirty.current || !selectedSkill.typed_mechanic || (run.generation_mode !== "design_first" && run.provider_transport_budget?.remaining === 0)} onChange={(event) => setSelectedMechanicAiField(event.target.value as typeof selectedMechanicAiField)}>
                    <option value="role_in_loop">仅循环职责</option>
                    <option value="description">仅 Typed 技能说明</option>
                    <option value="actions">仅机制动作</option>
                  </select>
                  <button className="button-ghost" type="button" disabled={busy || !providerReady || dirty.current || !selectedSkill.typed_mechanic || (run.generation_mode !== "design_first" && run.provider_transport_budget?.remaining === 0)} onClick={() => void proposeMechanicRecovery({
                    sourceId: `skills.${selectedSkillSlot}`,
                    fields: [selectedMechanicAiField],
                  })}>仅重生成所选字段</button>
                  {!providerReady && <small>模型未配置；手动结构化编辑仍可用。</small>}
                  {dirty.current && <small>存在未保存修改；先保存后再请求补全。</small>}
                  {run.generation_mode !== "design_first" && run.provider_transport_budget?.remaining === 0 && <small>当前 Run 调用额度已用完，请先追加额度或直接手动修改下方字段。</small>}
                  {!selectedSkill.typed_mechanic && <small>当前没有可保留的 Typed 字段；请用上方按钮补全整项结构。</small>}
                </div>
                {stageBPreviewSlots.length > 0 && <label className="combat-structured-mechanic-confirm combat-stage-b-preview-confirm">
                  <input
                    type="checkbox"
                    aria-label="确认全部 AI 预填技能机制"
                    checked={stageBPreviewSlots.every((slot) => confirmedStructuredMechanicSlots.includes(slot))}
                    onChange={(event) => setConfirmedStructuredMechanicSlots((current) => event.target.checked
                      ? [...new Set([...current, ...stageBPreviewSlots])]
                      : current.filter((slot) => !stageBPreviewSlots.includes(slot)))}
                  />我已逐项检查全部 AI 预填技能机制与技能说明一致
                </label>}
                <button className="button-secondary" type="button" disabled={busy || selectedMechanicActions.length >= 4} onClick={() => addStructuredAction(selectedSkillSlot)}>添加机制动作</button>
              </header>
              <div className="combat-repair-grid">
                <label className="skill-field"><span>输入方式</span><select data-diagnostic-path={`skills.${selectedSkillSlot}.typed_mechanic.input_type`} value={typeof selectedMechanicDraft.input_type === "string" ? selectedMechanicDraft.input_type : ""} onChange={(event) => updateStructuredMechanic(selectedSkillSlot, {input_type: event.target.value || null})}>
                  <option value="">请选择</option>{STRUCTURED_INPUT_OPTIONS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                </select></label>
                <label className="skill-field"><span>技能循环职责</span><select data-diagnostic-path={`skills.${selectedSkillSlot}.typed_mechanic.role_in_loop`} value={typeof selectedMechanicDraft.role_in_loop === "string" ? selectedMechanicDraft.role_in_loop : ""} onChange={(event) => updateStructuredMechanic(selectedSkillSlot, {role_in_loop: event.target.value || null})}>
                  <option value="">请选择</option>{STRUCTURED_ROLE_OPTIONS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                </select></label>
                {(selectedSkillSlot === "e" || selectedSkillSlot === "q") && <label className="skill-field"><span>使用消耗方式</span><select data-diagnostic-path={`skills.${selectedSkillSlot}.typed_mechanic.activation_cost_mode`} value={typeof selectedMechanicDraft.activation_cost_mode === "string" ? selectedMechanicDraft.activation_cost_mode : ""} onChange={(event) => updateStructuredActivationCost(selectedSkillSlot, event.target.value)}>
                  <option value="">请选择</option><option value="COOLDOWN">冷却时间</option><option value="CHARGES">使用次数</option><option value="RESOURCE">消耗资源</option><option value="FREE">无额外消耗</option>
                </select></label>}
                <label className="skill-field"><span>Typed 技能说明（不超过 120 字）</span><textarea data-diagnostic-path={`skills.${selectedSkillSlot}.typed_mechanic.description`} maxLength={120} value={typeof selectedMechanicDraft.description === "string" ? selectedMechanicDraft.description : ""} onChange={(event) => updateStructuredMechanic(selectedSkillSlot, {description: event.target.value})} /></label>
                <label className="skill-field"><span>结构化触发条件（不超过 64 字）</span><input data-diagnostic-path={`skills.${selectedSkillSlot}.typed_mechanic.trigger`} maxLength={64} value={typeof selectedMechanicDraft.trigger === "string" ? selectedMechanicDraft.trigger : ""} onChange={(event) => updateStructuredMechanic(selectedSkillSlot, {trigger: event.target.value})} /></label>
              </div>
              <fieldset className="combat-structured-numeric-fields">
                <legend>该技能需要的数值参数</legend>
                {["cooldown_seconds", "charges", "action_time_seconds"].map((field) => {
                  const forced = (selectedSkillSlot === "e" || selectedSkillSlot === "q")
                    && ((field === "cooldown_seconds" && selectedMechanicDraft.activation_cost_mode === "COOLDOWN")
                      || (field === "charges" && selectedMechanicDraft.activation_cost_mode === "CHARGES"));
                  return <label key={field}><input type="checkbox" checked={selectedMechanicNumericFields.includes(field) || forced} disabled={busy || forced} onChange={(event) => updateStructuredMechanic(selectedSkillSlot, {
                    numeric_fields: event.target.checked
                      ? [...new Set([...selectedMechanicNumericFields, field])]
                      : selectedMechanicNumericFields.filter((item) => item !== field),
                  })} />{{cooldown_seconds: "冷却秒数", charges: "使用次数", action_time_seconds: "动作时间秒数"}[field]}</label>;
                })}
                <small>具体数值在数值阶段填写；这里仅确认该技能需要哪些参数。资源增减量和计时状态持续时间也会作为独立数值目标出现。</small>
              </fieldset>
              {selectedMechanicActions.map((action, index) => {
                const path = `skills.${selectedSkillSlot}.typed_mechanic.actions[${index}]`;
                const kind = typeof action.kind === "string" ? action.kind : "";
                const eventOptions = structuredEventsForAction(record, selectedSkillSlot, action);
                const actionResources = sourceResourceOptions.filter((resource) => {
                  const permitted = kind === "resource_gain" ? resource.gained_by_slots : resource.spent_by_slots;
                  return Array.isArray(permitted) && permitted.includes(selectedSkillSlot);
                });
                return <article className="combat-repair-action" key={`${selectedSkillSlot}-typed-action-${index}`} data-diagnostic-slot={selectedSkillSlot} data-diagnostic-path={path}>
                  <h5>机制动作 {index + 1}</h5>
                  <div className="combat-repair-grid">
                    <label className="skill-field"><span>机制类型</span><select data-diagnostic-path={`${path}.kind`} value={kind} onChange={(event) => changeStructuredActionKind(selectedSkillSlot, index, event.target.value)}>
                      <option value="">请选择动作</option>{STRUCTURED_ACTION_OPTIONS.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                    </select></label>
                    <label className="skill-field"><span>触发事件</span><select data-diagnostic-path={`${path}.machine_event`} value={typeof action.machine_event === "string" ? action.machine_event : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {machine_event: event.target.value})}>
                      <option value="">暂不绑定事件 · 保留为 Runtime GAP</option>{eventOptions.map((event) => <option key={event} value={event}>{STRUCTURED_EVENT_LABELS[event] ?? event}</option>)}
                    </select>{eventOptions.length === 0 && kind && <small>此动作在当前技能槽没有可执行事件组合；保存后会保留设计并显示 Runtime GAP。</small>}</label>
                    <label className="skill-field"><span>作用对象</span><select data-diagnostic-path={`${path}.target`} value={typeof action.target === "string" ? action.target : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {target: event.target.value})}>
                      <option value="">请选择作用对象</option>{STRUCTURED_TARGET_OPTIONS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                    </select></label>
                    <label className="skill-field"><span>触发条件（不超过 64 字）</span><input data-diagnostic-path={`${path}.trigger_text`} maxLength={64} value={typeof action.trigger_text === "string" ? action.trigger_text : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {trigger_text: event.target.value})} /></label>
                    <label className="skill-field"><span>效果补充说明（可选）</span><input data-diagnostic-path={`${path}.detail`} maxLength={64} value={typeof action.detail === "string" ? action.detail : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {detail: event.target.value})} /></label>
                    {["damage", "heal", "shield"].includes(kind) && <label className="skill-field"><span>数值单位</span><select data-diagnostic-path={`${path}.unit`} value={typeof action.unit === "string" ? action.unit : "percent_atk"} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {unit: event.target.value})}>
                      <option value="percent_atk">攻击力百分比</option><option value="flat">固定数值</option>
                    </select></label>}
                    {["resource_gain", "resource_spend"].includes(kind) && <label className="skill-field"><span>{kind === "resource_gain" ? "获取的资源" : "消耗的资源"}</span><select data-diagnostic-path={`${path}.reference_id`} value={typeof action.reference_id === "string" ? action.reference_id : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {reference_id: event.target.value})}>
                      <option value="">请选择 Stage A 已授权资源</option>{actionResources.map((resource) => <option key={String(resource.resource_id)} value={String(resource.resource_id)}>{String(resource.name ?? resource.resource_id)}{resource.purpose ? ` · ${String(resource.purpose)}` : ""}</option>)}
                    </select>{actionResources.length === 0 && <small>角色核心构思没有授权此技能槽获取或消耗资源；需要调整 Stage A 设计决定。</small>}</label>}
                    {kind === "resource_spend" && (action.spend_policy === "ALL_AVAILABLE" || typeof action.receipt_ref === "string") && <label className="skill-field">
                      <span>消耗策略（收据：{typeof action.receipt_ref === "string" ? action.receipt_ref : "无"}）</span>
                      <select
                        data-diagnostic-path={`${path}.spend_policy`}
                        value={action.spend_policy === "ALL_AVAILABLE" ? "ALL_AVAILABLE" : "FIXED"}
                        onChange={(event) => {
                          if (event.target.value === "FIXED") {
                            updateStructuredAction(selectedSkillSlot, index, {
                              spend_policy: "FIXED",
                              receipt_ref: null,
                              minimum_spent_parameter_id: null,
                            });
                          } else {
                            updateStructuredAction(selectedSkillSlot, index, {
                              spend_policy: "ALL_AVAILABLE",
                              receipt_ref: typeof action.receipt_ref === "string" && action.receipt_ref.trim()
                                ? action.receipt_ref
                                : `${selectedSkillSlot}_spend_receipt`,
                            });
                          }
                        }}
                      >
                        <option value="ALL_AVAILABLE">消耗全部可用（需要规则程序收据）</option>
                        <option value="FIXED">固定消耗（清除收据，可在数值页设置层数）</option>
                      </select>
                    </label>}
                    {["state_apply", "state_consume", "state_clear"].includes(kind) && <>
                      <label className="skill-field"><span>关联状态</span><select data-diagnostic-path={`${path}.reference_id`} value={typeof action.reference_id === "string" ? action.reference_id : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {reference_id: event.target.value})}>
                        <option value="">请选择已确认状态</option>{structuredStateOptions.map((row, stateIndex) => <option key={String(row.state.state_id)} value={String(row.state.state_id)}>{String(row.state.name || `状态 ${stateIndex + 1}`)}</option>)}
                      </select>{structuredStateOptions.length === 0 && <small>先在下方状态来源编辑器中确认状态名称、用途和生命周期。</small>}</label>
                      <label className="skill-field"><span>状态变化</span><select data-diagnostic-path={`${path}.state_operation`} value={typeof action.state_operation === "string" ? action.state_operation : ""} onChange={(event) => updateStructuredAction(selectedSkillSlot, index, {state_operation: event.target.value})}>
                        <option value="">请选择状态变化</option>{(kind === "state_apply"
                          ? ["create", "create_if_marked_target_exists", "create_after_direct_hit", "create_after_legal_hit"]
                          : kind === "state_consume" ? ["consume_on_direct_hit", "consume_then_refresh"] : ["clear"]
                        ).map((operation) => <option key={operation} value={operation}>{STRUCTURED_OPERATION_LABELS[operation]}</option>)}
                      </select></label>
                    </>}
                  </div>
                  <button className="button-secondary" type="button" disabled={busy} onClick={() => removeStructuredAction(selectedSkillSlot, index)}>删除该动作</button>
                </article>;
              })}
              {structuredMechanicSlots.includes(selectedSkillSlot) && <label className="combat-structured-mechanic-confirm">
                <input type="checkbox" aria-label={`确认${selectedSkillInfo.label}结构化机制来源`} checked={confirmedStructuredMechanicSlots.includes(selectedSkillSlot)} onChange={(event) => setConfirmedStructuredMechanicSlots((current) => event.target.checked
                  ? [...new Set([...current, selectedSkillSlot])]
                  : current.filter((slot) => slot !== selectedSkillSlot))} />
                我已核对原有动作说明，并确认下方结构化动作符合本设计
              </label>}
              {selectedMechanicActions.length === 0 && <p>尚无结构化动作；选择“添加机制动作”后明确填写类型和条件。</p>}
              {Array.isArray(selectedMechanicDraft.modes) && selectedMechanicDraft.modes.length > 0 && <details className="combat-authoring-advanced">
                <summary>已有 {selectedMechanicDraft.modes.length} 个模式（保留现有规则）</summary>
                <p>当前表单不修改模式分支；已保存的模式动作会原样保留在 Typed IR 中。</p>
              </details>}
            </section>
          </details>}
            <div className="combat-authoring-skill-actions">
              {run.generation_mode !== "design_first" && <button className="button-secondary" type="button" disabled={busy} onClick={() => void proposeSkill(selectedSkillSlot)}>{selectedSkillSlot === "r" && (record.draft.r_status === "NO_SKILL" || !selectedSkill.actions.length) ? "AI 创建此技能" : "AI 修改此技能"}</button>}
              {run.generation_mode === "design_first" && !minimalWorkspace && <small>完成结构化机制后，可在上方「单技能修订」中提出修改并审核。</small>}
              <AIReviewFeedback feedback={reviewNavigation.feedback} source={`skill:${selectedSkillSlot}`} />
              {selectedSkillSlot === "r" && <button className="button-ghost" type="button" disabled={busy} onClick={() => {
                dirty.current = true;
                const skills = {...record.draft.skills};
                const enabling = record.draft.r_status === "NO_SKILL";
                if (!enabling) delete skills.r;
                setRecord({...record, draft: {...record.draft, skills, r_status: enabling ? "UNKNOWN" : "NO_SKILL"}});
              }}>{record.draft.r_status === "NO_SKILL" ? "启用 R 技能槽" : "标记为未配置"}</button>}
            </div>
          <RecentAuthoringChangeNotice change={run.recent_authoring_change as RecentAuthoringChange} slot={selectedSkillSlot} />
          {activeProductStep === "skills" && (() => { const stateEditorNode = <section className="combat-repair-section combat-structured-state-editor" aria-label="状态与资源结构化来源" data-testid="structured-state-editor" data-diagnostic-path="typed_states">
            <header><p className="section-label">状态和资源来源</p><h4>确认真实结构</h4><p>逐条选择现有角色资源，或填写状态名称、用途和生命周期。旧文本不会自动转成规则。</p></header>
            {stageBPreviewStateSourceIndexes.length > 0 && <label className="combat-structured-mechanic-confirm combat-stage-b-preview-confirm">
              <input
                type="checkbox"
                aria-label="确认 AI 预填的全部状态来源"
                checked={stageBPreviewStatesConfirmed}
                onChange={(event) => {
                  setStageBPreviewStatesConfirmed(event.target.checked);
                  if (event.target.checked) setStructuredStatesEdited(true);
                  dirty.current = true;
                }}
              />我已检查 AI 预填的全部 Typed State 与对应历史来源一致
            </label>}
            {structuredStateRows.map((row, rowIndex) => {
              const originalSourceText = row.sourceIndex === null ? null : record.draft.states[row.sourceIndex];
              const sourceLabel = row.sourceIndex === null
                ? `新状态 ${rowIndex + 1}`
                : originalSourceText
                  ? `历史机制原文「${historicalSourceExcerpt(originalSourceText)}」`
                  : `历史机制来源 ${row.sourceIndex + 1} · 原文不可读`;
              const stateId = typeof row.state.state_id === "string" ? row.state.state_id : "";
              const lifecycle = typeof row.state.lifecycle === "string" ? row.state.lifecycle : "";
              const savedDuration = record.draft.numeric?.values.find((item) => item.authoring_id === "state_" + stateId + "_duration_seconds");
              return <article className="combat-repair-action combat-structured-state-row" key={(row.sourceIndex ?? "new") + ":" + rowIndex} data-state-source-index={row.sourceIndex === null ? undefined : row.sourceIndex} data-diagnostic-path={row.sourceIndex === null ? "typed_states.new." + rowIndex : "states." + row.sourceIndex}>
                <h5>{sourceLabel}</h5>
                {row.sourceIndex !== null && <details><summary>查看原始历史说明</summary><p>{record.draft.states[row.sourceIndex] ?? "原说明已经不存在。"}</p></details>}
                <label className="skill-field"><span>这条来源是什么</span><select data-diagnostic-path={row.sourceIndex === null ? "typed_states.new." + rowIndex + ".kind" : "states." + row.sourceIndex + ".kind"} value={row.kind} onChange={(event) => {
                  const kind = event.target.value as StructuredStateRow["kind"];
                  const stateIdForRow = typeof row.state.state_id === "string" && row.state.state_id ? row.state.state_id : nextStructuredStateId(record.draft, structuredStateRows);
                  updateStructuredStateRow(rowIndex, {kind, resourceId: kind === "RESOURCE" ? row.resourceId : "", state: kind === "STATE" ? {...row.state, state_id: stateIdForRow} : row.state});
                }}>
                  <option value="UNRESOLVED">请选择</option><option value="RESOURCE">角色核心构思中的资源</option><option value="STATE">战斗状态</option>
                </select></label>
                {row.kind === "RESOURCE" && <>
                  <label className="skill-field"><span>对应的既有资源</span><select data-diagnostic-path={row.sourceIndex === null ? "typed_states.new." + rowIndex + ".resource_id" : "states." + row.sourceIndex + ".resource_id"} value={row.resourceId} onChange={(event) => updateStructuredStateRow(rowIndex, {resourceId: event.target.value})}>
                    <option value="">请选择已定义资源</option>{sourceResourceOptions.map((resource) => <option key={String(resource.resource_id)} value={String(resource.resource_id)}>{String(resource.name ?? resource.resource_id)}{resource.purpose ? " · " + String(resource.purpose) : ""}</option>)}
                  </select>{sourceResourceOptions.length === 0 && <small>当前核心构思没有可绑定资源；不能从说明文字创建资源。</small>}</label>
                  <p role="note">资源通过技能动作获取或消耗。当前 Typed IR/Runtime 没有资源按时间过期或清空动作；文本中的 timed 不改变资源规则。</p>
                </>}
                {row.kind === "STATE" && <div className="combat-repair-grid">
                  <label className="skill-field"><span>状态名称</span><input data-diagnostic-path={"typed_states." + rowIndex + ".name"} maxLength={24} value={typeof row.state.name === "string" ? row.state.name : ""} onChange={(event) => updateStructuredStateRow(rowIndex, {state: {name: event.target.value}})} /></label>
                  <label className="skill-field"><span>状态作用</span><input data-diagnostic-path={"typed_states." + rowIndex + ".purpose"} maxLength={80} value={typeof row.state.purpose === "string" ? row.state.purpose : ""} onChange={(event) => updateStructuredStateRow(rowIndex, {state: {purpose: event.target.value}})} /></label>
                  <label className="skill-field"><span>状态生命周期</span><select data-diagnostic-path={"typed_states." + rowIndex + ".lifecycle"} value={lifecycle} onChange={(event) => updateStructuredStateRow(rowIndex, {state: {lifecycle: event.target.value, ...(event.target.value === "event_bound" ? {} : {expires_on: ""})}})}>
                    <option value="">请选择生命周期</option><option value="persistent">持续到被清除</option><option value="timed">持续指定秒数</option><option value="event_bound">由战斗事件结束</option>
                  </select></label>
                  {lifecycle === "event_bound" && <label className="skill-field"><span>结束事件</span><select data-diagnostic-path={"typed_states." + rowIndex + ".expires_on"} value={typeof row.state.expires_on === "string" ? row.state.expires_on : ""} onChange={(event) => updateStructuredStateRow(rowIndex, {state: {expires_on: event.target.value}})}>
                    <option value="">请选择结束事件</option>{Object.entries(STATE_EXPIRY_EVENT_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                  </select></label>}
                  {lifecycle === "timed" && <label className="skill-field"><span>持续时间（秒）</span><input data-diagnostic-path={"numeric.values.state_" + stateId + "_duration_seconds"} type="number" min="0.1" step="any" value={savedDuration?.value ?? ""} onChange={(event) => updateStateDuration(stateId, (typeof row.state.name === "string" && row.state.name ? row.state.name : "状态") + "持续时间", event.target.value)} /></label>}
                  <details><summary>高级信息</summary><code>{stateId || "状态标识将在保存时校验"}</code></details>
                </div>}
                {row.sourceIndex === null && <button className="button-secondary" type="button" disabled={busy} onClick={() => {setStructuredStateRows((current) => current.filter((_, index) => index !== rowIndex)); setStructuredStatesEdited(true); dirty.current = true;}}>删除未保存的新状态</button>}
              </article>;
            })}
            {structuredStateRows.length === 0 && <p>当前没有历史状态条目；可添加由你明确设计的新状态。</p>}
            <button className="button-secondary" type="button" disabled={busy || structuredStateRows.length >= 6} onClick={addStructuredStateRow}>添加结构化状态</button>
            {record.draft.mechanism_gap && <p role="status">历史机制缺口仍保留；填写状态不会自动创建 Generic Mechanic Program，也不会标记 Runtime 已验证。</p>}
            <details className="combat-authoring-advanced"><summary>补充设计说明（可选）</summary><label>机制补充说明<textarea aria-label="可选机制补充说明" value={record.draft.mechanism_notes.join("\n")} onChange={(event) => {dirty.current = true; setRecord({...record, draft: {...record.draft, mechanism_notes: event.target.value.split("\n")}});}} /></label></details>
            <button className="button-primary" type="button" disabled={busy || !dirty.current} onClick={() => void save()}>{busy ? "正在保存…" : "保存结构化规则并重新检查"}</button>
          </section>; return minimalWorkspace ? (
            <details className="combat-minimal-subdrawer combat-minimal-state-drawer">
              <summary><strong>状态与资源结构（{structuredStateRows.length} 项）</strong><small>状态定义与资源绑定</small></summary>
              {stateEditorNode}
            </details>
          ) : stateEditorNode; })()}
        </section>
      </section>}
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
            {visibleConstellations.length === 0 && <button className="button-secondary" type="button" disabled={busy} onClick={() => {
              dirty.current = true;
              setRecord((current) => current ? {...current, draft: initializeConstellationTemplates(current.draft)} : current);
            }}>手动初始化 C1–C6 模板</button>}
            <button className={minimalWorkspace && visibleConstellations.length === 0 ? "button-primary" : visibleConstellations.filter((item) => item.name.trim() && item.effect.trim()).length === 6 ? "button-ghost" : "button-secondary"} type="button" disabled={busy || dirty.current || !providerReady || generationBlocked || (run.generation_mode !== "design_first" && mechanicRecoverySourceCount > 0)} onClick={() => void proposeNumeric(null, null, false, "constellations", visibleConstellations.length > 0)}>
              {redesigningConstellations ? "正在生成新方案…" : visibleConstellations.length > 0 ? "AI 重新设计六命座" : "AI 生成六命座"}
            </button>
            <button className="button-secondary" type="button" disabled={busy} onClick={() => setRequestedProductStep("numbers")}>设计数值</button>
          </div>
          <span>{visibleConstellations.filter((item) => item.name.trim() && item.effect.trim()).length}/6 已写入草稿</span>
        </header>
        {mechanicRecoverySourceCount > 0 && run.generation_mode !== "design_first" && (
          <p role="status">还有 {mechanicRecoverySourceCount} 项机制来源待确认。先到技能编辑完成结构化机制审核并保存，再 AI 生成六命座。</p>
        )}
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
          reusableTargetIds={[
            ...(numericProposal?.repair_target_id && numericProposal.expected_revision === record.revision
              && !["REJECTED", "APPLIED", "RESOLVED"].includes(numericProposal.status ?? "")
              ? [numericProposal.repair_target_id] : []),
            ...(run.authoring_numeric_proposal?.repair_target_id
              && run.authoring_numeric_proposal.expected_revision === record.revision
              && !["REJECTED", "APPLIED", "RESOLVED"].includes(run.authoring_numeric_proposal.status)
              ? [run.authoring_numeric_proposal.repair_target_id] : []),
          ]}
          missingTargets={missingRequiredNumericTargets}
          onRepairMissingTarget={(targetId) => void proposeNumeric(null, null, false, "numbers", false, instruction, null, "numeric:" + targetId, {targetId, sourceAttemptId: null, sourceAuthoringId: null})}
          onQuickAddMissingTarget={(target) => {
            setManualNumericCatalogTargetId(target.key);
            if (target.skill_slot) setManualNumericTarget(target.skill_slot);
            setManualNumericLabel(target.purpose);
            setManualNumericUnit(target.unit === "resource_units" || target.unit === "stacks" ? "stacks" : target.unit);
            if (!manualNumericDetailsRef.current) return;
            manualNumericDetailsRef.current.open = true;
            manualNumericDetailsRef.current.scrollIntoView({behavior: "smooth", block: "center"});
          }}
          onInspectIssue={inspectNumericIssue}
          onInspectDesignTask={inspectNumericDesignTask}
          onViewValues={() => {
            const list = document.querySelector<HTMLElement>(".combat-numeric-proposal-list");
            if (!list) return;
            list.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
            list.querySelector<HTMLInputElement>('input:not([type="checkbox"])')?.focus({preventScroll: true});
          }}
          onAccept={() => void acceptNumericProposalValues()}
          onSaveDraft={() => void saveNumericProposalDraft("numbers")}
          onSaveAndContinue={() => void saveNumericProposalDraft("review")}
          onRevalidate={() => void revalidateNumericProposal()}
          onReject={() => void rejectNumericProposal()}
        />
        <div className="combat-numeric-primary-actions" data-testid="numeric-generation-actions">
          {!numericProposalBelongsToNumbers && missingRequiredNumericTargets.length > 0 && (
            <button
              className="button-primary"
              type="button"
              disabled={busy || !providerReady || dirty.current || generationBlocked}
              onClick={() => {
                if (missingRequiredNumericTargets.length > 1) {
                  const batchIds = missingRequiredNumericTargets.slice(0, 12).map((item) => item.key);
                  void proposeNumeric(null, null, false, "numbers", false, instruction, null, "numeric:batch", {targetIds: batchIds, sourceAttemptId: null, sourceAuthoringId: null});
                } else {
                  void proposeNumeric(null, null, false, "numbers", false, instruction, null, `numeric:${missingRequiredNumericTargets[0].key}`, {targetId: missingRequiredNumericTargets[0].key, sourceAttemptId: null, sourceAuthoringId: null});
                }
              }}
            >
              {busy ? "正在补齐缺失数值…" : missingRequiredNumericTargets.length > 1
                ? `AI 一键补齐全部缺失项（共 ${Math.min(missingRequiredNumericTargets.length, 12)} 项）`
                : `AI 补齐缺失项（${(() => {
                  const target = record.numeric_target_catalog?.targets.find((item) => item.key === missingRequiredNumericTargets[0].key);
                  return target ? numericTargetReadableLabel(target, record.draft) : readableCandidateSlotText(missingRequiredNumericTargets[0].purpose);
                })()}）`}
            </button>
          )}
          {!hasSavedNumericValues && (
            <button
              className="button-primary combat-numeric-generate-primary"
              type="button"
              disabled={numericBlockers.length > 0 || generationBlocked}
              onClick={() => onStartNumericGeneration(false)}
            >
              {busy ? "正在生成数值方案…" : "AI 生成完整数值方案"}
            </button>
          )}
          {hasSavedNumericValues && missingRequiredNumericTargets.length === 0 && !numericProposalBelongsToNumbers && record.validation.status === "PASSED" && !record.creative_finalized && (
            <button
              className="button-primary"
              type="button"
              disabled={busy || dirty.current}
              onClick={() => {
                persistProductStep("review");
                setRequestedProductStep("review");
              }}
            >前往方案审核定稿</button>
          )}
          <button
            className="button-secondary"
            type="button"
            onClick={() => {
              if (!manualNumericDetailsRef.current) return;
              manualNumericDetailsRef.current.open = true;
              manualNumericDetailsRef.current.scrollIntoView({behavior: "smooth", block: "center"});
            }}
          >手动添加参数</button>
          {hasSavedNumericValues && (
            <details className="combat-numeric-more-actions">
              <summary>更多操作</summary>
              <button
                className="button-ghost combat-numeric-generate-primary"
                type="button"
                disabled={numericBlockers.length > 0 || generationBlocked}
                onClick={() => onStartNumericGeneration(true)}
              >
                {busy ? "正在生成数值方案…" : "AI 重新设计全部数值"}
              </button>
            </details>
          )}
        </div>
        {busy && <p className="combat-stage-guidance" role="status">正在请求模型生成数值方案（最多等待 120 秒、仅 1 次调用），请勿重复点击…</p>}
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="guided-numbers" />
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="numeric:numbers" />
        <AIReviewFeedback feedback={reviewNavigation.feedback} source="numeric:batch" />
        {missingRequiredNumericTargets[0] && (
          <AIReviewFeedback feedback={reviewNavigation.feedback} source={`numeric:${missingRequiredNumericTargets[0].key}`} />
        )}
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
         DiffComponent={ConstellationDiff} ActionSummaryComponent={AuthoringActionSummary}/>}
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
            {selectedNumericEntry && (() => {
              const selectedNumericRaw = (record.draft.numeric?.values ?? []).find(
                (item) => item.authoring_id === selectedNumericEntry.authoring_id,
              );
              const selectedNumericTarget = record.numeric_target_catalog?.targets.find(
                (item) => item.key === (selectedNumericRaw?.target_id ?? ""),
              );
              const selectedNumericIsFixed = selectedNumericTarget?.growth_policy === "FIXED";
              const displayedLevelValues = selectedNumericIsFixed
                ? Array.from({length: AUTHORING_SKILL_LEVEL_COUNT}, () => selectedNumericEntry.value)
                : selectedNumericEntry.level_values.length === AUTHORING_SKILL_LEVEL_COUNT
                  ? selectedNumericEntry.level_values
                  : expandNumericLevelsPreview(
                    selectedNumericEntry.value,
                    selectedNumericEntry.level_12,
                    selectedNumericEntry.level_15,
                  );
              const selectedLevelDisplay = displayedLevelValues.length === AUTHORING_SKILL_LEVEL_COUNT
                ? formatNumericPoint(displayedLevelValues[selectedNumericLevel - 1], selectedNumericEntry.unit)
                : selectedNumericLevel === 1
                  ? formatNumericPoint(selectedNumericEntry.value, selectedNumericEntry.unit)
                  : selectedNumericLevel === 12 && selectedNumericEntry.level_12 !== null
                    ? formatNumericPoint(selectedNumericEntry.level_12, selectedNumericEntry.unit)
                    : selectedNumericLevel === 15 && selectedNumericEntry.level_15 !== null
                      ? formatNumericPoint(selectedNumericEntry.level_15, selectedNumericEntry.unit)
                      : "请填写基础数值及 12 / 15 级锚点以自动展开";
              return <article className="combat-numeric-card combat-numeric-focus" data-diagnostic-number={selectedNumericEntry.authoring_id} data-ai-changed={numericProposal?.numeric.values.some((item) => item.authoring_id === selectedNumericEntry.authoring_id && item.value !== selectedNumericEntry.value) ? "true" : "false"}>
                <header><div><p className="section-label">{selectedNumericGroup.label}</p><h5>{selectedNumericEntry.label}</h5><p>当前值：{formatNumericPoint(selectedNumericEntry.value, selectedNumericEntry.unit)}{selectedNumericIsFixed ? " · 固定值（1–15 级同值）" : ""}</p><NumericUnitDetail unit={selectedNumericEntry.unit} /></div></header>
                <label>查看等级<select aria-label={`${selectedNumericEntry.label}成长等级`} value={selectedNumericLevel} onChange={(event) => setSelectedNumericLevel(Number(event.target.value))}>{Array.from({length: 15}, (_, index) => <option key={index + 1} value={index + 1}>等级 {index + 1}</option>)}</select></label>
                <p className="combat-numeric-level-readout" data-testid="selected-numeric-value">等级 {selectedNumericLevel}：{selectedLevelDisplay}{selectedNumericIsFixed ? "（固定值 · 不随等级变化）" : ""}</p>
                <label>基础数值<input aria-label={`数值 ${selectedNumericEntry.label}`} data-diagnostic-path={`numeric.values.${selectedNumericEntry.authoring_id}.value`} value={selectedNumericEntry.value} onChange={(event) => {
                  dirty.current = true;
                  const nextValue = event.target.value;
                  const numeric = record.draft.numeric ?? currentNumeric;
                  setRecord({...record, draft: {...record.draft, numeric: {...numeric, values: numeric.values.map((item) => {
                    if (item.authoring_id !== selectedNumericEntry.authoring_id) return item;
                    const nextLevels = selectedNumericIsFixed
                      ? []
                      : expandNumericLevelsPreview(nextValue, item.level_12, item.level_15);
                    return {...item, value: nextValue, level_values: nextLevels};
                  })}}});
                }} /></label>
                {selectedNumericIsFixed ? (
                  <p className="combat-stage-guidance" data-testid="selected-numeric-fixed-note">
                    此参数属于固定机制数值（冷却 / 持续时间 / 资源层数），1–15 级统一使用上方基础数值，无需单独填写 12 / 15 级锚点。
                  </p>
                ) : (
                  (["level_12", "level_15"] as const).map((field) => <label key={field}>{field === "level_12" ? "12 级锚点" : "15 级锚点"}<input aria-label={`${selectedNumericEntry.label} ${field === "level_12" ? "12级" : "15级"}`} data-diagnostic-path={`numeric.values.${selectedNumericEntry.authoring_id}.${field}`} value={selectedNumericEntry[field] ?? ""} onChange={(event) => {
                    dirty.current = true;
                    const nextAnchor = event.target.value || null;
                    const numeric = record.draft.numeric ?? currentNumeric;
                    setRecord({...record, draft: {...record.draft, numeric: {...numeric, values: numeric.values.map((item) => {
                      if (item.authoring_id !== selectedNumericEntry.authoring_id) return item;
                      const next = {...item, [field]: nextAnchor};
                      const nextLevels = expandNumericLevelsPreview(next.value, next.level_12, next.level_15);
                      return {...next, level_values: nextLevels};
                    })}}});
                  }} /></label>)
                )}
                {displayedLevelValues.length === AUTHORING_SKILL_LEVEL_COUNT && (
                  <table className="combat-numeric-level-table" data-testid="selected-numeric-level-table" aria-label={`${selectedNumericEntry.label}等级 1–15 数值表`}>
                    <thead><tr><th>等级</th><th>数值</th><th>等级</th><th>数值</th><th>等级</th><th>数值</th></tr></thead>
                    <tbody>{Array.from({length: 5}, (_, row) => <tr key={row}>
                      {[0, 1, 2].map((column) => {
                        const levelIndex = row + column * 5;
                        return [
                          <th key={`level-${levelIndex}`} scope="row">Lv.{levelIndex + 1}</th>,
                          <td key={`value-${levelIndex}`}>{formatNumericPoint(displayedLevelValues[levelIndex], selectedNumericEntry.unit)}</td>,
                        ];
                      })}
                    </tr>)}</tbody>
                  </table>
                )}
                <RecentNumericChangeNotice change={run.recent_authoring_change as RecentAuthoringChange} authoringId={selectedNumericEntry.authoring_id} />
                <button className="button-ghost combat-inline-ai" type="button" disabled={busy || dirty.current} onClick={() => void proposeNumeric(selectedNumericEntry.authoring_id, null)}>AI 修改此参数</button>
                <AIReviewFeedback feedback={reviewNavigation.feedback} source={`numeric:${selectedNumericEntry.authoring_id}`} />
              </article>;
            })()}
          </>}
        </>}
        {record.draft.stage_c_proposal && !record.draft.numeric && <details className="combat-authoring-advanced" open>
          <summary>已保存的旧版数值内容</summary>
          <div className="combat-stage-c-fields">
            {Object.entries(asRecord(record.draft.stage_c_proposal.values) ?? {}).map(([key, value], index) => <label key={key}>{numericLabel(key, index)}<input aria-label={`已保存数值 ${numericLabel(key, index)}`} data-diagnostic-path={`numeric.values.${key}`} value={String(value)} onChange={(event) => {
              dirty.current = true;
              const stageC = record.draft.stage_c_proposal!;
              setRecord({...record, draft: {...record.draft, stage_c_proposal: {...stageC, values: {...asRecord(stageC.values), [key]: event.target.value}}}});
            }} /></label>)}
          </div>
        </details>}
        <details className="combat-authoring-advanced" ref={manualNumericDetailsRef}>
          <summary>手动添加固定数值参数</summary>
          <div className="combat-manual-numeric-form">
            {missingRequiredNumericTargets.length > 0 && (
              <label>绑定缺失目标<select aria-label="绑定缺失目录目标" value={manualNumericCatalogTargetId} onChange={(event) => {
                const nextKey = event.target.value;
                setManualNumericCatalogTargetId(nextKey);
                const target = missingRequiredNumericTargets.find((item) => item.key === nextKey);
                if (target) {
                  if (target.skill_slot) setManualNumericTarget(target.skill_slot);
                  setManualNumericLabel(target.purpose);
                  setManualNumericUnit(target.unit === "resource_units" || target.unit === "stacks" ? "stacks" : target.unit);
                }
              }}>
                <option value="">不绑定（自由添加）</option>
                {missingRequiredNumericTargets.map((item) => <option key={item.key} value={item.key}>{item.purpose}（{item.unit}）</option>)}
              </select></label>
            )}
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
        onSelectSkill={(slot) => { setProfessionalDetailsForcedSlot(slot); setSelectedSkillSlot(slot); persistProductStep("skills"); setRequestedProductStep("skills"); }}
        onQuickFixGap={(slot, actionIndex, eventKey) => void quickFixRuntimeGap(slot, actionIndex, eventKey)}
        onRebindNumericFingerprint={(targetId, authoringId) => void rebindNumericTargetFingerprint(targetId, authoringId)}
        deterministicFixCount={countDeterministicReviewFixes(record)}
        onQuickFixAllDeterministic={() => void quickFixAllDeterministicIssues()}
        onSelectConstellation={(id) => { setActiveConstellationId(id); setRequestedProductStep("constellations"); }}
        onFinalize={(accept) => void finalizeDesign(accept)}
        onDismissBlockerProposal={(attemptId) => {
          void (async () => {
            setBusy(true);
            try {
              onRunRefresh(await apiClient.rejectCombatAuthoringProposal(run.run_id, attemptId));
              const refreshedResponse = await fetch(`/api/combat-designer/authoring-drafts/${encodeURIComponent(record.draft_id)}`);
              if (refreshedResponse.ok) {
                const refreshed = await refreshedResponse.json() as AuthoringDraftRecord;
                baseDraft.current = structuredClone(refreshed.draft);
                dirty.current = false;
                setRecord(refreshed);
              }
              if (numericProposal?.attempt_id === attemptId) {
                setNumericProposal(null);
                numericEditsPending.current = false;
                setNumericProposalSelections({});
              }
              setFinalizeError("");
              setMessage("已丢弃待审提案；当前草稿内容保持不变。");
            } catch {
              setMessage("提案丢弃失败；请检查连接后重试。当前草稿没有改变。");
            } finally {
              setBusy(false);
            }
          })();
        }}
        finalizeError={finalizeError}
        onOpenGeneration={onOpenGeneration}
        onFinalizeAndPublish={() => void finalizeAndPublishCreativeDesignToCanon()}
        onPublishCreativeDesign={() => void publishCreativeDesignToCanon()}
        onCompileRuntime={() => void compileRuntimeCandidate()}
        onOpenRuntimeDraft={onOpenRuntimeDraft}
        onContinueEditing={() => { void continueEditing(); }}
        reviewRepair={run.generation_mode === "design_first" && acceptedDraftRunMatches(run, record) ? <AuthoringReviewRepair
          runId={run.run_id}
          record={record}
          busy={busy}
          dirty={dirty.current}
          providerReady={providerReady && !generationBlocked}
          providerLabel={skillRevisionProviderLabel ?? `${run.provider} / ${run.model}`}
          numericLabels={record.validation.issues.flatMap((issue) => {
            const targets = missingNumericCatalogTargetsForIssue(record, issue);
            return targets.length === 1 ? [numericTargetReadableLabel(targets[0], record.draft)] : [];
          })}
          onBusy={setBusy}
          onSaved={(saved) => {
            baseDraft.current = structuredClone(saved.draft);
            dirty.current = false;
            setRecord(saved);
            setMessage("汇总修复已保存，草稿校验已刷新。");
            persistProductStep("review");
            setRequestedProductStep("review");
            void apiClient.getCombatSkillKitGenerationRun(run.run_id).then(onRunRefresh).catch((failure) => {
              setMessage("修复已保存，但关联 Run 刷新失败：" + String(failure));
            });
          }}
        /> : undefined}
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
      {activeProductStep !== "review" && <div className="combat-authoring-footer"><span>{dirty.current ? "有未保存修改" : `修订 ${record.revision} · 已保存`}</span><button className="button-primary" type="button" disabled={busy || !dirty.current} onClick={() => void save()}>{busy ? "正在保存…" : "保存创作草稿"}</button></div>}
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
    {skillProposalErrors.length > 0 && <details><summary>查看技能提案错误字段</summary><ul>{skillProposalErrors.map((error, index) => <li key={index}>{error.field_path} · {error.rule_code}：{presentCombatDiagnosticMessage(error.message, error.rule_code)}</li>)}</ul></details>}
  </section>;
}

function FormalCombatDesignView({kit}: {kit: CombatSkillKitV2}) {
  const design = kit.authoring_design;
  if (!design) return <p role="alert">没有可供查阅的历史战斗设计记录。</p>;
  const snapshot = design.authoring_snapshot;
  const savedSkills = asRecord(snapshot.skills) ?? {};
  const numeric = asRecord(snapshot.numeric);
  const values = Array.isArray(numeric?.values) ? numeric.values : [];
  const constellations = [...kit.constellations].sort((left, right) =>
    String(left.id).localeCompare(String(right.id), "en", {numeric: true}),
  );
  return <section className="combat-canon-formal-design" aria-label="历史战斗设计内容" data-testid="formal-combat-design">
    <header>
      <div><p className="section-label">历史战斗设计</p><h5>{kit.display_name} · 只读参考</h5></div>
      <details>
        <summary>高级信息</summary>
        <dl>
          <dt>角色 ID</dt><dd>{kit.character_id}</dd>
          <dt>设计版本</dt><dd>{design.content_version}</dd>
          <dt>来源创作修订</dt><dd>{design.source_authoring_revision}</dd>
        </dl>
      </details>
    </header>
    <p>来源：Studio 内创作定稿 · {new Date(design.finalized_at).toLocaleString()}</p>
    <p>{design.runtime_validation_status === "GAPS_UNVERIFIED" || design.mechanism_gap
      ? "机制 GAP 保持未验证；本次定稿没有把 GAP 标成 Runtime PASS。"
      : "Runtime 机制验证尚未运行。"}</p>
    <section aria-label="历史技能组">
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
          {actions.length > 0 && <ul>{actions.map((action, index) => <li key={`${id}-${index}`}><AuthoringActionSummary action={action} index={index} /></li>)}</ul>}
          {design.skill_ids[id] && <details>
            <summary>高级信息</summary>
            <small>技能 ID：{design.skill_ids[id]}</small>
          </details>}
        </article>;
      })}</div>
    </section>
    <section aria-label="历史六命座">
      <h6>C1–C6</h6>
      <div className="combat-canon-formal-constellations">{constellations.map((item) => <article key={String(item.id)}>
        <strong>{String(item.id)} · {String(item.name ?? "")}</strong>
        <p>{String(item.effect ?? "")}</p>
      </article>)}</div>
    </section>
    <section aria-label="历史数值与成长">
      <h6>数值与等级成长</h6>
      {values.length === 0 && <p>当前设计没有保存数值参数。</p>}
      {values.map((value, index) => {
        const item = asRecord(value);
        if (!item) return null;
        const label = String(item.label ?? `数值参数 ${index + 1}`);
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
  onSelectSkill,
  onQuickFixGap,
  onRebindNumericFingerprint,
  deterministicFixCount = 0,
  onQuickFixAllDeterministic,
  onSelectConstellation,
  onFinalize,
  onDismissBlockerProposal,
  finalizeError,
  onOpenGeneration,
  onFinalizeAndPublish,
  onPublishCreativeDesign,
  onCompileRuntime,
  onOpenRuntimeDraft,
  onContinueEditing,
  reviewRepair,
}: {
  reviewRepair?: React.ReactNode;
  record: AuthoringDraftRecord;
  pendingNumericDraft: AuthoringNumericProposal | null;
  brief: string;
  recentChange: RecentAuthoringChange | null | undefined;
  busy: boolean;
  unsavedChanges: boolean;
  formalDesignOpen: boolean;
  onToggleFormalDesign: () => void;
  onNavigate: (step: AuthoringProductStep) => void;
  onSelectSkill?: (slot: CombatSkillSlotV2) => void;
  onQuickFixGap?: (slot: CombatSkillSlotV2, actionIndex: number, eventKey: string) => void;
  onRebindNumericFingerprint?: (targetId: string, authoringId: string) => void;
  deterministicFixCount?: number;
  onQuickFixAllDeterministic?: () => void;
  onSelectConstellation: (id: string) => void;
  onFinalize: (acceptRuntimeGaps: boolean) => void;
  onDismissBlockerProposal?: (attemptId: string) => void;
  finalizeError?: string;
  onOpenGeneration?: () => void;
  onFinalizeAndPublish?: () => void;
  onPublishCreativeDesign?: () => void;
  onCompileRuntime: () => void;
  onOpenRuntimeDraft?: (draftId: string) => void;
  onContinueEditing: () => void;
}) {
  const [acceptedRuntimeGapKey, setAcceptedRuntimeGapKey] = useState<string | null>(null);
  const runtimeGapKey = `${record.revision}:${record.runtime_gap_digest ?? ""}`;
  const acceptRuntimeGaps = acceptedRuntimeGapKey === runtimeGapKey;
  const setAcceptRuntimeGaps = (accepted: boolean) => setAcceptedRuntimeGapKey(accepted ? runtimeGapKey : null);
  const finalizationBlockers = record.finalization_blockers ?? [];
  const complete = record.validation.status === "PASSED"
    && !authoringNeedsConstellations(record)
    && !authoringNeedsNumericValues(record)
    && finalizationBlockers.length === 0;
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
    {!finalized && complete && onFinalizeAndPublish && (
      <section className="combat-canon-finalized-banner" aria-label="一键定稿并写入正式角色库" data-testid="review-quick-publish-bar">
        <p role="status"><strong>校验已全部通过 · 可直接定稿并写入正式角色库（Canon）</strong></p>
        <p>Runtime 缺口会自动记录为后续工程化待办；正式角色库将保存完整的定位、技能、六命座与 1–15 级数值。</p>
        {finalizeError && <p role="alert" className="combat-finalize-error">{finalizeError}</p>}
        <div className="combat-canon-finalized-actions" style={{marginTop: "10px"}}>
          <button
            className="button-primary"
            type="button"
            disabled={busy || unsavedChanges}
            data-testid="quick-finalize-and-publish"
            onClick={onFinalizeAndPublish}
          >
            {busy ? "正在定稿并写入正式角色库…" : "一键定稿并写入正式角色库（Canon）"}
          </button>
          <button
            className="button-secondary"
            type="button"
            disabled={busy || unsavedChanges}
            onClick={() => onFinalize(true)}
          >
            仅确认创作定稿
          </button>
          <button className="button-ghost" type="button" disabled={busy} onClick={onContinueEditing}>
            继续修改设计
          </button>
        </div>
      </section>
    )}
    {finalized && <section className="combat-canon-finalized-banner" aria-label="创作定稿与 Runtime 状态">
      <p role="status"><strong>修订 {record.revision} · {canonPublicationLabel(record.canon_publication_status)}</strong></p>
      <p>{runtimeStatusLabel(record.runtime_status)}</p>
      {finalizeError && <p role="alert" className="combat-finalize-error">{finalizeError}</p>}
      <div className="combat-canon-finalized-actions" style={{marginTop: "10px", marginBottom: "10px"}}>
        {onPublishCreativeDesign && record.canon_publication_status !== "RUNTIME_KIT_WRITTEN" && (
          <button
            className={record.canon_publication_status === "CREATIVE_DESIGN_WRITTEN" ? "button-secondary" : "button-primary"}
            type="button"
            disabled={busy || unsavedChanges}
            data-testid="publish-creative-design-to-canon"
            onClick={onPublishCreativeDesign}
          >
            {busy ? "正在写入正式角色库…" : record.canon_publication_status === "CREATIVE_DESIGN_WRITTEN" ? "重新同步到正式角色库（Canon）" : "写入正式角色库（Canon）"}
          </button>
        )}
        {record.runtime_candidate ? (
          <>
            <button className="button-secondary" type="button" disabled={!onOpenRuntimeDraft || busy || unsavedChanges} onClick={() => onOpenRuntimeDraft?.(record.runtime_candidate!.draft_id)}>
              打开 Runtime 候选
            </button>
            <button className="button-ghost" type="button" disabled={busy || unsavedChanges} onClick={onCompileRuntime}>
              重新编译 Runtime
            </button>
          </>
        ) : (
          <button className="button-secondary" type="button" disabled={busy || unsavedChanges} onClick={onCompileRuntime}>
            编译为 Runtime 候选
          </button>
        )}
        <button className="button-secondary" type="button" disabled={busy || unsavedChanges} onClick={onContinueEditing}>
          继续修改设计
        </button>
      </div>
      <details>
        <summary>定稿技术详情</summary>
        <dl>
          <dt>设计版本</dt><dd>{record.draft.finalization?.content_version ?? "—"}</dd>
          <dt>设计 ID</dt><dd>{record.draft.finalization?.design_id ?? "—"}</dd>
          <dt>草稿修订</dt><dd>{record.revision}</dd>
        </dl>
      </details>
      {record.runtime_gaps && record.runtime_gaps.length > 0 && <details>
        <summary>已接受的 Runtime 缺口（{record.runtime_gaps.length}）</summary>
        <RuntimeGapList gaps={record.runtime_gaps} onSelectSkill={onSelectSkill} />
      </details>}
      {record.runtime_candidate && <p role="status">{runtimeStatusLabel(record.runtime_candidate.status)}。只有实际验证通过后才可写回 Canon。</p>}
      {record.runtime_candidate && <details>
        <summary>Runtime 技术详情</summary>
        <dl>
          <dt>Runtime 候选 ID</dt><dd>{record.runtime_candidate.draft_id}</dd>
          <dt>候选修订</dt><dd>{record.runtime_candidate.revision}</dd>
          <dt>来源创作修订</dt><dd>{record.runtime_candidate.source_authoring_revision ?? "未知"}</dd>
        </dl>
      </details>}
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
      <SkillNamingReviewList skills={SLOTS.map(({id, label}) => ({label, name: record.draft.skills[id]?.name || null}))} />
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
            : record.numeric_target_catalog?.targets.find((item) => item.key === (entry.target_id ?? ""))?.growth_policy === "FIXED"
              ? <small>固定值 · 1–15 级同值</small>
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
      {record.runtime_gaps && record.runtime_gaps.length > 0 && <RuntimeGapList gaps={record.runtime_gaps} onSelectSkill={onSelectSkill} draftSkills={record.draft.skills} busy={busy} onQuickFixGap={onQuickFixGap} />}
      {deterministicFixCount > 0 && onQuickFixAllDeterministic && !finalized && (
        <div style={{marginTop: "10px", display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap"}}>
          <button
            className="button-primary"
            type="button"
            disabled={busy || unsavedChanges}
            data-testid="quick-fix-all-deterministic"
            onClick={onQuickFixAllDeterministic}
          >
            {busy ? "正在一键修正…" : `一键程序修正（共 ${deterministicFixCount} 项 · 0 次模型调用）`}
          </button>
          <small>自动处理合法事件绑定、来源指纹重绑与动态消耗规则冲突，不消耗模型额度。</small>
        </div>
      )}
      {record.draft.mechanism_notes.length > 0 && <ul>{record.draft.mechanism_notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
    </section>
    {complete && reviewRepair}
    {!complete && <section className="combat-review-open-issues" aria-label="尚未完成内容">
      <h5>尚未完成（{record.validation.issues.length + finalizationBlockers.length}）</h5>
      {reviewRepair}
      {finalizationBlockers.map((blocker, index) => <article className="combat-review-issue-item" key={"finalization-" + blocker.rule_code + "-" + index}>
        <div className="combat-review-issue-head">
          <span className="combat-review-issue-location">
            {blocker.step === "generation" ? "生成任务" : blocker.step === "constellations" ? "命座提案" : blocker.step === "numbers" ? "数值提案" : "技能提案"}
          </span>
          <div style={{display: "flex", gap: "8px", flexWrap: "wrap"}}>
            {blocker.attempt_id && onDismissBlockerProposal && <button className="button-secondary" type="button" disabled={busy} onClick={() => onDismissBlockerProposal(blocker.attempt_id!)}>丢弃此提案</button>}
            {blocker.step === "generation" && onOpenGeneration
              ? <button className="button-secondary" type="button" onClick={onOpenGeneration}>查看生成任务</button>
              : <button className="button-secondary" type="button" onClick={() => onNavigate(
                blocker.step === "constellations" ? "constellations" : blocker.step === "numbers" ? "numbers" : "skills",
              )}>查看待审提案</button>}
          </div>
        </div>
        <p>{blocker.message}</p>
      </article>)}
      <ul className="combat-review-issue-list">{record.validation.issues.map((issue, index) => {
        const guidance = describeReviewIssue(issue, record, {onNavigate, onSelectConstellation, onSelectSkill});
        const issueRecord = issue as unknown as Record<string, unknown>;
        const canRebindFingerprint = issue.rule_code === "NUMERIC_TARGET_SOURCE_CHANGED"
          && typeof issueRecord.target_id === "string"
          && typeof issueRecord.authoring_id === "string"
          && Boolean(onRebindNumericFingerprint);
        return <li key={`${issue.field_path}:${index}`} className="combat-review-issue-item">
          <div className="combat-review-issue-head">
            <span className="combat-review-issue-location">{guidance.location}</span>
            <div style={{display: "flex", gap: "8px", flexWrap: "wrap"}}>
              {canRebindFingerprint && <button
                className="button-primary"
                type="button"
                disabled={busy}
                data-testid={`rebind-numeric-fingerprint-${String(issueRecord.authoring_id)}`}
                onClick={() => onRebindNumericFingerprint?.(String(issueRecord.target_id), String(issueRecord.authoring_id))}
              >重新确认来源并保存（保留原数值）</button>}
              {guidance.actionLabel && guidance.onAction && <button className="button-secondary" type="button" onClick={guidance.actionLabel ? guidance.onAction : undefined}>{guidance.actionLabel}</button>}
            </div>
          </div>
          <p>{issue.message}</p>
          <p className="combat-review-issue-fix"><strong>怎么修：</strong>{guidance.howToFix}</p>
          <details className="combat-review-issue-meta">
            <summary>技术路径</summary>
            <span>{issue.rule_code} · {issue.field_path}</span>
          </details>
        </li>;
      })}</ul>
    </section>}
    {record.formal_design_read_error && <p role="alert">正式战斗设计读取失败：{record.formal_design_read_error}</p>}
    {unsavedChanges && <p role="alert">当前有未保存修改。先保存草稿，再继续审核或确认定稿。</p>}
    {!finalized && record.runtime_gaps && record.runtime_gaps.length > 0 && <label className="combat-runtime-gap-acknowledgement">
      <input type="checkbox" checked={acceptRuntimeGaps} disabled={busy || unsavedChanges} onChange={(event) => setAcceptRuntimeGaps(event.target.checked)} />
      我接受以上 Runtime 缺口作为后续实现待办；这不代表这些机制已编译或验证通过
    </label>}
    <div className="combat-review-actions">
      <button className="button-secondary" type="button" disabled={busy} onClick={onContinueEditing}>继续修改设计</button>
      {finalizeError && <p role="alert" data-testid="authoring-finalize-error">{finalizeError}</p>}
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

function recordStringSet(value: unknown): Set<string> {
  return new Set(Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []);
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
  const [expandedCandidateName, setExpandedCandidateName] = useState<string | null>(null);
  const [adjusting, setAdjusting] = useState(false);
  const [manualNames, setManualNames] = useState<Record<string, string>>({});
  const item = proposal.proposal.items.find((entry) => entry.target_id === targetId);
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

function generationResult(run: CombatDesignerGenerationRun): CombatSkillKitAiResult | null {
  if (run.generation_mode === "design_first" || run.status !== "SUCCEEDED" || !run.final_kit) return null;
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

const V6_UNIFIED_GENERATION_CONTRACT = "combat_designer_v6_unified" as const;
const DEFAULT_FULL_KIT_BRIEF = "依据当前角色档案设计一套有鲜明个人特色的战斗技能。设计完整的技能循环和队伍配合，给出各项数值、等级成长和六命座。";

function completeKitBrief(instructions: string, manuscript?: string): string {
  const brief = instructions.trim() || DEFAULT_FULL_KIT_BRIEF;
  const text = manuscript?.trim();
  if (!text || brief.includes(text)) return brief;
  return `${brief}\n\n沿用以下已保存的策划原稿，保留人物表达和核心玩法，补齐机制、等级数值和六命座。\n\n${text}`;
}

function generationStageLabel(stage: string, generationContract?: string | null): string {
  if (generationContract === V6_UNIFIED_GENERATION_CONTRACT) {
    if (stage === "core_concept") return "角色战斗概念";
    if (stage === "skill_mechanics") return "完整技能机制";
    if (stage === "initial_numeric_design") return "初始数值与 C1–C6";
    if (stage === "numeric_constellations") return "数值校准";
    if (stage === "compile") return "结构检查";
    if (stage === "mechanism_validation") return "机制核验";
    if (stage === "human_review") return "审核方案";
  }
  if (stage === "core_concept") return "核心玩法构思";
  if (stage === "skill_mechanics") return "技能机制展开";
  if (stage === "initial_numeric_design") return "技能初始数值与命座设计";
  if (stage === "numeric_constellations") return "数值与六命座";
  if (stage === "core_design") return "核心机制创作";
  if (stage === "numeric_detail") return "技能与命座细化";
  if (stage === "compile") return "数值编译";
  if (stage === "mechanism_validation") return "机制验证";
  if (stage === "human_review") return "待人工审核";
  return stage;
}

function IntegratedNumericDesignReview({
  run,
  design,
  isolatedCandidate = false,
}: {
  run: CombatDesignerGenerationRun;
  design: NonNullable<CombatDesignerGenerationRun["integrated_numeric_design"]>;
  isolatedCandidate?: boolean;
}) {
  const initial = design.initial.proposal;
  const calibrated = design.calibrated?.proposal ?? initial;
  const calibratedByTarget = new Map(
    calibrated.values.flatMap((entry) => entry.target_id ? [[entry.target_id, entry] as const] : []),
  );
  const changes = new Map(design.calibration_changes.map((change) => [change.target_id, change]));
  const valueLabel = (value: string | number | undefined) => value === undefined ? "缺少" : String(value);
  const unitLabel = (unit: string) => ({
    percent_atk: "攻击力百分比",
    percent_hp: "生命值百分比",
    percent_def: "防御力百分比",
    resource_units: "资源",
    seconds: "秒",
    charges: "次",
    flat: "固定值",
  }[unit] ?? unit);
  const calibrationBasis = calibrated.design_basis;
  const basisText = (key: string) => {
    const value = calibrationBasis[key];
    if (typeof value === "string") return value;
    if (Array.isArray(value)) return value.filter((item): item is string => typeof item === "string").join("；");
    return "";
  };
  const basisItems = [
    ["resource_loop_assessment", "资源收支"],
    ["output_contribution_assessment", "伤害 / 治疗 / 增益贡献"],
    ["growth_assessment", "成长曲线"],
    ["relative_strength_assessment", "相对强度"],
  ] as const;

  return <section className="combat-integrated-numeric-review" aria-label="技能机制与数值联合审核" data-testid="integrated-numeric-design-review">
    <h3>技能机制、初始数值与校准</h3>
    <p>
      初始值随 Stage B 机制和命座一起提出；Stage C 只校准平衡值与成长。当前结果为
      {design.status === "CALIBRATED" ? "已校准，待人工审核" : "已完成初始设计，校准尚未完成"}。
      {isolatedCandidate ? "候选保存在生成记录中；本阶段不会写入当前作品。" : "接受完整提案后才会保存到草稿。"}
    </p>
    <div className="combat-integrated-numeric-table-wrap">
      <table>
        <thead><tr><th scope="col">技能 / 数值目标</th><th scope="col">Stage B 初始值</th><th scope="col">Stage C 校准值</th><th scope="col">单位</th></tr></thead>
        <tbody>{initial.values.map((entry) => {
          const targetId = entry.target_id ?? entry.authoring_id;
          const calibratedEntry = calibratedByTarget.get(targetId);
          const change = changes.get(targetId);
          return <tr key={targetId}>
            <th scope="row">{v6NumericPresentation(run, entry, initial.values.indexOf(entry)).label}</th>
            <td>{valueLabel(entry.value)}</td>
            <td>{valueLabel(calibratedEntry?.value)}{change && <small> · 已调整</small>}</td>
            <td>{unitLabel(entry.unit)}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    {design.calibration_changes.length > 0
      ? <div aria-label="已提出的数值调整"><h4>数值调整依据</h4><ul>
        {design.calibration_changes.map((change) => <li key={change.target_id}>
          {valueLabel(change.before)} → {valueLabel(change.after)}：{change.reason}（影响：{(() => {
            const entry = initial.values.find((value) => (value.target_id ?? value.authoring_id) === change.target_id);
            return entry ? v6NumericPresentation(run, entry, initial.values.indexOf(entry)).label : "关联数值（目标待核对）";
          })()}）
          <details><summary>专业详情 · 校准原始范围</summary>{change.target_id} · {change.affected_design}</details>
        </li>)}
      </ul></div>
      : design.status === "CALIBRATED" && <p>Stage C 没有改动基础数值；成长配置和校验结果仍需人工审核。</p>}
    {design.mechanism_adjustment_suggestions.length > 0 && <div role="note" aria-label="机制调整建议">
      <h4>需要人工确认的机制调整建议</h4>
      <ul>{design.mechanism_adjustment_suggestions.map((suggestion, index) => <li key={`${index}:${suggestion}`}>{suggestion}</li>)}</ul>
      <p>这些建议没有应用到当前技能或数值。</p>
    </div>}
    <details aria-label="Stage C 校准分析">
      <summary>Stage C 校准分析与校验限制</summary>
      {basisItems.map(([key, label]) => basisText(key) && <p key={key}><strong>{label}：</strong>{basisText(key)}</p>)}
      {basisText("balance_risks") && <p><strong>平衡风险：</strong>{basisText("balance_risks")}</p>}
      {basisText("calculation_limits") && <p><strong>计算限制：</strong>{basisText("calculation_limits")}</p>}
    </details>
    <section aria-label="Stage B 命座联合设计">
      <h4>Stage B 命座设计</h4>
      <div className="combat-integrated-constellations">{initial.constellations.map((constellation) => <article key={constellation.id}>
        <strong>{constellation.id} · {constellation.name || "待命名"}</strong>
        <p>{constellation.effect || v6ConstellationRelation(run, constellation).effects.join("；") || "命座效果尚未确定，需要人工审核。"}</p>
        {v6ConstellationRelation(run, constellation).gaps.map((gap) => <p role="note" key={gap}>{gap}</p>)}
        {constellation.mechanic_modifiers && constellation.mechanic_modifiers.length > 0
          && <small>结构化机制调整 {constellation.mechanic_modifiers.length} 项</small>}
      </article>)}</div>
    </section>
    <details>
      <summary>技术详情：目标绑定与来源指纹</summary>
      <ul>{initial.values.map((entry) => <li key={`target:${entry.target_id ?? entry.authoring_id}`}>
        {entry.label} · {entry.target_id ?? entry.authoring_id} · {entry.target_fingerprint ?? "无单项指纹"}
      </li>)}</ul>
      {Object.entries(design.fingerprints).map(([name, fingerprint]) => <p key={name}><code>{name}</code> · {fingerprint}</p>)}
    </details>
  </section>;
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
    STRUCTURAL_ONLY: "结构检查完成，机制仍待验证",
    STRUCTURED_NOT_EXECUTABLE: "尚无可执行机制规则",
    EXECUTABLE_WITH_GAPS: "存在未覆盖的机制能力",
    EXECUTED_NO_EFFECT: "未观察到机制效果",
    EXECUTION_FAILED: "机制执行失败",
    INTERRUPTED_UNKNOWN: "中断，调用状态未知",
  };
  return labels[status] ?? status;
}

function generationStatusLabel(status: CombatDesignerGenerationRun["status"]): string {
  if (status === "QUEUED") return "排队中";
  if (status === "RUNNING") return "生成中";
  if (status === "FAILED") return "失败，可检查后恢复";
  if (status === "CANCELLED") return "已取消，已完成阶段保留";
  if (status === "INTERRUPTED_UNKNOWN") return "服务中断，模型调用状态待核实";
  return "已完成，待人工审核";
}

function generationRunStatusLabel(run: CombatDesignerGenerationRun): string {
  const recovery = skillOfflineRecovery(run);
  if (recovery === "repaired") return "技能机制已离线修复";
  if (recovery === "available") return "技能机制可离线修复";
  if (run.status === "FAILED" && run.failure_summary) {
    return "失败 · " + run.failure_summary.stage_label;
  }
  if (
    run.status === "FAILED"
    && run.error?.details.reason_code === "STAGE_RESPONSE_SCHEMA_INVALID"
  ) {
    return run.error.details.automatic_repair_status === "FAILED"
      ? "阶段结构校验失败；自动修复也未通过"
      : "阶段结构校验失败";
  }
  if (run.status === "FAILED" && ["skill_mechanics", "initial_numeric_design", "numeric_constellations", "compile", "mechanism_validation"].includes(run.current_stage)) {
    return "部分成果可查看，后续阶段未完成";
  }
  if (run.status === "FAILED" && run.pipeline_version >= 4 && !run.resume_available) {
    return "失败，自动纠错额度已用完";
  }
  return generationStatusLabel(run.status);
}

type GenerationReviewBaselineSource = "REQUEST_SNAPSHOT" | "RUN_SNAPSHOT";

type GenerationReviewBaseline = {
  kit: CombatSkillKitV2;
  source: GenerationReviewBaselineSource;
};

function generationReviewBaselineStorageKey(runId: string): string {
  return `combat-skillkit-generation:${runId}:review-baseline`;
}

function cloneGenerationReviewKit(kit: CombatSkillKitV2): CombatSkillKitV2 {
  const snapshot = structuredClone(kit) as unknown as Record<string, unknown>;
  delete snapshot._numeric_growth_curve_snapshot;
  return snapshot as unknown as CombatSkillKitV2;
}

function isGenerationReviewBaselineKit(
  value: unknown,
  run: CombatDesignerGenerationRun,
): value is CombatSkillKitV2 {
  const kit = asRecord(value);
  return kit?.schema_version === "combat-skillkit/2.0"
    && kit.character_id === run.character_id
    && kit.source_fingerprint === run.source_fingerprint
    && asRecord(kit.skills) !== null;
}

function persistGenerationReviewBaseline(runId: string, kit: CombatSkillKitV2): void {
  try {
    sessionStorage.setItem(generationReviewBaselineStorageKey(runId), JSON.stringify({
      run_id: runId,
      kit,
    }));
  } catch {
    // The persisted Run snapshot remains available if this tab cannot retain its
    // exact browser-side, possibly unsaved, generation baseline.
  }
}

function resolveGenerationReviewBaseline(
  run: CombatDesignerGenerationRun,
  requestSnapshot?: CombatSkillKitV2 | null,
): GenerationReviewBaseline | null {
  if (isGenerationReviewBaselineKit(requestSnapshot, run)) {
    return {kit: requestSnapshot, source: "REQUEST_SNAPSHOT"};
  }

  try {
    const stored = sessionStorage.getItem(generationReviewBaselineStorageKey(run.run_id));
    if (stored) {
      const envelope = asRecord(JSON.parse(stored));
      if (envelope?.run_id === run.run_id && isGenerationReviewBaselineKit(envelope.kit, run)) {
        return {kit: envelope.kit, source: "REQUEST_SNAPSHOT"};
      }
    }
  } catch {
    // A malformed browser cache is not a trustworthy comparison source.
  }

  return isGenerationReviewBaselineKit(run.generation_base_kit, run)
    ? {kit: run.generation_base_kit, source: "RUN_SNAPSHOT"}
    : null;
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
      const message = presentCombatDiagnosticMessage(asSafeText(field?.message), ruleCode);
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
  failureActions,
  historyOnly = false,
  statusUnconfirmed = false,
  busy,
  onReplay,
  onResume,
  onDeleteArtifact,
  onRefresh,
  onRepairApplied,
  providerReady,
  guidedCompletionRequest,
  mechanicRecoveryRequest,
  onMechanicRecoveryRequestHandled,
  guidedCancelSignal,
  onStartNumericGeneration,
  onWorkflowSnapshot,
  onCompletionProgress,
  onRunRefresh,
  currentDraftValidation,
  issueViewActive,
  focusedIssueId,
  onIssueFocus,
  onDraftIssueAction,
  draftFill,
}: {
  run: CombatDesignerGenerationRun;
  failureActions?: React.ReactNode;
  historyOnly?: boolean;
  statusUnconfirmed?: boolean;
  busy: boolean;
  onReplay: () => void;
  onResume: () => void;
  onDeleteArtifact: () => void;
  onRefresh: () => void;
  onRepairApplied: (run: CombatDesignerGenerationRun) => void;
  providerReady: boolean;
  guidedCompletionRequest: GuidedCompletionRequest | null;
  mechanicRecoveryRequest: MechanicRecoveryRequest | null;
  onMechanicRecoveryRequestHandled: (requestId: number) => void;
  guidedCancelSignal: number;
  onStartNumericGeneration: (redesignExisting: boolean) => void;
  onWorkflowSnapshot: (snapshot: AuthoringWorkflowSnapshot | null) => void;
  onCompletionProgress: (progress: GuidedCompletionProgress | null) => void;
  onRunRefresh: (run: CombatDesignerGenerationRun) => void;
  currentDraftValidation: CurrentDraftValidation | null;
  issueViewActive: boolean;
  focusedIssueId: string | null;
  onIssueFocus: (issueId: string) => void;
  onDraftIssueAction?: (issue: RepairDiagnostic, action: "repair" | "edit") => void;
  draftFill: DraftFillController | null;
}) {
  const [failureCopyResult, setFailureCopyResult] = useState<{key: string; status: "COPIED" | "FAILED"} | null>(null);
  const [repairOpen, setRepairOpen] = useState(false);
  const [numericRepairOpen, setNumericRepairOpen] = useState(false);
  const recovery = skillOfflineRecovery(run);
  const hasActionableFailure = Boolean(run.error) && recovery !== "repaired";
  const diagnosisOpenKey = `${run.run_id}:${issueViewActive}:${historyOnly}:${hasActionableFailure}`;
  // Keep the full-kit recovery choices clickable. The detailed repair drawer
  // still opens for a targeted issue or an explicit diagnostic request.
  const diagnosisOpenByDefault = issueViewActive && !historyOnly && hasActionableFailure
    && recovery !== "available"
    && !(run.authoring_bridge?.allowed_skill_slots.length === 1 && run.current_stage === "skill_mechanics")
    && (!failureActions || Boolean(focusedIssueId));
  const [diagnosisOpenState, setDiagnosisOpenState] = useState<{key: string; open: boolean} | null>(null);
  const diagnosisOpen = diagnosisOpenState?.key === diagnosisOpenKey
    ? diagnosisOpenState.open
    : diagnosisOpenByDefault;
  const setDiagnosisOpen = useCallback((open: boolean) => {
    setDiagnosisOpenState({key: diagnosisOpenKey, open});
  }, [diagnosisOpenKey]);
  const [diagnosticTarget, setDiagnosticTarget] = useState<RepairDiagnostic | null>(null);
  const [repairRequest, setRepairRequest] = useState<RepairRequest | null>(null);
  const [recoveringNameAttempts, setRecoveringNameAttempts] = useState(false);
  const [nameRecoveryMessage, setNameRecoveryMessage] = useState<string | null>(null);
  const [repairEvents, setRepairEvents] = useState<Record<string, {status: RepairCenterStatus; message: string}>>({});
  const [stageBDiagnostic, setStageBDiagnostic] = useState<{
    runId: string;
    status: "LOADING" | "READY" | "UNAVAILABLE";
    capabilityGaps: Array<Record<string, unknown>>;
    message: string;
  } | null>(null);
  const requestedStageBDiagnostic = useRef<string | null>(null);
  const technicalDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const historyDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const active = !statusUnconfirmed && (run.status === "QUEUED" || run.status === "RUNNING");
  const failureSummary = normalizeGenerationFailureSummaryForDisplay(run.failure_summary ?? null);
  const issueGroups = failureSummary ? [
    {title: "初稿", items: failureSummary.affected_fields, details: failureSummary.diagnostics.field_errors},
    {title: "自动纠错稿", items: failureSummary.repair.remaining_issues, details: failureSummary.diagnostics.repair_field_errors},
  ] : [];
  const failureReason = run.status === "FAILED"
    ? normalizeGenerationFailureSummaryForDisplay(skillRunErrorText(run))
    : failureSummary?.reason;
  const failurePanelRef = useRef<HTMLElement | null>(null);
  const hasFailureSummary = Boolean(failureSummary);
  useEffect(() => {
    // The browser may resolve the fragment before the asynchronous Run GET finishes.
    if (!hasFailureSummary || window.location.hash !== "#generation-failure") return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("view") !== "repair" || params.get("run_id") !== run.run_id) return;
    const frame = window.requestAnimationFrame(() => {
      failurePanelRef.current?.focus({preventScroll: true});
      failurePanelRef.current?.scrollIntoView({block: "center"});
    });
    return () => window.cancelAnimationFrame(frame);
  }, [hasFailureSummary, run.run_id]);
  const failureBlocksResume = Boolean(
    statusUnconfirmed
    || !canOfferGenerationResume(run)
    || failureSummary?.next_action.kind === "CHECK_STATUS"
    || failureSummary?.next_action.kind === "CHECK_PROVIDER_STATUS"
    || failureSummary?.next_action.kind === "CHECK_CURRENT_DRAFT"
    || failureSummary?.next_action.kind === "CHECK_PERSISTENCE_STATE",
  );
  const failureCopyKey = `${run.run_id}:${failureSummary?.copy_text ?? ""}`;
  const failureCopyState = failureCopyResult?.key === failureCopyKey ? failureCopyResult.status : "IDLE";
  const copyFailureSummary = async () => {
    if (!failureSummary?.copy_text) return;
    try {
      await navigator.clipboard.writeText(failureSummary.copy_text);
      setFailureCopyResult({key: failureCopyKey, status: "COPIED"});
    } catch {
      setFailureCopyResult({key: failureCopyKey, status: "FAILED"});
    }
  };
  const authoringWorkspace = run.workflow_mode === "product_workbench_vnext";
  const v6UnifiedRun = run.generation_contract === V6_UNIFIED_GENERATION_CONTRACT;
  const hasSavedDesignContent = Boolean(run.core_proposal || run.skill_proposal || run.numeric_proposal || run.final_kit);
  const authoringOpenByDefault = active
    || (authoringWorkspace && !v6UnifiedRun)
    || (run.status === "FAILED" && hasSavedDesignContent);
  const [authoringPanelState, setAuthoringPanelState] = useState<{
    runId: string;
    open: boolean;
    touched: boolean;
  } | null>(null);
  const currentAuthoringPanelState = authoringPanelState?.runId === run.run_id ? authoringPanelState : null;
  const authoringOpen = currentAuthoringPanelState?.open ?? authoringOpenByDefault;
  const authoringTouched = currentAuthoringPanelState?.touched ?? false;
  const setAuthoringOpen = useCallback((open: boolean) => {
    setAuthoringPanelState((current) => ({
      runId: run.run_id,
      open,
      touched: current?.runId === run.run_id ? current.touched : false,
    }));
  }, [run.run_id]);
  const setAuthoringTouched = useCallback((touched: boolean) => {
    setAuthoringPanelState((current) => ({
      runId: run.run_id,
      open: current?.runId === run.run_id ? current.open : authoringOpenByDefault,
      touched,
    }));
  }, [authoringOpenByDefault, run.run_id]);
  const handleRepairEvent = useCallback((event: RepairEvent) => {
    setRepairEvents((current) => ({...current, [event.issueId]: {status: event.status, message: event.message}}));
    if (event.status === "AWAITING_ACCEPTANCE") {
      setDiagnosisOpen(false);
    }
  }, [setDiagnosisOpen]);
  const reportCurrentDiagnostic = useCallback((status: RepairCenterStatus, message: string) => {
    if (diagnosticTarget) handleRepairEvent({issueId: diagnosticTarget.id, status, message});
  }, [diagnosticTarget, handleRepairEvent]);
  const locateDiagnostic = useCallback((issue: RepairDiagnostic) => {
    if (issue.scope === "CURRENT_DRAFT" && onDraftIssueAction) {
      setDiagnosisOpen(false);
      onDraftIssueAction(issue, "edit");
      return;
    }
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
  }, [onDraftIssueAction, setAuthoringOpen, setAuthoringTouched, setDiagnosisOpen]);
  const openManualRepair = useCallback((issue: RepairDiagnostic) => {
    setDiagnosisOpen(false);
    locateDiagnostic(issue);
  }, [locateDiagnostic, setDiagnosisOpen]);
  const openDraftRepair = onDraftIssueAction ? (issue: RepairDiagnostic) => {
    setDiagnosisOpen(false);
    onDraftIssueAction(issue, "repair");
  } : undefined;
  const recoverSavedNameAttempt = async () => {
    setRecoveringNameAttempts(true);
    setNameRecoveryMessage(null);
    try {
      const recovered = await apiClient.recoverCombatAuthoringNameAttempts(run.run_id);
      onRunRefresh(recovered);
      setNameRecoveryMessage("已从本机加密响应恢复命名提案；没有调用模型。");
    } catch (caught) {
      setNameRecoveryMessage(safeMessage(caught, "恢复本机命名响应失败；任务记录保持原样。"));
    } finally {
      setRecoveringNameAttempts(false);
    }
  };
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
    // The legacy editor still has to check readiness and ask for consent.
    // Do not announce a request until that editor reports its outcome.
    setRepairEvents(current => {
      if (!current[issue.id]) return current;
      const next = {...current};
      delete next[issue.id];
      return next;
    });
  }, [setAuthoringOpen, setAuthoringTouched]);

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
  const modelStages = new Set(["core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations"]);
  const legacyNumericRecoverySupported = run.pipeline_version >= 3
    && run.pipeline_version < 5
    && run.current_stage === "numeric_constellations";
  const offlineReplaySupported = run.current_stage === "core_concept"
    || run.current_stage === "skill_mechanics"
    || legacyNumericRecoverySupported;
  const integratedNumericRecoveryUnavailable = run.pipeline_version >= 5
    && ["initial_numeric_design", "numeric_constellations"].includes(run.current_stage);
  // The original Stage B log may predate the corrected state-reference checks.
  // Keep the advanced view on the same revalidated evidence as the two panels.
  const intentSummary = run.current_stage === "skill_mechanics"
    && run.error?.details.response_contract === "combat_skillkit_mechanic_intent_ir_v1"
    ? failureSummary : null;
  const initialFields = intentSummary?.diagnostics.field_errors ?? run.error?.details.field_errors;
  const repairedFields = intentSummary?.diagnostics.repair_field_errors ?? run.error?.details.repair_field_errors;
  const stageFieldErrors = Array.isArray(initialFields)
    ? initialFields.flatMap((item) => {
      const field = asRecord(item);
      const path = asSafeText(field?.field_path);
      const errorType = asSafeText(field?.error_type);
      const ruleCode = asSafeText(field?.rule_code);
      const message = presentCombatDiagnosticMessage(asSafeText(field?.reason) ?? asSafeText(field?.message), ruleCode);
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
  const repairFieldErrors = Array.isArray(repairedFields)
    ? repairedFields.flatMap((item) => {
      const field = asRecord(item);
      const path = asSafeText(field?.field_path);
      const errorType = asSafeText(field?.error_type);
      const ruleCode = asSafeText(field?.rule_code);
      const message = presentCombatDiagnosticMessage(asSafeText(field?.reason) ?? asSafeText(field?.message), ruleCode);
      const expectedType = asSafeText(field?.expected_type);
      const actualType = asSafeText(field?.actual_type);
      return path && errorType ? [{path, errorType, ruleCode, message, expectedType, actualType}] : [];
    })
    : [];
  const artifactStatus = asSafeText(run.error?.details.diagnostic_artifact_status);
  const hasArtifact = typeof run.error?.details.diagnostic_artifact_id === "string"
    && artifactStatus === "AVAILABLE";
  const terminalFailureEvidence = run.status_evidence?.source === "TERMINAL_WRITE_DIAGNOSTIC"
    ? run.status_evidence.terminal_failure_diagnostic
    : undefined;
  const runHeadingStatus = statusUnconfirmed
    ? "状态未确认"
    : !recovery && run.status === "FAILED" && currentDraftValidation?.status === "PASSED"
      ? "历史任务失败；当前草稿校验通过"
      : generationRunStatusLabel(run);
  const stageBResponseContract = asSafeText(run.error?.details.response_contract);
  const stageBRepairSupported = !v6UnifiedRun && (stageBResponseContract === "combat_skillkit_skill_ir_v2"
    || (!stageBResponseContract && run.pipeline_version === 3));
  useEffect(() => {
    if (!diagnosisOpen || !run.error || run.current_stage !== "skill_mechanics" || !hasArtifact) return;
    if (requestedStageBDiagnostic.current === run.run_id) return;
    let active = true;
    const frame = window.requestAnimationFrame(() => {
      if (!active) return;
      requestedStageBDiagnostic.current = run.run_id;
      if (!stageBRepairSupported) {
        setStageBDiagnostic({
          runId: run.run_id,
          status: "UNAVAILABLE",
          capabilityGaps: [],
          message: stageBResponseContract === "combat_skillkit_authoring_ir_v1"
            ? "此失败响应使用创作草稿契约；请在可视化创作草稿中修复。机制 GAP 与执行状态仍需分别判断。"
            : "此失败响应契约没有匹配的离线 Stage B 修复工作区；系统不会推断机制 GAP 或要求填写内部字段。",
        });
        return;
      }
      setStageBDiagnostic({runId: run.run_id, status: "LOADING", capabilityGaps: [], message: "正在读取本机加密 Stage B 诊断；没有调用模型。"});
      void apiClient.getCombatSkillKitStageBRepairWorkspace(run.run_id).then((workspace) => {
        if (!active) return;
        const capabilityGaps = workspace.validation.capability_gaps;
        setStageBDiagnostic({
          runId: run.run_id,
          status: "READY",
          capabilityGaps,
          message: capabilityGaps.length > 0
            ? `读取到 ${capabilityGaps.length} 项机制能力 GAP。它们保持为未验证状态，不会被当作错误设计删除。`
            : "此 Stage B 工件没有报告机制能力 GAP；执行验证仍未运行。",
        });
      }).catch(() => {
        if (!active) return;
        setStageBDiagnostic({
          runId: run.run_id,
          status: "UNAVAILABLE",
          capabilityGaps: [],
          message: "暂时无法读取加密 Stage B 诊断；系统不会推断是否存在机制 GAP。",
        });
      });
    });
    return () => {
      active = false;
      window.cancelAnimationFrame(frame);
    };
  }, [diagnosisOpen, hasArtifact, run.current_stage, run.error, run.run_id, stageBRepairSupported, stageBResponseContract]);
  const providerCallAudits = run.audits.filter(
    (audit) => asSafeText(audit.stage) !== "provider_transport_budget",
  );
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
      generationBlocked={statusUnconfirmed}
      repairRequest={repairRequest}
      focusTarget={diagnosticTarget?.target.source === "authoring" ? diagnosticTarget.target : null}
      onRepairEvent={handleRepairEvent}
      onDraftStatus={reportCurrentDiagnostic}
      providerReady={providerReady}
      guidedCompletionRequest={guidedCompletionRequest}
      mechanicRecoveryRequest={mechanicRecoveryRequest}
      onMechanicRecoveryRequestHandled={onMechanicRecoveryRequestHandled}
      guidedCancelSignal={guidedCancelSignal}
      onStartNumericGeneration={onStartNumericGeneration}
      onWorkflowSnapshot={onWorkflowSnapshot}
      onCompletionProgress={onCompletionProgress}
      onRunRefresh={onRunRefresh}
    />
  </details>;
  return (
    <section
      className="field-card full combat-generation-run"
      aria-label={authoringWorkspace ? "角色设计工作台" : "AI 创作任务状态"}
      data-testid="combat-generation-run"
      data-persisted-status={run.persisted_status ?? run.status}
      data-effective-status={run.effective_status ?? run.status}
      data-status-evidence-source={run.status_evidence?.source ?? "LEGACY_RESPONSE"}
    >
      {failureSummary && <section
        id="generation-failure"
        ref={failurePanelRef}
        tabIndex={-1}
        className="combat-generation-failure-summary"
        role="status"
        aria-label={failureSummary.title}
        data-testid="generation-failure-summary"
        data-failure-category={failureSummary.category}
        data-recovery={recovery}
        data-run-id={run.run_id}
      >
        <header>
          <div>
            <p className="section-label">{failureSummary.title}</p>
            <h3>{failureSummary.stage_label}</h3>
          </div>
          <button
            className="button-secondary"
            type="button"
            data-testid="copy-failure-diagnostic"
            onClick={() => void copyFailureSummary()}
          >
            复制安全诊断摘要
          </button>
        </header>
        <p className="combat-generation-failure-reason">{failureReason}</p>
        <section aria-label="生成影响与下一步">
          {recovery !== "repaired" && <p>{failureSummary.repair.text}</p>}
          <p>{failureSummary.impact.text}</p>
          <p>{failureSummary.next_action.text}</p>
        </section>
        {failureActions}
        {issueGroups.some((group) => group.items.length > 0) && <section aria-label="各版校验记录">
          {recovery === "repaired" && <p>技能机制已通过离线校验。以下是修复前的历史记录。</p>}
          {recovery === "available" && <p>离线校验已通过。以下是原始记录，确认离线修复后会保存到当前任务。</p>}
          {!recovery && failureSummary.repair.remaining_issues.length > 0 &&
            <p>自动纠错稿未通过校验。初稿记录仅供对照。</p>}
          <div className="combat-generation-issue-groups">
            {issueGroups.filter((group) => group.items.length > 0).map((group) =>
              <section key={group.title} aria-label={group.title + "校验记录"}>
                <h4>{group.title}<span>{group.items.length} 项</span></h4>
                <ul>
                  {group.items.map((item, index) => <li key={item.field_path + ":" + index}>
                    <strong>{item.label}</strong><span>{item.reason}</span>
                  </li>)}
                </ul>
              </section>)}
          </div>
        </section>}
        <p className="combat-generation-failure-copy-status" aria-live="polite">
          {failureCopyState === "COPIED" ? "安全诊断摘要已复制。" : failureCopyState === "FAILED" ? "复制失败；可展开技术详情手动查看。" : ""}
        </p>
        <details className="combat-generation-failure-technical">
          <summary>查看技术详情</summary>
          <dl>
            <dt>Run ID</dt><dd>{failureSummary.diagnostics.run_id}</dd>
            <dt>Provider / Model</dt><dd>{failureSummary.diagnostics.provider} / {failureSummary.diagnostics.model}</dd>
            <dt>{recovery === "repaired" ? "下一阶段" : "失败阶段"} / 契约</dt><dd>{failureSummary.diagnostics.stage} · {failureSummary.diagnostics.response_contract ?? "未知"}</dd>
            <dt>错误码 / 原因码</dt><dd>{failureSummary.diagnostics.error_code ?? "未知"} · {failureSummary.diagnostics.reason_code ?? "未知"}</dd>
            <dt>最后完成阶段</dt><dd>{failureSummary.impact.last_successful_stage_label ?? "未记录"}</dd>
            <dt>Artifact 状态</dt><dd>{failureSummary.diagnostics.artifact_status ?? "未记录"}</dd>
            <dt>Provider 调用</dt>
            <dd>
              {failureSummary.provider_usage.calls === null ? "调用次数未知" : failureSummary.provider_usage.calls + " 次"}
              {failureSummary.provider_usage.transport_attempts === null
                ? " · 传输尝试未知"
                : " · 传输尝试 " + failureSummary.provider_usage.transport_attempts}
              {failureSummary.provider_usage.transport_retries === null
                ? " · 传输重试未知"
                : " · 传输重试 " + failureSummary.provider_usage.transport_retries}
            </dd>
            <dt>Token 用量 / 费用</dt>
            <dd>
              {failureSummary.provider_usage.total_tokens === null
                ? "Token 用量未知"
                : failureSummary.provider_usage.total_tokens + " tokens" + (failureSummary.provider_usage.usage_complete ? "" : "（部分调用未返回用量）")}
              · 费用未记录
            </dd>
            <dt>状态证据</dt>
            <dd>
              {String(failureSummary.diagnostics.status_evidence.source ?? "UNKNOWN")} · {String(failureSummary.diagnostics.status_evidence.confidence ?? "UNKNOWN")}
            </dd>
            {failureSummary.diagnostics.diagnostic_reference && <>
              <dt>诊断编号</dt><dd>{failureSummary.diagnostics.diagnostic_reference}</dd>
            </>}
          </dl>
          {issueGroups.filter((group) => group.details.length > 0).map((group) =>
            <section key={group.title} aria-label={group.title + "字段诊断详情"}>
              <h4>{group.title}</h4>
              <ul>
                {group.details.map((item, index) => <li key={item.field_path + ":" + index}>
                  <strong>{item.field_path}</strong> · {item.rule_code} · {item.reason}
                </li>)}
              </ul>
            </section>)}
        </details>
      </section>}
      <details className="combat-run-history" ref={historyDetailsRef} open={historyOnly || !authoringWorkspace}>
      <summary>{historyOnly ? "历史任务与技术诊断" : "高级信息 · 历史任务与技术诊断"}</summary>
      <div className="combat-generation-run-heading">
        <div>
          <p className="section-label">AI 创作任务 · {runHeadingStatus}</p>
          <strong>{statusUnconfirmed
            ? terminalFailureEvidence
              ? `SQLite 仍保存为 ${run.persisted_status ?? "运行中"}；终态写入失败`
              : run.status === "INTERRUPTED_UNKNOWN"
                ? "执行结果未知；系统未自动恢复或重试"
                : "当前状态无法确认；系统未自动重试"
            : authoringWorkspace
              ? run.stop_after_stage === "skill_mechanics" ? "Stage B 技能机制验收" : v6UnifiedRun ? active ? "正在生成完整技能候选" : "完整技能候选记录" : active ? "正在生成战斗技能" : "技能设计任务记录"
              : generationStageLabel(run.current_stage, run.generation_contract)}</strong>
          {run.status === "FAILED" && run.resume_available && !failureBlocksResume && <small>系统已保存进度；继续操作需要你明确确认，可能产生新的 Provider 用量。</small>}
        </div>
        <div className="combat-proposal-actions">
          {(active || statusUnconfirmed) && <button className="button-secondary" disabled={busy} onClick={onRefresh}>
            {active ? "查询任务状态" : "重新读取状态证据"}
          </button>}
          {hasActionableFailure && !historyOnly && <button className="button-secondary" type="button" onClick={() => setDiagnosisOpen(true)}>
            问题诊断与修复{stageFieldErrors.length > 0 ? ` · ${stageFieldErrors.length}` : ""}
          </button>}
        </div>
      </div>
      {statusUnconfirmed && <p
        className="combat-run-retained-work"
        role="status"
        data-testid="generation-status-unconfirmed"
      >
        {terminalFailureEvidence
          ? `任务状态未确认：数据库原始状态仍为 ${run.persisted_status}，修订 ${terminalFailureEvidence.persisted_revision}；${terminalFailureEvidence.stage} 执行后终态写入失败。有效状态为 INTERRUPTED_UNKNOWN，系统没有重试。`
          : run.status === "INTERRUPTED_UNKNOWN"
            ? `任务状态未确认：数据库已记录为 ${run.persisted_status ?? run.status}，当前执行结果或 Provider 调用结果未知；系统没有自动恢复或重试。`
            : run.status_evidence?.diagnostic_status === "MISSING"
              ? `任务状态未确认：SQLite 仍记录为 ${run.persisted_status ?? "RUNNING"}，没有与此 Run 修订匹配的终态故障证据；只能确认数据库保存状态。最近更新时间为 ${run.updated_at || "未知"}，系统没有重试。`
              : run.status_evidence?.diagnostic_status === "STALE"
                ? `任务状态未确认：SQLite 仍记录为 ${run.persisted_status ?? "RUNNING"}，本地终态故障证据对应较旧的 Run 修订或阶段，不能应用到当前状态。系统没有重试。`
                : `任务状态未确认：SQLite 仍记录为 ${run.persisted_status ?? "RUNNING"}，本地终态故障证据不可读取或无法验证。最近更新时间为 ${run.updated_at || "未知"}，系统没有重试。`}
      </p>}
      {terminalFailureEvidence && <dl
        className="combat-generation-stage-audit"
        data-testid="terminal-write-status-evidence"
      >
        <dt>有效状态</dt><dd>{run.effective_status ?? run.status}</dd>
        <dt>执行 / 写入尝试</dt><dd>{terminalFailureEvidence.provider_attempt_id ?? terminalFailureEvidence.terminal_write_attempt_id}</dd>
        <dt>终态写入结果</dt><dd>未写入 SQLite · {terminalFailureEvidence.terminal_write_exception_type ?? "写入错误类型未知"}</dd>
        <dt>诊断编号</dt><dd>{terminalFailureEvidence.diagnostic_reference}</dd>
      </dl>}
      {statusUnconfirmed && !terminalFailureEvidence && run.status_evidence && <dl
        className="combat-generation-stage-audit"
        data-testid="terminal-write-status-evidence"
      >
        <dt>数据库状态</dt><dd>{run.persisted_status ?? run.status}</dd>
        <dt>有效状态</dt><dd>{run.effective_status ?? run.status}</dd>
        <dt>状态证据</dt><dd>{run.status_evidence.confidence} · {run.status_evidence.diagnostic_status}</dd>
      </dl>}
      {run.status === "FAILED" && (run.core_proposal || run.skill_proposal || run.numeric_proposal || run.final_kit)
        && <p className="combat-run-retained-work">技能设计已保存，部分内容需要继续完善。你可以编辑现有草稿、继续补全，或展开任务详情查看诊断。</p>}
      {run.status !== "SUCCEEDED" && run.final_kit && <p role="note" data-testid="partial-generation-result">
        已保留一个未通过完整生成流程的编译候选，仅供检查；它不会进入完整方案采纳区，也不会覆盖当前草稿。
      </p>}
      {recovery !== "repaired" && run.status === "FAILED" && !(run.core_proposal || run.skill_proposal || run.numeric_proposal || run.final_kit)
        && <p className="combat-run-retained-work">本次生成未产出可用技能内容；当前草稿仍可编辑，失败原因收在任务详情中。</p>}
      {recovery !== "repaired" && run.status === "FAILED" && currentDraftValidation && <p className="combat-run-retained-work" data-testid="current-draft-validation-state">
        历史任务仍记录为失败；当前 Authoring Draft 修订 {currentDraftValidation.revision}
        {currentDraftValidation.status === "PASSED" ? " 已通过当前创作契约校验。" : ` 仍有 ${currentDraftValidation.issues.length} 项校验问题。`}
        {authoringWorkspace ? "历史任务失败保留在审计中，不代表当前作品失败。" : "Stage B 原失败记录保留在任务历史中。"}
      </p>}
      <ol className="combat-generation-stages">
        {(v6UnifiedRun
          ? ["core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations", "compile", "mechanism_validation", "human_review"]
          : run.pipeline_version >= 5 && run.workflow_mode !== "product_workbench_vnext"
          ? ["core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations", "compile", "mechanism_validation", "human_review"]
          : run.pipeline_version >= 2
            ? ["core_concept", "skill_mechanics", "numeric_constellations", "compile", "mechanism_validation", "human_review"]
            : ["core_design", "numeric_detail", "compile", "mechanism_validation", "human_review"]
        ).map((stage) => (
          <li key={stage} data-status={statusUnconfirmed && stage === run.current_stage
            ? "UNCONFIRMED"
            : run.stage_status[stage] ?? "NOT_STARTED"}>
            <span>{generationStageLabel(stage, run.generation_contract)}</span>
            <strong>{statusUnconfirmed && stage === run.current_stage
              ? "状态未确认"
              : run.status === "FAILED" && run.stage_status[stage] === "FAILED"
              ? currentDraftValidation?.status === "PASSED" && stage === "skill_mechanics"
                ? "历史失败 · 当前草稿已通过"
                : "历史失败"
              : generationStageStatusLabel(run.stage_status[stage] ?? "NOT_STARTED")}</strong>
          </li>
        ))}
      </ol>
      <details className="combat-run-technical" ref={technicalDetailsRef}>
      <summary>调用记录、失败诊断与技术详情</summary>
      {run.provider_transport_budget && <section aria-label="该 Run 的 Provider 传输预算" data-testid="run-provider-transport-budget">
        <strong>{run.generation_mode === "design_first"
          ? `该 Run 已记录传输：${run.provider_transport_budget.used} 次（手动 AI 操作不设次数上限，每次仍需确认且仅发 1 次请求）`
          : `该 Run 传输额度：${run.provider_transport_budget.used} / ${run.provider_transport_budget.limit} 次，剩余 ${run.provider_transport_budget.remaining} 次`}</strong>
        <p>逻辑调用 {run.provider_transport_budget.logical_calls} 次；累计预留 {run.provider_transport_budget.reservation_count} 次；当前未派发预留 {run.provider_transport_budget.reserved} 次；已进入传输 {run.provider_transport_budget.dispatched} 次；收到响应 {run.provider_transport_budget.responses_received} 次；状态未知 {run.provider_transport_budget.state_unknown} 次；预算阻断 {run.provider_transport_budget.blocked} 次。</p>
        {!run.provider_transport_budget.legacy_detail_complete && <small>历史 Run 的旧审计不能逐条还原传输状态，预算按保守估算继续累计。</small>}
      </section>}
      <div className="combat-generation-advanced-actions">
        {run.authoring_name_recovery_available && <button className="button-secondary" disabled={busy || recoveringNameAttempts} onClick={() => void recoverSavedNameAttempt()}>
          {recoveringNameAttempts ? "正在恢复已保存响应…" : "恢复已保存命名响应（不调用模型）"}
        </button>}
        {!failureSummary && failureActions}
        {!failureActions && run.status === "FAILED" && run.current_stage === "skill_mechanics" && run.resume_available && !failureBlocksResume && <button className="button-secondary" disabled={busy || !providerReady || run.provider_transport_budget?.remaining === 0} onClick={onResume}>确认后继续 Stage B</button>}
        {!recovery && run.status === "FAILED" && hasArtifact && offlineReplaySupported && <button className="button-secondary" disabled={busy} onClick={onReplay}>离线重放此阶段（不调用模型）</button>}
        {run.status === "FAILED" && !v6UnifiedRun && run.pipeline_version >= 3 && run.current_stage === "skill_mechanics" && hasArtifact && stageBRepairSupported && <button className="button-secondary" disabled={busy} onClick={() => setRepairOpen((open) => !open)}>{repairOpen ? "关闭人工修复" : "检查并人工修复技能内容"}</button>}
        {run.status === "FAILED" && legacyNumericRecoverySupported && hasArtifact && <button className="button-secondary" disabled={busy} onClick={() => setNumericRepairOpen((open) => !open)}>{numericRepairOpen ? "关闭数值修复" : "检查并人工补充数值与命座"}</button>}
        {hasArtifact && <button className="button-secondary" disabled={busy} onClick={onDeleteArtifact}>删除加密诊断副本</button>}
      </div>
      {nameRecoveryMessage && <p role="status">{nameRecoveryMessage}</p>}
      <div className="combat-generation-audits" aria-label="分阶段调用审计">
        {providerCallAudits.length === 0
          ? <small>Provider 尚无可确认的调用记录。</small>
          : providerCallAudits.map((audit, index) => {
            const usage = asRecord(audit.usage);
            const input = asSafeNumber(usage?.input_tokens);
            const output = asSafeNumber(usage?.output_tokens);
            const status = asSafeNumber(audit.provider_http_status);
            const providerCallStatus = asSafeText(audit.provider_call_status);
            const attemptCount = asSafeNumber(audit.attempt_count);
            const retryCount = asSafeNumber(audit.retry_count);
            const requestId = asSafeText(audit.provider_request_id);
            const provider = asSafeText(audit.provider) ?? run.provider;
            const model = asSafeText(audit.model) ?? run.model;
            const isResumeFailureSnapshot = audit.attempt_kind === "RESUME_SOURCE_FAILURE";
            const providerLabel = isResumeFailureSnapshot
              ? "恢复前失败诊断快照 · 不计模型调用"
              : providerCallStatus === "NOT_CALLED" || audit.final_status === "REUSED"
              ? "复用已保存阶段 · 未调用模型"
              : `${provider} / ${model}`;
            const transportLabel = isResumeFailureSnapshot
              ? "原失败原因和字段诊断已保留"
              : providerCallStatus === "NOT_CALLED" || audit.final_status === "REUSED"
              ? "没有 HTTP 请求"
              : `HTTP 尝试 ${attemptCount ?? "未知"} 次 · 传输重试 ${retryCount ?? "未知"} 次`;
            const previousFieldErrors = Array.isArray(audit.field_errors)
              ? audit.field_errors.flatMap((item) => {
                const field = asRecord(item);
                const path = asSafeText(field?.field_path);
                const message = presentCombatDiagnosticMessage(
                  asSafeText(field?.message),
                  asSafeText(field?.rule_code),
                );
                return path ? [{path, message}] : [];
              })
              : [];
            return <div key={`${String(audit.stage)}:${index}`}>
              <small>{providerLabel} · {audit.attempt_kind === "AI_REPAIR" ? `自动纠错 · ${generationStageLabel(String(audit.stage), run.generation_contract)}` : generationStageLabel(String(audit.stage), run.generation_contract)}：{String(audit.outcome ?? "UNKNOWN")} · {transportLabel} · HTTP 状态 {status ?? "未知"} · 输入 {input ?? "未知"} / 输出 {output ?? "未知"} tokens · finish {String(audit.finish_reason ?? "未知")}{requestId ? ` · ${requestId}` : ""}</small>
              {isResumeFailureSnapshot && <details className="combat-generation-error-snapshot">
                <summary>查看恢复前失败详情</summary>
                {asSafeText(audit.message) && <p>{asSafeText(audit.message)}</p>}
                {asSafeText(audit.automatic_repair_status) && <p>
                  自动纠错：{generationStageStatusLabel(String(audit.automatic_repair_status))}
                </p>}
                {previousFieldErrors.map((item, fieldIndex) => <p key={`${item.path}:${fieldIndex}`}>
                  <strong>{item.path}</strong> · {item.message ?? "字段未满足结构约束。"}
                </p>)}
              </details>}
            </div>;
          })}
      </div>
      {hasActionableFailure && run.error && <details className="combat-generation-error"><summary>查看阶段诊断</summary>
        <strong>{run.error.code} · {generationStageLabel(run.error.stage, run.generation_contract)}</strong>
        <p>{failureReason ?? run.error.message}</p>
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
        {run.status === "FAILED" && run.resume_available && !failureBlocksResume && modelStages.has(run.current_stage)
          && <small>{run.pipeline_version >= 4
            ? "手动恢复只重新请求当前失败阶段，并可能产生新的 Provider 用量。技能阶段允许在一次自动纠错后明确重试一次；不会重跑已成功的核心构思，也不会再自动纠错。整次任务最多 6 次。"
            : "没有自动修改技能。恢复会重新请求当前失败阶段，最多一次，并可能产生新的 Provider 用量。"}</small>}
        {run.status === "FAILED" && artifactStatus === "AVAILABLE"
          && <small>失败阶段响应已在本机加密保存。普通离线重放有 14 天有效期；历史副本不会自动删除，可手动删除。</small>}
        {run.status === "FAILED" && integratedNumericRecoveryUnavailable && artifactStatus === "AVAILABLE"
          && <small>集成数值阶段的响应已保存为加密诊断副本；当前没有兼容的离线重放或人工修复入口。重新请求该阶段会产生新的模型调用。</small>}
        {run.status === "FAILED" && artifactStatus === "NOT_SAVED"
          && <small>本次失败没有可用的离线响应副本；重新恢复失败阶段会产生一次新的 Provider 调用。</small>}
        {run.status === "FAILED" && ["EXPIRED", "DELETED", "MISSING", "UNAVAILABLE", "STORE_FAILED"].includes(artifactStatus ?? "")
          && <small>诊断副本状态：{artifactStatus}。离线重放不可用；重新恢复可能再次请求当前阶段。</small>}
        {asSafeText(run.error.details.offline_replay_status) === "FAILED"
          && <small>离线重放未能无损修复；本次没有新增模型调用。可检查字段规则，或在确认用量后重新请求当前阶段。</small>}
        {run.status === "FAILED" && run.resume_available && !failureBlocksResume && !modelStages.has(run.current_stage)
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
      {numericRepairOpen && legacyNumericRecoverySupported && <StageCRepairWorkspace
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
      {!historyOnly && !v6UnifiedRun && authoringPanel}
      {!historyOnly && diagnosisOpen && <DiagnosisRepairCenter
        run={run}
        onClose={() => setDiagnosisOpen(false)}
        selectedIssueId={focusedIssueId}
        onIssueSelected={onIssueFocus}
        onLocate={locateDiagnostic}
        onManualRepair={openManualRepair}
        onAiRepair={!v6UnifiedRun && !busy && !statusUnconfirmed && providerReady ? requestAiRepair : undefined}
        onOpenDraftRepair={openDraftRepair}
        draftFill={draftFill}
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

function isMechanicDecisionIssue(issue: CurrentDraftValidation["issues"][number]): boolean {
  return Boolean(issue.decision_status || issue.decision_id || issue.decision_constellation_id);
}

function validationIssueSkillSlot(issue: CurrentDraftValidation["issues"][number]): CombatSkillSlotV2 | null {
  if (issue.decision_skill_slot && SLOTS.some((slot) => slot.id === issue.decision_skill_slot)) {
    return issue.decision_skill_slot as CombatSkillSlotV2;
  }
  return skillSlotFromDiagnosticPath(issue.source_path ?? issue.field_path);
}

function skillSlotFromFieldPath(fieldPath: string | null | undefined): CombatSkillSlotV2 | null {
  if (!fieldPath) return null;
  return skillSlotFromDiagnosticPath(fieldPath);
}

function ProblemHandlingPanel({
  renderRepair,
  validation,
  validationLoadState,
  validationLoadMessage,
  onRetryValidation,
  run,
  numericTargets,
  currentDraft,
  focusedIssue,
  restoreScrollY,
  unresolvedMechanicSourceCount,
  needsNumeric,
  onSelectIssueGroup,
  onScrollRestored,
  onReviewIssue,
  onGenerationIssue,
  onReviewMechanics,
  onDesignMissingNumbers,
}: {
  renderRepair: (issues: DraftIssue[]) => React.ReactNode;
  validation: CurrentDraftValidation | null;
  validationLoadState: ProblemValidationLoadState;
  validationLoadMessage: string | null;
  onRetryValidation: () => void;
  run: CombatDesignerGenerationRun | null;
  numericTargets: AuthoringNumericTarget[];
  currentDraft: AuthoringDraftRecord["draft"] | null;
  focusedIssue: string | null;
  restoreScrollY: number | null;
  unresolvedMechanicSourceCount: number;
  needsNumeric: boolean;
  onSelectIssueGroup: (groupId: string) => void;
  onScrollRestored: () => void;
  onReviewIssue: (slot: CombatSkillSlotV2 | null, fieldPath: string | null) => void;
  onGenerationIssue: (slot: CombatSkillSlotV2 | null, issueId: string) => void;
  onReviewMechanics: () => void;
  onDesignMissingNumbers: (slot: CombatSkillSlotV2 | null) => void;
}) {
  const detailContentRef = useRef<HTMLDivElement>(null);
  const pagerRef = useRef<HTMLElement>(null);
  const diagnosticModel = useMemo(
    () => run ? buildRepairCenterModel(run, [], validation) : null,
    [run, validation],
  );
  const currentDraftIssues = validation?.issues ?? [];
  const currentDraftIssueGroups = groupCurrentDraftIssues(currentDraftIssues);
  const mechanismNotes = mechanismNotesForRun(run);
  const runIssues = diagnosticModel?.issues.filter((issue) => issue.scope !== "CURRENT_DRAFT") ?? [];
  const runIssueIds = new Set(runIssues.map((issue) => issue.id));
  const currentDraftDiagnostics = new Map(
    diagnosticModel?.issues
      .filter((issue) => issue.scope === "CURRENT_DRAFT")
      .flatMap((issue) => {
        const fieldPath = asSafeText(issue.technicalDetails.field_path);
        return fieldPath ? [[fieldPath, issue] as const] : [];
      }) ?? [],
  );

  const issuePath = (issue: RepairDiagnostic): string | null =>
    asSafeText(issue.target.fieldPath) ?? asSafeText(issue.technicalDetails.field_path);

  const numericTargetForIssue = (issue: CurrentDraftValidation["issues"][number]) => {
    const fieldTargetId = /^numeric\.values\.([a-z][a-z0-9_]{1,119})(?:\.|$)/.exec(issue.field_path)?.[1];
    return numericTargets.find((target) => target.key === issue.target_id
      || target.key === issue.authoring_id
      || target.key === fieldTargetId
      || (Boolean(target.saved_authoring_id && issue.authoring_id)
        && target.saved_authoring_id === issue.authoring_id))
    ?? null;
  };

  const numericLabelForIssue = (
    issue: CurrentDraftValidation["issues"][number],
    target: AuthoringNumericTarget | null,
  ): string | null => {
    if (target && currentDraft) return numericTargetReadableLabel(target, currentDraft);
    if (issue.parameter_label) return issue.parameter_label;
    const authoringId = issue.authoring_id
      ?? /^numeric\.values\.([a-z][a-z0-9_]{1,119})(?:\.|$)/.exec(issue.field_path)?.[1];
    return authoringId
      ? currentDraft?.numeric?.values.find((item) => item.authoring_id === authoringId)?.label ?? null
      : null;
  };

  const issueMessage = (
    issue: CurrentDraftValidation["issues"][number],
    target: AuthoringNumericTarget | null,
    displayLabel: string | null,
  ) => {
    let message = presentCombatDiagnosticMessage(issue.message, issue.rule_code);
    if (issue.rule_code === "NUMERIC_TARGET_DEFINITION_REQUIRED" && message.includes("Typed Skill IR")) {
      const slot = validationIssueSkillSlot(issue);
      const skillName = slot ? skillLabel(slot) : "当前";
      message = `${skillName}技能只有可读说明，尚无可复核的结构化机制来源；系统没有从说明文字推断数值目标。先审核机制，再查看可用的数值候选。`;
    }
    if (issue.rule_code === "NUMERIC_MECHANIC_COVERAGE_REQUIRED") {
      message = message
        .replace(/\bdamage\b/gi, "伤害")
        .replace(/\bresource_gain\b/gi, "资源获取")
        .replace(/\bresource_spend\b/gi, "资源消耗")
        .replace(/\bheal\b/gi, "治疗")
        .replace(/\bshield\b/gi, "护盾");
    }
    const label = displayLabel ?? (target ? currentDraft ? numericTargetReadableLabel(target, currentDraft) : target.purpose : null);
    if (!label) return message;
    const authoringId = issue.authoring_id
      ?? /^numeric\.values\.([a-z][a-z0-9_]{1,119})(?:\.|$)/.exec(issue.field_path)?.[1];
    for (const identifier of [target?.key, target?.saved_authoring_id, authoringId, issue.target_id]) {
      if (identifier) {
        message = message.replaceAll(`（${identifier}）`, "").replaceAll(identifier, label);
      }
    }
    return message;
  };

  const issueIsFocused = (issueId: string, fieldPath: string | null) =>
    focusedIssue === issueId || Boolean(fieldPath && focusedIssue === fieldPath);
  const currentDraftGroupDisplayTitle = (group: ReturnType<typeof groupCurrentDraftIssues>[number]) => {
    const firstIssue = group.issues[0];
    const decisionIssue = group.issues.find(isMechanicDecisionIssue);
    if (decisionIssue) return group.title;
    const target = numericTargetForIssue(firstIssue);
    const numericLabel = numericLabelForIssue(firstIssue, target);
    const slot = validationIssueSkillSlot(firstIssue)
      ?? (target?.skill_slot && SLOTS.some((item) => item.id === target.skill_slot)
        ? target.skill_slot as CombatSkillSlotV2
        : null);
    const authoringId = firstIssue.authoring_id
      ?? /^numeric\.values\.([a-z][a-z0-9_]{1,119})(?:\.|$)/.exec(firstIssue.field_path)?.[1];
    const isInternalLabel = Boolean(numericLabel && /^[a-z][a-z0-9_]{2,}$/.test(numericLabel));
    const constellationId = firstIssue.decision_constellation_id
      ?? target?.constellation_id
      ?? /^c([1-6])_/i.exec(authoringId ?? "")?.[1]?.replace(/^/, "C");
    const titleRule = group.title.split(" · ").at(-1) ?? group.title;

    if (numericLabel && !isInternalLabel) {
      const prefix = /^C[1-6]\s+命座/.test(numericLabel)
        ? numericLabel
        : constellationId ? `${constellationId} · ${numericLabel}`
          : slot ? `${skillLabel(slot)} · ${numericLabel}` : numericLabel;
      return `${prefix} · ${titleRule}`;
    }
    if (slot) return `${skillLabel(slot)} · ${titleRule}`;
    const summary = issueMessage(firstIssue, target, numericLabel);
    return summary.length > 92 ? `${summary.slice(0, 89)}…` : summary;
  };

  const groupedRunPages = diagnosticModel?.groups.flatMap((group) => {
    const issues = diagnosticModel.issues.filter((issue) =>
      group.issueIds.includes(issue.id) && runIssueIds.has(issue.id),
    );
    return issues.length > 0
      ? [{id: `run:${group.id}`, title: group.title, count: issues.length, group, issues}]
      : [];
  }) ?? [];
  const groupedRunIssueIds = new Set(groupedRunPages.flatMap((page) => page.issues.map((issue) => issue.id)));
  const ungroupedRunPages = runIssues
    .filter((issue) => !groupedRunIssueIds.has(issue.id))
    .map((issue) => ({
      id: `run-issue:${issue.id}`,
      title: issue.title,
      count: 1,
      issue,
    }));
  const hasNumericDraftIssue = currentDraftIssues.some((issue) =>
    issue.field_path.startsWith("numeric.") || issue.rule_code.startsWith("NUMERIC_"),
  );
  const problemPages = [
    ...currentDraftIssueGroups.map((group) => ({
      id: `draft:${group.id}`,
      title: currentDraftGroupDisplayTitle(group),
      count: group.issues.length,
      section: "当前 Draft",
    })),
    ...groupedRunPages.map((page) => ({
      id: page.id,
      title: page.title,
      count: page.count,
      section: "生成任务",
    })),
    ...ungroupedRunPages.map((page) => ({
      id: page.id,
      title: page.title,
      count: page.count,
      section: "生成任务",
    })),
    ...(unresolvedMechanicSourceCount > 0
      ? [{id: "workflow:mechanics", title: "待审核的机制来源", count: unresolvedMechanicSourceCount, section: "审核任务"}]
      : []),
    ...(needsNumeric && !hasNumericDraftIssue
      ? [{id: "workflow:numeric", title: "待设计的技能数值", count: 1, section: "审核任务"}]
      : []),
  ];
  const focusedDraftDiagnostic = diagnosticModel?.issues.find(issue =>
    issue.scope === "CURRENT_DRAFT" && issue.id === focusedIssue,
  );
  const focusedDraftIssue = focusedDraftDiagnostic && currentDraftIssues.find(issue =>
    issue.field_path === focusedDraftDiagnostic.technicalDetails.field_path
    && issue.rule_code === focusedDraftDiagnostic.technicalDetails.rule_code,
  );
  const matchingDraftGroup = focusedIssue
    ? currentDraftIssueGroups.find((group) => group.issues.some((issue) =>
      issue === focusedDraftIssue || issue.field_path === focusedIssue || issue.source_path === focusedIssue,
    ))
    : undefined;
  const matchingRunGroup = focusedIssue
    ? groupedRunPages.find((page) => page.issues.some((issue) =>
      issue.id === focusedIssue || issuePath(issue) === focusedIssue,
    ))
    : undefined;
  const matchingUngroupedRunPage = focusedIssue
    ? ungroupedRunPages.find((page) =>
      page.issue.id === focusedIssue || issuePath(page.issue) === focusedIssue,
    )
    : undefined;
  const focusPage = focusedIssue
    ? problemPages.find((page) => page.id === focusedIssue)
      ?? problemPages.find((page) => page.id === `draft:${matchingDraftGroup?.id}`)
      ?? problemPages.find((page) => page.id === matchingRunGroup?.id)
      ?? problemPages.find((page) => page.id === matchingUngroupedRunPage?.id)
    : null;
  const pageSelectionReady = validationLoadState === "READY" || validationLoadState === "NOT_REQUIRED";
  const selectedPageId = pageSelectionReady
    ? focusPage?.id ?? problemPages[0]?.id ?? null
    : null;
  const selectedPageIndex = problemPages.findIndex((page) => page.id === selectedPageId);
  const selectedPage = problemPages[selectedPageIndex] ?? null;
  useLayoutEffect(() => {
    const content = detailContentRef.current;
    const pager = pagerRef.current;
    if (!content) return;
    if (!pageSelectionReady || !selectedPage || !pager) {
      content.style.maxHeight = "";
      return;
    }

    let measurementFrame: number | null = null;
    let previousGeometry: {contentTop: number; pagerTop: number} | null = null;
    let stableFrames = 0;
    // One synchronous bound plus at most four paint-frame rechecks lets sticky
    // positioning settle without leaving a continuous measurement loop.
    const maxMeasurementFrames = 4;
    let measurementFramesRemaining = 0;
    const measureUntilStable = () => {
      measurementFrame = null;
      if (!content.isConnected || !pager.isConnected) return;

      const contentTop = content.getBoundingClientRect().top;
      const pagerBox = pager.getBoundingClientRect();
      const pagerTop = getComputedStyle(pager).position === "sticky"
        ? Math.min(pagerBox.top, window.innerHeight - pagerBox.height)
        : pagerBox.top;
      const availableHeight = Math.max(0, pagerTop - contentTop);
      const maxHeight = `${availableHeight}px`;
      const maxHeightChanged = content.style.maxHeight !== maxHeight;
      if (maxHeightChanged) content.style.maxHeight = maxHeight;

      const geometryStable = previousGeometry !== null
        && Math.abs(previousGeometry.contentTop - contentTop) < 0.5
        && Math.abs(previousGeometry.pagerTop - pagerTop) < 0.5
        && !maxHeightChanged;
      stableFrames = geometryStable ? stableFrames + 1 : 0;
      previousGeometry = {contentTop, pagerTop};

      // Sticky positioning can settle after the first layout pass. Continue
      // for a few stable frames so the content bound uses the final pager top.
      if (stableFrames < 2 && measurementFramesRemaining > 0) {
        measurementFramesRemaining -= 1;
        measurementFrame = window.requestAnimationFrame(measureUntilStable);
      }
    };
    const scheduleMeasurement = () => {
      if (measurementFrame !== null) return;
      previousGeometry = null;
      stableFrames = 0;
      measurementFramesRemaining = maxMeasurementFrames;
      measurementFrame = window.requestAnimationFrame(measureUntilStable);
    };

    const resizeObserver = new ResizeObserver(scheduleMeasurement);
    resizeObserver.observe(content);
    resizeObserver.observe(pager);
    window.addEventListener("resize", scheduleMeasurement);
    window.addEventListener("scroll", scheduleMeasurement, {passive: true});
    // Set the first bound during layout so READY content cannot paint under the footer.
    measurementFramesRemaining = maxMeasurementFrames;
    measureUntilStable();

    return () => {
      if (measurementFrame !== null) window.cancelAnimationFrame(measurementFrame);
      resizeObserver.disconnect();
      window.removeEventListener("resize", scheduleMeasurement);
      window.removeEventListener("scroll", scheduleMeasurement);
      content.style.maxHeight = "";
    };
  }, [pageSelectionReady, selectedPageId]);
  const selectedDraftGroup = currentDraftIssueGroups.find((group) => selectedPageId === `draft:${group.id}`);
  const selectedDraftIssue = focusedDraftIssue ?? selectedDraftGroup?.issues[0] ?? null;
  const repairIssues = selectedDraftGroup?.issues ?? [];
  const selectedDraftSlot = selectedDraftIssue ? validationIssueSkillSlot(selectedDraftIssue) : null;
  const selectedDraftPath = selectedDraftGroup?.issues.find(isMechanicDecisionIssue)?.source_path
    ?? selectedDraftIssue?.source_path
    ?? selectedDraftIssue?.field_path
    ?? null;
  const selectedDraftHasNumericIssue = Boolean(selectedDraftGroup?.issues.some((issue) =>
    issue.field_path.startsWith("numeric.") || issue.rule_code.startsWith("NUMERIC_"),
  ));
  const selectedRunIssue = groupedRunPages.find((page) => page.id === selectedPageId)?.issues[0]
    ?? ungroupedRunPages.find((page) => page.id === selectedPageId)?.issue
    ?? null;
  const selectedRunPath = selectedRunIssue ? issuePath(selectedRunIssue) : null;
  const selectedRunSlot = selectedRunIssue
    ? selectedRunIssue.target.slot ?? skillSlotFromFieldPath(selectedRunPath)
    : null;
  const selectedRunIsGenerationIssue = selectedRunIssue
    ? selectedRunIssue.target.source === "stage_b" || selectedRunIssue.target.source === "stage_c" || selectedRunIssue.target.source === "task"
    : false;
  const selectPageOffset = (offset: number) => {
    const nextPage = problemPages[selectedPageIndex + offset];
    if (nextPage) onSelectIssueGroup(nextPage.id);
  };

  useEffect(() => {
    const runDiagnosticsReady = Boolean(run && run.status !== "QUEUED" && run.status !== "RUNNING");
    const requestedDraftId = new URLSearchParams(window.location.search).get("draft_id");
    if (
      restoreScrollY === null
      || validationLoadState === "LOADING"
      || (requestedDraftId !== null && (!currentDraft || !validation))
      || (!currentDraft && !runDiagnosticsReady)
    ) return;
    let secondFrame: number | null = null;
    let restoreTimer: number | null = null;
    const firstFrame = window.requestAnimationFrame(() => {
      secondFrame = window.requestAnimationFrame(() => {
        restoreTimer = window.setTimeout(() => {
          const maxScrollY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
          window.scrollTo({top: Math.min(restoreScrollY, maxScrollY)});
          onScrollRestored();
        }, 50);
      });
    });
    return () => {
      window.cancelAnimationFrame(firstFrame);
      if (secondFrame !== null) window.cancelAnimationFrame(secondFrame);
      if (restoreTimer !== null) window.clearTimeout(restoreTimer);
    };
  }, [currentDraft, onScrollRestored, restoreScrollY, run, selectedPageId, validation, validationLoadState]);

  return <section className="combat-problem-view" aria-label="问题处理" data-testid="combat-problem-view">
    <header className="combat-module-section-heading">
      <div>
        <p className="section-label">Evaluation Layer · 当前诊断</p>
        <h2>问题处理</h2>
        <p>按根因逐组查看。未通过校验、已审核和 Runtime 已验证是不同状态。</p>
      </div>
    </header>
    {pageSelectionReady && renderRepair(focusedDraftIssue
      ? [focusedDraftIssue, ...repairIssues.filter(issue => issue !== focusedDraftIssue)]
      : repairIssues)}
    {mechanismNotes.length > 0 && <details className="problem-mechanism-notes">
      <summary>机制说明与模拟边界 · {mechanismNotes.length} 条，不计入待修复问题</summary>
      <ul>{mechanismNotes.map(note => <li key={note}>{note}</li>)}</ul>
    </details>}

    <div
      className="combat-problem-workspace"
      data-testid="combat-problem-workspace"
      aria-busy={validationLoadState === "LOADING"}
    >
      <nav className="combat-problem-categories" aria-label="问题分类" data-testid="combat-problem-categories">
        {validationLoadState === "LOADING" && <div className="combat-problem-loading-nav" aria-hidden="true">
          <span className="combat-problem-loading-bar combat-problem-loading-bar-heading" />
          {Array.from({length: 5}, (_, index) => <span className="combat-problem-loading-bar" key={index} />)}
        </div>}
        {validationLoadState === "FAILED" && <p className="combat-problem-load-nav-error" role="alert">Draft 诊断读取失败</p>}
        {pageSelectionReady && (["当前 Draft", "生成任务", "审核任务"] as const).map((section) => {
          const pages = problemPages.filter((page) => page.section === section);
          if (pages.length === 0) return null;
          return <section className="combat-problem-category-section" key={section}>
            <h3>{section}<span>{pages.reduce((total, page) => total + page.count, 0)}</span></h3>
            {pages.map((page) => <button
              className="combat-problem-category"
              type="button"
              key={page.id}
              data-testid="combat-problem-category"
              data-group-id={page.id}
              aria-current={page.id === selectedPageId ? "page" : undefined}
              onClick={() => onSelectIssueGroup(page.id)}
            >
              <span>{page.title}</span><small>{page.count}</small>
            </button>)}
          </section>;
        })}
      </nav>

      <main className="combat-problem-detail" data-testid="combat-problem-detail">
        <div ref={detailContentRef} className="combat-problem-detail-content" data-testid="combat-problem-detail-content">
        {validationLoadState === "LOADING" && <section
          className="combat-problem-loading-state"
          role="status"
          aria-live="polite"
          data-testid="combat-problem-loading"
        >
          <h3>正在读取当前 Draft 诊断</h3>
          <p>问题分类和焦点会在这份草稿的校验结果到齐后显示。</p>
          <span className="combat-problem-loading-bar combat-problem-loading-bar-wide" aria-hidden="true" />
          <span className="combat-problem-loading-bar combat-problem-loading-bar-medium" aria-hidden="true" />
          <span className="combat-problem-loading-bar combat-problem-loading-bar-short" aria-hidden="true" />
        </section>}
        {validationLoadState === "FAILED" && <section
          className="combat-problem-load-error"
          role="alert"
          data-testid="combat-problem-load-error"
        >
          <h3>未能读取当前 Draft 诊断</h3>
          <p>{validationLoadMessage ?? "当前校验结果不可用；问题分类尚未刷新。"}</p>
          <button className="button-primary" type="button" onClick={onRetryValidation}>重试读取当前 Draft</button>
        </section>}
        {pageSelectionReady && <>
        <p className="combat-problem-shared-guidance">
          当前仅显示选中的问题组。原始校验内容保留在折叠详情中；没有已生成候选时，未知值会保持未知。AI 操作需由用户主动确认；草稿保存不代表定稿、Runtime 验证或 Canon 发布。
        </p>
        {currentDraftIssues.length > 0 && <section className="combat-problem-section" aria-label="当前草稿校验问题">
      <header><h3>当前 Draft 校验 · revision {validation?.revision}</h3><span>{currentDraftIssues.length} 项 · {currentDraftIssueGroups.length} 组根因</span></header>
      {currentDraftIssueGroups.filter((group) => selectedPageId === `draft:${group.id}`).map((group) => {
        const firstIssue = group.issues[0];
        const decisionIssue = group.issues.find(isMechanicDecisionIssue);
        const target = numericTargetForIssue(decisionIssue ?? firstIssue);
        const numericLabel = numericLabelForIssue(decisionIssue ?? firstIssue, target);
        const slot = validationIssueSkillSlot(decisionIssue ?? firstIssue)
          ?? (target?.skill_slot && SLOTS.some((item) => item.id === target.skill_slot)
            ? target.skill_slot as CombatSkillSlotV2
            : null);
        const diagnostic = currentDraftDiagnostics.get(firstIssue.field_path);
        const decisionScope = decisionIssue?.decision_constellation_id
          ? `${decisionIssue.decision_constellation_id} 命座`
          : target?.constellation_id
            ? `${target.constellation_id} 命座`
          : slot ? `${skillLabel(slot)}技能` : "关联机制";
        const groupTitle = currentDraftGroupDisplayTitle(group);
        const issueSummary = decisionIssue
          ? decisionIssue.message
          : [...new Set(group.issues.map((issue) => issueMessage(issue, target, numericLabelForIssue(issue, numericTargetForIssue(issue)))))].join("；");
        const isContractInvalid = firstIssue.rule_code === "TYPED_MECHANIC_CONTRACT_INVALID";
        const isReceiptContractIssue = isContractInvalid && (
          issueSummary.includes("receipt_ref")
          || issueSummary.includes("dynamic_resource_scaling_v1")
          || issueSummary.includes("ALL_AVAILABLE")
        );
        const validationBasis = decisionIssue
          ? null
          : isReceiptContractIssue
            ? "该动作使用了动态消耗收据（receipt_ref / ALL_AVAILABLE），但当前草稿没有启用 dynamic_resource_scaling_v1 规则程序。"
            : isContractInvalid
              ? "该技能的结构化机制动作与当前契约规则存在冲突。"
              : diagnostic?.possibleCause ?? "此项来自当前 Authoring Draft Validator；系统没有进一步的来源证据。";
        const groupActionIssue = decisionIssue ?? firstIssue;
        const groupActionPath = groupActionIssue.source_path ?? groupActionIssue.field_path;
        const decisionConstellationId = decisionIssue?.decision_constellation_id ?? target?.constellation_id;
        const primaryActionLabel = decisionIssue
          ? decisionConstellationId
            ? `查看 ${decisionConstellationId} 机制来源`
            : slot ? `查看 ${skillLabel(slot)} 机制来源` : "查看关联机制来源"
          : slot
            ? `前往 ${skillLabel(slot)} 修复`
            : target && currentDraft
              ? `查看 ${numericTargetReadableLabel(target, currentDraft)} 数值目标`
              : null;
        const suggestedActions = decisionIssue
          ? [`查看${decisionScope}效果与对应历史审核记录`, decisionIssue.decision_status === "SOURCE_MISMATCH"
            ? "来源指纹已变化；旧决定不会自动沿用，需要人工重新审核"
            : decisionIssue.decision_status === "REJECTED" || decisionIssue.decision_status === "SUPERSEDED"
              ? "现有决定不能恢复为有效来源；请重新审核对应机制"
              : "核对已批准决定、来源字段与当前机制是否匹配"]
          : isReceiptContractIssue
            ? ["点击下方按钮打开该技能的「专业详情 → 机制动作」", "在「消耗策略」切换为「固定消耗（清除收据）」并保存（零调用）；或点「AI 补全结构化字段」重生成合规动作（需确认模型调用）"]
          : isContractInvalid
            ? ["点击下方按钮打开该技能的「专业详情 → 机制动作」", "修正冲突字段并保存，或点「AI 补全结构化字段」重新生成"]
          : numericLabel
            ? [`查看${numericLabel ?? "关联数值目标"}及所属机制`, "如没有可信数值依据，进入 V6 联合流程生成候选并审核；确认前不会写入 Draft"]
          : target
            ? [`查看${numericLabel ?? "关联数值目标"}及所属机制`, "如没有可信数值依据，进入 V6 联合流程生成候选并审核；确认前不会写入 Draft"]
            : diagnostic?.suggestedActions ?? ["返回方案审核并定位对应技能或数值目标", "查看专业详情确认缺失信息后再决定修改"];
        return <section className="combat-problem-group combat-current-draft-problem-group" key={group.id} data-testid="combat-current-draft-problem-group" data-group-id={group.id}>
          <header>
            <div>
              <h4>{groupTitle} <span>{group.issues.length} 项</span></h4>
              <p>{issueSummary}</p>
              {validationBasis && <p>可能原因：{validationBasis}</p>}
            </div>
          </header>
          <p className="combat-problem-repair-guidance"><strong>可执行操作：</strong>{suggestedActions.join("；")}</p>
          {primaryActionLabel && <div className="combat-problem-primary-actions">
            <button
              className={decisionIssue ? "button-primary" : "button-secondary"}
              type="button"
              data-testid="combat-problem-primary-action"
              onClick={() => onReviewIssue(slot, groupActionPath)}
            >{primaryActionLabel}</button>
          </div>}
          <details>
            <summary>查看 {group.issues.length} 条原始校验诊断</summary>
            {group.issues.map((issue) => {
              const issueSlot = validationIssueSkillSlot(issue);
              const issuePath = issue.source_path ?? issue.field_path;
              const focused = issueIsFocused(issue.field_path, issue.field_path);
              return <article className="combat-problem-item" key={`${issue.field_path}:${issue.rule_code}`} data-focused={focused} data-issue-path={issue.field_path}>
                <div>
                  <strong>{issue.message}</strong>
                  <small>{issue.rule_code} · {issue.field_path}</small>
                </div>
                <button className="button-secondary" type="button" onClick={() => onReviewIssue(issueSlot, issuePath)}>
                  {isMechanicDecisionIssue(issue)
                    ? `查看${issue.decision_constellation_id ?? (issueSlot ? skillLabel(issueSlot) : "关联")}机制来源`
                    : "定位此项"}
                </button>
              </article>;
            })}
          </details>
        </section>;
      })}
    </section>}

    {groupedRunPages.filter((page) => page.id === selectedPageId).map(({id, group, issues}) => <section className="combat-problem-section" aria-label="生成任务诊断" key={id} data-testid="combat-selected-run-problem-group">
      <header><h3>{group.title}</h3><span>{issues.length} 项 · 任务 {run?.status ?? "状态未知"}</span></header>
      <p>{group.summary}</p>
      {issues.map((issue) => {
        const path = issuePath(issue);
        const slot = issue.target.slot ?? skillSlotFromFieldPath(path);
        const focused = issueIsFocused(issue.id, path);
        const generationIssue = issue.target.source === "stage_b" || issue.target.source === "stage_c" || issue.target.source === "task";
        return <article className="combat-problem-item" key={issue.id} data-focused={focused} data-issue-id={issue.id}>
          <div>
            <strong>{issue.scope !== "MECHANISM_GAP" && (slot ? `${skillLabel(slot)} · ` : "任务诊断 · ")}{issue.title}</strong>
            <p>{issue.explanation}</p>
            <p><strong>系统建议：</strong>{issue.suggestedActions.join("；")}</p>
            <details>
              <summary>查看原始诊断与来源证据</summary>
              <p>可能原因：{issue.possibleCause}</p>
              <p>对 Draft 的影响：{issue.draftImpact}</p>
              <pre>{JSON.stringify({target: issue.target, technicalDetails: issue.technicalDetails}, null, 2)}</pre>
            </details>
          </div>
          {issue.scope === "MECHANISM_GAP" ? (slot && <button className="button-secondary" type="button"
            onClick={() => onReviewIssue(slot, path)}>查看关联技能</button>) :
          <button className="button-secondary" type="button" onClick={() => generationIssue
            ? onGenerationIssue(slot, issue.id)
            : onReviewIssue(slot, path)}>
            {generationIssue ? "打开生成任务诊断" : "返回技能编辑并定位"}
          </button>}
        </article>;
      })}
    </section>)}

    {ungroupedRunPages.filter((page) => page.id === selectedPageId).map(({id, issue}) => {
      const path = issuePath(issue);
      const slot = issue.target.slot ?? skillSlotFromFieldPath(path);
      return <section className="combat-problem-section" aria-label="生成任务诊断" key={id} data-testid="combat-selected-run-problem-group">
        <header><h3>{slot ? `${skillLabel(slot)} · ` : "任务诊断 · "}{issue.title}</h3><span>1 项</span></header>
        <p>{issue.explanation}</p>
        <p><strong>系统建议：</strong>{issue.suggestedActions.join("；")}</p>
        <details><summary>查看原始诊断与来源证据</summary><pre>{JSON.stringify({target: issue.target, technicalDetails: issue.technicalDetails}, null, 2)}</pre></details>
        <button className="button-secondary" type="button" onClick={() => onGenerationIssue(slot, issue.id)}>打开生成任务诊断</button>
      </section>;
    })}

    {selectedPageId === "workflow:mechanics" && <section className="combat-problem-group" data-testid="combat-selected-workflow-problem">
      <h3>还有 {unresolvedMechanicSourceCount} 个机制来源待审核</h3>
      <p>来源信息需要结合当前技能文本和已保存证据审核。系统不会根据匿名序号或缺失字段自动推断正式机制。</p>
    </section>}
    {selectedPageId === "workflow:numeric" && <section className="combat-problem-group" data-testid="combat-selected-workflow-problem">
      <h3>技能数值仍有待设计或校准内容</h3>
      <p>当前没有可恢复的确定值；未知值保持未填写，不使用占位数字解除校验。</p>
    </section>}
        {!selectedPage && <p className="combat-problem-empty" role="status">当前没有待处理问题。Runtime 验证与 Canon 发布仍是独立状态。</p>}
        </>}
        </div>

        {pageSelectionReady && selectedPage && <footer ref={pagerRef} className="combat-problem-pager" data-testid="combat-problem-pager" aria-label="问题组导航">
          <button className="button-secondary" type="button" disabled={selectedPageIndex <= 0} onClick={() => selectPageOffset(-1)}>上一组</button>
          <span aria-live="polite">第 {selectedPageIndex + 1} / {problemPages.length} 组 · {selectedPage.title}</span>
          {selectedDraftIssue && <button className="button-secondary" type="button" onClick={() => onReviewIssue(selectedDraftSlot, selectedDraftPath)}>打开当前问题</button>}
          {selectedDraftIssue && selectedDraftHasNumericIssue && <button className="button-primary" type="button" onClick={() => onDesignMissingNumbers(selectedDraftSlot)}>让 AI 设计缺失数值</button>}
          {selectedRunIssue && <button className="button-secondary" type="button" onClick={() => selectedRunIsGenerationIssue
            ? onGenerationIssue(selectedRunSlot, selectedRunIssue.id)
            : onReviewIssue(selectedRunSlot, selectedRunPath)}>打开当前问题</button>}
          {selectedPageId === "workflow:mechanics" && <button className="button-primary" type="button" onClick={onReviewMechanics}>审核机制来源</button>}
          {selectedPageId === "workflow:numeric" && <button className="button-primary" type="button" onClick={() => onDesignMissingNumbers(null)}>让 AI 设计缺失数值</button>}
          <button className="button-secondary" type="button" disabled={selectedPageIndex < 0 || selectedPageIndex >= problemPages.length - 1} onClick={() => selectPageOffset(1)}>下一组</button>
        </footer>}
      </main>
      </div>
  </section>;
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

const CREATIVE_BRIEF_STORAGE_READ_FAILED = "\u0000CREATIVE_BRIEF_STORAGE_READ_FAILED";

function readCreativeBriefStorageSnapshot(key: string | null): string | null {
  if (!key) return null;
  try {
    return window.localStorage.getItem(key);
  } catch {
    return CREATIVE_BRIEF_STORAGE_READ_FAILED;
  }
}

function subscribeToCreativeBriefStorage(key: string | null, onStoreChange: () => void): () => void {
  if (!key) return () => {};
  const handleStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === key) onStoreChange();
  };
  window.addEventListener("storage", handleStorage);
  return () => window.removeEventListener("storage", handleStorage);
}

function authoringDraftCreativeBriefStorageKey(characterId: string, draftId: string): string {
  return `${creativeBriefStorageKey(characterId)}:draft:${draftId}`;
}

const LEGACY_DRAFT_NAMES_KEY_PREFIX = "combat-designer-draft-names:";

function legacyAuthoringDraftNamesSnapshot(characterId: string): string {
  if (!characterId) return "{}";
  try {
    return window.localStorage.getItem(`${LEGACY_DRAFT_NAMES_KEY_PREFIX}${characterId}`) ?? "{}";
  } catch {
    return "{}";
  }
}

function parseLegacyAuthoringDraftNames(snapshot: string): Record<string, string> {
  try {
    const parsed = asRecord(JSON.parse(snapshot));
    if (!parsed) return {};
    return Object.fromEntries(Object.entries(parsed).filter((entry): entry is [string, string] =>
      typeof entry[1] === "string" && entry[1].trim().length > 0));
  } catch {
    return {};
  }
}

function subscribeToLegacyAuthoringDraftNames(onStoreChange: () => void): () => void {
  const handleStorage = (event: StorageEvent) => {
    if (event.key === null || event.key.startsWith(LEGACY_DRAFT_NAMES_KEY_PREFIX)) onStoreChange();
  };
  window.addEventListener("storage", handleStorage);
  return () => window.removeEventListener("storage", handleStorage);
}

function authoringDraftDisplayName(item: CombatAuthoringDraftListItem, legacyNames: Record<string, string>): string {
  if (item.display_name?.trim()) return item.display_name.trim();
  if (legacyNames[item.draft_id]?.trim()) return legacyNames[item.draft_id].trim();
  const createdAt = new Date(item.created_at);
  const date = Number.isNaN(createdAt.valueOf())
    ? item.draft_id.slice(-6)
    : createdAt.toLocaleString("zh-CN", {month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"});
  return `${item.character_name || "角色"} · 方案 · ${date}`;
}

function replaceCombatRunQuery(runId: string): void {
  const url = new URL(window.location.href);
  url.searchParams.set("run_id", runId);
  if (url.hash === "#generation-failure" || url.hash === "#regenerate-skill-kit") url.hash = "";
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

function designFirstEditStorageKey(run: CombatDesignerGenerationRun): string {
  // An edit made before a revision in another tab must never replace its newer proposal.
  return `combat-designer-design-first-edit:${run.run_id}:${run.revision}`;
}

function clearDesignFirstEdit(run: CombatDesignerGenerationRun) {
  window.localStorage.removeItem(designFirstEditStorageKey(run));
  window.localStorage.removeItem(`combat-designer-design-first-edit:${run.run_id}`);
}

function captureDesignFirstSelection() {
  const selected = new URLSearchParams(window.location.search);
  return () => {
    const current = new URLSearchParams(window.location.search);
    return ["character_id", "draft_id", "run_id"].every((key) => selected.get(key) === current.get(key));
  };
}

export function CombatDesigner() {
  const generationTasks = useGenerationTasks();
  const {
    submitSkillRun,
    trackSkillRun,
    ensureSkillRun,
    getSkillTask,
    getLatestSkillTaskForCharacter,
    getSkillRun,
    waitForSkillRun,
    cancelSkillRun,
    updateTrackedSkillRun,
  } = generationTasks;
  const [roster, setRoster] = useState<CombatDesignerRosterResponse | null>(null);
  const [rosterLoadStatus, setRosterLoadStatus] = useState<"loading" | "loaded" | "error">("loading");
  const [rosterLoadError, setRosterLoadError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<CombatSkillKitDraftRecord[]>([]);
  const [authoringDrafts, setAuthoringDrafts] = useState<CombatAuthoringDraftListItem[]>([]);
  const [authoringDraftListStatus, setAuthoringDraftListStatus] = useState<"loading" | "loaded" | "error">("loading");
  const [authoringDraftListError, setAuthoringDraftListError] = useState<string | null>(null);
  const [selectedAuthoringDraftId, setSelectedAuthoringDraftId] = useState("");
  const [renamingAuthoringDraftId, setRenamingAuthoringDraftId] = useState("");
  const [authoringDraftNameInput, setAuthoringDraftNameInput] = useState("");
  const [draftLoadFailure, setDraftLoadFailure] = useState<DraftLoadFailure | null>(null);
  const [staleRememberedDraft, setStaleRememberedDraft] = useState<{
    characterId: string;
    selection: SavedDraftSelection;
  } | null>(null);
  const [directAuthoringDraft, setDirectAuthoringDraft] = useState<AuthoringDraftRecord | null>(null);
  const [persistedV6Candidate, setPersistedV6Candidate] = useState<CombatDesignerGenerationRun | null>(null);
  const [candidateDiscoveryError, setCandidateDiscoveryError] = useState<string | null>(null);
  const [candidateLookup, setCandidateLookup] = useState<{key: string | null; status: CandidateLookupStatus}>({key: null, status: "idle"});
  const [savedAuthoringEditorDirtyKey, setSavedAuthoringEditorDirtyKey] = useState<string | null>(null);
  const [unsavedDialogOpen, setUnsavedDialogOpen] = useState(false);
  const [unsavedDialogSaving, setUnsavedDialogSaving] = useState(false);
  const [deleteDraftTarget, setDeleteDraftTarget] = useState<{draftId: string; characterId: string; revision: number; displayName: string} | null>(null);
  const [selectedCharacterId, setSelectedCharacterId] = useState("");
  const legacyDraftNamesSnapshot = useSyncExternalStore(
    subscribeToLegacyAuthoringDraftNames,
    useCallback(() => legacyAuthoringDraftNamesSnapshot(selectedCharacterId), [selectedCharacterId]),
    () => "{}",
  );
  const legacyAuthoringDraftNames = useMemo(
    () => parseLegacyAuthoringDraftNames(legacyDraftNamesSnapshot),
    [legacyDraftNamesSnapshot],
  );
  const [designFirstHistoryResult, setDesignFirstHistoryResult] = useState<{
    characterId: string;
    runs: Awaited<ReturnType<typeof apiClient.listCombatDesignFirstHistory>>["runs"];
    status: "loaded" | "error";
  } | null>(null);
  const designFirstHistory = designFirstHistoryResult?.characterId === selectedCharacterId
    ? designFirstHistoryResult.runs
    : [];
  const designFirstHistoryStatus = !selectedCharacterId
    ? "idle"
    : designFirstHistoryResult?.characterId === selectedCharacterId
      ? designFirstHistoryResult.status
      : "loading";
  const [characterContext, setCharacterContext] = useState<Record<string, unknown>>({});
  const [creativeContextStatus, setCreativeContextStatus] = useState<CharacterCreativeContextStatus | null>(null);
  const [kit, setKit] = useState<CombatSkillKitV2 | null>(null);
  const [baselineKit, setBaselineKit] = useState<CombatSkillKitV2 | null>(null);
  const [draftRecord, setDraftRecord] = useState<CombatSkillKitDraftRecord | null>(null);
  const [activePanel, setActivePanel] = useState<Panel>("kit");
  const [activeSkill, setActiveSkill] = useState<CombatSkillSlotV2>("basic_attack");
  const [moduleRoute, setModuleRoute] = useState<CombatDesignerModuleRoute>(() => parseCombatDesignerModuleRoute(""));
  const [selectedV6RunId, setSelectedV6RunId] = useState<string | null>(null);
  const [pendingProblemScrollY, setPendingProblemScrollY] = useState<number | null>(null);
  const [legacyCombinedMode, setLegacyCombinedMode] = useState(false);
  const [minimalSidebarOpen, setMinimalSidebarOpen] = useState(false);
  const moduleRouteRef = useRef(moduleRoute);
  useLayoutEffect(() => {
    moduleRouteRef.current = moduleRoute;
  }, [moduleRoute]);
  useEffect(() => {
    if (!selectedCharacterId) return;

    let active = true;
    void apiClient.listCombatDesignFirstHistory(selectedCharacterId).then((runs) => {
      if (!active) return;
      setDesignFirstHistoryResult({characterId: selectedCharacterId, runs: runs.runs, status: "loaded"});
    }).catch(() => {
      if (!active) return;
      setDesignFirstHistoryResult({characterId: selectedCharacterId, runs: [], status: "error"});
    });
    return () => { active = false; };
  }, [selectedCharacterId]);
  const replaceCombatContextQuery = useCallback((
    characterId: string | null,
    draftId: string | null,
    runId?: string | null,
  ) => {
    const url = new URL(window.location.href);
    const scopeChanged = url.searchParams.get("character_id") !== characterId
      || url.searchParams.get("draft_id") !== draftId;
    if (characterId) url.searchParams.set("character_id", characterId);
    else url.searchParams.delete("character_id");
    if (draftId) url.searchParams.set("draft_id", draftId);
    else url.searchParams.delete("draft_id");
    if (runId !== undefined) {
      if (runId) url.searchParams.set("run_id", runId);
      else url.searchParams.delete("run_id");
    } else if (scopeChanged) {
      url.searchParams.delete("run_id");
    }
    if (scopeChanged) url.searchParams.delete("intent");
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);

    if (scopeChanged) {
      const nextRoute = parseCombatDesignerModuleRoute(url.search);
      moduleRouteRef.current = nextRoute;
      setModuleRoute(nextRoute);
    }
  }, []);
  const autoReviewRunRef = useRef<string | null>(null);
  const fullKitSubmitting = useRef(false);
  const autoDesignFirstRestoreScopeRef = useRef("");
  const autoDesignFirstRestoreRunRef = useRef("");
  const historicalRunLoadOperationRef = useRef(0);
  const activateV6Run = useCallback((runId: string) => {
    setSelectedV6RunId(runId);
    replaceCombatRunQuery(runId);
  }, []);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [aiFailure, setAiFailure] = useState<ApiClientError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [evaluation, setEvaluation] = useState<CombatSkillKitEvaluation | null>(null);
  const [aiResult, setAiResult] = useState<CombatSkillKitAiResult | null>(null);
  const [pendingAiResult, setPendingAiResult] = useState<CombatSkillKitAiResult | null>(null);
  const [pendingAiGenerationRunId, setPendingAiGenerationRunId] = useState<string | null>(null);
  const [legacyReviewKey, setLegacyReviewKey] = useState("legacy:restored");
  const legacyReviewNavigation = useAIReviewNavigation(kit?.character_id ?? "no-combat-character");
  const {rootRef: legacyReviewRootRef, feedback: legacyReviewFeedback} = legacyReviewNavigation;
  const [pendingAiScope, setPendingAiScope] = useState<string | null>(null);
  const [pendingAiBaseKit, setPendingAiBaseKit] = useState<CombatSkillKitV2 | null>(null);
  const [pendingAiBaseKitSource, setPendingAiBaseKitSource] = useState<GenerationReviewBaselineSource | null>(null);
  const [compareOpen, setCompareOpen] = useState(false);
  const [generationRun, setGenerationRun] = useState<CombatDesignerGenerationRun | null>(null);
  const replayInFlight = useRef(false);
  const [designFirstSourceRunId, setDesignFirstSourceRunId] = useState("");
  const [ignoredPlanKey, setIgnoredPlanKey] = useState<string | null>(null);
  const [designFirstScopeSelection, setDesignFirstScopeSelection] = useState<{
    characterId: string;
    scope: CombatDesignFirstDeliverableScope;
  } | null>(null);
  const [designFirstMarkdown, setDesignFirstMarkdown] = useState("");
  const [designFirstSourceMode, setDesignFirstSourceMode] = useState(false);
  const [designFirstRejectionFeedback, setDesignFirstRejectionFeedback] = useState("");
  const [designFirstRevisionFeedback, setDesignFirstRevisionFeedback] = useState("");
  const [designFirstRevising, setDesignFirstRevising] = useState(false);
  const [authoringWorkflow, setAuthoringWorkflow] = useState<AuthoringWorkflowSnapshot | null>(null);
  const [guidedCompletionRequest, setGuidedCompletionRequest] = useState<GuidedCompletionRequest | null>(null);
  const [mechanicRecoveryRequest, setMechanicRecoveryRequest] = useState<MechanicRecoveryRequest | null>(null);
  const [guidedProgress, setGuidedProgress] = useState<GuidedCompletionProgress | null>(null);
  const [guidedCancelSignal, setGuidedCancelSignal] = useState(0);
  const [aiBrief, setAiBrief] = useState("");
  const [briefSaveState, setBriefSaveState] = useState<"saved" | "local" | "saving" | "failed">("saved");
  const [briefSaveBaseline, setBriefSaveBaseline] = useState("");
  const [briefStorageFailed, setBriefStorageFailed] = useState(false);
  const [briefLengthError, setBriefLengthError] = useState<string | null>(null);
  const [aiScope, setAiScope] = useState("all");
  const [authoringBridgeSlots, setAuthoringBridgeSlots] = useState<string[]>([]);
  const [continueScope, setContinueScope] = useState("");
  const [aiMode, setAiMode] = useState<AiCreationMode>("full");
  const [saveState, setSaveState] = useState<"idle" | "saving" | "failed" | "conflict">("idle");
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [pdfExportOpen, setPdfExportOpen] = useState(false);
  const [providerSettings, setProviderSettings] = useState<LLMProviderSettingsResponse | null>(null);
  const [providerSettingsError, setProviderSettingsError] = useState<string | null>(null);
  const [providerBudgetStatus, setProviderBudgetStatus] = useState<CombatProviderBudgetStatus | null>(null);
  const [providerBudgetError, setProviderBudgetError] = useState<string | null>(null);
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
  const unsavedDecisionResolverRef = useRef<((proceed: boolean) => void) | null>(null);
  const unsavedDecisionPromiseRef = useRef<Promise<boolean> | null>(null);
  const confirmDiscardUnsavedWork = useCallback((): Promise<boolean> => {
    if (!hasUnsavedWorkRef.current) return Promise.resolve(true);
    if (unsavedDecisionPromiseRef.current) return unsavedDecisionPromiseRef.current;
    setUnsavedDialogOpen(true);
    unsavedDecisionPromiseRef.current = new Promise((resolve) => {
      unsavedDecisionResolverRef.current = resolve;
    });
    return unsavedDecisionPromiseRef.current;
  }, []);
  const savedAuthoringDraftCommandsRef = useRef<SavedAuthoringDraftCommands | null>(null);
  const kitEditRevisionRef = useRef(0);
  const selectedCharacterIdRef = useRef("");
  const mountedRef = useRef(true);
  const rosterLoadOperationRef = useRef(0);
  const mechanicRecoveryRequestSequence = useRef(0);
  const rosterControllerRef = useRef<AbortController | null>(null);
  const generationPollsRef = useRef(new Set<string>());
  const skillRestoreRetryTimerRef = useRef<number | null>(null);
  const [skillRestoreRetryTick, setSkillRestoreRetryTick] = useState(0);
  const authoringDraftLoadRef = useRef<string | null>(null);
  const draftLoadOperationRef = useRef(0);
  const draftAutoRestoreRef = useRef<string | null>(null);
  const bridgeRecommendationRef = useRef<string | null>(null);
  const applyingPendingAiResultRef = useRef(false);
  const guidedCompletionStartingRef = useRef(false);
  const guidedCompletionRequestIdRef = useRef(0);
  const creativeBriefSavePromiseRef = useRef<Promise<boolean> | null>(null);
  const creativeBriefScopeRef = useRef("");

  const reportAuthoringWorkflow = useCallback((snapshot: AuthoringWorkflowSnapshot | null) => {
    setAuthoringWorkflow(snapshot);
  }, []);
  const clearProblemScrollRestore = useCallback(() => {
    setPendingProblemScrollY(null);
  }, []);
  const handleMechanicRecoveryRequestHandled = useCallback((requestId: number) => {
    setMechanicRecoveryRequest((current) => current?.id === requestId ? null : current);
  }, []);
  const reportGuidedProgress = useCallback((progress: GuidedCompletionProgress | null) => {
    setGuidedProgress(progress);
    if (progress) setBusy(progress.status === "RUNNING");
    if (!progress || progress.status !== "RUNNING") guidedCompletionStartingRef.current = false;
  }, []);
  useEffect(() => {
    if (guidedProgress?.status !== "RUNNING") guidedCompletionStartingRef.current = false;
  }, [guidedProgress?.status]);
  const refreshGenerationRun = useCallback((run: CombatDesignerGenerationRun) => {
    setGenerationRun(run);
  }, []);

  const navigateToModule = useCallback((
    view: CombatDesignerModuleView,
    options: {
      skill?: CombatSkillSlotV2 | null;
      focus?: string | null;
      from?: CombatDesignerModuleRoute["from"];
      intent?: CombatDesignerModuleIntent | null;
      replace?: boolean;
      skipUnsavedConfirmation?: boolean;
    } = {},
  ) => {
    const current = moduleRouteRef.current;
    const next: CombatDesignerModuleRoute = {
      view,
      skill: options.skill === undefined ? current.skill : options.skill,
      focus: options.focus === undefined
        ? view === "review" || view === "repair" ? current.focus : null
        : options.focus,
      from: options.from === undefined ? current.from : options.from,
      intent: options.intent === undefined
        ? view === "generation" || view === "brief" ? current.intent : null
        : options.intent,
    };
    const commitNavigation = () => {
      const url = new URL(window.location.href);
      const nextSearch = combatDesignerModuleSearch(url.search, next);
      if (!options.replace) {
        window.history.replaceState(
          {...(window.history.state ?? {}), combatDesignerScrollY: window.scrollY},
          "",
        );
      }
      url.search = nextSearch;
      const writeHistory = options.replace ? window.history.replaceState : window.history.pushState;
      writeHistory.call(
        window.history,
        {...(window.history.state ?? {}), combatDesignerScrollY: window.scrollY},
        "",
        `${url.pathname}${url.search}${url.hash}`,
      );
      setLegacyCombinedMode(false);
      moduleRouteRef.current = next;
      setModuleRoute(next);

      if (next.skill) setActiveSkill(next.skill);
      if (view === "overview") setActivePanel("kit");
      else if (view === "skill_editor") setActivePanel("skills");
      else if (view === "growth") setActivePanel("growth");
      else if (view === "logic") setActivePanel("logic");
      else if (view === "simulation") setActivePanel("simulation");
      else if (view === "evaluation") setActivePanel("evaluation");
    };

    if (!options.skipUnsavedConfirmation && view !== current.view && hasUnsavedWorkRef.current) {
      void confirmDiscardUnsavedWork().then((proceed) => {
        if (proceed) commitNavigation();
      });
      return;
    }

    commitNavigation();
  }, [confirmDiscardUnsavedWork]);

  const selectCombatSkill = useCallback((slot: CombatSkillSlotV2) => {
    setActiveSkill(slot);
    if (moduleRouteRef.current.view === "skill_editor") {
      navigateToModule("skill_editor", {skill: slot, focus: null});
    }
  }, [navigateToModule]);

  useEffect(() => {
    const previousScrollRestoration = window.history.scrollRestoration;
    // WHY: Nested module routes keep their scroll position in history.state and restore it after the React view is ready.
    window.history.scrollRestoration = "manual";
    return () => {
      window.history.scrollRestoration = previousScrollRestoration;
    };
  }, []);

  useEffect(() => {
    const syncModuleRoute = () => {
      const route = parseCombatDesignerModuleRoute(window.location.search);
      const params = new URLSearchParams(window.location.search);
      setSelectedV6RunId(params.get("run_id"));
      const hasModuleRoute = params.has("view") || params.get("from") === "studio";
      const normalizedSearch = hasModuleRoute
        ? combatDesignerModuleSearch(window.location.search, route)
        : window.location.search.replace(/^\?/, "");
      if (normalizedSearch !== window.location.search.replace(/^\?/, "")) {
        window.history.replaceState(window.history.state, "", `${window.location.pathname}?${normalizedSearch}${window.location.hash}`);
      }
      // A missing legacy view parameter opens the shared product workspace at its overview.
      setLegacyCombinedMode(false);
      moduleRouteRef.current = route;
      setModuleRoute(route);
      if (route.skill) setActiveSkill(route.skill);
      if (route.view === "overview") setActivePanel("kit");
      else if (route.view === "skill_editor") setActivePanel("skills");
      else if (route.view === "growth") setActivePanel("growth");
      else if (route.view === "logic") setActivePanel("logic");
      else if (route.view === "simulation") setActivePanel("simulation");
      else if (route.view === "evaluation") setActivePanel("evaluation");
      const savedScrollY = window.history.state?.combatDesignerScrollY;
      setPendingProblemScrollY(route.view === "repair" && typeof savedScrollY === "number" && Number.isFinite(savedScrollY)
        ? savedScrollY
        : null);
    };

    syncModuleRoute();
    window.addEventListener("popstate", syncModuleRoute);
    return () => window.removeEventListener("popstate", syncModuleRoute);
  }, []);

  const hasEdits = Boolean(kit && baselineKit && JSON.stringify(kit) !== JSON.stringify(baselineKit));
  const hasInvalidEditor = invalidEditorIds.size > 0;
  const providerReady = providerSettings?.configuration_status === "ready"
    && providerBudgetStatus?.guard_enabled === true
    && providerBudgetStatus.ready === true;
  const providerReadinessMessage = providerSettingsError
    ?? providerBudgetError
    ?? (!providerSettings
      ? "正在读取模型配置…"
      : !providerBudgetStatus
        ? "正在验证 Provider 传输预算保护…"
        : providerBudgetStatus.configuration_error
          ? "技能生成路由未就绪：" + providerBudgetStatus.configuration_error
          : !providerBudgetStatus.guard_enabled
            ? "Provider 传输预算保护不可用，已禁用生成入口。"
            : !providerBudgetStatus.ready
              ? "技能生成 Provider 配置尚未就绪。"
              : providerSettings.configuration_status !== "ready"
                ? "模型凭据尚未配置。"
                : null);
  const currentGenerationRun = generationRun?.character_id === selectedCharacterId ? generationRun : null;
  const currentDesignFirstRun = currentGenerationRun?.generation_mode === "design_first" ? currentGenerationRun : null;
  const currentDesignFirstProposal = asRecord(currentDesignFirstRun?.skill_proposal);
  const stageASourceRunId = typeof currentDesignFirstProposal?.source_stage_a_run_id === "string"
    ? currentDesignFirstProposal.source_stage_a_run_id
    : currentDesignFirstRun?.core_proposal ? currentDesignFirstRun.run_id : null;
  const historyScopeDraftId = selectedAuthoringDraftId && authoringDrafts.some((item) =>
    item.draft_id === selectedAuthoringDraftId && item.character_id === selectedCharacterId
  ) ? selectedAuthoringDraftId : null;
  const matchingPendingDesignFirstHistory = designFirstHistoryStatus === "loaded"
    ? designFirstHistory.filter((item) => item.status === "SUCCEEDED"
      && item.design_status === "PENDING_REVIEW"
      && (item.source_draft_id ?? null) === historyScopeDraftId)
    : [];
  const designFirstReviewStatus = typeof currentDesignFirstProposal?.design_status === "string"
    ? currentDesignFirstProposal.design_status
    : null;
  const rejectedDesignFirstAudit = currentDesignFirstRun?.audits.slice().reverse().find((audit) =>
    audit.stage === "design_first_review" && audit.outcome === "REJECTED"
  );
  const rejectedDesignFirstFeedback = typeof rejectedDesignFirstAudit?.user_feedback === "string"
    ? rejectedDesignFirstAudit.user_feedback.trim()
    : "";
  const matchedSelectedDraft = selectedAuthoringDraftId && directAuthoringDraft?.draft_id === selectedAuthoringDraftId
    ? directAuthoringDraft
    : null;
  const designFirstStatusLabel = designFirstReviewStatus === "CONFIRMED"
    ? matchedSelectedDraft?.creative_finalized === true
      ? "策划方案已确认 · 创作已定稿"
      : Object.keys(matchedSelectedDraft?.draft.skills ?? {}).length > 0
        ? "策划方案已确认 · 已进入结构化编辑"
        : "策划方案已确认 · 机制尚未工程化"
    : designFirstReviewStatus === "REJECTED"
      ? "策划方案已拒绝 · Draft 未修改"
      : designFirstReviewStatus === "PENDING_REVIEW"
        ? "策划方案待审核 · 尚未工程化"
        : currentDesignFirstRun?.status === "FAILED"
          ? "策划生成失败"
          : currentDesignFirstRun?.status === "CANCELLED"
            ? "策划生成已取消"
            : currentDesignFirstRun
              ? "Stage A / 策划生成进行中"
              : matchingPendingDesignFirstHistory.length === 1
                ? "策划方案待审核 · 可恢复"
                : matchingPendingDesignFirstHistory.length > 1
                  ? `有 ${matchingPendingDesignFirstHistory.length} 份策划方案待审核`
                  : "尚未生成策划方案";
  const designFirstProposalDirty = Boolean(
    currentDesignFirstRun
    && designFirstReviewStatus === "PENDING_REVIEW"
    && typeof currentDesignFirstProposal?.body === "string"
    && designFirstMarkdown !== (
      typeof currentDesignFirstProposal.reviewed_markdown === "string"
        ? currentDesignFirstProposal.reviewed_markdown
        : currentDesignFirstProposal.body
    ),
  );
  const designFirstRunDraftSnapshot = currentDesignFirstRun?.input_authoring_draft ?? null;
  const generationStatusUnconfirmed = currentGenerationRun ? generationRunStatusUnconfirmed(currentGenerationRun) : false;
  const generationActive = Boolean(
    currentGenerationRun
    && !generationStatusUnconfirmed
    && (currentGenerationRun.status === "QUEUED" || currentGenerationRun.status === "RUNNING"),
  );
  const generationBlocked = generationActive || generationStatusUnconfirmed;
  const rosterItems = roster?.characters ?? [];
  const directDraftForCharacter = selectedAuthoringDraftId
    && directAuthoringDraft?.draft_id === selectedAuthoringDraftId
    && directAuthoringDraft.character_id === selectedCharacterId
    ? directAuthoringDraft
    : null;
  const currentSource = directDraftForCharacter?.source_compatibility;
  const designStatusByRole = new Map(rosterItems.map((item) => [item.character_id, skillDesignStatus(
    item.character_id === selectedCharacterId
      ? currentSource?.skill_design_status ?? item.skill_design_status
      : item.skill_design_status,
    authoringDrafts.filter((draft) => draft.character_id === item.character_id),
    drafts.some((draft) => draft.character_id === item.character_id),
    authoringDraftListStatus === "loaded",
    item.source_fingerprint,
  )]));
  const selectedDesignStatus = designStatusByRole.get(selectedCharacterId);
  // A null association in the opened draft supersedes an older roster link.
  const publishedDesignDraftId = currentSource
    ? currentSource.formal_design_source_draft_id
    : rosterItems.find((item) => item.character_id === selectedCharacterId)?.published_design_draft_id;
  const publishedDesignDraft = authoringDrafts.find((item) => item.character_id === selectedCharacterId && item.draft_id === publishedDesignDraftId);
  const showingHistoricalKit = (selectedDesignStatus === "REDESIGN_REQUIRED" || selectedDesignStatus === "REDESIGN_IN_PROGRESS")
    && !directAuthoringDraft && !draftRecord;
  const referenceTitle = showingHistoricalKit ? "历史技能参考" : "已发布技能参考";
  const referenceLabel = showingHistoricalKit ? "旧版定稿 · 只读参考" : "已发布技能（Canon）· 只读参考";
  const acceptedDesignFirstRun = directDraftForCharacter
    ? [currentGenerationRun, directDraftForCharacter.linked_generation_run].find((run) =>
      run?.generation_mode === "design_first"
      && acceptedDraftRunMatches(run, directDraftForCharacter)
      && (
        run.source_fingerprint === baselineKit?.source_fingerprint
        || directDraftForCharacter.source_fingerprint === baselineKit?.source_fingerprint
      ),
    ) ?? null
    : null;
  const minimalWorkspaceActive = Boolean(acceptedDesignFirstRun && !legacyCombinedMode);
  const minimalSidebarCollapsible = !legacyCombinedMode
    && ["overview", "skill_editor", "growth", "review"].includes(moduleRoute.view)
    && Boolean(directAuthoringDraft || draftRecord || kit);
  const authoringContinuationRun = acceptedDesignFirstRun ?? (
    currentGenerationRun?.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
      ? currentGenerationRun : null
  );
  const savedAuthoringEditorKey = directDraftForCharacter
    ? `${directDraftForCharacter.draft_id}:${directDraftForCharacter.revision}`
    : null;
  const savedAuthoringEditorDirty = savedAuthoringEditorDirtyKey !== null
    && savedAuthoringEditorDirtyKey === savedAuthoringEditorKey;
  const setSavedAuthoringEditorDirty = (dirty: boolean) => {
    setSavedAuthoringEditorDirtyKey(dirty ? savedAuthoringEditorKey : null);
  };
  const designFirstDraftBindingMatches = !designFirstRunDraftSnapshot
    || Boolean(
      directDraftForCharacter
      && directDraftForCharacter.draft_id === designFirstRunDraftSnapshot.draft_id
      && directDraftForCharacter.revision === designFirstRunDraftSnapshot.revision,
    );
  const designFirstSourceVersionMatches = Boolean(
    currentDesignFirstRun
    && baselineKit
    && currentDesignFirstRun.source_fingerprint === baselineKit.source_fingerprint,
  );
  const designFirstCanSaveAsNew = Boolean(
    currentDesignFirstRun
    && currentDesignFirstRun.character_id === selectedCharacterId
    && designFirstSourceVersionMatches,
  );
  const designFirstSaveAsNewDisabledReason = !currentDesignFirstRun
    ? "当前没有选中的策划 Run。"
    : currentDesignFirstRun.character_id !== selectedCharacterId
      ? "请先选择这份策划方案对应的角色。"
      : !designFirstSourceVersionMatches
        ? "角色 Canon 来源版本已变化；此方案仅供只读查看，另存为新草稿已禁用。"
        : null;
  const designFirstCanSaveToCurrentDraft = Boolean(
    directDraftForCharacter
    && currentDesignFirstRun
    && directDraftForCharacter.character_id === currentDesignFirstRun.character_id
    && directDraftForCharacter.source_fingerprint === currentDesignFirstRun.source_fingerprint
    && designFirstSourceVersionMatches
    && designFirstDraftBindingMatches,
  );
  const saveProposalAsNewOnLeave = designFirstProposalDirty && !designFirstCanSaveToCurrentDraft;
  const proposalSaveBlocker = designFirstProposalDirty && !designFirstMarkdown.trim()
    ? "策划正文为空，请取消离开并补充内容，或放弃本次修改。"
    : saveProposalAsNewOnLeave ? designFirstSaveAsNewDisabledReason : null;
  const workflowDraftForRun = authoringContinuationRun
    && authoringWorkflow?.runId === authoringContinuationRun.run_id
    && authoringWorkflow.hasDraft
    ? authoringWorkflow
    : null;
  const activeCreativeBriefDraftId = directDraftForCharacter?.draft_id
    ?? workflowDraftForRun?.draftId
    ?? null;
  const savedCreativeBrief = directDraftForCharacter?.draft.creative_brief
    ?? workflowDraftForRun?.creativeBrief
    ?? currentGenerationRun?.brief
    ?? "";
  const savedPlan = directDraftForCharacter?.draft.design_first_plan ?? null;
  const savedPlanEditKey = directDraftForCharacter && savedPlan
    ? `${directDraftForCharacter.draft_id}:${directDraftForCharacter.revision}:${savedPlan.source_run_id}`
    : "";
  const hasPlanOnlyDraft = Boolean(savedPlan?.reviewed_markdown.trim() && directDraftForCharacter
    && Object.keys(directDraftForCharacter.draft.skills).length === 0);
  const includeSavedPlan = hasPlanOnlyDraft && ignoredPlanKey !== savedPlanEditKey;
  const [savedPlanEditState, setSavedPlanEditState] = useState<{
    key: string;
    markdown: string;
    editing: boolean;
    conflict: boolean;
    notice: string;
  } | null>(null);
  const currentSavedPlanEditState = savedPlanEditState?.key === savedPlanEditKey ? savedPlanEditState : null;
  const savedDesignFirstMarkdown = currentSavedPlanEditState?.markdown ?? savedPlan?.reviewed_markdown ?? "";
  const savedDesignFirstPlanEditing = currentSavedPlanEditState?.editing ?? false;
  const savedDesignFirstPlanConflict = currentSavedPlanEditState?.conflict ?? false;
  const savedDesignFirstPlanNotice = currentSavedPlanEditState?.notice ?? "";
  const updateSavedPlanEdit = (updates: Partial<Omit<NonNullable<typeof savedPlanEditState>, "key">>) => {
    setSavedPlanEditState((current) => {
      const base = current?.key === savedPlanEditKey
        ? current
        : {
          key: savedPlanEditKey,
          markdown: savedPlan?.reviewed_markdown ?? "",
          editing: false,
          conflict: false,
          notice: "",
        };
      return {...base, ...updates};
    });
  };
  const savedDesignFirstPlanDirty = Boolean(
    savedDesignFirstPlanEditing
    && savedPlan
    && savedDesignFirstMarkdown !== savedPlan.reviewed_markdown,
  );
  const creativeBriefScopeKey = `${selectedCharacterId}|${activeCreativeBriefDraftId ?? ""}|${currentGenerationRun?.run_id ?? ""}`;
  const creativeBriefKey = selectedCharacterId
    ? activeCreativeBriefDraftId
      ? authoringDraftCreativeBriefStorageKey(selectedCharacterId, activeCreativeBriefDraftId)
      : creativeBriefStorageKey(selectedCharacterId)
    : null;
  const subscribeToCurrentCreativeBrief = useCallback(
    (onStoreChange: () => void) => subscribeToCreativeBriefStorage(creativeBriefKey, onStoreChange),
    [creativeBriefKey],
  );
  const readCurrentCreativeBrief = useCallback(
    () => readCreativeBriefStorageSnapshot(creativeBriefKey),
    [creativeBriefKey],
  );
  const storedCreativeBriefSnapshot = useSyncExternalStore(
    subscribeToCurrentCreativeBrief,
    readCurrentCreativeBrief,
    () => null,
  );
  const storedCreativeBrief = storedCreativeBriefSnapshot === CREATIVE_BRIEF_STORAGE_READ_FAILED
    ? null
    : storedCreativeBriefSnapshot;
  const draftCreativeBrief = directDraftForCharacter?.draft.creative_brief
    ?? workflowDraftForRun?.creativeBrief
    ?? null;
  const restoredCreativeBrief = storedCreativeBrief ?? draftCreativeBrief ?? currentGenerationRun?.brief ?? "";
  const briefHydrationKey = JSON.stringify([
    selectedCharacterId,
    currentGenerationRun?.run_id,
    currentGenerationRun?.brief,
    creativeBriefScopeKey,
    activeCreativeBriefDraftId,
    selectedAuthoringDraftId,
    directDraftForCharacter?.draft_id,
    directDraftForCharacter?.draft.creative_brief,
    savedCreativeBrief,
    workflowDraftForRun?.runId,
    workflowDraftForRun?.hasDraft,
    workflowDraftForRun?.creativeBrief,
    workflowDraftForRun?.draftId,
  ]);
  const [hydratedBriefStateKey, setHydratedBriefStateKey] = useState(briefHydrationKey);
  const [hydratedBriefScopeKey, setHydratedBriefScopeKey] = useState(creativeBriefScopeKey);
  if (hydratedBriefStateKey !== briefHydrationKey) {
    setHydratedBriefStateKey(briefHydrationKey);
    setAiBrief(restoredCreativeBrief);
    setBriefLengthError(null);
    setBriefSaveState(restoredCreativeBrief === savedCreativeBrief ? "saved" : "local");
    setBriefStorageFailed(false);
  }
  if (hydratedBriefScopeKey !== creativeBriefScopeKey) {
    setHydratedBriefScopeKey(creativeBriefScopeKey);
    setBriefSaveBaseline(restoredCreativeBrief);
  }
  useLayoutEffect(() => {
    creativeBriefScopeRef.current = creativeBriefScopeKey;
  }, [creativeBriefScopeKey]);
  useEffect(() => {
    if (storedCreativeBriefSnapshot !== CREATIVE_BRIEF_STORAGE_READ_FAILED) return;
    const frame = window.requestAnimationFrame(() => {
      setNotice("无法读取本机保存的设计要求；系统会尝试从已保存创作草稿恢复。 ");
    });
    return () => window.cancelAnimationFrame(frame);
  }, [storedCreativeBriefSnapshot]);
  const creativeBriefDirty = !loading && Boolean(selectedCharacterId) && aiBrief !== savedCreativeBrief;
  const creativeBriefHasUnsavedChanges = hasUnsavedCreativeBrief({
    loading,
    characterId: selectedCharacterId,
    brief: aiBrief,
    baseline: briefSaveBaseline,
  });
  const creativeBriefHasDraftTarget = Boolean(
    directDraftForCharacter
    || (currentGenerationRun && workflowDraftForRun?.runId === currentGenerationRun.run_id && workflowDraftForRun.hasDraft),
  );
  const productWorkflowRun = currentGenerationRun?.workflow_mode === "product_workbench_vnext"
    && !currentDesignFirstRun;
  const directDraftHasAuthoringRun = Boolean(
    directDraftForCharacter && authoringContinuationRun
    && (acceptedDesignFirstRun || authoringContinuationRun.run_id === directDraftForCharacter.draft.run_id),
  );
  const hasAuthoringDraftForCharacter = authoringDrafts.some((item) => item.character_id === selectedCharacterId);
  const hasExistingDraftForSelectedCharacter = Boolean(selectedAuthoringDraftId || draftRecord)
    || hasAuthoringDraftForCharacter
    || drafts.some((item) => item.character_id === selectedCharacterId);

  const missingSkillSlots = directDraftForCharacter
    ? (() => {
      const missing = new Set(
        directDraftForCharacter.completion_plan?.missing_skill_slots
          ?? directDraftForCharacter.missing_slots,
      );
      return SLOTS.filter(({id}) => missing.has(id));
    })()
    : kit
      ? SLOTS.filter(({id}) => {
        const status = kit.skills[id].status;
        return id === "r" ? status !== "DEFINED" && status !== "NO_SKILL" : status !== "DEFINED";
      })
      : [];
  const recommendedBridgeSlots = useMemo(
    () => directDraftForCharacter ? recommendedAuthoringBridgeSlots(directDraftForCharacter) : [],
    [directDraftForCharacter?.draft_id, directDraftForCharacter?.revision],
  );
  const bridgeRecommendationKey = directDraftForCharacter
    ? `${directDraftForCharacter.draft_id}:${directDraftForCharacter.revision}`
    : null;
  useEffect(() => {
    if (!bridgeRecommendationKey || bridgeRecommendationRef.current === bridgeRecommendationKey) return;
    bridgeRecommendationRef.current = bridgeRecommendationKey;
    setAuthoringBridgeSlots(recommendedBridgeSlots);
  }, [bridgeRecommendationKey, recommendedBridgeSlots]);
  const bridgeNumericGaps = directDraftForCharacter
    ? missingNumericCatalogTargets(directDraftForCharacter)
    : [];
  const bridgeDependencyNotes = authoringBridgeDependencyNotes(directDraftForCharacter, authoringBridgeSlots);
  const singleMissingSkill = authoringBridgeSlots.length === 1 && acceptedDesignFirstRun
    ? directDraftForCharacter?.validation.issues.find(issue => issue.rule_code === "FIELD_REQUIRED"
      && skillSlotFromDiagnosticPath(issue.field_path) === authoringBridgeSlots[0]
      && issue.field_path.startsWith("skills."))
    : null;
  const hasAnyDefinedKitSkill = directDraftForCharacter
    ? Object.values(directDraftForCharacter.draft.skills).some((skill) => Boolean(skill?.name?.trim()))
    : Boolean(kit && SLOTS.some(({id}) => id !== "r" && kit.skills[id].status === "DEFINED"));
  const missingKitNumericTargets = directDraftForCharacter
    ? []
    : kit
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
  const draftHasUnsavedChanges = hasEdits
    || hasInvalidEditor
    || authoringWorkflow?.dirty === true
    || savedAuthoringEditorDirty;
  const saveStateLabel = saveState === "saving"
    ? "正在保存"
    : saveState === "conflict"
      ? "修订冲突"
      : saveState === "failed"
        ? "保存失败"
        : briefSaveState === "saving"
          ? "设计要求正在保存"
        : draftHasUnsavedChanges
          ? "Draft 有未保存修改"
        : briefStorageFailed
          ? "本机暂存失败 · 未写入 Draft"
        : creativeBriefDirty
          ? "本机暂存 · 未写入 Draft"
          : authoringWorkflow && !authoringWorkflow.loading
            ? `Authoring Draft r${authoringWorkflow.draftRevision ?? "?"} 已保存`
          : directAuthoringDraft
            ? `Authoring Draft r${directAuthoringDraft.revision} 已保存`
          : draftRecord
            ? draftRecord.canon_publication_status === "RUNTIME_KIT_WRITTEN"
              ? `SkillKit Draft r${draftRecord.revision} · 已写入 Canon`
              : `SkillKit Draft r${draftRecord.revision} 已保存 · ${skillKitReviewStateLabel(draftRecord.review_state)}`
            : authoringDraftListError && kit?.source_world === "local_canon"
              ? "草稿列表读取失败 · 当前仅显示正式 Canon"
            : kit
              ? "尚未保存"
              : "未载入草稿";
  const pendingProposalDestination = authoringContinuationRun
    ? resolveProposalReviewDestination({
      numeric: authoringContinuationRun.authoring_numeric_proposal ?? null,
      skill: authoringContinuationRun.authoring_skill_proposals ?? [],
      names: authoringContinuationRun.authoring_name_proposals ?? [],
      constellation: authoringContinuationRun.authoring_constellation_modifications ?? [],
    })
    : null;
  const guidedAction = deriveGuidedAction({
    hasKit: Boolean(kit),
    isNewCharacterDraft: kit?.source_world === "new_character",
    busy,
    guidedOperationActive: guidedProgress?.status === "RUNNING",
    providerReady,
    aiBriefPresent: Boolean(aiBrief.trim()),
    hasUnsavedEdits: hasEdits || Boolean(authoringWorkflow?.dirty) || savedAuthoringEditorDirty,
    hasInvalidEditor,
    hasPendingKitProposal: Boolean(pendingAiResult),
    hasPendingAuthoringProposal: Boolean(authoringWorkflow?.proposalPending),
    hasPendingNumericProposal: Boolean(authoringWorkflow?.hasPendingNumericProposal),
    pendingProposalDestination,
    missingKitSkills: missingSkillSlots.map(({label}) => label),
    hasAnyDefinedKitSkill,
    missingKitNumericTargets,
    generation: acceptedDesignFirstRun && !generationActive
      ? null
      : currentGenerationRun
      ? productWorkflowRun
        && currentGenerationRun.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
        ? ["QUEUED", "RUNNING"].includes(currentGenerationRun.status)
          ? {status: currentGenerationRun.status, resumeAvailable: false}
          : null
        : {status: currentGenerationRun.status, resumeAvailable: canOfferGenerationResume(currentGenerationRun)}
      : null,
    authoring: authoringContinuationRun && (directDraftHasAuthoringRun || productWorkflowRun)
      ? authoringWorkflow?.runId === authoringContinuationRun.run_id
        ? {
        loading: authoringWorkflow.loading,
        missingCoreConcept: authoringWorkflow.missingCoreConcept,
        missingSkills: authoringWorkflow.missingSkills.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot),
        needsConstellations: authoringWorkflow.needsConstellations,
        needsNumeric: authoringWorkflow.needsNumeric,
        unresolvedMechanicSourceCount: authoringWorkflow.unresolvedMechanicSourceCount,
        hasPendingStageBMechanicCandidate: authoringWorkflow.hasPendingStageBMechanicCandidate,
        hasPendingMechanicRecoveryProposal: authoringWorkflow.hasPendingMechanicRecoveryProposal,
        dirty: authoringWorkflow.dirty,
        busy: authoringWorkflow.busy,
        draftRevision: authoringWorkflow.draftRevision,
        finalized: authoringWorkflow.finalized,
      }
        : {loading: true, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: false, finalized: false}
      : null,
  });

  useEffect(() => {
    hasUnsavedWorkRef.current = draftHasUnsavedChanges
      || (creativeBriefDirty && creativeBriefHasDraftTarget)
      || savedDesignFirstPlanDirty
      || designFirstProposalDirty
      || briefStorageFailed;
  }, [draftHasUnsavedChanges, creativeBriefDirty, creativeBriefHasDraftTarget, savedDesignFirstPlanDirty, designFirstProposalDirty, briefStorageFailed]);

  useEffect(() => {
    const protectUnsavedWork = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedWorkRef.current) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", protectUnsavedWork);
    return () => window.removeEventListener("beforeunload", protectUnsavedWork);
  }, []);

  const finishUnsavedDecision = (proceed: boolean) => {
    setUnsavedDialogOpen(false);
    const resolve = unsavedDecisionResolverRef.current;
    unsavedDecisionResolverRef.current = null;
    unsavedDecisionPromiseRef.current = null;
    resolve?.(proceed);
  };

  useEffect(() => {
    const protectWorkspaceNavigation = (event: MouseEvent) => {
      if (!hasUnsavedWorkRef.current || event.defaultPrevented || event.button !== 0
        || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      const link = target.closest<HTMLAnchorElement>("a[href]");
      if (!link || link.hasAttribute("download") || (link.target && link.target.toLowerCase() !== "_self")) return;
      const destination = new URL(link.href);
      if (destination.origin !== window.location.origin) return;
      if (destination.pathname === window.location.pathname
        && destination.hash !== "#generation-failure" && destination.hash !== "#regenerate-skill-kit") return;

      event.preventDefault();
      event.stopPropagation();
      if (unsavedDecisionPromiseRef.current) return;
      void confirmDiscardUnsavedWork().then((proceed) => {
        if (!proceed) return;
        // Save or discard already resolved the draft, so beforeunload must not ask again.
        hasUnsavedWorkRef.current = false;
        window.location.assign(destination.href);
      });
    };
    document.addEventListener("click", protectWorkspaceNavigation, true);
    return () => document.removeEventListener("click", protectWorkspaceNavigation, true);
  }, [confirmDiscardUnsavedWork]);

  const replaceKit = (next: CombatSkillKitV2) => {
    kitEditRevisionRef.current += 1;
    kitRef.current = next;
    setKit(next);
    setSaveState("idle");
  };

  const discardCurrentUnsavedWork = () => {
    setError(null);
    savedAuthoringDraftCommandsRef.current?.discard();
    setSavedAuthoringEditorDirty(false);
    setSavedPlanEditState(null);
    if (hasEdits && baselineKit) {
      replaceKit(baselineKit);
      setInvalidEditorIds(new Set());
      setEvaluation(null);
      setSimulation(null);
      setWritebackPreview(null);
      setWritebackConfirmed(false);
    }
    setAiBrief(savedCreativeBrief);
    setBriefSaveBaseline(savedCreativeBrief);
    setBriefSaveState("saved");
    setBriefStorageFailed(false);
    if (selectedCharacterId) {
      const storageKey = activeCreativeBriefDraftId
        ? authoringDraftCreativeBriefStorageKey(selectedCharacterId, activeCreativeBriefDraftId)
        : creativeBriefStorageKey(selectedCharacterId);
      try {
        window.localStorage.setItem(storageKey, savedCreativeBrief);
      } catch {
        setBriefStorageFailed(true);
      }
    }
    if (currentDesignFirstRun) {
      const proposal = asRecord(currentDesignFirstRun.skill_proposal);
      setDesignFirstMarkdown(typeof proposal?.reviewed_markdown === "string"
        ? proposal.reviewed_markdown
        : typeof proposal?.body === "string" ? proposal.body : "");
      try {
        clearDesignFirstEdit(currentDesignFirstRun);
      } catch {
        setError("页面已恢复模型原始方案，但本机暂存副本未能清理。 ");
      }
    }
    setDesignFirstSourceMode(false);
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

  const syncSavedAuthoringDraft = useCallback((saved: AuthoringDraftRecord): boolean => {
    setAuthoringDrafts((current) => {
      const index = current.findIndex((item) => item.draft_id === saved.draft_id
        && item.character_id === saved.character_id);
      const item = current[index];
      if (!item || item.revision >= saved.revision) return current;
      const next = current.slice();
      next[index] = {
        ...item,
        revision: saved.revision,
        updated_at: saved.updated_at ?? item.updated_at,
        source_fingerprint: saved.source_fingerprint,
        display_name: saved.draft.display_name,
        run_id: saved.draft.run_id || null,
        creative_status: saved.creative_status,
        design_content_status: savedDesignContentStatus(saved),
      };
      return next;
    });

    const params = new URLSearchParams(window.location.search);
    const selectionMatches = selectedCharacterIdRef.current === saved.character_id
      && params.get("character_id") === saved.character_id
      && params.get("draft_id") === saved.draft_id;
    if (!selectionMatches) return false;

    setSelectedAuthoringDraftId(saved.draft_id);
    setDirectAuthoringDraft((current) => current?.draft_id === saved.draft_id
      && current.revision > saved.revision ? current : saved);
    return true;
  }, []);

  const loadRoster = useCallback(async (): Promise<CombatDesignerRosterResponse | null> => {
    const operationId = ++rosterLoadOperationRef.current;
    rosterControllerRef.current?.abort();
    const controller = new AbortController();
    rosterControllerRef.current = controller;
    setRosterLoadStatus("loading");
    setRosterLoadError(null);
    const timeout = window.setTimeout(() => controller.abort(), COMBAT_ROSTER_TIMEOUT_MS);
    try {
      const response = await apiClient.listCombatDesignerCharacters(controller.signal);
      if (!mountedRef.current || rosterLoadOperationRef.current !== operationId) return null;
      setRoster(response);
      setRosterLoadStatus("loaded");
      return response;
    } catch (caught) {
      if (!mountedRef.current || rosterLoadOperationRef.current !== operationId) return null;
      setRosterLoadStatus("error");
      setRosterLoadError(controller.signal.aborted
        ? `角色列表读取超过 ${COMBAT_ROSTER_TIMEOUT_MS / 1000} 秒；已保留上次成功加载的角色。可以重试，显式角色链接仍可单独验证。`
        : safeMessage(caught, "角色列表读取失败；已保留上次成功加载的角色。请重试。"));
      return null;
    } finally {
      window.clearTimeout(timeout);
      if (rosterControllerRef.current === controller) rosterControllerRef.current = null;
    }
  }, []);

  const handleSavedAuthoringRecord = useCallback((saved: AuthoringDraftRecord) => {
    syncSavedAuthoringDraft(saved);
    if (saved.canon_publication_status === "CREATIVE_DESIGN_WRITTEN" || saved.canon_publication_status === "RUNTIME_KIT_WRITTEN") {
      void loadRoster();
    }
  }, [syncSavedAuthoringDraft, loadRoster]);

  const retryDraftList = useCallback(async () => {
    setDraftLoadFailure(null);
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
  ): Promise<CombatDesignerGenerationRun> => {
    let latest = getSkillRun(runId) ?? getSkillTask(runId)?.run ?? null;
    const completed = await waitForSkillRun(runId, (run) => {
      latest = run;
      if (
        mountedRef.current
        && shouldContinue()
        && run.character_id === expectedCharacterId
      ) {
        setGenerationRun(run);
      }
    });
    if (completed) return completed;
    if (latest) return latest;
    return apiClient.getCombatSkillKitGenerationRun(runId);
  }, [getSkillRun, getSkillTask, waitForSkillRun]);

  const acceptGenerationRun = useCallback((
    run: CombatDesignerGenerationRun,
    expectedCharacterId: string,
    expectedFingerprint: string,
    expectedEditRevision: number,
    requestSnapshot?: CombatSkillKitV2 | null,
  ) => {
    setGenerationRun(run);
    // A terminal Run restored after reload has no live request owner left to
    // release the page-level busy lock used by the original submit path.
    setBusy(false);
    if (run.generation_mode === "design_first") {
      const proposal = asRecord(run.skill_proposal);
      const markdown = typeof proposal?.reviewed_markdown === "string"
        ? proposal.reviewed_markdown
        : typeof proposal?.body === "string" ? proposal.body : "";
      let restoredEdit: string | null = null;
      setError(null);
      if (proposal?.design_status === "PENDING_REVIEW") {
        try {
          restoredEdit = window.localStorage.getItem(designFirstEditStorageKey(run));
          // Older Studio edits had no revision. Only restore them against the original, unrevised text.
          if (restoredEdit === null && typeof proposal.reviewed_markdown !== "string") {
            restoredEdit = window.localStorage.getItem(`combat-designer-design-first-edit:${run.run_id}`);
          }
        } catch {
          setError("无法读取本机暂存的修改，当前显示服务器保存的策划方案。");
        }
      }
      setDesignFirstMarkdown(restoredEdit ?? markdown);
      setDesignFirstRejectionFeedback("");
      setDesignFirstRevisionFeedback("");
      setDesignFirstSourceMode(false);
      setAiResult(null);
      setPendingAiResult(null);
      setPendingAiGenerationRunId(null);
      setAiFailure(null);
      if (run.status === "SUCCEEDED") {
        if (moduleRouteRef.current.view === "generation" && new URLSearchParams(window.location.search).get("run_id") === run.run_id) {
          // WHY: A submitted Design-first brief is already preserved on the Run. Keep any unrelated editor state in memory, but do not block the result review on a stale dirty ref.
          navigateToModule("review", {focus: null, skipUnsavedConfirmation: true});
        }
        setNotice(run.source_fingerprint !== expectedFingerprint
          ? "已恢复该角色的历史策划方案；来源版本已变化，仅供只读查看，不能写入当前 Draft。"
          : proposal?.design_status === "CONFIRMED"
            ? "策划方案已确认并保存到 Authoring Draft；机制尚未工程化，Runtime 未编译或验证。"
            : proposal?.design_status === "REJECTED"
              ? "策划方案已拒绝；原始内容和 Run 审计仍保留，Draft 未修改。"
              : "完整策划方案已生成，待人工审核；尚未写入 Draft，也未进行 Runtime 编译。 ");
      } else if (run.status === "FAILED") {
        setNotice(null);
        setError(run.error?.message ?? "Design-first 策划生成失败；现有 Draft 未修改。 ");
      } else if (run.status === "CANCELLED") {
        setNotice("策划任务已取消；已完成的 Stage A 保留，现有 Draft 未修改。 ");
      }
      return;
    }
    if (run.generation_mode === "authoring_direct") {
      setError(null);
      setAiResult(null);
      setPendingAiResult(null);
      setAiFailure(null);
      const proposalStatus = run.authoring_direct_proposal?.design_status;
      if (run.status === "SUCCEEDED") {
        const shouldOpenReview = (
          autoReviewRunRef.current === run.run_id
          || (moduleRouteRef.current.view === "generation"
            && new URLSearchParams(window.location.search).get("run_id") === run.run_id)
        ) && proposalStatus === "PENDING_REVIEW";
        if (autoReviewRunRef.current === run.run_id) autoReviewRunRef.current = null;
        if (shouldOpenReview) {
          navigateToModule("review", {focus: null, skipUnsavedConfirmation: true});
        }
        setNotice(
          proposalStatus === "ACCEPTED"
            ? "策划直出方案已采纳并写入创作草稿。"
            : proposalStatus === "REJECTED"
              ? "策划直出方案已拒绝；生成记录保留，草稿未修改。"
              : "策划直出完整方案已生成，待你审核采纳；采纳前不修改草稿与 Canon。",
        );
      } else if (run.status === "FAILED") {
        setNotice(null);
        setError(run.error?.message ?? "策划直出生成失败；已完成阶段已保留，可从中断处继续。");
      } else if (run.status === "CANCELLED") {
        setNotice("策划直出任务已取消；原草稿未修改。");
      }
      return;
    }
    const result = generationResult(run);
    if (result) {
      const explicitGenerationPage = moduleRouteRef.current.view === "generation"
        && new URLSearchParams(window.location.search).get("run_id") === run.run_id;
      const shouldOpenReview = (autoReviewRunRef.current === run.run_id || explicitGenerationPage)
        && run.status === "SUCCEEDED"
        && !run.audits.some((entry) => entry.stage === "v6_candidate_acceptance" || entry.stage === "v6_candidate_review")
        && run.generation_contract === V6_UNIFIED_GENERATION_CONTRACT;
      if (autoReviewRunRef.current === run.run_id) autoReviewRunRef.current = null;
      setAiResult(result);
      setPendingAiGenerationRunId(run.run_id);
      const baseline = resolveGenerationReviewBaseline(run, requestSnapshot);
      setPendingAiBaseKit(baseline?.kit ?? null);
      setPendingAiBaseKitSource(baseline?.source ?? null);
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
      if (shouldOpenReview) {
        // The submitted instructions are already durable on this Run. No intermediate Draft save is required.
        navigateToModule("review", {focus: null, skipUnsavedConfirmation: true});
      }
      const executionStatus = run.stage_status.mechanism_validation;
      const executionNotice = executionStatus === "MECHANISM_VERIFIED"
        ? "完整技能组已有匹配当前版本的机制验证证据，仍待人工审核。"
        : "技能、数值和命座已生成，实战效果仍待验证。";
       if (run.generation_contract === V6_UNIFIED_GENERATION_CONTRACT) {
         setNotice(kitEditRevisionRef.current !== expectedEditRevision
           ? `完整候选已生成；生成期间作品有修改，候选需要重新审核。${executionNotice}当前作品没有被改写。`
           : `${executionNotice}请核对后采纳，原稿仍保留。`);
       } else {
         setNotice(kitEditRevisionRef.current !== expectedEditRevision
           ? `提案已完成；生成期间草稿有修改。${executionNotice}接受后会按完整范围替换并保存当前工作草稿。`
           : `${executionNotice}接受后会替换并保存整个工作草稿。`);
       }
      return;
    }
    if (run.status === "INTERRUPTED_UNKNOWN") {
      setError(null);
      setAiFailure(null);
      setNotice(run.status_evidence?.source === "TERMINAL_WRITE_DIAGNOSTIC"
        ? `任务状态未确认：SQLite 仍保存为 ${run.persisted_status ?? "RUNNING"}，终态写入失败；系统没有自动恢复或重试。`
        : "任务状态未确认：Provider 调用结果未知；系统没有自动恢复或重试。请核对任务审计。 ");
    } else if (run.status === "FAILED") {
      if (["skill_mechanics", "numeric_constellations", "compile", "mechanism_validation"].includes(run.current_stage)) {
        setError(null);
      } else {
        setError(skillRunErrorText(run));
      }
      setAiFailure(null);
      setNotice(null);
    } else if (run.status === "CANCELLED") {
      setNotice("后续生成阶段已取消；已完成内容仍保留，当前草稿未修改。 ");
    }
  }, [navigateToModule]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (skillRestoreRetryTimerRef.current !== null) {
        window.clearTimeout(skillRestoreRetryTimerRef.current);
        skillRestoreRetryTimerRef.current = null;
      }
      rosterLoadOperationRef.current += 1;
      rosterControllerRef.current?.abort();
    };
  }, []);

  const loadCharacter = useCallback(async (
    characterId: string,
    options: {preserveRequestedDraft?: boolean} = {},
  ) => {
    if (!(await confirmDiscardUnsavedWork())) return;
    const previousCharacterId = selectedCharacterIdRef.current;
    draftLoadOperationRef.current += 1;
    authoringDraftLoadRef.current = null;
    selectedCharacterIdRef.current = characterId;
    setBusy(true);
    setError(null);
    setNotice(null);
    let loaded = false;
    const resetCurrentDesign = () => {
      historicalRunLoadOperationRef.current += 1;
      kitEditRevisionRef.current += 1;
      setDraftLoadFailure(null);
      setDraftRecord(null);
      setPersistedV6Candidate(null);
      setCandidateDiscoveryError(null);
      setDirectAuthoringDraft(null);
      setSelectedAuthoringDraftId("");
      setKit(null);
      kitRef.current = null;
      setBaselineKit(null);
      setSaveState("idle");
      setPendingAiResult(null);
      setPendingAiGenerationRunId(null);
      setPendingAiScope(null);
      setPendingAiBaseKit(null);
      setPendingAiBaseKitSource(null);
      setGenerationRun(null);
      setDesignFirstSourceRunId("");
      setDesignFirstMarkdown("");
      setSelectedV6RunId(null);
      setAuthoringWorkflow(null);
      setGuidedCompletionRequest(null);
      setGuidedProgress(null);
      setGuidedCancelSignal(0);
      setCharacterContext({});
      setCreativeContextStatus(null);
    };
    try {
      // A local candidate only has a saved kit. Looking it up in the Canon
      // roster first reports a spurious 422 on every restore.
      const requestedDraftId = options.preserveRequestedDraft
        ? new URLSearchParams(window.location.search).get("draft_id")
        : null;
      if (characterId.startsWith("combat_candidate_")) {
        const saved = (await apiClient.listCombatSkillKitDrafts()).drafts.find((item) => item.character_id === characterId);
        if (!saved) throw new Error("没有找到该本地角色的技能组草稿。");
        const record = await apiClient.getCombatSkillKitDraft(saved.draft_id);
        if (selectedCharacterIdRef.current !== characterId) return;
        if (record.character_id !== characterId || record.draft_id !== saved.draft_id) {
          throw new Error("本地角色与草稿不匹配，已阻止打开其他角色的草稿。");
        }
        resetCurrentDesign();
        replaceKit(record.kit);
        setBaselineKit(record.kit);
        setDraftRecord(record);
        setEvaluation(record.review);
        replaceCombatContextQuery(characterId, requestedDraftId ?? record.draft_id);
        setNotice(`已重新打开本地新角色草稿 · 修订 ${record.revision}`);
      } else {
        const response = await apiClient.getCombatDesignerCharacter(characterId);
        if (selectedCharacterIdRef.current !== characterId) return;
        resetCurrentDesign();
        replaceKit(response.kit);
        setBaselineKit(response.kit);
        setCharacterContext(response.character_context);
        setCreativeContextStatus(response.creative_context_status ?? null);
        replaceCombatContextQuery(characterId, requestedDraftId);
        setNotice(`已读取 ${response.display_name} · Canon ${response.source_fingerprint.slice(0, 12)}`);
      }
      rememberSelectedCharacter(characterId);
      setInvalidEditorIds(new Set());
      setWritebackPreview(null);
      setWritebackConfirmed(false);
      setAiResult(null);
      setTeamCharacterIds([characterId]);
      loaded = true;
    } catch (caught) {
      if (selectedCharacterIdRef.current === characterId) {
        setError(safeMessage(caught, "无法读取角色战斗资料或本地草稿。"));
      }
    } finally {
      // Publish the role only after its source read settles, so the draft-ID
      // restore effect cannot race a late response into the editor.
      if (selectedCharacterIdRef.current === characterId) {
        if (loaded) {
          setSelectedCharacterId(characterId);
        } else {
          selectedCharacterIdRef.current = previousCharacterId;
        }
        setLoading(false);
        setBusy(false);
      }
    }
  }, [replaceCombatContextQuery]);

  useEffect(() => {
    let active = true;
    void apiClient.getLLMProviderSettings().then((settings) => {
      if (active) setProviderSettings(settings);
    }).catch((caught: unknown) => {
      if (active) setProviderSettingsError(safeMessage(caught, "无法读取真实模型配置。"));
    });
    void apiClient.getCombatProviderBudgetStatus().then((status) => {
      if (active) setProviderBudgetStatus(status);
    }).catch((caught: unknown) => {
      if (active) setProviderBudgetError(safeMessage(caught, "无法验证 Provider 传输预算保护。生成入口已禁用。"));
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!selectedCharacterId || !baselineKit || loading) return;
    // Wait for a list read in flight, but a list failure must not hide an
    // already accepted background task for this character.
    if (authoringDraftListStatus === "loading") return;
    const requestedDraftId = new URLSearchParams(window.location.search).get("draft_id");
    const requestedRunId = new URLSearchParams(window.location.search).get("run_id");
    const characterId = selectedCharacterId;
    const fingerprint = baselineKit.source_fingerprint;
    const revisionAtRestore = kitEditRevisionRef.current;
    const requestedAuthoringDraft = requestedDraftId
      ? authoringDrafts.some((item) => item.draft_id === requestedDraftId)
      : false;
    const requestedSkillKitDraft = requestedDraftId
      ? drafts.some((item) => item.draft_id === requestedDraftId)
      : false;
    // The Run and URL-selected Draft restore independently. Let the explicit
    // Draft finish loading first so its reset cannot unmount candidate review.
    if (
      (requestedAuthoringDraft && directAuthoringDraft?.draft_id !== requestedDraftId)
      || (requestedSkillKitDraft && draftRecord?.draft_id !== requestedDraftId)
    ) return;
    const key = `combat-skillkit-generation:${characterId}`;
    const sessionRunId = sessionStorage.getItem(key);
    let savedRunId = requestedRunId ?? sessionRunId;
    const explicitRunSelection = requestedRunId !== null;
    const providerFallbackTask = !savedRunId ? getLatestSkillTaskForCharacter(characterId) : null;
    if (!savedRunId && providerFallbackTask) savedRunId = providerFallbackTask.runId;
    const providerRunSelection = requestedRunId === null && sessionRunId === null && savedRunId !== null;
    const sessionRunSelection = requestedRunId === null && sessionRunId !== null;
    const existingRunMatchesSelection = Boolean(savedRunId
      && generationRun?.character_id === characterId
      && generationRun.run_id === savedRunId
      && (!explicitRunSelection || generationRun.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
        && (generationRun.generation_mode === "design_first"
          ? designFirstRunCanBeViewedForCharacter(generationRun, characterId)
          : v6ReviewRunMatchesScope(
            generationRun,
            characterId,
            directAuthoringDraft?.draft_id ?? null,
            baselineKit?.source_fingerprint ?? null,
          )))
      && (explicitRunSelection || generationRun?.generation_mode !== "design_first"
        || v6ReviewRunMatchesScope(
          generationRun,
          characterId,
          directAuthoringDraft?.draft_id ?? null,
          baselineKit?.source_fingerprint ?? null,
        )));
    const isCurrentCharacter = () => mountedRef.current && selectedCharacterIdRef.current === characterId;
    if (existingRunMatchesSelection) {
      const existingRun = generationRun;
      if (existingRun && (existingRun.status === "QUEUED" || existingRun.status === "RUNNING")) {
        trackSkillRun(existingRun, {
          characterId,
          characterLabel: kit?.display_name ?? null,
          source: "restored",
        });
        if (!generationPollsRef.current.has(existingRun.run_id)) {
          generationPollsRef.current.add(existingRun.run_id);
          void pollGenerationRun(existingRun.run_id, characterId, isCurrentCharacter)
            .then((latest) => {
              if (isCurrentCharacter() && latest.status !== "QUEUED" && latest.status !== "RUNNING") {
                acceptGenerationRun(latest, characterId, fingerprint, revisionAtRestore);
              }
            })
            .catch((caught: unknown) => {
              if (isCurrentCharacter()) {
                setNotice(safeMessage(caught, "未能查询任务状态；任务跟踪已保留，没有重新提交请求。"));
              }
            })
            .finally(() => {
              generationPollsRef.current.delete(existingRun.run_id);
            });
        }
      }
      return;
    }
    const isCurrentRestoreRequest = () => {
      if (!isCurrentCharacter()) return false;
      if (explicitRunSelection) return new URLSearchParams(window.location.search).get("run_id") === savedRunId;
      if (sessionStorage.getItem(key) === savedRunId) return true;
      return providerRunSelection && Boolean(savedRunId && getSkillTask(savedRunId)?.runId === savedRunId);
    };
    // A page reload should restore this tab's explicitly submitted legacy full
    // proposal alongside the independently restored draft. The Run stays read
    // only until the user accepts it; an explicit draft URL is never replaced.
    // When a draft already exists, do not guess a different Run via `/latest`.
    if (!savedRunId && (requestedDraftId || hasExistingDraftForSelectedCharacter)) return;
    const restore = async () => {
      let record: CombatDesignerGenerationRun | null = savedRunId
        ? getSkillRun(savedRunId) ?? getSkillTask(savedRunId)?.run ?? null
        : null;
      let transientReadError: unknown = null;
      if (savedRunId && !record) {
        try {
          record = await apiClient.getCombatSkillKitGenerationRun(savedRunId);
        } catch (caught) {
          const notFound = caught instanceof ApiClientError && caught.statusCode === 404;
          if (!notFound) transientReadError = caught;
          record = null;
        }
      }
      if (transientReadError) {
        if (!isCurrentRestoreRequest()) return;
        ensureSkillRun(savedRunId!, {
          characterId,
          characterLabel: kit?.display_name ?? null,
          source: "restored",
        });
        setNotice("生成任务状态暂时无法查询；已保留任务跟踪与恢复记录，稍后自动重试，没有发起新请求。");
        if (skillRestoreRetryTimerRef.current === null) {
          skillRestoreRetryTimerRef.current = window.setTimeout(() => {
            skillRestoreRetryTimerRef.current = null;
            if (mountedRef.current) setSkillRestoreRetryTick((tick) => tick + 1);
          }, 1200);
        }
        return;
      }
      const matchesCurrentCharacterVersion = async (candidate: CombatDesignerGenerationRun | null) => {
        if (!candidate || candidate.character_id !== characterId) return false;
        if (candidate.generation_mode === "design_first") {
          return designFirstRunCanBeViewedForCharacter(candidate, characterId);
        }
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
      if ((!record || !sourceMatches) && !requestedDraftId && !hasExistingDraftForSelectedCharacter && !savedRunId) {
        record = await apiClient.getLatestCombatSkillKitGenerationRun(characterId);
        sourceMatches = await matchesCurrentCharacterVersion(record);
      }
      if (!isCurrentRestoreRequest() || !record) {
        if (isCurrentRestoreRequest() && savedRunId) {
          if (explicitRunSelection) {
            const message = "链接指定的生成 Run 无法读取；未切换到其他候选，也没有发起新请求。";
            setCandidateDiscoveryError(message);
            setNotice(message);
          } else {
            sessionStorage.removeItem(key);
            setNotice("已跳过失效任务缓存；当前没有可恢复的生成任务，没有发起新请求。");
          }
        }
        return;
      }
      if (explicitRunSelection && record.character_id !== characterId) {
        const message = "链接指定的历史方案属于其他角色；没有加载其内容或发起新的模型请求。";
        setCandidateDiscoveryError(message);
        setNotice(message);
        return;
      }
      if (explicitRunSelection && record.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
        && (record.generation_mode === "design_first"
          ? !designFirstRunCanBeViewedForCharacter(record, characterId)
          : !v6ReviewRunMatchesScope(record, characterId, directAuthoringDraft?.draft_id ?? null, baselineKit?.source_fingerprint ?? null))) {
        const message = "链接指定的方案不属于当前角色、草稿或角色版本；没有加载其他方案，也没有重新生成。";
        setCandidateDiscoveryError(message);
        setNotice(message);
        return;
      }
      if (explicitRunSelection && record.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
        && record.workflow_mode !== "legacy_full") {
        const message = "链接指定的 Run 与当前审核契约不兼容；未切换到其他候选。";
        setCandidateDiscoveryError(message);
        setNotice(message);
        return;
      }
      if (
        !explicitRunSelection
        && record.generation_mode === "design_first"
        && (!sessionRunSelection || !v6ReviewRunMatchesScope(
          record,
          characterId,
          directAuthoringDraft?.draft_id ?? null,
          baselineKit?.source_fingerprint ?? null,
        ))
      ) {
        if (sessionRunSelection) sessionStorage.removeItem(key);
        if (generationRun?.run_id === record.run_id) setGenerationRun(null);
        setNotice("历史策划方案仍保留在角色历史列表中；请选择要查看的方案，当前 Draft 不会自动切换。");
        return;
      }
      if (!sourceMatches) {
        if (!isCurrentRestoreRequest()) return;
        if (!explicitRunSelection && savedRunId) sessionStorage.removeItem(key);
        const message = explicitRunSelection
          ? "链接指定的 Run 基于不同的角色版本；未切换到其他候选，也没有发起新请求。"
          : "最近的生成任务基于不同的角色版本；当前草稿没有被覆盖，也没有发起新请求。";
        if (explicitRunSelection) setCandidateDiscoveryError(message);
        setNotice(message);
        return;
      }
      if (!isCurrentRestoreRequest()) return;
      if (
        (requestedDraftId || hasExistingDraftForSelectedCharacter)
        && record.workflow_mode !== "legacy_full"
        && record.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
      ) {
        if (explicitRunSelection) {
          const message = "链接指定的 Run 不符合当前 V6 候选契约；没有切换到其他候选。";
          setCandidateDiscoveryError(message);
          setNotice(message);
        }
        return;
      }
      sessionStorage.setItem(key, record.run_id);
      setGenerationRun(record);
      const restoreMeta = {
        characterId,
        characterLabel: kit?.display_name ?? null,
        source: "restored" as const,
      };
      const isCurrentRestoredRun = () => isCurrentCharacter() && sessionStorage.getItem(key) === record.run_id;
      if (record.status === "QUEUED" || record.status === "RUNNING") {
        trackSkillRun(record, restoreMeta);
        if (generationPollsRef.current.has(record.run_id)) return;
        generationPollsRef.current.add(record.run_id);
        try {
          const latest = await pollGenerationRun(
            record.run_id,
            characterId,
            isCurrentRestoredRun,
          );
          if (isCurrentRestoredRun() && latest.status !== "QUEUED" && latest.status !== "RUNNING") {
            acceptGenerationRun(latest, characterId, fingerprint, revisionAtRestore);
          }
        } finally {
          generationPollsRef.current.delete(record.run_id);
        }
      } else {
        trackSkillRun(record, restoreMeta, {confirmed: true});
        if (sessionStorage.getItem(`${key}:dismissed`) !== record.run_id) {
          acceptGenerationRun(record, characterId, fingerprint, revisionAtRestore);
        }
      }
    };
    void restore().catch((caught: unknown) => {
      if (isCurrentRestoreRequest()) {
        const message = safeMessage(caught, explicitRunSelection
          ? "无法恢复链接指定的 Run；没有切换到其他候选或重新提交模型请求。"
          : "未能恢复上次生成任务状态；没有重新提交模型请求。");
        if (explicitRunSelection) setCandidateDiscoveryError(message);
        setNotice(message);
      }
    });
  }, [selectedCharacterId, baselineKit?.source_fingerprint, pollGenerationRun, acceptGenerationRun, authoringDraftListStatus, authoringDrafts, drafts, directAuthoringDraft?.draft_id, draftRecord?.draft_id, hasExistingDraftForSelectedCharacter, loading, generationRun?.run_id, generationRun?.character_id, generationRun?.generation_contract, skillRestoreRetryTick, trackSkillRun, ensureSkillRun, getSkillRun, getSkillTask, getLatestSkillTaskForCharacter, kit?.display_name]);

  // Use the same scope for discovery and display. List metadata updates must
  // not cancel an in-flight lookup or start another request for the same work.
  const repairRequestedDraftId = typeof window === "undefined"
    ? null
    : new URLSearchParams(window.location.search).get("draft_id");
  const candidateLookupDraftId = directAuthoringDraft?.character_id === selectedCharacterId
    ? directAuthoringDraft.draft_id : null;
  const candidateSource = baselineKit?.source_fingerprint;
  const activeCandidateLookupKey = selectedCharacterId
    ? candidateLookupKey(selectedCharacterId, candidateLookupDraftId, candidateSource ?? null, repairRequestedDraftId)
    : null;
  const waitingForRequestedDraft = Boolean(repairRequestedDraftId
    && candidateLookupDraftId !== repairRequestedDraftId && draftRecord?.draft_id !== repairRequestedDraftId);
  const needsDraftSelection = !candidateLookupDraftId && hasAuthoringDraftForCharacter;

  useEffect(() => {
    let active = true;
    const updateLookup = (status: CandidateLookupStatus) => {
      setCandidateLookup((current) => current.key === activeCandidateLookupKey && current.status === status
        ? current : {key: activeCandidateLookupKey, status});
    };
    const frame = window.requestAnimationFrame(() => {
      if (!selectedCharacterId) {
        updateLookup("idle");
        return;
      }
      if (candidateSource === undefined || loading || authoringDraftListStatus === "loading") {
        updateLookup("loading");
        return;
      }
      if (authoringDraftListStatus === "error") {
        updateLookup("failed");
        setCandidateDiscoveryError("已保存作品列表读取失败；暂时无法确认候选归属。请重试加载。");
        return;
      }
      if (waitingForRequestedDraft) {
        updateLookup("loading");
        return;
      }
      // Unbound Runs cannot be attached to a saved work by guesswork.
      if (needsDraftSelection) {
        updateLookup("needs_draft");
        setPersistedV6Candidate(null);
        return;
      }
      updateLookup("loading");
      setCandidateDiscoveryError(null);
      void apiClient.getLatestCombatSkillKitGenerationRun(selectedCharacterId, {
        draftId: candidateLookupDraftId, sourceFingerprint: candidateSource,
      }).then((candidate) => {
        if (!active || selectedCharacterIdRef.current !== selectedCharacterId) return;
        setPersistedV6Candidate(candidate?.character_id === selectedCharacterId
          && candidate.generation_contract === V6_UNIFIED_GENERATION_CONTRACT ? candidate : null);
        updateLookup("loaded");
      }).catch((caught: unknown) => {
        if (!active || selectedCharacterIdRef.current !== selectedCharacterId) return;
        setCandidateDiscoveryError(safeMessage(caught, "待审核候选读取失败；请刷新重试，没有发起模型调用。"));
        updateLookup("failed");
      });
    });
    return () => {
      active = false;
      window.cancelAnimationFrame(frame);
    };
  }, [selectedCharacterId, activeCandidateLookupKey, candidateLookupDraftId, candidateSource,
    authoringDraftListStatus, waitingForRequestedDraft, needsDraftSelection, directAuthoringDraft?.revision,
    generationRun?.revision, loading]);

  useEffect(() => {
    let activeRequest = true;
    queueMicrotask(() => {
    if (!activeRequest) return;
    const params = new URLSearchParams(window.location.search);
    const requestedId = params.get("character_id");
    const requestedDraftId = params.get("draft_id");
    const rememberedId = requestedId || requestedDraftId ? null : readRememberedCharacterId();
    const rememberedLocalCandidate = rememberedId?.startsWith("combat_candidate_") ?? false;
    const rosterPromise = loadRoster();
    const draftsPromise = refreshDrafts();

    // The draft restore effect checks the exact candidate and draft IDs.
    // Opening a default local kit here could race it and show another revision.
    const explicitLocalDraft = requestedDraftId && requestedId?.startsWith("combat_candidate_");
    if (requestedId && !explicitLocalDraft) void loadCharacter(requestedId, {preserveRequestedDraft: Boolean(requestedDraftId)});
    else if (rememberedId && !rememberedLocalCandidate) void loadCharacter(rememberedId);

    void Promise.allSettled([rosterPromise, draftsPromise]).then(([rosterResult, draftsResult]) => {
      if (!activeRequest) return;
      setLoading(false);

      const loadedRoster = rosterResult.status === "fulfilled" ? rosterResult.value : null;
      const loadedDrafts = draftsResult.status === "fulfilled" ? draftsResult.value : null;
      if (requestedId || requestedDraftId) return;

      if (rememberedId) {
        if (loadedDrafts) {
          const staleSelection = missingRememberedDraftSelection(
            rememberedId,
            loadedDrafts.drafts,
            loadedDrafts.authoring_drafts ?? [],
          );
          setStaleRememberedDraft(staleSelection ? {characterId: rememberedId, selection: staleSelection} : null);
        }
        if (rememberedLocalCandidate) {
          const localDraftExists = loadedDrafts?.drafts.some((item) => item.character_id === rememberedId);
          if (localDraftExists) void loadCharacter(rememberedId);
          else if (draftsResult.status === "rejected") {
            setError("上次选择的本地角色草稿列表读取失败；没有切换到其他角色。请重试读取草稿列表。");
          } else {
            setError("上次记住的本地角色草稿已不存在；没有切换到其他角色。请从角色列表重新选择。");
          }
        }
        return;
      }

      // Do not choose another role when the roster failed. A successful list
      // may still provide the existing empty-state default for first visits.
      const firstId = loadedRoster?.characters[0]?.character_id
        ?? (loadedRoster ? loadedDrafts?.drafts[0]?.character_id : undefined);
      if (firstId) {
        if (loadedDrafts) {
          const staleSelection = missingRememberedDraftSelection(
            firstId,
            loadedDrafts.drafts,
            loadedDrafts.authoring_drafts ?? [],
          );
          setStaleRememberedDraft(staleSelection ? {characterId: firstId, selection: staleSelection} : null);
        }
        void loadCharacter(firstId);
      }
    });

    });
    return () => {
      activeRequest = false;
    };
  }, [loadCharacter, loadRoster, refreshDrafts]);

  const quickFinalizeAndPublishFromOverview = useCallback(async (
    targetDraft: AuthoringDraftRecord & {character_id: string; run_id: string | null},
  ) => {
    if (busy || savedAuthoringEditorDirty) {
      setNotice("请先保存当前未保存修改，再执行一键定稿并写入正式角色库（Canon）。");
      return;
    }
    const roleName = targetDraft.draft.character_name || "当前角色";
    const promptText = targetDraft.creative_finalized
      ? `确认将「${roleName}」已定稿的战斗定位、技能设计、六命座与 1–15 级数值写入正式角色库（characters.yaml 的 combat.creative_design）？\n\n注：此操作只写入已审核的策划定稿（显式标记 Runtime 未验证），不会覆盖或伪造可执行 Runtime 代码。`
      : `确认完成「${roleName}」的创作定稿，并立即写入正式角色库（characters.yaml 的 combat.creative_design）？\n\n注：Runtime 缺口将记为后续工程化待办，不会覆盖或伪造可执行 Runtime 代码。`;
    if (!window.confirm(promptText)) return;
    setBusy(true);
    try {
      let current: AuthoringDraftRecord & {character_id: string; run_id: string | null} = targetDraft;
      if (!current.creative_finalized) {
        const finResp = await fetch(
          `/api/combat-designer/authoring-drafts/${encodeURIComponent(current.draft_id)}/finalize`,
          {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              expected_revision: current.revision,
              accept_runtime_gaps: true,
            }),
          },
        );
        const finBody = await finResp.json().catch(() => null) as ((AuthoringDraftRecord & {
          character_id?: string;
          run_id?: string | null;
          error?: {message?: string};
        }) | null);
        if (!finResp.ok || !finBody || !("draft_id" in finBody)) {
          throw new Error(finBody?.error?.message ?? `创作定稿失败（HTTP ${finResp.status}）；正式角色库未修改。`);
        }
        current = {
          ...finBody,
          character_id: finBody.character_id ?? current.character_id,
          run_id: finBody.run_id ?? current.run_id,
        };
        setDirectAuthoringDraft(current);
      }
      const pubResp = await fetch(
        `/api/combat-designer/authoring-drafts/${encodeURIComponent(current.draft_id)}/publish-creative-design`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            expected_revision: current.revision,
            confirmation: "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
          }),
        },
      );
      const pubBody = await pubResp.json().catch(() => null) as ((AuthoringDraftRecord & {
        character_id?: string;
        run_id?: string | null;
        error?: {message?: string};
      }) | null);
      if (!pubResp.ok || !pubBody || !("draft_id" in pubBody)) {
        throw new Error(pubBody?.error?.message ?? `写入正式角色库失败（HTTP ${pubResp.status}）；创作定稿已保存，可再次点击写入。`);
      }
      const published = {
        ...pubBody,
        character_id: pubBody.character_id ?? current.character_id,
        run_id: pubBody.run_id ?? current.run_id,
      };
      setDirectAuthoringDraft(published);
      setSavedAuthoringEditorDirty(false);
      void refreshDrafts();
      setNotice(`已将「${roleName}」定稿并写入正式角色库（Canon）！定位、技能、六命座与 1–15 级数值均已落盘。`);
    } catch (caught) {
      setNotice(safeMessage(caught, "定稿或写入正式角色库失败；原正式角色库未修改。"));
    } finally {
      setBusy(false);
    }
  }, [busy, refreshDrafts, savedAuthoringEditorDirty]);

  const openDraft = useCallback(async (
    draftId: string,
    expectedCharacterId?: string | null,
  ) => {
    if (!(await confirmDiscardUnsavedWork())) return;
    const operationId = ++draftLoadOperationRef.current;
    const expectedCharacter = expectedCharacterId === undefined
      ? selectedCharacterIdRef.current || null
      : expectedCharacterId;
    setSelectedV6RunId(null);
    const isCurrentOperation = () => draftLoadOperationRef.current === operationId;
    setDraftLoadFailure({kind: "skillkit", draftId, characterId: expectedCharacter, status: "loading"});
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const record = await apiClient.getCombatSkillKitDraft(draftId);
      if (!isCurrentOperation()) return;
      if (expectedCharacter && record.character_id !== expectedCharacter) {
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
      const runtimeAuthoringSource = asRecord(record.kit.authoring_source);
      const isCompiledRuntimeCandidate = typeof runtimeAuthoringSource?.authoring_draft_id === "string";
      if (isCompiledRuntimeCandidate) {
        // WHY: A compiled Runtime candidate is a separate SkillKit Draft, not
        // the generation Run that produced its Authoring Draft. Clear the old
        // tab-local Run pointer before the restore effect can select it again.
        sessionStorage.removeItem(`combat-skillkit-generation:${record.character_id}`);
      }
      kitEditRevisionRef.current += 1;
      setPendingAiResult(null);
      setPendingAiGenerationRunId(null);
      setPendingAiScope(null);
      setPendingAiBaseKit(null);
      setPendingAiBaseKitSource(null);
      setGenerationRun(null);
      setDesignFirstSourceRunId("");
      setDesignFirstMarkdown("");
      setAuthoringWorkflow(null);
      setDirectAuthoringDraft(null);
      setSelectedAuthoringDraftId("");
      setGuidedCompletionRequest(null);
      setGuidedProgress(null);
      setGuidedCancelSignal(0);
      setCharacterContext({});
      setCreativeContextStatus(null);
      authoringDraftLoadRef.current = null;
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
      replaceCombatContextQuery(
        record.character_id,
        record.draft_id,
        isCompiledRuntimeCandidate ? null : undefined,
      );
      setStaleRememberedDraft(null);
      if (!isCompiledRuntimeCandidate) {
        rememberLastSavedDraft(record.character_id, {kind: "skillkit", draftId: record.draft_id});
      }
      setDraftLoadFailure(null);
      setNotice(profileStatusNotice ?? (isCompiledRuntimeCandidate
        ? "当前查看的是编译出的 Runtime 候选（只读）；如需写入正式角色库（Canon）或修改设计，请切回原创作草稿。"
        : `已打开技能组草稿 · ${skillKitReviewStateLabel(record.review_state)}`));
    } catch (caught) {
      if (isCurrentOperation()) {
        const message = safeSavedDraftLoadMessage(caught, "无法打开战斗技能组草稿。");
        setDraftLoadFailure((current) => current?.draftId === draftId
          ? {...current, status: "failed", message}
          : current);
        setError(message);
      }
    } finally {
      if (isCurrentOperation()) {
        setLoading(false);
        setBusy(false);
      }
    }
  }, [confirmDiscardUnsavedWork, replaceCombatContextQuery]);

  const openAuthoringDraft = useCallback(async (
    draftId: string,
    expectedCharacterId?: string | null,
    skipUnsavedConfirmation = false,
  ) => {
    if (!skipUnsavedConfirmation && !(await confirmDiscardUnsavedWork())) return;
    const operationId = ++draftLoadOperationRef.current;
    const expectedCharacter = expectedCharacterId === undefined
      ? selectedCharacterIdRef.current || null
      : expectedCharacterId;
    const isCurrentOperation = () => draftLoadOperationRef.current === operationId;
    const currentUrl = new URL(window.location.href);
    const draftScopeChanged = currentUrl.searchParams.get("character_id") !== expectedCharacter
      || currentUrl.searchParams.get("draft_id") !== draftId;
    if (draftScopeChanged) setSelectedV6RunId(null);
    // Move URL ownership before the request so a pending restore effect cannot
    // re-open an older, slower draft after the user selected a newer one.
    if (expectedCharacter) replaceCombatContextQuery(expectedCharacter, draftId);
    setDraftLoadFailure({kind: "authoring", draftId, characterId: expectedCharacter, status: "loading"});
    authoringDraftLoadRef.current = draftId;
    setBusy(true);
    setError(null);
    setNotice(null);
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
      if (!record.validation
        || record.validation.revision !== record.revision
        || !Array.isArray(record.validation.issues)) {
        throw new Error("草稿校验结果与当前修订不匹配；没有显示过期诊断。");
      }
      if (expectedCharacter && record.character_id !== expectedCharacter) {
        throw new Error("所选草稿与当前角色不匹配；已阻止读取其他角色的草稿。");
      }
      if (!isCurrentOperation()) return;

      // Keep Canon as reference context only after the saved artifact has been
      // read. A failed draft read must never leave that kit in the editor.
      let contextUnavailable = false;
      let characterResponse: Awaited<ReturnType<typeof apiClient.getCombatDesignerCharacter>> | null = null;
      if (!record.character_id.startsWith("combat_candidate_")) {
        try {
          characterResponse = await apiClient.getCombatDesignerCharacter(record.character_id);
        } catch {
          contextUnavailable = true;
        }
      }
      if (!isCurrentOperation()) return;

      const candidate = record.linked_generation_run;
      const linkedRun = candidate
        && candidate.character_id === record.character_id
        && candidate.run_id === record.draft.run_id
        ? candidate
        : null;
      const generatedLocalKit = record.character_id.startsWith("combat_candidate_")
        && linkedRun?.status === "SUCCEEDED"
        && linkedRun.final_kit?.character_id === record.character_id
        ? linkedRun.final_kit
        : null;

      selectedCharacterIdRef.current = record.character_id;
      kitEditRevisionRef.current += 1;
      setDraftRecord(null);
      setGenerationRun(null);
      setDesignFirstSourceRunId("");
      setDesignFirstMarkdown("");
      setAuthoringWorkflow(null);
      setEvaluation(null);
      setPendingAiResult(null);
      setPendingAiGenerationRunId(null);
      setPendingAiScope(null);
      setPendingAiBaseKit(null);
      setPendingAiBaseKitSource(null);
      setGuidedCompletionRequest(null);
      setGuidedProgress(null);
      setGuidedCancelSignal(0);
      setSelectedCharacterId(record.character_id);
      rememberSelectedCharacter(record.character_id);
      if (characterResponse) {
        replaceKit(characterResponse.kit);
        setBaselineKit(characterResponse.kit);
      } else if (generatedLocalKit) {
        // Local new-character Authoring Drafts have no Canon character endpoint.
        // The linked successful Generation Run is the persisted source for their SkillKit.
        replaceKit(generatedLocalKit);
        setBaselineKit(generatedLocalKit);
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
      replaceCombatContextQuery(record.character_id, draftId);
      setTeamCharacterIds([record.character_id]);
      const rememberedRunId = sessionStorage.getItem(`combat-skillkit-generation:${record.character_id}`);
      // A newer candidate may target this Draft while its original Run remains
      // linked. Wait for the existing restore path to verify the tab's Run;
      // briefly showing the original Run would reset an in-progress review.
      if (!rememberedRunId || rememberedRunId === linkedRun?.run_id) {
        setGenerationRun(linkedRun);
      }
      // Blank redesigns and copies have local IDs and never required a generation run.
      const localDraft = record.draft.run_id.startsWith("redesign-") || record.draft.run_id.startsWith("copy-");
      const draftNotice = linkedRun || record.draft.design_first_plan || localDraft
        ? "已打开已保存的 Combat 创作草稿。"
        : "已恢复已保存的 Combat 创作草稿；历史任务不可用，仍可继续手动编辑并保存。";
      setNotice(contextUnavailable
        ? `${draftNotice} 当前人物参考资料暂不可用；原草稿仍可继续编辑。`
        : draftNotice);
    } catch (caught) {
      if (isCurrentOperation()) {
        const message = safeAuthoringDraftLoadMessage(caught);
        setDraftLoadFailure((current) => current?.draftId === draftId
          ? {...current, status: "failed", message}
          : current);
        setError(message);
      }
    } finally {
      if (isCurrentOperation()) {
        setLoading(false);
        setBusy(false);
      }
    }
  }, [confirmDiscardUnsavedWork, replaceCombatContextQuery]);

  const storeAuthoringDraftName = async (draftId: string, rawName: string): Promise<boolean> => {
    const name = rawName.trim();
    if (!name || name.length > 80) {
      setError("草稿名称需要为 1–80 个字符。 ");
      return false;
    }
    const current = directDraftForCharacter;
    if (!current || current.draft_id !== draftId || savedAuthoringEditorDirty || creativeBriefDirty) {
      setError("请先保存当前修改，再重命名方案；草稿内容没有变化。 ");
      return false;
    }
    const characterId = current.character_id;
    try {
      const saved = await apiClient.renameCombatAuthoringDraft(draftId, current.revision, name);
      syncSavedAuthoringDraft(saved);
      await refreshDrafts();
      if (selectedCharacterIdRef.current === characterId
        && new URLSearchParams(window.location.search).get("draft_id") === draftId) {
        setError(null);
      }
      return true;
    } catch {
      if (selectedCharacterIdRef.current === characterId
        && new URLSearchParams(window.location.search).get("draft_id") === draftId) {
        setError("草稿名称未能保存；原名称和设计内容保持不变。请重新载入后重试。 ");
      }
      return false;
    }
  };

  const createBlankAuthoringDraft = async () => {
    if (!selectedCharacterId || busy || generationActive) return;
    const alreadyStarted = authoringDrafts.some((draft) => draft.character_id === selectedCharacterId)
      || drafts.some((draft) => draft.character_id === selectedCharacterId);
    const currentFinal = selectedDesignStatus === "CANON_FINALIZED";
    if ((currentFinal || alreadyStarted) && !window.confirm(currentFinal
      ? "该角色的正式策划已定稿。确认另外创建一份空白方案？"
      : "该角色已有保存的方案。确认另建一份空白草稿？")) return;
    if (!(await confirmDiscardUnsavedWork())) return;
    setBusy(true);
    setError(null);
    try {
      const created = await apiClient.createCombatAuthoringDraft(selectedCharacterId);
      await refreshDrafts();
      await openAuthoringDraft(created.draft_id, selectedCharacterId, true);
    } catch (caught) {
      setError(safeMessage(caught, "新建空白草稿失败；没有调用 AI。 "));
    } finally {
      setBusy(false);
    }
  };

  const copyCurrentAuthoringDraft = async () => {
    const current = directDraftForCharacter;
    if (!current || busy || generationActive || !(await confirmDiscardUnsavedWork())) return;
    setBusy(true);
    setError(null);
    try {
      const sourceName = current.draft.display_name?.trim()
        || legacyAuthoringDraftNames[current.draft_id]?.trim()
        || current.draft.skills.basic_attack?.name.trim()
        || `${current.draft.character_name || "角色"} · 方案`;
      const copyName = `${sourceName} · 副本`.slice(0, 80);
      const created = await apiClient.copyCombatAuthoringDraft(current.draft_id, current.revision, copyName);
      await refreshDrafts();
      await openAuthoringDraft(created.draft_id, current.character_id, true);
    } catch (caught) {
      setError(safeMessage(caught, "复制草稿失败；原草稿保持不变。 "));
    } finally {
      setBusy(false);
    }
  };

  const deleteCurrentAuthoringDraft = async () => {
    const current = directDraftForCharacter;
    if (!current || busy || generationActive || !(await confirmDiscardUnsavedWork())) return;
    const characterId = current.character_id ?? selectedCharacterId;
    if (!characterId) return;
    const displayName = current.draft.display_name?.trim()
      || legacyAuthoringDraftNames[current.draft_id]?.trim()
      || current.draft.skills.basic_attack?.name.trim()
      || `${current.draft.character_name || "角色"} · 方案`;
    setDeleteDraftTarget({
      draftId: current.draft_id,
      characterId,
      revision: current.revision,
      displayName,
    });
  };

  const confirmDeleteAuthoringDraft = async () => {
    const target = deleteDraftTarget;
    if (!target || busy || generationActive) return;
    setBusy(true);
    setError(null);
    try {
      await apiClient.deleteCombatAuthoringDraft(target.draftId, target.revision);
      setRenamingAuthoringDraftId("");
      const refreshed = await refreshDrafts();
      const remaining = (refreshed.authoring_drafts ?? [])
        .filter((item) => item.character_id === target.characterId)
        .sort((left, right) => right.updated_at.localeCompare(left.updated_at));
      if (remaining.length > 0) {
        await openAuthoringDraft(remaining[0].draft_id, target.characterId, true);
      } else {
        setSelectedAuthoringDraftId("");
        setDirectAuthoringDraft(null);
        setDraftRecord(null);
        setAuthoringWorkflow(null);
        setGenerationRun(null);
        setSelectedV6RunId(null);
        setDesignFirstSourceRunId("");
        setDesignFirstMarkdown("");
        replaceCombatContextQuery(target.characterId, null);
        setNotice("草稿已删除；历史生成记录保留。当前角色没有草稿，可以新建空白方案。 ");
      }
    } catch (caught) {
      setError(safeMessage(caught, "删除草稿失败；请重新载入后再试。 "));
    } finally {
      setBusy(false);
      setDeleteDraftTarget(null);
    }
  };

  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
    if (!active) return;
    const params = new URLSearchParams(window.location.search);
    const requestedDraftId = params.get("draft_id");
    if (!requestedDraftId) return;
    // The selected role must finish loading before the URL draft restoration
    // starts; otherwise the role-load reset can race a failed detail read and
    // cause the same draft to be fetched again.
    if (loading) return;
    if (draftLoadFailure?.draftId === requestedDraftId) return;
    if (selectedAuthoringDraftId === requestedDraftId || draftRecord?.draft_id === requestedDraftId) return;
    if (authoringDraftListStatus === "loading") return;
    if (authoringDraftLoadRef.current === requestedDraftId) return;

    const requestedCharacterId = params.get("character_id");
    const authoringDraft = authoringDrafts.find((item) => item.draft_id === requestedDraftId);
    const skillKitDraft = drafts.find((item) => item.draft_id === requestedDraftId);
    if (authoringDraft && requestedCharacterId && authoringDraft.character_id !== requestedCharacterId) {
      const message = "链接中的角色 ID 与草稿所属角色不一致，已阻止打开其他角色的草稿。可返回当前角色草稿列表后重新选择。";
      setDraftLoadFailure({kind: "authoring", draftId: requestedDraftId, characterId: requestedCharacterId, status: "failed", message});
      setError(message);
      setLoading(false);
      return;
    }
    if (skillKitDraft && requestedCharacterId && skillKitDraft.character_id !== requestedCharacterId) {
      const message = "链接中的角色 ID 与草稿所属角色不一致，已阻止打开其他角色的草稿。可返回当前角色草稿列表后重新选择。";
      setDraftLoadFailure({kind: "skillkit", draftId: requestedDraftId, characterId: requestedCharacterId, status: "failed", message});
      setError(message);
      setLoading(false);
      return;
    }
    if (!authoringDraft && !skillKitDraft && authoringDraftListStatus === "loaded") {
      const message = "链接指定的草稿不在已保存列表中；没有打开其他角色或创建新草稿。请重新加载草稿列表后再试。";
      setDraftLoadFailure({kind: "authoring", draftId: requestedDraftId, characterId: requestedCharacterId, status: "failed", message});
      setError(message);
      setLoading(false);
      return;
    }

    authoringDraftLoadRef.current = requestedDraftId;
    const expectedCharacter = requestedCharacterId
      ?? authoringDraft?.character_id
      ?? skillKitDraft?.character_id
      ?? null;
    const restore = authoringDraft || (!skillKitDraft && authoringDraftListStatus === "error")
      ? openAuthoringDraft(requestedDraftId, expectedCharacter)
      : openDraft(requestedDraftId, expectedCharacter);
    void restore.finally(() => {
      if (authoringDraftLoadRef.current === requestedDraftId) {
        authoringDraftLoadRef.current = null;
      }
    });
    });
    return () => { active = false; };
  }, [
    authoringDraftListStatus,
    authoringDrafts,
    draftLoadFailure,
    draftRecord,
    drafts,
    loading,
    openAuthoringDraft,
    openDraft,
    selectedAuthoringDraftId,
  ]);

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
    if (!kit) return false;
    if (hasInvalidEditor) {
      setError("当前技能结构文本有格式错误；修正后才能保存。 ");
      return false;
    }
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
      setNotice("草稿已保存；尚未写入正式世界观。");
      return true;
    } catch (caught) {
      setSaveState(caught instanceof ApiClientError && caught.payload.error.code === "COMBAT_SKILLKIT_CONFLICT" ? "conflict" : "failed");
      setError(safeMessage(caught, "战斗技能组草稿保存失败。"));
      return false;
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
      const result = await apiClient.evaluateCombatSkillKit(kit);
      if (kitEditRevisionRef.current !== requestedRevision || kitRef.current?.character_id !== kit.character_id) {
        setNotice("检查期间技能已修改；旧版本检查结论未应用。 ");
        return;
      }
      setEvaluation(result);
      setWritebackPreview(null);
      setNotice(result.status === "PASS"
        ? "设计检查完成；结果仅供预览，草稿内容和修订未改变。"
        : "检查发现待处理项；草稿仍可保存，检查本身没有写入或改变修订。 ");
    } catch (caught) {
      setError(safeMessage(caught, "设计评估未完成。"));
    } finally {
      setBusy(false);
    }
  };

  const persistReview = async () => {
    if (!draftRecord || hasEdits || hasInvalidEditor) return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.persistCombatSkillKitDraftReview(draftRecord.draft_id, draftRecord.revision);
      if (kitRef.current?.character_id !== draftRecord.character_id) {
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

  const locateEvaluationFinding = (finding: EvaluationFinding) => {
    const target = evaluationEditTarget(finding.field_path);
    if (!target) {
      setNotice("当前能力没有这项问题的安全字段级编辑入口；请查看技术详情确认位置，不会跳到无关文本框。 ");
      return;
    }

    if (!legacyCombinedMode) navigateToModule(moduleViewForPanel(target.panel), {skill: target.slot ?? moduleRoute.skill, focus: null});
    setActivePanel(target.panel);
    if (target.slot) setActiveSkill(target.slot);
    window.requestAnimationFrame(() => {
      const elements = Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-path], [data-editor-id]"));
      const element = elements.find((item) =>
        item.dataset.diagnosticPath === target.diagnosticPath
        || item.dataset.editorId === target.diagnosticPath,
      );
      if (!element) {
        setNotice(`${target.label}目前没有可直接编辑的控件；请查看技术详情中的字段位置。`);
        return;
      }
      const details = element.closest("details");
      if (details instanceof HTMLDetailsElement) details.open = true;
      element.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center"});
      element.classList.add("combat-diagnostic-highlight");
      window.setTimeout(() => element.classList.remove("combat-diagnostic-highlight"), 2200);
      const editable = element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement || element instanceof HTMLSelectElement
        ? element
        : element.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("input, textarea, select");
      editable?.focus();
      setNotice(`已定位到 ${target.label}。修改后保存草稿，再重新运行设计检查。`);
    });
  };

  const persistCreativeBriefToAuthoringDraft = async (brief: string): Promise<boolean> => {
    if (brief.length > 12000) {
      const message = `设计要求最多 12000 字，当前为 ${brief.length} 字；请缩短后再保存。`;
      setBriefLengthError(message);
      return false;
    }
    const run = currentGenerationRun;
    const linkedWorkflowDraft = run
      && authoringWorkflow?.runId === run.run_id
      && authoringWorkflow.hasDraft
      ? workflowDraftForRun
      : null;
    const directDraft = directDraftForCharacter;
    const draftId = linkedWorkflowDraft?.draftId ?? directDraft?.draft_id ?? null;
    const targetCharacterId = directDraft?.character_id ?? selectedCharacterIdRef.current;
    const targetIsStillSelected = () => {
      const params = new URLSearchParams(window.location.search);
      return Boolean(targetCharacterId && draftId)
        && selectedCharacterIdRef.current === targetCharacterId
        && params.get("character_id") === targetCharacterId
        && params.get("draft_id") === draftId;
    };
    const clearPendingBrief = (characterId: string, targetDraftId: string) => {
      try {
        window.localStorage.removeItem(authoringDraftCreativeBriefStorageKey(characterId, targetDraftId));
      } catch {
        setNotice("设计要求已保存；浏览器未能清理本机暂存，已保存草稿仍是当前依据。 ");
      }
    };

    if (!linkedWorkflowDraft && !directDraft) return true;
    const savedBrief = directDraft?.draft.creative_brief
      ?? linkedWorkflowDraft?.creativeBrief
      ?? "";
    if (savedBrief === brief) {
      if (draftId && selectedCharacterId) clearPendingBrief(selectedCharacterId, draftId);
      setBriefSaveBaseline(brief);
      return true;
    }

    try {
      const url = linkedWorkflowDraft && run
        ? `/api/combat-designer/ai/generation-runs/${encodeURIComponent(run.run_id)}/authoring-draft`
        : `/api/combat-designer/authoring-drafts/${encodeURIComponent(draftId!)}`;
      const currentResponse = await fetch(url);
      if (!currentResponse.ok) throw new Error("authoring draft read failed");
      const current = await currentResponse.json() as AuthoringDraftRecord | null;
      if (!current || current.draft_id !== draftId || current.character_id !== targetCharacterId) {
        throw new Error("authoring draft identity changed");
      }
      if ((current.draft.creative_brief ?? "") === brief) {
        const selectionMatches = syncSavedAuthoringDraft(current);
        clearPendingBrief(current.character_id ?? selectedCharacterId, current.draft_id);
        if (selectionMatches) setBriefSaveBaseline(brief);
        return true;
      }

      const baseDraft = current.draft;
      const updatePayload = linkedWorkflowDraft
        ? {expected_revision: current.revision, base_draft: baseDraft, draft: {...baseDraft, creative_brief: brief}}
        : {expected_revision: current.revision, draft: {...baseDraft, creative_brief: brief}};
      const updatedResponse = await fetch(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(updatePayload),
      });
      if (!updatedResponse.ok) throw new Error("authoring draft update failed");
      const updated = await updatedResponse.json() as AuthoringDraftRecord;
      if (updated.draft_id !== draftId || updated.character_id !== targetCharacterId) {
        throw new Error("authoring draft update response identity changed");
      }
      const selectionMatches = syncSavedAuthoringDraft(updated);
      clearPendingBrief(updated.character_id ?? selectedCharacterId, updated.draft_id);
      if (run && selectionMatches && run.character_id === targetCharacterId) {
        setAuthoringWorkflow((snapshot) => snapshot?.runId === run.run_id
          && snapshot.draftId === updated.draft_id
          ? {...snapshot, draftRevision: updated.revision, creativeBrief: brief, finalized: false}
          : snapshot);
      }
      if (selectionMatches) {
        setBriefSaveBaseline(brief);
        setError(null);
        setNotice("设计要求已通过当前 Authoring Draft 修订保存；Canon 状态未改变。 ");
      }
      return true;
    } catch {
      if (targetIsStillSelected()) {
        setError("设计要求未能保存到 Authoring Draft；本机暂存仍保留，草稿没有被覆盖。请刷新前先确认连接或当前修订。");
      }
      return false;
    }
  };

  const saveCreativeBrief = async (brief: string): Promise<boolean> => {
    if (!creativeBriefHasDraftTarget || !creativeBriefDirty || busy) return false;
    const targetCharacterId = selectedCharacterIdRef.current;
    const targetDraftId = activeCreativeBriefDraftId;
    const targetIsStillSelected = () => {
      const params = new URLSearchParams(window.location.search);
      return Boolean(targetCharacterId && targetDraftId)
        && selectedCharacterIdRef.current === targetCharacterId
        && params.get("character_id") === targetCharacterId
        && params.get("draft_id") === targetDraftId;
    };
    setBriefSaveState("saving");
    const previousSave = creativeBriefSavePromiseRef.current;
    const save = previousSave
      ? previousSave.then(
        () => persistCreativeBriefToAuthoringDraft(brief),
        () => persistCreativeBriefToAuthoringDraft(brief),
      )
      : persistCreativeBriefToAuthoringDraft(brief);
    creativeBriefSavePromiseRef.current = save;
    try {
      const saved = await save;
      if (creativeBriefSavePromiseRef.current === save && targetIsStillSelected()) {
        setBriefSaveState(saved ? "saved" : "failed");
      }
      return saved;
    } finally {
      if (creativeBriefSavePromiseRef.current === save) creativeBriefSavePromiseRef.current = null;
    }
  };

  function fullKitBlocker(requireProvider = true): string | null {
    if (generationStatusUnconfirmed) return "上一次任务状态待确认，请先查询进度。";
    if (generationActive) return "任务正在运行，完成后将自动进入审核。";
    if (draftLoadFailure || authoringDraftListStatus === "error") return "草稿读取失败，请重新载入作品后再生成。";
    if (loading || authoringDraftListStatus === "loading") return "正在读取角色和草稿…";
    if (!kit || kit.character_id !== selectedCharacterId) return "请先选择要设计的角色。";
    if (busy || briefSaveState === "saving" || authoringWorkflow?.loading) return "正在处理当前作品…";
    if (requireProvider && !providerReady) return providerReadinessMessage ?? "模型未就绪，请检查模型设置。";
    if (draftHasUnsavedChanges || savedDesignFirstPlanDirty) return "请先保存或取消正在编辑的技能和成长内容。";
    if (!directDraftForCharacter && (selectedAuthoringDraftId || activeCreativeBriefDraftId
      || authoringDrafts.some((draft) => draft.character_id === selectedCharacterId))) {
      return "请先选中要作为设计依据的草稿。";
    }
    if (directDraftForCharacter && directDraftForCharacter.source_fingerprint !== kit.source_fingerprint) {
      return "草稿基于旧版角色，请先切换到当前版本的草稿。";
    }
    return null;
  }

  function restartBlocker(run: CombatDesignerGenerationRun, requireProvider = true): string | null {
    if (!isFailedFullSkillRun(run) || !run.brief?.trim()) return "未找到可重新生成的完整任务，请重新载入。";
    if (!v6ReviewRunMatchesScope(run, selectedCharacterId, activeCreativeBriefDraftId, kit?.source_fingerprint)
      || (run.input_authoring_draft && run.input_authoring_draft.revision !== directDraftForCharacter?.revision)) {
      return "角色来源或草稿修订已变化。请核对当前版本后，从 AI 创作发起新任务。";
    }
    const pending = getLatestSkillTaskForCharacter(run.character_id);
    if (pending && pending.runId !== run.run_id) {
      return "该角色已有任务正在提交、生成或等待确认，请先查看生成任务。";
    }
    return fullKitBlocker(requireProvider);
  }

  const requestAiDesign = async (scopeOverride?: string, options: {
    productFlow?: boolean;
    authoringDirect?: boolean;
    authoringBridgeSkillSlots?: string[];
    fullKitBrief?: string;
    confirmedRestart?: CombatDesignerGenerationRun;
    confirmedRepair?: {draftId: string; revision: number; plan: ProblemRepairPlan};
  } = {}) => {
    const {
      productFlow = false,
      authoringDirect = false,
      authoringBridgeSkillSlots,
      fullKitBrief,
      confirmedRestart,
      confirmedRepair,
    } = options;
    if (generationBlocked) {
      setNotice("任务状态未确认；没有发起新的模型调用。请先检查任务记录。");
      return;
    }
    const requestedScope = scopeOverride ?? requestedAiScope;
    const completeKit = requestedScope === "all" && productFlow && !authoringBridgeSkillSlots;
    if (confirmedRestart && !completeKit) return;
    // The failed request already includes any selected manuscript. Preserve
    // that snapshot exactly and let submitSkillRun create a new request ID.
    const requestBrief = confirmedRepair && authoringBridgeSkillSlots
      ? directDraftForCharacter?.draft.creative_brief?.trim() ?? ""
      : completeKit
      ? confirmedRestart?.brief ?? fullKitBrief?.trim() ?? completeKitBrief(aiBrief, includeSavedPlan ? savedPlan?.reviewed_markdown : undefined)
      : aiBrief;
    if (!kit || !requestBrief.trim()) return;
    if (confirmedRepair && (
      !productFlow || requestedScope !== "all" || confirmedRestart
      || confirmedRepair.draftId !== activeCreativeBriefDraftId
      || confirmedRepair.draftId !== directDraftForCharacter?.draft_id
      || confirmedRepair.revision !== directDraftForCharacter.revision
      || confirmedRepair.plan.kind !== (authoringBridgeSkillSlots ? "bridge" : "candidate")
      || confirmedRepair.plan.calls !== (providerBudgetStatus?.max_transport_attempts ?? 6)
    )) {
      setError("修复范围、额度或草稿版本已改变，请重新确认。没有发送模型请求。");
      return;
    }
    if (completeKit || confirmedRepair) {
      if (fullKitSubmitting.current) return;
      const blocker = confirmedRestart ? restartBlocker(confirmedRestart) : fullKitBlocker();
      if (blocker) {
        setError(blocker);
        return;
      }
      if (requestBrief.length > 12000) {
        setError("文稿和要求合计超过 12,000 字，请缩短后重试。本次没有发起请求。");
        return;
      }
    }
    const selectionStillMatches = captureDesignFirstSelection();
    if (authoringBridgeSkillSlots && (
      !productFlow
      || requestedScope !== "all"
      || authoringBridgeSkillSlots.length === 0
      || !activeCreativeBriefDraftId
    )) {
      setError("历史草稿补全需要明确选择技能，并绑定当前 V6 Authoring Draft。没有启动模型任务。");
      return;
    }
    let requestKit = kit;
    if (!requestedScope) {
      setError("当前没有待补全的必备技能；可在局部修改中选择其他设计内容。R 未配置是合法状态。");
      return;
    }
    if (!providerReady) {
      setError(providerReadinessMessage ?? "真实模型路由或传输预算保护尚未就绪，没有启动模型任务。");
      return;
    }
    let maxCalls = requestedScope.startsWith("skills.") ? 2 : 1;
    let workDescription = `只处理${scopeLabel(requestedScope)}`;
    if (requestedScope === "all") {
      maxCalls = 6;
      workDescription = productFlow
        ? `为${kit.display_name ?? "当前角色"}生成整套技能、数值、等级成长和六命座，并自动校准。中途无需确认，审核采纳后才写入草稿`
        : "完成整套角色技能、数值与六命座";
      if (authoringBridgeSkillSlots) {
        const allowedLabels = authoringBridgeSkillSlots.map((slotId) =>
          SLOTS.find((slot) => slot.id === slotId)?.label ?? slotId,
        );
        workDescription = `基于当前 Draft 补全 ${allowedLabels.join("、")} 的机制与数值候选`;
      }
    }
    let budgetExplanation = "";
    if (requestedScope === "all") {
      budgetExplanation = productFlow
        ? "Stage A、Stage B/C 与自动修复共用 Run 级 Provider 传输预算"
        : "三项创作步骤各最多一次自动纠错";
      if (authoringBridgeSkillSlots) {
        budgetExplanation = "复用 Draft 中可验证的 Stage A 概念；未获授权的技能不可采纳";
      }
    } else if (requestedScope.startsWith("skills.")) {
      budgetExplanation = "一次提案及一次有界自动纠错";
    }
    const v6TransportLimit = authoringDirect ? 4 : (providerBudgetStatus?.max_transport_attempts ?? 6);
    const consentMessage = authoringDirect && requestedScope === "all"
      ? `本次将采用「策划直出」模式为${kit.display_name ?? "当前角色"}从零生成完整技能组、六命座与 V1.1 数值表（含 1–15 级成长），不经过严苛 Runtime DSL 编译器。\n\n`
        + `${providerBudgetStatus?.provider} / ${providerBudgetStatus?.model} 正常仅需 2 次调用（含必要时自动修复最多 4 次请求）。\n`
        + "审核采纳后直接生成可编辑草稿，可一键定稿并写入 Canon。\n\n确认开始生成吗？"
      : productFlow && requestedScope === "all"
      ? `本次将${workDescription}。\n\n`
        + `${providerBudgetStatus?.provider} / ${providerBudgetStatus?.model} 最多发送 ${v6TransportLimit} 次请求，含重试和最多一次技能机制自动纠错。\n`
        + "按实际用量计费，重试或部分失败也可能产生费用。\n\n确认开始生成吗？"
      : "本次将" + workDescription + "，最多调用模型 " + maxCalls + " 次"
        + (budgetExplanation ? "（" + budgetExplanation + "）" : "")
        + "。实际费用按 Provider 输入和输出用量结算，金额无法提前准确估算。继续吗？";
    if (!confirmedRestart && !confirmedRepair && !window.confirm(consentMessage)) return;
    // Full candidates bind a read-only snapshot. Persisting the brief here would mutate the
    // user's source before review, and could invalidate an existing pending manuscript.
    if (!completeKit && !confirmedRepair) {
      const pendingBriefSave = creativeBriefSavePromiseRef.current;
      if (pendingBriefSave) {
        if (!(await pendingBriefSave)) return;
      } else {
        if (creativeBriefDirty && creativeBriefHasDraftTarget) setBriefSaveState("saving");
        const briefSaved = await persistCreativeBriefToAuthoringDraft(aiBrief);
        setBriefSaveState(briefSaved ? creativeBriefHasDraftTarget ? "saved" : "local" : "failed");
        if (!briefSaved) return;
      }
    }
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
    const generationRequestSnapshot = requestedScope === "all" ? cloneGenerationReviewKit(requestKit) : null;
    const reviewOperation = requestedScope !== "all" ? legacyReviewNavigation.start("legacy-design", "正在生成局部修改建议，已有内容和方案保留。") : null;
    if (requestedScope !== "all" && !reviewOperation) return;
    if (requestedScope === "all") {
      setPendingAiScope(requestedScope);
      setPendingAiGenerationRunId(null);
      setPendingAiBaseKit(generationRequestSnapshot);
      setPendingAiBaseKitSource(generationRequestSnapshot ? "REQUEST_SNAPSHOT" : null);
      setPendingAiResult(null);
    }
    setCompareOpen(false);
    setBusy(true);
    setError(null);
    setAiFailure(null);
    setAiResult(null);
    if (completeKit || confirmedRepair) fullKitSubmitting.current = true;
    try {
      if (confirmedRestart) {
        // A different tab may have resumed the source task since the failure
        // notice was cached. Never submit from an unconfirmed or changed Run.
        const latest = await apiClient.getCombatSkillKitGenerationRun(confirmedRestart.run_id);
        if (!mountedRef.current || !selectionStillMatches()) return;
        if (latest.run_id !== confirmedRestart.run_id || latest.revision !== confirmedRestart.revision
          || latest.brief !== requestBrief || restartBlocker(latest)) {
          setError("原任务或草稿状态已变化，未发送新的模型请求。请重新载入后再试。");
          return;
        }
      }
      let authoringDraftBinding: {authoring_draft_id?: string; authoring_draft_revision?: number} = {};
      if (requestedScope === "all" && activeCreativeBriefDraftId) {
        const draftResponse = await fetch(
          `/api/combat-designer/authoring-drafts/${encodeURIComponent(activeCreativeBriefDraftId)}`,
          {cache: "no-store"},
        );
        if (!draftResponse.ok) {
          setPendingAiScope(null);
          setPendingAiBaseKit(null);
          setPendingAiBaseKitSource(null);
          setError("无法核对当前创作草稿修订；没有开始新的模型任务。请重新载入草稿后重试。");
          return;
        }
        const selectedDraft = await draftResponse.json() as AuthoringDraftRecord & {character_id: string};
        if (
          selectedDraft.draft_id !== activeCreativeBriefDraftId
          || selectedDraft.character_id !== requestKit.character_id
          || (completeKit || confirmedRepair
            ? selectedDraft.revision !== directDraftForCharacter?.revision
              || selectedDraft.source_fingerprint !== requestedFingerprint
            : (selectedDraft.draft.creative_brief ?? "") !== aiBrief)
        ) {
          setPendingAiScope(null);
          setPendingAiBaseKit(null);
          setPendingAiBaseKitSource(null);
          setError("当前创作草稿或设计要求已变化；没有开始新的模型任务。请重新载入后确认输入。");
          return;
        }
        if (!mountedRef.current || !selectionStillMatches()) return;
        if (confirmedRepair) {
          // A proposal or a Run can arrive from a different tab without a draft revision bump.
          const latest = await apiClient.getLatestCombatSkillKitGenerationRun(requestKit.character_id, {
            draftId: selectedDraft.draft_id, sourceFingerprint: requestedFingerprint,
          });
          if (!mountedRef.current || !selectionStillMatches()) return;
          const newCandidate = latest && latest.generation_mode !== "design_first"
            && (latest.status === "RUNNING" || latest.status === "QUEUED" || (latest.status === "SUCCEEDED"
              && latest.run_id !== currentCharacterV6Run?.run_id));
          if (newCandidate || pendingRepairProposal(selectedDraft)
              || selectedDraft.finalization_blockers?.some(item => item.rule_code === "GENERATION_STILL_ACTIVE")) {
            if (newCandidate) setPersistedV6Candidate(latest);
            setDirectAuthoringDraft(selectedDraft);
            setPendingAiScope(null);
            setPendingAiBaseKit(null);
            setPendingAiBaseKitSource(null);
            setError("发现新的任务或待审建议，请先查看已有结果。本次没有调用模型。");
            return;
          }
        }
        setDirectAuthoringDraft(selectedDraft);
        setSelectedAuthoringDraftId(selectedDraft.draft_id);
        authoringDraftBinding = {
          authoring_draft_id: selectedDraft.draft_id,
          authoring_draft_revision: selectedDraft.revision,
        };
      }
      const request = {
        character_id: requestKit.character_id,
        brief: requestBrief,
        scope,
        ...authoringDraftBinding,
        ...(authoringBridgeSkillSlots
          ? {authoring_bridge: {allowed_skill_slots: authoringBridgeSkillSlots}}
          : {}),
        ...(requestedScope === "all" && productFlow
          ? {
            workflow_mode: "product_workbench_vnext" as const,
            generation_contract: V6_UNIFIED_GENERATION_CONTRACT,
            ...(authoringDirect ? {generation_mode: "authoring_direct" as const} : {}),
          }
          : {}),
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
          setPendingAiGenerationRunId(null);
          setPendingAiScope(requestedScope);
          setPendingAiBaseKit(structuredClone(requestKit));
          setPendingAiBaseKitSource("REQUEST_SNAPSHOT");
          if (reviewOperation) {
            const key = `legacy:${reviewOperation.id}`;
            setLegacyReviewKey(key);
            legacyReviewNavigation.complete(reviewOperation, key);
          }
          setNotice(kitEditRevisionRef.current !== requestedEditRevision
            ? `AI 提案已返回。接受后会替换${scopeLabel(requestedScope)}，并保留其它当前修改。`
            : `AI 提案已返回。接受后会替换${scopeLabel(requestedScope)}，其它设计内容保持不变。`);
        } else {
          setNotice("AI 提案已返回，但当前角色或 Canon 版本已变化；没有应用到当前草稿。 ");
        }
        return;
      }

      const accepted = await submitSkillRun(request, {
        characterId: requestedCharacterId,
        characterLabel: requestKit.display_name ?? null,
        source: "submitted",
      });
      if (!mountedRef.current || !selectionStillMatches()) {
        try {
          sessionStorage.removeItem(`combat-skillkit-generation:${requestedCharacterId}:dismissed`);
          sessionStorage.setItem(`combat-skillkit-generation:${requestedCharacterId}`, accepted.run_id);
        } catch {
          // The global provider already tracks the accepted Run by run_id.
        }
        return;
      }
      autoReviewRunRef.current = productFlow ? accepted.run_id : null;
      sessionStorage.removeItem(`combat-skillkit-generation:${requestedCharacterId}:dismissed`);
      sessionStorage.setItem(`combat-skillkit-generation:${requestedCharacterId}`, accepted.run_id);
      if (accepted.generation_contract === V6_UNIFIED_GENERATION_CONTRACT) {
        activateV6Run(accepted.run_id);
        if (confirmedRestart || confirmedRepair) navigateToModule("generation", {focus: null, replace: true, skipUnsavedConfirmation: true});
      }
      if (generationRequestSnapshot) {
        persistGenerationReviewBaseline(accepted.run_id, generationRequestSnapshot);
      }
      setGenerationRun(accepted);
      setNotice(productFlow
        ? "正在生成整套技能。你可以离开此页，稍后从生成任务查看进度。"
        : "任务已接受：AI 会完成角色设计并检查草稿；已完成内容会保留，可随时停止后续步骤。");
      const submittedRunStillSelected = captureDesignFirstSelection();
      const completed = await pollGenerationRun(
        accepted.run_id,
        requestedCharacterId,
        () => mountedRef.current && submittedRunStillSelected() && selectedCharacterIdRef.current === requestedCharacterId,
      );
      if (!mountedRef.current || !submittedRunStillSelected()) return;
      if (completed.status === "QUEUED" || completed.status === "RUNNING") {
        setNotice("任务仍在运行；本页已暂停轮询。可继续查询或取消，不要重复提交。 ");
        return;
      }
      acceptGenerationRun(
        completed,
        requestedCharacterId,
        requestedFingerprint,
        requestedEditRevision,
        generationRequestSnapshot,
      );
    } catch (caught) {
      if (reviewOperation) legacyReviewNavigation.fail(reviewOperation, safeMessage(caught, "局部修改失败，原方案保留。"));
      if (caught instanceof ApiClientError) {
        setAiFailure(caught);
        setError(caught.message);
      } else {
        setAiFailure(null);
        setError(safeMessage(caught, "AI 技能组设计失败；原草稿保持不变。"));
      }
    } finally {
      if (completeKit || confirmedRepair) fullKitSubmitting.current = false;
      setBusy(false);
    }
  };

  const requestDesignFirst = async () => {
    if (generationBlocked || generationStatusUnconfirmed) {
      setNotice("任务状态未确认；没有发起新的模型调用。请先检查已有任务记录。 ");
      return;
    }
    const requestKit = kitRef.current ?? kit;
    if (!requestKit || !aiBrief.trim()) {
      setError("需要当前角色和非空设计要求；没有创建 Draft 或发起模型请求。 ");
      return;
    }
    if (!providerReady) {
      setError(providerReadinessMessage ?? "模型配置或预算守卫未就绪；没有发起模型请求。 ");
      return;
    }
    if (busy || generationActive) {
      setNotice("当前已有保存或生成任务；请等待任务结束后再启动 Design-first。 ");
      return;
    }
    if (currentDesignFirstRun && designFirstSourceVersionMatches && designFirstReviewStatus === "PENDING_REVIEW") {
      setNotice("当前已有策划方案待审核；请先确认或拒绝该方案，再启动新的生成。 ");
      return;
    }

    const sourceRunId = designFirstSourceRunId.trim();
    const selectionStillMatches = captureDesignFirstSelection();
    let draftForRequest = directDraftForCharacter;
    let draftCanBeBound = Boolean(draftForRequest);
    if (selectedAuthoringDraftId && !draftForRequest) {
      setError("已选择 Authoring Draft，但当前修订尚未加载；没有把请求降级为无草稿生成。请重新打开这份草稿后重试。");
      return;
    }
    if (draftForRequest) {
      const requestedDraftId = draftForRequest.draft_id;
      const params = new URLSearchParams(window.location.search);
      if (
        selectedCharacterIdRef.current !== requestKit.character_id
        || params.get("character_id") !== requestKit.character_id
        || params.get("draft_id") !== requestedDraftId
        || draftForRequest.character_id !== requestKit.character_id
      ) {
        setError("已选择的角色与 Authoring Draft 不一致；没有创建 Run 或调用模型。请重新选择草稿。");
        return;
      }
      // Lock the button before the first await. Two preflight reads could otherwise submit two paid Runs.
      setBusy(true);
      try {
        const response = await fetch(
          `/api/combat-designer/authoring-drafts/${encodeURIComponent(requestedDraftId)}`,
          {cache: "no-store"},
        );
        if (!response.ok) throw new Error("draft read failed");
        const latest = await response.json() as AuthoringDraftRecord;
        if (
          latest.draft_id !== requestedDraftId
          || latest.character_id !== requestKit.character_id
          || latest.source_fingerprint !== requestKit.source_fingerprint
        ) throw new Error("draft identity or source changed");
        const latestParams = new URLSearchParams(window.location.search);
        if (
          selectedCharacterIdRef.current !== requestKit.character_id
          || latestParams.get("character_id") !== requestKit.character_id
          || latestParams.get("draft_id") !== requestedDraftId
        ) {
          setError("读取期间角色或草稿选择已改变；没有创建 Run 或调用模型。请重新确认当前作品。");
          return;
        }
        draftForRequest = latest;
        syncSavedAuthoringDraft(latest);
      } catch {
        setError("所选 Authoring Draft 的最新修订无法确认；没有创建 Run 或调用模型，也没有改为无草稿生成。请重新载入草稿。");
        return;
      } finally {
        setBusy(false);
      }
    }
    if (sourceRunId) {
      setBusy(true);
      try {
        const sourceRun = await apiClient.getCombatSkillKitGenerationRun(sourceRunId);
        if (
          sourceRun.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
          || sourceRun.character_id !== requestKit.character_id
        ) {
          setError("所选历史玩法属于其他角色或旧版生成契约，请重新选择。");
          return;
        }
        const reuseIssue = designFirstReuseIssue(
          {
            ...sourceRun,
            brief: sourceRun.brief ?? "",
            stage_a_ready: sourceRun.stage_status.core_concept === "SUCCEEDED" && Boolean(sourceRun.core_proposal),
          },
          {
            brief: aiBrief,
            sourceFingerprint: requestKit.source_fingerprint,
            provider: providerBudgetStatus?.provider ?? "",
            model: providerBudgetStatus?.model ?? "",
          },
        );
        if (reuseIssue) {
          setError(reuseIssue + "，请重新选择历史玩法或生成新的核心玩法。");
          return;
        }
        const sourceDraft = sourceRun.input_authoring_draft;
        const historicalDesignContext = sourceRun.generation_mode === "design_first"
          && requestKit.source_world === "local_canon";
        if (sourceDraft && !historicalDesignContext) {
          if (
            !draftForRequest
            || draftForRequest.draft_id !== sourceDraft.draft_id
            || draftForRequest.revision !== sourceDraft.revision
            || draftForRequest.draft.creative_brief?.trim() !== aiBrief.trim()
          ) {
            setError("所选 Stage A 绑定了另一份 Draft 修订；请先打开完全相同的角色、Brief 和 Draft。没有发起模型请求。 ");
            return;
          }
          draftCanBeBound = true;
        }
      } catch (caught) {
        setError(safeMessage(caught, "无法读取 Stage A 来源 Run；没有发起模型请求。 "));
        return;
      } finally {
        setBusy(false);
      }
    }
    if (!mountedRef.current || !selectionStillMatches()) return;
    const expectedProviderCalls = sourceRunId ? 1 : 2;
    const providerTransportLimit = providerBudgetStatus?.max_transport_attempts ?? 6;
    const acceptedByUser = window.confirm(
      `本次生成完整策划 Markdown。${sourceRunId ? "将复用你指定的核心玩法。" : "按创作要求决定是否先探索核心玩法，再生成技能策划。"}`
      + `预计最多 ${expectedProviderCalls} 次 Provider 请求；每个阶段单次发送，不自动 Repair 或重试；Run 传输保护上限 ${providerTransportLimit} 次。`
      + `直到你明确采纳前不会写入 Draft；不会执行 Typed 编译、Runtime 验证或 Canon 发布。继续吗？`,
    );
    if (!acceptedByUser) return;

    const request = {
      character_id: requestKit.character_id,
      brief: aiBrief.trim(),
      scope: ["all"],
      workflow_mode: "product_workbench_vnext" as const,
      generation_contract: V6_UNIFIED_GENERATION_CONTRACT,
      generation_mode: "design_first" as const,
      deliverable_scope: designFirstScopeSelection?.characterId === requestKit.character_id
        ? designFirstScopeSelection.scope : undefined,
      authoring_draft_id: draftCanBeBound ? draftForRequest?.draft_id : undefined,
      authoring_draft_revision: draftCanBeBound ? draftForRequest?.revision : undefined,
      reuse_core_from_run_id: sourceRunId || undefined,
      current_kit: requestKit.source_world === "new_character" ? requestKit : undefined,
      character_context: requestKit.source_world === "new_character" ? characterContext : undefined,
    };

    setBusy(true);
    setError(null);
    setAiFailure(null);
    setNotice(null);
    setDesignFirstMarkdown("");
    setDesignFirstRejectionFeedback("");
    setDesignFirstRevisionFeedback("");
    try {
      const accepted = await submitSkillRun(request, {
        characterId: requestKit.character_id,
        characterLabel: requestKit.display_name ?? null,
        source: "submitted",
      });
      if (accepted.generation_mode !== "design_first") {
        throw new Error("服务端没有确认 Design-first 模式；没有将结果作为策划方案处理。 ");
      }
      if (!mountedRef.current || !selectionStillMatches()) {
        try {
          sessionStorage.removeItem(`combat-skillkit-generation:${requestKit.character_id}:dismissed`);
          sessionStorage.setItem(`combat-skillkit-generation:${requestKit.character_id}`, accepted.run_id);
        } catch {
          // The global provider already tracks the accepted Run by run_id.
        }
        return;
      }
      sessionStorage.removeItem(`combat-skillkit-generation:${requestKit.character_id}:dismissed`);
      sessionStorage.setItem(`combat-skillkit-generation:${requestKit.character_id}`, accepted.run_id);
      replaceCombatRunQuery(accepted.run_id);
      setGenerationRun(accepted);
      setNotice("策划生成已启动，进度会保存在本次任务中，草稿尚未修改。");
      const submittedRunStillSelected = captureDesignFirstSelection();

      const completed = await pollGenerationRun(
        accepted.run_id,
        requestKit.character_id,
        () => mountedRef.current && submittedRunStillSelected() && selectedCharacterIdRef.current === requestKit.character_id,
      );
      if (!mountedRef.current || !submittedRunStillSelected()) return;
      if (completed.status === "QUEUED" || completed.status === "RUNNING") {
        setGenerationRun(completed);
        setNotice("策划任务仍在运行；本页会从同一 Run 恢复，不要重复提交。 ");
        return;
      }
      try {
        const history = await apiClient.listCombatDesignFirstHistory(requestKit.character_id);
        if (!mountedRef.current || !submittedRunStillSelected()) return;
        setDesignFirstHistoryResult({characterId: requestKit.character_id, runs: history.runs, status: "loaded"});
      } catch {
        if (!mountedRef.current || !submittedRunStillSelected()) return;
        setDesignFirstHistoryResult({characterId: requestKit.character_id, runs: [], status: "error"});
      }
      acceptGenerationRun(
        completed,
        requestKit.character_id,
        requestKit.source_fingerprint,
        kitEditRevisionRef.current,
      );
    } catch (caught) {
      setError(safeMessage(caught, "Design-first 策划生成失败；现有 Draft 保持不变。 "));
    } finally {
      setBusy(false);
    }
  };

  const reviewDesignFirstProposal = async (
    action: "accept" | "reject",
    saveAsNew = false,
  ): Promise<boolean> => {
    const run = currentDesignFirstRun;
    if (!run || run.status !== "SUCCEEDED" || designFirstReviewStatus !== "PENDING_REVIEW") return false;
    if (typeof run.revision !== "number") {
      setError("无法确认策划版本，请重新打开这份方案后再审核。");
      return false;
    }
    if (action === "accept" && !designFirstMarkdown.trim()) {
      setError("策划正文为空，请补充内容后再保存。");
      return false;
    }
    const currentDraft = directDraftForCharacter;
    if (action === "accept" && !saveAsNew && (!currentDraft || currentDraft.character_id !== run.character_id)) {
      setError("采纳需要当前角色的一份已存在 Authoring Draft；系统不会新建 Draft。 ");
      return false;
    }
    if (action === "accept" && run.character_id !== selectedCharacterId) {
      setError("只能把策划方案保存到其来源角色的草稿。 ");
      return false;
    }
    if (
      action === "accept"
      && !saveAsNew
      && currentDraft?.source_fingerprint !== run.source_fingerprint
    ) {
      setError("目标 Draft 的角色来源版本与策划 Run 不一致；该方案只能只读查看。 ");
      return false;
    }
    if (action === "accept" && !designFirstSourceVersionMatches) {
      setError("策划 Run 的角色来源版本已经变化；该方案仅供只读查看，没有写入 Draft。 ");
      return false;
    }
    if (action === "accept" && saveAsNew && !designFirstCanSaveAsNew) {
      setError("该策划方案不能安全地关联到当前角色版本；仍可只读查看历史原文。 ");
      return false;
    }
    let confirmUnboundSource = false;
    if (action === "accept" && !saveAsNew && !run.input_authoring_draft) {
      confirmUnboundSource = window.confirm(
        `这份历史 Run 没有来源 Draft 绑定。将只把当前确认的策划文本保存到“${currentDraft?.draft.display_name || "当前草稿"}”的 revision ${currentDraft?.revision}；不会伪造其生成来源。继续吗？`,
      );
      if (!confirmUnboundSource) return false;
    }
    if (action === "accept" && !saveAsNew && run.input_authoring_draft && !designFirstCanSaveToCurrentDraft) {
      setError("当前 Draft 或来源 revision 与本次生成记录不一致；没有覆盖。可另存为新草稿。 ");
      return false;
    }
    const selectionStillMatches = captureDesignFirstSelection();
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.reviewCombatDesignFirstGenerationRun(run.run_id, action === "accept"
        ? saveAsNew
          ? {action, expected_run_revision: run.revision, save_as_new: true, markdown: designFirstMarkdown}
          : {
            action,
            expected_run_revision: run.revision,
            draft_id: currentDraft!.draft_id,
            expected_revision: currentDraft!.revision,
            markdown: designFirstMarkdown,
            ...(confirmUnboundSource ? {confirm_unbound_source: true} : {}),
          }
        : {
          action,
          expected_run_revision: run.revision,
          ...(designFirstRejectionFeedback.trim()
            ? {feedback: designFirstRejectionFeedback.trim()}
            : {}),
        });
      updateTrackedSkillRun(result.generation_run);
      if (!mountedRef.current || !selectionStillMatches()) return true;
      setGenerationRun(result.generation_run);
      setDesignFirstSourceMode(false);
      setDesignFirstRevisionFeedback("");
      setDesignFirstRejectionFeedback("");
      const proposal = asRecord(result.generation_run.skill_proposal);
      const savedMarkdown = typeof proposal?.reviewed_markdown === "string"
        ? proposal.reviewed_markdown
        : typeof proposal?.body === "string" ? proposal.body : "";
      setDesignFirstMarkdown(savedMarkdown);
      try {
        clearDesignFirstEdit(run);
      } catch {
        setError("策划审核已保存，本机暂存副本未能清理。重新打开时会使用已审核版本。");
      }
      if (action === "accept" && result.authoring_draft) {
        const savedDraft = result.authoring_draft;
        if (saveAsNew && savedDraft.character_id === run.character_id) {
          // Select the returned copy before syncing. List refresh must not reopen an older Draft.
          replaceCombatContextQuery(run.character_id, savedDraft.draft_id, run.run_id);
          setDraftRecord(null);
          setAuthoringWorkflow(null);
          setDraftLoadFailure(null);
          setDesignFirstSourceRunId("");
        }
        const selectionMatches = syncSavedAuthoringDraft(savedDraft);
        if (selectionMatches) {
          rememberLastSavedDraft(savedDraft.character_id ?? run.character_id, {
            kind: "authoring",
            draftId: savedDraft.draft_id,
          });
          setNotice(saveAsNew
            ? "策划方案已确认，已打开新草稿。原草稿保留，尚未写入 Canon。"
            : `策划方案已确认并保存到 Authoring Draft revision ${savedDraft.revision}；Typed 机制仍未工程化，Runtime 未编译/验证，也未写入 Canon。`);
        }
        void refreshDrafts().catch((caught: unknown) => {
          if (selectedCharacterIdRef.current === savedDraft.character_id) {
            setNotice(`策划已保存，但作品列表刷新失败：${safeMessage(caught, "请重新载入草稿列表。")}`);
          }
        });
      } else {
        setNotice("策划方案已拒绝；原始内容保留在 Generation Run，Draft 未修改。 ");
      }
      try {
        const history = await apiClient.listCombatDesignFirstHistory(run.character_id);
        if (selectedCharacterIdRef.current === run.character_id) {
          setDesignFirstHistoryResult({characterId: run.character_id, runs: history.runs, status: "loaded"});
        }
      } catch {
        if (selectedCharacterIdRef.current === run.character_id) {
          setDesignFirstHistoryResult({characterId: run.character_id, runs: [], status: "error"});
        }
      }
      return true;
    } catch (caught) {
      setError(safeMessage(caught, "策划审核未完成；请检查 Run 与 Draft revision。 "));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const reviseDesignFirstProposal = async (): Promise<boolean> => {
    const run = currentDesignFirstRun;
    const feedback = designFirstRevisionFeedback.trim();
    if (!run || run.status !== "SUCCEEDED" || designFirstReviewStatus !== "PENDING_REVIEW" || !feedback) {
      return false;
    }
    if (!providerReady) {
      setError(providerReadinessMessage ?? "模型配置未就绪，无法发起局部修订。");
      return false;
    }
    setDesignFirstRevising(true);
    const selectionStillMatches = captureDesignFirstSelection();
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.reviseCombatDesignFirstProposal(run.run_id, {
        feedback,
        current_markdown: designFirstMarkdown,
        expected_revision: run.revision,
      });
      updateTrackedSkillRun(result.generation_run);
      if (!mountedRef.current || !selectionStillMatches()) return true;
      setGenerationRun(result.generation_run);
      setDesignFirstMarkdown(result.revised_markdown);
      setDesignFirstRevisionFeedback("");
      try {
        clearDesignFirstEdit(run);
      } catch {
        setError("修订已保存，旧的本机暂存未能清理。重新打开时会使用新版本。");
      }
      setNotice("已按意见完成局部修订，原始模型响应仍保留在 Run 中；确认无误后请保存草稿。");
      return true;
    } catch (caught) {
      setError(safeMessage(caught, "局部修订未完成；当前策划文本保持不变。"));
      return false;
    } finally {
      setDesignFirstRevising(false);
      setBusy(false);
    }
  };

  const loadHistoricalDesignFirstRun = useCallback(async (runId: string) => {
    if (!runId || !selectedCharacterId || !baselineKit || busy) return;
    if (designFirstProposalDirty && !(await confirmDiscardUnsavedWork())) return;
    const expectedCharacterId = selectedCharacterId;
    const expectedDraftId = new URLSearchParams(window.location.search).get("draft_id");
    const operationId = ++historicalRunLoadOperationRef.current;
    const selectionStillMatches = () => selectedCharacterIdRef.current === expectedCharacterId
      && new URLSearchParams(window.location.search).get("character_id") === expectedCharacterId
      && new URLSearchParams(window.location.search).get("draft_id") === expectedDraftId;
    setBusy(true);
    setError(null);
    try {
      const run = await apiClient.getCombatSkillKitGenerationRun(runId);
      if (!selectionStillMatches()) return;
      if (
        run.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
        || run.generation_mode !== "design_first"
        || run.character_id !== expectedCharacterId
      ) {
        setError("所选历史策划不属于当前角色；没有加载其他角色内容或调用模型。 ");
        return;
      }
      setGenerationRun(run);
      setSelectedV6RunId(run.run_id);
      sessionStorage.setItem(`combat-skillkit-generation:${expectedCharacterId}`, run.run_id);
      replaceCombatRunQuery(run.run_id);
      navigateToModule("review", {focus: null, skipUnsavedConfirmation: true});
      acceptGenerationRun(
        run,
        expectedCharacterId,
        baselineKit.source_fingerprint,
        kitEditRevisionRef.current,
      );
      setNotice(run.source_fingerprint === baselineKit.source_fingerprint
        ? "已从该角色的历史记录恢复策划方案；没有发起新的模型请求。"
        : "已只读恢复该角色的历史方案；角色来源版本已变化，不能写入当前 Draft。 ");
    } catch (caught) {
      if (selectionStillMatches()) {
        setError(safeMessage(caught, "无法读取这份历史策划；没有发起模型请求。 "));
      }
    } finally {
      if (historicalRunLoadOperationRef.current === operationId) setBusy(false);
    }
  }, [
    selectedCharacterId,
    baselineKit,
    busy,
    designFirstProposalDirty,
    confirmDiscardUnsavedWork,
    replaceCombatRunQuery,
    navigateToModule,
    acceptGenerationRun,
  ]);

  const saveSavedDesignFirstPlan = async (): Promise<boolean> => {
    const currentDraft = directDraftForCharacter;
    const savedPlan = currentDraft?.draft.design_first_plan;
    if (!currentDraft || !savedPlan || !savedDesignFirstMarkdown.trim() || busy) return false;
    setBusy(true);
    setError(null);
    updateSavedPlanEdit({conflict: false, notice: ""});
    try {
      const updatedDraft: AuthoringDraftRecord["draft"] = {
        ...currentDraft.draft,
        design_first_plan: {
          ...savedPlan,
          reviewed_markdown: savedDesignFirstMarkdown,
        },
      };
      const response = await apiClient.updateCombatAuthoringDraftById(
        currentDraft.draft_id,
        currentDraft.revision,
        updatedDraft,
      );
      const saved = response;
      if (saved.draft_id !== currentDraft.draft_id || saved.character_id !== currentDraft.character_id) {
        throw new Error("服务端返回的策划草稿与当前角色不匹配；本次修改未应用。 ");
      }
      const selectionMatches = syncSavedAuthoringDraft(saved);
      if (selectionMatches) {
        updateSavedPlanEdit({editing: false, notice: `已保存到 Draft revision ${saved.revision}。原始模型响应与来源 Run 保持不变。`});
        setNotice(`策划方案已保存到当前 Draft revision ${saved.revision}；原始模型响应与 Run 记录保持不变。`);
      }
      await refreshDrafts();
      return true;
    } catch (caught) {
      if (selectedCharacterIdRef.current === currentDraft.character_id
        && new URLSearchParams(window.location.search).get("draft_id") === currentDraft.draft_id) {
        updateSavedPlanEdit({conflict: caught instanceof ApiClientError && caught.statusCode === 409, notice: ""});
        setError(safeMessage(caught, "策划文本未保存；Draft 保持原版本。请重新载入并核对修订。 "));
      }
      return false;
    } finally {
      setBusy(false);
    }
  };

  const saveUnsavedWorkAndContinue = async () => {
    if (unsavedDialogSaving) return;
    setUnsavedDialogSaving(true);
    try {
      if (savedAuthoringEditorDirty || authoringWorkflow?.dirty) {
        const commands = savedAuthoringDraftCommandsRef.current;
        if (!commands || !(await commands.save())) return;
      }
      if (hasEdits || hasInvalidEditor) {
        if (!(await saveDraft())) return;
      }
      if (creativeBriefDirty && creativeBriefHasDraftTarget) {
        if (!(await saveCreativeBrief(aiBrief))) return;
      }
      if (savedDesignFirstPlanDirty && !(await saveSavedDesignFirstPlan())) return;
      if (designFirstProposalDirty) {
        if (!(await reviewDesignFirstProposal("accept", saveProposalAsNewOnLeave))) return;
      }
      if (briefStorageFailed) {
        setError("设计要求暂存失败；修复本机保存前不能切换页面。当前输入仍保留。 ");
        return;
      }
      finishUnsavedDecision(true);
    } finally {
      setUnsavedDialogSaving(false);
    }
  };

  const discardUnsavedWorkAndContinue = () => {
    discardCurrentUnsavedWork();
    finishUnsavedDecision(true);
  };

  const cancelGeneration = async () => {
    if (!generationRun || (generationRun.status !== "QUEUED" && generationRun.status !== "RUNNING")) return;
    try {
      const updated = await cancelSkillRun(generationRun.run_id);
      if (!updated) return;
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
      updateTrackedSkillRun(current, {
        characterId: current.character_id,
        characterLabel: kitRef.current?.display_name ?? null,
        source: "restored",
      });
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

  const resumeGeneration = async (reuseSkills = false) => {
    if (!generationRun || busy) return;
    const source = reuseSkills ? generationRun.reusable_skills : undefined;
    if (reuseSkills ? !source : !canOfferGenerationResume(generationRun)) return;
    const providerStage = ["core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations"]
      .includes(generationRun.current_stage);
    const budget = generationRequestBudget(generationRun);
    const timeoutWarning = generationRun.failure_summary?.category === "PROVIDER_TIMEOUT"
      ? "上一次请求可能仍在运行，请先核对服务端用量。\n" : "";
    const plan = source
      ? `将改用上一轮「${source.concept_name}」的核心玩法和整套技能，保留当前构思记录，从初始数值和命座继续。不会改动草稿或正式库。`
      : "将从已保存的内容继续，已完成的步骤不会重跑。";
    if (providerStage && !window.confirm(
      `${timeoutWarning}${plan}本次最多再调用模型 ${budget.remaining} 次（整项任务上限 ${budget.limit} 次）。费用按模型实际用量结算。确认授权继续吗？`,
    )) return;
    setBusy(true);
    setError(null);
    try {
      const resumed = await apiClient.resumeCombatSkillKitGenerationRun(generationRun.run_id, generationRun.revision, source);
      trackSkillRun(resumed, {
        characterId: resumed.character_id,
        characterLabel: kitRef.current?.display_name ?? null,
        source: "resumed",
      });
      if (!mountedRef.current) return;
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
      if (!mountedRef.current) return;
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

  const replayFailedStage = async (failedRun = generationRun) => {
    if (replayInFlight.current || !failedRun || !["core_concept", "skill_mechanics", "numeric_constellations"].includes(failedRun.current_stage)) return;
    const growthCount = failedRun.error?.details?.integrated_replay_growth_count;
    const rebuild = failedRun.current_stage === "numeric_constellations" && typeof growthCount === "number" && growthCount > 0;
    if (rebuild && !window.confirm(
      `有 ${growthCount} 个参数把 12 级数值填成了基础值。按原表第 1、6、12、15 级重算成长曲线，中间等级会变化，编译时会对倍率取舍入值。\n\n仅在原任务中生成待审候选，初稿保留，不覆盖当前草稿，不调用模型。确认离线修复？`,
    )) return;
    replayInFlight.current = true;
    const selectionStillMatches = captureDesignFirstSelection();
    setBusy(true);
    setError(null);
    try {
      const replayed = await apiClient.replayCombatSkillKitStage(
        failedRun.run_id,
        failedRun.current_stage as "core_concept" | "skill_mechanics" | "numeric_constellations",
        rebuild,
      );
      if (replayed.status === "QUEUED" || replayed.status === "RUNNING") {
        trackSkillRun(replayed, {
          characterId: replayed.character_id,
          characterLabel: kitRef.current?.display_name ?? null,
          source: "replay",
        });
      } else {
        updateTrackedSkillRun(replayed, {
          characterId: replayed.character_id,
          characterLabel: kitRef.current?.display_name ?? null,
          source: "replay",
        });
      }
      if (!mountedRef.current || !selectionStillMatches()) return;
      setGenerationRun(replayed);
      if (replayed.status === "SUCCEEDED" && replayed.generation_mode === "design_first") {
        const fingerprint = baselineKit?.source_fingerprint ?? "";
        acceptGenerationRun(replayed, replayed.character_id, fingerprint, kitEditRevisionRef.current);
        if (replayed.source_fingerprint === fingerprint) {
          setNotice("原稿已通过离线复核并进入待审核，未调用模型。");
        }
        // Offline review changes the same Run. Keep the history picker in sync without replacing other rows.
        setDesignFirstHistoryResult((history) => {
          if (!history || history.characterId !== replayed.character_id) return history;
          return {
            ...history,
            runs: history.runs.map((item) => item.run_id === replayed.run_id
              ? {...item, status: replayed.status, design_status: "PENDING_REVIEW"}
              : item),
          };
        });
      }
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
        if (!mountedRef.current) return;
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
      replayInFlight.current = false;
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

    const savedAsNewSkillKitDraft = scope === "all" && !draftRecord;
    let saved: CombatSkillKitDraftRecord;
    try {
      saved = draftRecord
        ? await apiClient.updateCombatSkillKitDraft(draftRecord.draft_id, draftRecord.revision, acceptedKit)
        : await apiClient.createCombatSkillKitDraft(acceptedKit);
    } catch (caught) {
      setSaveState(caught instanceof ApiClientError && caught.payload.error.code === "COMBAT_SKILLKIT_CONFLICT" ? "conflict" : "failed");
      setError(safeMessage(caught, "提案保存失败；当前草稿未被覆盖，提案仍可重新处理。"));
      setBusy(false);
      applyingPendingAiResultRef.current = false;
      return;
    }

    setDraftRecord(saved);
    setBaselineKit(saved.kit);
    replaceKit(saved.kit);
    if (savedAsNewSkillKitDraft) {
      // Accepting a complete SkillKit from an Authoring Draft creates a distinct
      // artifact. Switch the editor to that saved SkillKit without deleting or
      // rewriting the original Authoring Draft.
      setDirectAuthoringDraft(null);
      setSelectedAuthoringDraftId("");
      setAuthoringWorkflow(null);
      setDraftLoadFailure(null);
      rememberLastSavedDraft(saved.character_id, {kind: "skillkit", draftId: saved.draft_id});
      replaceCombatContextQuery(saved.character_id, saved.draft_id);
    }
    setPendingAiResult(null);
    setPendingAiGenerationRunId(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setPendingAiBaseKitSource(null);
    setEvaluation(null);
    if (generationRun) {
      sessionStorage.setItem(
        `combat-skillkit-generation:${generationRun.character_id}:dismissed`,
        generationRun.run_id,
      );
      sessionStorage.removeItem(generationReviewBaselineStorageKey(generationRun.run_id));
    }

    let listRefreshFailed = false;
    try {
      await refreshDrafts();
    } catch {
      listRefreshFailed = true;
    }

    try {
      const result = await apiClient.evaluateCombatSkillKit(saved.kit);
      setEvaluation(result);

      const validationDetails = result.findings.length > 0
        ? `仍有 ${result.findings.length} 项实际问题：${result.findings.map((finding) => finding.message).join("；")}`
        : result.status === "PASS"
          ? "自动校验通过；完整角色的最终设计审核仍是独立步骤。"
          : `自动校验已完成，当前状态为 ${result.status}：${result.summary}`;
      const refreshNote = listRefreshFailed ? " 草稿已保存，但列表暂时未能刷新。" : "";
      const scopeMessage = savedAsNewSkillKitDraft
        ? "完整提案已保存为新的技能组草稿。"
        : scope === "all" ? "完整提案已覆盖并自动保存。" : `${scopeLabel(scope)}已替换并自动保存。`;
      setNotice(`${scopeMessage}${validationDetails} 检查结果仅供预览，草稿内容保持不变；如需正式审核记录，请在“设计评估”中另行保存。${refreshNote}`);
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

  const discardPendingAiResult = async () => {
    const isV6 = generationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT;
    const hasAcceptance = generationRun?.audits.some((audit) => audit.stage === "v6_candidate_acceptance" && audit.outcome === "SUCCEEDED");
    if (isV6 && generationRun && !hasAcceptance) {
      try {
        const rejected = await apiClient.rejectCombatAuthoringProposal(generationRun.run_id, generationRun.run_id);
        setGenerationRun(rejected);
        setPersistedV6Candidate({...rejected, candidate_recovery: {
          status: "REJECTED", draft_id: rejected.input_authoring_draft?.draft_id ?? null,
          draft_revision: rejected.input_authoring_draft?.revision ?? null, stale_reasons: [], history_count: 1,
        }});
      } catch (caught) {
        setError(safeMessage(caught, "未能保存拒绝记录；原候选继续保留。"));
        return;
      }
    }
    if (generationRun) {
      sessionStorage.setItem(
        `combat-skillkit-generation:${generationRun.character_id}:dismissed`,
        generationRun.run_id,
      );
    }
    setPendingAiResult(null);
    setPendingAiGenerationRunId(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setPendingAiBaseKitSource(null);
    if (generationRun) sessionStorage.removeItem(generationReviewBaselineStorageKey(generationRun.run_id));
    let dismissalNotice = "AI 提案已丢弃；当前工作草稿未改变。";
    if (isV6) dismissalNotice = "AI 提案已拒绝；当前工作草稿未改变。";
    if (hasAcceptance) dismissalNotice = "已收起候选；已保存的 Draft 和生成记录保持不变。";
    setNotice(dismissalNotice);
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
    if (!(await confirmDiscardUnsavedWork())) return;
    setDraftLoadFailure(null);
    authoringDraftLoadRef.current = null;
    setDirectAuthoringDraft(null);
    setSelectedAuthoringDraftId("");
    setSelectedV6RunId(null);
    setError(null);
    setAiBrief("");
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
    setPendingAiGenerationRunId(null);
    setPendingAiScope(null);
    setPendingAiBaseKit(null);
    setPendingAiBaseKitSource(null);
    setGenerationRun(null);
    setDesignFirstSourceRunId("");
    setDesignFirstMarkdown("");
    setAuthoringWorkflow(null);
    setGuidedCompletionRequest(null);
    setGuidedProgress(null);
    setGuidedCancelSignal(0);
    setAiMode("full");
    setAiScope("all");
    setActivePanel("kit");
    setNotice("已建立新角色的本地战斗设计草稿。它尚无 Canon 角色记录。 ");
    replaceCombatContextQuery(id, null);
    // WHY: A new role starts with its own blank brief; never carry over the prior role's local text.
    navigateToModule("brief", {skipUnsavedConfirmation: true});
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
    if (generationBlocked) {
      setNotice("任务状态未确认；没有发起新的模型调用。请先检查任务记录。");
      return;
    }
    if (guidedCompletionStartingRef.current || guidedProgress?.status === "RUNNING") return;
    if (!authoringWorkflow || !authoringContinuationRun || authoringWorkflow.loading
      || authoringWorkflow.runId !== authoringContinuationRun.run_id) {
      setNotice("正在读取当前草稿和任务状态；没有发送生成请求。读取完成后再继续。");
      return;
    }
    const latestNumericProposal = authoringContinuationRun.authoring_numeric_proposal as AuthoringNumericProposal | null | undefined;
    const hasPendingNumericReview = isCurrentPendingNumericProposal(
      latestNumericProposal,
      authoringWorkflow.draftRevision,
    );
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
      id: ++guidedCompletionRequestIdRef.current,
      runId: authoringContinuationRun.run_id,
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
    const authoringTarget = ["COMPLETE_AUTHORING_MECHANICS", "REVIEW_AUTHORING_MECHANICS", "CONTINUE_AUTHORING_SKILLS"].includes(guidedAction.kind)
      ? "skill_editor"
      : ["CONTINUE_AUTHORING_CONSTELLATIONS", "CONTINUE_AUTHORING_NUMERIC"].includes(guidedAction.kind)
        ? "growth" : null;
    if (!legacyCombinedMode && authoringTarget && moduleRoute.view !== authoringTarget) {
      navigateToModule(authoringTarget, {focus: authoringTarget === "skill_editor"
        ? "mechanic-recovery" : guidedAction.kind === "CONTINUE_AUTHORING_NUMERIC" ? "authoring-numeric" : "authoring-constellations"});
      return;
    }
    const generationActions = new Set([
      "START_SKILL_DESIGN",
      "CONTINUE_SKILLKIT",
      "CONTINUE_SKILLKIT_NUMERIC",
    ]);
    if (!legacyCombinedMode && generationActions.has(guidedAction.kind) && moduleRoute.view !== "generation") {
      navigateToModule("generation");
      return;
    }

    switch (guidedAction.kind) {
      case "SAVE_DRAFT":
        if (authoringWorkflow?.dirty || savedAuthoringEditorDirty) {
          void savedAuthoringDraftCommandsRef.current?.save();
        } else {
          void saveDraft();
        }
        return;
      case "RESUME_RUN":
        void resumeGeneration();
        return;
      case "START_SKILL_DESIGN":
        setAiMode("full");
        void requestAiDesign("all", {productFlow: true});
        return;
      case "CONTINUE_AUTHORING_SKILLS":
        startGuidedCompletion("skills");
        return;
      case "COMPLETE_AUTHORING_MECHANICS":
        if (authoringWorkflow?.draftId && authoringWorkflow.draftRevision !== null) {
          mechanicRecoveryRequestSequence.current += 1;
          setMechanicRecoveryRequest({
            id: mechanicRecoveryRequestSequence.current,
            runId: authoringWorkflow.runId,
            draftId: authoringWorkflow.draftId,
            revision: authoringWorkflow.draftRevision,
          });
        }
        return;
      case "REVIEW_AUTHORING_MECHANICS": {
        if (!legacyCombinedMode) navigateToModule("skill_editor", {skill: moduleRoute.skill ?? activeSkill, focus: null});
        const authoring = document.querySelector<HTMLDetailsElement>(".combat-authoring-container");
        if (authoring) authoring.open = true;
        window.requestAnimationFrame(() => {
          document.querySelector<HTMLButtonElement>('[data-product-step="skills"]')?.click();
          (document.querySelector<HTMLElement>('[data-testid="mechanic-recovery-review"]')
            ?? document.querySelector<HTMLElement>('[data-testid="mechanic-recovery-entry"]'))
            ?.scrollIntoView({behavior: "smooth", block: "center"});
        });
        return;
      }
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
        if (!legacyCombinedMode) navigateToModule("review", {focus: null});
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
        if (!legacyCombinedMode) navigateToModule("review", {focus: null});
        document.querySelector<HTMLButtonElement>('[data-product-step="review"]')?.click();
        const authoring = document.querySelector<HTMLDetailsElement>(".combat-authoring-container");
        if (authoring) {
          authoring.open = true;
          authoring.scrollIntoView({behavior: "smooth", block: "start"});
        }
        return;
      }
      case "RECOVERY_DETAILS": {
        if (!legacyCombinedMode) navigateToModule("generation", {focus: null});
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
        if (!legacyCombinedMode && directDraftHasAuthoringRun && authoringWorkflow?.proposalPending) {
          const destination = pendingProposalDestination;
          navigateToModule(destination?.view ?? "review", {
            focus: destination?.focus ?? null,
            ...(destination?.skillSlot ? {skill: destination.skillSlot as CombatSkillSlotV2} : {}),
          });
          return;
        }
        if (!legacyCombinedMode) navigateToModule("review", {focus: null});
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

  const professionLabels = COMBAT_IDENTITY_LABELS.combat_profession;
  const pendingScope = pendingAiScope ?? "all";
  const pendingSkillSlot = SLOTS.find((slot) => pendingScope === `skills.${slot.id}`) ?? null;
  const originalPendingSkill = pendingSkillSlot && pendingAiBaseKit ? pendingAiBaseKit.skills[pendingSkillSlot.id] : null;
  const pendingComparison = pendingAiBaseKit && pendingAiResult && (pendingScope === "all" || pendingSkillSlot)
    ? compareSkillKits(pendingAiBaseKit, pendingAiResult.kit)
    : null;
  const comparisonAvailable = pendingComparison?.status === "COMPARABLE";
  const pendingFullGenerationRun = pendingAiGenerationRunId
    && pendingAiScope === "all"
    && generationRun?.run_id === pendingAiGenerationRunId
    && generationRun.status === "SUCCEEDED"
    && generationRun.final_kit?.character_id === pendingAiResult?.kit.character_id
    ? generationRun
    : null;
  const sessionV6RunForReview = pendingFullGenerationRun
    ?? (currentGenerationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
      ? currentGenerationRun : null);
  const v6BoundDraftGenerationDisabledReason = draftLoadFailure
    ? "当前 Draft 未能安全载入。请重新载入后再生成。"
    : !kit
      ? "当前角色技能组尚未载入，无法安全组成生成输入。"
    : !providerReady
      ? "模型配置尚未就绪。"
        : generationStatusUnconfirmed
          ? "任务状态未确认；核对任务记录前不能重复发起模型调用。"
      : busy || authoringWorkflow?.loading
        ? "正在保存或读取当前设计。"
        : generationActive
          ? "已有生成任务正在运行。"
          : !aiBrief.trim()
            ? "先填写设计要求。"
            : creativeBriefDirty
              ? "设计要求尚未保存到当前 Draft。"
              : savedAuthoringEditorDirty || authoringWorkflow?.dirty
                ? "当前 Draft 有未保存或待确认的机制修改；先保存或处理这些修改。"
                : null;
  const proposedPendingSkill = pendingSkillSlot && pendingAiResult ? pendingAiResult.kit.skills[pendingSkillSlot.id] : null;
  const currentGenerationProgress = currentGenerationRun
    ? generationProgress(currentGenerationRun.stage_status, currentGenerationRun.generation_contract)
    : null;
  const currentBudget = currentGenerationRun ? generationRequestBudget(currentGenerationRun) : null;
  const requestCountLabel = currentBudget ? `${currentBudget.used}/${currentBudget.limit} 次` : "未记录";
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
  const activeDraftIdentity = directDraftForCharacter?.draft.combat_identity ?? null;
  const isResolvedIdentityValue = (value: unknown): value is string =>
    typeof value === "string" && value.trim().length > 0 && value.trim().toLowerCase() !== "unresolved";
  const displayCombatIdentity = {
    element: isResolvedIdentityValue(activeDraftIdentity?.element)
      ? activeDraftIdentity.element
      : kit?.combat_identity.element ?? "unresolved",
    combat_profession: isResolvedIdentityValue(activeDraftIdentity?.combat_profession)
      ? activeDraftIdentity.combat_profession
      : kit?.combat_identity.combat_profession ?? "unresolved",
    team_role: isResolvedIdentityValue(activeDraftIdentity?.team_role)
      ? activeDraftIdentity.team_role
      : kit?.combat_identity.team_role ?? "unresolved",
  };
  const usingDraftIdentityFallback = Boolean(
    kit
    && (
      (!isResolvedIdentityValue(kit.combat_identity.element) && isResolvedIdentityValue(displayCombatIdentity.element))
      || (!isResolvedIdentityValue(kit.combat_identity.combat_profession) && isResolvedIdentityValue(displayCombatIdentity.combat_profession))
      || (!isResolvedIdentityValue(kit.combat_identity.team_role) && isResolvedIdentityValue(displayCombatIdentity.team_role))
    ),
  );
  const draftIdentitySourceTag = usingDraftIdentityFallback
    ? (directDraftForCharacter?.creative_finalized === true
      ? "草稿已定稿 · Canon 待发布"
      : "当前草稿")
    : null;
  const skillKitDraftsForSelectedCharacter = drafts.filter(
    (item) => item.character_id === selectedCharacterId,
  );
  const selectedSavedDraftValue = selectedAuthoringDraftId
    ? `authoring:${selectedAuthoringDraftId}`
    : draftRecord ? `skillkit:${draftRecord.draft_id}` : "";
  const deferConfirmedDesignFirstReviewBelowAuthoring = Boolean(
    !legacyCombinedMode
    && moduleRoute.view === "review"
    && designFirstReviewStatus === "CONFIRMED"
    && authoringContinuationRun
    && (directDraftHasAuthoringRun || (productWorkflowRun && !directAuthoringDraft))
    && directDraftForCharacter
    && (directDraftForCharacter.creative_finalized === true || Object.keys(directDraftForCharacter.draft.skills).length > 0),
  );
  const designFirstReviewElement = !legacyCombinedMode && moduleRoute.view === "review" ? (
    <DesignFirstReviewWorkspace
      history={designFirstHistory}
      historyStatus={designFirstHistoryStatus}
      pendingCount={matchingPendingDesignFirstHistory.length}
      showHistoryPicker={Boolean(kit)}
      selectedRunId={currentDesignFirstRun?.run_id ?? ""}
      onLoadRun={(runId) => void loadHistoricalDesignFirstRun(runId)}
      onReplay={currentDesignFirstRun ? () => void replayFailedStage(currentDesignFirstRun) : undefined}
      run={currentDesignFirstRun}
      proposalMarkdown={typeof currentDesignFirstProposal?.body === "string" ? currentDesignFirstProposal.body : null}
      stageASourceRunId={stageASourceRunId}
      characterName={kit?.display_name ?? currentDesignFirstRun?.character_id ?? selectedCharacterId ?? "当前角色"}
      statusLabel={designFirstStatusLabel ?? "策划方案"}
      reviewStatus={designFirstReviewStatus}
      draftBindingMatches={designFirstDraftBindingMatches}
      sourceVersionMatches={designFirstSourceVersionMatches}
      busy={busy}
      generationActive={generationActive}
      onCancel={() => void cancelGeneration()}
      sourceMode={designFirstSourceMode}
      onSourceModeChange={setDesignFirstSourceMode}
      markdown={designFirstMarkdown}
      onMarkdownChange={(value) => {
        setDesignFirstMarkdown(value);
        if (!currentDesignFirstRun) return;
        try {
          window.localStorage.setItem(designFirstEditStorageKey(currentDesignFirstRun), value);
        } catch {
          setError("方案编辑内容无法暂存在本机；当前页面内容仍保留，请保存到 Draft 前避免刷新。 ");
        }
      }}
      revisionFeedback={designFirstRevisionFeedback}
      onRevisionFeedbackChange={setDesignFirstRevisionFeedback}
      revising={designFirstRevising}
      canRevise={Boolean(currentDesignFirstRun && providerReady && !generationBlocked)}
      onRevise={() => void reviseDesignFirstProposal()}
      rejectionFeedback={designFirstRejectionFeedback}
      onRejectionFeedbackChange={setDesignFirstRejectionFeedback}
      currentDraftLabel={directDraftForCharacter
        ? directDraftForCharacter.draft.display_name
          || legacyAuthoringDraftNames[directDraftForCharacter.draft_id]
          || "当前设计草稿"
        : null}
      canSaveToCurrentDraft={designFirstCanSaveToCurrentDraft}
      canSaveAsNew={designFirstCanSaveAsNew}
      saveAsNewDisabledReason={designFirstSaveAsNewDisabledReason}
      onReview={(action, saveAsNew) => void reviewDesignFirstProposal(action, saveAsNew)}
      rejectedFeedback={rejectedDesignFirstFeedback}
    />
  ) : null;
  const isStudioEmbedded = moduleRoute.from === "studio";
  const activeDraftId = directDraftForCharacter?.draft_id
    ?? authoringWorkflow?.draftId
    ?? draftRecord?.draft_id
    ?? null;
  const activeDraftRevision = currentGenerationRun && authoringWorkflow?.runId === currentGenerationRun.run_id
    ? authoringWorkflow.draftRevision
    : directDraftForCharacter?.revision ?? draftRecord?.revision ?? null;
  const canonPublicationStatus = directDraftForCharacter?.canon_publication_status
    ?? draftRecord?.canon_publication_status
    ?? "NOT_PUBLISHED";
  const verifiedRuntime = asRecord(kit?.validation_metadata.mechanism_verification);
  const runtimeContextLabel = verifiedRuntime?.verified === true || verifiedRuntime?.status === "MECHANISM_VERIFIED"
    ? "Runtime 已验证"
    : verifiedRuntime?.status && verifiedRuntime.status !== "NOT_RUN"
      ? `Runtime ${mechanismStatusLabel(String(verifiedRuntime.status))}`
      : "Runtime 未验证";
  const candidateLookupStatus = candidateLookup.key === activeCandidateLookupKey
    ? candidateLookup.status
    : selectedCharacterId ? "loading" : "idle";
  const persistedV6CandidateMatchesDraft = candidateLookupStatus === "loaded"
    && !loading && !draftLoadFailure
    && persistedV6Candidate?.character_id === selectedCharacterId
    && v6ReviewRunMatchesScope(
      persistedV6Candidate,
      selectedCharacterId,
      directDraftForCharacter?.draft_id ?? null,
      baselineKit?.source_fingerprint ?? null,
    )
    && (!repairRequestedDraftId || repairRequestedDraftId === activeDraftId);
  const persistedCandidateForScope = persistedV6CandidateMatchesDraft ? persistedV6Candidate : null;
  const sessionCandidateForScope = sessionV6RunForReview?.character_id === selectedCharacterId ? sessionV6RunForReview : null;
  const requestedV6RunId = typeof window === "undefined"
    ? selectedV6RunId
    : new URLSearchParams(window.location.search).get("run_id") ?? selectedV6RunId;
  const sessionV6RunInScope = (requestedV6RunId !== null || candidateLookupStatus === "loaded")
    && v6ReviewRunMatchesScope(
      sessionCandidateForScope,
      selectedCharacterId,
      candidateLookupDraftId,
      baselineKit?.source_fingerprint ?? null,
    ) ? sessionCandidateForScope : null;
  const selectedPersistedV6Run = selectV6ReviewRun({
    persistedRun: persistedCandidateForScope,
    sessionRun: sessionV6RunInScope,
    characterId: selectedCharacterId,
    draftId: candidateLookupDraftId,
    sourceFingerprint: baselineKit?.source_fingerprint ?? null,
    requestedRunId: requestedV6RunId,
  });
  const legacySessionRun = sessionCandidateForScope?.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
    ? sessionCandidateForScope
    : null;
  const explicitLegacyRun = requestedV6RunId && legacySessionRun?.run_id === requestedV6RunId
    ? legacySessionRun
    : null;
  const defaultLegacyRun = !requestedV6RunId && candidateLookupStatus === "loaded" && !persistedCandidateForScope
    ? legacySessionRun
    : null;
  const v6RunForReview = selectedPersistedV6Run ?? explicitLegacyRun ?? defaultLegacyRun;
  const requestedRunIsLoaded = Boolean(requestedV6RunId && v6RunForReview?.run_id === requestedV6RunId);
  const candidateLookupStatusForReview = requestedV6RunId && !requestedRunIsLoaded
    ? candidateDiscoveryError ? "failed" : "loading"
    : candidateLookupStatus;
  const persistedV6CandidateIsCurrentReview = Boolean(
    persistedCandidateForScope && v6RunForReview?.run_id === persistedCandidateForScope.run_id,
  );
  const v6InputDraft = v6RunForReview?.input_authoring_draft ?? null;
  const lastV6Acceptance = [...(v6RunForReview?.audits ?? [])].reverse().find((audit) =>
    audit.stage === "v6_candidate_acceptance" && audit.outcome === "SUCCEEDED",
  );
  const skillRevisionRun = directDraftForCharacter
    ? [v6RunForReview, currentGenerationRun, directDraftForCharacter.linked_generation_run].find((run) =>
      run?.character_id === selectedCharacterId
      && acceptedDraftRunMatches(run, directDraftForCharacter),
    ) ?? null
    : null;
  const v6CandidateDraftId = asSafeText(lastV6Acceptance?.draft_id) ?? v6InputDraft?.draft_id ?? null;
  const v6CandidateDraftRevision = asSafeNumber(lastV6Acceptance?.to_revision) ?? v6InputDraft?.revision ?? null;
  const hasUnboundV6AuthoringDrafts = Boolean(
    v6RunForReview
    && !v6CandidateDraftId
    && authoringDrafts.some((draft) => draft.character_id === v6RunForReview.character_id),
  );
  const latestV6InputDraft = v6CandidateDraftId
    ? directAuthoringDraft?.draft_id === v6CandidateDraftId
      ? directAuthoringDraft
      : authoringDrafts.find((draft) => draft.draft_id === v6CandidateDraftId) ?? null
    : null;
  const v6CandidateDraftStale = Boolean(
    v6CandidateDraftId
    && authoringDraftListStatus === "loaded"
    && (!latestV6InputDraft || latestV6InputDraft.revision !== v6CandidateDraftRevision),
  );
  const currentCharacterV6Run = v6RunForReview?.character_id === selectedCharacterId ? v6RunForReview : null;
  const persistedRecoveryStatus = persistedV6CandidateIsCurrentReview
    ? persistedV6Candidate?.candidate_recovery?.status ?? null
    : null;
  const candidateUiState = deriveV6CandidateUiState({
    currentRun: currentCharacterV6Run,
    persistedStatus: persistedRecoveryStatus,
    persistedRunId: persistedV6CandidateIsCurrentReview ? persistedV6Candidate?.run_id ?? null : null,
    lookupStatus: candidateLookupStatusForReview,
    loading,
    stale: v6CandidateDraftStale,
    reviewing: moduleRoute.view === "review"
      && pendingAiGenerationRunId === currentCharacterV6Run?.run_id
      && pendingAiResult !== null,
  });
  const candidateUiLabels: Record<V6CandidateUiState, string> = {
    LOADING: "正在读取 AI 方案",
    NEEDS_DRAFT: "选择 Draft 后查看 AI 方案",
    NONE: "无待审核候选",
    GENERATING: "AI 方案生成中",
    PENDING: "AI 方案待审核",
    REVIEWING: "正在审核 AI 方案",
    PARTIALLY_APPLIED: "AI 方案部分采纳",
    ACCEPTANCE_SCOPE_UNKNOWN: "AI 方案已有采纳记录 · 范围待核对",
    APPLIED: "AI 方案已采纳到 Draft",
    REJECTED: "AI 方案已拒绝",
    FAILED: "AI 方案生成失败",
    STALE: "AI 方案来源已变化",
    READ_FAILED: "AI 候选读取失败",
  };
  const v6CandidateStatus = generationStatusUnconfirmed
    ? "任务状态未确认"
    : candidateUiLabels[candidateUiState];
  const candidateNeedsReview = candidateUiState === "PENDING"
    || candidateUiState === "REVIEWING"
    || candidateUiState === "PARTIALLY_APPLIED";
  const candidateOwnsDraftProgress = candidateUiState !== "NONE" && candidateUiState !== "APPLIED";
  const candidateDraftProgressLabel = generationStatusUnconfirmed
    ? "任务状态未确认 · 不会自动恢复或重复调用"
    : candidateUiState === "PARTIALLY_APPLIED"
    ? "AI 方案部分采纳 · 其余内容仍待审核"
    : candidateUiState === "PENDING" || candidateUiState === "REVIEWING"
      ? `${candidateUiLabels[candidateUiState]} · 当前 Draft 尚未采纳`
      : candidateUiLabels[candidateUiState];
  const candidateSummaryRun = persistedV6CandidateIsCurrentReview
    ? persistedV6Candidate
    : currentCharacterV6Run?.status === "SUCCEEDED" ? currentCharacterV6Run : null;
  const candidateSkillSummary = candidateSummaryRun?.final_kit
    ? SLOTS.flatMap(({id, label}) => {
      const skill = candidateSummaryRun.final_kit?.skills[id];
      return skill?.status === "DEFINED" && skill.name ? [`${label}「${skill.name}」`] : [];
    })
    : [];
  const compiledRuntimeAuthoringDraftId = !directAuthoringDraft && draftRecord
    ? (() => {
      const src = asRecord(draftRecord.kit.authoring_source);
      return typeof src?.authoring_draft_id === "string" ? src.authoring_draft_id : null;
    })()
    : null;
  const currentDraftSkillSummaryCards = SLOTS.map(({id, label}) => {
    const kitSkill = kit?.skills[id];
    const authoringSkill = directAuthoringDraft?.draft.skills[id];
    const currentSkill = directAuthoringDraft ? authoringSkill : kitSkill;
    const isOmittedR = id === "r" && (
      directAuthoringDraft?.draft.r_status === "NO_SKILL"
      || (!directAuthoringDraft && kitSkill?.status === "NO_SKILL")
    );
    const skillName = isOmittedR
      ? "不配置 R 技能"
      : currentSkill?.name || (id === "r" ? "可选 R" : "待设计");
    const description = isOmittedR
      ? "本角色按设计不配置 R 技能。"
      : currentSkill?.description || "暂无已保存描述";
    const typedActions = asRecord(authoringSkill?.typed_mechanic)?.actions;
    const mechanismCount = Array.isArray(typedActions) ? typedActions.length : (!directAuthoringDraft ? kitSkill?.effects.length : undefined) ?? 0;
    const hasConfiguredMechanic = Boolean(
      authoringSkill?.typed_mechanic
      || (!directAuthoringDraft && kitSkill?.status === "DEFINED"),
    );
    const statusText = isOmittedR
      ? "已确认不配置"
      : mechanismCount > 0
        ? `结构化动作 ${mechanismCount} 项`
        : hasConfiguredMechanic
          ? "已配置技能机制"
          : "结构化动作待审核或未填写";
    return <article key={id}>
      <strong>{label} · {skillName}</strong>
      <p>{description}</p>
      <small>{statusText}</small>
    </article>;
  });
  const routeDirectDraft = directDraftForCharacter
    && (!repairRequestedDraftId || directDraftForCharacter.draft_id === repairRequestedDraftId)
    ? directDraftForCharacter
    : null;
  const routeWorkflowSnapshot = currentGenerationRun
    && authoringWorkflow?.runId === currentGenerationRun.run_id
    && (!repairRequestedDraftId || authoringWorkflow.draftId === repairRequestedDraftId)
    ? authoringWorkflow
    : null;
  const workflowValidation = routeWorkflowSnapshot?.validation
    && routeWorkflowSnapshot.draftRevision !== null
    && routeWorkflowSnapshot.validation.revision === routeWorkflowSnapshot.draftRevision
    ? routeWorkflowSnapshot.validation
    : null;
  const directValidation = routeDirectDraft?.validation
    && routeDirectDraft.validation.revision === routeDirectDraft.revision
    ? routeDirectDraft.validation
    : null;
  const directValidationMatchesWorkflow = !routeWorkflowSnapshot
    || routeWorkflowSnapshot.draftRevision === null
    || routeWorkflowSnapshot.draftRevision === routeDirectDraft?.revision;
  const activeDraftValidation = workflowValidation
    ?? (directValidationMatchesWorkflow ? directValidation : null);
  const isEngineeringValidationView = ["logic", "simulation", "evaluation", "repair"].includes(moduleRoute.view);
  const emptyAuthoringDraft = Boolean(
    directDraftForCharacter
    && Object.keys(directDraftForCharacter.draft.skills).length === 0
    && directDraftForCharacter.draft.core_concept === null
    && !directDraftForCharacter.draft.design_first_plan
    && directDraftForCharacter.draft.mechanism_notes.length === 0
    && directDraftForCharacter.draft.states.length === 0
    && !directDraftForCharacter.draft.typed_mechanic_program,
  );
  const visibleDraftValidation = emptyAuthoringDraft && !isEngineeringValidationView
    ? null
    : activeDraftValidation;
  const routeDraftLoadState = repairRequestedDraftId
    && draftLoadFailure?.draftId === repairRequestedDraftId
    ? draftLoadFailure
    : null;
  const requestedDraftIsListed = Boolean(repairRequestedDraftId && (
    authoringDrafts.some((item) => item.draft_id === repairRequestedDraftId)
    || drafts.some((item) => item.draft_id === repairRequestedDraftId)
  ));
  const requestedDraftIsLoaded = Boolean(repairRequestedDraftId && (
    routeDirectDraft?.draft_id === repairRequestedDraftId
    || draftRecord?.draft_id === repairRequestedDraftId
  ));
  const requestedDraftReadPending = Boolean(repairRequestedDraftId
    && !requestedDraftIsLoaded
    && routeDraftLoadState?.status !== "failed");
  const workflowSnapshotExpected = Boolean(
    currentGenerationRun
    && currentGenerationRun.generation_contract !== V6_UNIFIED_GENERATION_CONTRACT
    && (productWorkflowRun || routeDirectDraft),
  );
  const workflowSnapshotPending = workflowSnapshotExpected
    && (!routeWorkflowSnapshot || routeWorkflowSnapshot.loading);
  const draftValidationExpected = Boolean(
    routeDirectDraft
    || routeDraftLoadState?.kind === "authoring"
    || requestedDraftIsListed && !requestedDraftIsLoaded
    || routeWorkflowSnapshot?.hasDraft
    || workflowSnapshotPending,
  );
  const problemValidationLoadState: ProblemValidationLoadState = moduleRoute.view !== "repair"
    ? "NOT_REQUIRED"
    : activeDraftValidation
      ? "READY"
      : routeDraftLoadState?.status === "failed"
        ? "FAILED"
        : requestedDraftReadPending || routeDraftLoadState?.status === "loading" || workflowSnapshotPending
          ? "LOADING"
          : draftValidationExpected
            ? "FAILED"
            : "NOT_REQUIRED";
  const problemValidationLoadMessage = routeDraftLoadState?.status === "failed"
    ? routeDraftLoadState.message ?? error ?? "当前草稿的校验结果未能读取。"
    : "当前草稿的校验结果与修订不匹配；可以重新读取草稿。";
  const selectedReviewSkill = moduleRoute.skill ?? activeSkill;
  const reviewIssueForCurrentSkill = visibleDraftValidation?.issues.find((issue) =>
    issue.field_path === moduleRoute.focus || issue.source_path === moduleRoute.focus,
  ) ?? visibleDraftValidation?.issues.find((issue) =>
    validationIssueSkillSlot(issue) === selectedReviewSkill,
  ) ?? visibleDraftValidation?.issues[0] ?? null;
  const moduleFocusTarget = useMemo<DiagnosticTarget | null>(() => {
    if (moduleRoute.view !== "skill_editor" || !moduleRoute.focus) return null;
    const issue = visibleDraftValidation?.issues.find((item) =>
      item.field_path === moduleRoute.focus || item.source_path === moduleRoute.focus,
    );
    if (!issue) return null;
    const slot = validationIssueSkillSlot(issue) ?? skillSlotFromFieldPath(issue.field_path);
    const focusPath = issue.source_path ?? issue.field_path;
    const kind: DiagnosticTarget["kind"] = focusPath.includes(".actions")
      ? "action"
      : focusPath.startsWith("numeric.values.") || focusPath.startsWith("numeric.constellations")
        ? "number"
        : slot ? "skill" : "task";
    return {source: "authoring", kind, slot: slot ?? undefined, fieldPath: focusPath};
  }, [visibleDraftValidation, moduleRoute.focus, moduleRoute.view]);
  useEffect(() => {
    if (
      moduleRoute.view !== "skill_editor"
      || !moduleRoute.focus
      || !directAuthoringDraft
      || directDraftHasAuthoringRun
    ) return;
    const frame = window.requestAnimationFrame(() => {
      const target = Array.from(document.querySelectorAll<HTMLElement>(".combat-authoring-draft [data-diagnostic-path]"))
        .find((element) => element.dataset.diagnosticPath === moduleRoute.focus);
      if (!target) return;
      let parent = target.parentElement;
      while (parent) {
        if (parent instanceof HTMLDetailsElement) parent.open = true;
        parent = parent.parentElement;
      }
      target.scrollIntoView({behavior: "auto", block: "center"});
      target.classList.add("combat-diagnostic-highlight");
      window.setTimeout(() => target.classList.remove("combat-diagnostic-highlight"), 2200);
      const editable = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement
        ? target
        : target.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("input, textarea, select");
      editable?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [directAuthoringDraft, directDraftHasAuthoringRun, moduleRoute.focus, moduleRoute.view]);
  const issueCenterModel = useMemo(
    () => currentGenerationRun ? buildRepairCenterModel(currentGenerationRun, [], visibleDraftValidation) : null,
    [currentGenerationRun, visibleDraftValidation],
  );

  useEffect(() => {
    if (
      !moduleRoute.focus
      || busy
      || authoringDraftListStatus !== "loaded"
      || authoringWorkflow?.loading
      || problemValidationLoadState === "LOADING"
      || problemValidationLoadState === "FAILED"
    ) return;
    const requestedDraftId = new URLSearchParams(window.location.search).get("draft_id");
    const requestedDraftLoaded = !requestedDraftId
      || directAuthoringDraft?.draft_id === requestedDraftId
      || draftRecord?.draft_id === requestedDraftId
      || draftLoadFailure !== null;
    if (!requestedDraftLoaded) return;
    const matchingDraftIssue = activeDraftValidation?.issues.some((issue) =>
      issue.field_path === moduleRoute.focus || issue.source_path === moduleRoute.focus,
    );
    const matchingRunIssue = issueCenterModel
      ? [...issueCenterModel.issues, ...issueCenterModel.history].some((issue) =>
        issue.id === moduleRoute.focus
        || issue.target.fieldPath === moduleRoute.focus
        || issue.technicalDetails.field_path === moduleRoute.focus,
      )
      : false;
    const currentDraftGroupFocus = moduleRoute.view === "repair"
      && groupCurrentDraftIssues(activeDraftValidation?.issues ?? [])
        .some((group) => `draft:${group.id}` === moduleRoute.focus);
    const runGroupFocus = moduleRoute.view === "repair"
      && Boolean(issueCenterModel?.groups.some((group) => `run:${group.id}` === moduleRoute.focus
        && group.issueIds.some((issueId) => issueCenterModel.issues.some((issue) =>
          issue.id === issueId && issue.scope !== "CURRENT_DRAFT",
        ))));
    const ungroupedRunFocus = moduleRoute.view === "repair"
      && Boolean(issueCenterModel?.issues.some((issue) => `run-issue:${issue.id}` === moduleRoute.focus
        && issue.scope !== "CURRENT_DRAFT"));
    const workflowFocus = moduleRoute.view === "repair"
      && ((moduleRoute.focus === "workflow:mechanics" && (authoringWorkflow?.unresolvedMechanicSourceCount ?? 0) > 0)
        || (moduleRoute.focus === "workflow:numeric" && authoringWorkflow?.needsNumeric === true));
    if (matchingDraftIssue || matchingRunIssue || currentDraftGroupFocus || runGroupFocus || ungroupedRunFocus || workflowFocus) return;
    navigateToModule(moduleRoute.view, {skill: moduleRoute.skill, focus: null, replace: true});
  }, [
    activeDraftValidation,
    authoringWorkflow?.needsNumeric,
    authoringWorkflow?.unresolvedMechanicSourceCount,
    authoringDraftListStatus,
    authoringWorkflow?.loading,
    busy,
    directAuthoringDraft?.draft_id,
    draftLoadFailure,
    draftRecord?.draft_id,
    issueCenterModel,
    moduleRoute.focus,
    moduleRoute.skill,
    moduleRoute.view,
    navigateToModule,
    problemValidationLoadState,
  ]);

  useEffect(() => {
    if (
      !selectedCharacterId
      || authoringDraftListStatus !== "loaded"
      || draftLoadFailure
      || new URLSearchParams(window.location.search).get("draft_id")
    ) return;
    const selection = missingRememberedDraftSelection(selectedCharacterId, drafts, authoringDrafts);
    const frame = window.requestAnimationFrame(() => {
      setStaleRememberedDraft((current) => {
        if (
          current?.characterId === selectedCharacterId
          && current.selection.kind === selection?.kind
          && current.selection.draftId === selection?.draftId
        ) return current;
        if (!current && !selection) return current;
        return selection ? {characterId: selectedCharacterId, selection} : null;
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [authoringDraftListStatus, authoringDrafts, draftLoadFailure, drafts, selectedCharacterId]);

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
    let active = true;
    queueMicrotask(() => {
      if (!active) {
        if (draftAutoRestoreRef.current === restoreKey) draftAutoRestoreRef.current = null;
        return;
      }
      const restore = selection.kind === "authoring"
        ? openAuthoringDraft(selection.draftId, selectedCharacterId)
        : openDraft(selection.draftId);
      void restore.finally(() => {
        if (draftAutoRestoreRef.current === restoreKey) draftAutoRestoreRef.current = null;
      });
    });
    return () => { active = false; };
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
    if (!draftLoadFailure || draftLoadFailure.status !== "failed") return;
    if (draftLoadFailure.kind === "authoring") {
      void openAuthoringDraft(draftLoadFailure.draftId, draftLoadFailure.characterId);
    } else {
      void openDraft(draftLoadFailure.draftId);
    }
  }, [draftLoadFailure, openAuthoringDraft, openDraft]);
  const retryProblemValidation = useCallback(() => {
    if (draftLoadFailure?.status === "failed" && draftLoadFailure.kind === "skillkit") {
      retryDraftLoad();
      return;
    }
    const requestedCharacterId = typeof window === "undefined"
      ? null
      : new URLSearchParams(window.location.search).get("character_id");
    // A failed detail read can leave no loaded Draft object for the derived
    // route state. Keep the URL identity as the retry source in that case.
    const draftId = draftLoadFailure?.draftId
      ?? routeDirectDraft?.draft_id
      ?? routeWorkflowSnapshot?.draftId
      ?? repairRequestedDraftId;
    const characterId = draftLoadFailure?.characterId
      ?? routeDirectDraft?.character_id
      ?? requestedCharacterId
      ?? selectedCharacterId;
    if (draftId && characterId) void openAuthoringDraft(draftId, characterId);
  }, [draftLoadFailure, openAuthoringDraft, repairRequestedDraftId, retryDraftLoad, routeDirectDraft?.character_id, routeDirectDraft?.draft_id, routeWorkflowSnapshot?.draftId, selectedCharacterId]);

  const authoringRunUnavailable = Boolean(directAuthoringDraft && !authoringContinuationRun && !currentGenerationRun);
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
    ) currentWorkStatus = "有其他提案待审；本次操作使用已保存草稿内容";
    else if (authoringWorkflow.proposalPending) currentWorkStatus = "有提案等待审核";
    else if (authoringWorkflow.missingSkills.length > 0) currentWorkStatus = `当前草稿仍缺 ${authoringWorkflow.missingSkills.length} 项必需技能`;
    else if (authoringWorkflow.missingCoreConcept) currentWorkStatus = "技能已保存；核心玩法构思尚未恢复";
    else if (authoringWorkflow.unresolvedMechanicSourceCount > 0) currentWorkStatus = `已有技能文本；${authoringWorkflow.unresolvedMechanicSourceCount} 个机制来源待结构化审核`;
    else if ((authoringWorkflow.validation?.issues.length ?? 0) > 0) currentWorkStatus = `当前草稿有 ${authoringWorkflow.validation?.issues.length ?? 0} 项校验问题，尚未完成`;
    else if (authoringWorkflow.needsConstellations) currentWorkStatus = "技能机制已保存；下一步设计 C1–C6 命座";
    else if (authoringWorkflow.needsNumeric) currentWorkStatus = "技能和命座已保存；下一步设计数值";
    else if (authoringWorkflow.validation?.status !== "PASSED") currentWorkStatus = "内容已填写，当前契约尚未通过校验";
    else currentWorkStatus = "当前作品完整，可以进入审核定稿";
  } else if (directAuthoringDraft) {
    currentWorkStatus = "已恢复已保存的 Combat 创作草稿";
  } else if (productWorkflowRun) {
    currentWorkStatus = "正在读取当前已保存作品";
  } else if (currentGenerationRun?.status === "CANCELLED") {
    currentWorkStatus = "已停止后续步骤，已完成内容保留";
  } else if (currentGenerationRun?.status === "INTERRUPTED_UNKNOWN") {
    currentWorkStatus = "任务状态未确认；模型调用结果未知，系统没有自动恢复或重试";
  } else if (currentGenerationRun?.status === "FAILED") {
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
  if (generationStatusUnconfirmed) {
    currentWorkStatus = currentGenerationRun?.status_evidence?.source === "TERMINAL_WRITE_DIAGNOSTIC"
      ? `任务状态未确认 · SQLite 仍是 ${currentGenerationRun.persisted_status ?? "RUNNING"}，终态写入失败；系统未重试。`
      : currentGenerationRun?.status === "INTERRUPTED_UNKNOWN"
        ? "任务状态未确认 · Provider 结果未知；系统未自动恢复或重试。"
        : "任务状态未确认 · 请检查服务端任务记录，不要重复提交。";
  }
  if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "REVIEWING") {
    currentWorkStatus = "正在审核已生成的 AI 技能方案；当前草稿尚未采纳该方案";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "PENDING") {
    currentWorkStatus = "完整 AI 技能方案已生成，等待你继续审核；当前草稿尚未采纳该方案";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "PARTIALLY_APPLIED") {
    currentWorkStatus = "AI 技能方案已有部分内容保存到 Draft；其余候选仍可审核，已保存内容不会被重复采纳";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "ACCEPTANCE_SCOPE_UNKNOWN") {
    currentWorkStatus = "Run 有成功采纳记录，但选择范围无法从旧审计确认；为避免重复写入，原方案只读保留";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "STALE") {
    currentWorkStatus = "AI 技能方案来源已变化；原候选保留，不能覆盖当前草稿";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "REJECTED") {
    currentWorkStatus = "AI 技能方案已拒绝；当前草稿没有因此改变";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "FAILED") {
    currentWorkStatus = currentGenerationRun && skillRunErrorText(currentGenerationRun)
      || "最近的 AI 技能方案未完成，请查看任务诊断。";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "LOADING") {
    currentWorkStatus = "正在读取当前角色的 AI 方案状态";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "READ_FAILED") {
    currentWorkStatus = "AI 方案状态读取失败；当前作品未改变";
  } else if (!generationStatusUnconfirmed && !generationActive && candidateUiState === "NEEDS_DRAFT") {
    currentWorkStatus = "请选择当前作品后查看与之绑定的 AI 方案";
  }
  if (!currentGenerationRun && !v6RunForReview && matchingPendingDesignFirstHistory.length > 0) {
    currentWorkStatus = matchingPendingDesignFirstHistory.length === 1
      ? "发现一份与当前角色和 Draft 匹配的待审核策划方案；正在恢复其历史内容"
      : `发现 ${matchingPendingDesignFirstHistory.length} 份与当前角色和 Draft 匹配的待审核策划方案；请选择要查看的一份`;
  }

  const historyRestoreScopeKey = `${selectedCharacterId}|${historyScopeDraftId ?? "<no-draft>"}`;
  useEffect(() => {
    if (autoDesignFirstRestoreScopeRef.current !== historyRestoreScopeKey) {
      autoDesignFirstRestoreScopeRef.current = historyRestoreScopeKey;
      autoDesignFirstRestoreRunRef.current = "";
    }
    if (
      !selectedCharacterId
      || !baselineKit
      || loading
      || busy
      || generationActive
      || currentGenerationRun
      || moduleRoute.view === "generation"
      || v6RunForReview
      || designFirstHistoryStatus !== "loaded"
      || authoringDraftListStatus !== "loaded"
      || hasUnsavedWorkRef.current
    ) return;

    const params = new URLSearchParams(window.location.search);
    const requestedRunId = params.get("run_id");
    const requestedDraftId = params.get("draft_id");
    if (requestedRunId || sessionStorage.getItem(`combat-skillkit-generation:${selectedCharacterId}`)) return;
    if (requestedDraftId && authoringDrafts.some((item) =>
      item.draft_id === requestedDraftId && item.character_id === selectedCharacterId
    ) && directAuthoringDraft?.draft_id !== requestedDraftId) return;
    if (selectedAuthoringDraftId && historyScopeDraftId !== selectedAuthoringDraftId) return;
    if (matchingPendingDesignFirstHistory.length !== 1) return;

    const pendingRunId = matchingPendingDesignFirstHistory[0].run_id;
    if (autoDesignFirstRestoreRunRef.current === pendingRunId) return;
    autoDesignFirstRestoreRunRef.current = pendingRunId;
    void loadHistoricalDesignFirstRun(pendingRunId);
  }, [
    selectedCharacterId,
    baselineKit?.source_fingerprint,
    loading,
    busy,
    generationActive,
    currentGenerationRun?.run_id,
    designFirstHistoryStatus,
    authoringDraftListStatus,
    authoringDrafts,
    directAuthoringDraft?.draft_id,
    selectedAuthoringDraftId,
    historyScopeDraftId,
    matchingPendingDesignFirstHistory,
    historyRestoreScopeKey,
    loadHistoricalDesignFirstRun,
    moduleRoute.view,
    v6RunForReview,
  ]);
  const needsDesignBrief = ["START_SKILL_DESIGN", "CONTINUE_SKILLKIT", "CONTINUE_SKILLKIT_NUMERIC", "COMPLETE_AUTHORING_MECHANICS"].includes(guidedAction.kind);
  const changedCreativeBrief = Boolean(
    currentGenerationRun
    && aiBrief.trim()
    && aiBrief.trim() !== (currentGenerationRun.brief ?? "").trim(),
  );
  const showCreativeGenerationAction = Boolean(!authoringRunUnavailable && !generationStatusUnconfirmed && kit && (!currentGenerationRun || (!generationActive && changedCreativeBrief)));
  const sidebarOwnsInitialGeneration = !directAuthoringDraft && !currentGenerationRun && guidedAction.kind === "START_SKILL_DESIGN";
  const authoringPlanSteps = (authoringWorkflow?.missingSkills.length ?? 0)
    + Number(Boolean(authoringWorkflow?.unresolvedMechanicSourceCount))
    + Number(Boolean(authoringWorkflow?.needsConstellations))
    + Number(Boolean(authoringWorkflow?.needsNumeric));
  const authoringPlanCalls = (authoringWorkflow?.missingSkills.length ?? 0) * 2
    + Number(Boolean(authoringWorkflow?.unresolvedMechanicSourceCount))
    + Number(Boolean(authoringWorkflow?.needsConstellations))
    + Number(Boolean(authoringWorkflow?.needsNumeric));
  let currentTaskProgress: string | null = null;
  if (generationStatusUnconfirmed) {
    currentTaskProgress = currentGenerationRun?.status_evidence?.source === "TERMINAL_WRITE_DIAGNOSTIC"
      ? "任务状态未确认 · SQLite 仍是 " + (currentGenerationRun.persisted_status ?? "RUNNING") + "，终态写入失败；没有自动重试"
      : "任务状态未确认 · Provider 结果未知；没有自动恢复或重试";
  } else if (currentGenerationRun?.failure_summary) {
    currentTaskProgress = currentGenerationRun.failure_summary.progress_text;
  } else if (guidedProgress) {
    currentTaskProgress = guidedProgress.status === "WAITING_REVIEW"
      ? `已生成 ${Math.min(guidedProgress.totalSteps, guidedProgress.completedSteps.length + 1)}/${guidedProgress.totalSteps} 项 · 等待接受 · 调用 ${guidedProgress.callsUsed}/${guidedProgress.maxCalls} 次`
      : `已完成 ${guidedProgress.completedSteps.length}/${guidedProgress.totalSteps} 项 · 调用 ${guidedProgress.callsUsed}/${guidedProgress.maxCalls} 次`;
  } else if (authoringWorkflow && !authoringWorkflow.loading) {
    if (authoringWorkflow.proposalPending) currentTaskProgress = "提案已保存待审核 · 不会自动发起新调用";
    else if (authoringWorkflow.missingCoreConcept) currentTaskProgress = "核心玩法构思尚未恢复";
    else if (authoringWorkflow.finalized) currentTaskProgress = "创作设计已定稿；Runtime 验证仍需单独完成";
    else if (authoringWorkflow.unresolvedMechanicSourceCount > 0) currentTaskProgress = `结构化机制待补全 ${authoringWorkflow.unresolvedMechanicSourceCount} 个来源 · 一次有界模型调用`;
    else if ((authoringWorkflow.validation?.issues.length ?? 0) > 0) currentTaskProgress = `当前修订有 ${authoringWorkflow.validation?.issues.length ?? 0} 项校验问题`;
    else if (authoringPlanSteps > 0) currentTaskProgress = `待完成 ${authoringPlanSteps} 项 · 当前操作最多调用 ${authoringPlanCalls} 次`;
    else currentTaskProgress = "当前作品内容完整 · 可审核定稿";
  } else if (currentGenerationRun) {
    if (currentDesignFirstRun) {
      currentTaskProgress = generationActive
        ? `Design-first：${generationStageLabel(currentDesignFirstRun.current_stage, currentDesignFirstRun.generation_contract)} · Provider 请求 ${requestCountLabel}`
        : `${designFirstStatusLabel} · ${currentKnownTokens > 0 ? `已记录 ${currentKnownTokens} tokens` : "用量未知"}`;
    } else if (productWorkflowRun) {
      currentTaskProgress = generationStatusUnconfirmed
        ? `状态未确认 · 最近更新 ${currentGenerationRun.updated_at}`
        : generationActive
          ? `当前生成阶段：${generationStageLabel(currentGenerationRun.current_stage, currentGenerationRun.generation_contract)} · 模型调用 ${requestCountLabel}`
          : "当前状态依据已保存的创作草稿读取";
    } else {
      currentTaskProgress = generationStatusUnconfirmed
        ? `状态未确认 · 最近更新 ${currentGenerationRun.updated_at}`
        : `已完成 ${currentGenerationProgress?.completed ?? 0}/${currentGenerationProgress?.total ?? 6} 步 · 模型调用 ${requestCountLabel} · ${currentKnownTokens > 0 ? `已记录 ${currentKnownTokens} tokens` : "用量未知"}`;
    }
  }
  const fullKitRun = currentGenerationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
    && !currentDesignFirstRun && !currentGenerationRun.authoring_bridge && !currentGenerationRun.stop_after_stage
    ? currentGenerationRun : null;
  const fullKitRecovery = fullKitRun && skillOfflineRecovery(fullKitRun);
  const numericReplayReady = fullKitRun?.current_stage === "numeric_constellations"
    && fullKitRun.error?.details?.integrated_replay_ready === true;
  const offlineReplayInScope = Boolean(fullKitRun && fullKitRecovery === "available" && !generationBlocked && !busy
    && fullKitRun.character_id === selectedCharacterId
    && fullKitRun.source_fingerprint === kit?.source_fingerprint
    && (!fullKitRun.input_authoring_draft || fullKitRun.input_authoring_draft.draft_id === routeDirectDraft?.draft_id));
  const [drawerRepair, setDrawerRepair] = useState<{draftId: string; revision: number; issue: RepairDiagnostic} | null>(null);
  const draftFill = useDraftAiFill(
    routeDirectDraft && visibleDraftValidation?.revision === routeDirectDraft.revision ? routeDirectDraft : null,
    {
      dirty: draftHasUnsavedChanges || savedDesignFirstPlanDirty || creativeBriefDirty,
      busy: busy || generationBlocked || saveState === "saving" || briefSaveState === "saving"
        || guidedProgress?.status === "RUNNING" || candidateUiState === "GENERATING",
      onBusy: setBusy,
      onSaved: saved => {
        if (!mountedRef.current || !syncSavedAuthoringDraft(saved)) return false;
        setAuthoringWorkflow(null);
        return true;
      },
    },
  );
  const renderProblemRepair = (issues: DraftIssue[]) => {
    const record = routeDirectDraft;
    if (!record || !visibleDraftValidation || visibleDraftValidation.revision !== record.revision) return null;
    const expandMore = drawerRepair?.draftId === record.draft_id && drawerRepair.revision === record.revision
      && issues[0]?.field_path === drawerRepair.issue.technicalDetails.field_path
      && issues[0]?.rule_code === drawerRepair.issue.technicalDetails.rule_code;
    const pending = pendingRepairProposal(record);
    const recovery = acceptedDesignFirstRun?.authoring_mechanic_recovery_proposal;
    const pendingMechanics = recovery?.expected_revision === record.revision
      && (recovery.skill_suggestions.length || recovery.state_suggestions.length);
    const candidate = candidateNeedsReview && currentCharacterV6Run?.status === "SUCCEEDED"
      && currentCharacterV6Run.generation_mode !== "design_first" && v6CandidateDraftId === record.draft_id
      && !v6CandidateDraftStale ? currentCharacterV6Run : null;
    const reuse = (() => {
      if (candidate) return {
        label: "审核已有候选 · 不耗额度",
        explanation: "这份草稿已有待审核方案，先核对并采纳需要的部分，无需重复生成。",
        open: () => {
          activateV6Run(candidate.run_id);
          setGenerationRun(candidate);
          acceptGenerationRun(candidate, selectedCharacterId, baselineKit?.source_fingerprint ?? "", kitEditRevisionRef.current);
          navigateToModule("review", {focus: null});
        },
      };
      if (pending || pendingMechanics) return {
        label: "查看待审建议 · 不耗额度",
        explanation: "当前草稿已有未处理的建议。先审核现有结果，再修复剩余问题。",
        open: () => navigateToModule(pending?.step === "numbers" || pending?.step === "constellations"
          ? "growth" : "skill_editor", {focus: pending?.field_path ?? "skills", from: "repair"}),
      };
      if (fullKitRun && offlineReplayInScope && fullKitRun.input_authoring_draft?.revision === record.revision) return {
        label: "先离线修复 · 不耗额度",
        explanation: fullKitRun.failure_summary?.reason ?? "已有响应可以安全复用，先在本地校验。",
        open: () => void replayFailedStage(fullKitRun),
      };
      return undefined;
    })();
    const olderRecovery = !reuse && fullKitRun && numericReplayReady && offlineReplayInScope
      && fullKitRun.input_authoring_draft && fullKitRun.input_authoring_draft.revision < record.revision ? fullKitRun : null;
    const unavailable = candidateUiState === "READ_FAILED" || candidateUiState === "ACCEPTANCE_SCOPE_UNKNOWN";
    const blocked = fullKitBlocker(false)
      ?? (candidateUiState === "GENERATING" ? "当前候选正在生成，请等待完成。" : null)
      ?? (record.finalization_blockers?.some(item => item.rule_code === "GENERATION_STILL_ACTIVE")
        ? "当前草稿已有任务正在运行，请等待完成。" : null)
      ?? (candidateUiState === "LOADING" ? "正在核对已有候选…" : null)
      ?? (unavailable ? "尚未确认已有候选的状态，请重新读取后再修复。" : null)
      ?? (creativeBriefDirty ? "请先保存当前设计要求。" : null)
      ?? (guidedProgress?.status === "RUNNING" ? "当前草稿正在补全中，请稍候。" : null);
    const reviewRunId = acceptedDesignFirstRun?.run_id ?? "";
    const offlineRun = [currentGenerationRun, persistedV6Candidate].find(item =>
      item?.status === "FAILED" && item.current_stage === "skill_mechanics"
      && item.character_id === record.character_id && item.source_fingerprint === record.source_fingerprint
      && item.authoring_bridge?.source_draft_id === record.draft_id
      && item.authoring_bridge.source_revision === record.revision
      && item.authoring_bridge.allowed_skill_slots.length === 1
      && item.error?.details?.diagnostic_artifact_status === "AVAILABLE");
    return <>
      {draftFill && <DraftAiFill
        key={record.draft_id + ":" + record.revision + ":" + issues.map(issue => issue.field_path + issue.rule_code).join("|")}
        controller={draftFill} issues={issues}
      />}
      <details className="problem-more-repair" data-testid="problem-more-repair" open={expandMore || undefined}
        onToggle={event => {if (expandMore && !event.currentTarget.open) setDrawerRepair(null);}}>
      <summary>更多修复方式 · 查看已有建议或请求新生成（可能计费）</summary>
      {olderRecovery && <div className="problem-ai-toolbar">
        <p>第 {olderRecovery.input_authoring_draft?.revision} 版任务可在本机修复。当前草稿是第 {record.revision} 版，旧版候选不会覆盖它。</p>
        <button type="button" className="button-primary" onClick={() => void replayFailedStage(olderRecovery)}>
          离线修复第 {olderRecovery.input_authoring_draft?.revision} 版任务 · 不耗额度
        </button>
      </div>}
      <AuthoringReviewRepair
      key={record.draft_id + ":" + record.revision + ":" + reviewRunId}
      runId={reviewRunId} record={record} busy={busy || generationBlocked}
      dirty={draftHasUnsavedChanges || savedDesignFirstPlanDirty || creativeBriefDirty}
      providerReady={providerReady} providerLabel={providerBudgetStatus?.ready
        ? providerBudgetStatus.provider + " / " + providerBudgetStatus.model : "模型未就绪"}
      numericLabels={[]} onBusy={setBusy}
      onSaved={saved => {
        if (syncSavedAuthoringDraft(saved)) {
          setAuthoringWorkflow(null);
          setNotice("修复建议已保存，已重新检查当前草稿。");
        }
      }}
      problem={{
        focusOnReady: expandMore,
        offlineSkill: offlineRun?.authoring_bridge
          ? {slot: offlineRun.authoring_bridge.allowed_skill_slots[0], sourceId: offlineRun.run_id} : undefined,
        issues, reuse, blocker: blocked, transportLimit: providerBudgetStatus?.max_transport_attempts ?? 6,
        onCandidate: plan => requestAiDesign("all", {
          productFlow: true,
          authoringBridgeSkillSlots: plan.kind === "bridge" ? plan.slots : undefined,
          fullKitBrief: completeKitBrief(record.draft.creative_brief ?? "", record.draft.design_first_plan?.reviewed_markdown),
          confirmedRepair: {draftId: record.draft_id, revision: record.revision, plan},
        }),
      }}
    />
      </details>
    </>;
  };
  const reviewingFullKit = !legacyCombinedMode && !currentDesignFirstRun
    && v6RunForReview?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
    && v6RunForReview.generation_mode !== "design_first" && !v6RunForReview.stop_after_stage
    && !v6RunForReview.authoring_bridge && v6RunForReview.status === "SUCCEEDED";
  const fullGenerationDisabledReason = fullKitBlocker();
  const failureActions = fullKitRun && isFailedFullSkillRun(fullKitRun) && !generationStatusUnconfirmed
    ? <FullKitFailureActions
        key={fullKitRun.run_id}
        run={fullKitRun}
        characterName={kit?.display_name ?? "当前角色"}
        provider={providerBudgetStatus}
        busy={busy}
        blockedReason={restartBlocker(fullKitRun)}
        onReplay={offlineReplayInScope && (numericReplayReady || !restartBlocker(fullKitRun, false))
          ? () => void replayFailedStage(fullKitRun) : undefined}
        onRegenerate={() => void requestAiDesign("all", {productFlow: true, confirmedRestart: fullKitRun})}
        onResume={(reuse) => void resumeGeneration(reuse)}
      />
    : null;
  const startFromOverview = !legacyCombinedMode && !candidateNeedsReview && !generationBlocked
    && (hasPlanOnlyDraft || emptyAuthoringDraft)
    && (!fullKitRun || fullKitRun.status !== "FAILED");
  const generationRunPanel = currentGenerationRun && !currentDesignFirstRun && <GenerationRunPanel
    run={currentGenerationRun}
    failureActions={moduleRoute.view === "repair" ? failureActions : null}
    statusUnconfirmed={generationStatusUnconfirmed}
    historyOnly={moduleRoute.view !== "repair" && (productWorkflowRun || directDraftHasAuthoringRun)}
    busy={busy}
    onReplay={() => void replayFailedStage()}
    onResume={() => void resumeGeneration()}
    onDeleteArtifact={() => void deleteNumericDiagnosticArtifact()}
    onRefresh={() => void refreshGenerationStatus()}
    providerReady={providerReady}
    guidedCompletionRequest={guidedCompletionRequest}
    mechanicRecoveryRequest={mechanicRecoveryRequest}
    onMechanicRecoveryRequestHandled={handleMechanicRecoveryRequestHandled}
    guidedCancelSignal={guidedCancelSignal}
    onStartNumericGeneration={(redesignExisting) => startGuidedCompletion("numbers", redesignExisting)}
    onWorkflowSnapshot={reportAuthoringWorkflow}
    onCompletionProgress={reportGuidedProgress}
    onRunRefresh={refreshGenerationRun}
    currentDraftValidation={visibleDraftValidation}
    issueViewActive={moduleRoute.view === "repair"}
    focusedIssueId={moduleRoute.focus}
    draftFill={draftFill}
    onDraftIssueAction={routeDirectDraft && visibleDraftValidation?.revision === routeDirectDraft.revision
      ? (issue, action) => {
        const path = String(issue.technicalDetails.field_path);
        const uniquePath = visibleDraftValidation.issues.filter(item => item.field_path === path).length === 1;
        if (action === "repair") setDrawerRepair({draftId: routeDirectDraft.draft_id, revision: routeDirectDraft.revision, issue});
        navigateToModule(action === "repair" ? "repair" : "skill_editor", {
          skill: issue.target.slot ?? moduleRoute.skill,
          focus: action === "repair" && !uniquePath ? issue.id : path,
          from: "repair",
        });
      }
      : undefined}
    onIssueFocus={(issueId) => {
      const issue = issueCenterModel?.issues.find((item) => item.id === issueId)
        ?? issueCenterModel?.history.find((item) => item.id === issueId);
      navigateToModule("repair", {
      skill: issue?.target.slot ?? skillSlotFromFieldPath(issue?.target.fieldPath) ?? moduleRoute.skill,
      focus: issueId,
      from: moduleRoute.from === "review" ? "review" : moduleRoute.from,
      });
    }}
    onRepairApplied={(run) => {
      setGenerationRun(run);
      setNotice(run.current_stage === "compile"
        ? "数值修复已应用；现在只运行确定性结构检查，不会调用模型。"
        : "技能修复已应用；数值与命座尚未开始。页面上方会显示下一步和调用预算。");
    }}
  />;

  const showSecondaryModuleViews = Boolean(acceptedDesignFirstRun) && !legacyCombinedMode;
  const mainModuleTabs = showSecondaryModuleViews
    ? COMBAT_DESIGNER_MODULE_TABS.filter((tab) => PRIMARY_COMBAT_MODULE_VIEWS.includes(tab.id))
    : COMBAT_DESIGNER_MODULE_TABS;
  const tabStopView = mainModuleTabs.find((tab) => tab.id === moduleRoute.view)?.id ?? mainModuleTabs[0]?.id;

  return (
    <div className={styles.combatDesignerRoot}>
    <main
      ref={legacyReviewRootRef}
      className={`combat-designer-shell combat-workspace-unified${isStudioEmbedded ? " combat-designer-nested" : ""}${!legacyCombinedMode && ["overview", "skill_editor", "growth", "review", "generation"].includes(moduleRoute.view) ? " combat-workspace-minimal-overview" : ""}`}
      data-module-view={moduleRoute.view}
      onClickCapture={(event) => {
      if ((event.target as HTMLElement).closest('[role="tablist"][aria-label="战斗技能设计工作台"] button')) legacyReviewNavigation.cancel();
    }}>
      <header className={`combat-designer-header${minimalWorkspaceActive ? " combat-designer-header-minimal" : ""}`}>
        <div className="combat-header-identity">
          <p className="section-label">角色工作台{selectedCharacterId ? ` / ${kit?.display_name ?? directAuthoringDraft?.draft.character_name ?? "当前角色"}` : ""} / 战斗技能设计</p>
          <h1 aria-label="战斗技能设计台">战斗技能设计</h1>
          {kit || directAuthoringDraft
            ? <>
              <div className="combat-current-draft">
                <strong>{directAuthoringDraft?.draft.character_name || kit?.display_name || "角色创作"}</strong>
                <span data-testid="combat-skill-design-status">{selectedDesignStatus ? currentSkillDesignLabel(selectedDesignStatus, directDraftForCharacter)
                  : directAuthoringDraft ? "Combat 创作草稿"
                  : draftRecord ? "技能组草稿" : "当前技能设计"} · {characterSourceLabel(kit?.source_world)}</span>
              </div>
              <details className="combat-technical-context">
                <summary>高级信息</summary>
                <div className="combat-character-context" data-testid="combat-character-context" data-character-id={selectedCharacterId}>
                  <span>角色 ID · {selectedCharacterId}</span>
                  <span>{activeDraftId ? `Draft ${activeDraftId}` : "尚未建立工作 Draft"}</span>
                  <span>{activeDraftRevision === null ? "尚无保存修订" : `revision ${activeDraftRevision}`}</span>
                  <span>数据格式 · {directAuthoringDraft?.draft.schema_version ?? draftRecord?.schema_version ?? "—"}</span>
                </div>
              </details>
            </>
            : <p>选择角色或新建草稿，开始设计技能组。</p>}
        </div>
        <div className="combat-designer-header-actions">
          <span className="combat-save-state" data-status={saveState === "failed" || saveState === "conflict" || briefStorageFailed ? "error" : saveState === "saving" || briefSaveState === "saving" ? "saving" : draftHasUnsavedChanges || creativeBriefDirty ? "dirty" : "saved"}>{saveStateLabel}</span>
          <span className="combat-context-chip combat-context-ai" data-testid="combat-ai-candidate-state" data-candidate-state={candidateUiState} data-discovery-state={candidateLookupStatus}>{v6CandidateStatus}</span>
          <details className="combat-header-status-details">
            <summary>高级状态</summary>
            <span className="combat-context-chip" data-testid="combat-runtime-state">{runtimeContextLabel}</span>
            {(directDraftForCharacter || draftRecord) && <span className="combat-context-chip" data-testid="combat-canon-state">{canonPublicationLabel(canonPublicationStatus)}</span>}
          </details>
          {minimalSidebarCollapsible && <button className="button-secondary" type="button" aria-expanded={minimalSidebarOpen} onClick={() => setMinimalSidebarOpen((open) => !open)}>{minimalSidebarOpen ? "收起角色与草稿" : "切换角色或草稿"}</button>}
          {!isStudioEmbedded && <button className="button-secondary" disabled={loading || busy} onClick={() => void newDraft()}>新建角色草稿</button>}
          {kit && <button className="button-secondary" type="button" aria-expanded={inspectorOpen} aria-controls="combat-design-inspector" onClick={() => setInspectorOpen(true)}>设计详情</button>}
          {kit && <details className="header-secondary-actions"><summary className="button-secondary">更多操作</summary><div>
            <button className="button-secondary" type="button" onClick={() => setPdfExportOpen(true)}>导出 PDF</button>
            <a className="button-secondary" href="/skills/v6-b1-revision" title="隔离失败样本的只读诊断与人工局部修订">隔离 B1 机制修订</a>
          </div></details>}
          {kit && !directAuthoringDraft && !workflowDraftForRun && <button className="button-secondary" disabled={!kit || busy || !hasEdits || hasInvalidEditor} onClick={() => void saveDraft()}>{saveState === "saving" ? "正在保存…" : draftRecord ? "保存草稿" : "保存为 SkillKit Draft"}</button>}
          {(isStudioEmbedded || selectedCharacterId) && <a className="button-secondary combat-return-to-studio" href={selectedCharacterId && !selectedCharacterId.startsWith("combat_candidate_")
            ? `/studio?canon_character=${encodeURIComponent(selectedCharacterId)}`
            : "/studio"}>← 返回角色工作台</a>}
          {!draftHasUnsavedChanges && !creativeBriefDirty && !busy && <small role="status">当前 Draft 没有未保存修改。</small>}
        </div>
      </header>
      <nav className="combat-module-tabs" role="tablist" aria-label="Combat Designer 模块视图" data-testid="combat-module-tabs">
        {mainModuleTabs.map((tab) => <button
          key={tab.id}
          className="combat-module-tab"
          type="button"
          role="tab"
          aria-selected={moduleRoute.view === tab.id}
          data-view={tab.id}
          tabIndex={tab.id === tabStopView ? 0 : -1}
          onClick={() => navigateToModule(tab.id)}
          onKeyDown={focusCombatModuleTab}
        >{tab.label}</button>)}
        {showSecondaryModuleViews && (
          <details className="combat-more-views">
            <summary>更多 ▾</summary>
            <div className="combat-more-views-menu" role="menu">
              {COMBAT_DESIGNER_MODULE_TABS.filter((tab) => !PRIMARY_COMBAT_MODULE_VIEWS.includes(tab.id)).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="menuitem"
                  className={moduleRoute.view === tab.id ? "button-secondary" : "button-ghost"}
                  data-view={tab.id}
                  onClick={(event) => {
                    navigateToModule(tab.id);
                    const details = event.currentTarget.closest("details");
                    if (details) details.open = false;
                  }}
                >{tab.label}</button>
              ))}
            </div>
          </details>
        )}
        {!(acceptedDesignFirstRun && !legacyCombinedMode) && <p className="combat-module-boundary">先保存到角色 Draft；定稿、Runtime 验证和 Canon 发布仍需分别确认。</p>}
      </nav>
      {persistedV6CandidateIsCurrentReview && persistedV6Candidate?.character_id === selectedCharacterId && <section className="context-notice" aria-label="已保存的 AI 候选" data-testid="persisted-v6-candidate">
        <strong>{generationStatusUnconfirmed
          ? "任务状态未确认"
          : candidateUiState === "PENDING" ? "有一份待审核的 AI 技能方案" : candidateUiLabels[candidateUiState]}</strong>
        <p>生成于 {new Date(persistedV6Candidate.created_at).toLocaleString("zh-CN")} · 同作品历史记录 {persistedV6Candidate.candidate_recovery?.history_count ?? 1} 份</p>
        <p>{persistedV6Candidate.candidate_recovery?.draft_id ? "候选绑定到生成时的草稿修订" : "这是尚未绑定草稿的新角色候选"}</p>
        {candidateSkillSummary.length > 0 && <p data-testid="persisted-v6-candidate-summary">
          方案摘要：{candidateSkillSummary.join("、")} · {persistedV6Candidate.integrated_numeric_design?.initial.proposal.values.length ?? 0} 项初始数值 · {persistedV6Candidate.integrated_numeric_design?.initial.proposal.constellations.length ?? 0} 个命座提案
        </p>}
        {persistedV6Candidate.candidate_recovery?.stale_reasons.length ? <p role="alert">{persistedV6Candidate.candidate_recovery.stale_reasons.join("；")}。原方案保留，不能覆盖新修订。</p> : null}
        <details className="combat-technical-context">
          <summary>高级信息</summary>
          <p>Provider / Model：{persistedV6Candidate.provider} / {persistedV6Candidate.model}</p>
          <p>Run ID：{persistedV6Candidate.run_id}</p>
          {persistedV6Candidate.candidate_recovery?.draft_id && <p>Draft ID：{persistedV6Candidate.candidate_recovery.draft_id} · revision {persistedV6Candidate.candidate_recovery.draft_revision}</p>}
        </details>
        {["PENDING", "STALE", "ACCEPTED"].includes(persistedV6Candidate.candidate_recovery?.status ?? "") && <button className="button-primary" type="button" onClick={() => {
          sessionStorage.setItem(`combat-skillkit-generation:${selectedCharacterId}`, persistedV6Candidate.run_id);
          sessionStorage.removeItem(`combat-skillkit-generation:${selectedCharacterId}:dismissed`);
          activateV6Run(persistedV6Candidate.run_id);
          setGenerationRun(persistedV6Candidate);
          acceptGenerationRun(persistedV6Candidate, selectedCharacterId, baselineKit?.source_fingerprint ?? "", kitEditRevisionRef.current);
          navigateToModule("review", {focus: null});
        }}>{persistedV6Candidate.candidate_recovery?.status === "PENDING" ? "继续审核" : "查看原方案与审计"}</button>}
      </section>}
      {candidateDiscoveryError && <p className="combat-candidate-discovery-error" role="alert">{candidateDiscoveryError}</p>}
      <section hidden={!legacyCombinedMode && moduleRoute.view !== "overview"} className={`combat-current-task${productWorkflowRun ? " combat-workbench-next-action" : ""}${directAuthoringDraft && !legacyCombinedMode ? " combat-current-task-compact" : ""}`} aria-label={productWorkflowRun ? "工作台下一步" : "当前任务"} data-next-action={guidedAction.kind} data-status={generationStatusUnconfirmed ? "unknown" : generationActive || guidedProgress?.status === "RUNNING" ? "running" : authoringWorkflow && !authoringWorkflow.loading ? authoringWorkflow.needsNumeric || authoringWorkflow.unresolvedMechanicSourceCount > 0 || (authoringWorkflow.validation?.issues.length ?? 0) > 0 || authoringWorkflow.validation?.status !== "PASSED" ? "partial" : "ready" : productWorkflowRun ? "ready" : currentGenerationRun?.status === "FAILED" ? "partial" : "ready"}>
        {startFromOverview ? <div className="full-kit-actions">
          <div>
            <strong>{hasPlanOnlyDraft ? "策划原稿已就绪" : "开始设计完整技能组"}</strong>
            <p>{hasPlanOnlyDraft ? "沿用本稿的核心玩法，" : "依据当前角色档案，"}自动生成技能、等级成长、六命座和校准数值，完成后一起审核。</p>
            {fullGenerationDisabledReason && <small>{fullGenerationDisabledReason}</small>}
          </div>
          <button type="button" className="button-secondary" onClick={() => navigateToModule("generation")}>调整创作要求</button>
          <button type="button" className="button-primary" data-testid={hasPlanOnlyDraft ? "complete-saved-plan" : "complete-blank-kit"}
            disabled={Boolean(fullGenerationDisabledReason)} onClick={() => void requestAiDesign("all", {
              productFlow: true,
              authoringDirect: true,
              fullKitBrief: hasPlanOnlyDraft ? completeKitBrief(aiBrief, savedPlan?.reviewed_markdown) : undefined,
            })}>
            {hasPlanOnlyDraft ? "按原稿生成完整技能组（策划直出）" : "生成完整技能组（策划直出）"}
          </button>
        </div> : <>
        <div className="combat-current-task-heading">
          <div>
            <p className="section-label">{productWorkflowRun ? "工作台下一步" : "当前任务"}</p>
            <h2>{productWorkflowRun ? "按当前作品状态继续" : kit?.display_name ?? "角色创作"}</h2>
            <p role="status" data-testid="current-work-status">{currentWorkStatus}</p>
          </div>
          <div className="combat-current-task-meta">
            <span>草稿：{saveStateLabel}</span>
            <span data-testid="current-draft-work-status">{candidateOwnsDraftProgress
              ? candidateDraftProgressLabel
              : authoringWorkflow && !authoringWorkflow.loading
              ? authoringWorkflow.finalized
                ? "作品已定稿"
                : authoringWorkflow.missingSkills.length > 0
                  ? `待补全 ${authoringWorkflow.missingSkills.length} 项技能`
                  : authoringWorkflow.unresolvedMechanicSourceCount > 0
                    ? `待结构化审核 ${authoringWorkflow.unresolvedMechanicSourceCount} 个机制来源`
                    : (authoringWorkflow.validation?.issues.length ?? 0) > 0
                      ? `待处理 ${authoringWorkflow.validation?.issues.length ?? 0} 项校验问题`
                  : authoringWorkflow.needsConstellations
                    ? "六命座待设计"
                    : authoringWorkflow.needsNumeric ? "数值校准待处理" : authoringWorkflow.validation?.status === "PASSED" ? "通过当前校验 · 待人工审核" : "内容已填写 · 校验未通过"
              : persistedV6CandidateIsCurrentReview && persistedV6Candidate?.candidate_recovery?.status === "PENDING" ? persistedV6Candidate.stop_after_stage === "skill_mechanics" ? "Stage B 技能机制待审核" : "完整 AI 技能方案待审核"
                : kit ? `${5 - missingSkillSlots.filter(({id}) => id !== "r").length}/5 个必需技能已生成` : "尚未选择草稿"}</span>
          </div>
        </div>
        {currentTaskProgress && <div className="combat-current-task-progress" aria-label="生成进度">
          <span>{currentTaskProgress}</span>
          {guidedProgress && guidedProgress.completedSteps.length > 0
            ? <small>已保存：{guidedProgress.completedSteps.join("、")}</small>
            : currentGenerationRun && currentGenerationProgress && !generationStatusUnconfirmed && <small>已完成：{currentGenerationProgress.completedLabels.join("、") || "正在准备"} · 当前：{currentGenerationProgress.currentLabel}</small>}
          {guidedProgress && <small>下一步：{guidedProgress.nextStep}</small>}
          {!guidedProgress && generationActive && currentGenerationProgress && <small>下一步：{currentGenerationProgress.nextLabel}</small>}
        </div>}
        <div className="combat-current-task-actions">
          {!sidebarOwnsInitialGeneration && !authoringRunUnavailable && <button className="button-primary" type="button" disabled={guidedAction.disabled || generationBlocked} onClick={runNextGuidedAction}>{generationStatusUnconfirmed ? "任务状态未确认" : guidedAction.label}</button>}
          {generationActive && <button className="button-secondary" type="button" disabled={currentGenerationRun?.cancel_requested} onClick={() => void cancelGeneration()}>{currentGenerationRun?.cancel_requested ? "已请求停止后续步骤" : "停止后续生成"}</button>}
          {guidedProgress?.status === "RUNNING" && <button className="button-secondary" type="button" disabled={guidedCancelSignal > 0} onClick={stopGuidedCompletion}>{guidedCancelSignal > 0 ? "当前步骤结束后停止" : "停止后续补全"}</button>}
          {providerSettings && <span className="combat-current-provider">{(providerBudgetStatus?.provider ?? providerSettings.provider)} / {(providerBudgetStatus?.model ?? providerSettings.model)}</span>}
          {needsDesignBrief && !sidebarOwnsInitialGeneration && !providerReady && <a href="/studio/settings">检查模型配置</a>}
        </div>
        <p className="combat-current-task-guidance">{guidedAction.description}</p>
        </>}
        {creativeContextStatus
          ? (directAuthoringDraft && !legacyCombinedMode ? (
            <details className="combat-minimal-subdrawer combat-minimal-context-drawer">
              <summary><strong>人物设定上下文</strong><small>{creativeContextStatus.display_name} · 展开查看武器与档案摘要</small></summary>
              <CharacterCreativeContextNotice status={creativeContextStatus} context={characterContext} />
            </details>
          ) : (
            <CharacterCreativeContextNotice status={creativeContextStatus} context={characterContext} />
          ))
          : kit?.source_world === "new_character"
            ? <p className="combat-current-task-guidance" role="status">新角色没有正式人物档案；AI 使用当前需求和草稿，缺失的人设不会被编造或写入 Canon。</p>
            : null}
          {authoringWorkflow?.hasUnrecoverableNumericProposal && !authoringWorkflow.proposalPending && <p className="combat-current-task-guidance" role="status">历史记录显示上次数值调用成功，但旧记录没有保存提案正文，无法恢复。系统没有自动重调；重新生成前会说明 1 次调用并要求授权。</p>}
          {authoringWorkflow?.hasUnappliedProposal && !authoringWorkflow.hasUnrecoverableNumericProposal && !authoringWorkflow.proposalPending && <p className="combat-current-task-guidance">上次有提案未保存，或调用结果未知；系统不会自动重调。再次生成前会要求明确授权。</p>}
      </section>
      {error && <div className="combat-feedback combat-feedback-error notice error" role="alert">
        <span>{error}</span>
        {draftLoadFailure?.status === "failed" && moduleRoute.view !== "repair" && <button className="button-secondary" type="button" disabled={busy} onClick={retryDraftLoad}>重试加载草稿</button>}
        {draftLoadFailure?.status === "failed" && selectedCharacterId && <button className="button-secondary" type="button" disabled={busy} onClick={() => {
          replaceCombatContextQuery(selectedCharacterId, null);
          setDraftLoadFailure(null);
          setError(null);
          setNotice("已返回当前角色；请从其已保存草稿列表重新选择。 ");
        }}>返回当前角色的草稿列表</button>}
      </div>}
      {aiFailure && error === aiFailure.message && <CombatAiFailureDetails error={aiFailure} />}
      {notice && !(directAuthoringDraft && !legacyCombinedMode && notice === "已打开已保存的 Combat 创作草稿。") && <div className="combat-feedback" role="status">{notice}</div>}
      {hasInvalidEditor && <div className="combat-feedback combat-feedback-error notice error" role="alert">有结构内容格式错误。修正后才能保存草稿。</div>}
      <div className={`combat-designer-layout${productWorkflowRun && authoritativeAuthoringDraftLoaded ? " combat-workbench-focused" : ""}${isStudioEmbedded && moduleRoute.view !== "brief" && moduleRoute.view !== "generation" ? " combat-designer-layout-full" : ""}${minimalSidebarCollapsible && !minimalSidebarOpen ? " combat-designer-layout-minimal-focused" : ""}`} data-module-view={moduleRoute.view} data-has-role={Boolean(kit)}>
        <aside className="combat-designer-sidebar" data-testid="combat-module-sidepanel">
          <section className="combat-library-panel" aria-label="角色与草稿">
            <p className="section-label">角色与草稿</p>
            <label className="skill-field"><span>世界观角色</span><select aria-label="选择世界观角色" disabled={rosterLoadStatus === "loading" && rosterItems.length === 0} value={rosterItems.some((item) => item.character_id === selectedCharacterId) ? selectedCharacterId : ""} onChange={(event) => {
              const characterId = event.target.value;
              if (!characterId) return;
              void loadCharacter(characterId);
            }}><option value="">选择角色</option>{(Object.keys(skillDesignLabels) as SkillDesignStatus[]).map((status) => {
              const items = rosterItems.filter((item) => designStatusByRole.get(item.character_id) === status);
              return items.length > 0 && <optgroup key={status} label={`${skillDesignLabels[status]}（${items.length}）`}>
                {items.map((item) => <option key={item.character_id} value={item.character_id}>{item.display_name}</option>)}
              </optgroup>;
            })}</select></label>
            {rosterLoadStatus === "loading" && <p role="status">正在读取可用世界观角色…</p>}
            {rosterLoadError && <div className="error-text" role="alert">
              <p>世界观角色列表读取失败：{rosterLoadError}</p>
              <button className="button-secondary" type="button" disabled={rosterLoadStatus === "loading"} onClick={() => void loadRoster()}>重试读取角色</button>
              {rosterItems.length > 0 && <p>仍可使用上次成功加载的 {rosterItems.length} 个角色；当前选择不会自动切换。</p>}
            </div>}
            {rosterLoadStatus === "loaded" && rosterItems.length === 0 && <p role="status">当前没有可用于战斗设计的世界观角色。</p>}
            {kit && selectedCharacterId && <div className="context-notice" role="status" data-testid="combat-selected-character" data-character-id={selectedCharacterId}>
              <strong>当前角色：{kit.display_name}</strong>
              <p>
                {identityDisplay("combat_profession", displayCombatIdentity.combat_profession)}
                {" · "}
                {identityDisplay("element", displayCombatIdentity.element)}
                {isResolvedIdentityValue(displayCombatIdentity.team_role) ? ` · ${identityDisplay("team_role", displayCombatIdentity.team_role)}` : ""}
              </p>
              {draftIdentitySourceTag && <small>{draftIdentitySourceTag}</small>}
              <details>
                <summary>技术信息</summary>
                <div data-testid="combat-character-context" data-character-id={selectedCharacterId}>
                  <span>角色 ID · {selectedCharacterId}</span>
                  <span>{activeDraftId ? `Draft ${activeDraftId}` : "尚未建立工作 Draft"}</span>
                  <span>{activeDraftRevision === null ? "尚无保存修订" : `revision ${activeDraftRevision}`}</span>
                  {kit.source_fingerprint && <span>来源指纹 · {kit.source_fingerprint}</span>}
                </div>
              </details>
            </div>}
            {kit && selectedCharacterId && !selectedCharacterId.startsWith("combat_candidate_") && <button
              className="button-secondary"
              type="button"
              data-testid="combat-redesign-existing-start"
              disabled={busy || loading || generationActive}
              onClick={() => {
                if (selectedDesignStatus === "CANON_FINALIZED" && !window.confirm("该角色的正式策划已定稿。确认启动新的重设计？")) return;
                navigateToModule("generation", {skill: null, focus: null, intent: "redesign_skills"});
              }}
            >{selectedDesignStatus === "NOT_STARTED" ? "开始技能设计" : "重新设计技能组"}</button>}
            <section className="combat-authoring-draft-manager" aria-label="当前角色的设计草稿">
              <header><h2>设计方案</h2><span>{authoringDraftsForSelectedCharacter.length}</span></header>
              {selectedDesignStatus === "CANON_FINALIZED" && publishedDesignDraft && currentSource?.formal_design_association !== "OTHER_REVISION" && <button
                className="button-secondary"
                type="button"
                disabled={busy || directDraftForCharacter?.draft_id === publishedDesignDraft.draft_id}
                onClick={() => void openAuthoringDraft(publishedDesignDraft.draft_id, selectedCharacterId)}
              >{directDraftForCharacter?.draft_id === publishedDesignDraft.draft_id ? "当前是正式定稿的关联方案" : "打开正式定稿的关联方案"}</button>}
              {authoringDraftListStatus === "loading" && <p role="status">正在读取草稿…</p>}
              {authoringDraftListError && <div className="error-text" role="alert">
                <p>草稿列表读取失败：{authoringDraftListError}</p>
                <button className="button-secondary" type="button" disabled={authoringDraftListStatus === "loading"} onClick={() => void retryDraftList()}>重试</button>
              </div>}
              {authoringDraftListStatus === "loaded" && authoringDraftsForSelectedCharacter.length === 0 && <p role="status">{selectedDesignStatus === "CANON_FINALIZED"
                ? "正式角色库已有定稿。本机作品列表暂无关联草稿。"
                : "还没有保存的方案。可以创建空白草稿，或直接开始 AI 策划。"}</p>}
              <div className="combat-authoring-draft-list" role="list" aria-label="已保存的设计方案" data-testid="authoring-draft-list">
                {authoringDraftsForSelectedCharacter.map((item) => {
                  const title = authoringDraftDisplayName(item, legacyAuthoringDraftNames);
                  const selected = item.draft_id === directDraftForCharacter?.draft_id;
                  const designContentLabel = item.creative_status === "FINALIZED"
                    ? "结构化内容已定稿"
                    : item.design_content_status === "PLAN_SAVED"
                      ? "策划方案已保存 · 尚未工程化"
                      : item.design_content_status === "STRUCTURED" ? "结构化内容已录入" : "空白草稿";
                  return <article key={item.draft_id} role="listitem" data-selected={selected}>
                    <button
                      className="combat-authoring-draft-option"
                      type="button"
                      aria-current={selected ? "page" : undefined}
                      onClick={() => void openAuthoringDraft(item.draft_id)}
                    >
                      <strong>{title}</strong>
                      <small>{item.creative_status === "FINALIZED"
                        ? `本机已定稿 · 修订 ${item.revision}`
                        : `${designContentLabel} · 策划草稿 · 修订 ${item.revision}`}</small>
                    </button>
                  </article>;
                })}
              </div>
              <div className="combat-authoring-draft-actions" aria-label="草稿操作">
                <button className="button-primary" type="button" disabled={!selectedCharacterId || busy || generationActive} onClick={() => void createBlankAuthoringDraft()}>新建空白草稿</button>
                <button className="button-secondary" type="button" disabled={!directDraftForCharacter || busy || generationActive} onClick={() => void copyCurrentAuthoringDraft()}>复制草稿</button>
                <button className="button-secondary" type="button" disabled={!directDraftForCharacter || busy || generationActive || savedAuthoringEditorDirty || creativeBriefDirty} onClick={() => {
                  const current = directDraftForCharacter;
                  if (!current) return;
                  setAuthoringDraftNameInput(current.draft.display_name?.trim() || legacyAuthoringDraftNames[current.draft_id] || "");
                  setRenamingAuthoringDraftId(current.draft_id);
                }}>重命名</button>
                <button className="button-danger" type="button" disabled={!directDraftForCharacter || busy || generationActive} onClick={() => void deleteCurrentAuthoringDraft()}>删除草稿</button>
              </div>
              {renamingAuthoringDraftId === directDraftForCharacter?.draft_id && <form className="combat-authoring-draft-rename" onSubmit={(event) => {
                event.preventDefault();
                void storeAuthoringDraftName(renamingAuthoringDraftId, authoringDraftNameInput).then((saved) => {
                  if (saved) setRenamingAuthoringDraftId("");
                });
              }}>
                <label className="skill-field"><span>方案名称</span><input autoFocus maxLength={80} value={authoringDraftNameInput} onChange={(event) => setAuthoringDraftNameInput(event.target.value)} /></label>
                <div><button className="button-primary" type="submit">保存名称</button><button className="button-secondary" type="button" onClick={() => setRenamingAuthoringDraftId("")}>取消</button></div>
              </form>}
              {creativeBriefDirty && creativeBriefHasDraftTarget && <button className="button-secondary combat-draft-save-brief" type="button" disabled={busy || briefSaveState === "saving"} onClick={() => saveCreativeBrief(aiBrief)}>
                {briefSaveState === "saving" ? "正在保存要求…" : "保存创作要求到当前草稿"}
              </button>}
                <small>设计内容与自定义名称都保存在 Studio。</small>
            </section>
            {skillKitDraftsForSelectedCharacter.length > 0 && <details className="combat-engineering-drafts" aria-label="工程化技能组草稿">
              <summary>工程化 SkillKit 草稿（高级）</summary>
              <label className="skill-field"><span>选择工程化草稿</span><select id="combat-saved-draft-picker" aria-label="打开已保存的工程化技能组草稿" value={selectedSavedDraftValue.startsWith("skillkit:") ? selectedSavedDraftValue : ""} onChange={(event) => {
                const draftId = event.target.value.split(":", 2)[1];
                if (draftId) void openDraft(draftId);
              }}>
                <option value="">选择已保存 SkillKit</option>
                {skillKitDraftsForSelectedCharacter.map((item, index) => <option key={`skillkit:${item.draft_id}`} value={`skillkit:${item.draft_id}`}>
                  {item.kit.display_name || "未命名技能组"} · {index + 1} · {skillKitReviewStateLabel(item.review_state)}
                </option>)}
              </select></label>
            </details>}
            {authoringDraftListError && <div className="error-text" role="alert">
              <p>已保存草稿列表读取失败：{authoringDraftListError}</p>
              <button className="button-secondary" type="button" disabled={authoringDraftListStatus === "loading"} onClick={() => void retryDraftList()}>重试读取草稿列表</button>
              {kit?.source_world === "local_canon" && <p>当前显示的是正式 Canon 起始资料，不是已保存创作草稿。</p>}
            </div>}
            {staleRememberedDraft?.characterId === selectedCharacterId && <div className="context-notice" role="status">
              <p>上次打开的草稿不在当前角色的已保存列表中。当前角色没有自动切换。</p>
              <p>请从列表重新选择草稿，或检查服务连接。</p>
            </div>}
            {authoringDraftListStatus === "loaded"
              && selectedCharacterId
              && !draftLoadFailure
              && staleRememberedDraft?.characterId !== selectedCharacterId
              && skillKitDraftsForSelectedCharacter.length === 0
              && authoringDraftsForSelectedCharacter.length === 0
              && <p role="status">该角色目前没有已保存设计草稿。</p>}
          </section>
          <section hidden={!legacyCombinedMode && moduleRoute.view !== "brief"} className="combat-ai-card combat-creative-brief-card" aria-label="AI 创作工作台">
            <header className="combat-ai-heading"><div><p className="section-label">AI 创作工作台</p><h2>角色战斗设计要求</h2></div></header>
            <label className="combat-ai-brief-label"><span>告诉 AI 你希望如何设计</span><textarea id="combat-ai-brief" aria-label="角色战斗设计要求" rows={6} maxLength={12000} value={aiBrief} disabled={!kit || generationActive || busy || Boolean(draftLoadFailure)} onChange={(event) => {
              const value = event.target.value;
              setAiBrief(value);
              setBriefLengthError(null);
              setBriefSaveState(value === savedCreativeBrief ? "saved" : "local");
              try {
                if (selectedCharacterId) {
                  const storageKey = activeCreativeBriefDraftId
                    ? authoringDraftCreativeBriefStorageKey(selectedCharacterId, activeCreativeBriefDraftId)
                    : creativeBriefStorageKey(selectedCharacterId);
                  window.localStorage.setItem(storageKey, value);
                }
                setBriefStorageFailed(false);
              } catch {
                setBriefStorageFailed(true);
                setBriefSaveState("failed");
                setError("浏览器未能暂存这条设计要求；切换页面或刷新可能丢失，请检查本机存储权限。");
              }
            }} onPaste={(event) => {
              const pasted = event.clipboardData.getData("text");
              const selectionLength = event.currentTarget.selectionEnd - event.currentTarget.selectionStart;
              const nextLength = aiBrief.length - selectionLength + pasted.length;
              if (nextLength > 12000) {
                event.preventDefault();
                const message = `设计要求最多 12000 字；本次粘贴会达到 ${nextLength} 字，已阻止粘贴。请缩短后再试。`;
                setBriefLengthError(message);
                return;
              }
              setBriefLengthError(null);
            }} placeholder="描述你希望这个角色具备的战斗定位、强度、玩法、队伍配合和技能风格。AI 将结合现有角色档案及战斗规则进行设计。" />
            </label>
            {creativeBriefHasUnsavedChanges && <p className="combat-creative-brief-unsaved" role="status" data-testid="combat-creative-brief-unsaved">有未保存的修改</p>}
            <small className="combat-creative-brief-help">支持长篇自然语言，可换行并滚动编辑。剩余 {Math.max(0, 12000 - aiBrief.length)} 字（上限 12000）。</small>
            {briefLengthError && <p className="error-text" role="alert">{briefLengthError}</p>}
            <p className="combat-creative-brief-status" role="status" data-brief-state={briefSaveState}>
              {briefStorageFailed
                ? "本机暂存失败 · 尚未写入 Draft"
                : creativeBriefDirty
                  ? creativeBriefHasDraftTarget
                    ? briefSaveState === "saving" ? "正在保存到 Authoring Draft…" : "本机暂存 · 尚未写入 Draft"
                    : "本机暂存 · 生成后才会记录在 Generation Run 或 Draft"
                  : creativeBriefHasDraftTarget
                    ? `Authoring Draft r${authoringWorkflow?.draftRevision ?? directDraftForCharacter?.revision ?? "?"} 已保存`
                    : currentGenerationRun ? "设计要求已记录在 Generation Run；尚未写入 Draft" : "设计要求尚未写入 Draft"}
            </p>
            <button className="button-secondary" type="button" disabled={!creativeBriefDirty || !creativeBriefHasDraftTarget || busy} onClick={() => saveCreativeBrief(aiBrief)}>
              {briefSaveState === "saving" ? "正在保存设计要求…" : "保存设计要求到 Draft"}
            </button>
            {legacyCombinedMode && sidebarOwnsInitialGeneration
              ? <button className="button-primary" type="button" disabled={guidedAction.disabled || !providerReady || busy || generationBlocked} onClick={runNextGuidedAction}>{generationStatusUnconfirmed ? "任务状态未确认" : guidedAction.label}</button>
              : !legacyCombinedMode
                ? <button className="button-primary" type="button" onClick={() => navigateToModule("generation")}>前往 AI 生成</button>
                : null}
            {!creativeBriefHasDraftTarget && <small>当前没有可写入的 Authoring Draft。设计要求已暂存在本机；开始 AI 生成后会随 Generation Run 记录。</small>}
            <div className="combat-provider-status" role="status" data-testid="combat-creative-brief-provider-status">
              <strong>当前模型</strong>
              <span>{providerSettingsError
                ? providerSettingsError
                : !providerSettings
                  ? "正在读取模型配置…"
                  : providerReady
                    ? `${(providerBudgetStatus?.provider ?? providerSettings.provider)} / ${(providerBudgetStatus?.model ?? providerSettings.model)}`
                    : "Provider 路由或预算守卫未就绪"}</span>
              <a href="/studio/settings">模型 / API 设置</a>
            </div>
            {authoringRunUnavailable && <p role="status">已恢复已保存作品。关联任务记录不可用；可手动编辑并保存本草稿，系统不会另建任务或草稿。</p>}
            {!providerReady && <small className="error-text">{providerReadinessMessage ?? (providerSettings ? "模型或 Provider 预算保护未就绪。" : "正在读取模型配置；配置确认前不能生成。")}</small>}
          </section>
          {moduleRoute.view === "generation" && <details className="combat-ai-card combat-generation-start-card">
            <summary>模型设置与局部补全</summary>
            <div className="combat-provider-status" role="status">
              <strong>当前模型</strong>
              <span>{providerSettingsError ? providerSettingsError : providerSettings ? `${(providerBudgetStatus?.provider ?? providerSettings.provider)} / ${(providerBudgetStatus?.model ?? providerSettings.model)}` : "正在读取模型配置…"}</span>
              <a href="/studio/settings">模型 / API 设置</a>
            </div>
            <section className="combat-provider-budget" aria-label="本次生成预算" data-testid="combat-provider-budget">
              <h3>Provider 传输预算</h3>
              <p>Provider {providerBudgetStatus?.provider ?? "deepseek_official"} / Model {providerBudgetStatus?.model ?? "deepseek-flash"}</p>
              <p>新 Run 最多 6 次传输尝试，Stage B 自动 Repair 最多 1 次并计入上限；单次逻辑请求最多 3 次尝试。SDK 自动重试关闭，应用重试共用同一预算。</p>
              <p>新 Run 当前额度：逻辑调用 0 次，已预留 0 / {providerBudgetStatus?.max_transport_attempts ?? 6} 次，剩余 {providerBudgetStatus?.max_transport_attempts ?? 6} 次；已进入传输 0 次，收到响应 0 次，状态未知 0 次。</p>
              <p>Stage A 输出上限 3,072 tokens；Stage B 机制、初始数值与 Stage C 各 8,192 tokens。</p>
              <p>费用未知。输出 Token 上限不是总 Token 或金额上限；输入、重试和部分失败请求也可能产生费用。</p>
              {!providerReady && <p role="status">{providerReadinessMessage ?? "预算保护尚未通过，生成入口已关闭。"}</p>}
            </section>
            {activeCreativeBriefDraftId && creativeBriefHasDraftTarget && <section className="combat-generation-bound-draft" aria-label="基于当前作品生成 V6 候选" data-testid="v6-bound-draft-generation">
              <p>只想修改部分技能时，可指定补全范围。完整生成请使用右侧创作区。</p>
              <fieldset aria-label="历史草稿 AI 补全范围" data-testid="v6-authoring-bridge-scope-picker">
                <legend>本次审核范围 · 已按 Draft 缺口推荐，可取消勾选</legend>
                {SLOTS.map((slot) => <label key={slot.id}>
                  <input type="checkbox" aria-label={`允许 AI 补全 ${slot.label}`} checked={authoringBridgeSlots.includes(slot.id)} onChange={(event) => {
                    setAuthoringBridgeSlots((current) => event.target.checked
                      ? [...current, slot.id]
                      : current.filter((item) => item !== slot.id));
                  }} />{slot.label}
                </label>)}
              </fieldset>
              {directDraftForCharacter && <section className="combat-bridge-scope-plan" aria-label="V6 补全范围计划" data-testid="v6-authoring-bridge-plan">
                <h3>本次计划</h3>
                <p>待审核技能：{authoringBridgeSlots.length
                  ? authoringBridgeSlots.map((slotId) => SLOTS.find((slot) => slot.id === slotId)?.label ?? slotId).join("、")
                  : "尚未选择"}。</p>
                <p>待设计数值：{bridgeNumericGaps.length > 0
                  ? bridgeNumericGaps.map((target) => {
                    const owner = SLOTS.find((slot) => slot.id === target.skill_slot)?.label
                      ?? target.constellation_id
                      ?? "共享机制";
                    return `${owner} · ${numericTargetReadableLabel(target, directDraftForCharacter.draft)}`;
                  }).join("；")
                  : "当前目录没有缺失数值目标"}。</p>
                {bridgeDependencyNotes.length > 0 && <div aria-label="已识别的共享依赖"><strong>已识别依赖</strong><ul>
                  {bridgeDependencyNotes.map((note) => <li key={note}>{note}</li>)}
                </ul></div>}
                <p>V6 仍按完整技能组 Schema 生成；勾选范围只限制本次可采纳技能和数值。无法证明安全的组合会在审核预览中阻断并建议扩大范围。</p>
              </section>}
              <p>已有证据先走无费用恢复；缺少机制或新数值依据时才授权 AI。生成以当前 Draft 为上下文，并沿用现有 V6 Typed IR、Numeric Target、依赖校验与 CAS。自动推荐只设置审核范围，不会自动采纳或修改 Draft。</p>
              <button
                className="button-primary"
                type="button"
                disabled={!singleMissingSkill && (Boolean(v6BoundDraftGenerationDisabledReason) || authoringBridgeSlots.length === 0)}
                onClick={() => singleMissingSkill
                  ? navigateToModule("repair", {focus: singleMissingSkill.field_path})
                  : void requestAiDesign("all", {productFlow: true, authoringBridgeSkillSlots: authoringBridgeSlots})}
              >{singleMissingSkill ? "前往单技能修复" : "让 AI 补全缺失的机制和数值"}</button>
              <small role="status">
                {singleMissingSkill ? "只补齐所选技能。优先复用本机记录，确认前不请求模型。" : v6BoundDraftGenerationDisabledReason
                  ?? (authoringBridgeSlots.length === 0
                    ? "至少选择一个审核范围。提交前会显示当前 Provider、模型和最多 6 次 Provider 传输尝试，并要求你确认后才会调用。"
                    : `本次候选允许审核：${authoringBridgeSlots.map((slotId) => SLOTS.find((slot) => slot.id === slotId)?.label ?? slotId).join("、")}；有可验证 Stage A 时会复用。最多 6 次 Provider 传输尝试，自动 Repair 和传输重试共用该额度；确认后启动，候选审核并保存前不修改 Draft。`)}
              </small>
            </section>}
          </details>}
          {!authoringRunUnavailable && !productWorkflowRun && hasAnyDefinedKitSkill && <details hidden={!legacyCombinedMode && moduleRoute.view !== "logic"} className="combat-ai-card combat-ai-advanced" id="combat-ai-creation" aria-label="工程化功能 · Typed / Runtime">
            <summary>工程化功能 · Typed 机制与 Runtime</summary>
            <div className="combat-ai-advanced-body">
            <header className="combat-ai-heading"><div><p className="section-label">高级入口</p><h2>局部修改与完整重提案</h2></div></header>
            <div className="combat-ai-mode-switch" role="group" aria-label="AI 创作方式">
              <button type="button" aria-pressed={aiMode === "full"} onClick={() => {setAiMode("full"); setAiScope("all");}}>完整技能组</button>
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
                    ? `${(providerBudgetStatus?.provider ?? providerSettings.provider)} / ${(providerBudgetStatus?.model ?? providerSettings.model)}`
                    : "Provider 路由或预算守卫未就绪"}</span>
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
            <button className="button-secondary combat-ai-submit" disabled={!kit || !aiBrief.trim() || busy || generationBlocked || !providerReady || (aiMode === "continue" && missingSkillSlots.length === 0)} onClick={() => void requestAiDesign()}>
              {busy ? "AI 处理中…" : aiMode === "full" ? "生成完整技能组" : aiMode === "continue" ? `补全${scopeLabel(requestedAiScope)}` : `修改${scopeLabel(requestedAiScope)}`}
            </button>
            {!aiBrief.trim() && <small role="status">先填写角色战斗设计要求，才能请求 AI 提案。</small>}
            {aiMode === "continue" && missingSkillSlots.length === 0 && <small role="status">当前没有待补全的必需技能；R 技能可合法保持未配置。</small>}
            {generationStatusUnconfirmed && <small role="status">任务状态未确认；系统不会自动重试。核对服务端任务记录前，暂不允许发起新的模型调用。</small>}
            {(busy || generationActive) && !generationStatusUnconfirmed && <small role="status">当前任务正在执行；请等待完成或停止后续步骤，再提交新的 AI 操作。</small>}
            {!providerReady && <small className="error-text">{providerReadinessMessage ?? (providerSettings ? "模型路由或传输预算保护未就绪；生成入口保持禁用。" : "正在读取模型配置；配置确认前不能生成。")}</small>}
            <details className="combat-ai-cost-details"><summary>模型调用与费用说明</summary>
              {aiMode === "full"
                ? <p>V6 完整候选最多 6 次 Provider 传输尝试，Stage A/B/C、最多一次 Stage B 自动 Repair 和所有传输重试共用该预算。SDK 自动重试关闭，单次逻辑请求最多 3 次传输尝试。Stage A 输出上限 3,072 tokens，其余生成阶段各 8,192 tokens。输出上限不限制总输入 Token 或金额，重试与部分失败请求也可能计费，实际费用未知。</p>
                : <p>单项技能最多 2 次调用（提案及一次有界自动纠错）；其他局部范围最多 1 次。实际费用按 Provider 用量结算。</p>}
              <p>V6 每次 Run 的已预留、已发起、已确认响应和状态未知尝试会分别审计；恢复任务继续沿用原额度。V6 完整候选保存在生成任务中；本阶段不会自动写入当前作品。局部提案只会在你接受后应用，保存草稿不会写入正式世界观。</p>
              {aiResult?.provider_audit && <p>最近调用：{aiResult.provider_audit.provider} / {aiResult.provider_audit.model} · {aiResult.provider_audit.usage?.total_tokens ?? "用量未知"} tokens</p>}
            </details>
            </div>
          </details>}
        </aside>
        <section className="combat-designer-main" data-testid="combat-module-content">
          {!legacyCombinedMode && !currentGenerationRun && !v6RunForReview && matchingPendingDesignFirstHistory.length > 0 && <aside className="combat-module-review-status" role="status" data-testid="pending-design-first-history-entry">
            <div>
              <p className="section-label">历史策划文稿</p>
              <p>{matchingPendingDesignFirstHistory.length === 1
                ? "发现一份与当前角色和 Draft 匹配的待审核策划方案。"
                : `发现 ${matchingPendingDesignFirstHistory.length} 份与当前角色和 Draft 匹配的待审核策划方案；请选择要查看的一份。`}</p>
            </div>
            <div className="combat-module-review-status-actions">
              <button className="button-primary" type="button" onClick={() => navigateToModule("review", {focus: null})}>
                {matchingPendingDesignFirstHistory.length === 1 ? "查看待审核方案" : "选择待审核方案"}
              </button>
            </div>
          </aside>}
          {directAuthoringDraft && ["logic", "simulation", "evaluation"].includes(moduleRoute.view) && <section className="combat-module-review-status" aria-label="工程化功能前置条件">
            <div>
              <p className="section-label">机制工程化状态</p>
              <h2>{moduleRoute.view === "logic" ? "机制逻辑图" : moduleRoute.view === "simulation" ? "配队推演" : "设计评估"}</h2>
              <p>当前作品是策划层 Authoring Draft。策划文本、资源关系和成长设想仍保存在草稿中；此页面不会把它们伪装成 Runtime 事件图、队伍模拟或编译评估结果。</p>
              <p>开始工程化前置条件：技能机制完成结构化映射并通过现有 Typed、Support、Canon 和 Runtime 校验。当前草稿状态：{directAuthoringDraft.mechanism_status} · Runtime {runtimeStatusLabel(directAuthoringDraft.runtime_status ?? "NOT_COMPILED")}。</p>
            </div>
            <div className="combat-module-review-status-actions">
              <button className="button-primary" type="button" onClick={() => navigateToModule("skill_editor", {skill: activeSkill, focus: null})}>返回技能编辑</button>
              <button className="button-secondary" type="button" onClick={() => navigateToModule("review", {focus: null})}>查看策划方案</button>
            </div>
          </section>}
          {!legacyCombinedMode && moduleRoute.view === "generation" && currentDesignFirstRun && <DesignFirstFailureDiagnostics run={currentDesignFirstRun} busy={busy} onReplay={() => void replayFailedStage(currentDesignFirstRun)} />}
          {!legacyCombinedMode && fullKitRun && ["generation", "review"].includes(moduleRoute.view)
            && (generationBlocked || fullKitRun.status === "FAILED" || fullKitRun.status === "CANCELLED") &&
              <section className="full-kit-progress" data-testid="full-kit-progress" aria-label="完整技能组生成进度">
                {generationStatusUnconfirmed ? <>
                  <strong role="alert">暂时无法确认进度，请先查询原任务，避免重复生成。</strong>
                  <button type="button" className="button-secondary" onClick={() => void refreshGenerationStatus()}>查询进度</button>
                </> : generationActive && currentGenerationProgress ? <>
                  <strong role="status">正在{generationStageLabel(fullKitRun.current_stage, fullKitRun.generation_contract)}</strong>
                  <progress aria-label="已完成步骤" value={currentGenerationProgress.completed} max={currentGenerationProgress.total} />
                  <span>已完成 {currentGenerationProgress.completed} / {currentGenerationProgress.total} 步，完成后自动进入审核。</span>
                  <button type="button" className="button-secondary" disabled={fullKitRun.cancel_requested} onClick={() => void cancelGeneration()}>
                    {fullKitRun.cancel_requested ? "正在停止…" : "停止后续步骤"}
                  </button>
                </> : <>
                  <strong>{fullKitRecovery ? generationRunStatusLabel(fullKitRun)
                    : fullKitRun.status === "CANCELLED" ? "生成已停止" : `${generationStageLabel(fullKitRun.current_stage, fullKitRun.generation_contract)}未完成`}</strong>
                  <p role={fullKitRecovery ? "status" : "alert"}>{skillRunErrorText(fullKitRun) ?? fullKitRun.failure_summary?.reason ?? "已完成的内容保留在任务中。"} 当前草稿未被覆盖。</p>
                  {fullKitRun.failure_summary?.next_action.text && <p>{fullKitRun.failure_summary.next_action.text}</p>}
                  {failureActions}
                  {!failureActions && canOfferGenerationResume(fullKitRun) && <button type="button" className="button-secondary" disabled={busy} onClick={() => void resumeGeneration()}>从中断处继续</button>}
                  <button type="button" className="button-secondary" onClick={() => navigateToModule("repair")}>{fullKitRecovery === "repaired" ? "查看修复记录" : "查看问题"}</button>
                </>}
              </section>}
          {!legacyCombinedMode && moduleRoute.view === "generation" && reviewingFullKit && candidateNeedsReview && <aside className="full-kit-actions">
            <strong>已有一套完整技能组等待审核</strong>
            <button className="button-secondary" type="button" onClick={() => navigateToModule("review")}>查看已生成的技能组</button>
          </aside>}
          {!legacyCombinedMode && moduleRoute.view === "generation" && <DesignFirstGenerationWorkspace
            characterName={kit?.display_name ?? directAuthoringDraft?.draft.character_name ?? "当前角色"}
            draftName={directDraftForCharacter
              ? directDraftForCharacter.draft.display_name?.trim()
                || legacyAuthoringDraftNames[directDraftForCharacter.draft_id]
                || directDraftForCharacter.draft.skills.basic_attack?.name
                || `${directDraftForCharacter.draft.character_name || "角色"} · 方案`
              : null}
            intent={moduleRoute.intent}
            brief={aiBrief}
            onBriefChange={(value) => {
              setAiBrief(value);
              setBriefLengthError(null);
              setBriefSaveState(value === savedCreativeBrief ? "saved" : "local");
              try {
                if (selectedCharacterId) {
                  const storageKey = activeCreativeBriefDraftId
                    ? authoringDraftCreativeBriefStorageKey(selectedCharacterId, activeCreativeBriefDraftId)
                    : creativeBriefStorageKey(selectedCharacterId);
                  window.localStorage.setItem(storageKey, value);
                }
                setBriefStorageFailed(false);
              } catch {
                setBriefStorageFailed(true);
                setBriefSaveState("failed");
                setError("浏览器暂存创作要求失败；请检查本机存储权限。 ");
              }
            }}
            briefDirty={creativeBriefDirty}
            hasDraftTarget={creativeBriefHasDraftTarget}
            onSaveBrief={(value) => saveCreativeBrief(value)}
            history={designFirstHistory}
            historyStatus={designFirstHistoryStatus}
            sourceRunId={designFirstSourceRunId}
            onSourceRunChange={setDesignFirstSourceRunId}
            deliverableScope={designFirstScopeSelection?.characterId === kit?.character_id
              ? designFirstScopeSelection?.scope : undefined}
            onDeliverableScopeChange={(scope) => setDesignFirstScopeSelection(
              scope && kit ? {characterId: kit.character_id, scope} : null,
            )}
            onGenerate={() => void requestDesignFirst()}
            onGenerateFull={() => void requestAiDesign("all", {productFlow: true, authoringDirect: true})}
            onGenerateRuntimeV6={() => void requestAiDesign("all", {productFlow: true})}
            useSavedPlan={hasPlanOnlyDraft ? includeSavedPlan : undefined}
            onUseSavedPlan={(enabled) => setIgnoredPlanKey(enabled ? null : savedPlanEditKey)}
            fullDisabledReason={fullGenerationDisabledReason}
            briefDisabled={!kit || generationActive || busy || Boolean(draftLoadFailure)}
            saveDisabled={busy}
            sourceDisabled={busy || generationActive}
            submitDisabled={!kit || !aiBrief.trim() || !providerReady || busy || generationBlocked || generationActive}
            generating={generationActive}
            provider={providerBudgetStatus?.provider ?? "读取中"}
            model={providerBudgetStatus?.model ?? "读取中"}
            sourceFingerprint={kit?.source_fingerprint}
          />}
          {compiledRuntimeAuthoringDraftId && draftRecord && !legacyCombinedMode && ["overview", "review", "skill_editor", "growth"].includes(moduleRoute.view) && <section className="combat-canon-finalized-banner" role="status" aria-label="Runtime 候选提示" style={{marginBottom: "12px"}}>
            <p><strong>当前打开的是编译出的 Runtime 候选（只读），不是你的创作草稿。</strong></p>
            <p>要将定稿写入正式角色库（Canon）或修改技能/命座/数值，请切回原创作草稿。</p>
            <div className="combat-canon-finalized-actions" style={{marginTop: "8px"}}>
              <button
                className="button-primary"
                type="button"
                disabled={busy}
                onClick={() => {
                  void openAuthoringDraft(compiledRuntimeAuthoringDraftId, draftRecord.character_id).then(() => {
                    navigateToModule("review");
                  });
                }}
              >返回创作草稿并写入 Canon</button>
            </div>
          </section>}
          {!legacyCombinedMode && moduleRoute.view === "review" && currentDesignFirstRun && designFirstSourceVersionMatches
            && designFirstReviewStatus === "PENDING_REVIEW" && <aside className="full-kit-actions" data-testid="complete-existing-plan">
              <div><strong>把这份文稿做成可编辑的技能组</strong>
                <p>沿用当前正文，补齐技能机制、数值、等级成长和六命座。原文稿保留，无需先采纳。</p>
                {fullGenerationDisabledReason && <small>{fullGenerationDisabledReason}</small>}
              </div>
              <button type="button" className="button-primary" disabled={Boolean(fullGenerationDisabledReason) || !designFirstMarkdown.trim()}
                onClick={() => void requestAiDesign("all", {
                  productFlow: true,
                  authoringDirect: true,
                  fullKitBrief: `依据以下策划原稿完成整套技能，保留人物表达和核心玩法，补齐并校准数值、成长和六命座。\n\n${designFirstMarkdown}`,
                })}>
                按文稿生成完整技能组（策划直出）
              </button>
            </aside>}
          {!deferConfirmedDesignFirstReviewBelowAuthoring && !reviewingFullKit && designFirstReviewElement}
          {moduleRoute.view === "growth" && Boolean(directDraftForCharacter?.draft.numeric?.values.length) &&
            <section className="saved-kit-numbers" data-testid="saved-kit-numbers" aria-label="已保存的技能数值">
              <h2>已保存的技能数值</h2>
              <div>
                {directDraftForCharacter?.draft.numeric?.values.map((entry) => {
                  const levels = entry.level_values;
                  return <article data-numeric-entry="" key={entry.authoring_id}>
                    <strong>{entry.label || entry.authoring_id}</strong>
                    <span>{formatNumericPoint(entry.value, entry.unit)}</span>
                    {levels.length === AUTHORING_SKILL_LEVEL_COUNT && <details>
                      <summary>1 级 {levels[0]} · 12 级 {levels[11]} · 15 级 {levels[14]}</summary>
                      <ol>{levels.map((value, index) => <li key={index}>{index + 1} 级 {formatNumericPoint(value, entry.unit)}</li>)}</ol>
                    </details>}
                  </article>;
                })}
              </div>
            </section>}
          {!legacyCombinedMode && moduleRoute.view === "overview" && (kit || directAuthoringDraft) && <section className="combat-module-overview" aria-label="战斗设计总览" data-testid="combat-module-overview">
            <header className="combat-module-section-heading">
              <div>
                <p className="section-label">Intent · Design · Generation · Evaluation</p>
                <h2>{directAuthoringDraft?.draft.character_name || kit?.display_name || "角色战斗设计"}</h2>
                <p>当前工作始终绑定角色 {selectedCharacterId || "尚未选择"} 与同一份 Authoring Draft。AI 候选需审核后才会保存，Canon 发布另行确认。</p>
              </div>
              <span className="combat-status-pill" data-status={visibleDraftValidation?.status === "PASSED" ? "complete" : "pending"}>
                {directDraftForCharacter && Object.keys(directDraftForCharacter.draft.skills).length === 0
                  ? directDraftForCharacter.draft.design_first_plan
                    ? "策划方案已保存 · 结构化技能尚未录入"
                    : "空白草稿 · 尚未开始设计"
                  : visibleDraftValidation ? visibleDraftValidation.status === "PASSED" ? "当前 Draft 已通过校验" : `待处理 ${visibleDraftValidation.issues.length} 项` : "等待当前草稿校验"}
              </span>
            </header>
            <div className="combat-module-overview-meta">
              <span>当前作品 · {directAuthoringDraft?.draft.character_name ?? kit?.display_name ?? "尚未选择角色"}</span>
              <span>修订 · {activeDraftRevision ?? "未保存"}</span>
              <span>保存状态 · {saveStateLabel}</span>
              <span data-testid="overview-ai-candidate-state">{matchingPendingDesignFirstHistory.length > 0
                ? `策划方案 · ${matchingPendingDesignFirstHistory.length} 份待审核`
                : currentDesignFirstRun ? `策划方案 · ${designFirstStatusLabel}` : `AI 候选 · ${v6CandidateStatus}`}</span>
            </div>
            {directDraftForCharacter?.draft.design_first_plan && <SavedDesignFirstPlanWorkspace
              plan={directDraftForCharacter.draft.design_first_plan}
              statusLabel={directDraftForCharacter.creative_finalized
                ? "策划方案已保存 · 结构化已定稿"
                : Object.keys(directDraftForCharacter.draft.skills).length > 0
                  ? "策划方案已保存 · 结构化已录入"
                  : undefined}
              markdown={savedDesignFirstMarkdown}
              editing={savedDesignFirstPlanEditing}
              dirty={savedDesignFirstPlanDirty}
              conflict={savedDesignFirstPlanConflict}
              notice={savedDesignFirstPlanNotice}
              busy={busy}
              onMarkdownChange={(value) => {
                updateSavedPlanEdit({markdown: value, notice: ""});
              }}
              onSave={() => void saveSavedDesignFirstPlan()}
              onCancel={() => setSavedPlanEditState(null)}
              onReload={() => {
                if (!window.confirm("重新载入会放弃尚未保存的策划修改。继续吗？")) return;
                setSavedPlanEditState(null);
                void openAuthoringDraft(directDraftForCharacter.draft_id, directDraftForCharacter.character_id, true);
              }}
              onEdit={() => updateSavedPlanEdit({editing: true})}
            />}
            <section className="combat-module-overview-skills" aria-label="当前技能摘要">
              <header>
                <h3>{candidateNeedsReview ? "当前已保存草稿" : directAuthoringDraft ? "当前技能方案" : referenceTitle}</h3>
                <span>{candidateNeedsReview ? "AI 候选尚未采纳" : directAuthoringDraft ? "Authoring Draft 内容" : draftRecord ? `SkillKit Draft r${draftRecord.revision} · 只读参考` : referenceLabel}</span>
              </header>
              {!candidateNeedsReview && !directAuthoringDraft && !draftRecord && kit && <p role="note">{showingHistoricalKit
                ? "下列技能属于历史定稿，仅供参考。"
                : selectedDesignStatus === "CANON_FINALIZED" && !SLOTS.some(({id}) => kit.skills[id]?.status === "DEFINED")
                  ? "正式角色库已保存策划定稿，下列槽位显示工程化技能组的状态。"
                  : "以下是角色正式库中的技能组，只供查阅。"}</p>}
              {candidateNeedsReview
                ? <details data-testid="current-draft-skill-summary">
                  <summary>查看当前草稿技能概况</summary>
                  <p>以下内容仅属于已保存草稿；完整 AI 方案在上方待审核，尚未写入草稿。</p>
                  <div>{currentDraftSkillSummaryCards}</div>
                </details>
                : <div>{currentDraftSkillSummaryCards}</div>}
            </section>
            <div className="combat-module-overview-actions">
              {compiledRuntimeAuthoringDraftId && draftRecord ? (
                <>
                  <button className="button-primary" type="button" onClick={() => {
                    void openAuthoringDraft(compiledRuntimeAuthoringDraftId, draftRecord.character_id).then(() => {
                      navigateToModule("review");
                    });
                  }}>返回创作草稿并写入 Canon</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("review")}>查看 Runtime 候选</button>
                </>
              ) : directDraftForCharacter?.creative_finalized ? (
                <>
                  {!(currentSource?.formal_design_association === "THIS_DRAFT"
                    || directDraftForCharacter.canon_publication_status === "CREATIVE_DESIGN_WRITTEN"
                    || directDraftForCharacter.canon_publication_status === "RUNTIME_KIT_WRITTEN") ? (
                    <button
                      className="button-primary"
                      type="button"
                      disabled={busy || savedAuthoringEditorDirty}
                      data-testid="overview-direct-publish-canon"
                      onClick={() => void quickFinalizeAndPublishFromOverview(directDraftForCharacter)}
                    >
                      {busy ? "正在写入正式角色库…" : "直接写入正式角色库（Canon）"}
                    </button>
                  ) : (
                    <button className="button-primary" type="button" onClick={() => navigateToModule("review")}>
                      查看定稿与 Canon 状态
                    </button>
                  )}
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("review")}>查看审核详情</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("skill_editor")}>查看技能编辑</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("generation")}>AI 创作 / 重生成</button>
                </>
              ) : (visibleDraftValidation?.issues.length ?? 0) > 0 ? (
                <>
                  <button className="button-primary" type="button" onClick={() => navigateToModule("repair", {from: "review"})}>处理 {visibleDraftValidation?.issues.length} 项问题</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("review")}>审核方案</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("skill_editor")}>编辑技能</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("generation")}>进入 AI 生成</button>
                </>
              ) : directDraftForCharacter && Object.keys(directDraftForCharacter.draft.skills).length > 0 ? (
                <>
                  {visibleDraftValidation?.status === "PASSED" && (directDraftForCharacter.finalization_blockers?.length ?? 0) === 0 ? (
                    <button
                      className="button-primary"
                      type="button"
                      disabled={busy || savedAuthoringEditorDirty}
                      data-testid="overview-quick-finalize-and-publish"
                      onClick={() => void quickFinalizeAndPublishFromOverview(directDraftForCharacter)}
                    >
                      {busy ? "正在定稿并写入正式角色库…" : "一键定稿并写入正式角色库（Canon）"}
                    </button>
                  ) : (
                    <button className="button-primary" type="button" onClick={() => navigateToModule("review")}>审核方案并定稿</button>
                  )}
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("review")}>查看审核详情</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("skill_editor")}>编辑技能</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("generation")}>进入 AI 生成</button>
                </>
              ) : (
                <>
                  <button className="button-primary" type="button" onClick={() => navigateToModule("generation")}>进入 AI 生成</button>
                  <button className="button-secondary" type="button" onClick={() => navigateToModule("review")}>审核方案</button>
                </>
              )}
            </div>
          </section>}
          {moduleRoute.view === "repair" && <ProblemHandlingPanel
            renderRepair={renderProblemRepair}
            validation={visibleDraftValidation}
            validationLoadState={problemValidationLoadState}
            validationLoadMessage={problemValidationLoadMessage}
            onRetryValidation={retryProblemValidation}
            run={currentGenerationRun}
            numericTargets={routeDirectDraft?.numeric_target_catalog?.targets ?? []}
            currentDraft={routeDirectDraft?.draft ?? null}
            focusedIssue={moduleRoute.focus}
            restoreScrollY={pendingProblemScrollY}
            unresolvedMechanicSourceCount={authoringWorkflow?.unresolvedMechanicSourceCount ?? 0}
            needsNumeric={authoringWorkflow?.needsNumeric ?? false}
            onSelectIssueGroup={(groupId) => navigateToModule("repair", {focus: groupId})}
            onScrollRestored={clearProblemScrollRestore}
              onReviewIssue={(slot, fieldPath) => navigateToModule("skill_editor", {skill: slot ?? moduleRoute.skill, focus: fieldPath, from: "repair"})}
            onGenerationIssue={(slot, issueId) => navigateToModule("repair", {skill: slot ?? moduleRoute.skill, focus: issueId, from: "repair"})}
            onDesignMissingNumbers={(slot) => navigateToModule("generation", {skill: slot ?? moduleRoute.skill, focus: null, from: "repair"})}
            onReviewMechanics={() => {
              navigateToModule("skill_editor", {skill: moduleRoute.skill ?? activeSkill, focus: null, from: "repair"});
              window.requestAnimationFrame(() => {
                const authoring = document.querySelector<HTMLDetailsElement>(".combat-authoring-container");
                if (authoring) authoring.open = true;
                document.querySelector<HTMLButtonElement>('[data-product-step="skills"]')?.click();
                document.querySelector<HTMLElement>('[data-testid="mechanic-recovery-review"]')?.scrollIntoView({block: "center"});
              });
            }}
          />}
          {!kit && !directAuthoringDraft && !currentGenerationRun && <div hidden={moduleRoute.view === "brief" || moduleRoute.view === "generation" || (moduleRoute.view === "repair" && problemValidationLoadState !== "NOT_REQUIRED")} className="empty-state"><strong>{loading ? "正在读取角色与草稿…" : "选择一个角色或新建草稿"}</strong></div>}
          {!kit && !directAuthoringDraft && currentGenerationRun && moduleRoute.view === "overview" && <div className="empty-state"><strong>已恢复生成任务；请进入 AI 生成或方案审核查看任务内容。</strong></div>}
          {(kit || directAuthoringDraft || currentGenerationRun) && <>
            {!legacyCombinedMode && moduleRoute.view === "review" && !v6RunForReview && !currentDesignFirstRun && emptyAuthoringDraft && matchingPendingDesignFirstHistory.length === 0 && <section className="combat-module-review-status" aria-label="方案审核状态" data-testid="combat-module-review-status">
              <div>
                <p className="section-label">Design Layer · 方案审核</p>
                <h2>{directDraftForCharacter?.draft.design_first_plan ? "策划方案已保存" : "尚未开始设计"}</h2>
                <p>{directDraftForCharacter?.draft.design_first_plan
                  ? "完整中文策划文本已经保存在当前草稿；结构化技能尚未录入，Runtime 尚未工程化。"
                  : "可在 AI 创作中一次生成技能、数值和六命座，也可以打开技能编辑器手动开始。"}</p>
              </div>
              <div className="combat-module-review-status-actions">
                <button className="button-primary" type="button" onClick={() => navigateToModule("generation")}>AI 创作</button>
                <button className="button-secondary" type="button" onClick={() => navigateToModule("skill_editor", {skill: "basic_attack", focus: null})}>手动编辑技能</button>
              </div>
            </section>}
            {!legacyCombinedMode && moduleRoute.view === "review" && !reviewingFullKit && !currentDesignFirstRun && !emptyAuthoringDraft && matchingPendingDesignFirstHistory.length === 0 && <section className="combat-module-review-status" aria-label="方案审核状态" data-testid="combat-module-review-status">
              <div>
                <p className="section-label">Design Layer · 方案审核</p>
                <h2>{candidateUiState === "APPLIED"
                  ? "已采纳的 AI 方案"
                  : candidateUiState === "PARTIALLY_APPLIED"
                    ? "部分采纳的 AI 方案"
                    : candidateUiState === "ACCEPTANCE_SCOPE_UNKNOWN"
                      ? "已有采纳记录 · 范围待核对"
                    : "审核当前作品与待接受候选"}</h2>
                <p>{candidateUiState === "APPLIED"
                  ? "当前 Draft 已包含该 Run 的完整候选。下方保留原方案与采纳审计供查看；本区域不再提供重复采纳操作。"
                  : candidateUiState === "PARTIALLY_APPLIED"
                    ? "当前 Draft 已保存部分选择。已采纳内容会标明并锁定；其余候选仍可审核，通过 revision/CAS 保存。"
                    : candidateUiState === "ACCEPTANCE_SCOPE_UNKNOWN"
                      ? "当前 Run 存在成功采纳记录，但旧审计没有选择范围。为避免重复写入，下方仅展示原始方案与审计。"
                    : v6RunForReview?.status === "SUCCEEDED"
                      ? "AI 候选仍与 Draft 分离；选择完整或局部内容，完成影响预览后再通过 revision/CAS 保存。"
                      : "此处编辑现有作品、审核提案和 Numeric Target。保存到 Draft 不等于创作定稿、Runtime 验证或 Canon 发布。"}</p>
              </div>
              <div className="combat-module-review-status-actions">
                <span>{emptyAuthoringDraft ? "尚未开始设计；工程化前不会展示默认校验问题。" : visibleDraftValidation ? `Draft r${visibleDraftValidation.revision} · ${visibleDraftValidation.issues.length} 项校验问题` : "当前 Draft 校验状态尚未返回"}</span>
                {((visibleDraftValidation?.issues.length ?? 0) > 0 || (issueCenterModel?.issues.length ?? 0) > 0) && <button className="button-secondary" type="button" onClick={() => navigateToModule("repair", {
                  skill: (reviewIssueForCurrentSkill ? validationIssueSkillSlot(reviewIssueForCurrentSkill) : null) ?? moduleRoute.skill,
                  focus: reviewIssueForCurrentSkill?.field_path ?? issueCenterModel?.issues.find((issue) => issue.scope !== "CURRENT_DRAFT")?.id ?? null,
                  from: "review",
                })}>{reviewIssueForCurrentSkill
                  ? `查看${skillLabel(validationIssueSkillSlot(reviewIssueForCurrentSkill) ?? selectedReviewSkill)}的相关问题`
                  : "查看问题与修复入口"}</button>}
              </div>
            </section>}
            {authoringContinuationRun
              && (directDraftHasAuthoringRun || (productWorkflowRun && !directAuthoringDraft))
              && <div className="combat-authoring-run-container" hidden={!legacyCombinedMode && (!["skill_editor", "growth", "review"].includes(moduleRoute.view)
                || (moduleRoute.view === "review" && reviewingFullKit && candidateNeedsReview))}>
              <AuthoringDraftPanel
              key={authoringContinuationRun.run_id + ":" + (directAuthoringDraft?.draft_id ?? "")}
              run={authoringContinuationRun}
              moduleView={!legacyCombinedMode ? moduleRoute.view : undefined}
              moduleFocus={moduleRoute.focus}
              onRegisterCommands={(commands) => { savedAuthoringDraftCommandsRef.current = commands; }}
              skillRevisionProviderLabel={providerBudgetStatus?.ready ? providerBudgetStatus.provider + " / " + providerBudgetStatus.model : "模型未就绪"}
              onSavedRecord={handleSavedAuthoringRecord}
              generationBlocked={generationBlocked}
              initialDraftRecord={directAuthoringDraft}
              repairRequest={null}
              focusTarget={moduleFocusTarget}
              onRepairEvent={() => {}}
              onDraftStatus={(_status, message) => setNotice(message)}
              providerReady={providerReady}
              guidedCompletionRequest={guidedCompletionRequest}
              mechanicRecoveryRequest={mechanicRecoveryRequest}
              onMechanicRecoveryRequestHandled={handleMechanicRecoveryRequestHandled}
              guidedCancelSignal={guidedCancelSignal}
              onStartNumericGeneration={(redesignExisting) => startGuidedCompletion("numbers", redesignExisting)}
              onWorkflowSnapshot={reportAuthoringWorkflow}
              onCompletionProgress={reportGuidedProgress}
              onRunRefresh={refreshGenerationRun}
              onOpenRuntimeDraft={(runtimeDraftId) => { void openDraft(runtimeDraftId); }}
              onOpenGeneration={() => navigateToModule("generation", {focus: null})}
              professionalDetailsInitiallyOpen={legacyCombinedMode}
              minimalWorkspace={Boolean(acceptedDesignFirstRun && !legacyCombinedMode)}
            />
              </div>}
            {deferConfirmedDesignFirstReviewBelowAuthoring && designFirstReviewElement}
            {directAuthoringDraft && !directDraftHasAuthoringRun && <div hidden={!legacyCombinedMode && moduleRoute.view !== "skill_editor" && moduleRoute.view !== "growth"}><SavedAuthoringDraftEditor
              key={directAuthoringDraft.draft_id}
              record={directAuthoringDraft}
              activeSkill={activeSkill}
              onSelectSkill={selectCombatSkill}
              panel={moduleRoute.view === "growth" ? "growth" : "skills"}
              onRegisterCommands={(commands) => { savedAuthoringDraftCommandsRef.current = commands; }}
              skillRevisionRun={skillRevisionRun}
              skillRevisionSlot={selectedReviewSkill}
              skillRevisionProviderReady={providerReady}
              skillRevisionProviderLabel={providerBudgetStatus?.ready ? `${providerBudgetStatus.provider} / ${providerBudgetStatus.model}` : providerReadinessMessage ?? "模型配置未就绪"}
              skillRevisionBlocked={generationBlocked}
              onRunRefresh={refreshGenerationRun}
              onDirtyChange={setSavedAuthoringEditorDirty}
              onOpenRuntimeDraft={(runtimeDraftId) => { void openDraft(runtimeDraftId); }}
              onSaved={(saved) => {
                if (selectedCharacterIdRef.current !== (saved.character_id ?? selectedCharacterId)) return;
                setDirectAuthoringDraft(saved);
                setSavedAuthoringEditorDirty(false);
                void refreshDrafts().catch((caught) => {
                  setNotice(safeMessage(caught, "草稿已保存，但列表刷新失败。"));
                });
              }}
            /></div>}
            {v6RunForReview?.status === "SUCCEEDED" && v6RunForReview.generation_mode === "authoring_direct" && (
              <div hidden={!legacyCombinedMode && moduleRoute.view !== "review"}>
                <AuthoringDirectReviewPanel
                  key={v6RunForReview.run_id}
                  run={v6RunForReview}
                  currentDraft={directDraftForCharacter}
                  busy={busy}
                  onReviewed={({generation_run: updatedRun, authoring_draft: savedDraft, publishedToCanon}) => {
                    setGenerationRun(updatedRun);
                    updateTrackedSkillRun(updatedRun);
                    setPersistedV6Candidate(updatedRun);
                    if (savedDraft) {
                      setDirectAuthoringDraft(savedDraft);
                      setSelectedAuthoringDraftId(savedDraft.draft_id);
                      setSavedAuthoringEditorDirty(false);
                      void refreshDrafts();
                      setNotice(
                        publishedToCanon
                          ? `已采纳、定稿并写入正式角色库（Canon）！定位、技能、六命座与 1–15 级数值均已落盘。`
                          : `策划直出方案已采纳并写入创作草稿（第 ${savedDraft.revision} 版）；现在可直接一键定稿并写入正式角色库（Canon）。`,
                      );
                      navigateToModule("review", {focus: null, skipUnsavedConfirmation: true});
                    } else {
                      setNotice("已拒绝该策划直出方案；原草稿未修改。");
                    }
                  }}
                />
              </div>
            )}
            {v6RunForReview && !currentDesignFirstRun && v6RunForReview.generation_mode !== "authoring_direct" && <section hidden={!legacyCombinedMode && moduleRoute.view !== "review"} aria-label="V6 候选隔离状态" data-testid="v6-candidate-isolation">
              <p>{candidateUiState === "APPLIED"
                ? "该 Run 的完整方案已写入 Draft；原始 Generation Run 和采纳审计仍保留。"
                : candidateUiState === "PARTIALLY_APPLIED"
                  ? "该 Run 的部分内容已写入 Draft；已采纳项锁定，未采纳项仍可审核。"
                  : candidateUiState === "ACCEPTANCE_SCOPE_UNKNOWN"
                    ? "该 Run 有采纳记录，但旧审计缺少选择范围；为防止重复采纳，内容只读保留。"
                  : lastV6Acceptance
                    ? "候选已有采纳记录；当前仍按审计记录逐项核对已保存范围。"
                : "候选仍与当前作品隔离；查看候选本身不会修改 Draft。"}</p>
              {v6InputDraft && <small>输入草稿 {v6InputDraft.draft_id} · 修订 {v6InputDraft.revision}</small>}
              {v6CandidateDraftStale && <p role="alert">候选来源 Draft 已在最近一次采纳后再次变化。原候选和审计仍保留；当前不能用旧版本覆盖新作品。</p>}
            </section>}
            {v6RunForReview?.status === "SUCCEEDED" && !currentDesignFirstRun && v6RunForReview.generation_mode !== "authoring_direct" && <div hidden={!legacyCombinedMode && moduleRoute.view !== "review"}><V6CandidateAcceptancePanel
              key={v6RunForReview.run_id}
              active={legacyCombinedMode || moduleRoute.view === "review"}
              run={v6RunForReview}
              expectedDraftId={v6CandidateDraftId}
              expectedDraftRevision={v6CandidateDraftRevision}
              hasUnboundAuthoringDrafts={hasUnboundV6AuthoringDrafts}
              numericTargets={directDraftForCharacter?.numeric_target_catalog?.targets ?? []}
              currentDraft={directDraftForCharacter?.draft ?? null}
              onActivateRun={activateV6Run}
              currentDraftIssues={visibleDraftValidation?.issues ?? []}
              onLocateNumericTarget={(location) => {
                const issue = visibleDraftValidation?.issues.find((item) =>
                  (location.targetId && item.target_id === location.targetId)
                  || (location.authoringId && item.authoring_id === location.authoringId)
                  || (location.fieldPath && (item.field_path === location.fieldPath || item.source_path === location.fieldPath)),
                );
                const target = directDraftForCharacter?.numeric_target_catalog?.targets.find((item) =>
                  item.key === location.targetId
                  || item.key === location.authoringId
                  || item.saved_authoring_id === location.authoringId,
                );
                const slotValue = issue?.decision_skill_slot ?? target?.skill_slot;
                const slot = slotValue && SLOTS.some((item) => item.id === slotValue)
                  ? slotValue as CombatSkillSlotV2
                  : skillSlotFromDiagnosticPath(location.fieldPath ?? issue?.source_path ?? issue?.field_path ?? "");
                const fieldPath = issue?.source_path ?? location.fieldPath ?? issue?.field_path ?? null;
                navigateToModule("skill_editor", {
                  skill: slot ?? moduleRoute.skill,
                  focus: fieldPath,
                  from: "repair",
                });
              }}
              onApplied={(savedDraft, updatedRun) => {
                setDirectAuthoringDraft(savedDraft);
                setSelectedAuthoringDraftId(savedDraft.draft_id);
                setGenerationRun(updatedRun);
                updateTrackedSkillRun(updatedRun);
                setPersistedV6Candidate(updatedRun);
                if (summarizeV6CandidateAcceptance(updatedRun).status === "FULL") {
                  // A submitted manuscript can extend an empty or shorter local brief. Keep only edits
                  // made after submission, otherwise the old cache would shadow the accepted brief.
                  if (creativeBriefKey) {
                    try {
                      const cached = window.localStorage.getItem(creativeBriefKey);
                      const accepted = savedDraft.draft.creative_brief ?? "";
                      if (cached !== null && (accepted === completeKitBrief(cached)
                        || accepted === completeKitBrief(cached, savedPlan?.reviewed_markdown))) {
                        window.localStorage.removeItem(creativeBriefKey);
                      }
                    } catch {
                      setError("技能组已保存，但本机创作要求暂存未能清理。请核对已保存的要求。");
                    }
                  }
                  setPendingAiResult(null);
                  setPendingAiGenerationRunId(null);
                  setPendingAiScope(null);
                  setPendingAiBaseKit(null);
                  setPendingAiBaseKitSource(null);
                }
                rememberLastSavedDraft(savedDraft.character_id ?? selectedCharacterId, {
                  kind: "authoring",
                  draftId: savedDraft.draft_id,
                });
                replaceCombatContextQuery(savedDraft.character_id ?? selectedCharacterId, savedDraft.draft_id, updatedRun.run_id);
                setNotice(`已保存到本机草稿（第 ${savedDraft.revision} 版），可继续编辑。正式角色库未改变。`);
                void refreshDrafts().catch((caught) => {
                  setAuthoringDraftListError(safeMessage(caught, "采纳已保存，但作品列表刷新失败。"));
                });
              }}
            /></div>}
            {reviewingFullKit && moduleRoute.view === "review" && <details className="combat-design-first-advanced">
              <summary>查看历史策划文稿</summary>
              {designFirstReviewElement}
            </details>}
            <div hidden={!legacyCombinedMode && moduleRoute.view !== "generation" && moduleRoute.view !== "repair"}>
              {moduleRoute.view === "repair"
                ? generationRunPanel
                : generationRunPanel && <details className="combat-authoring-advanced combat-workbench-history" aria-label="工程化 Run 信息">
                  <summary>查看工程化 Run 信息</summary>
                  {generationRunPanel}
                </details>}
            </div>
            {showLegacyKitViews && <div hidden={!legacyCombinedMode && moduleRoute.view !== "review"}><AIReviewFeedback feedback={legacyReviewFeedback} source="legacy-design" /></div>}
            {pendingAiResult && !currentDesignFirstRun && (!reviewingFullKit || !lastV6Acceptance) &&
              <section hidden={!legacyCombinedMode && moduleRoute.view !== "review"} className="field-card full combat-ai-proposal" data-ai-review-key={legacyReviewKey} aria-label="AI 提案预览" data-testid="ai-proposal-preview">
              <details open={!reviewingFullKit} className="combat-design-first-advanced">
              <summary>{reviewingFullKit ? "与原稿对比、查看校准依据和技术检查" : "查看提案详情"}</summary>
              <div>
                <p className="section-label">AI 提案</p>
                <strong role="heading" aria-level={2} tabIndex={-1} data-ai-review-heading>{pendingScope === "all" ? `${pendingAiResult.kit.display_name} · 完整技能组` : `${scopeLabel(pendingScope)}提案`}</strong>
                {comparisonAvailable && <button className="button-secondary" type="button" aria-pressed={compareOpen} onClick={() => setCompareOpen((open) => !open)}>
                  {compareOpen ? "返回提案概览" : pendingScope === "all" ? "与生成前方案对比" : "与当前技能组对比"}
                </button>}
              </div>
              {pendingScope === "all" && pendingAiBaseKit && <p role="note">
                {pendingAiBaseKitSource === "REQUEST_SNAPSHOT"
                  ? "生成前方案来自发起任务时的页面快照，可能包含当时尚未保存的编辑。"
                  : "生成前方案来自 generation-run 保存的服务端基线；它不包含浏览器中未提交的编辑。"}
              </p>}
              {pendingScope === "all" && !comparisonAvailable && <p role="note">
                原始生成前基线不可用或角色不匹配，无法安全对比；当前草稿不会被冒充为生成前方案。
              </p>}
              {pendingFullGenerationRun && <section aria-label="完整生成校验结果" data-testid="full-generation-validation">
                <h3>完整生成检查</h3>
                <p>
                  编译：{generationStageStatusLabel(pendingFullGenerationRun.stage_status.compile ?? "NOT_RUN")} ·
                  机制验证：{mechanismStatusLabel(pendingFullGenerationRun.stage_status.mechanism_validation)} ·
                  人工审核：待确认
                </p>
                {pendingFullGenerationRun.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
                  ? <p>完整候选保存在 Generation Run；只有你明确审核并保存后才会写入 Authoring Draft。</p>
                  : <p>当前结果仍是待审核草稿。采纳只保存到本地工作草稿，不会写入正式 Canon。</p>}
              </section>}
              {pendingFullGenerationRun?.integrated_numeric_design && <IntegratedNumericDesignReview
                run={pendingFullGenerationRun}
                design={pendingFullGenerationRun.integrated_numeric_design}
                isolatedCandidate={pendingFullGenerationRun.generation_contract === V6_UNIFIED_GENERATION_CONTRACT}
              />}
              {pendingFullGenerationRun?.core_proposal && <section aria-label="生成的核心机制">
                <h3>核心机制</h3>
                <AuthoringConceptSummary concept={pendingFullGenerationRun.core_proposal} />
              </section>}
              {compareOpen && pendingComparison && <SkillKitComparisonView
                comparison={pendingComparison}
                beforeTitle={pendingScope === "all" ? "生成前方案" : "当前设计"}
              />}
              {pendingScope === "all" && !(compareOpen && pendingComparison) && <div className="combat-proposal-skills">
                {SLOTS.map((slot) => {
                  const skill = pendingAiResult.kit.skills[slot.id];
                  const mechanics = [
                    ...skill.effects.map((effect, index) => ({key: `effect:${index}`, label: "技能效果", effect})),
                    ...skill.resource_rules.map((effect, index) => ({key: `resource:${index}`, label: "资源规则", effect})),
                    ...skill.state_transitions.map((effect, index) => ({key: `state:${index}`, label: "状态规则", effect})),
                  ];
                  const mechanicCount = skill.effects.length + skill.resource_rules.length + skill.state_transitions.length
                    + Object.values(skill.modes).reduce((total, mode) => total + mode.effects.length + mode.resource_rules.length + mode.state_transitions.length, 0);
                  const skillFacts = [
                    `机制 ${mechanicCount} 项`,
                    skill.cooldown_seconds !== null ? `冷却 ${skill.cooldown_seconds} 秒` : null,
                    skill.charges !== null ? `充能 ${skill.charges}` : null,
                    skill.conditions.length > 0 ? `触发条件 ${skill.conditions.length} 条` : null,
                    Object.keys(skill.modes).length > 0 ? `技能模式 ${Object.keys(skill.modes).length} 个` : null,
                  ].filter((fact): fact is string => fact !== null);
                  return <article key={slot.id}>
                    <strong>{slot.label} · {skill.status === "DEFINED" ? skill.name : skill.status === "NO_SKILL" ? "不配置" : "待设计"}</strong>
                    <p>{skill.description || "无描述"}</p>
                    <small>{skillFacts.join(" · ")}</small>
                    {mechanics.length > 0 && <div aria-label={`${slot.label}结构化机制`}>
                      {mechanics.map((mechanic, index) => <StructuredEffectSummary
                        key={mechanic.key}
                        effect={mechanic.effect}
                        index={index}
                        label={mechanic.label}
                      />)}
                    </div>}
                    {skill.conditions.length > 0 && <details>
                      <summary>查看 {slot.label} 触发条件</summary>
                      <ul>{skill.conditions.map((condition, index) => {
                        const presentation = presentStructuredEffect(condition);
                        return <li key={`${slot.id}:condition:${index}`}>
                          {presentation.facts.length > 0 ? presentation.facts.join("；") : `已配置第 ${index + 1} 项结构化条件`}
                          {presentation.hasUntranslatedMechanics && <details>
                            <summary>技术详情</summary>
                            <code>{presentation.technicalText || "无"}</code>
                          </details>}
                        </li>;
                      })}</ul>
                    </details>}
                    {Object.entries(skill.modes).length > 0 && <details>
                      <summary>查看 {slot.label} 技能模式</summary>
                      {Object.entries(skill.modes).map(([modeId, mode]) => <article key={`${slot.id}:mode:${modeId}`}>
                        <strong>{mode.name || `模式 ${modeId}`}</strong>
                        {mode.description && <p>{mode.description}</p>}
                        {mode.conditions.length > 0 && <small>触发条件 {mode.conditions.length} 条</small>}
                        {[...mode.effects, ...mode.resource_rules, ...mode.state_transitions].map((effect, index) => <StructuredEffectSummary
                          key={`${slot.id}:mode:${modeId}:effect:${index}`}
                          effect={effect}
                          index={index}
                        />)}
                      </article>)}
                    </details>}
                  </article>;
                })}
              </div>}
              {pendingScope === "all" && <SkillNamingReviewList skills={SLOTS.map(({id, label}) => {
                const skill = pendingAiResult.kit.skills[id];
                return {label, name: skill && skill.status === "DEFINED" ? skill.name : null};
              })} />}
              {pendingSkillSlot && originalPendingSkill && proposedPendingSkill && !(compareOpen && pendingComparison) && <div className="combat-ai-scope-diff" aria-label={`${pendingSkillSlot.label}修改前后对比`}>
                <article><span>当前内容</span><h3>{originalPendingSkill.name || "待补全"}</h3><p>{originalPendingSkill.description || "当前没有技能描述。"}</p></article>
                <article><span>AI 新提案</span><h3>{proposedPendingSkill.name || "待补全"}</h3><p>{proposedPendingSkill.description || "提案没有提供技能描述。"}</p></article>
                <p>接受后只更新 {pendingSkillSlot.label}；其它技能和当前无关修改会保留。</p>
              </div>}
              {pendingScope !== "all" && !pendingSkillSlot && !(compareOpen && pendingComparison) && <div className="combat-ai-scope-diff" aria-label="设计范围修改前后对比">
                <article><span>当前内容</span><pre className="combat-json-readonly">{JSON.stringify(pendingAiBaseKit ? scopedKitValue(pendingAiBaseKit, pendingScope) : null, null, 2)}</pre></article>
                <article><span>AI 新提案</span><pre className="combat-json-readonly">{JSON.stringify(scopedKitValue(pendingAiResult.kit, pendingScope), null, 2)}</pre></article>
                <p>接受后只更新 {scopeLabel(pendingScope)}；其它设计内容保持不变。</p>
              </div>}
              {pendingScope === "all" && <details className="combat-proposal-details">
                <summary>查看完整结构化提案（含机制、成长、队伍循环和命座）</summary>
                <pre className="combat-proposal-json">{JSON.stringify(pendingAiResult.kit, null, 2)}</pre>
              </details>}
              </details>
              <div className="combat-proposal-actions">
                {pendingFullGenerationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
                  ? null
                  : <button className="button-primary" disabled={busy} onClick={() => void applyPendingAiResult()}>{pendingScope === "all" ? "接受并保存完整提案" : `接受并保存${scopeLabel(pendingScope)}`}</button>}
                <button className="button-secondary" disabled={busy} onClick={discardPendingAiResult}>{pendingFullGenerationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
                  ? lastV6Acceptance ? "收起候选（保留生成记录）" : "拒绝此方案（保留生成记录）"
                  : "丢弃提案"}</button>
                {busy && <small role="status">{pendingFullGenerationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT ? "当前编辑操作正在执行；生成候选仍保存在任务记录中。" : "当前操作正在执行；请等待保存或检查结束后再接受或丢弃提案。"}</small>}
                {!reviewingFullKit && <small>{pendingFullGenerationRun?.generation_contract === V6_UNIFIED_GENERATION_CONTRACT
                  ? "候选尚未进入作品；当前 Draft 仍可单独编辑和保存。"
                  : pendingScope === "all" ? "接受即覆盖并保存整个工作草稿，随后自动运行结构校验；不会写入正式世界观。" : "接受即替换并保存所选范围，随后自动运行结构校验；其他内容保持不变。"}</small>}
              </div>
            </section>}
            {kit && showLegacyKitViews && <div className="combat-legacy-panel" hidden={!legacyCombinedMode && !["skill_editor", "growth", "logic", "simulation", "evaluation"].includes(moduleRoute.view)}>
            {activePanel === "kit" && <KitPanel
              kit={kit}
              context={characterContext}
              updateKit={updateKit}
              baseline={baselineKit}
              onEditSkill={(slot) => {
                selectCombatSkill(slot);
                setActivePanel("skills");
                if (!legacyCombinedMode) navigateToModule("skill_editor", {skill: slot, focus: null});
              }}
              onAskAi={(slot) => {
                setActiveSkill(slot);
                setActivePanel("skills");
                if (!legacyCombinedMode) navigateToModule("generation", {skill: slot, focus: null});
                setAiMode("scoped");
                setAiScope(`skills.${slot}`);
                setNotice(`已选择 ${SLOTS.find((item) => item.id === slot)?.label ?? "技能"} 作为 AI 修改范围。其它技能不会被替换。`);
                window.requestAnimationFrame(() => document.getElementById("combat-ai-brief")?.focus({preventScroll: true}));
              }}
            />}
            {activePanel === "skills" && <SkillPanel kit={kit} activeSkill={activeSkill} setActiveSkill={selectCombatSkill} updateKit={updateKit} onEditorValidityChange={updateEditorValidity} />}
            {activePanel === "growth" && <GrowthPanel kit={kit} activeSkill={activeSkill} setActiveSkill={selectCombatSkill} updateKit={updateKit} onEditorValidityChange={updateEditorValidity} />}
            {activePanel === "logic" && <LogicPanel kit={kit} activeSkill={activeSkill} setActiveSkill={selectCombatSkill} updateKit={updateKit} onEditorValidityChange={updateEditorValidity} />}
            {activePanel === "simulation" && <SimulationPanel roster={roster} teamCharacterIds={teamCharacterIds} setTeamCharacterIds={setTeamCharacterIds} kit={kit} eventsJson={eventsJson} setEventsJson={setEventsJson} teamRulesJson={teamRulesJson} setTeamRulesJson={setTeamRulesJson} initialMeter={initialMeter} setInitialMeter={setInitialMeter} simulation={simulation} busy={busy} runSimulation={runSimulation} />}
            {activePanel === "evaluation" && <EvaluationPanel
              kit={kit}
              evaluation={evaluation}
              busy={busy}
              onEvaluate={() => void evaluate()}
              draft={draftRecord}
              hasUnsavedChanges={hasEdits || hasInvalidEditor}
              onPersistReview={() => void persistReview()}
              onSaveDraft={() => void saveDraft()}
              onOpenSimulation={() => navigateToModule("simulation")}
              onLocateFinding={locateEvaluationFinding}
              onPreview={() => void previewWriteback()}
              preview={writebackPreview}
              confirmed={writebackConfirmed}
              setConfirmed={setWritebackConfirmed}
              onWriteback={() => void confirmWriteback()}
            />}
            </div>}
          </>}
        </section>
      </div>
      {unsavedDialogOpen && <div className="combat-product-dialog-backdrop" data-testid="unsaved-work-dialog-backdrop">
        <section className="combat-product-dialog" role="dialog" aria-modal="true" aria-labelledby="combat-unsaved-dialog-title" data-testid="unsaved-work-dialog">
          <header><p className="section-label">离开当前内容</p><h2 id="combat-unsaved-dialog-title">有未保存的修改</h2></header>
          {proposalSaveBlocker
            ? <p role="alert">{proposalSaveBlocker}</p>
            : <p>{saveProposalAsNewOnLeave
              ? "当前没有可覆盖的草稿。另存会确认本次策划并创建新草稿，保留原稿。"
              : "保存会将编辑写入当前草稿。如有待审核的策划修改，保存也会确认该方案。"}放弃只丢弃本次尚未保存的编辑。</p>}
          {error && <p role="alert">{error}</p>}
          <div className="combat-product-dialog-actions">
            <button className="button-primary" type="button" disabled={unsavedDialogSaving || busy || Boolean(proposalSaveBlocker)} onClick={() => void saveUnsavedWorkAndContinue()}>
              {unsavedDialogSaving ? "正在保存…" : saveProposalAsNewOnLeave ? "另存为新草稿并继续" : "保存并继续"}
            </button>
            <button className="button-secondary" type="button" disabled={unsavedDialogSaving} onClick={discardUnsavedWorkAndContinue}>放弃修改并继续</button>
            <button className="button-secondary" type="button" disabled={unsavedDialogSaving} onClick={() => finishUnsavedDecision(false)}>取消</button>
          </div>
        </section>
      </div>}
      {deleteDraftTarget && <div className="combat-product-dialog-backdrop" data-testid="delete-draft-dialog-backdrop">
        <section className="combat-product-dialog" role="dialog" aria-modal="true" aria-labelledby="combat-delete-draft-title" data-testid="delete-draft-dialog">
          <header><p className="section-label">删除设计方案</p><h2 id="combat-delete-draft-title">删除“{deleteDraftTarget.displayName}”？</h2></header>
          <p>这份 Draft 会被删除；关联的历史生成 Run、Artifact、Canon 和其他 Draft 会保留。</p>
          <div className="combat-product-dialog-actions">
            <button className="button-danger" type="button" disabled={busy || generationActive} onClick={() => void confirmDeleteAuthoringDraft()}>
              {busy ? "正在删除…" : "删除这份草稿"}
            </button>
            <button className="button-secondary" type="button" disabled={busy} onClick={() => setDeleteDraftTarget(null)}>取消</button>
          </div>
        </section>
      </div>}
      {inspectorOpen && kit && <div className="combat-inspector-backdrop">
        <button className="combat-inspector-scrim" type="button" aria-label="关闭设计详情" onClick={() => setInspectorOpen(false)} />
        <aside className="combat-inspector-drawer" id="combat-design-inspector" aria-label="设计详情">
          <header><div><p className="section-label">辅助信息</p><h2>设计详情</h2></div><button className="button-secondary" type="button" onClick={() => setInspectorOpen(false)}>关闭</button></header>
          <section className="combat-inspector-section"><h3>当前角色</h3><strong>{kit.display_name}</strong><p>{identityDisplay("element", displayCombatIdentity.element)} · {identityDisplay("combat_profession", displayCombatIdentity.combat_profession)} · {identityDisplay("team_role", displayCombatIdentity.team_role)}</p>{draftIdentitySourceTag && <small>{draftIdentitySourceTag}</small>}<small>{kit.character_id}</small><small>{kit.source_world === "local_canon" ? `世界观版本 ${kit.source_fingerprint.slice(0, 12)}` : "本地新角色草稿"}</small></section>
          <section className="combat-inspector-section"><h3>草稿状态</h3><p>{draftRecord ? `修订 ${draftRecord.revision} · ${draftRecord.review_state === "VALIDATED" ? "待人工确认" : "待审核"}` : kit.source_world === "local_canon" ? "尚未保存设计草稿" : "本地角色草稿"}</p><p>{hasEdits ? "存在未保存修改" : draftRecord ? "当前修改已保存" : "尚未保存"}</p></section>
          <section className="combat-inspector-section"><h3>机制验证</h3><p>{kit.validation_metadata.mechanism_verification ? String(asRecord(kit.validation_metadata.mechanism_verification)?.status ?? "状态未知") : "未运行"}</p>{evaluation && <p>{evaluation.summary}</p>}</section>
          {draftRecord?.review?.findings && <section className="combat-inspector-section"><h3>设计评估</h3><p>{draftRecord.review.findings.length} 项发现</p><ul>{draftRecord.review.findings.slice(0, 8).map((finding, index) => <li key={`${String(finding.code ?? "finding")}:${index}`}>{String(finding.message ?? finding.code ?? "待查看")}</li>)}</ul></section>}
          <details className="combat-inspector-section"><summary>角色上下文与来源</summary><pre className="combat-json-readonly">{JSON.stringify(characterContext, null, 2)}</pre></details>
          {generationRun?.character_id === selectedCharacterId && <details className="combat-inspector-section"><summary>生成任务</summary><p>{generationStageLabel(generationRun.current_stage, generationRun.generation_contract)} · {generationRunStatusLabel(generationRun)}</p><p>{generationRun.provider} / {generationRun.model}</p></details>}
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
    </div>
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
        <label className="skill-field"><span>属性</span><select data-diagnostic-path="combat_identity.element" value={kit.combat_identity.element} onChange={(event) => updateKit((current) => ({...current, combat_identity: {...current.combat_identity, element: event.target.value}}))}>{Object.entries(COMBAT_IDENTITY_LABELS.element).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label className="skill-field"><span>六职业</span><select data-diagnostic-path="combat_identity.combat_profession" value={kit.combat_identity.combat_profession} onChange={(event) => updateKit((current) => ({...current, combat_identity: {...current.combat_identity, combat_profession: event.target.value}}))}>{Object.entries(COMBAT_IDENTITY_LABELS.combat_profession).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label className="skill-field"><span>队伍职责</span><input data-diagnostic-path="combat_identity.team_role" value={kit.combat_identity.team_role} onChange={(event) => updateKit((current) => ({...current, combat_identity: {...current.combat_identity, team_role: event.target.value}}))} placeholder="main_dps / sub_dps / support…" /></label>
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
          <label className="skill-field"><span>状态</span><select data-diagnostic-path={`skills.${activeSkill}.status`} value={skill.status} onChange={(event) => changeStatus(event.target.value)}><option value="DEFINED">已生成</option><option value="UNRESOLVED">待补全</option>{activeSkill === "r" && <option value="NO_SKILL">不配置技能</option>}</select></label>
          <label className="skill-field"><span>技能名称</span><input aria-label="技能名称" data-diagnostic-path={`skills.${activeSkill}.name`} value={skill.name ?? ""} disabled={skill.status !== "DEFINED"} onChange={(event) => mutateSkill("name", event.target.value || null)} /></label>
          <label className="skill-field"><span>输入类型</span><input data-diagnostic-path={`skills.${activeSkill}.input_type`} value={skill.input_type ?? ""} onChange={(event) => mutateSkill("input_type", event.target.value || null)} placeholder="tap / hold / support_switch" /></label>
          <label className="skill-field"><span>冷却时间（秒）</span><input data-diagnostic-path={`skills.${activeSkill}.cooldown_seconds`} type="number" min="0" step="0.1" value={skill.cooldown_seconds ?? ""} onChange={(event) => mutateSkill("cooldown_seconds", event.target.value === "" ? null : Number(event.target.value))} /></label>
          <label className="skill-field"><span>充能次数</span><input data-diagnostic-path={`skills.${activeSkill}.charges`} type="number" min="1" step="1" value={skill.charges ?? ""} onChange={(event) => mutateSkill("charges", event.target.value === "" ? null : Number(event.target.value))} /></label>
          <label className="skill-field"><span>基础等级</span><input data-diagnostic-path={`skills.${activeSkill}.base_level`} type="number" min="1" max="12" step="1" value={skill.base_level} onChange={(event) => mutateSkill("base_level", Number(event.target.value))} /></label>
        </div>
        <label className="skill-field combat-skill-description-field"><span>设计描述</span><textarea aria-label="技能描述" data-diagnostic-path={`skills.${activeSkill}.description`} rows={5} value={skill.description} onChange={(event) => mutateSkill("description", event.target.value)} /></label>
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
  return <section className="field-card full" data-editor-id={editorId} data-diagnostic-path={editorId}><p className="field-name">{title}</p><textarea className="combat-structured-editor" aria-label={title} value={text} onChange={(event) => commit(event.target.value)} rows={Math.min(12, Math.max(3, text.split("\n").length))} />{invalid && <small className="error-text">请输入合法的{object ? "JSON 对象" : "JSON 数组"}。</small>}</section>;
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
              <label>命座名称<input aria-label={`${id}名称`} data-diagnostic-path={`constellations.${id}.name`} value={name} onChange={(event) => updateKit((current) => ({...current, constellations: current.constellations.map((item, itemIndex) => itemIndex === index ? {...item, name: event.target.value} : item)}))} /></label>
              <label>设计效果<textarea aria-label={`${id}效果`} data-diagnostic-path={`constellations.${id}.effect`} rows={4} value={effect} onChange={(event) => updateKit((current) => ({...current, constellations: current.constellations.map((item, itemIndex) => itemIndex === index ? {...item, effect: event.target.value} : item)}))} /></label>
            </div>
          </details>;
        })}
    </section>
    <details className="combat-skill-advanced"><summary>成长曲线规则与来源</summary><RuleEditor key={editorKey(`skills.${activeSkill}.level_scaling`,kit.level_scaling)} editorId={`skills.${activeSkill}.level_scaling`} onValidityChange={onEditorValidityChange} title="成长规则与来源" value={kit.level_scaling} onChange={(value) => {if (isObject(value)) updateKit((current) => ({...current, level_scaling: value}));}} object /></details>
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
  const recastWindow = props.kit.mechanic_program?.recast_window_ms;
  const programRules = props.kit.mechanic_program?.rules;
  const hasEntry = Array.isArray(programRules) && programRules.some(rule => isObject(rule) && rule.event_type === "combat_start");
  const simulationEvents = props.simulation?.events;
  const payoffEvents = Array.isArray(simulationEvents)
    ? simulationEvents.filter(isObject).filter(event => event.settlement_status === "NOT_QUALIFIED" || event.settlement_status === "APPLIED")
    : [];
  const traceStatus = typeof genericTrace?.status === "string" ? genericTrace.status : null;
  const traceStatusLabel = traceStatus === "EXECUTABLE_WITH_GAPS"
    ? "部分机制超出当前推演能力"
    : traceStatus === "EXECUTED" || traceStatus === "COMPLETED"
      ? "已按本次事件输入完成推演"
      : traceStatus === "REJECTED"
        ? "部分事件未满足推演条件"
        : traceStatus ? "已生成推演结果" : "未运行";

  return <div className="combat-panel-grid"><section className="field-card full"><p className="section-label">队伍角色</p><div className="tag-row">{props.roster?.characters.map((item) => <label className="combat-team-check" key={item.character_id}><input type="checkbox" checked={props.teamCharacterIds.includes(item.character_id)} onChange={() => toggleTeam(item.character_id)} />{item.display_name}</label>)}</div><label className="skill-field"><span className="section-label">初始支援条</span><input type="number" min="0" value={props.initialMeter} onChange={(event) => props.setInitialMeter(event.target.value)} /></label></section>
    {(hasEntry || typeof recastWindow === "number") && <section className="field-card full" aria-label="技能触发说明">
      {hasEntry && <p>被动会在推演开始时自动触发一次，无需手动释放。</p>}
      {typeof recastWindow === "number" && <p>首次释放 E 后 {recastWindow / 1000} 秒内，再次使用 E 并将 <code>recast_of</code> 设为首段的 <code>source_action_id</code>。二段要使用新的动作 ID。只有引用二段 ID 的合法命中才会触发二段效果。</p>}
    </section>}
    <RuleEditor key={editorKey("simulation.events",parseJson(props.eventsJson, []))} title="离散事件序列（at_ms 单调；命中必须引用真实 use_skill。可用 mechanic_event_type 输入 resource_changed、state_changed、object_invalidated 情景事件；它们不构成正式战斗事实）" value={parseJson(props.eventsJson, [])} onChange={(value) => props.setEventsJson(JSON.stringify(value, null, 2))} />
    <section className="field-card full"><p className="field-name">实验规则（可选）</p><p>Support 消耗和反应规则没有正式契约时保持 null。实验反应需要版本号、白名单规则 ID、真实前置动作和 cause_damage_id。</p><textarea className="combat-structured-editor" aria-label="实验推演规则" value={props.teamRulesJson} onChange={(event) => props.setTeamRulesJson(event.target.value)} rows={7} /></section>
    <RuleEditor title="预期行为（feature_id、kind、reference_id、expected_value；负控使用 forbidden_effect）" value={isObject(parseJson(props.teamRulesJson, {})) ? (parseJson(props.teamRulesJson, {}) as Record<string, unknown>).expected_behaviors ?? [] : []} onChange={(value) => props.setTeamRulesJson(JSON.stringify({...parseJson(props.teamRulesJson, {}) as Record<string, unknown>, expected_behaviors: value}, null, 2))} />
    <div className="field-card full">
      <button className="button-primary" disabled={props.busy} onClick={() => void props.runSimulation()}>{props.busy ? "正在推演…" : "运行确定性推演"}</button>
      {props.busy && <p role="status">推演正在执行；完成前请勿重复提交。</p>}
      {genericTrace && <section data-testid="generic-mechanic-trace">
        <h3>机制推演：{traceStatusLabel}</h3>
        {payoffEvents.length > 0 && <ul aria-label="R 释放与结算">
          {payoffEvents.map(event => <li key={String(event.index)}>{Number(event.at_ms) / 1000} 秒 · {String(event.reason)}</li>)}
        </ul>}
        <p>结果只适用于你提供的离散事件序列。运行推演不会写入已保存草稿或 Canon，也不等于正式 Runtime 验证。</p>
        <details><summary>技术详情 · 完整机制轨迹</summary><pre className="combat-json-readonly">{JSON.stringify(genericTrace, null, 2)}</pre></details>
      </section>}
      {props.simulation && <section aria-label="推演结果摘要">
        <h3>离散事件推演已完成</h3>
        <p>推演范围：当前事件脚本、所选角色和实验规则。结果不代表正式 Runtime 已验证，也不会单独改变草稿或 Canon。</p>
        <details><summary>技术详情 · 完整推演结果</summary><pre className="combat-json-readonly">{JSON.stringify(props.simulation, null, 2)}</pre></details>
      </section>}
    </div>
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
  onSaveDraft: () => void;
  onOpenSimulation: () => void;
  onLocateFinding: (finding: EvaluationFinding) => void;
  onPreview: () => void;
  preview: Record<string, unknown> | null;
  confirmed: boolean;
  setConfirmed: (value: boolean) => void;
  onWriteback: () => void;
}) {
  const evaluation = props.evaluation;
  const verification = evaluation?.mechanism_verification;
  const coverage = verification?.feature_coverage ?? [];
  const verifiedCount = coverage.filter((item) => item.status === "VERIFIED").length;
  const reviewAlreadySaved = Boolean(props.draft?.review);
  const canPersistReview = Boolean(props.draft && evaluation && !props.hasUnsavedChanges && !props.busy && !reviewAlreadySaved);

  let reviewGateReason: string | null = null;
  if (reviewAlreadySaved) reviewGateReason = `当前修订 ${props.draft?.revision} 已有审核记录；修改并保存草稿后可重新生成记录。`;
  else if (!props.draft) reviewGateReason = "先保存技能草稿，才能把检查结果保存为审核记录。";
  else if (props.hasUnsavedChanges) reviewGateReason = "当前有未保存修改；先保存草稿，再为已保存修订保存审核记录。";
  else if (!evaluation) reviewGateReason = "先运行设计检查，确认当前版本的检查结果。";
  else if (props.busy) reviewGateReason = "当前操作正在执行；完成后再保存审核记录。";

  let writebackGateReason: string | null = null;
  if (props.busy) writebackGateReason = "当前操作正在执行；完成后再继续。";
  else if (props.hasUnsavedChanges) writebackGateReason = "草稿存在未保存修改。先保存草稿并重新运行设计检查。";
  else if (!props.draft) writebackGateReason = "当前没有已保存的技能草稿。先保存草稿并保存审核记录。";
  else if (props.draft.review_state !== "VALIDATED") writebackGateReason = "当前修订还没有通过并保存正式审核记录。完成检查后，点击“保存本次审核记录”。";
  else if (verification?.verified !== true) writebackGateReason = "还缺少与当前草稿匹配的机制推演证据。前往“配队推演”录入预期行为并运行推演。";
  else if (props.kit.source_world !== "local_canon") writebackGateReason = "当前是本地草稿或测试角色，没有可写入的正式 Canon 角色记录。";

  return <div className="combat-panel-grid">
    <div className="field-card full">
      <p className="section-label">设计检查预览</p>
      <p>检查必备技能、资源数值、状态生命周期、事件来源、动作去重、命座、职业职责和等级成长。</p>
      <p role="note">运行检查只读取当前页面内容，不保存技能、命座或数值，不改变草稿修订，也不写入 Canon。</p>
      <button className="button-primary" disabled={props.busy} onClick={props.onEvaluate}>
        {props.busy ? "正在检查…" : "运行设计检查"}
      </button>
      {props.busy && <p role="status">正在处理当前操作，请等待完成后再继续。</p>}

      {evaluation && <>
        <h3 data-testid="design-check-summary">{evaluation.findings.length > 0
          ? `设计检查：发现 ${evaluation.findings.length} 项待处理问题`
          : "设计检查：没有待处理问题"}</h3>
        <p>结构检查：{evaluation.structure_status === "STRUCTURE_VALID" ? "通过" : "需要处理"} · 机制推演：{mechanismStatusLabel(verification?.status)} · 人工审核：{evaluation.review_state === "VALIDATED" ? "待定稿确认" : "仍需处理或人工确认"}</p>
        {props.draft && <p>本次预览不会改变已保存草稿修订 {props.draft.revision}。</p>}
        <section data-testid="mechanism-verification">
          <h4>机制推演结果</h4>
          <p>{mechanismStatusLabel(verification?.status)}</p>
          <p>已观察到 {verifiedCount} / {coverage.length} 项预期行为。</p>
          {verification?.capability_gaps.length ? <div className="combat-finding warning">
            <strong>当前推演能力限制</strong>
            <p>这表示工作台暂时无法验证部分机制，不一定是设计错误。</p>
            <RuntimeGapList gaps={verification.capability_gaps} />
          </div> : null}
          {coverage.length > 0 && <ul aria-label="机制验证覆盖">
            {coverage.map((item, index) => <li key={`${String(item.feature_id ?? "feature")}:${index}`}>
              {String(item.label ?? item.description ?? item.feature_id ?? "预期行为")}：{item.status === "VERIFIED" ? "已观察到" : item.status === "GAP" ? "当前能力无法覆盖" : "尚未验证"}
            </li>)}
          </ul>}
          <details>
            <summary>技术详情 · 机制验证原始证据</summary>
            <pre className="combat-json-readonly">{JSON.stringify(verification ?? {status: "NOT_RUN"}, null, 2)}</pre>
          </details>
        </section>

        {evaluation.findings.length > 0 ? <section aria-label="待处理问题">
          {evaluation.findings.map((finding, index) => {
            const presented = presentEvaluationFinding(finding);
            const target = evaluationEditTarget(finding.field_path);
            return <article className={`combat-finding ${finding.blocking ? "blocking" : "warning"}`} key={`${finding.code}-${index}`}>
              <strong>{presented.category} · {presented.title}</strong>
              <p>{presented.explanation}</p>
              <p><b>对后续操作的影响：</b>{presented.impact}</p>
              <p><b>建议：</b>{presented.action}</p>
              {target
                ? <button className="button-secondary" type="button" disabled={props.busy} onClick={() => props.onLocateFinding(finding)}>前往{target.label}</button>
                : <p role="note">当前没有安全的字段级跳转入口；不会跳转到无关编辑框。</p>}
              <details>
                <summary>技术详情</summary>
                <dl>
                  <dt>错误代码</dt><dd>{finding.code}</dd>
                  <dt>字段位置</dt><dd>{finding.field_path}</dd>
                  <dt>原始说明</dt><dd>{finding.message}</dd>
                  <dt>原始建议</dt><dd>{finding.suggestion}</dd>
                  <dt>是否阻断当前 SkillKit 审核</dt><dd>{finding.blocking ? "是" : "否"}</dd>
                  <dt>是否仅需人工确认</dt><dd>{"approval_only" in finding && finding.approval_only === true ? "是" : "否"}</dd>
                  <pre className="combat-json-readonly">{JSON.stringify(finding, null, 2)}</pre>
                </dl>
              </details>
            </article>;
          })}
        </section> : <p role="status">确定性结构检查通过。该结果不等于 Runtime 已验证，也不代替人工创作定稿。</p>}

        <section className="field-card" aria-label="保存审核记录">
          <h4>正式审核记录</h4>
          <p>普通检查只预览结果。此操作会把对已保存修订的审核证据写入工作台，并将修订号增加一次；它不会修改设计内容或写入 Canon。</p>
          <button className="button-secondary" type="button" disabled={!canPersistReview} onClick={props.onPersistReview}>
            {props.busy ? "正在保存审核记录…" : "保存本次审核记录"}
          </button>
          {reviewGateReason && <p role="status">{reviewGateReason}</p>}
          {!props.draft && <button className="button-secondary" type="button" disabled={props.busy} onClick={props.onSaveDraft}>保存当前草稿</button>}
          {props.hasUnsavedChanges && <button className="button-secondary" type="button" disabled={props.busy} onClick={props.onSaveDraft}>保存未保存修改</button>}
        </section>
      </>}
    </div>

    <div className="field-card full">
      <p className="section-label">正式世界观写回</p>
      <p>写回是独立且明确的操作，仅适用于已有本地 Canon 角色。Studio 创作定稿、Runtime 编译与 Runtime 验证状态分别展示。</p>
      <button className="button-secondary" disabled={Boolean(writebackGateReason)} onClick={props.onPreview}>预览正式写回差异</button>
      {writebackGateReason && <div role="status">
        <p>{writebackGateReason}</p>
        {writebackGateReason.includes("配队推演") && <button className="button-secondary" type="button" onClick={props.onOpenSimulation}>前往配队推演</button>}
      </div>}
      {props.preview && <>
        <p role="status">写回差异已生成；尚未修改正式 Canon。</p>
        <details><summary>查看完整写回数据</summary><pre className="combat-json-readonly">{JSON.stringify({target_section: props.preview.target_section, source_fingerprint: props.preview.source_fingerprint, previous_v2_kit: props.preview.previous_v2_kit, proposed_v2_kit: props.preview.proposed_v2_kit}, null, 2)}</pre></details>
        <label className="combat-confirm-writeback"><input type="checkbox" checked={props.confirmed} onChange={(event) => props.setConfirmed(event.target.checked)} />我已检查差异，确认写入正式角色战斗资料</label>
        <button className="button-primary" disabled={!props.confirmed || props.busy} onClick={props.onWriteback}>{props.busy ? "正在写入…" : "确认写入世界观"}</button>
        {!props.confirmed && <p role="status">请先勾选上方确认框，再执行正式写回。</p>}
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
