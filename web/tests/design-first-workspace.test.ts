import assert from "node:assert/strict";
import {test} from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {
  designFirstReuseIssue,
  DesignFirstGenerationWorkspace,
  DesignFirstFailureDiagnostics,
  DesignFirstMarkdownPreview,
  DesignFirstReviewWorkspace,
  SavedDesignFirstPlanWorkspace,
} from "../features/combat-designer/DesignFirstWorkspace";
import type {CombatDesignerGenerationRun} from "../lib/api/combat-designer-types";

test("Design-first preview renders headings, lists and inline emphasis", () => {
  const markup = renderToStaticMarkup(createElement(DesignFirstMarkdownPreview, {
    markdown: "# 方案\n\n- **资源路径**\n- `E` 触发后消耗状态\n\n1. 审核\n2. 保存",
  }));

  assert.match(markup, /<h1><span>方案<\/span><\/h1>/);
  assert.match(markup, /<ul><li><strong>资源路径<\/strong><\/li>/);
  assert.match(markup, /<code>E<\/code><span> 触发后消耗状态<\/span>/);
  assert.match(markup, /<ol><li><span>审核<\/span><\/li><li><span>保存<\/span><\/li><\/ol>/);
});

test("Design-first preview renders user text as text, not markup", () => {
  const markup = renderToStaticMarkup(createElement(DesignFirstMarkdownPreview, {
    markdown: "<script>alert('not executable')</script>",
  }));

  assert.match(markup, /&lt;script&gt;/);
  assert.doesNotMatch(markup, /<script>/);
});

test("history reuse uses the skill route and checks compatibility before submission", () => {
  const source = {
    run_id: "historical-run",
    created_at: "2026-12-17T00:00:00Z",
    status: "SUCCEEDED",
    stage_a_ready: true,
    brief: "Design test.",
    core_summary: "历史核心玩法",
    source_fingerprint: "fp-1",
    provider: "deepseek_official",
    model: "deepseek-flash",
    source_draft_revision: 2,
  };
  const current = {
    brief: "Design test.",
    sourceFingerprint: "fp-1",
    provider: "deepseek_official",
    model: "deepseek-flash",
  };
  assert.equal(designFirstReuseIssue(source, current), null);
  assert.equal(designFirstReuseIssue(source, {...current, model: "other-model"}), "与当前技能模型不匹配");
  assert.equal(designFirstReuseIssue(source, {...current, brief: "New brief"}), "创作要求已改变");
  assert.equal(designFirstReuseIssue(source, {...current, sourceFingerprint: "new-fp"}), "角色 Canon 已更新");

  const markup = renderToStaticMarkup(createElement(DesignFirstGenerationWorkspace, {
    ...current,
    characterName: "合成角色",
    draftName: "草稿 r3",
    intent: null,
    brief: "New brief",
    onBriefChange: () => undefined,
    briefDirty: false,
    hasDraftTarget: true,
    onSaveBrief: () => undefined,
    history: [source],
    historyStatus: "loaded",
    sourceRunId: source.run_id,
    onSourceRunChange: () => undefined,
    deliverableScope: undefined,
    onDeliverableScopeChange: () => undefined,
    onGenerateFull: () => undefined,
    fullDisabledReason: null,
    onGenerate: () => undefined,
    briefDisabled: false,
    saveDisabled: false,
    sourceDisabled: false,
    submitDisabled: false,
    generating: false,
  }));
  assert.match(markup, /创作要求已改变/);
  // A stale source in the optional text-only flow cannot block a new complete kit.
  assert.match(markup, /data-testid="full-kit-generate">生成完整技能组/);
  assert.ok(markup.indexOf('data-testid="full-kit-generate"') < markup.indexOf('data-testid="plan-only-options"'));
  assert.match(markup, /<details[^>]*data-testid="plan-only-options"[^>]*><summary>仅生成策划文稿/);
  assert.match(markup, /data-testid="design-first-generate" disabled/);
});

function designFirstPendingRun(): CombatDesignerGenerationRun {
  return {
    schema_version: "web-combat-skillkit-generation-run/0.1",
    run_id: "run-design-first-1",
    character_id: "char-1",
    source_fingerprint: "fp-1",
    brief: "Design test.",
    provider: "deepseek_official",
    model: "deepseek-flash",
    scope: ["all", "v6_design_first_markdown_v1"],
    status: "SUCCEEDED",
    current_stage: "human_review",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", human_review: "REVIEW_REQUIRED"},
    core_proposal: null,
    skill_proposal: {body: "# 方案\n正文", design_status: "PENDING_REVIEW"},
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [],
    created_at: "2026-12-17T00:00:00Z",
    updated_at: "2026-12-17T00:00:00Z",
    revision: 1,
    generation_mode: "design_first",
    generation_contract: "combat_designer_v6_unified",
  } as unknown as CombatDesignerGenerationRun;
}

