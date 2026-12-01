"""SQLite repository for versioned, local-only character art assets."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


class ArtAssetNotFoundError(LookupError):
    """Raised when an art asset series or version is not present."""


class ArtAssetSchemaError(RuntimeError):
    """Raised when the optional art asset extension schema is unsupported."""


class ArtAssetRepository:
    """Persist immutable image bytes and review metadata in the Studio SQLite file.

    The art asset tables are an additive extension. They are created only inside
    the first upload transaction so the existing Studio schema version and its
    startup migration boundary remain unchanged.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create_series(
        self,
        *,
        character_kind: str,
        character_id: str,
        asset_type: str,
        asset_name: str,
        source: str | None,
        author_or_model: str | None,
        prompt: str | None,
        design_notes: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        width: int,
        height: int,
        content_sha256: str,
        image_bytes: bytes,
    ) -> str:
        self._create_schema()
        asset_id = uuid4().hex
        version_id = uuid4().hex
        created_at = _utc_now()
        self._connection.execute(
            """
            INSERT INTO art_asset_series (
                asset_id, character_kind, character_id, asset_type, asset_name,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset_id,
                character_kind,
                character_id,
                asset_type,
                asset_name,
                created_at,
                created_at,
            ),
        )
        self._insert_version(
            version_id=version_id,
            asset_id=asset_id,
            version_number=1,
            status="pending",
            source=source,
            author_or_model=author_or_model,
            prompt=prompt,
            design_notes=design_notes,
            review_notes="",
            original_filename=original_filename,
            mime_type=mime_type,
            byte_size=byte_size,
            width=width,
            height=height,
            content_sha256=content_sha256,
            image_bytes=image_bytes,
            created_at=created_at,
        )
        return asset_id

    def add_version(
        self,
        asset_id: str,
        *,
        source: str | None,
        author_or_model: str | None,
        prompt: str | None,
        design_notes: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        width: int,
        height: int,
        content_sha256: str,
        image_bytes: bytes,
    ) -> str:
        series = self._series_row(asset_id)
        if series is None:
            raise ArtAssetNotFoundError("Art asset series was not found.")
        row = self._connection.execute(
            "SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version "
            "FROM art_asset_versions WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        version_id = uuid4().hex
        created_at = _utc_now()
        self._insert_version(
            version_id=version_id,
            asset_id=asset_id,
            version_number=int(row["next_version"]),
            status="pending",
            source=source,
            author_or_model=author_or_model,
            prompt=prompt,
            design_notes=design_notes,
            review_notes="",
            original_filename=original_filename,
            mime_type=mime_type,
            byte_size=byte_size,
            width=width,
            height=height,
            content_sha256=content_sha256,
            image_bytes=image_bytes,
            created_at=created_at,
        )
        self._connection.execute(
            "UPDATE art_asset_series SET updated_at = ? WHERE asset_id = ?",
            (created_at, asset_id),
        )
        return version_id

    def get_series(self, asset_id: str) -> dict[str, Any] | None:
        row = self._series_row(asset_id)
        return dict(row) if row is not None else None

    def list_assets(self, character_kind: str, character_id: str) -> list[dict[str, Any]]:
        if not self._schema_exists():
            return []
        rows = self._connection.execute(
            """
            SELECT
                s.asset_id, s.character_kind, s.character_id, s.asset_type,
                s.asset_name, s.created_at AS asset_created_at,
                s.updated_at AS asset_updated_at,
                v.version_id, v.version_number, v.status, v.source,
                v.author_or_model, v.prompt, v.design_notes, v.review_notes,
                v.original_filename, v.mime_type, v.byte_size, v.width,
                v.height, v.content_sha256, v.created_at AS version_created_at,
                v.updated_at AS version_updated_at,
                CASE WHEN current.version_id = v.version_id THEN 1 ELSE 0 END
                    AS is_current_portrait
            FROM art_asset_series AS s
            JOIN art_asset_versions AS v ON v.asset_id = s.asset_id
            LEFT JOIN art_asset_current_portraits AS current
                ON current.character_kind = s.character_kind
                AND current.character_id = s.character_id
            WHERE s.character_kind = ? AND s.character_id = ?
            ORDER BY s.created_at DESC, s.asset_id, v.version_number DESC
            """,
            (character_kind, character_id),
        ).fetchall()
        series_by_id: dict[str, dict[str, Any]] = {}
        for row in rows:
            asset_id = str(row["asset_id"])
            series = series_by_id.get(asset_id)
            if series is None:
                series = {
                    "asset_id": asset_id,
                    "character_kind": row["character_kind"],
                    "character_id": row["character_id"],
                    "asset_type": row["asset_type"],
                    "asset_name": row["asset_name"],
                    "created_at": row["asset_created_at"],
                    "updated_at": row["asset_updated_at"],
                    "versions": [],
                }
                series_by_id[asset_id] = series
            series["versions"].append(
                {
                    "version_id": row["version_id"],
                    "version_number": row["version_number"],
                    "status": row["status"],
                    "source": row["source"],
                    "author_or_model": row["author_or_model"],
                    "prompt": row["prompt"],
                    "design_notes": row["design_notes"],
                    "review_notes": row["review_notes"],
                    "original_filename": row["original_filename"],
                    "mime_type": row["mime_type"],
                    "byte_size": row["byte_size"],
                    "width": row["width"],
                    "height": row["height"],
                    "content_sha256": row["content_sha256"],
                    "created_at": row["version_created_at"],
                    "updated_at": row["version_updated_at"],
                    "is_current_portrait": bool(row["is_current_portrait"]),
                }
            )
        return list(series_by_id.values())

    def character_activity(
        self, character_refs: list[tuple[str, str]]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        if not character_refs or not self._schema_exists():
            return {}
        predicates = " OR ".join(
            "(s.character_kind = ? AND s.character_id = ?)" for _ in character_refs
        )
        parameters = tuple(value for pair in character_refs for value in pair)
        rows = self._connection.execute(
            f"""
            SELECT
                s.character_kind, s.character_id,
                SUM(CASE WHEN v.status = 'pending' THEN 1 ELSE 0 END) AS pending_count,
                current.version_id AS current_portrait_version_id
            FROM art_asset_series AS s
            JOIN art_asset_versions AS v ON v.asset_id = s.asset_id
            LEFT JOIN art_asset_current_portraits AS current
                ON current.character_kind = s.character_kind
                AND current.character_id = s.character_id
            WHERE {predicates}
            GROUP BY s.character_kind, s.character_id, current.version_id
            """,
            parameters,
        ).fetchall()
        return {
            (str(row["character_kind"]), str(row["character_id"])): {
                "pending_count": int(row["pending_count"] or 0),
                "current_portrait_version_id": row["current_portrait_version_id"],
            }
            for row in rows
        }

    def get_version(self, version_id: str) -> dict[str, Any]:
        row = self._version_row(version_id)
        if row is None:
            raise ArtAssetNotFoundError("Art asset version was not found.")
        return dict(row)

    def get_image(self, version_id: str) -> dict[str, Any]:
        if not self._schema_exists():
            raise ArtAssetNotFoundError("Art asset version was not found.")
        row = self._connection.execute(
            """
            SELECT version_id, mime_type, content_sha256, image_bytes
            FROM art_asset_versions WHERE version_id = ?
            """,
            (version_id,),
        ).fetchone()
        if row is None:
            raise ArtAssetNotFoundError("Art asset version was not found.")
        return {
            "version_id": row["version_id"],
            "mime_type": row["mime_type"],
            "content_sha256": row["content_sha256"],
            "image_bytes": bytes(row["image_bytes"]),
        }

    def review_version(
        self,
        version_id: str,
        *,
        status: str,
        review_notes: str | None,
        set_as_main: bool,
    ) -> None:
        row = self._version_row(version_id)
        if row is None:
            raise ArtAssetNotFoundError("Art asset version was not found.")
        if set_as_main and row["asset_type"] != "formal_illustration":
            raise ValueError("Only a formal illustration can become the current main portrait.")
        updated_at = _utc_now()
        self._connection.execute(
            """
            UPDATE art_asset_versions
            SET status = ?, review_notes = COALESCE(?, review_notes), updated_at = ?
            WHERE version_id = ?
            """,
            (status, review_notes, updated_at, version_id),
        )
        if set_as_main:
            self._connection.execute(
                """
                INSERT INTO art_asset_current_portraits (
                    character_kind, character_id, version_id, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(character_kind, character_id) DO UPDATE SET
                    version_id = excluded.version_id,
                    updated_at = excluded.updated_at
                """,
                (
                    row["character_kind"],
                    row["character_id"],
                    version_id,
                    updated_at,
                ),
            )
        elif status != "adopted":
            self._connection.execute(
                """
                DELETE FROM art_asset_current_portraits
                WHERE character_kind = ? AND character_id = ? AND version_id = ?
                """,
                (row["character_kind"], row["character_id"], version_id),
            )
        self._connection.execute(
            "UPDATE art_asset_series SET updated_at = ? WHERE asset_id = ?",
            (updated_at, row["asset_id"]),
        )

    def update_notes(
        self,
        version_id: str,
        *,
        design_notes: str,
        review_notes: str,
    ) -> None:
        row = self._version_row(version_id)
        if row is None:
            raise ArtAssetNotFoundError("Art asset version was not found.")
        updated_at = _utc_now()
        self._connection.execute(
            """
            UPDATE art_asset_versions
            SET design_notes = ?, review_notes = ?, updated_at = ?
            WHERE version_id = ?
            """,
            (design_notes, review_notes, updated_at, version_id),
        )
        self._connection.execute(
            "UPDATE art_asset_series SET updated_at = ? WHERE asset_id = ?",
            (updated_at, row["asset_id"]),
        )

    def delete_version(self, version_id: str) -> None:
        row = self._version_row(version_id)
        if row is None:
            raise ArtAssetNotFoundError("Art asset version was not found.")
        self._connection.execute(
            "DELETE FROM art_asset_versions WHERE version_id = ?", (version_id,)
        )
        remaining = self._connection.execute(
            "SELECT 1 FROM art_asset_versions WHERE asset_id = ? LIMIT 1",
            (row["asset_id"],),
        ).fetchone()
        if remaining is None:
            self._connection.execute(
                "DELETE FROM art_asset_series WHERE asset_id = ?", (row["asset_id"],)
            )

    def _insert_version(
        self,
        *,
        version_id: str,
        asset_id: str,
        version_number: int,
        status: str,
        source: str | None,
        author_or_model: str | None,
        prompt: str | None,
        design_notes: str,
        review_notes: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        width: int,
        height: int,
        content_sha256: str,
        image_bytes: bytes,
        created_at: str,
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO art_asset_versions (
                version_id, asset_id, version_number, status, source,
                author_or_model, prompt, design_notes, review_notes,
                original_filename, mime_type, byte_size, width, height,
                content_sha256, image_bytes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                asset_id,
                version_number,
                status,
                source,
                author_or_model,
                prompt,
                design_notes,
                review_notes,
                original_filename,
                mime_type,
                byte_size,
                width,
                height,
                content_sha256,
                sqlite3.Binary(image_bytes),
                created_at,
                created_at,
            ),
        )

    def _version_row(self, version_id: str) -> sqlite3.Row | None:
        if not self._schema_exists():
            return None
        return self._connection.execute(
            """
            SELECT
                v.version_id, v.asset_id, v.version_number, v.status,
                v.source, v.author_or_model, v.prompt, v.design_notes,
                v.review_notes, v.original_filename, v.mime_type, v.byte_size,
                v.width, v.height, v.content_sha256, v.created_at, v.updated_at,
                s.character_kind, s.character_id, s.asset_type, s.asset_name
            FROM art_asset_versions AS v
            JOIN art_asset_series AS s ON s.asset_id = v.asset_id
            WHERE v.version_id = ?
            """,
            (version_id,),
        ).fetchone()

    def _series_row(self, asset_id: str) -> sqlite3.Row | None:
        if not self._schema_exists():
            return None
        return self._connection.execute(
            "SELECT * FROM art_asset_series WHERE asset_id = ?", (asset_id,)
        ).fetchone()

    def _schema_exists(self) -> bool:
        return self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'art_asset_meta'"
        ).fetchone() is not None

    def _create_schema(self) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("Art asset schema must be created inside a Studio transaction.")
        statements = (
            """
            CREATE TABLE IF NOT EXISTS art_asset_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS art_asset_series (
                asset_id TEXT PRIMARY KEY,
                character_kind TEXT NOT NULL CHECK (character_kind IN ('canon', 'draft')),
                character_id TEXT NOT NULL,
                asset_type TEXT NOT NULL,
                asset_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS art_asset_series_by_character
                ON art_asset_series (character_kind, character_id, created_at)
            """,
            """
            CREATE TABLE IF NOT EXISTS art_asset_versions (
                version_id TEXT PRIMARY KEY,
                asset_id TEXT NOT NULL REFERENCES art_asset_series(asset_id) ON DELETE CASCADE,
                version_number INTEGER NOT NULL CHECK (version_number > 0),
                status TEXT NOT NULL CHECK (status IN (
                    'pending', 'needs_revision', 'adopted', 'deprecated', 'archived'
                )),
                source TEXT,
                author_or_model TEXT,
                prompt TEXT,
                design_notes TEXT NOT NULL,
                review_notes TEXT NOT NULL,
                original_filename TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                byte_size INTEGER NOT NULL CHECK (byte_size > 0),
                width INTEGER NOT NULL CHECK (width > 0),
                height INTEGER NOT NULL CHECK (height > 0),
                content_sha256 TEXT NOT NULL,
                image_bytes BLOB NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (asset_id, version_number)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS art_asset_versions_by_status
                ON art_asset_versions (status, asset_id, version_number)
            """,
            """
            CREATE TABLE IF NOT EXISTS art_asset_current_portraits (
                character_kind TEXT NOT NULL CHECK (character_kind IN ('canon', 'draft')),
                character_id TEXT NOT NULL,
                version_id TEXT REFERENCES art_asset_versions(version_id) ON DELETE SET NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (character_kind, character_id)
            )
            """,
        )
        for statement in statements:
            self._connection.execute(statement)
        self._connection.execute(
            "INSERT OR IGNORE INTO art_asset_meta (key, value) VALUES ('schema_version', '1')"
        )
        version = self._connection.execute(
            "SELECT value FROM art_asset_meta WHERE key = 'schema_version'"
        ).fetchone()
        if version is None or version["value"] != "1":
            raise ArtAssetSchemaError("The local art asset schema version is unsupported.")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = ["ArtAssetNotFoundError", "ArtAssetRepository", "ArtAssetSchemaError"]
