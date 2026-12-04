import type {CombatSkillKitGenerationRunV2} from "../../lib/api/types";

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

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function stringSet(values: unknown): Set<string> {
  return new Set(Array.isArray(values) ? values.filter((item): item is string => typeof item === "string") : []);
}

function hasStateProposal(run: CombatSkillKitGenerationRunV2): boolean {
  const proposal = asRecord(run.skill_proposal);
  const finalKit = asRecord(run.final_kit);
  const program = asRecord(proposal?.mechanic_program) ?? asRecord(finalKit?.mechanic_program);
  return [proposal?.states, proposal?.typed_states, program?.states]
    .some((value) => Array.isArray(value) && value.length > 0);
}

function candidateCoverage(run: CombatSkillKitGenerationRunV2) {
  const proposal = asRecord(run.skill_proposal);
  const skills = asRecord(proposal?.skills);
  const design = asRecord(run.integrated_numeric_design);
  const initialProposal = asRecord(asRecord(design?.initial)?.proposal);
  const constellations = Array.isArray(initialProposal?.constellations) ? initialProposal.constellations : [];
  const values = Array.isArray(initialProposal?.values) ? initialProposal.values : [];
  return {
    skillSlots: new Set(Object.keys(skills ?? {})),
    constellationIds: new Set(constellations.flatMap((item) => {
      const id = asRecord(item)?.id;
      return typeof id === "string" ? [id] : [];
    })),
    numericTargetIds: new Set(values.flatMap((item) => {
      const row = asRecord(item);
      const id = row?.target_id ?? row?.authoring_id;
      return typeof id === "string" ? [id] : [];
    })),
    requiresCoreConcept: run.core_proposal !== null && run.core_proposal !== undefined,
    requiresStates: hasStateProposal(run),
  };
}

/** Derive the saved scope from successful server-side acceptance audits. */
export function summarizeV6CandidateAcceptance(
  run: CombatSkillKitGenerationRunV2 | null,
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

  const audits = run.audits.filter((audit) =>
    audit.stage === "v6_candidate_acceptance" && audit.outcome === "SUCCEEDED",
  );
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
    for (const value of stringSet(selection.skill_slots)) skillSlots.add(value);
    for (const value of stringSet(selection.constellation_ids)) constellationIds.add(value);
    for (const value of stringSet(selection.numeric_target_ids)) numericTargetIds.add(value);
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

  if (hasUnknownSelection) {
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
  const hasContent = required.skillSlots.size + required.constellationIds.size + required.numericTargetIds.size > 0
    || required.requiresCoreConcept || required.requiresStates;
  result.status = coversAll && hasContent ? "FULL" : "PARTIAL";
  return result;
}
