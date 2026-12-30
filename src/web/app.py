from __future__ import annotations

import json
import logging
import os
import traceback
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware

from along_street_resources import data_root
from persistence import CURRENT_SCHEMA_VERSION
from persistence.errors import PersistenceCommitAppliedError, PersistenceConfigurationError
from persistence.sqlite_safety import (
    SQLiteSafetyError,
    reject_recovery_only_database,
    verify_database_watermark,
)
from persistence.sqlite_store import inspect_sqlite_database, sqlite_main_database_binding
from runtime_paths import (
    RuntimePathError,
    fingerprint_path,
    resolve_database_path,
    resolve_database_source_mode,
)

from .diagnostic_log import (
    DIAGNOSTIC_LOG_BACKUPS as _DIAGNOSTIC_LOG_BACKUPS,
)
from .diagnostic_log import (
    DIAGNOSTIC_LOG_MAX_BYTES as _DIAGNOSTIC_LOG_MAX_BYTES,
)
from .diagnostic_log import (
    diagnostic_log_path,
    persist_diagnostic_record,
    rotate_diagnostic_log,
)
from .errors import WebApplicationError, map_persistence_exception
from .mappers.character_generation import to_error_response
from .routes.art_assets import router as art_assets_router
from .routes.canon import router as canon_router
from .routes.characters import router as characters_router
from .routes.combat_designer import router as combat_designer_router
from .routes.damage_calculator import router as damage_calculator_router
from .routes.live_acceptance import router as live_acceptance_router
from .routes.llm_provider_settings import router as llm_provider_settings_router
from .routes.pdf_exports import router as pdf_export_router
from .routes.reference_characters import router as reference_characters_router
from .routes.saved_characters import router as saved_characters_router
from .routes.story_drafts import router as story_drafts_router
from .routes.story_generation import router as story_generation_router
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
from .services.character_validation import CharacterValidationApplication
from .services.combat_designer import CombatSkillKitDesignerApplication
from .services.combat_world import LocalCombatWorldAdapter
from .services.live_acceptance import LiveAcceptanceApplication
from .services.live_jobs import LiveJobRegistry
from .services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
)
from .services.pdf_exports import PDFExportApplication
from .services.reference_characters import ReferenceCharacterReadApplication
from .services.saved_characters import StudioSaveService
from .services.stage_response_artifacts import StageResponseArtifactStore
from .services.story_generation import StoryGenerationWebApplication

LOGGER = logging.getLogger(__name__)

def _diagnostic_log_path() -> Path:
    return diagnostic_log_path()


def _rotate_diagnostic_log(path: Path) -> None:
    rotate_diagnostic_log(path, backups=_DIAGNOSTIC_LOG_BACKUPS)


