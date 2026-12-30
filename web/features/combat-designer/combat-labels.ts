import type {CombatSkillSlotV2} from "../../lib/api/types";

/**
 * Canonical Studio slot names. Mirrors COMBAT_SKILLKIT_SLOT_LABELS in
 * src/character_intelligence/combat_skillkit_creative_ir.py.
 */
export const SKILL_SLOT_LABELS: Record<CombatSkillSlotV2, string> = {
  basic_attack: "普通攻击",
  passive: "被动技能",
  e: "E 技能",
  q: "Q 技能",
  support: "Support 技能",
  r: "R 技能",
};

/** Compact labels used in skill selectors and candidate review controls. */
export {COMBAT_SKILL_SLOTS} from "./NumericReviewWorkspace";

export const STRUCTURED_TARGET_OPTIONS = [
  ["self", "自身"], ["enemy", "敌方目标"], ["selected_enemy", "选中敌人"],
  ["all_enemies", "所有敌人"], ["ally", "队友"], ["next_ally", "下一位队友"],
  ["team", "全队"], ["partner", "协同角色"],
] as const;

export const STATE_EXPIRY_EVENT_LABELS: Record<string, string> = {
  on_use: "技能使用时",
  direct_hit: "该技能直接命中时",
  legal_support_switch: "合法支援切入时",
  state_consumed: "状态被消耗时",
  next_actor_legal_direct_hit: "下一位行动者合法命中时",
  target_invalidated: "目标失效时",
  axis_first_beat_bonus: "Q 首拍加成时",
  axis_second_beat_bonus: "Q 二拍加成时",
};

// These action-specific events are never choices for a state's expiry.
export const STRUCTURED_EVENT_LABELS: Record<string, string> = {
  ...STATE_EXPIRY_EVENT_LABELS,
  combat_start: "进入战斗时",
  second_hit: "E 二段实际命中时",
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
