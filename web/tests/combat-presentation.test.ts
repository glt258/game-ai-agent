import assert from "node:assert/strict";
import test from "node:test";

import {compareSkillKits, diffAuthoringActions, diffNumericLevels, diffReadableText, groupAuthoringNumbers, presentActionRef, presentAuthoringAction, presentMechanicFeature, presentNumericUnit, presentSkillNamingReview, presentStructuredEffect, readConceptSummary} from "../features/combat-designer/presentation";
import {currentSkillDesignLabel, draftSourceNotices, hasSavedRedesign, savedDesignContentStatus, skillDesignStatus} from "../features/combat-designer/skill-design-status";
import type {CombatAuthoringDraftListItem, CombatAuthoringDraftRecord, CombatSkillKitV2, CombatSkillV2} from "../lib/api/types";

const redesignSource: NonNullable<CombatAuthoringDraftRecord["source_compatibility"]> = {
  status: "MATCH",
  skill_design_status: "REDESIGN_REQUIRED",
  editor_available: true,
  can_reassociate: false,
  changed_fields: [],
  unverified_current_fields: [],
  run_source_matches_current: false,
  draft_source_matches_current: true,
  formal_design_association: "NO_FORMAL_DESIGN",
  formal_design_id: null,
  formal_design_source_draft_id: null,
  formal_design_source_revision: null,
};
const blankDraft = {skills: {}, core_concept: null, mechanism_notes: []};

test("role groups reflect saved redesigns before selection and exclude older work and empty copies", () => {
  const plan: CombatAuthoringDraftListItem = {
    schema_version: "combat-authoring-draft-list-item/1.0", draft_id: "new", character_id: "sample",
    source_fingerprint: "current", revision: 2, created_at: "2026-01-01", updated_at: "2026-01-02",
    run_id: null, character_name: "测试角色", r_status: "UNKNOWN", skill_names: {}, design_content_status: "PLAN_SAVED",
  };
  const older = {...plan, draft_id: "old", source_fingerprint: "previous", creative_status: "FINALIZED" as const};
  const empty = {...plan, draft_id: "copy", design_content_status: "EMPTY" as const};
  const status = (drafts: CombatAuthoringDraftListItem[]) => skillDesignStatus("REDESIGN_REQUIRED", drafts, false, true, "current");
  assert.equal(status([older, empty]), "REDESIGN_REQUIRED");
  assert.equal(status([older, plan]), "REDESIGN_IN_PROGRESS");
  assert.equal(status([{...plan, design_content_status: "STRUCTURED"}]), "REDESIGN_IN_PROGRESS");
  assert.equal(skillDesignStatus("CANON_FINALIZED", [plan], false, true, "current"), "CANON_FINALIZED");
});

test("a saved redesign matching the current character is progress even without a historical run", () => {
  const status = skillDesignStatus(redesignSource.skill_design_status, [], false, true);
  const draft = {
    ...blankDraft,
    design_first_plan: {
      schema_version: "test", source_run_id: "saved", source_fingerprint: "current",
      original_markdown: "方案", reviewed_markdown: "保存的方案", saved_at: "2026-01-01T00:00:00Z",
      engineering_status: "NOT_ENGINEERED" as const,
    },
  };
  const record = {source_compatibility: redesignSource, draft};
  assert.equal(status, "REDESIGN_REQUIRED");
  assert.equal(hasSavedRedesign(status, record), true);
  assert.equal(hasSavedRedesign(status, {...record, draft: blankDraft}), false);
  assert.equal(savedDesignContentStatus(record), "PLAN_SAVED");
  assert.equal(currentSkillDesignLabel(status, record), "重新设计中 · 方案已保存");
  assert.deepEqual(draftSourceNotices(redesignSource), {profileNotice: null, associationNotice: null});
  assert.equal(currentSkillDesignLabel(status, {...record, creative_status: "FINALIZED"}), "新方案本机已定稿 · 待写入正式库");
  assert.equal(currentSkillDesignLabel(status, {...record, draft: blankDraft}), "旧版已定稿 · 当前待重设计");
  assert.equal(savedDesignContentStatus({draft: {...blankDraft, core_concept: {}}}), "EMPTY");
  const notesOnly = {...record, draft: {...blankDraft, mechanism_notes: ["打断后返还一次充能"]}};
  assert.equal(savedDesignContentStatus(notesOnly), "STRUCTURED");
  assert.equal(currentSkillDesignLabel(status, notesOnly), "重新设计中 · 方案已保存");
  assert.equal(currentSkillDesignLabel(status, {
    ...record, source_compatibility: {...redesignSource, status: "PROFILE_CONFLICT", draft_source_matches_current: false},
  }), "旧版已定稿 · 当前待重设计");
});

