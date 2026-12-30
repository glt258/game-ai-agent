"""Offline checks for the mechanism-intent handoff and the frozen evidence."""

import hashlib
import json
import os
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_combat_designer_staged_generation import CHARACTER_ID
from test_combat_skillkit_compact_generation import _numeric
from test_combat_stage_b_decomposition_prototype import _fixture
from test_stage_b_decomposition_api import (
    _event,
    _fake,
    _group_response,
    _isolated,
    _start,
    offline_process,  # noqa: F401 - pytest fixture registration
)

from character_intelligence.combat_skillkit_creative_ir import PlayerDecisionIR
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
    CombatSkillKitMechanismIntentV2,
)
from scripts.prototype_combat_stage_b import validate_joint
from scripts.prototype_combat_stage_b_intent import MechanismIntent, map_intent, replay
from scripts.stage_b_decomposition_api import (
    _b1_schema,
    _plan_event_rules,
    _stage_a_intent_bindings,
    read_stage_a_reference,
)
from web.services.llm_provider_settings import WindowsDPAPISecretProtector
from web.services.stage_response_artifacts import StageResponseArtifactStore


def _effect(slot, meaning, when, text, subject=None, **fields):
    return {
        "slot": slot,
        "effect": meaning,
        "when": when,
        "text": text,
        "on": subject,
        "recipient": "enemy",
        **fields,
    }


def _authored_control():
    """A control authored in the new vocabulary before any event IDs exist."""
    return {
        "schema_version": COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
        "roles": {
            slot: {"role_in_loop": role, "duty": "主动使用并命中时。", "cost": cost}
            for slot, role, cost in (
                ("basic_attack", "build", None),
                ("passive", "follow_up", None),
                ("e", "setup", "CHARGES"),
                ("q", "payoff", "COOLDOWN"),
                ("support", "bridge", None),
            )
        }
        | {"r": None},
        "effects": [
            _effect("basic_attack", "gain", "own_impact", "direct_hit", "frost_momentum"),
            _effect("e", "gain", "own_impact", "skill_hit", "frost_momentum"),
            _effect("e", "open", "own_impact", "skill_hit", "frost_line"),
            _effect("e", "open", "own_impact", "skill_hit", "second_beat"),
            _effect("passive", "consume", "own_impact", "on_crystal_break", "second_beat"),
            _effect("q", "spend", "cast", "on_use", "frost_momentum"),
            _effect("q", "consume", "own_impact", "skill_hit", "frost_line"),
            _effect(
                "support",
                "assist",
                "switch_in",
                "support_entry",
                collaboration="q",
                benefit="为 Q 保留队伍轮转窗口。",
            ),
        ],
        "states": [
            {
                "state_id": "frost_line",
                "name": "霜线",
                "purpose": "短时标记可供 Q 消耗。",
                "lifetime": "timed",
            },
            {
                "state_id": "second_beat",
                "name": "第二拍资格",
                "purpose": "第一拍后允许一次后续攻击兑现。",
                "lifetime": "timed",
            },
        ],
        "features": [
            {
                "feature": "ordered_sampling",
                "slots": ["e", "q"],
                "promise": "E 记录合法命中，Q 结算序列。",
            },
        ],
    }


def _authored_control_v2(concept, legacy=None):
    """Port the established complex positive fixture through Stage A aliases."""
    legacy = legacy or _authored_control()
    bindings = _stage_a_intent_bindings(concept)
    resources = {row["resource_id"]: row["resource_ref"] for row in bindings["resources"]}
    features = {row["feature_id"]: row["feature_ref"] for row in bindings["features"]}
    choices = {row["action"]: row for row in bindings["choices"]}
    team_synergy_refs = [row["team_synergy_ref"] for row in bindings["team_synergies"]]
    effect_refs = [f"effect_{index}" for index, _ in enumerate(legacy["effects"], start=1)]
    effects = []
    for effect_ref, source in zip(effect_refs, legacy["effects"], strict=True):
        row = dict(source)
        reference = row.pop("on", None)
        row.update(
            effect_ref=effect_ref,
            resource_ref=(
                resources[reference]
                if row["effect"] in {"gain", "spend"} and reference is not None
                else None
            ),
            state_ref=(
                reference
                if row["effect"] in {"open", "consume", "clear", "react"}
                or (row["effect"] == "strike" and reference is not None)
                else None
            ),
            gap_ref=None,
            feature_refs=[],
            team_synergy_refs=(
                team_synergy_refs
                if row["slot"] == "support" and row.get("collaboration") is not None
                else []
            ),
        )
        effects.append(row)

    states = [
        {"state_ref": row["state_id"], **{key: value for key, value in row.items() if key != "state_id"}}
        for row in legacy["states"]
    ]
    feature_bindings = [
        {
            "feature_ref": features[row["feature"]],
            "slots": row["slots"],
            "promise": row["promise"],
        }
        for row in legacy["features"]
    ]
    by_selector = {
        (row["slot"], row["effect"], row.get("on"), row.get("when"), row.get("mode")): effect_ref
        for effect_ref, row in zip(effect_refs, legacy["effects"], strict=True)
    }
    choice_rows = []
    for row in legacy.get("choices", []):
        steps = []
        for step in row["steps"]:
            selector = (
                step["slot"],
                step["effect"],
                step.get("on"),
                step.get("when"),
                step.get("mode"),
            )
            steps.append({"effect_ref": by_selector[selector]})
        choice_rows.append(
            {
                "choice_ref": choices[row["action"]]["choice_ref"],
                "opportunity_cost_ref": choices[row["action"]]["opportunity_cost_ref"],
                "condition": row["condition"],
                "benefit": row["benefit"],
                "risk": row["risk"],
                "window_state_ref": row.get("window"),
                "steps": steps,
            }
        )
    return {
        "schema_version": COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
        "roles": legacy["roles"],
        "effects": effects,
        "states": states,
        "choices": choice_rows,
        "feature_bindings": feature_bindings,
    }


def test_v2_intent_contract_uses_typed_source_refs_not_repeated_ids_or_event_ids():
    schema = CombatSkillKitMechanismIntentV2.model_json_schema()
    properties = schema["properties"]
    effect_name = properties["effects"]["items"]["$ref"].rsplit("/", 1)[-1]
    choice_name = properties["choices"]["items"]["$ref"].rsplit("/", 1)[-1]
    effect_fields = schema["$defs"][effect_name]["properties"]
    choice_fields = schema["$defs"][choice_name]["properties"]
    step_name = choice_fields["steps"]["items"]["$ref"].rsplit("/", 1)[-1]

    assert COMBAT_SKILLKIT_MECHANISM_INTENT_V2 == "combat_skillkit_mechanism_intent_v2"
    assert properties["schema_version"]["const"] == COMBAT_SKILLKIT_MECHANISM_INTENT_V2
    assert "resource_ref" in effect_fields and "state_ref" in effect_fields
    assert "on" not in effect_fields
    assert "team_synergy_refs" in effect_fields
    assert effect_fields["feature_refs"]["uniqueItems"] is True
    assert effect_fields["team_synergy_refs"]["uniqueItems"] is True
    effect_condition = next(
        rule for rule in schema["$defs"][effect_name]["allOf"]
        if rule.get("if", {}).get("properties", {}).get("effect", {}).get("enum")
        == ["strike", "assist", "observe"]
    )
    assert effect_condition["then"]["properties"]["state_ref"]["type"] == "null"
    assert "feature_bindings" in properties and "features" not in properties
    assert "choice_ref" in choice_fields and "action" not in choice_fields
    assert "opportunity_cost_ref" in choice_fields
    assert set(schema["$defs"][step_name]["properties"]) == {"effect_ref"}
    assert "event_id" not in json.dumps(schema)


def test_v2_rejects_resource_and_state_reference_namespace_confusion():
    concept, _ = _fixture()
    authored = _authored_control_v2(concept)
    resource_as_state = deepcopy(authored)
    resource_as_state["effects"][0]["resource_ref"] = None
    resource_as_state["effects"][0]["state_ref"] = "frost_line"
    state_as_resource = deepcopy(authored)
    state_as_resource["effects"][2]["state_ref"] = None
    state_as_resource["effects"][2]["resource_ref"] = _stage_a_intent_bindings(concept)[
        "resources"
    ][0]["resource_ref"]

    with pytest.raises(ValidationError):
        CombatSkillKitMechanismIntentV2.model_validate(resource_as_state)
    with pytest.raises(ValidationError):
        CombatSkillKitMechanismIntentV2.model_validate(state_as_resource)


