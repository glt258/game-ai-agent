"""Provider routing contracts for the Studio and Combat Designer.

WHY this file exists: route settings can report environment-managed values while
the user believes a saved route was chosen. Two separate facts had to be pinned
down, so they get separate tests:

1. Which source wins when a saved setting and an environment route disagree.
2. Which generation mode the production entry point actually builds.

Scope split with the existing suites (do not duplicate them here):
``tests/test_provider_routing.py`` owns the precedence inside
``resolve_provider_route``, and ``tests/test_web_llm_provider_settings.py`` owns
the HTTP settings API across a restart. This file owns the production entry
point and the Combat Designer's single resolution point, which neither suite
covers.

Every test injects its own settings path and environment, so none of them reads
or writes the developer's real provider settings file.
"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import web.app as app_module
from persistence import PersistenceUnitOfWork
from web.services.combat_designer import CombatSkillKitDesignerApplication
from web.services.live_jobs import LiveJobSnapshot
from web.services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
)

FAKE_KEY = "unit-test-key-not-a-real-credential"


@pytest.fixture()
def settings_factory(tmp_path):
    """Build a service over an isolated settings file and explicit environment."""

    def build(environment: dict[str, str] | None = None, *, name: str = "settings.json"):
        store = LocalLLMProviderSettingsStore(path=tmp_path / name)
        return LLMProviderSettingsService(store, environment=environment or {})

    return build


@pytest.fixture()
def isolated_production(tmp_path, monkeypatch):
    """Point the production entry point at a temporary settings file.

    Returns a call function that records what ``create_app`` received, so the
    test can assert the resolved mode without building the whole Studio (which
    would load Canon data and touch the real database).
    """

    def install(environment: dict[str, str]) -> dict:
        database_path = tmp_path / "prod.db"
        for name in ("GAME_AI_AGENT_DB_PATH", "GAME_AI_AGENT_DB_FILE_IDENTITY"):
            monkeypatch.delenv(name, raising=False)
        with PersistenceUnitOfWork(database_path):
            pass

        store = LocalLLMProviderSettingsStore(path=tmp_path / "prod-settings.json")
        service = LLMProviderSettingsService(store, environment=environment)
        monkeypatch.setattr(app_module, "LLMProviderSettingsService", lambda: service)
        for name in (
            "NPC_AGENT_MODEL",
            "NPC_LLM_PROVIDER",
            "NPC_LLM_MODEL",
            "NPC_LLM_API_KEY",
            "NPC_LLM_BASE_URL",
            "OPENAI_API_KEY",
            "DEEPSEEK_API_KEY",
        ):
            monkeypatch.delenv(name, raising=False)
        for name, value in environment.items():
            monkeypatch.setenv(name, value)

        captured: dict = {}

        def capturing(**kwargs):
            captured.update(kwargs)
            return FastAPI()

        monkeypatch.setattr(app_module, "create_app", capturing)
        app_module.create_production_app(database_path=database_path)
        return captured

    return install


# --- 1. saved settings versus environment route ------------------------------


def test_saved_settings_override_the_environment_route(settings_factory):
    """A user-saved DeepSeek route must win over a stale environment route."""
    service = settings_factory(
        {"NPC_LLM_PROVIDER": "openai", "NPC_LLM_MODEL": "legacy-model"}
    )
    service.save(
        provider="deepseek",
        model="deepseek-chat",
        base_url=None,
        api_key=FAKE_KEY,
        clear_api_key=False,
    )

    resolved = service.resolve_for_live()

    assert resolved.route.provider_id == "deepseek"
    assert resolved.route.model_id == "deepseek-chat"
    assert resolved.route.base_url == "https://api.deepseek.com"
    assert resolved.source == "user_settings"


def test_restored_opencode_go_selection_is_accepted(settings_factory):
    """Restored 2026-12-14: the provider can be saved and resolved again."""

    service = settings_factory({"NPC_LLM_PROVIDER": "deepseek", "NPC_LLM_MODEL": "deepseek-chat"})
    snapshot = service.save(
        provider="opencode_go",
        model="deepseek-v4.1-flash",
        base_url=None,
        api_key=FAKE_KEY,
        clear_api_key=False,
    )
    assert snapshot["provider"] == "opencode_go"
    assert snapshot["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert snapshot["configuration_status"] != "invalid"


def test_deepseek_flash_uses_the_registered_direct_endpoint(settings_factory):
    """The provider profile, not a provider-specific gateway model map, selects the endpoint."""
    direct = settings_factory(
        {
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
            "DEEPSEEK_API_KEY": FAKE_KEY,
        },
        name="direct.json",
    )

    assert direct.resolve_for_live().route.base_url == "https://api.deepseek.com"
    assert direct.resolve_for_live().route.model_id == "deepseek-flash"


# --- 2. missing credential must not silently switch provider ----------------


def test_production_entry_rejects_a_missing_explicit_database(tmp_path):
    database_path = tmp_path / "missing-prod.db"

    with pytest.raises(
        RuntimeError,
        match="explicitly configured Studio database is unavailable",
    ):
        app_module.create_production_app(database_path=database_path)

    assert not database_path.exists()


def test_missing_key_raises_instead_of_borrowing_a_retired_environment_route(settings_factory):
    """A saved DeepSeek route without a key must not borrow stale environment credentials."""
    service = settings_factory(
        {
            "NPC_LLM_PROVIDER": "openai",
            "NPC_LLM_MODEL": "legacy-model",
            "NPC_LLM_API_KEY": FAKE_KEY,
        }
    )
    service.save(
        provider="deepseek",
        model="deepseek-chat",
        base_url=None,
        api_key=None,
        clear_api_key=False,
    )

    with pytest.raises(LLMProviderSettingsError) as raised:
        service.resolve_for_live()

    assert raised.value.code == "LLM_API_KEY_MISSING"


def test_snapshot_marks_the_source_so_the_ui_can_explain_it(settings_factory):
    """With no saved file the route is reported as environment-managed."""
    service = settings_factory({"NPC_LLM_PROVIDER": "deepseek", "NPC_LLM_MODEL": "deepseek-flash"})

    snapshot = service.snapshot()

    assert snapshot["configuration_source"] == "environment"
    assert snapshot["provider"] == "deepseek"
    assert snapshot["configuration_status"] == "missing_credentials"
    assert snapshot["error_code"] == "LLM_API_KEY_MISSING"


# --- 3. restart restores the saved configuration ----------------------------


def test_restart_restores_the_saved_provider(tmp_path):
    """A new service instance (a restart) must read back the saved DeepSeek route."""
    path = tmp_path / "restart.json"
    environment = {"NPC_LLM_PROVIDER": "deepseek", "NPC_LLM_MODEL": "deepseek-flash"}

    first = LLMProviderSettingsService(LocalLLMProviderSettingsStore(path=path), environment=environment)
    first.save(
        provider="deepseek",
        model="deepseek-chat",
        base_url=None,
        api_key=FAKE_KEY,
        clear_api_key=False,
    )

    restarted = LLMProviderSettingsService(LocalLLMProviderSettingsStore(path=path), environment=environment)
    resolved = restarted.resolve_for_live()

    assert resolved.route.provider_id == "deepseek"
    assert resolved.source == "user_settings"
    assert path.exists()


# --- 4. production generation mode -----------------------------------------


def test_production_mode_is_offline_without_an_explicit_live_request(isolated_production):
    captured = isolated_production({"NPC_AGENT_MODEL": "offline"})

    assert captured["generation_mode"] == "offline"


def test_production_mode_is_live_when_credentials_resolve(isolated_production):
    captured = isolated_production(
        {
            "NPC_AGENT_MODEL": "live",
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-chat",
            "DEEPSEEK_API_KEY": FAKE_KEY,
        }
    )

    assert captured["generation_mode"] == "live"


def test_live_without_credential_stays_live_instead_of_downgrading(isolated_production):
    """A live request without a key must stay live, not silently become offline.

    An earlier fix fell back to ``offline`` here. That is a silent downgrade: the
    operator asked for live, the Studio would quietly run the deterministic demo
    model, and generation output could look successful while no request was ever
    sent. The mode must stay ``live`` so the failure surfaces at generation time.
    """
    captured = isolated_production(
        {
            "NPC_AGENT_MODEL": "live",
            "NPC_LLM_PROVIDER": "deepseek",
            "NPC_LLM_MODEL": "deepseek-flash",
        }
    )

    assert captured["generation_mode"] == "live"
    # No credential was resolvable, so no startup snapshot exists; the deferred
    # resolver is still wired in and will report the real error on use.
    assert captured.get("live_provider_route") is None
    assert captured.get("live_api_key") is None
    assert callable(captured["llm_provider_settings"].resolve_for_live)


def test_production_entry_receives_the_shared_settings_service(isolated_production):
    """The app and the settings routes must use one service, one settings file."""
    captured = isolated_production({"NPC_AGENT_MODEL": "offline"})

    assert isinstance(captured["llm_provider_settings"], LLMProviderSettingsService)


# --- 5. Combat Designer resolves the provider in exactly one place ----------


def _combat_designer(tmp_path, *, mode, resolver):
    return CombatSkillKitDesignerApplication(
        tmp_path / "combat.db",
        world_adapter=None,
        live_provider_resolver=resolver,
        generation_mode=mode,
    )


def test_offline_mode_refuses_before_touching_any_provider(tmp_path):
    calls: list[int] = []

    def resolver():
        calls.append(1)
        raise AssertionError("offline mode must not resolve a provider")

    service = _combat_designer(tmp_path, mode="offline", resolver=resolver)

    with pytest.raises(Exception) as raised:
        service._provider_configuration()

    assert calls == []
    assert "LLM_PROVIDER_UNCONFIGURED" in str(getattr(raised.value, "code", ""))


def test_live_mode_surfaces_the_missing_key_error_unchanged(tmp_path):
    def resolver():
        raise LLMProviderSettingsError("LLM_API_KEY_MISSING", "没有可用的 API Key。", status_code=503)

    service = _combat_designer(tmp_path, mode="live", resolver=resolver)

    with pytest.raises(Exception) as raised:
        service._provider_configuration()

    assert "LLM_API_KEY_MISSING" in str(getattr(raised.value, "code", ""))


def test_provider_resolution_has_a_single_entry_point():
    """Guard against a second code path resolving a provider behind our back.

    Stage A/B/C all receive the route from ``_provider_configuration`` through
    ``_build_model``. If another site started reading ``NPC_LLM_PROVIDER`` to pick
    a provider, that invariant would break silently.
    """
    source = Path("src/web/services/combat_designer.py").read_text(encoding="utf-8")

    assert source.count('environment["NPC_LLM_PROVIDER"] = ') == 1
    assert source.count("def _provider_configuration(self)") == 1
    # The single assignment must feed the model factory, not a provider choice.
    assert 'environment["NPC_LLM_PROVIDER"] = provider_configuration.route.provider_id' in source


# --- 6. end-to-end: a saved choice reaches the Combat Designer --------------


class _PlainProtector:
    """Deterministic credential stand-in so these tests never touch Windows DPAPI."""

    def protect(self, value: str) -> str:
        return f"plain:{value}"

    def unprotect(self, blob: str) -> str:
        return blob.split(":", 1)[1]


def test_combat_designer_uses_official_route_until_studio_settings_are_saved(
    tmp_path,
):
    """The same running app must switch both operations after an explicit save."""
    store = LocalLLMProviderSettingsStore(
        path=tmp_path / "saved.json",
        protector=_PlainProtector(),
        secure_directory=lambda _path: None,
    )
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
    app = app_module.create_app(
        database_path=tmp_path / "studio.db",
        llm_provider_settings=service,
        generation_mode="live",
    )
    initial = app.state.combat_designer._provider_configuration()
    assert initial.route.operation == "skill_generation"
    assert initial.route.provider_id == "deepseek_official"
    assert initial.route.model_id == "deepseek-flash"
    assert initial.route.base_url == "https://api.deepseek.com"
    assert initial.source == "environment"
    assert initial.api_key == "official-test-key"

    service.save(
        provider="deepseek",
        model="character-saved-model",
        base_url=None,
        api_key=FAKE_KEY,
        clear_api_key=False,
    )

    resolved = app.state.combat_designer._provider_configuration()
    character_route = service.resolve_for_live()

    assert resolved.route.operation == "skill_generation"
    assert resolved.route.provider_id == "deepseek"
    assert resolved.route.model_id == "character-saved-model"
    assert resolved.route.base_url == "https://api.deepseek.com"
    assert resolved.source == character_route.source == "user_settings"
    assert resolved.api_key == FAKE_KEY
    assert resolved.api_key != initial.api_key
    assert character_route.route.operation == "character_generation"
    assert character_route.route.provider_id == "deepseek"
    assert character_route.route.model_id == "character-saved-model"
    assert character_route.api_key == FAKE_KEY
    assert app.state.combat_designer.generation_mode == "live"


# --- 7. live must never silently degrade into offline generation -----------


def test_studio_starts_in_live_mode_without_credentials(tmp_path):
    """A live request with no usable credential must still build a working app.

    The provider settings page is served by this same app, so an assembly-time
    abort would leave the user with no way to repair the configuration.
    """
    store = LocalLLMProviderSettingsStore(
        path=tmp_path / "empty.json",
        protector=_PlainProtector(),
        secure_directory=lambda _path: None,
    )
    service = LLMProviderSettingsService(
        store,
        environment={"NPC_LLM_PROVIDER": "deepseek", "NPC_LLM_MODEL": "deepseek-flash"},
    )

    app = app_module.create_app(
        database_path=tmp_path / "studio.db",
        llm_provider_settings=service,
        generation_mode="live",
    )

    assert app.state.character_generation.generation_mode == "live"
    # The settings route and the generator share one service over one file.
    assert app.state.llm_provider_settings is service


def test_unconfigured_live_model_refuses_instead_of_producing_offline_content():
    """The deferred placeholder must raise, never emit demo content.

    ``generate`` is called with ``None`` because the placeholder never inspects the
    prompt: reaching the body at all is the failure this test pins down.
    """
    from agents.errors import ModelConfigurationError
    from web.services.character_generation_v2_production import (
        _UnconfiguredLiveProviderModel,
    )

    model = _UnconfiguredLiveProviderModel("no credential configured")

    with pytest.raises(ModelConfigurationError):
        model.generate(None)


def test_offline_mode_still_works_without_credentials(tmp_path):
    """An explicit offline request keeps the original offline behaviour."""
    store = LocalLLMProviderSettingsStore(
        path=tmp_path / "offline.json",
        protector=_PlainProtector(),
        secure_directory=lambda _path: None,
    )
    service = LLMProviderSettingsService(store, environment={})

    app = app_module.create_app(
        database_path=tmp_path / "offline.db",
        llm_provider_settings=service,
        generation_mode="offline",
    )

    assert app.state.character_generation.generation_mode == "offline"
    # Offline never pretends to have a live provider.
    with pytest.raises(Exception) as raised:
        app.state.combat_designer._provider_configuration()
    assert "LLM_PROVIDER_UNCONFIGURED" in str(getattr(raised.value, "code", ""))


def test_saved_configuration_applies_without_restart(settings_factory):
    """The resolver re-reads the store on every call, so a save needs no restart."""
    service = settings_factory(
        {"NPC_LLM_PROVIDER": "deepseek", "NPC_LLM_MODEL": "deepseek-flash"}
    )
    with pytest.raises(LLMProviderSettingsError):
        service.resolve_for_live()

    service.save(
        provider="deepseek",
        model="deepseek-chat",
        base_url=None,
        api_key=FAKE_KEY,
        clear_api_key=False,
    )

    resolved = service.resolve_for_live()

    assert resolved.route.provider_id == "deepseek"
    assert resolved.route.base_url == "https://api.deepseek.com"
    assert resolved.source == "user_settings"


# --- 8. a saved configuration must take effect without a restart -----------


class _DeferredRegistry:
    """Capture submitted work instead of running it, so no provider is called."""

    def __init__(self) -> None:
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

    def shutdown(self) -> None:
        return None


def test_saving_configuration_takes_effect_without_restart(tmp_path):
    """One process must reject, then accept, around a settings save.

    This is what "no restart required" means concretely: the same app instance that
    reported a missing credential must serve an accepted job with the saved
    provider after the settings PUT, because ``prepare_live_job`` re-resolves the
    route on every submission.
    """
    store = LocalLLMProviderSettingsStore(
        path=tmp_path / "runtime.json",
        protector=_PlainProtector(),
        secure_directory=lambda _path: None,
    )
    service = LLMProviderSettingsService(store, environment={})
    registry = _DeferredRegistry()
    app = app_module.create_app(
        database_path=tmp_path / "runtime.db",
        llm_provider_settings=service,
        live_job_registry=registry,
        generation_mode="live",
    )
    headers = {"Origin": "http://127.0.0.1:3000"}
    payload = {
        "brief": "设计一个新角色",
        "hard_constraints": [],
        "soft_preferences": [],
        "forbidden_elements": [],
        "desired_connections": [],
    }

    with TestClient(app, client=("127.0.0.1", 45555)) as client:
        before = client.post("/api/characters/generate/jobs", headers=headers, json=payload)
        saved = client.put(
            "/api/settings/llm",
            headers=headers,
            json={
                "provider": "deepseek",
                "model": "deepseek-chat",
                "base_url": None,
                "api_key": FAKE_KEY,
            },
        )
        after = client.post("/api/characters/generate/jobs", headers=headers, json=payload)

    assert before.status_code == 503
    assert before.json()["error"]["code"] in {
        "LLM_API_KEY_MISSING",
        "LLM_PROVIDER_CONFIGURATION_MISSING",
    }
    assert saved.status_code == 200
    assert after.status_code == 202
    assert after.json()["provider"] == "deepseek"
    assert after.json()["model"] == "deepseek-chat"
    assert registry.submitted is True
