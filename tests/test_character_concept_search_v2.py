from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agents import LiveLLMAdapter, ModelTurn, ProviderCompletion, ScriptedAgentModel
from character_intelligence.context import assemble_character_planning_context_v2
from character_intelligence.context.schema import (
    ContextAuthority,
    ReferencePrecedentContext,
    RelationshipContextItem,
)
from character_intelligence.generator_v2 import (
    CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
    _with_authoring_guideline,
)
from character_intelligence.intent import CharacterDesignIntent
from character_intelligence.planner import (
    CONCEPT_SEARCH_SYSTEM_CONTRACT,
    CONCEPT_SELECTION_SYSTEM_CONTRACT,
    CharacterConceptSeedStatus,
    CharacterConceptSeedV2,
    CharacterConceptSelectionV2,
    CharacterConceptV2Error,
    CharacterDesignPlan,
    CharacterPlanningV2Phase4Result,
    build_character_concept_search_schema,
    build_concept_search_prompt,
    build_concept_selector_prompt,
    run_character_planning_v2_phase4,
    run_concept_search_v2,
    run_concept_selector_v2,
    validate_character_concept_search_response,
    validate_concept_seed_set,
)
from character_intelligence.planner.character_plan_v2 import CharacterPlanV2Source
from character_intelligence.planner.character_planner_v2 import (
    PLANNER_V1_SYSTEM_CONTRACT,
    build_character_planner_prompt,
)
from character_intelligence.planner.concept_search_v2 import (
    run_concept_search_with_bounded_resample,
)
from character_intelligence.taste_guard import ORIGIN_CONVERGENCE_RULE
from combat_semantics import CombatRoleProfile


class _QueuedProviderClient:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, object]] = []

    def complete(self, **request: object) -> ProviderCompletion:
        self.requests.append(request)
        return ProviderCompletion(
            text=json.dumps(self.responses.pop(0), ensure_ascii=False)
        )


def _context(*, world_ability_canon: tuple[str, ...] = ()):
    profile = CombatRoleProfile(primary_role="support", secondary_roles=("control",))
    plan = CharacterDesignPlan.from_intent(
        CharacterDesignIntent(
            raw_request="设计一个冷静但不冷漠的辅助角色",
            combat_role_profile=profile,
        )
    )
    return assemble_character_planning_context_v2(
        plan,
        request={
            "request_id": "concept_search_test_001",
            "hard_constraints": ["faction=faction_005"],
            "soft_preferences": ["冷静但不冷漠"],
            "desired_connections": ["character_001"],
            "combat_role_profile": profile.to_dict(),
        },
        canon_records={
            "character_001": {
                "id": "character_001",
                "name": {"display_name": "Existing Ally"},
            }
        },
        project_roster_records=(
            {"id": "character_001", "name": {"display_name": "Existing Ally"}},
        ),
        combat_role_profiles={"character_001": profile},
        world_ability_canon=world_ability_canon,
    )


def _seed(concept_id: str, index: int) -> dict[str, object]:
    return {
        "concept_id": concept_id,
        "one_line_identity": f"Direction {index} identity.",
        "dramatic_axis": f"Direction {index} must choose between duty and trust.",
        "character_contradiction": f"Direction {index} seeks control while fearing dependence.",
        "player_hook": f"Direction {index} invites the player to test a guarded promise.",
        "relationship_axis": f"Direction {index} builds tension through different risk tolerances.",
        "gameplay_fantasy": f"Direction {index} protects allies during a short response window.",
        "bias_rule": (
            f"Direction {index} bias: items this character has personally put in order "
            "resist being disturbed while the character stays within sight of them."
        ),
        "visual_anchor": f"Direction {index} uses a clear asymmetrical silhouette.",
        "differentiation_basis": [f"Direction {index} is grounded in a different source of pressure."],
        "major_risk": f"Direction {index} could become too familiar if its contradiction is not sharpened.",
    }


def _seeds() -> tuple[CharacterConceptSeedV2, ...]:
    return tuple(
        CharacterConceptSeedV2.from_provider_mapping(_seed(f"concept_{index}", index))
        for index in range(1, 4)
    )


def test_authoring_prompts_follow_organization_ecology_without_global_style_bans() -> None:
    context = _context()
    search_prompt = build_concept_search_prompt(context)
    planner_prompt = build_character_planner_prompt(context)
    generator_contract = _with_authoring_guideline("base contract", "test guideline")
    combined_prompts = "\n".join(
        (
            CONCEPT_SEARCH_SYSTEM_CONTRACT,
            CONCEPT_SELECTION_SYSTEM_CONTRACT,
            PLANNER_V1_SYSTEM_CONTRACT,
            planner_prompt.system_contract,
            generator_contract,
            json.dumps(search_prompt.authoring_payload, ensure_ascii=False),
        )
    )

    for required_phrase in (
        "generation_note",
        "avoid_default_roles",
        "authoritative_canon",
        "target organization's social level",
        "redesigned uniform",
        "formalwear",
        "streetwear",
        "calmness",
        "restraint",
        "generic workwear",
        "literal survey or inspection instruments",
        "institutional daily-life contrast",
        "private preference",
    ):
        assert required_phrase.casefold() in combined_prompts.casefold()

    for obsolete_bias in (
        "generic grassroots labor",
        "禁止三套清一色商务西装",
        "禁止全员都是冷静克制",
        "dull office-suit/trench-coat clichés",
        "plain office-blazer/trench-coat outfits",
        "haggling",
        "shirking paperwork",
        "讨价还价、躲避文书",
        "lazy schemer",
        "never three earnest, stoic duty-bound workers",
    ):
        assert obsolete_bias not in combined_prompts


def test_selector_receives_role_even_without_explicit_hard_constraints() -> None:
    def payload(role):
        intent = CharacterDesignIntent(
            raw_request="设计前线角色", playable=True, rarity_tier="A",
            combat_role_profile=CombatRoleProfile(primary_role=role),
            forbidden_patterns=("无代价",), requested_sub_unit="观察组",
        )
        context = assemble_character_planning_context_v2(CharacterDesignPlan.from_intent(intent))
        prompt = build_concept_selector_prompt(context, _seeds())
        return json.loads(LiveLLMAdapter._provider_messages(prompt)[1]["content"])

    main = payload("main_dps")
    assert main != payload("support")
    target = main["selection_requirements"]
    assert target["combat_role_profile"]["primary_role"] == "main_dps"
    assert target["playable"] is True and target["rarity_tier"] == "A"
    assert target["requested_sub_unit"] == "观察组"
    assert target["forbidden_patterns"] == ["无代价"]
    assert "major_risk" in main["candidate_seeds"][0]


