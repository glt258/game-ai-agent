"""A partly invalid numeric response stays reviewable without becoming applicable."""
import copy
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import (
    _authoring_response,
    _clone_completed_run_as_legacy_full,
    _start_authoring,
    _url,
)
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_numeric_generation_browser import (
    _complete_numeric_proposal,
    _numeric_proposal_with_basis,
)
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2

from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    SkillMechanicIRV2,
    bind_authoring_skill_mechanic,
    extract_authoring_draft,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import _authoring_c3_rule_values


def test_constellation_prose_does_not_create_numeric_targets_without_typed_modifiers():
    draft = CombatAuthoringDraftV1.model_validate({"run_id": "synthetic", "character_name": "药师", "numeric": {"constellations": [
        {"id": "C1", "name": "留一手", "effect": "命中时额外获得1层；消耗至多3层。"},
    ]}})
    proposal = CombatAuthoringNumericIRV1(values=[
        {"authoring_id": "c1_return_amount", "label": "一命额外获取", "value": "1", "unit": "层"},
        {"authoring_id": "c1_max_cost", "label": "一命最大消耗层数", "value": "3", "unit": "层"},
    ])
    bound, errors = build_authoring_numeric_catalog(draft).resolve(proposal)
    assert len(errors) == 2
    assert all(error["rule_code"] == "NUMERIC_TARGET_REFERENCE_REQUIRED" for error in errors)
    assert all(entry.target_id is None for entry in bound.values)
    assert not any(target.get("constellation_id") == "C1"
                   for target in build_authoring_numeric_catalog(draft).targets.values())


def _seed_numeric_draft(client, run_id):
    url = _url(run_id)
    current = client.get(url).json()
    preview = current.get("typed_mechanic_preview")
    if preview is not None:
        candidate = copy.deepcopy(current["draft"])
        candidate["typed_states"] = [item["typed_state"] for item in preview["states"]]
        for slot, mechanic in preview["skills"].items():
            candidate["skills"][slot]["typed_mechanic"] = mechanic
        slots = list(preview["skills"])
        payload = {
            "expected_revision": current["revision"],
            "draft": candidate,
            "structured_mechanic_slots": slots,
            "confirm_structured_mechanic_slots": slots,
        }
        if preview["states"]:
            payload.update({
                "confirm_structured_states": True,
                "structured_state_sources": [{
                    "source_index": item["source_index"],
                    "kind": "state",
                    "state_id": item["typed_state"]["state_id"],
                } for item in preview["states"]],
            })
        accepted = client.put(url, json=payload)
        assert accepted.status_code == 200, accepted.text
        current = accepted.json()
    else:
        sync = current.get("typed_mechanic_sync", {}).get("skills", {})
        assert all(sync.get(slot) == "CURRENT" for slot in ("basic_attack", "passive", "e", "q", "support"))
    effect, slots = _authoring_c3_rule_values(include_r=False)
    constellations = [{"id": f"C{i}", "name": f"测试{i}", "effect": "保留现有设计"} for i in range(1, 7)]
    constellations[2].update({"effect": effect, "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": slots}})
    draft = {**current["draft"], "numeric": {"values": [], "constellations": constellations}}
    response = client.put(url, json={"expected_revision": current["revision"], "base_draft": current["draft"], "draft": draft})
    assert response.status_code == 200, response.text
    return response.json()


def _seed_pending_numeric_audit(service, run_id, revision, values, attempt_id):
    """Keep a synthetic pending numeric proposal in the isolated run audit."""
    payload = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": copy.deepcopy(values),
        "constellations": [],
        "rotations": [],
    }
    with PersistenceUnitOfWork(service.database_path) as unit:
        stored_run = unit.combat_skillkit_generation_runs.get(run_id)
        audit = {
            "stage": "authoring_numeric",
            "attempt_id": attempt_id,
            "attempt_state": "COMPLETED",
            "attempt_kind": "USER_NUMERIC_PROPOSAL",
            "proposal_scope": "numbers",
            "expected_revision": revision,
            "outcome": "FAILED",
            "provider_call_status": "RESPONSE_RECEIVED",
            "numeric_validation_passed": False,
            "numeric_draft_saved": True,
            "numeric_draft_saved_value_ids": [item["authoring_id"] for item in values],
            "proposal_payload": payload,
        }
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=stored_run.revision,
            audits=[*stored_run.audits, audit],
        )


def _route_browser_api_to_test_client(page, client, run_id):
    """Keep original-page UI traffic while routing every API write to temporary SQLite."""
    mutations = []
    authoring_url = _url(run_id)

    def route_api(route):
        request = route.request
        path = "/api/" + request.url.split("/api/", 1)[1]
        if request.method != "GET":
            mutations.append((request.method, path))
        if path == "/api/combat-designer/characters":
            route.fulfill(json={
                "schema_version": "combat-designer-roster/2.0",
                "characters": [{
                    "character_id": "test_striker",
                    "display_name": "合成测试角色",
                    "source_status": "CURRENT",
                    "source_fingerprint": "isolated-numeric-repair",
                    "combat_identity": {},
                    "design_version": "isolated-test",
                }],
            })
            return
        if path == "/api/settings/llm":
            route.fulfill(json={
                "schema_version": "web-llm-provider-settings/0.1",
                "configuration_source": "user_settings",
                "configuration_status": "ready",
                "provider": "deepseek",
                "model": "deepseek-flash",
                "base_url": "https://api.deepseek.com",
                "api_key_configured": True,
                "api_key_masked": "••••••••",
                "credential_source": "user_settings",
                "providers": [],
                "error_code": None,
            })
            return
        if path == "/api/combat-designer/provider-budget":
            route.fulfill(json={
                "schema_version": "combat-provider-budget-status/1.0",
                "guard_version": "combat-provider-transport-budget/1.0",
                "guard_enabled": True,
                "ready": True,
                "provider": "fake",
                "model": "offline-fake",
                "configuration_error": None,
                "max_transport_attempts": 6,
                "max_attempts_per_logical_call": 3,
                "stage_b_max_auto_repairs": 1,
                "output_token_budgets": {
                    "stage_a": 3072,
                    "stage_b_mechanics": 8192,
                    "stage_b_initial_values": 8192,
                    "stage_c": 8192,
                },
                "cost_estimate": "UNKNOWN",
            })
            return
        response = client.request(
            request.method,
            path,
            content=request.post_data_buffer,
            headers={"Content-Type": "application/json"},
        )
        route.fulfill(status=response.status_code, body=response.content, content_type="application/json")

    page.route("**/api/**", route_api)
    return mutations, authoring_url


