"""Behavioral tests for the compact, versioned Planner Naming Proposal."""

from __future__ import annotations

import pytest

from character_intelligence.naming_design import NamingDesignError
from character_intelligence.planner.naming_proposal_v2 import (
    NAMING_PROPOSAL_V2_VERSION,
    naming_proposal_v2_schema,
    validate_naming_proposal_v2,
)


def _proposal() -> dict[str, object]:
    return {
        "proposal_version": NAMING_PROPOSAL_V2_VERSION,
        "candidates": [
            {
                "name": name,
                "identity_kind": "PERSONAL_NAME",
                "identity_rationale": f"{name} is grounded in a person-level detail.",
                "form": "自然中文姓名：合成形式",
                "tradeoffs": "Readable, with an unresolved association risk.",
            }
            for name in ("Avel", "Mira Voss", "Thalen")
        ],
        "selected_candidate_index": 2,
        "selection_rationale": "Mira Voss is clearest aloud and distinguishes this character.",
        "rejected_candidates": [{"candidate_index": 1, "reason": "Less distinct in dialogue."}],
    }


def _validate(proposal: dict[str, object], **options):
    context = {
        "user_texts": (),
        "canon_names": (),
        "reference_names": (),
    }
    context.update(options)
    return validate_naming_proposal_v2(
        proposal,
        **context,
    )


def test_compact_proposal_schema_uses_only_versioned_model_fields():
    schema = naming_proposal_v2_schema()
    root = schema["properties"]
    candidate = root["candidates"]["items"]["properties"]
    rejection = root["rejected_candidates"]["items"]["properties"]

    assert root["proposal_version"]["enum"] == [NAMING_PROPOSAL_V2_VERSION]
    assert schema["required"] == ["candidates", "proposal_version", "selected_candidate_index"]
    assert set(candidate) == {"name", "identity_kind", "identity_rationale", "form", "tradeoffs"}
    assert set(rejection) == {"candidate_index", "reason"}
    assert "candidate_id" not in candidate
    assert "name" not in rejection
    assert schema["additionalProperties"] is False
    old_model_fields = 4 + 9 + 3
    new_model_fields = len(root) + len(candidate) + len(rejection)
    assert old_model_fields == 16
    assert new_model_fields == 12
    assert new_model_fields < old_model_fields


def test_candidate_ids_and_rejection_names_are_resolved_deterministically():
    naming = _validate(_proposal())

    assert [item.candidate_id for item in naming.candidates] == [
        "candidate_1",
        "candidate_2",
        "candidate_3",
    ]
    assert naming.selected_candidate_id == "candidate_2"
    assert naming.selected_name == "Mira Voss"
    assert [(item.candidate_id, item.name, item.reason) for item in naming.rejected_candidates] == [
        ("candidate_1", "Avel", "Less distinct in dialogue.")
    ]
    assert naming.hard_validation == "PASS"


def test_nonselected_candidates_are_not_implicitly_marked_rejected():
    proposal = _proposal()
    proposal["rejected_candidates"] = []

    naming = _validate(proposal)

    assert naming.selected_candidate_id == "candidate_2"
    assert naming.rejected_candidates == ()


def test_missing_optional_creation_content_is_preserved_as_review_required():
    proposal = _proposal()
    proposal["selection_rationale"] = ""
    proposal["rejected_candidates"] = [{"candidate_index": 1}]
    for candidate in proposal["candidates"]:
        candidate.pop("identity_rationale")
        candidate.pop("form")
        candidate.pop("tradeoffs")

    naming = _validate(proposal)
    observations = {item.dimension: item for item in naming.quality_observations}

    assert all(candidate.identity_rationale == "" for candidate in naming.candidates)
    assert all(candidate.naming_style == "" for candidate in naming.candidates)
    assert all(candidate.tradeoffs == "" for candidate in naming.candidates)
    assert naming.rejected_candidates[0].reason == ""
    assert observations["character_naming.selection_reasons"].status == "REVIEW_REQUIRED"
    assert observations["character_naming.rejected_candidates[0].reason"].status == "REVIEW_REQUIRED"
    for index in range(3):
        for field in (
            "identity_rationale",
            "naming_style",
            "cultural_inspiration",
            "phonetic_rationale",
            "character_alignment",
            "tradeoffs",
        ):
            assert observations[f"character_naming.candidates[{index}].{field}"].status == "REVIEW_REQUIRED"


def test_unresolvable_and_ambiguous_rejection_references_are_hard_errors():
    proposal = _proposal()
    proposal["rejected_candidates"] = [{"candidate_index": 4, "reason": "No source."}]
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.REJECTION_REFERENCE"
    assert caught.value.field_path == "character_naming.rejected_candidates[0].candidate_index"

    proposal["rejected_candidates"] = [
        {"candidate_index": 1, "reason": "First reason."},
        {"candidate_index": 1, "reason": "Duplicate reference."},
    ]
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.REJECTION_REFERENCE_UNIQUE"


def test_invalid_name_and_canon_collision_remain_hard_errors():
    proposal = _proposal()
    proposal["candidates"][1]["name"] = "unnamed"
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.PLACEHOLDER"

    proposal = _proposal()
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal, canon_names=("Mira Voss",))
    assert caught.value.validation_rule_id == "NAMING.CANON_COLLISION"


