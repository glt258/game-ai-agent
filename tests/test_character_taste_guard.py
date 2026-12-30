"""Regression suite for UrbanTasteGuard v3.1 anti-slop character generation algorithm."""

from __future__ import annotations

import json

import pytest

from agents import CharacterDesignRequest, ModelTurn, ScriptedAgentModel
from agents.evaluation.context import EvaluationSubject
from agents.evaluation.models import EvaluationOutcome
from agents.evaluation.runner import EvaluationRunner
from character_intelligence.character_draft import CharacterDraft
from character_intelligence.context import assemble_character_planning_context_v2
from character_intelligence.intent import CharacterDesignIntent
from character_intelligence.naming_design import naming_candidate_diagnostics
from character_intelligence.planner import (
    CharacterDesignPlan,
    build_concept_search_prompt,
    build_concept_selector_prompt,
    run_concept_search_v2,
)
from character_intelligence.planner.naming_proposal_v2 import (
    NAMING_PROPOSAL_V2_VERSION,
    validate_naming_proposal_v2,
)
from character_intelligence.taste_guard import (
    ORIGIN_CONVERGENCE_RULE,
    TASTE_GUARD_VERSION,
    UrbanTasteGuardValidator,
    evaluate_character_draft_taste,
    evaluate_character_name_taste,
    evaluate_concept_seed_set_taste,
    evaluate_concept_seed_taste,
    evaluate_in_world_meta_game_text,
)
from combat_semantics import CombatRoleProfile


def _seed_dict(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "concept_id": "concept_1",
        "one_line_identity": "在中央湾穿香槟黑金高定短礼服、尾尖系金铃铛的项目游说官。",
        "dramatic_axis": "在千万级城市资产博弈与唯一标为非卖品的羁绊之间押注。",
        "character_contradiction": "宏观商业判断极其毒辣，却会在兴头上心算少写一个零后炸毛求救。",
        "player_hook": "掏出镶金小账本把主角名字标成非卖品，算错账时拽住主角袖子小声求救场。",
        "relationship_axis": "与冷静控风险的保险复核同事形成油门与刹车般的拉扯。",
        "gameplay_fantasy": "轻拍黑金珠宝匣放出戴礼帽的白金小金兽弹射吞吐冲击，最终引爆金箔礼花。",
        "bias_rule": "亲手标过价的物件在他开口报价期间更难被人改动价格。",
        "visual_anchor": "象牙白与漆黑不对称高定短礼服、绯红漆跟短靴、尾尖鎏金蝴蝶结铃铛。",
        "differentiation_basis": ["以高定甜辣大小姐×伴生金兽打破写实职场同质化。"],
        "major_risk": "若过度强调算账数字会削弱陪伴感。",
    }
    base.update(overrides)
    return base


def test_detects_literal_prop_collapse_across_tacky_urban_archetypes() -> None:
    samples = [
        (
            "auction_gavel",
            {
                "name": "许禾",
                "occupation": "商业街区地产评估与拍卖师",
                "weapon_design": {"name": "落槌", "form": "重型黄铜黑曜石拍卖槌"},
            },
        ),
        (
            "director_clapperboard",
            {
                "name": "小满",
                "occupation": "云岭传媒街头快闪策展人与片场导演",
                "weapon_design": {"name": "场记板", "form": "巨型工业片场场记板"},
            },
        ),
        (
            "tester_box",
            {
                "name": "苏打",
                "occupation": "装备极限测评博主与质检员",
                "weapon_design": {"name": "满载测试箱", "form": "重型防爆测试箱"},
            },
        ),
        (
            "art_student_tape",
            {
                "name": "旧版示例",
                "occupation": "校内美术社学生",
                "ability_concept": "拿透明胶带在地面贴出边界分区",
            },
        ),
    ]

    for label, sample in samples:
        report = evaluate_character_draft_taste(sample)
        assert "SLOP.LITERAL_PROP_COLLAPSE" in report.triggered_rules, label
        assert report.status == "RESAMPLE_RECOMMENDED", label


def test_detects_internet_buzzwords_formulaic_contrast_and_slogan_combat() -> None:
    tacky_seed = _seed_dict(
        concept_id="tacky_1",
        one_line_identity="表面精明冷血的网红街打卡策展人，实际是个爱摸鱼的社恐。",
        character_contradiction="嘴上说着一星差评，心里却偷偷给老店种草。",
        gameplay_fantasy="挥舞巨板大喊 Action！NG！最后一声一槌成交！引爆热搜沸点。",
        visual_anchor="穿普通工装的网红测评博主。",
        player_hook="表面高冷神秘，实际反差萌爆棚。",
    )
    report = evaluate_concept_seed_taste(tacky_seed)

    assert report.version == TASTE_GUARD_VERSION
    assert report.status == "RESAMPLE_RECOMMENDED"
    assert "SLOP.INTERNET_BUZZWORD_DRIFT" in report.triggered_rules
    assert "SLOP.FORMULAIC_CONTRAST_TEMPLATE" in report.triggered_rules
    assert "SLOP.SLOGAN_COMBAT_PACKAGING" in report.triggered_rules


def test_detects_mundane_realism_trap_and_adjective_stacking() -> None:
    mundane_draft = {
        "draft_id": "draft_mundane_001",
        "name": "陈某",
        "occupation": "写字楼行政白领",
        "design_pitch": "冷静、优雅、可靠、温柔、细心、果断的职场文员。",
        "background": "每天通勤打卡机考勤、写周报和会议纪要、处理房租合租与报销流程表。",
        "story_hook": "加班时发现一份签合同流程异常。",
    }
    report = evaluate_character_draft_taste(mundane_draft)

    assert "SLOP.MUNDANE_REALISM_TRAP" in report.triggered_rules
    assert "SLOP.ADJECTIVE_STACKING_NO_SCENE" in report.triggered_rules
    assert report.status == "RESAMPLE_RECOMMENDED"


def test_meta_game_terminology_is_blocked_but_hospitality_front_desk_is_allowed() -> None:
    fields = {
        "background": "此后她成了 A 级前台主C，拥有五星限定UP卡池身份。",
        "story_hook": "她的 main_dps 倍率和圣遗物毕业面板成了组织晋升依据。",
        "relationship_ideas": ["队友把她叫作 sub_dps 后台挂件。"],
    }
    findings = evaluate_in_world_meta_game_text(fields)
    assert {item.field_path for item in findings} == set(fields)
    assert all(item.rule_id == "SLOP.META_GAME_TERMINOLOGY_LEAK" for item in findings)
    assert all(item.severity == "RESAMPLE_RECOMMENDED" for item in findings)
    assert any("A 级" in item.matched_terms for item in findings if item.field_path == "background")

    hospitality = evaluate_character_draft_taste({
        "draft_id": "draft_hospitality_front_desk",
        "name": "林澄",
            "occupation": "五星级酒店前台接待",
        "social_role": "负责大厅登记与住客引导",
        "background": "她过去常在前台登记夜间到店旅客。",
        "story_hook": "一位旧住客回来寻找遗失的行李。",
    })
    assert "SLOP.META_GAME_TERMINOLOGY_LEAK" not in hospitality.triggered_rules

    runner = EvaluationRunner(validators=(UrbanTasteGuardValidator(),))
    result = runner.run(
        EvaluationSubject(
            request=CharacterDesignRequest(brief="设计一个角色"),
            generation_result=None,
            draft=CharacterDraft.from_mapping({
                "draft_id": "draft_meta_leak",
                "status": "draft",
                "name": "林澄",
                "canonical_character_id": None,
                "legal_age_status": "adult",
                "gender": None,
                "faction_id": None,
                "occupation": "A 级前台主C",
                "social_role": "都市行动者",
                "combat_role_profile": {"primary_role": "sub_dps", "secondary_roles": []},
                "design_pitch": "守住行动中的撤离窗口。",
                "personality": [],
                "background": "此后她成了 A 级前台。",
                "story_hook": "",
                "relationships": [],
                "ability_concept": "",
                "knowledge_scope": "",
                "canon_basis": [],
                "new_design_elements": [],
                "open_questions": [],
                "constraint_notes": [],
                "story_link": None,
                "proposed_new_content": [],
            }),
        )
    )
    finding = next(item for item in result.findings if item.code == "SLOP.META_GAME_TERMINOLOGY_LEAK")
    assert finding.blocking is True
    assert finding.severity == "error"
    assert result.outcome is EvaluationOutcome.FAIL


