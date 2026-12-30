export type CharacterRole =
  | "main_dps"
  | "sub_dps"
  | "support"
  | "healer"
  | "control"
  | "defense";

export type SkillFamily = CharacterRole | "basic_passive";
export type SkillMode = "active" | "passive" | "reaction";
export type SkillSlot = "primary" | "secondary" | "passive" | "utility";
export type ArtifactCompatibility =
  | "CURRENT_COMPATIBLE"
  | "REEVALUATION_RECOMMENDED"
  | "REALIGNMENT_RECOMMENDED"
  | "RECOMPILE_REQUIRED"
  | "UNSUPPORTED_VERSION"
  | "CONTEXT_PROJECTION_DRIFT";

export interface SkillArtifactVersions {
  semantic_ir_schema_version: string;
  compiler_version: string;
  canonical_skillkit_schema_version: string;
  skill_evaluator_version: string;
  character_alignment_version: string | null;
  character_context_projection_version: string | null;
}

export type LiveJobStatus = "PENDING" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED";
export type LiveJobKind = "character_generation" | "character_edit_suggestion";

export type LLMProviderName = "deepseek" | "openai" | "openai_compatible" | "opencode_go";
export type CharacterGenerationMode = "fast" | "balanced" | "deep";
export type FailoverMode = "off" | "auto" | "confirm";
export type GenerationTimeoutMode = "default" | "custom";
export type GenerationTimeoutStageKey =
  | "concept_search"
  | "concept_selector"
  | "planner"
  | "generator";

export interface GenerationTimeoutDefaults {
  mode: GenerationTimeoutMode;
  stage_seconds: Record<GenerationTimeoutStageKey, number>;
  total_seconds: number | null;
  initial_search_extension_seconds: number;
  initial_search_extension_models: string[];
}

export interface GenerationTimeoutLimits {
  stage_min_seconds: number;
  stage_max_seconds: number;
  total_min_seconds: number;
  total_max_seconds: number;
  transport_hard_cap_seconds: number;
  generator_stage_budget_seconds: number;
}

export type FailoverTriggerKey =
  | "reasoning_budget_exhausted"
  | "full_attempt_timeout"
  | "rate_limited"
  | "server_error"
  | "connection_failure"
  | "quota_or_balance"
  | "output_truncation"
  | "context_length";

export interface ProviderCooldown {
  trigger: string;
  label: string;
  remaining_seconds: number;
}

export interface GenerationReasoningMode {
  stage: "concept_search" | "concept_selector" | "planner" | "generator";
  label: string;
  requested_effort: string;
  effective_thinking_mode: string;
  effective_reasoning_effort: string | null;
  effective_max_output_tokens: number | null;
  fallback_reason: string | null;
  note: string;
}

export interface LLMProviderOption {
  id: LLMProviderName;
  label: string;
  requires_base_url: boolean;
  known_transport_models: string[];
  supports_chat_completions: boolean;
}

export interface LLMProviderSettingsResponse {
  schema_version: "web-llm-provider-settings/0.1";
  configuration_source: "user_settings" | "environment" | "unconfigured";
  configuration_status: "ready" | "missing_credentials" | "needs_configuration" | "invalid";
  provider: string | null;
  model: string | null;
  base_url: string | null;
  api_key_configured: boolean;
  api_key_masked: string | null;
  credential_source: "user_settings" | "environment" | "missing" | "unavailable";
  error_code: string | null;
  providers: LLMProviderOption[];
  generation_mode?: CharacterGenerationMode;
  reasoning_modes?: GenerationReasoningMode[];
  fallback_enabled?: boolean;
  fallback_provider?: string | null;
  fallback_model?: string | null;
  fallback_base_url?: string | null;
  fallback_api_key_configured?: boolean;
  fallback_api_key_masked?: string | null;
  fallback_credential_source?: "user_settings" | "environment" | "missing" | "unavailable";
  fallback_error_code?: string | null;
  fallback_generation_mode?: CharacterGenerationMode;
  fallback_reasoning_modes?: GenerationReasoningMode[];
  failover_mode?: FailoverMode;
  failover_triggers?: Partial<Record<FailoverTriggerKey, boolean>>;
  failover_cost_notice?: string;
  generation_timeout_mode?: GenerationTimeoutMode;
  generation_timeout_stage_seconds?: Partial<Record<GenerationTimeoutStageKey, number>>;
  generation_timeout_total_seconds?: number | null;
  generation_timeout_defaults?: GenerationTimeoutDefaults;
  generation_timeout_limits?: GenerationTimeoutLimits;
  generation_timeout_note?: string;
  generation_timeout_overflow_note?: string;
  generation_timeout_default_note?: string;
  primary_cooldown?: ProviderCooldown | null;
  fallback_cooldown?: ProviderCooldown | null;
}

export interface CombatProviderBudgetStatus {
  schema_version: "combat-provider-budget-status/1.0";
  guard_version: string;
  guard_enabled: boolean;
  ready: boolean;
  provider: string;
  model: string;
  configuration_error: string | null;
  max_transport_attempts: number;
  max_attempts_per_logical_call: number;
  stage_b_max_auto_repairs: number;
  output_token_budgets: {
    stage_a: number;
    stage_b_mechanics: number;
    stage_b_initial_values: number;
    stage_c: number;
  };
  cost_estimate: "UNKNOWN";
}

export interface LLMProviderSettingsUpdate {
  provider: LLMProviderName;
  model: string;
  base_url?: string | null;
  api_key?: string;
  clear_api_key?: boolean;
  generation_mode?: CharacterGenerationMode;
  fallback_enabled?: boolean;
  fallback_provider?: LLMProviderName | null;
  fallback_model?: string | null;
  fallback_base_url?: string | null;
  fallback_api_key?: string;
  fallback_clear_api_key?: boolean;
  fallback_generation_mode?: CharacterGenerationMode;
  failover_mode?: FailoverMode;
  failover_triggers?: Partial<Record<FailoverTriggerKey, boolean>>;
  generation_timeout_mode?: GenerationTimeoutMode;
  generation_timeout_stage_seconds?: Partial<Record<GenerationTimeoutStageKey, number | null>>;
  generation_timeout_total_seconds?: number | null;
}

export interface LLMProviderConnectionTestRequest {
  provider: LLMProviderName;
  model: string;
  base_url?: string | null;
  api_key?: string;
  target?: "primary" | "fallback";
}

export interface LLMCooldownResetRequest {
  route: "all" | "primary" | "fallback";
}

export interface LLMProviderConnectionTestResponse {
  outcome: "SUCCEEDED" | "FAILED";
  code: string;
  message: string;
  provider: string;
  model: string;
  elapsed_ms: number;
  request_id: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
}

export interface LiveJobAccepted {
  schema_version: "web-live-job/0.2";
  job_id: string;
  kind: LiveJobKind;
  status: LiveJobStatus;
  provider: string;
  model: string;
  poll_after_ms: number;
}

export interface LiveJobFailover {
  state: string | null;
  stage: string | null;
  trigger: string | null;
  trigger_label: string | null;
  primary_provider: string | null;
  primary_model: string | null;
  fallback_provider: string | null;
  fallback_model: string | null;
  reason: string | null;
  primary_failure_code: string | null;
  fallback_failure_code: string | null;
  confirmation_required: boolean;
}

export interface LiveJobStatusResponse {
  schema_version: "web-live-job/0.2";
  job_id: string;
  kind: LiveJobKind;
  status: LiveJobStatus;
  provider: string;
  model: string;
  elapsed_ms: number;
  current_phase?: string | null;
  result: CharacterGenerationApiResponse | SavedCharacterDraftProposalRecord | null;
  error: ApiErrorBody | null;
  failed_stage?: string | null;
  resume_available?: boolean;
  resume_stage?: string | null;
  failover?: LiveJobFailover | null;
  fallback_confirmation_required?: boolean;
}

export interface CharacterEditSuggestionJobRequest {
  naming_intent?: "REDESIGN" | "POLISH";
  expected_revision: number;
  request_id?: string;
  request: string;
  fields: ExistingCharacterEditField[];
}

export type ExistingCharacterEditField =
  | "name"
  | "occupation"
  | "design_pitch"
  | "personality"
  | "story_hook"
  | "ability_concept"
  | "background"
  | "relationship_ideas"
  | "knowledge_scope"
  | "weapon_design";

export interface CharacterKitStructuralFinding {
  code: string;
  field_path: string;
  message: string;
  blocking: boolean;
}

export interface CharacterKitStructuralValidation {
  status: "PASS" | "FAIL";
  blocking: boolean;
  findings: CharacterKitStructuralFinding[];
}

export interface SkillArtifactIdentity {
  artifact_digest: string;
  canonical_schema_version: string;
  artifact_kind: "skill_design";
}

export interface CompilerProvenanceEntry {
  canonical_path: string;
  source_kind: string;
  source_path?: string;
  rule_id?: string;
}

export interface SkillArtifactProvenance {
  compiler_provenance: {
    compiler_version: string;
    entries: CompilerProvenanceEntry[];
  };
  run_id: string | null;
  provider: string | null;
  model: string | null;
}

export interface SkillArtifactFinding {
  code: string;
  field_path: string;
  blocking: boolean;
  repairable: boolean;
  evidence_refs: string[];
  authorized_paths: string[];
  priority: number;
}

export interface SkillArtifactEvaluation {
  outcome: "PASS" | "REPAIR" | "FAIL";
  blocking: boolean;
  repair_allowed: boolean;
  findings: SkillArtifactFinding[];
  candidate_digest: string;
  context_digest: string;
  report_digest: string;
  base_digest: string;
  finding_codes: string[];
}

export interface SkillDesignArtifactTransport {
  artifact_contract_version: string;
  identity: SkillArtifactIdentity;
  versions: SkillArtifactVersions;
  semantic_source: Record<string, unknown>;
  semantic_source_digest: string;
  canonical_artifact: Record<string, unknown>;
  original_evaluation: SkillArtifactEvaluation;
  provenance: SkillArtifactProvenance;
}

export interface CharacterSkillArtifactBinding {
  binding_contract_version: string;
  artifact_digest: string;
  source_context_fingerprint: string;
  alignment: CharacterSkillAlignmentResult;
  alignment_version: string;
  character_context_projection_version: string;
}

export interface CharacterSkillAssociation {
  association_id: string;
  artifact: SkillDesignArtifactTransport;
  binding: CharacterSkillArtifactBinding;
  artifact_compatibility: ArtifactCompatibility;
  slot: SkillSlot;
  order: number;
  family: SkillFamily;
  mode: SkillMode;
  display_summary: string;
}

export interface CharacterSkillEvidence {
  role: string;
  operation: string;
  family: string;
  mode: string;
  artifact_paths: string[];
  centrality: string | null;
}

export interface CharacterSkillAlignmentFinding {
  code: string;
  kind: "supporting_evidence" | "missing_evidence" | "direct_contradiction" | "not_evaluated";
  blocking: boolean;
  character_role: string | null;
  skill_evidence: CharacterSkillEvidence[];
  field_path: string;
  artifact_path: string | null;
  message: string;
}