@pytest.mark.parametrize(
    ("reference_field", "effect_index"),
    [("feature_refs", 0), ("team_synergy_refs", 7)],
)
def test_v2_rejects_duplicate_frozen_references_within_one_effect(
    reference_field, effect_index
):
    concept, _ = _fixture()
    intent = _authored_control_v2(concept)
    bindings = _stage_a_intent_bindings(concept)
    binding_key = "features" if reference_field == "feature_refs" else "team_synergies"
    alias_key = "feature_ref" if reference_field == "feature_refs" else "team_synergy_ref"
    reference = bindings[binding_key][0][alias_key]
    intent["effects"][effect_index][reference_field] = [reference, reference]
    assert not Draft202012Validator(
        CombatSkillKitMechanismIntentV2.model_json_schema()
    ).is_valid(intent)

    with pytest.raises(ValidationError) as error:
        CombatSkillKitMechanismIntentV2.model_validate(intent)

    assert any(item["loc"][-1] == reference_field for item in error.value.errors())


def test_v2_allows_one_frozen_reference_to_bind_distinct_effects():
    concept, _ = _fixture()
    intent = _authored_control_v2(concept)
    bindings = _stage_a_intent_bindings(concept)
    feature_ref = bindings["features"][0]["feature_ref"]
    synergy_ref = bindings["team_synergies"][0]["team_synergy_ref"]
    intent["effects"][0]["feature_refs"] = [feature_ref]
    intent["effects"][1]["feature_refs"] = [feature_ref]
    intent["effects"][6]["team_synergy_refs"] = [synergy_ref]
    assert Draft202012Validator(
        CombatSkillKitMechanismIntentV2.model_json_schema()
    ).is_valid(intent)

    result = map_intent(
        concept,
        CombatSkillKitMechanismIntentV2.model_validate(intent),
        frozen_bindings=bindings,
    )

    assert result["status"] == "READY_FOR_B2", result["questions"]
    feature_binding = next(
        row for row in result["feature_binding_provenance"]
        if row["feature_ref"] == feature_ref
    )
    assert feature_binding["effect_refs"] == ["effect_1", "effect_2"]
    synergy_binding = next(
        row for row in result["team_synergy_binding_provenance"]
        if row["team_synergy_ref"] == synergy_ref
    )
    assert synergy_binding["effect_refs"] == ["effect_7", "effect_8"]


@pytest.mark.parametrize("effect_kind", ["assist", "observe", "strike"])
def test_v2_rejects_state_reference_for_effects_that_do_not_read_state(effect_kind):
    concept, _ = _fixture()
    intent = _authored_control_v2(concept)
    effect = intent["effects"][7]
    effect.update(
        effect=effect_kind,
        resource_ref=None,
        state_ref=intent["states"][0]["state_ref"],
    )
    assert not Draft202012Validator(
        CombatSkillKitMechanismIntentV2.model_json_schema()
    ).is_valid(intent)

    with pytest.raises(ValidationError) as error:
        CombatSkillKitMechanismIntentV2.model_validate(intent)

    assert any(item["loc"][-1] == "state_ref" for item in error.value.errors())


def test_v2_maps_a_strike_effect_without_a_state_reference():
    concept, _ = _fixture()
    intent = _authored_control_v2(concept)
    intent["effects"].append(
        {
            **intent["effects"][0],
            "effect_ref": "state_bound_strike",
            "slot": "passive",
            "effect": "strike",
            "when": "own_impact",
            "text": "命中时读取目标霜线。",
            "resource_ref": None,
            "state_ref": None,
            "feature_refs": [],
            "team_synergy_refs": [],
        }
    )

    parsed = CombatSkillKitMechanismIntentV2.model_validate(intent)
    result = map_intent(concept, parsed, frozen_bindings=_stage_a_intent_bindings(concept))

    assert result["status"] == "READY_FOR_B2", result["questions"]
    event = next(
        item for item in result["draft_mapping"]["events"]
        if item["trigger_text"] == "命中时读取目标霜线。"
    )
    assert "reference" not in event


def test_v2_keeps_state_reference_on_a_reactive_effect():
    concept, _ = _fixture()
    intent = _authored_control_v2(concept)
    intent["effects"][7].update(
        effect="react",
        resource_ref=None,
        state_ref="frost_line",
        when="own_impact",
        reacting_to=["e"],
    )

    assert Draft202012Validator(
        CombatSkillKitMechanismIntentV2.model_json_schema()
    ).is_valid(intent)
    parsed = CombatSkillKitMechanismIntentV2.model_validate(intent)
    assert parsed.effects[7].state_ref == "frost_line"


def _authored_choice_binding_control(concept):
    """Build two distinct Stage A choices for opportunity-cost binding checks."""
    decision = PlayerDecisionIR(
        decision_point="决定兑现时机",
        alternatives=[
            {
                "action": "立即兑现",
                "opportunity_cost": "放弃等待之后出现的更好目标",
                "consequence": "马上结算当前收益",
            },
            {
                "action": "等待聚敌",
                "opportunity_cost": "等待期间失去即时输出",
                "consequence": "提高后续覆盖收益",
            },
        ],
        failure_case="等待过久会错过有效窗口。",
    )
    concept = concept.model_copy(update={"player_decision": decision})
    legacy = _authored_control()
    legacy["choices"] = [
        {
            "action": "立即兑现",
            "condition": "当前窗口已开启时立即兑现。",
            "benefit": "不延误当前结算。",
            "risk": {
                "kind": "forgo_later_opportunity",
                "consequence": "承担当下立即结算的风险。",
            },
            "window": None,
            "steps": [
                {"slot": "e", "effect": "gain", "on": "frost_momentum", "when": "own_impact"},
                {"slot": "e", "effect": "open", "on": "frost_line", "when": "own_impact"},
            ],
        },
        {
            "action": "等待聚敌",
            "condition": "回响窗口仍有效且敌人聚集时等待。",
            "benefit": "覆盖更多敌人。",
            "risk": {
                "kind": "window_expires",
                "consequence": "可能失去短时回响。",
            },
            "window": "frost_line",
            "steps": [
                {"slot": "e", "effect": "open", "on": "frost_line", "when": "own_impact"},
                {"slot": "q", "effect": "spend", "on": "frost_momentum", "when": "cast"},
                {"slot": "q", "effect": "consume", "on": "frost_line", "when": "own_impact"},
            ],
        },
    ]
    return concept, _authored_control_v2(concept, legacy)


def test_v2_rejects_a_choice_bound_to_another_stage_a_opportunity_cost():
    concept, intent = _authored_choice_binding_control(_fixture()[0])
    bindings = _stage_a_intent_bindings(concept)
    intent["choices"][0]["opportunity_cost_ref"] = bindings["choices"][1][
        "opportunity_cost_ref"
    ]
    intent["choices"][0]["risk"]["consequence"] = bindings["choices"][1][
        "opportunity_cost"
    ]
    assert Draft202012Validator(
        CombatSkillKitMechanismIntentV2.model_json_schema()
    ).is_valid(intent)

    result = map_intent(
        concept,
        CombatSkillKitMechanismIntentV2.model_validate(intent),
        frozen_bindings=bindings,
    )

    assert result["status"] == "NEEDS_DECISION", result["questions"]
    assert result["b1_plan"] is None
    assert "STAGE_A_OPPORTUNITY_COST_REFERENCE_MISMATCH" in {
        item["code"] for item in result["questions"]
    }


def test_v2_allows_additional_choice_risk_without_rewriting_frozen_cost():
    concept, intent = _authored_choice_binding_control(_fixture()[0])
    intent["choices"][0]["risk"]["consequence"] = "立即兑现会失去调整站位的机会。"
    bindings = _stage_a_intent_bindings(concept)
    assert Draft202012Validator(
        CombatSkillKitMechanismIntentV2.model_json_schema()
    ).is_valid(intent)

    result = map_intent(
        concept,
        CombatSkillKitMechanismIntentV2.model_validate(intent),
        frozen_bindings=bindings,
    )

    assert result["status"] == "READY_FOR_B2", result["questions"]
    first, = [
        row for row in result["choice_binding_provenance"]
        if row["choice_ref"] == bindings["choices"][0]["choice_ref"]
    ]
    assert first["source_opportunity_cost"] == bindings["choices"][0]["opportunity_cost"]
    assert first["opportunity_cost_ref"] == bindings["choices"][0]["opportunity_cost_ref"]


