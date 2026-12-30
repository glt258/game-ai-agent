"""Explicit local acceptance runs backed by the Studio SQLite database."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agents.models import ModelUsage
from agents.reliability import ProviderAttemptObserver
from persistence import PersistenceUnitOfWork
from persistence.errors import (
    PersistenceIntegrityError,
    PersistenceRecordNotFoundError,
)

from ..errors import WebApplicationError, attach_failure_diagnostic
from ..generation_diagnostics import live_job_diagnostic_context
from .live_jobs import LiveJobRegistry, LiveJobSnapshot

_SAFE_REASON_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")


class LiveAcceptanceApplication:
    """Reserve, submit, and inspect one content-free local Live acceptance run."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self._submitting_runs: set[str] = set()
        self._lock = threading.RLock()

    def reserve(self) -> dict[str, object]:
        acceptance_run_id = uuid4().hex
        now = _utc_now()
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                unit.live_acceptance.reserve(acceptance_run_id, created_at=now)
                record = unit.live_acceptance.get(acceptance_run_id)
        except Exception as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_PERSISTENCE_FAILED",
                "The Live acceptance run could not be reserved safely.",
                status_code=503,
                stage="acceptance_persistence",
                retryable=False,
            ) from error
        return record

    def claim(
        self,
        acceptance_run_id: str,
        *,
        request_fingerprint: str,
        job_id: str,
        provider: str,
        model: str,
    ) -> bool:
        now = _utc_now()
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                claimed = unit.live_acceptance.claim_submission(
                    acceptance_run_id,
                    request_fingerprint=request_fingerprint,
                    job_id=job_id,
                    provider=provider,
                    model=model,
                    submitted_at=now,
                )
        except PersistenceRecordNotFoundError as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_RUN_NOT_FOUND",
                "The Live acceptance run was not found.",
                status_code=404,
                stage="acceptance_submission",
                retryable=False,
            ) from error
        except PersistenceIntegrityError as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_BUSY",
                "Another Live acceptance run is active or its state could not be claimed.",
                status_code=409,
                stage="acceptance_submission",
                retryable=False,
            ) from error
        except Exception as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_PERSISTENCE_FAILED",
                "The Live acceptance submission could not be recorded safely.",
                status_code=503,
                stage="acceptance_persistence",
                retryable=False,
            ) from error
        if claimed:
            with self._lock:
                self._submitting_runs.add(acceptance_run_id)
        return claimed

    def finish_submission(self, acceptance_run_id: str) -> None:
        with self._lock:
            self._submitting_runs.discard(acceptance_run_id)

    def get(self, acceptance_run_id: str) -> dict[str, object]:
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                return unit.live_acceptance.get(acceptance_run_id)
        except PersistenceRecordNotFoundError as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_RUN_NOT_FOUND",
                "The Live acceptance run was not found.",
                status_code=404,
                stage="acceptance_status",
                retryable=False,
            ) from error
        except Exception as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_PERSISTENCE_UNAVAILABLE",
                "The persisted Live acceptance record could not be read.",
                status_code=503,
                stage="acceptance_persistence",
                retryable=True,
            ) from error

    def recover_after_restart(self) -> None:
        """Mark nonterminal records unknown before this process serves requests."""

        now = _utc_now()
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                rows = unit.connection.execute(
                    """
                    SELECT acceptance_run_id FROM live_acceptance_runs
                    WHERE status IN ('SUBMITTING', 'PENDING', 'RUNNING')
                    """
                ).fetchall()
                for row in rows:
                    unit.live_acceptance.mark_unknown(row[0], updated_at=now)
                unit.live_acceptance.mark_inflight_attempts_unknown()
        except Exception as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_RECOVERY_FAILED",
                "Persisted Live acceptance state could not be recovered safely.",
                status_code=503,
                stage="acceptance_recovery",
                retryable=False,
            ) from error

    def mark_submission_failed(
        self,
        acceptance_run_id: str,
        job_id: str,
        error: WebApplicationError,
    ) -> None:
        """Persist a known queue rejection without exposing exception details."""

        with live_job_diagnostic_context(job_id, acceptance_run_id):
            attach_failure_diagnostic(
                error,
                error,
                failed_phase=error.stage,
                provider_call_status="NO",
            )
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                unit.live_acceptance.update_job_state(
                    acceptance_run_id,
                    job_id,
                    status="FAILED",
                    updated_at=_utc_now(),
                    phase=error.failure_diagnostic.failed_phase,
                    error_code=error.code,
                    reason_code=error.failure_diagnostic.reason_code,
                    failure_diagnostic=error.failure_diagnostic.to_dict(),
                )
        except Exception as persistence_error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_PERSISTENCE_FAILED",
                "The queue rejection occurred, but its acceptance record could not be saved.",
                status_code=503,
                stage="acceptance_persistence",
                retryable=False,
            ) from persistence_error

    def status(
        self,
        acceptance_run_id: str,
        registry: LiveJobRegistry,
    ) -> tuple[dict[str, object], LiveJobSnapshot | None, str]:
        record = self.get(acceptance_run_id)
        job_id = record.get("job_id")
        if not isinstance(job_id, str):
            return record, None, "TRACKED"
        try:
            snapshot = registry.get(job_id)
            # State publication persists under the registry lock. A worker can
            # still advance between that snapshot and the following SQLite read.
            # Reconcile only while the job advances (PENDING -> RUNNING -> terminal).
            while True:
                record = self.get(acceptance_run_id)
                actual = "FAILED" if snapshot.status == "CANCELLED" else snapshot.status
                if record.get("status") == actual:
                    return record, snapshot, "TRACKED"
                if snapshot.status not in {"PENDING", "RUNNING"}:
                    return record, snapshot, "RECORDING_ERROR"
                latest = registry.get(job_id)
                if latest.status == snapshot.status:
                    return record, latest, "RECORDING_ERROR"
                snapshot = latest
        except WebApplicationError as error:
            if error.code != "LIVE_JOB_NOT_FOUND":
                raise
            # TTL cleanup may have followed a successful terminal write.
            record = self.get(acceptance_run_id)
            if record.get("status") == "SUBMITTING":
                with self._lock:
                    submission_in_process = acceptance_run_id in self._submitting_runs
                if submission_in_process:
                    return record, None, "TRACKED"
                self._mark_run_unknown(acceptance_run_id)
                record = self.get(acceptance_run_id)
                return record, None, "STATE_LOST"
            if record.get("status") in {"PENDING", "RUNNING"}:
                self._mark_run_unknown(acceptance_run_id)
                record = self.get(acceptance_run_id)
                return record, None, "STATE_LOST"
            return record, None, "TRACKED"

    def on_job_state_change(self, acceptance_run_id: str, job_id: str):
        def persist(snapshot: LiveJobSnapshot) -> None:
            error = snapshot.error
            diagnostic = error.failure_diagnostic if error is not None else None
            phase = diagnostic.failed_phase if diagnostic is not None else (
                error.stage if error is not None else None
            )
            if phase is None and snapshot.progress is not None:
                phase = snapshot.progress.execution_phase.lower()
            persisted_status = "FAILED" if snapshot.status == "CANCELLED" else snapshot.status
            persisted_error_code = (
                error.code
                if error is not None
                else "LIVE_EXECUTION_CANCELLED" if snapshot.status == "CANCELLED" else None
            )
            try:
                with PersistenceUnitOfWork(self.database_path) as unit:
                    unit.live_acceptance.update_job_state(
                        acceptance_run_id,
                        job_id,
                        status=persisted_status,
                        updated_at=_utc_now(),
                        phase=phase,
                        error_code=persisted_error_code,
                        reason_code=(
                            diagnostic.reason_code
                            if diagnostic is not None
                            else _reason_code(error.details) if error is not None else None
                        ),
                        failure_diagnostic=(
                            diagnostic.to_dict() if diagnostic is not None else None
                        ),
                    )
            except Exception as persistence_error:
                raise RuntimeError("acceptance state persistence failed") from persistence_error

        return persist

    def provider_attempt_observer(self, acceptance_run_id: str) -> ProviderAttemptObserver:
        return _SQLiteProviderAttemptObserver(self.database_path, acceptance_run_id)

    def _mark_run_unknown(self, acceptance_run_id: str) -> None:
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                unit.live_acceptance.mark_unknown(
                    acceptance_run_id,
                    updated_at=_utc_now(),
                )
        except Exception as error:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_PERSISTENCE_UNAVAILABLE",
                "The lost Live job could not be marked as unknown.",
                status_code=503,
                stage="acceptance_persistence",
                retryable=False,
            ) from error