def test_invalid_numeric_response_survives_reload_and_free_revalidation(tmp_path):
    concept, authoring = _concept_v2(), _authoring_response()
    complete = _complete_numeric_proposal(authoring, concept)
    broken = copy.deepcopy(complete)
    broken["values"][0]["unit"] = "unknown_unit"
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(_numeric_proposal_with_basis(broken)), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        before = _seed_numeric_draft(client, run_id)
        failed = client.post(url + "/propose-numeric", json={"proposal_scope": "numbers", "expected_revision": before["revision"], "allow_unapplied_retry": True})
        assert failed.status_code == 422
        review = failed.json()["error"]["details"]["numeric_proposal"]
        assert review["status"] == "VALIDATION_FAILED"
        assert len(review["numeric"]["values"]) == len(broken["values"])
        assert review["validation_issues"][0]["parameter_label"]
        restored = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]
        assert restored["attempt_id"] == review["attempt_id"]
        assert restored["status"] == "VALIDATION_FAILED"
        assert client.get(url).json()["draft"] == before["draft"]
        forged = copy.deepcopy(before['draft'])
        forged['numeric']['values'] = complete['values']
        blocked = client.put(url, json={'expected_revision': before['revision'], 'draft': forged, 'base_draft': before['draft'],
            'accepted_numeric_proposal_id': review['attempt_id'], 'accepted_numeric_value_ids': ids_from(complete)})
        assert blocked.status_code == 409
        assert client.get(url).json()['revision'] == before['revision']
        # Older failed audits have only the encrypted artifact. Reading them
        # must restore a review without writing a replacement body to SQLite.
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            audits = copy.deepcopy(run.audits)
            audits[-1].pop('proposal_payload')
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=audits)
        recovered = client.get(f'/api/combat-designer/ai/generation-runs/{run_id}').json()['authoring_numeric_proposal']
        assert len(recovered['numeric']['values']) == len(broken['values'])
        assert recovered['design_basis_status'] == 'PROVIDED'
        assert len(recovered['design_basis']['parameter_rationales']) == len(broken['values'])
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert 'proposal_payload' not in unit.combat_skillkit_generation_runs.get(run_id).audits[-1]
        endpoint = url + f"/numeric-proposals/{review['attempt_id']}/validate"
        pending_saved = client.post(endpoint, json={
            "expected_revision": before["revision"],
            "numeric": broken,
            "save_as_draft": True,
            "selected_value_ids": ids_from(broken),
        })
        assert pending_saved.status_code == 200, pending_saved.text
        assert pending_saved.json()["numeric_draft_saved"] is True
        assert pending_saved.json()["numeric_draft_saved_value_ids"] == ids_from(broken)
        assert pending_saved.json()["status"] == "VALIDATION_FAILED"
        assert client.get(url).json()["draft"] == before["draft"]
        recovered_pending = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]
        assert recovered_pending["numeric_draft_saved"] is True
        assert len(recovered_pending["numeric"]["values"]) == len(broken["values"])
        validated = client.post(endpoint, json={"expected_revision": before["revision"], "numeric": complete})
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "REVIEW_REQUIRED"
        assert validated.json()["numeric_draft_saved"] is True
        assert not validated.json()["validation_issues"]
        assert len(provider.requests) == 3  # Revalidation is deterministic, never another model call.
        assert client.get(url).json()["draft"] == before["draft"]
        reduced = copy.deepcopy(complete)
        reduced["values"].pop()
        assert client.post(endpoint, json={"expected_revision": before["revision"], "numeric": reduced}).status_code == 409
        assert client.post(endpoint, json={"expected_revision": before["revision"] - 1, "numeric": complete}).status_code == 409
        accepted = copy.deepcopy(before['draft'])
        accepted['numeric']['values'] = validated.json()['numeric']['values']
        saved = client.put(url, json={'expected_revision': before['revision'], 'base_draft': before['draft'], 'draft': accepted,
            'accepted_numeric_proposal_id': review['attempt_id'], 'accepted_numeric_value_ids': ids_from(complete)})
        assert saved.status_code == 200, saved.text
        assert saved.json()['revision'] == before['revision'] + 1
        assert saved.json()['draft']['skills'] == before['draft']['skills']
        assert saved.json()['draft']['numeric']['constellations'] == before['draft']['numeric']['constellations']


def ids_from(numeric):
    return [entry['authoring_id'] for entry in numeric['values']]


def test_known_design_gap_does_not_trigger_another_model_call_and_can_be_rejected(tmp_path):
    concept, authoring = _concept_v2(), _authoring_response()
    complete = _complete_numeric_proposal(authoring, concept)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode='json')), 'stop'),
        (json.dumps(authoring), 'stop'),
        (json.dumps(_numeric_proposal_with_basis(complete)), 'stop'),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, run_id)
        incomplete = copy.deepcopy(before['draft'])
        incomplete['states'][0] = '尚未关联 · 定时效果 · timed'
        saved = client.put(_url(run_id), json={'expected_revision': before['revision'], 'base_draft': before['draft'], 'draft': incomplete}).json()
        request = {'expected_revision': saved['revision'], 'proposal_scope': 'numbers', 'allow_unapplied_retry': True}
        failed = client.post(_url(run_id)+'/propose-numeric', json=request)
        assert failed.status_code == 422
        review = failed.json()['error']['details']['numeric_proposal']
        repeated = client.post(_url(run_id)+'/propose-numeric', json=request)
        assert repeated.status_code == 422
        assert repeated.json()['error']['details']['provider_call_count'] == 0
        assert len(provider.requests) == 3
        rejected = client.post(_url(run_id)+f"/proposals/{review['attempt_id']}/reject")
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()['authoring_numeric_proposal'] is None
        assert client.get(_url(run_id)).json()['draft'] == saved['draft']


def test_numeric_issue_repair_reuses_exact_value_from_saved_pending_proposal(tmp_path):
    """An exact pending target is reviewed locally and does not call the provider again."""
    concept, authoring = _concept_v2(), _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, run_id)
        complete = _complete_numeric_proposal(authoring, concept)
        target_value = next(item for item in complete["values"] if item["authoring_id"] == "skill_q_cooldown_seconds")
        numeric_values = copy.deepcopy(complete["values"])
        while len(numeric_values) < 33:
            index = len(numeric_values)
            numeric_values.append({
                "authoring_id": f"legacy_parameter_{index}",
                "label": f"保留参数 {index}",
                "value": "1",
                "unit": "%",
                "target_id": None,
                "level_12": None,
                "level_15": None,
                "level_values": [],
            })
        pending_attempt_id = "a" * 32
        pending_payload = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": numeric_values,
            "constellations": [],
            "rotations": [],
        }
        with PersistenceUnitOfWork(service.database_path) as unit:
            stored_run = unit.combat_skillkit_generation_runs.get(run_id)
            audit = {
                "stage": "authoring_numeric",
                "attempt_id": pending_attempt_id,
                "attempt_state": "COMPLETED",
                "attempt_kind": "USER_NUMERIC_PROPOSAL",
                "proposal_scope": "numbers",
                "expected_revision": before["revision"],
                "outcome": "FAILED",
                "provider_call_status": "RESPONSE_RECEIVED",
                "numeric_validation_passed": False,
                "numeric_draft_saved": True,
                "numeric_draft_saved_value_ids": [item["authoring_id"] for item in numeric_values],
                "proposal_payload": pending_payload,
            }
            unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=stored_run.revision,
                audits=[*stored_run.audits, audit],
            )

        response = client.post(_url(run_id) + "/propose-numeric", json={
            "expected_revision": before["revision"],
            "repair_target_id": target_value["target_id"],
            "repair_source_attempt_id": pending_attempt_id,
            "repair_source_authoring_id": target_value["authoring_id"],
            "instruction": "只复用已有 Q 冷却参数，不重新生成其他参数。",
        })

        assert response.status_code == 200, response.text
        repaired = response.json()
        assert repaired["reused_existing_proposal"] is True
        assert repaired["provider_call_count"] == 0
        assert repaired["target_authoring_id"] == target_value["authoring_id"]
        assert repaired["repair_target_id"] == target_value["target_id"]
        repaired_value = repaired["numeric"]["values"][0]
        assert len(repaired["numeric"]["values"]) == 1
        assert {key: repaired_value[key] for key in target_value} == target_value
        assert repaired_value["target_fingerprint"]
        assert len(provider.requests) == 2
        assert client.get(_url(run_id)).json()["draft"] == before["draft"]
        repeated = client.post(_url(run_id) + "/propose-numeric", json={
            "expected_revision": before["revision"],
            "repair_target_id": target_value["target_id"],
            "repair_source_attempt_id": pending_attempt_id,
            "repair_source_authoring_id": target_value["authoring_id"],
            "instruction": "只复用已有 Q 冷却参数，不重新生成其他参数。",
        })
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["attempt_id"] == repaired["attempt_id"]
        assert repeated.json()["duplicate_request_reused"] is True
        assert len(provider.requests) == 2

        validated = client.post(
            _url(run_id) + f"/numeric-proposals/{repaired['attempt_id']}/validate",
            json={"expected_revision": before["revision"], "numeric": repaired["numeric"]},
        )
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "REVIEW_REQUIRED"
        assert validated.json()["validation_issues"] == []

        accepted = copy.deepcopy(before["draft"])
        accepted["numeric"]["values"] = validated.json()["numeric"]["values"]
        saved = client.put(_url(run_id), json={
            "expected_revision": before["revision"],
            "base_draft": before["draft"],
            "draft": accepted,
            "accepted_numeric_proposal_id": repaired["attempt_id"],
            "accepted_numeric_value_ids": [target_value["authoring_id"]],
        })
        assert saved.status_code == 200, saved.text
        assert [item["authoring_id"] for item in saved.json()["draft"]["numeric"]["values"]] == [target_value["authoring_id"]]
        with PersistenceUnitOfWork(service.database_path) as unit:
            refreshed_run = unit.combat_skillkit_generation_runs.get(run_id)
            original_pending = next(audit for audit in refreshed_run.audits if audit.get("attempt_id") == pending_attempt_id)
            assert len(original_pending["proposal_payload"]["values"]) == 33
        assert len(provider.requests) == 2


