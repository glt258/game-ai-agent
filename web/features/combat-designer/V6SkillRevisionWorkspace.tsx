"use client";

import {useCallback, useEffect, useMemo, useRef, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {
  CombatAuthoringDraftRecord,
  CombatAuthoringDraftSkill,
  CombatSkillSlotV2,
  CombatV6TypedReviewStatus,
  CombatV6TypedTextReview,
} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {COMBAT_SKILL_SLOTS} from "./NumericReviewWorkspace";
import {skillLabel} from "./diagnostics";
import {
  COMBAT_V6_TYPED_REVIEW_STATUSES,
  isCombatV6TypedReviewStatus,
  typedReviewStatusLabel,
} from "./v6-review-presentation";

type V6SkillRevisionProposal = Omit<NonNullable<
  CombatDesignerGenerationRun["authoring_skill_proposals"]
>[number], "slot"> & {slot: CombatSkillSlotV2};

type TypedReviewMapping = CombatV6TypedTextReview["typed_mappings"][number];

type TypedReviewDraft = {
  status: CombatV6TypedReviewStatus;
  typed_mappings: TypedReviewMapping[];
  rationale: string;
};

export interface V6SkillRevisionWorkspaceProps {
  draft: CombatAuthoringDraftRecord;
  run: CombatDesignerGenerationRun;
  preferredSlot: CombatSkillSlotV2;
  providerReady: boolean;
  providerLabel: string;
  disabled: boolean;
  onBusyChange: (busy: boolean) => void;
  onSaved: (saved: CombatAuthoringDraftRecord) => void;
  onRunRefresh: (run: CombatDesignerGenerationRun) => void;
}

const REVIEWABLE_STATUSES = new Set<CombatV6TypedReviewStatus>([
  "MAPPED",
  "PRESENTATION_ONLY",
]);

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function asSkill(value: unknown): CombatAuthoringDraftSkill | null {
  const record = asRecord(value);
  if (
    !record
    || typeof record.name !== "string"
    || typeof record.description !== "string"
    || typeof record.trigger !== "string"
    || !Array.isArray(record.actions)
  ) {
    return null;
  }

  const actions = record.actions.filter((action: unknown): action is string => typeof action === "string");
  if (actions.length !== record.actions.length) return null;

  return {
    name: record.name,
    description: record.description,
    trigger: record.trigger,
    actions,
    typed_mechanic: asRecord(record.typed_mechanic),
    mechanic_binding_fingerprint: typeof record.mechanic_binding_fingerprint === "string"
      ? record.mechanic_binding_fingerprint
      : null,
  };
}

function isSkillSlot(value: string): value is CombatSkillSlotV2 {
  return COMBAT_SKILL_SLOTS.some((slot) => slot.id === value);
}

function isRevisionProposal(value: unknown): value is V6SkillRevisionProposal {
  const proposal = asRecord(value);
  return Boolean(
    proposal
    && typeof proposal.attempt_id === "string"
    && typeof proposal.slot === "string"
    && isSkillSlot(proposal.slot)
    && typeof proposal.draft_id === "string"
    && typeof proposal.expected_revision === "number"
    && asSkill(proposal.skill)
    && asRecord(proposal.typed_text_review)
    && (proposal.scope_conflicts === undefined || Array.isArray(proposal.scope_conflicts)),
  );
}

function pendingProposalFor(
  run: CombatDesignerGenerationRun,
  draftId: string,
  slot: CombatSkillSlotV2,
): V6SkillRevisionProposal | null {
  const proposals = (run.authoring_skill_proposals ?? []).filter(
    (proposal) => proposal.draft_id === draftId && proposal.slot === slot,
  );
  const proposal = proposals.at(-1);
  return isRevisionProposal(proposal) ? proposal : null;
}

export function acceptedDraftRunMatches(
  run: CombatDesignerGenerationRun,
  draft: CombatAuthoringDraftRecord,
): boolean {
  if (
    run.generation_contract !== "combat_designer_v6_unified"
    || run.status !== "SUCCEEDED"
    || !draft.character_id
    || !draft.source_fingerprint
    || run.character_id !== draft.character_id
    || run.source_fingerprint !== draft.source_fingerprint
  ) {
    return false;
  }

  const designFirst = run.generation_mode === "design_first";
  if (designFirst && (
    draft.draft.design_first_plan?.source_run_id !== run.run_id
    || draft.draft.design_first_plan?.source_fingerprint !== run.source_fingerprint
  )) return false;
  return (run.audits ?? []).some((value) => {
    const audit = asRecord(value);
    return audit?.stage === (designFirst ? "design_first_review" : "v6_candidate_acceptance")
      && audit.outcome === (designFirst ? "CONFIRMED" : "SUCCEEDED")
      && audit.draft_id === draft.draft_id;
  });
}

function reviewMatchesProposal(
  review: CombatV6TypedTextReview | undefined,
  run: CombatDesignerGenerationRun,
  draft: CombatAuthoringDraftRecord,
  proposal: V6SkillRevisionProposal,
): review is CombatV6TypedTextReview {
  return Boolean(
    review
    && review.binding_status === "CURRENT"
    && review.run_id === run.run_id
    && review.proposal_id === proposal.attempt_id
    && review.draft_id === draft.draft_id
    && review.draft_revision === proposal.expected_revision
    && review.draft_revision === draft.revision
    && review.source_fingerprint === draft.source_fingerprint
    && review.target_skill_id === proposal.slot
  );
}

function reviewDraftFrom(review?: CombatV6TypedTextReview): TypedReviewDraft {
  return {
    status: review?.status ?? "PENDING",
    typed_mappings: review?.typed_mappings.map((mapping) => ({
      claim: mapping.claim,
      typed_paths: [...mapping.typed_paths],
      evidence: mapping.evidence,
    })) ?? [],
    rationale: review?.rationale ?? "",
  };
}

function reviewDraftMatchesPersisted(
  draft: TypedReviewDraft | null,
  review: CombatV6TypedTextReview | undefined,
): boolean {
  if (!draft || !review || draft.status !== review.status || draft.rationale !== review.rationale) {
    return false;
  }
  return draft.typed_mappings.length === review.typed_mappings.length
    && draft.typed_mappings.every((mapping, index) => {
      const saved = review.typed_mappings[index];
      return mapping.claim === saved.claim
        && mapping.evidence === saved.evidence
        && mapping.typed_paths.length === saved.typed_paths.length
        && mapping.typed_paths.every((path, pathIndex) => path === saved.typed_paths[pathIndex]);
    });
}

function typedReviewPathOptions(proposal: V6SkillRevisionProposal): Array<{value: string; label: string}> {
  const skill = asSkill(proposal.skill);
  if (!skill) return [];

  const options: Array<{value: string; label: string}> = [];
  const excludedLeaves = new Set(["name", "description", "trigger", "role_in_loop"]);

  const visit = (value: unknown, path: string[]): void => {
    if (Array.isArray(value)) {
      value.forEach((item: unknown, index) => visit(item, [...path, String(index)]));
      return;
    }
    const record = asRecord(value);
    if (record) {
      for (const [key, child] of Object.entries(record)) visit(child, [...path, key]);
      return;
    }
    const typedMechanicPath = path[0] === "typed_mechanic"
      && path.length >= 4
      && ["actions", "modes"].includes(path[1]);
    const reactiveDamagePath = path[0] === "proposal_ir"
      && path[1] === "source_intent_ir"
      && path[2] === "reactive_damage"
      && path.length >= 5;
    if (
      (typedMechanicPath || reactiveDamagePath)
      && !excludedLeaves.has(path[path.length - 1])
      && value !== null
    ) {
      const pointer = `/${path.map((part) => part.replaceAll("~", "~0").replaceAll("/", "~1")).join("/")}`;
      options.push({value: pointer, label: path.join(".") + ` · ${String(value)}`});
    }
  };

  visit(skill.typed_mechanic, ["typed_mechanic"]);
  const typedSource = asRecord(proposal.typed_source_mechanics);
  visit(typedSource?.reactive_damage, ["proposal_ir", "source_intent_ir", "reactive_damage"]);
  return options;
}

function safeMessage(error: unknown, fallback: string): string {
  return error instanceof ApiClientError ? error.message : fallback;
}

function actionSummary(skill: CombatAuthoringDraftSkill | null): string[] {
  return skill?.actions ?? [];
}

export function V6SkillRevisionWorkspace(props: V6SkillRevisionWorkspaceProps) {
  return <V6SkillRevisionWorkspaceState
    key={`${props.run.run_id}:${props.draft.draft_id}`}
    {...props}
  />;
}

function V6SkillRevisionWorkspaceState({
  draft,
  run,
  preferredSlot,
  providerReady,
  providerLabel,
  disabled,
  onBusyChange,
  onSaved,
  onRunRefresh,
}: V6SkillRevisionWorkspaceProps) {
  const [runAuditOverride, setRunAuditOverride] = useState<CombatDesignerGenerationRun | null>(null);
  const runAudit = runAuditOverride
    && runAuditOverride.run_id === run.run_id
    && (runAuditOverride.revision ?? 0) >= (run.revision ?? 0)
    ? runAuditOverride
    : run;
  const [slot, setSlot] = useState(preferredSlot);
  const [proposalOverride, setProposalOverride] = useState<V6SkillRevisionProposal | null>(null);
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{text: string; error?: boolean} | null>(null);
  const [reviewDrafts, setReviewDrafts] = useState<Record<string, TypedReviewDraft>>({});
  const inFlight = useRef(false);
  const onBusyChangeRef = useRef(onBusyChange);

  useEffect(() => {
    onBusyChangeRef.current = onBusyChange;
  }, [onBusyChange]);

  useEffect(() => () => onBusyChangeRef.current(false), []);
  useEffect(() => {
    setSlot(preferredSlot);
    setProposalOverride(null);
    setInstruction("");
    setMessage(null);
  }, [preferredSlot]);

  const authorizedRun = acceptedDraftRunMatches(runAudit, draft);
  const currentProposal = proposalOverride?.draft_id === draft.draft_id
    && proposalOverride.slot === slot
    ? proposalOverride
    : pendingProposalFor(runAudit, draft.draft_id, slot);
  const proposalSkill = currentProposal ? asSkill(currentProposal.skill) : null;
  const review = currentProposal?.typed_text_review;
  const bindingCurrent = currentProposal !== null
    && authorizedRun
    && reviewMatchesProposal(review, runAudit, draft, currentProposal);
  const reviewDraft = currentProposal
    ? reviewDrafts[currentProposal.attempt_id] ?? reviewDraftFrom(review)
    : null;
  const reviewDraftSaved = reviewDraftMatchesPersisted(reviewDraft, review);
  const typedPathOptions = useMemo(
    () => currentProposal ? typedReviewPathOptions(currentProposal) : [],
    [currentProposal],
  );
  const conflicts = currentProposal?.scope_conflicts ?? [];
  const stale = currentProposal !== null && (
    currentProposal.expected_revision !== draft.revision
    || currentProposal.compatibility_status !== "CURRENT"
  );
  const remainingCalls = runAudit.provider_transport_budget?.remaining;
  const typedSkills = draft.typed_mechanic_sync?.skills ?? {};
  const editableSlots = COMBAT_SKILL_SLOTS.filter((candidate) => typedSkills[candidate.id] === "CURRENT");
  const slotOptions = editableSlots.length ? editableSlots : COMBAT_SKILL_SLOTS;
  const revisionCanBeProposed = authorizedRun
    && typedSkills[slot] === "CURRENT"
    && providerReady
    && remainingCalls !== 0
    && !disabled
    && !busy;
  const reviewCanApply = Boolean(
    bindingCurrent
    && !disabled
    && !busy
    && !stale
    && !conflicts.length
    && reviewDraftSaved
    && review
    && REVIEWABLE_STATUSES.has(review.status)
    && (review.status !== "MAPPED" || (
      review.typed_mappings.length > 0
      && review.typed_mappings.every((mapping) => (
        Boolean(mapping.claim.trim())
        && mapping.typed_paths.length > 0
        && new Set(mapping.typed_paths).size === mapping.typed_paths.length
        && Boolean(mapping.evidence.trim())
      ))
    ))
    && (review.status !== "PRESENTATION_ONLY" || Boolean(review.rationale.trim()))
  );
  const canSaveReview = Boolean(
    bindingCurrent
    && !stale
    && !disabled
    && !busy
    && reviewDraft
    && reviewDraft.status !== "PENDING"
    && (reviewDraft.status === "MAPPED"
      ? reviewDraft.typed_mappings.length > 0
        && reviewDraft.typed_mappings.every((mapping) => (
          Boolean(mapping.claim.trim())
          && mapping.typed_paths.length > 0
          && new Set(mapping.typed_paths).size === mapping.typed_paths.length
          && Boolean(mapping.evidence.trim())
        ))
      : Boolean(reviewDraft.rationale.trim()))
  );

  const markBusy = (value: boolean): void => {
    setBusy(value);
    onBusyChangeRef.current(value);
  };

  const updateReviewDraft = (update: (previous: TypedReviewDraft) => TypedReviewDraft): void => {
    if (!currentProposal) return;
    setReviewDrafts((previous) => ({
      ...previous,
      [currentProposal.attempt_id]: update(
        previous[currentProposal.attempt_id] ?? reviewDraftFrom(review),
      ),
    }));
  };

  const refreshRunAudit = useCallback(async (attemptId?: string): Promise<CombatDesignerGenerationRun> => {
    const latest = await apiClient.getCombatSkillKitGenerationRun(run.run_id);
    setRunAuditOverride(latest);
    onRunRefresh(latest);
    const recovered = pendingProposalFor(latest, draft.draft_id, slot);
    if (recovered) {
      setProposalOverride(recovered);
    } else if (!attemptId || proposalOverride?.attempt_id === attemptId) {
      setProposalOverride(null);
    }
    return latest;
  }, [draft.draft_id, onRunRefresh, proposalOverride?.attempt_id, run.run_id, slot]);

  const proposeRevision = async (authorized = false, instructionText = instruction): Promise<boolean> => {
    if (inFlight.current || !revisionCanBeProposed || !instructionText.trim()) return false;
    const slotLabel = skillLabel(slot);
    if (!authorized && !window.confirm(
      "为" + slotLabel + "生成 V6 Typed 修订提案？" + providerLabel
        + "。最多使用本 Run 的 2 次逻辑调用（包含一次有界纠错）。费用按 Provider 实际用量结算。",
    )) return false;

    inFlight.current = true;
    markBusy(true);
    setMessage(null);
    let createdAttemptId: string | undefined;
    try {
      const response = await fetch(
        `/api/combat-designer/ai/generation-runs/${encodeURIComponent(run.run_id)}/authoring-draft/propose-skill`,
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            draft_id: draft.draft_id,
            expected_revision: draft.revision,
            slot,
            instruction: instructionText.trim(),
            request_id: crypto.randomUUID().replaceAll("-", ""),
            authorized_provider_call: true,
          }),
        },
      );
      const payload: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        const detail = asRecord(asRecord(payload)?.error)?.message;
        throw new Error(typeof detail === "string" ? detail : `技能修订请求失败（HTTP ${response.status}）。`);
      }
      if (!isRevisionProposal(payload)) {
        throw new Error("修订服务返回的数据不符合当前 proposal 合同。请刷新 Run 后核对状态。");
      }
      createdAttemptId = payload.attempt_id;
      setProposalOverride(payload);
      setInstruction("");
      setReviewDrafts((previous) => ({
        ...previous,
        [payload.attempt_id]: reviewDraftFrom(payload.typed_text_review),
      }));
      setMessage({text: "修订提案已保存。请先完成 Typed 审核，再决定是否采纳。"});
    } catch (error) {
      setMessage({
        text: error instanceof Error ? error.message : "修订请求未能确认。正在恢复 Run 状态。",
        error: true,
      });
      return false;
    } finally {
      try {
        await refreshRunAudit(createdAttemptId);
      } catch {
        setMessage((current) => current && {
          ...current,
          text: `${current.text} Run 状态未刷新，请重新读取后再操作。`,
          error: true,
        });
      }
      inFlight.current = false;
      markBusy(false);
    }
    return Boolean(createdAttemptId);
  };

  const saveTypedReview = async (): Promise<void> => {
    if (!currentProposal || !reviewDraft || !bindingCurrent || !canSaveReview || inFlight.current) return;
    inFlight.current = true;
    markBusy(true);
    setMessage(null);
    try {
      const saved = await apiClient.reviewCombatV6SkillRevision(
        run.run_id,
        currentProposal.attempt_id,
        {
          draft_id: draft.draft_id,
          expected_revision: currentProposal.expected_revision,
          proposal_content_fingerprint: review?.proposal_content_fingerprint ?? "",
          status: reviewDraft.status,
          typed_mappings: reviewDraft.status === "MAPPED"
            ? reviewDraft.typed_mappings.map((mapping) => ({
              claim: mapping.claim.trim(),
              typed_paths: [...mapping.typed_paths],
              evidence: mapping.evidence.trim(),
            }))
            : [],
          rationale: reviewDraft.rationale.trim(),
        },
      );
      setReviewDrafts((previous) => ({
        ...previous,
        [currentProposal.attempt_id]: reviewDraftFrom(saved.typed_text_review),
      }));
      setProposalOverride((previous) => previous?.attempt_id === saved.attempt_id
        ? {...previous, typed_text_review: saved.typed_text_review}
        : previous);
      setMessage({text: `审核记录已保存：${typedReviewStatusLabel(saved.typed_text_review.status)}。`});
    } catch (error) {
      setMessage({text: safeMessage(error, "Typed 审核未能保存；Draft 未改变。"), error: true});
    } finally {
      try {
        await refreshRunAudit(currentProposal.attempt_id);
      } catch {
        setMessage((current) => current && {
          ...current,
          text: `${current.text} Run 状态未刷新。`,
        });
      }
      inFlight.current = false;
      markBusy(false);
    }
  };

  const applyRevision = async (): Promise<void> => {
    if (!currentProposal || !reviewCanApply || disabled || busy || inFlight.current) return;
    if (!window.confirm(`将${skillLabel(currentProposal.slot)}修订保存到 Draft 修订 ${draft.revision}？此操作只更新该技能；服务端会再次验证 Run、Draft、Typed 审核与依赖。`)) return;
    inFlight.current = true;
    markBusy(true);
    setMessage(null);
    try {
      const saved = await apiClient.applyCombatV6SkillRevision(run.run_id, {
        draft_id: draft.draft_id,
        expected_revision: draft.revision,
        accepted_skill_proposal_id: currentProposal.attempt_id,
      });
      if (
        saved.draft_id !== draft.draft_id
        || saved.character_id !== draft.character_id
        || saved.revision <= draft.revision
      ) {
        throw new Error("保存响应与当前 Draft 身份或修订号不一致。请重新读取 Draft 和 Run。");
      }
      setProposalOverride(null);
      setMessage({text: `技能修订已保存到 Draft r${saved.revision}。`});
      onSaved(saved);
    } catch (error) {
      setMessage({text: safeMessage(error, "技能修订未能确认。正在恢复 Run 状态。"), error: true});
    } finally {
      try {
        await refreshRunAudit(currentProposal.attempt_id);
      } catch {
        setMessage((current) => current && {
          ...current,
          text: `${current.text} Run 状态未刷新。`,
        });
      }
      inFlight.current = false;
      markBusy(false);
    }
  };

  const rejectRevision = async (): Promise<boolean> => {
    if (!currentProposal || disabled || busy || inFlight.current) return false;
    inFlight.current = true;
    markBusy(true);
    setMessage(null);
    try {
      await apiClient.rejectCombatAuthoringProposal(run.run_id, currentProposal.attempt_id);
      setProposalOverride(null);
      setMessage({text: "修订提案已拒绝。当前 Draft 保持原样。"});
      return true;
    } catch (error) {
      setMessage({text: safeMessage(error, "拒绝修订失败。正在恢复 Run 状态。"), error: true});
      return false;
    } finally {
      try {
        await refreshRunAudit(currentProposal.attempt_id);
      } catch {
        setMessage((current) => current && {
          ...current,
          text: `${current.text} Run 状态未刷新。`,
        });
      }
      inFlight.current = false;
      markBusy(false);
    }
  };

  const slotSkill = draft.draft.skills[slot];
  const currentSkill = currentProposal
    ? asSkill(currentProposal.before) ?? slotSkill
    : slotSkill;
  const identityIsValid = authorizedRun;
  const mutationBlocked = disabled || busy || !identityIsValid;
  const proposalMutationBlocked = mutationBlocked || stale;
  const revisionDisabledReason = !identityIsValid
    ? "当前 Run 与草稿来源不匹配。"
    : typedSkills[slot] !== "CURRENT"
      ? "该技能还没有当前版本的 Typed 同步。"
      : !providerReady
        ? "模型尚未就绪。"
        : remainingCalls === 0
          ? "Run 调用额度已用完。"
          : disabled || busy ? "当前操作正在处理。" : null;

  return <section
    className="combat-authoring-proposal"
    aria-label="V6 Typed 单技能修订"
    data-testid="v6-skill-revision-workspace"
    data-run-id={run.run_id}
    data-draft-id={draft.draft_id}
    data-draft-revision={draft.revision}
  >
    <header>
      <h3>V6 Typed 单技能修订</h3>
      <p>修订仅绑定已经采纳到当前 Draft 的 V6 Run；保存前需要审核文案与 Typed 动作的对应关系。</p>
    </header>
    {!identityIsValid && <p role="alert" data-testid="v6-skill-revision-binding-error">
      当前 Run 没有该 Draft 的成功采纳记录，或 Run、角色和来源指纹不匹配。修订入口已锁定。
    </p>}
    <label>修订目标
      <select
        aria-label="V6 单技能修订目标"
        data-testid="v6-skill-revision-slot"
        value={slot}
        disabled={mutationBlocked}
        onChange={(event) => {
          const next = event.target.value;
          if (isSkillSlot(next)) setSlot(next);
          setProposalOverride(null);
          setMessage(null);
        }}
      >
        {slotOptions.map((candidate) => <option key={candidate.id} value={candidate.id}>
          {skillLabel(candidate.id)} · {draft.draft.skills[candidate.id]?.name ?? "未命名"}
        </option>)}
      </select>
    </label>
    {!currentProposal && <>
      {typedSkills[slot] !== "CURRENT" && <p role="status">该技能还没有当前版本的 Typed 同步。完成 Typed 同步后才能请求 V6 修订。</p>}
      <label>修改要求
        <textarea
          aria-label="V6 单技能修订要求"
          data-testid="v6-skill-revision-instruction"
          value={instruction}
          maxLength={1000}
          disabled={mutationBlocked || typedSkills[slot] !== "CURRENT"}
          onChange={(event) => setInstruction(event.target.value)}
          placeholder="说明要修订的单项技能变化，并保留其他技能和 Draft 字段。"
        />
      </label>
      <p>目标技能：{skillLabel(slot)}。本 Run 剩余传输次数：{remainingCalls ?? "未知"}。</p>
      <button
        className="button-secondary"
        type="button"
        data-testid="v6-propose-skill-revision"
        aria-busy={busy}
        disabled={!revisionCanBeProposed || !instruction.trim()}
        onClick={() => void proposeRevision()}
      >{busy ? "正在生成修订提案…" : "生成修订提案"}</button>
      {!revisionCanBeProposed && revisionDisabledReason && <small role="status">{revisionDisabledReason}</small>}
    </>}
    {currentProposal && <section
      aria-label="V6 单技能修订提案"
      data-testid="v6-skill-revision-proposal"
      data-attempt-id={currentProposal.attempt_id}
      data-proposal-slot={currentProposal.slot}
    >
      <h4>{skillLabel(currentProposal.slot)} · Draft r{currentProposal.expected_revision} 的修订提案</h4>
      <p data-testid="v6-skill-revision-provenance">
        Run {runAudit.run_id} · Proposal {currentProposal.attempt_id} · Draft {draft.draft_id} / r{currentProposal.expected_revision}
      </p>
      {stale && <p role="alert" data-testid="v6-skill-revision-stale">
        提案绑定 Draft r{currentProposal.expected_revision}，当前为 r{draft.revision}。原提案只读，请基于当前版本重新请求修订。
      </p>}
      {stale && <section aria-label="重新请求当前修订" data-testid="v6-stale-revision-retry">
        <label>当前 Draft 修改要求
          <textarea
            aria-label="过期修订的重新请求要求"
            data-testid="v6-stale-revision-instruction"
            value={instruction}
            maxLength={1000}
            disabled={mutationBlocked || typedSkills[slot] !== "CURRENT"}
            onChange={(event) => setInstruction(event.target.value)}
            placeholder="说明希望如何修改当前技能。"
          />
        </label>
        {revisionDisabledReason && <small role="status">{revisionDisabledReason}</small>}
        <button
          type="button"
          className="button-primary"
          data-testid="v6-reject-and-re-request"
          aria-busy={busy}
          disabled={!instruction.trim() || !revisionCanBeProposed}
          onClick={() => {
            const currentInstruction = instruction.trim();
            const confirmed = window.confirm(
              "拒绝旧提案不会更改 Draft。随后将使用 " + providerLabel
                + " 为当前技能发起最多 2 次逻辑调用（包含一次有界纠错），费用按 Provider 实际用量结算。继续吗？",
            );
            if (!confirmed) return;
            void rejectRevision().then((rejected) => {
              if (rejected) return proposeRevision(true, currentInstruction);
              return false;
            });
          }}
        >{busy ? "正在拒绝并请求…" : "拒绝旧提案并重新请求修订"}</button>
      </section>}
      {conflicts.map((conflict) => <p
        key={`${conflict.namespace}:${conflict.reference_id}`}
        role="alert"
        data-testid="v6-skill-revision-scope-conflict"
      >{conflict.message}</p>)}
      {!proposalSkill && <p role="alert">修订提案内容无法通过当前技能结构读取。</p>}
      {proposalSkill && <div className="combat-ai-scope-diff" data-testid="v6-skill-revision-diff">
        {(["name", "description", "trigger"] as const).map((field) => <article key={field}>
          <strong>{field === "name" ? "技能名称" : field === "description" ? "技能说明" : "触发条件"}</strong>
          <div><span>当前</span><p>{currentSkill?.[field] ?? "无"}</p></div>
          <div><span>提案</span><p>{proposalSkill[field]}</p></div>
        </article>)}
        <article>
          <strong>Typed 动作</strong>
          <div><span>当前</span><ol>{actionSummary(currentSkill).map((action, index) => <li key={`${index}:${action}`}>{action}</li>)}</ol></div>
          <div><span>提案</span><ol>{actionSummary(proposalSkill).map((action, index) => <li key={`${index}:${action}`}>{action}</li>)}</ol></div>
        </article>
      </div>}
      <p role="note">系统不会自动证明自由文本已经由 Typed 动作实现。此审核只记录人工判断，不替代服务端的结构、身份、版本、共享依赖和 Runtime 校验。</p>
      {proposalSkill && <section aria-label="文案与 Typed 一致性审核" data-testid="v6-typed-review">
        <h4>文案与 Typed 一致性审核</h4>
        <p role="status" data-testid="v6-typed-review-binding">
          {bindingCurrent ? "审核已绑定当前 Run、Proposal 与 Draft 修订。" : "审核绑定不可用或已过期。请刷新 Run 与 Draft。"}
        </p>
        {reviewDraft && review && !reviewDraftSaved && <p
          role="status"
          data-testid="v6-typed-review-unsaved"
        >审核表单有未保存修改。保存审核后才可以采纳。</p>}
        <label>审核结论
          <select
            aria-label="V6 Typed 审核结论"
            data-testid="v6-typed-review-status"
            value={reviewDraft?.status ?? "PENDING"}
            disabled={proposalMutationBlocked || !bindingCurrent}
            onChange={(event) => {
              const value = event.target.value;
              if (!isCombatV6TypedReviewStatus(value)) return;
              updateReviewDraft((previous) => ({
                ...previous,
                status: value,
                typed_mappings: value === "MAPPED" && previous.typed_mappings.length === 0
                  ? [{claim: "", typed_paths: [], evidence: ""}]
                  : previous.typed_mappings,
              }));
            }}
          >
            {COMBAT_V6_TYPED_REVIEW_STATUSES.map((value) => <option key={value} value={value}>{typedReviewStatusLabel(value)}</option>)}
          </select>
        </label>
        {reviewDraft?.status === "MAPPED" && <div data-testid="v6-typed-review-mappings">
          {reviewDraft.typed_mappings.map((mapping, index) => <article key={index} data-testid="v6-typed-review-mapping">
            <label>文案中的玩法效果
              <textarea
                aria-label={`V6 文案效果 ${index + 1}`}
                maxLength={500}
                value={mapping.claim}
                disabled={proposalMutationBlocked || !bindingCurrent}
                onChange={(event) => updateReviewDraft((previous) => ({
                  ...previous,
                  typed_mappings: previous.typed_mappings.map((item, itemIndex) => itemIndex === index
                    ? {...item, claim: event.target.value}
                    : item),
                }))}
              />
            </label>
            <fieldset>
              <legend>对应的 Typed 字段</legend>
              {typedPathOptions.length === 0 && <p role="alert">提案中没有可映射的结构化动作。</p>}
              {typedPathOptions.map((option) => <label key={option.value}>
                <input
                  type="checkbox"
                  aria-label={`V6 Typed 路径 ${option.value}`}
                  checked={mapping.typed_paths.includes(option.value)}
                  disabled={proposalMutationBlocked || !bindingCurrent}
                  onChange={(event) => updateReviewDraft((previous) => ({
                    ...previous,
                    typed_mappings: previous.typed_mappings.map((item, itemIndex) => {
                      if (itemIndex !== index) return item;
                      const paths = event.target.checked
                        ? [...item.typed_paths, option.value]
                        : item.typed_paths.filter((path) => path !== option.value);
                      return {...item, typed_paths: paths};
                    }),
                  }))}
                />
                <code>{option.label}</code>
              </label>)}
            </fieldset>
            <label>映射依据
              <textarea
                aria-label={`V6 Typed 映射依据 ${index + 1}`}
                maxLength={1000}
                value={mapping.evidence}
                disabled={proposalMutationBlocked || !bindingCurrent}
                onChange={(event) => updateReviewDraft((previous) => ({
                  ...previous,
                  typed_mappings: previous.typed_mappings.map((item, itemIndex) => itemIndex === index
                    ? {...item, evidence: event.target.value}
                    : item),
                }))}
              />
            </label>
            {reviewDraft.typed_mappings.length > 1 && <button
              type="button"
              className="button-secondary"
              disabled={proposalMutationBlocked || !bindingCurrent}
              onClick={() => updateReviewDraft((previous) => ({
                ...previous,
                typed_mappings: previous.typed_mappings.filter((_, itemIndex) => itemIndex !== index),
              }))}
            >删除映射</button>}
          </article>)}
          <button
            type="button"
            className="button-secondary"
            disabled={proposalMutationBlocked || !bindingCurrent || reviewDraft.typed_mappings.length >= 20}
            onClick={() => updateReviewDraft((previous) => ({
              ...previous,
              typed_mappings: [...previous.typed_mappings, {claim: "", typed_paths: [], evidence: ""}],
            }))}
          >添加效果映射</button>
        </div>}
        {reviewDraft?.status !== "MAPPED" && reviewDraft?.status !== "PENDING" && <label>审核依据或待解决问题
          <textarea
            aria-label="V6 Typed 审核依据"
            data-testid="v6-typed-review-rationale"
            maxLength={2000}
            value={reviewDraft?.rationale ?? ""}
            disabled={proposalMutationBlocked || !bindingCurrent}
            onChange={(event) => updateReviewDraft((previous) => ({...previous, rationale: event.target.value}))}
          />
        </label>}
        {reviewDraft?.status === "PENDING" && <p>请先完成 Typed 关系审核；待审核状态不能采纳。</p>}
        {!REVIEWABLE_STATUSES.has(reviewDraft?.status ?? "PENDING") && reviewDraft?.status !== "PENDING" && <p role="alert">此结论会保留为审核证据，不能开放采纳。</p>}
        <button
          type="button"
          className="button-secondary"
          data-testid="v6-save-typed-review"
          aria-busy={busy}
          disabled={!canSaveReview}
          onClick={() => void saveTypedReview()}
        >{busy ? "正在保存审核…" : "保存 Typed 审核"}</button>
      </section>}
      {review?.binding_status === "APPLIED" && <p role="status">此修订已保存到 Draft。采纳记录由服务端保留。</p>}
      <div className="combat-proposal-actions">
        <button
          type="button"
          className="button-primary"
          data-testid="v6-apply-skill-revision"
          aria-busy={busy}
          disabled={!reviewCanApply}
          onClick={() => void applyRevision()}
        >{busy ? "正在采纳并保存…" : "采纳并保存当前技能"}</button>
        <button
          type="button"
          className="button-secondary"
          data-testid="v6-reject-skill-revision"
          aria-busy={busy}
          disabled={disabled || busy || !authorizedRun}
          onClick={() => void rejectRevision()}
        >{busy ? "正在处理…" : "拒绝修订提案"}</button>
      </div>
    </section>}
    {message && <p role={message.error ? "alert" : "status"} data-testid="v6-skill-revision-message">{message.text}</p>}
  </section>;
}