def test_name_taste_detects_sitcom_collisions_and_word_root_splicing() -> None:
    penny_findings = evaluate_character_name_taste("佩妮 / Penny")
    assert [item.rule_id for item in penny_findings] == ["SLOP.POP_CULTURE_NAME_COLLISION"]

    sheldon_findings = evaluate_character_name_taste("Sheldon")
    assert [item.rule_id for item in sheldon_findings] == ["SLOP.POP_CULTURE_NAME_COLLISION"]

    spliced_faction = evaluate_character_name_taste("白云", faction_hint="云岭传媒")
    assert [item.rule_id for item in spliced_faction] == ["SLOP.WORD_ROOT_SPLICING_NAME"]

    spliced_trait = evaluate_character_name_taste("闻野", context_text="野性狂野的自由女浪人")
    assert [item.rule_id for item in spliced_trait] == ["SLOP.WORD_ROOT_SPLICING_NAME"]

    spliced_roots = evaluate_character_name_taste("影煞")
    assert [item.rule_id for item in spliced_roots] == ["SLOP.WORD_ROOT_SPLICING_NAME"]

    # Clean names produce zero warnings
    assert evaluate_character_name_taste("莱娜 / Laina", faction_hint="晨川集团") == ()
    assert evaluate_character_name_taste("若岚 / Rolan", faction_hint="远星事务所") == ()
    assert evaluate_character_name_taste("艾芮 / Airi", faction_hint="远星事务所") == ()
    assert evaluate_character_name_taste("米洛 / Milo", faction_hint="远星事务所") == ()


def test_naming_proposal_v2_and_diagnostics_emit_nonblocking_taste_warnings() -> None:
    proposal = {
        "proposal_version": NAMING_PROPOSAL_V2_VERSION,
        "candidates": [
            {
                "name": "Penny",
                "identity_kind": "PERSONAL_NAME",
                "identity_rationale": "A short name used in commercial circles.",
                "form": "外语常见名：简短昵称",
                "tradeoffs": "Risk of pop-culture sitcom association.",
            },
            {
                "name": "莱娜",
                "identity_kind": "PERSONAL_NAME",
                "identity_rationale": "来自商业谈判收尾口头禅与甜品偏好的公开称呼。",
                "form": "外语双关音译：轻快双字",
                "tradeoffs": "偏精致甜辣风格。",
            },
            {
                "name": "Thalen",
                "identity_kind": "PERSONAL_NAME",
                "identity_rationale": "An established local display name.",
                "form": "原创音节：清脆双音节",
                "tradeoffs": "Slightly cool in tone.",
            },
        ],
        "selected_candidate_index": 2,
        "selection_rationale": "莱娜辨识度高且无美剧串台风险。",
        "rejected_candidates": [{"candidate_index": 1, "reason": "易联想到《生活大爆炸》。"}],
    }
    validated = validate_naming_proposal_v2(
        proposal,
        user_texts=(),
        canon_names=(),
        reference_names=(),
    )
    assert validated.hard_validation == "PASS"
    obs_by_dim = {item.dimension: item for item in validated.quality_observations}
    assert obs_by_dim["urban_taste_naming"].status == "DESIGN_WARNING"
    assert "SLOP.POP_CULTURE_NAME_COLLISION" in obs_by_dim["urban_taste_naming"].observation

    diag_items = naming_candidate_diagnostics("Penny")
    assert any(
        item["severity"] == "DESIGN_WARNING"
        and item["rule_code"] == "SLOP.POP_CULTURE_NAME_COLLISION"
        for item in diag_items
    )


def test_surname_dropped_candidate_is_a_nonblocking_variant() -> None:
    from character_intelligence.naming_design import _one_character_or_affix_variant

    assert _one_character_or_affix_variant("林小满", "小满")
    assert not _one_character_or_affix_variant("林小满", "小林")


def test_naming_shape_warnings_are_advisory_and_do_not_flag_plain_names() -> None:
    for name in ("苏晚棠 / Wantang Su", "祁蔚 / Wei Qi", "闵知微 / Zhiwei Min"):
        findings = evaluate_character_name_taste(name)
        assert any(item.rule_id == "SLOP.MECHANICAL_ROMANIZATION" for item in findings)
        assert all(item.severity == "DESIGN_WARNING" for item in findings)
        report = evaluate_character_draft_taste({"name": name})
        assert "SLOP.MECHANICAL_ROMANIZATION" in report.triggered_rules
    for name in ("Milo", "Vesper", "Elena Vance", "Penny", "张伟"):
        rules = {item.rule_id for item in evaluate_character_name_taste(name)}
        assert "SLOP.MECHANICAL_ROMANIZATION" not in rules
        assert "SLOP.ROMANCE_NAME_IMAGERY" not in rules


def test_concept_name_is_an_advisory_warning() -> None:
    report = evaluate_concept_seed_taste({"concept_id": "example", "one_line_identity": "苏晚棠 / Wantang Su，行动者"})
    assert any(item.rule_id == "SLOP.PREMATURE_CONCEPT_NAME" and item.severity == "DESIGN_WARNING" for item in report.findings)


def test_blocks_internal_entity_id_leak_and_catches_ai_cliche_without_false_positives() -> None:
    from character_intelligence.taste_guard import evaluate_in_world_meta_game_text

    leaks = evaluate_in_world_meta_game_text({
        "occupation": "稳定干预队现场干预手（faction_008 编内）",
        "social_role": "division_022 协调员",
    })
    assert [item.field_path for item in leaks] == ["occupation", "social_role"]
    assert all(item.rule_id == "SLOP.META_GAME_TERMINOLOGY_LEAK" for item in leaks)

    cliche_seed = _seed_dict(
        concept_id="seed_cliche",
        one_line_identity="稳定干预队干预手，说话慢，出手却极狠。",
        character_contradiction="擅长在混乱里恢复秩序，却在自己的生活里长期容忍一间永远没收拾完的出租屋。",
        player_hook="玩家会想要的是一个把前线打成节奏掌控者的角色。",
    )
    seed_report = evaluate_concept_seed_taste(cliche_seed)
    assert "SLOP.FORMULAIC_CONTRAST_TEMPLATE" in seed_report.triggered_rules
    assert "SLOP.AI_PITCH_CLICHE" in seed_report.triggered_rules

    cliche_draft = evaluate_character_draft_taste({
        "name": "柯岚",
        "occupation": "快速反应队现场突击手",
        "design_pitch": "说话慢，出手却极狠。",
        "weapon_design": {"name": "反冲双踏靴·蹬铃"},
    })
    assert "SLOP.FORMULAIC_CONTRAST_TEMPLATE" in cliche_draft.triggered_rules
    assert "SLOP.AI_PITCH_CLICHE" in cliche_draft.triggered_rules

    for draft in _synthetic_playables():
        assert evaluate_character_draft_taste(draft).status == "CLEAR"


def test_detects_engineering_survey_instrument_props_and_compacts_planning_payload() -> None:
    instrument_seed = _seed_dict(
        concept_id="seed_survey",
        one_line_identity="强袭处置队破拆主攻手",
        visual_anchor="嵌着压电晶片的无指手套配悬浮测振浮标。",
        gameplay_fantasy="敲三下承重墙用测振浮标震碎对手。",
    )
    report = evaluate_concept_seed_taste(instrument_seed)
    assert report.status == "RESAMPLE_RECOMMENDED"
    assert "SLOP.LITERAL_PROP_COLLAPSE" in report.triggered_rules

    profile = CombatRoleProfile(primary_role="main_dps")
    plan = CharacterDesignPlan.from_intent(
        CharacterDesignIntent(raw_request="设计强袭处置队成年女性主C", combat_role_profile=profile)
    )
    context = assemble_character_planning_context_v2(
        plan,
        request={"request_id": "compact_payload_check", "combat_role_profile": profile.to_dict()},
        canon_records={
            "faction_008": {"id": "faction_008", "name": "示例应急局", "importance": {"tier": "high", "priority_rank": 1}},
            "char_001": {"id": "char_001", "name": {"display_name": "莱娜"}, "basic_profile": {"occupation": "顾问"}},
        },
        project_roster_records=({"id": "char_001", "name": {"display_name": "莱娜"}, "personality": {"surface_traits": ["1", "2", "3", "4", "5", "6", "7"]}},),
        relationships=({"relation_id": "rel_1", "source_entity_id": "char_001", "target_entity_id": "faction_008", "relation_type": "member_of", "description": "所属"},),
        combat_role_profiles={},
    )
    sp = build_concept_search_prompt(context)
    pc = sp.authoring_payload["planning_context"]
    assert "characters" not in pc["project_roster_evidence"]
    assert "authoritative_canon" not in pc
    assert "canon" not in pc["relationship_context"]
    assert sp.shared_system_prefix is not None
    static_context = json.loads(
        sp.shared_system_prefix.removeprefix("STATIC_PROJECT_CONTEXT_JSON:\n").split("\n\n", 1)[0]
    )
    assert "signatures" not in static_context["project_roster_evidence"]
    roster_item = static_context["project_roster_evidence"]["characters"][0]
    assert {"character_id", "name", "identity_anchor"} <= set(roster_item)
    assert set(roster_item) <= {
        "character_id",
        "name",
        "identity_anchor",
        "contrast",
        "visual",
        "signature_medium",
        "presence",
        "naming",
    }
    assert "lived_scenes" not in roster_item
    assert "private_interest" not in roster_item
    assert "relationship_moment" not in roster_item




