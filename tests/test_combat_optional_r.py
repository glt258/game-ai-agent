"""Optional R is an explicit design request, not a permanent NO_SKILL decision."""

import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2

from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringSkillIRV1,
    CreativeIRValidationError,
    extract_authoring_draft,
)
from web.app import create_app
from web.services.combat_designer import _validate_authoring_skill_proposal


def _r_response():
    return {"schema_version": "combat_authoring_skill_ir_v1", "slot": "r",
            "skill": _mechanics_v2(has_r=True).model_dump(mode="json")["skills"]["r"]}


def _assert_authoring_draft_unchanged(before, after, *, pending_attempt=None):
    """An accepted request adds exactly one review gate, never a Draft edit."""
    expected = {
        key: value for key, value in before.items() if key != "linked_generation_run"
    }
    stable_after = {
        key: value for key, value in after.items() if key != "linked_generation_run"
    }
    if pending_attempt is not None:
        [proposal] = after["linked_generation_run"]["authoring_skill_proposals"]
        assert proposal["attempt_id"] == pending_attempt and proposal["slot"] == "r"
        assert not expected["finalization_blockers"]
        expected["finalization_blockers"] = [{
            "attempt_id": pending_attempt,
            "rule_code": "PROPOSAL_REVIEW_REQUIRED",
            "field_path": "review.pending_proposals",
            "message": "技能 AI 提案仍待接受或拒绝。",
            "proposal_kind": "skill",
            "step": "skills",
            "status": "REVIEW_REQUIRED",
            "compatibility_status": "CURRENT",
            "target_slot": "r",
        }]
    assert stable_after == expected


def test_single_skill_schema_requires_defined():
    schema = CombatAuthoringSkillIRV1.model_json_schema()
    skill = schema["$defs"][schema["properties"]["skill"]["$ref"].split("/")[-1]]
    assert skill["properties"]["status"].get("const") == "DEFINED"


def test_stored_v1_r_event_semantics_are_checked_without_fixture_conversion():
    """V1 replay bypasses no validator, and legal on-use R damage stays supported."""
    source = _authoring_response()
    record = {"draft": extract_authoring_draft(source, "legacy", core_concept=_concept_v2().model_dump(mode="json")).model_dump(mode="json")}
    run = SimpleNamespace(run_id="legacy", skill_proposal=source, audits=[])
    proposal = _r_response()
    proposal["skill"]["actions"][0]["machine_event"] = "on_use"
    assert _validate_authoring_skill_proposal(run, record, "r", proposal).skill.actions[0].machine_event == "on_use"
    proposal["skill"]["actions"][0]["machine_event"] = "legal_support_switch"
    with pytest.raises(CreativeIRValidationError) as caught:
        _validate_authoring_skill_proposal(run, record, "r", proposal)
    assert any(issue["rule_code"] == "ACTION_EVENT_UNSUPPORTED" for issue in caught.value.details["issues"])


@pytest.mark.parametrize("source_edited", [False, True])
def test_r_state_dependency_requires_matching_saved_source(source_edited):
    """A real saved creator enables R; changed prose cannot inherit stale proof."""
    source = _authoring_response()
    source["states"].append({"state_id": "r_test_mark", "name": "受控标记", "purpose": "用于 R 消费联动", "lifecycle": "timed"})
    source["skills"]["e"]["actions"] = [{"kind": "state_apply", "machine_event": "direct_hit", "trigger_text": "E命中", "target": "enemy", "reference_id": "r_test_mark", "state_operation": "create_after_direct_hit"}]
    record = {"draft": extract_authoring_draft(source, "test", core_concept=_concept_v2().model_dump(mode="json")).model_dump(mode="json")}
    run = SimpleNamespace(run_id="test", skill_proposal=source, audits=[])
    proposal = _r_response()
    damage = proposal["skill"]["actions"][0]
    damage.update(machine_event="state_consumed", condition_state_id="r_test_mark")
    proposal["skill"]["actions"] = [{"kind": "state_consume", "machine_event": "direct_hit", "trigger_text": "R命中", "target": "enemy", "reference_id": "r_test_mark", "state_operation": "consume_on_direct_hit"}, damage]
    if source_edited:
        record["draft"]["skills"]["e"]["actions"] = ["用户已改写 E，不能再用旧 IR 证明状态来源"]
        with pytest.raises(CreativeIRValidationError) as caught:
            _validate_authoring_skill_proposal(run, record, "r", proposal)
        assert any(issue["rule_code"] == "STATE_CREATION_PATH_REQUIRED" for issue in caught.value.details["issues"])
    else:
        assert _validate_authoring_skill_proposal(run, record, "r", proposal).skill.status == "DEFINED"


