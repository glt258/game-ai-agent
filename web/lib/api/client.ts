import type {
  CombatAuthoringDraftListItem,
  CombatDesignerCharacterResponse,
  CombatDesignerRosterResponse,
  CombatDesignGuideResponse,
  CombatDesignFirstDeliverableScope,
  DamageCalculatorCompareRequest,
  DamageCalculatorCompareResponse,
  DamageCalculatorOptionsResponse,
  CombatSkillKitV2,
  CombatSkillKitDraftRecord,
  CombatSkillKitDraftListResponse,
  CombatSkillKitWritebackResponse,
  CombatSkillKitEvaluation,
  CombatSkillKitSimulationResponse,
  CombatSkillKitAiResult,
  CombatSkillSlotV2,
  CombatAuthoringDraftRecord,
  CombatAuthoringDraftSkill,
  CombatAuthoringDraftValue,
  CombatV6CandidateImpact,
  CombatV6CandidateSelection,
  CombatV6TypedTextReview,
  CombatSkillKitStageBRepairWorkspace,
  CombatSkillKitStageCRepairWorkspace,
  ApiError,
  CharacterGenerationRequest,
  CharacterGenerationApiResponse,
  CharacterGenerationProposalResponse,
  CharacterGenerationResponse,
  CharacterDraftProposalValidationRequest,
  CharacterDraftProposalValidationResponse,
  CharacterDraftProposalSaveRequest,
  CharacterDraftProposalUpdateRequest,
  CharacterDraftProposalCanonUpdateRequest,
  CharacterDraftProposalReviewRequest,
  CharacterDraftProposalRejectRequest,
  CharacterEditSuggestionJobRequest,
  SavedCharacterDraftProposalListResponse,
  SavedCharacterDraftProposalRecord,
  SavedCharacterDraftProposalSummary,
  CharacterValidationRequest,
  CharacterValidationResponse,
  CanonEntityDetailResponse,
  CanonEntityListResponse,
  CanonEntityType,
  HealthResponse,
  ReadinessResponse,
  ReferenceCharacterDetailResponse,
  ReferenceCharacterListResponse,
  LiveJobAccepted,
  LiveJobStatusResponse,
  SavedCharacter,
  SavedCharacterListResponse,
  SavedCharacterSaveRequest,
  SavedCharacterSaveResponse,
  LLMProviderConnectionTestRequest,
  LLMProviderConnectionTestResponse,
  LLMProviderName,
  LLMProviderSettingsResponse,
  LLMProviderSettingsUpdate,
  PDFExportRequest,
  PDFExportSourcesResponse,
} from "./types";
import type {
  CombatAuthoringAiFillResult,
  CombatAuthoringDraftCreateResponse,
  CombatAuthoringReviewRepairPreview,
  CombatDesignerFailureIssue,
  CombatDesignerFailureSummary,
  CombatDesignFirstHistoryResponse,
  CombatDesignerGenerationRun,
  CombatDesignerRunStatusEvidence,
  CombatProviderBudgetStatus,
} from "./combat-designer-types";

const API_PREFIX = "/api";

export class ApiClientError extends Error {
  readonly payload: ApiError;
  readonly statusCode: number;
  readonly statusLabel: string;

  constructor(payload: ApiError, statusCode: number, statusLabel?: string) {
    super(payload.error.message);
    this.name = "ApiClientError";
    this.payload = payload;
    this.statusCode = statusCode;
    this.statusLabel = statusLabel ?? (statusCode ? `HTTP ${statusCode}` : "网络错误");
  }
}

