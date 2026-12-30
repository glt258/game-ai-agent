from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agents import LiveLLMAdapter
from character_intelligence.character_draft import CHARACTER_DRAFT_JSON_SCHEMA
from character_intelligence.draft_output import CharacterDraftRecoveryInputV1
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
from character_intelligence.generator_v2 import (
    CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT,
    CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
    CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
    _generation_prompt,
    _proposal_prompt,
    _recovery_prompt,
)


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


def test_model_prose_uses_selected_name_without_a_second_default_identity() -> None:
    prompt = _proposal_prompt(_finalization_input(), authoring_guideline="")
    assert "name or codename can" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
    assert "prose" in CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
    assert "无需额外编造法定真名" in prompt.system_contract
    assert "禁止在正文中复用未选中的命名候选" in prompt.system_contract
    assert "冻结方向明确需要双重身份" in prompt.system_contract
    assert "unselected or rejected" in CHARACTER_GENERATION_V2_SYSTEM_CONTRACT
    assert "Unselected or rejected" in CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT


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


def test_meta_game_terminology_is_reported_and_blocks_strict_proposal_review() -> None:
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        _proposal_payload(background="此后她成了 A 级前台主C。"),
        _finalization_input(),
    )
    assert any(
        issue.field_path == "background" and issue.code == "META_GAME_TERMINOLOGY_LEAK"
        for issue in proposal.field_issues
    )

    with pytest.raises(CharacterDraftProposalError) as captured:
        build_character_draft_from_review(proposal.to_dict(), review_confirmed=True)
    assert captured.value.reason_code == "META_GAME_TERMINOLOGY_LEAK"
    assert captured.value.field_path == "background"


def test_generator_proposal_static_prefix_includes_ability_and_guideline_once() -> None:
    first = _proposal_prompt(
        _finalization_input(),
        authoring_guideline="Synthetic authoring-only guidance.",
        ability_canon="WORLD_ABILITY_CANON: synthetic rule\n",
    )
    second = _proposal_prompt(
        replace(_finalization_input(), request_id="proposal_other_request"),
        authoring_guideline="Synthetic authoring-only guidance.",
        ability_canon="WORLD_ABILITY_CANON: synthetic rule\n",
    )
    expected_prefix = (
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
        + "\n\n"
        + CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
    )

    assert first.request_timeout_seconds == 180.0
    assert first.shared_system_prefix == first.system_contract
    assert first.shared_system_prefix == second.shared_system_prefix
    assert first.shared_system_prefix.startswith("WORLD_ABILITY_CANON: synthetic rule")
    assert "AUTHORING-GUIDELINE-001" in first.system_contract
    messages = LiveLLMAdapter._provider_messages(first)
    assert messages[0]["content"] == first.system_contract
    assert "Synthetic authoring-only guidance." not in messages[1]["content"]
    assert "spec" in first.authoring_payload
    user_text = messages[1]["content"]
    tail = json.loads(user_text)
    for static_part in (
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    ):
        assert static_part not in tail["task_contract"]
        assert json.dumps(static_part, ensure_ascii=False)[1:-1] not in user_text
    assert tail["task_contract"] == ""
    for marker in ("WORLD_ABILITY_CANON", expected_prefix, "Synthetic authoring-only guidance.",
                   "PLAYABLE BANNER REALIZATION FRAMING"):
        assert messages[0]["content"].count(marker) == 1
        assert marker not in user_text
    # Reconstruct the previous wire payload with both static blocks repeated.
    before = LiveLLMAdapter._json({**tail, "task_contract": first.system_contract})
    assert len(before) - len(user_text) >= len(expected_prefix)
    print(f"generator_user_chars before={len(before)} after={len(user_text)} saved={len(before) - len(user_text)}")

    # Only the empty contract remainder and schema precede dynamic spec/evidence.
    tail_keys = list(tail.keys())
    assert tail_keys[0] == "task_contract"
    assert tail_keys.index("task_contract") < tail_keys.index("spec")
    second_user_text = LiveLLMAdapter._provider_messages(second)[1]["content"]
    common_prefix = 0
    for left_char, right_char in zip(user_text, second_user_text):
        if left_char != right_char:
            break
        common_prefix += 1
    assert common_prefix > len(tail["task_contract"])


