from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event

import pytest

from character_intelligence.hybrid_ir.playground import (
    build_playground_context,
    build_playground_evaluation_context,
    run_playground_context_pipeline,
)
from character_intelligence.hybrid_ir.runner import FakeProvider
from character_intelligence.skill_artifact import build_skill_design_artifact
from persistence.errors import (
    PersistenceContractUnsupportedError,
    PersistenceIntegrityError,
    PersistenceSchemaUnsupportedError,
)
from persistence.sqlite_store import PersistenceUnitOfWork

ROOT = Path(__file__).resolve().parents[1]


def _fixture(case_id: str = "character_alignment_support_v1") -> dict[str, object]:
    path = ROOT / "tests" / "fixtures" / "hybrid_final_coverage_v2_goldens.json"
    return json.loads(path.read_text(encoding="utf-8"))[case_id]


def _artifact(
    *,
    case_id: str = "character_alignment_support_v1",
    provider: str | None = "provider-a",
    run_id: str | None = "run-a",
):
    context = build_playground_context("support", "active", "Design a Chinese support skill.")
    result = run_playground_context_pipeline(
        FakeProvider(_fixture(case_id)),
        context,
        build_playground_evaluation_context("support", "active"),
        model="offline-fixture",
        language="zh-CN",
        repo_root=ROOT,
        invocation_id=run_id or "artifact-test",
    )
    assert result.candidate and result.report and result.validated_ir and result.compiler_provenance
    return build_skill_design_artifact(
        result.validated_ir,
        result.candidate,
        result.report,
        result.compiler_provenance,
        provider=provider,
        model="fixture-model",
        run_id=run_id,
    )


def test_new_database_bootstraps_versioned_schema_and_foreign_keys(tmp_path) -> None:
    database_path = tmp_path / "测试" / "studio.db"

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        assert unit_of_work.schema_version == 11
        assert unit_of_work.connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        tables = {
            row[0]
            for row in unit_of_work.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert {
        "persistence_meta",
        "skill_artifact_contents",
        "skill_artifact_records",
        "characters",
        "character_revisions",
        "bindings",
        "associations",
        "association_revisions",
        "character_kit_contents",
        "character_kit_assignments",
        "character_kit_current",
        "character_kit_assignment_members",
        "skill_evaluation_reports",
        "character_skill_alignment_reports",
        "character_kit_role_coverage_reports",
        "live_acceptance_runs",
        "live_acceptance_attempts",
        "character_draft_proposals",
        "combat_skillkit_drafts",
        "combat_skillkit_generation_runs",
    } <= tables
    assert database_path.is_file()

    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT value FROM persistence_meta WHERE key = 'schema_version'"
        ).fetchone() == ("11",)


def test_unit_of_work_keeps_deferred_default_and_allows_explicit_immediate_mode(tmp_path) -> None:
    database_path = tmp_path / "transaction-modes.sqlite3"
    with PersistenceUnitOfWork(database_path):
        pass

    with PersistenceUnitOfWork(database_path) as deferred:
        competing_writer = sqlite3.connect(database_path, isolation_level=None, timeout=0)
        try:
            competing_writer.execute("BEGIN IMMEDIATE")
            competing_writer.rollback()
        finally:
            competing_writer.close()
        assert deferred.connection.in_transaction
        with pytest.raises(sqlite3.ProgrammingError, match="Cannot change transaction mode"):
            deferred.begin(mode="IMMEDIATE")

    with PersistenceUnitOfWork(database_path, transaction_mode="IMMEDIATE") as immediate:
        competing_writer = sqlite3.connect(database_path, isolation_level=None, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                competing_writer.execute("BEGIN IMMEDIATE")
        finally:
            competing_writer.close()
        assert immediate.connection.in_transaction


def test_concurrent_immediate_transactions_surface_retryable_sqlite_lock(tmp_path) -> None:
    """A competing immediate writer must fail while the first holds the write lock."""
    database_path = tmp_path / "concurrent-immediate.sqlite3"
    with PersistenceUnitOfWork(database_path):
        pass

    first_writer_acquired = Event()
    release_first_writer = Event()

    def hold_writer_lock() -> None:
        with PersistenceUnitOfWork(
            database_path,
            busy_timeout_ms=0,
            transaction_mode="IMMEDIATE",
        ):
            first_writer_acquired.set()
            if not release_first_writer.wait(timeout=5):
                raise TimeoutError("test did not release the first SQLite writer")

    def attempt_second_writer() -> sqlite3.OperationalError | None:
        if not first_writer_acquired.wait(timeout=5):
            raise TimeoutError("first SQLite writer did not acquire its lock")
        try:
            with PersistenceUnitOfWork(
                database_path,
                busy_timeout_ms=0,
                transaction_mode="IMMEDIATE",
            ):
                return None
        except sqlite3.OperationalError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_writer = executor.submit(hold_writer_lock)
        try:
            lock_error = executor.submit(attempt_second_writer).result(timeout=5)
        finally:
            release_first_writer.set()
        first_writer.result(timeout=5)

    assert isinstance(lock_error, sqlite3.OperationalError)
    assert lock_error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY


def test_parallel_first_open_serializes_schema_bootstrap(tmp_path) -> None:
    """Cold concurrent Web requests must not race SQLite's schema transaction."""
    database_path = tmp_path / "concurrent-first-open.sqlite3"
    workers = 16
    barrier = Barrier(workers)

    def open_database(_index: int) -> int:
        barrier.wait(timeout=5)
        with PersistenceUnitOfWork(database_path, busy_timeout_ms=0) as unit:
            assert unit.busy_timeout_ms == 0
            return unit.schema_version

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(open_database, range(workers)))

    assert results == [11] * workers


