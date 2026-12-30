"""Validate and merge model-extracted intent against runtime Canon and bounded enums."""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from combat_semantics import CANONICAL_COMBAT_ROLES, CombatRoleProfile

from .schema import CharacterDesignIntent, ExplicitGenderRequirement

SEMANTIC_INTENT_JSON_SCHEMA: Mapping[str, Any] = MappingProxyType(
    {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "requested_affiliation_id": {"type": ["string", "null"]},
            "requested_sub_unit": {"type": ["string", "null"]},
            "playable": {"type": ["boolean", "null"]},
            "rarity": {"type": ["string", "null"], "enum": ["A", "S", None]},
            "legal_age_status": {
                "type": "string",
                "enum": ["adult", "minor", "unknown"],
            },
            "gender_requirement": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {
                    "required_value": {"type": ["string", "null"]},
                    "forbidden_values": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                    },
                    "remain_unspecified": {"type": "boolean"},
                },
            },
            "combat_role_profile": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {
                    "primary_role": {"type": ["string", "null"]},
                    "secondary_roles": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                    },
                },
            },
            "forbidden_patterns": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
            },
        },
    }
)


@dataclass(frozen=True)
class SemanticIntentResolution:
    """Validated semantic values and content-free rejection diagnostics."""

    affiliation_id: str | None
    sub_unit: str | None
    playable: bool | None
    rarity: str | None
    legal_age_status: str
    gender_requirement: Mapping[str, Any] | None
    combat_role_profile: CombatRoleProfile | None
    forbidden_patterns: tuple[str, ...]
    diagnostics: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_affiliation_id": self.affiliation_id,
            "requested_sub_unit": self.sub_unit,
            "playable": self.playable,
            "rarity": self.rarity,
            "legal_age_status": self.legal_age_status,
            "gender_requirement": (
                dict(self.gender_requirement)
                if self.gender_requirement is not None
                else None
            ),
            "combat_role_profile": (
                self.combat_role_profile.to_dict()
                if self.combat_role_profile is not None
                else None
            ),
            "forbidden_patterns": list(self.forbidden_patterns),
            "diagnostics": list(self.diagnostics),
        }