def test_naming_rule_summary_does_not_copy_private_examples() -> None:
    from character_intelligence.context.assembler import summarize_naming_rules

    private_example = "PRIVATE_EXAMPLE_MARKER"
    allowed_methods = (
        "natural_naming",
        "family_background",
        "classical_reference",
        "literary_reference",
        "mythological_reference",
        "film_reference",
        "theater_reference",
        "music_reference",
        "visual_art_reference",
        "historical_reference",
        "religious_or_folklore_reference",
        "professional_metaphor",
        "scientific_term",
        "foreign_language_wordplay",
        "phonetic_reference",
        "transliteration",
        "translation",
        "sound_design",
        "stage_identity",
        "online_identity",
        "nickname_evolution",
    )
    rules = {
        "principle": private_example,
        "naming_strategy": {
            "allowed": [private_example, *allowed_methods],
            "references_optional": True,
            "no_forced_allusion": True,
        },
        "identity_rules": {
            "aliases": {"must_have_social_origin": True},
            "codename": {"must_have_social_origin": True, "required": False},
            "stage_name": {"must_have_origin_and_current_use": True},
            "online_handle": {"must_have_origin_and_current_use": True},
            "legal_name": {"required": False},
        },
        "allowed_codename_origins": [
            "professional_alias",
            "stage_identity",
            "online_identity",
            "team_or_band_name",
            "creator_signature",
            "competition_nickname",
            "project_call_sign",
            "industry_name",
            "work_alias",
        ],
        "reference_rules": {
            "direct_famous_myth_name_as_ordinary_surname": "synthetic policy text",
            "direct_song_title_as_name": "synthetic policy text",
            "must_not_copy": [private_example],
        },
        "background_rules": {
            "name_language_does_not_determine_nationality": True,
            "international_background_allowed": True,
            "local_born_non_chinese_name_allowed": True,
            "localized_identity_may_be_primary_display_name": True,
            "non_chinese_name_does_not_require_foreigner_exposition": True,
        },
        "first_seven_roster": {
            "enforce_nationality_quota": False,
            "international_background_allowed": True,
            "public_alias_identity_recommended": True,
            "minimum_distinct_strategies": 3,
        },
        "forbidden_defaults": {"rule": private_example, "values": [private_example]},
        "review": {
            "required_checks": [
                "searchability",
                "pronounceability",
                "distinctiveness",
                "ui_length",
                "nickname_potential",
                "character_fit",
                "social_origin",
                "spoiler_safety",
                private_example,
            ]
        },
    }
    summary = summarize_naming_rules(rules)
    rendered = " ".join(summary)
    assert all(
        label in rendered
        for label in (
            "日常姓名",
            "家庭与成长背景",
            "古典文化",
            "文学",
            "神话",
            "影视",
            "戏剧",
            "音乐",
            "视觉艺术",
            "历史",
            "宗教与民俗",
            "职业隐喻",
            "科学术语",
            "外语词源与双关",
            "音韵参照",
            "音译",
            "意译",
            "纯音韵创作",
            "艺名",
            "网络身份名",
            "口语昵称演化",
        )
    )
    assert all(
        label in rendered
        for label in (
            "职业圈",
            "演出",
            "网络社群",
            "团队",
            "创作署名",
            "竞赛",
            "项目呼号",
            "行业圈层",
            "工作关系",
        )
    )
    assert "艺名或网络称呼应有当前使用场景与来历" in rendered
    assert "不要直接搬用歌曲标题" in rendered
    assert "Do not infer nationality" in rendered
    assert "检索辨识度" in rendered
    assert "昵称延展性" in rendered
    assert "不设置国籍或姓名语言配额" in rendered
    assert private_example not in rendered
    assert "natural_naming" not in rendered
    assert summarize_naming_rules({"naming_strategy": {"allowed": list(reversed(allowed_methods))}}) == summarize_naming_rules({"naming_strategy": {"allowed": list(allowed_methods)}})
    assert summarize_naming_rules(None)
    assert "Do not infer nationality" not in " ".join(summarize_naming_rules({"background_rules": {"name_language_does_not_determine_nationality": False}, "review": {"required_checks": ["review"]}}))


def test_pinyin_inventory_and_explicit_chinese_concept_name() -> None:
    from character_intelligence.taste_guard import _pinyin_syllable_counts

    assert 1 in _pinyin_syllable_counts("wei")
    assert not _pinyin_syllable_counts("biong")
    report = evaluate_concept_seed_taste({"concept_id": "example", "one_line_identity": "姓名：林小满，街区观察者"})
    assert any(item.rule_id == "SLOP.PREMATURE_CONCEPT_NAME" and item.severity == "DESIGN_WARNING" for item in report.findings)


def test_missing_naming_rule_resource_uses_public_fallback(monkeypatch, tmp_path) -> None:
    from character_intelligence.context.assembler import summarize_naming_rules
    from web.services import character_generation_v2_production as production

    monkeypatch.setattr(production, "data_resource", lambda *_: tmp_path / "missing.yaml")
    assert production._load_naming_rules() is None
    assert summarize_naming_rules(production._load_naming_rules())


def test_concept_search_and_selector_wire_anti_slop_guidance_and_diagnostics() -> None:
    profile = CombatRoleProfile(primary_role="support", secondary_roles=("control",))
    plan = CharacterDesignPlan.from_intent(
        CharacterDesignIntent(
            raw_request="设计一个成年 S 级都市主 C",
            combat_role_profile=profile,
        )
    )
    context = assemble_character_planning_context_v2(
        plan,
        request={
            "request_id": "taste_guard_concept_001",
            "hard_constraints": ["legal_age_status=adult"],
            "soft_preferences": ["高定反差"],
            "desired_connections": [],
            "combat_role_profile": profile.to_dict(),
        },
        canon_records={},
        project_roster_records=(),
        combat_role_profiles={},
    )
    search_prompt = build_concept_search_prompt(context)
    assert "anti_slop_guidance" in search_prompt.authoring_payload
    assert "four-axis orthogonal synthesis" in search_prompt.system_contract
    guidance = search_prompt.authoring_payload["anti_slop_guidance"]
    assert "人物的不同侧面可以各有来源" in guidance["causal_consistency"]
    assert "disallowed_slop_patterns" not in guidance
    assert "SLOP." not in json.dumps(guidance)


    good_seed = _seed_dict(concept_id="concept_1")
    tacky_seed = _seed_dict(
        concept_id="concept_2",
        one_line_identity="表面精明的网红街拍卖师，实际爱打卡种草。",
        dramatic_axis="在热搜与房租间挣扎。",
        character_contradiction="表面冷血，实际心软。",
        player_hook="大喊一槌成交！的网红拍卖师。",
        relationship_axis="和商户斗智斗勇。",
        gameplay_fantasy="挥舞拍卖槌大喊一槌成交！砸怪。",
        bias_rule="落槌后，最后一个出价者的回声会重复一次。",
        visual_anchor="拎着巨型黄铜拍卖槌的职业套装。",
    )
    third_seed = _seed_dict(
        concept_id="concept_3",
        one_line_identity="平时两手空空的事务所笨蛋活宝，入战单手从影子拔出白昼巨镰。",
        dramatic_axis="在寻找亲人与守护事务所新家之间横冲直撞。",
        character_contradiction="日常迷路算错数却对危险有野兽般的直觉。",
        player_hook="自信拍胸脯带错路却在危机瞬间挡在主角身前抽影出镰。",
        relationship_axis="常被同伴起哄又靠沉默搭档收拾烂摊子。",
        gameplay_fantasy="从脚下影子里拎出极简黑银长镰大开大合横扫收割。",
        bias_rule="背对光源时，自己的影子会短暂停留在上一次落脚处。",
        visual_anchor="黑银双色炽白刃线巨镰与浓重墨影拖尾。",
    )
    model = ScriptedAgentModel(
        [ModelTurn(structured_output={"concepts": [good_seed, tacky_seed, third_seed]})]
    )
    search_result = run_concept_search_v2(context, model)

    summary = search_result.diagnostics.taste_guard_summary
    assert summary is not None
    assert summary["concept_1"]["status"] == "CLEAR"
    assert summary["concept_2"]["status"] == "RESAMPLE_RECOMMENDED"
    assert "SLOP.LITERAL_PROP_COLLAPSE" in summary["concept_2"]["triggered_rules"]
    assert summary["concept_3"]["status"] == "CLEAR"

    selector_prompt = build_concept_selector_prompt(context, search_result.seeds)
    assert "seed_taste_diagnostics" in selector_prompt.authoring_payload
    assert len(selector_prompt.authoring_payload["counterfactual_probes"]) == 4
    assert (
        selector_prompt.authoring_payload["seed_taste_diagnostics"]["concept_2"]["status"]
        == "RESAMPLE_RECOMMENDED"
    )
    assert (
        selector_prompt.authoring_payload["seed_taste_diagnostics"]["concept_1"]["status"]
        == "CLEAR"
    )


