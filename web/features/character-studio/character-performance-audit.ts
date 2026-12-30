import type {ModelInvocation} from "../../lib/api/types";
import {
  CHARACTER_V2_STAGES,
  stageIdForInvocation,
  stageLabelForInvocation,
} from "./invocation-stage-routes";

export interface CharacterPerformanceStageRow {
  rowKey: string;
  stage: string;
  label: string;
  routeRole: string;
  routeLabel: string;
  failoverTrigger: string | null;
  outcome: string;
  model: string;
  attemptTimeoutMs: number | null;
  totalLatencyMs: number | null;
  sharePercent: number | null;
  inputTokens: number | null;
  cachedInputTokens: number | null;
  cacheHitPercent: number | null;
  visibleOutputTokens: number | null;
  reasoningTokens: number | null;
  retryCount: number;
  effectiveMaxOutputTokens: number | null;
  thinkingModeLabel: string;
  invocationCount: number;
}

export interface CharacterPerformanceAudit {
  rows: CharacterPerformanceStageRow[];
  totalLatencyMs: number | null;
  totalInputTokens: number | null;
  totalCachedInputTokens: number | null;
  totalVisibleOutputTokens: number | null;
  totalReasoningTokens: number | null;
  totalRetryCount: number;
  totalOutputTokens: number | null;
  shareSummary: Array<{label: string; sharePercent: number}>;
}

