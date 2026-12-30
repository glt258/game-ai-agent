from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Request

from agents.character_generation_v2_checkpoints import CharacterGenerationCheckpoint

from ..errors import WebApplicationError, map_persistence_exception
from ..local_access import require_local_studio_request
from ..mappers.character_generation import (
    to_character_draft_proposal_validation_response,
    to_character_generation_response,
    to_error_response,
)
from ..schemas.character_proposals import (
    CharacterDraftProposalCanonCreateRequestDTO,
    CharacterDraftProposalCanonUpdateRequestDTO,
    CharacterDraftProposalListResponseDTO,
    CharacterDraftProposalRecordDTO,
    CharacterDraftProposalRejectRequestDTO,
    CharacterDraftProposalReviewRequestDTO,
    CharacterDraftProposalSaveRequestDTO,
    CharacterDraftProposalUpdateRequestDTO,
    CharacterEditSuggestionJobRequestDTO,
)
from ..schemas.characters import (
    CharacterGenerationProposalResponseDTO,
    CharacterGenerationRequestDTO,
    CharacterGenerationResponseDTO,
)
from ..schemas.common import ErrorResponseDTO
from ..schemas.live_jobs import (
    LiveJobAcceptedDTO,
    LiveJobFailoverDTO,
    LiveJobStatusDTO,
)
from ..schemas.validation import (
    CharacterDraftProposalValidationRequestDTO,
    CharacterDraftProposalValidationResponseDTO,
)
from ..services.character_draft_proposals import CharacterDraftProposalSaveService
from ..services.character_generation_v2_production import (
    CharacterGenerationApplication,
    PreparedCharacterGenerationJob,
)
from ..services.live_jobs import LiveJobRegistry, LiveJobSnapshot

router = APIRouter(prefix="/characters", tags=["characters"])


def _service(request: Request) -> CharacterGenerationApplication:
    return request.app.state.character_generation


def _validation_service(request: Request):
    return request.app.state.character_validation


def _proposal_service(request: Request) -> CharacterDraftProposalSaveService:
    return request.app.state.character_draft_proposals


def _proposal_call(operation: Callable[[], Any]) -> Any:
    try:
        return operation()
    except WebApplicationError:
        raise
    except Exception as error:
        raise map_persistence_exception(error) from error


def _jobs(request: Request) -> LiveJobRegistry:
    return request.app.state.live_jobs


def _accepted(snapshot: LiveJobSnapshot) -> LiveJobAcceptedDTO:
    return LiveJobAcceptedDTO(
        schema_version="web-live-job/0.2",
        job_id=snapshot.job_id,
        kind=snapshot.kind,
        status=snapshot.status,
        provider=snapshot.provider,
        model=snapshot.model,
        poll_after_ms=snapshot.poll_after_ms,
    )


def _job_failed_stage(snapshot: LiveJobSnapshot) -> str | None:
    if snapshot.error is None:
        return None
    for key in ("failure_phase", "failure_stage"):
        value = snapshot.error.details.get(key)
        if isinstance(value, str) and value:
            return value
    return snapshot.error.stage


