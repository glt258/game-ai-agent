"""Stage A -> Stage B intent transfer must preserve the approved design semantics.

Every assertion here runs offline against the synthetic Stage A/B fixtures: the
FakeProvider is never asked for a completion, so the checks are deterministic.
"""

import json
from types import SimpleNamespace

import pytest
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import (
    _base_kit,
    _concept_v2,
    _mechanics_v2,
    _numeric,
)

from character_intelligence.combat_skillkit_creative_ir import (
    SKILL_TIMING_INTENT_TO_MACHINE_EVENT,
    STAGE_B_EVENT_RULES,
    CombatSkillKitConceptIRV2,
    compile_creative_ir_to_skillkit_v2,
    stage_b_intent_combinations,
    stage_b_mechanic_intent_contract,
    validate_mechanics_against_concept,
)
from combat_semantics.mechanic_verification import verify_mechanism
from persistence import PersistenceUnitOfWork
from web.errors import WebApplicationError
from web.services.combat_designer import _concept_digest


def _stage_b_payload(service, concept):
    """Build the real Stage B prompt the model would receive for this concept."""

    run = SimpleNamespace(
        run_id="synthetic-intent-transfer",
        character_id="test_striker",
        source_fingerprint="synthetic",
        base_kit=_base_kit(),
        character_context={},
        brief="合成测试",
    )
    return service._build_stage_b_prompt(run, concept).authoring_payload


def _compiled_kit(concept, mechanics):
    return compile_creative_ir_to_skillkit_v2(
        concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit()
    )


def test_mechanic_limit_reaches_stage_b_and_the_compiled_kit(tmp_path):
    """A Stage A limitation is a design constraint, not decorative prose."""

    concept = _concept_v2()
    service, _ = _service(tmp_path, FakeProvider([]))

    mechanic = _stage_b_payload(service, concept)["core_concept"]["core_mechanic"]
    assert mechanic["rule"] == concept.core_mechanic.rule
    assert mechanic["trigger"] == concept.core_mechanic.trigger
    assert mechanic["payoff"] == concept.core_mechanic.payoff
    assert mechanic["limitation"] == concept.core_mechanic.limitation

    kit = _compiled_kit(concept, _mechanics_v2())
    assert kit.team_synergy["core_mechanic"]["limitation"] == concept.core_mechanic.limitation


def test_mechanic_features_reach_stage_b_and_stay_visible_to_verification(tmp_path):
    """mechanic_features must not be dropped between Stage A, Stage B and the kit."""

    concept = _concept_v2()
    expected = list(concept.core_mechanic.mechanic_features)
    assert expected, "fixture must declare verifiable mechanic features"
    service, _ = _service(tmp_path, FakeProvider([]))

    digest = _stage_b_payload(service, concept)["core_concept"]
    assert digest["core_mechanic"]["mechanic_features"] == expected

    kit = _compiled_kit(concept, _mechanics_v2())
    assert kit.team_synergy["core_mechanic"]["mechanic_features"] == expected
    assert kit.validation_metadata["mechanism_execution"]["requested_features"] == expected


def test_resource_purpose_and_accumulation_semantics_reach_stage_b(tmp_path):
    """Dropping purpose/accumulates would change the resource economy Stage B designs."""

    concept = _concept_v2()
    source = concept.resources[0]
    service, _ = _service(tmp_path, FakeProvider([]))

    digest = _stage_b_payload(service, concept)["core_concept"]["resources"][0]
    assert digest["resource_id"] == source.resource_id
    assert digest["purpose"] == source.purpose
    assert digest["gained_by_slots"] == list(source.gained_by_slots)
    assert digest["spent_by_slots"] == list(source.spent_by_slots)
    assert digest["accumulates"] is source.accumulates

    # A non-accumulating resource must stay non-accumulating, never silently default to True.
    payload = concept.model_dump(mode="json")
    payload["resources"][0]["accumulates"] = False
    non_accumulating = CombatSkillKitConceptIRV2.model_validate(payload)
    assert non_accumulating.resources[0].accumulates is False
    digest = _stage_b_payload(service, non_accumulating)["core_concept"]["resources"][0]
    assert digest["accumulates"] is False


