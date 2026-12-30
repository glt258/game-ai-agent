import assert from "node:assert/strict";
import test from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";

import {buildDirectionReexpandRequest, conceptBatchKey, getDirectionSnapshot, resolveDirectionSwitchTarget, upsertDirectionSnapshot, type ConceptDirectionSnapshot} from "../features/character-studio/concept-direction-state";
import {ConceptDirectionCards} from "../features/character-studio/components/CharacterDraftProposalWorkspace";
import type {CharacterGenerationProposalResponse, ConceptCandidate} from "../lib/api/types";

const candidate = (id: string): ConceptCandidate => ({concept_id: id, one_line_identity: id, dramatic_axis: "a", character_contradiction: "b", player_hook: "c", relationship_axis: "d", gameplay_fantasy: "e", visual_anchor: "f", differentiation_basis: ["g"], major_risk: "h", status: "PROPOSED", source: "PLANNER_PROPOSAL"});

test("re-expansion preserves original constraints and clears previous identifiers", () => {
  const request = {brief: "原始需求", hard_constraints: ["限制"], soft_preferences: ["偏好"], forbidden_elements: ["禁用"], desired_connections: ["关联"], combat_role_profile: {primary_role: "support", secondary_roles: []}, request_id: "old", resolved_intent: {rarity: "A"}, selected_concept_seed: candidate("old")};
  const generation = {request, concept_batch_id: "batch_1"} as unknown as CharacterGenerationProposalResponse;
  const result = buildDirectionReexpandRequest(generation, "", candidate("new"), [candidate("new")]);
  assert.equal(result.brief, "原始需求");
  assert.deepEqual(result.hard_constraints, ["限制"]);
  assert.deepEqual(result.soft_preferences, ["偏好"]);
  assert.deepEqual(result.forbidden_elements, ["禁用"]);
  assert.deepEqual(result.desired_connections, ["关联"]);
  assert.equal(result.request_id, undefined);
  assert.equal(result.concept_batch_id, "batch_1");
  assert.equal(Object.hasOwn(request, "concept_batch_id"), false);
  assert.equal(result.resolved_intent?.rarity, "A");
  assert.equal(result.selected_concept_seed?.concept_id, "new");
});

test("cached snapshots clone edits without copying immutable generation payloads", () => {
  const generation = {request: {brief: "原始"}, audit: {large: "immutable"}} as unknown as CharacterGenerationProposalResponse;
  const record = {generation, proposal: {background: "已保存"}} as unknown as ConceptDirectionSnapshot["record"];
  const snapshot = {generation, proposal: {background: "已编辑"}, record, validation: null} as unknown as ConceptDirectionSnapshot;
  const cache = upsertDirectionSnapshot({}, "first", snapshot);
  snapshot.proposal.background = "之后的修改";
  const restored = getDirectionSnapshot(cache, generation, "first");
  assert.equal(restored?.proposal.background, "已编辑");
  assert.equal(restored?.generation, generation);
  assert.equal(restored?.record, record);
  assert.equal(restored?.record?.generation, generation);
  if (restored) restored.proposal.background = "缓存外编辑";
  assert.equal(getDirectionSnapshot(cache, generation, "first")?.proposal.background, "已编辑");
  assert.equal(getDirectionSnapshot(cache, generation, "missing"), null);
});

function batch(id?: string, brief = "同一个需求", ids = ["concept_001", "concept_002", "concept_003"]) {
  return {
    concept_batch_id: id, request: {brief}, concept_candidates: ids.map(candidate),
  } as CharacterGenerationProposalResponse;
}