def _failover_status(
    snapshot: LiveJobSnapshot,
    request: Request | None,
    result: dict[str, Any] | None,
) -> tuple[LiveJobFailoverDTO | None, bool]:
    from agents.provider_failover import trigger_label

    service = _service(request) if request is not None else None
    request_id = snapshot.request_id or snapshot.job_id
    pending = (
        service.failover_confirmation_store.get(request_id)
        if service is not None
        and getattr(service, "failover_confirmation_store", None) is not None
        else None
    )
    confirmation_required = False
    failover: LiveJobFailoverDTO | None = None
    if snapshot.error is not None:
        details = snapshot.error.details
        trigger = details.get("failover_trigger")
        if snapshot.error.code == "FALLBACK_CONFIRMATION_REQUIRED":
            if request is None:
                confirmation_required = bool(details.get("fallback_confirmation_required", True))
            else:
                confirmation_required = pending is not None and pending.source_job_id == snapshot.job_id
        if isinstance(trigger, str) or snapshot.error.code in {
            "FALLBACK_CONFIRMATION_REQUIRED",
            "PROVIDER_FAILOVER_FAILED",
        }:
            failover = LiveJobFailoverDTO(
                state=(
                    "CONFIRMATION_REQUIRED"
                    if snapshot.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
                    else "FAILED"
                ),
                stage=(
                    details.get("failure_phase")
                    if isinstance(details.get("failure_phase"), str)
                    else snapshot.error.stage
                ),
                trigger=trigger if isinstance(trigger, str) else None,
                trigger_label=(
                    trigger_label(trigger) if isinstance(trigger, str) else None
                ),
                primary_provider=(
                    details.get("primary_provider")
                    if isinstance(details.get("primary_provider"), str)
                    else None
                ),
                primary_model=(
                    details.get("primary_model")
                    if isinstance(details.get("primary_model"), str)
                    else None
                ),
                fallback_provider=(
                    details.get("fallback_provider")
                    if isinstance(details.get("fallback_provider"), str)
                    else None
                ),
                fallback_model=(
                    details.get("fallback_model")
                    if isinstance(details.get("fallback_model"), str)
                    else None
                ),
                reason=(
                    details.get("failover_trigger_label")
                    if isinstance(details.get("failover_trigger_label"), str)
                    else None
                ),
                primary_failure_code=(
                    details.get("primary_failure_code")
                    if isinstance(details.get("primary_failure_code"), str)
                    else None
                ),
                fallback_failure_code=(
                    details.get("fallback_failure_code")
                    if isinstance(details.get("fallback_failure_code"), str)
                    else None
                ),
                confirmation_required=confirmation_required,
            )
    if failover is None and snapshot.progress is not None:
        progress = snapshot.progress
        if progress.failover_state is not None:
            failover = LiveJobFailoverDTO(
                state=progress.failover_state,
                stage=progress.failover_stage,
                trigger=progress.failover_trigger,
                trigger_label=(
                    trigger_label(progress.failover_trigger)
                    if progress.failover_trigger
                    else None
                ),
                primary_provider=progress.failover_primary_provider,
                primary_model=progress.failover_primary_model,
                fallback_provider=progress.failover_fallback_provider,
                fallback_model=progress.failover_fallback_model,
                reason=progress.failover_reason,
                # Progress can arrive after timeout or cancellation. Only a published
                # confirmation error grants a user action on a terminal job.
                confirmation_required=False,
            )
    if failover is None and result is not None:
        audit = result.get("audit")
        if isinstance(audit, dict) and isinstance(audit.get("failover"), dict):
            info = audit["failover"]
            trigger = info.get("trigger")
            failover = LiveJobFailoverDTO(
                state="COMPLETED",
                stage=None,
                trigger=trigger if isinstance(trigger, str) else None,
                trigger_label=trigger_label(trigger) if isinstance(trigger, str) else None,
                primary_provider=info.get("original_provider"),
                primary_model=info.get("original_model"),
                fallback_provider=info.get("fallback_provider"),
                fallback_model=info.get("fallback_model"),
                reason=None,
                confirmation_required=False,
            )
    return failover, confirmation_required


def _status(snapshot: LiveJobSnapshot, request: Request | None = None) -> LiveJobStatusDTO:
    result = snapshot.result.model_dump() if snapshot.result is not None else None
    error = None
    if snapshot.error is not None:
        error = to_error_response(snapshot.error).error
    failed_stage = _job_failed_stage(snapshot)
    resume_available = False
    resume_stage: str | None = None
    if request is not None and snapshot.status == "FAILED" and snapshot.kind == "character_generation":
        service = _service(request)
        checkpoint_store = getattr(service, "checkpoint_store", None)
        if checkpoint_store is not None:
            checkpoint = checkpoint_store.get(snapshot.request_id or snapshot.job_id)
            if checkpoint is not None and checkpoint.source_job_id == snapshot.job_id:
                resume_available = True
                resume_stage = checkpoint.next_stage
    failover, fallback_confirmation_required = _failover_status(
        snapshot, request, result
    )
    return LiveJobStatusDTO(
        schema_version="web-live-job/0.2",
        job_id=snapshot.job_id,
        kind=snapshot.kind,
        status=snapshot.status,
        provider=snapshot.provider,
        model=snapshot.model,
        elapsed_ms=snapshot.elapsed_ms,
        current_phase=(
            snapshot.progress.current_generation_phase
            if snapshot.progress is not None
            else None
        ),
        result=result,
        error=error,
        failed_stage=failed_stage,
        resume_available=resume_available,
        resume_stage=resume_stage,
        failover=failover,
        fallback_confirmation_required=fallback_confirmation_required,
    )


