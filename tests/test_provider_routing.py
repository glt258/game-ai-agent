from __future__ import annotations

import pytest

from agents import (
    LiveLLMSettings,
    ModelConfigurationError,
    ProviderRoute,
    resolve_provider_route,
)
from agents.provider_profiles import resolve_provider_profile


def _environment(**overrides: str) -> dict[str, str]:
    values = {
        "NPC_LLM_PROVIDER": "openai",
        "NPC_LLM_MODEL": "default-model",
        "NPC_LLM_API_KEY": "test-only-key",
    }
    values.update(overrides)
    return values


def test_default_route_is_secret_free_and_provider_model_are_distinct() -> None:
    route = resolve_provider_route("character_generation", environment=_environment())

    assert isinstance(route, ProviderRoute)
    assert route.provider_id == "openai"
    assert route.model_id == "default-model"
    assert route.source == "environment"
    assert "test-only-key" not in repr(route)


@pytest.mark.parametrize(
    "operation",
    [
        "character_generation",
        "character_structural_recovery",
        "character_repair",
        "skill_generation",
        "skill_repair",
    ],
)
def test_direct_deepseek_route_resolves_for_all_live_operations(operation: str) -> None:
    route = resolve_provider_route(
        operation,
        environment=_environment(
            NPC_LLM_PROVIDER="deepseek",
            NPC_LLM_MODEL="deepseek-flash",
        ),
    )

    assert (route.provider_id, route.model_id) == (
        "deepseek",
        "deepseek-flash",
    )
    assert route.base_url == "https://api.deepseek.com"


def test_operation_override_beats_default_without_prompt_input() -> None:
    route = resolve_provider_route(
        "skill_generation",
        environment=_environment(
            NPC_LLM_SKILL_GENERATION_PROVIDER="deepseek",
            NPC_LLM_SKILL_GENERATION_MODEL="skill-model",
        ),
    )

    assert (route.provider_id, route.model_id) == ("deepseek", "skill-model")
    assert route.source == "operation_override"


def test_official_skill_route_is_explicit_and_does_not_change_character_route() -> None:
    environment = _environment(
        NPC_LLM_PROVIDER="deepseek",
        NPC_LLM_MODEL="deepseek-flash",
        NPC_LLM_SKILL_GENERATION_PROVIDER="deepseek_official",
        NPC_LLM_SKILL_GENERATION_MODEL="deepseek-flash",
    )

    skill_route = resolve_provider_route("skill_generation", environment=environment)
    character_route = resolve_provider_route("character_generation", environment=environment)

    assert (
        skill_route.operation,
        skill_route.provider_id,
        skill_route.model_id,
        skill_route.base_url,
    ) == (
        "skill_generation",
        "deepseek_official",
        "deepseek-flash",
        "https://api.deepseek.com",
    )
    assert (character_route.provider_id, character_route.model_id) == (
        "deepseek",
        "deepseek-flash",
    )


def test_restored_opencode_go_environment_route_resolves_without_fallback() -> None:
    """Restored 2026-12-14: the new inference gateway is a supported route."""

    route = resolve_provider_route(
        "character_generation",
        environment=_environment(
            NPC_LLM_PROVIDER="opencode_go",
            NPC_LLM_MODEL="deepseek-v4.1-flash",
        ),
    )
    assert route.provider_id == "opencode_go"
    assert route.base_url == "https://opencode.ai/inference/go/openai/v1"
    assert route.profile.default_headers.get("x-opencode-session")


def test_official_route_is_restricted_to_approved_skill_model() -> None:
    with pytest.raises(ModelConfigurationError, match="restricted to the approved"):
        resolve_provider_route(
            "character_generation",
            environment=_environment(
                NPC_LLM_PROVIDER="deepseek_official",
                NPC_LLM_MODEL="deepseek-flash",
            ),
        )
    with pytest.raises(ModelConfigurationError, match="restricted to the approved"):
        resolve_provider_route(
            "skill_generation",
            environment=_environment(
                NPC_LLM_SKILL_GENERATION_PROVIDER="deepseek_official",
                NPC_LLM_SKILL_GENERATION_MODEL="deepseek-v4-flash",
            ),
        )


