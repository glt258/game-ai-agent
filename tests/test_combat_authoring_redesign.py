"""Existing-character redesign drafts stay independent from the canonical kit."""

import json
from dataclasses import replace
from types import SimpleNamespace

from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import FakeProvider, _poll, _service
from test_combat_designer_v2 import _world_root
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2

from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringDraftSkill,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    CombatAuthoringDraftV1,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import (
    _AUTHORING_BRIDGE_SCOPE_KEY,
    _CONTEXT_BUDGET_METADATA_KEY,
    _CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY,
    CombatSkillKitDesignerApplication,
    _authoring_current_profile_for_stage_a,
    _authoring_source_compatibility,
)
from web.services.combat_world import LocalCombatWorldAdapter


def test_create_redesign_draft_keeps_existing_draft_and_starts_empty(tmp_path):
    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    database_path = tmp_path / "studio.sqlite3"
    service = CombatSkillKitDesignerApplication(database_path, world_adapter=adapter)
    character = adapter.get_character("char_kinetic")

    old = CombatAuthoringDraftV1(
        run_id="legacy-run",
        character_name=character.display_name,
        creative_brief="旧设计",
        combat_identity=character.kit["combat_identity"],
    )
    with PersistenceUnitOfWork(database_path) as unit:
        old_record = unit.combat_skillkit_drafts.create(
            character.character_id,
            old.schema_version,
            character.source_fingerprint,
            old.model_dump(mode="json"),
        )
    old_payload = old_record.payload

    client = TestClient(create_app(database_path=database_path, combat_designer_service=service))
    response = client.post(
        "/api/combat-designer/authoring-drafts",
        json={"character_id": character.character_id},
    )
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["character_id"] == character.character_id
    assert created["draft"]["character_name"] == character.display_name
    assert created["draft"]["skills"] == {}
    assert created["draft"]["core_concept"] is None
    assert created["draft"]["creative_brief"] == ""
    assert created["draft"]["combat_identity"] == character.kit["combat_identity"]
    assert created["draft_id"] != old_record.draft_id
    assert created["draft_status"] == "PARTIAL_DRAFT"
    source = created["source_compatibility"]
    assert source["status"] == "MATCH"
    assert source["changed_fields"] == []
    assert source["can_reassociate"] is False
    assert source["skill_design_status"] == "NOT_FINALIZED"
    summaries = client.get("/api/combat-designer/drafts").json()["authoring_drafts"]
    summary = next(item for item in summaries if item["draft_id"] == created["draft_id"])
    assert summary["source_fingerprint"] == source["current_source_fingerprint"]
    assert summary["design_content_status"] == "EMPTY"

    current = client.get(
        "/api/combat-designer/authoring-drafts",
        params={"character_id": character.character_id},
    )
    assert current.status_code == 200, current.text
    drafts = current.json()["drafts"]
    assert {item["draft_id"] for item in drafts} == {old_record.draft_id, created["draft_id"]}
    assert next(item for item in drafts if item["draft_id"] == old_record.draft_id)["draft"] == old_payload


def test_missing_or_unrelated_snapshot_cannot_invent_changes_or_rebind(tmp_path, monkeypatch):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    database_path = tmp_path / "studio.sqlite3"
    service = CombatSkillKitDesignerApplication(database_path, world_adapter=adapter)
    client = TestClient(create_app(database_path=database_path, combat_designer_service=service))
    character = adapter.get_character("char_kinetic")
    created = client.post("/api/combat-designer/authoring-drafts", json={
        "character_id": character.character_id,
    }).json()
    url = f"/api/combat-designer/authoring-drafts/{created['draft_id']}"
    # A redesign can outlive its generation history. The registry then changes.
    changed = replace(character, source_fingerprint="new-version", context={"life": {"job": "新资料"}})
    monkeypatch.setattr(adapter, "get_character", lambda character_id: changed)
    reopened = client.get(url).json()
    source = reopened["source_compatibility"]
    assert source["status"] == "UNVERIFIABLE"
    assert source["changed_fields"] == []
    assert source["can_reassociate"] is False
    saved = client.put(url, json={"expected_revision": created["revision"], "draft": {
        **created["draft"], "creative_brief": "仍能编辑",
    }})
    assert saved.status_code == 200, saved.text
    assert saved.json()["source_fingerprint"] == character.source_fingerprint
    assert saved.json()["source_compatibility"] == source

    foreign = SimpleNamespace(character_id="char_frost", base_kit=character.kit,
                              character_context={"life": {"job": "其他角色"}})
    record = SimpleNamespace(**created, payload=created["draft"])
    result = _authoring_source_compatibility(foreign, record, changed)
    assert result["status"] == "UNVERIFIABLE"
    assert result["changed_fields"] == []
    assert result["can_reassociate"] is False


