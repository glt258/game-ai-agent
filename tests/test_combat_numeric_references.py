"""Numeric references use persisted Typed IR, never labels or audit recovery."""

import copy
import json

import pytest
from combat_typed_fixtures import bound_draft, typed_damage, typed_skill
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_numeric_generation_browser import _complete_numeric_proposal
from test_combat_skillkit_compact_generation import _concept_v2

from character_intelligence.combat_numeric_references import (
    build_authoring_numeric_catalog,
    merge_reference_repair,
)
from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    SkillMechanicIRV2,
    bind_authoring_skill_mechanic,
    numeric_action_target_id,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import (
    _authoring_c3_rule_values,
    _authoring_numeric_coverage_issues,
)


def _replace_skill(draft: CombatAuthoringDraftV1, slot: str, mechanic) -> None:
    """Bind one synthetic Typed Skill and its exact readable projection."""
    from character_intelligence.combat_skillkit_creative_ir import extract_authoring_draft

    projected = extract_authoring_draft(
        {"skills": {slot: mechanic.model_dump(mode="json")}}, draft.run_id,
    ).skills[slot]
    previous = draft.skills.get(slot)
    if previous is not None:
        projected = projected.model_copy(update={
            "name": previous.name,
            "description": previous.description,
            "trigger": previous.trigger,
        })
    draft.skills[slot] = bind_authoring_skill_mechanic(projected, mechanic)


def _draft(
    name="合成巡夜人",
    *,
    skills=None,
    states=None,
    resource=None,
    constellations=None,
):
    resource = resource or {
        "resource_id": "spark", "name": "火花", "purpose": "合成资源。",
        "gained_by_slots": ["e"], "spent_by_slots": ["e"], "accumulates": True,
    }
    typed_states = states or [{"state_id": "glow", "name": "辉光", "purpose": "防护状态。", "lifecycle": "timed"}]
    mechanics = {"e": typed_skill("e", [
        typed_damage("挥击"),
        {"kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中获得火花",
         "target": "self", "reference_id": resource["resource_id"]},
    ], numeric_fields=["cooldown_seconds"])}
    mechanics.update(skills or {})
    draft = bound_draft(resources=[resource], skills=mechanics, states=typed_states)
    draft.character_name = name
    draft.r_status = "NO_SKILL"
    _replace_skill(draft, "e", mechanics["e"])
    if "support" in mechanics:
        _replace_skill(draft, "support", mechanics["support"])
    draft.numeric = CombatAuthoringNumericIRV1(
        values=[],
        constellations=constellations or [{"id": "C1", "name": "守夜", "effect": "攻击伤害提高并返还1层资源。"}],
    )
    return draft


def _action_target(draft: CombatAuthoringDraftV1, slot="e", *, kind="damage", hint="") -> str:
    mechanic = draft.skills[slot].typed_mechanic
    matches = [
        action for action in mechanic.actions
        if action.kind == kind and hint in action.trigger_text
    ]
    assert len(matches) == 1, (slot, kind, hint, matches)
    return numeric_action_target_id(slot, "main", matches[0])


def _entry(identifier="fresh_multiplier", target=None, unit="%ATK"):
    scaled = unit == "%ATK"
    return {
        "authoring_id": identifier, "target_id": target, "label": "伤害", "unit": unit,
        "value": "62.4", "level_12": "124.8" if scaled else None,
        "level_15": "148.5" if scaled else None,
    }


def test_new_parameter_identity_is_independent_of_exact_mechanism_target():
    draft = _draft()
    target_id = _action_target(draft)
    catalog = build_authoring_numeric_catalog(draft)
    proposal = CombatAuthoringNumericIRV1(values=[_entry(target=target_id)])
    resolved, errors = catalog.resolve(proposal)
    assert not errors
    assert resolved.values[0].authoring_id == "fresh_multiplier"
    assert resolved.values[0].target_id == target_id
    assert "fresh_multiplier" not in catalog.targets
    assert catalog.targets[target_id]["skill_slot"] == "e"
    assert catalog.targets[target_id]["kind"] == "damage"