test("another revision, another draft and an exact match have distinct publication notices", () => {
  const source = {
    ...redesignSource, skill_design_status: "CANON_FINALIZED" as const,
    formal_design_association: "OTHER_REVISION" as const,
    formal_design_id: "combat-design-internal", formal_design_source_draft_id: "draft", formal_design_source_revision: 1,
  };
  const otherDraft = {...source, formal_design_association: "ANOTHER_DRAFT" as const, formal_design_source_draft_id: "other"};
  const record = {draft: blankDraft, source_compatibility: source};
  assert.equal(currentSkillDesignLabel("CANON_FINALIZED", record), "角色已有正式定稿 · 当前修订未发布");
  assert.equal(currentSkillDesignLabel("CANON_FINALIZED", {...record, source_compatibility: otherDraft}), "角色已有正式定稿 · 当前草稿未发布");
  assert.equal(draftSourceNotices(source).associationNotice, "正式库使用这份草稿的另一修订，当前修改不会自动写入正式库。");
  assert.equal(draftSourceNotices(otherDraft).associationNotice, "正式定稿来自另一份草稿，当前修改不会自动写入正式库。");
  assert.deepEqual(draftSourceNotices({...source, formal_design_association: "THIS_DRAFT"}), {
    profileNotice: null, associationNotice: null,
  });
});

test("real source changes and missing comparison evidence remain visible independently of publication", () => {
  for (const status of ["PROFILE_CONFLICT", "PROFILE_EXTENDED", "SOURCE_VERSION_CHANGED", "UNVERIFIABLE"] as const) {
    const notices = draftSourceNotices({...redesignSource, status, draft_source_matches_current: false});
    assert.ok(notices.profileNotice, status);
    assert.equal(notices.associationNotice, null);
  }
});

test("a version-only update of the published draft needs no action, even when rebinding is possible", () => {
  const published: NonNullable<CombatAuthoringDraftRecord["source_compatibility"]> = {
    ...redesignSource,
    status: "SOURCE_VERSION_CHANGED",
    skill_design_status: "CANON_FINALIZED",
    formal_design_association: "THIS_DRAFT",
    formal_design_source_draft_id: "published",
    draft_source_matches_current: false,
    can_reassociate: true,
  };
  assert.deepEqual(draftSourceNotices(published), {profileNotice: null, associationNotice: null});
  assert.ok(draftSourceNotices({
    ...published,
    status: "PROFILE_EXTENDED",
    changed_fields: [{field_path: "identity", change_kind: "ADDED"}],
  }).profileNotice);
  assert.ok(draftSourceNotices({
    ...published,
    status: "UNVERIFIABLE",
    unverified_current_fields: ["identity"],
  }).profileNotice);
});

test("renders known authoring action tokens as Chinese facts without exposing enum values", () => {
  const action = presentAuthoringAction(
    "resource_spend · 施放时消费声纹片段 · self · sound_fragment · 消费2层声纹片段",
    {sound_fragment: "声纹片段"},
  );

  assert.equal(action.title, "消耗资源");
  assert.deepEqual(action.facts, [
    "施放时消费声纹片段",
    "作用目标：角色自身",
    "资源：声纹片段",
    "消费2层声纹片段",
  ]);
  assert.equal(action.hasUntranslatedMechanics, false);
  assert.ok(action.facts.every((fact) => !fact.includes("sound_fragment") && !fact.includes("resource_spend")));
});

test("hides unknown machine identifiers and marks the mechanic as needing explanation", () => {
  const action = presentAuthoringAction("trigger · 未知条件 · mystery_internal_rule · 造成追加效果");

  assert.equal(action.hasUntranslatedMechanics, true);
  assert.deepEqual(action.facts, ["未知条件", "造成追加效果"]);
  assert.equal(action.technicalText, "trigger · 未知条件 · mystery_internal_rule · 造成追加效果");
});

test("translates known structured SkillKit effects without guessing an unknown operation", () => {
  const known = presentStructuredEffect({
    operation: "damage",
    event: "skill_hit",
    target: "all_enemies",
    amount: 120,
    unit: "percent_atk",
    details: {description: "霜鸣冲击"},
  });
  assert.equal(known.title, "造成伤害");
  assert.deepEqual(known.facts, [
    "时机：技能命中时",
    "作用目标：所有敌人",
    "数值：攻击力的 120%",
    "说明：霜鸣冲击",
  ]);
  assert.equal(known.hasUntranslatedMechanics, false);

  const unknown = presentStructuredEffect({operation: "unregistered_action", event: "future_event"});
  assert.equal(unknown.title, "效果说明待完善");
  assert.equal(unknown.hasUntranslatedMechanics, true);
  assert.deepEqual(unknown.facts, []);
});

