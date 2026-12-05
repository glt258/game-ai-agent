"""Synthetic browser acceptance for V6 candidate and Typed skill revision."""

import json
import os
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    CHARACTER_ID,
    FakeProvider,
    _concept_v2,
    _create_v6_input_draft,
    _integrated_numeric_proposal,
    _mechanics_v2,
    _poll,
    _service,
    _start_v6,
    _v6_skill_revision_response,
)

from web.app import create_app


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_PHASE3_CLOSURE_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend.",
)
def test_v6_candidate_revision_and_typed_review_by_browser(tmp_path, combat_browser_url):
    """Verify recovery, read-only preview, and one-slot Typed acceptance."""
    from playwright.sync_api import expect, sync_playwright

    browser_base_url = os.environ.get("COMBAT_BROWSER_BASE_URL")
    browser_url = (
        (lambda path: f"{browser_base_url.rstrip('/')}/{path.lstrip('/')}")
        if browser_base_url else combat_browser_url
    )
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _integrated_numeric_proposal(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    client = TestClient(create_app(
        database_path=service.database_path,
        combat_designer_service=service,
    ), client=("127.0.0.1", 50000))

    draft_path = f"/api/combat-designer/authoring-drafts/{source.draft_id}"
    with client:
        started = _start_v6(client, source.draft_id, source.revision)
        run = _poll(client, started["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        original_run = client.get(
            f"/api/combat-designer/ai/generation-runs/{run['run_id']}"
        ).json()
        source_draft = client.get(draft_path).json()
        original_draft = json.loads(json.dumps(source_draft["draft"]))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})
            page.on("dialog", lambda dialog: dialog.accept())

            def route_api(route):
                request = route.request
                parsed = urlsplit(request.url)
                if parsed.path == "/api/settings/llm":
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
                        "providers": [],
                        "error_code": None,
                    })
                    return
                if parsed.path == "/api/combat-designer/provider-budget":
                    route.fulfill(json={
                        "schema_version": "combat-provider-budget-status/1.0",
                        "guard_version": "combat-provider-transport-budget/1.0",
                        "guard_enabled": True,
                        "ready": True,
                        "provider": "fake",
                        "model": "offline-fake",
                        "configuration_error": None,
                        "max_transport_attempts": 6,
                        "max_attempts_per_logical_call": 3,
                        "stage_b_max_auto_repairs": 1,
                        "output_token_budgets": {
                            "stage_a": 3072,
                            "stage_b_mechanics": 8192,
                            "stage_b_initial_values": 8192,
                            "stage_c": 8192,
                        },
                        "cost_estimate": "UNKNOWN",
                    })
                    return

                path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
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
            page.goto(browser_url(
                f"/skills?character_id={CHARACTER_ID}&draft_id={source.draft_id}"
                "&view=review&skill=sk-e"
            ))
            candidate_panel = page.get_by_test_id("v6-candidate-acceptance")
            expect(candidate_panel).to_be_visible(timeout=30_000)
            assert candidate_panel.get_attribute("data-run-id") == run["run_id"]

            page.reload()
            candidate_panel = page.get_by_test_id("v6-candidate-acceptance")
            expect(candidate_panel).to_be_visible(timeout=30_000)
            assert candidate_panel.get_attribute("data-run-id") == run["run_id"]

            page.get_by_role("tab", name="技能编辑", exact=True).click()
            e_name = page.get_by_label("E创作名称", exact=True)
            expect(e_name).to_be_visible(timeout=15_000)
            browser_only_name = "仅浏览器中的未保存 E 名称"
            e_name.fill(browser_only_name)
            page.get_by_role("tab", name="方案审核", exact=True).click()
            unsaved_dialog = page.get_by_role("dialog", name="有未保存的修改")
            expect(unsaved_dialog).to_be_visible()
            unsaved_dialog.get_by_role("button", name="取消", exact=True).click()
            expect(page.get_by_role("tab", name="技能编辑", exact=True)).to_have_attribute("aria-selected", "true")
            expect(e_name).to_have_value(browser_only_name)
            assert client.get(draft_path).json()["draft"] == original_draft

            # Keep the local editor value intact while a clean page checks the persisted candidate.
            review_context = browser.new_context(viewport={"width": 1600, "height": 1100})
            review_page = review_context.new_page()
            review_page.on("dialog", lambda dialog: dialog.accept())
            review_page.route("**/api/**", route_api)
            review_page.goto(browser_url(
                f"/skills?character_id={CHARACTER_ID}&draft_id={source.draft_id}&run_id={run['run_id']}"
                "&view=review&skill=sk-e"
            ))
            candidate_panel = review_page.get_by_test_id("v6-candidate-acceptance")
            expect(candidate_panel).to_be_visible(timeout=30_000)
            assert candidate_panel.get_attribute("data-run-id") == run["run_id"]
            page.close()
            page = review_page
            candidate_panel = page.get_by_test_id("v6-candidate-acceptance")
            before_impact = client.get(draft_path).json()
            candidate_panel.get_by_test_id("v6-check-impact").click()
            expect(candidate_panel.get_by_test_id("v6-candidate-impact")).to_be_visible()
            after_impact = client.get(draft_path).json()
            assert after_impact["revision"] == before_impact["revision"]
            assert after_impact["draft"] == before_impact["draft"]

            with page.expect_response(
                lambda response: response.request.method == "POST"
                and urlsplit(response.url).path.endswith("/authoring-draft/apply-candidate")
                and response.status == 200,
                timeout=15_000,
            ):
                candidate_panel.get_by_test_id("v6-save-draft").click()
            accepted = client.get(draft_path).json()
            assert accepted["revision"] == before_impact["revision"] + 1
            accepted_e = json.loads(json.dumps(accepted["draft"]["skills"]["e"]))
            accepted_other_skills = {
                slot: json.loads(json.dumps(skill))
                for slot, skill in accepted["draft"]["skills"].items()
                if slot != "e"
            }
            original_core = original_run["core_proposal"]
            original_skill_proposal = original_run["skill_proposal"]
            original_numeric_design = original_run["integrated_numeric_design"]

            revision_response = _v6_skill_revision_response(accepted)
            revision_description = "将刀锋表面描绘为淡蓝色光泽，不改变技能机制或战斗效果。"
            revision_response["skill"]["description"] = revision_description
            provider.responses.append((json.dumps(revision_response, ensure_ascii=False), "stop"))
            page.get_by_role("tab", name="技能编辑", exact=True).click()
            revision_workspace = page.get_by_test_id("v6-skill-revision-workspace")
            expect(revision_workspace).to_be_visible(timeout=15_000)
            slot = revision_workspace.get_by_test_id("v6-skill-revision-slot")
            slot.select_option("e")
            revision_workspace.get_by_test_id("v6-skill-revision-instruction").fill(
                "只改写 E 的技能说明，不增加或删除 Typed 效果。"
            )
            with page.expect_response(
                lambda response: response.request.method == "POST"
                and urlsplit(response.url).path.endswith("/authoring-draft/propose-skill"),
                timeout=15_000,
            ) as proposal_response:
                revision_workspace.get_by_test_id("v6-propose-skill-revision").click()
            assert proposal_response.value.status == 200, proposal_response.value.text()
            response_body = proposal_response.value.json()
            assert response_body.get("draft_id") == accepted["draft_id"]
            assert response_body.get("slot") == "e"
            proposal = revision_workspace.get_by_test_id("v6-skill-revision-proposal")
            expect(proposal).to_be_visible(timeout=15_000)
            assert len(provider.requests) == 5

            before_typed_review = client.get(draft_path).json()
            before_typed_review_revision = before_typed_review["revision"]
            before_typed_review_draft = before_typed_review["draft"]
            proposal.get_by_test_id("v6-typed-review-status").select_option("PRESENTATION_ONLY")
            proposal.get_by_test_id("v6-typed-review-rationale").fill(
                "此次变化只有文字表述，提案的 Typed 结构与当前 E 机制一致。"
            )
            apply_button = proposal.get_by_test_id("v6-apply-skill-revision")
            expect(apply_button).to_be_disabled()
            draft_after_local_review = client.get(draft_path).json()
            assert draft_after_local_review["revision"] == before_typed_review_revision
            assert draft_after_local_review["draft"] == before_typed_review_draft

            proposal.get_by_test_id("v6-save-typed-review").click()
            expect(apply_button).to_be_enabled(timeout=15_000)
            draft_after_saved_review = client.get(draft_path).json()
            assert draft_after_saved_review["revision"] == before_typed_review_revision
            assert draft_after_saved_review["draft"] == before_typed_review_draft
            with page.expect_response(
                lambda response: response.request.method == "PUT"
                and urlsplit(response.url).path.endswith("/authoring-draft")
                and response.status == 200,
                timeout=15_000,
            ):
                apply_button.click()

            revised = client.get(draft_path).json()
            assert revised["revision"] == accepted["revision"] + 1
            revised_e = revised["draft"]["skills"]["e"]
            assert revised_e["description"] == revision_description
            expected_typed_mechanic = dict(accepted_e["typed_mechanic"])
            expected_typed_mechanic["description"] = revision_description
            assert revised_e["typed_mechanic"] == expected_typed_mechanic
            for slot_name, skill in accepted_other_skills.items():
                assert revised["draft"]["skills"][slot_name] == skill

            final_run = client.get(
                f"/api/combat-designer/ai/generation-runs/{run['run_id']}"
            ).json()
            assert final_run["core_proposal"] == original_core
            assert final_run["skill_proposal"] == original_skill_proposal
            assert final_run["integrated_numeric_design"] == original_numeric_design
            assert len(provider.requests) == 5
            browser.close()


