from __future__ import annotations

import pytest

import agents.model_factory as model_factory_module
from agents import (
    DeterministicDemoModel,
    LiveLLMAdapter,
    LiveLLMSettings,
    ModelConfigurationError,
    ProviderCompletion,
    ProviderRoute,
    model_from_environment,
)
from agents.model_factory import character_model_from_environment
from agents.provider_profiles import (
    DEEPSEEK_BASE_URL,
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
    resolve_provider_profile,
)


class NeverCalledClient:
    def complete(self, **_):
        return ProviderCompletion(text="unused")


def live_environment(**overrides: str) -> dict[str, str]:
    values = {
        "NPC_AGENT_MODEL": "live",
        "NPC_LLM_PROVIDER": "openai",
        "NPC_LLM_MODEL": "configured-model",
        "NPC_LLM_API_KEY": "placeholder-test-key",
    }
    values.update(overrides)
    return values


def test_offline_is_default_and_does_not_require_api_key():
    assert isinstance(model_from_environment({}), DeterministicDemoModel)


def test_live_mode_builds_injected_adapter():
    model = model_from_environment(live_environment(), client=NeverCalledClient())
    assert isinstance(model, LiveLLMAdapter)
    assert model.provider == "openai" and model.model == "configured-model"


def test_deepseek_settings_use_official_default_base_url():
    settings = LiveLLMSettings.from_environment(
        live_environment(NPC_LLM_PROVIDER="deepseek")
    )
    assert settings.provider == "deepseek"
    assert settings.model == "configured-model"
    assert settings.base_url == DEEPSEEK_BASE_URL


def test_official_v4_pro_model_is_accepted_only_for_the_experiment_operation():
    profile = resolve_provider_profile(DEEPSEEK_OFFICIAL_PROVIDER_ID, DEEPSEEK_V4_PRO_MODEL_ID)
    experiment_route = ProviderRoute(
        operation=DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
        provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
        model_id=DEEPSEEK_V4_PRO_MODEL_ID,
        profile=profile,
        source="explicit_v6_stage_b_experiment",
    )
    settings = LiveLLMSettings.from_environment(
        live_environment(
            NPC_LLM_PROVIDER=DEEPSEEK_OFFICIAL_PROVIDER_ID,
            NPC_LLM_MODEL=DEEPSEEK_V4_PRO_MODEL_ID,
            DEEPSEEK_API_KEY="test-only-secret",
        ),
        operation=DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
        runtime_route=experiment_route,
    )

    assert settings.route == experiment_route
    assert settings.model == DEEPSEEK_V4_PRO_MODEL_ID
    assert settings.max_retries == 2

    flash_route = ProviderRoute(
        operation="skill_generation",
        provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
        model_id=DEEPSEEK_OFFICIAL_MODEL_ID,
        profile=resolve_provider_profile(DEEPSEEK_OFFICIAL_PROVIDER_ID, DEEPSEEK_OFFICIAL_MODEL_ID),
        source="environment",
    )
    flash_settings = LiveLLMSettings.from_environment(
        live_environment(
            NPC_LLM_PROVIDER=DEEPSEEK_OFFICIAL_PROVIDER_ID,
            NPC_LLM_MODEL=DEEPSEEK_OFFICIAL_MODEL_ID,
            DEEPSEEK_API_KEY="test-only-secret",
        ),
        operation="skill_generation",
        runtime_route=flash_route,
    )
    assert flash_settings.model == DEEPSEEK_OFFICIAL_MODEL_ID

    rejected_routes = [
        ProviderRoute(
            operation="skill_generation",
            provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
            model_id=DEEPSEEK_V4_PRO_MODEL_ID,
            profile=profile,
            source="not_an_experiment",
        ),
        ProviderRoute(
            operation=DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
            provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
            model_id="deepseek-unlisted",
            profile=resolve_provider_profile(DEEPSEEK_OFFICIAL_PROVIDER_ID, "deepseek-unlisted"),
            source="explicit_v6_stage_b_experiment",
        ),
    ]
    for route in rejected_routes:
        with pytest.raises(ModelConfigurationError):
            LiveLLMSettings.from_environment(
                live_environment(
                    NPC_LLM_PROVIDER=route.provider_id,
                    NPC_LLM_MODEL=route.model_id,
                    DEEPSEEK_API_KEY="test-only-secret",
                ),
                operation=route.operation,
                runtime_route=route,
            )