// Everything the canonical serializer can emit must already be a Chinese label.
// Values mirror STRUCTURED_ACTION_OPTIONS/STRUCTURED_EVENT_LABELS in
// CombatDesigner.tsx and _MACHINE_EVENT_IDS in combat_skillkit_creative_ir.py.
const KNOWN_OPERATIONS = ["deal_damage", "heal", "shield", "resource_gain", "resource_spend", "state_apply", "state_consume", "state_clear", "team_followup", "interrupt", "trigger"];
const KNOWN_EVENTS = ["on_use", "direct_hit", "combat_start", "second_hit", "legal_support_switch", "state_consumed", "target_invalidated", "axis_first_beat_bonus", "axis_second_beat_bonus"];
const KNOWN_TARGETS = ["self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"];

test("every canonical operation, event and target resolves to a Chinese label", () => {
  for (const operation of KNOWN_OPERATIONS) {
    const presented = presentStructuredEffect({operation});
    assert.notEqual(presented.title, "效果说明待完善", operation);
    assert.equal(presented.hasUntranslatedMechanics, false, operation);
  }
  for (const event of KNOWN_EVENTS) {
    const presented = presentStructuredEffect({operation: "deal_damage", event});
    assert.equal(presented.facts.length, 1, event);
    assert.ok(presented.facts[0].startsWith("时机："), event);
    assert.equal(presented.hasUntranslatedMechanics, false, event);
  }
  for (const target of KNOWN_TARGETS) {
    const presented = presentStructuredEffect({operation: "deal_damage", target});
    assert.equal(presented.facts.length, 1, target);
    assert.ok(presented.facts[0].startsWith("作用目标："), target);
    assert.equal(presented.hasUntranslatedMechanics, false, target);
  }
});

test("formats SkillKit magnitudes with their declared basis only", () => {
  const magnitude = (amount: number, unit: string) => presentStructuredEffect({operation: "heal", amount, unit}).facts[0];

  assert.equal(magnitude(30, "percent_atk"), "数值：攻击力的 30%");
  // "percent" declares no basis, so it must not claim HP/ATK/damage.
  assert.equal(magnitude(30, "percent"), "数值：30%");
  assert.equal(magnitude(30, "flat"), "数值：30（固定值）");
  assert.equal(magnitude(6, "seconds"), "数值：6 秒");
  assert.equal(magnitude(2, "charges"), "数值：2 次充能");

  // An unknown enum-like unit still exposes the number but signals the gap.
  const unknownUnit = presentStructuredEffect({operation: "heal", amount: 30, unit: "life_percent"});
  assert.deepEqual(unknownUnit.facts, ["数值：30（单位待确认）"]);
  assert.equal(unknownUnit.hasUntranslatedMechanics, true);
});

test("prefers the authored trigger sentence and falls back to the machine event", () => {
  const withText = presentStructuredEffect({
    operation: "deal_damage",
    event: "legal_support_switch",
    details: {trigger_text: "合法支援切换入场后结算。", execution_status: "EXECUTABLE"},
  });
  assert.deepEqual(withText.facts, ["触发：合法支援切换入场后结算。"]);
  assert.equal(withText.hasUntranslatedMechanics, false);

  // No trigger_text: the enum label is the fallback.
  const withoutText = presentStructuredEffect({operation: "deal_damage", event: "legal_support_switch", details: {}});
  assert.deepEqual(withoutText.facts, ["时机：合法支援切入时"]);

  // Empty trigger_text is not a sentence; fall back instead of rendering "触发：".
  const emptyText = presentStructuredEffect({operation: "deal_damage", event: "legal_support_switch", details: {trigger_text: "  "}});
  assert.deepEqual(emptyText.facts, ["时机：合法支援切入时"]);

  // A machine id inside trigger_text must not leak into the readable layer.
  const machineText = presentStructuredEffect({operation: "deal_damage", event: "legal_support_switch", details: {trigger_text: "legal_support_switch"}});
  assert.deepEqual(machineText.facts, ["时机：合法支援切入时"]);

  // No trigger and no known event: nothing invented, gap stays visible.
  const bare = presentStructuredEffect({operation: "deal_damage", details: {}});
  assert.deepEqual(bare.facts, []);
  assert.equal(bare.hasUntranslatedMechanics, false);
});

