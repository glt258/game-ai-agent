from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, replace
from enum import Enum
from uuid import uuid4

import yaml

from agents.canon_checker import CanonChecker
from agents.character_generation import (
    CharacterAuthoringToolbox,
    CharacterDesignRequest,
)
from agents.character_generation_timeouts import (
    GenerationTimeoutPolicy,
    default_generation_timeout_policy,
)
from agents.character_generation_v2_checkpoints import (
    CharacterGenerationCheckpoint,
    CharacterGenerationCheckpointStore,
)
from agents.character_generation_v2_workflow import (
    CharacterGenerationCallAccounting,
    CharacterGenerationV2SpecInputs,
    CharacterGenerationV2Workflow,
    CharacterGenerationV2WorkflowAudit,
    build_character_generation_v2_spec_inputs,
)
from agents.character_repair import (
    CharacterAuthoringResult,
    CharacterAuthoringWorkflow,
    CharacterRepairAgent,
    DeterministicCharacterRepairModel,
)
from agents.errors import (
    CharacterGenerationCheckpointError,
    ModelConfigurationError,
    ProviderFailoverConfirmationRequiredError,
)
from agents.evaluation.context import EvaluationSubject
from agents.evaluation.models import EvaluationResult
from agents.evaluation.runner import EvaluationRunner
from agents.evaluation.validators import (
    IdentityCoherenceValidator,
    PersonalityGameplayAlignmentValidator,
    RepresentationCompletenessValidator,
    RequestAlignmentValidator,
)
from agents.model_factory import (
    LiveLLMSettings,
    character_model_from_environment,
)
from agents.model_protocol import AgentModel
from agents.models import AgentPrompt, ModelInvocationAudit, ModelTurn
from agents.provider_failover import (
    FailoverConfirmationStore,
    PendingCharacterFailover,
    ProviderCooldownRegistry,
    trigger_label,
)
from agents.provider_profiles import ProviderRoute
from agents.reliability import (
    OperationDeadline,
    current_invocation_context,
    current_live_execution_progress,
    default_invocation_context,
    generation_diagnostic_scope,
    generation_phase,
    invocation_context,
)
from along_street_resources import data_resource
from character_intelligence.character_draft import CharacterDraft
from character_intelligence.context import (
    CharacterPlanningContextV2,
    assemble_character_planning_context_v2,
)
from character_intelligence.draft_proposal_v1 import (
    CHARACTER_DRAFT_PROPOSAL_V1,
    CharacterDraftProposalV1,
)
from character_intelligence.field_authorization import (
    CharacterGenerationField,
    FieldAuthorizationPolicy,
    FieldAuthorizationState,
)
from character_intelligence.field_authorization_canon_adapter import (
    CanonFieldEvidenceAudit,
    adapt_request_scoped_canon_field_evidence,
    build_request_scoped_canon_source_snapshot,
)
from character_intelligence.field_authorization_resolver import (
    CharacterFieldAuthorizationRequest,
    resolve_character_field_authorization,
)
from character_intelligence.generator_v2 import (
    CharacterGenerationV2FailureReason,
    CharacterGenerationV2Result,
    CharacterGenerationV2Status,
)
from character_intelligence.intent import (
    CharacterDesignIntent,
    SemanticIntentResolution,
    parse_character_design_intent,
    parse_explicit_gender_requirement,
)
from character_intelligence.naming_design import CharacterNamingDesignV1
from character_intelligence.planner import CharacterDesignPlan
from character_intelligence.planner.character_concept_v2 import (
    CharacterConceptSeedV2,
    CharacterConceptSelectionV2,
)
from character_intelligence.planner.character_generation_spec import (
    CHARACTER_GENERATION_V2_ROUTE,
)
from character_intelligence.planner.naming_proposal_v2 import NAMING_PROPOSAL_V2_VERSION
from character_intelligence.taste_guard import (
    UrbanTasteGuardValidator,
    evaluate_character_draft_taste,
)
from character_intelligence.world_ability_canon import project_world_ability_canon
from combat_semantics import CombatRoleProfile
from knowledge.resolver import KnowledgeResolver
from reference_corpus.errors import ReferenceCorpusError
from reference_corpus.repository import CharacterReferenceRepository
from story import load_story_repository

from ..errors import (
    WebApplicationError,
    attach_failure_diagnostic,
    map_generation_exception,
)
from ..schemas.character_proposals import CharacterEditSuggestionJobRequestDTO
from ..schemas.characters import CharacterGenerationRequestDTO
from .live_jobs import LiveJobRegistry, LiveJobSnapshot, current_live_job_id
from .llm_provider_settings import (
    LLMProviderSettingsError,
    ResolvedLiveProviderConfiguration,
)


class CharacterGenerationRoute(str, Enum):
    """The only supported production character-generation route."""

    CHARACTER_GENERATION_V2 = CHARACTER_GENERATION_V2_ROUTE


DEFAULT_NEW_DESIGN_FIELDS = (
    CharacterGenerationField.OCCUPATION,
    CharacterGenerationField.SOCIAL_ROLE,
    CharacterGenerationField.PERSONALITY,
    CharacterGenerationField.DESIGN_PITCH,
    CharacterGenerationField.BACKGROUND,
    CharacterGenerationField.STORY_HOOK,
    CharacterGenerationField.ABILITY_CONCEPT,
    CharacterGenerationField.KNOWLEDGE_SCOPE,
    CharacterGenerationField.WEAPON_DESIGN,
)


class _UnconfiguredLiveProviderModel:
    """Live placeholder that refuses to generate instead of falling back offline.

    WHY: in live mode a missing credential must not stop the Studio from
    starting — the provider settings page lives in this same app, so aborting
    assembly would leave the user with no way to fix the configuration. Falling
    back to ``OfflineCharacterGenerationV2Model`` is equally unacceptable: the
    generation would look successful while nothing was ever sent to a provider.
    The failure is therefore deferred to the real model call, where it surfaces as
    a configuration error (503) with no generated content.
    """

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def generate(self, prompt: AgentPrompt) -> ModelTurn:
        raise ModelConfigurationError(
            "Live Provider 配置不可用，已拒绝生成而不是回退到离线演示模型。"
            f"原始原因：{self._reason}"
        )


