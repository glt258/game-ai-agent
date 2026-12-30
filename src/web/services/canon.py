from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from knowledge import KnowledgeResolver
from story import StoryRepository, load_story_repository

from ..mappers.canon import to_canon_detail, to_canon_list
from ..schemas.canon import CanonEntityDetailDTO, CanonEntityListDTO, CanonEntityType
from .combat_world import resolve_skill_design

CANON_ENTITY_TYPES: tuple[CanonEntityType, ...] = (
    "faction",
    "lore",
    "character",
    "project",
    "case",
    "incident",
    "story",
)


class CanonEntityNotFoundError(LookupError):
    """Raised when an entity is unavailable to the Web-safe Canon index."""


@dataclass(frozen=True)
class _CanonRecord:
    entity_id: str
    entity_type: CanonEntityType
    data: Mapping[str, Any]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _damage_parameter_slot(parameter_id: Any) -> str | None:
    slots = {
        "basic_attack_multiplier": "basic_attack",
        "basic_attack_third_multiplier": "basic_attack",
        "basic_attack_echo_trigger": "basic_attack",
        "e_immediate_multiplier": "e",
        "e_delayed_per_mark": "e",
        "q_base_multiplier": "q",
        "q_delayed_per_mark": "q",
    }
    return slots.get(parameter_id) if isinstance(parameter_id, str) else None