test("shows the per-action limit only when once_per_action is true", () => {
  const limited = presentStructuredEffect({operation: "deal_damage", once_per_action: true});
  assert.ok(limited.facts.includes("限制：每次动作至多生效一次"));

  const unlimited = presentStructuredEffect({operation: "deal_damage", once_per_action: false});
  assert.ok(unlimited.facts.every((fact) => !fact.includes("限制")));

  const missing = presentStructuredEffect({operation: "deal_damage"});
  assert.ok(missing.facts.every((fact) => !fact.includes("限制")));
});

test("reads the canonical Support effect shape and keeps its technical object untouched", () => {
  // Shape emitted by src/character_intelligence/combat_skillkit_creative_ir.py for
  // a Support HealActionIRV2 bound to legal_support_switch (target team, unit flat).
  const effect = {
    effect_id: "support_main_0_heal",
    event: "legal_support_switch",
    operation: "heal",
    target: "team",
    amount: 30,
    unit: "flat",
    source: {owner_actor_id: "test_striker", source_skill_id: "support"},
    once_per_action: false,
    details: {trigger_text: "合法支援切入时回复全队生命。", execution_status: "EXECUTABLE", state_id: "entry_aura"},
  };
  const snapshot = JSON.stringify(effect);
  const presented = presentStructuredEffect(effect);

  assert.equal(presented.title, "治疗");
  assert.deepEqual(presented.facts, [
    "触发：合法支援切入时回复全队生命。",
    "作用目标：全队",
    "数值：30（固定值）",
  ]);
  assert.equal(presented.hasUntranslatedMechanics, false);
  assert.equal(JSON.stringify(effect), snapshot);
  assert.equal(presented.technicalText, snapshot);
  assert.equal(JSON.parse(presented.technicalText).event, "legal_support_switch");
});

test("marks design-intent-only effects without pretending they execute", () => {
  // machine_event is null in the authoring IR, so the serializer writes
  // event="proposal_only" with execution_status DESIGN_INTENT_ONLY.
  const presented = presentStructuredEffect({
    operation: "trigger",
    event: "proposal_only",
    details: {trigger_text: "满足条件后追加一次效果。", execution_status: "DESIGN_INTENT_ONLY"},
  });
  assert.deepEqual(presented.facts, [
    "触发：满足条件后追加一次效果。",
    "限制：仅设计意图（未绑定执行事件）",
  ]);
  assert.equal(presented.hasUntranslatedMechanics, false);
});

test("presents known numeric units and hides unknown enum-like units", () => {
  assert.equal(presentNumericUnit("percent_atk").label, "攻击力倍率");
  assert.equal(presentNumericUnit("resource_units").label, "资源点");
  assert.equal(presentNumericUnit("flat").label, "固定数值");
  const unknown = presentNumericUnit("damage_per_tick");
  assert.equal(unknown.label, "单位说明待完善");
  assert.equal(unknown.hasUntranslatedMechanics, true);
  assert.equal(unknown.technicalText, "damage_per_tick");
});

test("marks sentence-level additions and removals while retaining unchanged text", () => {
  const parts = diffReadableText(
    "E命中后消耗1枚回响标记。造成即时伤害。",
    "E命中后消耗至多1枚回响标记。造成延迟伤害。",
  );

  assert.ok(parts.some((part) => part.kind === "removed" && part.text.includes("消耗1枚")));
  assert.ok(parts.some((part) => part.kind === "added" && part.text.includes("消耗至多1枚")));
  assert.ok(parts.some((part) => part.kind === "removed" && part.text.includes("即时伤害")));
  assert.ok(parts.some((part) => part.kind === "added" && part.text.includes("延迟伤害")));
});

test("keeps unchanged actions aligned when an action is inserted between them", () => {
  const diff = diffAuthoringActions(["普攻造成伤害", "命中后获得资源"], ["普攻造成伤害", "生成延迟回响", "命中后获得资源"]);
  assert.deepEqual(diff.map((item) => item.kind), ["unchanged", "added", "unchanged"]);
  assert.equal(diff[1].after, "生成延迟回响");
});

test("reports only changed level values in a numeric growth curve", () => {
  assert.deepEqual(diffNumericLevels(["100", "110", "120"], ["100", "115", "120"]), [
    {level: 2, before: "110", after: "115"},
  ]);
});

