export type JsonObject = Record<string, unknown>;

export interface V6B1SourceIdentity {
  source_run_id: string;
  source_stage_a_run_id: string;
  stage_a_sha256: string;
  response_sha256: string;
  raw_response_sha256?: string;
  artifact_sha256: string;
}

export interface V6B1RevisionFinding {
  field_path: string;
  code: string;
  category: string;
  status: string;
  detail: unknown;
  root_cause_id: string | null;
  required_design_information?: string | null;
  dependency_impact?: string | null;
}

export interface V6B1RevisionItem {
  root_cause_id: string;
  issue_codes: string[];
  source_paths: string[];
  original_values: Record<string, unknown>;
  cause: unknown;
  required_design_information: string;
  suggested_change_scope: string[];
  dependency_impact: string;
  resolution: string;
}

export interface V6B1RevisionMetadata {
  revision_id: string;
  source_run_id: string;
  version: number;
  parent_revision_id: string | null;
  candidate_sha256: string;
  validation_status: string;
  created_at: string;
}

export interface V6B1HandoffMetadata {
  handoff_id: string;
  source_run_id: string;
  source_revision_id: string;
  candidate_sha256: string;
  handoff_status: string;
  created_at: string;
}

export interface V6B1Diagnosis {
  schema_version: string;
  source_run: {
    run_id: string;
    status: string;
    revision: number;
    provider: string;
    model: string;
    created_at: string;
    updated_at: string;
  };
  source_identity: V6B1SourceIdentity;
  artifact: {
    artifact_id: string;
    status: string;
    artifact_sha256: string;
    response_contract: string;
    usage: Record<string, number> | null;
    finish_reason: string | null;
  };
  formal_validation: string;
  mapping_status: string;
  validation_status: string;
  provider_requests: 0;
  diagnostic_only: true;
  issues: V6B1RevisionFinding[];
  root_cause_groups: Array<{
    root_cause_id: string;
    issue_codes: string[];
    field_paths: string[];
    statuses: string[];
  }>;
  revision_items: V6B1RevisionItem[];
  intent: {
    roles: JsonObject;
    effects: JsonObject[];
    states: JsonObject[];
    choices: JsonObject[];
    feature_bindings: JsonObject[];
  };
  frozen_bindings: {
    resources: JsonObject[];
    features: JsonObject[];
    choices: JsonObject[];
    team_synergies: JsonObject[];
    runtime_gaps: JsonObject[];
  };
  q_modes: Array<{name: string; condition: string}>;
  allowed_moments: string[];
  revisions: V6B1RevisionMetadata[];
  handoffs: V6B1HandoffMetadata[];
}

export interface V6B1RevisionValidation {
  status: "SCHEMA_INVALID" | "NEEDS_DECISION" | "READY_FOR_B2_WITH_GAPS" | "READY_FOR_B2";
  formal_validation: string;
  json_schema_valid: boolean;
  pydantic_valid: boolean;
  mapping_status: string;
  issues: V6B1RevisionFinding[];
  root_cause_groups: V6B1Diagnosis["root_cause_groups"];
  revision_items: V6B1RevisionItem[];
  mapping: JsonObject | null;
}

export interface V6B1RevisionOperation {
  op: "add" | "replace" | "remove";
  path: string;
  expected: unknown;
  value?: unknown;
}

export interface V6B1Revision extends V6B1RevisionMetadata {
  schema_version: string;
  source_identity: V6B1SourceIdentity;
  operations: V6B1RevisionOperation[];
  changed_paths: string[];
  intent: V6B1Diagnosis["intent"];
  validation: V6B1RevisionValidation;
  b2_handoff_eligible: boolean;
  provider_requests: 0;
}

export interface V6B1Handoff extends V6B1HandoffMetadata {
  payload: {
    schema_version: string;
    source_identity: V6B1SourceIdentity;
    source_revision_version: number;
    validation_status: string;
    intent: V6B1Diagnosis["intent"];
    dependency_plan: JsonObject;
    runtime_gap_provenance: JsonObject[];
    b2_dispatch_status: "NOT_STARTED";
    provider_requests: 0;
  };
  validation?: V6B1RevisionValidation;
}

const API_BASE = (
  process.env.NEXT_PUBLIC_V6_B1_REVISION_API_BASE ?? "http://127.0.0.1:8100"
).replace(/\/+$/, "");
const RUNS_PATH = "/api/combat-designer/experiments/stage-b-decomposition/runs";

export class V6B1RevisionApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
  ) {
    super(message);
    this.name = "V6B1RevisionApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API_BASE + path, {
      ...init,
      credentials: "omit",
      headers: {
        "Content-Type": "application/json",
        ...init?.headers,
      },
    });
  } catch {
    throw new V6B1RevisionApiError(
      "无法连接隔离修订服务 " + API_BASE + "；确认本机 revision-server 正在运行。",
      0,
      "REVISION_SERVICE_UNAVAILABLE",
    );
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body && typeof body === "object"
      ? (body as {error?: {code?: string; message?: string}}).error
      : undefined;
    throw new V6B1RevisionApiError(
      error?.message ?? "隔离修订请求失败（HTTP " + response.status + "）。",
      response.status,
      error?.code ?? "REVISION_REQUEST_FAILED",
    );
  }
  return body as T;
}

function runPath(runId: string): string {
  return RUNS_PATH + "/" + encodeURIComponent(runId) + "/mechanism-intent-v2";
}

export const v6B1RevisionApi = {
  diagnosis(runId: string): Promise<V6B1Diagnosis> {
    return request(runPath(runId) + "/diagnosis");
  },
  revisions(runId: string): Promise<{revisions: V6B1RevisionMetadata[]; handoffs: V6B1HandoffMetadata[]}> {
    return request(runPath(runId) + "/revisions");
  },
  revision(runId: string, revisionId: string): Promise<V6B1Revision> {
    return request(runPath(runId) + "/revisions/" + encodeURIComponent(revisionId));
  },
  saveRevision(
    runId: string,
    payload: {
      source_identity: V6B1SourceIdentity;
      base_revision_id: string | null;
      base_candidate_sha256: string;
      approved_paths: string[];
      operations: V6B1RevisionOperation[];
      human_confirmed: true;
    },
  ): Promise<V6B1Revision> {
    return request(runPath(runId) + "/revisions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  prepareHandoff(
    runId: string,
    payload: {revision_id: string; candidate_sha256: string; human_confirmed: true},
  ): Promise<V6B1Handoff> {
    return request(runPath(runId) + "/handoffs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  handoff(runId: string, handoffId: string): Promise<V6B1Handoff> {
    return request(runPath(runId) + "/handoffs/" + encodeURIComponent(handoffId));
  },
};
