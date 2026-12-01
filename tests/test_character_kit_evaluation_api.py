from fastapi.testclient import TestClient

from web.app import create_app


def test_legacy_artifact_role_coverage_api_is_retired() -> None:
    client = TestClient(create_app())
    response = client.post("/api/characters/character-kit/evaluate", json={})

    assert response.status_code == 404
