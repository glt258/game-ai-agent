"""Regression coverage for read-only, stable-ID based design PDF exports."""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pypdf import PdfReader
from starlette.requests import Request

from web.app import create_app
from web.errors import WebApplicationError
from web.mappers.canon import to_canon_detail
from web.routes.pdf_exports import export_pdf
from web.schemas.pdf_exports import PDFExportRequestDTO
from web.services.canon import CanonEntityNotFoundError
from web.services.pdf_exports import PDFExportApplication
from web.services import pdf_exports as pdf_labels

CHARACTER_ID = "synthetic_character_001"
SOURCE_FINGERPRINT = "a" * 64


def _weapon_design(*, status: str = "CONFIRMED") -> dict[str, str]:
    return {
        "name": "不速之客",
        "form": "一只能够改变体型的异常生命，平时很小，战斗时伸展出巨大的爪子与尾巴。",
        "category": "角色绑定的异常生命",
        "operation": "与角色协同近身移动、扑击和追击。",
        "combat_expression": "异常生命可以抛起敌人，由角色接续攻击。",
        "special_properties": "仅体现本条目确认的体型变化和攻击部位伸展。",
        "character_connection": "麻烦而可靠的伙伴关系呼应角色俏皮、亲切且行动力强的性格。",
        "limitations": "不推导额外世界规则、能力或技能数值。",
        "design_status": status,
    }


def _profile() -> dict[str, Any]:
    return {
        "name": {"display_name": "合成巡查员", "aliases": ["夜班记录员"]},
        "basic_profile": {
            "occupation": "社区巡查员",
            "gender": "女性",
            "workplace_or_school": "临洲东岸服务站",
        },
        "identity": {"faction_id": "faction_synthetic", "roles": ["观察者"]},
        "character_hook": {
            "first_impression": "她先核对每扇门，再记下每个人的称呼。",
            "memorable_contrast": "说话谨慎，行动果断。",
        },
        "personality": {
            "surface_traits": ["克制", "耐心"],
            "underlying_traits": ["不愿放弃任何求助信号"],
            "values": ["信任"],
        },
        "life": {
            "current_concerns": "夜间独居长者的联络网络是否可靠。",
            "routine": "交班后沿河堤巡查。",
            "hobbies": ["修理旧收音机"],
            "social_connections": [{"type": "mentor", "description": "跟随退休站长学习记录方法。"}],
        },
        "narrative": {
            "core_theme": "把微小的求助变成可以依靠的行动。",
            "personal_conflict": "她习惯独自承担，正在学习分配责任。",
            "relationship_to_main_conflict": "维护社区联络网络。",
            "story_entry_points": ["连续三晚未能联系上的住户。"],
            "growth_direction": "从独自巡查走向建立互助队伍。",
        },
        "ability": {"status": "none", "rule": "没有超自然能力。"},
        "gameplay": {"playable": False},
        "geography": {
            "current_city_id": "city_synthetic",
            "origin_context": "在东岸长大，成年后留在本区服务。",
        },
        "phenotype": {"category": "baseline_humanoid", "visible_traits": ["常带旧式记录夹"]},
        "name_design": {"linguistic_notes": "使用简洁、易于街坊记忆的姓名。"},
        "social_identity": {
            "family_context": "与家人保持每周联络。",
            "public_reputation": "居民愿意向她求助。",
        },
        "agent_profile": {
            "speech_style": "先确认事实，再给出短句建议。",
            "sensitive_topics": ["PRIVATE_SYNTHETIC_TOPIC"],
        },
    }


def _canon_detail() -> dict[str, Any]:
    return {
        "entity_id": CHARACTER_ID,
        "entity_type": "character",
        "name": "合成巡查员",
        "source_fingerprint": SOURCE_FINGERPRINT,
        "sections": {"character": {"profile": _profile()}},
        "relationships": [{
            "target_id": "synthetic_neighbor_002",
            "type": "ally",
            "status": "known",
            "description": "两人轮流照看同一片沿河街区。",
        }],
    }


