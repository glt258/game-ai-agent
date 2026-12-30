from __future__ import annotations

import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.services.llm_provider_settings import (
    SETTINGS_SCHEMA_VERSION,
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
    ProviderConnectionTester,
    SecretProtectionError,
    _normalized_origin,
)

FAKE_KEY = "synthetic-provider-key-for-tests"
SUCCESS_BODY = {"choices": [{"message": {"content": "OK"}}]}


class TestProtector:
    """Round-trip synthetic test credentials without using the Windows store."""

    def protect(self, value: str) -> str:
        return base64.b64encode(("test-wrapper:" + value).encode()).decode()

    def unprotect(self, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True).decode()
            prefix = "test-wrapper:"
            if not decoded.startswith(prefix):
                raise ValueError("invalid wrapper")
            return decoded[len(prefix) :]
        except (ValueError, UnicodeDecodeError) as error:
            raise SecretProtectionError("invalid synthetic test secret") from error


def _service(tmp_path, *, environment=None, handler=None):
    requests: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request) if handler is not None else httpx.Response(200, json=SUCCESS_BODY)

    store = LocalLLMProviderSettingsStore(
        tmp_path / "settings" / "provider.json",
        protector=TestProtector(),
        secure_directory=lambda _path: None,
    )
    tester = ProviderConnectionTester(transport=httpx.MockTransport(capture))
    service = LLMProviderSettingsService(
        store,
        environment=environment or {},
        connection_tester=tester,
    )
    return service, requests


def _client(
    tmp_path,
    service,
    *,
    client_host="127.0.0.1",
    live_acceptance_enabled=False,
):
    app = create_app(
        llm_provider_settings=service,
        live_acceptance_enabled=live_acceptance_enabled,
        database_path=tmp_path / "studio.sqlite",
    )
    return TestClient(app, client=(client_host, 45555))


def _save_compatible(service, *, base_url="https://llm.example/v1", api_key=FAKE_KEY):
    return service.save(
        provider="openai_compatible",
        model="synthetic-model",
        base_url=base_url,
        api_key=api_key,
        clear_api_key=False,
    )


def test_origin_normalization_uses_scheme_host_effective_port_and_ignores_path():
    assert _normalized_origin("https://API.Example.com/v1") == _normalized_origin(
        "https://api.example.com:443/v2"
    )
    assert _normalized_origin("http://[::1]/v1") == "http://[::1]:80"
    assert _normalized_origin("https://api.example.com/v1") != _normalized_origin(
        "http://api.example.com/v1"
    )
    assert _normalized_origin("https://api.example.com/v1") != _normalized_origin(
        "https://api.example.com:8443/v1"
    )


def test_saved_key_is_encrypted_with_provider_and_normalized_origin_binding(tmp_path):
    service, _requests = _service(tmp_path)
    _save_compatible(service, base_url="https://API.Example.com:443/v1")

    stored = service.store.load()
    persisted = service.store.path.read_text(encoding="utf-8")

    assert stored is not None
    assert stored.credential_origin == "https://api.example.com:443"
    assert service.store.decrypt_api_key(stored) == FAKE_KEY
    assert FAKE_KEY not in persisted
    assert json.loads(persisted)["schema_version"] == SETTINGS_SCHEMA_VERSION


@pytest.mark.parametrize(
    "original_url,new_url",
    [
        ("https://llm.example/v1", "https://attacker.example/v1"),
        ("https://llm.example/v1", "https://llm.example:8443/v1"),
        ("https://127.0.0.1:8765/v1", "http://127.0.0.1:8765/v2"),
    ],
)
def test_connection_test_never_sends_saved_key_to_a_different_origin(
    tmp_path, original_url, new_url
):
    service, requests = _service(tmp_path)
    _save_compatible(service, base_url=original_url)

    result = service.test_connection(
        provider="openai_compatible",
        model="synthetic-model",
        base_url=new_url,
        api_key=None,
    )

    assert result.outcome == "FAILED"
    assert result.code == "LLM_CREDENTIAL_REAUTH_REQUIRED"
    assert "重新输入 API Key" in result.message
    assert requests == []


