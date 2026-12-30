from __future__ import annotations

import json
import threading
import time

import pytest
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


def _character_client(registry: LiveJobRegistry | None = None, model_factory=None) -> TestClient:
    service = build_character_generation_v2_application(
        generation_mode="live",
        model_factory=model_factory or (lambda **_kwargs: OfflineCharacterGenerationV2Model()),
    )
    return TestClient(
        create_app(
            generation_service=service,
            live_job_registry=registry
            or LiveJobRegistry(max_workers=1, max_in_flight=2, timeout_seconds=2, ttl_seconds=2),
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


def test_character_live_job_accepts_a_bounded_600_second_budget(monkeypatch) -> None:
    monkeypatch.setenv("NPC_WEB_LIVE_JOB_TIMEOUT_SECONDS", "600")
    registry = LiveJobRegistry.from_environment()
    try:
        assert registry.timeout_seconds == 600.0
    finally:
        registry.shutdown()


def test_character_live_job_rejects_budget_above_600_seconds(monkeypatch) -> None:
    monkeypatch.setenv("NPC_WEB_LIVE_JOB_TIMEOUT_SECONDS", "601")
    with pytest.raises(ValueError, match="outside its bounded range"):
        LiveJobRegistry.from_environment()


def test_character_live_job_returns_quickly_and_preserves_planner_result(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-v4-pro")
    client = _character_client()

    response = client.post("/api/characters/generate/jobs", json=_character_payload())

    assert response.status_code == 202
    accepted = response.json()
    assert accepted["kind"] == "character_generation"
    assert accepted["schema_version"] == "web-live-job/0.2"
    result = _wait_for_character_terminal(client, accepted["job_id"])
    assert result["status"] == "SUCCEEDED"
    assert result["result"]["schema_version"] == "web-character-generation-proposal/0.1"
    assert result["result"]["status"] == "review_required"
    assert result["result"]["proposal"]["draft_id"].startswith("draft_")
    assert result["result"]["proposal"]["review_status"] == "REVIEW_REQUIRED"


def test_character_live_job_failure_is_safe_and_unknown_job_is_explicit(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-v4-pro")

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


def test_character_live_job_exposes_the_current_generation_phase(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-v4-pro")
    started = threading.Event()
    release = threading.Event()

    class _BlockingOfflineModel(OfflineCharacterGenerationV2Model):
        def generate(self, prompt):
            if prompt.response_format == "character_concept_search":
                started.set()
                if not release.wait(1):
                    raise AssertionError("synthetic phase wait was not released")
            return super().generate(prompt)

    model = _BlockingOfflineModel()
    client = _character_client(model_factory=lambda **_kwargs: model)
    submitted = client.post("/api/characters/generate/jobs", json=_character_payload())
    assert submitted.status_code == 202
    job_id = submitted.json()["job_id"]
    assert started.wait(1)

    running = client.get(f"/api/characters/generate/jobs/{job_id}")
    assert running.status_code == 200
    assert running.json()["status"] == "RUNNING"
    assert running.json()["current_phase"] == "concept_search"

    release.set()
    terminal = _wait_for_character_terminal(client, job_id)
    assert terminal["status"] == "SUCCEEDED"
