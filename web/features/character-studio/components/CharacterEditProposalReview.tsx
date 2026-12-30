"use client";

import {useState} from "react";

import type {
  CanonEntityDetailResponse,
  CharacterEditProposalHistory,
  CharacterDraftProposal,
} from "../../../lib/api/types";
import {existingCharacterAiFields} from "../edit-proposals";

type ReviewMode = "compare" | "reading";

interface CharacterEditProposalReviewProps {
  canonical: CanonEntityDetailResponse;
  proposal: CharacterDraftProposal;
  suggestion: CharacterEditProposalHistory;
  saving: boolean;
  saveError: string | null;
  onAcceptField: (proposalId: string, field: string) => void;
  onRejectField: (proposalId: string, field: string) => void;
  onReturnToProfile: () => void;
  onChooseName: (proposalId: string, name: string) => Promise<boolean>;
}

interface ReviewField {
  key: string;
  value: unknown;
}

function proposalFields(suggestion: CharacterEditProposalHistory): ReviewField[] {
  return [
    ...Object.entries(suggestion.suggested_changes).map(([key, value]) => ({key, value})),
    ...Object.entries(suggestion.proposal_only_changes).map(([key, value]) => ({key, value})),
  ];
}

function valueAtPath(source: object, path: string): unknown {
  return path.split(".").reduce<unknown>((value, key) => {
    if (!value || typeof value !== "object") return undefined;
    return (value as Record<string, unknown>)[key];
  }, source);
}

function currentValueFor(
  canonical: CanonEntityDetailResponse,
  proposal: CharacterDraftProposal,
  field: string,
): unknown {
  const profile = canonical.sections.character?.profile;
  if (!profile) return undefined;

  const editContext = proposal.edit_context;
  if (editContext && Object.hasOwn(editContext.accepted_changes, field)) {
    return editContext.accepted_changes[field];
  }
  if (editContext && Object.hasOwn(editContext.proposal_only_changes, field)) {
    return editContext.proposal_only_changes[field];
  }
  if (field.includes(".")) return valueAtPath(profile, field);

  const sourcePaths: Record<string, string> = {
    background: "narrative.personal_conflict",
    relationship_ideas: "life.social_connections",
    knowledge_scope: "agent_profile.default_information_behavior",
  };
  const draftValue = proposal.edit_context?.proposal_only_changes[field];
  return draftValue ?? (sourcePaths[field] ? valueAtPath(profile, sourcePaths[field]) : undefined);
}

const WEAPON_DESIGN_FIELD_LABELS: ReadonlyArray<readonly [string, string]> = [
  ["name", "武器名称"],
  ["form", "武器形态"],
  ["category", "类别"],
  ["operation", "使用方式"],
  ["combat_expression", "战斗表现"],
  ["special_properties", "特殊性质"],
  ["character_connection", "人物关联"],
  ["limitations", "设计限制"],
];

function formatValue(value: unknown, field: string): string {
  if (value === undefined || value === null || value === "") return "未填写";
  if (field === "weapon_design" && typeof value === "object" && !Array.isArray(value)) {
    const weapon = value as Record<string, unknown>;
    return WEAPON_DESIGN_FIELD_LABELS.map(([key, label]) => {
      const content = weapon[key];
      return `${label}\n${typeof content === "string" && content.trim() ? content : "未填写"}`;
    }).join("\n\n");
  }
  if (Array.isArray(value)) {
    return value.map((item) => {
      if (item && typeof item === "object") {
        const connection = item as Record<string, unknown>;
        const kind = typeof connection.type === "string" ? connection.type : "关系";
        const description = typeof connection.description === "string" ? connection.description : "";
        return description ? `${kind}：${description}` : kind;
      }
      return String(item);
    }).join("\n\n");
  }
  return typeof value === "string" ? value : String(value);
}

function labelForField(field: string): string {
  return existingCharacterAiFields.find((item) => item.destination === field || item.key === field)?.label ?? field;
}

function decisionLabel(decision: string | undefined): string {
  if (decision === "ACCEPTED") return "已应用到草稿";
  if (decision === "REJECTED") return "已拒绝";
  return "待决定";
}