def _control_scenario():
    events = []
    for index, elapsed in enumerate((0, 12000), 1):
        source = f"e{index}"
        events.extend(
            [
                {
                    "kind": "use_skill",
                    "actor_id": CHARACTER_ID,
                    "skill_id": "e",
                    "at_ms": elapsed,
                    "source_action_id": source,
                },
                {
                    "kind": "direct_hit",
                    "actor_id": CHARACTER_ID,
                    "source_action_id": source,
                    "cause_damage_id": f"hit{index}",
                    "target_id": "opponent",
                    "at_ms": elapsed + 10,
                    "legal": True,
                },
            ]
        )
    events.append(
        {
            "kind": "use_skill",
            "actor_id": CHARACTER_ID,
            "skill_id": "q",
            "at_ms": 12200,
            "source_action_id": "q_payoff",
        }
    )
    return {
        "initial_active_actor_id": CHARACTER_ID,
        "events": events,
        "expected_behaviors": [
            {
                "expectation_id": expectation,
                "feature_id": "ordered_sampling",
                "kind": kind,
                "reference_id": reference,
                "expected_value": value,
            }
            for expectation, kind, reference, value in (
                ("two_hits", "rule_applied", "record_legal_hit", 2),
                ("settled_once", "rule_applied", "settle_ordered_hits", 1),
                ("spend_committed", "resource_equals", "frost_momentum", 30),
            )
        ],
    }


@pytest.mark.usefixtures("offline_process")
def test_authored_complex_intent_compiles_and_runs_through_existing_b2_b3(tmp_path):
    concept, blueprint = _fixture()
    record, settlement = blueprint["mechanic_program"]["rules"]
    record["conditions"][0]["expression"]["expected_actor_id"] = CHARACTER_ID
    settlement["operations"] = [settlement["operations"][0]]
    blueprint["mechanic_program"]["parameters"] = [blueprint["mechanic_program"]["parameters"][0]]
    blueprint["states"][1].update(lifecycle="timed", expires_on_intent=None)
    frozen_bindings = _stage_a_intent_bindings(concept)
    mechanism = CombatSkillKitMechanismIntentV2.model_validate(
        _authored_control_v2(concept)
    )
    result = map_intent(concept, mechanism, frozen_bindings=frozen_bindings)
    assert result["status"] == "READY_FOR_B2", result["questions"]
    plan = result["b1_plan"]
    assert result["native_event_count"] == 8 and result["gap_event_count"] == 0
    Draft202012Validator(_b1_schema(concept, _plan_event_rules(concept))).validate(plan)

    mechanics = validate_joint(concept, blueprint)["mechanics"]
    numeric = _numeric(concept, mechanics)
    numeric = numeric.model_copy(
        update={
            "values": {
                **numeric.values,
                "mechanic_record_cap": Decimal("2"),
                "resource_frost_momentum_cap": Decimal("60"),
            }
        }
    )
    provider = _fake(
        plan,
        _group_response(concept, blueprint, "basic_attack", "passive", "e", "q", "support"),
    )
    with _isolated(
        tmp_path,
        concept,
        provider,
        numeric=numeric,
        scenario=_control_scenario(),
        use_http=True,
    ) as (client, payload, _):
        run = _start(client, payload)

    assert run["decomposition_result"] == "EXECUTABLE_PASS", run["decomposition_audit"][-1]
    assert _event(run, "B3", "PASSED")["verification"]["status"] == "MECHANISM_VERIFIED"
    assert len(provider.requests) == run["provider_transport_budget"]["used"] == 2


def test_stage_a_resource_alias_cannot_move_the_frozen_echo_resource_to_r():
    concept, _ = _fixture()
    authored = _authored_control_v2(concept)
    authored["roles"]["r"] = {
        "role_in_loop": "utility",
        "duty": "尝试重置回响节奏。",
        "cost": None,
        "modes": [],
        "constraints": [],
    }
    authored["effects"][1]["slot"] = "r"

    mapping = map_intent(
        concept,
        CombatSkillKitMechanismIntentV2.model_validate(authored),
        frozen_bindings=_stage_a_intent_bindings(concept),
    )

    assert mapping["status"] == "NEEDS_DECISION"
    assert mapping["b1_plan"] is None
    assert "RESOURCE_OWNER_CONFLICT" in {item["code"] for item in mapping["questions"]}
    assert not any(
        event["slot"] == "r" and event.get("reference", {}).get("namespace") == "resource"
        for event in mapping["draft_mapping"]["events"]
    )


def test_omitted_v1_resource_ref_is_not_guessed_when_stage_a_permission_is_ambiguous():
    concept, _ = _fixture()
    extra_resource = concept.resources[0].model_copy(
        update={"resource_id": "second_frost_momentum"}
    )
    concept = concept.model_copy(update={"resources": [*concept.resources, extra_resource]})
    authored = _authored_control()
    for effect in authored["effects"]:
        if effect["effect"] in {"gain", "spend"}:
            effect["on"] = None

    mapping = map_intent(concept, MechanismIntent.model_validate(authored))

    assert mapping["status"] == "NEEDS_DECISION"
    assert mapping["b1_plan"] is None
    assert "RESOURCE_REFERENCE_AMBIGUOUS" in {item["code"] for item in mapping["questions"]}
    assert mapping["resource_binding_provenance"] == []


def test_output_event_ids_do_not_depend_on_model_list_order():
    concept, _ = _fixture()
    authored = _authored_control()
    first = map_intent(concept, MechanismIntent.model_validate(authored))
    authored["effects"].reverse()
    second = map_intent(concept, MechanismIntent.model_validate(authored))
    assert first["status"] == second["status"] == "READY_FOR_B2"
    assert {e["event_id"]: e for e in first["b1_plan"]["events"]} == {
        e["event_id"]: e for e in second["b1_plan"]["events"]
    }


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("ambiguous_gain", "MOMENT_UNRESOLVED"),
        ("same_hit", "SAME_TRIGGER_STATE_ORDER_UNRESOLVED"),
        ("expires_at_use", "USE_AT_EXPIRY_UNRESOLVED"),
        ("invalid_support", "SUPPORT_SWITCH_EFFECT_UNRESOLVED"),
        ("gap_on_supported_moment", "GAP_CLAIM_REQUIRES_UNMAPPED_SEMANTIC_MOMENT"),
    ],
)
def test_partial_intent_never_guesses_a_deployable_plan(fault, code):
    concept, _ = _fixture()
    authored = _authored_control()
    if fault == "ambiguous_gain":
        authored["effects"][1]["alternate_moments"] = ["cast"]
    elif fault == "same_hit":
        authored["effects"].append(
            _effect("e", "consume", "own_impact", "同一击立即读取", "frost_line")
        )
    elif fault == "expires_at_use":
        authored["states"][0].update(lifetime="event_bound", ends_when="own_impact")
    elif fault == "gap_on_supported_moment":
        authored["effects"][1]["gap"] = "该伤害没有可执行映射"
    else:
        authored["effects"][-1]["when"] = "cast"
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["b1_plan"] is None
    assert code in {issue["code"] for issue in result["questions"]}
    if fault == "ambiguous_gain":
        assert not any(
            event["slot"] == "e" and event["kind"] == "resource_gain"
            for event in result["draft_mapping"]["events"]
        )


def _with_declared_window_path(concept, intent, effects):
    """Use the existing semantic selectors to declare a complete window."""
    decision = PlayerDecisionIR(
        decision_point="决定是否兑现霜线窗口",
        alternatives=[
            {"action": "兑现霜线", "opportunity_cost": "用掉当前标记", "consequence": "结算一次"},
            {"action": "继续积蓄", "opportunity_cost": "暂不结算", "consequence": "保留后续机会"},
        ],
        failure_case="错过有效窗口时无法兑现。",
    )
    intent["choices"] = [
        {
            "action": choice.action,
            "condition": choice.action,
            "benefit": choice.consequence,
            "risk": {"kind": "other", "consequence": choice.opportunity_cost},
            "steps": [
                {key: effect[key] for key in ("slot", "effect", "when", "on")} for effect in path
            ],
            "window": "frost_line" if index == 0 else None,
        }
        for index, (choice, path) in enumerate(
            zip(decision.alternatives, (effects, intent["effects"][:1]))
        )
    ]
    return concept.model_copy(update={"player_decision": decision})


