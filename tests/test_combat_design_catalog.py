from __future__ import annotations

import pytest
import yaml

from pathlib import Path

from combat_semantics.design_catalog import (
    CombatDesignCatalog,
    CombatDesignCatalogError,
    load_combat_design_catalog,
)
from knowledge.loader import load_canon, load_yaml


def test_catalog_loads_confirmed_taxonomies_and_separates_experimental_mechanics() -> None:
    catalog = load_combat_design_catalog()

    attributes = catalog.list_records(category="attribute")
    assert [(record["id"], record["name"]) for record in attributes] == [
        ("electromagnetic", "电磁"),
        ("frost", "凝霜"),
        ("heat", "灼热"),
        ("interference", "干涉"),
        ("kinetic", "动能"),
        ("sonic", "声振"),
    ]
    assert all(record["design_status"] == "CONFIRMED_DESIGN" for record in attributes)
    assert all(record["mechanic_status"] == "EXPERIMENTAL_FIXTURE" for record in attributes)

    archetypes = catalog.list_records(category="archetype")
    assert {record["id"] for record in archetypes} == {
        "assault",
        "breaker",
        "catalyst",
        "coordinator",
        "amplifier",
        "guard",
    }
    assert all(record["design_status"] == "CONFIRMED_DESIGN" for record in archetypes)
    assert all(record["mechanic_status"] == "EXPERIMENTAL_FIXTURE" for record in archetypes)
    expected_prototypes = {
        "assault": {"assault-chain", "assault-window"},
        "breaker": {"breaker-heavy", "breaker-counter"},
        "catalyst": {"catalyst-builder", "catalyst-converter"},
        "coordinator": {"coordinator-trigger", "coordinator-resource"},
        "amplifier": {"amplifier-window", "amplifier-reaction"},
        "guard": {"guard-barrier", "guard-counter"},
    }
    for archetype in archetypes:
        assert archetype["confirmed_scope"] == "taxonomy_name_and_stable_id"
        assert archetype["mechanic_approval_status"] == "NOT_FOUND_IN_REVIEWED_SOURCES"
        assert {
            prototype["prototype_id"]
            for prototype in archetype["historical_mechanisms"]
        } == expected_prototypes[archetype["id"]]
        assert all(
            prototype["simulator_action_economy"]["values_status"]
            == "SIMULATOR_FIXTURE_ONLY"
            for prototype in archetype["historical_mechanisms"]
        )
        assert archetype["c3_runtime_coverage"]["status"] == "EXPERIMENTAL_MAPPING_ONLY"
        assert archetype["differentiation_assessment"]["combat_role_profile_mapping"] == "NONE"

    role_boundary = catalog.get("archetype-vs-combat-role-profile")
    assert role_boundary is not None
    assert "没有正式一对一映射" in role_boundary["statement"]

    coordinator = catalog.get("coordinator")
    assert coordinator is not None
    resource_followup = next(
        prototype
        for prototype in coordinator["historical_mechanisms"]
        if prototype["prototype_id"] == "coordinator-resource"
    )
    assert resource_followup["simulator_parameters"]["followup_damage_multiplier"] == 1.3
    assert "协击演员处于后台" in resource_followup["combat_links"]["front_and_back"]


def test_catalog_keeps_unapproved_reactions_as_experimental_fixtures() -> None:
    catalog = load_combat_design_catalog()

    assert catalog.list_records(category="reaction") == ()
    reactions = catalog.list_records(category="reaction_experiment")
    expected_ids = {
        "kinetic-sonic",
        "sonic-electromagnetic",
        "electromagnetic-frost",
        "frost-heat",
        "heat-interference",
        "interference-kinetic",
        "generic-electromagnetic-heat",
        "generic-electromagnetic-interference",
        "generic-electromagnetic-kinetic",
        "generic-frost-interference",
        "generic-frost-kinetic",
        "generic-frost-sonic",
        "generic-heat-kinetic",
        "generic-heat-sonic",
        "generic-interference-sonic",
    }
    assert {record["id"] for record in reactions} == expected_ids
    assert all(record["design_status"] == "EXPERIMENTAL_FIXTURE" for record in reactions)
    assert all(record["source_refs"] for record in reactions)
    assert all(
        record["approval_status"] == "NOT_FOUND_IN_REVIEWED_SOURCES"
        for record in reactions
    )

    named = catalog.get("sonic-electromagnetic")
    assert named is not None
    assert named["prototype_summary"] == "连锁伤害"
    assert named["prototype_parameters"]["damage_multiplier"] == 0.82
    assert "没有二次跳转" in named["runtime_effect_note"]

    generic_ids = {record_id for record_id in expected_ids if record_id.startswith("generic-")}
    generic_records = [catalog.get(record_id) for record_id in generic_ids]
    assert all(record is not None for record in generic_records)
    assert all(record["independent_design_found"] is False for record in generic_records)
    assert all(
        record["prototype_parameters"]["damage_multiplier"] == 0.48
        and record["prototype_parameters"]["stagger"] == 5.0
        for record in generic_records
    )

    runtime = named["historical_runtime_contract"]
    assert runtime["id"] == "reaction-runtime-v0_3-shared"
    assert runtime["design_status"] == "EXPERIMENTAL_FIXTURE"
    assert "0.34" in runtime["trigger"]
    assert "0.32" in runtime["state_consumption"]
    assert "2.25s" in runtime["cooldown"]
    assert any(source.startswith("workreport:") for source in runtime["source_refs"])


