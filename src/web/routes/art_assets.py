from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import Response

from persistence.art_assets import ArtAssetNotFoundError

from ..errors import WebApplicationError, map_persistence_exception
from ..schemas.art_assets import (
    ArtAssetCharacterKind,
    ArtAssetCharactersResponseDTO,
    ArtAssetListResponseDTO,
    ArtAssetNotesUpdateDTO,
    ArtAssetReviewRequestDTO,
)
from ..schemas.common import ErrorResponseDTO
from ..services.art_assets import (
    MAX_ART_ASSET_BYTES,
    ArtAssetApplication,
    ArtAssetInputError,
    inspect_art_asset_image,
)

router = APIRouter(prefix="/art-assets", tags=["art-assets"])


def _service(request: Request) -> ArtAssetApplication:
    return request.app.state.art_assets


def _run(operation: Callable[[], Any]) -> Any:
    try:
        return operation()
    except WebApplicationError:
        raise
    except ArtAssetInputError as error:
        raise _invalid(str(error)) from error
    except ArtAssetNotFoundError as error:
        raise _not_found("找不到这张美术资产。") from error
    except ValueError as error:
        raise _invalid(str(error)) from error
    except Exception as error:
        raise map_persistence_exception(error) from error


async def _read_upload(file: UploadFile):
    try:
        content = await file.read(MAX_ART_ASSET_BYTES + 1)
    finally:
        await file.close()
    try:
        return inspect_art_asset_image(content, file.filename)
    except ArtAssetInputError as error:
        raise _invalid(str(error)) from error


@router.get("/characters", response_model=ArtAssetCharactersResponseDTO)
def list_art_asset_characters(request: Request) -> ArtAssetCharactersResponseDTO:
    return _run(lambda: _service(request).list_characters())


@router.get("", response_model=ArtAssetListResponseDTO)
def list_art_assets(
    request: Request,
    character_id: str = Query(min_length=1, max_length=200),
    character_kind: ArtAssetCharacterKind = Query(),
    asset_type: str | None = Query(default=None, max_length=80),
) -> ArtAssetListResponseDTO:
    return _run(
        lambda: _service(request).list_assets(character_kind, character_id, asset_type)
    )


@router.post(
    "",
    response_model=ArtAssetListResponseDTO,
    status_code=201,
    responses={404: {"model": ErrorResponseDTO}, 422: {"model": ErrorResponseDTO}},
)
async def create_art_asset(
    request: Request,
    file: UploadFile = File(...),
    character_id: str = Form(..., min_length=1, max_length=200),
    character_kind: ArtAssetCharacterKind = Form(...),
    asset_type: str = Form(..., min_length=1, max_length=80),
    asset_name: str | None = Form(default=None, max_length=160),
    source: str | None = Form(default=None, max_length=200),
    author_or_model: str | None = Form(default=None, max_length=200),
    prompt: str | None = Form(default=None, max_length=12000),
    design_notes: str | None = Form(default=None, max_length=4000),
) -> ArtAssetListResponseDTO:
    image = await _read_upload(file)
    return _run(
        lambda: _service(request).create_asset(
            character_kind=character_kind,
            character_id=character_id,
            asset_name=asset_name,
            asset_type=asset_type,
            source=source,
            author_or_model=author_or_model,
            prompt=prompt,
            design_notes=design_notes,
            image=image,
        )
    )


@router.post(
    "/{asset_id}/versions",
    response_model=ArtAssetListResponseDTO,
    status_code=201,
    responses={404: {"model": ErrorResponseDTO}, 422: {"model": ErrorResponseDTO}},
)
async def add_art_asset_version(
    asset_id: str,
    request: Request,
    file: UploadFile = File(...),
    source: str | None = Form(default=None, max_length=200),
    author_or_model: str | None = Form(default=None, max_length=200),
    prompt: str | None = Form(default=None, max_length=12000),
    design_notes: str | None = Form(default=None, max_length=4000),
) -> ArtAssetListResponseDTO:
    image = await _read_upload(file)
    return _run(
        lambda: _service(request).add_version(
            asset_id,
            source=source,
            author_or_model=author_or_model,
            prompt=prompt,
            design_notes=design_notes,
            image=image,
        )
    )


@router.post(
    "/versions/{version_id}/review",
    response_model=ArtAssetListResponseDTO,
    responses={404: {"model": ErrorResponseDTO}, 422: {"model": ErrorResponseDTO}},
)
def review_art_asset_version(
    version_id: str,
    payload: ArtAssetReviewRequestDTO,
    request: Request,
) -> ArtAssetListResponseDTO:
    return _run(
        lambda: _service(request).review_version(
            version_id,
            status=payload.status,
            review_notes=payload.review_notes,
            set_as_main=payload.set_as_main,
        )
    )


@router.patch(
    "/versions/{version_id}/notes",
    response_model=ArtAssetListResponseDTO,
    responses={404: {"model": ErrorResponseDTO}, 422: {"model": ErrorResponseDTO}},
)
def update_art_asset_notes(
    version_id: str,
    payload: ArtAssetNotesUpdateDTO,
    request: Request,
) -> ArtAssetListResponseDTO:
    return _run(
        lambda: _service(request).update_notes(
            version_id,
            design_notes=payload.design_notes,
            review_notes=payload.review_notes,
        )
    )


@router.delete(
    "/versions/{version_id}",
    status_code=204,
    responses={404: {"model": ErrorResponseDTO}},
)
def delete_art_asset_version(version_id: str, request: Request) -> Response:
    _run(lambda: _service(request).delete_version(version_id))
    return Response(status_code=204)


@router.get(
    "/versions/{version_id}/image",
    responses={404: {"model": ErrorResponseDTO}},
)
def get_art_asset_image(version_id: str, request: Request) -> Response:
    image = _run(lambda: _service(request).get_image(version_id))
    extension_by_type = {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/webp": "webp",
    }
    extension = extension_by_type[image["mime_type"]]
    return Response(
        content=image["image_bytes"],
        media_type=image["mime_type"],
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'inline; filename="art-asset.{extension}"',
            "ETag": f'"{image["content_sha256"]}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


def _invalid(message: str) -> WebApplicationError:
    return WebApplicationError(
        "ART_ASSET_INVALID_REQUEST",
        message,
        status_code=422,
        stage="art_assets",
        retryable=False,
    )


def _not_found(message: str) -> WebApplicationError:
    return WebApplicationError(
        "ART_ASSET_NOT_FOUND",
        message,
        status_code=404,
        stage="art_assets",
        retryable=False,
    )


__all__ = ["router"]
