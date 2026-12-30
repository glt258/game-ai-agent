"""Synthetic Canon fixtures exercise semantic intent resolution and V2 passthrough."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import pytest

from agents import AgentPrompt, ModelInvocationAudit, ModelTurn
from agents.character_generation import CharacterDesignRequest
from agents.character_generation_v2_workflow import (
    CharacterGenerationV2Workflow,
    build_character_generation_v2_spec_inputs,
)
from agents.character_repair import CharacterRepairAgent, DeterministicCharacterRepairModel
from character_intelligence.context.assembler import assemble_character_planning_context_v2
from character_intelligence.context.schema import ContextAssemblyLimits
from character_intelligence.intent import (
    build_organization_directory,
    parse_character_design_intent,
    validate_semantic_intent,
)
from character_intelligence.planner.character_plan import CharacterDesignPlan
from web.mappers.character_generation import to_character_generation_response
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.character_generation_v2_production import (
    DEFAULT_NEW_DESIGN_FIELDS,
    CharacterGenerationApplication,
)


def _synthetic_factions() -> dict[str, dict[str, Any]]:
    return {
        "faction_demo_001": {
            "id": "faction_demo_001",
            "name": "示例城市应急局",
            "short_name": "市应急局",
            "importance": {"tier": "high", "priority_rank": 1, "roster_role": "core_action"},
            "internal_structure": {
                "direct_units": [
                    {
                        "id": "faction_demo_001_unit_001",
                        "name": "示例应急处置支队",
                        "short_name": "先遣支队",
                        "mobile_teams": [
                            {"id": "team_1", "name": "突破处置队"},
                            {"id": "team_2", "name": "速反分队"},
                        ],
                    }
                ]
            },
            "core_function": {"description": "负责高风险现场应急处置与实体压制。"},
        },
        "faction_demo_002": {
            "id": "faction_demo_002",
            "name": "示例市民合作社",
            "short_name": "合作社",
            "importance": {"tier": "low", "priority_rank": 9, "roster_role": "utility_hub"},
            "core_function": {"description": "负责日常物资供应。"},
        },
    }


@dataclass
class _SyntheticResolver:
    factions: dict[str, dict[str, Any]]
    characters: dict[str, dict[str, Any]] = field(default_factory=dict)
    lore: dict[str, dict[str, Any]] = field(default_factory=dict)
    projects: dict[str, dict[str, Any]] = field(default_factory=dict)
    cases: dict[str, dict[str, Any]] = field(default_factory=dict)
    incidents: dict[str, dict[str, Any]] = field(default_factory=dict)


class _SemanticFlowModel:
    """Fake model emitting optional resolved_intent alongside Concept Search."""

    def __init__(self, resolved_intent: dict[str, Any] | None) -> None:
        self.resolved_intent = resolved_intent
        self.calls: list[str] = []
        self.prompts: list[AgentPrompt] = []
        self.seen_generator_payload: dict[str, Any] | None = None
        self.seen_planner_payload: dict[str, Any] | None = None

    def generate(self, prompt: AgentPrompt) -> ModelTurn:
        self.calls.append(prompt.response_format)
        self.prompts.append(prompt)
        if prompt.response_format == "character_concept_search":
            output: dict[str, Any] = {
                "concepts": [
                    {
                        "concept_id": "concept_a",
                        "one_line_identity": "突破处置队一线突击手，习惯抢先破开危险封锁口。",
                        "dramatic_axis": "在严格指令与抢秒救场之间押注。",
                        "character_contradiction": "嘴上嫌流程慢，真出事却最先扛住防线。",
                        "player_hook": "高速近战破阵的爽快进攻节奏。",
                        "relationship_axis": "与严谨的现场指挥官彼此较劲又托付后背。",
                        "gameplay_fantasy": "持续前台高机动压制与破甲斩击。",
                        "bias_rule": "破开过的封锁口在短时间内更难被重新封死。",
                        "visual_anchor": "短款高领机能外套配反光警示线条与概念重刃。",
                        "differentiation_basis": ["直爽果断的一线强攻风格"],
                        "major_risk": "需避免沦为单调莽撞人设。",
                    },
                    {
                        "concept_id": "concept_b",
                        "one_line_identity": "速反分队侦察尖兵，以高精度高频突刺打开战局。",
                        "dramatic_axis": "在独狼直觉与团队节拍间磨合。",
                        "character_contradiction": "总爱提前单骑突入，却记得每个队友的习惯。",
                        "player_hook": "灵巧穿梭与短窗爆发收割。",
                        "relationship_axis": "和后勤技师互相吐槽装备损耗。",
                        "gameplay_fantasy": "贴身追击与迅捷连段输出。",
                        "bias_rule": "记住的队友习惯会在她抢先突入时给出更清楚的方向感。",
                        "visual_anchor": "利落露肩战术背心与双段折叠光刃。",
                        "differentiation_basis": ["强调速度与节奏感的轻甲突袭"],
                        "major_risk": "需区分于纯潜行角色。",
                    },
                    {
                        "concept_id": "concept_c",
                        "one_line_identity": "先遣支队重装突破手，擅长强行改写险境节奏。",
                        "dramatic_axis": "在保全装备与正面硬刚之间取舍。",
                        "character_contradiction": "平时极度爱惜球鞋，开战却第一个冲进泥水。",
                        "player_hook": "厚重蓄力一击定音的打击感。",
                        "relationship_axis": "被新队员当成最靠谱的前辈。",
                        "gameplay_fantasy": "正面硬撼并打出高额范围终结。",
                        "bias_rule": "被他亲手护住的器物在受冲击时更不容易散架。",
                        "visual_anchor": "街头冲锋夹克与悬浮重型定锚锤。",
                        "differentiation_basis": ["重击压迫感与明快都市反差"],
                        "major_risk": "需避免笨重迟缓。",
                    },
                ]
            }
            if self.resolved_intent is not None:
                output["resolved_intent"] = self.resolved_intent
            return ModelTurn(text="", structured_output=output)
        if prompt.response_format == "character_concept_selection":
            return ModelTurn(
                text="",
                structured_output={
                    "selected_concept_id": "concept_a",
                    "selection_reasons": ["高度贴合高机动一线强攻定位。"],
                },
            )
        if prompt.response_format == "character_planner_proposal":
            self.seen_planner_payload = dict(prompt.authoring_payload or {})
            return ModelTurn(
                text="",
                structured_output={
                    "narrative_role": {"dramatic_function": "先遣支队一线突破尖刀。"},
                    "character_core": {"surface_impression": "利落带劲的青年突击手。"},
                    "gameplay_identity": {"gameplay_fantasy": "持续高压近战输出。"},
                    "visual_identity": {"silhouette_direction": "利落机能短装与概念武装。"},
                    "character_naming": {
                        "proposal_version": "naming_proposal_v2",
                        "candidates": [
                            {"name": "许燃", "identity_kind": "PERSONAL_NAME", "identity_rationale": "自然上口的个人姓名。", "form": "中文双字名", "tradeoffs": "简短利落"},
                            {"name": "唐锐", "identity_kind": "PERSONAL_NAME", "identity_rationale": "干脆直接的姓名。", "form": "中文双字名", "tradeoffs": "偏锋利"},
                            {"name": "赤隼", "identity_kind": "CODENAME", "identity_rationale": "行动呼号。", "form": "中文代号", "tradeoffs": "呼号感强"},
                        ],
                        "selected_candidate_index": 1,
                        "selection_rationale": "自然上口且辨识度清晰。",
                        "rejected_candidates": [],
                    },
                },
            )
        if prompt.response_format == "character_draft_proposal_v1":
            self.seen_generator_payload = dict(prompt.authoring_payload or {})
            return ModelTurn(
                text="",
                structured_output={
                    "proposal_version": "character_draft_proposal_v1",
                    "name": "许燃",
                    "occupation": "先遣支队突破处置队一线突击手",
                    "social_role": "总抢在最前排撕开异常封锁口的现场尖刀。",
                    "design_pitch": "利落果敢的都市突击主攻手，用反常规重刃打出干脆利落的正面压制。",
                    "personality": ["行动果断", "护短讲义气"],
                    "background": "加入示例城市应急局先遣支队后，长期负责高风险突破处置任务。",
                    "story_hook": "在一次封锁口突围行动中率先撞破异常屏障，从此成为小队公认的开路锋矢。",
                    "ability_concept": "通过短瞬动能偏转将正面冲击化为推进惯性，连续释放高强度斩击，但每次过载后需要短暂换气收势。",
                    "knowledge_scope": "熟悉支队现场处置规程与高危封控点战术路线。",
                    "relationship_ideas": ["与支队指挥官在行动节奏上常有争执却彼此信任。"],
                    "visual_direction": "深炭黑短款高领机能夹克配高饱和橘色织带，高马尾利落干练。",
                    "legal_age_status": "unknown",
                    "weapon_design": {
                        "name": "破界楔",
                        "category": "概念折叠重刃",
                        "physical_form": "可分段展开的哑光黑银重型斩楔",
                        "operation": "借突进惯性甩开刃体进行斩切与回拉",
                        "combat_expression": "高速贴身连斩后以重劈撕开防线",
                        "confirmed_special_properties": "刃脊在高速挥动时会短暂亮起灼白边界线",
                        "character_fit": "呼应她抢先破局、干脆利落的一线风格",
                        "limitations": "展开重劈后有短暂回收硬直，无法无限连发",
                    },
                },
            )
        raise AssertionError(f"Unexpected response_format: {prompt.response_format}")


def _build_workflow_app(
    model: _SemanticFlowModel,
    *,
    generator_model: Any | None = None,
) -> CharacterGenerationApplication:
    factions = _synthetic_factions()
    resolver = _SyntheticResolver(
        factions=factions,
        characters={
            "char_demo_001": {
                "id": "char_demo_001",
                "name": {"display_name": "沈策"},
                "affiliation": {"faction_id": "faction_demo_001"},
                "gameplay": {"playable": True, "rarity": "S"},
                "combat": {"tentative_role": "defense"},
                "basic_profile": {"occupation": "先遣支队指挥官"},
            }
        },
    )
    relationships = (
        {
            "relation_id": "rel_demo_001",
            "source_entity_id": "char_demo_001",
            "target_entity_id": "faction_demo_001",
            "relation_type": "member_of",
            "description": "示例角色隶属示例城市应急局。",
        },
    )

    def assemble_from_intent(request: CharacterDesignRequest, intent):
        plan = CharacterDesignPlan.from_intent(intent, factions=factions)
        return assemble_character_planning_context_v2(
            plan,
            request=request.to_dict(),
            resolver=resolver,
            relationships=relationships,
            snapshot_id=f"test-snapshot:{request.request_id}",
        )

    def build_context(request: CharacterDesignRequest):
        intent_text = "\n".join((request.brief, *request.hard_constraints))
        parsed = parse_character_design_intent(intent_text, factions=factions)
        return assemble_from_intent(request, parsed)

    workflow = CharacterGenerationV2Workflow(
        model=model,
        context_builder=build_context,
        spec_inputs_provider=build_character_generation_v2_spec_inputs,
        generator_model=generator_model,
        authoring_guideline={
            "id": "AUTHORING-GUIDELINE-001",
            "classification": "AUTHORING_GUIDELINE",
            "text": "Keep world rules strict and local expression vivid.",
        },
        proposal_mode=True,
        factions=factions,
        context_rebinder=assemble_from_intent,
    )
    return CharacterGenerationApplication(
        generation_mode="live",
        # Live proposal mapping is under test. The optional repair seam must
        # not construct a real provider from this machine's environment.
        repair_agent=CharacterRepairAgent(DeterministicCharacterRepairModel()),
        environment={},
        default_new_design_fields=DEFAULT_NEW_DESIGN_FIELDS,
        v2_workflow=workflow,
    )


def test_accepts_valid_intent_values_from_runtime_directory() -> None:
    result = validate_semantic_intent(
        {
            "requested_affiliation_id": "faction_example",
            "requested_sub_unit": "快速行动分队",
            "playable": True,
            "rarity": "A",
            "legal_age_status": "adult",
            "gender_requirement": {"required_value": "female", "forbidden_values": []},
            "combat_role_profile": {"primary_role": "support", "secondary_roles": ["control"]},
            "forbidden_patterns": ["避免模板化职业"],
        },
        {"faction_example": {"name": "示例组织"}},
    )
    assert result.affiliation_id == "faction_example"
    assert result.sub_unit == "快速行动分队"
    assert (result.playable, result.rarity, result.legal_age_status) == (True, "A", "adult")
    assert result.combat_role_profile is not None
    assert result.combat_role_profile.primary_role == "support"
    assert result.diagnostics == ()


def test_normalizes_gender_strings_and_nullable_mapping_defaults() -> None:
    expected = {
        "female": {"required_value": "female", "forbidden_values": [], "remain_unspecified": False},
        "女性": {"required_value": "female", "forbidden_values": [], "remain_unspecified": False},
        "male": {"required_value": "male", "forbidden_values": [], "remain_unspecified": False},
        "男性": {"required_value": "male", "forbidden_values": [], "remain_unspecified": False},
        "unspecified": {"required_value": None, "forbidden_values": [], "remain_unspecified": True},
        "unknown": {"required_value": None, "forbidden_values": [], "remain_unspecified": True},
        "undetermined": {"required_value": None, "forbidden_values": [], "remain_unspecified": True},
        "未指定": {"required_value": None, "forbidden_values": [], "remain_unspecified": True},
        "未定": {"required_value": None, "forbidden_values": [], "remain_unspecified": True},
        "未知": {"required_value": None, "forbidden_values": [], "remain_unspecified": True},
    }

    for value, normalized in expected.items():
        result = validate_semantic_intent({"gender_requirement": value}, {})
        assert result.gender_requirement == normalized
        assert "INVALID_GENDER_REQUIREMENT" not in result.diagnostics

    nullable_defaults = validate_semantic_intent(
        {
            "gender_requirement": {
                "required_value": "female",
                "forbidden_values": None,
                "remain_unspecified": None,
            }
        },
        {},
    )
    assert nullable_defaults.gender_requirement == expected["female"]
    assert nullable_defaults.diagnostics == ()

    absent = validate_semantic_intent({}, {})
    assert absent.gender_requirement is None
    assert absent.diagnostics == ()

    invalid = validate_semantic_intent({"gender_requirement": "nonbinary"}, {})
    assert invalid.gender_requirement is None
    assert invalid.diagnostics == ("INVALID_GENDER_REQUIREMENT",)


def test_rejects_hallucinated_id_and_invalid_enums() -> None:
    result = validate_semantic_intent(
        {"requested_affiliation_id": "faction_missing", "rarity": "SSR", "playable": 1},
        {"faction_example": {}},
    )
    assert result.affiliation_id is None
    assert result.rarity is None
    assert result.playable is None
    assert set(result.diagnostics) == {"INVALID_AFFILIATION_ID", "INVALID_RARITY", "INVALID_PLAYABLE"}


def test_organization_directory_and_context_limits_expose_mobile_teams() -> None:
    factions = _synthetic_factions()
    directory = build_organization_directory(factions)
    assert directory[0]["faction_id"] == "faction_demo_001"
    assert "先遣支队" in directory[0]["sub_units"]
    assert "突破处置队" in directory[0]["sub_units"]
    assert ContextAssemblyLimits().max_canon_items == 96

    resolver = _SyntheticResolver(factions=factions)
    plan = CharacterDesignPlan.from_intent(parse_character_design_intent("设计新角色", factions=factions), factions=factions)
    ctx = assemble_character_planning_context_v2(plan, resolver=resolver, snapshot_id="snap:1")
    first_summary = ctx.canon[0].summary or ""
    assert "先遣支队" in first_summary
    assert "突破处置队" in first_summary


def test_live_semantic_intent_rebinds_context_and_propagates_metadata_in_four_calls() -> None:
    model = _SemanticFlowModel(
        resolved_intent={
            "requested_affiliation_id": "faction_demo_001",
            "requested_sub_unit": "先遣支队·突破处置队",
            "playable": True,
            "rarity": "A",
            "legal_age_status": "adult",
            "gender_requirement": {
                "required_value": "女性",
                "forbidden_values": [],
                "remain_unspecified": False,
            },
            "combat_role_profile": {"primary_role": "main_dps", "secondary_roles": []},
            "forbidden_patterns": ["避免反光马甲工具人"],
        }
    )
    app = _build_workflow_app(model)
    payload = CharacterGenerationRequestDTO(
        # Deliberately uses phrasing legacy regex misses for affiliation/rarity/adult/gender.
        brief="归属组织：示例城市应急局直属「先遣支队」，女性、成年人、A 级、可玩主C。",
        request_id="req_semantic_live_001",
    )
    app.recent_concept_batches = lambda brief: (("历史候选片段",),) if brief == payload.brief else ()
    result = app.generate(payload)
    response = to_character_generation_response(payload, result)
    assert response.audit["naming_design"] == result.naming_design.to_dict()
    assert len(response.audit["naming_design"]["candidates"]) >= 3
    # History stays a persistence query; it is no longer injected as an
    # exclusion list into Concept Search, Selector or Planner.
    for prompt in model.prompts:
        assert "历史候选片段" not in str(prompt.authoring_payload)
        assert "历史候选片段" not in (prompt.shared_system_prefix or "")

    # Zero extra LLM calls: still exactly 4 stages.
    assert model.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert response.proposal.faction_id == "faction_demo_001"
    assert response.proposal.playable is True
    assert response.proposal.rarity == "A"
    assert response.proposal.legal_age_status == "adult"
    assert response.proposal.gender == "female"
    assert response.proposal.combat_role_profile.primary_role == "main_dps"
    assert response.audit["semantic_intent_resolution"]["requested_sub_unit"] == "先遣支队·突破处置队"
    assert model.seen_generator_payload is not None
    assert model.seen_generator_payload["spec"]["requested_affiliation_id"] == "faction_demo_001"
    assert model.seen_generator_payload["spec"]["requested_sub_unit"] == "先遣支队·突破处置队"


def test_generator_model_override_is_used_only_for_the_generator_stage() -> None:
    planning_model = _SemanticFlowModel(resolved_intent=None)

    class _AuditedGeneratorModel:
        def __init__(self) -> None:
            self.delegate = _SemanticFlowModel(resolved_intent=None)
            self.calls: list[str] = []

        def generate(self, prompt: AgentPrompt) -> ModelTurn:
            self.calls.append(prompt.response_format)
            turn = self.delegate.generate(prompt)
            audit = ModelInvocationAudit(
                session_id=prompt.session_id,
                turn_number=prompt.turn_number,
                provider="deepseek",
                model="deepseek-flash",
                outcome="success",
                latency_ms=1.0,
                retry_count=0,
                purpose=prompt.invocation_purpose,
            )
            return replace(turn, invocation=audit)

    generator_model = _AuditedGeneratorModel()
    app = _build_workflow_app(planning_model, generator_model=generator_model)

    payload = CharacterGenerationRequestDTO(
        brief="设计一名新的可玩角色。",
        request_id="req_separate_generator_model_001",
    )
    result = app.generate(payload)
    response = to_character_generation_response(payload, result)

    assert planning_model.calls == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
    ]
    assert generator_model.calls == ["character_draft_proposal_v1"]
    assert planning_model.seen_generator_payload is None
    assert generator_model.delegate.seen_generator_payload is not None
    assert [(item.provider, item.model, item.purpose) for item in response.model_invocations] == [
        ("deepseek", "deepseek-flash", "generation")
    ]
    assert result.generator_result.proposal is not None


def test_direction_switch_preserves_resolved_intent_without_rerunning_search() -> None:
    initial_model = _SemanticFlowModel(
        resolved_intent={
            "requested_affiliation_id": "faction_demo_001",
            "requested_sub_unit": "先遣支队",
            "playable": True,
            "rarity": "A",
            "legal_age_status": "adult",
            "gender_requirement": {"required_value": "female", "forbidden_values": [], "remain_unspecified": False},
            "combat_role_profile": {"primary_role": "main_dps", "secondary_roles": []},
            "forbidden_patterns": [],
        }
    )
    app = _build_workflow_app(initial_model)
    first_payload = CharacterGenerationRequestDTO(
        brief="归属组织：示例城市应急局直属「先遣支队」，女性、成年人、A 级、可玩主C。",
        request_id="req_semantic_switch_001",
    )
    first_response = to_character_generation_response(first_payload, app.generate(first_payload))

    switch_model = _SemanticFlowModel(resolved_intent=None)
    switch_app = _build_workflow_app(switch_model)
    switch_app.recent_concept_batches = lambda brief: pytest.fail("switch must not query recent batches")
    switch_payload = CharacterGenerationRequestDTO(
        brief=first_payload.brief,
        request_id="req_semantic_switch_002",
        selected_concept_seed=first_response.concept_candidates[1],
        concept_candidates=first_response.concept_candidates,
        resolved_intent=first_response.audit["semantic_intent_resolution"],
    )
    switch_response = to_character_generation_response(switch_payload, switch_app.generate(switch_payload))

    assert switch_model.calls == ["character_planner_proposal", "character_draft_proposal_v1"]
    assert switch_response.proposal.faction_id == "faction_demo_001"
    assert switch_response.proposal.playable is True
    assert switch_response.proposal.rarity == "A"
    assert switch_response.proposal.legal_age_status == "adult"


def test_hallucinated_affiliation_is_filtered_and_reported_as_validator_warning() -> None:
    model = _SemanticFlowModel(
        resolved_intent={
            "requested_affiliation_id": "faction_does_not_exist",
            "playable": True,
            "rarity": "S",
            "legal_age_status": "adult",
        }
    )
    app = _build_workflow_app(model)
    payload = CharacterGenerationRequestDTO(
        brief="设计一名神秘组织成员，成年、S 级、可玩。",
        request_id="req_semantic_invalid_001",
    )
    response = to_character_generation_response(payload, app.generate(payload))
    assert response.proposal.faction_id is None
    assert response.proposal.playable is True
    assert response.proposal.rarity == "S"
    assert any(
        item.name == "semantic_intent_resolution" and item.code == "INVALID_AFFILIATION_ID"
        for item in response.validators
    )
