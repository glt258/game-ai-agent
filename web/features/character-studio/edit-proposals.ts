import type {
  CanonEntityDetailResponse,
  CharacterDraftEditContext,
  CharacterDraftProposal,
  CharacterEditProposalHistory,
  CharacterGenerationProposalResponse,
  CharacterWeaponDesign,
} from "../../lib/api/types";

const WEAPON_EDIT_FIELDS: ReadonlyArray<keyof CharacterWeaponDesign> = [
  "name",
  "form",
  "category",
  "operation",
  "combat_expression",
  "special_properties",
  "character_connection",
  "limitations",
];

export const existingCharacterAiFields = [
  {key: "name", label: "姓名", destination: "name.display_name"},
  {key: "occupation", label: "职业", destination: "basic_profile.occupation"},
  {key: "design_pitch", label: "人物定位", destination: "character_hook.first_impression"},
  {key: "personality", label: "核心性格", destination: "personality.surface_traits"},
  {key: "story_hook", label: "故事入口", destination: "narrative.story_entry_points"},
  {key: "ability_concept", label: "能力规则", destination: "ability.rule"},
  {key: "weapon_design", label: "武器设定", destination: "weapon_design"},
  {key: "background", label: "背景补充提案", destination: null},
  {key: "relationship_ideas", label: "关系提案", destination: null},
  {key: "knowledge_scope", label: "知识范围提案", destination: null},
] as const;

export type ExistingCharacterAiField = (typeof existingCharacterAiFields)[number]["key"];

function createDraftId(): string {
  return `draft_edit_${crypto.randomUUID()}`;
}

export function createExistingCharacterEditProposal(
  character: CanonEntityDetailResponse,
): CharacterDraftProposal {
  const editContext: CharacterDraftEditContext = {
    target_character_id: character.entity_id,
    target_name: character.name,
    source_fingerprint: character.source_fingerprint,
    accepted_changes: {},
    proposal_only_changes: {},
    ai_history: [],
    revision_history: [],
  };
  const profile = character.sections.character?.profile;
  const roles = profile?.identity?.roles ?? [];

  return {
    draft_id: createDraftId(),
    proposal_version: "character_draft_proposal_v1",
    mode: "EXISTING_CHARACTER_EDIT",
    generation_status: null,
    review_status: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    edit_context: editContext,
    frozen_name: character.name,
    name: character.name,
    legal_age_status: profile?.basic_profile?.legal_age_status === "minor"
      ? "minor"
      : profile?.basic_profile?.legal_age_status === "adult" ? "adult" : "unknown",
    gender: profile?.basic_profile?.gender ?? null,
    playable: profile?.gameplay?.playable ?? null,
    rarity: profile?.gameplay?.rarity === "A" || profile?.gameplay?.rarity === "S"
      ? profile.gameplay.rarity
      : null,
    faction_id: profile?.identity?.faction_id ?? null,
    combat_role_profile: {primary_role: null, secondary_roles: []},
    weapon_design: profile?.weapon_design ?? null,
    occupation: profile?.basic_profile?.occupation ?? character.sections.character?.occupation ?? null,
    social_role: roles[0] ?? null,
    design_pitch: profile?.character_hook?.first_impression ?? character.sections.character?.first_impression ?? null,
    personality: profile?.personality?.surface_traits ?? [],
    background: profile?.narrative?.background?.trim() || profile?.narrative?.personal_conflict?.trim() || null,
    story_hook: profile?.narrative?.story_entry_points?.join("\n") ?? null,
    ability_concept: profile?.ability?.rule ?? null,
    knowledge_scope:
      [profile?.agent_profile?.knowledge_style, profile?.agent_profile?.default_information_behavior]
        .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
        .join("；") || null,
    relationship_ideas: [],
    visual_direction: profile?.phenotype?.design_notes?.trim() || null,
    missing_fields: [],
    optional_missing_fields: [],
    field_issues: [],
    unmapped_fields: {},
    normalized_fields: [],
    new_design_fields: [],
  };
}

export function buildExistingCharacterEditBrief(
  request: string,
  character: CanonEntityDetailResponse,
  selectedFields: ExistingCharacterAiField[],
  acceptedChanges: Record<string, unknown>,
): string {
  const profile = character.sections.character?.profile ?? {};
  const selected = existingCharacterAiFields
    .filter((item) => selectedFields.includes(item.key))
    .map((item) => `${item.label} (${item.key})${item.destination ? ` → ${item.destination}` : "（仅形成未确认提案）"}`);
  const scopedProfile = selectedFields.reduce<Record<string, unknown>>((result, field) => {
    const mapping = existingCharacterAiFields.find((item) => item.key === field);
    if (mapping?.destination) result[mapping.destination] = readProfilePath(profile, mapping.destination);
    return result;
  }, {});

  return [
    `这是对已有 Canon 角色的局部修改建议，不是创建同名新角色。`,
    `角色稳定 ID：${character.entity_id}`,
    `角色名称：${character.name}`,
    `角色当前已确认档案：${JSON.stringify(profile)}`,
    `当前草稿中已接受的字段补丁：${JSON.stringify(acceptedChanges)}`,
    `本次允许提出建议的范围：${selected.join("；")}`,
    `本次范围内字段的当前值：${JSON.stringify(scopedProfile)}`,
    `要求：只根据用户请求提出修改。未选字段必须保持原值；不要把历史未接受提案当成约束；关系建议保持为未确认提案。`,
    `用户请求：${request.trim()}`,
  ].join("\n\n");
}

