import assert from "node:assert/strict";
import test from "node:test";
import {
  COMBAT_SKILL_SLOTS,
  numericIssueRoute,
  numericProposalLabel,
  numericUnitLabel,
  type NumericReviewDraft,
  type NumericValidationIssue,
} from "../features/combat-designer/NumericReviewWorkspace";

test("numeric review keeps Runtime gaps read-only and maps legacy resources to expiry editing", () => {
  const draft: NumericReviewDraft = {
    states: ["mana · 魔力资源"],
    typed_states: [],
    skills: {},
    core_concept: {resources: [{resource_id: "mana", name: "魔力"}]},
    numeric: null,
  };
  const runtimeGap = {
    field_path: "skills.q.actions[0]",
    source_path: "skills.q.actions[0]",
    rule_code: "RUNTIME_GAP",
  } as NumericValidationIssue;
  const resourceExpiry = {
    field_path: "states.0",
    source_path: "states.0",
    rule_code: "NUMERIC_STATE_DURATION_REQUIRED",
  } as NumericValidationIssue;

  assert.equal(numericIssueRoute(runtimeGap, draft), null);
  assert.equal(numericIssueRoute(resourceExpiry, draft)?.stateEditorField, "resource-expiry");
});

test("numeric labels stay bound to saved state names, units, and skill slots", () => {
  const label = numericProposalLabel({
    authoring_id: "state_echo_duration_seconds",
    label: "State duration",
    unit: "seconds",
    value: "3",
    level_12: null,
    level_15: null,
    level_values: [],
  }, {
    states: ["echo · 回声印记"],
    typed_states: [],
    skills: {},
    core_concept: null,
    numeric: null,
  });

  assert.equal(label, "回声印记持续时间");
  assert.equal(numericUnitLabel("seconds"), "秒");
  assert.deepEqual(COMBAT_SKILL_SLOTS.map((slot) => slot.id), [
    "basic_attack", "passive", "e", "q", "support", "r",
  ]);
});
