"use client";

import type {CharacterDraftProposal, ProposalNamingDesign} from "../../../lib/api/types";

type Props = {
  design?: ProposalNamingDesign;
  proposal: CharacterDraftProposal;
  disabled: boolean;
  onChange: (next: CharacterDraftProposal) => void;
};

export function chooseProposalName(
  draft: CharacterDraftProposal, design: ProposalNamingDesign, id: string,
): CharacterDraftProposal {
  const choice = design.candidates.find((candidate) => candidate.candidate_id === id);
  if (draft.mode !== "NEW_CHARACTER" || draft.generation_status !== "GENERATED_DRAFT"
    || design.owner !== "PLANNER" || !choice?.name || choice.name === draft.name) return draft;

  // Keep frozen_name and the original generation intact for review and replay.
  return {
    ...draft, name: choice.name, review_status: "REVIEW_REQUIRED", canon_status: "NOT_RUN",
    missing_fields: draft.missing_fields.filter((field) => field !== "name"),
  };
}

export function ProposalNameChoices({design, proposal, disabled, onChange}: Props) {
  if (!Array.isArray(design?.candidates) || !design.candidates.length
    || proposal.mode !== "NEW_CHARACTER" || proposal.generation_status !== "GENERATED_DRAFT") return null;
  const locked = design.owner !== "PLANNER";
  return (
    <details className="concept-direction-list">
      <summary className="concept-direction-heading">
        命名候选 · {design.candidates.length} <span>当前用名　{proposal.name ?? "待选"}</span>
      </summary>
      <p className="workspace-meta">
        {locked ? "原需求已指定姓名，候选仅供参考。" : "选用后请保存草稿。只改显示名，正文中的旧称呼请另行核对。"}
      </p>
      {design.selection_reasons.map((reason, index) => <p key={index}>{reason}</p>)}
      <div className="concept-direction-grid">
        {design.candidates.map((candidate) => {
          const selected = candidate.name === proposal.name;
          const rejection = design.rejected_candidates.find((item) => item.candidate_id === candidate.candidate_id);
          return (
            <article key={candidate.candidate_id} className={`concept-direction-card${selected ? " selected" : ""}`}>
              <div className="concept-direction-card-heading">
                <strong>{candidate.name}</strong>
                {candidate.candidate_id === design.selected_candidate_id && <span className="status-pill">原推荐</span>}
                <button type="button" className="button-secondary" aria-pressed={selected}
                  disabled={disabled || locked || selected}
                  onClick={() => onChange(chooseProposalName(proposal, design, candidate.candidate_id))}>
                  {selected ? "当前用名" : `选用「${candidate.name}」`}
                </button>
              </div>
              <p>{candidate.identity_rationale}</p>
              {candidate.character_alignment && <p>{candidate.character_alignment}</p>}
              {candidate.tradeoffs && <p>取舍　{candidate.tradeoffs}</p>}
              {rejection?.reason && <p>初选未采用　{rejection.reason}</p>}
              <p className="workspace-meta">
                {[candidate.identity_kind, candidate.naming_style, candidate.cultural_inspiration,
                  candidate.phonetic_rationale].filter(Boolean).join(" · ")}
              </p>
            </article>
          );
        })}
      </div>
      {design.quality_observations.map((item, index) => (
        <p key={index} className="workspace-meta">{item.dimension} · {item.observation}</p>
      ))}
    </details>
  );
}
