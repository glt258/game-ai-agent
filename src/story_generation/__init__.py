"""Story Generation V1: brief contracts, Canon context assembly, and 3-stage IR workflow.

This package sits outside deterministic ``story`` runtime so LLM authoring never
mutates Canon or StoryState. Generated drafts remain explicitly non-Canon until
human review and a separate publication gate.
"""

from __future__ import annotations

from typing import Any

from .contracts import (
    STORY_BLUEPRINT_V1,
    STORY_CONCEPT_SEARCH_V1,
    STORY_SCENE_SCRIPT_V1,
    BlueprintAnomalyMechanic,
    BlueprintCastEntry,
    BlueprintSceneBeat,
    KnowledgeMatrixEntry,
    PlayerChoiceOptionV1,
    ScriptBlockV1,
    StoryBlueprintIRV1,
    StoryBriefContract,
    StoryConceptCandidateV1,
    StoryConceptSearchIRV1,
    StoryDraftPackageV1,
    StoryGenerationError,
    StorySceneScriptIRV1,
)

_LAZY_EXPORTS = {
    "StoryPlanningContext": ("story_generation.context", "StoryPlanningContext"),
    "StoryPlanningContextAssembler": ("story_generation.context", "StoryPlanningContextAssembler"),
    "DeterministicStoryGenerationModel": ("story_generation.workflow", "DeterministicStoryGenerationModel"),
    "StoryGenerationV1Workflow": ("story_generation.workflow", "StoryGenerationV1Workflow"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = __import__(module_name, fromlist=[attr_name])
    return getattr(module, attr_name)

__all__ = [
    "STORY_CONCEPT_SEARCH_V1",
    "STORY_BLUEPRINT_V1",
    "STORY_SCENE_SCRIPT_V1",
    "StoryGenerationError",
    "StoryBriefContract",
    "StoryConceptCandidateV1",
    "StoryConceptSearchIRV1",
    "BlueprintCastEntry",
    "BlueprintAnomalyMechanic",
    "KnowledgeMatrixEntry",
    "BlueprintSceneBeat",
    "StoryBlueprintIRV1",
    "PlayerChoiceOptionV1",
    "ScriptBlockV1",
    "StorySceneScriptIRV1",
    "StoryDraftPackageV1",
    "StoryPlanningContext",
    "StoryPlanningContextAssembler",
    "DeterministicStoryGenerationModel",
    "StoryGenerationV1Workflow",
]
