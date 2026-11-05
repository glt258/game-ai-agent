from __future__ import annotations

import base64
import copy
import json
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_combat_designer_v2 import _world_root
from test_combat_skillkit_compact_generation import (
    _concept_v2,
    _mechanics_v2,
    _numeric,
)
from test_combat_skillkit_stage_b_normalization import _stage_b_payload_with_grammar_drift

from agents.live_llm import LiveLLMAdapter
from agents.models import ModelUsage
from agents.provider_protocol import ProviderCompletion
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    COMPACT_OUTPUT_CHARACTER_BUDGETS,
    COMPACT_OUTPUT_TOKEN_BUDGETS,
    SKILL_TIMING_INTENT_TO_MACHINE_EVENT,
    CombatSkillKitAuthoringIRV1,
    CombatSkillKitMechanicIRV2,
    CombatSkillKitNumericIRV1,
    authoring_to_mechanics,
    extract_authoring_draft,
    normalize_stage_b_response_v2,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.errors import WebApplicationError
from web.services.combat_designer import (
    CombatSkillKitDesignerApplication,
    _safe_validation_field_errors,
    _skill_mechanics_digest,
    _StagedGenerationFailure,
)
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.stage_response_artifacts import StageResponseArtifactStore

ROOT = Path(__file__).resolve().parents[1]
CHARACTER_ID = "test_striker"
BRIEF = "合成突击手：凝霜强袭开服主 C，设计完整晶裂队技能组。"
def _concept_payload() -> dict:
    return _concept_v2().model_dump(mode="json")


def _skill_payload(concept=None) -> dict:
    return _mechanics_v2().model_dump(mode="json")


def _numeric_payload(concept=None, mechanics=None) -> dict:
    concept = concept or _concept_v2()
    mechanics = mechanics or _mechanics_v2()
    return _numeric(concept, mechanics).model_dump(mode="python")


class FakeProvider:
    def __init__(self, responses: list[tuple[str, str]], *, started: threading.Event | None = None, release: threading.Event | None = None):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.started = started
        self.release = release

    def complete(self, **request):
        self.requests.append(request)
        if len(self.requests) == 1 and self.started is not None:
            self.started.set()
            assert self.release is not None and self.release.wait(timeout=5)
        text, finish_reason = self.responses.pop(0)
        response_contract = request.get("response_contract")
        response_contract_name = getattr(response_contract, "name", None)
        if response_contract_name is None and isinstance(response_contract, dict):
            response_contract_name = response_contract.get("name")
        if response_contract_name == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
            try:
                legacy = json.loads(text)
            except json.JSONDecodeError:
                legacy = None
            if isinstance(legacy, dict) and legacy.get("schema_version") in {
                COMBAT_SKILLKIT_AUTHORING_IR_V1,
            }:
                text = json.dumps(_legacy_mechanics_as_intent(legacy), ensure_ascii=False)
        elif response_contract_name == COMBAT_AUTHORING_SKILL_INTENT_IR_V1:
            try:
                legacy = json.loads(text)
            except json.JSONDecodeError:
                legacy = None
            if isinstance(legacy, dict) and legacy.get("schema_version") == "combat_authoring_skill_ir_v1":
                converted = _legacy_mechanics_as_intent({
                    "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
                    "skills": {legacy.get("slot"): legacy.get("skill")},
                    "states": [],
                    "mechanism_notes": [],
                })
                text = json.dumps({
                    "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
                    "slot": legacy.get("slot"),
                    "skill": converted["skills"][legacy.get("slot")],
                    "state_definitions": [],
                }, ensure_ascii=False)
        return ProviderCompletion(
            text=text,
            finish_reason=finish_reason,
            usage=ModelUsage(input_tokens=1250, output_tokens=600, total_tokens=1850),
            request_id=f"fake-deepseek-{len(self.requests)}",
            http_status=200,
        )


def _legacy_mechanics_as_intent(payload: dict) -> dict:
    """Adapt old local fixtures to the new Provider schema without runtime fields."""

    result = copy.deepcopy(payload)
    result["schema_version"] = COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    reverse_timing = {event: timing for timing, event in SKILL_TIMING_INTENT_TO_MACHINE_EVENT.items()}

    def action_to_intent(action: dict) -> dict:
        action = copy.deepcopy(action)
        machine_event = action.pop("machine_event", None)
        action["timing_intent"] = reverse_timing.get(machine_event)
        if machine_event is None:
            action["runtime_gap"] = "受控旧契约 fixture 未提供可编译触发时机。"
        reference_id = action.pop("reference_id", None)
        kind = action.get("kind")
        if isinstance(reference_id, str):
            if kind in {"resource_gain", "resource_spend"}:
                action["resource"] = {"namespace": "resource", "id": reference_id}
            elif kind in {"state_apply", "state_consume", "state_clear"}:
                action["state"] = {"namespace": "state", "id": reference_id}
        condition_state_id = action.pop("condition_state_id", None)
        if isinstance(condition_state_id, str):
            action["condition_state"] = {"namespace": "state", "id": condition_state_id}
        return action

    for skill in result.get("skills", {}).values():
        if not isinstance(skill, dict) or skill.get("status") == "NO_SKILL":
            continue
        skill["actions"] = [action_to_intent(action) for action in skill.get("actions", [])]
        for mode in skill.get("modes", []):
            if isinstance(mode, dict):
                mode["actions"] = [action_to_intent(action) for action in mode.get("actions", [])]
    states = []
    for state in result.get("states", []):
        state = copy.deepcopy(state)
        state_id = state.pop("state_id")
        expiry = state.pop("expires_on", None)
        state["state"] = {"namespace": "state", "id": state_id}
        if expiry is not None:
            state["expires_on_intent"] = reverse_timing.get(expiry, expiry)
        states.append(state)
    result["states"] = states
    return result


def _service(tmp_path, provider: FakeProvider, *, adapter: LocalCombatWorldAdapter | None = None):
    if adapter is None:
        from synthetic_combat_world import build_synthetic_combat_world
        adapter = LocalCombatWorldAdapter(root=build_synthetic_combat_world(tmp_path / "combat-world"))
        adapter.standard_skill_growth_curve = lambda _character_id=None: {
            "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
            "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
        }
    settings = SimpleNamespace(
        route=SimpleNamespace(
            provider_id="deepseek",
            model_id="deepseek-flash",
            base_url="https://api.deepseek.com",
        ),
        api_key="test-only-secret",
    )
    model = LiveLLMAdapter(
        provider,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.sqlite3",
        world_adapter=adapter,
        live_provider_resolver=lambda: settings,
        model_factory=lambda _settings: model,
        response_artifact_store=StageResponseArtifactStore(
            tmp_path / "stage-response-artifacts",
            TestArtifactProtector(),
        ),
    )
    return service, adapter


class TestArtifactProtector:
    def protect(self, value: str) -> str:
        return "fake-dpapi:" + base64.b64encode(value.encode("utf-8")).decode("ascii")

    def unprotect(self, value: str) -> str:
        prefix = "fake-dpapi:"
        if not value.startswith(prefix):
            raise ValueError("unexpected test artifact envelope")
        return base64.b64decode(value.removeprefix(prefix)).decode("utf-8")


