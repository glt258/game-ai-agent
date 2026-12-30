"""R creation keeps Stage A frozen while requesting executable, scoped designs."""

import copy
import hashlib
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring
from test_combat_designer_staged_generation import (
    FakeProvider,
    _legacy_mechanics_as_intent,
    _poll,
    _service,
)
from test_combat_optional_r import _assert_authoring_draft_unchanged, _r_response
from test_combat_skillkit_compact_generation import _base_kit, _concept_v2, _mechanics_v2, _numeric

from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    CombatAuthoringSkillIntentIRV1,
    CombatAuthoringSkillIRV1,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIntentIRV1,
    CombatSkillKitMechanicIRV2,
    CreativeIRValidationError,
    build_numeric_targets,
    compile_authoring_skill_intent,
    compile_creative_ir_to_skillkit_v2,
    compile_reactive_damage_mechanic_program,
    compile_skillkit_mechanic_intent,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import MechanicProgramProposalV1
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import _generic_events_from_simulation, simulate_combat_skillkits


def _reactive_rule_id(rules):
    matches = [rule.rule_id for rule in rules if rule.rule_id.startswith("r_reactive_damage_")]
    assert len(matches) == 1, matches
    return matches[0]


def _numeric_with_resource_actions_under_cap(concept, mechanics, *, slots):
    """Keep synthetic per-slot awards within the Stage A cap for R-only assertions."""

    numeric = _numeric(concept, mechanics)
    prefixes = tuple(f"resource_{slot}_" for slot in slots)
    for target in build_numeric_targets(concept, mechanics):
        if target.key.startswith(prefixes):
            numeric.values[target.key] = Decimal("1")
    return numeric


def _typed_r_intent(skill, *, state_definitions=None):
    """Convert a legacy test fixture into the scoped semantic R contract."""
    converted = _legacy_mechanics_as_intent({
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": {"r": skill},
        "states": [],
        "mechanism_notes": [],
    })
    return CombatAuthoringSkillIntentIRV1.model_validate({
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "r",
        "skill": converted["skills"]["r"],
        "state_definitions": state_definitions or [],
    })


def _typed_stateful_r_intent(*, lifecycle="event_bound", expires_on_intent="target_invalidated"):
    state = {"namespace": "state", "id": "return_mark"}
    definition = {
        "state": state,
        "name": "返场记号",
        "purpose": "记录R命中目标的后续结算资格",
        "lifecycle": lifecycle,
        "expires_on_intent": expires_on_intent,
    }
    return {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "r",
        "skill": {
            "status": "DEFINED",
            "name": "安可记号",
            "description": "R使用时标记目标，命中时结算标记并追加伤害。",
            "input_type": "direct_action",
            "trigger": "主动使用R",
            "role_in_loop": "payoff",
            "activation_cost_mode": "COOLDOWN",
            "actions": [
                {
                    "kind": "damage",
                    "timing_intent": "direct_hit",
                    "trigger_text": "R命中造成凝霜伤害",
                    "target": "enemy",
                    "unit": "percent_atk",
                },
                {
                    "kind": "state_apply",
                    "timing_intent": "activation",
                    "trigger_text": "使用R时给目标留下记号",
                    "target": "enemy",
                    "state": state,
                    "state_operation": "create",
                },
                {
                    "kind": "state_consume",
                    "timing_intent": "direct_hit",
                    "trigger_text": "R命中时结算记号",
                    "target": "enemy",
                    "state": state,
                    "state_operation": "consume_on_direct_hit",
                },
                {
                    "kind": "damage",
                    "timing_intent": "state_consumed",
                    "trigger_text": "记号结算时追加凝霜伤害",
                    "target": "enemy",
                    "unit": "percent_atk",
                    "condition_state": state,
                },
            ],
            "numeric_fields": ["cooldown_seconds"],
        },
        "state_definitions": [definition],
    }


def _typed_reactive_r_intent(*, lifecycle="persistent", expires_on_intent=None):
    """High-level R response with a cross-skill one-shot state-conditioned hit."""
    state = {"namespace": "state", "id": "mode_mark"}
    definition = {
        "state": state,
        "name": "合成标记",
        "purpose": "R命中后保留一张纸牌，等待普攻或E命中兑现",
        "lifecycle": lifecycle,
    }
    if lifecycle == "event_bound":
        definition["expires_on_intent"] = expires_on_intent
    return {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "r",
        "skill": {
            "status": "DEFINED",
            "name": "合成后续攻击",
            "description": "R命中后留下合成标记，等待后续普攻或E命中兑现一次返场伤害。",
            "input_type": "direct_action",
            "trigger": "主动使用并命中时",
            "role_in_loop": "follow_up",
            "activation_cost_mode": "COOLDOWN",
            "actions": [
                {
                    "kind": "damage",
                    "timing_intent": "direct_hit",
                    "trigger_text": "R命中造成伤害",
                    "target": "all_enemies",
                    "unit": "percent_atk",
                },
                {
                    "kind": "state_apply",
                    "timing_intent": "direct_hit",
                    "trigger_text": "R命中后留下合成标记",
                    "target": "self",
                    "state": state,
                    "state_operation": "create_after_direct_hit",
                },
            ],
            "modes": [],
            "reactive_damage": [{
                "state": state,
                "source_skill_slots": ["basic_attack", "e"],
                "target": "all_enemies",
                "unit": "percent_atk",
                "growth_scaled": True,
                "consume_state": True,
                "trigger_text": "持有合成标记时，下一次普攻或E命中造成全体返场伤害并清除纸牌",
            }],
            "numeric_fields": ["cooldown_seconds"],
        },
        "state_definitions": [definition],
    }


def _followup_mark_r_intent():
    """Synthetic cast damage, target mark, and three independent hit sources."""
    return {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "r",
        "skill": {
            "status": "DEFINED",
            "name": "合成追击",
            "description": "R命中后为敌人留下限时回声；普攻、E或Q命中带回声的敌人时追加凝霜伤害并清除状态。",
            "input_type": "direct_action",
            "trigger": "释放R并命中",
            "role_in_loop": "payoff",
            "actions": [
                {
                    "kind": "damage",
                    "timing_intent": "activation",
                    "trigger_text": "释放R",
                    "target": "all_enemies",
                    "detail": "合成范围攻击，对范围内敌人造成凝霜伤害",
                    "unit": "percent_atk",
                },
                {
                    "kind": "state_apply",
                    "timing_intent": "direct_hit",
                    "trigger_text": "R命中敌人",
                    "target": "all_enemies",
                    "detail": "为命中的敌人附加回声",
                    "state": {"namespace": "state", "id": "followup_mark"},
                    "state_operation": "create_after_direct_hit",
                },
            ],
            "modes": [],
            "reactive_damage": [{
                "state": {"namespace": "state", "id": "followup_mark"},
                "source_skill_slots": ["basic_attack", "e", "q"],
                "target": "enemy",
                "unit": "percent_atk",
                "growth_scaled": True,
                "consume_state": True,
                "maximum_triggers": 1,
                "trigger_text": "合成突击手的普攻、E或Q命中带回声的敌人时追加一次凝霜伤害",
            }],
            "numeric_fields": [],
        },
        "state_definitions": [{
            "state": {"namespace": "state", "id": "followup_mark"},
            "name": "回声",
            "purpose": "由R施加在敌人身上的限时标记，后续指定技能命中时消费。",
            "lifecycle": "timed",
        }],
    }


def _mode_conditioned_r_response():
    """Reproduce the saved failure: a later basic/E hit is incorrectly put in R Mode."""
    state = {"namespace": "state", "id": "mode_mark"}
    return {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "r",
        "skill": {
            "status": "DEFINED",
            "name": "合成模式攻击",
            "description": "R命中后留下合成标记，下一次普通攻击或E命中时再次折返造成伤害。",
            "input_type": "direct_action",
            "trigger": "主动使用并命中时",
            "role_in_loop": "follow_up",
            "activation_cost_mode": "COOLDOWN",
            "actions": [
                {"kind": "damage", "timing_intent": "direct_hit", "trigger_text": "R纸牌折返命中", "target": "all_enemies", "unit": "percent_atk"},
                {"kind": "state_apply", "timing_intent": "direct_hit", "trigger_text": "R命中后留下合成标记", "target": "self", "state": state, "state_operation": "create_after_direct_hit"},
            ],
            "modes": [{
                "name": "安可返场",
                "condition": "持有合成标记时，下一次普通攻击或E命中",
                "actions": [
                    {"kind": "damage", "timing_intent": "direct_hit", "trigger_text": "合成标记触发返场", "target": "all_enemies", "unit": "percent_atk", "condition_state": state},
                    {"kind": "state_clear", "timing_intent": "direct_hit", "trigger_text": "返场伤害结算后清除合成标记", "target": "self", "state": state, "state_operation": "clear"},
                ],
            }],
            "numeric_fields": ["cooldown_seconds"],
        },
        "state_definitions": [{
            "state": state,
            "name": "合成标记",
            "purpose": "R命中后保留，使下一次普攻或E命中触发返场伤害",
            "lifecycle": "event_bound",
            "expires_on_intent": "direct_hit",
        }],
    }


