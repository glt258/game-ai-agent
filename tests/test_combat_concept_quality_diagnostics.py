"""Contrast samples for the non-blocking Stage A concept quality diagnostics.

WHY these fixtures: a quality diagnostic is only trustworthy if it can be tested
against a *negative* control as well as a positive one. Each sample below is a
structurally legal Stage A concept, so none of them may ever be reported as an
error, and the assertions run in both directions:

- a concept with no decision point must produce a decision hint;
- a concept with a real timing choice must not;
- a simple mechanic must not be punished for being simple.

The last two samples pin the two things this module refuses to do: it does not
score identity from keyword frequency, and it does not invent an identity verdict
when the character data is missing.
"""

import pytest

from character_intelligence.combat_concept_quality import (
    ALL_DIMENSIONS,
    CALIBRATION_COLUMNS,
    CALIBRATION_INCOMPLETE,
    CALIBRATION_READY,
    INTERACTION_ACTIONS,
    SCHEMA_VERSION,
    CalibrationRow,
    calibration_header,
    calibration_rows,
    calibration_status,
    diagnose_skill_concept,
    format_calibration_csv,
)
from character_intelligence.combat_skillkit_creative_ir import CombatSkillKitConceptIRV2


def concept(
    *,
    element="kinetic",
    profession="assault",
    role="main_dps",
    name="测试机制",
    rule="普通攻击积累势能，E 消耗势能造成额外伤害。",
    trigger="使用 E 后",
    payoff="E 造成一次更高的直接伤害。",
    limitation="冷却 8 秒，最多累计 3 层。",
    features=("resource_tracking",),
    resources=(),
    normal=("basic_attack", "e", "q"),
    advanced=("basic_attack", "e", "q", "r"),
    tradeoffs=("以频率换单次爆发。",),
    partners=(),
    synergy_trigger="队友完成直接动作后",
    synergy_effect="本人获得一次协同机会。",
    synergy_limitation="同一行动只记一次。",
):
    """Build a legal V2 concept with overridable fields."""
    return CombatSkillKitConceptIRV2.model_validate(
        {
            "combat_identity": {
                "element": element,
                "combat_profession": profession,
                "team_role": role,
            },
            "core_mechanic": {
                "name": name,
                "rule": rule,
                "trigger": trigger,
                "payoff": payoff,
                "limitation": limitation,
                "mechanic_features": list(features),
            },
            "resources": [
                {
                    "resource_id": item["resource_id"],
                    "name": item["name"],
                    "purpose": item["purpose"],
                    "gained_by_slots": item["gained_by_slots"],
                    "spent_by_slots": item["spent_by_slots"],
                    "accumulates": item.get("accumulates", True),
                }
                for item in resources
            ],
            "normal_rotation": list(normal),
            "advanced_rotation": list(advanced),
            "team_synergy": {
                "partner_ids": list(partners),
                "trigger": synergy_trigger,
                "effect": synergy_effect,
                "limitation": synergy_limitation,
            },
            "design_tradeoffs": list(tradeoffs),
        }
    )


def finding_ids(report) -> set[str]:
    return set(report.finding_ids())


# --- sample 1: structurally complete, almost no player decision ---------------


def no_decision_concept():
    return concept(
        name="锋芒",
        rule="普通攻击积累剑势，E 消耗剑势造成额外伤害。",
        trigger="使用 E 后",
        payoff="E 造成更高伤害。",
        limitation="冷却 8 秒。",
        resources=(
            {
                "resource_id": "edge",
                "name": "剑势",
                "purpose": "供 E 消耗",
                "gained_by_slots": ["basic_attack", "e"],
                "spent_by_slots": ["e"],
            },
        ),
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "e", "q", "r"),
    )


def test_no_decision_concept_reports_decision_risk():
    report = diagnose_skill_concept(no_decision_concept())

    ids = finding_ids(report)
    assert "DECISION_NO_CONDITION_OR_INTERACTION" in ids
    assert "ROTATION_NO_INTERACTION_ACTION" in ids
    assert "DECISION_RESOURCE_SAME_SLOT_CYCLE" in ids
    assert "decision" in report.assessed_dimensions