export function toExistingCharacterSuggestion(
  result: CharacterGenerationProposalResponse,
  request: string,
  selectedFields: ExistingCharacterAiField[],
): CharacterEditProposalHistory {
  const suggestedChanges: Record<string, unknown> = {};
  const proposalOnlyChanges: Record<string, unknown> = {};
  const fieldDecisions: Record<string, "PENDING"> = {};
  const source = result.proposal;

  for (const field of existingCharacterAiFields) {
    if (!selectedFields.includes(field.key)) continue;
    const value = source[field.key as keyof typeof source];
    if (value === undefined || value === null || value === "") continue;
    if (field.destination) {
      if (field.key === "weapon_design" && typeof value === "object" && !Array.isArray(value)) {
        const weapon = value as Record<string, unknown>;
        suggestedChanges[field.destination] = Object.fromEntries(
          WEAPON_EDIT_FIELDS.map((key) => [key, weapon[key]]),
        );
      } else {
        suggestedChanges[field.destination] = field.key === "story_hook"
          ? [value as string]
          : value;
      }
      fieldDecisions[field.destination] = "PENDING";
    } else {
      proposalOnlyChanges[field.key] = value;
      fieldDecisions[field.key] = "PENDING";
    }
  }

  return {
    proposal_id: source.draft_id,
    request: request.trim(),
    scope: [...selectedFields],
    suggested_changes: suggestedChanges,
    proposal_only_changes: proposalOnlyChanges,
    field_decisions: fieldDecisions,
    decision: "PENDING",
    created_at: new Date().toISOString(),
  };
}

export function acceptSuggestionField(
  proposal: CharacterDraftProposal,
  proposalId: string,
  field: string,
): CharacterDraftProposal {
  const context = proposal.edit_context;
  if (!context) return proposal;
  const history = context.ai_history.map((item) => {
    if (item.proposal_id !== proposalId || item.field_decisions[field] === "ACCEPTED") return item;
    const nextAccepted = {...context.accepted_changes};
    const nextProposalOnly = {...context.proposal_only_changes};
    if (Object.hasOwn(item.suggested_changes, field)) {
      nextAccepted[field] = item.suggested_changes[field];
    } else if (Object.hasOwn(item.proposal_only_changes, field)) {
      nextProposalOnly[field] = item.proposal_only_changes[field];
    } else {
      return item;
    }
    const fieldDecisions = {...item.field_decisions, [field]: "ACCEPTED" as const};
    const decision = resolvedDecision(fieldDecisions);
    return {...item, field_decisions: fieldDecisions, decision};
  });
  const selected = history.find((item) => item.proposal_id === proposalId);
  if (!selected) return proposal;
  const nextAccepted = {...context.accepted_changes};
  const nextProposalOnly = {...context.proposal_only_changes};
  if (Object.hasOwn(selected.suggested_changes, field)) {
    nextAccepted[field] = selected.suggested_changes[field];
  } else if (Object.hasOwn(selected.proposal_only_changes, field)) {
    nextProposalOnly[field] = selected.proposal_only_changes[field];
  }
  return {
    ...proposal,
    review_status: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    edit_context: {
      ...context,
      accepted_changes: nextAccepted,
      proposal_only_changes: nextProposalOnly,
      ai_history: history,
    },
  };
}

export function rejectSuggestionField(
  proposal: CharacterDraftProposal,
  proposalId: string,
  field: string,
): CharacterDraftProposal {
  if (!proposal.edit_context) return proposal;
  return {
    ...proposal,
    edit_context: {
      ...proposal.edit_context,
      ai_history: proposal.edit_context.ai_history.map((item) => {
        if (item.proposal_id !== proposalId || item.field_decisions[field] !== "PENDING") return item;
        const fieldDecisions = {...item.field_decisions, [field]: "REJECTED" as const};
        return {...item, field_decisions: fieldDecisions, decision: resolvedDecision(fieldDecisions)};
      }),
    },
  };
}

function resolvedDecision(
  fieldDecisions: Record<string, "PENDING" | "ACCEPTED" | "REJECTED">,
): "PENDING" | "ACCEPTED" | "REJECTED" {
  const values = Object.values(fieldDecisions);
  if (values.length > 0 && values.every((value) => value === "ACCEPTED")) return "ACCEPTED";
  if (values.length > 0 && values.every((value) => value === "REJECTED")) return "REJECTED";
  return "PENDING";
}

function readProfilePath(profile: object, path: string): unknown {
  return path.split(".").reduce<unknown>((value, key) => {
    if (!value || typeof value !== "object") return undefined;
    return (value as Record<string, unknown>)[key];
  }, profile);
}