test("Design-first validation diagnostics expose safe line locations and Chinese remediation", () => {
  const run = designFirstPendingRun();
  run.error = {
    code: "COMBAT_SKILLKIT_DESIGN_FIRST_DELIVERABLE_INVALID",
    message: "交付范围不符", stage: "skill_mechanics", reason_code: "DESIGN_FIRST_DELIVERABLE_INVALID",
    details: {
      field_paths: ["response.markdown.mixed_constellation_growth"],
      deliverable_diagnostics: [{field_path: "response.markdown.mixed_constellation_growth", message: "命座与突破混写，请分开。", line_number: 17, section: "命座", preview: "突破"}],
    },
  };
  const html = renderToStaticMarkup(createElement(DesignFirstFailureDiagnostics, {run}));
  assert.match(html, /第 17 行/);
  assert.match(html, /命座与突破混写/);
  assert.match(html, /突破/);
});

function reviewMarkup(overrides: Partial<Parameters<typeof DesignFirstReviewWorkspace>[0]> = {}) {
  return renderToStaticMarkup(createElement(DesignFirstReviewWorkspace, {
    history: [],
    historyStatus: "loaded",
    pendingCount: 0,
    showHistoryPicker: false,
    selectedRunId: "run-design-first-1",
    onLoadRun: () => undefined,
    run: designFirstPendingRun(),
    proposalMarkdown: "# 方案\n正文",
    stageASourceRunId: null,
    characterName: "合成角色",
    statusLabel: "策划方案待审核",
    reviewStatus: "PENDING_REVIEW",
    draftBindingMatches: false,
    sourceVersionMatches: true,
    busy: false,
    generationActive: false,
    onCancel: () => undefined,
    sourceMode: false,
    onSourceModeChange: () => undefined,
    markdown: "# 方案\n正文",
    onMarkdownChange: () => undefined,
    revisionFeedback: "",
    onRevisionFeedbackChange: () => undefined,
    revising: false,
    canRevise: true,
    onRevise: () => undefined,
    rejectionFeedback: "",
    onRejectionFeedbackChange: () => undefined,
    currentDraftLabel: null,
    canSaveToCurrentDraft: false,
    canSaveAsNew: true,
    onReview: () => undefined,
    rejectedFeedback: null,
    ...overrides,
  }));
}

test("Design-first review hides disabled overwrite-save button when character has no existing draft", () => {
  const markup = reviewMarkup();

  assert.doesNotMatch(markup, /保存到当前草稿/);
  assert.match(markup, /另存为新草稿/);
  assert.match(markup, /按意见最小修改当前方案/);
});

test("Design-first history exposes offline replay only for a complete saved failed response", () => {
  const run = designFirstPendingRun();
  run.status = "FAILED";
  run.current_stage = "skill_mechanics";
  run.skill_proposal = null;
  run.error = {
    code: "COMBAT_SKILLKIT_DESIGN_FIRST_DELIVERABLE_INVALID",
    message: "章节不符合交付范围", stage: "skill_mechanics", reason_code: "DESIGN_FIRST_DELIVERABLE_INVALID",
    details: {diagnostic_artifact_status: "AVAILABLE", diagnostic_artifact_truncated: false},
  } as NonNullable<typeof run.error>;
  const failed = {run, statusLabel: "策划生成失败", reviewStatus: null, proposalMarkdown: null, onReplay: () => undefined};
  run.error.details.field_paths = ["response.markdown.mixed_constellation_growth"];
  const markup = reviewMarkup(failed);
  assert.match(markup, /离线复核原稿/);
  assert.match(markup, /命座、突破成长与数值设计混写/);
  assert.doesNotMatch(markup, /mixed_constellation_growth/);
  assert.doesNotMatch(markup, /正在生成|方案保存在生成记录中/);
  assert.match(reviewMarkup({...failed, busy: true}), /disabled="">离线复核原稿/);
  run.error.details.diagnostic_artifact_truncated = true;
  assert.doesNotMatch(reviewMarkup(failed), /离线复核原稿/);
});

test("a changed character source prevents editing, saving and sending revision feedback", () => {
  const markup = reviewMarkup({
    sourceVersionMatches: false, canSaveToCurrentDraft: false, canSaveAsNew: false,
    revisionFeedback: "已有意见", sourceMode: true,
  });
  assert.match(markup, /角色 Canon 来源版本已变化/);
  assert.match(markup, /正文/);
  assert.doesNotMatch(markup, /编辑源码|按意见最小修改当前方案|保存到当前草稿|另存为新草稿/);
});

