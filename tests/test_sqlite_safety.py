from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from persistence import PersistenceUnitOfWork
from persistence.errors import PersistenceSchemaUnsupportedError
from persistence.sqlite_safety import (
    SQLiteSafetyError,
    create_database_watermark,
    create_immutable_online_backup,
    create_online_backup,
    create_recovery_only_marker,
    create_watermarked_online_backup,
    inspect_database,
    prune_immutable_online_backups,
    reject_recovery_only_database,
    restore_verified_backup,
    verify_backup_manifest,
    verify_database_watermark,
)


def _create_versioned_database(path: Path) -> str:
    with PersistenceUnitOfWork(path) as unit:
        draft = unit.combat_skillkit_drafts.create(
            "char-test",
            "combat_skillkit_authoring_draft_v1",
            "source-fingerprint",
            {"brief": "initial", "skills": []},
        )
    return draft.draft_id


def test_online_backup_copies_committed_wal_content_and_never_overwrites(tmp_path: Path) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "backup.sqlite3"
    connection = sqlite3.connect(source)
    try:
        assert connection.execute("PRAGMA journal_mode = WAL").fetchone()[0].lower() == "wal"
        connection.execute("CREATE TABLE notes (note_id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        connection.commit()
        connection.execute("INSERT INTO notes(body) VALUES ('committed in WAL')")
        connection.commit()
        result = create_online_backup(source, target)
        assert result.state.integrity_check == "ok"
        assert result.state.logical_sha256 == inspect_database(source).logical_sha256
        with sqlite3.connect(target) as copied:
            assert copied.execute("SELECT body FROM notes").fetchone() == ("committed in WAL",)
    finally:
        connection.close()

    existing = tmp_path / "existing.sqlite3"
    existing.write_bytes(b"keep this existing file")
    with pytest.raises(FileExistsError):
        create_online_backup(source, existing)
    assert existing.read_bytes() == b"keep this existing file"


def test_watermark_advances_on_commit_and_rejects_stale_restoration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "studio.sqlite3"
    watermark_path = tmp_path / "control" / "watermark.json"
    backup_directory = tmp_path / "backups"
    draft_id = _create_versioned_database(database)
    baseline_backup, _ = create_immutable_online_backup(database, backup_directory)
    watermark = create_database_watermark(
        database,
        watermark_path,
        purpose="ISOLATED_TEST",
    )
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)

    with PersistenceUnitOfWork(database) as unit:
        previous = unit.combat_skillkit_drafts.get(draft_id)
        unit.combat_skillkit_drafts.update(
            draft_id,
            previous.revision,
            payload={"brief": "saved before close", "skills": ["one"]},
            source_fingerprint="source-fingerprint-v2",
        )

    verified = verify_database_watermark(database, watermark_path)
    assert verified["generation"] == int(watermark["generation"]) + 1
    with PersistenceUnitOfWork(database) as reopened:
        saved = reopened.combat_skillkit_drafts.get(draft_id)
        assert saved.revision == 2
        assert saved.payload["brief"] == "saved before close"

    restored_path = tmp_path / "recovered.sqlite3"
    with pytest.raises(SQLiteSafetyError, match="older or different"):
        restore_verified_backup(
            baseline_backup.database_path,
            restored_path,
            trusted_watermark_path=watermark_path,
        )
    assert not restored_path.exists()
    with pytest.raises(SQLiteSafetyError, match="unavailable or invalid"):
        restore_verified_backup(
            baseline_backup.database_path,
            restored_path,
            trusted_watermark_path=tmp_path / "missing-watermark.json",
        )

    current, _ = create_immutable_online_backup(database, backup_directory)
    recovered = restore_verified_backup(
        current.database_path,
        restored_path,
        trusted_watermark_path=watermark_path,
    )
    assert recovered.state.logical_sha256 == inspect_database(database).logical_sha256
    state, manifest = verify_backup_manifest(current.database_path)
    assert state.logical_sha256 == manifest["logical_sha256"]


