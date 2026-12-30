import type {ReactElement} from "react";
import type {CombatDesignFirstDeliverableScope} from "../../lib/api/types";
import type {
  CombatDesignFirstHistoryRun,
  CombatDesignFirstPlan,
  CombatDesignerGenerationRun,
} from "../../lib/api/combat-designer-types";
import type {CombatDesignerModuleIntent} from "./module-navigation";

type DesignFirstHistoryStatus = "idle" | "loading" | "loaded" | "error";
/** Check history against the actual skill model and current requirements. */
export function designFirstReuseIssue(
  source: Pick<CombatDesignFirstHistoryRun, "status" | "stage_a_ready" | "brief" | "source_fingerprint" | "provider" | "model">,
  current: {brief: string; sourceFingerprint: string | undefined; provider: string; model: string},
): string | null {
  if (!source.stage_a_ready || !["FAILED", "SUCCEEDED", "CANCELLED"].includes(source.status)) {
    return "核心玩法尚未完成";
  }
  if (source.source_fingerprint && source.source_fingerprint !== current.sourceFingerprint) {
    return "角色 Canon 已更新";
  }
  if (source.brief !== current.brief.trim()) return "创作要求已改变";
  if ((source.provider && source.provider !== current.provider) || (source.model && source.model !== current.model)) {
    return "与当前技能模型不匹配";
  }
  return null;
}

const DELIVERABLE_OPTIONS: ReadonlyArray<{value: CombatDesignFirstDeliverableScope; label: string}> = [
  {value: "SKILLS_ONLY", label: "仅技能"},
  {value: "SKILLS_AND_CONSTELLATIONS", label: "技能与六命座"},
  {value: "FULL_CHARACTER_DESIGN", label: "技能、六命座、突破与数值设计"},
];

function renderDesignFirstInline(text: string, keyPrefix: string): ReactElement[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g).filter(Boolean).map((part, index) => {
    const key = `${keyPrefix}:${index}`;
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={key}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={key}>{part.slice(1, -1)}</code>;
    if (part.startsWith("*") && part.endsWith("*")) return <em key={key}>{part.slice(1, -1)}</em>;
    return <span key={key}>{part}</span>;
  });
}

export function DesignFirstFailureDiagnostics({run, busy, onReplay}: {
  run: CombatDesignerGenerationRun;
  busy?: boolean;
  onReplay?: () => void;
}) {
  if (run.error?.code !== "COMBAT_SKILLKIT_DESIGN_FIRST_DELIVERABLE_INVALID") return null;
  const details = run.error.details ?? {};
  const translations: Record<string, string> = {
    growth_outside_scope: "出现交付范围外的成长内容，请移入允许的章节或删除。",
    mixed_constellation_growth: "命座、突破成长与数值设计混写，请分开。",
    mixed_breakthrough_and_numeric: "数值设计中混入突破内容，请移到突破成长。",
    unexpected_section: "存在多余章节，请核对交付范围。",
    unscoped_content: "内容没有归入合法章节。",
    unexpected_heading: "命座子标题须使用 C1 至 C6。",
    fixed_effect: "C3 的效果必须符合固定等级规则。",
  };
  const locations = Array.isArray(details.deliverable_diagnostics)
    ? details.deliverable_diagnostics.flatMap((value) => {
      if (!value || typeof value !== "object") return [];
      const item = value as Record<string, unknown>;
      if (typeof item.field_path !== "string" || typeof item.message !== "string") return [];
      return [{path: item.field_path, message: item.message,
        line: typeof item.line_number === "number" ? item.line_number : null,
        section: typeof item.section === "string" ? item.section : "",
        preview: typeof item.preview === "string" ? item.preview : ""}];
    })
    : [];
  const paths = Array.isArray(details.field_paths) ? details.field_paths.filter((value): value is string => typeof value === "string") : [];
  const issues = [...locations, ...paths.filter((path) => !locations.some((item) => item.path === path)).map((path) => {
    const key = path.split(".").at(-1) ?? "";
    return {
      path, message: translations[key] ?? "请补齐或整理此必要章节。",
      line: null, section: translations[key] ? "章节诊断" : key, preview: "",
    };
  })];
  return <section className="combat-generation-error" role="alert" data-testid="design-first-deliverable-diagnostics">
    <h3>策划交付范围需要调整</h3>
    <ul>{issues.map((issue, index) => <li key={issue.path + ":" + index}>
      <strong>{issue.line !== null ? "第 " + issue.line + " 行 · " : ""}{issue.section}</strong>
      <p>{issue.message}{issue.preview ? " 涉及：" + issue.preview : ""}</p>
    </li>)}</ul>
    {!locations.length && <p>历史记录仅保存了规则编号，原稿行号暂不可用。</p>}
    {onReplay && run.status === "FAILED" && run.current_stage === "skill_mechanics"
      && details.diagnostic_artifact_status === "AVAILABLE" && details.diagnostic_artifact_truncated !== true && (
      <button className="button-secondary" type="button" disabled={busy} onClick={onReplay}>离线复核原稿</button>
    )}
    <p>已有草稿可在技能编辑或成长与命座中局部补全。需要完整新策划时，请核对交付范围和上述章节要求。</p>
  </section>;
}

