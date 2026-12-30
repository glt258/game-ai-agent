"""Closed Local Studio contracts for manually authored, non-Canon stories."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from .common import WebModel

MAX_STORY_CHARACTERS = 500_000
StoryTitle = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"\S")]
ReferenceId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class StoryDraftScene(WebModel):
    id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    title: str = Field(max_length=160)
    objective: str = Field(max_length=4_000)
    script: str = Field(max_length=50_000)


class StoryDraftContent(WebModel):
    """Allow unfinished scenes. References are inert labels with no read or write authority."""

    title: StoryTitle
    brief: str = Field(max_length=20_000)
    reference_ids: list[ReferenceId] = Field(max_length=60)
    scenes: list[StoryDraftScene] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_scenes(self) -> StoryDraftContent:
        if len({scene.id for scene in self.scenes}) != len(self.scenes):
            raise ValueError("场景 ID 不能重复。")
        # Bound each full snapshot independently of the allowed number of scenes.
        size = len(self.title) + len(self.brief)
        for scene in self.scenes:
            size += len(scene.title) + len(scene.objective) + len(scene.script)
        if size > MAX_STORY_CHARACTERS:
            raise ValueError("剧情标题、梗概和所有场景的文字合计不能超过 50 万字。")
        return self


class CreateStoryDraft(WebModel):
    draft: StoryDraftContent


class SaveStoryDraft(CreateStoryDraft):
    expected_revision: int = Field(strict=True, ge=1)


class StoryDraftSummary(WebModel):
    id: str
    title: StoryTitle
    revision: int = Field(ge=1)
    updated_at: str


class StoryDraftRecord(StoryDraftSummary):
    draft: StoryDraftContent


class StoryDraftList(WebModel):
    drafts: list[StoryDraftSummary]


class StoryDraftHistory(WebModel):
    versions: list[StoryDraftSummary]
