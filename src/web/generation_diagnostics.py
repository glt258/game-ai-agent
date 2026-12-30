"""Content-free diagnostics for asynchronous Character Generation V2 failures."""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import re
import sys
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal, Mapping, Sequence
from uuid import uuid4

from agents.models import sanitize_contract_diagnostics
from agents.rate_limits import (
    normalize_rate_limit_category,
    parse_retry_after,
)
from agents.reliability import (
    current_generation_phase,
    current_invocation_context,
    current_live_execution_progress,
)
from character_intelligence.naming_design import NamingDesignError
from character_intelligence.planner.character_concept_v2 import CharacterConceptV2Error

from .diagnostic_log import persist_diagnostic_record

LOGGER = logging.getLogger(__name__)
ProviderCallStatus = Literal["YES", "NO", "UNKNOWN"]
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,192}\Z")
_SAFE_REASON_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")
_SAFE_NAMING_PATH = re.compile(r"character_naming(?:\.[a-z_]+|\[(?:\d+|\*)\])*\Z")
_SAFE_CONCEPT_PATH = re.compile(
    r"(?:response|concepts(?:\[\d+\]|\[\*\])?(?:\.[a-z][a-z0-9_]{0,63})*|resolved_intent|selection(?:\.[a-z][a-z0-9_]{0,63})*)\Z"
)
_SAFE_CONCEPT_CONTRACTS = frozenset(
    {"character_concept_search", "character_concept_selection"}
)
_SAFE_FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
# Fixed structural shape emitted by the adapter's JSON parse diagnostic. It
# carries no payload text: only an error kind, offsets, length and brace/fence
# presence, which is what separates truncation from prose wrapping.
_SAFE_PARSE_SHAPE = re.compile(
    r"err=[a-z0-9_]{1,48},line=\d{1,10},col=\d{1,10},len=\d{1,12},"
    r"fence=(?:yes|no),starts_brace=(?:yes|no),ends_brace=(?:yes|no)\Z"
)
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
    parse_shape: str | None = None
    contract_diagnostics: Mapping[str, Any] | None = None
    provider: str | None = None
    model: str | None = None
    provider_status_code: int | None = None
    provider_error_code: str | None = None
    provider_error_type: str | None = None
    rate_limit_category: str | None = None
    retry_after_seconds: float | None = None
    suggested_wait_seconds: float | None = None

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
        for key in (
            "field_path",
            "validation_rule_id",
            "response_contract",
            "parse_shape",
            "provider",
            "model",
            "provider_status_code",
            "provider_error_code",
            "provider_error_type",
            "rate_limit_category",
            "retry_after_seconds",
            "suggested_wait_seconds",
        ):
            value = getattr(self, key)
            if value is not None:
                record[key] = value
        for key in ("missing_fields", "extra_fields"):
            if getattr(self, key) is not None:
                record[key] = list(getattr(self, key))
        if self.contract_diagnostics is not None:
            record["contract_diagnostics"] = _plain_contract_dict(self.contract_diagnostics)
        return record

    def to_error_details(self) -> dict[str, object]:
        """Return only the concise fields safe for the ordinary Web error DTO."""

        details: dict[str, object] = {
            "diagnostic_reference": self.diagnostic_reference,
            "failure_phase": self.failed_phase,
            "diagnostic_reason_code": self.reason_code,
            "provider_call_status": self.provider_call_status,
            "exception_type": self.exception_type,
        }
        if self.validation_rule_id is not None:
            details["failure_stage"] = self.failed_phase
        for key in (
            "field_path",
            "validation_rule_id",
            "response_contract",
            "parse_shape",
            "provider",
            "model",
            "provider_status_code",
            "provider_error_code",
            "provider_error_type",
            "rate_limit_category",
            "retry_after_seconds",
            "suggested_wait_seconds",
        ):
            if getattr(self, key) is not None:
                details[key] = getattr(self, key)
        for key in ("missing_fields", "extra_fields"):
            if getattr(self, key) is not None:
                details[key] = list(getattr(self, key))
        if self.contract_diagnostics is not None:
            details["contract_diagnostics"] = _plain_contract_dict(self.contract_diagnostics)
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
    parse_shape: str | None = None,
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
    concept_error = (
        diagnostic_error if isinstance(diagnostic_error, CharacterConceptV2Error) else None
    )
    exception_class = type(diagnostic_error)
    exception_type = _safe_exception_type(
        f"{exception_class.__module__}.{exception_class.__qualname__}"
    )
    phase = (
        failed_phase
        or (
            "planner.naming"
            if naming_error is not None
            else (
                concept_error.failed_phase
                if concept_error is not None and concept_error.failed_phase
                else current_generation_phase()
            )
        )
        or "UNKNOWN"
    )
    latest_invocation = model_invocations[-1] if model_invocations else None
    raw_concept_diag = (
        concept_error.contract_diagnostics
        if concept_error is not None and isinstance(concept_error.contract_diagnostics, Mapping)
        else (
            getattr(latest_invocation, "contract_diagnostics", None)
            if concept_error is not None
            else None
        )
    )
    concept_contract_diag = sanitize_contract_diagnostics(raw_concept_diag)
    if concept_contract_diag is not None:
        if phase != "UNKNOWN" and not concept_contract_diag.get("stage"):
            concept_contract_diag["stage"] = phase
        inv_mode = getattr(latest_invocation, "response_contract", None)
        if isinstance(inv_mode, str) and inv_mode and not concept_contract_diag.get("response_mode"):
            concept_contract_diag["response_mode"] = inv_mode
    concept_missing_fields: tuple[str, ...] | None = None
    concept_extra_fields: tuple[str, ...] | None = None
    if concept_contract_diag is not None:
        missing_seq = concept_contract_diag.get("missing_required_keys")
        extra_seq = concept_contract_diag.get("extra_fields")
        if missing_seq:
            concept_missing_fields = tuple(missing_seq)
        if extra_seq:
            concept_extra_fields = tuple(extra_seq)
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
            else (
                concept_error.field_path
                if concept_error is not None
                and isinstance(concept_error.field_path, str)
                and len(concept_error.field_path) <= 256
                and _SAFE_CONCEPT_PATH.fullmatch(concept_error.field_path)
                else None
            )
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
            else (
                concept_error.response_format
                if concept_error is not None
                and concept_error.response_format in _SAFE_CONCEPT_CONTRACTS
                else None
            )
        ),
        missing_fields=(
            _safe_naming_field_names(naming_error.missing_fields)
            if naming_error is not None
            else concept_missing_fields
        ),
        extra_fields=(
            _safe_naming_field_names(naming_error.extra_fields)
            if naming_error is not None
            else concept_extra_fields
        ),
        # Only the adapter's fixed structural shape is accepted; anything else
        # is dropped rather than risk storing derived text.
        parse_shape=(
            parse_shape
            if isinstance(parse_shape, str) and _SAFE_PARSE_SHAPE.fullmatch(parse_shape)
            else None
        ),
        contract_diagnostics=concept_contract_diag,
        provider=_safe_optional_identifier(
            getattr(latest_invocation, "provider", None)
        ),
        model=_safe_optional_identifier(getattr(latest_invocation, "model", None)),
        provider_status_code=_safe_status_code(
            getattr(latest_invocation, "provider_status_code", None)
        ),
        provider_error_code=_safe_optional_identifier(
            getattr(
                latest_invocation,
                "provider_error_code",
                getattr(latest_invocation, "upstream_error_code", None),
            )
        ),
        provider_error_type=_safe_optional_identifier(
            getattr(
                latest_invocation,
                "provider_error_type",
                getattr(latest_invocation, "upstream_error_type", None),
            )
        ),
        rate_limit_category=normalize_rate_limit_category(
            getattr(latest_invocation, "rate_limit_category", None)
        ),
        retry_after_seconds=parse_retry_after(
            getattr(latest_invocation, "retry_after_seconds", None)
        ),
        suggested_wait_seconds=parse_retry_after(
            getattr(latest_invocation, "suggested_wait_seconds", None)
        ),
    )


def _plain_contract_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in value.items():
        if isinstance(item, tuple):
            result[str(key)] = list(item)
        elif isinstance(item, Mapping):
            result[str(key)] = dict(item)
        else:
            result[str(key)] = item
    return result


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

    payload = diagnostic.to_dict()
    record = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    LOGGER.error("v2_generation_failure %s", record)
    persisted = {"event": "v2_generation_failure", **payload}
    web_app = sys.modules.get("web.app")
    persist = getattr(web_app, "_persist_diagnostic", None) if web_app is not None else None
    if callable(persist):
        persist(persisted)
    else:
        persist_diagnostic_record(persisted)


def _safe_identifier(value: str) -> str:
    if _SAFE_IDENTIFIER.fullmatch(value):
        return value
    return "invalid_identifier"


def _safe_optional_identifier(value: object) -> str | None:
    if isinstance(value, str) and _SAFE_IDENTIFIER.fullmatch(value):
        return value
    return None


def _safe_status_code(value: object) -> int | None:
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 100 <= value <= 599
    ):
        return value
    return None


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
