from __future__ import annotations

import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.services.live_jobs import LiveJobSnapshot
from web.services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
    ProviderConnectionTester,
    SecretProtectionError,
)


class TestProtector:
    def protect(self, value: str) -> str:
        return base64.b64encode(("test-wrapper:" + value).encode()).decode()

    def unprotect(self, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True).decode()
            prefix = "test-wrapper:"
            if not decoded.startswith(prefix):
                raise ValueError("invalid wrapper")
            return decoded[len(prefix):]
        except (ValueError, UnicodeDecodeError) as error:
            raise SecretProtectionError("invalid test secret") from error


def _service(tmp_path, *, environment=None, connection_handler=None):
    store = LocalLLMProviderSettingsStore(
        tmp_path / "settings" / "provider.json",
        protector=TestProtector(),
        secure_directory=lambda _path: None,
    )
    tester = ProviderConnectionTester(
        transport=httpx.MockTransport(
            connection_handler
            or (lambda _request: httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]}))
        )
    )
    return LLMProviderSettingsService(
        store,
        environment=environment or {},
        connection_tester=tester,
    )


class DeferredRegistry:
    def __init__(self):
        self.submitted = False
        self.work = None

    def submit(self, *, kind, provider, model, work, request_id, timeout_seconds=None):
        self.submitted = True
        self.work = work
        return LiveJobSnapshot(
            job_id="deferred-test-job",
            request_id=request_id,
            timeout_seconds=timeout_seconds,
            kind=kind,
            status="PENDING",
            provider=provider,
            model=model,
            poll_after_ms=1500,
            elapsed_ms=0,
        )

    def shutdown(self):
        return None


def _client(tmp_path, service, *, client_host="127.0.0.1", registry=None):
    app = create_app(
        llm_provider_settings=service,
        live_job_registry=registry,
        database_path=tmp_path / "studio.sqlite",
    )
    return TestClient(app, client=(client_host, 45555))


def test_settings_api_is_local_only_and_lists_provider_capabilities(tmp_path):
    client = _client(tmp_path, _service(tmp_path))

    response = client.get(
        "/api/settings/llm",
        headers={"Origin": "http://127.0.0.1:3000"},
    )
    remote = _client(tmp_path, _service(tmp_path), client_host="192.0.2.40").get(
        "/api/settings/llm",
        headers={"Origin": "http://127.0.0.1:3000"},
    )

    assert response.status_code == 200
    assert response.json()["configuration_status"] == "needs_configuration"
    assert {item["id"] for item in response.json()["providers"]} == {
        "deepseek", "openai", "openai_compatible", "opencode_go"
    }
    assert remote.status_code == 403
    assert remote.json()["error"]["code"] == "LLM_SETTINGS_LOCAL_ONLY"


def test_saved_retired_provider_is_readable_but_never_resolved_or_reused(tmp_path):
    # `opencode_go` was restored on 2026-12-14, so this guard now uses a provider
    # that is still unregistered to keep protecting the retired-setting path.
    path = tmp_path / "legacy-settings.json"
    path.write_text(
        json.dumps({
            "schema_version": 1,
            "provider": "retired_provider_x",
            "model": "deepseek-v4-flash",
            "base_url": "https://opencode.invalid/v1",
            "api_key_ciphertext": "unreadable-retired-key",
        }),
        encoding="utf-8",
    )
    service = _service(
        tmp_path,
        environment={
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "DEEPSEEK_API_KEY": "direct-test-key",
        },
    )
    service.store = LocalLLMProviderSettingsStore(
        path,
        protector=TestProtector(),
        secure_directory=lambda _path: None,
    )

    snapshot = service.snapshot()
    assert snapshot["configuration_status"] == "invalid"
    assert snapshot["error_code"] == "LLM_PROVIDER_UNSUPPORTED"
    assert snapshot["provider"] == "retired_provider_x"
    assert "retired_provider_x" not in {item["id"] for item in snapshot["providers"]}
    api_snapshot = _client(tmp_path, service).get("/api/settings/llm")
    assert api_snapshot.status_code == 200
    assert api_snapshot.json()["provider"] == "retired_provider_x"
    assert api_snapshot.json()["configuration_status"] == "invalid"

    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_live()
    assert getattr(raised.value, "code", None) == "LLM_PROVIDER_UNSUPPORTED"

    # Explicitly saving a supported route does not transfer the retired key.
    service.save(
        provider="deepseek",
        model="deepseek-flash",
        base_url=None,
        api_key=None,
        clear_api_key=False,
    )
    assert service.store.load().encrypted_api_key is None


