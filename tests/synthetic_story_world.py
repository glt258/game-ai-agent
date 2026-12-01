"""Stable Story fixtures for NPC, grounding, and Provider contract tests."""

from story.loader import StoryRepository
from story.models import StoryDefinition, StoryTransition

STORY_ID = "story_npc_synthetic_001"
CASE_ID = "case_nanzhan_theater_anomaly_investigation_001"
INCIDENT_ID = "incident_nanzhan_theater_reenactment_001"

_CHARACTER_IDS = frozenset(
    {"char_launch_001", "char_launch_004", "char_launch_007"}
)


def build_synthetic_story_repository() -> StoryRepository:
    """Build a self-contained transition graph without retired Canon transitions."""

    transitions = {
        "transition_accept_commission": StoryTransition(
            id="transition_accept_commission",
            from_node_id="node_start",
            to_node_id="node_case_active",
            effects=(
                {"type": "complete_node", "node_id": "node_start"},
                {"type": "activate_case", "case_id": CASE_ID},
                {
                    "type": "assign_character_to_case",
                    "character_id": "char_launch_001",
                    "case_id": CASE_ID,
                },
            ),
        ),
        "transition_form_working_hypothesis": StoryTransition(
            id="transition_form_working_hypothesis",
            from_node_id="node_case_active",
            to_node_id="node_hypothesis",
            effects=(
                {"type": "complete_node", "node_id": "node_case_active"},
            ),
        ),
        "transition_enter_last_changeover": StoryTransition(
            id="transition_enter_last_changeover",
            from_node_id="node_hypothesis",
            to_node_id="node_incident_active",
            effects=(
                {"type": "complete_node", "node_id": "node_hypothesis"},
                {"type": "activate_incident", "incident_id": INCIDENT_ID},
            ),
        ),
    }
    definition = StoryDefinition(
        story_id=STORY_ID,
        initial_node_id="node_start",
        node_ids=frozenset(
            {
                "node_start",
                "node_case_active",
                "node_hypothesis",
                "node_incident_active",
            }
        ),
        terminal_node_ids=frozenset(),
        transitions=transitions,
    )
    canon = {
        STORY_ID: {
            "title": "合成 NPC 对话测试",
            "character_facts": [
                {
                    "character_id": "char_launch_001",
                    "participation": "synthetic_case_assignee",
                },
                {
                    "character_id": "char_launch_004",
                    "participation": "performer_and_stage_worker",
                },
            ],
        }
    }
    return StoryRepository(
        canon=canon,
        definitions={STORY_ID: definition},
        character_ids=_CHARACTER_IDS,
        case_ids=frozenset({CASE_ID}),
        incident_ids=frozenset({INCIDENT_ID}),
    )
