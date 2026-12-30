from __future__ import annotations

import sqlite3
import time

import pytest

from persistence import PersistenceUnitOfWork
from persistence.errors import CharacterDraftProposalRevisionConflictError
from persistence.sqlite_safety import create_database_watermark, verify_database_watermark
from web.schemas.character_proposals import CharacterDraftProposalSaveRequestDTO
from web.schemas.characters import (
    CharacterDraftProposalDTO,
    CharacterGenerationProposalResponseDTO,
    CharacterGenerationRequestDTO,
    ConceptCandidateDTO,
    ConceptSelectionDTO,
)
from web.schemas.common import ModelUsageSummaryDTO
from web.services.character_draft_proposals import CharacterDraftProposalSaveService


def _generation(
    *,
    brief: str = "Synthetic request.",
    concept_ids: tuple[str, ...] = (),
    selected_concept_id: str | None = None,
) -> dict[str, object]:
    generation: dict[str, object] = {
        "schema_version": "web-character-generation-proposal/0.1",
        "status": "review_required",
        "request": {"brief": brief},
        "proposal": {
            "proposal_version": "character_draft_proposal_v1",
            "draft_id": "draft_synthetic_001",
            "name": "Synthetic original",
        },
    }
    if concept_ids:
        generation["concept_candidates"] = [
            {"concept_id": concept_id} for concept_id in concept_ids
        ]
        if selected_concept_id is not None:
            generation["concept_selection"] = {
                "selected_concept_id": selected_concept_id
            }
    return generation


def _proposal(name: str) -> dict[str, object]:
    return {
        "proposal_version": "character_draft_proposal_v1",
        "draft_id": "draft_synthetic_001",
        "name": name,
    }


def _saved_generation(
    *,
    selected_concept_id: str,
    draft_id: str,
) -> CharacterGenerationProposalResponseDTO:
    candidates = [
        ConceptCandidateDTO(
            concept_id=concept_id,
            one_line_identity=f"Synthetic direction {concept_id}.",
            dramatic_axis="A synthetic conflict provides the direction.",
            character_contradiction="A synthetic tension keeps the direction distinct.",
            player_hook="A concrete synthetic scene invites the player in.",
            relationship_axis="A synthetic relationship creates social friction.",
            gameplay_fantasy="A synthetic action fantasy defines the role.",
            visual_anchor="A synthetic visual anchor sets the silhouette.",
            differentiation_basis=["The synthetic source differs from the alternatives."],
            major_risk="The direction may become generic without more detail.",
        )
        for concept_id in ("concept_a", "concept_b", "concept_c")
    ]
    request = CharacterGenerationRequestDTO(
        brief="Synthetic batch request.",
        request_id=f"request_{draft_id}",
        concept_candidates=candidates,
    )
    proposal = CharacterDraftProposalDTO(
        draft_id=draft_id,
        proposal_version="character_draft_proposal_v1",
        generation_status="GENERATED_DRAFT",
        review_status="REVIEW_REQUIRED",
        canon_status="NOT_RUN",
    )
    return CharacterGenerationProposalResponseDTO(
        schema_version="web-character-generation-proposal/0.1",
        status="review_required",
        request=request,
        proposal=proposal,
        plan=None,
        concept_candidates=candidates,
        concept_selection=ConceptSelectionDTO(
            selected_concept_id=selected_concept_id,
            selection_reasons=["Synthetic fixture selection."],
        ),
        validators=[],
        model_invocations=[],
        usage_summary=ModelUsageSummaryDTO(
            invocation_count=0,
            reported_usage_count=0,
            complete=True,
        ),
        pipeline=[],
        audit={},
    )