export function liveJobError(status: LiveJobStatusResponse, fallbackMessage: string): ApiClientError {
  const error = status.error ?? {
    code: "LIVE_EXECUTION_FAILED",
    message: fallbackMessage,
    stage: "live_execution",
    retryable: true,
    details: {},
    audit: null,
  };
  const statusLabel = error.status_code == null
    ? "任务执行失败"
    : `任务错误状态 ${error.status_code}`;
  return new ApiClientError({error}, 0, statusLabel);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isApiError(value: unknown): value is ApiError {
  if (!isRecord(value) || !isRecord(value.error)) {
    return false;
  }
  const error = value.error;
  const audit = error.audit;
  const validAudit = audit === null
    || (isRecord(audit)
      && (audit.stage === null || typeof audit.stage === "string")
      && Array.isArray(audit.model_invocations));
  return typeof error.code === "string"
    && typeof error.message === "string"
    && (error.stage === null || typeof error.stage === "string")
    && typeof error.retryable === "boolean"
    && isRecord(error.details)
    && validAudit;
}

function annotateReadFailure(
  payload: ApiError,
  requestPath: string,
  statusCode: number,
): ApiError {
  const source = payload.error;
  const hasProviderUncertainty = source.details.provider_call_status === "UNKNOWN"
    || /(?:Provider|本次模型)是否已调用未知/.test(source.message);
  if (!hasProviderUncertainty) return payload;

  const diagnosticReference = typeof source.details.diagnostic_reference === "string"
    ? source.details.diagnostic_reference
    : source.code;
  const safeMessage = source.message
    .replace(/(?:Provider|本次模型)是否已调用未知[^。]*(?:。|$)/g, "")
    .trim();
  const requestContext = `GET ${requestPath} · HTTP ${statusCode} · 诊断编号：${diagnosticReference}`;
  const details = {
    ...source.details,
    provider_call_status: "NOT_APPLICABLE",
    provider_http_status: null,
    attempt_count: null,
    retry_count: null,
    http_method: "GET",
    request_path: requestPath,
    http_status: statusCode,
  };

  return {
    ...payload,
    error: {
      ...source,
      message: `${safeMessage || "读取请求失败。"}（${requestContext}）`,
      details,
    },
  };
}

function isHealthResponse(value: unknown): value is HealthResponse {
  if (!isRecord(value)) {
    return false;
  }
  return (
    value.status === "ok" &&
    typeof value.service === "string" &&
    typeof value.api_version === "string" &&
    typeof value.character_generation_available === "boolean"
  );
}

function isReadinessResponse(value: unknown): value is ReadinessResponse {
  if (!isRecord(value)) return false;
  return (
    (value.status === "ready" || value.status === "not_ready")
    && typeof value.ready === "boolean"
    && typeof value.service_instance_id === "string"
    && typeof value.project_fingerprint === "string"
    && typeof value.database_fingerprint === "string"
    && typeof value.database_configured_path === "string"
    && (typeof value.database_opened_path === "string" || value.database_opened_path === null)
    && (typeof value.database_file_identity === "string" || value.database_file_identity === null)
    && (typeof value.database_schema_version === "number" || value.database_schema_version === null)
    && typeof value.database_readable === "boolean"
    && ["explicit", "environment", "default", "scheduled_snapshot"].includes(String(value.database_source_mode))
    && (typeof value.diagnostic_id === "string" || value.diagnostic_id === null)
  );
}

async function requestReadiness(): Promise<ReadinessResponse> {
  const requestPath = `${API_PREFIX}/system/readiness`;
  let response: Response;
  try {
    response = await fetch(requestPath, {method: "GET", headers: {"Content-Type": "application/json"}});
  } catch {
    throw new ApiClientError(
      {
        error: {
          code: "NETWORK_ERROR",
          message: `无法连接本地 Studio 后端。（GET ${requestPath}）`,
          stage: "network",
          retryable: true,
          details: {http_method: "GET", request_path: requestPath},
          audit: null,
        },
      },
      0,
    );
  }

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  // The readiness route intentionally uses HTTP 503 with its typed response to
  // distinguish a live but unusable backend from a transport failure.
  if (isReadinessResponse(body)) return body;
  if (isApiError(body)) throw new ApiClientError(body, response.status);
  throw new ApiClientError(
    {
      error: {
        code: "READINESS_RESPONSE_INVALID",
        message: response.ok
          ? "Studio 后端就绪检查返回了无法识别的数据。"
          : `Studio 后端就绪检查失败（HTTP ${response.status}）。`,
        stage: "system_readiness",
        retryable: false,
        details: {http_status: response.status},
        audit: null,
      },
    },
    response.status,
  );
}

function isGenerationResponse(value: unknown): value is CharacterGenerationResponse {
  if (!isRecord(value)) {
    return false;
  }
  return (
    value.schema_version === "web-character-generation/0.1" &&
    value.status === "completed" &&
    isRecord(value.draft) &&
    typeof value.draft.draft_id === "string" &&
    isRecord(value.combat) &&
    Array.isArray(value.validators) &&
    Array.isArray(value.pipeline) &&
    isRecord(value.repair) &&
    isRecord(value.audit)
  );
}

function isProposalGenerationResponse(value: unknown): value is CharacterGenerationProposalResponse {
  if (!isRecord(value)
    || value.schema_version !== "web-character-generation-proposal/0.1"
    || (value.concept_batch_id != null && (
      typeof value.concept_batch_id !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(value.concept_batch_id)
    ))
    || (value.status !== "review_required" && value.status !== "rejected")
    || !isRecord(value.proposal)
    || value.proposal.proposal_version !== "character_draft_proposal_v1"
    || !Array.isArray(value.validators)
    || !Array.isArray(value.model_invocations)
    || !Array.isArray(value.pipeline)
    || !isRecord(value.audit)) {
    return false;
  }
  return value.proposal.review_status === "REVIEW_REQUIRED"
    || value.proposal.review_status === "REJECTED";
}

function isCharacterGenerationApiResponse(value: unknown): value is CharacterGenerationApiResponse {
  return isGenerationResponse(value) || isProposalGenerationResponse(value);
}

function isValidationResponse(value: unknown): value is CharacterValidationResponse {
  if (!isRecord(value)) {
    return false;
  }
  return (
    value.schema_version === "web-character-validation/0.1" &&
    (value.status === "passed" || value.status === "failed") &&
    typeof value.request_id === "string" &&
    typeof value.draft_id === "string" &&
    Array.isArray(value.validators) &&
    isRecord(value.canon) &&
    Array.isArray(value.pipeline) &&
    isRecord(value.summary)
  );
}

function isCharacterDraftProposalValidationResponse(
  value: unknown,
): value is CharacterDraftProposalValidationResponse {
  if (!isRecord(value)
    || value.schema_version !== "web-character-draft-proposal-validation/0.1"
    || (value.status !== "REVIEW_REQUIRED" && value.status !== "VALIDATED")
    || !Array.isArray(value.missing_fields)) {
    return false;
  }
  const draftValid = value.draft === null
    || (isRecord(value.draft) && typeof value.draft.draft_id === "string");
  const validationValid = value.validation === null || isValidationResponse(value.validation);
  return draftValid && validationValid;
}

function isSavedCharacterDraftProposalSummary(
  value: unknown,
): value is SavedCharacterDraftProposalSummary {
  return isRecord(value)
    && typeof value.proposal_id === "string"
    && (value.name === null || typeof value.name === "string")
    && (value.review_state === "REVIEW_REQUIRED"
      || value.review_state === "VALIDATED"
      || value.review_state === "REJECTED")
    && (value.canon_status === "NOT_RUN"
      || value.canon_status === "PASSED"
      || value.canon_status === "WARNING"
      || value.canon_status === "FAILED")
    && (value.mode === "NEW_CHARACTER" || value.mode === "EXISTING_CHARACTER_EDIT")
    && (value.target_character_id === null || typeof value.target_character_id === "string")
    && typeof value.revision === "number"
    && typeof value.created_at === "string"
    && typeof value.updated_at === "string";
}

function isCharacterEditFormalUpdate(value: unknown): boolean {
  return isRecord(value)
    && (value.status === "PENDING" || value.status === "APPLIED" || value.status === "FAILED")
    && typeof value.attempt_id === "string"
    && typeof value.source_fingerprint_before === "string"
    && /^[a-f0-9]{64}$/.test(value.source_fingerprint_before)
    && typeof value.patch_digest === "string"
    && /^[a-f0-9]{64}$/.test(value.patch_digest)
    && (value.source_fingerprint_after === null
      || (typeof value.source_fingerprint_after === "string" && /^[a-f0-9]{64}$/.test(value.source_fingerprint_after)))
    && Array.isArray(value.updated_fields)
    && value.updated_fields.every((field) => typeof field === "string")
    && (value.canon_status === "NOT_RUN" || value.canon_status === "PASSED" || value.canon_status === "WARNING")
    && (value.error_code === null || typeof value.error_code === "string")
    && typeof value.updated_at === "string";
}

function isCharacterDraftEditContext(value: unknown): boolean {
  return isRecord(value)
    && typeof value.target_character_id === "string"
    && typeof value.target_name === "string"
    && typeof value.source_fingerprint === "string"
    && /^[a-f0-9]{64}$/.test(value.source_fingerprint)
    && isRecord(value.accepted_changes)
    && isRecord(value.proposal_only_changes)
    && Array.isArray(value.ai_history)
    && Array.isArray(value.revision_history)
    && (value.formal_update === undefined
      || value.formal_update === null
      || isCharacterEditFormalUpdate(value.formal_update));
}

function isSavedCharacterDraftProposalRecord(
  value: unknown,
): value is SavedCharacterDraftProposalRecord {
  const siblingProposals = isRecord(value)
    ? value.sibling_proposals_by_concept_id
    : undefined;
  return isRecord(value)
    && value.schema_version === "web-character-draft-proposal-record/0.1"
    && typeof value.proposal_id === "string"
    && (value.review_state === "REVIEW_REQUIRED"
      || value.review_state === "VALIDATED"
      || value.review_state === "REJECTED")
    && (value.canon_status === "NOT_RUN"
      || value.canon_status === "PASSED"
      || value.canon_status === "WARNING"
      || value.canon_status === "FAILED")
    && typeof value.revision === "number"
    && typeof value.created_at === "string"
    && typeof value.updated_at === "string"
    && (value.generation === null || isProposalGenerationResponse(value.generation))
    && isRecord(value.proposal)
    && value.proposal.proposal_version === "character_draft_proposal_v1"
    && typeof value.proposal.draft_id === "string"
    && (value.proposal.mode === "NEW_CHARACTER" || value.proposal.mode === "EXISTING_CHARACTER_EDIT")
    && (value.proposal.mode === "EXISTING_CHARACTER_EDIT"
      ? value.generation === null && isCharacterDraftEditContext(value.proposal.edit_context)
      : isProposalGenerationResponse(value.generation))
    && (value.validation === null
      || isCharacterDraftProposalValidationResponse(value.validation))
    && (value.published_character_id == null || typeof value.published_character_id === "string")
    && (siblingProposals === undefined
      || (isRecord(siblingProposals)
        && Object.entries(siblingProposals).every(([conceptId, proposalId]) =>
          conceptId.length > 0 && typeof proposalId === "string" && proposalId.length > 0)));
}

function isSavedCharacterDraftProposalList(
  value: unknown,
): value is SavedCharacterDraftProposalListResponse {
  return isRecord(value)
    && value.schema_version === "web-character-draft-proposal-list/0.1"
    && typeof value.total === "number"
    && Array.isArray(value.proposals)
    && value.proposals.every(isSavedCharacterDraftProposalSummary);
}

function isReferenceListResponse(value: unknown): value is ReferenceCharacterListResponse {
  if (!isRecord(value) || value.schema_version !== "web-reference-character-list/0.1" || !Array.isArray(value.characters) || typeof value.total !== "number") {
    return false;
  }
  return value.characters.every((item) => isRecord(item)
    && item.schema_version === "web-reference-character-summary/0.1"
    && typeof item.reference_id === "string"
    && typeof item.display_name === "string"
    && typeof item.game_name === "string"
    && Array.isArray(item.combat_roles)
    && isRecord(item.availability));
}

function isReferenceDetailResponse(value: unknown): value is ReferenceCharacterDetailResponse {
  return isRecord(value)
    && value.schema_version === "web-reference-character/0.1"
    && typeof value.reference_id === "string"
    && isRecord(value.identity)
    && typeof value.identity.canonical_name === "string"
    && isRecord(value.facts)
    && isRecord(value.facts.narrative)
    && Array.isArray(value.abilities)
    && (value.combat_analysis === null || isRecord(value.combat_analysis))
    && Array.isArray(value.sources)
    && isRecord(value.metadata);
}

function isCanonEntityType(value: unknown): value is CanonEntityType {
  return value === "faction" || value === "lore" || value === "character" || value === "project" || value === "case" || value === "incident" || value === "story";
}

function isCanonListResponse(value: unknown): value is CanonEntityListResponse {
  if (!isRecord(value) || value.schema_version !== "web-canon-entity-list/0.1" || !Array.isArray(value.entities) || !Array.isArray(value.entity_types) || typeof value.total !== "number") {
    return false;
  }
  return value.entity_types.every(isCanonEntityType) && value.entities.every((item) => isRecord(item)
    && typeof item.entity_id === "string"
    && isCanonEntityType(item.entity_type)
    && typeof item.name === "string"
    && Array.isArray(item.aliases)
    && Array.isArray(item.tags)
    && typeof item.summary === "string"
    && typeof item.relation_count === "number"
    && (item.playable === undefined || item.playable === null || typeof item.playable === "boolean")
    && (item.rarity === undefined || item.rarity === null || typeof item.rarity === "string")
    && item.visibility === "public");
}

function isCanonDetailResponse(value: unknown): value is CanonEntityDetailResponse {
  return isRecord(value)
    && value.schema_version === "web-canon-entity/0.1"
    && typeof value.entity_id === "string"
    && isCanonEntityType(value.entity_type)
    && typeof value.name === "string"
    && typeof value.source_fingerprint === "string"
    && isRecord(value.sections)
    && (value.sections.character === null
      || (isRecord(value.sections.character) && isRecord(value.sections.character.profile)))
    && Array.isArray(value.relationships)
    && Array.isArray(value.provenance);
}

function isLiveJobAccepted(value: unknown): value is LiveJobAccepted {
  return isRecord(value)
    && value.schema_version === "web-live-job/0.2"
    && typeof value.job_id === "string"
    && (value.kind === "character_generation" || value.kind === "character_edit_suggestion")
    && (value.status === "PENDING" || value.status === "RUNNING" || value.status === "SUCCEEDED" || value.status === "FAILED" || value.status === "CANCELLED")
    && typeof value.provider === "string"
    && typeof value.model === "string"
    && typeof value.poll_after_ms === "number";
}

function isApiErrorBody(value: unknown): value is ApiError["error"] {
  return isRecord(value)
    && typeof value.code === "string"
    && typeof value.message === "string"
    && typeof value.retryable === "boolean"
    && isRecord(value.details);
}

function isLiveJobStatusResponse(value: unknown): value is LiveJobStatusResponse {
  if (!isRecord(value)
    || value.schema_version !== "web-live-job/0.2"
    || typeof value.job_id !== "string"
    || (value.kind !== "character_generation" && value.kind !== "character_edit_suggestion")
    || (value.status !== "PENDING" && value.status !== "RUNNING" && value.status !== "SUCCEEDED" && value.status !== "FAILED" && value.status !== "CANCELLED")
    || typeof value.provider !== "string"
    || typeof value.model !== "string"
    || typeof value.elapsed_ms !== "number"
    || (value.current_phase !== undefined && value.current_phase !== null && typeof value.current_phase !== "string")
    || (value.failed_stage !== undefined && value.failed_stage !== null && typeof value.failed_stage !== "string")
    || (value.resume_available !== undefined && typeof value.resume_available !== "boolean")
    || (value.resume_stage !== undefined && value.resume_stage !== null && typeof value.resume_stage !== "string")
    || (value.error !== null && !isApiErrorBody(value.error))) {
    return false;
  }
  if (value.result === null) {
    return value.status !== "SUCCEEDED";
  }
  return value.kind === "character_generation"
    ? isCharacterGenerationApiResponse(value.result)
    : isSavedCharacterDraftProposalRecord(value.result);
}

function isCombatKit(value: unknown): value is CombatSkillKitV2 {
  if (!isRecord(value) || !isRecord(value.skills)) return false;
  const skills = value.skills;
  return value.schema_version === "combat-skillkit/2.0"
    && typeof value.character_id === "string"
    && (typeof value.display_name === "string" || value.display_name === null)
    && isRecord(value.combat_identity)
    && ["basic_attack", "passive", "e", "q", "support", "r"].every((slot) => isRecord(skills[slot]))
    && Array.isArray(value.constellations)
    && isRecord(value.validation_metadata)
    && (!Object.hasOwn(value, "authoring_design")
      || value.authoring_design === null
      || isCombatKitAuthoringDesign(value.authoring_design));
}

function isCombatKitAuthoringDesign(value: unknown): boolean {
  return isRecord(value)
    && value.schema_version === "combat-skillkit-authoring-design/1.0"
    && typeof value.design_id === "string"
    && typeof value.project_id === "string"
    && value.status === "CANON_FINALIZED"
    && typeof value.source_authoring_draft_id === "string"
    && typeof value.source_authoring_revision === "number"
    && typeof value.content_version === "number"
    && typeof value.content_digest === "string"
    && typeof value.finalized_at === "string"
    && (value.r_status === "DEFINED" || value.r_status === "NO_SKILL")
    && (value.runtime_validation_status === "NOT_RUN" || value.runtime_validation_status === "GAPS_UNVERIFIED")
    && typeof value.mechanism_gap === "boolean"
    && Array.isArray(value.mechanism_notes)
    && isRecord(value.skill_ids)
    && isRecord(value.authoring_snapshot);
}

function isCombatDesignerCharacter(value: unknown): value is CombatDesignerCharacterResponse {
  return isRecord(value)
    && value.schema_version === "combat-designer-character/2.0"
    && typeof value.character_id === "string"
    && typeof value.source_fingerprint === "string"
    && isCombatKit(value.kit)
    && isRecord(value.character_context)
    && (!Object.hasOwn(value, "creative_context_status")
      || isCharacterCreativeContextStatus(value.creative_context_status));
}

function isCharacterCreativeContextStatus(value: unknown): boolean {
  return isRecord(value)
    && value.schema_version === "combat-character-context-status/1.0"
    && typeof value.character_id === "string"
    && typeof value.character_profile_version === "string"
    && typeof value.registry_version === "string"
    && Array.isArray(value.structured_sections)
    && Array.isArray(value.omitted_sections)
    && Array.isArray(value.truncated_sections)
    && Array.isArray(value.available_domains)
    && Array.isArray(value.missing_domains)
    && isRecord(value.private_profile_document)
    && typeof value.private_profile_document.status === "string"
    && (typeof value.private_profile_document.character_id === "string" || value.private_profile_document.character_id === null)
    && typeof value.private_profile_document.available === "boolean"
    && typeof value.private_profile_document.source_kind === "string"
    && typeof value.private_profile_document.source_label === "string"
    && typeof value.private_profile_document.authority === "string"
    && (typeof value.private_profile_document.source_version === "string" || value.private_profile_document.source_version === null)
    && (typeof value.private_profile_document.section_fingerprint === "string" || value.private_profile_document.section_fingerprint === null)
    && (typeof value.private_profile_document.match_method === "string" || value.private_profile_document.match_method === null)
    && typeof value.private_profile_document.excerpt_bytes === "number"
    && typeof value.private_profile_document.truncated === "boolean"
    && typeof value.private_profile_document.omitted_unit_count === "number";
}

function isCombatDesignerRoster(value: unknown): value is CombatDesignerRosterResponse {
  return isRecord(value)
    && value.schema_version === "combat-designer-roster/2.0"
    && Array.isArray(value.characters)
    && value.characters.every((item) => isRecord(item) && typeof item.character_id === "string" && typeof item.display_name === "string");
}

function isCombatDesignGuide(value: unknown): value is CombatDesignGuideResponse {
  if (!isRecord(value) || value.schema_version !== "web-combat-design-guide/0.1") return false;
  const summary = value.reaction_summary;
  return typeof value.catalog_schema_version === "string"
    && isRecord(summary)
    && typeof summary.confirmed_rule_count === "number"
    && typeof summary.experiment_record_count === "number"
    && typeof summary.proposal_status === "string"
    && typeof summary.experiment_status === "string"
    && typeof summary.approval_status === "string"
    && typeof summary.common_trigger_condition === "string"
    && typeof summary.formal_numeric_status === "string"
    && Array.isArray(value.attributes)
    && value.attributes.every((item) => isRecord(item)
      && typeof item.id === "string"
      && typeof item.name === "string"
      && typeof item.design_status === "string")
    && Array.isArray(value.professions)
    && value.professions.every((item) => isRecord(item)
      && typeof item.id === "string"
      && typeof item.name === "string"
      && typeof item.design_status === "string"
      && Array.isArray(item.core_action_verbs)
      && Array.isArray(item.design_limits))
    && Array.isArray(value.reactions)
    && value.reactions.every((item) => isRecord(item)
      && typeof item.id === "string"
      && typeof item.name === "string"
      && Array.isArray(item.elements)
      && item.elements.length === 2
      && item.elements.every((element) => typeof element === "string")
      && typeof item.design_status === "string"
      && (item.proposal === null
        || (isRecord(item.proposal)
          && typeof item.proposal.name === "string"
          && typeof item.proposal.design_direction === "string"
          && typeof item.proposal.consumption === "string"
          && typeof item.proposal.candidate_effect === "string"
          && typeof item.proposal.boundaries === "string")));
}

function isDamageCalculatorOptions(value: unknown): value is DamageCalculatorOptionsResponse {
  return isRecord(value)
    && value.schema_version === "web-damage-calculator-options/1.0"
    && value.calculation_status === "EXPERIMENTAL_SIMULATION"
    && value.formula_status === "EXPERIMENTAL_CANDIDATE"
    && typeof value.formula_source === "string"
    && Array.isArray(value.formulas)
    && value.formulas.every((item) => isRecord(item)
      && typeof item.id === "string" && typeof item.name === "string")
    && Array.isArray(value.defense_models)
    && value.defense_models.every((item) => isRecord(item)
      && typeof item.id === "string" && typeof item.name === "string")
    && Array.isArray(value.damage_kinds)
    && value.damage_kinds.every((item) => isRecord(item)
      && typeof item.id === "string"
      && typeof item.name === "string"
      && typeof item.critical_allowed === "boolean"
      && typeof item.uses_defense === "boolean"
      && typeof item.uses_resistance === "boolean")
    && Array.isArray(value.attributes)
    && value.attributes.every((item) => isRecord(item)
      && typeof item.id === "string" && typeof item.name === "string")
    && Array.isArray(value.confirmed_skill_values)
    && value.confirmed_skill_values.every((item) => isRecord(item)
      && typeof item.character_id === "string"
      && typeof item.character_name === "string"
      && typeof item.skill_slot === "string"
      && typeof item.skill_name === "string"
      && typeof item.parameter_id === "string"
      && typeof item.parameter_label === "string"
      && typeof item.value === "number"
      && Array.isArray(item.level_values)
      && item.level_values.every((level) => typeof level === "number")
      && item.unit === "%ATK"
      && item.design_status === "CANON_FINALIZED"
      && (typeof item.runtime_validation_status === "string" || item.runtime_validation_status === null));
}

function isDamageCalculatorCompareResponse(
  value: unknown,
): value is DamageCalculatorCompareResponse {
  const isScenario = (item: unknown) => isRecord(item)
    && typeof item.non_critical_damage === "number"
    && typeof item.critical_damage === "number"
    && typeof item.expected_damage === "number"
    && isRecord(item.stages);
  return isRecord(value)
    && value.schema_version === "web-damage-calculator-result/1.0"
    && value.calculation_status === "EXPERIMENTAL_SIMULATION"
    && typeof value.formula_id === "string"
    && typeof value.defense_model_id === "string"
    && isScenario(value.scenario_a)
    && isScenario(value.scenario_b)
    && typeof value.expected_damage_difference === "number"
    && (typeof value.expected_damage_change_percent === "number"
      || value.expected_damage_change_percent === null);
}

function isCombatSkillKitDraft(value: unknown): value is CombatSkillKitDraftRecord {
  return isRecord(value)
    && value.schema_version === "combat-skillkit-draft-record/2.0"
    && typeof value.draft_id === "string"
    && typeof value.character_id === "string"
    && typeof value.revision === "number"
    && isCombatKit(value.kit)
    && (value.review === null || isRecord(value.review));
}

function isCombatAuthoringDraftCreateResponse(value: unknown): value is CombatAuthoringDraftCreateResponse {
  return isRecord(value)
    && typeof value.draft_id === "string"
    && typeof value.character_id === "string"
    && typeof value.revision === "number"
    && typeof value.created_at === "string"
    && typeof value.updated_at === "string"
    && (typeof value.run_id === "string" || value.run_id === null)
    && isRecord(value.draft);
}

function isCombatAuthoringDraftSkill(value: unknown): value is CombatAuthoringDraftSkill {
  return isRecord(value)
    && typeof value.name === "string"
    && typeof value.description === "string"
    && typeof value.trigger === "string"
    && Array.isArray(value.actions)
    && value.actions.every((action) => typeof action === "string")
    && (value.required_numeric_fields === undefined
      || (Array.isArray(value.required_numeric_fields)
        && value.required_numeric_fields.every((field) => typeof field === "string")))
    && (value.typed_mechanic === undefined || value.typed_mechanic === null || isRecord(value.typed_mechanic))
    && (value.mechanic_binding_fingerprint === undefined
      || value.mechanic_binding_fingerprint === null
      || typeof value.mechanic_binding_fingerprint === "string");
}

function isCombatDesignFirstPlan(value: unknown): boolean {
  return isRecord(value)
    && typeof value.schema_version === "string"
    && typeof value.source_run_id === "string"
    && typeof value.source_fingerprint === "string"
    && typeof value.original_markdown === "string"
    && typeof value.reviewed_markdown === "string"
    && typeof value.saved_at === "string"
    && value.engineering_status === "NOT_ENGINEERED"
    && (value.draft_revision === undefined || value.draft_revision === null || typeof value.draft_revision === "number");
}

function isCombatAuthoringDraftValue(value: unknown): value is CombatAuthoringDraftValue {
  if (!isRecord(value)
    || typeof value.schema_version !== "string"
    || typeof value.run_id !== "string"
    || !(value.source_artifact_id === null || typeof value.source_artifact_id === "string")
    || typeof value.character_name !== "string"
    || !isRecord(value.combat_identity)
    || !(value.core_concept === null || isRecord(value.core_concept))
    || !isRecord(value.skills)
    || !Object.values(value.skills).every(isCombatAuthoringDraftSkill)
    || !Array.isArray(value.mechanism_notes)
    || !value.mechanism_notes.every((note) => typeof note === "string")
    || !Array.isArray(value.states)
    || !value.states.every((state) => typeof state === "string")
    || typeof value.mechanism_gap !== "boolean"
    || typeof value.r_status !== "string"
    || !(value.numeric === null
      || (isRecord(value.numeric)
        && typeof value.numeric.schema_version === "string"
        && Array.isArray(value.numeric.values)
        && value.numeric.values.every((item) => isRecord(item)
          && typeof item.authoring_id === "string"
          && typeof item.label === "string"
          && typeof item.value === "string"
          && typeof item.unit === "string"
          && (item.level_12 === null || typeof item.level_12 === "string")
          && (item.level_15 === null || typeof item.level_15 === "string")
          && Array.isArray(item.level_values)
          && item.level_values.every((level) => typeof level === "string"))
        && Array.isArray(value.numeric.constellations)
        && value.numeric.constellations.every((item) => isRecord(item)
          && typeof item.id === "string"
          && typeof item.name === "string"
          && typeof item.effect === "string")
        && Array.isArray(value.numeric.rotations)
        && value.numeric.rotations.every((rotation) => typeof rotation === "string")))
    || !(value.stage_c_proposal === null || isRecord(value.stage_c_proposal))
    || !(value.standard_growth_curve === null || isRecord(value.standard_growth_curve))
    || !isRecord(value.skill_growth_curves)
    || !Object.values(value.skill_growth_curves).every((curve) => isRecord(curve)
      && Object.values(curve).every((levels) => Array.isArray(levels)
        && levels.every((level) => typeof level === "string")))
    || (value.design_first_plan !== undefined
      && value.design_first_plan !== null && !isCombatDesignFirstPlan(value.design_first_plan))
    || (value.design_first_plan_history !== undefined
      && (!Array.isArray(value.design_first_plan_history)
        || !value.design_first_plan_history.every(isCombatDesignFirstPlan)))
    || (value.display_name !== undefined && typeof value.display_name !== "string")
    || (value.creative_brief !== undefined && typeof value.creative_brief !== "string")
    || (value.finalization !== undefined && value.finalization !== null && !isRecord(value.finalization))) return false;
  return true;
}

export function isCombatAuthoringReviewRepairPreview(value: unknown): value is CombatAuthoringReviewRepairPreview {
  const issue = (item: unknown) => isRecord(item)
    && typeof item.field_path === "string" && typeof item.rule_code === "string" && typeof item.message === "string";
  const fieldError = (field: unknown) => {
    if (!isRecord(field)) return false;
    const textFields = ["field_path", "message", "reason", "type"];
    return textFields.every((key) => field[key] === undefined || typeof field[key] === "string")
      && (field.loc === undefined || (Array.isArray(field.loc)
        && field.loc.every((part) => typeof part === "string" || typeof part === "number")));
  };
  const sourceError = (source: unknown) => isRecord(source) && typeof source.source_id === "string"
    && Array.isArray(source.field_errors) && source.field_errors.every(fieldError);
  return isRecord(value)
    && value.schema_version === "combat-authoring-review-repair/1.0"
    && typeof value.repair_id === "string" && typeof value.draft_id === "string"
    && (value.issue_scope == null || (isRecord(value.issue_scope)
      && typeof value.issue_scope.field_path === "string" && typeof value.issue_scope.rule_code === "string"))
    && Number.isInteger(value.expected_revision) && Number.isInteger(value.max_steps)
    && typeof value.status === "string"
    && ["READY", "RUNNING", "COMPLETED", "STOPPED", "STALE", "APPLIED", "DISCARDED"].includes(value.status)
    && Array.isArray(value.steps) && value.steps.every((step) => isRecord(step)
      && typeof step.kind === "string" && typeof step.status === "string" && typeof step.summary === "string"
      && Array.isArray(step.changes) && step.changes.every((entry) => typeof entry === "string")
      && (step.message === undefined || typeof step.message === "string")
      && (step.reason_code === undefined || typeof step.reason_code === "string")
      && (step.source_errors === undefined || (Array.isArray(step.source_errors) && step.source_errors.every(sourceError))))
    && Array.isArray(value.remaining_issues) && value.remaining_issues.every(issue)
    && Array.isArray(value.runtime_gaps) && value.runtime_gaps.every(issue)
    && isRecord(value.unchanged) && Number.isInteger(value.unchanged.skills)
    && Number.isInteger(value.unchanged.values) && Number.isInteger(value.unchanged.constellations)
    && typeof value.can_apply === "boolean"
    && (value.stop_reason === null || typeof value.stop_reason === "string");
}

function isCombatAuthoringDraftRecord(value: unknown): value is CombatAuthoringDraftRecord {
  if (!isRecord(value) || !isRecord(value.validation)) return false;
  return typeof value.draft_id === "string"
    && typeof value.character_id === "string"
    && typeof value.source_fingerprint === "string"
    && typeof value.revision === "number"
    && typeof value.updated_at === "string"
    && (typeof value.run_id === "string" || value.run_id === null)
    && (value.draft_status === "PARTIAL_DRAFT" || value.draft_status === "COMPLETE_DRAFT")
    && (value.product_status === "NEEDS_AI_COMPLETION" || value.product_status === "COMPLETE_DRAFT")
    && typeof value.mechanism_status === "string"
    && Array.isArray(value.missing_slots)
    && value.missing_slots.every((slot) => typeof slot === "string")
    && isCombatAuthoringDraftValue(value.draft)
    && value.validation.contract === "combat_authoring_draft_v1"
    && (value.validation.status === "PASSED" || value.validation.status === "INCOMPLETE")
    && typeof value.validation.revision === "number"
    && Array.isArray(value.validation.issues)
    && value.validation.issues.every((issue) => isRecord(issue)
      && typeof issue.field_path === "string"
      && typeof issue.rule_code === "string"
      && typeof issue.message === "string");
}

function isCombatV6TypedTextReview(value: unknown): value is CombatV6TypedTextReview {
  return isRecord(value)
    && typeof value.run_id === "string"
    && typeof value.proposal_id === "string"
    && typeof value.proposal_content_fingerprint === "string"
    && typeof value.draft_id === "string"
    && typeof value.draft_revision === "number"
    && typeof value.source_fingerprint === "string"
    && typeof value.target_skill_id === "string"
    && (value.status === "PENDING"
      || value.status === "MAPPED"
      || value.status === "PRESENTATION_ONLY"
      || value.status === "UNVERIFIED"
      || value.status === "UNSUPPORTED")
    && Array.isArray(value.typed_mappings)
    && value.typed_mappings.every((mapping) => isRecord(mapping)
      && typeof mapping.claim === "string"
      && Array.isArray(mapping.typed_paths)
      && mapping.typed_paths.every((path) => typeof path === "string")
      && typeof mapping.evidence === "string")
    && typeof value.rationale === "string"
    && (value.reviewed_at === null || typeof value.reviewed_at === "string")
    && (value.binding_status === undefined || ["CURRENT", "STALE", "APPLIED"].includes(String(value.binding_status)));
}

function isCombatSkillSlot(value: unknown): value is CombatSkillSlotV2 {
  return value === "basic_attack" || value === "passive" || value === "e"
    || value === "q" || value === "support" || value === "r";
}

function isCombatAuthoringSkillProposal(
  value: unknown,
): value is NonNullable<CombatDesignerGenerationRun["authoring_skill_proposals"]>[number] {
  if (!isRecord(value)
    || typeof value.attempt_id !== "string"
    || !isCombatSkillSlot(value.slot)
    || typeof value.expected_revision !== "number"
    || !isCombatAuthoringDraftSkill(value.skill)
    || (Object.hasOwn(value, "draft_id") && typeof value.draft_id !== "string")
    || (Object.hasOwn(value, "current_draft_revision")
      && value.current_draft_revision !== null && typeof value.current_draft_revision !== "number")
    || (Object.hasOwn(value, "before")
      && value.before !== null && !isCombatAuthoringDraftSkill(value.before))
    || (Object.hasOwn(value, "scope_conflicts")
      && (!Array.isArray(value.scope_conflicts) || !value.scope_conflicts.every(isCombatSkillRevisionScopeConflict)))
    || (Object.hasOwn(value, "typed_text_review") && !isCombatV6TypedTextReview(value.typed_text_review))) return false;

  const typedSource = value.typed_source_mechanics;
    return (!Object.hasOwn(value, "compatibility_status")
      || value.compatibility_status === "CURRENT" || value.compatibility_status === "STALE")
      && (!Object.hasOwn(value, "status")
        || value.status === "REVIEW_REQUIRED" || value.status === "STALE")
    && (!Object.hasOwn(value, "typed_source_mechanics")
    || (isRecord(typedSource)
      && (!Object.hasOwn(typedSource, "reactive_damage")
        || (Array.isArray(typedSource.reactive_damage) && typedSource.reactive_damage.every(isRecord)))));
}

function isCombatSkillRevisionScopeConflict(value: unknown): boolean {
  return isRecord(value)
    && value.code === "SINGLE_SKILL_SHARED_DEPENDENCY_CHANGED"
    && (value.namespace === "resource" || value.namespace === "state")
    && typeof value.reference_id === "string"
    && typeof value.reference_label === "string"
    && isCombatSkillSlot(value.target_slot)
    && Array.isArray(value.dependent_skill_slots)
    && value.dependent_skill_slots.every(isCombatSkillSlot)
    && Array.isArray(value.target_actions_before)
    && value.target_actions_before.every((item) => isRecord(item) && typeof item.kind === "string" && typeof item.field_path === "string")
    && Array.isArray(value.target_actions_after)
    && value.target_actions_after.every((item) => isRecord(item) && typeof item.kind === "string" && typeof item.field_path === "string")
    && typeof value.message === "string";
}

function isCombatAuthoringDraftListItem(value: unknown): value is CombatAuthoringDraftListItem {
  return isRecord(value)
    && value.schema_version === "combat-authoring-draft-list-item/1.0"
    && typeof value.draft_id === "string"
    && typeof value.character_id === "string"
    && (value.source_fingerprint === undefined || typeof value.source_fingerprint === "string")
    && typeof value.revision === "number"
    && typeof value.created_at === "string"
    && typeof value.updated_at === "string"
    && (typeof value.run_id === "string" || value.run_id === null)
    && typeof value.character_name === "string"
    && (value.r_status === "DEFINED" || value.r_status === "NO_SKILL" || value.r_status === "UNKNOWN")
    && (value.creative_status === undefined || value.creative_status === "DRAFT" || value.creative_status === "FINALIZED")
    && (value.design_content_status === undefined
      || value.design_content_status === "EMPTY"
      || value.design_content_status === "STRUCTURED"
      || value.design_content_status === "PLAN_SAVED")
    && (value.display_name === undefined || typeof value.display_name === "string")
    && isRecord(value.skill_names)
    && Object.values(value.skill_names).every((name) => typeof name === "string");
}

function isCombatSkillKitEvaluation(value: unknown): value is CombatSkillKitEvaluation {
  return isRecord(value)
    && value.schema_version === "combat-skillkit-evaluation/2.0"
    && (value.status === "PASS" || value.status === "REVIEW_REQUIRED")
    && Array.isArray(value.findings)
    && value.findings.every((item) => isRecord(item) && typeof item.code === "string" && typeof item.field_path === "string");
}

function isCombatSkillKitSimulation(value: unknown): value is CombatSkillKitSimulationResponse {
  return isRecord(value)
    && value.schema_version === "combat-skillkit-simulation/2.0"
    && (value.status === "COMPLETED" || value.status === "COMPLETED_WITH_REJECTIONS" || value.status === "COMPLETED_WITH_SCENARIO_INPUTS")
    && Array.isArray(value.events)
    && isRecord(value.support_meter);
}

function isCombatSkillKitAiResult(value: unknown): value is CombatSkillKitAiResult {
  return isRecord(value)
    && value.schema_version === "combat-skillkit-ai-result/2.0"
    && isCombatKit(value.kit)
    && value.review_state === "REVIEW_REQUIRED"
    && isRecord(value.provider_audit);
}

function isIntegratedNumericDesign(value: unknown): boolean {
  if (!isRecord(value) || value.schema_version !== "integrated_skill_numeric_design/1")
    return false;
  const isStageProposal = (stageValue: unknown, stage: "stage_b" | "stage_c") => {
    if (!isRecord(stageValue) || stageValue.source_stage !== stage || !isRecord(stageValue.proposal))
      return false;
    return Array.isArray(stageValue.proposal.values)
      && stageValue.proposal.values.every((entry) => isRecord(entry)
        && typeof entry.authoring_id === "string"
        && (entry.target_id === null || typeof entry.target_id === "string")
        && typeof entry.label === "string"
        && (typeof entry.value === "string" || typeof entry.value === "number")
        && typeof entry.unit === "string")
      && Array.isArray(stageValue.proposal.constellations)
      && stageValue.proposal.constellations.every((item) => isRecord(item)
        && typeof item.id === "string"
        && typeof item.name === "string"
        && typeof item.effect === "string")
      && isRecord(stageValue.proposal.design_basis);
  };
  return (value.status === "INITIAL_DESIGN_READY" || value.status === "CALIBRATED")
    && isStageProposal(value.initial, "stage_b")
    && (value.calibrated === null || isStageProposal(value.calibrated, "stage_c"))
    && Array.isArray(value.calibration_changes)
    && value.calibration_changes.every((change) => isRecord(change)
      && typeof change.target_id === "string"
      && (typeof change.before === "string" || typeof change.before === "number")
      && (typeof change.after === "string" || typeof change.after === "number")
      && typeof change.reason === "string"
      && typeof change.affected_design === "string"
      && change.mechanism_impact === "NONE")
    && Array.isArray(value.mechanism_adjustment_suggestions)
    && value.mechanism_adjustment_suggestions.every((item) => typeof item === "string")
    && isRecord(value.fingerprints)
    && Object.values(value.fingerprints).every((item) => typeof item === "string");
}

function isCombatGenerationStatus(
  value: unknown,
): value is CombatDesignerGenerationRun["status"] {
  return value === "QUEUED"
    || value === "RUNNING"
    || value === "FAILED"
    || value === "CANCELLED"
    || value === "SUCCEEDED"
    || value === "INTERRUPTED_UNKNOWN";
}

function isCombatDesignerRunStatusEvidence(value: unknown): value is CombatDesignerRunStatusEvidence {
  if (!isRecord(value)) return false;
  const terminal = value.terminal_failure_diagnostic;
  const terminalDiagnosticValid = terminal === undefined
    || (isRecord(terminal)
      && typeof terminal.diagnostic_reference === "string"
      && typeof terminal.terminal_write_attempt_id === "string"
      && (typeof terminal.provider_attempt_id === "string" || terminal.provider_attempt_id === null)
      && typeof terminal.stage === "string"
      && typeof terminal.reason_code === "string"
      && (terminal.persisted_status === "QUEUED" || terminal.persisted_status === "RUNNING")
      && typeof terminal.persisted_revision === "number"
      && (typeof terminal.terminal_write_exception_type === "string" || terminal.terminal_write_exception_type === null)
      && terminal.terminal_state_persisted === false
      && terminal.terminalization_outcome === "TERMINAL_WRITE_FAILED");

  return value.schema_version === "combat-generation-status-evidence/1"
    && typeof value.run_id === "string"
    && (value.source === "DATABASE" || value.source === "TERMINAL_WRITE_DIAGNOSTIC")
    && (value.confidence === "AUTHORITATIVE" || value.confidence === "PERSISTED_ONLY"
      || value.confidence === "VERIFIED" || value.confidence === "UNCONFIRMED")
    && ["MISSING", "UNREADABLE", "INVALID", "STALE", "MATCHED", "SUPERSEDED_BY_DATABASE_TERMINAL"]
      .includes(String(value.diagnostic_status))
    && isCombatGenerationStatus(value.persisted_status)
    && isCombatGenerationStatus(value.effective_status)
    && typeof value.persisted_revision === "number"
    && typeof value.database_updated_at === "string"
    && typeof value.database_terminal_state_exists === "boolean"
    && typeof value.terminal_state_persisted === "boolean"
    && terminalDiagnosticValid;
}

function isCombatDesignerFailureIssue(value: unknown): value is CombatDesignerFailureIssue {
  return isRecord(value)
    && (value.source === "INITIAL_RESPONSE" || value.source === "AUTO_REPAIR")
    && typeof value.field_path === "string"
    && typeof value.label === "string"
    && typeof value.rule_code === "string"
    && typeof value.error_type === "string"
    && typeof value.reason === "string"
    && (typeof value.expected_type === "string" || value.expected_type === null)
    && (typeof value.actual_type === "string" || value.actual_type === null);
}

function isCombatDesignerFailureSummary(value: unknown): value is CombatDesignerFailureSummary {
  if (!isRecord(value)) return false;
  const repair = value.repair;
  const impact = value.impact;
  const nextAction = value.next_action;
  const providerUsage = value.provider_usage;
  const diagnostics = value.diagnostics;
  const validProviderUsage = (usage: unknown): boolean => isRecord(usage)
    && (typeof usage.calls === "number" || usage.calls === null)
    && (typeof usage.transport_attempts === "number" || usage.transport_attempts === null)
    && (typeof usage.transport_retries === "number" || usage.transport_retries === null)
    && (typeof usage.input_tokens === "number" || usage.input_tokens === null)
    && (typeof usage.output_tokens === "number" || usage.output_tokens === null)
    && (typeof usage.total_tokens === "number" || usage.total_tokens === null)
    && typeof usage.usage_complete === "boolean";

  return value.schema_version === "combat-generation-failure-summary/1"
    && (value.status === "FAILED" || value.status === "INTERRUPTED_UNKNOWN")
    && ["TERMINAL_STATUS_UNKNOWN", "CAS_CONFLICT", "DATABASE_WRITE_FAILED", "PROVIDER_TIMEOUT",
      "PROVIDER_RATE_LIMITED", "PROVIDER_UNAVAILABLE", "PROVIDER_NETWORK_FAILURE",
      "PROVIDER_AUTHENTICATION_FAILED", "PROVIDER_CONTEXT_LIMIT", "PROVIDER_REFUSAL",
      "PROVIDER_CONFIGURATION_INVALID", "PROVIDER_REQUEST_FAILED", "PROVIDER_HTTP_ERROR", "PROVIDER_ERROR",
      "OUTPUT_TRUNCATED", "NUMERIC_CALIBRATION_FAILED", "MECHANISM_CONTRACT_INVALID",
      "OUTPUT_SCHEMA_INVALID", "CANON_VALIDATION_FAILED", "DESIGN_STAGE_FAILED", "UNKNOWN"]
      .includes(String(value.category))
    && typeof value.title === "string"
    && typeof value.stage === "string"
    && typeof value.stage_label === "string"
    && typeof value.reason === "string"
    && typeof value.progress_text === "string"
    && Array.isArray(value.affected_fields)
    && value.affected_fields.every(isCombatDesignerFailureIssue)
    && isRecord(repair)
    && ["SUCCEEDED", "FAILED", "NOT_ATTEMPTED", "SKIPPED", "UNKNOWN"].includes(String(repair.status))
    && (typeof repair.attempts === "number" || repair.attempts === null)
    && Array.isArray(repair.remaining_issues)
    && repair.remaining_issues.every(isCombatDesignerFailureIssue)
    && typeof repair.text === "string"
    && isRecord(impact)
    && ["SKILL_CANDIDATE_AVAILABLE", "NUMERIC_CANDIDATE_AVAILABLE", "CORE_CONCEPT_ONLY", "NO_CANDIDATE"]
      .includes(String(impact.candidate_status))
    && ["NOT_WRITTEN", "ACCEPTANCE_RECORDED", "UNKNOWN"].includes(String(impact.draft_write_status))
    && (typeof impact.draft_id === "string" || impact.draft_id === null)
    && (typeof impact.draft_revision === "number" || impact.draft_revision === null)
    && ["NOT_PUBLISHED", "UNKNOWN"].includes(String(impact.canon_write_status))
    && (typeof impact.last_successful_stage === "string" || impact.last_successful_stage === null)
    && (typeof impact.last_successful_stage_label === "string" || impact.last_successful_stage_label === null)
    && Array.isArray(impact.not_started_stages)
    && impact.not_started_stages.every((item) => typeof item === "string")
    && typeof impact.text === "string"
    && isRecord(nextAction)
    && ["CHECK_STATUS", "CHECK_PROVIDER_STATUS", "EXPLICIT_RESUME", "CHECK_CURRENT_DRAFT",
      "CHECK_PERSISTENCE_STATE", "REVIEW_BEFORE_NEW_RUN", "OFFLINE_REPLAY"].includes(String(nextAction.kind))
    && typeof nextAction.text === "string"
    && typeof nextAction.provider_call_may_occur === "boolean"
    && validProviderUsage(providerUsage)
    && isRecord(diagnostics)
    && typeof diagnostics.run_id === "string"
    && typeof diagnostics.provider === "string"
    && typeof diagnostics.model === "string"
    && typeof diagnostics.stage === "string"
    && (typeof diagnostics.error_code === "string" || diagnostics.error_code === null)
    && (typeof diagnostics.reason_code === "string" || diagnostics.reason_code === null)
    && (typeof diagnostics.response_contract === "string" || diagnostics.response_contract === null)
    && (typeof diagnostics.provider_http_status === "number" || diagnostics.provider_http_status === null)
    && (typeof diagnostics.provider_call_status === "string" || diagnostics.provider_call_status === null)
    && (typeof diagnostics.diagnostic_reference === "string" || diagnostics.diagnostic_reference === null)
    && Array.isArray(diagnostics.field_errors)
    && diagnostics.field_errors.every(isCombatDesignerFailureIssue)
    && Array.isArray(diagnostics.repair_field_errors)
    && diagnostics.repair_field_errors.every(isCombatDesignerFailureIssue)
    && isRecord(diagnostics.status_evidence)
    && validProviderUsage(diagnostics.provider_usage)
    && (typeof diagnostics.artifact_status === "string" || diagnostics.artifact_status === null)
    && typeof value.copy_text === "string";
}

function isCombatSkillKitGenerationRun(value: unknown): value is CombatDesignerGenerationRun {
  return isRecord(value)
    && value.schema_version === "combat-skillkit-generation-run/2.0"
    && (value.reusable_skills === undefined || (isRecord(value.reusable_skills)
      && typeof value.reusable_skills.run_id === "string" && typeof value.reusable_skills.concept_name === "string"
      && Number.isInteger(value.reusable_skills.revision) && Number.isInteger(value.revision)))
    && (value.pipeline_version === 1 || value.pipeline_version === 2 || value.pipeline_version === 3 || value.pipeline_version === 4 || value.pipeline_version === 5 || value.pipeline_version === 6)
    && (!Object.hasOwn(value, "generation_contract") || value.generation_contract === null || value.generation_contract === "combat_designer_v6_unified")
    && (!Object.hasOwn(value, "generation_mode") || value.generation_mode === null || value.generation_mode === "runtime" || value.generation_mode === "design_first" || value.generation_mode === "authoring_direct")
    && (value.deliverable_scope === undefined || (value.generation_mode === "design_first"
      && ["SKILLS_ONLY", "SKILLS_AND_CONSTELLATIONS", "FULL_CHARACTER_DESIGN"].includes(String(value.deliverable_scope))))
    && (!Object.hasOwn(value, "input_authoring_draft") || value.input_authoring_draft === null || (isRecord(value.input_authoring_draft) && typeof value.input_authoring_draft.draft_id === "string" && typeof value.input_authoring_draft.revision === "number"))
    && (!Object.hasOwn(value, "authoring_name_recovery_available") || typeof value.authoring_name_recovery_available === "boolean")
    && (value.pipeline_version !== 6 || (value.workflow_mode === "product_workbench_vnext" && value.generation_contract === "combat_designer_v6_unified"))
    && (!Object.hasOwn(value, "workflow_mode") || value.workflow_mode === null || value.workflow_mode === "legacy_full" || value.workflow_mode === "product_workbench_vnext")
    && typeof value.run_id === "string"
    && typeof value.character_id === "string"
    && (!Object.hasOwn(value, "brief") || typeof value.brief === "string")
    && typeof value.source_fingerprint === "string"
    && typeof value.provider === "string"
    && typeof value.model === "string"
    && ["QUEUED", "RUNNING", "FAILED", "CANCELLED", "SUCCEEDED", "INTERRUPTED_UNKNOWN"].includes(String(value.status))
    && typeof value.current_stage === "string"
    && isRecord(value.stage_status)
    && (value.core_proposal === null || isRecord(value.core_proposal))
    && (value.skill_proposal === null || isRecord(value.skill_proposal))
    && (value.numeric_proposal === null || isRecord(value.numeric_proposal))
    && (!Object.hasOwn(value, "integrated_numeric_design")
      || value.integrated_numeric_design === null
      || isIntegratedNumericDesign(value.integrated_numeric_design))
    && (!Object.hasOwn(value, "authoring_skill_proposals")
      || (Array.isArray(value.authoring_skill_proposals)
        && value.authoring_skill_proposals.every(isCombatAuthoringSkillProposal)))
    && (!Object.hasOwn(value, "authoring_name_proposals")
      || (Array.isArray(value.authoring_name_proposals)
        && value.authoring_name_proposals.every((proposal) => isRecord(proposal)
          && typeof proposal.attempt_id === "string"
          && ["skill", "constellation", "skill_group", "constellation_group"].includes(String(proposal.target_type))
          && (proposal.target_id === null || typeof proposal.target_id === "string")
          && Array.isArray(proposal.target_ids)
          && typeof proposal.expected_revision === "number"
          && isRecord(proposal.applied_names)
          && isRecord(proposal.proposal)
          && Array.isArray(proposal.proposal.items)
          && (!Object.hasOwn(proposal, "character_context_used") || typeof proposal.character_context_used === "boolean")
          && (!Object.hasOwn(proposal, "missing_context_domains") || Array.isArray(proposal.missing_context_domains))
          && (!Object.hasOwn(proposal, "context_source_labels") || (Array.isArray(proposal.context_source_labels) && proposal.context_source_labels.every((label) => typeof label === "string")))
          && (!Object.hasOwn(proposal, "private_profile_document_used") || typeof proposal.private_profile_document_used === "boolean")
          && (!Object.hasOwn(proposal, "private_profile_document_truncated") || typeof proposal.private_profile_document_truncated === "boolean")
          && (!Object.hasOwn(proposal, "creative_context_limited") || typeof proposal.creative_context_limited === "boolean")
          && (!Object.hasOwn(proposal, "validation_warnings") || Array.isArray(proposal.validation_warnings))
          && ["CURRENT", "STALE"].includes(String(proposal.compatibility_status)))))
    && (!Object.hasOwn(value, "authoring_numeric_proposal")
      || value.authoring_numeric_proposal === null
      || (isRecord(value.authoring_numeric_proposal)
        && typeof value.authoring_numeric_proposal.attempt_id === "string"
        && typeof value.authoring_numeric_proposal.expected_revision === "number"
        && (value.authoring_numeric_proposal.target_authoring_id === null || typeof value.authoring_numeric_proposal.target_authoring_id === "string")
        && (value.authoring_numeric_proposal.target_constellation_id === null || typeof value.authoring_numeric_proposal.target_constellation_id === "string")
        && (!Object.hasOwn(value.authoring_numeric_proposal, "proposal_scope") || ["all", "constellations", "numbers"].includes(String(value.authoring_numeric_proposal.proposal_scope)))
        && typeof value.authoring_numeric_proposal.completion_only === "boolean"
        && isRecord(value.authoring_numeric_proposal.numeric)
        && ["REVIEW_REQUIRED", "VALIDATION_FAILED", "STALE", "APPLIED"].includes(String(value.authoring_numeric_proposal.status))))
    && (!Object.hasOwn(value, "recent_authoring_change")
      || value.recent_authoring_change === null
      || (isRecord(value.recent_authoring_change)
        && ["authoring_skill", "authoring_numeric", "authoring_name"].includes(String(value.recent_authoring_change.stage))
        && typeof value.recent_authoring_change.applied_draft_revision === "number"
        && (value.recent_authoring_change.before === null || isRecord(value.recent_authoring_change.before))
        && isRecord(value.recent_authoring_change.after)))
    && (value.final_kit === null || isCombatKit(value.final_kit))
    && (!Object.hasOwn(value, "generation_base_kit")
      || value.generation_base_kit === null
      || isCombatKit(value.generation_base_kit))
    && (value.error === null || isRecord(value.error))
    && Array.isArray(value.audits)
    && typeof value.cancel_requested === "boolean"
    && typeof value.resume_available === "boolean"
    && typeof value.resume_count === "number"
    && (value.generation_mode === "design_first"
      ? (value.max_provider_calls === 1 || value.max_provider_calls === 2)
      : value.generation_mode === "authoring_direct"
        ? value.max_provider_calls === 4
      : value.max_provider_calls === (
        value.pipeline_version === 6
          ? 6
          : value.workflow_mode === "product_workbench_vnext"
            ? 4
          : value.pipeline_version >= 4 ? 6 : value.pipeline_version >= 2 ? 3 : 2
      ))
    && value.manual_resume_call_limit === (value.generation_mode === "design_first" ? 0 : 1)
    && typeof value.created_at === "string"
    && typeof value.updated_at === "string"
    && (!Object.hasOwn(value, "persisted_status") || isCombatGenerationStatus(value.persisted_status))
    && (!Object.hasOwn(value, "effective_status") || isCombatGenerationStatus(value.effective_status))
    && (!Object.hasOwn(value, "status_evidence") || isCombatDesignerRunStatusEvidence(value.status_evidence))
    && (!Object.hasOwn(value, "failure_summary")
      || value.failure_summary === null
      || isCombatDesignerFailureSummary(value.failure_summary));
}

function isStageBRepairWorkspace(value: unknown): value is CombatSkillKitStageBRepairWorkspace {
  if (!isRecord(value) || value.schema_version !== "combat-skillkit-stage-b-repair/1") return false;
  const validation = value.validation;
  return typeof value.run_id === "string"
    && value.stage === "skill_mechanics"
    && (value.status === "NOT_SAVED" || value.status === "DRAFT" || value.status === "APPLIED")
    && typeof value.run_revision === "number"
    && typeof value.repair_revision === "number"
    && typeof value.source_digest === "string"
    && typeof value.base_digest === "string"
    && typeof value.working_digest === "string"
    && isRecord(value.base_proposal)
    && isRecord(value.working_proposal)
    && Array.isArray(value.normalization_operations)
    && Array.isArray(value.diff)
    && Array.isArray(value.change_history)
    && isRecord(validation)
    && (validation.status === "FAILED" || validation.status === "STRUCTURE_VALIDATED")
    && Array.isArray(validation.field_errors)
    && Array.isArray(validation.feature_binding_review)
    && Array.isArray(validation.capability_gaps)
    && (validation.feature_coverage_status === "GAP" || validation.feature_coverage_status === "NOT_RUN")
    && validation.execution_status === "NOT_RUN"
    && value.mechanism_execution_status === "NOT_RUN";
}

function isStageCRepairWorkspace(value: unknown): value is CombatSkillKitStageCRepairWorkspace {
  if (!isRecord(value) || value.schema_version !== "combat-skillkit-stage-c-repair/1") return false;
  const validation = value.validation;
  return typeof value.run_id === "string"
    && value.stage === "numeric_constellations"
    && (value.status === "NOT_SAVED" || value.status === "DRAFT" || value.status === "APPLIED")
    && typeof value.run_revision === "number"
    && typeof value.repair_revision === "number"
    && typeof value.source_digest === "string"
    && typeof value.base_digest === "string"
    && typeof value.working_digest === "string"
    && isRecord(value.base_proposal)
    && isRecord(value.working_proposal)
    && Array.isArray(value.targets)
    && Array.isArray(value.normalization_operations)
    && Array.isArray(value.diff)
    && Array.isArray(value.change_history)
    && isRecord(validation)
    && (validation.status === "FAILED" || validation.status === "STRUCTURE_VALIDATED")
    && Array.isArray(validation.field_errors)
    && validation.execution_status === "NOT_RUN";
}

function isLLMProviderName(value: unknown): value is LLMProviderName {
  return value === "deepseek" || value === "openai"
    || value === "openai_compatible" || value === "opencode_go";
}

function isLLMProviderSettings(value: unknown): value is LLMProviderSettingsResponse {
  if (!isRecord(value) || value.schema_version !== "web-llm-provider-settings/0.1" || !Array.isArray(value.providers)) {
    return false;
  }
  const validSource = value.configuration_source === "user_settings" || value.configuration_source === "environment" || value.configuration_source === "unconfigured";
  const validStatus = value.configuration_status === "ready" || value.configuration_status === "missing_credentials" || value.configuration_status === "needs_configuration" || value.configuration_status === "invalid";
  const validCredentialSource = value.credential_source === "user_settings" || value.credential_source === "environment" || value.credential_source === "missing" || value.credential_source === "unavailable";
  const validGenerationMode = value.generation_mode === undefined
    || value.generation_mode === "fast"
    || value.generation_mode === "balanced"
    || value.generation_mode === "deep";
  const validReasoningModes = value.reasoning_modes === undefined
    || (Array.isArray(value.reasoning_modes) && value.reasoning_modes.every((item) => isRecord(item)
      && (item.stage === "concept_search" || item.stage === "concept_selector" || item.stage === "planner" || item.stage === "generator")
      && typeof item.label === "string"
      && typeof item.requested_effort === "string"
      && typeof item.effective_thinking_mode === "string"
      && (item.effective_reasoning_effort === null || typeof item.effective_reasoning_effort === "string")
      && (item.effective_max_output_tokens === null || typeof item.effective_max_output_tokens === "number")
      && (item.fallback_reason === null || typeof item.fallback_reason === "string")
      && typeof item.note === "string"));
  return validSource
    && validStatus
    && validCredentialSource
    && validGenerationMode
    && validReasoningModes
    && (value.provider === null || typeof value.provider === "string")
    && (value.model === null || typeof value.model === "string")
    && (value.base_url === null || typeof value.base_url === "string")
    && typeof value.api_key_configured === "boolean"
    && (value.api_key_masked === null || value.api_key_masked === "••••••••")
    && (value.error_code === null || typeof value.error_code === "string")
    && value.providers.every((provider) => isRecord(provider)
      && isLLMProviderName(provider.id)
      && typeof provider.label === "string"
      && typeof provider.requires_base_url === "boolean"
      && Array.isArray(provider.known_transport_models)
      && provider.known_transport_models.every((model) => typeof model === "string")
      && typeof provider.supports_chat_completions === "boolean");
}

function isCombatProviderBudgetStatus(value: unknown): value is CombatProviderBudgetStatus {
  return isRecord(value)
    && value.schema_version === "combat-provider-budget-status/1.0"
    && typeof value.guard_version === "string"
    && typeof value.guard_enabled === "boolean"
    && typeof value.ready === "boolean"
    && typeof value.provider === "string"
    && value.provider.length > 0
    && typeof value.model === "string"
    && value.model.length > 0
    && (value.configuration_error === null || typeof value.configuration_error === "string")
    && value.max_transport_attempts === 6
    && value.max_attempts_per_logical_call === 3
    && value.stage_b_max_auto_repairs === 1
    && isRecord(value.output_token_budgets)
    && value.output_token_budgets.stage_a === 3072
    && value.output_token_budgets.stage_b_mechanics === 8192
    && value.output_token_budgets.stage_b_initial_values === 8192
    && value.output_token_budgets.stage_c === 8192
    && value.cost_estimate === "UNKNOWN";
}

function isLLMProviderConnectionTest(value: unknown): value is LLMProviderConnectionTestResponse {
  return isRecord(value)
    && (value.outcome === "SUCCEEDED" || value.outcome === "FAILED")
    && typeof value.code === "string"
    && typeof value.message === "string"
    && typeof value.provider === "string"
    && typeof value.model === "string"
    && typeof value.elapsed_ms === "number"
    && (value.request_id === null || typeof value.request_id === "string")
    && (value.input_tokens === null || typeof value.input_tokens === "number")
    && (value.output_tokens === null || typeof value.output_tokens === "number")
    && (value.total_tokens === null || typeof value.total_tokens === "number");
}

function isSavedCharacterSummary(value: unknown): boolean {
  return isRecord(value)
    && typeof value.character_id === "string"
    && (typeof value.display_name === "string" || value.display_name === null)
    && typeof value.current_revision_id === "string"
    && typeof value.revision_count === "number"
    && (value.revision_kind === "GENERATED" || value.revision_kind === "EDITED")
    && typeof value.created_at === "string"
    && typeof value.updated_at === "string"
    && typeof value.has_kit === "boolean"
    && typeof value.skill_count === "number";
}

function isSavedCharacter(value: unknown): value is SavedCharacter {
  return isRecord(value)
    && typeof value.character_id === "string"
    && typeof value.current_revision_id === "string"
    && (typeof value.current_kit_assignment_id === "string" || value.current_kit_assignment_id === null)
    && isRecord(value.draft)
    && isRecord(value.request)
    && Array.isArray(value.associations)
    && isRecord(value.derived)
    && Array.isArray(value.history);
}

function isSavedCharacterListResponse(value: unknown): value is SavedCharacterListResponse {
  return isRecord(value)
    && value.schema_version === "web-saved-character-list/0.1"
    && typeof value.total === "number"
    && Array.isArray(value.characters)
    && value.characters.every(isSavedCharacterSummary);
}

function isSavedCharacterSaveResponse(value: unknown): value is SavedCharacterSaveResponse {
  return isRecord(value)
    && value.schema_version === "web-saved-character-save/0.1"
    && isSavedCharacter(value.saved);
}

function isPdfExportSource(value: unknown): boolean {
  return isRecord(value)
    && typeof value.available === "boolean"
    && typeof value.label === "string"
    && (value.reason === null || typeof value.reason === "string");
}

function isPdfExportDraft(value: unknown): boolean {
  return isRecord(value)
    && typeof value.draft_id === "string"
    && typeof value.revision === "number"
    && typeof value.updated_at === "string"
    && typeof value.name === "string"
    && typeof value.available === "boolean"
    && (value.reason === null || typeof value.reason === "string");
}

function isPdfExportSources(value: unknown): value is PDFExportSourcesResponse {
  return isRecord(value)
    && value.schema_version === "web-pdf-export-sources/0.1"
    && typeof value.character_id === "string"
    && typeof value.display_name === "string"
    && isRecord(value.character)
    && isPdfExportSource(value.character.formal)
    && Array.isArray(value.character.drafts)
    && value.character.drafts.every(isPdfExportDraft)
    && isRecord(value.combat)
    && isPdfExportSource(value.combat.formal)
    && Array.isArray(value.combat.drafts)
    && value.combat.drafts.every(isPdfExportDraft)
    && Array.isArray(value.combat.authoring_drafts)
    && value.combat.authoring_drafts.every(isPdfExportDraft)
    && (value.combat.reason === null || typeof value.combat.reason === "string");
}

function filenameFromContentDisposition(value: string | null): string | null {
  if (!value) return null;
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(value)?.[1];
  if (encoded) {
    try {
      return decodeURIComponent(encoded);
    } catch {
      return null;
    }
  }
  return /filename="?([^";]+)"?/i.exec(value)?.[1] ?? null;
}