export interface CharacterSkillAlignmentResult {
  status: "PASS" | "FAIL" | "PARTIAL" | "NOT_EVALUATED";
  coverage: "primary" | "secondary" | "none" | "not_evaluated";
  findings: CharacterSkillAlignmentFinding[];
  blocking: boolean;
  summary: string;
  artifact_digest: string | null;
  source_context_fingerprint: string;
  skill_roles: string[];
  evidence: CharacterSkillEvidence[];
}

export interface CombatRoleProfile {
  primary_role: CharacterRole | null;
  secondary_roles: CharacterRole[];
}

export interface CharacterAffiliationContext {
  faction_id: string;
  name: string;
  faction_type: string;
  summary: string;
  typical_roles: string[];
  semantic_terms: string[];
  division_names: string[];
}

export interface CharacterGenerationRequest {
  brief: string;
  hard_constraints: string[];
  soft_preferences: string[];
  forbidden_elements: string[];
  desired_connections: string[];
  request_id?: string | null;
  combat_role_profile?: CombatRoleProfile | null;
  concept_batch_id?: string | null;
  selected_concept_seed?: ConceptCandidate | null;
  concept_candidates?: ConceptCandidate[];
  resolved_intent?: Record<string, unknown> | null;
}

export interface ConceptCandidate {
  concept_id: string;
  one_line_identity: string;
  dramatic_axis: string;
  character_contradiction: string;
  player_hook: string;
  relationship_axis: string;
  gameplay_fantasy: string;
  // Optional because proposals saved before the concept-level bias slot existed
  // do not carry it.
  bias_rule?: string;
  visual_anchor: string;
  differentiation_basis: string[];
  major_risk: string;
  status: "PROPOSED" | "SELECTED";
  source: "PLANNER_PROPOSAL";
}

export interface ConceptSelection {
  selected_concept_id: string;
  selection_reasons: string[];
  tradeoffs: string[];
  preserve_elements: string[];
  rejected_reasons: string[];
}

export interface CanonBasis {
  source_id: string;
  supports: string[];
  source_type: string | null;
}

export interface Relationship {
  target_id: string | null;
  description: string | null;
  status: string | null;
  type: string | null;
}

export interface StoryLink {
  target_id: string;
  relation: string;
  status: string;
}

export interface CharacterWeaponDesign {
  name: string;
  form: string;
  category: string;
  operation: string;
  combat_expression: string;
  special_properties: string;
  character_connection: string;
  limitations: string;
  design_status?: "UNREVIEWED" | "CONFIRMED";
}

export interface CharacterDraft {
  draft_id: string;
  status: string;
  name: string;
  canonical_character_id: string | null;
  legal_age_status: "minor" | "adult" | "unknown";
  gender: string | null;
  faction_id: string | null;
  occupation: string;
  social_role: string;
  combat_role_profile: CombatRoleProfile;
  weapon_design?: CharacterWeaponDesign | null;
  design_pitch: string;
  personality: string[];
  background: string;
  story_hook: string;
  relationships: Relationship[];
  ability_concept: string;
  knowledge_scope: string;
  canon_basis: CanonBasis[];
  new_design_elements: string[];
  open_questions: string[];
  constraint_notes: string[];
  story_link: StoryLink | null;
  proposed_new_content: string[];
}

export interface CharacterIntent {
  role_type: string;
  rarity: number | null;
  target_audience: string;
  personality_keywords: string[];
  design_goals: string[];
  forbidden_patterns: string[];
  element: string | null;
  raw_request: string;
  combat_role_profile: CombatRoleProfile;
}

export interface CharacterPlan {
  parsed_intent: CharacterIntent;
  combat_role_profile: CombatRoleProfile;
  generation_constraints: string[];
  recommended_traits: string[];
  expected_affiliation_id?: string | null;
  affiliation_context?: CharacterAffiliationContext | null;
}

export type ValidatorStatus = "passed" | "warning" | "failed" | "not_available";

export interface ValidatorResult {
  name: string;
  status: ValidatorStatus;
  code: string | null;
  severity: string | null;
  blocking: boolean | null;
  field_path: string | null;
  message: string;
  evidence_ids: string[];
}

export interface RepairSummary {
  repair_performed: boolean;
  repair_attempts: number;
  status: string;
  repair_succeeded: boolean;
  changed_fields: string[];
  initial_status: string;
  final_status: string;
  failure_code: string | null;
}

export interface PipelineStep {
  id: string;
  label: string;
  status: "passed" | "failed" | "repaired" | "skipped";
  detail: string | null;
}

export interface ModelUsage {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  cached_input_tokens?: number | null;
  cache_miss_input_tokens?: number | null;
  reasoning_tokens?: number | null;
  visible_output_tokens?: number | null;
}

export interface ModelAttempt {
  attempt_number: number;
  outcome: string;
  latency_ms: number | null;
  error_code: string | null;
  provider_request_id: string | null;
  http_status: number | null;
  finish_reason: string | null;
  usage: ModelUsage | null;
  effective_attempt_timeout_ms?: number | null;
  attempt_latency_ms?: number | null;
  retry_wait_ms?: number | null;
  time_to_first_token_ms?: number | null;
  provider_queue_ms?: number | null;
  effective_thinking_mode?: string | null;
  effective_reasoning_effort?: string | null;
  effective_max_output_tokens?: number | null;
  timeout_classification?: string | null;
  retry_stop_reason?: string | null;
}

export interface ModelUsageSummary {
  invocation_count: number;
  reported_usage_count: number;
  known_input_tokens: number | null;
  known_output_tokens: number | null;
  known_total_tokens: number | null;
  complete: boolean;
  cached_input_tokens?: number | null;
  cache_miss_input_tokens?: number | null;
  reasoning_tokens?: number | null;
  visible_output_tokens?: number | null;
}

export interface ModelInvocation {
  provider: string;
  model: string;
  turn_number: number;
  outcome: string;
  latency_ms: number | null;
  retry_count: number;
  finish_reason: string | null;
  tool_call_count: number;
  usage: ModelUsage | null;
  purpose: string;
  response_contract: string | null;
  provider_status_code: number | null;
  provider_retryable: boolean | null;
  provider_request_id: string | null;
  retry_after_seconds?: number | null;
  suggested_wait_seconds?: number | null;
  rate_limit_category?: string | null;
  attempts: ModelAttempt[];
  upstream_status: number | null;
  upstream_error_type: string | null;
  upstream_error_code: string | null;
  upstream_error_param: string | null;
  effective_thinking_mode?: string | null;
  effective_reasoning_effort?: string | null;
  effective_max_output_tokens?: number | null;
  attempt_latency_ms?: number | null;
  retry_wait_ms?: number | null;
  time_to_first_token_ms?: number | null;
  provider_queue_ms?: number | null;
  timeout_classification?: string | null;
  retry_stop_reason?: string | null;
  logical_stage?: string | null;
  route_role?: string | null;
  failover_trigger?: string | null;
  failover_count?: number | null;
  original_provider?: string | null;
  original_model?: string | null;
  attempt_index?: number | null;
  resumed_from_checkpoint?: boolean | null;
}

export interface ContractRecovery {
  status: string;
  attempted: boolean;
  missing_required: string[];
  unknown_fields: string[];
  invalid_fields: string[];
  recovered_fields: string[];
  discarded_unknown_fields: string[];
}

export interface ToolAudit {
  round: number;
  tool_name: string;
  result_status: string;
  source_ids: string[];
  denied_requested_ids: string[];
  resolver_reason_code: string | null;
}

export interface GenerationAudit {
  request_id: string;
  tool_rounds: number;
  tool_calls: ToolAudit[];
  source_ids: string[];
  reference_ids: string[];
  normalized_fields: string[];
  contract_recovery: ContractRecovery;
}

export interface Combat {
  combat_role_profile: CombatRoleProfile;
  skill_shadow_available: boolean;
  skill_shadow_status: string;
  skill_summary: string | null;
  skill_evaluation: Record<string, unknown> | null;
}

export interface RawCharacterResult {
  draft: Record<string, unknown>;
  plan: Record<string, unknown> | null;
  generation_audit: Record<string, unknown>;
  authoring_audit: Record<string, unknown>;
}

export interface CharacterGenerationResponse {
  schema_version: "web-character-generation/0.1";
  status: "completed";
  request: CharacterGenerationRequest;
  draft: CharacterDraft;
  plan: CharacterPlan | null;
  combat: Combat;
  canon_basis: CanonBasis[];
  validators: ValidatorResult[];
  repair: RepairSummary;
  model_invocations: ModelInvocation[];
  usage_summary?: ModelUsageSummary;
  pipeline: PipelineStep[];
  audit: GenerationAudit;
  raw_data: RawCharacterResult;
}

export interface ProposalFieldIssue {
  field_path: string;
  code: string;
  expected_type: string | null;
}

export interface CharacterDraftProposal {
  draft_id: string;
  proposal_version: "character_draft_proposal_v1";
  mode: "NEW_CHARACTER" | "EXISTING_CHARACTER_EDIT";
  generation_status: "GENERATED_DRAFT" | "REJECTED" | null;
  review_status: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";
  canon_status: "NOT_RUN" | "PASSED" | "WARNING" | "FAILED";
  edit_context: CharacterDraftEditContext | null;
  frozen_name: string | null;
  name: string | null;
  legal_age_status: "minor" | "adult" | "unknown";
  gender: string | null;
  playable: boolean | null;
  rarity: "A" | "S" | null;
  faction_id: string | null;
  combat_role_profile: CombatRoleProfile;
  weapon_design?: CharacterWeaponDesign | null;
  occupation: string | null;
  social_role: string | null;
  design_pitch: string | null;
  personality: string[];
  background: string | null;
  story_hook: string | null;
  ability_concept: string | null;
  knowledge_scope: string | null;
  relationship_ideas: string[];
  visual_direction: string | null;
  missing_fields: string[];
  optional_missing_fields: string[];
  field_issues: ProposalFieldIssue[];
  unmapped_fields: Record<string, unknown>;
  normalized_fields: string[];
  new_design_fields: string[];
}

export interface CharacterEditProposalHistory {
  proposal_id: string;
  request: string;
  scope: string[];
  suggested_changes: Record<string, unknown>;
  proposal_only_changes: Record<string, unknown>;
  field_decisions: Record<string, "PENDING" | "ACCEPTED" | "REJECTED">;
  decision: "PENDING" | "ACCEPTED" | "REJECTED";
  created_at: string;
  naming_intent?: "NEW" | "REDESIGN" | "POLISH" | null;
  original_name?: string | null;
  name_candidates?: Array<{name: string; rationale: string; direction: string}>;
  naming_warnings?: string[];
  name_edits?: Array<Record<string, unknown>>;
}

export interface CharacterEditRevisionHistory {
  revision: number;
  saved_at: string;
  accepted_changes: Record<string, unknown>;
  proposal_only_changes: Record<string, unknown>;
}

export interface CharacterEditFormalUpdate {
  status: "PENDING" | "APPLIED" | "FAILED";
  attempt_id: string;
  source_fingerprint_before: string;
  patch_digest: string;
  source_fingerprint_after: string | null;
  updated_fields: string[];
  canon_status: "NOT_RUN" | "PASSED" | "WARNING";
  error_code: string | null;
  updated_at: string;
}

