import assert from "node:assert/strict";
import test from "node:test";
import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";
import {v6ConstellationRelation, v6NumericPresentation} from "../features/combat-designer/v6-review-presentation";

// Minimal persisted Run projection; distinct action IDs must remain distinct
// while only their display labels become human-readable.
const values = ["damage_hit_one", "damage_hit_two", "resource_mana_cap", "skill_q_cooldown"].map((id) => ({authoring_id: id, target_id: id, value: "12", label: id, unit: "seconds"}));
const run = {
  core_proposal: {resources: [{resource_id: "mana", name: "潮汐"}]},
  skill_proposal: {skills: {}, states: [], mechanic_program: {rules: []}},
  integrated_numeric_design: {initial: {proposal: {values, constellations: []}}, candidate_targets: [
    {key: "damage_hit_one", field_path: "skills.basic_attack.mechanic_ir.main.actions.first.value", action_kind: "damage", action_index: 0, trigger_text: "第一段命中"},
    {key: "damage_hit_two", field_path: "skills.basic_attack.mechanic_ir.main.actions.second.value", action_kind: "damage", action_index: 1, trigger_text: "第二段命中"},
    {key: "resource_mana_cap", field_path: "resources.mana.cap"},
    {key: "skill_q_cooldown", field_path: "skills.q.cooldown_seconds"},
  ]},
} as unknown as CombatSkillKitGenerationRunV2;

test("V6 labels come from exact action, resource and field metadata", () => {
  const labels = values.map((value, index) => v6NumericPresentation(run, value, index).label);
  assert.deepEqual(labels, ["普通攻击 · 伤害倍率 · 第一段命中", "普通攻击 · 伤害倍率 · 第二段命中", "潮汐 · 容量上限", "Q 技能 · 冷却时间"]);
  assert.equal(new Set(labels).size, values.length);
  assert.equal(v6NumericPresentation(run, {...values[0], target_id: "unknown_internal_target"}, 8).label, "关联机制 · 数值建议 9（名称待确认）");
});

test("constellation rules distinguish entry, first hits and second hits", () => {
  const rules = ["combat_start", "direct_hit", "second_hit"].map((event_type) => ({rule_id: event_type, event_type}));
  const eventRun = {...run, skill_proposal: {mechanic_program: {rules}}} as unknown as CombatSkillKitGenerationRunV2;
  const relation = v6ConstellationRelation(eventRun, {
    id: "C1", name: "回响", effect: "合成触发时机",
    mechanic_modifiers: rules.map(({rule_id}) => ({rule_id})),
  });
  assert.deepEqual(relation.triggers, ["进入战斗时", "直接命中时", "E 二段实际命中时"]);
});

test("unbound constellation prose is an explicit gap and never becomes a guessed skill binding", () => {
  const relation = v6ConstellationRelation(run, {id: "C2", name: "采样", effect: "E 增强所有效果"});
  assert.equal(relation.links.length, 0);
  assert.match(relation.gaps.join(""), /机制关联尚未确定/);
});

test("invalid structured rule and target references stay unresolved", () => {
  const relation = v6ConstellationRelation(run, {
    id: "C6", name: "末章", effect: "追加攻击", mechanic_modifiers: [{rule_id: "missing_rule"}],
    axis_followup: {source_target_id: "missing_target", ratio: 0.5, condition: "legal_reaction_and_second_beat", maximum_triggers_per_axis: 1},
  });
  assert.match(relation.gaps.join(""), /基础规则缺失/);
  assert.match(relation.gaps.join(""), /关联数值目标缺失/);
  assert.equal(relation.links.length, 0);
});

