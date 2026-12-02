from __future__ import annotations

import ipaddress
from uuid import uuid4

from fastapi import APIRouter, Request, Response

from agents.reliability import provider_attempt_observer

from ..errors import WebApplicationError
from ..local_access import require_local_studio_request
from ..schemas.live_acceptance import (
    LiveAcceptanceReserveDTO,
    LiveAcceptanceRunStatusDTO,
    LiveAcceptanceSubmitRequestDTO,
)
from ..services.live_acceptance import LiveAcceptanceApplication, request_fingerprint
from ..services.live_jobs import LiveJobRegistry

router = APIRouter(prefix="/dev/live-acceptance", tags=["local-live-acceptance"])
_CONFIRMATION = "I_CONFIRM_ONE_LIVE_ROLE_GENERATION"


def _acceptance(request: Request) -> LiveAcceptanceApplication:
    return request.app.state.live_acceptance


def _jobs(request: Request) -> LiveJobRegistry:
    return request.app.state.live_jobs


def _ensure_enabled_and_local(request: Request) -> None:
    if not request.app.state.live_acceptance_enabled:
        raise WebApplicationError(
            "LIVE_ACCEPTANCE_DISABLED",
            "Local Live acceptance is disabled. Enable its explicit backend flag first.",
            status_code=403,
            stage="acceptance_gate",
            retryable=False,
        )
    try:
        require_local_studio_request(request)
    except WebApplicationError as error:
        raise WebApplicationError(
            "LIVE_ACCEPTANCE_LOCAL_ONLY",
            "Live acceptance is available only through a loopback local Studio connection and Origin.",
            status_code=403,
            stage="acceptance_gate",
            retryable=False,
        ) from error
    if not _is_local_host_name(request.url.hostname):
        raise WebApplicationError(
            "LIVE_ACCEPTANCE_LOCAL_ONLY",
            "Live acceptance is available only through a loopback local Studio connection.",
            status_code=403,
            stage="acceptance_gate",
            retryable=False,
        )


@router.post("/runs", response_model=LiveAcceptanceReserveDTO, status_code=201)
def reserve_live_acceptance_run(request: Request) -> LiveAcceptanceReserveDTO:
    _ensure_enabled_and_local(request)
    record = _acceptance(request).reserve()
    return LiveAcceptanceReserveDTO(
        schema_version="web-live-acceptance/0.1",
        acceptance_run_id=str(record["acceptance_run_id"]),
        status="CREATED",
    )


@router.post(
    "/runs/{acceptance_run_id}/submit",
    response_model=LiveAcceptanceRunStatusDTO,
    status_code=202,
)
def submit_live_acceptance_run(
    acceptance_run_id: str,
    payload: LiveAcceptanceSubmitRequestDTO,
    request: Request,
    response: Response,
) -> LiveAcceptanceRunStatusDTO:
    _ensure_enabled_and_local(request)
    if payload.confirmation != _CONFIRMATION or payload.mode != "live":
        raise WebApplicationError(
            "LIVE_ACCEPTANCE_CONFIRMATION_REQUIRED",
            "Explicit Live mode and one-run confirmation are required.",
            status_code=422,
            stage="acceptance_gate",
            retryable=False,
        )

    app = _acceptance(request)
    fingerprint = request_fingerprint(payload.request)
    existing = app.get(acceptance_run_id)
    if existing.get("request_fingerprint") is not None:
        if existing.get("request_fingerprint") != fingerprint:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_REQUEST_CONFLICT",
                "This acceptance run ID is already bound to a different request.",
                status_code=409,
                stage="acceptance_submission",
                retryable=False,
            )
        if existing.get("status") != "CREATED":
            response.status_code = 200
            return _status_dto(app, _jobs(request), acceptance_run_id)

    prepared = request.app.state.character_generation.prepare_live_job(payload.request)
    job_id = uuid4().hex
    claimed = app.claim(
        acceptance_run_id,
        request_fingerprint=fingerprint,
        job_id=job_id,
        provider=prepared.provider,
        model=prepared.model,
    )
    if not claimed:
        existing = app.get(acceptance_run_id)
        if existing.get("request_fingerprint") != fingerprint:
            raise WebApplicationError(
                "LIVE_ACCEPTANCE_REQUEST_CONFLICT",
                "This acceptance run ID is already bound to a different request.",
                status_code=409,
                stage="acceptance_submission",
                retryable=False,
            )
        response.status_code = 200
        return _status_dto(app, _jobs(request), acceptance_run_id)

    observer = app.provider_attempt_observer(acceptance_run_id)

    def observed_work():
        with provider_attempt_observer(observer):
            return prepared.work()

    try:
        _jobs(request).submit(
            kind="character_generation",
            provider=prepared.provider,
            model=prepared.model,
            work=observed_work,
            job_id=job_id,
            acceptance_run_id=acceptance_run_id,
            on_state_change=app.on_job_state_change(acceptance_run_id, job_id),
        )
    except WebApplicationError as error:
        current = app.get(acceptance_run_id)
        if current.get("status") in {"SUBMITTING", "PENDING", "RUNNING"}:
            app.mark_submission_failed(acceptance_run_id, job_id, error)
        raise
    finally:
        app.finish_submission(acceptance_run_id)
    return _status_dto(app, _jobs(request), acceptance_run_id)