def _kit() -> dict[str, Any]:
    slots = ("basic_attack", "passive", "e", "q", "support", "r")
    skills = {}
    for index, slot in enumerate(slots, start=1):
        skills[slot] = {
            "status": "DEFINED",
            "name": f"合成技能{index}",
            "description": f"技能{index}的可读效果说明。",
            "input_type": "按下",
            "conditions": [{"condition": f"满足技能{index}的触发条件"}],
            "target": {"target": "附近目标"},
            "effects": [{
                "event": "skill_used",
                "operation": "damage",
                "target": "enemy",
                "amount": 123.45 + index,
                "unit": "倍率",
                "once_per_action": True,
            }],
            "resource_rules": [{"resource": "专注", "amount": index}],
            "state_transitions": [{"state": "巡查中", "description": "保持巡查状态"}],
            "cooldown_seconds": float(index),
            "charges": 2,
            "base_level": 1,
            "modes": {},
            "level_scaling": {f"{slot}_damage": [100 + index + level for level in range(15)]},
        }
    return {
        "character_id": CHARACTER_ID,
        "display_name": "合成巡查员",
        "design_version": "v-test-7",
        "source_world": "synthetic-world",
        "source_fingerprint": SOURCE_FINGERPRINT,
        "combat_identity": {"element": "sonic", "combat_profession": "coordinator", "team_role": "support"},
        "skills": skills,
        "resources": [],
        "states": [],
        "triggers": [],
        "timelines": [],
        "level_scaling": {},
        "constellations": [
            {"id": f"C{index}", "name": f"命座{index}", "effect": f"合成命座{index}的实际效果。"}
            for index in range(1, 7)
        ],
        "authoring_design": {
            "mechanism_notes": ["该说明来自已保存的正式战斗设计。"],
            "mechanism_gap": False,
            "runtime_validation_status": "NOT_RUN",
            "authoring_snapshot": {"numeric": {"values": [{
                "authoring_id": "q_damage",
                "label": "终结技伤害倍率",
                "unit": "%",
                "level_values": [100 + level for level in range(15)],
            }]}},
        },
    }


def _pdf_text(content: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(content)).pages)


class FakeCanon:
    def get(self, entity_id: str) -> dict[str, Any]:
        if entity_id == CHARACTER_ID:
            return _canon_detail()
        if entity_id == "faction_synthetic":
            return {"entity_id": entity_id, "name": "合成社区互助站"}
        raise CanonEntityNotFoundError(entity_id)


class FakeCharacterDrafts:
    def __init__(self, proposals: list[dict[str, Any]] | None = None) -> None:
        self.proposals = proposals or []

    def list(self) -> dict[str, Any]:
        return {"proposals": self.proposals}

    def open(self, _proposal_id: str) -> dict[str, Any]:
        return self.record