def test_saved_proposal_keeps_original_and_edited_content_across_reopen(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"

    with PersistenceUnitOfWork(database_path) as unit:
        generated = _generation()
        generated["audit"] = {"naming_design": {"candidates": [
            {"name": "Synthetic original"}, {"name": "Human edit"},
        ]}}
        record = unit.character_draft_proposals.create(
            generated,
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
        assert record.generation_response["audit"] == generated["audit"]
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


def test_recent_concepts_compare_distinct_batches_without_edit_text_or_other_briefs(tmp_path) -> None:
    with PersistenceUnitOfWork(tmp_path / "history.sqlite3") as unit:
        repository = unit.character_draft_proposals
        for batch, brief in (("a", "same"), ("b", "same"), ("b", "same"), ("c", "other")):
            generation = _generation(brief=brief, concept_ids=("one", "two", "three"))
            generation["concept_batch_id"] = batch
            for seed in generation["concept_candidates"]:
                seed.update(one_line_identity=batch, differentiation_basis=["成长选择"], player_hook="private")
            repository.create(generation, _proposal("private"), review_state="REVIEW_REQUIRED", canon_status="NOT_RUN")
            time.sleep(0.002)
        assert repository.recent_concept_batches("same") == (("b / 成长选择",) * 3, ("a / 成长选择",) * 3)
        assert repository.recent_concept_batches("other brief") == ()


def test_sibling_mapping_matches_saved_batch_and_uses_latest_proposal_per_concept(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"
    candidates = ("concept_a", "concept_b", "concept_c")

    with PersistenceUnitOfWork(database_path) as unit:
        repository = unit.character_draft_proposals
        current = repository.create(
            _generation(concept_ids=candidates, selected_concept_id="concept_a"),
            _proposal("Current direction"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        time.sleep(0.002)
        older_b = repository.create(
            _generation(concept_ids=candidates, selected_concept_id="concept_b"),
            _proposal("Older B direction"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        time.sleep(0.002)
        latest_b = repository.create(
            _generation(concept_ids=candidates, selected_concept_id="concept_b"),
            _proposal("Latest B direction"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        time.sleep(0.002)
        latest_c = repository.create(
            _generation(concept_ids=candidates, selected_concept_id="concept_c"),
            _proposal("C direction"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        repository.create(
            _generation(brief="Different request.", concept_ids=candidates, selected_concept_id="concept_c"),
            _proposal("Different brief"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )
        repository.create(
            _generation(concept_ids=("other_a", "other_b", "other_c"), selected_concept_id="other_a"),
            _proposal("Different candidates"),
            review_state="REVIEW_REQUIRED",
            canon_status="NOT_RUN",
        )

        siblings = repository.sibling_proposals_by_concept_id(current.proposal_id)

    assert siblings == {
        "concept_b": latest_b.proposal_id,
        "concept_c": latest_c.proposal_id,
    }
    assert siblings["concept_b"] != older_b.proposal_id


@pytest.mark.parametrize("batch_id", [None, "batch_test-1"])
def test_open_and_first_save_return_saved_sibling_direction_ids(tmp_path, batch_id) -> None:
    database_path = tmp_path / "studio.sqlite3"
    service = CharacterDraftProposalSaveService(database_path, validation_service=None)

    first_generation = _saved_generation(
        selected_concept_id="concept_a",
        draft_id="draft_synthetic_a",
    ).model_copy(update={"concept_batch_id": batch_id})
    first = service.create(
        CharacterDraftProposalSaveRequestDTO(
            schema_version="web-character-draft-proposal-save/0.1",
            generation=first_generation,
            proposal=first_generation.proposal,
        )
    )
    assert first.sibling_proposals_by_concept_id == {}

    second_generation = _saved_generation(
        selected_concept_id="concept_b",
        draft_id="draft_synthetic_b",
    ).model_copy(update={"concept_batch_id": batch_id})
    second = service.create(
        CharacterDraftProposalSaveRequestDTO(
            schema_version="web-character-draft-proposal-save/0.1",
            generation=second_generation,
            proposal=second_generation.proposal,
        )
    )
    assert second.sibling_proposals_by_concept_id == {
        "concept_a": first.proposal_id,
    }

    reopened = service.open(first.proposal_id)
    assert reopened.generation.concept_batch_id == batch_id
    assert reopened.sibling_proposals_by_concept_id == {
        "concept_b": second.proposal_id,
    }


def _save_direction(unit, batch_id: str | None, concept_id: str):
    generation = _generation(
        concept_ids=("concept_001", "concept_002", "concept_003"),
        selected_concept_id=concept_id,
    )
    if batch_id is not None:
        generation["concept_batch_id"] = batch_id
    return unit.character_draft_proposals.create(
        generation, _proposal(concept_id), review_state="REVIEW_REQUIRED", canon_status="NOT_RUN",
    )


def test_indexed_lookup_isolates_identical_batches_and_skips_unrelated_json(tmp_path) -> None:
    with PersistenceUnitOfWork(tmp_path / "batches.sqlite3") as unit:
        first = _save_direction(unit, "batch_A", "concept_001")
        older = _save_direction(unit, "batch_A", "concept_002")
        second = _save_direction(unit, "batch_A", "concept_002")
        other = _save_direction(unit, "batch_B", "concept_002")
        legacy = _save_direction(unit, None, "concept_001")
        legacy_sibling = _save_direction(unit, None, "concept_003")
        unit.connection.execute(
            "UPDATE character_draft_proposals SET updated_at = '2000-01-01' WHERE proposal_id = ?",
            (older.proposal_id,),
        )
        lookup = unit.character_draft_proposals.sibling_proposals_by_concept_id
        assert lookup(other.proposal_id) == {}
        assert lookup(legacy.proposal_id) == {"concept_003": legacy_sibling.proposal_id}

        # A scan decoding even one unrelated row would fail on this synthetic corruption.
        unit.connection.execute(
            "UPDATE character_draft_proposals SET generation_response_json = 'invalid' "
            "WHERE concept_batch_id IS NULL OR concept_batch_id = 'batch_B'"
        )
        statements = []
        unit.connection.set_trace_callback(statements.append)
        assert lookup(first.proposal_id) == {"concept_002": second.proposal_id}
        unit.connection.set_trace_callback(None)
        query = next(sql for sql in statements if "WHERE concept_batch_id =" in sql)
        plan = unit.connection.execute("EXPLAIN QUERY PLAN " + query).fetchall()
        assert any("SEARCH" in row[3] and "character_draft_proposals_by_batch" in row[3] for row in plan)


def _old_proposal_database(path):
    with PersistenceUnitOfWork(path) as unit:
        first = _save_direction(unit, None, "concept_001")
        second = _save_direction(unit, None, "concept_002")
    with sqlite3.connect(path) as connection:
        connection.execute("DROP INDEX character_draft_proposals_by_batch")
        connection.execute("ALTER TABLE character_draft_proposals DROP COLUMN concept_batch_id")
    connection.close()
    return first, second


def test_existing_v11_proposals_upgrade_idempotently_without_rewriting_records(tmp_path) -> None:
    path = tmp_path / "old.sqlite3"
    first, second = _old_proposal_database(path)
    for _ in range(2):
        with PersistenceUnitOfWork(path) as unit:
            columns = unit.connection.execute("PRAGMA table_info(character_draft_proposals)")
            assert [(c[2], c[3]) for c in columns if c[1] == "concept_batch_id"] == [("TEXT", 0)]
            index = unit.connection.execute("PRAGMA index_xinfo(character_draft_proposals_by_batch)")
            assert [(row[2], row[3]) for row in index if row[5]] == [
                ("concept_batch_id", 0), ("updated_at", 1), ("proposal_id", 0)
            ]
            assert unit.character_draft_proposals.get(first.proposal_id) == first
            assert unit.character_draft_proposals.get(second.proposal_id) == second
            assert unit.character_draft_proposals.sibling_proposals_by_concept_id(first.proposal_id) == {
                "concept_002": second.proposal_id,
            }


def test_watermarked_legacy_read_is_unchanged_and_first_insert_upgrades_atomically(tmp_path, monkeypatch) -> None:
    path = tmp_path / "protected.sqlite3"
    first, second = _old_proposal_database(path)
    watermark = tmp_path / "control" / "checkpoint.json"
    before = create_database_watermark(path, watermark, purpose="ISOLATED_TEST")
    monkeypatch.setenv("GAME_AI_AGENT_DB_WATERMARK_PATH", str(watermark))
    with PersistenceUnitOfWork(path) as unit:
        assert unit.character_draft_proposals.sibling_proposals_by_concept_id(first.proposal_id) == {
            "concept_002": second.proposal_id,
        }
    assert verify_database_watermark(path, watermark) == before
    with PersistenceUnitOfWork(path) as unit:
        _save_direction(unit, "batch_rollback", "concept_001")
        unit.rollback()
    assert verify_database_watermark(path, watermark) == before
    with PersistenceUnitOfWork(path) as unit:
        new = _save_direction(unit, "batch_new", "concept_002")
    assert verify_database_watermark(path, watermark)["generation"] == before["generation"] + 1
    with PersistenceUnitOfWork(path) as unit:
        assert unit.character_draft_proposals.sibling_proposals_by_concept_id(new.proposal_id) == {}
        assert unit.character_draft_proposals.get(first.proposal_id) == first