@pytest.mark.parametrize(
    ("case", "rule"),
    [
        ("expiry_before_creation", "STATE_EXPIRY_BEFORE_CREATION"),
        ("consume_after_expiry", "STATE_USED_AFTER_EXPIRY"),
        ("read_after_expiry", "STATE_USED_AFTER_EXPIRY"),
        ("same_hit_expiry", "USE_AT_EXPIRY_UNRESOLVED"),
        ("unrelated_switch", "STATE_EXPIRY_ORDER_UNRESOLVED"),
        ("other_target_expiry", "STATE_EXPIRY_ORDER_UNRESOLVED"),
        ("within_window", None),
        ("same_cast_own_hit_before_next_cast", None),
        ("implicit_cast_of_another_skill", "STATE_EXPIRY_ORDER_UNRESOLVED"),
        ("declared_use_before_creation", "STATE_USED_BEFORE_CREATION"),
    ],
)
def test_event_bound_state_order_requires_evidence(case, rule):
    concept, _ = _fixture()
    authored = _authored_control()
    state = authored["states"][0]
    state.update(lifetime="event_bound", ends_when="switch_in")
    creator, use, switch = (authored["effects"][index] for index in (2, 6, 7))
    creator["recipient"] = use["recipient"] = "self"
    if case == "expiry_before_creation":
        path = [switch, creator, use]
    elif case in {"consume_after_expiry", "read_after_expiry"}:
        if case == "read_after_expiry":
            use["effect"] = "strike"
        path = [creator, switch, use]
    elif case == "same_hit_expiry":
        state["ends_when"] = "own_impact"
        creator["when"] = "cast"
        path = [creator, use]
    elif case == "declared_use_before_creation":
        path = [use, creator, switch]
    elif case in {"same_cast_own_hit_before_next_cast", "implicit_cast_of_another_skill"}:
        state["ends_when"] = creator["when"] = "cast"
        if case == "same_cast_own_hit_before_next_cast":
            use["slot"] = "e"
        path = [creator, use, authored["effects"][5]]
    else:
        path = [creator, use]
        if case == "other_target_expiry":
            creator["recipient"] = use["recipient"] = "enemy"
            switch["recipient"] = "team"
        if case in {"within_window", "other_target_expiry"}:
            path.append(switch)
    concept = _with_declared_window_path(concept, authored, path)

    result = map_intent(concept, MechanismIntent.model_validate(authored))
    if rule:
        assert result["status"] == "NEEDS_DECISION"
        assert result["b1_plan"] is None
        assert rule in {item["code"] for item in result["questions"]}
    else:
        assert result["status"] == "READY_FOR_B2", result["questions"]
        plan = result["b1_plan"]
        ids = plan["decision_branches"][0]["event_path"]
        assert plan["event_order"] == sorted(
            [
                {"before_event_id": before, "after_event_id": after}
                for before, after in zip(ids, ids[1:])
            ]
            + [
                {
                    "before_event_id": plan["states"][1]["creator_event_ids"][0],
                    "after_event_id": plan["states"][1]["consumer_event_ids"][0],
                }
            ],
            key=lambda edge: (edge["before_event_id"], edge["after_event_id"]),
        )


@pytest.mark.parametrize("creator_moment", ["cast", "own_impact"])
def test_hermes_cast_expiry_examples_cannot_be_handed_to_b2(creator_moment):
    concept, _ = _fixture()
    authored = _authored_control()
    authored["effects"][2]["when"] = creator_moment
    authored["states"][0].update(lifetime="event_bound", ends_when="cast")
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["status"] == "NEEDS_DECISION"
    assert result["b1_plan"] is None
    assert any(item["code"] == "STATE_EXPIRY_ORDER_UNRESOLVED" for item in result["questions"])
    state = result["draft_mapping"]["states"][0]
    assert {
        "before_event_id": state["creator_event_ids"][0],
        "after_event_id": state["consumer_event_ids"][0],
    } not in result["draft_mapping"]["event_order"]


@pytest.mark.parametrize("lifetime", ["timed", "persistent"])
def test_lifecycles_without_an_event_boundary_still_map(lifetime):
    concept, _ = _fixture()
    authored = _authored_control()
    authored["states"][0]["lifetime"] = lifetime
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["status"] == "READY_FOR_B2", result["questions"]
    assert result["b1_plan"]["states"][0]["lifecycle"] == lifetime


@pytest.mark.parametrize(
    ("case", "field_path"),
    [
        ("missing_r", ("roles", "r")),
        ("null_required_role", ("roles", "support")),
        ("missing_e_cost", ("roles", "e", "cost")),
        ("null_q_cost", ("roles", "q", "cost")),
        ("missing_recipient", ("effects", 0, "recipient")),
        ("null_recipient", ("effects", 0, "recipient")),
        ("long_state_id", ("states", 0, "state_id")),
        ("missing_risk", ("choices", 0, "risk")),
        ("blank_risk", ("choices", 0, "risk", "consequence")),
    ],
)
def test_intent_schema_and_parser_agree_on_required_planning_fields(case, field_path):
    concept, _ = _fixture()
    authored = _authored_control()
    _with_declared_window_path(concept, authored, [authored["effects"][2], authored["effects"][6]])
    Draft202012Validator(MechanismIntent.model_json_schema()).validate(authored)
    if case == "missing_r":
        authored["roles"].pop("r")
    elif case == "null_required_role":
        authored["roles"]["support"] = None
    elif case == "missing_e_cost":
        authored["roles"]["e"].pop("cost")
    elif case == "null_q_cost":
        authored["roles"]["q"]["cost"] = None
    elif case == "missing_recipient":
        authored["effects"][0].pop("recipient")
    elif case == "null_recipient":
        authored["effects"][0]["recipient"] = None
    elif case == "long_state_id":
        authored["states"][0]["state_id"] = "a" * 41
    elif case == "missing_risk":
        authored["choices"][0].pop("risk")
    else:
        authored["choices"][0]["risk"]["consequence"] = " "
    assert not Draft202012Validator(MechanismIntent.model_json_schema()).is_valid(authored)
    with pytest.raises(ValidationError) as error:
        MechanismIntent.model_validate(authored)
    assert any(
        item["loc"][: len(field_path)] == field_path
        for item in error.value.errors(include_input=False)
    )


def test_unknown_risk_is_explicitly_pending():
    concept, _ = _fixture()
    authored = _authored_control()
    concept = _with_declared_window_path(
        concept, authored, [authored["effects"][2], authored["effects"][6]]
    )
    authored["choices"][0]["risk"] = None
    Draft202012Validator(MechanismIntent.model_json_schema()).validate(authored)
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["b1_plan"] is None
    assert any(item["code"] == "CHOICE_PATH_OR_RISK_UNSTATED" for item in result["questions"])


@pytest.mark.parametrize(
    ("slot", "cost", "message"),
    [
        ("q", "FREE", "FREE activation cannot declare an activation Resource spend"),
        ("e", "RESOURCE", "RESOURCE activation requires an activation spend event"),
    ],
)
def test_intent_cost_declarations_still_obey_existing_activation_rules(slot, cost, message):
    concept, _ = _fixture()
    authored = _authored_control()
    authored["roles"][slot]["cost"] = cost
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["b1_plan"] is None
    assert any(
        item["code"] == "EXISTING_B1_REJECTED" and message in item["detail"]
        for item in result["questions"]
    )


@pytest.mark.parametrize("gap", [None, "两个独立弹道需要各自的命中回调。"])
def test_known_gap_preserves_intent_and_exposes_its_source(gap):
    concept, _ = _fixture()
    authored = _authored_control()
    authored["effects"].append(
        _effect("passive", "strike", "split_impact", "两发独立弹道分别命中。", gap=gap)
    )
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["status"] == "READY_FOR_B2_WITH_GAPS", result["questions"]
    (evidence,) = result["runtime_gap_provenance"]
    assert evidence["source"] == ("model_declared" if gap else "runtime_moment")
    assert evidence["effect_path"] == "effects[8]"
    assert evidence["moment"] == "split_impact"
    assert evidence["capability"] == "independent_split_projectiles"
    assert evidence["runtime_basis"]
    event = next(
        event for event in result["b1_plan"]["events"] if event["event_id"] == evidence["event_id"]
    )
    assert event["timing_intent"] is None
    assert event["trigger_text"] == "两发独立弹道分别命中。"
    assert event["runtime_gap_id"] == evidence["gap_id"]


def test_unsupported_ally_impact_is_preserved_as_a_gap_not_a_support_event():
    concept, _ = _fixture()
    authored = _authored_control()
    authored["effects"].append(
        _effect(
            "support",
            "assist",
            "ally_impact",
            "队友命中时尝试引导后续弹道。",
            recipient="partner",
            gap="当前 Runtime 不会由队友命中自动触发支援切入。",
            collaboration="e",
            benefit="等待后让后续投掷覆盖更多敌人。",
        )
    )

    mapping = map_intent(concept, MechanismIntent.model_validate(authored))

    assert mapping["status"] == "READY_FOR_B2_WITH_GAPS", mapping["questions"]
    assert "GAP_CLAIM_REQUIRES_UNMAPPED_SEMANTIC_MOMENT" not in {
        item["code"] for item in mapping["questions"]
    }
    gap_event, = [
        event for event in mapping["draft_mapping"]["events"]
        if event["trigger_text"] == "队友命中时尝试引导后续弹道。"
    ]
    assert gap_event["slot"] == "support"
    assert gap_event["timing_intent"] is None
    assert gap_event["runtime_gap_id"]


