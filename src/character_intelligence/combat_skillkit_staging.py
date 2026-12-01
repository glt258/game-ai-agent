"""Versioned two-stage proposals and deterministic assembly for Combat SkillKit V2.

The core proposal owns creative mechanics. The numeric proposal can only fill
predeclared numeric slots, multiplier inputs, and constellation details; it
cannot replace Stage A mechanics. The compiler is the sole path to the formal
``CombatSkillKitV2`` contract.
"""

from __future__ import annotations

import copy
import math
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .combat_skillkit_v2 import (
    ALL_SKILL_SLOTS,
    COMBAT_SKILLKIT_V2,
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_SLOTS_WITH_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
    CONSTELLATION_3_SKILL_LEVEL_BONUS,
    MAX_SKILL_LEVEL,
    REQUIRED_SKILL_SLOTS,
    CombatEffectV2,
    CombatIdentityV2,
    CombatSkillKitV2,
    CombatSkillModeV2,
)

COMBAT_SKILLKIT_CORE_PROPOSAL_V1 = "combat_skillkit_core_proposal_v1"
COMBAT_SKILLKIT_NUMERIC_PROPOSAL_V1 = "combat_skillkit_numeric_proposal_v1"
STAGED_OUTPUT_TOKEN_BUDGETS = {"core_design": 6144, "numeric_detail": 4096}
_PARAMETER_ID = re.compile(r"^param_[a-z][a-z0-9_]{1,62}$")
_RESOURCE_FIELDS = frozenset(
    {"amount", "cap", "capacity", "initial_value", "recovery_seconds", "gain_per_trigger", "cost_per_use"}
)
_STATE_FIELDS = frozenset({"duration_seconds", "maximum_stacks"})
_TRIGGER_FIELDS = frozenset({"window_seconds", "cooldown_seconds", "minimum_count"})
_MODE_FIELDS = frozenset(
    {
        "action_time_seconds",
        "axis_duration_seconds",
        "first_beat_window_seconds",
        "maximum_gap_after_first_beat_seconds",
        "second_beat_gap_bonus_seconds",
    }
)


class NumericParameterSlotV1(BaseModel):
    """A Stage A declaration of one exact numeric input Stage B must supply."""

    model_config = ConfigDict(extra="forbid")

    parameter_id: str = Field(pattern=_PARAMETER_ID.pattern)
    target_kind: Literal["skill", "mode", "effect", "resource", "state", "trigger"]
    target_id: str = Field(min_length=1)
    skill_slot: Literal[
        "basic_attack", "passive", "e", "q", "support", "r"
    ] | None = None
    mode_name: str | None = None
    field_name: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    purpose: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_target_shape(self) -> "NumericParameterSlotV1":
        if self.target_kind == "skill":
            if self.target_id not in ALL_SKILL_SLOTS or self.skill_slot is not None or self.mode_name:
                raise ValueError("skill parameter target must be one SkillKit slot")
            if self.field_name not in {"cooldown_seconds", "charges"}:
                raise ValueError("skill parameter field is not supported")
        elif self.target_kind == "mode":
            if self.skill_slot is None or not self.mode_name:
                raise ValueError("mode parameter requires skill_slot and mode_name")
            if self.field_name not in _MODE_FIELDS:
                raise ValueError("mode parameter field is not supported")
        elif self.target_kind == "effect":
            if self.skill_slot is None:
                raise ValueError("effect parameter requires skill_slot")
            if self.field_name != "amount":
                raise ValueError("effect parameter field must be amount")
            if self.mode_name is not None and not self.mode_name:
                raise ValueError("mode_name must be non-empty when supplied")
        elif self.target_kind == "resource":
            if self.skill_slot is not None or self.mode_name is not None:
                raise ValueError("resource parameter cannot target a skill or mode")
            if self.field_name not in _RESOURCE_FIELDS:
                raise ValueError("resource parameter field is not supported")
        elif self.target_kind == "state":
            if self.skill_slot is not None or self.mode_name is not None:
                raise ValueError("state parameter cannot target a skill or mode")
            if self.field_name not in _STATE_FIELDS:
                raise ValueError("state parameter field is not supported")
        else:
            if self.skill_slot is not None or self.mode_name is not None:
                raise ValueError("trigger parameter cannot target a skill or mode")
            if self.field_name not in _TRIGGER_FIELDS:
                raise ValueError("trigger parameter field is not supported")
        return self


