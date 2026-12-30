import type {ApiClientError} from "../../../lib/api/client";

interface ErrorNoticeProps {
  error: ApiClientError | null;
  onRetry: () => void;
  actionLabel?: string;
}

const RATE_LIMIT_LABELS: Record<string, string> = {
  REQUEST_RATE_LIMIT: "请求频率限流",
  TOKEN_RATE_LIMIT: "Token 速率限流",
  CONCURRENCY_LIMIT: "并发请求限流",
  QUOTA_EXHAUSTED: "额度已用尽",
  INSUFFICIENT_BALANCE: "账户余额不足",
  PROVIDER_CAPACITY_LIMIT: "服务商容量不足",
  UNKNOWN_RATE_LIMIT: "未分类限流",
};

const PHASE_LABELS: Record<string, string> = {
  request_validation: "请求校验",
  v2_generation: "V2 生成流程",
  concept_search: "候选方向生成",
  selector: "方向筛选",
  planner: "规划设定",
  "planner.naming": "规划命名校验",
  generator: "提案生成",
  repair: "自动修正",
  canon_check: "世界观检查",
  evaluation: "设计检查",
  response_mapping: "响应整理",
};

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function waitText(seconds: number | null): string | null {
  if (seconds === null) return null;
  if (seconds <= 0) return "可立即重试";
  return `约 ${Math.ceil(seconds)} 秒`;
}

function phaseText(phase: string | null): string | null {
  if (!phase) return null;
  const label = PHASE_LABELS[phase];
  return label ? `${label}（${phase}）` : phase;
}

export function ErrorNotice({error, onRetry, actionLabel = "重新生成"}: ErrorNoticeProps) {
  if (!error) {
    return null;
  }
  const body = error.payload.error;
  const details = body.details;
  const invocations = body.audit?.model_invocations ?? [];
  const latest = invocations.length > 0 ? invocations[invocations.length - 1] : null;
  const phase = asText(details.failure_phase) ?? asText(body.stage);
  const provider = asText(details.provider) ?? latest?.provider ?? null;
  const model = asText(details.model) ?? latest?.model ?? null;
  const rateLimitCategory = asText(details.rate_limit_category) ?? latest?.rate_limit_category ?? null;
  const retryAfter = asNumber(details.retry_after_seconds)
    ?? asNumber(latest?.retry_after_seconds);
  const suggestedWait = asNumber(details.suggested_wait_seconds)
    ?? asNumber(latest?.suggested_wait_seconds)
    ?? retryAfter;
  const retryCount = asNumber(details.retry_count) ?? latest?.retry_count ?? null;
  const attemptCount = asNumber(details.attempt_count)
    ?? (latest ? latest.attempts.length || latest.retry_count + 1 : null);
  const rateLimitLabel = rateLimitCategory ? RATE_LIMIT_LABELS[rateLimitCategory] ?? rateLimitCategory : null;
  const isRateLimit = body.code === "PROVIDER_RATE_LIMITED" || rateLimitCategory !== null;
  const showDiagnostics = isRateLimit || phase !== null || provider !== null || model !== null;
  return (
    <div className="notice" role="alert">
      <strong>{body.code}</strong>
      {rateLimitLabel && <p>限流原因：{rateLimitLabel}</p>}
      <p>{body.message}</p>
      {showDiagnostics && (
        <div className="notice-meta" data-testid="character-error-diagnostics-summary">
          {phase !== null && <div>实际阶段：{phaseText(phase)}</div>}
          {provider !== null && <div>Provider：{provider}</div>}
          {model !== null && <div>模型：{model}</div>}
          {isRateLimit && <div>建议等待时间：{waitText(suggestedWait) ?? "服务商未提供"}</div>}
          <div>重试次数：{retryCount ?? "未报告"}{attemptCount !== null ? `（尝试 ${attemptCount} 次）` : ""}</div>
        </div>
      )}
      <button className="button-secondary" onClick={onRetry}>{actionLabel}</button>
      <div className="notice-meta">{error.statusLabel}</div>
    </div>
  );
}
