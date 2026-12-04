import type {CombatSkillSlotV2} from "../../lib/api/types";

/** Compact labels used in skill selectors and candidate review controls. */
export const COMBAT_SKILL_SLOTS: Array<{id: CombatSkillSlotV2; label: string}> = [
  {id: "basic_attack", label: "普通攻击"},
  {id: "passive", label: "被动"},
  {id: "e", label: "E"},
  {id: "q", label: "Q"},
  {id: "support", label: "Support"},
  {id: "r", label: "R"},
];

export const STRUCTURED_TARGET_OPTIONS = [
  ["self", "自身"], ["enemy", "敌方目标"], ["selected_enemy", "选中敌人"],
  ["all_enemies", "所有敌人"], ["ally", "队友"], ["next_ally", "下一位队友"],
  ["team", "全队"], ["partner", "协同角色"],
] as const;

export const STRUCTURED_EVENT_LABELS: Record<string, string> = {
  on_use: "技能使用时",
  direct_hit: "该技能直接命中时",
  legal_support_switch: "合法支援切入时",
  state_consumed: "状态被消耗时",
  next_actor_legal_direct_hit: "下一位行动者合法命中时",
  target_invalidated: "目标失效时",
  axis_first_beat_bonus: "Q 首拍加成时",
  axis_second_beat_bonus: "Q 二拍加成时",
};

/**
 * Canonical combat identity names. Mirrors COMBAT_SKILLKIT_ELEMENT_LABELS,
 * COMBAT_SKILLKIT_PROFESSION_LABELS and COMBAT_SKILLKIT_ROLE_LABELS in
 * src/character_intelligence/combat_skillkit_creative_ir.py; "unresolved" is
 * display-only. team_role.support is the party role (辅助), never the Support
 * skill slot.
 */
export const COMBAT_IDENTITY_LABELS: Record<string, Record<string, string>> = {
  element: {kinetic: "动能", heat: "灼热", frost: "凝霜", electromagnetic: "电磁", sonic: "声振", interference: "干涉", unresolved: "待确定"},
  combat_profession: {assault: "强袭", breaker: "破势", catalyst: "触媒", coordinator: "协击", amplifier: "增幅", guard: "防护", unresolved: "待确定"},
  team_role: {main_dps: "主输出", sub_dps: "副输出", support: "辅助", healer: "治疗", control: "控制", defense: "防护", unresolved: "待确定"},
};
