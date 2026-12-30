"""HTTP error contract tests: missing records must be 404, and internal errors
must stay traceable through their diagnostic reference.

WHY these exist: a missing draft used to surface as an unexplained HTTP 500
whose only trace was a line on the Studio terminal, which is unreachable once
the launching window is gone.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.app import _persist_diagnostic, create_app


@pytest.fixture(autouse=True)
def isolate_web_diagnostics(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Exercise the real directory resolution, including rotation and write failures."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))


def _client(tmp_path: Path) -> TestClient:
    app = create_app(database_path=tmp_path / "studio.sqlite")
    return TestClient(app, raise_server_exceptions=False, client=("127.0.0.1", 45555))


def test_missing_draft_returns_404_instead_of_500(tmp_path: Path) -> None:
    client = _client(tmp_path)

    response = client.get("/api/combat-designer/drafts/does-not-exist")

    assert response.status_code == 404, response.text
    body = response.json()["error"]
    assert body["code"] == "COMBAT_SKILLKIT_DRAFT_NOT_FOUND"
    assert body["stage"] == "combat_skillkit_draft"
    assert body["retryable"] is False


def test_missing_draft_returns_404_on_every_draft_route(tmp_path: Path) -> None:
    """Read, review and update must agree on the same missing-draft contract."""

    client = _client(tmp_path)
    missing = "does-not-exist"

    responses = {
        "get": client.get(f"/api/combat-designer/drafts/{missing}"),
        "review": client.post(
            f"/api/combat-designer/drafts/{missing}/review",
            json={"expected_revision": 1},
        ),
        "update": client.put(
            f"/api/combat-designer/drafts/{missing}",
            json={"expected_revision": 1, "kit": {}},
        ),
    }

    for label, response in responses.items():
        assert response.status_code == 404, f"{label}: {response.text}"
        body = response.json()["error"]
        assert body["code"] == "COMBAT_SKILLKIT_DRAFT_NOT_FOUND", label
        assert body["stage"] == "combat_skillkit_draft", label


def test_internal_error_persists_its_diagnostic_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(database_path=tmp_path / "studio.sqlite")

    @app.get("/api/__diagnostic_probe")
    def _raise_probe() -> None:  # pragma: no cover - executed through the client
        raise RuntimeError("probe failure")

    client = TestClient(app, raise_server_exceptions=False, client=("127.0.0.1", 45555))
    response = client.get("/api/__diagnostic_probe")

    assert response.status_code == 500
    reference = response.json()["error"]["details"]["diagnostic_reference"]

    log_path = tmp_path / "game-ai-agent" / "diagnostics" / "web-errors.jsonl"
    assert log_path.exists(), "diagnostic record must be persisted for later lookup"

    records = [
        json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line
    ]
    matching = [item for item in records if item.get("diagnostic_reference") == reference]
    assert matching, "the reference from the response must appear in the log"

    entry = matching[0]
    assert entry["exception_type"] == "RuntimeError"
    assert entry["route"] == "/api/__diagnostic_probe"
    assert entry["reason_code"] == "UNHANDLED_WEB_EXCEPTION"
    assert entry["occurred_at"]
    assert isinstance(entry["traceback_frames"], list) and entry["traceback_frames"]
    frame = entry["traceback_frames"][0]
    assert set(frame) == {"file", "function", "line"}
    # No credential, body or header may ever reach the diagnostic log.
    serialized = json.dumps(entry).lower()
    for forbidden in ("api_key", "authorization", "cookie", "password"):
        assert forbidden not in serialized


def test_diagnostic_log_rotates_and_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_path = tmp_path / "game-ai-agent" / "diagnostics" / "web-errors.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("x" * (1_048_576 + 1), encoding="utf-8")

    _persist_diagnostic({"diagnostic_reference": "rotate-me"})

    assert log_path.exists()
    assert log_path.with_name("web-errors.jsonl.1").exists()
    assert "rotate-me" in log_path.read_text(encoding="utf-8")


def test_diagnostic_persist_failure_does_not_propagate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_path = tmp_path / "game-ai-agent" / "diagnostics" / "web-errors.jsonl"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.mkdir()
    except OSError:  # pragma: no cover - defensive
        pytest.skip("cannot build the blocking path")

    _persist_diagnostic({"diagnostic_reference": "should-not-raise"})