def test_watermark_detects_database_rollback_and_recovery_only_sources_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "studio.sqlite3"
    backup_directory = tmp_path / "backups"
    watermark_path = tmp_path / "control" / "watermark.json"
    baseline_watermark_path = tmp_path / "control" / "baseline-watermark.json"
    draft_id = _create_versioned_database(database)
    baseline, _ = create_immutable_online_backup(database, backup_directory)
    create_database_watermark(
        database,
        baseline_watermark_path,
        purpose="ISOLATED_TEST",
    )

    with PersistenceUnitOfWork(database) as unit:
        draft = unit.combat_skillkit_drafts.get(draft_id)
        unit.combat_skillkit_drafts.update(
            draft_id,
            draft.revision,
            payload={"brief": "newer state", "skills": ["one"]},
            source_fingerprint="source-fingerprint-v2",
        )
    create_database_watermark(database, watermark_path, purpose="ISOLATED_TEST")
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)

    # This replacement only touches the disposable pytest database after all
    # connections have closed; it simulates restoring an older file by hand.
    database.write_bytes(baseline.database_path.read_bytes())
    with pytest.raises(SQLiteSafetyError, match="content differs"):
        verify_database_watermark(database, watermark_path)
    with pytest.raises(SQLiteSafetyError, match="content differs"):
        with PersistenceUnitOfWork(database) as unit:
            draft = unit.combat_skillkit_drafts.get(draft_id)
            unit.combat_skillkit_drafts.update(
                draft_id,
                draft.revision,
                payload={"brief": "must not commit", "skills": ["one"]},
                source_fingerprint="source-fingerprint-v3",
            )

    recovery_watermark = tmp_path / "control" / "recovery-only.json"
    recovered_copy = tmp_path / "recovered-copy.sqlite3"
    restore_verified_backup(
        baseline.database_path,
        recovered_copy,
        trusted_watermark_path=baseline_watermark_path,
    )
    create_database_watermark(
        recovered_copy,
        recovery_watermark,
        purpose="RECOVERY_BASELINE",
    )
    with pytest.raises(SQLiteSafetyError, match="not writable or production eligible"):
        verify_database_watermark(recovered_copy, recovery_watermark)

    marker = create_recovery_only_marker(recovered_copy)
    assert marker.is_file()
    with pytest.raises(SQLiteSafetyError, match="RECOVERY_BASELINE"):
        reject_recovery_only_database(recovered_copy)


def test_parallel_managed_commits_keep_watermark_generations_monotonic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "studio.sqlite3"
    watermark_path = tmp_path / "control" / "watermark.json"
    _create_versioned_database(database)
    create_database_watermark(database, watermark_path, purpose="ISOLATED_TEST")
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)

    def save_probe(index: int) -> str:
        with PersistenceUnitOfWork(database) as unit:
            record = unit.combat_skillkit_drafts.create(
                f"parallel-check-{index}",
                "combat_skillkit_authoring_draft_v1",
                f"source-{index}",
                {"brief": f"parallel {index}", "skills": []},
            )
            return record.draft_id

    with ThreadPoolExecutor(max_workers=4) as executor:
        saved_ids = tuple(executor.map(save_probe, range(4)))

    watermark = verify_database_watermark(database, watermark_path)
    assert watermark["generation"] == 4
    with PersistenceUnitOfWork(database) as reopened:
        assert all(reopened.combat_skillkit_drafts.get(record_id) for record_id in saved_ids)


def test_watermarked_database_schema_is_not_automatically_migrated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "old-schema.sqlite3"
    watermark_path = tmp_path / "control" / "old-schema-watermark.json"
    _create_versioned_database(database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE persistence_meta SET value = '10' WHERE key = 'schema_version'"
        )
    create_database_watermark(database, watermark_path, purpose="ISOLATED_TEST")
    logical_before = inspect_database(database).logical_sha256
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)

    with pytest.raises(PersistenceSchemaUnsupportedError, match="automatic migration is disabled"):
        PersistenceUnitOfWork(database)
    assert inspect_database(database).logical_sha256 == logical_before


def test_studio_startup_rejects_a_marked_recovery_copy_before_launch(tmp_path: Path) -> None:
    from game_ai_agent.studio import StudioConfig, StudioError, run_studio

    database = tmp_path / "recovery.sqlite3"
    _create_versioned_database(database)
    create_recovery_only_marker(database)
    config = StudioConfig(
        repository_root=Path(__file__).resolve().parents[1],
        db_path=database,
        no_browser=True,
    )

    with pytest.raises(StudioError, match="protected recovery baseline"):
        run_studio(config)
    from web.app import create_production_app

    with pytest.raises(RuntimeError, match="protected recovery baseline"):
        create_production_app(database)


