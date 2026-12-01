"""Versioned, compact model contract for Planner naming decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from ..naming_design import (
    CharacterNameKind,
    CharacterNamingDesignV1,
    NamingDesignError,
    NamingQualityObservationV1,
    validate_character_naming_design,
)

NAMING_PROPOSAL_V2_VERSION = "naming_proposal_v2"

_ROOT_FIELDS = frozenset(
    {
        "proposal_version",
        "candidates",
        "selected_candidate_index",
        "selection_rationale",
        "rejected_candidates",
    }
)
_REQUIRED_ROOT_FIELDS = frozenset(
    {"proposal_version", "candidates", "selected_candidate_index"}
)
_CANDIDATE_FIELDS = frozenset(
    {"name", "identity_kind", "identity_rationale", "form", "tradeoffs"}
)
_REQUIRED_CANDIDATE_FIELDS = frozenset({"name", "identity_kind"})
_REJECTION_FIELDS = frozenset({"candidate_index", "reason"})
_REQUIRED_REJECTION_FIELDS = frozenset({"candidate_index"})
_OMITTED_FORMAL_CANDIDATE_FIELDS = (
    "cultural_inspiration",
    "phonetic_rationale",
    "character_alignment",
)


def naming_proposal_v2_schema() -> dict[str, Any]:
    """Return the sole Provider-facing Naming Proposal schema used by Planner V2."""

    text = {"type": "string"}
    candidate_properties = {
        "name": {"type": "string", "minLength": 1, "pattern": r"\S"},
        "identity_kind": {
            "type": "string",
            "enum": [kind.value for kind in CharacterNameKind],
        },
        "identity_rationale": dict(text),
        "form": dict(text),
        "tradeoffs": dict(text),
    }
    rejection_properties = {
        "candidate_index": {"type": "integer", "minimum": 1, "maximum": 5},
        "reason": dict(text),
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "proposal_version": {
                "type": "string",
                "enum": [NAMING_PROPOSAL_V2_VERSION],
            },
            "candidates": {
                "type": "array",
                "minItems": 3,
                "maxItems": 5,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": candidate_properties,
                    "required": sorted(_REQUIRED_CANDIDATE_FIELDS),
                },
            },
            "selected_candidate_index": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
            },
            "selection_rationale": dict(text),
            "rejected_candidates": {
                "type": "array",
                "maxItems": 5,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": rejection_properties,
                    "required": sorted(_REQUIRED_REJECTION_FIELDS),
                },
            },
        },
        "required": sorted(_REQUIRED_ROOT_FIELDS),
    }


def validate_naming_proposal_v2(
    value: object,
    *,
    user_texts: Sequence[str],
    canon_names: Sequence[str],
    reference_names: Sequence[str],
    occupation_context: Sequence[str] = (),
) -> CharacterNamingDesignV1:
    """Resolve compact model references, then apply the existing strict Naming rules."""

    root = _require_mapping(value, "character_naming")
    _check_fields(
        root,
        path="character_naming",
        required=_REQUIRED_ROOT_FIELDS,
        allowed=_ROOT_FIELDS,
    )
    if root["proposal_version"] != NAMING_PROPOSAL_V2_VERSION:
        raise NamingDesignError(
            "unsupported Naming Proposal version",
            reason_code="naming_proposal_version_unsupported",
            field_path="character_naming.proposal_version",
            validation_rule_id="NAMING.PROPOSAL_VERSION",
        )

    raw_candidates = _require_sequence(root["candidates"], "character_naming.candidates")
    if not 3 <= len(raw_candidates) <= 5:
        raise NamingDesignError(
            "Naming Proposal must contain three to five candidates",
            reason_code="naming_candidate_count_invalid",
            field_path="character_naming.candidates",
            validation_rule_id="NAMING.CANDIDATE_COUNT",
        )

    candidate_records: list[dict[str, Any]] = []
    review_required: dict[str, str] = {}
    for index, raw_candidate in enumerate(raw_candidates, start=1):
        path = f"character_naming.candidates[{index - 1}]"
        candidate = _require_mapping(raw_candidate, path)
        _check_fields(
            candidate,
            path=path,
            required=_REQUIRED_CANDIDATE_FIELDS,
            allowed=_CANDIDATE_FIELDS,
        )
        candidate_id = f"candidate_{index}"
        candidate_records.append(
            {
                "candidate_id": candidate_id,
                "name": candidate["name"],
                "identity_kind": candidate["identity_kind"],
                "identity_rationale": candidate.get("identity_rationale", ""),
                "naming_style": candidate.get("form", ""),
                "cultural_inspiration": "",
                "phonetic_rationale": "",
                "character_alignment": "",
                "tradeoffs": candidate.get("tradeoffs", ""),
            }
        )
        candidate_review_fields = {
            "identity_rationale": candidate.get("identity_rationale"),
            "naming_style": candidate.get("form"),
            "tradeoffs": candidate.get("tradeoffs"),
            **{field: None for field in _OMITTED_FORMAL_CANDIDATE_FIELDS},
        }
        for field, explanation in candidate_review_fields.items():
            if not isinstance(explanation, str) or not explanation.strip():
                review_required[
                    f"character_naming.candidates[{index - 1}].{field}"
                ] = (
                    f"The compact Naming Proposal did not provide {field}; "
                    "human review remains required."
                )

    selected_index = _require_candidate_index(
        root["selected_candidate_index"],
        field_path="character_naming.selected_candidate_index",
        candidate_count=len(candidate_records),
    )

    selection_rationale = root.get("selection_rationale", "")
    if not isinstance(selection_rationale, str):
        raise NamingDesignError(
            "selection_rationale must be a string when provided",
            reason_code="naming_selection_rationale_type_invalid",
            field_path="character_naming.selection_rationale",
            validation_rule_id="NAMING.TEXT_TYPE",
        )
    if selection_rationale.strip():
        selection_reasons = [selection_rationale]
    else:
        selection_reasons = []
        review_required["character_naming.selection_reasons"] = (
            "The compact Naming Proposal did not provide a selection rationale; "
            "human review remains required."
        )

    raw_rejections = root.get("rejected_candidates", ())
    rejection_values = _require_sequence(
        raw_rejections, "character_naming.rejected_candidates"
    )
    if len(rejection_values) > 5:
        raise NamingDesignError(
            "Naming Proposal rejection list exceeds its bound",
            reason_code="naming_rejection_limit_exceeded",
            field_path="character_naming.rejected_candidates",
            validation_rule_id="NAMING.REJECTION_LIMIT",
        )

    rejected_records: list[dict[str, str]] = []
    seen_references: set[int] = set()
    for index, raw_rejection in enumerate(rejection_values):
        path = f"character_naming.rejected_candidates[{index}]"
        rejection = _require_mapping(raw_rejection, path)
        _check_fields(
            rejection,
            path=path,
            required=_REQUIRED_REJECTION_FIELDS,
            allowed=_REJECTION_FIELDS,
        )
        candidate_index = _require_candidate_index(
            rejection["candidate_index"],
            field_path=f"{path}.candidate_index",
            candidate_count=len(candidate_records),
        )
        if candidate_index == selected_index:
            raise NamingDesignError(
                "the selected candidate cannot also be listed as rejected",
                reason_code="naming_selected_candidate_rejected",
                field_path=f"{path}.candidate_index",
                validation_rule_id="NAMING.REJECTION_REFERENCE",
            )
        if candidate_index in seen_references:
            raise NamingDesignError(
                "rejection references must be unique",
                reason_code="naming_rejection_reference_duplicate",
                field_path=f"{path}.candidate_index",
                validation_rule_id="NAMING.REJECTION_REFERENCE_UNIQUE",
            )
        seen_references.add(candidate_index)
        referenced_candidate = candidate_records[candidate_index - 1]
        reason = rejection.get("reason", "")
        if not isinstance(reason, str):
            raise NamingDesignError(
                "rejection reason must be a string when provided",
                reason_code="naming_rejection_reason_type_invalid",
                field_path=f"{path}.reason",
                validation_rule_id="NAMING.TEXT_TYPE",
            )
        rejected_records.append(
            {
                "candidate_id": referenced_candidate["candidate_id"],
                "name": referenced_candidate["name"],
                "reason": reason,
            }
        )
        if not reason.strip():
            review_required[
                f"character_naming.rejected_candidates[{index}].reason"
            ] = "No rejection reason was supplied; human review remains required."

    normalized = {
        "candidates": candidate_records,
        "selected_candidate_id": f"candidate_{selected_index}",
        "selection_reasons": selection_reasons,
        "rejected_candidates": rejected_records,
    }
    naming = validate_character_naming_design(
        normalized,
        user_texts=user_texts,
        canon_names=canon_names,
        reference_names=reference_names,
        occupation_context=occupation_context,
    )
    return _retain_unresolved_review(naming, review_required)


def _require_mapping(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise NamingDesignError(
            "Naming Proposal field must be an object",
            reason_code="naming_object_type_invalid",
            field_path=path,
            validation_rule_id="NAMING.OBJECT_TYPE",
        )
    return value


def _require_sequence(value: object, path: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise NamingDesignError(
            "Naming Proposal field must be an array",
            reason_code="naming_array_type_invalid",
            field_path=path,
            validation_rule_id="NAMING.ARRAY_TYPE",
        )
    return value


def _check_fields(
    value: Mapping[str, Any], *, path: str, required: set[str] | frozenset[str], allowed: set[str] | frozenset[str]
) -> None:
    keys = set(value)
    missing = required - keys
    extra = keys - allowed
    if not missing and not extra:
        return
    missing_names = tuple(sorted(str(name) for name in missing))
    extra_names = tuple(sorted(str(name) for name in extra))
    first_field = (missing_names or extra_names or ("",))[0]
    raise NamingDesignError(
        "Naming Proposal object has missing or unsupported fields",
        reason_code="naming_object_fields_invalid",
        field_path=f"{path}.{first_field}" if first_field else path,
        validation_rule_id="NAMING.OBJECT_FIELDS",
        missing_fields=missing_names,
        extra_fields=extra_names,
    )


def _require_candidate_index(value: object, *, field_path: str, candidate_count: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= candidate_count:
        raise NamingDesignError(
            "candidate reference does not resolve to one proposal candidate",
            reason_code="naming_candidate_reference_invalid",
            field_path=field_path,
            validation_rule_id=(
                "NAMING.SELECTED_CANDIDATE"
                if field_path.endswith("selected_candidate_index")
                else "NAMING.REJECTION_REFERENCE"
            ),
        )
    return value


def _retain_unresolved_review(
    naming: CharacterNamingDesignV1, review_required: Mapping[str, str]
) -> CharacterNamingDesignV1:
    """Promote omissions to explicit human review without fabricating prose."""

    if not review_required:
        return naming
    observations: list[NamingQualityObservationV1] = []
    seen: set[str] = set()
    for observation in naming.quality_observations:
        message = review_required.get(observation.dimension)
        if message is None:
            observations.append(observation)
            continue
        observations.append(
            replace(observation, status="REVIEW_REQUIRED", observation=message)
        )
        seen.add(observation.dimension)
    for dimension, message in review_required.items():
        if dimension not in seen:
            observations.append(
                NamingQualityObservationV1(
                    dimension=dimension,
                    status="REVIEW_REQUIRED",
                    observation=message,
                )
            )
    return replace(naming, quality_observations=tuple(observations))


__all__ = [
    "NAMING_PROPOSAL_V2_VERSION",
    "naming_proposal_v2_schema",
    "validate_naming_proposal_v2",
]
