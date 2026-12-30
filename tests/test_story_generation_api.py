"""API contract tests for Local Studio 3-stage Story Generation V1 endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from story_generation.presets import PRESET_BRIEFS
from story_generation.workflow import DeterministicStoryGenerationModel
from web.app import create_app
from web.services.llm_provider_settings import (
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
)
from web.services.story_generation import StoryGenerationWebApplication


def _isolated_provider_settings(tmp_path: Path) -> LLMProviderSettingsService:
    store = LocalLLMProviderSettingsStore(
        path=tmp_path / "empty-settings" / "llm-provider-settings.json"
    )
    return LLMProviderSettingsService(store=store, environment={})


def test_story_generation_meta_and_offline_three_stage_roundtrip_saves_to_drafts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)
    monkeypatch.delenv("GAME_AI_AGENT_DB_WATERMARK_PATH", raising=False)
    db_path = tmp_path / "studio-story-gen.db"
    settings = _isolated_provider_settings(tmp_path)

    app = create_app(database_path=db_path, llm_provider_settings=settings)
    with TestClient(app) as client:
        meta_res = client.get("/api/story-generation/meta")
        assert meta_res.status_code == 200
        meta = meta_res.json()
        assert len(meta["characters"]) >= 5
        assert len(meta["factions"]) >= 5
        assert "新河区" in meta["districts"]
        assert len(meta["presets"]) >= 2
        assert meta["provider_status"]["configured"] is False

        brief = dict(PRESET_BRIEFS["premiere_rescue"])
        brief["target_scene_count"] = 2

        # Live mode must fail closed when no provider is configured (never downgrade to offline).
        unconfigured_live = client.post(
            "/api/story-generation/concepts",
            json={"brief": brief, "mode": "live"},
        )
        assert unconfigured_live.status_code == 503
        assert unconfigured_live.json()["error"]["code"] == "LLM_PROVIDER_CONFIGURATION_MISSING"

        # Stage 1: 3 directions (offline).
        concepts_res = client.post(
            "/api/story-generation/concepts",
            json={"brief": brief, "mode": "offline"},
        )
        assert concepts_res.status_code == 200
        concepts_body = concepts_res.json()
        assert concepts_body["canon_status"] == "non_canon_draft"
        assert len(concepts_body["concept_search"]["concepts"]) == 3
        chosen = concepts_body["concept_search"]["concepts"][1]

        # Stage 2: frozen blueprint.
        bp_res = client.post(
            "/api/story-generation/blueprint",
            json={
                "brief": brief,
                "selected_concept": chosen,
                "human_feedback": "第二场把对峙节奏压得更紧。",
                "mode": "offline",
            },
        )
        assert bp_res.status_code == 200
        bp_body = bp_res.json()
        blueprint = bp_body["blueprint"]
        assert blueprint["source_concept_id"] == chosen["concept_id"]
        assert len(blueprint["scenes"]) == 2
        assert blueprint["anomaly_mechanic"] is not None

        # Stage 3: generate scene-by-scene with continuity handoff.
        scenes_payload = []
        prior_handoff: str | None = None
        for scene in blueprint["scenes"]:
            scene_res = client.post(
                "/api/story-generation/scene",
                json={
                    "brief": brief,
                    "blueprint": blueprint,
                    "scene_id": scene["scene_id"],
                    "prior_handoff": prior_handoff,
                    "mode": "offline",
                },
            )
            assert scene_res.status_code == 200
            scene_body = scene_res.json()
            prior_handoff = scene_body["scene_script"]["continuity_handoff"]
            scenes_payload.append(
                {
                    "id": scene["scene_id"],
                    "title": scene_body["scene_script"]["title"],
                    "objective": scene_body["scene_script"]["objective"],
                    "script": scene_body["rendered_script"],
                }
            )

        # Saving the assembled output into Studio /api/story-drafts succeeds cleanly.
        save_res = client.post(
            "/api/story-drafts",
            json={
                "draft": {
                    "title": blueprint["title"],
                    "brief": blueprint["logline"],
                    "reference_ids": bp_body["reference_ids"],
                    "scenes": scenes_payload,
                }
            },
        )
        assert save_res.status_code == 201
        saved = save_res.json()
        assert saved["revision"] == 1
        assert saved["title"] == blueprint["title"]
        assert len(saved["draft"]["scenes"]) == 2


def test_story_generation_rejects_non_loopback_and_supports_injected_live_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GAME_AI_AGENT_DB_FILE_IDENTITY", raising=False)
    monkeypatch.delenv("GAME_AI_AGENT_DB_WATERMARK_PATH", raising=False)
    db_path = tmp_path / "studio-story-live.db"

    app = create_app(database_path=db_path, llm_provider_settings=_isolated_provider_settings(tmp_path))
    app.state.story_generation = StoryGenerationWebApplication(
        provider_settings=_isolated_provider_settings(tmp_path),
        live_model_factory=DeterministicStoryGenerationModel,
    )

    with TestClient(app, client=("203.0.113.10", 50000)) as remote_client:
        blocked = remote_client.get("/api/story-generation/meta")
        assert blocked.status_code == 403

    with TestClient(app) as local_client:
        meta = local_client.get("/api/story-generation/meta").json()
        assert meta["provider_status"]["configured"] is True

        brief = dict(PRESET_BRIEFS["nanzhan_audit"])
        res = local_client.post(
            "/api/story-generation/concepts",
            json={"brief": brief, "mode": "live"},
        )
        assert res.status_code == 200
        assert res.json()["mode"] == "live"
        assert len(res.json()["concept_search"]["concepts"]) == 3
