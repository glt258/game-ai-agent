from __future__ import annotations

import json
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from agents import (
    CancellationToken,
    InvocationPolicy,
    LiveLLMAdapter,
    ModelTimeoutError,
    OperationDeadline,
    ProviderClientError,
    invocation_context,
)
from agents.character_generation_policy import initial_search_timeout
from agents.character_generation_timeouts import (
    CUSTOM_TIMEOUT_MODE,
    DEFAULT_TIMEOUT_MODE,
    GenerationTimeoutPolicy,
    effective_stage_request_timeout_seconds,
    normalize_generation_timeout_policy,
)
from agents.provider_profiles import OPENCODE_GO_BASE_URL, PROVIDER_PROFILES
from character_intelligence.generator_v2 import CharacterGenerationV2Generator
from tests.test_character_generation_failover import (
    FALLBACK_ROUTE,
    PRIMARY_ROUTE,
    _build_live_application,
    _model_for,
    _request,
    _run_generated,
    _search_prompt,
    _TestProtector,
    _VirtualClock,
)
from web.schemas.characters import CharacterGenerationRequestDTO, ConceptCandidateDTO
from web.services.character_generation_v2_production import OfflineCharacterGenerationV2Model
from web.services.live_jobs import LiveJobRegistry
from web.services.llm_provider_settings import (
    SETTINGS_SCHEMA_VERSION,
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
)


def _store(path: Path) -> LocalLLMProviderSettingsStore:
    return LocalLLMProviderSettingsStore(
        path,
        protector=_TestProtector(),
        secure_directory=lambda _path: None,
    )


def _service(tmp_path: Path) -> LLMProviderSettingsService:
    return LLMProviderSettingsService(
        _store(tmp_path / "provider-settings.json"),
        environment={},
    )


def _old_v4_document() -> dict[str, object]:
    return {
        "schema_version": 4,
        "provider": "deepseek",
        "model": "deepseek-v4-flash",
        "base_url": None,
        "api_key_ciphertext": None,
        "credential_origin": None,
        "generation_mode": "balanced",
        "fallback": None,
        "failover_mode": "off",
        "failover_triggers": {
            "reasoning_budget_exhausted": True,
            "full_attempt_timeout": True,
            "rate_limited": True,
            "server_error": True,
            "connection_failure": True,
            "quota_or_balance": False,
            "output_truncation": False,
            "context_length": False,
        },
    }


def test_v4_settings_enter_default_timeout_mode_and_keep_search_extension() -> None:
    # Use a temporary file through the normal store contract.
    with tempfile.TemporaryDirectory() as directory:
        settings_path = Path(directory) / "settings.json"
        settings_path.write_text(json.dumps(_old_v4_document()), encoding="utf-8")
        service = LLMProviderSettingsService(
            _store(settings_path),
            environment={},
        )
        snapshot = service.snapshot()
        assert snapshot["generation_timeout_mode"] == DEFAULT_TIMEOUT_MODE
        assert snapshot["generation_timeout_stage_seconds"] == {
            "concept_search": 180,
            "concept_selector": 180,
            "planner": 180,
            "generator": 180,
        }
        assert snapshot["generation_timeout_total_seconds"] is None
        assert "OpenCode Go" in snapshot["generation_timeout_default_note"]
        assert json.loads(settings_path.read_text(encoding="utf-8"))[
            "schema_version"
        ] == 4

    # Existing DeepSeek V4.1 Flash / GLM 5.3 Flash first-Search extension stays.
    for model in ("deepseek-v4.1-flash", "glm-5.3-flash"):
        assert initial_search_timeout(
            PROVIDER_PROFILES["opencode_go"],
            model,
            OPENCODE_GO_BASE_URL,
            remaining_seconds=600.0,
            timeout_failover=False,
        ) == 240.0
        assert initial_search_timeout(
            PROVIDER_PROFILES["opencode_go"],
            model,
            OPENCODE_GO_BASE_URL,
            remaining_seconds=500.0,
            timeout_failover=False,
        ) is None
        assert initial_search_timeout(
            PROVIDER_PROFILES["opencode_go"],
            model,
            OPENCODE_GO_BASE_URL,
            remaining_seconds=600.0,
            timeout_failover=True,
        ) is None


