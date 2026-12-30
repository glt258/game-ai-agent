from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from persistence import PersistenceUnitOfWork
from persistence.character_draft_proposals import CharacterDraftProposalRecord

from ..errors import WebApplicationError, map_persistence_exception
from ..mappers.character_generation import to_character_draft_proposal_validation_response
from ..schemas.character_proposals import (
    CharacterDraftProposalListResponseDTO,
    CharacterDraftProposalRecordDTO,
    CharacterDraftProposalSaveRequestDTO,
    CharacterDraftProposalSummaryDTO,
    CharacterDraftProposalUpdateRequestDTO,
    CharacterEditSuggestionJobRequestDTO,
)
from ..schemas.characters import (
    CharacterDraftProposalDTO,
    CharacterEditFormalUpdateDTO,
    CharacterEditRevisionHistoryDTO,
    CharacterGenerationProposalResponseDTO,
)
from ..schemas.validation import (
    CharacterDraftProposalValidationRequestDTO,
    CharacterDraftProposalValidationResponseDTO,
)
from .canon import CanonEntityNotFoundError, CanonReadApplication
from .character_canon_updates import (
    CanonCharacterUpdateApplication,
    CanonCharacterUpdateResult,
    validate_character_canon_patch,
)
from .character_edit_suggestions import (
    EDIT_FIELD_PATHS,
    EDIT_FIELDS,
    generate_existing_edit_suggestion,
    selected_character_values,
)
from .character_validation import CharacterValidationApplication

_PROPOSAL_ONLY_FIELDS = frozenset(
    {"background", "relationship_ideas", "knowledge_scope", "social_role"}
)


