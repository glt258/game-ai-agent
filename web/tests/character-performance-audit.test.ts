import assert from "node:assert/strict";
import test from "node:test";

import {
  buildCharacterPerformanceAudit,
  formatMaybeShare,
  formatMaybeTokens,
} from "../features/character-studio/character-performance-audit";
import type {ModelInvocation} from "../lib/api/types";

function invocation(overrides: Partial<ModelInvocation>): ModelInvocation {
  return {
    provider: "deepseek",
    model: "deepseek-v4-pro",
    turn_number: 1,
    outcome: "success",
    latency_ms: 1000,
    retry_count: 0,
    finish_reason: "stop",
    tool_call_count: 0,
    usage: {
      input_tokens: 100,
      output_tokens: 40,
      total_tokens: 140,
      cached_input_tokens: 60,
      cache_miss_input_tokens: 40,
      visible_output_tokens: 30,
      reasoning_tokens: 10,
    },
    purpose: "character_concept_search_v2",
    response_contract: "json_object",
    provider_status_code: 200,
    provider_retryable: null,
    provider_request_id: "req_1",
    attempts: [],
    upstream_status: 200,
    upstream_error_type: null,
    upstream_error_code: null,
    upstream_error_param: null,
    effective_thinking_mode: "disabled",
    effective_reasoning_effort: null,
    effective_max_output_tokens: 5000,
    ...overrides,
  };
}

test("performance audit aggregates stage latency, share and reasoning tokens", () => {
  const audit = buildCharacterPerformanceAudit([
    invocation({latency_ms: 3000, retry_count: 1}),
    invocation({
      purpose: "character_concept_selection_v2",
      latency_ms: 1000,
      retry_count: 0,
      usage: {
        input_tokens: 50,
        output_tokens: 20,
        total_tokens: 70,
        cached_input_tokens: null,
        visible_output_tokens: null,
        reasoning_tokens: null,
      },
      effective_thinking_mode: "provider_default",
      effective_max_output_tokens: 1200,
    }),
    invocation({
      purpose: "generation",
      latency_ms: 6000,
      retry_count: 2,
      usage: null,
      effective_thinking_mode: "provider_default",
      effective_max_output_tokens: 4000,
    }),
  ]);

  assert.equal(audit.rows.length, 3);
  assert.equal(audit.totalLatencyMs, 10_000);
  assert.equal(audit.totalInputTokens, 150);
  assert.equal(audit.totalCachedInputTokens, 60);
  assert.equal(audit.totalVisibleOutputTokens, 30);
  assert.equal(audit.totalReasoningTokens, 10);
  assert.equal(audit.totalRetryCount, 3);
  assert.equal(audit.rows[0].sharePercent, 30);
  assert.equal(audit.rows[0].cacheHitPercent, 60);
  assert.match(audit.rows[0].thinkingModeLabel, /关闭额外思考/);
  assert.match(audit.rows[0].thinkingModeLabel, /预算 5000 tokens/);
  assert.match(audit.rows[1].thinkingModeLabel, /服务商默认/);
  assert.equal(audit.rows[2].inputTokens, null);
  assert.equal(audit.rows[2].visibleOutputTokens, null);
  assert.equal(audit.rows[2].sharePercent, 60);
  assert.deepEqual(
    audit.shareSummary.map((item) => Math.round(item.sharePercent)),
    [30, 10, 60],
  );
});

test("missing observability values render as unknown rather than fabricated zero", () => {
  assert.equal(formatMaybeTokens(null), "未报告");
  assert.equal(formatMaybeTokens(undefined), "未报告");
  assert.equal(formatMaybeTokens(0), "0");
  assert.equal(formatMaybeShare(null), "—");
  assert.equal(formatMaybeShare(60), "60.0%");
});

test("failover audit keeps failed primary and successful fallback cost and route rows", () => {
  const audit = buildCharacterPerformanceAudit([
    invocation({
      provider: "opencode_go",
      model: "deepseek-v4.1-flash",
      outcome: "reasoning_budget_exhausted",
      route_role: "PRIMARY",
      failover_trigger: "REASONING_BUDGET_EXHAUSTED",
      failover_count: 1,
      latency_ms: 90_000,
      usage: {
        input_tokens: 14_034,
        output_tokens: 10_000,
        total_tokens: 24_034,
        cached_input_tokens: 0,
        reasoning_tokens: 10_000,
        visible_output_tokens: 0,
      },
    }),
    invocation({
      route_role: "FALLBACK",
      failover_trigger: "REASONING_BUDGET_EXHAUSTED",
      failover_count: 1,
      purpose: "character_concept_search_v2",
      latency_ms: 10_000,
      usage: {
        input_tokens: 500,
        output_tokens: 300,
        total_tokens: 800,
        cached_input_tokens: 100,
        reasoning_tokens: 20,
        visible_output_tokens: 280,
      },
    }),
  ]);
  assert.equal(audit.rows.length, 2);
  assert.equal(audit.rows[0].routeLabel, "主模型");
  assert.equal(audit.rows[0].outcome, "reasoning_budget_exhausted");
  assert.equal(audit.rows[1].routeLabel, "备用模型");
  assert.equal(audit.rows[1].failoverTrigger, "REASONING_BUDGET_EXHAUSTED");
  assert.equal(audit.totalInputTokens, 14_534);
  assert.equal(audit.totalOutputTokens, 10_300);
  assert.equal(audit.totalReasoningTokens, 10_020);
  assert.equal(audit.totalVisibleOutputTokens, 280);
});

test("reports the provider's own output limit when no local cap was sent", () => {
  const audit = buildCharacterPerformanceAudit([invocation({
    purpose: "character_concept_search_v2",
    effective_thinking_mode: "provider_default",
    effective_max_output_tokens: null,
  })]);
  assert.match(audit.rows[0].thinkingModeLabel, /服务商默认上限/);
});

test("performance audit surfaces the effective single-attempt timeout and wait latency", () => {
  const audit = buildCharacterPerformanceAudit([invocation({
    outcome: "timeout",
    latency_ms: 239_000,
    attempts: [{
      attempt_number: 1,
      outcome: "timeout",
      latency_ms: 239_000,
      error_code: "READ_TIMEOUT",
      provider_request_id: null,
      http_status: null,
      finish_reason: null,
      usage: null,
      effective_attempt_timeout_ms: 240_000,
      attempt_latency_ms: 239_000,
      retry_stop_reason: "FULL_ATTEMPT_TIMEOUT",
    }],
  })]);
  assert.equal(audit.rows[0].attemptTimeoutMs, 240_000);
  assert.equal(audit.rows[0].totalLatencyMs, 239_000);

  const missing = buildCharacterPerformanceAudit([invocation({attempts: []})]);
  assert.equal(missing.rows[0].attemptTimeoutMs, null);
});
