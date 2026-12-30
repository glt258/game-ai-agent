import assert from "node:assert/strict";
import test from "node:test";

import {ApiClientError, apiClient, liveJobError, LIVE_JOB_CLIENT_TIMEOUT_MS} from "../lib/api/client";
import type {CharacterDraftProposal, CharacterDraftProposalCanonUpdateRequest, CharacterDraftProposalSaveRequest, CharacterDraftProposalUpdateRequest, CharacterGenerationProposalResponse, CharacterValidationRequest, CharacterValidationResponse, LLMProviderConnectionTestResponse, LLMProviderSettingsResponse, LiveJobStatusResponse, SavedCharacter, SavedCharacterDraftProposalRecord, SavedCharacterDraftProposalListResponse, SavedCharacterListResponse, SavedCharacterSaveResponse, CombatSkillKitV2} from "../lib/api/types";

const validationResponse: CharacterValidationResponse = {
  schema_version: "web-character-validation/0.1",
  status: "failed",
  request_id: "request_001",
  draft_id: "draft_001",
  validators: [{
    name: "canon_checker",
    status: "failed",
    code: "UNSUPPORTED_CANON_CLAIM",
    severity: "error",
    blocking: true,
    field_path: "faction_id",
    message: "The claim is not supported.",
    evidence_ids: [],
  }],
  canon: {
    status: "failed",
    checked_source_ids: [],
    summary: {errors: 1, warnings: 0, infos: 0},
    findings: [],
  },
  combat: {primary_role: "support", secondary_roles: []},
  pipeline: [
    {id: "input", label: "Edited Draft Input", status: "passed", detail: null},
    {id: "evaluation", label: "Evaluation", status: "passed", detail: null},
    {id: "canon", label: "Canon Check", status: "failed", detail: null},
    {id: "final", label: "Validation Result", status: "failed", detail: null},
  ],
  summary: {status: "failed", blocking: true, validator_count: 1, failed_count: 1, warning_count: 0},
};

