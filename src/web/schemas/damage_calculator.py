"""Contracts for the read-only, experimental damage calculator."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from .common import WebModel


class DamageScenarioDTO(WebModel):
    """One manually configured scenario; percentages are supplied as percent values."""

    attack_power: float = Field(ge=0, allow_inf_nan=False)
    skill_multiplier_percent: float = Field(ge=0, allow_inf_nan=False)
    damage_kind: str = Field(min_length=1, max_length=40)
    element_id: str = Field(min_length=1, max_length=80)
    crit_rate_percent: float = Field(ge=0, le=100, allow_inf_nan=False)
    crit_damage_percent: float = Field(ge=0, le=500, allow_inf_nan=False)
    general_bonus_percent: float = Field(ge=-100, allow_inf_nan=False)
    element_bonus_percent: float = Field(ge=-100, allow_inf_nan=False)
    skill_bonus_percent: float = Field(ge=-100, allow_inf_nan=False)
    condition_bonus_percent: float = Field(ge=-100, allow_inf_nan=False)
    timed_bonus_percent: float = Field(ge=-100, allow_inf_nan=False)
    reaction_bonus_percent: float = Field(ge=-100, allow_inf_nan=False)
    target_defense: float = Field(ge=0, allow_inf_nan=False)
    defense_down_percent: float = Field(ge=0, le=100, allow_inf_nan=False)
    flat_defense_reduction: float = Field(ge=0, allow_inf_nan=False)
    defense_penetration_percent: float = Field(ge=0, le=85, allow_inf_nan=False)
    target_resistance_percent: float = Field(ge=-50, le=90, allow_inf_nan=False)
    resistance_modifier_percent: float = Field(ge=-50, le=90, allow_inf_nan=False)


class DamageCalculatorCompareRequestDTO(WebModel):
    formula_id: str = Field(min_length=1, max_length=80)
    defense_model_id: str = Field(min_length=1, max_length=80)
    defense_reference: float = Field(gt=0, allow_inf_nan=False)
    minimum_damage_fraction_percent: float = Field(gt=0, le=100, allow_inf_nan=False)
    scenario_a: DamageScenarioDTO
    scenario_b: DamageScenarioDTO


class DamageScenarioResultDTO(WebModel):
    non_critical_damage: float
    critical_damage: float
    expected_damage: float
    stages: dict[str, Any]


class DamageCalculatorCompareResponseDTO(WebModel):
    schema_version: str
    calculation_status: str
    formula_id: str
    defense_model_id: str
    scenario_a: DamageScenarioResultDTO
    scenario_b: DamageScenarioResultDTO
    expected_damage_difference: float
    expected_damage_change_percent: float | None


class DamageCalculatorOptionsResponseDTO(WebModel):
    schema_version: str
    calculation_status: str
    formula_source: str
    formula_status: str
    formulas: list[dict[str, str]]
    defense_models: list[dict[str, str]]
    damage_kinds: list[dict[str, Any]]
    attributes: list[dict[str, str]]
    confirmed_skill_values: list[dict[str, Any]]
