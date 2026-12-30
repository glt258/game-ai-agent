"""Small SQLite transaction seam for local-first persistence."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Literal
from weakref import WeakValueDictionary

from runtime_paths import RuntimePathError, physical_file_identity

from .errors import (
    PersistenceCommitAppliedError,
    PersistenceConfigurationError,
    PersistenceIntegrityError,
    PersistenceSchemaUnsupportedError,
)
from .sqlite_safety import (
    SQLiteSafetyError,
    database_watermark_lock,
    inspect_database_connection,
    verify_database_watermark,
    write_database_watermark_after_commit,
)

if TYPE_CHECKING:
    from .character_draft_proposals import CharacterDraftProposalRepository
    from .character_skill_persistence import CharacterSkillRepository
    from .combat_skillkit_drafts import CombatSkillKitDraftRepository
    from .combat_skillkit_generation_runs import CombatSkillKitGenerationRunRepository
    from .historical_reports import HistoricalReportRepository
    from .live_acceptance import LiveAcceptanceRepository
    from .skill_artifacts import SkillArtifactRepository
    from .workspace import CharacterWorkspaceRepository

CURRENT_SCHEMA_VERSION = 11
LEGACY_SCHEMA_VERSION = 1
DEFAULT_BUSY_TIMEOUT_MS = 5_000
_SCHEMA_LOCKS_GUARD = RLock()
_SCHEMA_LOCKS: WeakValueDictionary[Path, RLock] = WeakValueDictionary()


def _schema_lock(database: Path) -> RLock:
    """Coordinate opens of one file without retaining locks for old databases."""
    path = database.resolve()
    with _SCHEMA_LOCKS_GUARD:
        lock = _SCHEMA_LOCKS.get(path)
        if lock is None:
            lock = RLock()
            _SCHEMA_LOCKS[path] = lock
        return lock


@dataclass(frozen=True)
class SQLiteDatabaseBinding:
    """The requested SQLite file and the physical file opened by SQLite."""

    configured_path: Path
    opened_path: Path
    physical_file_identity: str
    schema_version: int | None


def sqlite_main_database_binding(connection: sqlite3.Connection) -> tuple[Path, str]:
    """Return the main database path and physical identity from this connection."""

    row = next(
        (
            database
            for database in connection.execute("PRAGMA database_list")
            if database[1] == "main"
        ),
        None,
    )
    if row is None or not row[2]:
        raise PersistenceConfigurationError("SQLite main database has no file path.")
    opened_path = Path(row[2])
    try:
        identity = physical_file_identity(opened_path)
    except RuntimePathError as error:
        raise PersistenceConfigurationError(
            "SQLite main database path does not identify an existing physical file."
        ) from error
    return opened_path, identity


def inspect_sqlite_database(database_path: str | Path) -> SQLiteDatabaseBinding:
    """Inspect an existing database read-only without allowing SQLite to create it."""

    configured_path = Path(database_path)
    try:
        resolved_path = configured_path.resolve(strict=True)
        if not resolved_path.is_file():
            raise PersistenceConfigurationError(
                "Configured Studio database path is not an existing file."
            )
        configured_identity = physical_file_identity(resolved_path)
        connection = sqlite3.connect(
            f"{resolved_path.as_uri()}?mode=ro",
            uri=True,
            timeout=0.5,
        )
    except PersistenceConfigurationError:
        raise
    except (OSError, sqlite3.Error, RuntimePathError) as error:
        raise PersistenceConfigurationError(
            "Configured Studio database cannot be opened read-only."
        ) from error

    try:
        opened_path, opened_identity = sqlite_main_database_binding(connection)
        if opened_identity != configured_identity:
            raise PersistenceConfigurationError(
                "SQLite opened a different physical file than the configured database path."
            )
        try:
            row = connection.execute(
                "SELECT value FROM persistence_meta WHERE key = ?",
                ("schema_version",),
            ).fetchone()
            schema_version = int(row[0]) if row is not None else None
        except (sqlite3.Error, TypeError, ValueError):
            schema_version = None
        return SQLiteDatabaseBinding(
            configured_path=configured_path.absolute(),
            opened_path=opened_path,
            physical_file_identity=opened_identity,
            schema_version=schema_version,
        )
    finally:
        connection.close()
_CHARACTER_TABLE_COLUMNS = {
    "characters": {
        "character_id",
        "current_revision_id",
        "created_at",
        "updated_at",
    },
    "character_revisions": {
        "revision_id",
        "character_id",
        "revision_contract_version",
        "revision_kind",
        "parent_revision_id",
        "revision_sequence",
        "character_payload_json",
        "created_at",
    },
    "bindings": {
        "binding_id",
        "character_id",
        "artifact_record_id",
        "artifact_digest",
        "binding_contract_version",
        "source_context_fingerprint",
        "binding_payload_json",
        "created_at",
    },
    "associations": {
        "association_id",
        "character_id",
        "current_revision_id",
        "created_at",
        "closed_at",
    },
    "association_revisions": {
        "association_revision_id",
        "association_id",
        "character_id",
        "binding_id",
        "placement",
        "placement_order",
        "ordinal",
        "family",
        "mode",
        "display_summary",
        "parent_revision_id",
        "revision_sequence",
        "created_at",
    },
    "character_kit_contents": {
        "kit_record_id",
        "kit_digest",
        "kit_contract_version",
        "placement_schema_version",
        "kit_payload_json",
        "created_at",
    },
    "character_kit_assignments": {
        "assignment_id",
        "character_id",
        "character_revision_id",
        "kit_record_id",
        "created_at",
    },
    "character_kit_current": {
        "character_id",
        "current_assignment_id",
        "updated_at",
    },
    "character_kit_assignment_members": {
        "assignment_id",
        "association_id",
        "association_revision_id",
        "artifact_record_id",
        "artifact_digest",
        "placement",
        "placement_order",
        "ordinal",
    },
}

_HISTORICAL_REPORT_TABLE_COLUMNS = {
    "skill_evaluation_reports": {
        "report_sequence",
        "report_id",
        "artifact_record_id",
        "artifact_digest",
        "artifact_contract_version",
        "evaluator_version",
        "report_digest",
        "report_payload_json",
        "created_at",
    },
    "character_skill_alignment_reports": {
        "report_sequence",
        "report_id",
        "character_id",
        "character_revision_id",
        "artifact_record_id",
        "artifact_digest",
        "artifact_contract_version",
        "source_context_fingerprint",
        "alignment_version",
        "character_context_projection_version",
        "report_digest",
        "report_payload_json",
        "created_at",
    },
    "character_kit_role_coverage_reports": {
        "report_sequence",
        "report_id",
        "character_id",
        "character_revision_id",
        "kit_record_id",
        "kit_digest",
        "kit_contract_version",
        "evaluation_context_fingerprint",
        "evaluator_version",
        "report_digest",
        "report_payload_json",
        "created_at",
    },
}

_WORKSPACE_TABLE_COLUMNS = {
    "character_workspace_context": {
        "character_id",
        "request_payload_json",
        "plan_payload_json",
        "updated_at",
    },
}

_CHARACTER_PROPOSAL_TABLE_COLUMNS = {
    "character_draft_proposals": {
        "proposal_id",
        "generation_response_json",
        "proposal_payload_json",
        "validation_payload_json",
        "review_state",
        "canon_status",
        "revision",
        "created_at",
        "updated_at",
    }
}

_COMBAT_SKILLKIT_DRAFT_COLUMNS = {
    "combat_skillkit_drafts": {
        "draft_id",
        "character_id",
        "schema_version",
        "source_fingerprint",
        "payload_json",
        "review_payload_json",
        "review_state",
        "revision",
        "created_at",
        "updated_at",
    }
}
_COMBAT_SKILLKIT_GENERATION_RUN_COLUMNS = {
    "combat_skillkit_generation_runs": {
        "run_id",
        "character_id",
        "source_fingerprint",
        "brief",
        "character_context_json",
        "provider",
        "model",
        "scope_json",
        "base_kit_json",
        "pipeline_version",
        "status",
        "current_stage",
        "stage_status_json",
        "core_proposal_json",
        "skill_proposal_json",
        "numeric_proposal_json",
        "final_kit_json",
        "error_json",
        "audit_json",
        "cancel_requested",
        "resume_count",
        "revision",
        "created_at",
        "updated_at",
    }
}
_QUICK_SCHEMA_REQUIRED_TABLES = frozenset(
    {
        "persistence_meta",
        "skill_artifact_contents",
        "skill_artifact_records",
        "live_acceptance_runs",
        "live_acceptance_attempts",
        *_CHARACTER_TABLE_COLUMNS,
        *_HISTORICAL_REPORT_TABLE_COLUMNS,
        *_WORKSPACE_TABLE_COLUMNS,
        *_CHARACTER_PROPOSAL_TABLE_COLUMNS,
        *_COMBAT_SKILLKIT_DRAFT_COLUMNS,
        *_COMBAT_SKILLKIT_GENERATION_RUN_COLUMNS,
    }
)


def has_proposal_batch_index(connection: sqlite3.Connection) -> bool:
    """Check the optional v11 lookup projection without taking a writer lock."""

    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' "
        "AND tbl_name = 'character_draft_proposals' "
        "AND name = 'character_draft_proposals_by_batch'"
    ).fetchone() is not None


def ensure_proposal_batch_index(connection: sqlite3.Connection) -> None:
    """Extend proposal storage inside the caller's transaction, leaving old rows NULL."""

    columns = {row[1] for row in connection.execute("PRAGMA table_info(character_draft_proposals)")}
    if "concept_batch_id" not in columns:
        connection.execute("ALTER TABLE character_draft_proposals ADD COLUMN concept_batch_id TEXT")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS character_draft_proposals_by_batch "
        "ON character_draft_proposals (concept_batch_id, updated_at DESC, proposal_id)"
    )


