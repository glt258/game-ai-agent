"""Offline regressions for the Stage B contract that failed the first real run.

These tests replay the shapes the real DeepSeek call produced on 2026-11-06, so
they protect two different things:

* structural correctness: what the compiler accepts and rejects;
* honesty: a decision that only exists in prose must not be reported as
  implemented.

They never call a provider.
"""

from __future__ import annotations

import copy

import pytest

from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    CombatSkillKitMechanicIntentIRV1,
    CreativeIRValidationError,
    compile_skillkit_mechanic_intent,
    concept_ir_from_payload,
    stage_b_mechanic_intent_contract,
)
from character_intelligence.combat_decision_implementation import (
    NOT_IMPLEMENTED,
    assess_decision_implementation,
)

CONCEPT_PAYLOAD = {
    "schema_version": "combat_skillkit_concept_ir_v2",
    "combat_identity": {
        "combat_profession": "guard",
        "element": "kinetic",
        "team_role": "sub_dps",
    },
    "core_mechanic": {
        "name": "拦截窗口",
        "rule": "队友即将受到攻击时，伊斯卡可消耗本轮行动展开护臂刃拦截。",
        "trigger": "队友成为敌方攻击目标且攻击即将命中时。",
        "payoff": "队友免受该次伤害并被推离；伊斯卡承受转移的伤害。",
        "limitation": "拦截消耗本轮行动与站位，无法同时输出。",
        "mechanic_features": ["explicit_reaction", "support_axis"],
    },
    "player_decision": {
        "decision_point": "队友即将受到攻击时，是否放弃本轮输出展开拦截？",
        "alternatives": [
            {
                "action": "继续输出，不拦截",
                "opportunity_cost": "放弃保护队友的机会。",
                "consequence": "保持输出节奏，队友可能承受完整伤害。",
            },
            {
                "action": "展开护臂刃拦截",
                "opportunity_cost": "消耗本轮行动与站位，无法输出。",
                "consequence": "队友免伤并被推离，伊斯卡承受转移伤害。",
            },
        ],
        "failure_case": "时机错误或队友已脱离范围则拦截落空。",
    },
    "resources": [],
    "normal_rotation": ["basic_attack", "e", "basic_attack", "q"],
    "advanced_rotation": ["basic_attack", "e", "support_switch", "q"],
    "design_tradeoffs": ["保护与输出互斥。"],
    "team_synergy": {
        "trigger": "拦截成功后",
        "effect": "队友获得短暂位置优势。",
        "limitation": "每次窗口仅一次。",
        "partner_ids": ["char_office_001"],
    },
}


def _concept():
    return concept_ir_from_payload(copy.deepcopy(CONCEPT_PAYLOAD))


def _action(kind: str, timing: str, **extra):
    base = {
        "kind": kind,
        "trigger_text": "触发",
        "target": "selected_enemy",
        "timing_intent": timing,
    }
    if kind in {"damage", "heal", "shield"}:
        base["unit"] = "percent_atk"
    base.update(extra)
    return base


def _skill(slot: str, actions=None, **extra):
    payload = {
        "status": "DEFINED",
        "name": f"{slot} 技能",
        "description": f"{slot} 的技能描述。",
        "input_type": (
            "passive_trigger" if slot == "passive"
            else ("support_switch" if slot == "support" else "direct_action")
        ),
        "trigger": "触发条件",
        "role_in_loop": "build",
        "activation_cost_mode": "FREE",
        "actions": actions if actions is not None else [],
    }
    payload.update(extra)
    return payload


def _intent(*, creator_timing="activation", creator_operation="create",
            reactive_on="q", with_decisions=True):
    """Build the intent IR that either compiles or fails, matching the real run."""

    reactive = [
        {
            "state": {"namespace": "state", "id": "seen_mark"},
            "source_skill_slots": ["basic_attack", "passive", "e", "q", "support"],
            "target": "enemy",
            "unit": "percent_atk",
            "growth_scaled": True,
            "consume_state": True,
            "maximum_triggers": 1,
            "trigger_text": "命中带标记目标后追加一次",
        }
    ]
    skills = {
        "basic_attack": _skill("basic_attack", [_action("damage", "direct_hit")]),
        "passive": _skill(
            "passive",
            [
                _action(
                    "state_apply",
                    creator_timing,
                    state={"namespace": "state", "id": "seen_mark"},
                    state_operation=creator_operation,
                )
            ],
        ),
        "e": _skill("e", [_action("damage", "direct_hit")]),
        "q": _skill("q", [_action("damage", "direct_hit")]),
        "support": _skill("support", [_action("damage", "support_entry")]),
        "r": {"status": "NO_SKILL"},
    }
    if reactive_on is not None:
        skills[reactive_on]["reactive_damage"] = reactive
    return {
        "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        "skills": skills,
        "states": [
            {
                "state": {"namespace": "state", "id": "seen_mark"},
                "name": "观察标记",
                "purpose": "记录已命中目标",
                "lifecycle": "persistent",
            }
        ],
    }


