"""Compact, provider-independent concept-search contracts for Phase 4."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any

from agents.response_contracts import (
    CHARACTER_CONCEPT_SEARCH_JSON_SCHEMA,
    CHARACTER_CONCEPT_SEED_JSON_SCHEMA,
    CHARACTER_CONCEPT_SELECTION_JSON_SCHEMA,
)

from .character_plan_v2 import CharacterPlanV2Source

_CONCEPT_FIELDS = frozenset(
    {
        "concept_id",
        "one_line_identity",
        "dramatic_axis",
        "character_contradiction",
        "player_hook",
        "relationship_axis",
        "gameplay_fantasy",
        "bias_rule",
        "visual_anchor",
        "differentiation_basis",
        "major_risk",
    }
)
_DIVERSITY_AXES = (
    "dramatic_axis",
    "character_contradiction",
    "relationship_axis",
    "gameplay_fantasy",
    "bias_rule",
    "visual_anchor",
)


class CharacterConceptSeedStatus(str, Enum):
    PROPOSED = "PROPOSED"
    SELECTED = "SELECTED"
    REJECTED = "REJECTED"


_ALLOWED_CONCEPT_SEARCH_ROOT_KEYS = frozenset({"concepts", "resolved_intent"})
_SAFE_CONTRACT_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_SENSITIVE_CONTRACT_KEY_RE = re.compile(
    r"authorization|api_?key|secret|password|token|credential|cookie|private_key",
    re.IGNORECASE,
)


def _sanitize_diagnostic_key(raw_key: object) -> str:
    if (
        isinstance(raw_key, str)
        and _SAFE_CONTRACT_KEY_RE.fullmatch(raw_key)
        and not _SENSITIVE_CONTRACT_KEY_RE.search(raw_key)
    ):
        return raw_key
    return "<redacted>"


def _json_value_type_name(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return "array"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    return type(value).__name__


def inspect_concept_search_response_shape(
    value: object,
    *,
    contract_reason: str,
    stage: str = "concept_search",
    response_mode: str | None = None,
    candidate_missing_fields: Sequence[str] = (),
    candidate_extra_fields: Sequence[object] = (),
) -> dict[str, Any]:
    """Build sanitized, content-free shape diagnostics for Concept Search responses."""

    top_level_type = _json_value_type_name(value)
    if isinstance(value, Mapping):
        has_concepts = "concepts" in value
        has_resolved_intent = "resolved_intent" in value
        known_keys = tuple(
            key for key in ("concepts", "resolved_intent") if key in value
        )
        missing_required_keys = () if has_concepts else ("concepts",)
        extra_raw_keys = [
            key
            for key in value
            if key not in _ALLOWED_CONCEPT_SEARCH_ROOT_KEYS
        ]
        unknown_key_count: int | None = len(extra_raw_keys)
        extra_fields = tuple(
            sorted(
                _sanitize_diagnostic_key(key)
                for key in extra_raw_keys[:12]
            )
        )
        raw_concepts = value.get("concepts") if has_concepts else None
        concept_count = (
            len(raw_concepts)
            if isinstance(raw_concepts, Sequence)
            and not isinstance(raw_concepts, (str, bytes))
            else None
        )
    else:
        has_concepts = False
        has_resolved_intent = False
        known_keys = ()
        missing_required_keys = ("concepts",)
        unknown_key_count = None
        extra_fields = ()
        concept_count = None

    diagnostics: dict[str, Any] = {
        "stage": stage,
        "response_mode": response_mode,
        "contract_reason": contract_reason,
        "top_level_type": top_level_type,
        "known_fields_present": {
            "concepts": has_concepts,
            "resolved_intent": has_resolved_intent,
        },
        "known_keys": list(known_keys),
        "missing_required_keys": list(missing_required_keys),
        "concept_count": concept_count,
        "unknown_key_count": unknown_key_count,
        "extra_fields": list(extra_fields),
    }
    if candidate_missing_fields:
        diagnostics["candidate_missing_fields"] = [
            _sanitize_diagnostic_key(item) for item in tuple(candidate_missing_fields)[:16]
        ]
    if candidate_extra_fields:
        raw_extra = tuple(candidate_extra_fields)
        diagnostics["candidate_unknown_key_count"] = len(raw_extra)
        diagnostics["candidate_extra_fields"] = sorted(
            _sanitize_diagnostic_key(item) for item in raw_extra[:12]
        )
    return diagnostics


class CharacterConceptV2Error(ValueError):
    """Raised when concept search or selection violates its contract."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "concept_response_contract_invalid",
        field_path: str | None = None,
        contract_diagnostics: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.field_path = field_path
        self.response_format: str | None = None
        self.failed_phase: str | None = None
        self.model_invocations: tuple[object, ...] = ()
        self.contract_diagnostics: dict[str, Any] | None = (
            dict(contract_diagnostics)
            if isinstance(contract_diagnostics, Mapping)
            else None
        )