def _open_optional_r_name_field(editor, expect):
    field = editor.get_by_label("R创作名称", exact=True)
    if field.count() == 0:
        slot = editor.locator(".combat-slot-list button").nth(5)
        expect(slot).to_be_visible()
        slot.click()
    expect(field).to_be_visible()
    return field


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_PHASE3_CLOSURE_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend.",
)
def test_optional_r_stays_unknown_until_the_required_fields_are_complete_by_browser(
    tmp_path,
    combat_browser_url,
):
    """Verify the saved Draft keeps optional R undecided until it is complete."""
    from playwright.sync_api import expect, sync_playwright

    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    client = TestClient(create_app(
        database_path=service.database_path,
        combat_designer_service=service,
    ), client=("127.0.0.1", 50000))
    draft_path = f"/api/combat-designer/authoring-drafts/{source.draft_id}"
    browser_base_url = os.environ.get("COMBAT_BROWSER_BASE_URL")
    browser_url = (
        (lambda path: f"{browser_base_url.rstrip('/')}/{path.lstrip('/')}")
        if browser_base_url else combat_browser_url
    )

    with client:
        initial = client.get(draft_path).json()
        assert initial["draft"]["r_status"] == "UNKNOWN"
        assert "r" not in initial["draft"]["skills"]

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})
            page.route("**/api/**", lambda route: _route_combat_api(route, client))
            page.goto(browser_url(
                f"/skills?character_id={CHARACTER_ID}&draft_id={source.draft_id}"
            ))
            editor = page.get_by_label("已保存创作草稿")
            expect(editor).to_be_visible(timeout=30_000)
            r_status = editor.locator(".combat-authoring-header")
            r_status_expectation = expect(r_status)
            r_status_expectation.to_contain_text("R 技能：待确认")

            r_name = _open_optional_r_name_field(editor, expect)
            r_name.fill("受控离线 R")
            r_status_expectation.to_contain_text("R 技能：待确认")
            expect(editor.get_by_role("button", name="保存原创作草稿")).to_be_enabled()
            before_save = client.get(draft_path).json()
            assert before_save["revision"] == source.revision
            assert before_save["draft"]["r_status"] == "UNKNOWN"
            assert "r" not in before_save["draft"]["skills"]

            editor.get_by_label("R创作描述").fill("投出纸牌镖刃，对目标造成一次直接伤害。")
            editor.get_by_label("R创作触发").fill("玩家主动施放 R。")
            editor.get_by_label("R创作动作").fill("对目标造成一次直接伤害。")
            r_status_expectation.to_contain_text("R 技能：已配置")
            generation_run_requests = []
            page.on("request", lambda request: generation_run_requests.append(request.url)
                if request.method != "GET" and "/ai/generation-runs" in request.url else None)
            editor.get_by_role("button", name="保存原创作草稿").click()
            expect(editor.get_by_text(f"已保存原草稿 · 修订 {source.revision + 1}")).to_be_visible()

            saved = client.get(draft_path).json()
            assert saved["revision"] == source.revision + 1
            assert saved["draft"]["r_status"] == "DEFINED"
            saved_r = saved["draft"]["skills"]["r"]
            assert saved_r["name"] == "受控离线 R"
            assert saved_r["description"] == "投出纸牌镖刃，对目标造成一次直接伤害。"
            assert saved_r["trigger"] == "玩家主动施放 R。"
            assert saved_r["actions"] == ["对目标造成一次直接伤害。"]
            assert generation_run_requests == []
            assert provider.requests == []

            page.reload()
            expect(editor).to_be_visible(timeout=30_000)
            expect(editor.locator(".combat-authoring-header")).to_contain_text("R 技能：已配置")
            expect(_open_optional_r_name_field(editor, expect)).to_have_value("受控离线 R")
            expect(editor.get_by_label("R创作描述")).to_have_value("投出纸牌镖刃，对目标造成一次直接伤害。")
            browser.close()


def _route_combat_api(route, client: TestClient) -> None:
    request = route.request
    parsed = urlsplit(request.url)
    if parsed.path == "/api/settings/llm":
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
            "providers": [],
            "error_code": None,
        })
        return

    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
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