def test_custom_timeouts_validate_save_and_restore_default(tmp_path) -> None:
    service = _service(tmp_path)
    service.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key="primary-key",
        clear_api_key=False,
    )
    custom = service.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key=None,
        clear_api_key=False,
        generation_timeout_mode=CUSTOM_TIMEOUT_MODE,
        generation_timeout_stage_seconds={
            "concept_search": 210,
            "concept_selector": 90,
            "planner": 120,
            "generator": 180,
        },
        generation_timeout_total_seconds=300,
    )
    assert custom["generation_timeout_mode"] == CUSTOM_TIMEOUT_MODE
    assert custom["generation_timeout_stage_seconds"]["concept_search"] == 210
    assert custom["generation_timeout_total_seconds"] == 300
    assert custom["generation_timeout_limits"]["stage_max_seconds"] == 300
    resolved = service.resolve_for_live()
    assert resolved.generation_timeout.mode == CUSTOM_TIMEOUT_MODE
    assert resolved.generation_timeout.stage_seconds["planner"] == 120
    assert resolved.generation_timeout.total_seconds == 300
    persisted = json.loads(service.store.path.read_text(encoding="utf-8"))
    assert persisted["schema_version"] == SETTINGS_SCHEMA_VERSION == 5
    assert persisted["generation_timeout"]["mode"] == CUSTOM_TIMEOUT_MODE

    for stages, total, field in [
        (
            {
                "concept_search": 0,
                "concept_selector": 90,
                "planner": 120,
                "generator": 180,
            },
            300,
            "concept_search",
        ),
        (
            {
                "concept_search": 210,
                "concept_selector": 90,
                "planner": 120,
                "generator": 180,
            },
            601,
            "total_seconds",
        ),
    ]:
        with pytest.raises(LLMProviderSettingsError) as captured:
            service.save(
                provider="deepseek",
                model="deepseek-v4-flash",
                base_url=None,
                api_key=None,
                clear_api_key=False,
                generation_timeout_mode=CUSTOM_TIMEOUT_MODE,
                generation_timeout_stage_seconds=stages,
                generation_timeout_total_seconds=total,
            )
        assert captured.value.code == "LLM_GENERATION_TIMEOUT_INVALID"
        assert field in captured.value.message
        assert "1" in captured.value.message
        assert "300" in captured.value.message or "600" in captured.value.message

    restored = service.save(
        provider="deepseek",
        model="deepseek-v4-flash",
        base_url=None,
        api_key=None,
        clear_api_key=False,
        generation_timeout_mode=DEFAULT_TIMEOUT_MODE,
        generation_timeout_stage_seconds={
            "concept_search": 210,
            "concept_selector": 90,
            "planner": 120,
            "generator": 180,
        },
        generation_timeout_total_seconds=600,
    )
    assert restored["generation_timeout_mode"] == DEFAULT_TIMEOUT_MODE
    assert restored["generation_timeout_total_seconds"] is None
    assert service.resolve_for_live().generation_timeout.mode == DEFAULT_TIMEOUT_MODE


def test_custom_stage_windows_reach_all_four_character_prompts() -> None:
    policy = normalize_generation_timeout_policy(
        mode=CUSTOM_TIMEOUT_MODE,
        stage_seconds={
            "concept_search": 210,
            "concept_selector": 90,
            "planner": 120,
            "generator": 180,
        },
        total_seconds=300,
    )
    application, models, _ = _build_live_application(generation_timeout=policy)
    response = _run_generated(application, "timeout_four_stages")
    primary = _model_for(models, PRIMARY_ROUTE)
    assert primary is not None
    assert [prompt.request_timeout_seconds for prompt in primary.prompts] == [
        210.0,
        90.0,
        120.0,
        180.0,
    ]
    assert len(response.model_invocations) == 4


