import {useRef, useState} from "react";
import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CombatAuthoringDraftRecord, CombatAuthoringDraftValidation, CombatAuthoringDraftValue, CombatAuthoringNumericTarget, CombatSkillKitGenerationRunV2, CombatSkillSlotV2, CombatV6CandidateImpact, CombatV6CandidateSelection} from "../../lib/api/types";
import {skillLabel} from "./diagnostics";
import {numericGroupId, presentAuthoringAction} from "./presentation";
import {COMBAT_SKILL_SLOTS as SLOTS, STRUCTURED_EVENT_LABELS, STRUCTURED_TARGET_OPTIONS} from "./combat-labels";
import {numericProposalLabel, numericTargetReadableLabel, numericUnitLabel, readableCandidateSlotText} from "./draft-presentation";
import {summarizeV6CandidateAcceptance} from "./v6-candidate-ui-state";
import {v6ConstellationRelation, v6NumericPresentation} from "./v6-review-presentation";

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

function safeMessage(error: unknown, fallback: string): string {
  return error instanceof ApiClientError ? error.message : fallback;
}

// Parent Run activation can change its write-disabled state, so form controls must finish their own event first.
function isInteractiveTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.closest("button, input, select, textarea, summary, a, [role=button], [role=radio], [role=checkbox]")) {
    return true;
  }
  const label = target.closest("label");
  return Boolean(label?.querySelector("input, select, textarea"));
}

function skillSlotFromFieldPath(fieldPath: string): CombatSkillSlotV2 | null {
  const slotId = /^skills\.([a-z_]+)(?:\.|$)/.exec(fieldPath)?.[1];
  return SLOTS.find((slot) => slot.id === slotId)?.id ?? null;
}

function namedReferenceMap(values: unknown, idFields: string[]): Record<string, string> {
  if (!Array.isArray(values)) return {};
  return Object.fromEntries(values.flatMap((value) => {
    const item = asRecord(value);
    const id = idFields.map((field) => asSafeText(item?.[field])).find(Boolean);
    const name = asSafeText(item?.name) ?? asSafeText(item?.label);
    return id && name ? [[id, name]] : [];
  }));
}

function sameStringList(left: string[], right: string[]): boolean {
  return [...left].sort().join("\\u0000") === [...right].sort().join("\\u0000");
}

function sameStringRecord(left: Record<string, string>, right: Record<string, string>): boolean {
  const leftEntries = Object.entries(left).sort(([a], [b]) => a.localeCompare(b));
  const rightEntries = Object.entries(right).sort(([a], [b]) => a.localeCompare(b));
  return leftEntries.length === rightEntries.length
    && leftEntries.every(([key, value], index) => key === rightEntries[index][0] && value === rightEntries[index][1]);
}

function sameCandidateSelection(left: CombatV6CandidateSelection, right: CombatV6CandidateSelection): boolean {
  if (left.mode !== right.mode
    || left.numeric_source_default !== right.numeric_source_default
    || !sameStringRecord(left.numeric_source_overrides, right.numeric_source_overrides)
    || !sameStringRecord(left.numeric_value_overrides, right.numeric_value_overrides)) {
    return false;
  }

  // FULL is normalized by the server to every candidate slot/target. Its
  // expanded scope differs from the empty local selector arrays by design.
  if (left.mode === "FULL") return true;

  return sameStringList(left.skill_slots, right.skill_slots)
    && sameStringList(left.constellation_ids, right.constellation_ids)
    && sameStringList(left.numeric_target_ids, right.numeric_target_ids)
    && left.include_core_concept === right.include_core_concept
    && left.include_states === right.include_states;
}

function candidateImpactMatchesDraft(
  impact: CombatV6CandidateImpact,
  draftId: string | null,
  revision: number | null,
): boolean {
  if (draftId) {
    return impact.draft_state === "CURRENT"
      && impact.target_draft.draft_id === draftId
      && impact.target_draft.revision === revision;
  }
  return impact.draft_state === "NEW"
    && impact.target_draft.draft_id === null
    && impact.target_draft.will_create;
}

function candidateReferenceNames(run: CombatSkillKitGenerationRunV2): {
  resources: Record<string, string>;
  states: Record<string, string>;
} {
  const core = asRecord(run.core_proposal);
  const concept = asRecord(core?.core_concept) ?? core;
  const resourceValues = concept?.resources;
  const skillProposal = asRecord(run.skill_proposal);
  const stateValues = skillProposal?.typed_states ?? skillProposal?.states;
  return {
    resources: namedReferenceMap(resourceValues, ["resource_id", "id"]),
    states: namedReferenceMap(stateValues, ["state_id", "id"]),
  };
}
export type V6CandidateAcceptancePanelProps = {
  run: CombatSkillKitGenerationRunV2;
  expectedDraftId: string | null;
  expectedDraftRevision: number | null;
  hasUnboundAuthoringDrafts: boolean;
  numericTargets?: CombatAuthoringNumericTarget[];
  currentDraft?: CombatAuthoringDraftValue | null;
  currentDraftIssues?: CombatAuthoringDraftValidation["issues"];
  disabled?: boolean;
  onBusyChange?: (busy: boolean) => void;
  onLocateNumericTarget: (location: {targetId?: string | null; authoringId?: string | null; fieldPath?: string | null}) => void;
  onApplied: (draft: Pick<CombatAuthoringDraftRecord, "draft_id" | "revision" | "character_id">, run: CombatSkillKitGenerationRunV2) => void;
  onActivateRun?: (runId: string) => void;
};

/**
 * Keep candidate selection local to one Run and Draft revision. A scope change
 * remounts the editor so stale unsaved selections cannot cross into new inputs.
 */
export function V6CandidateAcceptancePanel(props: V6CandidateAcceptancePanelProps) {
  return <V6CandidateAcceptancePanelState key={[props.run.run_id, props.expectedDraftId ?? "unbound", String(props.expectedDraftRevision ?? "unbound")].join(":")}
    {...props}
  />;
}

