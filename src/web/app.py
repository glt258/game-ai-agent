from __future__ import annotations

import json
import logging
import os
import traceback
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware

from along_street_resources import data_root
from persistence import CURRENT_SCHEMA_VERSION
from persistence.errors import PersistenceConfigurationError
from persistence.sqlite_safety import (
    SQLiteSafetyError,
    reject_recovery_only_database,
    verify_database_watermark,
)
from persistence.sqlite_store import inspect_sqlite_database
from runtime_paths import resolve_database_path

from .errors import WebApplicationError
from .mappers.character_generation import to_error_response
from .routes.art_assets import router as art_assets_router
from .routes.canon import router as canon_router
from .routes.characters import character_skill_router, router as characters_router
from .routes.combat_designer import router as combat_designer_router
from .routes.live_acceptance import router as live_acceptance_router
from .routes.llm_provider_settings import router as llm_provider_settings_router
from .routes.pdf_exports import router as pdf_export_router
from .routes.reference_characters import router as reference_characters_router
from .routes.saved_characters import router as saved_characters_router
from .routes.skills import router as skills_router
from .routes.system import router as system_router
from .routes.validation import router as validation_router
from .schemas.common import ErrorBodyDTO, ErrorResponseDTO
from .services.art_assets import ArtAssetApplication
from .services.canon import CanonReadApplication
from .services.character_canon_updates import CanonCharacterUpdateApplication
from .services.character_draft_proposals import CharacterDraftProposalSaveService
from .services.character_generation_v2_production import (
    CharacterGenerationApplication,
    build_character_generation_v2_application,
)
from .services.character_kit_evaluation import CharacterKitRoleCoverageApplication
from .services.character_skill_design import CharacterSkillDesignApplication
from .services.character_validation import CharacterValidationApplication
from .services.combat_designer import CombatSkillKitDesignerApplication
from .services.combat_world import LocalCombatWorldAdapter
from .services.live_acceptance import LiveAcceptanceApplication
from .services.live_jobs import LiveJobRegistry
from .services.llm_provider_settings import LLMProviderSettingsService
from .services.pdf_exports import PDFExportApplication
from .services.reference_characters import ReferenceCharacterReadApplication
from .services.saved_characters import StudioSaveService
from .services.skill_playground import SkillPlaygroundApplication
from .services.stage_response_artifacts import StageResponseArtifactStore

LOGGER = logging.getLogger(__name__)


def _internal_error_response(
    request: Request,
    error: Exception,
    *,
    reason_code: str,
) -> JSONResponse:
    """Return a stable safe 500 and log stack frames without exception text or locals."""

    diagnostic_reference = uuid4().hex
    route = request.scope.get("route")
    route_path = getattr(route, "path", "unknown_route")
    frames = [
        {
            "file": Path(frame.filename).name[:128] or "<unknown>",
            "function": frame.name[:128] or "<unknown>",
            "line": frame.lineno,
        }
        for frame in traceback.extract_tb(error.__traceback__)
    ]
    event_name = (
        "web_error_envelope_failed"
        if reason_code == "ERROR_ENVELOPE_SERIALIZATION_FAILED"
        else "web_unhandled_exception"
    )
    LOGGER.error(
        "%s %s",
        event_name,
        json.dumps(
            {
                "diagnostic_reference": diagnostic_reference,
                "method": request.method,
                "route": route_path,
                "exception_type": type(error).__name__,
                "reason_code": reason_code,
                "traceback_frames": frames,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        ),
    )
    payload = ErrorResponseDTO(
        error=ErrorBodyDTO(
            code="INTERNAL_ERROR",
            status_code=500,
            message=(
                f"服务处理请求时发生内部错误，诊断编号：{diagnostic_reference}。"
                "本次模型是否已调用未知，请先检查诊断后再决定是否重试。"
            ),
            stage="web",
            retryable=False,
            details={
                "diagnostic_reference": diagnostic_reference,
                "reason_code": reason_code,
                "exception_type": type(error).__name__,
                "provider_call_status": "UNKNOWN",
                "provider_http_status": None,
                "attempt_count": None,
                "retry_count": None,
            },
        )
    )
    return JSONResponse(status_code=500, content=jsonable_encoder(payload))


def _database_path(value: str | Path | None) -> Path:
    return resolve_database_path(value)


def _validation_error_response(error: RequestValidationError) -> JSONResponse:
    fields: list[dict[str, str]] = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ()))
        message = item.get("msg")
        fields.append(
            {
                "field": location,
                "message": message if isinstance(message, str) else "invalid request field",
            }
        )
    body = ErrorResponseDTO(
        error=ErrorBodyDTO(
            code="REQUEST_VALIDATION_ERROR",
            status_code=422,
            message="Request validation failed.",
            stage="request",
            retryable=False,
            details={"fields": fields},
        )
    )
    return JSONResponse(status_code=422, content=body.model_dump())


