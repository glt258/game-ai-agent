import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS,
  DEFAULT_STAGE_TIMEOUT_SECONDS,
  validateGenerationTimeout,
} from "../features/character-studio/character-generation-timeouts";

test("default timeout mode restores the default stage windows and total", () => {
  const result = validateGenerationTimeout({
    mode: "default",
    stageSeconds: {
      concept_search: "0",
      concept_selector: "999",
      planner: "",
      generator: "1.5",
    },
    totalSeconds: "0",
  });
  assert.equal(result.error, null);
  assert.deepEqual(result.parsed, {
    mode: "default",
    stageSeconds: {...DEFAULT_STAGE_TIMEOUT_SECONDS},
    totalSeconds: null,
  });
});

test("custom timeout accepts four stage values and a total even when stages sum higher", () => {
  const result = validateGenerationTimeout({
    mode: "custom",
    stageSeconds: {
      concept_search: "210",
      concept_selector: "90",
      planner: "120",
      generator: "180",
    },
    totalSeconds: String(DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS),
  });
  assert.equal(result.error, null);
  assert.deepEqual(result.parsed, {
    mode: "custom",
    stageSeconds: {
      concept_search: 210,
      concept_selector: 90,
      planner: 120,
      generator: 180,
    },
    totalSeconds: DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS,
  });
});

test("custom timeout reports the field and allowed range for invalid input", () => {
  const stageCases: Array<[keyof typeof DEFAULT_STAGE_TIMEOUT_SECONDS, string, RegExp]> = [
    ["concept_search", "0", /角色构思.*1.*300/],
    ["concept_selector", "301", /方向筛选.*1.*300/],
    ["planner", "12.5", /角色规划.*1.*300/],
    ["generator", "", /正文生成.*1.*300/],
  ];
  for (const [stage, value, expectation] of stageCases) {
    const result = validateGenerationTimeout({
      mode: "custom",
      stageSeconds: {
        ...DEFAULT_STAGE_TIMEOUT_SECONDS,
        [stage]: value,
      },
      totalSeconds: "600",
    });
    assert.equal(result.parsed, null);
    assert.match(result.error ?? "", expectation);
  }

  for (const [value, expectation] of [
    ["0", /整轮任务等待上限.*1.*600/],
    ["601", /整轮任务等待上限.*1.*600/],
    ["1.5", /整轮任务等待上限.*1.*600/],
    ["", /整轮任务等待上限.*1.*600/],
  ] as Array<[string, RegExp]>) {
    const result = validateGenerationTimeout({
      mode: "custom",
      stageSeconds: {...DEFAULT_STAGE_TIMEOUT_SECONDS},
      totalSeconds: value,
    });
    assert.equal(result.parsed, null);
    assert.match(result.error ?? "", expectation);
  }
});