export function DesignFirstMarkdownPreview({markdown}: {markdown: string}) {
  const blocks: ReactElement[] = [];
  const lines = markdown.replaceAll("\r\n", "\n").split("\n");
  let paragraph: string[] = [];
  let listItems: string[] = [];
  let listKind: "ordered" | "unordered" | null = null;
  const flushParagraph = () => {
    if (paragraph.length === 0) return;
    blocks.push(<p key={`p:${blocks.length}`}>{renderDesignFirstInline(paragraph.join(" "), `p:${blocks.length}`)}</p>);
    paragraph = [];
  };
  const flushList = () => {
    if (listItems.length === 0 || listKind === null) return;
    const items = listItems.map((item, index) => <li key={`li:${blocks.length}:${index}`}>{renderDesignFirstInline(item, `li:${blocks.length}:${index}`)}</li>);
    blocks.push(listKind === "ordered"
      ? <ol key={`ol:${blocks.length}`}>{items}</ol>
      : <ul key={`ul:${blocks.length}`}>{items}</ul>);
    listItems = [];
    listKind = null;
  };

  for (const [index, rawLine] of lines.entries()) {
    const line = rawLine.trim();
    const heading = /^(#{1,4})\s+(.+)$/.exec(line);
    const unordered = /^[-*+]\s+(.+)$/.exec(line);
    const ordered = /^\d+[.)]\s+(.+)$/.exec(line);
    if (!line) {
      flushParagraph();
      flushList();
      continue;
    }
    if (heading) {
      flushParagraph();
      flushList();
      const title = renderDesignFirstInline(heading[2], `h:${index}`);
      const level = heading[1].length;
      if (level === 1) blocks.push(<h1 key={`h:${index}`}>{title}</h1>);
      else if (level === 2) blocks.push(<h2 key={`h:${index}`}>{title}</h2>);
      else if (level === 3) blocks.push(<h3 key={`h:${index}`}>{title}</h3>);
      else blocks.push(<h4 key={`h:${index}`}>{title}</h4>);
      continue;
    }
    if (/^(---+|\*\*\*+)$/.test(line)) {
      flushParagraph();
      flushList();
      blocks.push(<hr key={`hr:${index}`} />);
      continue;
    }
    if (unordered || ordered) {
      flushParagraph();
      const nextKind = ordered ? "ordered" : "unordered";
      if (listKind !== nextKind) flushList();
      listKind = nextKind;
      const listItem = ordered ?? unordered;
      if (listItem) listItems.push(listItem[1]);
      continue;
    }
    flushList();
    paragraph.push(line.startsWith("> ") ? line.slice(2) : line);
  }
  flushParagraph();
  flushList();
  return <div className="combat-markdown-preview" data-testid="design-first-markdown-preview">{blocks}</div>;
}