async function downloadPdfExport(payload: PDFExportRequest): Promise<{blob: Blob; filename: string}> {
  let response: Response;
  try {
    response = await fetch(`${API_PREFIX}/pdf-export`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
  } catch {
    throw new ApiClientError({error: {
      code: "PDF_EXPORT_NETWORK_ERROR",
      message: "无法连接 PDF 导出服务，请确认 Studio 正常运行后重试。",
      stage: "pdf_export",
      retryable: true,
      details: {},
      audit: null,
    }}, 0);
  }

  if (!response.ok) {
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    const error = isApiError(body) ? body.error : {
      code: "PDF_EXPORT_FAILED",
      message: `PDF 导出失败（HTTP ${response.status}）。`,
      stage: "pdf_export",
      retryable: false,
      details: {},
      audit: null,
    };
    throw new ApiClientError({error}, response.status);
  }

  const contentType = response.headers.get("Content-Type") ?? "";
  if (!contentType.toLowerCase().includes("application/pdf")) {
    throw new ApiClientError({error: {
      code: "PDF_EXPORT_RESPONSE_INVALID",
      message: "导出服务返回的文件格式不正确，未开始下载。",
      stage: "pdf_export",
      retryable: false,
      details: {},
      audit: null,
    }}, response.status);
  }

  return {
    blob: await response.blob(),
    filename: filenameFromContentDisposition(response.headers.get("Content-Disposition")) ?? "角色设计文档.pdf",
  };
}

export async function request<T>(
  path: string,
  init: RequestInit,
  guard: (value: unknown) => value is T,
  invalidResponseCode: string,
): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const requestPath = `${API_PREFIX}${path}`;
  let response: Response;
  try {
    response = await fetch(requestPath, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...init.headers,
      },
    });
  } catch {
    if (init.signal?.aborted) {
      throw new ApiClientError(
        {
          error: {
            code: "CLIENT_ABORTED",
            message: "The live request was cancelled.",
            stage: "client",
            retryable: false,
            details: {},
            audit: null,
          },
        },
        0,
      );
    }
    throw new ApiClientError(
      {
        error: {
          code: "NETWORK_ERROR",
          message: method === "GET"
            ? `无法连接服务。请确认 Studio 后端运行后重试。（GET ${requestPath} · 诊断编号：NETWORK_ERROR）`
            : "The backend could not be reached.",
          stage: "network",
          retryable: true,
          details: method === "GET"
            ? {
              http_method: method,
              request_path: requestPath,
              provider_call_status: "NOT_APPLICABLE",
            }
            : {},
          audit: null,
        },
      },
      0,
    );
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    const payload: ApiError = isApiError(body)
      ? body
      : {
          error: {
            code: "HTTP_ERROR",
            message: method === "GET"
              ? `服务读取请求返回 HTTP ${response.status}，但没有可识别的错误详情。请检查服务连接后重试。（GET ${requestPath} · 诊断编号：HTTP_ERROR）`
              : `服务返回 HTTP ${response.status}，但没有可识别的错误详情。Provider 是否已调用未知；请先查看诊断后再决定是否重试。`,
            stage: "http",
            retryable: false,
            details: {
              failure_category: "http_error",
              reason_code: "UNSTRUCTURED_HTTP_ERROR",
              http_status: response.status,
              body_parse_status: body === null ? "invalid_json" : "unexpected_json_shape",
              provider_call_status: method === "GET" ? "NOT_APPLICABLE" : "UNKNOWN",
              provider_http_status: null,
              attempt_count: null,
              retry_count: null,
              http_method: method,
              request_path: requestPath,
            },
            audit: null,
          },
        };
    const safePayload = method === "GET"
      ? annotateReadFailure(payload, requestPath, response.status)
      : payload;
    throw new ApiClientError(safePayload, response.status);
  }

  if (!guard(body)) {
    throw new ApiClientError(
      {
        error: {
          code: invalidResponseCode,
          message: invalidResponseCode === "COMBAT_SKILLKIT_GENERATION_RUN_INVALID"
            ? "技能任务返回的数据格式不完整，暂时无法确认进度。请先刷新任务状态，避免重复生成。"
            : "The backend response did not match the frozen Web contract.",
          stage: "contract",
          retryable: false,
          details: {},
          audit: null,
        },
      },
      response.status,
    );
  }
  return body;
}

