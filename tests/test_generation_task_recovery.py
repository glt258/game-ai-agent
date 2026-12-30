from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.errors import WebApplicationError
from web.schemas.character_proposals import CharacterDraftProposalSaveRequestDTO
from web.schemas.characters import (
    CharacterDraftProposalDTO,
    CharacterGenerationProposalResponseDTO,
    CharacterGenerationRequestDTO,
)
from web.schemas.common import ModelUsageSummaryDTO
from web.services.character_draft_proposals import CharacterDraftProposalSaveService
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry


def _character_client(model_factory=None, registry=None) -> TestClient:
    service = build_character_generation_v2_application(
        generation_mode="live",
        model_factory=model_factory or (lambda **_kwargs: OfflineCharacterGenerationV2Model()),
    )
    return TestClient(
        create_app(
            generation_service=service,
            live_job_registry=registry or LiveJobRegistry(max_workers=1, max_in_flight=2, timeout_seconds=5),
        )
    )


def _wait_for_terminal(client: TestClient, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return body
        time.sleep(0.01)
    raise AssertionError("character job did not reach a terminal state")


def test_character_job_submission_is_idempotent_by_request_id(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-v4-flash")

    class CountingModel(OfflineCharacterGenerationV2Model):
        calls = 0

        def generate(self, prompt):
            type(self).calls += 1
            return super().generate(prompt)

    client = _character_client(model_factory=lambda **_kwargs: CountingModel())
    payload = {"brief": "设计一名公共安全辅助角色。", "request_id": "idempotent-character-task"}
    first = client.post("/api/characters/generate/jobs", json=payload)
    assert first.status_code == 202
    first_job_id = first.json()["job_id"]
    assert first_job_id == "idempotent-character-task"
    terminal = _wait_for_terminal(client, first_job_id)
    assert terminal["status"] == "SUCCEEDED"
    calls_after_first = CountingModel.calls

    second = client.post("/api/characters/generate/jobs", json=payload)
    assert second.status_code == 202
    assert second.json()["job_id"] == first_job_id
    time.sleep(0.05)
    assert CountingModel.calls == calls_after_first
    assert client.get(f"/api/characters/generate/jobs/{first_job_id}").json()["status"] == "SUCCEEDED"


def test_character_live_job_can_be_cancelled_explicitly_without_late_result(monkeypatch) -> None:
    monkeypatch.setenv("NPC_LLM_API_KEY", "test-only-placeholder")
    monkeypatch.setenv("NPC_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("NPC_LLM_MODEL", "deepseek-v4-flash")
    started = threading.Event()
    release = threading.Event()

    class BlockingModel(OfflineCharacterGenerationV2Model):
        def generate(self, prompt):
            if prompt.response_format == "character_concept_search":
                started.set()
                if not release.wait(2):
                    raise AssertionError("synthetic cancellation wait was not released")
            return super().generate(prompt)

    model = BlockingModel()
    client = _character_client(model_factory=lambda **_kwargs: model)
    submitted = client.post(
        "/api/characters/generate/jobs",
        json={"brief": "设计一名可取消的合成角色。", "request_id": "cancellable-character-task"},
    )
    assert submitted.status_code == 202
    job_id = submitted.json()["job_id"]
    assert started.wait(1)
    running = client.get(f"/api/characters/generate/jobs/{job_id}")
    assert running.status_code == 200
    assert running.json()["status"] == "RUNNING"
    assert running.json()["current_phase"] == "concept_search"
    cancelled = client.post(f"/api/characters/generate/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["result"] is None
    release.set()
    time.sleep(0.05)
    final = client.get(f"/api/characters/generate/jobs/{job_id}")
    assert final.status_code == 200
    assert final.json()["status"] == "CANCELLED"
    assert final.json()["result"] is None


def test_proposal_auto_save_is_idempotent_for_one_generation_request(tmp_path) -> None:
    service = CharacterDraftProposalSaveService(tmp_path / "studio.sqlite3", validation_service=None)
    request = CharacterGenerationRequestDTO(
        brief="合成自动保存任务。",
        request_id="proposal-idempotency-task",
    )
    proposal = CharacterDraftProposalDTO(
        draft_id="draft_idempotent_001",
        proposal_version="character_draft_proposal_v1",
        generation_status="GENERATED_DRAFT",
        review_status="REVIEW_REQUIRED",
        canon_status="NOT_RUN",
    )
    generation = CharacterGenerationProposalResponseDTO(
        schema_version="web-character-generation-proposal/0.1",
        status="review_required",
        request=request,
        proposal=proposal,
        plan=None,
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
    payload = CharacterDraftProposalSaveRequestDTO(
        schema_version="web-character-draft-proposal-save/0.1",
        generation=generation,
        proposal=proposal,
    )
    first = service.create(payload)
    second = service.create(payload)
    assert first.proposal_id == second.proposal_id
    listed = service.list()
    assert listed.total == 1
    assert listed.proposals[0].proposal_id == first.proposal_id
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert len(unit.character_draft_proposals.list_summaries()) == 1


def test_live_job_registry_deduplicates_job_id_and_rejects_kind_conflict() -> None:
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=2)
    work_calls = 0

    def work():
        nonlocal work_calls
        work_calls += 1
        return "done"

    try:
        first = registry.submit(kind="character_generation", provider="fake", model="fake", work=work, job_id="stable-job")
        second = registry.submit(kind="character_generation", provider="fake", model="fake", work=work, job_id="stable-job")
        assert first.job_id == second.job_id == "stable-job"
        with pytest.raises(WebApplicationError) as conflict:
            registry.submit(
                kind="character_edit_suggestion",
                provider="fake",
                model="fake",
                work=work,
                job_id="stable-job",
            )
        assert conflict.value.code == "LIVE_JOB_ID_CONFLICT"
        time.sleep(0.05)
        assert work_calls <= 1
    finally:
        registry.shutdown()


def test_skill_generation_client_request_id_is_idempotent(tmp_path) -> None:
    from test_combat_designer_staged_generation import BRIEF, CHARACTER_ID, FakeProvider, _service

    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    payload = {
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "client_request_id": "a" * 32,
    }
    try:
        first = service.start_ai_generation(payload)
        second = service.start_ai_generation(payload)
        assert first["run_id"] == second["run_id"] == "a" * 32
        with pytest.raises(WebApplicationError):
            service.start_ai_generation({**payload, "brief": BRIEF + " 不同内容。"})
    finally:
        service.shutdown()
