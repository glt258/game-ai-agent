from __future__ import annotations

import hashlib
import re
import warnings
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path, PureWindowsPath
from typing import Any

from PIL import Image, UnidentifiedImageError

from persistence import PersistenceUnitOfWork
from persistence.art_assets import ArtAssetRepository
from persistence.errors import CharacterNotFoundError

from ..errors import WebApplicationError
from ..schemas.art_assets import (
    ArtAssetCharacterDTO,
    ArtAssetCharacterKind,
    ArtAssetCharactersResponseDTO,
    ArtAssetListResponseDTO,
    ArtAssetSeriesDTO,
    ArtAssetStatus,
    ArtAssetTypeDTO,
    ArtAssetVersionDTO,
)
from .canon import CanonEntityNotFoundError, CanonReadApplication

MAX_ART_ASSET_BYTES = 25 * 1024 * 1024
MAX_ART_ASSET_PIXELS = 40_000_000

ART_ASSET_TYPES: tuple[tuple[str, str], ...] = (
    ("formal_illustration", "正式立绘"),
    ("design_draft", "角色设计草稿"),
    ("avatar", "角色头像"),
    ("chibi", "Q 版角色"),
    ("turnaround", "角色三视图"),
    ("weapon_design", "武器设计图"),
    ("expression", "表情差分"),
    ("costume_skin", "服装与皮肤"),
    ("skill_effect_concept", "技能特效概念图"),
    ("other", "其他"),
)
_ASSET_TYPE_LABELS = dict(ART_ASSET_TYPES)
_IMAGE_FORMATS = {
    "PNG": ("image/png", {".png"}),
    "JPEG": ("image/jpeg", {".jpg", ".jpeg"}),
    "WEBP": ("image/webp", {".webp"}),
}


class ArtAssetInputError(ValueError):
    """Raised when image content or user-supplied asset metadata is invalid."""


@dataclass(frozen=True)
class ValidatedArtAssetImage:
    content: bytes
    mime_type: str
    original_filename: str
    byte_size: int
    width: int
    height: int
    content_sha256: str


def inspect_art_asset_image(content: bytes, filename: str | None) -> ValidatedArtAssetImage:
    """Validate the actual image decoder format while preserving source bytes."""

    if not content:
        raise ArtAssetInputError("请选择一张图片后再提交。")
    if len(content) > MAX_ART_ASSET_BYTES:
        raise ArtAssetInputError("图片不能超过 25 MiB。")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as image:
                image_format = image.format
                width, height = image.size
                image.verify()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        UnidentifiedImageError,
        ValueError,
    ) as error:
        raise ArtAssetInputError("图片内容无法解码，请上传有效的 PNG、JPEG 或 WebP 文件。") from error

    format_details = _IMAGE_FORMATS.get(str(image_format).upper())
    if format_details is None:
        raise ArtAssetInputError("仅支持 PNG、JPEG 和 WebP 图片。")
    if width <= 0 or height <= 0 or width * height > MAX_ART_ASSET_PIXELS:
        raise ArtAssetInputError("图片尺寸过大，请将长宽像素乘积控制在 4000 万以内。")

    safe_filename = _safe_display_filename(filename, format_details[1])
    return ValidatedArtAssetImage(
        content=content,
        mime_type=format_details[0],
        original_filename=safe_filename,
        byte_size=len(content),
        width=width,
        height=height,
        content_sha256=hashlib.sha256(content).hexdigest(),
    )


def _safe_display_filename(filename: str | None, extensions: set[str]) -> str:
    raw_name = filename or ""
    basename = PureWindowsPath(raw_name.replace("/", "\\")).name
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", basename).strip(" .")
    if not cleaned:
        extension = sorted(extensions)[0]
        return f"uploaded-image{extension}"
    suffix = Path(cleaned).suffix.casefold()
    expected_extensions = {extension for _mime, allowed in _IMAGE_FORMATS.values() for extension in allowed}
    if suffix in expected_extensions and suffix not in extensions:
        raise ArtAssetInputError("文件扩展名与图片实际格式不一致。")
    return cleaned[:180]


