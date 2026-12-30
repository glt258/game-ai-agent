"""Real-browser recovery for saved role and Combat works on synthetic data."""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from fastapi.testclient import TestClient

from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringNumericEntry,
    AuthoringDraftSkill,
    CombatAuthoringNumericIRV1,
    CombatAuthoringDraftV1,
)
from knowledge import KnowledgeResolver
from persistence import PersistenceUnitOfWork
from reference_corpus.repository import CharacterReferenceRepository
from story import load_story_repository
from synthetic_combat_world import build_synthetic_combat_world
from web.app import create_app
from web.services.canon import CanonReadApplication
from web.services.combat_designer import CombatSkillKitDesignerApplication
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.llm_provider_settings import (
    LLMProviderSettingsService,
    LocalLLMProviderSettingsStore,
)
from web.services.reference_characters import ReferenceCharacterReadApplication


class _NoCallFakeProvider:
    """Keep this storage and browser scenario offline even if a route regresses."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def complete(self, **request):
        self.calls.append(request)
        raise AssertionError("My Works recovery must not call a Provider")


def _test_app(tmp_path: Path):
    """Build every app data seam against a synthetic world and temporary SQLite."""
    world_root = build_synthetic_combat_world(tmp_path / "synthetic-world")
    database_path = tmp_path / "studio.sqlite3"
    world = LocalCombatWorldAdapter(root=world_root)
    provider = _NoCallFakeProvider()
    combat = CombatSkillKitDesignerApplication(
        database_path,
        world_adapter=world,
        model_factory=lambda _route: provider,
        generation_mode="offline",
    )
    references = ReferenceCharacterReadApplication(
        repository=CharacterReferenceRepository(
            world_root / "reference_corpus" / "characters",
            manifest_policy="unmanaged",
        )
    )
    app = create_app(
        database_path=database_path,
        combat_designer_service=combat,
        combat_world_adapter=world,
        canon_service=CanonReadApplication(
            resolver=KnowledgeResolver(data_dir=world_root),
            story_repository=load_story_repository(world_root),
        ),
        reference_service=references,
        llm_provider_settings=LLMProviderSettingsService(
            store=LocalLLMProviderSettingsStore(tmp_path / "provider-settings.json"),
            environment={},
        ),
        generation_mode="offline",
        live_acceptance_enabled=False,
    )
    return TestClient(app), world_root, provider


def _make_support_name_match_striker(world_root: Path) -> None:
    """Give a second synthetic role the same display name to guard ID grouping."""
    character_path = world_root / "characters" / "characters.yaml"
    document = yaml.safe_load(character_path.read_text(encoding="utf-8"))
    support_role = next(item for item in document["characters"] if item["id"] == "test_support")
    support_role["name"]["display_name"] = "合成突击手"
    character_path.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _seed_authoring_draft(client: TestClient, character_id: str, character_name: str) -> str:
    character = client.get(f"/api/combat-designer/characters/{character_id}").json()
    skills = {
        slot: AuthoringDraftSkill(
            name=f"{character_name}{slot}",
            description="合成恢复测试技能。",
            trigger="保存后重新打开时保留。",
            actions=["保留到当前作品。"],
        )
        for slot in ("basic_attack", "passive", "e", "q", "support")
    }
    draft = CombatAuthoringDraftV1(
        run_id="phase5c-work-library-missing-run",
        character_name=character_name,
        combat_identity=character["kit"]["combat_identity"],
        skills=skills,
        numeric=CombatAuthoringNumericIRV1(values=[
            AuthoringNumericEntry(
                authoring_id="basic_attack_multiplier",
                label="普攻伤害倍率",
                value="1.25",
                unit="倍率",
            )
        ]),
    )
    with PersistenceUnitOfWork(client.app.state.saved_characters.database_path) as unit:
        record = unit.combat_skillkit_drafts.create(
            character_id,
            "combat_authoring_draft_v1",
            character["source_fingerprint"],
            draft.model_dump(mode="json"),
        )
    return record.draft_id


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("PHASE5C_WORKS_BROWSER") != "1",
    reason="Requires the original frontend on port 3000 and PHASE5C_WORKS_BROWSER=1",
)
def test_my_works_restores_role_and_combat_drafts_without_merging_identities(tmp_path):
    """Save, leave, find, reopen, and continue editing exact durable records."""
    from playwright.sync_api import expect, sync_playwright

    client, world_root, provider = _test_app(tmp_path)
    canon_path = world_root / "characters" / "characters.yaml"
    canon_before = canon_path.read_bytes()
    api_calls: list[str] = []
    frontend = os.environ.get("WEB_BASE_URL", "http://127.0.0.1:3000")

    def route_api(route):
        request = route.request
        parsed = urlsplit(request.url)
        path = f"/api{parsed.path.split('/api', 1)[-1]}"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        api_calls.append(path)
        response = client.request(
            request.method,
            path,
            content=request.post_data_buffer,
            headers={"Content-Type": "application/json"} if request.post_data_buffer else None,
        )
        route.fulfill(
            status=response.status_code,
            body=response.content,
            content_type=response.headers.get("content-type", "application/json"),
        )

    with client, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1500, "height": 1000})
        page.set_default_timeout(5000)
        dialogs = []
        dialog_policy = {"accept_next": False}

        def handle_dialog(dialog):
            dialogs.append(dialog.message)
            if dialog_policy["accept_next"]:
                dialog_policy["accept_next"] = False
                dialog.accept()
            else:
                dialog.dismiss()

        page.on("dialog", handle_dialog)
        page.route("**/api/**", route_api)

        # Studio creates a stable-Canon-linked edit draft and saves an actual field.
        page.goto(f"{frontend}/studio")
        page.get_by_role("button", name=re.compile("合成突击手")).first.click()
        page.get_by_role("button", name="修改已有角色").click()
        profile = page.get_by_role("main", name="人物档案工作区")
        name_field = profile.locator(".profile-field").first
        expect(name_field).to_contain_text("姓名")
        name_field.get_by_role("button", name="调整").click()
        name_input = name_field.get_by_label("姓名", exact=True)
        name_input.fill("保存后可找回的角色名")
        name_field.get_by_role("button", name="保存此项").click()

        proposals = client.get("/api/characters/proposals").json()["proposals"]
        saved_proposal = next(
            item
            for item in proposals
            if item["target_character_id"] == "test_striker"
        )
        proposal_id = saved_proposal["proposal_id"]
        proposal_record = client.get(f"/api/characters/proposals/{proposal_id}").json()
        assert proposal_record["proposal"]["edit_context"]["accepted_changes"]["name.display_name"] == "保存后可找回的角色名"

        # A second same-name proposal is an independent work item for the same role.
        duplicate_response = client.post(
            "/api/characters/proposals",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "proposal": proposal_record["proposal"],
            },
        )
        assert duplicate_response.status_code == 201, duplicate_response.text
        duplicate_proposal_id = duplicate_response.json()["proposal_id"]
        assert duplicate_proposal_id != proposal_id

        # The explicit Works link leaves Studio; the exact proposal link restores it.
        page.get_by_role("link", name="在我的作品中查看").click()
        works = page.get_by_test_id("my-works-page")
        expect(works).to_be_visible()
        striker_groups = page.get_by_test_id("my-work-group").filter(
            has=page.get_by_role("heading", name="合成突击手", exact=True)
        )
        expect(striker_groups).to_have_count(1)
        proposal_entries = striker_groups.locator('[data-testid="my-work-entry"][data-kind="studio-proposal"]')
        expect(proposal_entries).to_have_count(2)
        proposal_hrefs = proposal_entries.locator("a").evaluate_all(
            "anchors => anchors.map(anchor => anchor.getAttribute('href'))"
        )
        assert len(set(proposal_hrefs)) == 2
        first_proposal_entry = proposal_entries.filter(
            has=page.locator(f'a[href="/studio?proposal={proposal_id}"]')
        )
        technical_id = first_proposal_entry.locator("dd").filter(has_text=proposal_id)
        expect(technical_id).to_be_hidden()
        first_proposal_entry.get_by_text("技术详情", exact=True).click()
        expect(technical_id).to_be_visible()
        page.locator(f'a[href="/studio?proposal={proposal_id}"]').click()
        profile = page.get_by_role("main", name="人物档案工作区")
        name_field = profile.locator(".profile-field").first
        expect(name_field.get_by_text("保存后可找回的角色名", exact=False)).to_be_visible()

        # Continue editing the restored proposal, then open its exact combat role.
        adjust_name = name_field.get_by_role("button", name="调整")
        expect(adjust_name).to_be_enabled()
        adjust_name.click()
        name_input = name_field.get_by_label("姓名", exact=True)
        expect(name_input).to_have_value("保存后可找回的角色名")
        name_input.fill("恢复后继续编辑的角色名")
        name_field.get_by_role("button", name="保存此项").click()
        updated_proposal = client.get(f"/api/characters/proposals/{proposal_id}").json()
        assert updated_proposal["revision"] == saved_proposal["revision"] + 1
        assert updated_proposal["proposal"]["edit_context"]["accepted_changes"]["name.display_name"] == "恢复后继续编辑的角色名"
        _make_support_name_match_striker(world_root)
        canon_before = canon_path.read_bytes()
        page.get_by_role("link", name="打开战斗技能设计台").click()
        expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
        expect(page.get_by_test_id("combat-selected-character")).to_have_attribute(
            "data-character-id", "test_striker"
        )

        # Edit and save a Combat SkillKit Draft through the real designer controls.
        page.get_by_role("tab", name="技能编辑", exact=True).click()
        skill_name = page.get_by_label("技能名称", exact=True).first
        skill_name.fill("退出后可恢复的普攻")
        page.get_by_label("基础等级", exact=True).fill("10")
        save_button = page.get_by_role("button", name="保存为草稿", exact=True)
        expect(save_button).to_be_enabled()
        save_button.click()
        expect(page.get_by_role("status").filter(has_text="草稿已保存")).to_be_visible()

        first_list = client.get("/api/combat-designer/drafts").json()
        first_draft = next(
            item for item in first_list["drafts"]
            if item["character_id"] == "test_striker"
            and item["kit"]["skills"]["basic_attack"]["name"] == "退出后可恢复的普攻"
            and item["kit"]["skills"]["basic_attack"]["base_level"] == 10
        )
        first_draft_id = first_draft["draft_id"]

        # Seed a second SkillKit Draft for this role and another role whose display
        # name intentionally matches. Distinct IDs must remain separate entries.
        second_kit = copy.deepcopy(first_draft["kit"])
        second_kit["skills"]["basic_attack"]["name"] = "第二份草稿·普攻"
        second_response = client.post(
            "/api/combat-designer/drafts",
            json={"kit": second_kit, "source_fingerprint": second_kit["source_fingerprint"]},
        )
        assert second_response.status_code == 201, second_response.text
        second_draft_id = second_response.json()["draft_id"]
        assert second_draft_id != first_draft_id

        support_character = client.get("/api/combat-designer/characters/test_support").json()
        support_kit = copy.deepcopy(support_character["kit"])
        support_response = client.post(
            "/api/combat-designer/drafts",
            json={"kit": support_kit, "source_fingerprint": support_kit["source_fingerprint"]},
        )
        assert support_response.status_code == 201, support_response.text
        support_draft_id = support_response.json()["draft_id"]

        authoring_draft_id = _seed_authoring_draft(client, "test_striker", "合成突击手")
        assert authoring_draft_id != first_draft_id
        assert canon_path.read_bytes() == canon_before

        # Unsaved edits are guarded when switching exact saved Combat drafts.
        page.goto(f"{frontend}/skills?character_id=test_striker&draft_id={first_draft_id}")
        expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
        page.get_by_role("tab", name="技能编辑", exact=True).click()
        skill_name = page.get_by_label("技能名称", exact=True).first
        expect(skill_name).to_have_value("退出后可恢复的普攻")
        skill_name.fill("不要覆盖原作品的未保存名称")
        page.get_by_label("打开已保存的战斗设计草稿").select_option(f"skillkit:{second_draft_id}")
        assert dialogs and "未保存修改" in dialogs[-1]
        expect(page.get_by_label("技能名称", exact=True).first).to_have_value(
            "不要覆盖原作品的未保存名称"
        )
        assert client.get(f"/api/combat-designer/drafts/{first_draft_id}").json()["kit"]["skills"]["basic_attack"]["name"] == "退出后可恢复的普攻"

        current_url = page.url
        dialog_policy["accept_next"] = False
        page.get_by_role("link", name="我的作品").first.click()
        assert "未保存修改" in dialogs[-1]
        expect(page).to_have_url(current_url)
        expect(page.get_by_label("技能名称", exact=True).first).to_have_value(
            "不要覆盖原作品的未保存名称"
        )
        dialog_policy["accept_next"] = True
        page.get_by_role("link", name="我的作品").first.click()
        works = page.get_by_test_id("my-works-page")
        expect(works).to_be_visible()
        page.reload()
        expect(works).to_be_visible()
        same_name_groups = page.get_by_test_id("my-work-group").filter(
            has=page.get_by_role("heading", name="合成突击手", exact=True)
        )
        expect(same_name_groups).to_have_count(2)
        striker_group = page.get_by_test_id("my-work-group").filter(
            has=page.locator(f'a[href*="character_id=test_striker"][href*="draft_id={first_draft_id}"]')
        )
        expect(striker_group.locator('[data-kind="studio-proposal"]')).to_have_count(2)
        expect(striker_group.locator('[data-kind="combat-skillkit"]')).to_have_count(2)
        expect(striker_group.locator('[data-kind="combat-authoring"]')).to_have_count(1)
        expect(striker_group).to_contain_text("修改草稿已保存 · 尚未更新正式角色")
        authoring_entry = striker_group.locator(
            '[data-testid="my-work-entry"][data-kind="combat-authoring"]'
        ).filter(
            has=page.locator(
                f'a[href="/skills?character_id=test_striker&draft_id={authoring_draft_id}"]'
            )
        )
        authoring_technical_id = authoring_entry.locator("dd").filter(
            has_text=authoring_draft_id
        )
        expect(authoring_technical_id).to_be_hidden()
        authoring_entry.locator("details").get_by_text("技术详情", exact=True).click()
        expect(authoring_technical_id).to_be_visible()
        expect(works).not_to_contain_text("外部资料测试角色")
        assert not any("/api/reference-characters" in path for path in api_calls)

        page.locator(
            f'a[href="/skills?character_id=test_striker&draft_id={authoring_draft_id}"]'
        ).click()
        expect(page.get_by_text("已恢复已保存的 Combat 创作草稿", exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_text("已恢复已保存的 Combat 创作草稿", exact=True)).to_be_visible()
        expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
        page.get_by_role("link", name="我的作品").first.click()
        expect(works).to_be_visible()

        page.locator(
            f'a[href="/skills?character_id=test_striker&draft_id={first_draft_id}"]'
        ).click()
        expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
        page.get_by_role("tab", name="技能编辑", exact=True).click()
        expect(page.get_by_label("技能名称", exact=True).first).to_have_value("退出后可恢复的普攻")
        expect(page.get_by_label("基础等级", exact=True)).to_have_value("10")
        assert client.get(f"/api/combat-designer/drafts/{first_draft_id}").json()["kit"]["skills"]["basic_attack"]["name"] == "退出后可恢复的普攻"
        assert client.get(f"/api/combat-designer/drafts/{first_draft_id}").json()["kit"]["skills"]["basic_attack"]["base_level"] == 10
        assert client.get(f"/api/combat-designer/drafts/{second_draft_id}").json()["kit"]["skills"]["basic_attack"]["name"] == "第二份草稿·普攻"
        assert client.get(f"/api/combat-designer/drafts/{support_draft_id}").json()["character_id"] == "test_support"
        page.reload()
        expect(page.get_by_label("选择世界观角色")).to_have_value("test_striker")
        page.get_by_role("tab", name="技能编辑", exact=True).click()
        expect(page.get_by_label("技能名称", exact=True).first).to_have_value("退出后可恢复的普攻")
        expect(page.get_by_label("基础等级", exact=True)).to_have_value("10")
        page.get_by_role("link", name="我的作品").first.click()
        expect(works).to_be_visible()
        page.reload()
        expect(works).to_be_visible()
        page.locator(
            f'a[href="/skills?character_id=test_striker&draft_id={second_draft_id}"]'
        ).click()
        page.get_by_role("tab", name="技能编辑", exact=True).click()
        expect(page.get_by_label("技能名称", exact=True).first).to_have_value("第二份草稿·普攻")
        expect(page.get_by_label("基础等级", exact=True)).to_have_value("10")
        assert provider.calls == []
        assert canon_path.read_bytes() == canon_before
        browser.close()
