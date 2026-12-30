"use client";

import {useEffect, useRef, useState, useSyncExternalStore} from "react";

import {ProposalNameChoices} from "./ProposalNameChoices";

import type {
  CharacterDraftProposal,
  CharacterDraftProposalValidationResponse,
  CharacterGenerationProposalResponse,
  CharacterGenerationRequest,
  CharacterGenerationResponse,
  ConceptCandidate,
  ConceptSelection,
  CharacterProposalReviewState,
  LiveJobStatusResponse,
} from "../../../lib/api/types";
import {
  formatElapsed,
  generationStages,
  resolveStageIndex,
  stageAriaValueText,
  stageSnapshot,
  type StageSnapshot,
} from "../generation-stage-progress";
import {projectSavedCharacterDraft} from "../character-planner-view";
import {CharacterView} from "./views/CharacterView";

export function requestWithSelectedConcept(
  request: CharacterGenerationRequest,
  selectedConcept: ConceptCandidate,
  candidates: ConceptCandidate[] = [],
  resolvedIntent?: Record<string, unknown> | null,
): CharacterGenerationRequest {
  return {
    ...request,
    selected_concept_seed: selectedConcept,
    ...(candidates.length > 0 ? {concept_candidates: candidates} : {}),
    ...(resolvedIntent ? {resolved_intent: resolvedIntent} : {}),
  };
}

export function isCharacterGenerationProposalResponse(
  value: unknown,
): value is CharacterGenerationProposalResponse {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const response = value as Record<string, unknown>;
  return response.schema_version === "web-character-generation-proposal/0.1"
    && (response.status === "review_required" || response.status === "rejected")
    && typeof response.request === "object"
    && response.request !== null
    && typeof response.proposal === "object"
    && response.proposal !== null
    && Array.isArray(response.validators)
    && Array.isArray(response.model_invocations)
    && Array.isArray(response.pipeline)
    && typeof response.usage_summary === "object"
    && response.usage_summary !== null
    && typeof response.audit === "object"
    && response.audit !== null;
}

export function isCompletedCharacterGenerationResponse(
  value: unknown,
): value is CharacterGenerationResponse {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const response = value as Record<string, unknown>;
  return response.schema_version === "web-character-generation/0.1"
    && response.status === "completed";
}

const liveGenerationPhaseLabels: Record<string, string> = {
  request_validation: "校验请求",
  v2_generation: "准备生成角色方案",
  concept_search: "生成候选方向",
  selector: "筛选候选方向",
  planner: "规划角色设定",
  generator: "生成角色提案",
  canon_check: "检查设定",
  repair: "修复草稿",
  evaluation: "评估提案",
  response_mapping: "整理生成结果",
};

function reexpandButtonText(
  status: LiveJobStatusResponse["status"] | null | undefined,
  phase: string | null | undefined,
): string {
  if (status === "PENDING") return "排队中…";
  if (status === "RUNNING" && phase) {
    return `${liveGenerationPhaseLabels[phase] ?? "生成中"}…`;
  }
  return "展开中…";
}

function usePrefersReducedMotion(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
        return () => {};
      }
      const query = window.matchMedia("(prefers-reduced-motion: reduce)");
      query.addEventListener("change", onChange);
      return () => query.removeEventListener("change", onChange);
    },
    () => typeof window !== "undefined"
      && typeof window.matchMedia === "function"
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false,
  );
}

/**
 * Segmented stage bar plus elapsed-time copy.
 *
 * The bar is purely presentational: assistive tech receives a step description
 * through `aria-valuetext`, never `aria-valuenow`, and no percentage is printed.
 */
