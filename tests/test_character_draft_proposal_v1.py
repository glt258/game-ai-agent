from __future__ import annotations

import pytest

from character_intelligence.character_draft import CHARACTER_DRAFT_JSON_SCHEMA
from character_intelligence.draft_proposal_v1 import (
    CHARACTER_DRAFT_PROPOSAL_V1,
    CHARACTER_DRAFT_PROPOSAL_V1_PROVIDER_FIELDS,
    CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA,
    CharacterDraftProposalError,
    CharacterDraftProposalNeedsReview,
    CharacterDraftProposalV1,
    ProposalGenerationStatus,
    ProposalReviewStatus,
    build_character_draft_from_review,
)
from character_intelligence.field_authorization import CHARACTER_GENERATION_FIELDS
from character_intelligence.finalization_input import CharacterFinalizationInputV1


def _finalization_input(*, unauthorized: str | None = None) -> CharacterFinalizationInputV1:
    authorizations = {
        field.value: {
            "field": field.value,
            "state": "UNAUTHORIZED" if field.value == unauthorized else "NEW_DESIGN_AUTHORIZED",
            "authorized_source_ids": [],
            "allowed_exact_values": [],
            "requires_grounding": False,
        }
        for field in CHARACTER_GENERATION_FIELDS
    }
    return CharacterFinalizationInputV1(
        semantic={
            "naming_design": {"selected_name": "Alice"},
            "gender_requirement": {"required_value": "女性", "remain_unspecified": False},
            "requested_affiliation_id": "faction_synthetic",
            "combat_semantics": {"primary_role": "support", "secondary_roles": []},
            "field_authorization_policy": {"field_authorizations": authorizations},
        },
        evidence=(),
        reference_context=(),
        request_id="proposal_test_request",
        spec_id="proposal_test_spec",
        spec_digest="a" * 64,
        spec_audit_lineage={},
    )


def _proposal_payload(**updates: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "proposal_version": CHARACTER_DRAFT_PROPOSAL_V1,
        "occupation": "现场协调员",
        "social_role": "协助居民安全穿过一座虚构城市",
        "design_pitch": "她把有风险的决定拆成可交接的小步骤。",
        "background": "一次救援延误让她开始记录每个转交点。",
        "story_hook": "一次失联的交接记录迫使她向队友求助。",
        "ability_concept": "标出短暂安全窗口，帮助队友转移压力。",
        "knowledge_scope": "她亲自走过的虚构城市路线和交接流程。",
        "legal_age_status": "unknown",
    }
    payload.update(updates)
    return payload


def test_provider_contract_is_small_versioned_and_allows_omissions() -> None:
    old_fields = len(CHARACTER_DRAFT_JSON_SCHEMA["properties"])
    new_fields = len(CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA["properties"])

    assert old_fields == 24
    assert new_fields == 14
    assert len(CHARACTER_DRAFT_PROPOSAL_V1_PROVIDER_FIELDS) == 14
    assert CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA["required"] == ["proposal_version"]
    assert CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA["additionalProperties"] is True


def test_partial_proposal_keeps_missing_fields_reviewable_and_generates_stable_id() -> None:
    finalization_input = _finalization_input()
    payload = _proposal_payload()

    first = CharacterDraftProposalV1.from_provider_mapping(payload, finalization_input)
    second = CharacterDraftProposalV1.from_provider_mapping(payload, finalization_input)

    assert first.generation_status is ProposalGenerationStatus.GENERATED_DRAFT
    assert first.review_status is ProposalReviewStatus.REVIEW_REQUIRED
    assert first.canon_status.value == "NOT_RUN"
    assert first.draft_id == second.draft_id
    assert first.name == "Alice"
    assert first.gender == "女性"
    assert first.faction_id == "faction_synthetic"
    assert first.combat_role_profile.primary_role == "support"
    assert first.missing_fields == ()
    assert first.optional_missing_fields == (
        "personality",
        "relationship_ideas",
        "visual_direction",
        "weapon_design",
    )
    assert "canon_basis" not in first.to_dict()


def test_relationship_ideas_normalize_without_formal_target_references() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(relationship_ideas="队友之间需要练习把决定交给对方。"),
        _finalization_input(),
    )

    assert proposal.relationship_ideas == ("队友之间需要练习把决定交给对方。",)
    assert "relationship_ideas:string_to_array" in proposal.normalized_fields
    assert proposal.to_dict()["combat_role_profile"] == {
        "primary_role": "support",
        "secondary_roles": [],
    }


