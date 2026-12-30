from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from web.app import create_app


def _client(tmp_path):
    return TestClient(create_app(database_path=tmp_path / "studio.db"))


def _generated(client: TestClient) -> dict[str, object]:
    response = client.post(
        "/api/characters/generate",
        json={
            "brief": "Design a support character.",
            "combat_role_profile": {"primary_role": "support", "secondary_roles": []},
            "request_id": "saved_character_test",
        },
    )
    assert response.status_code == 200
    return response.json()


def _save_payload(generated: dict[str, object], *, associations=None) -> dict[str, object]:
    return {
        "schema_version": "web-saved-character-save/0.1",
        "request": generated["request"],
        "draft": generated["draft"],
        "plan": generated["plan"],
        "associations": associations or [],
    }


def test_saved_character_list_is_empty_then_create_open_and_history_is_read_only(tmp_path):
    client = _client(tmp_path)
    assert client.get("/api/saved-characters").json()["characters"] == []

    generated = _generated(client)
    saved_response = client.post("/api/saved-characters", json=_save_payload(generated))
    assert saved_response.status_code == 201
    saved = saved_response.json()["saved"]
    assert saved["revision"]["kind"] == "GENERATED"
    assert saved["current_kit_assignment_id"] is None
    assert saved["history"] == []

    character_id = saved["character_id"]
    opened = client.get(f"/api/saved-characters/{character_id}")
    assert opened.status_code == 200
    assert opened.json()["current_revision_id"] == saved["current_revision_id"]
    assert opened.json()["derived"]["structural_validation"] is None
    assert client.get("/api/saved-characters").json()["total"] == 1


def test_saved_character_edit_duplicate_and_revision_conflict(tmp_path):
    client = _client(tmp_path)
    generated = _generated(client)
    saved = client.post("/api/saved-characters", json=_save_payload(generated)).json()["saved"]
    payload = _save_payload(generated)
    payload["expected_current_revision_id"] = saved["current_revision_id"]
    payload["draft"] = {**payload["draft"], "name": "Edited support character"}

    edited = client.put(f"/api/saved-characters/{saved['character_id']}", json=payload)
    assert edited.status_code == 200
    edited_saved = edited.json()["saved"]
    assert edited_saved["character_id"] == saved["character_id"]
    assert edited_saved["revision"]["kind"] == "EDITED"
    assert edited_saved["revision"]["parent_revision_id"] == saved["current_revision_id"]
    saved_summary = client.get("/api/saved-characters").json()["characters"][0]
    assert saved_summary["revision_count"] == 2

    duplicate_payload = {
        **payload,
        "expected_current_revision_id": edited_saved["current_revision_id"],
    }
    duplicate = client.put(f"/api/saved-characters/{saved['character_id']}", json=duplicate_payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["saved"]["current_revision_id"] == edited_saved["current_revision_id"]

    conflict_payload = {**duplicate_payload, "expected_current_revision_id": "stale-revision"}
    conflict = client.put(f"/api/saved-characters/{saved['character_id']}", json=conflict_payload)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "SAVED_CHARACTER_CONFLICT"


def test_saved_character_list_returns_safe_null_name_for_legacy_record(tmp_path):
    client = _client(tmp_path)
    generated = _generated(client)
    saved = client.post("/api/saved-characters", json=_save_payload(generated)).json()["saved"]
    with sqlite3.connect(tmp_path / "studio.db") as connection:
        connection.execute(
            """
            UPDATE character_revisions
            SET character_payload_json = json_remove(character_payload_json, '$.name')
            WHERE revision_id = ?
            """,
            (saved["current_revision_id"],),
        )

    response = client.get("/api/saved-characters")

    assert response.status_code == 200
    assert response.json()["characters"][0]["display_name"] is None


def test_missing_and_corrupt_saved_character_fail_closed(tmp_path):
    client = _client(tmp_path)
    assert client.get("/api/saved-characters/not-found").status_code == 404
    generated = _generated(client)
    saved = client.post("/api/saved-characters", json=_save_payload(generated)).json()["saved"]
    with sqlite3.connect(tmp_path / "studio.db") as connection:
        connection.execute(
            "UPDATE character_revisions SET character_payload_json = ? WHERE revision_id = ?",
            ('{"name":"corrupt"}', saved["current_revision_id"]),
        )
    response = client.get(f"/api/saved-characters/{saved['character_id']}")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "PERSISTED_CHARACTER_INTEGRITY_ERROR"
