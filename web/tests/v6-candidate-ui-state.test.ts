import assert from "node:assert/strict";
import test from "node:test";
import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";
import {deriveV6CandidateUiState, designFirstRunCanBeViewedForCharacter, selectV6ReviewRun, summarizeV6CandidateAcceptance, v6ReviewRunMatchesScope} from "../features/combat-designer/v6-candidate-ui-state";

const emptyRun = (patch: Record<string, unknown> = {}) => ({
  run_id: "run-1",
  character_id: "character-1",
  status: "SUCCEEDED",
  audits: [],
  ...patch,
}) as unknown as CombatSkillKitGenerationRunV2;

const state = (patch: Partial<Parameters<typeof deriveV6CandidateUiState>[0]> = {}) => deriveV6CandidateUiState({
  currentRun: null,
  persistedStatus: null,
  persistedRunId: null,
  lookupStatus: "loaded",
  loading: false,
  stale: false,
  reviewing: false,
  ...patch,
});

const scopedV6Run = (runId: string, patch: Record<string, unknown> = {}) => emptyRun({
  run_id: runId,
  generation_contract: "combat_designer_v6_unified",
  input_authoring_draft: {draft_id: "draft-1", revision: 1},
  ...patch,
});

test("shows loading and selection states until the exact candidate scope is available", () => {
  assert.equal(state({lookupStatus: "loading"}), "LOADING");
  assert.equal(state({lookupStatus: "idle", loading: true}), "LOADING");
  assert.equal(state({lookupStatus: "needs_draft"}), "NEEDS_DRAFT");
  assert.equal(state({lookupStatus: "failed"}), "READ_FAILED");
  assert.equal(state(), "NONE");
});

test("a persisted pending Run takes priority over an unrelated terminal in-memory Run", () => {
  assert.equal(state({
    currentRun: emptyRun({run_id: "new-failed-run", status: "FAILED"}),
    persistedStatus: "PENDING",
    persistedRunId: "older-pending-run",
  }), "PENDING");
});