def _normalize_gender_token(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return "__INVALID__"
    compact = "".join(unicodedata.normalize("NFKC", value).casefold().split())
    mapping = {
        "female": "female",
        "woman": "female",
        "girl": "female",
        "女": "female",
        "女性": "female",
        "女人": "female",
        "女生": "female",
        "unspecified": "unspecified",
        "unknown": "unspecified",
        "undetermined": "unspecified",
        "未指定": "unspecified",
        "未定": "unspecified",
        "未知": "unspecified",
        "male": "male",
        "man": "male",
        "boy": "male",
        "男": "male",
        "男性": "male",
        "男人": "male",
        "男生": "male",
    }
    return mapping.get(compact, "__INVALID__")


def _normalize_rarity(value: object) -> tuple[str | None, bool]:
    if value is None:
        return None, True
    if not isinstance(value, str):
        return None, False
    cleaned = unicodedata.normalize("NFKC", value).strip().upper()
    if cleaned in ("A", "S"):
        return cleaned, True
    return None, False


def _normalize_combat_role(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return "__INVALID__"
    cleaned = unicodedata.normalize("NFKC", value).strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "main_dps": "main_dps",
        "maindps": "main_dps",
        "primary_dps": "main_dps",
        "主c": "main_dps",
        "前台主c": "main_dps",
        "sub_dps": "sub_dps",
        "subdps": "sub_dps",
        "副c": "sub_dps",
        "support": "support",
        "辅助": "support",
        "defense": "defense",
        "tank": "defense",
        "defender": "defense",
        "control": "control",
        "控制": "control",
        "dps": "dps",
    }
    normalized = aliases.get(cleaned, cleaned)
    if normalized in CANONICAL_COMBAT_ROLES:
        return normalized
    return "__INVALID__"


def build_organization_directory(factions: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Build a compact, world-agnostic organization directory from runtime Canon."""

    directory: list[dict[str, Any]] = []
    for faction_id in sorted(factions):
        record = factions[faction_id]
        if not isinstance(record, Mapping):
            continue
        entry: dict[str, Any] = {"faction_id": str(faction_id)}
        for key in ("name", "short_name"):
            raw = record.get(key)
            if isinstance(raw, str) and raw.strip():
                entry[key] = raw.strip()
        aliases = record.get("aliases")
        if isinstance(aliases, Sequence) and not isinstance(aliases, (str, bytes)):
            clean_aliases = [item.strip() for item in aliases if isinstance(item, str) and item.strip()]
            if clean_aliases:
                entry["aliases"] = clean_aliases
        sub_units: list[str] = []
        internal = record.get("internal_structure")
        sources = []
        if isinstance(internal, Mapping):
            for key in ("direct_units", "internal_systems", "business_units", "divisions"):
                sources.append(internal.get(key))
        for key in ("direct_units", "internal_systems", "business_units", "divisions"):
            sources.append(record.get(key))
        for source in sources:
            if not isinstance(source, Sequence) or isinstance(source, (str, bytes)):
                continue
            for unit in source:
                if not isinstance(unit, Mapping):
                    continue
                for name_key in ("name", "short_name"):
                    uname = unit.get(name_key)
                    if isinstance(uname, str) and uname.strip() and uname.strip() not in sub_units:
                        sub_units.append(uname.strip())
                for nested_key in ("teams", "mobile_teams", "departments", "support_departments"):
                    nested = unit.get(nested_key)
                    if not isinstance(nested, Sequence) or isinstance(nested, (str, bytes)):
                        continue
                    for child in nested:
                        if isinstance(child, Mapping):
                            cname = child.get("name")
                            if isinstance(cname, str) and cname.strip() and cname.strip() not in sub_units:
                                sub_units.append(cname.strip())
        if sub_units:
            entry["sub_units"] = sub_units[:20]
        directory.append(entry)
    return directory


def validate_semantic_intent(
    payload: Mapping[str, Any], factions: Mapping[str, Any]
) -> SemanticIntentResolution:
    """Reject invented Canon IDs and invalid model values without guessing intent."""

    if not isinstance(payload, Mapping):
        raise TypeError("semantic intent must be an object")
    errors: list[str] = []
    affiliation = payload.get("requested_affiliation_id")
    if isinstance(affiliation, str):
        affiliation = affiliation.strip() or None
    if affiliation is not None and (not isinstance(affiliation, str) or affiliation not in factions):
        errors.append("INVALID_AFFILIATION_ID")
        affiliation = None
    sub_unit = payload.get("requested_sub_unit")
    if sub_unit is not None and (not isinstance(sub_unit, str) or not sub_unit.strip()):
        errors.append("INVALID_SUB_UNIT")
        sub_unit = None
    playable = payload.get("playable")
    if playable is not None and not isinstance(playable, bool):
        errors.append("INVALID_PLAYABLE")
        playable = None
    rarity, rarity_ok = _normalize_rarity(payload.get("rarity"))
    if not rarity_ok:
        errors.append("INVALID_RARITY")
    age = payload.get("legal_age_status", "unknown")
    if age is None:
        age = "unknown"
    if age not in ("adult", "minor", "unknown"):
        errors.append("INVALID_AGE_STATUS")
        age = "unknown"
    gender = payload.get("gender_requirement")
    normalized_gender: dict[str, Any] | None = None
    if gender is not None:
        if isinstance(gender, str):
            gender_token = _normalize_gender_token(gender)
            if gender_token in ("female", "male"):
                normalized_gender = {
                    "required_value": gender_token,
                    "forbidden_values": [],
                    "remain_unspecified": False,
                }
            elif gender_token == "unspecified":
                normalized_gender = {
                    "required_value": None,
                    "forbidden_values": [],
                    "remain_unspecified": True,
                }
            elif gender.strip():
                errors.append("INVALID_GENDER_REQUIREMENT")
        elif not isinstance(gender, Mapping):
            errors.append("INVALID_GENDER_REQUIREMENT")
        else:
            required = _normalize_gender_token(gender.get("required_value"))
            raw_forbidden = gender.get("forbidden_values")
            if raw_forbidden is None:
                raw_forbidden = []
            unspecified = gender.get("remain_unspecified")
            if unspecified is None:
                unspecified = False
            if (
                required == "__INVALID__"
                or not isinstance(raw_forbidden, list)
                or not isinstance(unspecified, bool)
            ):
                errors.append("INVALID_GENDER_REQUIREMENT")
            else:
                forbidden_tokens = [_normalize_gender_token(item) for item in raw_forbidden]
                if (
                    any(token in (None, "__INVALID__") for token in forbidden_tokens)
                    or (unspecified and (required is not None or forbidden_tokens))
                    or (required is not None and required in forbidden_tokens)
                ):
                    errors.append("INVALID_GENDER_REQUIREMENT")
                elif required is not None or forbidden_tokens or unspecified:
                    normalized_gender = {
                        "required_value": required,
                        "forbidden_values": [token for token in forbidden_tokens if token is not None],
                        "remain_unspecified": unspecified,
                    }
    raw_profile = payload.get("combat_role_profile")
    profile: CombatRoleProfile | None = None
    if raw_profile is not None:
        if not isinstance(raw_profile, Mapping):
            errors.append("INVALID_COMBAT_ROLE_PROFILE")
        else:
            primary_role = _normalize_combat_role(raw_profile.get("primary_role"))
            raw_secondary = raw_profile.get("secondary_roles", [])
            if primary_role == "__INVALID__" or not isinstance(raw_secondary, list):
                errors.append("INVALID_COMBAT_ROLE_PROFILE")
            else:
                secondary_roles = [_normalize_combat_role(item) for item in raw_secondary]
                if any(item in (None, "__INVALID__") for item in secondary_roles):
                    errors.append("INVALID_COMBAT_ROLE_PROFILE")
                else:
                    clean_secondary = tuple(
                        item
                        for item in secondary_roles
                        if item is not None and item != primary_role
                    )
                    try:
                        candidate_profile = CombatRoleProfile(
                            primary_role=primary_role,  # type: ignore[arg-type]
                            secondary_roles=clean_secondary,  # type: ignore[arg-type]
                        )
                        if not candidate_profile.is_unspecified:
                            profile = candidate_profile
                    except (TypeError, ValueError):
                        errors.append("INVALID_COMBAT_ROLE_PROFILE")
    raw_forbidden_patterns = payload.get("forbidden_patterns", [])
    if raw_forbidden_patterns is None:
        raw_forbidden_patterns = []
    if not isinstance(raw_forbidden_patterns, list) or any(
        not isinstance(item, str) or not item.strip() for item in raw_forbidden_patterns
    ):
        errors.append("INVALID_FORBIDDEN_PATTERNS")
        forbidden_patterns: tuple[str, ...] = ()
    else:
        forbidden_patterns = tuple(dict.fromkeys(item.strip() for item in raw_forbidden_patterns))
    return SemanticIntentResolution(
        affiliation_id=affiliation,
        sub_unit=sub_unit.strip() if sub_unit else None,
        playable=playable,
        rarity=rarity,
        legal_age_status=age,
        gender_requirement=normalized_gender,
        combat_role_profile=profile,
        forbidden_patterns=forbidden_patterns,
        diagnostics=tuple(errors),
    )


def merge_semantic_intent(
    base_intent: CharacterDesignIntent,
    resolution: SemanticIntentResolution,
    *,
    explicit_combat_role_profile: CombatRoleProfile | None = None,
) -> CharacterDesignIntent:
    """Merge validated semantic intent with deterministic precedence.

    Precedence:
    1. Explicit structured request inputs (for example UI combat_role_profile)
    2. Validated model-extracted semantic resolution
    3. Deterministic parser fallback already present on ``base_intent``
    """

    affiliation_id = resolution.affiliation_id or base_intent.requested_affiliation_id
    sub_unit = resolution.sub_unit or base_intent.requested_sub_unit
    playable = resolution.playable if resolution.playable is not None else base_intent.playable
    rarity_tier = resolution.rarity or base_intent.rarity_tier
    legal_age_status = (
        resolution.legal_age_status
        if resolution.legal_age_status in ("adult", "minor")
        else base_intent.legal_age_status
    )

    gender_requirement = base_intent.gender_requirement
    if resolution.gender_requirement is not None:
        try:
            gender_requirement = ExplicitGenderRequirement.from_mapping(resolution.gender_requirement)
        except (TypeError, ValueError):
            pass

    combat_role_profile = base_intent.combat_role_profile
    if explicit_combat_role_profile is not None and not explicit_combat_role_profile.is_unspecified:
        combat_role_profile = explicit_combat_role_profile
    elif (
        (combat_role_profile is None or combat_role_profile.is_unspecified)
        and resolution.combat_role_profile is not None
        and not resolution.combat_role_profile.is_unspecified
    ):
        combat_role_profile = resolution.combat_role_profile

    forbidden_patterns = tuple(
        dict.fromkeys((*base_intent.forbidden_patterns, *resolution.forbidden_patterns))
    )

    return replace(
        base_intent,
        requested_affiliation_id=affiliation_id,
        requested_sub_unit=sub_unit,
        playable=playable,
        rarity_tier=rarity_tier,
        legal_age_status=legal_age_status,
        gender_requirement=gender_requirement,
        combat_role_profile=combat_role_profile,
        forbidden_patterns=forbidden_patterns,
    )