class FakeCombatDesigner:
    def __init__(self, *, character: dict[str, Any] | None = None) -> None:
        self.character = character
        self.authoring_drafts: list[dict[str, Any]] = []
        self.skillkit_drafts: list[dict[str, Any]] = []

    def get_character(self, character_id: str) -> dict[str, Any]:
        if self.character is None or self.character.get("character_id") != character_id:
            raise WebApplicationError(
                "COMBAT_CHARACTER_NOT_FOUND",
                "没有正式战斗资料。",
                status_code=404,
                stage="combat_designer",
                retryable=False,
            )
        return self.character

    def list_drafts(self) -> dict[str, Any]:
        return {"drafts": self.skillkit_drafts}

    def list_authoring_drafts_for_character(self, _character_id: str) -> list[dict[str, Any]]:
        return self.authoring_drafts

    def get_draft(self, draft_id: str) -> dict[str, Any]:
        return next(item for item in self.skillkit_drafts if item["draft_id"] == draft_id)

    def get_authoring_draft_by_id(self, draft_id: str) -> dict[str, Any]:
        return next(item for item in self.authoring_drafts if item["draft_id"] == draft_id)

    def recover_after_restart(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


def _application(
    *,
    drafts: FakeCharacterDrafts | None = None,
    combat: FakeCombatDesigner | None = None,
) -> PDFExportApplication:
    return PDFExportApplication(FakeCanon(), drafts or FakeCharacterDrafts(), combat or FakeCombatDesigner())


def test_export_request_requires_a_content_selection_and_explicit_sources() -> None:
    with pytest.raises(ValueError, match="至少选择"):
        PDFExportRequestDTO(character_id=CHARACTER_ID)
    with pytest.raises(ValueError, match="必须选择来源版本"):
        PDFExportRequestDTO(character_id=CHARACTER_ID, include_character=True)


def test_canon_export_projection_includes_dossier_fields_but_excludes_sensitive_topics() -> None:
    source = _profile()
    source["name"] = {
        "display_name": "合成巡查员",
        "aliases": [{"value": "夜班记录员", "context": "社区内部"}],
        "legal_name": {"full": "合成姓名", "language": "zh", "script": "Han"},
    }
    source["social_identity"]["education_background"] = "在临洲职业学院完成公共服务训练。"
    record = SimpleNamespace(entity_type="character", data=source)
    summary = {
        "entity_id": CHARACTER_ID,
        "entity_type": "character",
        "name": "合成巡查员",
        "aliases": [],
        "summary": "合成角色",
        "tags": [],
    }

    detail = to_canon_detail(record, summary, [], [], SOURCE_FINGERPRINT)
    projected = detail.sections.character.profile

    assert projected["name"]["legal_name"]["full"] == "合成姓名"
    assert projected["name"]["aliases"][0]["value"] == "夜班记录员"
    assert projected["social_identity"]["family_context"] == "与家人保持每周联络。"
    assert projected["social_identity"]["education_background"] == "在临洲职业学院完成公共服务训练。"
    assert "sensitive_topics" not in str(projected)
    assert "PRIVATE_SYNTHETIC_TOPIC" not in str(projected)


def test_profile_draft_export_applies_only_accepted_patch_and_excludes_ai_history() -> None:
    drafts = FakeCharacterDrafts([{
        "proposal_id": "profile-draft-1",
        "target_character_id": CHARACTER_ID,
        "name": "合成巡查员",
    }])
    drafts.record = {
        "revision": 4,
        "updated_at": "2026-10-31T02:00:00Z",
        "proposal": {
            "mode": "EXISTING_CHARACTER_EDIT",
            "edit_context": {
                "target_character_id": CHARACTER_ID,
                "target_name": "合成巡查员",
                "source_fingerprint": SOURCE_FINGERPRINT,
                "accepted_changes": {
                    "character_hook.first_impression": "已审核的人物定位调整。",
                    "weapon_design": {
                        key: value
                        for key, value in _weapon_design(status="UNREVIEWED").items()
                        if key != "design_status"
                    },
                },
                "proposal_only_changes": {"background": "已保存但尚未写入 Canon 的补充背景。"},
                "ai_history": [{"request": "PRIVATE_UNACCEPTED_SENTINEL"}],
            },
        },
    }
    app = _application(drafts=drafts)
    request = PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_character=True,
        character_source="DRAFT",
        character_draft_id="profile-draft-1",
    )

    artifact = app.export(request)
    text = _pdf_text(artifact.content)

    assert "已审核的人物定位调整" in text
    assert "不速之客" in text
    assert "武器形态" in text
    assert "未正式确认" in text
    assert "从独自巡查走向建立互助队伍" in text
    assert "夜间独居长者" in text
    assert "与家人保持每周联络" in text
    assert "在东岸长大" in text
    assert "姓名设计" in text
    assert "已保存人物草稿" in text and "修订 4" in text
    assert "PRIVATE_UNACCEPTED_SENTINEL" not in text
    assert "PRIVATE_SYNTHETIC_TOPIC" not in text
    assert "尚未写入正式 Canon" in text
    assert "{\"" not in text


def test_combat_export_includes_effects_growth_and_all_six_constellations() -> None:
    combat = FakeCombatDesigner(character={
        "character_id": CHARACTER_ID,
        "display_name": "合成巡查员",
        "source_fingerprint": SOURCE_FINGERPRINT,
        "kit": _kit(),
    })
    app = _application(combat=combat)
    request = PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_combat=True,
        combat_source="CANON",
    )

    artifact = app.export(request)
    text = _pdf_text(artifact.content)

    assert "普通攻击 · 合成技能1" in text
    assert "E 技能 · 合成技能3" in text
    assert "R 技能 · 合成技能6" in text
    assert "实际效果" in text
    assert "124.45" in text
    assert "数值表：伤害倍率" in text
    assert "技能等级" in text
    for index in range(1, 7):
        assert f"C{index}" in text
    assert "合成命座3的实际效果" in text
    assert "终结技伤害倍率" in text
    assert "正式 Canon" in text


