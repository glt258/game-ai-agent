from fastapi.testclient import TestClient

from web.app import create_app


def test_retired_character_single_skill_routes_are_not_exposed() -> None:
    client = TestClient(create_app())

    for path, method in (
        ("/api/characters/skill-context", "post"),
        ("/api/characters/skill-design", "post"),
        ("/api/characters/skill-design/jobs", "post"),
        ("/api/characters/skill-meta", "get"),
        ("/api/characters/skill-kit/validate", "post"),
        ("/api/characters/character-kit/evaluate", "post"),
        ("/api/skills/playground/meta", "get"),
        ("/api/skills/playground/run", "post"),
        ("/api/skills/playground/jobs", "post"),
        ("/api/skills/playground/jobs/not-a-real-job", "get"),
    ):
        response = client.post(path, json={}) if method == "post" else client.get(path)
        assert response.status_code == 404

    paths = client.get("/openapi.json").json()["paths"]
    assert not any(
        "/skill-" in path
        or path.startswith("/api/skills/playground/")
        or "character-kit/evaluate" in path
        for path in paths
    )