def test_no_decision_concept_is_still_not_an_error():
    report = diagnose_skill_concept(no_decision_concept())

    assert report.blocking is False
    assert report.by_level("DETERMINISTIC") or report.by_level("REVIEW_HINT")


# --- sample 2: a real timing choice with different payoffs --------------------


def timing_choice_concept():
    return concept(
        element="kinetic",
        profession="coordinator",
        role="support",
        name="应答凭证",
        rule="E 指定拍位；队友完成该关键动作后本人获得应答凭证。持凭证时 Q 追击单体、R 开团队窗口、Support 入场可替代兑现。",
        trigger="当队友完成指定的直接动作后",
        payoff="三种兑现方式给出不同形态的收益。",
        limitation="未命中或目标失效时凭证失效；合法执行后不返还。",
        features=("support_axis", "state_lifecycle"),
        resources=(
            {
                "resource_id": "voucher",
                "name": "凭证",
                "purpose": "三种兑现路径共用一份凭证",
                "gained_by_slots": ["passive"],
                "spent_by_slots": ["q", "r", "support"],
            },
        ),
        normal=("basic_attack", "e", "partner_attack", "q"),
        advanced=("basic_attack", "e", "partner_attack", "support_switch", "r"),
    )


def test_timing_choice_concept_is_not_flagged_as_decisionless():
    report = diagnose_skill_concept(timing_choice_concept())

    ids = finding_ids(report)
    assert "DECISION_NO_CONDITION_OR_INTERACTION" not in ids
    assert "ROTATION_NO_INTERACTION_ACTION" not in ids
    assert "ROTATION_ARRANGEMENT_ONLY_DIFFERENCE" not in ids
    assert "IDENTITY_ROLE_WITHOUT_TEAM_INTERACTION" not in ids


# --- sample 3: elaborate description, materially single loop ------------------


def elaborate_but_single_loop_concept():
    return concept(
        name="循环裂解",
        rule=(
            "普通攻击建立裂解标记，E 将标记转为裂解层，Q 按当前裂解层结算并清空，"
            "随后普通攻击重新建立标记；进阶路线先以 Q 清空再补 E 重建层数，"
            "使同一组动作在两种排列下交替出现。"
        ),
        trigger="当裂解层达到三层触发结算",
        payoff="Q 按层数提高结算伤害。",
        limitation="层数上限三层，结算后立即清空。",
        normal=("basic_attack", "e", "q", "basic_attack"),
        advanced=("basic_attack", "q", "e", "basic_attack"),
    )


def test_elaborate_concept_with_reordered_loop_is_reported_as_order_only():
    report = diagnose_skill_concept(elaborate_but_single_loop_concept())

    order_only = [item for item in report.findings if item.finding_id == "ROTATION_ARRANGEMENT_ONLY_DIFFERENCE"]
    assert len(order_only) == 1
    assert order_only[0].level == "DETERMINISTIC"
    # The wording must say what is *not* proven: reordering is not a different plan.
    assert "顺序" in order_only[0].message


# --- sample 4: simple mechanic with clear tactical value ----------------------


def simple_tactical_concept():
    return concept(
        element="kinetic",
        profession="guard",
        role="defense",
        name="侧身挡下",
        rule="自身被命中时，为最近的一名队友提供一次格挡。",
        trigger="当自身被命中后",
        payoff="队友免除该次伤害。",
        limitation="每次战斗最多 3 次。",
        features=("explicit_reaction",),
        normal=("basic_attack", "e"),
        advanced=("basic_attack", "support_switch"),
    )


def test_simple_mechanic_is_not_punished_for_being_simple():
    report = diagnose_skill_concept(simple_tactical_concept())

    ids = finding_ids(report)
    # A simple mechanic must not be told it lacks decisions or a real payoff shape.
    assert "DECISION_NO_CONDITION_OR_INTERACTION" not in ids
    assert "IDENTITY_ROLE_WITHOUT_TEAM_INTERACTION" not in ids
    assert report.blocking is False


