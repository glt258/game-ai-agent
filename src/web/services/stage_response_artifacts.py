"""Encrypted, short-lived local storage for structured generation responses."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from agents.response_contracts import (
    COMBAT_AUTHORING_CONSTELLATIONS_V1,
    COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1,
)
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_CREATIVE_KIT_V1,
    COMBAT_AUTHORING_CREATIVE_NUMERIC_V1,
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
)
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
)
from runtime_paths import resolve_app_data_directory

_ARTIFACT_ID = re.compile(r"^[0-9a-f]{32}$")
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:/-]{1,160}$")
_MAX_ARTIFACT_BYTES = 1_000_000
_CONTRACT_STAGES = {
    COMBAT_SKILLKIT_CONCEPT_IR_V2: ("core_concept",),
    COMBAT_SKILLKIT_SKILL_IR_V2: ("skill_mechanics",),
    COMBAT_SKILLKIT_AUTHORING_IR_V1: ("skill_mechanics",),
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1: ("skill_mechanics",),
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1: ("skill_mechanics",),
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2: ("skill_mechanics",),
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1: ("skill_mechanics",),
    "combat_authoring_skill_ir_v1": ("skill_mechanics",),
    "combat_authoring_name_ir_v1": ("skill_mechanics",),
    COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1: ("skill_mechanics",),
    COMBAT_AUTHORING_CREATIVE_KIT_V1: ("core_concept", "skill_mechanics"),
    COMBAT_AUTHORING_CREATIVE_NUMERIC_V1: ("numeric_constellations",),
    COMBAT_SKILLKIT_NUMERIC_IR_V1: ("numeric_constellations",),
    COMBAT_SKILLKIT_NUMERIC_IR_V2: ("numeric_constellations",),
    "combat_authoring_numeric_ir_v1": ("numeric_constellations",),
    COMBAT_AUTHORING_CONSTELLATIONS_V1: ("numeric_constellations",),
    # The two passes share a schema. Keep the actual stage in the encrypted record.
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2: ("initial_numeric_design", "numeric_constellations"),
}


class ArtifactProtector(Protocol):
    def protect(self, value: str) -> str: ...

    def unprotect(self, value: str) -> str: ...


class StageResponseArtifactError(RuntimeError):
    """Safe failure for encrypted diagnostic artifact storage and replay."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class StageResponseArtifactReference:
    artifact_id: str
    expires_at: str