class CoreSkillProposalV1(BaseModel):
    """Creative skill content without cooldowns, charges, or level curves."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["DEFINED", "NO_SKILL"]
    name: str | None = None
    description: str = ""
    input_type: str | None = None
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    target: dict[str, Any] | None = None
    effects: list[CombatEffectV2] = Field(default_factory=list)
    resource_rules: list[dict[str, Any]] = Field(default_factory=list)
    state_transitions: list[dict[str, Any]] = Field(default_factory=list)
    modes: dict[str, CombatSkillModeV2] = Field(default_factory=dict)
    source_details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_core_stage_boundary(self) -> "CoreSkillProposalV1":
        if self.status == "NO_SKILL":
            if any(
                (
                    self.name,
                    self.input_type,
                    self.effects,
                    self.resource_rules,
                    self.state_transitions,
                    self.modes,
                )
            ):
                raise ValueError("NO_SKILL cannot include an executable action")
            return self
        if not self.name or not self.name.strip():
            raise ValueError("defined core skills require a name")
        if not self.description.strip() or not self.input_type or not self.input_type.strip():
            raise ValueError("defined core skills require description and input_type")
        for effect in self.effects:
            if effect.amount is not None:
                raise ValueError("effect amount belongs to the numeric detail stage")
        for mode in self.modes.values():
            for effect in mode.effects:
                if effect.amount is not None:
                    raise ValueError("mode effect amount belongs to the numeric detail stage")
            if any(
                key in mode.source_details
                and isinstance(mode.source_details[key], (int, float))
                and not isinstance(mode.source_details[key], bool)
                for key in _MODE_FIELDS
            ):
                raise ValueError("mode timing belongs to the numeric detail stage")
        if any(
            key in self.source_details
            and isinstance(self.source_details[key], (int, float))
            and not isinstance(self.source_details[key], bool)
            for key in {"cooldown_seconds", "charges", "action_time_seconds"}
        ):
            raise ValueError("skill timing belongs to the numeric detail stage")
        return self


class CombatSkillKitCoreProposalV1(BaseModel):
    """Stage A response: identities, mechanics, resources, states, and loops."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["combat_skillkit_core_proposal_v1"] = (
        COMBAT_SKILLKIT_CORE_PROPOSAL_V1
    )
    core_mechanic: str = Field(min_length=1)
    combat_identity: CombatIdentityV2
    skills: dict[str, CoreSkillProposalV1]
    resources: list[dict[str, Any]] = Field(default_factory=list)
    states: list[dict[str, Any]] = Field(default_factory=list)
    triggers: list[dict[str, Any]] = Field(default_factory=list)
    timelines: list[dict[str, Any]] = Field(default_factory=list)
    team_synergy: dict[str, Any] = Field(default_factory=dict)
    numeric_parameters: list[NumericParameterSlotV1] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_full_core_proposal(self) -> "CombatSkillKitCoreProposalV1":
        unknown_slots = set(self.skills) - set(ALL_SKILL_SLOTS)
        missing_slots = set((*REQUIRED_SKILL_SLOTS, "r")) - set(self.skills)
        if unknown_slots or missing_slots:
            raise ValueError("core proposal must define all five required slots and R")
        for slot in REQUIRED_SKILL_SLOTS:
            skill = self.skills[slot]
            if skill.status != "DEFINED":
                raise ValueError(f"required skill {slot} must be designed in Stage A")
            if not (
                skill.effects
                or skill.resource_rules
                or skill.state_transitions
                or any(
                    mode.effects or mode.resource_rules or mode.state_transitions
                    for mode in skill.modes.values()
                )
            ):
                raise ValueError(f"required skill {slot} needs executable mechanics")
        if self.skills["r"].status not in {"DEFINED", "NO_SKILL"}:
            raise ValueError("R must be designed or explicitly marked NO_SKILL")

        resource_ids = _record_ids(self.resources, "resource_id", "resources")
        state_ids = _record_ids(self.states, "state_id", "states")
        trigger_ids = _record_ids(self.triggers, "trigger_id", "triggers")
        parameter_ids: set[str] = set()
        parameter_targets: set[tuple[str, str, str | None, str]] = set()
        effect_ids: dict[tuple[str, str | None], set[str]] = {}
        for slot, skill in self.skills.items():
            effect_ids[(slot, None)] = {effect.effect_id for effect in skill.effects}
            for mode_name, mode in skill.modes.items():
                effect_ids[(slot, mode_name)] = {effect.effect_id for effect in mode.effects}

        for parameter in self.numeric_parameters:
            if parameter.parameter_id in parameter_ids:
                raise ValueError("numeric parameter IDs must be unique")
            parameter_ids.add(parameter.parameter_id)
            target_key = (
                parameter.target_kind,
                parameter.target_id,
                parameter.mode_name,
                parameter.field_name,
            )
            if target_key in parameter_targets:
                raise ValueError("numeric parameter targets must be unique")
            parameter_targets.add(target_key)
            if parameter.target_kind == "mode":
                if parameter.target_id not in self.skills[parameter.skill_slot].modes:
                    raise ValueError("numeric parameter references an unknown skill mode")
            elif parameter.target_kind == "effect":
                key = (parameter.skill_slot, parameter.mode_name)
                if parameter.target_id not in effect_ids.get(key, set()):
                    raise ValueError("numeric parameter references an unknown effect")
            elif parameter.target_kind == "resource" and parameter.target_id not in resource_ids:
                raise ValueError("numeric parameter references an unknown resource")
            elif parameter.target_kind == "state" and parameter.target_id not in state_ids:
                raise ValueError("numeric parameter references an unknown state")
            elif parameter.target_kind == "trigger" and parameter.target_id not in trigger_ids:
                raise ValueError("numeric parameter references an unknown trigger")
        return self