def test_spatial_trigger_without_effect_description_needs_decision():
    concept, _ = _fixture()
    authored = _authored_control()
    authored["effects"].append(_effect("passive", "strike", "split_impact", " "))
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["b1_plan"] is None and not result["runtime_gap_provenance"]
    assert any(item["code"] == "GAP_DESIGN_INTENT_UNRESOLVED" for item in result["questions"])


@pytest.mark.parametrize("missing", ["collaboration", "benefit", "blank_benefit", "undefined_slot"])
def test_support_switch_requires_explained_coordination(missing):
    concept, _ = _fixture()
    authored = _authored_control()
    support = authored["effects"][-1]
    if missing == "blank_benefit":
        support["benefit"] = " "
    elif missing == "undefined_slot":
        support["collaboration"] = "r"
    else:
        support.pop(missing)
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["b1_plan"] is None
    assert any(item["code"] == "SUPPORT_COORDINATION_UNRESOLVED" for item in result["questions"])


@pytest.mark.parametrize("case", ["entry", "protection", "control_mark", "resource"])
def test_non_damage_support_coordination_can_be_planned(case):
    concept, _ = _fixture()
    authored = _authored_control()
    support = authored["effects"][-1]
    if case in {"protection", "control_mark"}:
        target = "self" if case == "protection" else "enemy"
        authored["states"].append(
            {
                "state_id": "support_window",
                "name": "协同窗口",
                "purpose": "切入标记",
                "lifetime": "timed",
            }
        )
        support.update(
            effect="open",
            on="support_window",
            recipient=target,
            text="切入时建立协同标记",
            benefit="保护后续 Q 轮转。" if case == "protection" else "为 Q 承接控制目标。",
        )
        authored["effects"].append(
            _effect("q", "clear", "cast", "Q 兑现切入协同", "support_window", recipient=target)
        )
    elif case == "resource":
        (resource,) = concept.resources
        concept = concept.model_copy(
            update={
                "resources": [
                    resource.model_copy(
                        update={"gained_by_slots": [*resource.gained_by_slots, "support"]}
                    )
                ],
            }
        )
        support.update(
            effect="gain",
            on=resource.resource_id,
            recipient="self",
            benefit="给 Q 的后续出手补充储备。",
        )
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["status"] == "READY_FOR_B2", result["questions"]
    plan = result["b1_plan"]
    (relation,) = plan["support_relations"]
    assert relation["related_skill_slot"] == "q"
    event = next(event for event in plan["events"] if event["event_id"] == relation["event_id"])
    assert event["timing_intent"] == "support_entry"
    assert event["kind"] in {"team_followup", "state_apply", "resource_gain"}


def test_q_axis_requires_a_real_gate_and_compiles_stable_prerequisite_edges():
    concept, _ = _fixture()
    authored = _authored_control()
    authored["roles"]["q"]["modes"] = [{"name": "霜线排轴", "condition": "已有标记目标"}]
    authored["states"].append(
        {
            "state_id": "axis_qualification",
            "name": "资格",
            "purpose": "已启动排轴",
            "lifetime": "timed",
        }
    )
    authored["effects"].extend(
        [
            _effect(
                "q", "open", "cast", "标记目标已有资格", "axis_qualification", marked_target=True
            ),
            _effect("q", "strike", "first_beat", "第一拍奖励", mode="霜线排轴"),
            _effect("q", "strike", "second_beat", "第二拍奖励", mode="霜线排轴"),
        ]
    )
    lowered = map_intent(concept, MechanismIntent.model_validate(authored))
    assert lowered["status"] == "READY_FOR_B2", lowered["questions"]
    rows = lowered["b1_plan"]
    q_events = {event["trigger_text"]: event for event in rows["events"] if event["slot"] == "q"}
    first = q_events["第一拍奖励"]
    second = q_events["第二拍奖励"]
    assert (
        first["mode_numeric_fields"]
        == second["mode_numeric_fields"]
        == [
            "axis_duration_seconds",
            "maximum_gap_after_first_beat_seconds",
        ]
    )
    assert {
        "before_event_id": first["event_id"],
        "after_event_id": second["event_id"],
    } in rows["event_order"]
    authored["effects"][-3]["marked_target"] = False
    blocked = map_intent(concept, MechanismIntent.model_validate(authored))
    assert blocked["b1_plan"] is None
    assert "Q_AXIS_LAUNCH_UNRESOLVED" in {issue["code"] for issue in blocked["questions"]}


def _authored_echo_control(concept):
    """A labeled Fake response for the exact Mahiru Stage A input."""
    authored = _authored_control()
    effects = [
        _effect("e", "open", "projectile_turn", "折返点留下回响", "echo_mark"),
        _effect("e", "gain", "echo_opens", "记录刚出现的回响", "echo_count"),
        _effect("e", "consume", "crosses_echo", "后续投掷穿越回响", "echo_mark"),
        _effect("e", "spend", "crosses_echo", "穿越消耗储备", "echo_count"),
        _effect("passive", "strike", "split_impact", "独立弹道命中"),
        _effect(
            "support",
            "assist",
            "switch_in",
            "等协击就位",
            collaboration="e",
            benefit="协击就位可为下一发穿越回响保留更多目标。",
        ),
        _effect("passive", "observe", "cluster_ready", "等待可分裂覆盖的目标聚集"),
    ]
    step_keys = {"slot", "effect", "when", "on"}
    paths = ([0, 1, 2, 3, 4], [0, 1, 5, 6, 2, 3, 4])
    authored.update(
        effects=effects,
        states=[
            {
                "state_id": "echo_mark",
                "name": "回响",
                "purpose": "保持短时可消耗窗口",
                "lifetime": "timed",
            }
        ],
        choices=[
            {
                "action": choice.action,
                "benefit": choice.consequence,
                "condition": choice.action + "。",
                "window": "echo_mark",
                "risk": {
                    "kind": "window_expires" if index else "forgo_later_opportunity",
                    "consequence": "若等到回响失效就无法分裂。"
                    if index
                    else choice.opportunity_cost,
                },
                "steps": [
                    {k: v for k, v in effects[i].items() if k in step_keys} for i in paths[index]
                ],
            }
            for index, choice in enumerate(concept.player_decision.alternatives)
        ],
        features=[
            {
                "feature": feature,
                "slots": ["e", "passive"],
                "promise": concept.core_mechanic.rule[:120],
            }
            for feature in concept.core_mechanic.mechanic_features
        ],
    )
    return authored


def _authored_echo_control_v2(concept):
    """Use explicit Stage A aliases for the frozen Mahiru positive fixture."""
    bindings = _stage_a_intent_bindings(concept)
    legacy = _authored_echo_control(concept)
    intent = _authored_control_v2(concept, legacy)
    gap_refs = {row["source_path"].rsplit(".", 1)[-1]: row["gap_ref"] for row in bindings["runtime_gaps"]}
    intent["effects"][0]["gap_ref"] = gap_refs["foldback_gap"]
    intent["effects"][4]["gap_ref"] = gap_refs["split_gap"]
    return intent


