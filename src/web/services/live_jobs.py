from __future__ import annotations

import logging
import math
import os
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

from agents.reliability import (
    CancellationToken,
    InvocationPolicy,
    LiveExecutionProgress,
    LiveExecutionProgressSnapshot,
    OperationDeadline,
    ProviderAttemptAuditError,
    invocation_context,
)

from ..errors import (
    WebApplicationError,
    attach_failure_diagnostic,
    model_invocations_from_error,
)
from ..generation_diagnostics import live_job_diagnostic_context

LiveJobStatus = Literal["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
LiveJobKind = Literal[
    "character_generation",
    "character_edit_suggestion",
    "skill_playground",
    "character_skill_design",
]
LOGGER = logging.getLogger(__name__)
_CURRENT_JOB_ID: ContextVar[str | None] = ContextVar("live_job_id", default=None)


def current_live_job_id() -> str | None:
    """Return the actual registry key. Diagnostic identifiers may have been redacted."""
    return _CURRENT_JOB_ID.get()


@dataclass(frozen=True)
class LiveJobSnapshot:
    job_id: str
    kind: LiveJobKind
    status: LiveJobStatus
    provider: str
    model: str
    poll_after_ms: int
    elapsed_ms: float
    result: Any = None
    error: WebApplicationError | None = None
    progress: LiveExecutionProgressSnapshot | None = None
    request_id: str | None = None
    timeout_seconds: float | None = None


@dataclass
class _LiveJob:
    job_id: str
    kind: LiveJobKind
    provider: str
    model: str
    created_at: float
    request_id: str | None = None
    timeout_seconds: float = 240.0
    status: LiveJobStatus = "PENDING"
    started_at: float | None = None
    finished_at: float | None = None
    result: Any = None
    error: WebApplicationError | None = None
    timer: threading.Timer | None = None
    cancellation: CancellationToken | None = None
    deadline: OperationDeadline | None = None
    future: Future[Any] | None = None
    progress: LiveExecutionProgress | None = None
    on_state_change: Callable[[LiveJobSnapshot], None] | None = None
    acceptance_run_id: str | None = None

    @property
    def worker_settled(self) -> bool:
        """Count the slot until the executor completes or successfully cancels work."""
        # A terminal status can be published before _execute returns, or even
        # before it starts. Deriving this from the Future covers every exit path
        # and avoids racing a second settlement flag against the done callbacks.
        if self.future is None:
            return self.status == "FAILED"  # submission failed before obtaining a Future
        return self.future.done()


class LiveJobRegistry:
    """Small process-local registry for long-running live Web executions."""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        max_in_flight: int = 2,
        timeout_seconds: float = 240.0,
        ttl_seconds: float = 900.0,
        poll_after_ms: int = 1500,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_workers < 1 or max_in_flight < 1 or max_in_flight < max_workers:
            raise ValueError("live job concurrency must be positive and bounded")
        if timeout_seconds <= 0 or ttl_seconds <= 0 or poll_after_ms < 250:
            raise ValueError("live job timing must be positive and bounded")
        self.max_in_flight = max_in_flight
        self.timeout_seconds = float(timeout_seconds)
        self.ttl_seconds = float(ttl_seconds)
        self.poll_after_ms = poll_after_ms
        self._clock = clock
        self._lock = threading.RLock()
        self._jobs: dict[str, _LiveJob] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="live-web",
        )
        self._closed = False

    @classmethod
    def from_environment(cls) -> "LiveJobRegistry":
        max_workers = _bounded_int("NPC_WEB_LIVE_MAX_WORKERS", 2, 1, 4)
        max_in_flight = _bounded_int("NPC_WEB_LIVE_MAX_IN_FLIGHT", 2, 1, 8)
        if max_in_flight < max_workers:
            raise ValueError("NPC_WEB_LIVE_MAX_IN_FLIGHT must cover max workers")
        return cls(
            max_workers=max_workers,
            max_in_flight=max_in_flight,
            timeout_seconds=_bounded_float("NPC_WEB_LIVE_JOB_TIMEOUT_SECONDS", 240.0, 1.0, 600.0),
            ttl_seconds=_bounded_float("NPC_WEB_LIVE_JOB_TTL_SECONDS", 900.0, 1.0, 86400.0),
            poll_after_ms=_bounded_int("NPC_WEB_LIVE_POLL_AFTER_MS", 1500, 250, 10000),
        )

    def submit(
        self,
        *,
        kind: LiveJobKind,
        provider: str,
        model: str,
        work: Callable[[], Any],
        job_id: str | None = None,
        request_id: str | None = None,
        acceptance_run_id: str | None = None,
        timeout_seconds: float | None = None,
        on_state_change: Callable[[LiveJobSnapshot], None] | None = None,
    ) -> LiveJobSnapshot:
        effective_timeout = (
            self.timeout_seconds
            if timeout_seconds is None
            else float(timeout_seconds)
        )
        if (
            not math.isfinite(effective_timeout)
            or effective_timeout < 1.0
            or effective_timeout > 600.0
        ):
            raise WebApplicationError(
                "LIVE_JOB_TIMEOUT_INVALID",
                "Live job timeout must be from 1 to 600 seconds.",
                status_code=400,
                stage="live_execution",
                retryable=False,
            )
        with self._lock:
            if self._closed:
                raise WebApplicationError(
                    "LIVE_EXECUTION_SHUTDOWN",
                    "Live execution is shutting down and cannot accept new work.",
                    status_code=503,
                    stage="live_execution",
                    retryable=True,
                )
            self._cleanup_locked()
            if job_id is not None:
                existing = self._jobs.get(job_id)
                if existing is not None:
                    if existing.kind != kind:
                        raise WebApplicationError(
                            "LIVE_JOB_ID_CONFLICT",
                            "The live job ID is already associated with another execution kind.",
                            status_code=409,
                            stage="live_execution",
                            retryable=False,
                        )
                    return self._snapshot_locked(existing)
            in_flight = sum(not item.worker_settled for item in self._jobs.values())
            if in_flight >= self.max_in_flight:
                raise WebApplicationError(
                    "LIVE_EXECUTION_BUSY",
                    "Another live execution is already using the available Web capacity.",
                    status_code=429,
                    stage="live_execution",
                    retryable=True,
                )
            job = _LiveJob(
                job_id=job_id or uuid.uuid4().hex,
                kind=kind,
                provider=provider,
                model=model,
                created_at=self._clock(),
                request_id=request_id,
                timeout_seconds=effective_timeout,
                on_state_change=on_state_change,
                acceptance_run_id=acceptance_run_id,
            )
            job.cancellation = CancellationToken()
            job.deadline = OperationDeadline(effective_timeout, monotonic=self._clock)
            job.progress = LiveExecutionProgress(deadline=job.deadline)
            self._jobs[job.job_id] = job
            if not self._notify_state_locked(job):
                self._jobs.pop(job.job_id, None)
                raise WebApplicationError(
                    "LIVE_ACCEPTANCE_PERSISTENCE_FAILED",
                    "The accepted Live job could not be durably associated.",
                    status_code=503,
                    stage="acceptance_persistence",
                    retryable=False,
                )
            try:
                job.future = self._executor.submit(self._execute, job.job_id, work)
                job.timer = threading.Timer(
                    effective_timeout,
                    self._mark_timeout,
                    args=(job.job_id, job.future),
                )
                job.timer.daemon = True
                job.timer.start()
            except Exception as error:
                # A worker already dequeued by the executor must see FAILED before
                # it acquires this lock. Never run unacknowledged or unbounded work.
                job.status = "FAILED"
                if job.timer is not None:
                    job.timer.cancel()
                if job.future is not None:
                    job.future.cancel()
                job.error = WebApplicationError(
                    "LIVE_EXECUTION_SUBMIT_FAILED",
                    "The Live job could not be queued.",
                    status_code=503,
                    stage="live_execution",
                    retryable=False,
                )
                self._attach_job_diagnostic(
                    job,
                    job.error,
                    original_error=error,
                    failed_phase="live_execution_submission",
                )
                job.finished_at = self._clock()
                self._notify_state_locked(job)
                raise WebApplicationError(
                    "LIVE_EXECUTION_SUBMIT_FAILED",
                    "The Live job could not be queued.",
                    status_code=503,
                    stage="live_execution",
                    retryable=False,
                ) from None
            return self._snapshot_locked(job)

    def get(self, job_id: str) -> LiveJobSnapshot:
        with self._lock:
            self._cleanup_locked()
            job = self._jobs.get(job_id)
            if job is None:
                raise WebApplicationError(
                    "LIVE_JOB_NOT_FOUND",
                    "The live execution job was not found or has expired.",
                    status_code=404,
                    stage="live_execution",
                    retryable=False,
                )
            return self._snapshot_locked(job)

    def cancel(self, job_id: str) -> LiveJobSnapshot:
        """Explicitly cancel one live job without retrying provider work."""

        with self._lock:
            self._cleanup_locked()
            job = self._jobs.get(job_id)
            if job is None:
                raise WebApplicationError(
                    "LIVE_JOB_NOT_FOUND",
                    "The live execution job was not found or has expired.",
                    status_code=404,
                    stage="live_execution",
                    retryable=False,
                )
            if job.status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                return self._snapshot_locked(job)
            if job.cancellation is not None:
                job.cancellation.cancel()
            if job.future is not None and job.status == "PENDING":
                job.future.cancel()
            job.status = "CANCELLED"
            job.result = None
            job.error = None
            job.finished_at = self._clock()
            if job.timer is not None:
                job.timer.cancel()
            self._notify_state_locked(job)
            return self._snapshot_locked(job)

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for job in self._jobs.values():
                if job.cancellation is not None:
                    job.cancellation.cancel()
                if job.status == "PENDING" and job.future is not None:
                    # The executor may already have dequeued this job and be
                    # waiting for this lock. Publish shutdown even if cancel fails.
                    job.future.cancel()
                if job.status in {"PENDING", "RUNNING"}:
                    job.status = "FAILED"
                    job.error = WebApplicationError(
                        "LIVE_EXECUTION_CANCELLED",
                        "The live execution was cancelled during shutdown.",
                        status_code=503,
                        stage="live_execution",
                        retryable=True,
                    )
                    self._attach_job_diagnostic(
                        job,
                        job.error,
                        original_error=job.error,
                        failed_phase="live_execution_shutdown",
                    )
                    job.finished_at = self._clock()
                    if job.timer is not None:
                        job.timer.cancel()
                    self._notify_state_locked(job)
        # Running synchronous calls cannot be force-killed; their provider and
        # operation deadlines bound eventual worker settlement.
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _execute(self, job_id: str, work: Callable[[], Any]) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "PENDING":
                return
            # A delayed Timer must not let an expired queue entry start work.
            if job.deadline is not None and job.deadline.expired():
                self._mark_timeout(job_id)
                return
            job.status = "RUNNING"
            job.started_at = self._clock()
            acceptance_run_id = job.acceptance_run_id
            if job.progress is not None:
                job.progress.set_queue_wait_ms(max(0.0, (job.started_at - job.created_at) * 1000.0))
            if not self._notify_state_locked(job):
                self._finish(job_id, error=self._persistence_failure_error())
                return
        try:
            if job is None or job.deadline is None or job.cancellation is None:
                return
            with live_job_diagnostic_context(job_id, acceptance_run_id):
                with invocation_context(
                    deadline=job.deadline,
                    cancellation=job.cancellation,
                    policy=InvocationPolicy(
                        max_attempts=3,
                        attempt_timeout_cap=job.timeout_seconds,
                        operation_deadline_seconds=job.timeout_seconds,
                    ),
                    progress=job.progress,
                ):
                    token = _CURRENT_JOB_ID.set(job_id)
                    try:
                        result = work()
                    finally:
                        _CURRENT_JOB_ID.reset(token)
        except WebApplicationError as error:
            self._attach_job_diagnostic(
                job,
                error,
                original_error=error,
                failed_phase=error.stage,
            )
            self._finish(job_id, error=error)
        except ProviderAttemptAuditError as error:
            mapped = WebApplicationError(
                "LIVE_ACCEPTANCE_AUDIT_FAILED",
                "A Provider attempt occurred, but its safe audit could not be completed.",
                status_code=503,
                stage="acceptance_audit",
                retryable=False,
                details={"reason_code": error.reason_code},
            )
            self._attach_job_diagnostic(
                job,
                mapped,
                original_error=error,
                failed_phase="provider_attempt_audit",
            )
            self._finish(job_id, error=mapped)
        except Exception as error:
            mapped = WebApplicationError(
                "LIVE_EXECUTION_FAILED",
                "The live execution could not complete safely.",
                status_code=503,
                stage="live_execution",
                retryable=True,
            )
            self._attach_job_diagnostic(
                job,
                mapped,
                original_error=error,
            )
            self._finish(job_id, error=mapped)
        else:
            self._finish(job_id, result=result)

    def _finish(
        self,
        job_id: str,
        *,
        result: Any = None,
        error: WebApplicationError | None = None,
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "RUNNING":
                return
            if job.deadline is not None and job.deadline.expired():
                self._mark_timeout(job_id)
                return
            if error is not None and error.failure_diagnostic is None:
                self._attach_job_diagnostic(
                    job,
                    error,
                    original_error=error,
                    failed_phase=error.stage,
                )
            job.status = "FAILED" if error is not None else "SUCCEEDED"
            job.result = result
            job.error = error
            job.finished_at = self._clock()
            if job.timer is not None:
                job.timer.cancel()
            if not self._notify_state_locked(job):
                job.status = "FAILED"
                job.result = None
                job.error = self._persistence_failure_error()
                self._attach_job_diagnostic(
                    job,
                    job.error,
                    original_error=job.error,
                    failed_phase="acceptance_persistence",
                )
                job.finished_at = self._clock()

    @staticmethod
    def _attach_job_diagnostic(
        job: _LiveJob | None,
        mapped: WebApplicationError,
        *,
        original_error: BaseException,
        failed_phase: str | None = None,
    ) -> None:
        if job is None:
            return
        with live_job_diagnostic_context(job.job_id, job.acceptance_run_id):
            audits = model_invocations_from_error(original_error)
            if job.progress is None:
                provider_call_status = "UNKNOWN"
            else:
                attempt_started = job.progress.snapshot().provider_attempts_started > 0
                provider_call_status = "YES" if attempt_started else (
                    None if audits else "NO"
                )
            attach_failure_diagnostic(
                mapped,
                original_error,
                failed_phase=failed_phase,
                provider_call_status=provider_call_status,
            )

    def _mark_timeout(self, job_id: str, expected_future: Future[Any] | None = None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                return
            # A cancelled timer can already be waiting on the lock while a
            # later submission reuses this ID after TTL cleanup.
            if expected_future is not None and job.future is not expected_future:
                return
            if job.cancellation is not None:
                job.cancellation.cancel()
            if job.status == "PENDING" and job.future is not None:
                job.future.cancel()
            if job.timer is not None:
                job.timer.cancel()
            progress = job.progress.freeze(timeout_source="LIVE_EXECUTION_BUDGET") if job.progress is not None else None
            job.status = "FAILED"
            job.error = WebApplicationError(
                "BACKEND_REQUEST_TIMEOUT",
                "The live execution exceeded its bounded Web execution budget.",
                status_code=504,
                stage="live_execution",
                retryable=True,
                details={
                    "timeout_seconds": job.timeout_seconds,
                    **(progress.to_dict() if progress is not None else {}),
                },
            )
            self._attach_job_diagnostic(
                job,
                job.error,
                original_error=job.error,
                failed_phase="live_execution_timeout",
            )
            job.finished_at = self._clock()
            if not self._notify_state_locked(job):
                job.result = None
                job.error = self._persistence_failure_error()
                self._attach_job_diagnostic(
                    job,
                    job.error,
                    original_error=job.error,
                    failed_phase="acceptance_persistence",
                )

    def _cleanup_locked(self) -> None:
        now = self._clock()
        expired = [
            job_id
            for job_id, job in self._jobs.items()
            if job.status in {"SUCCEEDED", "FAILED", "CANCELLED"}
            and job.worker_settled
            and job.finished_at is not None
            and now - job.finished_at >= self.ttl_seconds
        ]
        for job_id in expired:
            job = self._jobs.pop(job_id)
            if job.timer is not None:
                job.timer.cancel()

    def _snapshot_locked(self, job: _LiveJob) -> LiveJobSnapshot:
        now = self._clock()
        elapsed_start = job.started_at or job.created_at
        elapsed_end = job.finished_at or now
        return LiveJobSnapshot(
            job_id=job.job_id,
            kind=job.kind,
            status=job.status,
            provider=job.provider,
            model=job.model,
            poll_after_ms=self.poll_after_ms,
            elapsed_ms=max(0.0, (elapsed_end - elapsed_start) * 1000),
            result=job.result,
            error=job.error,
            progress=job.progress.snapshot() if job.progress is not None else None,
            request_id=job.request_id,
            timeout_seconds=job.timeout_seconds,
        )

    def _notify_state_locked(self, job: _LiveJob) -> bool:
        if job.on_state_change is None:
            return True
        try:
            job.on_state_change(self._snapshot_locked(job))
        except Exception:
            LOGGER.warning("live_job_state_persistence_failed job_id=%s", job.job_id)
            return False
        return True

    @staticmethod
    def _persistence_failure_error() -> WebApplicationError:
        return WebApplicationError(
            "LIVE_ACCEPTANCE_PERSISTENCE_FAILED",
            "The Live job state could not be durably recorded.",
            status_code=503,
            stage="acceptance_persistence",
            retryable=False,
            details={"reason_code": "STATE_WRITE_FAILED"},
        )


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} is outside its bounded range")
    return value


def _bounded_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} is outside its bounded range")
    return value


__all__ = ["LiveJobKind", "LiveJobRegistry", "LiveJobSnapshot", "LiveJobStatus"]