@pytest.mark.parametrize("initial", ["blank", "NO_SKILL", "configured"])
def test_optional_r_review_save_roundtrip(tmp_path, initial):
    authoring = _authoring_response()
    if initial == "configured":
        authoring["skills"]["r"] = _r_response()["skill"]
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), authoring, _r_response(),
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        if initial == "blank":
            before["draft"]["r_status"] = "UNKNOWN"
            before = client.put(url, json={"expected_revision": before["revision"], "draft": before["draft"]}).json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "instruction": "主动创建完整 R", "expected_revision": before["revision"]})
        assert response.status_code == 200, response.text
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=response.json()["attempt_id"])
        prompt = provider.requests[-1]["messages"]
        prompt_text = json.dumps(prompt, ensure_ascii=False)
        assert "target_operation" in prompt_text and "mechanic_contract" in prompt_text
        assert "NO_SKILL" in prompt_text and "DEFINED" in prompt_text
        edited = copy.deepcopy(before["draft"])
        edited["skills"]["r"] = response.json()["skill"]
        edited["r_status"] = "DEFINED"
        saved = client.put(url, json={"expected_revision": before["revision"], "draft": edited})
        assert saved.status_code == 200, saved.text
        loaded = client.get(url).json()
        assert loaded["draft"]["skills"]["r"] == response.json()["skill"]
        for slot in ("basic_attack", "passive", "e", "q", "support"):
            assert loaded["draft"]["skills"][slot] == before["draft"]["skills"][slot]
        assert loaded["draft"]["numeric"] == before["draft"]["numeric"]
        stale = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert stale.status_code == 409
    assert len(provider.requests) == 3


@pytest.mark.parametrize("invalid", ["NO_SKILL", "event", "state", "resource"])
def test_optional_r_invalid_mechanics_bounded_repair(tmp_path, invalid):
    bad = _r_response()
    if invalid == "NO_SKILL":
        bad["skill"] = {"status": "NO_SKILL"}
    elif invalid == "event":
        # R on_use damage is supported by the optional-R lowerer. A Support
        # switch event on R still has no legal consumer in the shared contract.
        bad["skill"]["actions"][0]["machine_event"] = "legal_support_switch"
    elif invalid == "state":
        bad["skill"]["actions"][0].update(machine_event="state_consumed", condition_state_id="missing_state")
    else:
        bad["skill"]["actions"] = [{"kind": "resource_gain", "trigger_text": "命中", "target": "self", "reference_id": _concept_v2().resources[0].resource_id, "machine_event": "direct_hit", "detail": "R 不得擅自扩大 Stage A 资源槽位绑定"}]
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
        _assert_authoring_draft_unchanged(before, client.get(url).json())
        assert response.json()["error"]["details"]["field_errors"]
        if invalid == "resource":
            assert any(issue["rule_code"] == "RESOURCE_DIRECTION_CONFLICT" for issue in response.json()["error"]["details"]["field_errors"])
        if invalid == "event":
            assert any(issue["rule_code"] == "ACTION_EVENT_UNSUPPORTED" for issue in response.json()["error"]["details"]["field_errors"])
        if invalid == "state":
            assert any(issue["rule_code"] == "STATE_CONSUMPTION_PRECONDITION_REQUIRED" for issue in response.json()["error"]["details"]["field_errors"])
        assert "field_errors" in json.dumps(provider.requests[-1])
    assert len(provider.requests) == 4


def test_optional_r_repairs_no_skill_then_rejects_without_mutation(tmp_path):
    """Replay the real failure's response shape, then a valid bounded correction."""
    bad = {"slot": "r", "skill": {"status": "NO_SKILL"}}
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), _authoring_response(), bad, _r_response(),
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
        response = client.post(url + "/propose-skill", json={"slot": "r", "expected_revision": before["revision"]})
        assert response.status_code == 200, response.text
        assert response.json()["provider_call_count"] == 2
        attempt = response.json()["attempt_id"]
        _assert_authoring_draft_unchanged(before, client.get(url).json(), pending_attempt=attempt)
        rejected = client.post(f"{url}/proposals/{attempt}/reject")
        assert rejected.status_code == 200, rejected.text
        _assert_authoring_draft_unchanged(before, client.get(url).json())
        assert not rejected.json()["authoring_skill_proposals"]
    assert len(provider.requests) == 4
