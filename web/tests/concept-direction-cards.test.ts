import assert from "node:assert/strict";
import test from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";

import {
  CharacterGenerationActivity,
  ConceptDirectionCards,
  isCharacterGenerationProposalResponse,
  requestWithSelectedConcept,
} from "../features/character-studio/components/CharacterDraftProposalWorkspace";
import type {ConceptCandidate} from "../lib/api/types";

function candidate(id: string, identity: string, status: ConceptCandidate["status"]): ConceptCandidate {
  return {
    concept_id: id,
    one_line_identity: identity,
    dramatic_axis: "在限时行动中作出取舍。",
    character_contradiction: "行动果断，却不愿把决定交给别人。",
    player_hook: `围绕${identity}建立协作。`,
    relationship_axis: "与搭档练习及时交接。",
    gameplay_fantasy: "以清晰动作创造队伍窗口。",
    visual_anchor: "有辨识度的都市剪影。",
    differentiation_basis: ["动作节奏具有独立方向。"],
    major_risk: "可能弱化角色的日常生活。",
    status,
    source: "PLANNER_PROPOSAL",
  };
}

test("direction cards show the selected branch, rationale and alternatives", () => {
  const options = [
    candidate("rapid", "高速突进型", "PROPOSED"),
    candidate("control", "远距控场型", "SELECTED"),
    candidate("guard", "近身协同型", "PROPOSED"),
  ];
  const html = renderToStaticMarkup(createElement(ConceptDirectionCards, {
    candidates: options,
    selection: {
      selected_concept_id: "control",
      selection_reasons: ["动作机制清楚，能形成队伍协作。"],
      tradeoffs: [],
      preserve_elements: [],
      rejected_reasons: [],
    },
    onSelect: () => undefined,
  }));

  assert.match(html, /高速突进型/);
  assert.match(html, /远距控场型/);
  assert.match(html, /近身协同型/);
  assert.match(html, /当前展开方向：control/);
  assert.match(html, /动作机制清楚，能形成队伍协作。/);
  assert.equal((html.match(/改用此方向展开/g) ?? []).length, 2);
});

test("wide cards render complete character, combat and story fields, including legacy seeds", () => {
  const seed = candidate("current", "角色身份".repeat(80) + "身份结尾", "SELECTED");
  seed.bias_rule = "触发条件".repeat(100) + "偏置结尾";
  const html = renderToStaticMarkup(createElement(ConceptDirectionCards, {
    candidates: [seed, candidate("legacy", "旧方向", "PROPOSED")],
  }));
  for (const value of [seed.one_line_identity, seed.player_hook, seed.character_contradiction,
    seed.dramatic_axis, seed.relationship_axis, seed.bias_rule, seed.visual_anchor, seed.gameplay_fantasy,
    seed.differentiation_basis[0], seed.major_risk]) {
    assert.ok(html.includes(value));
  }
  assert.equal((html.match(/个人偏置/g) ?? []).length, 1);
  assert.match(html, /<details class="concept-comparison" open/);
});

test("waiting animation announces the reported phase without guessing a percentage", () => {
  const html = renderToStaticMarkup(createElement(CharacterGenerationActivity, {
    status: "RUNNING", phase: "concept_search",
  }));
  assert.match(html, /role="status"/);
  assert.match(html, /候选方向 · 已用/);
  assert.match(html, /aria-valuetext="第 1 步，共 5 步：候选方向"/);
  assert.match(html, /class="concept-previews" aria-hidden="true"/);
  // The visual fill uses a width style; the readable copy must not print a
  // percentage or an estimated remaining time.
  const text = html.replace(/<[^>]*>/g, " ");
  assert.doesNotMatch(text, /\d+%/);
  assert.doesNotMatch(text, /剩余|预计/);
});

test("direction re-expansion sends the selected seed and original candidate context", () => {
  const options = [
    candidate("rapid", "高速突进型", "PROPOSED"),
    candidate("control", "远距控场型", "SELECTED"),
    candidate("guard", "近身协同型", "PROPOSED"),
  ];
  const request = requestWithSelectedConcept(
    {brief: "设计一个角色", hard_constraints: [], soft_preferences: [], forbidden_elements: [], desired_connections: []},
    options[0],
    options,
    {requested_affiliation_id: "faction_demo_001", playable: true, rarity: "A", legal_age_status: "adult"},
  );

  assert.equal(request.selected_concept_seed?.concept_id, "rapid");
  assert.deepEqual(request.concept_candidates?.map((item) => item.concept_id), ["rapid", "control", "guard"]);
  assert.equal(request.resolved_intent?.requested_affiliation_id, "faction_demo_001");
  assert.equal(request.resolved_intent?.rarity, "A");
});

test("Studio recognizes a Live review proposal response and rejects stored proposal records", () => {
  const response = {
    schema_version: "web-character-generation-proposal/0.1",
    status: "review_required",
    request: {},
    proposal: {},
    plan: null,
    validators: [],
    model_invocations: [],
    usage_summary: {},
    pipeline: [],
    audit: {},
  };

  assert.equal(isCharacterGenerationProposalResponse(response), true);
  assert.equal(isCharacterGenerationProposalResponse({
    ...response,
    schema_version: "web-character-draft-proposal-record/0.1",
  }), false);
});
