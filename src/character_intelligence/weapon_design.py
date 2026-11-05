"""Shared, free-form signature-weapon data for character drafts and Canon."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

WEAPON_DESIGN_CONTENT_FIELDS = (
    "name",
    "form",
    "category",
    "operation",
    "combat_expression",
    "special_properties",
    "character_connection",
    "limitations",
)

_CONTENT_PROPERTIES = {
    field: {"type": "string", "minLength": 1}
    for field in WEAPON_DESIGN_CONTENT_FIELDS
}

WEAPON_DESIGN_CONTENT_JSON_SCHEMA: Mapping[str, Any] = MappingProxyType(
    {
        "type": "object",
        "additionalProperties": False,
        "properties": dict(_CONTENT_PROPERTIES),
        "required": list(WEAPON_DESIGN_CONTENT_FIELDS),
    }
)

WEAPON_DESIGN_DRAFT_JSON_SCHEMA: Mapping[str, Any] = MappingProxyType(
    {
        "anyOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    **_CONTENT_PROPERTIES,
                    "design_status": {"type": "string", "const": "UNREVIEWED"},
                },
                "required": [*WEAPON_DESIGN_CONTENT_FIELDS, "design_status"],
            },
            {"type": "null"},
        ]
    }
)

WEAPON_DESIGN_PROPOSAL_JSON_SCHEMA: Mapping[str, Any] = MappingProxyType(
    {
        "anyOf": [
            dict(WEAPON_DESIGN_CONTENT_JSON_SCHEMA),
            {"type": "null"},
        ]
    }
)


class WeaponDesignStatus(str, Enum):
    """A draft suggestion is never allowed to claim formal Canon approval."""

    UNREVIEWED = "UNREVIEWED"
    CONFIRMED = "CONFIRMED"


@dataclass(frozen=True)
class CharacterWeaponDesign:
    """A character-bound signature combat medium, not an equipable weapon class."""

    name: str
    form: str
    category: str
    operation: str
    combat_expression: str
    special_properties: str
    character_connection: str
    limitations: str
    design_status: WeaponDesignStatus = WeaponDesignStatus.UNREVIEWED

    def __post_init__(self) -> None:
        for field in WEAPON_DESIGN_CONTENT_FIELDS:
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"weapon_design.{field} must contain text")
            object.__setattr__(self, field, value.strip())
        status = self.design_status
        if isinstance(status, str):
            try:
                status = WeaponDesignStatus(status)
            except ValueError as error:
                raise ValueError("weapon_design.design_status is unsupported") from error
            object.__setattr__(self, "design_status", status)
        if not isinstance(status, WeaponDesignStatus):
            raise TypeError("weapon_design.design_status must be a WeaponDesignStatus")

    @classmethod
    def from_provider_mapping(cls, value: Mapping[str, Any]) -> CharacterWeaponDesign:
        """Materialize a provider candidate; approval status always stays unreviewed."""
        if not isinstance(value, Mapping) or set(value) != set(WEAPON_DESIGN_CONTENT_FIELDS):
            raise ValueError("provider weapon_design must contain only the eight design fields")
        return cls(**{field: value[field] for field in WEAPON_DESIGN_CONTENT_FIELDS})

    @classmethod
    def from_draft_mapping(cls, value: Mapping[str, Any]) -> CharacterWeaponDesign:
        """Load a persisted draft while accepting old drafts without a status field."""
        allowed = {*WEAPON_DESIGN_CONTENT_FIELDS, "design_status"}
        if not isinstance(value, Mapping) or set(value) - allowed:
            raise ValueError("draft weapon_design has unsupported fields")
        missing = set(WEAPON_DESIGN_CONTENT_FIELDS) - set(value)
        if missing:
            raise ValueError("draft weapon_design is missing required fields")
        status = value.get("design_status", WeaponDesignStatus.UNREVIEWED)
        return cls(
            **{field: value[field] for field in WEAPON_DESIGN_CONTENT_FIELDS},
            design_status=status,
        )

    @classmethod
    def from_canon_mapping(cls, value: Mapping[str, Any]) -> CharacterWeaponDesign:
        """Load a formal record only when its status explicitly confirms Canon."""
        design = cls.from_draft_mapping(value)
        if design.design_status is not WeaponDesignStatus.CONFIRMED:
            raise ValueError("formal Canon weapon_design must be CONFIRMED")
        return design

    @classmethod
    def from_edit_mapping(cls, value: Mapping[str, Any]) -> CharacterWeaponDesign:
        """Load an allowlisted draft patch whose status is assigned by the server."""
        return cls.from_provider_mapping(value)

    def content_dict(self) -> dict[str, str]:
        return {field: getattr(self, field) for field in WEAPON_DESIGN_CONTENT_FIELDS}

    def to_dict(self) -> dict[str, str]:
        return {
            **self.content_dict(),
            "design_status": self.design_status.value,
        }


__all__ = [
    "CharacterWeaponDesign",
    "WEAPON_DESIGN_CONTENT_FIELDS",
    "WEAPON_DESIGN_CONTENT_JSON_SCHEMA",
    "WEAPON_DESIGN_DRAFT_JSON_SCHEMA",
    "WEAPON_DESIGN_PROPOSAL_JSON_SCHEMA",
    "WeaponDesignStatus",
]
