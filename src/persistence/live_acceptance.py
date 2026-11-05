"""SQLite records for explicitly authorized local Live acceptance runs."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from .errors import PersistenceIntegrityError, PersistenceRecordNotFoundError

_SAFE_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")
_SECRET_METADATA = re.compile(
    r"(?:authorization|bearer|api[_-]?key|secret|password|token)", re.IGNORECASE
)
_ACTIVE_STATUSES = ("SUBMITTING", "PENDING", "RUNNING", "UNKNOWN")
_TERMINAL_STATUSES = {"SUCCEEDED", "FAILED"}
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,192}\Z")
_SAFE_EXCEPTION_TYPE = re.compile(r"[A-Za-z0-9_.]{1,192}\Z")
_SAFE_FRAME_VALUE = re.compile(r"[A-Za-z0-9_.$<>-]{1,128}\Z")
_SAFE_DIAGNOSTIC_SUMMARIES = {
    "Unhandled exception; exception text omitted by design.",
    "Unhandled job exception; exception text omitted by design.",
    "Planner output did not satisfy its response contract; payload omitted.",
    "Model response did not satisfy its response contract; payload omitted.",
    "Character generation failed; exception text omitted by design.",
}


class LiveAcceptanceRepository:
    """Persist only content-free run and transport-attempt diagnostics."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def reserve(self, acceptance_run_id: str, *, created_at: str) -> None:
        self._connection.execute(
            """
            INSERT INTO live_acceptance_runs (
                acceptance_run_id, status, audit_reference, created_at, updated_at
            ) VALUES (?, 'CREATED', ?, ?, ?)
            """,
            (
                acceptance_run_id,
                f"live_acceptance:{acceptance_run_id}",
                created_at,
                created_at,
            ),
        )

    def get(self, acceptance_run_id: str) -> dict[str, Any]:
        row = self._connection.execute(
            "SELECT * FROM live_acceptance_runs WHERE acceptance_run_id = ?",
            (acceptance_run_id,),
        ).fetchone()
        if row is None:
            raise PersistenceRecordNotFoundError("live acceptance run was not found")
        attempts = [
            dict(item)
            for item in self._connection.execute(
                """
                SELECT audit_id, invocation_id, attempt_index, provider, model,
                       response_contract, response_mode, invocation_purpose, status,
                       started_at, finished_at, elapsed_ms, provider_request_id,
                       error_category, http_status, finish_reason,
                       input_tokens, output_tokens, total_tokens
                FROM live_acceptance_attempts
                WHERE acceptance_run_id = ?
                ORDER BY started_at, audit_id
                """,
                (acceptance_run_id,),
            ).fetchall()
        ]
        known_inputs = [item["input_tokens"] for item in attempts if item["input_tokens"] is not None]
        known_outputs = [item["output_tokens"] for item in attempts if item["output_tokens"] is not None]
        known_totals = [item["total_tokens"] for item in attempts if item["total_tokens"] is not None]
        completed_attempts = sum(
            item["status"] in {"RESPONSE_RECEIVED", "PROVIDER_ERROR"}
            for item in attempts
        )
        usage_complete = (
            all(
                item["input_tokens"] is not None
                and item["output_tokens"] is not None
                and item["total_tokens"] is not None
                for item in attempts
            )
            if attempts
            else None
        )
        result = dict(row)
        result["failure_diagnostic"] = _decode_diagnostic(row["diagnostic_json"])
        result.update(
            {
                "attempts": attempts,
                "provider_attempt_count": len(attempts),
                "completed_provider_attempt_count": completed_attempts,
                "unknown_provider_attempt_count": len(attempts) - completed_attempts,
                "invocation_count": len({item["invocation_id"] for item in attempts}),
                "reported_usage_count": sum(
                    item["input_tokens"] is not None
                    or item["output_tokens"] is not None
                    or item["total_tokens"] is not None
                    for item in attempts
                ),
                "known_input_tokens": sum(known_inputs) if known_inputs else None,
                "known_output_tokens": sum(known_outputs) if known_outputs else None,
                "known_total_tokens": sum(known_totals) if known_totals else None,
                "usage_complete": usage_complete,
            }
        )
        return result

    def claim_submission(
        self,
        acceptance_run_id: str,
        *,
        request_fingerprint: str,
        job_id: str,
        provider: str,
        model: str,
        submitted_at: str,
    ) -> bool:
        try:
            cursor = self._connection.execute(
                """
                UPDATE live_acceptance_runs
                SET request_fingerprint = ?, job_id = ?, status = 'SUBMITTING',
                    active_slot = 1, provider = ?, model = ?, submitted_at = ?,
                    phase = 'submission', updated_at = ?
                WHERE acceptance_run_id = ? AND status = 'CREATED'
                """,
                (
                    request_fingerprint,
                    job_id,
                _safe_metadata(provider),
                _safe_metadata(model),
                    submitted_at,
                    submitted_at,
                    acceptance_run_id,
                ),
            )
        except sqlite3.IntegrityError as error:
            if "live_acceptance_runs.active_slot" in str(error):
                raise PersistenceIntegrityError(
                    "another Live acceptance run is already active"
                ) from error
            raise
        return cursor.rowcount == 1

    def update_job_state(
        self,
        acceptance_run_id: str,
        job_id: str,
        *,
        status: str,
        updated_at: str,
        phase: str | None,
        error_code: str | None = None,
        reason_code: str | None = None,
        failure_diagnostic: dict[str, Any] | None = None,
    ) -> None:
        if status not in {"PENDING", "RUNNING", "SUCCEEDED", "FAILED"}:
            raise ValueError("unsupported live acceptance job status")
        if status == "PENDING":
            allowed_current = ("SUBMITTING",)
        elif status == "RUNNING":
            allowed_current = ("PENDING",)
        else:
            allowed_current = _ACTIVE_STATUSES
        placeholders = ", ".join("?" for _ in allowed_current)
        terminal = status in _TERMINAL_STATUSES
        diagnostic_json = _encode_diagnostic(failure_diagnostic)
        cursor = self._connection.execute(
            f"""
            UPDATE live_acceptance_runs
            SET status = ?, active_slot = ?, phase = ?, error_code = ?,
                reason_code = ?, diagnostic_json = COALESCE(?, diagnostic_json),
                started_at = CASE
                    WHEN ? = 'RUNNING' THEN COALESCE(started_at, ?)
                    ELSE started_at END,
                finished_at = CASE WHEN ? THEN ? ELSE NULL END,
                updated_at = ?
            WHERE acceptance_run_id = ? AND job_id = ?
              AND status IN ({placeholders})
            """,
            (
                status,
                None if terminal else 1,
                _safe_identifier(phase),
                _safe_identifier(error_code),
                _safe_identifier(reason_code),
                diagnostic_json,
                status,
                updated_at,
                int(terminal),
                updated_at,
                updated_at,
                acceptance_run_id,
                job_id,
                *allowed_current,
            ),
        )
        if cursor.rowcount != 1:
            raise PersistenceIntegrityError(
                "live acceptance state transition was not recorded"
            )

    def mark_unknown(self, acceptance_run_id: str, *, updated_at: str) -> None:
        placeholders = ", ".join("?" for _ in _ACTIVE_STATUSES)
        cursor = self._connection.execute(
            f"""
            UPDATE live_acceptance_runs
            SET status = 'UNKNOWN', active_slot = 1, phase = 'recovery',
                error_code = 'LIVE_ACCEPTANCE_STATE_LOST',
                reason_code = 'PROCESS_STATE_LOST', updated_at = ?
            WHERE acceptance_run_id = ? AND status IN ({placeholders})
            """,
            (updated_at, acceptance_run_id, *_ACTIVE_STATUSES),
        )
        if cursor.rowcount:
            self.mark_inflight_attempts_unknown(
                acceptance_run_id=acceptance_run_id,
            )

    def mark_inflight_attempts_unknown(
        self,
        *,
        acceptance_run_id: str | None = None,
    ) -> None:
        if acceptance_run_id is None:
            self._connection.execute(
                """
                UPDATE live_acceptance_attempts
                SET status = 'RESULT_UNKNOWN'
                WHERE status = 'IN_FLIGHT'
                """,
                (),
            )
            return
        self._connection.execute(
            """
            UPDATE live_acceptance_attempts
            SET status = 'RESULT_UNKNOWN'
            WHERE acceptance_run_id = ? AND status = 'IN_FLIGHT'
            """,
            (acceptance_run_id,),
        )

    def record_attempt_started(
        self,
        *,
        audit_id: str,
        acceptance_run_id: str,
        invocation_id: str,
        attempt_index: int,
        provider: str,
        model: str,
        response_contract: str | None,
        response_mode: str | None,
        invocation_purpose: str | None,
        started_at: str,
    ) -> None:
        cursor = self._connection.execute(
            """
            INSERT INTO live_acceptance_attempts (
                audit_id, acceptance_run_id, invocation_id, attempt_index,
                provider, model, response_contract, response_mode,
                invocation_purpose, status, started_at
            )
            SELECT ?, acceptance_run_id, ?, ?, ?, ?, ?, ?, ?, 'IN_FLIGHT', ?
            FROM live_acceptance_runs
            WHERE acceptance_run_id = ? AND status IN ('PENDING', 'RUNNING')
            """,
            (
                audit_id,
                _safe_identifier(invocation_id),
                attempt_index,
                _safe_metadata(provider),
                _safe_metadata(model),
                _safe_metadata(response_contract),
                _safe_metadata(response_mode),
                _safe_identifier(invocation_purpose),
                started_at,
                acceptance_run_id,
            ),
        )
        if cursor.rowcount != 1:
            raise PersistenceIntegrityError(
                "provider attempt could not be associated with an active acceptance run"
            )

    def record_attempt_completed(
        self,
        *,
        acceptance_run_id: str,
        invocation_id: str,
        attempt_index: int,
        status: str,
        finished_at: str,
        elapsed_ms: float,
        provider_request_id: str | None,
        error_category: str | None,
        http_status: int | None,
        finish_reason: str | None,
        input_tokens: int | None,
        output_tokens: int | None,
        total_tokens: int | None,
    ) -> None:
        if status not in {"RESPONSE_RECEIVED", "PROVIDER_ERROR", "TRANSPORT_UNKNOWN"}:
            raise ValueError("unsupported provider attempt outcome")
        cursor = self._connection.execute(
            """
            UPDATE live_acceptance_attempts
            SET status = ?, finished_at = ?, elapsed_ms = ?,
                provider_request_id = ?, error_category = ?, http_status = ?,
                finish_reason = ?, input_tokens = ?, output_tokens = ?, total_tokens = ?
            WHERE acceptance_run_id = ? AND invocation_id = ?
              AND attempt_index = ? AND status = 'IN_FLIGHT'
            """,
            (
                status,
                finished_at,
                max(0.0, float(elapsed_ms)),
                _safe_metadata(provider_request_id),
                _safe_identifier(error_category),
                _http_status(http_status),
                _safe_metadata(finish_reason, max_length=64),
                _token_count(input_tokens),
                _token_count(output_tokens),
                _token_count(total_tokens),
                acceptance_run_id,
                invocation_id,
                attempt_index,
            ),
        )
        if cursor.rowcount != 1:
            raise PersistenceIntegrityError("provider attempt completion was not recorded")