def _text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CharacterConceptV2Error(
            f"{field_name} must be a non-empty string",
            reason_code="concept_field_invalid",
            field_path=field_name,
        )
    return value.strip()


def _strings(value: object, field_name: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise CharacterConceptV2Error(
            f"{field_name} must be an array of strings",
            reason_code="concept_field_invalid",
            field_path=field_name,
        )
    result: list[str] = []
    for item in value:
        cleaned = _text(item, f"{field_name}[]")
        if cleaned not in result:
            result.append(cleaned)
    if not result:
        raise CharacterConceptV2Error(
            f"{field_name} must not be empty",
            reason_code="concept_field_invalid",
            field_path=field_name,
        )
    return tuple(result)


def _mapping(value: object, field_name: str, *, field_path: str | None = None) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CharacterConceptV2Error(
            f"{field_name} must be an object",
            reason_code="concept_field_invalid",
            field_path=field_path,
        )
    return value


@dataclass(frozen=True)
class CharacterConceptSeedV2:
    """One thin creative direction; it is never Canon or roster data."""

    concept_id: str
    one_line_identity: str
    dramatic_axis: str
    character_contradiction: str
    player_hook: str
    relationship_axis: str
    gameplay_fantasy: str
    visual_anchor: str
    differentiation_basis: tuple[str, ...]
    major_risk: str
    # One describable individual bias: the personal rule this character shifts
    # reality with. It is optional here so proposals persisted before the field
    # existed stay readable, but the provider contract always requires it.
    bias_rule: str = ""
    status: CharacterConceptSeedStatus = CharacterConceptSeedStatus.PROPOSED
    source: CharacterPlanV2Source = field(
        default=CharacterPlanV2Source.PLANNER_PROPOSAL,
        init=False,
    )

    def __post_init__(self) -> None:
        for field_name in _CONCEPT_FIELDS - {"differentiation_basis"}:
            value = getattr(self, field_name)
            if field_name == "bias_rule" and isinstance(value, str) and not value.strip():
                # COMPAT: proposals saved before the bias slot existed keep
                # loading; the provider contract rejects an empty bias instead.
                continue
            object.__setattr__(self, field_name, _text(value, field_name))
        object.__setattr__(
            self,
            "differentiation_basis",
            _strings(self.differentiation_basis, "differentiation_basis"),
        )
        try:
            status = self.status if isinstance(self.status, CharacterConceptSeedStatus) else CharacterConceptSeedStatus(self.status)
        except (TypeError, ValueError) as error:
            raise CharacterConceptV2Error("status is invalid") from error
        object.__setattr__(self, "status", status)
        if self.source is not CharacterPlanV2Source.PLANNER_PROPOSAL:
            raise CharacterConceptV2Error("concept seed source must be PLANNER_PROPOSAL")

    @classmethod
    def from_provider_mapping(cls, value: Mapping[str, Any]) -> "CharacterConceptSeedV2":
        data = _mapping(value, "concept seed", field_path="concepts")
        if set(data) != _CONCEPT_FIELDS:
            unknown = sorted(set(data) - _CONCEPT_FIELDS)
            missing = sorted(_CONCEPT_FIELDS - set(data))
            raise CharacterConceptV2Error(
                f"concept seed fields are invalid; missing={missing}, unknown={unknown}",
                reason_code="concept_candidate_invalid",
                field_path="concepts",
                contract_diagnostics={
                    "candidate_missing_fields": [
                        _sanitize_diagnostic_key(item) for item in missing[:16]
                    ],
                    "candidate_unknown_key_count": len(unknown),
                    "candidate_extra_fields": [
                        _sanitize_diagnostic_key(item) for item in unknown[:12]
                    ],
                },
            )
        return cls(**{field_name: data[field_name] for field_name in _CONCEPT_FIELDS})

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CharacterConceptSeedV2":
        data = _mapping(value, "concept seed")
        allowed = _CONCEPT_FIELDS | {"status", "source"}
        unknown = set(data) - allowed
        if unknown:
            raise CharacterConceptV2Error(
                f"concept seed has unknown field(s): {sorted(unknown)}"
            )
        source = data.get("source", CharacterPlanV2Source.PLANNER_PROPOSAL)
        if source is not CharacterPlanV2Source.PLANNER_PROPOSAL:
            try:
                source = CharacterPlanV2Source(source)
            except (TypeError, ValueError) as error:
                raise CharacterConceptV2Error("concept seed source is invalid") from error
        if source is not CharacterPlanV2Source.PLANNER_PROPOSAL:
            raise CharacterConceptV2Error("concept seed source must be PLANNER_PROPOSAL")
        return cls(
            **{field_name: data[field_name] for field_name in _CONCEPT_FIELDS},
            status=data.get("status", CharacterConceptSeedStatus.PROPOSED),
        )

    def with_status(self, status: CharacterConceptSeedStatus) -> "CharacterConceptSeedV2":
        return replace(self, status=status)

    def to_provider_dict(self) -> dict[str, Any]:
        return {
            field_name: (
                list(self.differentiation_basis)
                if field_name == "differentiation_basis"
                else getattr(self, field_name)
            )
            for field_name in sorted(_CONCEPT_FIELDS)
        }

    def to_dict(self) -> dict[str, Any]:
        result = self.to_provider_dict()
        result["status"] = self.status.value
        result["source"] = self.source.value
        return result


@dataclass(frozen=True)
class CharacterConceptSelectionV2:
    """Selector decision that points to an existing seed by ID only."""

    selected_concept_id: str
    selection_reasons: tuple[str, ...]
    tradeoffs: tuple[str, ...] = ()
    preserve_elements: tuple[str, ...] = ()
    rejected_reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "selected_concept_id", _text(self.selected_concept_id, "selected_concept_id"))
        object.__setattr__(self, "selection_reasons", _strings(self.selection_reasons, "selection_reasons"))
        for field_name in ("tradeoffs", "preserve_elements", "rejected_reasons"):
            value = getattr(self, field_name)
            if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
                raise CharacterConceptV2Error(f"{field_name} must be an array")
            object.__setattr__(self, field_name, tuple(_text(item, f"{field_name}[]") for item in value))

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_concept_id": self.selected_concept_id,
            "selection_reasons": list(self.selection_reasons),
            "tradeoffs": list(self.tradeoffs),
            "preserve_elements": list(self.preserve_elements),
            "rejected_reasons": list(self.rejected_reasons),
        }


