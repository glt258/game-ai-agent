"""Explicit, allowlisted updates to an existing Character Canon record."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml
from yaml.nodes import MappingNode, ScalarNode

from agents.canon_checker import CanonChecker, CanonCheckStatus
from agents.character_generation import CharacterDraft
from character_intelligence.weapon_design import (
    WEAPON_DESIGN_CONTENT_FIELDS,
    CharacterWeaponDesign,
)

from ..errors import WebApplicationError
from ..schemas.canon import CanonEntityDetailDTO
from .canon import CanonEntityNotFoundError, CanonReadApplication, canon_record_fingerprint
from .canon_storage import (
    CanonResourceWriteConflictError,
    atomic_write_canon_resource,
)

CHARACTER_CANON_EDIT_FIELDS: dict[str, str] = {
    "name.display_name": "text",
    "basic_profile.legal_age_status": "legal_age_status",
    "basic_profile.gender": "nullable_text",
    "basic_profile.occupation": "text",
    "basic_profile.workplace_or_school": "nullable_text",
    "identity.roles": "string_list",
    "identity.responsibilities": "string_list",
    "identity.faction_id": "nullable_text",
    "character_hook.first_impression": "text",
    "character_hook.memorable_contrast": "text",
    "personality.surface_traits": "string_list",
    "personality.underlying_traits": "string_list",
    "personality.values": "string_list",
    "personality.contradictions": "string_list",
    "personality.dislikes": "string_list",
    "personality.habits": "string_list",
    "life.current_concerns": "string_list",
    "life.routine": "string_list",
    "life.hobbies": "string_list",
    "life.social_connections": "social_connections",
    "narrative.core_theme": "text",
    "narrative.personal_conflict": "text",
    "narrative.story_entry_points": "string_list",
    "narrative.growth_direction": "text",
    "ability.rule": "nullable_text",
    "ability.status": "ability_status",
    "ability.trigger": "nullable_text",
    "ability.limitation": "nullable_text",
    "ability.everyday_uses": "string_list",
    "ability.professional_uses": "string_list",
    "ability.risks": "string_list",
    "weapon_design": "weapon_design",
    "gameplay.playable": "boolean",
    "gameplay.rarity": "rarity",
    "gameplay.release_status": "release_status",
    "agent_profile.speech_style": "text",
    "agent_profile.knowledge_style": "text",
    "agent_profile.communication_habits": "string_list",
    "agent_profile.default_information_behavior": "text",
    "social_identity.public_reputation": "nullable_text",
    "social_identity.professional_reputation": "nullable_text",
}

_DRAFT_FIELD_FOR_CANON_PATH: dict[str, tuple[str, ...]] = {
    "basic_profile.occupation": ("occupation",),
    "basic_profile.workplace_or_school": ("background",),
    "identity.roles": ("social_role",),
    "identity.responsibilities": ("social_role",),
    "identity.faction_id": ("faction_id",),
    "character_hook.first_impression": ("design_pitch",),
    "character_hook.memorable_contrast": ("design_pitch",),
    "personality.surface_traits": ("personality",),
    "personality.underlying_traits": ("personality",),
    "personality.values": ("personality",),
    "personality.contradictions": ("personality",),
    "personality.dislikes": ("personality",),
    "personality.habits": ("personality",),
    "life.current_concerns": ("background",),
    "life.routine": ("background",),
    "life.hobbies": ("background",),
    "narrative.core_theme": ("background",),
    "narrative.personal_conflict": ("background",),
    "narrative.story_entry_points": ("story_hook",),
    "narrative.growth_direction": ("background",),
    "ability.rule": ("ability_concept",),
    "ability.status": ("ability_concept",),
    "ability.trigger": ("ability_concept",),
    "ability.limitation": ("ability_concept",),
    "ability.everyday_uses": ("ability_concept",),
    "ability.professional_uses": ("ability_concept",),
    "ability.risks": ("ability_concept",),
    "weapon_design": ("weapon_design",),
    "agent_profile.speech_style": ("knowledge_scope",),
    "agent_profile.knowledge_style": ("knowledge_scope",),
    "agent_profile.communication_habits": ("knowledge_scope",),
    "agent_profile.default_information_behavior": ("knowledge_scope",),
    "social_identity.public_reputation": ("background",),
    "social_identity.professional_reputation": ("background",),
}

_GROUNDING_FIELDS = frozenset(
    {
        "occupation",
        "social_role",
        "design_pitch",
        "personality",
        "background",
        "story_hook",
        "ability_concept",
        "knowledge_scope",
        "weapon_design",
    }
)
_REGISTRY_PATH = Path("characters") / "characters.yaml"
_MISSING = object()


@dataclass(frozen=True)
class CanonCharacterUpdateResult:
    """Verified result from updating one stable Canon character identity."""

    detail: CanonEntityDetailDTO
    source_fingerprint_before: str
    updated_fields: tuple[str, ...]
    validation_status: str


def validate_character_canon_patch(changes: Mapping[str, Any]) -> None:
    """Reject patch paths and values outside the existing profile contract."""

    if not isinstance(changes, Mapping):
        raise ValueError("Canon field changes must be an object.")
    for field_path, value in changes.items():
        kind = CHARACTER_CANON_EDIT_FIELDS.get(field_path)
        if kind is None:
            raise ValueError(f"Field {field_path!r} is not editable in this draft.")
        if kind == "text" and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"Field {field_path!r} must contain text.")
        if kind == "nullable_text" and value is not None and not isinstance(value, str):
            raise ValueError(f"Field {field_path!r} must contain text or null.")
        if kind == "boolean" and not isinstance(value, bool):
            raise ValueError(f"Field {field_path!r} must contain a boolean.")
        if kind == "string_list" and (
            not isinstance(value, list)
            or any(not isinstance(item, str) or not item.strip() for item in value)
        ):
            raise ValueError(f"Field {field_path!r} must contain a list of text values.")
        if kind == "rarity" and value not in {None, "A", "S"}:
            raise ValueError(f"Field {field_path!r} must be A, S, or null.")
        if kind == "legal_age_status" and value not in {"minor", "adult", "unknown"}:
            raise ValueError(f"Field {field_path!r} has an unsupported age status.")
        if kind == "ability_status" and value not in {
            "none",
            "minor",
            "stable",
            "trained",
            "high_risk_certified",
            "special_case",
        }:
            raise ValueError(f"Field {field_path!r} has an unsupported ability status.")
        if kind == "release_status" and value not in {
            "launch",
            "planned",
            "unreleased",
            "npc_only",
        }:
            raise ValueError(f"Field {field_path!r} has an unsupported release status.")
        if kind == "social_connections":
            if not isinstance(value, list):
                raise ValueError(f"Field {field_path!r} must contain a list.")
            for item in value:
                if (
                    not isinstance(item, dict)
                    or set(item) - {"type", "target_character_id", "description"}
                    or not isinstance(item.get("type"), str)
                    or not item["type"].strip()
                    or not isinstance(item.get("description"), str)
                    or not isinstance(item.get("target_character_id"), (str, type(None)))
                    or (
                        isinstance(item.get("target_character_id"), str)
                        and not item["target_character_id"].strip()
                    )
                ):
                    raise ValueError(f"Field {field_path!r} contains an invalid relationship entry.")
        if kind == "weapon_design":
            try:
                CharacterWeaponDesign.from_edit_mapping(value)
            except (TypeError, ValueError):
                raise ValueError(
                    "Field 'weapon_design' must contain all eight editable weapon design fields."
                ) from None


class CanonCharacterUpdateApplication:
    """Write a human-approved allowlist patch into the existing Canon Registry."""

    def __init__(
        self,
        data_root: Path | None,
        canon_service: CanonReadApplication,
        checker: CanonChecker,
    ) -> None:
        self._root = data_root.resolve() if data_root is not None else None
        self.canon_service = canon_service
        self.checker = checker

    @property
    def write_enabled(self) -> bool:
        return self._root is not None

    def read_current(self, character_id: str) -> CanonEntityDetailDTO:
        path = self._registry_path()
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise _write_error(
                "CANON_READ_FAILED",
                "The current Canon character could not be read.",
                503,
            ) from error
        _document, record = self._load_record(raw, character_id)
        self._refresh_resolver_records(character_id, record)
        try:
            return self.canon_service.get(character_id)
        except CanonEntityNotFoundError as error:
            raise _write_error(
                "CANON_ENTITY_NOT_FOUND",
                "The selected Canon character no longer exists.",
                404,
            ) from error

    def preview(
        self,
        character_id: str,
        *,
        expected_source_fingerprint: str,
        changes: Mapping[str, Any],
        draft_id: str,
    ) -> CanonCharacterUpdateResult:
        return self._prepare(
            character_id,
            expected_source_fingerprint=expected_source_fingerprint,
            changes=changes,
            draft_id=draft_id,
        )[0]

    def apply(
        self,
        character_id: str,
        *,
        expected_source_fingerprint: str,
        changes: Mapping[str, Any],
        draft_id: str,
    ) -> CanonCharacterUpdateResult:
        result, source_bytes, serialized = self._prepare(
            character_id,
            expected_source_fingerprint=expected_source_fingerprint,
            changes=changes,
            draft_id=draft_id,
        )
        if not result.updated_fields:
            return result
        path = self._registry_path()
        try:
            atomic_write_canon_resource(
                path,
                serialized.encode("utf-8"),
                expected_original=source_bytes,
            )
        except CanonResourceWriteConflictError as error:
            self.read_current(character_id)
            raise _write_error(
                "CANON_SOURCE_CHANGED",
                "The Canon Registry changed during this update. The draft remains saved; reload the character before retrying.",
                409,
            ) from error
        except OSError as error:
            raise _write_error(
                "CANON_WRITE_FAILED",
                "The Canon Registry could not be saved. The edit draft remains available.",
                500,
            ) from error

        try:
            updated_record = self._load_record(path.read_bytes(), character_id)[1]
            self._refresh_resolver_records(character_id, updated_record)
            updated_detail = self.canon_service.get(character_id)
        except (OSError, yaml.YAMLError, CanonEntityNotFoundError) as error:
            raise _write_error(
                "CANON_READBACK_FAILED",
                "The Canon write completed, but the updated character could not be read back. Reload the page before retrying.",
                500,
            ) from error

        if updated_detail.entity_id != character_id:
            raise _write_error(
                "CANON_READBACK_ID_MISMATCH",
                "The Canon readback did not return the original character ID.",
                500,
            )
        return CanonCharacterUpdateResult(
            detail=updated_detail,
            source_fingerprint_before=result.source_fingerprint_before,
            updated_fields=result.updated_fields,
            validation_status=result.validation_status,
        )

    def _prepare(
        self,
        character_id: str,
        *,
        expected_source_fingerprint: str,
        changes: Mapping[str, Any],
        draft_id: str,
    ) -> tuple[CanonCharacterUpdateResult, bytes, str]:
        validate_character_canon_patch(changes)
        if not changes:
            raise _write_error(
                "NO_CANON_FIELDS_TO_UPDATE",
                "Accept at least one Canon-mappable field before updating the character.",
                409,
            )
        path = self._registry_path()
        try:
            source_bytes = path.read_bytes()
        except OSError as error:
            raise _write_error(
                "CANON_READ_FAILED",
                "The current Canon character could not be read.",
                503,
            ) from error
        document, original_record = self._load_record(source_bytes, character_id)
        self._refresh_resolver_records(character_id, original_record)
        actual_fingerprint = canon_record_fingerprint(original_record)
        if actual_fingerprint != expected_source_fingerprint:
            raise _write_error(
                "CANON_SOURCE_CHANGED",
                "The Canon character changed after this draft was opened. Reload the character before updating it.",
                409,
                details={
                    "expected_source_fingerprint": expected_source_fingerprint,
                    "current_source_fingerprint": actual_fingerprint,
                },
            )

        updated_record = copy.deepcopy(original_record)
        updated_fields: list[str] = []
        for field_path, value in changes.items():
            before = _read_path(original_record, field_path)
            if field_path == "weapon_design":
                if isinstance(before, Mapping):
                    before_content = CharacterWeaponDesign.from_canon_mapping(before).content_dict()
                    if before_content == value:
                        continue
                value = {
                    **{field: value[field] for field in WEAPON_DESIGN_CONTENT_FIELDS},
                    "design_status": "CONFIRMED",
                }
            elif before == value:
                continue
            _write_path(updated_record, field_path, value)
            updated_fields.append(field_path)
        if not updated_fields:
            detail = self.canon_service.get(character_id)
            return (
                CanonCharacterUpdateResult(
                    detail=detail,
                    source_fingerprint_before=actual_fingerprint,
                    updated_fields=(),
                    validation_status="pass",
                ),
                source_bytes,
                source_bytes.decode("utf-8"),
            )

        changed_draft_fields = {
            field
            for canon_path in updated_fields
            for field in _DRAFT_FIELD_FOR_CANON_PATH.get(canon_path, ())
        }
        candidate = _character_draft_for_update(
            character_id,
            draft_id,
            updated_record,
            changed_draft_fields,
        )
        report = self.checker.check(
            candidate,
            existing_character_update_id=character_id,
            existing_character_update_fields=tuple(sorted(changed_draft_fields & _GROUNDING_FIELDS)),
        )
        if report.status is CanonCheckStatus.FAIL:
            findings = [
                {
                    "code": finding.code.value,
                    "field_path": finding.field_path,
                    "severity": finding.severity.value,
                }
                for finding in report.findings
                if finding.severity.value == "error"
            ]
            raise _write_error(
                "CHARACTER_CANON_UPDATE_VALIDATION_FAILED",
                "The edited character did not pass CanonChecker. The formal character was not changed and the draft remains saved.",
                422,
                details={"findings": findings},
            )

        expected_document = copy.deepcopy(document)
        expected_record = _find_character_record(expected_document, character_id)
        expected_record.clear()
        expected_record.update(updated_record)
        source = source_bytes.decode("utf-8")
        serialized = _replace_character_sections(
            source,
            character_id,
            updated_record,
            updated_fields,
        )
        try:
            persisted_document = yaml.safe_load(serialized)
        except yaml.YAMLError as error:
            raise _write_error(
                "CANON_UPDATE_SERIALIZATION_FAILED",
                "The proposed Canon update could not be serialized safely; no file was written.",
                500,
            ) from error
        if persisted_document != expected_document:
            raise _write_error(
                "CANON_UPDATE_PRESERVATION_FAILED",
                "The proposed write changed data outside the approved profile patch; no file was written.",
                500,
            )

        preview_record = _find_character_record(persisted_document, character_id)
        preview_fingerprint = canon_record_fingerprint(preview_record)
        detail = self._detail_for_candidate(character_id, updated_record)
        return (
            CanonCharacterUpdateResult(
                detail=detail.model_copy(update={"source_fingerprint": preview_fingerprint}),
                source_fingerprint_before=actual_fingerprint,
                updated_fields=tuple(updated_fields),
                validation_status=report.status.value,
            ),
            source_bytes,
            serialized,
        )

    def _detail_for_candidate(
        self,
        character_id: str,
        record: Mapping[str, Any],
    ) -> CanonEntityDetailDTO:
        previous_canon = self.canon_service.resolver.characters.get(character_id)
        previous_checker = self.checker.context.resolver.characters.get(character_id)
        self.canon_service.replace_character_record(character_id, record)
        if self.checker.context.resolver is not self.canon_service.resolver:
            self.checker.context.resolver.characters[character_id] = copy.deepcopy(dict(record))
        try:
            return self.canon_service.get(character_id)
        finally:
            if previous_canon is not None:
                self.canon_service.replace_character_record(character_id, previous_canon)
                if self.checker.context.resolver is not self.canon_service.resolver:
                    if previous_checker is not None:
                        self.checker.context.resolver.characters[character_id] = copy.deepcopy(
                            dict(previous_checker)
                        )

    def _refresh_resolver_records(self, character_id: str, record: Mapping[str, Any]) -> None:
        self.canon_service.replace_character_record(character_id, record)
        if self.checker.context.resolver is not self.canon_service.resolver:
            self.checker.context.resolver.characters[character_id] = copy.deepcopy(dict(record))

    def _registry_path(self) -> Path:
        if self._root is None:
            raise _write_error(
                "CANON_WRITE_DISABLED",
                "Formal Canon updates are unavailable for this application instance.",
                503,
            )
        path = (self._root / _REGISTRY_PATH).resolve()
        if self._root not in path.parents or not path.is_file():
            raise _write_error(
                "CANON_REGISTRY_UNAVAILABLE",
                "The configured Character Registry is not available for updates.",
                503,
            )
        return path

    @staticmethod
    def _load_record(source: bytes, character_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            document = yaml.safe_load(source.decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError) as error:
            raise _write_error(
                "CANON_REGISTRY_INVALID",
                "The Character Registry could not be parsed; no update was made.",
                500,
            ) from error
        if not isinstance(document, dict) or not isinstance(document.get("characters"), list):
            raise _write_error(
                "CANON_REGISTRY_INVALID",
                "The configured Character Registry has an invalid structure.",
                500,
            )
        try:
            record = _find_character_record(document, character_id)
        except LookupError as error:
            raise _write_error(
                "CANON_ENTITY_NOT_FOUND",
                "The selected Canon character no longer exists.",
                404,
            ) from error
        return document, record


def _write_error(
    code: str,
    message: str,
    status_code: int,
    *,
    details: dict[str, Any] | None = None,
) -> WebApplicationError:
    return WebApplicationError(
        code,
        message,
        status_code=status_code,
        stage="canon_character_update",
        retryable=status_code >= 500,
        details=details or {},
    )


def _find_character_record(document: dict[str, Any], character_id: str) -> dict[str, Any]:
    characters = document.get("characters")
    if not isinstance(characters, list):
        raise LookupError(character_id)
    matches = [
        item
        for item in characters
        if isinstance(item, dict) and item.get("id") == character_id
    ]
    if len(matches) != 1:
        raise LookupError(character_id)
    return matches[0]


def _read_path(record: Mapping[str, Any], path: str) -> Any:
    current: Any = record
    for segment in path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return _MISSING
        current = current[segment]
    return current


def _write_path(record: dict[str, Any], path: str, value: Any) -> None:
    segments = path.split(".")
    current = record
    for segment in segments[:-1]:
        nested = current.get(segment)
        if nested is None:
            nested = {}
            current[segment] = nested
        if not isinstance(nested, dict):
            raise _write_error(
                "CHARACTER_CANON_FIELD_INVALID",
                "A Canon profile section has an incompatible structure; no update was made.",
                422,
            )
        current = nested
    current[segments[-1]] = copy.deepcopy(value)


def _character_draft_for_update(
    character_id: str,
    draft_id: str,
    updated: Mapping[str, Any],
    changed_fields: set[str],
) -> CharacterDraft:
    updated_projection = _project_draft_fields(updated)
    new_design_elements = tuple(
        f"new_design:{field}:human_confirmed_existing_character_update"
        for field in sorted(_GROUNDING_FIELDS & changed_fields)
        if _has_text_value(updated_projection[field])
    )
    # CanonChecker applies field-grounding checks only to the changed draft
    # fields; unchanged Canon material stays context and is not re-attributed.
    return CharacterDraft(
        draft_id=draft_id,
        status="draft",
        name=updated_projection["name"],
        canonical_character_id=character_id,
        legal_age_status=updated_projection["legal_age_status"],
        gender=updated_projection["gender"],
        faction_id=updated_projection["faction_id"],
        occupation=updated_projection["occupation"],
        social_role=updated_projection["social_role"],
        personality=updated_projection["personality"],
        background=updated_projection["background"],
        story_hook=updated_projection["story_hook"],
        relationships=updated_projection["relationships"],
        ability_concept=updated_projection["ability_concept"],
        knowledge_scope=updated_projection["knowledge_scope"],
        weapon_design=(
            CharacterWeaponDesign.from_edit_mapping(updated_projection["weapon_design"])
            if updated_projection["weapon_design"] is not None
            else None
        ),
        canon_basis=(),
        new_design_elements=new_design_elements,
    )


def _project_draft_fields(record: Mapping[str, Any]) -> dict[str, Any]:
    basic = _mapping(record.get("basic_profile"))
    identity = _mapping(record.get("identity"))
    hook = _mapping(record.get("character_hook"))
    personality = _mapping(record.get("personality"))
    life = _mapping(record.get("life"))
    narrative = _mapping(record.get("narrative"))
    ability = _mapping(record.get("ability"))
    agent_profile = _mapping(record.get("agent_profile"))
    social_identity = _mapping(record.get("social_identity"))
    name = _mapping(record.get("name"))
    raw_weapon_design = record.get("weapon_design")
    weapon_design = None
    if raw_weapon_design is not None:
        if not isinstance(raw_weapon_design, Mapping):
            raise ValueError("Canonical weapon_design has an invalid structure.")
        weapon_design = CharacterWeaponDesign.from_canon_mapping(raw_weapon_design).content_dict()

    roles = [*_strings(identity.get("roles")), *_strings(identity.get("responsibilities"))]
    all_personality = [
        item
        for field in (
            "surface_traits",
            "underlying_traits",
            "values",
            "contradictions",
            "dislikes",
            "habits",
        )
        for item in _strings(personality.get(field))
    ]
    background = [
        _text(basic.get("workplace_or_school")),
        _text(narrative.get("core_theme")),
        _text(narrative.get("personal_conflict")),
        _text(narrative.get("growth_direction")),
        *_strings(life.get("current_concerns")),
        *_strings(life.get("routine")),
        *_strings(life.get("hobbies")),
        _text(social_identity.get("public_reputation")),
        _text(social_identity.get("professional_reputation")),
    ]
    ability_text = [
        _text(ability.get("status")),
        _text(ability.get("rule")),
        _text(ability.get("trigger")),
        _text(ability.get("limitation")),
        *_strings(ability.get("everyday_uses")),
        *_strings(ability.get("professional_uses")),
        *_strings(ability.get("risks")),
    ]
    knowledge_text = [
        _text(agent_profile.get("knowledge_style")),
        _text(agent_profile.get("speech_style")),
        *_strings(agent_profile.get("communication_habits")),
        _text(agent_profile.get("default_information_behavior")),
    ]
    connections = []
    for item in life.get("social_connections", []):
        if not isinstance(item, Mapping):
            continue
        connections.append(
            {
                "type": item.get("type"),
                "target_id": item.get("target_character_id"),
                "description": item.get("description"),
                "status": item.get("status"),
            }
        )

    legal_age_status = basic.get("legal_age_status")
    if legal_age_status not in {"minor", "adult", "unknown"}:
        legal_age_status = "unknown"
    return {
        "name": _text(name.get("display_name")) or "未命名角色",
        "legal_age_status": legal_age_status,
        "gender": basic.get("gender") if isinstance(basic.get("gender"), str) else None,
        "faction_id": identity.get("faction_id") if isinstance(identity.get("faction_id"), str) else None,
        "occupation": _text(basic.get("occupation")),
        "social_role": "；".join(item for item in roles if item),
        "design_pitch": "；".join(
            item
            for item in (
                _text(hook.get("first_impression")),
                _text(hook.get("memorable_contrast")),
            )
            if item
        ),
        "personality": tuple(all_personality),
        "background": "；".join(item for item in background if item),
        "story_hook": "；".join(_strings(narrative.get("story_entry_points"))),
        "relationships": tuple(connections),
        "ability_concept": "；".join(item for item in ability_text if item),
        "knowledge_scope": "；".join(item for item in knowledge_text if item),
        "weapon_design": weapon_design,
    }


def _has_text_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_text_value(item) for item in value.values())
    return isinstance(value, (tuple, list)) and bool(value)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _replace_character_sections(
    source: str,
    character_id: str,
    updated_record: Mapping[str, Any],
    updated_fields: list[str],
) -> str:
    for section in sorted({field_path.split(".", maxsplit=1)[0] for field_path in updated_fields}):
        section_value = updated_record.get(section)
        if not isinstance(section_value, Mapping):
            raise _write_error(
                "CHARACTER_CANON_FIELD_INVALID",
                "A Canon profile section has an incompatible structure; no update was made.",
                422,
            )
        source = _replace_character_section_block(
            source,
            character_id,
            section,
            dict(section_value),
        )
    return source


def _replace_character_section_block(
    source: str,
    character_id: str,
    section: str,
    value: dict[str, Any],
) -> str:
    try:
        root_node = yaml.compose(source)
    except yaml.YAMLError as error:
        raise _write_error(
            "CANON_REGISTRY_INVALID",
            "The Character Registry could not be parsed; no update was made.",
            500,
        ) from error
    if not isinstance(root_node, MappingNode):
        raise _write_error(
            "CANON_REGISTRY_INVALID",
            "The Character Registry root must be a mapping.",
            500,
        )
    characters_node = _yaml_mapping_value(root_node, "characters")
    if not hasattr(characters_node, "value") or not isinstance(characters_node.value, list):
        raise _write_error(
            "CANON_REGISTRY_INVALID",
            "The Character Registry entries are not a sequence.",
            500,
        )
    matches = []
    for item in characters_node.value:
        if not isinstance(item, MappingNode):
            continue
        identifier = _yaml_mapping_value(item, "id")
        if isinstance(identifier, ScalarNode) and identifier.value == character_id:
            matches.append(item)
    if len(matches) != 1:
        raise _write_error(
            "CANON_ENTITY_NOT_FOUND",
            "The selected Canon character no longer exists uniquely.",
            404,
        )
    record_node = matches[0]
    section_key = next(
        (
            key_node
            for key_node, _value_node in record_node.value
            if isinstance(key_node, ScalarNode) and key_node.value == section
        ),
        None,
    )
    lines = source.splitlines(keepends=True)
    block = yaml.safe_dump(
        {section: value},
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    if section_key is None:
        sibling_keys = [
            key_node
            for key_node, _value_node in record_node.value
            if isinstance(key_node, ScalarNode) and key_node.value != "id"
        ]
        if not sibling_keys:
            raise _write_error(
                "CHARACTER_CANON_FIELD_INVALID",
                "The target Canon character has no safe insertion point for this field.",
                422,
            )
        indent = _write_line_indent(lines[sibling_keys[0].start_mark.line])
        insertion_line = record_node.end_mark.line
        replacement = _indent_yaml_block(block, indent)
        if insertion_line < len(lines) and lines[insertion_line].strip():
            lines.insert(insertion_line, replacement)
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += "\n"
            lines.append(replacement)
        return "".join(lines)

    start_line = section_key.start_mark.line
    next_lines = [
        key_node.start_mark.line
        for key_node, _value_node in record_node.value
        if isinstance(key_node, ScalarNode) and key_node.start_mark.line > start_line
    ]
    end_line = min(next_lines) if next_lines else record_node.end_mark.line
    indent = _write_line_indent(lines[start_line])
    lines[start_line:end_line] = [_indent_yaml_block(block, indent)]
    return "".join(lines)


def _yaml_mapping_value(node: MappingNode, key: str):
    for key_node, value_node in node.value:
        if isinstance(key_node, ScalarNode) and key_node.value == key:
            return value_node
    return None


def _write_line_indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" "))]


def _indent_yaml_block(block: str, indent: str) -> str:
    return "".join(
        f"{indent}{line}" if line.strip() else line
        for line in block.splitlines(keepends=True)
    )


__all__ = [
    "CHARACTER_CANON_EDIT_FIELDS",
    "CanonCharacterUpdateApplication",
    "CanonCharacterUpdateResult",
    "validate_character_canon_patch",
]
