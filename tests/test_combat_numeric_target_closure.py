"""Numeric catalog targets are closed over the saved Typed IR inventory."""

from combat_typed_fixtures import bound_draft, typed_damage, typed_skill

from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    SkillMechanicIRV2,
    bind_authoring_skill_mechanic,
    numeric_action_target_id,
)


def _replace_skill(draft: CombatAuthoringDraftV1, slot: str, mechanic) -> None:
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


def _draft():
    resource = {
        "resource_id": "charge", "name": "电荷", "purpose": "合成资源。",
        "gained_by_slots": ["e"], "spent_by_slots": ["e"], "accumulates": True,
    }
    e = typed_skill("e", [
        typed_damage("放电伤害"),
        {"kind": "resource_spend", "machine_event": "direct_hit", "trigger_text": "消耗全部电荷",
         "target": "self", "reference_id": "charge"},
    ], numeric_fields=["cooldown_seconds"])
    draft = bound_draft(
        resources=[resource], skills={"e": e},
        states=[{"state_id": "glow", "name": "余光", "purpose": "产生光亮。", "lifecycle": "timed"}],
    )
    draft.character_name = "合成观测员"
    draft.r_status = "NO_SKILL"
    _replace_skill(draft, "e", e)
    draft.numeric = CombatAuthoringNumericIRV1()
    return draft


def _target(draft, slot="e", kind="damage", trigger=""):
    actions = draft.skills[slot].typed_mechanic.actions
    matches = [action for action in actions if action.kind == kind and trigger in action.trigger_text]
    assert len(matches) == 1
    return numeric_action_target_id(slot, "main", matches[0])


def test_description_words_do_not_invent_runtime_fields():
    draft = _draft()
    draft.skills["e"].description = "无需冷却，演出约2秒；这些仅是描述文字。"
    catalog = build_authoring_numeric_catalog(draft)
    assert "skill_e_cooldown_seconds" in catalog.targets
    assert "skill_e_duration_seconds" not in catalog.targets


def test_unidentified_timed_declaration_is_a_gap_not_a_state_target():
    draft = _draft()
    draft.states = ["余光 · 产生光亮 · timed"]
    draft.typed_states = None
    draft.typed_states_binding_fingerprint = None
    catalog = build_authoring_numeric_catalog(draft)
    assert not any(target["kind"] == "state_duration" for target in catalog.targets.values())
    assert any(gap["rule_code"] == "TYPED_STATE_SOURCE_MISSING" for gap in catalog.gaps)


def test_all_available_consumption_is_not_interpreted_as_a_fixed_cost():
    draft = _draft()
    catalog = build_authoring_numeric_catalog(draft)
    spend = next(target for target in catalog.targets.values() if target["kind"] == "resource_spend")
    assert spend.get("fixed_value") is None
    assert "quantity_semantics" not in spend
    assert not any(obj.get("quantity_semantics") == "ALL_AVAILABLE" for obj in catalog.objects)
    assert _target(draft, kind="resource_spend", trigger="消耗全部") == spend["key"]


def test_constellation_effect_prose_does_not_create_numeric_targets():
    draft = _draft()
    draft.numeric = CombatAuthoringNumericIRV1(constellations=[{
        "id": "C6", "name": "谢幕", "effect": "命中后留下标记，持续6秒。命中时追加伤害；标记结束时造成一次伤害。",
    }, {"id": "C3", "name": "进修", "effect": "等级提高3级。"}])
    catalog = build_authoring_numeric_catalog(draft)
    assert not any(target.get("constellation_id") for target in catalog.targets.values())
    assert not any(target.get("fixed_value") for target in catalog.targets.values())


def test_growth_and_source_identity_are_explicit_catalog_contracts():
    draft = _draft()
    target_id = _target(draft)
    catalog = build_authoring_numeric_catalog(draft)
    target = catalog.targets[target_id]
    assert target["growth_scaled"] is True
    assert target["growth_policy"] == "REQUIRED"
    assert len(target["source_fingerprint"]) == 64


def test_changed_readable_action_does_not_reuse_a_saved_typed_target():
    draft = _draft()
    catalog = build_authoring_numeric_catalog(draft)
    target_id = _target(draft)
    proposal = CombatAuthoringNumericIRV1(values=[{
        "authoring_id": "ratio", "target_id": target_id, "label": "倍率", "unit": "%ATK", "value": "100",
    }])
    bound, errors = catalog.resolve(proposal)
    assert not errors
    draft.skills["e"].actions[0] = "damage · 另一个触发 · selected_enemy · percent_atk · 新动作"
    stale = build_authoring_numeric_catalog(draft)
    assert target_id not in stale.targets
    _, errors = stale.resolve(bound)
    assert errors[0]["rule_code"] == "NUMERIC_TARGET_UNKNOWN"
    assert any(gap["rule_code"] == "TYPED_MECHANIC_TEXT_OUT_OF_SYNC" for gap in stale.gaps)