def create_app(
    generation_service: CharacterGenerationApplication | None = None,
    *,
    validation_service: CharacterValidationApplication | None = None,
    reference_service: ReferenceCharacterReadApplication | None = None,
    canon_service: CanonReadApplication | None = None,
    canon_update_service: CanonCharacterUpdateApplication | None = None,
    canon_write_root: str | Path | None = None,
    combat_designer_service: CombatSkillKitDesignerApplication | None = None,
    combat_world_adapter: LocalCombatWorldAdapter | None = None,
    live_job_registry: LiveJobRegistry | None = None,
    llm_provider_settings: LLMProviderSettingsService | None = None,
    generation_mode: str = "offline",
    live_acceptance_enabled: bool | None = None,
    cors_origins: Sequence[str] = (),
    database_path: str | Path | None = None,
    skill_playground_service: SkillPlaygroundApplication | None = None,
) -> FastAPI:
    """Build an isolated Web app without import-time provider calls."""

    provider_settings = llm_provider_settings or LLMProviderSettingsService()
    if live_acceptance_enabled is None:
        acceptance_flag = os.environ.get("NPC_WEB_LIVE_ACCEPTANCE_ENABLED", "0")
        if acceptance_flag not in {"0", "1"}:
            raise ValueError("NPC_WEB_LIVE_ACCEPTANCE_ENABLED must be 0 or 1")
        acceptance_enabled = acceptance_flag == "1"
    elif isinstance(live_acceptance_enabled, bool):
        acceptance_enabled = live_acceptance_enabled
    else:
        raise TypeError("live_acceptance_enabled must be a boolean")
    if generation_service is None:
        live_configuration = (
            provider_settings.resolve_for_live()
            if generation_mode == "live"
            else None
        )
        service = build_character_generation_v2_application(
            generation_mode=generation_mode,
            live_provider_route=(
                live_configuration.route if live_configuration is not None else None
            ),
            live_api_key=(
                live_configuration.api_key if live_configuration is not None else None
            ),
            live_provider_resolver=provider_settings.resolve_for_live,
        )
    elif isinstance(generation_service, CharacterGenerationApplication):
        service = generation_service
        if service.generation_mode == "offline" and service.live_provider_resolver is None:
            service.live_provider_resolver = provider_settings.resolve_for_live
    else:
        raise TypeError(
            "generation_service must use the Character Generation V2 application"
        )
    validation = validation_service or CharacterValidationApplication(
        checker=service.checker,
        evaluation_runner=service.evaluation_runner,
    )
    references = reference_service or ReferenceCharacterReadApplication()
    canon = canon_service or CanonReadApplication()
    if canon_update_service is not None and canon_write_root is not None:
        raise ValueError("Provide canon_update_service or canon_write_root, not both.")
    canon_updates = canon_update_service or (
        CanonCharacterUpdateApplication(Path(canon_write_root), canon, validation.checker)
        if canon_write_root is not None
        else None
    )
    skill_playground = skill_playground_service or SkillPlaygroundApplication()
    character_skill_design = CharacterSkillDesignApplication(
        skill_playground=skill_playground
    )
    character_kit_evaluation = CharacterKitRoleCoverageApplication()
    live_jobs = live_job_registry or LiveJobRegistry.from_environment()
    saved_characters = StudioSaveService(_database_path(database_path))
    provider_store = getattr(provider_settings, "store", None)
    artifact_protector = getattr(provider_store, "protector", None)
    response_artifact_store = (
        StageResponseArtifactStore.for_current_user(artifact_protector)
        if artifact_protector is not None
        else None
    )
    combat_designer = combat_designer_service or CombatSkillKitDesignerApplication(
        saved_characters.database_path,
        world_adapter=combat_world_adapter,
        # COMPAT: 与同函数内 character_generation 的装配保持一致——只有显式
        # live 模式才注入真实 resolver。offline 模式下传 None，让服务层的
        # LLM_PROVIDER_UNCONFIGURED 守卫与模式守卫形成双重保险。
        live_provider_resolver=(
            provider_settings.resolve_for_live if generation_mode == "live" else None
        ),
        response_artifact_store=response_artifact_store,
        generation_mode=generation_mode,
    )
    character_draft_proposals = CharacterDraftProposalSaveService(
        saved_characters.database_path,
        validation,
        canon,
        canon_updates,
    )
    live_acceptance = LiveAcceptanceApplication(saved_characters.database_path)
    app = FastAPI(
        title="Game AI Agent Studio Web API",
        version="0.1.0",
        description="HTTP adapter over the Character Generation V2 production pipeline.",
    )
    app.state.character_generation = service
    app.state.skill_playground = skill_playground
    app.state.character_skill_design = character_skill_design
    app.state.character_kit_evaluation = character_kit_evaluation
    app.state.character_validation = validation
    app.state.reference_characters = references
    app.state.canon = canon
    app.state.canon_character_updates = canon_updates
    app.state.combat_designer = combat_designer
    app.state.live_jobs = live_jobs
    app.state.llm_provider_settings = provider_settings
    app.state.saved_characters = saved_characters
    app.state.art_assets = ArtAssetApplication(saved_characters.database_path, canon)
    app.state.character_draft_proposals = character_draft_proposals
    app.state.pdf_export = PDFExportApplication(canon, character_draft_proposals, combat_designer)
    app.state.live_acceptance = live_acceptance
    app.state.live_acceptance_enabled = acceptance_enabled
    app.include_router(system_router, prefix="/api")
    app.include_router(characters_router, prefix="/api")
    if skill_playground_service is not None:
        app.include_router(skills_router, prefix="/api")
        app.include_router(character_skill_router, prefix="/api")
    app.include_router(live_acceptance_router, prefix="/api")
    app.include_router(pdf_export_router, prefix="/api")
    app.include_router(llm_provider_settings_router, prefix="/api")
    app.include_router(validation_router, prefix="/api")
    app.include_router(reference_characters_router, prefix="/api")
    app.include_router(canon_router, prefix="/api")
    app.include_router(combat_designer_router, prefix="/api")
    app.include_router(saved_characters_router, prefix="/api")
    app.include_router(art_assets_router, prefix="/api")

    # Opening a UoW here applies schema creation/migration before serving requests.
    from persistence import PersistenceUnitOfWork

    with PersistenceUnitOfWork(saved_characters.database_path):
        pass
    if acceptance_enabled:
        app.router.add_event_handler("startup", live_acceptance.recover_after_restart)
    app.router.add_event_handler("startup", combat_designer.recover_after_restart)
    app.router.add_event_handler("shutdown", live_jobs.shutdown)
    app.router.add_event_handler("shutdown", combat_designer.shutdown)

    origins = tuple(origin for origin in cors_origins if origin)
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT"],
            allow_headers=["Content-Type"],
        )

    @app.exception_handler(WebApplicationError)
    async def web_error_handler(request: Request, error: WebApplicationError) -> JSONResponse:
        try:
            payload = to_error_response(error)
            return JSONResponse(
                status_code=error.status_code,
                content=jsonable_encoder(payload),
            )
        except Exception as serialization_error:
            return _internal_error_response(
                request,
                serialization_error,
                reason_code="ERROR_ENVELOPE_SERIALIZATION_FAILED",
            )

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(
        _request: Request,
        error: RequestValidationError,
    ) -> JSONResponse:
        return _validation_error_response(error)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, error: Exception) -> JSONResponse:
        return _internal_error_response(
            request,
            error,
            reason_code="UNHANDLED_WEB_EXCEPTION",
        )

    return app