def test_transport_hard_cap_generator_budget_and_short_total() -> None:
    capped_policy = normalize_generation_timeout_policy(
        mode=CUSTOM_TIMEOUT_MODE,
        stage_seconds={
            "concept_search": 300,
            "concept_selector": 300,
            "planner": 300,
            "generator": 300,
        },
        total_seconds=600,
    )
    application, models, _ = _build_live_application(
        generation_timeout=capped_policy
    )
    response = _run_generated(application, "timeout_transport_cap")
    primary = _model_for(models, PRIMARY_ROUTE)
    assert primary is not None
    assert primary.prompts[0].request_timeout_seconds == 300.0
    assert primary.prompts[-1].request_timeout_seconds == 240.0
    assert len(response.model_invocations) == 4

    short_policy = normalize_generation_timeout_policy(
        mode=CUSTOM_TIMEOUT_MODE,
        stage_seconds={
            "concept_search": 300,
            "concept_selector": 300,
            "planner": 300,
            "generator": 300,
        },
        total_seconds=50,
    )
    application_short, models_short, _ = _build_live_application(
        generation_timeout=short_policy
    )
    _run_generated(application_short, "timeout_short_total")
    primary_short = _model_for(models_short, PRIMARY_ROUTE)
    assert primary_short is not None
    short_windows = [
        prompt.request_timeout_seconds for prompt in primary_short.prompts
    ]
    assert len(short_windows) == 4
    assert all(value is not None and 49.0 <= value <= 50.0 for value in short_windows)
    assert effective_stage_request_timeout_seconds(
        short_policy,
        "planner",
        remaining_seconds=25.0,
        stage_budget_seconds=300.0,
    ) == 25.0


def test_unexpanded_direction_runs_only_planner_and_generator_with_custom_windows() -> None:
    policy = normalize_generation_timeout_policy(
        mode=CUSTOM_TIMEOUT_MODE,
        stage_seconds={
            "concept_search": 210,
            "concept_selector": 90,
            "planner": 120,
            "generator": 180,
        },
        total_seconds=600,
    )
    application, models, _ = _build_live_application(generation_timeout=policy)
    concepts = [
        ConceptCandidateDTO.model_validate(item)
        for item in OfflineCharacterGenerationV2Model._CONCEPTS
    ]
    payload = CharacterGenerationRequestDTO(
        brief="展开已经选择的方向。",
        request_id="timeout_unexpanded_direction",
        selected_concept_seed=concepts[0],
        concept_candidates=concepts,
    )
    response = application.prepare_live_job(payload).work()
    primary = _model_for(models, PRIMARY_ROUTE)
    assert primary is not None
    assert primary.calls == [
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert [prompt.request_timeout_seconds for prompt in primary.prompts] == [
        120.0,
        180.0,
    ]
    assert len(response.model_invocations) == 2


def test_live_job_acceptance_uses_custom_total_and_keeps_it_snapshot() -> None:
    policy = GenerationTimeoutPolicy(
        mode=CUSTOM_TIMEOUT_MODE,
        stage_seconds={
            "concept_search": 180,
            "concept_selector": 120,
            "planner": 180,
            "generator": 180,
        },
        total_seconds=120,
    )
    application, _models, _ = _build_live_application(generation_timeout=policy)
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=2,
        timeout_seconds=240,
        ttl_seconds=120,
    )
    try:
        snapshot = application.submit_live_job(
            _request("timeout_live_job_snapshot"), registry
        )
        assert snapshot.timeout_seconds == 120
        assert registry.get(snapshot.job_id).timeout_seconds == 120
        terminal = _wait_live(registry, snapshot.job_id)
        assert terminal.status == "SUCCEEDED"
        assert registry.get(snapshot.job_id).timeout_seconds == 120
    finally:
        registry.shutdown()


