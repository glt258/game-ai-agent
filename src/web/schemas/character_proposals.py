from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from .characters import (
    CharacterDraftProposalDTO,
    CharacterGenerationProposalResponseDTO,
)
from .common import WebModel
from .validation import CharacterDraftProposalValidationResponseDTO


class CharacterDraftProposalSaveRequestDTO(WebModel):
    """Create a saved editable proposal without approving or publishing it."""

    schema_version: Literal["web-character-draft-proposal-save/0.1"]
    generation: CharacterGenerationProposalResponseDTO | None = None
    proposal: CharacterDraftProposalDTO


class CharacterDraftProposalUpdateRequestDTO(WebModel):
    schema_version: Literal["web-character-draft-proposal-save/0.1"]
    expected_revision: int = Field(ge=1)
    proposal: CharacterDraftProposalDTO


class CharacterDraftProposalReviewRequestDTO(WebModel):
    confirmation: Literal["I_CONFIRM_PROPOSAL_REVIEW"]


class CharacterDraftProposalRejectRequestDTO(WebModel):
    expected_revision: int = Field(ge=1)
    confirmation: Literal["I_CONFIRM_PROPOSAL_REJECTION"]


class CharacterDraftProposalCanonCreateRequestDTO(WebModel):
    expected_revision: int = Field(ge=1)
    confirmation: Literal["CONFIRM_NEW_CHARACTER_CANON_CREATION"]
    combat_reason: str | None = Field(default=None, max_length=1200)


class CharacterDraftProposalCanonUpdateRequestDTO(WebModel):
    expected_revision: int = Field(ge=1)
    confirmation: Literal["CONFIRM_EXISTING_CHARACTER_CANON_UPDATE"]


class CharacterEditSuggestionJobRequestDTO(WebModel):
    expected_revision: int = Field(ge=1)
    naming_intent: Literal["REDESIGN", "POLISH"] = "REDESIGN"
    request_id: str | None = Field(
        default=None,
        pattern=r"[A-Za-z][A-Za-z0-9_.-]*",
        max_length=128,
    )
    request: str = Field(min_length=1, max_length=12000)
    fields: list[
        Literal[
            "name",
            "occupation",
            "design_pitch",
            "personality",
            "story_hook",
            "ability_concept",
            "background",
            "relationship_ideas",
            "knowledge_scope",
            "weapon_design",
        ]
    ] = Field(min_length=1, max_length=10)

    @field_validator("request")
    @classmethod
    def non_blank_request(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("request must be non-blank")
        return value

    @field_validator("fields")
    @classmethod
    def unique_fields(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("fields must not contain duplicates")
        return value


class CharacterDraftProposalSummaryDTO(WebModel):
    proposal_id: str
    name: str | None
    review_state: Literal["REVIEW_REQUIRED", "VALIDATED", "REJECTED"]
    canon_status: Literal["NOT_RUN", "PASSED", "WARNING", "FAILED"]
    revision: int = Field(ge=1)
    created_at: str
    updated_at: str
    mode: Literal["NEW_CHARACTER", "EXISTING_CHARACTER_EDIT"] = "NEW_CHARACTER"
    target_character_id: str | None = None


class CharacterDraftProposalRecordDTO(WebModel):
    schema_version: Literal["web-character-draft-proposal-record/0.1"]
    proposal_id: str
    review_state: Literal["REVIEW_REQUIRED", "VALIDATED", "REJECTED"]
    canon_status: Literal["NOT_RUN", "PASSED", "WARNING", "FAILED"]
    revision: int = Field(ge=1)
    created_at: str
    updated_at: str
    generation: CharacterGenerationProposalResponseDTO | None = None
    proposal: CharacterDraftProposalDTO
    validation: CharacterDraftProposalValidationResponseDTO | None = None
    sibling_proposals_by_concept_id: dict[str, str] = Field(default_factory=dict)
    published_character_id: str | None = None


class CharacterDraftProposalListResponseDTO(WebModel):
    schema_version: Literal["web-character-draft-proposal-list/0.1"]
    proposals: list[CharacterDraftProposalSummaryDTO] = Field(default_factory=list)
    total: int = Field(ge=0)


__all__ = [
    "CharacterDraftProposalCanonCreateRequestDTO",
    "CharacterDraftProposalListResponseDTO",
    "CharacterDraftProposalCanonUpdateRequestDTO",
    "CharacterDraftProposalRecordDTO",
    "CharacterDraftProposalRejectRequestDTO",
    "CharacterDraftProposalReviewRequestDTO",
    "CharacterDraftProposalSaveRequestDTO",
    "CharacterDraftProposalSummaryDTO",
    "CharacterDraftProposalUpdateRequestDTO",
    "CharacterEditSuggestionJobRequestDTO",
]