def test_studio_safety_requires_watermark_and_backup_directory_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from game_ai_agent.studio import StudioError, _validate_database_safety_configuration

    database = tmp_path / "studio.sqlite3"
    _create_versioned_database(database)
    watermark_path = tmp_path / "watermark.json"
    create_database_watermark(
        database,
        watermark_path,
        purpose="ACTIVE",
        production_eligible=True,
    )
    backup_directory = tmp_path / "backups"

    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    monkeypatch.delenv("GAME_AI_AGENT_DB_BACKUP_DIRECTORY", raising=False)
    with pytest.raises(StudioError, match="requires both"):
        _validate_database_safety_configuration(database)

    monkeypatch.setenv("GAME_AI_AGENT_DB_BACKUP_DIRECTORY", str(backup_directory))
    assert _validate_database_safety_configuration(database) == (watermark_path, backup_directory)
    backup, manifest = create_watermarked_online_backup(
        database,
        watermark_path,
        backup_directory,
    )
    assert backup.database_path.is_file()
    assert manifest.is_file()

    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE combat_skillkit_drafts SET source_fingerprint = 'untracked-change'")
    with pytest.raises(SQLiteSafetyError, match="content differs"):
        create_watermarked_online_backup(database, watermark_path, backup_directory)

    recovery_database = tmp_path / "recovery-baseline.sqlite3"
    monkeypatch.delenv("GAME_AI_AGENT_DB_WATERMARK_PATH", raising=False)
    _create_versioned_database(recovery_database)
    recovery_watermark = tmp_path / "recovery-watermark.json"
    create_database_watermark(
        recovery_database,
        recovery_watermark,
        purpose="RECOVERY_BASELINE",
        production_eligible=False,
    )
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(recovery_watermark))
    with pytest.raises(StudioError, match="recovery watermark"):
        _validate_database_safety_configuration(recovery_database)


