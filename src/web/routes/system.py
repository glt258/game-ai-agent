from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Request, Response

from persistence import CURRENT_SCHEMA_VERSION
from persistence.errors import PersistenceConfigurationError
from persistence.sqlite_store import sqlite_main_database_binding
from runtime_paths import RuntimePathError, fingerprint_path, physical_file_identity

from ..schemas.common import ErrorResponseDTO, HealthResponseDTO, ReadinessResponseDTO

router = APIRouter(prefix="/system", tags=["system"])
LOGGER = logging.getLogger(__name__)


@router.get(
    "/health",
    response_model=HealthResponseDTO,
    responses={500: {"model": ErrorResponseDTO}},
)
def health(request: Request) -> HealthResponseDTO:
    return HealthResponseDTO(
        status="ok",
        service="game-ai-agent-web",
        api_version="v0.1",
        character_generation_available=request.app.state.character_generation is not None,
    )


@router.get(
    "/readiness",
    response_model=ReadinessResponseDTO,
    responses={503: {"model": ReadinessResponseDTO}},
)
def readiness(request: Request, response: Response) -> ReadinessResponseDTO:
    """Report safe service identity and read-only SQLite readiness details."""

    database_path = Path(request.app.state.database_path).resolve(strict=False)
    database_readable = False
    schema_version: int | None = None
    database_opened_path: str | None = None
    database_file_identity: str | None = None
    diagnostic_id: str | None = None
    try:
        if not database_path.is_file():
            raise FileNotFoundError("database file is unavailable")
        connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True, timeout=0.5)
        try:
            connection.execute("SELECT 1").fetchone()
            opened_path, opened_file_identity = sqlite_main_database_binding(connection)
            configured_file_identity = physical_file_identity(database_path)
            if (
                opened_file_identity != configured_file_identity
                or opened_file_identity != request.app.state.database_file_identity
            ):
                raise PersistenceConfigurationError(
                    "SQLite database file identity no longer matches the Studio startup binding."
                )
            schema_row = connection.execute(
                "SELECT value FROM persistence_meta WHERE key = ?",
                ("schema_version",),
            ).fetchone()
            if schema_row is not None:
                schema_version = int(schema_row[0])
            database_opened_path = str(opened_path)
            database_file_identity = opened_file_identity
            database_readable = True
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        TypeError,
        ValueError,
        PersistenceConfigurationError,
        RuntimePathError,
    ) as error:
        diagnostic_id = uuid4().hex
        LOGGER.warning(
            "studio_readiness_database_check_failed diagnostic_id=%s error_type=%s",
            diagnostic_id,
            type(error).__name__,
        )

    ready = database_readable and schema_version == CURRENT_SCHEMA_VERSION
    if database_readable and not ready:
        diagnostic_id = uuid4().hex

    response.status_code = 200 if ready else 503
    return ReadinessResponseDTO(
        status="ready" if ready else "not_ready",
        ready=ready,
        service_instance_id=request.app.state.studio_instance_id,
        project_fingerprint=request.app.state.studio_project_fingerprint,
        database_fingerprint=fingerprint_path(
            Path(database_opened_path) if database_opened_path else database_path
        ),
        database_configured_path=request.app.state.database_configured_path,
        database_opened_path=database_opened_path,
        database_file_identity=database_file_identity,
        database_schema_version=schema_version,
        database_readable=database_readable,
        database_source_mode=request.app.state.database_source_mode,
        diagnostic_id=diagnostic_id,
    )
