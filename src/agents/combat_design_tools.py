"""Read-only agent tools for Along Street combat design records.

The toolbox is opt-in and is not attached to any production generation route.
It keeps design status and experimental fixture status visible in each result.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from combat_semantics.design_catalog import CombatDesignCatalog, load_combat_design_catalog

from .errors import AgentToolError
from .models import ToolAuditEntry, ToolDefinition

_CATEGORIES = (
    "archetype",
    "attribute",
    "character_combat_reference",
    "concept_boundary",
    "experimental_actor_fixture",
    "reaction",
    "reaction_experiment",
    "recovery_status",
    "skill_slot_contract",
)
_DESIGN_STATUSES = ("CONFIRMED_DESIGN", "PROPOSED_DESIGN", "EXPERIMENTAL_FIXTURE")


@dataclass(frozen=True)
class CombatDesignToolExecution:
    """Tool observation plus the combat-design record IDs returned to the Agent."""

    observation: Mapping[str, Any]
    audit: ToolAuditEntry
    allowed_source_ids: frozenset[str] = frozenset()
    source_types: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "observation", MappingProxyType(dict(self.observation)))
        object.__setattr__(self, "allowed_source_ids", frozenset(self.allowed_source_ids))
        object.__setattr__(self, "source_types", MappingProxyType(dict(self.source_types)))


class CombatDesignToolbox:
    """Opt-in, deterministic Agent tools for the formal combat-design catalog."""

    tool_definitions = (
        ToolDefinition(
            "get_combat_design",
            "Retrieve one combat-design record by stable ID, including its design and experiment status.",
            {
                "type": "object",
                "properties": {"record_id": {"type": "string", "minLength": 1}},
                "required": ["record_id"],
                "additionalProperties": False,
            },
        ),
        ToolDefinition(
            "search_combat_design",
            "Search registered combat-design records; experimental fixtures remain labeled as experiments.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1},
                    "category": {"type": "string", "enum": list(_CATEGORIES)},
                    "design_status": {
                        "type": "string",
                        "enum": list(_DESIGN_STATUSES),
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        ToolDefinition(
            "list_combat_design",
            "List combat-design records by category and optional design status.",
            {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": list(_CATEGORIES)},
                    "design_status": {
                        "type": "string",
                        "enum": list(_DESIGN_STATUSES),
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["category"],
                "additionalProperties": False,
            },
        ),
    )
    allowed_tools = frozenset(definition.name for definition in tool_definitions)

    def __init__(self, catalog: CombatDesignCatalog | None = None) -> None:
        self._catalog = catalog or load_combat_design_catalog()

    def execute(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any],
        round_number: int = 1,
    ) -> CombatDesignToolExecution:
        """Execute one fixed-schema read without changing catalog or production state."""

        if tool_name not in self.allowed_tools:
            raise AgentToolError(f"Unknown or forbidden combat-design tool: {tool_name}")
        if not isinstance(arguments, Mapping):
            raise AgentToolError("combat-design tool arguments must be an object")
        if isinstance(round_number, bool) or not isinstance(round_number, int) or round_number < 1:
            raise AgentToolError("round_number must be a positive integer")

        if tool_name == "get_combat_design":
            return self._get_record(arguments, round_number)
        if tool_name == "search_combat_design":
            return self._search_records(arguments, round_number)
        return self._list_records(arguments, round_number)

    def _get_record(
        self,
        arguments: Mapping[str, Any],
        round_number: int,
    ) -> CombatDesignToolExecution:
        if set(arguments) != {"record_id"}:
            raise AgentToolError("get_combat_design accepts only record_id")
        record_id = arguments.get("record_id")
        if not isinstance(record_id, str) or not record_id.strip():
            raise AgentToolError("get_combat_design requires a non-empty record_id")

        record = self._catalog.get(record_id)
        if record is None:
            return self._execution(
                "get_combat_design",
                arguments,
                round_number,
                {"status": "not_found", "record_id": record_id},
                (),
            )
        return self._execution(
            "get_combat_design",
            arguments,
            round_number,
            {"status": "ok", "result": record},
            (record,),
        )

    def _search_records(
        self,
        arguments: Mapping[str, Any],
        round_number: int,
    ) -> CombatDesignToolExecution:
        allowed = {"query", "category", "design_status", "limit"}
        if "query" not in arguments or not set(arguments) <= allowed:
            raise AgentToolError(
                "search_combat_design accepts query and optional category, design_status, and limit"
            )
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise AgentToolError("search_combat_design query must be a non-empty string")

        options = self._catalog_options(arguments)
        try:
            records = self._catalog.search(query, **options)
        except ValueError as error:
            raise AgentToolError(str(error)) from error
        return self._execution(
            "search_combat_design",
            arguments,
            round_number,
            {"status": "ok", "results": list(records)},
            records,
        )

    def _list_records(
        self,
        arguments: Mapping[str, Any],
        round_number: int,
    ) -> CombatDesignToolExecution:
        allowed = {"category", "design_status", "limit"}
        if "category" not in arguments or not set(arguments) <= allowed:
            raise AgentToolError(
                "list_combat_design accepts category and optional design_status and limit"
            )
        options = self._catalog_options(arguments)
        try:
            records = self._catalog.list_records(**options)
        except ValueError as error:
            raise AgentToolError(str(error)) from error
        return self._execution(
            "list_combat_design",
            arguments,
            round_number,
            {"status": "ok", "results": list(records)},
            records,
        )

    @staticmethod
    def _catalog_options(arguments: Mapping[str, Any]) -> dict[str, Any]:
        options: dict[str, Any] = {}
        for key in ("category", "design_status"):
            value = arguments.get(key)
            if value is not None:
                if not isinstance(value, str):
                    raise AgentToolError(f"{key} must be a string")
                options[key] = value

        limit = arguments.get("limit", 10)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise AgentToolError("limit must be an integer from 1 to 20")
        options["limit"] = limit
        return options

    @staticmethod
    def _execution(
        tool_name: str,
        arguments: Mapping[str, Any],
        round_number: int,
        observation: Mapping[str, Any],
        records: tuple[Mapping[str, Any], ...],
    ) -> CombatDesignToolExecution:
        record_ids = frozenset(
            str(record["id"]) for record in records if isinstance(record.get("id"), str)
        )
        source_types = {
            str(record["id"]): str(record["record_type"])
            for record in records
            if isinstance(record.get("id"), str)
            and isinstance(record.get("record_type"), str)
        }
        audit = ToolAuditEntry(
            round_number,
            tool_name,
            dict(arguments),
            "allowed",
        )
        return CombatDesignToolExecution(observation, audit, record_ids, source_types)


__all__ = ["CombatDesignToolExecution", "CombatDesignToolbox"]