def test_frequency_only_limit_is_reported_without_calling_it_a_defect():
    report = diagnose_skill_concept(simple_tactical_concept())

    limit = [item for item in report.findings if item.finding_id == "MECHANIC_LIMIT_IS_FREQUENCY_ONLY"]
    assert len(limit) == 1
    assert limit[0].level == "REVIEW_HINT"
    assert "不是缺陷" in limit[0].message


# --- samples 5a/5b: identity must not be scored from keyword frequency --------


def keyword_heavy_concept():
    return concept(
        name="唐栖的沿街确认",
        rule=(
            "唐栖在城市协理事务所整理委托合同与旧地图，用手指沿路线点出下一步，"
            "旧货市场与巷子近路让她的脚步更稳。"
        ),
        trigger="当委托进入待确认状态后",
        payoff="按确认顺序获得额外收益。",
        limitation="同一份合同只能确认一次。",
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "partner_attack", "q"),
    )


def keyword_sparse_concept():
    return concept(
        name="顺序确认",
        rule="每次行动推进一个待确认项，全部确认后获得一次额外动作。",
        trigger="当待确认项全部确认后",
        payoff="获得一次额外动作。",
        limitation="同一份记录只能确认一次。",
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "partner_attack", "q"),
    )


def test_identity_verdict_does_not_depend_on_keyword_frequency():
    """Keyword-dense and keyword-sparse concepts must reach the same verdict.

    This is the executable form of "do not use name/profession/prop occurrences
    as evidence of identity": if the module counted words, these two concepts
    would disagree on the identity dimension.
    """
    dense = diagnose_skill_concept(keyword_heavy_concept())
    sparse = diagnose_skill_concept(keyword_sparse_concept())

    dense_identity = {
        item.finding_id for item in dense.findings if item.dimension == "identity"
    }
    sparse_identity = {
        item.finding_id for item in sparse.findings if item.dimension == "identity"
    }
    assert dense_identity == sparse_identity
    assert "IDENTITY_LINKAGE_NOT_ASSESSABLE" in dense_identity


# --- sample 6: character data missing or unusable -----------------------------


def test_missing_character_context_is_reported_as_not_assessable():
    report = diagnose_skill_concept(simple_tactical_concept())

    unavailable = [
        item for item in report.findings if item.finding_id == "IDENTITY_CONTEXT_UNAVAILABLE"
    ]
    assert len(unavailable) == 1
    assert unavailable[0].level == "NOT_ASSESSABLE"
    assert "不代表辨识度不足" in unavailable[0].message


def test_thin_character_context_is_reported_separately_from_missing_context():
    report = diagnose_skill_concept(
        simple_tactical_concept(),
        character_context={"character_id": "char_x", "display_name": "某人"},
    )

    ids = finding_ids(report)
    assert "IDENTITY_CONTEXT_INSUFFICIENT" in ids
    assert "IDENTITY_CONTEXT_UNAVAILABLE" not in ids


# --- sample 7: real 唐栖 record, combat position deliberately unconfirmed -----


TANG_QI_CONTEXT = {
    "character_id": "char_launch_001",
    "display_name": "唐栖",
    "occupation": "刚取得正式资格的城市协理事务所助理协理人",
    # Verbatim design material from characters.yaml; the comment in the test below
    # records that this task does not confirm her combat position.
    "background": (
        "少年时家里因一次邻里纠纷和街道改造搬离旧居，她记得当时没人把两边的话理清；"
        "她希望自己成为那个能把事情理清、让街面照常运转的人。"
    ),
    "visual_or_behavioral_motif": "在移动中用手指沿路线点出下一步，持续更新已确认 / 待确认 / 不能确认。",
    "personality": "习惯先答应再补，个人意愿与职业责任冲突时先履行对委托人的承诺。",
}


