"use client";

import Link from "next/link";

import type {
  CanonEntityDetailResponse,
  CharacterDraftProposal,
  CharacterEditProposalHistory,
  LLMProviderSettingsResponse,
} from "../../../lib/api/types";
import {existingCharacterAiFields, type ExistingCharacterAiField} from "../edit-proposals";

interface CharacterAIAssistantProps {
  placement: "canvas" | "sidebar";
  mode: "new_character" | "existing_character";
  canonical: CanonEntityDetailResponse | null;
  proposal: CharacterDraftProposal | null;
  brief: string;
  executionMode: "offline" | "live";
  providerSettings: LLMProviderSettingsResponse | null;
  providerSettingsError: string | null;
  loading: boolean;
  loadingLabel: string;
  error: string | null;
  errorDetails: {failureCategory: string; fieldPaths: string[]} | null;
  selectedFields: ExistingCharacterAiField[];
  namingIntent: "REDESIGN" | "POLISH";
  onNamingIntentChange: (intent: "REDESIGN" | "POLISH") => void;
  onBriefChange: (value: string) => void;
  briefRef: (input: HTMLTextAreaElement | null) => void;
  onExecutionModeChange: (value: "offline" | "live") => void;
  onFieldSelectionChange: (fields: ExistingCharacterAiField[]) => void;
  onGenerate: () => void;
  onOpenProposal: (proposalId: string) => void;
  onModeChange: (mode: "new_character" | "existing_character") => void;
}

function labelForField(field: string): string {
  const mapped = existingCharacterAiFields.find((item) => item.destination === field || item.key === field);
  return mapped?.label ?? field;
}

function failureCategoryLabel(category: string): string {
  const labels: Record<string, string> = {
    provider_failure: "服务调用失败",
    truncated: "输出未完成",
    json_parse: "JSON 解析失败",
    schema_mismatch: "输出字段或类型不匹配",
    missing_content: "缺少必要修改内容",
    out_of_scope_fields: "包含范围外字段",
    mapping_failure: "提案转换失败",
    processing_failure: "提案处理失败",
    context_too_large: "输入内容过长",
  };
  return labels[category] ?? "修改提案失败";
}