def test_normal_and_advanced_rotations_stay_independent(tmp_path):
    """The two loops describe different play patterns and must not collapse."""

    concept = _concept_v2()
    assert list(concept.normal_rotation) != list(concept.advanced_rotation)
    service, _ = _service(tmp_path, FakeProvider([]))

    digest = _stage_b_payload(service, concept)["core_concept"]
    assert digest["normal_rotation"] == list(concept.normal_rotation)
    assert digest["advanced_rotation"] == list(concept.advanced_rotation)

    variants = _compiled_kit(concept, _mechanics_v2()).team_synergy["rotation_variants"]
    assert variants["normal"] == list(concept.normal_rotation)
    assert variants["advanced"] == list(concept.advanced_rotation)


def test_unsupported_mechanic_is_never_reported_as_executable():
    """A declared feature without an executable representation stays an explicit gap."""

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    requested = set(concept.core_mechanic.mechanic_features)

    kit = _compiled_kit(concept, mechanics)
    execution = kit.validation_metadata["mechanism_execution"]

    # WHY these three: the fixture backs `state_lifecycle` with real state_apply /
    # state_consume actions and `resource_tracking` with real resource_gain /
    # resource_spend actions, each carrying a Runtime machine_event. Those two are
    # therefore represented and correctly leave the unsupported set. The remaining
    # three have no action behind them and must stay explicit gaps.
    unrepresented = {"delayed_settlement", "offbeat_timing", "ordered_sampling"}
    assert requested - unrepresented == {"state_lifecycle", "resource_tracking"}
    assert execution["status"] == "STRUCTURED_NOT_EXECUTABLE"
    assert set(execution["unsupported_features"]) == unrepresented
    gap_features = {
        feature
        for gap in execution["capability_gaps"]
        for feature in gap["affected_mechanisms"]
    }
    assert unrepresented <= gap_features

    # The verifier must refuse to call an unbound feature verified.
    assert kit.mechanic_program is not None and kit.mechanic_program.rules
    result = verify_mechanism(kit, replay=lambda kit, scenario: {})
    assert result["verified"] is False
    assert result["status"] != "MECHANISM_VERIFIED"
    assert any(
        gap["gap_id"] == "FEATURE_RULE_MAPPING_MISSING"
        for gap in result["capability_gaps"]
    )


def test_valid_stage_a_and_b_still_validate_and_compile():
    """The digest fix must not invalidate an already-legal Stage A/B pair."""

    concept = _concept_v2()
    mechanics = _mechanics_v2()

    validate_mechanics_against_concept(concept, mechanics)

    kit = _compiled_kit(concept, mechanics)
    assert kit.skills["e"].status == "DEFINED"
    assert kit.skills["r"].status == "NO_SKILL"

    # Context budget: the intent contract the model receives stays bounded.
    assert len(json.dumps(stage_b_mechanic_intent_contract(concept), ensure_ascii=False)) < 6500


def test_compact_intent_rows_preserve_every_compiler_admission_rule():
    """Sharing default fields must not add or drop any kind, timing, slot or state requirement."""
    contract = stage_b_mechanic_intent_contract(_concept_v2())
    actual = []
    for row in stage_b_intent_combinations(json.loads(json.dumps(contract))):
        timing = row["timing_intent"]
        event = SKILL_TIMING_INTENT_TO_MACHINE_EVENT[timing] if timing is not None else None
        actual.append((
            tuple(row["kind"]), event, tuple(row["slots"]), row["mode"],
            tuple(row["state_operations"]), row["requires_consumed_state"], row["consumer"],
        ))
    expected = []
    for rule in STAGE_B_EVENT_RULES:
        for event in rule.events or (None,):
            expected.append((
                rule.kinds, event, rule.slots, rule.mode, rule.state_operations,
                rule.requires_consumed_state, rule.consumer,
            ))
    assert actual == expected