# --- 1 / 8: legal creation chain compiles without resources or stacking ------


def test_activation_created_state_feeds_a_conditional_damage():
    """A state created on activation can back a direct_hit conditioned damage.

    This is the shape the real run should have produced instead of creating the
    mark on Q's second beat, which Runtime cannot receive.
    """

    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(_intent()), _concept()
    )

    assert mechanics.mechanic_program is not None
    assert [rule.event_type for rule in mechanics.mechanic_program.rules] == ["direct_hit"]
    assert [state.state_id for state in mechanics.mechanic_program.states] == ["seen_mark"]


def test_a_simple_skill_set_passes_without_any_resource_or_stacking():
    """Simple designs stay legal: no resources, no stacking, no extra states."""

    payload = _intent(reactive_on=None)
    payload["skills"]["passive"] = _skill("passive", [_action("damage", "direct_hit")])

    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(payload), _concept()
    )

    assert mechanics.skills["passive"].actions[0].kind == "damage"
    assert mechanics.mechanic_program is None or not mechanics.mechanic_program.rules


# --- 2 / 4: illegal creator event is rejected, with the actionable diagnosis --


def test_state_creation_on_q_second_beat_is_rejected_by_the_action_not_the_damage():
    """The real failure: Q created a mark on second_axis_beat.

    The diagnostic must name the action event, because the conditioner itself is
    well formed. Without this, the error points at the conditioned damage and the
    real defect is invisible to both the model and the repair loop.
    """

    payload = _intent(creator_timing="second_axis_beat", creator_operation="create_after_direct_hit")

    with pytest.raises(CreativeIRValidationError) as caught:
        compile_skillkit_mechanic_intent(
            CombatSkillKitMechanicIntentIRV1.model_validate(payload), _concept()
        )

    issues = caught.value.details["issues"]
    assert [issue["rule_code"] for issue in issues] == ["ACTION_EVENT_UNSUPPORTED"]
    assert issues[0]["field_path"] == "skills.q.reactive_damage[0].state.id"
    assert "axis_second_beat_bonus" in issues[0]["message"]
    assert "direct_hit" in issues[0]["message"]


# --- 3: undeclared extra fields are still refused ----------------------------


def test_a_concept_with_an_undeclared_field_is_rejected():
    """Replays `team_synergy.partner_ids_note` from the first real call."""

    payload = copy.deepcopy(CONCEPT_PAYLOAD)
    payload["team_synergy"]["partner_ids_note"] = "补充说明"

    with pytest.raises(Exception) as caught:
        concept_ir_from_payload(payload)

    assert "partner_ids_note" in str(caught.value) or "extra" in str(caught.value).lower()


# --- 5 / 6: direction traceability is authoritative, never silently faked -----


def test_authoritative_direction_fills_a_missing_declaration_and_records_it():
    from web.services.combat_designer import _apply_authoritative_direction

    concept = _concept()
    assert concept.player_decision.source_direction_id is None
    audit: dict = {}

    patched = _apply_authoritative_direction(concept, {"direction_id": "intercept_envelope"}, audit)

    assert patched.player_decision.source_direction_id == "intercept_envelope"
    recorded = audit["decision_direction"]
    assert recorded["selected"] == "intercept_envelope"
    assert recorded["declared_by_model"] is None
    assert recorded["model_declaration_matches"] is False
    assert recorded["source"] == "system_selected_direction"


def test_a_direction_mismatch_is_recorded_as_a_mismatch_not_a_success():
    from web.services.combat_designer import _apply_authoritative_direction

    concept = _concept()
    concept = concept.model_copy(
        update={
            "player_decision": concept.player_decision.model_copy(
                update={"source_direction_id": "detach_return"}
            )
        }
    )
    audit: dict = {}

    patched = _apply_authoritative_direction(concept, {"direction_id": "intercept_envelope"}, audit)

    assert patched.player_decision.source_direction_id == "intercept_envelope"
    assert audit["decision_direction"]["declared_by_model"] == "detach_return"
    assert audit["decision_direction"]["model_declaration_matches"] is False


def test_a_concept_without_a_decision_keeps_none_for_legacy_runs():
    from web.services.combat_designer import _apply_authoritative_direction

    concept = _concept()
    concept = concept.model_copy(update={"player_decision": None})
    audit: dict = {}

    patched = _apply_authoritative_direction(concept, {"direction_id": "intercept_envelope"}, audit)

    assert patched.player_decision is None
    assert "decision_direction" not in audit


# --- 7: prose-only protection is reported as unimplemented -------------------