export const apiClient = {
  getHealth(): Promise<HealthResponse> {
    return request("/system/health", {method: "GET"}, isHealthResponse, "HEALTH_RESPONSE_INVALID");
  },

  getReadiness(): Promise<ReadinessResponse> {
    return requestReadiness();
  },

  getLLMProviderSettings(): Promise<LLMProviderSettingsResponse> {
    return request(
      "/settings/llm",
      {method: "GET"},
      isLLMProviderSettings,
      "LLM_PROVIDER_SETTINGS_RESPONSE_INVALID",
    );
  },

  getCombatProviderBudgetStatus(): Promise<CombatProviderBudgetStatus> {
    return request(
      "/combat-designer/provider-budget",
      {method: "GET"},
      isCombatProviderBudgetStatus,
      "COMBAT_PROVIDER_BUDGET_STATUS_INVALID",
    );
  },

  getPDFExportSources(characterId: string): Promise<PDFExportSourcesResponse> {
    return request(
      `/pdf-export/characters/${encodeURIComponent(characterId)}/sources`,
      {method: "GET"},
      isPdfExportSources,
      "PDF_EXPORT_SOURCES_INVALID",
    );
  },

  downloadPDFExport(payload: PDFExportRequest): Promise<{blob: Blob; filename: string}> {
    return downloadPdfExport(payload);
  },

  saveLLMProviderSettings(payload: LLMProviderSettingsUpdate): Promise<LLMProviderSettingsResponse> {
    return request(
      "/settings/llm",
      {method: "PUT", body: JSON.stringify(payload)},
      isLLMProviderSettings,
      "LLM_PROVIDER_SETTINGS_RESPONSE_INVALID",
    );
  },

  testLLMProviderConnection(payload: LLMProviderConnectionTestRequest): Promise<LLMProviderConnectionTestResponse> {
    return request(
      "/settings/llm/test",
      {method: "POST", body: JSON.stringify(payload)},
      isLLMProviderConnectionTest,
      "LLM_PROVIDER_CONNECTION_TEST_RESPONSE_INVALID",
    );
  },

  resetLLMProviderCooldown(route: "all" | "primary" | "fallback" = "all"): Promise<LLMProviderSettingsResponse> {
    return request(
      "/settings/llm/cooldown/reset",
      {method: "POST", body: JSON.stringify({route})},
      isLLMProviderSettings,
      "LLM_PROVIDER_SETTINGS_RESPONSE_INVALID",
    );
  },

  confirmCharacterFallback(jobId: string): Promise<LiveJobAccepted> {
    return request(
      `/characters/generate/jobs/${encodeURIComponent(jobId)}/confirm-fallback`,
      {method: "POST"},
      isLiveJobAccepted,
      "LIVE_JOB_ACCEPTANCE_INVALID",
    );
  },

  dismissCharacterFallback(jobId: string): Promise<LiveJobStatusResponse> {
    return request(
      `/characters/generate/jobs/${encodeURIComponent(jobId)}/dismiss-fallback`,
      {method: "POST"},
      isLiveJobStatusResponse,
      "LIVE_JOB_STATUS_INVALID",
    );
  },

  generateCharacter(payload: CharacterGenerationRequest): Promise<CharacterGenerationApiResponse> {
    return request(
      "/characters/generate",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      isCharacterGenerationApiResponse,
      "GENERATION_RESPONSE_INVALID",
    );
  },

  createCharacterLiveJob(payload: CharacterGenerationRequest, signal?: AbortSignal): Promise<LiveJobAccepted> {
    return request(
      "/characters/generate/jobs",
      {method: "POST", body: JSON.stringify(payload), signal},
      isLiveJobAccepted,
      "LIVE_JOB_ACCEPTANCE_INVALID",
    );
  },

  createCharacterEditSuggestionLiveJob(
    proposalId: string,
    payload: CharacterEditSuggestionJobRequest,
    signal?: AbortSignal,
  ): Promise<LiveJobAccepted> {
    return request(
      `/characters/proposals/${encodeURIComponent(proposalId)}/edit-suggestions/jobs`,
      {method: "POST", body: JSON.stringify(payload), signal},
      isLiveJobAccepted,
      "CHARACTER_EDIT_SUGGESTION_JOB_ACCEPTANCE_INVALID",
    );
  },

  getCharacterLiveJob(jobId: string, signal?: AbortSignal): Promise<LiveJobStatusResponse> {
    return request(
      `/characters/generate/jobs/${encodeURIComponent(jobId)}`,
      {method: "GET", signal},
      isLiveJobStatusResponse,
      "LIVE_JOB_STATUS_INVALID",
    );
  },

  cancelCharacterLiveJob(jobId: string, signal?: AbortSignal): Promise<LiveJobStatusResponse> {
    return request(
      `/characters/generate/jobs/${encodeURIComponent(jobId)}/cancel`,
      {method: "POST", signal},
      isLiveJobStatusResponse,
      "LIVE_JOB_STATUS_INVALID",
    );
  },

  resumeCharacterLiveJob(jobId: string, signal?: AbortSignal): Promise<LiveJobAccepted> {
    return request(
      `/characters/generate/jobs/${encodeURIComponent(jobId)}/resume`,
      {method: "POST", signal},
      isLiveJobAccepted,
      "LIVE_JOB_ACCEPTANCE_INVALID",
    );
  },

  validateCharacter(payload: CharacterValidationRequest): Promise<CharacterValidationResponse> {
    return request(
      "/characters/validate",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      isValidationResponse,
      "VALIDATION_RESPONSE_INVALID",
    );
  },

  validateCharacterProposal(
    payload: CharacterDraftProposalValidationRequest,
  ): Promise<CharacterDraftProposalValidationResponse> {
    return request(
      "/characters/proposals/validate",
      {method: "POST", body: JSON.stringify(payload)},
      isCharacterDraftProposalValidationResponse,
      "CHARACTER_DRAFT_PROPOSAL_VALIDATION_RESPONSE_INVALID",
    );
  },

  listSavedCharacterProposals(): Promise<SavedCharacterDraftProposalListResponse> {
    return request(
      "/characters/proposals",
      {method: "GET"},
      isSavedCharacterDraftProposalList,
      "CHARACTER_DRAFT_PROPOSAL_LIST_INVALID",
    );
  },

  openSavedCharacterProposal(proposalId: string): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      `/characters/proposals/${encodeURIComponent(proposalId)}`,
      {method: "GET"},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  createSavedCharacterProposal(
    payload: CharacterDraftProposalSaveRequest,
  ): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      "/characters/proposals",
      {method: "POST", body: JSON.stringify(payload)},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  updateSavedCharacterProposal(
    proposalId: string,
    payload: CharacterDraftProposalUpdateRequest,
  ): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      `/characters/proposals/${encodeURIComponent(proposalId)}`,
      {method: "PUT", body: JSON.stringify(payload)},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  validateSavedCharacterProposal(
    proposalId: string,
    payload: CharacterDraftProposalReviewRequest,
  ): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      `/characters/proposals/${encodeURIComponent(proposalId)}/validate`,
      {method: "POST", body: JSON.stringify(payload)},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  createSavedCharacterCanon(proposalId: string, expectedRevision: number, combatReason?: string): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      "/characters/proposals/" + encodeURIComponent(proposalId) + "/create-canon",
      {method: "POST", body: JSON.stringify({
        expected_revision: expectedRevision,
        confirmation: "CONFIRM_NEW_CHARACTER_CANON_CREATION",
        combat_reason: combatReason,
      })},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  updateSavedCharacterCanon(
    proposalId: string,
    payload: CharacterDraftProposalCanonUpdateRequest,
  ): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      `/characters/proposals/${encodeURIComponent(proposalId)}/update-canon`,
      {method: "POST", body: JSON.stringify(payload)},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  rejectSavedCharacterProposal(
    proposalId: string,
    payload: CharacterDraftProposalRejectRequest,
  ): Promise<SavedCharacterDraftProposalRecord> {
    return request(
      `/characters/proposals/${encodeURIComponent(proposalId)}/reject`,
      {method: "POST", body: JSON.stringify(payload)},
      isSavedCharacterDraftProposalRecord,
      "CHARACTER_DRAFT_PROPOSAL_RECORD_INVALID",
    );
  },

  listCombatDesignerCharacters(signal?: AbortSignal): Promise<CombatDesignerRosterResponse> {
    return request("/combat-designer/characters", {method: "GET", signal}, isCombatDesignerRoster, "COMBAT_DESIGNER_ROSTER_INVALID");
  },

  getCombatDesignerCharacter(characterId: string): Promise<CombatDesignerCharacterResponse> {
    return request(`/combat-designer/characters/${encodeURIComponent(characterId)}`, {method: "GET"}, isCombatDesignerCharacter, "COMBAT_DESIGNER_CHARACTER_INVALID");
  },

  getCombatDesignGuide(): Promise<CombatDesignGuideResponse> {
    return request(
      "/combat-designer/design-guide",
      {method: "GET"},
      isCombatDesignGuide,
      "COMBAT_DESIGN_GUIDE_INVALID",
    );
  },

  getDamageCalculatorOptions(signal?: AbortSignal): Promise<DamageCalculatorOptionsResponse> {
    return request(
      "/calculator/options",
      {method: "GET", signal},
      isDamageCalculatorOptions,
      "DAMAGE_CALCULATOR_OPTIONS_INVALID",
    );
  },

  compareDamageScenarios(
    payload: DamageCalculatorCompareRequest,
    signal?: AbortSignal,
  ): Promise<DamageCalculatorCompareResponse> {
    return request(
      "/calculator/compare",
      {method: "POST", body: JSON.stringify(payload), signal},
      isDamageCalculatorCompareResponse,
      "DAMAGE_CALCULATOR_RESULT_INVALID",
    );
  },

  listCombatSkillKitDrafts(): Promise<CombatSkillKitDraftListResponse> {
    return request("/combat-designer/drafts", {method: "GET"}, (value): value is CombatSkillKitDraftListResponse => isRecord(value)
      && value.schema_version === "combat-skillkit-drafts/2.0"
      && Array.isArray(value.drafts)
      && value.drafts.every(isCombatSkillKitDraft)
      && (value.authoring_drafts === undefined
        || (Array.isArray(value.authoring_drafts) && value.authoring_drafts.every(isCombatAuthoringDraftListItem))), "COMBAT_SKILLKIT_DRAFT_LIST_INVALID");
  },

  createCombatAuthoringDraft(characterId: string, creativeBrief = "", displayName?: string): Promise<CombatAuthoringDraftCreateResponse> {
    return request(
      "/combat-designer/authoring-drafts",
      {method: "POST", body: JSON.stringify({character_id: characterId, creative_brief: creativeBrief, ...(displayName ? {display_name: displayName} : {})})},
      isCombatAuthoringDraftCreateResponse,
      "COMBAT_AUTHORING_DRAFT_INVALID",
    );
  },

  copyCombatAuthoringDraft(draftId: string, expectedRevision: number, displayName?: string): Promise<CombatAuthoringDraftRecord> {
    return request(
      `/combat-designer/authoring-drafts/${encodeURIComponent(draftId)}/copy`,
      {method: "POST", body: JSON.stringify({expected_revision: expectedRevision, ...(displayName ? {display_name: displayName} : {})})},
      isCombatAuthoringDraftRecord,
      "COMBAT_AUTHORING_DRAFT_INVALID",
    );
  },

  renameCombatAuthoringDraft(draftId: string, expectedRevision: number, displayName: string): Promise<CombatAuthoringDraftRecord> {
    return request(
      `/combat-designer/authoring-drafts/${encodeURIComponent(draftId)}/name`,
      {method: "PATCH", body: JSON.stringify({expected_revision: expectedRevision, display_name: displayName})},
      isCombatAuthoringDraftRecord,
      "COMBAT_AUTHORING_DRAFT_INVALID",
    );
  },

  updateCombatAuthoringDraftById(
    draftId: string,
    expectedRevision: number,
    draft: CombatAuthoringDraftValue,
  ): Promise<CombatAuthoringDraftRecord> {
    return request(
      `/combat-designer/authoring-drafts/${encodeURIComponent(draftId)}`,
      {method: "PUT", body: JSON.stringify({expected_revision: expectedRevision, draft})},
      isCombatAuthoringDraftRecord,
      "COMBAT_AUTHORING_DRAFT_INVALID",
    );
  },

  deleteCombatAuthoringDraft(draftId: string, expectedRevision: number): Promise<{deleted: boolean; draft_id: string; character_id: string}> {
    return request(
      `/combat-designer/authoring-drafts/${encodeURIComponent(draftId)}`,
      {method: "DELETE", body: JSON.stringify({expected_revision: expectedRevision})},
      (value): value is {deleted: boolean; draft_id: string; character_id: string} => isRecord(value)
        && value.deleted === true
        && typeof value.draft_id === "string"
        && typeof value.character_id === "string",
      "COMBAT_AUTHORING_DRAFT_DELETE_INVALID",
    );
  },

  listCombatDesignFirstHistory(characterId: string): Promise<CombatDesignFirstHistoryResponse> {
    return request(
      `/combat-designer/ai/generation-runs/history?character_id=${encodeURIComponent(characterId)}`,
      {method: "GET"},
      (value): value is CombatDesignFirstHistoryResponse => isRecord(value)
        && value.schema_version === "combat-design-first-history/1.0"
        && value.runs instanceof Array
        && value.runs.every((item) => isRecord(item)
          && typeof item.run_id === "string"
          && typeof item.created_at === "string"
          && typeof item.status === "string"
          && typeof item.brief === "string"
          && typeof item.core_summary === "string"
          && typeof item.stage_a_ready === "boolean"
          && (item.source_fingerprint === undefined || typeof item.source_fingerprint === "string")
          && (item.provider === undefined || typeof item.provider === "string")
          && (item.model === undefined || typeof item.model === "string")
          && (item.design_status === undefined || item.design_status === null
            || ["PENDING_REVIEW", "CONFIRMED", "REJECTED"].includes(String(item.design_status)))
          && (item.source_draft_id === undefined || item.source_draft_id === null || typeof item.source_draft_id === "string")
          && (item.saved_draft_id === undefined || item.saved_draft_id === null || typeof item.saved_draft_id === "string")
          && (item.saved_draft_revision === undefined || item.saved_draft_revision === null || typeof item.saved_draft_revision === "number")
          && (item.saved_draft_exists === undefined || typeof item.saved_draft_exists === "boolean")),
      "COMBAT_DESIGN_FIRST_HISTORY_INVALID",
    );
  },

  getCombatSkillKitDraft(draftId: string): Promise<CombatSkillKitDraftRecord> {
    return request(`/combat-designer/drafts/${encodeURIComponent(draftId)}`, {method: "GET"}, isCombatSkillKitDraft, "COMBAT_SKILLKIT_DRAFT_INVALID");
  },

  createCombatSkillKitDraft(kit: CombatSkillKitV2): Promise<CombatSkillKitDraftRecord> {
    return request("/combat-designer/drafts", {method: "POST", body: JSON.stringify({kit, source_fingerprint: kit.source_fingerprint})}, isCombatSkillKitDraft, "COMBAT_SKILLKIT_DRAFT_INVALID");
  },

  updateCombatSkillKitDraft(draftId: string, expectedRevision: number, kit: CombatSkillKitV2): Promise<CombatSkillKitDraftRecord> {
    return request(`/combat-designer/drafts/${encodeURIComponent(draftId)}`, {method: "PUT", body: JSON.stringify({expected_revision: expectedRevision, kit})}, isCombatSkillKitDraft, "COMBAT_SKILLKIT_DRAFT_INVALID");
  },

  evaluateCombatSkillKit(kit: CombatSkillKitV2): Promise<CombatSkillKitEvaluation> {
    return request("/combat-designer/evaluate", {method: "POST", body: JSON.stringify({kit})}, isCombatSkillKitEvaluation, "COMBAT_SKILLKIT_EVALUATION_INVALID");
  },

  persistCombatSkillKitDraftReview(draftId: string, expectedRevision: number): Promise<CombatSkillKitEvaluation> {
    return request(`/combat-designer/drafts/${encodeURIComponent(draftId)}/review`, {
      method: "POST",
      body: JSON.stringify({expected_revision: expectedRevision}),
    }, isCombatSkillKitEvaluation, "COMBAT_SKILLKIT_EVALUATION_INVALID");
  },

  simulateCombatSkillKit(payload: Record<string, unknown>): Promise<CombatSkillKitSimulationResponse> {
    return request("/combat-designer/simulate", {method: "POST", body: JSON.stringify(payload)}, isCombatSkillKitSimulation, "COMBAT_SKILLKIT_SIMULATION_INVALID");
  },

  generateCombatSkillKitWithAI(payload: {character_id: string; brief: string; scope: string[]; current_kit?: CombatSkillKitV2; character_context?: Record<string, unknown>; authoring_draft_id?: string; authoring_draft_revision?: number}): Promise<CombatSkillKitAiResult> {
    return request("/combat-designer/ai/generate", {method: "POST", body: JSON.stringify(payload)}, isCombatSkillKitAiResult, "COMBAT_SKILLKIT_AI_RESULT_INVALID");
  },

  startCombatSkillKitGeneration(payload: {character_id: string; brief: string; scope: string[]; client_request_id?: string; workflow_mode?: "legacy_full" | "product_workbench_vnext"; generation_contract?: "combat_designer_v6_unified"; generation_mode?: "design_first" | "authoring_direct"; deliverable_scope?: CombatDesignFirstDeliverableScope; authoring_draft_id?: string; authoring_draft_revision?: number; authoring_bridge?: {allowed_skill_slots: string[]}; current_kit?: CombatSkillKitV2; character_context?: Record<string, unknown>; reuse_core_from_run_id?: string; comparison_run_id?: string; stop_after_stage?: "skill_mechanics"; stage_b_model_experiment?: "deepseek-v4-pro"}): Promise<CombatDesignerGenerationRun> {
    return request("/combat-designer/ai/generation-runs", {method: "POST", body: JSON.stringify(payload)}, isCombatSkillKitGenerationRun, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  getCombatSkillKitGenerationRun(runId: string): Promise<CombatDesignerGenerationRun> {
    return request(`/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}`, {method: "GET"}, isCombatSkillKitGenerationRun, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  extendCombatProviderTransportBudget(runId: string, expectedRevision: number, increment: number): Promise<CombatDesignerGenerationRun> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/transport-budget/extend`,
      {method: "POST", body: JSON.stringify({authorized_budget_extension: true, expected_revision: expectedRevision, increment})},
      isCombatSkillKitGenerationRun,
      "COMBAT_SKILLKIT_GENERATION_RUN_INVALID",
    );
  },

  reviewCombatDesignFirstGenerationRun(
    runId: string,
    payload: {
      action: "accept" | "reject";
      expected_run_revision: number;
      draft_id?: string;
      expected_revision?: number;
      markdown?: string;
      feedback?: string;
      save_as_new?: boolean;
      confirm_unbound_source?: boolean;
    },
  ): Promise<{
    generation_run: CombatDesignerGenerationRun;
    authoring_draft: CombatAuthoringDraftRecord | null;
  }> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/design-first-review`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {
        generation_run: CombatDesignerGenerationRun;
        authoring_draft: CombatAuthoringDraftRecord | null;
      } => isRecord(value)
        && isCombatSkillKitGenerationRun(value.generation_run)
        && (value.authoring_draft === null || isCombatAuthoringDraftRecord(value.authoring_draft)),
      "COMBAT_SKILLKIT_DESIGN_FIRST_REVIEW_INVALID",
    );
  },

  reviewCombatAuthoringDirectGenerationRun(
    runId: string,
    payload: {
      action: "accept" | "reject";
      expected_run_revision: number;
      draft_id?: string;
      expected_revision?: number;
      save_as_new?: boolean;
    },
  ): Promise<{
    generation_run: CombatDesignerGenerationRun;
    authoring_draft: CombatAuthoringDraftRecord | null;
  }> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-direct-review`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {
        generation_run: CombatDesignerGenerationRun;
        authoring_draft: CombatAuthoringDraftRecord | null;
      } => isRecord(value)
        && isCombatSkillKitGenerationRun(value.generation_run)
        && (value.authoring_draft === null || isCombatAuthoringDraftRecord(value.authoring_draft)),
      "COMBAT_SKILLKIT_AUTHORING_DIRECT_REVIEW_INVALID",
    );
  },

  reviseCombatDesignFirstProposal(
    runId: string,
    payload: {
      feedback: string;
      current_markdown?: string;
      expected_revision?: number;
    },
  ): Promise<{
    generation_run: CombatDesignerGenerationRun;
    revised_markdown: string;
    source_sha256: string;
    revised_sha256: string;
    audit: Record<string, unknown>;
  }> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/design-first-revise`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {
        generation_run: CombatDesignerGenerationRun;
        revised_markdown: string;
        source_sha256: string;
        revised_sha256: string;
        audit: Record<string, unknown>;
      } => isRecord(value)
        && isCombatSkillKitGenerationRun(value.generation_run)
        && typeof value.revised_markdown === "string"
        && typeof value.source_sha256 === "string"
        && typeof value.revised_sha256 === "string"
        && isRecord(value.audit),
      "COMBAT_SKILLKIT_DESIGN_FIRST_REVISION_INVALID",
    );
  },

  recoverCombatAuthoringNameAttempts(runId: string): Promise<CombatDesignerGenerationRun> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/recover-authoring-name-attempts`,
      {method: "POST"},
      isCombatSkillKitGenerationRun,
      "COMBAT_SKILLKIT_GENERATION_RUN_INVALID",
    );
  },

  reviewCombatV6Candidate(
    runId: string,
    payload: {expected_draft_revision: number | null; selection: CombatV6CandidateSelection},
  ): Promise<CombatV6CandidateImpact> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/candidate-impact`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is CombatV6CandidateImpact => isRecord(value)
        && ["CURRENT", "STALE", "NEW"].includes(String(value.draft_state))
        && isRecord(value.target_draft)
        && Array.isArray(value.replaces)
        && Array.isArray(value.preserves)
        && Array.isArray(value.dependencies)
        && Array.isArray(value.blockers)
        && Array.isArray(value.warnings),
      "COMBAT_V6_CANDIDATE_IMPACT_INVALID",
    );
  },

  applyCombatV6Candidate(
    runId: string,
    payload: {expected_draft_revision: number | null; selection: CombatV6CandidateSelection},
  ): Promise<{draft: CombatAuthoringDraftRecord; generation_run: CombatDesignerGenerationRun}> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/apply-candidate`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {draft: CombatAuthoringDraftRecord; generation_run: CombatDesignerGenerationRun} =>
        isRecord(value)
        && isCombatAuthoringDraftRecord(value.draft)
        && isCombatSkillKitGenerationRun(value.generation_run),
      "COMBAT_V6_CANDIDATE_APPLY_INVALID",
    );
  },

  rejectCombatAuthoringProposal(runId: string, attemptId: string): Promise<CombatDesignerGenerationRun> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/proposals/${encodeURIComponent(attemptId)}/reject`,
      {method: "POST"},
      isCombatSkillKitGenerationRun,
      "COMBAT_SKILLKIT_GENERATION_RUN_INVALID",
    );
  },

  reviewCombatV6SkillRevision(
    runId: string,
    attemptId: string,
    payload: {
      draft_id: string;
      expected_revision: number;
      proposal_content_fingerprint: string;
      status: CombatV6TypedTextReview["status"];
      typed_mappings: CombatV6TypedTextReview["typed_mappings"];
      rationale: string;
    },
  ): Promise<{attempt_id: string; typed_text_review: CombatV6TypedTextReview; idempotent?: boolean; run_revision?: number}> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/proposals/${encodeURIComponent(attemptId)}/typed-review`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {attempt_id: string; typed_text_review: CombatV6TypedTextReview; idempotent?: boolean; run_revision?: number} =>
        isRecord(value)
        && value.attempt_id === attemptId
        && isRecord(value.typed_text_review)
        && value.typed_text_review.proposal_id === attemptId
        && typeof value.typed_text_review.proposal_content_fingerprint === "string",
      "COMBAT_V6_TYPED_REVIEW_INVALID",
    );
  },

  applyCombatV6SkillRevision(
    runId: string,
    payload: {draft_id: string; expected_revision: number; accepted_skill_proposal_id: string},
  ): Promise<CombatAuthoringDraftRecord> {
    const path = "/combat-designer/ai/generation-runs/" + encodeURIComponent(runId) + "/authoring-draft";
    return request(
      path,
      {method: "PUT", body: JSON.stringify(payload)},
      isCombatAuthoringDraftRecord,
      "COMBAT_V6_SKILL_REVISION_APPLY_INVALID",
    );
  },

  fillCombatAuthoringDraftFromAi(
    draft: Pick<CombatAuthoringDraftRecord, "draft_id" | "character_id" | "revision">,
    selection: "all" | {field_path: string; rule_code: string},
  ): Promise<CombatAuthoringAiFillResult> {
    const scope = selection === "all" ? {scope: "all"} : {
      scope: "current", issue_scope: {field_path: selection.field_path, rule_code: selection.rule_code},
    };
    return request(
      `/combat-designer/authoring-drafts/${encodeURIComponent(draft.draft_id)}/fill-from-ai`,
      {method: "POST", body: JSON.stringify({expected_revision: draft.revision, ...scope, confirmed_fill: true})},
      (value): value is CombatAuthoringAiFillResult =>
        isRecord(value) && isCombatAuthoringDraftRecord(value.draft)
        && value.draft.draft_id === draft.draft_id && value.draft.character_id === draft.character_id
        && value.draft.validation.revision === value.draft.revision
        && Array.isArray(value.filled) && value.filled.every(item => typeof item === "string")
        && Array.isArray(value.skipped) && value.skipped.every(item => typeof item === "string")
        && ((value.status === "FILLED" && value.filled.length > 0 && value.draft.revision > draft.revision)
          || (value.status === "UNCHANGED" && !value.filled.length && value.draft.revision === draft.revision)),
      "COMBAT_AUTHORING_AI_FILL_INVALID",
    );
  },

  getCombatAuthoringReviewRepair(runId: string): Promise<CombatAuthoringReviewRepairPreview | null> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/review-repair`,
      {method: "GET"},
      (value): value is CombatAuthoringReviewRepairPreview | null => value === null || isCombatAuthoringReviewRepairPreview(value),
      "COMBAT_AUTHORING_REVIEW_REPAIR_INVALID",
    );
  },

  startCombatAuthoringReviewRepair(
    runId: string,
    expectedRevision: number,
    options?: {
      batchNumericTargets?: boolean;
      allowContractSelfHeal?: boolean;
      draftId?: string;
      issueScope?: {field_path: string; rule_code: string};
      offlineSourceRunId?: string;
    },
  ): Promise<CombatAuthoringReviewRepairPreview> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/review-repair`,
      {
        method: "POST",
        body: JSON.stringify({
          expected_revision: expectedRevision,
          authorized_provider_call: !options?.offlineSourceRunId,
          ...(options?.offlineSourceRunId ? {offline_source_run_id: options.offlineSourceRunId} : {}),
          ...(options?.draftId ? {expected_draft_id: options.draftId} : {}),
          ...(options?.issueScope ? {issue_scope: options.issueScope} : {}),
          ...(options?.batchNumericTargets ? {batch_numeric_targets: true} : {}),
          ...(options?.allowContractSelfHeal ? {allow_contract_self_heal: true} : {}),
        }),
      },
      isCombatAuthoringReviewRepairPreview,
      "COMBAT_AUTHORING_REVIEW_REPAIR_INVALID",
    );
  },

  stepCombatAuthoringReviewRepair(runId: string, preview: CombatAuthoringReviewRepairPreview): Promise<CombatAuthoringReviewRepairPreview> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/review-repair/${encodeURIComponent(preview.repair_id)}/step`,
      {method: "POST", body: JSON.stringify({expected_revision: preview.expected_revision, expected_step: preview.steps.length})},
      isCombatAuthoringReviewRepairPreview,
      "COMBAT_AUTHORING_REVIEW_REPAIR_INVALID",
    );
  },

  applyCombatAuthoringReviewRepair(runId: string, preview: CombatAuthoringReviewRepairPreview): Promise<CombatAuthoringDraftRecord> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/review-repair/${encodeURIComponent(preview.repair_id)}/apply`,
      {method: "POST", body: JSON.stringify({expected_revision: preview.expected_revision, confirm_apply: true})},
      isCombatAuthoringDraftRecord,
      "COMBAT_AUTHORING_REVIEW_REPAIR_APPLY_INVALID",
    );
  },

  discardCombatAuthoringReviewRepair(runId: string, repairId: string): Promise<CombatAuthoringReviewRepairPreview> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/review-repair/${encodeURIComponent(repairId)}/discard`,
      {method: "POST"},
      isCombatAuthoringReviewRepairPreview,
      "COMBAT_AUTHORING_REVIEW_REPAIR_INVALID",
    );
  },

  proposeCombatAuthoringName(
    runId: string,
    payload: {target_type: "skill" | "constellation" | "skill_group" | "constellation_group"; target_id: string | null; expected_revision: number; style_theme: string; preference: string; naming_intent?: "NEW" | "REDESIGN" | "POLISH"; replace_attempt_id?: string; source_constellation_proposal_attempt_id?: string},
  ): Promise<NonNullable<CombatDesignerGenerationRun["authoring_name_proposals"]>[number]> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/propose-name`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is NonNullable<CombatDesignerGenerationRun["authoring_name_proposals"]>[number] =>
        isRecord(value) && typeof value.attempt_id === "string" && isRecord(value.proposal),
      "COMBAT_AUTHORING_NAME_PROPOSAL_INVALID",
    );
  },

  updateCombatAuthoringNameCandidate(
    runId: string,
    attemptId: string,
    targetId: string,
    payload: {expected_revision: number; candidate_index: number; name: string},
  ): Promise<NonNullable<CombatDesignerGenerationRun["authoring_name_proposals"]>[number]> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/name-proposals/${encodeURIComponent(attemptId)}/items/${encodeURIComponent(targetId)}`,
      {method: "PUT", body: JSON.stringify(payload)},
      (value): value is NonNullable<CombatDesignerGenerationRun["authoring_name_proposals"]>[number] =>
        isRecord(value) && typeof value.attempt_id === "string" && isRecord(value.proposal),
      "COMBAT_AUTHORING_NAME_EDIT_INVALID",
    );
  },

  applyCombatAuthoringNameSelections(
    runId: string,
    attemptId: string,
    payload: {
      expected_revision: number;
      selections: Array<{target_id: string; candidate_index?: number; decision?: "APPLY" | "KEEP_CURRENT"}>;
    },
  ): Promise<{draft: CombatAuthoringDraftRecord; generation_run: CombatDesignerGenerationRun}> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/name-proposals/${encodeURIComponent(attemptId)}/apply`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {draft: CombatAuthoringDraftRecord; generation_run: CombatDesignerGenerationRun} =>
        isRecord(value) && isCombatAuthoringDraftRecord(value.draft) && isCombatSkillKitGenerationRun(value.generation_run),
      "COMBAT_AUTHORING_NAME_BATCH_APPLY_INVALID",
    );
  },

  applyCombatAuthoringName(
    runId: string,
    attemptId: string,
    payload: {target_id: string; candidate_index: number; expected_revision: number},
  ): Promise<{draft: CombatAuthoringDraftRecord; generation_run: CombatDesignerGenerationRun}> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/authoring-draft/name-proposals/${encodeURIComponent(attemptId)}/apply`,
      {method: "POST", body: JSON.stringify(payload)},
      (value): value is {draft: CombatAuthoringDraftRecord; generation_run: CombatDesignerGenerationRun} =>
        isRecord(value) && isCombatAuthoringDraftRecord(value.draft) && isCombatSkillKitGenerationRun(value.generation_run),
      "COMBAT_AUTHORING_NAME_APPLY_INVALID",
    );
  },

  getLatestCombatSkillKitGenerationRun(characterId: string, recovery?: {draftId: string | null; sourceFingerprint: string}): Promise<CombatDesignerGenerationRun | null> {
    const params = new URLSearchParams({character_id: characterId});
    if (recovery) {
      params.set("generation_contract", "combat_designer_v6_unified");
      params.set("source_fingerprint", recovery.sourceFingerprint);
      if (recovery.draftId) params.set("authoring_draft_id", recovery.draftId);
    }
    return request(`/combat-designer/ai/generation-runs/latest?${params}`, {method: "GET"}, (value): value is CombatDesignerGenerationRun | null => value === null || isCombatSkillKitGenerationRun(value), "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  cancelCombatSkillKitGenerationRun(runId: string): Promise<CombatDesignerGenerationRun> {
    return request(`/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/cancel`, {method: "POST"}, isCombatSkillKitGenerationRun, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  resumeCombatSkillKitGenerationRun(
    runId: string, revision?: number, source?: CombatDesignerGenerationRun["reusable_skills"],
  ): Promise<CombatDesignerGenerationRun> {
    const body = JSON.stringify({
      expected_revision: revision,
      reuse_skills: source && {run_id: source.run_id, revision: source.revision},
    });
    return request(`/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/resume`, {method: "POST", body}, isCombatSkillKitGenerationRun, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  replayCombatSkillKitNumericStage(runId: string): Promise<CombatDesignerGenerationRun> {
    return request(`/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/replay-stage-c`, {method: "POST"}, isCombatSkillKitGenerationRun, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  replayCombatSkillKitStage(
    runId: string,
    stage: "core_concept" | "skill_mechanics" | "numeric_constellations",
    rebuildGrowthFromAnchors = false,
  ): Promise<CombatDesignerGenerationRun> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/replay-stage`,
      {method: "POST", body: JSON.stringify({stage, ...(rebuildGrowthFromAnchors ? {rebuild_growth_from_anchors: true} : {})})},
      isCombatSkillKitGenerationRun,
      "COMBAT_SKILLKIT_GENERATION_RUN_INVALID",
    );
  },

  getCombatSkillKitStageBRepairWorkspace(runId: string): Promise<CombatSkillKitStageBRepairWorkspace> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-b-repair`,
      {method: "GET"},
      isStageBRepairWorkspace,
      "COMBAT_SKILLKIT_STAGE_B_REPAIR_INVALID",
    );
  },

  saveCombatSkillKitStageBRepairWorkspace(
    runId: string,
    payload: {
      expected_run_revision: number;
      expected_repair_revision: number;
      source_digest: string;
      base_digest: string;
      working_proposal: Record<string, unknown>;
    },
  ): Promise<CombatSkillKitStageBRepairWorkspace> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-b-repair`,
      {method: "PUT", body: JSON.stringify(payload)},
      isStageBRepairWorkspace,
      "COMBAT_SKILLKIT_STAGE_B_REPAIR_INVALID",
    );
  },

  validateCombatSkillKitStageBRepairWorkspace(
    runId: string,
    payload: {run_revision: number; repair_revision: number; working_digest: string},
  ): Promise<CombatSkillKitStageBRepairWorkspace> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-b-repair/validate`,
      {method: "POST", body: JSON.stringify(payload)},
      isStageBRepairWorkspace,
      "COMBAT_SKILLKIT_STAGE_B_REPAIR_INVALID",
    );
  },

  applyCombatSkillKitStageBRepairWorkspace(
    runId: string,
    payload: {
      confirmed: boolean;
      expected_run_revision: number;
      expected_repair_revision: number;
      working_digest: string;
    },
  ): Promise<CombatDesignerGenerationRun> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-b-repair/apply`,
      {method: "POST", body: JSON.stringify(payload)},
      isCombatSkillKitGenerationRun,
      "COMBAT_SKILLKIT_GENERATION_RUN_INVALID",
    );
  },

  getCombatSkillKitStageCRepairWorkspace(runId: string): Promise<CombatSkillKitStageCRepairWorkspace> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-c-repair`,
      {method: "GET"},
      isStageCRepairWorkspace,
      "COMBAT_SKILLKIT_STAGE_C_REPAIR_INVALID",
    );
  },

  saveCombatSkillKitStageCRepairWorkspace(
    runId: string,
    payload: {
      expected_run_revision: number;
      expected_repair_revision: number;
      source_digest: string;
      base_digest: string;
      working_proposal: Record<string, unknown>;
    },
  ): Promise<CombatSkillKitStageCRepairWorkspace> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-c-repair`,
      {method: "PUT", body: JSON.stringify(payload)},
      isStageCRepairWorkspace,
      "COMBAT_SKILLKIT_STAGE_C_REPAIR_INVALID",
    );
  },

  validateCombatSkillKitStageCRepairWorkspace(
    runId: string,
    payload: {run_revision: number; repair_revision: number; working_digest: string},
  ): Promise<CombatSkillKitStageCRepairWorkspace> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-c-repair/validate`,
      {method: "POST", body: JSON.stringify(payload)},
      isStageCRepairWorkspace,
      "COMBAT_SKILLKIT_STAGE_C_REPAIR_INVALID",
    );
  },

  applyCombatSkillKitStageCRepairWorkspace(
    runId: string,
    payload: {
      confirmed: boolean;
      expected_run_revision: number;
      expected_repair_revision: number;
      working_digest: string;
    },
  ): Promise<CombatDesignerGenerationRun> {
    return request(
      `/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/stage-c-repair/apply`,
      {method: "POST", body: JSON.stringify(payload)},
      isCombatSkillKitGenerationRun,
      "COMBAT_SKILLKIT_GENERATION_RUN_INVALID",
    );
  },

  deleteCombatSkillKitDiagnosticArtifact(runId: string): Promise<CombatDesignerGenerationRun> {
    return request(`/combat-designer/ai/generation-runs/${encodeURIComponent(runId)}/diagnostic-artifact`, {method: "DELETE"}, isCombatSkillKitGenerationRun, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
  },

  previewCombatSkillKitWriteback(draftId: string, expectedRevision: number): Promise<Record<string, unknown>> {
    return request(`/combat-designer/drafts/${encodeURIComponent(draftId)}/writeback-preview`, {method: "POST", body: JSON.stringify({expected_revision: expectedRevision})}, (value): value is Record<string, unknown> => isRecord(value) && value.schema_version === "combat-skillkit-writeback-preview/2.0", "COMBAT_SKILLKIT_WRITEBACK_PREVIEW_INVALID");
  },

  writebackCombatSkillKit(draftId: string, expectedRevision: number, confirmation: string): Promise<CombatSkillKitWritebackResponse> {
    return request(`/combat-designer/drafts/${encodeURIComponent(draftId)}/writeback`, {method: "POST", body: JSON.stringify({expected_revision: expectedRevision, confirmation})}, (value): value is CombatSkillKitWritebackResponse => isRecord(value) && value.schema_version === "combat-skillkit-writeback-result/2.0" && typeof value.character_id === "string" && isCombatKit(value.kit) && typeof value.source_fingerprint === "string" && typeof value.source_status === "string", "COMBAT_SKILLKIT_WRITEBACK_RESULT_INVALID");
  },

  listReferenceCharacters(filters: {q?: string; ip?: string; combat_role?: string} = {}): Promise<ReferenceCharacterListResponse> {
    const params = new URLSearchParams();
    if (filters.q) params.set("q", filters.q);
    if (filters.ip) params.set("ip", filters.ip);
    if (filters.combat_role) params.set("combat_role", filters.combat_role);
    const suffix = params.toString() ? `?${params.toString()}` : "";
    return request(`/reference-characters${suffix}`, {method: "GET"}, isReferenceListResponse, "REFERENCE_CHARACTER_LIST_INVALID");
  },

  getReferenceCharacter(referenceId: string): Promise<ReferenceCharacterDetailResponse> {
    return request(`/reference-characters/${encodeURIComponent(referenceId)}`, {method: "GET"}, isReferenceDetailResponse, "REFERENCE_CHARACTER_DETAIL_INVALID");
  },

  listCanonEntities(filters: {q?: string; type?: CanonEntityType} = {}): Promise<CanonEntityListResponse> {
    const params = new URLSearchParams();
    if (filters.q) params.set("q", filters.q);
    if (filters.type) params.set("type", filters.type);
    const suffix = params.toString() ? `?${params.toString()}` : "";
    return request(`/canon/entities${suffix}`, {method: "GET"}, isCanonListResponse, "CANON_ENTITY_LIST_INVALID");
  },

  getCanonEntity(entityId: string): Promise<CanonEntityDetailResponse> {
    return request(`/canon/entities/${encodeURIComponent(entityId)}`, {method: "GET"}, isCanonDetailResponse, "CANON_ENTITY_DETAIL_INVALID");
  },

  listSavedCharacters(): Promise<SavedCharacterListResponse> {
    return request("/saved-characters", {method: "GET"}, isSavedCharacterListResponse, "SAVED_CHARACTER_LIST_INVALID");
  },

  openSavedCharacter(characterId: string): Promise<SavedCharacter> {
    return request(`/saved-characters/${encodeURIComponent(characterId)}`, {method: "GET"}, isSavedCharacter, "SAVED_CHARACTER_RESPONSE_INVALID");
  },

  createSavedCharacter(payload: SavedCharacterSaveRequest): Promise<SavedCharacterSaveResponse> {
    return request("/saved-characters", {method: "POST", body: JSON.stringify(payload)}, isSavedCharacterSaveResponse, "SAVED_CHARACTER_SAVE_RESPONSE_INVALID");
  },

  updateSavedCharacter(characterId: string, payload: SavedCharacterSaveRequest): Promise<SavedCharacterSaveResponse> {
    return request(`/saved-characters/${encodeURIComponent(characterId)}`, {method: "PUT", body: JSON.stringify(payload)}, isSavedCharacterSaveResponse, "SAVED_CHARACTER_SAVE_RESPONSE_INVALID");
  },
};