@pytest.mark.parametrize("identifier,target,unit,rule", [
    ("e_invented", None, "%ATK", "NUMERIC_TARGET_REFERENCE_REQUIRED"),
    ("state_ghost_duration_seconds", None, "seconds", "NUMERIC_TARGET_REFERENCE_REQUIRED"),
    ("wrong", "resource_nonexistent_cap", "层", "NUMERIC_TARGET_UNKNOWN"),
    ("wrong", "state_glow_duration_seconds", "层", "NUMERIC_TARGET_UNIT_MISMATCH"),
])
def test_unknown_or_mistyped_targets_are_rejected(identifier, target, unit, rule):
    _, errors = build_authoring_numeric_catalog(_draft()).resolve(
        CombatAuthoringNumericIRV1(values=[_entry(identifier, target, unit)])
    )
    assert errors[0]["rule_code"] == rule
    assert errors[0]["field_path"].startswith("values[0].")


def test_exact_resource_target_preserves_numbers_units_and_growth():
    entry = _entry("parameter_cap", "resource_spark_cap", "层")
    proposal = CombatAuthoringNumericIRV1(values=[entry])
    resolved, errors = build_authoring_numeric_catalog(_draft()).resolve(proposal)
    assert not errors
    assert resolved.values[0].target_id == "resource_spark_cap"
    assert resolved.values[0].model_dump(exclude={"target_id", "target_fingerprint"}) == proposal.values[0].model_dump(exclude={"target_id", "target_fingerprint"})


def test_legacy_timed_resource_text_does_not_create_a_state_target():
    draft = _draft()
    draft.core_concept["resources"].append({
        "resource_id": "sample_stack", "name": "采样", "purpose": "合成资源。",
        "gained_by_slots": ["e"], "spent_by_slots": ["e"], "accumulates": True,
    })
    draft.states = ["采样 · 记录命中顺序的资源，用于E提前结算 · timed"]
    draft.typed_states = None
    draft.typed_states_binding_fingerprint = None

    catalog = build_authoring_numeric_catalog(draft)
    assert "state_sample_stack_duration_seconds" not in catalog.targets
    assert any(gap["rule_code"] == "TYPED_STATE_SOURCE_MISSING" for gap in catalog.gaps)
    draft.states[0] = "采样 · 记录命中顺序的资源，用于E提前结算 · non_timed · 确认：不随时间过期"
    revised = build_authoring_numeric_catalog(draft)
    assert "state_sample_stack_duration_seconds" not in revised.targets
    assert revised.gaps == catalog.gaps


def test_saved_typed_state_and_creator_supply_aura_duration_target():
    resource = {
        "resource_id": "spark", "name": "火花", "purpose": "合成资源。",
        "gained_by_slots": ["e"], "spent_by_slots": ["e"], "accumulates": True,
    }
    support = typed_skill("support", [{
        "kind": "state_apply", "machine_event": "legal_support_switch", "trigger_text": "支援入场创建光环",
        "target": "team", "reference_id": "frost_sampling_aura", "state_operation": "create",
    }])
    draft = _draft(
        skills={"support": support},
        states=[{"state_id": "frost_sampling_aura", "name": "凝霜采样光环", "purpose": "全队凝霜伤害提升。", "lifecycle": "timed"}],
        resource=resource,
    )
    relations = next(obj for obj in build_authoring_numeric_catalog(draft).objects if obj.get("type") == "state_relations")
    assert relations["id"] == "frost_sampling_aura"
    assert relations["relations"] == [{
        "skill_slot": "support", "kind": "state_apply",
        "machine_event": "legal_support_switch", "operation": "create",
    }]
    catalog = build_authoring_numeric_catalog(draft)
    target_id = "state_frost_sampling_aura_duration_seconds"
    assert catalog.targets[target_id]["field_path"] == "states.frost_sampling_aura.duration_seconds"
    proposal = CombatAuthoringNumericIRV1(values=[{
        "authoring_id": target_id, "label": "凝霜采样光环持续时间", "value": "8",
        "unit": "seconds", "level_12": None, "level_15": None,
    }])
    resolved, errors = catalog.resolve(proposal)
    assert not errors
    assert resolved.values[0].target_id == target_id
    assert not any(issue["rule_code"] == "NUMERIC_STATE_DURATION_REQUIRED"
                   for issue in _authoring_numeric_coverage_issues(draft, proposed_numeric=resolved, reference_catalog=catalog))


