from __future__ import annotations

from typing import Any, Literal

from .common import ErrorBodyDTO, WebModel

LiveJobStatus = Literal["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
LiveJobKind = Literal["character_generation", "character_edit_suggestion"]


class LiveJobAcceptedDTO(WebModel):
    schema_version: Literal["web-live-job/0.2"]
    job_id: str
    kind: LiveJobKind
    status: LiveJobStatus
    provider: str
    model: str
    poll_after_ms: int


class LiveJobFailoverDTO(WebModel):
    state: str | None = None
    stage: str | None = None
    trigger: str | None = None
    trigger_label: str | None = None
    primary_provider: str | None = None
    primary_model: str | None = None
    fallback_provider: str | None = None
    fallback_model: str | None = None
    reason: str | None = None
    primary_failure_code: str | None = None
    fallback_failure_code: str | None = None
    confirmation_required: bool = False


class LiveJobStatusDTO(WebModel):
    schema_version: Literal["web-live-job/0.2"]
    job_id: str
    kind: LiveJobKind
    status: LiveJobStatus
    provider: str
    model: str
    elapsed_ms: float
    current_phase: str | None = None
    result: dict[str, Any] | None = None
    error: ErrorBodyDTO | None = None
    failed_stage: str | None = None
    resume_available: bool = False
    resume_stage: str | None = None
    failover: LiveJobFailoverDTO | None = None
    fallback_confirmation_required: bool = False


class SkillLiveJobAcceptedDTO(WebModel):
    schema_version: Literal["web-live-skill-job/0.1"]
    job_id: str
    kind: Literal["skill_playground", "character_skill_design"]
    status: LiveJobStatus
    provider: str
    model: str
    poll_after_ms: int


class SkillLiveJobStatusDTO(WebModel):
    schema_version: Literal["web-live-skill-job/0.1"]
    job_id: str
    kind: Literal["skill_playground", "character_skill_design"]
    status: LiveJobStatus
    provider: str
    model: str
    elapsed_ms: float
    result: dict[str, Any] | None = None
    error: ErrorBodyDTO | None = None


__all__ = [
    "LiveJobAcceptedDTO",
    "LiveJobFailoverDTO",
    "LiveJobKind",
    "LiveJobStatus",
    "LiveJobStatusDTO",
    "SkillLiveJobAcceptedDTO",
    "SkillLiveJobStatusDTO",
]