def _poll(client: TestClient, run_id: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        if result["status"] not in {"QUEUED", "RUNNING"}:
            return result
        time.sleep(0.02)
    raise AssertionError("staged generation did not reach a terminal state")


def _start(client: TestClient) -> dict:
    response = client.post(
        "/api/combat-designer/ai/generation-runs",
        json={"character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"]},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _three_stage_responses(concept=None, mechanics=None, numeric=None) -> list[tuple[str, str]]:
    concept = concept or _concept_v2()
    mechanics = mechanics or _mechanics_v2()
    numeric = numeric or _numeric(concept, mechanics)
    return [
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ]


def _authoring_ir_v1_payload(*, r_status: str = "NO_SKILL") -> dict:
    mechanics = _mechanics_v2().model_dump(mode="json")
    payload = {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": mechanics["skills"],
        "states": mechanics["states"],
        "mechanism_notes": [],
    }
    if r_status == "NO_SKILL":
        payload["skills"]["r"] = {"status": "NO_SKILL"}
    elif r_status == "DEFINED":
        payload["skills"]["r"] = copy.deepcopy(payload["skills"]["q"])
        payload["skills"]["r"]["name"] = "合成测试 R"
    else:
        raise ValueError(f"Unsupported test R status: {r_status}")
    return payload


def _seed_failed_stage_b_run(
    service: CombatSkillKitDesignerApplication,
    run_id: str,
    response: dict,
    *,
    save_artifact: bool,
    save_draft: bool,
) -> tuple[dict, dict, str | None]:
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    core = _concept_v2().model_dump(mode="json")
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
        artifact_id = None
        if save_artifact:
            assert service.response_artifact_store is not None
            artifact = service.response_artifact_store.save(
                run_id=run_id,
                stage="skill_mechanics",
                response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1,
                structured_output=response,
                truncated=False,
                finish_reason="stop",
            )
            artifact_id = artifact.artifact_id
        stage_status = dict(run.stage_status)
        stage_status.update({"core_concept": "SUCCEEDED", "skill_mechanics": "FAILED"})
        audits = [
            {
                "stage": "core_concept",
                "outcome": "SUCCEEDED",
                "attempt_id": f"{run_id}-core",
                "attempt_kind": "INITIAL_GENERATION",
                "attempt_index": 1,
                "attempt_state": "COMPLETED",
                "provider_call_status": "RESPONSE_RECEIVED",
                "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
            },
            {
                "stage": "skill_mechanics",
                "outcome": "FAILED",
                "attempt_id": f"{run_id}-skill",
                "attempt_kind": "INITIAL_GENERATION",
                "attempt_index": 1,
                "attempt_state": "COMPLETED",
                "provider_call_status": "RESPONSE_RECEIVED",
                "response_contract": COMBAT_SKILLKIT_AUTHORING_IR_V1,
            },
        ]
        details = {"response_contract": COMBAT_SKILLKIT_AUTHORING_IR_V1}
        if artifact_id is not None:
            details.update({
                "diagnostic_artifact_id": artifact_id,
                "diagnostic_artifact_status": "AVAILABLE",
                "diagnostic_artifact_stage": "skill_mechanics",
                "diagnostic_artifact_truncated": False,
            })
        updated = unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=run.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status=stage_status,
            core_proposal=core,
            audits=audits,
            error={
                "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID",
                "stage": "skill_mechanics",
                "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
                "message": "synthetic saved Stage B failure",
                "details": details,
            },
        )
        assert updated.core_proposal == core
        if save_draft:
            draft = extract_authoring_draft(
                response,
                run_id,
                source_artifact_id=artifact_id,
                core_concept=core,
                base_kit=prepared["current_kit"],
            )
            draft.creative_brief = BRIEF
            if "q" in draft.skills:
                draft.skills["q"].description = "受控测试中已保存的 Q 编辑。"
            unit.combat_skillkit_drafts.create(
                CHARACTER_ID,
                draft.schema_version,
                prepared["source_fingerprint"],
                draft.model_dump(mode="json"),
            )
    return prepared, core, artifact_id


def _pad_mechanics(mechanics: CombatSkillKitMechanicIRV2, *, add_actions: int = 0) -> CombatSkillKitMechanicIRV2:
    payload = mechanics.model_dump(mode="python")
    for slot, skill in payload["skills"].items():
        if skill["status"] != "DEFINED":
            continue
        skill["description"] = (f"{skill['name']}说明。" + "霜" * 100)[:120]
        skill["trigger"] = ("技能触发条件" + "合法" * 28)[:64]
        for action in skill["actions"]:
            action["trigger_text"] = ("有效动作触发" + "窗口" * 24)[:64]
            action["detail"] = ("该动作只结算一次。" + "机制" * 30)[:64]
        for mode in skill["modes"]:
            mode["condition"] = ("该模式适用于明确的输入窗口。" + "窗口" * 24)[:80]
            for action in mode["actions"]:
                action["trigger_text"] = ("有效动作触发" + "窗口" * 24)[:64]
                action["detail"] = ("该动作只结算一次。" + "机制" * 30)[:64]
    slots = ("basic_attack", "passive", "support", "q")
    for index in range(add_actions):
        for slot in slots:
            skill = payload["skills"][slot]
            if len(skill["actions"]) < 4:
                skill["actions"].append({
                    "kind": "trigger",
                    "machine_event": None,
                    "trigger_text": f"stress_{index}_" + "触发" * 20,
                    "target": "team",
                    "detail": "压力测试额外的有边界机制行。" + "文本" * 15,
                })
                break
    return CombatSkillKitMechanicIRV2.model_validate(payload)


def test_mahiru_fake_deepseek_full_pipeline_uses_three_compact_stages(tmp_path) -> None:
    before = (__import__("along_street_resources").data_resource("characters", "characters.yaml")).read_bytes()
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider(_three_stage_responses(concept, mechanics, numeric))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "SUCCEEDED", json.dumps(result.get("error"), ensure_ascii=False, indent=2)
    assert result["pipeline_version"] == 4
    assert result["stage_status"] == {
        "core_concept": "SUCCEEDED",
        "skill_mechanics": "SUCCEEDED",
        "numeric_constellations": "SUCCEEDED",
        "compile": "SUCCEEDED",
        "mechanism_validation": "STRUCTURAL_ONLY",
        "human_review": "REVIEW_REQUIRED",
    }
    assert result["current_stage"] == "human_review"
    assert result["final_kit"]["display_name"] == "合成突击手"
    assert result["final_kit"]["combat_identity"] == {
        "element": "frost", "combat_profession": "assault", "team_role": "main_dps"
    }
    assert all(result["final_kit"]["skills"][slot]["status"] == "DEFINED" for slot in ("basic_attack", "passive", "e", "q", "support"))
    assert result["final_kit"]["skills"]["r"]["status"] == "NO_SKILL"
    assert len(result["final_kit"]["constellations"]) == 6
    assert all(
        len(curve) == 15
        for skill in result["final_kit"]["skills"].values()
        for curve in skill["level_scaling"].values()
    )
    assert result["audits"][0]["response_contract"] == COMBAT_SKILLKIT_CONCEPT_IR_V2
    assert result["audits"][1]["response_contract"] == COMBAT_SKILLKIT_SKILL_IR_V2
    assert result["audits"][2]["response_contract"] == COMBAT_SKILLKIT_NUMERIC_IR_V2
    assert [request["max_output_tokens"] for request in provider.requests] == [3072, 8192, 8192]
    assert provider.requests[1]["response_contract"].name == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    first_request = json.dumps(provider.requests[0]["messages"], ensure_ascii=False)
    second_request = json.dumps(provider.requests[1]["messages"], ensure_ascii=False)
    third_request = json.dumps(provider.requests[2]["messages"], ensure_ascii=False)
    full_third_request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "严禁输出 machine_event 或通用 reference_id" in second_request
    assert "timing_intent" in second_request
    assert "mechanism_notes" in second_request
    assert "合成突击手：凝霜强袭开服主 C" in first_request
    stage_b_payload = json.loads(provider.requests[1]["messages"][-1]["content"])
    assert stage_b_payload["character_creative_context"]["sources"]["user_requirement"]["content"] == BRIEF
    assert "合成突击手：凝霜强袭开服主 C" in third_request
    assert "character_context_summary" not in second_request
    assert "character_context_summary" not in third_request
    assert "canon_level_scale_v1" in full_third_request
    assert '"growth_curve_id": "CUSTOM_CURVE_REQUIRED"' not in full_third_request
    assert "growth_curve_overrides" in full_third_request
    for target_id in (
        "damage_basic_attack_main_0",
        "resource_basic_attack_main_1",
        "damage_e_main_0",
        "resource_e_main_1",
        "skill_e_cooldown_seconds",
        "skill_e_charges",
        "skill_q_cooldown_seconds",
        "damage_q_main_0",
        "resource_q_main_1",
        "resource_frost_momentum_cap",
        "state_frost_line_duration_seconds",
    ):
        assert target_id in full_third_request
    assert "skills" not in result["core_proposal"]
    assert result["core_proposal"] == concept.model_dump(mode="json")
    assert result["skill_proposal"] == mechanics.model_dump(mode="json")
    assert "growth_factors" not in result["numeric_proposal"]
    assert "growth_anchors" not in result["numeric_proposal"]
    assert result["max_provider_calls"] == 6
    assert len(provider.requests) == 3
    assert (__import__("along_street_resources").data_resource("characters", "characters.yaml")).read_bytes() == before