export function CharacterAIAssistant({
  placement,
  mode,
  canonical,
  proposal,
  brief,
  executionMode,
  providerSettings,
  providerSettingsError,
  loading,
  loadingLabel,
  error,
  errorDetails,
  selectedFields,
  namingIntent,
  onNamingIntentChange,
  onBriefChange,
  briefRef,
  onExecutionModeChange,
  onFieldSelectionChange,
  onGenerate,
  onOpenProposal,
  onModeChange,
}: CharacterAIAssistantProps) {
  const history: CharacterEditProposalHistory[] = proposal?.edit_context?.ai_history ?? [];
  const editReady = mode === "existing_character"
    && canonical !== null
    && proposal?.mode === "EXISTING_CHARACTER_EDIT";
  const providerReady = providerSettings?.configuration_status === "ready";
  const canGenerate = mode === "new_character"
    ? Boolean(brief.trim()) && (executionMode === "offline" || providerReady)
    : editReady && executionMode === "live" && providerReady && Boolean(brief.trim()) && selectedFields.length > 0;

  const toggleField = (field: ExistingCharacterAiField) => {
    const next = selectedFields.includes(field)
      ? selectedFields.filter((item) => item !== field)
      : [...selectedFields, field];
    onFieldSelectionChange(next);
  };

  const isCanvas = placement === "canvas";
  const Container = isCanvas ? "section" : "aside";
  return (
    <Container className={`workbench-ai${isCanvas ? " workbench-composer" : ""}`} aria-labelledby="assistant-heading">
      <header className="assistant-header">
        {isCanvas ? (
          <>
            <div>
              <h1 id="assistant-heading">新角色设计</h1>
              <p>从一个人物想法开始，生成提案后可以逐项编辑和审核。</p>
            </div>
            <button type="button" className="button-secondary" onClick={() => onModeChange("existing_character")}>修改已有角色</button>
          </>
        ) : <h2 id="assistant-heading">AI 创作助手</h2>}
      </header>

      {!isCanvas && <div className="assistant-mode-switch" role="group" aria-label="AI 创作模式">
        <button type="button" aria-pressed={mode === "new_character"} onClick={() => onModeChange("new_character")}>创建新角色</button>
        <button type="button" aria-pressed={mode === "existing_character"} onClick={() => onModeChange("existing_character")}>修改已有角色</button>
      </div>}

      {mode === "existing_character" && (
        <div className="assistant-context" role="status">
          {editReady
            ? <><strong>当前角色</strong><span>{canonical?.name} · ID 固定关联</span></>
            : canonical
              ? <><strong>已选择 {canonical.name}</strong><span>点击“修改已有角色”会恢复或创建关联草稿，随后可直接输入要求。</span></>
              : <><strong>先选择正式角色</strong><span>修改建议会绑定到稳定角色 ID，并且只进入草稿。</span></>}
        </div>
      )}

      <label className="assistant-label" htmlFor="character-ai-brief">
        {mode === "existing_character" ? "描述你希望如何修改" : "描述你想设计的角色"}
      </label>
      <textarea
        id="character-ai-brief"
        ref={briefRef}
        className="assistant-brief"
        maxLength={12000}
        value={brief}
        onChange={(event) => onBriefChange(event.target.value)}
        placeholder={mode === "existing_character"
          ? "例如：保留核心性格，把她的个人目标改得更明确……"
          : "描述人物定位、性格、背景或希望保留的设定……"}
      />
      <div className="assistant-brief-meta"><span>{brief.length.toLocaleString()} / 12,000</span></div>

      {mode === "existing_character" && (
        <fieldset className="assistant-scope">
          <legend>本次修改范围</legend>
          <p>只接受所选字段；其他 AI 输出不会覆盖当前草稿。</p>
          <div className="assistant-scope-list">
            {existingCharacterAiFields.map((field) => (
              <label key={field.key}>
                <input
                  type="checkbox"
                  checked={selectedFields.includes(field.key)}
                  onChange={() => toggleField(field.key)}
                />
                <span>{field.label}</span>
                {field.destination
                  ? <small>可应用到角色草稿</small>
                  : <small>作为未确认提案</small>}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {mode === "existing_character" && selectedFields.includes("name") && <label>命名意图<select aria-label="人物命名意图" value={namingIntent} onChange={(event) => onNamingIntentChange(event.target.value as "REDESIGN" | "POLISH")}>
        <option value="REDESIGN">重新设计 · 新的表达角度</option><option value="POLISH">润色 · 明确保留原意象</option>
      </select></label>}

      <div className="assistant-provider">
        <label htmlFor="character-execution-mode">生成方式</label>
        <select
          id="character-execution-mode"
          className="draft-input"
          value={executionMode}
          onChange={(event) => onExecutionModeChange(event.target.value as "offline" | "live")}
        >
          <option value="offline">离线示例</option>
          <option value="live">AI 生成</option>
        </select>
        {executionMode === "offline" ? (
          <p>{mode === "existing_character"
            ? "已有角色局部修改使用专用 AI 提案接口，请切换到 AI 生成。"
            : "用本地示例体验提案流程，无需配置模型。"}</p>
        ) : (
          <p>
            {providerSettings?.provider
              ? `${providerSettings.provider} / ${providerSettings.model ?? "模型未设置"}`
              : providerSettingsError
                ? "模型配置读取失败"
                : providerSettings
                  ? "尚未配置可用服务商"
                  : "正在确认模型配置"}
            {providerSettings?.configuration_status !== "ready" && " · 配置可用前不能生成。"}
          </p>
        )}
        {executionMode === "live" && (
          <Link href="/studio/settings">{providerSettings?.configuration_status === "ready" ? "管理模型 / API 设置" : "前往模型设置"}</Link>
        )}
      </div>

      <button className="button-primary assistant-generate" type="button" aria-busy={loading} disabled={!canGenerate || loading} onClick={onGenerate}>
        {loading ? loadingLabel : mode === "existing_character" ? "生成修改提案" : "生成角色提案"}
      </button>
      {mode === "new_character" && !brief.trim() && <p className="assistant-note" role="status">先填写角色描述，才能生成角色提案。</p>}
      {executionMode === "live" && providerSettings?.configuration_status !== "ready" && (
        <p className="assistant-note" role="status">
          {providerSettingsError
            ? "读取模型配置失败；请检查服务后重试，配置确认前不能生成。"
            : providerSettings
              ? "没有可用的模型配置；请先完成模型设置。"
              : "尚未确认模型配置；确认可用前不能生成。"}
        </p>
      )}
      {mode === "existing_character" && editReady && selectedFields.length === 0 && <p className="assistant-note" role="status">先选择至少一个可修改字段，再生成修改提案。</p>}
      {loading && <p className="assistant-note" role="status">当前请求正在处理中；完成后再提交下一项操作。</p>}
      {error && (
        <div className="assistant-error" role="alert">
          <p>{error}</p>
          {errorDetails && (
            <details>
              <summary>查看错误类别与字段</summary>
              <p>类别：{failureCategoryLabel(errorDetails.failureCategory)}</p>
              {errorDetails.fieldPaths.length > 0 && (
                <p>字段：{errorDetails.fieldPaths.map(labelForField).join("、")}</p>
              )}
            </details>
          )}
        </div>
      )}

      {mode === "existing_character" && !editReady && (
        <p className="assistant-note">{canonical
          ? "已有修改草稿会复用当前修订；没有草稿时会自动创建关联草稿。"
          : "从左侧选择正式角色，再点击上方“修改已有角色”。"}</p>
      )}

      {editReady && history.length > 0 && (
        <section className="assistant-proposals" aria-label="AI 修改提案历史">
          <div className="assistant-section-title">
            <h3>最近提案</h3>
            <span>{history.length}</span>
          </div>
          <div className="assistant-history-list">
            {history.slice().reverse().slice(0, 5).map((attempt) => {
              const decisions = Object.values(attempt.field_decisions);
              const accepted = decisions.filter((value) => value === "ACCEPTED").length;
              const rejected = decisions.filter((value) => value === "REJECTED").length;
              return (
                <button
                  className="assistant-history-item"
                  key={attempt.proposal_id}
                  type="button"
                  onClick={() => onOpenProposal(attempt.proposal_id)}
                >
                  <span className="assistant-history-copy">
                    <strong>{attempt.request || "角色修改建议"}</strong>
                    <small>{attempt.scope.map(labelForField).join("、")} · {accepted} 已接受 · {rejected} 已拒绝</small>
                  </span>
                  <time>{new Date(attempt.created_at).toLocaleDateString()}</time>
                </button>
              );
            })}
          </div>
        </section>
      )}
    </Container>
  );
}