def test_typed_intent_resolves_resource_and_state_ids_in_separate_namespaces():
    """A stable ID is valid only in its declared domain and typed reference slot."""
    concept = _concept_v2()
    resource_id = concept.resources[0].resource_id

    resource_as_state = copy.deepcopy(_r_response()["skill"])
    resource_as_state["actions"] = [{
        "kind": "state_apply", "machine_event": "direct_hit", "trigger_text": "创建状态",
        "target": "enemy", "reference_id": resource_id, "state_operation": "create",
    }]
    with pytest.raises(CreativeIRValidationError) as state_error:
        compile_authoring_skill_intent(_typed_r_intent(resource_as_state), concept)
    assert state_error.value.details["issues"][0]["rule_code"] == "RESOURCE_ID_USED_AS_STATE"

    state_as_resource = copy.deepcopy(_r_response()["skill"])
    state_as_resource["actions"] = [{
        "kind": "resource_spend", "machine_event": "on_use", "trigger_text": "支付资源",
        "target": "self", "reference_id": "frost_line",
    }]
    with pytest.raises(CreativeIRValidationError) as resource_error:
        compile_authoring_skill_intent(
            _typed_r_intent(state_as_resource), concept, existing_states=list(_mechanics_v2().states)
        )
    assert resource_error.value.details["issues"][0]["rule_code"] == "STATE_ID_USED_AS_RESOURCE"

    colliding_state = [{
        "state": {"namespace": "state", "id": resource_id},
        "name": "重名状态", "purpose": "验证命名空间冲突", "lifecycle": "timed",
    }]
    with pytest.raises(CreativeIRValidationError) as collision_error:
        compile_authoring_skill_intent(
            _typed_r_intent(_r_response()["skill"], state_definitions=colliding_state), concept
        )
    assert collision_error.value.details["issues"][0]["rule_code"] == "MECHANIC_ID_NAMESPACE_COLLISION"


def _failed_r_shape(*, long_description=True):
    """Sanitized replay of the saved response: spend + hit + unbound derived hit + null."""
    payload = _r_response()
    skill = payload["skill"]
    skill["description"] = "受控" * 61 if long_description else "一次可独立设计的受控 R。"
    hit = copy.deepcopy(skill["actions"][0])
    skill["actions"] = [
        {"kind": "resource_spend", "machine_event": "on_use", "trigger_text": "使用 R 时", "target": "self", "reference_id": _concept_v2().resources[0].resource_id},
        hit,
        {**hit, "machine_event": "state_consumed", "condition_state_id": None},
        {**hit, "machine_event": None},
    ]
    return payload


@pytest.mark.parametrize("failure", ["saved_response", "null_effect", "intent_only"])
def test_r_rejects_bad_semantics_and_reports_all_errors_before_repair(tmp_path, failure):
    bad = _failed_r_shape()
    if failure == "null_effect":
        bad = _r_response()
        bad["skill"]["actions"][0]["machine_event"] = None
    if failure == "intent_only":
        bad = _r_response()
        bad["skill"]["actions"] = [{"kind": "trigger", "machine_event": "next_actor_legal_direct_hit", "trigger_text": "队友命中", "target": "next_ally"}]
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), _authoring_response(), bad, bad,
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 422, response.text
        errors = response.json()["error"]["details"]["field_errors"]
        codes = {error["rule_code"] for error in errors}
        if failure == "saved_response":
            assert {"string_too_long", "RESOURCE_DIRECTION_CONFLICT", "ACTION_EVENT_UNSUPPORTED", "STATE_CONSUMPTION_PRECONDITION_REQUIRED", "R_ACTION_EVENT_REQUIRED"} <= codes
        else:
            assert "R_ACTION_EVENT_REQUIRED" in codes or "R_EXECUTABLE_EFFECT_REQUIRED" in codes
        _assert_authoring_draft_unchanged(before, client.get(url).json())
    assert len(provider.requests) == 4


def test_r_correction_gets_resource_free_design_path_and_actual_field_values(tmp_path):
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), _authoring_response(), _failed_r_shape(), _r_response(),
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 200, response.text
        assert response.json()["provider_call_count"] == 2
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=response.json()["attempt_id"])
    text = json.dumps(provider.requests[-1], ensure_ascii=False)
    for key in ("field_repair_feedback", "actual_value", "resource_independent_allowed", "resource_spend", "condition_state_id", "R_ACTION_EVENT_REQUIRED"):
        assert key in text
    assert len(provider.requests) == 4


@pytest.mark.parametrize("lifecycle", ["event_bound", "timed"])
def test_typed_r_state_lifecycle_repairs_compiles_saves_and_executes(tmp_path, lifecycle):
    """One typed response crosses every boundary and executes on the generic Runtime."""
    concept = _concept_v2()
    initial = _typed_stateful_r_intent(
        lifecycle="event_bound", expires_on_intent="state_consumed"
    )
    corrected = _typed_stateful_r_intent(
        lifecycle=lifecycle,
        expires_on_intent=("target_invalidated" if lifecycle == "event_bound" else None),
    )
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        concept.model_dump(mode="json"),
        _authoring_response(),
        initial,
        corrected,
    ]])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(
            url + "/propose-skill",
            json={"slot": "r", "expected_revision": before["revision"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["provider_call_count"] == 2
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=response.json()["attempt_id"])

        repair_request = json.dumps(provider.requests[-1], ensure_ascii=False)
        for value in (
            "state_definitions[0].expires_on_intent",
            "R_STATE_EXPIRY_NOT_REPRESENTABLE",
            "state_consumed",
            "supported_state_expiry_intents",
            "target_invalidated",
            "actual_state_definition",
        ):
            assert value in repair_request

        run = service._load_generation_run(run_id)
        proposal_audit = next(
            item for item in reversed(run.audits)
            if item.get("attempt_id") == response.json()["attempt_id"]
        )
        source_intent = CombatAuthoringSkillIntentIRV1.model_validate(
            proposal_audit["proposal_ir"]["source_intent_ir"]
        )
        compiled_proposal, added_states = compile_authoring_skill_intent(
            source_intent, concept
        )
        assert (
            compiled_proposal.skill.model_dump(mode="json")
            == proposal_audit["proposal_ir"]["skill"]
        )
        assert len(added_states) == 1
        assert added_states[0].lifecycle == lifecycle
        if lifecycle == "event_bound":
            assert added_states[0].expires_on == "target_invalidated"
        else:
            assert not hasattr(added_states[0], "expires_on")

        updated = copy.deepcopy(before["draft"])
        original_skills = copy.deepcopy(updated["skills"])
        updated["skills"]["r"] = response.json()["skill"]
        updated["r_status"] = "DEFINED"
        saved = client.put(
            url,
            json={"expected_revision": before["revision"], "draft": updated},
        )
        assert saved.status_code == 200, saved.text
        restored = client.get(url).json()
        assert restored["draft_id"] == before["draft_id"]
        assert restored["revision"] == before["revision"] + 1
        assert restored["draft"]["skills"]["r"]["name"] == corrected["skill"]["name"]
        for slot in ("basic_attack", "passive", "e", "q", "support"):
            assert restored["draft"]["skills"][slot] == original_skills[slot]
        run = service._load_generation_run(run_id)
        accepted_audit = next(
            item for item in reversed(run.audits)
            if item.get("attempt_id") == response.json()["attempt_id"]
        )
        assert accepted_audit["proposal_applied"] is True

    mechanics_payload = _mechanics_v2().model_dump(mode="json")
    mechanics_payload["skills"]["r"] = compiled_proposal.skill.model_dump(mode="json")
    mechanics_payload["states"].extend(
        state.model_dump(mode="json") for state in added_states
    )
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    numeric = _numeric(concept, mechanics)
    kit = compile_creative_ir_to_skillkit_v2(
        concept, mechanics, numeric, base_kit=_base_kit()
    )
    assert kit.execution_backend == "generic"
    state_spec = next(
        item for item in kit.mechanic_program.states
        if item.state_id == "return_mark"
    )
    assert state_spec.state_type == "target_mark"
    assert state_spec.owner_scope == "target"
    assert state_spec.lifecycle == lifecycle
    if lifecycle == "event_bound":
        assert state_spec.expires_on_event == "target_invalidated"
    else:
        assert state_spec.duration_parameter_id == "typed_r_return_mark_duration"
        assert kit.mechanic_program.parameters[state_spec.duration_parameter_id] == Decimal("10")

    actor = kit.character_id
    events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "r_first", "target_id": "enemy_1"},
        {"at_ms": 100, "kind": "direct_hit", "source_action_id": "r_first", "target_id": "enemy_1", "legal": True, "cause_damage_id": "r_first_hit"},
        {"at_ms": 11_000, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "r_second", "target_id": "enemy_2"},
    ]
    if lifecycle == "event_bound":
        events.append({"at_ms": 11_100, "kind": "target_invalidated", "target_id": "enemy_2"})
        final_hit_at = 11_200
    else:
        final_hit_at = 22_000
    events.append({"at_ms": final_hit_at, "kind": "direct_hit", "source_action_id": "r_second", "target_id": "enemy_2", "legal": True, "cause_damage_id": "r_second_hit"})
    runtime = service.simulate({
        "kits": [kit.model_dump(mode="json")],
        "initial_active_actor_id": actor,
        "team_rules": {},
        "events": events,
    })
    assert runtime["status"] == "COMPLETED", runtime
    trace = runtime["generic_mechanic"]["traces_by_actor"][actor]
    r_damage = [
        effect for effect in trace["effects"]
        if effect["effect_type"] == "damage" and effect["source"]["skill_slot"] == "r"
    ]
    assert len(r_damage) == 3
    assert any(
        effect["effect_type"] == "state_consume" and effect["state_id"] == "return_mark"
        for effect in trace["effects"]
    )
    assert trace["execution_evidence"]["rejected_operations"] == 0, trace["execution_evidence"]
    assert len(provider.requests) == 4


