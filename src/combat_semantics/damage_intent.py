"""Trace evidence for a bound damage application. No hit or HP settlement occurs here."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .mechanic_ir import MechanicEventType, MechanicEventV1, MechanicSkillSlot


DamageValue = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
DamageApplicationKey = tuple[str, str, str, str | None, str, str, str]


def _intent_id(application_key: DamageApplicationKey, damage_action_id: str) -> str:
    identity = json.dumps((*application_key, damage_action_id), separators=(",", ":"))
    return f"damage_intent_v1:{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"


class DamageNumericSourceV1(BaseModel):
    """An original numeric value and the effective value used for this application."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_id: str | None = None
    source_path: str = Field(min_length=1)
    unit: Literal["percent_atk", "percent_atk_per_resource", "flat"]
    original_value: DamageValue
    effective_value: DamageValue
    modifier_ids: tuple[str, ...] = ()


class DamageSpendScalingV1(BaseModel):
    """The already committed spend and the distinct coefficient target used by V1."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operator: Literal["PER_RESOURCE_SPENT"] = "PER_RESOURCE_SPENT"
    resource_id: str
    receipt_id: str
    spend_event_id: str
    actual_spent: int = Field(ge=0)
    coefficient: DamageNumericSourceV1

    @model_validator(mode="after")
    def validate_coefficient(self) -> DamageSpendScalingV1:
        if self.coefficient.unit != "percent_atk_per_resource" or self.coefficient.target_id is None:
            raise ValueError("per-resource damage requires its own Numeric Target and coefficient unit")
        return self


class DamageIntentV1(BaseModel):
    """One computed application, identified within an interpreted scenario."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["damage_intent/1.0"] = "damage_intent/1.0"
    intent_id: str
    actor_id: str = Field(min_length=1)
    owner_actor_id: str = Field(min_length=1)
    skill_slot: MechanicSkillSlot
    source_skill_id: str = Field(min_length=1)
    skill_mode_id: str | None = None
    skill_execution_id: str = Field(min_length=1)
    source_action_id: str = Field(min_length=1)
    damage_action_id: str = Field(min_length=1)
    application_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    source_event_id: str = Field(min_length=1)
    source_event_type: MechanicEventType
    at_ms: int = Field(ge=0)
    sequence: int = Field(ge=0)
    provenance_status: Literal["scenario_only", "simulator_accepted"]
    base: DamageNumericSourceV1 | None = None
    scaling: DamageSpendScalingV1 | None = None
    multiplier: DamageValue
    unit: Literal["percent_atk", "flat"]
    settlement_status: Literal["COMPUTED_NOT_SETTLED"] = "COMPUTED_NOT_SETTLED"

    @property
    def application_key(self) -> DamageApplicationKey:
        """A second action may not claim the same occurrence and recipient."""
        return (
            self.owner_actor_id, self.actor_id, self.skill_slot, self.skill_mode_id,
            self.skill_execution_id, self.application_id, self.target_id,
        )

    def matches_replay(self, previous: DamageIntentV1) -> bool:
        """Delivery time and event ID can differ when the same application is replayed."""
        envelope = {"source_event_id", "at_ms", "sequence"}
        return self.model_dump(exclude=envelope) == previous.model_dump(exclude=envelope)

    @model_validator(mode="after")
    def validate_computation_shape(self) -> DamageIntentV1:
        if self.intent_id != _intent_id(self.application_key, self.damage_action_id):
            raise ValueError("damage intent ID does not match its application binding")
        if self.base is not None and self.base.unit != self.unit:
            raise ValueError("base damage unit differs from the intent unit")
        if self.scaling is None and self.base is None:
            raise ValueError("fixed damage requires a numeric source")
        if self.scaling is not None:
            if self.unit != "percent_atk":
                raise ValueError("V1 resource scaling produces percent_atk")
            if self.base is not None and (
                self.base.target_id is None or self.base.target_id == self.scaling.coefficient.target_id
            ):
                raise ValueError("dynamic base and coefficient must retain distinct Numeric Targets")
        if self.multiplier != compute_intent_multiplier(self.base, self.scaling):
            raise ValueError("damage multiplier does not match its numeric sources")
        return self


def compute_intent_multiplier(
    base: DamageNumericSourceV1 | None,
    scaling: DamageSpendScalingV1 | None,
) -> Decimal:
    amount = base.effective_value if base is not None else Decimal("0")
    if scaling is not None:
        amount += scaling.actual_spent * scaling.coefficient.effective_value
    return amount


def make_damage_intent(
    event: MechanicEventV1,
    *,
    owner_actor_id: str,
    damage_action_id: str,
    target_id: str,
    base: DamageNumericSourceV1 | None,
    scaling: DamageSpendScalingV1 | None,
    unit: Literal["percent_atk", "flat"],
    source_skill_id: str | None = None,
) -> DamageIntentV1:
    """Use the accepted application occurrence, never a rule or array ordinal."""
    source = event.source
    if not source.actor_id or source.skill_slot is None or not source.skill_execution_id or not source.source_action_id:
        raise ValueError("damage intent requires actor, skill, execution and source action identities")
    application = event.damage_application
    application_id = application.application_id if application else (source.cause_damage_id or event.event_id)
    application_key = (
        owner_actor_id, source.actor_id, source.skill_slot, source.skill_mode_id,
        source.skill_execution_id, application_id, target_id,
    )
    return DamageIntentV1(
        intent_id=_intent_id(application_key, damage_action_id),
        actor_id=source.actor_id,
        owner_actor_id=owner_actor_id,
        skill_slot=source.skill_slot,
        source_skill_id=source_skill_id or source.skill_slot,
        skill_mode_id=source.skill_mode_id,
        skill_execution_id=source.skill_execution_id,
        source_action_id=source.source_action_id,
        damage_action_id=damage_action_id,
        application_id=application_id,
        target_id=target_id,
        source_event_id=event.event_id,
        source_event_type=event.event_type,
        at_ms=event.at_ms,
        sequence=event.sequence,
        provenance_status=event.provenance_status,
        base=base,
        scaling=scaling,
        multiplier=compute_intent_multiplier(base, scaling),
        unit=unit,
    )
