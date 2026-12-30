"use client";

import {useEffect, useRef, useState} from "react";
import type {AuthoringDraftRecord} from "./draft-types";
import {issueRepairLabel, planProblemRepair, type DraftIssue, type ProblemRepairPlan} from "./problem-repair";

export interface ProblemRepairContext {
  issues: DraftIssue[];
  focusOnReady?: boolean;
  transportLimit: number;
  blocker: string | null;
  offlineSkill?: {slot: string; sourceId: string};
  reuse?: {label: string; explanation: string; open: () => void};
  onCandidate: (plan: ProblemRepairPlan) => Promise<void>;
}

type Props = {
  context: ProblemRepairContext;
  record: AuthoringDraftRecord;
  providerLabel: string;
  canReview: boolean;
  readyForOffline: boolean;
  disabledReason: string | null;
  onRepair: (plan: ProblemRepairPlan) => Promise<void>;
};

/** One confirmation owns a specific draft revision and never carries across group changes. */
export function ProblemRepairActions({context, record, providerLabel, canReview, readyForOffline, disabledReason, onRepair}: Props) {
  const [issueKey, setIssueKey] = useState("");
  const [pending, setPending] = useState<ProblemRepairPlan | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const toolbar = useRef<HTMLDivElement>(null);
  const submitting = useRef(false);
  const [working, setWorking] = useState(false);
  const id = (issue: DraftIssue) => issue.field_path + ":" + issue.rule_code;
  const selected = context.issues.find(issue => id(issue) === issueKey) ?? context.issues[0];
  const plan = selected && planProblemRepair(record, selected, canReview, context.transportLimit);
  const offline = plan?.kind === "review" && context.offlineSkill && plan.slots[0] === context.offlineSkill.slot
    ? context.offlineSkill : null;
  const single = offline && plan ? {
    ...plan, calls: 0, offlineSourceRunId: offline.sourceId,
    explanation: "只从原始响应提取这项技能和直接引用的状态。不会生成其他技能、覆盖核心玩法或补写数值。校验失败时原样保留，不会自动改用模型。",
  } : plan;
  const batch = planProblemRepair(record, null, canReview, context.transportLimit);
  const block = context.blocker ?? (single?.offlineSourceRunId && readyForOffline && (!pending || pending.offlineSourceRunId)
    ? null : disabledReason);
  const disabled = working || Boolean(block);
  // The draft and its suggestions may still be reloading when the user
  // leaves the drawer. Wait for an actionable button before moving focus.
  useEffect(() => {
    if (!context.focusOnReady || disabled || pending) return;
    toolbar.current?.querySelector<HTMLButtonElement>("button:enabled")?.focus();
  }, [context.focusOnReady, disabled, pending]);
  const show = (plan: ProblemRepairPlan) => {
    if (disabled || submitting.current) return;
    setPending(plan);
    dialog.current?.showModal();
  };
  async function confirm() {
    if (!pending || disabled || submitting.current) return;
    submitting.current = true;
    setWorking(true);
    dialog.current?.close();
    try {
      if (pending.kind === "review") await onRepair(pending);
      else await context.onCandidate(pending);
    } finally {
      submitting.current = false;
      setWorking(false);
      setPending(null);
    }
  }

  if (context.reuse) {
    return <div className="problem-ai-toolbar" ref={toolbar}>
      <p>{context.reuse.explanation}</p>
      <button type="button" className="button-primary" disabled={working} onClick={context.reuse.open}>{context.reuse.label}</button>
    </div>;
  }

  return <div className="problem-ai-toolbar" ref={toolbar}>
    <div className="problem-ai-scope">
      {context.issues.length > 1 && selected
        ? <label>当前问题 <select aria-label="选择要修复的问题" value={id(selected)}
            onChange={event => setIssueKey(event.target.value)}>
          {context.issues.map((issue, index) => <option key={id(issue) + index} value={id(issue)}>{issueRepairLabel(issue)}</option>)}
        </select></label>
        : <strong>{selected ? issueRepairLabel(selected) : "当前草稿"}</strong>}
      {block ? <p role="status">{block}</p>
        : !single && selected ? <p>{!canReview && selected.field_path.startsWith("skills.")
          ? "这份草稿没有绑定已确认的策划来源，无法安全提交单项修复。请先检查草稿来源，或手动编辑此技能。"
          : !record.draft.core_concept && batch
          ? "缺少核心玩法，不能单独修复此项。可生成关联候选，审核后再采纳。"
          : "此项需要人工确认或补齐来源，不会为它单独请求模型。"}</p>
        : <p>确认前可查看范围与用量，采纳前不改草稿。</p>}
    </div>
    <div className="problem-ai-buttons">
      {selected && <button type="button" className="button-primary" disabled={disabled || !single}
        onClick={() => single && show(single)}>{offline ? "离线修复当前技能 · 不耗额度" : "AI 修复当前问题"}</button>}
      <button type="button" className={single ? "button-secondary" : "button-primary"} disabled={disabled || Boolean(disabledReason) || !batch}
        onClick={() => batch && show(batch)}>AI 修复全部可修项</button>
    </div>
    <dialog className="problem-repair-dialog" ref={dialog} aria-label="确认修复范围"
      onClose={() => setPending(null)}>
      {pending && <>
        <h3>确认修复范围</h3>
        <p>{record.draft.display_name || "当前草稿"} · 第 {record.revision} 版 · {pending.kind === "bridge"
          ? "所选技能与关联数值" : pending.scope ? "仅当前问题" : "全部可修项"}</p>
        <ul>{pending.items.map(label => <li key={label}>{label}</li>)}</ul>
        {pending.skipped > 0 && <p>另有 {pending.skipped} 项需要人工确认，不在此次修复范围内。</p>}
        <p>{pending.explanation}</p>
        {pending.offlineSourceRunId
          ? <p><strong>本机校验 · 0 次模型调用</strong>。仅保存待审建议，不改草稿或正式设计。</p>
          : <>
            <p><strong>{providerLabel} · 最多 {pending.calls} 次{pending.kind === "review" ? "模型调用" : "请求（含重试）"}</strong></p>
            <p>按实际用量计费，失败也可能产生费用。结果先供审核，原草稿与正式设计保持不变。</p>
          </>}
        {block && <p role="alert">{block}</p>}
        <div className="problem-ai-buttons">
          <button type="button" className="button-secondary" onClick={() => dialog.current?.close()}>取消</button>
          <button type="button" className="button-primary" disabled={disabled} onClick={() => void confirm()}>确认修复</button>
        </div>
      </>}
    </dialog>
  </div>;
}
