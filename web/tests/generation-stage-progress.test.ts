import assert from "node:assert/strict";
import test from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";

import {
  STAGE_FILL_CEILING,
  formatElapsed,
  generationStages,
  resolveStageIndex,
  stageAriaValueText,
  stageFillRatio,
  stageSnapshot,
} from "../features/character-studio/generation-stage-progress";
import {GenerationStageBar} from "../features/character-studio/components/CharacterDraftProposalWorkspace";

function visibleText(html: string): string {
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

test("new generation exposes five stages and switching exposes two", () => {
  assert.equal(generationStages(false).length, 5);
  assert.equal(generationStages(true).length, 2);
  assert.deepEqual(generationStages(true).map((stage) => stage.id), ["planner", "generator"]);
});

test("preparation phases sit before the first stage", () => {
  const stages = generationStages(false);
  assert.equal(resolveStageIndex("request_validation", stages), -1);
  assert.equal(resolveStageIndex("v2_generation", stages), -1);
  assert.equal(resolveStageIndex("concept_search", stages), 0);
  assert.equal(resolveStageIndex("planner", stages), 2);
  assert.equal(resolveStageIndex("unreported_phase", stages), null);
});

test("the current stage is highlighted, finished stages are full, later stages stay empty", () => {
  const snapshot = stageSnapshot({
    status: "RUNNING",
    phase: "planner",
    switching: false,
    enteredAt: 0,
    startedAt: 0,
    now: 1_000,
    reachedIndex: 2,
  });

  assert.equal(snapshot.stages.length, 5);
  assert.equal(snapshot.activeIndex, 2);
  assert.deepEqual(snapshot.fill.slice(0, 2), [1, 1]);
  assert.ok(snapshot.fill[2] > 0 && snapshot.fill[2] < 0.1);
  assert.deepEqual(snapshot.fill.slice(3), [0, 0]);
  assert.equal(snapshot.stageLabel, "规划设定与命名");
});

test("in-stage fill never passes the ceiling no matter how long the phase runs", () => {
  const snapshot = stageSnapshot({
    status: "RUNNING",
    phase: "planner",
    switching: false,
    enteredAt: 0,
    startedAt: 0,
    now: 60 * 60 * 1000,
    reachedIndex: 2,
  });
  assert.ok(snapshot.fill[2] <= STAGE_FILL_CEILING);
  assert.equal(stageFillRatio(1e12, 24_000), STAGE_FILL_CEILING);
  assert.equal(stageFillRatio(-5, 24_000), 0);
});

test("advancing the phase fills the finished stage immediately", () => {
  const atPlanner = stageSnapshot({
    status: "RUNNING",
    phase: "planner",
    switching: false,
    enteredAt: 0,
    startedAt: 0,
    now: 20_000,
    reachedIndex: 2,
  });
  assert.ok(atPlanner.fill[2] > 0.5 && atPlanner.fill[2] < STAGE_FILL_CEILING);

  const atGenerator = stageSnapshot({
    status: "RUNNING",
    phase: "generator",
    switching: false,
    enteredAt: 20_000,
    startedAt: 0,
    now: 20_000,
    reachedIndex: 2,
  });
  assert.equal(atGenerator.activeIndex, 3);
  assert.equal(atGenerator.fill[2], 1);
  assert.equal(atGenerator.fill[3], 0);
});

test("a regressed or unknown phase never walks the bar backwards", () => {
  const regression = stageSnapshot({
    status: "RUNNING",
    phase: "selector",
    switching: false,
    enteredAt: 30_000,
    startedAt: 0,
    now: 31_000,
    reachedIndex: 3,
  });
  assert.equal(regression.activeIndex, 3);

  const unknown = stageSnapshot({
    status: "RUNNING",
    phase: "something_new",
    switching: false,
    enteredAt: 30_000,
    startedAt: 0,
    now: 31_000,
    reachedIndex: 2,
  });
  assert.equal(unknown.activeIndex, 2);
});

test("a pending job lights no stage and keeps the queue copy", () => {
  const snapshot = stageSnapshot({
    status: "PENDING",
    phase: null,
    switching: false,
    enteredAt: 0,
    startedAt: 0,
    now: 5_000,
    reachedIndex: 0,
  });
  assert.equal(snapshot.pending, true);
  assert.equal(snapshot.activeIndex, -1);
  assert.deepEqual(snapshot.fill, [0, 0, 0, 0, 0]);
  assert.ok(stageAriaValueText(snapshot).includes("排队"));
});

test("the bar exposes a step description, never a percentage value", () => {
  const snapshot = stageSnapshot({
    status: "RUNNING",
    phase: "planner",
    switching: false,
    enteredAt: 0,
    startedAt: 0,
    now: 12_000,
    reachedIndex: 2,
  });
  const html = renderToStaticMarkup(createElement(GenerationStageBar, {snapshot}));

  assert.ok(html.includes('role="progressbar"'));
  assert.ok(html.includes("第 3 步，共 5 步：规划设定与命名"));
  assert.ok(!html.includes("aria-valuenow"));

  const text = visibleText(html);
  assert.ok(!/\d+%/.test(text), `unexpected percentage text: ${text}`);
  assert.ok(text.includes("已用 0:12"));
  assert.ok(text.includes("总用时 0:12"));
});

test("reduced motion drops the sweep overlay but keeps stages and timing", () => {
  const snapshot = stageSnapshot({
    status: "RUNNING",
    phase: "generator",
    switching: false,
    enteredAt: 0,
    startedAt: 0,
    now: 9_000,
    reachedIndex: 3,
  });
  const animated = renderToStaticMarkup(createElement(GenerationStageBar, {snapshot}));
  const reduced = renderToStaticMarkup(createElement(GenerationStageBar, {snapshot, reduceMotion: true}));

  assert.ok(animated.includes("concept-stage-sweep"));
  assert.ok(!reduced.includes("concept-stage-sweep"));
  assert.ok(visibleText(reduced).includes("生成提案"));
  assert.ok(visibleText(reduced).includes("已用 0:09"));
});

test("elapsed time uses minutes and seconds only", () => {
  assert.equal(formatElapsed(0), "0:00");
  assert.equal(formatElapsed(9_400), "0:09");
  assert.equal(formatElapsed(125_000), "2:05");
});
