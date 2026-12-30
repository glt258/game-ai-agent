from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from agents.errors import (
    AgentError,
    AgentExecutionError,
    AgentToolError,
    FinalizationContextFailureReason,
    ModelAuthenticationError,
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
    ProviderCooldownActiveError,
    ProviderFailoverConfirmationRequiredError,
    ProviderFailoverFailedError,
)
from agents.models import ModelInvocationAudit, sanitize_contract_diagnostics
from agents.provider_failover import trigger_label
from agents.rate_limits import (
    RateLimitCategory,
    is_non_retryable_rate_limit_category,
    normalize_rate_limit_category,
    parse_retry_after,
    rate_limit_error_message,
)
from agents.reliability import ProviderAttemptAuditError, current_generation_phase
from character_intelligence.draft_errors import CharacterDraftMappingError
from character_intelligence.draft_proposal_v1 import CharacterDraftProposalError
from character_intelligence.finalization_input import FinalizationInputError
from character_intelligence.naming_design import NamingDesignError
from character_intelligence.planner.character_concept_v2 import CharacterConceptV2Error
from character_intelligence.planner.character_generation_spec import (
    GenerationSpecFreezeError,
    GenerationSpecValidationReason,
)
from character_intelligence.planner.character_planner_v2 import CharacterPlannerV1Error
from character_intelligence.planner.decision_metadata import DecisionMetadataError
from persistence.errors import (
    CharacterDraftProposalNotFoundError,
    CharacterDraftProposalRevisionConflictError,
    CharacterRevisionConflictError,
    CharacterSkillPersistenceConflictError,
    PersistenceCommitAppliedError,
    PersistenceContractUnsupportedError,
    PersistenceIntegrityError,
    PersistenceRecordNotFoundError,
    PersistenceWriteConflictError,
)

from .generation_diagnostics import (
    GenerationFailureDiagnostic,
    ProviderCallStatus,
    build_generation_failure_diagnostic,
    log_generation_failure,
    provider_audit_reference,
)

_SAFE_REASON_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")
_SENSITIVE_REASON_TEXT = re.compile(
    r"(?:authorization|bearer|api[_-]?key|secret|password|token)", re.IGNORECASE
)