def test_official_profile_uses_direct_key_and_json_object_without_network() -> None:
    settings = LiveLLMSettings.from_environment(
        _environment(
            NPC_AGENT_MODEL="live",
            NPC_LLM_SKILL_GENERATION_PROVIDER="deepseek_official",
            NPC_LLM_SKILL_GENERATION_MODEL="deepseek-flash",
            NPC_LLM_API_KEY="unrelated-generic-test-key",
            DEEPSEEK_API_KEY="official-test-key",
        ),
        operation="skill_generation",
    )

    assert settings.provider == "deepseek_official"
    assert settings.model == "deepseek-flash"
    assert settings.base_url == "https://api.deepseek.com"
    assert settings.api_key == "official-test-key"
    assert settings.profile.capabilities.supports_json_object


def test_official_profile_does_not_borrow_generic_key() -> None:
    with pytest.raises(ModelConfigurationError, match="no API key is configured"):
        LiveLLMSettings.from_environment(
            _environment(
                NPC_AGENT_MODEL="live",
                NPC_LLM_SKILL_GENERATION_PROVIDER="deepseek_official",
                NPC_LLM_SKILL_GENERATION_MODEL="deepseek-flash",
                NPC_LLM_API_KEY="unrelated-generic-test-key",
            ),
            operation="skill_generation",
        )


def test_trusted_runtime_override_beats_operation_override_and_environment() -> None:
    route = resolve_provider_route(
        "skill_generation",
        environment=_environment(
            NPC_LLM_SKILL_GENERATION_PROVIDER="deepseek",
            NPC_LLM_SKILL_GENERATION_MODEL="skill-model",
        ),
        runtime_override={"provider": "openai", "model": "trusted-model"},
    )

    assert (route.provider_id, route.model_id) == ("openai", "trusted-model")
    assert route.source == "runtime_override"


def test_saved_character_studio_route_ignores_stale_operation_and_environment_routes() -> None:
    profile = resolve_provider_profile("deepseek", "user-selected-model")
    saved_route = ProviderRoute(
        operation="character_generation",
        provider_id="deepseek",
        model_id="user-selected-model",
        profile=profile,
        base_url="https://api.deepseek.com",
        source="user_settings",
    )

    route = resolve_provider_route(
        "character_generation",
        environment=_environment(
            NPC_LLM_PROVIDER="openai",
            NPC_LLM_MODEL="legacy-model",
            NPC_LLM_CHARACTER_GENERATION_PROVIDER="openai",
            NPC_LLM_CHARACTER_GENERATION_MODEL="legacy-operation-model",
            NPC_LLM_BASE_URL="https://legacy.example/v1",
        ),
        runtime_override=saved_route,
    )

    assert route == saved_route
    assert route.source == "user_settings"
    assert route.base_url == "https://api.deepseek.com"


def test_missing_operation_override_pair_fails_closed() -> None:
    with pytest.raises(ModelConfigurationError, match="must be configured together"):
        resolve_provider_route(
            "character_repair",
            environment=_environment(NPC_LLM_CHARACTER_REPAIR_PROVIDER="deepseek"),
        )


def test_unknown_provider_fails_closed_without_fallback() -> None:
    with pytest.raises(ModelConfigurationError, match="Unsupported NPC_LLM_PROVIDER"):
        resolve_provider_route(
            "character_generation", environment=_environment(NPC_LLM_PROVIDER="unknown")
        )


def test_settings_repr_redacts_secret() -> None:
    settings = LiveLLMSettings.from_environment(
        _environment(NPC_LLM_API_KEY="super-secret-test-value")
    )

    assert "super-secret-test-value" not in repr(settings)
    assert "super-secret-test-value" not in str(settings)


def test_route_rejects_invalid_model_identifier() -> None:
    with pytest.raises(ModelConfigurationError, match="NPC_LLM_MODEL"):
        resolve_provider_route("character_generation", environment=_environment(NPC_LLM_MODEL=""))


def test_base_url_credentials_are_rejected_without_network_call() -> None:
    with pytest.raises(ModelConfigurationError, match="must not contain credentials"):
        resolve_provider_route(
            "character_generation",
            environment=_environment(NPC_LLM_BASE_URL="https://user:pass@example.test/v1"),
        )
