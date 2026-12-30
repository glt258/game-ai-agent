"""Durable storage for editable Character Generation V2 proposals."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .errors import (
    CharacterDraftProposalNotFoundError,
    CharacterDraftProposalRevisionConflictError,
    PersistenceContractUnsupportedError,
    PersistenceIntegrityError,
)
from .sqlite_store import ensure_proposal_batch_index, has_proposal_batch_index

_PROPOSAL_VERSION = "character_draft_proposal_v1"
_REVIEW_STATES = frozenset({"REVIEW_REQUIRED", "VALIDATED", "REJECTED"})
_CANON_STATUSES = frozenset({"NOT_RUN", "PASSED", "WARNING", "FAILED"})


@dataclass(frozen=True)
class CharacterDraftProposalRecord:
    """One saved proposal and its latest explicit review result."""

    proposal_id: str
    generation_response: dict[str, Any]
    proposal: dict[str, Any]
    validation: dict[str, Any] | None
    review_state: str
    canon_status: str
    revision: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class CharacterDraftProposalSummary:
    """Small listing row for reopening a saved proposal in Studio."""

    proposal_id: str
    name: str | None
    review_state: str
    canon_status: str
    revision: int
    created_at: str
    updated_at: str
    mode: str = "NEW_CHARACTER"
    target_character_id: str | None = None


class CharacterDraftProposalRepository:
    """Store proposals separately from formal Character identities and revisions."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create(
        self,
        generation_response: Mapping[str, Any],
        proposal: Mapping[str, Any],
        *,
        review_state: str,
        canon_status: str,
    ) -> CharacterDraftProposalRecord:
        generation_json = _canonical_json(generation_response)
        proposal_json = _canonical_json(proposal)
        _validate_contracts(generation_response, proposal)
        _validate_statuses(review_state, canon_status)

        batch_id = None
        if proposal.get("mode", "NEW_CHARACTER") == "NEW_CHARACTER":
            batch_id = generation_response.get("concept_batch_id")
        if not has_proposal_batch_index(self._connection):
            # On a watermarked v11 database the DDL and this insert must commit
            # together, so the external content digest covers both changes.
            ensure_proposal_batch_index(self._connection)
        proposal_id = f"proposal_{uuid4().hex}"
        created_at = _now()
        self._connection.execute(
            """
            INSERT INTO character_draft_proposals (
                proposal_id, generation_response_json, proposal_payload_json,
                validation_payload_json, review_state, canon_status, revision,
                created_at, updated_at, concept_batch_id
            ) VALUES (?, ?, ?, NULL, ?, ?, 1, ?, ?, ?)
            """,
            (
                proposal_id,
                generation_json,
                proposal_json,
                review_state,
                canon_status,
                created_at,
                created_at,
                batch_id,
            ),
        )
        return self.get(proposal_id)

    def get(self, proposal_id: str) -> CharacterDraftProposalRecord:
        row = self._connection.execute(
            """
            SELECT proposal_id, generation_response_json, proposal_payload_json,
                   validation_payload_json, review_state, canon_status, revision,
                   created_at, updated_at
            FROM character_draft_proposals
            WHERE proposal_id = ?
            """,
            (proposal_id,),
        ).fetchone()
        if row is None:
            raise CharacterDraftProposalNotFoundError(proposal_id)
        return _record_from_row(row)

    def find_by_generation_request(
        self,
        request_id: str,
        draft_id: str,
    ) -> CharacterDraftProposalRecord | None:
        """Return the proposal already saved for one generation task identity."""

        if not request_id or not draft_id:
            return None
        row = self._connection.execute(
            """
            SELECT proposal_id
            FROM character_draft_proposals
            WHERE json_valid(generation_response_json)
              AND json_extract(generation_response_json, '$.request.request_id') = ?
              AND json_extract(proposal_payload_json, '$.draft_id') = ?
            ORDER BY created_at, proposal_id
            LIMIT 1
            """,
            (request_id, draft_id),
        ).fetchone()
        if row is None:
            return None
        return self.get(row["proposal_id"])

    def sibling_proposals_by_concept_id(self, proposal_id: str) -> dict[str, str]:
        """Read only the current batch, or use the old signature among legacy rows."""

        # An old protected database can be opened before its first managed write.
        has_batch_column = any(
            row[1] == "concept_batch_id"
            for row in self._connection.execute("PRAGMA table_info(character_draft_proposals)")
        )
        if has_batch_column:
            current = self._connection.execute(
                "SELECT concept_batch_id FROM character_draft_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            if current is None:
                raise CharacterDraftProposalNotFoundError(proposal_id)
            if current["concept_batch_id"] is not None:
                return self._indexed_siblings(proposal_id, current["concept_batch_id"])

        record = self.get(proposal_id)
        batch = _concept_batch_signature(record.generation_response, record.proposal)
        if batch is None:
            return {}
        legacy_filter = "AND concept_batch_id IS NULL" if has_batch_column else ""
        rows = self._connection.execute(
            f"""
            SELECT proposal_id, generation_response_json, proposal_payload_json
            FROM character_draft_proposals
            WHERE proposal_id != ? {legacy_filter}
            ORDER BY updated_at DESC, proposal_id DESC
            """,
            (proposal_id,),
        )
        siblings: dict[str, str] = {}
        concept_ids = set(batch[1])
        for row in rows:
            sibling_id = row["proposal_id"]
            proposal = _load_mapping(row["proposal_payload_json"], "proposal")
            generation = _load_mapping(
                row["generation_response_json"], "generation response"
            )
            if _concept_batch_signature(generation, proposal) != batch:
                continue
            selected_id = _selected_concept_id(generation)
            if selected_id in concept_ids:
                siblings.setdefault(selected_id, sibling_id)
        return siblings

    def _indexed_siblings(self, proposal_id: str, batch_id: str) -> dict[str, str]:
        rows = self._connection.execute(
            """
            SELECT proposal_id,
                   json_extract(generation_response_json, '$.concept_selection.selected_concept_id')
                       AS selected_id
            FROM character_draft_proposals
            WHERE concept_batch_id = ? AND proposal_id != ?
            ORDER BY updated_at DESC, proposal_id
            """,
            (batch_id, proposal_id),
        )
        siblings: dict[str, str] = {}
        for row in rows:
            selected_id = row["selected_id"]
            if isinstance(selected_id, str) and selected_id.strip():
                siblings.setdefault(selected_id, row["proposal_id"])
        return siblings

    def recent_concept_batches(self, brief: str) -> tuple[tuple[str, ...], ...]:
        """Bound comparison to saved searches for this brief, never edited prose."""
        if not brief.strip():
            return ()
        # Read only original seed fields. A sibling expansion is another save
        # of the same search, not another vote for its pattern.
        rows = self._connection.execute(
            """
            SELECT json_extract(generation_response_json, '$.concept_batch_id') AS batch,
                   json_extract(generation_response_json, '$.concept_candidates') AS seeds
            FROM (
                SELECT generation_response_json, created_at, proposal_id
                FROM character_draft_proposals ORDER BY created_at DESC, proposal_id LIMIT 32
            )
            WHERE json_valid(generation_response_json)
              AND json_extract(generation_response_json, '$.schema_version') = 'web-character-generation-proposal/0.1'
              AND trim(json_extract(generation_response_json, '$.request.brief')) = ?
              AND json_type(generation_response_json, '$.concept_candidates') = 'array'
            ORDER BY created_at DESC, proposal_id
            """,
            (brief.strip(),),
        )
        batches: dict[str | tuple[str, ...], tuple[str, ...]] = {}
        for row in rows:
            directions = []
            for seed in json.loads(row["seeds"])[:3]:
                if not isinstance(seed, dict):
                    continue
                basis = seed.get("differentiation_basis")
                identity = seed.get("one_line_identity")
                parts = (identity, basis[0] if isinstance(basis, list) and basis else None)
                summary = " / ".join(part.strip()[:48] for part in parts if isinstance(part, str) and part.strip())
                if summary:
                    directions.append(summary)
            if directions:
                batch = tuple(directions)
                batches.setdefault(row["batch"] or batch, batch)
            if len(batches) == 3:
                break
        return tuple(batches.values())

    def list_summaries(self) -> tuple[CharacterDraftProposalSummary, ...]:
        rows = self._connection.execute(
            """
            SELECT proposal_id, proposal_payload_json, review_state, canon_status,
                   revision, created_at, updated_at
            FROM character_draft_proposals
            ORDER BY updated_at DESC, proposal_id
            """
        ).fetchall()
        summaries: list[CharacterDraftProposalSummary] = []
        for row in rows:
            proposal = _load_mapping(row["proposal_payload_json"], "proposal")
            mode = proposal.get("mode", "NEW_CHARACTER")
            edit_context = proposal.get("edit_context")
            target_character_id = None
            if mode == "EXISTING_CHARACTER_EDIT" and isinstance(edit_context, Mapping):
                target_character_id = edit_context.get("target_character_id")
                name = edit_context.get("target_name")
            else:
                name = proposal.get("name")
            if name is not None and not isinstance(name, str):
                raise PersistenceIntegrityError("saved proposal name has an invalid type")
            if target_character_id is not None and not isinstance(target_character_id, str):
                raise PersistenceIntegrityError("saved edit target has an invalid type")
            summaries.append(
                CharacterDraftProposalSummary(
                    proposal_id=row["proposal_id"],
                    name=name,
                    review_state=row["review_state"],
                    canon_status=row["canon_status"],
                    revision=int(row["revision"]),
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    mode=mode,
                    target_character_id=target_character_id,
                )
            )
        return tuple(summaries)

    def replace_proposal(
        self,
        proposal_id: str,
        expected_revision: int,
        proposal: Mapping[str, Any],
        *,
        review_state: str,
        canon_status: str,
        canon_source_update: bool = False,
    ) -> CharacterDraftProposalRecord:
        _validate_statuses(review_state, canon_status)
        proposal_json = _canonical_json(proposal)
        record = self._current_for_write(proposal_id, expected_revision)
        _validate_contracts(
            record.generation_response,
            proposal,
            allow_edit_source_update=canon_source_update,
        )
        if proposal.get("mode", "NEW_CHARACTER") == "EXISTING_CHARACTER_EDIT":
            current_context = _edit_context(record.proposal)
            proposed_context = _edit_context(proposal)
            if (
                proposed_context.get("target_character_id")
                != current_context.get("target_character_id")
            ):
                raise PersistenceContractUnsupportedError(
                    "edit proposals must retain their Canon target"
                )
            source_changed = (
                proposed_context.get("source_fingerprint")
                != current_context.get("source_fingerprint")
            )
            if source_changed:
                if not canon_source_update:
                    raise PersistenceContractUnsupportedError(
                        "edit proposal source versions change only after a formal Canon update"
                    )
                _validate_formal_canon_update_transition(current_context, proposed_context)
            elif canon_source_update:
                raise PersistenceContractUnsupportedError(
                    "formal Canon update transition requires a changed source fingerprint"
                )
        elif canon_source_update:
            raise PersistenceContractUnsupportedError(
                "new-character proposals cannot update an existing Canon source"
            )
        else:
            generation_proposal = record.generation_response.get("proposal")
            if not isinstance(generation_proposal, Mapping):
                raise PersistenceIntegrityError("saved generation proposal is malformed")
            if proposal.get("draft_id") != generation_proposal.get("draft_id"):
                raise PersistenceContractUnsupportedError(
                    "proposal edits must retain the generated draft identity"
                )
        self._replace(
            proposal_id,
            expected_revision,
            proposal_json=proposal_json,
            validation_json=None,
            review_state=review_state,
            canon_status=canon_status,
        )
        return self.get(proposal_id)

    def save_validation(
        self,
        proposal_id: str,
        expected_revision: int,
        proposal: Mapping[str, Any],
        validation: Mapping[str, Any],
        *,
        review_state: str,
        canon_status: str,
    ) -> CharacterDraftProposalRecord:
        _validate_statuses(review_state, canon_status)
        proposal_json = _canonical_json(proposal)
        validation_json = _canonical_json(validation)
        record = self._current_for_write(proposal_id, expected_revision)
        if record.proposal.get("mode", "NEW_CHARACTER") == "EXISTING_CHARACTER_EDIT":
            raise PersistenceContractUnsupportedError(
                "Canon-linked edit drafts cannot use new-character validation"
            )
        _validate_contracts(record.generation_response, proposal)
        if validation.get("schema_version") != "web-character-draft-proposal-validation/0.1":
            raise PersistenceContractUnsupportedError(
                "unsupported proposal validation response"
            )
        self._replace(
            proposal_id,
            expected_revision,
            proposal_json=proposal_json,
            validation_json=validation_json,
            review_state=review_state,
            canon_status=canon_status,
        )
        return self.get(proposal_id)

    def reject(
        self,
        proposal_id: str,
        expected_revision: int,
    ) -> CharacterDraftProposalRecord:
        record = self._current_for_write(proposal_id, expected_revision)
        proposal = dict(record.proposal)
        proposal["review_status"] = (
            "REJECTED"
            if proposal.get("generation_status") == "REJECTED"
            else "REVIEW_REQUIRED"
        )
        proposal_json = _canonical_json(proposal)
        self._replace(
            proposal_id,
            expected_revision,
            proposal_json=proposal_json,
            validation_json=None,
            review_state="REJECTED",
            canon_status=record.canon_status,
        )
        return self.get(proposal_id)

    def _current_for_write(
        self,
        proposal_id: str,
        expected_revision: int,
    ) -> CharacterDraftProposalRecord:
        record = self.get(proposal_id)
        if record.revision != expected_revision:
            raise CharacterDraftProposalRevisionConflictError(
                proposal_id, expected_revision, record.revision
            )
        return record

    def _replace(
        self,
        proposal_id: str,
        expected_revision: int,
        *,
        proposal_json: str | None,
        validation_json: str | None,
        review_state: str,
        canon_status: str,
    ) -> None:
        updated_at = _now()
        row = self._connection.execute(
            """
            UPDATE character_draft_proposals
            SET proposal_payload_json = COALESCE(?, proposal_payload_json),
                validation_payload_json = ?,
                review_state = ?, canon_status = ?, revision = revision + 1,
                updated_at = ?
            WHERE proposal_id = ? AND revision = ?
            """,
            (
                proposal_json,
                validation_json,
                review_state,
                canon_status,
                updated_at,
                proposal_id,
                expected_revision,
            ),
        )
        if row.rowcount != 1:
            current = self.get(proposal_id)
            raise CharacterDraftProposalRevisionConflictError(
                proposal_id, expected_revision, current.revision
            )


def _record_from_row(row: sqlite3.Row) -> CharacterDraftProposalRecord:
    return CharacterDraftProposalRecord(
        proposal_id=row["proposal_id"],
        generation_response=_load_mapping(
            row["generation_response_json"], "generation response"
        ),
        proposal=_load_mapping(row["proposal_payload_json"], "proposal"),
        validation=(
            _load_mapping(row["validation_payload_json"], "validation")
            if row["validation_payload_json"] is not None
            else None
        ),
        review_state=row["review_state"],
        canon_status=row["canon_status"],
        revision=int(row["revision"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _concept_batch_signature(
    generation_response: Mapping[str, Any],
    proposal: Mapping[str, Any],
) -> tuple[str, tuple[str, ...]] | None:
    if proposal.get("mode", "NEW_CHARACTER") != "NEW_CHARACTER":
        return None
    request = generation_response.get("request")
    candidates = generation_response.get("concept_candidates")
    if not isinstance(request, Mapping) or not isinstance(candidates, list):
        return None
    brief = request.get("brief")
    if not isinstance(brief, str) or not brief.strip() or not candidates:
        return None
    concept_ids = [
        item.get("concept_id")
        for item in candidates
        if isinstance(item, Mapping)
    ]
    if (
        len(concept_ids) != len(candidates)
        or any(not isinstance(item, str) or not item.strip() for item in concept_ids)
        or len(concept_ids) != len(set(concept_ids))
    ):
        return None
    return brief.strip(), tuple(sorted(concept_ids))


def _selected_concept_id(generation_response: Mapping[str, Any]) -> str | None:
    selection = generation_response.get("concept_selection")
    if not isinstance(selection, Mapping):
        return None
    concept_id = selection.get("selected_concept_id")
    return concept_id if isinstance(concept_id, str) and concept_id.strip() else None


def _validate_contracts(
    generation_response: Mapping[str, Any],
    proposal: Mapping[str, Any],
    *,
    allow_edit_source_update: bool = False,
) -> None:
    mode = proposal.get("mode", "NEW_CHARACTER")
    if mode == "EXISTING_CHARACTER_EDIT":
        context = _edit_context(proposal)
        if generation_response.get("schema_version") != "web-character-edit-origin/0.1":
            raise PersistenceContractUnsupportedError("unsupported Canon edit origin")
        target_matches = (
            context.get("target_character_id")
            == generation_response.get("target_character_id")
        )
        source_matches = (
            context.get("source_fingerprint")
            == generation_response.get("source_fingerprint")
        )
        if not target_matches or (not source_matches and not allow_edit_source_update):
            raise PersistenceContractUnsupportedError(
                "edit draft target does not match its captured Canon source"
            )
        if not isinstance(proposal.get("draft_id"), str) or not proposal["draft_id"].startswith(
            "draft_"
        ):
            raise PersistenceContractUnsupportedError("edit draft identity is invalid")
        return
    if mode != "NEW_CHARACTER":
        raise PersistenceContractUnsupportedError("unsupported character proposal mode")
    if generation_response.get("schema_version") != "web-character-generation-proposal/0.1":
        raise PersistenceContractUnsupportedError(
            "unsupported generation proposal response"
        )
    if proposal.get("proposal_version") != _PROPOSAL_VERSION:
        raise PersistenceContractUnsupportedError("unsupported CharacterDraft proposal")
    generated = generation_response.get("proposal")
    if not isinstance(generated, Mapping):
        raise PersistenceIntegrityError("generation response proposal is malformed")
    if proposal.get("draft_id") != generated.get("draft_id"):
        raise PersistenceContractUnsupportedError(
            "proposal edits must retain the generated draft identity"
        )


def _edit_context(proposal: Mapping[str, Any]) -> Mapping[str, Any]:
    context = proposal.get("edit_context")
    if not isinstance(context, Mapping):
        raise PersistenceIntegrityError("Canon-linked edit draft context is malformed")
    if not isinstance(context.get("target_character_id"), str):
        raise PersistenceIntegrityError("Canon-linked edit target is malformed")
    if not isinstance(context.get("source_fingerprint"), str):
        raise PersistenceIntegrityError("Canon-linked edit source version is malformed")
    return context


def _validate_formal_canon_update_transition(
    current: Mapping[str, Any],
    proposed: Mapping[str, Any],
) -> None:
    previous_update = current.get("formal_update")
    next_update = proposed.get("formal_update")
    current_changes = current.get("accepted_changes")
    if (
        not isinstance(previous_update, Mapping)
        or previous_update.get("status") != "PENDING"
        or not isinstance(next_update, Mapping)
        or next_update.get("status") != "APPLIED"
        or not isinstance(current_changes, Mapping)
        or not current_changes
        or proposed.get("accepted_changes") != {}
        or previous_update.get("attempt_id") != next_update.get("attempt_id")
        or previous_update.get("source_fingerprint_before")
        != current.get("source_fingerprint")
        or next_update.get("source_fingerprint_before")
        != current.get("source_fingerprint")
        or next_update.get("source_fingerprint_after")
        != proposed.get("source_fingerprint")
        or previous_update.get("patch_digest") != next_update.get("patch_digest")
    ):
        raise PersistenceContractUnsupportedError(
            "Canon source transition requires a matching pending human-confirmed update"
        )
    updated_fields = next_update.get("updated_fields")
    if not isinstance(updated_fields, list) or any(
        field not in current_changes for field in updated_fields
    ):
        raise PersistenceContractUnsupportedError(
            "formal Canon update may only clear fields present in the confirmed draft patch"
        )


def _validate_statuses(review_state: str, canon_status: str) -> None:
    if review_state not in _REVIEW_STATES:
        raise PersistenceContractUnsupportedError("unsupported proposal review state")
    if canon_status not in _CANON_STATUSES:
        raise PersistenceContractUnsupportedError("unsupported proposal Canon status")


def _canonical_json(value: Mapping[str, Any]) -> str:
    if not isinstance(value, Mapping):
        raise TypeError("persisted proposal values must be mappings")
    try:
        return json.dumps(
            dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise PersistenceIntegrityError("proposal contains unsupported JSON values") from error


def _load_mapping(value: str, label: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError) as error:
        raise PersistenceIntegrityError(f"saved proposal {label} JSON is malformed") from error
    if not isinstance(parsed, Mapping):
        raise PersistenceIntegrityError(f"saved proposal {label} JSON is invalid")
    return dict(parsed)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


__all__ = [
    "CharacterDraftProposalRecord",
    "CharacterDraftProposalRepository",
    "CharacterDraftProposalSummary",
]
