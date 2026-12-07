from __future__ import annotations

from fastapi.testclient import TestClient

from persistence.errors import PersistenceCommitAppliedError
from persistence.sqlite_safety import SQLiteSafetyError
from web.app import create_app


def test_committed_database_change_is_not_reported_as_retryable_failure(tmp_path) -> None:
    app = create_app(database_path=tmp_path / "studio.sqlite")

    @app.get("/api/__committed_write_probe")
    def _raise_commit_outcome_probe() -> None:  # pragma: no cover - executed through the client
        try:
            raise SQLiteSafetyError("synthetic watermark failure detail")
        except SQLiteSafetyError as cause:
            raise PersistenceCommitAppliedError() from cause

    client = TestClient(app, raise_server_exceptions=False, client=("127.0.0.1", 45555))
    response = client.get("/api/__committed_write_probe")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "PERSISTENCE_COMMITTED_RECOVERY_PENDING"
    assert error["retryable"] is False
    assert error["details"] == {
        "commit_status": "committed",
        "recovery_watermark_status": "stale",
    }
    assert "Do not repeat" in error["message"]
    assert "synthetic watermark failure detail" not in response.text
