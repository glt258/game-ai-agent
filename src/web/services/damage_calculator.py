"""Stateless adapter around the existing V0.4 experimental damage formulas."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from combat_semantics.design_catalog import load_combat_design_catalog
from experiments.combat_balance_sim.v0_3.registry import RegistryValidationError
from experiments.combat_balance_sim.v0_4.formulas import (
    DAMAGE_EVENT_POLICIES,
    DEFENSE_CAPPED_LINEAR,
    DEFENSE_EXPONENTIAL,
    DEFENSE_HYPERBOLIC,
    FORMULA_ADDITIVE,
    FORMULA_MULTIPLICATIVE,
    DamageInputs,
    calculate_damage,
    skill_base_damage,
)

from ..schemas.damage_calculator import (
    DamageCalculatorCompareRequestDTO,
    DamageCalculatorCompareResponseDTO,
    DamageCalculatorOptionsResponseDTO,
    DamageScenarioDTO,
    DamageScenarioResultDTO,
)
from .canon import CanonReadApplication

FORMULA_SOURCE = "experiments/combat_balance_sim/v0_4/formulas.py"
FORMULA_STATUS = "EXPERIMENTAL_CANDIDATE"
_DAMAGE_KIND_LABELS = {
    "normal": "普通攻击",
    "skill": "技能",
    "counter": "反击",
    "break_followup": "破势追加",
    "assist": "协击",
    "prototype_action": "原型动作",
    "reaction": "反应",
    "dot": "持续伤害",
}


class DamageCalculatorInputError(ValueError):
    """A parameter combination the selected experimental formula cannot calculate."""


def read_damage_calculator_options(
    canon: CanonReadApplication,
) -> DamageCalculatorOptionsResponseDTO:
    """Expose candidate formulas and only finalized public-Canon skill multipliers."""

    project_root = Path(__file__).resolve().parents[3]
    public_data_root = project_root / "src" / "along_street_resources" / "data"
    catalog = load_combat_design_catalog(public_data_root)
    attributes = [
        {"id": record["id"], "name": record["name"]}
        for record in catalog.list_records(category="attribute", limit=20)
    ]
    kinds = [
        {
            "id": kind,
            "name": _DAMAGE_KIND_LABELS[kind],
            "critical_allowed": policy.critical_allowed,
            "uses_defense": policy.uses_defense,
            "uses_resistance": policy.uses_resistance,
        }
        for kind, policy in DAMAGE_EVENT_POLICIES.items()
    ]
    return DamageCalculatorOptionsResponseDTO(
        schema_version="web-damage-calculator-options/1.0",
        calculation_status="EXPERIMENTAL_SIMULATION",
        formula_source=FORMULA_SOURCE,
        formula_status=FORMULA_STATUS,
        formulas=[
            {"id": FORMULA_ADDITIVE, "name": "加算伤害池 · V0.4 候选"},
            {"id": FORMULA_MULTIPLICATIVE, "name": "独立伤害池 · V0.4 候选"},
        ],
        defense_models=[
            {"id": DEFENSE_HYPERBOLIC, "name": "双曲线防御 · V0.4 候选"},
            {"id": DEFENSE_EXPONENTIAL, "name": "指数防御 · V0.4 候选"},
            {"id": DEFENSE_CAPPED_LINEAR, "name": "封顶线性防御 · V0.4 候选"},
        ],
        damage_kinds=kinds,
        attributes=attributes,
        confirmed_skill_values=canon.list_confirmed_skill_damage_values(
            data_dir=public_data_root,
        ),
    )


def compare_damage_scenarios(
    request: DamageCalculatorCompareRequestDTO,
) -> DamageCalculatorCompareResponseDTO:
    """Calculate both scenarios through the existing experimental formula module."""

    try:
        scenario_a = _calculate_scenario(request, request.scenario_a)
        scenario_b = _calculate_scenario(request, request.scenario_b)
    except RegistryValidationError as error:
        raise DamageCalculatorInputError(str(error)) from error

    difference = scenario_b.expected_damage - scenario_a.expected_damage
    change_percent = (
        difference / scenario_a.expected_damage * 100
        if scenario_a.expected_damage > 0
        else None
    )
    return DamageCalculatorCompareResponseDTO(
        schema_version="web-damage-calculator-result/1.0",
        calculation_status="EXPERIMENTAL_SIMULATION",
        formula_id=request.formula_id,
        defense_model_id=request.defense_model_id,
        scenario_a=scenario_a,
        scenario_b=scenario_b,
        expected_damage_difference=difference,
        expected_damage_change_percent=change_percent,
    )


def _calculate_scenario(
    request: DamageCalculatorCompareRequestDTO,
    scenario: DamageScenarioDTO,
) -> DamageScenarioResultDTO:
    inputs = DamageInputs(
        base_damage=skill_base_damage(
            scenario.attack_power,
            scenario.skill_multiplier_percent / 100,
        ),
        damage_kind=scenario.damage_kind,
        element_id=scenario.element_id,
        general_bonus=scenario.general_bonus_percent / 100,
        element_bonus=scenario.element_bonus_percent / 100,
        skill_bonus=scenario.skill_bonus_percent / 100,
        condition_bonus=scenario.condition_bonus_percent / 100,
        timed_bonus=scenario.timed_bonus_percent / 100,
        reaction_bonus=scenario.reaction_bonus_percent / 100,
        target_defense=scenario.target_defense,
        defense_down_fraction=scenario.defense_down_percent / 100,
        flat_defense_reduction=scenario.flat_defense_reduction,
        defense_penetration=scenario.defense_penetration_percent / 100,
        target_resistance=scenario.target_resistance_percent / 100,
        resistance_modifier=scenario.resistance_modifier_percent / 100,
        crit_rate=scenario.crit_rate_percent / 100,
        crit_damage=scenario.crit_damage_percent / 100,
    )
    formula_options = {
        "formula_id": request.formula_id,
        "defense_model_id": request.defense_model_id,
        "defense_reference": request.defense_reference,
        "minimum_damage_fraction": request.minimum_damage_fraction_percent / 100,
    }
    non_critical = calculate_damage(inputs, **formula_options)
    critical = calculate_damage(replace(inputs, critical=True), **formula_options)
    stages = dict(non_critical.stages)
    stages["expected_crit_multiplier"] = 1 + float(stages["crit_rate"]) * float(
        stages["crit_damage"]
    )
    stages["minimum_damage_fraction"] = formula_options["minimum_damage_fraction"]
    return DamageScenarioResultDTO(
        non_critical_damage=non_critical.amount,
        critical_damage=critical.amount,
        expected_damage=non_critical.expected_amount,
        stages=stages,
    )