def test_repeated_bias_retries_once_even_with_different_jobs_and_clear_third() -> None:
    repeated = _search_output()
    for seed in repeated["concepts"][:2]:
        seed["bias_rule"] = "每次松手，上一道轨迹会再走一遍，触地消失。"
    model = ScriptedAgentModel([ModelTurn(structured_output=out) for out in (repeated, _search_output())])
    result = run_concept_search_with_bounded_resample(_context(), model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 2
    assert result.seeds == _seeds()
    feedback = model.prompts[1].authoring_payload["resample_feedback"]
    assert feedback["reason"] == "SLOP.SET_BIAS_RULE_REPETITION"
    assert not feedback["candidates"][2]["findings"]


def test_person_first_prompt_does_not_prescribe_an_origin_menu() -> None:
    context = _context()
    shared = build_concept_search_prompt(context).shared_system_prefix
    assert shared == build_character_planner_prompt(context).shared_system_prefix
    for rules in (shared, CONCEPT_SEARCH_SYSTEM_CONTRACT):
        assert "行业世家" not in rules
        assert "家族传承" not in rules
    for rules in (shared, CONCEPT_SEARCH_SYSTEM_CONTRACT, PLANNER_V1_SYSTEM_CONTRACT):
        assert "绝非默认或兜底" in rules
    assert "可以共享成长背景" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "卡池立绘" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "舞台技师" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "退役运动员" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "顾问头衔" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "至少 2 个" in PLANNER_V1_SYSTEM_CONTRACT
    assert "允许 0 个传统中文姓氏姓名" in PLANNER_V1_SYSTEM_CONTRACT
    assert "无需额外编造法定真名" in PLANNER_V1_SYSTEM_CONTRACT
    assert "命名候选是同一身份的备选方案" in PLANNER_V1_SYSTEM_CONTRACT
    assert "禁止在正文中复用未选中的命名候选" in PLANNER_V1_SYSTEM_CONTRACT
    assert "卡池中第一眼" in PLANNER_V1_SYSTEM_CONTRACT
    assert "熟人当面叫她" in PLANNER_V1_SYSTEM_CONTRACT
    assert "generation_note 明确锁定出身" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "never the default or fallback" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT


def test_ensemble_examples_prioritize_social_choices_and_naming_use_without_private_records() -> None:
    record = {
        "id": "synthetic", "name": {"display_name": "小满", "common_address": "满姐", "legal_name": "omitted-legal"},
        "name_design": {"strategy": ["nickname_evolution"], "public_identity_connection": "剧团的节目单沿用旧称",
                        "design_notes": "omitted-notes"},
        "weapon_design": {"name": "回旋", "form": "悬浮的银色音环"},
        "character_hook": {"first_impression": "职业介绍", "memorable_contrast": "怕被认出还偷偷给老友留第一排"},
        "narrative": {"personal_conflict": "想被理解又怕熟人看见"},
        "naming_review": {"transformation": "同学喊出的昵称成了剧团署名", "reference": "omitted-reference"},
        "life": {"hobbies": ["给流浪猫画肖像"],
                 "social_connections": [{"description": "同桌每年都假装没认出她", "target_character_id": "omitted-id"}]},
    }
    context = assemble_character_planning_context_v2(
        CharacterDesignPlan.from_intent(CharacterDesignIntent(raw_request="设计角色")), project_roster_records=[record],
    )
    prefix = build_concept_search_prompt(context).shared_system_prefix
    assert prefix == build_character_planner_prompt(context).shared_system_prefix
    actor = json.loads(prefix.removeprefix("STATIC_PROJECT_CONTEXT_JSON:\n").split("\n\n", 1)[0])["project_roster_evidence"]["characters"][0]
    # first_impression is the leading presence cue; the "A, yet B" contrast is no
    # longer projected first, and private quirks stay out of the shared prefix.
    assert actor["presence"] == "职业介绍"
    assert actor["contrast"] == "怕被认出还偷偷给老友留第一排"
    assert "lived_scenes" not in actor
    assert "private_interest" not in actor
    assert "relationship_moment" not in actor
    assert actor["naming"] == {
        "methods": ["nickname_evolution"], "address": "满姐",
        "transformation": "同学喊出的昵称成了剧团署名",
    }
    assert "omitted-" not in prefix


def test_showcase_is_bounded_and_preserves_other_names_and_lore():
    records = [
        {"id": f"fixture_{index}", "name": {"display_name": f"原型{index}"},
         "personality": {"surface_traits": ["坦荡"]},
         "character_hook": {"first_impression": "舞台剪影", "memorable_contrast": "秘密" * (index + 1)},
         "weapon_design": {"name": "月轮", "form": "折叠成银环", "character_connection": "无关说明"}}
        for index in range(8)
    ]
    context = assemble_character_planning_context_v2(
        CharacterDesignPlan.from_intent(CharacterDesignIntent(raw_request="设计角色")),
        project_roster_records=records,
        canon_records={"lore_demo": {"title": "夜行", "statement": "夜间通行须有许可。", "sensitivity": "public"}},
    )
    prefix = build_concept_search_prompt(context).shared_system_prefix
    assert prefix == build_character_planner_prompt(context).shared_system_prefix
    static = json.loads(prefix.removeprefix("STATIC_PROJECT_CONTEXT_JSON:\n").split("\n\n", 1)[0])
    roster = static["project_roster_evidence"]["characters"]
    assert len(roster) == 8
    assert all("折叠成银环" in item["signature_medium"] for item in roster[:6])
    assert all(set(item) == {"character_id", "name", "identity_anchor"} for item in roster[6:])
    assert "夜间通行须有许可。" in static["authoritative_canon"]["lore_by_id"]["lore_demo"]


def _search_output() -> dict[str, object]:
    return {"concepts": [_seed(f"concept_{index}", index) for index in range(1, 4)]}


def _converged_output(field: str = "player_hook"):
    seeds = [_seed(f"concept_{index}", index) for index in range(1, 4)]
    for seed, origin in zip(seeds[:2], ("从街区被临时收编", "靠打零工为生，后来加入团队"), strict=True):
        seed[field] = [origin] if field == "differentiation_basis" else origin
    return {"concepts": seeds}


def test_three_plain_shells_spend_one_retry_then_accept_styled_batch():
    initial = _search_output()
    for seed, shell in zip(initial["concepts"], (
        "烧痕工装配烟屑和旧改锥", "退役射手的作训外套与磨白腕带", "儿童贴纸配安全哨",
    ), strict=True):
        seed["visual_anchor"] = shell
    model = ScriptedAgentModel([ModelTurn(structured_output=x) for x in (initial, _search_output())])
    result = run_concept_search_with_bounded_resample(_context(), model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 2
    assert result.seeds == _seeds()
    feedback = model.prompts[1].authoring_payload["resample_feedback"]
    assert all("SLOP.BLUECOLLAR_WORKWEAR_SHELL" in str(row["findings"]) for row in feedback["candidates"])


@pytest.mark.parametrize("field", [
    "one_line_identity", "dramatic_axis", "player_hook", "character_contradiction",
    "differentiation_basis", "relationship_axis",
])
def test_two_shared_origins_alone_trigger_one_search_retry(field) -> None:
    repeated = _converged_output(field)
    model = ScriptedAgentModel([ModelTurn(structured_output=out) for out in (repeated, _search_output())])
    result = run_concept_search_with_bounded_resample(_context(), model)
    assert len(model.prompts) == result.diagnostics.logical_invocation_count == 2
    feedback = model.prompts[1].authoring_payload["resample_feedback"]
    assert feedback["reason"] == ORIGIN_CONVERGENCE_RULE
    assert feedback["candidates"][2]["findings"] == []
    assert result.seeds == _seeds()
    assert model.prompts[0].shared_system_prefix == model.prompts[1].shared_system_prefix


def test_repeated_origin_retries_only_once_and_reaches_selector() -> None:
    model = ScriptedAgentModel([ModelTurn(structured_output=_converged_output()) for _ in range(2)])
    result = run_concept_search_with_bounded_resample(_context(), model)
    assert len(model.prompts) == result.diagnostics.logical_invocation_count == 2
    prompt = build_concept_selector_prompt(_context(), result.seeds)
    reports = prompt.authoring_payload["seed_taste_diagnostics"]
    for key in ("concept_1", "concept_2"):
        assert reports[key]["status"] == "RESAMPLE_RECOMMENDED"
        assert ORIGIN_CONVERGENCE_RULE in reports[key]["triggered_rules"]
    assert reports["concept_3"]["status"] == "CLEAR"


def test_one_origin_and_optional_neighborhood_scenes_do_not_spend_a_retry() -> None:
    output = _converged_output()
    output["concepts"][1]["player_hook"] = "她接到来自街区的求助，带着旧同事去看望朋友。"
    output["concepts"][1]["relationship_axis"] = "与草根出身的搭档相互欣赏。"
    output["concepts"][2]["character_contradiction"] = "非草根出身，在街区值勤。"
    model = ScriptedAgentModel([ModelTurn(structured_output=output)])
    result = run_concept_search_with_bounded_resample(_context(), model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 1


def test_newly_resolved_faction_lock_is_applied_before_retry() -> None:
    context = assemble_character_planning_context_v2(
        CharacterDesignPlan.from_intent(CharacterDesignIntent(raw_request="设计一名青禾社成员")),
        canon_records={"faction_test": {"name": "青禾社", "importance": {"generation_note": "只招零工出身者"}}},
    )
    output = {**_converged_output(), "resolved_intent": {"requested_affiliation_id": "faction_test"}}
    model = ScriptedAgentModel([ModelTurn(structured_output=output)])
    result = run_concept_search_with_bounded_resample(context, model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 1
    assert result.raw_resolved_intent == output["resolved_intent"]


@pytest.mark.parametrize(("brief", "hard", "note", "calls"), [
    ("请设计一个街区草根出身的角色", [], "", 1),
    ("设计一位新角色", ["零工出身"], "", 1),
    ("设计一位新角色", [], "成员必须是草根出身。", 1),
    ("不要草根出身", [], "成员可以在街区生活。", 2),
    ("不希望三个方案全是街区出身", [], "", 2),
    ("其中一个方向是草根出身", [], "", 2),
    ("可以是草根出身", [], "避免默认零工出身。", 2),
])
def test_only_an_explicit_origin_lock_exempts_the_set(brief, hard, note, calls) -> None:
    plan = CharacterDesignPlan.from_intent(CharacterDesignIntent(
        raw_request=brief, requested_affiliation_id="faction_target",
    ))
    context = assemble_character_planning_context_v2(
        plan, request={"hard_constraints": hard, "soft_preferences": ["街区出身"]},
        canon_records={
            "faction_target": {"importance": {
                "generation_note": note, "avoid_default_roles": ["必须是街区出身的临时工"],
            }},
            "faction_other": {"importance": {"generation_note": "必须是街区出身"}},
        },
    )
    model = ScriptedAgentModel([ModelTurn(structured_output=_converged_output()) for _ in range(calls)])
    result = run_concept_search_with_bounded_resample(context, model)
    assert len(model.prompts) == result.diagnostics.logical_invocation_count == calls
    reports = result.diagnostics.taste_guard_summary
    assert (ORIGIN_CONVERGENCE_RULE in reports["concept_1"]["triggered_rules"]) == (calls == 2)


def test_roster_origin_spectrum_is_aggregate_static_evidence_only() -> None:
    plan = CharacterDesignPlan.from_intent(CharacterDesignIntent(raw_request="角色设计"))
    records = [
        {"id": "a", "geography": {"origin_context": "体系培养，后来跨区调任。原文不可传递。"}},
        {"id": "b", "social_identity": {"education_background": "院校专业培养，大学毕业"}},
        {"id": "c", "background": "家族传承，毕业后跨区调任"},
        {"id": "d", "character_hook": {"first_impression": "在街区生活，常去夜市"}},
        {"id": "e", "background": "并非草根出身"},
        {"id": "f", "social_identity": {"education_background": "接受专项训练"}},
    ]
    context = assemble_character_planning_context_v2(plan, project_roster_records=records)
    snapshot = context.to_dict()
    search = build_concept_search_prompt(context)
    planner = build_character_planner_prompt(context)
    assert search.shared_system_prefix == planner.shared_system_prefix
    static = json.loads(search.shared_system_prefix.removeprefix("STATIC_PROJECT_CONTEXT_JSON:\n").split("\n\n", 1)[0])
    evidence = static["project_roster_evidence"]
    assert evidence["origin_spectrum"] == {
        "体系培养": 1, "院校专业": 1, "家族传承": 1, "外派调任": 2, "未明确": 2, "专业训练": 1,
    }
    assert "原文不可传递" not in search.shared_system_prefix
    assert all(not item.get("identity_anchor") for item in evidence["characters"])
    assert context.roster_coverage.narrative.value == "ABSENT"
    assert not context.overlap_evidence
    assert "origin_spectrum" not in snapshot and snapshot == context.to_dict()


def test_seed_is_thin_immutable_and_planner_proposal_sourced() -> None:
    seed = _seeds()[0]

    assert seed.source is CharacterPlanV2Source.PLANNER_PROPOSAL
    assert seed.status is CharacterConceptSeedStatus.PROPOSED
    assert set(seed.to_provider_dict()) == {
        "concept_id",
        "one_line_identity",
        "dramatic_axis",
        "character_contradiction",
        "player_hook",
        "relationship_axis",
        "gameplay_fantasy",
        "bias_rule",
        "visual_anchor",
        "differentiation_basis",
        "major_risk",
    }
    assert CharacterConceptSeedV2.from_mapping(seed.to_dict()) == seed
    assert json.loads(json.dumps(seed.to_dict())) == seed.to_dict()
    with pytest.raises(Exception):
        seed.concept_id = "changed"  # type: ignore[misc]


def test_search_schema_requires_exactly_three_thin_seeds() -> None:
    schema = build_character_concept_search_schema()

    assert schema["properties"]["concepts"]["minItems"] == 3
    assert schema["properties"]["concepts"]["maxItems"] == 3
    assert set(schema["properties"]["concepts"]["items"]["required"]) == set(
        _seed("x", 0)
    )
    assert "product_roster_positioning" not in schema["properties"]["concepts"]["items"]["properties"]


def test_search_validation_requires_unique_ids_and_three_distinct_axes() -> None:
    assert validate_character_concept_search_response(_search_output()) == _seeds()

    duplicate = _search_output()
    duplicate["concepts"] = [_seed("concept_1", 1), _seed("concept_1", 2), _seed("concept_3", 3)]
    with pytest.raises(CharacterConceptV2Error, match="unique"):
        validate_character_concept_search_response(duplicate)

    insufficient = tuple(
        replace(_seeds()[0], concept_id=f"concept_{index}")
        for index in range(1, 4)
    )
    with pytest.raises(CharacterConceptV2Error, match="diverse"):
        validate_concept_seed_set(insufficient)


def test_prompts_bound_search_and_selection_without_product_or_most_unique_claims() -> None:
    context = _context()
    search_prompt = build_concept_search_prompt(context)
    selector_prompt = build_concept_selector_prompt(context, _seeds())

    assert search_prompt.response_format == "character_concept_search"
    assert search_prompt.authoring_payload["required_concept_count"] == 3
    search_text = json.dumps(search_prompt.authoring_payload, ensure_ascii=False)
    assert "PRODUCT_POSITIONING_UNAVAILABLE" in search_text
    assert "stylistic or adjective variations" in search_prompt.system_contract
    assert selector_prompt.response_format == "character_concept_selection"
    assert search_prompt.request_timeout_seconds == 180.0
    assert selector_prompt.request_timeout_seconds == 180.0
    assert {seed["concept_id"] for seed in selector_prompt.authoring_payload["candidate_seeds"]} == {
        "concept_1",
        "concept_2",
        "concept_3",
    }
    assert "most unique" in selector_prompt.system_contract


def test_search_selector_and_planner_prompts_use_180_second_attempt_timeouts() -> None:
    context = _context()
    prompts = (
        build_concept_search_prompt(context),
        build_concept_selector_prompt(context, _seeds()),
        build_character_planner_prompt(context, selected_concept_seed=_seeds()[0]),
    )

    assert all(prompt.request_timeout_seconds == 180.0 for prompt in prompts)


def test_live_concept_prompts_do_not_inherit_grounded_segments_contract() -> None:
    context = _context()
    prompts = (
        build_concept_search_prompt(context),
        build_concept_selector_prompt(context, _seeds()),
    )

    for prompt in prompts:
        messages = LiveLLMAdapter._provider_messages(prompt)
        system_message = messages[0]["content"]
        user_payload = json.loads(messages[1]["content"])
        assert "task_contract" in user_payload
        assert prompt.system_contract in user_payload["task_contract"]
        assert "OUTPUT CONTRACT" in user_payload["task_contract"]
        assert "response_schema" in user_payload
        if prompt.response_format == "character_concept_search":
            assert "STATIC_PROJECT_CONTEXT_JSON:" in system_message
            assert "resolved_intent" in user_payload["task_contract"]
        else:
            assert "Selector" in system_message
            assert len(system_message) < 250
        assert "root JSON object" not in system_message
        assert "grounded-response `segments` envelope" not in user_payload["task_contract"]
        assert "non-empty `segments` array" not in system_message


def test_provider_messages_share_static_prefix_and_selector_stays_compact() -> None:
    base = _context()
    from character_intelligence.context.assembler import summarize_naming_rules

    naming_summary = summarize_naming_rules(
        {
            "naming_strategy": {
                "allowed": ["natural_naming", "sound_design", "nickname_evolution"]
            },
            "review": {"required_checks": ["synthetic checks"]},
        }
    )
    roster = tuple(
        replace(
            base.roster[0],
            character_id=f"character_{index:03}",
            display_name=f"合成角色{index}",
            personality=(f"性格锚点{index}", f"第二性格{index}"),
            narrative=(f"身份背景{index}",),
            lived_scenes=(f"日常场景{index}",),
            signature_medium=(f"招牌媒介{index}",),
        )
        for index in range(13)
    )
    canon = tuple(
        replace(
            base.canon[0],
            entity_id=f"faction_{index:03}",
            entity_type="lore" if index >= 10 else "faction",
            display_name=f"合成条目{index}",
            summary=(
                f"关联 faction_005 的权威摘要{index}"
                if index % 3 == 0
                else f"权威摘要{index}"
            ),
        )
        for index in range(30)
    )
    references = tuple(
        ReferencePrecedentContext(
            reference_id=f"reference_{index:02}",
            display_name=f"合成参考{index}",
            game_id=f"game_{index:02}",
            roles=(f"定位对比{index}", f"冗余定位{index}"),
            narrative=(f"叙事对比{index}", f"冗余叙事{index}"),
            visual=(f"视觉对比{index}", ""),
            source=base.canon[0].source,
        )
        for index in range(8)
    )
    relationships = tuple(
        RelationshipContextItem(
            relation_id=f"relationship_{index:02}",
            source_id=f"character_{index % 13:03}",
            target_id=f"faction_{index:03}",
            relation_type="associated_with",
            authority=ContextAuthority.PROJECT_CANON,
            description=f"关系摘要{index}" * 45,
        )
        for index in range(40)
    )
    first = replace(
        base,
        canon=canon,
        roster=roster,
        references=references,
        naming_craft_principles=naming_summary,
        canon_relationships=relationships,
        intent=replace(
            base.intent,
            raw_request="第一条合成角色需求",
            requested_affiliation_id="faction_005",
        ),
    )
    second = replace(
        first,
        canon=tuple(reversed(canon)),
        intent=replace(
            first.intent,
            raw_request="第二条内容不同的合成角色需求",
            requested_affiliation_id="faction_011",
        ),
    )
    seed = _seeds()[0]
    prompts = (
        build_concept_search_prompt(first),
        build_character_planner_prompt(second, selected_concept_seed=seed),
        build_concept_search_prompt(second),
    )
    serialized = [LiveLLMAdapter._provider_messages(prompt) for prompt in prompts]
    systems = [messages[0]["content"] for messages in serialized]
    assert systems[0] == systems[1] == systems[2]
    for mode in ("fast", "balanced", "deep"):
        search = build_concept_search_prompt(first, reasoning_mode=mode)
        planner = build_character_planner_prompt(second, selected_concept_seed=seed, reasoning_mode=mode)
        assert LiveLLMAdapter._provider_messages(search)[0]["content"] == systems[0]
        assert LiveLLMAdapter._provider_messages(planner)[0]["content"] == systems[0]
    assert systems[0].startswith("STATIC_PROJECT_CONTEXT_JSON:\n")
    assert systems[0].split("\n\n", 1)[1].startswith("Character Generation V2 shared authoring rules.")
    static_context = json.loads(
        systems[0].removeprefix("STATIC_PROJECT_CONTEXT_JSON:\n").split("\n\n", 1)[0]
    )
    rendered_naming_summary = " ".join(static_context["naming_craft_principles"])
    assert static_context["naming_craft_principles"] == list(naming_summary)
    assert "日常姓名" in rendered_naming_summary
    assert "纯音韵创作" in rendered_naming_summary
    assert "can stand alone" in rendered_naming_summary
    assert "can stand alone" in " ".join(summarize_naming_rules(None))
    planner_tail = json.loads(serialized[1][1]["content"])
    assert planner_tail["task_contract"] == prompts[1].system_contract
    assert len(planner_tail["relationship_context"]["canon"]) == 40
    assert len(planner_tail["relationship_context"]["canon"][0]["description"]) > 180
    assert json.loads(serialized[0][1]["content"])["target_affiliation_id"] == "faction_005"
    assert json.loads(serialized[2][1]["content"])["target_affiliation_id"] == "faction_011"

    selector_messages = LiveLLMAdapter._provider_messages(
        build_concept_selector_prompt(first, _seeds())
    )
    selector_payload = json.loads(selector_messages[1]["content"])
    assert len(selector_payload["candidate_seeds"]) == 3
    assert len(selector_payload["seed_taste_diagnostics"]) == 3
    assert len(selector_payload["counterfactual_probes"]) == 4
    assert len(selector_payload["planning_context_summary"]["existing_roster_collision_list"]) == 13
    assert "authoritative_canon" not in selector_payload
    assert "relationship_context" not in selector_payload

    serialized_sizes = [
        len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")))
        for messages in serialized
    ]
    serialized_bytes = [
        len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        for messages in serialized
    ]
    selector_serialized = json.dumps(
        selector_messages,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    selector_size = len(selector_serialized)
    selector_bytes = len(selector_serialized.encode("utf-8"))
    assert selector_size < min(serialized_sizes)
    assert selector_size < 9000
    history = (("示" * 48 + " / " + "例" * 48,) * 3,) * 3
    with_history = LiveLLMAdapter._provider_messages(
        build_concept_selector_prompt(first, _seeds(), recent_batches=history)
    )
    assert json.loads(with_history[1]["content"])["recent_batches"] == [list(batch) for batch in history]
    assert len(json.dumps(with_history, ensure_ascii=False, separators=(",", ":"))) < 9000
    assert build_concept_search_prompt(first, recent_batches=history).shared_system_prefix == prompts[0].shared_system_prefix
    # Legacy actual-provider sizes include JSON Object schema guidance for
    # Search and Selector; the Planner previously kept its schema in the task contract.
    cost_context = replace(base, canon=canon, roster=roster)
    cost_seeds = _seeds()
    cost_messages = [
        LiveLLMAdapter._provider_messages(prompt)
        for prompt in (
            build_concept_search_prompt(cost_context),
            build_concept_selector_prompt(cost_context, cost_seeds),
            build_character_planner_prompt(cost_context, selected_concept_seed=cost_seeds[0]),
        )
    ]
    current_cost_chars = [
        len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")))
        for messages in cost_messages
    ]
    current_cost_bytes = [
        len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        for messages in cost_messages
    ]
    legacy_actual_chars = (26_176, 20_192, 26_927)
    legacy_actual_bytes = (29_155, 21_272, 30_149)
    assert all(current < legacy for current, legacy in zip(current_cost_chars, legacy_actual_chars, strict=True))
    assert all(current < legacy for current, legacy in zip(current_cost_bytes, legacy_actual_bytes, strict=True))
    overall_byte_reduction = 1 - sum(current_cost_bytes) / sum(legacy_actual_bytes)
    common_prefix_characters = len(systems[0])
    common_prefix_bytes = len(systems[0].encode("utf-8"))
    print(
        "CGV2_PROMPT_METRICS "
        f"search_chars={serialized_sizes[0]} planner_chars={serialized_sizes[1]} "
        f"search_bytes={serialized_bytes[0]} planner_bytes={serialized_bytes[1]} "
        f"selector_chars={selector_size} selector_bytes={selector_bytes} "
        f"same_fixture_current_chars={current_cost_chars} "
        f"same_fixture_current_bytes={current_cost_bytes} "
        f"legacy_actual_chars={legacy_actual_chars} "
        f"legacy_actual_bytes={legacy_actual_bytes} "
        f"overall_byte_reduction_percent={overall_byte_reduction * 100:.2f} "
        f"shared_system_prefix_chars={common_prefix_characters} "
        f"shared_system_prefix_bytes={common_prefix_bytes} "
        "shared_system_prefix_percent=100.00"
    )


def test_planner_generator_and_proposal_guidance_preserve_multifaceted_depth() -> None:
    from character_intelligence.draft_proposal_v1 import (
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    )
    from character_intelligence.generator_v2 import (
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
    )
    from character_intelligence.planner.character_planner_v2 import (
        PLANNER_V1_SYSTEM_CONTRACT,
    )

    planner_prompt = PLANNER_V1_SYSTEM_CONTRACT
    assert "Coherence means fact-compatible, not single-note" in planner_prompt
    assert "force every interest into combat" in planner_prompt
    assert "ordinary, vivid lives are valid" in planner_prompt
    assert "Do not force a fixed number of relationships" in planner_prompt

    generation_prompts = (
        CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    )
    for prompt in generation_prompts:
        assert "ordinary" in prompt
        assert "trauma" in prompt
        assert "review" in prompt.lower()

    assert "not that every facet shares one" in CHARACTER_GENERATION_V2_SYSTEM_CONTRACT
    assert "interest need not become a combat mechanic" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
    assert "relationship" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT.lower()
    assert "relationship" in CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT.lower()
    assert "Each field has a distinct information role" in CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT


def test_live_adapter_passes_concept_objects_to_strict_v2_validators() -> None:
    client = _QueuedProviderClient(
        [
            _search_output(),
            {
                "selected_concept_id": "concept_2",
                "selection_reasons": ["Best match for the request."],
                "tradeoffs": [],
                "preserve_elements": [],
                "rejected_reasons": [],
            },
        ]
    )
    model = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )
    context = _context()

    search = run_concept_search_v2(context, model)
    selection = run_concept_selector_v2(context, search.seeds, model)

    assert len(search.seeds) == 3
    assert selection.selection.selected_concept_id == "concept_2"
    assert [request["response_contract"]["name"] for request in client.requests] == [
        "character_concept_search",
        "character_concept_selection",
    ]
    assert all(
        request["response_contract"]["mode"] == "json_object"
        for request in client.requests
    )


def test_live_adapter_does_not_hide_concept_schema_failure_as_segments_error() -> None:
    client = _QueuedProviderClient([{"segments": []}])
    model = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )

    with pytest.raises(CharacterConceptV2Error, match="only concepts"):
        run_concept_search_v2(_context(), model)

    assert len(client.requests) == 1


def test_selector_points_to_existing_seed_without_mutating_provider_content() -> None:
    context = _context()
    seeds = _seeds()
    before = [seed.to_provider_dict() for seed in seeds]
    model = ScriptedAgentModel(
        [ModelTurn(structured_output={"selected_concept_id": "concept_2", "selection_reasons": ["Best fit."]})]
    )

    result = run_concept_selector_v2(context, seeds, model)

    assert isinstance(result.selection, CharacterConceptSelectionV2)
    assert result.selected_seed.status is CharacterConceptSeedStatus.SELECTED
    assert result.selected_seed.to_provider_dict() == before[1]
    assert [seed.to_provider_dict() for seed in seeds] == before
    assert result.diagnostics.logical_invocation_count == 1
    assert len(model.prompts) == 1

    with pytest.raises(CharacterConceptV2Error, match="unknown concept ID"):
        run_concept_selector_v2(
            context,
            seeds,
            ScriptedAgentModel(
                [ModelTurn(structured_output={"selected_concept_id": "unknown", "selection_reasons": ["No."]})]
            ),
        )


def test_phase4_pipeline_has_three_calls_and_bridges_selected_seed_to_planner() -> None:
    model = ScriptedAgentModel(
        [
            ModelTurn(structured_output=_search_output()),
            ModelTurn(
                structured_output={
                    "selected_concept_id": "concept_2",
                    "selection_reasons": ["It preserves the hard requirement and offers the clearest relationship tension."],
                    "preserve_elements": ["dramatic_axis", "player_hook"],
                    "tradeoffs": ["Check the prior choice."],
                }
            ),
            ModelTurn(
                structured_output={
                    "character_core": {
                        "core_desire": "To protect a team without controlling it."
                    },
                    "gameplay_identity": {
                        "gameplay_fantasy": "Protect an ally during a brief response window."
                    },
                    "character_naming": {
                        "proposal_version": "naming_proposal_v2",
                        "candidates": [
                            {
                                "name": "林序",
                                "identity_kind": "PERSONAL_NAME",
                                "identity_rationale": "A personal name for the proposed character.",
                                "form": "中文意象名：克制的双字组合",
                                "tradeoffs": "The name favors clarity over ornament.",
                            },
                            {
                                "name": "Mira Voss",
                                "identity_kind": "PERSONAL_NAME",
                                "identity_rationale": "A personal name for the proposed character.",
                                "form": "外语姓名：双音节名与短姓",
                                "tradeoffs": "The name favors clarity over ornament.",
                            },
                            {
                                "name": "Thalen",
                                "identity_kind": "PERSONAL_NAME",
                                "identity_rationale": "A personal name for the proposed character.",
                                "form": "原创幻想构词：轻辅音开头",
                                "tradeoffs": "The name favors clarity over ornament.",
                            },
                        ],
                        "selected_candidate_index": 2,
                        "selection_rationale": "The candidate is concise and distinct.",
                        "rejected_candidates": [],
                    },
                }
            ),
        ]
    )
    context = _context()

    result = run_character_planning_v2_phase4(context, model)

    assert list(model.prompts[-1].authoring_payload["direction_tradeoffs"]) == ["Check the prior choice."]
    assert isinstance(result, CharacterPlanningV2Phase4Result)
    assert len(model.prompts) == 3
    assert [prompt.response_format for prompt in model.prompts] == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
    ]
    assert result.selection.selected_seed.concept_id == "concept_2"
    assert result.planner.plan.status.value == "PROPOSED"
    assert result.planner.diagnostics.selected_concept_id == "concept_2"
    assert result.logical_invocation_count == 3
    assert any(
        decision.source is CharacterPlanV2Source.CONCEPT_SELECTION
        and decision.field_path == "selected_concept_seed"
        for decision in result.planner.plan.decisions
    )
    planner_payload = model.prompts[2].authoring_payload
    assert planner_payload["selected_concept_seed"]["concept_id"] == "concept_2"
    assert planner_payload["selected_concept_seed"]["dramatic_axis"] == _seed("x", 2)["dramatic_axis"]
    assert planner_payload["selected_concept_seed"]["player_hook"] == _seed("x", 2)["player_hook"]
    assert result.planner.plan.constraints == context.plan_v2.constraints
    assert result.planner.plan.gameplay_identity.combat_role_profile == context.plan_v2.gameplay_identity.combat_role_profile
    assert result.planner.plan.product_roster_positioning == context.plan_v2.product_roster_positioning
    assert result.planner.plan.relationship_strategy.canon_grounded_relationships == ()


def test_static_prompt_sections_precede_dynamic_fields_for_prefix_caching() -> None:
    base = _context()
    relationships = tuple(
        RelationshipContextItem(
            relation_id=f"relationship_{index:02}",
            source_id=base.roster[0].character_id,
            target_id=base.canon[0].entity_id,
            relation_type="associated_with",
            authority=ContextAuthority.PROJECT_CANON,
            description=f"静态关系描述{index}" * 30,
        )
        for index in range(12)
    )
    first = replace(
        base,
        canon_relationships=relationships,
        requested_relationships=("request_target_a",),
        unresolved_relationships=("unknown_a",),
        intent=replace(
            base.intent,
            raw_request="第一位角色需求",
            requested_affiliation_id="faction_001",
        ),
    )
    second = replace(
        first,
        requested_relationships=("request_target_b",),
        unresolved_relationships=("unknown_b",),
        intent=replace(
            first.intent,
            raw_request="第二位完全不同的角色需求",
            requested_affiliation_id="faction_002",
        ),
    )

    def _common_prefix_len(left: str, right: str) -> int:
        for index, (a, b) in enumerate(zip(left, right)):
            if a != b:
                return index
        return min(len(left), len(right))

    search_1 = LiveLLMAdapter._provider_messages(build_concept_search_prompt(first))
    search_2 = LiveLLMAdapter._provider_messages(build_concept_search_prompt(second))
    search_keys = list(json.loads(search_1[1]["content"]).keys())
    assert search_keys[:4] == [
        "task_contract",
        "task_summary",
        "task_instructions",
        "response_schema",
    ]
    assert search_keys.index("anti_slop_guidance") < search_keys.index("planning_context")
    assert _common_prefix_len(search_1[1]["content"], search_2[1]["content"]) > len(
        json.loads(search_1[1]["content"])["task_contract"]
    )

    seeds_1 = _seeds()
    seeds_2 = [replace(seed, concept_id=f"other_{seed.concept_id}") for seed in seeds_1]
    selector_1 = LiveLLMAdapter._provider_messages(build_concept_selector_prompt(first, seeds_1))
    selector_2 = LiveLLMAdapter._provider_messages(build_concept_selector_prompt(second, seeds_2))
    selector_payload = json.loads(selector_1[1]["content"])
    selector_keys = list(selector_payload.keys())
    assert selector_keys.index("counterfactual_probes") < selector_keys.index("candidate_seeds")
    assert list(selector_payload["planning_context_summary"].keys()) == [
        "existing_roster_collision_list",
        "hard_requirements",
    ]
    assert _common_prefix_len(selector_1[1]["content"], selector_2[1]["content"]) > len(
        selector_payload["task_contract"]
    )

    planner_1 = LiveLLMAdapter._provider_messages(
        build_character_planner_prompt(first, selected_concept_seed=seeds_1[0])
    )
    planner_2 = LiveLLMAdapter._provider_messages(
        build_character_planner_prompt(second, selected_concept_seed=seeds_2[1])
    )
    planner_payload = json.loads(planner_1[1]["content"])
    planner_keys = list(planner_payload.keys())
    assert planner_keys.index("task_contract") < planner_keys.index("user_requirements")
    assert planner_keys.index("section_field_types") < planner_keys.index("user_requirements")
    assert planner_keys.index("craft_guidance") < planner_keys.index("user_requirements")
    assert planner_keys.index("relationship_context") < planner_keys.index("selected_concept_seed")
    rel_keys = list(planner_payload["relationship_context"].keys())
    assert rel_keys == ["canon"]
    assert planner_keys.index("relationship_context") < planner_keys.index("request_relationship_context")
    other = json.loads(planner_2[1]["content"])
    assert planner_payload["relationship_context"] == other["relationship_context"]
    assert planner_payload["request_relationship_context"]["requested"] == ["request_target_a"]
    assert other["request_relationship_context"]["unresolved"] == ["unknown_b"]
    assert planner_1[1]["content"].split('"request_relationship_context":', 1)[0] == (
        planner_2[1]["content"].split('"request_relationship_context":', 1)[0]
    )
    assert search_keys[-1] == "target_affiliation_id"
    assert planner_keys[-1] == "selected_concept_seed"
    assert selector_keys[-1] == "candidate_seeds"
    assert selector_keys.index("planning_context_summary") < selector_keys.index("selection_requirements")
    assert planner_1[0]["content"] == planner_2[0]["content"]
    assert _common_prefix_len(planner_1[1]["content"], planner_2[1]["content"]) > (
        len(planner_payload["task_contract"])
        + len(json.dumps(planner_payload["relationship_context"]["canon"], ensure_ascii=False))
    )


def test_distinct_axes_collapses_adjective_only_variants_and_bounded_resample_runs_once() -> None:
    from character_intelligence.planner.character_concept_v2 import compute_distinct_concept_axes
    from character_intelligence.planner.naming_proposal_v2 import NAMING_PROPOSAL_V2_VERSION

    base_seed = _seeds()[0]
    adjective_clones = tuple(
        replace(
            base_seed,
            concept_id=f"clone_{idx}",
            dramatic_axis=f"{adj}的夜班巡查员在责任和规章间抉择",
            character_contradiction=f"{adj}的守夜人独自承担街区隐患",
            relationship_axis=f"{adj}的搭档互相试探底线",
            gameplay_fantasy=f"{adj}的斩击切开目标防线",
            visual_anchor=f"{adj}的风衣剪影",
        )
        for idx, adj in enumerate(("冷静", "温和", "果断"), start=1)
    )
    assert compute_distinct_concept_axes(adjective_clones) == ()
    with pytest.raises(CharacterConceptV2Error, match="diverse"):
        validate_concept_seed_set(adjective_clones)

    slop_seeds = [
        {
            **_seed("slop_1", 1),
            "one_line_identity": "写字楼行政文员，每天加班写周报处理绩效报销。",
            "player_hook": "在工位边打卡考勤边处理房租和流程表。",
            "visual_anchor": "挑染短发配日常通勤装。",
        },
        {
            **_seed("slop_2", 2),
            "one_line_identity": "写字楼后勤文员，每周赶会议纪要与报销流程表。",
            "player_hook": "加班时在打卡机前核算绩效和房租。",
            "visual_anchor": "普通通勤衬衫配细边框眼镜。",
        },
        {
            **_seed("slop_3", 3),
            "one_line_identity": "园区外包调度白领，整日应对工作日志与签合同。",
            "player_hook": "通勤路上还在核对周报与考勤表。",
            "visual_anchor": "日常工装外套配普通背包。",
        },
    ]
    selector_prompt = build_concept_selector_prompt(
        _context(),
        validate_character_concept_search_response({"concepts": slop_seeds}),
    )
    slop_diag = selector_prompt.authoring_payload["seed_taste_diagnostics"]["slop_1"]
    assert slop_diag["status"] == "RESAMPLE_RECOMMENDED"
    assert slop_diag["findings"]
    assert slop_diag["findings"][0]["message"]
    assert slop_diag["findings"][0]["matched_terms"]

    clear_seeds = [_seed("clear_1", 1), _seed("clear_2", 2), _seed("clear_3", 3)]
    model = ScriptedAgentModel(
        [
            ModelTurn(structured_output={"concepts": slop_seeds}),
            ModelTurn(structured_output={"concepts": clear_seeds}),
            ModelTurn(
                structured_output={
                    "selected_concept_id": "clear_2",
                    "selection_reasons": ["Resampled direction is clear and playable."],
                }
            ),
            ModelTurn(
                structured_output={
                    "character_core": {"core_desire": "Keep the team steady."},
                    "character_naming": {
                        "proposal_version": NAMING_PROPOSAL_V2_VERSION,
                        "candidates": [
                            {
                                "name": "林序",
                                "identity_kind": "PERSONAL_NAME",
                                "identity_rationale": "A clear personal name.",
                                "form": "中文意象名：克制的双字组合",
                                "tradeoffs": "Favors clarity over ornament.",
                            },
                            {
                                "name": "Mira Voss",
                                "identity_kind": "PERSONAL_NAME",
                                "identity_rationale": "A clear personal name.",
                                "form": "外语姓名：双音节名与短姓",
                                "tradeoffs": "Favors clarity over ornament.",
                            },
                            {
                                "name": "Thalen",
                                "identity_kind": "PERSONAL_NAME",
                                "identity_rationale": "A clear personal name.",
                                "form": "原创幻想构词：轻辅音开头",
                                "tradeoffs": "Favors clarity over ornament.",
                            },
                        ],
                        "selected_candidate_index": 2,
                        "selection_rationale": "Concise and distinct.",
                        "rejected_candidates": [],
                    },
                }
            ),
        ]
    )
    result = run_character_planning_v2_phase4(_context(), model)
    assert result.search.diagnostics.logical_invocation_count == 2
    assert result.logical_invocation_count == 4
    assert result.selection.selected_seed.concept_id == "clear_2"
    assert "resample_feedback" not in model.prompts[0].authoring_payload
    assert model.prompts[1].authoring_payload["resample_feedback"]["reason"] == "ALL_CANDIDATES_RESAMPLE_RECOMMENDED"


def test_world_ability_projection_cannot_inherit_another_data_root(tmp_path, monkeypatch):
    from character_intelligence import world_ability_canon

    selected = tmp_path / "first.md"
    monkeypatch.setattr(world_ability_canon, "data_resource", lambda *_parts: selected)
    selected.write_text("- **RULE-003：** first", encoding="utf-8")
    assert world_ability_canon.project_world_ability_canon() == ("[HARD_CANON RULE-003] first",)
    selected = tmp_path / "second.md"
    selected.write_text("- **RULE-003：** second", encoding="utf-8")
    assert world_ability_canon.project_world_ability_canon() == ("[HARD_CANON RULE-003] second",)
    selected.unlink()
    with pytest.raises(FileNotFoundError):
        world_ability_canon.project_world_ability_canon()


def test_world_ability_canon_and_bias_slot_reach_the_authoring_prompts() -> None:
    """The V2 prompts must carry the World Bible bias rule, not just a weapon."""

    from character_intelligence.world_ability_canon import project_world_ability_canon

    ability_canon = project_world_ability_canon()
    assert ability_canon
    assert any("个体偏置" in item for item in ability_canon)
    assert not any("整理过的物品" in item for item in ability_canon)
    assert any("RULE-036" in item for item in ability_canon)
    assert "非 Canon" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert any(item.startswith("[HARD_CANON RULE-003]") for item in ability_canon)
    assert any(item.startswith("[HARD_CANON world_bible.md#4]") for item in ability_canon)

    context = _context(world_ability_canon=ability_canon)
    search_prompt = build_concept_search_prompt(context)
    planner_prompt = build_character_planner_prompt(context)

    assert "个体偏置" in (search_prompt.shared_system_prefix or "")
    assert "个体偏置" in (planner_prompt.shared_system_prefix or "")
    assert search_prompt.authoring_payload["seed_fields"].count("bias_rule") == 1
    assert "bias_rule_guidance" not in search_prompt.authoring_payload
    assert "影子" in search_prompt.system_contract
    assert "代价、上限" in search_prompt.system_contract
    assert "major_risk" in planner_prompt.system_contract
    assert "允许修正" in planner_prompt.system_contract
    assert "反常结果" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
    assert "不强制类别" not in planner_prompt.system_contract
    assert "minContains" in planner_prompt.system_contract

    schema = build_character_concept_search_schema()
    seed_schema = schema["properties"]["concepts"]["items"]
    assert "bias_rule" in seed_schema["properties"]
    assert "bias_rule" in seed_schema["required"]


def test_concept_seed_requires_a_bias_rule_from_the_provider() -> None:
    missing_bias = _seed("legacy_concept", 1)
    del missing_bias["bias_rule"]
    with pytest.raises(CharacterConceptV2Error, match="bias_rule"):
        validate_character_concept_search_response(
            {"concepts": [missing_bias, _seed("concept_2", 2), _seed("concept_3", 3)]}
        )

    seeds = validate_character_concept_search_response(
        {"concepts": [_seed(f"concept_{index}", index) for index in range(1, 4)]}
    )
    assert all(seed.bias_rule for seed in seeds)
    assert seeds[0].bias_rule != seeds[1].bias_rule


def test_bias_rule_participates_in_concept_distinctness() -> None:
    """Three renamed copies of one rule must not count as distinct directions."""

    from character_intelligence.planner.character_concept_v2 import (
        compute_distinct_concept_axes,
    )

    seeds = _seeds()
    clones = tuple(
        replace(seed, bias_rule=seeds[0].bias_rule)
        for seed in seeds
    )
    assert "bias_rule" in compute_distinct_concept_axes(seeds)
    assert "bias_rule" not in compute_distinct_concept_axes(clones)


def test_historical_batches_are_not_injected_as_an_exclusion_list() -> None:
    """Default generation must not turn earlier batches into a job blacklist."""

    prompt = build_concept_search_prompt(_context())
    assert "recent_batches" not in prompt.authoring_payload
    assert "recent_batches" not in CONCEPT_SEARCH_SYSTEM_CONTRACT
    selector_prompt = build_concept_selector_prompt(_context(), _seeds())
    assert "recent_batches" not in selector_prompt.authoring_payload
    # The parameter still exists for callers that explicitly supply contrast data.
    explicit = build_concept_search_prompt(_context(), recent_batches=(("A / B",),))
    assert explicit.authoring_payload["recent_batches"] == (("A / B",),)


def test_selector_does_not_veto_cognition_or_tempo_biases_for_main_dps() -> None:
    """A perception or tempo bias must not be rejected only for lacking damage."""

    assert "严禁只凭偏置不直接加伤" in CONCEPT_SELECTION_SYSTEM_CONTRACT
    assert "位移、节奏、认知交互" in CONCEPT_SELECTION_SYSTEM_CONTRACT
    assert "概念兵器与战斗想象" in CONCEPT_SELECTION_SYSTEM_CONTRACT
    search_contract = CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "感知、视线、影子、声律、承诺、位置、时间差" in search_contract
    assert "别把三个方向都收成亲手敲打" in search_contract


def test_visible_bias_reaches_selector_with_faction_mandate_and_existing_art_direction():
    plan = CharacterDesignPlan.from_intent(CharacterDesignIntent(
        raw_request="设计一名应急收容人员", requested_affiliation_id="faction_synthetic",
    ))
    context = assemble_character_planning_context_v2(
        plan, canon_records={"faction_synthetic": {
            "core_function": {"description": "高危调查与现场收容"},
            "importance": {"generation_note": "职责仅限异常现场"},
        }},
        project_roster_records=[{
            "id": "demo", "name": "合成人物",
            "character_hook": {"first_impression": "银色礼装", "memorable_contrast": "台下怕生"},
            "weapon_design": {"name": "示例", "form": "悬空光轮"},
        }],
    )
    initial = _search_output()
    for seed, rule in zip(initial["concepts"], (
        "只能提前半拍感知落脚反馈", "记录后暴露对方真实意图", "获得一次额外反应窗口",
    ), strict=True):
        seed["bias_rule"] = rule
    model = ScriptedAgentModel([ModelTurn(structured_output=x) for x in (initial, _search_output())])
    result = run_concept_search_with_bounded_resample(context, model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 2
    search = model.prompts[0]
    assert "旁观者肉眼可见" in search.system_contract
    assert "gameplay_fantasy" in search.system_contract
    assert "echo_fault" in search.system_contract
    assert "SLOP.INVISIBLE_BIAS" in str(model.prompts[1].authoring_payload["resample_feedback"])
    selector = build_concept_selector_prompt(context, result.seeds)
    target = selector.authoring_payload["selection_requirements"]
    assert "高危调查与现场收容" in target["faction_mandate"]
    assert "职责仅限异常现场" in target["faction_mandate"]
    collision = selector.authoring_payload["planning_context_summary"]["existing_roster_collision_list"]
    assert "银色礼装" in collision[0]["signature"]
    assert "authoritative_canon" not in selector.authoring_payload
    for contract in (search.system_contract, selector.system_contract, PLANNER_V1_SYSTEM_CONTRACT):
        assert "阵营生态位隔离" in contract
    assert "必须把它的序号写入 selected_candidate_index" in PLANNER_V1_SYSTEM_CONTRACT
    assert "personality as a JSON array of 4–6 independent short sentences" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT


def test_cross_medium_action_loop_and_history_are_advisory_only():
    from character_intelligence.taste_guard import (
        HISTORY_GAP_RULE,
        MECHANIC_OVERLAP_RULE,
        SOCIAL_OVERLAP_RULE,
        evaluate_concept_seed_set_taste,
    )

    output = _search_output()
    first, second, third = output["concepts"]
    first.update(gameplay_fantasy="生成薄片后击碎产生爆发", relationship_axis="与同事保持技术往来")
    second.update(gameplay_fantasy="刻下轨迹，收缩爆炸", relationship_axis="与旧同学合作")
    third.update(gameplay_fantasy="留下光环，再击碎换位", dramatic_axis="从小靠亲属资助，主动退出巡演。")
    model = ScriptedAgentModel([ModelTurn(structured_output=output)])
    result = run_concept_search_with_bounded_resample(_context(), model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 1
    reports = evaluate_concept_seed_set_taste(result.seeds, brief="对比人生出身和前史")
    for report in reports.values():
        assert MECHANIC_OVERLAP_RULE in report.triggered_rules
        assert report.status == "DESIGN_WARNING"
    for key in ("concept_1", "concept_2"):
        assert HISTORY_GAP_RULE in reports[key].triggered_rules
        assert SOCIAL_OVERLAP_RULE in reports[key].triggered_rules
    assert HISTORY_GAP_RULE not in reports["concept_3"].triggered_rules
    assert SOCIAL_OVERLAP_RULE not in reports["concept_3"].triggered_rules
    third["gameplay_fantasy"] = "穿过同样的光环，完美闪避后反击"
    assert MECHANIC_OVERLAP_RULE not in evaluate_concept_seed_set_taste(output["concepts"])["concept_3"].triggered_rules


def test_prompts_allow_concise_backstory_and_resample_disguised_petty_trade_convergence() -> None:
    from character_intelligence.draft_proposal_v1 import (
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    )
    from character_intelligence.generator_v2 import (
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
    )
    from character_intelligence.planner.character_planner_v2 import (
        PLANNER_V1_SYSTEM_CONTRACT,
    )

    context = _context()
    search_prompt = build_concept_search_prompt(context)
    planner_prompt = build_character_planner_prompt(context)
    assert search_prompt.shared_system_prefix == planner_prompt.shared_system_prefix

    assert "当时靠谁或什么生活" not in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "无需交代入队前靠什么行当谋生" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "不必硬补入队前生活来源" in PLANNER_V1_SYSTEM_CONTRACT
    for contract in (
        CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    ):
        assert "prior livelihood" not in contract.lower()
        assert "prior-livelihood" not in contract.lower()
        assert "civilian-trade resume" in contract or "selective blank space" in contract

    initial = _search_output()
    initial["concepts"][0]["dramatic_axis"] = "曾是钟表行老师傅接班人，入队前在老字号钟表行做修表学徒。"
    initial["concepts"][1]["dramatic_axis"] = "从小在饭馆后厨长大，入队前在老城区小饭馆掌勺，并非草莽。"
    model = ScriptedAgentModel([ModelTurn(structured_output=x) for x in (initial, _search_output())])
    result = run_concept_search_with_bounded_resample(context, model)
    assert result.diagnostics.logical_invocation_count == len(model.prompts) == 2
    assert ORIGIN_CONVERGENCE_RULE in str(model.prompts[1].authoring_payload["resample_feedback"])


def test_naming_and_playability_guardrails_keep_shared_prefix_identical() -> None:
    from character_intelligence.draft_proposal_v1 import (
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    )
    from character_intelligence.generator_v2 import (
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
    )
    from character_intelligence.planner.character_planner_v2 import (
        PLANNER_V1_SYSTEM_CONTRACT,
    )

    context = _context()
    assert (
        build_concept_search_prompt(context).shared_system_prefix
        == build_character_planner_prompt(context).shared_system_prefix
    )
    assert "传统姓名更稳妥" in PLANNER_V1_SYSTEM_CONTRACT
    assert "两字汉字" in PLANNER_V1_SYSTEM_CONTRACT
    assert "徒步走完路线" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    for contract in (
        CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    ):
        assert "签收锤" in contract
        assert "once-per-day" in contract
        assert "story_hook" in contract


def test_conceptual_bias_law_and_urban_flavor_rules_preserve_shared_prefix() -> None:
    from character_intelligence.generator_v2 import (
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
    )
    from character_intelligence.planner.character_planner_v2 import (
        PLANNER_V1_SYSTEM_CONTRACT,
    )

    context = _context()
    assert (
        build_concept_search_prompt(context).shared_system_prefix
        == build_character_planner_prompt(context).shared_system_prefix
    )
    assert "个人法则" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "单位考核内卷套壳" in CONCEPT_SEARCH_SYSTEM_CONTRACT
    assert "独特概念法则" in CONCEPT_SELECTION_SYSTEM_CONTRACT
    assert "个人概念法则" in PLANNER_V1_SYSTEM_CONTRACT
    assert "个人概念法则" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT



