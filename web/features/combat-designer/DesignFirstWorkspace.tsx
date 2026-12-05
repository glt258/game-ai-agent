import type {ReactElement} from "react";
import type {
  CombatDesignFirstHistoryRun,
  CombatDesignFirstPlan,
  CombatDesignerGenerationRun,
} from "../../lib/api/combat-designer-types";
import type {CombatDesignerModuleIntent} from "./module-navigation";

type DesignFirstHistoryStatus = "idle" | "loading" | "loaded" | "error";

function renderDesignFirstInline(text: string, keyPrefix: string): ReactElement[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g).filter(Boolean).map((part, index) => {
    const key = `${keyPrefix}:${index}`;
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={key}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={key}>{part.slice(1, -1)}</code>;
    if (part.startsWith("*") && part.endsWith("*")) return <em key={key}>{part.slice(1, -1)}</em>;
    return <span key={key}>{part}</span>;
  });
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
  onGenerate,
  briefDisabled,
  saveDisabled,
  sourceDisabled,
  submitDisabled,
  generating,
  provider,
  model,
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
  onGenerate: () => void;
  briefDisabled: boolean;
  saveDisabled: boolean;
  sourceDisabled: boolean;
  submitDisabled: boolean;
  generating: boolean;
  provider: string;
  model: string;
}) {
  return <section className="combat-design-first-workspace" aria-label="Design-first 技能策划" data-testid="design-first-start">
    <header className="combat-module-section-heading">
      <div>
        <p className="section-label">完整策划 · 未工程化</p>
        <h2>为 {characterName} 设计技能组</h2>
        <p>先完成角色技能策划。生成不会创建或覆盖草稿；只有你明确保存，方案才会进入当前草稿或新草稿。</p>
      </div>
      {draftName && <span className="combat-status-pill">当前草稿：{draftName}</span>}
    </header>
    {intent === "redesign_skills" && <aside className="context-notice" role="status" aria-label="技能重新设计" data-testid="skill-redesign-intent">
      <strong>重新设计当前角色技能</strong>
      <p>当前角色与草稿保持选中；进入此页不会新建 Draft 或发起模型请求。</p>
    </aside>}
    <label className="combat-design-first-brief skill-field">
      <span>创作要求</span>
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
        placeholder="描述你希望的战斗定位、人物表达、技能玩法、队伍协同和设计边界。"
      />
    </label>
    <div className="combat-design-first-actions">
      <div>
        <p className="combat-design-first-save-state" role="status">{briefDirty
          ? hasDraftTarget ? "创作要求尚未写入当前草稿" : "创作要求暂存在本机"
          : hasDraftTarget ? "创作要求已保存到当前草稿" : "尚未选择草稿"}</p>
        {briefDirty && hasDraftTarget && <button className="button-secondary" type="button" disabled={saveDisabled} onClick={() => onSaveBrief(brief)}>保存创作要求</button>}
      </div>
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
            return <option key={item.run_id} value={item.run_id}>{title} · {date}</option>;
          })}
        </select>
      </label>
      <button
        className="button-primary combat-design-first-submit"
        type="button"
        data-testid="design-first-generate"
        disabled={submitDisabled}
        onClick={onGenerate}
      >{generating ? "正在生成策划方案…" : "生成完整技能策划"}</button>
    </div>
    {historyStatus === "error" && <p role="status">历史策划列表暂不可用；仍可生成新的核心玩法。</p>}
    <details className="combat-design-first-advanced">
      <summary>生成与工程状态</summary>
      <p>模型：{provider} / {model}</p>
      <p>复用来源在模型调用前核对角色、创作要求、Canon 指纹、草稿修订和模型；不转移来源 Run 预算。</p>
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
  sourceMode,
  onSourceModeChange,
  markdown,
  onMarkdownChange,
  rejectionFeedback,
  onRejectionFeedbackChange,
  currentDraftLabel,
  canSaveToCurrentDraft,
  canSaveAsNew,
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
  sourceMode: boolean;
  onSourceModeChange: (sourceMode: boolean) => void;
  markdown: string;
  onMarkdownChange: (markdown: string) => void;
  rejectionFeedback: string;
  onRejectionFeedbackChange: (feedback: string) => void;
  currentDraftLabel: string | null;
  canSaveToCurrentDraft: boolean;
  canSaveAsNew: boolean;
  onReview: (action: "accept" | "reject", saveAsNew?: boolean) => void;
  rejectedFeedback: string | null;
}) {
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
        <div><p className="section-label">策划方案 · {statusLabel}</p><h2>完整技能组</h2></div>
        <span className="combat-status-pill" data-status={reviewStatus === "CONFIRMED" ? "complete" : "pending"}>{statusLabel}</span>
      </header>
      <p>方案保存在生成记录中。未审核前不会写入草稿；保存后仍属于策划稿，不代表 Runtime 已验证。</p>
      {run.input_authoring_draft && !draftBindingMatches && <p role="alert" data-testid="design-first-draft-binding-conflict">生成时来源 Draft 为修订 {run.input_authoring_draft.revision}，当前选择的草稿已变化。为保护现有内容，“保存到当前草稿”已禁用；可以将方案另存为新草稿。</p>}
      {!sourceVersionMatches && <p role="alert" data-testid="design-first-character-source-conflict">角色 Canon 来源版本已变化。这份历史方案仍可查看，但不能写入当前草稿；可以另存为新草稿。</p>}
      <details className="combat-design-first-run-details">
        <summary>查看来源与运行信息</summary>
        <p>角色：{characterName}</p>
        <p>Run：{run.run_id} · {run.provider} / {run.model}</p>
        <p>Stage A 来源：{stageASourceRunId ?? run.run_id}</p>
      </details>
      {generationActive && <button className="button-secondary" type="button" disabled={busy} onClick={onCancel}>停止后续策划生成</button>}
      {proposalMarkdown !== null && <>
        <div className="combat-design-first-view-switch" role="group" aria-label="策划方案显示方式">
          <button className={sourceMode ? "button-secondary" : "button-primary"} type="button" aria-pressed={!sourceMode} onClick={() => onSourceModeChange(false)}>阅读方案</button>
          {reviewStatus === "PENDING_REVIEW" && <button className={sourceMode ? "button-primary" : "button-secondary"} type="button" aria-pressed={sourceMode} onClick={() => onSourceModeChange(true)}>编辑源码</button>}
        </div>
        {sourceMode && reviewStatus === "PENDING_REVIEW"
          ? <label className="skill-field"><span>策划方案 Markdown 源码</span><textarea aria-label="完整技能策划方案（Markdown）" data-testid="design-first-markdown" rows={24} value={markdown} onChange={(event) => onMarkdownChange(event.target.value)} /></label>
          : <DesignFirstMarkdownPreview markdown={markdown || proposalMarkdown} />}
        {reviewStatus === "PENDING_REVIEW" && <>
          <label className="skill-field"><span>拒绝原因（可选）</span><textarea aria-label="拒绝策划方案的反馈" data-testid="design-first-rejection-feedback" rows={3} maxLength={2000} value={rejectionFeedback} onChange={(event) => onRejectionFeedbackChange(event.target.value)} /></label>
          {currentDraftLabel && <p role="status">当前目标：{currentDraftLabel}。也可以另存为独立方案。</p>}
          {!run.input_authoring_draft && <p role="status">该历史 Run 没有来源 Draft 绑定；保存到当前草稿前会要求你确认目标和 revision。</p>}
          <div className="combat-ai-actions">
            <button className="button-primary" type="button" disabled={!canSaveToCurrentDraft || busy} onClick={() => onReview("accept")}>保存到当前草稿</button>
            <button className="button-primary" type="button" disabled={!canSaveAsNew || busy} onClick={() => onReview("accept", true)}>另存为新草稿</button>
            <button className="button-secondary" type="button" disabled={busy} onClick={() => onReview("reject")}>拒绝方案</button>
          </div>
        </>}
      </>}
      {!run.skill_proposal && <p role="status">正在生成 Stage A 与完整策划；草稿尚未修改。</p>}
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
      <span className="combat-status-pill" data-status="complete">结构化技能尚未录入 · Runtime 未工程化</span>
    </header>
    <p>这份 Markdown 已保存在当前草稿，可继续阅读和编辑。保存策划文本不会自动生成 Typed 机制、编译 Runtime 或修改 Canon。</p>
    {editing
      ? <label className="skill-field">
        <span>编辑已保存的策划方案</span>
        <textarea aria-label="编辑已保存策划方案" data-testid="saved-design-first-plan-editor" rows={24} value={markdown} onChange={(event) => onMarkdownChange(event.target.value)} />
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