def test_deepseek_explicit_base_url_overrides_provider_default():
    settings = LiveLLMSettings.from_environment(
        live_environment(
            NPC_LLM_PROVIDER="deepseek",
            NPC_LLM_BASE_URL="https://example.test/v1",
        )
    )
    assert settings.base_url == "https://example.test/v1"


def test_provider_specific_environment_key_beats_legacy_generic_key():
    settings = LiveLLMSettings.from_environment(
        live_environment(
            NPC_LLM_PROVIDER="deepseek",
            DEEPSEEK_API_KEY="provider-specific-test-key",
            NPC_LLM_API_KEY="legacy-generic-test-key",
        )
    )

    assert settings.api_key == "provider-specific-test-key"


def test_explicit_character_route_and_saved_key_beat_all_environment_overrides(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        model_factory_module,
        "OpenAIChatClient",
        lambda **kwargs: captured.update(kwargs) or NeverCalledClient(),
    )
    route = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="settings-model",
        profile=resolve_provider_profile("deepseek", "settings-model"),
        base_url=DEEPSEEK_BASE_URL,
        source="user_settings",
    )
    environment = live_environment(
        NPC_LLM_PROVIDER="openai",
        NPC_LLM_MODEL="legacy-model",
        NPC_LLM_CHARACTER_GENERATION_PROVIDER="openai",
        NPC_LLM_CHARACTER_GENERATION_MODEL="legacy-operation-model",
        NPC_LLM_BASE_URL="https://legacy.example/v1",
        NPC_LLM_API_KEY="legacy-environment-key",
        DEEPSEEK_API_KEY="other-environment-key",
    )

    model = character_model_from_environment(
        environment,
        mode_override="live",
        runtime_route=route,
        api_key_override="saved-user-key",
    )

    assert model.provider == "deepseek"
    assert model.model == "settings-model"
    assert captured["api_key"] == "saved-user-key"
    assert captured["provider"] == "deepseek"
    assert captured["base_url"] == DEEPSEEK_BASE_URL


def test_restored_opencode_go_resolves_with_or_without_transport_override():
    """Restored 2026-12-14: the new inference gateway is a supported route."""

    for extra in ({}, {"NPC_LLM_TRANSPORT": "chat_completions"}):
        environment = live_environment(
            NPC_LLM_PROVIDER="opencode_go",
            NPC_LLM_MODEL="deepseek-v4.1-flash",
            **extra,
        )
        settings = LiveLLMSettings.from_environment(environment)
        assert settings.provider == "opencode_go"
        assert settings.base_url == "https://opencode.ai/inference/go/openai/v1"
        assert settings.profile.default_headers.get("x-opencode-session")


def test_generic_openai_compatible_requires_explicit_base_url():
    environment = live_environment(NPC_LLM_PROVIDER="openai_compatible")
    with pytest.raises(ModelConfigurationError, match="NPC_LLM_BASE_URL is required"):
        LiveLLMSettings.from_environment(environment)

    environment["NPC_LLM_BASE_URL"] = "https://gateway.example.test/v1"
    settings = LiveLLMSettings.from_environment(environment)
    assert settings.provider == "openai_compatible"
    assert settings.base_url == "https://gateway.example.test/v1"


def test_explicit_structured_output_capability_override_is_validated():
    settings = LiveLLMSettings.from_environment(
        live_environment(NPC_LLM_STRUCTURED_OUTPUT="json_schema")
    )
    assert settings.profile.capabilities.supports_json_schema

    with pytest.raises(ModelConfigurationError, match="NPC_LLM_STRUCTURED_OUTPUT"):
        LiveLLMSettings.from_environment(
            live_environment(NPC_LLM_STRUCTURED_OUTPUT="wishful_thinking")
        )


