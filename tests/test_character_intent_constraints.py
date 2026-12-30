from __future__ import annotations

from character_intelligence.intent import (
    parse_character_design_intent,
    parse_explicit_gender_requirement,
)


def test_intent_keeps_age_details_in_the_original_request_only() -> None:
    request = "设计一位寿命远超常人的角色，年龄数字不需要结构化输出。"

    intent = parse_character_design_intent(request)

    assert intent.raw_request == request
    assert not hasattr(intent, "age_requirement")


def test_gender_is_extracted_from_position_attribute_list_without_negation() -> None:
    requirement = parse_explicit_gender_requirement(
        "- 定位：女性、成年人、A 级、前台主 C（main_dps）。"
    )

    assert requirement is not None
    assert requirement.required_value == "女性"
    assert requirement.forbidden_values == ()


def test_gender_position_attribute_does_not_accept_negated_or_audience_terms() -> None:
    for wording in ("定位：非女性", "定位：不是女性", "定位：不要女性", "定位：女性向"):
        requirement = parse_explicit_gender_requirement(wording)
        assert requirement is None or requirement.required_value != "女性"


def test_negated_personality_is_excluded_but_positive_personality_remains() -> None:
    intent = parse_character_design_intent("不要局限于单一“冷静干练特勤风”。")

    assert "冷静" not in intent.personality_keywords
    assert any("局限于单一" in item for item in intent.forbidden_patterns)

    mixed = parse_character_design_intent(
        "不要局限于单一“冷静干练特勤风”。性格温和理性。"
    )
    assert mixed.personality_keywords == ("温柔", "理性")