def test_catalog_rejects_promoting_the_shared_reaction_fixture_contract() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    source_path = (
        repository_root
        / "src/along_street_resources/data/combat_design/combat_design_v1.yaml"
    )
    document = load_yaml(source_path)
    document["reaction_registry"]["historical_runtime_contract"][
        "design_status"
    ] = "CONFIRMED_DESIGN"

    try:
        CombatDesignCatalog(document)
    except CombatDesignCatalogError as error:
        assert "experimental contract" in str(error)
    else:
        raise AssertionError("historical reaction Runtime contract must remain experimental")


def test_skill_slot_contract_preserves_confirmed_distinctions_and_c0_fixture() -> None:
    catalog = load_combat_design_catalog()
    contract = catalog.get("skill-slot-contract-v1")

    assert contract is not None
    assert [slot["id"] for slot in contract["slots"]] == [
        "passive",
        "E",
        "Q",
        "support",
        "R",
    ]
    assert any(
        "不得假设所有 Q 使用统一能量门槛" in rule
        for rule in contract["slots"][2]["confirmed_rules"]
    )
    assert "普通角色切换和旧 assist 事件本身不等同于支援技。" in contract["slots"][3]["confirmed_rules"]
    assert "普通 counter 不能自动推断为 R。" in contract["slots"][4]["confirmed_rules"]

    slot_records = {slot["id"]: slot for slot in contract["slots"]}
    assert set(slot_records) == {"passive", "E", "Q", "support", "R"}
    expected_dimensions = {
        "purpose",
        "operation_and_trigger",
        "release_eligibility",
        "resource_and_gain",
        "cooldown_and_action_limits",
        "state_and_damage_resolution",
        "source_attribution",
        "cross_skill_synergy",
        "character_switching",
        "negative_controls_and_limits",
    }
    assert all(
        set(slot["contract_dimensions"]) == expected_dimensions
        and slot["formal_approval_status"].endswith("NOT_FOUND")
        for slot in slot_records.values()
    )
    expected_fixtures = {
        "passive": {"c11.p01.passive.afterimage"},
        "E": {"c11.p01.e.field_cut", "c11.p06.e.returning_pulse"},
        "Q": {"c11.p01.q.terminal_arc"},
        "support": {"c12.team_shared_support_meter", "c12.p06.support.entry_pulse"},
        "R": {"c13.r_eligibility.e_direct.same_target", "c13.p01.r.guard_slice"},
    }
    for slot_id, slot in slot_records.items():
        assert {
            fixture["fixture_id"] for fixture in slot["historical_runtime_fixtures"]
        } == expected_fixtures[slot_id]
        assert all(
            fixture["design_status"] == "EXPERIMENTAL_FIXTURE"
            and fixture["formal_approval_status"] == "NOT_FOUND_IN_REVIEWED_SOURCES"
            for fixture in slot["historical_runtime_fixtures"]
        )

    assert len(contract["cross_slot_experimental_links"]["links"]) == 5
    authoring_boundary = contract["skill_design_authoring_boundary"]
    assert authoring_boundary["status"] == "APPROVED_FOR_FEATURE_FREEZE"
    assert authoring_boundary["runtime_features"] == {
        "feature_flag": "OFF",
        "record_only": True,
    }

    source_semantics = contract["source_semantics"]
    assert set(source_semantics["fields"]) == {
        "skill_slot",
        "source_skill_id",
        "action_kind",
        "trigger_kind",
        "actor_id",
        "owner_actor_id",
        "action_id",
        "cause_damage_id",
    }
    compatibility = source_semantics["compatibility_contract"]
    assert compatibility["design_status"] == "EXPERIMENTAL_FIXTURE"
    assert "unknown_legacy" in compatibility["field_values"]["skill_slot"]
    assert "不能从 counter、assist 或通用 skill 类型推断技能槽位。" in compatibility[
        "legacy_source_boundary"
    ]