def test_fixed_resource_amount_is_not_guessed_from_detail_text():
    draft = _draft()
    gain = {
        "kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "获得2层电荷",
        "target": "self", "reference_id": "charge",
    }
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"), "actions": [gain],
    })
    _replace_skill(draft, "e", mechanic)
    catalog = build_authoring_numeric_catalog(draft)
    target_id = _target(draft, kind="resource_gain")
    target = catalog.targets[target_id]
    assert target.get("fixed_value") is None
    assert target["kind"] == "resource_gain"
    proposal = CombatAuthoringNumericIRV1(values=[{
        "authoring_id": "gain", "target_id": target_id, "label": "获得量", "unit": "层", "value": "2",
    }])
    bound, errors = catalog.resolve(proposal)
    assert not errors
    assert bound.values[0].target_id == target_id


def test_reordered_actions_keep_identity_and_unlabelled_aliases_are_rejected():
    draft = _draft()
    first = typed_damage("第一段挥击")
    second = typed_damage("第三段折返命中")
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"), "actions": [first, second],
    })
    _replace_skill(draft, "e", mechanic)
    before = {_target(draft, trigger="第一段"): "first", _target(draft, trigger="第三段"): "third"}
    mechanic = SkillMechanicIRV2.model_validate({
        **mechanic.model_dump(mode="json"), "actions": [second, first],
    })
    _replace_skill(draft, "e", mechanic)
    after = {_target(draft, trigger="第一段"): "first", _target(draft, trigger="第三段"): "third"}
    assert before == after
    unbound = CombatAuthoringNumericIRV1(values=[{
        "authoring_id": "ba_1_hit1_mult", "label": "第一段", "unit": "%ATK", "value": "100",
    }])
    _, errors = build_authoring_numeric_catalog(draft).resolve(unbound)
    assert errors[0]["rule_code"] == "NUMERIC_TARGET_REFERENCE_REQUIRED"


def test_description_only_effects_do_not_require_fake_numbers():
    from web.services.combat_designer import _authoring_finalization_issues

    draft = _draft()
    draft.core_concept = {"resources": []}
    draft.states = []
    draft.skills["e"].typed_mechanic = None
    draft.skills["e"].mechanic_binding_fingerprint = None
    draft.skills["e"].description = "向队友致意。"
    draft.skills["e"].actions = ["播放问候动作"]
    draft.numeric = CombatAuthoringNumericIRV1()
    catalog = build_authoring_numeric_catalog(draft)
    assert not catalog.targets
    assert not any(issue["field_path"] == "numeric.values" for issue in _authoring_finalization_issues(draft))


def test_resource_and_state_namespaces_remain_distinct_in_the_saved_catalog():
    draft = _draft()
    state_apply = {
        "kind": "state_apply", "machine_event": "direct_hit", "trigger_text": "命中创建标记",
        "target": "selected_enemy", "reference_id": "charge", "state_operation": "create",
    }
    state = {"state_id": "charge", "name": "电荷标记", "purpose": "标记目标。", "lifecycle": "persistent"}
    from pydantic import TypeAdapter

    from character_intelligence.combat_skillkit_creative_ir import (
        StateMechanicIRV2,
        bind_authoring_typed_states,
    )
    typed_states = [TypeAdapter(StateMechanicIRV2).validate_python(state)]
    draft = bind_authoring_typed_states(draft, typed_states)
    draft.states = ["电荷标记 · 标记目标 · persistent"]
    draft = bind_authoring_typed_states(draft, typed_states)
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"), "actions": [state_apply],
    })
    _replace_skill(draft, "e", mechanic)
    catalog = build_authoring_numeric_catalog(draft)
    assert not any(gap["rule_code"] == "TYPED_STATE_REFERENCE_UNRESOLVED" for gap in catalog.gaps)
    typed_state = next(obj for obj in catalog.objects if obj.get("type") == "typed_state")
    resource = next(obj for obj in catalog.objects if obj.get("type") == "resource")
    assert typed_state["state_id"] == resource["resource_id"] == "charge"
    assert not resource["relations"]


def test_resource_slot_authorization_cannot_be_changed_by_numeric_generation():
    draft = _draft()
    draft.core_concept["resources"][0]["gained_by_slots"] = ["basic_attack"]
    gain = {
        "kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中获得电荷",
        "target": "self", "reference_id": "charge",
    }
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"), "actions": [gain],
    })
    _replace_skill(draft, "e", mechanic)
    catalog = build_authoring_numeric_catalog(draft)
    resource_target = next(target for target in catalog.targets.values() if target["kind"] == "resource_gain")
    assert resource_target["eligible"] is False
    assert any(gap["rule_code"] == "RESOURCE_DIRECTION_CONFLICT" for gap in catalog.gaps)


def test_unknown_numeric_field_does_not_get_inferred_from_human_readable_fields():
    draft = _draft()
    draft.skills["e"].required_numeric_fields = ["skill_e_unregistered_field"]
    catalog = build_authoring_numeric_catalog(draft)
    assert "skill_e_unregistered_field" not in catalog.targets
    assert any(gap["rule_code"] == "TYPED_MECHANIC_TEXT_OUT_OF_SYNC" for gap in catalog.gaps)


