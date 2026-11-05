"""Read current Canon/draft snapshots and render human-readable design PDFs."""

from __future__ import annotations

import copy
import hashlib
import html
import io
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from fontTools.ttLib import TTFont as FontToolsTTFont
from fontTools.varLib.instancer import instantiateVariableFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    ListFlowable,
    ListItem,
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

from ..errors import WebApplicationError
from ..schemas.pdf_exports import PDFExportRequestDTO
from .canon import CanonEntityNotFoundError
from .character_canon_updates import validate_character_canon_patch

_FONT_NAME = "GameAIStudioNotoSansSC"
_FONT_BOLD_NAME = "GameAIStudioNotoSansSCBold"
_FONT_REGISTRATION_LOCK = threading.Lock()
_SLOT_ORDER = ("basic_attack", "passive", "e", "q", "support", "r")
_SLOT_LABELS = {
    "basic_attack": "普通攻击",
    "passive": "被动技能",
    "e": "E 技能",
    "q": "Q 技能",
    "support": "Support 技能",
    "r": "R 技能",
}
_IDENTITY_LABELS = {
    "element": {
        "kinetic": "动能",
        "heat": "热能",
        "frost": "寒霜",
        "electromagnetic": "电磁",
        "sonic": "声波",
        "interference": "干涉",
        "unresolved": "待确定",
    },
    "combat_profession": {
        "assault": "强袭",
        "breaker": "破势",
        "catalyst": "触媒",
        "coordinator": "协击",
        "amplifier": "增幅",
        "guard": "防护",
        "unresolved": "待确定",
    },
    "team_role": {
        "main_dps": "主输出",
        "sub_dps": "副输出",
        "support": "支援",
        "healer": "治疗",
        "control": "控制",
        "defense": "防护",
        "unresolved": "待确定",
    },
}
_FIELD_LABELS = {
    "display_name": "姓名",
    "name": "姓名信息",
    "identity": "身份与所属组织",
    "basic_profile": "基本资料",
    "life": "生活与经历",
    "gameplay": "游戏内角色资料",
    "role_type": "角色类型",
    "combat": "战斗参与背景",
    "mode": "命名方式",
    "legal_name": "法定姓名",
    "native_name": "本地姓名",
    "localized_name": "本地化名称",
    "codename": "代号",
    "stage_name": "艺名",
    "online_handle": "网络账号",
    "common_address": "常用称呼",
    "full": "全名",
    "language": "语言",
    "script": "文字系统",
    "method": "采用方式",
    "value": "内容",
    "context": "使用语境",
    "used_by": "使用者",
    "codename_design": "代号设计",
    "name_design": "姓名设计",
    "address_rules": "称呼规则",
    "public": "公众场合",
    "colleague": "同事之间",
    "friend": "朋友之间",
    "intimate": "亲密关系",
    "formal": "正式场合",
    "aliases": "别名",
    "legal_age_status": "年龄状态",
    "gender": "性别",
    "occupation": "职业",
    "workplace_or_school": "工作或就读地点",
    "pronouns": "代词",
    "nationality_or_cultural_background": "国籍或文化背景",
    "division_ids": "所属部门 ID",
    "assignments": "承担任务",
    "explicit_grants": "明确授权",
    "faction_id": "所属组织",
    "source_entity_id": "关系来源实体 ID",
    "target_entity_id": "关联实体 ID",
    "target_entity_type": "关联实体类型",
    "target_id": "关联角色 ID",
    "target_character_id": "关联角色 ID",
    "target_name": "关联人物",
    "status": "状态",
    "roles": "身份与角色",
    "responsibilities": "职责",
    "first_impression": "人物定位",
    "memorable_contrast": "反差特征",
    "visual_or_behavioral_motif": "视觉或行为标记",
    "character_hook": "人物记忆点",
    "social_identity": "社会评价",
    "social_background": "社会与生活背景",
    "social_reputation": "社会评价",
    "geography": "地理与活动区域",
    "current_city_id": "所在城市",
    "home_district_id": "居住区域",
    "primary_activity_areas": "主要活动区域",
    "city_id": "城市 ID",
    "district_id": "区域 ID",
    "location_id": "地点 ID",
    "origin_context": "成长或迁居背景",
    "phenotype": "外形类别与特征",
    "category": "类别",
    "visible_traits": "可见特征",
    "design_notes": "设计说明",
    "everyday_accommodations": "日常便利安排",
    "economic_background": "经济背景",
    "education_background": "教育背景",
    "family_context": "家庭情况",
    "housing_context": "居住情况",
    "combat_participation_reason": "参与战斗的原因",
    "tentative_role": "战斗定位",
    "notes": "备注",
    "canon_constraints": "人物 Canon 约束",
    "tags": "人物标签",
    "references": "命名参考与转化",
    "strategy": "命名策略",
    "work_or_source": "作品或来源",
    "element_used": "采用元素",
    "linguistic_notes": "语言说明",
    "public_identity_connection": "与公开身份的关联",
    "origin_type": "代号来源类型",
    "origin_story": "代号由来",
    "literal_meaning": "字面含义",
    "current_usage": "当前使用方式",
    "ability_status": "能力状态",
    "surface_traits": "外在性格",
    "underlying_traits": "内在特质",
    "values": "重视的事物",
    "contradictions": "性格矛盾",
    "dislikes": "不喜欢的事物",
    "habits": "习惯",
    "current_concerns": "当前关注",
    "routine": "日常安排",
    "hobbies": "兴趣爱好",
    "social_connections": "人物关系",
    "core_theme": "人物主题",
    "personal_conflict": "个人矛盾",
    "relationship_to_main_conflict": "与主线矛盾的关系",
    "story_entry_points": "故事入口",
    "growth_direction": "成长方向",
    "rule": "能力规则",
    "trigger": "触发条件",
    "limitation": "限制条件",
    "everyday_uses": "日常用途",
    "professional_uses": "专业用途",
    "risks": "风险",
    "speech_style": "语言特点",
    "knowledge_style": "信息习惯",
    "communication_habits": "沟通习惯",
    "default_information_behavior": "信息表达原则",
    "public_reputation": "公众评价",
    "professional_reputation": "专业评价",
    "playable": "可玩角色",
    "rarity": "稀有度",
    "release_status": "登场状态",
    "type": "关系类型",
    "relation_type": "关系类型",
    "direction": "关系方向",
    "available": "关联资料可用",
    "Canon 人物关系": "人物关系",
    "档案中的关系描述": "档案关系补充",
    "社会评价": "社会评价",
    "背景补充": "背景补充",
    "关系提案": "关系提案",
    "description": "说明",
    "trigger_text": "触发条件",
    "condition": "条件",
    "resource": "资源",
    "state": "状态名称",
    "purpose": "用途",
    "event": "触发时机",
    "operation": "效果类型",
    "target": "作用目标",
    "amount": "数值",
    "unit": "单位",
    "once_per_action": "每次行动至多触发一次",
    "input_type": "使用方式",
    "conditions": "触发条件",
    "cooldown_seconds": "冷却时间（秒）",
    "charges": "可用次数",
    "base_level": "基础技能等级",
    "effects": "实际效果",
    "resource_rules": "资源规则",
    "state_transitions": "状态变化",
    "modes": "技能模式",
    "design_version": "设计版本",
    "team_role": "队伍定位",
    "combat_profession": "战斗职业",
    "effect": "效果",
    "progression_modifiers": "成长修正",
    "mechanism_notes": "机制说明",
    "mechanism_gap": "机制说明是否仍有缺口",
    "runtime_validation_status": "运行验证状态",
    "weapon_name": "武器名称",
    "weapon_category": "武器类别",
    "weapon_form": "武器形态",
    "weapon_operation": "使用方式",
    "weapon_combat_expression": "战斗表现",
    "weapon_special_properties": "已确认的异常性质",
    "weapon_character_connection": "与人物的关联",
    "weapon_limitations": "武器限制",
    "weapon_design_status": "武器设定状态",
    "weapon_source": "武器资料来源",
    "combat_source": "战斗技能资料来源",
    "team_synergy": "队伍协同",
    "resources": "战斗资源",
    "states": "战斗状态",
    "triggers": "触发条件",
    "timelines": "战斗时间轴",
    "actions": "技能效果与机制",
    "combat_identity": "战斗定位",
    "core_concept": "核心玩法构思",
    "r_status": "R 配置状态",
    "技能状态": "技能状态",
    "draft_status": "草稿完整度",
    "product_status": "设计状态",
    "validation_status": "审核状态",
    "numeric_value": "当前数值",
    "level_12": "12 级锚点",
    "level_15": "15 级锚点",
    "character_name": "角色名称",
    "role_name": "角色定位",
    "theme": "主题",
}
_ENUM_LABELS = {
    "minor": "未成年",
    "adult": "成年人",
    "unknown": "未设定",
    "none": "无特殊能力",
    "stable": "稳定",
    "trained": "受训",
    "high_risk_certified": "高风险认证",
    "special_case": "特殊情形",
    "launch": "正式登场",
    "planned": "计划中",
    "unreleased": "尚未登场",
    "fixed": "固定姓名",
    "player_defined": "由玩家定义",
    "natural_naming": "自然命名",
    "family_background": "家庭背景",
    "classical_reference": "古典典故",
    "literary_reference": "文学参考",
    "mythological_reference": "神话参考",
    "film_reference": "影视参考",
    "theater_reference": "戏剧参考",
    "music_reference": "音乐参考",
    "visual_art_reference": "视觉艺术参考",
    "historical_reference": "历史参考",
    "religious_or_folklore_reference": "宗教或民俗参考",
    "professional_metaphor": "职业隐喻",
    "scientific_term": "科学术语",
    "foreign_language_wordplay": "外语双关",
    "phonetic_reference": "语音参考",
    "transliteration": "音译",
    "translation": "意译",
    "sound_design": "声音设计",
    "stage_identity": "舞台身份",
    "online_identity": "网络身份",
    "nickname_evolution": "昵称演变",
    "npc_only": "仅 NPC",
    "direct": "直接关联",
    "indirect": "间接关联",
    "institutional": "制度层面关联",
    "personal": "个人层面关联",
    "currently_none": "目前无直接关联",
    "baseline_humanoid": "基线人形",
    "partial_theriomorphic": "部分兽化",
    "full_theriomorphic": "完全兽化",
    "professional_alias": "职业别名",
    "team_or_band_name": "团队或乐团名称",
    "creator_signature": "创作者署名",
    "competition_nickname": "竞赛昵称",
    "project_call_sign": "项目呼号",
    "industry_name": "行业名称",
    "work_alias": "工作别名",
    "damage": "造成伤害",
    "heal": "治疗",
    "shield": "提供护盾",
    "apply_status": "施加状态",
    "remove_status": "移除状态",
    "gain_resource": "获得资源",
    "spend_resource": "消耗资源",
    "skill_used": "使用技能时",
    "direct_hit": "直接命中时",
    "damage_settled": "伤害结算时",
    "resource_changed": "资源变化时",
    "state_changed": "状态变化时",
    "actor_switched": "角色切换时",
    "support_switch": "支援切换时",
    "not_run": "未运行",
    "gaps_unverified": "机制缺口未验证",
    "ally": "盟友",
    "mentor": "导师",
    "friend": "朋友",
    "family": "家人",
    "reaction": "触发反应时",
    "time_advanced": "时间推进时",
    "target_invalidated": "目标失效时",
    "object_invalidated": "物件失效时",
    "scheduled": "到达预定时机时",
    "self": "自身",
    "enemy": "敌方目标",
    "selected_enemy": "选定敌方目标",
    "all_enemies": "所有敌方目标",
    "next_ally": "下一位友方角色",
    "team": "队伍",
    "partner": "协同角色",
    "defined": "已设计",
    "unresolved": "待补充",
    "no_skill": "未配置",
    "true": "是",
    "false": "否",
    "member_of": "所属",
    "related_to": "相关",
    "references": "引用",
    "features": "涉及",
    "involves": "涉及",
    "owned_by": "归属",
}
_SKILL_PARAMETER_LABELS = {
    "damage": "伤害倍率",
    "heal": "治疗倍率",
    "shield": "护盾量",
    "cooldown": "冷却时间",
    "charge": "可用次数",
    "resource": "资源数值",
    "quick": "快速模式",
    "steady": "稳轴模式",
    "first": "第一段",
    "second": "第二段",
    "direct": "直接效果",
    "followup": "后续效果",
    "normal": "普通攻击",
    "passive": "被动技能",
    "basic_attack": "普通攻击",
    "support": "Support 技能",
    "e": "E 技能",
    "q": "Q 技能",
    "r": "R 技能",
}
_INTERNAL_KEYS = frozenset({
    "effect_id",
    "source",
    "source_details",
    "source_action_id",
    "source_skill_id",
    "owner_actor_id",
    "actor_id",
    "target_id",
    "mechanic_program",
    "validation_metadata",
})