function finiteNonNegative(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function sumKnown(values: Array<number | null | undefined>): number | null {
  const known = values
    .map(finiteNonNegative)
    .filter((value): value is number => value !== null);
  return known.length === 0 ? null : known.reduce((total, value) => total + value, 0);
}

function displayThinkingMode(invocation: ModelInvocation): string {
  const thinking = invocation.effective_thinking_mode;
  const effort = invocation.effective_reasoning_effort;
  if (thinking === "disabled") return "关闭额外思考";
  if (thinking === "enabled") {
    return effort ? `开启推理（${effort}）` : "开启额外思考（无强度分档）";
  }
  if (thinking === "provider_default") return "服务商默认（未受控）";
  if (thinking === "not_applicable") return "普通生成（不支持推理参数）";
  if (thinking === "unsupported") return "不支持推理参数";
  if (effort) return `推理强度 ${effort}`;
  return "未报告";
}

export function formatMaybeTokens(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? String(value) : "未报告";
}

export function formatMaybeShare(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)}%`;
}

export function buildCharacterPerformanceAudit(
  invocations: readonly ModelInvocation[],
): CharacterPerformanceAudit {
  const stageOrder: string[] = CHARACTER_V2_STAGES.map((item) => item.id);
  const stages: string[] = [];
  const rowGroups: Array<{stage: string; groupKey: string}> = [];
  const grouped = new Map<string, ModelInvocation[]>();
  for (const invocation of invocations) {
    const stage = stageIdForInvocation(invocation) ?? `other:${invocation.purpose || "unknown"}`;
    const routeRole = invocation.route_role ?? "PRIMARY";
    const groupKey = `${stage}|${routeRole}|${invocation.provider}|${invocation.model}|${invocation.outcome}`;
    if (!grouped.has(groupKey)) {
      grouped.set(groupKey, []);
      rowGroups.push({stage, groupKey});
      if (!stageOrder.includes(stage)) stages.push(stage);
    }
    grouped.get(groupKey)?.push(invocation);
  }
  const stageIndex = new Map<string, number>();
  [...stageOrder, ...stages].forEach((stage, index) => stageIndex.set(stage, index));
  const orderedGroups = [...rowGroups].sort((left, right) => {
    const stageDifference = (stageIndex.get(left.stage) ?? 999) - (stageIndex.get(right.stage) ?? 999);
    if (stageDifference !== 0) return stageDifference;
    const leftRole = grouped.get(left.groupKey)?.[0]?.route_role ?? "PRIMARY";
    const rightRole = grouped.get(right.groupKey)?.[0]?.route_role ?? "PRIMARY";
    if (leftRole !== rightRole) return leftRole === "PRIMARY" ? -1 : 1;
    return 0;
  });
  const latencyValues = invocations.map((item) => finiteNonNegative(item.latency_ms));
  const totalLatencyMs = sumKnown(latencyValues);
  const rows: CharacterPerformanceStageRow[] = orderedGroups.map(({stage, groupKey}) => {
    const items = grouped.get(groupKey) ?? [];
    const first = items[0];
    const last = items[items.length - 1];
    const latency = sumKnown(items.map((item) => item.latency_ms));
    const inputTokens = sumKnown(items.map((item) => item.usage?.input_tokens));
    const cachedInputTokens = sumKnown(items.map((item) => item.usage?.cached_input_tokens));
    const visibleOutputTokens = sumKnown(items.map((item) => item.usage?.visible_output_tokens));
    const reasoningTokens = sumKnown(items.map((item) => item.usage?.reasoning_tokens));
    const maxOutputTokens = finiteNonNegative(last?.effective_max_output_tokens);
    const thinkingLabel = displayThinkingMode(last ?? first);
    const routeRole = first?.route_role ?? "PRIMARY";
    return {
      rowKey: groupKey,
      stage,
      label: stageLabelForInvocation(last ?? first),
      routeRole,
      routeLabel: routeRole === "FALLBACK" ? "备用模型" : "主模型",
      failoverTrigger: first?.failover_trigger ?? last?.failover_trigger ?? null,
      outcome: last?.outcome ?? "unknown",
      model: `${first?.provider ?? "未报告"} / ${first?.model ?? "未报告"}`,
      attemptTimeoutMs: finiteNonNegative(
        last?.attempts.at(-1)?.effective_attempt_timeout_ms,
      ),
      totalLatencyMs: latency,
      sharePercent:
        latency !== null && totalLatencyMs !== null && totalLatencyMs > 0
          ? (latency / totalLatencyMs) * 100
          : null,
      inputTokens,
      cachedInputTokens,
      cacheHitPercent:
        inputTokens !== null && inputTokens > 0 && cachedInputTokens !== null
          ? (cachedInputTokens / inputTokens) * 100
          : null,
      visibleOutputTokens,
      reasoningTokens,
      retryCount: items.reduce((total, item) => {
        const retries = finiteNonNegative(item.retry_count);
        return total + (retries ?? 0);
      }, 0),
      effectiveMaxOutputTokens: maxOutputTokens,
      thinkingModeLabel: maxOutputTokens !== null
        ? `${thinkingLabel} · 预算 ${maxOutputTokens} tokens`
        : last?.effective_thinking_mode === "provider_default"
          ? thinkingLabel + " · 服务商默认上限"
          : thinkingLabel,
      invocationCount: items.length,
    };
  });
  return {
    rows,
    totalLatencyMs,
    totalInputTokens: sumKnown(invocations.map((item) => item.usage?.input_tokens)),
    totalCachedInputTokens: sumKnown(invocations.map((item) => item.usage?.cached_input_tokens)),
    totalVisibleOutputTokens: sumKnown(invocations.map((item) => item.usage?.visible_output_tokens)),
    totalReasoningTokens: sumKnown(invocations.map((item) => item.usage?.reasoning_tokens)),
    totalRetryCount: invocations.reduce((total, item) => {
      const retries = finiteNonNegative(item.retry_count);
      return total + (retries ?? 0);
    }, 0),
    totalOutputTokens: sumKnown(invocations.map((item) => item.usage?.output_tokens)),
    shareSummary: rows
      .filter((row): row is CharacterPerformanceStageRow & {sharePercent: number} => row.sharePercent !== null)
      .map((row) => ({label: row.label, sharePercent: row.sharePercent})),
  };
}
