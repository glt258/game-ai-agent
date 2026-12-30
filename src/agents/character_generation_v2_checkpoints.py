"""Bounded in-process stage checkpoints for Character Generation V2 recovery.

Checkpoints live only in the current local process, expire by TTL and are
bounded by entry count. They contain only already validated domain artifacts
and content-free invocation audits; never credentials, raw provider responses
or internal reasoning text.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping

from character_intelligence.context.schema import CharacterPlanningContextV2
from character_intelligence.field_authorization import FieldAuthorizationPolicy
from character_intelligence.finalization_input import CharacterFinalizationInputV1
from character_intelligence.intent import SemanticIntentResolution
from character_intelligence.planner.character_generation_spec import (
    ResolvedCharacterGenerationSpecV1,
)
from character_intelligence.planner.character_plan_v2 import CharacterDesignPlanV2
from character_intelligence.planner.character_planner_v2 import (
    CharacterPlannerV1Diagnostics,
)
from character_intelligence.planner.concept_search_v2 import (
    ConceptSearchResult,
    ConceptSelectionResult,
)
from character_intelligence.planner.decision_metadata import (
    CharacterResolutionInput,
    CharacterResolutionResult,
    ResolvedCharacterDirection,
)

from .character_generation import CharacterDesignRequest
from .character_generation_policy import (
    CharacterGenerationMode,
    normalize_character_generation_mode,
)
from .errors import CharacterGenerationCheckpointError
from .models import ModelInvocationAudit

CHECKPOINT_SCHEMA_VERSION = "character-generation-v2-stage-checkpoint/3"
CHECKPOINT_CONTRACT_VERSION = "character-generation-v2/2026-12-15-timeout"
CHECKPOINT_STAGES = ("selector", "planner", "generator")
CHECKPOINT_ROUTE_ROLES = ("PRIMARY", "FALLBACK")


class CheckpointResumeReason:
    REQUEST_CHANGED = "CHECKPOINT_REQUEST_CHANGED"
    REQUIREMENT_CHANGED = "CHECKPOINT_REQUIREMENT_CHANGED"
    CONTEXT_CHANGED = "CHECKPOINT_CONTEXT_CHANGED"
    AUTHORIZATION_CHANGED = "CHECKPOINT_AUTHORIZATION_CHANGED"
    BATCH_MISMATCH = "CHECKPOINT_BATCH_MISMATCH"
    SELECTED_CONCEPT_MISMATCH = "CHECKPOINT_SELECTED_CONCEPT_MISMATCH"
    SPEC_MISMATCH = "CHECKPOINT_SPEC_MISMATCH"
    CONTRACT_CHANGED = "CHECKPOINT_CONTRACT_CHANGED"
    MODEL_CONFIG_CHANGED = "CHECKPOINT_MODEL_CONFIG_CHANGED"
    STAGE_INVALID = "CHECKPOINT_STAGE_INVALID"


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def user_requirement_fingerprint(request: CharacterDesignRequest) -> str:
    """Fingerprint the user-authored requirement, excluding transport identity."""

    payload = request.to_dict()
    payload.pop("request_id", None)
    return _digest(payload)


def context_fingerprint(context: CharacterPlanningContextV2) -> str:
    return _digest(context.to_dict())


def authorization_fingerprint(policy: FieldAuthorizationPolicy) -> str:
    return _digest(policy.to_dict())


def model_config_fingerprint(
    *,
    provider: str | None,
    model: str | None,
    base_url: str | None,
    reasoning_mode: str,
) -> str:
    return _digest(
        {
            "provider": (provider or "").strip().lower(),
            "model": (model or "").strip(),
            "base_url": (base_url or "").strip().rstrip("/"),
            "reasoning_mode": normalize_character_generation_mode(reasoning_mode),
            "contract_version": CHECKPOINT_CONTRACT_VERSION,
        }
    )


@dataclass(frozen=True)
class CharacterGenerationCheckpoint:
    request_id: str
    next_stage: str
    concept_batch_id: str | None
    user_requirement_fingerprint: str
    context_fingerprint: str
    authorization_fingerprint: str
    selected_concept_id: str | None
    spec_digest: str | None
    schema_version: str
    contract_version: str
    model_config_fingerprint: str
    provider: str | None
    model: str | None
    reasoning_mode: CharacterGenerationMode
    request: CharacterDesignRequest
    request_metadata: Mapping[str, Any]
    field_authorization_policy: FieldAuthorizationPolicy
    search: ConceptSearchResult | None = None
    semantic_intent_resolution: SemanticIntentResolution | None = None
    selector: ConceptSelectionResult | None = None
    selector_selection: ConceptSelectionResult | None = None
    resolution_input: CharacterResolutionInput | None = None
    resolution_result: CharacterResolutionResult | None = None
    resolved_direction: ResolvedCharacterDirection | None = None
    planner_plan: CharacterDesignPlanV2 | None = None
    planner_diagnostics: CharacterPlannerV1Diagnostics | None = None
    spec: ResolvedCharacterGenerationSpecV1 | None = None
    finalization_input: CharacterFinalizationInputV1 | None = None
    planning_model_invocations: tuple[ModelInvocationAudit, ...] = ()
    # Failover authorization binding. The primary route fields remain at the
    # top level; route_role records which authorized route produced the staged
    # artifacts and fallback_* binds the explicitly configured fallback route.
    route_role: str = "PRIMARY"
    fallback_provider: str | None = None
    fallback_model: str | None = None
    fallback_base_url: str | None = None
    fallback_reasoning_mode: CharacterGenerationMode = "balanced"
    fallback_model_config_fingerprint: str | None = None
    failover_trigger: str | None = None
    generation_timeout_fingerprint: str | None = None
    # Process-local producer. It does not participate in the domain fingerprints.
    source_job_id: str | None = None

    def __post_init__(self) -> None:
        if self.next_stage not in CHECKPOINT_STAGES:
            raise ValueError("checkpoint stage is invalid")
        if self.schema_version != CHECKPOINT_SCHEMA_VERSION:
            raise ValueError("checkpoint schema version is invalid")
        if self.route_role not in CHECKPOINT_ROUTE_ROLES:
            raise ValueError("checkpoint route role is invalid")
        object.__setattr__(
            self,
            "fallback_reasoning_mode",
            normalize_character_generation_mode(self.fallback_reasoning_mode),
        )
        if self.search is not None and self.search.raw_resolved_intent is not None:
            # Never retain unvalidated provider intent mappings in a checkpoint.
            object.__setattr__(
                self,
                "search",
                replace(self.search, raw_resolved_intent=None),
            )
        object.__setattr__(
            self,
            "reasoning_mode",
            normalize_character_generation_mode(self.reasoning_mode),
        )
        object.__setattr__(
            self,
            "planning_model_invocations",
            tuple(self.planning_model_invocations),
        )


@dataclass(frozen=True)
class _CheckpointWriter:
    """Object identity distinguishes concurrent synchronous calls without a job ID."""

    job_id: str | None
    resumed_from: str | None


class CharacterGenerationCheckpointStore:
    """TTL + capacity bounded in-memory checkpoint store."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 900.0,
        max_entries: int = 32,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("checkpoint ttl must be positive")
        if max_entries < 1:
            raise ValueError("checkpoint capacity must be positive")
        self.ttl_seconds = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, tuple[CharacterGenerationCheckpoint, float]] = (
            OrderedDict()
        )
        self._resumed_job_ids: dict[str, str] = {}
        self._writers: dict[str, _CheckpointWriter] = {}
        self._writer: ContextVar[_CheckpointWriter | None] = ContextVar("checkpoint_writer", default=None)

    @contextmanager
    def execution(
        self, request_id: str, job_id: str | None, checkpoint: CharacterGenerationCheckpoint | None
    ) -> Iterator[None]:
        """Bind all stage writes to this attempt, including the workflow's final delete."""
        with self._lock:
            if checkpoint is not None:
                if self.get(request_id) is not checkpoint or self._resumed_job_ids.get(request_id) != job_id:
                    raise CharacterGenerationCheckpointError(
                        "CHECKPOINT_REPLACED", "该检查点已过期或已由其他任务接管。"
                    )
                # A failure before the next stage save must be recoverable from the child.
                _, expires_at = self._entries[request_id]
                self._entries[request_id] = (replace(checkpoint, source_job_id=job_id), expires_at)
                self._resumed_job_ids.pop(request_id, None)
            else:
                self.delete(request_id)
            writer = _CheckpointWriter(job_id, checkpoint.source_job_id if checkpoint else None)
            self._writers[request_id] = writer
        token = self._writer.set(writer)
        try:
            yield
        finally:
            self._writer.reset(token)
            with self._lock:
                if self._writers.get(request_id) is writer:
                    del self._writers[request_id]

    def _superseded(self, request_id: str) -> bool:
        writer = self._writer.get()
        return writer is not None and self._writers.get(request_id) is not writer

    @contextmanager
    def writer_guard(self, request_id: str) -> Iterator[bool]:
        """Serialize a paired confirmation write with a change of checkpoint producer."""
        with self._lock:
            yield not self._superseded(request_id)

    def _purge_expired_locked(self, now: float) -> None:
        expired = [
            key
            for key, (_checkpoint, expires_at) in self._entries.items()
            if now >= expires_at
        ]
        for key in expired:
            self._entries.pop(key, None)
            self._resumed_job_ids.pop(key, None)

    def put(self, checkpoint: CharacterGenerationCheckpoint) -> None:
        with self._lock:
            if self._superseded(checkpoint.request_id):
                return
            writer = self._writer.get()
            if writer is not None:
                checkpoint = replace(checkpoint, source_job_id=writer.job_id)
            now = self._clock()
            self._purge_expired_locked(now)
            self._entries.pop(checkpoint.request_id, None)
            self._resumed_job_ids.pop(checkpoint.request_id, None)
            self._entries[checkpoint.request_id] = (
                checkpoint,
                now + self.ttl_seconds,
            )
            while len(self._entries) > self.max_entries:
                evicted_key, _ = self._entries.popitem(last=False)
                self._resumed_job_ids.pop(evicted_key, None)

    def get(self, request_id: str) -> CharacterGenerationCheckpoint | None:
        with self._lock:
            if self._superseded(request_id):
                return None
            now = self._clock()
            self._purge_expired_locked(now)
            entry = self._entries.get(request_id)
            if entry is None:
                return None
            self._entries.move_to_end(request_id)
            return entry[0]

    def delete(self, request_id: str) -> None:
        with self._lock:
            if self._superseded(request_id):
                return
            self._entries.pop(request_id, None)
            self._resumed_job_ids.pop(request_id, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._resumed_job_ids.clear()
            self._writers.clear()

    def get_resumed_job_id(self, request_id: str) -> str | None:
        with self._lock:
            self._purge_expired_locked(self._clock())
            return self._resumed_job_ids.get(request_id)

    def resume_target(
        self, request_id: str, source_job_id: str
    ) -> tuple[CharacterGenerationCheckpoint | None, str | None]:
        """Read queued and running ownership together, across the worker handoff."""
        with self._lock:
            writer = self._writers.get(request_id)
            if writer is not None and writer.resumed_from == source_job_id:
                return None, writer.job_id
            checkpoint = self.get(request_id)
            if checkpoint is None or checkpoint.source_job_id != source_job_id:
                return None, None
            return checkpoint, self._resumed_job_ids.get(request_id)

    def claim_resume(
        self, checkpoint: CharacterGenerationCheckpoint, job_id: str
    ) -> bool:
        """Reserve a child before submit. Replacing, expiring or deleting invalidates it."""
        with self._lock:
            key = checkpoint.request_id
            if self.get(key) is not checkpoint or key in self._resumed_job_ids:
                return False
            self._resumed_job_ids[key] = job_id
            return True

    def release_resume(self, checkpoint: CharacterGenerationCheckpoint, job_id: str) -> bool:
        with self._lock:
            key = checkpoint.request_id
            if self.get(key) is not checkpoint or self._resumed_job_ids.get(key) != job_id:
                return False
            del self._resumed_job_ids[key]
            return True

    def __len__(self) -> int:
        with self._lock:
            self._purge_expired_locked(self._clock())
            return len(self._entries)


__all__ = [
    "CHECKPOINT_CONTRACT_VERSION",
    "CHECKPOINT_ROUTE_ROLES",
    "CHECKPOINT_SCHEMA_VERSION",
    "CHECKPOINT_STAGES",
    "CharacterGenerationCheckpoint",
    "CharacterGenerationCheckpointStore",
    "CheckpointResumeReason",
    "authorization_fingerprint",
    "context_fingerprint",
    "model_config_fingerprint",
    "user_requirement_fingerprint",
]