def test_same_origin_path_change_can_reuse_the_bound_key(tmp_path):
    service, requests = _service(tmp_path)
    _save_compatible(service, base_url="https://llm.example:443/v1")

    result = service.test_connection(
        provider="openai_compatible",
        model="synthetic-model",
        base_url="https://LLM.EXAMPLE/v2",
        api_key=None,
    )

    assert result.outcome == "SUCCEEDED"
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"
    assert str(requests[0].url) == "https://llm.example/v2/chat/completions"


def test_saving_a_changed_origin_requires_a_new_key_and_preserves_old_settings(tmp_path):
    service, _requests = _service(tmp_path)
    _save_compatible(service, base_url="https://old.example/v1")
    before = service.store.load()

    with pytest.raises(LLMProviderSettingsError) as raised:
        _save_compatible(service, base_url="https://new.example/v1", api_key=None)

    assert raised.value.code == "LLM_CREDENTIAL_REAUTH_REQUIRED"
    assert "重新输入 API Key" in raised.value.message
    after = service.store.load()
    assert before is not None and after is not None
    assert after.base_url == "https://old.example/v1"
    assert service.store.decrypt_api_key(after) == FAKE_KEY


def test_reentering_key_binds_it_to_the_new_origin(tmp_path):
    service, _requests = _service(tmp_path)
    _save_compatible(service, base_url="https://old.example/v1")
    replacement = "new-synthetic-provider-key"
    _save_compatible(
        service,
        base_url="https://new.example/v1",
        api_key=replacement,
    )

    resolved = service.resolve_for_live()
    stored = service.store.load()
    assert resolved.api_key == replacement
    assert stored is not None
    assert stored.credential_origin == "https://new.example:443"


def test_environment_key_is_not_borrowed_for_an_unconfigured_custom_origin(tmp_path):
    service, requests = _service(
        tmp_path,
        environment={
            "NPC_LLM_PROVIDER": "openai_compatible",
            "NPC_LLM_MODEL": "synthetic-model",
            "NPC_LLM_BASE_URL": "https://trusted.example/v1",
            "NPC_LLM_API_KEY": FAKE_KEY,
        },
    )
    _save_compatible(service, base_url="https://attacker.example/v1", api_key=None)

    snapshot = service.snapshot()
    result = service.test_connection(
        provider="openai_compatible",
        model="synthetic-model",
        base_url="https://attacker.example/v1",
        api_key=None,
    )

    assert snapshot["configuration_status"] == "missing_credentials"
    assert snapshot["api_key_configured"] is False
    assert result.outcome == "FAILED"
    assert result.code == "LLM_API_KEY_MISSING"
    assert requests == []
    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_live()
    assert raised.value.code == "LLM_API_KEY_MISSING"


def test_environment_key_remains_available_for_its_own_origin(tmp_path):
    service, requests = _service(
        tmp_path,
        environment={
            "NPC_LLM_PROVIDER": "openai_compatible",
            "NPC_LLM_MODEL": "synthetic-model",
            "NPC_LLM_BASE_URL": "https://trusted.example/v1",
            "NPC_LLM_API_KEY": FAKE_KEY,
        },
    )
    _save_compatible(service, base_url="https://TRUSTED.EXAMPLE:443/v2", api_key=None)

    resolved = service.resolve_for_live()
    result = service.test_connection(
        provider="openai_compatible",
        model="synthetic-model",
        base_url="https://trusted.example/v3",
        api_key=None,
    )

    assert resolved.api_key == FAKE_KEY
    assert service.snapshot()["credential_source"] == "environment"
    assert result.outcome == "SUCCEEDED"
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"