def test_invalid_state_lifecycle_correction_preserves_the_saved_draft(tmp_path):
    """A contradictory timed expiry stays a hard error after the one correction."""
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        _concept_v2().model_dump(mode="json"),
        _authoring_response(),
        _typed_stateful_r_intent(lifecycle="event_bound", expires_on_intent="state_consumed"),
        _typed_stateful_r_intent(lifecycle="timed", expires_on_intent="direct_hit"),
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(
            url + "/propose-skill",
            json={"slot": "r", "expected_revision": before["revision"]},
        )
        assert response.status_code == 422, response.text
        errors = response.json()["error"]["details"]["field_errors"]
        assert any(
            error["field_path"] == "state_definitions[0].expires_on_intent"
            and error["rule_code"] == "STATE_LIFECYCLE_EXPIRY_CONFLICT"
            for error in errors
        )
        _assert_authoring_draft_unchanged(before, client.get(url).json())
    repair_request = json.dumps(provider.requests[-1], ensure_ascii=False)
    assert "state_definitions[0].expires_on_intent" in repair_request
    assert "R_STATE_EXPIRY_NOT_REPRESENTABLE" in repair_request
    assert "lifecycle_choices" in repair_request
    assert "supported_state_expiry_intents" in repair_request
    assert len(provider.requests) == 4


def test_typed_reactive_r_compiles_executes_is_reviewed_and_survives_save(tmp_path):
    """A typed cross-skill state trigger runs through the existing generic interpreter."""
    concept = _concept_v2()
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        concept.model_dump(mode="json"),
        _authoring_response(),
        _mode_conditioned_r_response(),
        _typed_reactive_r_intent(),
    ]])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(
            url + "/propose-skill",
            json={"slot": "r", "expected_revision": before["revision"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["provider_call_count"] == 2
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=response.json()["attempt_id"])

        repair_request = json.dumps(provider.requests[-1], ensure_ascii=False)
        for value in (
            "skill.modes[0].actions[0].condition_state.id",
            "DAMAGE_STATE_CONDITION_EVENT_INVALID",
            "skill.reactive_damage",
            "source_skill_slots",
            "Mode 只选择当前技能事件",
        ):
            assert value in repair_request

        run = service._load_generation_run(run_id)
        proposal_audit = next(
            item for item in reversed(run.audits)
            if item.get("attempt_id") == response.json()["attempt_id"]
        )
        source_intent = CombatAuthoringSkillIntentIRV1.model_validate(
            proposal_audit["proposal_ir"]["source_intent_ir"]
        )
        assert source_intent.skill.reactive_damage[0].source_skill_slots == ["basic_attack", "e"]
        program_proposal = MechanicProgramProposalV1.model_validate(
            proposal_audit["proposal_mechanic_program"]
        )
        reactive_rule = next(rule for rule in program_proposal.rules if rule.rule_id.startswith("r_reactive_damage_"))
        assert reactive_rule.event_type == "direct_hit"
        assert reactive_rule.actor_scope == "owner"
        assert {item.expression.operator for item in reactive_rule.conditions} == {"state_exists", "any"}
        assert [item.operation for item in reactive_rule.operations] == ["emit_effect", "state_clear"]
        assert reactive_rule.operations[0].effect.target == "all_enemies"

        saved_draft = copy.deepcopy(before["draft"])
        saved_draft["skills"]["r"] = response.json()["skill"]
        saved_draft["r_status"] = "DEFINED"
        saved = client.put(
            url,
            json={"expected_revision": before["revision"], "draft": saved_draft},
        )
        assert saved.status_code == 200, saved.text
        restored = client.get(url).json()
        assert restored["draft_id"] == before["draft_id"]
        assert restored["revision"] == before["revision"] + 1
        for field in ("name", "description", "trigger", "actions", "required_numeric_fields"):
            assert restored["draft"]["skills"]["r"][field] == response.json()["skill"][field]
        assert restored["draft"]["skills"]["r"]["typed_mechanic"] is not None
        for slot in ("basic_attack", "passive", "e", "q", "support"):
            assert restored["draft"]["skills"][slot] == before["draft"]["skills"][slot]

        persisted_audit = next(
            item for item in reversed(service._load_generation_run(run_id).audits)
            if item.get("attempt_id") == response.json()["attempt_id"]
        )
        assert persisted_audit["proposal_applied"] is True
        assert persisted_audit["proposal_mechanic_program"] == proposal_audit["proposal_mechanic_program"]

        mechanics_payload = _mechanics_v2().model_dump(mode="json")
        mechanics_payload["skills"]["r"] = proposal_audit["proposal_ir"]["skill"]
        mechanics_payload["states"].extend(proposal_audit["proposal_state_definitions"])
        mechanics_payload["mechanic_program"] = proposal_audit["proposal_mechanic_program"]
        mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
        numeric = _numeric_with_resource_actions_under_cap(
            concept, mechanics, slots=("basic_attack", "e")
        )
        kit = compile_creative_ir_to_skillkit_v2(
            concept,
            mechanics,
            numeric,
            base_kit=_base_kit(),
        )

    actor = kit.character_id
    trace = interpret_mechanic_program(kit.mechanic_program, [
        {
            "event_id": "r_hit",
            "event_type": "direct_hit",
            "at_ms": 100,
            "source": {"actor_id": actor, "skill_slot": "r", "source_action_id": "r_cast", "target_id": "enemy_1"},
        },
        {
            "event_id": "basic_hit",
            "event_type": "direct_hit",
            "at_ms": 1100,
            "source": {"actor_id": actor, "skill_slot": "basic_attack", "source_action_id": "basic_cast", "target_id": "enemy_1"},
        },
        {
            "event_id": "e_hit",
            "event_type": "direct_hit",
            "at_ms": 2100,
            "source": {"actor_id": actor, "skill_slot": "e", "source_action_id": "e_cast", "target_id": "enemy_1"},
        },
    ])
    reactive_effects = [
        effect for effect in trace["effects"]
        if effect["effect_id"] == reactive_rule.rule_id
    ]
    assert len(reactive_effects) == 1
    assert reactive_effects[0]["effect_type"] == "damage"
    assert reactive_effects[0]["target"] == "all_enemies"
    assert reactive_effects[0]["source"]["skill_slot"] == "basic_attack"
    assert not trace["states_by_actor"].get(actor, {}).get("mode_mark")
    rejected = [
        {
            "event_id": event.get("event_id"),
            "status": event.get("status"),
            "reason_code": event.get("reason_code"),
            "rejected_operations": event.get("rejected_operations"),
            "rules": [rule for rule in event.get("rules", []) if rule.get("status") == "REJECTED"],
        }
        for event in trace["events"]
        if event.get("status") != "ACCEPTED"
        or event.get("rejected_operations")
        or any(rule.get("status") == "REJECTED" for rule in event.get("rules", []))
    ]
    assert trace["execution_evidence"]["rejected_operations"] == 0, rejected
    # Other kit mechanisms may retain unrelated capability gaps; this local
    # contract is proven by the accepted source events and zero rejected ops.
    assert trace["execution_evidence"]["events_accepted"] == 3
    assert len(provider.requests) == 4


def test_stage_b_reactive_damage_uses_the_same_compiler_and_generic_runtime(tmp_path):
    """Whole-kit Stage B and local R editing share one typed event compiler."""
    concept = _concept_v2()
    intent_payload = _legacy_mechanics_as_intent(_authoring_response())
    reactive = _typed_reactive_r_intent()
    intent_payload["skills"]["r"] = reactive["skill"]
    intent_payload["skills"]["r"]["actions"] = [
        action for action in intent_payload["skills"]["r"]["actions"]
        if action["kind"] != "state_apply"
    ]
    intent_payload["states"].extend(reactive["state_definitions"])
    intent_payload["skills"]["passive"]["actions"].append({
        "kind": "state_apply",
        "timing_intent": "direct_hit",
        "trigger_text": "被动命中后为自身留下合成标记",
        "target": "self",
        "state": {"namespace": "state", "id": "mode_mark"},
        "state_operation": "create_after_direct_hit",
    })
    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(intent_payload), concept
    )
    rule_id = _reactive_rule_id(mechanics.mechanic_program.rules)
    rule = next(item for item in mechanics.mechanic_program.rules if item.rule_id == rule_id)
    assert rule.event_type == "direct_hit"
    assert any(binding.expression.operator == "state_exists" for binding in rule.conditions)
    numeric = _numeric_with_resource_actions_under_cap(
        concept, mechanics, slots=("basic_attack", "e")
    )

    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        numeric,
        base_kit=_base_kit(),
    )
    actor = kit.character_id
    trace = interpret_mechanic_program(kit.mechanic_program, [
        {
            "event_id": "stage_b_passive_hit",
            "event_type": "direct_hit",
            "at_ms": 50,
            "source": {"actor_id": actor, "skill_slot": "passive", "source_action_id": "passive_cast", "target_id": "enemy_1"},
        },
        {
            "event_id": "stage_b_basic_hit",
            "event_type": "direct_hit",
            "at_ms": 1100,
            "source": {"actor_id": actor, "skill_slot": "basic_attack", "source_action_id": "basic_cast", "target_id": "enemy_1"},
        },
        {
            "event_id": "stage_b_e_hit",
            "event_type": "direct_hit",
            "at_ms": 2100,
            "source": {"actor_id": actor, "skill_slot": "e", "source_action_id": "e_cast", "target_id": "enemy_1"},
        },
    ])
    assert [item["effect_id"] for item in trace["effects"]].count(rule_id) == 1
    assert any(item["effect_type"] == "state_apply" and item["state_id"] == "mode_mark" for item in trace["effects"])
    assert trace["execution_evidence"]["events_accepted"] == 3
    assert trace["execution_evidence"]["rejected_operations"] == 0