export interface CharacterDraftEditContext {
  target_character_id: string;
  target_name: string;
  source_fingerprint: string;
  accepted_changes: Record<string, unknown>;
  proposal_only_changes: Record<string, unknown>;
  ai_history: CharacterEditProposalHistory[];
  revision_history: CharacterEditRevisionHistory[];
  formal_update?: CharacterEditFormalUpdate | null;
}

export interface ProposalNamingDesign {
  owner: "PLANNER" | "USER_SPECIFIED";
  selected_name: string;
  selected_candidate_id: string;
  selection_reasons: string[];
  candidates: Array<{
    candidate_id: string;
    name: string;
    identity_kind: string;
    identity_rationale: string;
    naming_style: string;
    cultural_inspiration: string;
    phonetic_rationale: string;
    character_alignment: string;
    tradeoffs: string;
  }>;
  rejected_candidates: Array<{candidate_id: string; name: string; reason: string}>;
  quality_observations: Array<{dimension: string; status: string; observation: string}>;
  hard_validation: string;
}

export interface CharacterGenerationProposalResponse {
  schema_version: "web-character-generation-proposal/0.1";
  status: "review_required" | "rejected";
  request: CharacterGenerationRequest;
  proposal: CharacterDraftProposal;
  plan: CharacterPlan | null;
  concept_batch_id?: string | null;
  concept_candidates?: ConceptCandidate[];
  concept_selection?: ConceptSelection | null;
  validators: ValidatorResult[];
  model_invocations: ModelInvocation[];
  usage_summary: ModelUsageSummary;
  pipeline: PipelineStep[];
  audit: Record<string, unknown> & {naming_design?: ProposalNamingDesign};
}

export type CharacterGenerationApiResponse =
  | CharacterGenerationResponse
  | CharacterGenerationProposalResponse;

export interface CharacterValidationRequest {
  request: CharacterGenerationRequest;
  draft: CharacterDraft;
}

export interface CharacterDraftProposalValidationRequest {
  request: CharacterGenerationRequest;
  proposal: CharacterDraftProposal;
  confirmation: "I_CONFIRM_PROPOSAL_REVIEW";
}

export interface CharacterDraftProposalValidationResponse {
  schema_version: "web-character-draft-proposal-validation/0.1";
  status: "REVIEW_REQUIRED" | "VALIDATED";
  missing_fields: string[];
  draft: CharacterDraft | null;
  validation: CharacterValidationResponse | null;
}

export type CharacterProposalReviewState = "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";

export interface SavedCharacterDraftProposalSummary {
  proposal_id: string;
  name: string | null;
  review_state: CharacterProposalReviewState;
  canon_status: CharacterDraftProposal["canon_status"];
  revision: number;
  created_at: string;
  updated_at: string;
  mode: "NEW_CHARACTER" | "EXISTING_CHARACTER_EDIT";
  target_character_id: string | null;
}

export interface SavedCharacterDraftProposalRecord {
  schema_version: "web-character-draft-proposal-record/0.1";
  proposal_id: string;
  review_state: CharacterProposalReviewState;
  canon_status: CharacterDraftProposal["canon_status"];
  revision: number;
  created_at: string;
  updated_at: string;
  generation: CharacterGenerationProposalResponse | null;
  proposal: CharacterDraftProposal;
  validation: CharacterDraftProposalValidationResponse | null;
  sibling_proposals_by_concept_id?: Record<string, string>;
  published_character_id?: string | null;
}

export interface SavedCharacterDraftProposalListResponse {
  schema_version: "web-character-draft-proposal-list/0.1";
  proposals: SavedCharacterDraftProposalSummary[];
  total: number;
}

export interface CharacterDraftProposalSaveRequest {
  schema_version: "web-character-draft-proposal-save/0.1";
  generation?: CharacterGenerationProposalResponse | null;
  proposal: CharacterDraftProposal;
}

export interface CharacterDraftProposalUpdateRequest {
  schema_version: "web-character-draft-proposal-save/0.1";
  expected_revision: number;
  proposal: CharacterDraftProposal;
}

export interface CharacterDraftProposalReviewRequest {
  confirmation: "I_CONFIRM_PROPOSAL_REVIEW";
}

export interface CharacterDraftProposalRejectRequest {
  expected_revision: number;
  confirmation: "I_CONFIRM_PROPOSAL_REJECTION";
}

export interface CharacterDraftProposalCanonUpdateRequest {
  expected_revision: number;
  confirmation: "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE";
}

export type ValidationStatus = "passed" | "failed";

export interface CanonValidationSummary {
  errors: number;
  warnings: number;
  infos: number;
}

export interface CanonValidation {
  status: "passed" | "warning" | "failed";
  checked_source_ids: string[];
  summary: CanonValidationSummary;
  findings: ValidatorResult[];
}

export interface ValidationSummary {
  status: ValidationStatus;
  blocking: boolean;
  validator_count: number;
  failed_count: number;
  warning_count: number;
}

export interface CharacterValidationResponse {
  schema_version: "web-character-validation/0.1";
  status: ValidationStatus;
  request_id: string;
  draft_id: string;
  validators: ValidatorResult[];
  canon: CanonValidation;
  combat: CombatRoleProfile;
  pipeline: PipelineStep[];
  summary: ValidationSummary;
}

export interface SavedCharacterRevision {
  revision_id: string;
  kind: "GENERATED" | "EDITED";
  parent_revision_id: string | null;
  created_at: string;
  is_current: boolean;
}

export interface SavedCharacterSummary {
  character_id: string;
  display_name: string | null;
  current_revision_id: string;
  revision_count: number;
  revision_kind: "GENERATED" | "EDITED";
  created_at: string;
  updated_at: string;
  has_kit: boolean;
  skill_count: number;
}

export interface SavedCharacterHistorySummary {
  report_family: "skill_evaluation" | "alignment" | "role_coverage";
  report_id: string;
  created_at: string;
  target: string;
  version: string;
  status: string;
}

export interface SavedCharacterDerivedState {
  freshness_by_association_id: Record<string, "current" | "stale">;
  compatibility_by_association_id: Record<string, string>;
  structural_validation: CharacterKitStructuralValidation | null;
}

export interface SavedCharacter {
  character_id: string;
  current_revision_id: string;
  current_kit_assignment_id: string | null;
  created_at: string;
  updated_at: string;
  revision: SavedCharacterRevision;
  draft: CharacterDraft;
  request: CharacterGenerationRequest;
  plan: CharacterPlan | null;
  associations: CharacterSkillAssociation[];
  kit: Record<string, unknown> | null;
  derived: SavedCharacterDerivedState;
  history: SavedCharacterHistorySummary[];
}

export interface SavedCharacterListResponse {
  schema_version: "web-saved-character-list/0.1";
  characters: SavedCharacterSummary[];
  total: number;
}

export interface SavedCharacterSaveRequest {
  schema_version: "web-saved-character-save/0.1";
  request: CharacterGenerationRequest;
  draft: CharacterDraft;
  plan: CharacterPlan | null;
  associations: CharacterSkillAssociation[];
  expected_current_revision_id?: string | null;
  expected_current_kit_assignment_id?: string | null;
}

export interface SavedCharacterSaveResponse {
  schema_version: "web-saved-character-save/0.1";
  saved: SavedCharacter;
}

export interface HealthResponse {
  status: "ok";
  service: string;
  api_version: string;
  character_generation_available: boolean;
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  ready: boolean;
  service_instance_id: string;
  project_fingerprint: string;
  database_fingerprint: string;
  database_configured_path: string;
  database_opened_path: string | null;
  database_file_identity: string | null;
  database_schema_version: number | null;
  database_readable: boolean;
  database_source_mode: "explicit" | "environment" | "default" | "scheduled_snapshot";
  diagnostic_id: string | null;
}

export type PDFExportSourceKind = "CANON" | "DRAFT" | "AUTHORING_DRAFT";

export interface PDFExportDraftSource {
  draft_id: string;
  revision: number;
  updated_at: string;
  name: string;
  available: boolean;
  reason: string | null;
  source_changed?: boolean;
  run_id?: string | null;
  draft_status?: string;
  product_status?: string;
  canon_finalized?: boolean;
  source_compatibility?: string | null;
}

export interface PDFExportFormalSource {
  available: boolean;
  label: "正式 Canon";
  source_fingerprint?: string | null;
  design_version?: string | null;
  reason: string | null;
}

export interface PDFExportSourcesResponse {
  schema_version: "web-pdf-export-sources/0.1";
  character_id: string;
  display_name: string;
  character: {
    formal: PDFExportFormalSource;
    drafts: PDFExportDraftSource[];
  };
  combat: {
    formal: PDFExportFormalSource;
    drafts: PDFExportDraftSource[];
    authoring_drafts: PDFExportDraftSource[];
    reason: string | null;
  };
}

export interface PDFExportRequest {
  character_id: string;
  include_character: boolean;
  include_combat: boolean;
  character_source: "CANON" | "DRAFT" | null;
  character_draft_id: string | null;
  combat_source: PDFExportSourceKind | null;
  combat_draft_id: string | null;
}

export type CombatSkillSlotV2 = "basic_attack" | "passive" | "e" | "q" | "support" | "r";
export type CombatSkillStatusV2 = "DEFINED" | "UNRESOLVED" | "NO_SKILL";

export interface CombatSkillV2 {
  status: CombatSkillStatusV2;
  name: string | null;
  description: string;
  input_type: string | null;
  conditions: Record<string, unknown>[];
  target: Record<string, unknown> | null;
  effects: Array<Record<string, unknown> & {effect_id: string; event: string; operation: string; target: string; amount: number | null; unit: string | null; source: Record<string, string | null>; once_per_action: boolean}>;
  resource_rules: Record<string, unknown>[];
  state_transitions: Record<string, unknown>[];
  cooldown_seconds: number | null;
  charges: number | null;
  base_level: number;
  modes: Record<string, {name: string; description: string; conditions: Record<string, unknown>[]; effects: Record<string, unknown>[]; resource_rules: Record<string, unknown>[]; state_transitions: Record<string, unknown>[]; source_details: Record<string, unknown>}>;
  level_scaling: Record<string, number[]>;
  source_details: Record<string, unknown>;
}

export interface CombatSkillKitAuthoringDesignV1 {
  schema_version: "combat-skillkit-authoring-design/1.0";
  design_id: string;
  project_id: string;
  status: "CANON_FINALIZED";
  source_authoring_draft_id: string;
  source_authoring_revision: number;
  content_version: number;
  content_digest: string;
  finalized_at: string;
  r_status: "DEFINED" | "NO_SKILL";
  runtime_validation_status: "NOT_RUN" | "GAPS_UNVERIFIED";
  mechanism_gap: boolean;
  mechanism_notes: string[];
  skill_ids: Record<CombatSkillSlotV2, string>;
  authoring_snapshot: Record<string, unknown>;
}

export interface CombatSkillKitAuthoringSourceV1 {
  schema_version: "combat-authoring-runtime-source/1.0";
  authoring_draft_id: string;
  authoring_draft_revision: number;
  source_revision: number;
  design_id: string;
  content_version: number;
  content_digest: string;
}

