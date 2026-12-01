"""Real-page acceptance for numeric generation from an empty saved numeric draft."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2

from character_intelligence.combat_skillkit_creative_ir import (
    ALL_SKILL_SLOTS,
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    CombatAuthoringDraftV1,
    CombatSkillKitMechanicIRV2,
    build_numeric_targets,
    numeric_action_target_id,
    stable_mechanic_group_id,
)
from web.app import create_app
from web.services.combat_designer import _authoring_c3_rule_values, _authoring_finalization_issues


def _complete_numeric_proposal(authoring: dict, concept: object) -> dict:
    """Generate one synthetic value per compiler target, using stable IDs."""
    mechanics_payload = copy.deepcopy(authoring)
    mechanics_payload.pop("mechanism_notes", None)
    mechanics_payload["schema_version"] = COMBAT_SKILLKIT_SKILL_IR_V2
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    targets = build_numeric_targets(concept, mechanics)
    preferred_target = next((item.key for item in targets if item.key.startswith("damage_e_main_")), "")
    targets.sort(key=lambda target: (target.key != preferred_target, target.key))
    legacy_aliases: dict[str, str] = {}
    for slot in ALL_SKILL_SLOTS:
        skill = mechanics.skills[slot]
        actions = [*skill.actions, *(action for mode in skill.modes for action in mode.actions)]
        targets_by_kind: dict[str, list[str]] = {}
        for action in actions:
            if action.kind not in {"damage", "heal", "shield", "resource_gain", "resource_spend"}:
                continue
            group_id = "main"
            if action not in skill.actions:
                mode = next(mode for mode in skill.modes if action in mode.actions)
                group_id = stable_mechanic_group_id(mode)
            target_id = numeric_action_target_id(slot, group_id, action)
            targets_by_kind.setdefault(action.kind, []).append(target_id)
        for kind, target_ids in targets_by_kind.items():
            if len(target_ids) == 1:
                legacy_aliases[target_ids[0]] = f"{slot}_{kind}"
    values: list[dict[str, object]] = []
    for target in targets:
        growth = target.growth_scaled
        value = "100" if growth else "8" if target.unit in {"seconds", "milliseconds"} else "4"
        values.append({
            "authoring_id": legacy_aliases.get(target.key, target.key),
            "target_id": target.key,
            "label": target.purpose,
            "value": value,
            "unit": target.unit,
            "level_12": "160" if growth else None,
            "level_15": "180" if growth else None,
            "level_values": [],
        })
    return {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": values,
        "constellations": [],
        "rotations": [],
    }


def _numeric_proposal_with_basis(proposal: dict) -> dict:
    """Wrap Fake Provider values with the required, explicitly hypothetical rationale contract."""

    result = copy.deepcopy(proposal)
    result["schema_version"] = COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
    result["design_basis"] = {
        "summary": "合成测试用的待审数值假设。",
        "role_assessment": "只参照测试草稿已保存的角色定位。",
        "relative_strength_assessment": "用于检查提案字段和 UI，不代表平衡结论。",
        "resource_loop_assessment": "仅按已保存的资源获取与消耗作用点描述。",
        "output_contribution_assessment": "没有完整循环事件，因此不计算伤害占比。",
        "growth_assessment": "测试等级锚点，仍需人工审阅。",
        "constellation_assessment": "不修改已保存命座机制。",
        "balance_risks": ["合成参数不能作为真实平衡结论。"],
        "calculation_limits": ["测试没有提供可执行的完整循环。"],
        "parameter_rationales": [
            {
                "authoring_id": item["authoring_id"],
                "purpose": "覆盖测试中的已保存机制作用点。",
                "role_fit": "不对测试角色定位作额外推断。",
                "relative_strength": "测试断言字段展示，不判断相对平衡。",
                "growth_basis": "以 Fake Provider 提供的等级值为测试数据。",
                "rotation_impact": "没有运行循环数据，无法计算占比。",
                "balance_risk": "仅用于测试审核界面。",
            }
            for item in result.get("values", [])
        ],
    }
    return result


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_NUMERIC_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the original port 3000 UI and local Chromium",
)
def test_empty_numeric_draft_generates_reviews_accepts_and_restores_on_original_page(tmp_path):
    """Keep all writes in TestClient's temporary SQLite while exercising port 3000."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    concept = _concept_v2()
    authoring = _authoring_response()
    skill = copy.deepcopy(authoring["skills"]["e"])
    skill["description"] = "Fake Provider 的局部 E 提案；等待用户单独审核。"
    skill_proposal = {
        "schema_version": "combat_authoring_skill_ir_v1",
        "slot": "e",
        "skill": skill,
    }
    numeric_proposal = _complete_numeric_proposal(authoring, concept)
    e_damage = next(item for item in numeric_proposal["values"] if item["authoring_id"] == "e_damage")
    e_damage.update({"label": "E伤害倍率", "unit": "%"})
    revised_numeric_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{
            **e_damage,
            "value": "150",
            "level_12": "220",
            "level_15": "240",
        }],
        "constellations": [],
        "rotations": [],
    }
    redesigned_numeric_proposal = {
        **numeric_proposal,
        "values": [
            {
                **item,
                "value": "140",
                "level_12": "215",
                "level_15": "235",
            } if item["authoring_id"] == "e_damage" else item
            for item in numeric_proposal["values"]
        ] + [
            {
                "authoring_id": "support_manual_1",
                "label": "Support保留参数",
                "value": "45",
                "unit": "%",
                "level_12": None,
                "level_15": None,
                "level_values": [],
            },
        ],
    }
    empty_numeric_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(skill_proposal, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(empty_numeric_proposal), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_proposal), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_proposal), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(redesigned_numeric_proposal), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(revised_numeric_proposal), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    database_path = tmp_path / "numeric-browser.sqlite3"
    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
        saved_constellations = [
            {"id": f"C{index}", "name": f"已保存命座{index}", "effect": f"已保存效果{index}"}
            for index in range(1, 7)
        ]
        saved_constellations[2].update({
            "effect": c3_effect,
            "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
        })
        seeded_draft = {
            **initial["draft"],
            "numeric": {
                "schema_version": "combat_authoring_numeric_ir_v1",
                "values": [],
                "constellations": saved_constellations,
                "rotations": [],
            },
        }
        seeded = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": seeded_draft,
        })
        assert seeded.status_code == 200, seeded.text
        saved_before = seeded.json()
        assert saved_before["completion_plan"]["needs_constellations"] is False
        assert saved_before["completion_plan"]["needs_numeric_values"] is True
        assert saved_before["draft"]["numeric"]["values"] == []
        saved_content_before = copy.deepcopy(saved_before["draft"])
        draft_prefix = f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        unexpected_mutations: list[tuple[str, str]] = []
        mutation_requests: list[tuple[str, str, bytes | None]] = []
        dialog_messages: list[str] = []

        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[-1]
                if request.method != "GET":
                    mutation_requests.append((request.method, path, request.post_data_buffer))
                    if not path.startswith(draft_prefix):
                        unexpected_mutations.append((request.method, path))
                        route.fulfill(status=500, body="Blocked mutation outside isolated Authoring Draft")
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
            page.on("dialog", lambda dialog: (dialog_messages.append(dialog.message), dialog.accept()))
            page.goto("http://127.0.0.1:3000/skills?character_id=test_striker")
            page.get_by_label("打开已保存的战斗设计草稿").select_option(
                value=f"authoring:{saved_before['draft_id']}"
            )
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect
            expect(editor).to_be_visible(timeout=30000)

            editor.locator('[data-product-step="numbers"]').click()
            numeric_generate_button = editor.get_by_role("button", name="AI 生成完整数值方案", exact=True)
            expect(numeric_generate_button).to_be_visible(timeout=1500)
            expect(numeric_generate_button).to_be_enabled()
            evidence_directory = os.environ.get("COMBAT_NUMERIC_EVIDENCE_DIR")
            if evidence_directory:
                directory = Path(evidence_directory)
                directory.mkdir(parents=True, exist_ok=True)
                editor.get_by_label("技能与命座数值设计").screenshot(path=str(directory / "numeric-generation-button.png"))

            blocked_base = client.get(draft_url).json()
            blocked_draft = copy.deepcopy(blocked_base["draft"])
            blocked_draft["numeric"]["constellations"][5]["effect"] = ""
            blocked_response = client.put(draft_url, json={
                "expected_revision": blocked_base["revision"],
                "base_draft": blocked_base["draft"],
                "draft": blocked_draft,
            })
            assert blocked_response.status_code == 200, blocked_response.text
            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            blocked_generate_button = editor.get_by_role("button", name="AI 生成完整数值方案", exact=True)
            expect(blocked_generate_button).to_be_visible()
            expect(blocked_generate_button).to_be_disabled()
            expect(editor.get_by_test_id("numeric-generation-blockers")).to_contain_text("C1–C6 尚未全部保存")

            restored_before = client.get(draft_url).json()
            restored_saved = client.put(draft_url, json={
                "expected_revision": restored_before["revision"],
                "base_draft": restored_before["draft"],
                "draft": saved_before["draft"],
            })
            assert restored_saved.status_code == 200, restored_saved.text
            saved_before = restored_saved.json()
            saved_content_before = copy.deepcopy(saved_before["draft"])
            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            numeric_generate_button = editor.get_by_role("button", name="AI 生成完整数值方案", exact=True)
            expect(numeric_generate_button).to_be_enabled()

            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(2).click()
            with page.expect_request(lambda request: request.method == "POST" and request.url.endswith("/propose-skill")) as skill_request_info:
                editor.get_by_role("button", name="AI 修改此技能", exact=True).click()
            skill_request = skill_request_info.value
            assert json.loads(skill_request.post_data or "{}")["slot"] == "e"
            expect(editor.get_by_label("局部 AI 提案")).to_be_visible(timeout=15000)
            assert client.get(draft_url).json()["draft"] == saved_content_before
            editor.locator('[data-product-step="numbers"]').click()

            def request_numeric_proposal(*, redesign_existing=False, expected_draft=None):
                expected_before = client.get(draft_url).json()
                button_name = "AI 重新设计数值方案" if redesign_existing else "AI 生成完整数值方案"
                numeric_generate_button = editor.get_by_role("button", name=button_name, exact=True)
                expect(numeric_generate_button).to_be_visible()
                expect(numeric_generate_button).to_be_enabled()
                try:
                    with page.expect_request(
                        lambda request: request.method == "POST" and request.url.endswith("/propose-numeric"),
                        timeout=5000 if redesign_existing else 30000,
                    ) as numeric_request_info:
                        numeric_generate_button.click()
                except Exception:
                    if redesign_existing:
                        print("Numeric redesign button click produced no request. Current status:")
                        print(page.locator("body").inner_text())
                    raise
                numeric_request = numeric_request_info.value
                request_body = json.loads(numeric_request.post_data or "{}")
                assert request_body["expected_revision"] == expected_before["revision"]
                assert request_body["proposal_scope"] == "numbers"
                assert request_body["redesign_existing"] is redesign_existing
                response = numeric_request.response()
                assert response is not None and response.status == 200
                restored_projection = client.get(
                    f"/api/combat-designer/ai/generation-runs/{run_id}"
                ).json()["authoring_numeric_proposal"]
                assert restored_projection["attempt_id"] == response.json()["attempt_id"]
                assert restored_projection["mapping_status"] == "MAPPED"
                assert restored_projection["compatibility_status"] == "CURRENT"
                assert restored_projection["design_basis_status"] == "PROVIDED"
                assert restored_projection["design_basis"]["parameter_rationales"]
                assert response.json().get("overall_assessment") is not None
                assert restored_projection.get("overall_assessment") is not None

                proposal = editor.get_by_test_id("authoring-proposal-diff")
                expect(proposal).to_be_visible(timeout=20000)
                expect(proposal.get_by_role("heading", name="数值提案 · 修改范围已保存")).to_be_visible()
                expect(proposal.locator("[data-ai-review-heading]")).to_be_in_viewport()
                expect(proposal.locator("[data-ai-review-heading]")).to_be_focused(timeout=5000)
                expect(proposal).to_contain_text("E伤害倍率")
                expect(proposal.get_by_test_id("numeric-design-basis")).to_contain_text("待审核的设计假设")
                overall_assessment = proposal.get_by_test_id("numeric-overall-assessment")
                assert overall_assessment.count() == 1, "整套数值方案评价没有进入提案审核区域。"
                assert "当前无法计算" in overall_assessment.inner_text(), overall_assessment.inner_text()
                e_damage_card = proposal.locator('[data-numeric-id="e_damage"]')
                expect(e_damage_card.get_by_test_id("numeric-mechanism-explanation")).to_contain_text("基础伤害 = 攻击力")
                expect(e_damage_card.get_by_test_id("numeric-mechanism-explanation")).to_contain_text("没有已保存的结构化事件证据")
                rationale = e_damage_card.locator(".combat-numeric-parameter-rationale")
                rationale.locator("summary").click()
                expect(rationale).to_contain_text("仅用于测试审核界面")
                expect(proposal.get_by_label("E伤害倍率 AI建议基础数值")).to_have_value("120" if not redesign_existing else "140")
                expect(proposal.get_by_label("E伤害倍率 AI建议12级锚点")).to_have_value("200" if not redesign_existing else "215")
                expect(proposal.get_by_label("E可用次数 AI建议基础数值")).to_have_value("2")
                expect(proposal.get_by_label("E冷却时间 AI建议基础数值")).to_have_value("12")
                pending_button = editor.get_by_role("button", name=button_name, exact=True)
                expect(pending_button).to_be_disabled()
                expect(editor.get_by_test_id("numeric-generation-blockers")).to_contain_text("已有数值提案正在审核")
                if redesign_existing:
                    expect(proposal).to_contain_text("140")
                    expect(proposal).to_contain_text("AI 建议")
                else:
                    expect(proposal).to_contain_text("未配置")
                expect(editor.get_by_test_id("numeric-proposal-source-version")).to_contain_text(
                    f"已保存创作草稿修订 {expected_before['revision']}"
                )
                growth_table = proposal.locator(".combat-numeric-growth-table").first
                expect(growth_table).to_be_visible()
                growth_table.locator("summary").click()
                expect(growth_table.get_by_role("table")).to_be_visible()
                expect(growth_table).to_contain_text("等级 1–15")
                current = client.get(draft_url).json()
                assert current["revision"] == expected_before["revision"]
                assert current["draft"] == (expected_draft if expected_draft is not None else expected_before["draft"])
                return proposal

            failure_before = client.get(draft_url).json()
            with page.expect_request(
                lambda request: request.method == "POST" and request.url.endswith("/propose-numeric")
            ) as failed_request_info:
                numeric_generate_button.click()
            failed_request = failed_request_info.value
            failed_response = failed_request.response()
            assert failed_response is not None and failed_response.status == 422
            failed_body = failed_response.json()
            assert failed_body["error"]["details"]["reason_code"] == "NUMERIC_VALUES_EMPTY"
            numeric_panel = editor.get_by_label("技能与命座数值设计")
            expect(numeric_panel.get_by_role("alert")).to_contain_text("AI 没有返回任何数值参数")
            expect(editor.get_by_test_id("authoring-proposal-diff")).to_have_count(0)
            assert numeric_generate_button.is_enabled(), editor.get_by_test_id("numeric-generation-blockers").inner_text()
            assert client.get(draft_url).json()["draft"] == failure_before["draft"]

            rejected = request_numeric_proposal(expected_draft=saved_content_before)
            if evidence_directory:
                numeric_panel = editor.get_by_label("技能与命座数值设计")
                numeric_panel.screenshot(path=str(directory / "numeric-panel-complete-proposal.png"))
                rejected.screenshot(path=str(directory / "numeric-proposal-review.png"))
            numeric_panel.get_by_test_id("numeric-task-status").get_by_role("button", name="拒绝方案", exact=True).click()
            expect(page.get_by_text("已拒绝此提案；当前草稿保持不变。", exact=True)).to_be_visible()
            assert client.get(draft_url).json()["draft"] == saved_content_before
            accepted = request_numeric_proposal(expected_draft=saved_content_before)
            accepted.get_by_label("E伤害倍率 AI建议基础数值").fill("128")
            accepted.get_by_label("E伤害倍率 AI建议12级锚点").fill("210")
            accept_numeric_button = accepted.get_by_role("button", name="接受并保存数值", exact=True)
            expect(accept_numeric_button).to_be_enabled()
            try:
                with page.expect_response(
                    lambda response: response.request.method == "PUT"
                    and response.url.endswith(f"/generation-runs/{run_id}/authoring-draft"),
                    timeout=8000,
                ) as save_response_info:
                    accept_numeric_button.click()
            except Exception:
                print("Numeric accept produced no draft write. Current workbench state:")
                print(page.locator("body").inner_text())
                raise
            save_response = save_response_info.value
            assert save_response.status == 200
            saved_after = save_response.json()
            assert saved_after["revision"] == saved_before["revision"] + 1
            assert saved_after["draft"]["numeric"]["values"][0]["authoring_id"] == "e_damage"
            assert saved_after["draft"]["numeric"]["values"][0]["value"] == "128"
            assert len(saved_after["draft"]["numeric"]["values"][0]["level_values"]) == 15
            assert saved_after["draft"]["skills"] == saved_content_before["skills"]
            assert saved_after["draft"]["numeric"]["constellations"] == saved_content_before["numeric"]["constellations"]

            run_after = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
            assert len(run_after["authoring_skill_proposals"]) == 1
            retained_empty_attempt = run_after["authoring_numeric_proposal"]
            assert retained_empty_attempt["status"] == "STALE"
            assert retained_empty_attempt["numeric"]["values"] == []
            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            expect(editor.get_by_label("局部 AI 提案")).to_be_visible(timeout=15000)
            editor.locator('[data-product-step="numbers"]').click()
            expect(editor.get_by_test_id("authoring-proposal-diff")).to_have_count(0)
            editor.locator(".combat-numeric-group-selector").get_by_role("button", name="E 技能").click()
            editor.locator(".combat-numeric-parameter-selector").get_by_role("button", name="E伤害倍率").click()
            expect(editor.get_by_label("数值 E伤害倍率")).to_have_value("128")
            restored = client.get(draft_url).json()
            assert restored["draft"]["numeric"]["values"] == saved_after["draft"]["numeric"]["values"]
            assert restored["draft"]["skills"] == saved_content_before["skills"]

            editor.get_by_text("手动添加固定数值参数", exact=True).click()
            editor.get_by_label("数值关联技能或命座").select_option("support")
            editor.get_by_label("参数名称").fill("Support保留参数")
            editor.get_by_label("新数值参数值").fill("30")
            editor.get_by_label("单位").fill("%")
            editor.get_by_role("button", name="添加数值参数", exact=True).click()
            with page.expect_response(
                lambda response: response.request.method == "PUT"
                and response.url.endswith(f"/generation-runs/{run_id}/authoring-draft")
            ) as manual_save_info:
                editor.get_by_role("button", name="保存创作草稿", exact=True).click()
            manual_save = manual_save_info.value
            assert manual_save.status == 200
            saved_manual = manual_save.json()
            support_value = next(
                item for item in saved_manual["draft"]["numeric"]["values"]
                if item["authoring_id"] == "support_manual_1"
            )
            assert support_value["value"] == "30"

            editor.locator('[data-product-step="numbers"]').click()
            numeric_redesign_button = editor.get_by_role("button", name="AI 重新设计数值方案", exact=True)
            expect(numeric_redesign_button).to_be_visible()
            expect(numeric_redesign_button).to_be_enabled()
            redesign_proposal = request_numeric_proposal(
                redesign_existing=True,
                expected_draft=saved_manual["draft"],
            )
            expect(redesign_proposal).to_have_attribute("data-redesign-existing", "true")
            expect(redesign_proposal).to_contain_text("完整数值方案重设计")
            expect(redesign_proposal).to_contain_text("Support保留参数")
            with page.expect_response(
                lambda response: response.request.method == "PUT"
                and response.url.endswith(f"/generation-runs/{run_id}/authoring-draft")
            ) as redesign_save_info:
                redesign_proposal.get_by_role("button", name="接受并保存数值", exact=True).click()
            redesign_save = redesign_save_info.value
            assert redesign_save.status == 200
            saved_redesign = redesign_save.json()
            redesigned_by_id = {
                item["authoring_id"]: item
                for item in saved_redesign["draft"]["numeric"]["values"]
            }
            assert redesigned_by_id["e_damage"]["value"] == "140"
            assert redesigned_by_id["support_manual_1"]["value"] == "45"
            assert saved_redesign["draft"]["skills"] == saved_manual["draft"]["skills"]
            assert saved_redesign["draft"]["numeric"]["constellations"] == saved_manual["draft"]["numeric"]["constellations"]
            assert redesigned_by_id["e_damage"]["label"] == "E伤害倍率"

            editor.locator('[data-product-step="numbers"]').click()
            editor.locator(".combat-numeric-group-selector").get_by_role("button", name="E 技能").click()
            expect(editor.get_by_label("数值 E伤害倍率")).to_have_value("140")
            with page.expect_request(
                lambda request: request.method == "POST" and request.url.endswith("/propose-numeric")
            ) as local_numeric_request_info:
                editor.get_by_role("button", name="AI 修改此参数", exact=True).click()
            local_numeric_request = local_numeric_request_info.value
            local_numeric_body = json.loads(local_numeric_request.post_data or "{}")
            assert local_numeric_body["target_authoring_id"] == "e_damage"
            assert local_numeric_body["expected_revision"] == saved_redesign["revision"]
            local_proposal = editor.get_by_test_id("authoring-proposal-diff")
            expect(local_proposal).to_be_visible(timeout=15000)
            expect(local_proposal).to_contain_text("修改前")
            expect(local_proposal).to_contain_text("AI 建议")
            expect(local_proposal).to_contain_text("140")
            expect(local_proposal).to_contain_text("150")
            assert client.get(draft_url).json()["draft"]["numeric"]["values"] == saved_redesign["draft"]["numeric"]["values"]
            with page.expect_response(
                lambda response: response.request.method == "PUT"
                and response.url.endswith(f"/generation-runs/{run_id}/authoring-draft")
            ) as local_save_info:
                local_proposal.get_by_role("button", name="接受并保存数值", exact=True).click()
            local_save = local_save_info.value
            assert local_save.status == 200
            saved_incrementally = local_save.json()
            values_by_id = {
                item["authoring_id"]: item
                for item in saved_incrementally["draft"]["numeric"]["values"]
            }
            assert values_by_id["e_damage"]["value"] == "150"
            assert values_by_id["support_manual_1"]["value"] == "45"
            assert saved_incrementally["draft"]["skills"] == saved_redesign["draft"]["skills"]
            assert saved_incrementally["draft"]["numeric"]["constellations"] == saved_redesign["draft"]["numeric"]["constellations"]

            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            editor.locator(".combat-numeric-group-selector").get_by_role("button", name="E 技能").click()
            editor.locator(".combat-numeric-parameter-selector").get_by_role("button", name="E伤害倍率").click()
            expect(editor.get_by_label("数值 E伤害倍率")).to_have_value("150")
            restored_incrementally = client.get(draft_url).json()
            assert restored_incrementally["draft"]["numeric"]["values"] == saved_incrementally["draft"]["numeric"]["values"]
            assert not unexpected_mutations, unexpected_mutations
            numeric_requests = [
                json.loads(body or "{}")
                for method, path, body in mutation_requests
                if method == "POST" and path.endswith("/propose-numeric")
            ]
            assert [item["proposal_scope"] for item in numeric_requests[:4]] == ["numbers", "numbers", "numbers", "numbers"]
            assert [item["redesign_existing"] for item in numeric_requests[:4]] == [False, False, False, True]
            assert numeric_requests[4]["target_authoring_id"] == "e_damage"
            assert any(f"已保存创作草稿修订 {saved_before['revision']}" in message for message in dialog_messages)
            assert len(provider.requests) == 8

            if evidence_directory:
                page.screenshot(path=str(directory / "numeric-proposal-restored.png"), full_page=True)
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_NUMERIC_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the original port 3000 UI and local Chromium",
)
def test_applied_constellation_history_does_not_occupy_numeric_review_panel(tmp_path):
    """An applied old C1-C6 group stays in its chapter while new numbers get their own panel."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    concept = _concept_v2()
    authoring = _authoring_response()
    constellation_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"历史提案 C{index}", "effect": f"保留当前已保存技能的效果 {index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    numeric_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{
            "authoring_id": "e_damage",
            "label": "E技能直击倍率",
            "value": "155",
            "unit": "%",
            "level_12": "225",
            "level_15": "245",
            "level_values": [str(100 + index * 10) for index in range(15)],
        }],
        "constellations": [],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(constellation_proposal, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_proposal), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    database_path = tmp_path / "numeric-old-proposal-browser.sqlite3"

    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        draft = client.get(draft_url).json()
        old_proposal_response = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": draft["revision"],
            "proposal_scope": "constellations",
            "allow_unapplied_retry": True,
        })
        assert old_proposal_response.status_code == 200, old_proposal_response.text
        old_attempt_id = old_proposal_response.json()["attempt_id"]
        draft = client.get(draft_url).json()
        applied = client.post(
            f"{draft_url}/proposals/{old_attempt_id}/constellations/resolve",
            json={
                "expected_revision": draft["revision"],
                "resolutions": {f"C{index}": "apply_ai" for index in range(1, 7)},
            },
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["draft"]["numeric"]["values"] == []

        for index in range(12):
            current = client.get(draft_url).json()
            changed = copy.deepcopy(current["draft"])
            changed["creative_brief"] = f"isolated revision marker {index}"
            saved = client.put(draft_url, json={
                "expected_revision": current["revision"],
                "base_draft": current["draft"],
                "draft": changed,
            })
            assert saved.status_code == 200, saved.text

        current = client.get(draft_url).json()
        restored_brief = copy.deepcopy(current["draft"])
        restored_brief["creative_brief"] = applied.json()["draft"]["creative_brief"]
        saved = client.put(draft_url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": restored_brief,
        })
        assert saved.status_code == 200, saved.text
        latest = saved.json()
        assert latest["revision"] == applied.json()["revision"] + 13
        run_with_history = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert run_with_history["authoring_numeric_proposal"]["proposal_scope"] == "constellations"
        assert run_with_history["authoring_numeric_proposal"]["status"] == "APPLIED"

        mutation_requests: list[tuple[str, str]] = []
        page_prefix = f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[-1]
                if request.method != "GET":
                    mutation_requests.append((request.method, path))
                    if not path.startswith(page_prefix):
                        route.fulfill(status=500, body="Blocked mutation outside isolated Authoring Draft")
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
                value=f"authoring:{latest['draft_id']}"
            )
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()

            numeric_panel = editor.get_by_label("技能与命座数值设计")
            expect(editor.get_by_test_id("authoring-proposal-diff")).to_have_count(0)
            expect(numeric_panel.get_by_role("button", name="AI 生成完整数值方案", exact=True)).to_be_enabled()
            assert client.get(draft_url).json()["draft"]["numeric"]["values"] == []
            assert not mutation_requests
            browser.close()


def _seed_typed_numeric_draft(client, run_id):
    """Promote the complete preview before asserting numeric target coverage."""
    url = _url(run_id)
    current = client.get(url).json()
    preview = current.get("typed_mechanic_preview")
    if preview is not None:
        candidate = copy.deepcopy(current["draft"])
        candidate["typed_states"] = [item["typed_state"] for item in preview["states"]]
        for slot, mechanic in preview["skills"].items():
            candidate["skills"][slot]["typed_mechanic"] = mechanic
        slots = list(preview["skills"])
        payload = {
            "expected_revision": current["revision"],
            "draft": candidate,
            "structured_mechanic_slots": slots,
            "confirm_structured_mechanic_slots": slots,
        }
        if preview["states"]:
            payload.update({
                "confirm_structured_states": True,
                "structured_state_sources": [
                    {
                        "source_index": item["source_index"],
                        "kind": "state",
                        "state_id": item["typed_state"]["state_id"],
                    }
                    for item in preview["states"]
                ],
            })
        accepted = client.put(url, json=payload)
        assert accepted.status_code == 200, accepted.text
        current = accepted.json()
    else:
        sync = current.get("typed_mechanic_sync", {}).get("skills", {})
        assert all(sync.get(slot) == "CURRENT" for slot in (
            "basic_attack", "passive", "e", "q", "support"
        ))

    effect, slots = _authoring_c3_rule_values(include_r=False)
    constellations = [
        {"id": f"C{index}", "name": f"测试{index}", "effect": "保留现有设计"}
        for index in range(1, 7)
    ]
    constellations[2].update({
        "effect": effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": slots},
    })
    draft = {
        **current["draft"],
        "numeric": {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": constellations,
            "rotations": [],
        },
    }
    saved = client.put(url, json={
        "expected_revision": current["revision"],
        "base_draft": current["draft"],
        "draft": draft,
    })
    assert saved.status_code == 200, saved.text
    return saved.json()


def test_nonempty_numeric_values_do_not_hide_uncovered_mechanic_actions(tmp_path):
    """One valid E target does not satisfy other typed skill action targets."""

    concept = _concept_v2()
    authoring = _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "numeric-coverage.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        current = _seed_typed_numeric_draft(client, run_id)
        draft_url = _url(run_id)
        complete = _complete_numeric_proposal(authoring, concept)
        e_damage = copy.deepcopy(next(
            item for item in complete["values"] if item["authoring_id"] == "e_damage"
        ))
        e_damage.update({
            "label": "E伤害倍率",
            "value": "120",
            "unit": "%",
            "level_12": "200",
            "level_15": "225",
            "level_values": [str(100 + index * 5) for index in range(15)],
        })
        draft_payload = {
            **current["draft"],
            "numeric": {**current["draft"]["numeric"], "values": [e_damage]},
        }
        saved = client.put(draft_url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": draft_payload,
        })
        assert saved.status_code == 200, saved.text
        result = saved.json()
        assert result["completion_plan"]["needs_numeric_values"] is True
        paths = {issue["field_path"] for issue in result["validation"]["issues"]}
        assert "numeric.values.basic_attack.damage" in paths
        assert "numeric.values.q.resource_spend" in paths
        assert "numeric.values.skill_e_cooldown_seconds" in paths
        assert any(issue["rule_code"] == "NUMERIC_MECHANIC_COVERAGE_REQUIRED" for issue in result["validation"]["issues"])
        finalization = _authoring_finalization_issues(CombatAuthoringDraftV1.model_validate(result["draft"]))
        assert any(issue["rule_code"] == "NUMERIC_MECHANIC_COVERAGE_REQUIRED" for issue in finalization)
        assert len(provider.requests) == 2


def test_numeric_proposal_rejects_partial_mechanic_coverage_without_writing_draft(tmp_path):
    """A valid but partial Numeric IR cannot be saved over required action targets."""

    concept = _concept_v2()
    authoring = _authoring_response()
    complete = _complete_numeric_proposal(authoring, concept)
    partial = {
        **complete,
        "values": [copy.deepcopy(next(
            item for item in complete["values"] if item["authoring_id"] == "e_damage"
        ))],
        "constellations": [],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(partial), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "numeric-partial-proposal.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = _seed_typed_numeric_draft(client, run_id)
        draft_url = _url(run_id)
        response = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": before["revision"],
            "proposal_scope": "numbers",
            "allow_unapplied_retry": True,
        })
        assert response.status_code == 422, response.text
        details = response.json()["error"]["details"]
        assert details["reason_code"] == "NUMERIC_COVERAGE_INCOMPLETE"
        assert any("basic_attack" in field for field in details["missing_fields"])
        after = client.get(draft_url).json()
        assert after["revision"] == before["revision"]
        assert after["draft"] == before["draft"]
        assert len(provider.requests) == 3
