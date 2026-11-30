"""Content-free diagnostics for asynchronous Character Generation V2 failures."""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import re
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal, Sequence
from uuid import uuid4

from agents.reliability import (
    current_generation_phase,
    current_invocation_context,
    current_live_execution_progress,
)
from character_intelligence.naming_design import NamingDesignError

LOGGER = logging.getLogger(__name__)
ProviderCallStatus = Literal["YES", "NO", "UNKNOWN"]
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,192}\Z")
_SAFE_REASON_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")
_SAFE_NAMING_PATH = re.compile(r"character_naming(?:\.[a-z_]+|\[(?:\d+|\*)\])*\Z")
_SAFE_FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_SENSITIVE_FIELD_NAME = re.compile(
    r"authorization|api_?key|secret|password|token|credential|cookie|private_key", re.IGNORECASE
)
_SAFE_SUMMARIES = {
    "unhandled_generation_exception": (
        "Unhandled exception; exception text omitted by design."
    ),
    "unhandled_live_job_exception": (
        "Unhandled job exception; exception text omitted by design."
    ),
    "planner_response_contract_invalid": (
        "Planner output did not satisfy its response contract; payload omitted."
    ),
    "model_response_invalid": (
        "Model response did not satisfy its response contract; payload omitted."
    ),
}


@dataclass(frozen=True)
class LiveJobDiagnosticContext:
    job_id: str
    acceptance_run_id: str | None


@dataclass(frozen=True)
class GenerationDiagnosticFrame:
    file: str
    function: str
    line: int

    def to_dict(self) -> dict[str, str | int]:
        return {"file": self.file, "function": self.function, "line": self.line}


@dataclass(frozen=True)
class GenerationFailureDiagnostic:
    diagnostic_reference: str
    job_id: str | None
    acceptance_run_id: str | None
    failed_phase: str
    exception_type: str
    reason_code: str
    safe_summary: str
    provider_call_status: ProviderCallStatus
    audit_reference: str | None
    occurred_at: str
    traceback_frames: tuple[GenerationDiagnosticFrame, ...]
    field_path: str | None = None
    validation_rule_id: str | None = None
    response_contract: str | None = None
    missing_fields: tuple[str, ...] | None = None
    extra_fields: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, object]:
        """Return the fixed, content-free diagnostic record."""

        record: dict[str, object] = {
            "diagnostic_reference": self.diagnostic_reference,
            "job_id": self.job_id,
            "acceptance_run_id": self.acceptance_run_id,
            "failed_phase": self.failed_phase,
            "exception_type": self.exception_type,
            "reason_code": self.reason_code,
            "safe_summary": self.safe_summary,
            "provider_call_status": self.provider_call_status,
            "audit_reference": self.audit_reference,
            "occurred_at": self.occurred_at,
            "traceback_frames": [frame.to_dict() for frame in self.traceback_frames],
        }
        for key in ("field_path", "validation_rule_id", "response_contract"):
            if getattr(self, key) is not None:
                record[key] = getattr(self, key)
        for key in ("missing_fields", "extra_fields"):
            if getattr(self, key) is not None:
                record[key] = list(getattr(self, key))
        return record

    def to_error_details(self) -> dict[str, object]:
        """Return only the concise fields safe for the ordinary Web error DTO."""

        details: dict[str, object] = {
            "diagnostic_reference": self.diagnostic_reference,
            "failure_phase": self.failed_phase,
            "diagnostic_reason_code": self.reason_code,
            "provider_call_status": self.provider_call_status,
        }
        if self.validation_rule_id is not None:
            details["failure_stage"] = self.failed_phase
            details["exception_type"] = self.exception_type
        for key in ("field_path", "validation_rule_id", "response_contract"):
            if getattr(self, key) is not None:
                details[key] = getattr(self, key)
        for key in ("missing_fields", "extra_fields"):
            if getattr(self, key) is not None:
                details[key] = list(getattr(self, key))
        return details


_CURRENT_LIVE_JOB_DIAGNOSTIC_CONTEXT: contextvars.ContextVar[
    LiveJobDiagnosticContext | None
] = contextvars.ContextVar("live_job_diagnostic_context", default=None)


@contextmanager
def live_job_diagnostic_context(
    job_id: str,
    acceptance_run_id: str | None,
) -> Iterator[LiveJobDiagnosticContext]:
    """Bind stable task identifiers while a LiveJob worker runs."""

    context = LiveJobDiagnosticContext(
        job_id=_safe_identifier(job_id),
        acceptance_run_id=(
            _safe_identifier(acceptance_run_id) if acceptance_run_id is not None else None
        ),
    )
    token = _CURRENT_LIVE_JOB_DIAGNOSTIC_CONTEXT.set(context)
    try:
        yield context
    finally:
        _CURRENT_LIVE_JOB_DIAGNOSTIC_CONTEXT.reset(token)


def current_live_job_diagnostic_context() -> LiveJobDiagnosticContext | None:
    return _CURRENT_LIVE_JOB_DIAGNOSTIC_CONTEXT.get()