const combatSkillFixture = {
  status: "DEFINED" as const,
  name: "测试技能",
  description: "合成技能数据。",
  input_type: "tap",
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

const combatKitFixture: CombatSkillKitV2 = {
  schema_version: "combat-skillkit/2.0",
  character_id: "test_character",
  display_name: "测试角色",
  design_version: "2.0.0",
  source_world: "test_fixture",
  source_fingerprint: "f".repeat(64),
  combat_identity: {element: "kinetic", combat_profession: "coordinator", team_role: "sub_dps"},
  skills: {
    basic_attack: combatSkillFixture,
    passive: combatSkillFixture,
    e: combatSkillFixture,
    q: combatSkillFixture,
    support: combatSkillFixture,
    r: {...combatSkillFixture, status: "NO_SKILL", name: null},
  },
  resources: [], states: [], triggers: [], timelines: [], level_scaling: {},
  constellations: [], team_synergy: {},
  validation_metadata: {review_state: "REVIEW_REQUIRED", findings: []},
};

test("live-job browser wait horizon exceeds the configured Web job maximum", () => {
  assert.equal(LIVE_JOB_CLIENT_TIMEOUT_MS, 620_000);
});

const requestPayload: CharacterValidationRequest = {
  request: {
    brief: "设计一个辅助角色。",
    hard_constraints: [],
    soft_preferences: [],
    forbidden_elements: [],
    desired_connections: [],
    request_id: "request_001",
  },
  draft: {
    draft_id: "draft_001",
    status: "draft",
    name: "林澈",
    canonical_character_id: null,
    legal_age_status: "unknown",
    gender: null,
    faction_id: null,
    occupation: "研究生助理",
    social_role: "志愿者",
    combat_role_profile: {primary_role: "support", secondary_roles: []},
    design_pitch: "以观察帮助同伴。",
    personality: ["冷静"],
    background: "她在研究中心协助公开活动。",
    story_hook: "她会参与新的校园志愿活动。",
    relationships: [],
    ability_concept: "稳定有限范围内的物品位置。",
    knowledge_scope: "仅接触公开信息。",
    canon_basis: [],
    new_design_elements: [],
    open_questions: [],
    constraint_notes: [],
    story_link: null,
    proposed_new_content: [],
  },
};

test("live job errors display the mapped failure status without calling it an HTTP response", () => {
  const failedJob: LiveJobStatusResponse = {
    schema_version: "web-live-job/0.2",
    job_id: "job_001",
    kind: "character_generation",
    status: "FAILED",
    provider: "deepseek",
    model: "deepseek-flash",
    elapsed_ms: 1200,
    result: null,
    error: {
      code: "MODEL_RESPONSE_INVALID",
      status_code: 502,
      message: "The model response did not satisfy the runtime contract.",
      stage: "generation",
      retryable: false,
      details: {},
      audit: null,
    },
  };

  const error = liveJobError(failedJob, "角色生成没有返回可用结果。");

  assert.equal(error.payload.error.code, "MODEL_RESPONSE_INVALID");
  assert.equal(error.statusCode, 0);
  assert.equal(error.statusLabel, "任务错误状态 502");
});

test("readiness accepts a typed HTTP 503 so the UI can explain database readiness", async () => {
  const originalFetch = globalThis.fetch;
  const readiness = {
    status: "not_ready",
    ready: false,
    service_instance_id: "instance-test",
    project_fingerprint: "a".repeat(64),
    database_fingerprint: "b".repeat(64),
    database_configured_path: "C:\\studio\\studio.db",
    database_opened_path: "C:\\studio\\studio.db",
    database_file_identity: "f4589764:00300000001c7853",
    database_schema_version: 11,
    database_readable: false,
    database_source_mode: "explicit",
    diagnostic_id: "diagnostic-test",
  } as const;
  globalThis.fetch = async (input) => {
    assert.equal(String(input), "/api/system/readiness");
    return new Response(JSON.stringify(readiness), {
      status: 503,
      headers: {"Content-Type": "application/json"},
    });
  };

  try {
    assert.deepEqual(await apiClient.getReadiness(), readiness);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("readiness exposes a network failure as a backend transport error", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new Error("connection refused");
  };

  try {
    await assert.rejects(apiClient.getReadiness(), (error: unknown) => {
      assert.ok(error instanceof ApiClientError);
      assert.equal(error.statusCode, 0);
      assert.equal(error.payload.error.code, "NETWORK_ERROR");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("live job accepts a review-first Character Generation V2 proposal result", async () => {
  const originalFetch = globalThis.fetch;
  const proposal: CharacterDraftProposal = {
    draft_id: "draft_001",
    proposal_version: "character_draft_proposal_v1",
    mode: "NEW_CHARACTER",
    generation_status: "GENERATED_DRAFT",
    review_status: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    edit_context: null,
    frozen_name: "Alice",
    name: "Alice",
    legal_age_status: "unknown",
    gender: "female",
    playable: null,
    rarity: null,
    faction_id: null,
    combat_role_profile: {primary_role: "support", secondary_roles: []},
    occupation: "路线记录员",
    social_role: null,
    design_pitch: "记录安全的交接步骤。",
    personality: [],
    background: "合成测试背景。",
    story_hook: "遇到一条缺页记录。",
    ability_concept: null,
    knowledge_scope: null,
    relationship_ideas: [],
    visual_direction: null,
    missing_fields: ["social_role", "ability_concept", "knowledge_scope"],
    optional_missing_fields: ["personality", "relationship_ideas", "visual_direction"],
    field_issues: [],
    unmapped_fields: {},
    normalized_fields: [],
    new_design_fields: ["occupation", "design_pitch", "background", "story_hook"],
  };
  const generation: CharacterGenerationProposalResponse = {
    schema_version: "web-character-generation-proposal/0.1",
    status: "review_required",
    request: {
      brief: "合成角色需求。",
      hard_constraints: [],
      soft_preferences: [],
      forbidden_elements: [],
      desired_connections: [],
      request_id: "request_001",
      combat_role_profile: {primary_role: "support", secondary_roles: []},
    },
    proposal,
    plan: null,
    validators: [],
    model_invocations: [],
    usage_summary: {
      invocation_count: 0,
      reported_usage_count: 0,
      known_input_tokens: 0,
      known_output_tokens: 0,
      known_total_tokens: 0,
      complete: true,
    },
    pipeline: [],
    audit: {canon_checker_run: false, evaluation_run: false},
  };
  const result: LiveJobStatusResponse = {
    schema_version: "web-live-job/0.2",
    job_id: "job_001",
    kind: "character_generation",
    status: "SUCCEEDED",
    provider: "deepseek",
    model: "deepseek-flash",
    elapsed_ms: 10,
    result: generation,
    error: null,
  };
  globalThis.fetch = async () => new Response(JSON.stringify(result), {
    status: 200,
    headers: {"Content-Type": "application/json"},
  });

  try {
    const received = await apiClient.getCharacterLiveJob("job_001");
    assert.equal(received.status, "SUCCEEDED");
    assert.equal((received.result as CharacterGenerationProposalResponse).proposal.proposal_version, "character_draft_proposal_v1");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("validateCharacter returns a failed business result from HTTP 200", async () => {
  const originalFetch = globalThis.fetch;
  let capturedBody = "";
  globalThis.fetch = async (input, init) => {
    assert.equal(input, "/api/characters/validate");
    capturedBody = String(init?.body);
    return new Response(JSON.stringify(validationResponse), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const response = await apiClient.validateCharacter(requestPayload);
    assert.equal(response.status, "failed");
    assert.deepEqual(JSON.parse(capturedBody), requestPayload);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("validateCharacter parses a safe 422 error envelope", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    error: {
      code: "DRAFT_CONTRACT_INVALID",
      message: "Draft structure is invalid.",
      stage: "validation",
      retryable: false,
      details: {field: "legal_age_status"},
      audit: null,
    },
  }), {status: 422, headers: {"Content-Type": "application/json"}});

  try {
    await assert.rejects(
      () => apiClient.validateCharacter(requestPayload),
      (error: unknown) => error instanceof ApiClientError
        && error.statusCode === 422
        && error.payload.error.code === "DRAFT_CONTRACT_INVALID"
        && error.payload.error.message === "Draft structure is invalid.",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("validateCharacter separates a network failure from a business validation failure", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new Error("connection refused");
  };

  try {
    await assert.rejects(
      () => apiClient.validateCharacter(requestPayload),
      (error: unknown) => error instanceof ApiClientError
        && error.statusCode === 0
        && error.payload.error.code === "NETWORK_ERROR",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer preserves unknown Provider state for an unstructured HTTP failure", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response("upstream connection closed", {
    status: 500,
    headers: {"Content-Type": "text/plain"},
  });

  try {
    await assert.rejects(
      () => apiClient.generateCombatSkillKitWithAI({
        character_id: "char_office_006",
        brief: "合成诊断测试。",
        scope: ["all"],
      }),
      (error: unknown) => {
        if (!(error instanceof ApiClientError)) return false;
        const failure = error.payload.error;
        return error.statusCode === 500
          && failure.code === "HTTP_ERROR"
          && failure.stage === "http"
          && failure.retryable === false
          && failure.message.includes("Provider 是否已调用未知")
          && failure.details.reason_code === "UNSTRUCTURED_HTTP_ERROR"
          && failure.details.body_parse_status === "invalid_json"
          && failure.details.provider_call_status === "UNKNOWN"
          && failure.details.provider_http_status === null
          && failure.details.attempt_count === null
          && failure.details.retry_count === null;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("read-only list HTTP failures identify the request without implying a Provider call", async () => {
  const originalFetch = globalThis.fetch;
  const requests: string[] = [];
  globalThis.fetch = async (input, init) => {
    requests.push(`${init?.method} ${String(input)}`);
    return new Response("Internal Server Error", {
      status: 500,
      headers: {"Content-Type": "text/plain"},
    });
  };

  try {
    const checks = [
      {
        run: () => apiClient.listCombatDesignerCharacters(),
        path: "/api/combat-designer/characters",
      },
      {
        run: () => apiClient.listCombatSkillKitDrafts(),
        path: "/api/combat-designer/drafts",
      },
    ];

    for (const check of checks) {
      await assert.rejects(
        check.run,
        (error: unknown) => error instanceof ApiClientError
          && error.statusCode === 500
          && error.payload.error.code === "HTTP_ERROR"
          && !error.message.includes("Provider")
          && error.message.includes(`GET ${check.path}`)
          && error.message.includes("诊断编号：HTTP_ERROR")
          && error.payload.error.details.provider_call_status === "NOT_APPLICABLE"
          && error.payload.error.details.request_path === check.path,
      );
    }

    assert.deepEqual(requests, [
      "GET /api/combat-designer/characters",
      "GET /api/combat-designer/drafts",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("read-only GET errors preserve server diagnostics but remove irrelevant Provider uncertainty", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    error: {
      code: "INTERNAL_ERROR",
      message: "服务处理请求时发生内部错误，诊断编号：diag-read-500。本次模型是否已调用未知，请先检查诊断后再决定是否重试。",
      stage: "web",
      retryable: false,
      details: {
        diagnostic_reference: "diag-read-500",
        provider_call_status: "UNKNOWN",
        provider_http_status: null,
        attempt_count: null,
        retry_count: null,
      },
      audit: null,
    },
  }), {status: 500, headers: {"Content-Type": "application/json"}});

  try {
    await assert.rejects(
      () => apiClient.listCombatDesignerCharacters(),
      (error: unknown) => error instanceof ApiClientError
        && error.statusCode === 500
        && error.payload.error.code === "INTERNAL_ERROR"
        && !error.message.includes("模型是否已调用未知")
        && error.message.includes("diag-read-500")
        && error.message.includes("GET /api/combat-designer/characters")
        && error.payload.error.details.provider_call_status === "NOT_APPLICABLE"
        && error.payload.error.details.diagnostic_reference === "diag-read-500",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer rejects a partial error envelope instead of crashing error diagnostics", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    error: {code: "INTERNAL_ERROR", message: "incomplete response"},
  }), {status: 500, headers: {"Content-Type": "application/json"}});

  try {
    await assert.rejects(
      () => apiClient.generateCombatSkillKitWithAI({
        character_id: "char_office_006",
        brief: "合成诊断测试。",
        scope: ["all"],
      }),
      (error: unknown) => error instanceof ApiClientError
        && error.statusCode === 500
        && error.payload.error.code === "HTTP_ERROR"
        && error.payload.error.details.body_parse_status === "unexpected_json_shape"
        && error.payload.error.details.provider_call_status === "UNKNOWN"
        && error.payload.error.details.attempt_count === null,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("validateCharacter rejects an invalid successful response as a contract error", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    schema_version: "web-character-validation/0.1",
    status: "passed",
  }), {status: 200, headers: {"Content-Type": "application/json"}});

  try {
    await assert.rejects(
      () => apiClient.validateCharacter(requestPayload),
      (error: unknown) => error instanceof ApiClientError
        && error.statusCode === 200
        && error.payload.error.code === "VALIDATION_RESPONSE_INVALID",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer loads role records and creates a separate review-first draft", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  const draft = {
    schema_version: "combat-skillkit-draft-record/2.0",
    draft_id: "combat-kit-test",
    character_id: combatKitFixture.character_id,
    source_fingerprint: combatKitFixture.source_fingerprint,
    kit: combatKitFixture,
    review: null,
    review_state: "REVIEW_REQUIRED",
    revision: 1,
    created_at: "2026-10-25T00:00:00Z",
    updated_at: "2026-10-25T00:00:00Z",
  };
  globalThis.fetch = async (input, init) => {
    calls.push(String(input));
    if (input === "/api/combat-designer/characters") {
      return new Response(JSON.stringify({schema_version: "combat-designer-roster/2.0", characters: [{character_id: "test_character", display_name: "测试角色", source_status: "CANON", source_fingerprint: "f".repeat(64), combat_identity: combatKitFixture.combat_identity, design_version: "2.0.0"}]}), {status: 200, headers: {"Content-Type": "application/json"}});
    }
    if (input === "/api/combat-designer/characters/test_character") {
      return new Response(JSON.stringify({schema_version: "combat-designer-character/2.0", character_id: "test_character", display_name: "测试角色", source_status: "CANON", source_fingerprint: "f".repeat(64), kit: combatKitFixture, character_context: {personality: []}}), {status: 200, headers: {"Content-Type": "application/json"}});
    }
    assert.equal(input, "/api/combat-designer/drafts");
    assert.equal(init?.method, "POST");
    assert.deepEqual(JSON.parse(String(init?.body)), {kit: combatKitFixture, source_fingerprint: combatKitFixture.source_fingerprint});
    return new Response(JSON.stringify(draft), {status: 201, headers: {"Content-Type": "application/json"}});
  };
  try {
    const roster = await apiClient.listCombatDesignerCharacters();
    const character = await apiClient.getCombatDesignerCharacter("test_character");
    const saved = await apiClient.createCombatSkillKitDraft(combatKitFixture);
    assert.equal(roster.characters[0].character_id, "test_character");
    assert.equal(character.kit.skills.r.status, "NO_SKILL");
    assert.equal(saved.review_state, "REVIEW_REQUIRED");
    assert.deepEqual(calls, ["/api/combat-designer/characters", "/api/combat-designer/characters/test_character", "/api/combat-designer/drafts"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer evaluation and simulation use versioned contracts", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(String(input));
    if (input === "/api/combat-designer/evaluate") {
      const body = JSON.parse(String(init?.body));
      assert.equal(body.kit.character_id, "test_character");
      assert.deepEqual(Object.keys(body), ["kit"]);
      return new Response(JSON.stringify({schema_version: "combat-skillkit-evaluation/2.0", status: "REVIEW_REQUIRED", review_state: "REVIEW_REQUIRED", findings: [{code: "NEEDS_REVIEW", field_path: "skills.q", blocking: true, message: "待审", suggestion: "补齐"}], summary: "检查完成"}), {status: 200, headers: {"Content-Type": "application/json"}});
    }
    if (String(input) === "/api/combat-designer/drafts/test_draft/review") {
      assert.equal(init?.method, "POST");
      assert.deepEqual(JSON.parse(String(init?.body)), {expected_revision: 4});
      return new Response(JSON.stringify({schema_version: "combat-skillkit-evaluation/2.0", status: "REVIEW_REQUIRED", review_state: "REVIEW_REQUIRED", findings: [{code: "NEEDS_REVIEW", field_path: "skills.q", blocking: true, message: "待审", suggestion: "补齐"}], summary: "审核记录已保存"}), {status: 200, headers: {"Content-Type": "application/json"}});
    }
    assert.equal(input, "/api/combat-designer/simulate");
    assert.equal(JSON.parse(String(init?.body)).events[0].kind, "wait");
    return new Response(JSON.stringify({schema_version: "combat-skillkit-simulation/2.0", status: "COMPLETED_WITH_SCENARIO_INPUTS", model_scope: "DISCRETE_RULE_EVENTS_ONLY", active_actor_id: "test_character", support_meter: {value: 0, cap: 0}, events: [], states: {}, assumptions: [], reaction_rule_version: null}), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const evaluation = await apiClient.evaluateCombatSkillKit(combatKitFixture);
    const savedReview = await apiClient.persistCombatSkillKitDraftReview("test_draft", 4);
    const simulation = await apiClient.simulateCombatSkillKit({kits: [combatKitFixture], events: [{at_ms: 0, kind: "wait"}]});
    assert.equal(evaluation.findings[0].code, "NEEDS_REVIEW");
    assert.equal(savedReview.summary, "审核记录已保存");
    assert.equal(simulation.status, "COMPLETED_WITH_SCENARIO_INPUTS");
    assert.equal(simulation.model_scope, "DISCRETE_RULE_EVENTS_ONLY");
    assert.deepEqual(calls, ["/api/combat-designer/evaluate", "/api/combat-designer/drafts/test_draft/review", "/api/combat-designer/simulate"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("character live job endpoints use the shared job contract", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(String(input));
    if (String(input) === "/api/characters/generate/jobs") {
      assert.equal(init?.method, "POST");
      return new Response(JSON.stringify({
        schema_version: "web-live-job/0.2",
        job_id: "character_job_123",
        kind: "character_generation",
        status: "PENDING",
        provider: "deepseek",
        model: "deepseek-v4-pro",
        poll_after_ms: 1500,
      }), {status: 202, headers: {"Content-Type": "application/json"}});
    }
    return new Response(JSON.stringify({
      schema_version: "web-live-job/0.2",
      job_id: "character_job_123",
      kind: "character_generation",
      status: "FAILED",
      provider: "deepseek",
      model: "deepseek-v4-pro",
      elapsed_ms: 12,
      result: null,
      error: {code: "PROVIDER_UNAVAILABLE", message: "模型服务暂时不可用", stage: "provider", retryable: true, details: {}, audit: null},
    }), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const accepted = await apiClient.createCharacterLiveJob({
      brief: "中文实时角色。",
      hard_constraints: [],
      soft_preferences: [],
      forbidden_elements: [],
      desired_connections: [],
      request_id: null,
      combat_role_profile: null,
    });
    const result = await apiClient.getCharacterLiveJob(accepted.job_id);
    assert.equal(accepted.kind, "character_generation");
    assert.equal(result.status, "FAILED");
    assert.deepEqual(calls, ["/api/characters/generate/jobs", "/api/characters/generate/jobs/character_job_123"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("existing-character edit jobs accept and validate persisted patch results", async () => {
  const originalFetch = globalThis.fetch;
  const calls: {url: string; method: string | undefined; body: string}[] = [];
  const savedRecord = {
    schema_version: "web-character-draft-proposal-record/0.1",
    proposal_id: "proposal_edit_001",
    review_state: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    revision: 2,
    created_at: "2026-10-30T00:00:00Z",
    updated_at: "2026-10-30T00:00:01Z",
    generation: null,
    validation: null,
    proposal: {
      proposal_version: "character_draft_proposal_v1",
      draft_id: "draft_edit_001",
      mode: "EXISTING_CHARACTER_EDIT",
      edit_context: {
        target_character_id: "char_test_001",
        target_name: "Synthetic Character",
        source_fingerprint: "a".repeat(64),
        accepted_changes: {},
        proposal_only_changes: {},
        ai_history: [],
        revision_history: [],
      },
    },
  };
  globalThis.fetch = async (input, init) => {
    const url = String(input);
    calls.push({url, method: init?.method, body: String(init?.body ?? "")});
    if (url.endsWith("/edit-suggestions/jobs")) {
      return new Response(JSON.stringify({
        schema_version: "web-live-job/0.2",
        job_id: "edit_job_001",
        kind: "character_edit_suggestion",
        status: "PENDING",
        provider: "deepseek",
        model: "deepseek-flash",
        poll_after_ms: 1500,
      }), {status: 202, headers: {"Content-Type": "application/json"}});
    }
    return new Response(JSON.stringify({
      schema_version: "web-live-job/0.2",
      job_id: "edit_job_001",
      kind: "character_edit_suggestion",
      status: "SUCCEEDED",
      provider: "deepseek",
      model: "deepseek-flash",
      elapsed_ms: 10,
      result: savedRecord,
      error: null,
    }), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const accepted = await apiClient.createCharacterEditSuggestionLiveJob("proposal_edit_001", {
      expected_revision: 1,
      request: "只修改性格。",
      fields: ["personality"],
    });
    const result = await apiClient.getCharacterLiveJob(accepted.job_id);
    assert.equal(accepted.kind, "character_edit_suggestion");
    assert.equal(result.kind, "character_edit_suggestion");
    assert.equal((result.result as SavedCharacterDraftProposalRecord).revision, 2);
    assert.deepEqual(JSON.parse(calls[0].body), {
      expected_revision: 1,
      request: "只修改性格。",
      fields: ["personality"],
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer AI endpoint is explicit and returns an unapproved proposal", async () => {
  const originalFetch = globalThis.fetch;
  const response = {schema_version: "combat-skillkit-ai-result/2.0", kit: combatKitFixture, review_state: "REVIEW_REQUIRED", provider_audit: {provider: "fake", model: "fake-model", invocation_id: "invocation_test", response_contract: "combat_skillkit_v2", usage: null}};
  globalThis.fetch = async (input, init) => {
    assert.equal(input, "/api/combat-designer/ai/generate");
    assert.deepEqual(JSON.parse(String(init?.body)), {character_id: "test_character", brief: "保留其他技能，只调整 Q", scope: ["skills.q"]});
    return new Response(JSON.stringify(response), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const result = await apiClient.generateCombatSkillKitWithAI({character_id: "test_character", brief: "保留其他技能，只调整 Q", scope: ["skills.q"]});
    assert.equal(result.review_state, "REVIEW_REQUIRED");
    assert.equal(result.provider_audit.response_contract, "combat_skillkit_v2");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer appends transport budget only through explicit authorization and revision", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 6,
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    workflow_mode: "product_workbench_vnext",
    run_id: "budget_run",
    revision: 12,
    character_id: "synthetic_character",
    source_fingerprint: "synthetic_fingerprint",
    provider: "fake",
    model: "fake-model",
    status: "SUCCEEDED",
    current_stage: "human_review",
    stage_status: {},
    core_proposal: null, skill_proposal: null, numeric_proposal: null, final_kit: null, error: null,
    audits: [], cancel_requested: false, resume_available: false, resume_count: 0,
    max_provider_calls: 2, manual_resume_call_limit: 0,
    created_at: "2026-12-22T00:00:00Z", updated_at: "2026-12-22T00:00:00Z",
    provider_transport_budget: {schema_version: "combat-provider-transport-budget/1.0",
      limit: 9, used: 6, remaining: 3, extension_step: 3, max_limit: 18,
      logical_calls: 6, reservation_count: 6, reserved: 0, dispatched: 6,
      responses_received: 6, state_unknown: 0, blocked: 1, retries: 0, legacy_detail_complete: true},
  };
  globalThis.fetch = async (input, init) => {
    calls.push(String(input));
    assert.equal(init?.method, "POST");
    assert.deepEqual(JSON.parse(String(init?.body)), {
      authorized_budget_extension: true, expected_revision: 11, increment: 3,
    });
    return new Response(JSON.stringify(run), {status: 200, headers: {"Content-Type": "application/json"}});
  };
  try {
    const updated = await apiClient.extendCombatProviderTransportBudget("budget_run", 11, 3);
    assert.equal(updated.provider_transport_budget?.remaining, 3);
    assert.deepEqual(calls, ["/api/combat-designer/ai/generation-runs/budget_run/transport-budget/extend"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer restores a fully resolved constellation proposal", async () => {
  const originalFetch = globalThis.fetch;
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 4,
    workflow_mode: "product_workbench_vnext",
    run_id: "constellation_run_001",
    character_id: "char_launch_001",
    source_fingerprint: "fingerprint",
    provider: "fake",
    model: "fake-model",
    status: "SUCCEEDED",
    current_stage: "numeric_constellations",
    stage_status: {},
    core_proposal: null,
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 4,
    manual_resume_call_limit: 1,
    created_at: "2026-10-29T00:00:00Z",
    updated_at: "2026-10-29T00:00:00Z",
    authoring_numeric_proposal: {
      attempt_id: "attempt_001",
      expected_revision: 1,
      target_authoring_id: null,
      target_constellation_id: null,
      proposal_scope: "constellations",
      completion_only: false,
      numeric: {schema_version: "combat_authoring_numeric_ir_v1", values: [], constellations: [], rotations: []},
      compatibility_status: "STALE",
      mapping_status: "MAPPED",
      status: "APPLIED",
      constellation_items: [],
      constellation_resolutions: {C1: "APPLIED", C2: "APPLIED", C3: "APPLIED", C4: "APPLIED", C5: "APPLIED", C6: "APPLIED"},
    },
  };
  globalThis.fetch = async (input) => {
    assert.equal(input, "/api/combat-designer/ai/generation-runs/constellation_run_001");
    return new Response(JSON.stringify(run), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const restored = await apiClient.getCombatSkillKitGenerationRun("constellation_run_001");
    assert.equal(restored.authoring_numeric_proposal?.status, "APPLIED");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer accepts the integrated Stage B and Stage C numeric review projection", async () => {
  const originalFetch = globalThis.fetch;
  const proposal = {
    values: [{
      authoring_id: "skill_e_cooldown_seconds",
      target_id: "skill_e_cooldown_seconds",
      target_fingerprint: "a".repeat(64),
      label: "E 冷却时间",
      value: "12",
      unit: "seconds",
    }],
    constellations: Array.from({length: 6}, (_, index) => ({
      id: `C${index + 1}`,
      name: `测试命座${index + 1}`,
      effect: `效果${index + 1}`,
    })),
    design_basis: {},
  };
  const integrated = {
    schema_version: "integrated_skill_numeric_design/1",
    status: "CALIBRATED",
    initial: {source_stage: "stage_b", calibration_status: "INITIAL", proposal},
    calibrated: {source_stage: "stage_c", calibration_status: "CALIBRATED", proposal},
    calibration_changes: [],
    mechanism_adjustment_suggestions: [],
    fingerprints: {design_fingerprint: "b".repeat(64)},
  };
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 5,
    workflow_mode: "legacy_full",
    run_id: "integrated_numeric_run",
    character_id: "char_launch_001",
    source_fingerprint: "fingerprint",
    provider: "fake",
    model: "fake-model",
    status: "SUCCEEDED",
    current_stage: "human_review",
    stage_status: {},
    core_proposal: null,
    skill_proposal: null,
    numeric_proposal: null,
    integrated_numeric_design: integrated,
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 6,
    manual_resume_call_limit: 1,
    created_at: "2026-11-10T00:00:00Z",
    updated_at: "2026-11-10T00:00:00Z",
  };
  globalThis.fetch = async (input) => {
    assert.equal(input, "/api/combat-designer/ai/generation-runs/integrated_numeric_run");
    return new Response(JSON.stringify(run), {status: 200, headers: {"Content-Type": "application/json"}});
  };

  try {
    const restored = await apiClient.getCombatSkillKitGenerationRun("integrated_numeric_run");
    assert.equal(restored.pipeline_version, 5);
    assert.equal(restored.integrated_numeric_design?.status, "CALIBRATED");
    assert.equal(restored.integrated_numeric_design?.initial.proposal.values[0].target_id, "skill_e_cooldown_seconds");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer Stage C recovery calls offline replay and delete endpoints explicitly", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 2,
    run_id: "numeric_run_001",
    character_id: "char_office_006",
    source_fingerprint: "fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "QUEUED",
    current_stage: "compile",
    stage_status: {},
    core_proposal: null,
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: "2026-10-26T00:00:00Z",
    updated_at: "2026-10-26T00:00:00Z",
  };
  globalThis.fetch = async (input, init) => {
    calls.push(`${init?.method}:${String(input)}`);
    return new Response(JSON.stringify(run), {status: 202});
  };

  try {
    await apiClient.replayCombatSkillKitNumericStage("numeric_run_001");
    await apiClient.deleteCombatSkillKitDiagnosticArtifact("numeric_run_001");
    assert.deepEqual(calls, [
      "POST:/api/combat-designer/ai/generation-runs/numeric_run_001/replay-stage-c",
      "DELETE:/api/combat-designer/ai/generation-runs/numeric_run_001/diagnostic-artifact",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Combat Designer Stage C replay and diagnostic deletion use distinct safe endpoints", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 2,
    run_id: "numeric_run_001",
    character_id: "char_office_006",
    source_fingerprint: "fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "QUEUED",
    current_stage: "compile",
    stage_status: {},
    core_proposal: null,
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: "2026-10-26T00:00:00Z",
    updated_at: "2026-10-26T00:00:00Z",
  };
  globalThis.fetch = async (input, init) => {
    calls.push(`${init?.method}:${String(input)}`);
    return new Response(JSON.stringify(run), {status: 202});
  };

  try {
    await apiClient.replayCombatSkillKitNumericStage("numeric_run_001");
    await apiClient.deleteCombatSkillKitDiagnosticArtifact("numeric_run_001");
    assert.deepEqual(calls, [
      "POST:/api/combat-designer/ai/generation-runs/numeric_run_001/replay-stage-c",
      "DELETE:/api/combat-designer/ai/generation-runs/numeric_run_001/diagnostic-artifact",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

const savedCharacter: SavedCharacter = {
  character_id: "character_001",
  current_revision_id: "revision_001",
  current_kit_assignment_id: null,
  created_at: "2026-09-02T00:00:00Z",
  updated_at: "2026-09-02T00:00:00Z",
  revision: {revision_id: "revision_001", kind: "GENERATED", parent_revision_id: null, created_at: "2026-09-02T00:00:00Z", is_current: true},
  draft: requestPayload.draft,
  request: requestPayload.request,
  plan: null,
  associations: [],
  kit: null,
  derived: {freshness_by_association_id: {}, compatibility_by_association_id: {}, structural_validation: null},
  history: [],
};

test("Saved Character client keeps list/open/save endpoints typed", async () => {
  const originalFetch = globalThis.fetch;
  const payload = {
    schema_version: "web-saved-character-save/0.1" as const,
    request: savedCharacter.request,
    draft: savedCharacter.draft,
    plan: null,
    associations: [],
  };
  const calls: string[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(`${init?.method}:${String(input)}`);
    if (String(input) === "/api/saved-characters" && init?.method === "GET") {
      const list: SavedCharacterListResponse = {schema_version: "web-saved-character-list/0.1", characters: [], total: 0};
      return new Response(JSON.stringify(list), {status: 200});
    }
    if (String(input) === "/api/saved-characters/character_001" && init?.method === "GET") {
      return new Response(JSON.stringify(savedCharacter), {status: 200});
    }
    assert.equal(init?.method, "POST");
    assert.deepEqual(JSON.parse(String(init?.body)), payload);
    const response: SavedCharacterSaveResponse = {schema_version: "web-saved-character-save/0.1", saved: savedCharacter};
    return new Response(JSON.stringify(response), {status: 201});
  };
  try {
    assert.equal((await apiClient.listSavedCharacters()).total, 0);
    assert.equal((await apiClient.openSavedCharacter("character_001")).character_id, "character_001");
    assert.equal((await apiClient.createSavedCharacter(payload)).saved.current_revision_id, "revision_001");
    assert.deepEqual(calls, [
      "GET:/api/saved-characters",
      "GET:/api/saved-characters/character_001",
      "POST:/api/saved-characters",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("LLM settings client uses local settings and connection-test endpoints", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  const settings: LLMProviderSettingsResponse = {
    schema_version: "web-llm-provider-settings/0.1",
    configuration_source: "user_settings",
    configuration_status: "ready",
    provider: "deepseek",
    model: "user-model",
    base_url: "https://api.deepseek.com",
    api_key_configured: true,
    api_key_masked: "••••••••",
    credential_source: "user_settings",
    error_code: null,
    providers: [
      {id: "deepseek", label: "DeepSeek official API", requires_base_url: false, known_transport_models: [], supports_chat_completions: true},
      {id: "openai", label: "OpenAI API", requires_base_url: false, known_transport_models: [], supports_chat_completions: true},
      {id: "openai_compatible", label: "OpenAI Compatible", requires_base_url: true, known_transport_models: [], supports_chat_completions: true},
    ],
  };
  const connection: LLMProviderConnectionTestResponse = {
    outcome: "FAILED",
    code: "LLM_AUTHENTICATION_FAILED",
    message: "Authentication failed.",
    provider: "deepseek",
    model: "user-model",
    elapsed_ms: 5,
    request_id: null,
    input_tokens: null,
    output_tokens: null,
    total_tokens: null,
  };
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method}:${path}`);
    if (path === "/api/settings/llm" && init?.method === "GET") {
      return new Response(JSON.stringify(settings), {status: 200});
    }
    if (path === "/api/settings/llm" && init?.method === "PUT") {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      assert.equal(body.api_key, "temporary-key");
      return new Response(JSON.stringify(settings), {status: 200});
    }
    assert.equal(path, "/api/settings/llm/test");
    assert.equal(init?.method, "POST");
    assert.equal((JSON.parse(String(init?.body)) as Record<string, unknown>).api_key, "temporary-key");
    return new Response(JSON.stringify(connection), {status: 200});
  };

  try {
    assert.equal((await apiClient.getLLMProviderSettings()).provider, "deepseek");
    const updated = await apiClient.saveLLMProviderSettings({provider: "deepseek", model: "user-model", api_key: "temporary-key"});
    assert.equal(updated.api_key_masked, "••••••••");
    const tested = await apiClient.testLLMProviderConnection({provider: "deepseek", model: "user-model", api_key: "temporary-key"});
    assert.equal(tested.outcome, "FAILED");
    assert.deepEqual(calls, [
      "GET:/api/settings/llm",
      "PUT:/api/settings/llm",
      "POST:/api/settings/llm/test",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("LLM settings expose a retired saved route as invalid without offering it", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    schema_version: "web-llm-provider-settings/0.1",
    configuration_source: "user_settings",
    configuration_status: "invalid",
    provider: "retired_provider",
    model: "deepseek-flash",
    base_url: "https://legacy.invalid/v1",
    api_key_configured: false,
    api_key_masked: null,
    credential_source: "unavailable",
    error_code: "LLM_PROVIDER_UNSUPPORTED",
    providers: [
      {id: "deepseek", label: "DeepSeek official API", requires_base_url: false, known_transport_models: [], supports_chat_completions: true},
      {id: "openai", label: "OpenAI API", requires_base_url: false, known_transport_models: [], supports_chat_completions: true},
      {id: "openai_compatible", label: "OpenAI Compatible", requires_base_url: true, known_transport_models: [], supports_chat_completions: true},
    ],
  }), {status: 200, headers: {"Content-Type": "application/json"}});

  try {
    const settings = await apiClient.getLLMProviderSettings();
    assert.equal(settings.configuration_status, "invalid");
    assert.equal(settings.provider, "retired_provider");
    assert.equal(settings.error_code, "LLM_PROVIDER_UNSUPPORTED");
    assert.deepEqual(settings.providers.map((provider) => provider.id), [
      "deepseek", "openai", "openai_compatible",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("saved Character Proposal client covers list, reopen, edit, review, Canon update, and reject", async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  const proposal = {
    draft_id: "draft_saved_001",
    proposal_version: "character_draft_proposal_v1",
    mode: "NEW_CHARACTER",
    generation_status: "GENERATED_DRAFT",
    review_status: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    edit_context: null,
    name: "Synthetic proposal",
  } as unknown as CharacterDraftProposal;
  const generation = {
    schema_version: "web-character-generation-proposal/0.1",
    status: "review_required",
    proposal,
    validators: [],
    model_invocations: [],
    pipeline: [],
    audit: {},
  } as unknown as CharacterGenerationProposalResponse;
  const record = {
    schema_version: "web-character-draft-proposal-record/0.1",
    proposal_id: "proposal/1",
    review_state: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    revision: 1,
    created_at: "2026-10-23T00:00:00Z",
    updated_at: "2026-10-23T00:00:00Z",
    mode: "NEW_CHARACTER",
    target_character_id: null,
    generation,
    proposal,
    validation: null,
    sibling_proposals_by_concept_id: {concept_two: "proposal/2"},
  } as unknown as SavedCharacterDraftProposalRecord;
  const editRecord = {
    ...record,
    review_state: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    generation: null,
    proposal: {
      ...proposal,
      draft_id: "draft_edit_001",
      mode: "EXISTING_CHARACTER_EDIT",
      edit_context: {
        target_character_id: "char_synthetic_001",
        target_name: "Synthetic character",
        source_fingerprint: "a".repeat(64),
        accepted_changes: {"personality.surface_traits": ["谨慎"]},
        proposal_only_changes: {},
        ai_history: [],
        revision_history: [],
        formal_update: null,
      },
    },
  } as unknown as SavedCharacterDraftProposalRecord;
  const list = {
    schema_version: "web-character-draft-proposal-list/0.1",
    proposals: [{
      proposal_id: record.proposal_id,
      name: proposal.name,
      review_state: "REVIEW_REQUIRED",
      canon_status: "NOT_RUN",
      revision: 1,
      created_at: record.created_at,
      updated_at: record.updated_at,
      mode: "NEW_CHARACTER",
      target_character_id: null,
    }],
    total: 1,
  } as SavedCharacterDraftProposalListResponse;

  globalThis.fetch = async (input, init) => {
    calls.push(`${init?.method ?? "GET"} ${input}`);
    const response = String(input) === "/api/characters/proposals" && init?.method === "GET"
      ? list
      : String(input).endsWith("/update-canon")
        ? editRecord
      : record;
    return new Response(JSON.stringify(response), {
      status: 200,
      headers: {"Content-Type": "application/json"},
    });
  };

  try {
    const save: CharacterDraftProposalSaveRequest = {
      schema_version: "web-character-draft-proposal-save/0.1",
      generation,
      proposal,
    };
    const update: CharacterDraftProposalUpdateRequest = {
      schema_version: "web-character-draft-proposal-save/0.1",
      expected_revision: 1,
      proposal,
    };
    assert.equal((await apiClient.listSavedCharacterProposals()).total, 1);
    const reopened = await apiClient.openSavedCharacterProposal(record.proposal_id);
    assert.equal(reopened.proposal_id, record.proposal_id);
    assert.deepEqual(reopened.sibling_proposals_by_concept_id, {concept_two: "proposal/2"});
    await apiClient.createSavedCharacterProposal(save);
    await apiClient.updateSavedCharacterProposal(record.proposal_id, update);
    await apiClient.validateSavedCharacterProposal(record.proposal_id, {
      confirmation: "I_CONFIRM_PROPOSAL_REVIEW",
    });
    const canonUpdate: CharacterDraftProposalCanonUpdateRequest = {
      expected_revision: 2,
      confirmation: "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE",
    };
    const canonUpdated = await apiClient.updateSavedCharacterCanon(record.proposal_id, canonUpdate);
    assert.equal(canonUpdated.proposal.mode, "EXISTING_CHARACTER_EDIT");
    await apiClient.rejectSavedCharacterProposal(record.proposal_id, {
      expected_revision: 1,
      confirmation: "I_CONFIRM_PROPOSAL_REJECTION",
    });
    assert.deepEqual(calls, [
      "GET /api/characters/proposals",
      "GET /api/characters/proposals/proposal%2F1",
      "POST /api/characters/proposals",
      "PUT /api/characters/proposals/proposal%2F1",
      "POST /api/characters/proposals/proposal%2F1/validate",
      "POST /api/characters/proposals/proposal%2F1/update-canon",
      "POST /api/characters/proposals/proposal%2F1/reject",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
