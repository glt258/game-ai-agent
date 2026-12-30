"""Local Studio story drafts use isolated SQLite files and synthetic prose."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

import persistence.sqlite_store as sqlite_store
from persistence.sqlite_safety import (
    SQLiteSafetyError,
    create_database_watermark,
    inspect_database,
    verify_database_watermark,
)
from persistence.sqlite_store import PersistenceUnitOfWork
from web.app import create_app

URL = "/api/story-drafts"
SCENE = {"id": "platform", "title": "", "objective": "", "script": ""}
DRAFT = {
    "title": "末班车",
    "brief": "",
    "reference_ids": ["unresolved-reference"],
    "scenes": [SCENE],
}


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)
    monkeypatch.delenv("GAME_AI_AGENT_DB_WATERMARK_PATH", raising=False)
    return tmp_path / "story-studio.db"


@pytest.fixture
def client(database: Path) -> Iterator[TestClient]:
    with TestClient(create_app(database_path=database)) as local_client:
        yield local_client


def test_explicit_save_and_restore_keep_history_after_restart(database: Path) -> None:
    with TestClient(create_app(database_path=database)) as client:
        before = inspect_database(database)
        assert client.get(URL).json() == {"drafts": []}
        assert client.get(f"{URL}/absent").status_code == 404
        assert client.get(f"{URL}/absent/versions").status_code == 404
        missing = client.put(f"{URL}/absent", json={"draft": DRAFT, "expected_revision": 1})
        assert missing.status_code == 404
        assert inspect_database(database).logical_sha256 == before.logical_sha256

        created = client.post(URL, json={"draft": DRAFT})
        assert created.status_code == 201
        first = created.json()
        assert first["revision"] == 1 and first["draft"] == DRAFT
        path = f"{URL}/{first['id']}"
        changed = {
            **DRAFT,
            "title": "改道",
            "scenes": [
                {**SCENE, "id": "lobby", "script": "  站牌暗了。\n\n铃响。  "},
                SCENE,
            ],
        }
        updated = client.put(path, json={"draft": changed, "expected_revision": 1})
        assert updated.status_code == 200
        second = updated.json()
        assert second["revision"] == 2 and second["draft"] == changed

    with TestClient(create_app(database_path=database)) as restarted:
        assert restarted.get(path).json() == second
        assert restarted.get(f"{path}/versions/1").json() == first
        assert restarted.get(f"{path}/versions/3").status_code == 404
        restored = restarted.put(path, json={"draft": first["draft"], "expected_revision": 2})
        assert restored.status_code == 200
        third = restored.json()
        assert third["revision"] == 3 and third["draft"] == DRAFT
        assert restarted.get(f"{path}/versions/2").json() == second
        summaries = [
            {key: value for key, value in record.items() if key != "draft"}
            for record in [third, second, first]
        ]
        assert restarted.get(f"{path}/versions").json() == {"versions": summaries}
        assert restarted.get(URL).json() == {"drafts": [summaries[0]]}


def test_first_save_and_concurrent_writers_preserve_database_watermark(
    client: TestClient, database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    watermark = database.parent / "watermark.json"
    original = create_database_watermark(database, watermark, purpose="ISOLATED_TEST")
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark))
    assert client.get(URL).json() == {"drafts": []}
    assert verify_database_watermark(database, watermark) == original
    first = client.post(URL, json={"draft": DRAFT})
    assert first.status_code == 201
    path = f"{URL}/{first.json()['id']}"

    # Two tabs opened revision 1. Only one may append revision 2.
    ready = Barrier(2, timeout=10)

    def save(title: str):
        ready.wait()
        return client.put(path, json={"draft": {**DRAFT, "title": title}, "expected_revision": 1})

    with ThreadPoolExecutor(max_workers=2) as writers:
        results = list(writers.map(save, ["南行", "北行"]))
    assert sorted(response.status_code for response in results) == [200, 409]
    success, conflict = sorted(results, key=lambda response: response.status_code)
    assert conflict.json()["error"]["code"] == "STORY_DRAFT_REVISION_CONFLICT"
    assert conflict.json()["error"]["details"]["current_revision"] == 2
    assert client.get(path).json() == success.json()
    assert client.get(f"{path}/versions/1").json() == first.json()
    current = verify_database_watermark(database, watermark)
    assert current["generation"] == 2
    assert current["schema_version"] == original["schema_version"]
    assert current["revision_watermarks"]["story_draft_versions.revision"] == 2
    assert current["table_row_counts"] == {
        **original["table_row_counts"],
        "story_draft_versions": 2,
    }


def test_failed_watermark_after_commit_does_not_invite_retry(
    client: TestClient, database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    watermark = database.parent / "watermark.json"
    create_database_watermark(database, watermark, purpose="ISOLATED_TEST")
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark))

    def fail_write(*_args, **_kwargs):
        raise SQLiteSafetyError("synthetic write failure")

    monkeypatch.setattr(sqlite_store, "write_database_watermark_after_commit", fail_write)
    response = client.post(URL, json={"draft": DRAFT})
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "PERSISTENCE_COMMITTED_RECOVERY_PENDING"
    assert error["retryable"] is False
    assert error["details"]["commit_status"] == "committed"
    assert inspect_database(database).table_row_counts["story_draft_versions"] == 1


def test_invalid_story_and_revision_never_write_or_echo_script(client: TestClient) -> None:
    marker = "这段草稿只能在编辑器中出现"
    large_scenes = [{**SCENE, "id": str(i), "script": "文" * 50_000} for i in range(10)]
    invalid_patches: list[dict[str, object]] = [
        {"title": "  "},
        {"title": "字" * 161},
        {"scenes": []},
        {"scenes": [{**SCENE, "id": " "}]},
        {"scenes": [SCENE, SCENE]},
        {"scenes": [{**SCENE, "id": str(i)} for i in range(101)]},
        {"scenes": [{**SCENE, "script": marker * 10_000}]},
        {"scenes": large_scenes},
        {"reference_ids": [""]},
        {"reference_ids": [str(i) for i in range(61)]},
        {"canon_status": "approved"},
    ]
    for patch in invalid_patches:
        invalid = client.post(URL, json={"draft": {**DRAFT, "brief": marker, **patch}})
        assert invalid.status_code == 422
        assert marker not in invalid.text
    assert client.get(URL).json() == {"drafts": []}
    record = client.post(URL, json={"draft": DRAFT}).json()
    path = f"{URL}/{record['id']}"
    for invalid_revision in [True, "1", 0, None]:
        response = client.put(path, json={"draft": DRAFT, "expected_revision": invalid_revision})
        assert response.status_code == 422
    assert client.get(path).json() == record


def test_every_operation_requires_local_studio_access(client: TestClient) -> None:
    path = f"{URL}/unavailable"
    with TestClient(client.app, client=("192.0.2.10", 50000)) as remote:
        assert remote.get(URL).status_code == 403
    assert client.get(URL, headers={"host": "example.org"}).status_code == 403
    headers = {"origin": "https://example.org"}
    for target in [URL, path, f"{path}/versions", f"{path}/versions/1"]:
        assert client.get(target, headers=headers).status_code == 403
    assert client.post(URL, headers=headers, json={"draft": DRAFT}).status_code == 403
    update = {"draft": DRAFT, "expected_revision": 1}
    assert client.put(path, headers=headers, json=update).status_code == 403
    assert client.get(URL).json() == {"drafts": []}


def test_unreadable_snapshot_never_exposes_private_content(
    client: TestClient, database: Path, caplog: pytest.LogCaptureFixture
) -> None:
    record = client.post(URL, json={"draft": DRAFT}).json()
    with PersistenceUnitOfWork(database) as unit:
        unit.connection.execute(
            "UPDATE story_draft_versions SET payload_json = ? WHERE draft_id = ?",
            ("private synthetic script", record["id"]),
        )
    response = client.get(f"{URL}/{record['id']}")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "STORY_DRAFT_STORAGE_ERROR"
    assert "private synthetic script" not in response.text
    assert str(database) not in response.text
    assert "story_draft_storage_error" in caplog.text
    assert "private synthetic script" not in caplog.text
