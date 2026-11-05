"""Strict, patch-only response contract for edits to an existing character.

Unlike the new-character proposal contract, this format has no identity,
Canon authority, or whole-character fields. Scoped name changes carry optional
review candidates. The caller supplies the
stable target ID and independently enforces the selected-field allowlist.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CHARACTER_EDIT_PROPOSAL_V1 = "character_edit_proposal_v1"

EditTextField = Literal[
    "name",
    "occupation",
    "design_pitch",
    "story_hook",
    "ability_concept",
    "background",
    "knowledge_scope",
]
EditListField = Literal["personality", "relationship_ideas"]


class _StrictEditModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CharacterEditTextChangeV1(_StrictEditModel):
    field: EditTextField
    value: str = Field(min_length=1, max_length=2400)

    @field_validator("value")
    @classmethod
    def non_blank_value(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must be non-blank")
        return value


class CharacterEditListChangeV1(_StrictEditModel):
    field: EditListField
    value: list[str] = Field(min_length=1, max_length=16)

    @field_validator("value")
    @classmethod
    def clean_values(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("list values must be non-blank")
        if any(len(item) > 500 for item in cleaned):
            raise ValueError("list values are too long")
        return cleaned


class CharacterEditWeaponDesignV1(_StrictEditModel):
    name: str = Field(min_length=1, max_length=2000)
    form: str = Field(min_length=1, max_length=4000)
    category: str = Field(min_length=1, max_length=500)
    operation: str = Field(min_length=1, max_length=4000)
    combat_expression: str = Field(min_length=1, max_length=4000)
    special_properties: str = Field(min_length=1, max_length=4000)
    character_connection: str = Field(min_length=1, max_length=4000)
    limitations: str = Field(min_length=1, max_length=4000)

    @field_validator(
        "name",
        "form",
        "category",
        "operation",
        "combat_expression",
        "special_properties",
        "character_connection",
        "limitations",
    )
    @classmethod
    def non_blank_weapon_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("weapon design fields must be non-blank")
        return value


class CharacterEditWeaponChangeV1(_StrictEditModel):
    field: Literal["weapon_design"]
    value: CharacterEditWeaponDesignV1


CharacterEditChangeV1 = Annotated[
    Union[
        CharacterEditTextChangeV1,
        CharacterEditListChangeV1,
        CharacterEditWeaponChangeV1,
    ],
    Field(discriminator="field"),
]


class CharacterEditNameCandidateV1(_StrictEditModel):
    """Names only: no character facts or authority in a naming alternative."""

    name: str = Field(min_length=1, max_length=80)
    rationale: str = Field(min_length=1, max_length=240)
    direction: str = Field(min_length=1, max_length=120)


class CharacterEditProposalV1(_StrictEditModel):
    """Provider output containing only typed, reviewable field patches."""

    schema_version: Literal["character_edit_proposal_v1"]
    changes: list[CharacterEditChangeV1] = Field(min_length=1, max_length=10)
    # Empty for non-name patches and legacy responses. Generation asks for
    # 3–5 ideas when name is selected; partial usable choices stay reviewable.
    name_candidates: list[CharacterEditNameCandidateV1] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def unique_fields(self) -> "CharacterEditProposalV1":
        fields = [change.field for change in self.changes]
        if len(fields) != len(set(fields)):
            raise ValueError("each field may be proposed only once")
        return self


__all__ = [
    "CHARACTER_EDIT_PROPOSAL_V1",
    "CharacterEditProposalV1",
    "CharacterEditTextChangeV1",
    "CharacterEditListChangeV1",
    "CharacterEditWeaponDesignV1",
    "CharacterEditWeaponChangeV1",
]