def build_character_concept_seed_schema() -> dict[str, Any]:
    return deepcopy(dict(CHARACTER_CONCEPT_SEED_JSON_SCHEMA))


def build_character_concept_search_schema() -> dict[str, Any]:
    return deepcopy(dict(CHARACTER_CONCEPT_SEARCH_JSON_SCHEMA))


def build_character_concept_selection_schema() -> dict[str, Any]:
    return deepcopy(dict(CHARACTER_CONCEPT_SELECTION_JSON_SCHEMA))


def validate_concept_seed_set(
    seeds: Sequence[CharacterConceptSeedV2],
) -> tuple[CharacterConceptSeedV2, ...]:
    result = tuple(seeds)
    if len(result) != 3:
        raise CharacterConceptV2Error(
            "Concept Search must produce exactly three seeds",
            reason_code="concept_candidate_invalid",
            field_path="concepts",
        )
    if not all(isinstance(seed, CharacterConceptSeedV2) for seed in result):
        raise CharacterConceptV2Error(
            "Concept Search returned an invalid seed",
            reason_code="concept_candidate_invalid",
            field_path="concepts",
        )
    concept_ids = [seed.concept_id for seed in result]
    if len(set(concept_ids)) != len(concept_ids):
        raise CharacterConceptV2Error(
            "Concept Search concept IDs must be unique",
            reason_code="concept_candidate_invalid",
            field_path="concepts",
        )
    distinct_axes = compute_distinct_concept_axes(result)
    if len(distinct_axes) < 3:
        raise CharacterConceptV2Error(
            "Concept seeds are insufficiently diverse across design axes",
            reason_code="concept_candidate_invalid",
            field_path="concepts",
        )
    return result