class CharacterDraftProposalSaveService:
    """Save editable proposals outside the formal Character Registry."""

    def __init__(
        self,
        database_path: str | Path,
        validation_service: CharacterValidationApplication,
        canon_service: CanonReadApplication | None = None,
        canon_update_service: CanonCharacterUpdateApplication | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.validation_service = validation_service
        self.canon_service = canon_service
        self.canon_update_service = canon_update_service

    def recent_concept_batches(self, brief: str) -> tuple[tuple[str, ...], ...]:
        """Release the read transaction before contacting the provider."""
        with PersistenceUnitOfWork(self.database_path) as unit:
            return unit.character_draft_proposals.recent_concept_batches(brief)

    def list(self) -> CharacterDraftProposalListResponseDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            summaries = unit.character_draft_proposals.list_summaries()
        return CharacterDraftProposalListResponseDTO(
            schema_version="web-character-draft-proposal-list/0.1",
            proposals=[
                CharacterDraftProposalSummaryDTO(
                    proposal_id=item.proposal_id,
                    name=item.name,
                    review_state=item.review_state,
                    canon_status=item.canon_status,
                    revision=item.revision,
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                    mode=item.mode,
                    target_character_id=item.target_character_id,
                )
                for item in summaries
            ],
            total=len(summaries),
        )

    def open(self, proposal_id: str) -> CharacterDraftProposalRecordDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = unit.character_draft_proposals.get(proposal_id)
        return self._record_response(record)

    def create(
        self,
        payload: CharacterDraftProposalSaveRequestDTO,
    ) -> CharacterDraftProposalRecordDTO:
        if payload.proposal.mode == "EXISTING_CHARACTER_EDIT":
            if payload.generation is not None:
                raise _invalid_edit_proposal(
                    "Canon-linked edit drafts do not accept a new-character generation response."
                )
            proposal = _prepare_edit_proposal(payload.proposal)
            assert proposal.edit_context is not None
            detail = self._current_canon_detail(proposal)
            self._assert_current_source(proposal, detail.source_fingerprint)
            origin = {
                "schema_version": "web-character-edit-origin/0.1",
                "target_character_id": proposal.edit_context.target_character_id,
                "source_fingerprint": proposal.edit_context.source_fingerprint,
            }
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = unit.character_draft_proposals.create(
                    origin,
                    proposal.model_dump(mode="json"),
                    review_state="REVIEW_REQUIRED",
                    canon_status="NOT_RUN",
                )
            return self._record_response(record)

        if payload.proposal.mode != "NEW_CHARACTER" or payload.generation is None:
            raise _invalid_edit_proposal(
                "A new-character proposal must include its generation response."
            )
        _ensure_same_draft(payload.generation, payload.proposal)
        generated_rejection = payload.proposal.generation_status == "REJECTED"
        state = "REJECTED" if generated_rejection else "REVIEW_REQUIRED"
        proposal = payload.proposal.model_copy(
            update={
                "review_status": "REJECTED" if generated_rejection else "REVIEW_REQUIRED",
                "canon_status": "NOT_RUN",
            }
        )
        request_id = payload.generation.request.request_id or ""
        with PersistenceUnitOfWork(
            self.database_path,
            transaction_mode="IMMEDIATE",
        ) as unit:
            existing = unit.character_draft_proposals.find_by_generation_request(
                request_id,
                proposal.draft_id,
            )
            if existing is not None:
                record = existing
            else:
                record = unit.character_draft_proposals.create(
                    payload.generation.model_dump(mode="json"),
                    proposal.model_dump(mode="json"),
                    review_state=state,
                    canon_status="NOT_RUN",
                )
        return self._record_response(record)

    def update(
        self,
        proposal_id: str,
        payload: CharacterDraftProposalUpdateRequestDTO,
    ) -> CharacterDraftProposalRecordDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            existing = unit.character_draft_proposals.get(proposal_id)
        if existing.proposal.get("mode", "NEW_CHARACTER") == "EXISTING_CHARACTER_EDIT":
            proposal = _prepare_edit_proposal(payload.proposal)
            # Revalidate names at the persistence boundary, including manual
            # candidate edits. Direct human profile editing is a separate path.
            from character_intelligence.naming_design import (
                NamingIntent,
                naming_candidate_diagnostics,
            )
            for history in proposal.edit_context.ai_history if proposal.edit_context else []:
                if history.naming_intent and history.field_decisions.get("name.display_name") != "REJECTED":
                    name = history.suggested_changes.get("name.display_name", "")
                    issues = naming_candidate_diagnostics(name, intent=NamingIntent(history.naming_intent), original_name=history.original_name or "")
                    if any(item["severity"] == "HARD_ERROR" for item in issues):
                        raise WebApplicationError("CHARACTER_NAMING_HARD_ERROR", issues[0]["message"], status_code=422,
                                                  stage="proposal_save", retryable=False, details={"field_errors": issues})
            current_context = existing.proposal.get("edit_context")
            if not isinstance(current_context, dict) or proposal.edit_context is None:
                raise _invalid_edit_proposal("Saved edit draft context is malformed.")
            previous_formal_update = current_context.get("formal_update")
            if isinstance(previous_formal_update, dict) and previous_formal_update.get("status") == "PENDING":
                raise WebApplicationError(
                    "CANON_UPDATE_PENDING",
                    "A formal Canon update is being reconciled. Reload this draft before editing it again.",
                    status_code=409,
                    stage="proposal_save",
                    retryable=False,
                )
            if (
                proposal.edit_context.target_character_id
                != current_context.get("target_character_id")
                or proposal.edit_context.source_fingerprint
                != current_context.get("source_fingerprint")
            ):
                raise _invalid_edit_proposal(
                    "The Canon target and source version cannot change inside a saved draft."
                )
            proposal = _preserve_edit_history(existing, proposal)
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = unit.character_draft_proposals.replace_proposal(
                    proposal_id,
                    payload.expected_revision,
                    proposal.model_dump(mode="json"),
                    review_state="REVIEW_REQUIRED",
                    canon_status="NOT_RUN",
                )
            return self._record_response(record)

        if payload.proposal.mode != "NEW_CHARACTER":
            raise _invalid_edit_proposal("Saved proposal mode cannot be changed.")
        with PersistenceUnitOfWork(self.database_path) as unit:
            generated = CharacterGenerationProposalResponseDTO.model_validate(
                existing.generation_response
            )
            _ensure_same_draft(generated, payload.proposal)
            generated_rejection = payload.proposal.generation_status == "REJECTED"
            state = "REJECTED" if generated_rejection else "REVIEW_REQUIRED"
            proposal = payload.proposal.model_copy(
                update={
                    "review_status": "REJECTED" if generated_rejection else "REVIEW_REQUIRED",
                    "canon_status": "NOT_RUN",
                }
            )
            record = unit.character_draft_proposals.replace_proposal(
                proposal_id,
                payload.expected_revision,
                proposal.model_dump(mode="json"),
                review_state=state,
                canon_status="NOT_RUN",
            )
        return self._record_response(record)

    def generate_edit_suggestion(
        self,
        proposal_id: str,
        payload: CharacterEditSuggestionJobRequestDTO,
        model,
    ) -> CharacterDraftProposalRecordDTO:
        """Generate and atomically append one patch to a saved edit draft."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            existing = unit.character_draft_proposals.get(proposal_id)
        if existing.revision != payload.expected_revision:
            raise WebApplicationError(
                "CHARACTER_PROPOSAL_CONFLICT",
                "编辑草稿已在其他会话中变化。请重新载入后再生成提案。",
                status_code=409,
                stage="existing_character_edit",
                retryable=False,
                details={
                    "expected_revision": payload.expected_revision,
                    "current_revision": existing.revision,
                },
            )
        if existing.proposal.get("mode", "NEW_CHARACTER") != "EXISTING_CHARACTER_EDIT":
            raise WebApplicationError(
                "CHARACTER_EDIT_TARGET_INVALID",
                "AI 局部修改只适用于已关联 Canon 的角色草稿。",
                status_code=409,
                stage="existing_character_edit",
                retryable=False,
            )
        selected_fields = tuple(payload.fields)
        if (
            not selected_fields
            or len(selected_fields) != len(set(selected_fields))
            or not set(selected_fields) <= EDIT_FIELDS
        ):
            raise WebApplicationError(
                "CHARACTER_EDIT_SCOPE_INVALID",
                "本次修改范围无效，请重新选择字段。",
                status_code=422,
                stage="existing_character_edit",
                retryable=False,
                details={"failure_category": "schema_mismatch", "field_paths": []},
            )

        proposal = CharacterDraftProposalDTO.model_validate(existing.proposal)
        context = proposal.edit_context
        if context is None:
            raise _invalid_edit_proposal("Saved edit draft context is malformed.")
        detail = self._current_canon_detail(proposal)
        if detail.entity_id != context.target_character_id or detail.entity_type != "character":
            raise WebApplicationError(
                "CHARACTER_EDIT_TARGET_INVALID",
                "草稿关联的正式角色无法读取。请重新选择角色。",
                status_code=409,
                stage="existing_character_edit",
                retryable=False,
            )
        self._assert_current_source(proposal, detail.source_fingerprint)
        character = detail.sections.character
        if character is None:
            raise WebApplicationError(
                "CHARACTER_EDIT_TARGET_INVALID",
                "草稿关联的正式角色资料不完整，未生成修改建议。",
                status_code=409,
                stage="existing_character_edit",
                retryable=False,
            )

        profile = character.profile
        current_values = selected_character_values(profile, selected_fields)
        accepted_values: dict[str, object] = {}
        for field in selected_fields:
            canon_path = EDIT_FIELD_PATHS.get(field)
            destination = canon_path or field
            source_changes = (
                context.accepted_changes if canon_path else context.proposal_only_changes
            )
            if destination in source_changes:
                accepted_values[destination] = source_changes[destination]

        history = generate_existing_edit_suggestion(
            model,
            target_character_id=context.target_character_id,
            target_name=context.target_name,
            current_values=current_values,
            accepted_changes=accepted_values,
            request=payload.request,
            selected_fields=selected_fields,
            naming_intent=payload.naming_intent,
            naming_context={key: profile[key] for key in ("basic_profile", "personality", "narrative", "weapon_design", "social_identity") if key in profile},
            rejected_names=[candidate["name"] for item in context.ai_history
                            if item.field_decisions.get("name.display_name") == "REJECTED"
                            for candidate in [*item.name_candidates, {"name": item.suggested_changes.get("name.display_name", "")}]],
        )
        updated_context = context.model_copy(
            update={"ai_history": [*context.ai_history, history]}
        )
        updated_proposal = proposal.model_copy(
            update={
                "review_status": "REVIEW_REQUIRED",
                "canon_status": "NOT_RUN",
                "edit_context": updated_context,
            }
        )
        try:
            return self.update(
                proposal_id,
                CharacterDraftProposalUpdateRequestDTO(
                    schema_version="web-character-draft-proposal-save/0.1",
                    expected_revision=payload.expected_revision,
                    proposal=updated_proposal,
                ),
            )
        except WebApplicationError:
            raise
        except Exception as error:
            raise map_persistence_exception(error) from error

    def validate(
        self,
        proposal_id: str,
        confirmation: str,
        *,
        expected_revision: int | None = None,
    ) -> CharacterDraftProposalRecordDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            existing = unit.character_draft_proposals.get(proposal_id)
        if expected_revision is not None and existing.revision != expected_revision:
            raise _publication_revision_conflict()
        if existing.proposal.get("mode", "NEW_CHARACTER") == "EXISTING_CHARACTER_EDIT":
            raise WebApplicationError(
                "CANON_EDIT_REQUIRES_UPDATE_CONFIRMATION",
                "Existing-character edits must be applied through the explicit Confirm and Update Character operation.",
                status_code=409,
                stage="proposal_review",
                retryable=False,
            )
        if existing.review_state == "REJECTED":
            raise WebApplicationError(
                "CHARACTER_PROPOSAL_REJECTED",
                "A rejected proposal must be edited and saved before it can be reviewed again.",
                status_code=409,
                stage="proposal_review",
                retryable=False,
            )
        generation = CharacterGenerationProposalResponseDTO.model_validate(
            existing.generation_response
        )
        proposal = CharacterDraftProposalDTO.model_validate(existing.proposal)
        validation_result = self.validation_service.validate_proposal(
            CharacterDraftProposalValidationRequestDTO(
                request=generation.request,
                proposal=proposal,
                confirmation=confirmation,
            )
        )
        validation_response = to_character_draft_proposal_validation_response(
            status=validation_result.status,
            missing_fields=validation_result.missing_fields,
            draft=validation_result.draft,
            validation=validation_result.validation,
        )
        canon_status = _canon_status(validation_response)
        review_state = (
            "VALIDATED"
            if validation_response.status == "VALIDATED"
            else "REVIEW_REQUIRED"
        )
        updated_proposal = proposal.model_copy(
            update={
                "review_status": review_state,
                "canon_status": canon_status,
                "missing_fields": validation_response.missing_fields,
            }
        )
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = unit.character_draft_proposals.save_validation(
                proposal_id,
                existing.revision,
                updated_proposal.model_dump(mode="json"),
                validation_response.model_dump(mode="json"),
                review_state=review_state,
                canon_status=canon_status,
            )
        return self._record_response(record)

    def create_new_canon(
        self, proposal_id: str, expected_revision: int, confirmation: str, combat_reason: str | None = None,
    ) -> CharacterDraftProposalRecordDTO:
        """Validate the saved revision and publish only on explicit user confirmation."""
        if confirmation != "CONFIRM_NEW_CHARACTER_CANON_CREATION":
            raise WebApplicationError(
                "CANON_CREATION_CONFIRMATION_REQUIRED", "请确认加入正式世界观。",
                status_code=422, stage="canon_character_create", retryable=False,
            )
        writer = self.canon_update_service
        if writer is None or not writer.write_enabled:
            raise WebApplicationError(
                "CANON_WRITE_DISABLED", "当前 Studio 实例未配置正式角色目录。",
                status_code=503, stage="canon_character_create", retryable=False,
            )
        if writer.publication_id(proposal_id) is not None:
            return self.open(proposal_id)

        reviewed = self.validate(
            proposal_id, "I_CONFIRM_PROPOSAL_REVIEW", expected_revision=expected_revision,
        )
        if reviewed.validation is None or reviewed.validation.draft is None:
            return reviewed

        # Hold the draft revision steady until the registry write finishes.
        with PersistenceUnitOfWork(self.database_path, transaction_mode="IMMEDIATE") as unit:
            current = unit.character_draft_proposals.get(proposal_id)
            if current.revision != reviewed.revision or current.review_state != "VALIDATED":
                raise _publication_revision_conflict()
            character_id = writer.create_from_review(
                proposal_id, current.revision, reviewed.validation.draft, reviewed.proposal, (combat_reason or '').strip() or None,
            )
        return reviewed.model_copy(update={"published_character_id": character_id})

    def update_existing_canon(
        self,
        proposal_id: str,
        expected_revision: int,
        confirmation: str,
    ) -> CharacterDraftProposalRecordDTO:
        if confirmation != "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE":
            raise WebApplicationError(
                "CHARACTER_CANON_UPDATE_CONFIRMATION_REQUIRED",
                "The explicit existing-character update action is required.",
                status_code=422,
                stage="canon_character_update",
                retryable=False,
            )
        if self.canon_update_service is None or not self.canon_update_service.write_enabled:
            raise WebApplicationError(
                "CANON_WRITE_DISABLED",
                "Formal Canon updates are unavailable for this application instance.",
                status_code=503,
                stage="canon_character_update",
                retryable=False,
            )

        with PersistenceUnitOfWork(self.database_path) as unit:
            existing = unit.character_draft_proposals.get(proposal_id)
        if existing.revision != expected_revision:
            raise WebApplicationError(
                "CHARACTER_PROPOSAL_CONFLICT",
                "The saved edit draft changed in another session. Reload it before confirming the Canon update.",
                status_code=409,
                stage="canon_character_update",
                retryable=False,
                details={"expected_revision": expected_revision, "current_revision": existing.revision},
            )
        if existing.proposal.get("mode", "NEW_CHARACTER") != "EXISTING_CHARACTER_EDIT":
            raise WebApplicationError(
                "CHARACTER_CANON_UPDATE_TARGET_INVALID",
                "Only a Canon-linked existing-character edit draft can update an existing character.",
                status_code=409,
                stage="canon_character_update",
                retryable=False,
            )

        proposal = CharacterDraftProposalDTO.model_validate(existing.proposal)
        context = proposal.edit_context
        if context is None:
            raise _invalid_edit_proposal("The saved edit draft is missing its Canon target context.")
        _validate_change_mapping(context.accepted_changes)
        if not context.accepted_changes:
            raise WebApplicationError(
                "NO_CANON_FIELDS_TO_UPDATE",
                "Accept or edit at least one Canon-mappable field before updating this character.",
                status_code=409,
                stage="canon_character_update",
                retryable=False,
            )

        current_detail = self.canon_update_service.read_current(context.target_character_id)
        patch_digest = _patch_digest(context.accepted_changes)
        formal_update = context.formal_update
        expected_source = (
            formal_update.source_fingerprint_before
            if formal_update is not None and formal_update.status == "PENDING"
            else context.source_fingerprint
        )
        if formal_update is not None and formal_update.status == "PENDING":
            if formal_update.patch_digest != patch_digest:
                raise WebApplicationError(
                    "CANON_UPDATE_PENDING",
                    "A previous Canon update attempt is still being reconciled. Reload the saved draft before retrying.",
                    status_code=409,
                    stage="canon_character_update",
                    retryable=False,
                )
            if current_detail.source_fingerprint != expected_source:
                if _canon_patch_matches(current_detail, context.accepted_changes):
                    recovered = CanonCharacterUpdateResult(
                        detail=current_detail,
                        source_fingerprint_before=expected_source,
                        updated_fields=tuple(formal_update.updated_fields),
                        validation_status=formal_update.canon_status.lower(),
                    )
                    return self._finalize_canon_update(
                        existing,
                        proposal,
                        formal_update,
                        recovered,
                        expected_revision=existing.revision,
                    )
                raise _canon_source_conflict(expected_source, current_detail.source_fingerprint)
            attempt = formal_update
            pending_record = existing
        else:
            if (
                formal_update is not None
                and formal_update.status == "FAILED"
                and current_detail.source_fingerprint != formal_update.source_fingerprint_before
                and formal_update.patch_digest == patch_digest
                and _canon_patch_matches(current_detail, context.accepted_changes)
            ):
                recovered = CanonCharacterUpdateResult(
                    detail=current_detail,
                    source_fingerprint_before=formal_update.source_fingerprint_before,
                    updated_fields=tuple(formal_update.updated_fields),
                    validation_status=formal_update.canon_status.lower(),
                )
                return self._finalize_canon_update(
                    existing,
                    proposal,
                    formal_update,
                    recovered,
                    expected_revision=existing.revision,
                )
            if current_detail.source_fingerprint != context.source_fingerprint:
                raise _canon_source_conflict(
                    context.source_fingerprint,
                    current_detail.source_fingerprint,
                )
            preview = self.canon_update_service.preview(
                context.target_character_id,
                expected_source_fingerprint=context.source_fingerprint,
                changes=context.accepted_changes,
                draft_id=proposal.draft_id,
            )
            attempt = CharacterEditFormalUpdateDTO(
                status="PENDING",
                attempt_id=str(uuid4()),
                source_fingerprint_before=context.source_fingerprint,
                patch_digest=patch_digest,
                updated_fields=list(preview.updated_fields),
                canon_status=_canon_review_status(preview.validation_status),
                updated_at=_utc_now(),
            )
            pending_context = context.model_copy(update={"formal_update": attempt})
            pending_proposal = proposal.model_copy(
                update={
                    "review_status": "REVIEW_REQUIRED",
                    "canon_status": "NOT_RUN",
                    "edit_context": pending_context,
                }
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                pending_record = unit.character_draft_proposals.replace_proposal(
                    proposal_id,
                    expected_revision,
                    pending_proposal.model_dump(mode="json"),
                    review_state="REVIEW_REQUIRED",
                    canon_status="NOT_RUN",
                )

        try:
            result = self.canon_update_service.apply(
                context.target_character_id,
                expected_source_fingerprint=expected_source,
                changes=context.accepted_changes,
                draft_id=proposal.draft_id,
            )
        except WebApplicationError as error:
            failed_attempt = attempt.model_copy(
                update={
                    "status": "FAILED",
                    "error_code": error.code,
                    "updated_at": _utc_now(),
                }
            )
            failed_proposal = proposal.model_copy(
                update={
                    "review_status": "REVIEW_REQUIRED",
                    "canon_status": "NOT_RUN",
                    "edit_context": context.model_copy(update={"formal_update": failed_attempt}),
                }
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                unit.character_draft_proposals.replace_proposal(
                    proposal_id,
                    pending_record.revision,
                    failed_proposal.model_dump(mode="json"),
                    review_state="REVIEW_REQUIRED",
                    canon_status="NOT_RUN",
                )
            raise

        return self._finalize_canon_update(
            pending_record,
            proposal,
            attempt,
            result,
            expected_revision=pending_record.revision,
        )

    def _finalize_canon_update(
        self,
        record: CharacterDraftProposalRecord,
        proposal: CharacterDraftProposalDTO,
        attempt: CharacterEditFormalUpdateDTO,
        result: CanonCharacterUpdateResult,
        *,
        expected_revision: int,
    ) -> CharacterDraftProposalRecordDTO:
        context = proposal.edit_context
        if context is None:
            raise _invalid_edit_proposal("The saved edit draft is missing its Canon target context.")
        canon_status = _canon_review_status(result.validation_status)
        applied_attempt = attempt.model_copy(
            update={
                "status": "APPLIED",
                "source_fingerprint_after": result.detail.source_fingerprint,
                "updated_fields": list(result.updated_fields),
                "canon_status": canon_status,
                "error_code": None,
                "updated_at": _utc_now(),
            }
        )
        revision_history = [*context.revision_history]
        revision_history.append(
            CharacterEditRevisionHistoryDTO(
                revision=record.revision,
                saved_at=record.updated_at,
                accepted_changes=context.accepted_changes,
                proposal_only_changes=context.proposal_only_changes,
            )
        )
        updated_context = context.model_copy(
            update={
                "target_name": result.detail.name,
                "source_fingerprint": result.detail.source_fingerprint,
                "accepted_changes": {},
                "revision_history": revision_history,
                "formal_update": applied_attempt,
            }
        )
        updated_proposal = proposal.model_copy(
            update={
                "name": result.detail.name,
                "review_status": "VALIDATED",
                "canon_status": canon_status,
                "edit_context": updated_context,
            }
        )
        source_changed = result.detail.source_fingerprint != attempt.source_fingerprint_before
        with PersistenceUnitOfWork(self.database_path) as unit:
            updated = unit.character_draft_proposals.replace_proposal(
                record.proposal_id,
                expected_revision,
                updated_proposal.model_dump(mode="json"),
                review_state="VALIDATED",
                canon_status=canon_status,
                canon_source_update=source_changed,
            )
        return self._record_response(updated)

    def reject(self, proposal_id: str, expected_revision: int) -> CharacterDraftProposalRecordDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            existing = unit.character_draft_proposals.get(proposal_id)
            if existing.proposal.get("mode", "NEW_CHARACTER") == "EXISTING_CHARACTER_EDIT":
                raise WebApplicationError(
                    "CANON_EDIT_DRAFT_NOT_REJECTABLE",
                    "Reject or accept an individual AI suggestion; the Canon-linked edit draft remains available.",
                    status_code=409,
                    stage="proposal_review",
                    retryable=False,
                )
            record = unit.character_draft_proposals.reject(proposal_id, expected_revision)
        return self._record_response(record)

    def _record_response(
        self,
        record: CharacterDraftProposalRecord,
    ) -> CharacterDraftProposalRecordDTO:
        with PersistenceUnitOfWork(self.database_path) as unit:
            siblings = unit.character_draft_proposals.sibling_proposals_by_concept_id(
                record.proposal_id
            )
        writer = self.canon_update_service
        published_character_id = writer.publication_id(record.proposal_id) if writer is not None else None
        return _record_dto(record).model_copy(update={
            "sibling_proposals_by_concept_id": siblings,
            "published_character_id": published_character_id,
        })

    def _current_canon_detail(self, proposal: CharacterDraftProposalDTO):
        if self.canon_service is None or proposal.edit_context is None:
            raise WebApplicationError(
                "CANON_READ_UNAVAILABLE",
                "The Canon reader is unavailable; the edit draft was not saved.",
                status_code=503,
                stage="canon",
                retryable=False,
            )
        try:
            return self.canon_service.get(proposal.edit_context.target_character_id)
        except CanonEntityNotFoundError as error:
            raise WebApplicationError(
                "CANON_ENTITY_NOT_FOUND",
                "The selected Canon character no longer exists.",
                status_code=404,
                stage="canon",
                retryable=False,
            ) from error

    @staticmethod
    def _assert_current_source(
        proposal: CharacterDraftProposalDTO,
        current_fingerprint: str,
    ) -> None:
        if (
            proposal.edit_context is None
            or proposal.edit_context.source_fingerprint != current_fingerprint
        ):
            raise WebApplicationError(
                "CANON_SOURCE_CHANGED",
                "The Canon character changed after this edit draft was opened. Reload the character before saving.",
                status_code=409,
                stage="proposal_save",
                retryable=False,
            )


def _publication_revision_conflict() -> WebApplicationError:
    return WebApplicationError(
        "CHARACTER_PROPOSAL_CONFLICT", "草稿版本已变化，请重新打开后再加入正式世界观。",
        status_code=409, stage="canon_character_create", retryable=False,
    )


def _ensure_same_draft(
    generation: CharacterGenerationProposalResponseDTO,
    proposal: CharacterDraftProposalDTO,
) -> None:
    if (
        generation.proposal.proposal_version != proposal.proposal_version
        or generation.proposal.draft_id != proposal.draft_id
    ):
        raise WebApplicationError(
            "CHARACTER_PROPOSAL_SAVE_INVALID",
            "The edited proposal does not match its generated proposal identity.",
            status_code=422,
            stage="proposal_save",
            retryable=False,
        )


def _invalid_edit_proposal(message: str) -> WebApplicationError:
    return WebApplicationError(
        "CHARACTER_EDIT_DRAFT_INVALID",
        message,
        status_code=422,
        stage="proposal_save",
        retryable=False,
    )


def _prepare_edit_proposal(
    proposal: CharacterDraftProposalDTO,
) -> CharacterDraftProposalDTO:
    if proposal.mode != "EXISTING_CHARACTER_EDIT" or proposal.edit_context is None:
        raise _invalid_edit_proposal("A Canon-linked edit draft requires edit context.")
    context = proposal.edit_context
    _validate_change_mapping(context.accepted_changes)
    _validate_proposal_only_changes(context.proposal_only_changes)
    for item in context.ai_history:
        _validate_change_mapping(item.suggested_changes)
        _validate_proposal_only_changes(item.proposal_only_changes)
    return proposal.model_copy(
        update={
            "generation_status": None,
            "review_status": "REVIEW_REQUIRED",
            "canon_status": "NOT_RUN",
            "name": context.target_name,
            "edit_context": context.model_copy(update={"revision_history": []}),
        }
    )


def _validate_change_mapping(changes: dict[str, object]) -> None:
    try:
        validate_character_canon_patch(changes)
    except ValueError as error:
        raise _invalid_edit_proposal(str(error)) from error


def _canon_review_status(status: str) -> str:
    if status == "pass":
        return "PASSED"
    if status == "warn":
        return "WARNING"
    raise WebApplicationError(
        "CHARACTER_CANON_UPDATE_VALIDATION_FAILED",
        "CanonChecker did not approve the existing-character update.",
        status_code=422,
        stage="canon_character_update",
        retryable=False,
    )


def _canon_source_conflict(expected: str, current: str) -> WebApplicationError:
    return WebApplicationError(
        "CANON_SOURCE_CHANGED",
        "The Canon character changed after this draft was opened. Reload it before confirming the update.",
        status_code=409,
        stage="canon_character_update",
        retryable=False,
        details={
            "expected_source_fingerprint": expected,
            "current_source_fingerprint": current,
        },
    )


def _canon_patch_matches(
    detail,
    changes: dict[str, object],
) -> bool:
    character = detail.sections.character
    if character is None:
        return False
    profile = character.profile
    for field_path, expected_value in changes.items():
        current = profile
        for segment in field_path.split("."):
            if not isinstance(current, dict) or segment not in current:
                return False
            current = current[segment]
        if current != expected_value:
            return False
    return True


def _patch_digest(changes: dict[str, object]) -> str:
    encoded = json.dumps(
        changes,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_proposal_only_changes(changes: dict[str, object]) -> None:
    if not changes.keys() <= _PROPOSAL_ONLY_FIELDS:
        raise _invalid_edit_proposal("Proposal-only changes contain an unsupported field.")
    for field, value in changes.items():
        if field == "relationship_ideas":
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise _invalid_edit_proposal("Relationship suggestions must be a list of text.")
        elif value is not None and not isinstance(value, str):
            raise _invalid_edit_proposal(f"Proposal-only field {field!r} must be text or null.")


def _preserve_edit_history(
    existing: CharacterDraftProposalRecord,
    proposal: CharacterDraftProposalDTO,
) -> CharacterDraftProposalDTO:
    current = CharacterDraftProposalDTO.model_validate(existing.proposal)
    if current.edit_context is None or proposal.edit_context is None:
        raise _invalid_edit_proposal("Saved edit draft context is malformed.")

    incoming_by_id = {item.proposal_id: item for item in proposal.edit_context.ai_history}
    merged_ai_history = []
    for old_item in current.edit_context.ai_history:
        incoming = incoming_by_id.pop(old_item.proposal_id, None)
        if incoming is None:
            merged_ai_history.append(old_item)
            continue
        name_changed = incoming.suggested_changes.get("name.display_name") != old_item.suggested_changes.get("name.display_name")
        name_only_edit = (
            old_item.naming_intent is not None
            and old_item.field_decisions.get("name.display_name") == "PENDING"
            and {key: value for key, value in incoming.suggested_changes.items() if key != "name.display_name"}
            == {key: value for key, value in old_item.suggested_changes.items() if key != "name.display_name"}
        )
        if (
            incoming.request != old_item.request
            or incoming.scope != old_item.scope
            or (incoming.suggested_changes != old_item.suggested_changes and not name_only_edit)
            or incoming.proposal_only_changes != old_item.proposal_only_changes
            or incoming.created_at != old_item.created_at
            or incoming.naming_intent != old_item.naming_intent
            or incoming.original_name != old_item.original_name
            or incoming.name_candidates != old_item.name_candidates
            or incoming.name_edits != old_item.name_edits
            or not _valid_decision_updates(old_item.field_decisions, incoming.field_decisions)
            or incoming.decision not in {old_item.decision, "ACCEPTED", "REJECTED"}
            or (old_item.decision != "PENDING" and incoming.decision != old_item.decision)
        ):
            raise _invalid_edit_proposal("AI proposal history is immutable except for its decision.")
        if name_changed and name_only_edit:
            incoming = incoming.model_copy(update={"name_edits": [*old_item.name_edits, {
                "before": old_item.suggested_changes.get("name.display_name"),
                "after": incoming.suggested_changes.get("name.display_name"),
                "at": _utc_now(),
            }]})
        merged_ai_history.append(incoming)
    merged_ai_history.extend(incoming_by_id.values())

    revision_history = [*current.edit_context.revision_history]
    revision_history.append(
        CharacterEditRevisionHistoryDTO(
            revision=existing.revision,
            saved_at=existing.updated_at,
            accepted_changes=current.edit_context.accepted_changes,
            proposal_only_changes=current.edit_context.proposal_only_changes,
        )
    )
    context = proposal.edit_context.model_copy(
        update={"ai_history": merged_ai_history, "revision_history": revision_history}
    )
    return proposal.model_copy(update={"edit_context": context})


def _valid_decision_updates(
    old_decisions: dict[str, str],
    new_decisions: dict[str, str],
) -> bool:
    return all(
        key in new_decisions
        and (
            old_value == new_decisions[key]
            or (old_value == "PENDING" and new_decisions[key] in {"ACCEPTED", "REJECTED"})
        )
        for key, old_value in old_decisions.items()
    ) and set(old_decisions) <= set(new_decisions)


def _canon_status(validation: CharacterDraftProposalValidationResponseDTO) -> str:
    if validation.validation is None:
        return "NOT_RUN"
    status = validation.validation.canon.status
    return {
        "passed": "PASSED",
        "warning": "WARNING",
        "failed": "FAILED",
    }[status]


def _record_dto(record: CharacterDraftProposalRecord) -> CharacterDraftProposalRecordDTO:
    is_edit = record.proposal.get("mode", "NEW_CHARACTER") == "EXISTING_CHARACTER_EDIT"
    return CharacterDraftProposalRecordDTO(
        schema_version="web-character-draft-proposal-record/0.1",
        proposal_id=record.proposal_id,
        review_state=record.review_state,
        canon_status=record.canon_status,
        revision=record.revision,
        created_at=record.created_at,
        updated_at=record.updated_at,
        generation=(
            None
            if is_edit
            else CharacterGenerationProposalResponseDTO.model_validate(
                record.generation_response
            )
        ),
        proposal=CharacterDraftProposalDTO.model_validate(record.proposal),
        validation=(
            CharacterDraftProposalValidationResponseDTO.model_validate(record.validation)
            if record.validation is not None
            else None
        ),
    )


__all__ = ["CharacterDraftProposalSaveService"]
