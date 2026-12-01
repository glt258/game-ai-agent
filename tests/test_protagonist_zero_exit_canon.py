from __future__ import annotations

from types import SimpleNamespace

import pytest

from agents import (
    AgentToolError,
    CharacterAuthoringKnowledgeContext,
    CharacterAuthoringToolbox,
    CharacterGenerationAgent,
    ScriptedAgentModel,
)
from agents.character_retrieval import build_character_retrieval_plan
from knowledge import KnowledgeResolver
from knowledge.loader import load_canon
from story import StoryRuntime, load_story_repository


PROTAGONIST_ID = "player_defined_protagonist"
ZERO_EXIT_STORY_ID = "story_zero_exit_prologue_001"


def _keys(value: object) -> set[str]:
    if isinstance(value, dict):
        result = set(value)
        for nested in value.values():
            result.update(_keys(nested))
        return result
    if isinstance(value, list):
        result: set[str] = set()
        for nested in value:
            result.update(_keys(nested))
        return result
    return set()


def test_player_protagonist_loads_outside_the_pullable_character_registry() -> None:
    canon = load_canon()
    protagonist = canon["player_protagonist"]

    assert protagonist["id"] == PROTAGONIST_ID
    assert protagonist["identity"]["gender"]["options"] == ["male", "female"]
    assert protagonist["identity"]["legal_age_status"] == "unknown"
    assert not {"age", "age_range", "age_band", "numeric_age"} & _keys(protagonist)
    assert PROTAGONIST_ID not in {item["id"] for item in canon["characters"]}
    assert protagonist["current_status"]["faction_id"] == "faction_007"
    assert protagonist["identity"]["name"]["input_timing"]["story_id"] == ZERO_EXIT_STORY_ID
    assert protagonist["identity"]["name"]["input_timing"]["node_id"] == "node_association_referral"
    assert protagonist["current_status"]["status_at_prologue_end"].startswith("唐栖在事务所门口开门欢迎")
    assert protagonist["longitudinal_state"]["prologue_end"]["office_employment"] == "pending_later_onboarding"
    assert protagonist["combat_design_status"]["status"] == "PENDING_DESIGN"
    assert protagonist["ability"]["canonical_name"] == "定式"
    assert {item["id"] for item in canon["characters"]} == {
        "char_launch_001",
        "char_launch_002",
        "char_launch_003",
        "char_launch_004",
        "char_launch_005",
        "char_launch_006",
        "char_launch_007",
    }


def test_character_authoring_retrieval_returns_the_independent_protagonist_record() -> None:
    resolver = KnowledgeResolver()
    agent = CharacterGenerationAgent(ScriptedAgentModel([]), retrieval_strategy="deterministic")
    source_types = agent._known_canon_source_types()
    source_aliases = agent._known_canon_source_aliases()

    plan = build_character_retrieval_plan(
        SimpleNamespace(brief="为玩家主角设计一位新的事务所同事"),
        known_source_ids=agent._known_canon_source_ids(),
        known_source_aliases=source_aliases,
        source_types=source_types,
    )
    direct_calls = [
        item for item in plan.tool_calls if item.name == "get_player_protagonist"
    ]
    assert len(direct_calls) == 1
    assert direct_calls[0].arguments == {"protagonist_id": PROTAGONIST_ID}

    toolbox = CharacterAuthoringToolbox(resolver)
    execution = toolbox.execute(
        tool_name=direct_calls[0].name,
        arguments=direct_calls[0].arguments,
        context=CharacterAuthoringKnowledgeContext(),
    )
    result = execution.observation["result"]
    assert execution.source_types[PROTAGONIST_ID] == "player_protagonist"
    assert result["source_id"] == PROTAGONIST_ID
    assert result["motivation"]["primary_reason_for_coming_to_linzhou"].startswith("主角发现临洲")
    assert result["identity"]["name"]["input_timing"]["node_id"] == "node_association_referral"
    assert result["official_contact"]["access_not_granted"]


def test_protagonist_retrieval_respects_its_explicit_authoring_scope() -> None:
    toolbox = CharacterAuthoringToolbox(KnowledgeResolver())

    with pytest.raises(AgentToolError, match="does not allow player_protagonist"):
        toolbox.execute(
            tool_name="get_player_protagonist",
            arguments={"protagonist_id": PROTAGONIST_ID},
            context=CharacterAuthoringKnowledgeContext(
                allowed_scopes=frozenset({"characters"})
            ),
        )


def test_zero_exit_story_is_five_nodes_and_keeps_the_link_unconfirmed() -> None:
    repository = load_story_repository()
    assert set(repository.canon) == {"story_after_the_show_001", ZERO_EXIT_STORY_ID}
    definition = repository.definitions[ZERO_EXIT_STORY_ID]
    assert len(definition.node_ids) == 5
    assert len(definition.transitions) == 4
    assert definition.terminal_node_ids == frozenset({"node_office_onboarding"})
    story = repository.canon[ZERO_EXIT_STORY_ID]
    assert story["player_participation"]["player_entity_id"] == PROTAGONIST_ID
    assert story["player_participation"]["name_input"]["profile_field"] == "identity.name.value"
    assert story["narrative_detail_reference"]["status"] == "DESIGN_PROPOSAL / PENDING_HUMAN_REVIEW"

    runtime = StoryRuntime(repository)
    state = runtime.initial_state(ZERO_EXIT_STORY_ID)
    for transition_id in (
        "transition_leave_zero_exit_record",
        "transition_submit_linzhou_material",
        "transition_complete_initial_review",
        "transition_office_door_welcome",
    ):
        state = runtime.transition(state, transition_id)

    assert state.current_node_id == "node_office_onboarding"
    assert state.story_flags["linzhou_link_status"] == "unconfirmed"
    assert state.story_flags["lawful_material_channel_available"] is True
    assert state.story_flags["association_referral_used"] is True
    assert state.story_flags["zero_exit_investigation_open"] is True
    assert "office_formal_onboarding_complete" not in state.story_flags
    assert state.active_case_ids == frozenset()
    assert state.active_incident_ids == frozenset()
    assert state.character_case_assignments == {}
