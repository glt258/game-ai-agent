import assert from "node:assert/strict";
import test from "node:test";
import type {AuthoringDraftRecord} from "../features/combat-designer/draft-types";
import {
  issueRepairLabel, pendingRepairProposal, planProblemRepair, type DraftIssue,
} from "../features/combat-designer/problem-repair";

function issue(field_path: string, rule_code: string): DraftIssue {
  return {field_path, rule_code, message: "待确认"};
}
function draft(issues: DraftIssue[], hasCore = true): AuthoringDraftRecord {
  return {
    draft: {creative_brief: "合成要求", core_concept: hasCore ? {} : null},
    completion_plan: {missing_core_concept: !hasCore, missing_skill_slots: []},
    validation: {issues},
  } as unknown as AuthoringDraftRecord;
}

test("one selection must match a unique current diagnosis and never falls back to a batch", () => {
  const mechanic = issue("skills.e.actions[1]", "NUMERIC_TARGET_DEFINITION_REQUIRED");
  const current = draft([mechanic, issue("states.0", "TYPED_MECHANIC_SOURCE_STALE")]);
  const plan = planProblemRepair(current, mechanic, true, 6);
  assert.equal(plan?.kind, "review");
  assert.equal(plan?.calls, 1);
  assert.deepEqual(plan?.scope, {field_path: mechanic.field_path, rule_code: mechanic.rule_code});
  assert.match(plan!.items[0], /第 2 个动作/);
  assert.equal(planProblemRepair(current, {...mechanic, field_path: "skills.q"}, true, 6), null);
  assert.equal(planProblemRepair(draft([mechanic, mechanic]), mechanic, true, 6), null);
});

test("only recognized draft errors count towards the batch, never simulation notes or decisions", () => {
  const c3 = issue("numeric.constellations[2].progression_modifiers", "C3_FIXED_LEVEL_RULE_MISSING");
  const c4 = issue("numeric.constellations[3].name", "FIELD_REQUIRED");
  const runtime = issue("skills.e", "UNMAPPED_AUTHORING_INTENT");
  const decision = issue("numeric.values.q", "MANUAL_DECISION_REQUIRED");
  const current = draft([c3, c4, runtime, decision]);
  assert.equal(planProblemRepair(current, runtime, true, 6), null);
  assert.equal(planProblemRepair(current, decision, true, 6), null);
  const plan = planProblemRepair(current, null, true, 6);
  assert.equal(plan?.calls, 8);
  assert.equal(plan?.skipped, 2);
  assert.equal(plan?.scope, undefined);
  assert.deepEqual(plan?.items, ["C3 命座 · 等级规则", "C4 命座 · 名称"]);
  assert.notEqual(issueRepairLabel(c4), issueRepairLabel({...c4, field_path: "numeric.constellations[3].effect"}));
});

test("missing prerequisites do not authorize expanding a single skill into a complete kit", () => {
  const name = issue("skills.e.name", "FIELD_REQUIRED");
  const core = issue("core_concept", "FIELD_REQUIRED");
  const numeric = issue("numeric.values.damage_q", "NUMERIC_GROWTH_COVERAGE_REQUIRED");
  const current = draft([name, core, numeric], false);
  assert.equal(planProblemRepair(current, name, false, 5), null);
  const plan = planProblemRepair(current, name, true, 5);
  assert.equal(plan?.kind, "review");
  assert.deepEqual(plan?.slots, ["e"]);
  assert.equal(plan?.calls, 1);
  assert.deepEqual(plan?.scope, {field_path: "skills.e.name", rule_code: "FIELD_REQUIRED"});
  assert.match(plan!.explanation, /不生成其他技能/);
  assert.equal(planProblemRepair(current, core, true, 6), null);
  assert.equal(planProblemRepair(current, numeric, true, 6), null);
  assert.equal(planProblemRepair(current, null, false, 6)?.kind, "candidate");
  const requiresConstellations = draft([numeric]);
  requiresConstellations.completion_plan!.needs_constellations = true;
  assert.equal(planProblemRepair(requiresConstellations, numeric, true, 6), null);
});

test("a stale proposal does not hide repair actions but a compatible suggestion takes priority", () => {
  const current = draft([]);
  const proposal = {rule_code: "PROPOSAL_REVIEW_REQUIRED", field_path: "review.pending_proposals",
    step: "skills", proposal_kind: "skill", message: "待审核", compatibility_status: "STALE"} as const;
  current.finalization_blockers = [proposal];
  assert.equal(pendingRepairProposal(current), undefined);
  current.finalization_blockers.push({...proposal, compatibility_status: "CURRENT"});
  assert.equal(pendingRepairProposal(current)?.proposal_kind, "skill");
});