_MODIFIER_STRIP_RE = re.compile(
    r"(?:冷静|温和|克制|冷漠|暴躁|散漫|古怪|优雅|可靠|温柔|毒舌|傲娇|高冷|神秘|热情|开朗|聪明|敏锐|细心|沉稳|果断|负责|独立|坚强|善良|幽默|腹黑|冷酷|阳光|帅气|可爱|"
    r"calm|elegant|reliable|mysterious|sharp|gentle|stoic)(?:的|地|\s+)*",
    re.IGNORECASE,
)


def _substantive_axis_core(value: str) -> str:
    stripped = _MODIFIER_STRIP_RE.sub("", _normalized(value))
    return _normalized(stripped.strip("的地")) or _normalized(value)


def compute_distinct_concept_axes(
    seeds: Sequence[CharacterConceptSeedV2],
) -> tuple[str, ...]:
    """Return design axes that vary substantively rather than by modifier swaps alone."""

    return tuple(
        axis
        for axis in _DIVERSITY_AXES
        if len({_substantive_axis_core(getattr(seed, axis)) for seed in seeds}) > 1
    )


def extract_concept_search_resolved_intent(value: object) -> Mapping[str, Any] | None:
    """Return optional semantic intent emitted alongside Concept Search seeds."""

    data = _mapping(value, "Concept Search response", field_path="response")
    raw = data.get("resolved_intent")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise CharacterConceptV2Error(
            "Concept Search resolved_intent must be an object or null",
            reason_code="concept_field_invalid",
            field_path="resolved_intent",
        )
    return dict(raw)


