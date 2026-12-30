from __future__ import annotations

import base64
import sys

import httpx
import pytest

from agents.provider_profiles import (
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
    ProviderRoute,
    resolve_provider_profile,
)
from web.services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
    ProviderConnectionTester,
    SecretProtectionError,
    SUPPORTED_WEB_PROVIDERS,
    WindowsDPAPISecretProtector,
)


class TestProtector:
    def protect(self, value: str) -> str:
        return base64.b64encode(("test-wrapper:" + value).encode()).decode()

    def unprotect(self, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True).decode()
            prefix = "test-wrapper:"
            if not decoded.startswith(prefix):
                raise ValueError("invalid test wrapper")
            return decoded[len(prefix):]
        except (ValueError, UnicodeDecodeError) as error:
            raise SecretProtectionError("invalid test secret") from error


def _store(path, *, secure_directory=None):
    return LocalLLMProviderSettingsStore(
        path,
        protector=TestProtector(),
        secure_directory=secure_directory or (lambda _path: None),
    )


def _route(
    provider: str = "openai_compatible",
    model: str = "test-model",
    base_url: str = "http://127.0.0.1:8765/v1",
) -> ProviderRoute:
    profile = resolve_provider_profile(provider, model)
    return ProviderRoute(
        operation="character_generation",
        provider_id=provider,
        model_id=model,
        profile=profile,
        base_url=base_url,
        source="user_settings",
    )