@pytest.mark.private_canon
def test_authored_echo_window_is_a_separate_design_control_not_a_historical_repair():
    saved = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not saved:
        pytest.skip("Supply the named Stage A backup")
    concept = read_stage_a_reference(Path(saved))["concept"]
    authored = _authored_echo_control(concept)
    result = map_intent(concept, MechanismIntent.model_validate(authored))
    assert result["status"] == "READY_FOR_B2_WITH_GAPS", result["questions"]
    Draft202012Validator(_b1_schema(concept, _plan_event_rules(concept))).validate(
        result["b1_plan"]
    )
    assert all(
        event["timing_intent"] is None
        for event in result["b1_plan"]["events"]
        if event.get("runtime_gap_id")
    )
    assert result["decision_risks"][1]["kind"] == "window_expires"

    v2_intent = CombatSkillKitMechanismIntentV2.model_validate(
        _authored_echo_control_v2(concept)
    )
    v2_result = map_intent(
        concept,
        v2_intent,
        frozen_bindings=_stage_a_intent_bindings(concept),
    )
    assert v2_result["status"] == "READY_FOR_B2_WITH_GAPS", v2_result["questions"]
    assert {row["feature_id"] for row in v2_result["b1_plan"]["feature_constraints"]} == set(
        concept.core_mechanic.mechanic_features
    )
    assert {row["source"] for row in v2_result["runtime_gap_provenance"]} >= {
        "stage_a_frozen_binding",
        "runtime_moment",
    }
    foldback_gap, = [
        item for item in v2_result["runtime_gap_provenance"]
        if item.get("source_ref") == "gap_1"
    ]
    assert foldback_gap["source"] == "stage_a_frozen_binding"
    assert foldback_gap["effect_path"] == "effects[0]"

    missing_synergy_ref = deepcopy(_authored_echo_control_v2(concept))
    for effect in missing_synergy_ref["effects"]:
        effect["team_synergy_refs"] = []
    unresolved_synergy = map_intent(
        concept,
        CombatSkillKitMechanismIntentV2.model_validate(missing_synergy_ref),
        frozen_bindings=_stage_a_intent_bindings(concept),
    )
    assert unresolved_synergy["b1_plan"] is None
    assert "STAGE_A_TEAM_SYNERGY_UNBOUND" in {
        item["code"] for item in unresolved_synergy["questions"]
    }

    missing_effect_ref = deepcopy(_authored_echo_control_v2(concept))
    missing_effect_ref["choices"][0]["steps"][0]["effect_ref"] = "unknown_effect"
    unresolved_choice = map_intent(
        concept,
        CombatSkillKitMechanismIntentV2.model_validate(missing_effect_ref),
        frozen_bindings=_stage_a_intent_bindings(concept),
    )
    assert unresolved_choice["b1_plan"] is None
    assert "CHOICE_EFFECT_REFERENCE_UNRESOLVED" in {
        item["code"] for item in unresolved_choice["questions"]
    }

    shared_split_gap = deepcopy(authored)
    shared_split_gap["effects"].append(
        _effect("q", "strike", "split_impact", "Q 读取独立分裂弹道的结算结果。")
    )
    shared_gap_result = map_intent(concept, MechanismIntent.model_validate(shared_split_gap))
    assert "SEMANTIC_EVENT_NOT_UNIQUE" not in {
        item["code"] for item in shared_gap_result["questions"]
    }
    split_events = [
        event for event in shared_gap_result["draft_mapping"]["events"]
        if event.get("runtime_gap_id")
        and event["runtime_gap_id"].startswith("independent_split_projectile")
    ]
    assert {event["slot"] for event in split_events} >= {"passive", "q"}

    early_switch = deepcopy(authored)
    steps = early_switch["choices"][1]["steps"]
    steps.insert(0, steps.pop(2))
    collapsed_choices = deepcopy(authored)
    collapsed_choices["choices"][0]["steps"] = collapsed_choices["choices"][1]["steps"]
    no_expiry_risk = deepcopy(authored)
    no_expiry_risk["choices"][1]["risk"]["kind"] = "other"
    reads_after_spend = deepcopy(authored)
    reads_after_spend["effects"][4]["on"] = "echo_mark"
    for choice in reads_after_spend["choices"]:
        choice["steps"][-1]["on"] = "echo_mark"
    for invalid_intent, expected in (
        (early_switch, "WAIT_NOT_INSIDE_ECHO_WINDOW"),
        (collapsed_choices, "IMMEDIATE_PATH_INCLUDES_WAIT"),
        (no_expiry_risk, "ECHO_EXPIRY_RISK_UNSTATED"),
        (reads_after_spend, "STATE_ALREADY_CONSUMED_ON_PATH"),
    ):
        blocked = map_intent(concept, MechanismIntent.model_validate(invalid_intent))
        assert blocked["b1_plan"] is None
        assert expected in {issue["code"] for issue in blocked["questions"]}


@pytest.mark.private_canon
def test_readonly_replay_keeps_manual_labels_and_blocks_both_original_designs():
    keys = [
        "V6_STAGE_B_REFERENCE_SNAPSHOT",
        "V6_STAGE_B_INTENT_FIRST_ARTIFACT",
        "V6_STAGE_B_INTENT_SECOND_ARTIFACT",
    ]
    files = [os.environ.get(key) for key in keys]
    if any(not file for file in files):
        pytest.skip("Supply the named Stage A backup and both isolated DPAPI artifacts")
    snapshot, first, second = map(Path, files)
    concept = read_stage_a_reference(snapshot)["concept"]
    result = replay(concept, first, second)
    assert result["provider_requests"] == 0
    first_report, second_report = result["runs"]
    assert first_report["prior_reported_issue_count"] == 13
    assert second_report["prior_reported_issue_count"] == 1
    assert first_report["observed_graph"]["wire_rejected_event_indices"] == list(range(13))
    assert second_report["observed_graph"]["wire_rejected_event_indices"] == [1, 4]
    assert [len(report["mapping"]["missing_capabilities"]) for report in result["runs"]] == [4, 5]
    for report in (first_report, second_report):
        result = report["mapping"]
        assert result["b1_plan"] is None
        assert report["new_invalid_mapped_event_count"] == 0
        assert len(report["manual_annotations"]) == 13
        draft = result["draft_mapping"]
        assert {"delayed_foldback", "independent_split_projectile"} <= {
            row["gap_id"] for row in draft["runtime_gaps"]
        }
        by_id = {event["event_id"]: event for event in draft["events"]}
        for gap in draft["runtime_gaps"]:
            assert by_id[gap["event_id"]]["runtime_gap_id"] == gap["gap_id"]
            assert by_id[gap["event_id"]]["timing_intent"] is None
        for edge in draft["event_order"]:
            assert edge["before_event_id"] in by_id
            assert edge["after_event_id"] in by_id
    assert [issue["code"] for issue in first_report["mapping"]["questions"]].count(
        "RESOURCE_OWNER_CONFLICT"
    ) == 2
    assert {"WAIT_NOT_INSIDE_ECHO_WINDOW", "CHOICE_USES_DIFFERENT_WINDOW", "MOMENT_UNRESOLVED"} <= {
        issue["code"] for issue in second_report["mapping"]["questions"]
    }
    assert "GAP_CLAIM_REQUIRES_UNMAPPED_SEMANTIC_MOMENT" in {
        issue["code"] for issue in second_report["mapping"]["questions"]
    }


@pytest.mark.private_canon
def test_saved_mechanism_intent_binds_a_unique_stage_a_resource_without_rewriting_artifact():
    snapshot_path = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    artifact_path = os.environ.get("V6_STAGE_B_MECHANISM_INTENT_FAILURE_ARTIFACT")
    if not snapshot_path or not artifact_path:
        pytest.skip("Supply the named Stage A backup and the saved mechanism-intent Artifact")

    snapshot = Path(snapshot_path)
    artifact_file = Path(artifact_path)
    run_id = "b1a94216edd74f8b81b329374e78fba7"
    artifact_store = StageResponseArtifactStore(
        artifact_file.parent,
        WindowsDPAPISecretProtector(),
    )
    saved = artifact_store.load(artifact_file.stem, expected_run_id=run_id)
    raw_response = saved["raw_response"]
    response_document = json.loads(raw_response)
    intent = MechanismIntent.model_validate(response_document)
    concept = read_stage_a_reference(snapshot)["concept"]

    mapping = map_intent(concept, intent)
    echo_count, = [
        row for row in mapping["draft_mapping"]["resource_paths"]
        if row["resource_id"] == "echo_count"
    ]

    # Stage A uniquely authorizes E for this resource. The mapper may bind an
    # omitted reference from that frozen permission, while preserving the
    # original response and leaving its incorrect State/timing claims unresolved.
    assert len(echo_count["producer_event_ids"]) == 1
    assert len(echo_count["consumer_event_ids"]) == 1
    assert mapping["status"] == "NEEDS_DECISION"
    assert mapping["b1_plan"] is None
    assert "ECHO_CAUSAL_CHAIN_INCOMPLETE" in {
        item["code"] for item in mapping["questions"]
    }
    assert "REFERENCE_NAMESPACE_MISMATCH" in {
        item["code"] for item in mapping["questions"]
    }
    assert mapping["resource_binding_provenance"] == [
        {
            "field_path": "effects[0].on",
            "namespace": "resource",
            "reference_id": "echo_count",
            "source": "unique_stage_a_permission",
            "authorized_slots": ["e"],
        },
        {
            "field_path": "effects[1].on",
            "namespace": "resource",
            "reference_id": "echo_count",
            "source": "unique_stage_a_permission",
            "authorized_slots": ["e"],
        },
    ]
    issue_counts = Counter(item["code"] for item in mapping["questions"])
    assert len(mapping["questions"]) == 20
    assert issue_counts["RESOURCE_OWNER_CONFLICT"] == 1
    assert issue_counts["REFERENCE_NAMESPACE_MISMATCH"] == 3
    assert "RESOURCE_GAIN_UNRESOLVED" not in issue_counts
    assert "RESOURCE_SPEND_UNRESOLVED" not in issue_counts
    assert "SEMANTIC_EVENT_NOT_UNIQUE" not in issue_counts
    assert "GAP_CLAIM_REQUIRES_UNMAPPED_SEMANTIC_MOMENT" not in issue_counts
    assert issue_counts["STAGE_A_FEATURES_UNALIGNED"] == 1
    assert issue_counts["STATE_REQUIRED"] == 2
    assert mapping["gap_event_count"] == 7
    assert artifact_store.load(artifact_file.stem, expected_run_id=run_id)["raw_response"] == raw_response


