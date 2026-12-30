from __future__ import annotations

import base64
import json
import threading

import pytest

from agents import (
    LiveLLMAdapter,
    ModelUsage,
    ProviderCompletion,
    ProviderRoute,
)
from agents.live_llm import LiveLLMAdapter as LiveLLMAdapterClass
from agents.provider_profiles import (
    OPENCODE_GO_BASE_URL,
    OPENCODE_GO_PROVIDER_ID,
    PROVIDER_PROFILES,
)
from character_intelligence.draft_proposal_v1 import (
    CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
)
from character_intelligence.generator_v2 import (
    CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
)
from web.errors import WebApplicationError
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
    SecretProtectionError,
)


class _PlainProtector:
    def protect(self, value: str) -> str:
        return base64.b64encode(("test:" + value).encode()).decode()

    def unprotect(self, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True).decode()
        except (ValueError, UnicodeDecodeError) as error:
            raise SecretProtectionError("invalid test secret") from error
        if not decoded.startswith("test:"):
            raise SecretProtectionError("invalid test secret")
        return decoded[len("test:") :]


def _service(tmp_path, environment: dict[str, str] | None = None):
    store = LocalLLMProviderSettingsStore(
        tmp_path / "settings" / "provider.json",
        protector=_PlainProtector(),
        secure_directory=lambda _path: None,
    )
    return LLMProviderSettingsService(
        store,
        environment=environment or {},
        connection_tester=object(),  # type: ignore[arg-type]
    )


class _FakeProviderClient:
    """Mock SDK chat client returning deterministic JSON from the offline oracle."""

    def __init__(self) -> None:
        self._oracle = OfflineCharacterGenerationV2Model()
        self.current_prompt = None
        self.calls: list[dict[str, object]] = []

    def complete(self, **request: object) -> ProviderCompletion:
        prompt = self.current_prompt
        assert prompt is not None
        self.calls.append(
            {
                "model": request["model"],
                "contract": request["response_contract"].name,
            }
        )
        turn = self._oracle.generate(prompt)
        return ProviderCompletion(
            text=json.dumps(turn.structured_output, ensure_ascii=False),
            finish_reason="stop",
            usage=ModelUsage(
                input_tokens=10,
                output_tokens=2,
                total_tokens=12,
                cached_input_tokens=4,
                cache_miss_input_tokens=6,
            ),
            request_id=f"fake-provider-{len(self.calls)}",
            http_status=200,
        )


class _RouteBoundModel:
    """Real LiveLLMAdapter over a mock SDK client bound to one resolved route."""

    def __init__(
        self,
        route: ProviderRoute,
        api_key: str,
        *,
        started_event: threading.Event | None = None,
        release_event: threading.Event | None = None,
    ) -> None:
        self.route = route
        self.api_key = api_key
        self.client = _FakeProviderClient()
        self.adapter = LiveLLMAdapterClass(
            self.client,
            provider=route.provider_id,
            model=route.model_id,
            profile=route.profile,
            route=route,
            max_retries=0,
        )
        self.prompts = []
        self.formats: list[str] = []
        self._started_event = started_event
        self._release_event = release_event

    def generate(self, prompt):
        if (
            self._started_event is not None
            and self._release_event is not None
            and not self.formats
        ):
            self._started_event.set()
            assert self._release_event.wait(5)
        self.prompts.append(prompt)
        self.formats.append(prompt.response_format)
        self.client.current_prompt = prompt
        return self.adapter.generate(prompt)


class _RouteCaptureFactory:
    def __init__(self) -> None:
        self.routes: list[ProviderRoute] = []
        self.keys: list[str] = []
        self.models: list[_RouteBoundModel] = []
        self.next_block: tuple[threading.Event, threading.Event] | None = None

    def __call__(self, **options: object):
        route = options.get("runtime_route")
        if not isinstance(route, ProviderRoute):
            # Initial application assembly may call the factory before a job is
            # prepared; the job chain builds its own fresh route-bound model.
            return OfflineCharacterGenerationV2Model()
        block = self.next_block
        self.next_block = None
        model = _RouteBoundModel(
            route,
            str(options.get("api_key_override") or ""),
            started_event=block[0] if block else None,
            release_event=block[1] if block else None,
        )
        self.routes.append(route)
        self.keys.append(model.api_key)
        self.models.append(model)
        return model