test("groups numeric values by stable skill and constellation identity", () => {
  const groups = groupAuthoringNumbers([
    {authoring_id: "c4_crystal_bonus", label: "四命增益", value: "20", unit: "%", level_12: null, level_15: null, level_values: []},
    {authoring_id: "e_damage", label: "E伤害倍率", value: "180", unit: "%ATK", level_12: "200", level_15: "220", level_values: []},
    {authoring_id: "damage_basic_attack_main_0", label: "普通攻击伤害", value: "100", unit: "%ATK", level_12: "120", level_15: "130", level_values: []},
    {authoring_id: "resource_e_main_1", label: "E资源获取", value: "2", unit: "resource_units", level_12: null, level_15: null, level_values: []},
    {authoring_id: "unbound_value", label: "未绑定参数", value: "1", unit: "层", level_12: null, level_15: null, level_values: []},
  ]);

  assert.deepEqual(groups.map((group) => group.id), ["basic_attack", "e", "C4", "other"]);
  assert.deepEqual(groups.map((group) => group.values.length), [1, 2, 1, 1]);
});

test("projects every saved Stage A concept field, keeping both rotations distinct", () => {
  const concept = readConceptSummary({
    core_mechanic: {
      name: "承诺锚",
      rule: "重动作命中后留下承诺锚，下一次重动作兑现或改线。",
      trigger: "重动作命中有效目标",
      payoff: "兑现时获得直线压进",
      limitation: "被打断或空挥不留锚",
      mechanic_features: ["state_lifecycle", "two_beat_axis"],
    },
    normal_rotation: ["basic_attack", "e", "q"],
    advanced_rotation: ["basic_attack", "e", "support", "r"],
    design_tradeoffs: ["锚只可单持，改线会放弃压进收益"],
    team_synergy: {
      partner_ids: ["char_office_006"],
      trigger: "队友消耗锚点",
      effect: "队友获得同一路线的接续窗口",
      limitation: "每轮仅一次",
    },
    resources: [{name: "承诺锚", purpose: "标记下一次重动作的落点", gained_by_slots: ["passive"], spent_by_slots: ["e"]}],
  });

  assert.equal(concept.name, "承诺锚");
  assert.equal(concept.rule, "重动作命中后留下承诺锚，下一次重动作兑现或改线。");
  assert.equal(concept.trigger, "重动作命中有效目标");
  assert.equal(concept.payoff, "兑现时获得直线压进");
  assert.equal(concept.limitation, "被打断或空挥不留锚");
  assert.deepEqual(concept.mechanicFeatures, ["state_lifecycle", "two_beat_axis"]);
  assert.deepEqual(concept.normalRotation, ["basic_attack", "e", "q"]);
  assert.deepEqual(concept.advancedRotation, ["basic_attack", "e", "support", "r"]);
  assert.deepEqual(concept.designTradeoffs, ["锚只可单持，改线会放弃压进收益"]);
  assert.equal(concept.synergyEffect, "队友获得同一路线的接续窗口");
  assert.equal(concept.synergyTrigger, "队友消耗锚点");
  assert.equal(concept.synergyLimitation, "每轮仅一次");
  assert.deepEqual(concept.partnerIds, ["char_office_006"]);
  assert.deepEqual(concept.resources, [{name: "承诺锚", purpose: "标记下一次重动作的落点"}]);
});

test("returns empty concept fields instead of inventing design text", () => {
  const empty = readConceptSummary(null);
  assert.equal(empty.name, null);
  assert.equal(empty.rule, null);
  assert.equal(empty.limitation, null);
  assert.deepEqual(empty.mechanicFeatures, []);
  assert.deepEqual(empty.normalRotation, []);
  assert.deepEqual(empty.advancedRotation, []);
  assert.deepEqual(empty.designTradeoffs, []);
  assert.deepEqual(empty.partnerIds, []);
  assert.deepEqual(empty.resources, []);

  // A minimal legacy concept only declared the mechanic rule; nothing else may appear.
  const legacy = readConceptSummary({core_mechanic: {rule: "合成核心玩法。"}});
  assert.equal(legacy.rule, "合成核心玩法。");
  assert.equal(legacy.trigger, null);
  assert.equal(legacy.synergyEffect, null);
  assert.deepEqual(legacy.mechanicFeatures, []);
  assert.deepEqual(legacy.resources, []);
});