def test_reference_repair_preserves_valid_values_and_refuses_numeric_rerolls():
    draft = _draft()
    damage_target = _action_target(draft)
    resource_target = _action_target(draft, kind="resource_gain", hint="命中")
    original = CombatAuthoringNumericIRV1(values=[
        _entry("valid", damage_target), _entry("unknown", None, "resource_units"),
    ])
    fixed = CombatAuthoringNumericIRV1(values=[_entry("unknown", resource_target, "resource_units")])
    result = merge_reference_repair(original, fixed, locked_ids={"valid"})
    assert result.values[0] == original.values[0]
    assert result.values[1].target_id == resource_target
    changed = fixed.model_copy(deep=True)
    changed.values[0].value += 1
    with pytest.raises(ValueError, match="changed a value"):
        merge_reference_repair(original, changed)
    with pytest.raises(ValueError, match="valid binding"):
        merge_reference_repair(original, CombatAuthoringNumericIRV1(values=[_entry("valid", "resource_e_main_not_real")]), locked_ids={"valid"})
    additional = CombatAuthoringNumericIRV1(values=[_entry("new_duration", "state_glow_duration_seconds", "seconds")])
    result = merge_reference_repair(original, additional, missing_targets={"state_glow_duration_seconds"})
    assert result.values[:2] == original.values
    with pytest.raises(ValueError, match="undeclared target"):
        merge_reference_repair(original, additional)


def test_two_parameters_cannot_hide_an_uncovered_typed_action():
    draft = _draft()
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"),
        "actions": [*draft.skills["e"].typed_mechanic.actions, typed_damage("再次命中")],
    })
    _replace_skill(draft, "e", mechanic)
    targets = [
        _action_target(draft, hint="挥击"),
        _action_target(draft, hint="再次命中"),
    ]
    proposal = CombatAuthoringNumericIRV1(values=[
        _entry("first", targets[0]), _entry("second", targets[0]),
    ])
    issues = _authoring_numeric_coverage_issues(draft, proposed_numeric=proposal)
    assert any(item["field_path"] == "numeric.values.e.damage" for item in issues)


def test_catalog_is_character_independent_and_does_not_infer_constellation_targets():
    catalogs = [build_authoring_numeric_catalog(_draft(name)) for name in ("巡夜人", "旧港药师")]
    assert set(catalogs[0].targets) == set(catalogs[1].targets)
    assert not any(target.get("constellation_id") for target in catalogs[0].targets.values())
    for catalog in catalogs:
        assert "damage_e_main_0" not in catalog.targets
        assert any(target.get("skill_slot") == "e" and target.get("kind") == "damage"
                   for target in catalog.targets.values())


def test_healer_and_new_parameters_use_their_own_typed_mechanism_inventory():
    support = typed_skill("support", [
        {"kind": "heal", "machine_event": "legal_support_switch", "trigger_text": "入场回复生命", "target": "team", "unit": "flat"},
        {"kind": "shield", "machine_event": "legal_support_switch", "trigger_text": "入场提供护盾", "target": "team", "unit": "flat"},
    ])
    draft = _draft("旧港药师", skills={"support": support})
    heal_target = _action_target(draft, "support", kind="heal")
    shield_target = _action_target(draft, "support", kind="shield")
    draft.numeric.values = CombatAuthoringNumericIRV1(values=[_entry("old_heal", heal_target, "flat")]).values
    catalog = build_authoring_numeric_catalog(draft)
    resolved, errors = catalog.resolve(CombatAuthoringNumericIRV1(values=[_entry("new_shield", shield_target, "flat")]))
    assert not errors
    assert resolved.values[0].target_id == shield_target
    _, errors = catalog.resolve(CombatAuthoringNumericIRV1(values=[_entry("unknown_damage", "damage_e_main_0", "%ATK")]))
    assert errors[0]["rule_code"] == "NUMERIC_TARGET_UNKNOWN"