function V6CandidateAcceptancePanelState({
  run,
  expectedDraftId,
  expectedDraftRevision,
  hasUnboundAuthoringDrafts,
  numericTargets = [],
  currentDraft = null,
  currentDraftIssues = [],
  disabled = false,
  onBusyChange,
  onLocateNumericTarget,
  onApplied,
  onActivateRun,
}: V6CandidateAcceptancePanelProps) {
  const bridge = run.authoring_bridge ?? null;
  const stageBOnly = run.stop_after_stage === "skill_mechanics";
  const acceptanceCoverage = summarizeV6CandidateAcceptance(run);
  const acceptedSkillSlots = new Set(acceptanceCoverage.skillSlots);
  const acceptedConstellationIds = new Set(acceptanceCoverage.constellationIds);
  const acceptedNumericTargetIds = new Set(acceptanceCoverage.numericTargetIds);
  const readOnly = acceptanceCoverage.status === "FULL";
  const acceptedScopeUnknown = acceptanceCoverage.status === "UNKNOWN";
  const [mode, setMode] = useState<"FULL" | "PARTIAL">(
    bridge || acceptanceCoverage.status === "PARTIAL" || acceptedScopeUnknown ? "PARTIAL" : "FULL",
  );
  const [skillSlots, setSkillSlots] = useState<CombatSkillSlotV2[]>([]);
  const [constellationIds, setConstellationIds] = useState<string[]>([]);
  const [numericTargetIds, setNumericTargetIds] = useState<string[]>([]);
  const [numericSourceDefault, setNumericSourceDefault] = useState<"INITIAL" | "CALIBRATED">("INITIAL");
  const [numericSourceOverrides, setNumericSourceOverrides] = useState<Record<string, "INITIAL" | "CALIBRATED">>({});
  const [numericValueOverrides, setNumericValueOverrides] = useState<Record<string, string>>({});
  const [includeCoreConcept, setIncludeCoreConcept] = useState(false);
  const [includeStates, setIncludeStates] = useState(false);
  const [impact, setImpact] = useState<CombatV6CandidateImpact | null>(null);
  const [busy, setBusy] = useState(false);
  const requestInFlight = useRef(false);
  const startRequest = () => {
    if (disabled || requestInFlight.current) return false;
    requestInFlight.current = true;
    setBusy(true);
    onBusyChange?.(true);
    return true;
  };
  const finishRequest = () => {
    requestInFlight.current = false;
    setBusy(false);
    onBusyChange?.(false);
  };
  const [message, setMessage] = useState<string | null>(null);
  const [saved, setSaved] = useState<{draftId: string; revision: number} | null>(null);
  const design = run.integrated_numeric_design;
  const candidateRejected = run.audits.some((audit) => audit.stage === "v6_candidate_review" && audit.outcome === "REJECTED");
  const initialValues = design?.initial.proposal.values ?? [];
  const calibratedValues = design?.calibrated?.proposal.values ?? [];
  const calibratedByTarget = new Map(calibratedValues.flatMap((item) => {
    const targetId = item.target_id ?? item.authoring_id;
    return targetId ? [[targetId, item] as const] : [];
  }));
  const bridgeAllowedSkills = new Set(bridge?.allowed_skill_slots ?? []);
  const bridgeNumericTargets = new Set(bridge?.allowed_numeric_target_ids ?? []);
  const bridgePreservedTargets = new Set(bridge?.preserved_numeric_target_ids ?? []);
  const bridgeReviewOnlyTargets = new Map(
    (bridge?.out_of_scope_numeric_targets ?? []).map((item) => [item.target_id, item]),
  );
  const savedNumericByTarget = new Map((run.input_authoring_draft?.numeric_values ?? []).flatMap((item) => {
    const identifiers = [item.target_id, item.authoring_id]
      .filter((value): value is string => typeof value === "string");
    return [...new Set(identifiers)].map((targetId) => [targetId, item] as const);
  }));
  const currentDraftNumericByTarget = new Map((Array.isArray(asRecord(currentDraft?.numeric)?.values)
    ? asRecord(currentDraft?.numeric)?.values as unknown[]
    : []).flatMap((value) => {
    const row = asRecord(value);
    const identifiers = [row?.target_id, row?.authoring_id]
      .filter((item): item is string => typeof item === "string");
    return identifiers.map((targetId) => [targetId, row?.value] as const);
  }));
  const targetMetadataById = new Map(numericTargets.flatMap((item) => [
    [item.key, item] as const,
    ...(item.saved_authoring_id ? [[item.saved_authoring_id, item] as const] : []),
  ]));
  const draftNumericCoverage = design?.draft_target_coverage ?? bridge?.numeric_coverage ?? null;
  const draftNumericCoverageById = new Map(
    (draftNumericCoverage?.targets ?? []).map((item) => [item.target_id, item]),
  );
  const candidateSkills = asRecord(run.skill_proposal)?.skills;
  const capabilityGaps = asRecord(asRecord(run.skill_proposal)?.mechanic_program)?.capability_gaps;
  const originalSkills = run.input_authoring_draft?.skills ?? {};
  const sourceChoices = (targetId: string) => numericSourceOverrides[targetId] ?? numericSourceDefault;
  const numericRows = initialValues.flatMap((entry, entryIndex) => {
    const targetId = entry.target_id ?? entry.authoring_id;
    const inBridgeScope = !bridge || bridgeNumericTargets.has(targetId) || bridgePreservedTargets.has(targetId);
    const reviewOnlyTarget = bridgeReviewOnlyTargets.get(targetId);
    if (!inBridgeScope && !reviewOnlyTarget) return [];
    const targetMetadata = targetMetadataById.get(targetId)
      ?? targetMetadataById.get(entry.authoring_id);
    const coverageTarget = draftNumericCoverageById.get(targetId);
    const coverageOwners = coverageTarget?.owner_skill_slots ?? [];
    const rowSkillSlot = targetMetadata?.skill_slot
      ?? (coverageOwners.length === 1 ? coverageOwners[0] : v6NumericPresentation(run, entry, entryIndex).slot);
    return [{
      entry,
      targetId,
      skillSlot: rowSkillSlot,
      constellationId: targetMetadata?.constellation_id ?? coverageTarget?.constellation_id ?? null,
      displayLabel: targetMetadata && currentDraft
        ? numericTargetReadableLabel(targetMetadata, currentDraft)
        : currentDraft
          ? numericProposalLabel({
            authoring_id: entry.authoring_id,
            label: entry.label,
            value: String(entry.value),
            unit: entry.unit,
            level_12: null,
            level_15: null,
            level_values: [],
          }, currentDraft)
          : v6NumericPresentation(run, entry, entryIndex).label,
      calibrated: calibratedByTarget.get(targetId),
      original: savedNumericByTarget.get(targetId),
      preserved: Boolean(bridge && bridgePreservedTargets.has(targetId)),
      reviewOnly: !inBridgeScope,
      reviewOnlyTarget,
    }];
  });
  const numericRationales = asRecord(asRecord(design?.initial.proposal)?.design_basis)?.parameter_rationales;
  const rationaleByTarget = new Map((Array.isArray(numericRationales) ? numericRationales : []).flatMap((item) => {
    const row = asRecord(item);
    return typeof row?.authoring_id === "string" ? [[row.authoring_id, row] as const] : [];
  }));
  const acceptedNumericValues = new Map<string, string>();
  const acceptedNumericSources = new Map<string, string>();
  for (const audit of run.audits) {
    if (audit.stage !== "v6_candidate_acceptance" || audit.outcome !== "SUCCEEDED") continue;
    const selection = asRecord(audit.selection);
    const overrides = asRecord(selection?.numeric_value_overrides);
    for (const [targetId, value] of Object.entries(overrides ?? {})) {
      if (typeof value === "string") acceptedNumericValues.set(targetId, value);
    }
    const sourceOverrides = asRecord(selection?.numeric_source_overrides);
    const defaultSource = typeof selection?.numeric_source_default === "string" ? selection.numeric_source_default : null;
    for (const targetId of recordStringSet(selection?.numeric_target_ids)) {
      const source = sourceOverrides?.[targetId] ?? defaultSource;
      if (typeof source === "string") acceptedNumericSources.set(targetId, source);
    }
  }
  const reviewSlots = bridge
    ? SLOTS.filter((slot) => bridgeAllowedSkills.has(slot.id))
    : SLOTS;
  const candidateReferences = candidateReferenceNames(run);
  const reviewSkillValues = reviewSlots.map((slot) => {
    const candidateSkill = asRecord(asRecord(candidateSkills)?.[slot.id]);
    const originalSkill = asRecord(originalSkills[slot.id]);
    const typedMechanic = asRecord(candidateSkill?.typed_mechanic) ?? candidateSkill;
    const actionGroups = [
      {
        name: "技能动作",
        actions: Array.isArray(typedMechanic?.actions) ? typedMechanic.actions : [],
      },
      ...(Array.isArray(typedMechanic?.modes)
        ? typedMechanic.modes.flatMap((modeValue) => {
          const mode = asRecord(modeValue);
          const actions = Array.isArray(mode?.actions) ? mode.actions : [];
          return actions.length > 0 ? [{name: asSafeText(mode?.name) ?? "技能模式", actions}] : [];
        })
        : []),
    ];
    const actionLabels: Record<string, string> = {
      damage: "造成伤害",
      heal: "治疗",
      shield: "提供护盾",
      resource_gain: "获得资源",
      resource_spend: "消耗资源",
      state_apply: "施加状态",
      state_consume: "消耗状态",
      state_clear: "移除状态",
      team_followup: "协同攻击",
      interrupt: "打断意图",
      trigger: "触发效果",
    };
    const targetLabels = Object.fromEntries(STRUCTURED_TARGET_OPTIONS);
    const actionSummaries = actionGroups.flatMap((group) => group.actions.flatMap((actionValue, index) => {
      const action = asRecord(actionValue);
      if (!action) return [];
      const kind = typeof action.kind === "string" ? action.kind : "";
      const event = typeof action.machine_event === "string" ? action.machine_event : null;
      const referenceId = typeof action.reference_id === "string" ? action.reference_id : null;
      const referenceLabel = referenceId
        ? kind.startsWith("resource_")
          ? candidateReferences.resources[referenceId] ?? "资源名称待确认"
          : kind.startsWith("state_")
            ? candidateReferences.states[referenceId] ?? "状态名称待确认"
            : "机制关联待确认"
        : null;
      return [{
        id: `${slot.id}:${kind}:${index}`,
        groupName: group.name,
        title: actionLabels[kind] ?? "机制效果待确认",
        event: event ? STRUCTURED_EVENT_LABELS[event] ?? "机器事件待确认" : null,
        triggerText: asSafeText(action.trigger_text),
        condition: asSafeText(action.condition),
        target: typeof action.target === "string" ? targetLabels[action.target] ?? "作用目标待确认" : null,
        referenceLabel,
        runtimeUnmapped: !event,
        technicalValue: actionValue,
      }];
    }));
    const originalActions = Array.isArray(originalSkill?.actions)
      ? originalSkill.actions.filter((item): item is string => typeof item === "string")
      : [];
    const originalActionPresentations = originalActions.map((action) => presentAuthoringAction(
      action,
      candidateReferences.resources,
      candidateReferences.states,
    ));
    const originalActionSummaries = originalActionPresentations.map((action) =>
      action.facts.length > 0 ? `${action.title}：${action.facts.join("；")}` : action.title,
    );
    const skillNumericRows = numericRows.filter((row) =>
      row.skillSlot === slot.id || numericGroupId(row.entry.authoring_id) === slot.id,
    );
    const linkedTargetIds = new Set(skillNumericRows.map((row) => row.targetId));
    const relatedConstellations = design?.initial.proposal.constellations.filter((item) =>
      v6ConstellationRelation(run, item).links.some((link) =>
        link.kind === "skill" && link.id === slot.id || link.kind === "numeric" && linkedTargetIds.has(link.id)),
    ) ?? [];
    return {
      slot,
      candidateSkill,
      originalSkill,
      actionSummaries,
      originalActions,
      originalActionSummaries,
      hasUntranslatedOriginalActions: originalActionPresentations.some((action) => action.hasUntranslatedMechanics),
      typedMechanic,
      skillNumericRows,
      relatedConstellations,
    };
  });
  const targetLabelFor = (targetId?: string | null, authoringId?: string | null, fieldPath?: string | null): string => {
    const saved = targetId ? savedNumericByTarget.get(targetId) : null;
    if (typeof saved?.label === "string") return saved.label;
    const row = [...numericRows].find(({entry, targetId: rowTargetId}) =>
      rowTargetId === targetId || entry.authoring_id === authoringId || rowTargetId === authoringId,
    );
    if (row) return row.displayLabel;
    const metadata = (targetId ? targetMetadataById.get(targetId) : null)
      ?? (authoringId ? targetMetadataById.get(authoringId) : null);
    if (metadata) return currentDraft ? numericTargetReadableLabel(metadata, currentDraft) : metadata.purpose;
    const slot = fieldPath ? skillSlotFromFieldPath(fieldPath) : null;
    if (slot) return `${skillLabel(slot)}的关联数值`;
    const constellation = /^numeric\.constellations\.(C[1-6])(?:\.|$)/.exec(fieldPath ?? "")?.[1];
    if (constellation) return `${constellation} 命座关联数值`;
    return "关联机制数值";
  };
  const readableImpactItem = (value: string): string => {
    const skillReference = /^(?:未选技能|技能)\s+([a-z_]+)$/i.exec(value);
    if (skillReference) {
      const slot = SLOTS.find((item) => item.id === skillReference[1]);
      if (slot) return `${value.startsWith("未选") ? "未选的" : ""}${slot.label}技能`;
    }
    const constellationReference = /^(?:未选命座|命座)\s+(C[1-6])$/i.exec(value);
    if (constellationReference) {
      return `${value.startsWith("未选") ? "未选的" : ""}${constellationReference[1].toUpperCase()} 命座`;
    }
    const numericReference = /^未选数值目标\s+(.+)$/.exec(value);
    if (numericReference) {
      const row = numericRows.find((item) => item.targetId === numericReference[1]);
      if (row) return `未选的数值：${row.displayLabel}`;
      const metadata = targetMetadataById.get(numericReference[1]);
      if (metadata && currentDraft) return `未选的数值：${numericTargetReadableLabel(metadata, currentDraft)}`;
      return "未选的其他数值目标";
    }
    if (value.includes("核心构思")) return "未选的核心构思";
    if (value.includes("状态")) return "未选的状态定义";
    if (value.includes("成长")) return "未选的成长设置";
    const direct = targetLabelFor(value, value, null);
    if (direct !== "关联机制数值") return direct;
    const slot = SLOTS.find((item) => value === item.id || value === `skills.${item.id}`);
    if (slot) return `${slot.label}技能`;
    const constellation = /^C[1-6]$/i.exec(value)?.[0];
    if (constellation) return `${constellation.toUpperCase()} 命座`;
    return "其他已有关联内容";
  };
  const dependencyLabel = (kind: string, referenceId: string): string => {
    const lowerKind = kind.toLowerCase();
    const typeLabel = lowerKind.includes("resource") ? "共享资源"
      : lowerKind.includes("state") ? "共享状态"
        : lowerKind.includes("decision") || lowerKind.includes("mechanic") ? "机制决定"
          : "技能依赖";
    const resourceName = candidateReferences.resources[referenceId];
    const stateName = candidateReferences.states[referenceId];
    const valueName = resourceName ?? stateName ?? targetLabelFor(referenceId, referenceId, null);
    return valueName === "关联机制数值" ? typeLabel : `${typeLabel}「${valueName}」`;
  };
  const currentIssueFor = (targetId?: string | null, authoringId?: string | null, fieldPath?: string | null) =>
    currentDraftIssues.find((issue) =>
      (targetId && issue.target_id === targetId)
      || (authoringId && issue.authoring_id === authoringId)
      || (fieldPath && (issue.field_path === fieldPath || issue.source_path === fieldPath)),
    ) ?? null;
  const remainingSkillSlots: CombatSkillSlotV2[] = SLOTS
    .map((slot) => slot.id)
    .filter((slot) => skillSlots.includes(slot) && !acceptedSkillSlots.has(slot));
  const remainingConstellationIds = constellationIds.filter((id) => !acceptedConstellationIds.has(id));
  const remainingNumericTargetIds = numericTargetIds.filter((id) => !acceptedNumericTargetIds.has(id));
  const includeNewCoreConcept = includeCoreConcept && !acceptanceCoverage.includesCoreConcept;
  const includeNewStates = includeStates && !acceptanceCoverage.includesStates;
  const hasNewPartialSelection = remainingSkillSlots.length > 0
    || remainingConstellationIds.length > 0
    || remainingNumericTargetIds.length > 0
    || includeNewCoreConcept
    || includeNewStates;
  const selectionSummary = mode === "FULL"
    ? "完整技能、数值与命座候选"
    : `待采纳 ${remainingSkillSlots.length} 个技能、${remainingConstellationIds.length} 个命座、${remainingNumericTargetIds.length} 个数值目标`;

  const selection = (): CombatV6CandidateSelection => ({
    mode,
    skill_slots: remainingSkillSlots,
    constellation_ids: remainingConstellationIds,
    numeric_target_ids: remainingNumericTargetIds,
    numeric_source_default: numericSourceDefault,
    numeric_source_overrides: numericSourceOverrides,
    numeric_value_overrides: numericValueOverrides,
    include_core_concept: includeNewCoreConcept,
    include_states: includeNewStates,
  });

  const previewSelection = async () => {
    if (!startRequest()) return;
    setMessage(null);
    setSaved(null);
    try {
      const result = await apiClient.reviewCombatV6Candidate(run.run_id, {
        expected_draft_revision: expectedDraftRevision,
        selection: selection(),
      });
      setImpact(result);
      if (!candidateImpactMatchesDraft(result, expectedDraftId, expectedDraftRevision)) {
        setMessage("服务端返回的目标 Draft 与当前选择不一致；请重新读取 Draft 后再审核。");
      } else if (result.blockers.length > 0) {
        setMessage("发现 " + result.blockers.length + " 项阻断；未修改草稿。");
      } else {
        setMessage("影响范围已核对；草稿仍未修改。请确认后保存。");
      }
    } catch (caught) {
      setImpact(null);
      setMessage(safeMessage(caught, "候选影响检查失败；草稿未修改。"));
    } finally {
      finishRequest();
    }
  };

  const applySelection = async () => {
    if (!impact || impact.blockers.length > 0 || !startRequest()) return;
    if (
      !sameCandidateSelection(impact.selection, selection())
      || !candidateImpactMatchesDraft(impact, expectedDraftId, expectedDraftRevision)
    ) {
      finishRequest();
      setImpact(null);
      setMessage("候选选择或目标 Draft 已变化；请重新检查影响范围。");
      return;
    }
    setMessage(null);
    try {
      const result = await apiClient.applyCombatV6Candidate(run.run_id, {
        expected_draft_revision: expectedDraftRevision,
        selection: selection(),
      });
      const draft = result.draft;
      setSaved({draftId: draft.draft_id, revision: draft.revision});
      setImpact(null);
      setMessage(`已保存到 Draft ${draft.draft_id} revision ${draft.revision}。候选 Run 和未选内容仍保留。`);
      onApplied(draft, result.generation_run);
    } catch (caught) {
      setImpact(null);
      setMessage(safeMessage(caught, "候选保存失败；请重新读取当前 Draft 和影响范围。"));
    } finally {
      finishRequest();
    }
  };

  function setChoice<Value extends string>(list: Value[], item: Value, checked: boolean): Value[] {
    return checked ? [...list, item] : list.filter((value) => value !== item);
  }

  const historyOnly = stageBOnly || readOnly || acceptedScopeUnknown;
  const controlsDisabled = disabled || busy;
  const acceptanceAuditRecords = run.audits.filter(
    (audit) => audit.stage === "v6_candidate_acceptance" && audit.outcome === "SUCCEEDED",
  );

  return <section
    aria-label={stageBOnly ? "Stage B 技能机制审核" : historyOnly ? "V6 候选历史方案与采纳审计" : "V6 候选人工采纳"}
    data-testid={stageBOnly ? "v6-stage-b-review" : historyOnly ? "v6-candidate-history" : "v6-candidate-acceptance"}
    data-run-id={run.run_id}
    data-acceptance-state={acceptanceCoverage.status}
    onPointerDownCapture={(event) => {
      if (!isInteractiveTarget(event.target)) onActivateRun?.(run.run_id);
    }}
    onFocusCapture={(event) => {
      if (!isInteractiveTarget(event.target)) onActivateRun?.(run.run_id);
    }}
  >
    <h3>{stageBOnly ? "Stage B 技能机制 · 待人工审核" : readOnly
      ? "已采纳的 V6 方案 · 历史快照"
      : acceptedScopeUnknown
        ? "已有采纳记录 · 范围待核对"
        : acceptanceCoverage.status === "PARTIAL"
          ? "V6 候选 · 部分内容已采纳"
          : "审核并采纳 V6 候选"}</h3>
    {candidateRejected && <p role="status">这份候选已明确拒绝；保留原始方案和审计供查看，不能直接采纳。</p>}
    {stageBOnly ? <p role="status">技能机制已保存为只读候选。数值生成与完整编译尚未执行。</p> : readOnly
      ? <p role="status" data-testid="v6-candidate-history-status">
        完整候选已保存到 Draft {acceptanceCoverage.targetDraftId ?? expectedDraftId ?? "（历史目标待确认）"}
        {acceptanceCoverage.targetDraftRevision !== null ? ` · revision ${acceptanceCoverage.targetDraftRevision}` : ""}。
        原始候选与采纳审计只读保留；此处不能再次采纳。
      </p>
      : acceptedScopeUnknown
        ? <p role="alert" data-testid="v6-candidate-history-status">存在成功的采纳记录，但记录中没有可核对的选择范围。为避免重复写入，此 Run 只读显示；请通过已保存 Draft 与原始审计核对。</p>
        : acceptanceCoverage.status === "PARTIAL"
          ? <p role="status" data-testid="v6-candidate-history-status">
            已采纳的技能 {acceptanceCoverage.skillSlots.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot).join("、") || "无"}；
            命座 {acceptanceCoverage.constellationIds.join("、") || "无"}；数值目标 {acceptanceCoverage.numericTargetIds.length} 项。
            已保存项目锁定，剩余候选可继续审核。
          </p>
          : <p>
      目标作品：{expectedDraftId
        ? `Draft ${expectedDraftId} · revision ${expectedDraftRevision ?? "未知"}`
        : hasUnboundAuthoringDrafts
          ? "当前 Run 没有绑定 Authoring Draft；现有作品不会被自动选择。"
          : "当前 Run 没有绑定 Authoring Draft；影响核对通过后会创建新的 Authoring Draft。"}
      。保存只进入创作草稿，不会定稿、编译 Runtime 或发布 Canon。
    </p>}
    {acceptanceAuditRecords.length > 0 && <details data-testid="v6-candidate-acceptance-audit">
      <summary>查看原方案与采纳审计 · {acceptanceAuditRecords.length} 条记录</summary>
      <ol>{acceptanceAuditRecords.map((audit, index) => {
        const selection = asRecord(audit.selection);
        const selectedSlots = recordStringSet(selection?.skill_slots);
        const selectedConstellations = recordStringSet(selection?.constellation_ids);
        return <li key={`${String(audit.to_revision ?? "revision")}:${index}`} data-testid={`v6-acceptance-audit-${index}`}>
          Draft {typeof audit.draft_id === "string" ? audit.draft_id : "未知"}
          {typeof audit.from_revision === "number" ? ` · revision ${audit.from_revision} → ` : " · revision → "}
          {typeof audit.to_revision === "number" ? audit.to_revision : "未知"}
          · {selection?.mode === "FULL" ? "完整采纳" : "局部采纳"}
          · 技能 {Array.from(selectedSlots).map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot).join("、") || "无"}
          · 命座 {Array.from(selectedConstellations).join("、") || "无"}
          <details><summary>专业详情 · 原始采纳审计</summary><pre className="combat-json-readonly">{JSON.stringify(audit, null, 2)}</pre></details>
        </li>;
      })}</ol>
    </details>}
    {!historyOnly && bridge ? <p role="note" data-testid="v6-authoring-bridge-scope">
      历史 Draft 桥接范围：{bridge.allowed_skill_slots.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? slot).join("、")}。
      Run 保留完整 V6 Schema；当前 Draft 数值按原 Target Catalog 绑定，只有通过来源、单位与依赖校验的目标可采纳；已有值保持原样。
    </p> : !historyOnly && <fieldset disabled={controlsDisabled}>
      <legend>采纳范围</legend>
      <label><input type="radio" name={`v6-accept-mode-${run.run_id}`} checked={mode === "FULL"} disabled={controlsDisabled || acceptanceCoverage.status === "PARTIAL"} onChange={() => {setMode("FULL"); setImpact(null);}} />接受完整方案{acceptanceCoverage.status === "PARTIAL" ? " · 已有部分内容保存" : ""}</label>
      <label><input type="radio" name={`v6-accept-mode-${run.run_id}`} checked={mode === "PARTIAL"} disabled={controlsDisabled} onChange={() => {setMode("PARTIAL"); setImpact(null);}} />选择局部内容</label>
    </fieldset>}
    {acceptanceCoverage.status === "PARTIAL" && <p role="note">此 Run 已有局部采纳记录。完整替换已禁用；后续只审核并保存尚未采纳的技能、命座、数值或机制区段。</p>}
    <section aria-label="原技能与 V6 机制候选" data-testid="v6-bridge-mechanic-review">
      <h4>{bridge ? "本次允许审核的机制与原稿" : "技能机制候选"}</h4>
      {reviewSkillValues.map(({slot, candidateSkill, originalSkill, actionSummaries, originalActions, originalActionSummaries, hasUntranslatedOriginalActions, typedMechanic, skillNumericRows, relatedConstellations}) => {
        const skillIsAccepted = acceptedSkillSlots.has(slot.id);
        const originalName = asSafeText(originalSkill?.name) ?? "未命名历史技能";
        const candidateName = asSafeText(candidateSkill?.name) ?? "候选尚无名称";
        const candidateTitle = candidateName.includes(slot.id)
          ? `${slot.label}技能方案`
          : readableCandidateSlotText(candidateName);
        return <article className="combat-v6-skill-review-card" key={slot.id} data-testid={`v6-skill-review-${slot.id}`} data-candidate-acceptance={skillIsAccepted ? "APPLIED" : "PENDING"}>
          <header>
            <div><p className="section-label">{slot.label}</p><h5>{candidateTitle}</h5></div>
            <div className="combat-v6-review-status-pills">
              <span data-status={skillIsAccepted ? "accepted" : "suggested"}>{skillIsAccepted ? "技能机制已采纳到 Draft" : "AI 建议 · 未确认"}</span>
              <span data-status="unverified">Runtime 未验证</span>
            </div>
          </header>
          <div className="combat-v6-skill-review-reading">
            <section aria-label={`${slot.label}技能说明`}>
              <h6>技能说明</h6>
              <p><strong>原稿</strong>：{originalName} · {asSafeText(originalSkill?.description) ?? "没有已保存说明"}</p>
              {asSafeText(originalSkill?.trigger) && <p><strong>原触发</strong>：{asSafeText(originalSkill?.trigger)}</p>}
              {originalActions.length > 0 && <p><strong>原效果</strong>：{originalActionSummaries.join("；")}{hasUntranslatedOriginalActions ? "；部分动作语义请展开专业详情核对" : ""}</p>}
              <p><strong>V6 建议</strong>：{readableCandidateSlotText(asSafeText(candidateSkill?.description) ?? "候选没有提供技能说明")}</p>
              <p><strong>触发条件</strong>：{readableCandidateSlotText(asSafeText(candidateSkill?.trigger) ?? "候选未提供可确认的触发条件")}</p>
              {actionSummaries.length > 0
                ? <ul aria-label={`${slot.label}效果与动作`}>{actionSummaries.map((action) => <li key={action.id}>
                  <strong>{action.groupName} · {action.title}</strong>
                  <span>{[action.event, action.triggerText, action.condition, action.target, action.referenceLabel].filter(Boolean).join(" · ") || "具体触发与对象待确认"}</span>
                  {action.runtimeUnmapped && <small>尚无明确机器事件，不能据此视为 Runtime 已验证。</small>}
                </li>)}</ul>
                : <p>候选没有可展示的结构化动作；该项仍待审核。</p>}
            </section>
            <section aria-label={`${slot.label}主要数值`}>
              <h6>主要数值</h6>
              {skillNumericRows.length > 0
                ? <ul>{skillNumericRows.map(({entry, targetId, displayLabel, calibrated, original}) => {
                  const rationale = rationaleByTarget.get(entry.authoring_id);
                  const numericIsAccepted = acceptedNumericTargetIds.has(targetId);
                  const acceptedSource = acceptedNumericSources.get(targetId);
                  return <li key={targetId}>
                    <strong>{displayLabel}</strong>
                    <span>{original && typeof original.value === "string" ? `原值 ${original.value}；` : "无已保存原值；"}AI 建议 {String(entry.value)} {numericUnitLabel(entry.unit)} · Stage B{numericIsAccepted && acceptedSource !== "CALIBRATED" ? " · 已采纳到 Draft" : numericIsAccepted ? " · 保留为候选历史值" : " · 未确认"}</span>
                    {calibrated && <span>Stage C 校准建议：{String(calibrated.value)} {numericUnitLabel(entry.unit)}（{numericIsAccepted && acceptedSource === "CALIBRATED" ? "已采纳到 Draft" : "未采纳"}）</span>}
                    {rationale && <small>设计依据：{asSafeText(rationale.role_fit) ?? asSafeText(rationale.purpose) ?? "随当前 Generation Run 保留"}</small>}
                  </li>;
                })}</ul>
                : <p>候选没有关联到该技能的初始数值。</p>}
            </section>
            <section aria-label={`${slot.label}相关命座`}>
              <h6>明确关联的命座</h6>
              {relatedConstellations.length > 0
                ? <ul>{relatedConstellations.map((item) => <li key={item.id}>{item.id} · {item.name || "待命名"}：{item.effect}</li>)}</ul>
                : <p>C1–C6 提案在下方统一审核；候选没有声明与本技能的明确结构化绑定。</p>}
            </section>
          <p className="combat-v6-skill-rationale"><strong>审核状态</strong>：{skillIsAccepted
            ? "该技能机制已采纳到 Draft；未采纳的数值与关联提案仍保留在原 Run。"
            : "生成候选，尚未采纳。Stage B / Stage C 不会自动写入 Draft。"}运行时行为仍未验证。</p>
          </div>
          <details className="combat-v6-skill-technical-details">
            <summary>专业详情 · Typed Mechanic、Target ID、Source Ref、Runtime GAP 与原始校验</summary>
            <p>来源：Generation Run {run.run_id} · Provider {run.provider} / {run.model}。{skillIsAccepted ? "该技能已采纳；此处保留原候选快照。" : "候选仍待审核。"}</p>
            <ul aria-label={`${slot.label}Numeric Target 技术详情`}>
              {skillNumericRows.map(({entry, targetId, displayLabel}) => <li key={targetId}>{displayLabel} · Target ID <code>{targetId}</code> · {entry.unit} · {entry.target_fingerprint ?? "无单项来源指纹"}</li>)}
            </ul>
            <pre className="combat-json-readonly">{JSON.stringify({
              typed_mechanic: typedMechanic,
              source_ref: asRecord(candidateSkill)?.source_ref ?? asRecord(candidateSkill)?.source_refs ?? null,
              validation_status: run.stage_status,
              runtime_gaps: asRecord(run.skill_proposal)?.runtime_gaps ?? null,
            }, null, 2)}</pre>
            {candidateSkill && <pre className="combat-json-readonly">{JSON.stringify(candidateSkill, null, 2)}</pre>}
          </details>
        </article>;
      })}
    </section>
    {stageBOnly && Array.isArray(capabilityGaps) && capabilityGaps.length > 0 && <section aria-label="Runtime GAP">
      <h4>Runtime GAP · 待审核</h4>
      <ul>{capabilityGaps.map((value, index) => {
        const gap = asRecord(value);
        return <li key={asSafeText(gap?.gap_id) ?? index}>
          {asSafeText(gap?.intent) ?? "能力缺口"} · {asSafeText(gap?.unrepresented_part) ?? "缺少可执行映射"}
        </li>;
      })}</ul>
    </section>}
    {bridge && draftNumericCoverage && <section aria-label="当前 Draft 数值目标覆盖" data-testid="v6-numeric-coverage">
      <h4>当前 Draft 数值目标覆盖</h4>
      <p>
        必需目标 {draftNumericCoverage.required_target_count} 个，已绑定 {draftNumericCoverage.already_bound_count} 个，缺失 {draftNumericCoverage.missing_target_count} 个；
        Stage B 已提出 {draftNumericCoverage.stage_b_covered_count} 个，Stage C 校准值 {draftNumericCoverage.stage_c_covered_count} 个。
      </p>
      <p role={draftNumericCoverage.status === "INITIAL_COMPLETE" || draftNumericCoverage.status === "NO_MISSING_TARGETS" ? "status" : "alert"}>
        {draftNumericCoverage.status === "INITIAL_COMPLETE"
          ? "Draft 缺失目标均有 Stage B 初始建议；Stage C 值按目标单独显示。"
          : draftNumericCoverage.status === "NO_MISSING_TARGETS"
            ? "当前 Draft 没有待补的 Numeric Target。"
            : `当前只覆盖部分 Draft Numeric Target（${draftNumericCoverage.status}）；Run SUCCEEDED 仅表示生成任务完成，不能据此称为完整。`}
      </p>
      {(draftNumericCoverage.uncovered_targets.length > 0 || draftNumericCoverage.blocking_catalog_gaps.length > 0) && <details>
        <summary>查看未覆盖目标与来源阻断 · {draftNumericCoverage.uncovered_targets.length + draftNumericCoverage.blocking_catalog_gaps.length}</summary>
        <ul>{draftNumericCoverage.uncovered_targets.map((item) => {
          const target = targetMetadataById.get(item.target_id);
          const label = target && currentDraft ? numericTargetReadableLabel(target, currentDraft) : item.field_path ?? item.target_id;
          const missingSkills = item.missing_skill_slots?.map((slot) => SLOTS.find((entry) => entry.id === slot)?.label ?? slot).join("、");
          const reason = item.reason_code === "SKILL_DEPENDENCY_OUTSIDE_SCOPE"
            ? `需要同时纳入：${missingSkills || "关联技能"}`
            : item.reason_code === "TARGET_OWNER_UNRESOLVED"
              ? "无法从已保存来源确认所属技能。"
              : item.reason_code === "STAGE_B_VALUE_MISSING"
                ? "Stage B 未提出有效值；没有使用占位数值。"
                : item.reason_code === "INVALID_EXISTING_NUMERIC_BINDING"
                  ? "现有值的单位或来源无法验证；未生成替代值。"
                  : "目标来源冲突，不能自动映射。";
          return <li key={item.target_id}>{label}：{reason}</li>;
        })}{draftNumericCoverage.blocking_catalog_gaps.map((gap, index) => <li key={`${String(gap.rule_code ?? "gap")}:${index}`}>
          {String(gap.message ?? "Numeric Target 目录存在未解决定义。")}
        </li>)}</ul>
      </details>}
      <details>
        <summary>逐目标覆盖表 · {draftNumericCoverage.targets.length} 项</summary>
        <div className="combat-integrated-numeric-table-wrap"><table>
          <thead><tr><th>技能 / 命座 / 机制作用点</th><th>单位</th><th>Draft 原值</th><th>Stage B</th><th>Stage C</th><th>状态</th></tr></thead>
          <tbody>{draftNumericCoverage.targets.map((item) => {
            const target = targetMetadataById.get(item.target_id);
            const label = target && currentDraft ? numericTargetReadableLabel(target, currentDraft) : item.purpose ?? item.field_path ?? item.target_id;
            const ownerLabel = item.owner_skill_slots.map((slot) => SLOTS.find((entry) => entry.id === slot)?.label ?? slot).join("、");
            return <tr key={item.target_id} data-testid={`v6-coverage-row-${item.target_id}`}>
              <th>{label}<small>{ownerLabel || item.constellation_id || "来源待确认"}</small></th>
              <td>{item.unit ?? "未知"}</td>
              <td>{item.draft_value ?? "无已绑定原值"}</td>
              <td>{item.stage_b_value ?? "未覆盖"}</td>
              <td>{item.stage_c_value ?? "无校准值"}</td>
              <td>{item.coverage_status}</td>
            </tr>;
          })}</tbody>
        </table></div>
      </details>
    </section>}
    <section aria-label="六命座机制关系审核" data-testid="v6-constellation-relations">
      <h4>C1–C6 · 触发、效果与关联内容</h4>
      {(design?.initial.proposal.constellations ?? []).map((item) => {
        const relation = v6ConstellationRelation(run, item);
        return <article className="field-card" key={item.id} data-testid={`v6-constellation-relation-${item.id}`}>
          <h5>{item.id} · {item.name || "名称待确认"}</h5>
          <small data-testid={`v6-constellation-acceptance-${item.id}`}>{acceptedConstellationIds.has(item.id) ? "已采纳到 Draft" : "命座候选待审核"}</small>
          <p>{item.effect || relation.effects.join("；") || "命座效果尚未确定。"}</p>
          <p><strong>触发：</strong>{relation.triggers.join("；") || "尚未提供可靠的触发关系"}</p>
          <p><strong>实际效果：</strong>{relation.effects.join("；") || "尚未提供可靠的结构化效果"}</p>
          <p><strong>关联内容：</strong>{relation.links.map((link) => link.label).join("、") || "尚未确定"}</p>
          {relation.links.map((link) => <details key={`${link.kind}:${link.id}`}>
            <summary>查看关联：{link.label}</summary>
            <p>{link.kind === "skill" ? asSafeText(asRecord(asRecord(candidateSkills)?.[link.id])?.description) ?? "技能说明待确认" : link.label}</p>
            {link.fieldPath && <button type="button" className="button-secondary" onClick={() => {
              const row = document.querySelector<HTMLElement>(`[data-testid="${link.kind === "skill" ? `v6-skill-review-${link.id}` : `v6-numeric-row-${link.id}`}\"]`);
              row?.scrollIntoView({block: "center"});
            }}>定位关联{link.kind === "skill" ? "技能" : "数值"}</button>}
            <details><summary>专业详情 · 关联身份</summary><code>{link.id} · {link.fieldPath}</code></details>
          </details>)}
          {relation.gaps.map((gap) => <p role="note" key={gap}>{gap}</p>)}
          <details><summary>专业详情 · 命座结构</summary><pre>{JSON.stringify(item, null, 2)}</pre></details>
        </article>;
      })}
    </section>
    {mode === "PARTIAL" && !historyOnly && <>
      <fieldset disabled={controlsDisabled}>
        <legend>选择技能</legend>
        {SLOTS.map((slot) => <label key={slot.id}>
          <input type="checkbox" aria-label={`采纳技能 ${slot.label}`} checked={skillSlots.includes(slot.id) || acceptedSkillSlots.has(slot.id)} disabled={acceptedSkillSlots.has(slot.id) || Boolean(bridge && !bridgeAllowedSkills.has(slot.id))} onChange={(event) => {
            setSkillSlots((current) => setChoice(current, slot.id, event.target.checked));
            setImpact(null);
          }} />{slot.label}{acceptedSkillSlots.has(slot.id) ? " · 已采纳" : bridge && !bridgeAllowedSkills.has(slot.id) ? " · 超出本次授权范围" : ""}
        </label>)}
      </fieldset>
      {!bridge && <fieldset disabled={controlsDisabled}>
        <legend>选择命座</legend>
        {Array.from({length: 6}, (_, index) => `C${index + 1}`).map((id) => {
          const item = design?.initial.proposal.constellations.find((constellation) => constellation.id === id);
          return <label key={id}>
            <input type="checkbox" aria-label={`采纳命座 ${id}`} checked={constellationIds.includes(id) || acceptedConstellationIds.has(id)} disabled={acceptedConstellationIds.has(id)} onChange={(event) => {
              setConstellationIds((current) => setChoice(current, id, event.target.checked));
              setImpact(null);
            }} />{id} · {item?.name || "待命名"}{acceptedConstellationIds.has(id) ? " · 已采纳" : ""}
          </label>;
        })}
      </fieldset>}
      <fieldset disabled={controlsDisabled}>
        <legend>关联的基础内容</legend>
        {!bridge && <label><input type="checkbox" checked={includeCoreConcept || acceptanceCoverage.includesCoreConcept} disabled={acceptanceCoverage.includesCoreConcept} onChange={(event) => {setIncludeCoreConcept(event.target.checked); setImpact(null);}} />接受 Stage A 核心构思与资源定义{acceptanceCoverage.includesCoreConcept ? " · 已采纳" : ""}</label>}
        <label><input type="checkbox" checked={includeStates || acceptanceCoverage.includesStates} disabled={acceptanceCoverage.includesStates} onChange={(event) => {setIncludeStates(event.target.checked); setImpact(null);}} />接受 Stage B Typed State 定义{acceptanceCoverage.includesStates ? " · 已采纳" : ""}</label>
      </fieldset>
    </>}
    <fieldset disabled={controlsDisabled}>
      <legend>初始数值与 Stage C 校准</legend>
      <label>默认采用
        <select aria-label="默认数值来源" value={numericSourceDefault} onChange={(event) => {
          setNumericSourceDefault(event.target.value as "INITIAL" | "CALIBRATED");
          setImpact(null);
        }}>
          <option value="INITIAL">Stage B 初始值</option>
          <option value="CALIBRATED" disabled={!design?.calibrated}>Stage C 校准值</option>
        </select>
      </label>
      <div className="combat-integrated-numeric-table-wrap">
        <table>
          <thead><tr><th>目标、单位与来源</th><th>Draft 原值</th><th>Stage B 初始</th><th>Stage C 校准</th><th>本次采纳值</th></tr></thead>
          <tbody>{numericRows.map(({entry, targetId, displayLabel, calibrated, original, preserved, reviewOnly, reviewOnlyTarget}) => {
            const selected = numericTargetIds.includes(targetId);
            const numericIsAccepted = acceptedNumericTargetIds.has(targetId);
            const acceptedSource = acceptedNumericSources.get(targetId);
            const currentDraftValue = currentDraftNumericByTarget.get(targetId);
            const selectedSourceValue = sourceChoices(targetId) === "CALIBRATED" && calibrated
              ? calibrated.value
              : entry.value;
            const rationale = rationaleByTarget.get(entry.authoring_id);
            const canEdit = !historyOnly && !preserved && !reviewOnly && !numericIsAccepted && (mode === "FULL" || selected);
            const slotLabel = (slotId: string) => SLOTS.find((slot) => slot.id === slotId)?.label ?? slotId;
            const requiredSkillLabels = (reviewOnlyTarget?.required_skill_slots ?? []).map(slotLabel);
            const missingSkillLabels = (reviewOnlyTarget?.missing_skill_slots ?? []).map(slotLabel);
            return <tr key={targetId} data-testid={`v6-numeric-row-${targetId}`}>
              <th>{displayLabel}<small>{numericUnitLabel(entry.unit)}</small>
                {rationale && <small>{asSafeText(rationale.role_fit) ?? asSafeText(rationale.purpose) ?? "Stage B 设计依据已随 Run 保留"}</small>}
                <details><summary>专业详情</summary><p>Numeric Target ID：<code>{targetId}</code> · 单位契约：<code>{entry.unit}</code></p><p>来源指纹：<code>{entry.target_fingerprint ?? "未提供"}</code></p>
                  <pre>{JSON.stringify(targetMetadataById.get(targetId) ?? design?.candidate_targets?.find((target) => target.key === targetId) ?? {metadata_status: "来源元数据待确认"}, null, 2)}</pre>
                </details>
              </th>
              <td>{original && original.value !== undefined
                ? `${String(original.value)} · 已保存`
                : bridge ? "缺少已绑定原值" : "无绑定原值"}</td>
              <td>{String(entry.value)} {numericUnitLabel(entry.unit)}<small>{numericIsAccepted && acceptedSource !== "CALIBRATED" ? "已采纳到 Draft" : numericIsAccepted ? "候选历史值" : "AI 建议 · Stage B · 未确认"}</small></td>
              <td>{calibrated ? <>{String(calibrated.value)} {numericUnitLabel(entry.unit)}<small>{numericIsAccepted && acceptedSource === "CALIBRATED" ? "已采纳到 Draft" : "Stage C 建议 · 未采纳"}</small></> : "无校准值"}</td>
              <td>
                {reviewOnly
                  ? <small>仅供审核，本次不能采纳</small>
                  : mode === "PARTIAL" && !historyOnly && <label><input type="checkbox" aria-label={`采纳数值 ${displayLabel}`} checked={selected || numericIsAccepted} disabled={preserved || numericIsAccepted} onChange={(event) => {
                  setNumericTargetIds((current) => setChoice(current, targetId, event.target.checked));
                  if (!event.target.checked) {
                    setNumericSourceOverrides((current) => {
                      const next = {...current};
                      delete next[targetId];
                      return next;
                    });
                    setNumericValueOverrides((current) => {
                      const next = {...current};
                      delete next[targetId];
                      return next;
                    });
                  }
                  setImpact(null);
                }} />{numericIsAccepted ? "已采纳" : preserved ? "保留历史值" : "采纳"}</label>}
                {reviewOnly
                  ? <p role="note">
                    {reviewOnlyTarget?.reason_code === "SKILL_DEPENDENCY_OUTSIDE_SCOPE"
                      ? `该目标关联 ${requiredSkillLabels.join("、") || "未命名技能"}；本次授权范围缺少 ${missingSkillLabels.join("、") || "相关技能"}。`
                      : "该目标无法关联到本候选中的具体技能来源。"}
                    重新生成候选时纳入这些技能后，才能选择并采纳此目标。
                  </p>
                  : preserved
                  ? <small>历史确认值不可被此补全覆盖</small>
                  : numericIsAccepted && historyOnly
                    ? <p><small>已采纳到 Draft · 当前值 {String(currentDraftValue ?? acceptedNumericValues.get(targetId) ?? "已保存")}</small></p>
                  : <>
                    <input
                      type="number"
                      min="0"
                      step="0.0001"
                      aria-label={`编辑数值 ${displayLabel}`}
                      value={numericIsAccepted
                        ? String(currentDraftValue ?? acceptedNumericValues.get(targetId) ?? selectedSourceValue)
                        : numericValueOverrides[targetId] ?? String(selectedSourceValue)}
                      disabled={!canEdit || numericIsAccepted || historyOnly}
                      onChange={(event) => {
                        setNumericValueOverrides((current) => ({...current, [targetId]: event.target.value}));
                        setImpact(null);
                      }}
                    />
                    {numericIsAccepted && <small>已采纳到 Draft · 当前值 {String(currentDraftValue ?? acceptedNumericValues.get(targetId) ?? "已保存")}</small>}
                    <select aria-label={`${displayLabel} 数值来源`} value={sourceChoices(targetId)} disabled={historyOnly || numericIsAccepted || !calibrated || (mode === "PARTIAL" && !selected)} onChange={(event) => {
                      const choice = event.target.value as "INITIAL" | "CALIBRATED";
                      setNumericSourceOverrides((current) => {
                        const next = {...current};
                        if (choice === numericSourceDefault) delete next[targetId];
                        else next[targetId] = choice;
                        return next;
                      });
                      setImpact(null);
                    }}>
                      <option value="INITIAL">Stage B 初始</option>
                      <option value="CALIBRATED" disabled={!calibrated}>Stage C 校准</option>
                    </select>
                  </>}
              </td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      {mode === "PARTIAL" && <p>未勾选的 Numeric Target 保持当前值；已选目标会携带原 ID、单位、来源与依赖一起保存。编辑值必须通过现有 Numeric Schema。</p>}
    </fieldset>
    {impact && <section aria-label="V6 采纳影响核对" data-testid="v6-candidate-impact">
      <h4>保存前影响核对</h4>
      <p>目标作品：{impact.target_draft.draft_id
        ? `当前 Authoring Draft · revision ${impact.target_draft.revision}`
        : impact.target_draft.will_create ? "创建新的独立 Authoring Draft" : "没有可安全识别的目标 Draft"}
      </p>
      <p>本次修改：{impact.replaces.length > 0
        ? [...new Set(impact.replaces.map(readableImpactItem))].join("；")
        : selectionSummary}</p>
      <details>
        <summary>保留原样 · {impact.preserves.length} 项（展开查看业务内容）</summary>
        <ul>{[...new Set(impact.preserves.map(readableImpactItem))].map((label) => <li key={label}>{label}</li>)}</ul>
        <details><summary>专业详情 · 原始选择标识</summary><code>{impact.preserves.join("；") || "无"}</code></details>
      </details>
      {impact.dependencies.length > 0 && <div aria-label="候选依赖范围"><strong>依赖范围</strong><ul>
        {impact.dependencies.map((item, index) => <li key={`${item.kind}:${item.reference_id}:${index}`}>
          {dependencyLabel(item.kind, item.reference_id)} · 需要同时审核 {item.required_slots.map((slot) => SLOTS.find((item) => item.id === slot)?.label ?? "相关技能").join("、") || "相关结构"}
          <details><summary>专业详情 · 依赖引用</summary><code>{item.kind} · {item.reference_id}</code></details>
        </li>)}
      </ul></div>}
      {impact.blockers.length > 0 && <div role="alert" aria-label="采纳校验阻断"><strong>阻止保存</strong><ul>
        {impact.blockers.map((item, index) => {
          const targetLabel = targetLabelFor(item.target_id, item.authoring_id, item.field_path);
          const issue = currentIssueFor(item.target_id, item.authoring_id, item.source_path ?? item.field_path);
          const messageText = typeof item.message === "string" && item.message.trim().length > 0
            ? item.message
            : "当前组合不能安全保存。请查看关联技能或目标后再调整范围。";
          return <li key={`${item.code}:${item.target_id ?? item.reference_id ?? index}`}>
            {messageText}
            {(item.target_id || item.authoring_id || item.field_path) && <small>关联内容：{targetLabel}</small>}
            {(item.target_id || item.authoring_id || item.field_path) && <button className="button-secondary" type="button" onClick={() => onLocateNumericTarget({
              targetId: item.target_id,
              authoringId: item.authoring_id,
              fieldPath: issue?.source_path ?? issue?.field_path ?? item.source_path ?? item.field_path,
            })}>查看 {targetLabel}</button>}
            <details><summary>专业详情 · 校验来源</summary>
              <code>{item.code} · {item.target_id ?? "无 Target ID"} · {item.authoring_id ?? "无 Authoring ID"}</code>
              {issue?.decision_id && <p>机制决定 {issue.decision_id} · {issue.decision_status}</p>}
            </details>
          </li>;
        })}
      </ul></div>}
      {(impact.known_issues?.length ?? 0) > 0 && <div role="note" aria-label="局部保存保留的既有问题" data-testid="v6-known-issues">
        <strong>既有问题（不阻断本次保存，阻断定稿）</strong>
        <ul>{impact.known_issues.map((item) => {
          const rawLabel = item.parameter_label
            ?? (item.target_id ? savedNumericByTarget.get(item.target_id)?.label : null)
            ?? item.target_id
            ?? item.authoring_id
            ?? "数值目标";
          const label = typeof rawLabel === "string" ? rawLabel : "数值目标";
          return <li key={item.issue_id}>
            {label}：{typeof item.message === "string" && item.message.trim().length > 0 ? item.message : "此项既有问题仍保留，定稿前需要处理。"}
            {(item.target_id || item.authoring_id || item.field_path) && <button className="button-secondary" type="button" onClick={() => onLocateNumericTarget({
              targetId: item.target_id,
              authoringId: item.authoring_id,
              fieldPath: item.source_path ?? item.field_path,
            })}>查看 {label}</button>}
            <details><summary>专业详情 · 来源状态</summary>
              <code>{item.rule_code ?? "无规则编号"} · {item.target_id ?? "无 Target ID"} · {item.authoring_id ?? "无 Authoring ID"}</code>
            </details>
          </li>;
        })}</ul>
      </div>}
      {impact.warnings.map((warning, index) => <p role="note" key={`${index}:${warning}`}>{warning}</p>)}
    </section>}
    {message && <p role="status">{message}</p>}
    {saved && <small data-testid="v6-candidate-saved">已保存到 Authoring Draft · revision {saved.revision}</small>}
    {historyOnly
      ? <div className="combat-v6-review-action-bar" data-testid="v6-review-history-bar">
        <div>
          <strong>{acceptedScopeUnknown ? "采纳范围无法从当前审计确认" : "此方案已保存；当前区域为只读历史记录"}</strong>
          <small>原始候选与采纳审计保留。要修改当前作品，请在上方已保存 Draft 编辑区操作；这里不会再次写入。</small>
        </div>
      </div>
      : <div className="combat-v6-review-action-bar" data-testid="v6-review-action-bar">
        <div>
          <strong>{saved ? `已保存 · Draft revision ${saved.revision}` : impact?.blockers.length
            ? `${impact.blockers.length} 项阻断，Draft 未修改`
            : impact ? "影响范围已通过当前检查，等待你的保存确认" : selectionSummary}</strong>
          <small>{expectedDraftId ? `保存到当前 Authoring Draft r${expectedDraftRevision ?? "?"}` : "保存后创建独立 Authoring Draft"} · 只写入草稿，不代表定稿、Runtime 验证或 Canon 发布。</small>
        </div>
        <div className="combat-proposal-actions">
          <button data-testid="v6-check-impact" className="button-secondary" type="button" disabled={controlsDisabled || candidateRejected || historyOnly || (mode === "PARTIAL" && !hasNewPartialSelection)} onClick={() => void previewSelection()}>
            {mode === "FULL" ? "检查完整方案影响" : "检查所选内容影响"}
          </button>
          {impact && <button data-testid="v6-save-draft" className="button-primary" type="button" disabled={controlsDisabled || candidateRejected || historyOnly || impact.blockers.length > 0 || impact.draft_state === "STALE" || !candidateImpactMatchesDraft(impact, expectedDraftId, expectedDraftRevision) || !sameCandidateSelection(impact.selection, selection())} onClick={() => void applySelection()}>
            确认并保存到 Draft
          </button>}
          {impact && <button data-testid="v6-cancel-review" className="button-secondary" type="button" disabled={controlsDisabled} onClick={() => {setImpact(null); setMessage("已取消本次采纳审核；没有写入 Draft。");}}>
            取消本次审核
          </button>}
        </div>
      </div>}
  </section>;
}