def _application(tmp_path, service, factory, environment):
    return build_character_generation_v2_application(
        environment=environment,
        model_factory=factory,
        generation_mode="offline",
        live_provider_resolver=service.resolve_for_live,
    )


def _request(request_id: str = "unified_route_test") -> CharacterGenerationRequestDTO:
    return CharacterGenerationRequestDTO(
        brief="设计一名擅长协同的都市支援角色。",
        request_id=request_id,
    )


def _assert_four_stage_routes(response, provider: str, model: str) -> None:
    routes = [
        (item.purpose, item.provider, item.model)
        for item in response.model_invocations
    ]
    assert routes == [
        ("character_concept_search_v2", provider, model),
        ("character_concept_selection_v2", provider, model),
        ("character_planner_v1", provider, model),
        ("generation", provider, model),
    ]


def _legacy_stage_environment(**extra: str) -> dict[str, str]:
    values = {
        "NPC_LLM_PROVIDER": "deepseek",
        "NPC_LLM_MODEL": "deepseek-flash",
        "NPC_LLM_CHARACTER_SEARCH_PROVIDER": "deepseek",
        "NPC_LLM_CHARACTER_SEARCH_MODEL": "deepseek-v4-pro",
        "NPC_LLM_CHARACTER_GENERATOR_PROVIDER": "deepseek",
        "NPC_LLM_CHARACTER_GENERATOR_MODEL": "deepseek-v4-pro",
    }
    values.update(extra)
    return values


@pytest.mark.parametrize(
    ("provider", "model", "api_key", "base_url", "expected_header"),
    [
        (
            "deepseek",
            "deepseek-v4-pro",
            "deepseek-saved-key",
            "https://api.deepseek.com",
            None,
        ),
        (
            OPENCODE_GO_PROVIDER_ID,
            "deepseek-v4.1-flash",
            "opencode-saved-key",
            OPENCODE_GO_BASE_URL,
            "x-opencode-session",
        ),
    ],
)
def test_saved_studio_route_drives_all_four_v2_stages(
    tmp_path,
    provider,
    model,
    api_key,
    base_url,
    expected_header,
) -> None:
    environment = _legacy_stage_environment()
    service = _service(tmp_path, environment)
    service.save(
        provider=provider,
        model=model,
        base_url=None,
        api_key=api_key,
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)

    prepared = application.prepare_live_job(_request(f"{provider}_unified_route"))
    response = prepared.work()

    assert prepared.provider == provider
    assert prepared.model == model
    assert len(factory.routes) == 1
    route = factory.routes[0]
    assert (route.provider_id, route.model_id, route.base_url, route.source) == (
        provider,
        model,
        base_url,
        "user_settings",
    )
    assert factory.keys == [api_key]
    if expected_header:
        assert route.profile.default_headers.get(expected_header)
    else:
        assert not route.profile.default_headers
    model_instance = factory.models[0]
    assert model_instance.formats == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert model_instance.api_key == api_key
    _assert_four_stage_routes(response, provider, model)


def test_legacy_stage_environment_never_overrides_saved_unified_studio_route(
    tmp_path,
) -> None:
    environment = _legacy_stage_environment(
        NPC_LLM_CHARACTER_SEARCH_PROVIDER="unlisted-provider",
        NPC_LLM_CHARACTER_SEARCH_MODEL="unused",
    )
    service = _service(tmp_path, environment)
    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-saved-key",
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)

    response = application.prepare_live_job(_request("legacy_env_ignored")).work()

    assert len(factory.models) == 1
    assert [
        (item.purpose, item.provider, item.model)
        for item in response.model_invocations
    ] == [
        ("character_concept_search_v2", "opencode_go", "deepseek-v4.1-flash"),
        ("character_concept_selection_v2", "opencode_go", "deepseek-v4.1-flash"),
        ("character_planner_v1", "opencode_go", "deepseek-v4.1-flash"),
        ("generation", "opencode_go", "deepseek-v4.1-flash"),
    ]