test("Design-first review only reports ongoing generation for active runs", () => {
  const run = designFirstPendingRun();
  run.skill_proposal = null;
  const state = {run, reviewStatus: null, proposalMarkdown: null};
  run.status = "CANCELLED";
  assert.doesNotMatch(reviewMarkup({...state, statusLabel: "已取消"}), /正在生成|停止后续策划生成/);
  run.status = "RUNNING";
  const active = reviewMarkup({...state, statusLabel: "进行中", generationActive: true});
  assert.match(active, /正在生成/);
  assert.match(active, /停止后续策划生成/);
  run.effective_status = "INTERRUPTED_UNKNOWN";
  const interrupted = reviewMarkup({...state, statusLabel: "正在生成", generationActive: true});
  assert.match(interrupted, /生成状态待确认/);
  assert.doesNotMatch(interrupted, /正在生成|停止后续策划生成/);
});

test("Design-first review distinguishes direct planning, same-run and reused concepts", () => {
  const run = designFirstPendingRun();
  run.stage_status.core_concept = "NOT_STARTED";
  assert.match(reviewMarkup({run}), /Stage A 来源：已跳过，直接生成策划/);
  run.stage_status.core_concept = "SUCCEEDED";
  run.core_proposal = {concept: "核心玩法"};
  assert.match(reviewMarkup({run}), /Stage A 来源：run-design-first-1/);
  assert.match(reviewMarkup({run, stageASourceRunId: "history-2"}), /Stage A 来源：history-2/);
});

test("clearing pending Markdown keeps the preview empty and prevents a blank save or revision", () => {
  const empty = {markdown: "", revisionFeedback: "修改反馈", currentDraftLabel: "草稿", canSaveToCurrentDraft: true};
  const preview = reviewMarkup(empty);
  assert.doesNotMatch(preview, /正文/);
  assert.match(preview, /策划内容为空/);
  assert.match(preview, /disabled="">保存到当前草稿/);
  assert.match(preview, /disabled="">另存为新草稿/);
  assert.match(preview, /disabled="">按意见最小修改当前方案/);
  assert.match(reviewMarkup({...empty, sourceMode: true}), /data-testid="design-first-markdown"[^>]*><\/textarea>/);
});

test("in-flight revisions and saves lock only the corresponding draft editor", () => {
  for (const state of [{busy: true}, {revising: true}]) {
    assert.match(reviewMarkup({sourceMode: true, ...state}), /<textarea[^>]*data-testid="design-first-markdown"[^>]*disabled/);
  }
  assert.doesNotMatch(reviewMarkup({sourceMode: true}), /<textarea[^>]*data-testid="design-first-markdown"[^>]*disabled/);
  const saved = renderToStaticMarkup(createElement(SavedDesignFirstPlanWorkspace, {
    plan: {
      schema_version: "combat-design-first-plan/1.0",
      source_run_id: "run-design-first-1",
      source_fingerprint: "fp-1",
      original_markdown: "原稿",
      reviewed_markdown: "审核稿",
      saved_at: "2026-12-17T00:00:00Z",
      engineering_status: "NOT_ENGINEERED",
    },
    markdown: "正在保存的修改",
    editing: true, dirty: true, conflict: false, notice: "", busy: true,
    onMarkdownChange: () => undefined, onSave: () => undefined, onCancel: () => undefined,
    onReload: () => undefined, onEdit: () => undefined,
  }));
  assert.match(saved, /<textarea[^>]*data-testid="saved-design-first-plan-editor"[^>]*disabled/);
});

test("Design-first review keeps both save buttons when an existing draft target exists", () => {
  const markup = renderToStaticMarkup(createElement(DesignFirstReviewWorkspace, {
    history: [],
    historyStatus: "loaded",
    pendingCount: 0,
    showHistoryPicker: false,
    selectedRunId: "run-design-first-1",
    onLoadRun: () => undefined,
    run: designFirstPendingRun(),
    proposalMarkdown: "# 方案\n正文",
    stageASourceRunId: null,
    characterName: "薇尔汀",
    statusLabel: "策划方案待审核",
    reviewStatus: "PENDING_REVIEW",
    draftBindingMatches: true,
    sourceVersionMatches: true,
    busy: false,
    generationActive: false,
    onCancel: () => undefined,
    sourceMode: false,
    onSourceModeChange: () => undefined,
    markdown: "# 方案\n正文",
    onMarkdownChange: () => undefined,
    revisionFeedback: "修改第1条",
    onRevisionFeedbackChange: () => undefined,
    revising: false,
    canRevise: true,
    onRevise: () => undefined,
    rejectionFeedback: "",
    onRejectionFeedbackChange: () => undefined,
    currentDraftLabel: "草稿 A",
    canSaveToCurrentDraft: true,
    canSaveAsNew: true,
    onReview: () => undefined,
    rejectedFeedback: null,
  }));

  assert.match(markup, /保存到当前草稿/);
  assert.match(markup, /另存为新草稿/);
});