def _persist_diagnostic(record: dict[str, object]) -> None:
    """Append one diagnostic record so an internal error stays traceable later.

    WHY: the same record is also logged to stdout, but a Studio launched from a
    terminal keeps that output out of reach once the window closes. Persisting it
    lets a later investigator resolve a diagnostic reference from disk alone.

    IMPORTANT: this never raises. A failed diagnostic write must not turn one
    internal error into a second one; the failure is logged instead of swallowed.
    """

    try:
        path = _diagnostic_log_path()
    except (OSError, RuntimePathError):
        LOGGER.warning("web_diagnostic_persist_failed reason=path_unavailable")
        return
    persist_diagnostic_record(
        record,
        path=path,
        max_bytes=_DIAGNOSTIC_LOG_MAX_BYTES,
        backups=_DIAGNOSTIC_LOG_BACKUPS,
    )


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
    record: dict[str, object] = {
        "diagnostic_reference": diagnostic_reference,
        "occurred_at": datetime.now().astimezone().isoformat(),
        "method": request.method,
        "route": route_path,
        "exception_type": type(error).__name__,
        "reason_code": reason_code,
        "traceback_frames": frames,
    }
    LOGGER.error(
        "%s %s",
        event_name,
        json.dumps(record, ensure_ascii=True, separators=(",", ":")),
    )
    _persist_diagnostic(record)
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
        live_configuration = None
        if generation_mode == "live":
            try:
                live_configuration = provider_settings.resolve_for_live()
            except LLMProviderSettingsError as error:
                # WHY: 装配阶段解析失败不能阻止 Studio 启动。Provider 设置页面就在
                # 这个 app 里，若此处抛出，用户连修复配置的入口都打不开。模式仍然
                # 保持 live，生成请求会得到明确的配置错误，绝不会退回离线演示模型。
                # 异步作业路径（prepare_live_job）在提交时重新解析，因此用户在设置
                # 页面保存配置后无需重启即可生效。
                LOGGER.warning(
                    "live 模式下 Provider 配置尚不可用（%s）；Studio 继续启动，"
                    "生成请求将返回配置错误而不会退回离线模型。",
                    getattr(error, "code", "unknown"),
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
            reasoning_mode=(
                live_configuration.generation_mode
                if live_configuration is not None
                else "balanced"
            ),
            live_fallback_route=(
                getattr(live_configuration, "fallback_route", None)
                if live_configuration is not None
                else None
            ),
            live_fallback_api_key=(
                getattr(live_configuration, "fallback_api_key", None)
                if live_configuration is not None
                else None
            ),
            live_fallback_generation_mode=(
                getattr(live_configuration, "fallback_generation_mode", "balanced")
                if live_configuration is not None
                else "balanced"
            ),
            failover_mode=(
                getattr(live_configuration, "failover_mode", "off")
                if live_configuration is not None
                else "off"
            ),
            failover_triggers=(
                getattr(live_configuration, "failover_triggers", None)
                if live_configuration is not None
                else None
            ),
            generation_timeout=(
                getattr(live_configuration, "generation_timeout", None)
                if live_configuration is not None
                else None
            ),
            cooldown_registry=provider_settings.cooldown_registry,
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
            (
                lambda: provider_settings.resolve_for_live(
                    operation="skill_generation"
                )
            )
            if generation_mode == "live"
            else None
        ),
        stage_b_experiment_provider_resolver=(
            provider_settings.resolve_for_skill_generation_experiment
            if generation_mode == "live"
            else None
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
    service.recent_concept_batches = character_draft_proposals.recent_concept_batches
    live_acceptance = LiveAcceptanceApplication(saved_characters.database_path)
    app = FastAPI(
        title="Game AI Agent Studio Web API",
        version="0.1.0",
        description="HTTP adapter over the Character Generation V2 production pipeline.",
    )
    app.state.character_generation = service
    app.state.character_validation = validation
    app.state.reference_characters = references
    app.state.canon = canon
    app.state.canon_character_updates = canon_updates
    app.state.combat_designer = combat_designer
    app.state.story_generation = StoryGenerationWebApplication(
        provider_settings=provider_settings,
    )
    app.state.live_jobs = live_jobs
    app.state.llm_provider_settings = provider_settings
    app.state.saved_characters = saved_characters
    app.state.art_assets = ArtAssetApplication(saved_characters.database_path, canon)
    app.state.character_draft_proposals = character_draft_proposals
    app.state.pdf_export = PDFExportApplication(canon, character_draft_proposals, combat_designer)
    app.state.live_acceptance = live_acceptance
    app.state.live_acceptance_enabled = acceptance_enabled
    app.state.database_path = saved_characters.database_path.resolve(strict=False)
    app.state.database_configured_path = str(_database_path(database_path).absolute())
    app.state.database_source_mode = resolve_database_source_mode(database_path)
    app.state.studio_instance_id = os.environ.get("GAME_AI_AGENT_STUDIO_INSTANCE_ID") or uuid4().hex
    app.state.studio_project_fingerprint = os.environ.get(
        "GAME_AI_AGENT_STUDIO_PROJECT_FINGERPRINT"
    ) or fingerprint_path(Path(__file__).resolve().parents[2])
    app.include_router(system_router, prefix="/api")
    app.include_router(characters_router, prefix="/api")
    app.include_router(live_acceptance_router, prefix="/api")
    app.include_router(pdf_export_router, prefix="/api")
    app.include_router(llm_provider_settings_router, prefix="/api")
    app.include_router(validation_router, prefix="/api")
    app.include_router(reference_characters_router, prefix="/api")
    app.include_router(canon_router, prefix="/api")
    app.include_router(combat_designer_router, prefix="/api")
    app.include_router(damage_calculator_router, prefix="/api")
    app.include_router(saved_characters_router, prefix="/api")
    app.include_router(story_drafts_router, prefix="/api")
    app.include_router(story_generation_router, prefix="/api")
    app.include_router(art_assets_router, prefix="/api")

    # Opening a UoW here applies schema creation/migration before serving requests.
    from persistence import PersistenceUnitOfWork

    with PersistenceUnitOfWork(saved_characters.database_path) as unit:
        opened_path, file_identity = sqlite_main_database_binding(unit.connection)
    app.state.database_opened_path = str(opened_path)
    app.state.database_file_identity = file_identity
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

    @app.exception_handler(PersistenceCommitAppliedError)
    async def persistence_commit_applied_error_handler(
        request: Request, error: PersistenceCommitAppliedError
    ) -> JSONResponse:
        cause_type = type(error.__cause__).__name__ if error.__cause__ is not None else "unknown"
        LOGGER.error("persistence_commit_applied_watermark_stale cause_type=%s", cause_type)
        return await web_error_handler(request, map_persistence_exception(error))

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


def _log_provider_configuration_source(provider_settings: LLMProviderSettingsService) -> None:
    """Log which source decides the route, never the credential itself.

    WHY this exists: a settings screen can show a route chosen from
    ``NPC_LLM_PROVIDER`` when no saved settings file exists. Without one explicit
    log line, "saved settings" and "environment fallback" are indistinguishable
    during a support session.
    """
    environment_provider = (os.environ.get("NPC_LLM_PROVIDER", "") or "").strip().lower()
    try:
        stored = provider_settings.store.load()
    except LLMProviderSettingsError as error:
        LOGGER.warning(
            "本机 Provider 设置不可读取（%s）；将回退到环境变量路由。",
            getattr(error, "code", "unknown"),
        )
        return
    if stored is None:
        LOGGER.info(
            "Provider 路由来源=环境变量（本机没有已保存设置）。provider=%s",
            environment_provider or "<unset>",
        )
        return
    if environment_provider and stored.provider != environment_provider:
        LOGGER.info(
            "Provider 路由来源=本机保存设置，已覆盖环境变量。saved=%s environment=%s",
            stored.provider,
            environment_provider,
        )
        return
    LOGGER.info("Provider 路由来源=本机保存设置。provider=%s", stored.provider)


def _production_generation_mode() -> str:
    """Return the mode the operator asked for; never downgrade live to offline.

    WHY: an earlier version fell back to ``offline`` whenever the provider
    configuration could not be resolved. That is a silent downgrade — the caller
    asked for live, the Studio quietly ran the deterministic offline model, and
    generation could look successful while nothing was ever sent to a provider.
    The mode now simply follows ``NPC_AGENT_MODEL``. A missing credential is
    reported when generation actually runs, and the settings page stays reachable
    because ``create_app`` no longer aborts on an unresolvable configuration.
    """
    requested = (os.environ.get("NPC_AGENT_MODEL", "offline") or "offline").strip().lower()
    return requested or "offline"


def create_production_app(database_path: str | Path | None = None) -> FastAPI:
    """Build the Studio app with an explicit local Canon write target.

    The generation mode follows ``NPC_AGENT_MODEL`` (default offline) instead of
    being hard-wired to offline, so a saved provider configuration can actually
    drive the generator. A live mode without usable credentials still builds: the
    Studio must stay reachable so the user can fix the configuration.
    """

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
    watermark_value = os.environ.get("GAME_AI_AGENT_DB_WATERMARK_PATH")
    backup_directory_value = os.environ.get("GAME_AI_AGENT_DB_BACKUP_DIRECTORY")
    if bool(watermark_value) != bool(backup_directory_value):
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
        if expected_file_identity and binding.physical_file_identity != expected_file_identity:
            raise RuntimeError(
                "The explicitly configured Studio database resolved to a different physical file than the launcher verified."
            )
    if watermark_value:
        try:
            verify_database_watermark(
                selected_database_path,
                watermark_value,
                require_production_eligible=True,
            )
        except SQLiteSafetyError as error:
            raise RuntimeError(
                "The configured Studio database failed its production recovery watermark check."
            ) from error

    canon_root = Path(str(data_root()))
    provider_settings = LLMProviderSettingsService()
    _log_provider_configuration_source(provider_settings)
    return create_app(
        database_path=database_path,
        combat_world_adapter=LocalCombatWorldAdapter(root=canon_root, use_default_design_catalog=True),
        canon_write_root=canon_root,
        llm_provider_settings=provider_settings,
        generation_mode=_production_generation_mode(),
    )


__all__ = ["create_app", "create_production_app"]