def test_mode_qualified_reactive_damage_checks_the_actual_source_mode():
    """A typed Mode selector can qualify its own direct hit without reading prose."""
    concept = _concept_v2()
    payload = _typed_reactive_r_intent()
    state = {"namespace": "state", "id": "mode_mark"}
    payload["skill"]["actions"] = [{
        "kind": "state_apply",
        "timing_intent": "activation",
        "trigger_text": "使用R时留下合成标记",
        "target": "self",
        "state": state,
        "state_operation": "create",
    }]
    payload["skill"]["modes"] = [{
        "name": "安可返场",
        "condition": "用户选择安可返场模式",
        "actions": [{
            "kind": "damage",
            "timing_intent": "direct_hit",
            "trigger_text": "安可返场模式的基础纸牌伤害",
            "target": "selected_enemy",
            "unit": "percent_atk",
        }],
    }]
    payload["skill"]["reactive_damage"][0]["source_skill_slots"] = ["r"]
    payload["skill"]["reactive_damage"][0]["source_mode_id"] = "安可返场"
    intent = CombatAuthoringSkillIntentIRV1.model_validate(payload)
    compiled, added_states = compile_authoring_skill_intent(intent, concept)
    program = compile_reactive_damage_mechanic_program(
        intents={"r": intent.skill},
        compiled_skills={"r": compiled.skill},
        states=added_states,
        resource_ids={resource.resource_id for resource in concept.resources},
    )
    mechanics_payload = _mechanics_v2().model_dump(mode="json")
    mechanics_payload["skills"]["r"] = compiled.skill.model_dump(mode="json")
    mechanics_payload["states"].extend(state.model_dump(mode="json") for state in added_states)
    mechanics_payload["mechanic_program"] = program.model_dump(mode="json")
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        _numeric(concept, mechanics),
        base_kit=_base_kit(),
    )
    actor = kit.character_id
    trace = interpret_mechanic_program(kit.mechanic_program, [
        {"event_id": "mode_r_use", "event_type": "skill_used", "at_ms": 0,
         "source": {"actor_id": actor, "skill_slot": "r", "source_action_id": "r_cast", "target_id": "enemy_1"}},
        {"event_id": "mode_r_hit", "event_type": "direct_hit", "at_ms": 100,
         "source": {"actor_id": actor, "skill_slot": "r", "skill_mode_id": "安可返场", "source_action_id": "r_mode_cast", "target_id": "enemy_1"}},
        {"event_id": "other_r_hit", "event_type": "direct_hit", "at_ms": 200,
         "source": {"actor_id": actor, "skill_slot": "r", "source_action_id": "r_other_cast", "target_id": "enemy_1"}},
    ])
    reactive_rule_id = _reactive_rule_id(kit.mechanic_program.rules)
    reactive_effects = [item for item in trace["effects"] if item["effect_id"] == reactive_rule_id]
    assert len(reactive_effects) == 1
    assert reactive_effects[0]["source"]["skill_mode_id"] == "安可返场"
    assert not trace["states_by_actor"].get(actor, {}).get("mode_mark")
    assert trace["execution_evidence"]["events_accepted"] == 3
    assert trace["execution_evidence"]["rejected_operations"] == 0


@pytest.mark.parametrize(
    ("failure", "expected_code"),
    [
        ("missing_creator", "STATE_CREATION_PATH_REQUIRED"),
        ("expires_before_trigger", "STATE_LIFECYCLE_TRIGGER_CONFLICT"),
        ("unsupported_source_slot", "literal_error"),
        ("unsupported_target", "literal_error"),
    ],
)
def test_reactive_damage_rejects_missing_or_expired_state_without_draft_writes(
    tmp_path, failure, expected_code
):
    candidate = _typed_reactive_r_intent()
    if failure == "missing_creator":
        candidate["skill"]["actions"] = [
            action for action in candidate["skill"]["actions"]
            if action["kind"] != "state_apply"
        ]
    else:
        if failure == "expires_before_trigger":
            candidate["state_definitions"][0].update({
                "lifecycle": "event_bound",
                "expires_on_intent": "direct_hit",
            })
        elif failure == "unsupported_source_slot":
            candidate["skill"]["reactive_damage"][0]["source_skill_slots"] = ["basic_attack", "overworld"]
        else:
            candidate["skill"]["reactive_damage"][0]["target"] = "any_enemy"
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        _concept_v2().model_dump(mode="json"),
        _authoring_response(),
        candidate,
        candidate,
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(
            url + "/propose-skill",
            json={"slot": "r", "expected_revision": before["revision"]},
        )
        assert response.status_code == 422, response.text
        codes = {item["rule_code"] for item in response.json()["error"]["details"]["field_errors"]}
        assert expected_code in codes
        _assert_authoring_draft_unchanged(before, client.get(url).json())
    assert len(provider.requests) == 4


@pytest.mark.parametrize("failure", ["missing_creator", "mismatched_state_reference"])
def test_typed_r_state_dependencies_fail_closed_without_mutating_draft(tmp_path, failure):
    """Declared state text cannot substitute for a typed, executable producer/reference."""
    invalid = _typed_stateful_r_intent()
    if failure == "missing_creator":
        invalid["skill"]["actions"] = [
            action for action in invalid["skill"]["actions"]
            if action["kind"] != "state_apply"
        ]
    else:
        invalid["skill"]["actions"][2]["state"] = {
            "namespace": "state",
            "id": "undeclared_mark",
        }

    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        _concept_v2().model_dump(mode="json"),
        _authoring_response(),
        invalid,
        invalid,
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(
            url + "/propose-skill",
            json={"slot": "r", "expected_revision": before["revision"]},
        )
        assert response.status_code == 422, response.text
        field_errors = response.json()["error"]["details"]["field_errors"]
        codes = {item["rule_code"] for item in field_errors}
        if failure == "missing_creator":
            assert "STATE_CREATION_PATH_REQUIRED" in codes
        else:
            assert "STATE_REFERENCE_INVALID" in codes
        _assert_authoring_draft_unchanged(before, client.get(url).json())
    assert len(provider.requests) == 4


def test_authoring_state_schema_encodes_exclusive_lifecycle_shapes():
    """The provider-facing schema must reject the saved timed-plus-expiry defect."""
    from agents.response_contracts import response_contract_for

    schema = response_contract_for(COMBAT_AUTHORING_SKILL_INTENT_IR_V1).json_schema
    assert schema is not None
    state_items = schema["properties"]["state_definitions"]["items"]
    assert "oneOf" in state_items
    variants = [
        schema["$defs"][branch["$ref"].rsplit("/", 1)[-1]]
        for branch in state_items["oneOf"]
    ]
    timed = next(item for item in variants if item["properties"]["lifecycle"]["const"] == "timed")
    event_bound = next(item for item in variants if item["properties"]["lifecycle"]["const"] == "event_bound")

    assert timed["properties"]["expires_on_intent"]["type"] == "null"
    assert "expires_on_intent" in event_bound["required"]
    assert event_bound["properties"]["expires_on_intent"]["type"] == "string"


