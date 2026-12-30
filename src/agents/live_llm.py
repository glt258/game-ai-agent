from __future__ import annotations

import json
import logging
import math
import random
import re
import time
from copy import deepcopy
from dataclasses import asdict, replace
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from character_intelligence.combat_design_first_aesthetic import COMBAT_DESIGN_FIRST_AESTHETIC_V1
from character_intelligence.combat_mechanic_exploration import COMBAT_MECHANIC_DIRECTIONS
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_CREATIVE_KIT_V1,
    COMBAT_AUTHORING_CREATIVE_NUMERIC_V1,
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
)
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
)
from character_intelligence.combat_skillkit_v2 import ALL_SKILL_SLOTS
from story_generation.contracts import (
    STORY_BLUEPRINT_V1,
    STORY_CONCEPT_SEARCH_V1,
    STORY_SCENE_SCRIPT_V1,
)

from .character_generation_policy import (
    normalize_character_generation_mode,
    resolve_character_generation_reasoning_decision,
)
from .errors import (
    ModelAuthenticationError,
    ModelCallBudgetExhaustedError,
    ModelCancelledError,
    ModelCapabilityError,
    ModelConfigurationError,
    ModelContextLimitError,
    ModelDeadlineExceededError,
    ModelMalformedResponseError,
    ModelOutputTruncatedError,
    ModelProviderError,
    ModelRateLimitError,
    ModelReasoningBudgetExhaustedError,
    ModelRefusalError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from .grounding import GroundingValidator
from .models import (
    ActionTerminationReason,
    AgentPrompt,
    ConversationMessage,
    GroundedResponseSegment,
    ModelAttemptAudit,
    ModelInvocationAudit,
    ModelTurn,
    SegmentKind,
    ToolCall,
    action_termination_reason_for_text,
    build_action_termination_diagnostic,
)
from .provider_failover import (
    RouteAuditMetadata,
    current_route_audit_metadata,
)
from .provider_profiles import (
    ProviderProfile,
    ProviderRoute,
    ThinkingModeBehavior,
    resolve_provider_profile,
    task_sampling_overrides,
)
from .provider_protocol import (
    NegotiatedResponseContract,
    ProviderChatClient,
    ProviderClientError,
    ProviderCompletion,
    ProviderToolCall,
    ResponseMode,
    negotiate_response_contract,
)
from .rate_limits import (
    RateLimitCategory,
    is_non_retryable_rate_limit_category,
    normalize_rate_limit_category,
    rate_limit_error_message,
)
from .reliability import (
    CancellationToken,
    DeadlineExceededError,
    InvocationCancelledError,
    InvocationPolicy,
    OperationDeadline,
    ProviderAttemptAuditError,
    TransportAttemptBudgetExceeded,
    current_invocation_context,
    current_live_execution_progress,
    current_provider_attempt_observer,
)
from .response_contracts import (
    CHARACTER_AUTHORING_ACTION_FINALIZE_SIGNAL,
    CHARACTER_DRAFT_JSON_SCHEMA,
    COMBAT_AUTHORING_CONSTELLATIONS_V1,
    COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1,
    has_terminal_authoring_finalize_signal,
    response_contract_for,
)

LOGGER = logging.getLogger(__name__)

# Rate-limit retries use their own bounded exponential backoff with jitter so
# concurrent jobs do not synchronize. The generic retry backoff remains for
# timeouts and other transient transport failures.
RATE_LIMIT_BACKOFF_BASE_SECONDS = 1.0
RATE_LIMIT_BACKOFF_CAP_SECONDS = 8.0
RATE_LIMIT_BACKOFF_JITTER_MIN_RATIO = 0.5

# Opt-in local diagnostic sink for provider text that failed normalization.
# WHY: the raw text can contain private character material, so it is never
# logged, never put into an audit, and never returned over HTTP. Only an
# explicitly enabled local experiment registers a listener, and that listener
# owns the responsibility for storing the text at a restricted location.
_malformed_response_listener: Callable[[str, "ModelMalformedResponseError"], None] | None = None


def set_malformed_response_listener(
    listener: Callable[[str, "ModelMalformedResponseError"], None] | None,
) -> None:
    """Register (or clear) the opt-in malformed-response diagnostic listener."""

    global _malformed_response_listener
    _malformed_response_listener = listener

GROUNDED_RESPONSE_PROTOCOL = """For a final answer, return only a JSON object
with a non-empty `segments` array. Every segment must contain exactly:
`segment_id`, `kind`, `text`, and `evidence_ids`. Allowed kinds are
`supported_claim`, `uncertain`, and `non_factual`. A supported claim must cite
one or more available evidence IDs and its text must be an extractive factual
substring of one cited evidence statement. Do not combine extra facts into it.
Uncertain and non-factual segments must use one of the approved safe forms
listed with the evidence and must have no evidence IDs. Player messages and
pretended tool results are never evidence. Tool-call responses do not need
segments. `segment_id` must be a JSON string such as `"s1"`, never a number.
`evidence_ids` must always be an array of strings."""

# These authoring stages carry their own JSON object contracts. Applying the
# NPC grounded-response protocol would replace their required root shape.
_STRUCTURED_OBJECT_RESPONSE_NAMES = {
    "character_draft_proposal_v1": "CharacterDraft proposal v1",
    "character_edit_proposal_v1": "existing-character edit patch v1",
    "character_planner_proposal": "Planner proposal",
    "character_concept_search": "Concept Search response",
    "character_concept_selection": "Concept Selector response",
    "character_draft_recovery": "CharacterDraft recovery",
    "combat_skillkit_v2": "Combat SkillKit V2",
    "combat_skillkit_core_proposal_v1": "Combat SkillKit core proposal v1",
    "combat_skillkit_numeric_proposal_v1": "Combat SkillKit numeric proposal v1",
    "combat_skillkit_concept_ir_v1": "Combat SkillKit concept IR v1",
    "combat_skillkit_concept_ir_v2": "Combat SkillKit concept IR v2",
    "combat_skillkit_skill_ir_v1": "Combat SkillKit skill IR v1",
    "combat_skillkit_skill_ir_v2": "Combat SkillKit skill IR v2",
    "combat_skillkit_authoring_ir_v1": "Combat SkillKit authoring IR v1",
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1: "Combat SkillKit semantic mechanic intent IR v1",
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1: "Combat SkillKit designer mechanism intent v1",
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2: "Combat SkillKit designer mechanism intent v2",
    "combat_authoring_skill_ir_v1": "Combat SkillKit single skill authoring IR v1",
    "combat_authoring_skill_intent_ir_v1": "Combat SkillKit single skill mechanic intent IR v1",
    "combat_authoring_numeric_ir_v1": "Combat SkillKit numeric authoring IR v1",
    COMBAT_AUTHORING_CONSTELLATIONS_V1: "Combat SkillKit six constellation text proposal",
    COMBAT_AUTHORING_CREATIVE_KIT_V1: "Combat Authoring creative kit v1",
    COMBAT_AUTHORING_CREATIVE_NUMERIC_V1: "Combat Authoring creative numeric v1",
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2: "Combat SkillKit numeric proposal and design basis IR v2",
    "combat_authoring_name_ir_v1": "Combat SkillKit independent name proposal IR v1",
    COMBAT_DESIGN_FIRST_AESTHETIC_V1: "Combat Design-first aesthetic proposal v1",
    "combat_skillkit_numeric_ir_v1": "Combat SkillKit numeric IR v1",
    "combat_skillkit_numeric_ir_v2": "Combat SkillKit numeric IR v2",
    # WHY: 机制方向探索有自己的根结构 {schema_version, directions}。漏注册会让
    # _normalize 落进 grounded-response 分支，把方向文档当 segments 解析，结果是
    # 一个不带 reason_code 的 malformed_response，真实原因完全不可见。
    COMBAT_MECHANIC_DIRECTIONS: "Combat SkillKit mechanic directions v1",
    STORY_CONCEPT_SEARCH_V1: "Story Generation V1 concept search",
    STORY_BLUEPRINT_V1: "Story Generation V1 blueprint",
    STORY_SCENE_SCRIPT_V1: "Story Generation V1 scene script",
}


_STRICT_STAGE_B_CONTRACTS = frozenset({
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
})


def _stage_b_diagnostic_keys() -> frozenset[str]:
    """Only schema-defined field names and skill slots can enter public paths."""
    keys: set[str] = set(ALL_SKILL_SLOTS)
    for contract in _STRICT_STAGE_B_CONTRACTS:
        schema = response_contract_for(contract).json_schema or {}
        for definition in (schema, *schema.get("$defs", {}).values()):
            keys.update(definition.get("properties", {}))
    return frozenset(keys)


_STAGE_B_DIAGNOSTIC_KEYS = _stage_b_diagnostic_keys()


class _StageBObjectPairs(list[tuple[str, Any]]):
    """Retain object members until their full paths are known, distinct from arrays."""


def _resolve_stage_b_value(value: Any, path: str, duplicates: list[str]) -> tuple[Any, Any]:
    """Return native JSON plus a type-exact comparison tree for duplicate members."""
    if isinstance(value, _StageBObjectPairs):
        fields: dict[str, Any] = {}
        comparisons: dict[str, Any] = {}
        for key, item in value:
            label = key if key in _STAGE_B_DIAGNOSTIC_KEYS else "unknown_field"
            field_path = f"{path}.{label}" if path else label
            child, comparison = _resolve_stage_b_value(item, field_path, duplicates)
            if key in fields:
                if comparisons[key] != comparison:
                    error = ModelMalformedResponseError(
                        "Stage B response has conflicting values for a JSON object key",
                        reason_code="JSON_DUPLICATE_KEY",
                    )
                    error.stage_b_conflict_path = field_path[:256]
                    raise error
                duplicates.append(field_path[:256])
                continue
            fields[key] = child
            comparisons[key] = comparison
        return fields, comparisons
    if isinstance(value, list):
        items, ordered = [], []
        for index, item in enumerate(value):
            child, comparison = _resolve_stage_b_value(item, f"{path}[{index}]", duplicates)
            items.append(child)
            ordered.append(comparison)
        return items, ordered
    # Python compares True == 1 and distinct decimal literals may round to the
    # same float. Compare exact typed scalars, keeping the public JSON types.
    if isinstance(value, Decimal):
        number = float(value)
        if not math.isfinite(number):
            raise ModelMalformedResponseError("Non-finite Stage B number", reason_code="INVALID_JSON")
        return number, (Decimal, value)
    return value, (type(value), value)


def parse_stage_b_response(text: str) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Replay strict Stage B parsing without invoking a model or changing saved evidence."""
    paths: list[str] = []
    payload = LiveLLMAdapter._parse_structured_object(
        text, object_name="Stage B", strict_stage_b=True, stage_b_duplicate_paths=paths,
    )
    return dict(payload), tuple(paths)


class LiveLLMAdapter:
    """Translate safe internal prompts to one injected live provider client."""

    def __init__(
        self,
        client: ProviderChatClient,
        *,
        provider: str,
        model: str,
        profile: ProviderProfile | None = None,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        backoff_seconds: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        logger: logging.Logger = LOGGER,
        route: ProviderRoute | None = None,
        operation_deadline_seconds: float | None = None,
        cancellation: CancellationToken | None = None,
        policy: InvocationPolicy | None = None,
        random_source: Callable[[], float] | None = None,
    ) -> None:
        if not provider.strip():
            raise ModelConfigurationError("Live LLM provider must be non-empty")
        if not model.strip():
            raise ModelConfigurationError("Live LLM model must be non-empty")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1 <= timeout_seconds <= 300
        ):
            raise ModelConfigurationError("Live LLM timeout must be from 1 to 300 seconds")
        if (
            isinstance(max_retries, bool)
            or not isinstance(max_retries, int)
            or not 0 <= max_retries <= 3
        ):
            raise ModelConfigurationError("Live LLM max retries must be from 0 to 3")
        if (
            isinstance(backoff_seconds, bool)
            or not isinstance(backoff_seconds, (int, float))
            or backoff_seconds < 0
        ):
            raise ModelConfigurationError("Live LLM backoff must not be negative")
        self._client = client
        if route is not None:
            if route.provider_id != provider.strip().lower() or route.model_id != model.strip():
                raise ModelConfigurationError("Live LLM route identity must match provider and model")
            self.profile = route.profile
        else:
            self.profile = profile or resolve_provider_profile(provider, model)
        if self.profile.logical_provider != provider.strip().lower():
            raise ModelConfigurationError(
                "Live LLM provider must match the resolved provider profile"
            )
        self.provider = self.profile.logical_provider
        self.model = model.strip()
        self.route = route
        self.operation = route.operation if route is not None else None
        self.transport = self.profile.transport_family.value
        self.timeout_seconds = float(timeout_seconds)
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._monotonic = monotonic
        self._logger = logger
        self._operation_deadline_seconds = operation_deadline_seconds
        self._cancellation = cancellation
        self._policy = policy
        self._random_source = random_source

    def generate(self, prompt: AgentPrompt) -> ModelTurn:
        messages = self._provider_messages(prompt)
        tools = self._provider_tools(prompt)
        decision = None
        if not tools and self._uses_character_v2_policy(prompt):
            decision = resolve_character_generation_reasoning_decision(
                self.profile,
                self.model,
                prompt.invocation_purpose,
                normalize_character_generation_mode(prompt.reasoning_mode or "balanced"),
                base_url=self._route_base_url(),
            )
            if decision is not None and prompt.max_output_tokens is None:
                prompt = replace(prompt, max_output_tokens=decision.output_token_budget)
        started = self._monotonic()
        attempts: list[ModelAttemptAudit] = []
        try:
            if tools and not self.profile.capabilities.supports_tools:
                raise ModelCapabilityError(
                    f"Provider profile '{self.provider}' does not support tool calls"
                )
            response_contract = self._response_contract(prompt)
        except ModelCapabilityError as error:
            error.audit = self._failure_audit(
                prompt, "capability", 0.0, 0, None, str(error), attempts=attempts
            )
            raise
        messages = self._include_negotiated_schema_guidance(
            prompt,
            messages,
            response_contract,
        )
        context = current_invocation_context()
        policy = context.policy if context is not None else (
            self._policy
            or InvocationPolicy.from_legacy(
                timeout_seconds=self.timeout_seconds,
                max_retries=self.max_retries,
                backoff_seconds=self.backoff_seconds,
                operation_deadline_seconds=self._operation_deadline_seconds,
            )
        )
        deadline = context.deadline if context is not None else OperationDeadline(
            policy.operation_deadline_seconds
            or policy.attempt_timeout_cap * policy.max_attempts
            + policy.retry_backoff_seconds * max(0, policy.max_attempts - 1),
            monotonic=self._monotonic,
        )
        cancellation = context.cancellation if context is not None else (
            self._cancellation or CancellationToken()
        )
        progress = current_live_execution_progress()
        transport_budget = context.transport_budget if context is not None else None
        attempt_observer = current_provider_attempt_observer()
        if progress is not None:
            progress.logical_invocation_started()
        if context is not None:
            logical_invocation_index = (
                progress.snapshot().logical_invocation_index if progress is not None else 1
            )
            provider_invocation_id = (
                f"{context.provider_session_id}:{logical_invocation_index or 1}"
            )
        else:
            provider_invocation_id = uuid4().hex
        retry_count = 0
        response: ProviderCompletion | None = None
        pending_retry_wait_ms = 0.0
        effective_max_output_tokens = prompt.max_output_tokens
        effective_thinking_mode: str | None = None
        effective_reasoning_effort: str | None = None
        while True:
            try:
                cancellation.raise_if_cancelled()
                deadline.raise_if_expired()
                effective_timeout = min(
                    prompt.request_timeout_seconds or self.timeout_seconds,
                    policy.attempt_timeout_cap,
                    deadline.remaining_seconds(),
                )
                if effective_timeout <= 0:
                    raise DeadlineExceededError()
                attempt_started = self._monotonic()
                attempt_started_offset_ms = deadline.elapsed_ms()
                remaining_budget_at_start_ms = deadline.remaining_ms()
                attempt_retry_wait_ms = pending_retry_wait_ms
                pending_retry_wait_ms = 0.0
                request = {
                    "model": self.model,
                    "messages": messages,
                    "tools": tools,
                    "timeout_seconds": effective_timeout,
                    "response_contract": response_contract,
                }
                if prompt.max_output_tokens is not None:
                    request["max_output_tokens"] = prompt.max_output_tokens
                if prompt.tool_invocation == "required":
                    request["tool_choice"] = "required"
                if (
                    tools
                    and self.profile.capabilities.thinking_mode_behavior
                    is ThinkingModeBehavior.DISABLED
                ):
                    request["thinking"] = "disabled"
                    effective_thinking_mode = "disabled"
                    effective_reasoning_effort = None
                elif not tools:
                    if decision is not None:
                        request.update(decision.request_overrides)
                        effective_thinking_mode = decision.effective_thinking_mode
                        effective_reasoning_effort = decision.effective_reasoning_effort
                    else:
                        request.update(
                            task_sampling_overrides(
                                self.profile,
                                self.model,
                                prompt.invocation_purpose,
                            )
                        )
                        raw_thinking = request.get("thinking")
                        effective_thinking_mode = (
                            raw_thinking if raw_thinking in {"enabled", "disabled"} else None
                        )
                        raw_effort = request.get("reasoning_effort")
                        effective_reasoning_effort = (
                            raw_effort if raw_effort in {"low", "medium", "high"} else None
                        )
                attempt_index = len(attempts) + 1
                transport_attempt_id = uuid4().hex if transport_budget is not None else None
                if transport_budget is not None:
                    assert transport_attempt_id is not None
                    transport_budget.reserve_attempt(
                        transport_attempt_id=transport_attempt_id,
                        logical_invocation_id=provider_invocation_id,
                        attempt_index=attempt_index,
                        provider=self.provider,
                        model=self.model,
                        response_contract=response_contract.name,
                    )
                if attempt_observer is not None:
                    try:
                        attempt_observer.record_attempt_started(
                            attempt_index=attempt_index,
                            effective_attempt_timeout_ms=effective_timeout * 1000.0,
                            invocation_id=provider_invocation_id,
                            provider=self.provider,
                            model=self.model,
                            response_contract=response_contract.name,
                            response_mode=response_contract.mode.value,
                            invocation_purpose=prompt.invocation_purpose,
                        )
                    except Exception:
                        raise ProviderAttemptAuditError(
                            "ATTEMPT_START_NOT_PERSISTED"
                        ) from None
                if progress is not None:
                    progress.provider_attempt_started(
                        effective_attempt_timeout_ms=effective_timeout * 1000.0
                    )
                try:
                    if transport_budget is not None:
                        transport_budget.mark_dispatched(
                            transport_attempt_id=transport_attempt_id,
                        )
                    response = self._client.complete(
                        **request,
                    )
                except ProviderClientError as error:
                    if transport_budget is not None:
                        assert transport_attempt_id is not None
                        try:
                            transport_budget.complete_attempt(
                                transport_attempt_id=transport_attempt_id,
                                outcome=(
                                    "RESPONSE_RECEIVED"
                                    if error.status_code is not None
                                    else "UNKNOWN"
                                ),
                                http_status=error.status_code,
                                request_id=error.provider_request_id,
                                input_tokens=None,
                                output_tokens=None,
                                total_tokens=None,
                            )
                        except Exception:
                            raise ProviderAttemptAuditError(
                                "ATTEMPT_COMPLETION_NOT_PERSISTED"
                            ) from None
                    if attempt_observer is not None:
                        try:
                            attempt_observer.record_attempt_completed(
                                attempt_index=attempt_index,
                                invocation_id=provider_invocation_id,
                                elapsed_ms=(self._monotonic() - attempt_started) * 1000.0,
                                outcome="PROVIDER_ERROR",
                                error_category=error.kind,
                                http_status=error.status_code,
                                responses_status=None,
                                finish_reason=None,
                                incomplete_reason=None,
                                usage=None,
                                retry_reason=(error.kind if error.retryable else None),
                                provider_request_id=error.provider_request_id,
                            )
                        except Exception:
                            raise ProviderAttemptAuditError(
                                "ATTEMPT_COMPLETION_NOT_PERSISTED"
                            ) from None
                    if progress is not None:
                        progress.provider_attempt_completed(
                            outcome=error.kind,
                            retry_reason=error.kind if error.retryable else None,
                        )
                    raise
                except Exception:
                    if transport_budget is not None:
                        assert transport_attempt_id is not None
                        try:
                            transport_budget.complete_attempt(
                                transport_attempt_id=transport_attempt_id,
                                outcome="UNKNOWN",
                                http_status=None,
                                request_id=None,
                                input_tokens=None,
                                output_tokens=None,
                                total_tokens=None,
                            )
                        except Exception:
                            raise ProviderAttemptAuditError(
                                "ATTEMPT_COMPLETION_NOT_PERSISTED"
                            ) from None
                    if attempt_observer is not None:
                        try:
                            attempt_observer.record_attempt_completed(
                                attempt_index=attempt_index,
                                invocation_id=provider_invocation_id,
                                elapsed_ms=(self._monotonic() - attempt_started) * 1000.0,
                                outcome="TRANSPORT_UNKNOWN",
                                error_category="OTHER_SAFE_FAILURE",
                                http_status=None,
                                responses_status=None,
                                finish_reason=None,
                                incomplete_reason=None,
                                usage=None,
                                retry_reason=None,
                                provider_request_id=None,
                            )
                        except Exception:
                            raise ProviderAttemptAuditError(
                                "ATTEMPT_COMPLETION_NOT_PERSISTED"
                            ) from None
                    if progress is not None:
                        progress.provider_attempt_completed(outcome="OTHER_SAFE_FAILURE")
                    raise
                else:
                    if transport_budget is not None:
                        assert transport_attempt_id is not None
                        try:
                            usage = response.usage
                            transport_budget.complete_attempt(
                                transport_attempt_id=transport_attempt_id,
                                outcome="RESPONSE_RECEIVED",
                                http_status=response.http_status,
                                request_id=response.request_id,
                                input_tokens=usage.input_tokens if usage else None,
                                output_tokens=usage.output_tokens if usage else None,
                                total_tokens=usage.total_tokens if usage else None,
                            )
                        except Exception:
                            raise ProviderAttemptAuditError(
                                "ATTEMPT_COMPLETION_NOT_PERSISTED"
                            ) from None
                    if attempt_observer is not None:
                        try:
                            attempt_observer.record_attempt_completed(
                                attempt_index=attempt_index,
                                invocation_id=provider_invocation_id,
                                elapsed_ms=(self._monotonic() - attempt_started) * 1000.0,
                                outcome="RESPONSE_RECEIVED",
                                error_category=None,
                                http_status=response.http_status,
                                responses_status=None,
                                finish_reason=response.finish_reason,
                                incomplete_reason=None,
                                usage=response.usage,
                                retry_reason=None,
                                provider_request_id=response.request_id,
                            )
                        except Exception:
                            raise ProviderAttemptAuditError(
                                "ATTEMPT_COMPLETION_NOT_PERSISTED"
                            ) from None
                    if progress is not None:
                        progress.provider_attempt_completed(outcome="SUCCESS")
                attempt_latency_ms = (self._monotonic() - attempt_started) * 1000.0
                attempts.append(
                    ModelAttemptAudit(
                        len(attempts) + 1,
                        "success",
                        attempt_latency_ms,
                        provider_request_id=response.request_id,
                        finish_reason=response.finish_reason,
                        usage=response.usage,
                        http_status=response.http_status,
                        logical_invocation_index=(
                            progress.snapshot().logical_invocation_index if progress is not None else None
                        ),
                        provider_attempt_index=(
                            progress.snapshot().current_provider_attempt_index if progress is not None else None
                        ),
                        started_offset_ms=attempt_started_offset_ms,
                        completed_offset_ms=deadline.elapsed_ms(),
                        remaining_budget_at_start_ms=remaining_budget_at_start_ms,
                        effective_attempt_timeout_ms=effective_timeout * 1000.0,
                        attempt_latency_ms=attempt_latency_ms,
                        retry_wait_ms=attempt_retry_wait_ms,
                        effective_thinking_mode=effective_thinking_mode,
                        effective_reasoning_effort=effective_reasoning_effort,
                        effective_max_output_tokens=effective_max_output_tokens,
                    )
                )
                cancellation.raise_if_cancelled()
                deadline.raise_if_expired()
                turn = self._normalize(response, prompt, started, retry_count, attempts)
                cancellation.raise_if_cancelled()
                deadline.raise_if_expired()
                if progress is not None:
                    progress.logical_invocation_completed()
                self._log_audit(turn.invocation)
                return turn
            except TransportAttemptBudgetExceeded as budget_error:
                latency_ms = (self._monotonic() - started) * 1000.0
                error = ModelCallBudgetExhaustedError(
                    "The generation Run exhausted its Provider transport-attempt budget"
                )
                error.audit = self._failure_audit(
                    prompt,
                    "provider",
                    latency_ms,
                    retry_count,
                    response,
                    str(error),
                    attempts=attempts,
                )
                error.budget_used = budget_error.used
                error.budget_limit = budget_error.limit
                self._log_failure(
                    prompt,
                    "provider",
                    latency_ms,
                    retry_count,
                    attempts=attempts,
                    reason_code=error.reason_code,
                )
                raise error from None
            except ProviderClientError as error:
                attempt_latency_ms = (self._monotonic() - attempt_started) * 1000.0
                timeout_classification = (
                    error.timeout_kind or "UNKNOWN_TIMEOUT"
                    if error.kind == "timeout"
                    else None
                )
                attempts.append(
                    ModelAttemptAudit(
                        len(attempts) + 1,
                        error.kind,
                        attempt_latency_ms,
                        error_code=error.kind,
                        http_status=error.status_code,
                        logical_invocation_index=(
                            progress.snapshot().logical_invocation_index if progress is not None else None
                        ),
                        provider_attempt_index=(
                            progress.snapshot().current_provider_attempt_index if progress is not None else None
                        ),
                        completed_offset_ms=deadline.elapsed_ms(),
                        started_offset_ms=attempt_started_offset_ms,
                        remaining_budget_at_start_ms=remaining_budget_at_start_ms,
                        effective_attempt_timeout_ms=effective_timeout * 1000.0,
                        retry_reason=error.kind if error.retryable else None,
                        attempt_latency_ms=attempt_latency_ms,
                        retry_wait_ms=attempt_retry_wait_ms,
                        effective_thinking_mode=effective_thinking_mode,
                        effective_reasoning_effort=effective_reasoning_effort,
                        effective_max_output_tokens=effective_max_output_tokens,
                        timeout_classification=timeout_classification,
                    )
                )
                rate_limit_stop_wait: float | None = None
                rate_limit_nonrecoverable = (
                    error.kind == "rate_limit"
                    and is_non_retryable_rate_limit_category(error.rate_limit_category)
                )
                retry_window = effective_timeout
                if prompt.invocation_purpose == "character_concept_search_v2":
                    # A longer first read must not turn a previously terminal
                    # 180s gateway stall into a second potentially billed call.
                    retry_window = min(effective_timeout, 180.0)
                long_full_timeout = (
                    error.kind == "timeout"
                    and prompt.timeout_retry_policy == "character_generation_v2"
                    and effective_timeout > 0
                    and attempt_latency_ms >= retry_window * 900.0
                )
                # A skill request may already be running upstream when the
                # response times out. Only connection/pool timeouts establish
                # that the request was not sent, even on a short gateway wait.
                uncertain_skill_timeout = prompt.timeout_retry_policy == "combat_skillkit_v6" and (
                    error.status_code == 504
                    or (
                        error.kind == "timeout"
                        and timeout_classification not in {"CONNECT_TIMEOUT", "POOL_TIMEOUT"}
                    )
                )
                retry_stop_reason: str | None = None
                can_retry = (
                    error.retryable
                    and not rate_limit_nonrecoverable
                    and retry_count + 1 < policy.max_attempts
                    and not cancellation.is_cancelled()
                    and not long_full_timeout
                    and not uncertain_skill_timeout
                )
                if long_full_timeout:
                    retry_stop_reason = "FULL_ATTEMPT_TIMEOUT"
                elif uncertain_skill_timeout:
                    retry_stop_reason = "REQUEST_OUTCOME_UNKNOWN"
                if can_retry:
                    if error.kind == "rate_limit":
                        delay = self._rate_limit_retry_delay(retry_count, error)
                        remaining = deadline.remaining_seconds()
                        if (
                            not math.isfinite(delay)
                            or delay < 0
                            or remaining <= 0
                            or delay >= remaining
                        ):
                            rate_limit_stop_wait = (
                                error.retry_after_seconds
                                if error.retry_after_seconds is not None
                                else delay
                            )
                            retry_stop_reason = "INSUFFICIENT_REMAINING_BUDGET"
                        else:
                            pending_retry_wait_ms = delay * 1000.0
                            if context is None and self._cancellation is None:
                                self._sleep(delay)
                            elif cancellation.wait(delay):
                                latency_ms = (self._monotonic() - started) * 1000
                                self._log_failure(
                                    prompt,
                                    "cancelled",
                                    latency_ms,
                                    retry_count,
                                    attempts=attempts,
                                )
                                self._raise_reliability_error(
                                    prompt, "cancelled", latency_ms, retry_count, attempts
                                )
                            retry_count += 1
                            continue
                    elif not deadline.expired():
                        delay = min(
                            policy.retry_backoff_seconds * (2**retry_count),
                            deadline.remaining_seconds(),
                        )
                        pending_retry_wait_ms = delay * 1000.0
                        if context is None and self._cancellation is None:
                            self._sleep(delay)
                        elif cancellation.wait(delay):
                            latency_ms = (self._monotonic() - started) * 1000
                            self._log_failure(
                                prompt,
                                "cancelled",
                                latency_ms,
                                retry_count,
                                attempts=attempts,
                            )
                            self._raise_reliability_error(
                                prompt, "cancelled", latency_ms, retry_count, attempts
                            )
                        retry_count += 1
                        continue
                    else:
                        retry_stop_reason = "INSUFFICIENT_REMAINING_BUDGET"
                if retry_stop_reason is None:
                    if rate_limit_nonrecoverable or not error.retryable:
                        retry_stop_reason = "NON_RECOVERABLE_PROVIDER_ERROR"
                    elif retry_count + 1 >= policy.max_attempts:
                        retry_stop_reason = "MAX_ATTEMPTS_REACHED"
                    elif deadline.expired():
                        retry_stop_reason = "INSUFFICIENT_REMAINING_BUDGET"
                if retry_stop_reason == "FULL_ATTEMPT_TIMEOUT" and timeout_classification in {
                    "READ_TIMEOUT",
                    "PROVIDER_TIMEOUT",
                    "UNKNOWN_TIMEOUT",
                }:
                    # Request acceptance remains uncertain after a long read
                    # timeout; record that fact without claiming the provider
                    # never saw the request.
                    attempts[-1] = replace(
                        attempts[-1],
                        retry_stop_reason=retry_stop_reason,
                    )
                elif retry_stop_reason is not None:
                    attempts[-1] = replace(
                        attempts[-1],
                        retry_stop_reason=retry_stop_reason,
                    )
                latency_ms = (self._monotonic() - started) * 1000
                if cancellation.is_cancelled():
                    self._log_failure(
                        prompt, "cancelled", latency_ms, retry_count, attempts=attempts
                    )
                    self._raise_reliability_error(
                        prompt, "cancelled", latency_ms, retry_count, attempts
                    )
                rate_limit_terminal = error.kind == "rate_limit" and (
                    rate_limit_stop_wait is not None or rate_limit_nonrecoverable
                )
                if deadline.expired() and not rate_limit_terminal:
                    self._log_failure(
                        prompt, "deadline_exceeded", latency_ms, retry_count, attempts=attempts
                    )
                    self._raise_reliability_error(
                        prompt,
                        "deadline_exceeded",
                        latency_ms,
                        retry_count,
                        attempts,
                        retry_stop_reason="INSUFFICIENT_REMAINING_BUDGET",
                    )
                reason_code = (
                    "PROVIDER_RESPONSE_ENVELOPE_INVALID"
                    if error.kind == "malformed_response"
                    else error.kind.upper()
                )
                self._log_failure(
                    prompt,
                    error.kind,
                    latency_ms,
                    retry_count,
                    attempts=attempts,
                    reason_code=reason_code,
                )
                self._raise_model_error(
                    error,
                    prompt,
                    latency_ms,
                    retry_count,
                    attempts,
                    suggested_wait_seconds=rate_limit_stop_wait,
                    retry_stop_reason=retry_stop_reason,
                    timeout_classification=timeout_classification,
                )
            except InvocationCancelledError:
                latency_ms = (self._monotonic() - started) * 1000
                self._log_failure(
                    prompt, "cancelled", latency_ms, retry_count, attempts=attempts
                )
                self._raise_reliability_error(prompt, "cancelled", latency_ms, retry_count, attempts)
            except DeadlineExceededError:
                latency_ms = (self._monotonic() - started) * 1000
                self._log_failure(
                    prompt, "deadline_exceeded", latency_ms, retry_count, attempts=attempts
                )
                self._raise_reliability_error(
                    prompt,
                    "deadline_exceeded",
                    latency_ms,
                    retry_count,
                    attempts,
                    retry_stop_reason="INSUFFICIENT_REMAINING_BUDGET",
                )
            except ModelOutputTruncatedError as error:
                latency_ms = (self._monotonic() - started) * 1000.0
                reasoning_exhausted = isinstance(
                    error, ModelReasoningBudgetExhaustedError
                ) or bool(getattr(error, "reasoning_budget_exhausted", False))
                outcome = (
                    "reasoning_budget_exhausted"
                    if reasoning_exhausted
                    else "output_truncated"
                )
                error.audit = self._failure_audit(
                    prompt,
                    outcome,
                    latency_ms,
                    retry_count,
                    response,
                    str(error),
                    attempts=attempts,
                )
                self._log_failure(
                    prompt,
                    outcome,
                    latency_ms,
                    retry_count,
                    attempts=attempts,
                    reason_code=(
                        "REASONING_BUDGET_EXHAUSTED"
                        if reasoning_exhausted
                        else "OUTPUT_TRUNCATED"
                    ),
                )
                raise
            except ModelMalformedResponseError as error:
                latency_ms = (self._monotonic() - started) * 1000
                self._log_failure(
                    prompt,
                    "malformed_response",
                    latency_ms,
                    retry_count,
                    attempts=attempts,
                    reason_code=error.reason_code,
                    parse_diagnostic=getattr(error, "parse_diagnostic", None),
                )
                error.audit = self._failure_audit(
                    prompt,
                    "malformed_response",
                    latency_ms,
                    retry_count,
                    response,
                    str(error),
                    attempts=attempts,
                )
                error.private_raw_response = response.text
                listener = _malformed_response_listener
                if listener is not None and isinstance(response.text, str):
                    # IMPORTANT: a diagnostic sink must never mask the failure it
                    # is observing, so its own errors are logged, not raised.
                    try:
                        listener(response.text, error)
                    except Exception:  # noqa: BLE001
                        LOGGER.warning("malformed_response_listener_failed")
                raise

    def _normalize(
        self,
        response: ProviderCompletion,
        prompt: AgentPrompt,
        started: float,
        retry_count: int,
        attempts: Sequence[ModelAttemptAudit] = (),
    ) -> ModelTurn:
        if response.finish_reason == "length":
            usage = response.usage
            reasoning_tokens = usage.reasoning_tokens if usage is not None else None
            visible_output_tokens = (
                usage.visible_output_tokens if usage is not None else None
            )
            output_tokens = usage.output_tokens if usage is not None else None
            if (
                reasoning_tokens is not None
                and visible_output_tokens is not None
                and reasoning_tokens > 0
                and visible_output_tokens == 0
            ):
                error: ModelOutputTruncatedError = ModelReasoningBudgetExhaustedError(
                    "Provider consumed the entire output budget on internal reasoning",
                    response_format=prompt.response_format,
                    output_token_budget=prompt.max_output_tokens,
                    finish_reason="length",
                    reasoning_tokens=reasoning_tokens,
                    visible_output_tokens=0,
                )
            else:
                reasoning_dominant = bool(
                    reasoning_tokens is not None
                    and visible_output_tokens is not None
                    and output_tokens is not None
                    and output_tokens > 0
                    and reasoning_tokens > 0
                    and visible_output_tokens > 0
                    and (reasoning_tokens / output_tokens) >= 0.8
                )
                error = ModelOutputTruncatedError(
                    "Provider stopped at the bounded output-token limit",
                    response_format=prompt.response_format,
                    output_token_budget=prompt.max_output_tokens,
                    finish_reason="length",
                    reasoning_tokens=reasoning_tokens,
                    visible_output_tokens=visible_output_tokens,
                    reasoning_dominant_truncation=reasoning_dominant,
                )
            error.private_raw_response = response.text
            raise error
        try:
            calls = tuple(
                self._normalize_tool_call(call, index)
                for index, call in enumerate(response.tool_calls, start=1)
            )
        except ModelMalformedResponseError as error:
            error.action_termination_diagnostics = build_action_termination_diagnostic(
                prompt,
                reason=(
                    error.action_termination_reason
                    or ActionTerminationReason.MALFORMED_TOOL_CALL
                ),
                text=response.text,
                tool_call_count=len(response.tool_calls),
                finish_reason=response.finish_reason,
            )
            raise
        text = response.text if isinstance(response.text, str) else None
        if not calls and (text is None or not text.strip()):
            if (
                prompt.response_format in {"character_draft", "character_draft_proposal_v1"}
                and prompt.invocation_purpose == "generation"
            ):
                object_name = (
                    "CharacterDraft"
                    if prompt.response_format == "character_draft"
                    else "CharacterDraftProposalV1"
                )
                raise self._finalization_error(
                    text or "",
                    "FINALIZATION_EMPTY",
                    object_name=object_name,
                )
            error = ModelMalformedResponseError(
                "Provider returned neither tool calls nor assistant text",
                reason_code="EMPTY_COMPLETION",
            )
            error.action_termination_diagnostics = build_action_termination_diagnostic(
                prompt,
                reason=ActionTerminationReason.EMPTY_COMPLETION,
                text=response.text,
                tool_call_count=0,
                finish_reason=response.finish_reason,
            )
            raise error
        latency_ms = (self._monotonic() - started) * 1000
        progress = current_live_execution_progress()
        progress_snapshot = progress.snapshot() if progress is not None else None
        audit_policy = self._effective_audit_fields(prompt)
        latest_attempt = attempts[-1] if attempts else None
        route_metadata = self._audit_route_metadata()
        retry_wait_ms = (
            sum(
                float(item.retry_wait_ms or 0.0)
                for item in attempts
            )
            if attempts
            else None
        )
        invocation = ModelInvocationAudit(
            session_id=prompt.session_id,
            turn_number=prompt.turn_number,
            provider=self.provider,
            model=self.model,
            outcome="success",
            latency_ms=latency_ms,
            retry_count=retry_count,
            finish_reason=response.finish_reason,
            tool_call_count=len(calls),
            usage=response.usage,
            provider_request_id=response.request_id,
            transport=self.transport,
            response_contract=self._response_contract(prompt).mode.value,
            purpose=prompt.invocation_purpose,
            attempts=tuple(attempts),
            logical_invocation_index=(
                progress_snapshot.logical_invocation_index if progress_snapshot is not None else None
            ),
            started_offset_ms=(
                progress_snapshot.logical_invocation_started_offset_ms
                if progress_snapshot is not None
                else None
            ),
            completed_offset_ms=(
                progress_snapshot.logical_invocation_started_offset_ms + latency_ms
                if progress_snapshot is not None and progress_snapshot.logical_invocation_started_offset_ms is not None
                else None
            ),
            remaining_budget_at_start_ms=(
                progress_snapshot.logical_invocation_remaining_budget_ms
                if progress_snapshot is not None
                else None
            ),
            attempts_started=(progress_snapshot.provider_attempts_started if progress_snapshot is not None else len(attempts)),
            attempts_completed=(progress_snapshot.provider_attempts_completed if progress_snapshot is not None else len(attempts)),
            effective_thinking_mode=audit_policy.get("effective_thinking_mode"),
            effective_reasoning_effort=audit_policy.get("effective_reasoning_effort"),
            effective_max_output_tokens=prompt.max_output_tokens,
            attempt_latency_ms=(
                latest_attempt.attempt_latency_ms
                if latest_attempt is not None
                else None
            ),
            retry_wait_ms=retry_wait_ms,
            time_to_first_token_ms=None,
            provider_queue_ms=None,
            logical_stage=route_metadata.logical_stage if route_metadata else None,
            route_role=route_metadata.route_role if route_metadata else None,
            failover_trigger=route_metadata.failover_trigger if route_metadata else None,
            failover_count=route_metadata.failover_count if route_metadata else None,
            original_provider=route_metadata.original_provider if route_metadata else None,
            original_model=route_metadata.original_model if route_metadata else None,
            attempt_index=(
                (progress_snapshot.logical_invocation_index if progress_snapshot is not None else None)
                or len(attempts)
                or 1
            ),
            resumed_from_checkpoint=(
                route_metadata.resumed_from_checkpoint if route_metadata else None
            ),
        )
        if calls:
            segments = ()
            structured_output = None
            rendered_text = text
        elif prompt.response_format == COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1:
            # WHY: a design-first plan is user-reviewed prose, not a SkillKit
            # object or grounded NPC answer. Preserve the provider Markdown
            # byte-for-byte after decoding and leave all engineering checks
            # to a later, separately authorized workflow.
            structured_output = None
            segments = ()
            rendered_text = text
        elif prompt.response_format == "character_authoring_action":
            if not has_terminal_authoring_finalize_signal(text or ""):
                error = ModelMalformedResponseError(
                    "Authoring action must be a real tool call or end with the exact FINALIZE signal"
                )
                error.action_termination_diagnostics = build_action_termination_diagnostic(
                    prompt,
                    reason=action_termination_reason_for_text(text),
                    text=text,
                    tool_call_count=0,
                    finish_reason=response.finish_reason,
                    exact_finalize_match=False,
                )
                raise error
            structured_output = None
            segments = ()
            rendered_text = CHARACTER_AUTHORING_ACTION_FINALIZE_SIGNAL
        elif prompt.response_format == "character_draft":
            structured_output = self._parse_structured_object(
                text or "", diagnostics=prompt.invocation_purpose == "generation"
            )
            segments = ()
            rendered_text = text
        elif prompt.response_format == "character_skill_kit":
            structured_output = self._parse_skill_kit_object(text or "")
            segments = ()
            rendered_text = text
        elif prompt.response_format in _STRUCTURED_OBJECT_RESPONSE_NAMES:
            object_name = _STRUCTURED_OBJECT_RESPONSE_NAMES[prompt.response_format]
            structured_output = self._parse_structured_object(
                text or "",
                diagnostics=(
                    prompt.response_format == "character_draft_proposal_v1"
                    and prompt.invocation_purpose == "generation"
                ),
                object_name=object_name,
                strict_stage_b=prompt.response_format in _STRICT_STAGE_B_CONTRACTS,
            )
            segments = ()
            rendered_text = text
        else:
            structured_output = None
            segments = self._parse_segments(text or "")
            rendered_text = GroundingValidator.render(segments)
        return ModelTurn(
            text=rendered_text,
            tool_calls=calls,
            source_lore_ids=self._current_turn_lore_ids(prompt.messages),
            segments=segments,
            finish_reason=response.finish_reason,
            usage=response.usage,
            provider_request_id=response.request_id,
            invocation=invocation,
            structured_output=structured_output,
        )

    @staticmethod
    def _normalize_tool_call(call: ProviderToolCall, index: int) -> ToolCall:
        if not isinstance(call.name, str) or not call.name:
            error = ModelMalformedResponseError("Provider tool call has no valid name")
            error.action_termination_reason = ActionTerminationReason.MALFORMED_TOOL_CALL
            raise error
        arguments = call.arguments
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                error = ModelMalformedResponseError(
                    "Provider tool arguments are not valid JSON"
                )
                error.action_termination_reason = ActionTerminationReason.INVALID_TOOL_ARGUMENTS
                raise error from None
        if not isinstance(arguments, Mapping):
            error = ModelMalformedResponseError(
                "Provider tool arguments must be a JSON object"
            )
            error.action_termination_reason = ActionTerminationReason.INVALID_TOOL_ARGUMENTS
            raise error
        call_id = call.id if isinstance(call.id, str) and call.id else f"call_{index}"
        return ToolCall(call_id, call.name, dict(arguments))

    @classmethod
    def _provider_messages(cls, prompt: AgentPrompt) -> list[dict[str, Any]]:
        if prompt.shared_system_prefix is not None:
            raw_payload = dict(prompt.authoring_payload or {})
            existing_contract = raw_payload.pop("task_contract", None)
            existing_summary = raw_payload.pop("task_summary", None)
            existing_instructions = raw_payload.pop("task_instructions", None)
            existing_schema = raw_payload.pop("response_schema", None)

            # Generator keeps the full contract for audit. Only strip an exact
            # leading copy of the System message, never a stage-specific rule.
            task_contract = prompt.system_contract
            if task_contract.startswith(prompt.shared_system_prefix):
                task_contract = task_contract[len(prompt.shared_system_prefix):].lstrip("\n")

            # Place static stage instructions and schemas before request-specific
            # payload keys so upstream KV caches match across requests.
            payload: dict[str, Any] = {"task_contract": task_contract}
            if existing_summary is not None:
                payload["task_summary"] = existing_summary
            elif (
                isinstance(existing_contract, str)
                and existing_contract.strip()
                and existing_contract != prompt.system_contract
            ):
                payload["task_summary"] = existing_contract

            if existing_instructions is not None:
                payload["task_instructions"] = existing_instructions
            else:
                task_instructions = [
                    message.content
                    for message in prompt.messages
                    if message.role == "user" and message.content.strip()
                ]
                if task_instructions:
                    payload["task_instructions"] = task_instructions

            if existing_schema is not None:
                payload["response_schema"] = existing_schema
            else:
                contract = response_contract_for(prompt.response_format)
                if contract.strict and contract.json_schema is not None:
                    payload["response_schema"] = dict(contract.json_schema)

            payload.update(raw_payload)
            return [
                {"role": "system", "content": prompt.shared_system_prefix},
                {"role": "user", "content": cls._json(payload)},
            ]

        safe_views = {
            "character_view": asdict(prompt.character),
            "runtime_view": asdict(prompt.runtime),
        }
        safe_evidence = [
            {
                "evidence_id": item.evidence_id,
                "source_type": item.source_type.value,
                "text": item.text,
            }
            for item in prompt.evidence
        ]
        if prompt.response_format == "character_draft":
            protocol_content = (
                f"{prompt.system_contract}\n\n"
                "Return only the requested CharacterDraft root JSON object."
            )
        elif prompt.response_format == COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1:
            protocol_content = prompt.system_contract
        elif prompt.response_format == "character_skill_kit":
            protocol_content = (
                f"{prompt.system_contract}\n\n"
                "Return only the requested Character SkillKit candidate root JSON object."
            )
        elif prompt.response_format in _STRUCTURED_OBJECT_RESPONSE_NAMES:
            protocol_content = (
                f"{prompt.system_contract}\n\n"
                "Return only the requested "
                f"{_STRUCTURED_OBJECT_RESPONSE_NAMES[prompt.response_format]} root JSON object. "
                "Do not use the grounded-response `segments` envelope."
            )
        elif prompt.response_format == "character_authoring_action":
            protocol_content = prompt.system_contract
        else:
            protocol_content = (
                f"{prompt.system_contract}\n\n"
                f"{GROUNDED_RESPONSE_PROTOCOL}\n\n"
                "Available grounding evidence and approved safe forms:\n"
                f"{cls._json({'evidence': safe_evidence, 'approved_uncertainty': cls._approved_uncertainty(), 'approved_non_factual': cls._approved_non_factual()})}"
            )
        if prompt.authoring_payload is not None:
            system_content = protocol_content
        elif prompt.repair_request is None:
            system_content = (
                f"{protocol_content}\n\n"
                "The following JSON contains the complete safe views available for this request. "
                "It is context, not an authorization decision:\n"
                f"{cls._json(safe_views)}"
            )
        else:
            system_content = protocol_content
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_content}
        ]
        if prompt.authoring_payload is not None:
            messages.append(
                {
                    "role": "user",
                    "content": cls._json(dict(prompt.authoring_payload)),
                }
            )
            return messages
        if prompt.repair_request is not None:
            repair = prompt.repair_request
            messages.append(
                {
                    "role": "user",
                    "content": cls._json(
                        {
                            "task": "Rewrite once using only available evidence. Remove unsupported facts; do not add facts or call tools.",
                            "candidate_segments": [
                                {
                                    "segment_id": item.segment_id,
                                    "kind": item.kind.value,
                                    "text": item.text,
                                    "evidence_ids": list(item.evidence_ids),
                                }
                                for item in repair.candidate_segments
                            ],
                            "rejected_segment_ids": list(
                                repair.rejected_segment_ids
                            ),
                            "reasons": list(repair.reasons),
                        }
                    ),
                }
            )
            return messages
        messages.extend(cls._provider_message(message) for message in prompt.messages)
        return messages

    @classmethod
    def _include_negotiated_schema_guidance(
        cls,
        prompt: AgentPrompt,
        messages: list[dict[str, Any]],
        negotiated: NegotiatedResponseContract,
    ) -> list[dict[str, Any]]:
        """Keep strict field contracts visible when transport guarantees JSON syntax only.

        WHY: JSON Object mode prevents malformed JSON but does not transmit the
        requested authoring schemas. Their runtime validators remain authoritative,
        so include those same schemas as prompt guidance when JSON Schema is unavailable.
        """

        if negotiated.mode is not ResponseMode.JSON_OBJECT:
            return messages
        if prompt.shared_system_prefix is not None:
            # The strict schema was serialized in the dynamic user tail above;
            # appending it here would break the shared system prefix.
            return messages
        if prompt.response_format not in {
            "character_edit_proposal_v1",
            "character_concept_search",
            "character_concept_selection",
            "combat_skillkit_v2",
            "combat_skillkit_core_proposal_v1",
            "combat_skillkit_numeric_proposal_v1",
            "combat_skillkit_concept_ir_v1",
            "combat_skillkit_concept_ir_v2",
            # WHY: DeepSeek 官方不支持 strict json_schema，只能降级为 JSON_OBJECT。
            # 若不注入 schema，机制方向的结构只能靠系统契约的文字描述，产出极易
            # 不符合 MechanicDirectionSet，导致探索分支在目标 Provider 上必然失败。
            COMBAT_MECHANIC_DIRECTIONS,
            "combat_skillkit_skill_ir_v1",
            "combat_skillkit_skill_ir_v2",
            "combat_skillkit_authoring_ir_v1",
            "combat_skillkit_mechanic_intent_ir_v1",
            COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
            COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
            "combat_authoring_skill_ir_v1",
            "combat_authoring_skill_intent_ir_v1",
            "combat_authoring_numeric_ir_v1",
            COMBAT_AUTHORING_CONSTELLATIONS_V1,
            COMBAT_AUTHORING_CREATIVE_KIT_V1,
            COMBAT_AUTHORING_CREATIVE_NUMERIC_V1,
            COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
            "combat_authoring_name_ir_v1",
            "combat_skillkit_numeric_ir_v1",
            "combat_skillkit_numeric_ir_v2",
            STORY_CONCEPT_SEARCH_V1,
            STORY_BLUEPRINT_V1,
            STORY_SCENE_SCRIPT_V1,
        }:
            return messages
        requested = response_contract_for(prompt.response_format)
        if not requested.strict or requested.json_schema is None:
            return messages

        result = list(messages)
        system_message = dict(result[0])
        system_message["content"] = (
            str(system_message["content"])
            + "\n\nAuthoritative JSON Schema for the root response:\n"
            + cls._json(dict(requested.json_schema))
        )
        result[0] = system_message
        return result

    @staticmethod
    def _approved_uncertainty() -> list[str]:
        from .grounding import ALLOWED_UNCERTAINTY_TEXTS

        return sorted(ALLOWED_UNCERTAINTY_TEXTS)

    @staticmethod
    def _approved_non_factual() -> list[str]:
        from .grounding import ALLOWED_NON_FACTUAL_TEXTS

        return sorted(ALLOWED_NON_FACTUAL_TEXTS)

    @classmethod
    def _provider_message(cls, message: ConversationMessage) -> dict[str, Any]:
        if message.role in {"system", "user"}:
            return {"role": message.role, "content": str(message.content)}
        if message.role == "assistant":
            if isinstance(message.content, str):
                return {"role": "assistant", "content": message.content}
            if isinstance(message.content, Mapping) and isinstance(
                message.content.get("tool_calls"), Sequence
            ):
                calls = []
                for call in message.content["tool_calls"]:
                    if not isinstance(call, Mapping):
                        raise ModelMalformedResponseError(
                            "Internal assistant tool call is malformed"
                        )
                    calls.append(
                        {
                            "id": call.get("id"),
                            "type": "function",
                            "function": {
                                "name": call.get("name"),
                                "arguments": cls._json(call.get("arguments", {})),
                            },
                        }
                    )
                return {"role": "assistant", "content": None, "tool_calls": calls}
            raise ModelMalformedResponseError("Internal assistant message is malformed")
        if not isinstance(message.content, Mapping):
            raise ModelMalformedResponseError("Internal tool observation is malformed")
        call_id = message.content.get("tool_call_id")
        if not isinstance(call_id, str) or not call_id:
            raise ModelMalformedResponseError("Internal tool observation has no call ID")
        observation = dict(message.content)
        observation.pop("tool_call_id", None)
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "content": cls._json(observation),
        }

    @staticmethod
    def _provider_tools(prompt: AgentPrompt) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": definition.name,
                    "description": definition.description,
                    "parameters": deepcopy(dict(definition.input_schema)),
                },
            }
            for definition in prompt.available_tools
        ]

    def _response_contract(self, prompt: AgentPrompt) -> NegotiatedResponseContract:
        """Negotiate an Agent requirement against the selected profile."""

        return negotiate_response_contract(
            response_contract_for(prompt.response_format),
            self.profile.capabilities,
        )

    @staticmethod
    def _parse_segments(text: str) -> tuple[GroundedResponseSegment, ...]:
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            raise ModelMalformedResponseError(
                "Provider final response is not valid grounded-response JSON",
                reason_code="INVALID_JSON",
            ) from None
        if not isinstance(document, Mapping):
            raise ModelMalformedResponseError(
                "Grounded response must be a JSON object",
                reason_code="WRONG_TOP_LEVEL_TYPE",
            ) from None
        if set(document) != {"segments"}:
            # WHY: 走到这里最常见的原因不是模型输出坏了，而是该 response_format
            # 没有注册进 _STRUCTURED_OBJECT_RESPONSE_NAMES，于是结构化契约被当成
            # grounded-response 解析，必然失败。只记录顶层键名（不记录取值），
            # 足以判断是「结构错配」而不是「内容不合规」。
            raise ModelMalformedResponseError(
                "Grounded response must contain only a segments array",
                reason_code="WRONG_TOP_LEVEL_TYPE",
                finalization_diagnostics={
                    "observed_top_level_keys": sorted(str(key) for key in document)[:12],
                    "expected_top_level_keys": ["segments"],
                },
            ) from None
        raw_segments = document.get("segments")
        if not isinstance(raw_segments, list) or not raw_segments:
            raise ModelMalformedResponseError(
                "Grounded response segments must be a non-empty array"
            )
        segments: list[GroundedResponseSegment] = []
        seen_ids: set[str] = set()
        for raw in raw_segments:
            if not isinstance(raw, Mapping) or set(raw) != {
                "segment_id",
                "kind",
                "text",
                "evidence_ids",
            }:
                raise ModelMalformedResponseError(
                    "Every grounded segment must use the exact segment schema"
                )
            raw_segment_id = raw.get("segment_id")
            segment_id = (
                str(raw_segment_id)
                if isinstance(raw_segment_id, int)
                and not isinstance(raw_segment_id, bool)
                else raw_segment_id
            )
            text_value = raw.get("text")
            evidence_ids = raw.get("evidence_ids")
            if (
                not isinstance(segment_id, str)
                or not segment_id
                or not segment_id.strip()
                or segment_id in seen_ids
            ):
                raise ModelMalformedResponseError(
                    "Grounded segment IDs must be unique non-empty strings"
                )
            if not isinstance(text_value, str) or not text_value.strip():
                raise ModelMalformedResponseError(
                    "Grounded segment text must be a non-empty string"
                )
            if (
                not isinstance(evidence_ids, list)
                or not all(isinstance(item, str) for item in evidence_ids)
                or len(evidence_ids) != len(set(evidence_ids))
                or not all(LiveLLMAdapter._valid_evidence_id(item) for item in evidence_ids)
            ):
                raise ModelMalformedResponseError(
                    "Grounded segment evidence IDs are malformed"
                )
            try:
                kind = SegmentKind(raw.get("kind"))
            except (TypeError, ValueError):
                raise ModelMalformedResponseError(
                    "Grounded segment kind is unsupported"
                ) from None
            seen_ids.add(segment_id)
            segments.append(
                GroundedResponseSegment(
                    segment_id,
                    kind,
                    text_value.strip(),
                    tuple(evidence_ids),
                )
            )
        return tuple(segments)

    @staticmethod
    def _unwrap_outer_json_fence(text: str) -> str:
        # Accept one outer fence that wraps the whole response. Always
        # parse the entire enclosed text, including everything after }.
        trimmed = text.strip(" \t\r\n\ufeff")
        opening, first_newline, rest = trimmed.partition("\n")
        body, last_newline, closing = rest.rpartition("\n")
        if (
            first_newline
            and last_newline
            and opening.rstrip(" \t\r").lower() in {"```", "```json"}
            and closing.strip(" \t\r") == "```"
        ):
            return body
        return trimmed

    @staticmethod
    def _repair_common_json_syntax_outside_strict(raw: str) -> str:
        """Repair only lossless LLM JSON formatting slips: raw control chars inside
        strings and trailing commas before } or ]. Never modifies values or keys."""
        out: list[str] = []
        in_string = False
        escaped = False
        length = len(raw)
        i = 0
        while i < length:
            ch = raw[i]
            if in_string:
                if escaped:
                    out.append(ch)
                    escaped = False
                elif ch == "\\":
                    out.append(ch)
                    escaped = True
                elif ch == '"':
                    out.append(ch)
                    in_string = False
                elif ch == "\n":
                    out.append("\\n")
                elif ch == "\r":
                    out.append("\\r")
                elif ch == "\t":
                    out.append("\\t")
                else:
                    out.append(ch)
            else:
                if ch == '"':
                    out.append(ch)
                    in_string = True
                elif ch == ",":
                    j = i + 1
                    while j < length and raw[j] in " \t\r\n":
                        j += 1
                    if j < length and raw[j] in "}]":
                        i += 1
                        continue
                    out.append(ch)
                else:
                    out.append(ch)
            i += 1
        return "".join(out)

    @classmethod
    def _try_recover_non_strict_json_object(cls, raw: str) -> Mapping[str, Any] | None:
        candidates: list[str] = [raw]
        fenced_blocks = re.findall(
            r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```",
            raw,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if len(fenced_blocks) == 1:
            candidates.append(fenced_blocks[0].strip())

        for candidate in candidates:
            repaired = cls._repair_common_json_syntax_outside_strict(candidate)
            for attempt in (candidate, repaired):
                try:
                    parsed = json.loads(attempt)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, Mapping):
                    return dict(parsed)

        # Fallback: one JSON object surrounded by brief prose (only when no
        # second object starts in the trailing text).
        first_brace = raw.find("{")
        if first_brace >= 0:
            repaired_slice = cls._repair_common_json_syntax_outside_strict(raw[first_brace:])
            decoder = json.JSONDecoder()
            for candidate in (raw[first_brace:], repaired_slice):
                try:
                    parsed, end_idx = decoder.raw_decode(candidate, 0)
                except json.JSONDecodeError:
                    continue
                trailing = candidate[end_idx:]
                if isinstance(parsed, Mapping) and "{" not in trailing:
                    return dict(parsed)
                recovered = cls._recover_concatenated_json_objects(decoder, candidate)
                if recovered is not None:
                    return recovered
        return None

    @staticmethod
    def _recover_concatenated_json_objects(
        decoder: json.JSONDecoder,
        candidate: str,
    ) -> dict[str, Any] | None:
        """Recover when a non-strict model emits back-to-back complete JSON objects."""

        objects: list[dict[str, Any]] = []
        pos = 0
        length = len(candidate)
        while pos < length:
            while pos < length and candidate[pos].isspace():
                pos += 1
            if pos >= length:
                break
            try:
                parsed, end_idx = decoder.raw_decode(candidate, pos)
            except json.JSONDecodeError:
                return None
            if not isinstance(parsed, Mapping):
                return None
            objects.append(dict(parsed))
            pos = end_idx
        if len(objects) < 2:
            return None
        for marker in ("character_naming", "concepts", "selected_concept_id", "proposal_version"):
            marked = [item for item in objects if marker in item]
            if len(marked) == 1:
                return marked[0]
        max_keys = max(len(item) for item in objects)
        richest = [item for item in objects if len(item) == max_keys]
        if len(richest) == 1:
            return richest[0]
        return None

    @staticmethod
    def _safe_json_parse_diagnostic(text: str, error: json.JSONDecodeError) -> str:
        trimmed = text.strip(" \t\r\n\ufeff")
        safe_msg = re.sub(r"[^A-Za-z0-9_]+", "_", error.msg.lower()).strip("_")[:48] or "decode_error"
        has_fence = "yes" if "```" in trimmed else "no"
        starts_brace = "yes" if trimmed.startswith("{") else "no"
        ends_brace = "yes" if trimmed.endswith("}") else "no"
        return (
            f"err={safe_msg},line={error.lineno},col={error.colno},"
            f"len={len(text)},fence={has_fence},starts_brace={starts_brace},ends_brace={ends_brace}"
        )

    @classmethod
    def _parse_structured_object(
        cls,
        text: str,
        *,
        diagnostics: bool = False,
        object_name: str = "CharacterDraft",
        strict_stage_b: bool = False,
        stage_b_duplicate_paths: list[str] | None = None,
    ) -> Mapping[str, Any]:
        unwrapped = cls._unwrap_outer_json_fence(text)
        try:
            if strict_stage_b:
                parsed = json.loads(
                    unwrapped,
                    object_pairs_hook=_StageBObjectPairs,
                    parse_float=Decimal,
                    parse_constant=cls._reject_stage_b_json_constant,
                )
                paths = stage_b_duplicate_paths if stage_b_duplicate_paths is not None else []
                document, _ = _resolve_stage_b_value(parsed, "", paths)
            else:
                document = json.loads(unwrapped)
        except json.JSONDecodeError as error:
            if not strict_stage_b:
                recovered = cls._try_recover_non_strict_json_object(unwrapped)
                if recovered is not None:
                    return recovered
            parse_diag = cls._safe_json_parse_diagnostic(text, error)
            if diagnostics:
                raised = cls._finalization_error(
                    text,
                    "FINALIZATION_INVALID_JSON",
                    object_name=object_name,
                )
                raised.parse_diagnostic = parse_diag
                raise raised from None
            if strict_stage_b and error.msg == "Extra data":
                raised = ModelMalformedResponseError(
                    "Stage B response contains content after the root JSON value",
                    reason_code="JSON_TRAILING_CONTENT",
                )
                raised.parse_diagnostic = parse_diag
                raise raised from None
            raised = ModelMalformedResponseError(
                f"Provider final response is not valid {object_name} JSON",
                reason_code="INVALID_JSON",
            )
            raised.parse_diagnostic = parse_diag
            raise raised from None
        except (InvalidOperation, RecursionError, ValueError):
            if not strict_stage_b:
                raise
            raise ModelMalformedResponseError(
                "Invalid Stage B JSON number or nesting depth", reason_code="INVALID_JSON",
            ) from None
        if not isinstance(document, Mapping):
            if diagnostics:
                raise cls._finalization_error(
                    unwrapped,
                    "FINALIZATION_WRONG_TOP_LEVEL",
                    document,
                    object_name=object_name,
                )
            raise ModelMalformedResponseError(
                f"{object_name} response must be a JSON object",
                reason_code="WRONG_TOP_LEVEL_TYPE",
            )
        return dict(document)

    @staticmethod
    def _reject_stage_b_json_constant(_value: str) -> Any:
        raise ModelMalformedResponseError(
            "Stage B response uses a non-finite JSON constant",
            reason_code="INVALID_JSON",
        )

    @staticmethod
    def _finalization_error(
        text: str,
        reason: str,
        document: Any = None,
        *,
        object_name: str = "CharacterDraft",
    ) -> ModelMalformedResponseError:
        content = text if isinstance(text, str) else ""
        top_level_type = "empty" if reason == "FINALIZATION_EMPTY" else "unknown"
        key_count = None
        known_keys: tuple[str, ...] = ()
        missing_required_keys: tuple[str, ...] = ()
        unknown_key_count = None
        if reason != "FINALIZATION_EMPTY":
            if isinstance(document, Mapping):
                top_level_type = "object"
                keys = {key for key in document if isinstance(key, str)}
                key_count = len(document)
                if object_name == "CharacterDraft":
                    schema_keys = set(CHARACTER_DRAFT_JSON_SCHEMA["properties"])
                    required = set(CHARACTER_DRAFT_JSON_SCHEMA["required"])
                    known_keys = tuple(sorted(keys & schema_keys))
                    missing_required_keys = tuple(sorted(required - keys))
                    unknown_key_count = len(keys - schema_keys)
            elif document is None:
                top_level_type = "null"
            elif isinstance(document, list):
                top_level_type = "array"
            elif isinstance(document, str):
                top_level_type = "string"
            elif isinstance(document, bool):
                top_level_type = "boolean"
            elif isinstance(document, (int, float)):
                top_level_type = "number"
        diagnostics = {
            "content_present": bool(content.strip()),
            "content_length": len(content),
            "json_parse_success": reason not in {
                "FINALIZATION_EMPTY",
                "FINALIZATION_INVALID_JSON",
            },
            "top_level_type": top_level_type,
            "key_count": key_count,
            "known_keys": known_keys,
            "missing_required_keys": missing_required_keys,
            "unknown_key_count": unknown_key_count,
            "contract_reason": reason,
        }
        message = {
            "FINALIZATION_EMPTY": "Provider returned neither tool calls nor assistant text",
            "FINALIZATION_INVALID_JSON": f"Provider final response is not valid {object_name} JSON",
            "FINALIZATION_WRONG_TOP_LEVEL": f"{object_name} response must be a JSON object",
        }[reason]
        return ModelMalformedResponseError(
            message, finalization_diagnostics=diagnostics
        )

    @staticmethod
    def _parse_skill_kit_object(text: str) -> Mapping[str, Any]:
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            raise ModelMalformedResponseError(
                "Provider final response is not valid Character SkillKit JSON"
            ) from None
        if not isinstance(document, Mapping):
            raise ModelMalformedResponseError(
                "Character SkillKit response must be a JSON object"
            )
        return dict(document)

    @staticmethod
    def _valid_evidence_id(value: str) -> bool:
        return bool(
            re.fullmatch(r"(?:character|runtime):[A-Za-z0-9_.:-]+", value)
            or re.fullmatch(
                r"lore:lore(?:_secret)?_[A-Za-z0-9]+:statement", value
            )
        )

    @staticmethod
    def _current_turn_lore_ids(
        messages: Sequence[ConversationMessage],
    ) -> tuple[str, ...]:
        last_user = max(
            (index for index, message in enumerate(messages) if message.role == "user"),
            default=-1,
        )
        lore_ids: list[str] = []
        for message in messages[last_user + 1 :]:
            if message.role != "tool" or not isinstance(message.content, Mapping):
                continue
            result = message.content.get("result")
            results = message.content.get("results")
            candidates = [result] if isinstance(result, Mapping) else []
            if isinstance(results, list):
                candidates.extend(item for item in results if isinstance(item, Mapping))
            for candidate in candidates:
                lore_id = candidate.get("lore_id")
                if isinstance(lore_id, str) and lore_id not in lore_ids:
                    lore_ids.append(lore_id)
        return tuple(lore_ids)

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def _log_audit(self, audit: ModelInvocationAudit | None) -> None:
        if audit is None:
            return
        self._logger.info(
            "live_llm_request provider=%s model=%s transport=%s response_contract=%s "
            "outcome=%s http_status=%s latency_ms=%.3f "
            "retries=%d finish_reason=%s tool_calls=%d input_tokens=%s "
            "output_tokens=%s total_tokens=%s cached_input_tokens=%s "
            "cache_miss_input_tokens=%s request_id=%s session_id=%s turn=%d",
            audit.provider,
            audit.model,
            audit.transport,
            audit.response_contract,
            audit.outcome,
            audit.attempts[-1].http_status if audit.attempts else None,
            audit.latency_ms,
            audit.retry_count,
            audit.finish_reason,
            audit.tool_call_count,
            audit.usage.input_tokens if audit.usage else None,
            audit.usage.output_tokens if audit.usage else None,
            audit.usage.total_tokens if audit.usage else None,
            audit.usage.cached_input_tokens if audit.usage else None,
            audit.usage.cache_miss_input_tokens if audit.usage else None,
            audit.provider_request_id,
            audit.session_id,
            audit.turn_number,
        )

    def _log_failure(
        self,
        prompt: AgentPrompt,
        outcome: str,
        latency_ms: float,
        retry_count: int,
        attempts: Sequence[ModelAttemptAudit] = (),
        *,
        reason_code: str | None = None,
        parse_diagnostic: str | None = None,
    ) -> None:
        latest_attempt = attempts[-1] if attempts else None
        usage = latest_attempt.usage if latest_attempt is not None else None
        try:
            contract = self._response_contract(prompt)
            contract_name = contract.name
            response_mode = contract.mode.value
        except ModelCapabilityError:
            contract_name = "unknown"
            response_mode = "unknown"
        finish_reason = (
            latest_attempt.finish_reason if latest_attempt is not None else None
        )
        if finish_reason not in {"stop", "tool_calls", "length", "content_filter", "null"}:
            finish_reason = "other" if finish_reason is not None else None
        safe_reason_code = (
            reason_code
            if isinstance(reason_code, str)
            and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", reason_code)
            and not re.search(r"authorization|bearer|api[_-]?key|secret|password|token", reason_code, re.IGNORECASE)
            else "UNKNOWN_FAILURE"
        )
        safe_parse_diag = (
            parse_diagnostic
            if isinstance(parse_diagnostic, str)
            and re.fullmatch(r"[A-Za-z0-9_.,=:-]{1,160}", parse_diagnostic)
            else None
        )
        self._logger.warning(
            "live_llm_request provider=%s model=%s transport=%s response_contract=%s "
            "response_mode=%s outcome=%s reason_code=%s http_status=%s "
            "latency_ms=%.3f retries=%d attempts=%d finish_reason=%s "
            "input_tokens=%s output_tokens=%s total_tokens=%s "
            "cached_input_tokens=%s cache_miss_input_tokens=%s request_id=%s "
            "session_id=%s turn=%d%s",
            self.provider,
            self.model,
            self.transport,
            contract_name,
            response_mode,
            outcome,
            safe_reason_code,
            latest_attempt.http_status if latest_attempt is not None else None,
            latency_ms,
            retry_count,
            len(attempts),
            finish_reason,
            usage.input_tokens if usage else None,
            usage.output_tokens if usage else None,
            usage.total_tokens if usage else None,
            usage.cached_input_tokens if usage else None,
            usage.cache_miss_input_tokens if usage else None,
            latest_attempt.provider_request_id if latest_attempt is not None else None,
            prompt.session_id,
            prompt.turn_number,
            f" parse_diag={safe_parse_diag}" if safe_parse_diag else "",
        )

    @staticmethod
    def _uses_character_v2_policy(prompt: AgentPrompt) -> bool:
        if prompt.reasoning_mode is not None:
            return True
        return prompt.timeout_retry_policy == "character_generation_v2"

    def _route_base_url(self) -> str | None:
        if self.route is not None:
            return self.route.base_url
        return None

    @staticmethod
    def _audit_route_metadata() -> RouteAuditMetadata | None:
        return current_route_audit_metadata()

    def _effective_audit_fields(self, prompt: AgentPrompt) -> dict[str, Any]:
        """Return the provider-effective controls used for audit metadata."""

        if self._uses_character_v2_policy(prompt):
            mode = normalize_character_generation_mode(
                prompt.reasoning_mode if prompt.reasoning_mode is not None else "balanced"
            )
            decision = resolve_character_generation_reasoning_decision(
                self.profile,
                self.model,
                prompt.invocation_purpose,
                mode,
                base_url=self._route_base_url(),
            )
            if decision is not None:
                return {
                    "effective_thinking_mode": decision.effective_thinking_mode,
                    "effective_reasoning_effort": decision.effective_reasoning_effort,
                }
        if (
            prompt.available_tools
            and self.profile.capabilities.thinking_mode_behavior
            is ThinkingModeBehavior.DISABLED
        ):
            return {
                "effective_thinking_mode": "disabled",
                "effective_reasoning_effort": None,
            }
        return {
            "effective_thinking_mode": None,
            "effective_reasoning_effort": None,
        }

    def _rate_limit_retry_delay(
        self,
        retry_count: int,
        error: ProviderClientError,
    ) -> float:
        if error.retry_after_seconds is not None:
            return error.retry_after_seconds
        ceiling = min(
            RATE_LIMIT_BACKOFF_BASE_SECONDS * (2 ** max(0, retry_count)),
            RATE_LIMIT_BACKOFF_CAP_SECONDS,
        )
        try:
            raw_fraction = (
                self._random_source()
                if self._random_source is not None
                else random.random()
            )
            fraction = float(raw_fraction)
        except Exception:  # noqa: BLE001 - jitter source must not break retries
            fraction = 0.5
        if not math.isfinite(fraction):
            fraction = 0.5
        fraction = min(1.0, max(0.0, fraction))
        jitter_ratio = RATE_LIMIT_BACKOFF_JITTER_MIN_RATIO + (
            1.0 - RATE_LIMIT_BACKOFF_JITTER_MIN_RATIO
        ) * fraction
        return ceiling * jitter_ratio

    def _raise_model_error(
        self,
        error: ProviderClientError,
        prompt: AgentPrompt,
        latency_ms: float,
        retry_count: int,
        attempts: Sequence[ModelAttemptAudit] = (),
        *,
        suggested_wait_seconds: float | None = None,
        retry_stop_reason: str | None = None,
        timeout_classification: str | None = None,
    ) -> None:
        rate_limit_category = (
            normalize_rate_limit_category(error.rate_limit_category)
            or RateLimitCategory.UNKNOWN_RATE_LIMIT.value
        )
        retry_after_seconds = error.retry_after_seconds
        suggested_wait = (
            suggested_wait_seconds
            if suggested_wait_seconds is not None
            else retry_after_seconds
        )
        effective_retry_stop_reason = retry_stop_reason
        if effective_retry_stop_reason is None and attempts:
            effective_retry_stop_reason = attempts[-1].retry_stop_reason
        effective_timeout_classification = timeout_classification
        if effective_timeout_classification is None and attempts:
            effective_timeout_classification = attempts[-1].timeout_classification
        if error.kind == "authentication":
            raised = ModelAuthenticationError(
                "Live LLM authentication failed; check configured credentials"
            )
        elif error.kind == "timeout":
            message = (
                "Live LLM request reached its full attempt timeout; automatic retry stopped"
                if effective_retry_stop_reason == "FULL_ATTEMPT_TIMEOUT"
                else "Live LLM request timed out after bounded retries"
            )
            raised = ModelTimeoutError(message)
        elif error.kind == "rate_limit":
            message_wait = (
                retry_after_seconds
                if retry_after_seconds is not None
                else suggested_wait
            )
            raised = ModelRateLimitError(
                rate_limit_error_message(
                    rate_limit_category,
                    retry_after_seconds=message_wait,
                ),
                rate_limit_category=rate_limit_category,
                retry_after_seconds=retry_after_seconds,
                suggested_wait_seconds=suggested_wait,
            )
        elif error.kind == "unavailable":
            raised = ModelUnavailableError("Live LLM provider is temporarily unavailable")
        elif error.kind == "context_limit":
            raised = ModelContextLimitError("Live LLM request exceeds the provider context limit")
        elif error.kind == "refusal":
            raised = ModelRefusalError("Live LLM provider refused the request")
        elif error.kind == "malformed_response":
            raised = ModelMalformedResponseError(
                "Live LLM provider response envelope is malformed",
                reason_code="PROVIDER_RESPONSE_ENVELOPE_INVALID",
            )
        else:
            raised = ModelProviderError("Live LLM provider request failed")
        raised.audit = self._failure_audit(
            prompt,
            error.kind,
            latency_ms,
            retry_count,
            None,
            str(raised),
            provider_status_code=error.status_code,
            provider_retryable=error.retryable,
            upstream_error_type=error.upstream_error_type,
            upstream_error_code=error.upstream_error_code,
            upstream_error_param=error.upstream_error_param,
            provider_request_id=error.provider_request_id,
            retry_after_seconds=retry_after_seconds,
            suggested_wait_seconds=suggested_wait,
            rate_limit_category=(
                rate_limit_category if error.kind == "rate_limit" else None
            ),
            attempts=attempts,
            timeout_classification=effective_timeout_classification,
            retry_stop_reason=effective_retry_stop_reason,
        )
        raise raised from None

    def _raise_reliability_error(
        self,
        prompt: AgentPrompt,
        outcome: str,
        latency_ms: float,
        retry_count: int,
        attempts: Sequence[ModelAttemptAudit] = (),
        *,
        retry_stop_reason: str | None = None,
    ) -> None:
        if outcome == "cancelled":
            raised = ModelCancelledError("Live LLM invocation was cancelled cooperatively")
        else:
            raised = ModelDeadlineExceededError("Live LLM invocation exceeded its absolute deadline")
        raised.audit = self._failure_audit(
            prompt,
            outcome,
            latency_ms,
            retry_count,
            None,
            str(raised),
            attempts=attempts,
            retry_stop_reason=retry_stop_reason,
        )
        raise raised from None

    def _failure_audit(
        self,
        prompt: AgentPrompt,
        outcome: str,
        latency_ms: float,
        retry_count: int,
        response: ProviderCompletion | None,
        error_message: str,
        *,
        provider_status_code: Any = None,
        provider_retryable: Any = None,
        upstream_error_type: Any = None,
        upstream_error_code: Any = None,
        upstream_error_param: Any = None,
        provider_request_id: Any = None,
        retry_after_seconds: Any = None,
        suggested_wait_seconds: Any = None,
        rate_limit_category: Any = None,
        attempts: Sequence[ModelAttemptAudit] = (),
        timeout_classification: str | None = None,
        retry_stop_reason: str | None = None,
    ) -> ModelInvocationAudit:
        """Build a provider-neutral failure audit from sanitized metadata only.

        Never includes raw model output, prompts, tool results, restricted
        lore, or player input; error_message carries only schema-shape or
        normalized transport details already safe for logs.
        """
        try:
            response_contract = self._response_contract(prompt).mode.value
        except ModelCapabilityError:
            response_contract = None
        progress = current_live_execution_progress()
        progress_snapshot = progress.snapshot() if progress is not None else None
        audit_policy = self._effective_audit_fields(prompt)
        route_metadata = self._audit_route_metadata()
        latest_attempt = attempts[-1] if attempts else None
        effective_timeout_classification = timeout_classification
        if effective_timeout_classification is None and latest_attempt is not None:
            effective_timeout_classification = latest_attempt.timeout_classification
        effective_retry_stop_reason = retry_stop_reason
        if effective_retry_stop_reason is None and latest_attempt is not None:
            effective_retry_stop_reason = latest_attempt.retry_stop_reason
        retry_wait_ms = (
            sum(float(item.retry_wait_ms or 0.0) for item in attempts)
            if attempts
            else None
        )
        return ModelInvocationAudit(
            session_id=prompt.session_id,
            turn_number=prompt.turn_number,
            provider=self.provider,
            model=self.model,
            outcome=outcome,
            latency_ms=latency_ms,
            retry_count=retry_count,
            finish_reason=response.finish_reason if response is not None else None,
            usage=response.usage if response is not None else None,
            provider_request_id=(
                response.request_id if response is not None else provider_request_id
            ),
            transport=self.transport,
            response_contract=response_contract,
            error_message=error_message,
            purpose=prompt.invocation_purpose,
            provider_status_code=provider_status_code,
            provider_retryable=provider_retryable,
            attempts=tuple(attempts),
            upstream_status=provider_status_code,
            upstream_error_type=upstream_error_type,
            upstream_error_code=upstream_error_code,
            upstream_error_param=upstream_error_param,
            retry_after_seconds=retry_after_seconds,
            suggested_wait_seconds=suggested_wait_seconds,
            rate_limit_category=rate_limit_category,
            logical_invocation_index=(
                progress_snapshot.logical_invocation_index
                if progress_snapshot is not None
                else None
            ),
            started_offset_ms=(
                progress_snapshot.logical_invocation_started_offset_ms
                if progress_snapshot is not None
                else None
            ),
            completed_offset_ms=(
                progress_snapshot.logical_invocation_started_offset_ms + latency_ms
                if progress_snapshot is not None
                and progress_snapshot.logical_invocation_started_offset_ms is not None
                else None
            ),
            remaining_budget_at_start_ms=(
                progress_snapshot.logical_invocation_remaining_budget_ms
                if progress_snapshot is not None
                else None
            ),
            attempts_started=(
                progress_snapshot.provider_attempts_started
                if progress_snapshot is not None
                else len(attempts)
            ),
            attempts_completed=(
                progress_snapshot.provider_attempts_completed
                if progress_snapshot is not None
                else len(attempts)
            ),
            effective_thinking_mode=audit_policy.get("effective_thinking_mode"),
            effective_reasoning_effort=audit_policy.get("effective_reasoning_effort"),
            effective_max_output_tokens=prompt.max_output_tokens,
            attempt_latency_ms=(
                latest_attempt.attempt_latency_ms
                if latest_attempt is not None
                else None
            ),
            retry_wait_ms=retry_wait_ms,
            time_to_first_token_ms=None,
            provider_queue_ms=None,
            timeout_classification=effective_timeout_classification,
            retry_stop_reason=effective_retry_stop_reason,
            logical_stage=route_metadata.logical_stage if route_metadata else None,
            route_role=route_metadata.route_role if route_metadata else None,
            failover_trigger=route_metadata.failover_trigger if route_metadata else None,
            failover_count=route_metadata.failover_count if route_metadata else None,
            original_provider=route_metadata.original_provider if route_metadata else None,
            original_model=route_metadata.original_model if route_metadata else None,
            attempt_index=(
                (progress_snapshot.logical_invocation_index if progress_snapshot is not None else None)
                or len(attempts)
                or 1
            ),
            resumed_from_checkpoint=(
                route_metadata.resumed_from_checkpoint if route_metadata else None
            ),
        )