def test_studio_publication_keeps_catalog_available_without_claiming_skill_approval(tmp_path):
    """A newly published character has no entry in the independent combat registry yet."""
    public = Path(__file__).resolve().parents[1] / "src/along_street_resources/public/combat_design"
    document = load_yaml(public / "combat_design_public_v1.yaml")
    registry = tmp_path / "combat_design/combat_design_v1.yaml"
    registry.parent.mkdir()
    registry.write_text(yaml.safe_dump(document), encoding="utf-8")
    characters = tmp_path / "characters/characters.yaml"
    characters.parent.mkdir()
    studio_id = "char_studio_" + "a" * 24
    character = {
        "id": studio_id, "name": {"display_name": "合成角色"},
        "studio_origin": {"proposal_id": "example-proposal", "revision": 1},
    }
    characters.write_text(yaml.safe_dump({"characters": [character]}), encoding="utf-8")
    row = load_combat_design_catalog(tmp_path).get(studio_id)
    assert row["name"] == "合成角色"
    assert row["approved_skill_ids"] == []
    assert row["unresolved_slots"] == ["passive", "E", "Q", "support", "R"]
    assert row["experimental_actor_link"] == "NONE"
    assert load_yaml(registry)["character_combat_references"] == []

    # An explicit reference wins, and an ordinary missing or stale ID remains an error.
    document["character_combat_references"] = [
        {"id": studio_id, "name": "explicit", "character_source": "characters/characters.yaml"}
    ]
    registry.write_text(yaml.safe_dump(document), encoding="utf-8")
    assert load_combat_design_catalog(tmp_path).get(studio_id)["name"] == "explicit"
    characters.write_text(yaml.safe_dump({"characters": [{"id": "another"}]}), encoding="utf-8")
    with pytest.raises(CombatDesignCatalogError, match="character coverage references drifted"):
        load_combat_design_catalog(tmp_path)


def test_character_coverage_matches_all_current_characters_and_player_protagonist() -> None:
    catalog = load_combat_design_catalog()
    canon = load_canon()
    expected = {record["id"] for record in canon["characters"]}
    expected.add("player_defined_protagonist")

    references = catalog.all_records(category="character_combat_reference")
    assert {record["id"] for record in references} == expected
    assert len(references) == len(expected)
    assert all(record["coverage_status"].startswith("NO_APPROVED_") for record in references)
    assert all(record["approved_skill_ids"] == [] for record in references)
    assert all(record["historical_experimental_skill_ids"] == [] for record in references)
    assert all(record["experimental_actor_link"] == "NONE" for record in references)
    assert all(
        record["unresolved_slots"] == ["passive", "E", "Q", "support", "R"]
        for record in references
    )

    protagonist = catalog.get("player_defined_protagonist")
    assert protagonist is not None
    assert protagonist["coverage_status"] == "NO_APPROVED_BATTLE_SKILL_FROM_BIAS"
    assert protagonist["world_canon_growth_reference"]["status"] == (
        "CONFIRMED_WORLD_BIBLE_GROWTH_RULE"
    )
    assert protagonist["world_canon_growth_reference"]["skill_mapping"] == "NONE"
    assert protagonist["historical_skill_archive"]["original_skill_card_status"] == (
        "SOURCE_NOT_LOCATED"
    )
    assert protagonist["historical_skill_archive"]["rejected_character_record"]["status"] == (
        "HISTORICAL_REJECTED"
    )
    assert "不得根据名称推导战斗属性、职业或 E/Q/support/R" in protagonist[
        "confirmed_boundary"
    ]