def tang_qi_concept():
    """Follows her documented habit of ordering confirmable steps.

    IMPORTANT: this fixture is a diagnostic sample. It does not assign 唐栖 an
    official combat position; ``team_role``/``combat_profession`` here are test
    inputs only, and this task must not confirm them.
    """
    return concept(
        element="kinetic",
        profession="catalyst",
        role="control",
        name="待确认清单",
        rule="每次合法命中把一个目标标记为待确认，集齐三项后转为已确认并触发一次顺序结算。",
        trigger="当同一目标累积三项待确认后",
        payoff="按确认顺序结算一次额外伤害。",
        limitation="目标失效时清单清空，不能确认。",
        features=("state_lifecycle", "ordered_sampling"),
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "e", "partner_attack", "q"),
    )


def test_tang_qi_concept_uses_real_profile_without_confirming_combat_position():
    report = diagnose_skill_concept(tang_qi_concept(), character_context=TANG_QI_CONTEXT)

    ids = finding_ids(report)
    assert "IDENTITY_CONTEXT_UNAVAILABLE" not in ids
    assert "IDENTITY_CONTEXT_INSUFFICIENT" not in ids
    # A single added action is never reported: one action can change the whole
    # payoff loop, so the rule was removed rather than tuned.
    assert "ROTATION_SINGLE_ACTION_SWAP" not in ids
    # Linkage itself still needs a human; the module must say so explicitly.
    assert "IDENTITY_LINKAGE_NOT_ASSESSABLE" in ids
    assert report.blocking is False


# --- cross-cutting contracts -------------------------------------------------


@pytest.mark.parametrize(
    "builder",
    [
        no_decision_concept,
        timing_choice_concept,
        elaborate_but_single_loop_concept,
        simple_tactical_concept,
        keyword_heavy_concept,
        keyword_sparse_concept,
        tang_qi_concept,
    ],
)
def test_every_sample_stays_legal_and_non_blocking(builder):
    target = builder()
    report = diagnose_skill_concept(target, character_context=TANG_QI_CONTEXT)

    assert report.schema_version == SCHEMA_VERSION
    assert report.blocking is False
    # Diagnosis never mutates the concept.
    assert target.normal_rotation and target.advanced_rotation
    assert "score" not in report.to_dict()
    payload = report.to_dict()
    assert set(payload) == {
        "schema_version",
        "blocking",
        "assessed_dimensions",
        "review_only_dimensions",
        "findings",
    }


def test_diagnosis_is_deterministic():
    target = timing_choice_concept()

    first = diagnose_skill_concept(target, character_context=TANG_QI_CONTEXT).to_dict()
    second = diagnose_skill_concept(target, character_context=TANG_QI_CONTEXT).to_dict()
    assert first == second


def test_interaction_actions_are_the_only_loop_level_team_signals():
    """The interaction set must stay the documented three, not drift silently."""
    assert INTERACTION_ACTIONS == {"partner_attack", "support_switch", "crystal_break"}


def test_findings_cover_all_four_dimensions_with_declared_levels():
    report = diagnose_skill_concept(no_decision_concept())
    dimensions = {item.dimension for item in report.findings}

    assert dimensions <= set(ALL_DIMENSIONS)
    for item in report.findings:
        assert item.level in {"DETERMINISTIC", "REVIEW_HINT", "NOT_ASSESSABLE"}
        assert item.field_paths
        assert item.message


# --- task 05: counter-examples for the eight named misjudgement classes -------


def reordered_but_tactically_different_concept():
    """Same action set, different order - and the order really matters here.

    E grants the resource, Q spends it. Reversing them makes Q fire before the
    resource exists, which is a different (and worse) plan. The diagnostic may
    report that the action sets are equal; it may not claim the plans are equal.
    """
    return concept(
        name="先后定成败",
        rule="E 建立势能，Q 消耗势能结算；先 Q 后 E 则 Q 结算时无势能可用。",
        trigger="当势能存在时 Q 才能结算",
        payoff="Q 按当前势能结算伤害。",
        limitation="势能不足时 Q 不结算。",
        resources=(
            {
                "resource_id": "momentum",
                "name": "势能",
                "purpose": "供 Q 消耗",
                "gained_by_slots": ["e"],
                "spent_by_slots": ["q"],
            },
        ),
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "q", "e"),
    )


