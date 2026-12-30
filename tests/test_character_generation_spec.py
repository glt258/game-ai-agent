from __future__ import annotations

import copy
import json
from dataclasses import replace

import pytest

from agents import CharacterDesignRequest, ModelTurn, ScriptedAgentModel
from agents.live_llm import LiveLLMAdapter
from character_intelligence.context import (
    ContextGap,
    ContextGapCode,
    assemble_character_planning_context_v2,
)
from character_intelligence.field_authorization import (
    CHARACTER_GENERATION_FIELDS,
    build_field_authorization_policy,
)
from character_intelligence.finalization_input import build_character_finalization_input
from character_intelligence.generator_v2 import _proposal_prompt
from character_intelligence.intent import CharacterDesignIntent
from character_intelligence.planner import (
    CharacterConceptSeedStatus,
    CharacterConceptSeedV2,
    CharacterConceptSelectionV2,
    CharacterDesignPlan,
    CharacterPlanningV2Phase4Result,
    GenerationSpecValidationReason,
    GenerationSpecValidator,
    ResolvedCharacterGenerationSpecV1,
    freeze_resolved_character_generation_spec,
)
from character_intelligence.planner.character_plan_v2 import CharacterPlanV2RelationshipBinding
from character_intelligence.planner.character_planner_v2 import run_character_planner_v1
from character_intelligence.planner.concept_search_v2 import (
    ConceptSearchDiagnostics,
    ConceptSearchResult,
    ConceptSelectionDiagnostics,
    ConceptSelectionResult,
)
from character_intelligence.planner.decision_metadata import (
    DecisionMetadataSet,
    build_resolution_input,
    legacy_selector_to_resolution_result,
)
from character_intelligence.planner.naming_proposal_v2 import NAMING_PROPOSAL_V2_VERSION
from combat_semantics import CombatRoleProfile


def _seed(concept_id: str, index: int, status: CharacterConceptSeedStatus) -> CharacterConceptSeedV2:
    return CharacterConceptSeedV2(
        concept_id=concept_id,
        one_line_identity=f"Direction {index} identity.",
        dramatic_axis=f"Direction {index} chooses between duty and trust.",
        character_contradiction=f"Direction {index} seeks control while fearing dependence.",
        player_hook=f"Direction {index} invites the player to test a guarded promise.",
        relationship_axis=f"Direction {index} builds tension through risk.",
        gameplay_fantasy=f"Direction {index} protects allies during a response window.",
        visual_anchor=f"Direction {index} uses an asymmetrical silhouette.",
        differentiation_basis=(f"Direction {index} uses a distinct pressure source.",),
        major_risk=f"Direction {index} could become familiar.",
        status=status,
    )


def _naming_proposal() -> dict[str, object]:
    """Keep the frozen-Spec fixture bound to the compact Planner contract."""

    common = {
        "identity_kind": "PERSONAL_NAME",
        "identity_rationale": "A distinct personal name for the proposed character.",
        "tradeoffs": "The name favors clarity over ornament.",
    }
    return {
        "candidates": [
            {"name": "林序", "form": "中文意象名：克制的双字组合", **common},
            {"name": "Mira Voss", "form": "外语姓名：双音节名与短姓", **common},
            {"name": "Thalen", "form": "原创幻想构词：轻辅音开头", **common},
        ],
        "proposal_version": NAMING_PROPOSAL_V2_VERSION,
        "selected_candidate_index": 2,
        "selection_rationale": "The candidate is concise and distinct.",
        "rejected_candidates": [],
    }