def test_numeric_issue_repair_generates_one_missing_r_cooldown_target(tmp_path):
    """A real missing target uses the exact catalog key and accepts only its scoped value."""
    concept, authoring = _concept_v2(), _authoring_response()
    cooldown_response = _numeric_proposal_with_basis({
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{
            "authoring_id": "skill_r_cooldown_seconds",
            "target_id": "skill_r_cooldown_seconds",
            "label": "R 技能冷却时间",
            "value": "24",
            "unit": "seconds",
            "level_12": None,
            "level_15": None,
            "level_values": [],
        }],
        "constellations": [],
        "rotations": [],
    })
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(cooldown_response), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, run_id)
        draft = copy.deepcopy(before["draft"])
        draft["r_status"] = "DEFINED"
        typed_r = _mechanics_v2(has_r=True).skills["r"]
        projected_r = extract_authoring_draft(
            {"skills": {"r": typed_r.model_dump(mode="json")}}, draft["run_id"]
        ).skills["r"]
        draft["skills"]["r"] = bind_authoring_skill_mechanic(projected_r, typed_r).model_dump(mode="json")
        saved = client.put(_url(run_id), json={
            "expected_revision": before["revision"],
            "base_draft": before["draft"],
            "draft": draft,
            "structured_mechanic_slots": ["r"],
            "confirm_structured_mechanic_slots": ["r"],
        })
        assert saved.status_code == 200, saved.text
        before_repair = saved.json()
        assert "skill_r_cooldown_seconds" in {
            target["key"] for target in before_repair["numeric_target_catalog"]["targets"]
        }

        response = client.post(_url(run_id) + "/propose-numeric", json={
            "expected_revision": before_repair["revision"],
            "repair_target_id": "skill_r_cooldown_seconds",
            "instruction": "只为 R 补充冷却时间。",
        })
        assert response.status_code == 200, response.text
        repaired = response.json()
        assert repaired["target_authoring_id"] == "skill_r_cooldown_seconds"
        assert repaired["repair_target_id"] == "skill_r_cooldown_seconds"
        assert repaired["proposal_scope"] == "numbers"
        assert [item["authoring_id"] for item in repaired["numeric"]["values"]] == ["skill_r_cooldown_seconds"]
        assert repaired["numeric"]["values"][0]["value"] == "24"
        assert repaired["validation_issues"] == []
        assert len(provider.requests) == 3
        assert client.get(_url(run_id)).json()["draft"]["numeric"]["values"] == []

        validated = client.post(
            _url(run_id) + f"/numeric-proposals/{repaired['attempt_id']}/validate",
            json={"expected_revision": before_repair["revision"], "numeric": repaired["numeric"]},
        )
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "REVIEW_REQUIRED"
        assert validated.json()["validation_issues"] == []

        accepted = copy.deepcopy(before_repair["draft"])
        accepted["numeric"]["values"] = validated.json()["numeric"]["values"]
        saved_numeric = client.put(_url(run_id), json={
            "expected_revision": before_repair["revision"],
            "base_draft": before_repair["draft"],
            "draft": accepted,
            "accepted_numeric_proposal_id": repaired["attempt_id"],
            "accepted_numeric_value_ids": ["skill_r_cooldown_seconds"],
        })
        assert saved_numeric.status_code == 200, saved_numeric.text
        assert saved_numeric.json()["draft"]["numeric"]["values"][0]["authoring_id"] == "skill_r_cooldown_seconds"
        assert saved_numeric.json()["draft"]["skills"] == before_repair["draft"]["skills"]
        assert len(provider.requests) == 3


