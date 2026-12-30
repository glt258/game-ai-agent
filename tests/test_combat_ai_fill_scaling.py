"""Recover only the payment parameters owned by a selected, bound skill."""

from decimal import Decimal

import pytest
from test_combat_dynamic_resource_scaling_v1 import _base_kit, _numeric
from test_combat_target_mark_settlement import _damage, _inputs, _strike

from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringNumericEntry,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    CombatSkillKitMechanicIntentIRV1,
    authoring_mechanic_program_status,
    bind_authoring_mechanic_program,
    build_numeric_targets,
    compile_creative_ir_to_skillkit_v2,
    compile_skillkit_mechanic_intent,
    extract_authoring_draft,
    validate_numeric_ir_v2,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from web.services.combat_ai_fill import DraftFill
from web.services.combat_designer import (
    _authoring_mechanics_from_draft,
    _bind_authoring_stage_b_snapshot,
)


def _source(*, dynamic=True):
    concept, payload = _inputs()
    actions = payload["skills"]["r"]["actions"]
    actions[0]["minimum_spent_parameter_id"] = "r_minimum"
    parameters = payload["mechanic_program"]["parameters"]
    # This fixture's other coefficients belong to constellation experiments.
    # A one-skill import can only carry its own operands.
    parameters[:] = [item for item in parameters if item["parameter_id"] == "r_per_frost" and dynamic]
    parameters.append({
        "parameter_id": "r_minimum", "unit": "resource_units",
        "purpose": "Minimum stacks required to commit R.", "growth_scaled": False,
    })
    if not dynamic:
        # A receipt threshold alone is not evidence of a scaled damage action.
        del actions[1]["dynamic_scaling"]
        del actions[1]["condition_state"]
        actions.pop()
    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept,
    )
    draft = extract_authoring_draft(
        mechanics.model_dump(mode="json"), "synthetic-source",
        core_concept=concept.model_dump(mode="json"), base_kit=_base_kit(),
    )
    return concept, _bind_authoring_stage_b_snapshot(draft, mechanics)


def test_filled_marked_r_preserves_bound_parameters_through_reload_and_execution():
    concept, source = _source()
    source.numeric = CombatAuthoringNumericIRV1(values=[
        AuthoringNumericEntry(
            authoring_id="mechanic_r_per_frost", target_id="mechanic_r_per_frost",
            label="Damage per stack", value=Decimal("35"), unit="percent_atk_per_resource",
        ),
        AuthoringNumericEntry(
            authoring_id="mechanic_r_minimum", target_id="mechanic_r_minimum",
            label="Minimum payment", value=Decimal("2"), unit="resource_units",
        ),
    ])
    original = source.model_dump(mode="json")
    fill = DraftFill(CombatAuthoringDraftV1(run_id="synthetic-target"), None)
    fill.add_core(source)
    for slot in source.skills:
        fill.add_skill(slot, source)
    fill.add_scaling(source)
    fill.add_values(source, kit_values=True)
    saved = CombatAuthoringDraftV1.model_validate_json(fill.draft.model_dump_json())
    assert source.model_dump(mode="json") == original
    assert authoring_mechanic_program_status(saved) == "CURRENT"
    assert saved.typed_mechanic_program == source.typed_mechanic_program
    assert {item.state_id for item in saved.typed_states} == {"focus_mark", "focus_stance"}

    catalog = build_authoring_numeric_catalog(saved)
    assert catalog.targets["mechanic_r_per_frost"]["consumer_paths"] == [
        "skills.r.actions.1.dynamic_scaling.coefficient_parameter_id",
    ]
    assert catalog.targets["mechanic_r_minimum"]["consumer_paths"] == [
        "skills.r.actions.0.minimum_spent_parameter_id",
    ]
    assert not [gap for gap in catalog.gaps if gap["rule_code"] == "NUMERIC_RUNTIME_CONSUMER_MISSING"]
    resolved, errors = catalog.resolve(saved.numeric)
    assert errors == []
    assert all(
        item.target_fingerprint == catalog.targets[item.target_id]["source_fingerprint"]
        for item in resolved.values
    )
    values = {item.target_id: item.value for item in resolved.values}
    assert values == {"mechanic_r_per_frost": 35, "mechanic_r_minimum": 2}
    mechanics = _authoring_mechanics_from_draft(saved)
    assert mechanics.dynamic_resource_scaling_version == "dynamic_resource_scaling_v1"
    assert mechanics.mechanic_program == source.typed_mechanic_program
    assert mechanics.skills["r"] == source.skills["r"].typed_mechanic
    r_base = next(item.key for item in build_numeric_targets(concept, mechanics) if item.key.startswith("damage_r_"))
    numeric, targets = _numeric(concept, mechanics, values_override={**values, r_base: Decimal("100")})
    validate_numeric_ir_v2(numeric, targets, standard_growth_curve=_base_kit()["_numeric_growth_curve_snapshot"])
    program = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit()).mechanic_program
    events = [_strike("e", "enemy", 0, "mark"), _strike("r", "enemy", 1, "payoff")]
    paid = interpret_mechanic_program(program, events, initial_resources={"frost_momentum": 3})
    damage, = _damage(paid)
    assert Decimal(damage["amount"]) == 205
    assert "focus_mark" not in paid["states_by_actor"]["enemy"]
    blocked = interpret_mechanic_program(program, events, initial_resources={"frost_momentum": 1})
    assert _damage(blocked) == blocked["spend_receipts"] == []
    assert blocked["resources"]["frost_momentum"] == 1
    assert "focus_mark" in blocked["states_by_actor"]["enemy"]


@pytest.mark.parametrize("scope", ["skills.q", "skills.r.name"])
def test_unrelated_or_text_only_fill_cannot_attach_the_r_program(scope):
    _, source = _source()
    target = bind_authoring_mechanic_program(source.model_copy(deep=True), None)
    slot = scope.split(".")[1]
    target.skills[slot].name = ""
    fill = DraftFill(target, scope)
    fill.add_skill(slot, source)
    assert fill.draft.skills[slot].name == source.skills[slot].name
    before = fill.draft.model_dump(mode="json")
    fill.add_scaling(source)
    assert fill.draft.model_dump(mode="json") == before
    assert fill.draft.typed_mechanic_program is None


def test_spend_threshold_without_dynamic_damage_cannot_authorize_scaling_program():
    _, source = _source(dynamic=False)
    target = bind_authoring_mechanic_program(source.model_copy(deep=True), None)
    fill = DraftFill(target, "skills.r")
    fill.add_scaling(source)
    assert fill.filled == []
    assert fill.draft.typed_mechanic_program is None
