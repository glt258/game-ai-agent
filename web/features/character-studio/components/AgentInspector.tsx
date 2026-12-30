import type {ApiClientError} from "../../../lib/api/client";
import type {CharacterDraftProposal, CharacterDraftProposalValidationResponse, CharacterGenerationProposalResponse, CharacterGenerationResponse, CharacterProposalReviewState, CharacterValidationResponse, LiveJobFailover, PipelineStep, SavedCharacterHistorySummary, ValidatorResult} from "../../../lib/api/types";
import {validationTarget} from "../studio-state";
import {plannerStatus, statusLabel} from "../character-planner-view";
import {
  stageLabelForInvocation,
  summarizeCharacterV2StageInvocations,
} from "../invocation-stage-routes";
import {
  buildCharacterPerformanceAudit,
  formatMaybeShare,
  formatMaybeTokens,
} from "../character-performance-audit";
import {formatTimeoutSeconds} from "../character-generation-timeouts";
import {ErrorNotice} from "./ErrorNotice";

type ValidationState = "idle" | "validating" | "passed" | "failed" | "error" | "stale";

interface AgentInspectorProps {
  result: CharacterGenerationResponse | null;
  proposalResult?: CharacterGenerationProposalResponse | null;
  proposalDraft?: CharacterDraftProposal | null;
  proposalReviewState?: CharacterProposalReviewState | null;
  proposalValidation?: CharacterDraftProposalValidationResponse | null;
  requestState: "idle" | "loading" | "success" | "error";
  error: ApiClientError | null;
  validationState: ValidationState;
  validationResult: CharacterValidationResponse | null;
  validationError: ApiClientError | null;
  validationStale: boolean;
  onRetry: () => void;
  onRetryValidation: () => void;
  history: SavedCharacterHistorySummary[];
  liveJobStatus?: "PENDING" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED" | null;
  failover?: LiveJobFailover | null;
}

function InspectorSection({title, children}: {title: string; children: React.ReactNode}) {
  return <section className="inspector-section"><div className="inspector-heading"><h2>{title}</h2></div>{children}</section>;
}

function StatusChip({status, label}: {status: string; label?: string}) {
  return <span className={`status-chip ${status}`}>{label ?? statusLabel(status)}</span>;
}

function PipelineList({pipeline}: {pipeline: PipelineStep[]}) {
  return (
    <div className="pipeline-list">
      {pipeline.map((step) => (
        <div className="pipeline-item" key={step.id}>
          <span className={`pipeline-marker ${step.status}`} aria-hidden="true" />
          <div><strong>{step.label}</strong><p>{step.detail ?? "未提供明细。"}</p></div>
          <StatusChip status={step.status} />
        </div>
      ))}
    </div>
  );
}

function ValidatorList({validators, showTargets = false}: {validators: ValidatorResult[]; showTargets?: boolean}) {
  return (
    <div className="inspector-list">
      {validators.length === 0 && <p className="column-subtitle">未返回检查发现。</p>}
      {validators.map((validator, index) => {
        const target = showTargets ? validationTarget(validator) : null;
        return (
          <div className={`validator-row ${validator.status}`} key={`${validator.name}-${validator.code ?? "summary"}-${index}`}>
            <strong>{validator.name} <StatusChip status={validator.status} /></strong>
            <p>{validator.message}</p>
            {showTargets && target && <div className="validator-target">相关内容：{target.field ? target.field : sectionLabel(target.section)}</div>}
            {showTargets && <p>此处提供检查结果；当前没有安全的字段级跳转入口。请在角色资料页打开对应区域修改。</p>}
            {(validator.code || validator.field_path) && <details>
              <summary>技术详情</summary>
              <dl>
                {validator.code && <><dt>技术代码</dt><dd>{validator.code}</dd></>}
                {validator.field_path && <><dt>原始字段路径</dt><dd>{validator.field_path}</dd></>}
              </dl>
            </details>}
          </div>
        );
      })}
    </div>
  );
}

function sectionLabel(section: string): string {
  switch (section) {
    case "identity": return "角色身份与属性";
    case "personality": return "性格";
    case "narrative": return "背景与叙事";
    case "canon": return "世界观依据";
    case "evaluation": return "设计检查";
    case "request": return "角色设计需求";
    default: return "角色方案";
  }
}