@dataclass(frozen=True)
class PDFArtifact:
    content: bytes
    filename: str


class PDFExportApplication:
    """Build documents from the current persisted source records without writes."""

    def __init__(self, canon: Any, character_drafts: Any, combat_designer: Any) -> None:
        self.canon = canon
        self.character_drafts = character_drafts
        self.combat_designer = combat_designer

    def list_sources(self, character_id: str) -> dict[str, Any]:
        canon_detail = self._try_canon_detail(character_id)
        character_profile = _character_profile(canon_detail) if canon_detail else None
        display_name = _string(canon_detail.get("name")) if canon_detail else ""

        character_drafts: list[dict[str, Any]] = []
        proposal_list = _to_mapping(self.character_drafts.list())
        for summary in proposal_list.get("proposals", []):
            if not isinstance(summary, Mapping):
                continue
            if summary.get("target_character_id") != character_id:
                continue
            proposal_id = _string(summary.get("proposal_id"))
            if not proposal_id:
                continue
            record = _to_mapping(self.character_drafts.open(proposal_id))
            proposal = _mapping(record.get("proposal"))
            context = _mapping(proposal.get("edit_context"))
            stale = not canon_detail or context.get("source_fingerprint") != canon_detail.get("source_fingerprint")
            available = bool(character_profile) and not stale
            character_drafts.append({
                "draft_id": proposal_id,
                "revision": record.get("revision"),
                "updated_at": record.get("updated_at"),
                "name": _string(context.get("target_name")) or _string(summary.get("name")) or display_name,
                "available": available,
                "reason": (
                    "人物档案草稿所依据的 Canon 已变化；为避免自动合并不同版本，请先解决版本冲突。"
                    if stale
                    else "Canon 人物档案缺少可导出的结构化设定。" if not character_profile else None
                ),
            })

        combat_character, combat_reason = self._try_combat_character(character_id)
        if not display_name and combat_character:
            display_name = _string(combat_character.get("display_name"))
        combat_drafts_response = _to_mapping(self.combat_designer.list_drafts())
        current_combat_fingerprint = _string(combat_character.get("source_fingerprint")) if combat_character else ""
        combat_drafts = []
        for draft in combat_drafts_response.get("drafts", []):
            if not isinstance(draft, Mapping) or draft.get("character_id") != character_id:
                continue
            kit = _mapping(draft.get("kit"))
            draft_fingerprint = _string(draft.get("source_fingerprint"))
            kit_fingerprint = _string(kit.get("source_fingerprint"))
            consistent = bool(draft_fingerprint) and draft_fingerprint == kit_fingerprint
            stale_source = bool(current_combat_fingerprint) and current_combat_fingerprint != draft_fingerprint
            combat_drafts.append({
                "draft_id": draft.get("draft_id"),
                "revision": draft.get("revision"),
                "updated_at": draft.get("updated_at"),
                "name": _string(kit.get("display_name")) or display_name or character_id,
                "available": consistent,
                "source_changed": stale_source,
                "reason": None if consistent else "战斗草稿与其保存的人物来源版本不一致，文件未生成。",
            })
        authoring_drafts = []
        for draft in self.combat_designer.list_authoring_drafts_for_character(character_id):
            draft_snapshot = _mapping(draft.get("draft"))
            compatibility = _mapping(draft.get("source_compatibility"))
            authoring_drafts.append({
                "draft_id": draft.get("draft_id"),
                "run_id": draft.get("run_id"),
                "revision": draft.get("revision"),
                "updated_at": draft.get("updated_at"),
                "name": _string(draft_snapshot.get("character_name")) or display_name or character_id,
                "available": bool(draft_snapshot),
                "source_changed": compatibility.get("status") in {"PROFILE_CONFLICT", "SOURCE_VERSION_CHANGED"},
                "reason": None if draft_snapshot else "已保存的战斗创作草稿没有可导出的内容。",
                "draft_status": draft.get("draft_status"),
                "product_status": draft.get("product_status"),
                "canon_finalized": bool(draft.get("canon_finalized")),
                "source_compatibility": _string(compatibility.get("status")) or None,
            })

        return {
            "schema_version": "web-pdf-export-sources/0.1",
            "character_id": character_id,
            "display_name": display_name or character_id,
            "character": {
                "formal": {
                    "available": bool(character_profile),
                    "label": "正式 Canon",
                    "source_fingerprint": _string(canon_detail.get("source_fingerprint")) if canon_detail else None,
                    "reason": None if character_profile else "没有可导出的人物 Canon 档案。",
                },
                "drafts": character_drafts,
            },
            "combat": {
                "formal": {
                    "available": combat_character is not None,
                    "label": "正式 Canon",
                    "design_version": _string(_mapping(combat_character.get("kit")).get("design_version")) if combat_character else None,
                    "reason": None if combat_character else combat_reason,
                },
                "drafts": combat_drafts,
                "authoring_drafts": authoring_drafts,
                "reason": combat_reason if combat_character is None else None,
            },
        }

    def export(self, request: PDFExportRequestDTO) -> PDFArtifact:
        canon_detail: dict[str, Any] | None = None
        character_document: dict[str, Any] | None = None
        combat_document: dict[str, Any] | None = None

        if request.include_character:
            canon_detail = self._require_canon_detail(request.character_id)
            character_document = self._resolve_character_document(request, canon_detail)
        if request.include_combat:
            combat_document = self._resolve_combat_document(request)

        name = (
            _string(_mapping(character_document).get("display_name"))
            if character_document
            else _string(_mapping(combat_document).get("display_name"))
        ) or request.character_id
        kind = (
            "人物设定与战斗技能"
            if request.include_character and request.include_combat
            else "人物设定" if request.include_character else "战斗技能"
        )
        sources = [
            _string(_mapping(character_document).get("source_label")) if character_document else "",
            _string(_mapping(combat_document).get("source_label")) if combat_document else "",
        ]
        filename = _make_filename(name, kind, sources)
        content = render_design_pdf(
            character_document=character_document,
            combat_document=combat_document,
            document_title=f"{name} · {kind}",
        )
        return PDFArtifact(content=content, filename=filename)

    def _resolve_character_document(
        self,
        request: PDFExportRequestDTO,
        canon_detail: dict[str, Any],
    ) -> dict[str, Any]:
        profile = _character_profile(canon_detail)
        if profile is None:
            raise _export_error(
                "PDF_CHARACTER_PROFILE_UNAVAILABLE",
                "当前人物没有可导出的结构化档案。",
                409,
            )
        profile = copy.deepcopy(profile)
        proposal_additions: dict[str, Any] = {}
        source_label = "正式 Canon"
        revision = None

        if request.character_source == "DRAFT":
            assert request.character_draft_id is not None
            record = _to_mapping(self.character_drafts.open(request.character_draft_id))
            proposal = _mapping(record.get("proposal"))
            context = _mapping(proposal.get("edit_context"))
            if proposal.get("mode") != "EXISTING_CHARACTER_EDIT" or context.get("target_character_id") != request.character_id:
                raise _export_error(
                    "PDF_CHARACTER_DRAFT_MISMATCH",
                    "所选人物草稿不属于当前稳定角色 ID。",
                    404,
                )
            if context.get("source_fingerprint") != canon_detail.get("source_fingerprint"):
                raise _export_error(
                    "PDF_CHARACTER_DRAFT_STALE",
                    "人物档案草稿基于旧版 Canon；为避免自动合并冲突版本，请先解决冲突。",
                    409,
                )
            changes = _mapping(context.get("accepted_changes"))
            try:
                validate_character_canon_patch(changes)
            except ValueError:
                raise _export_error(
                    "PDF_CHARACTER_DRAFT_INVALID",
                    "人物草稿包含当前档案结构无法安全应用的字段。",
                    409,
                ) from None
            _apply_profile_patch(profile, changes)
            proposal_additions = _mapping(context.get("proposal_only_changes"))
            revision = record.get("revision")
            source_label = f"已保存人物草稿 · 修订 {revision}"

        profile_name = _string(_mapping(profile.get("name")).get("display_name"))
        display_name = profile_name or _string(canon_detail.get("name")) or request.character_id
        faction_id = _string(_mapping(profile.get("identity")).get("faction_id"))
        faction_name = None
        if faction_id:
            try:
                faction_name = _string(_to_mapping(self.canon.get(faction_id)).get("name")) or None
            except CanonEntityNotFoundError:
                faction_name = None
        return {
            "character_id": request.character_id,
            "display_name": display_name,
            "source_label": source_label,
            "source_fingerprint": _string(canon_detail.get("source_fingerprint")),
            "revision": revision,
            "profile": profile,
            "faction_name": faction_name,
            "relationships": canon_detail.get("relationships", []),
            "proposal_additions": proposal_additions,
        }

    def _resolve_combat_document(self, request: PDFExportRequestDTO) -> dict[str, Any]:
        if request.combat_source == "CANON":
            character, reason = self._try_combat_character(request.character_id)
            if character is None:
                raise _export_error(
                    "PDF_COMBAT_CANON_UNAVAILABLE",
                    reason or "当前角色没有正式战斗技能资料。",
                    409,
                )
            kit = _mapping(character.get("kit"))
            character_context = _mapping(character.get("character_context"))
            if kit.get("character_id") != request.character_id:
                raise _export_error(
                    "PDF_COMBAT_CANON_ID_MISMATCH",
                    "正式战斗资料的角色 ID 与当前选择不一致。",
                    409,
                )
            return {
                "character_id": request.character_id,
                "display_name": _string(character.get("display_name")) or _string(kit.get("display_name")),
                "source_label": "正式 Canon",
                "source_fingerprint": _string(character.get("source_fingerprint")),
                "revision": None,
                "kit": kit,
                "weapon_design": copy.deepcopy(_mapping(character_context.get("weapon_design"))) or None,
                "source_changed": False,
            }

        assert request.combat_draft_id is not None
        if request.combat_source == "AUTHORING_DRAFT":
            record = _to_mapping(self.combat_designer.get_authoring_draft_by_id(request.combat_draft_id))
            if record.get("character_id") != request.character_id:
                raise _export_error(
                    "PDF_COMBAT_DRAFT_MISMATCH",
                    "所选战斗创作草稿不属于当前稳定角色 ID。",
                    404,
                )
            draft = _mapping(record.get("draft"))
            if not draft:
                raise _export_error(
                    "PDF_COMBAT_DRAFT_INVALID",
                    "已保存的战斗创作草稿没有可导出内容。",
                    409,
                )
            revision = record.get("revision")
            source_label = f"已保存战斗创作草稿 · 修订 {revision}"
            if record.get("canon_finalized"):
                source_label += " · 已关联正式 Canon（仍按草稿快照导出）"
            compatibility = _mapping(record.get("source_compatibility"))
            source_changed = compatibility.get("status") in {"PROFILE_CONFLICT", "SOURCE_VERSION_CHANGED"}
            current_character, _reason = self._try_combat_character(request.character_id)
            current_context = _mapping(_mapping(current_character).get("character_context"))
            if source_changed:
                source_label += " · 基于旧人物版本（未与当前 Canon 合并）"
            return {
                "character_id": request.character_id,
                "display_name": _string(draft.get("character_name")) or request.character_id,
                "source_label": source_label,
                "source_fingerprint": _string(record.get("source_fingerprint")),
                "revision": revision,
                "authoring_draft": record,
                "weapon_design": copy.deepcopy(_mapping(current_context.get("weapon_design"))) or None,
                "source_changed": source_changed,
            }

        record = _to_mapping(self.combat_designer.get_draft(request.combat_draft_id))
        kit = _mapping(record.get("kit"))
        if record.get("character_id") != request.character_id or kit.get("character_id") != request.character_id:
            raise _export_error(
                "PDF_COMBAT_DRAFT_MISMATCH",
                "所选战斗草稿不属于当前稳定角色 ID。",
                404,
            )
        fingerprint = _string(record.get("source_fingerprint"))
        if not fingerprint or fingerprint != _string(kit.get("source_fingerprint")):
            raise _export_error(
                "PDF_COMBAT_DRAFT_INVALID",
                "战斗草稿与保存时的人物来源版本不一致，文件未生成。",
                409,
            )
        current, _reason = self._try_combat_character(request.character_id)
        source_changed = bool(current and current.get("source_fingerprint") != fingerprint)
        current_context = _mapping(_mapping(current).get("character_context"))
        revision = record.get("revision")
        source_label = f"已保存战斗草稿 · 修订 {revision}"
        if source_changed:
            source_label += " · 基于旧人物版本（未与当前 Canon 合并）"
        return {
            "character_id": request.character_id,
            "display_name": _string(kit.get("display_name")) or request.character_id,
            "source_label": source_label,
            "source_fingerprint": fingerprint,
            "revision": revision,
            "kit": kit,
            "weapon_design": copy.deepcopy(_mapping(current_context.get("weapon_design"))) or None,
            "source_changed": source_changed,
        }

    def _try_canon_detail(self, character_id: str) -> dict[str, Any] | None:
        try:
            detail = _to_mapping(self.canon.get(character_id))
        except CanonEntityNotFoundError:
            return None
        if detail.get("entity_type") != "character" or detail.get("entity_id") != character_id:
            return None
        return detail

    def _require_canon_detail(self, character_id: str) -> dict[str, Any]:
        detail = self._try_canon_detail(character_id)
        if detail is None:
            raise _export_error(
                "PDF_CHARACTER_NOT_FOUND",
                "没有找到该稳定角色 ID 对应的人物档案。",
                404,
            )
        return detail

    def _try_combat_character(self, character_id: str) -> tuple[dict[str, Any] | None, str | None]:
        try:
            character = _to_mapping(self.combat_designer.get_character(character_id))
        except WebApplicationError as error:
            if error.status_code == 404:
                return None, "该角色没有正式战斗技能资料；仍可单独导出人物设定。"
            raise
        return character, None


