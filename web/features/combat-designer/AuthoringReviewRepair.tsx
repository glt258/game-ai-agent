"use client";

import {useEffect, useRef, useState} from "react";
import {apiClient} from "../../lib/api/client";
import type {CombatAuthoringReviewRepairPreview} from "../../lib/api/combat-designer-types";
import type {AuthoringDraftRecord} from "./draft-types";
import {ProblemRepairActions, type ProblemRepairContext} from "./ProblemRepairActions";
import type {ProblemRepairPlan} from "./problem-repair";

export function reviewRepairDisabledReason({
  busy, loading, dirty, providerReady, issueCount, finalized,
}: {
  busy: boolean; loading: boolean; dirty: boolean; providerReady: boolean; issueCount: number; finalized: boolean;
}): string | null {
  if (busy || loading) return "正在处理，请稍候。";
  if (dirty) return "当前有未保存修改，请先保存草稿。";
  if (finalized) return "请先继续编辑已定稿作品。";
  if (!issueCount) return "当前没有待修复的创作问题。";
  if (!providerReady) return "模型尚未就绪。";
  return null;
}

export function AuthoringReviewRepair({
  runId, record, busy, dirty, providerReady, providerLabel, numericLabels, onBusy, onSaved, problem,
}: {
  runId: string;
  record: AuthoringDraftRecord;
  busy: boolean;
  dirty: boolean;
  providerReady: boolean;
  providerLabel: string;
  numericLabels: string[];
  onBusy: (busy: boolean) => void;
  onSaved: (saved: AuthoringDraftRecord) => void;
  problem?: ProblemRepairContext;
}) {
  const [preview, setPreview] = useState<CombatAuthoringReviewRepairPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const locked = useRef(false);

  useEffect(() => {
    if (!runId) {
      setLoading(false);
      setPreview(null);
      setError("");
      return;
    }
    let current = true;
    setLoading(true);
    apiClient.getCombatAuthoringReviewRepair(runId).then((value) => {
      if (current) {setPreview(value); setError("");}
    }).catch((failure: unknown) => {
      if (current) setError(failure instanceof Error ? failure.message : "读取汇总预览失败。");
    }).finally(() => {if (current) setLoading(false);});
    return () => {current = false;};
  }, [runId, record.revision]);

  const reason = reviewRepairDisabledReason({
    busy, loading, dirty, providerReady, issueCount: record.validation.issues.length,
    finalized: record.creative_finalized === true,
  });
  const stale = preview !== null && (preview.expected_revision !== record.revision || preview.draft_id !== record.draft_id);
  const canStart = !reason && (!preview || (preview.status === "READY" && !stale));
  const readyForOffline = !busy && !loading && !dirty && !record.creative_finalized && !preview && !error;
  const singleSkill = preview?.steps.some(step => step.kind === "skill");
  const succeededStepCount = preview?.steps.filter((step) => step.status === "SUCCEEDED").length ?? 0;

  if (record.validation.issues.length === 0 && !preview && !error) {
    return null;
  }

  async function refreshPreview() {
    setLoading(true);
    setError("");
    try {
      setPreview(await apiClient.getCombatAuthoringReviewRepair(runId));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "读取汇总预览失败。");
    } finally {
      setLoading(false);
    }
  }

  async function start(confirmed?: ProblemRepairPlan) {
    if (locked.current || (confirmed?.offlineSourceRunId ? !readyForOffline : !canStart)) return;
    if (confirmed && (confirmed.kind !== "review" || !runId || preview || problem?.blocker)) return;
    if (!confirmed) {
      const scope = preview?.issue_scope
        ? "只继续原先选中的问题，先尝试本地修复，最多调用模型 1 次。"
        : "先在本地校正，再按依赖顺序修复机制、命座和数值。最多 8 步，启用自动纠错时每步最多调用模型 2 次。";
      if (!window.confirm(`使用 ${providerLabel} 修复待办。${scope}可能产生费用，确认应用前不会写入草稿。是否继续？`)) return;
    }
    locked.current = true;
    onBusy(true);
    setError("");
    try {
      let current = preview ?? await apiClient.startCombatAuthoringReviewRepair(runId, record.revision, {
        batchNumericTargets: true,
        allowContractSelfHeal: !confirmed,
        draftId: confirmed ? record.draft_id : undefined,
        issueScope: confirmed?.scope,
        offlineSourceRunId: confirmed?.offlineSourceRunId,
      });
      setPreview(current);
      const scope = confirmed?.scope ?? preview?.issue_scope;
      if (confirmed?.offlineSourceRunId && current.status !== "COMPLETED") {
        throw new Error("未取得离线校验通过的建议，已停止。没有发起模型调用。");
      }
      // A step is its own bounded HTTP request; never replay a failed step automatically.
      while (current.status === "READY" && current.steps.length < current.max_steps) {
        if (current.draft_id !== record.draft_id || current.expected_revision !== record.revision) {
          throw new Error("预览与当前草稿版本不一致，已停止修复。");
        }
        if (scope?.field_path !== current.issue_scope?.field_path || scope?.rule_code !== current.issue_scope?.rule_code) {
          throw new Error("服务返回的修复范围与确认内容不一致，已停止。请放弃此预览后重新选择。");
        }
        const beforeCount = current.steps.length;
        current = await apiClient.stepCombatAuthoringReviewRepair(runId, current);
        setPreview(current);
        if (current.status === "READY" && current.steps.length <= beforeCount) {
          throw new Error("未能确认修复进度，已停止后续请求。请刷新预览。");
        }
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "本次修复已停止。");
      try {
        setPreview(await apiClient.getCombatAuthoringReviewRepair(runId));
      } catch (readFailure) {
        setError((previous) => previous + "；预览读取失败：" + String(readFailure));
      }
    } finally {
      locked.current = false;
      onBusy(false);
    }
  }

  async function apply() {
    if (!preview || busy || dirty || stale || !preview.can_apply || locked.current) return;
    locked.current = true;
    onBusy(true);
    setError("");
    try {
      const saved = await apiClient.applyCombatAuthoringReviewRepair(runId, preview);
      setPreview(null);
      onSaved(saved);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "应用失败，草稿保持不变。");
    } finally {
      locked.current = false;
      onBusy(false);
    }
  }

  async function discard() {
    if (!preview || busy || locked.current) return;
    locked.current = true;
    onBusy(true);
    setError("");
    try {
      await apiClient.discardCombatAuthoringReviewRepair(runId, preview.repair_id);
      setPreview(null);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "放弃失败，请重试。");
    } finally {
      locked.current = false;
      onBusy(false);
    }
  }

  async function discardAndRetry() {
    if (!preview || busy || reason || locked.current) return;
    if (!window.confirm(
      `放弃当前中断的修复预览，并使用 ${providerLabel} 重新检查剩余待办（最多 8 步，可能产生费用）。是否继续？`,
    )) return;
    locked.current = true;
    onBusy(true);
    setError("");
    try {
      await apiClient.discardCombatAuthoringReviewRepair(runId, preview.repair_id);
      let current = await apiClient.startCombatAuthoringReviewRepair(runId, record.revision, {
        batchNumericTargets: true,
        allowContractSelfHeal: true,
      });
      setPreview(current);
      while (current.status === "READY" && current.steps.length < current.max_steps) {
        current = await apiClient.stepCombatAuthoringReviewRepair(runId, current);
        setPreview(current);
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "重新修复已停止。");
      try {
        setPreview(await apiClient.getCombatAuthoringReviewRepair(runId));
      } catch (readFailure) {
        setError((previous) => previous + "；预览读取失败：" + String(readFailure));
      }
    } finally {
      locked.current = false;
      onBusy(false);
    }
  }

  return <div className="combat-review-repair" aria-label="自动检查并修复待办">
    {problem && !preview && <ProblemRepairActions
      key={problem.issues.map(issue => issue.field_path + issue.rule_code).join("|")}
      context={problem} record={record} providerLabel={providerLabel} canReview={Boolean(runId)}
      readyForOffline={readyForOffline}
      disabledReason={reason ?? (error ? "未能确认已有修复记录，请刷新后再试。" : null)}
      onRepair={start}
    />}
    {numericLabels.length > 0 && <p>待补数值：{numericLabels.join("、")}
      {numericLabels.length === 1 && !preview && <button type="button" className="button-secondary"
        disabled={!canStart} onClick={() => void start()}>在本页补齐</button>}
    </p>}
    {(!problem || preview?.status === "READY") && <div className="combat-review-repair-actions">
      <button type="button" className="button-primary" disabled={!canStart} onClick={() => void start()}>
        {busy ? "正在检查并修复…" : preview?.status === "READY" ? "继续本次修复" : "AI 自动检查并修复待办"}
      </button>
      {reason && <small>{reason}</small>}
    </div>}
    {error && <p role="alert">{error}</p>}
    {problem && error && !preview && runId && <button type="button" className="button-secondary"
      disabled={busy || loading} onClick={() => void refreshPreview()}>刷新修复记录</button>}
    {preview && <section className="combat-review-section" aria-label="汇总修复预览">
      <h5>{singleSkill ? "单技能修复预览" : `汇总修复预览 · ${preview.steps.length}/${preview.max_steps} 步`}</h5>
      <p role="status">{stale || preview.status === "STALE" ? "草稿修订已变化，请放弃旧预览。"
        : preview.status === "COMPLETED" && singleSkill ? "技能建议已通过局部校验。草稿尚未修改，采纳后会重新校验。"
        : preview.status === "COMPLETED" ? (preview.issue_scope ? "当前问题已修复，等待确认保存。" : "创作待办已补齐，等待确认保存。")
        : preview.status === "STOPPED" ? "修复已停止，可审核有效结果。"
        : `等待第 ${preview.steps.length + 1} 步检查完成。`}</p>
      {preview.status === "RUNNING" && !busy && <button type="button" className="button-secondary"
        disabled={loading} onClick={() => void refreshPreview()}>刷新修复进度</button>}
      {preview.stop_reason && <p role="alert">{preview.stop_reason}</p>}
      <ol>{preview.steps.map((step, index) => <li key={index}>
        <strong>{step.summary}</strong>
        {step.message && <p>{step.message}</p>}
        {step.changes.length > 0 && <ul>{step.changes.map((change, item) => <li key={item}>{change}</li>)}</ul>}
        {Boolean(step.source_errors?.length) && <details><summary>未通过的来源（{step.source_errors?.length}）</summary>
          <ul>{step.source_errors?.map((source, errorIndex) => <li key={errorIndex}>{source.source_id}：结构校验未通过
            {source.field_errors.map((field, fieldIndex) => <p key={fieldIndex}>{field.field_path ?? field.loc?.join(".")} {field.message ?? field.reason ?? field.type ?? ""}</p>)}
          </li>)}</ul>
        </details>}
      </li>)}</ol>
      <p>保持原样：技能 {preview.unchanged.skills} 项、数值 {preview.unchanged.values} 项、命座 {preview.unchanged.constellations} 项。</p>
      {preview.remaining_issues.length > 0 && <details open={preview.status === "STOPPED"}>
        <summary>仍未完成（{preview.remaining_issues.length}）</summary>
        <ul>{preview.remaining_issues.map((issue, index) => <li key={index}>{issue.message}</li>)}</ul>
      </details>}
      {preview.runtime_gaps.length > 0 && <details>
        <summary>机制与验证边界（{preview.runtime_gaps.length} 项）</summary>
        <ul>{preview.runtime_gaps.map((gap, index) => <li key={index}>{gap.message}</li>)}</ul>
      </details>}
      <div className="combat-review-repair-actions">
        <button type="button" className="button-primary"
          disabled={busy || dirty || stale || !preview.can_apply || !["COMPLETED", "STOPPED"].includes(preview.status)}
          onClick={() => void apply()}>{singleSkill ? "采纳此技能并保存" : preview.status === "STOPPED" && succeededStepCount > 0 ? `先保存已完成步骤（${succeededStepCount} 步）` : "全部应用并保存"}</button>
        {preview.status === "STOPPED" && !stale && !preview.issue_scope && !problem && (
          <button type="button" className="button-secondary" disabled={busy || Boolean(reason)} onClick={() => void discardAndRetry()}>
            放弃并重新检查
          </button>
        )}
        <button type="button" className="button-secondary" disabled={busy} onClick={() => void discard()}>放弃本次修复</button>
      </div>
    </section>}
  </div>;
}