test("identical briefs and direction IDs never reuse a different batch's snapshot", () => {
  const first = batch("batch_1");
  const second = batch("batch_2");
  const id = "concept_002";
  const snapshot = {generation: first, proposal: {background: "第一批编辑"}, record: null, validation: null} as ConceptDirectionSnapshot;
  const cache = upsertDirectionSnapshot({}, id, snapshot);
  assert.equal(resolveDirectionSwitchTarget(cache, first, undefined, id).kind, "memory");
  assert.equal(resolveDirectionSwitchTarget(cache, second, undefined, id).kind, "generate");
  assert.deepEqual(resolveDirectionSwitchTarget(cache, second, {[id]: "saved_2"}, id), {
    kind: "saved_proposal", proposalId: "saved_2",
  });
  const updated = upsertDirectionSnapshot(cache, "concept_001", {...snapshot, generation: second});
  assert.equal(getDirectionSnapshot(updated, second, id), null);
  assert.deepEqual(Object.keys(updated[conceptBatchKey(second)]), ["concept_001"]);
  assert.equal(getDirectionSnapshot(cache, batch(), id), null);
});

test("legacy directions use only the trimmed brief and sorted candidate IDs", () => {
  const legacy = batch();
  const reordered = batch(undefined, " 同一个需求 ", ["concept_003", "concept_002", "concept_001"]);
  const cache = upsertDirectionSnapshot({}, "concept_002", {
    generation: legacy, proposal: {background: "保留编辑"}, record: null, validation: null,
  } as ConceptDirectionSnapshot);
  assert.equal(getDirectionSnapshot(cache, reordered, "concept_002")?.proposal.background, "保留编辑");
  assert.equal(getDirectionSnapshot(cache, batch(undefined, "不同需求"), "concept_002"), null);
  assert.equal(getDirectionSnapshot(cache, batch(undefined, undefined, ["concept_002"]), "concept_002"), null);
  assert.equal(getDirectionSnapshot(cache, batch("batch_1"), "concept_002"), null);
  assert.equal(buildDirectionReexpandRequest(legacy, "", candidate("concept_002"), []).concept_batch_id, undefined);
});

test("a re-opened batch resolves an uncached expanded direction to its saved proposal", () => {
  const target = resolveDirectionSwitchTarget(
    {},
    batch("batch_reopened"),
    {concept_one: "proposal_one", concept_two: "proposal_two"},
    "concept_two",
  );

  assert.deepEqual(target, {kind: "saved_proposal", proposalId: "proposal_two"});
  assert.notEqual(target.kind, "generate");
  assert.deepEqual(
    resolveDirectionSwitchTarget({}, batch("batch_reopened"), undefined, "unexpanded"),
    {kind: "generate"},
  );
});

test("loading and errors keep all cards visible and disable duplicate switches", () => {
  const cards = [candidate("one"), candidate("two"), candidate("three")];
  const html = renderToStaticMarkup(createElement(ConceptDirectionCards, {candidates: cards, selection: {selected_concept_id: "one", selection_reasons: [], tradeoffs: [], preserve_elements: [], rejected_reasons: []}, reexpandingConceptId: "two", reexpandError: "保存失败", cachedConceptIds: ["three"], onSelect: () => undefined}));
  assert.match(html, /保存失败/);
  assert.match(html, /concept-activity is-switching/);
  assert.match(html, /已用 0:00/);
  assert.match(html, /展开中/);
  assert.match(html, /已展开/);
  assert.equal((html.match(/data-testid="concept-candidate-/g) ?? []).length, 3);
  assert.equal((html.match(/disabled=""/g) ?? []).length, 2);
});

test("direction re-expansion shows queue and the reported live phase", () => {
  const cards = [candidate("one"), candidate("two")];
  const queued = renderToStaticMarkup(createElement(ConceptDirectionCards, {
    candidates: cards,
    reexpandingConceptId: "two",
    reexpandStatus: "PENDING",
  }));
  const planning = renderToStaticMarkup(createElement(ConceptDirectionCards, {
    candidates: cards,
    reexpandingConceptId: "two",
    reexpandStatus: "RUNNING",
    reexpandPhase: "planner",
  }));

  assert.match(queued, /等待生成服务排队/);
  assert.match(planning, /规划设定 · 已用/);
  assert.match(planning, /aria-valuetext="第 1 步，共 2 步：规划设定"/);
});
