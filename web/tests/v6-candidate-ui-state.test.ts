import assert from "node:assert/strict";
import test from "node:test";
import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";
import {summarizeV6CandidateAcceptance} from "../features/combat-designer/v6-candidate-ui-state";

function runWith(patch: Record<string, unknown> = {}): CombatSkillKitGenerationRunV2 {
  return {
    run_id: "run-1",
    status: "SUCCEEDED",
    audits: [],
    ...patch,
  } as unknown as CombatSkillKitGenerationRunV2;
}

test("no successful audit means no saved candidate scope", () => {
  assert.equal(summarizeV6CandidateAcceptance(null).status, "NONE");
  assert.equal(summarizeV6CandidateAcceptance(runWith()).status, "NONE");
  assert.equal(summarizeV6CandidateAcceptance(runWith({
    audits: [{stage: "v6_candidate_acceptance", outcome: "FAILED"}],
  })).status, "NONE");
});

test("full acceptance is read-only and preserves its Draft revision", () => {
  const result = summarizeV6CandidateAcceptance(runWith({
    audits: [{
      stage: "v6_candidate_acceptance",
      outcome: "SUCCEEDED",
      draft_id: "draft-1",
      to_revision: 4,
      selection: {mode: "FULL"},
    }],
  }));
  assert.equal(result.status, "FULL");
  assert.equal(result.targetDraftId, "draft-1");
  assert.equal(result.targetDraftRevision, 4);
});

test("partial selections accumulate across skills, numbers and constellations", () => {
  const candidate = runWith({
    core_proposal: {summary: "概念"},
    skill_proposal: {skills: {e: {}, q: {}}, typed_states: [{state_id: "state-1"}]},
    integrated_numeric_design: {
      initial: {proposal: {values: [{target_id: "e-hit"}], constellations: [{id: "C1"}]}},
    },
  });
  const partial = summarizeV6CandidateAcceptance({
    ...candidate,
    audits: [{
      stage: "v6_candidate_acceptance",
      outcome: "SUCCEEDED",
      draft_id: "draft-1",
      to_revision: 2,
      selection: {mode: "PARTIAL", skill_slots: ["e"]},
    }],
  });
  assert.equal(partial.status, "PARTIAL");
  assert.deepEqual(partial.skillSlots, ["e"]);

  const complete = summarizeV6CandidateAcceptance({
    ...candidate,
    audits: [{
      stage: "v6_candidate_acceptance",
      outcome: "SUCCEEDED",
      draft_id: "draft-1",
      to_revision: 2,
      selection: {
        mode: "PARTIAL",
        skill_slots: ["e", "q"],
        constellation_ids: ["C1"],
        numeric_target_ids: ["e-hit"],
        include_core_concept: true,
        include_states: true,
      },
    }],
  });
  assert.equal(complete.status, "FULL");
  assert.deepEqual(complete.skillSlots, ["e", "q"]);
  assert.deepEqual(complete.constellationIds, ["C1"]);
  assert.deepEqual(complete.numericTargetIds, ["e-hit"]);
});

test("successful legacy audit without scope remains unknown and cannot reopen", () => {
  assert.equal(summarizeV6CandidateAcceptance(runWith({
    audits: [{stage: "v6_candidate_acceptance", outcome: "SUCCEEDED"}],
  })).status, "UNKNOWN");
});