def test_timed_state_with_expiry_has_specific_field_diagnostic():
    from pydantic import ValidationError

    from character_intelligence.combat_skillkit_creative_ir import (
        COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        CombatAuthoringSkillIntentIRV1,
    )
    from web.services.combat_designer import _authoring_skill_field_errors

    payload = {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "r",
        "skill": {
            "status": "DEFINED",
            "name": "合成 R",
            "description": "通过事件绑定标记完成两段效果。",
            "input_type": "direct_action",
            "trigger": "主动使用时",
            "role_in_loop": "follow_up",
            "activation_cost_mode": "COOLDOWN",
            "numeric_fields": ["cooldown_seconds"],
            "actions": [{
                "kind": "damage",
                "timing_intent": "direct_hit",
                "trigger_text": "命中后造成伤害",
                "target": "enemy",
                "unit": "percent_atk",
            }],
        },
        "state_definitions": [{
            "state": {"namespace": "state", "id": "return_mark"},
            "name": "返场记号",
            "purpose": "记录R命中目标的后续结算资格",
            "lifecycle": "timed",
            "expires_on_intent": "direct_hit",
        }],
    }
    with pytest.raises(ValidationError) as error:
        CombatAuthoringSkillIntentIRV1.model_validate(payload)

    field_errors = _authoring_skill_field_errors(error.value, "r")
    assert field_errors == [{
        "field_path": "state_definitions[0].expires_on_intent",
        "rule_code": "STATE_LIFECYCLE_EXPIRY_CONFLICT",
        "message": "timed 状态由数值阶段提供持续时间；不得同时填写事件失效条件。",
    }]


def test_event_bound_state_without_expiry_has_specific_field_diagnostic():
    from pydantic import ValidationError

    from character_intelligence.combat_skillkit_creative_ir import CombatAuthoringSkillIntentIRV1
    from web.services.combat_designer import _authoring_skill_field_errors

    payload = _typed_stateful_r_intent()
    del payload["state_definitions"][0]["expires_on_intent"]
    with pytest.raises(ValidationError) as error:
        CombatAuthoringSkillIntentIRV1.model_validate(payload)

    assert _authoring_skill_field_errors(error.value, "r") == [{
        "field_path": "state_definitions[0].expires_on_intent",
        "rule_code": "STATE_LIFECYCLE_EXPIRY_REQUIRED",
        "message": "event_bound 状态必须选择一个语义失效事件。",
    }]


def test_r_state_expiry_contract_and_repair_feedback_use_runtime_allowlist():
    from character_intelligence.combat_skillkit_creative_ir import (
        MACHINE_EVENT_TO_SKILL_TIMING_INTENT,
        OPTIONAL_R_EVENT_LOWERING,
    )
    from web.services.combat_designer import (
        _authoring_skill_intent_repair_feedback,
        _authoring_skill_mechanic_contract,
    )

    concept = _concept_v2()
    local_contract = _authoring_skill_mechanic_contract(concept, "r")
    allowed = {
        MACHINE_EVENT_TO_SKILL_TIMING_INTENT[event]
        for event in OPTIONAL_R_EVENT_LOWERING
    }
    assert set(local_contract["supported_state_expiry_intents"]) == allowed
    assert "state_consumed" not in local_contract["supported_state_expiry_intents"]

    state = {
        "state": {"namespace": "state", "id": "return_mark"},
        "name": "返场记号",
        "purpose": "记录R命中目标的后续结算资格",
        "lifecycle": "event_bound",
        "expires_on_intent": "state_consumed",
    }
    source_intent = {
        "slot": "r",
        "state_definitions": [state],
        "skill": {"actions": [{
            "kind": "state_apply",
            "timing_intent": "direct_hit",
            "state": state["state"],
            "state_operation": "create_after_direct_hit",
        }]},
    }
    feedback = _authoring_skill_intent_repair_feedback(
        source_intent,
        [{"field_path": "state_definitions[0].expires_on_intent", "rule_code": "R_STATE_EXPIRY_NOT_REPRESENTABLE"}],
        local_contract,
        [],
        [],
    )
    assert feedback[0]["actual_value"] == "state_consumed"
    assert feedback[0]["allowed_state_expiry_intents"] == sorted(allowed)
    assert feedback[0]["actual_state_definition"] == state
    assert feedback[0]["lifecycle_choices"]["timed"] == {
        "expires_on_intent": None,
        "duration_source": "Stage C target state_<state_id>_duration_seconds",
    }


@pytest.mark.parametrize("resource_mode", ["independent", "gain", "spend"])
def test_legal_r_proposal_compiles_and_executes_real_runtime(tmp_path, resource_mode):
    """Generation, admission, lowering, cooldown, damage and resource ledger agree."""
    concept_payload = _concept_v2().model_dump(mode="json")
    proposal = _r_response()
    if resource_mode != "independent":
        binding = "gained_by_slots" if resource_mode == "gain" else "spent_by_slots"
        concept_payload["resources"][0][binding].append("r")  # Explicit controlled Stage A authorization.
        proposal["skill"]["actions"].insert(0, {
            "kind": "resource_gain" if resource_mode == "gain" else "resource_spend",
            "machine_event": "direct_hit" if resource_mode == "gain" else "on_use",
            "trigger_text": "R合法命中" if resource_mode == "gain" else "主动使用R",
            "target": "self", "reference_id": concept_payload["resources"][0]["resource_id"],
        })
    provider = FakeProvider([(json.dumps(item), "stop") for item in [concept_payload, _authoring_response(), proposal]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 200, response.text
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=response.json()["attempt_id"])
        run = service._load_generation_run(run_id)
        accepted_ir = next(a["proposal_ir"]["skill"] for a in reversed(run.audits) if a.get("proposal_ir"))
        assert accepted_ir == CombatAuthoringSkillIRV1.model_validate(proposal).skill.model_dump(mode="json")
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)
    mechanics = _mechanics_v2().model_dump(mode="json")
    mechanics["skills"]["r"] = accepted_ir
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics)
    numeric = _numeric(concept, mechanics)
    if resource_mode != "independent":
            resource_target = next(
                target.key for target in build_numeric_targets(concept, mechanics)
                if target.key.startswith("resource_r_main_")
            )
            numeric.values[resource_target] = Decimal("5")
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    assert kit.skills["r"].source_details["mechanism_execution_status"] == "EXECUTABLE"
    actor = kit.character_id
    result = service.simulate({
        "kits": [kit.model_dump(mode="json")], "initial_active_actor_id": actor,
        "team_rules": {"resource_values": {actor: {concept.resources[0].resource_id: 30 if resource_mode == "spend" else 0}}},
        "events": [
            {"at_ms": 0, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "r_first", "target_id": "enemy_1"},
            {"at_ms": 100, "kind": "direct_hit", "source_action_id": "r_first", "target_id": "enemy_1", "legal": True, "cause_damage_id": "r_first_hit"},
            {"at_ms": 200, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "r_too_soon", "target_id": "enemy_1"},
            {"at_ms": 11000, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "r_second", "target_id": "enemy_1"},
            {"at_ms": 11100, "kind": "direct_hit", "source_action_id": "r_second", "target_id": "enemy_1", "legal": True, "cause_damage_id": "r_second_hit"},
        ],
    })
    assert result["status"] == "COMPLETED", result
    assert kit.execution_backend == "generic"
    trace = result["generic_mechanic"]["traces_by_actor"][actor]
    damage = [item for item in trace["effects"] if item["effect_type"] == "damage"]
    assert len(damage) == 2, result
    assert all(item["amount"] == 30 for item in damage)
    assert trace["execution_evidence"]["rejected_operations"] == 0
    assert trace["execution_evidence"]["effects_emitted"] == 2
    assert result["events"][2]["outcome"] == "REJECTED", result["events"]
    assert "冷却" in result["events"][2]["reason"]
    expected_resource = {"independent": 0, "gain": 10, "spend": 20}[resource_mode]
    assert result["resources"][actor][concept.resources[0].resource_id] == expected_resource
    assert len(provider.requests) == 3


def test_recovered_run_loads_linked_stage_b_without_rewriting_draft_or_artifact(tmp_path):
    """Legacy recovery kept its source only in run.error, not draft.source_artifact_id."""
    source = _authoring_response()
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), source, _r_response(),
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        reference = service.response_artifact_store.save(run_id=run_id, stage="skill_mechanics", response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1, structured_output=source)
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, skill_proposal=None,
                error={"details": {"diagnostic_artifact_stage": "skill_mechanics", "source_artifact_id": reference.artifact_id}})
        frozen = {path: path.read_bytes() for path in service.response_artifact_store.root.iterdir() if path.is_file()}
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 200, response.text
        after_proposal = client.get(url).json()
        assert after_proposal["revision"] == before["revision"]
        assert after_proposal["draft"] == before["draft"]
        for path, content in frozen.items():
            assert path.read_bytes() == content
        # Inspect the actual serialized Provider request, not just a helper return.
        text = json.dumps(provider.requests[-1], ensure_ascii=False)
        for state in source["states"]:
            assert state["state_id"] in text
        assert "typed_slots" in text and "verified_saved_mechanics" in text
    assert len(provider.requests) == 3