export function CharacterEditProposalReview({
  canonical,
  proposal,
  suggestion,
  saving,
  saveError,
  onAcceptField,
  onRejectField,
  onReturnToProfile,
  onChooseName,
}: CharacterEditProposalReviewProps) {
  const fields = proposalFields(suggestion);
  const [activeField, setActiveField] = useState(fields[0]?.key ?? "");
  const [mode, setMode] = useState<ReviewMode>("compare");
  const [manualName, setManualName] = useState<string | null>(null);

  const field = fields.find((item) => item.key === activeField) ?? fields[0];
  const decision = field ? suggestion.field_decisions[field.key] : undefined;

  return (
    <section className="workbench-main proposal-review-main" data-ai-review-key={`character:${suggestion.proposal_id}`} aria-label="AI 修改提案审阅">
      <header className="workbench-profile-header proposal-review-header">
        <div className="workbench-heading-copy">
          <p className="workspace-kicker">{canonical.name} · AI 修改提案</p>
          <h1 tabIndex={-1} data-ai-review-heading>审阅人物设定修改</h1>
          <div className="workbench-meta-row">
            <span className="status-pill status-draft">待人工决定</span>
            <span>{fields.length} 个字段</span>
            <span>目标角色 ID 不变</span>
          </div>
        </div>
        <div className="proposal-review-header-actions">
          <button className="button-secondary" type="button" disabled={saving} onClick={onReturnToProfile}>返回人物档案</button>
        </div>
      </header>

      <div className="proposal-review-toolbar">
        <div className="proposal-review-view-switch" role="group" aria-label="提案阅读视图">
          <button type="button" aria-pressed={mode === "compare"} onClick={() => setMode("compare")}>修改对比</button>
          <button type="button" aria-pressed={mode === "reading"} onClick={() => setMode("reading")}>专注阅读</button>
        </div>
        <span>接受会保存到当前修改草稿，不会写入正式 Canon。</span>
      </div>
      {saveError && <div className="notice" role="alert"><strong>草稿未保存</strong><span>{saveError}</span></div>}

      {fields.length === 0 || !field ? (
        <div className="canvas-empty-state"><strong>提案中没有可审阅字段</strong></div>
      ) : (
        <div className="proposal-review-layout">
          <nav className="proposal-review-field-nav" aria-label="提案字段">
            {fields.map((item, index) => {
              const fieldDecision = suggestion.field_decisions[item.key];
              return (
                <button
                  key={item.key}
                  type="button"
                  aria-current={field.key === activeField ? "page" : undefined}
                  onClick={() => setActiveField(item.key)}
                >
                  <span className="proposal-review-field-index">{String(index + 1).padStart(2, "0")}</span>
                  <span className="proposal-review-field-copy">
                    <strong>{labelForField(item.key)}</strong>
                    <small>{decisionLabel(fieldDecision)}</small>
                  </span>
                </button>
              );
            })}
          </nav>

          <section className="proposal-review-detail" aria-label={`${labelForField(field.key)} 修改内容`}>
            <div className="proposal-review-detail-heading">
              <div>
                <p className="workspace-kicker">字段 {fields.findIndex((item) => item.key === field.key) + 1} / {fields.length}</p>
                <h2>{labelForField(field.key)}</h2>
              </div>
              <span className={`status-pill ${decision === "ACCEPTED" ? "status-canon" : "status-draft"}`}>
                {decisionLabel(decision)}
              </span>
            </div>

            {mode === "compare" ? (
              <div className="proposal-review-compare">
                <section className="proposal-review-value" aria-label="当前内容">
                  <h3>当前内容</h3>
                  <div className="proposal-review-prose">{formatValue(currentValueFor(canonical, proposal, field.key), field.key)}</div>
                </section>
                <section className="proposal-review-value proposal-review-suggestion" aria-label="AI 建议内容">
                  <h3>AI 建议</h3>
                  <div className="proposal-review-prose">{formatValue(field.value, field.key)}</div>
                </section>
              </div>
            ) : (
              <article className="proposal-review-reading" aria-label="建议正文">
                <p className="proposal-review-reading-label">AI 建议正文</p>
                <div className="proposal-review-prose">{formatValue(field.value, field.key)}</div>
              </article>
            )}

            {decision === "PENDING" ? (
              <>
              {field.key === "name.display_name" && <div aria-label="人物名称候选">
                {suggestion.name_candidates?.map((candidate) => <label key={candidate.name}>
                  <input type="radio" name={`character-name-${suggestion.proposal_id}`} checked={field.value === candidate.name} disabled={saving} onChange={() => {setManualName(null); void onChooseName(suggestion.proposal_id, candidate.name);}} />
                  <strong>{candidate.name}</strong> · {candidate.direction}<p>{candidate.rationale}</p>
                </label>)}
                {suggestion.naming_warnings?.map((warning, index) => <p key={index}>DESIGN_WARNING：{warning}</p>)}
                <label>手动调整名称<input aria-label="人物候选名称手动调整" value={manualName ?? String(field.value)} onChange={(event) => setManualName(event.target.value)} /></label>
                <button type="button" disabled={saving || manualName === null} onClick={() => void onChooseName(suggestion.proposal_id, manualName ?? "").then((saved) => {if (saved) setManualName(null);})}>保存候选名称</button>
              </div>}
              <div className="proposal-review-actions">
                <button className="button-primary" type="button" disabled={saving || manualName !== null} onClick={() => onAcceptField(suggestion.proposal_id, field.key)}>
                  {existingCharacterAiFields.some((item) => item.destination === field.key && item.destination !== null)
                    ? "应用到草稿"
                    : "接受为提案"}
                </button>
                <button className="button-ghost" type="button" disabled={saving} onClick={() => onRejectField(suggestion.proposal_id, field.key)}>拒绝此字段</button>
              </div>
              </>
            ) : (
              <p className="proposal-review-decision-note">此字段{decision === "ACCEPTED" ? "已保存到草稿" : "已拒绝"}。其他字段仍可单独审阅。</p>
            )}

            <details className="proposal-review-request">
              <summary>查看原始修改要求</summary>
              <p>{suggestion.request}</p>
            </details>
          </section>
        </div>
      )}
    </section>
  );
}
