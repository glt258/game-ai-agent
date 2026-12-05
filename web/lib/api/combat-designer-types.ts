import type {
  CombatAuthoringDraftNumeric,
  CombatAuthoringDraftSkill,
  CombatSkillKitGenerationRunV2 as BaseCombatGenerationRun,
  CombatSkillKitV2,
  CombatSkillSlotV2,
  CombatV6TypedTextReview,
} from "./types";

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
  "before" | "skill" | "compatibility_status" | "status"
> & {
  skill: CombatAuthoringDraftSkill;
  before?: CombatAuthoringDraftSkill | null;
  compatibility_status?: BaseSkillProposal["compatibility_status"];
  status?: BaseSkillProposal["status"];
  typed_text_review?: CombatV6TypedTextReview;
  typed_source_mechanics?: {reactive_damage?: Array<Record<string, unknown>>};
};

export type CombatDesignerGenerationRun = Omit<BaseCombatGenerationRun, "authoring_skill_proposals"> & {
  authoring_skill_proposals?: CombatDesignerSkillProposal[];
};

declare module "./types" {
  interface CombatAuthoringDraftListItem {
    display_name?: string;
    creative_status?: "DRAFT" | "FINALIZED";
    design_content_status?: "EMPTY" | "STRUCTURED" | "PLAN_SAVED";
  }

  interface CombatAuthoringDraftValue {
    design_first_plan?: CombatDesignFirstPlan | null;
    design_first_plan_history?: CombatDesignFirstPlan[];
  }

  interface CombatAuthoringDraftRecord {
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

  interface CombatSkillKitGenerationRunV2 {
    generation_mode?: "runtime" | "design_first" | null;
    authoring_name_recovery_available?: boolean;
    authoring_mechanic_recovery_proposal?: CombatMechanicRecoveryProposal | null;
    generation_base_kit?: CombatSkillKitV2 | null;
  }
}