class WebApplicationError(Exception):
    """Safe error crossing the Web application seam."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int,
        stage: str,
        retryable: bool,
        details: dict[str, Any] | None = None,
        model_invocations: Sequence[ModelInvocationAudit] = (),
        context_failure_reason: str | None = None,
        failure_diagnostic: GenerationFailureDiagnostic | None = None,
    ) -> None:
        super().__init__()
        self.code = code
        self.message = message
        self.status_code = status_code
        self.stage = stage
        self.retryable = retryable
        self.details = dict(details or {})
        self.model_invocations = tuple(model_invocations)
        self.context_failure_reason = context_failure_reason
        self.failure_diagnostic = failure_diagnostic


def model_invocations_from_error(error: BaseException) -> tuple[ModelInvocationAudit, ...]:
    values: list[ModelInvocationAudit] = []
    attached = getattr(error, "model_invocations", ())
    if isinstance(attached, Sequence) and not isinstance(attached, (str, bytes)):
        values.extend(item for item in attached if isinstance(item, ModelInvocationAudit))
    audit = getattr(error, "audit", None)
    if isinstance(audit, ModelInvocationAudit) and audit not in values:
        values.append(audit)
    return tuple(values)


def _provider_details(audits: Sequence[ModelInvocationAudit]) -> dict[str, Any]:
    if not audits:
        return {}
    latest = audits[-1]
    details: dict[str, Any] = {}
    if latest.provider:
        details["provider"] = latest.provider
    if latest.model:
        details["model"] = latest.model
    return details


def _provider_failure_details(
    audits: Sequence[ModelInvocationAudit],
) -> dict[str, Any]:
    details = _provider_details(audits)
    if not audits:
        return details
    latest = audits[-1]
    details.update(
        {
            "upstream_status": latest.upstream_status,
            "upstream_error_type": latest.upstream_error_type,
            "upstream_error_code": latest.upstream_error_code,
            "upstream_error_param": latest.upstream_error_param,
            "provider_error_type": latest.upstream_error_type,
            "provider_error_code": latest.upstream_error_code,
            "provider_request_id": latest.provider_request_id,
            "provider_status_code": latest.provider_status_code,
            "provider_retryable": latest.provider_retryable,
            "attempt_count": len(latest.attempts) if latest.attempts else None,
            "retry_count": latest.retry_count,
            "rate_limit_category": latest.rate_limit_category,
            "retry_after_seconds": latest.retry_after_seconds,
            "suggested_wait_seconds": latest.suggested_wait_seconds,
            "timeout_classification": latest.timeout_classification,
            "retry_stop_reason": latest.retry_stop_reason,
            "effective_thinking_mode": latest.effective_thinking_mode,
            "effective_reasoning_effort": latest.effective_reasoning_effort,
            "effective_max_output_tokens": latest.effective_max_output_tokens,
            "attempt_latency_ms": latest.attempt_latency_ms,
            "retry_wait_ms": latest.retry_wait_ms,
            "reasoning_tokens": (
                latest.usage.reasoning_tokens if latest.usage is not None else None
            ),
            "visible_output_tokens": (
                latest.usage.visible_output_tokens if latest.usage is not None else None
            ),
            "route_role": latest.route_role,
            "failover_trigger": latest.failover_trigger,
            "failover_count": latest.failover_count,
            "original_provider": latest.original_provider,
            "original_model": latest.original_model,
            "logical_stage": latest.logical_stage,
            "resumed_from_checkpoint": latest.resumed_from_checkpoint,
        }
    )
    return details


def _finalization_details(error: BaseException) -> dict[str, Any]:
    diagnostic = getattr(error, "finalization_diagnostics", None)
    if not isinstance(diagnostic, dict):
        return {}
    allowed = {
        "content_present",
        "content_length",
        "json_parse_success",
        "top_level_type",
        "key_count",
        "known_keys",
        "missing_required_keys",
        "unknown_key_count",
        "contract_reason",
    }
    result = {key: diagnostic[key] for key in allowed if key in diagnostic}
    for key in ("known_keys", "missing_required_keys"):
        if isinstance(result.get(key), tuple):
            result[key] = list(result[key])
    return result


def _concept_contract_details(
    error: CharacterConceptV2Error,
    audits: Sequence[ModelInvocationAudit],
) -> dict[str, Any] | None:
    raw = getattr(error, "contract_diagnostics", None)
    if not isinstance(raw, dict) and audits:
        raw = audits[-1].contract_diagnostics
    sanitized = sanitize_contract_diagnostics(raw)
    if sanitized is None:
        return None
    result: dict[str, Any] = {}
    for key, value in sanitized.items():
        if isinstance(value, tuple):
            result[key] = list(value)
        elif hasattr(value, "items"):
            result[key] = dict(value)
        else:
            result[key] = value
    if error.failed_phase and not result.get("stage"):
        result["stage"] = error.failed_phase
    if audits and audits[-1].response_contract and not result.get("response_mode"):
        result["response_mode"] = audits[-1].response_contract
    return result


def _action_termination_details(error: BaseException) -> dict[str, Any]:
    diagnostic = getattr(error, "action_termination_diagnostics", None)
    to_dict = getattr(diagnostic, "to_dict", None)
    if not callable(to_dict):
        return {}
    value = to_dict()
    return value if isinstance(value, dict) else {}


def map_generation_exception(error: BaseException) -> WebApplicationError:
    """Map a generation failure and retain a safe, content-free diagnostic."""

    mapped = _map_generation_exception(error)
    return attach_failure_diagnostic(mapped, error)


def attach_failure_diagnostic(
    mapped: WebApplicationError,
    error: BaseException,
    *,
    failed_phase: str | None = None,
    provider_call_status: ProviderCallStatus | None = None,
) -> WebApplicationError:
    """Attach one internal diagnostic without changing the mapped failure contract."""

    if mapped.failure_diagnostic is not None:
        return mapped
    audits = model_invocations_from_error(error)
    raw_parse_shape = mapped.details.get("parse_shape")
    existing_phase = mapped.details.get("failure_phase")
    if failed_phase is None and isinstance(existing_phase, str) and existing_phase:
        failed_phase = existing_phase
    diagnostic = build_generation_failure_diagnostic(
        error,
        reason_code=_diagnostic_reason_code(error, mapped),
        audit_reference=_provider_attempt_reference(audits),
        model_invocations=audits,
        failed_phase=failed_phase,
        provider_call_status=provider_call_status,
        parse_shape=raw_parse_shape if isinstance(raw_parse_shape, str) else None,
    )
    log_generation_failure(diagnostic)
    mapped.details.update(diagnostic.to_error_details())
    mapped.details.setdefault("reason_code", diagnostic.reason_code)
    mapped.failure_diagnostic = diagnostic
    return mapped


def _diagnostic_reason_code(
    error: BaseException,
    mapped: WebApplicationError,
) -> str:
    existing_reason = mapped.details.get("reason_code")
    safe_existing_reasons = {
        "OUTPUT_TOKEN_BUDGET_EXCEEDED",
        "OUTPUT_TRUNCATED",
        "REASONING_BUDGET_EXHAUSTED",
    }
    if (
        isinstance(existing_reason, str)
        and _SAFE_REASON_CODE.fullmatch(existing_reason)
        and (
            existing_reason in safe_existing_reasons
            or not _SENSITIVE_REASON_TEXT.search(existing_reason)
        )
    ):
        return existing_reason
    if isinstance(error, CharacterPlannerV1Error):
        return "planner_response_contract_invalid"
    if isinstance(error, ModelMalformedResponseError):
        return "model_response_invalid"
    if isinstance(error, ProviderAttemptAuditError):
        return error.reason_code
    if mapped.code == "INTERNAL_ERROR":
        return "unhandled_generation_exception"
    if mapped.code.startswith("PROVIDER_"):
        return "provider_failure"
    return mapped.code.lower()


def _map_generation_exception(error: BaseException) -> WebApplicationError:
    """Map domain/provider failures without copying exception text."""

    audits = model_invocations_from_error(error)
    details = _provider_details(audits)
    if isinstance(error, ProviderAttemptAuditError):
        return WebApplicationError(
            "LIVE_ACCEPTANCE_AUDIT_FAILED",
            "A Provider attempt occurred, but its safe audit could not be completed.",
            status_code=503,
            stage="acceptance_audit",
            retryable=False,
            details={"reason_code": error.reason_code},
            model_invocations=audits,
        )
    if isinstance(error, ProviderFailoverConfirmationRequiredError):
        failure_details = dict(details)
        failure_details.update(
            {
                "reason_code": "FALLBACK_CONFIRMATION_REQUIRED",
                "failure_phase": error.failed_stage,
                "failover_trigger": error.trigger,
                "failover_trigger_label": trigger_label(error.trigger),
                "primary_provider": error.primary_provider,
                "primary_model": error.primary_model,
                "fallback_provider": error.fallback_provider,
                "fallback_model": error.fallback_model,
                "primary_failure_code": error.primary_failure_code,
                "checkpoint_stage": error.checkpoint_stage,
                "fallback_confirmation_required": True,
                "fallback_called": False,
            }
        )
        return WebApplicationError(
            "FALLBACK_CONFIRMATION_REQUIRED",
            str(error)
            or "主模型失败；等待你确认是否使用备用模型继续。系统未自动调用备用模型。",
            status_code=409,
            stage=error.failed_stage,
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ProviderFailoverFailedError):
        failure_details = _provider_failure_details(audits)
        failure_details.update(
            {
                "reason_code": "PROVIDER_FAILOVER_FAILED",
                "failure_phase": error.failed_stage,
                "failover_trigger": error.trigger,
                "failover_trigger_label": trigger_label(error.trigger),
                "primary_provider": error.primary_provider,
                "primary_model": error.primary_model,
                "fallback_provider": error.fallback_provider,
                "fallback_model": error.fallback_model,
                "primary_failure_code": error.primary_failure_code,
                "fallback_failure_code": error.fallback_failure_code,
                "failover_count": 1,
            }
        )
        message = (
            f"主模型失败（{trigger_label(error.trigger)}），切换备用模型后仍失败"
            f"（{trigger_label(error.fallback_failure_code)}）。"
            "系统已停止，不会继续重试或循环切换。"
        )
        return WebApplicationError(
            "PROVIDER_FAILOVER_FAILED",
            message,
            status_code=502,
            stage=error.failed_stage,
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ProviderCooldownActiveError):
        failure_details = dict(details)
        failure_details.update(
            {
                "reason_code": "PROVIDER_COOLDOWN_ACTIVE",
                "cooldown_trigger": error.trigger,
                "cooldown_trigger_label": trigger_label(error.trigger),
                "cooldown_remaining_seconds": error.remaining_seconds,
                "provider": error.provider,
                "model": error.model,
            }
        )
        return WebApplicationError(
            "PROVIDER_COOLDOWN_ACTIVE",
            str(error)
            or "主模型处于短期故障冷却中；系统没有自动重复调用主模型。",
            status_code=503,
            stage="provider",
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ModelAuthenticationError):
        return WebApplicationError(
            "PROVIDER_AUTHENTICATION_FAILED",
            "Configured model provider authentication failed.",
            status_code=502,
            stage="provider",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, ModelTimeoutError):
        failure_details = _provider_failure_details(audits)
        latest = audits[-1] if audits else None
        retry_stop_reason = latest.retry_stop_reason if latest is not None else None
        timeout_classification = (
            latest.timeout_classification if latest is not None else None
        )
        message = "The model provider timed out after bounded retries."
        if retry_stop_reason == "FULL_ATTEMPT_TIMEOUT":
            message = (
                "模型请求已达到单次等待上限后超时；为避免重复付费调用，"
                "本次没有自动重试。你可以稍后手动重新尝试。"
            )
            if timeout_classification == "READ_TIMEOUT" and latest and latest.attempts:
                attempt = latest.attempts[-1]
                if attempt.effective_attempt_timeout_ms and attempt.latency_ms is not None:
                    message = (
                        f"读取模型响应超时，已等待 {attempt.latency_ms / 1000:.1f} 秒"
                        f"（本次请求上限 {attempt.effective_attempt_timeout_ms / 1000:g} 秒）。"
                        "为避免重复计费，本次没有自动重试。可在模型设置中检查备用路由或更换模型。"
                    )
        elif retry_stop_reason == "INSUFFICIENT_REMAINING_BUDGET":
            message = "模型请求超时且剩余执行预算不足，本次已停止重试。"
        elif retry_stop_reason == "NON_RECOVERABLE_PROVIDER_ERROR":
            message = "模型服务返回不可恢复的超时错误，本次没有自动重试。"
        failure_details.update(
            {
                "timeout_classification": timeout_classification,
                "retry_stop_reason": retry_stop_reason,
            }
        )
        return WebApplicationError(
            "PROVIDER_TIMEOUT",
            message,
            status_code=504,
            stage="provider",
            retryable=True,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ModelRateLimitError):
        failure_details = _provider_failure_details(audits)
        latest = audits[-1] if audits else None
        category = normalize_rate_limit_category(
            getattr(latest, "rate_limit_category", None)
            or getattr(error, "rate_limit_category", None)
        ) or RateLimitCategory.UNKNOWN_RATE_LIMIT.value
        retry_after = (
            latest.retry_after_seconds
            if latest is not None and latest.retry_after_seconds is not None
            else parse_retry_after(getattr(error, "retry_after_seconds", None))
        )
        suggested_wait = (
            latest.suggested_wait_seconds
            if latest is not None and latest.suggested_wait_seconds is not None
            else parse_retry_after(getattr(error, "suggested_wait_seconds", None))
        )
        if suggested_wait is None:
            suggested_wait = retry_after
        failure_details.update(
            {
                "rate_limit_category": category,
                "retry_after_seconds": retry_after,
                "suggested_wait_seconds": suggested_wait,
            }
        )
        if latest is not None and latest.provider and not failure_details.get("provider"):
            failure_details["provider"] = latest.provider
        if latest is not None and latest.model and not failure_details.get("model"):
            failure_details["model"] = latest.model
        message = rate_limit_error_message(
            category,
            retry_after_seconds=(
                retry_after if retry_after is not None else suggested_wait
            ),
        )
        return WebApplicationError(
            "PROVIDER_RATE_LIMITED",
            message,
            status_code=503,
            stage="provider",
            retryable=not is_non_retryable_rate_limit_category(category),
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ModelCancelledError):
        return WebApplicationError(
            "PROVIDER_CANCELLED",
            "The live model invocation was cancelled.",
            status_code=499,
            stage="provider",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, ModelDeadlineExceededError):
        return WebApplicationError(
            "PROVIDER_DEADLINE_EXCEEDED",
            "The live model invocation exceeded its operation deadline.",
            status_code=504,
            stage="provider",
            retryable=True,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, ModelOutputTruncatedError):
        failure_details = dict(details)
        latest = audits[-1] if audits else None
        stage_name = (
            current_generation_phase()
            or getattr(error, "phase", None)
            or _stage_from_response_format(
                getattr(error, "response_format", None)
                or (latest.response_contract if latest is not None else None)
            )
            or "generation"
        )
        budget = getattr(error, "output_token_budget", None)
        if budget is None and latest is not None:
            budget = latest.effective_max_output_tokens
        if latest is not None and latest.purpose:
            failure_details.setdefault("invocation_purpose", latest.purpose)
        if getattr(error, "response_format", None):
            failure_details["response_contract"] = error.response_format
        if isinstance(error, ModelReasoningBudgetExhaustedError):
            reasoning_tokens = getattr(error, "reasoning_tokens", None)
            visible_tokens = getattr(error, "visible_output_tokens", 0)
            if reasoning_tokens is None and latest is not None and latest.usage is not None:
                reasoning_tokens = latest.usage.reasoning_tokens
            if latest is not None and latest.usage is not None:
                visible_tokens = latest.usage.visible_output_tokens
            failure_details.update(
                {
                    "reason_code": "REASONING_BUDGET_EXHAUSTED",
                    "failure_phase": stage_name,
                    "output_token_budget": budget,
                    "finish_reason": "length",
                    "reasoning_tokens": reasoning_tokens,
                    "visible_output_tokens": visible_tokens,
                    "reasoning_dominant_truncation": False,
                }
            )
            return WebApplicationError(
                "REASONING_BUDGET_EXHAUSTED",
                "模型将本次输出预算全部用于内部推理，尚未生成可用正文。"
                "建议切换支持推理控制的模型，或调整生成模式后重新执行。",
                status_code=502,
                stage=stage_name,
                retryable=False,
                details=failure_details,
                model_invocations=audits,
            )
        failure_details.update(
            {
                "reason_code": "OUTPUT_TOKEN_BUDGET_EXCEEDED",
                "failure_phase": stage_name,
                "output_token_budget": budget,
                "finish_reason": getattr(error, "finish_reason", "length") or "length",
                "reasoning_tokens": getattr(error, "reasoning_tokens", None),
                "visible_output_tokens": getattr(error, "visible_output_tokens", None),
                "reasoning_dominant_truncation": bool(
                    getattr(error, "reasoning_dominant_truncation", False)
                ),
            }
        )
        if failure_details["reasoning_tokens"] is None and latest is not None and latest.usage is not None:
            failure_details["reasoning_tokens"] = latest.usage.reasoning_tokens
        if failure_details["visible_output_tokens"] is None and latest is not None and latest.usage is not None:
            failure_details["visible_output_tokens"] = latest.usage.visible_output_tokens
        budget_text = (
            f"当前配置的输出预算为 {budget} tokens"
            if isinstance(budget, int) and budget > 0
            else "当前阶段未配置额外输出预算上限"
        )
        dominant_note = (
            "内部推理占用了大部分输出预算但仍产生了部分正文。"
            if failure_details["reasoning_dominant_truncation"]
            else ""
        )
        return WebApplicationError(
            "OUTPUT_TOKEN_BUDGET_EXCEEDED",
            f"模型在阶段「{stage_name}」达到输出上限（finish_reason=length）；"
            f"{budget_text}。{dominant_note}系统没有自动扩大预算或补写缺失内容。",
            status_code=502,
            stage=stage_name,
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ModelUnavailableError):
        return WebApplicationError(
            "PROVIDER_UNAVAILABLE",
            "The configured model provider is temporarily unavailable.",
            status_code=503,
            stage="provider",
            retryable=True,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, ModelContextLimitError):
        return WebApplicationError(
            "MODEL_CONTEXT_LIMIT_EXCEEDED",
            "The model context limit was exceeded.",
            status_code=413,
            stage="provider",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, ModelRefusalError):
        return WebApplicationError(
            "MODEL_REFUSED_REQUEST",
            "The model refused the request under its safety policy.",
            status_code=502,
            stage="provider",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, ModelConfigurationError):
        return WebApplicationError(
            "MODEL_CONFIGURATION_INVALID",
            "The configured model runtime is not available.",
            status_code=503,
            stage="provider",
            retryable=False,
            details={},
            model_invocations=audits,
        )
    if isinstance(error, ModelCapabilityError):
        return WebApplicationError(
            "MODEL_CAPABILITY_UNAVAILABLE",
            "The configured model runtime cannot satisfy this request.",
            status_code=503,
            stage="provider",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    if (
        isinstance(error, ModelMalformedResponseError)
        and getattr(error, "reason", None) == "context_construction_failed"
    ):
        failure_details = dict(details)
        failure_details["reason_code"] = "context_construction_failed"
        failure_details["model_invocation_count"] = len(audits)
        return WebApplicationError(
            "GENERATION_CONTEXT_FAILED",
            "Character generation context could not be constructed safely.",
            status_code=502,
            stage=getattr(error, "phase", "finalization_context"),
            retryable=False,
            details=failure_details,
            model_invocations=audits,
            context_failure_reason=(
                error.context_failure_reason.value
                if isinstance(
                    getattr(error, "context_failure_reason", None),
                    FinalizationContextFailureReason,
                )
                else None
            ),
        )
    if isinstance(error, ModelMalformedResponseError):
        failure_details = dict(details)
        finalization = _finalization_details(error)
        if finalization:
            failure_details["finalization"] = finalization
        response_format = getattr(error, "response_format", None)
        if isinstance(response_format, str) and response_format:
            failure_details["response_contract"] = response_format
            if audits and audits[-1].response_contract:
                failure_details["response_mode"] = audits[-1].response_contract
        if getattr(error, "phase", None) == "action_termination":
            action_termination = _action_termination_details(error)
            if action_termination:
                failure_details["action_termination"] = action_termination
        return WebApplicationError(
            "MODEL_RESPONSE_INVALID",
            "The model returned a response that did not satisfy the runtime contract.",
            status_code=502,
            stage=getattr(error, "phase", None) or "generation",
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, CharacterConceptV2Error):
        failure_details = dict(details)
        failure_details["reason_code"] = error.reason_code
        if error.field_path:
            failure_details["field_path"] = error.field_path
        contract_diag = _concept_contract_details(error, audits)
        if contract_diag is not None:
            failure_details["contract_diagnostics"] = contract_diag
            if contract_diag.get("missing_required_keys"):
                failure_details["missing_fields"] = list(contract_diag["missing_required_keys"])
            if contract_diag.get("extra_fields"):
                failure_details["extra_fields"] = list(contract_diag["extra_fields"])
        if error.response_format:
            failure_details["response_contract"] = error.response_format
            response_mode = (
                (audits[-1].response_contract if audits else None)
                or (contract_diag.get("response_mode") if contract_diag else None)
            )
            if response_mode:
                failure_details["response_mode"] = response_mode
            return WebApplicationError(
                "MODEL_RESPONSE_INVALID",
                "The model returned a response that did not satisfy the concept contract.",
                status_code=502,
                stage=(
                    error.failed_phase
                    or current_generation_phase()
                    or "concept_search"
                ),
                retryable=False,
                details=failure_details,
                model_invocations=audits,
            )
        return WebApplicationError(
            "CONCEPT_CONTRACT_INVALID",
            "The supplied concept seed or candidate set did not satisfy the concept contract.",
            status_code=422,
            stage=(
                error.failed_phase
                or current_generation_phase()
                or "concept_search"
            ),
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, DecisionMetadataError):
        return WebApplicationError(
            "DECISION_RESOLUTION_INVALID",
            "Character direction resolution did not satisfy the runtime contract.",
            status_code=422,
            stage=current_generation_phase() or "resolution",
            retryable=False,
            details={**details, "reason_code": "decision_metadata_invalid"},
            model_invocations=audits,
        )
    if isinstance(error, GenerationSpecFreezeError):
        conflict = error.reason in {
            GenerationSpecValidationReason.HARD_FORBIDDEN_CONFLICT,
            GenerationSpecValidationReason.CANON_CONFLICT,
        }
        return WebApplicationError(
            "GENERATION_SPEC_CONFLICT" if conflict else "GENERATION_SPEC_FREEZE_FAILED",
            (
                "Character design constraints conflict with each other or with Canon."
                if conflict
                else "Character generation specification could not be frozen safely."
            ),
            status_code=422 if conflict else 502,
            stage="spec_freeze",
            retryable=False,
            details={**details, "reason_code": error.reason.value},
            model_invocations=audits,
        )
    if isinstance(error, FinalizationInputError):
        return WebApplicationError(
            "FINALIZATION_INPUT_INVALID",
            "Character generation finalization input could not be constructed safely.",
            status_code=502,
            stage="finalization_input",
            retryable=False,
            details={**details, "reason_code": error.reason.value},
            model_invocations=audits,
        )
    if isinstance(error, NamingDesignError):
        return WebApplicationError(
            "MODEL_RESPONSE_INVALID",
            "The character naming proposal did not satisfy the runtime contract.",
            status_code=502,
            stage="planner.naming",
            retryable=False,
            details={
                **details,
                "reason_code": error.reason_code,
                "field_path": error.field_path,
                "validation_stage": "naming",
                "validation_rule_id": error.validation_rule_id,
            },
            model_invocations=audits,
        )
    if isinstance(error, CharacterDraftProposalError):
        return WebApplicationError(
            "CHARACTER_PROPOSAL_CONTRACT_INVALID",
            "The character draft proposal did not satisfy the runtime contract.",
            status_code=502,
            stage=current_generation_phase() or "generation",
            retryable=False,
            details={
                **details,
                "reason_code": error.reason_code,
                "field_path": error.field_path,
            },
            model_invocations=audits,
        )
    if isinstance(error, CharacterPlannerV1Error):
        failure_details = dict(details)
        failure_details["reason_code"] = error.reason_code
        failure_details["response_contract"] = "character_planner_proposal"
        if error.field_path:
            failure_details["field_path"] = error.field_path
        if error.validation_stage:
            failure_details["validation_stage"] = error.validation_stage
        if error.validation_rule_id:
            failure_details["validation_rule_id"] = error.validation_rule_id
        if audits and audits[-1].response_contract:
            failure_details["response_mode"] = audits[-1].response_contract
        return WebApplicationError(
            "MODEL_RESPONSE_INVALID",
            "The model returned a response that did not satisfy the runtime contract.",
            status_code=502,
            stage="planner.naming" if error.validation_stage == "naming" else "planner",
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, ModelProviderError):
        provider_retryable = audits[-1].provider_retryable if audits else None
        # `retryable` is the Web/UI automatic-action policy. The nullable
        # `provider_retryable` detail remains the upstream fact and must not
        # turn UNKNOWN into a claimed provider-side false.
        return WebApplicationError(
            "PROVIDER_FAILURE",
            "模型服务调用失败，请稍后重试。",
            status_code=502,
            stage="generation_provider_invocation",
            retryable=provider_retryable if isinstance(provider_retryable, bool) else False,
            details=_provider_failure_details(audits),
            model_invocations=audits,
        )
    if isinstance(error, AgentToolError):
        return WebApplicationError(
            "AUTHORING_TOOL_REJECTED",
            "The authoring tool contract rejected the generation request.",
            status_code=502,
            stage="retrieval",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    if isinstance(error, AgentExecutionError):
        reason = getattr(error, "reason", None)
        code = {
            "tool_round_limit_exhausted": "GENERATION_EXHAUSTED",
            "invalid_termination_signal": "MODEL_TERMINATION_INVALID",
            "context_construction_failed": "GENERATION_CONTEXT_FAILED",
        }.get(reason, "GENERATION_NOT_COMPLETED")
        failure_details = dict(details)
        failure_details["reason_code"] = reason or "generation_execution_failed"
        failure_details["model_invocation_count"] = len(audits)
        if getattr(error, "phase", None) == "action_termination":
            action_termination = _action_termination_details(error)
            if action_termination:
                failure_details["action_termination"] = action_termination
        recovery = getattr(error, "contract_recovery", None)
        recovery_status = getattr(recovery, "status", None)
        if isinstance(recovery_status, str):
            failure_details["contract_recovery_status"] = recovery_status
        return WebApplicationError(
            code,
            "Character generation did not complete safely.",
            status_code=502,
            stage=getattr(error, "phase", "generation"),
            retryable=False,
            details=failure_details,
            model_invocations=audits,
        )
    if isinstance(error, AgentError):
        return WebApplicationError(
            "AGENT_FAILURE",
            "The character authoring agent failed safely.",
            status_code=502,
            stage="generation",
            retryable=False,
            details=details,
            model_invocations=audits,
        )
    return WebApplicationError(
        "INTERNAL_ERROR",
        "The Web application could not complete the request.",
        status_code=500,
        stage="web",
        retryable=False,
        details={},
        model_invocations=audits,
    )


def _stage_from_response_format(response_format: Any) -> str | None:
    mapping = {
        "character_concept_search": "concept_search",
        "character_concept_selection": "selector",
        "character_planner_proposal": "planner",
        "character_draft_proposal_v1": "generator",
        "character_draft": "generator",
        "character_draft_recovery": "generator",
    }
    return mapping.get(response_format) if isinstance(response_format, str) else None


def _provider_attempt_reference(
    audits: Sequence[ModelInvocationAudit],
) -> str | None:
    if not audits:
        return None
    latest = audits[-1]
    invocation_index = latest.logical_invocation_index or latest.turn_number
    if invocation_index < 1:
        return None
    return provider_audit_reference(latest.session_id, invocation_index)


def map_validation_exception(error: BaseException) -> WebApplicationError:
    """Map edited-draft parsing/context failures without copying exception text."""

    if isinstance(error, (ModelMalformedResponseError, CharacterDraftMappingError)):
        return WebApplicationError(
            "DRAFT_CONTRACT_INVALID",
            "The edited draft does not satisfy the CharacterDraft contract.",
            status_code=422,
            stage="validation",
            retryable=False,
        )
    if isinstance(error, (TypeError, ValueError)):
        return WebApplicationError(
            "VALIDATION_CONTEXT_INVALID",
            "The validation context could not be constructed.",
            status_code=422,
            stage="validation",
            retryable=False,
        )
    return WebApplicationError(
        "VALIDATION_RUNTIME_ERROR",
        "Character validation could not complete safely.",
        status_code=500,
        stage="validation",
        retryable=False,
    )


def map_persistence_exception(error: BaseException) -> WebApplicationError:
    """Map persistence failures to safe Saved Character HTTP errors."""

    if isinstance(error, PersistenceCommitAppliedError):
        return WebApplicationError(
            "PERSISTENCE_COMMITTED_RECOVERY_PENDING",
            "Your change was saved, but recovery verification did not finish. Do not repeat the operation. Reload the current data and contact the operator before making further changes.",
            status_code=503,
            stage="persistence",
            retryable=False,
            details={
                "commit_status": "committed",
                "recovery_watermark_status": "stale",
            },
        )
    if isinstance(error, CharacterDraftProposalNotFoundError):
        return WebApplicationError(
            "CHARACTER_PROPOSAL_NOT_FOUND",
            "Saved character proposal not found.",
            status_code=404,
            stage="proposal_persistence",
            retryable=False,
        )
    if isinstance(error, CharacterDraftProposalRevisionConflictError):
        return WebApplicationError(
            "CHARACTER_PROPOSAL_CONFLICT",
            "This proposal changed since it was opened. Reload the latest saved revision before saving again.",
            status_code=409,
            stage="proposal_persistence",
            retryable=False,
            details={
                "proposal_id": error.proposal_id,
                "expected_revision": error.expected_revision,
                "current_revision": error.current_revision,
            },
        )
    if isinstance(error, PersistenceRecordNotFoundError):
        return WebApplicationError(
            "SAVED_CHARACTER_NOT_FOUND",
            "Saved character not found.",
            status_code=404,
            stage="persistence",
            retryable=False,
        )
    if isinstance(error, CharacterRevisionConflictError):
        return WebApplicationError(
            "SAVED_CHARACTER_CONFLICT",
            "This saved character changed since it was opened. Reload the latest saved revision before saving again.",
            status_code=409,
            stage="persistence",
            retryable=False,
            details={
                "resource": "character_revision",
                "expected_current_revision_id": error.expected_revision_id,
                "current_revision_id": error.current_revision_id,
            },
        )
    if isinstance(error, CharacterSkillPersistenceConflictError):
        return WebApplicationError(
            "SAVED_CHARACTER_CONFLICT",
            "This saved character changed since it was opened. Reload the latest saved workspace before saving again.",
            status_code=409,
            stage="persistence",
            retryable=False,
            details={
                "resource": error.resource,
                "expected": error.expected,
                "current": error.current,
            },
        )
    if isinstance(error, PersistenceWriteConflictError):
        return WebApplicationError(
            "SAVED_CHARACTER_CONFLICT",
            "The saved workspace changed before this save completed.",
            status_code=409,
            stage="persistence",
            retryable=False,
        )
    if isinstance(error, PersistenceContractUnsupportedError):
        return WebApplicationError(
            "PERSISTED_CONTRACT_UNSUPPORTED",
            "The saved character uses a persistence contract this runtime does not support.",
            status_code=500,
            stage="persistence",
            retryable=False,
        )
    if isinstance(error, PersistenceIntegrityError):
        return WebApplicationError(
            "PERSISTED_CHARACTER_INTEGRITY_ERROR",
            "The saved character could not be opened because persisted data failed integrity validation.",
            status_code=500,
            stage="persistence",
            retryable=False,
        )
    return WebApplicationError(
        "SAVED_CHARACTER_ERROR",
        "The saved Character workspace could not be completed safely.",
        status_code=500,
        stage="persistence",
        retryable=False,
    )


__all__ = [
    "WebApplicationError",
    "attach_failure_diagnostic",
    "map_generation_exception",
    "map_validation_exception",
    "map_persistence_exception",
    "model_invocations_from_error",
]