def test_anti_slop_guidance_is_canon_driven_without_formalwear_or_calmness_bans() -> None:
    from character_intelligence.taste_guard import build_anti_slop_concept_search_guidance

    compact = build_anti_slop_concept_search_guidance(compact=True)
    assert set(compact) == {"scene_anchors", "causal_consistency"}

    full = build_anti_slop_concept_search_guidance()
    full_text = json.dumps(full, ensure_ascii=False)
    for required_phrase in (
        "生成原则",
        "避坑",
        "组织生态",
        "改良制式",
        "礼装",
        "街头穿搭",
        "冷静",
        "克制",
        "体制日常反差",
        "私人偏好",
    ):
        assert required_phrase in full_text

    for guidance_text in (full_text, json.dumps(compact, ensure_ascii=False)):
        for cue in ("专业决策", "组织内部博弈", "街区生活", "私人偏好"):
            assert cue in guidance_text
        assert "generic grassroots labor" not in guidance_text
        for obsolete_bias in (
            "禁止三套清一色商务西装",
            "禁止全员都是冷静克制",
            "商务西装/极简风衣",
            "sharp-tongued peacock vs. lazy schemer",
            "never three earnest, stoic duty-bound workers",
            "haggling",
            "shirking paperwork",
        ):
            assert obsolete_bias not in guidance_text

    assert "SLOP.MUNDANE_NPC_PROP_SHELL" in full["disallowed_slop_patterns"]
    assert "SLOP.LITERAL_PROP_COLLAPSE" in full["disallowed_slop_patterns"]
    assert "disallowed_slop_patterns" not in compact


def test_formal_coat_and_calm_temperament_are_not_taste_guard_findings() -> None:
    formal_concept = _seed_dict(
        concept_id="formal_organization_member",
        one_line_identity="身着剪裁利落的深色礼装与改良长风衣，克制地核对现场授权的行动负责人。",
        dramatic_axis="在组织职责与同伴信任之间做出需要承担后果的判断。",
        character_contradiction="习惯把决定讲得很简短，私下却珍藏每位旧同事留下的便签。",
        player_hook="她合上授权夹，平静地说：‘这次先听完对方的方案，再决定要不要封控。’",
        visual_anchor="改良制式长风衣配简洁礼装剪裁，袖口有克制的组织色识别纹。",
        gameplay_fantasy="展开可切换的光幕阵列，为队友制造推进与撤离的窗口。",
    )

    report = evaluate_concept_seed_taste(formal_concept)

    assert not set(report.triggered_rules) & {
        "SLOP.MUNDANE_NPC_PROP_SHELL",
        "SLOP.LOW_BANNER_APPEAL_NPC_DRIFT",
        "SLOP.LITERAL_PROP_COLLAPSE",
    }


def test_opt_in_evaluation_validator_warns_without_blocking_canon_pass() -> None:
    runner = EvaluationRunner(validators=(UrbanTasteGuardValidator(),))
    tacky_draft = CharacterDraft.from_mapping(
        {
            "draft_id": "draft_tacky_eval_001",
            "status": "draft",
            "name": "Penny",
            "canonical_character_id": None,
            "legal_age_status": "adult",
            "gender": "female",
            "faction_id": None,
            "occupation": "街头策展导演",
            "social_role": "网红活动策划",
            "combat_role_profile": {"primary_role": "support", "secondary_roles": ["control"]},
            "weapon_design": {
                "name": "巨型场记板",
                "form": "巨大工业场记板",
                "category": "片场道具",
                "operation": "双手抡起场记板拍下",
                "combat_expression": "高喊 Action！和 NG！打断敌人",
                "special_properties": "闪光灯效",
                "character_connection": "表面社牛，实际社恐",
                "limitations": "仅限短距",
                "design_status": "UNREVIEWED",
            },
            "design_pitch": "表面社牛的网红导演，实际爱摸鱼打卡。",
            "personality": ["表面高冷，实际反差萌"],
            "background": "常年混迹网红街。",
            "story_hook": "筹备热搜活动。",
            "relationships": [],
            "ability_concept": "拍下场记板喊 NG！",
            "knowledge_scope": "仅限公开信息。",
            "canon_basis": [],
            "new_design_elements": ["new_design:background:"],
            "open_questions": [],
        }
    )
    result = runner.run(
        EvaluationSubject(
            request=CharacterDesignRequest(brief="设计一个成年女性都市角色"),
            generation_result=None,
            draft=tacky_draft,
        )
    )
    assert result.outcome is EvaluationOutcome.WARN
    assert all(not finding.blocking for finding in result.findings)
    codes = {finding.code for finding in result.findings}
    assert "SLOP.POP_CULTURE_NAME_COLLISION" in codes
    assert "SLOP.LITERAL_PROP_COLLAPSE" in codes
    assert "SLOP.INTERNET_BUZZWORD_DRIFT" in codes


def _synthetic_playables() -> list[dict[str, object]]:
    return [
        {"name": "莱娜", "occupation": "独立谈判者", "design_pitch": "披着短风衣，笑着把筹码推到桌边。", "weapon_design": {"form": "流光双刃"}},
        {"name": "米洛", "occupation": "行动顾问", "design_pitch": "戴上手套，转身护住队友。", "weapon_design": {"form": "银白长剑"}},
        {"name": "苏岚", "occupation": "城市表演者", "design_pitch": "踮起脚尖，轻笑着旋转。", "weapon_design": {"form": "伴生光环"}},
        {"name": "若岚", "occupation": "独立调查者", "design_pitch": "拎起黑伞，在雨中注视街角。", "weapon_design": {"form": "细剑"}},
    ]


def test_synthetic_playable_archetypes_pass_taste_guard_cleanly() -> None:
    for draft in _synthetic_playables():
        report = evaluate_character_draft_taste(draft)
        assert report.status == "CLEAR", report.to_dict()


def test_bias_rule_diagnostics_distinguish_job_boosts_and_independent_effects() -> None:
    job = _seed_dict(one_line_identity="长跑运动员", bias_rule="报出成绩后只让奔跑更快、更省力，停下失效。")
    assert "SLOP.BIAS_AS_JOB_BOOST" in evaluate_concept_seed_taste(job).triggered_rules
    job["bias_rule"] = "跑过的轨迹会折返一次替她承受冲击，让她奔跑更快。"
    assert "SLOP.BIAS_AS_JOB_BOOST" not in evaluate_concept_seed_taste(job).triggered_rules
    audio = _seed_dict(one_line_identity="录音师", bias_rule="重放后，听到录音的人更难同步行动，她出手更准。")
    assert "SLOP.BIAS_AS_JOB_BOOST" not in evaluate_concept_seed_taste(audio).triggered_rules
    clerk = _seed_dict(one_line_identity="银行出纳", bias_rule="只要哼歌，点钞机就能数得更快。")
    assert "SLOP.BIAS_AS_JOB_BOOST" in evaluate_concept_seed_taste(clerk).triggered_rules
    draft = dict(occupation="水下教练", visual_direction="竞速泳衣和泳帽",
                 personality=["痴迷泳池纪录"], weapon_design={"form": "折叠脚蹼"},
                 ability_concept="只有入水后才能加速，离水立即失效。", playable=True,
                 combat_role_profile={"primary_role": "main_dps"})
    report = evaluate_character_draft_taste(draft)
    assert {"SLOP.SCENE_LOCKED_BIAS", "SLOP.SINGLE_MOTIF_COLLAPSE"} <= set(report.triggered_rules)
    assert all(f.severity == "DESIGN_WARNING" for f in report.findings if "BIAS" in f.rule_id)
    draft["ability_concept"] = "无需入水，也不依赖墙壁，脚下的轨迹会延迟回放。"
    assert "SLOP.SCENE_LOCKED_BIAS" not in evaluate_character_draft_taste(draft).triggered_rules


def test_bias_set_handles_legacy_and_distinct_triggers() -> None:
    seeds = [_seed_dict(concept_id=str(i), bias_rule="") for i in range(3)]
    rule = "SLOP.SET_BIAS_RULE_REPETITION"
    assert not any(rule in r.triggered_rules for r in evaluate_concept_seed_set_taste(seeds).values())
    for seed, effect in zip(seeds, ["轨迹折返", "声音延迟", "影子停留"], strict=True):
        seed["bias_rule"] = f"松手后{effect}。"
    assert not any(rule in r.triggered_rules for r in evaluate_concept_seed_set_taste(seeds).values())
    for seed in seeds:
        seed["bias_rule"] = "松手后轨迹折返。"
    assert all(rule in r.triggered_rules for r in evaluate_concept_seed_set_taste(seeds).values())


def test_neighborhood_scenes_and_negative_constraints_do_not_imply_origin() -> None:
    samples = [
        _seed_dict(concept_id="one", one_line_identity="街区草根出身", player_hook="在街头长大"),
        _seed_dict(concept_id="two", dramatic_axis="院校毕业，在街区负责收编新人，周末在街区喝茶。",
                   character_contradiction="并非街区临时收编，只是对旧街怀有眷恋。"),
        _seed_dict(concept_id="three", player_hook="不是零工出身，喜欢街头穿搭。",
                   differentiation_basis=["避免草根出身", "街区生活"]),
    ]
    reports = evaluate_concept_seed_set_taste(samples)
    assert all(ORIGIN_CONVERGENCE_RULE not in report.triggered_rules for report in reports.values())
    samples[1]["relationship_axis"] = "自幼在街区长大，和同窗一直保持联系。"
    reports = evaluate_concept_seed_set_taste(samples)
    assert ORIGIN_CONVERGENCE_RULE in reports["one"].triggered_rules
    assert ORIGIN_CONVERGENCE_RULE in reports["two"].triggered_rules
    assert ORIGIN_CONVERGENCE_RULE not in reports["three"].triggered_rules