def test_long_read_timeout_stops_without_retry_and_records_effective_window() -> None:
    clock = _VirtualClock()

    class _ReadTimeoutClient:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, **_request):
            self.calls += 1
            clock.advance(239.0)
            raise ProviderClientError(
                "timeout",
                retryable=True,
                timeout_kind="READ_TIMEOUT",
            )

    client = _ReadTimeoutClient()
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-v4-pro",
        timeout_seconds=240.0,
        max_retries=2,
        sleep=lambda _seconds: None,
        monotonic=clock,
    )
    prompt = replace(_search_prompt(mode="balanced"), request_timeout_seconds=240.0)
    with pytest.raises(ModelTimeoutError) as captured:
        with invocation_context(
            deadline=OperationDeadline(600.0, monotonic=clock),
            cancellation=CancellationToken(),
            policy=InvocationPolicy(
                max_attempts=3,
                attempt_timeout_cap=240.0,
                retry_backoff_seconds=0.5,
                operation_deadline_seconds=600.0,
            ),
        ):
            adapter.generate(prompt)
    assert client.calls == 1
    audit = captured.value.audit
    assert audit is not None
    assert audit.retry_stop_reason == "FULL_ATTEMPT_TIMEOUT"
    assert audit.attempts[0].effective_attempt_timeout_ms == 240_000.0
    assert audit.attempts[0].attempt_latency_ms == pytest.approx(239_000.0)


def test_fallback_shares_the_same_total_clock_after_primary_failure() -> None:
    clock = _VirtualClock()
    policy = GenerationTimeoutPolicy(
        mode=CUSTOM_TIMEOUT_MODE,
        stage_seconds={
            "concept_search": 300,
            "concept_selector": 300,
            "planner": 300,
            "generator": 300,
        },
        total_seconds=200,
    )

    def advance_clock() -> None:
        clock.advance(100.0)

    application, models, _ = _build_live_application(
        primary_failures={"character_concept_search": "full_timeout"},
        on_primary_failure=advance_clock,
        generation_timeout=policy,
    )
    with invocation_context(
        deadline=OperationDeadline(200.0, monotonic=clock),
        cancellation=CancellationToken(),
        policy=InvocationPolicy(
            max_attempts=3,
            attempt_timeout_cap=200.0,
            retry_backoff_seconds=0.5,
            operation_deadline_seconds=200.0,
        ),
    ):
        response = _run_generated(application, "timeout_fallback_shared_clock")
    primary = _model_for(models, PRIMARY_ROUTE)
    fallback = _model_for(models, FALLBACK_ROUTE)
    assert primary is not None and fallback is not None
    assert primary.prompts[0].request_timeout_seconds == 200.0
    assert fallback.prompts[0].request_timeout_seconds <= 100.0
    assert fallback.prompts[0].request_timeout_seconds == pytest.approx(100.0)
    assert len(fallback.calls) == 4
    assert response.audit["failover"]["trigger"] == "FULL_ATTEMPT_TIMEOUT"


def test_generator_timeout_provider_is_called_for_each_generation_prompt() -> None:
    class _NeverModel:
        def generate(self, prompt):
            raise RuntimeError("synthetic stop before a Provider call")

    requested = iter([180.0, 150.0])
    generator = CharacterGenerationV2Generator(
        _NeverModel(),
        authoring_guideline={
            "id": "AUTHORING-GUIDELINE-001",
            "classification": "AUTHORING_GUIDELINE",
            "text": "Synthetic authoring guidance for timeout wiring.",
        },
        proposal_mode=True,
        request_timeout_provider=lambda: next(requested),
    )
    assert generator._prompt_request_timeout() == 180.0
    assert generator._prompt_request_timeout() == 150.0


def _wait_live(registry: LiveJobRegistry, job_id: str, timeout: float = 10.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = registry.get(job_id)
        if snapshot.status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return snapshot
        time.sleep(0.01)
    raise AssertionError("live job did not settle")
