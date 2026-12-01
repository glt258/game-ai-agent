"""Durable, review-first storage for Combat SkillKit V2 drafts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .errors import PersistenceRecordNotFoundError, PersistenceWriteConflictError


@dataclass(frozen=True)
class CombatSkillKitDraftRecord:
    draft_id: str
    character_id: str
    schema_version: str
    source_fingerprint: str
    payload: dict[str, Any]
    review: dict[str, Any] | None
    review_state: str
    revision: int
    created_at: str
    updated_at: str


class CombatSkillKitDraftRepository:
    """Store editable kits separately from canonical character resources."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create(
        self,
        character_id: str,
        schema_version: str,
        source_fingerprint: str,
        payload: Mapping[str, Any],
    ) -> CombatSkillKitDraftRecord:
        draft_id = f"combat-kit-{uuid4().hex}"
        now = _now()
        self._connection.execute(
            """
            INSERT INTO combat_skillkit_drafts (
                draft_id, character_id, schema_version, source_fingerprint,
                payload_json, review_payload_json, review_state, revision,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, NULL, 'REVIEW_REQUIRED', 1, ?, ?)
            """,
            (
                draft_id,
                character_id,
                schema_version,
                source_fingerprint,
                _json(payload),
                now,
                now,
            ),
        )
        return self.get(draft_id)

    def get(self, draft_id: str) -> CombatSkillKitDraftRecord:
        row = self._connection.execute(
            """
            SELECT draft_id, character_id, schema_version, source_fingerprint,
                   payload_json, review_payload_json, review_state, revision,
                   created_at, updated_at
            FROM combat_skillkit_drafts WHERE draft_id = ?
            """,
            (draft_id,),
        ).fetchone()
        if row is None:
            raise PersistenceRecordNotFoundError("Combat SkillKit draft was not found")
        return _record(row)

    def list(self) -> tuple[CombatSkillKitDraftRecord, ...]:
        rows = self._connection.execute(
            "SELECT draft_id FROM combat_skillkit_drafts ORDER BY updated_at DESC, revision DESC, draft_id"
        ).fetchall()
        return tuple(self.get(row[0]) for row in rows)

    def list_for_character(self, character_id: str) -> tuple[CombatSkillKitDraftRecord, ...]:
        """Return all draft schemas for one stable character ID in recency order."""

        if not isinstance(character_id, str) or not character_id:
            raise ValueError("character_id must be a non-empty string")
        rows = self._connection.execute(
            """
            SELECT draft_id
            FROM combat_skillkit_drafts
            WHERE character_id = ?
            ORDER BY updated_at DESC, revision DESC, draft_id
            """,
            (character_id,),
        ).fetchall()
        return tuple(self.get(row[0]) for row in rows)

    def update(
        self,
        draft_id: str,
        expected_revision: int,
        *,
        payload: Mapping[str, Any],
        source_fingerprint: str,
    ) -> CombatSkillKitDraftRecord:
        current = self.get(draft_id)
        if current.revision != expected_revision:
            raise PersistenceWriteConflictError(
                f"Combat SkillKit draft revision changed (expected={expected_revision}, current={current.revision})"
            )
        cursor = self._connection.execute(
            """
            UPDATE combat_skillkit_drafts
            SET payload_json = ?, source_fingerprint = ?, review_payload_json = NULL,
                review_state = 'REVIEW_REQUIRED', revision = revision + 1, updated_at = ?
            WHERE draft_id = ? AND revision = ?
            """,
            (_json(payload), source_fingerprint, _now(), draft_id, expected_revision),
        )
        if cursor.rowcount != 1:
            raise PersistenceWriteConflictError("Combat SkillKit draft changed during update")
        return self.get(draft_id)

    def save_review(
        self,
        draft_id: str,
        expected_revision: int,
        *,
        payload: Mapping[str, Any],
        review: Mapping[str, Any],
        review_state: str,
    ) -> CombatSkillKitDraftRecord:
        if review_state not in {"REVIEW_REQUIRED", "VALIDATED", "REJECTED"}:
            raise ValueError("unsupported Combat SkillKit review state")
        self.get(draft_id)
        cursor = self._connection.execute(
            """
            UPDATE combat_skillkit_drafts
            SET payload_json = ?, review_payload_json = ?, review_state = ?, revision = revision + 1,
                updated_at = ?
            WHERE draft_id = ? AND revision = ?
            """,
            (_json(payload), _json(review), review_state, _now(), draft_id, expected_revision),
        )
        if cursor.rowcount != 1:
            raise PersistenceWriteConflictError("Combat SkillKit draft changed during review")
        return self.get(draft_id)

    def delete(self, draft_id: str, expected_revision: int) -> None:
        """Delete exactly one selected draft revision without touching run history."""

        cursor = self._connection.execute(
            "DELETE FROM combat_skillkit_drafts WHERE draft_id = ? AND revision = ?",
            (draft_id, expected_revision),
        )
        if cursor.rowcount != 1:
            if self._exists(draft_id):
                raise PersistenceWriteConflictError(
                    "Combat SkillKit draft changed during delete"
                )
            raise PersistenceRecordNotFoundError("Combat SkillKit draft was not found")

    def _exists(self, draft_id: str) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM combat_skillkit_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        return row is not None


def _json(value: Mapping[str, Any]) -> str:
    return json.dumps(dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _record(row: sqlite3.Row) -> CombatSkillKitDraftRecord:
    try:
        payload = json.loads(row["payload_json"])
        review = json.loads(row["review_payload_json"]) if row["review_payload_json"] else None
    except (TypeError, json.JSONDecodeError) as error:
        raise ValueError("stored Combat SkillKit draft JSON is invalid") from error
    if not isinstance(payload, dict) or (review is not None and not isinstance(review, dict)):
        raise ValueError("stored Combat SkillKit draft payload is invalid")
    return CombatSkillKitDraftRecord(
        draft_id=row["draft_id"],
        character_id=row["character_id"],
        schema_version=row["schema_version"],
        source_fingerprint=row["source_fingerprint"],
        payload=payload,
        review=review,
        review_state=row["review_state"],
        revision=int(row["revision"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

