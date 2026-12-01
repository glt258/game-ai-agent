from fastapi.testclient import TestClient

from web.app import create_app


def test_retired_single_skill_playground_has_no_public_route() -> None:
    client = TestClient(create_app())

    assert client.get("/api/skills/playground/meta").status_code == 404
    assert client.post(
        "/api/skills/playground/run",
        json={"family": "support", "mode": "active", "brief": "retired", "constraints": []},
    ).status_code == 404
    assert not any(path.startswith("/api/skills/") for path in client.get("/openapi.json").json()["paths"])
