import assert from "node:assert/strict";
import test from "node:test";

import {
  numericProposalLabel,
  numericTargetReadableLabel,
  numericTargetReadablePurpose,
  numericUnitLabel,
  readableCandidateSlotText,
} from "../features/combat-designer/draft-presentation";

test("numeric targets use the saved skill slot and field to produce a readable label", () => {
  const target = {
    key: "skill_e_cooldown_seconds",
    field_path: "skills.e.cooldown_seconds",
    unit: "seconds",
    purpose: "cooldown_seconds",
    kind: "skill_field",
    allowed_units: ["seconds"],
    skill_slot: "e",
  };

  assert.match(numericTargetReadablePurpose(target, {skills: {e: {name: "回环斩"}}}), /冷却时间/);
  assert.match(numericTargetReadableLabel(target, {skills: {e: {name: "回环斩"}}}), /冷却时间/);
});

test("numeric proposal labels resolve saved state and resource names", () => {
  const stateLabel = numericProposalLabel({
    authoring_id: "state_echo_imprint_duration_seconds",
    label: "State duration",
    unit: "seconds",
    value: "3",
    level_12: null,
    level_15: null,
    level_values: [],
  }, {states: ["echo_imprint · 未寄出的回声"]});
  const resourceLabel = numericProposalLabel({
    authoring_id: "resource_echo_cap",
    label: "Resource capacity",
    unit: "count",
    value: "4",
    level_12: null,
    level_15: null,
    level_values: [],
  }, {core_concept: {resources: [{resource_id: "echo", name: "回声"}]}});

  assert.equal(stateLabel, "未寄出的回声持续时间");
  assert.equal(resourceLabel, "回声容量上限");
});

test("candidate prose expands slot tokens without inferring new mechanics", () => {
  assert.equal(
    readableCandidateSlotText("basic_attack after passive; support follow-up"),
    "普通攻击 after 被动; Support follow-up",
  );
});

test("numeric units use the shared presentation contract", () => {
  assert.equal(numericUnitLabel("seconds"), "秒");
});