class OfflineCharacterGenerationV2Model:
    """Deterministic provider fixture that exercises each production V2 stage."""

    _CONCEPTS = (
        {
            "concept_id": "concept_1",
            "one_line_identity": "A careful route steward who keeps a strained team moving.",
            "dramatic_axis": "Choose between personal certainty and shared trust.",
            "character_contradiction": "Seeks control while fearing dependence.",
            "player_hook": "Help a guarded ally decide when to trust the team.",
            "relationship_axis": "Build trust through shared responsibility.",
            "gameplay_fantasy": "Protect allies during a short response window.",
            "bias_rule": "Gear she has laid out for a handoff stays in place until the next person takes it.",
            "visual_anchor": "An asymmetrical field coat with a clear signal motif.",
            "differentiation_basis": ["A protection role shaped by coordination, not command."],
            "major_risk": "The support role could read as a generic coordinator.",
        },
        {
            "concept_id": "concept_2",
            "one_line_identity": "A mobile responder who turns setbacks into team openings.",
            "dramatic_axis": "Choose whether a public failure becomes a shared lesson.",
            "character_contradiction": "Acts quickly but hesitates to accept help.",
            "player_hook": "Coordinate a rescue whose success depends on delegation.",
            "relationship_axis": "Let another person carry part of the risk.",
            "gameplay_fantasy": "Redirect pressure and create a safe handoff.",
            "bias_rule": "A route he has already walked once stays easier for the team to follow.",
            "visual_anchor": "A compact silhouette with a bright crossing-line motif.",
            "differentiation_basis": ["A response loop centered on safe handoffs."],
            "major_risk": "The rescue theme could overtake the character's own motive.",
        },
        {
            "concept_id": "concept_3",
            "one_line_identity": "A quiet investigator who makes hidden choices visible.",
            "dramatic_axis": "Choose between preserving a secret and naming its cost.",
            "character_contradiction": "Values transparency but avoids personal disclosure.",
            "player_hook": "Uncover why a useful record was deliberately left incomplete.",
            "relationship_axis": "Trade guarded observation for honest disclosure.",
            "gameplay_fantasy": "Expose a threat and open a precise counter window.",
            "bias_rule": "A record she has personally read once keeps surfacing one hidden inconsistency.",
            "visual_anchor": "Layered sleeves and a narrow lens-shaped accessory.",
            "differentiation_basis": ["Information is expressed through timing and exposure."],
            "major_risk": "The investigator premise could become exposition-heavy.",
        },
    )

    _NAME_CANDIDATES = (
        {
            "name": "Qavren",
            "identity_kind": "PERSONAL_NAME",
            "identity_rationale": "这是独立人名形式，能识别她本人而不依赖任何岗位。",
            "form": "原创幻想式",
            "tradeoffs": "陌生语感需要剧情帮助记忆。",
        },
        {
            "name": "Iscalen",
            "identity_kind": "PERSONAL_NAME",
            "identity_rationale": "这是人物自己的名字；即使离开当前工作也仍然称呼她。",
            "form": "跨文化幻想式",
            "tradeoffs": "比短代号更长。",
        },
        {
            "name": "Nymora",
            "identity_kind": "PERSONAL_NAME",
            "identity_rationale": "这是个人身份名，不是在陈述她承担的职责。",
            "form": "简洁幻想式",
            "tradeoffs": "意象较抽象。",
        },
    )

    _NEW_DESIGN_VALUES = {
        "occupation": "field coordinator",
        "social_role": "supports safe movement through the city",
        "design_pitch": "A measured responder who creates room for others to act.",
        "personality": ["measured", "observant", "reluctant to delegate"],
        "background": "She learned to plan routes after a rescue failed for lack of coordination.",
        "story_hook": "A new emergency forces her to trust a teammate with the final decision.",
        "ability_concept": "Redirects pressure to create a brief team handoff window.",
        "knowledge_scope": "Local routes and the limits of her own field experience.",
        "weapon_design": {
            "name": "待审核的签名武器",
            "form": "仅用于离线流程验证的合成武器形态。",
            "category": "原创战斗媒介",
            "operation": "通过清晰、可读的动作使用该媒介。",
            "combat_expression": "呈现符合人物定位的具体攻击或支援动作，不包含数值。",
            "special_properties": "不新增未经确认的世界规则或能力机制。",
            "character_connection": "仅为合成数据，供离线流程测试。",
            "limitations": "不提供无限能力、固定数值或额外战斗规则。",
            "design_status": "UNREVIEWED",
        },
    }

    def generate(self, prompt: AgentPrompt) -> ModelTurn:
        if prompt.response_format == "character_concept_search":
            output: object = {"concepts": [dict(item) for item in self._CONCEPTS]}
        elif prompt.response_format == "character_concept_selection":
            output = {
                "selected_concept_id": "concept_2",
                "selection_reasons": [
                    "It offers a clear team handoff and a distinct pressure response."
                ],
                "preserve_elements": ["dramatic_axis", "player_hook"],
            }
        elif prompt.response_format == "character_planner_proposal":
            output = {
                "character_core": {
                    "core_desire": "Protect people without deciding everything for them.",
                    "core_fear": "A delayed choice will leave someone unsupported.",
                },
                "gameplay_identity": {
                    "gameplay_fantasy": "Redirect pressure and make a safe team handoff.",
                    "mechanic_identity_direction": "A short response window rewards deliberate timing.",
                },
                "character_naming": {
                    "proposal_version": NAMING_PROPOSAL_V2_VERSION,
                    "candidates": [dict(item) for item in self._NAME_CANDIDATES],
                    "selected_candidate_index": 1,
                    "selection_rationale": "The compact sound fits the restrained character direction.",
                    "rejected_candidates": [],
                },
            }
        elif prompt.response_format == CHARACTER_DRAFT_PROPOSAL_V1:
            draft = self._draft_output(prompt)
            output = {
                "proposal_version": CHARACTER_DRAFT_PROPOSAL_V1,
                "name": draft["name"],
                "legal_age_status": draft["legal_age_status"],
                "relationship_ideas": [
                    "A teammate must decide when to carry part of another person's risk."
                ],
                "visual_direction": "A compact silhouette with a bright crossing-line motif.",
            }
            output.update(
                {
                    field_name: draft[field_name]
                    for field_name in (
                        "occupation",
                        "social_role",
                        "design_pitch",
                        "personality",
                        "background",
                        "story_hook",
                        "ability_concept",
                        "knowledge_scope",
                    )
                    if draft[field_name]
                }
            )
        elif prompt.response_format in {"character_draft", "character_draft_recovery"}:
            output = self._draft_output(prompt)
        else:
            raise ValueError(
                f"offline V2 model does not support response format {prompt.response_format!r}"
            )
        audit = ModelInvocationAudit(
            session_id=prompt.session_id,
            turn_number=prompt.turn_number,
            provider="offline",
            model="deterministic-character-generation-v2",
            outcome="success",
            latency_ms=0.0,
            retry_count=0,
            response_contract=prompt.response_format,
            purpose=prompt.invocation_purpose,
        )
        return ModelTurn(structured_output=output, invocation=audit)

    def _draft_output(self, prompt: AgentPrompt) -> Mapping[str, object]:
        payload = prompt.authoring_payload
        if not isinstance(payload, Mapping):
            raise ValueError("V2 offline prompt is missing its bounded payload")
        model_input = payload.get("finalization_input", payload)
        if not isinstance(model_input, Mapping):
            raise ValueError("V2 offline finalization input is invalid")
        spec = model_input.get("spec")
        if not isinstance(spec, Mapping):
            raise ValueError("V2 offline finalization input has no frozen spec")
        naming = spec.get("naming_design")
        if not isinstance(naming, Mapping) or not isinstance(naming.get("selected_name"), str):
            raise ValueError("V2 offline spec has no frozen name")
        requested_affiliation_id = spec.get("requested_affiliation_id")
        if requested_affiliation_id is not None and not isinstance(
            requested_affiliation_id, str
        ):
            raise ValueError("V2 offline spec has an invalid requested affiliation")
        policy = spec.get("field_authorization_policy")
        if not isinstance(policy, Mapping) or not isinstance(policy.get("field_authorizations"), Mapping):
            raise ValueError("V2 offline spec has no field authorization matrix")

        draft_id_suffix = re.sub(r"[^A-Za-z0-9_.-]", "_", prompt.session_id)
        draft: dict[str, object] = {
            "draft_id": f"draft_{draft_id_suffix}",
            "status": "draft",
            "name": naming["selected_name"],
            "canonical_character_id": None,
            "legal_age_status": "unknown",
            "gender": self._gender_value(spec.get("gender_requirement")),
            "faction_id": requested_affiliation_id,
            "occupation": "",
            "social_role": "",
            "combat_role_profile": spec.get("combat_semantics")
            or {"primary_role": None, "secondary_roles": []},
            "design_pitch": "",
            "personality": [],
            "background": "",
            "story_hook": "",
            "relationships": [],
            "ability_concept": "",
            "knowledge_scope": "",
            "weapon_design": None,
            "canon_basis": [],
            "new_design_elements": [],
            "open_questions": [],
            "constraint_notes": [],
            "story_link": None,
            "proposed_new_content": [],
        }
        declarations: list[str] = []
        for field_value in CharacterGenerationField:
            entry = policy["field_authorizations"].get(field_value.value)
            if not isinstance(entry, Mapping):
                raise ValueError(f"V2 offline policy has no {field_value.value!r} entry")
            state = entry.get("state")
            if state == FieldAuthorizationState.NEW_DESIGN_AUTHORIZED.value:
                value = self._NEW_DESIGN_VALUES[field_value.value]
                draft[field_value.value] = value
                declarations.append(f"new_design:{field_value.value}:")
            elif state == FieldAuthorizationState.CANON_GROUNDED_ONLY.value:
                exact_values = entry.get("allowed_exact_values")
                if not isinstance(exact_values, (tuple, list)) or not exact_values:
                    raise ValueError(
                        f"V2 offline policy has no exact value for {field_value.value!r}"
                    )
                draft[field_value.value] = exact_values[0]
        draft["new_design_elements"] = declarations

        if prompt.response_format == "character_draft_recovery":
            missing_fields = payload.get("missing_fields")
            if not isinstance(missing_fields, (tuple, list)):
                raise ValueError("V2 offline recovery payload has no missing_fields list")
            return {field: draft[field] for field in missing_fields if field in draft}
        return draft

    @staticmethod
    def _gender_value(value: object) -> str | None:
        if not isinstance(value, Mapping):
            return None
        if value.get("remain_unspecified") is True:
            return None
        required = value.get("required_value")
        return required if isinstance(required, str) else None