def test_order_only_finding_states_the_fact_without_judging_the_plan():
    report = diagnose_skill_concept(reordered_but_tactically_different_concept())

    order_only = [item for item in report.findings if item.finding_id == "ROTATION_ARRANGEMENT_ONLY_DIFFERENCE"]
    assert len(order_only) == 1
    message = order_only[0].message
    # It must name what ordering can change...
    assert "顺序" in message
    assert "需要人工判断" in message
    # ...and must not assert that the two loops are the same plan.
    for forbidden in ("不构成不同的动作计划", "没有区别", "等同", "相同的打法"):
        assert forbidden not in message


def single_action_replacement_concept():
    """Replacing one action changes the whole payoff loop.

    ``q`` (spend the resource) is swapped for ``r`` (a second builder). Nothing in
    the action sets is a subset of the other, so the removed rule must stay quiet.
    """
    return concept(
        name="换一个动作换整套循环",
        rule="E 与 R 各自建立一层印记，两层印记同时存在时下一击结算。",
        trigger="当两层印记同时存在时结算",
        payoff="结算造成一次高额伤害。",
        limitation="印记不同时存在则不结算。",
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "e", "r"),
    )


def test_replace_one_action_is_not_reported():
    report = diagnose_skill_concept(single_action_replacement_concept())

    ids = finding_ids(report)
    assert "ROTATION_ARRANGEMENT_ONLY_DIFFERENCE" not in ids
    assert "ROTATION_SINGLE_ACTION_SWAP" not in ids


def same_slot_resource_with_real_choice_concept():
    """Income and spend on the same slot, yet a real accumulate-or-spend choice."""
    return concept(
        name="留一层还是打出去",
        rule="E 每次命中叠一层刃势；E 也可以直接消耗当前全部刃势结算。同一槽位承担两件事。",
        trigger="当玩家选择消耗刃势时结算",
        payoff="按消耗层数结算伤害。",
        limitation="消耗后刃势清零。",
        resources=(
            {
                "resource_id": "blade",
                "name": "刃势",
                "purpose": "E 既积累也消耗，取决于玩家选择",
                "gained_by_slots": ["e"],
                "spent_by_slots": ["e"],
            },
        ),
        normal=("basic_attack", "e"),
        advanced=("basic_attack", "e", "e"),
    )


def test_same_slot_resource_is_reported_as_structure_not_as_missing_choice():
    report = diagnose_skill_concept(same_slot_resource_with_real_choice_concept())

    same_slot = [
        item for item in report.findings if item.finding_id == "DECISION_RESOURCE_SAME_SLOT_CYCLE"
    ]
    assert len(same_slot) == 1
    message = same_slot[0].message
    assert "结构事实" in message
    assert "需要人工判断" in message
    # The old wording claimed the design removes a trade-off. That must be gone.
    assert "不会强迫" not in message


def synergy_declared_without_loop_interaction_concept():
    return concept(
        name="协同声明与循环不符",
        rule="自身连击累积层数并提高单次伤害。",
        trigger="当层数达到三层后",
        payoff="下一次攻击伤害提高。",
        limitation="层数上限三层。",
        normal=("basic_attack", "e", "q"),
        advanced=("basic_attack", "e", "q", "r"),
        partners=("char_launch_001",),
        synergy_trigger="队友完成关键动作后",
        synergy_effect="本人获得一次协同机会。",
        synergy_limitation="同一行动只记一次。",
    )


def test_synergy_declared_without_loop_interaction_is_reported_softly():
    report = diagnose_skill_concept(synergy_declared_without_loop_interaction_concept())

    synergy = [
        item
        for item in report.findings
        if item.finding_id == "SYNERGY_DECLARED_WITHOUT_INTERACTION_ACTION"
    ]
    assert len(synergy) == 1
    assert synergy[0].level == "REVIEW_HINT"
    assert "不构成缺陷" in synergy[0].message


def test_sparse_keywords_with_deep_linkage_are_not_penalised():
    """唐栖's loop mirrors her documented habit without naming her anywhere.

    Identity must land on NOT_ASSESSABLE only - no hint - because nothing in the
    data can prove or disprove the linkage.
    """
    report = diagnose_skill_concept(tang_qi_concept(), character_context=TANG_QI_CONTEXT)
    identity_findings = [item for item in report.findings if item.dimension == "identity"]

    assert all(item.level == "NOT_ASSESSABLE" for item in identity_findings)
    assert all(item.finding_id.startswith("IDENTITY_") for item in identity_findings)


