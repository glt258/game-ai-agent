"""Actual port-3000 clicks with API requests routed to isolated Fake Provider storage."""

import copy
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_combat_authoring_names import _authoring_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2
from test_global_naming_contract import names
from web.app import create_app
from web.services.combat_designer import _authoring_c3_rule_values


@pytest.mark.skipif(os.environ.get("GLOBAL_NAMING_BROWSER_ACCEPTANCE") != "1", reason="Requires original port 3000")
def test_skill_and_constellation_name_review_clicks_persist_without_mechanic_changes(tmp_path):
    """Exercise comparison, selection, human edits, rejection and accepted-name baselines."""
    api = pytest.importorskip("playwright.sync_api")
    responses = [
        _concept_v2().model_dump(mode="json"), _authoring_response(),
        names("skill", "e", ["请把灯留下", "燕返", "Encore"]),
        names("skill", "e", ["关灯以后", "借过", "留白"]),
        names("skill", "e", ["快到家了", "Zinnia", "散场以后"]),
        names("constellation", "C2", ["明天见", "渡口", "还有半杯茶"]),
        names("constellation", "C2", ["留给周末", "折柳", "没有谜底"]),
    ]
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in responses])
    service, _ = _service(tmp_path, provider)
    evidence = Path(os.environ["GLOBAL_NAMING_ARTIFACT_DIR"])
    evidence.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        initial = client.get(url).json()
        draft = copy.deepcopy(initial["draft"])
        c3_effect, slots = _authoring_c3_rule_values(include_r=False)
        draft["numeric"] = {"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [],
                            "constellations": [{"id": f"C{i}", "name": f"旧篇章{i}", "effect": f"合成效果{i}"} for i in range(1, 7)]}
        draft["numeric"]["constellations"][2].update(effect=c3_effect, progression_modifiers={"skill_level_bonus": 3, "skill_slots": slots})
        seeded = client.put(url, json={"expected_revision": initial["revision"], "base_draft": initial["draft"], "draft": draft})
        assert seeded.status_code == 200, seeded.text
        before = seeded.json()
        unexpected = []
        request_failures = []
        with api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1050})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[1]
                if path == "settings/llm":
                    route.fulfill(json={"schema_version": "web-llm-provider-settings/0.1", "configuration_source": "user_settings", "configuration_status": "ready", "provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com", "api_key_configured": True, "api_key_masked": "••••••••", "credential_source": "user_settings", "error_code": None, "providers": []})
                    return
                if request.method != "GET" and not path.startswith(f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"):
                    unexpected.append((request.method, path))
                    route.fulfill(status=500, body="Unexpected mutation blocked")
                    return
                result = client.request(request.method, "/api/" + path, content=request.post_data_buffer, headers={"Content-Type": "application/json"})
                if result.status_code >= 400:
                    request_failures.append({"path": path, "status": result.status_code, "error": result.json()})
                route.fulfill(status=result.status_code, body=result.content, content_type="application/json")

            page.route("**/api/**", route_api)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto("http://127.0.0.1:3000/skills?character_id=char_office_006")
            page.get_by_label("打开已保存的战斗设计草稿").select_option(f"authoring:{before['draft_id']}")
            editor = page.get_by_label("可编辑创作草稿")
            api.expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(2).click()
            skill = editor.locator('[data-diagnostic-slot="e"]')
            skill.get_by_role("button", name="AI 重新命名", exact=True).click()
            card = editor.get_by_test_id("authoring-name-proposal-e")
            try:
                api.expect(card).to_contain_text("请把灯留下", timeout=15000)
            except AssertionError:
                page.screenshot(path=str(evidence / "failed-naming.png"))
                (evidence / "failed-naming.txt").write_text(page.locator("body").inner_text(), encoding="utf-8")
                pytest.fail(f"Name proposal not displayed; API errors={request_failures}; Fake calls={len(provider.requests)}")
            api.expect(card.get_by_role("region", name="e技能名称修改对比")).to_contain_text(before["draft"]["skills"]["e"]["name"])
            card.get_by_role("radio").nth(1).check()
            api.expect(card.get_by_role("region", name="e技能名称修改对比")).to_contain_text("燕返")
            card.get_by_label("e候选名称手动调整").fill("午后借一盏灯")
            card.get_by_role("button", name="保存候选名称", exact=True).click()
            api.expect(card).to_contain_text("午后借一盏灯")
            card.screenshot(path=str(evidence / "skill-name-comparison.png"))
            assert client.get(url).json()["draft"] == before["draft"]
            card.get_by_role("button", name="拒绝修改", exact=True).click()
            page.reload()
            api.expect(editor.get_by_test_id("authoring-name-proposal-e")).to_have_count(0)
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(2).click()
            skill.get_by_role("button", name="AI 重新命名", exact=True).click()
            api.expect(card).to_contain_text("关灯以后", timeout=15000)
            prompt = json.loads(provider.requests[-1]["messages"][1]["content"])
            assert "午后借一盏灯" in prompt["user_rejected_names"]["e"]
            assert prompt["previous_manual_candidate_choices"] == []
            card.get_by_role("button", name="继续调整", exact=True).click()
            card.get_by_role("button", name="生成新的名称建议", exact=True).click()
            api.expect(card).to_contain_text("快到家了", timeout=15000)
            card.get_by_role("button", name="应用并保存此名称", exact=True).click()
            page.reload()
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(2).click()
            api.expect(skill.get_by_label("E创作名称", exact=True)).to_have_value("快到家了")

            editor.locator('[data-product-step="constellations"]').click()
            editor.locator(".combat-constellation-selector button").filter(has_text="C2").click()
            constellation = editor.locator('[data-diagnostic-constellation="C2"]')
            constellation.get_by_role("button", name="AI 重新命名", exact=True).click()
            c2 = editor.get_by_test_id("authoring-name-proposal-C2")
            api.expect(c2).to_contain_text("明天见", timeout=15000)
            api.expect(c2.get_by_role("region", name="C2命座名称修改对比")).to_contain_text("旧篇章2")
            c2.get_by_role("radio").nth(2).check()
            c2.screenshot(path=str(evidence / "constellation-name-comparison.png"))
            c2.get_by_role("button", name="拒绝修改", exact=True).click()
            constellation.get_by_role("button", name="AI 重新命名", exact=True).click()
            api.expect(c2).to_contain_text("留给周末", timeout=15000)
            c2.get_by_label("C2候选名称手动调整").fill("周末留一把椅子")
            c2.get_by_role("button", name="保存候选名称", exact=True).click()
            api.expect(c2).to_contain_text("周末留一把椅子")
            c2.get_by_role("button", name="接受修改", exact=True).click()
            page.reload()
            editor.locator('[data-product-step="constellations"]').click()
            editor.locator(".combat-constellation-selector button").filter(has_text="C2").click()
            api.expect(constellation.get_by_label("C2命座名称", exact=True)).to_have_value("周末留一把椅子")
            after = client.get(url).json()
            expected = copy.deepcopy(before["draft"])
            expected["skills"]["e"]["name"] = "快到家了"
            expected["numeric"]["constellations"][1]["name"] = "周末留一把椅子"
            assert after["draft"] == expected
            page.screenshot(path=str(evidence / "refreshed-names.png"))
            assert not unexpected
            assert len(provider.requests) == 7
            browser.close()
