import type {CombatSkillSlotV2} from "../../lib/api/types";

export const COMBAT_DESIGNER_MODULE_VIEWS = ["generation", "review", "skill_editor"] as const;
export type CombatDesignerModuleView = (typeof COMBAT_DESIGNER_MODULE_VIEWS)[number];
export interface CombatDesignerModuleRoute {view: CombatDesignerModuleView; skill: CombatSkillSlotV2 | null; focus: string | null;}
const SKILL_QUERY_TO_SLOT: Record<string, CombatSkillSlotV2> = {"sk-basic":"basic_attack",basic_attack:"basic_attack","sk-passive":"passive",passive:"passive","sk-e":"e",e:"e","sk-q":"q",q:"q","sk-support":"support",support:"support","sk-r":"r",r:"r"};
const SLOT_TO_SKILL_QUERY: Record<CombatSkillSlotV2,string> = {basic_attack:"sk-basic",passive:"sk-passive",e:"sk-e",q:"sk-q",support:"sk-support",r:"sk-r"};
const SAFE_FOCUS = /^[A-Za-z0-9_.:\[\]\-]{1,180}$/;
function isView(value: string | null): value is CombatDesignerModuleView {return value !== null && COMBAT_DESIGNER_MODULE_VIEWS.some((view) => view === value);}
export function parseCombatDesignerModuleRoute(search: string): CombatDesignerModuleRoute {
  const params = new URLSearchParams(search); const requested = params.get("view"); const skill = params.get("skill"); const focus = params.get("focus");
  return {view: requested === null || !isView(requested) ? "skill_editor" : requested, skill: skill ? SKILL_QUERY_TO_SLOT[skill] ?? null : null, focus: focus && SAFE_FOCUS.test(focus) ? focus : null};
}
export function combatDesignerModuleSearch(currentSearch: string, route: CombatDesignerModuleRoute): string {
  const params = new URLSearchParams(currentSearch); params.set("view", route.view);
  if (route.skill) params.set("skill", SLOT_TO_SKILL_QUERY[route.skill]); else params.delete("skill");
  if (route.focus && SAFE_FOCUS.test(route.focus)) params.set("focus", route.focus); else params.delete("focus");
  return params.toString();
}
