from __future__ import annotations

from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from character_intelligence.character_draft import CharacterDraft
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.art_assets import MAX_ART_ASSET_BYTES, inspect_art_asset_image


def _image_bytes(image_format: str, *, color=(20, 110, 190, 190)) -> bytes:
    buffer = BytesIO()
    mode = "RGBA" if image_format == "PNG" else "RGB"
    Image.new(mode, (24, 36), color[:4] if mode == "RGBA" else color[:3]).save(
        buffer, format=image_format
    )
    return buffer.getvalue()


def _new_asset(
    client: TestClient,
    *,
    character_id: str,
    character_kind: str = "canon",
    asset_type: str = "formal_illustration",
    content: bytes | None = None,
    filename: str = "portrait.png",
):
    return client.post(
        "/api/art-assets",
        data={
            "character_id": character_id,
            "character_kind": character_kind,
            "asset_type": asset_type,
        },
        files={"file": (filename, content or _image_bytes("PNG"), "image/png")},
    )


def test_art_asset_versions_preserve_images_and_switch_current_portrait(tmp_path: Path) -> None:
    app = create_app(database_path=tmp_path / "studio.db")
    with TestClient(app) as client:
        role = client.get("/api/canon/entities?type=character").json()["entities"][0]
        original = _image_bytes("PNG")
        created = _new_asset(client, character_id=role["entity_id"], content=original)

        assert created.status_code == 201
        first = created.json()["assets"][0]
        assert first["asset_name"] == f"{role['name']} · 正式立绘"
        assert len(first["versions"]) == 1
        version_one = first["versions"][0]
        assert version_one["status"] == "pending"
        assert version_one["prompt"] is None
        assert version_one["author_or_model"] is None
        assert version_one["byte_size"] == len(original)
        image_response = client.get(version_one["image_url"])
        assert image_response.status_code == 200
        assert image_response.content == original
        assert image_response.headers["content-type"] == "image/png"
        assert image_response.headers["cache-control"] == "private, no-store"

        adopted_one = client.post(
            f"/api/art-assets/versions/{version_one['version_id']}/review",
            json={"status": "adopted", "set_as_main": True},
        )
        assert adopted_one.status_code == 200
        assert adopted_one.json()["assets"][0]["versions"][0]["is_current_portrait"] is True

        second_bytes = _image_bytes("PNG", color=(200, 60, 70, 255))
        second_upload = client.post(
            f"/api/art-assets/{first['asset_id']}/versions",
            files={"file": ("portrait-v2.png", second_bytes, "image/png")},
            data={"design_notes": "调整服装配色"},
        )
        assert second_upload.status_code == 201
        versions = second_upload.json()["assets"][0]["versions"]
        assert [item["version_number"] for item in versions] == [2, 1]
        assert versions[1]["is_current_portrait"] is True
        version_two = versions[0]
        assert version_two["status"] == "pending"
        assert version_two["design_notes"] == "调整服装配色"
        assert client.get(version_one["image_url"]).content == original
        assert client.get(version_two["image_url"]).content == second_bytes

        adopted_two = client.post(
            f"/api/art-assets/versions/{version_two['version_id']}/review",
            json={"status": "adopted", "set_as_main": True, "review_notes": "保留脸部设计"},
        )
        assert adopted_two.status_code == 200
        versions = adopted_two.json()["assets"][0]["versions"]
        assert versions[0]["is_current_portrait"] is True
        assert versions[1]["is_current_portrait"] is False
        assert versions[0]["review_notes"] == "保留脸部设计"

        restored_one = client.post(
            f"/api/art-assets/versions/{version_one['version_id']}/review",
            json={"status": "adopted", "set_as_main": True},
        )
        assert restored_one.status_code == 200
        versions = restored_one.json()["assets"][0]["versions"]
        assert versions[1]["is_current_portrait"] is True
        assert versions[0]["is_current_portrait"] is False

        edited_notes = client.patch(
            f"/api/art-assets/versions/{version_one['version_id']}/notes",
            json={"design_notes": "初版角色设计", "review_notes": "保留脸部设计"},
        )
        assert edited_notes.status_code == 200
        assert edited_notes.json()["assets"][0]["versions"][1]["design_notes"] == "初版角色设计"

        archived = client.post(
            f"/api/art-assets/versions/{version_one['version_id']}/review",
            json={"status": "archived"},
        )
        assert archived.status_code == 200
        assert not any(
            version["is_current_portrait"]
            for asset in archived.json()["assets"]
            for version in asset["versions"]
        )

        deleted = client.delete(f"/api/art-assets/versions/{version_two['version_id']}")
        assert deleted.status_code == 204
        assert client.get(version_two["image_url"]).status_code == 404
        roles = client.get("/api/art-assets/characters").json()["characters"]
        selected_role = next(item for item in roles if item["character_id"] == role["entity_id"])
        assert selected_role["current_portrait_version_id"] is None


