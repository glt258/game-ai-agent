from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import yaml
from fastapi.testclient import TestClient

from agents.canon_checker import CanonChecker
from knowledge import KnowledgeResolver
from web.app import create_app
from web.schemas.canon import CanonEntityDetailDTO
from web.services.canon import CanonReadApplication
from web.services.character_canon_updates import CanonCharacterUpdateApplication
from web.services.character_validation import CharacterValidationApplication
from web.services.combat_world import LocalCombatWorldAdapter


class FakeCanonReader:
    """Controlled, read-only source for profile-edit persistence tests."""

    def __init__(self) -> None:
        self.detail = CanonEntityDetailDTO.model_validate(
            {
                "schema_version": "web-canon-entity/0.1",
                "entity_id": "char_test_001",
                "entity_type": "character",
                "name": "Synthetic Character",
                "aliases": [],
                "summary": "A test-only character profile.",
                "tags": [],
                "visibility": "public",
                "source_fingerprint": "a" * 64,
                "sections": {
                    "character": {
                        "display_name": "Synthetic Character",
                        "aliases": [],
                        "occupation": "Test occupation",
                        "faction_id": None,
                        "first_impression": "A fixture used only by this test.",
                        "combat_role": None,
                        "public_reputation": None,
                        "tags": [],
                        "profile": {},
                    }
                },
                "relationships": [],
                "provenance": [],
            }
        )

    def get(self, entity_id: str) -> CanonEntityDetailDTO:
        if entity_id != self.detail.entity_id:
            raise AssertionError("The edit service requested an unexpected Canon ID.")
        return self.detail


def _edit_proposal() -> dict[str, object]:
    return {
        "draft_id": "draft_edit_fixture_001",
        "proposal_version": "character_draft_proposal_v1",
        "mode": "EXISTING_CHARACTER_EDIT",
        "generation_status": None,
        "review_status": "REVIEW_REQUIRED",
        "canon_status": "NOT_RUN",
        "name": "Synthetic Character",
        "edit_context": {
            "target_character_id": "char_test_001",
            "target_name": "Synthetic Character",
            "source_fingerprint": "a" * 64,
            "accepted_changes": {},
            "proposal_only_changes": {},
            "ai_history": [],
            "revision_history": [],
        },
    }


def test_existing_character_edits_reuse_proposal_revisions_without_writing_canon(tmp_path) -> None:
    canon_reader = FakeCanonReader()
    app = create_app(canon_service=canon_reader, database_path=tmp_path / "studio.sqlite3")
    client = TestClient(app)

    created = client.post(
        "/api/characters/proposals",
        json={
            "schema_version": "web-character-draft-proposal-save/0.1",
            "proposal": _edit_proposal(),
        },
    )

    assert created.status_code == 201
    body = created.json()
    assert body["generation"] is None
    assert body["proposal"]["mode"] == "EXISTING_CHARACTER_EDIT"
    assert body["proposal"]["edit_context"]["target_character_id"] == "char_test_001"
    proposal_id = body["proposal_id"]

    proposal = body["proposal"]
    proposal["edit_context"]["accepted_changes"] = {
        "personality.surface_traits": ["More deliberate", "Still warm"]
    }
    updated = client.put(
        f"/api/characters/proposals/{proposal_id}",
        json={
            "schema_version": "web-character-draft-proposal-save/0.1",
            "expected_revision": 1,
            "proposal": proposal,
        },
    )

    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert updated.json()["proposal"]["edit_context"]["accepted_changes"] == {
        "personality.surface_traits": ["More deliberate", "Still warm"]
    }
    assert len(updated.json()["proposal"]["edit_context"]["revision_history"]) == 1
    summaries = client.get("/api/characters/proposals").json()["proposals"]
    assert summaries[0]["mode"] == "EXISTING_CHARACTER_EDIT"
    assert summaries[0]["target_character_id"] == "char_test_001"
    assert client.get("/api/saved-characters").json()["total"] == 0
    assert canon_reader.detail.source_fingerprint == "a" * 64