def test_scrap_failure_set_and_diverse_set() -> None:
    # Reconstructed from the supplied live-run descriptions; original full JSON
    # was not available in the repository at the time of this regression.
    samples = [
        _seed_dict(concept_id="concept_awning", one_line_identity="街道棚务手艺人", visual_anchor="肩扛缝满补丁的湿重遮雨棚布", gameplay_fantasy="撕碎最舍不得的棚布烧成一次性爆发"),
        _seed_dict(concept_id="concept_nijon_ledger", one_line_identity="声库剪辑员", visual_anchor="腰挂废旧磁带包当护甲", gameplay_fantasy="消耗街头哭声录音当一次性声墙"),
        _seed_dict(concept_id="concept_lindao_bench", one_line_identity="外包高架巡检员", visual_anchor="腰挂桥缝二十年失物", gameplay_fantasy="把失物全砸出去换生路"),
    ]
    reports = evaluate_concept_seed_set_taste(samples)
    for seed in samples:
        report = reports[seed["concept_id"]]
        assert report.status != "CLEAR"
        assert set(report.triggered_rules) & {"SLOP.LITERAL_PROP_COLLAPSE", "SLOP.ARTHOUSE_SCRAP_COLLAPSE", "SLOP.LOW_BANNER_APPEAL_NPC_DRIFT"}
        assert "SLOP.SET_STRUCTURAL_ISOMORPHISM" in report.triggered_rules
    diverse = [
        _seed_dict(
            concept_id="sharp",
            one_line_identity="穿酒红利落短风衣、爱在西湾天台咖啡馆挑最刁钻赌约的危险都市谈判客。",
            gameplay_fantasy="弹指甩出镀银折刃弧线在近中距高速切入收割并利落撤步交接队友。",
            visual_anchor="酒红剪裁短风衣、漆黑露指手套、金属框墨镜与腰侧极简银刃。",
        ),
        _seed_dict(
            concept_id="playful",
            bias_rule="拍手时，最后一次落地的声音在下一个重拍从身后传来。",
            one_line_identity="踩着厚底漆皮短靴、总爱在云岭夜间黑胶酒吧跟陌生人打赌赢唱片的明艳猫耳怪客。",
            gameplay_fantasy="指挥两只悬浮发光黑胶碟刃沿斜角弹射夹击，踩准重拍触发二次高速折返爆发。",
            visual_anchor="黑白撞色短皮夹克、挑染双马尾、耳尖金属耳钉与悬浮旋转光刃。",
        ),
        _seed_dict(
            concept_id="cool",
            bias_rule="短暂屏息能让反射光在空中滞留一瞬。",
            one_line_identity="穿宽松灰蓝机能长外套、总在海川深夜电玩厅打通关霸榜的冷面特约安全顾问。",
            gameplay_fantasy="单手拎出异象折射长枪格挡反打，切开敌阵后立刻留给主 C 高压爆发窗口。",
            visual_anchor="灰蓝机能长外套、银白短发、挂颈式复古耳机与半透明棱镜长枪。",
        ),
    ]
    assert all(report.status == "CLEAR" for report in evaluate_concept_seed_set_taste(diverse).values())


def test_stage_motifs_are_not_medieval_costume_evidence() -> None:

    ooc_samples = [
        _seed_dict(
            concept_id="seed_velvet_phantom",
            one_line_identity="戴天鹅绒只露指尖手套、披午夜蓝歌剧斗篷的夜场看客。",
            visual_anchor="午夜蓝歌剧斗篷与天鹅绒手套，起手掀开夜色帷幕。",
            gameplay_fantasy="斗篷翻起放出天鹅绒幕布状空间滤镜。",
        ),
        _seed_dict(
            concept_id="seed_plastic_tyrant",
            one_line_identity="穿半透明塑料风衣的拼装狂气人偶师。",
            visual_anchor="半透明塑料风衣下一只带拼装关节的人偶手，霓虹灯管重组成人偶骨架。",
            gameplay_fantasy="随手拆街边路灯拼成临时人偶夹击。",
        ),
        _seed_dict(
            concept_id="seed_porcelain_judge",
            one_line_identity="一身瓷白机械人偶装束的冷面审判人偶。",
            visual_anchor="瓷白机械关节人偶套装，空中浮现台词条钉进敌人位置。",
            gameplay_fantasy="战斗里像独幕剧审判官浮出瓷白台词条判定错词。",
        ),
    ]
    reports = evaluate_concept_seed_set_taste(ooc_samples)
    for sample in ooc_samples:
        report = reports[sample["concept_id"]]
        assert "SLOP.FANTASY_COSTUME_OOC_DRIFT" not in report.triggered_rules
    costume = _seed_dict(visual_anchor="中世纪骑士的宫廷铠甲，外披古堡贵族长袍。")
    report = evaluate_concept_seed_taste(costume)
    assert report.status == "RESAMPLE_RECOMMENDED"
    assert "SLOP.FANTASY_COSTUME_OOC_DRIFT" in report.triggered_rules


def test_detects_gig_economy_livestream_and_stock_lab_scholar_shells() -> None:
    """Actual v2 live failure samples must be rejected as RESAMPLE_RECOMMENDED."""

    v2_failures = [
        _seed_dict(
            concept_id="seed_nanstack_ridebeam",
            one_line_identity="西湾生活合作社的夜班配送骑手，把整座海川的立体街区当成自己的赛道。",
            visual_anchor="橙黑机能骑手外套配反光腰包，脚下踏着会随奔跑变形的悬浮滑履，风镜永远推在额顶。",
            gameplay_fantasy="踩着霓虹与货架飞越街区，用速度本身切开敌方节奏的速切型副 C。",
        ),
        _seed_dict(
            concept_id="seed_neonbridge_signal_dancer",
            one_line_identity="云岭传媒直播间的编舞兼代打，把镜头前的舞步与异象战斗合成同一套动作。",
            visual_anchor="银白高马尾配荧光紫演出夹克，手腕与脚踝的环状灯带随动作明灭，腰间挂一支收起的折叠追光杆。",
            gameplay_fantasy="在敌群中踩着节拍接力换位，把战斗导演成一场让敌人跟不上拍子的直播。",
        ),
        _seed_dict(
            concept_id="seed_university_gravity_researcher",
            one_line_identity="远山大学行为与能力研究中心的研究员，把自己的能力实验直接带进异象现场。",
            dramatic_axis="她要在同僚的质疑声中证明自己的重力操控能在真实对抗里成立，而不只是实验室数据。",
            relationship_axis="与研究中心的学术对手之间既竞争又互相依赖的同行张力。",
            visual_anchor="灰蓝长风衣内搭白实验衫，右手悬浮着几枚缓慢自转的金属环，发梢与衣料有轻微反重力上浮。",
            gameplay_fantasy="在战场中央摊开重力立场，把敌人拉成一条直线再交给主 C 一并碾碎的节奏掌控者。",
        ),
    ]
    reports = evaluate_concept_seed_set_taste(v2_failures)
    for sample in v2_failures:
        report = reports[sample["concept_id"]]
        assert report.status == "RESAMPLE_RECOMMENDED", (sample["concept_id"], report.to_dict())
        assert "SLOP.GIG_ECONOMY_OR_CLERK_JOB_CORE" in report.triggered_rules, sample["concept_id"]

    # Verify Scene-First Causal-Unity guidance and lived-in context enrichment
    profile = CombatRoleProfile(primary_role="sub_dps")
    plan = CharacterDesignPlan.from_intent(
        CharacterDesignIntent(raw_request="设计成年 A 级都市副 C", combat_role_profile=profile)
    )
    context = assemble_character_planning_context_v2(
        plan,
        request={"request_id": "scene_first_check", "combat_role_profile": profile.to_dict()},
        canon_records={
            "faction_006": {
                "id": "faction_006",
                "name": "西湾生活合作社",
                "public_identity": {"description": "西湾街区的旧商业街坊与独立剧场共治合作社。"},
                "headquarters": {"description": "位于西湾旧街区巷口的老铺二楼。"},
            }
        },
        project_roster_records=(
            {
                "id": "char_launch_001",
                "name": {"display_name": "苏岚"},
                "character_hook": {
                    "first_impression": "会先确认时间、地点和已同意事项，再开始记录委托。",
                    "memorable_contrast": "能记住客户合同截止日，却拖着自家漏水不管。",
                },
                "personality": {"habits": ["先建立表格", "买重复的充电线"]},
                "weapon_design": {
                    "name": "流光伙伴",
                    "category": "可变形异常生命／战斗伙伴",
                    "character_connection": "聪明却过度揽责，与麻烦又可靠的异常生命搭档。",
                },
            },
        ),
        combat_role_profiles={},
    )
    prompt = build_concept_search_prompt(context)
    guidance = prompt.authoring_payload["anti_slop_guidance"]
    assert "组织内部博弈" in guidance["scene_anchors"]
    assert "街区生活" in guidance["scene_anchors"]
    assert "bomber jackets" not in json.dumps(guidance, ensure_ascii=False)
    assert "velvet-tongued" not in json.dumps(guidance, ensure_ascii=False)
    assert "Scene-First Causal Unity" in prompt.system_contract
    assert context.canon[0].entity_type == "faction"
    assert "西湾" in (context.canon[0].summary or "")
    assert context.roster[0].lived_scenes
    assert any("流光伙伴" in item for item in context.roster[0].signature_medium)