DETERMINISTIC_ALLOWLIST = {
    "ROTATION_ARRANGEMENT_ONLY_DIFFERENCE",
    "ROTATION_IDENTICAL",
}


def test_deterministic_level_is_reserved_for_provable_structural_facts():
    """Guard against someone labelling a judgement call as a proven fact.

    Only two findings may claim DETERMINISTIC: both are pure set/sequence facts
    about the rotation fields. Everything else must stay at REVIEW_HINT or
    NOT_ASSESSABLE.
    """
    builders = [
        no_decision_concept,
        timing_choice_concept,
        elaborate_but_single_loop_concept,
        simple_tactical_concept,
        keyword_heavy_concept,
        keyword_sparse_concept,
        tang_qi_concept,
        reordered_but_tactically_different_concept,
        single_action_replacement_concept,
        same_slot_resource_with_real_choice_concept,
        synergy_declared_without_loop_interaction_concept,
    ]
    seen_deterministic = set()
    for builder in builders:
        report = diagnose_skill_concept(builder(), character_context=TANG_QI_CONTEXT)
        for item in report.by_level("DETERMINISTIC"):
            seen_deterministic.add(item.finding_id)
            assert item.dimension == "rotation"
    assert seen_deterministic <= DETERMINISTIC_ALLOWLIST


def test_no_finding_claims_a_quality_verdict():
    """No message may assert that a concept is good, bad, or low quality."""
    builders = [
        no_decision_concept,
        timing_choice_concept,
        elaborate_but_single_loop_concept,
        simple_tactical_concept,
        reordered_but_tactically_different_concept,
        same_slot_resource_with_real_choice_concept,
    ]
    forbidden = ("低质量", "质量差", "不合格", "必须修改", "设计失败", "无创造力")
    for builder in builders:
        report = diagnose_skill_concept(builder(), character_context=TANG_QI_CONTEXT)
        for item in report.findings:
            for phrase in forbidden:
                assert phrase not in item.message


# --- task 05: manual calibration record contract -----------------------------


def test_calibration_header_matches_documented_columns():
    assert calibration_header() == CALIBRATION_COLUMNS
    assert "样本ID" in CALIBRATION_COLUMNS
    assert "人工判定" in CALIBRATION_COLUMNS
    assert "误报类型" in CALIBRATION_COLUMNS


def test_calibration_rows_expand_one_row_per_finding_and_stay_unlabelled():
    report = diagnose_skill_concept(timing_choice_concept(), character_context=TANG_QI_CONTEXT)
    rows = calibration_rows("S002", report, sample_source="HUMAN_TRANSCRIBED")

    assert len(rows) == len(report.findings)
    assert [row.finding_id for row in rows] == list(report.finding_ids())
    assert all(row.human_verdict is None for row in rows)
    assert all(row.error_type is None for row in rows)


def test_calibration_csv_round_trips_header_and_blank_verdicts():
    report = diagnose_skill_concept(simple_tactical_concept())
    rows = calibration_rows("S004", report, sample_source="SYNTHETIC")
    text = format_calibration_csv(rows)

    lines = text.strip().splitlines()
    assert lines[0] == ",".join(CALIBRATION_COLUMNS)
    assert len(lines) == len(rows) + 1
    # Blank verdict/error cells must be empty, not the string "None".
    assert "None" not in text


def test_calibration_status_refuses_unlabelled_and_synthetic_only_data():
    report = diagnose_skill_concept(simple_tactical_concept())
    blank = calibration_rows("S004", report, sample_source="SYNTHETIC")
    assert calibration_status([]) == CALIBRATION_INCOMPLETE
    assert calibration_status(blank) == CALIBRATION_INCOMPLETE

    labelled_synthetic = [
        CalibrationRow(
            sample_id=row.sample_id,
            sample_source="SYNTHETIC",
            finding_id=row.finding_id,
            finding_level=row.finding_level,
            finding_reason=row.finding_reason,
            human_verdict="REJECT",
            error_type="FALSE_POSITIVE",
            human_note="构造样本，误报成立",
        )
        for row in blank
    ]
    # Fully labelled but synthetic-only is still not a calibration result.
    assert calibration_status(labelled_synthetic) == CALIBRATION_INCOMPLETE