def render_design_pdf(
    *,
    character_document: Mapping[str, Any] | None,
    combat_document: Mapping[str, Any] | None,
    document_title: str,
) -> bytes:
    """Render one searchable PDF with source labels, a generated TOC, and page numbers."""

    font_name, bold_font_name = _ensure_cjk_fonts()
    styles = _document_styles(font_name, bold_font_name)
    output = io.BytesIO()
    doc = _DesignDocument(
        output,
        pagesize=A4,
        leftMargin=17 * mm,
        rightMargin=17 * mm,
        topMargin=19 * mm,
        bottomMargin=17 * mm,
        title=document_title,
        author="Game AI Agent Studio",
        subject="Character and Combat Design",
    )
    doc.styles_for_export = styles

    story: list[Any] = _cover_story(
        document_title,
        character_document,
        combat_document,
        styles,
    )
    toc = TableOfContents()
    toc.levelStyles = [styles["TOCLevelOne"], styles["TOCLevelTwo"]]
    toc.dotsMinLevel = 0
    story.extend([
        PageBreak(),
        Paragraph("目录", styles["TOCHeading"]),
        Spacer(1, 5 * mm),
        toc,
        PageBreak(),
    ])

    if character_document is not None:
        _append_character_story(story, character_document, styles)
    if combat_document is not None:
        if character_document is not None:
            story.append(PageBreak())
        combat_section_offset = 0
        if character_document is not None:
            character_profile = _mapping(character_document.get("profile"))
            combat_section_offset = 11 if _mapping(character_profile.get("weapon_design")) else 10
        _append_combat_story(
            story,
            combat_document,
            styles,
            section_offset=combat_section_offset,
            include_weapon=character_document is None,
        )

    doc.multiBuild(story, maxPasses=4, onFirstPage=_draw_cover_page, onLaterPages=_append_running_page)
    return output.getvalue()