def test_unrelated_databases_can_validate_in_parallel(tmp_path, monkeypatch):
    """A slow validation must never hold a process-wide schema lock."""
    validating = Barrier(2, timeout=5)
    validate = PersistenceUnitOfWork._validate_schema

    def validate_together(unit):
        validating.wait()
        validate(unit)

    monkeypatch.setattr(PersistenceUnitOfWork, "_validate_schema", validate_together)

    def open_database(name):
        with PersistenceUnitOfWork(tmp_path / name, busy_timeout_ms=0) as unit:
            return unit.schema_version

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert list(executor.map(open_database, ["a.sqlite3", "b.sqlite3"])) == [11, 11]


def test_schema_v6_migration_adds_proposal_storage_without_dropping_existing_data(
    tmp_path,
) -> None:
    database_path = tmp_path / "schema-v6.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        artifact = _artifact()
        saved = unit.skill_artifacts.save(artifact)
        unit.connection.execute("DROP TABLE character_draft_proposals")
        unit.connection.execute(
            "UPDATE persistence_meta SET value = '6' WHERE key = 'schema_version'"
        )

    with PersistenceUnitOfWork(database_path) as migrated:
        assert migrated.schema_version == 11
        assert migrated.connection.execute(
            "SELECT COUNT(*) FROM characters"
        ).fetchone()[0] == 0
        assert migrated.skill_artifacts.get(saved.record_id).artifact == artifact
        tables = {
            row[0]
            for row in migrated.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "character_draft_proposals" in tables
    assert "character_revisions" in tables
    assert "live_acceptance_runs" in tables
    assert "combat_skillkit_drafts" in tables
    assert "combat_skillkit_generation_runs" in tables


def test_schema_v7_migration_adds_combat_skillkit_drafts_without_dropping_data(
    tmp_path,
) -> None:
    database_path = tmp_path / "schema-v7.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        artifact = _artifact()
        saved = unit.skill_artifacts.save(artifact)
        unit.connection.execute("DROP TABLE combat_skillkit_drafts")
        unit.connection.execute(
            "UPDATE persistence_meta SET value = '7' WHERE key = 'schema_version'"
        )

    with PersistenceUnitOfWork(database_path) as migrated:
        assert migrated.schema_version == 11
        assert migrated.skill_artifacts.get(saved.record_id).artifact == artifact
        assert migrated.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'combat_skillkit_drafts'"
        ).fetchone()[0] == "combat_skillkit_drafts"