def test_archetypes_keep_all_five_slots_unmapped_and_c3_fixtures_separate() -> None:
    catalog = load_combat_design_catalog()
    expected_slots = {"passive", "E", "Q", "support", "R"}
    archetypes = catalog.list_records(category="archetype")

    assert len(archetypes) == 6
    for archetype in archetypes:
        matrix = archetype["skill_slot_relationships"]
        assert matrix["formal_status"] == "NO_APPROVED_CLASS_SKILL_MAPPING"
        assert set(matrix["slots"]) == expected_slots
        assert set(matrix["unassigned_v0_3_prototype_ids"]) == {
            item["prototype_id"] for item in archetype["historical_mechanisms"]
        }
        assert "non-character test actor" in matrix["mapping_boundary"]

    coordinator = catalog.get("coordinator")
    assert coordinator is not None
    assert "不等于 support" in coordinator["skill_slot_relationships"]["slots"]["support"]

    guard = catalog.get("guard")
    assert guard is not None
    assert "counter prototype" in guard["skill_slot_relationships"]["slots"]["R"]


def test_core_mechanics_proposal_stays_pending_and_does_not_change_formal_mappings() -> None:
    catalog = load_combat_design_catalog()
    archetypes = catalog.list_records(category="archetype")

    assert len(archetypes) == 6
    for archetype in archetypes:
        proposal = archetype["core_mechanics_proposal_v1"]
        assert proposal["status"] == "DESIGN_PROPOSAL"
        assert proposal["review_status"] == "PENDING_HUMAN_REVIEW"
        assert proposal["skill_slot_mapping_status"] == "NONE"
        assert archetype["mechanic_status"] == "EXPERIMENTAL_FIXTURE"
        assert archetype["skill_slot_relationships"]["formal_status"] == (
            "NO_APPROVED_CLASS_SKILL_MAPPING"
        )
        proposal_v1_1 = archetype["core_mechanics_proposal_v1_1"]
        assert proposal_v1_1["status"] == "DESIGN_PROPOSAL"
        assert proposal_v1_1["review_status"] == "PENDING_HUMAN_REVIEW"
        assert proposal_v1_1["prototype_status"] == "ANONYMOUS_DESIGN_TEST_ONLY"
        assert proposal_v1_1["character_id_assignment"] == "NONE"
        assert proposal_v1_1["skill_slot_mapping_status"] == "NONE"
        assert proposal_v1_1["numeric_values_status"] == "NOT_APPROVED"

    assault = catalog.get("assault")
    assert assault is not None
    assert assault["core_mechanics_proposal_v1"]["proposal_id"] == (
        "assault-core-mechanics-v1.0"
    )
    assert any(
        "保留部分连段进度" in option
        for option in assault["core_mechanics_proposal_v1"]["advanced_mechanic"][
            "integration_options_unselected"
        ]
    )
    catalyst = catalog.get("catalyst")
    assert catalyst is not None
    assert len(
        catalyst["core_mechanics_proposal_v1_1"]["control_implementation_options"]
    ) == 3


def test_full_design_v1_2_is_indexed_as_pending_anonymous_prototypes() -> None:
    catalog = load_combat_design_catalog()

    results = catalog.search(
        "ALONG_STREET_COMBAT_FULL_DESIGN_V1_2",
        category="archetype",
        limit=6,
    )

    assert {record["id"] for record in results} == {
        "assault",
        "breaker",
        "catalyst",
        "coordinator",
        "amplifier",
        "guard",
    }
    prototype_ids: list[str] = []
    for record in results:
        proposal = record["core_mechanics_proposal_v1_2"]
        assert proposal["status"] == "DESIGN_PROPOSAL"
        assert proposal["review_status"] == "PENDING_HUMAN_REVIEW"
        assert proposal["prototype_status"] == "ANONYMOUS_DESIGN_TEST_ONLY"
        assert proposal["character_id_assignment"] == "NONE"
        assert proposal["formal_skillkit_assignment"] == "NONE"
        assert proposal["skill_slot_mapping_status"] == "NONE"
        assert proposal["runtime_enablement_status"] == "NONE"
        assert proposal["numeric_values_status"] == "NOT_APPROVED"
        assert proposal["document_ref"] == (
            "docs/along_street_combat_full_design_v1_2.md"
        )
        prototype_ids.extend(proposal["prototype_ids"])

    assert len(prototype_ids) == 12
    assert len(set(prototype_ids)) == 12