class _SQLiteProviderAttemptObserver:
    """Persist only allowlisted metadata before and after each transport call."""

    def __init__(self, database_path: Path, acceptance_run_id: str) -> None:
        self._database_path = database_path
        self._acceptance_run_id = acceptance_run_id

    def record_attempt_started(
        self,
        *,
        attempt_index: int,
        effective_attempt_timeout_ms: float,
        invocation_id: str,
        provider: str,
        model: str,
        response_contract: str | None,
        response_mode: str | None,
        invocation_purpose: str,
    ) -> None:
        del effective_attempt_timeout_ms
        audit_id = uuid4().hex
        try:
            with PersistenceUnitOfWork(self._database_path) as unit:
                unit.live_acceptance.record_attempt_started(
                    audit_id=audit_id,
                    acceptance_run_id=self._acceptance_run_id,
                    invocation_id=invocation_id,
                    attempt_index=attempt_index,
                    provider=provider,
                    model=model,
                    response_contract=response_contract,
                    response_mode=response_mode,
                    invocation_purpose=invocation_purpose,
                    started_at=_utc_now(),
                )
        except Exception as error:
            raise RuntimeError("provider attempt start audit persistence failed") from error

    def record_attempt_completed(
        self,
        *,
        attempt_index: int,
        invocation_id: str,
        elapsed_ms: float,
        outcome: str,
        error_category: str | None,
        http_status: int | None,
        responses_status: str | None,
        finish_reason: str | None,
        incomplete_reason: str | None,
        usage: object | None,
        retry_reason: str | None,
        provider_request_id: str | None,
    ) -> None:
        del responses_status, incomplete_reason, retry_reason
        status = {
            "RESPONSE_RECEIVED": "RESPONSE_RECEIVED",
            "PROVIDER_ERROR": "PROVIDER_ERROR",
            "TRANSPORT_UNKNOWN": "TRANSPORT_UNKNOWN",
        }.get(outcome)
        if status is None:
            raise RuntimeError("unsupported provider attempt audit outcome")
        try:
            with PersistenceUnitOfWork(self._database_path) as unit:
                unit.live_acceptance.record_attempt_completed(
                    acceptance_run_id=self._acceptance_run_id,
                    invocation_id=invocation_id,
                    attempt_index=attempt_index,
                    status=status,
                    finished_at=_utc_now(),
                    elapsed_ms=elapsed_ms,
                    provider_request_id=provider_request_id,
                    error_category=error_category,
                    http_status=http_status,
                    finish_reason=finish_reason,
                    input_tokens=(usage.input_tokens if isinstance(usage, ModelUsage) else None),
                    output_tokens=(usage.output_tokens if isinstance(usage, ModelUsage) else None),
                    total_tokens=(usage.total_tokens if isinstance(usage, ModelUsage) else None),
                )
        except Exception as error:
            raise RuntimeError("provider attempt completion audit persistence failed") from error


def request_fingerprint(payload: object) -> str:
    """Hash the canonical request without retaining user-authored content."""

    model_dump = getattr(payload, "model_dump", None)
    if not callable(model_dump):
        raise TypeError("acceptance request must support model_dump")
    encoded = json.dumps(
        model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _reason_code(details: dict[str, object]) -> str | None:
    value = details.get("reason_code")
    if isinstance(value, str) and _SAFE_REASON_CODE.fullmatch(value):
        return value
    return None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


__all__ = ["LiveAcceptanceApplication", "request_fingerprint"]