def test_same_process_model_switch_applies_to_next_job_without_restart(tmp_path) -> None:
    environment = _legacy_stage_environment()
    service = _service(tmp_path, environment)
    service.save(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="deepseek-key",
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)

    prepared_a = application.prepare_live_job(_request("switch_model_a"))
    response_a = prepared_a.work()
    _assert_four_stage_routes(response_a, "deepseek", "deepseek-v4-pro")

    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-key",
        clear_api_key=False,
    )
    prepared_b = application.prepare_live_job(_request("switch_model_b"))
    response_b = prepared_b.work()

    assert (prepared_a.provider, prepared_a.model) == ("deepseek", "deepseek-v4-pro")
    assert (prepared_b.provider, prepared_b.model) == (
        "opencode_go",
        "deepseek-v4.1-flash",
    )
    _assert_four_stage_routes(response_b, "opencode_go", "deepseek-v4.1-flash")
    assert len(factory.models) == 2
    assert factory.models[0] is not factory.models[1]
    assert factory.models[0].route.provider_id == "deepseek"
    assert factory.models[1].route.provider_id == "opencode_go"


def test_synchronous_live_generate_also_resolves_fresh_model_after_switch(tmp_path) -> None:
    environment = _legacy_stage_environment()
    service = _service(tmp_path, environment)
    service.save(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="deepseek-key",
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    application = build_character_generation_v2_application(
        environment=environment,
        model_factory=factory,
        generation_mode="live",
        live_provider_resolver=service.resolve_for_live,
    )
    first = application.generate(_request("sync_live_a"))
    assert [
        (item.purpose, item.provider, item.model)
        for item in first.model_invocations
    ] == [
        ("character_concept_search_v2", "deepseek", "deepseek-v4-pro"),
        ("character_concept_selection_v2", "deepseek", "deepseek-v4-pro"),
        ("character_planner_v1", "deepseek", "deepseek-v4-pro"),
        ("generation", "deepseek", "deepseek-v4-pro"),
    ]

    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-key",
        clear_api_key=False,
    )
    second = application.generate(_request("sync_live_b"))
    assert [
        (item.purpose, item.provider, item.model)
        for item in second.model_invocations
    ] == [
        ("character_concept_search_v2", "opencode_go", "deepseek-v4.1-flash"),
        ("character_concept_selection_v2", "opencode_go", "deepseek-v4.1-flash"),
        ("character_planner_v1", "opencode_go", "deepseek-v4.1-flash"),
        ("generation", "opencode_go", "deepseek-v4.1-flash"),
    ]
    assert len(factory.models) == 2


def test_running_job_keeps_route_snapshot_while_later_job_switches(tmp_path) -> None:
    environment = _legacy_stage_environment()
    service = _service(tmp_path, environment)
    service.save(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="deepseek-key",
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    started = threading.Event()
    release = threading.Event()
    factory.next_block = (started, release)
    application = _application(tmp_path, service, factory, environment)
    prepared_a = application.prepare_live_job(_request("running_job_a"))
    result_a: dict[str, object] = {}

    def run_a() -> None:
        result_a["response"] = prepared_a.work()

    worker = threading.Thread(target=run_a)
    worker.start()
    assert started.wait(5)

    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-key",
        clear_api_key=False,
    )
    response_b = application.prepare_live_job(_request("running_job_b")).work()
    _assert_four_stage_routes(response_b, "opencode_go", "deepseek-v4.1-flash")

    release.set()
    worker.join(timeout=5)
    assert not worker.is_alive()
    response_a = result_a["response"]
    _assert_four_stage_routes(response_a, "deepseek", "deepseek-v4-pro")
    assert factory.models[0].formats == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert factory.models[1].formats == [
        "character_concept_search",
        "character_concept_selection",
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]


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


