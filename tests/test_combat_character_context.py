"""Regression tests for Combat Designer character selection and context recovery.

These cases use the synthetic Canon injected by ``tests/conftest.py`` and a
temporary SQLite database. They guard against the roster endpoint reparsing the
same registry once per role, which made the browser's bounded load abort likely
for larger worlds.
"""

from __future__ import annotations

import copy
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import yaml
from fastapi.testclient import TestClient

from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringDraftSkill,
    CombatAuthoringDraftV1,
)
from persistence import PersistenceUnitOfWork
from synthetic_combat_world import build_synthetic_combat_world
from web.app import create_app
from web.services.combat_designer import CombatSkillKitDesignerApplication
from web.services.combat_world import LocalCombatWorldAdapter


def test_combat_roster_api_reads_registry_once_for_many_characters(
    tmp_path,
    monkeypatch,
):
    """The roster route should do bounded file I/O, independent of role count."""

    world_root = build_synthetic_combat_world(tmp_path / "synthetic-world")
    registry_path = world_root / "characters" / "characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    template = copy.deepcopy(registry["characters"][0])
    for index in range(40):
        character = copy.deepcopy(template)
        character["id"] = f"test_roster_{index:02d}"
        character["name"]["display_name"] = f"合成角色{index:02d}"
        registry["characters"].append(character)
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")

    database_path = tmp_path / "studio.sqlite3"
    adapter = LocalCombatWorldAdapter(root=world_root)
    service = CombatSkillKitDesignerApplication(database_path, world_adapter=adapter)
    app = create_app(database_path=database_path, combat_designer_service=service)
    read_counts = {registry_path.resolve(): 0}
    original_read_bytes = Path.read_bytes
    original_read_text = Path.read_text

    def count_read_bytes(path: Path, *args, **kwargs):
        resolved = path.resolve()
        if resolved in read_counts:
            read_counts[resolved] += 1
        return original_read_bytes(path, *args, **kwargs)

    def count_read_text(path: Path, *args, **kwargs):
        resolved = path.resolve()
        if resolved in read_counts:
            read_counts[resolved] += 1
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", count_read_bytes)
    monkeypatch.setattr(Path, "read_text", count_read_text)

    started = time.perf_counter()
    with TestClient(app) as client:
        response = client.get("/api/combat-designer/characters")
    elapsed_seconds = time.perf_counter() - started

    assert response.status_code == 200, response.text
    roster = response.json()["characters"]
    assert len(roster) == 44
    assert read_counts[registry_path.resolve()] == 1
    assert elapsed_seconds < 5, f"43 synthetic roles took {elapsed_seconds:.2f}s to list"


class FakeProvider:
    """Fail the test if a navigation-only workflow unexpectedly calls a model."""

    def __init__(self):
        self.calls: list[dict] = []

    def generate(self, **request):
        self.calls.append(request)
        raise AssertionError("character-context navigation must not invoke a provider")