def test_settings_api_rejects_non_local_origin(tmp_path):
    response = _client(tmp_path, _service(tmp_path)).get(
        "/api/settings/llm",
        headers={"Origin": "https://attacker.example"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "LLM_SETTINGS_ORIGIN_REJECTED"


def test_saved_provider_is_used_for_live_job_metadata_without_starting_provider_work(tmp_path):
    service = _service(tmp_path)
    registry = DeferredRegistry()
    client = _client(tmp_path, service, registry=registry)
    headers = {"Origin": "http://127.0.0.1:3000"}

    saved = client.put(
        "/api/settings/llm",
        headers=headers,
        json={
            "provider": "deepseek",
            "model": "selected-model",
            "base_url": None,
            "api_key": "private-api-key",
        },
    )
    response_text = saved.text
    job = client.post(
        "/api/characters/generate/jobs",
        headers=headers,
        json={
            "brief": "设计一个新角色",
            "hard_constraints": [],
            "soft_preferences": [],
            "forbidden_elements": [],
            "desired_connections": [],
        },
    )
    restarted_store = LocalLLMProviderSettingsStore(
        service.store.path,
        protector=TestProtector(),
        secure_directory=lambda _path: None,
    )
    restarted_service = LLMProviderSettingsService(restarted_store, environment={})
    restarted = _client(tmp_path, restarted_service).get(
        "/api/settings/llm",
        headers=headers,
    )

    assert saved.status_code == 200
    assert saved.json()["provider"] == "deepseek"
    assert saved.json()["api_key_configured"] is True
    assert saved.json()["api_key_masked"] == "••••••••"
    assert "private-api-key" not in response_text
    assert "api_key" not in saved.json()
    assert job.status_code == 202
    assert job.json()["provider"] == "deepseek"
    assert job.json()["model"] == "selected-model"
    assert registry.submitted is True
    assert callable(registry.work)
    assert restarted.status_code == 200
    assert restarted.json()["configuration_source"] == "user_settings"
    assert restarted.json()["model"] == "selected-model"
    assert "private-api-key" not in restarted.text


def test_missing_configuration_fails_live_job_without_offline_fallback(tmp_path):
    response = _client(tmp_path, _service(tmp_path)).post(
        "/api/characters/generate/jobs",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "brief": "设计一个新角色",
            "hard_constraints": [],
            "soft_preferences": [],
            "forbidden_elements": [],
            "desired_connections": [],
        },
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "LLM_PROVIDER_CONFIGURATION_MISSING"


def test_connection_test_returns_safe_result_without_saving_or_creating_characters(tmp_path):
    service = _service(tmp_path)
    client = _client(tmp_path, service)

    response = client.post(
        "/api/settings/llm/test",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "provider": "openai_compatible",
            "model": "test-model",
            "base_url": "http://127.0.0.1:8765/v1",
            "api_key": "temporary-api-key",
        },
    )
    after = client.get("/api/settings/llm", headers={"Origin": "http://127.0.0.1:3000"})
    saved_characters = client.get("/api/saved-characters")

    assert response.status_code == 200
    assert response.json()["outcome"] == "SUCCEEDED"
    assert response.json()["provider"] == "openai_compatible"
    assert "temporary-api-key" not in response.text
    assert after.json()["configuration_source"] == "unconfigured"
    assert saved_characters.status_code == 200
    assert saved_characters.json()["characters"] == []


def test_connection_test_failure_is_visible_and_does_not_replace_saved_config(tmp_path):
    service = _service(
        tmp_path,
        connection_handler=lambda _request: httpx.Response(
            401, json={"error": {"message": "private-api-key"}}
        ),
    )
    service.save(
        provider="deepseek", model="saved-model", base_url=None,
        api_key="saved-key", clear_api_key=False,
    )
    client = _client(tmp_path, service)

    response = client.post(
        "/api/settings/llm/test",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "provider": "deepseek",
            "model": "candidate-model",
            "api_key": "private-api-key",
        },
    )
    snapshot = client.get("/api/settings/llm", headers={"Origin": "http://127.0.0.1:3000"})
    stored = service.store.load()

    assert response.status_code == 200
    assert response.json()["outcome"] == "FAILED"
    assert response.json()["code"] == "LLM_AUTHENTICATION_FAILED"
    assert "private-api-key" not in response.text
    assert snapshot.json()["model"] == "saved-model"
    assert stored is not None
    assert service.store.decrypt_api_key(stored) == "saved-key"