test("ignores malformed concept entries instead of rendering them", () => {
  const concept = readConceptSummary({
    core_mechanic: {name: 42, rule: "", mechanic_features: ["state_lifecycle", null, 7]},
    normal_rotation: "basic_attack",
    design_tradeoffs: [null, "只有一条有效取舍"],
    team_synergy: {partner_ids: "char_launch_001"},
    resources: [{purpose: "只有用途"}, null, "不是对象"],
  });

  assert.equal(concept.name, null);
  assert.equal(concept.rule, null);
  assert.deepEqual(concept.mechanicFeatures, ["state_lifecycle"]);
  assert.deepEqual(concept.normalRotation, []);
  assert.deepEqual(concept.designTradeoffs, ["只有一条有效取舍"]);
  assert.deepEqual(concept.partnerIds, []);
  // Only the object entry is a resource; the string entry is not a concept resource.
  assert.deepEqual(concept.resources, [
    {name: "资源", purpose: "只有用途"},
  ]);
});

test("labels known rotation steps and mechanic features while keeping custom ones visible", () => {
  assert.equal(presentActionRef("basic_attack"), "普通攻击");
  assert.equal(presentActionRef("crystal_break"), "晶裂");
  assert.equal(presentActionRef("partner_attack"), "伙伴追击");
  assert.equal(presentActionRef("support_switch"), "支援切入");
  assert.equal(presentActionRef("unknown_verb"), "unknown_verb");

  const builtIn = presentMechanicFeature("two_beat_axis");
  assert.equal(builtIn.label, "双拍轴");
  assert.equal(builtIn.hasUntranslatedMechanics, false);

  const custom = presentMechanicFeature("cancel_window");
  assert.equal(custom.label, "自定义机制语义");
  assert.equal(custom.hasUntranslatedMechanics, true);
  assert.equal(custom.technicalText, "cancel_window");
});

const NORMAL_GROUP = [
  {label: "普通攻击", name: "追街的十二拍"},
  {label: "被动", name: "街声拾遗"},
  {label: "E 技能", name: "凝霜破锋"},
  {label: "Q 技能", name: "霜华终段"},
  {label: "Support", name: "协同入场"},
  {label: "R 技能", name: null},
];

test("leaves distinct, characterful skill names untouched", () => {
  assert.deepEqual(presentSkillNamingReview(NORMAL_GROUP), []);
  // Single-character overlap is not a repeated structure.
  assert.deepEqual(presentSkillNamingReview([
    {label: "普通攻击", name: "霜落"},
    {label: "E 技能", name: "雪霁"},
    {label: "Q 技能", name: "星尘"},
  ]), []);
  // Mixed-language and symbol names are left to the designer.
  assert.deepEqual(presentSkillNamingReview([
    {label: "普通攻击", name: "Echo of Dawn"},
    {label: "E 技能", name: "Nachtlied"},
    {label: "Q 技能", name: "雨停之后"},
    {label: "Support", name: "「note」"},
  ]), []);
});

test("reports identical names across slots without rewriting them", () => {
  const group = NORMAL_GROUP.map((entry) => entry.label === "E 技能" ? {...entry, name: "追街的十二拍"} : entry);
  const before = JSON.stringify(group);
  const notices = presentSkillNamingReview(group);

  assert.deepEqual(notices.map((notice) => notice.code), ["NAME_DUPLICATE"]);
  assert.match(notices[0].message, /普通攻击、E 技能 都叫「追街的十二拍」/);
  assert.equal(JSON.stringify(group), before);
});

test("flags a shared series structure as a question, not a verdict", () => {
  const notices = presentSkillNamingReview([
    {label: "普通攻击", name: "星光回响"},
    {label: "E 技能", name: "月光回响"},
    {label: "Q 技能", name: "晨光回响"},
    {label: "Support", name: "夜光回响"},
    {label: "R 技能", name: null},
  ]);

  assert.deepEqual(notices.map((notice) => notice.code), ["NAME_SERIES"]);
  assert.match(notices[0].message, /「回响」/);
  assert.match(notices[0].message, /普通攻击、E 技能、Q 技能、Support/);
  assert.match(notices[0].suggestion, /系列化命名/);
});

test("does not flag a shared fragment carried by only two of many skills", () => {
  assert.deepEqual(presentSkillNamingReview([
    {label: "普通攻击", name: "破晓回响"},
    {label: "E 技能", name: "裂空回响"},
    {label: "Q 技能", name: "霜华终段"},
    {label: "Support", name: "协同入场"},
    {label: "R 技能", name: "街灯余温"},
  ]), []);
});