def _prepared(
    *,
    combat: bool = True,
    proposed_relationship_opportunities: list[dict[str, str]] | None = None,
    extra_roster_records: tuple[dict[str, object], ...] = (),
):
    profile = CombatRoleProfile(primary_role="support", secondary_roles=("control",)) if combat else None
    seeds = tuple(_seed(f"concept_{index}", index, CharacterConceptSeedStatus.PROPOSED) for index in range(1, 4))
    selected = _seed("concept_2", 2, CharacterConceptSeedStatus.SELECTED)
    selection = CharacterConceptSelectionV2(
        selected_concept_id=selected.concept_id,
        selection_reasons=("The selected direction preserves the requested tension.",),
    )
    phase4 = CharacterPlanningV2Phase4Result(
        search=ConceptSearchResult(
            seeds=seeds,
            diagnostics=ConceptSearchDiagnostics(
                logical_invocation_count=1,
                concept_count=3,
                distinct_axes=("dramatic_axis", "visual_anchor"),
                structured_parse_succeeded=True,
            ),
        ),
        selection=ConceptSelectionResult(
            seeds=seeds,
            selection=selection,
            selected_seed=selected,
            diagnostics=ConceptSelectionDiagnostics(
                logical_invocation_count=1,
                selected_concept_id=selected.concept_id,
                structured_parse_succeeded=True,
            ),
        ),
        planner=object(),
    )
    metadata = DecisionMetadataSet.from_selector(seeds, selection)
    resolution = legacy_selector_to_resolution_result(build_resolution_input(phase4, metadata))

    request = CharacterDesignRequest(
        "A calm support character.",
        hard_constraints=("faction_id=faction_001",),
        soft_preferences=("calm",),
        desired_connections=("char_001",),
        request_id="spec_test_001",
        combat_role_profile=profile,
    )
    plan = CharacterDesignPlan.from_intent(
        CharacterDesignIntent(raw_request=request.brief, combat_role_profile=profile)
    )
    roster_records = (
        {"id": "char_001", "name": {"display_name": "Ally"}, "faction_id": "faction_001"},
        *extra_roster_records,
    )
    canon_records = {
        str(record["id"]): {"id": record["id"], "name": record["name"]}
        for record in roster_records
    }
    context = assemble_character_planning_context_v2(
        plan,
        request=request.to_dict(),
        canon_records=canon_records,
        project_roster_records=roster_records,
        relationships=(
            {"relation_id": "rel_001", "source_id": "char_001", "target_id": "char_001", "relation_type": "ally"},
        ),
        story_records={"story_001": {"title": "Opening", "premise": "A bounded fact."}},
        combat_role_profiles={"char_001": profile} if profile else {},
    )
    planner_payload: dict[str, object] = {
        "character_core": {"core_desire": "Protect without control."},
        "character_naming": _naming_proposal(),
    }
    if proposed_relationship_opportunities is not None:
        planner_payload["relationship_strategy"] = {
            "proposed_relationship_opportunities": proposed_relationship_opportunities,
        }
    planner = run_character_planner_v1(
        context.plan_v2,
        context,
        ScriptedAgentModel([ModelTurn(structured_output=planner_payload)]),
        selected_concept_seed=selected,
    )
    evidence_source = context.canon[0].source.source_id
    typed_policy = build_field_authorization_policy(
        new_design_fields=CHARACTER_GENERATION_FIELDS
    ).to_dict()
    field_states = {
        field_name: authorization["state"]
        for field_name, authorization in typed_policy["field_authorizations"].items()
    }
    field_states.update(
        {
            "faction_id": "CANON_GROUNDED_ONLY",
            "identity": "NEW_DESIGN_AUTHORIZED",
            "combat_role": "CANON_GROUNDED_ONLY",
        }
    )
    field_authorization = {
        **typed_policy,
        "field_states": field_states,
        "FIELD_AUTHORIZATION_COMPLETE": "YES",
        "FIELD_AUTHORIZATION_DISJOINT": "YES",
        "rules": {"identity": ["planner proposal"]},
    }
    return {
        "request": request,
        "context": context,
        "resolution": resolution,
        "planner": planner,
        "selected": selected,
        "evidence_source": evidence_source,
        "field_authorization": field_authorization,
        "profile": profile,
    }


def _freeze(data: dict[str, object], **overrides: object) -> ResolvedCharacterGenerationSpecV1:
    values = {
        **data,
        "evidence_snapshot_id": "evidence:spec-test",
        "authorized_evidence_source_ids": (data["evidence_source"],),
        "evidence_supported_fields": ("faction_id",),
        "field_authorization": data["field_authorization"],
        "canon_exact_values": {"faction_id": "faction_001"},
        "required_generation_fields": {
            "identity": {"authority": "PLANNER", "boundary": "story", "allowed_freedom": True}
        },
        **overrides,
    }
    selected = values.pop("selected_seed", values.pop("selected"))
    values.pop("evidence_source")
    values.pop("profile")
    return freeze_resolved_character_generation_spec(
        values.pop("request"),
        values.pop("context"),
        values.pop("resolution"),
        values.pop("planner"),
        selected_seed=selected,
        **values,
    )


def test_freeze_returns_versioned_immutable_semantic_and_audit_sections() -> None:
    data = _prepared()
    spec = _freeze(data)

    assert isinstance(spec, ResolvedCharacterGenerationSpecV1)
    assert spec.spec_version == "resolved-character-generation-spec/v1"
    assert spec.route_identity == "CHARACTER_GENERATION_V2"
    assert spec.resolved_direction.concept_id == "concept_2"
    assert spec.audit_metadata.resolution_action == "SELECT"
    assert "evidence_snapshot_id" not in spec.to_model_input()
    assert "metadata" not in spec.to_model_input()
    with pytest.raises((AttributeError, TypeError)):
        spec.request_id = "changed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        spec.field_authorization["field_states"]["identity"] = "UNAUTHORIZED"  # type: ignore[index]


