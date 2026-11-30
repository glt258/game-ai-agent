from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import WebModel

ArtAssetCharacterKind = Literal["canon", "draft"]
ArtAssetStatus = Literal[
    "pending",
    "needs_revision",
    "adopted",
    "deprecated",
    "archived",
]
ArtAssetReviewStatus = Literal["needs_revision", "adopted", "deprecated", "archived"]


class ArtAssetTypeDTO(WebModel):
    id: str
    label: str


class ArtAssetCharacterDTO(WebModel):
    character_id: str
    character_kind: ArtAssetCharacterKind
    display_name: str
    summary: str
    current_portrait_version_id: str | None = None
    current_portrait_image_url: str | None = None
    pending_count: int = 0


class ArtAssetVersionDTO(WebModel):
    version_id: str
    version_number: int
    status: ArtAssetStatus
    source: str | None = None
    author_or_model: str | None = None
    prompt: str | None = None
    design_notes: str
    review_notes: str
    original_filename: str
    mime_type: str
    byte_size: int
    width: int
    height: int
    content_sha256: str
    created_at: str
    updated_at: str
    is_current_portrait: bool
    image_url: str


class ArtAssetSeriesDTO(WebModel):
    asset_id: str
    character_id: str
    character_kind: ArtAssetCharacterKind
    asset_type: str
    asset_name: str
    created_at: str
    updated_at: str
    versions: list[ArtAssetVersionDTO]


class ArtAssetCharactersResponseDTO(WebModel):
    schema_version: Literal["web-art-asset-characters/0.1"]
    characters: list[ArtAssetCharacterDTO]
    total: int
    pending_count: int
    asset_types: list[ArtAssetTypeDTO]


class ArtAssetListResponseDTO(WebModel):
    schema_version: Literal["web-art-asset-list/0.1"]
    character_id: str
    character_kind: ArtAssetCharacterKind
    assets: list[ArtAssetSeriesDTO]
    pending_count: int
    asset_types: list[ArtAssetTypeDTO]


class ArtAssetReviewRequestDTO(WebModel):
    status: ArtAssetReviewStatus
    set_as_main: bool = False
    review_notes: str | None = Field(default=None, max_length=2000)


class ArtAssetNotesUpdateDTO(WebModel):
    design_notes: str = Field(default="", max_length=4000)
    review_notes: str = Field(default="", max_length=2000)


__all__ = [
    "ArtAssetCharacterDTO",
    "ArtAssetCharacterKind",
    "ArtAssetCharactersResponseDTO",
    "ArtAssetListResponseDTO",
    "ArtAssetNotesUpdateDTO",
    "ArtAssetReviewRequestDTO",
    "ArtAssetReviewStatus",
    "ArtAssetSeriesDTO",
    "ArtAssetStatus",
    "ArtAssetTypeDTO",
    "ArtAssetVersionDTO",
]