@dataclass(frozen=True)
class CharacterGenerationApplicationResult:
    request: CharacterDesignRequest
    generator_result: CharacterGenerationV2Result
    authoring: CharacterAuthoringResult
    evaluation: EvaluationResult
    design_plan: CharacterDesignPlan
    route: CharacterGenerationRoute = CharacterGenerationRoute.CHARACTER_GENERATION_V2
    workflow_audit: CharacterGenerationV2WorkflowAudit | None = None
    call_accounting: CharacterGenerationCallAccounting | None = None
    canon_field_evidence_audit: tuple[CanonFieldEvidenceAudit, ...] = ()
    naming_design: CharacterNamingDesignV1 | None = None
    concept_candidates: tuple[CharacterConceptSeedV2, ...] = ()
    concept_selection: CharacterConceptSelectionV2 | None = None
    semantic_intent_resolution: SemanticIntentResolution | None = None

    @property
    def model_invocations(self) -> tuple[ModelInvocationAudit, ...]:
        planning = self.workflow_audit.planning_model_invocations if self.workflow_audit else ()
        generation = self.generator_result.audit.model_invocations
        repair = self.authoring.repair_result.model_audit
        return tuple((*planning, *generation, *repair))


@dataclass(frozen=True)
class CharacterGenerationProposalApplicationResult:
    """Generated Live proposal before formal draft validation or approval."""

    request: CharacterDesignRequest
    generator_result: CharacterGenerationV2Result
    proposal: CharacterDraftProposalV1
    design_plan: CharacterDesignPlan
    workflow_audit: CharacterGenerationV2WorkflowAudit
    call_accounting: CharacterGenerationCallAccounting
    naming_design: CharacterNamingDesignV1
    route: CharacterGenerationRoute = CharacterGenerationRoute.CHARACTER_GENERATION_V2
    taste_guard_report: Mapping[str, object] | None = None
    concept_candidates: tuple[CharacterConceptSeedV2, ...] = ()
    concept_selection: CharacterConceptSelectionV2 | None = None
    semantic_intent_resolution: SemanticIntentResolution | None = None
    concept_batch_id: str | None = None

    @property
    def model_invocations(self) -> tuple[ModelInvocationAudit, ...]:
        return tuple(
            (*self.workflow_audit.planning_model_invocations, *self.generator_result.audit.model_invocations)
        )


@dataclass(frozen=True)
class PreparedCharacterGenerationJob:
    """Provider route and work closure prepared without invoking the provider."""

    provider: str
    model: str
    work: Callable[[], object]
    request_id: str | None = None
    timeout_seconds: float | None = None


@dataclass(frozen=True)
class PreparedCharacterEditSuggestionJob:
    """Current provider route and one existing-character patch operation."""

    provider: str
    model: str
    work: Callable[[], object]


class _CompletedDraftSource:
    """Adapt only a completed shared draft to the existing authoring workflow."""

    def __init__(self, draft: CharacterDraft) -> None:
        self.draft = draft

    def generate(self, request: CharacterDesignRequest) -> "_CompletedDraftSource":
        del request
        return self


