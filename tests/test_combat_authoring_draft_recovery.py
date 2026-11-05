"""Regression tests for saved Authoring Draft recovery without task rows."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringDraftSkill,
    CombatAuthoringDraftV1,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import CombatSkillKitDesignerApplication
from web.services.combat_world import LocalCombatWorldAdapter

_AUTHORING_SCHEMA = "combat_authoring_draft_v1"


def _authoring_payload(run_id: str, character_name: str) -> dict:
    skills = {
        slot: AuthoringDraftSkill(
            name=f"{character_name}-{slot}",
            description="合成技能说明。",
            trigger="满足合成触发条件时。",
            actions=["执行合成机制。"],
        )
        for slot in ("basic_attack", "passive", "e", "q", "support")
    }
    return CombatAuthoringDraftV1(
        run_id=run_id,
        character_name=character_name,
        combat_identity={"element": "ice"},
        skills=skills,
        core_concept={
            "core_mechanic": {"rule": "保存的核心机制。"},
            "team_synergy": {"effect": "保存的队伍协同。"},
        },
        states=["合成状态一", "合成状态二", "合成状态三"],
        r_status="UNKNOWN",
    ).model_dump(mode="json")


def _create_authoring_draft(database_path: Path, character_id: str, run_id: str, name: str):
    payload = _authoring_payload(run_id, name)
    with PersistenceUnitOfWork(database_path) as unit:
        record = unit.combat_skillkit_drafts.create(
            character_id,
            _AUTHORING_SCHEMA,
            f"fingerprint-{character_id}",
            payload,
        )
    return record


def test_authoring_draft_list_and_open_do_not_require_generation_run(tmp_path):
    database_path = tmp_path / "studio.sqlite3"
    newest = _create_authoring_draft(
        database_path, "test_character_a", "missing-run-new", "合成角色A新版"
    )
    older = _create_authoring_draft(
        database_path, "test_character_a", "missing-run-old", "合成角色A旧版"
    )
    other_role = _create_authoring_draft(
        database_path, "test_character_b", "missing-run-other", "合成角色B"
    )
    service = CombatSkillKitDesignerApplication(
        database_path,
        world_adapter=LocalCombatWorldAdapter(root=tmp_path),
    )

    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        combined = client.get("/api/combat-designer/drafts")
        assert combined.status_code == 200
        assert combined.json()["drafts"] == []
        summaries = combined.json()["authoring_drafts"]
        assert {item["draft_id"] for item in summaries} == {
            newest.draft_id,
            older.draft_id,
            other_role.draft_id,
        }
        expected_order = sorted(
            (newest, older, other_role),
            key=lambda item: (item.updated_at, item.revision, item.draft_id),
            reverse=True,
        )
        assert [item["draft_id"] for item in summaries] == [
            item.draft_id for item in expected_order
        ]

        selected = client.get(
            "/api/combat-designer/authoring-drafts?character_id=test_character_a"
        )
        assert selected.status_code == 200
        listed = selected.json()
        assert listed["character_id"] == "test_character_a"
        assert {item["draft_id"] for item in listed["drafts"]} == {
            newest.draft_id,
            older.draft_id,
        }
        assert other_role.draft_id not in {item["draft_id"] for item in listed["drafts"]}

        opened = client.get(f"/api/combat-designer/authoring-drafts/{newest.draft_id}")
        assert opened.status_code == 200, opened.text
        body = opened.json()
        assert body["draft_id"] == newest.draft_id
        assert body["character_id"] == "test_character_a"
        assert body["revision"] == 1
        assert body["draft"]["r_status"] == "UNKNOWN"
        assert body["draft"]["core_concept"]["core_mechanic"]["rule"] == "保存的核心机制。"
        assert body["draft"]["states"] == ["合成状态一", "合成状态二", "合成状态三"]
        assert body["draft"]["skills"]["basic_attack"]["name"] == "合成角色A新版-basic_attack"

        # A V2 detail route must not reinterpret an Authoring Draft payload.
        assert client.get(f"/api/combat-designer/drafts/{newest.draft_id}").status_code == 404
        assert client.get("/api/combat-designer/ai/generation-runs/missing-run-new").status_code == 404


def test_authoring_draft_save_by_id_preserves_id_and_checks_revision(tmp_path):
    database_path = tmp_path / "studio.sqlite3"
    record = _create_authoring_draft(
        database_path, "test_character_a", "deleted-generation-run", "合成角色A"
    )
    service = CombatSkillKitDesignerApplication(
        database_path,
        world_adapter=LocalCombatWorldAdapter(root=tmp_path),
    )
    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        opened = client.get(f"/api/combat-designer/authoring-drafts/{record.draft_id}").json()
        draft = opened["draft"]
        draft["skills"]["e"]["description"] = "只修改 E 的合成描述。"
        saved = client.put(
            f"/api/combat-designer/authoring-drafts/{record.draft_id}",
            json={"expected_revision": opened["revision"], "draft": draft},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["draft_id"] == record.draft_id
        assert saved.json()["revision"] == 2
        assert saved.json()["draft"]["skills"]["e"]["description"] == "只修改 E 的合成描述。"
        assert saved.json()["draft"]["skills"]["q"]["name"] == "合成角色A-q"

        stale = client.put(
            f"/api/combat-designer/authoring-drafts/{record.draft_id}",
            json={"expected_revision": opened["revision"], "draft": draft},
        )
        assert stale.status_code == 409
        reloaded = client.get(f"/api/combat-designer/authoring-drafts/{record.draft_id}")
        assert reloaded.status_code == 200
        assert reloaded.json()["revision"] == 2
        assert reloaded.json()["draft"]["skills"]["e"]["description"] == "只修改 E 的合成描述。"