def test_switching_unexpanded_direction_uses_current_unified_model_for_planner_and_generator(
    tmp_path,
) -> None:
    environment = _legacy_stage_environment()
    service = _service(tmp_path, environment)
    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-key",
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)
    candidates = [
        _concept_seed("concept_rapid", direction="高速突进"),
        _concept_seed("concept_control", direction="远距控场"),
        _concept_seed("concept_guard", direction="近身协同"),
    ]
    selected = {**candidates[1], "status": "SELECTED"}
    payload = CharacterGenerationRequestDTO(
        brief="设计一名新的都市战斗角色。",
        request_id="unexpanded_direction_switch",
        selected_concept_seed=selected,
        concept_candidates=candidates,
    )

    response = application.prepare_live_job(payload).work()

    assert len(factory.models) == 1
    assert factory.models[0].formats == [
        "character_planner_proposal",
        "character_draft_proposal_v1",
    ]
    assert [
        (item.purpose, item.provider, item.model)
        for item in response.model_invocations
    ] == [
        ("character_planner_v1", "opencode_go", "deepseek-v4.1-flash"),
        ("generation", "opencode_go", "deepseek-v4.1-flash"),
    ]
    assert response.audit["call_accounting"]["concept_search"] == 0
    assert response.audit["call_accounting"]["selector"] == 0
    assert response.audit["call_accounting"]["planner"] == 1
    assert response.audit["call_accounting"]["generation"] == 1


def test_credential_switch_never_reuses_previous_provider_key(tmp_path) -> None:
    environment = _legacy_stage_environment(DEEPSEEK_API_KEY="deepseek-env-key")
    service = _service(tmp_path, environment)
    service.save(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="deepseek-saved-secret",
        clear_api_key=False,
    )
    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key=None,
        clear_api_key=False,
    )
    stored = service.store.load()
    assert stored is not None and stored.encrypted_api_key is None
    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_live()
    assert raised.value.code == "LLM_API_KEY_MISSING"

    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)
    with pytest.raises(WebApplicationError) as failed:
        application.prepare_live_job(_request("missing_opencode_key"))
    assert failed.value.code == "LLM_API_KEY_MISSING"
    assert factory.models == []

    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-new-secret",
        clear_api_key=False,
    )
    response = application.prepare_live_job(_request("opencode_new_key")).work()
    assert factory.keys == ["opencode-new-secret"]
    assert "deepseek-saved-secret" not in factory.keys
    _assert_four_stage_routes(response, "opencode_go", "deepseek-v4.1-flash")


def test_invalid_saved_configuration_fails_explicitly_without_env_fallback(
    tmp_path,
) -> None:
    environment = _legacy_stage_environment(DEEPSEEK_API_KEY="deepseek-env-key")
    service = _service(tmp_path, environment)
    service.store.path.parent.mkdir(parents=True, exist_ok=True)
    service.store.path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "opencode_go",
                "model": "deepseek-v4.1-flash",
                "base_url": "https://user:pass@invalid.example/v1",
                "api_key_ciphertext": None,
                "credential_origin": None,
            }
        ),
        encoding="utf-8",
    )
    snapshot = service.snapshot()
    assert snapshot["configuration_source"] == "user_settings"
    assert snapshot["configuration_status"] == "invalid"
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)

    with pytest.raises(WebApplicationError) as failed:
        application.prepare_live_job(_request("invalid_saved_config"))

    assert failed.value.status_code == 400
    assert failed.value.code == "LLM_BASE_URL_INVALID"
    assert factory.models == []


