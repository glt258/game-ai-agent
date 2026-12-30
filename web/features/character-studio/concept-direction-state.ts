import type {CharacterDraftProposal, CharacterDraftProposalValidationResponse, CharacterGenerationProposalResponse, CharacterGenerationRequest, ConceptCandidate, SavedCharacterDraftProposalRecord} from "../../lib/api/types";

export interface ConceptDirectionSnapshot {
  generation: CharacterGenerationProposalResponse;
  proposal: CharacterDraftProposal;
  record: SavedCharacterDraftProposalRecord | null;
  validation: CharacterDraftProposalValidationResponse | null;
}

type DirectionSnapshots = Record<string, ConceptDirectionSnapshot>;
export type ConceptDirectionCache = Record<string, DirectionSnapshots>;

export function conceptBatchKey(generation: CharacterGenerationProposalResponse): string {
  const batchId = generation.concept_batch_id ?? generation.request.concept_batch_id;
  if (batchId) return `batch:${batchId}`;
  // Old saved proposals have no batch ID. Mirror the repository's legacy signature.
  const ids = (generation.concept_candidates ?? []).map((item) => item.concept_id).sort();
  return JSON.stringify([generation.request.brief.trim(), ids]);
}

export type ConceptDirectionSwitchTarget =
  | {kind: "memory"; snapshot: ConceptDirectionSnapshot}
  | {kind: "saved_proposal"; proposalId: string}
  | {kind: "generate"};

function cloneDirectionSnapshot(snapshot: ConceptDirectionSnapshot): ConceptDirectionSnapshot {
  // Generation responses are immutable and saved records embed the same response.
  // Clone only the editable proposal so cache reads do not duplicate that payload.
  return {
    generation: snapshot.generation,
    proposal: structuredClone(snapshot.proposal),
    record: snapshot.record,
    validation: snapshot.validation,
  };
}

export function upsertDirectionSnapshot(cache: ConceptDirectionCache, id: string, snapshot: ConceptDirectionSnapshot): ConceptDirectionCache {
  const key = conceptBatchKey(snapshot.generation);
  // Keep only the active batch in memory. Other saved batches reopen by proposal ID.
  return {[key]: {...cache[key], [id]: cloneDirectionSnapshot(snapshot)}};
}

export function getDirectionSnapshot(
  cache: ConceptDirectionCache,
  generation: CharacterGenerationProposalResponse,
  id: string,
): ConceptDirectionSnapshot | null {
  const directions = cache[conceptBatchKey(generation)];
  return directions && Object.hasOwn(directions, id) ? cloneDirectionSnapshot(directions[id]) : null;
}

export function resolveDirectionSwitchTarget(
  cache: ConceptDirectionCache,
  generation: CharacterGenerationProposalResponse,
  siblingProposalIds: Record<string, string> | undefined,
  conceptId: string,
): ConceptDirectionSwitchTarget {
  const snapshot = getDirectionSnapshot(cache, generation, conceptId);
  if (snapshot) return {kind: "memory", snapshot};
  const proposalId = siblingProposalIds?.[conceptId];
  if (typeof proposalId === "string" && proposalId.trim()) return {kind: "saved_proposal", proposalId};
  return {kind: "generate"};
}

export function buildDirectionReexpandRequest(
  generation: CharacterGenerationProposalResponse | null,
  fallbackBrief: string,
  selected: ConceptCandidate,
  candidates: ConceptCandidate[],
): CharacterGenerationRequest {
  const request: CharacterGenerationRequest = generation?.request
    ? structuredClone(generation.request)
    : {brief: fallbackBrief.trim(), hard_constraints: [], soft_preferences: [], forbidden_elements: [], desired_connections: []};
  delete request.request_id;
  delete request.selected_concept_seed;
  if (generation?.concept_batch_id) request.concept_batch_id = generation.concept_batch_id;
  const auditIntent = generation?.audit?.semantic_intent_resolution;
  const intent = auditIntent && typeof auditIntent === "object" && !Array.isArray(auditIntent)
    ? auditIntent as Record<string, unknown>
    : generation?.proposal ? {
      requested_affiliation_id: generation.proposal.faction_id ?? null,
      playable: generation.proposal.playable ?? null,
      rarity: generation.proposal.rarity ?? null,
      legal_age_status: generation.proposal.legal_age_status ?? "unknown",
      gender_requirement: generation.proposal.gender ? {required_value: generation.proposal.gender, forbidden_values: [], remain_unspecified: false} : null,
      combat_role_profile: generation.proposal.combat_role_profile ?? null,
    } : null;
  return {...request, selected_concept_seed: selected, concept_candidates: structuredClone(candidates), ...(request.resolved_intent ? {} : intent ? {resolved_intent: intent} : {})};
}
