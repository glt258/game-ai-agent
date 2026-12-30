import assert from "node:assert/strict";
import test from "node:test";
import {draftFillBlocker} from "../features/combat-designer/DraftAiFill";
import {ApiClientError, apiClient} from "../lib/api/client";

const source = {draft_id: "draft/id", character_id: "fixture", revision: 7};
const issue = {field_path: "skills.q", rule_code: "FIELD_REQUIRED", message: "此说明不能随写入请求发送"};
function draftAt(revision: number) {
  return {
    ...source, revision, source_fingerprint: "fixture", updated_at: "2026-10-27T00:00:00Z", run_id: null,
    draft_status: "PARTIAL_DRAFT", product_status: "NEEDS_AI_COMPLETION", mechanism_status: "INCOMPLETE", missing_slots: [],
    validation: {contract: "combat_authoring_draft_v1", status: "INCOMPLETE", revision, issues: [issue]},
    draft: {
      schema_version: "combat_authoring_draft_v1", run_id: "fixture", source_artifact_id: null,
      character_name: "测试角色", combat_identity: {}, core_concept: null, skills: {}, states: [],
      mechanism_notes: [], mechanism_gap: false, r_status: "UNDECIDED", numeric: null,
      stage_c_proposal: null, standard_growth_curve: null, skill_growth_curves: {},
    },
  };
}

test("the local fill only sends an explicit scope and the selected draft revision", async t => {
  const unchanged = {draft: draftAt(7), filled: [], skipped: ["未找到可用结果"], status: "UNCHANGED"};
  const filled = {draft: draftAt(8), filled: ["补齐 Q"], skipped: [], status: "FILLED"};
  const calls: unknown[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    assert.equal(url, "/api/combat-designer/authoring-drafts/draft%2Fid/fill-from-ai");
    assert.equal(init.method, "POST");
    calls.push(JSON.parse(String(init.body)));
    return Response.json(calls.length === 1 ? unchanged : filled);
  });
  assert.deepEqual(await apiClient.fillCombatAuthoringDraftFromAi(source, issue), unchanged);
  assert.deepEqual(await apiClient.fillCombatAuthoringDraftFromAi(source, "all"), filled);
  assert.deepEqual(calls, [{
    expected_revision: 7, scope: "current", issue_scope: {field_path: "skills.q", rule_code: "FIELD_REQUIRED"}, confirmed_fill: true,
  }, {expected_revision: 7, scope: "all", confirmed_fill: true}]);
});

test("a response cannot claim a successful fill for another draft or stale validation", async t => {
  const draft = draftAt(8);
  const valid = {draft, status: "FILLED", filled: ["补齐 Q"], skipped: []};
  const invalid = [
    {...valid, draft: {...draft, draft_id: "another"}},
    {...valid, draft: {...draft, character_id: "another"}},
    {...valid, draft: {...draft, validation: {...draft.validation, revision: 7}}},
    {...valid, draft: draftAt(7)},
    {...valid, filled: []},
    {...valid, skipped: [1]},
    {...valid, status: "UNCHANGED", filled: []},
    {...valid, status: "UNCHANGED", draft: draftAt(7)},
    {...valid, status: "PENDING"},
  ];
  let index = 0;
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json(invalid[index++]));
  for (const response of invalid) {
    await assert.rejects(apiClient.fillCombatAuthoringDraftFromAi(source, issue),
      (error: unknown) => error instanceof ApiClientError && error.payload.error.code === "COMBAT_AUTHORING_AI_FILL_INVALID",
      JSON.stringify(response));
  }
  assert.equal(fetch.mock.callCount(), invalid.length);
});

test("pending suggestions do not block saved content, but edits, active generation and finalization do", () => {
  const pending = {finalization_blockers: [{
    rule_code: "PROPOSAL_REVIEW_REQUIRED" as const, field_path: "skills.q", message: "待审", step: "skills" as const,
  }]};
  assert.equal(draftFillBlocker(pending, false, false), null);
  assert.match(draftFillBlocker(pending, true, false)!, /未保存/);
  assert.match(draftFillBlocker(pending, false, true)!, /正在处理/);
  assert.match(draftFillBlocker({creative_finalized: true}, false, false)!, /定稿/);
  assert.match(draftFillBlocker({creative_status: "FINALIZED"}, false, false)!, /定稿/);
  assert.match(draftFillBlocker({draft: {finalization: {
    status: "FINALIZED", finalized_at: null, finalized_revision: 7,
  }}}, false, false)!, /定稿/);
  assert.match(draftFillBlocker({finalization_blockers: [{
    ...pending.finalization_blockers[0], rule_code: "GENERATION_STILL_ACTIVE",
  }]}, false, false)!, /正在处理/);
});
