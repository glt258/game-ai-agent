"""Append-only story snapshots in a Studio SQLite unit of work."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

from .errors import PersistenceRecordNotFoundError, PersistenceWriteConflictError


class StoryDraftRevisionConflict(PersistenceWriteConflictError):
    """An editor saved from an older or unknown revision."""

    def __init__(self, current_revision: int) -> None:
        self.current_revision = current_revision
        super().__init__("Story draft revision changed")


class StoryDraftRepository:
    """Keep history and current state in one table. The highest revision is current."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def _has_table(self) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'story_draft_versions'"
        ).fetchone()
        return row is not None

    def list_drafts(self) -> list[dict[str, object]]:
        """List current titles without loading full scripts or installing a table on read."""
        if not self._has_table():
            return []
        rows = self._connection.execute(
            """
            SELECT draft_id AS id, title, revision, updated_at
            FROM story_draft_versions
            JOIN (
                SELECT draft_id, MAX(revision) AS revision
                FROM story_draft_versions GROUP BY draft_id
            ) USING (draft_id, revision)
            ORDER BY updated_at DESC, draft_id
            """
        )
        return [dict(row) for row in rows]

    def versions(self, draft_id: str) -> list[dict[str, object]]:
        """Return newest first, preserving the title at each save."""
        if self._has_table():
            rows = self._connection.execute(
                """
                SELECT draft_id AS id, title, revision, updated_at
                FROM story_draft_versions WHERE draft_id = ? ORDER BY revision DESC
                """,
                (draft_id,),
            ).fetchall()
            if rows:
                return [dict(row) for row in rows]
        raise PersistenceRecordNotFoundError("Story draft not found")

    def get(self, draft_id: str, revision: int | None = None) -> dict[str, object]:
        """Return the requested snapshot or, by default, the latest one."""
        if self._has_table():
            row = self._connection.execute(
                """
                SELECT draft_id AS id, title, revision, updated_at, payload_json
                FROM story_draft_versions WHERE draft_id = ? AND (? IS NULL OR revision = ?)
                ORDER BY revision DESC LIMIT 1
                """,
                (draft_id, revision, revision),
            ).fetchone()
            if row is not None:
                return dict(row)
        raise PersistenceRecordNotFoundError("Story draft or revision not found")

    def create(self, title: str, payload_json: str) -> dict[str, object]:
        """Install the optional table only as part of the first watermarked insert."""
        if not self._connection.in_transaction:
            raise RuntimeError("Story drafts require a Studio transaction.")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS story_draft_versions (
                draft_id TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK (revision > 0),
                title TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (draft_id, revision)
            )
            """
        )
        return self._insert(f"story-draft-{uuid4().hex}", 1, title, payload_json)

    def save(
        self, draft_id: str, expected_revision: int, title: str, payload_json: str
    ) -> dict[str, object]:
        """Check and append under the same BEGIN IMMEDIATE writer reservation."""
        if not self._has_table():
            raise PersistenceRecordNotFoundError("Story draft not found")
        current = self._connection.execute(
            "SELECT MAX(revision) FROM story_draft_versions WHERE draft_id = ?", (draft_id,)
        ).fetchone()[0]
        if current is None:
            raise PersistenceRecordNotFoundError("Story draft not found")
        if current != expected_revision:
            raise StoryDraftRevisionConflict(current)
        return self._insert(draft_id, current + 1, title, payload_json)

    def _insert(
        self, draft_id: str, revision: int, title: str, payload_json: str
    ) -> dict[str, object]:
        self._connection.execute(
            """
            INSERT INTO story_draft_versions (draft_id, revision, title, updated_at, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (draft_id, revision, title, datetime.now(timezone.utc).isoformat(), payload_json),
        )
        return self.get(draft_id, revision)