def test_r_state_bonus_requires_real_creation_consumption_and_live_lifetime():
    """The generic backend consumes a real R-created mark, not an enum-only hit."""
    payload = _mechanics_v2(has_r=True).model_dump(mode="json")
    skill = payload["skills"]["r"]
    bonus = {**skill["actions"][0], "machine_event": "state_consumed", "condition_state_id": "frost_line"}
    skill["actions"] = [
        {"kind": "state_apply", "machine_event": "on_use", "trigger_text": "使用时创建标记", "target": "enemy", "reference_id": "frost_line", "state_operation": "create"},
        {"kind": "state_consume", "machine_event": "direct_hit", "trigger_text": "命中时消费标记", "target": "enemy", "reference_id": "frost_line", "state_operation": "consume_on_direct_hit"},
        bonus,
    ]
    mechanics = CombatSkillKitMechanicIRV2.model_validate(payload)
    concept = _concept_v2()
    numeric = _numeric_with_resource_actions_under_cap(
        concept, mechanics, slots=("basic_attack", "e")
    )
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, numeric, base_kit=_base_kit())
    actor = kit.character_id
    result = simulate_combat_skillkits([kit], [
        {"at_ms": 0, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "first", "target_id": "enemy_1"},
        {"at_ms": 100, "kind": "direct_hit", "source_action_id": "first", "target_id": "enemy_1", "legal": True, "cause_damage_id": "first_hit"},
        {"at_ms": 200, "kind": "direct_hit", "source_action_id": "first", "target_id": "enemy_1", "legal": True, "cause_damage_id": "repeat_hit"},
        {"at_ms": 11000, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "late", "target_id": "enemy_1"},
        {"at_ms": 22000, "kind": "time_advanced"},
        {"at_ms": 22100, "kind": "direct_hit", "source_action_id": "late", "target_id": "enemy_1", "legal": True, "cause_damage_id": "expired_hit"},
    ], team_rules={}, initial_active_actor_id=actor, initial_support_meter=0, constellations={})
    trace = result["generic_mechanic"]["traces_by_actor"][actor]
    damage = [effect for effect in trace["effects"] if effect["effect_type"] == "damage"]
    assert len(damage) == 1 and damage[0]["amount"] == 30
    assert damage[0]["source"]["source_action_id"] == "first"
    assert sum(effect["effect_type"] == "state_consume" for effect in trace["effects"]) == 1
    assert trace["execution_evidence"]["rejected_operations"] == 0


def test_r_consumes_only_a_stage_b_legal_cross_skill_state_in_generic_runtime(tmp_path):
    """Support's legal switch creates a typed aura; R consumes that exact target state."""
    concept = _concept_v2()
    authoring = _authoring_response()
    authoring["skills"]["support"]["actions"].append({
        "kind": "state_apply", "machine_event": "legal_support_switch",
        "trigger_text": "合法Support切入时建立光环", "target": "team",
        "reference_id": "frost_line", "state_operation": "create",
        "detail": "运行时跨槽来源回归",
    })
    proposal = _r_response()
    damage = proposal["skill"]["actions"][0]
    state_consume = {
        "kind": "state_consume", "machine_event": "direct_hit", "trigger_text": "R命中时消费光环",
        "target": "selected_enemy", "reference_id": "frost_line",
        "state_operation": "consume_on_direct_hit", "detail": "回程牌命中后清除光环",
    }
    conditional_damage = {**damage, "machine_event": "state_consumed",
                          "trigger_text": "消费光环后追加命中", "condition_state_id": "frost_line"}
    proposal["skill"]["actions"] = [damage, state_consume, conditional_damage]
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        concept.model_dump(mode="json"), authoring, proposal,
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker", "brief": "受控跨技能状态链", "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        completed = _poll(client, run_id)
        assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        preview = before["typed_mechanic_preview"]
        accepted_draft = copy.deepcopy(before["draft"])
        accepted_draft["typed_states"] = [item["typed_state"] for item in preview["states"]]
        accepted_slots = [
            slot for slot, skill in accepted_draft["skills"].items()
            if skill.get("actions") and slot != "r"
        ]
        for slot, mechanic in preview["skills"].items():
            accepted_draft["skills"][slot]["typed_mechanic"] = mechanic
        confirmed = client.put(url, json={
            "expected_revision": before["revision"],
            "draft": accepted_draft,
            "structured_mechanic_slots": accepted_slots,
            "confirm_structured_mechanic_slots": accepted_slots,
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": item["source_index"],
                "kind": "state",
                "state_id": item["typed_state"]["state_id"],
            } for item in preview["states"]],
        })
        assert confirmed.status_code == 200, confirmed.text
        before = confirmed.json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 200, response.text
        serialized_request = json.dumps(provider.requests[-1], ensure_ascii=False)
        assert "runtime_state_creation_paths" in serialized_request
        assert "frost_line" in serialized_request
        assert "support_entry" in serialized_request
        request_payload = json.loads(provider.requests[-1]["messages"][-1]["content"])
        runtime_paths = request_payload.get("runtime_state_creation_paths", [])
        assert any(path.get("state_id") == "frost_line" and path.get("slot") == "support"
                   for path in runtime_paths), runtime_paths
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=response.json()["attempt_id"])
        updated = copy.deepcopy(before["draft"])
        updated["skills"]["r"] = response.json()["skill"]
        updated["r_status"] = "DEFINED"
        saved = client.put(url, json={"expected_revision": before["revision"], "draft": updated})
        assert saved.status_code == 200, saved.text
        saved_r = client.get(url).json()["draft"]["skills"]["r"]
        for field in ("name", "description", "trigger", "actions", "required_numeric_fields"):
            assert saved_r[field] == response.json()["skill"][field]
        assert saved_r["typed_mechanic"] is not None
        run = service._load_generation_run(run_id)
        accepted_ir = next(entry["proposal_ir"]["skill"] for entry in reversed(run.audits) if entry.get("proposal_ir"))

    mechanics_payload = _mechanics_v2().model_dump(mode="json")
    mechanics_payload["skills"]["support"]["actions"].append({
        "kind": "state_apply", "machine_event": "legal_support_switch",
        "trigger_text": "legal_support_switch", "target": "team",
        "reference_id": "frost_line", "state_operation": "create",
    })
    mechanics_payload["skills"]["r"] = accepted_ir
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit())
    ally_base = copy.deepcopy(_base_kit())
    ally_base["character_id"] = "synthetic_teammate"
    ally_base["display_name"] = "受控队友"
    ally_mechanics = _mechanics_v2()
    ally = compile_creative_ir_to_skillkit_v2(concept, ally_mechanics, _numeric(concept, ally_mechanics), base_kit=ally_base)
    actor = kit.character_id
    result = service.simulate({
        "kits": [kit.model_dump(mode="json"), ally.model_dump(mode="json")],
        "initial_active_actor_id": "synthetic_teammate",
        "team_rules": {"support_meter_cap": 100, "support_meter_cost": 0},
        "events": [
            {"at_ms": 0, "kind": "support_switch", "actor_id": actor, "source_action_id": "create_aura", "target_id": "enemy_1"},
            {"at_ms": 100, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "consume_aura", "target_id": "enemy_1"},
            {"at_ms": 200, "kind": "direct_hit", "source_action_id": "consume_aura", "target_id": "enemy_1", "legal": True, "cause_damage_id": "r_hit"},
        ],
    })
    assert result["events"][0]["outcome"] == "ACCEPTED", result["events"]
    trace = result["generic_mechanic"]["traces_by_actor"][actor]
    assert any(effect["effect_id"] == "typed_r_typed_r_closure_support_main_1" for effect in trace["effects"])
    assert any(effect["effect_type"] == "state_consume" and effect["state_id"] == "frost_line" for effect in trace["effects"])
    assert sum(effect["effect_type"] == "damage" and effect["source"]["skill_slot"] == "r" for effect in trace["effects"]) == 2
    assert trace["execution_evidence"]["rejected_operations"] == 0


def test_declared_but_illegal_passive_state_creator_is_not_offered_to_r_repair(tmp_path):
    """A saved state label plus an unsupported producer event is not a runtime source."""
    concept = _concept_v2()
    authoring = _authoring_response()
    broken_source = copy.deepcopy(authoring)
    authoring["states"].append({
        "state_id": "deferred_mark", "name": "受控回声",
        "purpose": "测试跨技能状态来源", "lifecycle": "timed",
    })
    broken_source["states"].append({
        "state_id": "deferred_mark", "name": "受控回声",
        "purpose": "测试跨技能状态来源", "lifecycle": "timed",
    })
    broken_source["skills"]["passive"]["actions"].append({
        "kind": "state_apply", "machine_event": "next_actor_legal_direct_hit",
        "trigger_text": "下一位队友合法命中", "target": "partner",
        "reference_id": "deferred_mark", "state_operation": "create",
    })
    proposal = _r_response()
    direct_damage = proposal["skill"]["actions"][0]
    proposal["skill"]["actions"] = [
        direct_damage,
        {"kind": "state_consume", "machine_event": "direct_hit", "trigger_text": "回程命中消费回声",
         "target": "selected_enemy", "reference_id": "deferred_mark", "state_operation": "consume_on_direct_hit"},
        {**direct_damage, "machine_event": "state_consumed", "condition_state_id": "deferred_mark"},
    ]
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        concept.model_dump(mode="json"), authoring, proposal, proposal,
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        source_artifact = service.response_artifact_store.save(
            run_id=run_id, stage="skill_mechanics",
            response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1,
            structured_output=broken_source,
        )
        # This is the same failed-stage recovery contract as the production draft:
        # Stage A/draft stay saved; the source response is read through its audit link.
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            unit.combat_skillkit_generation_runs.update(
                run_id, expected_revision=run.revision, skill_proposal=None,
                error={"details": {"diagnostic_artifact_stage": "skill_mechanics", "source_artifact_id": source_artifact.artifact_id}},
            )
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 422, response.text
        field_errors = response.json()["error"]["details"]["field_errors"]
        assert any(issue["rule_code"] == "STATE_CREATION_PATH_REQUIRED" for issue in field_errors)
        request_text = json.dumps(provider.requests[-1], ensure_ascii=False)
        assert "blocked_state_creation_paths" in request_text
        assert "deferred_mark" in request_text
        assert "next_actor_direct_hit" in request_text
        request_payload = json.loads(provider.requests[-1]["messages"][-1]["content"])
        runtime_paths = request_payload.get("runtime_state_creation_paths", [])
        blocked_paths = request_payload.get("blocked_state_creation_paths", [])
        assert not any(path.get("state_id") == "deferred_mark" for path in runtime_paths)
        assert isinstance(blocked_paths, list)
        assert "runtime_state_creation_paths" in request_text
        assert "deferred_mark" not in json.dumps(runtime_paths, ensure_ascii=False)
        _assert_authoring_draft_unchanged(before, client.get(url).json())
    assert len(provider.requests) == 4


