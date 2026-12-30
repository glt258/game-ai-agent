import assert from "node:assert/strict";
import test from "node:test";

import {
  COMBAT_IDENTITY_LABELS, SKILL_SLOT_LABELS, STATE_EXPIRY_EVENT_LABELS, STRUCTURED_EVENT_LABELS,
} from "../features/combat-designer/combat-labels";

test("opening and second-hit labels are visible without offering them as expiry events", () => {
  assert.equal(STRUCTURED_EVENT_LABELS.combat_start, "进入战斗时");
  assert.equal(STRUCTURED_EVENT_LABELS.second_hit, "E 二段实际命中时");
  assert.equal(STATE_EXPIRY_EVENT_LABELS.combat_start, undefined);
  assert.equal(STATE_EXPIRY_EVENT_LABELS.second_hit, undefined);
});

// Contract fixture copied from the reviewed combat terminology documents
// (docs/along_street_combat_design_v1.0.md) and the canonical Python constants
// COMBAT_SKILLKIT_*_LABELS. It is intentionally literal: drift on either side
// must fail this test, not silently re-use the implementation as expectation.
const CONTRACT = {
  elements: {
    kinetic: "动能",
    heat: "灼热",
    frost: "凝霜",
    electromagnetic: "电磁",
    sonic: "声振",
    interference: "干涉",
  },
  professions: {
    assault: "强袭",
    breaker: "破势",
    catalyst: "触媒",
    coordinator: "协击",
    amplifier: "增幅",
    guard: "防护",
  },
  roles: {
    main_dps: "主输出",
    sub_dps: "副输出",
    support: "辅助",
    healer: "治疗",
    control: "控制",
    defense: "防护",
  },
  slots: {
    basic_attack: "普通攻击",
    passive: "被动技能",
    e: "E 技能",
    q: "Q 技能",
    support: "Support 技能",
    r: "R 技能",
  },
} as const;

test("combat identity labels follow the reviewed terminology contract", () => {
  assert.deepEqual(COMBAT_IDENTITY_LABELS.element, {...CONTRACT.elements, unresolved: "待确定"});
  assert.deepEqual(COMBAT_IDENTITY_LABELS.combat_profession, {...CONTRACT.professions, unresolved: "待确定"});
  assert.deepEqual(COMBAT_IDENTITY_LABELS.team_role, {...CONTRACT.roles, unresolved: "待确定"});
});

test("slot labels follow the contract and keep Support separate from team_role.support", () => {
  assert.deepEqual(SKILL_SLOT_LABELS, CONTRACT.slots);
  assert.equal(SKILL_SLOT_LABELS.support, "Support 技能");
  assert.equal(COMBAT_IDENTITY_LABELS.team_role.support, "辅助");
  assert.notEqual(SKILL_SLOT_LABELS.support, COMBAT_IDENTITY_LABELS.team_role.support);
});