export function GenerationStageBar({
  snapshot, reduceMotion = false, compact = false,
}: {
  snapshot: StageSnapshot;
  reduceMotion?: boolean;
  compact?: boolean;
}) {
  return (
    <div className={`concept-stage-progress${compact ? " is-compact" : ""}${snapshot.pending ? " is-pending" : ""}`}>
      <div className="concept-stage-head">
        <strong>
          {snapshot.pending
            ? "正在等待生成服务排队…"
            : `${snapshot.stageLabel} · 已用 ${formatElapsed(snapshot.stageElapsedMs)}`}
        </strong>
        <span>总用时 {formatElapsed(snapshot.totalElapsedMs)}</span>
      </div>
      <div className="concept-stage-bar-wrap" role="progressbar" aria-valuetext={stageAriaValueText(snapshot)}>
        <ol className="concept-stage-bar" aria-hidden="true">
          {snapshot.stages.map((stage, index) => {
            const done = index < snapshot.activeIndex;
            const active = index === snapshot.activeIndex;
            return (
              <li
                key={stage.id}
                className={`concept-stage${done ? " is-done" : ""}${active ? " is-active" : ""}`}
              >
                <span className="concept-stage-label">{stage.label}</span>
                <span className="concept-stage-track">
                  <span
                    className="concept-stage-fill"
                    style={{width: `${Math.round(snapshot.fill[index] * 100)}%`}}
                  />
                  {active && !reduceMotion && <span className="concept-stage-sweep" />}
                </span>
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}

export function CharacterGenerationActivity({
  status, phase, switching = false, startedAt = null,
}: {
  status?: LiveJobStatusResponse["status"] | null;
  phase?: string | null;
  switching?: boolean;
  startedAt?: number | null;
}) {
  const stages = generationStages(switching);
  const reduceMotion = usePrefersReducedMotion();
  // The latest phase and task start timestamp are mirrored into refs so the
  // ticking callback can read them without restarting the interval; state is
  // only written from that callback, which React 19 permits.
  const phaseRef = useRef<string | null | undefined>(phase);
  const startedAtRef = useRef<number | null | undefined>(startedAt);
  useEffect(() => {
    phaseRef.current = phase;
  }, [phase]);
  useEffect(() => {
    startedAtRef.current = startedAt;
  }, [startedAt]);

  const [clock, setClock] = useState({
    startedAt: 0,
    enteredAt: 0,
    now: 0,
    reachedIndex: -1,
    lastPhase: undefined as string | null | undefined,
  });

  useEffect(() => {
    const tick = () => {
      setClock((previous) => {
        const now = Date.now();
        const current = phaseRef.current;
        const externalStart = startedAtRef.current;
        const validExternalStart = typeof externalStart === "number" && Number.isFinite(externalStart) && externalStart > 0
          ? externalStart
          : null;
        const index = resolveStageIndex(current, stages);
        const changed = previous.lastPhase !== current;
        const reached = index !== null && index > previous.reachedIndex
          ? index
          : previous.reachedIndex;
        if (previous.startedAt === 0) {
          return {
            startedAt: validExternalStart ?? now,
            enteredAt: now,
            now,
            reachedIndex: reached,
            lastPhase: current,
          };
        }
        return {
          ...previous,
          startedAt: validExternalStart ?? previous.startedAt,
          now,
          enteredAt: changed ? now : previous.enteredAt,
          reachedIndex: changed ? reached : previous.reachedIndex,
          lastPhase: current,
        };
      });
    };
    const timer = window.setInterval(tick, 500);
    return () => window.clearInterval(timer);
  }, [stages]);

  const snapshot = stageSnapshot({
    status,
    phase,
    switching,
    enteredAt: clock.enteredAt,
    startedAt: clock.startedAt,
    now: clock.now || clock.startedAt,
    reachedIndex: clock.reachedIndex,
  });

  return (
    <div className={`concept-activity${switching ? " is-switching" : ""}`} role="status" aria-live="polite">
      <GenerationStageBar snapshot={snapshot} reduceMotion={reduceMotion} compact={switching} />
      {!switching && (
        <div className="concept-previews" aria-hidden="true">
          {[1, 2, 3].map((index) => <span key={index}>0{index}<i /></span>)}
        </div>
      )}
    </div>
  );
}

interface CharacterDraftProposalWorkspaceProps {
  result: CharacterGenerationProposalResponse;
  proposal: CharacterDraftProposal;
  reviewState: CharacterProposalReviewState;
  validation: CharacterDraftProposalValidationResponse | null;
  validationPending: boolean;
  validationError: string | null;
  saved: boolean;
  revision: number | null;
  proposalDirty: boolean;
  savePending: boolean;
  saveError: string | null;
  onProposalChange: (proposal: CharacterDraftProposal) => void;
  onSave: () => void;
  onValidate: () => void;
  onReject: () => void;
  onSelectConceptDirection?: (candidate: ConceptCandidate) => void;
  reexpandingConceptId?: string | null;
  reexpandError?: string | null;
  reexpandStatus?: LiveJobStatusResponse["status"] | null;
  reexpandPhase?: string | null;
  cachedConceptIds?: string[];
}

export function ConceptDirectionCards({
  candidates,
  selection,
  disabled = false,
  onSelect,
  reexpandingConceptId,
  reexpandError,
  reexpandStatus,
  reexpandPhase,
  cachedConceptIds = [],
}: {
  candidates: ConceptCandidate[];
  selection?: ConceptSelection | null;
  disabled?: boolean;
  onSelect?: (candidate: ConceptCandidate) => void;
  reexpandingConceptId?: string | null;
  reexpandError?: string | null;
  reexpandStatus?: LiveJobStatusResponse["status"] | null;
  reexpandPhase?: string | null;
  cachedConceptIds?: string[];
}) {
  if (candidates.length === 0) return null;
  const selectedId = selection?.selected_concept_id ?? candidates.find((candidate) => candidate.status === "SELECTED")?.concept_id;
  const selectedIndex = candidates.findIndex((candidate) => candidate.concept_id === selectedId);
  return (
    <section className="concept-direction-list" aria-label="候选角色方向">
      {reexpandingConceptId && <CharacterGenerationActivity status={reexpandStatus} phase={reexpandPhase} switching />}
      {reexpandError && <div role="alert" className="notice notice-warning">{reexpandError}</div>}
      <details className="concept-comparison" open>
        <summary className="concept-direction-heading">
          {candidates.length === 3 ? "三个候选方向" : "候选方向"}
          {selectedIndex >= 0 && <span title={`当前展开方向：${selectedId}`}>当前方向 {String(selectedIndex + 1).padStart(2, "0")}</span>}
        </summary>
        <div className="concept-direction-grid">
          {candidates.map((candidate, index) => {
            const selected = index === selectedIndex;
            const expanding = reexpandingConceptId === candidate.concept_id;
            const fields = [
              ["人物钩子", candidate.player_hook],
              ["性格反差", candidate.character_contradiction],
              ["剧情冲突", candidate.dramatic_axis],
              ["人物关系", candidate.relationship_axis],
              ["个人偏置", candidate.bias_rule],
              ["视觉特征", candidate.visual_anchor],
              ["战斗表现", candidate.gameplay_fantasy],
            ];
            return (
              <article
                className={`concept-direction-card${selected ? " selected" : ""}`}
                aria-busy={expanding}
                data-testid={`concept-candidate-${candidate.concept_id}`}
                key={candidate.concept_id}
              >
                <div className="concept-direction-card-heading">
                  <span className="concept-number">{String(index + 1).padStart(2, "0")}</span>
                  <span className="status-pill status-draft">{selected ? "当前展开方向" : "备选方向"}</span>
                  {!selected && onSelect && (
                    <button
                      className="button-secondary"
                      type="button"
                      disabled={disabled || Boolean(reexpandingConceptId)}
                      onClick={() => onSelect(candidate)}
                    >
                      {expanding
                        ? reexpandButtonText(reexpandStatus, reexpandPhase)
                        : cachedConceptIds.includes(candidate.concept_id) ? "切换至此方向（已展开）" : "改用此方向展开"}
                    </button>
                  )}
                </div>
                <h3>{candidate.one_line_identity}</h3>
                <dl className="concept-fields">
                  {fields.map(([label, value]) => value && (
                    <div key={label} className={label === "个人偏置" ? "concept-bias" : undefined}>
                      <dt>{label}</dt><dd>{value}</dd>
                    </div>
                  ))}
                </dl>
                {(candidate.differentiation_basis?.length > 0 || candidate.major_risk) && (
                  <details className="concept-notes">
                    <summary>方向差异与设计风险</summary>
                    {candidate.differentiation_basis?.map((basis, i) => <p key={i}>{basis}</p>)}
                    {candidate.major_risk && <p><strong>设计风险：</strong>{candidate.major_risk}</p>}
                  </details>
                )}
              </article>
            );
          })}
        </div>
        {selection && selection.selection_reasons.length > 0 && (
          <details className="concept-notes">
            <summary>当前方向的选择依据</summary>
            {selection.selection_reasons.map((reason, index) => <p key={index}>{reason}</p>)}
            {selection.tradeoffs.length > 0 && <p>取舍：{selection.tradeoffs.join("；")}</p>}
            {selection.rejected_reasons.length > 0 && <p>其他方向的淘汰理由：{selection.rejected_reasons.join("；")}</p>}
          </details>
        )}
      </details>
    </section>
  );
}

const fieldLabels: Record<string, string> = {
  name: "姓名",
  occupation: "职业",
  social_role: "社会身份",
  design_pitch: "角色定位",
  personality: "性格与行为特点",
  background: "背景经历",
  story_hook: "剧情钩子",
  ability_concept: "能力构想",
  knowledge_scope: "知识范围",
  relationship_ideas: "关系构想",
  visual_direction: "视觉方向",
};

const editableTextFields = [
  ["name", "姓名", false],
  ["occupation", "职业", false],
  ["social_role", "社会身份", false],
  ["design_pitch", "角色定位", true],
  ["background", "背景经历", true],
  ["story_hook", "剧情钩子", true],
  ["ability_concept", "能力构想", true],
  ["knowledge_scope", "知识范围", true],
] as const;

const reviewRequiredFields = [
  "name",
  "occupation",
  "social_role",
  "design_pitch",
  "background",
  "story_hook",
  "ability_concept",
  "knowledge_scope",
] as const;

function withCurrentMissingFields(proposal: CharacterDraftProposal): CharacterDraftProposal {
  return {
    ...proposal,
    missing_fields: reviewRequiredFields.filter((field) => !proposal[field]?.trim()),
  };
}

function clearMetaGameIssue(proposal: CharacterDraftProposal, fieldPath: string): CharacterDraftProposal {
  return {
    ...proposal,
    field_issues: proposal.field_issues.filter((issue) =>
      issue.code !== "META_GAME_TERMINOLOGY_LEAK" || issue.field_path !== fieldPath,
    ),
  };
}

export function CharacterDraftProposalWorkspace({
  result,
  proposal,
  reviewState,
  validation,
  validationPending,
  validationError,
  saved,
  revision,
  proposalDirty,
  savePending,
  saveError,
  onProposalChange,
  onSave,
  onValidate,
  onReject,
  onSelectConceptDirection,
  reexpandingConceptId,
  reexpandError,
  reexpandStatus,
  reexpandPhase,
  cachedConceptIds,
}: CharacterDraftProposalWorkspaceProps) {
  const isRejected = reviewState === "REJECTED" || proposal.generation_status === "REJECTED";
  const missingFields = new Set(proposal.missing_fields);
  const generation = result.model_invocations.find((item) => item.purpose === "generation");
  const usage = result.usage_summary;
  const canonLabel = proposal.canon_status === "NOT_RUN"
    ? "尚未运行"
    : proposal.canon_status === "PASSED"
      ? "通过"
      : proposal.canon_status === "WARNING"
        ? "需关注"
        : "未通过";

  const updateText = (
    field: (typeof editableTextFields)[number][0] | "visual_direction",
    value: string,
  ) => {
    onProposalChange(withCurrentMissingFields(clearMetaGameIssue({
      ...proposal,
      [field]: value.trim() ? value : null,
    }, field)));
  };
  const updateList = (field: "personality" | "relationship_ideas", value: string) => {
    onProposalChange(clearMetaGameIssue({
      ...proposal,
      [field]: value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean),
    }, field));
  };

  return (
    <section className="column column-center" aria-labelledby="proposal-title">
      <div className="workspace-header">
        <div>
          <p className="workspace-kicker">AI 创作提案</p>
          <h2 id="proposal-title" className="workspace-title">{proposal.name ?? "待命名角色"}</h2>
          <span className="workspace-meta">
            {proposal.generation_status === "GENERATED_DRAFT" ? "提案已生成" : "提案已拒绝"}
            {" · "}
            {reviewState === "VALIDATED" ? "严格草案校验通过" : reviewState === "REJECTED" ? "已拒绝" : "待人工审核"}
          </span>
          {saved && <span className="workspace-meta">已保存 · 修订 {revision}</span>}
        </div>
        <div className="workspace-actions">
          <button
            className="button-secondary"
            disabled={!proposalDirty || savePending || validationPending}
            onClick={onSave}
          >
            {savePending ? "正在保存…" : saved ? "保存修改" : "保存提案"}
          </button>
          <button
            className="button-primary"
            disabled={validationPending || isRejected}
            onClick={onValidate}
          >
            {validationPending ? "正在正式校验…" : "提交正式校验"}
          </button>
          {!isRejected && (
            <button className="button-secondary" disabled={validationPending} onClick={onReject}>
              拒绝提案
            </button>
          )}
        </div>
      </div>

      <div className="notice" role="status">
        <strong>世界观检查：{canonLabel}</strong>
        <span>当前是可编辑提案。严格校验通过后会得到可审查的 CharacterDraft，但仍不会写入正式角色 Registry 或 Canon。</span>
      </div>

      {saveError && <p className="notice" role="alert">{saveError}</p>}

      <ConceptDirectionCards
        candidates={result.concept_candidates ?? []}
        selection={result.concept_selection}
        disabled={savePending || validationPending}
        onSelect={onSelectConceptDirection}
        reexpandingConceptId={reexpandingConceptId}
        reexpandError={reexpandError}
        reexpandStatus={reexpandStatus}
        reexpandPhase={reexpandPhase}
        cachedConceptIds={cachedConceptIds}
      />

      <ProposalNameChoices
        design={result.audit?.naming_design}
        proposal={proposal}
        disabled={savePending || validationPending || Boolean(reexpandingConceptId)}
        onChange={onProposalChange}
      />

      {proposal.missing_fields.length > 0 && (
        <div className="stale-notice" role="status">
          <strong>待补充字段</strong>
          <span>{proposal.missing_fields.map((field) => fieldLabels[field] ?? field).join("、")}</span>
        </div>
      )}
      {proposal.optional_missing_fields.length > 0 && (
        <p className="context-notice" role="note">
          可选内容未提供：{proposal.optional_missing_fields.map((field) => fieldLabels[field] ?? field).join("、")}。
          这些字段不会阻断提案展示。
        </p>
      )}
      {proposal.field_issues.length > 0 && (
        <div className="stale-notice" role="status">
          <strong>需要审查的响应问题</strong>
          <ul>
            {proposal.field_issues.map((issue, index) => (
              <li key={`${issue.field_path}:${issue.code}:${index}`}>
                {issue.field_path} · {issue.code}
                {issue.expected_type ? `（期望 ${issue.expected_type}）` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="proposal-fields">
        {editableTextFields.map(([field, label, multiline]) => (
          <label className="draft-field" key={field}>
            <span>{label}{missingFields.has(field) ? " · 待补充" : ""}</span>
            {multiline ? (
              <textarea
                className="draft-input"
                rows={3}
                value={proposal[field] ?? ""}
                aria-label={label}
                onChange={(event) => updateText(field, event.target.value)}
              />
            ) : (
              <input
                className="draft-input"
                value={proposal[field] ?? ""}
                aria-label={label}
                onChange={(event) => updateText(field, event.target.value)}
              />
            )}
          </label>
        ))}
        <label className="draft-field">
          <span>性格与行为特点</span>
          <textarea
            className="draft-input"
            rows={3}
            value={proposal.personality.join("\n")}
            aria-label="性格与行为特点"
            onChange={(event) => updateList("personality", event.target.value)}
          />
        </label>
        <label className="draft-field">
          <span>关系构想（尚未建立正式关系）</span>
          <textarea
            className="draft-input"
            rows={3}
            value={proposal.relationship_ideas.join("\n")}
            aria-label="关系构想"
            onChange={(event) => updateList("relationship_ideas", event.target.value)}
          />
        </label>
        <label className="draft-field">
          <span>视觉方向</span>
          <textarea
            className="draft-input"
            rows={3}
            value={proposal.visual_direction ?? ""}
            aria-label="视觉方向"
            onChange={(event) => updateText("visual_direction", event.target.value)}
          />
        </label>
        <label className="draft-field">
          <span>性别</span>
          <input
            className="draft-input"
            value={proposal.gender ?? ""}
            aria-label="性别"
            onChange={(event) => onProposalChange({...proposal, gender: event.target.value || null})}
          />
        </label>
        <label className="draft-field">
          <span>法定年龄状态（安全分类）</span>
          <select
            className="draft-input"
            value={proposal.legal_age_status}
            aria-label="法定年龄状态"
            onChange={(event) => onProposalChange({...proposal, legal_age_status: event.target.value as CharacterDraftProposal["legal_age_status"]})}
          >
            <option value="unknown">unknown</option>
            <option value="minor">minor</option>
            <option value="adult">adult</option>
          </select>
        </label>
      </div>

      {Object.keys(proposal.unmapped_fields).length > 0 && (
        <details className="technical-details">
          <summary>未映射内容（仅供人工审核，不会成为 Canon 字段）</summary>
          <pre className="json-view">{JSON.stringify(proposal.unmapped_fields, null, 2)}</pre>
        </details>
      )}

      {validationError && <p className="notice" role="alert">{validationError}</p>}
      {validation && (
        <section className="proposal-validation" aria-label="正式验证结果">
          <h3>{validation.status === "VALIDATED" ? "正式验证通过" : "仍需审核"}</h3>
          {validation.missing_fields.length > 0 && (
            <p>待补充：{validation.missing_fields.map((field) => fieldLabels[field] ?? field).join("、")}</p>
          )}
          {validation.validation && (
            <>
              <p>CanonChecker：{validation.validation.canon.status}</p>
              <p>Evaluation：{validation.validation.status}</p>
              <ul>
                {validation.validation.validators.map((item, index) => (
                  <li key={`${item.name}:${item.code ?? ""}:${index}`}>
                    {item.status.toUpperCase()} · {item.name} · {item.message}
                  </li>
                ))}
              </ul>
            </>
          )}
          {validation.draft && (
            <div>
              <h3>已通过正式审核的 CharacterDraft</h3>
              <CharacterView
                projection={projectSavedCharacterDraft(
                  validation.draft,
                  result.plan?.affiliation_context?.name ?? null,
                )}
              />
            </div>
          )}
        </section>
      )}

      <details className="technical-details">
        <summary>生成调用信息</summary>
        <p>Provider / Model：{generation ? `${generation.provider} / ${generation.model}` : "未提供"}</p>
        <p>
          Token：{usage.known_input_tokens ?? "unknown"} input / {usage.known_output_tokens ?? "unknown"} output / {usage.known_total_tokens ?? "unknown"} total
        </p>
        <p>Proposal contract：{proposal.proposal_version}</p>
      </details>
    </section>
  );
}