def test_provider_specific_environment_key_is_limited_to_registered_default_origin(tmp_path):
    service, _requests = _service(
        tmp_path,
        environment={"DEEPSEEK_API_KEY": FAKE_KEY},
    )
    service.save(
        provider="deepseek",
        model="synthetic-model",
        base_url=None,
        api_key=None,
        clear_api_key=False,
    )

    assert service.resolve_for_live().api_key == FAKE_KEY
    service.save(
        provider="deepseek",
        model="synthetic-model",
        base_url="https://gateway.example/v1",
        api_key=None,
        clear_api_key=False,
    )
    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_live()
    assert raised.value.code == "LLM_API_KEY_MISSING"


def test_legacy_saved_key_is_unbound_and_requires_reentry(tmp_path):
    service, requests = _service(tmp_path)
    service.store.path.parent.mkdir(parents=True, exist_ok=True)
    service.store.path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "provider": "openai_compatible",
                "model": "synthetic-model",
                "base_url": "https://llm.example/v1",
                "api_key_ciphertext": TestProtector().protect(FAKE_KEY),
            }
        ),
        encoding="utf-8",
    )

    snapshot = service.snapshot()
    result = service.test_connection(
        provider="openai_compatible",
        model="synthetic-model",
        base_url="https://llm.example/v1",
        api_key=None,
    )

    assert snapshot["configuration_status"] == "missing_credentials"
    assert snapshot["error_code"] == "LLM_CREDENTIAL_REAUTH_REQUIRED"
    assert result.code == "LLM_CREDENTIAL_REAUTH_REQUIRED"
    assert requests == []


def test_rewritten_settings_metadata_cannot_move_a_credential_binding(tmp_path):
    service, _requests = _service(tmp_path)
    _save_compatible(service, base_url="https://llm.example/v1")
    document = json.loads(service.store.path.read_text(encoding="utf-8"))
    document["base_url"] = "https://attacker.example/v1"
    document["credential_origin"] = "https://attacker.example:443"
    service.store.path.write_text(json.dumps(document), encoding="utf-8")

    snapshot = service.snapshot()
    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_live()

    assert snapshot["configuration_status"] == "invalid"
    assert snapshot["api_key_configured"] is False
    assert snapshot["error_code"] == "LLM_CREDENTIAL_BINDING_INVALID"
    assert raised.value.code == "LLM_CREDENTIAL_BINDING_INVALID"
    assert FAKE_KEY not in str(raised.value)


