from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request

from ..errors import WebApplicationError, map_persistence_exception
from ..mappers.character_generation import (
    to_character_draft_proposal_validation_response,
    to_character_generation_response,
    to_error_response,
)
from ..schemas.character_proposals import (
    CharacterDraftProposalCanonUpdateRequestDTO,
    CharacterDraftProposalListResponseDTO,
    CharacterDraftProposalRecordDTO,
    CharacterDraftProposalRejectRequestDTO,
    CharacterDraftProposalReviewRequestDTO,
    CharacterDraftProposalSaveRequestDTO,
    CharacterEditSuggestionJobRequestDTO,
    CharacterDraftProposalUpdateRequestDTO,
)
from ..schemas.character_skill import (
    CharacterKitRoleCoverageRequestDTO,
    CharacterKitRoleCoverageResponseDTO,
    CharacterKitValidationRequestDTO,
    CharacterKitValidationResponseDTO,
    CharacterSkillContextRequestDTO,
    CharacterSkillContextResponseDTO,
    CharacterSkillDesignRequestDTO,
    CharacterSkillDesignResponseDTO,
    CharacterSkillMetaDTO,
)
from ..schemas.characters import (
    CharacterGenerationProposalResponseDTO,
    CharacterGenerationRequestDTO,
    CharacterGenerationResponseDTO,
)
from ..schemas.common import ErrorResponseDTO
from ..schemas.live_jobs import (
    LiveJobAcceptedDTO,
    LiveJobStatusDTO,
    SkillLiveJobAcceptedDTO,
    SkillLiveJobStatusDTO,
)
from ..schemas.validation import (
    CharacterDraftProposalValidationRequestDTO,
    CharacterDraftProposalValidationResponseDTO,
)
from ..services.character_draft_proposals import CharacterDraftProposalSaveService
from ..services.character_generation_v2_production import CharacterGenerationApplication
from ..services.character_kit_evaluation import CharacterKitRoleCoverageApplication
from ..services.character_skill_design import CharacterSkillDesignApplication
from ..services.live_jobs import LiveJobRegistry, LiveJobSnapshot

router = APIRouter(prefix="/characters", tags=["characters"])
character_skill_router = APIRouter(prefix="/characters", tags=["characters"])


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


def _skill_design(request: Request) -> CharacterSkillDesignApplication:
    return request.app.state.character_skill_design


def _character_kit_evaluation(request: Request) -> CharacterKitRoleCoverageApplication:
    return request.app.state.character_kit_evaluation


def _skill_job_accepted(snapshot: LiveJobSnapshot) -> SkillLiveJobAcceptedDTO:
    return SkillLiveJobAcceptedDTO(
        schema_version="web-live-skill-job/0.1",
        job_id=snapshot.job_id,
        kind=snapshot.kind,
        status=snapshot.status,
        provider=snapshot.provider,
        model=snapshot.model,
        poll_after_ms=snapshot.poll_after_ms,
    )


def _skill_job_status(snapshot: LiveJobSnapshot) -> SkillLiveJobStatusDTO:
    result = snapshot.result.model_dump() if snapshot.result is not None else None
    error = to_error_response(snapshot.error).error if snapshot.error is not None else None
    return SkillLiveJobStatusDTO(
        schema_version="web-live-skill-job/0.1",
        job_id=snapshot.job_id,
        kind=snapshot.kind,
        status=snapshot.status,
        provider=snapshot.provider,
        model=snapshot.model,
        elapsed_ms=snapshot.elapsed_ms,
        result=result,
        error=error,
    )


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


def _status(snapshot: LiveJobSnapshot) -> LiveJobStatusDTO:
    result = snapshot.result.model_dump() if snapshot.result is not None else None
    error = None
    if snapshot.error is not None:
        error = to_error_response(snapshot.error).error
    return LiveJobStatusDTO(
        schema_version="web-live-job/0.2",
        job_id=snapshot.job_id,
        kind=snapshot.kind,
        status=snapshot.status,
        provider=snapshot.provider,
        model=snapshot.model,
        elapsed_ms=snapshot.elapsed_ms,
        result=result,
        error=error,
    )


@router.post(
    "/generate",
    response_model=CharacterGenerationResponseDTO | CharacterGenerationProposalResponseDTO,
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
    return _accepted(_service(request).submit_live_job(payload, _jobs(request)))


@router.get(
    "/generate/jobs/{job_id}",
    response_model=LiveJobStatusDTO,
    responses={404: {"model": ErrorResponseDTO}},
)
def get_generation_job(job_id: str, request: Request) -> LiveJobStatusDTO:
    return _status(_jobs(request).get(job_id))


@character_skill_router.post(
    "/skill-context",
    response_model=CharacterSkillContextResponseDTO,
    responses={422: {"model": ErrorResponseDTO}},
)
def get_character_skill_context(
    payload: CharacterSkillContextRequestDTO,
    request: Request,
) -> CharacterSkillContextResponseDTO:
    return _skill_design(request).context(payload)


@character_skill_router.get("/skill-meta", response_model=CharacterSkillMetaDTO)
def get_character_skill_meta(request: Request) -> CharacterSkillMetaDTO:
    return _skill_design(request).meta()


@character_skill_router.post(
    "/skill-design",
    response_model=CharacterSkillDesignResponseDTO,
    responses={422: {"model": ErrorResponseDTO}, 503: {"model": ErrorResponseDTO}},
)
def design_character_skill(
    payload: CharacterSkillDesignRequestDTO,
    request: Request,
) -> CharacterSkillDesignResponseDTO:
    return _skill_design(request).design(payload)


@character_skill_router.post(
    "/skill-design/jobs",
    response_model=SkillLiveJobAcceptedDTO,
    status_code=202,
    responses={
        422: {"model": ErrorResponseDTO},
        429: {"model": ErrorResponseDTO},
        503: {"model": ErrorResponseDTO},
    },
)
def submit_character_skill_design_job(
    payload: CharacterSkillDesignRequestDTO,
    request: Request,
) -> SkillLiveJobAcceptedDTO:
    snapshot = _skill_design(request).submit_live_job(payload, _jobs(request))
    return _skill_job_accepted(snapshot)


@character_skill_router.get(
    "/skill-design/jobs/{job_id}",
    response_model=SkillLiveJobStatusDTO,
    responses={404: {"model": ErrorResponseDTO}},
)
def get_character_skill_design_job(
    job_id: str,
    request: Request,
) -> SkillLiveJobStatusDTO:
    return _skill_job_status(_jobs(request).get(job_id))


@router.post(
    "/character-kit/evaluate",
    response_model=CharacterKitRoleCoverageResponseDTO,
    responses={422: {"model": ErrorResponseDTO}},
)
def evaluate_character_kit_role_coverage(
    payload: CharacterKitRoleCoverageRequestDTO,
    request: Request,
) -> CharacterKitRoleCoverageResponseDTO:
    return _character_kit_evaluation(request).evaluate(payload)


@character_skill_router.post(
    "/skill-kit/validate",
    response_model=CharacterKitValidationResponseDTO,
    responses={422: {"model": ErrorResponseDTO}},
)
def validate_character_skill_kit(
    payload: CharacterKitValidationRequestDTO,
    request: Request,
) -> CharacterKitValidationResponseDTO:
    return _skill_design(request).validate_kit(payload)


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


