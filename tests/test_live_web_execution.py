from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from agents.errors import AgentExecutionError
from web.app import create_app
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry

def _character_payload() -> dict[str, object]:
    return {"brief": "设计一名公共安全辅助角色。", "request_id": "live_character_job"}


def _character_client() -> TestClient:
    service = build_character_generation_v2_application(
        generation_mode="live",
        model_factory=lambda **_kwargs: OfflineCharacterGenerationV2Model(),
    )
    return TestClient(
        create_app(
            generation_service=service,
            live_job_registry=LiveJobRegistry(max_workers=1, max_in_flight=2, timeout_seconds=2, ttl_seconds=2),
        )
    )


def _wait_for_character_terminal(client: TestClient, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("character job did not reach a terminal state")


def test_character_live_job_returns_quickly_and_preserves_planner_result(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-flash")
    client = _character_client()

    response = client.post("/api/characters/generate/jobs", json=_character_payload())

    assert response.status_code == 202
    accepted = response.json()
    assert accepted["kind"] == "character_generation"
    result = _wait_for_character_terminal(client, accepted["job_id"])
    assert result["status"] == "SUCCEEDED"
    proposal = result["result"]
    assert proposal["schema_version"] == "web-character-generation-proposal/0.1"
    assert proposal["status"] == "review_required"
    assert proposal["proposal"]["draft_id"].startswith("draft_")
    assert proposal["proposal"]["review_status"] == "REVIEW_REQUIRED"


def test_character_live_job_failure_is_safe_and_unknown_job_is_explicit(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-flash")
    class ExplodingModel:
        def generate(self, _prompt):
            raise AgentExecutionError("S1E_SUPER_SECRET_TEST_VALUE Authorization: Bearer token")

    client = TestClient(
        create_app(
            generation_service=build_character_generation_v2_application(
                generation_mode="live",
                model_factory=lambda **_kwargs: ExplodingModel(),
            ),
            live_job_registry=LiveJobRegistry(max_workers=1, max_in_flight=2, timeout_seconds=2, ttl_seconds=2),
        )
    )

    response = client.post("/api/characters/generate/jobs", json=_character_payload())
    assert response.status_code == 202
    accepted = response.json()
    failed = _wait_for_character_terminal(client, accepted["job_id"])
    assert failed["status"] == "FAILED"
    assert failed["error"]["code"] in {"GENERATION_NOT_COMPLETED", "LIVE_EXECUTION_FAILED"}
    assert "S1E_SUPER_SECRET_TEST_VALUE" not in json.dumps(failed)
    unknown = client.get("/api/characters/generate/jobs/not-a-real-job")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "LIVE_JOB_NOT_FOUND"


def test_web_live_provider_default_matches_the_benchmark_timeout_baseline(monkeypatch) -> None:
    monkeypatch.delenv("NPC_LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("NPC_LLM_MAX_RETRIES", raising=False)
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-flash")
    monkeypatch.setattr(
        "agents.openai_provider.OpenAIChatClient",
        lambda **_kwargs: object(),
    )

    from character_intelligence.hybrid_ir.runner import live_hybrid_provider_from_environment

    provider = live_hybrid_provider_from_environment()

    assert provider._timeout_seconds == 60  # noqa: SLF001 - config seam assertion
    assert provider.max_transport_retries == 0
