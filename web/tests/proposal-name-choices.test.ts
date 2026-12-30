import assert from "node:assert/strict";
import test from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {chooseProposalName, ProposalNameChoices} from "../features/character-studio/components/ProposalNameChoices";
import type {CharacterDraftProposal, ProposalNamingDesign} from "../lib/api/types";

const design: ProposalNamingDesign = {
  owner: "PLANNER", selected_name: "初稿", selected_candidate_id: "0",
  selection_reasons: ["发音明快"], quality_observations: [], hard_validation: "PASS",
  rejected_candidates: [{candidate_id: "1", name: "折羽", reason: "偏书面"}],
  candidates: ["初稿", "折羽", "Sola"].map((name, index) => ({
    name, candidate_id: String(index), identity_kind: "ALIAS", identity_rationale: "旧友的称呼",
    naming_style: "短名", cultural_inspiration: "", phonetic_rationale: "",
    character_alignment: "对应旧约", tradeoffs: "语气偏冷",
  })),
};
const proposal = {
  name: "初稿", frozen_name: "初稿", mode: "NEW_CHARACTER", generation_status: "GENERATED_DRAFT",
  review_status: "VALIDATED", canon_status: "PASSED", missing_fields: [], background: "初稿的过去",
} as unknown as CharacterDraftProposal;

test("manual choice changes the draft alone and requires fresh validation", () => {
  const next = chooseProposalName(proposal, design, "1");
  assert.deepEqual(next, {...proposal, name: "折羽", review_status: "REVIEW_REQUIRED", canon_status: "NOT_RUN"});
  assert.equal(proposal.name, "初稿");
  assert.equal(design.selected_name, "初稿");
  assert.equal(chooseProposalName(proposal, design, "absent"), proposal);
  assert.equal(chooseProposalName(proposal, {...design, owner: "USER_SPECIFIED"}, "1"), proposal);
});

test("reopened choices show original reasons and manual selection, with no options on older records", () => {
  const props = {proposal: chooseProposalName(proposal, design, "2"), disabled: false, onChange: () => {}};
  assert.equal(renderToStaticMarkup(createElement(ProposalNameChoices, props)), "");
  const html = renderToStaticMarkup(createElement(ProposalNameChoices, {...props, design}));
  for (const term of ["原推荐", "初稿", "选用「折羽」", "当前用名　Sola", "偏书面", "发音明快", "语气偏冷"]) {
    assert.ok(html.includes(term), term);
  }
  const busy = renderToStaticMarkup(createElement(ProposalNameChoices, {...props, design, disabled: true}));
  assert.equal(busy.match(/disabled=/g)?.length, 3);
});