def test_saved_typed_sources_survive_rename_but_text_changes_invalidate_them():
    draft = _draft()
    target_id = _action_target(draft)
    old_audit = {
        "stage": "authoring_skill", "target_slot": "e", "proposal_applied": True,
        "proposal_payload": draft.skills["e"].model_dump(mode="json"),
        "proposal_ir": {"skill": {"numeric_fields": ["charges"]}},
        "proposal_mechanic_program": {"rules": [{"effect": {"amount_parameter_id": "e_reactive_damage_0_amount"}}]},
    }
    draft.skills["e"].name = "新名称"
    catalog = build_authoring_numeric_catalog(draft, [old_audit])
    assert "skill_e_cooldown_seconds" in catalog.targets
    assert "skill_e_charges" not in catalog.targets
    assert "mechanic_e_reactive_damage_0_amount" not in catalog.targets

    legacy = draft.model_copy(deep=True)
    legacy.skills["e"].typed_mechanic = None
    legacy.skills["e"].mechanic_binding_fingerprint = None
    legacy_catalog = build_authoring_numeric_catalog(legacy, [old_audit])
    assert target_id not in legacy_catalog.targets
    assert "skill_e_cooldown_seconds" not in legacy_catalog.targets
    assert any(gap["rule_code"] == "TYPED_MECHANIC_SOURCE_MISSING" for gap in legacy_catalog.gaps)

    draft.skills["e"].actions.append("damage · 替换过的机制 · selected_enemy · flat · 改动")
    stale_catalog = build_authoring_numeric_catalog(draft, [old_audit])
    assert target_id not in stale_catalog.targets
    assert "skill_e_cooldown_seconds" not in stale_catalog.targets
    assert any(gap["rule_code"] == "TYPED_MECHANIC_TEXT_OUT_OF_SYNC" for gap in stale_catalog.gaps)


