"""Protect the experimental calculator adapter's math and Canon source boundary."""

from __future__ import annotations

from types import SimpleNamespace

from web.schemas.damage_calculator import DamageCalculatorCompareRequestDTO
from web.services.canon import CanonReadApplication
from web.services.damage_calculator import (
    compare_damage_scenarios,
    read_damage_calculator_options,
)


def _scenario(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "attack_power": 200,
        "skill_multiplier_percent": 200,
        "damage_kind": "skill",
        "element_id": "frost",
        "crit_rate_percent": 50,
        "crit_damage_percent": 100,
        "general_bonus_percent": 25,
        "element_bonus_percent": 0,
        "skill_bonus_percent": 0,
        "condition_bonus_percent": 0,
        "timed_bonus_percent": 0,
        "reaction_bonus_percent": 0,
        "target_defense": 100,
        "defense_down_percent": 0,
        "flat_defense_reduction": 0,
        "defense_penetration_percent": 0,
        "target_resistance_percent": 20,
        "resistance_modifier_percent": 0,
    }
    values.update(overrides)
    return values


def _request(
    scenario_a: dict[str, object] | None = None,
    scenario_b: dict[str, object] | None = None,
    **overrides: object,
) -> DamageCalculatorCompareRequestDTO:
    request: dict[str, object] = {
        "formula_id": "additive-pools-v0.4.0",
        "defense_model_id": "hyperbolic-v0.4.0",
        "defense_reference": 100,
        "minimum_damage_fraction_percent": 10,
        "scenario_a": scenario_a or _scenario(),
        "scenario_b": scenario_b or _scenario(attack_power=220),
    }
    request.update(overrides)
    return DamageCalculatorCompareRequestDTO.model_validate(request)


def test_compare_reuses_formula_stages_for_noncrit_crit_and_expected_damage() -> None:
    result = compare_damage_scenarios(_request())

    # 200 ATK × 200% × 1.25 bonus × 0.5 DEF × 0.8 RES = 200.
    assert result.scenario_a.non_critical_damage == 200
    assert result.scenario_a.critical_damage == 400
    assert result.scenario_a.expected_damage == 300
    assert result.expected_damage_difference == 30
    assert result.expected_damage_change_percent == 10
    assert result.scenario_a.stages["defense_multiplier"] == 0.5
    assert result.scenario_a.stages["resistance_multiplier"] == 0.8
    assert result.scenario_a.stages["expected_crit_multiplier"] == 1.5
    assert result.calculation_status == "EXPERIMENTAL_SIMULATION"


def test_dot_policy_keeps_crit_and_inapplicable_bonus_stages_out() -> None:
    dot = _scenario(
        damage_kind="dot",
        general_bonus_percent=40,
        element_bonus_percent=25,
    )
    result = compare_damage_scenarios(_request(scenario_a=dot, scenario_b=dot))

    assert result.scenario_a.critical_damage == result.scenario_a.non_critical_damage
    assert result.scenario_a.expected_damage == result.scenario_a.non_critical_damage
    assert result.scenario_a.stages["general_bonus"] == 0
    assert result.scenario_a.stages["element_bonus"] == 0.25


def test_options_include_only_finalized_damage_values_from_public_canon(monkeypatch) -> None:
    # Exercise the same public record before retirement and after replacement.
    # The live roster can legitimately have no finalized %ATK values.
    canon = CanonReadApplication()
    multiplier = {"authoring_id": "basic_attack_multiplier", "value": 48, "unit": "%ATK"}
    kit = {
        "source_world": "local_canon",
        "authoring_design": {
            "status": "CANON_FINALIZED", "design_id": "old", "source_authoring_draft_id": "initial",
            "source_authoring_revision": 1, "runtime_validation_status": "NOT_RUN",
            "authoring_snapshot": {"numeric": {"values": [multiplier, {**multiplier, "unit": "秒"}]}},
        },
        "skills": {"basic_attack": {"name": "旧普攻"}},
    }
    combat = {"skillkit_v2": kit}
    character = {"name": {"display_name": "测试角色"}, "combat": combat}

    def public_resolver(*, data_dir):
        assert data_dir.name == "data" and data_dir.parent.name == "along_street_resources"
        return SimpleNamespace(characters={"sample": character})

    monkeypatch.setattr("web.services.canon.KnowledgeResolver", public_resolver)
    options = read_damage_calculator_options(canon)
    assert options.confirmed_skill_values == [{
        "character_id": "sample", "character_name": "测试角色", "skill_name": "旧普攻",
        "skill_slot": "basic_attack", "parameter_id": "basic_attack_multiplier",
        "parameter_label": "basic_attack_multiplier", "value": 48, "unit": "%ATK",
        "level_values": [], "design_status": "CANON_FINALIZED", "runtime_validation_status": "NOT_RUN",
    }]
    assert options.formula_status == "EXPERIMENTAL_CANDIDATE"
    combat["retired_skill_design_id"] = "old"
    assert read_damage_calculator_options(canon).confirmed_skill_values == []
    combat["creative_design"] = {
        "status": "CREATIVE_FINALIZED", "design_id": "new", "source_authoring_draft_id": "redesign",
        "skills": {"basic_attack": {"name": "新普攻"}},
        "numeric": {"values": [{**multiplier, "value": 72}]},
    }
    assert read_damage_calculator_options(canon).confirmed_skill_values == [{
        **options.confirmed_skill_values[0], "skill_name": "新普攻", "value": 72,
        "runtime_validation_status": "NOT_VERIFIED",
    }]


def test_local_api_exposes_options_and_stateless_comparison(tmp_path) -> None:
    from fastapi.testclient import TestClient

    from web.app import create_app

    app = create_app(database_path=tmp_path / "calculator-test.sqlite3")
    with TestClient(app) as client:
        options = client.get("/api/calculator/options")
        assert options.status_code == 200
        assert options.json()["calculation_status"] == "EXPERIMENTAL_SIMULATION"

        comparison = client.post("/api/calculator/compare", json=_request().model_dump())
        assert comparison.status_code == 200
        assert comparison.json()["scenario_a"]["expected_damage"] == 300
        assert comparison.json()["expected_damage_change_percent"] == 10


def test_core_install_reports_missing_experiment_without_disabling_other_routes(tmp_path, monkeypatch):
    """The core Python wheel omits the checkout-only experimental formula package."""
    import sys

    from fastapi.testclient import TestClient

    import web.services
    from web.app import create_app

    app = create_app(database_path=tmp_path / "installed.sqlite3", generation_mode="offline")
    monkeypatch.delattr(web.services, "damage_calculator")
    monkeypatch.delitem(sys.modules, "web.services.damage_calculator")
    monkeypatch.setitem(sys.modules, "experiments", None)
    for module in tuple(sys.modules):
        if module.startswith("experiments."):
            monkeypatch.delitem(sys.modules, module)
    with TestClient(app) as client:
        assert client.get("/api/system/health").status_code == 200
        options = client.get("/api/calculator/options")
        compare = client.post("/api/calculator/compare", json=_request().model_dump())
        for response in (options, compare):
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "DAMAGE_CALCULATOR_UNAVAILABLE"