def _authoring_payload(run_id: str, character_name: str) -> dict:
    skills = {
        slot: AuthoringDraftSkill(
            name=f"{character_name}-{slot}",
            description="合成技能说明。",
            trigger="满足合成触发条件时。",
            actions=["执行合成机制。"],
        )
        for slot in ("basic_attack", "passive", "e", "q", "support")
    }
    return CombatAuthoringDraftV1(
        run_id=run_id,
        character_name=character_name,
        combat_identity={"element": "ice"},
        skills=skills,
        core_concept={
            "core_mechanic": {"rule": "保存的核心机制。"},
            "team_synergy": {"effect": "保存的队伍协同。"},
        },
        states=["合成状态一", "合成状态二", "合成状态三"],
        r_status="UNKNOWN",
    ).model_dump(mode="json")


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("WEB_CONTEXT_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend",
)
def test_studio_to_skills_keeps_explicit_role_and_preserves_existing_drafts(tmp_path, combat_browser_url):
    """Exercise real navigation, roster retry, identity checks, and dirty switching."""

    from playwright.sync_api import expect, sync_playwright

    world_root = build_synthetic_combat_world(tmp_path / "synthetic-world")
    database_path = tmp_path / "studio.sqlite3"
    adapter = LocalCombatWorldAdapter(root=world_root)
    fake_provider = FakeProvider()
    settings = SimpleNamespace(
        route=SimpleNamespace(provider_id="deepseek", model_id="fake-context-test"),
        api_key=None,
    )
    service = CombatSkillKitDesignerApplication(
        database_path,
        world_adapter=adapter,
        live_provider_resolver=lambda: settings,
        model_factory=lambda _settings: fake_provider,
        generation_mode="live",
    )
    app = create_app(database_path=database_path, combat_designer_service=service)
    with PersistenceUnitOfWork(database_path) as unit:
        draft_b = unit.combat_skillkit_drafts.create(
            "test_support",
            "combat_authoring_draft_v1",
            "synthetic-fingerprint-test-support",
            _authoring_payload("synthetic-run-test-support", "合成节奏师"),
        )

    request_paths: list[tuple[str, str]] = []
    write_requests: list[tuple[str, str]] = []
    roster_attempts = 0
    # Fail the initial load once; retries must not depend on dev-only Strict Mode effects.
    failed_roster_attempts = {1}

    def install_api_routes(page, client):
        def route_api(route):
            nonlocal roster_attempts
            request = route.request
            parsed = urlsplit(request.url)
            path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            request_paths.append((request.method, path))
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                write_requests.append((request.method, path))
            if parsed.path == "/api/combat-designer/characters":
                roster_attempts += 1
                if roster_attempts in failed_roster_attempts:
                    route.fulfill(
                        status=503,
                        content_type="application/json",
                        json={
                            "error": {
                                "code": "SYNTHETIC_ROSTER_UNAVAILABLE",
                                "message": "合成角色列表暂时不可用。",
                                "stage": "test",
                                "retryable": True,
                                "details": {},
                                "audit": None,
                            }
                        },
                    )
                    return
            if parsed.path == "/api/settings/llm":
                route.fulfill(
                    content_type="application/json",
                    json={
                        "schema_version": "web-llm-provider-settings/0.1",
                        "configuration_source": "unconfigured",
                        "configuration_status": "needs_configuration",
                        "provider": None,
                        "model": None,
                        "base_url": None,
                        "api_key_configured": False,
                        "api_key_masked": None,
                        "credential_source": "missing",
                        "error_code": None,
                        "providers": [],
                    },
                )
                return
            response = client.request(
                request.method,
                path,
                content=request.post_data_buffer,
                headers={"Content-Type": "application/json"},
            )
            route.fulfill(
                status=response.status_code,
                body=response.content,
                content_type=response.headers.get("content-type", "application/json"),
            )

        page.route("**/api/**", route_api)

    with TestClient(app) as client:
        before_b = client.get(f"/api/combat-designer/authoring-drafts/{draft_b.draft_id}").json()
        before_count = len(client.get("/api/combat-designer/drafts").json()["authoring_drafts"])
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.add_init_script(
                f"""() => {{
                  localStorage.setItem("combat-designer:selected-character-id", "test_support");
                  localStorage.setItem("combat-designer:last-saved-draft:test_support", JSON.stringify({{kind:"authoring", draftId:{json.dumps(draft_b.draft_id)}}}));
                }}"""
            )
            install_api_routes(page, client)

            page.goto(combat_browser_url("/studio"))
            page.get_by_role("button", name="合成突击手").click()
            skill_link = page.get_by_role("link", name="打开战斗技能设计台")
            expect(skill_link).to_be_visible()
            assert skill_link.get_attribute("href") == "/skills?character_id=test_striker"
            skill_link.click()

            selected_role = page.get_by_test_id("combat-selected-character")
            expect(selected_role).to_be_visible(timeout=30000)
            expect(selected_role).to_have_attribute("data-character-id", "test_striker")
            expect(selected_role).to_contain_text("合成突击手")
            assert roster_attempts >= 2, "The one-time roster failure should be followed by the UI's bounded retry."
            expect(page.get_by_role("alert").filter(has_text="合成角色列表暂时不可用")).to_have_count(0)
            expect(page.get_by_label("打开已保存的战斗设计草稿")).to_have_value("")
            assert ("GET", "/api/combat-designer/characters/test_striker") in request_paths
            assert not any(path.endswith(f"/authoring-drafts/{draft_b.draft_id}") for _method, path in request_paths)

            page.get_by_role("button", name="重新加载角色列表").click()
            expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
            expect(page.get_by_label("选择世界观角色")).to_have_js_property("options.length", 5)
            failed_roster_attempts.add(roster_attempts + 1)
            page.get_by_role("button", name="重新加载角色列表").click()
            expect(page.get_by_role("alert").filter(has_text="合成角色列表暂时不可用")).to_be_visible()
            expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
            expect(page.get_by_label("选择世界观角色")).to_have_js_property("options.length", 5)
            page.get_by_role("button", name="重新加载角色列表").click()
            expect(page.get_by_label("选择世界观角色")).to_have_js_property("options.length", 5)

            page.reload()
            selected_role = page.get_by_test_id("combat-selected-character")
            expect(selected_role).to_be_visible(timeout=30000)
            expect(selected_role).to_have_attribute("data-character-id", "test_striker")
            expect(page.get_by_label("打开已保存的战斗设计草稿")).to_have_value("")

            page.get_by_role("tab", name="技能编辑").click()
            skill_name = page.get_by_label("技能名称")
            original_name = skill_name.input_value()
            skill_name.fill("未保存的合成名称")
            page.once("dialog", lambda dialog: dialog.dismiss())
            page.get_by_label("选择世界观角色").select_option("test_support")
            expect(page.get_by_test_id("combat-selected-character")).to_have_attribute("data-character-id", "test_striker")
            expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
            expect(page.get_by_label("技能名称")).to_have_value("未保存的合成名称")
            assert "character_id=test_striker" in page.url

            page.get_by_label("技能名称").fill(original_name)
            mismatch_page = browser.new_page(viewport={"width": 1440, "height": 1000})
            install_api_routes(mismatch_page, client)
            mismatch_page.goto(
                combat_browser_url(f"/skills?character_id=test_striker&draft_id={draft_b.draft_id}")
            )
            selected_role = mismatch_page.get_by_test_id("combat-selected-character")
            expect(selected_role).to_be_visible(timeout=30000)
            expect(selected_role).to_have_attribute("data-character-id", "test_striker")
            expect(mismatch_page.get_by_role("alert").filter(has_text="角色 ID 与草稿所属角色不一致")).to_be_visible()
            assert f"draft_id={draft_b.draft_id}" in mismatch_page.url
            assert not any(path.endswith(f"/authoring-drafts/{draft_b.draft_id}") for _method, path in request_paths)

            mismatch_page.goto(combat_browser_url("/skills?character_id=synthetic_missing_role"))
            expect(mismatch_page.get_by_role("alert").filter(has_text="未找到该角色")).to_be_visible(timeout=30000)
            expect(mismatch_page.get_by_test_id("combat-selected-character")).to_have_count(0)
            assert ("GET", "/api/combat-designer/characters/test_striker") in request_paths

            draft_page = browser.new_page(viewport={"width": 1440, "height": 1000})
            install_api_routes(draft_page, client)
            draft_page.goto(
                combat_browser_url(f"/skills?character_id=test_support&draft_id={draft_b.draft_id}")
            )
            expect(draft_page.get_by_test_id("combat-selected-character")).to_have_attribute("data-character-id", "test_support")
            expect(draft_page.locator(f'[data-draft-id="{draft_b.draft_id}"]')).to_be_visible(timeout=30000)

            empty_context = browser.new_context(viewport={"width": 1440, "height": 1000})
            empty_page = empty_context.new_page()
            install_api_routes(empty_page, client)
            empty_page.goto(combat_browser_url("/skills"))
            expect(empty_page.get_by_test_id("combat-selected-character")).to_be_visible(timeout=30000)
            after_count = len(client.get("/api/combat-designer/drafts").json()["authoring_drafts"])
            assert after_count == before_count
            assert not any(
                method == "POST" and ("/combat-designer/drafts" in path or "/authoring-draft" in path)
                for method, path in write_requests
            )
            after_b = client.get(f"/api/combat-designer/authoring-drafts/{draft_b.draft_id}").json()
            assert after_b["draft_id"] == before_b["draft_id"]
            assert after_b["revision"] == before_b["revision"] == 1
            assert after_b["draft"] == before_b["draft"]
            assert fake_provider.calls == []
            browser.close()


