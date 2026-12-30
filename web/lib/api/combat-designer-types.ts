import type {
  CombatAuthoringDraftNumeric,
  CombatAuthoringDraftRecord,
  CombatAuthoringDraftSkill,
  CombatSkillKitGenerationRunV2 as BaseCombatGenerationRun,
  CombatSkillKitV2,
  CombatSkillSlotV2,
  CombatV6TypedTextReview,
} from "./types";

export interface CombatAuthoringAiFillResult {
  draft: CombatAuthoringDraftRecord;
  filled: string[];
  skipped: string[];
  status: "FILLED" | "UNCHANGED";
}

export interface CombatAuthoringReviewRepairPreview {
  schema_version: "combat-authoring-review-repair/1.0";
  issue_scope?: {field_path: string; rule_code: string} | null;
  repair_id: string;
  draft_id: string;
  expected_revision: number;
  status: "READY" | "RUNNING" | "COMPLETED" | "STOPPED" | "STALE" | "APPLIED" | "DISCARDED";
  max_steps: number;
  steps: Array<{
    kind: string;
    status: string;
    summary: string;
    changes: string[];
    message?: string;
    reason_code?: string;
    source_errors?: Array<{
      source_id: string;
      field_errors: Array<{
        field_path?: string;
        message?: string;
        loc?: Array<string | number>;
        reason?: string;
        type?: string;
      }>;
    }>;
  }>;
  remaining_issues: Array<{field_path: string; rule_code: string; message: string}>;
  runtime_gaps: Array<{field_path: string; rule_code: string; message: string}>;
  unchanged: {skills: number; values: number; constellations: number};
  can_apply: boolean;
  stop_reason: string | null;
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

export interface CombatDesignerRunStatusEvidence {
  schema_version: "combat-generation-status-evidence/1";
  run_id: string;
  source: "DATABASE" | "TERMINAL_WRITE_DIAGNOSTIC";
  confidence: "AUTHORITATIVE" | "PERSISTED_ONLY" | "VERIFIED" | "UNCONFIRMED";
  diagnostic_status: "MISSING" | "UNREADABLE" | "INVALID" | "STALE" | "MATCHED" | "SUPERSEDED_BY_DATABASE_TERMINAL";
  persisted_status: BaseCombatGenerationRun["status"];
  effective_status: BaseCombatGenerationRun["status"];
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

export type CombatDesignerFailureCategory =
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

export interface CombatDesignerFailureIssue {
  source: "INITIAL_RESPONSE" | "AUTO_REPAIR";
  field_path: string;
  label: string;
  rule_code: string;
  error_type: string;
  reason: string;
  expected_type: string | null;
  actual_type: string | null;
}

export interface CombatDesignerFailureSummary {
  schema_version: "combat-generation-failure-summary/1";
  status: "FAILED" | "INTERRUPTED_UNKNOWN";
  category: CombatDesignerFailureCategory;
  title: string;
  stage: string;
  stage_label: string;
  reason: string;
  progress_text: string;
  affected_fields: CombatDesignerFailureIssue[];
  repair: {
    status: "SUCCEEDED" | "FAILED" | "NOT_ATTEMPTED" | "SKIPPED" | "UNKNOWN";
    attempts: number | null;
    remaining_issues: CombatDesignerFailureIssue[];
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
    field_errors: CombatDesignerFailureIssue[];
    repair_field_errors: CombatDesignerFailureIssue[];
    status_evidence: Record<string, unknown>;
    provider_usage: CombatDesignerFailureSummary["provider_usage"];
    artifact_status: string | null;
  };
  copy_text: string;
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

type BaseSkillProposal = NonNullable<BaseCombatGenerationRun["authoring_skill_proposals"]>[number];

export type CombatDesignerSkillProposal = Omit<
  BaseSkillProposal,
  "skill" | "compatibility_status" | "status"
> & {
  skill: CombatAuthoringDraftSkill;
  compatibility_status?: BaseSkillProposal["compatibility_status"];
  status?: BaseSkillProposal["status"];
  typed_text_review?: CombatV6TypedTextReview;
  typed_source_mechanics?: {reactive_damage?: Array<Record<string, unknown>>};
};

export type CombatDesignerGenerationRun = Omit<BaseCombatGenerationRun, "authoring_skill_proposals"> & {
  authoring_skill_proposals?: CombatDesignerSkillProposal[];
  persisted_status?: BaseCombatGenerationRun["status"];
  effective_status?: BaseCombatGenerationRun["status"];
  status_evidence?: CombatDesignerRunStatusEvidence;
  failure_summary?: CombatDesignerFailureSummary | null;
};

declare module "./types" {
  interface CombatAuthoringDraftListItem {
    display_name?: string;
    creative_status?: "DRAFT" | "FINALIZED";
    design_content_status?: "EMPTY" | "STRUCTURED" | "PLAN_SAVED";
  }

  interface CombatAuthoringDraftValue {
    authoring_track?: "TYPED_RUNTIME" | "CREATIVE_ONLY" | null;
    design_first_plan?: CombatDesignFirstPlan | null;
    design_first_plan_history?: CombatDesignFirstPlan[];
  }

  interface CombatAuthoringDraftRecord {
    authoring_track?: "TYPED_RUNTIME" | "CREATIVE_ONLY";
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
  }

  interface CombatAuthoringDirectProposal {
    design_status: "IN_PROGRESS" | "PENDING_REVIEW" | "ACCEPTED" | "REJECTED" | null;
    kit: {
      combat_identity: {element: string; combat_profession: string; team_role: string; rarity_tier?: string};
      core_mechanic: {name: string; rule: string; trigger: string; payoff: string; limitation: string};
      core_loop: string;
      resources: Array<{resource_id: string; name: string; purpose: string; capacity_hint?: string}>;
      design_tradeoffs?: string[];
      r_status: "DEFINED" | "NO_SKILL";
      skills: Record<string, {name: string; description: string; trigger: string; actions: string[]; numeric_hints?: string[]}>;
      states: string[];
      constellations: Array<{id: string; name: string; effect: string}>;
      rotations?: string[];
    } | null;
    numeric: {
      values: Array<{
        authoring_id: string;
        skill_slot?: string | null;
        label: string;
        value: string | number;
        unit: string;
        growth_scaled: boolean;
        level_12?: string | number | null;
        level_15?: string | number | null;
        rationale?: string;
      }>;
      rotations?: string[];
      design_notes?: string[];
    } | null;
    expanded_values?: Array<{
      authoring_id: string;
      label: string;
      value: string | number;
      unit: string;
      level_12?: string | number | null;
      level_15?: string | number | null;
      level_values?: Array<string | number>;
    }>;
    accepted_draft_id?: string | null;
  }

  interface CombatSkillKitGenerationRunV2 {
    generation_mode?: "runtime" | "design_first" | "authoring_direct" | null;
    authoring_direct_proposal?: CombatAuthoringDirectProposal | null;
    authoring_name_recovery_available?: boolean;
    authoring_mechanic_recovery_proposal?: CombatMechanicRecoveryProposal | null;
    generation_base_kit?: CombatSkillKitV2 | null;
  }
}
