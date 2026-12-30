"""Loopback-only 3-stage Story Generation V1 endpoints for Studio `/stories`."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from ..local_access import require_local_studio_request
from ..schemas.story_generation import (
    StoryBlueprintRequest,
    StoryBlueprintResponse,
    StoryConceptSearchRequest,
    StoryConceptSearchResponse,
    StoryGenerationMetaResponse,
    StorySceneScriptRequest,
    StorySceneScriptResponse,
)
from ..services.story_generation import StoryGenerationWebApplication

router = APIRouter(
    prefix="/story-generation",
    tags=["story-generation"],
    dependencies=[Depends(require_local_studio_request)],
)


def _service(request: Request) -> StoryGenerationWebApplication:
    return request.app.state.story_generation


StoryGenService = Annotated[StoryGenerationWebApplication, Depends(_service)]


@router.get("/meta")
def get_story_generation_meta(service: StoryGenService) -> StoryGenerationMetaResponse:
    return service.metadata()


@router.post("/concepts")
def generate_story_concepts(
    payload: StoryConceptSearchRequest, service: StoryGenService
) -> StoryConceptSearchResponse:
    return service.generate_concepts(payload)


@router.post("/blueprint")
def generate_story_blueprint(
    payload: StoryBlueprintRequest, service: StoryGenService
) -> StoryBlueprintResponse:
    return service.generate_blueprint(payload)


@router.post("/scene")
def generate_story_scene(
    payload: StorySceneScriptRequest, service: StoryGenService
) -> StorySceneScriptResponse:
    return service.generate_scene(payload)