test("reports placeholder names and ignores slots without a name", () => {
  const notices = presentSkillNamingReview([
    {label: "普通攻击", name: "踏雪"},
    {label: "E 技能", name: "技能2"},
    {label: "Q 技能", name: "TODO"},
    {label: "Support", name: "未命名"},
    {label: "R 技能", name: null},
    {label: "被动", name: "  "},
  ]);

  assert.deepEqual(notices.map((notice) => notice.code), ["NAME_PLACEHOLDER"]);
  assert.match(notices[0].message, /E 技能「技能2」/);
  assert.match(notices[0].message, /Q 技能「TODO」/);
  assert.match(notices[0].message, /Support「未命名」/);
  assert.doesNotMatch(notices[0].message, /R 技能/);
  assert.doesNotMatch(notices[0].message, /被动/);
});

test("treats a group with an unconfigured optional R as a normal group", () => {
  assert.deepEqual(presentSkillNamingReview([
    {label: "普通攻击", name: "踏雪"},
    {label: "E 技能", name: "裂霜"},
    {label: "Q 技能", name: "终章"},
    {label: "Support", name: "协理"},
    {label: "R 技能", name: ""},
  ]), []);
});

// Mirrors the real serialized SkillEffect/CombatSkill shapes from
// src/character_intelligence/combat_skillkit_v2.py and the staging fixture.
function comparisonSkill(overrides: Partial<CombatSkillV2> = {}): CombatSkillV2 {
  return {
    status: "DEFINED",
    name: "踏雪",
    description: "一次凝霜直接命中。",
    input_type: "direct_action",
    conditions: [],
    target: {kind: "enemy"},
    effects: [{
      effect_id: "mahiru_skill_hit",
      event: "direct_hit",
      operation: "deal_damage",
      target: "enemy",
      amount: null,
      unit: "percent_atk",
      source: {actor_id: "char_mahiru", owner_actor_id: "char_mahiru", target_id: "enemy_primary", source_action_id: null, source_skill_id: "basic_attack", cause_damage_id: null},
      once_per_action: true,
      details: {multiplier_key: "basic_attack_damage", mechanic: "凝霜直伤"},
    }],
    resource_rules: [],
    state_transitions: [],
    cooldown_seconds: null,
    charges: null,
    base_level: 1,
    modes: {},
    level_scaling: {},
    source_details: {},
    ...overrides,
  };
}

function comparisonKit(overrides: Partial<CombatSkillKitV2> = {}): CombatSkillKitV2 {
  return {
    schema_version: "combat-skillkit/2.0",
    character_id: "char_mahiru",
    display_name: "真昼",
    design_version: "2026.11.1",
    source_world: "along_street",
    source_fingerprint: "f".repeat(64),
    combat_identity: {element: "frost", combat_profession: "assault", team_role: "main_dps"},
    skills: {
      basic_attack: comparisonSkill({name: "凝霜破锋"}),
      passive: comparisonSkill({name: "晶裂追势"}),
      e: comparisonSkill({name: "冰棱突击", cooldown_seconds: 9, charges: 2}),
      q: comparisonSkill({name: "霜华终段", cooldown_seconds: 12}),
      support: comparisonSkill({name: "协同入场", effects: [{
        effect_id: "mahiru_support_heal", event: "legal_support_switch", operation: "heal", target: "team",
        amount: 30, unit: "percent_atk", source: {actor_id: "char_mahiru", owner_actor_id: "char_mahiru", target_id: null, source_action_id: null, source_skill_id: "support", cause_damage_id: null},
        once_per_action: true, details: {trigger_text: "合法支援切入时回复全队生命。"},
      }]}),
      r: {status: "NO_SKILL", name: null, description: "", input_type: null, conditions: [], target: null, effects: [], resource_rules: [], state_transitions: [], cooldown_seconds: null, charges: null, base_level: 1, modes: {}, level_scaling: {}, source_details: {}},
    },
    resources: [], states: [], triggers: [], timelines: [], level_scaling: {},
    constellations: [], team_synergy: {},
    validation_metadata: {review_state: "REVIEW_REQUIRED", findings: []},
    ...overrides,
  };
}