export async function waitForLiveJob(
  accepted: LiveJobAccepted,
  getStatus: (jobId: string, signal?: AbortSignal) => Promise<LiveJobStatusResponse>,
  signal?: AbortSignal,
  isCurrent: () => boolean = () => true,
  onStatus?: (status: LiveJobStatusResponse) => void,
): Promise<LiveJobStatusResponse> {
  const deadline = Date.now() + LIVE_JOB_CLIENT_TIMEOUT_MS;
  while (true) {
    const status = await getStatus(accepted.job_id, signal);
    if (!isCurrent() || signal?.aborted) {
      throw new ApiClientError(
        {error: {code: "CLIENT_ABORTED", message: "The live request was cancelled.", stage: "client", retryable: false, details: {}, audit: null}},
        0,
      );
    }
    onStatus?.(status);
    if (status.status === "SUCCEEDED" || status.status === "FAILED") return status;
    if (Date.now() >= deadline) {
      throw new ApiClientError(
        {error: {code: "CLIENT_TIMEOUT", message: "生成请求超出浏览器等待时间。", stage: "client", retryable: true, details: {}, audit: null}},
        504,
      );
    }
    await new Promise((resolve) => setTimeout(resolve, Math.max(accepted.poll_after_ms, 1000)));
  }
}

export const LIVE_JOB_CLIENT_TIMEOUT_MS = 620_000;
