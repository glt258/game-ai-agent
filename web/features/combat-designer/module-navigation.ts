import type {CombatSkillSlotV2} from "../../lib/api/types";

export const COMBAT_DESIGNER_MODULE_VIEWS = [
  "overview",
  "brief",
  "generation",
  "skill_editor",
  "growth",
  "logic",
  "simulation",
  "evaluation",
  "review",
  "repair",
] as const;

export type CombatDesignerModuleView = (typeof COMBAT_DESIGNER_MODULE_VIEWS)[number];
export type CombatDesignerModuleOrigin = "studio" | "review" | "repair";
export type CombatDesignerModuleIntent = "redesign_skills";

export interface CombatDesignerModuleRoute {
  view: CombatDesignerModuleView;
  skill: CombatSkillSlotV2 | null;
  focus: string | null;
  from: CombatDesignerModuleOrigin | null;
  intent: CombatDesignerModuleIntent | null;
}

const SKILL_QUERY_TO_SLOT: Record<string, CombatSkillSlotV2> = {
  "sk-basic": "basic_attack",
  basic_attack: "basic_attack",
  "sk-passive": "passive",
  passive: "passive",
  "sk-e": "e",
  e: "e",
  "sk-q": "q",
  q: "q",
  "sk-support": "support",
  support: "support",
  "sk-r": "r",
  r: "r",
};

const SLOT_TO_SKILL_QUERY: Record<CombatSkillSlotV2, string> = {
  basic_attack: "sk-basic",
  passive: "sk-passive",
  e: "sk-e",
  q: "sk-q",
  support: "sk-support",
  r: "sk-r",
};

const MODULE_ORIGINS = new Set<CombatDesignerModuleOrigin>(["studio", "review", "repair"]);
const MODULE_INTENTS = new Set<CombatDesignerModuleIntent>(["redesign_skills"]);
const SAFE_FOCUS_PATTERN = /^[A-Za-z0-9_.:\[\]\-]{1,180}$/;

function isModuleView(value: string | null): value is CombatDesignerModuleView {
  return value !== null && COMBAT_DESIGNER_MODULE_VIEWS.some((view) => view === value);
}

export function parseCombatDesignerModuleRoute(search: string): CombatDesignerModuleRoute {
  const params = new URLSearchParams(search);
  const requestedView = params.get("view");
  const rawSkill = params.get("skill");
  const rawFocus = params.get("focus");
  const rawOrigin = params.get("from");
  const rawIntent = params.get("intent");

  return {
    // Existing `/skills?...` deep links open the editor when no module view was
    // specified. An explicit but unknown view still degrades to the overview.
    view: requestedView === null
      ? "skill_editor"
      : isModuleView(requestedView) ? requestedView : "overview",
    skill: rawSkill ? SKILL_QUERY_TO_SLOT[rawSkill] ?? null : null,
    focus: rawFocus && SAFE_FOCUS_PATTERN.test(rawFocus) ? rawFocus : null,
    from: rawOrigin && MODULE_ORIGINS.has(rawOrigin as CombatDesignerModuleOrigin)
      ? rawOrigin as CombatDesignerModuleOrigin
      : null,
    intent: rawIntent && MODULE_INTENTS.has(rawIntent as CombatDesignerModuleIntent)
      ? rawIntent as CombatDesignerModuleIntent
      : null,
  };
}

export function combatDesignerModuleSearch(
  currentSearch: string,
  route: CombatDesignerModuleRoute,
): string {
  const params = new URLSearchParams(currentSearch);
  params.set("view", route.view);

  if (route.skill) params.set("skill", SLOT_TO_SKILL_QUERY[route.skill]);
  else params.delete("skill");

  if (route.focus && SAFE_FOCUS_PATTERN.test(route.focus)) params.set("focus", route.focus);
  else params.delete("focus");

  if (route.from) params.set("from", route.from);
  else params.delete("from");

  if (route.intent) params.set("intent", route.intent);
  else params.delete("intent");

  return params.toString();
}
