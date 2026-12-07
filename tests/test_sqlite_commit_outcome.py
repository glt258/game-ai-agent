from __future__ import annotations

import sqlite3

import pytest

import persistence.sqlite_store as sqlite_store
from persistence.errors import PersistenceCommitAppliedError
from persistence.sqlite_safety import (
    SQLiteSafetyError,
    create_database_watermark,
    verify_database_watermark,
)
from persistence.sqlite_store import PersistenceUnitOfWork


def test_watermark_failure_reports_that_database_commit_already_succeeded(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "studio.sqlite3"
    watermark_path = tmp_path / "control" / "watermark.json"
    with PersistenceUnitOfWork(database_path):
        pass
    create_database_watermark(database_path, watermark_path, purpose="ISOLATED_TEST")
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)

    def fail_watermark_update(*_args, **_kwargs):
        raise SQLiteSafetyError("synthetic watermark write failure")

    monkeypatch.setattr(sqlite_store, "write_database_watermark_after_commit", fail_watermark_update)
    with pytest.raises(PersistenceCommitAppliedError) as error_info:
        with PersistenceUnitOfWork(database_path) as unit_of_work:
            unit_of_work.connection.execute(
                "INSERT INTO persistence_meta (key, value) VALUES (?, ?)",
                ("t5_synthetic_commit", "present"),
            )

    error = error_info.value
    assert error.database_committed is True
    assert error.recovery_watermark_updated is False
    assert isinstance(error.__cause__, SQLiteSafetyError)

    with sqlite3.connect(database_path) as connection:
        value = connection.execute(
            "SELECT value FROM persistence_meta WHERE key = 't5_synthetic_commit'"
        ).fetchone()
    assert value == ("present",)
    with pytest.raises(SQLiteSafetyError, match="content differs"):
        verify_database_watermark(database_path, watermark_path)
