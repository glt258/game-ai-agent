"""Naming quality warnings must not weaken identity or frozen-name integrity."""

from __future__ import annotations

import pytest

from character_intelligence.naming_design import (
    CharacterNamingDesignV1,
    NamingDesignError,
    validate_character_naming_design,
)
from character_intelligence.planner.character_planner_v2 import (
    PLANNER_V1_SYSTEM_CONTRACT,
    build_character_planner_proposal_schema,
)
from character_intelligence.planner.naming_proposal_v2 import (
    NAMING_PROPOSAL_V2_VERSION,
    naming_proposal_v2_schema,
)


def _proposal() -> dict:
    return {
        "candidates": [
            {
                "candidate_id": f"candidate_{index}",
                "name": name,
                "identity_kind": "PERSONAL_NAME",
                "identity_rationale": "An individual identity, not an occupation.",
                "naming_style": "other: invented personal name",
                "cultural_inspiration": "Unconfirmed; original proposal.",
                "phonetic_rationale": "Reading requires human review.",
                "character_alignment": "A proposed association for review.",
                "tradeoffs": "No verified etymology is claimed.",
            }
            for index, name in enumerate(("Avel", "Mira Voss", "Thalen"))
        ],
        "selected_candidate_id": "candidate_0",
        "selection_reasons": ["A concise proposed name."],
        "rejected_candidates": [],
    }


def _validate(proposal, **kwargs):
    return validate_character_naming_design(
        proposal, user_texts=(), canon_names=(), reference_names=(), **kwargs
    )


def test_near_variants_and_empty_rationale_are_visible_nonblocking_warnings():
    proposal = _proposal()
    proposal["candidates"][1]["name"] = "Aven"
    proposal["candidates"][0]["cultural_inspiration"] = ""
    proposal["selection_reasons"] = []

    naming = _validate(proposal)

    assert naming.selected_name == "Avel"
    assert naming.owner.value == "PLANNER"
    assert naming.hard_validation == "PASS"
    assert naming.candidates[0].cultural_inspiration == ""
    assert naming.selection_reasons == ()
    warnings = [item for item in naming.quality_observations if item.status == "DESIGN_WARNING"]
    assert len(warnings) >= 3
    assert any(item.status == "REVIEW_REQUIRED" for item in naming.quality_observations)
    assert CharacterNamingDesignV1.from_mapping(naming.to_dict()) == naming


def test_duplicate_candidate_id_retains_structured_hard_error():
    proposal = _proposal()
    proposal["candidates"][1]["candidate_id"] = "candidate_0"

    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)

    error = caught.value
    assert error.reason_code == "naming_candidate_id_duplicate"
    assert error.field_path == "character_naming.candidates[1].candidate_id"
    assert error.validation_rule_id == "NAMING.CANDIDATE_ID_UNIQUE"


@pytest.mark.parametrize(
    "field",
    (
        "identity_rationale",
        "naming_style",
        "cultural_inspiration",
        "phonetic_rationale",
        "character_alignment",
        "tradeoffs",
    ),
)
def test_empty_explanation_is_not_fabricated_but_wrong_type_remains_hard(field):
    proposal = _proposal()
    proposal["candidates"][0][field] = " "
    naming = _validate(proposal)
    assert getattr(naming.candidates[0], field) == ""
    assert any(
        item.dimension.endswith(field) and item.status == "DESIGN_WARNING"
        for item in naming.quality_observations
    )

    proposal["candidates"][0][field] = 123
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.field_path == f"character_naming.candidates[0].{field}"
    assert caught.value.validation_rule_id == "NAMING.TEXT_TYPE"


@pytest.mark.parametrize(
    ("change", "rule", "path"),
    (
        ("missing_name", "NAMING.OBJECT_FIELDS", "character_naming.candidates[0].name"),
        ("blank_name", "NAMING.REQUIRED_TEXT", "character_naming.candidates[0].name"),
        ("wrong_name_type", "NAMING.REQUIRED_TEXT", "character_naming.candidates[0].name"),
        ("wrong_kind", "NAMING.IDENTITY_KIND", "character_naming.candidates[0].identity_kind"),
        (
            "missing_selection",
            "NAMING.SELECTED_CANDIDATE",
            "character_naming.selected_candidate_id",
        ),
        (
            "no_valid_selection",
            "NAMING.NO_VALID_SELECTION",
            "character_naming.selected_candidate_id",
        ),
        ("too_few_candidates", "NAMING.CANDIDATE_COUNT", "character_naming.candidates"),
        ("duplicate_name", "NAMING.NAME_UNIQUE", "character_naming.candidates"),
        ("placeholder", "NAMING.PLACEHOLDER", "character_naming.candidates[0].name"),
        ("occupation_kind", "NAMING.OCCUPATION_KIND", "character_naming.candidates[0].name"),
    ),
)
def test_hard_identity_and_structure_rules_remain_blocking(change, rule, path):
    proposal = _proposal()
    first = proposal["candidates"][0]
    if change == "missing_name":
        del first["name"]
    elif change == "blank_name":
        first["name"] = ""
    elif change == "wrong_name_type":
        first["name"] = 42
    elif change == "wrong_kind":
        first["identity_kind"] = "INVENTED_ENUM"
    elif change == "missing_selection":
        proposal["selected_candidate_id"] = "missing"
    elif change == "no_valid_selection":
        proposal["selected_candidate_id"] = "NO_VALID_CANDIDATE"
    elif change == "too_few_candidates":
        proposal["candidates"].pop()
    elif change == "duplicate_name":
        proposal["candidates"][1]["name"] = first["name"]
    elif change == "placeholder":
        first["name"] = "unnamed"
    elif change == "occupation_kind":
        first["identity_kind"] = "OCCUPATION_DESCRIPTION"

    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == rule
    assert caught.value.field_path == path