def test_damage_only_skills_do_not_count_as_implemented_protection():
    """The real Stage B output: every effect targeted an enemy.

    The concept promises protection, the IR only deals damage. The auditor must
    say NOT_IMPLEMENTED rather than accept the prose.
    """

    concept = _concept()
    payload = _intent(reactive_on=None)
    payload["skills"]["support"] = _skill("support", [_action("damage", "support_entry")])
    mechanics = compile_skillkit_mechanic_intent(
        CombatSkillKitMechanicIntentIRV1.model_validate(payload), concept
    )

    verdict = assess_decision_implementation(concept, mechanics)

    assert verdict["status"] == NOT_IMPLEMENTED
    assert verdict["evidence_scope"]["level"] == "skill_ir_declarations"


# --- 9: the Stage B payload really carries the decision ----------------------


def test_stage_b_payload_carries_every_decision_field():
    from web.services.combat_designer import _concept_digest

    digest = _concept_digest(_concept())
    decision = digest["player_decision"]

    assert decision["decision_point"]
    assert len(decision["alternatives"]) >= 2
    assert all(item["opportunity_cost"] for item in decision["alternatives"])
    assert all(item["consequence"] for item in decision["alternatives"])
    assert decision["failure_case"]


# --- 10: the contract the model receives states the real constraints ---------


def test_generation_contract_states_the_event_whitelist_and_decision_duties():
    contract = stage_b_mechanic_intent_contract(_concept())

    rules = contract["action_event_rules"]
    assert "combinations" in rules
    assert "state_apply" in rules
    assert "reactive_damage" in rules

    requirement = contract["decision_implementation_requirement"]
    assert requirement is not None
    joined = " ".join(requirement["must_state"])
    for expected in ("技能槽", "放弃", "Runtime 无法执行"):
        assert expected in joined
    assert "叠层" in requirement["rules"]


def test_generation_contract_omits_decision_duties_without_a_decision():
    concept = _concept()
    concept = concept.model_copy(update={"player_decision": None})

    contract = stage_b_mechanic_intent_contract(concept)

    assert contract["decision_implementation_requirement"] is None


# --- 3: a conditioned damage with no creator at all is still refused ---------


def test_a_conditioned_damage_without_any_creator_is_refused():
    """No state_apply anywhere: the state is declared but never created.

    This is distinct from the real failure, where a creator existed but sat on an
    event Runtime cannot receive. Both must be refused, for different reasons.
    """

    payload = _intent(reactive_on=None)
    payload["skills"]["q"]["reactive_damage"] = [
        {
            "state": {"namespace": "state", "id": "seen_mark"},
            "source_skill_slots": ["basic_attack", "e", "q"],
            "target": "enemy",
            "unit": "percent_atk",
            "growth_scaled": True,
            "consume_state": True,
            "maximum_triggers": 1,
            "trigger_text": "命中带标记目标后追加一次",
        }
    ]
    payload["skills"]["passive"] = _skill("passive", [_action("damage", "direct_hit")])

    with pytest.raises(CreativeIRValidationError) as caught:
        compile_skillkit_mechanic_intent(
            CombatSkillKitMechanicIntentIRV1.model_validate(payload), _concept()
        )

    issues = caught.value.details["issues"]
    assert issues[0]["rule_code"] == "STATE_CREATION_PATH_REQUIRED"


# --- 4 / 5: the real Stage B request carries the constraints end to end -----


def test_the_final_stage_b_request_carries_every_new_constraint(tmp_path):
    """Serialize the real request the provider would receive and audit it.

    Checks the shape after JSON round-trip, because truncation or overwrite would
    happen during serialization rather than in the contract object itself.
    """

    import json as _json
    from types import SimpleNamespace

    from test_combat_designer_staged_generation import FakeProvider, _service
    from test_combat_skillkit_compact_generation import _base_kit
    from web.services.combat_designer import _apply_authoritative_direction

    concept = _apply_authoritative_direction(
        _concept(), {"direction_id": "intercept_envelope"}, {}
    )
    service, _ = _service(tmp_path, FakeProvider([]))
    run = SimpleNamespace(
        run_id="task21-request-audit",
        character_id="char_office_003",
        source_fingerprint="audit",
        base_kit=_base_kit(),
        character_context={},
        brief="拦截窗口",
    )
    prompt = service._build_stage_b_prompt(run, concept)
    user_message = next(
        item for item in prompt_messages(service, prompt) if item["role"] == "user"
    )
    payload = _json.loads(user_message["content"])

    assert payload["mechanic_contract"] == stage_b_mechanic_intent_contract(concept)
    assert payload["mechanic_contract"]["action_event_rules"]
    assert payload["mechanic_contract"]["decision_implementation_requirement"] is not None
    assert any(
        "feature_bindings" in item
        for item in payload["mechanic_contract"]["invariants"]
    )

    decision = payload["core_concept"]["player_decision"]
    assert decision["source_direction_id"] == "intercept_envelope"
    assert decision["decision_point"]
    assert len(decision["alternatives"]) >= 2
    assert decision["failure_case"]


