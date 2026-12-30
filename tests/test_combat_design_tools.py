from __future__ import annotations

import pytest

from agents import AgentToolError, CombatDesignToolbox


def test_agent_toolbox_reads_confirmed_attribute_taxonomy_from_real_loader() -> None:
    toolbox = CombatDesignToolbox()

    result = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "attribute"},
    )

    records = result.observation["results"]
    assert {record["id"] for record in records} == {
        "kinetic",
        "heat",
        "frost",
        "electromagnetic",
        "sonic",
        "interference",
    }
    assert result.allowed_source_ids == frozenset(record["id"] for record in records)
    assert all(record["design_status"] == "CONFIRMED_DESIGN" for record in records)
    assert all(record["mechanic_status"] == "EXPERIMENTAL_FIXTURE" for record in records)
    assert result.audit.tool_name == "list_combat_design"


def test_agent_can_distinguish_confirmed_reactions_from_prototypes_and_class_fixtures() -> None:
    toolbox = CombatDesignToolbox()

    approved = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "reaction"},
    )
    prototypes = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "reaction_experiment", "limit": 20},
    )
    archetypes = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "archetype"},
    )

    assert approved.observation["results"] == []
    expected_reaction_ids = {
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
    assert {record["id"] for record in prototypes.observation["results"]} == expected_reaction_ids
    assert all(
        record["design_status"] == "EXPERIMENTAL_FIXTURE"
        for record in prototypes.observation["results"]
    )
    assert all(
        record["historical_runtime_contract"]["id"] == "reaction-runtime-v0_3-shared"
        for record in prototypes.observation["results"]
    )
    assert {record["id"] for record in archetypes.observation["results"]} == {
        "assault",
        "breaker",
        "catalyst",
        "coordinator",
        "amplifier",
        "guard",
    }
    assert all(len(record["historical_mechanisms"]) == 2 for record in archetypes.observation["results"])
    assert all(
        record["mechanic_approval_status"] == "NOT_FOUND_IN_REVIEWED_SOURCES"
        for record in archetypes.observation["results"]
    )


def test_agent_search_and_get_expose_skill_boundaries_and_experiment_state() -> None:
    toolbox = CombatDesignToolbox()

    support = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "普通角色切换 支援技",
            "category": "skill_slot_contract",
        },
    )
    prototype = toolbox.execute(
        tool_name="search_combat_design",
        arguments={"query": "震裂", "category": "reaction_experiment"},
    )
    character_coverage = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "character_combat_reference", "limit": 20},
    )
    experimental_status = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "recovery_status", "design_status": "EXPERIMENTAL_FIXTURE"},
    )
    contract = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "skill-slot-contract-v1"},
    )

    assert support.observation["results"][0]["id"] == "skill-slot-contract-v1"
    support_rules = support.observation["results"][0]["slots"][3]["confirmed_rules"]
    assert any("普通角色切换" in rule for rule in support_rules)
    assert prototype.observation["results"][0]["id"] == "kinetic-sonic"
    assert prototype.observation["results"][0]["design_status"] == "EXPERIMENTAL_FIXTURE"
    assert len(character_coverage.observation["results"]) == 14
    assert "player_defined_protagonist" in character_coverage.allowed_source_ids
    assert contract.observation["result"]["id"] == "skill-slot-contract-v1"
    assert contract.observation["result"]["source_semantics"]["compatibility_contract"][
        "design_status"
    ] == "EXPERIMENTAL_FIXTURE"
    r_rules = contract.observation["result"]["slots"][4]["confirmed_rules"]
    assert any("普通 counter 不能自动推断为 R" in rule for rule in r_rules)
    assert "recovery-experimental-combat-foundation-v0-4" in experimental_status.allowed_source_ids


def test_agent_can_retrieve_generic_reaction_history_without_promoting_it() -> None:
    toolbox = CombatDesignToolbox()

    generic = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "generic-frost-kinetic"},
    )
    search = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "无独立设计",
            "category": "reaction_experiment",
            "limit": 20,
        },
    )

    record = generic.observation["result"]
    assert record["design_status"] == "EXPERIMENTAL_FIXTURE"
    assert record["independent_design_found"] is False
    assert record["prototype_parameters"]["damage_multiplier"] == 0.48
    assert record["historical_runtime_contract"]["id"] == "reaction-runtime-v0_3-shared"
    assert any("v0_3_foundation.yaml" in source for source in record["source_refs"])
    assert any("engine.py" in source for source in record["historical_runtime_contract"]["source_refs"])
    assert {item["id"] for item in search.observation["results"]} == {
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


def test_agent_can_retrieve_historical_class_mechanics_deterministically() -> None:
    toolbox = CombatDesignToolbox()

    assault = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "assault"},
    )
    coordinator = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "确定性一次触发",
            "category": "archetype",
            "limit": 1,
        },
    )

    assault_record = assault.observation["result"]
    assert assault_record["id"] == "assault"
    assert assault_record["mechanic_status"] == "EXPERIMENTAL_FIXTURE"
    assert {item["prototype_id"] for item in assault_record["historical_mechanisms"]} == {
        "assault-chain",
        "assault-window",
    }
    assert coordinator.observation["results"][0]["id"] == "coordinator"
    assert coordinator.observation["results"][0]["mechanic_approval_status"] == (
        "NOT_FOUND_IN_REVIEWED_SOURCES"
    )


