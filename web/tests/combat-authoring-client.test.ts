import assert from "node:assert/strict";
import {test} from "node:test";

import {apiClient} from "../lib/api/client";
import type {CombatAuthoringDraftRecord, CombatAuthoringDraftValue} from "../lib/api/types";

test("Authoring Draft save sends the expected revision and returns the shared record contract", async () => {
  const draft: CombatAuthoringDraftValue = {
    schema_version: "combat_authoring_draft_v1",
    run_id: "redesign-test",
    source_artifact_id: null,
    character_name: "合成角色",
    combat_identity: {},
    core_concept: null,
    skills: {},
    mechanism_notes: [],
    states: [],
    mechanism_gap: false,
    r_status: "UNKNOWN",
    numeric: null,
    stage_c_proposal: null,
    standard_growth_curve: null,
    skill_growth_curves: {},
  };
  const savedRecord: CombatAuthoringDraftRecord = {
    draft_id: "draft-test",
    character_id: "char-synthetic",
    source_fingerprint: "synthetic-source-v1",
    revision: 4,
    updated_at: "2026-12-05T00:00:00Z",
    run_id: draft.run_id,
    draft_status: "PARTIAL_DRAFT",
    product_status: "NEEDS_AI_COMPLETION",
    mechanism_status: "NOT_STARTED",
    missing_slots: [],
    draft,
    validation: {contract: "combat_authoring_draft_v1", status: "INCOMPLETE", revision: 4, issues: []},
  };
  const originalFetch = globalThis.fetch;
  let capturedUrl = "";
  let capturedMethod: string | undefined;
  let capturedBody = "";
  globalThis.fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedMethod = init?.method;
    capturedBody = String(init?.body ?? "");
    return new Response(JSON.stringify(savedRecord), {
      status: 200,
      headers: {"Content-Type": "application/json"},
    });
  };

  try {
    const result = await apiClient.updateCombatAuthoringDraftById("draft-test", 3, draft);
    assert.match(capturedUrl, /\/combat-designer\/authoring-drafts\/draft-test$/);
    assert.equal(capturedMethod, "PUT");
    assert.deepEqual(JSON.parse(capturedBody), {expected_revision: 3, draft});
    assert.equal(result.draft_id, savedRecord.draft_id);
    assert.equal(result.revision, savedRecord.revision);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