def test_detects_cosplay_accessory_stacking_without_false_positives_on_canon() -> None:
    stacked = _seed_dict(
        concept_id="stacked_racer",
        one_line_identity="挑染樱桃红高马尾、黑白赛车皮夹克、金属扣工装短裤、过膝机车长靴、叼着棒棒糖的酷飒女车手。",
        visual_anchor="挑染、赛车皮夹克、墨镜、细银链、半指皮手套、过膝长靴。",
    )
    report = evaluate_concept_seed_taste(stacked)
    assert report.status == "RESAMPLE_RECOMMENDED"
    assert "SLOP.COSPLAY_TAG_STACKING" in report.triggered_rules

    for draft in _synthetic_playables():
        report = evaluate_character_draft_taste(draft)
        assert report.status == "CLEAR", report.to_dict()


def test_detects_mundane_npc_prop_shell_for_playable_roles() -> None:
    npc_samples = [
        _seed_dict(
            concept_id="seed_nanza_kaipu",
            one_line_identity="西湾旧商业街的租约见证人——替小店与工作室在契约上留一条退路的独立见证人",
            visual_anchor="随身合起的旧硬壳签字夹，边缘磨白，夹层里永远别着一支借来未还的笔。",
            gameplay_fantasy="在混乱中重新打开一条可退出的路径：短时内允许被压住的一方重新占回站位与话语。",
        ),
        _seed_dict(
            concept_id="seed_ke_ye",
            one_line_identity="远山大学行为与能力研究中心外聘的“复测陪同”——专门陪同一个能力被反复标注的人把同一件事再做一遍",
            visual_anchor="总背在左肩的软帆布资料包，露出半截贴了日期标签的录音笔。",
            gameplay_fantasy="把被一次定性压住的行动重新拉开：短时内让已成立的压制或标签失效，容许第二次尝试。",
        ),
        _seed_dict(
            concept_id="seed_luo_zhou",
            one_line_identity="东港带夜市收摊时替摊主守住最后半小时的街道收尾人",
            visual_anchor="手腕上一圈夜市摊主送的旧布绳，另一只手总拎着半盏没熄的折叠马灯。",
            gameplay_fantasy="在冲突收束阶段控制节奏：让追上来的压力慢下来，给队友一个体面退开的空档。",
        ),
    ]
    reports = evaluate_concept_seed_set_taste(npc_samples)
    for sample in npc_samples:
        report = reports[sample["concept_id"]]
        assert report.status == "RESAMPLE_RECOMMENDED", (sample["concept_id"], report.to_dict())
        assert "SLOP.MUNDANE_NPC_PROP_SHELL" in report.triggered_rules, sample["concept_id"]


def test_context_assembler_orders_factions_and_internal_system_lore() -> None:
    from character_intelligence.context.assembler import _ordered_canon_records

    records = {
        "faction_high": {"importance": {"tier": "high", "priority_rank": 1}, "internal_systems": [{"id": "system-alpha", "name": "云中计划", "aliases": ["银线"], "lore_refs": ["lore-ref"]}]},
        "faction_medium": {"importance": {"tier": "medium", "priority_rank": 1}},
        "faction_low": {"importance": {"tier": "low", "priority_rank": 1}},
        "lore-ref": {"statement": "关联条目", "sensitivity": "public"},
        "lore-alias": {"statement": "银线开展行动", "sensitivity": "public"},
        "lore-entity": {"statement": "关联机构", "sensitivity": "public", "entity_refs": {"systems": ["system-alpha"]}},
        "lore-category": {"statement": "分类条目", "sensitivity": "public", "category": "organizational_mechanism"},
        "lore-tag": {"statement": "标签条目", "sensitivity": "public", "tags": ["internal_system"]},
        "lore-other": {"statement": "普通条目", "sensitivity": "public"},
    }
    ordered = [key for key, _ in _ordered_canon_records(records)]
    assert ordered[:3] == ["faction_high", "faction_medium", "faction_low"]
    assert all(ordered.index(key) < ordered.index("lore-other") for key in ("lore-ref", "lore-alias", "lore-entity", "lore-category", "lore-tag"))
    pinned = [key for key, _ in _ordered_canon_records(records, requested_affiliation_id="faction_low")]
    assert pinned[:3] == ["faction_low", "faction_high", "faction_medium"]

    plan = CharacterDesignPlan.from_intent(CharacterDesignIntent(
        raw_request="为低优先组织设计角色", requested_affiliation_id="faction_low",
        combat_role_profile=CombatRoleProfile(primary_role="support"),
    ))
    context = assemble_character_planning_context_v2(
        plan, request={"request_id": "pinned-low", "hard_constraints": ["faction=faction_low"]},
        canon_records=records, project_roster_records=(), combat_role_profiles={},
    )
    assert context.canon[0].entity_id == "faction_low"


def test_detects_emergency_utility_workwear_literal_prop_collapse_without_false_positives_on_synthetic_playables() -> None:
    from character_intelligence.draft_proposal_v1 import CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT

    assert "ability_concept" in CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
    assert "NEVER escape by returning null" in CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT

    utility_sample = {
        "draft_id": "draft_cengu_sample",
        "name": "岑固",
        "occupation": "海川市应急管理局异象安全中心现场处置组稳定干预队员",
        "design_pitch": "先把还能救的人挪到安全线内。",
        "visual_direction": "橙黑警戒带卷在手臂与前臂，末端坠着熏黑旧保温杯，磨损工作服便于跑动。",
        "weapon_design": {
            "name": "安全线卷带",
            "category": "现场异象警戒带",
            "form": "橙黑警戒带卷在手臂上，末端系着旧保温杯。",
            "operation": "拉开警戒带贴合受力点圈住区域。",
        },
    }
    report = evaluate_character_draft_taste(utility_sample)
    assert report.status == "RESAMPLE_RECOMMENDED"
    assert "SLOP.LITERAL_PROP_COLLAPSE" in report.triggered_rules

    for draft in _synthetic_playables():
        canon_report = evaluate_character_draft_taste(draft)
        assert canon_report.status == "CLEAR", canon_report.to_dict()


@pytest.mark.parametrize("trait", [
    "职业荣誉", "程序洁癖", "资格自豪", "同侪竞争", "家族期待", "技艺传承", "师门",
    "体面克制", "个人准则",
])
def test_personal_principles_are_distinct_from_following_procedure(trait) -> None:
    draft = {
        "occupation": "体系培养的观察员",
        "personality": ["出警前照操作准则勘查现场，核对退路与方位，收队后整理执勤记录。"],
    }
    assert "SLOP.JOB_HABIT_AS_PERSONALITY" in evaluate_character_draft_taste(draft).triggered_rules
    draft["personality"].append(f"面对{trait}，她总想亲自向当年的导师证明自己。")
    assert "SLOP.JOB_HABIT_AS_PERSONALITY" not in evaluate_character_draft_taste(draft).triggered_rules


def test_detects_job_habit_as_personality_and_task_location_spliced_names() -> None:
    from character_intelligence.taste_guard import build_anti_slop_concept_selection_guidance

    duty_only_draft = {
        "draft_id": "draft_duty_only_sample",
        "name": "录街",
        "occupation": "云岭辖区声纹勘查员",
        "background": "在旧街替街坊采录摊贩叫卖声后被收编。",
        "design_pitch": "先沿旧街巷道布设听点网络，再选定锚音收束音爆。",
        "personality": [
            "话少而准，开口多半是报方位和报节奏。",
            "对声音有囤积式的贪心，行动前不舍得漏掉任何动静。",
            "队里把她当人形地图，记人靠的是对方常走巷子的底噪。",
            "被逼急了会连报一串现场方位代替解释。",
        ],
    }
    report = evaluate_character_draft_taste(duty_only_draft)
    assert "SLOP.JOB_HABIT_AS_PERSONALITY" in report.triggered_rules
    assert "SLOP.WORD_ROOT_SPLICING_NAME" in report.triggered_rules
    assert report.status == "DESIGN_WARNING"

    vivid_draft = {
        "draft_id": "draft_vivid_personality_sample",
        "name": "许禾",
        "occupation": "云岭辖区声纹勘查员",
        "design_pitch": "一边啃着桂花糖糕，一边用筷子敲出巷口风向。",
        "personality": [
            "极度爱面子又护短，在街头砍价能因为少抹两毛钱和摊主唠十分钟。",
            "休假绝不肯早起，谁在发薪日约她加班，她就笑眯眯把账单推过去。",
            "嘴馋但挑食，包里永远藏着两包话梅用来堵队友的嘴。",
        ],
    }
    vivid_report = evaluate_character_draft_taste(vivid_draft)
    assert "SLOP.JOB_HABIT_AS_PERSONALITY" not in vivid_report.triggered_rules
    assert "SLOP.WORD_ROOT_SPLICING_NAME" not in vivid_report.triggered_rules

    selection_probes = build_anti_slop_concept_selection_guidance()["counterfactual_probes"]
    assert len(selection_probes) == 4
    assert "Strip away her badge" in selection_probes[0]["question"]