def test_concept_digest_stays_compact_while_carrying_intent():
    """Carrying intent must not turn the Stage B payload into a full JSON dump."""

    concept = _concept_v2()
    digest = _concept_digest(concept)
    encoded = json.dumps(digest, ensure_ascii=False)

    assert len(encoded) < 1200
    # Nothing design-bearing is missing, and no invented field was added.
    # `player_decision` is design-bearing: Stage B is where the decision becomes a
    # real branch, so the digest must carry it. This fixture declares none, and the
    # key stays present with a null value so the shape does not depend on the data.
    assert set(digest) == {
        "combat_identity",
        "core_mechanic",
        "resources",
        "normal_rotation",
        "advanced_rotation",
        "team_synergy",
        "design_tradeoffs",
        "player_decision",
    }
    assert digest["player_decision"] is None
    assert set(digest["core_mechanic"]) == {
        "name",
        "rule",
        "trigger",
        "payoff",
        "limitation",
        "mechanic_features",
    }
    assert set(digest["resources"][0]) == {
        "resource_id",
        "name",
        "purpose",
        "gained_by_slots",
        "spent_by_slots",
        "accumulates",
        "quantity_kind",
    }
    assert digest["resources"][0]["quantity_kind"] == concept.resources[0].quantity_kind
    assert set(digest["team_synergy"]) == {"partner_ids", "trigger", "effect", "limitation"}


def test_stage_a_and_b_share_a_fingerprinted_immutable_user_requirement(tmp_path):
    """Prompt stages use one Run brief while its fingerprint tracks brief edits."""

    service, _provider = _service(tmp_path, FakeProvider([]))
    brief = "按当前确认的机制要求设计，不要把历史提案当作本次输入。"
    base_kit = _base_kit()
    run = SimpleNamespace(
        run_id="synthetic-brief-version",
        pipeline_version=5,
        scope=["all"],
        character_id=base_kit["character_id"],
        source_fingerprint="canon-source-v1",
        base_kit=base_kit,
        character_context={},
        brief=brief,
    )
    concept = _concept_v2()

    stage_a = service._build_stage_a_prompt(run).authoring_payload
    stage_b_prompt = service._build_stage_b_prompt(run, concept)
    stage_b = stage_b_prompt.authoring_payload
    stage_a_requirement = stage_a["character_creative_context"]["sources"]["user_requirement"]
    stage_b_requirement = stage_b["character_creative_context"]["sources"]["user_requirement"]

    assert stage_a["brief"] == brief
    assert stage_a_requirement["content"] == stage_b_requirement["content"] == brief
    assert stage_a_requirement["content_fingerprint"] == stage_b_requirement["content_fingerprint"]
    assert "保留命座对基础技能规则的明确修改" in stage_b_prompt.messages[0].content

    changed_run = SimpleNamespace(**{**vars(run), "brief": f"{brief} 二版"})
    changed_stage_a = service._build_stage_a_prompt(changed_run).authoring_payload
    changed_stage_b = service._build_stage_b_prompt(changed_run, concept).authoring_payload
    changed_a_requirement = changed_stage_a["character_creative_context"]["sources"]["user_requirement"]
    changed_b_requirement = changed_stage_b["character_creative_context"]["sources"]["user_requirement"]

    assert changed_stage_a["brief"] == changed_b_requirement["content"] == changed_run.brief
    assert changed_a_requirement["content_fingerprint"] == changed_b_requirement["content_fingerprint"]
    assert changed_a_requirement["content_fingerprint"] != stage_a_requirement["content_fingerprint"]
    assert changed_run.source_fingerprint == run.source_fingerprint


