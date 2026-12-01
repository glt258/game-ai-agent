"""Durable stage state for review-first Combat SkillKit V2 generation."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .errors import PersistenceRecordNotFoundError, PersistenceWriteConflictError

_JSON_COLUMNS = {
    "stage_status": "stage_status_json",
    "base_kit": "base_kit_json",
    "core_proposal": "core_proposal_json",
    "skill_proposal": "skill_proposal_json",
    "numeric_proposal": "numeric_proposal_json",
    "final_kit": "final_kit_json",
    "error": "error_json",
    "audits": "audit_json",
}
_UPDATABLE_COLUMNS = {
    "status": "status",
    "current_stage": "current_stage",
    "cancel_requested": "cancel_requested",
    "resume_count": "resume_count",
    **_JSON_COLUMNS,
}


@dataclass(frozen=True)
class CombatSkillKitGenerationRun:
    """A local generation run and its last safely persisted stage results."""

    run_id: str
    character_id: str
    source_fingerprint: str
    brief: str
    character_context: dict[str, Any]
    provider: str
    model: str
    scope: list[str]
    base_kit: dict[str, Any]
    pipeline_version: int
    status: str
    current_stage: str
    stage_status: dict[str, str]
    core_proposal: dict[str, Any] | None
    skill_proposal: dict[str, Any] | None
    numeric_proposal: dict[str, Any] | None
    final_kit: dict[str, Any] | None
    error: dict[str, Any] | None
    audits: list[dict[str, Any]]
    cancel_requested: bool
    resume_count: int
    revision: int
    created_at: str
    updated_at: str


class CombatSkillKitGenerationRunRepository:
    """Persist bounded generation stages without storing prompts or credentials."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create(
        self,
        run_id: str,
        *,
        character_id: str,
        source_fingerprint: str,
        brief: str,
        character_context: Mapping[str, Any],
        provider: str,
        model: str,
        scope: list[str],
        base_kit: Mapping[str, Any],
        pipeline_version: int = 2,
    ) -> CombatSkillKitGenerationRun:
        now = _now()
        self._connection.execute(
            """
            INSERT INTO combat_skillkit_generation_runs (
                run_id, character_id, source_fingerprint, brief,
                character_context_json, provider, model,
                scope_json, base_kit_json, pipeline_version, status, current_stage,
                stage_status_json, audit_json, cancel_requested, resume_count,
                revision, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', 'core_concept', ?, '[]', 0, 0, 1, ?, ?)
            """,
            (
                run_id,
                character_id,
                source_fingerprint,
                brief,
                _json(character_context),
                provider,
                model,
                _json(scope),
                _json(base_kit),
                pipeline_version,
                _json(
                    {
                        "core_concept": "QUEUED",
                        "skill_mechanics": "NOT_STARTED",
                        "numeric_constellations": "NOT_STARTED",
                        "compile": "NOT_STARTED",
                        "mechanism_validation": "NOT_STARTED",
                        "human_review": "NOT_STARTED",
                    }
                ),
                now,
                now,
            ),
        )
        return self.get(run_id)

    def get(self, run_id: str) -> CombatSkillKitGenerationRun:
        row = self._connection.execute(
            """
            SELECT run_id, character_id, source_fingerprint, brief,
                   character_context_json, provider, model,
                   scope_json, base_kit_json, pipeline_version, status, current_stage,
                   stage_status_json, core_proposal_json, skill_proposal_json, numeric_proposal_json,
                   final_kit_json, error_json, audit_json, cancel_requested,
                   resume_count, revision, created_at, updated_at
            FROM combat_skillkit_generation_runs WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            raise PersistenceRecordNotFoundError(
                "Combat SkillKit generation run was not found"
            )
        return _record(row)

    def latest_for_character(
        self, character_id: str
    ) -> CombatSkillKitGenerationRun | None:
        row = self._connection.execute(
            """
            SELECT run_id
            FROM combat_skillkit_generation_runs
            WHERE character_id = ?
            ORDER BY created_at DESC, run_id DESC
            LIMIT 1
            """,
            (character_id,),
        ).fetchone()
        return self.get(row[0]) if row is not None else None

    def list_for_character(self, character_id: str) -> list[CombatSkillKitGenerationRun]:
        """Read Run history in stable newest-first order for candidate discovery."""
        rows = self._connection.execute(
            "SELECT run_id FROM combat_skillkit_generation_runs "
            "WHERE character_id = ? ORDER BY created_at DESC, run_id DESC",
            (character_id,),
        ).fetchall()
        return [self.get(row[0]) for row in rows]

    def update(
        self,
        run_id: str,
        *,
        expected_revision: int | None = None,
        expected_cancel_requested: bool | None = None,
        **changes: Any,
    ) -> CombatSkillKitGenerationRun:
        if not changes or set(changes) - set(_UPDATABLE_COLUMNS):
            raise ValueError("generation run update contains unsupported fields")
        assignments: list[str] = []
        values: list[Any] = []
        for field_name, value in changes.items():
            column = _UPDATABLE_COLUMNS[field_name]
            if field_name in _JSON_COLUMNS:
                value = _json(value) if value is not None else None
            elif field_name == "cancel_requested":
                value = 1 if value else 0
            elif field_name == "resume_count":
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1:
                    raise ValueError("resume_count must be 0 or 1")
            assignments.append(f"{column} = ?")
            values.append(value)
        assignments.extend(("revision = revision + 1", "updated_at = ?"))
        values.append(_now())
        values.append(run_id)
        where = "run_id = ?"
        if expected_revision is not None:
            where += " AND revision = ?"
            values.append(expected_revision)
        if expected_cancel_requested is not None:
            where += " AND cancel_requested = ?"
            values.append(1 if expected_cancel_requested else 0)
        cursor = self._connection.execute(
            f"UPDATE combat_skillkit_generation_runs SET {', '.join(assignments)} WHERE {where}",
            values,
        )
        if cursor.rowcount != 1:
            if self._exists(run_id):
                raise PersistenceWriteConflictError(
                    "Combat SkillKit generation run changed during update"
                )
            raise PersistenceRecordNotFoundError(
                "Combat SkillKit generation run was not found"
            )
        return self.get(run_id)

    def request_cancel(self, run_id: str) -> CombatSkillKitGenerationRun:
        cursor = self._connection.execute(
            """
            UPDATE combat_skillkit_generation_runs
            SET cancel_requested = 1, revision = revision + 1, updated_at = ?
            WHERE run_id = ? AND status IN ('QUEUED', 'RUNNING')
              AND cancel_requested = 0
            """,
            (_now(), run_id),
        )
        if cursor.rowcount == 0 and not self._exists(run_id):
            raise PersistenceRecordNotFoundError(
                "Combat SkillKit generation run was not found"
            )
        return self.get(run_id)

    def mark_active_interrupted(self) -> int:
        rows = self._connection.execute(
            """
            SELECT run_id, current_stage, stage_status_json, audit_json
            FROM combat_skillkit_generation_runs
            WHERE status IN ('QUEUED', 'RUNNING')
            """
        ).fetchall()
        changed = 0
        for row in rows:
            stage_status = _load_json(row["stage_status_json"], dict)
            audits = _load_json(row["audit_json"], list)
            provider_call_status = "UNKNOWN"
            current_stage = row["current_stage"]
            if stage_status.get(current_stage) in {"RUNNING", "AI_REPAIRING", "REVALIDATING"}:
                stage_status[current_stage] = "INTERRUPTED_UNKNOWN"
            if stage_status.get(current_stage) == "QUEUED":
                stage_status[current_stage] = "NOT_STARTED"
                provider_call_status = "NOT_CALLED"
            for audit in audits:
                if (
                    isinstance(audit, dict)
                    and audit.get("attempt_state") == "STARTING"
                ):
                    audit["attempt_state"] = "INTERRUPTED_UNKNOWN"
                    audit["outcome"] = "UNKNOWN"
                    audit["provider_call_status"] = "UNKNOWN"
            error = {
                "code": "COMBAT_SKILLKIT_RUN_INTERRUPTED",
                "stage": row["current_stage"],
                "reason_code": "PROCESS_RESTARTED_DURING_GENERATION",
                "details": {"provider_call_status": provider_call_status},
                "message": "服务在生成阶段退出；系统没有自动重试。",
            }
            self.update(
                row["run_id"],
                status="INTERRUPTED_UNKNOWN",
                stage_status=stage_status,
                audits=audits,
                error=error,
            )
            changed += 1
        return changed

    def _exists(self, run_id: str) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM combat_skillkit_generation_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return row is not None


def _record(row: sqlite3.Row) -> CombatSkillKitGenerationRun:
    return CombatSkillKitGenerationRun(
        run_id=row["run_id"],
        character_id=row["character_id"],
        source_fingerprint=row["source_fingerprint"],
        brief=row["brief"],
        character_context=_load_json(row["character_context_json"], dict),
        provider=row["provider"],
        model=row["model"],
        scope=_load_json(row["scope_json"], list),
        base_kit=_load_json(row["base_kit_json"], dict),
        pipeline_version=row["pipeline_version"],
        status=row["status"],
        current_stage=row["current_stage"],
        stage_status=_load_json(row["stage_status_json"], dict),
        core_proposal=(
            _load_json(row["core_proposal_json"], dict)
            if row["core_proposal_json"] is not None
            else None
        ),
        skill_proposal=(
            _load_json(row["skill_proposal_json"], dict)
            if row["skill_proposal_json"] is not None
            else None
        ),
        numeric_proposal=(
            _load_json(row["numeric_proposal_json"], dict)
            if row["numeric_proposal_json"] is not None
            else None
        ),
        final_kit=(
            _load_json(row["final_kit_json"], dict)
            if row["final_kit_json"] is not None
            else None
        ),
        error=(
            _load_json(row["error_json"], dict)
            if row["error_json"] is not None
            else None
        ),
        audits=_load_json(row["audit_json"], list),
        cancel_requested=bool(row["cancel_requested"]),
        resume_count=int(row["resume_count"]),
        revision=int(row["revision"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _load_json(value: str, expected_type: type) -> Any:
    try:
        decoded = json.loads(value)
    except (TypeError, json.JSONDecodeError) as error:
        raise ValueError("stored generation run JSON is invalid") from error
    if not isinstance(decoded, expected_type):
        raise ValueError("stored generation run JSON has an invalid shape")
    return decoded


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


__all__ = ["CombatSkillKitGenerationRun", "CombatSkillKitGenerationRunRepository"]
