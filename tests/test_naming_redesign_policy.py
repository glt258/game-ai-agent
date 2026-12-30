"""Cross-domain intent policy: proof-based errors, reviewable creative similarity."""

import pytest

from character_intelligence.naming_design import NamingIntent, naming_candidate_diagnostics, naming_generation_guidance


@pytest.mark.parametrize("original,candidate,code", [
    ("纸上远行", "纸上远行", "NAME_UNCHANGED"),
    ("星河归途", "归途星河", "NAME_MECHANICAL_REORDER"),
    ("Last Lantern", "Lantern Last", "NAME_MECHANICAL_REORDER"),
    ("纸上远行", "新版纸上远行", "NAME_DECORATIVE_AFFIX"),
])
def test_redesign_rejects_demonstrable_surface_changes(original, candidate, code):
    diagnostics = naming_candidate_diagnostics(candidate, intent=NamingIntent.REDESIGN, original_name=original)
    assert any(item["severity"] == "HARD_ERROR" and item["rule_code"] == code for item in diagnostics)


@pytest.mark.parametrize("candidate", ["星河的另一端", "归来仍是少年", "请把灯留下", "Encore"])
def test_shared_imagery_or_new_angle_is_not_a_hard_error(candidate):
    diagnostics = naming_candidate_diagnostics(candidate, intent=NamingIntent.REDESIGN, original_name="星河归途")
    assert not any(item["severity"] == "HARD_ERROR" for item in diagnostics)


def test_synonyms_are_reviewable_not_semantically_judged_by_string_threshold():
    diagnostics = naming_candidate_diagnostics("晚风送别", intent=NamingIntent.REDESIGN, original_name="夜风送别")
    assert any(item["severity"] == "DESIGN_WARNING" for item in diagnostics)
    assert not any(item["severity"] == "HARD_ERROR" for item in diagnostics)


def test_rejections_and_intents_are_distinct_and_character_names_allow_separators():
    assert naming_candidate_diagnostics("艾琳·格雷", intent=NamingIntent.NEW) == []
    assert not any(item["severity"] == "HARD_ERROR" for item in naming_candidate_diagnostics(
        "纸上远行", intent=NamingIntent.POLISH, original_name="纸上远行"))
    assert any(item["rule_code"] == "NAME_PREVIOUSLY_REJECTED" for item in naming_candidate_diagnostics(
        "请把灯留下", intent=NamingIntent.REDESIGN, rejected_names=["请把灯留下"]))
    assert "不是润色" in naming_generation_guidance(NamingIntent.REDESIGN)
    assert "明确要求" in naming_generation_guidance(NamingIntent.POLISH)


def test_candidate_template_repetition_stays_warning():
    diagnostics = naming_candidate_diagnostics("灯下等你", intent=NamingIntent.NEW, other_names=["灯下听雨", "灯下看雪"])
    assert any(item["severity"] == "DESIGN_WARNING" for item in diagnostics)
    assert not any(item["severity"] == "HARD_ERROR" for item in diagnostics)