class CharacterGenerationApplication:
    """Application seam for the sole production V2 character workflow."""

    def __init__(
        self,
        *,
        repair_agent: CharacterRepairAgent | None = None,
        checker: CanonChecker | None = None,
        evaluation_runner: EvaluationRunner | None = None,
        model_factory: Callable[..., AgentModel] | None = None,
        generation_mode: str = "offline",
        environment: Mapping[str, str] | None = None,
        default_new_design_fields: tuple[CharacterGenerationField, ...] = DEFAULT_NEW_DESIGN_FIELDS,
        operation_deadline_seconds: float = 600.0,
        live_provider_resolver: Callable[[], ResolvedLiveProviderConfiguration] | None = None,
        reasoning_mode: str = "balanced",
        checkpoint_store: CharacterGenerationCheckpointStore | None = None,
        failover_confirmation_store: FailoverConfirmationStore | None = None,
        cooldown_registry: ProviderCooldownRegistry | None = None,
        generation_timeout: GenerationTimeoutPolicy | None = None,
        v2_workflow: CharacterGenerationV2Workflow,
    ) -> None:
        if generation_mode not in {"offline", "live"}:
            raise ValueError("generation_mode must be 'offline' or 'live'")
        self.generation_mode = generation_mode
        self.environment = dict(environment) if environment is not None else None
        self.model_factory = model_factory
        self.default_new_design_fields = tuple(default_new_design_fields)
        self.live_provider_resolver = live_provider_resolver
        self._live_configuration_pinned = False
        self.checker = checker or CanonChecker()
        self.evaluation_runner = evaluation_runner or EvaluationRunner()
        if not isinstance(v2_workflow, CharacterGenerationV2Workflow):
            raise TypeError("v2_workflow must be CharacterGenerationV2Workflow")
        if repair_agent is None:
            if generation_mode == "offline":
                repair_model: AgentModel = DeterministicCharacterRepairModel()
            else:
                repair_model = character_model_from_environment(
                    environment=self.environment,
                    mode_override="live",
                )
            repair_agent = CharacterRepairAgent(repair_model, checker=self.checker)
        self.repair_agent = repair_agent
        self.operation_deadline_seconds = operation_deadline_seconds
        self.reasoning_mode = reasoning_mode
        self.checkpoint_store = (
            checkpoint_store
            if checkpoint_store is not None
            else CharacterGenerationCheckpointStore()
        )
        self.failover_confirmation_store = (
            failover_confirmation_store
            if failover_confirmation_store is not None
            else FailoverConfirmationStore()
        )
        self.cooldown_registry = (
            cooldown_registry
            if cooldown_registry is not None
            else getattr(v2_workflow, "_cooldown_registry", None)
            or ProviderCooldownRegistry()
        )
        self.generation_timeout = (
            generation_timeout
            if generation_timeout is not None
            else getattr(
                v2_workflow,
                "_generation_timeout",
                default_generation_timeout_policy(),
            )
        )
        self.v2_workflow = v2_workflow
        self.recent_concept_batches: Callable[[str], tuple[tuple[str, ...], ...]] | None = None

    @staticmethod
    def _with_request_id(payload: CharacterGenerationRequestDTO) -> CharacterGenerationRequestDTO:
        """Allocate the business ID before pinning a provider or persisting recovery data."""
        if payload.request_id:
            return payload
        return payload.model_copy(update={"request_id": f"web_request_{uuid4().hex}"})

    @staticmethod
    def to_domain_request(payload: CharacterGenerationRequestDTO) -> CharacterDesignRequest:
        request_id = CharacterGenerationApplication._with_request_id(payload).request_id
        return CharacterDesignRequest(
            brief=payload.brief,
            hard_constraints=tuple(payload.hard_constraints),
            soft_preferences=tuple(payload.soft_preferences),
            forbidden_elements=tuple(payload.forbidden_elements),
            desired_connections=tuple(payload.desired_connections),
            request_id=request_id,
            combat_role_profile=(
                CombatRoleProfile(
                    primary_role=payload.combat_role_profile.primary_role,
                    secondary_roles=tuple(payload.combat_role_profile.secondary_roles),
                )
                if payload.combat_role_profile is not None
                else None
            ),
        )

    def generate(
        self,
        payload: CharacterGenerationRequestDTO,
        *,
        route: CharacterGenerationRoute = CharacterGenerationRoute.CHARACTER_GENERATION_V2,
        field_authorization_request: CharacterFieldAuthorizationRequest | None = None,
        resume_checkpoint: CharacterGenerationCheckpoint | None = None,
        force_fallback: bool = False,
        resume_on_fallback: bool = False,
        authorized_fallback_trigger: str | None = None,
        extra_resumed_invocations: Sequence[ModelInvocationAudit] = (),
    ) -> CharacterGenerationApplicationResult | CharacterGenerationProposalApplicationResult:
        payload = self._with_request_id(payload)
        job_id = current_live_job_id()
        with generation_diagnostic_scope(), ExitStack() as execution:
            try:
                if route is not CharacterGenerationRoute.CHARACTER_GENERATION_V2:
                    raise ValueError("only Character Generation V2 is available in production")
                if (
                    self.generation_mode == "live"
                    and self.live_provider_resolver is not None
                    and not self._live_configuration_pinned
                ):
                    pinned_service, _ = self._resolve_live_job_service(
                        invalid_message=(
                            "The backend live provider configuration is invalid for this request."
                        )
                    )
                    return pinned_service.generate(
                        payload,
                        route=route,
                        field_authorization_request=field_authorization_request,
                        resume_checkpoint=resume_checkpoint,
                        force_fallback=force_fallback,
                        resume_on_fallback=resume_on_fallback,
                        authorized_fallback_trigger=authorized_fallback_trigger,
                        extra_resumed_invocations=extra_resumed_invocations,
                    )
                with generation_phase("request_validation"):
                    request = self.to_domain_request(payload)
                with default_invocation_context(
                    budget_seconds=(
                        self.generation_timeout.total_seconds
                        or self.operation_deadline_seconds
                    ),
                ) if self.generation_mode == "live" else nullcontext():
                    self._bind_recovery(
                        execution, request.request_id, job_id, resume_checkpoint, force_fallback
                    )
                    with generation_phase("v2_generation"):
                        return self._generate_v2(
                            request,
                            field_authorization_request,
                            payload,
                            resume_checkpoint=resume_checkpoint,
                            force_fallback=force_fallback,
                            resume_on_fallback=resume_on_fallback,
                            authorized_fallback_trigger=authorized_fallback_trigger,
                            extra_resumed_invocations=extra_resumed_invocations,
                        )
            except ProviderFailoverConfirmationRequiredError as error:
                pending = self._record_pending_failover(
                    payload,
                    error,
                    request_id=request.request_id,
                    source_job_id=job_id,
                )
                mapped = map_generation_exception(error)
                if pending is not None:
                    mapped.details["pending_failover_request_id"] = pending.request_id
                attach_failure_diagnostic(mapped, error)
                raise mapped from None
            except CharacterGenerationCheckpointError as error:
                mapped = WebApplicationError(
                    "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE",
                    f"{error.message}（{error.reason_code}）",
                    status_code=409,
                    stage="checkpoint_recovery",
                    retryable=False,
                    details={"reason_code": error.reason_code},
                )
                attach_failure_diagnostic(mapped, error)
                raise mapped from None
            except WebApplicationError as error:
                attach_failure_diagnostic(error, error)
                raise
            except Exception as error:
                raise map_generation_exception(error) from error

    def _bind_recovery(
        self,
        execution: ExitStack,
        request_id: str,
        job_id: str | None,
        checkpoint: CharacterGenerationCheckpoint | None,
        force_fallback: bool,
    ) -> None:
        # Always take the checkpoint lock before the confirmation lock. The lock
        # covers only ownership transfer. The writer scope lasts through error mapping.
        with self.checkpoint_store.writer_guard(request_id):
            if force_fallback and job_id is not None and not self.failover_confirmation_store.start_without_checkpoint(
                request_id, job_id
            ):
                raise WebApplicationError(
                    "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
                    "本次切换已过期或已被新请求替换，未调用备用模型。",
                    status_code=409, stage="failover_confirmation", retryable=False,
                )
            execution.enter_context(self.checkpoint_store.execution(request_id, job_id, checkpoint))
            self.failover_confirmation_store.delete(request_id)

    def _record_pending_failover(
        self,
        payload: CharacterGenerationRequestDTO,
        error: ProviderFailoverConfirmationRequiredError,
        *,
        request_id: str,
        source_job_id: str | None,
    ) -> PendingCharacterFailover | None:
        fallback_route = getattr(self.v2_workflow, "_fallback_route", None)
        pending = PendingCharacterFailover(
            request_id=request_id,
            source_job_id=source_job_id,
            failed_stage=error.failed_stage,
            trigger=error.trigger,
            request_metadata=payload.model_dump(mode="python"),
            primary_provider=error.primary_provider,
            primary_model=error.primary_model,
            fallback_provider=(
                error.fallback_provider
                or (fallback_route.provider if fallback_route is not None else None)
            ),
            fallback_model=(
                error.fallback_model
                or (fallback_route.model_name if fallback_route is not None else None)
            ),
            fallback_config_fingerprint=(
                fallback_route.fingerprint if fallback_route is not None else None
            ),
            primary_failure_code=error.primary_failure_code,
            primary_summary=trigger_label(error.trigger),
            checkpoint_stage=error.checkpoint_stage,
            primary_invocations=tuple(error.primary_invocations),
        )
        with self.checkpoint_store.writer_guard(request_id) as current:
            if not current:
                return None
            return self.failover_confirmation_store.put(pending)

    def _generate_v2(
        self,
        request: CharacterDesignRequest,
        field_authorization_request: CharacterFieldAuthorizationRequest | None,
        payload: CharacterGenerationRequestDTO,
        *,
        resume_checkpoint: CharacterGenerationCheckpoint | None = None,
        force_fallback: bool = False,
        resume_on_fallback: bool = False,
        authorized_fallback_trigger: str | None = None,
        extra_resumed_invocations: Sequence[ModelInvocationAudit] = (),
    ) -> CharacterGenerationApplicationResult | CharacterGenerationProposalApplicationResult:
        if self.v2_workflow is None:
            raise ValueError("the explicit V2 route is not configured")

        authorization_request = (
            field_authorization_request
            if field_authorization_request is not None
            else CharacterFieldAuthorizationRequest(
                new_design_fields=self.default_new_design_fields
            )
        )
        requested_source_ids = tuple(
            sorted(
                {
                    source_id
                    for source_ids in authorization_request.canon_source_ids.values()
                    for source_id in source_ids
                }
            )
        )
        project_canon_records: Mapping[str, object] = {}
        if requested_source_ids:
            resolver = getattr(getattr(self.checker, "context", None), "resolver", None)
            records = getattr(resolver, "characters", None)
            if not isinstance(records, Mapping):
                raise ValueError(
                    "request-scoped Canon authority requires the loaded Project Canon character registry"
                )
            project_canon_records = records

        canon_snapshot = build_request_scoped_canon_source_snapshot(
            project_canon_records,
            requested_source_ids,
        )
        canon_evidence = adapt_request_scoped_canon_field_evidence(
            canon_snapshot,
            authorization_request.canon_source_ids,
        )

        # Route selection and free-form request prose never grant field
        # authority; only the structured request plus adapter output reaches B1A.
        field_authorization_policy = resolve_character_field_authorization(
            authorization_request,
            canon_evidence=canon_evidence.authority_by_field,
        )
        selected_concept_seed = (
            CharacterConceptSeedV2.from_mapping(
                payload.selected_concept_seed.model_dump(mode="python")
            )
            if payload.selected_concept_seed is not None
            else None
        )
        concept_candidates = (
            tuple(
                CharacterConceptSeedV2.from_mapping(item.model_dump(mode="python"))
                for item in payload.concept_candidates
            )
            if payload.concept_candidates
            else None
        )
        # WHY: earlier batches used to be injected as an exclusion list. That
        # turned normal high-identity directions into "already used" territory and
        # pushed Concept Search into leftover trades. Only the three candidates of
        # the current batch are required to differ from each other; history stays
        # a persistence query, not a generation input.
        concept_batch_id = (
            resume_checkpoint.concept_batch_id
            if resume_checkpoint is not None
            else (
                payload.concept_batch_id
                if selected_concept_seed is not None
                else f"batch_{uuid4().hex}"
            )
        )
        workflow_result = self.v2_workflow.generate(
            request,
            field_authorization_policy=field_authorization_policy,
            bounded_canon_evidence=canon_evidence.bounded_generation_evidence,
            selected_concept_seed=selected_concept_seed,
            concept_candidates=concept_candidates,
            initial_resolved_intent=payload.resolved_intent,
            concept_batch_id=concept_batch_id,
            request_metadata=payload.model_dump(mode="python"),
            resume_checkpoint=resume_checkpoint,
            force_fallback=force_fallback,
            resume_on_fallback=resume_on_fallback,
            authorized_fallback_trigger=authorized_fallback_trigger,
            extra_resumed_invocations=extra_resumed_invocations,
        )
        generated = workflow_result.generator_result
        if generated.status is not CharacterGenerationV2Status.COMPLETED:
            failure = generated.failure_reason
            details: dict[str, object] = {
                "reason_code": failure.value if failure is not None else "unknown_failure",
                "failure_stage": "v2_generation",
            }
            if generated.audit.proposal_version is not None:
                details["response_contract"] = generated.audit.proposal_version
            if generated.audit.proposal_failure_code is not None:
                details.update(
                    {
                        "reason_code": generated.audit.proposal_failure_code,
                        "field_path": generated.audit.proposal_failure_path,
                    }
                )
            # Content-free shape of the rejected payload: it is what separates a
            # truncated answer from a prose-wrapped one on a later failure.
            if generated.audit.proposal_parse_shape is not None:
                details["parse_shape"] = generated.audit.proposal_parse_shape
            all_invocations = (
                *workflow_result.audit.planning_model_invocations,
                *generated.audit.model_invocations,
            )
            if failure is CharacterGenerationV2FailureReason.REASONING_BUDGET_EXHAUSTED:
                latest_generation = (
                    generated.audit.model_invocations[-1]
                    if generated.audit.model_invocations
                    else None
                )
                budget = (
                    latest_generation.effective_max_output_tokens
                    if latest_generation is not None
                    else None
                )
                usage = latest_generation.usage if latest_generation is not None else None
                details.update(
                    {
                        "reason_code": "REASONING_BUDGET_EXHAUSTED",
                        "failure_phase": "generator",
                        "output_token_budget": budget,
                        "finish_reason": "length",
                        "reasoning_tokens": (
                            usage.reasoning_tokens if usage is not None else None
                        ),
                        "visible_output_tokens": (
                            usage.visible_output_tokens if usage is not None else 0
                        ),
                    }
                )
                raise WebApplicationError(
                    "REASONING_BUDGET_EXHAUSTED",
                    "模型将本次输出预算全部用于内部推理，尚未生成可用正文。"
                    "建议切换支持推理控制的模型，或调整生成模式后重新执行。",
                    status_code=502,
                    stage="generator",
                    retryable=False,
                    details=details,
                    model_invocations=all_invocations,
                )
            if failure is CharacterGenerationV2FailureReason.OUTPUT_TOKEN_BUDGET_EXCEEDED:
                latest_generation = (
                    generated.audit.model_invocations[-1]
                    if generated.audit.model_invocations
                    else None
                )
                budget = (
                    latest_generation.effective_max_output_tokens
                    if latest_generation is not None
                    else None
                )
                details.update(
                    {
                        "reason_code": "OUTPUT_TOKEN_BUDGET_EXCEEDED",
                        "failure_phase": "generator",
                        "output_token_budget": budget,
                        "finish_reason": "length",
                    }
                )
                budget_text = (
                    f"当前配置的输出预算为 {budget} tokens"
                    if isinstance(budget, int) and budget > 0
                    else "当前阶段未配置额外输出预算上限"
                )
                raise WebApplicationError(
                    "OUTPUT_TOKEN_BUDGET_EXCEEDED",
                    f"模型在阶段「generator」达到输出上限（finish_reason=length）；"
                    f"{budget_text}。系统没有自动扩大预算或补写缺失内容。",
                    status_code=502,
                    stage="generator",
                    retryable=False,
                    details=details,
                    model_invocations=all_invocations,
                )
            raise WebApplicationError(
                "CHARACTER_GENERATION_V2_FAILED",
                "Character Generation V2 could not produce a valid draft proposal.",
                status_code=502,
                stage="generation",
                retryable=False,
                details=details,
                model_invocations=all_invocations,
            )
        if generated.proposal is not None:
            taste_report = evaluate_character_draft_taste(
                generated.proposal.to_dict()
            ).to_dict()
            return CharacterGenerationProposalApplicationResult(
                request=request,
                generator_result=generated,
                proposal=generated.proposal,
                design_plan=workflow_result.evaluation_design_plan,
                workflow_audit=workflow_result.audit,
                call_accounting=workflow_result.call_accounting,
                naming_design=workflow_result.naming_design,
                taste_guard_report=taste_report,
                concept_candidates=workflow_result.concept_candidates,
                concept_selection=workflow_result.concept_selection,
                semantic_intent_resolution=workflow_result.semantic_intent_resolution,
                # A new search always owns a fresh batch. Expanding a legacy
                # seed keeps its null ID so it can still find its old siblings.
                concept_batch_id=concept_batch_id,
            )
        if generated.draft is None:
            raise RuntimeError("completed V2 generation returned no draft or proposal")

        parent_invocation = current_invocation_context()
        repair_context = nullcontext()
        if self.generation_mode == "live" and parent_invocation is not None:
            # INVARIANT: the 180s V2 Generator child can outlive the enclosing
            # application deadline. Repair remains bounded by the existing
            # application operation budget, with caller cancellation and retry
            # caps preserved in a fresh phase context.
            repair_context = invocation_context(
                deadline=OperationDeadline(self.operation_deadline_seconds),
                cancellation=parent_invocation.cancellation,
                policy=replace(
                    parent_invocation.policy,
                    operation_deadline_seconds=self.operation_deadline_seconds,
                ),
            )
        with repair_context:
            authoring = CharacterAuthoringWorkflow(
                _CompletedDraftSource(generated.draft),
                self.repair_agent,
                checker=self.checker,
            ).run(
                request,
                field_authorization_policy=workflow_result.audit.field_authorization_policy,
                bounded_canon_evidence=workflow_result.bounded_canon_evidence,
                protected_fields=(
                    ("name", "gender")
                    if parse_explicit_gender_requirement("\n".join((request.brief, *request.hard_constraints)))
                    is not None
                    else ("name",)
                ),
            )
        evaluation = self._evaluate(
            EvaluationSubject(
                request=request,
                generation_result=None,
                authoring_result=authoring,
                draft=authoring.final_draft,
                design_plan=workflow_result.evaluation_design_plan,
                field_authorization_policy=workflow_result.audit.field_authorization_policy,
            ),
            request,
        )
        repair = authoring.repair_result
        # The shared workflow checks once; repair reuses that report on
        # pre-check failure and returns a distinct report only after rechecking.
        accounting = replace(
            workflow_result.call_accounting,
            canon_checks=1 + int(repair.final_check is not repair.initial_check),
            repair=int(repair.repair_attempted),
            evaluation=1,
        )
        return CharacterGenerationApplicationResult(
            request=request,
            generator_result=generated,
            authoring=authoring,
            evaluation=evaluation,
            design_plan=workflow_result.evaluation_design_plan,
            route=CharacterGenerationRoute.CHARACTER_GENERATION_V2,
            workflow_audit=workflow_result.audit,
            call_accounting=accounting,
            canon_field_evidence_audit=canon_evidence.audit,
            naming_design=workflow_result.naming_design,
            concept_candidates=workflow_result.concept_candidates,
            concept_selection=workflow_result.concept_selection,
        )

    def _evaluate(
        self,
        subject: EvaluationSubject,
        request: CharacterDesignRequest,
    ) -> EvaluationResult:
        progress = current_live_execution_progress()
        with generation_phase("evaluation"):
            if progress is not None:
                progress.mark_phase("EVALUATION")
            evaluation = self.evaluation_runner.run(
                subject,
                evaluation_id=f"evaluation:{request.request_id}",
            )
            if progress is not None:
                progress.mark_phase("EVALUATION", stage="EVALUATION_COMPLETED")
            return evaluation

    def submit_live_job(
        self,
        payload: CharacterGenerationRequestDTO,
        registry: LiveJobRegistry,
        *,
        job_id: str | None = None,
    ) -> LiveJobSnapshot:
        """Submit this same V2 workflow to the shared live registry."""

        prepared = self.prepare_live_job(payload)
        submit_options: dict[str, object] = {
            "kind": "character_generation",
            "provider": prepared.provider,
            "model": prepared.model,
            "work": prepared.work,
            "request_id": prepared.request_id,
        }
        if prepared.timeout_seconds is not None:
            submit_options["timeout_seconds"] = prepared.timeout_seconds
        if job_id is not None:
            submit_options["job_id"] = job_id
        return registry.submit(**submit_options)  # type: ignore[arg-type]

    def _resolve_live_job_service(
        self,
        *,
        invalid_message: str,
    ) -> tuple["CharacterGenerationApplication", LiveLLMSettings]:
        """Resolve one current model snapshot and build a fresh live service.

        Each job resolves the Studio-effective configuration exactly once and
        receives its own AgentModel/SDK client snapshot. A saved-config switch
        therefore affects the next job without mutating a running job.
        """

        resolved_configuration = None
        try:
            if self.live_provider_resolver is not None:
                resolved_configuration = self.live_provider_resolver()
                settings = LiveLLMSettings.from_environment(
                    self.environment,
                    runtime_route=resolved_configuration.route,
                    api_key_override=resolved_configuration.api_key,
                )
            else:
                settings = LiveLLMSettings.from_environment(self.environment)
            service = build_character_generation_v2_application(
                environment=self.environment,
                model_factory=self.model_factory,
                generation_mode="live",
                live_provider_route=settings.route,
                live_api_key=settings.api_key,
                live_provider_resolver=self.live_provider_resolver,
                reasoning_mode=(
                    getattr(resolved_configuration, "generation_mode", "balanced")
                    if resolved_configuration is not None
                    else "balanced"
                ),
                checkpoint_store=self.checkpoint_store,
                failover_confirmation_store=self.failover_confirmation_store,
                cooldown_registry=self.cooldown_registry,
                live_fallback_route=(
                    getattr(resolved_configuration, "fallback_route", None)
                    if resolved_configuration is not None
                    else None
                ),
                live_fallback_api_key=(
                    getattr(resolved_configuration, "fallback_api_key", None)
                    if resolved_configuration is not None
                    else None
                ),
                live_fallback_generation_mode=(
                    getattr(
                        resolved_configuration,
                        "fallback_generation_mode",
                        "balanced",
                    )
                    if resolved_configuration is not None
                    else "balanced"
                ),
                failover_mode=(
                    getattr(resolved_configuration, "failover_mode", "off")
                    if resolved_configuration is not None
                    else "off"
                ),
                failover_triggers=(
                    getattr(resolved_configuration, "failover_triggers", None)
                    if resolved_configuration is not None
                    else None
                ),
                generation_timeout=(
                    getattr(
                        resolved_configuration,
                        "generation_timeout",
                        default_generation_timeout_policy(),
                    )
                    if resolved_configuration is not None
                    else default_generation_timeout_policy()
                ),
            )
        except LLMProviderSettingsError as error:
            raise WebApplicationError(
                error.code,
                error.message,
                status_code=error.status_code,
                stage="routing",
                retryable=False,
            ) from error
        except ModelConfigurationError as error:
            raise WebApplicationError(
                "CHARACTER_LIVE_CONFIGURATION_INVALID",
                invalid_message,
                status_code=503,
                stage="routing",
                retryable=False,
            ) from error
        service.recent_concept_batches = self.recent_concept_batches
        service._live_configuration_pinned = True
        return service, settings

    def prepare_live_job(
        self,
        payload: CharacterGenerationRequestDTO,
    ) -> PreparedCharacterGenerationJob:
        """Resolve the current Live route and prepare the shared V2 work closure."""

        service, settings = self._resolve_live_job_service(
            invalid_message=(
                "The backend live provider configuration is invalid for this request."
            )
        )
        from ..mappers.character_generation import to_character_generation_response

        prepared_payload = self._with_request_id(payload)

        def work():
            with generation_phase("response_mapping"):
                result = service.generate(prepared_payload)
                return to_character_generation_response(prepared_payload, result)

        return PreparedCharacterGenerationJob(
            provider=settings.provider,
            model=settings.model,
            work=work,
            request_id=prepared_payload.request_id,
            timeout_seconds=service.generation_timeout.total_seconds,
        )

    def prepare_resume_live_job(
        self,
        checkpoint: CharacterGenerationCheckpoint,
    ) -> PreparedCharacterGenerationJob:
        """Prepare a resume job after synchronously validating checkpoint binding."""

        if not isinstance(checkpoint, CharacterGenerationCheckpoint):
            raise TypeError("checkpoint must be a CharacterGenerationCheckpoint")
        service, settings = self._resolve_live_job_service(
            invalid_message=(
                "The backend live provider configuration is invalid for this request."
            )
        )
        from ..mappers.character_generation import to_character_generation_response

        try:
            payload = CharacterGenerationRequestDTO.model_validate(
                dict(checkpoint.request_metadata)
            )
        except Exception as error:
            raise WebApplicationError(
                "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE",
                "阶段检查点中的请求记录无效，无法直接恢复历史生成阶段。",
                status_code=409,
                stage="checkpoint_recovery",
                retryable=False,
                details={"reason_code": "CHECKPOINT_REQUEST_INVALID"},
            ) from error
        if payload.request_id not in {None, checkpoint.request_id}:
            raise WebApplicationError(
                "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE",
                "当前请求标识与检查点不一致，无法直接恢复历史生成阶段。",
                status_code=409,
                stage="checkpoint_recovery",
                retryable=False,
                details={"reason_code": "CHECKPOINT_REQUEST_CHANGED"},
            )
        payload = payload.model_copy(
            update={
                "request_id": checkpoint.request_id,
                "concept_batch_id": checkpoint.concept_batch_id,
            }
        )
        resume_on_fallback = checkpoint.route_role == "FALLBACK"
        self._validate_resume_payload(
            service,
            checkpoint,
            payload,
            resume_on_fallback=resume_on_fallback,
        )

        def work():
            with generation_phase("response_mapping"):
                result = service.generate(
                    payload,
                    resume_checkpoint=checkpoint,
                    resume_on_fallback=resume_on_fallback,
                )
                return to_character_generation_response(payload, result)

        return PreparedCharacterGenerationJob(
            provider=checkpoint.fallback_provider if resume_on_fallback else settings.provider,
            model=checkpoint.fallback_model if resume_on_fallback else settings.model,
            work=work,
            request_id=checkpoint.request_id,
            timeout_seconds=service.generation_timeout.total_seconds,
        )

    def _validate_resume_payload(
        self,
        service: CharacterGenerationApplication,
        checkpoint: CharacterGenerationCheckpoint,
        payload: CharacterGenerationRequestDTO,
        *,
        resume_on_fallback: bool = False,
    ) -> None:
        # Rebuild the B1A policy exactly as _generate_v2 does and validate the
        # checkpoint before queueing any provider work.
        request = self.to_domain_request(payload)
        authorization_request = CharacterFieldAuthorizationRequest(
            new_design_fields=self.default_new_design_fields
        )
        requested_source_ids = tuple(
            sorted(
                {
                    source_id
                    for source_ids in authorization_request.canon_source_ids.values()
                    for source_id in source_ids
                }
            )
        )
        project_canon_records: Mapping[str, object] = {}
        if requested_source_ids:
            resolver = getattr(getattr(self.checker, "context", None), "resolver", None)
            records = getattr(resolver, "characters", None)
            if not isinstance(records, Mapping):
                raise ValueError(
                    "request-scoped Canon authority requires the loaded Project Canon character registry"
                )
            project_canon_records = records
        canon_snapshot = build_request_scoped_canon_source_snapshot(
            project_canon_records,
            requested_source_ids,
        )
        canon_evidence = adapt_request_scoped_canon_field_evidence(
            canon_snapshot,
            authorization_request.canon_source_ids,
        )
        field_authorization_policy = resolve_character_field_authorization(
            authorization_request,
            canon_evidence=canon_evidence.authority_by_field,
        )
        selected_concept_seed = (
            CharacterConceptSeedV2.from_mapping(
                payload.selected_concept_seed.model_dump(mode="python")
            )
            if payload.selected_concept_seed is not None
            else None
        )
        try:
            service.v2_workflow.validate_resume_checkpoint(
                checkpoint,
                request=request,
                field_authorization_policy=field_authorization_policy,
                concept_batch_id=checkpoint.concept_batch_id,
                initial_resolved_intent=payload.resolved_intent,
                selected_concept_seed=selected_concept_seed,
                resume_on_fallback=resume_on_fallback,
            )
        except CharacterGenerationCheckpointError as error:
            raise WebApplicationError(
                "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE",
                f"{error.message}（{error.reason_code}）",
                status_code=409,
                stage="checkpoint_recovery",
                retryable=False,
                details={"reason_code": error.reason_code},
            ) from error

    def prepare_confirmed_fallback_live_job(
        self,
        request_id: str,
        *,
        pending: PendingCharacterFailover | None = None,
        checkpoint: CharacterGenerationCheckpoint | None = None,
    ) -> PreparedCharacterGenerationJob:
        """Prepare an explicit CONFIRM-mode fallback job without calling primary."""

        if pending is None:
            pending = self.failover_confirmation_store.get(request_id)
            if pending is not None and pending.checkpoint_stage is not None:
                checkpoint = self.checkpoint_store.get(request_id)
        if pending is None or pending.request_id != request_id:
            raise WebApplicationError(
                "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
                "没有待确认的故障切换请求，或确认记录已过期。系统未调用备用模型。",
                status_code=409,
                stage="failover_confirmation",
                retryable=False,
            )
        service, settings = self._resolve_live_job_service(
            invalid_message=(
                "The backend live provider configuration is invalid for this request."
            )
        )
        from ..mappers.character_generation import to_character_generation_response

        fallback_route = getattr(service.v2_workflow, "_fallback_route", None)
        if (
            fallback_route is None
            or pending.fallback_config_fingerprint is None
            or fallback_route.fingerprint != pending.fallback_config_fingerprint
        ):
            raise WebApplicationError(
                "CHARACTER_GENERATION_CHECKPOINT_INCOMPATIBLE",
                "备用模型配置与失败时授权的路由不一致，不能继续本次切换。",
                status_code=409,
                stage="checkpoint_recovery",
                retryable=False,
                details={"reason_code": "CHECKPOINT_MODEL_CONFIG_CHANGED"},
            )
        try:
            payload = CharacterGenerationRequestDTO.model_validate(
                dict(pending.request_metadata)
            )
        except Exception as error:
            raise WebApplicationError(
                "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
                "待确认的故障切换请求记录无效。",
                status_code=409,
                stage="failover_confirmation",
                retryable=False,
            ) from error
        if payload.request_id not in {None, request_id}:
            raise WebApplicationError(
                "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
                "请求标识与待确认切换记录不一致。",
                status_code=409,
                stage="failover_confirmation",
                retryable=False,
            )
        payload = payload.model_copy(update={"request_id": request_id})
        if pending.checkpoint_stage is not None:
            if (
                checkpoint is None
                or checkpoint.source_job_id != pending.source_job_id
                or checkpoint.next_stage != pending.checkpoint_stage
            ):
                raise WebApplicationError(
                    "CHECKPOINT_NOT_AVAILABLE",
                    "失败阶段的检查点不存在或已过期，无法从该阶段继续。",
                    status_code=409,
                    stage="checkpoint_recovery",
                    retryable=False,
                )
            payload = payload.model_copy(
                update={"concept_batch_id": checkpoint.concept_batch_id}
            )
            self._validate_resume_payload(
                service,
                checkpoint,
                payload,
                resume_on_fallback=True,
            )

        def work():
            with generation_phase("response_mapping"):
                result = service.generate(
                    payload,
                    resume_checkpoint=checkpoint if pending.checkpoint_stage else None,
                    force_fallback=checkpoint is None,
                    resume_on_fallback=checkpoint is not None,
                    authorized_fallback_trigger=pending.trigger,
                    extra_resumed_invocations=pending.primary_invocations,
                )
                return to_character_generation_response(payload, result)

        return PreparedCharacterGenerationJob(
            provider=fallback_route.provider,
            model=fallback_route.model_name,
            work=work,
            request_id=request_id,
            timeout_seconds=service.generation_timeout.total_seconds,
        )

    def dismiss_pending_failover(self, request_id: str, *, source_job_id: str | None = None) -> bool:
        return self.failover_confirmation_store.dismiss(request_id, source_job_id)

    def prepare_edit_suggestion_job(
        self,
        proposal_service,
        proposal_id: str,
        payload: CharacterEditSuggestionJobRequestDTO,
    ) -> PreparedCharacterEditSuggestionJob:
        """Resolve the live route and bind it to the edit-specific response contract."""

        service, settings = self._resolve_live_job_service(
            invalid_message="实时模型配置无效，未生成角色修改建议。"
        )

        def work():
            return proposal_service.generate_edit_suggestion(
                proposal_id,
                payload,
                service.v2_workflow.model,
            )

        return PreparedCharacterEditSuggestionJob(
            provider=settings.provider,
            model=settings.model,
            work=work,
        )


