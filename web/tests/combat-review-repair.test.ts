import assert from "node:assert/strict";
import test from "node:test";
import {ApiClientError, apiClient, isCombatAuthoringReviewRepairPreview} from "../lib/api/client";
import type {CombatAuthoringReviewRepairPreview} from "../lib/api/combat-designer-types";
import {reviewRepairDisabledReason} from "../features/combat-designer/AuthoringReviewRepair";

const preview: CombatAuthoringReviewRepairPreview = {
  schema_version: "combat-authoring-review-repair/1.0",
  repair_id: "review", draft_id: "draft", expected_revision: 7,
  status: "READY", max_steps: 8, steps: [],
  remaining_issues: [{field_path: "skills.q", rule_code: "TYPED_MECHANIC_CONTRACT_INVALID", message: "动作需要修复"}],
  runtime_gaps: [{field_path: "skills.support", rule_code: "ACTION_RUNTIME_EVENT_GAP", message: "Runtime 尚未验证"}],
  unchanged: {skills: 5, values: 10, constellations: 6},
  can_apply: false, stop_reason: null,
};

test("review repair is disabled while editing, working, or when only Runtime gaps remain", () => {
  const ready = {busy: false, loading: false, dirty: false, providerReady: true, issueCount: 1, finalized: false};
  assert.equal(reviewRepairDisabledReason(ready), null);
  assert.match(reviewRepairDisabledReason({...ready, dirty: true}) ?? "", /未保存/);
  assert.match(reviewRepairDisabledReason({...ready, issueCount: 0}) ?? "", /没有待修复/);
  assert.match(reviewRepairDisabledReason({...ready, busy: true}) ?? "", /正在处理/);
  assert.match(reviewRepairDisabledReason({...ready, providerReady: false}) ?? "", /模型尚未就绪/);
});

test("review repair API uses explicit consent, ordered steps and revision-bound apply", async () => {
  const previousFetch = globalThis.fetch;
  const requests: Array<{path: string; body: unknown}> = [];
  const staged = {...preview, status: "STOPPED" as const, can_apply: true, steps: [{
    kind: "mechanics", status: "SUCCEEDED", summary: "修复动作", changes: ["ALL_AVAILABLE → FIXED"],
  }], stop_reason: "仍缺少数值"};
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    requests.push({path, body: init?.body ? JSON.parse(String(init.body)) : null});
    if (path.endsWith("/apply")) {
      return new Response(JSON.stringify({error: {code: "STALE", message: "修订已变化", stage: "authoring_review", retryable: false, details: {}, audit: null}}), {status: 409});
    }
    const result = path.endsWith("/step") ? staged : path.endsWith("/discard") ? {...staged, status: "DISCARDED"} : preview;
    return new Response(JSON.stringify(result), {status: 200});
  };
  try {
    assert.deepEqual(await apiClient.getCombatAuthoringReviewRepair("run"), preview);
    const started = await apiClient.startCombatAuthoringReviewRepair("run", 7);
    assert.deepEqual(requests[1].body, {expected_revision: 7, authorized_provider_call: true});
    const stopped = await apiClient.stepCombatAuthoringReviewRepair("run", started);
    assert.deepEqual(requests[2].body, {expected_revision: 7, expected_step: 0});
    assert.equal(stopped.status, "STOPPED");
    assert.deepEqual(stopped.runtime_gaps, preview.runtime_gaps);
    await assert.rejects(apiClient.applyCombatAuthoringReviewRepair("run", stopped), ApiClientError);
    assert.deepEqual(requests[3].body, {expected_revision: 7, confirm_apply: true});
    await apiClient.discardCombatAuthoringReviewRepair("run", stopped.repair_id);
    assert.equal(requests.length, 5);
    assert.equal(requests[4].path, "/api/combat-designer/ai/generation-runs/run/authoring-draft/review-repair/review/discard");
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test("the review preview contract rejects missing Runtime gaps and invalid changes", () => {
  assert.ok(isCombatAuthoringReviewRepairPreview(preview));
  const scope = {field_path: "skills.e", rule_code: "TYPED_MECHANIC_SOURCE_MISSING"};
  assert.ok(isCombatAuthoringReviewRepairPreview({...preview, issue_scope: scope}));
  assert.ok(!isCombatAuthoringReviewRepairPreview({...preview, issue_scope: {field_path: "skills.e"}}));
  assert.ok(!isCombatAuthoringReviewRepairPreview({...preview, runtime_gaps: null}));
  assert.ok(!isCombatAuthoringReviewRepairPreview({...preview, status: "UNKNOWN"}));
  const failedStep = {kind: "mechanics", status: "FAILED", summary: "x", changes: [],
    source_errors: [{source_id: "skills.q", field_errors: [{field_path: "actions.0", message: "缺少字段"}]}]};
  assert.ok(isCombatAuthoringReviewRepairPreview({...preview, steps: [failedStep]}));
  assert.ok(!isCombatAuthoringReviewRepairPreview({...preview, steps: [{...failedStep, source_errors: [null]}]}));
  assert.ok(!isCombatAuthoringReviewRepairPreview({...preview, steps: [{kind: "numbers", status: "FAILED", summary: "x", changes: [1]}]}));
});
