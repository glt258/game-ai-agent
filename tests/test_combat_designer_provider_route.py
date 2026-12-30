from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import web.services.combat_designer as combat_designer_module
from agents.model_factory import resolve_provider_route
from web.services.combat_designer import CombatSkillKitDesignerApplication


def test_studio_wrapper_configures_direct_character_and_official_skill_routes():
    wrapper = Path(__file__).parents[1] / "scripts" / "studio" / "run_local_studio_task.ps1"
    source = wrapper.read_text(encoding="utf-8")

    assert "$env:NPC_LLM_SKILL_GENERATION_PROVIDER = 'deepseek_official'" in source
    assert "$env:NPC_LLM_SKILL_GENERATION_MODEL = 'deepseek-flash'" in source
    assert "$env:NPC_LLM_PROVIDER = 'deepseek'" in source
    assert "$env:NPC_LLM_MODEL = 'deepseek-flash'" in source


def test_combat_designer_model_factory_uses_the_resolved_skill_operation(
    monkeypatch,
    tmp_path,
):
    environment = {
        "NPC_LLM_PROVIDER": "deepseek",
        "NPC_LLM_MODEL": "deepseek-flash",
        "NPC_LLM_SKILL_GENERATION_PROVIDER": "deepseek_official",
        "NPC_LLM_SKILL_GENERATION_MODEL": "deepseek-flash",
    }
    route = resolve_provider_route("skill_generation", environment=environment)
    configuration = SimpleNamespace(route=route, api_key="test-only-key")
    captured = {}
    sentinel = object()

    def fake_model_factory(
        values,
        *,
        mode_override,
        operation,
        runtime_route,
        api_key_override,
    ):
        captured.update(
            values=values,
            mode_override=mode_override,
            operation=operation,
            runtime_route=runtime_route,
            api_key_override=api_key_override,
        )
        return sentinel

    monkeypatch.setattr(
        combat_designer_module,
        "character_model_from_environment",
        fake_model_factory,
    )
    monkeypatch.setenv("NPC_LLM_BASE_URL", "https://legacy.example/v1")
    monkeypatch.setenv("NPC_LLM_TRANSPORT", "responses")
    monkeypatch.setenv("NPC_LLM_STRUCTURED_OUTPUT", "none")
    service = CombatSkillKitDesignerApplication(
        tmp_path / "unused.db",
        generation_mode="live",
    )

    model = service._build_model(configuration)

    assert model is sentinel
    assert captured["operation"] == "skill_generation"
    assert captured["runtime_route"] is route
    assert captured["api_key_override"] == "test-only-key"
    assert route.provider_id == "deepseek_official"
    assert route.model_id == "deepseek-flash"
    assert route.base_url == "https://api.deepseek.com"
    assert captured["values"]["NPC_LLM_PROVIDER"] == "deepseek_official"
    assert captured["values"]["NPC_LLM_MODEL"] == "deepseek-flash"
    assert captured["values"]["NPC_LLM_BASE_URL"] == "https://api.deepseek.com"
    assert "NPC_LLM_TRANSPORT" not in captured["values"]
    assert "NPC_LLM_STRUCTURED_OUTPUT" not in captured["values"]
