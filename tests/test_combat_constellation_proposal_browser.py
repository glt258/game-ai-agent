"""Real-page checks for editing C1-C6 before a candidate reaches the draft."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _name_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2

from web.app import create_app
from web.services.combat_designer import _authoring_c3_rule_values


def _capture(surface, name: str) -> None:
    """Keep optional visual evidence outside the shared Playwright output folder."""
    root = os.environ.get("COMBAT_REVIEW_ARTIFACT_DIR")
    if root:
        directory = Path(root)
        directory.mkdir(parents=True, exist_ok=True)
        surface.screenshot(path=str(directory / name))


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_CONSTELLATION_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the original port 3000 UI and local Chromium",
)
def test_pending_constellations_edit_rename_redesign_accept_and_reject_on_original_page(tmp_path):
    """Use mouse clicks, a Fake Provider and isolated SQLite through the real UI."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    concept = _concept_v2()
    authoring = _authoring_response()
    c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
    original_constellations = [
        {"id": f"C{index}", "name": f"正式旧名{index}", "effect": f"正式旧效果{index}"}
        for index in range(1, 7)
    ]
    original_constellations[2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    initial_numeric = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": original_constellations,
        "rotations": [],
    }
    group_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"待审新名{index}", "effect": f"待审新机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }

    def one_name(target_id: str, name: str) -> dict:
        return {
            "schema_version": "combat_authoring_name_ir_v1",
            "target_type": "constellation",
            "target_id": target_id,
            "items": [{
                "target_id": target_id,
                "candidates": [{
                    "name": name,
                    "rationale": "命名来自人物日常语气和独立意象。",
                    "style": "轻松口语",
                    "theme_association": "角色表达气质",
                }],
            }],
        }

    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(group_response, ensure_ascii=False), "stop"),
        (json.dumps(one_name("C2", "今天先不散场"), ensure_ascii=False), "stop"),
        (json.dumps(one_name("C2", "今天再坐一会儿"), ensure_ascii=False), "stop"),
        (json.dumps(one_name("C2", "笑话还没说完"), ensure_ascii=False), "stop"),
        (json.dumps(one_name("C3", "留给明天的逗号"), ensure_ascii=False), "stop"),
        (json.dumps({
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": [{"id": "C4", "name": "模型尝试改名", "effect": "重新设计后的 C4 机制。"}],
            "rotations": [],
        }, ensure_ascii=False), "stop"),
        (json.dumps({"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [],
                     "constellations": [{"id": "C4", "name": "不得覆盖名称", "effect": "重新设计后的 C4 机制。"}]}, ensure_ascii=False), "stop"),
        (json.dumps(one_name("C1", "明天也有好天气"), ensure_ascii=False), "stop"),
        (json.dumps({"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [],
                     "constellations": [{"id": "C1", "name": "不得覆盖已选名称", "effect": "已保存命座的新机制。"}]}, ensure_ascii=False), "stop"),
        (json.dumps(_name_response("skill", "e", ["e"], "街角"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        seeded = {**initial["draft"], "numeric": initial_numeric}
        saved = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": seeded,
        })
        assert saved.status_code == 200, saved.text
        before = saved.json()
        previous_revision = before["revision"]
        unexpected = []
        failures = {"name": False, "review": False, "message": ""}

        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[-1]
                failure = "name" if path.endswith("/propose-name") else "review" if path.endswith("/constellations/review") else None
                if failure and failures[failure]:
                    failures[failure] = False
                    stale_payload = json.loads(request.post_data_buffer)
                    stale_payload["expected_revision"] -= 1
                    conflict = client.request(request.method, "/api/" + path, json=stale_payload)
                    assert conflict.status_code == 409, conflict.text
                    failures["message"] = conflict.json()["error"]["message"]
                    route.fulfill(status=409, json=conflict.json())
                    return
                if request.method != "GET" and not path.startswith(
                    f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"
                ):
                    unexpected.append((request.method, path))
                    route.fulfill(status=500, body="Blocked unexpected mutation")
                    return
                if path == "settings/llm":
                    route.fulfill(json={
                        "schema_version": "web-llm-provider-settings/0.1",
                        "configuration_source": "user_settings",
                        "configuration_status": "ready",
                        "provider": "deepseek",
                        "model": "deepseek-flash",
                        "base_url": "https://api.deepseek.com",
                        "api_key_configured": True,
                        "api_key_masked": "••••••••",
                        "credential_source": "user_settings",
                        "error_code": None,
                        "providers": [],
                    })
                    return
                response = client.request(
                    request.method,
                    "/api/" + path,
                    content=request.post_data_buffer,
                    headers={"Content-Type": "application/json"},
                )
                route.fulfill(
                    status=response.status_code,
                    body=response.content,
                    content_type=response.headers.get("content-type", "application/json"),
                )

            page.route("**/api/**", route_api)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto("http://127.0.0.1:3000/skills?character_id=test_striker")
            page.get_by_label("打开已保存的战斗设计草稿").select_option(
                value=f"authoring:{before['draft_id']}"
            )
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            editor.get_by_role("button", name="AI 重新设计六命座", exact=True).click()
            proposal = editor.get_by_role("region", name="数值与命座提案", exact=True)
            expect(proposal).to_be_visible(timeout=15000)
            parent_attempt_id = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]["attempt_id"]

            c1 = proposal.locator('[data-constellation-id="C1"]')
            c1.get_by_label("C1待审命座名称").fill("手写给周末")
            c1.get_by_role("button", name="保存候选修改").click()
            expect(c1.get_by_label("C1待审命座名称")).to_have_value("手写给周末")
            assert client.get(draft_url).json()["draft"]["numeric"]["constellations"][0]["name"] == "正式旧名1"

            c2 = proposal.locator('[data-constellation-id="C2"]')
            editor.get_by_text("命名偏好（可选）", exact=True).click()
            editor.get_by_label("AI 命名补充偏好").fill("不要拼接式标题。")
            c2.get_by_role("button", name="AI 重新命名 C2", exact=True).click()
            c2_names = editor.get_by_test_id("authoring-name-proposal-C2")
            expect(c2_names).to_be_visible(timeout=15000)
            name_diff = c2_names.get_by_role("region", name="C2命座名称修改对比", exact=True)
            expect(name_diff).to_be_visible()
            expect(name_diff).to_contain_text("待审新名2")
            expect(name_diff).to_contain_text("今天先不散场")
            _capture(c2_names, "pending-name-diff.png")
            c2_name_request = json.loads(provider.requests[-1]["messages"][1]["content"])
            assert c2_name_request["source_constellation_proposal_attempt_id"] == parent_attempt_id
            assert c2_name_request["target_content"][0]["effect"] == "待审新机制2"
            assert c2_name_request["existing_constellation_names"]["C4"] == "待审新名4"
            assert c2_name_request["user_preference"] == "不要拼接式标题。"
            assert "weapon_design" in c2_name_request["character_creative_context"]["sources"]["character_profile"]["facts"]
            c2_names.get_by_role("button", name="拒绝修改", exact=True).click()
            expect(c2.get_by_label("C2待审命座名称")).to_have_value("待审新名2")
            c2.get_by_role("button", name="AI 重新命名 C2", exact=True).click()
            expect(c2_names).to_be_visible(timeout=15000)
            c2_names.get_by_role("button", name="继续调整", exact=True).click()
            c2_names.get_by_label("C2名称调整要求").fill("多一点日常幽默。")
            failures["name"] = True
            c2_names.get_by_role("button", name="生成新的名称建议", exact=True).click()
            expect(c2_names.get_by_role("alert").filter(has_text=failures["message"])).to_be_visible()
            expect(c2_names.get_by_role("alert").filter(has_text=failures["message"])).to_be_in_viewport()
            expect(c2_names).to_contain_text("今天再坐一会儿")
            c2_names.get_by_role("button", name="生成新的名称建议", exact=True).click()
            expect(c2_names).to_contain_text("笑话还没说完", timeout=15000)
            c2_names.get_by_role("button", name="接受修改", exact=True).click()
            expect(c2.get_by_label("C2待审命座名称")).to_have_value("笑话还没说完")

            c3 = proposal.locator('[data-constellation-id="C3"]')
            fixed_c3 = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]["numeric"]["constellations"][2]
            c3.get_by_role("button", name="AI 重新命名 C3", exact=True).click()
            c3_names = editor.get_by_test_id("authoring-name-proposal-C3")
            expect(c3_names).to_be_visible(timeout=15000)
            c3_names.get_by_role("button", name="接受修改", exact=True).click()
            c3_pending = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]["numeric"]["constellations"][2]
            assert c3_pending["name"] == "留给明天的逗号"
            assert c3_pending["effect"] == fixed_c3["effect"] == c3_effect
            assert c3_pending["progression_modifiers"] == fixed_c3["progression_modifiers"]

            c4 = proposal.locator('[data-constellation-id="C4"]')
            c4.get_by_label("C4待审命座名称").fill("四号周末")
            c4.get_by_role("button", name="保存候选修改").click()
            c4.get_by_role("button", name="AI 重设计 C4 机制", exact=True).click()
            mechanism_diff = editor.get_by_role("region", name="C4命座机制修改对比", exact=True)
            expect(mechanism_diff).to_be_visible(timeout=15000)
            expect(c4.get_by_label("C4待审命座机制")).to_have_value("待审新机制4")
            expect(mechanism_diff).to_contain_text("待审新机制4")
            expect(mechanism_diff).to_contain_text("重新设计后的 C4 机制。")
            _capture(mechanism_diff, "pending-mechanic-diff.png")
            mechanism_diff.get_by_role("button", name="拒绝修改", exact=True).click()
            expect(c4.get_by_label("C4待审命座机制")).to_have_value("待审新机制4")
            c4.get_by_role("button", name="AI 重设计 C4 机制", exact=True).click()
            expect(mechanism_diff).to_be_visible(timeout=15000)
            page.reload()
            expect(mechanism_diff).to_be_visible(timeout=30000)
            expect(c4.get_by_label("C4待审命座机制")).to_have_value("待审新机制4")
            failures["review"] = True
            mechanism_diff.get_by_role("button", name="接受修改", exact=True).click()
            expect(editor.get_by_text(failures["message"], exact=True)).to_be_visible()
            expect(editor.get_by_text(failures["message"], exact=True)).to_be_in_viewport()
            expect(c4.get_by_label("C4待审命座机制")).to_have_value("待审新机制4")
            mechanism_diff.get_by_role("button", name="接受修改", exact=True).click()
            expect(c4.get_by_label("C4待审命座机制")).to_have_value("重新设计后的 C4 机制。")
            expect(c4.get_by_label("C4待审命座名称")).to_have_value("四号周末")

            c1.get_by_role("button", name="使用 C1 建议", exact=True).click()
            expect(c1).to_have_attribute("data-constellation-status", "APPLIED")
            editor.locator(".combat-constellation-selector button").filter(has_text="C1").click()
            saved_c1 = editor.locator('[data-diagnostic-constellation="C1"]')
            saved_c1.get_by_role("button", name="AI 重新命名", exact=True).click()
            saved_names = editor.get_by_test_id("authoring-name-proposal-C1")
            expect(saved_names).to_contain_text("手写给周末", timeout=15000)
            expect(saved_names).to_contain_text("明天也有好天气")
            _capture(saved_names, "saved-name-diff.png")
            saved_names.get_by_role("button", name="接受修改", exact=True).click()
            expect(saved_c1.get_by_label("C1命座名称", exact=True)).to_have_value("明天也有好天气")
            saved_c1.get_by_role("button", name="AI 修改 C1", exact=True).click()
            saved_diff = proposal.get_by_role("region", name="C1命座内容对比", exact=True)
            expect(saved_diff).to_contain_text("待审新机制1", timeout=15000)
            expect(saved_diff).to_contain_text("已保存命座的新机制。")
            _capture(proposal, "saved-mechanic-diff.png")
            proposal.get_by_role("button", name="接受并保存修改", exact=True).click()
            expect(saved_c1.get_by_label("C1命座效果", exact=True)).to_have_value("已保存命座的新机制。")
            expect(saved_c1.get_by_label("C1命座名称", exact=True)).to_have_value("明天也有好天气")
            c5 = proposal.locator('[data-constellation-id="C5"]')
            c5.get_by_role("button", name="拒绝 C5 建议", exact=True).click()
            expect(c5).to_have_attribute("data-constellation-status", "REJECTED")

            current = client.get(draft_url).json()
            assert current["revision"] == previous_revision + 3
            saved_constellations = {item["id"]: item for item in current["draft"]["numeric"]["constellations"]}
            assert saved_constellations["C1"]["name"] == "明天也有好天气"
            assert saved_constellations["C1"]["effect"] == "已保存命座的新机制。"
            assert current["draft"]["skills"] == before["draft"]["skills"]
            for target_id in ("C2", "C3", "C4", "C5", "C6"):
                expected = next(
                    item for item in original_constellations if item["id"] == target_id
                )
                actual = saved_constellations[target_id]
                assert {key: actual[key] for key in ("id", "name", "effect")} == {
                    key: expected[key] for key in ("id", "name", "effect")
                }
            stale_edit = client.put(
                f"{draft_url}/proposals/{parent_attempt_id}/constellations/C6",
                json={"expected_revision": previous_revision, "name": "不得覆盖"},
            )
            assert stale_edit.status_code == 409
            forged = client.post(
                f"{draft_url}/proposals/{'f' * 32}/constellations/resolve",
                json={"expected_revision": current["revision"], "resolutions": {"C2": "apply_ai"}},
            )
            assert forged.status_code == 409

            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            proposal = editor.get_by_role("region", name="数值与命座提案", exact=True)
            c1 = proposal.locator('[data-constellation-id="C1"]')
            c2 = proposal.locator('[data-constellation-id="C2"]')
            c3 = proposal.locator('[data-constellation-id="C3"]')
            c4 = proposal.locator('[data-constellation-id="C4"]')
            c5 = proposal.locator('[data-constellation-id="C5"]')
            expect(c1).to_have_attribute("data-constellation-status", "APPLIED")
            expect(c2.get_by_label("C2待审命座名称")).to_have_value("笑话还没说完")
            expect(c3.get_by_label("C3待审命座名称")).to_have_value("留给明天的逗号")
            expect(c4.get_by_label("C4待审命座名称")).to_have_value("四号周末")
            expect(c4.get_by_label("C4待审命座机制")).to_have_value("重新设计后的 C4 机制。")
            expect(c5).to_have_attribute("data-constellation-status", "REJECTED")
            assert client.get(draft_url).json()["draft"]["numeric"]["constellations"][4] == saved_constellations["C5"]
            old_e = client.get(draft_url).json()["draft"]["skills"]["e"]
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(2).click()
            editor.locator('[data-diagnostic-slot="e"]').get_by_role("button", name="AI 重新命名", exact=True).click()
            skill_names = editor.get_by_test_id("authoring-name-proposal-e")
            expect(skill_names).to_be_visible(timeout=15000)
            skill_names.get_by_role("button", name="应用并保存此名称", exact=True).click()
            new_e = client.get(draft_url).json()["draft"]["skills"]["e"]
            assert new_e == {**old_e, "name": "街角e第一拍"}
            assert len(provider.requests) == 12
            assert not unexpected
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_CONSTELLATION_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the original port 3000 UI and local Chromium",
)
def test_constellation_batch_names_edit_pending_and_mixed_sources_on_original_page(tmp_path):
    """Exercise whole-group naming, manual edits and source-layer writes by mouse."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    concept = _concept_v2()
    authoring = _authoring_response()
    c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
    original_constellations = [
        {"id": f"C{index}", "name": f"正式旧名{index}", "effect": f"正式旧效果{index}"}
        for index in range(1, 7)
    ]
    original_constellations[2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    numeric_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"待审机制名{index}", "effect": f"第二版机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    numeric_response["constellations"][2]["effect"] = c3_effect

    first_names = ["一号手写名", "二号新想法", "午后散步", "雨停以后", "留到明天", "最后一班车"]
    second_names = ["风过车站", "灯下改稿", "把雨收好", "再听一遍", "晚饭之后", "还没散场"]

    def group_name_response(names: list[str]) -> dict:
        return {
            "schema_version": "combat_authoring_name_ir_v1",
            "target_type": "constellation_group",
            "target_id": None,
            "items": [{
                "target_id": f"C{index}",
                "candidates": [{
                    "name": name,
                    "rationale": "命名来自角色表达气质与独立生活意象。",
                    "style": "自然口语",
                    "theme_association": "人物气质与日常场景",
                } for name in (names[index - 1], f"{names[index - 1]}以后")],
            } for index in range(1, 7)],
        }

    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric_response, ensure_ascii=False), "stop"),
        (json.dumps(group_name_response(first_names), ensure_ascii=False), "stop"),
        (json.dumps(group_name_response(second_names), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        seeded = {**initial["draft"], "numeric": {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": original_constellations,
            "rotations": [],
        }}
        saved = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": seeded,
        })
        assert saved.status_code == 200, saved.text
        before = saved.json()
        unexpected = []

        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[-1]
                if request.method != "GET" and not path.startswith(
                    f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"
                ):
                    unexpected.append((request.method, path))
                    route.fulfill(status=500, body="Blocked unexpected mutation")
                    return
                if path == "settings/llm":
                    route.fulfill(json={
                        "schema_version": "web-llm-provider-settings/0.1",
                        "configuration_source": "user_settings",
                        "configuration_status": "ready",
                        "provider": "deepseek",
                        "model": "deepseek-flash",
                        "base_url": "https://api.deepseek.com",
                        "api_key_configured": True,
                        "api_key_masked": "••••••••",
                        "credential_source": "user_settings",
                        "error_code": None,
                        "providers": [],
                    })
                    return
                response = client.request(
                    request.method,
                    "/api/" + path,
                    content=request.post_data_buffer,
                    headers={"Content-Type": "application/json"},
                )
                route.fulfill(
                    status=response.status_code,
                    body=response.content,
                    content_type=response.headers.get("content-type", "application/json"),
                )

            page.route("**/api/**", route_api)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto("http://127.0.0.1:3000/skills?character_id=test_striker")
            page.get_by_label("打开已保存的战斗设计草稿").select_option(value=f"authoring:{before['draft_id']}")
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            editor.get_by_role("button", name="AI 重新设计六命座", exact=True).click()
            proposal = editor.get_by_role("region", name="数值与命座提案", exact=True)
            expect(proposal).to_be_visible(timeout=15000)
            parent_attempt_id = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]["attempt_id"]

            editor.get_by_text("命名偏好（可选）", exact=True).click()
            editor.get_by_label("AI 命名补充偏好").fill("整组协调，但不要重复同一个意象。")
            editor.get_by_role("button", name="AI 优化整组六命座名称", exact=True).click()
            first_review = editor.get_by_role("region", name="整组六命座名称协调建议", exact=True)
            expect(first_review).to_be_visible(timeout=15000)
            expect(first_review.get_by_role("table", name="六命座名称新旧对比")).to_be_visible()
            expect(first_review.locator("tbody tr")).to_have_count(6)
            _capture(first_review, "batch-name-diff.png")
            page.set_viewport_size({"width": 760, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            _capture(first_review, "batch-name-diff-narrow.png")
            page.set_viewport_size({"width": 1600, "height": 1000})
            first_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            first_name_proposal = first_run["authoring_name_proposals"][0]
            first_request = json.loads(provider.requests[-1]["messages"][1]["content"])
            assert first_request["target_content"][0]["effect"] == "第二版机制1"
            assert first_request["comparison_only_not_style_examples"]["C1"] == numeric_response["constellations"][0]["name"]
            assert first_request["user_preference"] == "整组协调，但不要重复同一个意象。"
            assert "weapon_design" in first_request["character_creative_context"]["sources"]["character_profile"]["facts"]
            assert first_name_proposal["constellation_source_attempt_ids"] == {
                f"C{index}": parent_attempt_id for index in range(1, 7)
            }

            for target_id, edited_name in (("C1", "一号手写名"), ("C2", "二号亲选名")):
                item_review = first_review.locator(f'[data-name-target="{target_id}"]')
                item_review.get_by_label(f"{target_id}批量建议名称").fill(edited_name)
                item_review.get_by_role("button", name="保存名称修改").click()
                expect(item_review.get_by_label(f"{target_id}批量建议名称")).to_have_value(edited_name)

            for target_id in ("C4", "C5", "C6"):
                first_review.get_by_label(f"选择接受{target_id}新名称").uncheck()
            first_review.get_by_role("button", name="只接受选中的新名称", exact=True).click()
            partial_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            partial_items = {item["id"]: item for item in partial_run["authoring_numeric_proposal"]["numeric"]["constellations"]}
            for index in (4, 5, 6):
                assert partial_items[f"C{index}"]["name"] == f"待审机制名{index}"
            assert client.get(draft_url).json()["revision"] == before["revision"]
            page.reload()
            expect(first_review).to_be_visible(timeout=30000)
            expect(first_review.locator('[data-name-target="C1"]')).to_contain_text("已接受")
            first_review.get_by_role("button", name="接受全部新名称", exact=True).click()
            expect(first_review).to_have_count(0)
            after_first_names = client.get(draft_url).json()
            assert after_first_names["revision"] == before["revision"]
            assert after_first_names["draft"]["numeric"]["constellations"] == before["draft"]["numeric"]["constellations"]
            first_parent = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]
            first_parent_items = {item["id"]: item for item in first_parent["numeric"]["constellations"]}
            assert first_parent_items["C1"]["name"] == "一号手写名"
            assert first_parent_items["C2"]["name"] == "二号亲选名"
            for index in range(1, 7):
                expected_effect = c3_effect if index == 3 else f"第二版机制{index}"
                assert first_parent_items[f"C{index}"]["effect"] == expected_effect
            fixed_c3 = first_parent_items["C3"]["progression_modifiers"]
            assert fixed_c3 == {"skill_level_bonus": 3, "skill_slots": c3_slots}

            c1 = proposal.locator('[data-constellation-id="C1"]')
            c1.get_by_role("button", name="使用 C1 建议", exact=True).click()
            expect(c1).to_have_attribute("data-constellation-status", "APPLIED")
            mixed = client.get(draft_url).json()
            assert mixed["draft"]["numeric"]["constellations"][0]["name"] == "一号手写名"

            editor.get_by_role("button", name="AI 优化整组六命座名称", exact=True).click()
            second_review = editor.get_by_role("region", name="整组六命座名称协调建议", exact=True)
            expect(second_review).to_be_visible(timeout=15000)
            second_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            second_name_proposal = second_run["authoring_name_proposals"][0]
            assert second_name_proposal["constellation_source_attempt_ids"] == {
                "C1": None,
                **{f"C{index}": parent_attempt_id for index in range(2, 7)},
            }
            second_request = json.loads(provider.requests[-1]["messages"][1]["content"])
            assert second_request["comparison_only_not_style_examples"]["C1"] == "一号手写名"

            for target_id in ("C3", "C4", "C5", "C6"):
                second_review.get_by_label(f"选择接受{target_id}新名称").uncheck()
            second_review.get_by_role("button", name="只接受选中的新名称", exact=True).click()
            after_selected = client.get(draft_url).json()
            assert after_selected["revision"] == mixed["revision"] + 1
            assert after_selected["draft"]["numeric"]["constellations"][0]["name"] == second_names[0]
            selected_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            selected_parent_items = {item["id"]: item for item in selected_run["authoring_numeric_proposal"]["numeric"]["constellations"]}
            assert selected_parent_items["C2"]["name"] == second_names[1]
            assert selected_parent_items["C3"]["name"] == first_names[2]

            second_review.get_by_role("button", name="接受全部新名称", exact=True).click()
            expect(second_review).to_have_count(0)
            final_draft = client.get(draft_url).json()
            final_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            final_parent_items = {item["id"]: item for item in final_run["authoring_numeric_proposal"]["numeric"]["constellations"]}
            for index in range(2, 7):
                assert final_parent_items[f"C{index}"]["name"] == second_names[index - 1]
            assert final_parent_items["C3"]["progression_modifiers"] == fixed_c3
            assert final_draft["draft"]["numeric"]["constellations"][0]["effect"] == "第二版机制1"
            assert len(provider.requests) == 5

            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            proposal = editor.get_by_role("region", name="数值与命座提案", exact=True)
            expect(proposal.locator('[data-constellation-id="C1"]')).to_have_attribute("data-constellation-status", "APPLIED")
            expect(proposal.locator('[data-constellation-id="C2"]').get_by_label("C2待审命座名称")).to_have_value(second_names[1])
            expect(proposal.locator('[data-constellation-id="C3"]').get_by_label("C3待审命座名称")).to_have_value(second_names[2])
            assert not unexpected
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_CONSTELLATION_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the original port 3000 UI and local Chromium",
)
def test_constellation_name_acceptance_syncs_both_review_surfaces_on_original_page(tmp_path):
    """Use actual page clicks to accept one name once and verify both views restore it."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    concept = _concept_v2()
    authoring = _authoring_response()
    c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
    original_constellations = [
        {"id": f"C{index}", "name": f"正式旧名{index}", "effect": f"正式旧效果{index}"}
        for index in range(1, 7)
    ]
    original_constellations[2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    numeric_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"待审机制名{index}", "effect": f"待审机制效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    numeric_response["constellations"][2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    group_response = {
        "schema_version": "combat_authoring_name_ir_v1",
        "target_type": "constellation_group",
        "target_id": None,
        "items": [
            {"target_id": f"C{index}", "candidates": [{
                "name": f"整组名称{index}",
                "rationale": "来自人物语气和一组中的独立意象。",
                "style": "自然口语",
                "theme_association": "角色表达气质",
            }, {
                "name": f"留给明天{index}",
                "rationale": "从个人日常习惯延展出的另一种语感。",
                "style": "轻松",
                "theme_association": "日常生活",
            }, {
                "name": f"今晚再坐{index}",
                "rationale": "用生活场景呈现不同的表达角度。",
                "style": "温和",
                "theme_association": "生活意象",
            }]}
            for index in range(1, 7)
        ],
    }
    matching_single = {
        "schema_version": "combat_authoring_name_ir_v1",
        "target_type": "constellation",
        "target_id": "C1",
        "items": [{"target_id": "C1", "candidates": [{
            "name": "整组名称1",
            "rationale": "与整组提案中的同一名称一致。",
            "style": "自然口语",
            "theme_association": "角色表达气质",
        }, {
            "name": "明天留张椅子",
            "rationale": "从日常相处细节形成的独立意象。",
            "style": "温和",
            "theme_association": "生活意象",
        }, {
            "name": "说完再回家",
            "rationale": "用自然口语呈现人物关系感。",
            "style": "口语",
            "theme_association": "人物关系",
        }]}],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric_response, ensure_ascii=False), "stop"),
        (json.dumps(group_response, ensure_ascii=False), "stop"),
        (json.dumps(matching_single, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        seeded = {**initial["draft"], "numeric": {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [], "constellations": original_constellations, "rotations": [],
        }}
        saved = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": seeded,
        })
        assert saved.status_code == 200, saved.text
        before = saved.json()
        unexpected = []

        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[-1]
                if request.method != "GET" and not path.startswith(
                    f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"
                ):
                    unexpected.append((request.method, path))
                    route.fulfill(status=500, body="Blocked unexpected mutation")
                    return
                if path == "settings/llm":
                    route.fulfill(json={
                        "schema_version": "web-llm-provider-settings/0.1",
                        "configuration_source": "user_settings",
                        "configuration_status": "ready",
                        "provider": "deepseek",
                        "model": "deepseek-flash",
                        "base_url": "https://api.deepseek.com",
                        "api_key_configured": True,
                        "api_key_masked": "••••••••",
                        "credential_source": "user_settings",
                        "error_code": None,
                        "providers": [],
                    })
                    return
                response = client.request(
                    request.method,
                    "/api/" + path,
                    content=request.post_data_buffer,
                    headers={"Content-Type": "application/json"},
                )
                route.fulfill(
                    status=response.status_code,
                    body=response.content,
                    content_type=response.headers.get("content-type", "application/json"),
                )

            page.route("**/api/**", route_api)
            page.on("dialog", lambda dialog: dialog.accept())
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect
            page.goto("http://127.0.0.1:3000/skills?character_id=test_striker")
            page.get_by_label("打开已保存的战斗设计草稿").select_option(value=f"authoring:{before['draft_id']}")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            editor.get_by_role("button", name="AI 重新设计六命座", exact=True).click()
            proposal = editor.get_by_role("region", name="数值与命座提案", exact=True)
            expect(proposal).to_be_visible(timeout=15000)

            editor.get_by_role("button", name="AI 优化整组六命座名称", exact=True).click()
            group_review = editor.get_by_role("region", name="整组六命座名称协调建议", exact=True)
            expect(group_review).to_be_visible(timeout=15000)

            constellation_selector = editor.get_by_role("navigation", name="选择命座", exact=True)
            constellation_selector.get_by_role("button").first.click()
            editor.get_by_role("button", name="AI 重新命名", exact=True).click()
            single_review = editor.get_by_test_id("authoring-name-proposal-C1")
            expect(single_review).to_be_visible(timeout=15000)
            single_review.get_by_role("button", name="接受修改", exact=True).click()

            group_review = editor.get_by_role("region", name="整组六命座名称协调建议", exact=True)
            c1_row = group_review.locator('[data-name-target="C1"]')
            expect(c1_row).to_contain_text("已接受：整组名称1")
            expect(c1_row.get_by_role("button", name="接受此名称", exact=True)).to_have_count(0)
            proposal = editor.get_by_role("region", name="数值与命座提案", exact=True)
            c1_lower = proposal.locator('[data-constellation-id="C1"]')
            expect(c1_lower).to_contain_text("名称“整组名称1”已同步应用")
            expect(c1_lower).to_contain_text("待审核候选")

            after_lower = client.get(draft_url).json()
            assert after_lower["revision"] == before["revision"]
            assert after_lower["draft"]["numeric"]["constellations"][0]["name"] == "正式旧名1"
            lower_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            parent_items = {item["id"]: item for item in lower_run["authoring_numeric_proposal"]["numeric"]["constellations"]}
            assert parent_items["C1"]["name"] == "整组名称1"
            assert parent_items["C1"]["effect"] == "待审机制效果1"
            assert parent_items["C2"]["effect"] == "待审机制效果2"
            assert parent_items["C3"]["progression_modifiers"] == {"skill_level_bonus": 3, "skill_slots": c3_slots}
            assert lower_run["authoring_name_proposals"][0]["applied_names"]["C1"] == "整组名称1"

            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            group_review = editor.get_by_role("region", name="整组六命座名称协调建议", exact=True)
            c1_row = group_review.locator('[data-name-target="C1"]')
            expect(c1_row).to_contain_text("已接受：整组名称1")
            expect(c1_row.get_by_role("button", name="接受此名称", exact=True)).to_have_count(0)

            group_review.locator('[data-name-target="C2"]').get_by_role("button", name="接受此名称", exact=True).click()
            c2_row = group_review.locator('[data-name-target="C2"]')
            expect(c2_row).to_contain_text("已接受：整组名称2")
            expect(c2_row.get_by_role("button", name="接受此名称", exact=True)).to_have_count(0)
            c2_revision = client.get(draft_url).json()
            assert c2_revision["revision"] == before["revision"]
            accepted_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            accepted_parent = {item["id"]: item for item in accepted_run["authoring_numeric_proposal"]["numeric"]["constellations"]}
            assert accepted_parent["C2"]["name"] == "整组名称2"
            c2_lower = editor.get_by_role("region", name="数值与命座提案", exact=True).locator('[data-constellation-id="C2"]')
            expect(c2_lower).to_contain_text("名称“整组名称2”已同步应用")
            assert accepted_parent["C2"]["effect"] == "待审机制效果2"
            assert accepted_parent["C3"]["progression_modifiers"] == {"skill_level_bonus": 3, "skill_slots": c3_slots}
            assert len(provider.requests) == 5
            assert not unexpected
            browser.close()
