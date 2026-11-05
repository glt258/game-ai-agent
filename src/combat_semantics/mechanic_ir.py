"""Bounded declarative combat mechanics and a deterministic event interpreter.

The interpreter is an authoring and verification aid, not a real-time game
runtime. It evaluates typed events, conditions, state/resource operations and
bounded scheduled effects without executing model-authored code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from typing import Annotated, Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

MECHANIC_PROGRAM_PROPOSAL_V1 = "generic_mechanic_proposal_v1"
MECHANIC_PROGRAM_V1 = "generic_mechanic_program_v1"

MECHANIC_CONDITION_ALLOWED_FIELDS: dict[str, frozenset[str]] = {
    "all": frozenset({"conditions"}),
    "any": frozenset({"conditions"}),
    "not": frozenset({"conditions"}),
    "event_type": frozenset({"expected_event_type"}),
    "resource_compare": frozenset({"resource_id", "comparison", "literal_value", "parameter_id", "actor_scope"}),
    "state_exists": frozenset({"state_id", "actor_scope"}),
    "state_count_compare": frozenset({"state_id", "comparison", "literal_value", "parameter_id", "actor_scope"}),
    "sequence_length_compare": frozenset({"state_id", "comparison", "literal_value", "parameter_id", "actor_scope"}),
    "identity_match": frozenset({"identity_key", "expected_value", "actor_scope"}),
    "skill_slot": frozenset({"expected_skill_slot", "actor_scope"}),
    "skill_mode": frozenset({"expected_mode_id", "actor_scope"}),
    "skill_category": frozenset({"expected_skill_category", "actor_scope"}),
    "event_parameter_compare": frozenset({"parameter_key", "comparison", "literal_value", "parameter_id"}),
    "event_parameter_match": frozenset({"parameter_key", "comparison", "expected_value"}),
    "computed_value_match": frozenset({"computed_value_key", "expected_value"}),
    "computed_value_compare": frozenset({"computed_value_key", "comparison", "literal_value", "parameter_id"}),
    "target_match": frozenset({"expected_target_id", "actor_scope"}),
    "time_since_event": frozenset({"reference_event_type", "comparison", "literal_value", "parameter_id"}),
    "event_order": frozenset({"earlier_event_type", "later_event_type", "maximum_gap_parameter_id"}),
    "source_actor_match": frozenset({"actor_scope", "expected_actor_id"}),
    "qualification_available": frozenset({"state_id", "actor_scope"}),
    "reaction_evidence": frozenset({"reaction_rule_id", "reaction_rule_version"}),
    "constellation_level_at_least": frozenset({"minimum_level", "actor_scope"}),
    "cooldown_ready": frozenset({"expected_skill_slot", "actor_scope"}),
}

MECHANIC_CONDITION_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "all": frozenset({"conditions"}),
    "any": frozenset({"conditions"}),
    "not": frozenset({"conditions"}),
    "event_type": frozenset({"expected_event_type"}),
    "resource_compare": frozenset({"resource_id", "comparison"}),
    "state_exists": frozenset({"state_id"}),
    "state_count_compare": frozenset({"state_id", "comparison"}),
    "sequence_length_compare": frozenset({"state_id", "comparison"}),
    "identity_match": frozenset({"identity_key", "expected_value", "actor_scope"}),
    "skill_slot": frozenset({"expected_skill_slot", "actor_scope"}),
    "skill_mode": frozenset({"expected_mode_id", "actor_scope"}),
    "skill_category": frozenset({"expected_skill_category", "actor_scope"}),
    "event_parameter_compare": frozenset({"parameter_key", "comparison"}),
    "event_parameter_match": frozenset({"parameter_key", "comparison", "expected_value"}),
    "computed_value_match": frozenset({"computed_value_key", "expected_value"}),
    "computed_value_compare": frozenset({"computed_value_key", "comparison"}),
    "target_match": frozenset({"expected_target_id", "actor_scope"}),
    "time_since_event": frozenset({"reference_event_type", "comparison"}),
    "event_order": frozenset({"earlier_event_type", "later_event_type"}),
    "source_actor_match": frozenset({"actor_scope", "expected_actor_id"}),
    "qualification_available": frozenset({"state_id"}),
    "reaction_evidence": frozenset({"reaction_rule_id", "reaction_rule_version"}),
    "constellation_level_at_least": frozenset({"minimum_level", "actor_scope"}),
    "cooldown_ready": frozenset({"expected_skill_slot", "actor_scope"}),
}


def mechanic_condition_allowed_fields(operator: str) -> frozenset[str]:
    """Return the optional operands accepted by the condition validator."""

    return MECHANIC_CONDITION_ALLOWED_FIELDS.get(operator, frozenset())


def mechanic_condition_required_fields(operator: str) -> frozenset[str]:
    """Return the conditional operands enforced by the MechanicCondition validator."""

    return MECHANIC_CONDITION_REQUIRED_FIELDS.get(operator, frozenset())


MECHANIC_OPERATION_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "resource_delta": frozenset({"resource_id", "amount_parameter_id", "direction"}),
    "state_create": frozenset({"state_id", "source_field"}),
    "state_replace": frozenset({"state_id", "source_field"}),
    "state_refresh": frozenset({"state_id"}),
    "state_increment": frozenset({"state_id", "amount_parameter_id"}),
    "state_decrement": frozenset({"state_id", "amount_parameter_id"}),
    "sequence_append": frozenset({"state_id", "source_field"}),
    "sequence_read": frozenset({"state_id", "amount_parameter_id", "output_key"}),
    "sequence_consume": frozenset({"state_id"}),
    "records_append": frozenset({"state_id", "source_field"}),
    "records_read": frozenset({"state_id", "amount_parameter_id", "output_key"}),
    "records_consume": frozenset({"state_id"}),
    "state_clear": frozenset({"state_id"}),
    "target_bind": frozenset({"state_id", "source_field"}),
    "target_transfer": frozenset({"state_id", "source_field"}),
    "qualification_consume": frozenset({"state_id"}),
    "emit_effect": frozenset({"effect"}),
    "schedule_effect": frozenset({"schedule"}),
    "cancel_schedule": frozenset({"schedule_id"}),
    "cooldown_start": frozenset({"skill_slot", "amount_parameter_id"}),
    "cooldown_adjust": frozenset({"skill_slot", "amount_parameter_id", "direction"}),
    "window_adjust": frozenset({"state_id", "amount_parameter_id", "direction"}),
    "qualification_transfer": frozenset({"state_id", "recipient_field"}),
    "resource_read": frozenset({"resource_id", "output_key"}),
    "state_read": frozenset({"state_id", "output_key"}),
    "resource_set": frozenset({"resource_id", "computed_value_key"}),
    "state_set": frozenset({"state_id", "computed_value_key"}),
}
MECHANIC_OPERATION_OPTIONAL_FIELDS: dict[str, frozenset[str]] = {
    "sequence_consume": frozenset({"amount_parameter_id"}),
    "records_consume": frozenset({"amount_parameter_id"}),
}


def mechanic_operation_allowed_fields(operation: str) -> frozenset[str]:
    """Return the exact fields enforced by the operation-shape validator."""

    return (
        MECHANIC_OPERATION_REQUIRED_FIELDS.get(operation, frozenset())
        | MECHANIC_OPERATION_OPTIONAL_FIELDS.get(operation, frozenset())
        | frozenset({"operation_id", "operation"})
    )


def mechanic_operation_required_fields(operation: str) -> frozenset[str]:
    """Return the mandatory operands enforced by the operation validator."""

    return MECHANIC_OPERATION_REQUIRED_FIELDS.get(operation, frozenset())

MechanicEventType = Literal[
    "skill_used",
    "direct_hit",
    "damage_settled",
    "resource_changed",
    "state_changed",
    "actor_switched",
    "support_switch",
    "reaction",
    "time_advanced",
    "target_invalidated",
    "object_invalidated",
    "scheduled",
]
MechanicSkillSlot = Literal[
    "basic_attack", "passive", "e", "q", "support", "r"
]
MECHANIC_SKILL_SLOT_IDS = get_args(MechanicSkillSlot)
MechanicStateType = Literal[
    "boolean",
    "counter",
    "ordered_sequence",
    "bounded_records",
    "target_mark",
    "qualification",
    "window",
]
MechanicParameterUnit = Literal[
    "count", "milliseconds", "seconds", "percent_atk", "flat", "resource_units", "ratio"
]
MechanicScalar = StrictStr | StrictInt | StrictFloat | StrictBool
MechanicKey = Annotated[
    str,
    Field(pattern=r"^[a-z][a-z0-9_]{1,63}$", min_length=2, max_length=64),
]
NumericParameter = Annotated[Decimal, Field(max_digits=12, decimal_places=4)]


@dataclass(frozen=True)
class ResourceId:
    """A resource reference resolved against the resource namespace."""

    value: str


@dataclass(frozen=True)
class StateId:
    """A state reference resolved against the state namespace."""

    value: str


@dataclass(frozen=True)
class SkillSlotId:
    """A stable skill-slot reference, distinct from an arbitrary string ID."""

    value: MechanicSkillSlot


@dataclass(frozen=True)
class DamageParameterId:
    """A parameter reference resolved against declared mechanic parameters."""

    value: str


class MechanicReferenceError(ValueError):
    """A typed mechanic reference is missing or belongs to another namespace."""

    def __init__(self, reason_code: str, identifier: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.identifier = identifier


@dataclass(frozen=True)
class MechanicSymbolTable:
    """Resolve wire IDs into domain-specific references before compilation.

    WHY: the JSON contract stores identifiers as strings for portability, but a
    compiler must never infer that a Resource ID is a State ID (or vice versa)
    from an action's generic ``reference_id`` field.
    """

    resource_ids: frozenset[str]
    state_ids: frozenset[str]
    parameter_ids: frozenset[str]
    skill_slots: frozenset[str] = frozenset(MECHANIC_SKILL_SLOT_IDS)

    @classmethod
    def build(
        cls,
        *,
        resource_ids: set[str] | frozenset[str],
        state_ids: set[str] | frozenset[str],
        parameter_ids: set[str] | frozenset[str] = frozenset(),
    ) -> "MechanicSymbolTable":
        return cls(
            resource_ids=frozenset(resource_ids),
            state_ids=frozenset(state_ids),
            parameter_ids=frozenset(parameter_ids),
        )

    def resolve_resource(self, identifier: str) -> ResourceId:
        if identifier in self.resource_ids and identifier in self.state_ids:
            raise MechanicReferenceError("MECHANIC_ID_NAMESPACE_COLLISION", identifier)
        if identifier not in self.resource_ids:
            reason = "STATE_ID_USED_AS_RESOURCE" if identifier in self.state_ids else "UNKNOWN_RESOURCE"
            raise MechanicReferenceError(reason, identifier)
        return ResourceId(identifier)

    def resolve_state(self, identifier: str) -> StateId:
        if identifier in self.state_ids and identifier in self.resource_ids:
            raise MechanicReferenceError("MECHANIC_ID_NAMESPACE_COLLISION", identifier)
        if identifier not in self.state_ids:
            reason = "RESOURCE_ID_USED_AS_STATE" if identifier in self.resource_ids else "UNKNOWN_STATE"
            raise MechanicReferenceError(reason, identifier)
        return StateId(identifier)

    def resolve_parameter(self, identifier: str) -> DamageParameterId:
        if identifier not in self.parameter_ids:
            raise MechanicReferenceError("UNKNOWN_PARAMETER", identifier)
        return DamageParameterId(identifier)

    def resolve_skill_slot(self, value: str) -> SkillSlotId:
        if value not in self.skill_slots:
            raise MechanicReferenceError("UNKNOWN_SKILL_SLOT", value)
        return SkillSlotId(value)  # type: ignore[arg-type]

MAX_MECHANIC_RULES = 24
MAX_MECHANIC_STATES = 16
MAX_MECHANIC_PARAMETERS = 32
MAX_MECHANIC_MODIFIERS = 48
MAX_OPERATIONS_PER_RULE = 8
MAX_CONDITION_DEPTH = 8
MAX_EXTERNAL_EVENTS = 300
MAX_DERIVED_EVENTS = 300
MAX_STATE_RECORDS = 256
MAX_SCHEDULED_EFFECTS = 128
MAX_DERIVED_DEPTH = 16
MAX_SIMULATION_TIME_MS = 600_000
MAX_TRACE_RECORDS = 2_000
MAX_MECHANIC_RULE_TRIGGERS = 32

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MechanicEventSourceV1(_StrictModel):
    """Provenance carried by input and derived events."""

    actor_id: str | None = None
    skill_slot: MechanicSkillSlot | None = None
    skill_mode_id: str | None = Field(default=None, min_length=1, max_length=100)
    source_action_id: str | None = None
    target_id: str | None = None
    cause_event_id: str | None = None
    cause_damage_id: str | None = None


class MechanicEventV1(_StrictModel):
    """A logical event with stable identity, time, source and bounded data."""

    event_id: Annotated[str, Field(min_length=1, max_length=100)]
    event_type: MechanicEventType
    at_ms: int = Field(ge=0, le=MAX_SIMULATION_TIME_MS)
    source: MechanicEventSourceV1 = Field(default_factory=MechanicEventSourceV1)
    parameters: dict[str, MechanicScalar] = Field(default_factory=dict, max_length=24)
    replacement_target_id: str | None = Field(default=None, max_length=100)
    skill_level: int | None = Field(default=None, ge=1, le=15)
    skill_levels: dict[MechanicSkillSlot, int] = Field(default_factory=dict, max_length=6)
    sequence: int = Field(default=0, ge=0, le=MAX_EXTERNAL_EVENTS + MAX_DERIVED_EVENTS)
    derived_depth: int = Field(default=0, ge=0, le=MAX_DERIVED_DEPTH)
    evidence_status: Literal["unverified", "validated"] = "unverified"
    provenance_status: Literal["scenario_only", "simulator_accepted"] = "scenario_only"
    resource_deltas: dict[MechanicKey, NumericParameter] = Field(default_factory=dict, max_length=8)

    @model_validator(mode="after")
    def validate_event_parameters(self) -> "MechanicEventV1":
        for key, value in self.parameters.items():
            if not _IDENTIFIER.fullmatch(key):
                raise ValueError("event parameter names must be stable identifiers")
            if isinstance(value, float) and not isfinite(value):
                raise ValueError("event parameters must be finite")
        if any(level < 1 or level > 15 for level in self.skill_levels.values()):
            raise ValueError("event skill levels must be between 1 and 15")
        if self.event_type != "reaction" and self.evidence_status == "validated":
            raise ValueError("only reaction events may carry validated reaction evidence")
        return self

    @model_validator(mode="after")
    def validate_source_identity(self) -> "MechanicEventV1":
        requires_action = self.event_type in {
            "skill_used", "direct_hit", "damage_settled", "support_switch"
        }
        if requires_action and (
            not self.source.actor_id or not self.source.skill_slot
            or not self.source.source_action_id
        ):
            raise ValueError("action events require actor, skill slot, and source_action_id")
        if self.source.skill_mode_id is not None and self.source.skill_slot is None:
            raise ValueError("mode-qualified events require a skill slot")
        if self.event_type in {"direct_hit", "damage_settled"} and not self.source.target_id:
            raise ValueError("hit and damage events require target_id")
        return self


class MechanicParameterSpecV1(_StrictModel):
    """Stage B declaration for a numeric target that Stage C must fill."""

    parameter_id: MechanicKey
    unit: MechanicParameterUnit
    purpose: str = Field(min_length=1, max_length=120)
    growth_scaled: bool = False
    skill_slot: MechanicSkillSlot | None = None

    @model_validator(mode="after")
    def validate_growth_source(self) -> "MechanicParameterSpecV1":
        if self.growth_scaled and self.skill_slot is None:
            raise ValueError("growth-scaled mechanic parameters require a skill slot")
        if self.growth_scaled and self.unit not in {"percent_atk", "flat", "ratio"}:
            raise ValueError("only damage-like or ratio parameters may use skill growth scaling")
        if not self.growth_scaled and self.skill_slot is not None:
            raise ValueError("non-growth mechanic parameters cannot declare a skill slot")
        return self


class MechanicStateSpecV1(_StrictModel):
    """A bounded state shape and its lifecycle, independent of character names."""

    state_id: MechanicKey
    state_type: MechanicStateType
    lifecycle: Literal["persistent", "timed", "event_bound"] = "persistent"
    capacity_parameter_id: MechanicKey | None = None
    duration_parameter_id: MechanicKey | None = None
    expires_on_event: MechanicEventType | None = None
    overflow_policy: Literal["reject", "drop_oldest"] = "reject"
    retain_source: bool = True
    owner_scope: Literal["source", "owner", "target", "legacy_global"] = "source"

    @model_validator(mode="after")
    def validate_lifecycle(self) -> "MechanicStateSpecV1":
        if self.lifecycle == "timed":
            if self.duration_parameter_id is None or self.expires_on_event is not None:
                raise ValueError("timed states require duration_parameter_id only")
        elif self.lifecycle == "event_bound":
            if self.expires_on_event is None or self.duration_parameter_id is not None:
                raise ValueError("event-bound states require expires_on_event only")
        elif self.duration_parameter_id is not None or self.expires_on_event is not None:
            raise ValueError("persistent states cannot declare an expiry")
        if self.state_type in {"counter", "ordered_sequence", "bounded_records"}:
            if self.capacity_parameter_id is None:
                raise ValueError("bounded collection states require capacity_parameter_id")
        elif self.capacity_parameter_id is not None:
            raise ValueError("only count and collection states may declare a capacity")
        if self.overflow_policy == "drop_oldest" and self.state_type not in {
            "ordered_sequence", "bounded_records"
        }:
            raise ValueError("drop_oldest is valid only for bounded collections")
        return self


class MechanicConditionV1(_StrictModel):
    """Finite condition AST; operator-specific fields are validated below."""

    operator: Literal[
        "all", "any", "not", "event_type", "resource_compare", "state_exists",
        "state_count_compare", "sequence_length_compare", "identity_match",
        "skill_slot", "skill_mode", "skill_category", "event_parameter_compare", "event_parameter_match", "target_match", "time_since_event", "event_order",
        "computed_value_match", "computed_value_compare", "source_actor_match", "qualification_available", "reaction_evidence",
        "constellation_level_at_least", "cooldown_ready",
    ]
    conditions: list["MechanicConditionV1"] = Field(default_factory=list, max_length=8)
    expected_event_type: MechanicEventType | None = None
    resource_id: MechanicKey | None = None
    state_id: MechanicKey | None = None
    comparison: Literal["eq", "ne", "lt", "lte", "gt", "gte"] | None = None
    literal_value: MechanicScalar | None = None
    parameter_id: MechanicKey | None = None
    identity_key: MechanicKey | None = None
    expected_value: str | None = Field(default=None, max_length=100)
    expected_actor_id: str | None = Field(default=None, max_length=100)
    actor_scope: Literal["source", "owner", "target", "other", "any"] | None = None
    expected_skill_slot: MechanicSkillSlot | None = None
    expected_mode_id: str | None = Field(default=None, min_length=1, max_length=100)
    expected_skill_category: Literal["basic_attack", "passive_trigger", "direct_action", "support_switch", "reaction"] | None = None
    parameter_key: MechanicKey | None = None
    computed_value_key: MechanicKey | None = None
    expected_target_id: str | None = Field(default=None, max_length=100)
    reference_event_type: MechanicEventType | None = None
    earlier_event_type: MechanicEventType | None = None
    later_event_type: MechanicEventType | None = None
    maximum_gap_parameter_id: MechanicKey | None = None
    reaction_rule_id: MechanicKey | None = None
    reaction_rule_version: str | None = Field(default=None, max_length=64)
    minimum_level: int | None = Field(default=None, ge=1, le=6)

    @model_validator(mode="after")
    def validate_operator_fields(self) -> "MechanicConditionV1":
        allowed = mechanic_condition_allowed_fields(self.operator)
        provided = {
            name for name in self.model_fields_set - {"operator"}
            if getattr(self, name) is not None
            and not (name == "conditions" and not self.conditions)
        }
        if provided - allowed:
            raise ValueError("condition contains fields not allowed by its operator")
        required = mechanic_condition_required_fields(self.operator)
        if any(getattr(self, name) is None for name in required):
            raise ValueError(f"{self.operator} condition is missing a required operand")
        if self.operator in {"all", "any"} and not self.conditions:
            raise ValueError(f"{self.operator} requires at least one nested condition")
        if self.operator == "not" and len(self.conditions) != 1:
            raise ValueError("not requires exactly one nested condition")
        if self.operator not in {"all", "any", "not"} and self.conditions:
            raise ValueError("atomic conditions cannot contain nested conditions")
        if self.operator == "event_parameter_match" and self.comparison not in {"eq", "ne"}:
            raise ValueError("event parameter string match supports eq or ne only")
        if self.operator in {"resource_compare", "state_count_compare", "sequence_length_compare", "time_since_event", "event_parameter_compare", "computed_value_compare"}:
            has_literal = "literal_value" in provided
            has_parameter = self.parameter_id is not None
            if has_literal == has_parameter:
                raise ValueError("numeric conditions require exactly one literal or parameter reference")
            if has_literal and isinstance(self.literal_value, bool):
                raise ValueError("numeric condition literal cannot be boolean")
            if has_literal and not isinstance(self.literal_value, (int, float)):
                raise ValueError("numeric condition literal must be a number")
            if self.operator == "event_parameter_compare" and not self.parameter_key:
                raise ValueError("event parameter comparison requires a parameter key")
            if self.operator != "event_parameter_compare" and self.parameter_key is not None:
                raise ValueError("only event parameter comparison accepts a parameter key")
            if self.operator == "time_since_event":
                if has_literal and (not isinstance(self.literal_value, int) or self.literal_value < 0):
                    raise ValueError("time-since-event literal must be non-negative integer milliseconds")
                if has_parameter and self.parameter_id is None:
                    raise ValueError("time-since-event condition requires a parameter reference")
        elif "literal_value" in provided or self.parameter_id is not None:
            raise ValueError("this condition does not accept a numeric operand")
        return self


class MechanicConditionBindingV1(_StrictModel):
    condition_id: MechanicKey
    expression: MechanicConditionV1


class MechanicEffectV1(_StrictModel):
    effect_id: MechanicKey
    effect_type: Literal[
        "damage", "additional_damage", "numeric_modifier", "heal", "shield",
        "resource_delta", "state_apply", "state_consume", "followup",
        "qualification", "cooldown_adjust",
    ]
    target: Literal["source", "target", "owner", "next_actor", "team", "all_enemies"]
    amount_parameter_id: MechanicKey | None = None
    unit: MechanicParameterUnit | None = None
    resource_id: MechanicKey | None = None
    state_id: MechanicKey | None = None
    direction: Literal["gain", "spend", "increase", "decrease"] | None = None
    once_per_source_action: bool = True

    @model_validator(mode="after")
    def validate_effect_amount(self) -> "MechanicEffectV1":
        requires_amount = self.effect_type in {
            "damage", "additional_damage", "numeric_modifier", "heal", "shield",
            "resource_delta", "cooldown_adjust",
        }
        if requires_amount and (self.amount_parameter_id is None or self.unit is None):
            raise ValueError("numeric effects require a parameter ID and unit")
        if not requires_amount and (self.amount_parameter_id is not None or self.unit is not None):
            raise ValueError("non-numeric effects cannot declare a numeric amount")
        if self.effect_type == "resource_delta" and self.resource_id is None:
            raise ValueError("resource_delta effects require a resource ID")
        if self.effect_type == "resource_delta" and self.direction is None:
            raise ValueError("resource_delta effects require a gain or spend direction")
        if self.effect_type == "resource_delta" and self.direction not in {"gain", "spend"}:
            raise ValueError("resource_delta direction must be gain or spend")
        if self.effect_type == "cooldown_adjust" and self.direction not in {"increase", "decrease"}:
            raise ValueError("cooldown_adjust effects require an increase or decrease direction")
        if self.effect_type in {"state_apply", "state_consume", "qualification"} and self.state_id is None:
            raise ValueError(f"{self.effect_type} effects require a state ID")
        if self.effect_type != "resource_delta" and self.resource_id is not None:
            raise ValueError("only resource_delta effects accept a resource ID")
        if self.effect_type not in {"resource_delta", "cooldown_adjust"} and self.direction is not None:
            raise ValueError("this effect does not accept a direction")
        if self.effect_type not in {"state_apply", "state_consume", "qualification"} and self.state_id is not None:
            raise ValueError("this effect does not accept a state ID")
        return self


class MechanicScheduleV1(_StrictModel):
    """One bounded one-shot future effect, ordered by time then insertion ID."""

    schedule_id: MechanicKey
    mode: Literal["relative_delay", "absolute_time", "on_event"]
    delay_parameter_id: MechanicKey | None = None
    absolute_time_parameter_id: MechanicKey | None = None
    trigger_event_type: MechanicEventType | None = None
    expires_after_parameter_id: MechanicKey | None = None
    cancel_on_event_types: list[MechanicEventType] = Field(default_factory=list, max_length=8)
    effect: MechanicEffectV1

    @model_validator(mode="after")
    def validate_timing(self) -> "MechanicScheduleV1":
        fields = {
            name for name in self.model_fields_set
            if getattr(self, name) is not None
            and not (name == "cancel_on_event_types" and not self.cancel_on_event_types)
        }
        required_by_mode = {
            "relative_delay": {"delay_parameter_id"},
            "absolute_time": {"absolute_time_parameter_id"},
            "on_event": {"trigger_event_type", "expires_after_parameter_id"},
        }
        allowed_by_mode = {
            "relative_delay": {"delay_parameter_id", "expires_after_parameter_id", "cancel_on_event_types"},
            "absolute_time": {"absolute_time_parameter_id", "expires_after_parameter_id", "cancel_on_event_types"},
            "on_event": {"trigger_event_type", "expires_after_parameter_id", "cancel_on_event_types"},
        }
        if not required_by_mode[self.mode].issubset(fields):
            raise ValueError(f"{self.mode} scheduler mode is missing a required time operand")
        timing_fields = {
            "delay_parameter_id", "absolute_time_parameter_id", "trigger_event_type",
            "expires_after_parameter_id", "cancel_on_event_types",
        }
        if (fields & timing_fields) - allowed_by_mode[self.mode]:
            raise ValueError(f"{self.mode} scheduler mode contains incompatible time operands")
        if len(set(self.cancel_on_event_types)) != len(self.cancel_on_event_types):
            raise ValueError("cancel_on_event_types must be unique")
        return self


class MechanicOperationV1(_StrictModel):
    """A finite operation vocabulary with an explicit operand per operation."""

    operation_id: MechanicKey
    operation: Literal[
        "resource_delta", "state_create", "state_replace", "state_refresh", "state_increment", "state_decrement",
        "sequence_append", "sequence_read", "sequence_consume", "records_append", "records_read", "records_consume", "state_clear",
        "target_bind", "target_transfer", "qualification_consume", "emit_effect",
        "schedule_effect", "cancel_schedule", "cooldown_start", "cooldown_adjust", "window_adjust",
        "qualification_transfer", "resource_read", "state_read", "resource_set", "state_set",
    ]
    resource_id: MechanicKey | None = None
    state_id: MechanicKey | None = None
    amount_parameter_id: MechanicKey | None = None
    direction: Literal["gain", "spend", "increase", "decrease"] | None = None
    source_field: Literal[
        "event_id", "event_type", "event_time_ms", "source_actor_id", "source_skill_slot",
        "source_action_id", "target_id", "replacement_target_id", "cause_event_id",
        "cause_damage_id", "event_value",
    ] | None = None
    effect: MechanicEffectV1 | None = None
    schedule: MechanicScheduleV1 | None = None
    schedule_id: MechanicKey | None = None
    skill_slot: MechanicSkillSlot | None = None
    output_key: MechanicKey | None = None
    computed_value_key: MechanicKey | None = None
    recipient_field: Literal["target_id", "replacement_target_id", "next_actor_id"] | None = None

    @model_validator(mode="after")
    def validate_operation_shape(self) -> "MechanicOperationV1":
        required = mechanic_operation_required_fields(self.operation)
        allowed = mechanic_operation_allowed_fields(self.operation)
        provided = {
            name for name in self.model_fields_set
            if getattr(self, name) is not None
        }
        if provided - allowed:
            raise ValueError(f"{self.operation} contains incompatible operands")
        if any(getattr(self, name) is None for name in required):
            raise ValueError(f"{self.operation} is missing a required operand")
        if self.operation == "resource_delta" and self.direction not in {"gain", "spend"}:
            raise ValueError("resource_delta direction must be gain or spend")
        if self.operation in {"cooldown_adjust", "window_adjust"} and self.direction not in {"increase", "decrease"}:
            raise ValueError(f"{self.operation} direction must be increase or decrease")
        return self


class MechanicRuleV1(_StrictModel):
    rule_id: MechanicKey
    event_type: MechanicEventType
    conditions: list[MechanicConditionBindingV1] = Field(default_factory=list, max_length=8)
    operations: list[MechanicOperationV1] = Field(min_length=1, max_length=MAX_OPERATIONS_PER_RULE)
    actor_scope: Literal["any", "owner", "other"] = "any"
    priority: int = Field(default=0, ge=-100, le=100)
    dedupe_scope: Literal["event", "source_action", "source_action_target", "none"] = "event"
    max_triggers: int = Field(
        default=MAX_MECHANIC_RULE_TRIGGERS,
        ge=1,
        le=MAX_MECHANIC_RULE_TRIGGERS,
    )

    @model_validator(mode="after")
    def validate_condition_ids(self) -> "MechanicRuleV1":
        ids = [item.condition_id for item in self.conditions]
        if len(set(ids)) != len(ids):
            raise ValueError("condition IDs must be unique within a rule")
        operation_ids = [item.operation_id for item in self.operations]
        if len(set(operation_ids)) != len(operation_ids):
            raise ValueError("operation IDs must be unique within a rule")
        return self


class MechanicCapabilityGapV1(_StrictModel):
    """Human-readable, non-executable mechanism content retained for review."""

    gap_id: MechanicKey
    intent: str = Field(min_length=1, max_length=240)
    missing_primitive: str = Field(min_length=1, max_length=80)
    represented_part: str = Field(min_length=1, max_length=160)
    unrepresented_part: str = Field(min_length=1, max_length=160)
    affects_numeric_simulation: bool
    requires_human_input: bool
    recommended_extension: str = Field(min_length=1, max_length=180)
    affected_mechanisms: list[str] = Field(default_factory=list, max_length=8)
    feature_id: str | None = None
    rule_id: str | None = None
    field_path: str | None = None
    evidence: list[str] = Field(default_factory=list, max_length=8)


class MechanicFeatureBindingV1(_StrictModel):
    """Bind one feature to operations and, when shared, unique replay expectations."""

    feature_id: MechanicKey
    rule_id: MechanicKey
    operation_ids: list[MechanicKey] = Field(min_length=1, max_length=8)
    acceptance_expectation_ids: list[MechanicKey] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_binding_identifiers(self) -> "MechanicFeatureBindingV1":
        if len(set(self.operation_ids)) != len(self.operation_ids):
            raise ValueError("feature binding operation IDs must be unique")
        if len(set(self.acceptance_expectation_ids)) != len(self.acceptance_expectation_ids):
            raise ValueError("feature binding expectation IDs must be unique")
        return self


class MechanicProgramProposalV1(_StrictModel):
    """Optional Stage B generic program; Stage A remains free to invent concepts."""

    schema_version: Literal["generic_mechanic_proposal_v1"] = "generic_mechanic_proposal_v1"
    states: list[MechanicStateSpecV1] = Field(default_factory=list, max_length=MAX_MECHANIC_STATES)
    parameters: list[MechanicParameterSpecV1] = Field(default_factory=list, max_length=MAX_MECHANIC_PARAMETERS)
    rules: list[MechanicRuleV1] = Field(default_factory=list, max_length=MAX_MECHANIC_RULES)
    capability_gaps: list[MechanicCapabilityGapV1] = Field(default_factory=list, max_length=16)
    represented_feature_ids: list[MechanicKey] = Field(default_factory=list, max_length=24)
    feature_bindings: list[MechanicFeatureBindingV1] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def validate_internal_references(self) -> "MechanicProgramProposalV1":
        issues = validate_mechanic_program_structure(self)
        if issues:
            raise ValueError("; ".join(issues[:12]))
        if len(set(self.represented_feature_ids)) != len(self.represented_feature_ids):
            raise ValueError("represented_feature_ids must be unique")
        return self


class MechanicResourceV1(_StrictModel):
    resource_id: MechanicKey
    cap: float | None = Field(default=None, ge=0, le=1_000_000)
    accumulates: bool = True

    @model_validator(mode="after")
    def validate_capacity(self) -> "MechanicResourceV1":
        if not self.accumulates and self.cap is not None:
            raise ValueError("non-accumulating resources cannot declare a cap")
        return self


class MechanicRuleModifierV1(_StrictModel):
    modifier_id: MechanicKey
    constellation_id: Literal["C1", "C2", "C3", "C4", "C5", "C6"]
    rule_id: MechanicKey
    operation: Literal[
        "set_parameter", "add_parameter", "multiply_parameter",
        "replace_condition", "add_condition", "add_operation", "set_trigger_limit",
    ]
    parameter_id: MechanicKey | None = None
    value: NumericParameter | None = None
    condition_id: MechanicKey | None = None
    condition: MechanicConditionV1 | None = None
    operation_definition: MechanicOperationV1 | None = None
    trigger_limit: int | None = Field(default=None, ge=1, le=32)

    @model_validator(mode="after")
    def validate_modifier_shape(self) -> "MechanicRuleModifierV1":
        required = {
            "set_parameter": {"parameter_id", "value"},
            "add_parameter": {"parameter_id", "value"},
            "multiply_parameter": {"parameter_id", "value"},
            "replace_condition": {"condition_id", "condition"},
            "add_condition": {"condition_id", "condition"},
            "add_operation": {"operation_definition"},
            "set_trigger_limit": {"trigger_limit"},
        }[self.operation]
        if any(getattr(self, field) is None for field in required):
            raise ValueError(f"{self.operation} mechanic modifier is missing an operand")
        allowed = required | {"modifier_id", "constellation_id", "rule_id", "operation"}
        provided = {
            name for name in self.model_fields_set
            if getattr(self, name) is not None
        }
        if provided - allowed:
            raise ValueError(f"{self.operation} mechanic modifier contains incompatible operands")
        if self.operation == "multiply_parameter" and self.value is not None and self.value < 0:
            raise ValueError("mechanic parameter multiplier must be non-negative")
        return self


class MechanicProgramV1(_StrictModel):
    """Compiled generic rule program embedded in, and versioned within, SkillKit V2."""

    schema_version: Literal["generic_mechanic_program_v1"] = "generic_mechanic_program_v1"
    owner_actor_id: Annotated[str, Field(min_length=1, max_length=100)]
    states: list[MechanicStateSpecV1] = Field(default_factory=list, max_length=MAX_MECHANIC_STATES)
    parameters: dict[MechanicKey, NumericParameter] = Field(default_factory=dict, max_length=MAX_MECHANIC_PARAMETERS)
    parameter_units: dict[MechanicKey, MechanicParameterUnit] = Field(default_factory=dict, max_length=MAX_MECHANIC_PARAMETERS)
    parameter_level_scaling: dict[MechanicKey, list[NumericParameter]] = Field(default_factory=dict, max_length=MAX_MECHANIC_PARAMETERS)
    parameter_skill_slots: dict[MechanicKey, MechanicSkillSlot] = Field(default_factory=dict, max_length=MAX_MECHANIC_PARAMETERS)
    resources: list[MechanicResourceV1] = Field(default_factory=list, max_length=8)
    rules: list[MechanicRuleV1] = Field(default_factory=list, max_length=MAX_MECHANIC_RULES)
    constellation_modifiers: list[MechanicRuleModifierV1] = Field(default_factory=list, max_length=MAX_MECHANIC_MODIFIERS)
    capability_gaps: list[MechanicCapabilityGapV1] = Field(default_factory=list, max_length=16)
    represented_feature_ids: list[MechanicKey] = Field(default_factory=list, max_length=24)
    feature_bindings: list[MechanicFeatureBindingV1] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def validate_compiled_program(self) -> "MechanicProgramV1":
        if set(self.parameter_units) != set(self.parameters):
            raise ValueError("every compiled mechanic parameter must have exactly one unit")
        for parameter_id, value in self.parameters.items():
            if value < 0:
                raise ValueError("compiled mechanic parameters must be non-negative")
            if self.parameter_units[parameter_id] in {"count", "milliseconds"} and value != value.to_integral_value():
                raise ValueError(f"{parameter_id} must be an integer for its declared unit")
        for parameter_id, levels in self.parameter_level_scaling.items():
            if parameter_id not in self.parameters:
                raise ValueError("parameter growth curve has no base numeric target")
            if len(levels) != 15:
                raise ValueError("mechanic parameter curves must contain effective levels 1–15")
            if self.parameter_units[parameter_id] in {"count", "milliseconds"} and any(
                item != item.to_integral_value() for item in levels
            ):
                raise ValueError(f"{parameter_id} growth values must be integral for its declared unit")
        if set(self.parameter_skill_slots) - set(self.parameter_level_scaling):
            raise ValueError("parameter skill slot requires a parameter level curve")
        refs = MechanicProgramProposalV1(
            states=self.states,
            parameters=[
                MechanicParameterSpecV1(
                    parameter_id=parameter_id,
                    unit=self.parameter_units[parameter_id],
                    purpose=parameter_id,
                    growth_scaled=parameter_id in self.parameter_level_scaling,
                    skill_slot=self.parameter_skill_slots.get(parameter_id),
                )
                for parameter_id in self.parameters
            ],
            rules=self.rules,
            capability_gaps=self.capability_gaps,
            represented_feature_ids=self.represented_feature_ids,
            feature_bindings=self.feature_bindings,
        )
        issues = validate_mechanic_program_structure(refs, resource_ids={item.resource_id for item in self.resources})
        if issues:
            raise ValueError("; ".join(issues[:12]))
        rule_ids = {item.rule_id for item in self.rules}
        parameter_ids = set(self.parameters)
        modifier_ids = [item.modifier_id for item in self.constellation_modifiers]
        if len(set(modifier_ids)) != len(modifier_ids):
            raise ValueError("mechanic constellation modifier IDs must be unique")
        conflicting_targets: set[tuple[str, str, str]] = set()
        for modifier in self.constellation_modifiers:
            if modifier.rule_id not in rule_ids:
                raise ValueError("mechanic constellation modifier references an unknown rule")
            if modifier.parameter_id is not None and modifier.parameter_id not in parameter_ids:
                raise ValueError("mechanic constellation modifier references an unknown parameter")
            if modifier.operation in {"set_parameter", "add_parameter", "multiply_parameter"}:
                target_key = modifier.parameter_id or ""
            elif modifier.operation in {"replace_condition", "add_condition"}:
                target_key = modifier.condition_id or ""
            elif modifier.operation == "add_operation":
                target_key = modifier.operation_definition.operation_id if modifier.operation_definition else ""
            else:
                target_key = "trigger_limit"
            conflict_key = (modifier.constellation_id, modifier.rule_id, target_key)
            if conflict_key in conflicting_targets:
                raise ValueError("mechanic constellation modifiers conflict on one stable target")
            conflicting_targets.add(conflict_key)

        # Validate the maximum-level rule set too: every declared modifier must
        # resolve without relying on modifier-array positions or implicit data.
        modified_rules = {item.rule_id: item.model_copy(deep=True) for item in self.rules}
        for modifier in sorted(
            self.constellation_modifiers,
            key=lambda item: (int(item.constellation_id[1:]), item.modifier_id),
        ):
            rule = modified_rules[modifier.rule_id]
            if modifier.operation == "replace_condition":
                target_index = next(
                    (index for index, item in enumerate(rule.conditions) if item.condition_id == modifier.condition_id),
                    None,
                )
                if target_index is None:
                    raise ValueError("mechanic constellation modifier references an unknown condition")
                rule.conditions[target_index] = MechanicConditionBindingV1(
                    condition_id=modifier.condition_id,
                    expression=modifier.condition,
                )
            elif modifier.operation == "add_condition":
                if any(item.condition_id == modifier.condition_id for item in rule.conditions):
                    raise ValueError("mechanic constellation modifier duplicates a condition ID")
                rule.conditions.append(MechanicConditionBindingV1(
                    condition_id=modifier.condition_id,
                    expression=modifier.condition,
                ))
            elif modifier.operation == "add_operation":
                rule.operations.append(modifier.operation_definition)
        modified_refs = MechanicProgramProposalV1(
            states=self.states,
            parameters=refs.parameters,
            rules=list(modified_rules.values()),
            capability_gaps=self.capability_gaps,
            represented_feature_ids=self.represented_feature_ids,
            feature_bindings=self.feature_bindings,
        )
        modified_issues = validate_mechanic_program_structure(
            modified_refs,
            resource_ids={item.resource_id for item in self.resources},
        )
        if modified_issues:
            raise ValueError("; ".join(modified_issues[:12]))
        return self


def validate_mechanic_program_structure(
    program: MechanicProgramProposalV1,
    *,
    resource_ids: set[str] | None = None,
) -> list[str]:
    """Validate references and bounded recursion without inspecting world data."""

    issues: list[str] = []
    state_ids = [item.state_id for item in program.states]
    parameter_ids = [item.parameter_id for item in program.parameters]
    rule_ids = [item.rule_id for item in program.rules]
    gap_ids = [item.gap_id for item in program.capability_gaps]
    if len(state_ids) != len(set(state_ids)):
        issues.append("MECHANIC_STATE_ID_DUPLICATE")
    if len(parameter_ids) != len(set(parameter_ids)):
        issues.append("MECHANIC_PARAMETER_ID_DUPLICATE")
    if len(rule_ids) != len(set(rule_ids)):
        issues.append("MECHANIC_RULE_ID_DUPLICATE")
    if len(gap_ids) != len(set(gap_ids)):
        issues.append("MECHANIC_GAP_ID_DUPLICATE")
    states = set(state_ids)
    parameters = set(parameter_ids)
    units = {item.parameter_id: item.unit for item in program.parameters}
    resources = resource_ids
    symbols = MechanicSymbolTable.build(
        resource_ids=resources or set(),
        state_ids=states,
        parameter_ids=parameters,
    )
    if resources is not None:
        issues.extend(
            f"states.{state_id}:MECHANIC_ID_NAMESPACE_COLLISION"
            for state_id in sorted(states.intersection(resources))
        )
    schedules: dict[str, MechanicScheduleV1] = {}
    effect_ids: set[str] = set()

    def check_reference(kind: str, identifier: str, path: str) -> None:
        if kind == "resource" and resources is None:
            return
        try:
            if kind == "resource":
                symbols.resolve_resource(identifier)
            elif kind == "state":
                symbols.resolve_state(identifier)
            else:
                symbols.resolve_parameter(identifier)
        except MechanicReferenceError as error:
            issues.append(f"{path}:{error.reason_code}:{identifier}")

    def check_condition(condition: MechanicConditionV1, depth: int, path: str) -> None:
        if depth > MAX_CONDITION_DEPTH:
            issues.append(f"{path}:CONDITION_DEPTH_LIMIT")
            return
        if condition.state_id:
            check_reference("state", condition.state_id, path)
        if condition.resource_id and resources is not None:
            check_reference("resource", condition.resource_id, path)
        if condition.parameter_id:
            check_reference("parameter", condition.parameter_id, path)
        if condition.expected_skill_slot:
            try:
                symbols.resolve_skill_slot(condition.expected_skill_slot)
            except MechanicReferenceError as error:
                issues.append(f"{path}:{error.reason_code}:{condition.expected_skill_slot}")
        if condition.parameter_id:
            expected_units = {
                "resource_compare": {"resource_units"},
                "state_count_compare": {"count"},
                "sequence_length_compare": {"count"},
                "time_since_event": {"milliseconds", "seconds"},
                "event_parameter_compare": {units.get(condition.parameter_id)},
            }.get(condition.operator)
            if expected_units and units.get(condition.parameter_id) not in expected_units:
                issues.append(f"{path}:PARAMETER_UNIT_INVALID:{condition.parameter_id}")
        if condition.maximum_gap_parameter_id and condition.maximum_gap_parameter_id not in parameters:
            issues.append(f"{path}:UNKNOWN_PARAMETER:{condition.maximum_gap_parameter_id}")
        if condition.maximum_gap_parameter_id and units.get(condition.maximum_gap_parameter_id) not in {"milliseconds", "seconds"}:
            issues.append(f"{path}:EVENT_GAP_UNIT_INVALID:{condition.maximum_gap_parameter_id}")
        for index, nested in enumerate(condition.conditions):
            check_condition(nested, depth + 1, f"{path}.conditions[{index}]")

    def check_schedule(schedule: MechanicScheduleV1, path: str) -> bool:
        previous_schedule = schedules.get(schedule.schedule_id)
        if previous_schedule is not None and previous_schedule != schedule:
            issues.append(f"{path}:SCHEDULE_ID_CONFLICT:{schedule.schedule_id}")
            return False
        if previous_schedule is None:
            schedules[schedule.schedule_id] = schedule
        for parameter_id in (
            schedule.delay_parameter_id,
            schedule.absolute_time_parameter_id,
            schedule.expires_after_parameter_id,
            schedule.effect.amount_parameter_id,
        ):
            if parameter_id and parameter_id not in parameters:
                issues.append(f"{path}:UNKNOWN_PARAMETER:{parameter_id}")
        if schedule.delay_parameter_id and units.get(schedule.delay_parameter_id) not in {"milliseconds", "seconds"}:
            issues.append(f"{path}:SCHEDULE_DELAY_UNIT_INVALID")
        if schedule.absolute_time_parameter_id and units.get(schedule.absolute_time_parameter_id) != "milliseconds":
            issues.append(f"{path}:SCHEDULE_ABSOLUTE_TIME_UNIT_INVALID")
        if schedule.expires_after_parameter_id and units.get(schedule.expires_after_parameter_id) not in {"milliseconds", "seconds"}:
            issues.append(f"{path}:SCHEDULE_EXPIRY_UNIT_INVALID")
        check_effect(schedule.effect, path)
        return previous_schedule == schedule

    def check_effect(effect: MechanicEffectV1, path: str) -> None:
        parameter_id = effect.amount_parameter_id
        if parameter_id and parameter_id in units and units[parameter_id] != effect.unit:
            issues.append(f"{path}:EFFECT_UNIT_MISMATCH:{parameter_id}")
        if effect.resource_id and resources is not None:
            check_reference("resource", effect.resource_id, path)
        if effect.state_id:
            check_reference("state", effect.state_id, path)

    def check_unit(parameter_id: str | None, allowed_units: set[str], path: str) -> None:
        if parameter_id and parameter_id in units and units[parameter_id] not in allowed_units:
            issues.append(f"{path}:PARAMETER_UNIT_INVALID:{parameter_id}")

    for state in program.states:
        for parameter_id in (state.capacity_parameter_id, state.duration_parameter_id):
            if parameter_id and parameter_id not in parameters:
                issues.append(f"states.{state.state_id}:UNKNOWN_PARAMETER:{parameter_id}")
        check_unit(state.capacity_parameter_id, {"count"}, f"states.{state.state_id}")
        check_unit(state.duration_parameter_id, {"milliseconds", "seconds"}, f"states.{state.state_id}")
    operation_claims: dict[tuple[str, str], list[MechanicFeatureBindingV1]] = {}
    feature_ids: set[str] = set()
    rules_by_id = {rule.rule_id: rule for rule in program.rules}
    for binding in program.feature_bindings:
        target = rules_by_id.get(binding.rule_id)
        valid_operations = {op.operation_id for op in target.operations} if target else set()
        if binding.feature_id in feature_ids or not set(binding.operation_ids).issubset(valid_operations):
            issues.append(f"features.{binding.feature_id}:INVALID_FEATURE_BINDING")
        feature_ids.add(binding.feature_id)
        for operation_id in binding.operation_ids:
            key = (binding.rule_id, operation_id)
            operation_claims.setdefault(key, []).append(binding)
    for (rule_id, operation_id), bindings in operation_claims.items():
        if len(bindings) < 2:
            continue
        expectation_ids = [
            expectation_id
            for binding in bindings
            for expectation_id in binding.acceptance_expectation_ids
        ]
        if any(not binding.acceptance_expectation_ids for binding in bindings):
            issues.append(
                f"rules.{rule_id}.{operation_id}:SHARED_OPERATION_EXPECTATION_IDS_REQUIRED"
            )
        if len(expectation_ids) != len(set(expectation_ids)):
            issues.append(
                f"rules.{rule_id}.{operation_id}:SHARED_OPERATION_EXPECTATION_IDS_NOT_DISTINCT"
            )
    for rule in program.rules:
        operation_ids = [item.operation_id for item in rule.operations]
        if len(operation_ids) != len(set(operation_ids)):
            issues.append(f"rules.{rule.rule_id}:OPERATION_ID_DUPLICATE")
        for condition in rule.conditions:
            check_condition(condition.expression, 1, f"rules.{rule.rule_id}.{condition.condition_id}")
        for operation in rule.operations:
            path = f"rules.{rule.rule_id}.{operation.operation_id}"
            if operation.state_id:
                check_reference("state", operation.state_id, path)
            if operation.resource_id and resources is not None:
                check_reference("resource", operation.resource_id, path)
            if operation.skill_slot:
                try:
                    symbols.resolve_skill_slot(operation.skill_slot)
                except MechanicReferenceError as error:
                    issues.append(f"{path}:{error.reason_code}:{operation.skill_slot}")
            for parameter_id in (operation.amount_parameter_id,):
                if parameter_id and parameter_id not in parameters:
                    check_reference("parameter", parameter_id, path)
            if operation.operation in {"state_increment", "state_decrement", "sequence_consume", "sequence_read", "records_read", "records_consume"}:
                check_unit(operation.amount_parameter_id, {"count"}, path)
            elif operation.operation in {"cooldown_start", "cooldown_adjust", "window_adjust"}:
                check_unit(operation.amount_parameter_id, {"seconds", "milliseconds"}, path)
            elif operation.operation == "resource_delta":
                check_unit(operation.amount_parameter_id, {"resource_units"}, path)
            if operation.operation == "cooldown_start" and operation.amount_parameter_id in units and units[operation.amount_parameter_id] == "milliseconds":
                issues.append(f"{path}:COOLDOWN_START_REQUIRES_SECONDS")
            if operation.effect and operation.effect.amount_parameter_id:
                if operation.effect.amount_parameter_id not in parameters:
                    issues.append(f"{path}:UNKNOWN_PARAMETER:{operation.effect.amount_parameter_id}")
            if operation.effect:
                if operation.effect.effect_id in effect_ids:
                    issues.append(f"{path}:EFFECT_ID_DUPLICATE:{operation.effect.effect_id}")
                effect_ids.add(operation.effect.effect_id)
                check_effect(operation.effect, path)
            if operation.schedule:
                same_schedule_reuse = check_schedule(operation.schedule, path)
                if operation.schedule.effect.effect_id in effect_ids and not same_schedule_reuse:
                    issues.append(f"{path}:EFFECT_ID_DUPLICATE:{operation.schedule.effect.effect_id}")
                if not same_schedule_reuse:
                    effect_ids.add(operation.schedule.effect.effect_id)
                check_effect(operation.schedule.effect, path)
    for rule in program.rules:
        for operation in rule.operations:
            if operation.operation == "cancel_schedule" and operation.schedule_id not in schedules:
                issues.append(f"rules.{rule.rule_id}.{operation.operation_id}:UNKNOWN_SCHEDULE:{operation.schedule_id}")
    return issues


def condition_depth(condition: MechanicConditionV1) -> int:
    if not condition.conditions:
        return 1
    return 1 + max(condition_depth(item) for item in condition.conditions)