def _load_naming_rules() -> Mapping[str, object] | None:
    """Load optional rule data; absent resources use public context defaults."""
    try:
        resource = data_resource("characters", "naming_rules.yaml")
        rules = yaml.safe_load(resource.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if rules is not None and not isinstance(rules, Mapping):
        raise ValueError("naming_rules.yaml must contain a mapping")
    return rules


def build_character_generation_v2_application(
    *,
    environment: Mapping[str, str] | None = None,
    model_factory: Callable[..., AgentModel] | None = None,
    generation_mode: str = "offline",
    live_provider_route: ProviderRoute | None = None,
    live_api_key: str | None = None,
    live_provider_resolver: Callable[[], ResolvedLiveProviderConfiguration] | None = None,
    live_fallback_route: ProviderRoute | None = None,
    live_fallback_api_key: str | None = None,
    live_fallback_generation_mode: str = "balanced",
    failover_mode: str = "off",
    failover_triggers: Mapping[str, bool] | None = None,
    generation_timeout: GenerationTimeoutPolicy | None = None,
    default_new_design_fields: tuple[CharacterGenerationField, ...] = DEFAULT_NEW_DESIGN_FIELDS,
    optional_new_design_fields: tuple[CharacterGenerationField, ...] = (
        CharacterGenerationField.WEAPON_DESIGN,
    ),
    reasoning_mode: str = "balanced",
    checkpoint_store: CharacterGenerationCheckpointStore | None = None,
    failover_confirmation_store: FailoverConfirmationStore | None = None,
    cooldown_registry: ProviderCooldownRegistry | None = None,
) -> CharacterGenerationApplication:
    """Build the one production V2 Application in offline or live mode."""

    if generation_mode not in {"offline", "live"}:
        raise ValueError("generation_mode must be 'offline' or 'live'")
    new_design_fields = tuple(default_new_design_fields)
    if any(not isinstance(field_value, CharacterGenerationField) for field_value in new_design_fields):
        raise TypeError("default_new_design_fields must use CharacterGenerationField")
    if len(new_design_fields) != len(set(new_design_fields)):
        raise ValueError("default_new_design_fields must not contain duplicates")
    optional_fields = tuple(optional_new_design_fields)
    if any(not isinstance(field_value, CharacterGenerationField) for field_value in optional_fields):
        raise TypeError("optional_new_design_fields must use CharacterGenerationField")
    if len(optional_fields) != len(set(optional_fields)):
        raise ValueError("optional_new_design_fields must not contain duplicates")
    if not set(optional_fields).issubset(new_design_fields):
        raise ValueError("optional_new_design_fields must be authorized new-design fields")
    optional_field_set = frozenset(optional_fields)

    if model_factory is not None:
        model_options: dict[str, object] = {
            "environment": environment,
            "mode_override": generation_mode,
        }
        if live_provider_route is not None or live_api_key is not None:
            model_options["runtime_route"] = live_provider_route
            model_options["api_key_override"] = live_api_key
        generation_model = model_factory(**model_options)
    elif generation_mode == "offline":
        generation_model = OfflineCharacterGenerationV2Model()
    else:
        try:
            generation_model = character_model_from_environment(
                environment=environment,
                mode_override="live",
                runtime_route=live_provider_route,
                api_key_override=live_api_key,
            )
        except ModelConfigurationError as error:
            # INVARIANT: live 模式绝不回退到离线演示模型，也不在装配期阻止启动。
            # WHY: 装配期抛出会让设置页面不可达（它在同一个 app 里），而回退到
            # OfflineCharacterGenerationV2Model 会让用户误以为生成成功。改成"调用
            # 即失败"的占位模型，失败点落在真正的生成请求上。
            generation_model = _UnconfiguredLiveProviderModel(str(error))

    fallback_model: AgentModel | None = None
    if generation_mode == "live" and live_fallback_route is not None:
        if model_factory is not None:
            fallback_model = model_factory(
                environment=environment,
                mode_override=generation_mode,
                runtime_route=live_fallback_route,
                api_key_override=live_fallback_api_key,
            )
        else:
            fallback_model = character_model_from_environment(
                environment=environment,
                mode_override="live",
                runtime_route=live_fallback_route,
                api_key_override=live_fallback_api_key,
            )

    resolver = KnowledgeResolver()
    naming_rules = _load_naming_rules()
    # Project the World Bible bias definition once per application build; it is
    # stable Canon, not request state.
    ability_canon = project_world_ability_canon()
    checker = CanonChecker(resolver=resolver)
    story_repository = load_story_repository()
    reference_repository: CharacterReferenceRepository | None = None
    try:
        reference_root = data_resource("reference_corpus", "characters")
        if reference_root.is_dir():
            reference_repository = CharacterReferenceRepository(reference_root)
    except (OSError, ReferenceCorpusError):
        reference_repository = None

    def assemble_from_intent(
        request: CharacterDesignRequest,
        intent: CharacterDesignIntent,
    ) -> CharacterPlanningContextV2:
        plan = CharacterDesignPlan.from_intent(
            intent,
            factions=resolver.factions,
        )
        return assemble_character_planning_context_v2(
            plan,
            request=request.to_dict(),
            resolver=resolver,
            reference_repository=reference_repository,
            story_repository=story_repository,
            naming_rules=naming_rules,
            world_ability_canon=ability_canon,
            snapshot_id=f"character-generation-v2:{request.request_id}",
        )

    def build_context(request: CharacterDesignRequest):
        intent_text = "\n".join((request.brief, *request.hard_constraints))
        parsed_intent = parse_character_design_intent(
            intent_text,
            factions=resolver.factions,
        )
        requested_combat = request.combat_role_profile
        if requested_combat is not None and not requested_combat.is_unspecified:
            parsed_intent = replace(
                parsed_intent,
                combat_role_profile=requested_combat,
            )
        parsed_intent = replace(
            parsed_intent,
            raw_request=request.brief,
            gender_requirement=parse_explicit_gender_requirement(intent_text),
        )
        return assemble_from_intent(request, parsed_intent)

    def build_spec_inputs(
        request: CharacterDesignRequest,
        context: CharacterPlanningContextV2,
        policy: FieldAuthorizationPolicy,
    ) -> CharacterGenerationV2SpecInputs:
        spec_inputs = build_character_generation_v2_spec_inputs(
            request,
            context,
            policy,
        )
        required_fields = tuple(
            field_value
            for field_value in spec_inputs.required_generation_fields
            if not (
                field_value in optional_field_set
                and policy.for_field(field_value).state
                is FieldAuthorizationState.NEW_DESIGN_AUTHORIZED
            )
        )
        if required_fields == spec_inputs.required_generation_fields:
            return spec_inputs
        return replace(spec_inputs, required_generation_fields=required_fields)

    world_rules_view = CharacterAuthoringToolbox.world_rules_view()
    world_rules_result = world_rules_view.get("result")
    if world_rules_view.get("status") != "ok" or not isinstance(
        world_rules_result, Mapping
    ):
        raise ValueError("World Rules projection did not return a valid result.")
    authoring_guideline = world_rules_result.get("authoring_guideline")
    if not isinstance(authoring_guideline, Mapping):
        raise ValueError("World Rules projection is missing authoring guidance.")

    # Production Character Generation V2 uses one resolved model for all four
    # stages. CharacterGenerationV2Workflow still accepts explicit search/generator
    # models for Python-level experiments and offline evaluation, but Studio and
    # the Web job chain never enable layered stage routing.
    inference_profile = (
        live_provider_route.profile if live_provider_route is not None else None
    )
    inference_model = (
        live_provider_route.model_id if live_provider_route is not None else None
    )
    shared_checkpoint_store = (
        checkpoint_store
        if checkpoint_store is not None
        else CharacterGenerationCheckpointStore()
    )
    shared_confirmation_store = (
        failover_confirmation_store
        if failover_confirmation_store is not None
        else FailoverConfirmationStore()
    )
    shared_cooldown_registry = (
        cooldown_registry
        if cooldown_registry is not None
        else ProviderCooldownRegistry()
    )
    workflow = CharacterGenerationV2Workflow(
        model=generation_model,
        context_builder=build_context,
        spec_inputs_provider=build_spec_inputs,
        authoring_guideline=authoring_guideline,
        ability_canon=ability_canon,
        proposal_mode=generation_mode == "live",
        factions=resolver.factions,
        context_rebinder=assemble_from_intent,
        reasoning_mode=reasoning_mode,
        inference_profile=inference_profile,
        inference_model=inference_model,
        checkpoint_store=shared_checkpoint_store,
        checkpoint_provider=(
            live_provider_route.provider_id if live_provider_route is not None else None
        ),
        checkpoint_model=(
            live_provider_route.model_id if live_provider_route is not None else None
        ),
        checkpoint_base_url=(
            live_provider_route.base_url if live_provider_route is not None else None
        ),
        fallback_model=fallback_model,
        fallback_profile=(
            live_fallback_route.profile if live_fallback_route is not None else None
        ),
        fallback_model_name=(
            live_fallback_route.model_id if live_fallback_route is not None else None
        ),
        fallback_provider=(
            live_fallback_route.provider_id if live_fallback_route is not None else None
        ),
        fallback_base_url=(
            live_fallback_route.base_url if live_fallback_route is not None else None
        ),
        fallback_reasoning_mode=(
            live_fallback_generation_mode if fallback_model is not None else "balanced"
        ),
        failover_mode=failover_mode,
        failover_triggers=failover_triggers,
        cooldown_registry=shared_cooldown_registry,
        generation_timeout=(
            generation_timeout
            if generation_timeout is not None
            else default_generation_timeout_policy()
        ),
    )
    repair_model: AgentModel = (
        DeterministicCharacterRepairModel()
        if generation_mode == "offline"
        else generation_model
    )
    evaluation_runner = (
        EvaluationRunner(
            validators=(
                RequestAlignmentValidator(),
                IdentityCoherenceValidator(),
                RepresentationCompletenessValidator(),
                PersonalityGameplayAlignmentValidator(),
                UrbanTasteGuardValidator(),
            )
        )
        if generation_mode == "live"
        else None
    )
    return CharacterGenerationApplication(
        repair_agent=CharacterRepairAgent(repair_model, checker=checker),
        checker=checker,
        evaluation_runner=evaluation_runner,
        model_factory=model_factory,
        generation_mode=generation_mode,
        environment=environment,
        default_new_design_fields=new_design_fields,
        live_provider_resolver=live_provider_resolver,
        reasoning_mode=reasoning_mode,
        checkpoint_store=shared_checkpoint_store,
        failover_confirmation_store=shared_confirmation_store,
        cooldown_registry=shared_cooldown_registry,
        generation_timeout=(
            generation_timeout
            if generation_timeout is not None
            else default_generation_timeout_policy()
        ),
        v2_workflow=workflow,
    )


__all__ = [
    "build_character_generation_v2_application",
    "CharacterGenerationApplication",
    "CharacterGenerationApplicationResult",
    "CharacterGenerationRoute",
    "DEFAULT_NEW_DESIGN_FIELDS",
    "OfflineCharacterGenerationV2Model",
]