def test_schema_v8_migration_adds_generation_runs_without_dropping_drafts(tmp_path) -> None:
    database_path = tmp_path / "schema-v8.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        saved = unit.combat_skillkit_drafts.create(
            "char_saved", "combat-skillkit/2.0", "fingerprint-v1", {"kept": True}
        )
        unit.connection.execute("DROP TABLE combat_skillkit_generation_runs")
        unit.connection.execute(
            "UPDATE persistence_meta SET value = '8' WHERE key = 'schema_version'"
        )

    with PersistenceUnitOfWork(database_path) as migrated:
        assert migrated.schema_version == 11
        assert migrated.combat_skillkit_drafts.get(saved.draft_id).payload == {"kept": True}
        tables = {
            row[0]
            for row in migrated.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "combat_skillkit_generation_runs" in tables


def test_schema_v9_migration_adds_resumable_generation_inputs(tmp_path) -> None:
    database_path = tmp_path / "schema-v9.sqlite3"
    with PersistenceUnitOfWork(database_path):
        pass
    with sqlite3.connect(database_path) as connection:
        connection.execute("DROP TABLE combat_skillkit_generation_runs")
        connection.execute(
            """
            CREATE TABLE combat_skillkit_generation_runs (
                run_id TEXT PRIMARY KEY,
                character_id TEXT NOT NULL,
                source_fingerprint TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                scope_json TEXT NOT NULL,
                base_kit_json TEXT NOT NULL,
                status TEXT NOT NULL,
                current_stage TEXT NOT NULL,
                stage_status_json TEXT NOT NULL,
                core_proposal_json TEXT,
                numeric_proposal_json TEXT,
                final_kit_json TEXT,
                error_json TEXT,
                audit_json TEXT NOT NULL,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                resume_count INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO combat_skillkit_generation_runs (
                run_id, character_id, source_fingerprint, provider, model,
                scope_json, base_kit_json, status, current_stage,
                stage_status_json, audit_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "run-v9",
                "char_saved",
                "fingerprint-v9",
                "deepseek",
                "deepseek-flash",
                '["all"]',
                '{"character_id":"char_saved"}',
                "INTERRUPTED_UNKNOWN",
                "numeric_detail",
                '{"core_design":"SUCCEEDED","numeric_detail":"INTERRUPTED_UNKNOWN","compile":"NOT_STARTED"}',
                '[{"stage":"core_design"}]',
                "2026-10-25T00:00:00+00:00",
                "2026-10-25T00:00:00+00:00",
            ),
        )
        connection.execute(
            "UPDATE persistence_meta SET value = '9' WHERE key = 'schema_version'"
        )

    with PersistenceUnitOfWork(database_path) as migrated:
        record = migrated.combat_skillkit_generation_runs.get("run-v9")
        assert migrated.schema_version == 11

    assert record.status == "INTERRUPTED_UNKNOWN"
    assert record.brief == ""
    assert record.character_context == {}
    assert record.audits == [{"stage": "core_design"}]
def test_artifact_round_trip_survives_connection_restart(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        saved = unit_of_work.skill_artifacts.save(artifact)

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        restored = unit_of_work.skill_artifacts.get(saved.record_id)

    assert restored.artifact == artifact
    assert restored.artifact_digest == artifact.artifact_digest


def test_duplicate_authoring_record_is_idempotent_and_content_is_deduplicated(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        first = unit_of_work.skill_artifacts.save(artifact)
        second = unit_of_work.skill_artifacts.save(artifact)
        records = unit_of_work.skill_artifacts.find_by_digest(artifact.artifact_digest)

    assert first.record_id == second.record_id
    assert len(records) == 1
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM skill_artifact_contents").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM skill_artifact_records").fetchone()[0] == 1


def test_same_content_with_different_provenance_keeps_two_records(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    first_artifact = _artifact(provider="provider-a", run_id="run-a")
    second_artifact = replace(
        first_artifact,
        provenance=replace(first_artifact.provenance, provider="provider-b", run_id="run-b"),
    )
    assert first_artifact.artifact_digest == second_artifact.artifact_digest
    assert first_artifact.to_mapping() != second_artifact.to_mapping()

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        first = unit_of_work.skill_artifacts.save(first_artifact)
        second = unit_of_work.skill_artifacts.save(second_artifact)
        records = unit_of_work.skill_artifacts.find_by_digest(first_artifact.artifact_digest)

    assert first.record_id != second.record_id
    assert [item.artifact.provenance.provider for item in records] == ["provider-a", "provider-b"]
    assert len({item.content_id for item in records}) == 1


def test_different_canonical_content_creates_independent_content_rows(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    first_artifact = _artifact(case_id="character_alignment_support_v1")
    second_artifact = _artifact(case_id="character_alignment_main_dps_v1")
    assert first_artifact.artifact_digest != second_artifact.artifact_digest

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        unit_of_work.skill_artifacts.save(first_artifact)
        unit_of_work.skill_artifacts.save(second_artifact)

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM skill_artifact_contents").fetchone()[0] == 2


def test_failed_unit_of_work_rolls_back_artifact_write(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()

    with pytest.raises(RuntimeError, match="abort"):
        with PersistenceUnitOfWork(database_path) as unit_of_work:
            unit_of_work.skill_artifacts.save(artifact)
            raise RuntimeError("abort")

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        assert not unit_of_work.skill_artifacts.exists(artifact.artifact_digest)


def test_unknown_database_schema_fails_closed_without_reset(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    with PersistenceUnitOfWork(database_path):
        pass
    with sqlite3.connect(database_path) as connection:
        connection.execute("UPDATE persistence_meta SET value = '99' WHERE key = 'schema_version'")

    with pytest.raises(PersistenceSchemaUnsupportedError):
        PersistenceUnitOfWork(database_path)

    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT value FROM persistence_meta WHERE key = 'schema_version'"
        ).fetchone() == ("99",)


def test_existing_database_reopens_without_resetting_records(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()
    with PersistenceUnitOfWork(database_path) as unit_of_work:
        saved = unit_of_work.skill_artifacts.save(artifact)

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        assert unit_of_work.skill_artifacts.get(saved.record_id).artifact == artifact


def test_tampered_canonical_payload_fails_closed(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()
    with PersistenceUnitOfWork(database_path) as unit_of_work:
        saved = unit_of_work.skill_artifacts.save(artifact)

    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT canonical_artifact_json FROM skill_artifact_contents WHERE artifact_digest = ?",
            (artifact.artifact_digest,),
        ).fetchone()
        payload = json.loads(row[0])
        payload["display_summary"] = "tampered"
        connection.execute(
            "UPDATE skill_artifact_contents SET canonical_artifact_json = ? WHERE artifact_digest = ?",
            (json.dumps(payload, ensure_ascii=False), artifact.artifact_digest),
        )

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        with pytest.raises(PersistenceIntegrityError):
            unit_of_work.skill_artifacts.get(saved.record_id)


def test_tampered_record_digest_fails_closed(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    first_artifact = _artifact(case_id="character_alignment_support_v1")
    second_artifact = _artifact(case_id="character_alignment_main_dps_v1")
    with PersistenceUnitOfWork(database_path) as unit_of_work:
        first = unit_of_work.skill_artifacts.save(first_artifact)
        unit_of_work.skill_artifacts.save(second_artifact)

    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE skill_artifact_records SET artifact_digest = ? WHERE record_id = ?",
            (second_artifact.artifact_digest, first.record_id),
        )

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        with pytest.raises(PersistenceIntegrityError):
            unit_of_work.skill_artifacts.get(first.record_id)


def test_unsupported_artifact_contract_fails_closed(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()
    with PersistenceUnitOfWork(database_path) as unit_of_work:
        saved = unit_of_work.skill_artifacts.save(artifact)

    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT artifact_envelope_json FROM skill_artifact_records WHERE record_id = ?",
            (saved.record_id,),
        ).fetchone()
        payload = json.loads(row[0])
        payload["artifact_contract_version"] = "skill-design-artifact/9.0"
        connection.execute(
            "UPDATE skill_artifact_records SET artifact_envelope_json = ? WHERE record_id = ?",
            (json.dumps(payload, ensure_ascii=False), saved.record_id),
        )

    with PersistenceUnitOfWork(database_path) as unit_of_work:
        with pytest.raises(PersistenceContractUnsupportedError):
            unit_of_work.skill_artifacts.get(saved.record_id)


def test_sqlite_configuration_is_bounded_and_storage_has_no_secret_fields(tmp_path) -> None:
    database_path = tmp_path / "studio.db"
    artifact = _artifact()
    with PersistenceUnitOfWork(database_path) as unit_of_work:
        unit_of_work.skill_artifacts.save(artifact)
        assert unit_of_work.busy_timeout_ms == 5_000
        assert unit_of_work.journal_mode in {
            "delete",
            "truncate",
            "persist",
            "memory",
            "wal",
            "off",
        }

    with sqlite3.connect(database_path) as connection:
        values = (
            connection.execute("SELECT canonical_artifact_json FROM skill_artifact_contents")
            .fetchone()[0]
            .lower()
        )
        values += (
            connection.execute("SELECT artifact_envelope_json FROM skill_artifact_records")
            .fetchone()[0]
            .lower()
        )
    for forbidden in ("api_key", "authorization", "cookie", "raw_response", "system_prompt"):
        assert forbidden not in values