def test_archetype_history_records_keep_role_specific_action_costs_and_boundaries() -> None:
    catalog = load_combat_design_catalog()

    breaker = catalog.get("breaker")
    catalyst = catalog.get("catalyst")
    guard = catalog.get("guard")
    assert breaker is not None and catalyst is not None and guard is not None

    breaker_counter = next(
        item for item in breaker["historical_mechanisms"]
        if item["prototype_id"] == "breaker-counter"
    )
    assert breaker_counter["activation_mode"] == "counter"
    assert breaker_counter["simulator_parameters"]["counter_window_seconds"] == 0.22
    assert "reaction_window_seconds" in " ".join(
        breaker_counter["validation_and_risks"]
    )

    catalyst_converter = next(
        item for item in catalyst["historical_mechanisms"]
        if item["prototype_id"] == "catalyst-converter"
    )
    assert catalyst_converter["simulator_parameters"]["reaction_damage_multiplier"] == 1.25
    assert catalyst_converter["simulator_action_economy"]["resource_cost"] == 14.0

    guard_counter = next(
        item for item in guard["historical_mechanisms"]
        if item["prototype_id"] == "guard-counter"
    )
    assert "最大 HP 比例护盾池" in " ".join(guard_counter["validation_and_risks"])


def test_experimental_actor_fixtures_are_not_character_registry_records() -> None:
    catalog = load_combat_design_catalog()
    actors = catalog.list_records(category="experimental_actor_fixture")

    assert {record["id"] for record in actors} == {f"P{index:02d}" for index in range(1, 7)}
    assert all(record["design_status"] == "EXPERIMENTAL_FIXTURE" for record in actors)
    assert all(record["is_character_registry_record"] is False for record in actors)
    assert all(record["source_refs"] for record in actors)


def test_catalog_lists_empty_confirmed_categories_and_validates_filters() -> None:
    catalog = load_combat_design_catalog()

    assert "reaction" in catalog.categories
    assert catalog.list_records(category="reaction") == ()
    try:
        catalog.list_records(category="missing-category")
    except ValueError as error:
        assert "unknown combat design category" in str(error)
    else:
        raise AssertionError("unknown catalog category should fail closed")


def test_repository_file_sources_in_combat_design_registry_resolve() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    source_path = (
        repository_root
        / "src/along_street_resources/data/combat_design/combat_design_v1.yaml"
    )
    document = load_yaml(source_path)
    missing: list[str] = []

    def visit(value: object) -> None:
        if isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, str) and value.startswith(
            ("src/", "docs/", "experiments/", "knowledge/")
        ):
            if not (repository_root / value).is_file():
                missing.append(value)

    visit(document)
    assert missing == []


def test_full_design_v1_3_is_indexed_without_promoting_prototypes() -> None:
    catalog = load_combat_design_catalog()
    records = catalog.search(
        "ALONG_STREET_COMBAT_FULL_DESIGN_V1_3",
        category="archetype",
        limit=6,
    )

    assert {record["id"] for record in records} == {
        "assault",
        "breaker",
        "catalyst",
        "coordinator",
        "amplifier",
        "guard",
    }
    prototype_ids: list[str] = []
    for record in records:
        proposal = record["core_mechanics_proposal_v1_3"]
        assert proposal["status"] == "DESIGN_PROPOSAL"
        assert proposal["review_status"] == "PENDING_HUMAN_REVIEW"
        assert proposal["prototype_status"] == "ANONYMOUS_DESIGN_TEST_ONLY"
        assert proposal["character_id_assignment"] == "NONE"
        assert proposal["formal_skillkit_assignment"] == "NONE"
        assert proposal["skill_slot_mapping_status"] == "NONE"
        assert proposal["candidate_skill_slots"] == [
            "passive",
            "E",
            "Q",
            "support",
            "R",
        ]
        assert proposal["formal_skill_slot_status"] == "NOT_APPROVED"
        assert proposal["runtime_enablement_status"] == "NONE"
        assert proposal["numeric_values_status"] == "NOT_APPROVED"
        assert proposal["reaction_status"] == "UNAPPROVED_RULES_NOT_ASSUMED"
        assert proposal["document_ref"] == (
            "docs/along_street_combat_full_design_v1_3.md"
        )
        prototype_ids.extend(proposal["prototype_ids"])

    assert len(prototype_ids) == 12
    assert len(set(prototype_ids)) == 12


pytestmark = pytest.mark.private_canon