def test_legacy_enemy_target_preserves_the_explicit_resource_reference():
    """A typed resource action retains its reference regardless of display target wording."""
    draft = _draft()
    gain = {
        "kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中获得2层电荷",
        "target": "enemy", "reference_id": "charge",
    }
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"), "actions": [gain],
    })
    _replace_skill(draft, "e", mechanic)
    catalog = build_authoring_numeric_catalog(draft)
    resource_target = next(target for target in catalog.targets.values() if target["kind"] == "resource_gain")
    assert resource_target["eligible"] is True
    assert not any(gap["rule_code"] == "RESOURCE_REFERENCE_UNDECLARED" for gap in catalog.gaps)
    resource = next(obj for obj in catalog.objects if obj.get("type") == "resource" and obj.get("resource_id") == "charge")
    assert resource["relations"][0]["skill_slot"] == "e"
    assert resource["relations"][0]["operation"] == "resource_gain"


def test_all_available_spend_has_no_false_compiler_mismatch_and_still_checks_slot_auth():
    draft = _draft()
    spend = {
        "kind": "resource_spend",
        "machine_event": "on_use",
        "trigger_text": "消耗全部可用电荷",
        "target": "self",
        "reference_id": "charge",
        "spend_policy": "ALL_AVAILABLE",
        "receipt_ref": "e_spend_receipt",
    }
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"),
        "actions": [typed_damage("放电伤害"), spend],
    })
    _replace_skill(draft, "e", mechanic)

    catalog = build_authoring_numeric_catalog(draft)
    assert not any(gap["rule_code"] == "TYPED_NUMERIC_TARGET_COMPILER_MISMATCH" for gap in catalog.gaps)
    resource = next(obj for obj in catalog.objects if obj.get("type") == "resource" and obj.get("resource_id") == "charge")
    assert any(rel["operation"] == "resource_spend" and rel["skill_slot"] == "e" for rel in resource["relations"])

    draft.core_concept["resources"][0]["spent_by_slots"] = ["q"]
    unauthorized = build_authoring_numeric_catalog(draft)
    assert any(gap["rule_code"] == "RESOURCE_DIRECTION_CONFLICT" for gap in unauthorized.gaps)


def test_action_runtime_gap_stays_in_runtime_gaps_but_does_not_block_static_finalization():
    from web.services.combat_designer import _authoring_finalization_issues, _authoring_runtime_gaps

    draft = _draft()
    unmapped_damage = {
        "kind": "damage",
        "machine_event": None,
        "trigger_text": "尾段收招伤害",
        "target": "enemy",
        "unit": "percent_atk",
        "detail": "尚无独立 Runtime 事件",
    }
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"),
        "actions": [unmapped_damage],
    })
    _replace_skill(draft, "e", mechanic)

    catalog = build_authoring_numeric_catalog(draft)
    assert any(gap["rule_code"] == "ACTION_RUNTIME_GAP" for gap in catalog.gaps)
    runtime_gaps = _authoring_runtime_gaps(draft)
    assert any(gap["rule_code"] == "ACTION_RUNTIME_EVENT_GAP" for gap in runtime_gaps)

    finalization_issues = _authoring_finalization_issues(draft, reference_catalog=catalog)
    assert not any(
        "尚未映射到可执行 Runtime 事件" in issue["message"]
        for issue in finalization_issues
    )


def test_receipt_bound_spend_without_program_reports_exact_skill_and_action():
    from web.services.combat_designer import _authoring_finalization_issues

    draft = _draft()
    for slot in ("basic_attack", "passive", "q", "support"):
        _replace_skill(draft, slot, typed_skill(slot, [typed_damage(f"{slot}伤害")]))
    spend = {
        "kind": "resource_spend",
        "machine_event": "on_use",
        "trigger_text": "施放时清空残存电荷",
        "target": "self",
        "reference_id": "charge",
        "spend_policy": "ALL_AVAILABLE",
        "receipt_ref": "e_spend_receipt",
    }
    mechanic = SkillMechanicIRV2.model_validate({
        **draft.skills["e"].typed_mechanic.model_dump(mode="json"),
        "actions": [typed_damage("放电伤害"), spend],
    })
    _replace_skill(draft, "e", mechanic)

    catalog = build_authoring_numeric_catalog(draft)
    issues = _authoring_finalization_issues(draft, reference_catalog=catalog)
    contract_issues = [item for item in issues if item["rule_code"] == "TYPED_MECHANIC_CONTRACT_INVALID"]
    assert len(contract_issues) == 1
    assert contract_issues[0]["field_path"] == "skills.e.mechanic_ir.main.actions[1]"
    assert "e_spend_receipt" in contract_issues[0]["message"]
    assert "ALL_AVAILABLE" in contract_issues[0]["message"]
    assert "施放时清空残存电荷" in contract_issues[0]["message"]