def test_legal_support_switch_runtime_event_keeps_support_slot_identity():
    events = [{"kind": "support_switch", "actor_id": "synthetic_actor", "source_action_id": "support_in", "target_id": "enemy_1"}]
    results = {0: {"outcome": "ACCEPTED", "actor_id": "synthetic_actor", "source_action_id": "support_in", "target_id": "enemy_1"}}
    translated = _generic_events_from_simulation(events, results, {})
    assert len(translated) == 1
    assert translated[0].event_type == "support_switch"
    assert translated[0].source.skill_slot == "support"


def _saved_synthetic_r_attempt(tmp_path, payload, attempt_kind):
    """Persist synthetic draft/source/attempts through the normal repositories.

    Keep legacy text-only hit sources and an illegal passive state producer:
    these are the dependency cases under test, not a copy of a user's response.
    The caller fingerprints the completed seed and verifies read-only replay.
    """
    from character_intelligence.combat_skillkit_creative_ir import extract_authoring_draft
    from web.services.combat_designer import _bind_authoring_stage_b_snapshot

    concept = _concept_v2()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(_authoring_response()), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    store = service.response_artifact_store
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        current = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft").json()
        source = _mechanics_v2().model_dump(mode="json")
        source["states"] = [
            {"state_id": "deferred_mark", "name": "合成延迟标记", "purpose": "测试不可执行来源", "lifecycle": "timed"},
            {"state_id": "entry_aura", "name": "合成入场光环", "purpose": "测试合法来源", "lifecycle": "timed"},
        ]
        action = {"kind": "state_apply", "trigger_text": "合成来源", "target": "self", "state_operation": "create"}
        source["skills"]["passive"]["actions"] = [{**action, "machine_event": "next_actor_legal_direct_hit", "reference_id": "deferred_mark"}]
        source["skills"]["support"]["actions"] = [{**action, "machine_event": "legal_support_switch", "reference_id": "entry_aura"}]
        typed_source = CombatSkillKitMechanicIRV2.model_validate(source)
        projection = extract_authoring_draft(source, run_id, core_concept=concept)
        projection.source_artifact_id = current["draft"]["source_artifact_id"]
        projection.creative_brief = current["draft"]["creative_brief"]
        projection.character_name = current["draft"]["character_name"]
        projection = _bind_authoring_stage_b_snapshot(projection, typed_source)
        for slot in ("basic_attack", "e", "q"):
            projection.skills[slot].actions.append("仅有文字的合成补充；没有匹配的结构化动作。")
        projection_payload = projection.model_dump(mode="json")
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        # Seed this isolated historical-source fixture through its repository.
        # The ordinary API correctly rejects client-authored Typed IR changes.
        with PersistenceUnitOfWork(service.database_path) as unit:
            stored = unit.combat_skillkit_drafts.get(current["draft_id"])
            unit.combat_skillkit_drafts.update(
                stored.draft_id,
                stored.revision,
                payload=projection_payload,
                source_fingerprint=stored.source_fingerprint,
            )
        draft = client.get(url).json()
        source_ref = store.save(run_id=run_id, stage="skill_mechanics", response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1, structured_output=source)
        # Exercise structured output and raw-response fallback with the same design.
        attempt = store.save(run_id=run_id, stage="skill_mechanics", response_contract=COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
                             **({"structured_output": payload} if attempt_kind == "USER_SKILL_PROPOSAL" else {"raw_response": json.dumps(payload)}))
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision,
                error={"details": {"diagnostic_artifact_stage": "skill_mechanics", "source_artifact_id": source_ref.artifact_id}},
                audits=[*run.audits, {"stage": "authoring_skill", "target_slot": "r", "attempt_kind": attempt_kind, "diagnostic_artifact_id": attempt.artifact_id}])
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
    artifact_path = store.root / f"{attempt.artifact_id}.dpapi"
    before_db = hashlib.sha256(service.database_path.read_bytes()).hexdigest()
    before_artifact = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    artifact = store.load(attempt.artifact_id, expected_run_id=run_id, preserve_expired=True, allow_expired=True)
    restored = artifact.get("structured_output") or json.loads(artifact["raw_response"])
    assert restored == payload
    assert len(provider.requests) == 2
    return store, run, draft, restored, service.database_path, before_db, artifact_path, before_artifact


@pytest.mark.parametrize("attempt_kind", ["USER_SKILL_PROPOSAL", "USER_SKILL_REPAIR"])
def test_saved_synthetic_reactive_damage_sources_compile_without_typed_source_skill_actions(tmp_path, attempt_kind):
    """Stored external-hit subscriptions retain provenance without private inputs."""
    from types import SimpleNamespace

    from web.services.combat_designer import (
        CombatSkillKitDesignerApplication,
        _saved_authoring_mechanic_context,
        _validate_authoring_skill_proposal,
    )

    store, run, draft, payload, db, before_db, artifact_path, before_artifact = _saved_synthetic_r_attempt(tmp_path, _followup_mark_r_intent(), attempt_kind)
    reactive = payload["skill"]["reactive_damage"][0]
    assert reactive["state"]["id"] == "followup_mark"
    assert reactive["source_skill_slots"] == ["basic_attack", "e", "q"]
    assert reactive["target"] == "enemy"
    assert reactive["consume_state"] is True
    assert reactive["maximum_triggers"] == 1
    assert payload["skill"]["actions"][1]["target"] == "all_enemies"
    assert payload["state_definitions"][0]["lifecycle"] == "timed"

    source = CombatSkillKitDesignerApplication._authoring_mechanic_source(
        SimpleNamespace(response_artifact_store=store), run, draft
    )
    saved_mechanics = _saved_authoring_mechanic_context(
        run,
        draft,
        source_payload=source,
        replacing_skill_slot="r",
    )
    # The historical B/E/Q prose remains readable, but this run has no accepted
    # typed direct-hit action evidence for Basic Attack. Runtime source slots are
    # external, provenance-bearing events and must not require a duplicated Skill IR.
    assert "basic_attack" not in saved_mechanics.skills
    proposal = _validate_authoring_skill_proposal(
        run,
        draft,
        "r",
        payload,
        saved_mechanics=saved_mechanics,
    )
    assert proposal.source_intent["skill"]["reactive_damage"] == payload["skill"]["reactive_damage"]
    assert any(rule.rule_id.startswith("r_reactive_damage_") for rule in proposal.mechanic_program.rules)

    from character_intelligence.combat_skillkit_creative_ir import (
        compile_creative_ir_to_skillkit_v2,
    )

    # Use an isolated, internally consistent Stage A/C fixture for Runtime
    # execution. The proposal itself was already validated against the synthetic
    # saved Stage A and read-only Authoring Draft context above.
    concept = _concept_v2()
    typed_intent = CombatAuthoringSkillIntentIRV1.model_validate(payload)
    compiled_r, added_states = compile_authoring_skill_intent(typed_intent, concept)
    runtime_program = compile_reactive_damage_mechanic_program(
        intents={"r": typed_intent.skill},
        compiled_skills={"r": compiled_r.skill},
        states=added_states,
        resource_ids={item.resource_id for item in concept.resources},
    )
    mechanics_payload = _mechanics_v2().model_dump(mode="json")
    mechanics_payload["skills"]["r"] = compiled_r.skill.model_dump(mode="json")
    mechanics_payload["states"].extend(
        item.model_dump(mode="json") for item in added_states
    )
    mechanics_payload["mechanic_program"] = runtime_program.model_dump(mode="json")
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    numeric = _numeric_with_resource_actions_under_cap(
        concept, mechanics, slots=("basic_attack", "e", "q")
    )
    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        numeric,
        base_kit=_base_kit(),
    )

    actor_id = kit.character_id
    simulation_events = []
    result_by_index = {}

    def add_simulation_event(kind, skill_slot, action_id, target_id, at_ms):
        index = len(simulation_events)
        simulation_events.append({
            "kind": kind,
            "actor_id": actor_id,
            "source_action_id": action_id,
            "target_id": target_id,
            "at_ms": at_ms,
        })
        result_by_index[index] = {
            "outcome": "ACCEPTED",
            "actor_id": actor_id,
            "source_skill_id": skill_slot,
            "source_action_id": action_id,
            "target_id": target_id,
        }

    add_simulation_event("use_skill", "r", "r_cast", None, 50)
    for index, target_id in enumerate(("enemy_1", "enemy_2", "enemy_3", "enemy_4")):
        add_simulation_event("direct_hit", "r", "r_cast", target_id, 100 + index)
    add_simulation_event("direct_hit", "basic_attack", "basic_cast", "enemy_1", 500)
    add_simulation_event("direct_hit", "basic_attack", "basic_cast", "enemy_2", 501)
    add_simulation_event("direct_hit", "e", "e_cast", "enemy_3", 600)
    add_simulation_event("direct_hit", "q", "q_cast", "enemy_4", 700)
    add_simulation_event("direct_hit", "basic_attack", "basic_followup", "enemy_1", 800)
    add_simulation_event("direct_hit", "e", "e_followup", "enemy_3", 900)
    add_simulation_event("direct_hit", "q", "q_followup", "enemy_4", 1000)
    runtime_events = _generic_events_from_simulation(simulation_events, result_by_index, {})
    assert [item.source.skill_slot for item in runtime_events if item.event_type == "direct_hit"] == [
        "r", "r", "r", "r", "basic_attack", "basic_attack", "e", "q", "basic_attack", "e", "q",
    ]
    trace = interpret_mechanic_program(kit.mechanic_program, runtime_events)
    reactive_effects = [
        item for item in trace["effects"]
        if item["effect_id"] == _reactive_rule_id(kit.mechanic_program.rules)
    ]
    assert [item["source"]["target_id"] for item in reactive_effects] == [
        "enemy_1", "enemy_2", "enemy_3", "enemy_4",
    ]
    assert trace["execution_evidence"]["rejected_operations"] == 0
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before_db
    assert hashlib.sha256(artifact_path.read_bytes()).hexdigest() == before_artifact