def test_legacy_full_generate_endpoint_uses_v4_stage_contracts(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={"character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"]},
        )
        latest_response = client.get(
            "/api/combat-designer/ai/generation-runs/latest",
            params={"character_id": CHARACTER_ID},
        )

    assert response.status_code == 200, response.text
    assert latest_response.status_code == 200, latest_response.text
    latest_run = latest_response.json()
    assert latest_run["pipeline_version"] == 4
    assert len(provider.requests) == 3
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_NUMERIC_IR_V2,
    ]
    assert [request["response_contract"].mode.value for request in provider.requests] == [
        "json_object",
        "json_object",
        "json_object",
    ]
    assert latest_run["stage_status"]["core_concept"] == "SUCCEEDED"
    assert latest_run["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert latest_run["stage_status"]["numeric_constellations"] == "SUCCEEDED"
    assert all(audit.get("attempt_kind") != "AI_REPAIR" for audit in latest_run["audits"])


def test_v4_stage_b_accepts_current_authoring_ir_from_live_provider_adapter(tmp_path) -> None:
    concept = _concept_v2()
    legacy_mechanics = _mechanics_v2().model_dump(mode="json")
    authoring = CombatSkillKitAuthoringIRV1.model_validate({
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": legacy_mechanics["skills"],
        "states": legacy_mechanics["states"],
        "mechanism_notes": ["保留 Stage A 玩法意图，执行边界待人工复核。"],
    })
    mechanics = authoring_to_mechanics(authoring)
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
    assert completed["pipeline_version"] == 4
    assert completed["skill_proposal"]["schema_version"] == COMBAT_SKILLKIT_SKILL_IR_V2
    saved_run = service._load_generation_run(accepted["run_id"])
    stage_b_audit = next(audit for audit in saved_run.audits if audit.get("stage") == "skill_mechanics")
    assert stage_b_audit["source_mechanic_intent_ir"]["schema_version"] == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_NUMERIC_IR_V2,
    ]
    stage_b_system = provider.requests[1]["messages"][0]["content"]
    schema_text = stage_b_system.split("Authoritative JSON Schema for the root response:\n", 1)[1]
    stage_b_schema_text = json.dumps(json.loads(schema_text))
    assert "machine_event" not in stage_b_schema_text
    assert "reference_id" not in stage_b_schema_text