@pytest.mark.parametrize("legacy_failure", [False, True])
def test_fake_provider_retry_repairs_only_references_and_reloads_same_proposal(tmp_path, legacy_failure):
    """Exercise the real live adapter, audit store and one-call-per-request budget."""
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    concept = _concept_v2()
    authoring = _authoring_response()
    authoring["mechanism_notes"] = []
    if isinstance(authoring.get("mechanic_program"), dict):
        authoring["mechanic_program"]["capability_gaps"] = []
    proposal = _complete_numeric_proposal(authoring, concept)
    original_id = proposal["values"][0]["authoring_id"]
    proposal["values"][0]["authoring_id"] = "new_authored_value"
    target_id = proposal["values"][0]["target_id"]
    proposal["values"][0]["target_id"] = None
    corrected = copy.deepcopy(proposal["values"][0])
    corrected["target_id"] = target_id
    corrected_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [corrected],
        "constellations": [],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(_numeric_proposal_with_basis(proposal)), "stop"),
        (json.dumps(_numeric_proposal_with_basis(corrected_proposal)), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "reference.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        # This local numeric test starts after the VNext Stage B skill proposal
        # has been accepted; bind that saved Typed source as the post-acceptance
        # fixture instead of asking a pending text-only draft to invent targets.
        accepted_run = service._load_generation_run(run_id)
        service._merge_missing_authoring_skills(accepted_run, accepted_run.skill_proposal)
        url = _url(run_id)
        current = client.get(url).json()
        effect, slots = _authoring_c3_rule_values(include_r=False)
        constellations = [{"id": f"C{i}", "name": f"测试{i}", "effect": "保留现有设计"} for i in range(1, 7)]
        constellations[2].update({"effect": effect, "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": slots}})
        draft = {**current["draft"], "numeric": {"values": [], "constellations": constellations}}
        before = client.put(url, json={"expected_revision": current["revision"], "draft": draft, "base_draft": current["draft"]}).json()
        request = {"expected_revision": before["revision"], "proposal_scope": "numbers", "allow_unapplied_retry": True}
        failure = client.post(f"{url}/propose-numeric", json=request)
        assert failure.status_code == 422, failure.text
        failure_details = failure.json()["error"].get("details", {})
        assert "new_authored_value" in json.dumps(failure_details, ensure_ascii=False), failure.text
        assert client.get(url).json()["draft"] == before["draft"]
        if legacy_failure:
            # Reproduce a pre-contract audit that has a saved revision but no digest.
            with PersistenceUnitOfWork(service.database_path) as unit:
                saved_run = unit.combat_skillkit_generation_runs.get(run_id)
                audits = copy.deepcopy(saved_run.audits)
                audits[-1]["reason_code"] = "AUTHORING_NUMERIC_ID_SCOPE_INVALID"
                audits[-1].pop("numeric_reference_source_digest", None)
                unit.combat_skillkit_generation_runs.update(run_id, expected_revision=saved_run.revision, audits=audits)
                unit.commit()
        success = client.post(f"{url}/propose-numeric", json=request)
        assert success.status_code == 200, success.text
        assert success.json()["provider_call_count"] == 1
        restored = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]
        assert restored["mapping_status"] == "MAPPED"
        assert restored["numeric_target_catalog_digest"] == success.json()["numeric_target_catalog_digest"]
        assert before["numeric_target_catalog"]["catalog_digest"] == success.json()["numeric_target_catalog_digest"]
        assert restored["numeric"]["values"][0]["authoring_id"] == "new_authored_value"
        assert original_id == "e_damage"
        assert len(provider.requests) == 4
        prompt = json.loads(provider.requests[-1]["messages"][-1]["content"])
        assert prompt["reference_repair"]["repair_entries"][0]["authoring_id"] == "new_authored_value"
        assert len(prompt["reference_repair"]["locked_entries"]) == len(proposal["values"]) - 1
        assert prompt["mechanism_reference_catalog"]["targets"]
        assert prompt["mechanism_reference_catalog"]["catalog_digest"] == success.json()["numeric_target_catalog_digest"]
        assert all(item["target_fingerprint"] for item in restored["numeric"]["values"])
        assert all(not item["level_values"] for item in restored["numeric"]["values"] if item["unit"] in {"resource_units", "seconds", "charges"})
        assert client.get(url).json()["draft"] == before["draft"]
        forged = copy.deepcopy(before["draft"])
        forged["numeric"]["values"] = copy.deepcopy(success.json()["numeric"]["values"])
        forged["numeric"]["values"][0]["target_id"] = "resource_frost_momentum_cap"
        rejected = client.put(url, json={"expected_revision": before["revision"], "base_draft": before["draft"], "draft": forged,
            "accepted_numeric_proposal_id": success.json()["attempt_id"],
            "accepted_numeric_value_ids": [item["authoring_id"] for item in success.json()["numeric"]["values"]]})
        assert rejected.status_code == 409, rejected.text
        assert client.get(url).json()["draft"] == before["draft"]
        unrelated = copy.deepcopy(forged)
        unrelated["numeric"]["values"] = copy.deepcopy(success.json()["numeric"]["values"])
        unrelated["numeric"]["constellations"][0]["effect"] = "未审核的机制修改"
        rejected = client.put(url, json={"expected_revision": before["revision"], "base_draft": before["draft"], "draft": unrelated,
            "accepted_numeric_proposal_id": success.json()["attempt_id"],
            "accepted_numeric_value_ids": [item["authoring_id"] for item in success.json()["numeric"]["values"]]})
        assert rejected.status_code == 409
        assert client.get(url).json()["draft"] == before["draft"]