class PersistenceUnitOfWork:
    """Own one configured SQLite connection and its transaction boundary."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
        transaction_mode: Literal["DEFERRED", "IMMEDIATE"] = "DEFERRED",
    ) -> None:
        if isinstance(database_path, bytes) or not isinstance(database_path, (str, Path)):
            raise TypeError("database_path must be a string or Path")
        if busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be non-negative")
        if transaction_mode not in {"DEFERRED", "IMMEDIATE"}:
            raise ValueError("transaction_mode must be DEFERRED or IMMEDIATE")

        self.database_path = Path(database_path)
        expected_file_identity = os.environ.get("GAME_AI_AGENT_DB_FILE_IDENTITY")
        watermark_value = os.environ.get("GAME_AI_AGENT_DB_WATERMARK_PATH")
        self._watermark_path = Path(watermark_value) if watermark_value else None
        if self._watermark_path is not None:
            watermark = verify_database_watermark(
                self.database_path,
                self._watermark_path,
                verify_content=False,
            )
            if watermark.get("schema_version") != CURRENT_SCHEMA_VERSION:
                raise PersistenceSchemaUnsupportedError(
                    "Watermarked Studio databases must already use the current schema; "
                    "automatic migration is disabled."
                )
            watermark_file_identity = str(watermark["physical_file_identity"])
            if expected_file_identity and expected_file_identity != watermark_file_identity:
                raise PersistenceConfigurationError(
                    "Configured database file identity differs from its recovery watermark."
                )
            expected_file_identity = watermark_file_identity
        try:
            if expected_file_identity:
                # WHY: a managed Studio launch pins the file identity before
                # starting children. Opening with mode=rw prevents SQLite from
                # silently replacing a missing target with a new empty file.
                resolved_path = self.database_path.resolve(strict=True)
                if not resolved_path.is_file():
                    raise FileNotFoundError(resolved_path)
                self.connection = sqlite3.connect(
                    f"{resolved_path.as_uri()}?mode=rw",
                    uri=True,
                    isolation_level=None,
                )
            else:
                self.database_path.parent.mkdir(parents=True, exist_ok=True)
                self.connection = sqlite3.connect(
                    str(self.database_path),
                    isolation_level=None,
                )
        except (OSError, sqlite3.OperationalError, RuntimePathError) as error:
            raise PersistenceConfigurationError(
                f"Unable to prepare SQLite database path: {self.database_path}"
            ) from error
        self.connection.row_factory = sqlite3.Row
        self._in_transaction = False
        self._transaction_mode: Literal["DEFERRED", "IMMEDIATE"] | None = None
        try:
            if expected_file_identity:
                opened_path, opened_identity = sqlite_main_database_binding(self.connection)
                configured_identity = physical_file_identity(self.database_path)
                if (
                    opened_identity != expected_file_identity
                    or opened_identity != configured_identity
                ):
                    raise PersistenceConfigurationError(
                        "SQLite opened a different physical file than the managed Studio database."
                    )
            self._configure(busy_timeout_ms)
            self._ensure_schema()
            self.begin(mode=transaction_mode)
            self._last_committed_total_changes = self.connection.total_changes
            from .character_draft_proposals import CharacterDraftProposalRepository
            from .character_skill_persistence import CharacterSkillRepository
            from .characters import CharacterRepository
            from .combat_skillkit_drafts import CombatSkillKitDraftRepository
            from .combat_skillkit_generation_runs import CombatSkillKitGenerationRunRepository
            from .historical_reports import (
                HistoricalReportPersistenceService,
                HistoricalReportRepository,
            )
            from .live_acceptance import LiveAcceptanceRepository
            from .skill_artifacts import SkillArtifactRepository
            from .workspace import CharacterWorkspaceRepository

            self.skill_artifacts: SkillArtifactRepository = SkillArtifactRepository(self.connection)
            self.characters: CharacterRepository = CharacterRepository(self.connection)
            self.character_skills: CharacterSkillRepository = CharacterSkillRepository(
                self.connection,
                self.characters,
                self.skill_artifacts,
            )
            self.historical_reports: HistoricalReportRepository = HistoricalReportRepository(
                self.connection, self.characters, self.skill_artifacts
            )
            self.historical_report_persistence = HistoricalReportPersistenceService(
                self.historical_reports
            )
            self.workspace: CharacterWorkspaceRepository = CharacterWorkspaceRepository(
                self.connection
            )
            self.character_draft_proposals: CharacterDraftProposalRepository = (
                CharacterDraftProposalRepository(self.connection)
            )
            self.combat_skillkit_drafts: CombatSkillKitDraftRepository = (
                CombatSkillKitDraftRepository(self.connection)
            )
            self.combat_skillkit_generation_runs: CombatSkillKitGenerationRunRepository = (
                CombatSkillKitGenerationRunRepository(self.connection)
            )
            self.live_acceptance: LiveAcceptanceRepository = LiveAcceptanceRepository(
                self.connection
            )
        except Exception:
            self.connection.close()
            raise

    def __enter__(self) -> "PersistenceUnitOfWork":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.connection.close()

    @property
    def schema_version(self) -> int:
        row = self.connection.execute(
            "SELECT value FROM persistence_meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            raise PersistenceSchemaUnsupportedError("schema_version is missing")
        return int(row[0])

    @property
    def busy_timeout_ms(self) -> int:
        return int(self.connection.execute("PRAGMA busy_timeout").fetchone()[0])

    @property
    def journal_mode(self) -> str:
        return str(self.connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()

    def begin(
        self,
        *,
        mode: Literal["DEFERRED", "IMMEDIATE"] | None = None,
    ) -> None:
        if mode is not None and mode not in {"DEFERRED", "IMMEDIATE"}:
            raise ValueError("transaction mode must be DEFERRED or IMMEDIATE")
        if self._in_transaction:
            if mode is not None and mode != self._transaction_mode:
                raise sqlite3.ProgrammingError(
                    "Cannot change transaction mode while a transaction is active."
                )
            return

        requested_mode = mode or "DEFERRED"
        # Preserve SQLite's OperationalError so bounded reservation callers can
        # classify SQLITE_BUSY and retry with a fresh unit of work.
        self.connection.execute(f"BEGIN {requested_mode}")
        self._in_transaction = True
        self._transaction_mode = requested_mode

    def commit(self) -> None:
        if self._in_transaction:
            if self._watermark_path is None:
                self.connection.commit()
                self._in_transaction = False
                self._transaction_mode = None
                return

            has_changes = self.connection.total_changes > self._last_committed_total_changes
            if not has_changes:
                self.connection.commit()
                self._in_transaction = False
                self._transaction_mode = None
                return

            try:
                with database_watermark_lock(self._watermark_path):
                    previous = verify_database_watermark(
                        self.database_path,
                        self._watermark_path,
                        verify_content=True,
                        lock_held=True,
                    )
                    state = inspect_database_connection(self.connection)
                    for key, old_value in dict(previous["revision_watermarks"]).items():
                        if state.revision_watermarks.get(str(key), 0) < int(old_value):
                            raise SQLiteSafetyError(
                                f"Transaction would regress revision watermark {key}."
                            )
                    self.connection.commit()
                    self._in_transaction = False
                    self._transaction_mode = None
                    try:
                        write_database_watermark_after_commit(
                            self._watermark_path,
                            state,
                            expected_generation=int(previous["generation"]),
                            lock_held=True,
                        )
                    except Exception as error:
                        # INVARIANT: SQLite has committed already, so callers must
                        # reload current state instead of retrying the mutation.
                        raise PersistenceCommitAppliedError() from error
            except sqlite3.Error as error:
                raise PersistenceIntegrityError(
                    "SQLite transaction could not be committed with its recovery watermark."
                ) from error
            self._last_committed_total_changes = self.connection.total_changes

    def rollback(self) -> None:
        if self._in_transaction:
            self.connection.rollback()
            self._in_transaction = False
            self._transaction_mode = None

    def _configure(self, busy_timeout_ms: int) -> None:
        self.connection.execute("PRAGMA foreign_keys = ON")
        if self.connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise PersistenceIntegrityError("SQLite foreign keys could not be enabled")
        self.connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")

    def _schema_is_current(self) -> bool:
        """Check the current schema read-only before opening a migration lock."""

        try:
            version_row = self.connection.execute(
                "SELECT value FROM persistence_meta WHERE key = 'schema_version'"
            ).fetchone()
            if version_row is None or int(version_row[0]) != CURRENT_SCHEMA_VERSION:
                return False
            tables = {
                row[0]
                for row in self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            # Protected v11 files must stay read-only on open. Their first proposal
            # insert installs the projection under the normal watermark transaction.
            return _QUICK_SCHEMA_REQUIRED_TABLES <= tables and (
                self._watermark_path is not None or has_proposal_batch_index(self.connection)
            )
        except (sqlite3.DatabaseError, TypeError, ValueError):
            return False

    def _ensure_schema(self) -> None:
        """Keep read-only validation and bootstrap in the same per-file critical section."""
        # Unlocked probes can race bootstrap or each other's table_info reads
        # with a zero busy timeout. BEGIN IMMEDIATE still gates cross-process
        # migration. No Python lock is held for the caller's transaction.
        with _schema_lock(self.database_path):
            if self._schema_is_current():
                self._validate_schema()
                return
            self._initialize_schema()

    def _initialize_schema(self) -> None:
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            tables = {
                row[0]
                for row in self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            required_tables = {
                "persistence_meta",
                "skill_artifact_contents",
                "skill_artifact_records",
            }
            if not tables:
                self._create_schema()
            elif not required_tables <= tables:
                raise PersistenceIntegrityError("initialized database is missing required tables")
            else:
                row = self.connection.execute(
                    "SELECT value FROM persistence_meta WHERE key = 'schema_version'"
                ).fetchone()
                if row is None:
                    raise PersistenceSchemaUnsupportedError("schema_version is missing")
                try:
                    version = int(row[0])
                except (TypeError, ValueError) as error:
                    raise PersistenceSchemaUnsupportedError("schema_version is invalid") from error
                if version == LEGACY_SCHEMA_VERSION:
                    self._migrate_v1_to_v2()
                    version = 2
                if version == 2:
                    self._migrate_v2_to_v3()
                    version = 3
                if version == 3:
                    self._migrate_v3_to_v4()
                    version = 4
                if version == 4:
                    self._migrate_v4_to_v5()
                    version = 5
                if version == 5:
                    self._migrate_v5_to_v6()
                    version = 6
                if version == 6:
                    self._migrate_v6_to_v7()
                    version = 7
                if version == 7:
                    self._migrate_v7_to_v8()
                    version = 8
                if version == 8:
                    self._migrate_v8_to_v9()
                    version = 9
                if version == 9:
                    self._migrate_v9_to_v10()
                    version = 10
                if version == 10:
                    self._migrate_v10_to_v11()
                    version = 11
                if version != CURRENT_SCHEMA_VERSION:
                    raise PersistenceSchemaUnsupportedError(
                        f"schema version {version} is not supported"
                    )
                self._create_workspace_schema()
                self._create_character_proposal_schema()
                self._create_combat_skillkit_draft_schema()
                self._create_combat_skillkit_generation_runs_schema()
            self._validate_schema()
            self.connection.commit()
        except (PersistenceSchemaUnsupportedError, PersistenceIntegrityError):
            self.connection.rollback()
            raise
        except sqlite3.DatabaseError as error:
            self.connection.rollback()
            raise PersistenceIntegrityError("SQLite schema initialization failed") from error

    def _create_schema(self) -> None:
        statements = (
            """
            CREATE TABLE persistence_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """,
            """
            INSERT INTO persistence_meta (key, value)
            VALUES ('schema_version', '11')
            """,
            """
            CREATE TABLE skill_artifact_contents (
                content_id INTEGER PRIMARY KEY,
                artifact_digest TEXT NOT NULL UNIQUE,
                canonical_schema_version TEXT NOT NULL,
                canonical_artifact_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE skill_artifact_records (
                record_id INTEGER PRIMARY KEY,
                content_id INTEGER NOT NULL,
                artifact_digest TEXT NOT NULL,
                artifact_contract_version TEXT NOT NULL,
                semantic_source_digest TEXT NOT NULL,
                artifact_envelope_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (content_id)
                    REFERENCES skill_artifact_contents (content_id),
                FOREIGN KEY (artifact_digest)
                    REFERENCES skill_artifact_contents (artifact_digest),
                UNIQUE (artifact_digest, artifact_envelope_json)
            )
            """,
            """
            CREATE INDEX skill_artifact_records_by_digest
                ON skill_artifact_records (artifact_digest)
            """,
        )
        for statement in statements:
            self.connection.execute(statement)

        self._create_character_schema()
        self._create_character_skill_schema()
        self._create_historical_report_schema()
        self._create_workspace_schema()
        self._create_live_acceptance_schema()
        self._create_character_proposal_schema()
        self._create_combat_skillkit_draft_schema()
        self._create_combat_skillkit_generation_runs_schema()

    def _create_character_proposal_schema(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS character_draft_proposals (
                proposal_id TEXT PRIMARY KEY,
                concept_batch_id TEXT,
                generation_response_json TEXT NOT NULL,
                proposal_payload_json TEXT NOT NULL,
                validation_payload_json TEXT,
                review_state TEXT NOT NULL CHECK (review_state IN (
                    'REVIEW_REQUIRED', 'VALIDATED', 'REJECTED'
                )),
                canon_status TEXT NOT NULL CHECK (canon_status IN (
                    'NOT_RUN', 'PASSED', 'WARNING', 'FAILED'
                )),
                revision INTEGER NOT NULL CHECK (revision > 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS character_draft_proposals_by_updated
                ON character_draft_proposals (updated_at DESC, proposal_id)
            """
        )
        ensure_proposal_batch_index(self.connection)

    def _create_live_acceptance_schema(self) -> None:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS live_acceptance_runs (
                acceptance_run_id TEXT PRIMARY KEY,
                request_fingerprint TEXT,
                job_id TEXT UNIQUE,
                status TEXT NOT NULL CHECK (status IN (
                    'CREATED', 'SUBMITTING', 'PENDING', 'RUNNING',
                    'SUCCEEDED', 'FAILED', 'UNKNOWN'
                )),
                active_slot INTEGER UNIQUE CHECK (active_slot IS NULL OR active_slot = 1),
                provider TEXT,
                model TEXT,
                phase TEXT,
                error_code TEXT,
                reason_code TEXT,
                diagnostic_json TEXT,
                audit_reference TEXT NOT NULL,
                created_at TEXT NOT NULL,
                submitted_at TEXT,
                started_at TEXT,
                finished_at TEXT,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS live_acceptance_attempts (
                audit_id TEXT PRIMARY KEY,
                acceptance_run_id TEXT NOT NULL,
                invocation_id TEXT NOT NULL,
                attempt_index INTEGER NOT NULL CHECK (attempt_index > 0),
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                response_contract TEXT,
                response_mode TEXT,
                invocation_purpose TEXT,
                status TEXT NOT NULL CHECK (status IN (
                    'IN_FLIGHT', 'RESPONSE_RECEIVED', 'PROVIDER_ERROR',
                    'TRANSPORT_UNKNOWN', 'RESULT_UNKNOWN'
                )),
                started_at TEXT NOT NULL,
                finished_at TEXT,
                elapsed_ms REAL,
                provider_request_id TEXT,
                error_category TEXT,
                http_status INTEGER,
                finish_reason TEXT,
                input_tokens INTEGER,
                output_tokens INTEGER,
                total_tokens INTEGER,
                UNIQUE (acceptance_run_id, invocation_id, attempt_index),
                FOREIGN KEY (acceptance_run_id)
                    REFERENCES live_acceptance_runs (acceptance_run_id)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS live_acceptance_attempts_by_run
                ON live_acceptance_attempts (acceptance_run_id, started_at, audit_id)
            """,
        )
        for statement in statements:
            self.connection.execute(statement)

    def _create_workspace_schema(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS character_workspace_context (
                character_id TEXT PRIMARY KEY,
                request_payload_json TEXT NOT NULL,
                plan_payload_json TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (character_id) REFERENCES characters (character_id)
            )
            """
        )

    def _create_historical_report_schema(self) -> None:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS skill_evaluation_reports (
                report_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                report_id TEXT NOT NULL UNIQUE,
                artifact_record_id INTEGER NOT NULL,
                artifact_digest TEXT NOT NULL,
                artifact_contract_version TEXT NOT NULL,
                evaluator_version TEXT NOT NULL,
                report_digest TEXT NOT NULL,
                report_payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (artifact_record_id) REFERENCES skill_artifact_records (record_id),
                UNIQUE (artifact_record_id, evaluator_version)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_skill_alignment_reports (
                report_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                report_id TEXT NOT NULL UNIQUE,
                character_id TEXT NOT NULL,
                character_revision_id TEXT NOT NULL,
                artifact_record_id INTEGER NOT NULL,
                artifact_digest TEXT NOT NULL,
                artifact_contract_version TEXT NOT NULL,
                source_context_fingerprint TEXT NOT NULL,
                alignment_version TEXT NOT NULL,
                character_context_projection_version TEXT NOT NULL,
                report_digest TEXT NOT NULL,
                report_payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (character_id) REFERENCES characters (character_id),
                FOREIGN KEY (character_revision_id) REFERENCES character_revisions (revision_id),
                FOREIGN KEY (artifact_record_id) REFERENCES skill_artifact_records (record_id),
                UNIQUE (
                    character_id, character_revision_id, artifact_record_id,
                    source_context_fingerprint, alignment_version,
                    character_context_projection_version
                )
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_kit_role_coverage_reports (
                report_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                report_id TEXT NOT NULL UNIQUE,
                character_id TEXT NOT NULL,
                character_revision_id TEXT NOT NULL,
                kit_record_id INTEGER NOT NULL,
                kit_digest TEXT NOT NULL,
                kit_contract_version TEXT NOT NULL,
                evaluation_context_fingerprint TEXT NOT NULL,
                evaluator_version TEXT NOT NULL,
                report_digest TEXT NOT NULL,
                report_payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (character_id) REFERENCES characters (character_id),
                FOREIGN KEY (character_revision_id) REFERENCES character_revisions (revision_id),
                FOREIGN KEY (kit_record_id) REFERENCES character_kit_contents (kit_record_id),
                UNIQUE (
                    character_id, character_revision_id, kit_record_id,
                    evaluation_context_fingerprint, evaluator_version
                )
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS skill_evaluation_reports_by_target
                ON skill_evaluation_reports (artifact_record_id, created_at, report_sequence)
            """,
            """
            CREATE INDEX IF NOT EXISTS character_skill_alignment_reports_by_target
                ON character_skill_alignment_reports (
                    artifact_record_id, source_context_fingerprint, created_at, report_sequence
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS character_kit_role_coverage_reports_by_target
                ON character_kit_role_coverage_reports (
                    kit_record_id, character_revision_id,
                    evaluation_context_fingerprint, created_at, report_sequence
                )
            """,
        )
        for statement in statements:
            self.connection.execute(statement)
        for table_name in _HISTORICAL_REPORT_TABLE_COLUMNS:
            self.connection.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS {table_name}_immutable_update
                BEFORE UPDATE ON {table_name}
                BEGIN
                    SELECT RAISE(ABORT, 'historical reports are append-only');
                END
                """
            )
            self.connection.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS {table_name}_immutable_delete
                BEFORE DELETE ON {table_name}
                BEGIN
                    SELECT RAISE(ABORT, 'historical reports are append-only');
                END
                """
            )

    def _migrate_v1_to_v2(self) -> None:
        self._create_character_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '2'
            WHERE key = 'schema_version' AND value = '1'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v2_to_v3(self) -> None:
        self._create_character_skill_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '3'
            WHERE key = 'schema_version' AND value = '2'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v3_to_v4(self) -> None:
        self._create_historical_report_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '4'
            WHERE key = 'schema_version' AND value = '3'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v4_to_v5(self) -> None:
        self._create_live_acceptance_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '5'
            WHERE key = 'schema_version' AND value = '4'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v5_to_v6(self) -> None:
        run_columns = {
            row[1]
            for row in self.connection.execute(
                "PRAGMA table_info(live_acceptance_runs)"
            )
        }
        if "diagnostic_json" not in run_columns:
            self.connection.execute(
                "ALTER TABLE live_acceptance_runs ADD COLUMN diagnostic_json TEXT"
            )
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '6'
            WHERE key = 'schema_version' AND value = '5'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v6_to_v7(self) -> None:
        self._create_character_proposal_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '7'
            WHERE key = 'schema_version' AND value = '6'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v7_to_v8(self) -> None:
        self._create_combat_skillkit_draft_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '8'
            WHERE key = 'schema_version' AND value = '7'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v8_to_v9(self) -> None:
        self._create_combat_skillkit_generation_runs_schema()
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '9'
            WHERE key = 'schema_version' AND value = '8'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v9_to_v10(self) -> None:
        self._create_combat_skillkit_generation_runs_schema()
        columns = {
            row[1]
            for row in self.connection.execute(
                "PRAGMA table_info(combat_skillkit_generation_runs)"
            )
        }
        if "brief" not in columns:
            self.connection.execute(
                "ALTER TABLE combat_skillkit_generation_runs "
                "ADD COLUMN brief TEXT NOT NULL DEFAULT ''"
            )
        if "character_context_json" not in columns:
            self.connection.execute(
                "ALTER TABLE combat_skillkit_generation_runs "
                "ADD COLUMN character_context_json TEXT NOT NULL DEFAULT '{}'"
            )
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '10'
            WHERE key = 'schema_version' AND value = '9'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _migrate_v10_to_v11(self) -> None:
        columns = {
            row[1]
            for row in self.connection.execute(
                "PRAGMA table_info(combat_skillkit_generation_runs)"
            )
        }
        if "pipeline_version" not in columns:
            self.connection.execute(
                "ALTER TABLE combat_skillkit_generation_runs "
                "ADD COLUMN pipeline_version INTEGER NOT NULL DEFAULT 1"
            )
        if "skill_proposal_json" not in columns:
            self.connection.execute(
                "ALTER TABLE combat_skillkit_generation_runs "
                "ADD COLUMN skill_proposal_json TEXT"
            )
        updated = self.connection.execute(
            """
            UPDATE persistence_meta
            SET value = '11'
            WHERE key = 'schema_version' AND value = '10'
            """
        )
        if updated.rowcount != 1:
            raise PersistenceSchemaUnsupportedError("schema version migration precondition failed")

    def _create_combat_skillkit_draft_schema(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS combat_skillkit_drafts (
                draft_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                source_fingerprint TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                review_payload_json TEXT,
                review_state TEXT NOT NULL CHECK (review_state IN (
                    'REVIEW_REQUIRED', 'VALIDATED', 'REJECTED'
                )),
                revision INTEGER NOT NULL CHECK (revision > 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS combat_skillkit_drafts_by_updated
                ON combat_skillkit_drafts (updated_at DESC, draft_id)
            """
        )

    def _create_combat_skillkit_generation_runs_schema(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS combat_skillkit_generation_runs (
                run_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                source_fingerprint TEXT NOT NULL,
                brief TEXT NOT NULL,
                character_context_json TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                scope_json TEXT NOT NULL,
                base_kit_json TEXT NOT NULL,
                  pipeline_version INTEGER NOT NULL DEFAULT 1 CHECK (pipeline_version >= 1),
                status TEXT NOT NULL CHECK (status IN (
                    'QUEUED', 'RUNNING', 'FAILED', 'CANCELLED',
                    'SUCCEEDED', 'INTERRUPTED_UNKNOWN'
                )),
                current_stage TEXT NOT NULL,
                stage_status_json TEXT NOT NULL,
                core_proposal_json TEXT,
                  skill_proposal_json TEXT,
                numeric_proposal_json TEXT,
                final_kit_json TEXT,
                error_json TEXT,
                audit_json TEXT NOT NULL,
                cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
                resume_count INTEGER NOT NULL DEFAULT 0 CHECK (resume_count BETWEEN 0 AND 1),
                revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS combat_skillkit_generation_runs_by_character
                ON combat_skillkit_generation_runs (character_id, created_at DESC)
            """
        )
        self.connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_combat_skillkit_run_per_character
                ON combat_skillkit_generation_runs (character_id)
                WHERE status IN ('QUEUED', 'RUNNING')
            """
        )

    def _create_character_schema(self) -> None:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS characters (
                character_id TEXT PRIMARY KEY,
                current_revision_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (current_revision_id)
                    REFERENCES character_revisions (revision_id)
                    DEFERRABLE INITIALLY DEFERRED
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_revisions (
                revision_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                revision_contract_version TEXT NOT NULL,
                revision_kind TEXT NOT NULL CHECK (revision_kind IN ('GENERATED', 'EDITED')),
                parent_revision_id TEXT,
                revision_sequence INTEGER NOT NULL,
                character_payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (character_id)
                    REFERENCES characters (character_id)
                    DEFERRABLE INITIALLY DEFERRED,
                FOREIGN KEY (parent_revision_id)
                    REFERENCES character_revisions (revision_id)
                    DEFERRABLE INITIALLY DEFERRED,
                UNIQUE (character_id, revision_sequence)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS character_revisions_by_character
                ON character_revisions (character_id, created_at, revision_id)
            """,
        )
        for statement in statements:
            self.connection.execute(statement)

    def _create_character_skill_schema(self) -> None:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS bindings (
                binding_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                artifact_record_id INTEGER NOT NULL,
                artifact_digest TEXT NOT NULL,
                binding_contract_version TEXT NOT NULL,
                source_context_fingerprint TEXT NOT NULL,
                binding_payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (character_id)
                    REFERENCES characters (character_id),
                FOREIGN KEY (artifact_record_id)
                    REFERENCES skill_artifact_records (record_id),
                UNIQUE (character_id, artifact_record_id, binding_payload_json)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS associations (
                association_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                current_revision_id TEXT,
                created_at TEXT NOT NULL,
                closed_at TEXT,
                FOREIGN KEY (character_id)
                    REFERENCES characters (character_id),
                FOREIGN KEY (current_revision_id)
                    REFERENCES association_revisions (association_revision_id)
                    DEFERRABLE INITIALLY DEFERRED
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS association_revisions (
                association_revision_id TEXT PRIMARY KEY,
                association_id TEXT NOT NULL,
                character_id TEXT NOT NULL,
                binding_id TEXT NOT NULL,
                placement TEXT NOT NULL,
                placement_order INTEGER NOT NULL,
                ordinal INTEGER NOT NULL,
                family TEXT NOT NULL,
                mode TEXT NOT NULL,
                display_summary TEXT NOT NULL,
                parent_revision_id TEXT,
                revision_sequence INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (association_id)
                    REFERENCES associations (association_id),
                FOREIGN KEY (character_id)
                    REFERENCES characters (character_id),
                FOREIGN KEY (binding_id)
                    REFERENCES bindings (binding_id),
                FOREIGN KEY (parent_revision_id)
                    REFERENCES association_revisions (association_revision_id),
                UNIQUE (association_id, revision_sequence)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_kit_contents (
                kit_record_id INTEGER PRIMARY KEY,
                kit_digest TEXT NOT NULL UNIQUE,
                kit_contract_version TEXT NOT NULL,
                placement_schema_version TEXT NOT NULL,
                kit_payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_kit_assignments (
                assignment_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                character_revision_id TEXT NOT NULL,
                kit_record_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (character_id)
                    REFERENCES characters (character_id),
                FOREIGN KEY (character_revision_id)
                    REFERENCES character_revisions (revision_id),
                FOREIGN KEY (kit_record_id)
                    REFERENCES character_kit_contents (kit_record_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_kit_current (
                character_id TEXT PRIMARY KEY,
                current_assignment_id TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (character_id)
                    REFERENCES characters (character_id),
                FOREIGN KEY (current_assignment_id)
                    REFERENCES character_kit_assignments (assignment_id)
                    DEFERRABLE INITIALLY DEFERRED
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS character_kit_assignment_members (
                assignment_id TEXT NOT NULL,
                association_id TEXT NOT NULL,
                association_revision_id TEXT NOT NULL,
                artifact_record_id INTEGER NOT NULL,
                artifact_digest TEXT NOT NULL,
                placement TEXT NOT NULL,
                placement_order INTEGER NOT NULL,
                ordinal INTEGER NOT NULL,
                PRIMARY KEY (assignment_id, association_id),
                FOREIGN KEY (assignment_id)
                    REFERENCES character_kit_assignments (assignment_id),
                FOREIGN KEY (association_id)
                    REFERENCES associations (association_id),
                FOREIGN KEY (association_revision_id)
                    REFERENCES association_revisions (association_revision_id),
                FOREIGN KEY (artifact_record_id)
                    REFERENCES skill_artifact_records (record_id)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS bindings_by_character
                ON bindings (character_id, created_at, binding_id)
            """,
            """
            CREATE INDEX IF NOT EXISTS association_revisions_by_association
                ON association_revisions (association_id, revision_sequence)
            """,
            """
            CREATE INDEX IF NOT EXISTS kit_assignments_by_character
                ON character_kit_assignments (character_id, created_at, assignment_id)
            """,
        )
        for statement in statements:
            self.connection.execute(statement)

    def _validate_schema(self) -> None:
        for table_name, required_columns in _CHARACTER_TABLE_COLUMNS.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(f"schema table {table_name} is incomplete")
        for table_name, required_columns in _HISTORICAL_REPORT_TABLE_COLUMNS.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(f"historical report table {table_name} is incomplete")
        for table_name, required_columns in _WORKSPACE_TABLE_COLUMNS.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(f"workspace table {table_name} is incomplete")
        for table_name, required_columns in _CHARACTER_PROPOSAL_TABLE_COLUMNS.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(
                    f"character proposal table {table_name} is incomplete"
                )
        for table_name, required_columns in _COMBAT_SKILLKIT_DRAFT_COLUMNS.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(
                    f"combat SkillKit draft table {table_name} is incomplete"
                )
        for table_name, required_columns in _COMBAT_SKILLKIT_GENERATION_RUN_COLUMNS.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(
                    f"combat SkillKit generation table {table_name} is incomplete"
                )
        for table_name, required_columns in {
            "live_acceptance_runs": {
                "acceptance_run_id",
                "request_fingerprint",
                "job_id",
                "status",
                "active_slot",
                "provider",
                "model",
                "phase",
                "error_code",
                "reason_code",
                "diagnostic_json",
                "audit_reference",
                "created_at",
                "submitted_at",
                "started_at",
                "finished_at",
                "updated_at",
            },
            "live_acceptance_attempts": {
                "audit_id",
                "acceptance_run_id",
                "invocation_id",
                "attempt_index",
                "provider",
                "model",
                "response_contract",
                "response_mode",
                "invocation_purpose",
                "status",
                "started_at",
                "finished_at",
                "elapsed_ms",
                "provider_request_id",
                "error_category",
                "http_status",
                "finish_reason",
                "input_tokens",
                "output_tokens",
                "total_tokens",
            },
        }.items():
            columns = {
                row[1] for row in self.connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not required_columns <= columns:
                raise PersistenceIntegrityError(
                    f"live acceptance table {table_name} is incomplete"
                )


__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "DEFAULT_BUSY_TIMEOUT_MS",
    "LEGACY_SCHEMA_VERSION",
    "PersistenceUnitOfWork",
]