class ArtAssetApplication:
    """Application seam for local art asset upload, review and selection."""

    def __init__(self, database_path: str | Path, canon: CanonReadApplication) -> None:
        self.database_path = Path(database_path)
        self._canon = canon

    def list_characters(self) -> ArtAssetCharactersResponseDTO:
        canon_characters = self._canon.list(entity_type="character", limit=100).entities
        with PersistenceUnitOfWork(self.database_path) as unit:
            draft_summaries = unit.characters.list_summaries()
            repository = ArtAssetRepository(unit.connection)
            refs = [("canon", item.entity_id) for item in canon_characters]
            refs.extend(("draft", item.character_id) for item in draft_summaries)
            activity = repository.character_activity(refs)

        characters: list[ArtAssetCharacterDTO] = []
        for item in canon_characters:
            summary = activity.get(("canon", item.entity_id), {})
            portrait_id = summary.get("current_portrait_version_id")
            characters.append(
                ArtAssetCharacterDTO(
                    character_id=item.entity_id,
                    character_kind="canon",
                    display_name=item.name,
                    summary=item.summary,
                    current_portrait_version_id=portrait_id,
                    current_portrait_image_url=(
                        _image_url(portrait_id) if portrait_id is not None else None
                    ),
                    pending_count=int(summary.get("pending_count", 0)),
                )
            )
        for item in draft_summaries:
            summary = activity.get(("draft", item.character_id), {})
            portrait_id = summary.get("current_portrait_version_id")
            display_name = item.display_name or "未命名角色草稿"
            characters.append(
                ArtAssetCharacterDTO(
                    character_id=item.character_id,
                    character_kind="draft",
                    display_name=display_name,
                    summary="Studio 中保存的角色草稿",
                    current_portrait_version_id=portrait_id,
                    current_portrait_image_url=(
                        _image_url(portrait_id) if portrait_id is not None else None
                    ),
                    pending_count=int(summary.get("pending_count", 0)),
                )
            )

        characters.sort(key=lambda item: (item.character_kind != "canon", item.display_name.casefold()))
        return ArtAssetCharactersResponseDTO(
            schema_version="web-art-asset-characters/0.1",
            characters=characters,
            total=len(characters),
            pending_count=sum(item.pending_count for item in characters),
            asset_types=_asset_type_dtos(),
        )

    def list_assets(
        self,
        character_kind: ArtAssetCharacterKind,
        character_id: str,
        asset_type: str | None = None,
    ) -> ArtAssetListResponseDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            self._require_character(character_kind, character_id, unit)
            records = ArtAssetRepository(unit.connection).list_assets(
                character_kind, character_id
            )
        if asset_type:
            records = [record for record in records if record["asset_type"] == asset_type]
        assets = [_series_dto(record) for record in records]
        return ArtAssetListResponseDTO(
            schema_version="web-art-asset-list/0.1",
            character_id=character_id,
            character_kind=character_kind,
            assets=assets,
            pending_count=sum(
                1
                for asset in assets
                for version in asset.versions
                if version.status == "pending"
            ),
            asset_types=_asset_type_dtos(),
        )

    def create_asset(
        self,
        *,
        character_kind: ArtAssetCharacterKind,
        character_id: str,
        asset_name: str | None,
        asset_type: str,
        source: str | None,
        author_or_model: str | None,
        prompt: str | None,
        design_notes: str | None,
        image: ValidatedArtAssetImage,
    ) -> ArtAssetListResponseDTO:
        self._require_asset_type(asset_type)
        with PersistenceUnitOfWork(
            self.database_path, transaction_mode="IMMEDIATE"
        ) as unit:
            display_name = self._require_character(character_kind, character_id, unit)
            normalized_name = (asset_name or "").strip() or (
                f"{display_name} · {_ASSET_TYPE_LABELS[asset_type]}"
            )
            self._validate_text(normalized_name, "资产名称", 160, required=True)
            ArtAssetRepository(unit.connection).create_series(
                character_kind=character_kind,
                character_id=character_id,
                asset_type=asset_type,
                asset_name=normalized_name,
                source=_optional_text(source, "创作来源", 200),
                author_or_model=_optional_text(author_or_model, "作者或模型", 200),
                prompt=_optional_text(prompt, "绘图提示词", 12000),
                design_notes=_optional_text(design_notes, "设计备注", 4000) or "",
                **_image_values(image),
            )
        return self.list_assets(character_kind, character_id)

    def add_version(
        self,
        asset_id: str,
        *,
        source: str | None,
        author_or_model: str | None,
        prompt: str | None,
        design_notes: str | None,
        image: ValidatedArtAssetImage,
    ) -> ArtAssetListResponseDTO:
        with PersistenceUnitOfWork(
            self.database_path, transaction_mode="IMMEDIATE"
        ) as unit:
            repository = ArtAssetRepository(unit.connection)
            series = repository.get_series(asset_id)
            if series is None:
                raise _not_found("找不到要追加版本的美术资产。")
            character_kind = str(series["character_kind"])
            character_id = str(series["character_id"])
            self._require_character(character_kind, character_id, unit)
            repository.add_version(
                asset_id,
                source=_optional_text(source, "创作来源", 200),
                author_or_model=_optional_text(author_or_model, "作者或模型", 200),
                prompt=_optional_text(prompt, "绘图提示词", 12000),
                design_notes=_optional_text(design_notes, "设计备注", 4000) or "",
                **_image_values(image),
            )
        return self.list_assets(character_kind, character_id)

    def review_version(
        self,
        version_id: str,
        *,
        status: ArtAssetStatus,
        review_notes: str | None,
        set_as_main: bool,
    ) -> ArtAssetListResponseDTO:
        if set_as_main and status != "adopted":
            raise _invalid("设为正式立绘时，审核状态必须是“采用”。")
        with PersistenceUnitOfWork(
            self.database_path, transaction_mode="IMMEDIATE"
        ) as unit:
            repository = ArtAssetRepository(unit.connection)
            version = repository.get_version(version_id)
            character_kind = str(version["character_kind"])
            character_id = str(version["character_id"])
            repository.review_version(
                version_id,
                status=status,
                review_notes=_optional_text(review_notes, "修改意见", 2000),
                set_as_main=set_as_main,
            )
        return self.list_assets(character_kind, character_id)

    def update_notes(
        self,
        version_id: str,
        *,
        design_notes: str,
        review_notes: str,
    ) -> ArtAssetListResponseDTO:
        self._validate_text(design_notes, "设计备注", 4000)
        self._validate_text(review_notes, "审核意见", 2000)
        with PersistenceUnitOfWork(
            self.database_path, transaction_mode="IMMEDIATE"
        ) as unit:
            repository = ArtAssetRepository(unit.connection)
            version = repository.get_version(version_id)
            character_kind = str(version["character_kind"])
            character_id = str(version["character_id"])
            repository.update_notes(
                version_id,
                design_notes=design_notes.strip(),
                review_notes=review_notes.strip(),
            )
        return self.list_assets(character_kind, character_id)

    def delete_version(self, version_id: str) -> None:
        with PersistenceUnitOfWork(
            self.database_path, transaction_mode="IMMEDIATE"
        ) as unit:
            ArtAssetRepository(unit.connection).delete_version(version_id)

    def get_image(self, version_id: str) -> dict[str, Any]:
        with PersistenceUnitOfWork(self.database_path) as unit:
            return ArtAssetRepository(unit.connection).get_image(version_id)

    def _require_character(
        self,
        character_kind: ArtAssetCharacterKind,
        character_id: str,
        unit: PersistenceUnitOfWork,
    ) -> str:
        if not character_id.strip():
            raise _invalid("请选择要关联的角色。")
        if character_kind == "canon":
            try:
                detail = self._canon.get(character_id)
            except CanonEntityNotFoundError as error:
                raise _not_found("找不到这个正式角色。") from error
            if detail.entity_type != "character":
                raise _invalid("美术资产只能关联角色档案。")
            character = detail.sections.character
            return (character.display_name if character is not None else detail.name).strip()

        try:
            character = unit.characters.get_character(character_id)
        except CharacterNotFoundError as error:
            raise _not_found("找不到这个已保存的角色草稿。") from error
        name = character.current_revision.draft.name.strip()
        return name or "未命名角色草稿"

    @staticmethod
    def _require_asset_type(asset_type: str) -> None:
        if asset_type not in _ASSET_TYPE_LABELS:
            raise _invalid("请选择有效的美术资产类型。")

    @staticmethod
    def _validate_text(value: str, label: str, maximum: int, *, required: bool = False) -> None:
        if required and not value.strip():
            raise _invalid(f"{label}不能为空。")
        if len(value) > maximum:
            raise _invalid(f"{label}不能超过 {maximum} 个字符。")