test("distinguishes reviewing, applied, rejected, stale and failed candidate states", () => {
  assert.equal(state({currentRun: emptyRun(), reviewing: true}), "REVIEWING");
  assert.equal(state({currentRun: emptyRun({audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED", selection: {mode: "FULL"}}]})}), "APPLIED");
  assert.equal(state({currentRun: emptyRun({audits: [{stage: "v6_candidate_review", outcome: "REJECTED"}]})}), "REJECTED");
  assert.equal(state({currentRun: emptyRun(), persistedStatus: "REJECTED"}), "REJECTED");
  assert.equal(state({currentRun: emptyRun(), persistedStatus: "FAILED"}), "FAILED");
  assert.equal(state({persistedStatus: "STALE"}), "STALE");
  assert.equal(state({currentRun: emptyRun(), stale: true}), "STALE");
  assert.equal(state({persistedStatus: "FAILED"}), "FAILED");
  assert.equal(state({persistedStatus: "INTERRUPTED_UNKNOWN"}), "FAILED");
  assert.equal(state({currentRun: emptyRun({status: "CANCELLED"})}), "FAILED");
});

test("does not reopen an accepted or rejected Run as pending", () => {
  assert.equal(state({
    currentRun: emptyRun({audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED", selection: {mode: "FULL"}}]}),
    persistedStatus: "PENDING",
    persistedRunId: "run-1",
  }), "APPLIED");
  assert.equal(state({
    currentRun: emptyRun({audits: [{stage: "v6_candidate_review", outcome: "REJECTED"}]}),
    persistedStatus: "PENDING",
    persistedRunId: "run-1",
  }), "REJECTED");
});

test("keeps a legacy acceptance audit with no selection scope read-only and explicitly unresolved", () => {
  assert.equal(state({currentRun: emptyRun({audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED"}]})}), "ACCEPTANCE_SCOPE_UNKNOWN");
});

test("derives partial acceptance from the successful audit selection without marking the whole Run applied", () => {
  const run = emptyRun({
    skill_proposal: {skills: {support: {description: "仅接受 Support"}, e: {description: "未接受 E"}}},
    integrated_numeric_design: {initial: {proposal: {values: [{target_id: "support-hit"}], constellations: [{id: "C1"}]}}},
    core_proposal: {summary: "核心玩法"},
    audits: [{
      stage: "v6_candidate_acceptance",
      outcome: "SUCCEEDED",
      draft_id: "draft-1",
      to_revision: 2,
      selection: {
        mode: "PARTIAL",
        skill_slots: ["support"],
        constellation_ids: [],
        numeric_target_ids: [],
        include_core_concept: false,
        include_states: false,
      },
    }],
  });
  const coverage = summarizeV6CandidateAcceptance(run);
  assert.equal(coverage.status, "PARTIAL");
  assert.deepEqual(coverage.skillSlots, ["support"]);
  assert.equal(coverage.targetDraftId, "draft-1");
  assert.equal(coverage.targetDraftRevision, 2);
  assert.equal(state({currentRun: run, persistedStatus: "ACCEPTED", persistedRunId: "run-1"}), "PARTIALLY_APPLIED");
});

test("a scoped repair finishes when the authorized skills and offered editable numbers are accepted", () => {
  // The run keeps an entire kit for compilation. The bridge cannot accept
  // its core, constellations, preserved numbers or the neighbouring skill.
  const bridge = {
    source_draft_id: "draft-1", source_revision: 1, numeric_target_status: "READY",
    allowed_skill_slots: ["e"], allowed_numeric_target_ids: ["e-hit", "unoffered"],
    preserved_numeric_target_ids: ["e-cost"],
  };
  const skillAudit = {
    stage: "v6_candidate_acceptance", outcome: "SUCCEEDED", draft_id: "draft-1", to_revision: 2,
    selection: {mode: "PARTIAL", skill_slots: ["e"], numeric_target_ids: []},
  };
  const numberAudit = {
    ...skillAudit, to_revision: 3, selection: {mode: "PARTIAL", skill_slots: [], numeric_target_ids: ["e-hit"]},
  };
  const candidate = {
    authoring_bridge: bridge, core_proposal: {summary: "核心玩法"},
    skill_proposal: {skills: {e: {}, support: {}}, states: [{state_id: "existing"}]},
    integrated_numeric_design: {initial: {proposal: {
      values: [{authoring_id: "e-hit"}, {target_id: "e-cost"}, {target_id: "support-hit"}],
      constellations: [{id: "C1"}],
    }}},
  };
  const incomplete = scopedV6Run("bridge", {...candidate, audits: [skillAudit]});
  assert.equal(state({currentRun: incomplete}), "PARTIALLY_APPLIED");
  const complete = scopedV6Run("bridge", {...candidate, audits: [skillAudit, numberAudit]});
  const coverage = summarizeV6CandidateAcceptance(complete);
  assert.equal(coverage.status, "FULL");
  assert.deepEqual(coverage.skillSlots, ["e"]);
  assert.deepEqual(coverage.numericTargetIds, ["e-hit"]);
  assert.equal(coverage.targetDraftRevision, 3);
  assert.equal(state({currentRun: complete, persistedStatus: "ACCEPTED"}), "APPLIED");

  const missingSkill = scopedV6Run("bridge", {
    ...candidate, authoring_bridge: {...bridge, allowed_skill_slots: ["e", "support"]},
    audits: [skillAudit, numberAudit],
  });
  assert.equal(state({currentRun: missingSkill}), "PARTIALLY_APPLIED");
});

test("an unverified bridge target catalog cannot be treated as complete", () => {
  const run = scopedV6Run("bridge", {
    authoring_bridge: {allowed_skill_slots: ["e"], allowed_numeric_target_ids: [], numeric_target_status: "INVALID_CANDIDATE"},
    skill_proposal: {skills: {e: {}}},
    audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED", draft_id: "draft-1", to_revision: 2,
      selection: {mode: "PARTIAL", skill_slots: ["e"]}}],
  });
  assert.equal(state({currentRun: run}), "ACCEPTANCE_SCOPE_UNKNOWN");
});

test("a newer Run cannot inherit an older Run's applied recovery state", () => {
  assert.equal(state({
    currentRun: emptyRun({run_id: "new-run"}),
    persistedStatus: "ACCEPTED",
    persistedRunId: "old-applied-run",
  }), "PENDING");
});

test("default recovery selects the scoped persisted partial Run over an older session Run", () => {
  const oldFullRun = scopedV6Run("old-full", {
    audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED", draft_id: "draft-1", to_revision: 1,
      selection: {mode: "FULL"}}],
  });
  const currentPartialRun = scopedV6Run("new-partial", {
    candidate_recovery: {status: "ACCEPTED", draft_id: "draft-1", draft_revision: 2, stale_reasons: [], history_count: 2},
    audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED", draft_id: "draft-1", to_revision: 2,
      selection: {mode: "PARTIAL", skill_slots: ["support"]}}],
  });

  assert.equal(selectV6ReviewRun({
    persistedRun: currentPartialRun,
    sessionRun: oldFullRun,
    characterId: "character-1",
    draftId: "draft-1",
    requestedRunId: null,
  })?.run_id, "new-partial");
  assert.equal(summarizeV6CandidateAcceptance(currentPartialRun).status, "PARTIAL");
  assert.deepEqual(summarizeV6CandidateAcceptance(currentPartialRun).skillSlots, ["support"]);
});

test("an explicit historical Run selection stays on that Run even when discovery finds a newer Run", () => {
  const oldRun = scopedV6Run("old-full");
  const discoveredRun = scopedV6Run("new-partial");

  assert.equal(selectV6ReviewRun({
    persistedRun: discoveredRun,
    sessionRun: oldRun,
    characterId: "character-1",
    draftId: "draft-1",
    requestedRunId: "old-full",
  })?.run_id, "old-full");
});

test("Run recovery refuses a different role, Draft, or generation contract", () => {
  const wrongRole = scopedV6Run("wrong-role", {character_id: "other-character"});
  const wrongDraft = scopedV6Run("wrong-draft", {
    input_authoring_draft: {draft_id: "draft-2", revision: 1},
  });
  const legacyRun = scopedV6Run("legacy", {generation_contract: null});

  for (const run of [wrongRole, wrongDraft, legacyRun]) {
    assert.equal(selectV6ReviewRun({
      persistedRun: null,
      sessionRun: run,
      characterId: "character-1",
      draftId: "draft-1",
      requestedRunId: null,
    }), null);
  }
});

test("restores Design-first Runs only for their exact role, draft, and character source", () => {
  const designRun = emptyRun({
    run_id: "design-run",
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    source_fingerprint: "fingerprint-a",
    input_authoring_draft: {draft_id: "draft-1", revision: 4},
    skill_proposal: {format: "text/markdown", design_status: "PENDING_REVIEW", body: "# 方案"},
  });

  assert.equal(v6ReviewRunMatchesScope(designRun, "character-1", "draft-1", "fingerprint-a"), true);
  assert.equal(v6ReviewRunMatchesScope(designRun, "other-character", "draft-1", "fingerprint-a"), false);
  assert.equal(v6ReviewRunMatchesScope(designRun, "character-1", "draft-2", "fingerprint-a"), false);
  assert.equal(v6ReviewRunMatchesScope(designRun, "character-1", "draft-1", "fingerprint-b"), false);
  assert.equal(v6ReviewRunMatchesScope(designRun, "character-1", null, "fingerprint-a"), false);

  assert.equal(selectV6ReviewRun({
    persistedRun: designRun,
    sessionRun: null,
    characterId: "character-1",
    draftId: "draft-1",
    sourceFingerprint: "fingerprint-a",
    requestedRunId: "design-run",
  })?.run_id, "design-run");
});

test("restores an unbound Design-first Run and a saved-as-new destination without attaching other drafts", () => {
  const unbound = emptyRun({
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    source_fingerprint: "fingerprint-a",
    input_authoring_draft: null,
    skill_proposal: {format: "text/markdown", design_status: "PENDING_REVIEW", body: "# 新方案"},
  });
  assert.equal(v6ReviewRunMatchesScope(unbound, "character-1", null, "fingerprint-a"), true);
  assert.equal(v6ReviewRunMatchesScope(unbound, "character-1", "draft-1", "fingerprint-a"), false);

  const savedAsNew = emptyRun({
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    source_fingerprint: "fingerprint-a",
    input_authoring_draft: null,
    skill_proposal: {format: "text/markdown", design_status: "CONFIRMED", reviewed_markdown: "# 已保存"},
    audits: [{stage: "design_first_review", outcome: "CONFIRMED", draft_id: "draft-2", saved_as_new: true}],
  });
  assert.equal(v6ReviewRunMatchesScope(savedAsNew, "character-1", "draft-2", "fingerprint-a"), true);
  assert.equal(v6ReviewRunMatchesScope(savedAsNew, "character-1", "draft-3", "fingerprint-a"), false);
  assert.equal(deriveV6CandidateUiState({
    currentRun: savedAsNew,
    persistedStatus: null,
    persistedRunId: null,
    lookupStatus: "loaded",
    loading: false,
    stale: false,
    reviewing: false,
  }), "APPLIED");

  const rejected = {...unbound, skill_proposal: {format: "text/markdown", design_status: "REJECTED", body: "# 已拒绝"}} as unknown as CombatSkillKitGenerationRunV2;
  assert.equal(deriveV6CandidateUiState({
    currentRun: rejected,
    persistedStatus: null,
    persistedRunId: null,
    lookupStatus: "loaded",
    loading: false,
    stale: false,
    reviewing: false,
  }), "REJECTED");
});

test("historical Design-first prose is viewable for its role when its source Draft or fingerprint is stale", () => {
  const savedRun = emptyRun({
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    source_fingerprint: "old-role-fingerprint",
    input_authoring_draft: {draft_id: "deleted-draft", revision: 3},
    skill_proposal: {format: "text/markdown", design_status: "CONFIRMED", body: "# 历史策划"},
  });

  assert.equal(designFirstRunCanBeViewedForCharacter(savedRun, "character-1"), true);
  assert.equal(designFirstRunCanBeViewedForCharacter(savedRun, "other-character"), false);
  // Read access remains broader than the write-scope helper; no candidate/apply path is relaxed.
  assert.equal(v6ReviewRunMatchesScope(savedRun, "character-1", "current-draft", "new-role-fingerprint"), false);
});