@router.post(
    "/generate",
    response_model=CharacterGenerationResponseDTO | CharacterGenerationProposalResponseDTO,
    dependencies=[Depends(require_local_studio_request)],
    responses={
        422: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
        502: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
        504: {"model": ErrorResponseDTO},
    },
)
def generate(
    payload: CharacterGenerationRequestDTO,
    request: Request,
) -> CharacterGenerationResponseDTO | CharacterGenerationProposalResponseDTO:
    result = _service(request).generate(payload)
    return to_character_generation_response(payload, result)


@router.post(
    "/generate/jobs",
    response_model=LiveJobAcceptedDTO,
    status_code=202,
    dependencies=[Depends(require_local_studio_request)],
    responses={
        422: {"model": ErrorResponseDTO},
        429: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
    },
)
def submit_generation_job(
    payload: CharacterGenerationRequestDTO,
    request: Request,
) -> LiveJobAcceptedDTO:
    return _accepted(
        _service(request).submit_live_job(
            payload,
            _jobs(request),
            job_id=payload.request_id,
        )
    )


@router.get(
    "/generate/jobs/{job_id}",
    response_model=LiveJobStatusDTO,
    responses={404: {"model": ErrorResponseDTO}},
)
def get_generation_job(job_id: str, request: Request) -> LiveJobStatusDTO:
    return _status(_jobs(request).get(job_id), request)


@router.post(
    "/generate/jobs/{job_id}/cancel",
    response_model=LiveJobStatusDTO,
    dependencies=[Depends(require_local_studio_request)],
    responses={404: {"model": ErrorResponseDTO}},
)
def cancel_generation_job(job_id: str, request: Request) -> LiveJobStatusDTO:
    snapshot = _jobs(request).cancel(job_id)
    _dismiss_confirmation(snapshot, request)
    return _status(snapshot, request)


def _dismiss_confirmation(snapshot: LiveJobSnapshot, request: Request) -> None:
    if snapshot.kind == "character_generation" and snapshot.status == "FAILED":
        _service(request).dismiss_pending_failover(
            snapshot.request_id or snapshot.job_id, source_job_id=snapshot.job_id
        )


def _submit_recovery(
    jobs: LiveJobRegistry,
    service: CharacterGenerationApplication,
    prepared: PreparedCharacterGenerationJob,
    job_id: str,
    checkpoint: CharacterGenerationCheckpoint | None,
) -> LiveJobSnapshot:
    """Reserve the same checkpoint for resume and confirmed fallback before enqueueing."""
    store = service.checkpoint_store
    if checkpoint is not None and not store.claim_resume(checkpoint, job_id):
        raise WebApplicationError(
            "CHECKPOINT_RECOVERY_IN_PROGRESS",
            "检查点已更新或正在恢复，请刷新任务状态。",
            status_code=409, stage="checkpoint_recovery", retryable=True,
        )
    try:
        return jobs.submit(
            kind="character_generation",
            provider=prepared.provider,
            model=prepared.model,
            work=prepared.work,
            job_id=job_id,
            request_id=prepared.request_id,
            timeout_seconds=prepared.timeout_seconds,
        )
    except BaseException:
        if checkpoint is not None:
            store.release_resume(checkpoint, job_id)
        raise


