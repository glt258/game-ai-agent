import assert from "node:assert/strict";
import test from "node:test";

import {
  stageIdForInvocation,
  stageLabelForInvocation,
  summarizeCharacterV2StageInvocations,
} from "../features/character-studio/invocation-stage-routes";
import {
  resolveDirectionSwitchTarget,
  upsertDirectionSnapshot,
  type ConceptDirectionSnapshot,
} from "../features/character-studio/concept-direction-state";
import type {
  CharacterGenerationProposalResponse,
  ConceptCandidate,
  ModelInvocation,
} from "../lib/api/types";

function invocation(
  purpose: string,
  provider = "deepseek",
  model = "deepseek-v4-pro",
  response_contract: string | null = null,
): ModelInvocation {
  return {
    provider,
    model,
    turn_number: 1,
    outcome: "success",
    latency_ms: 1,
    retry_count: 0,
    finish_reason: "stop",
    tool_call_count: 0,
    usage: null,
    purpose,
    response_contract,
    provider_status_code: 200,
    provider_retryable: false,
    provider_request_id: null,
    attempts: [],
    upstream_status: 200,
    upstream_error_type: null,
    upstream_error_code: null,
    upstream_error_param: null,
  };
}

test("unified Character V2 invocation audit exposes provider/model for all four stages", () => {
  const invocations = [
    invocation("character_concept_search_v2"),
    invocation("character_concept_selection_v2"),
    invocation("character_planner_v1"),
    invocation("generation"),
  ];
  const summaries = summarizeCharacterV2StageInvocations(invocations);

  assert.deepEqual(
    summaries.map((item) => [item.stage, item.called, item.routeLabels]),
    [
      ["concept_search", true, ["deepseek / deepseek-v4-pro"]],
      ["concept_selector", true, ["deepseek / deepseek-v4-pro"]],
      ["planner", true, ["deepseek / deepseek-v4-pro"]],
      ["generator", true, ["deepseek / deepseek-v4-pro"]],
    ],
  );
  assert.equal(stageIdForInvocation(invocations[0]), "concept_search");
  assert.equal(stageLabelForInvocation(invocations[3]), "Generator（正文生成）");
});

test("uncalled cached-direction stages stay visible and route mismatch is locatable", () => {
  const invocations = [
    invocation("character_planner_v1", "opencode_go", "deepseek-v4.1-flash"),
    invocation("generation", "deepseek", "deepseek-v4-pro"),
  ];
  const summaries = summarizeCharacterV2StageInvocations(invocations);

  assert.equal(summaries[0].called, false);
  assert.equal(summaries[1].called, false);
  assert.deepEqual(summaries[2].routeLabels, ["opencode_go / deepseek-v4.1-flash"]);
  assert.deepEqual(summaries[3].routeLabels, ["deepseek / deepseek-v4-pro"]);
});

test("switching to a cached direction resolves the memory snapshot without generation", () => {
  const candidate = (id: string): ConceptCandidate => ({
    concept_id: id,
    one_line_identity: id,
    dramatic_axis: "a",
    character_contradiction: "b",
    player_hook: "c",
    relationship_axis: "d",
    gameplay_fantasy: "e",
    visual_anchor: "f",
    differentiation_basis: ["g"],
    major_risk: "h",
    status: "PROPOSED",
    source: "PLANNER_PROPOSAL",
  });
  const generation = {
    concept_batch_id: "batch_cached",
    request: {brief: "统一模型切换"},
    concept_candidates: [candidate("concept_001"), candidate("concept_002"), candidate("concept_003")],
    proposal: {background: "缓存内容"},
  } as unknown as CharacterGenerationProposalResponse;
  const snapshot = {
    generation,
    proposal: {background: "缓存内容"},
    record: null,
    validation: null,
  } as unknown as ConceptDirectionSnapshot;
  const cache = upsertDirectionSnapshot({}, "concept_002", snapshot);

  const target = resolveDirectionSwitchTarget(cache, generation, undefined, "concept_002");

  assert.equal(target.kind, "memory");
  if (target.kind === "memory") {
    assert.equal(target.snapshot.generation, generation);
    assert.equal("request" in target.snapshot, false);
  }
  assert.equal(
    resolveDirectionSwitchTarget(cache, generation, undefined, "concept_missing").kind,
    "generate",
  );
});
