from __future__ import annotations

from character_intelligence.intent import parse_character_design_intent


def test_intent_keeps_age_details_in_the_original_request_only() -> None:
    request = "设计一位寿命远超常人的角色，年龄数字不需要结构化输出。"

    intent = parse_character_design_intent(request)

    assert intent.raw_request == request
    assert not hasattr(intent, "age_requirement")