def test_studio_monitor_runs_and_fails_closed_on_required_periodic_backup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from game_ai_agent import studio

    class _AliveProcess:
        def poll(self) -> None:
            return None

    monotonic_values = iter([0.0, 301.0, 302.0])
    shutdown_checks = iter([None, 0])
    backups: list[str] = []
    monkeypatch.setattr(studio.time, "monotonic", lambda: next(monotonic_values))
    monkeypatch.setattr(studio.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(studio, "_readiness_matches", lambda *_args: (True, "ready"))
    monkeypatch.setattr(studio, "_studio_page_ready", lambda *_args: (True, "ready"))

    reason, code = studio._monitor_owned_services(
        studio.StudioConfig(Path(".")),
        backend=_AliveProcess(),
        frontend=_AliveProcess(),
        identity={},
        shutdown_requested=lambda: next(shutdown_checks),
        periodic_backup=lambda: backups.append("verified"),
    )
    assert (reason, code) == ("shutdown requested", 0)
    assert backups == ["verified"]

    monotonic_values = iter([0.0, 301.0])
    monkeypatch.setattr(studio.time, "monotonic", lambda: next(monotonic_values))

    def fail_backup() -> None:
        raise SQLiteSafetyError("test backup failure")

    reason, code = studio._monitor_owned_services(
        studio.StudioConfig(Path(".")),
        backend=_AliveProcess(),
        frontend=_AliveProcess(),
        identity={},
        shutdown_requested=lambda: None,
        periodic_backup=fail_backup,
    )
    assert code == 1
    assert reason is not None and "required database backup failed" in reason


def _managed_backup_name(timestamp: str, index: int) -> str:
    return f"studio-{timestamp}-{index:032x}.sqlite3"


def _write_managed_backup_pair(
    backup_directory: Path,
    name: str,
    *,
    with_manifest: bool = True,
) -> tuple[Path, Path | None]:
    """Retention matches managed backups by name, so fixture bytes are irrelevant."""

    backup_directory.mkdir(parents=True, exist_ok=True)
    database_path = backup_directory / name
    database_path.write_bytes(b"retention fixture")
    if not with_manifest:
        return database_path, None
    manifest_path = backup_directory / (name + ".manifest.json")
    manifest_path.write_text("{}", encoding="utf-8")
    return database_path, manifest_path


def test_backup_retention_keeps_recent_daily_and_oldest_managed_pairs(tmp_path: Path) -> None:
    backup_directory = tmp_path / "backups"
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    kept_names = {
        _managed_backup_name("20261110T120000Z", 1),  # oldest managed backup (baseline archive)
        _managed_backup_name("20261111T150000Z", 2),  # newest backup of 2026-11-11
        _managed_backup_name("20261112T100000Z", 3),  # only backup of 2026-11-12
        _managed_backup_name("20261113T100000Z", 4),  # newest backup of 2026-11-13
        _managed_backup_name("20261223T115959Z", 5),  # newest older backup of 2026-12-23
        _managed_backup_name("20261223T120000Z", 6),  # exactly on the 24h cutoff
        _managed_backup_name("20261223T130000Z", 7),  # inside the 24h window
        _managed_backup_name("20261224T110000Z", 8),  # inside the 24h window
    }
    deleted_names = {
        _managed_backup_name("20261111T100000Z", 9),  # superseded on the same older UTC day
        _managed_backup_name("20261113T090000Z", 10),  # superseded; has no manifest to remove
    }
    without_manifest = {_managed_backup_name("20261113T090000Z", 10)}
    paths: dict[str, tuple[Path, Path | None]] = {}
    for name in kept_names | deleted_names:
        paths[name] = _write_managed_backup_pair(
            backup_directory,
            name,
            with_manifest=name not in without_manifest,
        )

    # Non-managed entries in the same directory must never be touched.
    foreign_files = [
        backup_directory / "studio-isolated-stage-a.sqlite3",
        backup_directory / "notes.txt",
        backup_directory / ("studio-20260230T120000Z-" + "1" * 32 + ".sqlite3"),
        backup_directory / ("studio-20261110T120000Z-" + "Z" * 32 + ".sqlite3"),
        backup_directory / (_managed_backup_name("20261110T120000Z", 2) + ".manifest.json"),
    ]
    for path in foreign_files:
        path.write_bytes(b"untouched")
    foreign_directory = backup_directory / _managed_backup_name("20200101T000000Z", 99)
    foreign_directory.mkdir()
    (foreign_directory / "child.txt").write_text("untouched", encoding="utf-8")

    result = prune_immutable_online_backups(backup_directory, now=now)

    assert result.errors == ()
    assert set(result.kept) == kept_names
    assert set(result.deleted) == deleted_names
    for name in kept_names:
        database_path, manifest_path = paths[name]
        assert database_path.is_file()
        if manifest_path is not None:
            assert manifest_path.is_file()
    for name in deleted_names:
        database_path, manifest_path = paths[name]
        assert not database_path.exists()
        if manifest_path is not None:
            assert not manifest_path.exists()
    for path in foreign_files:
        assert path.is_file()
    assert foreign_directory.is_dir()
    assert (foreign_directory / "child.txt").is_file()

    repeated = prune_immutable_online_backups(backup_directory, now=now)
    assert repeated.deleted == ()
    assert repeated.errors == ()
    assert set(repeated.kept) == kept_names


def test_new_managed_backup_prunes_superseded_old_backups(tmp_path: Path) -> None:
    database = tmp_path / "studio.sqlite3"
    _create_versioned_database(database)
    backup_directory = tmp_path / "backups"
    oldest = _managed_backup_name("20200101T100000Z", 1)
    superseded = _managed_backup_name("20200102T100000Z", 2)
    daily_latest = _managed_backup_name("20200102T110000Z", 3)
    for name in (oldest, superseded, daily_latest):
        _write_managed_backup_pair(backup_directory, name)

    result, manifest_path = create_immutable_online_backup(database, backup_directory)

    assert result.database_path.is_file()
    assert manifest_path.is_file()
    assert (backup_directory / oldest).is_file()
    assert (backup_directory / daily_latest).is_file()
    assert (backup_directory / (daily_latest + ".manifest.json")).is_file()
    assert not (backup_directory / superseded).exists()
    assert not (backup_directory / (superseded + ".manifest.json")).exists()


def test_backup_retention_failure_warns_without_failing_new_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from persistence import sqlite_safety

    database = tmp_path / "studio.sqlite3"
    _create_versioned_database(database)
    backup_directory = tmp_path / "backups"
    monkeypatch.setattr(
        sqlite_safety,
        "prune_immutable_online_backups",
        lambda _directory: sqlite_safety.BackupRetentionResult(
            kept=(),
            deleted=(),
            errors=("studio-old.sqlite3: permission denied",),
        ),
    )

    result, manifest_path = create_immutable_online_backup(database, backup_directory)

    assert result.database_path.is_file()
    assert manifest_path.is_file()
    stderr = capsys.readouterr().err
    assert "backup retention" in stderr
    assert "studio-old.sqlite3: permission denied" in stderr