def create_production_app(database_path: str | Path | None = None) -> FastAPI:
    """Build the production Studio only against an identified, eligible database."""

    selected_database_path = resolve_database_path(database_path)
    try:
        reject_recovery_only_database(selected_database_path)
    except SQLiteSafetyError as error:
        raise RuntimeError(
            "The configured Studio database is a protected recovery baseline."
        ) from error

    explicit_database_path = (
        database_path is not None
        or bool(os.environ.get("GAME_AI_AGENT_DB_PATH"))
        or bool(os.environ.get("GAME_AI_AGENT_DB_FILE_IDENTITY"))
    )
    expected_file_identity = os.environ.get("GAME_AI_AGENT_DB_FILE_IDENTITY")
    watermark_path = os.environ.get("GAME_AI_AGENT_DB_WATERMARK_PATH")
    backup_directory = os.environ.get("GAME_AI_AGENT_DB_BACKUP_DIRECTORY")
    if bool(watermark_path) != bool(backup_directory):
        raise RuntimeError(
            "Studio database safety requires both a recovery watermark and an automatic backup directory."
        )

    if explicit_database_path:
        try:
            binding = inspect_sqlite_database(selected_database_path)
        except PersistenceConfigurationError as error:
            raise RuntimeError(
                "The explicitly configured Studio database is unavailable; startup did not create or select another database."
            ) from error
        if binding.schema_version != CURRENT_SCHEMA_VERSION:
            raise RuntimeError(
                "The explicitly configured Studio database has an unsupported schema; startup did not migrate it."
            )
        if (
            expected_file_identity
            and binding.physical_file_identity != expected_file_identity
        ):
            raise RuntimeError(
                "The explicitly configured Studio database resolved to a different physical file than the launcher verified."
            )

    if watermark_path:
        try:
            verify_database_watermark(
                selected_database_path,
                watermark_path,
                require_production_eligible=True,
            )
        except SQLiteSafetyError as error:
            raise RuntimeError(
                "The configured Studio database failed its production recovery watermark check."
            ) from error

    canon_root = Path(str(data_root()))
    return create_app(
        database_path=database_path,
        combat_world_adapter=LocalCombatWorldAdapter(root=canon_root),
        canon_write_root=canon_root,
    )


__all__ = ["create_app", "create_production_app"]