export interface CombatSkillKitV2 {
  schema_version: "combat-skillkit/2.0";
  character_id: string;
  display_name: string;
  design_version: string;
  source_world: string;
  source_fingerprint: string;
  combat_identity: {element: string; combat_profession: string; team_role: string};
  skills: Record<CombatSkillSlotV2, CombatSkillV2>;
  resources: Record<string, unknown>[];
  states: Record<string, unknown>[];
  triggers: Record<string, unknown>[];
  timelines: Record<string, unknown>[];
  level_scaling: Record<string, unknown>;
  constellations: Record<string, unknown>[];
  team_synergy: Record<string, unknown>;
  authoring_design?: CombatSkillKitAuthoringDesignV1 | null;
  authoring_source?: CombatSkillKitAuthoringSourceV1 | null;
  mechanic_program?: Record<string, unknown> | null;
  validation_metadata: {review_state: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED"; findings: Record<string, unknown>[]; [key: string]: unknown};
}

export interface CombatDesignerCharacterResponse {
  schema_version: "combat-designer-character/2.0";
  character_id: string;
  display_name: string;
  source_status: "CANON";
  source_fingerprint: string;
  skill_design_status?: CanonSkillDesignStatus;
  published_design_draft_id?: string | null;
  kit: CombatSkillKitV2;
  character_context: Record<string, unknown>;
  creative_context_status?: CharacterCreativeContextStatus;
}

export interface CharacterCreativeContextStatus {
  schema_version: "combat-character-context-status/1.0";
  character_id: string;
  display_name: string;
  character_profile_version: string;
  registry_version: string;
  structured_sections: string[];
  omitted_sections: string[];
  truncated_sections: string[];
  available_domains: string[];
  missing_domains: string[];
  private_profile_document: {
    status: string;
    character_id: string | null;
    available: boolean;
    source_kind: string;
    source_label: string;
    authority: string;
    source_version: string | null;
    section_fingerprint: string | null;
    match_method: string | null;
    source_modified_at: string | null;
    excerpt_bytes: number;
    truncated: boolean;
    omitted_unit_count: number;
  };
}

export type CanonSkillDesignStatus = "CANON_FINALIZED" | "REDESIGN_REQUIRED" | "NOT_FINALIZED";

export interface CombatDesignerRosterResponse {
  schema_version: "combat-designer-roster/2.0";
  characters: Array<{
    character_id: string;
    display_name: string;
    source_status: string;
    source_fingerprint: string;
    combat_identity: CombatSkillKitV2["combat_identity"];
    design_version: string;
    skill_design_status?: CanonSkillDesignStatus;
    published_design_draft_id?: string | null;
  }>;
}

export interface CombatDesignGuideReactionProposal {
  name: string;
  design_direction: string;
  consumption: string;
  candidate_effect: string;
  boundaries: string;
}

export interface CombatDesignGuideResponse {
  schema_version: "web-combat-design-guide/0.1";
  catalog_schema_version: string;
  reaction_summary: {
    confirmed_rule_count: number;
    experiment_record_count: number;
    proposal_status: string;
    experiment_status: string;
    approval_status: string;
    common_trigger_condition: string;
    formal_numeric_status: string;
  };
  attributes: Array<{
    id: string;
    name: string;
    design_status: string;
    confirmed_scope: string | null;
    mechanic_status: string | null;
    mechanic_scope: string | null;
  }>;
  professions: Array<{
    id: string;
    name: string;
    design_status: string;
    confirmed_scope: string | null;
    proposal_status: string | null;
    proposal_review_status: string | null;
    proposal_v1_1_status: string | null;
    proposal_v1_1_review_status: string | null;
    core_action_verbs: string[];
    player_pursuit: string | null;
    basic_mechanic_name: string | null;
    basic_mechanic_definition: string | null;
    complete_loop: string | null;
    design_limits: string[];
  }>;
  reactions: Array<{
    id: string;
    name: string;
    elements: string[];
    design_status: string;
    concept_status: string | null;
    prototype_summary: string | null;
    experiment_summary: string;
    proposal: CombatDesignGuideReactionProposal | null;
  }>;
}

export interface DamageCalculatorOptionsResponse {
  schema_version: "web-damage-calculator-options/1.0";
  calculation_status: "EXPERIMENTAL_SIMULATION";
  formula_source: string;
  formula_status: "EXPERIMENTAL_CANDIDATE";
  formulas: Array<{id: string; name: string}>;
  defense_models: Array<{id: string; name: string}>;
  damage_kinds: Array<{
    id: string;
    name: string;
    critical_allowed: boolean;
    uses_defense: boolean;
    uses_resistance: boolean;
  }>;
  attributes: Array<{id: string; name: string}>;
  confirmed_skill_values: Array<{
    character_id: string;
    character_name: string;
    skill_slot: string;
    skill_name: string;
    parameter_id: string;
    parameter_label: string;
    value: number;
    level_values: number[];
    unit: "%ATK";
    design_status: "CANON_FINALIZED";
    runtime_validation_status: string | null;
  }>;
}

export interface DamageCalculatorScenarioInput {
  attack_power: number;
  skill_multiplier_percent: number;
  damage_kind: string;
  element_id: string;
  crit_rate_percent: number;
  crit_damage_percent: number;
  general_bonus_percent: number;
  element_bonus_percent: number;
  skill_bonus_percent: number;
  condition_bonus_percent: number;
  timed_bonus_percent: number;
  reaction_bonus_percent: number;
  target_defense: number;
  defense_down_percent: number;
  flat_defense_reduction: number;
  defense_penetration_percent: number;
  target_resistance_percent: number;
  resistance_modifier_percent: number;
}

export interface DamageCalculatorCompareRequest {
  formula_id: string;
  defense_model_id: string;
  defense_reference: number;
  minimum_damage_fraction_percent: number;
  scenario_a: DamageCalculatorScenarioInput;
  scenario_b: DamageCalculatorScenarioInput;
}

export interface DamageCalculatorScenarioResult {
  non_critical_damage: number;
  critical_damage: number;
  expected_damage: number;
  stages: Record<string, number | string | boolean>;
}

export interface DamageCalculatorCompareResponse {
  schema_version: "web-damage-calculator-result/1.0";
  calculation_status: "EXPERIMENTAL_SIMULATION";
  formula_id: string;
  defense_model_id: string;
  scenario_a: DamageCalculatorScenarioResult;
  scenario_b: DamageCalculatorScenarioResult;
  expected_damage_difference: number;
  expected_damage_change_percent: number | null;
}

export interface CombatSkillKitDraftRecord {
  canon_publication_status?: "NOT_PUBLISHED" | "RUNTIME_KIT_WRITTEN" | "UNAVAILABLE";
  canon_publication_error?: string;
  schema_version: "combat-skillkit-draft-record/2.0";
  draft_id: string;
  character_id: string;
  source_fingerprint: string;
  kit: CombatSkillKitV2;
  review: CombatSkillKitEvaluation | null;
  review_state: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface CombatSkillKitDraftListResponse {
  schema_version: "combat-skillkit-drafts/2.0";
  drafts: CombatSkillKitDraftRecord[];
  authoring_drafts?: CombatAuthoringDraftListItem[];
}

export interface CombatAuthoringDraftListItem {
  schema_version: "combat-authoring-draft-list-item/1.0";
  draft_id: string;
  character_id: string;
  source_fingerprint?: string;
  revision: number;
  created_at: string;
  updated_at: string;
  run_id: string | null;
  character_name: string;
  display_name?: string;
  r_status: "DEFINED" | "NO_SKILL" | "UNKNOWN";
  skill_names: Record<string, string>;
  creative_status?: "DRAFT" | "FINALIZED";
  design_content_status?: "EMPTY" | "STRUCTURED" | "PLAN_SAVED";
}

export interface CombatAuthoringDraftCreateResponse {
  draft_id: string;
  character_id: string;
  revision: number;
  created_at: string;
  updated_at: string;
  run_id: string | null;
  draft: Record<string, unknown>;
  linked_generation_run?: unknown;
}

export interface CombatDesignFirstHistoryRun {
  run_id: string;
  created_at: string;
  status: string;
  brief: string;
  core_summary: string;
  stage_a_ready: boolean;
  source_fingerprint?: string;
  provider?: string;
  model?: string;
  design_status?: "PENDING_REVIEW" | "CONFIRMED" | "REJECTED" | null;
  source_draft_id?: string | null;
  source_draft_revision?: number | null;
  saved_draft_id?: string | null;
  saved_draft_revision?: number | null;
  saved_draft_exists?: boolean;
}

export interface CombatDesignFirstHistoryResponse {
  schema_version: "combat-design-first-history/1.0";
  character_id: string;
  runs: CombatDesignFirstHistoryRun[];
}

export interface CombatMechanicRecoveryReviewItem {
  source_id: string;
  source_type: "skill" | "state";
  source_index?: number;
  slot?: string;
  source_text: string | Record<string, unknown>;
  projected_skill?: CombatAuthoringDraftSkill;
  typed_mechanic?: Record<string, unknown>;
  typed_state?: Record<string, unknown>;
  readable_projection?: string;
  required_state_ids?: string[];
  required_numeric_parameters?: Array<{authoring_id: string; label: string; unit: string}>;
  fields_requiring_confirmation?: string[];
  schema_gap_reasons?: Array<{field_path: string; message: string}>;
  runtime_gap_reasons?: Array<{action_index: number; kind: string; message: string}>;
  field_origins: Record<string, string>;
  runtime_check: {status: string; message: string};
}

export interface CombatMechanicRecoveryProposal {
  recovery_mode?: "EXISTING_EVIDENCE";
  history_review?: boolean;
  numeric_evidence?: CombatAuthoringDraftNumeric | null;
  attempt_id: string;
  request_id: string;
  expected_revision: number;
  provider_call_count: number;
  max_provider_calls: number;
  source_count: number;
  coverage: {
    requested_source_ids: string[];
    suggested_source_ids: string[];
    unmatched_state_source_ids: string[];
  };
  historical_stage_b_source?: {
    status: "AVAILABLE" | "NOT_AVAILABLE";
    schema_version?: string | null;
    unaccepted_reference_only: boolean;
    skills: Record<string, unknown>;
    states: unknown[];
  };
  current_numeric_target_catalog?: {
    targets: Array<Record<string, unknown>>;
    gaps: Array<Record<string, unknown>>;
  };
  skill_suggestions: CombatMechanicRecoveryReviewItem[];
  state_suggestions: CombatMechanicRecoveryReviewItem[];
  source_errors?: Array<{source_id: string; field_errors: Array<{field_path?: string; rule_code?: string; message?: string}>}>;
  warnings: string[];
}

export interface CombatSkillKitWritebackResponse {
  schema_version: "combat-skillkit-writeback-result/2.0";
  character_id: string;
  source_status: string;
  source_fingerprint: string;
  kit: CombatSkillKitV2;
}

export interface CombatSkillKitEvaluation {
  human_review_state?: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";
  structure_status?: "STRUCTURE_VALID" | "INVALID";
  mechanism_verification?: {status: string; verified: boolean; feature_coverage: Array<Record<string, unknown>>; scenarios: Array<Record<string, unknown>>; capability_gaps: Array<Record<string, unknown>>};
  schema_version: "combat-skillkit-evaluation/2.0";
  status: "PASS" | "REVIEW_REQUIRED";
  review_state: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";
  findings: Array<{code: string; field_path: string; blocking: boolean; message: string; suggestion: string; approval_only?: boolean}>;
  summary: string;
  kit?: CombatSkillKitV2;
  draft?: CombatSkillKitDraftRecord;
}

export interface CombatSkillKitSimulationResponse {
  mechanism_evidence_by_actor?: Record<string, Record<string, unknown>>;
  schema_version: "combat-skillkit-simulation/2.0";
  status: "COMPLETED" | "COMPLETED_WITH_REJECTIONS" | "COMPLETED_WITH_SCENARIO_INPUTS";
  model_scope: "DISCRETE_RULE_EVENTS_ONLY";
  active_actor_id: string;
  support_meter: {value: number; cap: number};
  events: Array<Record<string, unknown>>;
  states: Record<string, unknown>;
  assumptions: string[];
  reaction_rule_version: string | null;
}

export interface CombatSkillKitAiResult {
  schema_version: "combat-skillkit-ai-result/2.0";
  kit: CombatSkillKitV2;
  review_state: "REVIEW_REQUIRED";
  provider_audit: {
    provider: string;
    model: string;
    invocation_id: string | null;
    response_contract: string;
    usage: {input_tokens: number | null; output_tokens: number | null; total_tokens: number | null} | null;
    automatic_repair_status?: "NOT_NEEDED" | "SUCCEEDED";
    automatic_repair_attempts?: number;
    model_invocation_count?: number;
    provider_attempt_count?: number | null;
  };
}

export type CombatSkillKitGenerationStatusV1 =
  | "QUEUED"
  | "RUNNING"
  | "FAILED"
  | "CANCELLED"
  | "SUCCEEDED"
  | "INTERRUPTED_UNKNOWN";

export interface CombatGenerationRunStatusEvidenceV1 {
  schema_version: "combat-generation-status-evidence/1";
  run_id: string;
  source: "DATABASE" | "TERMINAL_WRITE_DIAGNOSTIC";
  confidence: "AUTHORITATIVE" | "PERSISTED_ONLY" | "VERIFIED" | "UNCONFIRMED";
  diagnostic_status: "MISSING" | "UNREADABLE" | "INVALID" | "STALE" | "MATCHED" | "SUPERSEDED_BY_DATABASE_TERMINAL";
  persisted_status: CombatSkillKitGenerationStatusV1;
  effective_status: CombatSkillKitGenerationStatusV1;
  persisted_revision: number;
  database_updated_at: string;
  database_terminal_state_exists: boolean;
  terminal_state_persisted: boolean;
  terminal_failure_diagnostic?: {
    diagnostic_reference: string;
    terminal_write_attempt_id: string;
    provider_attempt_id: string | null;
    stage: string;
    reason_code: string;
    persisted_status: "QUEUED" | "RUNNING";
    persisted_revision: number;
    terminal_write_exception_type: string | null;
    terminal_state_persisted: false;
    terminalization_outcome: "TERMINAL_WRITE_FAILED";
  };
}

export type CombatMechanicDecision = {
  id: string; title: string; status: "PENDING" | "APPLIED" | "REJECTED";
  source_fingerprint: string; conflict?: boolean; impact: string; local_review: string;
  fields: Array<{key: string; label: string; before: unknown; after: unknown; editable: boolean; invariant: string}>;
  preserved_numbers: Array<{authoring_id: string; label: string; value: string; unit: string; level_12?: string | null; level_15?: string | null}>;
};

export type CombatNumericParameterRationale = {
  authoring_id: string;
  purpose: string;
  role_fit: string;
  relative_strength: string;
  growth_basis: string;
  rotation_impact: string;
  balance_risk: string;
};

export type CombatNumericDesignBasis = {
  summary: string;
  role_assessment: string;
  relative_strength_assessment: string;
  resource_loop_assessment: string;
  output_contribution_assessment: string;
  growth_assessment: string;
  constellation_assessment: string;
  balance_risks: string[];
  calculation_limits: string[];
  parameter_rationales: CombatNumericParameterRationale[];
};

export type CombatNumericMechanismExplanation = {
  evidence_status: "MECHANIC_PROGRAM_CONSUMER" | "TYPED_RUNTIME_RULE" | "TYPED_SKILL_ACTION" | "AUTHORING_TEXT_ONLY" | "UNRESOLVED";
  mechanism: string;
  trigger: string;
  condition: string;
  target: string;
  effect: string;
  formula: string;
  growth_source: string;
  evidence: string;
  design_rationale?: CombatNumericParameterRationale | null;
};

export type CombatNumericOverallAssessment = {
  status: string;
  role_summary: string;
  skill_responsibilities: Array<{slot: string; name: string; description: string}>;
  resource_cycles: Array<{name: string; summary: string}>;
  constellation_directions: Array<{id: string; effect: string}>;
  damage_share_status: string;
  damage_share_reason: string;
  rotation_and_frequency: string;
  growth_observations: string[];
  growth_judgment: string;
  uncovered_numeric_targets: string[];
  mechanism_gaps: string[];
};

export interface CombatAuthoringDraftNumericValue {
  authoring_id: string;
  target_id?: string | null;
  target_fingerprint?: string | null;
  label: string;
  value: string;
  unit: string;
  level_12: string | null;
  level_15: string | null;
  level_values: string[];
}

export interface CombatAuthoringDraftConstellation {
  id: string;
  name: string;
  effect: string;
  progression_modifiers?: unknown;
  q_mode_overrides?: unknown[];
  target_reassignment_on_invalidation?: boolean;
  axis_followup?: Record<string, unknown> | null;
  mechanic_modifiers?: unknown[];
  mechanic_binding_fingerprint?: string | null;
}

export interface CombatAuthoringDraftNumeric {
  schema_version: string;
  values: CombatAuthoringDraftNumericValue[];
  constellations: CombatAuthoringDraftConstellation[];
  rotations: string[];
}

export interface CombatAuthoringStructuredMechanicContract {
  combinations: Array<{
    kind: string[];
    machine_event: string[];
    slots: string[];
    mode: string;
    state_operations: string[];
  }>;
  resource_bindings: Array<{
    resource_id: string;
    gained_by_slots: string[];
    spent_by_slots: string[];
  }>;
}

export interface CombatDesignFirstPlan {
  schema_version: string;
  source_run_id: string;
  source_fingerprint: string;
  original_markdown: string;
  reviewed_markdown: string;
  saved_at: string;
  engineering_status: "NOT_ENGINEERED";
  draft_revision?: number | null;
}

export interface CombatAuthoringDraftSkill {
  name: string;
  description: string;
  trigger: string;
  actions: string[];
  required_numeric_fields?: string[];
  typed_mechanic?: Record<string, unknown> | null;
  mechanic_binding_fingerprint?: string | null;
}

export interface CombatAuthoringNumericTarget {
  key: string;
  field_path: string;
  unit: string;
  purpose: string;
  kind: string;
  allowed_units: string[];
  eligible?: boolean;
  required?: boolean;
  fixed_value?: string | null;
  growth_policy?: string;
  runtime_status?: string;
  source_fingerprint?: string;
  skill_slot?: string;
  constellation_id?: string;
  saved_authoring_id?: string;
  action_kind?: string;
  action_id?: string;
  trigger_text?: string;
  reference_id?: string | null;
  resource_id?: string | null;
  state_id?: string | null;
}

export interface CombatAuthoringDraftNumericTargetCatalog {
  catalog_digest: string;
  targets: CombatAuthoringNumericTarget[];
  unresolved_targets: CombatAuthoringNumericTarget[];
  gaps: Array<{field_path: string; target_id?: string; rule_code: string; message: string; blocking_numeric?: boolean}>;
}

export interface CombatAuthoringDraftValidationIssue {
  field_path: string;
  rule_code: string;
  message: string;
  authoring_id?: string;
  target_id?: string;
  source_path?: string;
  unit?: string;
  parameter_label?: string;
  decision_id?: string;
  decision_status?: string;
  decision_skill_slot?: string;
  decision_constellation_id?: string;
}

export interface CombatAuthoringDraftValidation {
  contract: "combat_authoring_draft_v1";
  status: "PASSED" | "INCOMPLETE";
  revision: number;
  issues: CombatAuthoringDraftValidationIssue[];
}

export interface CombatAuthoringDraftRuntimeCapabilityGap {
  field_path: string;
  rule_code: string;
  message: string;
  [key: string]: unknown;
}

export interface CombatAuthoringDraftValue {
  schema_version: string;
  run_id: string;
  source_artifact_id: string | null;
  character_name: string;
  display_name?: string;
  creative_brief?: string;
  design_first_plan?: CombatDesignFirstPlan | null;
  design_first_plan_history?: CombatDesignFirstPlan[];
  combat_identity: Record<string, unknown>;
  core_concept: Record<string, unknown> | null;
  skills: Record<string, CombatAuthoringDraftSkill>;
  mechanism_notes: string[];
  states: string[];
  typed_states?: unknown[] | null;
  typed_states_binding_fingerprint?: string | null;
  typed_mechanic_program?: Record<string, unknown> | null;
  typed_mechanic_source_fingerprint?: string | null;
  approved_mechanic_decisions?: Record<string, Record<string, unknown>>;
  mechanism_gap: boolean;
  r_status: string;
  numeric: CombatAuthoringDraftNumeric | null;
  stage_c_proposal: Record<string, unknown> | null;
  standard_growth_curve: Record<string, unknown> | null;
  skill_growth_curves: Record<string, Record<string, string[]>>;
  finalization?: {
    status: "IN_PROGRESS" | "FINALIZED";
    finalized_at: string | null;
    finalized_revision: number | null;
    source_revision?: number | null;
    design_id?: string | null;
    content_version?: number | null;
    content_digest?: string | null;
    runtime_gap_acknowledgement_digest?: string | null;
  } | null;
}

export interface CombatAuthoringDraftRecord {
  draft_id: string;
  character_id: string;
  source_fingerprint: string;
  revision: number;
  updated_at: string;
  run_id: string | null;
  draft_status: "PARTIAL_DRAFT" | "COMPLETE_DRAFT";
  product_status: "NEEDS_AI_COMPLETION" | "COMPLETE_DRAFT";
  mechanism_status: string;
  creative_status?: "DRAFT" | "FINALIZED";
  creative_finalized?: boolean;
  canon_publication_status?: "NOT_PUBLISHED" | "CREATIVE_DESIGN_WRITTEN" | "RUNTIME_KIT_WRITTEN" | "HISTORICAL_AUTHORING_RECORD";
  runtime_status?: "NOT_FINALIZED" | "NOT_COMPILED" | "COMPILED_NOT_VERIFIED" | "RUNTIME_GAP" | "VERIFIED" | "STALE";
  runtime_gaps?: CombatAuthoringDraftRuntimeCapabilityGap[];
  finalization_blockers?: Array<{
    rule_code: "GENERATION_STILL_ACTIVE" | "PROPOSAL_REVIEW_REQUIRED";
    field_path: string;
    message: string;
    proposal_kind?: "skill" | "numeric" | "name" | "constellation";
    step: "generation" | "skills" | "constellations" | "numbers";
    attempt_id?: string;
    status?: string;
    compatibility_status?: string;
    target_id?: string;
    target_slot?: string;
  }>;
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
  typed_mechanic_sync?: {
    skills: Record<string, "CURRENT" | "MISSING" | "NEEDS_REVIEW">;
    states: "CURRENT" | "MISSING" | "NEEDS_REVIEW";
    generic_program: "CURRENT" | "MISSING" | "NEEDS_REVIEW";
    approved_mechanic_decisions_persisted: boolean;
  };
  typed_mechanic_preview?: {
    run_id: string;
    source_revision: number;
    skills: Record<string, Record<string, unknown>>;
    states: Array<{source_index: number; typed_state: Record<string, unknown>; readable_projection: string}>;
    runtime_verified: false;
  } | null;
  mechanic_recovery_sources?: Array<{
    source_id: string;
    source_type: "skill" | "state_or_resource";
    source_index?: number;
    slot?: string;
  }>;
  mechanic_contract?: CombatAuthoringStructuredMechanicContract;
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
    skill_design_status?: CanonSkillDesignStatus;
    formal_design_association: "THIS_DRAFT" | "OTHER_REVISION" | "ANOTHER_DRAFT" | "NO_FORMAL_DESIGN" | "UNAVAILABLE";
    formal_design_id: string | null;
    formal_design_source_draft_id: string | null;
    formal_design_source_revision: number | null;
  };
  missing_slots: string[];
  completion_plan?: {missing_core_concept: boolean; missing_skill_slots: string[]; needs_constellations?: boolean; needs_numeric_values?: boolean; needs_numeric?: boolean};
  numeric_target_catalog?: CombatAuthoringDraftNumericTargetCatalog;
  validation: CombatAuthoringDraftValidation;
  draft: CombatAuthoringDraftValue;
  linked_generation_run?: CombatSkillKitGenerationRunV2 | null;
}

export interface CombatAuthoringDraftNumericTargetCoverage {
  schema_version?: string;
  source_draft_id?: string;
  source_revision?: number;
  catalog_digest?: string;
  status: string;
  required_target_count: number;
  already_bound_count: number;
  missing_target_count: number;
  stage_b_covered_count: number;
  stage_c_covered_count: number;
  required_target_ids?: string[];
  missing_target_ids?: string[];
  blocked_target_ids?: string[];
  targets: Array<{
    target_id: string;
    field_path: string | null;
    purpose: string | null;
    unit: string | null;
    kind: string | null;
    skill_slot: string | null;
    constellation_id: string | null;
    owner_skill_slots: string[];
    source_fingerprint: string | null;
    draft_value: string | null;
    stage_b_value: string | null;
    stage_c_value: string | null;
    calibration_role: string | null;
    initial_status: string;
    calibration_status: string;
    coverage_status: string;
  }>;
  uncovered_targets: Array<{
    target_id: string;
    reason_code: string;
    field_path?: string | null;
    owner_skill_slots?: string[];
    missing_skill_slots?: string[];
  }>;
  blocking_catalog_gaps: Array<Record<string, unknown>>;
}

export type CombatGenerationFailureCategoryV1 =
  | "TERMINAL_STATUS_UNKNOWN"
  | "CAS_CONFLICT"
  | "DATABASE_WRITE_FAILED"
  | "PROVIDER_TIMEOUT"
  | "PROVIDER_RATE_LIMITED"
  | "PROVIDER_UNAVAILABLE"
  | "PROVIDER_NETWORK_FAILURE"
  | "PROVIDER_AUTHENTICATION_FAILED"
  | "PROVIDER_CONTEXT_LIMIT"
  | "PROVIDER_REFUSAL"
  | "PROVIDER_CONFIGURATION_INVALID"
  | "PROVIDER_REQUEST_FAILED"
  | "PROVIDER_HTTP_ERROR"
  | "PROVIDER_ERROR"
  | "OUTPUT_TRUNCATED"
  | "NUMERIC_CALIBRATION_FAILED"
  | "MECHANISM_CONTRACT_INVALID"
  | "OUTPUT_SCHEMA_INVALID"
  | "CANON_VALIDATION_FAILED"
  | "DESIGN_STAGE_FAILED"
  | "UNKNOWN";

export interface CombatGenerationFailureIssueV1 {
  source: "INITIAL_RESPONSE" | "AUTO_REPAIR";
  field_path: string;
  label: string;
  rule_code: string;
  error_type: string;
  reason: string;
  expected_type: string | null;
  actual_type: string | null;
}

export interface CombatGenerationFailureSummaryV1 {
  schema_version: "combat-generation-failure-summary/1";
  status: "FAILED" | "INTERRUPTED_UNKNOWN";
  category: CombatGenerationFailureCategoryV1;
  title: string;
  stage: string;
  stage_label: string;
  reason: string;
  progress_text: string;
  affected_fields: CombatGenerationFailureIssueV1[];
  repair: {
    status: "SUCCEEDED" | "FAILED" | "NOT_ATTEMPTED" | "SKIPPED" | "UNKNOWN";
    attempts: number | null;
    remaining_issues: CombatGenerationFailureIssueV1[];
    text: string;
  };
  impact: {
    candidate_status: "SKILL_CANDIDATE_AVAILABLE" | "NUMERIC_CANDIDATE_AVAILABLE" | "CORE_CONCEPT_ONLY" | "NO_CANDIDATE";
    draft_write_status: "NOT_WRITTEN" | "ACCEPTANCE_RECORDED" | "UNKNOWN";
    draft_id: string | null;
    draft_revision: number | null;
    canon_write_status: "NOT_PUBLISHED" | "UNKNOWN";
    last_successful_stage: string | null;
    last_successful_stage_label: string | null;
    not_started_stages: string[];
    text: string;
  };
  next_action: {
    kind: "CHECK_STATUS" | "CHECK_PROVIDER_STATUS" | "EXPLICIT_RESUME" | "OFFLINE_REPLAY" | "CHECK_CURRENT_DRAFT" | "CHECK_PERSISTENCE_STATE" | "REVIEW_BEFORE_NEW_RUN";
    text: string;
    provider_call_may_occur: boolean;
  };
  provider_usage: {
    calls: number | null;
    transport_attempts: number | null;
    transport_retries: number | null;
    input_tokens: number | null;
    output_tokens: number | null;
    total_tokens: number | null;
    usage_complete: boolean;
  };
  diagnostics: {
    run_id: string;
    provider: string;
    model: string;
    stage: string;
    error_code: string | null;
    reason_code: string | null;
    response_contract: string | null;
    provider_http_status: number | null;
    provider_call_status: string | null;
    diagnostic_reference: string | null;
    field_errors: CombatGenerationFailureIssueV1[];
    repair_field_errors: CombatGenerationFailureIssueV1[];
    status_evidence: Record<string, unknown>;
    provider_usage: CombatGenerationFailureSummaryV1["provider_usage"];
    artifact_status: string | null;
  };
  copy_text: string;
}

export interface CombatSkillRevisionScopeConflict {
  code: "SINGLE_SKILL_SHARED_DEPENDENCY_CHANGED";
  namespace: "resource" | "state";
  reference_id: string;
  reference_label: string;
  target_slot: CombatSkillSlotV2;
  dependent_skill_slots: CombatSkillSlotV2[];
  target_actions_before: Array<{kind: string; field_path: string}>;
  target_actions_after: Array<{kind: string; field_path: string}>;
  message: string;
}

export type CombatV6TypedReviewStatus =
  | "PENDING"
  | "MAPPED"
  | "PRESENTATION_ONLY"
  | "UNVERIFIED"
  | "UNSUPPORTED";

export interface CombatV6TypedTextReview {
  run_id: string;
  proposal_id: string;
  proposal_content_fingerprint: string;
  draft_id: string;
  draft_revision: number;
  source_fingerprint: string;
  target_skill_id: string;
  status: CombatV6TypedReviewStatus;
  typed_mappings: Array<{claim: string; typed_paths: string[]; evidence: string}>;
  rationale: string;
  reviewed_at: string | null;
  binding_status?: "CURRENT" | "STALE" | "APPLIED";
}

export type CombatDesignFirstDeliverableScope =
  | "SKILLS_ONLY"
  | "SKILLS_AND_CONSTELLATIONS"
  | "FULL_CHARACTER_DESIGN";

export interface CombatSkillKitGenerationRunV2 {
  reusable_skills?: {run_id: string; revision: number; concept_name: string};
  authoring_mechanic_recovery_proposal?: CombatMechanicRecoveryProposal | null;
  schema_version: "combat-skillkit-generation-run/2.0";
  pipeline_version: 1 | 2 | 3 | 4 | 5 | 6;
  generation_contract?: "combat_designer_v6_unified" | null;
  generation_mode?: "runtime" | "design_first" | "authoring_direct" | null;
  deliverable_scope?: CombatDesignFirstDeliverableScope;
  stop_after_stage?: "skill_mechanics";
  stage_b_model_experiment?: "deepseek-v4-pro";
  comparison_run_id?: string | null;
  stage_b_experiment_provenance?: {
    source_run_id: string;
    source_run_revision: number;
    source_provider: string;
    source_model: string;
    source_digest: string;
    source_character_fingerprint: string;
    source_context_digest: string;
    target_provider: string;
    target_model: string;
    comparison_run_id: string;
    comparison_run_revision: number;
    comparison_core_digest: string;
  } | null;
  candidate_recovery?: {
    status: string;
    draft_id: string | null;
    draft_revision: number | null;
    stale_reasons: string[];
    history_count: number;
  };
  input_authoring_draft?: {
    draft_id: string;
    revision: number;
    numeric_values?: Array<Record<string, unknown>>;
    skills?: Record<string, Record<string, unknown>>;
    numeric_target_coverage?: Record<string, unknown>;
  } | null;
  authoring_bridge?: {
    schema_version: "legacy_to_v6_authoring_bridge/1.0";
    source_draft_id: string;
    source_revision: number;
    source_content_fingerprint: string;
    numeric_target_catalog_digest?: string;
    allowed_skill_slots: CombatSkillSlotV2[];
    allowed_numeric_target_ids: string[];
    preserved_numeric_target_ids: string[];
    out_of_scope_numeric_targets?: Array<{
      target_id: string;
      reason_code: string;
      required_skill_slots: CombatSkillSlotV2[];
      missing_skill_slots: CombatSkillSlotV2[];
      source_path?: string;
      candidate_source_path?: string;
    }>;
    numeric_coverage?: CombatAuthoringDraftNumericTargetCoverage | null;
    numeric_target_status: "PENDING" | "READY" | "UNSUPPORTED_CANDIDATE" | "INVALID_CANDIDATE";
    scope_enforced_at_acceptance: boolean;
  } | null;
  authoring_name_recovery_available?: boolean;
  workflow_mode?: "legacy_full" | "product_workbench_vnext" | null;
  run_id: string;
  character_id: string;
  brief?: string;
  revision?: number;
  source_fingerprint: string;
  provider: string;
  model: string;
  provider_transport_budget?: {
    schema_version: string;
    limit: number;
    used: number;
    remaining: number;
    extension_step?: number;
    max_limit?: number;
    logical_calls: number;
    reservation_count: number;
    reserved: number;
    dispatched: number;
    responses_received: number;
    state_unknown: number;
    blocked: number;
    retries: number;
    legacy_detail_complete: boolean;
  };
  status: CombatSkillKitGenerationStatusV1;
  persisted_status?: CombatSkillKitGenerationStatusV1;
  effective_status?: CombatSkillKitGenerationStatusV1;
  persisted_stage_status?: Record<string, string>;
  status_evidence?: CombatGenerationRunStatusEvidenceV1;
  failure_summary?: CombatGenerationFailureSummaryV1 | null;
  current_stage: string;
  stage_status: Record<string, string>;
  core_proposal: Record<string, unknown> | null;
  skill_proposal: Record<string, unknown> | null;
  numeric_proposal: Record<string, unknown> | null;
  integrated_numeric_design?: {
    schema_version: "integrated_skill_numeric_design/1";
    status: "INITIAL_DESIGN_READY" | "CALIBRATED";
    candidate_targets?: Array<{
      key: string;
      field_path: string;
      purpose: string;
      unit: string;
      skill_slot?: string | null;
      mode_name?: string | null;
      action_kind?: string;
      action_index?: number;
      trigger_text?: string;
      reference_id?: string | null;
    }>;
    initial: {
      source_stage: "stage_b";
      calibration_status: "INITIAL";
      proposal: {
        values: Array<{
          authoring_id: string;
          target_id: string | null;
          target_fingerprint?: string | null;
          label: string;
          value: string | number;
          unit: string;
          level_values?: Array<string | number>;
        }>;
        constellations: Array<{
          id: string;
          name: string;
          effect: string;
          mechanic_modifiers?: Array<Record<string, unknown>>;
          numeric_target_modifiers?: Array<{
            modifier_id: string;
            target_id: string;
            operand_target_id: string;
            operation: "ADD";
          }>;
          q_mode_overrides?: Array<Record<string, unknown>>;
          axis_followup?: {source_target_id: string; ratio: string | number; condition: string; maximum_triggers_per_axis: number} | null;
          target_reassignment_on_invalidation?: boolean;
        }>;
        design_basis: Record<string, unknown>;
      };
    };
    calibrated: {
      source_stage: "stage_c";
      calibration_status: "CALIBRATED";
      proposal: {
        values: Array<{
          authoring_id: string;
          target_id: string | null;
          target_fingerprint?: string | null;
          label: string;
          value: string | number;
          unit: string;
          level_values?: Array<string | number>;
        }>;
        constellations: Array<{
          id: string;
          name: string;
          effect: string;
          mechanic_modifiers?: Array<Record<string, unknown>>;
          numeric_target_modifiers?: Array<{
            modifier_id: string;
            target_id: string;
            operand_target_id: string;
            operation: "ADD";
          }>;
        }>;
        design_basis: Record<string, unknown>;
      };
    } | null;
    calibration_changes: Array<{
      target_id: string;
      before: string | number;
      after: string | number;
      reason: string;
      affected_design: string;
      mechanism_impact: "NONE";
    }>;
    mechanism_adjustment_suggestions: string[];
    fingerprints: Record<string, string>;
    draft_target_coverage?: CombatAuthoringDraftNumericTargetCoverage | null;
  } | null;
  authoring_skill_proposals?: Array<{
    attempt_id: string;
    slot: CombatSkillSlotV2;
    draft_id?: string;
    expected_revision: number;
    current_draft_revision?: number | null;
    skill: CombatAuthoringDraftSkill;
    before?: CombatAuthoringDraftSkill | null;
    scope_conflicts?: CombatSkillRevisionScopeConflict[];
    compatibility_status: "CURRENT" | "STALE";
    status: "REVIEW_REQUIRED" | "STALE";
    typed_text_review?: CombatV6TypedTextReview;
    typed_source_mechanics?: {
      reactive_damage?: Array<Record<string, unknown>>;
    };
  }>;
  authoring_name_proposals?: Array<{
    attempt_id: string;
    target_type: "skill" | "constellation" | "skill_group" | "constellation_group";
    target_id: string | null;
    source_constellation_proposal_attempt_id?: string | null;
    naming_intent?: "NEW" | "REDESIGN" | "POLISH" | null;
    original_names?: Record<string, string>;
    target_ids: string[];
    expected_revision: number;
    current_draft_revision?: number | null;
    latest_applied_revision: number;
    applied_names: Record<string, string>;
    kept_names?: Record<string, string>;
    constellation_source_attempt_ids?: Record<string, string | null>;
    constellation_original_names?: Record<string, string>;
    constellation_saved_names?: Record<string, string>;
    unavailable_constellation_targets?: Record<string, string>;
    proposal: {
      schema_version: "combat_authoring_name_ir_v1";
      target_type: "skill" | "constellation" | "skill_group" | "constellation_group";
      target_id: string | null;
      items: Array<{
        target_id: string;
        candidates: Array<{name: string; rationale: string; style: string; theme_association: string; eligibility?: "AVAILABLE" | "INVALIDATED"; invalidation_reason?: string; quality_diagnostics?: Array<{severity: string; rule_code: string; message: string}>}>;
      }>;
    };
    validation_warnings?: string[];
    name_policy_version?: string | null;
    eligibility_policy_version?: string;
    eligibility_status?: "AVAILABLE" | "PARTIALLY_INVALIDATED" | "INVALIDATED";
    hard_errors?: Array<{severity: "HARD_ERROR"; rule_code: string; field_path: string; message: string}>;
    provider_calls_started?: number | null;
    max_provider_calls?: number | null;
    character_context_used?: boolean;
    missing_context_domains?: string[];
    context_source_labels?: string[];
    private_profile_document_used?: boolean;
    private_profile_document_truncated?: boolean;
    creative_context_limited?: boolean;
    compatibility_status: "CURRENT" | "STALE";
    status: "REVIEW_REQUIRED" | "STALE";
  }>;
  authoring_constellation_modifications?: Array<{
    attempt_id: string;
    parent_attempt_id: string;
    target_id: string;
    expected_revision: number;
    before: {id: string; name: string; effect: string; progression_modifiers?: unknown};
    after: {id: string; name: string; effect: string; progression_modifiers?: unknown};
    compatibility_status: "CURRENT" | "STALE";
  }>;
  authoring_numeric_proposal?: {
    attempt_id: string;
    expected_revision: number;
    current_draft_revision?: number | null;
    target_authoring_id: string | null;
    target_constellation_id: string | null;
    repair_target_id?: string | null;
    repair_target_ids?: string[] | null;
    proposal_scope?: "all" | "constellations" | "numbers";
    redesign_existing?: boolean;
    completion_only: boolean;
    numeric: CombatAuthoringDraftNumeric;
    constellation_items?: Array<{
      id: string;
      status: "AVAILABLE" | "CONFLICT" | "APPLIED" | "KEPT_CURRENT" | "REJECTED";
      base_known: boolean;
      base: {id: string; name: string; effect: string} | null;
      current: {id: string; name: string; effect: string} | null;
      proposed: {id: string; name: string; effect: string};
      conflict_fields: Array<"name" | "effect">;
      decision: "APPLIED" | "KEPT_CURRENT" | "REJECTED" | null;
    }>;
    constellation_resolutions?: Record<string, "APPLIED" | "KEPT_CURRENT" | "REJECTED">;
    compatibility_status?: "CURRENT" | "STALE";
    mapping_status?: "MAPPED" | "UNMAPPED" | "UNKNOWN";
      numeric_draft_saved?: boolean;
      numeric_draft_saved_value_ids?: string[];
    status: "REVIEW_REQUIRED" | "VALIDATION_FAILED" | "STALE" | "APPLIED" | "RESOLVED";
    validation_issues?: Array<{field_path: string; source_path?: string; authoring_id?: string; parameter_label: string; message: string; resolution: string; rule_code: string; requires_design_confirmation: boolean; allowed_units?: string[]}>;
    mechanic_decisions?: CombatMechanicDecision[];
    numeric_entry_dispositions?: Record<string, {status: "NOT_APPLICABLE"; reason: string}>;
    next_design_tasks?: string[];
    design_basis_status?: "PROVIDED" | "NOT_PROVIDED";
    design_basis?: CombatNumericDesignBasis | null;
    mechanism_explanations?: Record<string, CombatNumericMechanismExplanation>;
    overall_assessment?: CombatNumericOverallAssessment | null;
  } | null;
  recent_authoring_change?: {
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
  } | null;
  final_kit: CombatSkillKitV2 | null;
  generation_base_kit?: CombatSkillKitV2 | null;
  error: {
    code: string;
    stage: string;
    reason_code: string;
    message: string;
    details: Record<string, unknown>;
  } | null;
  audits: Array<Record<string, unknown>>;
  cancel_requested: boolean;
  resume_available: boolean;
  resume_count: number;
  max_provider_calls: number;
  manual_resume_call_limit: 1;
  created_at: string;
  updated_at: string;
}

export interface CombatV6CandidateSelection {
  mode: "FULL" | "PARTIAL";
  skill_slots: string[];
  constellation_ids: string[];
  numeric_target_ids: string[];
  numeric_source_default: "INITIAL" | "CALIBRATED";
  numeric_source_overrides: Record<string, "INITIAL" | "CALIBRATED">;
  numeric_value_overrides: Record<string, string>;
  include_core_concept: boolean;
  include_states: boolean;
}

export interface CombatV6CandidateImpact {
  draft_state: "CURRENT" | "STALE" | "NEW";
  target_draft: {
    draft_id: string | null;
    revision: number | null;
    will_create: boolean;
    source: string;
  };
  selection: CombatV6CandidateSelection;
  replaces: string[];
  preserves: string[];
  dependencies: Array<{
    kind: string;
    reference_id: string;
    selected_slots: string[];
    required_slots: string[];
  }>;
  blockers: Array<{
    code: string;
    message: string;
    authoring_id?: string;
    source_path?: string;
    unit?: string;
    target_id?: string;
    field_path?: string;
    reference_id?: string;
    required_slots?: string[];
    required_fields?: string[];
    existing_draft_ids?: string[];
  }>;
  known_issues: Array<{
    issue_id: string;
    authoring_id?: string | null;
    parameter_label?: string | null;
    target_id?: string | null;
    field_path?: string | null;
    source_path?: string | null;
    unit?: string | null;
    rule_code?: string | null;
    message?: string | null;
  }>;
  invalidated_mechanic_decisions: Array<{
    decision_id: string;
    target_id?: string | null;
    source_paths: unknown[][];
    reason: string;
  }>;
  warnings: string[];
}

export interface CombatSkillKitStageBRepairFieldError {
  field_path: string;
  error_type: string;
  rule_code: string;
  message?: string | null;
  expected_type?: string | null;
  actual_type?: string | null;
  missing_fields?: string | null;
  extra_fields?: string | null;
  repairability?: string | null;
}

export interface CombatSkillKitStageBRepairWorkspace {
  schema_version: "combat-skillkit-stage-b-repair/1";
  run_id: string;
  stage: "skill_mechanics";
  status: "NOT_SAVED" | "DRAFT" | "APPLIED";
  run_revision: number;
  repair_revision: number;
  source_artifact_id: string;
  source_digest: string;
  base_digest: string;
  working_artifact_id: string | null;
  working_digest: string;
  base_proposal: Record<string, unknown>;
  working_proposal: Record<string, unknown>;
  normalization_operations: Array<Record<string, unknown>>;
  diff: Array<{field_path: string; before?: unknown; after?: unknown}>;
  change_history: Array<Record<string, unknown>>;
  validation: {
    status: "FAILED" | "STRUCTURE_VALIDATED";
    field_errors: CombatSkillKitStageBRepairFieldError[];
    execution_status: "NOT_RUN";
    feature_coverage_status: "GAP" | "NOT_RUN";
    feature_coverage_note: string;
    feature_binding_review: Array<Record<string, unknown>>;
    capability_gaps: Array<Record<string, unknown>>;
    support_boundary_check?: {
      status: string;
      input_type: string;
      legal_support_switch_event_present: boolean;
      ordinary_switch_auto_trigger: boolean;
      reaction_trigger_used: boolean;
      execution_status: string;
    };
  };
  mechanism_execution_status: "NOT_RUN";
}

export interface CombatSkillKitStageCRepairWorkspace {
  schema_version: "combat-skillkit-stage-c-repair/1";
  run_id: string;
  stage: "numeric_constellations";
  status: "NOT_SAVED" | "DRAFT" | "APPLIED";
  run_revision: number;
  repair_revision: number;
  source_artifact_id: string;
  source_digest: string;
  base_digest: string;
  working_artifact_id: string | null;
  working_digest: string;
  base_proposal: Record<string, unknown>;
  working_proposal: Record<string, unknown>;
  targets: Array<{key: string; field_path: string; unit: string; purpose: string; growth_curve_id?: string | null}>;
  normalization_operations: string[];
  diff: Array<{field_path: string; before?: unknown; after?: unknown}>;
  change_history: Array<Record<string, unknown>>;
  validation: {
    status: "FAILED" | "STRUCTURE_VALIDATED";
    field_errors: CombatSkillKitStageBRepairFieldError[];
    execution_status: "NOT_RUN";
  };
}

export interface ApiAudit {
  stage: string | null;
  model_invocations: ModelInvocation[];
}

export interface ApiErrorBody {
  code: string;
  status_code?: number | null;
  message: string;
  stage: string | null;
  retryable: boolean;
  context_failure_reason?: string | null;
  details: Record<string, unknown>;
  audit: ApiAudit | null;
}

export interface ApiError {
  error: ApiErrorBody;
}

export interface ReferenceCoverage {
  identity: number;
  combat: number;
  narrative: number;
  presentation: number;
  analysis: number;
}

export interface ReferenceAvailability {
  facts: boolean;
  abilities: boolean;
  analysis: boolean;
  sources: boolean;
}

export interface ReferenceCharacterSummary {
  schema_version: "web-reference-character-summary/0.1";
  reference_id: string;
  display_name: string;
  localized_names: Record<string, string>;
  game_id: string;
  game_name: string;
  native_character_id: string | null;
  faction: string | null;
  occupation: string | null;
  combat_roles: string[];
  ability_categories: string[];
  verification_status: string;
  analysis_status: string;
  availability: ReferenceAvailability;
  completeness: ReferenceCoverage;
}

export interface ReferenceCharacterListResponse {
  schema_version: "web-reference-character-list/0.1";
  characters: ReferenceCharacterSummary[];
  total: number;
}

export interface ReferenceIdentity {
  game_id: string;
  game_name: string;
  native_character_id: string | null;
  canonical_name: string;
  localized_names: Record<string, string>;
  release: {version: string | null; date: string | null} | null;
  rarity: {native_value: string | number | null; normalized_tier: string | null} | null;
}

export interface ReferenceAbility {
  ability_id: string;
  native_name: string | null;
  native_category: string;
  normalized_category: string | null;
  description_summary: string | null;
}

export interface ReferenceFacts {
  narrative: {
    faction: string | null;
    occupation: string | null;
    affiliations: string[];
    public_identity: string | null;
  };
  presentation: {official_visual_tags: string[]; official_character_keywords: string[]};
  combat: {
    native_taxonomy: Record<string, string | string[]>;
    mechanics: {
      resources: Array<{resource_id: string; native_name: string | null; description_summary: string | null; cap: number | null}>;
      states: Array<{state_id: string; native_name: string | null; subject_scope: string; description_summary: string | null}>;
      transformations: string[];
      summons: string[];
      mobility_mechanics: string[];
      targeting_mechanics: string[];
    };
    team_mechanics: {
      buffs: string[];
      debuffs: string[];
      healing: string[];
      shielding: string[];
      grouping: string[];
      off_field_effects: string[];
      interactions: Array<{interaction_id: string; native_name: string | null; description_summary: string}>;
    };
    relations: Array<{relation_id: string; source: {kind: string; id: string}; relation_type: string; target: {kind: string; id: string}; description_summary: string | null}>;
  };
}

export interface ReferenceCombatAnalysis {
  normalized_roles: string[];
  combat_roles: string[];
  damage_patterns: string[];
  mechanics: string[];
  team_position: string[];
  attack_range: string;
  field_time: string;
  mechanical_complexity: string;
  execution_difficulty: string;
  mobility: string;
  survivability: string;
  team_dependency: string;
  primary_loop: {summary: string | null; steps: string[]};
  resource_loop: string | null;
  burst_pattern: string | null;
  archetypes: string[];
  core_mechanics: string[];
  role_rationale: Record<string, string>;
  evidence: Array<{dimension: string; token: string | null; ability_ids: string[]; mechanic_refs: Array<{kind: string; id: string}>; note: string}>;
}

export interface ReferenceCharacterAnalysis {
  metadata: {analyzer: string; prompt_version: string | null; analyzed_at: string | null};
  combat: ReferenceCombatAnalysis;
  character_fantasy: string | null;
  personality_archetypes: string[];
  identity_hooks: string[];
  narrative_hooks: string[];
  visual_motifs: string[];
  primary_selling_points: string[];
  gameplay_hooks: string[];
  visual_hooks: string[];
  narrative_design_hooks: string[];
  novelty_dimensions: string[];
  strongest_differentiators: string[];
  common_patterns: string[];
  unusual_patterns: string[];
  extracted_patterns: string[];
  combat_signature: string[];
  narrative_signature: string[];
  presentation_signature: string[];
}

export interface ReferenceSource {
  source_id: string;
  source_type: string;
  publisher: string | null;
  title: string | null;
  url: string;
  language: string | null;
  published_at: string | null;
  version_context: string | null;
  reliability: string;
}

export interface ReferenceCharacterDetailResponse {
  schema_version: "web-reference-character/0.1";
  reference_id: string;
  identity: ReferenceIdentity;
  facts: ReferenceFacts;
  abilities: ReferenceAbility[];
  combat_analysis: ReferenceCharacterAnalysis | null;
  sources: ReferenceSource[];
  metadata: {
    baseline_id: string | null;
    facts_schema_version: string;
    analysis_schema_version: string | null;
    sources_schema_version: string;
    verification_status: string;
    analysis_status: string;
    completeness: ReferenceCoverage;
    warnings: string[];
  };
}

export type CanonEntityType = "faction" | "lore" | "character" | "project" | "case" | "incident" | "story";

export interface CanonEntitySummary {
  entity_id: string;
  entity_type: CanonEntityType;
  name: string;
  aliases: string[];
  summary: string;
  tags: string[];
  relation_count: number;
  visibility: "public";
  playable?: boolean | null;
  rarity?: string | null;
}

export interface CanonEntityListResponse {
  schema_version: "web-canon-entity-list/0.1";
  entities: CanonEntitySummary[];
  entity_types: CanonEntityType[];
  total: number;
}

export interface CanonText {
  description: string | null;
}

export interface CanonFactionSection {
  display_name: string;
  aliases: string[];
  faction_type: string | null;
  status: string | null;
  core_function: CanonText;
  public_identity: CanonText;
  public_reputation: CanonText;
  member_profile: {
    typical_roles: string[];
    recruitment_description: string | null;
    culture: string | null;
  };
  tags: string[];
}

export interface CanonLoreSection {
  title: string;
  statement: string;
  category: string | null;
  truth_status: boolean | null;
  sensitivity: "public";
  canon_level: string | null;
  temporal: {status: string | null; since: string | null; until: string | null};
  tags: string[];
}

export interface CanonCharacterSection {
  display_name: string;
  aliases: string[];
  occupation: string | null;
  faction_id: string | null;
  first_impression: string | null;
  combat_role: string | null;
  public_reputation: string | null;
  tags: string[];
  profile: CanonCharacterProfile;
}

export interface CanonCharacterSocialConnection {
  type: string;
  target_character_id: string | null;
  description: string;
}

export interface CanonCharacterProfile {
  name?: {display_name?: string; aliases?: string[]};
  basic_profile?: {
    legal_age_status?: string;
    gender?: string | null;
    occupation?: string;
    workplace_or_school?: string | null;
  };
  identity?: {faction_id?: string | null; roles?: string[]; responsibilities?: string[]};
  phenotype?: {
    category?: string;
    visible_traits?: string[];
    design_notes?: string;
  };
  weapon_design?: CharacterWeaponDesign | null;
  combat?: {tentative_role?: string; notes?: string};
  character_hook?: {first_impression?: string; memorable_contrast?: string};
  personality?: {
    surface_traits?: string[];
    underlying_traits?: string[];
    values?: string[];
    contradictions?: string[];
    dislikes?: string[];
    habits?: string[];
  };
  life?: {
    current_concerns?: string[];
    routine?: string[];
    hobbies?: string[];
    social_connections?: CanonCharacterSocialConnection[];
  };
  narrative?: {
    background?: string;
    core_theme?: string;
    personal_conflict?: string;
    relationship_to_main_conflict?: string;
    story_entry_points?: string[];
    growth_direction?: string;
  };
  ability?: {
    status?: string;
    rule?: string | null;
    trigger?: string | null;
    limitation?: string | null;
    everyday_uses?: string[];
    professional_uses?: string[];
    risks?: string[];
  };
  gameplay?: {playable?: boolean; rarity?: string | null; release_status?: string};
  agent_profile?: {
    knowledge_style?: string;
    speech_style?: string;
    communication_habits?: string[];
    default_information_behavior?: string;
  };
  social_identity?: {public_reputation?: string | null; professional_reputation?: string | null};
}

export interface CanonRegistrySection {
  name: string;
  description: string | null;
  status: string | null;
}

export interface CanonStorySection {
  title: string;
  canon_status: string | null;
  premise: string;
  city_id: string | null;
  district_name: string | null;
  objective_facts: string[];
}

export interface CanonRelationship {
  source_entity_id: string;
  target_entity_id: string;
  target_entity_type: string;
  target_name: string;
  relation_type: string;
  direction: "outgoing";
  status: string | null;
  description: string | null;
  available: boolean;
}

export interface CanonEntityDetailResponse extends CanonEntitySummary {
  schema_version: "web-canon-entity/0.1";
  source_fingerprint: string;
  sections: {
    faction: CanonFactionSection | null;
    lore: CanonLoreSection | null;
    character: CanonCharacterSection | null;
    project: CanonRegistrySection | null;
    case: CanonRegistrySection | null;
    incident: CanonRegistrySection | null;
    story: CanonStorySection | null;
  };
  relationships: CanonRelationship[];
  provenance: Array<{source_type: string; references: string[]}>;
}