export function DesignFirstGenerationWorkspace({
  characterName,
  draftName,
  intent,
  brief,
  onBriefChange,
  briefDirty,
  hasDraftTarget,
  onSaveBrief,
  history,
  historyStatus,
  sourceRunId,
  onSourceRunChange,
  deliverableScope,
  onDeliverableScopeChange,
  onGenerateFull,
  onGenerateRuntimeV6,
  useSavedPlan,
  onUseSavedPlan,
  fullDisabledReason,
  onGenerate,
  briefDisabled,
  saveDisabled,
  sourceDisabled,
  submitDisabled,
  generating,
  provider,
  model,
  sourceFingerprint,
}: {
  characterName: string;
  draftName: string | null;
  intent: CombatDesignerModuleIntent | null;
  brief: string;
  onBriefChange: (value: string) => void;
  briefDirty: boolean;
  hasDraftTarget: boolean;
  onSaveBrief: (value: string) => void;
  history: CombatDesignFirstHistoryRun[];
  historyStatus: DesignFirstHistoryStatus;
  sourceRunId: string;
  onSourceRunChange: (runId: string) => void;
  deliverableScope: CombatDesignFirstDeliverableScope | undefined;
  onDeliverableScopeChange: (scope: CombatDesignFirstDeliverableScope | undefined) => void;
  onGenerateFull: () => void;
  onGenerateRuntimeV6?: () => void;
  useSavedPlan?: boolean;
  onUseSavedPlan?: (enabled: boolean) => void;
  fullDisabledReason: string | null;
  onGenerate: () => void;
  briefDisabled: boolean;
  saveDisabled: boolean;
  sourceDisabled: boolean;
  submitDisabled: boolean;
  generating: boolean;
  provider: string;
  model: string;
  sourceFingerprint?: string;
}) {
  const reuseContext = {brief, sourceFingerprint, provider, model};
  const selectedSource = history.find((item) => item.run_id === sourceRunId);
  const selectedIssue = selectedSource
    ? designFirstReuseIssue(selectedSource, reuseContext)
    : sourceRunId ? "所选历史玩法暂不可用" : null;
  return <section className="combat-design-first-workspace" aria-label="完整技能设计" data-testid="design-first-start">
    <header className="combat-module-section-heading">
      <div>
        <p className="section-label">AI 创作 · 完整技能组（策划直出）</p>
        <h2>为 {characterName} 设计技能组</h2>
        <p>2 步直接生成完整技能组、六命座与 V1.1 数值表（含 1–15 级成长），不经过严苛 Runtime DSL 编译器。审核采纳后直接进入可编辑草稿，可一键定稿并写入 Canon。</p>
      </div>
      {draftName && <span className="combat-status-pill">当前草稿：{draftName}</span>}
    </header>
    {intent === "redesign_skills" && <aside className="context-notice" role="status" aria-label="技能重新设计" data-testid="skill-redesign-intent">
      <strong>重新设计当前角色技能</strong>
      <p>当前角色与草稿保持选中；进入此页不会新建 Draft 或发起模型请求。</p>
    </aside>}
    <label className="combat-design-first-brief skill-field">
      <span>创作要求（选填）</span>
      <textarea
        aria-label="Design-first 创作要求"
        rows={7}
        maxLength={12000}
        value={brief}
        disabled={briefDisabled}
        onChange={(event) => onBriefChange(event.target.value)}
        onPaste={(event) => {
          const pasted = event.clipboardData.getData("text");
          const selectionLength = event.currentTarget.selectionEnd - event.currentTarget.selectionStart;
          if (brief.length - selectionLength + pasted.length > 12000) event.preventDefault();
        }}
        placeholder="可指定战斗定位、核心玩法、队伍配合或想保留的设计。留空时，AI 会依据角色档案完成整套设计。"
      />
    </label>
    {useSavedPlan !== undefined && <label className="full-kit-plan-source">
      <input type="checkbox" checked={useSavedPlan} disabled={briefDisabled}
        onChange={(event) => onUseSavedPlan?.(event.target.checked)} />
      沿用已保存的策划文稿，按上方要求调整并补齐数值
    </label>}
    <div className="full-kit-actions">
      <div>
        <p className="combat-design-first-save-state" role="status">{fullDisabledReason
          ?? (briefDirty ? "本次要求会随任务保留，无需先保存。" : "完成后自动进入方案审核。")}</p>
        {briefDirty && hasDraftTarget && <button className="button-secondary" type="button" disabled={saveDisabled} onClick={() => onSaveBrief(brief)}>保存创作要求</button>}
      </div>
      <button className="button-primary" type="button" onClick={onGenerateFull}
        data-testid="full-kit-generate" disabled={Boolean(fullDisabledReason)}>
        {generating ? "正在生成技能组…" : "生成完整技能组（策划直出）"}
      </button>
    </div>
    {onGenerateRuntimeV6 && (
      <details className="combat-design-first-advanced" data-testid="runtime-v6-options">
        <summary>高级工程化模式：生成可编译 Runtime DSL（V6 四阶段）</summary>
        <p>仅在需要立刻进入战斗模拟器执行验证时使用。该模式会要求模型严格输出 Typed Runtime 动作脚本并进行两轮数值校验，耗时较长且容易因引擎约束失败。</p>
        <button
          className="button-secondary"
          type="button"
          data-testid="runtime-v6-generate"
          disabled={Boolean(fullDisabledReason)}
          onClick={onGenerateRuntimeV6}
        >
          {generating ? "正在生成…" : "启动 V6 Runtime 工程化生成"}
        </button>
      </details>
    )}
    <details className="combat-design-first-advanced" data-testid="plan-only-options">
      <summary>仅生成策划文稿</summary>
      <p>只想讨论创意时使用。文稿不填入技能编辑器，也不生成可编辑的等级数值。请先填写上方创作要求。</p>
      <div className="combat-design-first-actions">
      <label className="skill-field">
        <span>交付范围</span>
        <select value={deliverableScope ?? ""} disabled={briefDisabled} onChange={(event) => {
          const selected = DELIVERABLE_OPTIONS.find((option) => option.value === event.target.value);
          onDeliverableScopeChange(selected?.value);
        }}>
          <option value="">按创作要求判断（默认仅技能）</option>
          {DELIVERABLE_OPTIONS.map(({value, label}) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label className="combat-design-first-history skill-field">
        <span>可选：从历史策划复用核心玩法</span>
        <select
          aria-label="选择历史核心玩法"
          value={sourceRunId}
          disabled={sourceDisabled || historyStatus === "loading"}
          onChange={(event) => onSourceRunChange(event.target.value)}
        >
          <option value="">生成新的核心玩法</option>
          {history.filter((item) => item.stage_a_ready).map((item) => {
            const date = new Date(item.created_at).toLocaleDateString("zh-CN");
            const title = item.core_summary || item.brief.trim().slice(0, 72) || "未命名核心玩法";
            const issue = designFirstReuseIssue(item, reuseContext);
            return <option key={item.run_id} value={item.run_id} disabled={Boolean(issue)}>
              {title} · {date}{issue ? "（" + issue + "）" : ""}
            </option>;
          })}
        </select>
        {selectedIssue && <small role="status">{selectedIssue}。请选择其他历史玩法或生成新的核心玩法。</small>}
      </label>
      <button
        className="button-secondary combat-design-first-submit"
        type="button"
        data-testid="design-first-generate"
        disabled={submitDisabled || Boolean(selectedIssue)}
        onClick={onGenerate}
      >{generating ? "正在生成策划方案…" : "生成完整技能策划"}</button>
    </div>
    {historyStatus === "error" && <p role="status">历史策划列表暂不可用；仍可生成新的核心玩法。</p>}
      <p>模型：{provider} / {model}</p>
      <p>复用历史核心玩法时核对角色、创作要求、Canon 指纹和技能模型。新方案使用当前草稿版本，并保留历史玩法来源。</p>
      <p>策划方案不会自动编译为 Typed SkillKit，也不会修改 Canon。</p>
    </details>
  </section>;
}

export function DesignFirstReviewWorkspace({
  history,
  historyStatus,
  pendingCount,
  showHistoryPicker,
  selectedRunId,
  onLoadRun,
  run,
  proposalMarkdown,
  stageASourceRunId,
  characterName,
  statusLabel,
  reviewStatus,
  draftBindingMatches,
  sourceVersionMatches,
  busy,
  generationActive,
  onCancel,
  onReplay,
  sourceMode,
  onSourceModeChange,
  markdown,
  onMarkdownChange,
  revisionFeedback,
  onRevisionFeedbackChange,
  revising,
  canRevise,
  onRevise,
  rejectionFeedback,
  onRejectionFeedbackChange,
  currentDraftLabel,
  canSaveToCurrentDraft,
  canSaveAsNew,
  saveAsNewDisabledReason,
  onReview,
  rejectedFeedback,
}: {
  history: CombatDesignFirstHistoryRun[];
  historyStatus: DesignFirstHistoryStatus;
  pendingCount: number;
  showHistoryPicker: boolean;
  selectedRunId: string;
  onLoadRun: (runId: string) => void;
  run: CombatDesignerGenerationRun | null;
  proposalMarkdown: string | null;
  stageASourceRunId: string | null;
  characterName: string;
  statusLabel: string;
  reviewStatus: string | null;
  draftBindingMatches: boolean;
  sourceVersionMatches: boolean;
  busy: boolean;
  generationActive: boolean;
  onCancel: () => void;
  onReplay?: () => void;
  sourceMode: boolean;
  onSourceModeChange: (sourceMode: boolean) => void;
  markdown: string;
  onMarkdownChange: (markdown: string) => void;
  revisionFeedback: string;
  onRevisionFeedbackChange: (feedback: string) => void;
  revising: boolean;
  canRevise: boolean;
  onRevise: () => void;
  rejectionFeedback: string;
  onRejectionFeedbackChange: (feedback: string) => void;
  currentDraftLabel: string | null;
  canSaveToCurrentDraft: boolean;
  canSaveAsNew: boolean;
  saveAsNewDisabledReason?: string | null;
  onReview: (action: "accept" | "reject", saveAsNew?: boolean) => void;
  rejectedFeedback: string | null;
}) {
  const effectiveStatus = run?.effective_status ?? run?.status;
  const generating = effectiveStatus === "RUNNING" || effectiveStatus === "QUEUED";
  const reviewLabel = effectiveStatus === "INTERRUPTED_UNKNOWN" ? "生成状态待确认" : statusLabel;
  const stageASource = stageASourceRunId ?? (run?.core_proposal ? run.run_id : null);
  // Direct redesigns start at skill_mechanics. A pending or failed Stage A can also have no source.
  const skippedStageA = run?.stage_status.core_concept === "NOT_STARTED"
    && (run.current_stage === "skill_mechanics" || Boolean(run.skill_proposal));
  const emptyPlan = !markdown.trim();
  const editable = reviewStatus === "PENDING_REVIEW" && sourceVersionMatches;
  return <>
    {!run && pendingCount > 0 && <section className="combat-module-review-status" aria-label="待审核策划方案" data-testid="pending-design-first-review-status">
      <div>
        <p className="section-label">Design Layer · 方案待审核</p>
        <h2>{pendingCount === 1 ? "有一份策划方案待审核" : `有 ${pendingCount} 份策划方案待审核`}</h2>
        <p>策划内容保存在 Generation Run 中，当前 Draft 尚未被修改。请从下方历史策划列表选择要查看的方案。</p>
      </div>
      <div className="combat-module-review-status-actions">
        <button className="button-primary" type="button" onClick={() => {
          document.querySelector<HTMLElement>('[data-testid="design-first-history-picker"]')?.scrollIntoView({block: "center"});
        }}>前往选择方案</button>
      </div>
    </section>}
    {showHistoryPicker && <section className="combat-ai-card combat-design-first-history-picker" aria-label="历史策划方案" data-testid="design-first-history-picker">
      <label className="skill-field">
        <span>查找该角色的历史策划方案</span>
        <select aria-label="选择历史策划方案" value={selectedRunId} disabled={busy || historyStatus === "loading"} onChange={(event) => onLoadRun(event.target.value)}>
          <option value="">选择一份历史方案</option>
          {history.map((item) => {
            const date = new Date(item.created_at).toLocaleDateString("zh-CN");
            const title = item.core_summary || item.brief.trim().slice(0, 72) || "未命名策划方案";
            const status = item.design_status === "CONFIRMED"
              ? item.saved_draft_id && item.saved_draft_exists === false ? "已保存 · 草稿已删除" : "已保存"
              : item.design_status === "REJECTED" ? "已拒绝"
                : item.design_status === "PENDING_REVIEW" ? "待审核"
                  : item.status === "FAILED" ? "生成失败" : item.status;
            return <option key={item.run_id} value={item.run_id}>{title} · {status} · {date}</option>;
          })}
        </select>
      </label>
      {historyStatus === "loaded" && history.length === 0 && <p role="status">该角色还没有已保存的 Design-first 方案。</p>}
      {historyStatus === "error" && <p role="status">历史策划列表暂不可用；当前草稿没有修改。</p>}
    </section>}
    {run && <section className="combat-design-first-review combat-ai-card" aria-label="Design-first 策划方案审核" data-testid="design-first-review">
      <header className="combat-module-section-heading">
        <div><p className="section-label">策划文稿</p><h2>技能设计原文</h2></div>
        <span className="combat-status-pill" data-status={reviewStatus === "CONFIRMED" ? "complete" : "pending"}>{reviewLabel}</span>
      </header>
      {proposalMarkdown !== null && <p>方案保存在生成记录中。未审核前不会写入草稿；保存后仍属于策划稿，不代表 Runtime 已验证。</p>}
      {editable && run.input_authoring_draft && !draftBindingMatches && <p role="alert" data-testid="design-first-draft-binding-conflict">生成时来源 Draft 为修订 {run.input_authoring_draft.revision}，当前选择的草稿已变化。“保存到当前草稿”已禁用。{canSaveAsNew && "可以将方案另存为新草稿。"}</p>}
      {proposalMarkdown !== null && !sourceVersionMatches && <p role="alert" data-testid="design-first-character-source-conflict">角色 Canon 来源版本已变化。这份历史方案仅供查看。</p>}
      <details className="combat-design-first-run-details">
        <summary>查看来源与运行信息</summary>
        <p>角色：{characterName}</p>
        <p>Run：{run.run_id} · {run.provider} / {run.model}</p>
        <p>Stage A 来源：{stageASource ?? (skippedStageA ? "已跳过，直接生成策划" : "暂无")}</p>
      </details>
      <DesignFirstFailureDiagnostics run={run} busy={busy} onReplay={onReplay} />
      {generating && generationActive && <button className="button-secondary" type="button" disabled={busy} onClick={onCancel}>停止后续策划生成</button>}
      {proposalMarkdown !== null && <>
        <div className="combat-design-first-view-switch" role="group" aria-label="策划方案显示方式">
          <button className={sourceMode ? "button-secondary" : "button-primary"} type="button" aria-pressed={!sourceMode} onClick={() => onSourceModeChange(false)}>阅读方案</button>
          {editable && <button className={sourceMode ? "button-primary" : "button-secondary"} type="button" aria-pressed={sourceMode} onClick={() => onSourceModeChange(true)}>编辑源码</button>}
        </div>
        {sourceMode && editable
          ? <label className="skill-field"><span>策划方案 Markdown 源码</span><textarea aria-label="完整技能策划方案（Markdown）" data-testid="design-first-markdown" rows={24} disabled={busy || revising} value={markdown} onChange={(event) => onMarkdownChange(event.target.value)} /></label>
          : <DesignFirstMarkdownPreview markdown={markdown} />}
        {editable && <>
          {emptyPlan && <p role="status">策划内容为空，请在「编辑源码」中填写内容后再保存或修订。</p>}
          <section className="combat-design-first-revision" aria-label="按意见局部修订当前方案" data-testid="design-first-revision-panel">
            <label className="skill-field">
              <span>局部修改意见（保留未点名设定，仅按意见微调当前方案）</span>
              <textarea
                aria-label="局部修改当前策划意见"
                data-testid="design-first-revision-feedback"
                rows={3}
                maxLength={4000}
                value={revisionFeedback}
                disabled={busy || revising || generationActive}
                onChange={(event) => onRevisionFeedbackChange(event.target.value)}
                placeholder="输入只改几处的具体修改要求，例如：1. E 消耗改法；2. 修正某条限制边界；3. 微调措辞。未提及的技能与核心设定会尽量原样保留。"
              />
            </label>
            <div className="combat-ai-actions">
              <button
                className="button-secondary"
                type="button"
                data-testid="design-first-revise-button"
                disabled={!canRevise || emptyPlan || !revisionFeedback.trim() || busy || revising || generationActive}
                onClick={onRevise}
              >{revising ? "正在按意见局部修改…" : "按意见最小修改当前方案"}</button>
            </div>
          </section>
          <label className="skill-field"><span>拒绝原因（可选）</span><textarea aria-label="拒绝策划方案的反馈" data-testid="design-first-rejection-feedback" rows={3} maxLength={2000} value={rejectionFeedback} disabled={busy || revising} onChange={(event) => onRejectionFeedbackChange(event.target.value)} /></label>
          {currentDraftLabel ? (
            <p role="status">当前目标：{currentDraftLabel}。也可以另存为独立方案。</p>
          ) : (
            <p role="status">当前角色还没有技能创作草稿；点击下方「另存为新草稿」将新建第一份草稿并保存方案。</p>
          )}
          {currentDraftLabel && !run.input_authoring_draft && <p role="status">该历史 Run 没有来源 Draft 绑定；保存到当前草稿前会要求你确认目标和 revision。</p>}
          <div className="combat-ai-actions">
            {currentDraftLabel && <button className="button-primary" type="button" disabled={!canSaveToCurrentDraft || emptyPlan || busy || revising} onClick={() => onReview("accept")}>保存到当前草稿</button>}
            <button className="button-primary" type="button" disabled={!canSaveAsNew || emptyPlan || busy || revising} onClick={() => onReview("accept", true)}>另存为新草稿</button>
            <button className="button-secondary" type="button" disabled={busy || revising} onClick={() => onReview("reject")}>拒绝方案</button>
          </div>
          {!canSaveAsNew && saveAsNewDisabledReason && <small role="status" data-testid="design-first-save-as-new-disabled-reason">{saveAsNewDisabledReason}</small>}
        </>}
      </>}
      {generating && !run.skill_proposal && <p role="status">{effectiveStatus === "QUEUED" ? "策划任务正在排队。" : "正在生成策划方案。"}</p>}
      {effectiveStatus === "INTERRUPTED_UNKNOWN" && <p role="status">生成结果尚未确认，请先核对任务记录。</p>}
      {reviewStatus === "CONFIRMED" && <p role="status">策划稿已保存。机制仍未工程化，也未编译或验证 Runtime。</p>}
      {reviewStatus === "REJECTED" && <>
        <p role="status">方案已拒绝；生成记录保留，草稿未修改。</p>
        <section aria-label="拒绝反馈" data-testid="design-first-rejection-feedback-readonly">
          <h3>拒绝反馈</h3>
          <p>{rejectedFeedback || "未填写拒绝反馈"}</p>
        </section>
      </>}
    </section>}
  </>;
}

export function SavedDesignFirstPlanWorkspace({
  plan,
  statusLabel,
  markdown,
  editing,
  dirty,
  conflict,
  notice,
  busy,
  onMarkdownChange,
  onSave,
  onCancel,
  onReload,
  onEdit,
}: {
  plan: CombatDesignFirstPlan;
  statusLabel?: string;
  markdown: string;
  editing: boolean;
  dirty: boolean;
  conflict: boolean;
  notice: string;
  busy: boolean;
  onMarkdownChange: (value: string) => void;
  onSave: () => void;
  onCancel: () => void;
  onReload: () => void;
  onEdit: () => void;
}) {
  return <section className="combat-design-first-saved-plan" aria-label="已保存的技能策划方案" data-testid="saved-design-first-plan">
    <header className="combat-module-section-heading">
      <div><p className="section-label">策划层 · 已保存</p><h3>完整技能策划方案</h3></div>
      <span className="combat-status-pill" data-status="complete">{statusLabel ?? "结构化技能尚未录入 · Runtime 未工程化"}</span>
    </header>
    <p>这份 Markdown 已保存在当前草稿，可继续阅读和编辑。保存策划文本不会自动生成 Typed 机制、编译 Runtime 或修改 Canon。</p>
    {editing
      ? <label className="skill-field">
        <span>编辑已保存的策划方案</span>
        <textarea aria-label="编辑已保存策划方案" data-testid="saved-design-first-plan-editor" rows={24} disabled={busy} value={markdown} onChange={(event) => onMarkdownChange(event.target.value)} />
      </label>
      : <div data-testid="saved-design-first-plan-preview"><DesignFirstMarkdownPreview markdown={markdown} /></div>}
    {notice && <p role="status" data-testid="saved-design-first-plan-status">{notice}</p>}
    <details>
      <summary>查看原始模型响应与来源</summary>
      <DesignFirstMarkdownPreview markdown={plan.original_markdown} />
      <p>来源 Run：{plan.source_run_id}</p>
    </details>
    {editing
      ? <div className="combat-ai-actions">
        <button className="button-primary" type="button" disabled={!dirty || busy} onClick={onSave}>{busy ? "正在保存策划方案…" : "保存策划方案"}</button>
        <button className="button-secondary" type="button" disabled={busy} onClick={onCancel}>取消编辑</button>
        {conflict && <button className="button-secondary" type="button" disabled={busy} onClick={onReload}>重新载入草稿</button>}
      </div>
      : <button className="button-secondary" type="button" disabled={busy} onClick={onEdit}>继续编辑策划方案</button>}
  </section>;
}
