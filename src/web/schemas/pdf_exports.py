"""Read-only request contract for character and combat PDF exports."""

from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from .common import WebModel

PDFSourceKind = Literal["CANON", "DRAFT", "AUTHORING_DRAFT"]


class PDFExportRequestDTO(WebModel):
    """Select stable role data and independently version character and combat."""

    model_config = ConfigDict(extra="forbid")

    character_id: str = Field(min_length=1, max_length=160)
    include_character: bool = False
    include_combat: bool = False
    character_source: Literal["CANON", "DRAFT"] | None = None
    character_draft_id: str | None = Field(default=None, max_length=200)
    combat_source: PDFSourceKind | None = None
    combat_draft_id: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_selection(self) -> "PDFExportRequestDTO":
        if not self.include_character and not self.include_combat:
            raise ValueError("至少选择人物设定或战斗技能。")
        self._validate_source("人物设定", self.include_character, self.character_source, self.character_draft_id)
        self._validate_source("战斗技能", self.include_combat, self.combat_source, self.combat_draft_id)
        return self

    @staticmethod
    def _validate_source(
        label: str,
        included: bool,
        source: PDFSourceKind | None,
        draft_id: str | None,
    ) -> None:
        if included and source is None:
            raise ValueError(f"已选择{label}时必须选择来源版本。")
        if not included and (source is not None or draft_id is not None):
            raise ValueError(f"未选择{label}时不能提交来源版本。")
        if source in {"DRAFT", "AUTHORING_DRAFT"} and not draft_id:
            raise ValueError(f"{label}选择草稿时必须指定草稿 ID。")
        if source == "CANON" and draft_id is not None:
            raise ValueError(f"{label}选择正式 Canon 时不能指定草稿 ID。")


__all__ = ["PDFExportRequestDTO", "PDFSourceKind"]