@router.post(
    "/generate/jobs/{job_id}/resume",
    response_model=LiveJobAcceptedDTO,
    status_code=202,
    dependencies=[Depends(require_local_studio_request)],
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        429: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
    },
)
def resume_generation_job(job_id: str, request: Request) -> LiveJobAcceptedDTO:
    jobs = _jobs(request)
    snapshot = jobs.get(job_id)
    if snapshot.kind != "character_generation":
        raise WebApplicationError(
            "LIVE_JOB_NOT_RESUMABLE",
            "只有角色生成任务支持从失败阶段继续。",
            status_code=409,
            stage="checkpoint_recovery",
            retryable=False,
        )
    if snapshot.status != "FAILED":
        raise WebApplicationError(
            "LIVE_JOB_NOT_RESUMABLE",
            "只有失败的角色生成任务支持从失败阶段继续。",
            status_code=409,
            stage="checkpoint_recovery",
            retryable=False,
        )
    service = _service(request)
    checkpoint_store = getattr(service, "checkpoint_store", None)
    if checkpoint_store is None:
        raise WebApplicationError(
            "CHECKPOINT_NOT_AVAILABLE",
            "没有可用的阶段检查点，无法从失败阶段继续。",
            status_code=409,
            stage="checkpoint_recovery",
            retryable=False,
        )
    request_id = snapshot.request_id or job_id
    checkpoint, existing_resumed_id = checkpoint_store.resume_target(request_id, job_id)
    if existing_resumed_id is not None:
        try:
            existing = jobs.get(existing_resumed_id)
        except WebApplicationError as error:
            # A reservation is visible before submit. A missing job is not permission to retry.
            if error.code != "LIVE_JOB_NOT_FOUND":
                raise
            raise WebApplicationError(
                "CHECKPOINT_RECOVERY_IN_PROGRESS",
                "检查点正在提交，请稍后刷新任务状态。",
                status_code=409, stage="checkpoint_recovery", retryable=True,
            ) from error
        if existing.status in {"PENDING", "RUNNING"}:
            return _accepted(existing)
        # A queued child can be cancelled or time out before taking over the checkpoint.
        if checkpoint is not None:
            checkpoint_store.release_resume(checkpoint, existing_resumed_id)
    if checkpoint is None:
        raise WebApplicationError(
            "CHECKPOINT_NOT_AVAILABLE",
            "阶段检查点不存在、已过期或已成功恢复；系统没有自动重试付费生成。",
            status_code=409,
            stage="checkpoint_recovery",
            retryable=False,
        )
    prepared = service.prepare_resume_live_job(checkpoint)
    new_job_id = f"{job_id}-resume-{uuid4().hex[:12]}"
    resumed = _submit_recovery(jobs, service, prepared, new_job_id, checkpoint)
    service.dismiss_pending_failover(request_id, source_job_id=job_id)
    return _accepted(resumed)


@router.post(
    "/generate/jobs/{job_id}/confirm-fallback",
    response_model=LiveJobAcceptedDTO,
    status_code=202,
    dependencies=[Depends(require_local_studio_request)],
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        429: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
    },
)
def confirm_generation_fallback(job_id: str, request: Request) -> LiveJobAcceptedDTO:
    jobs = _jobs(request)
    snapshot = jobs.get(job_id)
    if (
        snapshot.kind != "character_generation"
        or snapshot.status != "FAILED"
        or snapshot.error is None
        or snapshot.error.code != "FALLBACK_CONFIRMATION_REQUIRED"
    ):
        raise WebApplicationError(
            "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
            "只有失败并等待确认的角色生成任务可以切换至备用模型。",
            status_code=409,
            stage="failover_confirmation",
            retryable=False,
        )
    service = _service(request)
    request_id = snapshot.request_id or job_id
    store = service.failover_confirmation_store
    pending = store.get(request_id)
    if pending is None or pending.source_job_id != job_id:
        raise WebApplicationError(
            "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
            "本次任务的备用模型确认已失效，未提交新任务。",
            status_code=409, stage="failover_confirmation", retryable=False,
        )
    new_job_id = f"{job_id}-fallback-{uuid4().hex[:12]}"
    if not store.claim(pending, new_job_id):
        raise WebApplicationError(
            "FALLBACK_CONFIRMATION_IN_PROGRESS",
            "该确认正在处理或已更新，请刷新任务状态。",
            status_code=409, stage="failover_confirmation", retryable=True,
        )
    try:
        checkpoint = None
        if pending.checkpoint_stage is not None:
            checkpoint = service.checkpoint_store.get(request_id)
        prepared = service.prepare_confirmed_fallback_live_job(
            request_id, pending=pending, checkpoint=checkpoint
        )
        if store.get(request_id) is not pending:
            raise WebApplicationError(
                "FALLBACK_CONFIRMATION_NOT_AVAILABLE",
                "准备期间确认已过期或被替换，未提交新任务。",
                status_code=409, stage="failover_confirmation", retryable=False,
            )
        resumed = _submit_recovery(jobs, service, prepared, new_job_id, checkpoint)
    except BaseException:
        store.rollback(pending, new_job_id)
        raise
    store.commit(pending, new_job_id)
    return _accepted(resumed)


@router.post(
    "/generate/jobs/{job_id}/dismiss-fallback",
    response_model=LiveJobStatusDTO,
    dependencies=[Depends(require_local_studio_request)],
    responses={404: {"model": ErrorResponseDTO}},
)
def dismiss_generation_fallback(job_id: str, request: Request) -> LiveJobStatusDTO:
    jobs = _jobs(request)
    snapshot = jobs.get(job_id)
    _dismiss_confirmation(snapshot, request)
    return _status(snapshot, request)