def test_art_asset_types_remain_independent_and_invalid_uploads_create_no_record(tmp_path: Path) -> None:
    app = create_app(database_path=tmp_path / "studio.db")
    with TestClient(app) as client:
        role = client.get("/api/canon/entities?type=character").json()["entities"][0]
        first = _new_asset(client, character_id=role["entity_id"])
        assert first.status_code == 201
        first_asset_id = first.json()["assets"][0]["asset_id"]

        avatar = _new_asset(
            client,
            character_id=role["entity_id"],
            asset_type="avatar",
            filename="avatar.png",
        )
        assert avatar.status_code == 201
        assets = avatar.json()["assets"]
        assert len(assets) == 2
        assert len({asset["asset_id"] for asset in assets}) == 2
        assert first_asset_id in {asset["asset_id"] for asset in assets}

        invalid = _new_asset(
            client,
            character_id=role["entity_id"],
            content=b"not an image",
        )
        assert invalid.status_code == 422
        listed = client.get(
            f"/api/art-assets?character_id={role['entity_id']}&character_kind=canon"
        ).json()
        assert len(listed["assets"]) == 2

def test_draft_art_asset_uses_saved_character_id_without_promoting_to_canon(tmp_path: Path) -> None:
    database_path = tmp_path / "studio.db"
    app = create_app(database_path=database_path)
    with PersistenceUnitOfWork(database_path, transaction_mode="IMMEDIATE") as unit:
        saved = unit.characters.create(
            CharacterDraft(draft_id="draft_art_assets", status="draft", name="测试角色草稿")
        )

    with TestClient(app) as client:
        before = client.get("/api/canon/entities?type=character").json()["entities"]
        uploaded = _new_asset(
            client,
            character_id=saved.character_id,
            character_kind="draft",
            asset_type="design_draft",
        )

        assert uploaded.status_code == 201
        assert uploaded.json()["character_kind"] == "draft"
        after = client.get("/api/canon/entities?type=character").json()["entities"]
        assert [item["entity_id"] for item in after] == [item["entity_id"] for item in before]
        roles = client.get("/api/art-assets/characters").json()["characters"]
        draft_role = next(item for item in roles if item["character_id"] == saved.character_id)
        assert draft_role["character_kind"] == "draft"
        assert draft_role["display_name"] == "测试角色草稿"


def test_image_validation_accepts_supported_decoders_and_rejects_oversize() -> None:
    for image_format, extension in (("PNG", ".png"), ("JPEG", ".jpg"), ("WEBP", ".webp")):
        image = inspect_art_asset_image(_image_bytes(image_format), f"character{extension}")
        assert image.mime_type == {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[image_format]
        assert image.content == _image_bytes(image_format)

    try:
        inspect_art_asset_image(b"0" * (MAX_ART_ASSET_BYTES + 1), "oversize.png")
    except ValueError as error:
        assert "25 MiB" in str(error)
    else:
        raise AssertionError("oversized images must be rejected before decoding")

    try:
        inspect_art_asset_image(_image_bytes("PNG"), "portrait.jpg")
    except ValueError as error:
        assert "扩展名" in str(error)
    else:
        raise AssertionError("mismatched file extensions must be rejected")


def test_art_asset_upload_advances_existing_active_database_watermark(
    tmp_path: Path, monkeypatch
) -> None:
    from persistence.sqlite_safety import create_database_watermark, verify_database_watermark

    database_path = tmp_path / "studio.db"
    with PersistenceUnitOfWork(database_path):
        pass
    watermark_path = tmp_path / "active-watermark.json"
    create_database_watermark(
        database_path,
        watermark_path,
        purpose="ACTIVE",
        production_eligible=True,
    )
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark_path))
    app = create_app(database_path=database_path)

    with TestClient(app) as client:
        role = client.get("/api/canon/entities?type=character").json()["entities"][0]
        uploaded = _new_asset(client, character_id=role["entity_id"])
        assert uploaded.status_code == 201

    watermark = verify_database_watermark(database_path, watermark_path)
    assert watermark["production_eligible"] is True
    assert "art_asset_versions" in watermark["table_row_counts"]
    assert watermark["table_row_counts"]["art_asset_versions"] == 1
