"use client";

import {useRef, useState} from "react";
import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CombatAuthoringAiFillResult} from "../../lib/api/combat-designer-types";
import type {AuthoringDraftRecord} from "./draft-types";
import {issueRepairLabel, type DraftIssue} from "./problem-repair";

type Outcome = {
  draftId: string;
  revision: number;
  label: string;
  result?: Omit<CombatAuthoringAiFillResult, "draft">;
  error?: string;
};

export function draftFillBlocker(
  record: Pick<AuthoringDraftRecord, "creative_finalized" | "creative_status" | "finalization_blockers">
    & {draft?: Pick<AuthoringDraftRecord["draft"], "finalization">},
  dirty: boolean,
  busy: boolean,
) {
  if (record.creative_finalized || record.creative_status === "FINALIZED" || record.draft?.finalization?.status === "FINALIZED") {
    return "这份草稿已经定稿，不能直接修改。";
  }
  if (dirty) return "请先保存或取消未保存的修改，再填入已有结果。";
  if (busy || record.finalization_blockers?.some(item => item.rule_code === "GENERATION_STILL_ACTIVE")) {
    return "正在处理当前草稿，请稍候。";
  }
  return null;
}

/** Both the drawer and problem page act on the same saved revision. The
 * synchronous lock also covers a second click before React updates the UI. */
export function useDraftAiFill(
  record: AuthoringDraftRecord | null,
  options: {dirty: boolean; busy: boolean; onBusy: (busy: boolean) => void; onSaved: (saved: AuthoringDraftRecord) => boolean},
) {
  const locked = useRef(false);
  const [working, setWorking] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  if (!record) return null;
  const blocker = draftFillBlocker(record, options.dirty, options.busy);
  const fill = async (selection: DraftIssue | "all") => {
    if (locked.current || blocker) return;
    locked.current = true;
    setWorking(true);
    setOutcome(null);
    options.onBusy(true);
    const label = selection === "all" ? "全部可修项" : issueRepairLabel(selection);
    try {
      const {draft, ...result} = await apiClient.fillCombatAuthoringDraftFromAi(record, selection);
      if (options.onSaved(draft)) {
        setOutcome({draftId: draft.draft_id, revision: draft.revision, label, result});
      }
    } catch (error) {
      const message = error instanceof ApiClientError && error.statusCode >= 400 && error.statusCode < 500
        && error.payload.error.code !== "HTTP_ERROR"
        ? error.message : "暂时无法确认写入结果。请重新打开当前草稿查看最新内容。";
      setOutcome({draftId: record.draft_id, revision: record.revision, label, error: message});
    } finally {
      locked.current = false;
      setWorking(false);
      options.onBusy(false);
    }
  };
  return {
    fill, working, blocker,
    outcome: outcome?.draftId === record.draft_id && outcome.revision === record.revision ? outcome : null,
    issues: record.validation.issues,
  };
}

export type DraftFillController = NonNullable<ReturnType<typeof useDraftAiFill>>;

export function DraftAiFill({controller, issues}: {controller: DraftFillController; issues: DraftIssue[]}) {
  const [index, setIndex] = useState(0);
  const selected = issues[index] ?? issues[0];
  const {fill, working, blocker, outcome} = controller;
  const ambiguous = selected && controller.issues.filter(issue =>
    issue.field_path === selected.field_path && issue.rule_code === selected.rule_code,
  ).length !== 1;
  const disabled = working || Boolean(blocker);
  const result = outcome?.result;
  return <section className="draft-ai-fill" data-testid="draft-ai-fill" aria-label="使用已有 AI 结果填入草稿" aria-busy={working}>
    <div className="problem-ai-toolbar">
      <div className="problem-ai-scope">
        {issues.length > 1
          ? <label>当前问题 <select aria-label="选择要填入的问题" value={index} disabled={working}
              onChange={event => setIndex(Number(event.target.value))}>
            {issues.map((issue, i) => <option key={i} value={i}>{issueRepairLabel(issue)}</option>)}
          </select></label>
          : <strong>{selected ? issueRepairLabel(selected) : "当前草稿"}</strong>}
        <p>只使用已有 AI 结果，直接填入当前草稿。0 次模型调用。</p>
        {working ? <p role="status">正在校验已有结果并填入草稿…</p>
          : blocker ? <p role="status">{blocker}</p>
          : ambiguous && <p>当前字段无法唯一定位，请检查草稿校验结果。</p>}
      </div>
      <div className="problem-ai-buttons">
        <button type="button" className="button-primary" disabled={disabled || !selected || ambiguous}
          onClick={event => {if (selected && event.detail < 2) void fill(selected);}}>AI 一键修复当前问题</button>
        <button type="button" className="button-secondary" disabled={disabled}
          onClick={event => {if (event.detail < 2) void fill("all");}}>AI 一键修复全部可修项</button>
      </div>
    </div>
    {outcome?.error && <p role="alert">{outcome.error}</p>}
    {result && <div className="draft-ai-fill-result" role="status">
      <strong>{outcome.label} · {result.status === "FILLED" ? "已填入草稿" : "草稿未变化"} · 第 {outcome.revision} 版</strong>
      {result.filled.length > 0 && <ul>{result.filled.map((text, i) => <li key={i}>{text}</li>)}</ul>}
      {result.skipped.length > 0 && <>
        <p>跳过 {result.skipped.length} 项</p>
        <ul>{result.skipped.map((text, i) => <li key={i}>{text}</li>)}</ul>
      </>}
      {!result.filled.length && !result.skipped.length && <p>没有可直接填入的已有结果。</p>}
    </div>}
  </section>;
}
