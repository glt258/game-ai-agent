from __future__ import annotations

from collections.abc import Mapping

import pytest
from pydantic import ValidationError

from agents.evaluation.models import EvaluationOutcome
from agents.provider_profiles import PROVIDER_PROFILES, ProviderRoute
from web.errors import WebApplicationError
from web.mappers.character_generation import to_character_generation_response
from web.schemas.characters import (
    CharacterGenerationProposalResponseDTO,
    CharacterGenerationRequestDTO,
)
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

    def submit(self, *, kind, provider, model, work, request_id, timeout_seconds=None) -> LiveJobSnapshot:
        self.work_callback = work
        self.snapshot = LiveJobSnapshot(
            job_id="queued-contract-test-job",
            request_id=request_id,
            timeout_seconds=timeout_seconds,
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


def _concept_seed(concept_id: str, *, direction: str) -> dict[str, object]:
    return {
        "concept_id": concept_id,
        "one_line_identity": f"{direction}的都市行动者。",
        "dramatic_axis": f"在{direction}中作出取舍。",
        "character_contradiction": f"擅长{direction}却回避求助。",
        "player_hook": f"用{direction}回应队友的临场请求。",
        "relationship_axis": f"与搭档围绕{direction}形成互补。",
        "gameplay_fantasy": f"以{direction}的动作节奏支援队伍。",
        "bias_rule": f"以{direction}为触发条件，让现实出现与自我认定一致的小范围偏移。",
        "visual_anchor": f"以{direction}为主的清晰都市剪影。",
        "differentiation_basis": [f"以{direction}形成差异。"],
        "major_risk": "可能弱化人物的个人生活感。",
        "status": "PROPOSED",
        "source": "PLANNER_PROPOSAL",
    }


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
    from character_intelligence.generator_v2 import CHARACTER_GENERATION_V2_SYSTEM_CONTRACT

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
    assert prompt.request_timeout_seconds == 180.0
    assert "不自动成为世界内部事实或新增硬规则" in prompt.system_contract
    assert "HARD_CANON" in prompt.system_contract
    assert "硬规则" in prompt.system_contract
    assert isinstance(prompt.authoring_payload, Mapping)
    assert "authoring_guideline" not in prompt.authoring_payload
    assert "PLAYABLE BANNER REALIZATION FRAMING" in prompt.system_contract
    assert "DIEGETIC PROSE BOUNDARY" in prompt.system_contract
    # The World Bible bias definition must reach the Generator, not only the
    # authoring guideline.
    assert "WORLD_ABILITY_CANON" in prompt.system_contract
    assert "个体偏置" in prompt.system_contract
    assert prompt.shared_system_prefix == prompt.system_contract
    assert prompt.shared_system_prefix.count(CHARACTER_GENERATION_V2_SYSTEM_CONTRACT) == 1
    assert "AUTHORING-GUIDELINE-001" in prompt.shared_system_prefix
    assert model.planning_context_seen is True if hasattr(model, "planning_context_seen") else True


def test_production_v2_ignores_legacy_stage_env_overrides_and_uses_one_model() -> None:
    class _PromptCaptureModel(OfflineCharacterGenerationV2Model):
        def __init__(self) -> None:
            self.prompts = []

        def generate(self, prompt):
            self.prompts.append(prompt)
            return super().generate(prompt)

    options_seen: list[dict[str, object]] = []
    models: list[_PromptCaptureModel] = []

    def model_factory(**options: object) -> _PromptCaptureModel:
        options_seen.append(options)
        model = _PromptCaptureModel()
        models.append(model)
        return model

    primary = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="deepseek-v4-pro",
        profile=PROVIDER_PROFILES["deepseek"],
        base_url="https://api.deepseek.com",
        source="user_settings",
    )
    application = build_character_generation_v2_application(
        environment={
            "NPC_LLM_CHARACTER_SEARCH_PROVIDER": "unlisted-provider",
            "NPC_LLM_CHARACTER_SEARCH_MODEL": "unused-searcher",
            "NPC_LLM_CHARACTER_GENERATOR_PROVIDER": "deepseek",
            "NPC_LLM_CHARACTER_GENERATOR_MODEL": "deepseek-flash",
        },
        model_factory=model_factory,
        generation_mode="live",
        live_provider_route=primary,
        live_api_key="synthetic-saved-key",
    )
    result = application.generate(
        CharacterGenerationRequestDTO(
            brief="设计一名可玩的角色。",
            request_id="production_v2_unified_route_001",
        )
    )

    assert len(models) == 1
    assert options_seen[0]["runtime_route"] == primary
    assert options_seen[0]["api_key_override"] == "synthetic-saved-key"
    assert [prompt.response_format for prompt in models[0].prompts] == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert result.generator_result.proposal is not None
    assert result.call_accounting is not None
    assert (
        result.call_accounting.concept_search,
        result.call_accounting.selector,
        result.call_accounting.planner,
        result.call_accounting.generation,
    ) == (1, 1, 1, 1)