class ConstellationProposalV1(BaseModel):
    """One human-reviewable constellation entry from Stage B."""

    model_config = ConfigDict(extra="forbid")

    id: Literal["C1", "C2", "C3", "C4", "C5", "C6"]
    name: str = Field(min_length=1)
    effect: str = Field(default="", max_length=150)
    combat_modifiers: dict[str, Any] = Field(default_factory=dict)
    progression_modifiers: dict[str, Any] = Field(default_factory=dict)


class CombatSkillKitNumericProposalV1(BaseModel):
    """Stage B response: bounded numeric assignments, curves, and C1–C6."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["combat_skillkit_numeric_proposal_v1"] = (
        COMBAT_SKILLKIT_NUMERIC_PROPOSAL_V1
    )
    parameter_values: dict[str, Decimal] = Field(default_factory=dict)
    level_one_multipliers: dict[str, Decimal] = Field(default_factory=dict)
    growth_factors: list[Decimal] = Field(
        min_length=MAX_SKILL_LEVEL,
        max_length=MAX_SKILL_LEVEL,
    )
    constellations: list[ConstellationProposalV1] = Field(min_length=6, max_length=6)
    normal_rotation: list[str] = Field(min_length=1, max_length=24)
    advanced_rotation: list[str] = Field(min_length=1, max_length=24)

    @model_validator(mode="after")
    def validate_numeric_stage(self) -> "CombatSkillKitNumericProposalV1":
        constellation_ids = [item.id for item in self.constellations]
        if set(constellation_ids) != {f"C{number}" for number in range(1, 7)}:
            raise ValueError("numeric proposal must contain C1 through C6 exactly once")
        if any(
            not item.name.strip() or (item.id != "C3" and not item.effect.strip())
            for item in self.constellations
        ):
            raise ValueError("constellation names and non-C3 effects must be non-empty")
        if any(
            item.id != "C3"
            and (
                "skill_level_bonus" in item.progression_modifiers
                or "skill_slots" in item.progression_modifiers
            )
            for item in self.constellations
        ):
            raise ValueError("skill-level progression belongs to C3 only")
        if self.normal_rotation == self.advanced_rotation:
            raise ValueError("normal and advanced rotations must express different action sequences")
        if any(not item.strip() for item in (*self.normal_rotation, *self.advanced_rotation)):
            raise ValueError("rotation steps must be non-empty strings")
        if not self.growth_factors or self.growth_factors[0] != Decimal("1"):
            raise ValueError("level 1 growth factor must be exactly 1")
        values = [*self.growth_factors, *self.level_one_multipliers.values(), *self.parameter_values.values()]
        if any(not value.is_finite() or value < 0 for value in values):
            raise ValueError("numeric proposal values must be finite and non-negative")
        return self


class CombatSkillKitCompilationError(ValueError):
    """Safe deterministic compile failure with field paths, never model values."""

    def __init__(self, reason_code: str, field_paths: list[str]) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.field_paths = tuple(field_paths)


def compile_combat_skillkit_v2(
    core: CombatSkillKitCoreProposalV1,
    numeric: CombatSkillKitNumericProposalV1,
    *,
    base_kit: dict[str, Any],
) -> CombatSkillKitV2:
    """Merge immutable Stage A mechanics with Stage B values and expand curves."""

    expected_parameter_ids = {item.parameter_id for item in core.numeric_parameters}
    supplied_parameter_ids = set(numeric.parameter_values)
    expected_multiplier_keys = _multiplier_keys(core)
    supplied_multiplier_keys = set(numeric.level_one_multipliers)
    missing_parameters = sorted(expected_parameter_ids - supplied_parameter_ids)
    extra_parameters = sorted(supplied_parameter_ids - expected_parameter_ids)
    missing_multipliers = sorted(expected_multiplier_keys - supplied_multiplier_keys)
    extra_multipliers = sorted(supplied_multiplier_keys - expected_multiplier_keys)
    if missing_parameters or extra_parameters or missing_multipliers or extra_multipliers:
        raise CombatSkillKitCompilationError(
            "STAGE_B_NUMERIC_INPUT_SET_MISMATCH",
            [
                *(f"parameter_values.{key}" for key in missing_parameters),
                *(f"parameter_values.{key}" for key in extra_parameters),
                *(f"level_one_multipliers.{key}" for key in missing_multipliers),
                *(f"level_one_multipliers.{key}" for key in extra_multipliers),
            ],
        )

    r_configured = core.skills["r"].status == "DEFINED"
    fixed_c3_effect = (
        CONSTELLATION_3_FIXED_EFFECT_WITH_R
        if r_configured
        else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    )
    fixed_c3_skill_slots = (
        CONSTELLATION_3_SKILL_SLOTS_WITH_R
        if r_configured
        else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
    )
    compiled_constellations = []
    for item in numeric.constellations:
        compiled_item = item.model_dump(mode="json")
        if item.id == "C3":
            compiled_item["effect"] = fixed_c3_effect
            compiled_item["combat_modifiers"] = {}
            compiled_item["progression_modifiers"] = {
                "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                "skill_slots": list(fixed_c3_skill_slots),
            }
        compiled_constellations.append(compiled_item)

    payload = {
        "schema_version": COMBAT_SKILLKIT_V2,
        "character_id": base_kit["character_id"],
        "display_name": base_kit["display_name"],
        "design_version": base_kit["design_version"],
        "source_world": base_kit["source_world"],
        "source_fingerprint": base_kit["source_fingerprint"],
        "combat_identity": core.combat_identity.model_dump(mode="json"),
        "skills": {},
        "resources": copy.deepcopy(core.resources),
        "states": copy.deepcopy(core.states),
        "triggers": copy.deepcopy(core.triggers),
        "timelines": copy.deepcopy(core.timelines),
        "level_scaling": copy.deepcopy(base_kit.get("level_scaling", {})),
        "constellations": compiled_constellations,
        "team_synergy": copy.deepcopy(core.team_synergy),
        "validation_metadata": {"review_state": "REVIEW_REQUIRED", "findings": []},
    }
    skills: dict[str, dict[str, Any]] = {}
    for slot, proposal in core.skills.items():
        skill = proposal.model_dump(mode="json")
        skill["cooldown_seconds"] = None
        skill["charges"] = None
        skill["base_level"] = 1
        skill["level_scaling"] = {
            key: _expand_multiplier(numeric.level_one_multipliers[key], numeric.growth_factors)
            for key in sorted(_skill_multiplier_keys(proposal))
        }
        skills[slot] = skill
    payload["skills"] = skills

    for parameter in core.numeric_parameters:
        value = numeric.parameter_values[parameter.parameter_id]
        _assign_numeric_parameter(payload, parameter, value)

    payload["level_scaling"]["growth_profile"] = {
        "version": "combat-skillkit-growth-profile/1.0",
        "factors": [float(value) for value in numeric.growth_factors],
        "rounding": "ROUND_HALF_UP",
        "decimal_places": 1,
    }

    team_synergy = payload["team_synergy"]
    team_synergy["rotation_variants"] = {
        "normal": list(numeric.normal_rotation),
        "advanced": list(numeric.advanced_rotation),
    }

    _validate_event_sources(payload["skills"], payload["character_id"])
    try:
        return CombatSkillKitV2.model_validate(payload)
    except Exception as error:
        raise CombatSkillKitCompilationError(
            "COMPILED_SKILLKIT_SCHEMA_INVALID",
            _safe_schema_paths(error),
        ) from None


def _record_ids(records: list[dict[str, Any]], field: str, path: str) -> set[str]:
    ids: set[str] = set()
    for index, record in enumerate(records):
        value = record.get(field) if isinstance(record, dict) else None
        if not isinstance(value, str) or not value.strip() or value in ids:
            raise ValueError(f"{path}[{index}].{field} must be a unique non-empty string")
        ids.add(value)
    return ids


def _skill_multiplier_keys(skill: CoreSkillProposalV1) -> set[str]:
    keys: set[str] = set()
    if skill.status != "DEFINED":
        return keys
    source_key = skill.source_details.get("multiplier_key")
    if isinstance(source_key, str) and source_key:
        keys.add(source_key)
    hits = skill.source_details.get("hits")
    if isinstance(hits, list):
        keys.update(
            hit["multiplier_key"]
            for hit in hits
            if isinstance(hit, dict)
            and isinstance(hit.get("multiplier_key"), str)
            and hit["multiplier_key"]
        )
    for effect in skill.effects:
        key = effect.details.get("multiplier_key")
        if effect.operation == "deal_damage" and isinstance(key, str) and key:
            keys.add(key)
    for mode in skill.modes.values():
        for effect in mode.effects:
            key = effect.details.get("multiplier_key")
            if effect.operation == "deal_damage" and isinstance(key, str) and key:
                keys.add(key)
    return keys


def _multiplier_keys(core: CombatSkillKitCoreProposalV1) -> set[str]:
    return set().union(*(_skill_multiplier_keys(skill) for skill in core.skills.values()))


def _expand_multiplier(base: Decimal, growth_factors: list[Decimal]) -> list[float]:
    try:
        result = [
            float((base * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
            for factor in growth_factors
        ]
    except InvalidOperation as error:
        raise CombatSkillKitCompilationError(
            "STAGE_B_MULTIPLIER_OUT_OF_RANGE", ["level_one_multipliers"]
        ) from error
    if any(not math.isfinite(value) for value in result):
        raise CombatSkillKitCompilationError(
            "STAGE_B_MULTIPLIER_OUT_OF_RANGE", ["level_one_multipliers"]
        )
    return result


def _assign_numeric_parameter(
    payload: dict[str, Any],
    parameter: NumericParameterSlotV1,
    value: Decimal,
) -> None:
    if not value.is_finite() or value < 0:
        raise CombatSkillKitCompilationError(
            "STAGE_B_NUMERIC_VALUE_INVALID", [f"parameter_values.{parameter.parameter_id}"]
        )
    numeric_value: float | int = float(value)
    if not math.isfinite(numeric_value):
        raise CombatSkillKitCompilationError(
            "STAGE_B_NUMERIC_VALUE_OUT_OF_RANGE", [f"parameter_values.{parameter.parameter_id}"]
        )
    if parameter.field_name in {"charges", "maximum_stacks", "minimum_count"}:
        if value != value.to_integral_value():
            raise CombatSkillKitCompilationError(
                "STAGE_B_INTEGER_VALUE_REQUIRED", [f"parameter_values.{parameter.parameter_id}"]
            )
        numeric_value = int(value)

    if parameter.target_kind == "skill":
        payload["skills"][parameter.target_id][parameter.field_name] = numeric_value
        return
    if parameter.target_kind == "mode":
        mode = payload["skills"][parameter.skill_slot]["modes"][parameter.target_id]
        mode["source_details"][parameter.field_name] = numeric_value
        return
    if parameter.target_kind == "effect":
        skill = payload["skills"][parameter.skill_slot]
        effects = skill["effects"]
        if parameter.mode_name is not None:
            effects = skill["modes"][parameter.mode_name]["effects"]
        effect = next(item for item in effects if item["effect_id"] == parameter.target_id)
        effect[parameter.field_name] = numeric_value
        return

    collection_name = {
        "resource": "resources",
        "state": "states",
        "trigger": "triggers",
    }[parameter.target_kind]
    id_field = f"{parameter.target_kind}_id"
    record = next(
        item for item in payload[collection_name] if item[id_field] == parameter.target_id
    )
    record[parameter.field_name] = numeric_value


def _validate_event_sources(skills: dict[str, Any], character_id: str) -> None:
    effect_ids: set[str] = set()
    for slot, skill in skills.items():
        for location, effects in _skill_effect_collections(skill):
            for index, effect in enumerate(effects):
                path = f"skills.{slot}.{location}[{index}]"
                effect_id = effect.get("effect_id")
                if not isinstance(effect_id, str) or not effect_id or effect_id in effect_ids:
                    raise CombatSkillKitCompilationError(
                        "EVENT_EFFECT_ID_INVALID", [f"{path}.effect_id"]
                    )
                effect_ids.add(effect_id)
                source = effect.get("source")
                if not isinstance(source, dict):
                    raise CombatSkillKitCompilationError(
                        "EVENT_SOURCE_INVALID", [f"{path}.source"]
                    )
                owner = source.get("owner_actor_id")
                skill_source = source.get("source_skill_id")
                if owner != character_id or not isinstance(skill_source, str) or not skill_source:
                    raise CombatSkillKitCompilationError(
                        "EVENT_SOURCE_OWNERSHIP_INVALID",
                        [f"{path}.source.owner_actor_id", f"{path}.source.source_skill_id"],
                    )


def _skill_effect_collections(skill: dict[str, Any]):
    yield "effects", skill.get("effects", [])
    for mode_name, mode in skill.get("modes", {}).items():
        yield f"modes.{mode_name}.effects", mode.get("effects", [])


def _safe_schema_paths(error: Exception) -> list[str]:
    errors = getattr(error, "errors", None)
    if not callable(errors):
        return ["$root"]
    paths: list[str] = []
    for item in errors(include_input=False, include_context=False, include_url=False)[:32]:
        parts: list[str] = []
        for part in item.get("loc", ())[:12]:
            parts.append(f"[{part}]" if isinstance(part, int) else str(part))
        paths.append(".".join(parts)[:256] or "$root")
    return paths or ["$root"]


__all__ = [
    "COMBAT_SKILLKIT_CORE_PROPOSAL_V1",
    "COMBAT_SKILLKIT_NUMERIC_PROPOSAL_V1",
    "STAGED_OUTPUT_TOKEN_BUDGETS",
    "CombatSkillKitCompilationError",
    "CombatSkillKitCoreProposalV1",
    "CombatSkillKitNumericProposalV1",
    "NumericParameterSlotV1",
    "compile_combat_skillkit_v2",
]