def prompt_messages(service, prompt):
    """Serialize with the production adapter so the audit sees the real shape."""

    from agents.live_llm import LiveLLMAdapter

    return LiveLLMAdapter._provider_messages(prompt)


def test_stage_b_provider_contract_teaches_concise_fields_without_weakening_schema(tmp_path):
    """JSON Object mode gets advisory schema guidance plus strict local validation."""

    import json
    from types import SimpleNamespace

    from agents.live_llm import LiveLLMAdapter
    from agents.provider_protocol import NegotiatedResponseContract, ResponseMode
    from agents.response_contracts import response_contract_for
    from test_combat_designer_staged_generation import FakeProvider, _service
    from test_combat_skillkit_compact_generation import _base_kit
    from web.services.combat_designer import _AUTHORING_STAGE_SYSTEM_CONTRACT

    service, _provider = _service(tmp_path, FakeProvider([]))
    run = SimpleNamespace(
        run_id="stage-b-output-contract",
        character_id="char_office_003",
        source_fingerprint="synthetic-output-contract",
        base_kit=_base_kit(),
        character_context={},
        brief="合成测试输入",
    )
    prompt = service._build_stage_b_prompt(run, _concept())

    # These distinctions reduce the chance that the model puts a full design in
    # a bounded display field or invents a nested convenience object.
    assert "description 不得超过 120 个字符" in _AUTHORING_STAGE_SYSTEM_CONTRACT
    assert "不得通过截断 description" in _AUTHORING_STAGE_SYSTEM_CONTRACT
    assert "动作是由 kind 判别的扁平对象" in _AUTHORING_STAGE_SYSTEM_CONTRACT
    assert "不得输出 Schema 未声明的字段" in _AUTHORING_STAGE_SYSTEM_CONTRACT
    assert "来源冲突" in _AUTHORING_STAGE_SYSTEM_CONTRACT
    assert "不得由任一来源静默覆盖另一方" in _AUTHORING_STAGE_SYSTEM_CONTRACT

    negotiated = NegotiatedResponseContract(
        prompt.response_format,
        ResponseMode.JSON_OBJECT,
    )
    messages = LiveLLMAdapter._include_negotiated_schema_guidance(
        prompt,
        LiveLLMAdapter._provider_messages(prompt),
        negotiated,
    )
    marker = "Authoritative JSON Schema for the root response:\n"
    assert marker in messages[0]["content"]
    transmitted_schema = json.loads(messages[0]["content"].split(marker, 1)[1])
    expected_schema = response_contract_for(prompt.response_format).json_schema
    assert transmitted_schema == dict(expected_schema)

    skill_schema = transmitted_schema["$defs"]["SkillMechanicIntentIRV1"]
    assert skill_schema["properties"]["description"]["maxLength"] == 120
    assert "完整机制" in skill_schema["properties"]["description"]["description"]
    assert skill_schema["properties"]["actions"]["items"]["description"]
    damage_schema = transmitted_schema["$defs"]["DamageActionIntentIRV1"]
    assert damage_schema["additionalProperties"] is False
    assert "damage" not in damage_schema["properties"]
    assert "kind_unused" not in damage_schema["properties"]


def test_stage_b_keeps_overlength_and_extra_field_errors_strict():
    """Bad model output remains a typed failure; normalization never hides it."""

    from pydantic import ValidationError

    from character_intelligence.combat_skillkit_creative_ir import (
        CombatSkillKitMechanicIntentIRV1,
        normalize_stage_b_response_v2,
    )

    too_long = _intent(reactive_on=None)
    too_long["skills"]["basic_attack"]["description"] = "长" * 121
    with pytest.raises(ValidationError) as length_error:
        CombatSkillKitMechanicIntentIRV1.model_validate(too_long)
    assert any(
        issue["loc"] == ("skills", "basic_attack", "description")
        and issue["type"] == "string_too_long"
        for issue in length_error.value.errors()
    )

    extra_field = _intent(reactive_on=None)
    extra_field["skills"]["basic_attack"]["actions"][0]["kind_unused"] = "segment_index"
    normalized, operations = normalize_stage_b_response_v2(extra_field, _concept())
    assert operations == []
    assert normalized["skills"]["basic_attack"]["actions"][0]["kind_unused"] == "segment_index"
    with pytest.raises(ValidationError) as extra_error:
        CombatSkillKitMechanicIntentIRV1.model_validate(normalized)
    assert any(
        issue["loc"] == ("skills", "basic_attack", "actions", 0, "damage", "kind_unused")
        and issue["type"] == "extra_forbidden"
        for issue in extra_error.value.errors()
    )