def test_production_v2_wires_reference_story_craft_and_taste_evaluation() -> None:
    captured_prompts = []

    class _PipelineCaptureModel(OfflineCharacterGenerationV2Model):
        def generate(self, prompt):
            captured_prompts.append(prompt)
            return super().generate(prompt)

    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _PipelineCaptureModel(),
        generation_mode="offline",
    )
    context = application.v2_workflow._context_builder(
        application.to_domain_request(
            CharacterGenerationRequestDTO(
                brief="设计一名可玩角色。",
                request_id="production_v2_systemic_context_001",
            )
        )
    )
    assert len(context.references) == 16
    assert any(item.game_id == "zenless-zone-zero" and item.roles and item.visual for item in context.references)
    assert any(item.game_id == "neverness-to-everness" for item in context.references)
    assert len(context.story) >= 1
    assert any(item.product and item.release for item in context.roster)
    assert any(item.combat_role_profile is not None for item in context.roster)

    application.generate(
        CharacterGenerationRequestDTO(
            brief="设计一名可玩角色。",
            request_id="production_v2_systemic_prompts_001",
        )
    )
    planner_prompt = next(p for p in captured_prompts if p.response_format == "character_planner_proposal")
    assert "craft_guidance" in planner_prompt.authoring_payload
    assert "PLAYABLE BANNER REALIZATION FRAMING" in captured_prompts[-1].system_contract

    live_app = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _PipelineCaptureModel(),
        generation_mode="live",
    )
    assert any(
        getattr(validator, "validator_id", None) == "urban_taste_guard"
        for validator in live_app.evaluation_runner.validators
    )
    live_result = live_app.generate(
        CharacterGenerationRequestDTO(
            brief="设计一名可玩角色。",
            request_id="production_v2_live_taste_001",
        )
    )
    assert isinstance(live_result.taste_guard_report, Mapping)
    assert live_result.taste_guard_report["version"].startswith("urban-taste-guard/")
    assert live_result.proposal.generation_status.value == "GENERATED_DRAFT"
    assert live_result.proposal.missing_fields == ()
    assert live_result.proposal.field_issues == ()


def test_independent_searches_get_distinct_batches_and_reexpansion_keeps_the_batch() -> None:
    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: OfflineCharacterGenerationV2Model(),
        generation_mode="live",
    )
    request = CharacterGenerationRequestDTO(brief="设计一个都市辅助角色。")
    first_result = application.generate(request)
    first = to_character_generation_response(request, first_result)
    # Reusing the echoed request for a new search must never reuse its batch.
    second = to_character_generation_response(first.request, application.generate(first.request))
    assert first.concept_batch_id and first.concept_batch_id.startswith("batch_")
    assert first.request.concept_batch_id == first_result.concept_batch_id == first.concept_batch_id
    assert second.concept_batch_id and second.concept_batch_id != first.concept_batch_id
    assert [seed.concept_id for seed in first.concept_candidates] == [
        seed.concept_id for seed in second.concept_candidates
    ]
    reexpand = CharacterGenerationRequestDTO(
        brief=first.request.brief,
        concept_batch_id=first.concept_batch_id,
        selected_concept_seed=first.concept_candidates[1],
        concept_candidates=first.concept_candidates,
    )
    expanded = to_character_generation_response(reexpand, application.generate(reexpand))
    assert expanded.concept_batch_id == expanded.request.concept_batch_id == first.concept_batch_id
    assert expanded.concept_selection.selected_concept_id == first.concept_candidates[1].concept_id


@pytest.mark.parametrize("bad_id", ["", "a/b", "bad id", "bad\n", "a" * 129])
def test_concept_batch_id_rejects_invalid_request_and_response_values(bad_id) -> None:
    with pytest.raises(ValidationError, match="concept_batch_id"):
        CharacterGenerationRequestDTO(brief="test", concept_batch_id=bad_id)
    with pytest.raises(ValidationError) as invalid:
        CharacterGenerationProposalResponseDTO.model_validate({"concept_batch_id": bad_id})
    assert any(issue["loc"] == ("concept_batch_id",) for issue in invalid.value.errors())