def test_negated_prop_phrases_do_not_trigger_literal_prop_collapse() -> None:
    negated_draft = {
        "draft_id": "draft_negated_prop_ok",
        "name": "沈宁",
        "occupation": "云岭市处置支队稳定干预员",
        "visual_direction": "白色高领体能服配不对称黑色长袖与护目镜，不取旧工装或反光背心式劳动外壳，整体避免把工作服直接搬上台面。",
        "weapon_design": {
            "name": "双枝谐振杖",
            "category": "谐振短棍／可并接长杖",
            "form": "一对内置谐振体的短棍，接合后成为长杖。",
        },
    }
    report = evaluate_character_draft_taste(negated_draft)
    assert "SLOP.LITERAL_PROP_COLLAPSE" not in report.triggered_rules
    assert "SLOP.MUNDANE_NPC_PROP_SHELL" not in report.triggered_rules

    positive_draft = {
        "draft_id": "draft_positive_prop_hit",
        "name": "周某",
        "occupation": "云岭市处置支队稳定干预员",
        "visual_direction": "外披反光背心，腰间别着警戒带与磨损工作服。",
    }
    positive_report = evaluate_character_draft_taste(positive_draft)
    assert "SLOP.LITERAL_PROP_COLLAPSE" in positive_report.triggered_rules


def test_mundane_realism_trap_blocks_single_token_whitewash_and_accepts_neutral_temperaments() -> None:
    single_cue_mundane = _seed_dict(
        concept_id="mundane_single_cue",
        one_line_identity="写字楼后勤行政，负责处理报销单与会议室预订。",
        dramatic_axis="在加班、绩效与写周报之间疲于奔命。",
        character_contradiction="工作盯着流程表，下班还要应付房租和物业纠纷。",
        player_hook="在工位上边写周报边打卡考勤。",
        visual_anchor="挑染短发配日常通勤衬衫。",
    )
    single_cue_report = evaluate_concept_seed_taste(single_cue_mundane)
    assert "SLOP.MUNDANE_REALISM_TRAP" in single_cue_report.triggered_rules
    assert single_cue_report.status == "RESAMPLE_RECOMMENDED"

    principled_draft = {
        "draft_id": "draft_principled_off_duty",
        "name": "沈肃",
        "occupation": "现场稳定干预专员",
        "personality": [
            "生活上极其讲究且守时，出门前必须把茶杯擦干并按顺序摆好钥匙。",
            "有轻微洁癖和仪式感，每次复盘前都要把笔记本对齐桌面。",
            "对技术细节极度较真且念旧，保存着七年前第一次出外勤的车票。",
        ],
    }
    principled_report = evaluate_character_draft_taste(principled_draft)
    assert "SLOP.JOB_HABIT_AS_PERSONALITY" not in principled_report.triggered_rules
    assert principled_report.status == "CLEAR"


def test_bluecollar_workwear_shell_is_flagged_but_styled_workwear_is_not() -> None:
    """A welding-spatter repair shell must not pass as a playable concept."""

    from character_intelligence.taste_guard import (
        WORKWEAR_SHELL_RULE,
        evaluate_concept_seed_taste,
    )

    shell = _seed_dict(
        concept_id="shell_repair",
        one_line_identity="设备维护部焊修工，机修班出身。",
        bias_rule="亲手扣合过的接缝在短时内容错率更低。",
        visual_anchor="焊渣工装配绝缘胶带缠手，腰上挂旧改锥与扳手。",
        gameplay_fantasy="以改锥和扳手反复敲打目标。",
    )
    report = evaluate_concept_seed_taste(shell)
    assert report.status == "RESAMPLE_RECOMMENDED"
    assert any(item.rule_id == WORKWEAR_SHELL_RULE for item in report.findings)

    styled = _seed_dict(
        concept_id="styled_repair",
        one_line_identity="设备维护部焊修工。",
        bias_rule="被她正确称呼过的人更容易注意到她。",
        visual_anchor="焊渣工装外套内搭黑金剪影礼服，尾尖鎏金铃铛，腰间异象媒介。",
        gameplay_fantasy="以异象媒介牵引焊花形成刃线。",
    )
    assert not any(
        item.rule_id == WORKWEAR_SHELL_RULE
        for item in evaluate_concept_seed_taste(styled).findings
    )

def test_fashion_and_concept_names_survive_aesthetic_checks() -> None:
    for look in (
        "挑染高马尾，短皮夹克的金属腰链沿不对称剪裁斜落，与过膝长靴连成一道弧线。",
        "高开衩礼服外罩歌剧斗篷，墨镜、细银链和金属扣随裙摆折射霓虹。",
    ):
        report = evaluate_concept_seed_taste(_seed_dict(visual_anchor=look))
        assert report.status == "CLEAR", report.to_dict()
    for name in ("清欢", "初夏", "星辞", "回声", "清微"):
        assert not any(f.rule_id == "SLOP.ROMANCE_NAME_IMAGERY" for f in evaluate_character_name_taste(name))
    assert any(f.rule_id == "SLOP.ROMANCE_NAME_IMAGERY" for f in evaluate_character_name_taste("林清欢"))


def test_realistic_shells_reach_bounded_retry_without_job_title_exemptions() -> None:
    from character_intelligence.taste_guard import WORKWEAR_SHELL_RULE

    seeds = [
        _seed_dict(concept_id="stage", one_line_identity="特招舞台技师", player_hook="蹲在弹药箱旁用粉笔划线。",
                   visual_anchor="烧痕斑驳的工装沾着烟屑，耳后别引信。", gameplay_fantasy="光热连锁。"),
        _seed_dict(concept_id="sport", one_line_identity="退役射手兼顾问", player_hook="举手瞄准。",
                   visual_anchor="旧运动队褪色护目镜配作训外套和磨白腕带。", gameplay_fantasy="标定视野裂隙。"),
        _seed_dict(concept_id="talk", one_line_identity="宣讲员", player_hook="挥小旗让人集合。",
                   visual_anchor="腰挂儿童贴纸与安全哨。", gameplay_fantasy="用回响引导位置。"),
    ]
    for seed in seeds:
        report = evaluate_concept_seed_taste(seed)
        assert report.status == "RESAMPLE_RECOMMENDED" and WORKWEAR_SHELL_RULE in report.triggered_rules
        assert WORKWEAR_SHELL_RULE in evaluate_character_draft_taste({
            "occupation": seed["one_line_identity"], "visual_direction": seed["visual_anchor"],
        }).triggered_rules


def test_bias_feedback_requires_external_spectacle_in_the_rule_itself():
    for rule in ("地面留下仅她可读的步序刻度。", "记名后暴露真实朝向或运动意图。", "多出一次反应窗口。", "她脑海中浮现仅她可见的悬空步序。"):
        report = evaluate_concept_seed_taste(_seed_dict(bias_rule=rule, visual_anchor="悬空光环"))
        assert "SLOP.INVISIBLE_BIAS" in report.triggered_rules
    for rule in ("影子错位成独立轨迹，她因此多出反应窗口。", "声音凝成可击碎的节点，令她提前半拍读出意图。", ""):
        report = evaluate_concept_seed_taste(_seed_dict(bias_rule=rule))
        assert "SLOP.INVISIBLE_BIAS" not in report.triggered_rules


def test_stock_lab_and_academy_shells_do_not_require_literal_job_titles():
    for visual in (
        "宽松白大褂罩工装背心，胸前别几支笔，手账里夹着批注。",
        "白大褂配手账。",
        "旧运动队服，磨白的腕带拴着奖牌扣坠。",
        "深灰短夹克配训练靴，参赛奖牌改成扣坠。",
    ):
        seed = _seed_dict(one_line_identity="特聘顾问", visual_anchor=visual,
                          gameplay_fantasy="连续标定后施压。", player_hook="向同伴点头。")
        report = evaluate_concept_seed_taste(seed)
        assert "SLOP.BLUECOLLAR_WORKWEAR_SHELL" in report.triggered_rules
        assert report.status == "RESAMPLE_RECOMMENDED"
    styled = _seed_dict(visual_anchor="白大褂解构成不对称礼服，袖口展开两片镜翼。")
    assert "SLOP.BLUECOLLAR_WORKWEAR_SHELL" not in evaluate_concept_seed_taste(styled).triggered_rules