def test_freeze_is_deterministic_and_canonicalizes_id_order() -> None:
    first_data = _prepared()
    second_data = _prepared()
    first = _freeze(first_data, allowed_relationship_targets=("char_001",), allowed_faction_ids=("faction_001",))
    second = _freeze(second_data, allowed_relationship_targets=("char_001",), allowed_faction_ids=("faction_001",))

    assert first.spec_id == second.spec_id
    assert first.spec_digest == second.spec_digest
    assert first.semantic_dict() == second.semantic_dict()
    assert GenerationSpecValidator().validate(first).reason is GenerationSpecValidationReason.VALID


def test_source_mutation_does_not_change_frozen_nested_values() -> None:
    data = _prepared()
    mutable_policy = data["field_authorization"]
    spec = _freeze(data, field_authorization=mutable_policy)
    mutable_policy["rules"]["identity"].append("mutated")  # type: ignore[index]
    assert tuple(spec.field_authorization["rules"]["identity"]) == ("planner proposal",)  # type: ignore[index]


def test_freeze_rejects_lineage_hard_canon_relationship_evidence_and_gap_failures() -> None:
    data = _prepared()
    wrong_seed = _seed("concept_1", 1, CharacterConceptSeedStatus.SELECTED)
    with pytest.raises(Exception) as seed_error:
        _freeze(data, selected_seed=wrong_seed)
    assert getattr(seed_error.value, "reason", None) is GenerationSpecValidationReason.SEED_IDENTITY_MISMATCH

    conflict_request = replace(data["request"], hard_constraints=("same",), forbidden_elements=("same",))
    with pytest.raises(Exception) as constraint_error:
        _freeze({**data, "request": conflict_request})
    assert getattr(constraint_error.value, "reason", None) is GenerationSpecValidationReason.HARD_FORBIDDEN_CONFLICT

    with pytest.raises(Exception) as canon_error:
        _freeze(data, canon_exact_values={"faction_id": "faction_999"})
    assert getattr(canon_error.value, "reason", None) is GenerationSpecValidationReason.CANON_CONFLICT

    with pytest.raises(Exception) as evidence_error:
        _freeze(data, authorized_evidence_source_ids=("unknown-source",))
    assert getattr(evidence_error.value, "reason", None) is GenerationSpecValidationReason.INVALID_EVIDENCE_REFERENCE

    with pytest.raises(Exception) as relation_error:
        _freeze(data, allowed_relationship_targets=("unknown-character",))
    assert getattr(relation_error.value, "reason", None) is GenerationSpecValidationReason.INVALID_RELATIONSHIP_TARGET

    blocking_context = replace(
        data["context"],
        gaps=data["context"].gaps + (ContextGap(ContextGapCode.CANON_CONTEXT_UNAVAILABLE, "canon", "missing"),),
    )
    with pytest.raises(Exception) as gap_error:
        _freeze({**data, "context": blocking_context})
    assert getattr(gap_error.value, "reason", None) is GenerationSpecValidationReason.BLOCKING_GAP


def test_non_combat_and_combat_specs_have_explicit_optional_semantics() -> None:
    non_combat = _freeze(_prepared(combat=False))
    combat = _freeze(_prepared(combat=True))
    assert non_combat.combat_semantics is None
    assert combat.combat_semantics is not None


def test_freeze_preserves_single_planner_relationship_opportunity() -> None:
    description = "双方曾因同一项目的不同职责产生分歧，后续存在合作机会。"
    data = _prepared(
        proposed_relationship_opportunities=[
            {"target": "char_001", "description": description},
        ]
    )
    spec = _freeze(data)

    assert GenerationSpecValidator().validate(spec).reason is GenerationSpecValidationReason.VALID
    assert len(spec.non_blocking_relationship_hints) == 1
    semantic = spec.semantic_dict()
    model_input = spec.to_model_input()
    assert model_input == semantic
    serialized = json.loads(json.dumps(model_input, ensure_ascii=False))
    hints = serialized["non_blocking_relationship_hints"]
    assert hints == [
        {
            "description": description,
            "evidence_refs": [],
            "source": "PLANNER_PROPOSAL",
            "target": "char_001",
        }
    ]
    assert spec.non_blocking_relationship_hints[0]["target"] == "char_001"
    assert spec.non_blocking_relationship_hints[0]["description"] == description
    assert spec.non_blocking_relationship_hints[0]["source"] == "PLANNER_PROPOSAL"
    assert spec.non_blocking_relationship_hints[0]["evidence_refs"] == ()