def test_merged_export_has_one_cover_toc_and_independent_source_labels() -> None:
    combat = FakeCombatDesigner(character={
        "character_id": CHARACTER_ID,
        "display_name": "合成巡查员",
        "source_fingerprint": SOURCE_FINGERPRINT,
        "kit": _kit(),
    })
    app = _application(combat=combat)
    request = PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_character=True,
        include_combat=True,
        character_source="CANON",
        combat_source="CANON",
    )

    artifact = app.export(request)
    reader = PdfReader(BytesIO(artifact.content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert len(reader.pages) >= 4
    assert text.count("目录") == 1
    assert "第一部分 · 人物档案" in text
    assert "第二部分 · 战斗技能" in text
    assert text.count("人物设定来源：正式 Canon") == 1
    assert text.count("战斗技能来源：正式 Canon") == 1
    assert artifact.filename.endswith(".pdf")


def test_confirmed_weapon_is_in_profile_combat_and_merged_pdfs_without_duplication() -> None:
    class WeaponCanon(FakeCanon):
        def get(self, entity_id: str) -> dict[str, Any]:
            detail = super().get(entity_id)
            if entity_id == CHARACTER_ID:
                detail["sections"]["character"]["profile"]["weapon_design"] = _weapon_design()
            return detail

    weapon = _weapon_design()
    combat = FakeCombatDesigner(character={
        "character_id": CHARACTER_ID,
        "display_name": "合成巡查员",
        "source_fingerprint": SOURCE_FINGERPRINT,
        "source_label": "正式 Canon",
        "character_context": {"weapon_design": weapon},
        "kit": _kit(),
    })
    app = PDFExportApplication(WeaponCanon(), FakeCharacterDrafts(), combat)

    profile = app.export(PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_character=True,
        character_source="CANON",
    ))
    combat_pdf = app.export(PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_combat=True,
        combat_source="CANON",
    ))
    merged = app.export(PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_character=True,
        include_combat=True,
        character_source="CANON",
        combat_source="CANON",
    ))

    profile_text = _pdf_text(profile.content)
    combat_text = _pdf_text(combat_pdf.content)
    merged_text = _pdf_text(merged.content)
    assert "不速之客" in profile_text and "正式确认" in profile_text
    assert "不速之客" in combat_text and "正式确认" in combat_text
    assert "武器资料来源" in merged_text
    assert merged_text.count("不速之客") == 1
    assert merged_text.count("武器名称") == 1


def test_npc_profile_exports_without_rarity_or_combat_design() -> None:
    app = _application()
    request = PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_character=True,
        character_source="CANON",
    )

    artifact = app.export(request)
    text = _pdf_text(artifact.content)

    assert "合成巡查员" in text
    assert "社区巡查员" in text
    assert "NPC" in text
    assert "稀有度" not in text
    assert "没有正式战斗资料" not in text


def test_export_route_returns_downloadable_pdf_with_utf8_filename() -> None:
    app = _application()
    request = Request({
        "type": "http",
        "method": "POST",
        "path": "/api/pdf-export",
        "headers": [],
        "app": SimpleNamespace(state=SimpleNamespace(pdf_export=app)),
    })
    payload = PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_character=True,
        character_source="CANON",
    )

    response = export_pdf(payload, request)

    assert response.media_type == "application/pdf"
    assert response.body.startswith(b"%PDF-")
    assert "attachment" in response.headers["content-disposition"]
    assert "filename*=UTF-8''" in response.headers["content-disposition"]
    assert "%E5%90%88%E6%88%90%E5%B7%A1%E6%9F%A5%E5%91%98" in response.headers["content-disposition"]


def test_http_endpoint_serves_pdf_from_synthetic_canon_and_temporary_database(tmp_path: Path) -> None:
    app = create_app(
        canon_service=FakeCanon(),
        combat_designer_service=FakeCombatDesigner(),
        database_path=tmp_path / "studio-test.db",
        live_acceptance_enabled=False,
    )
    payload = {
        "character_id": CHARACTER_ID,
        "include_character": True,
        "include_combat": False,
        "character_source": "CANON",
        "character_draft_id": None,
        "combat_source": None,
        "combat_draft_id": None,
    }

    async def post_export():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/api/pdf-export", json=payload)

    response = asyncio.run(post_export())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.content.startswith(b"%PDF-")
    assert (tmp_path / "studio-test.db").exists()


def test_sources_keep_authoring_draft_snapshot_and_source_status_separate() -> None:
    combat = FakeCombatDesigner()
    combat.authoring_drafts = [{
        "draft_id": "authoring-draft-1",
        "character_id": CHARACTER_ID,
        "run_id": "run-synthetic-1",
        "revision": 2,
        "updated_at": "2026-10-31T02:00:00Z",
        "draft": {
            "character_name": "合成巡查员",
            "r_status": "NO_SKILL",
            "skills": {"basic_attack": {
                "name": "巡查记录",
                "description": "读取已保存的战斗创作草稿。",
                "trigger": "开始行动时",
                "actions": ["记录现场变化"],
            }},
        },
        "source_fingerprint": SOURCE_FINGERPRINT,
        "source_compatibility": {"status": "SOURCE_MATCH"},
        "draft_status": "PARTIAL_DRAFT",
        "product_status": "NEEDS_AI_COMPLETION",
        "canon_finalized": False,
    }]
    app = _application(combat=combat)

    sources = app.list_sources(CHARACTER_ID)

    authoring = sources["combat"]["authoring_drafts"][0]
    assert authoring["available"] is True
    assert authoring["canon_finalized"] is False
    assert authoring["draft_status"] == "PARTIAL_DRAFT"


