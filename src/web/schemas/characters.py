from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from combat_semantics import CANONICAL_COMBAT_ROLES

from .common import (
    ModelInvocationDTO,
    ModelUsageSummaryDTO,
    PipelineStepDTO,
    ValidatorResultDTO,
    WebModel,
)

CombatRoleLiteral = Literal["main_dps", "sub_dps", "support", "healer", "control", "defense"]
ConceptBatchId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=128)]


class CombatRoleProfileDTO(WebModel):
    primary_role: CombatRoleLiteral | None = None
    secondary_roles: list[CombatRoleLiteral] = Field(default_factory=list)

    @field_validator("secondary_roles")
    @classmethod
    def unique_secondary_roles(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("secondary_roles must not contain duplicates")
        return value

    @model_validator(mode="after")
    def primary_not_secondary(self) -> "CombatRoleProfileDTO":
        if self.primary_role is not None and self.primary_role in self.secondary_roles:
            raise ValueError("primary_role must not also occur in secondary_roles")
        return self


class ConceptCandidateDTO(WebModel):
    concept_id: str = Field(min_length=1, max_length=128)
    one_line_identity: str = Field(min_length=1, max_length=2000)
    dramatic_axis: str = Field(min_length=1, max_length=2000)
    character_contradiction: str = Field(min_length=1, max_length=2000)
    player_hook: str = Field(min_length=1, max_length=2000)
    relationship_axis: str = Field(min_length=1, max_length=2000)
    gameplay_fantasy: str = Field(min_length=1, max_length=2000)
    # Optional for backward compatibility with requests and saved proposals
    # created before the concept-level bias slot existed.
    bias_rule: str = Field(default="", max_length=2000)
    visual_anchor: str = Field(min_length=1, max_length=2000)
    differentiation_basis: list[str] = Field(min_length=1, max_length=16)
    major_risk: str = Field(min_length=1, max_length=2000)
    status: Literal["PROPOSED", "SELECTED"] = "PROPOSED"
    source: Literal["PLANNER_PROPOSAL"] = "PLANNER_PROPOSAL"


class ConceptSelectionDTO(WebModel):
    selected_concept_id: str
    selection_reasons: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)
    preserve_elements: list[str] = Field(default_factory=list)
    rejected_reasons: list[str] = Field(default_factory=list)


