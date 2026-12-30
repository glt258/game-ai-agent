import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";

export type CandidateLookupStatus = "idle" | "loading" | "loaded" | "needs_draft" | "failed";
export type V6CandidateUiState =
  | "LOADING"
  | "NEEDS_DRAFT"
  | "NONE"
  | "GENERATING"
  | "PENDING"
  | "REVIEWING"
  | "PARTIALLY_APPLIED"
  | "ACCEPTANCE_SCOPE_UNKNOWN"
  | "APPLIED"
  | "REJECTED"
  | "FAILED"
  | "STALE"
  | "READ_FAILED";

export interface V6CandidateAcceptanceCoverage {
  status: "NONE" | "PARTIAL" | "FULL" | "UNKNOWN";
  skillSlots: string[];
  constellationIds: string[];
  numericTargetIds: string[];
  includesCoreConcept: boolean;
  includesStates: boolean;
  targetDraftId: string | null;
  targetDraftRevision: number | null;
}

/**
 * Historical Design-first prose can be viewed for the same role even when its
 * source Draft or character fingerprint is stale. This helper grants read
 * access only; write eligibility is checked against the exact Draft snapshot
 * and current fingerprint at the save boundary.
 */
export function designFirstRunCanBeViewedForCharacter(
  run: CombatDesignerGenerationRun | null,
  characterId: string,
): run is CombatDesignerGenerationRun {
  return Boolean(
    run
    && run.generation_contract === "combat_designer_v6_unified"
    && run.generation_mode === "design_first"
    && run.character_id === characterId,
  );
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function stringSet(values: unknown): Set<string> {
  return new Set(Array.isArray(values) ? values.filter((item): item is string => typeof item === "string") : []);
}

function acceptedDraftId(run: CombatDesignerGenerationRun): string | null {
  const audit = [...run.audits].reverse().find((item) =>
    item.stage === "v6_candidate_acceptance" && item.outcome === "SUCCEEDED",
  );
  const draftId = audit?.draft_id;
  return typeof draftId === "string" ? draftId : null;
}

function confirmedDesignFirstDraftId(run: CombatDesignerGenerationRun): string | null {
  const audit = [...run.audits].reverse().find((item) =>
    item.stage === "design_first_review"
      && item.outcome === "CONFIRMED"
      && typeof item.draft_id === "string",
  );
  return typeof audit?.draft_id === "string" ? audit.draft_id : null;
}

export function v6ReviewRunMatchesScope(
  run: CombatDesignerGenerationRun | null,
  characterId: string,
  draftId: string | null,
  sourceFingerprint?: string | null,
): run is CombatDesignerGenerationRun {
  if (
    !run
    || run.generation_contract !== "combat_designer_v6_unified"
    || run.character_id !== characterId
    || (sourceFingerprint !== undefined && sourceFingerprint !== null && run.source_fingerprint !== sourceFingerprint)
  ) {
    return false;
  }

  if (run.generation_mode === "design_first") {
    const sourceDraftId = run.input_authoring_draft?.draft_id ?? null;
    const reviewDestinationId = confirmedDesignFirstDraftId(run);
    if (draftId === null) return sourceDraftId === null && reviewDestinationId === null;
    return sourceDraftId === draftId || reviewDestinationId === draftId;
  }

  const boundDraftId = acceptedDraftId(run)
    ?? run.input_authoring_draft?.draft_id
    ?? run.candidate_recovery?.draft_id
    ?? run.authoring_bridge?.source_draft_id
    ?? null;
  return boundDraftId === draftId;
}

/**
 * Resolve the V6 Run for the currently open work. A URL Run ID represents an
 * explicit user selection; otherwise scoped server discovery is authoritative
 * over a Run restored from browser-local state.
 */
export function selectV6ReviewRun({
  persistedRun,
  sessionRun,
  characterId,
  draftId,
  sourceFingerprint,
  requestedRunId,
}: {
  persistedRun: CombatDesignerGenerationRun | null;
  sessionRun: CombatDesignerGenerationRun | null;
  characterId: string;
  draftId: string | null;
  sourceFingerprint?: string | null;
  requestedRunId: string | null;
}): CombatDesignerGenerationRun | null {
  if (requestedRunId) {
    return [persistedRun, sessionRun].find((run) =>
      run?.run_id === requestedRunId && v6ReviewRunMatchesScope(run, characterId, draftId, sourceFingerprint),
    ) ?? null;
  }

  if (v6ReviewRunMatchesScope(persistedRun, characterId, draftId, sourceFingerprint)) return persistedRun;
  if (v6ReviewRunMatchesScope(sessionRun, characterId, draftId, sourceFingerprint)) return sessionRun;
  return null;
}

function hasStateProposal(run: CombatDesignerGenerationRun): boolean {
  const proposal = asRecord(run.skill_proposal);
  const finalKit = asRecord(run.final_kit);
  const mechanicProgram = asRecord(proposal?.mechanic_program) ?? asRecord(finalKit?.mechanic_program);
  return [proposal?.states, proposal?.typed_states, mechanicProgram?.states]
    .some((value) => Array.isArray(value) && value.length > 0);
}

function candidateCoverage(run: CombatDesignerGenerationRun): {
  skillSlots: Set<string>;
  constellationIds: Set<string>;
  numericTargetIds: Set<string>;
  requiresCoreConcept: boolean;
  requiresStates: boolean;
} {
  const proposal = asRecord(run.skill_proposal);
  const candidateSkills = asRecord(proposal?.skills);
  const design = asRecord(run.integrated_numeric_design);
  const initial = asRecord(design?.initial);
  const initialProposal = asRecord(initial?.proposal);
  const constellations = Array.isArray(initialProposal?.constellations) ? initialProposal.constellations : [];
  const values = Array.isArray(initialProposal?.values) ? initialProposal.values : [];
  const skillSlots = new Set(Object.keys(candidateSkills ?? {}));
  const constellationIds = new Set(constellations.flatMap((item) => {
    const id = asRecord(item)?.id;
    return typeof id === "string" ? [id] : [];
  }));
  const numericTargetIds = new Set(values.flatMap((item) => {
    const row = asRecord(item);
    const targetId = row?.target_id ?? row?.authoring_id;
    return typeof targetId === "string" ? [targetId] : [];
  }));
  const bridge = run.authoring_bridge;
  if (bridge) {
    // The server retains a full kit but accepts only authorized slots and
    // offered, writable targets. Required state changes are checked when
    // accepting the skill, so unchanged states need no separate acceptance.
    const offeredTargets = bridge.allowed_numeric_target_ids.filter(id =>
      numericTargetIds.has(id) && !bridge.preserved_numeric_target_ids.includes(id));
    return {
      skillSlots: new Set(bridge.allowed_skill_slots),
      numericTargetIds: new Set(offeredTargets),
      constellationIds: new Set<string>(),
      requiresCoreConcept: false,
      requiresStates: false,
    };
  }
  return {
    skillSlots,
    constellationIds,
    numericTargetIds,
    requiresCoreConcept: run.core_proposal !== null && run.core_proposal !== undefined,
    requiresStates: hasStateProposal(run),
  };
}

/**
 * Summarize accepted candidate content from the existing transaction audits.
 * This is derived UI state; it does not add a new persisted workflow status.
 */
export function summarizeV6CandidateAcceptance(
  run: CombatDesignerGenerationRun | null,
): V6CandidateAcceptanceCoverage {
  const result: V6CandidateAcceptanceCoverage = {
    status: "NONE",
    skillSlots: [],
    constellationIds: [],
    numericTargetIds: [],
    includesCoreConcept: false,
    includesStates: false,
    targetDraftId: null,
    targetDraftRevision: null,
  };
  if (!run) return result;

  const audits = run.audits.filter((audit) => audit.stage === "v6_candidate_acceptance" && audit.outcome === "SUCCEEDED");
  if (audits.length === 0) return result;

  const skillSlots = new Set<string>();
  const constellationIds = new Set<string>();
  const numericTargetIds = new Set<string>();
  let includesCoreConcept = false;
  let includesStates = false;
  let hasUnknownSelection = false;
  let hasFullSelection = false;

  for (const audit of audits) {
    const selection = asRecord(audit.selection);
    if (!selection || !["FULL", "PARTIAL"].includes(String(selection.mode))) {
      hasUnknownSelection = true;
      continue;
    }
    hasFullSelection ||= selection.mode === "FULL";
    for (const slot of stringSet(selection.skill_slots)) skillSlots.add(slot);
    for (const id of stringSet(selection.constellation_ids)) constellationIds.add(id);
    for (const id of stringSet(selection.numeric_target_ids)) numericTargetIds.add(id);
    includesCoreConcept ||= selection.include_core_concept === true;
    includesStates ||= selection.include_states === true;

    if (typeof audit.draft_id === "string") result.targetDraftId = audit.draft_id;
    if (typeof audit.to_revision === "number") result.targetDraftRevision = audit.to_revision;
  }

  result.skillSlots = [...skillSlots].sort();
  result.constellationIds = [...constellationIds].sort();
  result.numericTargetIds = [...numericTargetIds].sort();
  result.includesCoreConcept = includesCoreConcept;
  result.includesStates = includesStates;

  const bridge = run.authoring_bridge;
  if (hasUnknownSelection || (bridge && (hasFullSelection || bridge.numeric_target_status !== "READY"))) {
    result.status = "UNKNOWN";
    return result;
  }
  if (hasFullSelection) {
    result.status = "FULL";
    return result;
  }

  const required = candidateCoverage(run);
  const coversAll = [...required.skillSlots].every((slot) => skillSlots.has(slot))
    && [...required.constellationIds].every((id) => constellationIds.has(id))
    && [...required.numericTargetIds].every((id) => numericTargetIds.has(id))
    && (!required.requiresCoreConcept || includesCoreConcept)
    && (!required.requiresStates || includesStates);
  const hasCandidateContent = required.skillSlots.size + required.constellationIds.size + required.numericTargetIds.size > 0
    || required.requiresCoreConcept
    || required.requiresStates;
  result.status = coversAll && hasCandidateContent
    ? "FULL"
    : "PARTIAL";
  return result;
}

export function deriveV6CandidateUiState({
  currentRun,
  persistedStatus,
  persistedRunId,
  lookupStatus,
  loading,
  stale,
  reviewing,
}: {
  currentRun: CombatDesignerGenerationRun | null;
  persistedStatus: string | null;
  persistedRunId: string | null;
  lookupStatus: CandidateLookupStatus;
  loading: boolean;
  stale: boolean;
  reviewing: boolean;
}): V6CandidateUiState {
  const runMatchesRecovery = !persistedRunId || currentRun?.run_id === persistedRunId;
  const scopedRun = currentRun;
  const scopedRecoveryStatus = runMatchesRecovery ? persistedStatus : null;
  if (persistedStatus === "PENDING" && !runMatchesRecovery) return "PENDING";
  if (scopedRun && ["QUEUED", "RUNNING"].includes(scopedRun.status)) return "GENERATING";

  if (scopedRun?.generation_mode === "design_first" && scopedRun.status === "SUCCEEDED") {
    const proposal = asRecord(scopedRun.skill_proposal);
    if (proposal?.design_status === "CONFIRMED") return "APPLIED";
    if (proposal?.design_status === "REJECTED") return "REJECTED";
    if (reviewing) return "REVIEWING";
    return "PENDING";
  }

  if (scopedRun?.status === "SUCCEEDED") {
    const acceptance = summarizeV6CandidateAcceptance(scopedRun);
    if (acceptance.status === "FULL") return "APPLIED";
    if (acceptance.status === "PARTIAL") {
      if (scopedRecoveryStatus === "STALE" || stale) return "STALE";
      return "PARTIALLY_APPLIED";
    }
    if (acceptance.status === "UNKNOWN") return "ACCEPTANCE_SCOPE_UNKNOWN";
    if (scopedRun.audits.some((audit) => audit.stage === "v6_candidate_review" && audit.outcome === "REJECTED")) return "REJECTED";
    if (scopedRecoveryStatus === "STALE" || stale) return "STALE";
    if (scopedRecoveryStatus === "REJECTED") return "REJECTED";
    if (scopedRecoveryStatus === "FAILED" || scopedRecoveryStatus === "INTERRUPTED_UNKNOWN") return "FAILED";
    if (scopedRecoveryStatus === "ACCEPTED") return "ACCEPTANCE_SCOPE_UNKNOWN";
    if (reviewing) return "REVIEWING";
    return "PENDING";
  }

  if (scopedRecoveryStatus === "PENDING") return "PENDING";
  if (scopedRecoveryStatus === "STALE") return "STALE";
  if (scopedRecoveryStatus === "ACCEPTED") return "ACCEPTANCE_SCOPE_UNKNOWN";
  if (scopedRecoveryStatus === "REJECTED") return "REJECTED";
  if (scopedRecoveryStatus === "FAILED" || scopedRecoveryStatus === "INTERRUPTED_UNKNOWN") return "FAILED";
  if (scopedRecoveryStatus === "QUEUED" || scopedRecoveryStatus === "RUNNING") return "GENERATING";
  if (scopedRun?.status === "FAILED" || scopedRun?.status === "INTERRUPTED_UNKNOWN" || scopedRun?.status === "CANCELLED") return "FAILED";
  if (lookupStatus === "loading" || (lookupStatus === "idle" && loading)) return "LOADING";
  if (lookupStatus === "needs_draft") return "NEEDS_DRAFT";
  if (lookupStatus === "failed") return "READ_FAILED";
  return "NONE";
}