def test_selected_concept_reexpands_without_search_or_selector_calls() -> None:
    model = _AuthoringGuidelineCaptureModel()
    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: model,
        generation_mode="live",
    )
    candidates = [
        _concept_seed("concept_rapid", direction="高速突进"),
        _concept_seed("concept_control", direction="远距控场"),
        _concept_seed("concept_guard", direction="近身协同"),
    ]
    selected = {**candidates[1], "status": "SELECTED"}
    payload = CharacterGenerationRequestDTO(
        brief="设计一名新的都市战斗角色。",
        request_id="concept_reexpand_001",
        selected_concept_seed=selected,
        concept_candidates=candidates,
    )

    result = application.generate(payload)

    assert result.call_accounting.concept_search == 0
    assert result.call_accounting.selector == 0
    assert result.call_accounting.planner == 1
    assert result.concept_selection is not None
    assert result.concept_selection.selected_concept_id == "concept_control"
    assert [item.concept_id for item in result.concept_candidates] == [
        "concept_rapid", "concept_control", "concept_guard"
    ]
    purposes = {item.purpose for item in result.model_invocations}
    assert "character_concept_search_v2" not in purposes
    assert "character_concept_selection_v2" not in purposes

    response = to_character_generation_response(payload, result)
    assert response.schema_version == "web-character-generation-proposal/0.1"
    assert response.concept_batch_id is None
    assert len(response.concept_candidates) == 3
    assert response.concept_selection is not None
    assert response.concept_selection.selected_concept_id == "concept_control"
    assert sum(item.status == "SELECTED" for item in response.concept_candidates) == 1
    legacy_payload = response.model_dump(mode="json")
    legacy_payload.pop("concept_batch_id")
    legacy_payload["request"].pop("concept_batch_id")
    legacy_payload.pop("concept_candidates")
    legacy_payload.pop("concept_selection")
    legacy_response = CharacterGenerationProposalResponseDTO.model_validate(legacy_payload)
    assert legacy_response.concept_candidates == []
    assert legacy_response.concept_selection is None


def test_selected_concept_can_be_expanded_without_original_candidate_context() -> None:
    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _AuthoringGuidelineCaptureModel(),
        generation_mode="live",
    )
    selected = _concept_seed("concept_single", direction="单点突击")
    result = application.generate(CharacterGenerationRequestDTO(
        brief="设计一名新的都市战斗角色。",
        request_id="concept_reexpand_single_001",
        selected_concept_seed=selected,
    ))

    assert result.call_accounting.concept_search == 0
    assert result.call_accounting.selector == 0
    assert [item.concept_id for item in result.concept_candidates] == ["concept_single"]


def test_meta_game_proposal_leak_is_a_field_issue_and_blocking_web_validator() -> None:
    from agents import ModelTurn
    from character_intelligence.draft_proposal_v1 import CHARACTER_DRAFT_PROPOSAL_V1

    class _LeakingProposalModel(OfflineCharacterGenerationV2Model):
        def generate(self, prompt):
            turn = super().generate(prompt)
            if prompt.response_format != CHARACTER_DRAFT_PROPOSAL_V1:
                return turn
            output = dict(turn.structured_output)
            output["background"] = "此后她成了 A 级前台主C。"
            return ModelTurn(structured_output=output, invocation=turn.invocation)

    application = build_character_generation_v2_application(
        model_factory=lambda **_kwargs: _LeakingProposalModel(),
        generation_mode="live",
    )
    request = CharacterGenerationRequestDTO(
        brief="设计一名都市战斗角色。",
        request_id="meta_game_proposal_leak_001",
    )
    result = application.generate(request)

    assert any(
        issue.field_path == "background" and issue.code == "META_GAME_TERMINOLOGY_LEAK"
        for issue in result.proposal.field_issues
    )
    response = to_character_generation_response(request, result)
    finding = next(
        item for item in response.validators
        if item.code == "SLOP.META_GAME_TERMINOLOGY_LEAK"
    )
    assert finding.field_path == "background"
    assert finding.status == "failed"
    assert finding.blocking is True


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
        assert registry.snapshot.request_id.startswith("web_request_")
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
            "设计一名女性辅助角色，所属某市公共安全联席体系。"
        ),
        request_id=f"constraint_{field_name}_001",
    )

    with pytest.raises(WebApplicationError) as captured:
        application.generate(request)

    assert captured.value.code == "CHARACTER_GENERATION_V2_FAILED"
    assert captured.value.details["reason_code"] == "HARD_REQUIREMENT_VIOLATION"


def test_live_proposal_exposes_direction_review_and_naming_candidates() -> None:
    """Studio needs both: why a batch reads as one template, and the names to choose from."""

    application = build_character_generation_v2_application(
        environment={"NPC_LLM_API_KEY": "offline-test-key"},
        model_factory=lambda **_kwargs: OfflineCharacterGenerationV2Model(),
        generation_mode="live",
    )
    payload = CharacterGenerationRequestDTO(
        brief="请写活她进入特应队之前的生活与私人选择。",
        request_id="production_v2_direction_review_001",
    )
    response = to_character_generation_response(payload, application.generate(payload))

    direction_codes = {
        item.code
        for item in response.validators
        if item.name == "concept_direction_review"
    }
    assert direction_codes
    assert "SLOP.PERSONAL_HISTORY_UNCLEAR" in direction_codes

    naming = response.audit.get("naming_design")
    assert isinstance(naming, dict)
    candidates = naming["candidates"]
    assert 3 <= len(candidates) <= 5
    assert naming["selected_name"]
    assert naming["selected_candidate_id"] in {item["candidate_id"] for item in candidates}
