from __future__ import annotations

from collections.abc import Mapping

import pytest

from agents.evaluation.models import EvaluationOutcome
from agents.provider_profiles import PROVIDER_PROFILES, ProviderRoute
from web.errors import WebApplicationError
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.character_generation_v2_production import (
    CharacterGenerationRoute,
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobSnapshot
from web.services.llm_provider_settings import ResolvedLiveProviderConfiguration


class _QueuedOnlyLiveJobRegistry:
    """Accept jobs for HTTP contract tests without running their work callback."""

    def __init__(self) -> None:
        self.snapshot: LiveJobSnapshot | None = None
        self.work_callback = None

    def submit(self, *, kind, provider, model, work) -> LiveJobSnapshot:
        self.work_callback = work
        self.snapshot = LiveJobSnapshot(
            job_id="queued-contract-test-job",
            kind=kind,
            status="PENDING",
            provider=provider,
            model=model,
            poll_after_ms=1000,
            elapsed_ms=0.0,
        )
        return self.snapshot

    def get(self, job_id: str) -> LiveJobSnapshot:
        if self.snapshot is not None and job_id == self.snapshot.job_id:
            return self.snapshot
        raise WebApplicationError(
            "LIVE_JOB_NOT_FOUND",
            "The live execution job was not found or has expired.",
            status_code=404,
            stage="live_execution",
            retryable=False,
        )

    def shutdown(self) -> None:
        return None


class _InvalidConstraintOutputModel(OfflineCharacterGenerationV2Model):
    def __init__(self, field_name: str, value: object) -> None:
        self.field_name = field_name
        self.value = value

    def _draft_output(self, prompt) -> Mapping[str, object]:
        output = dict(super()._draft_output(prompt))
        if prompt.response_format == "character_draft":
            output[self.field_name] = self.value
        return output


class _ForbiddenPatternOutputModel(OfflineCharacterGenerationV2Model):
    def _draft_output(self, prompt) -> Mapping[str, object]:
        output = dict(super()._draft_output(prompt))
        if prompt.response_format == "character_draft":
            output["background"] = "她是秘密政府机构的特工。"
        return output


class _AuthoringGuidelineCaptureModel(OfflineCharacterGenerationV2Model):
    def __init__(self) -> None:
        self.generation_prompt = None

    def generate(self, prompt):
        if prompt.response_format == "character_draft":
            self.generation_prompt = prompt
        return super().generate(prompt)


def test_offline_application_runs_one_complete_v2_production_workflow() -> None:
    application = build_character_generation_v2_application(generation_mode="offline")
    request = CharacterGenerationRequestDTO(
        brief="Create a female support character named Alice.",
        request_id="production_v2_test_001",
    )

    result = application.generate(request)

    assert result.route is CharacterGenerationRoute.CHARACTER_GENERATION_V2
    assert result.generator_result.status.value == "COMPLETED"
    assert result.authoring.final_draft.name == "Alice"
    assert result.authoring.final_draft.gender == "女性"
    assert result.naming_design is not None
    assert result.naming_design.owner.value == "USER_SPECIFIED"
    assert result.authoring.final_check.status.value == "pass"
    assert result.evaluation.outcome is EvaluationOutcome.PASS
    assert result.workflow_audit is not None
    assert result.workflow_audit.spec_id
    assert result.call_accounting is not None
    assert result.call_accounting.concept_search == 1
    assert result.call_accounting.selector == 1
    assert result.call_accounting.planner == 1
    assert result.call_accounting.generation == 1
    assert result.call_accounting.structural_recovery == 0
    assert result.call_accounting.canon_checks == 1
    assert result.call_accounting.repair == 0
    assert result.call_accounting.evaluation == 1


def test_production_v2_injects_authoring_guideline_outside_canon_evidence() -> None:
    model = _AuthoringGuidelineCaptureModel()
    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: model,
        generation_mode="offline",
    )

    result = application.generate(
        CharacterGenerationRequestDTO(
            brief="Create a female support character named Alice.",
            request_id="production_v2_authoring_guideline_001",
        )
    )

    prompt = model.generation_prompt
    assert result.generator_result.status.value == "COMPLETED"
    assert prompt is not None
    assert "AUTHORING-GUIDELINE-001" in prompt.system_contract
    assert "不自动成为世界内部事实或新增硬规则" in prompt.system_contract
    assert "HARD_CANON" in prompt.system_contract
    assert "硬规则" in prompt.system_contract
    assert isinstance(prompt.authoring_payload, Mapping)
    assert "authoring_guideline" not in prompt.authoring_payload


