"""Check the public Canon fields consumed by the Studio relationship graph."""

from __future__ import annotations

from fastapi.testclient import TestClient

from web.app import create_app


def test_public_character_and_organization_relationship_records_remain_directed(tmp_path) -> None:
    app = create_app(database_path=tmp_path / "relationship-graph-test.sqlite3")
    with TestClient(app) as client:
        character = client.get("/api/canon/entities/char_office_001")
        organization = client.get("/api/canon/entities/faction_007")

    assert character.status_code == 200
    assert organization.status_code == 200
    character_body = character.json()
    connections = character_body["sections"]["character"]["profile"]["life"]["social_connections"]
    directed_person_record = next(
        connection for connection in connections
        if connection["target_character_id"] == "char_office_002"
    )
    assert directed_person_record["type"] == "所长与日常管理关系"
    assert directed_person_record["description"]
    assert "status" not in directed_person_record

    membership = next(
        relation for relation in character_body["relationships"]
        if relation["relation_type"] == "member_of"
    )
    assert membership["source_entity_id"] == "char_office_001"
    assert membership["target_entity_id"] == "faction_007"
    assert membership["direction"] == "outgoing"

    faction_relation = next(
        relation for relation in organization.json()["relationships"]
        if relation["target_entity_id"] == "faction_001"
    )
    assert faction_relation["direction"] == "outgoing"
    assert faction_relation["source_entity_id"] == "faction_007"
    assert faction_relation["status"] == "cooperative"
    assert faction_relation["description"]