def test_authoring_draft_export_keeps_optional_r_absent_and_uses_saved_snapshot() -> None:
    combat = FakeCombatDesigner()
    combat.authoring_drafts = [{
        "draft_id": "authoring-draft-1",
        "character_id": CHARACTER_ID,
        "revision": 2,
        "source_fingerprint": SOURCE_FINGERPRINT,
        "source_compatibility": {"status": "SOURCE_MATCH"},
        "canon_finalized": False,
        "draft_status": "PARTIAL_DRAFT",
        "validation": {"status": "INVALID"},
        "draft": {
            "character_name": "合成巡查员",
            "r_status": "NO_SKILL",
            "core_concept": {"summary": "以观察和记录支援队友。"},
            "skills": {"basic_attack": {
                "name": "巡查记录",
                "description": "读取已保存的战斗创作草稿。",
                "trigger": "开始行动时",
                "actions": ["记录现场变化"],
            }},
            "numeric": {
                "values": [{
                    "authoring_id": "basic_damage",
                    "label": "普通攻击倍率",
                    "value": 80,
                    "unit": "%",
                    "level_values": [80 + index for index in range(15)],
                }],
                "constellations": [],
            },
        },
    }]
    app = _application(combat=combat)
    request = PDFExportRequestDTO(
        character_id=CHARACTER_ID,
        include_combat=True,
        combat_source="AUTHORING_DRAFT",
        combat_draft_id="authoring-draft-1",
    )

    text = _pdf_text(app.export(request).content)

    assert "已保存战斗创作草稿 · 修订 2" in text
    assert "巡查记录" in text
    assert "普通攻击倍率" in text
    assert "94" in text
    assert "R 为可选技能" in text
    assert "R 技能 ·" not in text



# Contract fixture from docs/along_street_combat_design_v1.0.md and the
# canonical COMBAT_SKILLKIT_*_LABELS. Deliberately literal so a drift on either
# side fails here instead of re-using the implementation as its own expectation.
_COMBAT_LABEL_CONTRACT = {
    "elements": {
        "kinetic": "动能",
        "heat": "灼热",
        "frost": "凝霜",
        "electromagnetic": "电磁",
        "sonic": "声振",
        "interference": "干涉",
    },
    "professions": {
        "assault": "强袭",
        "breaker": "破势",
        "catalyst": "触媒",
        "coordinator": "协击",
        "amplifier": "增幅",
        "guard": "防护",
    },
    "roles": {
        "main_dps": "主输出",
        "sub_dps": "副输出",
        "support": "辅助",
        "healer": "治疗",
        "control": "控制",
        "defense": "防护",
    },
    "slots": {
        "basic_attack": "普通攻击",
        "passive": "被动技能",
        "e": "E 技能",
        "q": "Q 技能",
        "support": "Support 技能",
        "r": "R 技能",
    },
}


def test_pdf_combat_labels_follow_reviewed_terminology_contract() -> None:
    labels = pdf_labels._IDENTITY_LABELS

    assert labels["element"] == {**_COMBAT_LABEL_CONTRACT["elements"], "unresolved": "待确定"}
    assert labels["combat_profession"] == {**_COMBAT_LABEL_CONTRACT["professions"], "unresolved": "待确定"}
    assert labels["team_role"] == {**_COMBAT_LABEL_CONTRACT["roles"], "unresolved": "待确定"}
    assert pdf_labels._SLOT_LABELS == _COMBAT_LABEL_CONTRACT["slots"]

    # The party role (辅助) and the Support skill slot are different concepts.
    assert labels["team_role"]["support"] == "辅助"
    assert pdf_labels._SLOT_LABELS["support"] == "Support 技能"
    assert pdf_labels._SLOT_LABELS["support"] != labels["team_role"]["support"]

    assert "热能" not in labels["element"].values()
    assert "寒霜" not in labels["element"].values()
    assert "声波" not in labels["element"].values()
    assert "支援" not in labels["team_role"].values()

    # Unknown enum values pass through unchanged instead of being guessed.
    assert pdf_labels._identity_value("element", "plasma") == "plasma"