def test_weapon_design_is_free_form_unreviewed_and_promotes_into_existing_draft() -> None:
    weapon = {
        "name": "不速之客",
        "form": "一只能够改变体型的异常生命。",
        "category": "角色绑定的异常生命",
        "operation": "与角色协同近身移动和连续扑击。",
        "combat_expression": "异常生命抛起敌人后由角色接续攻击。",
        "special_properties": "可短暂伸展巨大的爪子与尾部。",
        "character_connection": "顽皮而可靠，呼应角色俏皮且愿意承担责任的性格。",
        "limitations": "不得扩展为无限制操控或自动替角色完成战斗。",
    }
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(weapon_design=weapon),
        _finalization_input(),
    )

    assert proposal.weapon_design is not None
    assert proposal.weapon_design.name == "不速之客"
    assert proposal.weapon_design.design_status.value == "UNREVIEWED"
    assert proposal.to_dict()["weapon_design"] == {
        **weapon,
        "design_status": "UNREVIEWED",
    }

    draft = build_character_draft_from_review(proposal.to_dict(), review_confirmed=True)
    assert draft.weapon_design is not None
    assert draft.weapon_design.name == "不速之客"
    assert draft.weapon_design.design_status.value == "UNREVIEWED"


def test_provider_cannot_assign_formal_weapon_approval() -> None:
    payload = _proposal_payload(weapon_design={
        "name": "未审核武器",
        "form": "受控合成形态。",
        "category": "自由类别",
        "operation": "由角色主动使用。",
        "combat_expression": "形成直接攻击。",
        "special_properties": "仅包含明确提供的性质。",
        "character_connection": "与角色特征相连。",
        "limitations": "不推导额外规则。",
        "design_status": "CONFIRMED",
    })

    proposal = CharacterDraftProposalV1.from_provider_mapping(payload, _finalization_input())

    assert proposal.weapon_design is None
    assert proposal.unmapped_fields["weapon_design"]["design_status"] == "CONFIRMED"
    assert any(
        issue.field_path == "weapon_design" and issue.code == "FIELD_TYPE_INVALID"
        for issue in proposal.field_issues
    )


def test_invalid_optional_type_is_preserved_as_review_material() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(visual_direction={"palette": "red"}),
        _finalization_input(),
    )

    assert proposal.generation_status is ProposalGenerationStatus.GENERATED_DRAFT
    assert proposal.review_status is ProposalReviewStatus.REVIEW_REQUIRED
    assert proposal.unmapped_fields["visual_direction"] == {"palette": "red"}
    assert any(
        issue.field_path == "visual_direction" and issue.code == "FIELD_TYPE_INVALID"
        for issue in proposal.field_issues
    )


def test_missing_minimum_content_is_rejected_and_not_filled_with_placeholders() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        {"proposal_version": CHARACTER_DRAFT_PROPOSAL_V1},
        _finalization_input(),
    )

    assert proposal.generation_status is ProposalGenerationStatus.REJECTED
    assert proposal.review_status is ProposalReviewStatus.REJECTED
    assert proposal.missing_fields
    assert proposal.occupation is None
    assert proposal.background is None


def test_unauthorized_generated_content_remains_rejected() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(),
        _finalization_input(unauthorized="occupation"),
    )

    assert proposal.generation_status is ProposalGenerationStatus.REJECTED
    assert any(
        issue.field_path == "occupation" and issue.code == "UNAUTHORIZED_FIELD_CONTENT"
        for issue in proposal.field_issues
    )


def test_version_is_required_and_unknown_versions_fail_with_field_path() -> None:
    with pytest.raises(CharacterDraftProposalError) as captured:
        CharacterDraftProposalV1.from_provider_mapping(
            {"proposal_version": "character_draft_proposal_v2"},
            _finalization_input(),
        )

    assert captured.value.reason_code == "PROPOSAL_VERSION_INVALID"
    assert captured.value.field_path == "proposal_version"


def test_review_confirmation_and_all_required_content_gate_strict_draft_creation() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(ability_concept=None),
        _finalization_input(),
    )
    review = proposal.to_dict()

    with pytest.raises(CharacterDraftProposalError) as unconfirmed:
        build_character_draft_from_review(review, review_confirmed=False)
    assert unconfirmed.value.reason_code == "REVIEW_CONFIRMATION_REQUIRED"

    with pytest.raises(CharacterDraftProposalNeedsReview) as incomplete:
        build_character_draft_from_review(review, review_confirmed=True)
    assert incomplete.value.missing_fields == ("ability_concept",)


def test_completed_review_builds_strict_character_draft_without_canon_claims() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(personality="观察细致\n善于交接", relationship_ideas=["把决定交给队友"]),
        _finalization_input(),
    )
    review = proposal.to_dict()

    draft = build_character_draft_from_review(review, review_confirmed=True)

    assert draft.name == "Alice"
    assert draft.status == "draft"
    assert draft.personality == ("观察细致\n善于交接",)
    assert draft.canon_basis == ()
    assert draft.relationships == ()
    assert any("关系构想" in item for item in draft.proposed_new_content)
    assert draft.legal_age_status == "unknown"
