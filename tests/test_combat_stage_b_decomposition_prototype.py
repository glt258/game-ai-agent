"""Test the offline B1/B2 boundary with canonical Stage B and numeric fixtures."""

import json
from copy import deepcopy

import pytest
from test_combat_designer_staged_generation import (
    _authoring_ir_v1_payload,
    _legacy_mechanics_as_intent,
)
from test_combat_skillkit_compact_generation import _base_kit, _concept_v2, _numeric
from test_combat_skillkit_generic_mechanics import _mechanics as _ordered_hit_fixture

from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    CombatSkillKitConceptIRV2,
    compile_creative_ir_to_skillkit_v2,
)
from scripts.prototype_combat_stage_b import generate_slots, main, plan_stage_b, project_blueprint


def _fixture():
    concept = _concept_v2().model_dump(mode="json")
    concept["core_mechanic"]["mechanic_features"] = ["ordered_sampling"]
    document = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    document["mechanic_program"] = _ordered_hit_fixture().mechanic_program.model_dump(mode="json")
    return CombatSkillKitConceptIRV2.model_validate(concept), document


def _fragment(slot, document):
    return {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": slot,
        "skill": deepcopy(document["skills"][slot]),
        "state_definitions": [],
    }


def _issues(result):
    return {(item["field_path"], item["rule_code"]) for item in result["issues"]}


def _with_projectile_gaps(document):
    document["skills"]["passive"]["actions"].append(
        {
            "kind": "trigger",
            "target": "enemy",
            "timing_intent": None,
            "trigger_text": "纸牌穿过已有回响",
            "detail": "分成两枚各自命中的弹道",
            "runtime_gap": "Runtime 缺少弹道交叉与独立分裂命中。",
        }
    )
    document["skills"]["q"]["actions"].append(
        {
            "kind": "damage",
            "target": "enemy",
            "unit": "percent_atk",
            "timing_intent": None,
            "trigger_text": "后续折返纸牌命中",
            "detail": "按独立折返时点结算",
            "runtime_gap": "Runtime 缺少独立延迟折返事件。",
        }
    )


def test_valid_fragments_join_and_compile_through_the_existing_numeric_ladder():
    concept, document = _fixture()
    plan = plan_stage_b(concept, project_blueprint(document))
    before = deepcopy(plan.blueprint)

    def generate(slot, request):
        assert "description" not in request["planned_skill"]
        assert all(slot in row["slots"] for row in request["mechanic_contract"]["combinations"])
        reply = _fragment(slot, document)
        if slot == "basic_attack":
            # B2 can elaborate a local effect without adding a shared dependency.
            reply["skill"]["actions"].append(
                {
                    "kind": "shield",
                    "target": "self",
                    "unit": "flat",
                    "trigger_text": "普通命中时",
                    "timing_intent": "direct_hit",
                }
            )
            request["states"].clear()
        return reply

    result = generate_slots(plan, generate)

    assert result["status"] == "MECHANICS_COMPILABLE", result.get("issues")
    assert result["generated_slots"] == ["basic_attack", "passive", "e", "q", "support"]
    assert plan.blueprint == before
    mechanics = result["mechanics"]
    assert mechanics.skills["basic_attack"].actions[-1].kind == "shield"
    kit = compile_creative_ir_to_skillkit_v2(
        concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit()
    )
    assert kit.skills["r"].status == "NO_SKILL"
    assert {"deal_damage", "shield"} <= {
        effect.operation for effect in kit.skills["basic_attack"].effects
    }


def test_joint_validation_still_enforces_slot_event_rules_for_local_b2_effects():
    concept, document = _fixture()
    plan = plan_stage_b(concept, project_blueprint(document))

    def generate(slot, _):
        fragment = _fragment(slot, document)
        if slot == "basic_attack":
            fragment["skill"]["actions"].append(
                {
                    "kind": "shield",
                    "target": "self",
                    "unit": "flat",
                    "trigger_text": "切入时",
                    "timing_intent": "support_entry",
                }
            )
        return fragment

    result = generate_slots(plan, generate)

    assert result["status"] == "INVALID" and result["stopped_at"] == "B3"
    assert ("skills.basic_attack.actions[2].timing_intent", "ACTION_EVENT_UNSUPPORTED") in _issues(
        result
    )


def test_plan_blocks_missing_spend_same_hit_and_free_cooldown_before_generating():
    concept, document = _fixture()
    q = document["skills"]["q"]
    q["actions"] = [action for action in q["actions"] if action["kind"] != "resource_spend"]
    q["reactive_damage"] = [
        {
            "state": {"namespace": "state", "id": "frost_line"},
            "source_skill_slots": ["e", "q"],
            "target": "enemy",
            "unit": "percent_atk",
            "trigger_text": "读取已有霜线状态",
        }
    ]
    document["skills"]["support"].update(
        activation_cost_mode="FREE", numeric_fields=["cooldown_seconds"]
    )
    before = deepcopy(document)
    plan = plan_stage_b(concept, project_blueprint(document))
    result = generate_slots(plan, lambda *_: pytest.fail("Blocked B1 must not generate a slot"))

    assert result["stopped_at"] == "B1" and result["generated_slots"] == []
    assert _issues(result) >= {
        ("skills.support", "FREE_ACTIVATION_CONFLICT"),
        ("skills.q.reactive_damage[0].state.id", "STATE_CREATION_ORDER_INVALID"),
        ("resources.frost_momentum.spend", "RESOURCE_SPEND_PATH_MISSING"),
    }
    assert before == document