def test_action_loop_overlap_is_detected_across_media_without_authority_change() -> None:
    """Three media, one player operation: the template must be named, not hidden."""

    from character_intelligence.taste_guard import (
        MECHANIC_OVERLAP_RULE,
        evaluate_concept_seed_set_taste,
    )

    seeds = [
        _seed_dict(
            concept_id="sonic_like",
            gameplay_fantasy="先铺设声板，再用踢击击碎声板，形成推进的多段爆发。",
            bias_rule="呼吸与动作同拍时空气凝成半透明薄片。",
        ),
        _seed_dict(
            concept_id="gaze_like",
            gameplay_fantasy="先刻下焦痕，再引爆焦痕造成范围冲击并连续点名收割。",
            bias_rule="长时间凝视同一点时视线留下焦痕。",
        ),
        _seed_dict(
            concept_id="heavy_like",
            gameplay_fantasy="以正面压制和持续追击推进战线，不依赖布置物。",
            bias_rule="被自己护住的器物在冲击下更不容易散架。",
        ),
    ]
    reports = evaluate_concept_seed_set_taste(seeds)
    for concept_id in ("sonic_like", "gaze_like"):
        rules = [finding.rule_id for finding in reports[concept_id].findings]
        assert MECHANIC_OVERLAP_RULE in rules
    heavy_rules = [finding.rule_id for finding in reports["heavy_like"].findings]
    assert MECHANIC_OVERLAP_RULE not in heavy_rules


def test_direction_notes_keep_seed_status_and_still_reach_review() -> None:
    """Friction and equipment provenance are notes, not seed failures."""

    from character_intelligence.taste_guard import (
        FRICTION_RULE,
        direction_notes,
        evaluate_concept_seed_set_taste,
    )

    seeds = [
        _seed_dict(concept_id="plain_a", relationship_axis="与搭档互相欣赏。" * 3),
        _seed_dict(concept_id="plain_b", relationship_axis="同僚之间默契稳定。" * 3),
        _seed_dict(concept_id="plain_c", relationship_axis="家人始终支持她。" * 3),
    ]
    reports = evaluate_concept_seed_set_taste(seeds)
    for report in reports.values():
        assert FRICTION_RULE not in [finding.rule_id for finding in report.findings]
    notes = direction_notes(seeds)
    assert any(item[1] == FRICTION_RULE for item in notes)


def test_personal_history_gap_is_reported_when_the_brief_asks_for_it() -> None:
    from character_intelligence.taste_guard import (
        HISTORY_GAP_RULE,
        evaluate_concept_seed_set_taste,
    )

    duty_only = [
        _seed_dict(
            concept_id=f"duty_{index}",
            dramatic_axis="在特应队强袭处置队执行现场处置与收容任务。",
            one_line_identity="负责现场处置的一线战斗员。",
            differentiation_basis=[f"分队编号{index}的处置流程。"],
            relationship_axis="与同队队员配合完成收容。" * 2,
        )
        for index in range(3)
    ]
    reports = evaluate_concept_seed_set_taste(
        duty_only, brief="请写活她进入特应队之前的生活与私人选择。"
    )
    assert all(
        HISTORY_GAP_RULE in [finding.rule_id for finding in report.findings]
        for report in reports.values()
    )


def test_disguised_petty_trade_shells_and_origin_convergence_are_caught() -> None:
    """Disguised aprons, bib numbers, and dual street-trade origins must trigger guards."""

    from character_intelligence.taste_guard import (
        ORIGIN_CONVERGENCE_RULE,
        SOCIAL_OVERLAP_RULE,
        WORKWEAR_SHELL_RULE,
        evaluate_concept_seed_set_taste,
        evaluate_concept_seed_taste,
    )

    bib_athlete = _seed_dict(
        concept_id="kite_like",
        one_line_identity="特应队强袭处置队年轻女突击手，入队前是竞技持械退役运动员。",
        visual_anchor="作训服下摆留着省队号码布四角压痕，日常缝补装备包挂着边角料。",
        dramatic_axis="伤病后拒绝闲职，凭借过往成绩选拔入队。",
    )
    watch_apprentice = _seed_dict(
        concept_id="watch_like",
        one_line_identity="异象安全中心现场处置员，入队前在老字号钟表行做修表学徒。",
        visual_anchor="深青灰作业服腰间挂着工具袋，指节有常年拿镊子磨出的薄茧。",
        dramatic_axis="曾是钟表行老师傅接班人，关店后去应聘收容中心。",
    )
    kitchen_cook = _seed_dict(
        concept_id="kitchen_like",
        one_line_identity="快速反应队出警队员，入队前在老城区深夜小饭馆掌勺。",
        visual_anchor="作战服外罩防火围裙式前挂护片，带着后厨老习惯。",
        dramatic_axis="从小在饭馆后厨长大，不是街头流浪汉式的草莽戏，走考核特招入队。",
    )

    for seed in (bib_athlete, watch_apprentice, kitchen_cook):
        single = evaluate_concept_seed_taste(seed)
        assert WORKWEAR_SHELL_RULE in single.triggered_rules, seed["concept_id"]
        assert single.status == "RESAMPLE_RECOMMENDED"

    batch_reports = evaluate_concept_seed_set_taste([bib_athlete, watch_apprentice, kitchen_cook])
    assert ORIGIN_CONVERGENCE_RULE in batch_reports["watch_like"].triggered_rules
    assert ORIGIN_CONVERGENCE_RULE in batch_reports["kitchen_like"].triggered_rules
    assert ORIGIN_CONVERGENCE_RULE not in batch_reports["kite_like"].triggered_rules

    # A single street-craft origin paired with two non-grassroots institutional/elite peers does not converge.
    diverse_batch = [
        kitchen_cook,
        _seed_dict(
            concept_id="elite_peer_a",
            one_line_identity="跨部门派驻的战术评估官。",
            relationship_axis="与同僚在行动优先级上有公开的派系分歧。",
            visual_anchor="深墨绿高定风衣配镜翼浮游刃。",
        ),
        _seed_dict(
            concept_id="elite_peer_b",
            one_line_identity="世交出身的收容执行官。",
            relationship_axis="同队搭档顾忌她背后的家族立场与上下级制衡。",
            visual_anchor="不对称剪裁礼装外套配悬浮长刃。",
        ),
    ]
    diverse_reports = evaluate_concept_seed_set_taste(diverse_batch)
    assert all(ORIGIN_CONVERGENCE_RULE not in r.triggered_rules for r in diverse_reports.values())
    assert SOCIAL_OVERLAP_RULE not in diverse_reports["elite_peer_a"].triggered_rules
    assert SOCIAL_OVERLAP_RULE not in diverse_reports["elite_peer_b"].triggered_rules


def test_chalk_marking_and_daily_walk_lockout_bias_are_flagged() -> None:
    """Chalk work-site marking and per-day/pre-walk lockouts must trigger guards."""

    chalk_seed = _seed_dict(
        concept_id="chalk_like",
        one_line_identity="强袭处置员",
        visual_anchor="大衣下摆内衬刺绣，破口现场习惯用粉笔标记破口编号。",
        bias_rule="触发时须在起手窗口内徒步完整走一遍起终点，且同一地点当日只能开启一次火光通道。",
        gameplay_fantasy="沿通道连续近身砸击。",
    )
    report = evaluate_concept_seed_taste(chalk_seed)
    assert "SLOP.BLUECOLLAR_WORKWEAR_SHELL" in report.triggered_rules
    assert "SLOP.SCENE_LOCKED_BIAS" in report.triggered_rules


def test_seed_meta_leak_and_unit_paperwork_convergence_are_caught() -> None:
    """Brief metadata pasted into seeds and dual unit-memo tropes must be flagged."""

    from character_intelligence.taste_guard import evaluate_concept_seed_set_taste

    meta_seed = _seed_dict(
        concept_id="meta_like",
        one_line_identity="临洲市应急管理局特应队强袭处置队的一名女性行动队员，成年，A 级前台主攻。",
    )
    single = evaluate_concept_seed_taste(meta_seed)
    assert "SLOP.META_GAME_TERMINOLOGY_LEAK" in single.triggered_rules
    assert single.status == "RESAMPLE_RECOMMENDED"

    memo_a = _seed_dict(
        concept_id="memo_a",
        character_contradiction="队列嗓门最大，回家逐条抠复盘单。",
        relationship_axis="与老文员在交接单备注栏批注拉锯。",
    )
    memo_b = _seed_dict(
        concept_id="memo_b",
        dramatic_axis="考核名次顶尖却被派单排在末位。",
        relationship_axis="在复盘会上顶撞评估员并互相改批注。",
    )
    clean_c = _seed_dict(
        concept_id="clean_c",
        one_line_identity="旧金融区出身的律政合规押运前锋。",
        dramatic_axis="把茶会谈笑与车厢收费变成立约法则。",
        relationship_axis="与装备工程部技师互相拆台责任边界。",
    )
    reports = evaluate_concept_seed_set_taste([memo_a, memo_b, clean_c])
    assert "SLOP.SET_STRUCTURAL_ISOMORPHISM" in reports["memo_a"].triggered_rules
    assert "SLOP.SET_STRUCTURAL_ISOMORPHISM" in reports["memo_b"].triggered_rules
    assert "SLOP.SET_STRUCTURAL_ISOMORPHISM" not in reports["clean_c"].triggered_rules