def test_connection_test_hides_upstream_rejection_body_from_the_web_response(tmp_path):
    """A provider rejection body must never reach the Studio Web response.

    WHY: this reproduces a real failure where the upstream OpenAI-compatible
    endpoint answered 400 with the internal request budget and its own capacity
    limit (``max_completion_tokens=... cannot be greater than max_model_len=...``).
    The Studio only maps the HTTP status to a fixed message, so neither the
    request budget, the provider capacity, the provider error type or the API key
    may be readable in the response the browser receives.
    """

    upstream_rejection = {
        "message": "max_completion_tokens=971444 cannot be greater than max_model_len=262144",
        "type": "BadRequestError",
        "param": "max_completion_tokens",
        "code": 400,
    }
    service = _service(
        tmp_path,
        connection_handler=lambda _request: httpx.Response(400, json=upstream_rejection),
    )
    client = _client(tmp_path, service)

    response = client.post(
        "/api/settings/llm/test",
        headers={"Origin": "http://127.0.0.1:3000"},
        json={
            "provider": "openai_compatible",
            "model": "test-model",
            "base_url": "http://127.0.0.1:8765/v1",
            "api_key": "TEST_SECRET_DO_NOT_EXPOSE",
        },
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "FAILED"
    assert response.json()["code"] == "LLM_MODEL_OR_REQUEST_UNAVAILABLE"
    for leaked in (
        "max_completion_tokens",
        "max_model_len",
        "971444",
        "262144",
        "BadRequestError",
        "TEST_SECRET_DO_NOT_EXPOSE",
    ):
        assert leaked not in response.text


def test_connection_probe_sends_profile_routing_headers(monkeypatch):
    """A gateway that routes on a header must see it in the probe too.

    Regression: the connection test built its own headers and omitted the
    profile's routing header, so a headered gateway answered 400 and the UI
    reported a misleading model/request failure.
    """

    import httpx

    from agents.provider_profiles import resolve_provider_profile
    from web.services.llm_provider_settings import ProviderConnectionTester, ProviderRoute

    profile = resolve_provider_profile("opencode_go", "deepseek-v4.1-flash")
    route = ProviderRoute(
        operation="character_generation",
        provider_id=profile.logical_provider,
        model_id="deepseek-v4.1-flash",
        profile=profile,
        base_url=profile.default_base_url,
        source="user_settings",
    )
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    tester = ProviderConnectionTester(transport=httpx.MockTransport(handler))
    result = tester.test(route, "placeholder-key")

    headers = {k.lower(): v for k, v in dict(captured["headers"]).items()}
    assert headers.get("x-opencode-session")
    assert headers["authorization"] == "Bearer placeholder-key"
    assert result.outcome in {"SUCCEEDED", "FAILED"}