@pytest.mark.parametrize("attempt_kind", ["USER_SKILL_PROPOSAL", "USER_SKILL_REPAIR"])
@pytest.mark.parametrize("failure_shape", ["mode", "lifecycle"])
def test_saved_synthetic_r_failure_identifies_state_lifecycle_failure_without_writes(tmp_path, attempt_kind, failure_shape):
    """Both mode and lifecycle failures survive stored-response replay unchanged."""
    from types import SimpleNamespace

    from web.services.combat_designer import (
        CombatSkillKitDesignerApplication,
        _authoring_skill_field_errors,
        _saved_authoring_mechanic_context,
        _validate_authoring_skill_proposal,
    )

    payload = _mode_conditioned_r_response() if failure_shape == "mode" else _typed_stateful_r_intent()
    if failure_shape == "mode" and attempt_kind == "USER_SKILL_PROPOSAL":
        payload["skill"]["modes"][0]["actions"][0]["timing_intent"] = "state_consumed"
        payload["skill"]["modes"][0]["actions"][0].pop("condition_state")
    if failure_shape == "lifecycle":
        state_id = payload["state_definitions"][0]["state"]["id"]
        if attempt_kind == "USER_SKILL_PROPOSAL":
            payload["state_definitions"][0]["expires_on_intent"] = "state_consumed"
            payload["skill"]["actions"][0]["timing_intent"] = "support_entry"
            payload["skill"]["actions"][3]["timing_intent"] = "support_entry"
            payload["skill"]["actions"][3].pop("condition_state")
            payload["skill"]["actions"][2] = {"kind": "damage", "timing_intent": "state_consumed", "trigger_text": "无消费路径的合成追加伤害", "target": "enemy", "unit": "percent_atk", "condition_state": {"namespace": "state", "id": state_id}}
        else:
            payload["state_definitions"][0].update(lifecycle="timed", expires_on_intent="direct_hit")
    store, run, draft, payload, db, before_db, artifact_path, before_artifact = _saved_synthetic_r_attempt(tmp_path, payload, attempt_kind)
    state = payload["state_definitions"][0]
    assert isinstance(state["state"]["id"], str)
    assert isinstance(state["name"], str) and state["name"]
    assert isinstance(state["purpose"], str) and state["purpose"]
    current_mode_failure = state["state"]["id"] == "mode_mark"
    if current_mode_failure:
        assert state["name"] == "合成标记"
        assert state["lifecycle"] == "event_bound"
        assert state["expires_on_intent"] == "direct_hit"
        mode = payload["skill"]["modes"][0]
        assert "下一次普通攻击" in mode["condition"]
        if attempt_kind == "USER_SKILL_REPAIR":
            damaged = mode["actions"][0]
            assert damaged["timing_intent"] == "direct_hit"
            assert damaged["condition_state"]["id"] == "mode_mark"
        else:
            assert mode["actions"][0]["timing_intent"] == "state_consumed"
    else:
        # Older saved response pair remains a valid historical regression.
        assert state["state"]["id"] == "return_mark"
        assert state["name"] == "返场记号"
    source = CombatSkillKitDesignerApplication._authoring_mechanic_source(
        SimpleNamespace(response_artifact_store=store), run, draft,
    )
    context = _saved_authoring_mechanic_context(run, draft, source_payload=source)
    with pytest.raises(CreativeIRValidationError) as raised:
        _validate_authoring_skill_proposal(run, draft, "r", payload, saved_mechanics=context)
    errors = _authoring_skill_field_errors(raised.value, "r")
    paths = {(item["field_path"], item["rule_code"]) for item in errors}
    if current_mode_failure and attempt_kind == "USER_SKILL_REPAIR":
        assert (
            "skill.modes[0].actions[0].condition_state.id",
            "DAMAGE_STATE_CONDITION_EVENT_INVALID",
        ) in paths
    elif current_mode_failure:
        assert (
            "skill.modes[0].actions[0].condition_state.id",
            "STATE_CONSUMPTION_PRECONDITION_REQUIRED",
        ) in paths
    elif attempt_kind == "USER_SKILL_PROPOSAL":
        assert state["lifecycle"] == "event_bound"
        assert state["expires_on_intent"] == "state_consumed"
        assert paths == {
            ("state_definitions[0].expires_on_intent", "R_STATE_EXPIRY_NOT_REPRESENTABLE"),
            ("skill.actions[0].timing_intent", "ACTION_EVENT_UNSUPPORTED"),
            ("skill.actions[2].condition_state.id", "STATE_CONSUMPTION_PATH_REQUIRED"),
            ("skill.actions[3].timing_intent", "ACTION_EVENT_UNSUPPORTED"),
        }
        assert len(errors) == len(paths)
    else:
        assert state["lifecycle"] == "timed"
        assert state["expires_on_intent"] == "direct_hit"
        assert paths == {
            ("state_definitions[0].expires_on_intent", "STATE_LIFECYCLE_EXPIRY_CONFLICT"),
        }
        assert len(errors) == len(paths)
    assert any(item["state_id"] == "deferred_mark" and item["slot"] == "passive" for item in context.blocked_state_creation_paths)
    assert context.state_creation_paths == [
        path for path in context.state_creation_paths
        if path["state_id"] == "entry_aura"
        and path["slot"] == "support"
        and path["timing_intent"] == "support_entry"
    ]
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before_db
    assert hashlib.sha256(artifact_path.read_bytes()).hexdigest() == before_artifact


@pytest.mark.parametrize("kind", ["heal", "shield"])
def test_r_can_have_a_real_non_damage_effect(kind):
    payload = _mechanics_v2(has_r=True).model_dump(mode="json")
    payload["skills"]["r"]["actions"] = [{"kind": kind, "machine_event": "direct_hit", "trigger_text": "R命中后作用于自身", "target": "self", "unit": "percent_atk"}]
    mechanics = CombatSkillKitMechanicIRV2.model_validate(payload)
    concept = _concept_v2()
    kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit())
    actor = kit.character_id
    result = simulate_combat_skillkits([kit], [
        {"at_ms": 0, "kind": "use_skill", "actor_id": actor, "skill_id": "r", "source_action_id": "r", "target_id": "enemy_1"},
        {"at_ms": 100, "kind": "direct_hit", "source_action_id": "r", "target_id": "enemy_1", "legal": True, "cause_damage_id": "hit"},
        {"at_ms": 200, "kind": "direct_hit", "source_action_id": "r", "target_id": "enemy_1", "legal": True, "cause_damage_id": "second_hit"},
    ], team_rules={}, initial_active_actor_id=actor, initial_support_meter=0, constellations={})
    effects = result["generic_mechanic"]["traces_by_actor"][actor]["effects"]
    assert len(effects) == 2
    assert all(effect["effect_type"] == kind and effect["target"] == actor and effect["amount"] == 30 for effect in effects)