def test_strict_and_recovery_prompts_send_the_guideline_once_in_system() -> None:
    source = _finalization_input()
    recovery = CharacterDraftRecoveryInputV1(
        original_partial_draft={"name": "Alice"}, missing_fields=("occupation",),
        finalization_input=source,
    )
    for prompt, static in (
        (_generation_prompt(source, authoring_guideline="Test-only method"), CHARACTER_GENERATION_V2_SYSTEM_CONTRACT),
        (_recovery_prompt(recovery, authoring_guideline="Test-only method"), CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT),
    ):
        assert prompt.request_timeout_seconds == 180.0
        messages = LiveLLMAdapter._provider_messages(prompt)
        combined_contract = messages[0]["content"]
        # The JSON contract closes the message; craft prose must not trail it,
        # because the model weights the last instruction most heavily.
        assert combined_contract.endswith(static)
        assert combined_contract.index("AUTHORING_GUIDELINE-001") < combined_contract.index(static)
        user = json.loads(messages[1]["content"])
        assert user.pop("task_contract") == ""
        assert combined_contract.count("Test-only method") == 1
        assert combined_contract.count("PLAYABLE BANNER REALIZATION FRAMING") == 1
        assert "Chinese" in combined_contract and "positive" in combined_contract
        assert "in-world facts" in combined_contract
        assert "without English jargon or negative rule echoes" in combined_contract
        assert "generic battlefield" in combined_contract
        assert "without requiring existing walls, cracks, or cover" in combined_contract
        assert "strong memory anchor" in combined_contract
        assert prompt.system_contract == combined_contract
        assert all(user[key] == value for key, value in prompt.authoring_payload.items())


def test_generation_and_proposal_static_contracts_preserve_craft_section_order() -> None:
    source = _finalization_input()
    # The proposal system message ends with the versioned prompt contract, so
    # that block is its JSON tail; the strict message ends with its own contract.
    for static, prompt, tail in (
        (
            CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
            _generation_prompt(source, authoring_guideline="Test-only method"),
            CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
        ),
        (
            CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
            _proposal_prompt(source, authoring_guideline="Test-only method"),
            CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
        ),
    ):
        assert static.index("DIEGETIC PROSE BOUNDARY") < static.index(
            "PLAYABLE VS NPC FRAMING"
            if "PLAYABLE VS NPC FRAMING" in static
            else "PLAYABLE PROPOSAL REALIZATION"
        )
        messages = LiveLLMAdapter._provider_messages(prompt)
        content = messages[0]["content"]
        assert content.endswith(tail)
        assert content.index("AUTHORING_GUIDELINE-001") < content.index(tail)
        payload = json.loads(messages[1]["content"])
        assert payload["task_contract"] == ""
        assert "AUTHORING_GUIDELINE-001" in content


def test_proposal_system_message_ends_with_the_json_contract() -> None:
    """A proposal call has no structural recovery, so the JSON contract must close it.

    Regression guard: craft prose that trails the output contract makes the model
    answer in prose, and one such answer loses the whole generation.
    """

    source = _finalization_input()
    prompt = _proposal_prompt(source, authoring_guideline="Test-only method")
    content = LiveLLMAdapter._provider_messages(prompt)[0]["content"]

    assert content.endswith(CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT)
    # The tail block owns both the JSON-only instruction and the provider shape.
    assert "Return JSON only" in CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
    assert "proposal_version" in CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
    assert content.rstrip().endswith("}")
    banner_index = content.index("PLAYABLE BANNER REALIZATION FRAMING")
    contract_index = content.index(CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT)
    assert banner_index < contract_index


def test_ability_canon_and_guideline_precede_the_json_contract() -> None:
    """Every static block is still sent once, and none of them trails the contract."""

    source = _finalization_input()
    prompt = _proposal_prompt(
        source,
        authoring_guideline="Test-only method",
        ability_canon="ABILITY_CANON_MARKER",
    )
    content = LiveLLMAdapter._provider_messages(prompt)[0]["content"]

    assert content.startswith("ABILITY_CANON_MARKER")
    assert content.count("ABILITY_CANON_MARKER") == 1
    assert content.count("AUTHORING_GUIDELINE-001") == 1
    assert content.count("PLAYABLE BANNER REALIZATION FRAMING") == 1
    assert content.count(CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT) == 1
    assert (
        content.index("ABILITY_CANON_MARKER")
        < content.index("AUTHORING_GUIDELINE-001")
        < content.index(CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT)
    )
    assert content.endswith(CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT)


