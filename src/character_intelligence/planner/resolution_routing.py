"""Explicit Phase 7 SELECT routing around the existing planning contracts."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from agents import AgentModel, ModelInvocationAudit
from agents.reliability import generation_phase

from ..context.schema import CharacterPlanningContextV2
from ..intent import (
    CharacterDesignIntent,
    SemanticIntentResolution,
    merge_semantic_intent,
    validate_semantic_intent,
)
from . import concept_search_v2
from .character_concept_v2 import (
    CharacterConceptSeedStatus,
    CharacterConceptSeedV2,
    CharacterConceptSelectionV2,
    compute_distinct_concept_axes,
    validate_concept_seed_set,
)
from .decision_metadata import (
    CharacterResolutionInput,
    CharacterResolutionResult,
    DecisionMetadataError,
    DecisionMetadataSet,
    DecisionResolutionMode,
    ResolvedCharacterDirection,
    UserResolutionCommand,
    build_resolution_input_from_search_and_selection,
    resolve_character_direction,
)
from .resolution_planner_bridge import plan_resolved_character_direction


@dataclass(frozen=True)
class CharacterPlanningV2Phase7Result(
    concept_search_v2.CharacterPlanningV2Phase4Result
):
    """Phase 7 SELECT result retained by the existing Phase 5 seam.

    ``selection`` is the effective SELECT used by Phase 5.  For legacy mode
    it is the original Selector result; for ``USER_DECIDE`` it reflects the
    explicit user choice.  ``selector_selection`` retains the recommendation
    separately, so audit consumers can distinguish recommendation from
    authority without changing the public seed or plan contracts.
    """

    selector_selection: concept_search_v2.ConceptSelectionResult
    resolution_input: CharacterResolutionInput
    resolution_result: CharacterResolutionResult
    resolved_direction: ResolvedCharacterDirection
    effective_context: CharacterPlanningContextV2 | None = None
    semantic_intent_resolution: SemanticIntentResolution | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        payload.update(
            {
                "selector_selection": self.selector_selection.to_dict(),
                "resolution_input": self.resolution_input.to_dict(),
                "resolution_result": self.resolution_result.to_dict(),
                "resolved_direction": self.resolved_direction.to_dict(),
            }
        )
        if self.semantic_intent_resolution is not None:
            payload["semantic_intent_resolution"] = self.semantic_intent_resolution.to_dict()
        return payload


def run_character_planning_v2_phase7(
    context: CharacterPlanningContextV2,
    model: AgentModel,
    *,
    resolution_mode: DecisionResolutionMode | str = DecisionResolutionMode.LEGACY_AI_SELECT,
    user_command: UserResolutionCommand | None = None,
    planner_model: AgentModel | None = None,
    selected_concept_seed: CharacterConceptSeedV2 | None = None,
    concept_candidates: Sequence[CharacterConceptSeedV2] | None = None,
    factions: Mapping[str, Any] | None = None,
    context_rebinder: Callable[[CharacterDesignIntent], CharacterPlanningContextV2] | None = None,
    recent_batches: tuple[tuple[str, ...], ...] = (),
    reasoning_mode: str = "balanced",
    search_output_token_budget: int | None = None,
    selector_output_token_budget: int | None = None,
    planner_output_token_budget: int | None = None,
) -> CharacterPlanningV2Phase7Result:
    """Run Search → Selector → SELECT resolution → the existing Planner once.

    WHY: Phase 7 introduces decision ownership at the orchestration seam.  It
    does not alter seed, plan, or Planner contracts, and it deliberately
    rejects ``AI_DECIDE`` because P7.5 has no production AI resolver runtime.
    Resolution is local and adds zero provider calls; the only provider stages
    remain Concept Search, Selector, and Planner.
    """

    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    try:
        selected_mode = (
            resolution_mode
            if isinstance(resolution_mode, DecisionResolutionMode)
            else DecisionResolutionMode(resolution_mode)
        )
    except (TypeError, ValueError) as error:
        raise DecisionMetadataError("unsupported resolution mode") from error
    if selected_mode is DecisionResolutionMode.AI_DECIDE:
        raise DecisionMetadataError("AI_RESOLVER_RUNTIME_NOT_AVAILABLE")
    active_context = context
    semantic_intent_resolution: SemanticIntentResolution | None = None
    if selected_concept_seed is not None:
        if not isinstance(selected_concept_seed, CharacterConceptSeedV2):
            raise TypeError("selected_concept_seed must be a CharacterConceptSeedV2")
        if selected_mode not in {
            DecisionResolutionMode.LEGACY_AI_SELECT,
            DecisionResolutionMode.USER_DECIDE,
        }:
            raise DecisionMetadataError("selected concept requires USER_DECIDE")
        selected_mode = DecisionResolutionMode.USER_DECIDE
        candidates = tuple(concept_candidates or (selected_concept_seed,))
        if len(candidates) == 1:
            if candidates[0].to_provider_dict() != selected_concept_seed.to_provider_dict():
                raise DecisionMetadataError("selected seed differs from supplied candidate")
        else:
            candidates = validate_concept_seed_set(candidates)
            matches = [item for item in candidates if item.concept_id == selected_concept_seed.concept_id]
            if len(matches) != 1 or matches[0].to_provider_dict() != selected_concept_seed.to_provider_dict():
                raise DecisionMetadataError("selected seed must exactly match one supplied candidate")
        candidates = tuple(item.with_status(CharacterConceptSeedStatus.PROPOSED) for item in candidates)
        selected_seed = next(item for item in candidates if item.concept_id == selected_concept_seed.concept_id)
        selection_reasons = ("用户选择该概念方向并请求展开。",)
        local_selection = CharacterConceptSelectionV2(
            selected_concept_id=selected_seed.concept_id,
            selection_reasons=selection_reasons,
        )
        from ..taste_guard import evaluate_concept_seed_set_taste

        taste_reports = evaluate_concept_seed_set_taste(
            candidates, brief=context.intent.raw_request, origin_locked=concept_search_v2._origin_locked(context)
        )
        search = concept_search_v2.ConceptSearchResult(
            seeds=candidates,
            diagnostics=concept_search_v2.ConceptSearchDiagnostics(
                logical_invocation_count=0,
                concept_count=len(candidates),
                distinct_axes=compute_distinct_concept_axes(candidates),
                structured_parse_succeeded=True,
                taste_guard_summary={
                    key: report.to_dict() for key, report in taste_reports.items()
                },
            ),
        )
        selector = concept_search_v2.ConceptSelectionResult(
            seeds=candidates,
            selection=local_selection,
            selected_seed=selected_seed.with_status(CharacterConceptSeedStatus.SELECTED),
            diagnostics=concept_search_v2.ConceptSelectionDiagnostics(
                logical_invocation_count=0,
                selected_concept_id=selected_seed.concept_id,
                structured_parse_succeeded=True,
            ),
        )
        if user_command is None:
            user_command = UserResolutionCommand.select(
                selected_seed.concept_id,
                reasons=selection_reasons,
            )
        elif user_command.candidate_id != selected_seed.concept_id:
            raise DecisionMetadataError("user command differs from selected concept seed")
    else:
        if concept_candidates is not None:
            raise DecisionMetadataError("concept_candidates require selected_concept_seed")
        with generation_phase("concept_search"):
            search = concept_search_v2.run_concept_search_with_bounded_resample(
                context,
                model,
                recent_batches=recent_batches,
                reasoning_mode=reasoning_mode,
                output_token_budget=search_output_token_budget,
            )
        if search.raw_resolved_intent is not None and factions is not None:
            semantic_intent_resolution = validate_semantic_intent(
                search.raw_resolved_intent,
                factions,
            )
            merged_intent = merge_semantic_intent(
                context.intent,
                semantic_intent_resolution,
            )
            if context_rebinder is not None:
                active_context = context_rebinder(merged_intent)
        with generation_phase("selector"):
            selector = concept_search_v2.run_concept_selector_v2(
                active_context,
                search.seeds,
                model,
                recent_batches=recent_batches,
                reasoning_mode=reasoning_mode,
                output_token_budget=selector_output_token_budget,
            )
    if selected_mode is DecisionResolutionMode.USER_DECIDE and not isinstance(
        user_command, UserResolutionCommand
    ):
        raise DecisionMetadataError("USER_DECIDE requires a structured user command")
    metadata = DecisionMetadataSet.from_selector(
        search.seeds,
        selector.selection,
        source_invocation_id=_invocation_id(search.diagnostics.model_invocation),
        selector_invocation_id=_invocation_id(selector.diagnostics.model_invocation),
        allow_single_candidate=selected_concept_seed is not None,
    )
    resolution_input = build_resolution_input_from_search_and_selection(
        search,
        selector,
        metadata,
        allow_single_candidate=selected_concept_seed is not None,
    )
    resolution = resolve_character_direction(selected_mode, resolution_input, user_command=user_command)
    resolved_direction = ResolvedCharacterDirection.from_result(
        resolution,
        resolution_input.candidate_set,
    )
    with generation_phase("planner"):
        planner = plan_resolved_character_direction(
            resolution,
            resolution_input.candidate_set,
            active_context.plan_v2,
            active_context,
            planner_model or model,
            reasoning_mode=reasoning_mode,
            output_token_budget=planner_output_token_budget,
        )
    effective_selection = _effective_selection_result(
        selector,
        resolution,
        resolution_input,
    )
    return CharacterPlanningV2Phase7Result(
        search=search,
        selection=effective_selection,
        planner=planner,
        selector_selection=selector,
        resolution_input=resolution_input,
        resolution_result=resolution,
        resolved_direction=resolved_direction,
        effective_context=active_context,
        semantic_intent_resolution=semantic_intent_resolution,
    )


def _effective_selection_result(
    selector: concept_search_v2.ConceptSelectionResult,
    resolution: CharacterResolutionResult,
    resolution_input: CharacterResolutionInput,
) -> concept_search_v2.ConceptSelectionResult:
    """Project a resolved SELECT into the existing Phase 5 selection seam."""

    selected_id = resolution.source_candidate_ids[0]
    if selected_id == selector.selection.selected_concept_id:
        return selector
    selected_seed = resolution_input.candidate_set.get(selected_id)
    return replace(
        selector,
        selection=replace(
            selector.selection,
            selected_concept_id=selected_id,
            selection_reasons=resolution.rationale.selection_reasons,
            tradeoffs=resolution.rationale.tradeoffs,
            preserve_elements=resolution.rationale.preserve_elements,
            rejected_reasons=resolution.rationale.rejected_reasons,
        ),
        selected_seed=selected_seed.with_status(CharacterConceptSeedStatus.SELECTED),
    )


def _invocation_id(audit: ModelInvocationAudit | None) -> str | None:
    if audit is None:
        return None
    return f"{audit.session_id}:{audit.turn_number}"


__all__ = [
    "CharacterPlanningV2Phase7Result",
    "run_character_planning_v2_phase7",
]