@pytest.mark.private_canon
def test_live_v2_artifact_diagnosis_keeps_independent_findings_when_one_effect_fails():
    from scripts.prototype_combat_stage_b_intent import diagnose_v2_artifact

    snapshot_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    artifact_value = os.environ.get("V6_STAGE_B_V2_FAILURE_ARTIFACT")
    run_id = "23a31aabf872471cb4a88ba63433f3dc"
    if not snapshot_value or not artifact_value:
        pytest.skip("Supply the read-only Stage A snapshot and the saved V2 DPAPI Artifact")

    snapshot = Path(snapshot_value)
    artifact_file = Path(artifact_value)
    snapshot_before = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    artifact_before = hashlib.sha256(artifact_file.read_bytes()).hexdigest()

    report = diagnose_v2_artifact(snapshot, artifact_file, run_id)

    assert report["diagnostic_only"] is True
    assert report["formal_validation"] == "SCHEMA_INVALID"
    assert report["json_schema_valid"] is True
    assert report["pydantic_valid"] is False
    assert report["mapping_status"] == "NOT_RUN_SCHEMA_INVALID"
    assert report["b2_handoff_eligible"] is False
    assert report["source_identity"]["stage_a_sha256"] == (
        "d4268188d4a5b41c8a3269a1113ffb44d37bba87f83229b77825c23ddbcf2b3e"
    )
    assert report["artifact"]["status"] == "AVAILABLE"
    assert report["artifact"]["status_source"] == "stage_response_artifact_store"
    assert report["artifact"]["response_contract"] == "combat_skillkit_mechanism_intent_v2"
    assert report["original_document"]["effects"][3]["resource_ref"] == "resource_1"
    assert report["original_document"]["effects"][3]["state_ref"] == "echo_window"
    assert report["valid_components"]["effects"] == [0, 1, 2, 4, 5, 6, 7, 8]
    assert report["mapping"] is None
    assert report["b2_handoff_eligible"] is False
    frozen_choices = _stage_a_intent_bindings(report["stage_a_concept"])["choices"]
    assert [
        (choice["choice_ref"], choice["opportunity_cost_ref"])
        for choice in report["original_document"]["choices"]
    ] == [
        (choice["choice_ref"], choice["opportunity_cost_ref"])
        for choice in frozen_choices
    ]

    issues = report["issues"]
    assert any(
        item["code"] == "EFFECT_REFERENCE_NAMESPACE_CONFLICT"
        and item["field_path"] == "effects[3]"
        for item in issues
    )
    assert any(item["code"] == "RESOURCE_SPEND_SEMANTICS_UNVERIFIED" for item in issues)
    assert any(item["code"] == "CHOICE_WINDOW_CREATOR_NOT_IN_PATH" for item in issues)
    assert any(item["code"] == "REACTION_PREREQUISITES_UNRESOLVED" for item in issues)
    assert any(item["code"] == "SUPPORT_COORDINATION_UNRESOLVED" for item in issues)
    assert any(item["code"] == "MOMENT_UNRESOLVED" for item in issues)
    assert any(item["status"] == "UNVERIFIED" for item in issues)
    assert len(issues) == 13
    assert len(report["root_cause_groups"]) == 9
    assert report["root_cause_groups"]
    spend_item = next(
        item
        for item in report["revision_items"]
        if "RESOURCE_AND_STATE_CONSUMPTION_NOT_SEPARATED" in item["issue_codes"]
    )
    assert spend_item["original_values"]["effects[3]"]["effect_ref"] == "e_wait_split"
    assert "/effects/3/resource_ref" in spend_item["suggested_change_scope"]
    assert "新增独立 effect" in spend_item["required_design_information"]
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == snapshot_before
    assert hashlib.sha256(artifact_file.read_bytes()).hexdigest() == artifact_before


@pytest.mark.private_canon
def test_v2_diagnose_cli_is_read_only_and_labels_its_report_as_diagnostic(capsys):
    from scripts.prototype_combat_stage_b_intent import main

    snapshot_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    artifact_value = os.environ.get("V6_STAGE_B_V2_FAILURE_ARTIFACT")
    run_id = "23a31aabf872471cb4a88ba63433f3dc"
    if not snapshot_value or not artifact_value:
        pytest.skip("Supply the read-only Stage A snapshot and the saved V2 DPAPI Artifact")
    snapshot = Path(snapshot_value)
    artifact = Path(artifact_value)
    before = (
        hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        hashlib.sha256(artifact.read_bytes()).hexdigest(),
    )

    result_code = main(
        [
            "diagnose",
            "--snapshot",
            str(snapshot),
            "--artifact",
            str(artifact),
            "--run-id",
            run_id,
        ]
    )
    output = json.loads(capsys.readouterr().out)
    after = (
        hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        hashlib.sha256(artifact.read_bytes()).hexdigest(),
    )

    assert result_code == 0
    assert output["diagnostic_only"] is True
    assert output["b2_handoff_eligible"] is False
    assert output["mapping_status"] == "NOT_RUN_SCHEMA_INVALID"
    assert before == after


@pytest.mark.private_canon
def test_actual_v2_local_revision_clears_only_the_human_authorized_field_and_stays_pending():
    from scripts.prototype_combat_stage_b_intent import (
        apply_manual_v2_revision,
        diagnose_v2_artifact,
    )

    snapshot_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    artifact_value = os.environ.get("V6_STAGE_B_V2_FAILURE_ARTIFACT")
    run_id = "23a31aabf872471cb4a88ba63433f3dc"
    if not snapshot_value or not artifact_value:
        pytest.skip("Supply the read-only Stage A snapshot and the saved V2 DPAPI Artifact")

    report = diagnose_v2_artifact(Path(snapshot_value), Path(artifact_value), run_id)
    revision = {
        "schema_version": "combat_skillkit_mechanism_intent_local_revision_v1",
        **report["source_identity"],
        "operations": [
            {
                "op": "replace",
                "path": "/effects/3/resource_ref",
                "expected": "resource_1",
                "value": None,
            }
        ],
    }
    candidate = apply_manual_v2_revision(
        report["stage_a_concept"],
        report["original_document"],
        revision,
        approved_paths=["/effects/3/resource_ref"],
        human_confirmed=True,
        expected_source_identity=report["source_identity"],
    )

    assert candidate["schema_valid"] is True
    assert candidate["mapping"]["status"] == "NEEDS_DECISION"
    assert candidate["b2_handoff_eligible"] is False
    assert candidate["revised_document"]["effects"][3]["resource_ref"] is None
    assert report["original_document"]["effects"][3]["resource_ref"] == "resource_1"
    assert candidate["revised_document"]["roles"] == report["original_document"]["roles"]
    assert candidate["revised_document"]["feature_bindings"] == report["original_document"]["feature_bindings"]
    assert [
        (choice["choice_ref"], choice["opportunity_cost_ref"])
        for choice in candidate["revised_document"]["choices"]
    ] == [
        (choice["choice_ref"], choice["opportunity_cost_ref"])
        for choice in report["original_document"]["choices"]
    ]
    assert candidate["revised_document"]["effects"][1]["gap_ref"] == "gap_1"
    assert candidate["revised_document"]["effects"][4]["gap_ref"] == "gap_2"
    assert candidate["revised_document"]["choices"][0]["steps"] != candidate[
        "revised_document"
    ]["choices"][1]["steps"]
    assert "RESOURCE_SPEND_UNRESOLVED" in {
        issue["code"] for issue in candidate["mapping"]["questions"]
    }