class _DesignDocument(SimpleDocTemplate):
    styles_for_export: Mapping[str, ParagraphStyle]
    _outline_index = 0

    def afterFlowable(self, flowable: Any) -> None:
        if not isinstance(flowable, Paragraph):
            return
        style_name = flowable.style.name
        if style_name not in {"ExportHeadingOne", "ExportHeadingTwo"}:
            return
        level = 0 if style_name == "ExportHeadingOne" else 1
        title = flowable.getPlainText()
        self._outline_index += 1
        key = f"design-section-{self._outline_index}"
        self.canv.bookmarkPage(key)
        self.canv.addOutlineEntry(title, key, level=level, closed=False)
        self.notify("TOCEntry", (level, title, self.page))


def _ensure_cjk_fonts() -> tuple[str, str]:
    with _FONT_REGISTRATION_LOCK:
        registered = set(pdfmetrics.getRegisteredFontNames())
        if {_FONT_NAME, _FONT_BOLD_NAME} <= registered:
            return _FONT_NAME, _FONT_BOLD_NAME

        candidates = [
            Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
            Path(r"C:\Windows\Fonts\NotoSerifSC-VF.ttf"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        ]
        present_count = 0
        errors: list[str] = []
        for font_path in candidates:
            if not font_path.is_file():
                continue
            present_count += 1
            try:
                regular_path = _embeddable_cjk_font_path(font_path, 400)
                bold_path = _embeddable_cjk_font_path(font_path, 700)
                is_collection = font_path.suffix.lower() == ".ttc"
                regular = TTFont(
                    _FONT_NAME,
                    str(regular_path),
                    subfontIndex=0 if is_collection else None,
                )
                bold = TTFont(
                    _FONT_BOLD_NAME,
                    str(bold_path),
                    subfontIndex=0 if bold_path.suffix.lower() == ".ttc" else None,
                )
                pdfmetrics.registerFont(regular)
                pdfmetrics.registerFont(bold)
                pdfmetrics.registerFontFamily(
                    _FONT_NAME,
                    normal=_FONT_NAME,
                    bold=_FONT_BOLD_NAME,
                    italic=_FONT_NAME,
                    boldItalic=_FONT_BOLD_NAME,
                )
                return _FONT_NAME, _FONT_BOLD_NAME
            except Exception as error:
                errors.append(type(error).__name__)

    raise _export_error(
        "PDF_CJK_FONT_UNAVAILABLE",
        "服务器缺少可嵌入的中文 TrueType 字体，PDF 未生成。",
        503,
        details={
            "font_candidates_present": present_count,
            "font_load_errors": errors,
        },
    )


def _embeddable_cjk_font_path(font_path: Path, weight: int) -> Path:
    font = FontToolsTTFont(str(font_path), fontNumber=0 if font_path.suffix.lower() == ".ttc" else -1)
    if int(font["OS/2"].fsType) & 0x0002:
        raise ValueError("font prohibits PDF embedding")
    codepoints = {
        ord(character)
        for character in "角色设定人物与战斗技能"
    }
    cmap = {
        codepoint
        for table in font["cmap"].tables
        if table.isUnicode()
        for codepoint in table.cmap
    }
    if not codepoints <= cmap:
        raise ValueError("font is missing required Chinese glyphs")

    axes = {axis.axisTag for axis in font["fvar"].axes} if "fvar" in font else set()
    if "wght" not in axes:
        return font_path

    # The Windows Noto variable font defaults to weight 100; pin readable static
    # weights in a system-temp cache because ReportLab otherwise embeds that thin default.
    digest = hashlib.sha256(font_path.read_bytes()).hexdigest()[:16]
    cache_directory = Path(tempfile.gettempdir()) / "game-ai-agent-pdf-fonts"
    cache_directory.mkdir(parents=True, exist_ok=True)
    cached_path = cache_directory / f"notosanssc-{digest}-{weight}.ttf"
    if cached_path.is_file():
        cached_font = FontToolsTTFont(str(cached_path))
        expected_style = "NotoSansSC-Regular" if weight < 600 else "NotoSansSC-Bold"
        cached_style = cached_font["name"].getDebugName(6)
        if (
            "fvar" not in cached_font
            and not (int(cached_font["OS/2"].fsType) & 0x0002)
            and cached_style == expected_style
        ):
            return cached_path

    static_font = instantiateVariableFont(
        font,
        {"wght": weight},
        updateFontNames=True,
        static=True,
    )
    temporary_path = cached_path.with_name(
        f".{cached_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        static_font.save(str(temporary_path))
        os.replace(temporary_path, cached_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return cached_path


def _document_styles(font_name: str, bold_font_name: str) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()["BodyText"]
    return {
        "CoverKicker": ParagraphStyle(
            "CoverKicker", parent=base, fontName=font_name, fontSize=10, leading=16,
            textColor=colors.HexColor("#55816d"), alignment=TA_CENTER, spaceAfter=8 * mm,
        ),
        "CoverTitle": ParagraphStyle(
            "CoverTitle", parent=base, fontName=bold_font_name, fontSize=27, leading=38,
            textColor=colors.HexColor("#1a2924"), alignment=TA_CENTER, spaceAfter=5 * mm,
            wordWrap="CJK",
        ),
        "CoverSubtitle": ParagraphStyle(
            "CoverSubtitle", parent=base, fontName=font_name, fontSize=13, leading=21,
            textColor=colors.HexColor("#52625c"), alignment=TA_CENTER, spaceAfter=4 * mm,
            wordWrap="CJK",
        ),
        "CoverMeta": ParagraphStyle(
            "CoverMeta", parent=base, fontName=font_name, fontSize=10, leading=16,
            textColor=colors.HexColor("#45544e"), alignment=TA_CENTER, wordWrap="CJK",
        ),
        "TOCHeading": ParagraphStyle(
            "TOCHeading", parent=base, fontName=bold_font_name, fontSize=22, leading=29,
            textColor=colors.HexColor("#1a2924"), spaceAfter=3 * mm,
        ),
        "TOCLevelOne": ParagraphStyle(
            "TOCLevelOne", parent=base, fontName=font_name, fontSize=11, leading=19,
            leftIndent=0, firstLineIndent=0, textColor=colors.HexColor("#243830"),
        ),
        "TOCLevelTwo": ParagraphStyle(
            "TOCLevelTwo", parent=base, fontName=font_name, fontSize=9.5, leading=15,
            leftIndent=15, firstLineIndent=0, textColor=colors.HexColor("#53635c"),
        ),
        "ExportHeadingOne": ParagraphStyle(
            "ExportHeadingOne", parent=base, fontName=bold_font_name, fontSize=20, leading=28,
            textColor=colors.HexColor("#17382c"), spaceBefore=4 * mm, spaceAfter=5 * mm,
            keepWithNext=True, wordWrap="CJK",
        ),
        "ExportHeadingTwo": ParagraphStyle(
            "ExportHeadingTwo", parent=base, fontName=bold_font_name, fontSize=15, leading=22,
            textColor=colors.HexColor("#263d33"), spaceBefore=5 * mm, spaceAfter=2.5 * mm,
            keepWithNext=True, wordWrap="CJK",
        ),
        "ExportHeadingThree": ParagraphStyle(
            "ExportHeadingThree", parent=base, fontName=bold_font_name, fontSize=11, leading=16,
            textColor=colors.HexColor("#3d5148"), spaceBefore=2.5 * mm, spaceAfter=1.5 * mm,
            keepWithNext=True, wordWrap="CJK",
        ),
        "ExportBody": ParagraphStyle(
            "ExportBody", parent=base, fontName=font_name, fontSize=10.8, leading=17,
            textColor=colors.HexColor("#26322d"), spaceAfter=2.2 * mm,
            wordWrap="CJK", allowWidows=0, allowOrphans=0,
        ),
        "ExportBodySmall": ParagraphStyle(
            "ExportBodySmall", parent=base, fontName=font_name, fontSize=9.3, leading=14,
            textColor=colors.HexColor("#52615a"), spaceAfter=1.2 * mm, wordWrap="CJK",
        ),
        "ExportSource": ParagraphStyle(
            "ExportSource", parent=base, fontName=font_name, fontSize=9.6, leading=15,
            textColor=colors.HexColor("#52705f"), backColor=colors.HexColor("#eef4f0"),
            borderColor=colors.HexColor("#c3d5ca"), borderWidth=0.5, borderPadding=7,
            spaceAfter=4 * mm, wordWrap="CJK",
        ),
        "TableHeader": ParagraphStyle(
            "TableHeader", parent=base, fontName=bold_font_name, fontSize=9.3, leading=13,
            textColor=colors.white, wordWrap="CJK",
        ),
        "TableCell": ParagraphStyle(
            "TableCell", parent=base, fontName=font_name, fontSize=9.2, leading=13,
            textColor=colors.HexColor("#26322d"), wordWrap="CJK",
        ),
    }


def _cover_story(
    document_title: str,
    character_document: Mapping[str, Any] | None,
    combat_document: Mapping[str, Any] | None,
    styles: Mapping[str, ParagraphStyle],
) -> list[Any]:
    story: list[Any] = [Spacer(1, 38 * mm)]
    story.append(Paragraph("GAME AI STUDIO · 角色设计文档", styles["CoverKicker"]))
    story.append(HRFlowable(width="32%", thickness=2, color=colors.HexColor("#74a188"), spaceBefore=1 * mm, spaceAfter=9 * mm))
    story.append(Paragraph(_escape(document_title), styles["CoverTitle"]))
    story.append(Paragraph("角色档案与战斗设计", styles["CoverSubtitle"]))
    story.append(Spacer(1, 10 * mm))
    lines = [f"角色稳定 ID：{_escape(_cover_character_id(character_document, combat_document))}"]
    if character_document is not None:
        lines.append(f"人物设定来源：{_escape(_string(character_document.get('source_label')))}")
    if combat_document is not None:
        lines.append(f"战斗技能来源：{_escape(_string(combat_document.get('source_label')))}")
    lines.append(f"导出时间：{_escape(datetime.now().astimezone().strftime('%Y-%m-%d %H:%M'))}")
    story.append(Paragraph("<br/>".join(lines), styles["CoverMeta"]))
    story.append(Spacer(1, 18 * mm))
    story.append(Paragraph("本文件只包含已保存的角色资料。草稿与正式 Canon 分别标记；未接受的 AI 提案不会作为当前内容导出。", styles["ExportBodySmall"]))
    return story


def _cover_character_id(
    character_document: Mapping[str, Any] | None,
    combat_document: Mapping[str, Any] | None,
) -> str:
    source = character_document if character_document is not None else combat_document or {}
    return _string(source.get("character_id"))


def _append_character_story(
    story: list[Any],
    document: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
) -> None:
    story.append(Paragraph("第一部分 · 人物档案", styles["ExportHeadingOne"]))
    _append_source_line(story, document, styles)
    profile = _mapping(document.get("profile"))
    name = _mapping(profile.get("name"))
    basic = _mapping(profile.get("basic_profile"))
    gameplay = _mapping(profile.get("gameplay"))
    life = _mapping(profile.get("life"))
    narrative = _mapping(profile.get("narrative"))
    overview = {
        "display_name": name.get("display_name") or document.get("display_name"),
        "aliases": name.get("aliases"),
        "occupation": basic.get("occupation"),
        "gender": basic.get("gender"),
        "legal_age_status": basic.get("legal_age_status"),
        "role_type": (
            "可玩角色" if gameplay.get("playable") is True
            else "NPC" if gameplay.get("playable") is False
            else None
        ),
        "rarity": gameplay.get("rarity"),
        "release_status": gameplay.get("release_status"),
    }
    _append_section(story, "1. 人物概览", overview, styles)

    identity = copy.deepcopy(_mapping(profile.get("identity")))
    faction_name = _string(document.get("faction_name"))
    if faction_name:
        identity["所属组织"] = faction_name
        identity.pop("faction_id", None)
    _append_section(story, "2. 身份与所属组织", identity, styles)

    name_details = {
        key: value for key, value in name.items()
        if key not in {"display_name", "aliases"} and _has_content(value)
    }
    naming = {
        "name": name_details,
        "name_design": profile.get("name_design"),
        "codename_design": profile.get("codename_design"),
        "address_rules": profile.get("address_rules"),
        "character_hook": profile.get("character_hook"),
    }
    _append_section(story, "3. 称呼、命名与人物定位", naming, styles)

    _append_section(story, "4. 性格与行为特征", _mapping(profile.get("personality")), styles)

    social_identity = _mapping(profile.get("social_identity"))
    background = {
        "basic_profile": {
            key: basic.get(key)
            for key in ("pronouns", "nationality_or_cultural_background")
            if key in basic
        },
        "geography": profile.get("geography"),
        "phenotype": profile.get("phenotype"),
        "social_background": {
            key: social_identity.get(key)
            for key in ("economic_background", "education_background", "family_context", "housing_context")
            if key in social_identity
        },
        "life": {key: life.get(key) for key in ("routine", "hobbies") if key in life},
        "narrative": {
            key: narrative.get(key)
            for key in ("relationship_to_main_conflict", "story_entry_points")
            if key in narrative
        },
    }
    _append_section(story, "5. 人物经历与背景", background, styles)

    _append_section(story, "6. 个人目标与人物矛盾", {
        "current_concerns": life.get("current_concerns"),
        "core_theme": narrative.get("core_theme"),
        "personal_conflict": narrative.get("personal_conflict"),
        "growth_direction": narrative.get("growth_direction"),
    }, styles)
    _append_section(story, "7. 能力规则", _mapping(profile.get("ability")), styles)
    relationships = document.get("relationships")
    social_connections = life.get("social_connections")
    relationship_content: dict[str, Any] = {}
    reputation = {
        key: social_identity.get(key)
        for key in ("public_reputation", "professional_reputation")
        if key in social_identity
    }
    relationship_content["social_reputation"] = reputation
    if isinstance(relationships, list) and relationships:
        relationship_content["Canon 人物关系"] = relationships
    if social_connections:
        relationship_content["档案中的关系描述"] = social_connections
    _append_section(story, "8. 人物关系与社会评价", relationship_content, styles)

    voice = _mapping(profile.get("agent_profile"))
    _append_section(story, "9. 语言特点与台词", {
        "speech_style": voice.get("speech_style"),
        "communication_habits": voice.get("communication_habits"),
        "knowledge_style": voice.get("knowledge_style"),
        "default_information_behavior": voice.get("default_information_behavior"),
        "代表台词": voice.get("sample_quotes") or voice.get("dialogue_examples"),
    }, styles)

    weapon = _mapping(profile.get("weapon_design"))
    if weapon:
        _append_weapon_section(
            story,
            weapon,
            styles,
            title="10. 武器设定",
            source_label=_string(document.get("source_label")),
        )

    already_rendered = {
        "name", "basic_profile", "identity", "name_design", "codename_design", "address_rules",
        "character_hook", "personality", "life", "narrative", "ability", "gameplay",
        "agent_profile", "social_identity", "geography", "phenotype", "weapon_design",
    }
    other_fields = {
        key: value
        for key, value in profile.items()
        if key not in already_rendered
        and value not in (None, "", [], {})
    }
    _append_section(story, "11. 其他已有设定" if weapon else "10. 其他已有设定", other_fields, styles)

    additions = _mapping(document.get("proposal_additions"))
    if additions:
        story.append(Paragraph("草稿附加提案 · 尚未写入正式 Canon", styles["ExportHeadingTwo"]))
        for key, value in additions.items():
            label = {"background": "背景补充", "relationship_ideas": "关系提案", "knowledge_scope": "知识范围提案", "social_role": "社会角色提案"}.get(key, "补充提案")
            _append_field(story, label, value, styles)


def _append_weapon_section(
    story: list[Any],
    weapon: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
    *,
    title: str,
    source_label: str,
    combat_source_label: str | None = None,
) -> None:
    """Render the same structured signature weapon in character and combat PDFs."""
    status = _string(weapon.get("design_status"))
    fields: dict[str, Any] = {
        "weapon_name": weapon.get("name"),
        "weapon_category": weapon.get("category"),
        "weapon_form": weapon.get("form"),
        "weapon_operation": weapon.get("operation"),
        "weapon_combat_expression": weapon.get("combat_expression"),
        "weapon_special_properties": weapon.get("special_properties"),
        "weapon_character_connection": weapon.get("character_connection"),
        "weapon_limitations": weapon.get("limitations"),
        "weapon_design_status": "正式确认" if status == "CONFIRMED" else "未正式确认",
        "weapon_source": source_label or "人物档案",
    }
    if combat_source_label:
        fields["combat_source"] = combat_source_label
    _append_section(story, title, fields, styles)


def _append_combat_story(
    story: list[Any],
    document: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
    *,
    section_offset: int,
    include_weapon: bool = True,
) -> None:
    if document.get("authoring_draft") is not None:
        _append_authoring_draft_story(story, document, styles, section_offset=section_offset)
        weapon = _mapping(document.get("weapon_design"))
        if include_weapon and weapon:
            _append_weapon_section(
                story,
                weapon,
                styles,
                title=f"{section_offset + 5}. 人物武器设定",
                source_label="当前正式角色 Canon",
                combat_source_label=_string(document.get("source_label")),
            )
        return
    kit = _mapping(document.get("kit"))
    story.append(Paragraph("第二部分 · 战斗技能", styles["ExportHeadingOne"]))
    _append_source_line(story, document, styles)
    story.append(Paragraph(
        f"战斗资料角色名：{_escape(_string(kit.get('display_name')))} · 角色稳定 ID：{_escape(_string(kit.get('character_id')))}",
        styles["ExportBodySmall"],
    ))
    identity = _mapping(kit.get("combat_identity"))
    role_summary = {
        "element": _identity_value("element", identity.get("element")),
        "combat_profession": _identity_value("combat_profession", identity.get("combat_profession")),
        "team_role": _identity_value("team_role", identity.get("team_role")),
        "design_version": kit.get("design_version"),
    }
    _append_section(story, f"{section_offset + 1}. 角色战斗定位", role_summary, styles)
    weapon = _mapping(document.get("weapon_design"))
    weapon_added = include_weapon and bool(weapon)
    if weapon_added:
        _append_weapon_section(
            story,
            weapon,
            styles,
            title=f"{section_offset + 2}. 人物武器设定",
            source_label="当前正式角色 Canon",
            combat_source_label=_string(document.get("source_label")),
        )

    skills = _mapping(kit.get("skills"))
    if any(
        _mapping(skills.get(slot)) and _mapping(skills.get(slot)).get("status") != "NO_SKILL"
        for slot in _SLOT_ORDER
    ):
        story.append(Paragraph(f"{section_offset + 2 + int(weapon_added)}. 技能设计", styles["ExportHeadingTwo"]))
    r_skill = _mapping(skills.get("r"))
    if r_skill.get("status") == "NO_SKILL":
        story.append(Paragraph("R 为可选技能；当前资料未配置 R，因此本文件不生成 R 技能内容。", styles["ExportBodySmall"]))

    for slot in _SLOT_ORDER:
        skill = _mapping(skills.get(slot))
        if not skill or (slot == "r" and skill.get("status") == "NO_SKILL"):
            continue
        if skill.get("status") == "NO_SKILL":
            continue
        name = _string(skill.get("name")) or "待补充"
        label = _SLOT_LABELS.get(slot, "技能")
        story.append(Paragraph(f"{_escape(label)} · {_escape(name)}", styles["ExportHeadingThree"]))
        status = _enum_text(skill.get("status"))
        facts = {
            "技能状态": status,
            "description": skill.get("description"),
            "input_type": skill.get("input_type"),
            "base_level": skill.get("base_level"),
            "cooldown_seconds": skill.get("cooldown_seconds"),
            "charges": skill.get("charges"),
            "conditions": skill.get("conditions"),
            "target": skill.get("target"),
            "effects": skill.get("effects"),
            "resource_rules": skill.get("resource_rules"),
            "state_transitions": skill.get("state_transitions"),
        }
        for key, value in facts.items():
            _append_field(story, key, value, styles)
        modes = _mapping(skill.get("modes"))
        for mode_name, mode_value in modes.items():
            mode = _mapping(mode_value)
            mode_label = _enum_text(mode_name)
            story.append(Paragraph(f"模式：{_escape(mode_label)}", styles["ExportHeadingThree"]))
            for key in ("description", "conditions", "effects", "resource_rules", "state_transitions"):
                _append_field(story, key, mode.get(key), styles)
        _append_skill_growth(story, slot, skill, kit, styles)

    constellations = kit.get("constellations")
    if isinstance(constellations, list) and constellations:
        story.append(Paragraph(f"{section_offset + 3 + int(weapon_added)}. 命座 C1–C6", styles["ExportHeadingTwo"]))
        for item in constellations:
            constellation = _mapping(item)
            constellation_id = _string(constellation.get("id"))
            title = " · ".join(part for part in (constellation_id, _string(constellation.get("name"))) if part)
            if not title:
                continue
            story.append(Paragraph(_escape(title), styles["ExportHeadingThree"]))
            _append_field(story, "effect", constellation.get("effect"), styles)
            _append_field(story, "progression_modifiers", constellation.get("progression_modifiers"), styles)
        _append_field(story, "combat_modifiers", constellation.get("combat_modifiers"), styles)

    authoring = _mapping(kit.get("authoring_design"))
    mechanism_notes = authoring.get("mechanism_notes")
    _append_section(story, f"{section_offset + 4 + int(weapon_added)}. 机制说明", {
        "mechanism_notes": mechanism_notes,
        "mechanism_gap": authoring.get("mechanism_gap"),
        "runtime_validation_status": authoring.get("runtime_validation_status"),
        "team_synergy": kit.get("team_synergy"),
        "resources": kit.get("resources"),
        "states": kit.get("states"),
        "triggers": kit.get("triggers"),
        "timelines": kit.get("timelines"),
    }, styles)
    _append_numeric_snapshot_remainders(story, kit, styles)


def _append_authoring_draft_story(
    story: list[Any],
    document: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
    *,
    section_offset: int,
) -> None:
    record = _mapping(document.get("authoring_draft"))
    draft = _mapping(record.get("draft"))
    story.append(Paragraph("第二部分 · 战斗技能", styles["ExportHeadingOne"]))
    _append_source_line(story, document, styles)
    story.append(Paragraph(
        f"战斗资料角色名：{_escape(_string(draft.get('character_name')))} · 角色稳定 ID：{_escape(_string(document.get('character_id')))}",
        styles["ExportBodySmall"],
    ))

    validation = _mapping(record.get("validation"))
    validation_status = _string(validation.get("status")) or "未校验"
    completeness = "已完成" if record.get("draft_status") == "COMPLETE_DRAFT" else "部分完成"
    story.append(Paragraph(
        _escape(f"创作草稿状态：{completeness}；当前结构审核：{validation_status}。未接受的 AI 提案不属于这份已保存快照。"),
        styles["ExportSource"],
    ))
    _append_section(story, f"{section_offset + 1}. 角色战斗定位与核心玩法", {
        "combat_identity": draft.get("combat_identity"),
        "core_concept": draft.get("core_concept"),
        "mechanism_gap": draft.get("mechanism_gap"),
        "mechanism_notes": draft.get("mechanism_notes"),
    }, styles)

    skills = _mapping(draft.get("skills"))
    if skills:
        story.append(Paragraph(f"{section_offset + 2}. 技能设计", styles["ExportHeadingTwo"]))
    for slot in _SLOT_ORDER:
        skill = _mapping(skills.get(slot))
        if slot == "r" and (draft.get("r_status") == "NO_SKILL" or not skill):
            continue
        if not skill:
            continue
        name = _string(skill.get("name")) or "待补充"
        story.append(Paragraph(
            f"{_escape(_SLOT_LABELS.get(slot, '技能'))} · {_escape(name)}",
            styles["ExportHeadingThree"],
        ))
        _append_field(story, "description", skill.get("description"), styles)
        _append_field(story, "trigger", skill.get("trigger"), styles)
        _append_field(story, "actions", skill.get("actions"), styles)
    if draft.get("r_status") == "NO_SKILL":
        story.append(Paragraph("R 为可选技能；当前草稿明确标记为未配置。", styles["ExportBodySmall"]))

    numeric = _mapping(draft.get("numeric"))
    values = numeric.get("values") if isinstance(numeric.get("values"), list) else []
    constellations = numeric.get("constellations") if isinstance(numeric.get("constellations"), list) else []
    legacy = _mapping(draft.get("stage_c_proposal"))
    if not constellations:
        legacy_constellations = legacy.get("constellations")
        if isinstance(legacy_constellations, list):
            constellations = legacy_constellations
    if constellations:
        story.append(Paragraph(f"{section_offset + 3}. 已保存命座", styles["ExportHeadingTwo"]))
        for item in constellations:
            constellation = _mapping(item)
            title = " · ".join(part for part in (_string(constellation.get("id")), _string(constellation.get("name"))) if part)
            if title:
                story.append(Paragraph(_escape(title), styles["ExportHeadingThree"]))
            _append_field(story, "effect", constellation.get("effect"), styles)
            _append_field(story, "progression_modifiers", constellation.get("progression_modifiers"), styles)

    if not values:
        legacy_values = legacy.get("values")
        if isinstance(legacy_values, list):
            values = legacy_values
        elif isinstance(legacy_values, Mapping):
            values = [dict(_mapping(value), authoring_id=key) for key, value in legacy_values.items()]
    if values:
        story.append(Paragraph(f"{section_offset + 4}. 已保存数值与等级成长", styles["ExportHeadingTwo"]))
        for item in values:
            value = _mapping(item)
            label = _string(value.get("label")) or _parameter_label(_string(value.get("authoring_id")), "")
            unit = _string(value.get("unit"))
            story.append(Paragraph(
                _escape(f"{label}{f'（{unit}）' if unit else ''}"),
                styles["ExportHeadingThree"],
            ))
            level_values = value.get("level_values")
            if isinstance(level_values, list) and level_values:
                rows = [[_table_paragraph("技能等级", styles["TableHeader"]), _table_paragraph("记录值", styles["TableHeader"])]]
                rows.extend([
                    [_table_paragraph(str(index + 1), styles["TableCell"]), _table_paragraph(_number_text(level_value), styles["TableCell"])]
                    for index, level_value in enumerate(level_values)
                ])
                _append_repeat_header_table(story, rows, 2)
            else:
                _append_field(story, "numeric_value", value.get("value"), styles)
                if value.get("level_12") is not None:
                    _append_field(story, "level_12", value.get("level_12"), styles)
                if value.get("level_15") is not None:
                    _append_field(story, "level_15", value.get("level_15"), styles)

    represented_curves = {
        _string(_mapping(item).get("authoring_id"))
        for item in values
        if _string(_mapping(item).get("authoring_id"))
        and isinstance(_mapping(item).get("level_values"), list)
        and _mapping(item).get("level_values")
    }
    growth_curves = _mapping(draft.get("skill_growth_curves"))
    for slot, curves in growth_curves.items():
        if not isinstance(curves, Mapping):
            continue
        for parameter_id, level_values in curves.items():
            if str(parameter_id) in represented_curves:
                continue
            if not isinstance(level_values, list) or not level_values:
                continue
            label = _parameter_label(str(parameter_id), str(slot))
            story.append(Paragraph(_escape(f"成长参数：{label}"), styles["ExportHeadingThree"]))
            rows = [[_table_paragraph("技能等级", styles["TableHeader"]), _table_paragraph("记录值", styles["TableHeader"])]]
            rows.extend([
                [_table_paragraph(str(index + 1), styles["TableCell"]), _table_paragraph(_number_text(level_value), styles["TableCell"])]
                for index, level_value in enumerate(level_values)
            ])
            _append_repeat_header_table(story, rows, 2)


def _append_skill_growth(
    story: list[Any],
    slot: str,
    skill: Mapping[str, Any],
    kit: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
) -> None:
    curves = _mapping(skill.get("level_scaling"))
    numeric_values = _numeric_snapshot_values(kit)
    labels = {
        _string(item.get("authoring_id")): item
        for item in numeric_values
        if _string(item.get("authoring_id"))
    }
    selected_curves = []
    for parameter_id, values in curves.items():
        if not isinstance(values, list) or not values:
            continue
        snapshot = labels.get(_string(parameter_id), {})
        label = _string(snapshot.get("label")) or _parameter_label(_string(parameter_id), slot)
        unit = _string(snapshot.get("unit"))
        selected_curves.append((label, unit, values, _string(parameter_id)))

    if not selected_curves:
        return
    story.append(Paragraph(f"{_escape(_SLOT_LABELS.get(slot, '技能'))}等级成长", styles["ExportHeadingThree"]))
    for index in range(0, len(selected_curves), 2):
        group = selected_curves[index:index + 2]
        title = "、".join(item[0] for item in group)
        story.append(Paragraph(f"数值表：{_escape(title)}", styles["ExportBodySmall"]))
        headings = ["技能等级"] + [f"{item[0]}{f'（{item[1]}）' if item[1] else ''}" for item in group]
        max_levels = max(len(item[2]) for item in group)
        rows: list[list[Any]] = [[_table_paragraph(item, styles["TableHeader"]) for item in headings]]
        for level_index in range(max_levels):
            row: list[Any] = [_table_paragraph(str(level_index + 1), styles["TableCell"])]
            for _label, _unit, values, _parameter_id in group:
                value = values[level_index] if level_index < len(values) else ""
                row.append(_table_paragraph(_number_text(value), styles["TableCell"]))
            rows.append(row)
        _append_repeat_header_table(story, rows, len(group) + 1)


def _append_numeric_snapshot_remainders(
    story: list[Any],
    kit: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
) -> None:
    skills = _mapping(kit.get("skills"))
    represented_ids = {
        str(parameter_id)
        for skill in skills.values()
        for parameter_id in _mapping(_mapping(skill).get("level_scaling"))
    }
    remaining = [
        item for item in _numeric_snapshot_values(kit)
        if _string(item.get("authoring_id")) not in represented_ids
    ]
    if not remaining:
        return
    story.append(Paragraph("附录 · 其他已保存数值", styles["ExportHeadingTwo"]))
    for value in remaining:
        label = _string(value.get("label")) or _parameter_label(_string(value.get("authoring_id")), "")
        unit = _string(value.get("unit"))
        story.append(Paragraph(
            _escape(f"{label}{f'（{unit}）' if unit else ''}"),
            styles["ExportHeadingThree"],
        ))
        levels = value.get("level_values")
        if isinstance(levels, list) and levels:
            rows = [[_table_paragraph("技能等级", styles["TableHeader"]), _table_paragraph("记录值", styles["TableHeader"])]]
            rows.extend([
                [_table_paragraph(str(index + 1), styles["TableCell"]), _table_paragraph(_number_text(item), styles["TableCell"])]
                for index, item in enumerate(levels)
            ])
            _append_repeat_header_table(story, rows, 2)
        else:
            _append_field(story, "numeric_value", value.get("value"), styles)
            _append_field(story, "level_12", value.get("level_12"), styles)
            _append_field(story, "level_15", value.get("level_15"), styles)


def _append_repeat_header_table(story: list[Any], rows: list[list[Any]], columns: int) -> None:
    usable_width = A4[0] - 34 * mm
    first_width = 22 * mm
    remaining = usable_width - first_width
    widths = [first_width] + [remaining / (columns - 1)] * (columns - 1)
    table = LongTable(rows, colWidths=widths, repeatRows=1, splitByRow=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#375647")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#ccd7d0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8f6")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
    ]))
    story.extend([table, Spacer(1, 3 * mm)])


def _append_section(
    story: list[Any],
    title: str,
    fields: Mapping[str, Any],
    styles: Mapping[str, ParagraphStyle],
) -> None:
    nonempty = [(key, value) for key, value in fields.items() if _has_content(value)]
    if not nonempty:
        return
    story.append(Paragraph(_escape(title), styles["ExportHeadingTwo"]))
    for key, value in nonempty:
        _append_field(story, key, value, styles)


def _append_field(
    story: list[Any],
    key: str,
    value: Any,
    styles: Mapping[str, ParagraphStyle],
    *,
    depth: int = 0,
) -> None:
    if not _has_content(value):
        return
    label = _FIELD_LABELS.get(key, _friendly_key(key))
    if isinstance(value, str):
        display_value = _enum_text(value) if value.casefold() in _ENUM_LABELS else value
        story.extend(_text_paragraphs(display_value, styles["ExportBody"], label=label))
        return
    if isinstance(value, Mapping):
        if len(value) == 1:
            nested_key, nested_value = next(iter(value.items()))
            if nested_key == key and not isinstance(nested_value, (Mapping, list)):
                story.extend(_text_paragraphs(
                    _friendly_scalar(nested_value),
                    styles["ExportBody"],
                    label=label,
                ))
                return
        if depth >= 2:
            story.extend(_text_paragraphs(_friendly_mapping_summary(value), styles["ExportBody"], label=label))
            return
        story.append(Paragraph(_escape(label), styles["ExportHeadingThree"]))
        for nested_key, nested_value in value.items():
            if nested_key in _INTERNAL_KEYS:
                continue
            _append_field(story, str(nested_key), nested_value, styles, depth=depth + 1)
        return
    if isinstance(value, list):
        if all(isinstance(item, Mapping) for item in value):
            for item in value:
                parts = [
                    f"{_FIELD_LABELS.get(str(item_key), _friendly_key(str(item_key)))}：{_friendly_mapping_summary(item_value) if isinstance(item_value, (Mapping, list)) else _friendly_scalar(item_value)}"
                    for item_key, item_value in item.items()
                    if item_key not in _INTERNAL_KEYS and _has_content(item_value)
                ]
                if parts:
                    story.extend(_text_paragraphs("；".join(parts), styles["ExportBody"], label=label))
            return
        items = [item for item in value if _has_content(item)]
        if not items:
            return
        bullets = []
        for item in items:
            text = _friendly_scalar(item) if not isinstance(item, (Mapping, list)) else _friendly_mapping_summary(item)
            bullets.append(ListItem(Paragraph(_escape(text), styles["ExportBody"]), leftIndent=4 * mm))
        story.append(Paragraph(_escape(label), styles["ExportHeadingThree"]))
        story.append(ListFlowable(bullets, bulletType="bullet", start="circle", leftIndent=5 * mm, bulletFontName=_FONT_NAME, bulletFontSize=5))
        story.append(Spacer(1, 1 * mm))
        return
    story.extend(_text_paragraphs(_friendly_scalar(value), styles["ExportBody"], label=label))


def _text_paragraphs(value: str, style: ParagraphStyle, *, label: str | None = None) -> list[Any]:
    parts = re.split(r"\n\s*\n", value.strip()) if value.strip() else []
    flowables: list[Any] = []
    if label:
        flowables.append(Paragraph(_escape(label), style))
    for part in parts:
        escaped = _escape(part).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>")
        if escaped:
            flowables.append(Paragraph(escaped, style))
    return flowables


def _append_source_line(story: list[Any], document: Mapping[str, Any], styles: Mapping[str, ParagraphStyle]) -> None:
    label = _string(document.get("source_label")) or "来源状态未提供"
    fingerprint = _string(document.get("source_fingerprint"))
    revision = document.get("revision")
    parts = [f"资料来源：{label}"]
    if revision is not None:
        parts.append(f"修订：{revision}")
    if fingerprint:
        parts.append(f"来源版本：{fingerprint[:12]}")
    story.append(Paragraph(_escape("　·　".join(parts)), styles["ExportSource"]))


def _numeric_snapshot_values(kit: Mapping[str, Any]) -> list[dict[str, Any]]:
    authoring = _mapping(kit.get("authoring_design"))
    snapshot = _mapping(authoring.get("authoring_snapshot"))
    numeric = _mapping(snapshot.get("numeric"))
    values = numeric.get("values")
    return [dict(item) for item in values if isinstance(item, Mapping)] if isinstance(values, list) else []


def _parameter_label(parameter_id: str, slot: str) -> str:
    tokens = parameter_id.casefold().replace("-", "_").split("_")
    labels: list[str] = []
    for token in tokens:
        label = _SKILL_PARAMETER_LABELS.get(token)
        if label and label not in labels:
            labels.append(label)
    if labels:
        return " · ".join(labels)
    return f"{_SLOT_LABELS.get(slot, '技能')}数值参数"


def _append_running_page(canvas: Any, document: Any) -> None:
    canvas.saveState()
    width, height = document.pagesize
    canvas.setStrokeColor(colors.HexColor("#dce5df"))
    canvas.setLineWidth(0.5)
    canvas.line(document.leftMargin, height - 13 * mm, width - document.rightMargin, height - 13 * mm)
    canvas.setFont(_FONT_NAME, 8)
    canvas.setFillColor(colors.HexColor("#5e6e66"))
    canvas.drawString(document.leftMargin, height - 10 * mm, "GAME AI STUDIO  /  角色设计资料")
    canvas.drawRightString(width - document.rightMargin, 10 * mm, f"第 {canvas.getPageNumber()} 页")
    canvas.restoreState()


def _draw_cover_page(canvas: Any, document: Any) -> None:
    canvas.saveState()
    width, height = document.pagesize
    canvas.setFillColor(colors.HexColor("#f1f6f2"))
    canvas.rect(0, 0, width, height, fill=1, stroke=0)
    canvas.setFillColor(colors.HexColor("#77a58c"))
    canvas.rect(0, 0, 8 * mm, height, fill=1, stroke=0)
    canvas.restoreState()


def _friendly_mapping_summary(value: Any) -> str:
    if isinstance(value, Mapping):
        pairs = [
            f"{_FIELD_LABELS.get(str(key), _friendly_key(str(key)))}：{_friendly_scalar(item)}"
            for key, item in value.items()
            if key not in _INTERNAL_KEYS and _has_content(item)
        ]
        return "；".join(pairs)
    if isinstance(value, list):
        return "；".join(_friendly_mapping_summary(item) for item in value if _has_content(item))
    return _friendly_scalar(value)


def _friendly_key(key: str) -> str:
    if key in _FIELD_LABELS:
        return _FIELD_LABELS[key]
    return "补充设定"


def _identity_value(field: str, value: Any) -> str:
    value_text = _string(value)
    return _IDENTITY_LABELS.get(field, {}).get(value_text, value_text)


def _enum_text(value: Any) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    text = _string(value)
    return _ENUM_LABELS.get(text.casefold(), text)


def _friendly_scalar(value: Any) -> str:
    if value is None:
        return "未设定"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (str, int, float)):
        return _enum_text(value) if isinstance(value, str) else _number_text(value)
    return "未设定"