test("C numeric target modifiers resolve their exact values, skills and Resource links", () => {
  const modifierRun = {
    ...run,
    core_proposal: {resources: [{
      resource_id: "frost_momentum",
      name: "霜势",
      gained_by_slots: ["basic_attack"],
      spent_by_slots: ["q"],
    }]},
    skill_proposal: {
      skills: {},
      states: [],
      mechanic_program: {
        rules: [{operations: [{dynamic_damage: {
          resource_id: "frost_momentum",
          skill_slot: "q",
          coefficient_parameter_id: "q_per_frost",
        }}]}],
      },
    },
    integrated_numeric_design: {
      ...run.integrated_numeric_design,
      candidate_targets: [
        ...(run.integrated_numeric_design?.candidate_targets ?? []),
        {key: "resource_frost_momentum_cap", field_path: "resources.frost_momentum.cap", purpose: "霜势容量上限", unit: "resource_units"},
        {key: "mechanic_c1_cap_bonus", field_path: "mechanic_program.parameters.c1_cap_bonus", purpose: "C1 霜势容量增加量", unit: "resource_units"},
        {key: "damage_q_main", field_path: "skills.q.mechanic_ir.main.actions.q.value", purpose: "Q 技能基础伤害倍率", skill_slot: "q", action_kind: "damage", action_index: 0, unit: "percent_atk"},
        {key: "mechanic_q_per_frost", field_path: "mechanic_program.parameters.q_per_frost", purpose: "Q 技能每层霜势伤害倍率", unit: "percent_atk_per_resource"},
        {key: "mechanic_c2_per_frost_bonus", field_path: "mechanic_program.parameters.c2_per_frost_bonus", purpose: "C2 每层霜势倍率增加量", unit: "percent_atk_per_resource"},
      ],
      initial: {proposal: {values: [
        ...values,
        {authoring_id: "resource_frost_momentum_cap", target_id: "resource_frost_momentum_cap", value: 5, unit: "resource_units", label: "霜势容量上限"},
        {authoring_id: "mechanic_c1_cap_bonus", target_id: "mechanic_c1_cap_bonus", value: 2, unit: "resource_units", label: "C1 霜势容量增加量"},
        {authoring_id: "damage_q_main", target_id: "damage_q_main", value: 180, unit: "percent_atk", label: "Q 技能基础伤害倍率"},
        {authoring_id: "mechanic_q_per_frost", target_id: "mechanic_q_per_frost", value: 35, unit: "percent_atk_per_resource", label: "Q 技能每层霜势伤害倍率"},
        {authoring_id: "mechanic_c2_per_frost_bonus", target_id: "mechanic_c2_per_frost_bonus", value: 10, unit: "percent_atk_per_resource", label: "C2 每层霜势倍率增加量"},
      ]}}},
  } as unknown as CombatSkillKitGenerationRunV2;

  const capacity = v6ConstellationRelation(modifierRun, {
    id: "C1", name: "扩容", effect: "提高霜势上限。",
    numeric_target_modifiers: [{modifier_id: "c1_capacity", target_id: "resource_frost_momentum_cap", operand_target_id: "mechanic_c1_cap_bonus", operation: "ADD"}],
  });
  assert.deepEqual(capacity.gaps, []);
  assert.ok(capacity.links.some((link) => link.kind === "resource" && link.id === "frost_momentum"));
  assert.ok(capacity.effects.some((effect) => effect.includes("霜势") && effect.includes("容量上限") && effect.includes("C1 霜势容量增加量")));

  const coefficient = v6ConstellationRelation(modifierRun, {
    id: "C2", name: "强化", effect: "提高每层伤害。",
    numeric_target_modifiers: [{modifier_id: "c2_coefficient", target_id: "mechanic_q_per_frost", operand_target_id: "mechanic_c2_per_frost_bonus", operation: "ADD"}],
  });
  assert.deepEqual(coefficient.gaps, []);
  assert.ok(coefficient.links.some((link) => link.kind === "skill" && link.id === "q"));
  assert.ok(coefficient.effects.some((effect) => effect.includes("Q 技能每层霜势伤害倍率") && effect.includes("C2 每层霜势倍率增加量")));
});