def test_plan_metadata_and_retired_design_are_not_profile_conflicts(tmp_path):
    character = LocalCombatWorldAdapter(root=_world_root(tmp_path)).get_character("char_kinetic")
    record = SimpleNamespace(character_id=character.character_id, draft_id="new-draft",
                             source_fingerprint="previous", payload={})
    profile = {"life": {"job": "原资料"}}
    run = SimpleNamespace(
        character_id=character.character_id, base_kit=character.kit, source_fingerprint="previous",
        character_context={**profile, _CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY: {"revision": 1},
                           _AUTHORING_BRIDGE_SCOPE_KEY: "redesign"},
    )
    legacy = {"design_id": "retired", "status": "CANON_FINALIZED", "source_authoring_draft_id": "old-draft",
              "source_authoring_revision": 7}
    current = replace(character, context=profile, retired_skill_design_id="retired",
                      kit={**character.kit, "authoring_design": legacy})
    source = _authoring_source_compatibility(run, record, current)
    assert source["status"] == "SOURCE_VERSION_CHANGED"
    assert source["skill_design_status"] == "REDESIGN_REQUIRED"
    assert source["formal_design_association"] == "NO_FORMAL_DESIGN"
    assert source["formal_design_id"] is None
    assert source["formal_design_source_draft_id"] is None
    assert source["formal_design_source_revision"] is None
    assert source["changed_fields"] == []
    changed = replace(current, context={"life": {"job": "新资料"}})
    conflict = _authoring_source_compatibility(run, record, changed)
    assert conflict["status"] == "PROFILE_CONFLICT"
    assert conflict["can_reassociate"] is False
    assert conflict["changed_fields"] == [{"field_path": "life.job", "change_kind": "CHANGED"}]

    # The original snapshot predates a previous rebind. A newly observed key
    # may have been modified since that rebind, so another is not authorized.
    record.source_fingerprint = "intermediate-version"
    extended = replace(current, context={**profile, "personality": {"traits": ["新资料"]}})
    stale = _authoring_source_compatibility(run, record, extended)
    assert stale["status"] == "UNVERIFIABLE"
    assert stale["changed_fields"] == []
    assert stale["can_reassociate"] is False


def test_omitted_character_sections_are_unverified_instead_of_added_or_removed(tmp_path):
    character = LocalCombatWorldAdapter(root=_world_root(tmp_path)).get_character("char_kinetic")
    record = SimpleNamespace(
        character_id=character.character_id, draft_id="draft", source_fingerprint="before", payload={},
    )
    run = SimpleNamespace(
        character_id=character.character_id, base_kit=character.kit, source_fingerprint="before",
        character_context={
            "life": {"job": "不变"},
            "ability": "截断片段",
            _CONTEXT_BUDGET_METADATA_KEY: {"omitted_sections": ["personality"], "truncated_sections": ["ability"]},
        },
    )
    current = replace(character, context={"life": {"job": "不变"}, "personality": ["当前设定"]})
    source = _authoring_source_compatibility(run, record, current)
    assert source["status"] == "UNVERIFIABLE"
    assert source["unverified_current_fields"] == ["ability", "personality"]
    assert source["changed_fields"] == []
    assert source["can_reassociate"] is False