def test_deepseek_factory_configures_shared_openai_compatible_transport(monkeypatch):
    captured = {}

    class CapturingClient(NeverCalledClient):
        def __init__(self, **options):
            captured.update(options)

    monkeypatch.setattr(model_factory_module, "OpenAIChatClient", CapturingClient)

    model = model_factory_module.model_from_environment(
        live_environment(NPC_LLM_PROVIDER="deepseek")
    )

    assert isinstance(model, LiveLLMAdapter)
    assert model.provider == "deepseek"
    assert captured["base_url"] == DEEPSEEK_BASE_URL
    assert captured["request_options"] == {
        "extra_body": {"thinking": {"type": "disabled"}}
    }


def test_openai_factory_path_keeps_provider_defaults_unchanged(monkeypatch):
    captured = {}

    class CapturingClient(NeverCalledClient):
        def __init__(self, **options):
            captured.update(options)

    monkeypatch.setattr(model_factory_module, "OpenAIChatClient", CapturingClient)

    model = model_factory_module.model_from_environment(live_environment())

    assert isinstance(model, LiveLLMAdapter)
    assert model.provider == "openai"
    assert captured["base_url"] is None
    assert captured["request_options"] == {}


def test_direct_deepseek_route_uses_shared_chat_transport_and_provider_options(monkeypatch):
    captured = {}

    class CapturingClient(NeverCalledClient):
        def __init__(self, **options):
            captured.update(options)

    monkeypatch.setattr(model_factory_module, "OpenAIChatClient", CapturingClient)

    model = model_factory_module.model_from_environment(
        live_environment(
            NPC_LLM_PROVIDER="deepseek",
            NPC_LLM_MODEL="deepseek-flash",
        )
    )

    assert isinstance(model, LiveLLMAdapter)
    assert model.provider == "deepseek"
    assert captured["base_url"] == DEEPSEEK_BASE_URL
    assert captured["request_options"] == {
        "extra_body": {"thinking": {"type": "disabled"}}
    }


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({"NPC_AGENT_MODEL": "online"}, "Supported modes"),
        (live_environment(NPC_LLM_PROVIDER="banana"), "Supported providers"),
        (
            live_environment(NPC_LLM_PROVIDER="deepseek", NPC_LLM_MODEL=""),
            "NPC_LLM_MODEL",
        ),
        (
            live_environment(NPC_LLM_PROVIDER="deepseek", NPC_LLM_API_KEY=""),
            "NPC_LLM_API_KEY",
        ),
        (live_environment(NPC_LLM_MODEL=""), "NPC_LLM_MODEL"),
        (live_environment(NPC_LLM_API_KEY=""), "NPC_LLM_API_KEY"),
        (live_environment(NPC_LLM_BASE_URL="relative/path"), "absolute HTTP"),
        (live_environment(NPC_LLM_TIMEOUT_SECONDS="0"), "from 1 to 300"),
        (live_environment(NPC_LLM_TIMEOUT_SECONDS="forever"), "must be a number"),
        (live_environment(NPC_LLM_MAX_RETRIES="4"), "from 0 to 3"),
        (live_environment(NPC_LLM_MAX_RETRIES="many"), "must be an integer"),
        (live_environment(NPC_LLM_TRANSPORT="banana"), "NPC_LLM_TRANSPORT"),
    ],
)
def test_invalid_model_configuration_fails_fast(environment, message):
    with pytest.raises(ModelConfigurationError, match=message):
        model_from_environment(environment, client=NeverCalledClient())


def test_unknown_provider_error_lists_all_supported_providers():
    with pytest.raises(ModelConfigurationError) as captured:
        model_from_environment(
            live_environment(NPC_LLM_PROVIDER="banana"),
            client=NeverCalledClient(),
        )
    assert "openai" in str(captured.value)
    assert "deepseek" in str(captured.value)


def test_live_settings_accept_compatible_https_base_url():
    settings = LiveLLMSettings.from_environment(
        live_environment(
            NPC_LLM_BASE_URL="https://gateway.example.test/v1",
            NPC_LLM_TIMEOUT_SECONDS="12.5",
            NPC_LLM_MAX_RETRIES="1",
        )
    )
    assert settings.base_url == "https://gateway.example.test/v1"
    assert settings.timeout_seconds == 12.5 and settings.max_retries == 1