def build_generation_failure_diagnostic(
    error: BaseException,
    *,
    reason_code: str = "unhandled_generation_exception",
    audit_reference: str | None = None,
    model_invocations: Sequence[object] = (),
    failed_phase: str | None = None,
    provider_call_status: ProviderCallStatus | None = None,
) -> GenerationFailureDiagnostic:
    """Capture safe exception identity, stage, provider certainty, and source frames."""

    job_context = current_live_job_diagnostic_context()
    progress = current_live_execution_progress()
    invocation = current_invocation_context()
    audited_attempt = any(_audit_confirms_provider_attempt(item) for item in model_invocations)
    if provider_call_status is not None:
        provider_status = provider_call_status
    elif audited_attempt:
        provider_status = "YES"
    elif progress is None:
        provider_status = "UNKNOWN"
    else:
        snapshot = progress.snapshot()
        provider_status = "YES" if snapshot.provider_attempts_started > 0 else "NO"

    # The Planner wrapper preserves routing; the typed cause owns the failed rule.
    diagnostic_error = error.__cause__ if isinstance(error.__cause__, NamingDesignError) else error
    naming_error = diagnostic_error if isinstance(diagnostic_error, NamingDesignError) else None
    exception_class = type(diagnostic_error)
    exception_type = _safe_exception_type(
        f"{exception_class.__module__}.{exception_class.__qualname__}"
    )
    phase = (
        failed_phase
        or ("planner.naming" if naming_error is not None else current_generation_phase())
        or "UNKNOWN"
    )
    safe_reason = reason_code if _SAFE_REASON_CODE.fullmatch(reason_code) else "unhandled_exception"
    safe_audit_reference = (
        _safe_identifier(audit_reference)
        if audit_reference is not None
        else _current_provider_audit_reference(invocation, progress)
    )
    frames = tuple(
        GenerationDiagnosticFrame(
            file=Path(frame.filename).name[:128] or "<unknown>",
            function=_safe_frame_function(frame.name),
            line=frame.lineno,
        )
        for frame in traceback.extract_tb(diagnostic_error.__traceback__)[-8:]
    )
    return GenerationFailureDiagnostic(
        diagnostic_reference=uuid4().hex,
        job_id=job_context.job_id if job_context is not None else None,
        acceptance_run_id=(job_context.acceptance_run_id if job_context is not None else None),
        failed_phase=phase,
        exception_type=exception_type,
        reason_code=safe_reason,
        safe_summary=_SAFE_SUMMARIES.get(
            safe_reason,
            "Character generation failed; exception text omitted by design.",
        ),
        provider_call_status=provider_status,
        audit_reference=safe_audit_reference,
        occurred_at=datetime.now(timezone.utc).isoformat(),
        traceback_frames=frames,
        field_path=(
            naming_error.field_path
            if naming_error is not None
            and len(naming_error.field_path) <= 256
            and _SAFE_NAMING_PATH.fullmatch(naming_error.field_path)
            else None
        ),
        validation_rule_id=(
            naming_error.validation_rule_id
            if naming_error is not None
            and re.fullmatch(r"NAMING\.[A-Z_]{1,64}", naming_error.validation_rule_id)
            else None
        ),
        response_contract=(
            "character_planner_proposal"
            if naming_error is not None
            and getattr(error, "response_format", None) == "character_planner_proposal"
            else None
        ),
        missing_fields=(
            _safe_naming_field_names(naming_error.missing_fields)
            if naming_error is not None else None
        ),
        extra_fields=(
            _safe_naming_field_names(naming_error.extra_fields)
            if naming_error is not None else None
        ),
    )


def _safe_naming_field_names(value: Sequence[str] | None) -> tuple[str, ...] | None:
    """Bound key-only diagnostics; arbitrary JSON keys are untrusted text too."""

    if value is None:
        return None
    return tuple(
        name
        if isinstance(name, str)
        and _SAFE_FIELD_NAME.fullmatch(name)
        and not _SENSITIVE_FIELD_NAME.search(name)
        else "<redacted>"
        for name in value[:32]
    )


def _audit_confirms_provider_attempt(audit: object) -> bool:
    """Use only explicit attempt evidence; an invocation record alone is not enough."""

    attempts_started = getattr(audit, "attempts_started", 0)
    attempts = getattr(audit, "attempts", ())
    outcome = getattr(audit, "outcome", None)
    provider = getattr(audit, "provider", None)
    model = getattr(audit, "model", None)
    return (
        isinstance(attempts_started, int)
        and not isinstance(attempts_started, bool)
        and attempts_started > 0
    ) or bool(attempts) or (
        outcome in {"success", "provider"}
        and isinstance(provider, str)
        and bool(provider)
        and isinstance(model, str)
        and bool(model)
    )


def _current_provider_audit_reference(invocation: object, progress: object) -> str | None:
    if invocation is None or progress is None:
        return None
    snapshot = progress.snapshot()
    if snapshot.logical_invocation_index is None:
        return None
    return provider_audit_reference(
        invocation.provider_session_id,
        snapshot.logical_invocation_index,
    )


def provider_audit_reference(session_id: str, logical_invocation_index: int) -> str | None:
    """Build a joinable audit key without copying user-derived session IDs to logs."""

    if not session_id or logical_invocation_index < 1:
        return None
    session_digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:20]
    return f"provider_invocation:{session_digest}:{logical_invocation_index}"


def log_generation_failure(diagnostic: GenerationFailureDiagnostic) -> None:
    """Write a structured allowlist; never serialize exception text or locals."""

    record = json.dumps(diagnostic.to_dict(), ensure_ascii=True, separators=(",", ":"))
    LOGGER.error("v2_generation_failure %s", record)


def _safe_identifier(value: str) -> str:
    if _SAFE_IDENTIFIER.fullmatch(value):
        return value
    return "invalid_identifier"


def _safe_exception_type(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.]", "_", value)[:192] or "unknown.Exception"


def _safe_frame_function(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.$<>]", "_", value)[:128] or "<unknown>"


__all__ = [
    "GenerationFailureDiagnostic",
    "build_generation_failure_diagnostic",
    "current_live_job_diagnostic_context",
    "live_job_diagnostic_context",
    "log_generation_failure",
    "provider_audit_reference",
]