def _number_text(value: Any) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (int, str)):
        return str(value)
    return ""


def _table_paragraph(value: str, style: ParagraphStyle) -> Paragraph:
    text = _escape(value).replace("\n", "<br/>")
    return Paragraph(text, style)


def _has_content(value: Any) -> bool:
    if value is None or value == "":
        return False
    if isinstance(value, (Mapping, list, tuple)):
        return len(value) > 0
    return True


def _character_profile(detail: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not detail:
        return None
    sections = _mapping(detail.get("sections"))
    character = _mapping(sections.get("character"))
    profile = _mapping(character.get("profile"))
    return profile or None


def _apply_profile_patch(profile: dict[str, Any], changes: Mapping[str, Any]) -> None:
    for path, value in changes.items():
        if path == "weapon_design" and isinstance(value, Mapping):
            profile[path] = {
                **copy.deepcopy(dict(value)),
                "design_status": "UNREVIEWED",
            }
            continue
        keys = str(path).split(".")
        current: Any = profile
        for key in keys[:-1]:
            if not isinstance(current, dict) or key not in current or not isinstance(current[key], dict):
                raise _export_error(
                    "PDF_CHARACTER_DRAFT_INVALID",
                    "人物草稿字段无法映射到当前档案结构。",
                    409,
                )
            current = current[key]
        if not isinstance(current, dict) or keys[-1] not in current:
            raise _export_error(
                "PDF_CHARACTER_DRAFT_INVALID",
                "人物草稿字段无法映射到当前档案结构。",
                409,
            )
        if path == "weapon_design" and isinstance(value, Mapping):
            current[keys[-1]] = {
                **copy.deepcopy(dict(value)),
                "design_status": "UNREVIEWED",
            }
        else:
            current[keys[-1]] = copy.deepcopy(value)


def _to_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        result = dump(mode="json")
        return dict(result) if isinstance(result, Mapping) else {}
    return {}


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _escape(value: str) -> str:
    return html.escape(value, quote=False)


def _make_filename(name: str, kind: str, source_labels: list[str]) -> str:
    source_tag = "_".join(
        "Canon" if "正式 Canon" in label else re.search(r"修订\s*(\d+)", label).group(1) + "草稿" if re.search(r"修订\s*(\d+)", label) else "草稿"
        for label in source_labels
        if label
    )
    raw = "_".join(part for part in (name, kind, source_tag) if part)
    safe = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", raw).strip(" ._")
    safe = re.sub(r"\s+", "_", safe)
    return f"{safe or '角色设计文档'}.pdf"


def _export_error(
    code: str,
    message: str,
    status_code: int,
    *,
    details: dict[str, Any] | None = None,
) -> WebApplicationError:
    return WebApplicationError(
        code,
        message,
        status_code=status_code,
        stage="pdf_export",
        retryable=False,
        details=details or {},
    )


__all__ = ["PDFArtifact", "PDFExportApplication", "render_design_pdf"]
