"""Loopback-only story draft and immutable version endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from ..local_access import require_local_studio_request
from ..schemas.story_drafts import (
    CreateStoryDraft,
    SaveStoryDraft,
    StoryDraftHistory,
    StoryDraftList,
    StoryDraftRecord,
)
from ..services.story_drafts import StoryDraftApplication

router = APIRouter(
    prefix="/story-drafts",
    tags=["story-drafts"],
    dependencies=[Depends(require_local_studio_request)],
)


def _service(request: Request) -> StoryDraftApplication:
    return StoryDraftApplication(request.app.state.database_path)


StoryService = Annotated[StoryDraftApplication, Depends(_service)]


@router.get("")
def list_story_drafts(service: StoryService) -> StoryDraftList:
    return service.list_drafts()


@router.post("", status_code=201)
def create_story_draft(payload: CreateStoryDraft, service: StoryService) -> StoryDraftRecord:
    return service.create(payload.draft)


@router.get("/{draft_id}")
def get_story_draft(draft_id: str, service: StoryService) -> StoryDraftRecord:
    return service.get(draft_id)


@router.put("/{draft_id}")
def save_story_draft(
    draft_id: str, payload: SaveStoryDraft, service: StoryService
) -> StoryDraftRecord:
    return service.save(draft_id, payload.expected_revision, payload.draft)


@router.get("/{draft_id}/versions")
def list_story_versions(draft_id: str, service: StoryService) -> StoryDraftHistory:
    return service.versions(draft_id)


@router.get("/{draft_id}/versions/{revision}")
def get_story_version(
    draft_id: str,
    revision: Annotated[int, Path(ge=1, le=2**63 - 1)],
    service: StoryService,
) -> StoryDraftRecord:
    return service.get(draft_id, revision)