@pytest.mark.parametrize(
    ("source", "rule"),
    (
        ("canon_names", "NAMING.CANON_COLLISION"),
        ("reference_names", "NAMING.REFERENCE_COLLISION"),
    ),
)
def test_protected_names_are_not_downgraded_to_quality_warnings(source, rule):
    options = {"user_texts": (), "canon_names": (), "reference_names": ()}
    options[source] = ("Avel",)
    with pytest.raises(NamingDesignError) as caught:
        validate_character_naming_design(_proposal(), **options)
    assert caught.value.validation_rule_id == rule
    assert caught.value.field_path == "character_naming.candidates[0].name"


def test_frozen_hard_validation_and_name_owner_remain_required():
    frozen = _validate(_proposal()).to_dict()
    for key, value, rule in (
        ("hard_validation", "DESIGN_WARNING", "NAMING.FROZEN_HARD_STATUS"),
        ("owner", "APPROVED", "NAMING.OWNER"),
        ("selected_name", "", "NAMING.REQUIRED_TEXT"),
    ):
        with pytest.raises(NamingDesignError) as caught:
            CharacterNamingDesignV1.from_mapping({**frozen, key: value})
        assert caught.value.validation_rule_id == rule


def test_missing_explanation_key_is_still_a_structure_error():
    proposal = _proposal()
    del proposal["candidates"][0]["cultural_inspiration"]
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.field_path == "character_naming.candidates[0].cultural_inspiration"
    assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"


def test_occupation_collision_and_conflicting_user_ownership_remain_hard():
    proposal = _proposal()
    proposal["candidates"][0]["name"] = "Avel engineer"
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal, occupation_context=("engineer",))
    assert caught.value.validation_rule_id == "NAMING.OCCUPATION_COLLISION"

    with pytest.raises(NamingDesignError) as caught:
        validate_character_naming_design(
            _proposal(),
            user_texts=("角色名为「Alice」，角色名为「Bella」",),
            canon_names=(),
            reference_names=(),
        )
    assert caught.value.validation_rule_id == "NAMING.USER_NAME_CONFLICT"


def test_empty_rejection_reason_is_retained_for_review_without_fabrication():
    proposal = _proposal()
    proposal["rejected_candidates"] = [{"candidate_id": "other", "name": "Neris", "reason": ""}]
    naming = _validate(proposal)
    assert naming.rejected_candidates[0].reason == ""
    assert any(
        item.dimension == "character_naming.rejected_candidates[0].reason"
        and item.status == "DESIGN_WARNING"
        for item in naming.quality_observations
    )


@pytest.mark.parametrize(
    "field", ("explanation", "rationale", "naming_rationale", "selection_explanation", "notes")
)
def test_unversioned_supplemental_explanation_is_rejected(field):
    """The normalized design validator is not a second model-output contract."""
    proposal = _proposal()
    proposal[field] = "A supplemental suggestion, not verified Canon."
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"
    assert caught.value.extra_fields == (field,)


def test_missing_and_extra_fields_are_reported_separately_without_values():
    proposal = _proposal()
    del proposal["selected_candidate_id"]
    proposal["selected_name"] = "sensitive-synthetic-name"
    proposal["notes"] = "sensitive-synthetic-note"
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    error = caught.value
    assert error.validation_rule_id == "NAMING.OBJECT_FIELDS"
    assert error.field_path == "character_naming"
    assert error.missing_fields == ("selected_candidate_id",)
    assert error.extra_fields == ("notes", "selected_name")
    assert "sensitive-synthetic" not in str(error)


@pytest.mark.parametrize(
    "field",
    ("candidates", "selected_candidate_id", "selection_reasons", "rejected_candidates"),
)
def test_supplemental_explanation_cannot_replace_any_required_field(field):
    proposal = _proposal()
    del proposal[field]
    proposal["explanation"] = "No substitute for a required field."
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.missing_fields == (field,)