def test_v2_offline_workflow_repairs_forbidden_output_before_evaluation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _ForbiddenPatternOutputModel()
    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: model,
        generation_mode="offline",
    )
    evaluated_drafts = []
    original_evaluation_run = application.evaluation_runner.run

    def capture_evaluation_input(subject, *, evaluation_id=None):
        evaluated_drafts.append(subject.draft)
        return original_evaluation_run(subject, evaluation_id=evaluation_id)

    monkeypatch.setattr(application.evaluation_runner, "run", capture_evaluation_input)
    request = CharacterGenerationRequestDTO(
        brief="Create a female support character named Alice.",
        forbidden_elements=["秘密政府机构"],
        request_id="production_v2_repair_test_001",
    )

    result = application.generate(request)

    assert result.route is CharacterGenerationRoute.CHARACTER_GENERATION_V2
    assert result.generator_result.status.value == "COMPLETED"
    assert result.authoring.repair_result.repair_attempted is True
    assert result.authoring.repair_result.repair_succeeded is True
    assert result.authoring.final_status.value == "pass"
    assert result.authoring.final_check.status.value == "pass"
    assert result.authoring.final_draft.name == "Alice"
    assert result.authoring.final_draft.gender == "女性"
    assert "秘密政府机构" not in result.authoring.final_draft.background
    assert evaluated_drafts == [result.authoring.final_draft]
    assert "秘密政府机构" not in evaluated_drafts[0].background
    assert result.evaluation.outcome is EvaluationOutcome.PASS
    assert result.call_accounting.repair == 1
    assert result.call_accounting.evaluation == 1


def test_v2_web_live_job_routes_preserve_the_existing_async_contract(tmp_path) -> None:
    from fastapi.testclient import TestClient

    from web.app import create_app

    route = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-flash",
        profile=PROVIDER_PROFILES["deepseek"],
        source="test",
    )
    configuration = ResolvedLiveProviderConfiguration(
        route=route,
        api_key="test-only-placeholder",
        source="test",
    )
    registry = _QueuedOnlyLiveJobRegistry()
    application = build_character_generation_v2_application(
        environment={},
        model_factory=lambda **_kwargs: OfflineCharacterGenerationV2Model(),
        generation_mode="offline",
        live_provider_resolver=lambda: configuration,
    )
    application = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite3",
    )

    with TestClient(application) as client:
        submission = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "Create a character."},
        )
        assert submission.status_code == 202
        accepted = submission.json()
        assert accepted["job_id"] == "queued-contract-test-job"
        assert accepted["kind"] == "character_generation"
        assert accepted["status"] == "PENDING"
        assert accepted["provider"] == "deepseek"
        assert accepted["model"] == "deepseek-flash"
        assert callable(registry.work_callback)

        status = client.get(
            f"/api/characters/generate/jobs/{accepted['job_id']}"
        )
        missing = client.get("/api/characters/generate/jobs/not-created")

        assert status.status_code == 200
        assert status.json()["status"] == "PENDING"
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "LIVE_JOB_NOT_FOUND"


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    (("faction_id", "faction_003"),),
)
def test_generator_fails_closed_when_output_breaks_frozen_user_constraints(
    field_name: str,
    invalid_value: object,
) -> None:
    model = _InvalidConstraintOutputModel(field_name, invalid_value)
    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: model,
        generation_mode="offline",
    )
    request = CharacterGenerationRequestDTO(
        brief=(
            "设计一名女性辅助角色，所属临洲市公共安全联席体系。"
        ),
        request_id=f"constraint_{field_name}_001",
    )

    with pytest.raises(WebApplicationError) as captured:
        application.generate(request)

    assert captured.value.code == "CHARACTER_GENERATION_V2_FAILED"
    assert captured.value.details["reason_code"] == "HARD_REQUIREMENT_VIOLATION"