def test_formal_canon_update_is_disabled_without_an_explicit_write_target(tmp_path) -> None:
    app = create_app(canon_service=FakeCanonReader(), database_path=tmp_path / "studio.sqlite3")
    client = TestClient(app)
    created = client.post(
        "/api/characters/proposals",
        json={
            "schema_version": "web-character-draft-proposal-save/0.1",
            "proposal": _edit_proposal(),
        },
    )
    proposal_id = created.json()["proposal_id"]

    update = client.post(
        f"/api/characters/proposals/{proposal_id}/update-canon",
        json={
            "expected_revision": 1,
            "confirmation": "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE",
        },
    )

    assert update.status_code == 503
    assert update.json()["error"]["code"] == "CANON_WRITE_DISABLED"
    assert client.get(f"/api/characters/proposals/{proposal_id}").json()["revision"] == 1

    invalid = _edit_proposal()
    invalid["edit_context"]["accepted_changes"] = {"other_character.name": "Unsafe"}
    rejected = client.post(
        "/api/characters/proposals",
        json={
            "schema_version": "web-character-draft-proposal-save/0.1",
            "proposal": invalid,
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "CHARACTER_EDIT_DRAFT_INVALID"


def _character_record(character_id: str, display_name: str, occupation: str) -> dict[str, object]:
    return {
        "id": character_id,
        "name": {"display_name": display_name, "aliases": []},
        "basic_profile": {
            "legal_age_status": "adult",
            "gender": "女性",
            "occupation": occupation,
            "workplace_or_school": "测试社区",
        },
        "identity": {"faction_id": None, "roles": ["NPC"], "responsibilities": ["巡查街区"]},
        "character_hook": {"first_impression": "做事细致", "memorable_contrast": "不善求助"},
        "personality": {
            "surface_traits": ["谨慎"],
            "underlying_traits": ["热心"],
            "values": ["守信"],
            "contradictions": [],
            "dislikes": [],
            "habits": ["记录细节"],
        },
        "life": {
            "current_concerns": ["社区安全"],
            "routine": ["傍晚巡查"],
            "hobbies": ["修理旧物"],
            "social_connections": [
                {
                    "type": "邻里",
                    "target_character_id": "char_test_neighbor_002",
                    "description": "互相照看社区公告栏。",
                }
            ],
        },
        "narrative": {
            "core_theme": "日常互助",
            "personal_conflict": "不善于求助",
            "story_entry_points": ["社区巡查"],
            "growth_direction": "学会分担",
        },
        "ability": {
            "status": "none",
            "rule": None,
            "trigger": None,
            "limitation": None,
            "everyday_uses": [],
            "professional_uses": [],
            "risks": [],
        },
        "gameplay": {"playable": False, "rarity": None, "release_status": "npc_only"},
        "agent_profile": {
            "knowledge_style": "基于亲历",
            "speech_style": "简洁",
            "communication_habits": [],
            "default_information_behavior": "只分享亲自确认的信息",
        },
        "social_identity": {"public_reputation": None, "professional_reputation": None},
        "combat": {
            "element": "unresolved",
            "profession_mechanic": "coordinator",
            "combat_role": "support",
            "skills": {},
        },
        "tags": ["NPC"],
    }


def _controlled_canon(tmp_path: Path):
    target = _character_record("char_test_001", "Synthetic Character", "Test occupation")
    neighbor = _character_record("char_test_neighbor_002", "Synthetic Neighbor", "Resident")
    characters = [copy.deepcopy(target), copy.deepcopy(neighbor)]
    source = yaml.safe_dump(
        {"version": "0.1", "characters": characters},
        allow_unicode=True,
        sort_keys=False,
    )
    registry_path = tmp_path / "characters" / "characters.yaml"
    registry_path.parent.mkdir(parents=True)
    registry_path.write_text("# Controlled test registry header\n" + source, encoding="utf-8")
    lore_path = tmp_path / "lore" / "lore.yaml"
    lore_path.parent.mkdir(parents=True)
    lore_path.write_text("# Controlled lore sentinel\nlore: []\n", encoding="utf-8")

    resolver = KnowledgeResolver(
        characters_data={"characters": characters},
        lore_data={"lore": []},
        knowledge_rules_data={"rules": [], "principles": {}, "vocabulary": {}, "validation": {}},
        factions_data={"factions": []},
    )
    story_repository = SimpleNamespace(canon={})
    checker = CanonChecker(resolver=resolver, story_repository=story_repository)
    reader = CanonReadApplication(resolver=resolver, story_repository=story_repository)
    updater = CanonCharacterUpdateApplication(tmp_path, reader, checker)
    return reader, updater, checker, registry_path, lore_path, target, neighbor


def test_new_proposal_can_be_published_after_explicit_confirmation(tmp_path, monkeypatch) -> None:
    for key in ("GAME_AI_AGENT_DB_WATERMARK_PATH", "GAME_AI_AGENT_DB_FILE_IDENTITY"):
        monkeypatch.delenv(key, raising=False)
    reader, updater, checker, registry, lore, _, _ = _controlled_canon(tmp_path)
    original = registry.read_bytes().rstrip(b"\r\n")
    registry.write_bytes(original)
    original_lore = lore.read_bytes()
    cities = tmp_path / "locations" / "cities.yaml"
    cities.parent.mkdir()
    cities.write_text("cities:\n- id: city_test\n  canon_status: established\n", encoding="utf-8")
    client = TestClient(
        create_app(
            canon_service=reader,
            canon_update_service=updater,
            validation_service=CharacterValidationApplication(checker=checker),
            combat_world_adapter=LocalCombatWorldAdapter(root=tmp_path),
            database_path=tmp_path / "studio.sqlite3",
        ),
        base_url="http://localhost",
        client=("127.0.0.1", 50200),
    )
    proposal = {
        "draft_id": "draft_publish_test",
        "proposal_version": "character_draft_proposal_v1",
        "generation_status": "GENERATED_DRAFT",
        "review_status": "REVIEW_REQUIRED",
        "canon_status": "NOT_RUN",
        "name": "合成岚",
        "playable": True,
        "rarity": "A",
        "occupation": "剧场灯光师",
        "social_role": "剧场轮值人员",
        "design_pitch": "擅长以灯光传递方向",
        "personality": ["专注", "护短"],
        "background": "从剧场学徒成长为灯光师。",
        "story_hook": "她愿重返昔日停演的剧场。",
        "ability_concept": "触摸灯具时微调照射方向，离手后效果消失。",
        "knowledge_scope": "了解舞台灯光。",
        "relationship_ideas": ["候选关系，还需另行确认。"],
        "visual_direction": "短披肩和靛蓝袖口",
        "new_design_fields": ["name", "occupation", "social_role", "design_pitch", "personality",
                              "background", "story_hook", "ability_concept", "knowledge_scope"],
    }
    request = {"brief": "设计一位陌生剧场里的灯光师。", "request_id": "req_publish_test"}
    created = client.post("/api/characters/proposals", json={
        "schema_version": "web-character-draft-proposal-save/0.1",
        "proposal": proposal,
        "generation": {
            "schema_version": "web-character-generation-proposal/0.1",
            "status": "review_required", "request": request, "proposal": proposal, "plan": None,
            "validators": [], "model_invocations": [],
            "usage_summary": {"invocation_count": 0, "reported_usage_count": 0, "complete": True},
            "pipeline": [], "audit": {},
        },
    })
    assert created.status_code == 201, created.text
    base = "/api/characters/proposals/" + created.json()["proposal_id"]
    endpoint = base + "/create-canon"
    approval = {
        "expected_revision": 1, "confirmation": "CONFIRM_NEW_CHARACTER_CANON_CREATION",
        "combat_reason": "她为撤离队照明并守住退路。",
    }
    assert client.post(endpoint, json={"expected_revision": 1}).status_code == 422
    assert client.post(endpoint, json={**approval, "expected_revision": 2}).status_code == 409
    rejected = client.post(
        "/api/characters/proposals",
        json={
            "schema_version": "web-character-draft-proposal-save/0.1",
            "proposal": {**proposal, "draft_id": "draft_missing", "background": None},
            "generation": {
                **created.json()["generation"],
                "proposal": {**proposal, "draft_id": "draft_missing", "background": None},
            },
        },
    )
    assert rejected.status_code == 201, rejected.text
    result = client.post("/api/characters/proposals/" + rejected.json()["proposal_id"] + "/create-canon", json=approval)
    assert result.status_code == 200, result.text
    assert result.json()["published_character_id"] is None
    assert "background" in result.json()["validation"]["missing_fields"]
    assert registry.read_bytes() == original

    published = client.post(endpoint, json=approval)
    assert published.status_code == 200, published.text
    character_id = published.json()["published_character_id"]
    assert character_id, published.json()["validation"]
    eol = b"\r\n" if b"\r\n" in original else b"\n"
    assert registry.read_bytes().startswith(original + eol)
    assert lore.read_bytes() == original_lore
    inserted = yaml.safe_load(registry.read_text(encoding="utf-8"))["characters"][-1]
    assert inserted["id"] == character_id
    assert inserted["gameplay"] == {"playable": True, "rarity": "A", "release_status": "unreleased"}
    assert inserted["geography"]["current_city_id"] == "city_test"
    assert inserted["combat"]["combat_participation_reason"] == approval["combat_reason"]
    assert inserted["narrative"]["background"] == proposal["background"]
    assert inserted["agent_profile"]["knowledge_style"] == proposal["knowledge_scope"]
    assert "候选关系" not in str(inserted)
    assert client.get("/api/canon/entities/" + character_id).json()["name"] == proposal["name"]
    assert client.get(base).json()["published_character_id"] == character_id
    snapshot = registry.read_bytes()
    assert client.post(endpoint, json=approval).json()["published_character_id"] == character_id
    assert registry.read_bytes() == snapshot


def test_confirmed_update_writes_only_accepted_fields_and_combat_reads_same_canon(tmp_path) -> None:
    reader, updater, checker, registry_path, lore_path, target, neighbor = _controlled_canon(tmp_path)
    original_document = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    original_lore = lore_path.read_bytes()
    app = create_app(
        canon_service=reader,
        canon_update_service=updater,
        validation_service=CharacterValidationApplication(checker=checker),
        combat_world_adapter=LocalCombatWorldAdapter(root=tmp_path),
        database_path=tmp_path / "studio.sqlite3",
    )
    client = TestClient(app)
    source_fingerprint = client.get("/api/canon/entities/char_test_001").json()["source_fingerprint"]
    proposal = _edit_proposal()
    proposal["edit_context"]["source_fingerprint"] = source_fingerprint

    created = client.post(
        "/api/characters/proposals",
        json={"schema_version": "web-character-draft-proposal-save/0.1", "proposal": proposal},
    )
    assert created.status_code == 201
    proposal_id = created.json()["proposal_id"]
    editable = created.json()["proposal"]
    editable["edit_context"]["accepted_changes"] = {
        "personality.surface_traits": ["谨慎", "善于倾听"],
        "life.social_connections": [
            {
                "type": "邻里",
                "target_character_id": "char_test_neighbor_002",
                "description": "及时转达巡查消息。",
            }
        ],
        "weapon_design": {
            "name": "受控合成武器",
            "form": "可折叠的短柄异象工具。",
            "category": "角色绑定的自由类别战斗媒介",
            "operation": "角色主动握持并快速展开。",
            "combat_expression": "展开后完成短距离连续攻击。",
            "special_properties": "仅具有本记录描述的展开特性。",
            "character_connection": "体现合成角色谨慎观察后果断行动的习惯。",
            "limitations": "不自动增加角色能力规则或技能数值。",
        },
    }
    saved = client.put(
        f"/api/characters/proposals/{proposal_id}",
        json={
            "schema_version": "web-character-draft-proposal-save/0.1",
            "expected_revision": 1,
            "proposal": editable,
        },
    )
    assert saved.status_code == 200

    confirmed = client.post(
        f"/api/characters/proposals/{proposal_id}/update-canon",
        json={
            "expected_revision": 2,
            "confirmation": "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE",
        },
    )

    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()
    assert result["revision"] == 4
    assert result["review_state"] == "VALIDATED"
    edit_context = result["proposal"]["edit_context"]
    assert edit_context["target_character_id"] == "char_test_001"
    assert edit_context["accepted_changes"] == {}
    assert edit_context["formal_update"]["status"] == "APPLIED"
    assert set(edit_context["formal_update"]["updated_fields"]) == {
        "personality.surface_traits",
        "life.social_connections",
        "weapon_design",
    }

    reread = client.get("/api/canon/entities/char_test_001")
    assert reread.status_code == 200
    formal_profile = reread.json()["sections"]["character"]["profile"]
    assert formal_profile["name"]["display_name"] == "Synthetic Character"
    assert formal_profile["personality"]["surface_traits"] == ["谨慎", "善于倾听"]
    assert formal_profile["personality"]["underlying_traits"] == ["热心"]
    assert formal_profile["life"]["social_connections"][0]["target_character_id"] == "char_test_neighbor_002"
    assert formal_profile["life"]["social_connections"][0]["description"] == "及时转达巡查消息。"
    assert formal_profile["weapon_design"] == {
        "name": "受控合成武器",
        "form": "可折叠的短柄异象工具。",
        "category": "角色绑定的自由类别战斗媒介",
        "operation": "角色主动握持并快速展开。",
        "combat_expression": "展开后完成短距离连续攻击。",
        "special_properties": "仅具有本记录描述的展开特性。",
        "character_connection": "体现合成角色谨慎观察后果断行动的习惯。",
        "limitations": "不自动增加角色能力规则或技能数值。",
        "design_status": "CONFIRMED",
    }

    saved_document = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    saved_target = next(item for item in saved_document["characters"] if item["id"] == "char_test_001")
    saved_neighbor = next(item for item in saved_document["characters"] if item["id"] == "char_test_neighbor_002")
    assert saved_target["id"] == target["id"]
    assert saved_target["personality"]["underlying_traits"] == target["personality"]["underlying_traits"]
    assert saved_target["identity"] == target["identity"]
    assert saved_neighbor == neighbor
    assert "# Controlled test registry header" in registry_path.read_text(encoding="utf-8")
    assert lore_path.read_bytes() == original_lore
    assert len(saved_document["characters"]) == len(original_document["characters"]) == 2
    assert client.get("/api/saved-characters").json()["total"] == 0

    combat_character = client.get("/api/combat-designer/characters/char_test_001")
    assert combat_character.status_code == 200, combat_character.text
    assert combat_character.json()["character_context"]["personality"]["surface_traits"] == ["谨慎", "善于倾听"]
    assert combat_character.json()["character_context"]["life"]["social_connections"][0]["description"] == "及时转达巡查消息。"
    assert combat_character.json()["character_context"]["weapon_design"]["name"] == "受控合成武器"


def test_existing_character_formal_update_rejects_stale_source_and_keeps_draft(tmp_path) -> None:
    reader, updater, checker, registry_path, _lore_path, _target, _neighbor = _controlled_canon(tmp_path)
    app = create_app(
        canon_service=reader,
        canon_update_service=updater,
        validation_service=CharacterValidationApplication(checker=checker),
        database_path=tmp_path / "stale.sqlite3",
    )
    client = TestClient(app)
    proposal = _edit_proposal()
    proposal["edit_context"]["source_fingerprint"] = client.get(
        "/api/canon/entities/char_test_001"
    ).json()["source_fingerprint"]
    created = client.post(
        "/api/characters/proposals",
        json={"schema_version": "web-character-draft-proposal-save/0.1", "proposal": proposal},
    )
    proposal_id = created.json()["proposal_id"]
    editable = created.json()["proposal"]
    editable["edit_context"]["accepted_changes"] = {"personality.surface_traits": ["更新性格"]}
    client.put(
        f"/api/characters/proposals/{proposal_id}",
        json={"schema_version": "web-character-draft-proposal-save/0.1", "expected_revision": 1, "proposal": editable},
    )
    original = registry_path.read_text(encoding="utf-8")
    document = yaml.safe_load(original)
    document["characters"][0]["personality"]["values"] = ["外部并发更新"]
    registry_path.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8")

    conflict = client.post(
        f"/api/characters/proposals/{proposal_id}/update-canon",
        json={"expected_revision": 2, "confirmation": "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE"},
    )

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "CANON_SOURCE_CHANGED"
    reopened = client.get(f"/api/characters/proposals/{proposal_id}").json()
    assert reopened["proposal"]["edit_context"]["accepted_changes"]["personality.surface_traits"] == ["更新性格"]
    after = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    assert after["characters"][0]["personality"]["surface_traits"] == ["谨慎"]


def test_existing_character_formal_update_rejects_stale_draft_revision(tmp_path) -> None:
    reader, updater, checker, registry_path, _lore_path, _target, _neighbor = _controlled_canon(tmp_path)
    app = create_app(
        canon_service=reader,
        canon_update_service=updater,
        validation_service=CharacterValidationApplication(checker=checker),
        database_path=tmp_path / "revision-conflict.sqlite3",
    )
    client = TestClient(app)
    proposal = _edit_proposal()
    proposal["edit_context"]["source_fingerprint"] = client.get(
        "/api/canon/entities/char_test_001"
    ).json()["source_fingerprint"]
    created = client.post(
        "/api/characters/proposals",
        json={"schema_version": "web-character-draft-proposal-save/0.1", "proposal": proposal},
    )
    proposal_id = created.json()["proposal_id"]
    editable = created.json()["proposal"]
    editable["edit_context"]["accepted_changes"] = {"personality.surface_traits": ["更新性格"]}
    saved = client.put(
        f"/api/characters/proposals/{proposal_id}",
        json={"schema_version": "web-character-draft-proposal-save/0.1", "expected_revision": 1, "proposal": editable},
    )
    assert saved.status_code == 200
    source_before = registry_path.read_bytes()

    conflict = client.post(
        f"/api/characters/proposals/{proposal_id}/update-canon",
        json={"expected_revision": 1, "confirmation": "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE"},
    )

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "CHARACTER_PROPOSAL_CONFLICT"
    reopened = client.get(f"/api/characters/proposals/{proposal_id}").json()
    assert reopened["proposal"]["edit_context"]["accepted_changes"]["personality.surface_traits"] == ["更新性格"]
    assert registry_path.read_bytes() == source_before