def test_calibration_status_requires_a_real_stage_a_sample_to_become_ready():
    real = CalibrationRow(
        sample_id="R001",
        sample_source="REAL_STAGE_A",
        finding_id="MECHANIC_LIMIT_IS_FREQUENCY_ONLY",
        finding_level="REVIEW_HINT",
        finding_reason="示例理由",
        human_verdict="ACCEPT",
        error_type="NONE",
        human_note="确认属于合理设计",
    )
    assert calibration_status([real]) == CALIBRATION_READY


# --- task 05: human-transcribed samples from the reviewed design document ----
#
# Source: docs/along_street_combat_full_design_v1_3.md, so these are NOT Stage A
# generations. The nine-token action vocabulary cannot express "switch to an
# ally and come back", so ``partner_attack`` stands in for the ally's qualifying
# action and ``support_switch`` for the Support hand-off. Both concepts come from
# sections that the document already marks as reviewed proposals; nothing here
# invents or changes a combat rule, and no combat position is confirmed.


def along_street_d2_concept():
    """§5 D2 关键动作协同型: one voucher, three competing ways to spend it."""
    return concept(
        profession="coordinator",
        role="support",
        name="关键断拍",
        rule=(
            "E 在前台指定目标与队友动作类别；队友完成该动作后被动留下唯一应答凭证；"
            "持证时 Q、R 或 Support 入场三者竞争同一凭证。"
        ),
        trigger="当队友完成指定的直接动作后获得凭证",
        payoff="Q 单体追击、R 团队窗口、Support 入场重斩，三者形态不同。",
        limitation="输入被拒绝或执行前中断不消费；合法执行后 miss 或中断不返还凭证。",
        features=("support_axis", "state_lifecycle"),
        resources=(
            {
                "resource_id": "voucher",
                "name": "应答凭证",
                "purpose": "Q/R/Support 竞争同一凭证",
                "gained_by_slots": ["passive"],
                "spent_by_slots": ["q", "r", "support"],
            },
        ),
        normal=("e", "partner_attack", "q"),
        advanced=("e", "partner_attack", "support_switch"),
        partners=("char_launch_001",),
    )


def along_street_e1_concept():
    """§6 E1 预设窗口型: one payout, spent on whichever matching action comes first."""
    return concept(
        profession="amplifier",
        role="support",
        name="接棒开窗",
        rule=(
            "E 命中建立 owner=E1 的单次收益窗口，绑定受益队友、目标与合格行动类别；"
            "Q 在未兑现时改排，R 锁定计划；首项匹配行动原子支付并关闭窗口。"
        ),
        trigger="当窗口尚未兑现且首个匹配行动合法执行时支付",
        payoff="被支付的那一项既有行动获得一次集中收益。",
        limitation="窗口过期、受益人或目标失效、被新 E 取代时关闭。",
        features=("support_axis", "two_beat_axis"),
        normal=("e", "partner_attack"),
        advanced=("e", "partner_attack", "r"),
        partners=("char_launch_001",),
    )


@pytest.mark.parametrize("builder", [along_street_d2_concept, along_street_e1_concept])
def test_reviewed_design_transcripts_raise_no_design_hint(builder):
    """A documented, already-reviewed design must not collect design hints.

    This is the regression that matters most for credibility: if the diagnostic
    fires on the project's own approved combat designs, its hints are noise.
    Identity stays NOT_ASSESSABLE because linkage is still a human call.
    """
    report = diagnose_skill_concept(builder(), character_context=TANG_QI_CONTEXT)

    assert report.by_level("REVIEW_HINT") == ()
    assert report.blocking is False
    assert all(item.level == "NOT_ASSESSABLE" for item in report.findings)
