"""Read-only catalog for Along Street combat design and evidence status.

This catalog is separate from both World Bible Canon and the simulator runtime.
It exposes confirmed classification/slot boundaries while preserving historical
mechanic prototypes as experimental fixtures.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from importlib.resources import files
from typing import Any

from yaml import YAMLError

from along_street_resources import data_root
from knowledge.loader import Resource, join_resource, load_yaml, normalize_resource

_DATA_ROOT_ENV_VAR = "ALONG_STREET_DATA_ROOT"
_PRIVATE_REGISTRY_NAME = "combat_design_v1.yaml"
_PUBLIC_REGISTRY_NAME = "combat_design_public_v1.yaml"
_PRIVATE_SOURCE = "PRIVATE"
_PUBLIC_SOURCE = "SYNTHETIC_PUBLIC"

_DESIGN_STATUSES = frozenset(
    {"CONFIRMED_DESIGN", "PROPOSED_DESIGN", "EXPERIMENTAL_FIXTURE"}
)
_ATTRIBUTE_IDS = frozenset(
    {"kinetic", "heat", "frost", "electromagnetic", "sonic", "interference"}
)
_ARCHETYPE_IDS = frozenset(
    {"assault", "breaker", "catalyst", "coordinator", "amplifier", "guard"}
)
_SKILL_SLOTS = ("passive", "E", "Q", "support", "R")
_REACTION_GROUPS = ("confirmed_rules", "experimental_fixtures")
_LIST_GROUPS = {
    "attribute_registry": "attribute",
    "archetype_registry": "archetype",
    "character_combat_references": "character_combat_reference",
    "experimental_actor_fixtures": "experimental_actor_fixture",
    "concept_boundaries": "concept_boundary",
    "recovery_status": "recovery_status",
}


class CombatDesignCatalogError(ValueError):
    """Raised when a combat design registry violates its contract or selection policy."""


@dataclass(frozen=True)
class _CatalogRecord:
    record_type: str
    payload: Mapping[str, Any]


class CombatDesignCatalog:
    """Immutable-by-interface, deterministic read-only view of combat design."""

    def __init__(
        self,
        document: Mapping[str, Any],
        *,
        source_kind: str = "IN_MEMORY",
    ) -> None:
        validate_combat_design_document(document)
        self._schema_version = str(document["schema_version"])
        self._source_kind = source_kind
        self._records: dict[str, _CatalogRecord] = {}
        self._categories = set(_LIST_GROUPS.values()) | {
            "reaction",
            "reaction_experiment",
        }

        for section, record_type in _LIST_GROUPS.items():
            for record in document[section]:
                self._add_record(record_type, record)

        reactions = document["reaction_registry"]
        historical_runtime_contract = reactions["historical_runtime_contract"]
        for status_group in _REACTION_GROUPS:
            for record in reactions[status_group]:
                record_type = (
                    "reaction"
                    if status_group == "confirmed_rules"
                    else "reaction_experiment"
                )
                payload = dict(record)
                if record_type == "reaction_experiment":
                    payload["historical_runtime_contract"] = historical_runtime_contract
                self._add_record(record_type, payload)

        self._add_record("skill_slot_contract", document["skill_slot_contract"])

    @property
    def schema_version(self) -> str:
        return self._schema_version

    @property
    def source_kind(self) -> str:
        """Identify the selected data boundary for read-only presentation code."""

        return self._source_kind

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(sorted(self._categories))

    def get(self, record_id: str) -> dict[str, Any] | None:
        """Return one independent record copy, or None when the ID is unknown."""

        entry = self._records.get(record_id)
        if entry is None:
            return None
        return {"record_type": entry.record_type, **deepcopy(dict(entry.payload))}

    def all_records(self, *, category: str | None = None) -> tuple[dict[str, Any], ...]:
        """Return all records in stable ID order, optionally filtered by category."""

        result = []
        for record_id in sorted(self._records):
            entry = self._records[record_id]
            if category is not None and entry.record_type != category:
                continue
            result.append(
                {"record_type": entry.record_type, **deepcopy(dict(entry.payload))}
            )
        return tuple(result)

    def list_records(
        self,
        *,
        category: str | None = None,
        design_status: str | None = None,
        limit: int = 20,
    ) -> tuple[dict[str, Any], ...]:
        """List registered records by category or design status in stable order."""

        self._validate_filters(category=category, design_status=design_status, limit=limit)
        records = self.all_records(category=category)
        if design_status is not None:
            records = tuple(
                record
                for record in records
                if design_status in _record_statuses(record)
            )
        return records[:limit]

    def search(
        self,
        query: str,
        *,
        category: str | None = None,
        design_status: str | None = None,
        limit: int = 5,
    ) -> tuple[dict[str, Any], ...]:
        """Search only registered design records and return deterministic matches."""

        if not isinstance(query, str) or not query.strip():
            raise ValueError("combat design query must be a non-empty string")
        self._validate_filters(category=category, design_status=design_status, limit=limit)

        normalized_query = _normalize_text(query)
        query_units = _text_units(normalized_query)
        ranked: list[tuple[int, str, _CatalogRecord]] = []
        for record_id, entry in self._records.items():
            if category is not None and entry.record_type != category:
                continue
            if design_status is not None and design_status not in _record_statuses(
                entry.payload
            ):
                continue
            normalized_record = _normalize_text(_flatten_text(entry.payload))
            score = 20 if normalized_query in normalized_record else 0
            record_units = _text_units(normalized_record)
            score += sum(
                2 if len(unit) > 1 else 1 for unit in query_units & record_units
            )
            if score > 0:
                ranked.append((score, record_id, entry))

        ranked.sort(key=lambda item: (-item[0], item[1]))
        return tuple(
            {"record_type": entry.record_type, **deepcopy(dict(entry.payload))}
            for _, _, entry in ranked[:limit]
        )

    def _validate_filters(
        self,
        *,
        category: str | None,
        design_status: str | None,
        limit: int,
    ) -> None:
        if category is not None and (
            not isinstance(category, str) or category not in self._categories
        ):
            raise ValueError(f"unknown combat design category: {category!r}")
        if design_status is not None and (
            not isinstance(design_status, str) or design_status not in _DESIGN_STATUSES
        ):
            raise ValueError(f"unknown combat design status: {design_status!r}")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be an integer from 1 to 20")

    def _add_record(self, record_type: str, record: Mapping[str, Any]) -> None:
        record_id = str(record["id"])
        if record_id in self._records:
            raise CombatDesignCatalogError(f"duplicate combat design ID: {record_id}")
        self._records[record_id] = _CatalogRecord(record_type, deepcopy(dict(record)))
        self._categories.add(record_type)


def load_combat_design_catalog(
    data_dir: Resource | str | None = None,
) -> CombatDesignCatalog:
    """Load a configured private registry or the packaged synthetic public registry.

    An explicit ``data_dir`` or ``ALONG_STREET_DATA_ROOT`` always selects the private
    ``combat_design_v1.yaml`` contract and fails if it is missing. With no explicit
    override, source checkouts keep using their local private registry when present;
    clean checkouts and installed distributions use the separate public resource.
    """

    if data_dir is not None:
        root = normalize_resource(data_dir)
        return _load_combat_design_catalog(
            root,
            join_resource(root, "combat_design", _PRIVATE_REGISTRY_NAME),
            source_kind=_PRIVATE_SOURCE,
            missing_message="The explicitly selected private combat registry is missing.",
        )

    root = data_root()
    private_document_path = join_resource(root, "combat_design", _PRIVATE_REGISTRY_NAME)
    if os.environ.get(_DATA_ROOT_ENV_VAR) is not None:
        return _load_combat_design_catalog(
            root,
            private_document_path,
            source_kind=_PRIVATE_SOURCE,
            missing_message=(
                "ALONG_STREET_DATA_ROOT is configured, but its private combat registry "
                "combat_design/combat_design_v1.yaml is missing."
            ),
        )

    if private_document_path.is_file():
        return _load_combat_design_catalog(
            root,
            private_document_path,
            source_kind=_PRIVATE_SOURCE,
            missing_message="The local private combat registry is missing.",
        )

    public_root = files("along_street_resources").joinpath("public")
    public_document_path = join_resource(
        public_root,
        "combat_design",
        _PUBLIC_REGISTRY_NAME,
    )
    return _load_combat_design_catalog(
        public_root,
        public_document_path,
        source_kind=_PUBLIC_SOURCE,
        missing_message="The packaged synthetic public combat registry is missing.",
    )


def _load_combat_design_catalog(
    root: Resource,
    document_path: Resource,
    *,
    source_kind: str,
    missing_message: str,
) -> CombatDesignCatalog:
    if not document_path.is_file():
        raise CombatDesignCatalogError(missing_message)

    try:
        document = load_yaml(document_path)
    except YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        location = (
            f"line {mark.line + 1}, column {mark.column + 1}"
            if mark is not None
            else "an unknown location"
        )
        raise CombatDesignCatalogError(
            f"The selected combat registry contains invalid YAML at {location}."
        ) from None
    except (OSError, UnicodeDecodeError):
        raise CombatDesignCatalogError(
            "The selected combat registry could not be read."
        ) from None

    if not isinstance(document, Mapping):
        raise CombatDesignCatalogError("combat design document must be a mapping")

    catalog = CombatDesignCatalog(document, source_kind=source_kind)
    for reference in _pending_studio_references(root, document):
        catalog._add_record("character_combat_reference", reference)
    return catalog


def validate_combat_design_document(document: Mapping[str, Any]) -> None:
    """Validate IDs, statuses, skill slots, and cross-registry references."""

    if document.get("schema_version") != "along-street-combat-design/1.0.0":
        raise CombatDesignCatalogError("unsupported combat design schema_version")

    collected: list[tuple[str, Mapping[str, Any]]] = []
    for section in _LIST_GROUPS:
        records = document.get(section)
        if not isinstance(records, list):
            raise CombatDesignCatalogError(f"{section} must be a list")
        collected.extend((section, record) for record in records)

    reaction_registry = document.get("reaction_registry")
    if not isinstance(reaction_registry, Mapping):
        raise CombatDesignCatalogError("reaction_registry must be a mapping")
    runtime_contract = reaction_registry.get("historical_runtime_contract")
    if (
        not isinstance(runtime_contract, Mapping)
        or not isinstance(runtime_contract.get("id"), str)
        or not runtime_contract.get("id", "").strip()
        or runtime_contract.get("design_status") != "EXPERIMENTAL_FIXTURE"
    ):
        raise CombatDesignCatalogError(
            "reaction_registry.historical_runtime_contract must be an experimental contract"
        )
    runtime_sources = runtime_contract.get("source_refs")
    if (
        not isinstance(runtime_sources, list)
        or not runtime_sources
        or not all(isinstance(source, str) and source.strip() for source in runtime_sources)
    ):
        raise CombatDesignCatalogError(
            "reaction_registry.historical_runtime_contract needs source_refs"
        )
    for group in _REACTION_GROUPS:
        records = reaction_registry.get(group)
        if not isinstance(records, list):
            raise CombatDesignCatalogError(f"reaction_registry.{group} must be a list")
        collected.extend((f"reaction_registry.{group}", record) for record in records)

    skill_contract = document.get("skill_slot_contract")
    if not isinstance(skill_contract, Mapping):
        raise CombatDesignCatalogError("skill_slot_contract must be a mapping")
    collected.append(("skill_slot_contract", skill_contract))

    all_ids: set[str] = set()
    for section, record in collected:
        if not isinstance(record, Mapping):
            raise CombatDesignCatalogError(f"{section} records must be mappings")
        record_id = record.get("id")
        if not isinstance(record_id, str) or not record_id.strip():
            raise CombatDesignCatalogError(f"{section} records need a non-empty id")
        if record_id in all_ids:
            raise CombatDesignCatalogError(f"duplicate combat design ID: {record_id}")
        all_ids.add(record_id)

        design_status = record.get("design_status")
        if design_status is not None and (
            not isinstance(design_status, str) or design_status not in _DESIGN_STATUSES
        ):
            raise CombatDesignCatalogError(
                f"{record_id} has invalid design_status: {design_status!r}"
            )
        sources = record.get("source_refs")
        if section == "character_combat_references":
            sources = [record.get("character_source")]
        elif section == "skill_slot_contract":
            source_semantics = record.get("source_semantics")
            sources = (
                source_semantics.get("source_refs")
                if isinstance(source_semantics, Mapping)
                else None
            )
        if (
            not isinstance(sources, list)
            or not sources
            or not all(isinstance(source, str) and source.strip() for source in sources)
        ):
            raise CombatDesignCatalogError(f"{record_id} needs source_refs")

    attributes = document["attribute_registry"]
    attribute_ids = {record["id"] for record in attributes}
    if attribute_ids != _ATTRIBUTE_IDS:
        raise CombatDesignCatalogError("attribute registry IDs do not match the six confirmed IDs")

    archetypes = document["archetype_registry"]
    archetype_ids = {record["id"] for record in archetypes}
    if archetype_ids != _ARCHETYPE_IDS:
        raise CombatDesignCatalogError("archetype registry IDs do not match the six confirmed IDs")

    reactions = reaction_registry["confirmed_rules"] + reaction_registry["experimental_fixtures"]
    shared_runtime_id = runtime_contract["id"]
    experimental_reaction_ids = {
        reaction["id"] for reaction in reaction_registry["experimental_fixtures"]
    }
    seen_pairs: set[tuple[str, str]] = set()
    for reaction in reactions:
        elements = reaction.get("elements")
        if (
            not isinstance(elements, list)
            or len(elements) != 2
            or not all(isinstance(element, str) for element in elements)
            or elements[0] not in attribute_ids
            or elements[1] not in attribute_ids
            or elements[0] == elements[1]
        ):
            raise CombatDesignCatalogError(
                f"reaction {reaction['id']} must reference two distinct registered attributes"
            )
        pair = tuple(sorted(elements))
        if pair in seen_pairs:
            raise CombatDesignCatalogError(f"duplicate reaction attribute pair: {pair}")
        seen_pairs.add(pair)
        if (
            reaction["id"] in experimental_reaction_ids
            and reaction.get("historical_runtime_contract_ref") != shared_runtime_id
        ):
            raise CombatDesignCatalogError(
                f"reaction {reaction['id']} must reference the shared historical runtime contract"
            )

    slots = skill_contract.get("slots")
    if (
        not isinstance(slots, list)
        or not all(isinstance(slot, Mapping) for slot in slots)
        or tuple(slot.get("id") for slot in slots) != _SKILL_SLOTS
    ):
        raise CombatDesignCatalogError("skill slot contract must preserve passive/E/Q/support/R order")

    source_semantics = skill_contract.get("source_semantics")
    if not isinstance(source_semantics, Mapping):
        raise CombatDesignCatalogError("skill source semantics must be present")
    source_fields = source_semantics.get("fields")
    if (
        not isinstance(source_fields, list)
        or not all(isinstance(field_name, str) for field_name in source_fields)
        or set(source_fields)
        != {
            "skill_slot",
            "source_skill_id",
            "action_kind",
            "trigger_kind",
            "actor_id",
            "owner_actor_id",
            "action_id",
            "cause_damage_id",
        }
    ):
        raise CombatDesignCatalogError("skill source field contract is incomplete")

    for fixture in document["experimental_actor_fixtures"]:
        if fixture.get("design_status") != "EXPERIMENTAL_FIXTURE":
            raise CombatDesignCatalogError(
                f"test actor {fixture.get('id')} must remain an experimental fixture"
            )
        if fixture.get("archetype_id") not in archetype_ids:
            raise CombatDesignCatalogError(
                f"test actor {fixture.get('id')} references an unknown archetype"
            )
        if fixture.get("attribute_id") not in attribute_ids:
            raise CombatDesignCatalogError(
                f"test actor {fixture.get('id')} references an unknown attribute"
            )

    boundaries = {
        record.get("id"): record for record in document["concept_boundaries"]
    }
    mapping_boundary = boundaries.get("archetype-vs-combat-role-profile")
    if not isinstance(mapping_boundary, Mapping) or mapping_boundary.get(
        "archetype_to_combat_role_mapping"
    ) not in (None, []):
        raise CombatDesignCatalogError(
            "archetype-to-CombatRoleProfile mapping must remain empty"
        )


def _pending_studio_references(
    root: Resource, document: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Validate coverage and project unindexed Studio publications without modifying Canon."""

    character_path = join_resource(root, "characters", "characters.yaml")
    protagonist_path = join_resource(root, "characters", "player_protagonist.yaml")
    if not character_path.is_file():
        return []

    character_document = load_yaml(character_path)
    characters = character_document.get("characters", [])
    expected_ids = {
        character.get("id")
        for character in characters
        if isinstance(character, Mapping) and isinstance(character.get("id"), str)
    }
    if protagonist_path.is_file():
        protagonist = load_yaml(protagonist_path)
        protagonist_id = protagonist.get("id")
        if isinstance(protagonist_id, str):
            expected_ids.add(protagonist_id)

    referenced_ids = {
        reference.get("id")
        for reference in document["character_combat_references"]
        if isinstance(reference, Mapping)
    }
    # Studio publishes character identity separately from combat review. Only generated
    # IDs with publication provenance may lack a curated row, never ordinary Canon IDs.
    pending = []
    for character in characters:
        if not isinstance(character, Mapping):
            continue
        character_id = character.get("id")
        origin = character.get("studio_origin")
        name = character.get("name")
        if (
            not isinstance(character_id, str)
            or character_id in referenced_ids
            or not re.fullmatch(r"char_studio_[0-9a-f]{24}", character_id)
            or not isinstance(origin, Mapping)
            or not origin.get("proposal_id")
            or not isinstance(name, Mapping)
            or not name.get("display_name")
        ):
            continue
        pending.append({
            "id": character_id,
            "name": name["display_name"],
            "coverage_status": "NO_APPROVED_SKILL_REFERENCE_FOUND",
            "approval_status": "NOT_FOUND_IN_REVIEWED_SOURCES",
            "approved_skill_ids": [],
            "historical_experimental_skill_ids": [],
            "experimental_actor_link": "NONE",
            "unresolved_slots": list(_SKILL_SLOTS),
            "character_source": "characters/characters.yaml",
        })
        referenced_ids.add(character_id)
    if referenced_ids != expected_ids:
        missing = sorted(expected_ids - referenced_ids)
        stale = sorted(referenced_ids - expected_ids)
        raise CombatDesignCatalogError(
            f"character coverage references drifted; missing={missing}, stale={stale}"
        )
    return pending


def _record_statuses(record: Mapping[str, Any]) -> set[str]:
    return {
        value
        for key in ("design_status", "mechanic_status", "coverage_status", "status")
        if isinstance((value := record.get(key)), str)
    }


def _flatten_text(value: Any) -> str:
    if isinstance(value, Mapping):
        return " ".join(
            f"{key} {_flatten_text(item)}" for key, item in value.items()
        )
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return " ".join(_flatten_text(item) for item in value)
    if value is None:
        return ""
    return str(value)


def _normalize_text(value: str) -> str:
    return "".join(character.casefold() for character in value if character.isalnum())


def _text_units(value: str) -> set[str]:
    units = set(re.findall(r"[a-z0-9]+", value))
    chinese = [
        character
        for character in value
        if "\u4e00" <= character <= "\u9fff"
    ]
    units.update(chinese)
    units.update(
        "".join(chinese[index : index + 2])
        for index in range(len(chinese) - 1)
    )
    return units


__all__ = [
    "CombatDesignCatalog",
    "CombatDesignCatalogError",
    "load_combat_design_catalog",
    "validate_combat_design_document",
]