def _success_response() -> httpx.Response:
    return httpx.Response(
        200,
        headers={"x-request-id": "local-test-req-1"},
        json={
            "choices": [{"message": {"content": "OK"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
        },
    )


def test_local_settings_survive_reconstruction_without_plaintext_key(tmp_path):
    path = tmp_path / "provider-settings" / "settings.json"
    store = _store(path)
    store.save(
        provider="deepseek",
        model="user-model",
        base_url=None,
        api_key="sensitive-test-key",
        clear_api_key=False,
    )

    saved_text = path.read_text(encoding="utf-8")
    restarted_store = _store(path)
    restored = restarted_store.load()

    assert "sensitive-test-key" not in saved_text
    assert "api_key_ciphertext" in saved_text
    assert restored is not None
    assert restarted_store.decrypt_api_key(restored) == "sensitive-test-key"


def test_saved_provider_route_survives_service_restart_over_legacy_environment(tmp_path):
    path = tmp_path / "provider-settings" / "settings.json"
    environment = {
        "NPC_LLM_PROVIDER": "openai",
        "NPC_LLM_MODEL": "legacy-model",
        "NPC_LLM_API_KEY": "environment-test-key",
    }
    first_service = LLMProviderSettingsService(_store(path), environment=environment)
    first_service.save(
        provider="deepseek",
        model="deepseek-flash",
        base_url=None,
        api_key="saved-test-key",
        clear_api_key=False,
    )

    restarted_service = LLMProviderSettingsService(_store(path), environment=environment)
    snapshot = restarted_service.snapshot()
    resolved = restarted_service.resolve_for_live()

    assert snapshot["configuration_source"] == "user_settings"
    assert snapshot["configuration_status"] == "ready"
    assert snapshot["provider"] == "deepseek"
    assert snapshot["model"] == "deepseek-flash"
    assert resolved.route.provider_id == "deepseek"
    assert resolved.route.model_id == "deepseek-flash"
    assert resolved.route.source == "user_settings"
    assert resolved.api_key == "saved-test-key"


def test_invalid_saved_provider_route_fails_closed_instead_of_using_legacy_environment(tmp_path):
    path = tmp_path / "provider-settings" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        '{"schema_version":"invalid","provider":"openai",'
        '"model":"legacy-model","base_url":null,"api_key_ciphertext":null}',
        encoding="utf-8",
    )
    service = LLMProviderSettingsService(
        _store(path),
        environment={
            "NPC_LLM_PROVIDER": "openai",
            "NPC_LLM_MODEL": "legacy-model",
            "NPC_LLM_API_KEY": "environment-test-key",
        },
    )

    with pytest.raises(LLMProviderSettingsError) as error:
        service.resolve_for_live()

    assert error.value.code == "LLM_SETTINGS_INVALID"


def test_model_edit_preserves_key_and_provider_change_does_not_transfer_it(tmp_path):
    store = _store(tmp_path / "settings.json")
    store.save(
        provider="deepseek", model="model-a", base_url=None,
        api_key="saved-key", clear_api_key=False,
    )
    store.save(
        provider="deepseek", model="model-b", base_url=None,
        api_key=None, clear_api_key=False,
    )
    same_provider = store.load()
    assert same_provider is not None
    assert store.decrypt_api_key(same_provider) == "saved-key"

    store.save(
        provider="openai", model="model-c", base_url=None,
        api_key=None, clear_api_key=False,
    )
    changed_provider = store.load()
    assert changed_provider is not None
    assert changed_provider.encrypted_api_key is None


def test_non_loopback_plain_http_base_url_is_rejected(tmp_path):
    store = _store(tmp_path / "settings.json")

    with pytest.raises(LLMProviderSettingsError) as error:
        store.save(
            provider="openai_compatible",
            model="test-model",
            base_url="http://provider.example/v1",
            api_key="test-key",
            clear_api_key=False,
        )

    assert getattr(error.value, "code", None) == "LLM_BASE_URL_INVALID"
    assert not store.path.exists()


def test_saved_route_and_key_override_legacy_environment_route(tmp_path):
    store = _store(tmp_path / "settings.json")
    environment = {
        "NPC_LLM_PROVIDER": "openai",
        "NPC_LLM_MODEL": "legacy-model",
        "NPC_LLM_CHARACTER_GENERATION_PROVIDER": "openai",
        "NPC_LLM_CHARACTER_GENERATION_MODEL": "legacy-model",
        "NPC_LLM_BASE_URL": "https://legacy.example/v1",
        "NPC_LLM_API_KEY": "legacy-environment-key",
    }
    service = LLMProviderSettingsService(store, environment=environment)
    service.save(
        provider="deepseek", model="deepseek-flash", base_url=None,
        api_key="saved-provider-key", clear_api_key=False,
    )

    resolved = service.resolve_for_live()

    assert resolved.route.provider_id == "deepseek"
    assert resolved.route.model_id == "deepseek-flash"
    assert resolved.route.base_url == "https://api.deepseek.com"
    assert resolved.route.source == "user_settings"
    assert resolved.api_key == "saved-provider-key"
    assert "saved-provider-key" not in repr(resolved)


def test_saved_openai_route_uses_explicit_official_url_over_sdk_environment(tmp_path):
    store = _store(tmp_path / "settings.json")
    service = LLMProviderSettingsService(
        store,
        environment={
            "NPC_LLM_PROVIDER": "openai",
            "NPC_LLM_MODEL": "legacy-model",
            "NPC_LLM_BASE_URL": "https://legacy.example/v1",
            "NPC_LLM_API_KEY": "legacy-key",
        },
    )
    service.save(
        provider="openai", model="user-openai-model", base_url=None,
        api_key="saved-openai-key", clear_api_key=False,
    )

    resolved = service.resolve_for_live()

    assert resolved.route.provider_id == "openai"
    assert resolved.route.base_url == "https://api.openai.com/v1"
    assert resolved.api_key == "saved-openai-key"


def test_environment_mode_uses_provider_specific_credential_first(tmp_path):
    service = LLMProviderSettingsService(
        _store(tmp_path / "settings.json"),
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "configured-model",
            "NPC_LLM_API_KEY": "legacy-key",
            "DEEPSEEK_API_KEY": "direct-provider-key",
        },
    )

    resolved = service.resolve_for_live()

    assert resolved.source == "environment"
    assert resolved.route.provider_id == "deepseek"
    assert resolved.api_key == "direct-provider-key"


def test_skill_generation_uses_the_official_route_and_character_keeps_its_default(tmp_path):
    service = LLMProviderSettingsService(
        _store(tmp_path / "settings.json"),
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_SKILL_GENERATION_PROVIDER": "deepseek_official",
            "NPC_LLM_SKILL_GENERATION_MODEL": "deepseek-flash",
            "NPC_LLM_API_KEY": "unrelated-generic-test-key",
            "DEEPSEEK_API_KEY": "official-test-key",
        },
    )

    skill_configuration = service.resolve_for_live(operation="skill_generation")
    character_route = service.resolve_for_live().route

    assert (
        skill_configuration.route.operation,
        skill_configuration.route.provider_id,
        skill_configuration.route.model_id,
    ) == (
        "skill_generation",
        "deepseek_official",
        "deepseek-flash",
    )
    assert skill_configuration.route.base_url == "https://api.deepseek.com"
    assert skill_configuration.route.profile.capabilities.supports_json_object
    assert skill_configuration.api_key == "official-test-key"
    assert skill_configuration.route.source == "operation_override"
    assert (character_route.operation, character_route.model_id) == (
        "character_generation",
        "deepseek-flash",
    )


