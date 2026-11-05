from __future__ import annotations

from typing import Literal

from pydantic import Field

from .characters import CharacterGenerationRequestDTO
from .common import WebModel

LiveAcceptanceStatus = Literal[
    "CREATED", "SUBMITTING", "PENDING", "RUNNING", "SUCCEEDED", "FAILED", "UNKNOWN"
]


class LiveAcceptanceReserveDTO(WebModel):
    schema_version: Literal["web-live-acceptance/0.1"]
    acceptance_run_id: str
    status: Literal["CREATED"]


class LiveAcceptanceSubmitRequestDTO(WebModel):
    mode: Literal["live"]
    confirmation: Literal["I_CONFIRM_ONE_LIVE_ROLE_GENERATION"]
    request: CharacterGenerationRequestDTO


class LiveAcceptanceAttemptDTO(WebModel):
    audit_id: str
    invocation_id: str
    attempt_index: int
    provider: str
    model: str
    response_contract: str | None = None
    response_mode: str | None = None
    invocation_purpose: str | None = None
    status: Literal[
        "IN_FLIGHT",
        "RESPONSE_RECEIVED",
        "PROVIDER_ERROR",
        "TRANSPORT_UNKNOWN",
        "RESULT_UNKNOWN",
    ]
    started_at: str
    finished_at: str | None = None
    elapsed_ms: float | None = None
    provider_request_id: str | None = None
    error_category: str | None = None
    http_status: int | None = None
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class LiveAcceptanceRunStatusDTO(WebModel):
    schema_version: Literal["web-live-acceptance/0.1"]
    acceptance_run_id: str
    job_id: str | None = None
    status: LiveAcceptanceStatus
    diagnostic_state: Literal["TRACKED", "STATE_LOST", "RECORDING_ERROR"]
    provider: str | None = None
    model: str | None = None
    phase: str | None = None
    error_code: str | None = None
    reason_code: str | None = None
    failure_diagnostic: dict[str, object] | None = None
    audit_reference: str
    created_at: str
    submitted_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str
    provider_attempt_count: int = 0
    completed_provider_attempt_count: int = 0
    unknown_provider_attempt_count: int = 0
    invocation_count: int = 0
    reported_usage_count: int = 0
    known_input_tokens: int | None = None
    known_output_tokens: int | None = None
    known_total_tokens: int | None = None
    usage_complete: bool | None = None
    result_available: bool = False
    live_job_status: Literal["PENDING", "RUNNING", "SUCCEEDED", "FAILED"] | None = None
    poll_after_ms: int | None = Field(default=None, ge=250, le=10000)
    attempts: list[LiveAcceptanceAttemptDTO] = Field(default_factory=list)


__all__ = [
    "LiveAcceptanceAttemptDTO",
    "LiveAcceptanceReserveDTO",
    "LiveAcceptanceRunStatusDTO",
    "LiveAcceptanceStatus",
    "LiveAcceptanceSubmitRequestDTO",
]
