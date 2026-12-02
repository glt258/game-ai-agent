from __future__ import annotations

from types import SimpleNamespace

import pytest

from web.errors import WebApplicationError
from web.services.combat_generation_request import CombatGenerationRequestPreparer
from web.services.combat_world import CombatWorldError


class _World:
    def __init__(self, character):
        self.character = character
        self.reads: list[str] = []

    def get_character(self, character_id: str):
        self.reads.append(character_id)
        return self.character

    def standard_skill_growth_curve(self, character_id: str | None):
        return {"source_character_id": character_id, "levels": [1, 2, 3]}


def _request_error(message: str) -> WebApplicationError:
    return WebApplicationError(
        "COMBAT_DESIGN_REQUEST_INVALID",
        message,
        status_code=422,
        stage="combat_request",
        retryable=False,
    )


def _preparer(world: _World, *, loaded_snapshots: list[dict | None] | None = None):
    snapshots = loaded_snapshots if loaded_snapshots is not None else []

    def load_snapshot(payload, **binding):
        snapshots.append({"payload": dict(payload), **binding})
        return None

    def conflict_error(message: str) -> WebApplicationError:
        return WebApplicationError("COMBAT_SKILLKIT_CONFLICT", message, status_code=409)

    def world_error(error: CombatWorldError) -> WebApplicationError:
        return WebApplicationError("COMBAT_WORLD_RESOURCE_ERROR", str(error), status_code=422)

    return CombatGenerationRequestPreparer(
        world=world,
        read_private_profile_document=lambda _character_id: {"status": "UNAVAILABLE"},
        load_authoring_draft_snapshot=load_snapshot,
        validate_kit=lambda value: value,
        conflict_error=conflict_error,
        world_error=world_error,
    ), snapshots


def test_invalid_request_is_rejected_before_reading_character_context() -> None:
    world = _World(character=None)
    preparer, _ = _preparer(world)

    with pytest.raises(WebApplicationError) as raised:
        preparer.prepare({"character_id": "character-a", "brief": "  ", "scope": ["all"]})

    assert raised.value.code == "COMBAT_DESIGN_REQUEST_INVALID"
    assert world.reads == []


def test_request_preparation_bounds_context_and_carries_the_growth_snapshot() -> None:
    character = SimpleNamespace(
        kit={"character_id": "character-a", "source_world": "local_canon"},
        context={
            "summary": "Source summary",
            "personality": {"temperament": "patient"},
            "unapproved_private_notes": "must not enter the Run snapshot",
        },
        source_fingerprint="source-fingerprint",
        display_name="Synthetic Combatant",
    )
    world = _World(character)
    preparer, snapshots = _preparer(world)

    prepared = preparer.prepare({
        "character_id": "character-a",
        "brief": "  design a test skill  ",
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
    })

    assert world.reads == ["character-a"]
    assert prepared["brief"] == "design a test skill"
    assert prepared["source_fingerprint"] == "source-fingerprint"
    assert prepared["current_kit"]["_numeric_growth_curve_snapshot"] == {
        "source_character_id": "character-a",
        "levels": [1, 2, 3],
    }
    context = prepared["character_context"]
    assert context["summary"] == "Source summary"
    assert "unapproved_private_notes" not in context
    assert context["_combat_designer_context_budget"] == {
        "omitted_sections": [],
        "truncated_sections": [],
    }
    assert context["_combat_designer_private_profile_document"] == {"status": "UNAVAILABLE"}
    assert len(snapshots) == 1
    assert snapshots[0]["brief"] == "design a test skill"
    assert snapshots[0]["allow_unsaved_brief"] is False