def test_selected_authoring_draft_is_revision_bound_and_shared_by_stage_a_and_b(tmp_path):
    """A new Run snapshots the selected Draft without replacing the Canon source."""

    fake_provider = FakeProvider([])
    service, _adapter = _service(tmp_path, fake_provider)
    base_kit = _base_kit()
    draft_description = (
        "普通攻击最多进行四段攻击，攻击顺序为第一段、第二段、第三段和第四段；第三段命中后经过明确窗口延迟折返，"
        "第四段命中后只有满足原始命中条件才获得一层采样。第一至第三段命中不直接获得采样；不能把资源获取改成每次命中触发；"
        "不能增加第五段。攻击动作应表现为角色使用已确认武器连续出手，第四段收势后进入正常循环。玩家操作允许在第四段结束后接 E，"
        "但这不改变前段命中顺序、延迟折返或采样触发条件。"
    )
    passive_resource_rule = (
        "resource_gain · 采样窗口结束后的下一次普攻或 E 命中 · self · sample_stack · 额外获得 1 层采样"
    )
    constellation_effects = [
        {
            "id": f"C{index}",
            "name": f"测试命座 {index}",
            "effect": f"保存的 C{index} 机制修订 {index}。",
        }
        for index in range(1, 7)
    ]
    draft_payload = {
        "schema_version": "combat_authoring_draft_v1",
        "run_id": "synthetic-source-run",
        "creative_brief": "当前 Draft brief",
        "skills": {
            "basic_attack": {
                "name": "当前 Draft 普攻",
                "description": draft_description,
                "trigger": "按下普通攻击键。",
                "actions": ["完成当前 Draft 动作。"],
            },
            "passive": {
                "name": "当前 Draft 被动",
                "description": "保存的被动资源规则。",
                "trigger": "满足当前 Draft 的触发条件。",
                "actions": [passive_resource_rule],
            },
        },
        "core_concept": {"core_mechanic": {"rule": "当前 Draft 核心玩法。"}},
        "mechanism_notes": ["保留当前 Draft 机制来源。"],
        "states": ["当前 Draft 状态"],
        "numeric": {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{
                "authoring_id": "c1_e_spend_limit",
                "label": "C1 E采样消费限制",
                "value": "3",
                "unit": "层",
            }],
            "constellations": constellation_effects,
            "rotations": [],
        },
    }
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.create(
            base_kit["character_id"],
            "combat_authoring_draft_v1",
            base_kit["source_fingerprint"],
            draft_payload,
        )

    request = {
        "character_id": base_kit["character_id"],
        "brief": draft_payload["creative_brief"],
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "authoring_draft_id": record.draft_id,
        "authoring_draft_revision": record.revision,
    }
    prepared = service._prepare_staged_generation(request)
    run = SimpleNamespace(
        run_id="synthetic-current-draft-run",
        pipeline_version=6,
        scope=["all", request["workflow_mode"]],
        character_id=prepared["character_id"],
        source_fingerprint=prepared["source_fingerprint"],
        base_kit=prepared["current_kit"],
        character_context=prepared["character_context"],
        brief=prepared["brief"],
    )
    stage_a = service._build_stage_a_prompt(run).authoring_payload
    stage_b_prompt = service._build_stage_b_prompt(run, _concept_v2())
    stage_b = stage_b_prompt.authoring_payload
    stage_a_draft = stage_a["character_creative_context"]["sources"]["current_draft"]
    stage_b_draft = stage_b["character_creative_context"]["sources"]["current_draft"]

    assert stage_a["brief"] == request["brief"]
    assert stage_a_draft["draft_id"] == stage_b_draft["draft_id"] == record.draft_id
    assert stage_a_draft["revision"] == stage_b_draft["revision"] == record.revision
    assert stage_a_draft["content"]["skills"]["basic_attack"]["description"] == draft_description
    assert len(draft_description) > 120
    assert stage_a_draft["content"]["skills"]["passive"]["actions"] == [passive_resource_rule]
    assert stage_a_draft["content_fingerprint"] == stage_b_draft["content_fingerprint"]
    assert stage_a_draft["content"]["constellations"] == stage_b_draft["content"]["constellations"]
    assert stage_b_draft["content"]["skills"]["passive"]["actions"] == [passive_resource_rule]
    assert [
        {key: item[key] for key in ("id", "name", "effect")}
        for item in stage_b_draft["content"]["constellations"]
    ] == constellation_effects
    assert "passive" not in stage_b["core_concept"]["resources"][0]["gained_by_slots"]
    assert passive_resource_rule in stage_b_draft["content"]["skills"]["passive"]["actions"]
    assert "values" not in stage_a_draft["content"]
    assert "values" not in stage_b_draft["content"]
    assert "保留命座对基础技能规则的明确修改" in stage_b_prompt.messages[0].content
    assert stage_a_draft["source_fingerprint"] == record.source_fingerprint
    assert stage_a_draft["source_fingerprint"] != run.source_fingerprint
    assert "_combat_designer_current_authoring_draft" not in stage_a["character_creative_context"]["sources"]["character_profile"]["facts"]
    assert fake_provider.requests == []

    with pytest.raises(WebApplicationError) as stale_revision:
        service._prepare_staged_generation({**request, "authoring_draft_revision": record.revision + 1})
    assert stale_revision.value.status_code == 409
    assert fake_provider.requests == []