function StageRouteAudit({invocations}: {invocations: CharacterGenerationResponse["model_invocations"]}) {
  const summaries = summarizeCharacterV2StageInvocations(invocations);
  const routes = Array.from(new Set(summaries.flatMap((item) => item.routeLabels)));
  const mismatch = routes.length > 1;
  return (
    <div className="stack" data-testid="character-stage-route-audit">
      <div className="audit-row">
        <span>四阶段实际调用路由</span>
        <strong>{mismatch ? "检测到阶段路由不一致" : "统一模型"}</strong>
      </div>
      {mismatch && <p role="alert">检测到阶段路由不一致，请核对以下各阶段的 Provider / 模型。</p>}
      {summaries.map((item) => (
        <div className="audit-row" key={item.stage} data-testid={`character-stage-route-${item.stage}`}>
          <span>{item.label}</span>
          <strong>{item.called ? item.routeLabels.join("；") : "本次未调用（复用已缓存方向或跳过）"}</strong>
        </div>
      ))}
    </div>
  );
}

function PerformanceAudit({invocations}: {invocations: CharacterGenerationResponse["model_invocations"]}) {
  if (invocations.length === 0) return null;
  const audit = buildCharacterPerformanceAudit(invocations);
  return (
    <details className="technical-inspector" data-testid="character-performance-audit">
      <summary>按阶段性能审计</summary>
      <div className="technical-inspector-body">
        <div className="audit-row">
          <span>总计</span>
          <strong>
            {audit.totalLatencyMs === null ? "耗时未报告" : `${Math.round(audit.totalLatencyMs)} ms`}
            {" · "}输入 {formatMaybeTokens(audit.totalInputTokens)}
            {" · "}缓存命中 {formatMaybeTokens(audit.totalCachedInputTokens)}
            {" · "}输出 {formatMaybeTokens(audit.totalOutputTokens)}
            {" · "}可见正文 {formatMaybeTokens(audit.totalVisibleOutputTokens)}
            {" · "}推理Token {formatMaybeTokens(audit.totalReasoningTokens)}
            {" · "}重试 {audit.totalRetryCount}
          </strong>
        </div>
        {audit.shareSummary.length > 0 && (
          <p className="column-subtitle" data-testid="character-performance-share">
            阶段耗时占比：{audit.shareSummary.map((item) => `${item.label} ${formatMaybeShare(item.sharePercent)}`).join("；")}
          </p>
        )}
        <div style={{overflowX: "auto"}}>
          <table className="character-performance-audit-table">
            <thead>
              <tr>
                <th>阶段</th>
                <th>路由</th>
                <th>模型</th>
                <th>单次等待上限</th>
                <th>等待/总耗时</th>
                <th>输入</th>
                <th>缓存命中</th>
                <th>推理Token</th>
                <th>可见正文</th>
                <th>结果</th>
              </tr>
            </thead>
            <tbody>
              {audit.rows.map((row) => (
                <tr key={row.rowKey} data-testid={`character-performance-row-${row.stage}`}>
                  <td>{row.label}</td>
                  <td>{row.routeLabel}{row.failoverTrigger ? ` · ${row.failoverTrigger}` : ""}</td>
                  <td>{row.model}</td>
                  <td>{formatTimeoutSeconds(row.attemptTimeoutMs)}</td>
                  <td>
                    {row.totalLatencyMs === null
                      ? "未报告"
                      : `${Math.round(row.totalLatencyMs)} ms${row.sharePercent === null ? "" : ` (${formatMaybeShare(row.sharePercent)})`}`}
                  </td>
                  <td>{formatMaybeTokens(row.inputTokens)}</td>
                  <td>
                    {row.cachedInputTokens === null
                      ? "未报告"
                      : `${row.cachedInputTokens}${row.cacheHitPercent === null ? "" : ` (${formatMaybeShare(row.cacheHitPercent)})`}`}
                  </td>
                  <td>{formatMaybeTokens(row.reasoningTokens)}</td>
                  <td>{formatMaybeTokens(row.visibleOutputTokens)}</td>
                  <td>{row.outcome}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="column-subtitle">
          未报告的推理/缓存/首 Token 数据保持为空，不按零估算；当前非流式请求无法真实测量首 Token 时间。
        </p>
      </div>
    </details>
  );
}

function FailureDiagnostics({error}: {error: ApiClientError}) {
  const body = error.payload.error;
  const action = body.details.action_termination;
  const actionDiagnostics = action && typeof action === "object" ? action as Record<string, unknown> : null;
  const timeout = typeof body.details.timeout_source === "string" ? body.details : null;
  const invocations = body.audit?.model_invocations ?? [];
  const latest = invocations.length > 0 ? invocations[invocations.length - 1] : null;
  const attempts = latest ? latest.attempts.length || latest.retry_count + 1 : null;
  const usage = latest?.usage;
  return (
    <details className="technical-inspector" data-testid="character-failure-diagnostics">
      <summary>查看失败技术明细</summary>
      <div className="technical-inspector-body">
        <div className="audit-row"><span>安全错误码</span><strong>{body.code}</strong></div>
        {body.status_code != null && <div className="audit-row"><span>错误映射状态</span><strong>{body.status_code}</strong></div>}
        <div className="audit-row"><span>失败阶段</span><strong>{body.stage ?? "未知"}</strong></div>
        {typeof body.details.failure_phase === "string" && <div className="audit-row"><span>实际失败阶段</span><strong>{body.details.failure_phase}</strong></div>}
        {typeof body.details.validation_stage === "string" && <div className="audit-row"><span>校验环节</span><strong>{body.details.validation_stage}</strong></div>}
        {typeof body.details.exception_type === "string" && <div className="audit-row"><span>原始异常类型</span><strong>{body.details.exception_type}</strong></div>}
        {typeof body.details.validation_rule_id === "string" && <div className="audit-row"><span>命名规则 ID</span><strong>{body.details.validation_rule_id}</strong></div>}
        {typeof body.details.reason_code === "string" && <div className="audit-row"><span>失败原因码</span><strong>{body.details.reason_code}</strong></div>}
        {typeof body.details.failover_trigger === "string" && <div className="audit-row"><span>主模型故障分类</span><strong>{String(body.details.failover_trigger_label ?? body.details.failover_trigger)}</strong></div>}
        {typeof body.details.primary_provider === "string" && <div className="audit-row"><span>主模型</span><strong>{String(body.details.primary_provider)} / {String(body.details.primary_model ?? "未报告")}</strong></div>}
        {typeof body.details.fallback_provider === "string" && <div className="audit-row"><span>备用模型</span><strong>{String(body.details.fallback_provider)} / {String(body.details.fallback_model ?? "未报告")}</strong></div>}
        {typeof body.details.primary_failure_code === "string" && <div className="audit-row"><span>主模型失败原因</span><strong>{String(body.details.primary_failure_code)}</strong></div>}
        {typeof body.details.fallback_failure_code === "string" && <div className="audit-row"><span>备用模型失败原因</span><strong>{String(body.details.fallback_failure_code)}</strong></div>}
        {body.details.fallback_confirmation_required === true && <div className="audit-row"><span>故障切换确认</span><strong>等待用户确认；尚未调用备用模型</strong></div>}
        {body.details.failover_trigger === undefined && typeof body.details.cooldown_trigger === "string" && <div className="audit-row"><span>主模型冷却原因</span><strong>{String(body.details.cooldown_trigger_label ?? body.details.cooldown_trigger)}（剩余 {Math.ceil(Number(body.details.cooldown_remaining_seconds ?? 0))} 秒）</strong></div>}
        {typeof body.details.reasoning_tokens === "number" && <div className="audit-row"><span>推理 Token</span><strong>{body.details.reasoning_tokens}</strong></div>}
        {typeof body.details.visible_output_tokens === "number" && <div className="audit-row"><span>可见正文 Token</span><strong>{body.details.visible_output_tokens}</strong></div>}
        {body.details.reasoning_dominant_truncation === true && <div className="audit-row"><span>截断诊断</span><strong>推理占比极高但仍产生部分正文（非纯推理耗尽）</strong></div>}
        {typeof body.details.retry_stop_reason === "string" && <div className="audit-row"><span>停止重试原因</span><strong>{body.details.retry_stop_reason}</strong></div>}
        {typeof body.details.timeout_classification === "string" && <div className="audit-row"><span>超时分类</span><strong>{body.details.timeout_classification}</strong></div>}
        {typeof body.details.output_token_budget === "number" && <div className="audit-row"><span>阶段输出预算</span><strong>{body.details.output_token_budget} tokens</strong></div>}
        {typeof body.details.field_path === "string" && <div className="audit-row"><span>字段路径</span><strong>{body.details.field_path}</strong></div>}
        {Array.isArray(body.details.missing_fields) && <div className="audit-row"><span>缺失字段</span><strong>{body.details.missing_fields.filter((field): field is string => typeof field === "string").join(", ") || "无"}</strong></div>}
        {Array.isArray(body.details.extra_fields) && <div className="audit-row"><span>额外字段</span><strong>{body.details.extra_fields.filter((field): field is string => typeof field === "string").join(", ") || "无"}</strong></div>}
        {typeof body.details.response_contract === "string" && <div className="audit-row"><span>响应契约</span><strong>{body.details.response_contract}</strong></div>}
        {body.context_failure_reason && <div className="audit-row"><span>Context failure reason</span><strong>{body.context_failure_reason}</strong></div>}
        <div className="audit-row"><span>Provider / 模型</span><strong>{latest ? `${latest.provider} / ${latest.model}` : "未报告"}</strong></div>
        <div className="audit-row"><span>尝试 / 重试</span><strong>{attempts === null ? "未报告" : `${attempts} / ${latest?.retry_count ?? "未知"}`}</strong></div>
        <div className="audit-row"><span>Provider status</span><strong>{latest?.upstream_status ?? "未知"}</strong></div>
        {latest?.upstream_error_type && <div className="audit-row"><span>Provider error type</span><strong>{latest.upstream_error_type}</strong></div>}
        {latest?.upstream_error_code && <div className="audit-row"><span>Provider error code</span><strong>{latest.upstream_error_code}</strong></div>}
        {latest?.upstream_error_param && <div className="audit-row"><span>Provider parameter</span><strong>{latest.upstream_error_param}</strong></div>}
        {latest?.provider_request_id && <div className="audit-row"><span>Request ID</span><strong>{latest.provider_request_id}</strong></div>}
        {typeof body.details.rate_limit_category === "string" && <div className="audit-row"><span>限流分类</span><strong>{body.details.rate_limit_category}</strong></div>}
        {typeof body.details.retry_after_seconds === "number" && <div className="audit-row"><span>Retry-After</span><strong>{body.details.retry_after_seconds} 秒</strong></div>}
        {typeof body.details.suggested_wait_seconds === "number" && <div className="audit-row"><span>建议等待时间</span><strong>{body.details.suggested_wait_seconds} 秒</strong></div>}
        {invocations.length > 0 && <StageRouteAudit invocations={invocations} />}
        <div className="audit-row"><span>Provider 可重试</span><strong>{latest?.provider_retryable === null || latest?.provider_retryable === undefined ? "未知" : latest.provider_retryable ? "是" : "否"}</strong></div>
        <div className="audit-row"><span>Token 用量</span><strong>{usage ? `${usage.input_tokens ?? "?"} in / ${usage.output_tokens ?? "?"} out / ${usage.total_tokens ?? "?"} total` : "未报告"}</strong></div>
        {latest?.effective_thinking_mode && <div className="audit-row"><span>实际思考模式</span><strong>{latest.effective_thinking_mode}{latest.effective_reasoning_effort ? ` / ${latest.effective_reasoning_effort}` : ""}</strong></div>}
        {(latest?.effective_max_output_tokens != null || latest?.effective_thinking_mode === "provider_default") && (
          <div className="audit-row"><span>实际输出预算</span><strong>{latest.effective_max_output_tokens == null
            ? "服务商默认上限"
            : latest.effective_max_output_tokens + " tokens"}</strong></div>
        )}
        {timeout && <>
          <div className="audit-row"><span>Timeout source</span><strong>{String(timeout.timeout_source)}</strong></div>
          <div className="audit-row"><span>Execution phase</span><strong>{String(timeout.execution_phase ?? "未知")}</strong></div>
          <div className="audit-row"><span>Action phase / round</span><strong>{String(timeout.action_phase ?? "未知")} / {String(timeout.action_round_index ?? "未知")}</strong></div>
          <div className="audit-row"><span>Provider in flight</span><strong>{timeout.provider_call_in_flight === true ? "是" : timeout.provider_call_in_flight === false ? "否" : "未知"}</strong></div>
          <div className="audit-row"><span>Completed invocations / attempts</span><strong>{String(timeout.logical_invocations_completed ?? "未知")} / {String(timeout.provider_attempts_completed ?? "未知")}</strong></div>
          <div className="audit-row"><span>Last completed stage</span><strong>{String(timeout.last_completed_stage ?? "未知")}</strong></div>
        </>}
        {actionDiagnostics && <>
          <div className="audit-row"><span>Action phase</span><strong>{String(actionDiagnostics.action_phase ?? "未知")}</strong></div>
          <div className="audit-row"><span>Action round</span><strong>{String(actionDiagnostics.action_round_index ?? "未知")}</strong></div>
          <div className="audit-row"><span>Tool-choice semantic</span><strong>{String(actionDiagnostics.request_tool_invocation ?? "未知")}</strong></div>
          <div className="audit-row"><span>Wire tool_choice</span><strong>{String(actionDiagnostics.outbound_tool_choice ?? "absent")}</strong></div>
          <div className="audit-row"><span>Tools / tool calls</span><strong>{String(actionDiagnostics.tool_count ?? "?")} / {String(actionDiagnostics.structured_tool_call_count ?? "?")}</strong></div>
          <div className="audit-row"><span>Assistant content</span><strong>{actionDiagnostics.assistant_content_present ? `present (${String(actionDiagnostics.assistant_content_length ?? 0)} chars)` : "absent"}</strong></div>
          <div className="audit-row"><span>Finish reason</span><strong>{String(actionDiagnostics.finish_reason ?? "null")}</strong></div>
          <div className="audit-row"><span>Exact FINALIZE</span><strong>{actionDiagnostics.exact_finalize_match ? "yes" : "no"}</strong></div>
          <div className="audit-row"><span>Termination reason</span><strong>{String(actionDiagnostics.action_termination_reason ?? "未知")}</strong></div>
        </>}
      </div>
    </details>
  );
}

function ValidationInspector({state, result, error, stale, onRetry}: {state: ValidationState; result: CharacterValidationResponse | null; error: ApiClientError | null; stale: boolean; onRetry: () => void}) {
  return (
    <InspectorSection title="编辑后检查">
      <div className="validation-summary" aria-live="polite">
        {state === "validating" && <div className="loading"><span className="loading-dot" />正在检查修改…</div>}
        {state === "passed" && <div className="validation-title" role="status"><strong>修改后的方案检查通过</strong><StatusChip status="passed" /></div>}
        {state === "failed" && <div className="validation-title" role="status"><strong>修改后的方案检查未通过</strong><StatusChip status="failed" /></div>}
        {state === "stale" && <div className="stale-notice" role="status">上一次检查结果已过期。</div>}
        {state === "idle" && stale && <div className="stale-notice" role="status">上一次检查结果已过期。</div>}
        {state === "idle" && !stale && <p className="column-subtitle">编辑角色方案后，可以发起一次服务端检查。</p>}
        {state === "error" && <div className="validation-error"><strong>检查失败</strong><ErrorNotice error={error} onRetry={onRetry} actionLabel="重新检查" /></div>}
      </div>
      {result && (
        <>
          <div className="validation-counts">
            <span>结果：{statusLabel(result.summary.status)}</span>
            <span>{result.summary.failed_count} 项未通过</span>
            <span>{result.summary.warning_count} 项需关注</span>
            <span>{result.summary.validator_count} 项检查</span>
          </div>
          <div className="coverage-card">
            <strong>检查范围</strong>
            <span>结构、内容表达、需求匹配与世界观：已提供</span>
            <span>战斗检查：部分提供 · 技能影子检查：未提供</span>
          </div>
          <h3 className="inspector-subheading">检查流程</h3>
          <PipelineList pipeline={result.pipeline} />
          <h3 className="inspector-subheading">检查结果</h3>
          <ValidatorList validators={result.validators} showTargets />
          <h3 className="inspector-subheading">世界观检查结果</h3>
          <div className="canon-summary">
              <div className="audit-row"><span>状态</span><strong><StatusChip status={result.canon.status} /></strong></div>
            <div className="audit-row"><span>错误 / 需关注 / 提示</span><strong>{result.canon.summary.errors} / {result.canon.summary.warnings} / {result.canon.summary.infos}</strong></div>
            <div className="audit-row"><span>已检查来源</span><strong>{result.canon.checked_source_ids.join(", ") || "无"}</strong></div>
          </div>
        </>
      )}
    </InspectorSection>
  );
}

export function AgentInspector({result: suppliedResult, proposalResult: suppliedProposal, proposalDraft: suppliedProposalDraft, proposalReviewState, proposalValidation, requestState, error, validationState, validationResult, validationError, validationStale, onRetry, onRetryValidation, history, liveJobStatus, failover}: AgentInspectorProps) {
  // Checks belong to a successful generation response, never a previous run.
  const result = requestState === "success" ? suppliedResult : null;
  const proposal = requestState === "success" ? suppliedProposal ?? null : null;
  const proposalDraft = proposal ? suppliedProposalDraft ?? proposal.proposal : null;
  const proposalReviewStatus = proposalReviewState ?? proposalDraft?.review_status;
  const proposalValidationResult = proposalValidation?.validation ?? null;
  const invocations = result?.model_invocations ?? [];
  const status = result?.status
    ?? (proposalReviewStatus === "VALIDATED"
      ? "completed"
      : proposalReviewStatus === "REJECTED"
        ? "rejected"
        : proposal?.status)
    ?? (requestState === "loading" ? "loading" : requestState === "error" ? "failed" : "idle");
  const statusLabelText = proposalReviewStatus === "VALIDATED"
    ? "正式校验通过"
    : proposalReviewStatus === "REJECTED"
      ? "提案已拒绝"
      : proposal
        ? "提案待人工审核"
        : undefined;
  const evaluationStatus = plannerStatus(result?.pipeline.find((step) => step.id === "evaluation")?.status);
  const canonStatus = plannerStatus(result?.pipeline.find((step) => step.id === "canon")?.status);
  const proposalEvaluationStatus = proposalValidationResult
    ? plannerStatus(proposalValidationResult.status)
    : "未运行";
  const proposalCanonStatus = proposalValidationResult
    ? proposalValidationResult.canon.status === "warning"
      ? "需关注"
      : plannerStatus(proposalValidationResult.canon.status)
    : proposalDraft?.canon_status === "PASSED"
      ? "通过"
      : proposalDraft?.canon_status === "FAILED"
        ? "未通过"
        : "未运行";
  const proposalTasteFindings = proposal?.validators.filter((item) =>
    item.name === "urban_taste_guard"
    // Direction review explains why a batch reads as one operating template or
    // never left the job, so it belongs in the visible design-check column.
    || item.name === "concept_direction_review"
    || item.code === "META_GAME_TERMINOLOGY_LEAK",
  ).filter((item) => item.code !== "SLOP.META_GAME_TERMINOLOGY_LEAK"
    || proposalDraft?.field_issues.some((issue) =>
      issue.code === "META_GAME_TERMINOLOGY_LEAK" && issue.field_path === item.field_path,
    ),
  ) ?? [];
  return (
    <aside className="column column-right" aria-label="设计检查">
      <h1 className="column-title">设计检查</h1>
      <p className="column-subtitle">查看角色方案的生成状态、设计检查和世界观检查。</p>

      <InspectorSection title="生成状态">
        {requestState === "loading" ? <div className="loading"><span className="loading-dot" />{liveJobStatus === "PENDING" ? "正在等待模型任务…" : liveJobStatus === "RUNNING" ? "正在生成角色方案…" : "正在准备角色方案…"}</div> : <StatusChip status={status} label={statusLabelText ?? (status === "completed" ? "草案已生成" : status === "review_required" ? "提案待人工审核" : status === "rejected" ? "提案已拒绝" : undefined)} />}
        {requestState === "loading" && failover && failover.state !== "CONFIRMATION_REQUIRED" && (
          <div className="stack" data-testid="live-failover-status" role="status">
            <p className="column-subtitle">
              主模型 {failover.primary_provider ?? "未报告"} / {failover.primary_model ?? "未报告"} 失败：{failover.trigger_label ?? failover.trigger ?? "服务异常"}
              {typeof failover.reason === "string" && failover.reason.includes("推理") ? `（${failover.reason}）` : ""}
            </p>
            {failover.state === "FAILED" ? (
              <p role="alert">备用模型也失败：{failover.reason ?? failover.fallback_failure_code ?? "未报告"}。系统已停止，不会循环切换。</p>
            ) : (
              <p className="column-subtitle">
                正在切换至备用模型 {failover.fallback_provider ?? "未报告"} / {failover.fallback_model ?? "未报告"}
                {failover.state === "COMPLETED" ? "（已由备用模型完成）" : "，正在重新执行当前阶段…"}
              </p>
            )}
          </div>
        )}
        {requestState === "error" && error?.payload.error.code === "FALLBACK_CONFIRMATION_REQUIRED" && (
          <div className="stale-notice" role="status" data-testid="fallback-confirmation-required">
            主模型失败，系统尚未调用备用模型。请在生成任务中心确认“使用备用模型继续”或“取消本次生成”；切换不会清空已生成的提案和候选方向。
          </div>
        )}
        {result && <p className="column-subtitle">草案生成状态与设计检查、世界观检查分别判定。</p>}
        {proposal && <p className="column-subtitle">{proposalReviewStatus === "VALIDATED" ? "人工审核已通过。正式角色状态见草稿顶部。" : "当前是待审提案；正式草案、世界观检查和设计评估需在人工补充后提交。"}</p>}
        {requestState === "idle" && <p className="column-subtitle" style={{margin: "10px 0 0"}}>尚未生成方案。</p>}
        {requestState === "error" && <div style={{marginTop: "12px"}}><ErrorNotice error={error} onRetry={onRetry} actionLabel="重新生成" />{error && <FailureDiagnostics error={error} />}</div>}
      </InspectorSection>

      {result && (
        <>
          <InspectorSection title="检查结论">
            <div className="planner-check-grid"><div className={`planner-check-card ${evaluationStatus === "通过" ? "passed" : evaluationStatus === "未通过" ? "failed" : "unavailable"}`}><span>设计检查</span><strong>{evaluationStatus}</strong></div><div className={`planner-check-card ${canonStatus === "通过" ? "passed" : canonStatus === "未通过" ? "failed" : "unavailable"}`}><span>世界观检查</span><strong>{canonStatus}</strong></div><div className="planner-check-card"><span>自动修正</span><strong>{statusLabel(result.repair.status)}</strong></div></div>
          </InspectorSection>
          <details className="technical-inspector"><summary>查看生成与检查明细</summary>
            <div className="technical-inspector-body">
              <InspectorSection title="原始生成流程"><PipelineList pipeline={result.pipeline} /></InspectorSection>
              <InspectorSection title="生成检查项"><ValidatorList validators={result.validators} /></InspectorSection>
              <InspectorSection title="自动修正">
                <div className="audit-row"><span>状态</span><strong><StatusChip status={result.repair.status} /></strong></div>
                <div className="audit-row"><span>是否执行</span><strong>{result.repair.repair_performed ? "已执行" : "无需修正"}</strong></div>
                {result.repair.changed_fields.length > 0 && <div className="audit-row"><span>修改字段</span><strong>{result.repair.changed_fields.join(", ")}</strong></div>}
              </InspectorSection>
              <InspectorSection title="模型调用记录">
                <StageRouteAudit invocations={invocations} />
                {invocations.length === 0 ? <p className="column-subtitle" style={{margin: 0}}>没有可用的调用记录。</p> : invocations.map((invocation, index) => (
                  <div className="stack" key={`${invocation.purpose}-${index}`}>
                    <div className="audit-row"><span>阶段</span><strong>{stageLabelForInvocation(invocation)}</strong></div>
                    <div className="audit-row"><span>Provider / 模型</span><strong>{invocation.provider} / {invocation.model}</strong></div>
                    <div className="audit-row"><span>用途</span><strong>{invocation.purpose}</strong></div>
                    <div className="audit-row"><span>结果</span><strong>{invocation.outcome}</strong></div>
                    <div className="audit-row"><span>延迟 / 重试</span><strong>{invocation.latency_ms === null ? "未报告" : `${Math.round(invocation.latency_ms)} ms`} / {invocation.retry_count}</strong></div>
                    <div className="audit-row"><span>Token 用量</span><strong>{invocation.usage ? `${invocation.usage.input_tokens ?? "?"} in / ${invocation.usage.output_tokens ?? "?"} out / ${invocation.usage.total_tokens ?? "?"} total` : "未报告"}</strong></div>
                    <div className="audit-row"><span>尝试次数</span><strong>{invocation.attempts.length || (invocation.retry_count + 1)}</strong></div>
                  </div>
                ))}
                {result.usage_summary && <div className="audit-row"><span>用量汇总</span><strong>{result.usage_summary.complete ? "完整" : "部分/未知"} · {result.usage_summary.known_total_tokens ?? "未报告"} total</strong></div>}
              </InspectorSection>
              <PerformanceAudit invocations={invocations} />
              <ValidationInspector state={validationState} result={validationResult} error={validationError} stale={validationStale} onRetry={onRetryValidation} />
            </div>
          </details>
        </>
      )}
      {proposal && (
        <>
          {(proposal.concept_selection || proposalTasteFindings.length > 0) && (
            <InspectorSection title="方向依据与档案诊断">
              {proposal.concept_selection && (
                <div className="stack">
                  <div className="audit-row"><span>当前展开方向</span><strong>{proposal.concept_selection.selected_concept_id}</strong></div>
                  {proposal.concept_selection.selection_reasons.map((reason, index) => (
                    <p className="column-subtitle" key={`${index}:${reason}`}>{reason}</p>
                  ))}
                </div>
              )}
              {proposalTasteFindings.length > 0 && <ValidatorList validators={proposalTasteFindings} />}
            </InspectorSection>
          )}
          <InspectorSection title="检查结论">
            <div className="planner-check-grid">
              <div className={`planner-check-card ${proposalEvaluationStatus === "通过" ? "passed" : proposalEvaluationStatus === "未通过" ? "failed" : "unavailable"}`}>
                <span>设计检查</span><strong>{proposalEvaluationStatus}</strong>
              </div>
              <div className={`planner-check-card ${proposalCanonStatus === "通过" ? "passed" : proposalCanonStatus === "未通过" ? "failed" : "unavailable"}`}>
                <span>世界观检查</span>
                <strong>{proposalCanonStatus}</strong>
              </div>
              <div className="planner-check-card unavailable"><span>自动修正</span><strong>未运行</strong></div>
            </div>
          </InspectorSection>
          <details className="technical-inspector"><summary>查看提案流程与调用审计</summary>
            <div className="technical-inspector-body">
              <InspectorSection title="提案生成流程"><PipelineList pipeline={proposal.pipeline} /></InspectorSection>
              <InspectorSection title="提案审核项"><ValidatorList validators={proposal.validators} /></InspectorSection>
              <InspectorSection title="模型调用记录">
                <StageRouteAudit invocations={proposal.model_invocations} />
                {proposal.model_invocations.map((invocation, index) => (
                  <div className="stack" key={`${invocation.purpose}-${index}`}>
                    <div className="audit-row"><span>阶段</span><strong>{stageLabelForInvocation(invocation)}</strong></div>
                    <div className="audit-row"><span>Provider / 模型</span><strong>{invocation.provider} / {invocation.model}</strong></div>
                    <div className="audit-row"><span>用途</span><strong>{invocation.purpose}</strong></div>
                    <div className="audit-row"><span>响应契约</span><strong>{invocation.response_contract ?? "未报告"}</strong></div>
                    <div className="audit-row"><span>结果</span><strong>{invocation.outcome}</strong></div>
                    <div className="audit-row"><span>Token 用量</span><strong>{invocation.usage ? `${invocation.usage.input_tokens ?? "?"} in / ${invocation.usage.output_tokens ?? "?"} out / ${invocation.usage.total_tokens ?? "?"} total` : "未报告"}</strong></div>
                  </div>
                ))}
                <div className="audit-row"><span>Canon / Evaluation</span><strong>{proposalValidationResult ? "已运行" : "尚未运行"}</strong></div>
              </InspectorSection>
              <PerformanceAudit invocations={proposal.model_invocations} />
            </div>
          </details>
        </>
      )}
      {history.length > 0 && (
        <InspectorSection title="检查历史">
          <p className="column-subtitle">由明确检查操作记录的只读报告。</p>
          <div className="inspector-list">
            {history.map((item) => <div className="audit-row" key={item.report_id}><span>{item.report_family} · {item.status}</span><strong>{new Date(item.created_at).toLocaleString()}</strong></div>)}
          </div>
        </InspectorSection>
      )}
    </aside>
  );
}