class CharacterGenerationRequestDTO(WebModel):
    brief: str = Field(min_length=1, max_length=12000)
    hard_constraints: list[str] = Field(default_factory=list, max_length=32)
    soft_preferences: list[str] = Field(default_factory=list, max_length=32)
    forbidden_elements: list[str] = Field(default_factory=list, max_length=32)
    desired_connections: list[str] = Field(default_factory=list, max_length=32)
    request_id: str | None = Field(
        default=None,
        pattern=r"[A-Za-z][A-Za-z0-9_.-]*",
        max_length=128,
    )
    combat_role_profile: CombatRoleProfileDTO | None = None
    concept_batch_id: ConceptBatchId | None = None
    selected_concept_seed: ConceptCandidateDTO | None = None
    concept_candidates: list[ConceptCandidateDTO] = Field(default_factory=list, max_length=3)
    resolved_intent: dict[str, Any] | None = None

    @field_validator("brief")
    @classmethod
    def non_blank_brief(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("brief must be a non-empty string")
        return value

    @field_validator(
        "hard_constraints",
        "soft_preferences",
        "forbidden_elements",
        "desired_connections",
    )
    @classmethod
    def clean_string_lists(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            item = item.strip()
            if not item:
                raise ValueError("list items must be non-empty strings")
            if len(item) > 2000:
                raise ValueError("list items are too long")
            cleaned.append(item)
        return cleaned

    @model_validator(mode="after")
    def validate_concept_selection_context(self) -> "CharacterGenerationRequestDTO":
        if self.concept_candidates:
            if len(self.concept_candidates) != 3:
                raise ValueError("concept_candidates must contain exactly three candidates")
            ids = [item.concept_id for item in self.concept_candidates]
            if len(ids) != len(set(ids)):
                raise ValueError("concept_candidates must have unique concept_id values")
        if self.selected_concept_seed is not None and self.concept_candidates:
            selected = self.selected_concept_seed.model_dump(
                exclude={"status", "source"}, mode="json"
            )
            candidates = {
                item.concept_id: item.model_dump(exclude={"status", "source"}, mode="json")
                for item in self.concept_candidates
            }
            if candidates.get(self.selected_concept_seed.concept_id) != selected:
                raise ValueError("selected_concept_seed must exactly match a supplied candidate")
        return self


class CanonBasisDTO(WebModel):
    source_id: str
    supports: list[str] = Field(default_factory=list)
    source_type: str | None = None


class StoryLinkDTO(WebModel):
    target_id: str
    relation: str
    status: str


class RelationshipDTO(WebModel):
    target_id: str | None = None
    description: str | None = None
    status: str | None = None
    type: str | None = None


class CharacterWeaponDesignDTO(WebModel):
    name: str
    form: str
    category: str
    operation: str
    combat_expression: str
    special_properties: str
    character_connection: str
    limitations: str
    design_status: Literal["UNREVIEWED", "CONFIRMED"] = "UNREVIEWED"


class CharacterDraftDTO(WebModel):
    draft_id: str
    status: str
    name: str
    canonical_character_id: str | None = None
    legal_age_status: Literal["minor", "adult", "unknown"] = "unknown"
    gender: str | None = None
    faction_id: str | None = None
    occupation: str
    social_role: str
    combat_role_profile: CombatRoleProfileDTO
    weapon_design: CharacterWeaponDesignDTO | None = None
    design_pitch: str
    personality: list[str]
    background: str
    story_hook: str
    relationships: list[RelationshipDTO]
    ability_concept: str
    knowledge_scope: str
    canon_basis: list[CanonBasisDTO]
    new_design_elements: list[str]
    open_questions: list[str]
    constraint_notes: list[str]
    story_link: StoryLinkDTO | None = None
    proposed_new_content: list[str]


class ProposalFieldIssueDTO(WebModel):
    field_path: str
    code: str
    expected_type: str | None = None


class CharacterEditProposalHistoryDTO(WebModel):
    proposal_id: str
    request: str
    scope: list[str] = Field(default_factory=list)
    suggested_changes: dict[str, Any] = Field(default_factory=dict)
    proposal_only_changes: dict[str, Any] = Field(default_factory=dict)
    field_decisions: dict[str, Literal["PENDING", "ACCEPTED", "REJECTED"]] = Field(
        default_factory=dict
    )
    decision: Literal["PENDING", "ACCEPTED", "REJECTED"] = "PENDING"
    created_at: str
    naming_intent: Literal["NEW", "REDESIGN", "POLISH"] | None = None
    original_name: str | None = None
    name_candidates: list[dict[str, Any]] = Field(default_factory=list)
    naming_warnings: list[str] = Field(default_factory=list)
    name_edits: list[dict[str, Any]] = Field(default_factory=list)


class CharacterEditRevisionHistoryDTO(WebModel):
    revision: int = Field(ge=1)
    saved_at: str
    accepted_changes: dict[str, Any] = Field(default_factory=dict)
    proposal_only_changes: dict[str, Any] = Field(default_factory=dict)


class CharacterEditFormalUpdateDTO(WebModel):
    status: Literal["PENDING", "APPLIED", "FAILED"]
    attempt_id: str
    source_fingerprint_before: str = Field(pattern=r"^[a-f0-9]{64}$")
    patch_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_fingerprint_after: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    updated_fields: list[str] = Field(default_factory=list)
    canon_status: Literal["NOT_RUN", "PASSED", "WARNING"] = "NOT_RUN"
    error_code: str | None = None
    updated_at: str


class CharacterDraftEditContextDTO(WebModel):
    target_character_id: str
    target_name: str
    source_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    accepted_changes: dict[str, Any] = Field(default_factory=dict)
    proposal_only_changes: dict[str, Any] = Field(default_factory=dict)
    ai_history: list[CharacterEditProposalHistoryDTO] = Field(default_factory=list)
    revision_history: list[CharacterEditRevisionHistoryDTO] = Field(default_factory=list)
    formal_update: CharacterEditFormalUpdateDTO | None = None


class CharacterDraftProposalDTO(WebModel):
    draft_id: str
    proposal_version: Literal["character_draft_proposal_v1"]
    mode: Literal["NEW_CHARACTER", "EXISTING_CHARACTER_EDIT"] = "NEW_CHARACTER"
    generation_status: Literal["GENERATED_DRAFT", "REJECTED"] | None = None
    review_status: Literal["REVIEW_REQUIRED", "VALIDATED", "REJECTED"]
    canon_status: Literal["NOT_RUN", "PASSED", "WARNING", "FAILED"]
    edit_context: CharacterDraftEditContextDTO | None = None
    frozen_name: str | None = None
    name: str | None = None
    legal_age_status: Literal["minor", "adult", "unknown"] = "unknown"
    gender: str | None = None
    playable: bool | None = None
    rarity: Literal["A", "S"] | None = None
    faction_id: str | None = None
    combat_role_profile: CombatRoleProfileDTO = Field(default_factory=CombatRoleProfileDTO)
    weapon_design: CharacterWeaponDesignDTO | None = None
    occupation: str | None = None
    social_role: str | None = None
    design_pitch: str | None = None
    personality: list[str] = Field(default_factory=list)
    background: str | None = None
    story_hook: str | None = None
    ability_concept: str | None = None
    knowledge_scope: str | None = None
    relationship_ideas: list[str] = Field(default_factory=list)
    visual_direction: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    optional_missing_fields: list[str] = Field(default_factory=list)
    field_issues: list[ProposalFieldIssueDTO] = Field(default_factory=list)
    unmapped_fields: dict[str, Any] = Field(default_factory=dict)
    normalized_fields: list[str] = Field(default_factory=list)
    new_design_fields: list[str] = Field(default_factory=list)


class CharacterIntentDTO(WebModel):
    role_type: str
    rarity: int | None = None
    target_audience: str
    personality_keywords: list[str]
    design_goals: list[str]
    forbidden_patterns: list[str]
    element: str | None = None
    raw_request: str
    combat_role_profile: CombatRoleProfileDTO
    requested_affiliation_id: str | None = None


class CharacterAffiliationContextDTO(WebModel):
    faction_id: str
    name: str
    faction_type: str
    summary: str
    typical_roles: list[str]
    semantic_terms: list[str]
    division_names: list[str]


class CharacterPlanDTO(WebModel):
    parsed_intent: CharacterIntentDTO
    combat_role_profile: CombatRoleProfileDTO
    generation_constraints: list[str]
    recommended_traits: list[str]
    expected_affiliation_id: str | None = None
    affiliation_context: CharacterAffiliationContextDTO | None = None


class ToolAuditDTO(WebModel):
    round: int
    tool_name: str
    result_status: str
    source_ids: list[str]
    denied_requested_ids: list[str]
    resolver_reason_code: str | None = None


class ContractRecoveryDTO(WebModel):
    status: str
    attempted: bool
    missing_required: list[str]
    unknown_fields: list[str]
    invalid_fields: list[str]
    recovered_fields: list[str]
    discarded_unknown_fields: list[str]


class GenerationAuditDTO(WebModel):
    request_id: str
    tool_rounds: int
    tool_calls: list[ToolAuditDTO]
    source_ids: list[str]
    reference_ids: list[str]
    normalized_fields: list[str]
    contract_recovery: ContractRecoveryDTO


class RepairDTO(WebModel):
    repair_performed: bool
    repair_attempts: int
    status: str
    repair_succeeded: bool
    changed_fields: list[str]
    initial_status: str
    final_status: str
    failure_code: str | None = None


class CombatDTO(WebModel):
    combat_role_profile: CombatRoleProfileDTO
    skill_shadow_available: bool
    skill_shadow_status: str
    skill_summary: str | None = None
    skill_evaluation: dict[str, Any] | None = None


class RawCharacterResultDTO(WebModel):
    draft: dict[str, Any]
    plan: dict[str, Any] | None
    generation_audit: dict[str, Any]
    authoring_audit: dict[str, Any]


class CharacterGenerationResponseDTO(WebModel):
    schema_version: Literal["web-character-generation/0.1"]
    status: Literal["completed"]
    request: CharacterGenerationRequestDTO
    draft: CharacterDraftDTO
    plan: CharacterPlanDTO | None
    combat: CombatDTO
    canon_basis: list[CanonBasisDTO]
    validators: list[ValidatorResultDTO]
    repair: RepairDTO
    model_invocations: list[ModelInvocationDTO]
    usage_summary: ModelUsageSummaryDTO
    pipeline: list[PipelineStepDTO]
    audit: GenerationAuditDTO
    raw_data: RawCharacterResultDTO


class CharacterGenerationProposalResponseDTO(WebModel):
    schema_version: Literal["web-character-generation-proposal/0.1"]
    status: Literal["review_required", "rejected"]
    request: CharacterGenerationRequestDTO
    proposal: CharacterDraftProposalDTO
    plan: CharacterPlanDTO | None
    concept_batch_id: ConceptBatchId | None = None
    concept_candidates: list[ConceptCandidateDTO] = Field(default_factory=list)
    concept_selection: ConceptSelectionDTO | None = None
    validators: list[ValidatorResultDTO]
    model_invocations: list[ModelInvocationDTO]
    usage_summary: ModelUsageSummaryDTO
    pipeline: list[PipelineStepDTO]
    audit: dict[str, Any]


__all__ = [
    "CANONICAL_COMBAT_ROLES",
    "CanonBasisDTO",
    "CharacterGenerationRequestDTO",
    "CharacterEditProposalHistoryDTO",
    "CharacterEditFormalUpdateDTO",
    "CharacterEditRevisionHistoryDTO",
    "CharacterDraftProposalDTO",
    "CharacterDraftEditContextDTO",
    "CharacterGenerationProposalResponseDTO",
    "CharacterGenerationResponseDTO",
    "CharacterPlanDTO",
    "CombatDTO",
    "ConceptCandidateDTO",
    "ConceptSelectionDTO",
]
