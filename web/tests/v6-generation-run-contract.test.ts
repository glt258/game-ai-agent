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
