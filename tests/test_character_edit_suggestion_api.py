from __future__ import annotations

import time
from typing import Any

from fastapi.testclient import TestClient

from agents import resolve_provider_route
from agents.models import ModelTurn
from web.app import create_app
from web.services.llm_provider_settings import ResolvedLiveProviderConfiguration
from web.services.character_generation_v2_production import (
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry


class FakeCanonReader:
    def get(self, entity_id: str) -> Any:
        assert entity_id == "char_test_001"
        from web.schemas.canon import CanonEntityDetailDTO

        return CanonEntityDetailDTO.model_validate(
            {
                "schema_version": "web-canon-entity/0.1",
                "entity_id": entity_id,
                "entity_type": "character",
                "name": "Synthetic Character",
                "aliases": [],
                "summary": "Synthetic edit fixture.",
                "tags": [],
                "visibility": "public",
                "source_fingerprint": "a" * 64,
                "sections": {
                    "character": {
                        "display_name": "Synthetic Character",
                        "aliases": [],
                        "occupation": "Test occupation",
                        "faction_id": None,
                        "first_impression": "Careful and observant.",
                        "combat_role": None,
                        "public_reputation": None,
                        "tags": [],
                        "profile": {
                            "id": entity_id,
                            "name": {"display_name": "Synthetic Character"},
                            "basic_profile": {"occupation": "Test occupation"},
                            "personality": {"surface_traits": ["谨慎"]},
                        },
                    }
                },
                "relationships": [],
                "provenance": [],
            }
        )


class FakeEditModel:
    def __init__(self, turn: ModelTurn | None = None) -> None:
        self.prompts = []
        self.turn = turn or ModelTurn(
            structured_output={
                "schema_version": "character_edit_proposal_v1",
                "changes": [
                    {
                        "field": "personality",
                        "value": ["谨慎", "更善于倾听"],
                    }
                ],
            },
        )

    def generate(self, prompt):
        self.prompts.append(prompt)
        return self.turn


def _edit_draft() -> dict[str, Any]:
    return {
        "draft_id": "draft_edit_fixture_001",
        "proposal_version": "character_draft_proposal_v1",
        "mode": "EXISTING_CHARACTER_EDIT",
        "generation_status": None,
        "review_status": "REVIEW_REQUIRED",
        "canon_status": "NOT_RUN",
        "name": "Synthetic Character",
        "edit_context": {
            "target_character_id": "char_test_001",
            "target_name": "Synthetic Character",
            "source_fingerprint": "a" * 64,
            "accepted_changes": {},
            "proposal_only_changes": {},
            "ai_history": [],
            "revision_history": [],
        },
    }


def test_existing_character_edit_uses_scoped_patch_contract_and_persists_result(tmp_path) -> None:
    fake_model = FakeEditModel()
    environment = {
        "NPC_LLM_PROVIDER": "deepseek",
        "NPC_LLM_MODEL": "deepseek-chat",
    }
    live_configuration = ResolvedLiveProviderConfiguration(
        route=resolve_provider_route("character_generation", environment=environment),
        api_key="test-only-key",
        source="test",
    )
    generation = build_character_generation_v2_application(
        generation_mode="live",
        environment=environment,
        model_factory=lambda **_: fake_model,
        live_provider_resolver=lambda: live_configuration,
    )
    jobs = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=5)
    app = create_app(
        generation_service=generation,
        canon_service=FakeCanonReader(),
        live_job_registry=jobs,
        database_path=tmp_path / "studio.sqlite3",
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/characters/proposals",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "proposal": _edit_draft(),
            },
        )
        assert created.status_code == 201, created.text
        proposal_id = created.json()["proposal_id"]

        accepted = client.post(
            f"/api/characters/proposals/{proposal_id}/edit-suggestions/jobs",
            json={
                "expected_revision": 1,
                "request": "让她更善于倾听，但保留谨慎。",
                "fields": ["personality"],
            },
        )
        assert accepted.status_code == 202, accepted.text
        job_id = accepted.json()["job_id"]

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = client.get(f"/api/characters/generate/jobs/{job_id}")
            assert status.status_code == 200, status.text
            if status.json()["status"] in {"SUCCEEDED", "FAILED"}:
                break
            time.sleep(0.01)

        assert status.json()["status"] == "SUCCEEDED", status.text
        assert status.json()["kind"] == "character_edit_suggestion"
        saved = client.get(f"/api/characters/proposals/{proposal_id}").json()
        assert saved["revision"] == 2
        assert saved["proposal"]["edit_context"]["target_character_id"] == "char_test_001"
        assert saved["proposal"]["edit_context"]["accepted_changes"] == {}
        history = saved["proposal"]["edit_context"]["ai_history"]
        assert len(history) == 1
        assert history[0]["suggested_changes"] == {
            "personality.surface_traits": ["谨慎", "更善于倾听"]
        }
        assert history[0]["scope"] == ["personality"]
        assert fake_model.prompts[0].response_format == "character_edit_proposal_v1"
        assert fake_model.prompts[0].max_output_tokens == 1500

    jobs.shutdown()


def test_truncated_edit_suggestion_keeps_saved_draft_and_returns_clear_category(tmp_path) -> None:
    fake_model = FakeEditModel(ModelTurn(finish_reason="length"))
    environment = {
        "NPC_LLM_PROVIDER": "deepseek",
        "NPC_LLM_MODEL": "deepseek-chat",
    }
    live_configuration = ResolvedLiveProviderConfiguration(
        route=resolve_provider_route("character_generation", environment=environment),
        api_key="test-only-key",
        source="test",
    )
    generation = build_character_generation_v2_application(
        generation_mode="live",
        environment=environment,
        model_factory=lambda **_: fake_model,
        live_provider_resolver=lambda: live_configuration,
    )
    jobs = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=5)
    app = create_app(
        generation_service=generation,
        canon_service=FakeCanonReader(),
        live_job_registry=jobs,
        database_path=tmp_path / "studio.sqlite3",
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/characters/proposals",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "proposal": _edit_draft(),
            },
        )
        proposal_id = created.json()["proposal_id"]
        accepted = client.post(
            f"/api/characters/proposals/{proposal_id}/edit-suggestions/jobs",
            json={
                "expected_revision": 1,
                "request": "让她更善于倾听。",
                "fields": ["personality"],
            },
        )
        job_id = accepted.json()["job_id"]

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = client.get(f"/api/characters/generate/jobs/{job_id}")
            if status.json()["status"] in {"SUCCEEDED", "FAILED"}:
                break
            time.sleep(0.01)

        saved = client.get(f"/api/characters/proposals/{proposal_id}").json()
        assert status.json()["status"] == "FAILED"
        assert status.json()["error"]["message"].startswith("AI 输出未完成")
        assert status.json()["error"]["details"]["failure_category"] == "truncated"
        assert status.json()["error"]["details"]["finish_reason"] == "length"
        assert saved["revision"] == 1
        assert saved["proposal"]["edit_context"]["accepted_changes"] == {}
        assert saved["proposal"]["edit_context"]["ai_history"] == []

    jobs.shutdown()