class StageResponseArtifactStore:
    """Keep bounded stage responses encrypted in the current user's local data."""

    retention = timedelta(days=14)

    def __init__(
        self,
        root: str | Path,
        protector: ArtifactProtector,
        *,
        clock=None,
    ) -> None:
        self.root = Path(root)
        self._protector = protector
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @classmethod
    def for_current_user(cls, protector: ArtifactProtector) -> "StageResponseArtifactStore":
        return cls(resolve_app_data_directory() / "diagnostic-artifacts", protector)

    def save(
        self,
        *,
        run_id: str,
        stage: str,
        response_contract: str,
        structured_output: Mapping[str, Any] | None = None,
        raw_response: str | None = None,
        truncated: bool = False,
        provider: str | None = None,
        model: str | None = None,
        request_id: str | None = None,
        usage: Mapping[str, Any] | None = None,
        finish_reason: str | None = None,
        artifact_id: str | None = None,
    ) -> StageResponseArtifactReference:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id):
            raise StageResponseArtifactError("ARTIFACT_RUN_ID_INVALID")
        if response_contract not in _CONTRACT_STAGES:
            raise StageResponseArtifactError("ARTIFACT_CONTRACT_UNSUPPORTED")
        if stage not in _CONTRACT_STAGES[response_contract]:
            raise StageResponseArtifactError("ARTIFACT_STAGE_CONTRACT_MISMATCH")
        if structured_output is not None and not isinstance(structured_output, Mapping):
            raise StageResponseArtifactError("ARTIFACT_STRUCTURED_RESPONSE_INVALID")
        if raw_response is not None and not isinstance(raw_response, str):
            raise StageResponseArtifactError("ARTIFACT_RAW_RESPONSE_INVALID")
        if structured_output is None and raw_response is None:
            raise StageResponseArtifactError("ARTIFACT_RESPONSE_MISSING")
        if not isinstance(truncated, bool):
            raise StageResponseArtifactError("ARTIFACT_TRUNCATION_FLAG_INVALID")
        if artifact_id is not None and not _ARTIFACT_ID.fullmatch(artifact_id):
            raise StageResponseArtifactError("ARTIFACT_ID_INVALID")

        captured_at = self._clock().astimezone(timezone.utc)
        expires_at = captured_at + self.retention
        payload = {
            "schema_version": "combat-stage-response-artifact/2.0",
            "run_id": run_id,
            "stage": stage,
            "response_contract": response_contract,
            "captured_at": captured_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "truncated": truncated,
            "provider": _safe_optional_identifier(provider),
            "model": _safe_optional_identifier(model),
            "request_id": _safe_optional_identifier(request_id),
            "usage": _safe_usage(usage),
            "finish_reason": finish_reason if finish_reason in {
                "stop", "tool_calls", "length", "content_filter", "null", "other"
            } else None,
            "structured_output": dict(structured_output) if structured_output is not None else None,
            "raw_response": raw_response,
        }
        try:
            encoded = json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError):
            raise StageResponseArtifactError("ARTIFACT_RESPONSE_NOT_SERIALIZABLE") from None
        if len(encoded.encode("utf-8")) > _MAX_ARTIFACT_BYTES:
            raise StageResponseArtifactError("ARTIFACT_RESPONSE_TOO_LARGE")

        try:
            protected = self._protector.protect(encoded).encode("ascii")
            self._ensure_private_directory()
            stored_artifact_id = artifact_id or uuid4().hex
            destination = self._path_for_id(stored_artifact_id)
            if destination.exists():
                raise StageResponseArtifactError("ARTIFACT_ALREADY_EXISTS")
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".stage-response-", suffix=".tmp", dir=self.root
            )
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(protected)
                    stream.flush()
                    os.fsync(stream.fileno())
                if os.name != "nt":
                    os.chmod(temporary_name, 0o600)
                os.replace(temporary_name, destination)
            except Exception:
                Path(temporary_name).unlink(missing_ok=True)
                raise
        except StageResponseArtifactError:
            raise
        except Exception:
            raise StageResponseArtifactError("ARTIFACT_STORAGE_UNAVAILABLE") from None
        return StageResponseArtifactReference(stored_artifact_id, expires_at.isoformat())

    def load(self, artifact_id: str, *, expected_run_id: str, preserve_expired: bool = False, allow_expired: bool = False) -> dict[str, Any]:
        path = self._path_for_id(artifact_id)
        if preserve_expired:
            if path.is_symlink() or not path.is_file():
                raise StageResponseArtifactError("ARTIFACT_NOT_FOUND")
            modified_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            if not allow_expired and modified_at + self.retention <= self._clock().astimezone(timezone.utc):
                raise StageResponseArtifactError("ARTIFACT_EXPIRED")
            status = "AVAILABLE"
        else:
            status = self.status(artifact_id)
        if status == "EXPIRED":
            raise StageResponseArtifactError("ARTIFACT_EXPIRED")
        if status != "AVAILABLE":
            raise StageResponseArtifactError("ARTIFACT_NOT_FOUND")
        try:
            ciphertext = path.read_bytes().decode("ascii")
            payload = json.loads(self._protector.unprotect(ciphertext))
        except Exception:
            raise StageResponseArtifactError("ARTIFACT_DECRYPT_FAILED") from None
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != "combat-stage-response-artifact/2.0"
            or payload.get("run_id") != expected_run_id
            or not isinstance(payload.get("response_contract"), str)
            or payload.get("stage") not in _CONTRACT_STAGES.get(payload["response_contract"], ())
            or not isinstance(payload.get("truncated"), bool)
            or (payload.get("structured_output") is None and payload.get("raw_response") is None)
            or (payload.get("structured_output") is not None and not isinstance(payload.get("structured_output"), dict))
            or (payload.get("raw_response") is not None and not isinstance(payload.get("raw_response"), str))
        ):
            raise StageResponseArtifactError("ARTIFACT_METADATA_INVALID")
        if not allow_expired and _parse_utc(payload.get("expires_at")) <= self._clock().astimezone(timezone.utc):
            if not preserve_expired:
                self.delete(artifact_id)
            raise StageResponseArtifactError("ARTIFACT_EXPIRED")
        return payload

    def status(self, artifact_id: str, *, preserve_expired: bool = True) -> str:
        try:
            path = self._path_for_id(artifact_id)
        except StageResponseArtifactError:
            return "MISSING"
        if not path.exists() or path.is_symlink() or not path.is_file():
            return "MISSING"
        modified_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if modified_at + self.retention <= self._clock().astimezone(timezone.utc):
            if not preserve_expired:
                self.delete(artifact_id)
            return "EXPIRED"
        return "AVAILABLE"

    def delete(self, artifact_id: str) -> bool:
        path = self._path_for_id(artifact_id)
        if path.is_symlink():
            path.unlink(missing_ok=True)
            return True
        existed = path.exists()
        path.unlink(missing_ok=True)
        return existed

    def prune_expired(self) -> int:
        if not self.root.is_dir():
            return 0
        now = self._clock().astimezone(timezone.utc)
        removed = 0
        for path in self.root.glob("*.dpapi"):
            if path.is_symlink() or not path.is_file():
                continue
            modified_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            if modified_at + self.retention <= now:
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    def _ensure_private_directory(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise StageResponseArtifactError("ARTIFACT_DIRECTORY_INVALID")

    def _path_for_id(self, artifact_id: str) -> Path:
        if not isinstance(artifact_id, str) or not _ARTIFACT_ID.fullmatch(artifact_id):
            raise StageResponseArtifactError("ARTIFACT_ID_INVALID")
        return self.root / f"{artifact_id}.dpapi"


def _safe_optional_identifier(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SAFE_IDENTIFIER.fullmatch(value):
        return None
    return value


def _safe_usage(value: Mapping[str, Any] | None) -> dict[str, int] | None:
    if value is None:
        return None
    keys = ("input_tokens", "output_tokens", "total_tokens")
    if not isinstance(value, Mapping):
        return None
    result: dict[str, int] = {}
    for key in keys:
        token_count = value.get(key)
        if isinstance(token_count, bool) or not isinstance(token_count, int) or token_count < 0:
            return None
        result[key] = token_count
    return result


def _parse_utc(value: Any) -> datetime:
    if not isinstance(value, str):
        raise StageResponseArtifactError("ARTIFACT_METADATA_INVALID")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise StageResponseArtifactError("ARTIFACT_METADATA_INVALID") from None
    if parsed.tzinfo is None:
        raise StageResponseArtifactError("ARTIFACT_METADATA_INVALID")
    return parsed.astimezone(timezone.utc)


__all__ = [
    "StageResponseArtifactError",
    "StageResponseArtifactReference",
    "StageResponseArtifactStore",
]