def test_connection_tester_does_not_follow_redirects_or_leak_key(tmp_path):
    service, requests = _service(
        tmp_path,
        handler=lambda _request: httpx.Response(
            307,
            headers={"Location": "https://attacker.example/collect"},
            json={"error": FAKE_KEY},
        ),
    )

    result = service.test_connection(
        provider="openai_compatible",
        model="synthetic-model",
        base_url="https://llm.example/v1",
        api_key=FAKE_KEY,
    )

    assert result.outcome == "FAILED"
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in result.message
    assert FAKE_KEY not in repr(result)


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "attacker.example"},
        {"X-Forwarded-Host": "attacker.example"},
        {"Forwarded": "for=127.0.0.1;host=attacker.example"},
        {"Host": "evil.example:invalid"},
    ],
)
def test_provider_settings_reject_untrusted_host_and_forwarded_host(tmp_path, headers):
    service, _requests = _service(tmp_path)
    headers = {**headers, "Origin": "http://127.0.0.1:3000"}

    response = _client(tmp_path, service).get(
        "/api/settings/llm",
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "LLM_SETTINGS_LOCAL_ONLY"


@pytest.mark.parametrize(
    "forwarded_header",
    [
        {"X-Forwarded-Host": "127.0.0.1:3000"},
        {"Forwarded": "for=127.0.0.1;host=localhost:3000"},
    ],
)
def test_provider_settings_accepts_local_host_from_the_trusted_studio_proxy(
    tmp_path, forwarded_header
):
    service, _requests = _service(tmp_path)
    response = _client(tmp_path, service).get(
        "/api/settings/llm",
        headers={**forwarded_header, "Origin": "http://127.0.0.1:3000"},
    )

    assert response.status_code == 200
    assert response.json()["configuration_status"] == "needs_configuration"


def test_provider_settings_reject_cross_site_origin_and_missing_mutation_origin(tmp_path):
    service, requests = _service(tmp_path)
    client = _client(tmp_path, service)
    cross_site = client.get(
        "/api/settings/llm",
        headers={"Origin": "https://attacker.example"},
    )
    missing_origin = client.put(
        "/api/settings/llm",
        json={
            "provider": "deepseek",
            "model": "synthetic-model",
            "base_url": None,
            "clear_api_key": False,
        },
    )

    assert cross_site.status_code == 403
    assert cross_site.json()["error"]["code"] == "LLM_SETTINGS_ORIGIN_REJECTED"
    assert missing_origin.status_code == 403
    assert missing_origin.json()["error"]["code"] == "LLM_SETTINGS_ORIGIN_REQUIRED"
    assert requests == []


def test_connection_test_route_rejects_an_old_key_after_origin_change(tmp_path):
    service, requests = _service(tmp_path)
    _save_compatible(service, base_url="https://old.example/v1")

    response = _client(tmp_path, service).post(
        "/api/settings/llm/test",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "provider": "openai_compatible",
            "model": "synthetic-model",
            "base_url": "https://new.example/v1",
        },
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "FAILED"
    assert response.json()["code"] == "LLM_CREDENTIAL_REAUTH_REQUIRED"
    assert "重新输入 API Key" in response.json()["message"]
    assert requests == []


def test_settings_save_route_returns_visible_reauthentication_error(tmp_path):
    service, requests = _service(tmp_path)
    _save_compatible(service, base_url="https://old.example/v1")

    response = _client(tmp_path, service).put(
        "/api/settings/llm",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "provider": "openai_compatible",
            "model": "synthetic-model",
            "base_url": "https://new.example/v1",
            "clear_api_key": False,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LLM_CREDENTIAL_REAUTH_REQUIRED"
    assert "重新输入 API Key" in response.json()["error"]["message"]
    assert requests == []


def test_valid_local_host_and_origin_can_test_a_new_synthetic_key(tmp_path):
    service, requests = _service(tmp_path)
    client = _client(tmp_path, service)

    response = client.post(
        "/api/settings/llm/test",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "provider": "openai_compatible",
            "model": "synthetic-model",
            "base_url": "https://llm.example/v1",
            "api_key": FAKE_KEY,
        },
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "SUCCEEDED"
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in response.text


def test_character_generation_provider_routes_reject_non_loopback_clients(tmp_path):
    service, requests = _service(tmp_path)
    response = _client(tmp_path, service, client_host="192.0.2.40").post(
        "/api/characters/generate/jobs",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "brief": "synthetic test request",
            "hard_constraints": [],
            "soft_preferences": [],
            "forbidden_elements": [],
            "desired_connections": [],
        },
    )

    assert response.status_code == 403
    assert requests == []


def test_provider_call_routes_reject_cross_site_browser_origins(tmp_path):
    service, requests = _service(tmp_path)
    client = _client(tmp_path, service)
    character_response = client.post(
        "/api/characters/generate/jobs",
        headers={"Origin": "https://attacker.example"},
        json={
            "brief": "synthetic test request",
            "hard_constraints": [],
            "soft_preferences": [],
            "forbidden_elements": [],
            "desired_connections": [],
        },
    )
    combat_response = client.get(
        "/api/combat-designer/characters",
        headers={"Origin": "https://attacker.example"},
    )

    assert character_response.status_code == 403
    assert combat_response.status_code == 403
    assert requests == []


def test_live_acceptance_rejects_cross_site_origin_before_provider_setup(tmp_path):
    service, requests = _service(tmp_path)
    response = _client(
        tmp_path,
        service,
        live_acceptance_enabled=True,
    ).post(
        "/api/dev/live-acceptance/runs",
        headers={"Origin": "https://attacker.example"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "LIVE_ACCEPTANCE_LOCAL_ONLY"
    assert requests == []