@router.post(
    "/proposals/validate",
    response_model=CharacterDraftProposalValidationResponseDTO,
    responses={
        422: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
    },
)
def validate_proposal(
    payload: CharacterDraftProposalValidationRequestDTO,
    request: Request,
) -> CharacterDraftProposalValidationResponseDTO:
    result = _validation_service(request).validate_proposal(payload)
    return to_character_draft_proposal_validation_response(
        status=result.status,
        missing_fields=result.missing_fields,
        draft=result.draft,
        validation=result.validation,
    )


@router.get("/proposals", response_model=CharacterDraftProposalListResponseDTO)
def list_saved_proposals(request: Request) -> CharacterDraftProposalListResponseDTO:
    return _proposal_call(lambda: _proposal_service(request).list())


@router.post(
    "/proposals",
    response_model=CharacterDraftProposalRecordDTO,
    status_code=201,
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
    },
)
def save_proposal(
    payload: CharacterDraftProposalSaveRequestDTO,
    request: Request,
) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(lambda: _proposal_service(request).create(payload))


@router.get(
    "/proposals/{proposal_id}",
    response_model=CharacterDraftProposalRecordDTO,
    responses={404: {"model": ErrorResponseDTO}, 500: {"model": ErrorResponseDTO}},
)
def open_saved_proposal(proposal_id: str, request: Request) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(lambda: _proposal_service(request).open(proposal_id))


@router.put(
    "/proposals/{proposal_id}",
    response_model=CharacterDraftProposalRecordDTO,
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        422: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
    },
)
def update_saved_proposal(
    proposal_id: str,
    payload: CharacterDraftProposalUpdateRequestDTO,
    request: Request,
) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(lambda: _proposal_service(request).update(proposal_id, payload))


@router.post(
    "/proposals/{proposal_id}/edit-suggestions/jobs",
    response_model=LiveJobAcceptedDTO,
    status_code=202,
    dependencies=[Depends(require_local_studio_request)],
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        422: {"model": ErrorResponseDTO},
        429: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
    },
)
def submit_existing_character_edit_suggestion_job(
    proposal_id: str,
    payload: CharacterEditSuggestionJobRequestDTO,
    request: Request,
) -> LiveJobAcceptedDTO:
    prepared = _service(request).prepare_edit_suggestion_job(
        _proposal_service(request),
        proposal_id,
        payload,
    )
    snapshot = _jobs(request).submit(
        kind="character_edit_suggestion",
        provider=prepared.provider,
        model=prepared.model,
        work=prepared.work,
        job_id=payload.request_id,
    )
    return _accepted(snapshot)


@router.post(
    "/proposals/{proposal_id}/validate",
    response_model=CharacterDraftProposalRecordDTO,
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        422: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
    },
)
def validate_saved_proposal(
    proposal_id: str,
    payload: CharacterDraftProposalReviewRequestDTO,
    request: Request,
) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(
        lambda: _proposal_service(request).validate(proposal_id, payload.confirmation)
    )


@router.post(
    "/proposals/{proposal_id}/create-canon",
    response_model=CharacterDraftProposalRecordDTO,
    dependencies=[Depends(require_local_studio_request)],
)
def create_new_character_canon(
    proposal_id: str,
    payload: CharacterDraftProposalCanonCreateRequestDTO,
    request: Request,
) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(
        lambda: _proposal_service(request).create_new_canon(
            proposal_id, payload.expected_revision, payload.confirmation, payload.combat_reason,
        )
    )


@router.post(
    "/proposals/{proposal_id}/update-canon",
    response_model=CharacterDraftProposalRecordDTO,
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        422: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
    },
)
def update_existing_character_canon(
    proposal_id: str,
    payload: CharacterDraftProposalCanonUpdateRequestDTO,
    request: Request,
) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(
        lambda: _proposal_service(request).update_existing_canon(
            proposal_id,
            payload.expected_revision,
            payload.confirmation,
        )
    )


@router.post(
    "/proposals/{proposal_id}/reject",
    response_model=CharacterDraftProposalRecordDTO,
    responses={
        404: {"model": ErrorResponseDTO},
        409: {"model": ErrorResponseDTO},
        500: {"model": ErrorResponseDTO},
    },
)
def reject_saved_proposal(
    proposal_id: str,
    payload: CharacterDraftProposalRejectRequestDTO,
    request: Request,
) -> CharacterDraftProposalRecordDTO:
    return _proposal_call(
        lambda: _proposal_service(request).reject(proposal_id, payload.expected_revision)
    )


