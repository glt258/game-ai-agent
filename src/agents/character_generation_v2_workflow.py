"""Orchestrate the frozen V2 planning-to-draft path without legacy retrieval."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from character_intelligence.context import CharacterPlanningContextV2
from character_intelligence.field_authorization import (
    CHARACTER_GENERATION_FIELDS,
    CharacterGenerationField,
    FieldAuthorizationPolicy,
    FieldAuthorizationState,
)
from character_intelligence.finalization_input import (
    AllowedReferenceContextV1,
    BoundedGenerationEvidenceV1,
    CharacterFinalizationInputV1,
    build_character_finalization_input,
)
from character_intelligence.generator_v2 import (
    CharacterGenerationV2FailureReason,
    CharacterGenerationV2Generator,
    CharacterGenerationV2Result,
    CharacterGenerationV2Status,
)
from character_intelligence.intent import (
    CharacterDesignIntent,
    SemanticIntentResolution,
    merge_semantic_intent,
    validate_semantic_intent,
)
from character_intelligence.naming_design import CharacterNamingDesignV1
from character_intelligence.planner import CharacterDesignPlan
from character_intelligence.planner.character_concept_v2 import (
    CharacterConceptSeedStatus,
    CharacterConceptSeedV2,
    CharacterConceptSelectionV2,
    compute_distinct_concept_axes,
    validate_concept_seed_set,
)
from character_intelligence.planner.character_generation_spec import (
    CHARACTER_GENERATION_V2_ROUTE,
    freeze_resolved_character_generation_spec,
)
from character_intelligence.planner.character_plan_v2 import CharacterDesignPlanV2
from character_intelligence.planner.character_planner_v2 import CharacterPlannerV1Diagnostics
from character_intelligence.planner.concept_search_v2 import (
    ConceptSearchDiagnostics,
    ConceptSearchResult,
    ConceptSelectionDiagnostics,
    ConceptSelectionResult,
    _origin_locked,
    run_concept_search_with_bounded_resample,
    run_concept_selector_v2,
)
from character_intelligence.planner.decision_metadata import (
    CharacterResolutionInput,
    CharacterResolutionResult,
    DecisionMetadataSet,
    DecisionResolutionMode,
    ResolvedCharacterDirection,
    UserResolutionCommand,
    build_resolution_input_from_search_and_selection,
    resolve_character_direction,
)
from character_intelligence.planner.resolution_planner_bridge import (
    plan_resolved_character_direction,
)
from character_intelligence.planner.resolution_routing import _effective_selection_result
from character_intelligence.taste_guard import evaluate_concept_seed_set_taste

from .character_generation import CharacterDesignRequest
from .character_generation_policy import (
    CHARACTER_GENERATION_STAGES,
    CharacterStageReasoningDecision,
    initial_search_timeout,
    normalize_character_generation_mode,
    resolve_character_generation_stage_reasoning,
)
from .character_generation_timeouts import (
    GENERATOR_STAGE_BUDGET_SECONDS,
    TRANSPORT_HARD_CAP_SECONDS,
    GenerationTimeoutPolicy,
    default_generation_timeout_policy,
    effective_stage_request_timeout_seconds,
)
from .character_generation_v2_checkpoints import (
    CHECKPOINT_CONTRACT_VERSION,
    CHECKPOINT_SCHEMA_VERSION,
    CharacterGenerationCheckpoint,
    CharacterGenerationCheckpointStore,
    CheckpointResumeReason,
    authorization_fingerprint,
    context_fingerprint,
    model_config_fingerprint,
    user_requirement_fingerprint,
)
from .errors import (
    CharacterGenerationCheckpointError,
    ModelAuthenticationError,
    ModelCancelledError,
    ModelDeadlineExceededError,
    ModelError,
    ModelMalformedResponseError,
    ModelOutputTruncatedError,
    ModelProviderError,
    ModelRateLimitError,
    ModelReasoningBudgetExhaustedError,
    ModelTimeoutError,
    ModelUnavailableError,
    ProviderCooldownActiveError,
    ProviderFailoverConfirmationRequiredError,
    ProviderFailoverFailedError,
)
from .model_protocol import AgentModel
from .models import AgentPrompt, ModelInvocationAudit
from .provider_failover import (
    DEFAULT_FAILOVER_TRIGGERS,
    KNOWN_MODEL_CONTEXT_TOKENS,
    FailureCategory,
    FailureClassification,
    ProviderCooldownRegistry,
    RouteAuditMetadata,
    apply_route_metadata,
    classify_provider_failure,
    evaluate_failover,
    normalize_failover_mode,
    normalize_failover_triggers,
    route_audit_scope,
    route_identity_key,
    trigger_label,
)
from .provider_profiles import ProviderProfile
from .reliability import (
    OperationDeadline,
    current_invocation_context,
    current_live_execution_progress,
    generation_phase,
    invocation_context,
)

_V2_GENERATOR_OPERATION_DEADLINE_SECONDS = 240.0
_STAGE_FOR_PHASE = {
    "concept_search": "concept_search",
    "selector": "concept_selector",
    "planner": "planner",
    "generator": "generator",
}


@dataclass(frozen=True)
class _WorkflowRoute:
    role: str
    provider: str | None
    model_name: str | None
    base_url: str | None
    profile: ProviderProfile | None
    model: AgentModel
    search_model: AgentModel
    decisions: Mapping[str, CharacterStageReasoningDecision]
    fingerprint: str

    def decision(self, stage: str) -> CharacterStageReasoningDecision:
        return self.decisions[stage]


class _GeneratorResultFailure(Exception):
    def __init__(
        self,
        error: BaseException,
        result: CharacterGenerationV2Result,
    ) -> None:
        super().__init__("generator result failure")
        self.error = error
        self.result = result


class _StageTimeoutModel:
    """Apply one Character V2 stage wait window to its generated prompt."""

    def __init__(self, delegate: AgentModel, timeout_seconds: float) -> None:
        self._delegate = delegate
        self._timeout_seconds = timeout_seconds

    def generate(self, prompt: AgentPrompt):
        return self._delegate.generate(
            replace(prompt, request_timeout_seconds=self._timeout_seconds)
        )


@dataclass(frozen=True)
class CharacterGenerationV2SpecInputs:
    """Bounded non-authority inputs supplied to the frozen V2 spec."""

    canon_locks: Mapping[str, object]
    required_generation_fields: tuple[CharacterGenerationField, ...]
    evidence: tuple[BoundedGenerationEvidenceV1, ...]
    reference_context: tuple[AllowedReferenceContextV1, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.canon_locks, Mapping):
            raise TypeError("canon_locks must be a mapping")
        object.__setattr__(self, "canon_locks", MappingProxyType(dict(self.canon_locks)))

        required_fields = tuple(self.required_generation_fields)
        if any(not isinstance(item, CharacterGenerationField) for item in required_fields):
            raise TypeError("required_generation_fields must use CharacterGenerationField")
        if len(required_fields) != len(set(required_fields)):
            raise ValueError("required_generation_fields must not contain duplicates")
        object.__setattr__(self, "required_generation_fields", required_fields)

        evidence = tuple(self.evidence)
        if any(not isinstance(item, BoundedGenerationEvidenceV1) for item in evidence):
            raise TypeError("evidence must contain BoundedGenerationEvidenceV1 values")
        object.__setattr__(self, "evidence", evidence)

        references = tuple(self.reference_context)
        if any(not isinstance(item, AllowedReferenceContextV1) for item in references):
            raise TypeError("reference_context must contain AllowedReferenceContextV1 values")
        object.__setattr__(self, "reference_context", references)


@dataclass(frozen=True)
class CharacterGenerationCallAccounting:
    """Count each logical workflow stage without conflating repair and B1C."""

    concept_search: int = 0
    selector: int = 0
    planner: int = 0
    generation: int = 0
    structural_recovery: int = 0
    canon_checks: int = 0
    repair: int = 0
    evaluation: int = 0


@dataclass(frozen=True)
class CharacterGenerationV2WorkflowAudit:
    """Identity, B1A authority, and safe Planner telemetry for V2 generation."""

    route_identity: str
    generator_identity: str
    request_id: str
    planning_context_snapshot_id: str
    selected_concept_id: str
    resolution_id: str
    planner_request_id: str
    spec_id: str
    spec_digest: str
    field_authorization_policy: FieldAuthorizationPolicy
    planner_diagnostics: CharacterPlannerV1Diagnostics
    planning_model_invocations: tuple[ModelInvocationAudit, ...]
    generator_operation_deadline_seconds: float | None
    generator_operation_duration_ms: float | None
    resumed_from_stage: str | None = None
    failover_trigger: str | None = None
    failover_count: int = 0
    original_provider: str | None = None
    original_model: str | None = None
    fallback_provider: str | None = None
    fallback_model: str | None = None


@dataclass(frozen=True)
class CharacterGenerationV2WorkflowResult:
    """Return generated output plus the B1B evidence needed by downstream checks."""

    generator_result: CharacterGenerationV2Result
    audit: CharacterGenerationV2WorkflowAudit
    call_accounting: CharacterGenerationCallAccounting
    evaluation_design_plan: CharacterDesignPlan
    naming_design: CharacterNamingDesignV1
    concept_candidates: tuple[CharacterConceptSeedV2, ...]
    concept_selection: CharacterConceptSelectionV2
    bounded_canon_evidence: tuple[BoundedGenerationEvidenceV1, ...] = ()
    semantic_intent_resolution: SemanticIntentResolution | None = None


PlanningContextBuilder = Callable[
    [CharacterDesignRequest], CharacterPlanningContextV2
]
PlanningContextRebinder = Callable[
    [CharacterDesignRequest, CharacterDesignIntent], CharacterPlanningContextV2
]
SpecInputsProvider = Callable[
    [CharacterDesignRequest, CharacterPlanningContextV2, FieldAuthorizationPolicy],
    CharacterGenerationV2SpecInputs,
]


def build_character_generation_v2_spec_inputs(
    request: CharacterDesignRequest,
    context: CharacterPlanningContextV2,
    field_authorization_policy: FieldAuthorizationPolicy,
) -> CharacterGenerationV2SpecInputs:
    """Assemble bounded inputs from the Application-resolved B1A policy.

    This adapter supplies the injected SpecInputs seam but never owns or
    replaces the B1A policy. It selects fields already authorized for either
    new design or exact Canon grounding; bounded Canon facts arrive separately
    from the request-scoped evidence adapter at the workflow boundary.
    """

    if not isinstance(request, CharacterDesignRequest):
        raise TypeError("request must be a CharacterDesignRequest")
    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    if not isinstance(field_authorization_policy, FieldAuthorizationPolicy):
        raise TypeError("field_authorization_policy must be a FieldAuthorizationPolicy")

    # INVARIANT: this assembler reads policy states only; it never receives raw
    # Canon records or creates the values that establish field authority.
    required_fields = tuple(
        field_value
        for field_value in CHARACTER_GENERATION_FIELDS
        if field_authorization_policy.for_field(field_value).state
        in {
            FieldAuthorizationState.NEW_DESIGN_AUTHORIZED,
            FieldAuthorizationState.CANON_GROUNDED_ONLY,
        }
    )
    if not required_fields:
        raise ValueError(
            "V2 generation requires at least one authorized generation field"
        )

    return CharacterGenerationV2SpecInputs(
        canon_locks={},
        required_generation_fields=required_fields,
        evidence=(),
        reference_context=(),
    )


class CharacterGenerationV2Workflow:
    """Validate B1A authority before Phase 7, then freeze B1B input and generate.

    The injected model is shared by Search, Selector, Planner, and the V2
    Generator. Live proposal mode returns a versioned review-first proposal
    without structural recovery; strict-draft mode retains its one bounded B1C
    recovery. This workflow performs no retrieval or fallback to the legacy
    generation agent.
    The caller must supply the resolved B1A policy separately from the bounded
    SpecInputs provider. The caller also supplies authoring-only guidance as a
    separate prompt contract, never as Canon evidence. After planning, spec
    freeze receives that same policy; no provider, Selector, or Planner output
    can grant field authority.
    """

    def __init__(
        self,
        *,
        model: AgentModel,
        context_builder: PlanningContextBuilder,
        spec_inputs_provider: SpecInputsProvider,
        authoring_guideline: Mapping[str, object],
        search_model: AgentModel | None = None,
        generator_model: AgentModel | None = None,
        proposal_mode: bool = False,
        factions: Mapping[str, object] | None = None,
        context_rebinder: PlanningContextRebinder | None = None,
        ability_canon: Sequence[str] = (),
        reasoning_mode: str = "balanced",
        inference_profile: ProviderProfile | None = None,
        inference_model: str | None = None,
        checkpoint_store: CharacterGenerationCheckpointStore | None = None,
        checkpoint_provider: str | None = None,
        checkpoint_model: str | None = None,
        checkpoint_base_url: str | None = None,
        fallback_model: AgentModel | None = None,
        fallback_profile: ProviderProfile | None = None,
        fallback_model_name: str | None = None,
        fallback_provider: str | None = None,
        fallback_base_url: str | None = None,
        fallback_reasoning_mode: str = "balanced",
        failover_mode: str = "off",
        failover_triggers: Mapping[str, bool] | None = None,
        cooldown_registry: ProviderCooldownRegistry | None = None,
        generation_timeout: GenerationTimeoutPolicy | None = None,
    ) -> None:
        self._model = model
        self._search_model = model if search_model is None else search_model
        self._context_builder = context_builder
        self._spec_inputs_provider = spec_inputs_provider
        self._factions = factions
        self._context_rebinder = context_rebinder
        self._reasoning_mode = normalize_character_generation_mode(reasoning_mode)
        self._fallback_reasoning_mode = normalize_character_generation_mode(
            fallback_reasoning_mode
        )
        self._generation_timeout = (
            generation_timeout
            if generation_timeout is not None
            else default_generation_timeout_policy()
        )
        self._authoring_guideline = dict(authoring_guideline)
        self._ability_canon = tuple(ability_canon)
        self._proposal_mode = proposal_mode
        if inference_profile is None:
            candidate_profile = getattr(model, "profile", None)
            if isinstance(candidate_profile, ProviderProfile):
                inference_profile = candidate_profile
        if inference_model is None:
            candidate_model = getattr(model, "model", None)
            if isinstance(candidate_model, str) and candidate_model.strip():
                inference_model = candidate_model.strip()
        self._inference_profile = inference_profile
        self._inference_model = inference_model
        self._checkpoint_store = checkpoint_store
        self._checkpoint_provider = checkpoint_provider
        if self._checkpoint_provider is None and inference_profile is not None:
            self._checkpoint_provider = inference_profile.logical_provider
        if self._checkpoint_provider is None:
            candidate_provider = getattr(model, "provider", None)
            if isinstance(candidate_provider, str):
                self._checkpoint_provider = candidate_provider
        self._checkpoint_model = checkpoint_model or inference_model
        self._checkpoint_base_url = checkpoint_base_url
        if self._checkpoint_base_url is None:
            route = getattr(model, "route", None)
            candidate_base_url = getattr(route, "base_url", None)
            if isinstance(candidate_base_url, str):
                self._checkpoint_base_url = candidate_base_url
        self._stage_decisions: dict[str, CharacterStageReasoningDecision] = {
            stage: resolve_character_generation_stage_reasoning(
                inference_profile,
                inference_model,
                stage,  # type: ignore[arg-type]
                self._reasoning_mode,
                base_url=self._checkpoint_base_url,
            )
            for stage in CHARACTER_GENERATION_STAGES
        }
        self._generator = CharacterGenerationV2Generator(
            model if generator_model is None else generator_model,
            authoring_guideline=authoring_guideline,
            ability_canon=ability_canon,
            proposal_mode=proposal_mode,
            reasoning_mode=self._reasoning_mode,
            output_token_budget=self._stage_decisions["generator"].output_token_budget,
            request_timeout_provider=lambda: self._effective_stage_request_timeout(
                "generator",
                stage_budget_seconds=GENERATOR_STAGE_BUDGET_SECONDS,
            ),
        )
        self._primary_route = _WorkflowRoute(
            role="PRIMARY",
            provider=self._checkpoint_provider,
            model_name=self._checkpoint_model,
            base_url=self._checkpoint_base_url,
            profile=inference_profile,
            model=model,
            search_model=self._search_model,
            decisions=MappingProxyType(dict(self._stage_decisions)),
            fingerprint=model_config_fingerprint(
                provider=self._checkpoint_provider,
                model=self._checkpoint_model,
                base_url=self._checkpoint_base_url,
                reasoning_mode=self._reasoning_mode,
            ),
        )
        self._fallback_route: _WorkflowRoute | None = None
        if fallback_model is not None:
            if fallback_profile is None:
                candidate = getattr(fallback_model, "profile", None)
                if isinstance(candidate, ProviderProfile):
                    fallback_profile = candidate
            if fallback_model_name is None:
                candidate = getattr(fallback_model, "model", None)
                if isinstance(candidate, str) and candidate.strip():
                    fallback_model_name = candidate.strip()
            if fallback_provider is None and fallback_profile is not None:
                fallback_provider = fallback_profile.logical_provider
            if fallback_provider is None:
                candidate_provider = getattr(fallback_model, "provider", None)
                if isinstance(candidate_provider, str):
                    fallback_provider = candidate_provider
            if fallback_base_url is None:
                candidate_route = getattr(fallback_model, "route", None)
                if candidate_route is not None and isinstance(
                    getattr(candidate_route, "base_url", None), str
                ):
                    fallback_base_url = candidate_route.base_url
            fallback_decisions = {
                stage: resolve_character_generation_stage_reasoning(
                    fallback_profile,
                    fallback_model_name,
                    stage,  # type: ignore[arg-type]
                    self._fallback_reasoning_mode,
                    base_url=fallback_base_url,
                )
                for stage in CHARACTER_GENERATION_STAGES
            }
            self._fallback_route = _WorkflowRoute(
                role="FALLBACK",
                provider=fallback_provider,
                model_name=fallback_model_name,
                base_url=fallback_base_url,
                profile=fallback_profile,
                model=fallback_model,
                search_model=fallback_model,
                decisions=MappingProxyType(fallback_decisions),
                fingerprint=model_config_fingerprint(
                    provider=fallback_provider,
                    model=fallback_model_name,
                    base_url=fallback_base_url,
                    reasoning_mode=self._fallback_reasoning_mode,
                ),
            )
        try:
            self._failover_mode = normalize_failover_mode(failover_mode)
        except ValueError as error:
            raise ValueError("failover mode must be off, auto, or confirm") from error
        self._failover_triggers = (
            normalize_failover_triggers(failover_triggers)
            if failover_triggers is not None
            else dict(DEFAULT_FAILOVER_TRIGGERS)
        )
        self._cooldown_registry = cooldown_registry
        self._fallback_generator: CharacterGenerationV2Generator | None = None

    @property
    def model(self) -> AgentModel:
        """Expose the shared injected model for other bounded authoring tasks."""

        return self._model

    def _build_base_context(
        self,
        request: CharacterDesignRequest,
        initial_resolved_intent: Mapping[str, object] | None,
    ) -> tuple[CharacterPlanningContextV2, SemanticIntentResolution | None]:
        context = self._context_builder(request)
        if not isinstance(context, CharacterPlanningContextV2):
            raise TypeError("context_builder must return CharacterPlanningContextV2")
        initial_semantic_resolution: SemanticIntentResolution | None = None
        if initial_resolved_intent is not None and self._factions is not None:
            initial_semantic_resolution = validate_semantic_intent(
                initial_resolved_intent,
                self._factions,
            )
            if self._context_rebinder is not None:
                merged_intent = merge_semantic_intent(
                    context.intent,
                    initial_semantic_resolution,
                    explicit_combat_role_profile=request.combat_role_profile,
                )
                context = self._context_rebinder(request, merged_intent)
        return context, initial_semantic_resolution

    def _context_with_semantic_resolution(
        self,
        request: CharacterDesignRequest,
        context: CharacterPlanningContextV2,
        resolution: SemanticIntentResolution | None,
    ) -> CharacterPlanningContextV2:
        if resolution is None or self._context_rebinder is None:
            return context
        merged_intent = merge_semantic_intent(context.intent, resolution)
        return self._context_rebinder(request, merged_intent)

    def _binding_fields(
        self,
        request: CharacterDesignRequest,
        context: CharacterPlanningContextV2,
        field_authorization_policy: FieldAuthorizationPolicy,
        concept_batch_id: str | None,
        *,
        route_role: str = "PRIMARY",
        failover_trigger: str | None = None,
    ) -> dict[str, Any]:
        fallback = self._fallback_route
        return {
            "request_id": request.request_id,
            "concept_batch_id": concept_batch_id,
            "user_requirement_fingerprint": user_requirement_fingerprint(request),
            "context_fingerprint": context_fingerprint(context),
            "authorization_fingerprint": authorization_fingerprint(
                field_authorization_policy
            ),
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "contract_version": CHECKPOINT_CONTRACT_VERSION,
            "model_config_fingerprint": model_config_fingerprint(
                provider=self._checkpoint_provider,
                model=self._checkpoint_model,
                base_url=self._checkpoint_base_url,
                reasoning_mode=self._reasoning_mode,
            ),
            "provider": self._checkpoint_provider,
            "model": self._checkpoint_model,
            "reasoning_mode": self._reasoning_mode,
            "route_role": route_role,
            "fallback_provider": fallback.provider if fallback is not None else None,
            "fallback_model": fallback.model_name if fallback is not None else None,
            "fallback_base_url": fallback.base_url if fallback is not None else None,
            "fallback_reasoning_mode": self._fallback_reasoning_mode,
            "fallback_model_config_fingerprint": (
                fallback.fingerprint if fallback is not None else None
            ),
            "failover_trigger": failover_trigger,
            "generation_timeout_fingerprint": self._generation_timeout.fingerprint(),
        }

    def _save_checkpoint(
        self,
        *,
        binding: Mapping[str, Any],
        request: CharacterDesignRequest,
        request_metadata: Mapping[str, Any],
        field_authorization_policy: FieldAuthorizationPolicy,
        next_stage: str,
        search: ConceptSearchResult | None = None,
        semantic_intent_resolution: SemanticIntentResolution | None = None,
        selector: ConceptSelectionResult | None = None,
        selector_selection: ConceptSelectionResult | None = None,
        resolution_input: CharacterResolutionInput | None = None,
        resolution_result: CharacterResolutionResult | None = None,
        resolved_direction: ResolvedCharacterDirection | None = None,
        planner_plan: CharacterDesignPlanV2 | None = None,
        planner_diagnostics: CharacterPlannerV1Diagnostics | None = None,
        spec: Any = None,
        finalization_input: CharacterFinalizationInputV1 | None = None,
        planning_model_invocations: Sequence[ModelInvocationAudit] = (),
    ) -> None:
        if self._checkpoint_store is None:
            return
        sanitized_search = (
            replace(search, raw_resolved_intent=None) if search is not None else None
        )
        checkpoint = CharacterGenerationCheckpoint(
            **dict(binding),
            request=request,
            request_metadata=dict(request_metadata),
            field_authorization_policy=field_authorization_policy,
            next_stage=next_stage,
            selected_concept_id=(
                selector.selected_seed.concept_id
                if selector is not None
                else (
                    resolved_direction.concept_id
                    if resolved_direction is not None
                    else None
                )
            ),
            spec_digest=spec.spec_digest if spec is not None else None,
            search=sanitized_search,
            semantic_intent_resolution=semantic_intent_resolution,
            selector=selector,
            selector_selection=selector_selection,
            resolution_input=resolution_input,
            resolution_result=resolution_result,
            resolved_direction=resolved_direction,
            planner_plan=planner_plan,
            planner_diagnostics=planner_diagnostics,
            spec=spec,
            finalization_input=finalization_input,
            planning_model_invocations=tuple(planning_model_invocations),
        )
        self._checkpoint_store.put(checkpoint)

    def _validate_checkpoint(
        self,
        checkpoint: CharacterGenerationCheckpoint,
        *,
        request: CharacterDesignRequest,
        field_authorization_policy: FieldAuthorizationPolicy,
        concept_batch_id: str | None,
        binding: Mapping[str, Any],
        selected_concept_seed: CharacterConceptSeedV2 | None = None,
        resume_on_fallback: bool = False,
    ) -> None:
        del field_authorization_policy

        def fail(reason: str, message: str) -> None:
            raise CharacterGenerationCheckpointError(reason, message)

        if not isinstance(checkpoint, CharacterGenerationCheckpoint):
            fail(
                CheckpointResumeReason.STAGE_INVALID,
                "阶段检查点格式无效，无法直接恢复。",
            )
        if (
            checkpoint.schema_version != CHECKPOINT_SCHEMA_VERSION
            or checkpoint.contract_version != CHECKPOINT_CONTRACT_VERSION
        ):
            fail(
                CheckpointResumeReason.CONTRACT_CHANGED,
                "阶段契约版本已变化，无法直接恢复历史生成阶段。",
            )
        if checkpoint.request_id != request.request_id:
            fail(
                CheckpointResumeReason.REQUEST_CHANGED,
                "请求标识与检查点不一致，无法直接恢复。",
            )
        if checkpoint.user_requirement_fingerprint != binding["user_requirement_fingerprint"]:
            fail(
                CheckpointResumeReason.REQUIREMENT_CHANGED,
                "用户原始需求已变化，无法直接恢复历史生成阶段。",
            )
        if checkpoint.concept_batch_id != concept_batch_id:
            fail(
                CheckpointResumeReason.BATCH_MISMATCH,
                "概念批次标识与检查点不一致，无法直接恢复。",
            )
        if checkpoint.context_fingerprint != binding["context_fingerprint"]:
            fail(
                CheckpointResumeReason.CONTEXT_CHANGED,
                "Canon 或规划上下文已变化，无法直接恢复历史生成阶段。",
            )
        if checkpoint.authorization_fingerprint != binding["authorization_fingerprint"]:
            fail(
                CheckpointResumeReason.AUTHORIZATION_CHANGED,
                "字段授权边界已变化，无法直接恢复历史生成阶段。",
            )
        if (
            checkpoint.model_config_fingerprint != binding["model_config_fingerprint"]
            or checkpoint.provider != self._checkpoint_provider
            or checkpoint.model != self._checkpoint_model
            or checkpoint.reasoning_mode != self._reasoning_mode
        ):
            fail(
                CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                "主模型或生成模式配置已变化，无法直接恢复历史生成阶段。",
            )
        expected_fallback_fingerprint = binding.get(
            "fallback_model_config_fingerprint"
        )
        if expected_fallback_fingerprint != checkpoint.fallback_model_config_fingerprint:
            fail(
                CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                "备用模型或生成模式配置已变化，与检查点的原始授权路由不一致。",
            )
        if checkpoint.fallback_model_config_fingerprint is not None:
            fallback = self._fallback_route
            if (
                fallback is None
                or checkpoint.fallback_provider != fallback.provider
                or checkpoint.fallback_model != fallback.model_name
                or checkpoint.fallback_base_url != fallback.base_url
                or checkpoint.fallback_reasoning_mode != self._fallback_reasoning_mode
            ):
                fail(
                    CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                    "备用模型路由与检查点绑定的授权路由不一致。",
                )
        if resume_on_fallback and checkpoint.fallback_model_config_fingerprint is None:
            fail(
                CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                "检查点创建时未绑定备用模型路由，不能通过备用模型绕过原始配置校验。",
            )
        if checkpoint.generation_timeout_fingerprint != binding.get(
            "generation_timeout_fingerprint"
        ):
            fail(
                CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                "角色生成等待时间配置已变化，无法直接恢复历史生成阶段。",
            )
        if checkpoint.route_role not in {"PRIMARY", "FALLBACK"}:
            fail(
                CheckpointResumeReason.STAGE_INVALID,
                "阶段检查点路由身份无效，无法直接恢复。",
            )
        stage = checkpoint.next_stage
        if stage not in {"selector", "planner", "generator"}:
            fail(
                CheckpointResumeReason.STAGE_INVALID,
                "阶段检查点位置无效，无法直接恢复。",
            )
        if checkpoint.search is None:
            fail(
                CheckpointResumeReason.STAGE_INVALID,
                "阶段检查点缺少已验证的候选方向，无法直接恢复。",
            )
        try:
            validate_concept_seed_set(checkpoint.search.seeds)
        except Exception:
            fail(
                CheckpointResumeReason.STAGE_INVALID,
                "阶段检查点中的候选方向未通过校验，无法直接恢复。",
            )
        if stage in {"planner", "generator"}:
            if (
                checkpoint.selector is None
                or checkpoint.selector_selection is None
                or checkpoint.resolution_input is None
                or checkpoint.resolution_result is None
                or checkpoint.resolved_direction is None
                or checkpoint.selected_concept_id is None
            ):
                fail(
                    CheckpointResumeReason.STAGE_INVALID,
                    "阶段检查点缺少已验证的选择结果，无法直接恢复。",
                )
            if checkpoint.selector.selected_seed.concept_id != checkpoint.selected_concept_id:
                fail(
                    CheckpointResumeReason.SELECTED_CONCEPT_MISMATCH,
                    "阶段检查点中的选中方向不一致，无法直接恢复。",
                )
            if (
                selected_concept_seed is not None
                and selected_concept_seed.concept_id != checkpoint.selected_concept_id
            ):
                fail(
                    CheckpointResumeReason.SELECTED_CONCEPT_MISMATCH,
                    "当前选中方向与检查点不一致，无法直接恢复。",
                )
        if stage == "generator":
            if (
                checkpoint.planner_plan is None
                or checkpoint.planner_diagnostics is None
                or checkpoint.spec is None
                or checkpoint.finalization_input is None
                or checkpoint.spec_digest is None
            ):
                fail(
                    CheckpointResumeReason.STAGE_INVALID,
                    "阶段检查点缺少已验证的 Frozen Spec，无法直接恢复 Generator。",
                )
            if (
                checkpoint.spec.spec_digest != checkpoint.spec_digest
                or checkpoint.finalization_input.spec_digest != checkpoint.spec_digest
            ):
                fail(
                    CheckpointResumeReason.SPEC_MISMATCH,
                    "Frozen Spec 指纹不匹配，无法直接恢复 Generator。",
                )

    def validate_resume_checkpoint(
        self,
        checkpoint: CharacterGenerationCheckpoint,
        *,
        request: CharacterDesignRequest,
        field_authorization_policy: FieldAuthorizationPolicy,
        concept_batch_id: str | None = None,
        initial_resolved_intent: Mapping[str, object] | None = None,
        selected_concept_seed: CharacterConceptSeedV2 | None = None,
        resume_on_fallback: bool = False,
    ) -> None:
        """Synchronously verify checkpoint binding without calling a provider."""

        if not isinstance(request, CharacterDesignRequest):
            raise TypeError("request must be a CharacterDesignRequest")
        if not isinstance(field_authorization_policy, FieldAuthorizationPolicy):
            raise TypeError("field_authorization_policy must be a FieldAuthorizationPolicy")
        if not isinstance(checkpoint, CharacterGenerationCheckpoint):
            raise CharacterGenerationCheckpointError(
                CheckpointResumeReason.STAGE_INVALID,
                "阶段检查点格式无效，无法直接恢复。",
            )
        context, _ = self._build_base_context(request, initial_resolved_intent)
        binding = self._binding_fields(
            request,
            context,
            field_authorization_policy,
            concept_batch_id,
        )
        self._validate_checkpoint(
            checkpoint,
            request=request,
            field_authorization_policy=field_authorization_policy,
            concept_batch_id=concept_batch_id,
            binding=binding,
            selected_concept_seed=selected_concept_seed,
            resume_on_fallback=resume_on_fallback,
        )

    @staticmethod
    def _invocation_id(audit: ModelInvocationAudit | None) -> str | None:
        if audit is None:
            return None
        return f"{audit.session_id}:{audit.turn_number}"

    def _build_selected_concept_planning(
        self,
        context: CharacterPlanningContextV2,
        selected_concept_seed: CharacterConceptSeedV2,
        concept_candidates: Sequence[CharacterConceptSeedV2] | None,
    ) -> tuple[
        ConceptSearchResult,
        ConceptSelectionResult,
        CharacterResolutionInput,
        CharacterResolutionResult,
        ResolvedCharacterDirection,
        ConceptSelectionResult,
    ]:
        candidates = tuple(concept_candidates or (selected_concept_seed,))
        if len(candidates) == 1:
            if candidates[0].to_provider_dict() != selected_concept_seed.to_provider_dict():
                raise ValueError("selected seed differs from supplied candidate")
        else:
            candidates = validate_concept_seed_set(candidates)
            matches = [
                item
                for item in candidates
                if item.concept_id == selected_concept_seed.concept_id
            ]
            if (
                len(matches) != 1
                or matches[0].to_provider_dict() != selected_concept_seed.to_provider_dict()
            ):
                raise ValueError("selected seed must exactly match one supplied candidate")
        candidates = tuple(
            item.with_status(CharacterConceptSeedStatus.PROPOSED) for item in candidates
        )
        selected_seed = next(
            item
            for item in candidates
            if item.concept_id == selected_concept_seed.concept_id
        )
        selection_reasons = ("用户选择该概念方向并请求展开。",)
        local_selection = CharacterConceptSelectionV2(
            selected_concept_id=selected_seed.concept_id,
            selection_reasons=selection_reasons,
        )
        taste_reports = evaluate_concept_seed_set_taste(
            candidates,
            brief=context.intent.raw_request,
            origin_locked=_origin_locked(context),
        )
        search = ConceptSearchResult(
            seeds=candidates,
            diagnostics=ConceptSearchDiagnostics(
                logical_invocation_count=0,
                concept_count=len(candidates),
                distinct_axes=compute_distinct_concept_axes(candidates),
                structured_parse_succeeded=True,
                taste_guard_summary={
                    key: report.to_dict() for key, report in taste_reports.items()
                },
            ),
        )
        selector = ConceptSelectionResult(
            seeds=candidates,
            selection=local_selection,
            selected_seed=selected_seed.with_status(CharacterConceptSeedStatus.SELECTED),
            diagnostics=ConceptSelectionDiagnostics(
                logical_invocation_count=0,
                selected_concept_id=selected_seed.concept_id,
                structured_parse_succeeded=True,
            ),
        )
        user_command = UserResolutionCommand.select(
            selected_seed.concept_id,
            reasons=selection_reasons,
        )
        metadata = DecisionMetadataSet.from_selector(
            search.seeds,
            selector.selection,
            source_invocation_id=self._invocation_id(search.diagnostics.model_invocation),
            selector_invocation_id=self._invocation_id(
                selector.diagnostics.model_invocation
            ),
            allow_single_candidate=True,
        )
        resolution_input = build_resolution_input_from_search_and_selection(
            search,
            selector,
            metadata,
            allow_single_candidate=True,
        )
        resolution = resolve_character_direction(
            DecisionResolutionMode.USER_DECIDE,
            resolution_input,
            user_command=user_command,
        )
        resolved_direction = ResolvedCharacterDirection.from_result(
            resolution,
            resolution_input.candidate_set,
        )
        effective_selection = _effective_selection_result(
            selector,
            resolution,
            resolution_input,
        )
        return (
            search,
            selector,
            resolution_input,
            resolution,
            resolved_direction,
            effective_selection,
        )

    def _resolve_planning_direction(
        self,
        search: ConceptSearchResult,
        selector: ConceptSelectionResult,
    ) -> tuple[
        CharacterResolutionInput,
        CharacterResolutionResult,
        ResolvedCharacterDirection,
        ConceptSelectionResult,
    ]:
        metadata = DecisionMetadataSet.from_selector(
            search.seeds,
            selector.selection,
            source_invocation_id=self._invocation_id(search.diagnostics.model_invocation),
            selector_invocation_id=self._invocation_id(
                selector.diagnostics.model_invocation
            ),
            allow_single_candidate=False,
        )
        resolution_input = build_resolution_input_from_search_and_selection(
            search,
            selector,
            metadata,
            allow_single_candidate=False,
        )
        resolution = resolve_character_direction(
            DecisionResolutionMode.LEGACY_AI_SELECT,
            resolution_input,
            user_command=None,
        )
        resolved_direction = ResolvedCharacterDirection.from_result(
            resolution,
            resolution_input.candidate_set,
        )
        effective_selection = _effective_selection_result(
            selector,
            resolution,
            resolution_input,
        )
        return resolution_input, resolution, resolved_direction, effective_selection

    def _generator_for(self, route: _WorkflowRoute) -> CharacterGenerationV2Generator:
        if route.role == "PRIMARY":
            return self._generator
        if self._fallback_generator is None:
            self._fallback_generator = CharacterGenerationV2Generator(
                route.model,
                authoring_guideline=self._authoring_guideline,
                ability_canon=self._ability_canon,
                proposal_mode=self._proposal_mode,
                reasoning_mode=self._fallback_reasoning_mode,
                output_token_budget=route.decision("generator").output_token_budget,
                request_timeout_provider=lambda: self._effective_stage_request_timeout(
                    "generator",
                    stage_budget_seconds=GENERATOR_STAGE_BUDGET_SECONDS,
                ),
            )
        return self._fallback_generator

    @staticmethod
    def _route_key(route: _WorkflowRoute | None) -> str | None:
        if route is None:
            return None
        return route_identity_key(
            provider=route.provider,
            model=route.model_name,
            base_url=route.base_url,
        )

    def _active_cooldown(self, route: _WorkflowRoute | None):
        if route is None or self._cooldown_registry is None:
            return None
        key = self._route_key(route)
        return self._cooldown_registry.active(key) if key else None

    def _effective_stage_request_timeout(
        self,
        stage: str,
        *,
        stage_budget_seconds: float | None = None,
    ) -> float | None:
        invocation = current_invocation_context()
        return effective_stage_request_timeout_seconds(
            self._generation_timeout,
            stage,
            remaining_seconds=(
                invocation.deadline.remaining_seconds()
                if invocation is not None
                else None
            ),
            stage_budget_seconds=stage_budget_seconds,
            transport_cap_seconds=TRANSPORT_HARD_CAP_SECONDS,
        )

    @staticmethod
    def _routes_distinct(
        primary: _WorkflowRoute,
        fallback: _WorkflowRoute | None,
    ) -> bool:
        if fallback is None:
            return False
        return (
            (primary.provider or "").strip().lower(),
            (primary.model_name or "").strip(),
            (primary.base_url or "").strip().rstrip("/").lower(),
        ) != (
            (fallback.provider or "").strip().lower(),
            (fallback.model_name or "").strip(),
            (fallback.base_url or "").strip().rstrip("/").lower(),
        )

    @staticmethod
    def _collect_error_audits(
        error: BaseException,
        metadata: RouteAuditMetadata | None,
    ) -> tuple[ModelInvocationAudit, ...]:
        values: list[ModelInvocationAudit] = []
        attached = getattr(error, "model_invocations", ())
        if isinstance(attached, (list, tuple)):
            for item in attached:
                if isinstance(item, ModelInvocationAudit) and item not in values:
                    values.append(item)
        audit = getattr(error, "audit", None)
        if isinstance(audit, ModelInvocationAudit) and audit not in values:
            values.append(audit)
        return tuple(apply_route_metadata(item, metadata) for item in values)

    @staticmethod
    def _attach_invocations(
        error: BaseException,
        audits: Sequence[ModelInvocationAudit],
    ) -> None:
        existing = getattr(error, "model_invocations", ())
        combined: list[ModelInvocationAudit] = []
        for item in (
            *(existing if isinstance(existing, (list, tuple)) else ()),
            *audits,
        ):
            if isinstance(item, ModelInvocationAudit) and item not in combined:
                combined.append(item)
        error.model_invocations = tuple(combined)  # type: ignore[attr-defined]

    @staticmethod
    def _error_from_generator_failure(
        result: CharacterGenerationV2Result,
    ) -> BaseException | None:
        failure = result.failure_reason
        audits = tuple(result.audit.model_invocations)
        last = audits[-1] if audits else None
        usage = last.usage if last is not None else None
        response_format = result.audit.proposal_version or "character_draft"
        if failure is CharacterGenerationV2FailureReason.REASONING_BUDGET_EXHAUSTED:
            error: BaseException = ModelReasoningBudgetExhaustedError(
                "Provider consumed the entire output budget on internal reasoning",
                response_format=response_format,
                output_token_budget=(
                    last.effective_max_output_tokens if last is not None else None
                ),
                reasoning_tokens=(
                    usage.reasoning_tokens if usage is not None else None
                ),
                visible_output_tokens=(
                    usage.visible_output_tokens if usage is not None else 0
                ),
            )
        elif failure is CharacterGenerationV2FailureReason.OUTPUT_TOKEN_BUDGET_EXCEEDED:
            reasoning_tokens = usage.reasoning_tokens if usage is not None else None
            visible = usage.visible_output_tokens if usage is not None else None
            output_tokens = usage.output_tokens if usage is not None else None
            dominant = bool(
                reasoning_tokens is not None
                and visible is not None
                and output_tokens is not None
                and output_tokens > 0
                and reasoning_tokens > 0
                and visible > 0
                and reasoning_tokens / output_tokens >= 0.8
            )
            error = ModelOutputTruncatedError(
                "Provider stopped at the bounded output-token limit",
                response_format=response_format,
                output_token_budget=(
                    last.effective_max_output_tokens if last is not None else None
                ),
                reasoning_tokens=reasoning_tokens,
                visible_output_tokens=visible,
                reasoning_dominant_truncation=dominant,
            )
        elif failure in {
            CharacterGenerationV2FailureReason.PROVIDER_FAILURE,
            CharacterGenerationV2FailureReason.RECOVERY_PROVIDER_FAILURE,
        }:
            outcome = last.outcome if last is not None else "provider"
            status = last.upstream_status if last is not None else None
            if outcome == "rate_limit":
                error = ModelRateLimitError(
                    "Provider rate limit reached",
                    rate_limit_category=(
                        last.rate_limit_category if last is not None else None
                    ),
                    retry_after_seconds=(
                        last.retry_after_seconds if last is not None else None
                    ),
                    suggested_wait_seconds=(
                        last.suggested_wait_seconds if last is not None else None
                    ),
                )
            elif outcome == "timeout":
                error = ModelTimeoutError("Provider timed out")
            elif outcome == "authentication":
                error = ModelAuthenticationError("Provider authentication failed")
            elif outcome == "unavailable" or status in {500, 502, 503, 504}:
                error = ModelUnavailableError("Provider unavailable")
            else:
                error = ModelProviderError("Provider request failed")
        elif failure in {
            CharacterGenerationV2FailureReason.STRUCTURED_OUTPUT_FAILURE,
            CharacterGenerationV2FailureReason.PROPOSAL_CONTRACT_FAILURE,
            CharacterGenerationV2FailureReason.STRUCTURAL_RECOVERY_FAILURE,
        }:
            error = ModelMalformedResponseError(
                "Provider response did not satisfy the structured contract",
                reason_code="INVALID_JSON",
            )
        else:
            return None
        error.audit = last  # type: ignore[attr-defined]
        error.model_invocations = audits  # type: ignore[attr-defined]
        return error

    def generate(
        self,
        request: CharacterDesignRequest,
        *,
        field_authorization_policy: FieldAuthorizationPolicy,
        bounded_canon_evidence: Sequence[BoundedGenerationEvidenceV1] = (),
        selected_concept_seed: CharacterConceptSeedV2 | None = None,
        concept_candidates: Sequence[CharacterConceptSeedV2] | None = None,
        initial_resolved_intent: Mapping[str, object] | None = None,
        recent_batches: tuple[tuple[str, ...], ...] = (),
        concept_batch_id: str | None = None,
        request_metadata: Mapping[str, Any] | None = None,
        resume_checkpoint: CharacterGenerationCheckpoint | None = None,
        force_fallback: bool = False,
        resume_on_fallback: bool = False,
        authorized_fallback_trigger: str | None = None,
        extra_resumed_invocations: Sequence[ModelInvocationAudit] = (),
    ) -> CharacterGenerationV2WorkflowResult:
        """Run V2 with fixed B1A policy and adapter-projected, bounded Canon facts.

        Canon evidence is a separate B1B input: it cannot alter policy, and
        raw Project Canon records never enter this workflow.
        """

        if not isinstance(request, CharacterDesignRequest):
            raise TypeError("request must be a CharacterDesignRequest")
        if not isinstance(field_authorization_policy, FieldAuthorizationPolicy):
            raise TypeError("field_authorization_policy must be a FieldAuthorizationPolicy")
        if isinstance(bounded_canon_evidence, (str, bytes, Mapping)) or not isinstance(
            bounded_canon_evidence, Sequence
        ):
            raise TypeError("bounded_canon_evidence must be a sequence")
        canonical_evidence = tuple(bounded_canon_evidence)
        if any(
            not isinstance(item, BoundedGenerationEvidenceV1)
            for item in canonical_evidence
        ):
            raise TypeError(
                "bounded_canon_evidence must contain BoundedGenerationEvidenceV1 values"
            )
        if selected_concept_seed is not None and not isinstance(
            selected_concept_seed, CharacterConceptSeedV2
        ):
            raise TypeError("selected_concept_seed must be a CharacterConceptSeedV2")
        if concept_candidates is not None and (
            isinstance(concept_candidates, (str, bytes, Mapping))
            or not isinstance(concept_candidates, Sequence)
            or not all(isinstance(item, CharacterConceptSeedV2) for item in concept_candidates)
        ):
            raise TypeError("concept_candidates must be a sequence of CharacterConceptSeedV2 values")
        if selected_concept_seed is None and concept_candidates is not None:
            raise ValueError("concept_candidates require selected_concept_seed")
        if resume_checkpoint is not None and not isinstance(
            resume_checkpoint, CharacterGenerationCheckpoint
        ):
            raise TypeError("resume_checkpoint must be a CharacterGenerationCheckpoint")

        context, initial_semantic_resolution = self._build_base_context(
            request,
            initial_resolved_intent,
        )

        spec_inputs = self._spec_inputs_provider(
            request,
            context,
            field_authorization_policy,
        )
        if not isinstance(spec_inputs, CharacterGenerationV2SpecInputs):
            raise TypeError("spec_inputs_provider must return CharacterGenerationV2SpecInputs")

        unauthorized_required_fields = tuple(
            field_value.value
            for field_value in spec_inputs.required_generation_fields
            if field_authorization_policy.for_field(field_value).state
            is FieldAuthorizationState.UNAUTHORIZED
        )
        if unauthorized_required_fields:
            raise ValueError(
                "SpecInputs requires unauthorized generation field(s): "
                + ", ".join(unauthorized_required_fields)
            )
        if not spec_inputs.required_generation_fields:
            raise ValueError("SpecInputs must require at least one authorized field")

        binding = self._binding_fields(
            request,
            context,
            field_authorization_policy,
            concept_batch_id,
        )
        request_metadata_mapping: Mapping[str, Any] = (
            dict(request_metadata)
            if request_metadata is not None
            else (
                dict(resume_checkpoint.request_metadata)
                if resume_checkpoint is not None
                else dict(request.to_dict())
            )
        )
        resumed_from_stage: str | None = None
        if resume_checkpoint is not None:
            self._validate_checkpoint(
                resume_checkpoint,
                request=request,
                field_authorization_policy=field_authorization_policy,
                concept_batch_id=concept_batch_id,
                binding=binding,
                selected_concept_seed=selected_concept_seed,
                resume_on_fallback=resume_on_fallback or force_fallback,
            )
            resumed_from_stage = resume_checkpoint.next_stage

        primary_route = self._primary_route
        fallback_route = self._fallback_route
        active_route = primary_route
        route_role = "PRIMARY"
        failover_trigger: str | None = None
        failover_count = 0
        resumed_from_checkpoint = resume_checkpoint is not None
        if resume_checkpoint is not None and resume_checkpoint.route_role == "FALLBACK":
            if fallback_route is None:
                raise CharacterGenerationCheckpointError(
                    CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                    "检查点绑定的备用模型路由当前不可用，无法继续已切换的任务。",
                )
            active_route = fallback_route
            route_role = "FALLBACK"
            failover_count = 1
            failover_trigger = (
                resume_checkpoint.failover_trigger or authorized_fallback_trigger
            )
        elif force_fallback or resume_on_fallback:
            if fallback_route is None:
                raise CharacterGenerationCheckpointError(
                    CheckpointResumeReason.MODEL_CONFIG_CHANGED,
                    "当前未配置与检查点匹配的备用模型，无法使用备用模型继续。",
                )
            active_route = fallback_route
            route_role = "FALLBACK"
            failover_count = 1
            failover_trigger = authorized_fallback_trigger or (
                resume_checkpoint.failover_trigger
                if resume_checkpoint is not None
                else None
            ) or "AUTHORIZED_FALLBACK"
        binding["route_role"] = route_role
        binding["failover_trigger"] = failover_trigger
        stage_audits: list[ModelInvocationAudit] = []
        if resume_checkpoint is not None:
            stage_audits.extend(resume_checkpoint.planning_model_invocations)
        for item in extra_resumed_invocations:
            if isinstance(item, ModelInvocationAudit) and item not in stage_audits:
                stage_audits.append(item)
        failover_context: dict[str, Any] = {
            "primary_classification": None,
            "primary_failure_audits": (),
            "primary_failure_code": None,
        }

        def stage_request_timeout(
            stage: str,
            *,
            stage_budget_seconds: float | None = None,
        ) -> float | None:
            return self._effective_stage_request_timeout(
                stage,
                stage_budget_seconds=stage_budget_seconds,
            )

        def timeout_model(
            stage: str,
            model: AgentModel,
            *,
            stage_budget_seconds: float | None = None,
        ) -> AgentModel:
            timeout_seconds = stage_request_timeout(
                stage,
                stage_budget_seconds=stage_budget_seconds,
            )
            if timeout_seconds is None:
                return model
            return _StageTimeoutModel(model, timeout_seconds)

        def search_timeout(route: _WorkflowRoute) -> float | None:
            invocation = current_invocation_context()
            if (
                self._generation_timeout.custom
                or invocation is None
                or route is not primary_route
            ):
                return None
            return initial_search_timeout(
                route.profile, route.model_name, route.base_url,
                remaining_seconds=invocation.deadline.remaining_seconds(),
                timeout_failover=(
                    fallback_route is not None and self._failover_mode != "off"
                    and self._failover_triggers["full_attempt_timeout"]
                ),
            )

        def stage_metadata(
            stage: str,
            role: str,
            trigger: str | None,
            count: int,
        ) -> RouteAuditMetadata:
            return RouteAuditMetadata(
                logical_stage=stage,
                route_role=role,
                failover_trigger=trigger,
                failover_count=count,
                original_provider=primary_route.provider,
                original_model=primary_route.model_name,
                resumed_from_checkpoint=resumed_from_checkpoint,
            )

        def mark_progress_failover(
            *,
            state: str,
            stage: str | None,
            trigger: str | None,
            reason: str | None,
        ) -> None:
            progress = current_live_execution_progress()
            if progress is None:
                return
            try:
                progress.mark_failover(
                    state=state,
                    stage=stage,
                    trigger=trigger,
                    primary_provider=primary_route.provider,
                    primary_model=primary_route.model_name,
                    fallback_provider=(
                        fallback_route.provider if fallback_route is not None else None
                    ),
                    fallback_model=(
                        fallback_route.model_name if fallback_route is not None else None
                    ),
                    reason=reason,
                )
            except Exception:  # pragma: no cover - progress must not break generation
                pass

        def update_checkpoint_for_fallback(trigger: str | None) -> None:
            if self._checkpoint_store is None:
                return
            stored = self._checkpoint_store.get(request.request_id)
            if stored is not None:
                self._checkpoint_store.put(
                    replace(
                        stored,
                        route_role="FALLBACK",
                        failover_trigger=trigger,
                        planning_model_invocations=tuple(stage_audits),
                    )
                )

        next_stage = resume_checkpoint.next_stage if resume_checkpoint is not None else None
        # Preflight: an active primary cooldown never silently waits again.
        if route_role == "PRIMARY" and self._cooldown_registry is not None:
            cooldown = self._active_cooldown(primary_route)
            if cooldown is not None:
                cooldown_stage = _STAGE_FOR_PHASE[next_stage or "concept_search"]
                classification = FailureClassification(
                    trigger=cooldown.trigger,
                    category=FailureCategory.AUTO,
                    provider_fault=True,
                    summary=trigger_label(cooldown.trigger),
                    details={},
                )
                invocation_context_now = current_invocation_context()
                cancelled_now = bool(
                    invocation_context_now is not None
                    and invocation_context_now.cancellation.is_cancelled()
                )
                remaining_now = (
                    invocation_context_now.deadline.remaining_seconds()
                    if invocation_context_now is not None
                    else None
                )
                evaluation = evaluate_failover(
                    classification,
                    mode=self._failover_mode,
                    triggers=self._failover_triggers,
                    fallback_available=fallback_route is not None,
                    fallback_route_distinct=self._routes_distinct(
                        primary_route, fallback_route
                    ),
                    stage=cooldown_stage,
                    deadline_remaining_seconds=remaining_now,
                    cancelled=cancelled_now,
                )
                if evaluation.allowed and evaluation.requires_confirmation:
                    mark_progress_failover(
                        state="CONFIRMATION_REQUIRED",
                        stage=cooldown_stage,
                        trigger=cooldown.trigger,
                        reason=cooldown.reason,
                    )
                    confirmation = ProviderFailoverConfirmationRequiredError(
                        f"主模型处于短期故障冷却中（{cooldown.reason}）。"
                        "尚未调用备用模型，等待你确认是否使用备用模型继续。",
                        trigger=cooldown.trigger,
                        failed_stage=cooldown_stage,
                        primary_provider=primary_route.provider,
                        primary_model=primary_route.model_name,
                        fallback_provider=(
                            fallback_route.provider if fallback_route is not None else None
                        ),
                        fallback_model=(
                            fallback_route.model_name if fallback_route is not None else None
                        ),
                        primary_failure_code=cooldown.trigger,
                        primary_invocations=(),
                        checkpoint_stage=next_stage,
                    )
                    confirmation.model_invocations = tuple(stage_audits)  # type: ignore[attr-defined]
                    raise confirmation
                if evaluation.allowed and fallback_route is not None:
                    fallback_cooldown = self._active_cooldown(fallback_route)
                    if fallback_cooldown is not None:
                        raise ProviderCooldownActiveError(
                            f"主模型处于短期故障冷却中，备用模型也处于冷却中"
                            f"（{fallback_cooldown.reason}）；本次未发起模型调用。",
                            provider=fallback_route.provider,
                            model=fallback_route.model_name,
                            trigger=fallback_cooldown.trigger,
                            remaining_seconds=fallback_cooldown.remaining_seconds,
                        )
                    active_route = fallback_route
                    route_role = "FALLBACK"
                    failover_trigger = cooldown.trigger
                    failover_count = 1
                    binding["route_role"] = "FALLBACK"
                    binding["failover_trigger"] = failover_trigger
                    mark_progress_failover(
                        state="COOLDOWN_SWITCH",
                        stage=cooldown_stage,
                        trigger=cooldown.trigger,
                        reason=cooldown.reason,
                    )
                else:
                    raise ProviderCooldownActiveError(
                        f"主模型处于短期故障冷却中（{cooldown.reason}）；"
                        "系统没有自动重复调用主模型。你可以稍后重试、在模型设置中重新评估冷却状态，或配置已授权的备用模型。",
                        provider=primary_route.provider,
                        model=primary_route.model_name,
                        trigger=cooldown.trigger,
                        remaining_seconds=cooldown.remaining_seconds,
                    )

        # A confirmed or cooldown switch can fail before the next stage save.
        # Bind the existing checkpoint only after validating the authorized route.
        if route_role == "FALLBACK" and resume_checkpoint is not None and resume_checkpoint.route_role == "PRIMARY":
            update_checkpoint_for_fallback(failover_trigger)

        def invoke_stage(
            stage: str,
            phase: str,
            operation: Callable[[_WorkflowRoute], Any],
            *,
            probe_generator_failure: bool = False,
        ) -> Any:
            nonlocal active_route, route_role, failover_trigger, failover_count

            def call_route(
                route: _WorkflowRoute,
                role: str,
                trigger: str | None,
                count: int,
            ) -> Any:
                metadata = stage_metadata(stage, role, trigger, count)
                with generation_phase(phase):
                    with route_audit_scope(metadata):
                        result = operation(route)
                        if (
                            probe_generator_failure
                            and isinstance(result, CharacterGenerationV2Result)
                            and result.status is CharacterGenerationV2Status.FAILED
                        ):
                            failure_error = self._error_from_generator_failure(result)
                            if failure_error is not None:
                                annotated = tuple(
                                    apply_route_metadata(item, metadata)
                                    for item in result.audit.model_invocations
                                )
                                failure_error.model_invocations = annotated  # type: ignore[attr-defined]
                                if annotated:
                                    failure_error.audit = annotated[-1]  # type: ignore[attr-defined]
                                raise _GeneratorResultFailure(failure_error, result)
                        return result

            def attempt(
                route: _WorkflowRoute,
                role: str,
                trigger: str | None,
                count: int,
            ) -> Any:
                nonlocal active_route, route_role, failover_trigger, failover_count
                metadata = stage_metadata(stage, role, trigger, count)
                try:
                    result = call_route(route, role, trigger, count)
                except Exception as caught:
                    if isinstance(caught, _GeneratorResultFailure):
                        original_error: BaseException = caught.error
                        original_result: Any = caught.result
                    else:
                        original_error = caught
                        original_result = None
                    classification = classify_provider_failure(original_error)
                    error_audits = self._collect_error_audits(original_error, metadata)
                    if role == "FALLBACK":
                        fallback_classification = classification
                        if (
                            self._cooldown_registry is not None
                            and fallback_classification.provider_fault
                        ):
                            key = self._route_key(route)
                            if key:
                                self._cooldown_registry.record_failure(
                                    key, fallback_classification
                                )
                        mark_progress_failover(
                            state="FAILED",
                            stage=stage,
                            trigger=failover_trigger or classification.trigger,
                            reason=fallback_classification.summary,
                        )
                        if isinstance(
                            original_error,
                            (ModelCancelledError, ModelDeadlineExceededError),
                        ):
                            self._attach_invocations(
                                original_error, tuple(stage_audits) + error_audits
                            )
                            raise original_error
                        primary_trigger = failover_trigger or classification.trigger
                        wrapped = ProviderFailoverFailedError(
                            f"主模型失败（{trigger_label(primary_trigger)}），"
                            f"切换备用模型后仍失败（{fallback_classification.summary}）。"
                            "系统已停止，不会继续重试或循环切换。",
                            trigger=primary_trigger,
                            failed_stage=stage,
                            primary_provider=primary_route.provider,
                            primary_model=primary_route.model_name,
                            fallback_provider=(
                                fallback_route.provider
                                if fallback_route is not None
                                else None
                            ),
                            fallback_model=(
                                fallback_route.model_name
                                if fallback_route is not None
                                else None
                            ),
                            primary_failure_code=(
                                failover_context.get("primary_failure_code")
                                or primary_trigger
                            ),
                            fallback_failure_code=fallback_classification.trigger,
                            primary_invocations=tuple(
                                failover_context.get("primary_failure_audits") or ()
                            ),
                            fallback_invocations=error_audits,
                        )
                        all_audits = tuple(stage_audits) + error_audits
                        wrapped.model_invocations = all_audits
                        if all_audits:
                            wrapped.audit = all_audits[-1]
                        raise wrapped from None

                    last_audit = error_audits[-1] if error_audits else None
                    failed_budget = getattr(
                        original_error, "output_token_budget", None
                    )
                    if failed_budget is None and last_audit is not None:
                        failed_budget = last_audit.effective_max_output_tokens
                    fallback_budget = (
                        fallback_route.decision(stage).output_token_budget
                        if fallback_route is not None and stage in {
                            "concept_search",
                            "concept_selector",
                            "planner",
                            "generator",
                        }
                        else None
                    )
                    estimated_input = (
                        last_audit.usage.input_tokens
                        if last_audit is not None
                        and last_audit.usage is not None
                        else None
                    )
                    fallback_context_limit = (
                        KNOWN_MODEL_CONTEXT_TOKENS.get(
                            (fallback_route.model_name or "").strip().lower()
                        )
                        if fallback_route is not None
                        else None
                    )
                    invocation_context_now = current_invocation_context()
                    cancelled_now = bool(
                        invocation_context_now is not None
                        and invocation_context_now.cancellation.is_cancelled()
                    )
                    remaining_now = (
                        invocation_context_now.deadline.remaining_seconds()
                        if invocation_context_now is not None
                        else None
                    )
                    evaluation = evaluate_failover(
                        classification,
                        mode=self._failover_mode,
                        triggers=self._failover_triggers,
                        fallback_available=fallback_route is not None,
                        fallback_route_distinct=self._routes_distinct(
                            primary_route, fallback_route
                        ),
                        stage=stage,
                        failed_output_budget=failed_budget,
                        fallback_output_budget=fallback_budget,
                        estimated_input_tokens=estimated_input,
                        fallback_context_limit=fallback_context_limit,
                        deadline_remaining_seconds=remaining_now,
                        cancelled=cancelled_now,
                    )
                    if evaluation.allowed:
                        error_audits = tuple(
                            replace(
                                item,
                                failover_trigger=classification.trigger,
                                failover_count=1,
                            )
                            for item in error_audits
                        )
                        if self._cooldown_registry is not None and classification.provider_fault:
                            key = self._route_key(primary_route)
                            if key:
                                self._cooldown_registry.record_failure(
                                    key, classification
                                )
                        if evaluation.requires_confirmation:
                            mark_progress_failover(
                                state="CONFIRMATION_REQUIRED",
                                stage=stage,
                                trigger=classification.trigger,
                                reason=classification.summary,
                            )
                            checkpoint_stage = None
                            if self._checkpoint_store is not None:
                                existing_checkpoint = self._checkpoint_store.get(
                                    request.request_id
                                )
                                if existing_checkpoint is not None:
                                    checkpoint_stage = existing_checkpoint.next_stage
                            confirmation = ProviderFailoverConfirmationRequiredError(
                                f"{classification.summary}。已停止主模型调用；"
                                "尚未调用备用模型，等待你确认是否使用备用模型继续。",
                                trigger=classification.trigger,
                                failed_stage=stage,
                                primary_provider=primary_route.provider,
                                primary_model=primary_route.model_name,
                                fallback_provider=(
                                    fallback_route.provider
                                    if fallback_route is not None
                                    else None
                                ),
                                fallback_model=(
                                    fallback_route.model_name
                                    if fallback_route is not None
                                    else None
                                ),
                                primary_failure_code=classification.trigger,
                                primary_invocations=error_audits,
                                checkpoint_stage=checkpoint_stage,
                            )
                            confirmation.model_invocations = (  # type: ignore[attr-defined]
                                tuple(stage_audits) + error_audits
                            )
                            raise confirmation
                        assert fallback_route is not None
                        fallback_cooldown = self._active_cooldown(fallback_route)
                        if fallback_cooldown is not None:
                            error = ProviderCooldownActiveError(
                                f"主模型失败（{classification.summary}）；"
                                f"备用模型也处于冷却中（{fallback_cooldown.reason}），"
                                "本次未调用备用模型。",
                                provider=fallback_route.provider,
                                model=fallback_route.model_name,
                                trigger=fallback_cooldown.trigger,
                                remaining_seconds=fallback_cooldown.remaining_seconds,
                            )
                            self._attach_invocations(
                                error, tuple(stage_audits) + error_audits
                            )
                            raise error
                        failover_context["primary_classification"] = classification
                        failover_context["primary_failure_audits"] = error_audits
                        failover_context["primary_failure_code"] = (
                            classification.trigger
                        )
                        stage_audits.extend(error_audits)
                        active_route = fallback_route
                        route_role = "FALLBACK"
                        failover_trigger = classification.trigger
                        failover_count = 1
                        binding["route_role"] = "FALLBACK"
                        binding["failover_trigger"] = failover_trigger
                        update_checkpoint_for_fallback(failover_trigger)
                        mark_progress_failover(
                            state="SWITCHING",
                            stage=stage,
                            trigger=classification.trigger,
                            reason=classification.summary,
                        )
                        mark_progress_failover(
                            state="RETRYING",
                            stage=stage,
                            trigger=classification.trigger,
                            reason=classification.summary,
                        )
                        result = attempt(
                            fallback_route,
                            "FALLBACK",
                            classification.trigger,
                            1,
                        )
                        mark_progress_failover(
                            state="COMPLETED",
                            stage=stage,
                            trigger=classification.trigger,
                            reason=classification.summary,
                        )
                        return result

                    if (
                        self._cooldown_registry is not None
                        and classification.provider_fault
                    ):
                        key = self._route_key(primary_route)
                        if key:
                            self._cooldown_registry.record_failure(
                                key, classification
                            )
                    if isinstance(original_error, ModelError):
                        self._attach_invocations(
                            original_error, tuple(stage_audits) + error_audits
                        )
                    elif error_audits and getattr(original_error, "model_invocations", ()):
                        # Only update errors that already carry their own provider invocation
                        # (e.g. CharacterConceptV2Error after a live turn), without turning
                        # pre-call crashes into provider_call_status="YES".
                        original_error.model_invocations = tuple(stage_audits) + error_audits  # type: ignore[attr-defined]
                    if original_result is not None:
                        return original_result
                    raise original_error
                else:
                    if self._cooldown_registry is not None:
                        key = self._route_key(route)
                        if key:
                            self._cooldown_registry.record_success(key)
                    return result

            return attempt(active_route, route_role, failover_trigger, failover_count)

        def append_stage_audit(stage: str, audit: Any) -> None:
            if not isinstance(audit, ModelInvocationAudit):
                return
            metadata = stage_metadata(
                stage, route_role, failover_trigger, failover_count
            )
            stage_audits.append(apply_route_metadata(audit, metadata))

        search: ConceptSearchResult | None = None
        semantic_intent_resolution: SemanticIntentResolution | None = None
        selector_selection: ConceptSelectionResult | None = None
        effective_selection: ConceptSelectionResult | None = None
        resolution_input: CharacterResolutionInput | None = None
        resolution_result: CharacterResolutionResult | None = None
        resolved_direction: ResolvedCharacterDirection | None = None
        planner_plan: CharacterDesignPlanV2 | None = None
        planner_diagnostics: CharacterPlannerV1Diagnostics | None = None
        spec: Any = None
        finalization_input: CharacterFinalizationInputV1 | None = None
        active_context = context

        if resume_checkpoint is not None:
            semantic_intent_resolution = resume_checkpoint.semantic_intent_resolution
            active_context = self._context_with_semantic_resolution(
                request,
                context,
                semantic_intent_resolution,
            )
            search = resume_checkpoint.search
            if next_stage in {"planner", "generator"}:
                selector_selection = resume_checkpoint.selector_selection
                effective_selection = resume_checkpoint.selector
                resolution_input = resume_checkpoint.resolution_input
                resolution_result = resume_checkpoint.resolution_result
                resolved_direction = resume_checkpoint.resolved_direction
            if next_stage == "generator":
                planner_plan = resume_checkpoint.planner_plan
                planner_diagnostics = resume_checkpoint.planner_diagnostics
                spec = resume_checkpoint.spec
                finalization_input = resume_checkpoint.finalization_input

        if resume_checkpoint is None or next_stage == "selector":
            if resume_checkpoint is None:
                if selected_concept_seed is not None:
                    (
                        search,
                        selector_selection,
                        resolution_input,
                        resolution_result,
                        resolved_direction,
                        effective_selection,
                    ) = self._build_selected_concept_planning(
                        context,
                        selected_concept_seed,
                        concept_candidates,
                    )
                    active_context = context
                    self._save_checkpoint(
                        binding=binding,
                        request=request,
                        request_metadata=request_metadata_mapping,
                        field_authorization_policy=field_authorization_policy,
                        next_stage="planner",
                        search=search,
                        selector=effective_selection,
                        selector_selection=selector_selection,
                        resolution_input=resolution_input,
                        resolution_result=resolution_result,
                        resolved_direction=resolved_direction,
                        planning_model_invocations=tuple(stage_audits),
                    )
                else:
                    search = invoke_stage(
                        "concept_search",
                        "concept_search",
                        lambda route: run_concept_search_with_bounded_resample(
                            context,
                            timeout_model("concept_search", route.search_model),
                            recent_batches=recent_batches,
                            initial_timeout_seconds=search_timeout(route),
                            reasoning_mode=self._reasoning_mode,
                            output_token_budget=route.decision(
                                "concept_search"
                            ).output_token_budget,
                        ),
                    )
                    append_stage_audit(
                        "concept_search", search.diagnostics.model_invocation
                    )
                    if search.raw_resolved_intent is not None and self._factions is not None:
                        semantic_intent_resolution = validate_semantic_intent(
                            search.raw_resolved_intent,
                            self._factions,
                        )
                    active_context = self._context_with_semantic_resolution(
                        request,
                        context,
                        semantic_intent_resolution,
                    )
                    self._save_checkpoint(
                        binding=binding,
                        request=request,
                        request_metadata=request_metadata_mapping,
                        field_authorization_policy=field_authorization_policy,
                        next_stage="selector",
                        search=search,
                        semantic_intent_resolution=semantic_intent_resolution,
                        planning_model_invocations=tuple(stage_audits),
                    )
            if not (resume_checkpoint is None and selected_concept_seed is not None):
                assert search is not None
                selector_selection = invoke_stage(
                    "concept_selector",
                    "selector",
                    lambda route: run_concept_selector_v2(
                        active_context,
                        search.seeds,
                        timeout_model("concept_selector", route.search_model),
                        recent_batches=recent_batches,
                        reasoning_mode=self._reasoning_mode,
                        output_token_budget=route.decision(
                            "concept_selector"
                        ).output_token_budget,
                    ),
                )
                append_stage_audit(
                    "concept_selector", selector_selection.diagnostics.model_invocation
                )
                (
                    resolution_input,
                    resolution_result,
                    resolved_direction,
                    effective_selection,
                ) = self._resolve_planning_direction(search, selector_selection)
                self._save_checkpoint(
                    binding=binding,
                    request=request,
                    request_metadata=request_metadata_mapping,
                    field_authorization_policy=field_authorization_policy,
                    next_stage="planner",
                    search=search,
                    semantic_intent_resolution=semantic_intent_resolution,
                    selector=effective_selection,
                    selector_selection=selector_selection,
                    resolution_input=resolution_input,
                    resolution_result=resolution_result,
                    resolved_direction=resolved_direction,
                    planning_model_invocations=tuple(stage_audits),
                )

        assert search is not None
        assert effective_selection is not None
        assert selector_selection is not None
        assert resolution_input is not None
        assert resolution_result is not None
        assert resolved_direction is not None

        if next_stage != "generator":
            planner_result = invoke_stage(
                "planner",
                "planner",
                lambda route: plan_resolved_character_direction(
                    resolution_result,
                    resolution_input.candidate_set,
                    active_context.plan_v2,
                    active_context,
                    timeout_model("planner", route.model),
                    reasoning_mode=self._reasoning_mode,
                    output_token_budget=route.decision(
                        "planner"
                    ).output_token_budget,
                ),
            )
            planner_plan = planner_result.plan
            planner_diagnostics = planner_result.diagnostics
            append_stage_audit(
                "planner", planner_diagnostics.model_invocation
            )
            naming_design = planner_plan.naming_design
            if naming_design is None:
                raise RuntimeError("validated Planner result is missing Naming Design v1")
            policy_projection = field_authorization_policy.to_dict()
            policy_projection["field_states"] = {
                field_value.value: authorization.state.value
                for field_value, authorization in field_authorization_policy.field_authorizations.items()
            }
            policy_projection.update(
                {
                    "FIELD_AUTHORIZATION_COMPLETE": "YES",
                    "FIELD_AUTHORIZATION_DISJOINT": "YES",
                    "FIELD_EVIDENCE_BINDING_CONSISTENT": "YES",
                }
            )
            evidence_items = (*spec_inputs.evidence, *canonical_evidence)
            evidence_source_ids = tuple(item.source_id for item in evidence_items)
            evidence_supported_fields = tuple(
                field_value.value
                for item in evidence_items
                for field_value in item.field_values
            )
            spec = freeze_resolved_character_generation_spec(
                request,
                active_context,
                resolution_result,
                planner_result,
                selected_seed=effective_selection.selected_seed,
                field_authorization=policy_projection,
                canon_exact_values=spec_inputs.canon_locks,
                evidence_snapshot_id=active_context.snapshot_id,
                authorized_evidence_source_ids=evidence_source_ids,
                evidence_supported_fields=evidence_supported_fields,
                required_generation_fields=spec_inputs.required_generation_fields,
            )
            finalization_input = build_character_finalization_input(
                spec,
                evidence=(*spec_inputs.evidence, *canonical_evidence),
                reference_context=spec_inputs.reference_context,
            )
            self._save_checkpoint(
                binding=binding,
                request=request,
                request_metadata=request_metadata_mapping,
                field_authorization_policy=field_authorization_policy,
                next_stage="generator",
                search=search,
                semantic_intent_resolution=semantic_intent_resolution,
                selector=effective_selection,
                selector_selection=selector_selection,
                resolution_input=resolution_input,
                resolution_result=resolution_result,
                resolved_direction=resolved_direction,
                planner_plan=planner_plan,
                planner_diagnostics=planner_diagnostics,
                spec=spec,
                finalization_input=finalization_input,
                planning_model_invocations=tuple(stage_audits),
            )
        else:
            naming_design = planner_plan.naming_design
            if naming_design is None:
                raise RuntimeError("validated Planner result is missing Naming Design v1")

        assert planner_plan is not None
        assert planner_diagnostics is not None
        assert spec is not None
        assert finalization_input is not None

        # INVARIANT: the generator receives exactly the authoritative B1B value;
        # it does not receive the request, context, Planner, or retrieval tools.
        parent_invocation = current_invocation_context()
        generator_deadline_state: dict[str, Any] = {
            "deadline_seconds": None,
            "duration_ms": None,
        }

        def run_generator(route: _WorkflowRoute) -> CharacterGenerationV2Result:
            generator = self._generator_for(route)
            if parent_invocation is None:
                return generator.generate(finalization_input)
            parent_remaining_seconds = parent_invocation.deadline.remaining_seconds()
            if parent_remaining_seconds <= 0:
                raise ModelDeadlineExceededError(
                    "The parent generation operation expired before Generator started."
                )
            deadline_seconds = min(
                _V2_GENERATOR_OPERATION_DEADLINE_SECONDS,
                parent_remaining_seconds,
            )
            generator_deadline_state["deadline_seconds"] = deadline_seconds
            generator_deadline = OperationDeadline(deadline_seconds)
            with invocation_context(
                deadline=generator_deadline,
                cancellation=parent_invocation.cancellation,
                policy=replace(
                    parent_invocation.policy,
                    operation_deadline_seconds=deadline_seconds,
                ),
            ):
                # One context covers initial generation and B1C's allowed
                # structural recovery, while retaining the caller's cancellation
                # token and transport attempt policy.
                result = generator.generate(finalization_input)
            generator_deadline_state["duration_ms"] = generator_deadline.elapsed_ms()
            if generator_deadline.expired():
                deadline_error = ModelDeadlineExceededError(
                    "The V2 Generator operation exceeded its deadline."
                )
                deadline_error.model_invocations = result.audit.model_invocations
                raise deadline_error
            return result

        generated = invoke_stage(
            "generator",
            "generator",
            run_generator,
            probe_generator_failure=True,
        )
        assert isinstance(generated, CharacterGenerationV2Result)
        if generated.audit.model_invocations:
            final_metadata = stage_metadata(
                "generator", route_role, failover_trigger, failover_count
            )
            annotated_invocations = tuple(
                apply_route_metadata(item, final_metadata)
                for item in generated.audit.model_invocations
            )
            if annotated_invocations != generated.audit.model_invocations:
                generated = replace(
                    generated,
                    audit=replace(
                        generated.audit,
                        model_invocations=annotated_invocations,
                    ),
                )

        if (
            self._checkpoint_store is not None
            and generated.status is CharacterGenerationV2Status.COMPLETED
        ):
            self._checkpoint_store.delete(request.request_id)

        planning_invocations = tuple(stage_audits)
        audit = CharacterGenerationV2WorkflowAudit(
            route_identity=CHARACTER_GENERATION_V2_ROUTE,
            generator_identity=CharacterGenerationV2Generator.__name__,
            request_id=request.request_id,
            planning_context_snapshot_id=active_context.snapshot_id,
            selected_concept_id=effective_selection.selected_seed.concept_id,
            resolution_id=resolution_result.resolution_id,
            planner_request_id=planner_plan.request_id,
            spec_id=spec.spec_id,
            spec_digest=spec.spec_digest,
            field_authorization_policy=field_authorization_policy,
            planner_diagnostics=planner_diagnostics,
            planning_model_invocations=planning_invocations,
            generator_operation_deadline_seconds=generator_deadline_state[
                "deadline_seconds"
            ],
            generator_operation_duration_ms=generator_deadline_state["duration_ms"],
            resumed_from_stage=resumed_from_stage,
            failover_trigger=failover_trigger,
            failover_count=failover_count,
            original_provider=primary_route.provider,
            original_model=primary_route.model_name,
            fallback_provider=(
                fallback_route.provider if fallback_route is not None else None
            ),
            fallback_model=(
                fallback_route.model_name if fallback_route is not None else None
            ),
        )
        return CharacterGenerationV2WorkflowResult(
            generator_result=generated,
            audit=audit,
            call_accounting=CharacterGenerationCallAccounting(
                concept_search=search.diagnostics.logical_invocation_count,
                selector=selector_selection.diagnostics.logical_invocation_count,
                planner=planner_diagnostics.logical_invocation_count,
                generation=generated.audit.initial_call_count,
                structural_recovery=generated.audit.recovery_call_count,
            ),
            evaluation_design_plan=active_context.plan_v1,
            naming_design=naming_design,
            concept_candidates=search.seeds,
            concept_selection=effective_selection.selection,
            # Preserve the evidence that actually crossed B1B. The Application
            # forwards this immutable tuple to CanonChecker; it does not rebuild
            # provenance from model output or the earlier caller request.
            bounded_canon_evidence=finalization_input.evidence,
            semantic_intent_resolution=(
                semantic_intent_resolution or initial_semantic_resolution
            ),
        )


__all__ = [
    "CharacterGenerationCallAccounting",
    "CharacterGenerationV2SpecInputs",
    "CharacterGenerationV2Workflow",
    "CharacterGenerationV2WorkflowAudit",
    "CharacterGenerationV2WorkflowResult",
    "build_character_generation_v2_spec_inputs",
]
