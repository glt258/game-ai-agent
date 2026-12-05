import assert from "node:assert/strict";
import test from "node:test";

import {
  combatDesignerModuleSearch,
  parseCombatDesignerModuleRoute,
} from "../features/combat-designer/module-navigation";

test("module route keeps the selected role and draft while switching views", () => {
  const current = "character_id=char_office_006&draft_id=draft-23&view=review&skill=sk-q";
  const route = parseCombatDesignerModuleRoute(current);
  const next = combatDesignerModuleSearch(current, {...route, view: "repair", from: "review", focus: "skills.q.typed_mechanic.actions[0]"});
  const params = new URLSearchParams(next);

  assert.equal(params.get("character_id"), "char_office_006");
  assert.equal(params.get("draft_id"), "draft-23");
  assert.equal(params.get("view"), "repair");
  assert.equal(params.get("skill"), "sk-q");
  assert.equal(params.get("focus"), "skills.q.typed_mechanic.actions[0]");
  assert.equal(params.get("from"), "review");

  const c5Focus = combatDesignerModuleSearch(current, {
    ...route,
    view: "review",
    focus: "numeric.constellations[4].effect",
  });
  assert.equal(
    parseCombatDesignerModuleRoute(c5Focus).focus,
    "numeric.constellations[4].effect",
  );
});

test("known skill aliases normalize and invalid presentation parameters degrade safely", () => {
  assert.equal(parseCombatDesignerModuleRoute("character_id=char_a").view, "skill_editor");
  assert.equal(parseCombatDesignerModuleRoute("view=review&skill=sk-basic").skill, "basic_attack");
  assert.deepEqual(parseCombatDesignerModuleRoute("view=delete&skill=missing&focus=%3Cscript%3E&from=unknown"), {
    view: "overview",
    skill: null,
    focus: null,
    from: null,
    intent: null,
  });
});

test("route serialization removes a cleared issue focus without touching business identifiers", () => {
  const current = "character_id=char_a&draft_id=draft_b&view=repair&skill=sk-e&focus=issue-1&from=review";
  const next = combatDesignerModuleSearch(current, {
    view: "review",
    skill: "e",
    focus: null,
    from: "repair",
    intent: null,
  });
  const params = new URLSearchParams(next);

  assert.equal(params.get("character_id"), "char_a");
  assert.equal(params.get("draft_id"), "draft_b");
  assert.equal(params.get("view"), "review");
  assert.equal(params.get("skill"), "sk-e");
  assert.equal(params.has("focus"), false);
  assert.equal(params.get("from"), "repair");
});

test("repair route preserves a namespaced root-cause group focus across refresh", () => {
  const focus = "draft:decision-target:constellation_c5_layer";
  const current = "character_id=char_office_006&draft_id=draft-26&view=repair";
  const search = combatDesignerModuleSearch(current, {
    view: "repair",
    skill: "q",
    focus,
    from: "review",
    intent: null,
  });

  assert.equal(parseCombatDesignerModuleRoute(search).focus, focus);
  assert.equal(parseCombatDesignerModuleRoute(search).skill, "q");
  assert.equal(new URLSearchParams(search).get("draft_id"), "draft-26");
});

test("skill redesign intent stays bound to the selected character and Draft across route reads", () => {
  const current = "character_id=char_a&draft_id=draft_b&view=overview&from=studio";
  const route = parseCombatDesignerModuleRoute(current);
  const search = combatDesignerModuleSearch(current, {
    ...route,
    view: "generation",
    intent: "redesign_skills",
  });
  const parsed = parseCombatDesignerModuleRoute(search);
  const params = new URLSearchParams(search);

  assert.equal(params.get("character_id"), "char_a");
  assert.equal(params.get("draft_id"), "draft_b");
  assert.equal(params.get("view"), "generation");
  assert.equal(params.get("from"), "studio");
  assert.equal(parsed.intent, "redesign_skills");

  const cleared = combatDesignerModuleSearch(search, {...parsed, view: "overview", intent: null});
  assert.equal(new URLSearchParams(cleared).has("intent"), false);
});

test("shared product tabs support skill editing and existing growth tools", () => {
  for (const view of ["skill_editor", "growth", "logic", "simulation", "evaluation"] as const) {
    const search = combatDesignerModuleSearch("character_id=char_office_006&draft_id=draft-23", {
      view,
      skill: null,
      focus: null,
      from: null,
      intent: null,
    });
    assert.equal(parseCombatDesignerModuleRoute(search).view, view);
    assert.equal(new URLSearchParams(search).get("draft_id"), "draft-23");
  }
});