def test_unversioned_or_unknown_proposal_shape_is_not_autodetected():
    old_wire_shape = _proposal()
    old_wire_shape.pop("proposal_version")
    old_wire_shape.pop("selected_candidate_index")
    old_wire_shape["selected_candidate_id"] = "candidate_2"
    old_wire_shape.pop("selection_rationale")
    old_wire_shape["selection_reasons"] = ["A legacy reason."]
    with pytest.raises(NamingDesignError) as caught:
        _validate(old_wire_shape)
    assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"
    assert caught.value.missing_fields == ("proposal_version", "selected_candidate_index")
    assert caught.value.extra_fields == ("selected_candidate_id", "selection_reasons")

    proposal = _proposal()
    proposal["proposal_version"] = "naming_proposal_v1"
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.PROPOSAL_VERSION"

    proposal = _proposal()
    proposal["notes"] = "Not an approved extension."
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"
    assert caught.value.extra_fields == ("notes",)


def test_display_forms_compete_without_invalidating_ordinary_names():
    proposal = _proposal()
    for row, name in zip(proposal["candidates"], ("赵琪", "林悦", "周宁"), strict=True):
        row["name"] = name
    dimension = "character_naming.display_form_diversity"
    assert naming_proposal_v2_schema()["properties"]["candidates"]["minContains"] == 2
    naming = _validate(proposal)
    assert naming.selected_name == "林悦"
    assert any(x.dimension == dimension and x.status == "REVIEW_REQUIRED" for x in naming.quality_observations)
    proposal["candidates"][0].update(name="暮潮", identity_kind="ALIAS", form="艺名")
    proposal["candidates"][2].update(name="弥洛", form="外语音译")
    assert not any(x.dimension == dimension for x in _validate(proposal).quality_observations)


@pytest.mark.parametrize("count", (3, 4, 5))
def test_open_naming_accepts_only_standalone_personal_names(count):
    proposal = _proposal()
    proposal["candidates"] = [
        {"name": name, "identity_kind": "PERSONAL_NAME", "form": form}
        for name, form in (
            ("珞西", "风格化本名"),
            ("弥珂", "纯音韵创作"),
            ("奈弥", "独立音译"),
            ("佩铎", "无姓单名"),
            ("麦斯洱", "纯风格本名"),
        )[:count]
    ]

    naming = _validate(proposal)

    assert naming.hard_validation == "PASS"
    assert naming.selected_name == "弥珂"
    assert all(candidate.identity_kind.value == "PERSONAL_NAME" for candidate in naming.candidates)
    assert not any(
        item.dimension == "character_naming.display_form_diversity"
        for item in naming.quality_observations
    )


def test_zero_based_index_contradictions_fail_closed_and_styles_classify():
    schema = naming_proposal_v2_schema()
    assert "NEVER 0-based" in schema["properties"]["selected_candidate_index"]["description"]
    assert "NEVER 0-based" in schema["properties"]["rejected_candidates"]["items"]["properties"]["candidate_index"]["description"]

    base = {
        "proposal_version": NAMING_PROPOSAL_V2_VERSION,
        "candidates": [
            {"name": "冉汀", "identity_kind": "PERSONAL_NAME", "form": "风格化本名"},
            {"name": "珂米娅", "identity_kind": "PERSONAL_NAME", "form": "音译"},
            {"name": "迅", "identity_kind": "PERSONAL_NAME", "form": "单名"},
            {"name": "二拍", "identity_kind": "CODENAME", "form": "代号"},
        ],
        "selected_candidate_index": 2,
        "selection_rationale": "「珂米娅」在立绘第一眼里最合拍，相比单名「迅」与「冉汀」更适合作为公开显示名。",
        "rejected_candidates": [{"candidate_index": 4, "reason": "「二拍」作为代号成立但作为主称呼会提前剧透机制。"}],
    }
    naming = _validate(base)
    assert naming.selected_name == "珂米娅"
    assert naming.rejected_candidates[0].name == "二拍"
    style_obs = next(item for item in naming.quality_observations if item.dimension == "style_family_diversity")
    assert style_obs.status == "MULTIPLE_FAMILIES_DECLARED"

    # Positive control: comparison mentioning another candidate first still passes when winner matches index.
    compare_ok = {
        **base,
        "selected_candidate_index": 2,
        "selection_rationale": "对照首选与最强替代：「冉汀」轻快但记忆点弱；「珂米娅」三字音译明亮上口，故选为玩家显示名。",
        "rejected_candidates": [{"candidate_index": 3, "reason": "不如「珂米娅」亮眼。"}],
    }
    assert _validate(compare_ok).selected_name == "珂米娅"

    # 0-based slip in selected_candidate_index (wrote 1 for candidates[1] "珂米娅") must fail closed.
    bad_selected = {**base, "selected_candidate_index": 1, "rejected_candidates": []}
    with pytest.raises(NamingDesignError) as caught:
        _validate(bad_selected)
    assert caught.value.validation_rule_id == "NAMING.SELECTED_CANDIDATE"
    assert caught.value.reason_code == "naming_selected_candidate_rationale_mismatch"

    # 0-based slip in rejected_candidates (wrote 3 for candidates[3] "二拍") must fail closed.
    bad_rejected = {
        **base,
        "rejected_candidates": [{"candidate_index": 3, "reason": "「二拍」作为代号成立但作为主称呼会提前剧透机制。"}],
    }
    with pytest.raises(NamingDesignError) as caught:
        _validate(bad_rejected)
    assert caught.value.validation_rule_id == "NAMING.REJECTION_REFERENCE"
    assert caught.value.reason_code == "naming_rejection_reference_reason_mismatch"

