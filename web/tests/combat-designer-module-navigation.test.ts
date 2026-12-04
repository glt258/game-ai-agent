import assert from "node:assert/strict";
import test from "node:test";
import {combatDesignerModuleSearch, parseCombatDesignerModuleRoute} from "../features/combat-designer/module-navigation";

test("workspace navigation retains role and saved Draft identity", () => {
  const current = "character_id=char-a&draft_id=draft-a&view=review&skill=sk-q";
  const route = parseCombatDesignerModuleRoute(current);
  const params = new URLSearchParams(combatDesignerModuleSearch(current, {...route, view: "skill_editor", focus: "skills.q.typed_mechanic"}));
  assert.equal(params.get("character_id"), "char-a"); assert.equal(params.get("draft_id"), "draft-a");
  assert.equal(params.get("view"), "skill_editor"); assert.equal(params.get("skill"), "sk-q"); assert.equal(params.get("focus"), "skills.q.typed_mechanic");
});
test("legacy links default to editor and skill aliases normalize", () => {
  assert.equal(parseCombatDesignerModuleRoute("character_id=char-a&draft_id=draft-a").view, "skill_editor");
  assert.equal(parseCombatDesignerModuleRoute("view=review&skill=sk-basic").skill, "basic_attack");
});
test("invalid views and unsafe focus do not replace business identifiers", () => {
  const current = "character_id=char-a&draft_id=draft-a&view=review&focus=%3Cscript%3E";
  const route = parseCombatDesignerModuleRoute(current); assert.equal(route.focus, null);
  const params = new URLSearchParams(combatDesignerModuleSearch(current, {...route, view: "generation", skill: null, focus: null}));
  assert.equal(params.get("character_id"), "char-a"); assert.equal(params.get("draft_id"), "draft-a");
  assert.equal(params.get("view"), "generation"); assert.equal(params.has("focus"), false);
  assert.equal(parseCombatDesignerModuleRoute("view=unknown").view, "skill_editor");
});