test("compares a complete saved kit against a proposed kit slot by slot", () => {
  const before = comparisonKit();
  const after = comparisonKit({
    skills: {
      ...before.skills,
      basic_attack: comparisonSkill({name: "凝霜破锋"}),
      e: comparisonSkill({name: "冰棱突袭", cooldown_seconds: 12, charges: 2}),
      support: comparisonSkill({name: "协同入场", effects: [{
        effect_id: "mahiru_support_shield", event: "legal_support_switch", operation: "shield", target: "team",
        amount: 40, unit: "percent_atk", source: {actor_id: "char_mahiru", owner_actor_id: "char_mahiru", target_id: null, source_action_id: null, source_skill_id: "support", cause_damage_id: null},
        once_per_action: true, details: {trigger_text: "合法支援切入时为全队提供护盾。"},
      }]}),
    },
  });
  const comparison = compareSkillKits(before, after);

  assert.equal(comparison.status, "COMPARABLE");
  assert.equal(comparison.slots.length, 6);
  const bySlot = Object.fromEntries(comparison.slots.map((slot) => [slot.slot, slot]));
  // Same effect data, different name only.
  assert.equal(bySlot.basic_attack.kind, "unchanged");
  // Renamed + cooldown 9 -> 12.
  assert.equal(bySlot.e.kind, "changed");
  assert.deepEqual(bySlot.e.changedFields, ["名称", "使用条件"]);
  assert.deepEqual(bySlot.e.parameterChanges, [{label: "冷却", "before": "9 秒", "after": "12 秒"}]);
  // Support keeps its own switch event; the effect changed from heal to shield.
  assert.equal(bySlot.support.kind, "changed");
  assert.deepEqual(bySlot.support.changedFields, ["技能效果"]);
  assert.match(bySlot.support.before.effectLines[0], /治疗/);
  assert.match(bySlot.support.before.effectLines[0], /触发：合法支援切入时回复全队生命/);
  assert.match(bySlot.support.after.effectLines[0], /提供护盾/);
  // Optional R is unconfigured on both sides.
  assert.equal(bySlot.r.kind, "unchanged");
  assert.equal(bySlot.r.before.state, "NO_SKILL");
});

test("marks an added or removed skill as one-sided instead of changed", () => {
  const before = comparisonKit();
  const addedR = comparisonKit({skills: {...before.skills, r: comparisonSkill({name: "终幕归位"})}});
  const forward = compareSkillKits(before, addedR);
  const backward = compareSkillKits(addedR, before);
  const forwardR = forward.slots.find((slot) => slot.slot === "r")!;
  const backwardR = backward.slots.find((slot) => slot.slot === "r")!;

  assert.equal(forwardR.kind, "only_after");
  assert.equal(backwardR.kind, "only_before");
  assert.deepEqual(forwardR.changedFields, []);
  assert.deepEqual(forwardR.parameterChanges, []);
});

test("reports no differences for two identical kits and keeps inputs untouched", () => {
  const before = comparisonKit();
  const after = structuredClone(before);
  const snapshot = JSON.stringify(before);
  const comparison = compareSkillKits(before, after);

  assert.ok(comparison.slots.every((slot) => slot.kind === "unchanged"));
  assert.ok(comparison.slots.every((slot) => slot.changedFields.length === 0 && slot.parameterChanges.length === 0));
  assert.equal(JSON.stringify(before), snapshot);
  assert.equal(JSON.stringify(after), snapshot);
});

test("refuses to compare kits that belong to different characters", () => {
  const comparison = compareSkillKits(comparisonKit(), comparisonKit({character_id: "char_other", display_name: "其他角色"}));
  assert.equal(comparison.status, "CHARACTER_MISMATCH");
});

test("treats object key order as equal and keeps array order meaningful", () => {
  const before = comparisonKit();
  const reordered = comparisonKit({
    skills: {
      ...before.skills,
      e: comparisonSkill({name: "冰棱突击", cooldown_seconds: 9, charges: 2, target: {kind: "enemy", selection: "single"}}),
    },
  });
  const original = comparisonKit({
    skills: {
      ...before.skills,
      e: comparisonSkill({name: "冰棱突击", cooldown_seconds: 9, charges: 2, target: {selection: "single", kind: "enemy"}}),
    },
  });
  assert.equal(compareSkillKits(original, reordered).slots.find((slot) => slot.slot === "e")!.kind, "unchanged");

  const twoEffects = comparisonSkill({effects: [
    comparisonSkill().effects[0],
    {...comparisonSkill().effects[0], effect_id: "mahiru_skill_hit_2", operation: "state_apply", details: {}},
  ]});
  const swapped = comparisonSkill({effects: [twoEffects.effects[1], twoEffects.effects[0]]});
  const arrayComparison = compareSkillKits(
    comparisonKit({skills: {...before.skills, q: twoEffects}}),
    comparisonKit({skills: {...before.skills, q: swapped}}),
  );
  assert.equal(arrayComparison.slots.find((slot) => slot.slot === "q")!.kind, "changed");
});