def test_support_conditions_cannot_use_unmapped_event_bound_lifecycle():
    concept, document = _fixture()
    state = {"namespace": "state", "id": "support_trace"}
    document["states"].append(
        {
            "state": state,
            "name": "余响",
            "purpose": "下一位行动者的后续命中",
            "lifecycle": "event_bound",
            "expires_on_intent": "next_actor_direct_hit",
        }
    )
    support = document["skills"]["support"]
    support["actions"].append(
        {
            "kind": "state_apply",
            "state": state,
            "state_operation": "create",
            "timing_intent": "support_entry",
            "trigger_text": "支援切入时",
            "target": "next_ally",
        }
    )
    support["reactive_damage"] = [
        {
            "state": state,
            "source_skill_slots": ["e"],
            "target": "enemy",
            "unit": "percent_atk",
            "trigger_text": "后一位行动者命中时结算",
        }
    ]

    plan = plan_stage_b(concept, project_blueprint(document))

    assert plan.findings["status"] == "BLOCKED"
    assert (
        "skills.support.reactive_damage[0].state.id",
        "STATE_CREATION_PATH_REQUIRED",
    ) in _issues(plan.findings)
    assert plan.findings["state_lifecycles"][-1]["generic_expiry_event"] is None


def test_plan_reuses_the_support_input_and_switch_event_gate():
    concept, document = _fixture()
    support = document["skills"]["support"]
    support["input_type"] = "direct_action"
    support["actions"] = [deepcopy(document["skills"]["basic_attack"]["actions"][0])]

    plan = plan_stage_b(concept, project_blueprint(document))

    assert _issues(plan.findings) >= {
        ("skills.support.input_type", "SUPPORT_SWITCH_INPUT_REQUIRED"),
        ("skills.support.actions", "SUPPORT_LEGAL_SWITCH_EVENT_REQUIRED"),
    }


def test_explicit_gaps_survive_assembly_as_design_proposal(tmp_path, capsys):
    concept, document = _fixture()
    _with_projectile_gaps(document)
    case = tmp_path / "offline-stage-b.json"
    case.write_text(
        json.dumps(
            {
                "stage_a": concept.model_dump(mode="json"),
                "plan": project_blueprint(document),
                "fragments": {slot: _fragment(slot, document) for slot in document["skills"]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    assert main(["assemble", str(case)]) == 0
    evidence = json.loads(capsys.readouterr().out)
    result = evidence["result"]
    assert evidence["provider_calls"] == 0
    assert evidence["b1"]["core_mechanic"] == concept.core_mechanic.model_dump(mode="json")
    assert result["status"] == "DESIGN_PROPOSAL_RUNTIME_GAP"
    assert {item["field_path"] for item in result["runtime"]["capability_gaps"]} == {
        "skills.passive.actions[1].timing_intent",
        "skills.q.actions[3].timing_intent",
    }
    assert result["mechanics"]["skills"]["q"]["actions"][-1]["machine_event"] is None


@pytest.mark.parametrize(
    "change", ["remap_gap", "duplicate_gap", "rebind_resource", "invent_event"]
)
def test_slot_generation_cannot_replace_gaps_or_rebind_shared_dependencies(change):
    concept, document = _fixture()
    _with_projectile_gaps(document)
    plan = plan_stage_b(concept, project_blueprint(document))

    def generate(slot, _):
        reply = _fragment(slot, document)
        actions = reply["skill"]["actions"]
        if slot == "passive" and change == "remap_gap":
            actions[-1]["timing_intent"] = "direct_hit"
            actions[-1].pop("runtime_gap")
        if slot == "passive" and change == "duplicate_gap":
            actions.append(
                {
                    "kind": "damage",
                    "target": "enemy",
                    "unit": "percent_atk",
                    "trigger_text": "纸牌穿过已有回响",
                    "timing_intent": "direct_hit",
                }
            )
        if slot == "basic_attack" and change == "rebind_resource":
            actions[1]["target"] = "ally"
        if slot == "q" and change == "invent_event":
            actions[0]["timing_intent"] = "projectile_return"
        return reply

    result = generate_slots(plan, generate)

    assert result["status"] == "INVALID" and result["stopped_at"] == "B2", result
    if change == "invent_event":
        assert any(issue["field_path"].endswith("timing_intent") for issue in result["issues"])
    else:
        assert {issue["rule_code"] for issue in result["issues"]} == {"PLANNED_BINDING_CHANGED"}
