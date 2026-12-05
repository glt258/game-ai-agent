import assert from "node:assert/strict";
import test from "node:test";

import {
  COMBAT_SKILL_SLOTS,
  groupNumericProposalIssues,
  numericIssueRoute,
  numericProposalLabel,
  numericUnitLabel,
  type NumericReviewDraft,
  type NumericValidationIssue,
} from "../features/combat-designer/NumericReviewWorkspace";

test("numeric proposal issues with unresolved mechanism sources share one review group", () => {
  const issues = [
    {
      field_path: "numeric.values.q_hit",
      source_path: "numeric.values.q_hit",
      rule_code: "NUMERIC_TARGET_DEFINITION_REQUIRED",
      parameter_label: "Q 伤害倍率",
      message: "来源尚未结构化。",
      resolution: "恢复机制来源。",
    },
    {
      field_path: "numeric.values.state_echo_duration_seconds",
      source_path: "numeric.values.state_echo_duration_seconds",
      rule_code: "NUMERIC_TARGET_UNKNOWN",
      parameter_label: "回声持续时间",
      message: "没有唯一目标。",
      resolution: "确认机制绑定。",
      candidate_target_ids: [],
    },
  ] as NumericValidationIssue[];

  const groups = groupNumericProposalIssues(issues);

  assert.equal(groups.length, 1);
  assert.equal(groups[0].id, "mechanism-source");
  assert.equal(groups[0].issues.length, 2);
  assert.match(groups[0].summary, /不会根据名称或自然语言猜测/);
  assert.equal(groups[0].issues[1].field_path, "numeric.values.state_echo_duration_seconds");
});

test("numeric routing keeps Runtime gaps read-only and locates known state duration fields", () => {
  const draft = {
    typed_states: [{state_id: "echo", name: "回声印记"}],
  } as NumericReviewDraft;
  const runtimeGap = {
    field_path: "skills.q.actions[0]",
    source_path: "skills.q.actions[0]",
    rule_code: "RUNTIME_GAP",
  } as NumericValidationIssue;
  const stateDuration = {
    field_path: "numeric.values.state_echo_duration_seconds.value",
    source_path: "numeric.values.state_echo_duration_seconds",
    authoring_id: "state_echo_duration_seconds",
    rule_code: "NUMERIC_STATE_DURATION_REQUIRED",
  } as NumericValidationIssue;

  assert.equal(numericIssueRoute(runtimeGap, draft), null);
  assert.deepEqual(numericIssueRoute(stateDuration, draft), {
    path: "states.0",
    step: "skills",
    stateIndex: 0,
    stateEditorField: "state-duration",
    stateDurationTargetId: "state_echo_duration_seconds",
  });
});

test("numeric review presents saved labels and keeps skill slots canonical", () => {
  const stateLabel = numericProposalLabel({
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

  assert.equal(stateLabel, "回声印记持续时间");
  assert.equal(numericUnitLabel("seconds"), "秒");
  assert.deepEqual(COMBAT_SKILL_SLOTS.map((slot) => slot.id), [
    "basic_attack", "passive", "e", "q", "support", "r",
  ]);
});