@pytest.mark.parametrize("value", (None, 42, [], {}, "x" * 1001))
def test_supplemental_explanation_content_is_not_an_accepted_design_field(value):
    proposal = _proposal()
    proposal["notes"] = value
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"
    assert caught.value.extra_fields == ("notes",)


def test_supplemental_explanation_length_boundary():
    proposal = _proposal()
    proposal["notes"] = "x" * 1000
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.extra_fields == ("notes",)


@pytest.mark.parametrize("field", ("selected_name", "owner", "hard_validation", "faction_id"))
def test_unrecognized_or_authority_fields_are_never_normalized(field):
    proposal = _proposal()
    proposal[field] = "not-authoritative"
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.missing_fields == ()
    assert caught.value.extra_fields == (field,)


@pytest.mark.parametrize("change", ("invalid_id", "wrong_type", "canon_collision"))
def test_normalization_still_reaches_strict_naming_validation(change):
    proposal = _proposal()
    options = {}
    if change == "invalid_id":
        proposal["selected_candidate_id"] = "missing"
        rule = "NAMING.SELECTED_CANDIDATE"
    elif change == "wrong_type":
        proposal["candidates"][0]["identity_rationale"] = 42
        rule = "NAMING.TEXT_TYPE"
    else:
        options["canon_names"] = ("Avel",)
        rule = "NAMING.CANON_COLLISION"
    with pytest.raises(NamingDesignError) as caught:
        validate_character_naming_design(
            proposal, user_texts=(), canon_names=options.get("canon_names", ()), reference_names=()
        )
    assert caught.value.validation_rule_id == rule


def test_nested_candidate_fields_and_frozen_fields_remain_closed():
    proposal = _proposal()
    proposal["candidates"][0]["notes"] = "Not an accepted candidate field."
    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)
    assert caught.value.missing_fields == ()
    assert caught.value.extra_fields == ("notes",)
    assert caught.value.field_path == "character_naming.candidates[0]"

    frozen = _validate(_proposal()).to_dict()
    frozen["notes"] = "Not a frozen field."
    with pytest.raises(NamingDesignError) as caught:
        CharacterNamingDesignV1.from_mapping(frozen)
    assert caught.value.extra_fields == ("notes",)


def test_standard_naming_wire_object_remains_valid():
    assert _validate(_proposal()).selected_name == "Avel"


def test_planner_prompt_and_provider_schema_state_exact_naming_field_names():
    naming_schema = build_character_planner_proposal_schema()["properties"]["character_naming"]
    proposal_schema = naming_proposal_v2_schema()
    candidate_fields = set(naming_schema["properties"]["candidates"]["items"]["properties"])

    assert naming_schema == proposal_schema
    assert "versioned `naming_proposal_v2` contract" in PLANNER_V1_SYSTEM_CONTRACT
    assert "Do not output `candidate_id`" in PLANNER_V1_SYSTEM_CONTRACT
    assert "do not output `naming_style`" in PLANNER_V1_SYSTEM_CONTRACT
    assert "do not repeat the candidate's name or ID" in PLANNER_V1_SYSTEM_CONTRACT
    assert naming_schema["properties"]["proposal_version"]["enum"] == [
        NAMING_PROPOSAL_V2_VERSION
    ]
    assert naming_schema["required"] == [
        "candidates", "proposal_version", "selected_candidate_index"
    ]
    assert naming_schema["additionalProperties"] is False
    assert candidate_fields == {
        "name", "identity_kind", "identity_rationale", "form", "tradeoffs"
    }
    assert "cultural_inspiration" not in candidate_fields
    assert "selected_candidate_id" not in naming_schema["properties"]


def test_unversioned_root_aliases_are_not_normalized_by_design_validator():
    for field in ("selection_rationale", "coverage_notes", "naming_context"):
        proposal = _proposal()
        proposal[field] = "Unversioned model-only field."
        with pytest.raises(NamingDesignError) as caught:
            _validate(proposal)
        assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"
        assert caught.value.extra_fields == (field,)


def test_form_is_only_interpreted_by_the_versioned_proposal_adapter():
    proposal = _proposal()
    candidate = proposal["candidates"][0]
    del candidate["naming_style"]
    candidate["form"] = "自然中文姓名：合成命名形式"

    with pytest.raises(NamingDesignError) as caught:
        _validate(proposal)

    assert caught.value.validation_rule_id == "NAMING.OBJECT_FIELDS"
    assert caught.value.field_path == "character_naming.candidates[0].naming_style"
    assert caught.value.missing_fields == ("naming_style",)
    assert caught.value.extra_fields == ("form",)