def _image_values(image: ValidatedArtAssetImage) -> dict[str, Any]:
    return {
        "original_filename": image.original_filename,
        "mime_type": image.mime_type,
        "byte_size": image.byte_size,
        "width": image.width,
        "height": image.height,
        "content_sha256": image.content_sha256,
        "image_bytes": image.content,
    }


def _optional_text(value: str | None, label: str, maximum: int) -> str | None:
    if value is None or not value.strip():
        return None
    result = value.strip()
    if len(result) > maximum:
        raise _invalid(f"{label}不能超过 {maximum} 个字符。")
    return result


def _series_dto(record: dict[str, Any]) -> ArtAssetSeriesDTO:
    asset_id = str(record["asset_id"])
    return ArtAssetSeriesDTO(
        asset_id=asset_id,
        character_id=str(record["character_id"]),
        character_kind=record["character_kind"],
        asset_type=str(record["asset_type"]),
        asset_name=str(record["asset_name"]),
        created_at=str(record["created_at"]),
        updated_at=str(record["updated_at"]),
        versions=[
            ArtAssetVersionDTO(
                version_id=str(version["version_id"]),
                version_number=int(version["version_number"]),
                status=version["status"],
                source=version["source"],
                author_or_model=version["author_or_model"],
                prompt=version["prompt"],
                design_notes=str(version["design_notes"]),
                review_notes=str(version["review_notes"]),
                original_filename=str(version["original_filename"]),
                mime_type=str(version["mime_type"]),
                byte_size=int(version["byte_size"]),
                width=int(version["width"]),
                height=int(version["height"]),
                content_sha256=str(version["content_sha256"]),
                created_at=str(version["created_at"]),
                updated_at=str(version["updated_at"]),
                is_current_portrait=bool(version["is_current_portrait"]),
                image_url=_image_url(str(version["version_id"])),
            )
            for version in record["versions"]
        ],
    )


def _asset_type_dtos() -> list[ArtAssetTypeDTO]:
    return [ArtAssetTypeDTO(id=asset_id, label=label) for asset_id, label in ART_ASSET_TYPES]


def _image_url(version_id: str | None) -> str:
    if version_id is None:
        return ""
    return f"/api/art-assets/versions/{version_id}/image"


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


__all__ = [
    "ART_ASSET_TYPES",
    "MAX_ART_ASSET_BYTES",
    "ArtAssetApplication",
    "ArtAssetInputError",
    "ValidatedArtAssetImage",
    "inspect_art_asset_image",
]