def test_local_revision_rejects_missing_confirmation_stale_fingerprint_and_scope_expansion():
    from scripts.prototype_combat_stage_b_intent import (
        LocalIntentRevisionConflict,
        apply_manual_v2_revision,
    )

    concept, _ = _fixture()
    original = _authored_control_v2(concept)
    from web.services.combat_designer import _content_sha256

    response_sha256 = hashlib.sha256(
        json.dumps(original, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    source_identity = {
        "source_run_id": "offline-run",
        "source_stage_a_run_id": "offline-stage-a",
        "stage_a_sha256": _content_sha256(concept.model_dump(mode="json")),
        "response_sha256": response_sha256,
        "artifact_sha256": "encrypted-artifact-fingerprint",
    }
    revision = {
        "schema_version": "combat_skillkit_mechanism_intent_local_revision_v1",
        **source_identity,
        "operations": [
            {
                "op": "replace",
                "path": "/effects/2/text",
                "expected": original["effects"][2]["text"],
                "value": "补充已确认的状态消费说明。",
            }
        ],
    }

    with pytest.raises(LocalIntentRevisionConflict, match="human confirmation"):
        apply_manual_v2_revision(
            concept,
            original,
            revision,
            approved_paths=["/effects/2/text"],
            human_confirmed=False,
            expected_source_identity=source_identity,
        )

    stale = {**revision, "source_response_sha256": "stale"}
    with pytest.raises(LocalIntentRevisionConflict, match="fingerprint"):
        apply_manual_v2_revision(
            concept,
            original,
            stale,
            approved_paths=["/effects/2/text"],
            human_confirmed=True,
            expected_source_identity=source_identity,
        )

    with pytest.raises(LocalIntentRevisionConflict, match="not approved"):
        apply_manual_v2_revision(
            concept,
            original,
            revision,
            approved_paths=["/effects/3/resource_ref"],
            human_confirmed=True,
            expected_source_identity=source_identity,
        )

    protected = {
        **revision,
        "operations": [
            {
                "op": "replace",
                "path": "/roles/e/duty",
                "expected": original["roles"]["e"]["duty"],
                "value": "替换已冻结的技能职责。",
            }
        ],
    }
    with pytest.raises(LocalIntentRevisionConflict, match="frozen"):
        apply_manual_v2_revision(
            concept,
            original,
            protected,
            approved_paths=["/roles/e/duty"],
            human_confirmed=True,
            expected_source_identity=source_identity,
        )
    for path, value in (
        ("/feature_bindings/0/promise", original["feature_bindings"][0]["promise"]),
        ("/choices/0/opportunity_cost_ref", "opportunity_cost_1"),
    ):
        frozen_revision = {
            **revision,
            "operations": [
                {
                    "op": "replace",
                    "path": path,
                    "expected": value,
                    "value": "试图替换 Stage A 已冻结内容。",
                }
            ],
        }
        with pytest.raises(LocalIntentRevisionConflict, match="frozen"):
            apply_manual_v2_revision(
                concept,
                original,
                frozen_revision,
                approved_paths=[path],
                human_confirmed=True,
                expected_source_identity=source_identity,
            )


@pytest.mark.private_canon
def test_local_revision_can_explicitly_keep_state_consume_and_resource_spend_separate():
    from scripts.prototype_combat_stage_b_intent import (
        apply_manual_v2_revision,
        diagnose_v2_intent_document,
    )

    snapshot_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not snapshot_value:
        pytest.skip("Supply the exact read-only Stage A snapshot")
    source = read_stage_a_reference(Path(snapshot_value))
    concept = source["concept"]
    original = _authored_echo_control_v2(concept)
    resource_ref = _stage_a_intent_bindings(concept)["resources"][0]["resource_ref"]
    original["effects"][2]["resource_ref"] = resource_ref
    raw = json.dumps(original, ensure_ascii=False, separators=(",", ":"))
    identity = {
        "source_run_id": "offline-complex-control",
        "source_stage_a_run_id": "5ae0631ffc464872b234e7c48da03d2c",
        "stage_a_sha256": source["stage_a_sha256"],
        "response_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "artifact_sha256": hashlib.sha256(b"offline-control-artifact").hexdigest(),
    }
    diagnosis = diagnose_v2_intent_document(concept, original, source_identity=identity)
    revision = {
        "schema_version": "combat_skillkit_mechanism_intent_local_revision_v1",
        **identity,
        "operations": [
            {
                "op": "replace",
                "path": "/effects/2/resource_ref",
                "expected": resource_ref,
                "value": None,
            }
        ],
    }

    result = apply_manual_v2_revision(
        concept,
        original,
        revision,
        approved_paths=["/effects/2/resource_ref"],
        human_confirmed=True,
        expected_source_identity=identity,
    )

    assert diagnosis["formal_validation"] == "SCHEMA_INVALID"
    assert result["schema_valid"] is True
    assert result["mapping"]["status"] == "READY_FOR_B2_WITH_GAPS"
    assert result["b2_handoff_eligible"] is True
    assert original["effects"][2]["resource_ref"] == resource_ref
    assert [
        item["effect"] for item in result["revised_document"]["effects"][1:4]
    ] == ["gain", "consume", "spend"]


@pytest.mark.private_canon
def test_manual_revision_can_add_a_separate_resource_spend_without_auto_splitting():
    from scripts.prototype_combat_stage_b_intent import (
        apply_manual_v2_revision,
        diagnose_v2_intent_document,
    )

    snapshot_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not snapshot_value:
        pytest.skip("Supply the exact read-only Stage A snapshot")
    source = read_stage_a_reference(Path(snapshot_value))
    concept = source["concept"]
    clean_control = _authored_echo_control_v2(concept)
    resource_ref = _stage_a_intent_bindings(concept)["resources"][0]["resource_ref"]
    spend = deepcopy(next(row for row in clean_control["effects"] if row["effect"] == "spend"))

    # Negative control models one unsupported composite action. The repair below
    # is an explicit human patch that restores a distinct Resource event and paths.
    broken = deepcopy(clean_control)
    broken["effects"] = [row for row in broken["effects"] if row["effect"] != "spend"]
    consume = next(row for row in broken["effects"] if row["effect"] == "consume")
    consume["resource_ref"] = resource_ref
    for choice in broken["choices"]:
        choice["steps"] = [
            step for step in choice["steps"] if step["effect_ref"] != spend["effect_ref"]
        ]
    broken_before = deepcopy(broken)
    raw = json.dumps(broken, ensure_ascii=False, separators=(",", ":"))
    identity = {
        "source_run_id": "offline-explicit-split-control",
        "source_stage_a_run_id": source["run_id"],
        "stage_a_sha256": source["stage_a_sha256"],
        "response_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "artifact_sha256": hashlib.sha256(b"offline-explicit-split-control").hexdigest(),
    }
    diagnosis = diagnose_v2_intent_document(concept, broken, source_identity=identity)
    consume_index = next(
        index for index, row in enumerate(broken["effects"]) if row["effect"] == "consume"
    )
    operations = [
        {
            "op": "replace",
            "path": f"/effects/{consume_index}/resource_ref",
            "expected": resource_ref,
            "value": None,
        },
        {"op": "add", "path": "/effects/-", "expected": None, "value": spend},
    ]
    for index, choice in enumerate(clean_control["choices"]):
        operations.append(
            {
                "op": "replace",
                "path": f"/choices/{index}/steps",
                "expected": broken["choices"][index]["steps"],
                "value": choice["steps"],
            }
        )
    revision = {
        "schema_version": "combat_skillkit_mechanism_intent_local_revision_v1",
        **identity,
        "operations": operations,
    }

    result = apply_manual_v2_revision(
        concept,
        broken,
        revision,
        approved_paths=[operation["path"] for operation in operations],
        human_confirmed=True,
        expected_source_identity=identity,
    )

    assert diagnosis["formal_validation"] == "SCHEMA_INVALID"
    assert diagnosis["mapping"] is None
    assert result["schema_valid"] is True
    assert result["mapping_status"] == "READY_FOR_B2_WITH_GAPS"
    assert result["b2_handoff_eligible"] is True
    assert next(row for row in result["revised_document"]["effects"] if row["effect"] == "consume")[
        "resource_ref"
    ] is None
    assert next(row for row in result["revised_document"]["effects"] if row["effect"] == "spend")[
        "resource_ref"
    ] == resource_ref
    assert broken == broken_before
    assert all(
        choice["opportunity_cost_ref"] == source_choice["opportunity_cost_ref"]
        for choice, source_choice in zip(
            result["revised_document"]["choices"],
            _stage_a_intent_bindings(concept)["choices"],
            strict=True,
        )
    )