def validate_character_concept_search_response(
    value: object,
) -> tuple[CharacterConceptSeedV2, ...]:
    if not isinstance(value, Mapping):
        raise CharacterConceptV2Error(
            "Concept Search response must be an object",
            reason_code="concept_field_invalid",
            field_path="response",
            contract_diagnostics=inspect_concept_search_response_shape(
                value, contract_reason="FIELD_TYPE_INVALID"
            ),
        )
    data = value
    if "concepts" not in data:
        raise CharacterConceptV2Error(
            "Concept Search response is missing required 'concepts' "
            "(must contain only concepts with optional resolved_intent)",
            reason_code="concept_search_missing_concepts",
            field_path="concepts",
            contract_diagnostics=inspect_concept_search_response_shape(
                value, contract_reason="MISSING_CONCEPTS"
            ),
        )
    if not set(data).issubset(_ALLOWED_CONCEPT_SEARCH_ROOT_KEYS):
        raise CharacterConceptV2Error(
            "Concept Search response must contain only concepts (with optional resolved_intent)",
            reason_code="concept_search_extra_top_level_keys",
            field_path="response",
            contract_diagnostics=inspect_concept_search_response_shape(
                value, contract_reason="EXTRA_TOP_LEVEL_KEYS"
            ),
        )
    if (
        "resolved_intent" in data
        and data["resolved_intent"] is not None
        and not isinstance(data["resolved_intent"], Mapping)
    ):
        raise CharacterConceptV2Error(
            "Concept Search resolved_intent must be an object or null",
            reason_code="concept_field_invalid",
            field_path="resolved_intent",
            contract_diagnostics=inspect_concept_search_response_shape(
                value, contract_reason="FIELD_TYPE_INVALID"
            ),
        )
    concepts = data["concepts"]
    if isinstance(concepts, (str, bytes)) or not isinstance(concepts, Sequence):
        raise CharacterConceptV2Error(
            "Concept Search concepts must be an array",
            reason_code="concept_field_invalid",
            field_path="concepts",
            contract_diagnostics=inspect_concept_search_response_shape(
                value, contract_reason="FIELD_TYPE_INVALID"
            ),
        )
    try:
        seeds = tuple(
            CharacterConceptSeedV2.from_provider_mapping(item) for item in concepts
        )
        return validate_concept_seed_set(seeds)
    except CharacterConceptV2Error as error:
        contract_reason = (
            "FIELD_TYPE_INVALID"
            if error.reason_code == "concept_field_invalid"
            else "CANDIDATE_VALIDATION_FAILED"
        )
        candidate_diag = error.contract_diagnostics or {}
        top_diag = inspect_concept_search_response_shape(
            value, contract_reason=contract_reason
        )
        for key in (
            "candidate_missing_fields",
            "candidate_unknown_key_count",
            "candidate_extra_fields",
        ):
            if key in candidate_diag:
                top_diag[key] = candidate_diag[key]
        error.contract_diagnostics = top_diag
        raise


def validate_character_concept_selection(
    value: object,
    seeds: Sequence[CharacterConceptSeedV2],
) -> CharacterConceptSelectionV2:
    valid_seeds = validate_concept_seed_set(seeds)
    data = _mapping(value, "Concept Selector response")
    allowed = {
        "selected_concept_id",
        "selection_reasons",
        "tradeoffs",
        "preserve_elements",
        "rejected_reasons",
    }
    unknown = set(data) - allowed
    if unknown or "selected_concept_id" not in data or "selection_reasons" not in data:
        raise CharacterConceptV2Error(
            f"Concept Selector response fields are invalid; unknown={sorted(unknown)}"
        )
    selection = CharacterConceptSelectionV2(
        selected_concept_id=data["selected_concept_id"],
        selection_reasons=data["selection_reasons"],
        tradeoffs=data.get("tradeoffs", ()),
        preserve_elements=data.get("preserve_elements", ()),
        rejected_reasons=data.get("rejected_reasons", ()),
    )
    if selection.selected_concept_id not in {seed.concept_id for seed in valid_seeds}:
        raise CharacterConceptV2Error(
            f"Concept Selector selected unknown concept ID: {selection.selected_concept_id}"
        )
    return selection


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


__all__ = [
    "CharacterConceptSeedStatus",
    "CharacterConceptV2Error",
    "CharacterConceptSeedV2",
    "CharacterConceptSelectionV2",
    "build_character_concept_seed_schema",
    "build_character_concept_search_schema",
    "build_character_concept_selection_schema",
    "compute_distinct_concept_axes",
    "inspect_concept_search_response_shape",
    "validate_concept_seed_set",
    "validate_character_concept_search_response",
    "validate_character_concept_selection",
]