def test_stage_b_pro_experiment_route_is_explicit_allowlisted_and_reuses_the_official_key(tmp_path):
    service = LLMProviderSettingsService(
        _store(tmp_path / "settings.json"),
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_SKILL_GENERATION_PROVIDER": DEEPSEEK_OFFICIAL_PROVIDER_ID,
            "NPC_LLM_SKILL_GENERATION_MODEL": DEEPSEEK_OFFICIAL_MODEL_ID,
            "NPC_LLM_API_KEY": "unrelated-generic-test-key",
            "DEEPSEEK_API_KEY": "official-test-key",
        },
    )

    flash = service.resolve_for_live(operation="skill_generation")
    pro = service.resolve_for_skill_generation_experiment(DEEPSEEK_V4_PRO_MODEL_ID)

    assert (flash.route.provider_id, flash.route.model_id) == (
        DEEPSEEK_OFFICIAL_PROVIDER_ID,
        DEEPSEEK_OFFICIAL_MODEL_ID,
    )
    assert (pro.route.operation, pro.route.provider_id, pro.route.model_id) == (
        DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
        DEEPSEEK_OFFICIAL_PROVIDER_ID,
        DEEPSEEK_V4_PRO_MODEL_ID,
    )
    assert pro.route.base_url == flash.route.base_url == "https://api.deepseek.com"
    assert pro.route.profile == flash.route.profile
    assert pro.api_key == flash.api_key == "official-test-key"

    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_skill_generation_experiment("deepseek-unlisted")
    assert raised.value.code == "LLM_EXPERIMENT_MODEL_UNSUPPORTED"


def test_character_saved_settings_unify_character_and_skill_routes(tmp_path):
    store = _store(tmp_path / "settings.json")
    service = LLMProviderSettingsService(
        store,
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_SKILL_GENERATION_PROVIDER": "deepseek_official",
            "NPC_LLM_SKILL_GENERATION_MODEL": "deepseek-flash",
            "NPC_LLM_API_KEY": "unrelated-generic-test-key",
            "DEEPSEEK_API_KEY": "official-test-key",
        },
    )
    service.save(
        provider="deepseek",
        model="character-saved-model",
        base_url=None,
        api_key="saved-test-key",
        clear_api_key=False,
    )

    skill_configuration = service.resolve_for_live(operation="skill_generation")
    character_configuration = service.resolve_for_live()

    assert (
        skill_configuration.route.operation,
        skill_configuration.route.provider_id,
        skill_configuration.route.model_id,
    ) == (
        "skill_generation",
        "deepseek",
        "character-saved-model",
    )
    assert skill_configuration.api_key == "saved-test-key"
    assert skill_configuration.source == "user_settings"
    assert character_configuration.route.provider_id == "deepseek"
    assert character_configuration.route.model_id == "character-saved-model"
    assert character_configuration.api_key == "saved-test-key"


def test_skill_route_uses_saved_settings_and_env_fallback_never_uses_generic_key(tmp_path):
    store = _store(tmp_path / "settings.json")
    service = LLMProviderSettingsService(
        store,
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_API_KEY": "generic-test-key",
        },
    )
    service.save(
        provider="deepseek",
        model="character-saved-model",
        base_url=None,
        api_key="saved-test-key",
        clear_api_key=False,
    )

    unified = service.resolve_for_live(operation="skill_generation")
    assert (unified.route.provider_id, unified.route.model_id) == ("deepseek", "character-saved-model")
    assert unified.api_key == "saved-test-key"

    unconfigured_service = LLMProviderSettingsService(
        _store(tmp_path / "empty.json"),
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_API_KEY": "generic-test-key",
        },
    )
    with pytest.raises(LLMProviderSettingsError) as error:
        unconfigured_service.resolve_for_live(operation="skill_generation")
    assert error.value.code == "LLM_PROVIDER_CONFIGURATION_MISSING"

    missing_key_service = LLMProviderSettingsService(
        _store(tmp_path / "missing-key.json"),
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_SKILL_GENERATION_PROVIDER": "deepseek_official",
            "NPC_LLM_SKILL_GENERATION_MODEL": "deepseek-flash",
            "NPC_LLM_API_KEY": "generic-test-key",
        },
    )
    with pytest.raises(LLMProviderSettingsError) as error:
        missing_key_service.resolve_for_live(operation="skill_generation")
    assert error.value.code == "LLM_API_KEY_MISSING"


def test_skill_route_rejects_unapproved_provider_without_fallback(tmp_path):
    service = LLMProviderSettingsService(
        _store(tmp_path / "settings.json"),
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "NPC_LLM_SKILL_GENERATION_PROVIDER": "openai",
            "NPC_LLM_SKILL_GENERATION_MODEL": "gpt-4o",
            "NPC_LLM_API_KEY": "generic-test-key",
        },
    )

    with pytest.raises(LLMProviderSettingsError) as error:
        service.resolve_for_live(operation="skill_generation")
    assert error.value.code == "LLM_PROVIDER_CONFIGURATION_INVALID"


