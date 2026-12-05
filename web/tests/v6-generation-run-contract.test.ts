import assert from "node:assert/strict";
import test from "node:test";

import {ApiClientError, apiClient} from "../lib/api/client";

function v6Run(maxProviderCalls: number, proposal?: unknown) {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 6,
    workflow_mode: "product_workbench_vnext",
    generation_contract: "combat_designer_v6_unified",
    run_id: "run-v6-contract",
    character_id: "character-1",
    brief: "offline contract test",
    source_fingerprint: "source-fingerprint",
    provider: "fake",
    model: "offline",
    status: "SUCCEEDED",
    current_stage: "human_review",
    stage_status: {},
    core_proposal: {},
    skill_proposal: {},
    numeric_proposal: null,
    authoring_skill_proposals: proposal === undefined ? [] : [proposal],
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: maxProviderCalls,
    manual_resume_call_limit: 1,
    created_at: "2026-12-04T00:00:00+00:00",
    updated_at: "2026-12-04T00:00:00+00:00",
  };
}

async function getLatestRun(responseBody: unknown) {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify(responseBody), {
    status: 200,
    headers: {"content-type": "application/json"},
  });
  try {
    return await apiClient.getLatestCombatSkillKitGenerationRun("character-1", {
      draftId: "draft-1",
      sourceFingerprint: "source-fingerprint",
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("V6 generation contract accepts its six-call provider budget", async () => {
  const run = await getLatestRun(v6Run(6));
  assert.equal(run?.generation_contract, "combat_designer_v6_unified");
  assert.equal(run?.max_provider_calls, 6);
});

test("V6 run contract rejects a product-workbench four-call projection", async () => {
  await assert.rejects(getLatestRun(v6Run(4)), (error: unknown) => {
    assert.ok(error instanceof ApiClientError);
    assert.equal(error.payload.error.code, "COMBAT_SKILLKIT_GENERATION_RUN_INVALID");
    return true;
  });
});

test("V6 run parser validates persisted skill-revision proposals", async () => {
  const proposal = {
    attempt_id: "attempt-1",
    slot: "e",
    expected_revision: 1,
    skill: {name: "", description: "", trigger: "", actions: [] as string[]},
  };
  const run = await getLatestRun(v6Run(6, proposal));
  assert.equal(run?.authoring_skill_proposals?.[0]?.skill.actions.length, 0);

  await assert.rejects(getLatestRun(v6Run(6, {
    ...proposal,
    skill: {...proposal.skill, actions: [{kind: "unexpected-object"}]},
  })), (error: unknown) => error instanceof ApiClientError);
});

test("V6 run parser validates persisted status evidence and failure summaries", async () => {
  const runId = "run-v6-contract";
  const providerUsage = {
    calls: 1,
    transport_attempts: 1,
    transport_retries: 0,
    input_tokens: null,
    output_tokens: null,
    total_tokens: null,
    usage_complete: false,
  };
  const statusEvidence = {
    schema_version: "combat-generation-status-evidence/1",
    run_id: runId,
    source: "DATABASE",
    confidence: "AUTHORITATIVE",
    diagnostic_status: "MISSING",
    persisted_status: "FAILED",
    effective_status: "FAILED",
    persisted_revision: 2,
    database_updated_at: "2026-12-04T00:00:00+00:00",
    database_terminal_state_exists: true,
    terminal_state_persisted: true,
  };
  const failureSummary = {
    schema_version: "combat-generation-failure-summary/1",
    status: "FAILED",
    category: "PROVIDER_TIMEOUT",
    title: "模型请求超时",
    stage: "skill_mechanics",
    stage_label: "技能机制",
    reason: "请求超时",
    progress_text: "生成未完成",
    affected_fields: [],
    repair: {status: "NOT_ATTEMPTED", attempts: null, remaining_issues: [], text: "未尝试修复"},
    impact: {
      candidate_status: "NO_CANDIDATE",
      draft_write_status: "NOT_WRITTEN",
      draft_id: null,
      draft_revision: null,
      canon_write_status: "NOT_PUBLISHED",
      last_successful_stage: null,
      last_successful_stage_label: null,
      not_started_stages: [],
      text: "没有写入草稿",
    },
    next_action: {kind: "CHECK_STATUS", text: "检查任务状态", provider_call_may_occur: false},
    provider_usage: providerUsage,
    diagnostics: {
      run_id: runId,
      provider: "fake",
      model: "offline",
      stage: "skill_mechanics",
      error_code: "TIMEOUT",
      reason_code: "PROVIDER_TIMEOUT",
      response_contract: null,
      provider_http_status: null,
      provider_call_status: "UNKNOWN",
      diagnostic_reference: null,
      field_errors: [],
      repair_field_errors: [],
      status_evidence: {source: "DATABASE"},
      provider_usage: providerUsage,
      artifact_status: null,
    },
    copy_text: "安全的失败摘要",
  };
  const response = {
    ...v6Run(6),
    status: "FAILED",
    persisted_status: "FAILED",
    effective_status: "FAILED",
    status_evidence: statusEvidence,
    failure_summary: failureSummary,
  };

  const run = await getLatestRun(response);
  assert.equal(run?.status_evidence?.confidence, "AUTHORITATIVE");
  assert.equal(run?.failure_summary?.category, "PROVIDER_TIMEOUT");

  await assert.rejects(getLatestRun({
    ...response,
    status_evidence: {...statusEvidence, confidence: "UNRECOGNIZED"},
  }), (error: unknown) => error instanceof ApiClientError);
  await assert.rejects(getLatestRun({
    ...response,
    failure_summary: {...failureSummary, affected_fields: "not-an-array"},
  }), (error: unknown) => error instanceof ApiClientError);
});