def _confirmed_number(value: Any, parameter_id: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise RuntimeError(
            f"Finalized Canon damage value is invalid: {parameter_id!r}."
        ) from error
    if not math.isfinite(number) or number < 0:
        raise RuntimeError(
            f"Finalized Canon damage value is invalid: {parameter_id!r}."
        )
    return number


class CanonReadApplication:
    """Read-only Web seam over the existing Canon resolver and story loader."""

    def __init__(
        self,
        resolver: KnowledgeResolver | None = None,
        story_repository: StoryRepository | None = None,
    ) -> None:
        self.resolver = resolver or KnowledgeResolver()
        self.story_repository = story_repository or load_story_repository()
        self._records = self._build_public_index()

    @property
    def entity_types(self) -> list[CanonEntityType]:
        return [
            entity_type
            for entity_type in CANON_ENTITY_TYPES
            if any(record.entity_type == entity_type for record in self._records.values())
        ]

    def list(
        self,
        *,
        query: str | None = None,
        entity_type: CanonEntityType | None = None,
        limit: int = 100,
    ) -> CanonEntityListDTO:
        records = list(self._records.values())
        if entity_type is not None:
            records = [record for record in records if record.entity_type == entity_type]
        if query:
            needle = _text(query).casefold()
            records = [record for record in records if needle in self._search_text(record)]
        records.sort(
            key=lambda record: (CANON_ENTITY_TYPES.index(record.entity_type), record.entity_id)
        )
        summaries = [self._summary(record) for record in records[:limit]]
        return to_canon_list(summaries, self.entity_types)

    def get(self, entity_id: str) -> CanonEntityDetailDTO:
        record = self._records.get(entity_id)
        if record is None:
            raise CanonEntityNotFoundError(entity_id)
        return to_canon_detail(
            record,
            self._summary(record),
            self._relationships(record),
            self._provenance(record),
            _record_fingerprint(record.data),
        )

    def list_confirmed_skill_damage_values(
        self,
        *,
        data_dir: Path | None = None,
    ) -> list[dict[str, Any]]:
        """Expose finalized skill multipliers from public Canon, never draft values."""

        result: list[dict[str, Any]] = []
        characters = (
            KnowledgeResolver(data_dir=data_dir).characters
            if data_dir is not None
            else self.resolver.characters
        )
        for character_id, character in characters.items():
            combat = character.get("combat")
            if not isinstance(combat, Mapping):
                continue
            skillkit = combat.get("skillkit_v2")
            if not isinstance(skillkit, Mapping) or skillkit.get("source_world") != "local_canon":
                skillkit = {}
            creative_design = combat.get("creative_design")
            active = resolve_skill_design(skillkit, creative_design, combat.get("retired_skill_design_id"))
            if active.kind == "LEGACY":
                design = skillkit["authoring_design"]
                snapshot = design.get("authoring_snapshot")
                numeric = snapshot.get("numeric") if isinstance(snapshot, Mapping) else None
                values = numeric.get("values") if isinstance(numeric, Mapping) else None
                skills = skillkit.get("skills")
                runtime_status = design.get("runtime_validation_status")
            elif active.kind == "CREATIVE":
                numeric = creative_design.get("numeric")
                values = numeric.get("values") if isinstance(numeric, Mapping) else None
                skills = creative_design.get("skills")
                runtime_status = creative_design.get("runtime_status") or "NOT_VERIFIED"
            else:
                continue
            if not isinstance(values, list):
                continue

            for item in values:
                if not isinstance(item, Mapping) or item.get("unit") != "%ATK":
                    continue
                parameter_id = item.get("authoring_id")
                slot = _damage_parameter_slot(parameter_id)
                if slot is None:
                    continue
                skill = skills.get(slot) if isinstance(skills, Mapping) else None
                if not isinstance(skill, Mapping):
                    continue

                level_values = item.get("level_values")
                if not isinstance(level_values, list):
                    level_values = []
                parsed_levels = [
                    _confirmed_number(value, parameter_id)
                    for value in level_values
                ]
                value = _confirmed_number(item.get("value"), parameter_id)
                name = character.get("name")
                character_name = (
                    _text(name.get("display_name"))
                    if isinstance(name, Mapping)
                    else character_id
                )
                result.append({
                    "character_id": character_id,
                    "character_name": character_name,
                    "skill_slot": slot,
                    "skill_name": _text(skill.get("name")),
                    "parameter_id": parameter_id,
                    "parameter_label": _text(item.get("label")) or parameter_id,
                    "value": value,
                    "level_values": parsed_levels,
                    "unit": "%ATK",
                    "design_status": active.status,
                    "runtime_validation_status": runtime_status,
                })
        return result

    def replace_character_record(
        self,
        entity_id: str,
        data: Mapping[str, Any],
    ) -> None:
        """Refresh one existing resolver record after a verified Canon file write."""

        if entity_id not in self.resolver.characters:
            raise CanonEntityNotFoundError(entity_id)
        self._store_character_record(entity_id, data)

    def add_character_record(self, entity_id: str, data: Mapping[str, Any]) -> None:
        """Make a newly published character available without restarting Studio."""
        if entity_id in self._records or entity_id in self.resolver.characters:
            raise ValueError("Canon entity ID already exists")
        self._store_character_record(entity_id, data)

    def _store_character_record(self, entity_id: str, data: Mapping[str, Any]) -> None:
        record_data = copy.deepcopy(dict(data))
        self.resolver.characters[entity_id] = record_data
        self._records[entity_id] = _CanonRecord(entity_id, "character", record_data)

    def _build_public_index(self) -> dict[str, _CanonRecord]:
        records: dict[str, _CanonRecord] = {}

        def add(entity_type: CanonEntityType, values: Mapping[str, Mapping[str, Any]]) -> None:
            for entity_id, data in values.items():
                records[entity_id] = _CanonRecord(entity_id, entity_type, data)

        add("faction", self.resolver.factions)
        add(
            "lore",
            {
                entity_id: data
                for entity_id, data in self.resolver.lore.items()
                if data.get("sensitivity") == "public"
            },
        )
        add("character", self.resolver.characters)
        add("project", self.resolver.projects)
        add("case", self.resolver.cases)
        add("incident", self.resolver.incidents)
        add("story", self.story_repository.canon)
        return records

    def _summary(self, record: _CanonRecord) -> dict[str, Any]:
        name = self._name(record)
        aliases = self._aliases(record)
        summary = self._summary_text(record)
        tags = self._tags(record)
        gameplay = record.data.get("gameplay", {}) if record.entity_type == "character" else {}
        playable = gameplay.get("playable") if isinstance(gameplay, Mapping) else None
        rarity = gameplay.get("rarity") if isinstance(gameplay, Mapping) else None
        return {
            "entity_id": record.entity_id,
            "entity_type": record.entity_type,
            "name": name,
            "aliases": aliases,
            "summary": summary or name,
            "tags": tags,
            "relation_count": len(self._relationships(record)),
            "visibility": "public",
            "playable": playable if isinstance(playable, bool) else None,
            "rarity": rarity if isinstance(rarity, str) else None,
        }

    def _name(self, record: _CanonRecord) -> str:
        data = record.data
        if record.entity_type == "story":
            return _text(data.get("title")) or record.entity_id
        if record.entity_type == "character":
            return _text(data.get("name", {}).get("display_name")) or record.entity_id
        return _text(data.get("name")) or _text(data.get("title")) or record.entity_id

    def _aliases(self, record: _CanonRecord) -> list[str]:
        if record.entity_type == "faction":
            return [item for item in record.data.get("aliases", []) if isinstance(item, str)]
        if record.entity_type == "character":
            name = record.data.get("name", {})
            return [item for item in name.get("aliases", []) if isinstance(item, str)]
        return []

    def _summary_text(self, record: _CanonRecord) -> str:
        data = record.data
        if record.entity_type == "faction":
            return _text(data.get("core_function", {}).get("description"))
        if record.entity_type == "lore":
            return _text(data.get("statement"))
        if record.entity_type == "character":
            hook = data.get("character_hook", {})
            return _text(hook.get("first_impression")) or _text(
                data.get("basic_profile", {}).get("occupation")
            )
        if record.entity_type == "story":
            return _text(data.get("premise"))
        return _text(data.get("description"))

    def _tags(self, record: _CanonRecord) -> list[str]:
        tags = record.data.get("tags", [])
        return [item for item in tags if isinstance(item, str)]

    def _search_text(self, record: _CanonRecord) -> str:
        summary = self._summary(record)
        values = [
            summary["entity_id"],
            summary["entity_type"],
            summary["name"],
            *summary["aliases"],
            summary["summary"],
            *summary["tags"],
        ]
        return " ".join(values).casefold()

    def _relationship(
        self,
        source: _CanonRecord,
        target_id: str,
        target_type: str,
        relation_type: str,
        *,
        status: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        target = self._records.get(target_id)
        return {
            "source_entity_id": source.entity_id,
            "target_entity_id": target_id,
            "target_entity_type": target.entity_type if target else target_type,
            "target_name": self._name(target) if target else target_id,
            "relation_type": relation_type,
            "direction": "outgoing",
            "status": status,
            "description": description,
            "available": target is not None,
        }

    def _relationships(self, record: _CanonRecord) -> list[dict[str, Any]]:
        data = record.data
        relationships: list[dict[str, Any]] = []
        if record.entity_type == "faction":
            for target_id, value in data.get("relationship", {}).items():
                relationships.append(
                    self._relationship(
                        record,
                        target_id,
                        "faction",
                        "relationship",
                        status=_text(value.get("status")),
                        description=_text(value.get("description")),
                    )
                )
        elif record.entity_type == "lore":
            for target_type, target_ids in data.get("related_entities", {}).items():
                normalized_type = target_type[:-1] if target_type.endswith("s") else target_type
                for target_id in target_ids:
                    relationships.append(
                        self._relationship(record, target_id, normalized_type, "related_to")
                    )
        elif record.entity_type == "character":
            faction_id = data.get("identity", {}).get("faction_id")
            if isinstance(faction_id, str):
                relationships.append(self._relationship(record, faction_id, "faction", "member_of"))
        elif record.entity_type == "project":
            self._append_id_relation(
                relationships, record, data.get("faction_id"), "faction", "owned_by"
            )
            self._append_ids_relation(
                relationships, record, data.get("lore_refs"), "lore", "references"
            )
        elif record.entity_type == "case":
            self._append_id_relation(
                relationships, record, data.get("faction_id"), "faction", "owned_by"
            )
            self._append_ids_relation(
                relationships, record, data.get("lore_refs"), "lore", "references"
            )
            self._append_ids_relation(
                relationships, record, data.get("story_refs"), "story", "featured_in"
            )
            self._append_ids_relation(
                relationships, record, data.get("related_incident_ids"), "incident", "related_to"
            )
            self._append_ids_relation(
                relationships, record, data.get("related_project_ids"), "project", "related_to"
            )
        elif record.entity_type == "incident":
            self._append_ids_relation(
                relationships, record, data.get("faction_ids"), "faction", "involves"
            )
            self._append_ids_relation(
                relationships, record, data.get("lore_refs"), "lore", "references"
            )
            self._append_ids_relation(
                relationships, record, data.get("story_refs"), "story", "featured_in"
            )
            self._append_ids_relation(
                relationships, record, data.get("related_case_ids"), "case", "related_to"
            )
        elif record.entity_type == "story":
            self._append_ids_relation(
                relationships, record, data.get("involved_faction_ids"), "faction", "involves"
            )
            self._append_ids_relation(
                relationships, record, data.get("featured_character_ids"), "character", "features"
            )
        return relationships

    def _append_id_relation(
        self,
        target: list[dict[str, Any]],
        source: _CanonRecord,
        target_id: Any,
        target_type: str,
        relation_type: str,
    ) -> None:
        if isinstance(target_id, str):
            target.append(self._relationship(source, target_id, target_type, relation_type))

    def _append_ids_relation(
        self,
        target: list[dict[str, Any]],
        source: _CanonRecord,
        target_ids: Any,
        target_type: str,
        relation_type: str,
    ) -> None:
        if isinstance(target_ids, list):
            target.extend(
                self._relationship(source, target_id, target_type, relation_type)
                for target_id in target_ids
                if isinstance(target_id, str)
            )

    def _provenance(self, record: _CanonRecord) -> list[dict[str, Any]]:
        if record.entity_type == "lore":
            source = record.data.get("source", {})
            references = [
                item
                for item in source.get("references", [])
                if isinstance(item, str) and "knowledge_boundary" not in item
            ]
            return [{"source_type": _text(source.get("type")) or "canon", "references": references}]
        source_types = {
            "faction": "faction_registry",
            "character": "character_registry",
            "project": "project_registry",
            "case": "case_registry",
            "incident": "incident_registry",
            "story": "story_canon",
        }
        return [{"source_type": source_types[record.entity_type], "references": []}]


def _record_fingerprint(data: Mapping[str, Any]) -> str:
    """Hash a stable JSON representation for edit-draft source comparisons."""

    encoded = json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


canon_record_fingerprint = _record_fingerprint


def _json_default(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Canon data contains a non-JSON value: {type(value).__name__}")


__all__ = [
    "CanonEntityNotFoundError",
    "CanonReadApplication",
    "canon_record_fingerprint",
]