def test_numeric_issue_repair_rejects_unresolved_mechanism_without_provider_call(tmp_path):
    concept, authoring = _concept_v2(), _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, run_id)
        response = client.post(_url(run_id) + "/propose-numeric", json={
            "expected_revision": before["revision"],
            "repair_target_id": "state_undefined_aura_duration_seconds",
            "instruction": "补齐光环持续时间。",
        })
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "COMBAT_NUMERIC_TARGET_REPAIR_REQUIRES_MECHANISM"
        assert response.json()["error"]["details"]["provider_call_count"] == 0
        assert "mechanism_gap" in response.json()["error"]["details"]
        assert len(provider.requests) == 2
        assert client.get(_url(run_id)).json()["draft"] == before["draft"]


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get("COMBAT_NUMERIC_BROWSER_ACCEPTANCE") != "1", reason="Requires the isolated Combat browser frontend")
def test_r_cooldown_numeric_repair_runs_and_accepts_in_original_browser(tmp_path, combat_browser_url):
    """A real page click requests only the missing R cooldown and writes only that value to temp SQLite."""
    from playwright.sync_api import expect, sync_playwright

    concept, authoring = _concept_v2(), _authoring_response()
    numeric_response = _numeric_proposal_with_basis({
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{
            "authoring_id": "skill_r_cooldown_seconds",
            "target_id": "skill_r_cooldown_seconds",
            "label": "R 技能冷却时间",
            "value": "24",
            "unit": "seconds",
            "level_12": None,
            "level_15": None,
            "level_values": [],
        }],
        "constellations": [],
        "rotations": [],
    })
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(numeric_response), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, run_id)
        draft = copy.deepcopy(before["draft"])
        draft["r_status"] = "DEFINED"
        draft["skills"]["r"] = {
            "name": "返场录音",
            "description": "独立施放的 R 技能。",
            "trigger": "点击 R 键施放。",
            "actions": ["damage · on_use · enemy · percent_atk"],
            "required_numeric_fields": ["skill_r_cooldown_seconds"],
        }
        saved = client.put(_url(run_id), json={
            "expected_revision": before["revision"],
            "base_draft": before["draft"],
            "draft": draft,
        })
        assert saved.status_code == 200, saved.text
        before_repair = saved.json()
        expected_issue = next(issue for issue in before_repair["validation"]["issues"]
                              if issue["field_path"] == "numeric.values.skill_r_cooldown_seconds")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})
            mutations, authoring_url = _route_browser_api_to_test_client(page, client, run_id)
            dialogs = []
            requests = []
            page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
            page.on("request", lambda request: requests.append(request.post_data_json)
                    if request.method == "POST" and request.url.endswith("/authoring-draft/propose-numeric") else None)
            page.goto(combat_browser_url(f"/skills?character_id=test_striker&draft_id={before_repair['draft_id']}"))
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="review"]').click()
            issue_row = editor.get_by_label("当前草稿问题").get_by_role("listitem").filter(has_text=expected_issue["message"])
            repair_button = issue_row.get_by_role("button", name="AI 修复此问题")
            expect(repair_button).to_be_visible()
            with page.expect_request(
                lambda request: request.method == "POST" and request.url.endswith("/authoring-draft/propose-numeric"),
                timeout=10000,
            ) as request_info:
                repair_button.click()
            request = request_info.value
            assert request.post_data_json["repair_target_id"] == "skill_r_cooldown_seconds"
            assert request.post_data_json["target_authoring_id"] is None
            numeric_panel = editor.get_by_label("技能与命座数值设计")
            proposal = numeric_panel.get_by_label("数值方案审核")
            expect(proposal).to_be_visible(timeout=20000)
            item = proposal.locator('[data-numeric-id="skill_r_cooldown_seconds"]')
            expect(item).to_be_visible()
            expect(item.get_by_label("R冷却时间 AI建议基础数值")).to_have_value("24")
            assert len(requests) == 1
            assert dialogs == []
            assert len(provider.requests) == 3

            evidence_dir = Path(os.environ.get("COMBAT_NUMERIC_EVIDENCE_DIR", str(tmp_path)))
            evidence_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(evidence_dir / "numeric-repair-r-cooldown-review.png"), full_page=True)
            proposal.screenshot(path=str(evidence_dir / "numeric-repair-r-cooldown-proposal.png"))

            with page.expect_response(lambda response: response.request.method == "PUT"
                and response.url.endswith("/authoring-draft"), timeout=15000) as saved_response:
                proposal.get_by_role("button", name="接受并保存数值").click()
            assert saved_response.value.ok, saved_response.value.text()
            formal_after_accept = client.get(authoring_url).json()
            assert [item["authoring_id"] for item in formal_after_accept["draft"]["numeric"]["values"]] == ["skill_r_cooldown_seconds"]
            assert formal_after_accept["draft"]["numeric"]["values"][0]["value"] == "24"
            assert formal_after_accept["draft"]["skills"] == before_repair["draft"]["skills"]
            assert not any(issue["field_path"] == "numeric.values.skill_r_cooldown_seconds"
                           for issue in formal_after_accept["validation"]["issues"])
            assert len(provider.requests) == 3
            assert mutations
            page.reload()
            expect(page.get_by_label("可编辑创作草稿")).to_be_visible(timeout=30000)
            assert client.get(authoring_url).json()["draft"]["numeric"]["values"][0]["value"] == "24"
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get("COMBAT_NUMERIC_BROWSER_ACCEPTANCE") != "1", reason="Requires the isolated Combat browser frontend")
def test_group_numeric_issue_requires_action_choice_then_reuses_pending_value_in_original_browser(tmp_path, combat_browser_url):
    """Grouped final-review issues offer per-action choices and reuse an exact 33-value pending item."""
    from playwright.sync_api import expect, sync_playwright

    concept, authoring = _concept_v2(), _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        source_run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, source_run_id)
        run_id = _clone_completed_run_as_legacy_full(client, source_run_id)
        before = client.get(_url(run_id)).json()
        # Seed two real typed damage actions. Free-text edits must not create
        # NumericTargets, so this fixture establishes the controlled source
        # through the temporary repository rather than forging it through API.
        with PersistenceUnitOfWork(service.database_path) as unit:
            stored = unit.combat_skillkit_drafts.get(before["draft_id"])
            draft_model = CombatAuthoringDraftV1.model_validate(stored.payload)
            skill = draft_model.skills["basic_attack"]
            mechanic = SkillMechanicIRV2.model_validate({
                **skill.typed_mechanic.model_dump(mode="json"),
                "actions": [
                    {"kind": "damage", "machine_event": "direct_hit", "trigger_text": "第一段普通攻击",
                     "target": "selected_enemy", "unit": "percent_atk"},
                    {"kind": "damage", "machine_event": "direct_hit", "trigger_text": "第二段普通攻击",
                     "target": "selected_enemy", "unit": "percent_atk"},
                    *[action.model_dump(mode="json") for action in skill.typed_mechanic.actions if action.kind != "damage"],
                ],
            })
            readable = extract_authoring_draft(
                {"skills": {"basic_attack": mechanic.model_dump(mode="json")}}, draft_model.run_id,
            ).skills["basic_attack"].model_copy(update={
                "name": skill.name, "description": skill.description, "trigger": skill.trigger,
            })
            draft_model.skills["basic_attack"] = bind_authoring_skill_mechanic(readable, mechanic)
            unit.combat_skillkit_drafts.update(
                stored.draft_id,
                stored.revision,
                payload=draft_model.model_dump(mode="json"),
                source_fingerprint=stored.source_fingerprint,
            )
        before_repair = client.get(_url(run_id)).json()
        group_issue = next(issue for issue in before_repair["validation"]["issues"]
                           if issue["field_path"] == "numeric.values.basic_attack.damage")
        targets = [target for target in before_repair["numeric_target_catalog"]["targets"]
                   if target.get("skill_slot") == "basic_attack" and target.get("kind") == "damage"]
        assert len(targets) == 2

        pending_values = []
        for target in targets:
            entry = {
                "authoring_id": target["key"],
                "target_id": target["key"],
                "target_fingerprint": target["source_fingerprint"],
                "label": f"普通攻击伤害 {len(pending_values) + 1}",
                "value": "100",
                "unit": target["allowed_units"][0],
                "level_12": "130" if target["growth_policy"] == "REQUIRED" else None,
                "level_15": "150" if target["growth_policy"] == "REQUIRED" else None,
                "level_values": [],
            }
            pending_values.append(entry)
        while len(pending_values) < 33:
            index = len(pending_values)
            pending_values.append({
                "authoring_id": f"legacy_pending_{index}",
                "label": f"保留参数 {index}",
                "value": "1",
                "unit": "%",
                "target_id": None,
                "level_12": None,
                "level_15": None,
                "level_values": [],
            })
        source_attempt_id = "c" * 32
        _seed_pending_numeric_audit(service, run_id, before_repair["revision"] + 1, pending_values, source_attempt_id)
        run_id = _clone_completed_run_as_legacy_full(client, run_id)
        before_repair = client.get(_url(run_id)).json()

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})
            mutations, authoring_url = _route_browser_api_to_test_client(page, client, run_id)
            dialogs = []
            requests = []
            page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
            page.on("request", lambda request: requests.append(request.post_data_json)
                    if request.method == "POST" and request.url.endswith("/authoring-draft/propose-numeric") else None)
            page.goto(combat_browser_url(f"/skills?character_id=test_striker&draft_id={before_repair['draft_id']}&run_id={run_id}"))
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="review"]').click()
            issue_row = editor.get_by_label("当前草稿问题").get_by_role("listitem").filter(has_text=group_issue["message"])
            issue_row.get_by_role("button", name="AI 修复此问题").click()
            choices = issue_row.get_by_role("group", name="选择要修复的数值作用点")
            expect(choices).to_be_visible()
            expect(choices.get_by_role("button")).to_have_count(2)
            evidence_dir = Path(os.environ.get("COMBAT_NUMERIC_EVIDENCE_DIR", str(tmp_path)))
            evidence_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(evidence_dir / "numeric-repair-target-choice.png"), full_page=True)
            issue_row.screenshot(path=str(evidence_dir / "numeric-repair-target-choice-panel.png"))

            with page.expect_request(
                lambda request: request.method == "POST" and request.url.endswith("/authoring-draft/propose-numeric"),
                timeout=10000,
            ) as request_info:
                choices.get_by_role("button").first.click()
            repair_request = request_info.value
            selected_target = targets[0]
            assert repair_request.post_data_json["repair_target_id"] == selected_target["key"]
            assert repair_request.post_data_json["repair_source_attempt_id"] == source_attempt_id
            assert repair_request.post_data_json["repair_source_authoring_id"] == selected_target["key"]
            numeric_panel = editor.get_by_label("技能与命座数值设计")
            proposal = numeric_panel.get_by_label("数值方案审核")
            expect(proposal).to_be_visible(timeout=20000)
            expect(proposal.locator("[data-numeric-id]")).to_have_count(1)
            expect(proposal.locator(f'[data-numeric-id="{selected_target["key"]}"]')).to_be_visible()
            expect(issue_row.get_by_role("status")).to_contain_text("没有调用模型")
            assert len(requests) == 1
            assert len(provider.requests) == 2
            page.screenshot(path=str(evidence_dir / "numeric-repair-target-review.png"), full_page=True)
            proposal.screenshot(path=str(evidence_dir / "numeric-repair-target-proposal-panel.png"))

            with page.expect_response(lambda response: response.request.method == "PUT"
                and response.url.endswith("/authoring-draft"), timeout=15000) as saved_response:
                proposal.get_by_role("button", name="接受并保存数值").click()
            assert saved_response.value.ok, saved_response.value.text()
            formal = client.get(authoring_url).json()
            assert [item["authoring_id"] for item in formal["draft"]["numeric"]["values"]] == [selected_target["key"]]
            assert len(provider.requests) == 2
            with PersistenceUnitOfWork(service.database_path) as unit:
                after_run = unit.combat_skillkit_generation_runs.get(run_id)
                original_pending = next(audit for audit in after_run.audits if audit.get("attempt_id") == source_attempt_id)
                assert len(original_pending["proposal_payload"]["values"]) == 33

            page.reload()
            reopened = page.get_by_label("可编辑创作草稿")
            expect(reopened).to_be_visible(timeout=30000)
            assert client.get(authoring_url).json()["draft"]["numeric"]["values"][0]["authoring_id"] == selected_target["key"]
            assert mutations
            assert dialogs == []
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get("COMBAT_NUMERIC_BROWSER_ACCEPTANCE") != "1", reason="Requires original port 3000")
def test_mechanism_gap_repair_click_shows_actionable_reason_without_request(tmp_path, combat_browser_url):
    """A missing mechanism target gets visible guidance without attempting numeric generation."""
    from playwright.sync_api import expect, sync_playwright

    concept, authoring = _concept_v2(), _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, run_id)
        authoring_url = _url(run_id)
        mutations = []
        target_id = "support_aura_duration_seconds"
        issue = {
            "field_path": f"numeric.values.{target_id}",
            "rule_code": "NUMERIC_TARGET_DEFINITION_REQUIRED",
            "message": "支持光环缺少可执行的持续时间规则。",
        }
        gap = {
            "field_path": "skills.support.actions.0",
            "target_id": target_id,
            "rule_code": "AURA_LIFECYCLE_UNDEFINED",
            "blocking_numeric": True,
            "message": "光环尚未定义持续时间和结束条件。",
        }

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})

            def route_api(route):
                request = route.request
                path = "/api/" + request.url.split("/api/", 1)[1]
                if request.method != "GET":
                    mutations.append((request.method, path))
                if path == "/api/combat-designer/characters":
                    route.fulfill(json={
                        "schema_version": "combat-designer-roster/2.0",
                        "characters": [{
                            "character_id": "test_striker",
                            "display_name": "合成测试角色",
                            "source_status": "CURRENT",
                            "source_fingerprint": "isolated-mechanism-gap",
                            "combat_identity": {},
                            "design_version": "isolated-test",
                        }],
                    })
                    return
                if path == "/api/settings/llm":
                    route.fulfill(json={"configuration_status": "ready", "provider": "fake", "model": "fake"})
                    return
                draft_read_path = f"/api/combat-designer/authoring-drafts/{before['draft_id']}"
                if path in {authoring_url, draft_read_path} and request.method == "GET":
                    payload = client.get(draft_read_path).json()
                    payload["validation"]["issues"].append(issue)
                    payload["numeric_target_catalog"]["gaps"].append(gap)
                    route.fulfill(json=payload)
                    return
                response = client.request(
                    request.method,
                    path,
                    content=request.post_data_buffer,
                    headers={"Content-Type": "application/json"},
                )
                route.fulfill(status=response.status_code, body=response.content, content_type="application/json")

            page.route("**/api/**", route_api)
            page.goto(combat_browser_url(
                "/skills?character_id=test_striker&draft_id=" + before["draft_id"]
            ))
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="review"]').click()
            issue_row = editor.get_by_label("当前草稿问题").locator("li").filter(has_text=issue["message"])
            expect(issue_row).to_be_visible()
            issue_row.get_by_role("button", name="AI 修复此问题", exact=True).click()
            expect(issue_row.get_by_role("status")).to_contain_text("没有发起数值生成请求。")
            expect(issue_row.get_by_role("status")).to_contain_text("持续时间和结束条件")
            assert not any(path.endswith("/authoring-draft/propose-numeric") for _, path in mutations)
            assert len(provider.requests) == 2
            evidence_dir = Path(os.environ.get("COMBAT_NUMERIC_EVIDENCE_DIR", str(tmp_path)))
            evidence_dir.mkdir(parents=True, exist_ok=True)
            issue_row.screenshot(path=str(evidence_dir / "numeric-repair-mechanism-gap.png"))
            assert client.get(authoring_url).json()["draft"] == before["draft"]
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get('COMBAT_NUMERIC_BROWSER_ACCEPTANCE') != '1', reason='Requires the isolated Combat browser frontend')
def test_partial_failure_is_visible_editable_revalidated_and_accepted_in_browser(tmp_path, combat_browser_url):
    """API writes stay in the temporary TestClient fixture; the frontend is isolated."""
    from playwright.sync_api import expect, sync_playwright

    concept, authoring = _concept_v2(), _authoring_response()
    # This browser case isolates numeric repair. The shared authoring fixture
    # normally carries a test note that intentionally compiles to a runtime
    # capability gap and would correctly keep formal numeric acceptance blocked.
    authoring["mechanism_notes"] = []
    complete = _complete_numeric_proposal(authoring, concept)
    broken = copy.deepcopy(complete)
    broken['values'][0]['unit'] = 'unknown_unit'
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode='json')), 'stop'),
        (json.dumps(authoring), 'stop'),
        (json.dumps(_numeric_proposal_with_basis(broken)), 'stop'),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        source_run_id = _start_authoring(client)
        before = _seed_numeric_draft(client, source_run_id)
        run_id = _clone_completed_run_as_legacy_full(client, source_run_id)
        before = client.get(_url(run_id)).json()
        mutations = []
        original_states = copy.deepcopy(before['draft']['states'])
        incomplete = copy.deepcopy(before['draft'])
        source_resources = before['draft']['core_concept']['resources']
        assert source_resources
        resource_id = source_resources[0]['resource_id']
        resource_source_text = f'资源来源：{resource_id}'
        incomplete['states'][0] = resource_source_text
        seeded = client.put(_url(run_id), json={'expected_revision': before['revision'], 'base_draft': before['draft'], 'draft': incomplete})
        assert seeded.status_code == 200
        before = seeded.json()
        run_id = _clone_completed_run_as_legacy_full(client, run_id)
        before = client.get(_url(run_id)).json()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 1600, 'height': 1100})

            def route_api(route):
                request = route.request
                path = '/api/' + request.url.split('/api/', 1)[1]
                if request.method != 'GET':
                    mutations.append((request.method, path))
                    assert path.startswith(_url(run_id))
                if path == '/api/combat-designer/characters':
                    route.fulfill(json={
                        'schema_version': 'combat-designer-roster/2.0',
                        'characters': [{
                            'character_id': 'test_striker',
                            'display_name': '合成角色',
                            'source_status': 'CURRENT',
                            'source_fingerprint': 'isolated-test',
                            'combat_identity': concept.combat_identity.model_dump(mode='json'),
                            'design_version': 'isolated-test',
                        }],
                    })
                    return
                if path == '/api/settings/llm':
                    route.fulfill(json={'schema_version': 'web-llm-provider-settings/0.1', 'configuration_source': 'user_settings', 'configuration_status': 'ready', 'provider': 'deepseek', 'model': 'deepseek-flash', 'base_url': 'https://api.deepseek.com', 'api_key_configured': True, 'api_key_masked': '••••••••', 'credential_source': 'user_settings', 'providers': [], 'error_code': None})
                    return
                if path == '/api/combat-designer/provider-budget':
                    route.fulfill(json={
                        'schema_version': 'combat-provider-budget-status/1.0',
                        'guard_version': 'combat-provider-transport-budget/1.0',
                        'guard_enabled': True,
                        'ready': True,
                        'provider': 'fake',
                        'model': 'offline-fake',
                        'configuration_error': None,
                        'max_transport_attempts': 6,
                        'max_attempts_per_logical_call': 3,
                        'stage_b_max_auto_repairs': 1,
                        'output_token_budgets': {
                            'stage_a': 3072,
                            'stage_b_mechanics': 8192,
                            'stage_b_initial_values': 8192,
                            'stage_c': 8192,
                        },
                        'cost_estimate': 'UNKNOWN',
                    })
                    return
                response = client.request(request.method, path, content=request.post_data_buffer, headers={'Content-Type': 'application/json'})
                route.fulfill(status=response.status_code, body=response.content, content_type='application/json')

            page.route('**/api/**', route_api)
            page.on('dialog', lambda dialog: dialog.accept())
            page.goto(combat_browser_url('/skills?character_id=test_striker&draft_id=' + before['draft_id'] + '&run_id=' + run_id))
            editor = page.get_by_label('可编辑创作草稿')
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            panel = editor.get_by_label('技能与命座数值设计')
            panel.get_by_role('button', name='AI 生成完整数值方案', exact=True).click()
            review = panel.get_by_label('数值方案审核')
            expect(review).to_be_visible(timeout=30000)
            expect(review.get_by_text('数值方案尚未通过验证；全部参数已保留，当前不能接受。')).to_be_visible()
            task_status = panel.get_by_test_id('numeric-task-status')
            expect(task_status).to_contain_text('数值方案等待处理')
            assert int(task_status.get_attribute('data-blocker-count')) > 0
            assert task_status.get_by_role('button', name='拒绝方案', exact=True).count() == 1
            assert review.get_by_role('button', name='拒绝方案', exact=True).count() == 0
            task_status.get_by_role('button', name='查看并编辑数值方案', exact=True).click()
            expect(review.locator('[data-numeric-id]').first).to_be_in_viewport()
            missing_parameter = task_status.locator('li').filter(has_text='缺少必需参数').filter(has_text='冰棱突击')
            expect(missing_parameter).to_have_count(1)
            for summary in task_status.locator("details > summary").all():
                if "原始字段诊断与技术路径" in summary.inner_text():
                    summary.click()
            missing_parameter.get_by_role('button', name='前往添加参数', exact=True).click()
            manual_target = editor.get_by_label('数值关联技能或命座')
            expect(manual_target).to_be_focused(timeout=5000)
            expect(manual_target).to_have_value('e')
            evidence = Path(os.environ.get('COMBAT_NUMERIC_EVIDENCE_DIR', str(tmp_path)))
            evidence.mkdir(parents=True, exist_ok=True)
            task_status.screenshot(path=str(evidence / 'numeric-actionable-task.png'))
            review.locator('[data-numeric-id="e_damage"]').get_by_label('E伤害倍率 AI建议基础数值').fill('177')
            task_status.get_by_role('button', name='保存当前数值草稿', exact=True).click()
            expect(task_status).to_have_attribute('data-task-state', 'saved-incomplete', timeout=15000)
            saved_numbers = client.get(_url(run_id)).json()['draft']['numeric']['values']
            assert not saved_numbers  # The unfinished proposal is kept outside formal numeric.values.
            saved_review = client.get(f'/api/combat-designer/ai/generation-runs/{run_id}').json()['authoring_numeric_proposal']
            assert saved_review['numeric_draft_saved'] is True
            assert next(item for item in saved_review['numeric']['values'] if item['authoring_id'] == 'e_damage')['value'] == '177'
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            task_status = panel.get_by_test_id('numeric-task-status')
            expect(task_status.get_by_test_id('numeric-saved-draft-status')).to_contain_text('数值草稿已保存')
            expect(review.locator('[data-numeric-id="e_damage"]').get_by_label('E伤害倍率 AI建议基础数值')).to_have_value('177')
            task_status.get_by_role('button', name='保存并进入下一步', exact=True).click()
            final_review = editor.get_by_label('完整角色设计审核')
            expect(final_review).to_be_visible(timeout=30000)
            expect(final_review.get_by_test_id('saved-numeric-draft-status')).to_contain_text('数值草稿已保存')
            expect(final_review.get_by_role('button', name='确认创作定稿', exact=True)).to_be_disabled()
            saved_partial = client.get(_url(run_id)).json()
            saved_run = client.get(f'/api/combat-designer/ai/generation-runs/{run_id}').json()
            saved_proposal = saved_run['authoring_numeric_proposal']
            assert not saved_partial['draft']['numeric']['values']
            assert saved_proposal['numeric_draft_saved'] is True
            assert next(item for item in saved_proposal['numeric']['values'] if item['authoring_id'] == 'e_damage')['value'] == '177'
            assert saved_proposal['status'] == 'VALIDATION_FAILED'
            assert not any(audit.get('proposal_applied') for audit in saved_run['audits'] if audit.get('attempt_id') == saved_proposal['attempt_id'])
            assert len(provider.requests) == 3
            page.screenshot(path=str(evidence / 'numeric-draft-review-step.png'), full_page=True)
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="review"]').click()
            final_review = editor.get_by_label('完整角色设计审核')
            expect(final_review.get_by_test_id('saved-numeric-draft-status')).to_be_visible(timeout=15000)
            expect(final_review.get_by_role('button', name='确认创作定稿', exact=True)).to_be_disabled()
            final_review.get_by_role('button', name='返回数值设计继续修改', exact=True).click()
            expect(panel.get_by_test_id('numeric-task-status')).to_be_visible(timeout=15000)
            for summary in task_status.locator("details > summary").all():
                if "原始字段诊断与技术路径" in summary.inner_text():
                    summary.click()
            expect(task_status.get_by_test_id("numeric-task-root-cause-groups")).to_contain_text('参数单位不符合该机制的量纲')
            assert review.locator('[data-numeric-id]').count() == len(complete['values'])
            expect(review.get_by_role('button', name='接受并保存数值', exact=True)).to_be_disabled()
            page.screenshot(path=str(evidence / 'partial-numeric-failure-review.png'), full_page=True)
            review.locator('.combat-stage-guidance[role="alert"]').screenshot(path=str(evidence / 'partial-numeric-failure-issues.png'))
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            expect(review).to_be_visible(timeout=30000)
            row = review.locator('[data-numeric-id="e_damage"]')
            row.get_by_role('textbox', name='AI建议单位', exact=False).fill('percent_atk')
            task_status = panel.get_by_test_id('numeric-task-status')
            task_status.get_by_role('button', name='免费重新验证', exact=True).click()
            expect(review.get_by_role('button', name='接受并保存数值', exact=True)).to_be_disabled()
            state_issue = editor.get_by_label('当前草稿问题').get_by_role('listitem').filter(has_text='状态文本或 Typed State 已变化')
            expect(state_issue).to_have_count(1)
            state_source_location = state_issue.locator('button').first
            assert '定位' in state_source_location.inner_text()
            state_source_location.click()
            state_editor = editor.get_by_test_id('structured-state-editor')
            expect(state_editor).to_be_visible(timeout=5000)
            bound_state = state_editor.locator(
                '.combat-structured-state-row[data-state-source-index="0"]'
            )
            expect(bound_state).to_have_count(1)
            bound_state.get_by_label('这条来源是什么').select_option('RESOURCE')
            bound_state.get_by_label('对应的既有资源').select_option(resource_id)
            with page.expect_response(lambda response: response.request.method == 'PUT'
                and response.url.endswith('/authoring-draft'), timeout=15000) as state_save:
                state_editor.get_by_role(
                    'button', name='保存结构化规则并重新检查', exact=True
                ).click()
            assert state_save.value.ok, state_save.value.text()
            restored_states = client.get(_url(run_id)).json()
            assert restored_states['typed_mechanic_sync']['states'] == 'CURRENT'
            restored_draft = restored_states['draft']
            assert restored_draft['states'][0] == resource_source_text
            assert restored_draft['states'][1:len(original_states)] == original_states[1:]
            assert {
                state['state_id']: state for state in restored_draft['typed_states']
            } == {
                state['state_id']: state for state in before['draft']['typed_states']
            }
            source_decision = restored_draft['approved_mechanic_decisions'][
                'historical_state_source:0'
            ]
            assert source_decision['kind'] == 'resource'
            assert source_decision['resource_id'] == resource_id
            preserved_state = before['draft']['typed_states'][0]
            preserved_state_prefix = ' · '.join((
                preserved_state['state_id'],
                preserved_state['name'],
                preserved_state['purpose'],
                preserved_state['lifecycle'],
            ))
            assert any(
                state_text.startswith(preserved_state_prefix)
                for state_text in restored_draft['states'][len(original_states):]
            )
            editor.locator('[data-product-step="numbers"]').click()
            expect(panel.get_by_test_id('numeric-task-status')).to_be_visible(timeout=15000)
            panel.get_by_test_id('numeric-task-status').get_by_role('button', name='免费重新验证', exact=True).click()
            try:
                expect(review.get_by_role('button', name='接受并保存数值', exact=True)).to_be_enabled(timeout=15000)
            except AssertionError as error:
                current_state = client.get(_url(run_id)).json()
                current_run = client.get(f'/api/combat-designer/ai/generation-runs/{run_id}').json()
                raise AssertionError(json.dumps({
                    'draft_issues': current_state['validation']['issues'],
                    'numeric_issues': current_run['authoring_numeric_proposal']['validation_issues'],
                    'typed_mechanic_sync': current_state['typed_mechanic_sync'],
                }, ensure_ascii=False)) from error
            assert len(provider.requests) == 3
            prior_to_accept = client.get(_url(run_id)).json()
            assert prior_to_accept['draft']['states'] == restored_draft['states']
            expected_state_duration = next(item for item in complete['values']
                                            if item['authoring_id'] == 'state_frost_line_duration_seconds')['value']
            review.get_by_role('button', name='接受并保存数值', exact=True).click()
            expect(review).not_to_be_visible(timeout=15000)
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            after = client.get(_url(run_id)).json()
            assert after['revision'] == prior_to_accept['revision'] + 1
            assert len(after['draft']['numeric']['values']) == len(complete['values'])
            assert sum(item['authoring_id'] == 'state_frost_line_duration_seconds'
                       for item in after['draft']['numeric']['values']) == 1
            assert next(item for item in after['draft']['numeric']['values']
                        if item['authoring_id'] == 'state_frost_line_duration_seconds')['value'] == expected_state_duration
            assert next(item for item in after['draft']['numeric']['values'] if item['authoring_id'] == 'e_damage')['value'] == '177'
            assert next(item for item in after['draft']['numeric']['values'] if item['authoring_id'] == 'e_damage')['unit'] == 'percent_atk'
            assert after['draft']['skills'] == before['draft']['skills']
            assert after['draft']['numeric']['constellations'] == before['draft']['numeric']['constellations']
            browser.close()
        assert mutations