def test_rejected_proposal_keeps_a_content_free_parse_shape() -> None:
    """A later reader must be able to tell truncation from prose wrapping."""

    from agents.errors import ModelMalformedResponseError
    from character_intelligence.generator_v2 import CharacterGenerationV2Generator

    shape = "err=expecting_delimiter,line=12,col=340,len=4200,fence=no,starts_brace=yes,ends_brace=no"

    class _BadJsonModel:
        def generate(self, prompt):
            error = ModelMalformedResponseError(
                "provider returned invalid proposal JSON",
                reason_code="FINALIZATION_INVALID_JSON",
            )
            error.finalization_diagnostics = {"contract_reason": "FINALIZATION_INVALID_JSON"}
            error.parse_diagnostic = shape
            raise error

    generator = CharacterGenerationV2Generator(
        _BadJsonModel(),
        authoring_guideline={
            "id": "AUTHORING-GUIDELINE-001",
            "classification": "AUTHORING_GUIDELINE",
            "text": "Test-only method",
        },
        proposal_mode=True,
    )
    result = generator.generate(_finalization_input())

    assert result.status.value == "FAILED"
    assert result.audit.proposal_failure_code == "FINALIZATION_INVALID_JSON"
    assert result.audit.proposal_parse_shape == shape
    # A shape that is not the adapter's fixed format is dropped, never stored.
    assert "len=4200" not in result.audit.proposal_failure_code


def test_unclosed_array_overflow_and_spilled_null_weapon_keys_recover_losslessly() -> None:
    """Array bracket omission inside personality/relationship_ideas must unpack cleanly."""

    overflow_payload = {
        "proposal_version": CHARACTER_DRAFT_PROPOSAL_V1,
        "name": "薇尔汀",
        "occupation": "特殊收容队压制手",
        "social_role": "收容链条行动骨干",
        "design_pitch": "把吊唁作为个人仪式。",
        "personality": [
            "嗓音低缓。",
            "毒舌但不敷衍。",
            "background",
            "她留在收容队完成最后一道工序。",
            "story_hook",
            "她从内袋摸出一枚黄铜活字。",
            "ability_concept",
            "完整念出祝语后浮现铅灰棺线。",
            "knowledge_scope",
            "熟知收容规程与旧城排印。",
            "relationship_ideas",
            [
                "与监守员长期抬杠。",
                "与研究中心保持距离。",
                "visual_direction",
                "黑绿长款封控大衣配黄铜活字。",
                "weapon_design",
                {
                    "name": "铭阖",
                    "category": "偏置共鸣型近身重刃",
                    "form": "宽脊铅灰重刃。",
                    "operation": "按住活字念诵祝语。",
                    "combat_expression": "重击亮起活字压痕。",
                    "special_properties": "铜坠发出合页闷响。",
                    "character_connection": "与排印收藏同源。",
                    "limitations": "读条被打断即作废。",
                    "knowledge_scope": None,
                    "weapon_design": None,
                    "gender_note": "frozen input requires female",
                },
            ],
            "visual_direction_snippet_note",
        ],
    }
    proposal = CharacterDraftProposalV1.from_provider_mapping(
        overflow_payload,
        _finalization_input(),
    )
    assert proposal.personality == ("嗓音低缓。", "毒舌但不敷衍。")
    assert proposal.background == "她留在收容队完成最后一道工序。"
    assert proposal.story_hook == "她从内袋摸出一枚黄铜活字。"
    assert proposal.ability_concept == "完整念出祝语后浮现铅灰棺线。"
    assert proposal.knowledge_scope == "熟知收容规程与旧城排印。"
    assert proposal.relationship_ideas == ("与监守员长期抬杠。", "与研究中心保持距离。")
    assert proposal.visual_direction == "黑绿长款封控大衣配黄铜活字。"
    assert proposal.weapon_design is not None
    assert proposal.weapon_design.name == "铭阖"
    assert proposal.missing_fields == ()
    assert proposal.optional_missing_fields == ()
    assert "personality:unpacked_overflow_fields" in proposal.normalized_fields
    assert "relationship_ideas:unpacked_overflow_fields" in proposal.normalized_fields
    assert "weapon_design:stripped_spilled_sibling_keys" in proposal.normalized_fields
    assert proposal.unmapped_fields["gender_note"] == "frozen input requires female"
    assert "visual_direction_snippet_note" in proposal.unmapped_fields
    assert not any(issue.code == "FIELD_TYPE_INVALID" for issue in proposal.field_issues)

