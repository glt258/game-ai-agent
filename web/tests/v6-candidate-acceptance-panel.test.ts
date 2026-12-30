import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {test} from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import type {CombatDesignerGenerationRun} from "../lib/api/combat-designer-types";

// Node's component renderer does not run Next's CSS loader.
const load = createRequire(import.meta.url);
const previousCssLoader = load.extensions[".css"];
load.extensions[".css"] = () => undefined;
const {V6CandidateAcceptancePanel} = load("../features/combat-designer/V6CandidateAcceptancePanel.tsx") as typeof import("../features/combat-designer/V6CandidateAcceptancePanel");
if (previousCssLoader) load.extensions[".css"] = previousCssLoader;
else delete load.extensions[".css"];

function renderCandidate(calibrated: boolean, fromCompiler = false) {
  const damage = {target_id: "e_hit", authoring_id: "e_hit", unit: "multiplier", value: "1.2"};
  const fixed = {target_id: "e_cd", authoring_id: "e_cd", unit: "seconds", value: "8"};
  const run = {
    run_id: "local-test", status: "SUCCEEDED", generation_contract: "combat_designer_v6_unified",
    audits: [], skill_proposal: {skills: {e: {name: "折返", description: "沿原路再次冲刺。"}}},
    final_kit: {display_name: "合成角色", skills: {
      r: {status: "NO_SKILL"},
      e: {
        modes: {alt: {effects: [{details: {numeric_value_key: "e_hit", multiplier_key: "alt_damage"}}]}},
        level_scaling: {alt_damage: Array.from({length: 15}, (_, i) => 100 + i)},
      },
    },
      constellations: [{id: "C3", effect: "普通攻击、E 技能和 Q 技能的等级分别提高 3 级。"}]},
    integrated_numeric_design: {
      status: calibrated ? "CALIBRATED" : "INITIAL_DESIGN_READY",
      candidate_targets: [
        {key: "e_hit", field_path: "skills.e.hit", skill_slot: "e", action_kind: "damage"},
        {key: "e_cd", field_path: "skills.e.cooldown_seconds", skill_slot: "e"},
      ],
      initial: {proposal: {values: [damage, fixed], constellations: [{id: "C3", name: "精进", effect: ""}]}},
      calibrated: calibrated ? {proposal: {values: [
        {...damage, value: "1.75", level_values: fromCompiler ? [] : Array.from({length: 15}, (_, index) => String(1.75 + index))},
      ]}} : null,
    },
  } as unknown as CombatDesignerGenerationRun;
  return renderToStaticMarkup(createElement(V6CandidateAcceptancePanel, {
    run, expectedDraftId: null, expectedDraftRevision: null, hasUnboundAuthoringDrafts: false,
    numericTargets: [], currentDraft: null, currentDraftIssues: [],
    onLocateNumericTarget() {}, onApplied() {}, onActivateRun() {},
  }));
}

test("full review selects available calibrated values and displays genuine growth and compiled C3", () => {
  const html = renderCandidate(true);
  assert.match(html, /合成角色/);
  assert.match(html, /折返/);
  assert.match(html, /value="1.75"/);
  assert.match(html, /12 级[^<]*12.75/);
  assert.match(html, /15 级[^<]*15.75/);
  assert.match(html, /普通攻击、E 技能和 Q 技能的等级分别提高 3 级/);
  assert.doesNotMatch(html, /命座效果尚未确定/);
  const uncalibrated = html.split('data-testid="v6-numeric-row-e_cd"')[1].split("</tr>")[0];
  assert.match(uncalibrated, /value="INITIAL" selected=""/);
});

test("initial-only reviews do not fabricate missing curves or enable calibration", () => {
  const html = renderCandidate(false);
  assert.match(html, /value="1.2"/);
  assert.doesNotMatch(html, /12 级|15 级/);
  assert.match(html, /value="CALIBRATED" disabled=""/);
});

test("compiled mode-specific growth is used only for the matching calibrated target", () => {
  const html = renderCandidate(true, true);
  const hit = html.split('data-testid="v6-numeric-row-e_hit"')[1].split("</tr>")[0];
  const cooldown = html.split('data-testid="v6-numeric-row-e_cd"')[1].split("</tr>")[0];
  assert.match(hit, /12 级[^<]*111/);
  assert.match(hit, /15 级[^<]*114/);
  assert.doesNotMatch(cooldown, /12 级|15 级/);
});