def test_v4_stage_b_normalizes_saved_normal_attack_alias_without_repair(tmp_path) -> None:
    """The captured DeepSeek response uses normal_attack for the canonical basic_attack slot."""

    concept = _concept_v2()
    mechanics = _mechanics_v2().model_dump(mode="json")
    authoring_payload = {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": mechanics["skills"],
        "states": mechanics["states"],
        "mechanism_notes": [],
    }
    authoring_payload["skills"]["r"] = {"status": "NO_SKILL"}
    authoring_payload["skills"]["normal_attack"] = authoring_payload["skills"].pop("basic_attack")
    expected_authoring = copy.deepcopy(authoring_payload)
    expected_authoring["skills"]["basic_attack"] = expected_authoring["skills"].pop("normal_attack")
    authoring = CombatSkillKitAuthoringIRV1.model_validate(expected_authoring)
    normalized_mechanics = authoring_to_mechanics(authoring)
    numeric = _numeric(concept, normalized_mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring_payload, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
    assert completed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert completed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert completed["skill_proposal"]["skills"]["basic_attack"]
    assert completed["skill_proposal"]["skills"]["r"]["status"] == "NO_SKILL"
    assert len(provider.requests) == 3
    assert all(audit.get("attempt_kind") != "AI_REPAIR" for audit in completed["audits"])
    stage_b_system = provider.requests[1]["messages"][0]["content"]
    assert "不得用 normal_attack 替代 basic_attack" in stage_b_system
    schema_text = stage_b_system.split("Authoritative JSON Schema for the root response:\n", 1)[1]
    schema = json.loads(schema_text)
    assert schema["properties"]["skills"]["propertyNames"]["enum"] == [
        "basic_attack", "passive", "e", "q", "support", "r"
    ]


def test_stage_b_auto_repair_receives_precise_missing_slot_and_succeeds(tmp_path) -> None:
    concept = _concept_v2()
    incomplete = _authoring_ir_v1_payload()
    incomplete["skills"].pop("support")
    complete = _authoring_ir_v1_payload()
    canonical_authoring = CombatSkillKitAuthoringIRV1.model_validate(complete)
    mechanics = authoring_to_mechanics(canonical_authoring)
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
        (json.dumps(complete, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED", completed.get("error")
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_NUMERIC_IR_V2,
    ]
    repair_payload = json.loads(provider.requests[2]["messages"][-1]["content"])["bounded_stage_repair"]
    assert repair_payload["response_contract"] == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    assert repair_payload["validation_paths"] == ["skills.support"]
    assert repair_payload["validation_errors"][0]["field_path"] == "skills.support"
    assert "deterministically_normalized_candidate" not in repair_payload
    assert any(audit.get("automatic_repair_status") == "SUCCEEDED" for audit in completed["audits"])


def test_stage_b_auto_repair_failure_keeps_saved_core_and_exact_slot_diagnostic(tmp_path) -> None:
    concept = _concept_v2()
    incomplete = _authoring_ir_v1_payload()
    incomplete["skills"].pop("support")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["current_stage"] == "skill_mechanics"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["error"]["details"]["field_paths"] == ["skills.support"]
    assert failed["error"]["details"]["field_errors"][0]["rule_code"] == "SKILL_SLOT_REQUIRED"
    assert failed["error"]["details"]["repair_field_errors"][0]["field_path"] == "skills.support"
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    ]


def test_offline_replay_accepts_saved_authoring_ir_v1_and_merges_only_missing_slot(tmp_path) -> None:
    response = _authoring_ir_v1_payload()
    response["skills"]["normal_attack"] = response["skills"].pop("basic_attack")
    provider = FakeProvider([])
    service, adapter = _service(tmp_path, provider)
    formal_before = copy.deepcopy(adapter.get_character(CHARACTER_ID).kit)
    run_id = "saved-v1-stage-b-replay"
    _prepared, core, _artifact_id = _seed_failed_stage_b_run(
        service,
        run_id,
        response,
        save_artifact=True,
        save_draft=True,
    )
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        draft_before = client.get(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        ).json()
        replay = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/replay-stage",
            json={"stage": "skill_mechanics"},
        )
        draft_after = client.get(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        ).json()

    assert replay.status_code == 200, replay.text
    recovered = replay.json()
    assert recovered["core_proposal"] == core
    assert recovered["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert recovered["skill_proposal"]["skills"]["basic_attack"]
    assert recovered["error"]["details"]["offline_replay_status"] == "SUCCEEDED"
    assert recovered["error"]["details"]["offline_replay_provider_call_status"] == "NOT_CALLED"
    normalization_operations = recovered["error"]["details"]["normalization_operations"]
    assert any(
        operation.get("rule") == "NORMAL_ATTACK_SLOT_ALIAS"
        for operation in normalization_operations
    ), normalization_operations
    assert draft_before["revision"] == 1
    assert "skills.basic_attack" in [item["field_path"] for item in draft_before["validation"]["issues"]]
    assert draft_after["revision"] == 2
    assert "basic_attack" in draft_after["draft"]["skills"]
    assert draft_after["draft"]["skills"]["q"]["description"] == "受控测试中已保存的 Q 编辑。"
    assert len(draft_after["validation"]["issues"]) == 7
    assert "skills.basic_attack" not in [item["field_path"] for item in draft_after["validation"]["issues"]]
    assert adapter.get_character(CHARACTER_ID).kit == formal_before
    assert provider.requests == []


def test_resume_stage_b_uses_saved_core_without_repeating_stage_a(tmp_path) -> None:
    concept = _concept_v2()
    response = _authoring_ir_v1_payload()
    response["skills"]["normal_attack"] = response["skills"].pop("basic_attack")
    expected_authoring = copy.deepcopy(response)
    expected_authoring["skills"]["basic_attack"] = expected_authoring["skills"].pop("normal_attack")
    mechanics = authoring_to_mechanics(CombatSkillKitAuthoringIRV1.model_validate(expected_authoring))
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(response, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    run_id = "resume-only-stage-b"
    _seed_failed_stage_b_run(
        service,
        run_id,
        response,
        save_artifact=False,
        save_draft=False,
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        saved = unit.combat_skillkit_generation_runs.get(run_id)
        prior_repair = {**saved.audits[-1], "attempt_id": "saved-failed-repair", "attempt_kind": "AI_REPAIR", "attempt_index": 2}
        unit.combat_skillkit_generation_runs.update(run_id, expected_revision=saved.revision, audits=[*saved.audits, prior_repair])

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        resumed = client.post(f"/api/combat-designer/ai/generation-runs/{run_id}/resume")
        assert resumed.status_code == 202, resumed.text
        completed = _poll(client, run_id)

    assert completed["status"] == "SUCCEEDED", completed.get("error")
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_NUMERIC_IR_V2,
    ]
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["stage_status"]["core_concept"] == "SUCCEEDED"


def test_staged_prompts_share_player_effect_and_mechanism_quality_contract(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "SUCCEEDED", result.get("error")
    stage_system_contracts = [request["messages"][0]["content"] for request in provider.requests]
    assert all("玩家可见效果" in contract for contract in stage_system_contracts)
    assert all("策划理由" in contract for contract in stage_system_contracts)
    assert "状态或资源必须能追溯到定义、触发、变化及结束方式" in stage_system_contracts[1]
    assert "当当前任务包含 C1–C6 时，必须引用当前技能组中真实存在的技能或机制" in stage_system_contracts[2]
    assert "含糊描述" in stage_system_contracts[2]


def test_stage_c_digest_contains_the_actual_current_skill_explanations() -> None:
    mechanics = _mechanics_v2()
    digest = _skill_mechanics_digest(mechanics)

    for slot, skill in mechanics.skills.items():
        digest_skill = digest["skills"][slot]
        assert digest_skill["description"] == skill.description
        assert digest_skill["trigger"] == skill.trigger
        for action, digest_action in zip(skill.actions, digest_skill["actions"], strict=True):
            assert digest_action["detail"] == action.detail


def test_scoped_skillkit_schema_mismatch_repairs_once_through_live_provider_adapter(tmp_path) -> None:
    provider = FakeProvider([])
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service, adapter = _service(tmp_path, provider, adapter=adapter)
    character_id = "char_kinetic"
    current = adapter.get_character(character_id)
    original_kit = copy.deepcopy(current.kit)
    stage_a_shaped_output = {
        "core_mechanic": "以冰晶标记串联两拍爆发。",
        "normal_rotation": "普攻后接 E。",
        "advanced_rotation": "E 标记后接 Q。",
        "design_tradeoffs": "牺牲常驻伤害换取爆发窗口。",
    }
    corrected_kit = copy.deepcopy(original_kit)
    corrected_kit["skills"]["q"]["description"] = "在合法窗口内收束冰晶标记。"
    provider.responses = [
        (json.dumps(stage_a_shaped_output, ensure_ascii=False), "stop"),
        (json.dumps(corrected_kit, ensure_ascii=False), "stop"),
    ]
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={
                "character_id": character_id,
                "brief": "只修改 Q 描述，保留其他技能内容。",
                "scope": ["skills.q"],
            },
        )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["kit"]["skills"]["q"]["description"] == corrected_kit["skills"]["q"]["description"]
    assert result["kit"]["skills"]["e"] == original_kit["skills"]["e"]
    assert result["kit"]["skills"]["passive"] == original_kit["skills"]["passive"]
    assert result["kit"]["constellations"] == original_kit["constellations"]
    assert result["provider_audit"]["automatic_repair_status"] == "SUCCEEDED"
    assert result["provider_audit"]["automatic_repair_attempts"] == 1
    assert result["provider_audit"]["model_invocation_count"] == 2
    assert result["provider_audit"]["provider_attempt_count"] == 2
    assert result["provider_audit"]["usage"] == {
        "input_tokens": 2500,
        "output_tokens": 1200,
        "total_tokens": 3700,
    }
    assert adapter.get_character(character_id).kit == original_kit
    assert len(provider.requests) == 2
    assert all(request["response_contract"].name == "combat_skillkit_v2" for request in provider.requests)
    assert all(request["response_contract"].mode.value == "json_object" for request in provider.requests)
    for request in provider.requests:
        system_message = request["messages"][0]["content"]
        assert "玩家可见效果文本" in system_message
        assert "策划理由" in system_message
        schema_text = system_message.split(
            "Authoritative JSON Schema for the root response:\n", 1
        )[1]
        assert "schema_version" in json.loads(schema_text)["required"]
    repair_payload = json.loads(provider.requests[1]["messages"][-1]["content"])
    bounded_repair = repair_payload["bounded_skillkit_repair"]
    assert bounded_repair["response_contract"] == "combat_skillkit_v2"
    assert bounded_repair["original_proposal"] == stage_a_shaped_output
    assert "schema_version" in {item["field_path"] for item in bounded_repair["field_errors"]}
    assert bounded_repair["requested_scope"] == ["skills.q"]
    assert bounded_repair["completed_stage_context"]["stages_completed"] == []


def test_failed_scoped_skillkit_repair_is_bounded_and_keeps_current_draft(tmp_path) -> None:
    invalid_output = {
        "core_mechanic": "错误阶段的提案。",
        "normal_rotation": "普攻。",
        "advanced_rotation": "E 后 Q。",
        "design_tradeoffs": "保留创意。",
    }
    provider = FakeProvider([
        (json.dumps(invalid_output, ensure_ascii=False), "stop"),
        (json.dumps(invalid_output, ensure_ascii=False), "stop"),
    ])
    service, adapter = _service(tmp_path, provider)
    original_kit = copy.deepcopy(adapter.get_character(CHARACTER_ID).kit)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={
                "character_id": CHARACTER_ID,
                "brief": "只修改 Q 描述。",
                "scope": ["skills.q"],
            },
        )

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["details"]["reason_code"] == "SKILLKIT_SCHEMA_VALIDATION_FAILED"
    assert error["details"]["automatic_repair_status"] == "FAILED"
    assert error["details"]["automatic_repair_attempts"] == 1
    assert error["details"]["automatic_repair_reason"] == "RESPONSE_STILL_INVALID"
    assert error["details"]["repair_failure"]["reason_code"] == "SKILLKIT_SCHEMA_VALIDATION_FAILED"
    assert len(provider.requests) == 2
    assert len(error["audit"]["model_invocations"]) == 2
    assert adapter.get_character(CHARACTER_ID).kit == original_kit


def test_skill_stage_truncation_is_corrected_once_and_preserves_concept(tmp_path) -> None:
    concept = _concept_v2()
    skill_payload = _skill_payload(concept)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        ('{"schema_version":"combat_skillkit_skill_ir_v1",', "length"),
        (json.dumps(skill_payload, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_payload(concept, _mechanics_v2()), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["resume_count"] == 0
    assert completed["core_proposal"]["core_mechanic"]["name"] == concept.core_mechanic.name
    assert completed["skill_proposal"]["schema_version"] == "combat_skillkit_skill_ir_v2"
    assert len(provider.requests) == 4
    assert [audit["stage"] for audit in completed["audits"]] == [
        "core_concept", "skill_mechanics", "skill_mechanics", "numeric_constellations"
    ]
    assert completed["audits"][1]["finish_reason"] == "length"
    assert completed["audits"][2]["attempt_kind"] == "AI_REPAIR"
    assert completed["audits"][2]["automatic_repair_status"] == "SUCCEEDED"
    repair_request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "bounded_stage_repair" in repair_request
    assert "OUTPUT_TRUNCATED" in repair_request
    assert [request["max_output_tokens"] for request in provider.requests] == [3072, 8192, 8192, 8192]


def test_skill_stage_cross_field_errors_are_explained_without_persisting_model_values(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2().model_dump(mode="python")
    mechanics["skills"]["passive"]["actions"][0]["unit"] = "percent_atk"
    mechanics["states"][0]["expires_on"] = "离场后结束"
    mechanics["states"][1].pop("expires_on")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics, ensure_ascii=False), "stop"),
        (json.dumps(mechanics, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service),
        client=("127.0.0.1", 8000),
    ) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])
        replay = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/replay-stage",
            json={"stage": "skill_mechanics"},
        )
        replayed = replay.json()

    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["stage_status"]["skill_mechanics"] == "FAILED"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["skill_proposal"] is None
    assert len(provider.requests) == 3
    assert [audit["stage"] for audit in failed["audits"]] == [
        "core_concept", "skill_mechanics", "skill_mechanics"
    ]
    assert failed["audits"][2]["attempt_kind"] == "AI_REPAIR"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"

    errors = {item["field_path"]: item for item in failed["error"]["details"]["field_errors"]}
    assert errors["skills.passive.actions[0].state_consume.unit"]["rule_code"] == "FIELD_NOT_ALLOWED"
    assert errors["states[0].timed.expires_on"]["rule_code"] == "FIELD_NOT_ALLOWED"
    assert errors["states[1].event_bound.expires_on"]["rule_code"] == "FIELD_REQUIRED"
    assert all(item["automatic_repair"] == "ATTEMPTED_FAILED" for item in errors.values())
    assert all(item["repairability"] == "NOT_ASSESSED" for item in errors.values())
    assert "离场后结束" not in json.dumps(failed["error"], ensure_ascii=False)
    assert "percent_atk" not in json.dumps(failed["error"], ensure_ascii=False)
    assert replay.status_code == 200
    assert replayed["error"]["details"]["offline_replay_status"] == "FAILED"
    assert replayed["error"]["details"]["offline_replay_provider_call_status"] == "NOT_CALLED"
    assert len(provider.requests) == 3