@pytest.mark.parametrize(
    ("environment", "expected_source"),
    [
        (
            {
                "NPC_LLM_PROVIDER": "deepseek",
                "NPC_LLM_MODEL": "deepseek-v4-pro",
                "DEEPSEEK_API_KEY": "deepseek-env-key",
            },
            "environment",
        ),
        (
            {
                "NPC_LLM_PROVIDER": "openai",
                "NPC_LLM_MODEL": "legacy-model",
                "NPC_LLM_CHARACTER_GENERATION_PROVIDER": "deepseek",
                "NPC_LLM_CHARACTER_GENERATION_MODEL": "deepseek-v4-pro",
                "DEEPSEEK_API_KEY": "deepseek-env-key",
            },
            "operation_override",
        ),
    ],
)
def test_environment_fallback_is_used_when_no_studio_settings_are_saved(
    tmp_path,
    environment,
    expected_source,
) -> None:
    environment = {
        **environment,
        "NPC_LLM_CHARACTER_SEARCH_PROVIDER": OPENCODE_GO_PROVIDER_ID,
        "NPC_LLM_CHARACTER_SEARCH_MODEL": "deepseek-v4.1-flash",
        "NPC_LLM_CHARACTER_GENERATOR_PROVIDER": OPENCODE_GO_PROVIDER_ID,
        "NPC_LLM_CHARACTER_GENERATOR_MODEL": "deepseek-v4.1-flash",
    }
    service = _service(tmp_path, environment)
    assert service.store.load() is None
    assert service.snapshot()["configuration_source"] == "environment"
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)

    prepared = application.prepare_live_job(_request("env_fallback"))
    response = prepared.work()

    assert (prepared.provider, prepared.model) == ("deepseek", "deepseek-v4-pro")
    assert factory.routes[0].source == expected_source
    assert factory.keys == ["deepseek-env-key"]
    _assert_four_stage_routes(response, "deepseek", "deepseek-v4-pro")


def test_unified_run_preserves_kv_cache_prefix_and_usage_metering(tmp_path) -> None:
    environment = _legacy_stage_environment()
    service = _service(tmp_path, environment)
    service.save(
        provider="deepseek",
        model="deepseek-v4-pro",
        base_url=None,
        api_key="deepseek-key",
        clear_api_key=False,
    )
    factory = _RouteCaptureFactory()
    application = _application(tmp_path, service, factory, environment)
    response = application.prepare_live_job(_request("kv_cache_regression")).work()
    prompts = factory.models[0].prompts
    search_prompt = next(
        prompt for prompt in prompts if prompt.response_format == "character_concept_search"
    )
    planner_prompt = next(
        prompt for prompt in prompts if prompt.response_format == "character_planner_proposal"
    )
    generator_prompt = next(
        prompt for prompt in prompts if prompt.response_format == "character_draft_proposal_v1"
    )

    assert search_prompt.shared_system_prefix is not None
    assert planner_prompt.shared_system_prefix is not None
    assert search_prompt.shared_system_prefix.encode("utf-8") == (
        planner_prompt.shared_system_prefix.encode("utf-8")
    )
    assert generator_prompt.shared_system_prefix == generator_prompt.system_contract
    assert generator_prompt.shared_system_prefix.count(
        CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
    ) == 1
    assert generator_prompt.shared_system_prefix.count(
        CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
    ) == 1
    messages = LiveLLMAdapter._provider_messages(generator_prompt)
    user_payload = json.loads(messages[1]["content"])
    assert user_payload["task_contract"] == ""
    assert CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT not in messages[1]["content"]
    assert response.usage_summary is not None
    assert response.usage_summary.cached_input_tokens == 16
    assert response.usage_summary.cache_miss_input_tokens == 24
    assert all(
        item.usage is not None and item.usage.cached_input_tokens == 4
        for item in response.model_invocations
    )


def test_skill_route_follows_saved_studio_settings_when_configured(
    tmp_path,
) -> None:
    service = _service(
        tmp_path,
        {
            "NPC_LLM_SKILL_GENERATION_PROVIDER": "deepseek_official",
            "NPC_LLM_SKILL_GENERATION_MODEL": "deepseek-flash",
            "DEEPSEEK_API_KEY": "skill-official-key",
            "NPC_LLM_API_KEY": "generic-unused-key",
        },
    )
    service.save(
        provider=OPENCODE_GO_PROVIDER_ID,
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key="opencode-character-key",
        clear_api_key=False,
    )

    skill = service.resolve_for_live(operation="skill_generation")
    character = service.resolve_for_live()

    assert (skill.route.provider_id, skill.route.model_id) == (
        "opencode_go",
        "deepseek-v4.1-flash",
    )
    assert skill.api_key == "opencode-character-key"
    assert skill.source == "user_settings"
    assert (character.route.provider_id, character.route.model_id) == (
        "opencode_go",
        "deepseek-v4.1-flash",
    )
    assert character.api_key == "opencode-character-key"
    assert PROVIDER_PROFILES["deepseek_official"].default_base_url == "https://api.deepseek.com"