def test_freeze_preserves_multiple_relationship_opportunities_in_order() -> None:
    proposals = [
        {"target": "char_002", "description": "曾在夜间巡防中交换过彼此未记录的情报。"},
        {"target": "char_001", "description": "对同一项风险预案持相反立场但保留合作余地。"},
        {"target": "char_003", "description": "因旧日委托的善后责任形成互相牵制。"},
    ]
    data = _prepared(
        proposed_relationship_opportunities=proposals,
        extra_roster_records=(
            {"id": "char_002", "name": {"display_name": "Scout"}, "faction_id": "faction_001"},
            {"id": "char_003", "name": {"display_name": "Archivist"}, "faction_id": "faction_001"},
        ),
    )
    spec = _freeze(data)

    hints = spec.semantic_dict()["non_blocking_relationship_hints"]
    assert isinstance(hints, list)
    assert len(hints) == 3
    assert [item["target"] for item in hints] == ["char_002", "char_001", "char_003"]
    assert [item["description"] for item in hints] == [item["description"] for item in proposals]
    assert all(item["source"] == "PLANNER_PROPOSAL" for item in hints)
    assert all(item["evidence_refs"] == [] for item in hints)


def test_empty_relationship_opportunities_remain_backward_compatible() -> None:
    empty_explicit = _freeze(_prepared(proposed_relationship_opportunities=[]))
    empty_omitted = _freeze(_prepared())

    assert empty_explicit.non_blocking_relationship_hints == ()
    assert empty_omitted.non_blocking_relationship_hints == ()
    assert empty_explicit.semantic_dict()["non_blocking_relationship_hints"] == []
    assert empty_explicit.semantic_dict() == empty_omitted.semantic_dict()
    assert empty_explicit.spec_digest == empty_omitted.spec_digest


def test_relationship_hints_digest_determinism_sensitivity_and_immutability() -> None:
    proposals = [
        {"target": "char_001", "description": "初步彼此试探但共享同一调查线索。"},
    ]
    first_data = _prepared(proposed_relationship_opportunities=copy.deepcopy(proposals))
    second_data = _prepared(proposed_relationship_opportunities=copy.deepcopy(proposals))
    first = _freeze(first_data)
    second = _freeze(second_data)

    assert first.spec_digest == second.spec_digest
    assert first.spec_id == second.spec_id

    proposals[0]["description"] = "被外部修改的无效描述"
    with pytest.raises(TypeError):
        first.non_blocking_relationship_hints[0]["description"] = "mutated"  # type: ignore[index]
    assert first.non_blocking_relationship_hints[0]["description"] == "初步彼此试探但共享同一调查线索。"

    modified_data = _prepared(
        proposed_relationship_opportunities=[
            {"target": "char_001", "description": "因关键证据归属出现直接冲突。"},
        ]
    )
    modified = _freeze(modified_data)
    assert modified.spec_digest != first.spec_digest


def test_relationship_hints_do_not_pollute_canon_or_expand_authority() -> None:
    data = _prepared(
        proposed_relationship_opportunities=[
            {"target": "char_external_999", "description": "提出一段跨组织非约束关系构想。"},
            {"target": "char_001", "description": "围绕任务分工产生轻微摩擦。"},
        ]
    )
    planner_plan = data["planner"].plan
    assert planner_plan.relationship_strategy.canon_grounded_relationships == ()
    assert len(planner_plan.relationship_strategy.proposed_relationship_opportunities) == 2

    spec = _freeze(data, allowed_relationship_targets=("char_001",))

    assert spec.canon_exact_values == {"faction_id": "faction_001"}
    assert spec.allowed_relationship_targets == ("char_001",)
    assert spec.hard_requirements == ("faction_id=faction_001",)
    assert tuple(data["request"].desired_connections) == ("char_001",)
    assert "char_external_999" not in spec.allowed_relationship_targets
    assert all(item["source"] == "PLANNER_PROPOSAL" for item in spec.non_blocking_relationship_hints)