def test_agent_retrieves_slot_class_matrix_and_unapproved_character_coverage() -> None:
    toolbox = CombatDesignToolbox()

    slots = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "skill-slot-contract-v1"},
    )
    classes = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "archetype", "limit": 20},
    )
    characters = toolbox.execute(
        tool_name="list_combat_design",
        arguments={"category": "character_combat_reference", "limit": 20},
    )
    r_fixture = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "c13.p01.r.guard_slice",
            "category": "skill_slot_contract",
            "limit": 1,
        },
    )
    protagonist = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "player_defined_protagonist"},
    )
    proposal = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "assault"},
    )
    proposal_search = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "DESIGN_PROPOSAL",
            "category": "archetype",
            "limit": 6,
        },
    )
    proposal_v1_1 = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "coordinator"},
    )

    slot_records = slots.observation["result"]["slots"]
    assert [item["id"] for item in slot_records] == ["passive", "E", "Q", "support", "R"]
    assert all(
        fixture["design_status"] == "EXPERIMENTAL_FIXTURE"
        for item in slot_records
        for fixture in item["historical_runtime_fixtures"]
    )
    assert len(classes.observation["results"]) == 6
    assert all(
        item["skill_slot_relationships"]["formal_status"]
        == "NO_APPROVED_CLASS_SKILL_MAPPING"
        for item in classes.observation["results"]
    )
    assert len(characters.observation["results"]) == 14
    assert all(not item["approved_skill_ids"] for item in characters.observation["results"])
    assert r_fixture.observation["results"][0]["id"] == "skill-slot-contract-v1"
    protagonist_record = protagonist.observation["result"]
    assert protagonist_record["world_canon_growth_reference"]["name"] == "定式"
    assert protagonist_record["world_canon_growth_reference"]["skill_mapping"] == "NONE"
    assert proposal.observation["result"]["core_mechanics_proposal_v1"]["status"] == (
        "DESIGN_PROPOSAL"
    )
    assert proposal_search.observation["results"]
    assert all(
        item["core_mechanics_proposal_v1"]["review_status"] == "PENDING_HUMAN_REVIEW"
        for item in proposal_search.observation["results"]
    )
    assert proposal_v1_1.observation["result"]["core_mechanics_proposal_v1_1"][
        "status"
    ] == "DESIGN_PROPOSAL"
    assert proposal_v1_1.observation["result"]["core_mechanics_proposal_v1_1"][
        "budget_options_status"
    ] == "NOT_SELECTED"


def test_agent_can_find_the_complete_v1_2_design_without_promoting_it() -> None:
    toolbox = CombatDesignToolbox()

    proposal_search = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "ALONG_STREET_COMBAT_FULL_DESIGN_V1_2",
            "category": "archetype",
            "limit": 6,
        },
    )
    catalyst = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "catalyst"},
    )

    records = proposal_search.observation["results"]
    assert len(records) == 6
    assert all(
        record["core_mechanics_proposal_v1_2"]["review_status"]
        == "PENDING_HUMAN_REVIEW"
        for record in records
    )
    catalyst_proposal = catalyst.observation["result"][
        "core_mechanics_proposal_v1_2"
    ]
    assert catalyst_proposal["prototype_ids"] == ["C1", "C2"]
    assert catalyst_proposal["status"] == "DESIGN_PROPOSAL"
    assert catalyst_proposal["runtime_enablement_status"] == "NONE"


def test_agent_can_find_the_v1_3_quality_revision_and_support_contracts() -> None:
    toolbox = CombatDesignToolbox()

    search = toolbox.execute(
        tool_name="search_combat_design",
        arguments={
            "query": "ALONG_STREET_COMBAT_FULL_DESIGN_V1_3",
            "category": "archetype",
            "limit": 6,
        },
    )
    coordinator = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "coordinator"},
    )

    records = search.observation["results"]
    assert len(records) == 6
    assert all(
        record["core_mechanics_proposal_v1_3"]["review_status"]
        == "PENDING_HUMAN_REVIEW"
        for record in records
    )
    d2_proposal = coordinator.observation["result"][
        "core_mechanics_proposal_v1_3"
    ]
    assert d2_proposal["prototype_ids"] == ["D1", "D2"]
    assert d2_proposal["status"] == "DESIGN_PROPOSAL"
    assert d2_proposal["runtime_enablement_status"] == "NONE"


def test_agent_toolbox_rejects_unknown_tools_and_malformed_arguments() -> None:
    toolbox = CombatDesignToolbox()

    with pytest.raises(AgentToolError, match="Unknown or forbidden"):
        toolbox.execute(tool_name="write_combat_design", arguments={})
    with pytest.raises(AgentToolError, match="accepts only record_id"):
        toolbox.execute(
            tool_name="get_combat_design",
            arguments={"record_id": "kinetic", "extra": True},
        )
    with pytest.raises(AgentToolError, match="non-empty string"):
        toolbox.execute(
            tool_name="search_combat_design",
            arguments={"query": "  "},
        )
    with pytest.raises(AgentToolError, match="integer from 1 to 20"):
        toolbox.execute(
            tool_name="list_combat_design",
            arguments={"category": "attribute", "limit": True},
        )
    with pytest.raises(AgentToolError, match="unknown combat design category"):
        toolbox.execute(
            tool_name="list_combat_design",
            arguments={"category": "missing-category"},
        )
    with pytest.raises(AgentToolError, match="round_number must be a positive integer"):
        toolbox.execute(
            tool_name="list_combat_design",
            arguments={"category": "attribute"},
            round_number=0,
        )


def test_agent_toolbox_reports_missing_records_without_inventing_them() -> None:
    toolbox = CombatDesignToolbox()

    result = toolbox.execute(
        tool_name="get_combat_design",
        arguments={"record_id": "unregistered-skill-kit"},
    )

    assert result.observation == {
        "status": "not_found",
        "record_id": "unregistered-skill-kit",
    }
    assert result.allowed_source_ids == frozenset()


pytestmark = pytest.mark.private_canon
