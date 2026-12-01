from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class WebModel(BaseModel):
    """Base model that rejects accidental additions to the public contract."""

    model_config = ConfigDict(extra="forbid")


class HealthResponseDTO(WebModel):
    status: Literal["ok"]
    service: str
    api_version: str
    character_generation_available: bool


class PipelineStepDTO(WebModel):
    id: str
    label: str
    status: Literal["passed", "failed", "repaired", "skipped"]
    detail: str | None = None


class ValidatorResultDTO(WebModel):
    name: str
    status: Literal["passed", "warning", "failed", "not_available"]
    code: str | None = None
    severity: str | None = None
    blocking: bool | None = None
    field_path: str | None = None
    message: str
    evidence_ids: list[str] = Field(default_factory=list)


class ModelUsageDTO(WebModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class ModelAttemptDTO(WebModel):
    attempt_number: int
    outcome: str
    latency_ms: float | None = None
    error_code: str | None = None
    provider_request_id: str | None = None
    http_status: int | None = None
    finish_reason: str | None = None
    usage: ModelUsageDTO | None = None
    logical_invocation_index: int | None = None
    provider_attempt_index: int | None = None
    started_offset_ms: float | None = None
    completed_offset_ms: float | None = None
    remaining_budget_at_start_ms: float | None = None
    effective_attempt_timeout_ms: float | None = None
    retry_reason: str | None = None


class ModelInvocationDTO(WebModel):
    provider: str
    model: str
    turn_number: int
    outcome: str
    latency_ms: float | None = None
    retry_count: int
    finish_reason: str | None = None
    tool_call_count: int
    usage: ModelUsageDTO | None = None
    purpose: str
    response_contract: str | None = None
    provider_status_code: int | None = None
    provider_retryable: bool | None = None
    provider_request_id: str | None = None
    attempts: list[ModelAttemptDTO] = Field(default_factory=list)
    upstream_status: int | None = None
    upstream_error_type: str | None = None
    upstream_error_code: str | None = None
    upstream_error_param: str | None = None
    logical_invocation_index: int | None = None
    started_offset_ms: float | None = None
    completed_offset_ms: float | None = None
    remaining_budget_at_start_ms: float | None = None
    attempts_started: int = 0
    attempts_completed: int = 0


class ModelUsageSummaryDTO(WebModel):
    invocation_count: int
    reported_usage_count: int
    known_input_tokens: int | None = None
    known_output_tokens: int | None = None
    known_total_tokens: int | None = None
    complete: bool


class ErrorAuditDTO(WebModel):
    stage: str | None = None
    model_invocations: list[ModelInvocationDTO] = Field(default_factory=list)


class ErrorBodyDTO(WebModel):
    code: str
    status_code: int
    message: str
    stage: str | None = None
    retryable: bool
    context_failure_reason: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    audit: ErrorAuditDTO | None = None


class ErrorResponseDTO(WebModel):
    error: ErrorBodyDTO