def test_official_runtime_alias_is_not_exposed_as_a_generic_settings_provider():
    assert "deepseek_official" not in SUPPORTED_WEB_PROVIDERS


def test_unconfigured_live_route_fails_instead_of_returning_offline_settings(tmp_path):
    service = LLMProviderSettingsService(
        _store(tmp_path / "settings.json"), environment={}
    )

    snapshot = service.snapshot()

    assert snapshot["configuration_status"] == "needs_configuration"
    assert snapshot["provider"] is None
    with pytest.raises(LLMProviderSettingsError) as error:
        service.resolve_for_live()
    assert getattr(error.value, "code", None) == "LLM_PROVIDER_CONFIGURATION_MISSING"


def test_partial_environment_route_is_reported_as_invalid_not_missing(tmp_path):
    service = LLMProviderSettingsService(
        _store(tmp_path / "settings.json"),
        environment={"NPC_LLM_CHARACTER_GENERATION_PROVIDER": "deepseek"},
    )

    assert service.snapshot()["configuration_status"] == "invalid"
    assert service.snapshot()["error_code"] == "LLM_PROVIDER_CONFIGURATION_INVALID"
    with pytest.raises(LLMProviderSettingsError) as error:
        service.resolve_for_live()
    assert error.value.code == "LLM_PROVIDER_CONFIGURATION_INVALID"


def test_connection_test_is_bounded_and_returns_only_safe_metadata():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-only-key"
        return _success_response()

    result = ProviderConnectionTester(
        transport=httpx.MockTransport(handler)
    ).test(_route(), "test-only-key")

    assert result.outcome == "SUCCEEDED"
    assert result.request_id == "local-test-req-1"
    assert result.total_tokens == 4
    assert "test-only-key" not in repr(result)


def test_connection_test_normalizes_provider_failure_without_echoing_body():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "sensitive-test-key"}})

    result = ProviderConnectionTester(
        transport=httpx.MockTransport(handler)
    ).test(_route(), "sensitive-test-key")

    assert result.outcome == "FAILED"
    assert result.code == "LLM_AUTHENTICATION_FAILED"
    assert "sensitive-test-key" not in result.message


def test_connection_test_rejects_response_above_body_limit():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (64 * 1024 + 1))

    result = ProviderConnectionTester(
        transport=httpx.MockTransport(handler)
    ).test(_route(), "test-only-key")

    assert result.outcome == "FAILED"
    assert result.code == "LLM_RESPONSE_TOO_LARGE"


def test_connection_test_does_not_replace_saved_credential(tmp_path):
    store = _store(tmp_path / "settings.json")
    service = LLMProviderSettingsService(
        store,
        environment={},
        connection_tester=ProviderConnectionTester(
            transport=httpx.MockTransport(lambda _request: _success_response())
        ),
    )
    service.save(
        provider="openai_compatible",
        model="saved-model",
        base_url="http://127.0.0.1:8765/v1",
        api_key="saved-key",
        clear_api_key=False,
    )

    result = service.test_connection(
        provider="openai_compatible",
        model="candidate-model",
        base_url="http://127.0.0.1:8765/v1",
        api_key="temporary-test-key",
    )

    current = store.load()
    assert result.outcome == "SUCCEEDED"
    assert current is not None
    assert store.decrypt_api_key(current) == "saved-key"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI is platform-specific")
def test_windows_dpapi_round_trip_uses_os_protected_secret_storage():
    protector = WindowsDPAPISecretProtector()
    encrypted = protector.protect("dpapi-test-secret")

    assert "dpapi-test-secret" not in encrypted
    assert protector.unprotect(encrypted) == "dpapi-test-secret"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACL protection is platform-specific")
def test_default_store_applies_restricted_acl_before_writing(tmp_path):
    store = LocalLLMProviderSettingsStore(
        tmp_path / "restricted" / "settings.json",
        protector=TestProtector(),
    )

    saved = store.save(
        provider="deepseek", model="acl-test-model", base_url=None,
        api_key="acl-test-key", clear_api_key=False,
    )

    assert store.path.exists()
    assert saved.encrypted_api_key is not None


def test_connection_failure_does_not_store_a_result_or_config(tmp_path):
    path = tmp_path / "settings.json"
    service = LLMProviderSettingsService(
        _store(path),
        environment={},
        connection_tester=ProviderConnectionTester(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(404, json={"detail": "unknown model"})
            )
        ),
    )

    result = service.test_connection(
        provider="openai_compatible",
        model="not-verified",
        base_url="http://127.0.0.1:8765/v1",
        api_key="test-key",
    )

    assert result.outcome == "FAILED"
    assert result.code == "LLM_MODEL_OR_REQUEST_UNAVAILABLE"
    assert not path.exists()