def test_copy_and_delete_authoring_draft_are_revision_bound_and_isolated(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    database_path = tmp_path / "studio.sqlite3"
    service = CombatSkillKitDesignerApplication(database_path, world_adapter=adapter)
    client = TestClient(create_app(database_path=database_path, combat_designer_service=service))
    created_response = client.post(
        "/api/combat-designer/authoring-drafts",
        json={"character_id": "char_kinetic", "creative_brief": "原始方案内容。"},
    )
    assert created_response.status_code == 200, created_response.text
    created = created_response.json()
    populated = client.put(
        f"/api/combat-designer/authoring-drafts/{created['draft_id']}",
        json={
            "expected_revision": created["revision"],
            "draft": {
                **created["draft"],
                "skills": {
                    "basic_attack": AuthoringDraftSkill(
                        name="折返普攻",
                        description="为后续操作建立窗口。",
                        trigger="普通攻击输入时。",
                        actions=["投出一枚测试弹道。"],
                    ).model_dump(mode="json"),
                },
            },
        },
    )
    assert populated.status_code == 200, populated.text
    created = populated.json()

    copied_response = client.post(
        f"/api/combat-designer/authoring-drafts/{created['draft_id']}/copy",
        json={"expected_revision": created["revision"]},
    )
    assert copied_response.status_code == 201, copied_response.text
    copied = copied_response.json()
    assert copied["draft_id"] != created["draft_id"]
    assert copied["draft"]["run_id"] != created["draft"]["run_id"]
    assert copied["draft"]["creative_brief"] == "原始方案内容。"
    assert copied["draft"]["skills"]["basic_attack"]["name"] == "折返普攻"
    assert copied["source_compatibility"]["status"] == "MATCH"
    assert copied["source_compatibility"]["changed_fields"] == []

    changed_copy = client.put(
        f"/api/combat-designer/authoring-drafts/{copied['draft_id']}",
        json={
            "expected_revision": copied["revision"],
            "draft": {**copied["draft"], "creative_brief": "只修改副本。"},
        },
    )
    assert changed_copy.status_code == 200, changed_copy.text
    original_after_copy_edit = client.get(
        f"/api/combat-designer/authoring-drafts/{created['draft_id']}"
    ).json()
    assert original_after_copy_edit["draft"]["creative_brief"] == "原始方案内容。"

    stale_delete = client.request(
        "DELETE",
        f"/api/combat-designer/authoring-drafts/{copied['draft_id']}",
        json={"expected_revision": copied["revision"]},
    )
    assert stale_delete.status_code == 409

    deleted = client.request(
        "DELETE",
        f"/api/combat-designer/authoring-drafts/{copied['draft_id']}",
        json={"expected_revision": changed_copy.json()["revision"]},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/combat-designer/authoring-drafts/{copied['draft_id']}").status_code == 404
    assert client.get(f"/api/combat-designer/authoring-drafts/{created['draft_id']}").status_code == 200


def test_empty_bound_authoring_draft_does_not_expose_old_skill_names_to_stage_a():
    run = SimpleNamespace(
        base_kit={
            "combat_identity": {"combat_profession": "coordinator"},
            "skills": {"e": {"status": "DEFINED", "name": "旧技能名"}},
        },
        character_context={
            _CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY: {
                "content": {"skills": {}, "core_concept": None},
            },
        },
    )
    profile = _authoring_current_profile_for_stage_a(run)
    assert profile["existing_skill_labels"] == {}
    assert profile["combat_identity"]["combat_profession"] == "coordinator"


def test_empty_redesign_draft_generates_with_fake_provider_without_old_skill_context(tmp_path):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ])
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service, _ = _service(tmp_path, provider, adapter=adapter)
    character_id = "char_kinetic"
    brief = "从零重新设计完整技能组，保留角色身份与 Canon 约束。"
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        created_response = client.post(
            "/api/combat-designer/authoring-drafts",
            json={"character_id": character_id, "creative_brief": brief},
        )
        assert created_response.status_code == 200, created_response.text
        created = created_response.json()
        assert created["draft"]["skills"] == {}

        started = client.post(
            "/api/combat-designer/ai/generation-runs",
            json={
                "character_id": character_id,
                "brief": brief,
                "scope": ["all"],
                "workflow_mode": "product_workbench_vnext",
                "authoring_draft_id": created["draft_id"],
                "authoring_draft_revision": created["revision"],
            },
        )
        assert started.status_code == 202, started.text
        run = _poll(client, started.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")

    assert len(provider.requests) == 2
    stage_a_payload = None
    for message in provider.requests[0].get("messages", []):
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            continue
        try:
            candidate = json.loads(content)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and "existing_combat_profile" in candidate:
            stage_a_payload = candidate
            break
    assert stage_a_payload is not None
    assert stage_a_payload["existing_combat_profile"]["existing_skill_labels"] == {}
    assert stage_a_payload["brief"] == brief
    assert run["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert all(
        run["skill_proposal"]["skills"][slot]["status"] == "DEFINED"
        for slot in ("basic_attack", "passive", "e", "q", "support")
    )