@router.get(
    "/runs/{acceptance_run_id}",
    response_model=LiveAcceptanceRunStatusDTO,
    responses={404: {"description": "Acceptance run not found"}},
)
def get_live_acceptance_run(
    acceptance_run_id: str,
    request: Request,
) -> LiveAcceptanceRunStatusDTO:
    _ensure_enabled_and_local(request)
    return _status_dto(_acceptance(request), _jobs(request), acceptance_run_id)


def _status_dto(
    application: LiveAcceptanceApplication,
    registry: LiveJobRegistry,
    acceptance_run_id: str,
) -> LiveAcceptanceRunStatusDTO:
    record, snapshot, diagnostic_state = application.status(acceptance_run_id, registry)
    if diagnostic_state == "RECORDING_ERROR":
        record = dict(record)
        record["status"] = "UNKNOWN"
        record["error_code"] = "LIVE_ACCEPTANCE_STATE_MISMATCH"
        record["reason_code"] = "PERSISTED_AND_PROCESS_STATE_DIVERGED"
    return LiveAcceptanceRunStatusDTO(
        schema_version="web-live-acceptance/0.1",
        acceptance_run_id=str(record["acceptance_run_id"]),
        job_id=record.get("job_id"),
        status=record["status"],
        diagnostic_state=diagnostic_state,
        provider=record.get("provider"),
        model=record.get("model"),
        phase=record.get("phase"),
        error_code=record.get("error_code"),
        reason_code=record.get("reason_code"),
        failure_diagnostic=record.get("failure_diagnostic"),
        audit_reference=str(record["audit_reference"]),
        created_at=str(record["created_at"]),
        submitted_at=record.get("submitted_at"),
        started_at=record.get("started_at"),
        finished_at=record.get("finished_at"),
        updated_at=str(record["updated_at"]),
        provider_attempt_count=int(record["provider_attempt_count"]),
        completed_provider_attempt_count=int(
            record["completed_provider_attempt_count"]
        ),
        unknown_provider_attempt_count=int(record["unknown_provider_attempt_count"]),
        invocation_count=int(record["invocation_count"]),
        reported_usage_count=int(record["reported_usage_count"]),
        known_input_tokens=record["known_input_tokens"],
        known_output_tokens=record["known_output_tokens"],
        known_total_tokens=record["known_total_tokens"],
        usage_complete=record["usage_complete"],
        result_available=(
            snapshot is not None
            and snapshot.status == "SUCCEEDED"
            and snapshot.result is not None
        ),
        live_job_status=snapshot.status if snapshot is not None else None,
        poll_after_ms=snapshot.poll_after_ms if snapshot is not None else None,
        attempts=record["attempts"],
    )


def _is_loopback(value: str | None) -> bool:
    if not value:
        return False
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _is_local_host_name(value: str | None) -> bool:
    if not value:
        return False
    if value.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


__all__ = ["router"]
