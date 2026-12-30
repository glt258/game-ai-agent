"""Exercise the isolated API with the real worker/ledger and a Fake transport."""

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import time
from contextlib import closing, contextmanager
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import uvicorn
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError
from synthetic_combat_world import build_synthetic_combat_world
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    FakeProvider,
    TestArtifactProtector,
    _create_v6_input_draft,
    _service,
)
from test_combat_skillkit_compact_generation import _base_kit, _numeric
from test_combat_stage_b_decomposition_prototype import _fixture

import scripts.stage_b_decomposition_api as decomposition_api
from agents.openai_provider import OpenAIChatClient
from agents.provider_profiles import (
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
    ProviderRoute,
    resolve_provider_profile,
)
from agents.provider_protocol import ProviderClientError
from character_intelligence.combat_skillkit_creative_ir import CombatSkillKitConceptIRV2
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
)
from persistence import PersistenceUnitOfWork
from scripts.prototype_combat_stage_b import STAGE_A_RUN, validate_joint
from scripts.stage_b_decomposition_api import (
    B1_EXPERIMENT_PATH,
    RUNS_PATH,
    create_isolated_app,
    make_b1_live_provider_resolver,
    read_stage_a_reference,
)
from web.app import create_app
from web.services.combat_designer import _content_sha256
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.llm_provider_settings import (
    ResolvedLiveProviderConfiguration,
    WindowsDPAPISecretProtector,
)
from web.services.stage_response_artifacts import StageResponseArtifactStore