def test_missing_support_is_completed_by_one_ai_repair_and_reaches_the_editor(tmp_path) -> None:
    concept = _concept_v2()
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    repaired_mechanics = _mechanics_v2()
    numeric = _numeric(concept, repaired_mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(repaired_mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["skill_proposal"]["skills"]["support"]["actions"]
    assert completed["final_kit"]["skills"]["support"]["status"] == "DEFINED"
    assert len(provider.requests) == 4
    repair_request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "玩家可见效果文本" in provider.requests[2]["messages"][0]["content"]
    assert "skills.support" in repair_request
    assert "DEFINED_SKILL_MECHANIC_REQUIRED" in repair_request
    assert "空白模板" in repair_request


def test_auto_repair_cannot_rewrite_unrelated_valid_skills_to_pass(tmp_path) -> None:
    concept = _concept_v2()
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    repaired_mechanics = _mechanics_v2().model_dump(mode="python")
    repaired_mechanics["skills"]["basic_attack"]["name"] = "自动纠错擅自改名"
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(repaired_mechanics, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["skill_proposal"] is None
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert failed["error"]["details"]["repair_failure"]["code"] == "COMBAT_SKILLKIT_AUTO_REPAIR_SCOPE_VIOLATION"
    assert "skills.basic_attack.name" in failed["error"]["details"]["repair_failure"]["field_paths"]
    assert failed["error"]["details"]["repair_field_errors"][0]["rule_code"] == "VALID_CONTENT_CHANGED"
    assert failed["audits"][2]["validation_result"] == "FAIL"
    assert len(provider.requests) == 3


def test_shared_feature_binding_repair_keeps_each_feature_and_never_claims_execution(tmp_path) -> None:
    concept_payload = _concept_v2().model_dump(mode="python")
    concept_payload["core_mechanic"]["mechanic_features"] = [
        "state_lifecycle", "explicit_reaction"
    ]
    concept = type(_concept_v2()).model_validate(concept_payload)
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    repaired_mechanics = _mechanics_v2().model_dump(mode="python")

    def add_shared_binding_candidate(payload: dict, *, expectation_ids: tuple[str, str]) -> None:
        payload["mechanic_program"] = {
            "schema_version": "generic_mechanic_proposal_v1",
            "states": [{"state_id": "marked", "state_type": "boolean"}],
            "parameters": [],
            "rules": [{
                "rule_id": "clear_mark",
                "event_type": "direct_hit",
                "operations": [{
                    "operation_id": "clear",
                    "operation": "state_clear",
                    "state_id": "marked",
                }],
            }],
            "capability_gaps": [],
            "represented_feature_ids": [],
            "feature_bindings": [
                {
                    "feature_id": "state_lifecycle",
                    "rule_id": "clear_mark",
                    "operation_ids": ["clear"],
                    "acceptance_expectation_ids": [expectation_ids[0]] if expectation_ids[0] else [],
                },
                {
                    "feature_id": "explicit_reaction",
                    "rule_id": "clear_mark",
                    "operation_ids": ["clear"],
                    "acceptance_expectation_ids": [expectation_ids[1]] if expectation_ids[1] else [],
                },
            ],
        }

    add_shared_binding_candidate(invalid_mechanics, expectation_ids=("", ""))
    add_shared_binding_candidate(
        repaired_mechanics,
        expectation_ids=("state_cleared_once", "reaction_gate_applied"),
    )
    repaired_proposal = CombatSkillKitMechanicIRV2.model_validate(repaired_mechanics)
    numeric = _numeric(concept, repaired_proposal)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(repaired_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    bindings = completed["skill_proposal"]["mechanic_program"]["feature_bindings"]
    assert [item["feature_id"] for item in bindings] == [
        "state_lifecycle", "explicit_reaction"
    ]
    assert bindings[0]["operation_ids"] == bindings[1]["operation_ids"] == ["clear"]
    assert bindings[0]["acceptance_expectation_ids"] != bindings[1]["acceptance_expectation_ids"]
    assert completed["final_kit"]["validation_metadata"]["mechanism_verification"]["status"] != "MECHANISM_VERIFIED"
    assert completed["audits"][2]["attempt_kind"] == "AI_REPAIR"
    repair_request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "SHARED_OPERATION_EXPECTATION_IDS_REQUIRED" in repair_request
    assert "事件轨迹" in repair_request


def test_deterministic_stage_b_normalization_passes_without_ai_repair(tmp_path) -> None:
    mechanics_payload, concept = _stage_b_payload_with_grammar_drift()
    mechanics = CombatSkillKitMechanicIRV2.model_validate(
        normalize_stage_b_response_v2(mechanics_payload, concept)[0]
    )
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics_payload, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["audits"][1]["normalization_operations"]
    assert completed["audits"][1]["attempt_kind"] == "INITIAL_GENERATION"
    assert not any(audit.get("attempt_kind") == "AI_REPAIR" for audit in completed["audits"])
    assert len(provider.requests) == 3


def test_worst_case_generation_uses_at_most_six_calls_and_two_per_stage(tmp_path) -> None:
    concept = _concept_v2()
    invalid_concept = concept.model_dump(mode="python")
    invalid_concept["core_mechanic"].pop("name")
    mechanics = _mechanics_v2()
    invalid_mechanics = mechanics.model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    numeric = _numeric(concept, mechanics)
    invalid_numeric = numeric.model_dump(mode="python")
    invalid_numeric["values"].pop(next(iter(invalid_numeric["values"])))
    provider = FakeProvider([
        (json.dumps(invalid_concept, ensure_ascii=False), "stop"),
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False, default=float), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["max_provider_calls"] == 6
    assert len(provider.requests) == 6
    assert [request["max_output_tokens"] for request in provider.requests] == [
        3072, 3072, 8192, 8192, 8192, 8192
    ]
    for stage in ("core_concept", "skill_mechanics", "numeric_constellations"):
        stage_audits = [audit for audit in completed["audits"] if audit["stage"] == stage]
        assert len(stage_audits) == 2
        assert [audit["attempt_kind"] for audit in stage_audits] == [
            "INITIAL_GENERATION", "AI_REPAIR"
        ]
        assert all(audit["provider"] == "deepseek" for audit in stage_audits)
        assert all(audit["model"] == "deepseek-flash" for audit in stage_audits)


def test_deterministic_or_provider_internal_failures_do_not_get_an_ai_repair_call(
    tmp_path,
    monkeypatch,
) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "legacy-v3-run",
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=3,
        )
        unit.combat_skillkit_generation_runs.update(
            "legacy-v3-run",
            status="RUNNING",
            current_stage="core_concept",
        )
    run = service._load_generation_run("legacy-v3-run")
    prompt = service._build_stage_a_prompt(run)
    failure = _StagedGenerationFailure(
        code="COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED",
        message="safe test failure",
        stage="core_concept",
        reason_code="OUTPUT_TRUNCATED",
        details={
            "failure_category": "response_truncated",
            "reason_code": "OUTPUT_TRUNCATED",
        },
        audit={"stage": "core_concept", "provider_call_status": "RESPONSE_RECEIVED"},
    )

    def fail_without_call(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(service, "_invoke_stage", fail_without_call)
    with pytest.raises(_StagedGenerationFailure) as raised:
        service._generate_stage_with_auto_repair(
            run,
            None,
            "core_concept",
            prompt,
            lambda _turn: pytest.fail("validator should not run"),
        )

    assert raised.value.details["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert raised.value.details["automatic_repair_reason"] == "LEGACY_RUN_NOT_AUTHORIZED"
    assert provider.requests == []


def test_live_provider_timeout_does_not_trigger_a_second_paid_call(tmp_path, monkeypatch) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "provider-timeout-v4-run",
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
        unit.combat_skillkit_generation_runs.update(
            "provider-timeout-v4-run",
            status="RUNNING",
            current_stage="core_concept",
        )
    run = service._load_generation_run("provider-timeout-v4-run")
    prompt = service._build_stage_a_prompt(run)
    failure = _StagedGenerationFailure(
        code="COMBAT_SKILLKIT_AI_FAILED",
        message="Provider timeout",
        stage="core_concept",
        reason_code="PROVIDER_TIMEOUT",
        details={
            "failure_category": "provider",
            "reason_code": "PROVIDER_TIMEOUT",
            "provider_call_status": "FAILED",
        },
        audit={
            "stage": "core_concept",
            "outcome": "FAILED",
            "provider_call_status": "FAILED",
        },
    )

    def fail_before_response(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(service, "_invoke_stage", fail_before_response)
    with pytest.raises(_StagedGenerationFailure) as raised:
        service._generate_stage_with_auto_repair(
            run,
            None,
            "core_concept",
            prompt,
            lambda _turn: pytest.fail("provider failure must not reach validation"),
        )

    assert raised.value.details["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert raised.value.details["automatic_repair_reason"] == "PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE"
    assert provider.requests == []


def test_cancel_before_auto_repair_reservation_makes_no_second_provider_call(tmp_path, monkeypatch) -> None:
    concept = _concept_v2()
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(_mechanics_v2().model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    prompt_ready = threading.Event()
    release_prompt = threading.Event()
    original_builder = service._build_auto_repair_prompt

    def pause_before_reservation(*args, **kwargs):
        prompt_ready.set()
        assert release_prompt.wait(timeout=5)
        return original_builder(*args, **kwargs)

    monkeypatch.setattr(service, "_build_auto_repair_prompt", pause_before_reservation)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        assert prompt_ready.wait(timeout=5)
        cancelled = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/cancel"
        )
        assert cancelled.status_code == 200
        release_prompt.set()
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "CANCELLED"
    assert result["stage_status"]["core_concept"] == "SUCCEEDED"
    assert result["core_proposal"] == concept.model_dump(mode="json")
    assert result["error"]["details"]["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert result["error"]["details"]["automatic_repair_reason"] == "CANCELLED_BEFORE_REPAIR"
    assert not any(audit.get("attempt_kind") == "AI_REPAIR" for audit in result["audits"])
    assert len(provider.requests) == 2


def test_restart_marks_reserved_auto_repair_unknown_and_never_repeats_it(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    concept = _concept_v2().model_dump(mode="json")
    audits = [
        {
            "stage": "skill_mechanics",
            "outcome": "FAILED",
            "attempt_id": "initial-attempt",
            "attempt_kind": "INITIAL_GENERATION",
            "attempt_index": 1,
            "attempt_state": "COMPLETED",
            "provider_call_status": "RESPONSE_RECEIVED",
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        },
        {
            "stage": "skill_mechanics",
            "outcome": "IN_PROGRESS",
            "attempt_id": "reserved-repair",
            "attempt_kind": "AI_REPAIR",
            "attempt_index": 2,
            "attempt_state": "STARTING",
            "provider_call_status": "UNKNOWN",
            "usage": None,
        },
    ]
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "restart-v4-run",
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
        saved = unit.combat_skillkit_generation_runs.get("restart-v4-run")
        stage_status = dict(saved.stage_status)
        stage_status["core_concept"] = "SUCCEEDED"
        stage_status["skill_mechanics"] = "AI_REPAIRING"
        unit.combat_skillkit_generation_runs.update(
            "restart-v4-run",
            expected_revision=saved.revision,
            status="RUNNING",
            current_stage="skill_mechanics",
            stage_status=stage_status,
            core_proposal=concept,
            audits=audits,
        )

    assert service.recover_after_restart() == 1
    interrupted = service.get_ai_generation_run("restart-v4-run")
    assert interrupted["status"] == "INTERRUPTED_UNKNOWN"
    assert interrupted["stage_status"]["skill_mechanics"] == "INTERRUPTED_UNKNOWN"
    assert interrupted["audits"][1]["attempt_state"] == "INTERRUPTED_UNKNOWN"
    assert interrupted["audits"][1]["provider_call_status"] == "UNKNOWN"
    assert interrupted["resume_available"] is False
    with pytest.raises(WebApplicationError) as raised:
        service.resume_ai_generation_run("restart-v4-run")
    assert "模型调用上限" in raised.value.message
    assert provider.requests == []


def test_concurrent_repair_reservation_is_idempotent_and_counts_one_call(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "concurrent-v4-run",
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
        unit.combat_skillkit_generation_runs.update(
            "concurrent-v4-run",
            status="RUNNING",
            current_stage="core_concept",
        )
    initial_audit = {
        "stage": "core_concept",
        "outcome": "FAILED",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "provider_call_status": "RESPONSE_RECEIVED",
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
    }
    barrier = threading.Barrier(3)
    results: list[tuple[str | None, str]] = []

    def reserve() -> None:
        barrier.wait(timeout=5)
        results.append(service._reserve_auto_repair(
            "concurrent-v4-run",
            "core_concept",
            initial_audit,
            COMBAT_SKILLKIT_CONCEPT_IR_V2,
            repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
        ))

    workers = [threading.Thread(target=reserve) for _ in range(2)]
    for worker in workers:
        worker.start()
    barrier.wait(timeout=5)
    for worker in workers:
        worker.join(timeout=5)

    assert all(not worker.is_alive() for worker in workers)
    assert sum(reason == "RESERVED" for _attempt_id, reason in results) == 1
    assert sum(reason == "REPAIR_ALREADY_RESERVED" for _attempt_id, reason in results) == 1
    run = service._load_generation_run("concurrent-v4-run")
    assert len(run.audits) == 2
    assert sum(item.get("attempt_kind") == "AI_REPAIR" for item in run.audits) == 1
    assert provider.requests == []


def test_core_concept_truncation_is_repaired_once_without_restarting_later_stages(tmp_path) -> None:
    responses = [
        ('{"schema_version":"combat_skillkit_concept_ir_v1",', "length"),
        *_three_stage_responses(),
    ]
    provider = FakeProvider(responses)
    service, _ = _service(tmp_path, provider)
    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service),
        client=("127.0.0.1", 8000),
    ) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["core_proposal"] == _concept_v2().model_dump(mode="json")
    assert completed["audits"][0]["finish_reason"] == "length"
    assert completed["audits"][1]["attempt_kind"] == "AI_REPAIR"
    assert completed["audits"][1]["automatic_repair_status"] == "SUCCEEDED"
    assert len(provider.requests) == 4
    assert [audit["stage"] for audit in completed["audits"]] == [
        "core_concept", "core_concept", "skill_mechanics", "numeric_constellations"
    ]
    assert "玩家可见效果文本" in provider.requests[1]["messages"][0]["content"]


def test_numeric_stage_missing_target_is_corrected_without_repeating_a_or_b(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _numeric(concept, mechanics).model_dump(mode="python")
    missing_key = next(iter(numeric["values"]))
    numeric["values"].pop(missing_key)
    valid_numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric, ensure_ascii=False, default=float), "stop"),
        (json.dumps(valid_numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["core_proposal"] is not None
    assert completed["skill_proposal"] is not None
    assert set(completed["numeric_proposal"]["values"]) == set(valid_numeric.values)
    assert {
        key: Decimal(value)
        for key, value in completed["numeric_proposal"]["values"].items()
    } == {
        key: Decimal(value)
        for key, value in valid_numeric.values.items()
    }
    assert completed["audits"][2]["outcome"] == "FAILED"
    assert completed["audits"][3]["attempt_kind"] == "AI_REPAIR"
    assert completed["audits"][3]["automatic_repair_status"] == "SUCCEEDED"
    assert [audit["stage"] for audit in completed["audits"]] == [
        "core_concept", "skill_mechanics", "numeric_constellations", "numeric_constellations"
    ]
    assert len(provider.requests) == 4
    repair_request = json.dumps(provider.requests[3], ensure_ascii=False)
    assert "含糊描述" in provider.requests[3]["messages"][0]["content"]
    assert f"values.{missing_key}" in repair_request


def test_numeric_auto_repair_failure_keeps_stage_history_and_does_not_replay_provider(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    invalid_numeric = _numeric(concept, mechanics).model_dump(mode="python")
    invalid_numeric["values"].pop(next(iter(invalid_numeric["values"])))
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False, default=float), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(
            database_path=tmp_path / "studio.sqlite3",
            combat_designer_service=service,
        ),
        client=("127.0.0.1", 8000),
    ) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])
        with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
            saved = unit.combat_skillkit_generation_runs.get(accepted["run_id"])
            error = dict(saved.error)
            details = dict(error["details"])
            artifact_id = details.pop("diagnostic_artifact_id")
            details.pop("diagnostic_artifact_expires_at", None)
            details["diagnostic_artifact_status"] = "NOT_SAVED"
            error["details"] = details
            unit.combat_skillkit_generation_runs.update(
                saved.run_id,
                expected_revision=saved.revision,
                error=error,
            )
        service.response_artifact_store.delete(artifact_id)
        replay = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/replay-stage-c"
        )

    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert failed["error"]["details"]["diagnostic_artifact_status"] == "AVAILABLE"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert replay.status_code == 409
    assert replay.json()["error"]["details"]["diagnostic_artifact_status"] == "NOT_SAVED"
    assert len(provider.requests) == 4


def test_numeric_stage_reports_growth_anchor_expected_and_actual_type_without_values(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    payload = _numeric(concept, mechanics).model_dump(mode="python")
    payload["growth_curve_overrides"] = [{
        "curve_id": "q_custom_curve",
        "target_ids": ["damage_q_main_0"],
        "anchors": [
            {"level": 6, "factor": "not-a-number-private-value"},
            {"level": 12, "factor": "2.0"},
            {"level": 15, "factor": "2.5"},
        ],
    }]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(payload, ensure_ascii=False, default=float), "stop"),
        (json.dumps(payload, ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    error = failed["error"]["details"]["field_errors"][0]
    assert error["field_path"] == "growth_curve_overrides[0].anchors[0].factor"
    assert error["rule_code"] == "FIELD_TYPE_NUMBER"
    assert error["expected_type"] == "有限数值"
    assert error["actual_type"] == "string"
    assert error["repairability"] == "NOT_ASSESSED"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert "not-a-number-private-value" not in json.dumps(failed["error"], ensure_ascii=False)
    assert len(provider.requests) == 4


def test_legacy_growth_anchor_value_errors_have_safe_rule_mapping() -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    values = _numeric(concept, mechanics).values
    constellations = [item.model_dump(mode="python") for item in _numeric(concept, mechanics).constellations]
    invalid_anchors = [
        (
            {"level_1": "1.1", "level_6": "1.4", "level_12": "2", "level_15": "2.5"},
            "GROWTH_ANCHOR_LEVEL_1_INVALID",
        ),
        (
            {"level_1": "1", "level_6": "0", "level_12": "2", "level_15": "2.5"},
            "GROWTH_ANCHOR_VALUE_INVALID",
        ),
    ]

    for anchors, expected_rule in invalid_anchors:
        payload = {
            "schema_version": "combat_skillkit_numeric_ir_v1",
            "values": values,
            "growth_anchors": anchors,
            "constellations": constellations,
        }
        try:
            CombatSkillKitNumericIRV1.model_validate(payload)
        except ValidationError as error:
            details = _safe_validation_field_errors(error, payload)
        else:
            raise AssertionError("legacy invalid growth anchors must remain rejected")
        assert details[0]["field_path"] == "growth_anchors"
        assert details[0]["error_type"] == "value_error"
        assert details[0]["rule_code"] == expected_rule
        assert details[0]["actual_type"] == "object"
        assert json.dumps(details, ensure_ascii=False).find("1.1") == -1


def test_diagnostic_artifact_replay_and_delete_routes_reject_non_loopback_clients(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app, client=("192.0.2.10", 8000)) as client:
        replay = client.post("/api/combat-designer/ai/generation-runs/unknown/replay-stage-c")
        delete = client.delete("/api/combat-designer/ai/generation-runs/unknown/diagnostic-artifact")

    assert replay.status_code == 403
    assert delete.status_code == 403
    assert provider.requests == []


def test_mechanism_validation_failure_resumes_without_model_call(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    evaluations = iter([
        {
            "findings": [{"blocking": True, "field_path": "skills.q", "code": "SYNTHETIC_BLOCK"}],
            "canon": {"status": "NOT_RUN"},
            "kit": {},
        },
        {"findings": [], "canon": {"status": "NOT_RUN"}},
    ])
    service.evaluate = lambda _kit: next(evaluations)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "mechanism_validation"
        assert failed["stage_status"]["compile"] == "SUCCEEDED"
        assert failed["stage_status"]["mechanism_validation"] == "FAILED"
        assert failed["error"]["code"] == "COMBAT_SKILLKIT_MECHANISM_VALIDATION_FAILED"
        assert not any(audit.get("attempt_kind") == "AI_REPAIR" for audit in failed["audits"])

        resumed = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/resume"
        )
        assert resumed.status_code == 202
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["stage_status"]["mechanism_validation"] == "NOT_RUN"
    assert completed["stage_status"]["human_review"] == "REVIEW_REQUIRED"
    assert completed["current_stage"] == "human_review"
    assert len(provider.requests) == 3


def test_cancel_after_core_response_keeps_stage_a_and_skips_stage_b(tmp_path) -> None:
    started = threading.Event()
    release = threading.Event()
    responses = _three_stage_responses()
    provider = FakeProvider(
        responses,
        started=started,
        release=release,
    )
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        assert started.wait(timeout=5)
        cancelled = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/cancel"
        )
        assert cancelled.status_code == 200
        release.set()
        result = _poll(client, accepted["run_id"])
        assert result["status"] == "CANCELLED"
        assert result["core_proposal"] is not None
        assert result["stage_status"]["skill_mechanics"] == "CANCELLED"
        assert len(provider.requests) == 1
        resumed = client.post(f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/resume")
        assert resumed.status_code == 202, resumed.text
        completed = _poll(client, accepted["run_id"])

    assert result["status"] == "CANCELLED"
    assert completed["status"] == "SUCCEEDED"
    assert completed["resume_count"] == 1
    assert completed["core_proposal"] == result["core_proposal"]
    assert sum(audit.get("stage") == "core_concept" for audit in completed["audits"]) == 1
    assert len(provider.requests) == 3


def test_stage_b_prompt_does_not_repeat_brief_or_world_context(tmp_path) -> None:
    marker = "WORLD_CONTEXT_MARKER_ONLY_FOR_STAGE_A:" + ("已确认规则。" * 700)
    provider = FakeProvider(_three_stage_responses())
    class ContextAdapter(LocalCombatWorldAdapter):
        def get_character(self, character_id: str):
            character = super().get_character(character_id)
            character.context["summary"] = marker
            return character

        def standard_skill_growth_curve(self, _character_id=None):
            return {
                "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
                "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
            }

    service, _ = _service(tmp_path, provider, adapter=ContextAdapter())

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        _poll(client, accepted["run_id"])

    requests_json = [json.dumps(request["messages"], ensure_ascii=False) for request in provider.requests]
    assert marker in requests_json[0]
    assert all(marker not in item for item in requests_json[1:])
    assert BRIEF not in requests_json[1]
    assert BRIEF in requests_json[2]
    assert len(provider.requests) == 3


def test_complex_skill_stage_stays_under_contract_cap_and_completes(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _pad_mechanics(_mechanics_v2(), add_actions=7)
    numeric = _numeric(concept, mechanics)
    serialized = json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    response_characters = len(serialized)
    action_count = sum(
        len(skill.actions) + sum(len(mode.actions) for mode in skill.modes)
        for skill in mechanics.skills.values()
    )
    assert action_count == 18
    assert response_characters < COMPACT_OUTPUT_CHARACTER_BUDGETS["skill_mechanics"]
    assert response_characters < COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"]

    provider = FakeProvider(_three_stage_responses(concept, mechanics, numeric))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert completed["audits"][1]["output_token_budget"] == 8192
    assert len(provider.requests) == 3


def test_oversized_invalid_envelope_is_rejected_without_overwriting_completed_concept(tmp_path) -> None:
    concept = _concept_v2()
    oversized_mechanics = _mechanics_v2().model_dump(mode="json")
    oversized_mechanics["diagnostic_padding"] = "x" * 15000
    response_characters = len(json.dumps(
        oversized_mechanics,
        ensure_ascii=False,
        separators=(",", ":"),
    ))
    assert response_characters > COMPACT_OUTPUT_CHARACTER_BUDGETS["skill_mechanics"]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(oversized_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(oversized_mechanics, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["current_stage"] == "skill_mechanics"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["skill_proposal"] is None
    assert failed["error"]["code"] == "COMBAT_SKILLKIT_STAGE_RESPONSE_TOO_LARGE"
    assert failed["error"]["details"]["provider_call_status"] == "RESPONSE_RECEIVED"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert len(provider.requests) == 3


def test_unapplied_guided_skill_proposal_requires_new_consent_and_is_persisted_on_accept(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    support_mechanics = _mechanics_v2().model_dump(mode="json")["skills"]["support"]
    support_mechanics["description"] = "切换后触发一次协同打击。"
    skill_response = {
        "schema_version": "combat_authoring_skill_ir_v1",
        "slot": "support",
        "skill": support_mechanics,
    }

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted_run = _start(client)
        completed_run = _poll(client, accepted_run["run_id"])
        run_id = accepted_run["run_id"]
        draft_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"

        authoring = client.get(draft_url).json()
        partial = copy.deepcopy(authoring["draft"])
        partial["skills"].pop("support")
        saved_partial = client.put(draft_url, json={
            "expected_revision": authoring["revision"],
            "base_draft": authoring["draft"],
            "draft": partial,
        })
        assert saved_partial.status_code == 200, saved_partial.text
        authoring = saved_partial.json()
        assert "support" in authoring["missing_slots"]
        assert authoring["completion_plan"] == {
            "missing_core_concept": False,
            "missing_skill_slots": ["support"],
            "needs_numeric": False,
        }

        provider.responses.append((json.dumps(skill_response, ensure_ascii=False), "stop"))
        proposal_url = f"{draft_url}/propose-skill"
        proposal_payload = {
            "slot": "support",
            "instruction": "补全缺失的支援技能。",
            "expected_revision": authoring["revision"],
        }
        proposal_response = client.post(proposal_url, json=proposal_payload)
        assert proposal_response.status_code == 200, proposal_response.text
        proposal = proposal_response.json()
        assert proposal["skill"]["name"]
        assert len(provider.requests) == 4

        repeated = client.post(proposal_url, json=proposal_payload)
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "COMBAT_AUTHORING_UNAPPLIED_PROPOSAL_REQUIRES_CONSENT"
        assert len(provider.requests) == 4

        completed_draft = copy.deepcopy(authoring["draft"])
        completed_draft["skills"]["support"] = proposal["skill"]
        saved_complete = client.put(draft_url, json={
            "expected_revision": proposal["expected_revision"],
            "base_draft": authoring["draft"],
            "draft": completed_draft,
        })
        assert saved_complete.status_code == 200, saved_complete.text

        refreshed_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        saved_attempt = next(
            audit for audit in refreshed_run["audits"]
            if audit.get("stage") == "authoring_skill" and audit.get("target_slot") == "support"
        )
        assert saved_attempt["proposal_applied"] is True
        assert saved_attempt["applied_draft_revision"] == saved_complete.json()["revision"]
        assert completed_run["status"] == "SUCCEEDED"