def _safe_identifier(value: Any) -> str | None:
    if not isinstance(value, str) or not _SAFE_CODE.fullmatch(value):
        return None
    return value


def _safe_metadata(value: Any, *, max_length: int = 128) -> str | None:
    if not isinstance(value, str) or not value or len(value) > max_length:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    if _SECRET_METADATA.search(value):
        return None
    return value


def _http_status(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599:
        return value
    return None


def _token_count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _encode_diagnostic(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise PersistenceIntegrityError("failure diagnostic must be an object")
    required = {
        "diagnostic_reference",
        "job_id",
        "acceptance_run_id",
        "failed_phase",
        "exception_type",
        "reason_code",
        "safe_summary",
        "provider_call_status",
        "audit_reference",
        "occurred_at",
        "traceback_frames",
    }
    if not required <= value.keys():
        raise PersistenceIntegrityError("failure diagnostic is incomplete")
    status = value["provider_call_status"]
    if not isinstance(status, str) or status not in {"YES", "NO", "UNKNOWN"}:
        raise PersistenceIntegrityError("failure diagnostic provider status is invalid")
    record: dict[str, Any] = {
        "diagnostic_reference": _required_safe_identifier(value["diagnostic_reference"]),
        "job_id": _optional_safe_identifier(value["job_id"]),
        "acceptance_run_id": _optional_safe_identifier(value["acceptance_run_id"]),
        "failed_phase": _required_safe_identifier(value["failed_phase"]),
        "exception_type": _safe_exception_type(value["exception_type"]),
        "reason_code": _required_safe_identifier(value["reason_code"]),
        "safe_summary": _safe_summary(value["safe_summary"]),
        "provider_call_status": status,
        "audit_reference": _optional_safe_identifier(value["audit_reference"]),
        "occurred_at": _safe_text(value["occurred_at"], 64),
        "traceback_frames": _safe_frames(value["traceback_frames"]),
    }
    # Optional Naming metadata extends the existing JSON ledger without migration.
    if value.get("field_path") is not None:
        path = value["field_path"]
        if (
            not isinstance(path, str)
            or len(path) > 256
            or not re.fullmatch(r"character_naming(?:\.[a-z_]+|\[(?:\d+|\*)\])*", path)
        ):
            raise PersistenceIntegrityError("failure diagnostic field path is invalid")
        record["field_path"] = path
    if value.get("validation_rule_id") is not None:
        rule = value["validation_rule_id"]
        if not isinstance(rule, str) or not re.fullmatch(r"NAMING\.[A-Z_]{1,64}", rule):
            raise PersistenceIntegrityError("failure diagnostic validation rule is invalid")
        record["validation_rule_id"] = rule
    if value.get("response_contract") is not None:
        if value["response_contract"] != "character_planner_proposal":
            raise PersistenceIntegrityError("failure diagnostic response contract is invalid")
        record["response_contract"] = value["response_contract"]
    for key in ("missing_fields", "extra_fields"):
        if value.get(key) is None:
            continue
        names = value[key]
        if (
            not isinstance(names, list)
            or len(names) > 32
            or any(
                not isinstance(name, str)
                or (
                    name != "<redacted>"
                    and (
                        not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name)
                        or re.search(
                            r"authorization|api_?key|secret|password|token|credential|cookie|private_key",
                            name,
                            re.IGNORECASE,
                        )
                    )
                )
                for name in names
            )
        ):
            raise PersistenceIntegrityError("failure diagnostic field names are invalid")
        record[key] = names
    return json.dumps(record, ensure_ascii=True, separators=(",", ":"))


def _decode_diagnostic(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError) as error:
        raise PersistenceIntegrityError("stored failure diagnostic is invalid JSON") from error
    if not isinstance(decoded, dict):
        raise PersistenceIntegrityError("stored failure diagnostic is not an object")
    # Re-validate persisted data through the same strict, content-free allowlist.
    return json.loads(_encode_diagnostic(decoded))


def _required_safe_identifier(value: Any) -> str:
    safe = _safe_identifier(value)
    if safe is None:
        raise PersistenceIntegrityError("failure diagnostic identifier is invalid")
    return safe


def _optional_safe_identifier(value: Any) -> str | None:
    if value is None:
        return None
    return _required_safe_identifier(value)


def _safe_exception_type(value: Any) -> str:
    if not isinstance(value, str) or not _SAFE_EXCEPTION_TYPE.fullmatch(value):
        return "unknown.Exception"
    return value


def _safe_summary(value: Any) -> str:
    summary = _safe_text(value, 192)
    if summary not in _SAFE_DIAGNOSTIC_SUMMARIES or _SECRET_METADATA.search(summary):
        return "Character generation failed; exception text omitted by design."
    return summary


def _safe_text(value: Any, max_length: int) -> str:
    if not isinstance(value, str) or not value or len(value) > max_length:
        return "unknown"
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return "unknown"
    return value


def _safe_frames(value: Any) -> list[dict[str, str | int]]:
    if not isinstance(value, list):
        return []
    safe_frames: list[dict[str, str | int]] = []
    for frame in value[:8]:
        if not isinstance(frame, dict):
            continue
        file_value = frame.get("file")
        function_value = frame.get("function")
        line_value = frame.get("line")
        if (
            not isinstance(file_value, str)
            or not _SAFE_FRAME_VALUE.fullmatch(file_value)
            or not isinstance(function_value, str)
            or not _SAFE_FRAME_VALUE.fullmatch(function_value)
            or isinstance(line_value, bool)
            or not isinstance(line_value, int)
            or line_value < 1
        ):
            continue
        safe_frames.append(
            {"file": file_value, "function": function_value, "line": line_value}
        )
    return safe_frames


__all__ = ["LiveAcceptanceRepository"]
