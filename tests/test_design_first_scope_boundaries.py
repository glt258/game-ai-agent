"""Delivery rules at the boundary between Markdown presentation and design content."""

import pytest

from character_intelligence.combat_skillkit_v2 import CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
from web.services.combat_design_first_scope import (
    DeliverableScope,
    design_first_skill_slots,
    resolve_deliverable_scope,
    validate_deliverable,
)


def _plan(numeric: str) -> str:
    return (
        "## 核心玩法\n积攒后释放。\n## 被动\n积蓄标记。\n## 普攻\n连击。\n"
        "## E\n前冲。\n## Q\n引爆。\n## Support\n切入。\n## 联动与操作\n先 E 再 Q。\n"
        "## 命座\n### C1\n扩展范围。\n### C2\n命中后标记延长 2 秒。\n"
        f"### C3\n{CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R}\n"
        "### C4\n降低消耗。\n### C5\n提高伤害。\n### C6\n额外攻击。\n"
        f"## 突破成长\n沿用现有规则。\n## 数值设计\n{numeric}\n"
    )


@pytest.mark.parametrize("brief", [
    "不要重复旧版，完整设计技能、命座、突破和数值设计。",
    "请完整设计技能、命座、突破与数值参考。",
    "禁止越权，生成技能、命座、突破和数值设计。",
    "仅限技能、命座、突破和数值设计。",
])
def test_request_scope_is_local_to_its_instruction(brief):
    full = DeliverableScope.FULL_CHARACTER_DESIGN
    assert resolve_deliverable_scope(brief, None) is full
    assert resolve_deliverable_scope(brief, full) is full


@pytest.mark.parametrize("brief", [
    "请生成技能，不含命座、突破和数值设计。",
    "请生成技能，不要命座，突破和数值参考。",
    "仅限技能。",
])
def test_explicit_growth_exclusions_still_take_precedence(brief):
    assert resolve_deliverable_scope(brief, None) is DeliverableScope.SKILLS_ONLY
    with pytest.raises(ValueError, match="交付范围与 Brief"):
        resolve_deliverable_scope(brief, DeliverableScope.FULL_CHARACTER_DESIGN)


def test_independent_base_rotation_is_not_a_request_for_constellations():
    brief = "请设计技能，基础循环不依赖命座即可完成。"
    assert resolve_deliverable_scope(brief, None) is DeliverableScope.SKILLS_ONLY
    assert resolve_deliverable_scope(brief, "FULL_CHARACTER_DESIGN") is DeliverableScope.FULL_CHARACTER_DESIGN


@pytest.mark.parametrize("numeric", [
    "窗口 6 秒、C2延长2秒等均为 FIXED 参数。",
    "窗口 6 秒、C2 延长 2.0 秒均为固定参数。",
    "窗口 6 秒、C2 延长 2 秒为 FIXED 参数。",
    "等级上限 Lv15（含 C3 +3）。",
])
def test_fixed_reference_formatting_preserves_its_value(numeric):
    assert validate_deliverable(_plan(numeric), DeliverableScope.FULL_CHARACTER_DESIGN) == []


@pytest.mark.parametrize("numeric", [
    "窗口 6 秒、C2 延长 2.1 秒为固定参数。",
    "成长上限 C3 +30。",
    "成长上限 C3 +3.5。",
    "Lv15（C3：伤害提升 80%，C6：追加一次攻击）。",
    "Lv15（C3 +3，额外提高暴击率）。",
    "Lv15（C3 +6）。",
])
def test_annotation_cannot_hide_an_additional_effect(numeric):
    errors = validate_deliverable(_plan(numeric), DeliverableScope.FULL_CHARACTER_DESIGN)
    assert "response.markdown.mixed_constellation_growth" in errors


def test_horizontal_rules_are_not_content_and_emphasis_keeps_slot_identity():
    formatted = _plan("基础值待定。").replace("## 普攻", "## **普攻**").replace("### C2", "### **C2**")
    assert "basic_attack" in design_first_skill_slots(formatted)
    assert validate_deliverable(formatted, DeliverableScope.FULL_CHARACTER_DESIGN) == []
    empty = formatted.replace("积攒后释放。", "---").replace("降低消耗。", "***")
    assert validate_deliverable(empty, DeliverableScope.FULL_CHARACTER_DESIGN) == [
        "response.markdown.constellations.C4", "response.markdown.sections.核心玩法",
    ]