def test_relationship_hints_pass_through_finalization_input_and_generator_prompt() -> None:
    description = "双方曾因同一项目的不同职责产生分歧，后续存在合作机会。"
    data = _prepared(
        proposed_relationship_opportunities=[
            {"target": "char_001", "description": description},
        ]
    )
    spec = _freeze(data)
    finalization_input = build_character_finalization_input(spec)
    model_input = finalization_input.to_model_input()
    spec_payload = model_input["spec"]
    assert isinstance(spec_payload, dict)
    assert spec_payload["non_blocking_relationship_hints"] == [
        {
            "description": description,
            "evidence_refs": [],
            "source": "PLANNER_PROPOSAL",
            "target": "char_001",
        }
    ]
    assert "canon_grounded_relationships" not in spec_payload

    prompt = _proposal_prompt(finalization_input, authoring_guideline="Authoring guideline.")
    messages = LiveLLMAdapter._provider_messages(prompt)
    assert "AUTHORING-GUIDELINE-001" in messages[0]["content"]
    user_payload = json.loads(messages[1]["content"])
    assert user_payload["spec"]["non_blocking_relationship_hints"] == [
        {
            "description": description,
            "evidence_refs": [],
            "source": "PLANNER_PROPOSAL",
            "target": "char_001",
        }
    ]
    assert not any(
        isinstance(item, CharacterPlanV2RelationshipBinding)
        for item in spec.non_blocking_relationship_hints
    )


def test_workflow_freezes_relationship_hints_and_completes_generator_proposal() -> None:
    from agents.character_generation_v2_workflow import (
        CharacterGenerationV2Workflow,
        build_character_generation_v2_spec_inputs,
    )
    from character_intelligence.draft_proposal_v1 import CHARACTER_DRAFT_PROPOSAL_V1
    from character_intelligence.generator_v2 import (
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CharacterGenerationV2Status,
    )

    data = _prepared()
    description = "双方曾在联合行动中各自隐瞒风险，后续仍有继续共事的必要。"
    seeds_payload = [
        _seed(f"concept_{index}", index, CharacterConceptSeedStatus.PROPOSED).to_provider_dict()
        for index in range(1, 4)
    ]

    model = ScriptedAgentModel(
        [
            ModelTurn(structured_output={"concepts": seeds_payload}),
            ModelTurn(
                structured_output={
                    "selected_concept_id": "concept_2",
                    "selection_reasons": ["方向2与请求的角色张力最一致。"],
                }
            ),
            ModelTurn(
                structured_output={
                    "character_core": {"core_desire": "守住防线而不控制队友。"},
                    "character_naming": _naming_proposal(),
                    "relationship_strategy": {
                        "proposed_relationship_opportunities": [
                            {"target": "char_001", "description": description},
                        ]
                    },
                }
            ),
            ModelTurn(
                structured_output={
                    "proposal_version": CHARACTER_DRAFT_PROPOSAL_V1,
                    "occupation": "现场协调员",
                    "social_role": "统筹临时支援交接",
                    "design_pitch": "在高压切换中稳住队友节奏的协调核心。",
                    "background": "曾在一次跨组调度中替队友掩护失误并留下一份公开笔录。",
                    "story_hook": "一份缺页的联合记录等待双方核对。",
                    "ability_concept": "以有限频率展开短暂掩护信标，承接团队压力。",
                    "knowledge_scope": "熟悉常规协调流程与应急接口。",
                    "legal_age_status": "unknown",
                }
            ),
        ]
    )
    policy = build_field_authorization_policy(
        new_design_fields=CHARACTER_GENERATION_FIELDS,
    )
    workflow = CharacterGenerationV2Workflow(
        model=model,
        context_builder=lambda _request: data["context"],
        spec_inputs_provider=build_character_generation_v2_spec_inputs,
        authoring_guideline={
            "id": "AUTHORING-GUIDELINE-001",
            "classification": "AUTHORING_GUIDELINE",
            "text": "Synthetic authoring guideline.",
        },
        proposal_mode=True,
    )

    result = workflow.generate(
        data["request"],
        field_authorization_policy=policy,
    )

    assert result.generator_result.status is CharacterGenerationV2Status.COMPLETED
    assert result.call_accounting.concept_search == 1
    assert result.call_accounting.selector == 1
    assert result.call_accounting.planner == 1
    assert result.call_accounting.generation == 1
    assert result.call_accounting.structural_recovery == 0
    assert len(model.prompts) == 4
    generator_prompt = model.prompts[-1]
    # The JSON contract closes the system message so craft prose never trails it.
    assert generator_prompt.shared_system_prefix.endswith(
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
        + "\n\n"
        + CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
    )
    messages = LiveLLMAdapter._provider_messages(generator_prompt)
    user_payload = json.loads(messages[1]["content"])
    assert user_payload["spec"]["non_blocking_relationship_hints"] == [
        {
            "description": description,
            "evidence_refs": [],
            "source": "PLANNER_PROPOSAL",
            "target": "char_001",
        }
    ]
    assert "relationship_strategy" not in user_payload["spec"]
