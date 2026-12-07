from __future__ import annotations

import pytest

from persistence import PersistenceUnitOfWork
from persistence.errors import CharacterDraftProposalRevisionConflictError


def _generation() -> dict[str, object]:
    return {
        "schema_version": "web-character-generation-proposal/0.1",
        "status": "review_required",
        "request": {"brief": "Synthetic request."},
        "proposal": {
            "proposal_version": "character_draft_proposal_v1",
            "draft_id": "draft_synthetic_001",
            "name": "Synthetic original",
        },
    }


def _proposal(name: str) -> dict[str, object]:
    return {
        "proposal_version": "character_draft_proposal_v1",
        "draft_id": "draft_synthetic_001",
        "name": name,
    }


def test_saved_proposal_keeps_original_and_edited_content_across_reopen(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"

    with PersistenceUnitOfWork(database_path) as unit:
        record = unit.character_draft_proposals.create(
            _generation(),
            _proposal("Human edit"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        proposal_id = record.proposal_id
        assert unit.characters.list_summaries() == ()

    with PersistenceUnitOfWork(database_path) as reopened:
        record = reopened.character_draft_proposals.get(proposal_id)
        assert record.generation_response["proposal"]["name"] == "Synthetic original"
        assert record.proposal["name"] == "Human edit"
        assert record.validation is None
        assert record.review_state == "REVIEW_REQUIRED"
        assert record.canon_status == "NOT_RUN"


def test_saved_proposal_validation_and_optimistic_revision_survive_reopen(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"
    validation = {
        "schema_version": "web-character-draft-proposal-validation/0.1",
        "status": "VALIDATED",
        "missing_fields": [],
        "draft": {"draft_id": "draft_synthetic_001"},
        "validation": None,
    }

    with PersistenceUnitOfWork(database_path) as unit:
        record = unit.character_draft_proposals.create(
            _generation(),
            _proposal("Before review"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        proposal_id = record.proposal_id
        updated = unit.character_draft_proposals.replace_proposal(
            proposal_id,
            record.revision,
            _proposal("Edited before review"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        validated = unit.character_draft_proposals.save_validation(
            proposal_id,
            updated.revision,
            _proposal("Edited before review"),
            validation,
            review_state="VALIDATED",
            canon_status="PASSED",
        )

    with PersistenceUnitOfWork(database_path) as reopened:
        record = reopened.character_draft_proposals.get(proposal_id)
        assert record.review_state == "VALIDATED"
        assert record.canon_status == "PASSED"
        assert record.validation == validation
        assert record.proposal["name"] == "Edited before review"
        with pytest.raises(CharacterDraftProposalRevisionConflictError):
            reopened.character_draft_proposals.replace_proposal(
                proposal_id,
                validated.revision - 1,
                _proposal("stale edit"),
                review_state="REVIEW_REQUIRED",
                canon_status="NOT_RUN",
            )