@pytest.fixture(autouse=True)
def offline_process(monkeypatch):
    for key in (
        "GAME_AI_AGENT_DB_WATERMARK_PATH",
        "GAME_AI_AGENT_DB_FILE_IDENTITY",
        "GAME_AI_AGENT_DB_BACKUP_DIRECTORY",
    ):
        monkeypatch.delenv(key, raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Isolated tests must not construct a network Provider client")

    monkeypatch.setattr(OpenAIChatClient, "__init__", forbidden)


def _input(service, concept):
    draft = _create_v6_input_draft(service)
    request = {
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
        "authoring_draft_id": draft.draft_id,
        "authoring_draft_revision": draft.revision,
    }
    prepared = service._prepare_staged_generation(request)
    run_id = uuid4().hex
    with PersistenceUnitOfWork(service.database_path) as unit:
        store = unit.combat_skillkit_generation_runs
        record = store.create(
            run_id,
            character_id=CHARACTER_ID,
            brief=BRIEF,
            source_fingerprint=prepared["source_fingerprint"],
            character_context=prepared["character_context"],
            base_kit=prepared["current_kit"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all", "product_workbench_vnext"],
            pipeline_version=6,
        )
        source = store.update(
            run_id,
            expected_revision=record.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status={
                **record.stage_status,
                "core_concept": "SUCCEEDED",
                "skill_mechanics": "FAILED",
            },
            core_proposal=concept.model_dump(mode="json"),
            audits=[],
        )
    return {**request, "reuse_core_from_run_id": run_id}, source


@contextmanager
def _loopback_client(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
        server_thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        server_thread.start()
        try:
            deadline = time.monotonic() + 8
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            with httpx.Client(
                base_url=f"http://127.0.0.1:{listener.getsockname()[1]}", trust_env=False
            ) as client:
                yield client
        finally:
            server.should_exit = True
            server_thread.join(timeout=10)
            assert not server_thread.is_alive()


@contextmanager
def _isolated(
    tmp_path,
    concept,
    provider,
    *,
    numeric=None,
    scenario=None,
    use_http=False,
    fixture_identity=None,
):
    world = build_synthetic_combat_world(tmp_path / "world")
    if fixture_identity is not None:
        fixture = world / "characters" / "characters.yaml"
        roster = yaml.safe_load(fixture.read_text(encoding="utf-8"))
        actor = next(item for item in roster["characters"] if item["id"] == CHARACTER_ID)
        actor["combat"].update(
            element=fixture_identity.element, profession_mechanic=fixture_identity.combat_profession
        )
        fixture.write_text(yaml.safe_dump(roster, allow_unicode=True), encoding="utf-8")
    adapter = LocalCombatWorldAdapter(root=world)
    adapter.standard_skill_growth_curve = lambda _character_id=None: _base_kit()[
        "_numeric_growth_curve_snapshot"
    ]
    app = create_isolated_app(
        tmp_path, fake_provider=provider, world_adapter=adapter, numeric=numeric, scenario=scenario
    )
    service = app.state.combat_designer
    payload, source = _input(service, concept)
    with PersistenceUnitOfWork(service.database_path) as unit:
        before = unit.combat_skillkit_drafts.get(payload["authoring_draft_id"])
    transport = _loopback_client(app) if use_http else TestClient(app, client=("127.0.0.1", 49201))
    with transport as client:
        yield client, payload, service
    assert service._load_generation_run(source.run_id) == source
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(payload["authoring_draft_id"]) == before


def _poll(client, path):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        response = client.get(path)
        assert response.status_code == 200, response.text
        run = response.json()
        if run["status"] not in ("QUEUED", "RUNNING"):
            return run
        time.sleep(0.025)
    pytest.fail("isolated worker did not converge")


def _start(client, payload, *, path=RUNS_PATH):
    response = client.post(path, json=payload)
    assert response.status_code == 202, response.text
    return _poll(client, path + "/" + response.json()["run_id"])


def _start_b1_experiment(client, payload):
    response = client.post(B1_EXPERIMENT_PATH, json=payload)
    assert response.status_code == 202, response.text
    return _poll(client, RUNS_PATH + "/" + response.json()["run_id"])


def _fake(*documents):
    return FakeProvider([(json.dumps(doc, ensure_ascii=False), "stop") for doc in documents])


def _write_stage_a_snapshot(directory, concept):
    backup_directory = directory / "backups"
    backup_directory.mkdir(parents=True, exist_ok=True)
    snapshot = backup_directory / "studio-isolated-stage-a.sqlite3"
    base_kit = _base_kit()
    base_kit["character_id"] = CHARACTER_ID
    base_kit["display_name"] = "合成真昼"
    source_context = {
        "combat_context": "离线测试中使用的冻结 Stage A 上下文。",
        "_combat_designer_profile_version": "test-profile-v1",
        "_combat_designer_private_profile_document": {"status": "NOT_SNAPSHOTTED"},
    }
    with PersistenceUnitOfWork(snapshot) as unit:
        source = unit.combat_skillkit_generation_runs.create(
            STAGE_A_RUN,
            character_id=CHARACTER_ID,
            source_fingerprint="test-stage-a-fingerprint",
            brief=BRIEF,
            character_context=source_context,
            provider=DEEPSEEK_OFFICIAL_PROVIDER_ID,
            model=DEEPSEEK_OFFICIAL_MODEL_ID,
            scope=["all", "product_workbench_vnext"],
            base_kit=base_kit,
            pipeline_version=6,
        )
        stage_status = dict(source.stage_status)
        stage_status.update(core_concept="SUCCEEDED", skill_mechanics="FAILED")
        unit.combat_skillkit_generation_runs.update(
            STAGE_A_RUN,
            expected_revision=source.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status=stage_status,
            core_proposal=concept.model_dump(mode="json"),
        )
    return snapshot


def _provider_configuration(model_id):
    operation = (
        DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION
        if model_id == DEEPSEEK_V4_PRO_MODEL_ID
        else "skill_generation"
    )
    route = ProviderRoute(
        operation=operation,
        provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
        model_id=model_id,
        profile=resolve_provider_profile(DEEPSEEK_OFFICIAL_PROVIDER_ID, model_id),
    )
    return SimpleNamespace(route=route, api_key="offline-test-secret")


def _group(document, *slots):
    return {"skills": {slot: deepcopy(document["skills"][slot]) for slot in slots}}


def _group_response(concept, document, *slots):
    response = _group(document, *slots)
    response["dynamic_resource_scaling_version"] = document.get(
        "dynamic_resource_scaling_version"
    )
    response["mechanism_notes"] = list(document.get("mechanism_notes", []))
    if concept.core_mechanic.mechanic_features:
        if document.get("mechanic_program") is not None:
            response["mechanic_program"] = deepcopy(document["mechanic_program"])
        else:
            response["mechanic_program"] = {
                "schema_version": "generic_mechanic_proposal_v1",
                "dynamic_resource_scaling_version": None,
                "states": [],
                "parameters": [],
                "rules": [],
                "capability_gaps": [
                    {
                        "gap_id": f"gap_{feature}",
                        "intent": concept.core_mechanic.rule,
                        "missing_primitive": "mechanic_program_not_supplied_by_fixture",
                        "represented_part": "Stage A operation and design intent remain preserved.",
                        "unrepresented_part": f"No executable Generic Mechanic rule is supplied for {feature}.",
                        "affects_numeric_simulation": True,
                        "requires_human_input": True,
                        "recommended_extension": "Resolve this Runtime GAP in a later design review.",
                        "affected_mechanisms": [feature],
                        "feature_id": feature,
                        "rule_id": None,
                        "field_path": None,
                        "evidence": [],
                    }
                    for feature in concept.core_mechanic.mechanic_features
                ],
                "represented_feature_ids": [],
                "feature_bindings": [],
            }
    return response


def _planning_response(concept, document):
    """Project test mechanics into the smaller B1 dependency-plan response."""
    events = []
    gaps = []
    resource_events = {}
    support_relations = []

    skill_roles = {}
    for slot, skill in document["skills"].items():
        status = skill["status"]
        activation_mode = skill.get("activation_cost_mode")
        activation_fields = {
            "COOLDOWN": ["cooldown_seconds"],
            "CHARGES": ["charges"],
        }.get(activation_mode, [])
        mode_constraints = []
        for mode in skill.get("modes", []):
            axis_timings = {
                action.get("timing_intent")
                for action in mode["actions"]
                if action.get("timing_intent") in {"first_axis_beat", "second_axis_beat"}
            }
            axis_fields = []
            if axis_timings:
                axis_fields.append("axis_duration_seconds")
            if "second_axis_beat" in axis_timings:
                axis_fields.append("maximum_gap_after_first_beat_seconds")
            mode_constraints.append(
                {
                    "name": mode["name"],
                    "condition": mode["condition"],
                    "required_numeric_fields": [
                        field for field in mode.get("numeric_fields", []) if field in axis_fields
                    ],
                }
            )
        skill_roles[slot] = {
            "status": status,
            "role_in_loop": skill.get("role_in_loop"),
            "duty": skill.get("trigger", "") if status == "DEFINED" else "",
            "input_type": skill.get("input_type") if status == "DEFINED" else None,
            "activation_cost_mode": activation_mode if status == "DEFINED" else None,
            "activation_numeric_fields": activation_fields if status == "DEFINED" else [],
            "mode_constraints": mode_constraints if status == "DEFINED" else [],
            "constraints": [],
        }

    for slot, skill in document["skills"].items():
        if skill["status"] != "DEFINED":
            continue
        groups = [(None, skill["actions"])]
        groups.extend((mode, mode["actions"]) for mode in skill["modes"])
        for mode, actions in groups:
            for index, action in enumerate(actions):
                reference = (
                    action.get("resource")
                    or action.get("state")
                    or action.get("condition_state")
                )
                is_shared = bool(reference) or action.get("kind") == "team_followup"
                is_support_entry = slot == "support" and action.get("timing_intent") == "support_entry"
                is_q_axis = slot == "q" and action.get("timing_intent") in {
                    "first_axis_beat",
                    "second_axis_beat",
                }
                if not (is_shared or is_support_entry or action.get("runtime_gap") or is_q_axis):
                    continue
                event_id = f"evt_{slot}_{len(events)}"
                gap_id = None
                if action.get("runtime_gap"):
                    gap_id = f"gap_{event_id}"
                    gaps.append(
                        {
                            "gap_id": gap_id,
                            "event_id": event_id,
                            "design_intent": action.get("detail") or action["trigger_text"],
                            "missing_capability": action["runtime_gap"],
                        }
                    )
                event = {
                    "event_id": event_id,
                    "slot": slot,
                    "kind": action["kind"],
                    "timing_intent": action["timing_intent"],
                    "trigger_text": action["trigger_text"],
                    "reference": reference,
                    "target": action["target"],
                    "state_operation": action.get("state_operation"),
                    "mode_name": mode["name"] if mode else None,
                    "mode_condition": mode["condition"] if mode else None,
                    "mode_numeric_fields": (
                        next(
                            (
                                row["required_numeric_fields"]
                                for row in skill_roles[slot]["mode_constraints"]
                                if row["name"] == mode["name"]
                            ),
                            [],
                        )
                        if mode
                        else []
                    ),
                    "runtime_gap_id": gap_id,
                }
                events.append(event)
                if reference is not None and reference["namespace"] == "resource":
                    entry = resource_events.setdefault(reference["id"], {"gain": [], "spend": []})
                    direction = "gain" if action["kind"] == "resource_gain" else "spend"
                    entry[direction].append(event_id)
                if slot == "support" and (action["kind"] == "team_followup" or is_support_entry):
                    support_relations.append(
                        {
                            "event_id": event_id,
                            "related_skill_slot": None,
                            "coordination": action["trigger_text"],
                            "expected_benefit": action.get("detail") or "在合法切入时衔接队伍动作。",
                        }
                    )

        for index, action in enumerate(skill.get("reactive_damage", [])):
            reference = action["state"]
            event_id = f"evt_{slot}_reactive_{index}"
            events.append(
                {
                    "event_id": event_id,
                    "slot": slot,
                    "kind": "reactive_damage",
                    "timing_intent": "direct_hit",
                    "trigger_text": action["trigger_text"],
                    "reference": reference,
                    "target": action["target"],
                    "state_operation": None,
                    "mode_name": None,
                    "mode_condition": None,
                    "mode_numeric_fields": [],
                    "runtime_gap_id": None,
                    "source_skill_slots": action["source_skill_slots"],
                    "source_mode_id": action.get("source_mode_id"),
                    "consume_state": action.get("consume_state", True),
                }
            )

    resource_paths = [
        {
            "resource_id": item.resource_id,
            "producer_event_ids": resource_events.get(item.resource_id, {}).get("gain", []),
            "consumer_event_ids": resource_events.get(item.resource_id, {}).get("spend", []),
        }
        for item in concept.resources
    ]

    states = []
    for state in document["states"]:
        state_id = state["state"]["id"]
        creators = [
            event["event_id"]
            for event in events
            if event["reference"] == state["state"] and event["kind"] == "state_apply"
        ]
        readers = [
            event["event_id"]
            for event in events
            if event["reference"] == state["state"] and event["kind"] == "damage"
        ]
        consumers = [
            event["event_id"]
            for event in events
            if event["reference"] == state["state"]
            and event["kind"] in {"state_consume", "state_clear"}
        ]
        reactive = [
            event["event_id"]
            for event in events
            if event["reference"] == state["state"] and event["kind"] == "reactive_damage"
        ]
        states.append(
            {
                "state_id": state_id,
                "name": state["name"],
                "purpose": state["purpose"],
                "lifecycle": state["lifecycle"],
                "expires_on_intent": state.get("expires_on_intent"),
                "creator_event_ids": creators,
                "reader_event_ids": readers,
                "consumer_event_ids": consumers,
                "reactive_event_ids": reactive,
            }
        )

    event_order = []
    rotations = [concept.normal_rotation, concept.advanced_rotation]
    by_id = {event["event_id"]: event for event in events}
    for state in states:
        for creator_id in state["creator_event_ids"]:
            creator = by_id[creator_id]
            for consumer_id in [
                *state["reader_event_ids"],
                *state["consumer_event_ids"],
                *state["reactive_event_ids"],
            ]:
                consumer = by_id[consumer_id]
                if creator_id == consumer_id:
                    continue
                if creator["slot"] == consumer["slot"]:
                    continue
                if any(
                    rotation.index(creator["slot"]) < rotation.index(consumer["slot"])
                    for rotation in rotations
                    if creator["slot"] in rotation and consumer["slot"] in rotation
                ) or not any(
                    creator["slot"] in rotation and consumer["slot"] in rotation
                    for rotation in rotations
                ):
                    pair = {"before_event_id": creator_id, "after_event_id": consumer_id}
                    if pair not in event_order:
                        event_order.append(pair)

    feature_slots = sorted(
        {
            event["slot"]
            for event in events
            if event["slot"] != "support"
            and (event["reference"] is not None or event["runtime_gap_id"] is not None)
        }
    )
    if not feature_slots:
        feature_slots = [
            slot for slot, role in skill_roles.items() if role["status"] == "DEFINED"
        ][:1]

    decision_branches = []
    if concept.player_decision is not None:
        for choice in concept.player_decision.alternatives:
            decision_branches.append(
                {
                    "choice_action": choice.action,
                    "operational_path": f"{choice.action}；代价是{choice.opportunity_cost}",
                    "skill_slots": feature_slots[:],
                    "expected_battle_benefit": choice.consequence,
                }
            )

    feature_constraints = [
        {
            "feature_id": feature,
            "skill_slots": feature_slots,
            "preservation_rule": concept.core_mechanic.rule,
        }
        for feature in concept.core_mechanic.mechanic_features
    ]

    return {
        "schema_version": "combat_skillkit_dependency_plan_v1",
        "skill_roles": skill_roles,
        "events": events,
        "resource_paths": resource_paths,
        "states": states,
        "event_order": event_order,
        "support_relations": support_relations,
        "runtime_gaps": gaps,
        "decision_branches": decision_branches,
        "feature_constraints": feature_constraints,
    }


def _q_axis_blueprint():
    concept, blueprint = _fixture()
    state = {"namespace": "state", "id": "axis_qualification"}
    blueprint["states"].append(
        {
            "state": state,
            "name": "轴资格",
            "purpose": "记录 Q 排轴启动。",
            "lifecycle": "timed",
            "expires_on_intent": None,
        }
    )
    q = blueprint["skills"]["q"]
    q["actions"].append(
        {
            "kind": "state_apply",
            "state": state,
            "state_operation": "create_if_marked_target_exists",
            "target": "enemy",
            "trigger_text": "Q 激活时读取目标标记并创建轴资格。",
            "timing_intent": "activation",
            "detail": "",
        }
    )
    q["modes"] = [
        {
            "name": "回响轴",
            "condition": "存在合格标记后启动第一拍。",
            "actions": [
                {
                    "kind": "damage",
                    "target": "enemy",
                    "unit": "percent_atk",
                    "trigger_text": "Q 第一拍命中。",
                    "timing_intent": "first_axis_beat",
                    "detail": "",
                }
            ],
            "numeric_fields": ["axis_duration_seconds"],
        }
    ]
    return concept, blueprint


def _event(run, phase, status):
    return next(
        item
        for item in run["decomposition_audit"]
        if (item["phase"], item["status"]) == (phase, status)
    )


def _phases(provider):
    found = []
    for request in provider.requests:
        for message in request["messages"]:
            content = message["content"].lstrip()
            if content.startswith("{"):
                candidate = json.loads(content)
                if candidate.get("phase") in {"B1", "B2"}:
                    found.append(candidate)
                    break
    assert len(found) == len(provider.requests)
    return found


@pytest.mark.parametrize("declare_basic_hit", [False, True])
def test_full_api_compiles_and_replays_complex_legal_mechanics(tmp_path, declare_basic_hit):
    concept, blueprint = _fixture()
    record_rule, settlement_rule = blueprint["mechanic_program"]["rules"]
    record_rule["conditions"][0]["expression"]["expected_actor_id"] = CHARACTER_ID
    # This fixture proves ordered sampling and real sequence consumption using
    # supported Runtime operations. Generic additional_damage is record-only.
    settlement_rule["operations"] = [settlement_rule["operations"][0]]
    blueprint["mechanic_program"]["parameters"] = [blueprint["mechanic_program"]["parameters"][0]]
    second_beat = next(
        state for state in blueprint["states"] if state["state"]["id"] == "second_beat"
    )
    second_beat.update(lifecycle="timed", expires_on_intent=None)
    generated = deepcopy(blueprint)
    # B2 may replace an isolated action, while preserving E/Q/Passive dependencies.
    generated["skills"]["basic_attack"]["actions"][0]["target"] = "selected_enemy"
    mechanics = validate_joint(concept, generated)["mechanics"]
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
    scenario = {
        "initial_active_actor_id": CHARACTER_ID,
        "events": [
            {
                "kind": "use_skill",
                "actor_id": CHARACTER_ID,
                "skill_id": "e",
                "at_ms": 0,
                "source_action_id": "first_e",
            },
            {
                "kind": "direct_hit",
                "actor_id": CHARACTER_ID,
                "source_action_id": "first_e",
                "cause_damage_id": "first_hit",
                "target_id": "opponent",
                "at_ms": 10,
                "legal": True,
            },
            {
                "kind": "use_skill",
                "actor_id": CHARACTER_ID,
                "skill_id": "e",
                "at_ms": 12000,
                "source_action_id": "second_e",
            },
            {
                "kind": "direct_hit",
                "actor_id": CHARACTER_ID,
                "source_action_id": "second_e",
                "cause_damage_id": "second_hit",
                "target_id": "opponent",
                "at_ms": 12010,
                "legal": True,
            },
            {
                "kind": "use_skill",
                "actor_id": CHARACTER_ID,
                "skill_id": "q",
                "at_ms": 12200,
                "source_action_id": "q_payoff",
            },
        ],
        "expected_behaviors": [
            {
                "expectation_id": "two_ordered_hits",
                "feature_id": "ordered_sampling",
                "kind": "rule_applied",
                "reference_id": "record_legal_hit",
                "expected_value": 2,
            },
            {
                "expectation_id": "one_settlement",
                "kind": "rule_applied",
                "reference_id": "settle_ordered_hits",
                "expected_value": 1,
            },
            {
                "expectation_id": "spend_committed",
                "kind": "resource_equals",
                "reference_id": "frost_momentum",
                "expected_value": 30,
            },
        ],
    }
    groups = [["basic_attack", "passive", "e", "q"], ["support"]]
    planning_response = _planning_response(concept, blueprint)
    if declare_basic_hit:
        basic_attack = generated["skills"]["basic_attack"]["actions"][0]
        planning_response["events"].append(_event_row(
            "damage",
            event_id="evt_planned_basic_hit",
            slot="basic_attack",
            trigger_text=basic_attack["trigger_text"],
            target=basic_attack["target"],
        ))
    provider = _fake(
        planning_response,
        *(
            _group_response(concept, generated, *group)
            if index == len(groups)
            else _group(generated, *group)
            for index, group in enumerate(groups, 1)
        ),
    )
    with _isolated(
        tmp_path, concept, provider, numeric=numeric, scenario=scenario, use_http=True
    ) as (client, payload, service):
        result = _start(client, payload)
        assert service.get_ai_generation_run(result["run_id"])["status"] == "SUCCEEDED", json.dumps(
            {"error": result["error"], "last_audit": result["decomposition_audit"][-1]},
            ensure_ascii=False,
        )

    assert result["decomposition_result"] == "EXECUTABLE_PASS", json.dumps(
        result["decomposition_audit"][-1], ensure_ascii=False
    )
    assert result["final_kit"]["skills"]["r"]["status"] == "NO_SKILL"
    assert (
        result["skill_proposal"]["skills"]["basic_attack"]["actions"][0]["target"]
        == "selected_enemy"
    )
    audit = _event(result, "B3", "PASSED")
    assert audit["verification"]["status"] == "MECHANISM_VERIFIED"
    assert audit["provider_calls"] == 0
    schedule = _event(result, "SCHEDULE", "READY")
    assert (schedule["b1"], schedule["b2"], schedule["b3"], schedule["repair_headroom"]) == (
        1,
        2,
        0,
        1,
    )
    assert schedule["groups"] == groups
    assert result["provider_transport_budget"]["used"] == len(provider.requests) == 3
    assert result["provider_transport_budget"]["retries"] == 0
    phases = _phases(provider)
    Draft202012Validator(phases[0]["b1_schema"]).validate(planning_response)
    assert [request["phase"] for request in phases] == ["B1", "B2", "B2"]
    assert [request["slots"] for request in phases[1:]] == groups
    assert (
        phases[1]["group_schema"]["oneOf"][0]["properties"]["skills"]["required"]
        == groups[0]
    )
    assert "mechanic_contract" not in phases[0]
    assert "skills" not in phases[0]["b1_schema"]["properties"]
    assert "actions" not in phases[0]["b1_schema"]["properties"]
    assert phases[1]["requires_mechanic_program"] is False
    assert phases[2]["requires_mechanic_program"] is True
    assert "mechanic_program" in phases[2]["group_schema"]["oneOf"][0]["properties"]
    assert phases[2]["group_schema"]["oneOf"][1]["required"] == [
        "plan_revision_required"
    ]
    assert phases[2]["global_fields_required"] is True
    assert set(phases[2]["completed_skill_summaries"]) == set(groups[0])
    assert phases[0]["confirmed_stage_a"] == concept.model_dump(mode="json")
    assert phases[1]["stage_a_summary"] == phases[2]["stage_a_summary"]
    assert "confirmed_stage_a" not in phases[1]
    assert "lightweight_dependency_plan" not in phases[1]
    assert "completed_skills" not in phases[2]
    request_messages = [request["messages"] for request in provider.requests]
    b1_system = request_messages[0][0]["content"]
    b2_system = request_messages[1][0]["content"]
    assert "combat_skillkit_dependency_plan_v1" in b1_system
    assert "combat_skillkit_mechanic_intent_ir_v1" not in b1_system
    assert "不可生成完整 SkillKit" in b1_system
    assert "kind_note" not in b1_system
    assert "kind_note" not in json.dumps(phases[0]["b1_schema"], ensure_ascii=False)
    assert "combat_skillkit_mechanic_intent_ir_v1" not in b2_system
    assert "user payload 的 slots 中列出的技能组" in b2_system
    assert "plan_revision_required" in b2_system
    assert "不得输出其他技能、schema_version、states" in b2_system
    assert provider.requests[0]["response_contract"].mode == "json_object"
    assert provider.requests[0]["response_contract"].json_schema is None
    assert phases[0]["b1_schema"]["title"] == "_B1DependencyPlan"
    for phase, request in zip(phases[1:], provider.requests[1:], strict=True):
        group_schema = phase["group_schema"]
        schema_text = json.dumps(group_schema, ensure_ascii=False)
        assert group_schema["oneOf"][0]["required"] == phase["group_root_keys"]
        assert "SkillMechanicIntentIRV1" not in schema_text
        assert "DamageActionIntentIRV1" not in schema_text
        assert len(schema_text.encode("utf-8")) < 44_267
        assert request["response_contract"].name == "combat_skillkit_dependency_group_v1"
        assert request["response_contract"].mode == "json_object"
        assert request["response_contract"].json_schema is None
    metrics = _event(result, "B1", "PASSED")["contract_metrics"]
    assert (
        _event(result, "B1", "RESPONSE_RECEIVED")["invocation"]["response_contract"]
        == "combat_skillkit_dependency_plan_v1"
    )
    assert metrics["lightweight_schema_bytes"] < metrics["full_typed_schema_bytes"]
    assert metrics["prompt_characters"] < metrics["legacy_full_typed_prompt_characters"]
    assert len(metrics["rough_output_token_range"]) == 2
    assert metrics["output_structure"]["complete_skill_action_lists"] == 0
    assert metrics["output_token_usage"] is None
    assert "not provider usage" in metrics["output_token_estimate_method"]
    assert metrics["prompt_characters"] == sum(
        len(message["content"]) for message in provider.requests[0]["messages"]
    )
    assert metrics["system_prompt_characters"] == len(b1_system)
    assert metrics["user_payload_characters"] == len(request_messages[0][1]["content"])
    b2_events = [
        item
        for item in result["decomposition_audit"]
        if item.get("phase") == "B2" and item.get("status") == "PASSED"
    ]
    assert len(b2_events) == 2
    assert all(item["request_characters"] < 64_600 for item in b2_events)
    assert all(item["group_schema_bytes"] < item["full_typed_schema_bytes"] for item in b2_events)
    for audit, request in zip(b2_events, provider.requests[1:], strict=True):
        payload = json.loads(request["messages"][1]["content"])
        assert audit["request_characters"] == sum(
            len(message["content"]) for message in request["messages"]
        )
        assert audit["group_schema_bytes"] == len(
            json.dumps(
                payload["group_schema"],
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )


@pytest.mark.parametrize(
    ("fault", "rule"),
    [
        ("missing_spend", "RESOURCE_SPEND_PATH_MISSING"),
        ("same_hit", "STATE_CREATION_ORDER_INVALID"),
        ("undefined_source", "PLAN_SOURCE_SLOT_UNDEFINED"),
        ("support_event", "ACTION_EVENT_UNSUPPORTED"),
    ],
)
def test_b1_failure_stops_before_any_group(tmp_path, fault, rule):
    concept, blueprint = _fixture()
    skills = blueprint["skills"]
    if fault == "missing_spend":
        skills["q"]["actions"] = [
            action for action in skills["q"]["actions"] if action["kind"] != "resource_spend"
        ]
    elif fault in {"same_hit", "undefined_source"}:
        skills["q"]["reactive_damage"] = [
            {
                "state": {"namespace": "state", "id": "frost_line"},
                "source_skill_slots": ["e", "q"] if fault == "same_hit" else ["r"],
                "target": "enemy",
                "unit": "percent_atk",
                "trigger_text": "使用同一次命中刚创建的标记",
            }
        ]
    else:
        skills["support"]["actions"][0]["timing_intent"] = "activation"
    plan = _planning_response(concept, blueprint)
    provider = _fake(plan)
    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        result = _start(client, payload)

    assert result["decomposition_result"] == "INVALID_MECHANICS"
    assert rule in {issue["rule_code"] for issue in _event(result, "B1", "FAILED")["issues"]}
    if fault == "support_event":
        assert not Draft202012Validator(_phases(provider)[0]["b1_schema"]).is_valid(plan)
    assert len(provider.requests) == result["provider_transport_budget"]["used"] == 1
    assert not any(event["phase"] == "B2" for event in result["decomposition_audit"])


def test_b1_rejects_a_full_typed_skillkit_response(tmp_path):
    concept, full_typed_intent = _fixture()
    provider = _fake(full_typed_intent)
    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    failed = _event(run, "B1", "FAILED")
    assert failed["reason_code"] == "B1_SCHEMA_INVALID"
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 1
    assert not any(event["phase"] == "B2" for event in run["decomposition_audit"])


def _outbound_event_validator(concept):
    schema = decomposition_api._b1_schema(concept, decomposition_api._plan_event_rules(concept))
    return Draft202012Validator({
        "$defs": schema["$defs"],
        **schema["properties"]["events"]["items"],
    })


def _event_row(kind, **fields):
    return {
        "event_id": "evt_sample",
        "slot": "e",
        "kind": kind,
        "timing_intent": "direct_hit",
        "trigger_text": "Declared event",
        "target": "enemy",
        **fields,
    }


_STATE_REF = {"namespace": "state", "id": "frost_line"}
_RESOURCE_REF = {"namespace": "resource", "id": "frost_momentum"}


@pytest.mark.parametrize(
    "row",
    [
        _event_row("damage"),
        _event_row("heal", slot="support", timing_intent="support_entry"),
        _event_row("shield"),
        _event_row("resource_gain", reference=_RESOURCE_REF),
        _event_row("resource_spend", slot="q", timing_intent="activation", reference=_RESOURCE_REF),
        _event_row("state_apply", reference=_STATE_REF, state_operation="create"),
        _event_row("state_consume", reference=_STATE_REF, state_operation="consume_on_direct_hit"),
        _event_row("state_clear", reference=_STATE_REF, state_operation="clear"),
        _event_row("team_followup", slot="support", timing_intent="support_entry"),
        _event_row("trigger", timing_intent="next_actor_direct_hit"),
        _event_row("interrupt", timing_intent=None, runtime_gap_id="gap_interrupt"),
        _event_row("reactive_damage", slot="support", reference=_STATE_REF, source_skill_slots=["e"]),
        _event_row(
            "damage", slot="q", timing_intent="second_axis_beat",
            mode_name="回响轴", mode_condition="存在合格标记",
            mode_numeric_fields=["axis_duration_seconds", "maximum_gap_after_first_beat_seconds"],
        ),
    ],
    ids=lambda row: f"{row['kind']}-{row['timing_intent']}",
)
def test_b1_event_kinds_accept_the_same_legal_rows_in_wire_and_typed_schema(row):
    concept, _ = _fixture()
    wire = _outbound_event_validator(concept)
    typed = TypeAdapter(decomposition_api._B1Event)
    assert wire.is_valid(row)
    assert wire.is_valid(typed.validate_python(row).model_dump(mode="json"))


@pytest.mark.parametrize(
    "row",
    [
        _event_row("damage", source_skill_slots=["e"]),
        _event_row("damage", source_mode_id="some_mode"),
        _event_row("damage", consume_state=False),
        _event_row("damage", slot="q", timing_intent="first_axis_beat", mode_name="dangling_mode",
                   mode_numeric_fields=["axis_duration_seconds"]),
        _event_row("damage", mode_condition="missing mode name"),
        _event_row("damage", mode_numeric_fields=["axis_duration_seconds"]),
        _event_row("damage", timing_intent=None),
        _event_row("damage", runtime_gap_id="gap_with_mapped_hit"),
        _event_row("resource_gain", reference=_STATE_REF),
        _event_row("resource_spend"),
        _event_row("state_apply", reference=_STATE_REF, state_operation="clear"),
        _event_row("state_consume", reference=_STATE_REF, state_operation="create"),
        _event_row("state_clear", reference=_RESOURCE_REF, state_operation="clear"),
        _event_row("reactive_damage", slot="support", source_skill_slots=["e"]),
        _event_row("reactive_damage", slot="support", reference=_STATE_REF, source_skill_slots=[]),
        _event_row(
            "reactive_damage", slot="support", reference=_STATE_REF, source_skill_slots=["e"],
            timing_intent=None, runtime_gap_id="gap_schema",
        ),
    ],
)
def test_wire_and_typed_schema_both_reject_invalid_b1_event_shapes(row):
    concept, _ = _fixture()
    assert not _outbound_event_validator(concept).is_valid(row)
    with pytest.raises(ValidationError):
        TypeAdapter(decomposition_api._B1Event).validate_python(row)


@pytest.mark.parametrize(
    "row",
    [
        _event_row("resource_gain", timing_intent="activation", reference=_RESOURCE_REF),
        _event_row("team_followup", slot="e", timing_intent="support_entry"),
        _event_row(
            "damage", slot="e", timing_intent="first_axis_beat",
            mode_name="axis", mode_condition="bounded", mode_numeric_fields=["axis_duration_seconds"],
        ),
        _event_row(
            "damage", slot="q", timing_intent="second_axis_beat",
            mode_name="axis", mode_condition="bounded", mode_numeric_fields=["axis_duration_seconds"],
        ),
    ],
)
def test_outbound_event_schema_exposes_runtime_admission_rules(row):
    concept, _ = _fixture()
    # Shape alone is well formed. The frozen source and event table control admission.
    TypeAdapter(decomposition_api._B1Event).validate_python(row)
    assert not _outbound_event_validator(concept).is_valid(row)


def test_b1_state_lifecycle_contract_rejects_unreachable_expiry_combinations():
    concept, blueprint = _fixture()
    valid_plan = _planning_response(concept, blueprint)
    valid_state = valid_plan["states"][0]
    wire = Draft202012Validator(
        decomposition_api._b1_schema(concept, decomposition_api._plan_event_rules(concept))
    )

    timed = deepcopy(valid_plan)
    timed_state = next(item for item in timed["states"] if item["state_id"] == valid_state["state_id"])
    timed_state.update(lifecycle="timed", expires_on_intent=None)
    decomposition_api._B1DependencyPlan.model_validate(timed)
    assert wire.is_valid(timed)

    persistent = deepcopy(valid_plan)
    persistent_state = next(
        item for item in persistent["states"] if item["state_id"] == valid_state["state_id"]
    )
    persistent_state.update(lifecycle="persistent", expires_on_intent=None)
    decomposition_api._B1DependencyPlan.model_validate(persistent)
    assert wire.is_valid(persistent)

    event_bound = deepcopy(valid_plan)
    event_bound_state = next(
        item for item in event_bound["states"] if item["state_id"] == valid_state["state_id"]
    )
    event_bound_state.update(
        lifecycle="event_bound", expires_on_intent="next_actor_direct_hit"
    )
    decomposition_api._B1DependencyPlan.model_validate(event_bound)
    assert wire.is_valid(event_bound)

    event_bound_missing = deepcopy(valid_plan)
    missing_state = next(
        item for item in event_bound_missing["states"] if item["state_id"] == valid_state["state_id"]
    )
    missing_state.update(lifecycle="event_bound", expires_on_intent=None)
    assert not wire.is_valid(event_bound_missing)
    with pytest.raises(ValidationError):
        decomposition_api._B1DependencyPlan.model_validate(event_bound_missing)

    timed_with_event = deepcopy(valid_plan)
    invalid_timed_state = next(
        item for item in timed_with_event["states"] if item["state_id"] == valid_state["state_id"]
    )
    invalid_timed_state.update(
        lifecycle="timed", expires_on_intent="next_actor_direct_hit"
    )
    assert not wire.is_valid(timed_with_event)
    with pytest.raises(ValidationError):
        decomposition_api._B1DependencyPlan.model_validate(timed_with_event)


def test_b1_projection_keeps_long_gap_intent_out_of_short_action_detail():
    concept, blueprint = _fixture()
    design_intent = "弹道交叉后分裂并分别命中，回程独立结算并保留等待聚敌取舍。" * 3
    action = blueprint["skills"]["basic_attack"]["actions"][0]
    action.update(
        timing_intent=None,
        runtime_gap="Runtime 尚不支持独立弹道交叉和分裂命中。",
        detail=design_intent,
    )
    raw_plan = _planning_response(concept, blueprint)
    plan, lightweight, issues = decomposition_api._lightweight_stage_b_plan(
        concept, raw_plan
    )

    assert issues == [] and plan is not None
    assert lightweight.runtime_gaps[0].design_intent == design_intent
    assert design_intent in plan.blueprint["mechanism_notes"]
    projected_action = plan.blueprint["skills"]["basic_attack"]["actions"][0]
    assert projected_action["trigger_text"] != "B1 planning placeholder"
    assert projected_action.get("detail", "") != design_intent


def test_b1_duty_length_matches_final_typed_trigger_limit():
    concept, blueprint = _fixture()
    plan = _planning_response(concept, blueprint)
    plan["skill_roles"]["basic_attack"]["duty"] = "字" * 64
    decomposition_api._B1DependencyPlan.model_validate(plan)

    plan["skill_roles"]["basic_attack"]["duty"] = "字" * 65
    with pytest.raises(ValidationError):
        decomposition_api._B1DependencyPlan.model_validate(plan)


@pytest.mark.parametrize(
    "fault",
    ["rebind", "define_state", "schema_version", "extra_slot", "network", "duplicate_gap"],
)
def test_group_conflict_or_interruption_stops_later_network_steps(tmp_path, fault):
    concept, blueprint = _fixture()
    if fault == "duplicate_gap":
        blueprint["skills"]["passive"]["actions"].append(
            {
                "kind": "damage",
                "target": "enemy",
                "unit": "percent_atk",
                "timing_intent": None,
                "trigger_text": "独立折返弹道命中",
                "runtime_gap": "缺少独立弹道分离和回程事件。",
            }
        )
    first = _group(blueprint, "basic_attack", "passive", "e", "q")
    if fault == "rebind":
        first["skills"]["q"]["actions"] = [
            action
            for action in first["skills"]["q"]["actions"]
            if action["kind"] != "resource_spend"
        ]
    if fault == "define_state":
        first["states"] = blueprint["states"]
    if fault == "schema_version":
        first["schema_version"] = "combat_skillkit_mechanic_intent_ir_v1"
    if fault == "extra_slot":
        first["skills"]["support"] = deepcopy(blueprint["skills"]["support"])
    if fault == "duplicate_gap":
        actions = first["skills"]["passive"]["actions"]
        mapped = deepcopy(actions[-1])
        mapped.pop("runtime_gap")
        mapped["timing_intent"] = "direct_hit"
        actions.append(mapped)
    provider = _fake(
        _planning_response(concept, blueprint),
        first,
        _group_response(concept, blueprint, "support"),
    )
    if fault == "network":
        complete = provider.complete

        def network_error(**request):
            if provider.requests:
                provider.requests.append(request)
                raise ProviderClientError("network", retryable=True)
            return complete(**request)

        provider.complete = network_error

    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        result = _start(client, payload)

    assert result["decomposition_result"] == "INVALID_MECHANICS"
    budget = result["provider_transport_budget"]
    assert budget["dispatched"] == len(provider.requests) == 2
    assert budget["retries"] == 0
    failed = _event(result, "B2", "FAILED")
    assert failed["group"] == 1
    assert not any(event["phase"] == "B3" for event in result["decomposition_audit"])
    if fault == "rebind":
        assert failed["reason_code"] == "PLAN_REVISION_REQUIRED"
        assert failed["revision_proposal"]["slots"] == ["q"]
        assert (
            failed["revision_proposal"]["plan_sha256"]
            == _event(result, "B1", "PASSED")["plan_sha256"]
        )
    if fault == "define_state":
        assert failed["reason_code"] == "GROUP_SLOT_SCOPE_INVALID"
        assert failed["expected_root_keys"] == ["skills"]
        assert "states" in failed["actual_root_keys"]
    if fault == "schema_version":
        assert failed["reason_code"] == "GROUP_SLOT_SCOPE_INVALID"
        assert failed["expected_root_keys"] == ["skills"]
        assert failed["actual_root_keys"] == ["schema_version", "skills"]
    if fault == "extra_slot":
        assert failed["reason_code"] == "GROUP_SLOT_SCOPE_INVALID"
        assert failed["expected_slots"] == ["basic_attack", "e", "passive", "q"]
        assert "support" in failed["actual_slots"]
    if fault == "duplicate_gap":
        assert failed["reason_code"] == "PLAN_REVISION_REQUIRED"
        assert failed["revision_proposal"]["runtime_gap_mapped_slots"] == ["passive"]


def test_b2_rejects_free_activation_with_cooldown_in_the_support_group(tmp_path):
    concept, blueprint = _fixture()
    first = _group(blueprint, "basic_attack", "passive", "e", "q")
    support = _group_response(concept, blueprint, "support")
    support["skills"]["support"].update(
        activation_cost_mode="FREE", numeric_fields=["cooldown_seconds"]
    )
    provider = _fake(_planning_response(concept, blueprint), first, support)
    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    failed = _event(run, "B2", "FAILED")
    assert failed["reason_code"] == "FREE_ACTIVATION_CONFLICT"
    assert failed["issues"] == [
        {"field_path": "skills.support.activation_cost_mode", "rule_code": "FREE_ACTIVATION_CONFLICT"}
    ]
    assert failed["group"] == 2
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 3
    assert not any(event["phase"] == "B3" for event in run["decomposition_audit"])


def test_b2_rejects_support_input_type_conflict_before_b3(tmp_path):
    concept, blueprint = _fixture()
    first = _group(blueprint, "basic_attack", "passive", "e", "q")
    support = _group_response(concept, blueprint, "support")
    support["skills"]["support"]["input_type"] = "direct_action"
    provider = _fake(_planning_response(concept, blueprint), first, support)

    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    failed = _event(run, "B2", "FAILED")
    assert failed["reason_code"] == "SUPPORT_SWITCH_INPUT_REQUIRED"
    assert failed["issues"] == [
        {"field_path": "skills.support.input_type", "rule_code": "SUPPORT_SWITCH_INPUT_REQUIRED"}
    ]
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 3
    assert not any(item["phase"] == "B3" for item in run["decomposition_audit"])


def test_b2_plan_revision_response_is_declared_and_stops_generation(tmp_path):
    concept, blueprint = _fixture()
    revision = {
        "plan_revision_required": {
            "reason": "B1 Q 模式要求的启动事件与冻结事件顺序冲突。",
            "field_paths": ["skill_roles.q.mode_constraints"],
        }
    }
    provider = _fake(_planning_response(concept, blueprint), revision)

    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    failed = _event(run, "B2", "FAILED")
    assert failed["reason_code"] == "PLAN_REVISION_REQUIRED"
    proposal = failed["revision_proposal"]
    assert proposal["source"] == "B2_MODEL"
    assert proposal["field_paths"] == ["skill_roles.q.mode_constraints"]
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 2
    assert not any(item["phase"] == "B3" for item in run["decomposition_audit"])
    group_payload = _phases(provider)[1]
    assert group_payload["group_schema"]["oneOf"][1]["required"] == [
        "plan_revision_required"
    ]


@pytest.mark.parametrize("start_inside_mode", [False, True])
def test_q_axis_prerequisites_are_frozen_in_b1_and_valid_mode_completes_b3(
    tmp_path, start_inside_mode
):
    concept, blueprint = _q_axis_blueprint()
    if start_inside_mode:
        q = blueprint["skills"]["q"]
        q["modes"][0]["actions"].insert(0, q["actions"].pop())
    group = ["basic_attack", "passive", "e", "q"]
    mechanics = validate_joint(concept, blueprint)["mechanics"]
    numeric = _numeric(concept, mechanics)
    # The shared Stage C fixture names modes from its own sample. Rebind its
    # C1 timing override to this test's Q mode so B3 validates the intended
    # Stage B contract instead of failing on an unrelated fixture label.
    numeric_payload = numeric.model_dump(mode="python")
    numeric_payload["constellations"][0]["q_mode_overrides"] = [
        {"mode_name": "回响轴", "axis_duration_seconds": Decimal("1")}
    ]
    numeric_payload["constellations"][4]["q_mode_overrides"] = []
    numeric = type(numeric).model_validate(numeric_payload)
    plan = _planning_response(concept, blueprint)
    provider = _fake(
        plan,
        _group(blueprint, *group),
        _group_response(concept, blueprint, "support"),
    )

    with _isolated(tmp_path, concept, provider, numeric=numeric) as (client, payload, _):
        run = _start(client, payload)

    assert run["status"] == "SUCCEEDED", json.dumps(
        run["error"]["details"], ensure_ascii=False
    )
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 3
    assert _event(run, "B3", "PASSED")["result"] in {
        "EXECUTABLE_PASS",
        "DESIGN_PROPOSAL_WITH_GAPS",
    }
    b1 = _event(run, "B1", "PASSED")["plan"]["lightweight_plan"]
    q_role = b1["skill_roles"]["q"]
    assert q_role["activation_cost_mode"] == "COOLDOWN"
    assert q_role["mode_constraints"] == [
        {
            "name": "回响轴",
            "condition": "存在合格标记后启动第一拍。",
            "required_numeric_fields": ["axis_duration_seconds"],
        }
    ]
    assert _event(run, "B2", "PASSED")["slots"] == group
    Draft202012Validator(_phases(provider)[0]["b1_schema"]).validate(plan)


def test_b1_q_axis_cannot_borrow_a_launch_from_another_mode():
    concept, blueprint = _q_axis_blueprint()
    q = blueprint["skills"]["q"]
    q["modes"].append({
        "name": "另一轴",
        "condition": "独立模式",
        "actions": [q["actions"].pop()],
        "numeric_fields": [],
    })
    plan = _planning_response(concept, blueprint)
    schema = decomposition_api._b1_schema(concept, decomposition_api._plan_event_rules(concept))
    Draft202012Validator(schema).validate(plan)
    with pytest.raises(ValidationError, match="Q axis event lacks planned launch"):
        decomposition_api._B1DependencyPlan.model_validate(plan)


def test_b2_rejects_unplanned_q_axis_without_legal_start_or_timing(tmp_path):
    concept, blueprint = _fixture()
    first = _group(blueprint, "basic_attack", "passive", "e", "q")
    first["skills"]["q"]["modes"] = [
        {
            "name": "未规划轴",
            "condition": "添加未经 B1 规划的排轴奖励。",
            "numeric_fields": [],
            "actions": [
                {
                    "kind": "damage",
                    "unit": "percent_atk",
                    "target": "enemy",
                    "trigger_text": "非法第一拍。",
                    "timing_intent": "first_axis_beat",
                    "detail": "",
                }
            ],
        }
    ]
    provider = _fake(
        _planning_response(concept, blueprint),
        first,
        _group_response(concept, blueprint, "support"),
    )

    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    failed = _event(run, "B2", "FAILED")
    assert failed["reason_code"] == "Q_AXIS_PREREQUISITES_MISSING"
    assert any(
        issue["rule_code"] == "Q_AXIS_PREREQUISITES_MISSING"
        for issue in failed["issues"]
    )
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 2
    assert not any(item["phase"] == "B3" for item in run["decomposition_audit"])


def test_b3_preserves_dynamic_scaling_version_notes_and_runtime_gap_intent(tmp_path):
    concept, blueprint = _fixture()
    note = "独立折返弹道的操作收益仍需分别验证，不得折算为普通伤害。"
    gap_action = {
        "kind": "trigger",
        "target": "enemy",
        "trigger_text": "纸牌折返后分裂追击。",
        "timing_intent": None,
        "runtime_gap": "Runtime 不支持独立折返与分裂弹道。",
        "detail": note,
    }
    blueprint["skills"]["passive"]["actions"].append(gap_action)
    groups = [["basic_attack", "passive", "e", "q"], ["support"]]
    first = _group(blueprint, *groups[0])
    support = _group_response(concept, blueprint, "support")
    support["dynamic_resource_scaling_version"] = "dynamic_resource_scaling_v1"
    support["mechanic_program"]["dynamic_resource_scaling_version"] = "dynamic_resource_scaling_v1"
    support["mechanism_notes"] = ["B2补充：该机制仍需策划确认跨技能时序。"]
    provider = _fake(_planning_response(concept, blueprint), first, support)

    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    assert run["status"] == "SUCCEEDED", run["error"]
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 3
    proposal = run["skill_proposal"]
    assert proposal["dynamic_resource_scaling_version"] == "dynamic_resource_scaling_v1"
    capability_intents = [
        item["intent"] for item in proposal["mechanic_program"]["capability_gaps"]
    ]
    # The typed compiler moves per-action Runtime gaps into the canonical
    # capability-gap list; executable action IR intentionally has no raw gap.
    assert "Runtime 不支持独立折返与分裂弹道。" in capability_intents
    assert note in capability_intents
    assert "B2补充：该机制仍需策划确认跨技能时序。" in capability_intents


def _independent_slots(*, has_r):
    concept, blueprint = _fixture()
    source = concept.model_dump(mode="json")
    source["resources"] = []
    blueprint["states"] = []
    blueprint.pop("mechanic_program")
    damage = deepcopy(blueprint["skills"]["basic_attack"]["actions"][0])
    for slot in ("basic_attack", "passive", "e", "q"):
        blueprint["skills"][slot]["actions"] = [deepcopy(damage)]
    if has_r:
        blueprint["skills"]["r"] = deepcopy(blueprint["skills"]["e"])
    return CombatSkillKitConceptIRV2.model_validate(source), blueprint


@pytest.mark.parametrize("has_r", [True, False])
def test_six_attempt_ledger_blocks_or_exhausts_before_repair(tmp_path, has_r):
    concept, blueprint = _independent_slots(has_r=has_r)
    active = [slot for slot, skill in blueprint["skills"].items() if skill["status"] == "DEFINED"]
    provider = _fake(
        _planning_response(concept, blueprint),
        *(
            _group_response(concept, blueprint, slot)
            if index == len(active)
            else _group(blueprint, slot)
            for index, slot in enumerate(active, 1)
        ),
    )
    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)

    schedule = _event(run, "SCHEDULE", "BLOCKED" if has_r else "READY")
    assert (
        schedule["b2"] == len(active)
        and schedule["limit"] == 6
        and schedule["repair_headroom"] == 0
    )
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == (1 if has_r else 6)
    assert run["provider_transport_budget"]["retries"] == 0
    if has_r:
        assert _event(run, "SCHEDULE", "FAILED")["reason_code"] == "INSUFFICIENT_GROUP_BUDGET"
        assert run["decomposition_result"] == "INVALID_MECHANICS"
    else:
        assert run["provider_transport_budget"]["remaining"] == 0
        assert _event(run, "B3", "PASSED")["result"] == "DESIGN_PROPOSAL_WITH_GAPS"
        assert run["final_kit"] is None


def test_the_normal_stage_b_endpoint_still_dispatches_one_full_intent(tmp_path):
    concept, blueprint = _fixture()
    provider = _fake(blueprint)
    service, _ = _service(tmp_path, provider)
    payload, _ = _input(service, concept)
    normal_path = "/api/combat-designer/ai/generation-runs"
    app = create_app(combat_designer_service=service, database_path=service.database_path)
    with TestClient(app, client=("127.0.0.1", 49201)) as client:
        assert client.post(RUNS_PATH, json=payload).status_code == 404
        run = _start(client, {**payload, "stop_after_stage": "skill_mechanics"}, path=normal_path)

    assert run["status"] == "SUCCEEDED" and run["model"] == "deepseek-flash", run["error"]
    assert "decomposition_audit" not in run
    assert run["provider_transport_budget"]["used"] == len(provider.requests) == 1


def test_b3_enforces_canon_identity_even_for_a_design_proposal(tmp_path):
    concept, blueprint = _independent_slots(has_r=False)
    data = concept.model_dump(mode="json")
    data["combat_identity"]["element"] = "kinetic"
    concept = CombatSkillKitConceptIRV2.model_validate(data)
    provider = _fake(
        _planning_response(concept, blueprint),
        *(
            _group_response(concept, blueprint, slot)
            if index == len([name for name in blueprint["skills"] if name != "r"])
            else _group(blueprint, slot)
            for index, slot in enumerate(
                [name for name in blueprint["skills"] if name != "r"], 1
            )
        ),
    )
    with _isolated(tmp_path, concept, provider) as (client, payload, _):
        run = _start(client, payload)
    assert _event(run, "B3", "FAILED")["reason_code"] == "CONFIRMED_IDENTITY_CHANGED"
    assert run["decomposition_result"] == "INVALID_MECHANICS" and run["final_kit"] is None


def _saved_mahiru_dependency_fixture():
    supplied = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not supplied:
        pytest.skip("Set V6_STAGE_B_REFERENCE_SNAPSHOT to the existing offline SQLite backup")
    source = read_stage_a_reference(Path(supplied))
    concept = source["concept"]
    assert source["stage_a_sha256"] == (
        "d4268188d4a5b41c8a3269a1113ffb44d37bba87f83229b77825c23ddbcf2b3e"
    )

    _, blueprint = _independent_slots(has_r=False)
    resource = {"namespace": "resource", "id": "echo_count"}
    mark = {"namespace": "state", "id": "echo_mark"}
    blueprint["states"] = [
        {"state": mark, "name": "回响标记", "purpose": "折返点留下的回响", "lifecycle": "timed"}
    ]
    blueprint["skills"]["e"]["actions"] = [
        {
            "kind": "resource_gain",
            "resource": resource,
            "target": "self",
            "trigger_text": "E 到达折返点后登记回响储备",
            "timing_intent": None,
            "runtime_gap": "Runtime 无折返点事件对应的回响储备登记。",
        },
        {
            "kind": "resource_spend",
            "resource": resource,
            "target": "self",
            "trigger_text": "纸牌穿过原有回响时",
            "timing_intent": None,
            "runtime_gap": "缺少弹道交叉结算，立即消耗或等待聚敌的选择保留。",
        },
        {
            "kind": "state_apply",
            "state": mark,
            "state_operation": "create",
            "target": "enemy",
            "trigger_text": "纸牌到达折返点时",
            "timing_intent": None,
            "runtime_gap": "Runtime 无折返点事件。",
        },
        {
            "kind": "state_consume",
            "state": mark,
            "state_operation": "consume_on_direct_hit",
            "target": "enemy",
            "trigger_text": "E 穿过原有回响后消费标记",
            "timing_intent": None,
            "runtime_gap": "Runtime 无弹道与回响交叉判断。",
        },
    ]
    blueprint["skills"]["passive"]["actions"] = [
        {
            "kind": "trigger",
            "target": "enemy",
            "timing_intent": None,
            "trigger_text": "纸牌经过回响后分裂",
            "runtime_gap": "没有独立分裂弹道及分别命中。",
        }
    ]
    blueprint["skills"]["q"]["actions"] = [
        {
            "kind": "damage",
            "target": "all_enemies",
            "unit": "percent_atk",
            "trigger_text": "回响折返纸牌独立命中",
            "timing_intent": None,
            "runtime_gap": "缺少独立延迟折返事件。",
        },
    ]
    plan = _planning_response(concept, blueprint)
    planned = {(row["slot"], row["kind"]): row for row in plan["events"]}
    foldback = planned["e", "state_apply"]
    split = planned["passive", "trigger"]
    gaps = {row["event_id"]: row for row in plan["runtime_gaps"]}
    for row, gap_id in (
        (foldback, "delayed_foldback"),
        (split, "independent_split_projectile"),
    ):
        row["runtime_gap_id"] = gap_id
        gaps[row["event_id"]]["gap_id"] = gap_id
    support_id = planned["support", "team_followup"]["event_id"]
    immediate = [
        foldback["event_id"],
        planned["e", "resource_gain"]["event_id"],
        planned["e", "state_consume"]["event_id"],
        planned["e", "resource_spend"]["event_id"],
        split["event_id"],
    ]
    delayed = [*immediate[:2], support_id, *immediate[2:]]
    for branch, path, slots in zip(
        plan["decision_branches"],
        (immediate, delayed),
        (["e", "passive"], ["e", "support", "passive"]),
        strict=True,
    ):
        branch.update(event_path=path, window_state_id="echo_mark", skill_slots=slots)
        for before, after in zip(path, path[1:]):
            edge = {"before_event_id": before, "after_event_id": after}
            if edge not in plan["event_order"]:
                plan["event_order"].append(edge)
    return concept, blueprint, plan


def test_saved_mahiru_stage_a_keeps_both_projectile_gaps(tmp_path):
    concept, blueprint, plan = _saved_mahiru_dependency_fixture()
    digest = _content_sha256(concept.model_dump(mode="json"))
    # An explicit wait path now joins Support to the echo dependency component.
    groups = [["basic_attack"], ["passive", "e", "q", "support"]]
    provider = _fake(
        plan,
        *(
            _group_response(concept, blueprint, *slots)
            if index == len(groups)
            else _group(blueprint, *slots)
            for index, slots in enumerate(groups, 1)
        ),
    )
    with _isolated(tmp_path, concept, provider, fixture_identity=concept.combat_identity) as (
        client,
        payload,
        _,
    ):
        result = _start(client, payload)

    assert result["decomposition_result"] == "DESIGN_PROPOSAL_WITH_GAPS", json.dumps(
        result["decomposition_audit"][-1], ensure_ascii=False
    )
    assert result["final_kit"] is None
    assert _event(result, "SCHEDULE", "READY")["groups"] == groups
    assert result["provider_transport_budget"]["used"] == len(provider.requests) == 3
    phases = _phases(provider)
    Draft202012Validator(phases[0]["b1_schema"]).validate(plan)
    assert phases[0]["stage_a_plan_requirements"]["frozen_echo"]["foldback_gap"]["gap_id"] == (
        "delayed_foldback"
    )
    assert phases[2]["group_plan"]["decision_branches"] == plan["decision_branches"]
    b1 = _event(result, "B1", "PASSED")["plan"]
    assert b1["stage_a_sha256"] == digest
    branches = b1["decision_branches"]
    assert [branch["choice_action"] for branch in branches] == [
        choice.action for choice in concept.player_decision.alternatives
    ]
    assert [branch["expected_battle_benefit"] for branch in branches] == [
        choice.consequence for choice in concept.player_decision.alternatives
    ]
    echo_path = next(
        item
        for item in b1["lightweight_plan"]["resource_paths"]
        if item["resource_id"] == "echo_count"
    )
    assert echo_path["producer_event_ids"] and echo_path["consumer_event_ids"]
    state = next(
        item
        for item in b1["lightweight_plan"]["states"]
        if item["state_id"] == "echo_mark"
    )
    assert state["creator_event_ids"] and state["consumer_event_ids"]
    creator, = state["creator_event_ids"]
    consumer, = state["consumer_event_ids"]
    assert all(
        branch["event_path"].index(creator) < branch["event_path"].index(consumer)
        for branch in branches
    )
    b3 = _event(result, "B3", "PASSED")["runtime"]
    assert {gap["field_path"] for gap in b3["capability_gaps"]} >= {
        "skills.passive.actions[0].timing_intent",
        "skills.q.actions[0].timing_intent",
    }


@pytest.mark.parametrize(
    ("fault", "rule"),
    [
        ("r_spend", "RESOURCE_SPEND_SLOT_UNSUPPORTED"),
        ("uncatalogued_spend", "RESOURCE_EVENT_PATH_NOT_DECLARED"),
        ("uncatalogued_creator", "STATE_EVENT_PATH_NOT_DECLARED"),
        ("gain_outside_branch", "ECHO_GAIN_BEFORE_SPEND_REQUIRED"),
        ("window", "ECHO_TIMED_FOLDBACK_WINDOW_REQUIRED"),
        ("mapped_foldback", "ECHO_FOLDBACK_GAP_REQUIRED"),
        ("mapped_split", "ECHO_INDEPENDENT_SPLIT_GAP_REQUIRED"),
        ("missing_window", "ECHO_TIMED_FOLDBACK_WINDOW_REQUIRED"),
        ("unlinked_event", "DECISION_EVENT_PATH_INCOMPLETE"),
        ("same_paths", "ECHO_TIMING_CHOICE_NOT_DISTINCT"),
    ],
)
def test_saved_mahiru_rejects_plans_that_cannot_freeze_the_tradeoff(fault, rule):
    concept, _, plan = _saved_mahiru_dependency_fixture()
    events = {row["event_id"]: row for row in plan["events"]}
    if fault == "r_spend":
        plan["skill_roles"]["r"] = {
            **deepcopy(plan["skill_roles"]["e"]),
            "mode_constraints": [],
        }
        event_id = plan["resource_paths"][0]["consumer_event_ids"][0]
        events[event_id]["slot"] = "r"
    elif fault == "uncatalogued_spend":
        spend_id = plan["resource_paths"][0]["consumer_event_ids"][0]
        plan["events"].append({
            **events[spend_id],
            "event_id": "evt_unlisted_spend",
            "timing_intent": "direct_hit",
            "runtime_gap_id": None,
        })
    elif fault == "uncatalogued_creator":
        creator = events[plan["states"][0]["creator_event_ids"][0]]
        plan["events"].append({
            **creator,
            "event_id": "evt_unlisted_creator",
            "timing_intent": "activation",
            "runtime_gap_id": None,
        })
    elif fault == "gain_outside_branch":
        gain_id = plan["resource_paths"][0]["producer_event_ids"][0]
        plan["decision_branches"][0]["event_path"].remove(gain_id)
    elif fault == "window":
        plan["states"][0].update(lifecycle="event_bound", expires_on_intent="state_consumed")
    elif fault in {"mapped_foldback", "mapped_split"}:
        gap_id = "delayed_foldback" if fault == "mapped_foldback" else "independent_split_projectile"
        gap = next(row for row in plan["runtime_gaps"] if row["gap_id"] == gap_id)
        event = events[gap["event_id"]]
        event["runtime_gap_id"] = None
        event["timing_intent"] = "activation" if fault == "mapped_foldback" else "next_actor_direct_hit"
        plan["runtime_gaps"].remove(gap)
    elif fault == "missing_window":
        plan["decision_branches"][0]["window_state_id"] = None
    elif fault == "unlinked_event":
        path = plan["decision_branches"][1]["event_path"]
        plan["event_order"].remove({"before_event_id": path[1], "after_event_id": path[2]})
    elif fault == "same_paths":
        plan["decision_branches"][1]["event_path"] = plan["decision_branches"][0]["event_path"]

    prepared, _, issues = decomposition_api._lightweight_stage_b_plan(concept, plan)
    assert prepared is None
    assert rule in {item["rule_code"] for item in issues}
    if fault in {"r_spend", "missing_window", "mapped_foldback", "mapped_split"}:
        schema = decomposition_api._b1_schema(concept, decomposition_api._plan_event_rules(concept))
        assert not Draft202012Validator(schema).is_valid(plan)


@pytest.mark.parametrize("model_id", ["deepseek-flash", "deepseek-v4-pro"])
def test_b1_experiment_reuses_frozen_stage_a_and_stops_after_one_live_adapter_call(
    tmp_path, monkeypatch, model_id
):
    concept, blueprint = _fixture()
    response = _planning_response(concept, blueprint)
    provider = _fake(response)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    snapshot = _write_stage_a_snapshot(tmp_path, concept)
    snapshot_before = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    artifact_store = StageResponseArtifactStore(
        scratch / "artifacts", TestArtifactProtector()
    )
    world = build_synthetic_combat_world(tmp_path / "world")
    world_adapter = LocalCombatWorldAdapter(root=world)
    provider_resolutions = []

    def resolve_provider(model_id):
        provider_resolutions.append(model_id)
        return _provider_configuration(model_id)

    constructed_clients = []

    def fake_http_client(**kwargs):
        constructed_clients.append(kwargs)
        return provider

    monkeypatch.setattr(decomposition_api, "OpenAIChatClient", fake_http_client)
    app = create_isolated_app(
        scratch,
        fake_provider=FakeProvider([]),
        world_adapter=world_adapter,
        artifact_store=artifact_store,
        stage_a_snapshot=snapshot,
        allow_live_provider_experiments=True,
        live_provider_resolver=resolve_provider,
    )
    payload = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": model_id,
        "stop_after_stage": "B1",
        "enable_live_provider": True,
    }

    with _loopback_client(app) as client:
        run = _start_b1_experiment(client, payload)
        second = client.post(B1_EXPERIMENT_PATH, json=payload)

    assert second.status_code == 409
    assert provider_resolutions == [model_id]
    assert len(provider.requests) == len(constructed_clients) == 1
    assert constructed_clients[0]["provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
    provenance = next(
        item
        for item in app.state.combat_designer._load_generation_run(run["run_id"]).audits
        if item.get("attempt_kind") == "REUSED_CORE_CONCEPT"
    )
    assert run["run_id"] != STAGE_A_RUN
    assert provenance["source_run_id"] == STAGE_A_RUN
    assert provenance["source_provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
    assert provenance["source_model"] == DEEPSEEK_OFFICIAL_MODEL_ID
    assert provenance["target_provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
    assert provenance["target_model"] == model_id
    assert provenance["target_operation"] == (
        DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION
        if model_id == DEEPSEEK_V4_PRO_MODEL_ID
        else "skill_generation"
    )
    assert run["status"] == "SUCCEEDED"
    assert run["model"] == model_id
    assert run["decomposition_result"] == "B1_PLAN_VALIDATED"
    assert run["skill_proposal"] is None and run["final_kit"] is None
    assert run["provider_transport_budget"]["used"] == 1
    assert run["provider_transport_budget"]["remaining"] == 5
    assert run["provider_transport_budget"]["retries"] == 0
    assert _event(run, "B1_ONLY", "SUCCEEDED")["b2_dispatch"] == "DISABLED"
    assert _event(run, "B1_ONLY_SCHEDULE", "READY")["b2"] == 0
    assert _event(run, "B1_ONLY_SCHEDULE", "READY")["b3"] == 0
    b1_prompt = _phases(provider)[0]
    assert b1_prompt["phase"] == "B1"
    assert b1_prompt["b1_schema"]["title"] == "_B1DependencyPlan"
    assert provider.requests[0]["model"] == model_id

    received = _event(run, "B1", "RESPONSE_RECEIVED")
    assert received["invocation"]["response_contract"] == "combat_skillkit_dependency_plan_v1"
    assert received["invocation"]["retry_count"] == 0
    assert received["invocation"]["finish_reason"] == "stop"
    assert received["invocation"]["latency_ms"] >= 0
    metrics = _event(run, "B1", "PASSED")["contract_metrics"]
    assert metrics["input_token_usage"] == 1250
    assert metrics["output_token_usage"] == 600
    assert metrics["total_token_usage"] == 1850
    artifact_reference = received["response_artifact"]
    assert artifact_reference["diagnostic_artifact_status"] == "AVAILABLE"
    stored = artifact_store.load(
        artifact_reference["diagnostic_artifact_id"], expected_run_id=run["run_id"]
    )
    assert stored["structured_output"] == response
    assert stored["raw_response"] == json.dumps(response, ensure_ascii=False)
    assert stored["usage"] == {
        "input_tokens": 1250,
        "output_tokens": 600,
        "total_tokens": 1850,
    }
    assert stored["finish_reason"] == "stop"
    assert "offline-test-secret" not in json.dumps(run, ensure_ascii=False)
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == snapshot_before


@pytest.mark.parametrize(
    ("case", "expected_result", "expected_question"),
    [
        ("valid", "READY_FOR_B2", None),
        ("missing_moment", "NEEDS_DECISION", "MOMENT_UNRESOLVED"),
        ("resource_owner", "NEEDS_DECISION", "RESOURCE_OWNER_CONFLICT"),
        ("incomplete_choice", "NEEDS_DECISION", "STAGE_A_CHOICES_UNALIGNED"),
        ("state_expiry", "NEEDS_DECISION", "STATE_EXPIRY_ORDER_UNRESOLVED"),
        ("missing_support_coordination", "NEEDS_DECISION", "SUPPORT_COORDINATION_UNRESOLVED"),
        ("runtime_gap", "READY_FOR_B2_WITH_GAPS", None),
        ("duplicate_feature_ref", "FAILED", "MECHANISM_INTENT_SCHEMA_INVALID"),
        ("assist_state_ref", "FAILED", "MECHANISM_INTENT_SCHEMA_INVALID"),
        (
            "choice_cost_mismatch",
            "NEEDS_DECISION",
            "STAGE_A_OPPORTUNITY_COST_REFERENCE_MISMATCH",
        ),
        ("schema_invalid", "FAILED", "MECHANISM_INTENT_SCHEMA_INVALID"),
    ],
)
def test_mechanism_intent_b1_adapter_maps_once_and_preserves_source_provenance(
    tmp_path, monkeypatch, case, expected_result, expected_question
):
    """Fake responses exercise the adapter; they are not model-quality evidence."""
    from test_combat_stage_b_intent_prototype import _authored_control_v2

    concept, _ = _fixture()
    intent = None
    if case == "choice_cost_mismatch":
        from test_combat_stage_b_intent_prototype import _authored_choice_binding_control

        concept, intent = _authored_choice_binding_control(concept)
    if case == "incomplete_choice":
        stage_a = concept.model_dump(mode="json")
        stage_a["player_decision"] = {
            "decision_point": "选择兑现时机",
            "failure_case": "等待或立即兑现的价值随目标与支援状态变化。",
            "alternatives": [
                {
                    "action": "立即兑现",
                    "opportunity_cost": "放弃之后出现的更好目标",
                    "consequence": "快速结算当前收益",
                },
                {
                    "action": "等待协击",
                    "opportunity_cost": "等待期间失去即时输出",
                    "consequence": "等待队友切入后提升覆盖",
                },
            ],
        }
        concept = CombatSkillKitConceptIRV2.model_validate(stage_a)

    intent = intent or _authored_control_v2(concept)
    if case == "missing_moment":
        intent["effects"][1]["when"] = None
    elif case == "resource_owner":
        intent["effects"][0]["slot"] = "support"
    elif case == "state_expiry":
        intent["effects"][2]["when"] = "cast"
        intent["states"][0].update(lifetime="event_bound", ends_when="cast")
    elif case == "missing_support_coordination":
        intent["effects"][-1].pop("benefit")
    elif case == "runtime_gap":
        intent["effects"].append(
            {
                "effect_ref": "runtime_gap",
                "slot": "passive",
                "effect": "strike",
                "when": "split_impact",
                "text": "分裂弹道各自命中",
                "resource_ref": None,
                "state_ref": None,
                "recipient": "all_enemies",
                "gap": "Runtime 尚无独立弹道和子命中回调。",
                "feature_refs": [],
            }
        )
    elif case == "duplicate_feature_ref":
        from scripts.stage_b_decomposition_api import _stage_a_intent_bindings

        feature_ref = _stage_a_intent_bindings(concept)["features"][0]["feature_ref"]
        intent["effects"][0]["feature_refs"] = [feature_ref, feature_ref]
    elif case == "assist_state_ref":
        support = next(effect for effect in intent["effects"] if effect["effect"] == "assist")
        support["state_ref"] = intent["states"][0]["state_ref"]
    elif case == "choice_cost_mismatch":
        from scripts.stage_b_decomposition_api import _stage_a_intent_bindings

        choices = _stage_a_intent_bindings(concept)["choices"]
        intent["choices"][0]["opportunity_cost_ref"] = choices[1]["opportunity_cost_ref"]
        intent["choices"][0]["risk"]["consequence"] = choices[1]["opportunity_cost"]
    elif case == "schema_invalid":
        intent["model_authored_event_id"] = "must_not_be_accepted"
    response = json.dumps(intent, ensure_ascii=False)
    provider = FakeProvider([(response, "stop")])
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    snapshot = _write_stage_a_snapshot(tmp_path, concept)
    artifact_store = StageResponseArtifactStore(
        scratch / "artifacts", TestArtifactProtector()
    )
    world = build_synthetic_combat_world(tmp_path / "world")
    monkeypatch.setattr(decomposition_api, "OpenAIChatClient", lambda **_kwargs: provider)
    app = create_isolated_app(
        scratch,
        fake_provider=FakeProvider([]),
        world_adapter=LocalCombatWorldAdapter(root=world),
        artifact_store=artifact_store,
        stage_a_snapshot=snapshot,
        allow_live_provider_experiments=True,
        live_provider_resolver=lambda model_id: _provider_configuration(model_id),
    )
    payload = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": "deepseek-flash",
        "stop_after_stage": "B1",
        "enable_live_provider": True,
        "b1_output_mode": "mechanism_intent",
    }

    with _loopback_client(app) as client:
        run = _start_b1_experiment(client, payload)

    schema_invalid_cases = {
        "schema_invalid",
        "duplicate_feature_ref",
        "assist_state_ref",
    }
    expected_run_status = "FAILED" if case in schema_invalid_cases else "SUCCEEDED"
    assert run["status"] == expected_run_status, run.get("error") or run["decomposition_audit"]
    if case in schema_invalid_cases:
        assert run["error"]["reason_code"] == expected_question
        assert not any(
            item["phase"] == "B1_INTENT_MAPPING" for item in run["decomposition_audit"]
        )
    else:
        assert run["decomposition_result"] == expected_result
    assert run["skill_proposal"] is None and run["final_kit"] is None
    assert run["provider_transport_budget"]["used"] == 1
    assert run["provider_transport_budget"]["retries"] == 0
    assert len(provider.requests) == 1
    assert not any(
        item["phase"] in {"B2", "B3"}
        for item in run["decomposition_audit"]
    )
    if case in schema_invalid_cases:
        assert not any(
            item["phase"] == "B1_ONLY_SCHEDULE" for item in run["decomposition_audit"]
        )
    else:
        assert _event(run, "B1_ONLY_SCHEDULE", "READY")["b2"] == 0
        assert _event(run, "B1_ONLY_SCHEDULE", "READY")["b3"] == 0

    if case not in schema_invalid_cases:
        mapping_event = _event(run, "B1_INTENT_MAPPING", "COMPLETED")
        assert mapping_event["result"] == expected_result
        assert mapping_event["response_contract"] == COMBAT_SKILLKIT_MECHANISM_INTENT_V2
        assert mapping_event["source_stage_a"]["run_id"] == STAGE_A_RUN
        assert mapping_event["model_intent_sha256"]
        assert mapping_event["event_mapping"]["resource_binding_provenance"]
        assert mapping_event["event_mapping"]["feature_binding_provenance"]
        assert mapping_event["event_mapping"]["state_binding_provenance"]
        assert mapping_event["planning_item_sources"]["resource_permissions"][
            "authoritative_input"
        ] == "frozen_bindings.resources"
        assert mapping_event["prompt_metrics"]["schema_bytes"] > 0
        if expected_question:
            assert mapping_event["mapped_plan"] is None
            assert expected_question in {
                item["code"] for item in mapping_event["event_mapping"]["questions"]
            }
        else:
            assert mapping_event["event_mapping"]["question_count"] == 0
            assert mapping_event["event_mapping"]["invalid_event_indices"] == []
        if case == "runtime_gap":
            assert mapping_event["event_mapping"]["runtime_gap_event_count"] == 1
            assert "independent_split_projectiles" in mapping_event["event_mapping"][
                "runtime_gap_capabilities"
            ]
            provenance, = mapping_event["event_mapping"]["runtime_gap_provenance"]
            assert provenance["source"] == "model_declared"
            assert provenance["effect_path"] == "effects[8]"

    request = provider.requests[0]
    assert request["response_contract"]["name"] == COMBAT_SKILLKIT_MECHANISM_INTENT_V2
    system_content = request["messages"][0]["content"]
    schema_marker = "Authoritative JSON Schema for the root response:\n"
    assert schema_marker in system_content
    request_schema = json.loads(system_content.split(schema_marker, 1)[1])
    assert request_schema == dict(
        decomposition_api.response_contract_for(COMBAT_SKILLKIT_MECHANISM_INTENT_V2).json_schema
    )
    assert request_schema["properties"]["schema_version"]["const"] == (
        COMBAT_SKILLKIT_MECHANISM_INTENT_V2
    )
    assert "event_id" not in json.dumps(request_schema)
    assert "uniqueItems" in json.dumps(request_schema)
    assert "opportunity_cost_ref" in json.dumps(request_schema)
    assert "同一 frozen_bindings.choices" in system_content
    assert "risk.consequence" in system_content
    user_payload = json.loads(
        next(message["content"] for message in request["messages"] if message["role"] == "user")
    )
    assert set(user_payload) == {
        "contract",
        "source_stage_a",
        "original_brief",
        "confirmed_stage_a",
        "frozen_constraints",
        "frozen_bindings",
        "skill_slots",
        "spatial_gap_moments",
    }
    frozen_bindings = user_payload["frozen_bindings"]
    assert {row["resource_id"] for row in frozen_bindings["resources"]} == {
        item.resource_id for item in concept.resources
    }
    assert {row["feature_id"] for row in frozen_bindings["features"]} == set(
        concept.core_mechanic.mechanic_features
    )
    assert all(row["opportunity_cost_ref"] for row in frozen_bindings["choices"])
    assert len({row["opportunity_cost_ref"] for row in frozen_bindings["choices"]}) == len(
        frozen_bindings["choices"]
    )
    assert all("resource_id" not in row for row in intent["effects"])
    assert all("on" not in row for row in intent["effects"])
    assert all("action" not in row for row in intent["choices"])
    assert all(
        set(step) == {"effect_ref"}
        for choice in intent["choices"]
        for step in choice["steps"]
    )
    assert "character_creative_context" not in user_payload
    response_event = _event(run, "B1", "RESPONSE_RECEIVED")
    assert response_event["invocation"]["response_contract"] == (
        COMBAT_SKILLKIT_MECHANISM_INTENT_V2
    )
    assert request["max_output_tokens"] == response_event["invocation"]["output_token_budget"]
    artifact_reference = response_event["response_artifact"]
    stored = artifact_store.load(
        artifact_reference["diagnostic_artifact_id"], expected_run_id=run["run_id"]
    )
    assert stored["structured_output"] == intent
    assert stored["raw_response"] == response
    assert response_event["invocation"]["usage"]["input_tokens"] == 1250
    assert response_event["invocation"]["usage"]["output_tokens"] == 600
    if case == "schema_invalid":
        assert run["provider_response_artifact"]["status"] == "AVAILABLE"
        assert run["provider_response_artifact"]["artifact_id"] == (
            artifact_reference["diagnostic_artifact_id"]
        )
        assert run["error"]["details"]["provider_response_artifact_status"] == "AVAILABLE"
        assert "diagnostic_artifact_status" not in run["error"]["details"]


@pytest.mark.private_canon
@pytest.mark.parametrize("missing_design_intent", [False, True])
def test_exact_mahiru_stage_a_builds_mechanism_intent_request(
    tmp_path, monkeypatch, missing_design_intent
):
    """Use the immutable backup, so the Mahiru-specific code really runs."""
    from test_combat_stage_b_intent_prototype import _authored_echo_control_v2

    supplied = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not supplied:
        pytest.skip("Set V6_STAGE_B_REFERENCE_SNAPSHOT to the existing offline SQLite backup")
    snapshot = Path(supplied)
    before = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    source = read_stage_a_reference(snapshot)
    assert source["stage_a_sha256"] == (
        "d4268188d4a5b41c8a3269a1113ffb44d37bba87f83229b77825c23ddbcf2b3e"
    )
    intent = _authored_echo_control_v2(source["concept"])
    provider = _fake(intent)
    monkeypatch.setattr(decomposition_api, "OpenAIChatClient", lambda **_kwargs: provider)
    if missing_design_intent:
        requirements_for = decomposition_api._stage_a_plan_requirements

        def incomplete_requirements(concept):
            requirements = requirements_for(concept)
            requirements["frozen_echo"]["foldback_gap"].pop("design_intent")
            return requirements

        monkeypatch.setattr(decomposition_api, "_stage_a_plan_requirements", incomplete_requirements)

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    artifacts = StageResponseArtifactStore(scratch / "artifacts", TestArtifactProtector())
    app = create_isolated_app(
        scratch,
        fake_provider=FakeProvider([]),
        world_adapter=LocalCombatWorldAdapter(root=build_synthetic_combat_world(tmp_path / "world")),
        artifact_store=artifacts,
        stage_a_snapshot=snapshot,
        allow_live_provider_experiments=True,
        live_provider_resolver=_provider_configuration,
    )
    request = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": "deepseek-flash",
        "stop_after_stage": "B1",
        "enable_live_provider": True,
        "b1_output_mode": "mechanism_intent",
    }
    with _loopback_client(app) as client:
        run = _start_b1_experiment(client, request)
        duplicate = client.post(B1_EXPERIMENT_PATH, json=request)
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == before
    assert duplicate.status_code == 409
    assert not any(item["phase"] in {"B2", "B3"} for item in run["decomposition_audit"])
    if missing_design_intent:
        assert not provider.requests
        assert run["status"] == "FAILED"
        assert run["error"]["reason_code"] == "MECHANISM_INTENT_STAGE_A_CONTRACT_INCOMPLETE"
        assert _event(run, "B1", "FAILED")["issues"] == [
            {
                "field_path": "frozen_echo.foldback_gap.design_intent",
                "rule_code": "STAGE_A_DESIGN_INTENT_REQUIRED",
            }
        ]
        return

    assert len(provider.requests) == run["provider_transport_budget"]["used"] == 1
    assert run["provider_transport_budget"]["retries"] == 0
    assert run["decomposition_result"] == "READY_FOR_B2_WITH_GAPS", run["decomposition_audit"]
    assert run["skill_proposal"] is None and run["final_kit"] is None
    messages = provider.requests[0]["messages"]
    assert "when=null" in messages[0]["content"] and "NEEDS_DECISION" in messages[0]["content"]
    payload = json.loads(next(message["content"] for message in messages if message["role"] == "user"))
    assert payload["source_stage_a"] == {"run_id": STAGE_A_RUN, "sha256": source["stage_a_sha256"]}
    assert {row["feature_id"] for row in payload["frozen_bindings"]["features"]} == set(
        source["concept"].core_mechanic.mechanic_features
    )
    echo = payload["frozen_constraints"]["frozen_echo"]
    assert "折返点" in echo["foldback_gap"]
    assert "分别命中" in echo["split_gap"]
    assert payload["confirmed_stage_a"]["player_decision"] == (
        source["concept"].player_decision.model_dump(mode="json")
    )
    mapping = _event(run, "B1_INTENT_MAPPING", "COMPLETED")
    plan = mapping["mapped_plan"]
    immediate, wait = plan["decision_branches"]
    assert immediate["window_state_id"] == wait["window_state_id"] == "echo_mark"
    by_id = {event["event_id"]: event for event in plan["events"]}
    assert all(by_id[ref]["timing_intent"] != "support_entry" for ref in immediate["event_path"])
    assert any(by_id[ref]["timing_intent"] == "support_entry" for ref in wait["event_path"])
    for branch in (immediate, wait):
        assert by_id[branch["event_path"][0]]["runtime_gap_id"] == "delayed_foldback"
        assert by_id[branch["event_path"][-1]]["runtime_gap_id"] == "independent_split_projectile"
    foldback_gap, = [
        item for item in mapping["event_mapping"]["runtime_gap_provenance"]
        if item.get("source_ref") == "gap_1"
    ]
    assert foldback_gap["source"] == "stage_a_frozen_binding"
    assert foldback_gap["effect_path"] == "effects[0]"
    synergy_binding, = mapping["event_mapping"]["team_synergy_binding_provenance"]
    assert synergy_binding["team_synergy_ref"] == "team_synergy_1"
    assert synergy_binding["effect_refs"]
    assert synergy_binding["source_effect"] == source["concept"].team_synergy.effect
    assert synergy_binding["source_limitation"] == source["concept"].team_synergy.limitation
    assert {
        item["source_opportunity_cost"]
        for item in mapping["event_mapping"]["choice_binding_provenance"]
    } == {
        choice.opportunity_cost for choice in source["concept"].player_decision.alternatives
    }
    source_choices = {
        item["choice_ref"]: item["action"]
        for item in decomposition_api._stage_a_intent_bindings(source["concept"])["choices"]
    }
    source_cost_refs = {
        item["choice_ref"]: item["opportunity_cost_ref"]
        for item in decomposition_api._stage_a_intent_bindings(source["concept"])["choices"]
    }
    assert all(
        item["opportunity_cost_ref"] == source_cost_refs[item["choice_ref"]]
        for item in mapping["event_mapping"]["choice_binding_provenance"]
    )
    assert mapping["decision_risks"] == [
        {
            "action": source_choices[choice["choice_ref"]],
            "window": choice["window_state_ref"],
            **choice["risk"],
        }
        for choice in intent["choices"]
    ]
    assert mapping["decision_risks"][1]["kind"] == "window_expires"
    assert _event(run, "B1_ONLY", "SUCCEEDED")["automatic_repair"] == "DISABLED"
    stored = artifacts.load(mapping["response_artifact_id"], expected_run_id=run["run_id"])
    assert stored["structured_output"] == intent


@pytest.mark.private_canon
@pytest.mark.parametrize(
    ("case", "expected_field_or_code"),
    [
        ("hermes_b1_duplicate_feature_ref", "effects[0].feature_refs"),
        ("hermes_b1_duplicate_team_synergy_ref", "effects[5].team_synergy_refs"),
        ("hermes_b2_assist_state_ref", "effects[5].state_ref"),
        ("hermes_b2_observe_state_ref", "effects[6].state_ref"),
        ("hermes_b3_missing_cost_binding", "choices[0].opportunity_cost_ref"),
        (
            "hermes_b3_cross_choice_cost_binding",
            "STAGE_A_OPPORTUNITY_COST_REFERENCE_MISMATCH",
        ),
    ],
)
def test_exact_mahiru_v2_binding_negative_controls_stop_before_b2(
    tmp_path, monkeypatch, case, expected_field_or_code
):
    """Replay the Hermes B1/B2/B3 defects through exact Stage A and a Fake Provider."""
    from test_combat_stage_b_intent_prototype import _authored_echo_control_v2

    supplied = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not supplied:
        pytest.skip("Set V6_STAGE_B_REFERENCE_SNAPSHOT to the existing offline SQLite backup")
    snapshot = Path(supplied)
    snapshot_before = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    source = read_stage_a_reference(snapshot)
    concept = source["concept"]
    bindings = decomposition_api._stage_a_intent_bindings(concept)
    intent = _authored_echo_control_v2(concept)

    if case == "hermes_b1_duplicate_feature_ref":
        feature_ref = bindings["features"][0]["feature_ref"]
        intent["effects"][0]["feature_refs"] = [feature_ref, feature_ref]
    elif case == "hermes_b1_duplicate_team_synergy_ref":
        synergy_ref = bindings["team_synergies"][0]["team_synergy_ref"]
        intent["effects"][5]["team_synergy_refs"] = [synergy_ref, synergy_ref]
    elif case == "hermes_b2_assist_state_ref":
        support = next(effect for effect in intent["effects"] if effect["effect"] == "assist")
        support["state_ref"] = intent["states"][0]["state_ref"]
    elif case == "hermes_b2_observe_state_ref":
        observation = next(effect for effect in intent["effects"] if effect["effect"] == "observe")
        observation["state_ref"] = intent["states"][0]["state_ref"]
    elif case == "hermes_b3_missing_cost_binding":
        intent["choices"][0]["risk"]["consequence"] = bindings["choices"][1][
            "opportunity_cost"
        ]
        intent["choices"][0].pop("opportunity_cost_ref")
    else:
        intent["choices"][0]["opportunity_cost_ref"] = bindings["choices"][1][
            "opportunity_cost_ref"
        ]
        intent["choices"][0]["risk"]["consequence"] = bindings["choices"][1][
            "opportunity_cost"
        ]

    response = json.dumps(intent, ensure_ascii=False)
    provider = FakeProvider([(response, "stop")])
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    artifact_store = StageResponseArtifactStore(
        scratch / "artifacts", TestArtifactProtector()
    )
    app = create_isolated_app(
        scratch,
        fake_provider=FakeProvider([]),
        world_adapter=LocalCombatWorldAdapter(
            root=build_synthetic_combat_world(tmp_path / "world")
        ),
        artifact_store=artifact_store,
        stage_a_snapshot=snapshot,
        allow_live_provider_experiments=True,
        live_provider_resolver=_provider_configuration,
    )
    monkeypatch.setattr(decomposition_api, "OpenAIChatClient", lambda **_kwargs: provider)
    request = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": "deepseek-flash",
        "stop_after_stage": "B1",
        "enable_live_provider": True,
        "b1_output_mode": "mechanism_intent",
    }

    with _loopback_client(app) as client:
        run = _start_b1_experiment(client, request)

    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == snapshot_before
    assert len(provider.requests) == run["provider_transport_budget"]["used"] == 1
    assert run["provider_transport_budget"]["retries"] == 0
    assert not any(item["phase"] in {"B2", "B3"} for item in run["decomposition_audit"])
    assert run.get("decomposition_result") != "READY_FOR_B2_WITH_GAPS"
    assert not any(
        item.get("automatic_repair") == "ATTEMPTED"
        or "REPAIR" in str(item.get("phase", ""))
        for item in run["decomposition_audit"]
    )
    schema_invalid_cases = {
        "hermes_b1_duplicate_feature_ref",
        "hermes_b1_duplicate_team_synergy_ref",
        "hermes_b2_assist_state_ref",
        "hermes_b2_observe_state_ref",
        "hermes_b3_missing_cost_binding",
    }
    if case in schema_invalid_cases:
        assert run["status"] == "FAILED"
        assert run["error"]["reason_code"] == "MECHANISM_INTENT_SCHEMA_INVALID"
        failed = _event(run, "B1", "FAILED")
        assert expected_field_or_code in {
            item["field_path"] for item in failed["issues"]
        }
        assert not any(item["phase"] == "B1_ONLY_SCHEDULE" for item in run["decomposition_audit"])
    else:
        assert run["status"] == "SUCCEEDED"
        assert run["decomposition_result"] == "NEEDS_DECISION"
        mapping = _event(run, "B1_INTENT_MAPPING", "COMPLETED")
        assert mapping["mapped_plan"] is None
        assert expected_field_or_code in {
            item["code"] for item in mapping["event_mapping"]["questions"]
        }
        schedule = _event(run, "B1_ONLY_SCHEDULE", "READY")
        assert schedule["b2"] == schedule["b3"] == 0


@pytest.mark.parametrize("model_id", ["deepseek-flash", "deepseek-v4-pro"])
def test_b1_live_route_binds_model_to_its_existing_official_operation(model_id):
    configuration = _provider_configuration(model_id)
    decomposition_api._validate_b1_live_provider_configuration(configuration, model_id)
    expected_operation = (
        DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION
        if model_id == DEEPSEEK_V4_PRO_MODEL_ID
        else "skill_generation"
    )
    assert configuration.route.operation == expected_operation


def test_b1_live_experiment_is_disabled_by_default(tmp_path):
    provider = FakeProvider([])
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    world = build_synthetic_combat_world(tmp_path / "world")
    app = create_isolated_app(
        scratch,
        fake_provider=provider,
        world_adapter=LocalCombatWorldAdapter(root=world),
    )
    payload = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": "deepseek-flash",
        "stop_after_stage": "B1",
        "enable_live_provider": True,
    }
    with TestClient(app, client=("127.0.0.1", 49201)) as client:
        response = client.post(B1_EXPERIMENT_PATH, json=payload)
    assert response.status_code == 403
    assert provider.requests == []
    assert not app.state.combat_designer._live_b1_started


def test_b1_live_experiment_rejects_unconfigured_model_ids(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    provider = FakeProvider([])
    world = build_synthetic_combat_world(tmp_path / "world")
    app = create_isolated_app(
        scratch,
        fake_provider=provider,
        world_adapter=LocalCombatWorldAdapter(root=world),
    )
    payload = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": "deepseek-reasoner",
        "stop_after_stage": "B1",
        "enable_live_provider": True,
    }

    with TestClient(app, client=("127.0.0.1", 49201)) as client:
        response = client.post(B1_EXPERIMENT_PATH, json=payload)

    assert response.status_code == 422
    assert provider.requests == []
    assert not app.state.combat_designer._live_b1_started


def test_b1_source_reader_extracts_stage_a_from_immutable_named_backup(tmp_path):
    concept, _ = _fixture()
    snapshot = _write_stage_a_snapshot(tmp_path, concept)
    before = hashlib.sha256(snapshot.read_bytes()).hexdigest()

    source = read_stage_a_reference(snapshot, STAGE_A_RUN)

    assert source["run_id"] == STAGE_A_RUN
    assert source["provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
    assert source["model"] == DEEPSEEK_OFFICIAL_MODEL_ID
    assert source["concept"].model_dump(mode="json") == concept.model_dump(mode="json")
    assert source["source_fingerprint"] == "test-stage-a-fingerprint"
    assert source["context_sha256"] == _content_sha256(
        {"character_context": source["character_context"], "base_kit": source["base_kit"]}
    )
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == before


def test_b1_provider_resolver_uses_existing_skill_routes_without_exposing_keys():
    calls = []

    class SettingsService:
        def resolve_for_live(self, *, operation):
            calls.append(("live", operation))
            configuration = _provider_configuration(DEEPSEEK_OFFICIAL_MODEL_ID)
            return ResolvedLiveProviderConfiguration(
                configuration.route, api_key=configuration.api_key, source="test"
            )

        def resolve_for_skill_generation_experiment(self, model_id):
            calls.append(("experiment", model_id))
            configuration = _provider_configuration(model_id)
            return ResolvedLiveProviderConfiguration(
                configuration.route, api_key=configuration.api_key, source="test"
            )

    resolver = make_b1_live_provider_resolver(SettingsService())
    flash = resolver(DEEPSEEK_OFFICIAL_MODEL_ID)
    pro = resolver(DEEPSEEK_V4_PRO_MODEL_ID)

    assert calls == [
        ("live", "skill_generation"),
        ("experiment", DEEPSEEK_V4_PRO_MODEL_ID),
    ]
    assert flash.route.model_id == DEEPSEEK_OFFICIAL_MODEL_ID
    assert pro.route.operation == DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION
    assert "offline-test-secret" not in repr(flash)
    assert "offline-test-secret" not in repr(pro)


def test_b1_schema_error_is_saved_and_never_triggers_repair_or_b2(tmp_path, monkeypatch):
    concept, _ = _fixture()
    provider = _fake(
        {"schema_version": "combat_skillkit_mechanic_intent_ir_v1", "skills": {}}
    )
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    snapshot = _write_stage_a_snapshot(tmp_path, concept)
    artifact_store = StageResponseArtifactStore(
        scratch / "artifacts", TestArtifactProtector()
    )
    world = build_synthetic_combat_world(tmp_path / "world")
    monkeypatch.setattr(decomposition_api, "OpenAIChatClient", lambda **_kwargs: provider)
    app = create_isolated_app(
        scratch,
        fake_provider=FakeProvider([]),
        world_adapter=LocalCombatWorldAdapter(root=world),
        artifact_store=artifact_store,
        stage_a_snapshot=snapshot,
        allow_live_provider_experiments=True,
        live_provider_resolver=lambda model_id: _provider_configuration(model_id),
    )
    payload = {
        "reuse_core_from_run_id": STAGE_A_RUN,
        "stage_b_model_experiment": "deepseek-v4-pro",
        "stop_after_stage": "B1",
        "enable_live_provider": True,
    }

    with _loopback_client(app) as client:
        run = _start_b1_experiment(client, payload)

    assert run["status"] == "FAILED"
    assert run["error"]["reason_code"] == "B1_SCHEMA_INVALID"
    assert len(provider.requests) == 1
    assert run["provider_transport_budget"]["used"] == 1
    assert run["provider_transport_budget"]["retries"] == 0
    assert not any(item["phase"] == "B2" for item in run["decomposition_audit"])
    assert not any(item["phase"] == "B1_ONLY" for item in run["decomposition_audit"])
    response_event = _event(run, "B1", "RESPONSE_RECEIVED")
    artifact_reference = response_event["response_artifact"]
    stored = artifact_store.load(
        artifact_reference["diagnostic_artifact_id"], expected_run_id=run["run_id"]
    )
    assert stored["structured_output"]["schema_version"] == "combat_skillkit_mechanic_intent_ir_v1"
    assert response_event["invocation"]["finish_reason"] == "stop"
    assert run["provider_response_artifact"]["status"] == "AVAILABLE"
    assert run["provider_response_artifact"]["artifact_id"] == (
        artifact_reference["diagnostic_artifact_id"]
    )
    assert run["error"]["details"]["provider_response_artifact_status"] == "AVAILABLE"
    assert "diagnostic_artifact_status" not in run["error"]["details"]


@pytest.mark.private_canon
def test_live_flash_b1_artifact_is_rejected_by_the_outbound_event_schema(tmp_path, monkeypatch):
    artifact_value = os.environ.get("V6_STAGE_B_LIVE_B1_ARTIFACT")
    backup_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    if not artifact_value or not backup_value:
        pytest.skip("Set both V6 Stage B artifact and named backup paths for the live B1 replay")
    artifact_file = Path(artifact_value).resolve(strict=True)
    snapshot = Path(backup_value).resolve(strict=True)
    artifact_sha = hashlib.sha256(artifact_file.read_bytes()).hexdigest()
    backup_sha = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    source = read_stage_a_reference(snapshot, STAGE_A_RUN)
    artifact = StageResponseArtifactStore(
        artifact_file.parent, WindowsDPAPISecretProtector()
    ).load(
        artifact_file.stem,
        expected_run_id="c9d11d38f3614feaadb125565f7cf9db",
        preserve_expired=True,
        allow_expired=True,
    )
    raw = artifact["raw_response"]
    reply = json.loads(raw)
    assert reply == artifact["structured_output"]
    assert len(reply["events"]) == 13
    provider = FakeProvider([(raw, artifact["finish_reason"])])
    monkeypatch.setattr(decomposition_api, "OpenAIChatClient", lambda **_kwargs: provider)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    app = create_isolated_app(
        scratch,
        fake_provider=FakeProvider([]),
        world_adapter=LocalCombatWorldAdapter(root=scratch / "world"),
        artifact_store=StageResponseArtifactStore(scratch / "artifacts", TestArtifactProtector()),
        stage_a_snapshot=snapshot,
        allow_live_provider_experiments=True,
        live_provider_resolver=_provider_configuration,
    )
    with TestClient(app, client=("127.0.0.1", 49211)) as client:
        run = _start_b1_experiment(client, {
            "reuse_core_from_run_id": STAGE_A_RUN,
            "stage_b_model_experiment": "deepseek-flash",
            "stop_after_stage": "B1",
            "enable_live_provider": True,
        })

    assert run["error"]["reason_code"] == "B1_SCHEMA_INVALID"
    assert len(provider.requests) == run["provider_transport_budget"]["used"] == 1
    assert run["provider_transport_budget"]["retries"] == 0
    assert not any(event["phase"] in {"B2", "B3"} for event in run["decomposition_audit"])
    assert hashlib.sha256(artifact_file.read_bytes()).hexdigest() == artifact_sha
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == backup_sha
    payload = _phases(provider)[0]
    assert _content_sha256(payload["confirmed_stage_a"]) == source["stage_a_sha256"]
    schema = payload["b1_schema"]
    Draft202012Validator.check_schema(schema)
    issues = list(Draft202012Validator(schema).iter_errors(reply))
    event_indices = {issue.path[1] for issue in issues if len(issue.path) > 1 and issue.path[0] == "events"}
    with pytest.raises(ValidationError) as caught:
        decomposition_api._B1DependencyPlan.model_validate(reply)
    typed_errors = caught.value.errors(include_input=False, include_url=False, include_context=False)
    typed_indices = {entry["loc"][1] for entry in typed_errors if entry["loc"][:1] == ("events",)}
    messages = provider.requests[0]["messages"]
    print(json.dumps({
        "request_chars": {message["role"]: len(message["content"]) for message in messages},
        "schema_bytes": len(decomposition_api._compact_json(schema).encode("utf-8")),
        "wire_failed_events": sorted(event_indices),
        "typed_errors": [{"path": entry["loc"], "message": entry["msg"]} for entry in typed_errors],
    }, ensure_ascii=True))
    assert event_indices == typed_indices == set(range(13))


def _copy_saved_v2_failure_to_scratch(tmp_path):
    snapshot_value = os.environ.get("V6_STAGE_B_REFERENCE_SNAPSHOT")
    artifact_value = os.environ.get("V6_STAGE_B_V2_FAILURE_ARTIFACT")
    if not snapshot_value or not artifact_value:
        pytest.skip("Supply the read-only Stage A backup and saved V2 DPAPI Artifact")
    snapshot = Path(snapshot_value).resolve(strict=True)
    artifact = Path(artifact_value).resolve(strict=True)
    source_scratch = artifact.parent.parent
    source_database = Path(
        os.environ.get("V6_STAGE_B_V2_FAILURE_RUN_DB", source_scratch / "isolated-stage-b.sqlite3")
    ).resolve(strict=True)
    scratch = tmp_path / "saved-v2-isolated-run"
    artifact_directory = scratch / "artifacts"
    artifact_directory.mkdir(parents=True)
    shutil.copy2(source_database, scratch / "isolated-stage-b.sqlite3")
    shutil.copy2(artifact, artifact_directory / artifact.name)
    return snapshot, artifact, source_database, scratch


@pytest.mark.private_canon
def test_saved_v2_revision_api_keeps_original_immutable_and_blocks_partial_handoff(tmp_path):
    snapshot, artifact, source_database, scratch = _copy_saved_v2_failure_to_scratch(tmp_path)
    run_id = "23a31aabf872471cb4a88ba63433f3dc"
    original_hashes = (
        hashlib.sha256(source_database.read_bytes()).hexdigest(),
        hashlib.sha256(artifact.read_bytes()).hexdigest(),
        hashlib.sha256(snapshot.read_bytes()).hexdigest(),
    )
    copied_database = scratch / "isolated-stage-b.sqlite3"
    copied_database_hash = hashlib.sha256(copied_database.read_bytes()).hexdigest()
    store = StageResponseArtifactStore(scratch / "artifacts", WindowsDPAPISecretProtector())
    app = decomposition_api.create_isolated_v2_intent_revision_app(
        scratch,
        stage_a_snapshot=snapshot,
        artifact_store=store,
        revision_protector=WindowsDPAPISecretProtector(),
    )
    base_path = f"{RUNS_PATH}/{run_id}/mechanism-intent-v2"

    with TestClient(app, client=("127.0.0.1", 49231)) as client:
        diagnosis_response = client.get(f"{base_path}/diagnosis")
        assert diagnosis_response.status_code == 200, diagnosis_response.text
        diagnosis = diagnosis_response.json()
        assert diagnosis["formal_validation"] == "SCHEMA_INVALID"
        assert diagnosis["validation_status"] == "SCHEMA_INVALID"
        assert len(diagnosis["issues"]) == 13
        assert len(diagnosis["root_cause_groups"]) == 9
        assert diagnosis["artifact"]["status"] == "AVAILABLE"
        assert diagnosis["provider_requests"] == 0

        source_identity = diagnosis["source_identity"]
        resource_operation = {
            "op": "replace",
            "path": "/effects/3/resource_ref",
            "expected": "resource_1",
            "value": None,
        }
        first_revision_response = client.post(
            f"{base_path}/revisions",
            json={
                "source_identity": source_identity,
                "base_revision_id": None,
                "base_candidate_sha256": source_identity["response_sha256"],
                "approved_paths": [resource_operation["path"]],
                "operations": [resource_operation],
                "human_confirmed": True,
            },
        )
        assert first_revision_response.status_code == 201, first_revision_response.text
        first_revision = first_revision_response.json()
        assert first_revision["version"] == 1
        assert first_revision["validation"]["status"] == "NEEDS_DECISION"
        assert first_revision["b2_handoff_eligible"] is False
        assert "RESOURCE_SPEND_UNRESOLVED" in {
            item["code"] for item in first_revision["validation"]["issues"]
        }

        revisions_response = client.get(f"{base_path}/revisions")
        assert revisions_response.status_code == 200
        assert revisions_response.json()["revisions"][0]["revision_id"] == (
            first_revision["revision_id"]
        )
        reopened = client.get(
            f"{base_path}/revisions/{first_revision['revision_id']}"
        )
        assert reopened.status_code == 200
        assert reopened.json()["intent"]["effects"][3]["resource_ref"] is None
        assert reopened.json()["validation"]["status"] == "NEEDS_DECISION"

        current = reopened.json()["intent"]
        state_creator = next(
            effect["effect_ref"]
            for effect in current["effects"]
            if effect["effect"] == "open" and effect["state_ref"] == "echo_window"
        )
        state_consumer = next(
            effect["effect_ref"] for effect in current["effects"] if effect["effect"] == "consume"
        )
        spend_ref = "human_echo_count_spend"
        spend_effect = {
            "effect_ref": spend_ref,
            "slot": "e",
            "effect": "spend",
            "text": "人工确认：穿越回响时独立消费一次 echo_count。",
            "recipient": "self",
            "when": "crosses_echo",
            "resource_ref": "resource_1",
        }
        next_steps = []
        for choice in current["choices"]:
            steps = list(choice["steps"])
            if not any(step["effect_ref"] == state_creator for step in steps):
                steps.insert(0, {"effect_ref": state_creator})
            if not any(step["effect_ref"] == spend_ref for step in steps):
                consume_index = next(
                    index for index, step in enumerate(steps)
                    if step["effect_ref"] == state_consumer
                )
                steps.insert(consume_index + 1, {"effect_ref": spend_ref})
            next_steps.append(steps)
        second_operations = [
            {"op": "add", "path": "/effects/-", "expected": None, "value": spend_effect},
            *[
                {
                    "op": "replace",
                    "path": f"/choices/{index}/steps",
                    "expected": choice["steps"],
                    "value": next_steps[index],
                }
                for index, choice in enumerate(current["choices"])
            ],
        ]
        second_revision_response = client.post(
            f"{base_path}/revisions",
            json={
                "source_identity": source_identity,
                "base_revision_id": first_revision["revision_id"],
                "base_candidate_sha256": first_revision["candidate_sha256"],
                "approved_paths": [operation["path"] for operation in second_operations],
                "operations": second_operations,
                "human_confirmed": True,
            },
        )
        assert second_revision_response.status_code == 201, second_revision_response.text
        second_revision = second_revision_response.json()
        assert second_revision["version"] == 2
        assert second_revision["parent_revision_id"] == first_revision["revision_id"]
        assert second_revision["validation"]["status"] == "NEEDS_DECISION"
        revised_effects = second_revision["intent"]["effects"]
        assert next(item for item in revised_effects if item["effect"] == "spend")[
            "resource_ref"
        ] == "resource_1"
        assert all(
            state_creator in [step["effect_ref"] for step in choice["steps"]]
            for choice in second_revision["intent"]["choices"]
        )

        blocked_handoff = client.post(
            f"{base_path}/handoffs",
            json={
                "revision_id": second_revision["revision_id"],
                "candidate_sha256": second_revision["candidate_sha256"],
                "human_confirmed": True,
            },
        )
        assert blocked_handoff.status_code == 409
        assert blocked_handoff.json()["error"]["code"] == "MECHANISM_INTENT_HANDOFF_BLOCKED"
        assert not list(scratch.glob("*b2-handoff*"))

    assert hashlib.sha256(source_database.read_bytes()).hexdigest() == original_hashes[0]
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == original_hashes[1]
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == original_hashes[2]
    assert hashlib.sha256(copied_database.read_bytes()).hexdigest() == copied_database_hash


@pytest.mark.private_canon
def test_valid_fake_revision_prepares_reopenable_b2_handoff_without_dispatch(tmp_path):
    from test_combat_stage_b_intent_prototype import _authored_echo_control_v2

    snapshot, original_artifact, source_database, scratch = _copy_saved_v2_failure_to_scratch(
        tmp_path
    )
    run_id = "23a31aabf872471cb4a88ba63433f3dc"
    backup_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    source_db_hash = hashlib.sha256(source_database.read_bytes()).hexdigest()
    local_database = scratch / "isolated-stage-b.sqlite3"
    local_artifact_store = StageResponseArtifactStore(
        scratch / "artifacts",
        TestArtifactProtector(),
    )
    source = read_stage_a_reference(snapshot)
    fake_intent = _authored_echo_control_v2(source["concept"])
    serialized = json.dumps(fake_intent, ensure_ascii=False, separators=(",", ":"))
    saved = local_artifact_store.save(
        run_id=run_id,
        stage="skill_mechanics",
        response_contract=COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
        structured_output=fake_intent,
        raw_response=serialized,
        provider=DEEPSEEK_OFFICIAL_PROVIDER_ID,
        model=DEEPSEEK_OFFICIAL_MODEL_ID,
        usage={"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        finish_reason="stop",
    )
    with closing(sqlite3.connect(local_database)) as connection:
        row = connection.execute(
            "SELECT audit_json FROM combat_skillkit_generation_runs WHERE run_id=?",
            (run_id,),
        ).fetchone()
        audits = json.loads(row[0])
        response_event = next(
            item for item in audits
            if item.get("phase") == "B1"
            and item.get("status") == "RESPONSE_RECEIVED"
        )
        response_event["response_artifact"] = {
            "diagnostic_artifact_id": saved.artifact_id,
            "diagnostic_artifact_stage": "skill_mechanics",
            "diagnostic_artifact_status": "AVAILABLE",
            "diagnostic_artifact_truncated": False,
        }
        response_event["invocation"]["response_contract"] = (
            COMBAT_SKILLKIT_MECHANISM_INTENT_V2
        )
        connection.execute(
            "UPDATE combat_skillkit_generation_runs SET audit_json=? WHERE run_id=?",
            (json.dumps(audits, ensure_ascii=False), run_id),
        )
        connection.commit()
    local_db_hash = hashlib.sha256(local_database.read_bytes()).hexdigest()
    app = decomposition_api.create_isolated_v2_intent_revision_app(
        scratch,
        stage_a_snapshot=snapshot,
        artifact_store=local_artifact_store,
        revision_protector=TestArtifactProtector(),
    )
    base_path = f"{RUNS_PATH}/{run_id}/mechanism-intent-v2"

    with TestClient(app, client=("127.0.0.1", 49233)) as client:
        diagnosis_response = client.get(f"{base_path}/diagnosis")
        assert diagnosis_response.status_code == 200, diagnosis_response.text
        diagnosis = diagnosis_response.json()
        assert diagnosis["validation_status"] == "READY_FOR_B2_WITH_GAPS"
        text_path = "/effects/1/text"
        old_text = diagnosis["intent"]["effects"][1]["text"]
        revision_response = client.post(
            f"{base_path}/revisions",
            json={
                "source_identity": diagnosis["source_identity"],
                "base_revision_id": None,
                "base_candidate_sha256": diagnosis["source_identity"]["response_sha256"],
                "approved_paths": [text_path],
                "operations": [
                    {
                        "op": "replace",
                        "path": text_path,
                        "expected": old_text,
                        "value": old_text + "（人工审核注记）",
                    }
                ],
                "human_confirmed": True,
            },
        )
        assert revision_response.status_code == 201, revision_response.text
        revision = revision_response.json()
        assert revision["validation"]["status"] == "READY_FOR_B2_WITH_GAPS"
        assert revision["b2_handoff_eligible"] is True

        handoff_response = client.post(
            f"{base_path}/handoffs",
            json={
                "revision_id": revision["revision_id"],
                "candidate_sha256": revision["candidate_sha256"],
                "human_confirmed": True,
            },
        )
        assert handoff_response.status_code == 201, handoff_response.text
        handoff = handoff_response.json()
        assert handoff["handoff_status"] == "PREPARED_FOR_B2_REVIEW"
        assert handoff["payload"]["validation_status"] == "READY_FOR_B2_WITH_GAPS"
        assert handoff["payload"]["b2_dispatch_status"] == "NOT_STARTED"
        assert handoff["payload"]["provider_requests"] == 0
        assert {
            item["gap_id"] for item in handoff["payload"]["runtime_gap_provenance"]
        } >= {"delayed_foldback", "independent_split_projectile"}

        reopened_handoff = client.get(f"{base_path}/handoffs/{handoff['handoff_id']}")
        assert reopened_handoff.status_code == 200
        assert reopened_handoff.json()["payload"]["dependency_plan"] == (
            handoff["payload"]["dependency_plan"]
        )

    assert hashlib.sha256(local_database.read_bytes()).hexdigest() == local_db_hash
    assert hashlib.sha256(source_database.read_bytes()).hexdigest() == source_db_hash
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == backup_hash
    assert original_artifact.exists()
