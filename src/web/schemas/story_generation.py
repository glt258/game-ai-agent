"""Closed Local Studio request/response contracts for 3-stage Story Generation V1."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from story_generation.contracts import (
    StoryBlueprintIRV1,
    StoryBriefContract,
    StoryConceptCandidateV1,
    StoryConceptSearchIRV1,
    StorySceneScriptIRV1,
)

from .common import WebModel

GenerationMode = Literal["live", "offline"]


class StoryGenerationCharacterOption(WebModel):
    id: str
    display_name: str
    occupation: str
    faction_id: str | None = None
    playable: bool = True


class StoryGenerationFactionOption(WebModel):
    id: str
    name: str


class StoryGenerationPresetOption(WebModel):
    id: str
    label: str
    brief: StoryBriefContract


class StoryGenerationProviderStatus(WebModel):
    configured: bool
    provider: str | None = None
    model: str | None = None
    source: str | None = None
    error_message: str | None = None


class StoryGenerationMetaResponse(WebModel):
    characters: list[StoryGenerationCharacterOption]
    factions: list[StoryGenerationFactionOption]
    districts: list[str]
    presets: list[StoryGenerationPresetOption]
    provider_status: StoryGenerationProviderStatus


class StoryConceptSearchRequest(WebModel):
    brief: StoryBriefContract
    mode: GenerationMode = "live"


class StoryConceptSearchResponse(WebModel):
    canon_status: Literal["non_canon_draft"] = "non_canon_draft"
    mode: GenerationMode
    context_fingerprint: str
    reference_ids: list[str]
    concept_search: StoryConceptSearchIRV1
    audit: dict[str, Any]


class StoryBlueprintRequest(WebModel):
    brief: StoryBriefContract
    selected_concept: StoryConceptCandidateV1
    human_feedback: str | None = Field(default=None, max_length=2000)
    mode: GenerationMode = "live"


class StoryBlueprintResponse(WebModel):
    canon_status: Literal["non_canon_draft"] = "non_canon_draft"
    mode: GenerationMode
    context_fingerprint: str
    reference_ids: list[str]
    blueprint: StoryBlueprintIRV1
    audit: dict[str, Any]


class StorySceneScriptRequest(WebModel):
    brief: StoryBriefContract
    blueprint: StoryBlueprintIRV1
    scene_id: str = Field(min_length=1, max_length=64)
    prior_handoff: str | None = Field(default=None, max_length=1000)
    human_feedback: str | None = Field(default=None, max_length=2000)
    mode: GenerationMode = "live"


class StorySceneScriptResponse(WebModel):
    canon_status: Literal["non_canon_draft"] = "non_canon_draft"
    mode: GenerationMode
    scene_script: StorySceneScriptIRV1
    rendered_script: str
    audit: dict[str, Any]