@pytest.mark.combat_browser
@pytest.mark.private_canon
@pytest.mark.skipif(os.environ.get('COMBAT_NUMERIC_BROWSER_ACCEPTANCE') != '1', reason='Requires original port 3000')
def test_33_entry_numeric_draft_saves_and_enters_final_review_with_two_blockers(tmp_path, combat_browser_url):
    """Persist a 33-entry failed proposal in the isolated SQLite without accepting it."""
    from playwright.sync_api import expect, sync_playwright
    from test_combat_mechanic_decisions import seeded_decision_service

    service, provider, client, run_id, _fixture = seeded_decision_service(tmp_path)
    try:
        draft_url = _url(run_id)
        run_url = f'/api/combat-designer/ai/generation-runs/{run_id}'
        # Prepare a downstream-stage fixture: apply the six synthetic design
        # decisions only inside this temporary database so Stage C has its
        # established two state-lifecycle blockers to carry forward.
        for decision_id in ('1A', '2A', '3A', '4A', '5A', '6A'):
            current = client.get(draft_url).json()
            current_proposal = client.get(run_url).json()['authoring_numeric_proposal']
            candidate = next(item for item in current_proposal['mechanic_decisions'] if item['id'] == decision_id)
            response = client.post(
                draft_url + f"/numeric-proposals/{current_proposal['attempt_id']}/decisions/{decision_id}",
                json={'action': 'APPLY', 'expected_revision': current['revision'], 'source_fingerprint': candidate['source_fingerprint']},
            )
            assert response.status_code == 200, response.text
        before = client.get(draft_url).json()
        original_draft = copy.deepcopy(before['draft'])
        proposal = client.get(run_url).json()['authoring_numeric_proposal']
        assert len(proposal['numeric']['values']) == 33
        assert len(proposal['validation_issues']) == 2
        assert {issue.get('source_path') or issue['field_path'] for issue in proposal['validation_issues']} == {'states.0', 'states.1'}
        assert proposal['status'] == 'VALIDATION_FAILED'
        mutations = []
        save_conflict_once = [False]
        evidence = Path(os.environ.get('COMBAT_NUMERIC_EVIDENCE_DIR', str(tmp_path)))
        evidence.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 1600, 'height': 1100})

            def route_api(route):
                request = route.request
                path = '/api/' + request.url.split('/api/', 1)[1]
                if request.method != 'GET':
                    mutations.append((request.method, path))
                    assert path.startswith(draft_url)
                if save_conflict_once[0] and request.method == 'PUT' and path == draft_url:
                    save_conflict_once[0] = False
                    route.fulfill(status=409, json={'error': {'message': '模拟修订冲突：当前草稿已被其他编辑更新。'}})
                    return
                if path == '/api/settings/llm':
                    route.fulfill(json={
                        'schema_version': 'web-llm-provider-settings/0.1',
                        'configuration_source': 'user_settings',
                        'configuration_status': 'ready',
                        'provider': 'deepseek',
                        'model': 'deepseek-flash',
                        'base_url': 'https://api.deepseek.com',
                        'api_key_configured': True,
                        'api_key_masked': '••••••••',
                        'credential_source': 'user_settings',
                        'providers': [],
                        'error_code': None,
                    })
                    return
                response = client.request(
                    request.method,
                    path,
                    content=request.post_data_buffer,
                    headers={'Content-Type': 'application/json'},
                )
                route.fulfill(status=response.status_code, body=response.content, content_type='application/json')

            page.route('**/api/**', route_api)
            page.goto(combat_browser_url(f'/skills?character_id=test_striker&draft_id={before["draft_id"]}'))
            editor = page.get_by_label('可编辑创作草稿')
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            panel = editor.get_by_label('技能与命座数值设计')
            review = panel.get_by_label('数值方案审核')
            expect(review).to_be_visible(timeout=15000)
            task_status = panel.get_by_test_id('numeric-task-status')
            expect(task_status).to_have_attribute('data-blocker-count', '2')
            expect(review.locator('[data-numeric-id]')).to_have_count(33)

            first_id = proposal['numeric']['values'][0]['authoring_id']
            first_row = review.locator(f'[data-numeric-id="{first_id}"]')
            first_value = first_row.get_by_label('AI建议基础数值')
            first_value.fill('177')
            task_status.get_by_role('button', name='保存当前数值草稿', exact=True).click()
            expect(task_status).to_have_attribute('data-task-state', 'saved-incomplete', timeout=30000)
            expect(task_status.get_by_test_id('numeric-saved-draft-status')).to_contain_text('数值草稿已保存')

            saved_once = client.get(draft_url).json()
            saved_run = client.get(run_url).json()
            blocked_finalize = client.post(f'{draft_url}/finalize', json={'expected_revision': saved_once['revision']})
            assert blocked_finalize.status_code == 422
            assert client.get(draft_url).json()['revision'] == saved_once['revision']
            applicable_ids = {
                entry['authoring_id']
                for entry in proposal['numeric']['values']
                if entry['authoring_id'] not in proposal.get('numeric_entry_dispositions', {})
            }
            assert saved_once['draft']['numeric']['values'] == original_draft['numeric']['values']
            saved_proposal = saved_run['authoring_numeric_proposal']
            assert len(saved_proposal['numeric']['values']) == 33
            assert len(saved_proposal['validation_issues']) == 2
            assert saved_proposal['status'] == 'VALIDATION_FAILED'
            assert saved_proposal['numeric_draft_saved'] is True
            assert set(saved_proposal['numeric_draft_saved_value_ids']) == applicable_ids
            assert next(entry for entry in saved_proposal['numeric']['values'] if entry['authoring_id'] == first_id)['value'] == '177'
            assert not any(
                audit.get('proposal_applied')
                for audit in saved_run['audits']
                if audit.get('attempt_id') == proposal['attempt_id']
            )
            assert saved_once['draft']['skills'] == original_draft['skills']
            assert saved_once['draft']['numeric']['constellations'] == original_draft['numeric']['constellations']
            assert len(provider.requests) == 3
            page.screenshot(path=str(evidence / 'numeric-33-saved-incomplete.png'), full_page=True)

            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            task_status = panel.get_by_test_id('numeric-task-status')
            expect(task_status).to_have_attribute('data-blocker-count', '2')
            expect(task_status).to_have_attribute('data-task-state', 'saved-incomplete')
            expect(review.locator('[data-numeric-id]')).to_have_count(33)
            expect(review.locator(f'[data-numeric-id="{first_id}"]').get_by_label('AI建议基础数值')).to_have_value('177')
            task_status.get_by_role('button', name='保存并进入下一步', exact=True).click()

            final_review = editor.get_by_label('完整角色设计审核')
            expect(final_review).to_be_visible(timeout=30000)
            expect(final_review.get_by_test_id('saved-numeric-draft-status')).to_contain_text('待完善数值草稿已保存')
            expect(final_review.get_by_test_id('saved-numeric-draft-status')).to_contain_text('2 项待处理阻断')
            expect(final_review.get_by_test_id('pending-numeric-values')).to_contain_text('查看待完善数值方案')
            expect(final_review.get_by_test_id('pending-numeric-values').locator('article')).to_have_count(len(applicable_ids))
            expect(final_review.get_by_role('button', name='确认创作定稿', exact=True)).to_be_disabled()
            assert client.get(draft_url).json()['revision'] == saved_once['revision']
            assert len(client.get(run_url).json()['authoring_numeric_proposal']['validation_issues']) == 2
            assert len(provider.requests) == 3
            page.screenshot(path=str(evidence / 'numeric-33-final-review-step.png'), full_page=True)

            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            review_step = editor.locator('[data-product-step="review"]')
            expect(review_step).to_be_enabled()
            review_step.click()
            final_review = editor.get_by_label('完整角色设计审核')
            expect(final_review.get_by_test_id('saved-numeric-draft-status')).to_be_visible(timeout=15000)
            expect(final_review.get_by_role('button', name='确认创作定稿', exact=True)).to_be_disabled()
            final_review.get_by_role('button', name='返回数值设计继续修改', exact=True).click()
            expect(panel.get_by_test_id('numeric-task-status')).to_be_visible(timeout=15000)
            expect(review.locator(f'[data-numeric-id="{first_id}"]').get_by_label('AI建议基础数值')).to_have_value('177')

            task_status = panel.get_by_test_id('numeric-task-status')
            resource_issue = task_status.get_by_role('listitem').filter(has_text='采样 · 资源时效')
            resource_issue.get_by_role('button', name='前往修改', exact=True).click()
            resource_editor = editor.get_by_test_id('numeric-state-issue-0')
            expect(resource_editor).to_be_visible(timeout=10000)
            expiry_choice = resource_editor.get_by_label('采样是否随时间过期')
            expect(expiry_choice).to_be_focused(timeout=5000)
            expect(resource_editor).to_contain_text('资源获得和消耗本身不意味着它会随时间过期')
            expiry_choice.select_option('EXPIRES')
            expiry_condition = resource_editor.get_by_label('采样过期条件')
            expect(expiry_condition).to_be_visible()
            resource_save = resource_editor.get_by_role('button', name='保存规则并返回数值审核')
            expect(resource_save).to_be_disabled()
            expiry_choice.select_option('NO_EXPIRY')
            expect(resource_editor).to_contain_text('确认：不随时间过期')
            before_conflicted_save = client.get(draft_url).json()
            save_conflict_once[0] = True
            resource_save.click()
            expect(editor.get_by_role('status').filter(has_text='模拟修订冲突：当前草稿已被其他编辑更新。')).to_be_visible(timeout=10000)
            after_conflicted_save = client.get(draft_url).json()
            assert after_conflicted_save['revision'] == before_conflicted_save['revision']
            assert after_conflicted_save['draft']['states'] == before_conflicted_save['draft']['states']
            resource_save.click()
            expect(panel.get_by_test_id('numeric-task-status')).to_be_visible(timeout=15000)
            persisted_after_resource = client.get(draft_url).json()
            assert 'timed' not in persisted_after_resource['draft']['states'][0].split(' · ')
            assert 'non_timed' in persisted_after_resource['draft']['states'][0].split(' · ')
            task_status = panel.get_by_test_id('numeric-task-status')
            expect(task_status).to_have_attribute('data-blocker-count', '1')
            assert not any((issue.get('source_path') or issue['field_path']) == 'states.0'
                           for issue in client.get(run_url).json()['authoring_numeric_proposal']['validation_issues'])

            task_status.get_by_role('button', name='免费重新验证', exact=True).click()
            task_status.get_by_role('listitem').filter(has_text='凝霜采样光环 · 持续时间').get_by_role('button', name='前往修改', exact=True).click()
            aura_editor = editor.get_by_test_id('numeric-state-issue-1')
            expect(aura_editor).to_be_visible(timeout=10000)
            creator = aura_editor.get_by_label('凝霜采样光环状态创建来源')
            expect(creator).to_be_focused(timeout=5000)
            creator.select_option('frost_sampling_aura')
            expect(aura_editor).to_contain_text('Support：state_apply ·')
            duration = aura_editor.get_by_label('凝霜采样光环持续时间秒')
            expect(duration).to_be_enabled()
            duration.fill('8')
            aura_editor.get_by_role('button', name='保存规则并返回数值审核', exact=True).click()
            persisted_after_aura = client.get(draft_url).json()
            assert persisted_after_aura['draft']['states'][1].startswith('frost_sampling_aura ·')
            duration_value = next(item for item in persisted_after_aura['draft']['numeric']['values']
                                  if item['authoring_id'] == 'state_frost_sampling_aura_duration_seconds')
            assert duration_value['value'] == '8'
            assert duration_value['unit'] == 'seconds'
            task_status = panel.get_by_test_id('numeric-task-status')
            task_status.get_by_role('button', name='免费重新验证', exact=True).click()
            expect(task_status).to_have_attribute('data-blocker-count', '0', timeout=15000)
            assert not any((issue.get('source_path') or issue['field_path']).startswith('states.')
                           or issue.get('rule_code') == 'NUMERIC_STATE_DURATION_REQUIRED'
                           for issue in client.get(run_url).json()['authoring_numeric_proposal']['validation_issues'])

            # A harmless temporary-database revision bump reproduces the stale-but-already-saved case.
            before_bump = client.get(draft_url).json()
            bumped_draft = copy.deepcopy(before_bump['draft'])
            bumped_draft['mechanism_notes'].append('仅用于验证已保存提案的继续导航')
            bumped = client.put(draft_url, json={
                'expected_revision': before_bump['revision'],
                'base_draft': before_bump['draft'],
                'draft': bumped_draft,
            })
            assert bumped.status_code == 200, bumped.text
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            task_status = panel.get_by_test_id('numeric-task-status')
            expect(task_status.get_by_role('button', name='保存并进入下一步', exact=True)).to_be_enabled()
            before_continue_mutations = len(mutations)
            task_status.get_by_role('button', name='保存并进入下一步', exact=True).click()
            final_review = editor.get_by_label('完整角色设计审核')
            expect(final_review).to_be_visible(timeout=15000)
            assert len(mutations) == before_continue_mutations  # Already-saved selection navigates without a duplicate write.
            expect(final_review.get_by_role('button', name='确认创作定稿', exact=True)).to_be_disabled()
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            expect(editor.get_by_label('完整角色设计审核')).to_be_visible(timeout=15000)
            assert len(provider.requests) == 3
            browser.close()

        assert mutations
        final_draft = client.get(draft_url).json()
        assert final_draft['revision'] == bumped.json()['revision']
        assert final_draft['draft']['mechanism_notes'][-1] == '仅用于验证已保存提案的继续导航'
    finally:
        client.__exit__(None, None, None)
