"""Browser regression for partial V6 acceptance and refresh recovery."""

from __future__ import annotations

import json
import os
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    FakeProvider,
    _concept_v2,
    _create_v6_input_draft,
    _integrated_numeric_proposal,
    _mechanics_v2,
    _poll,
    _service,
    _start_v6,
)

from web.app import create_app


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_PHASE3_CLOSURE_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend.",
)
def test_partial_acceptance_is_locked_and_restored_after_reload(tmp_path, combat_browser_url):
    """Persist one partial scope and confirm refresh keeps it locked and read-only."""
    from playwright.sync_api import expect, sync_playwright

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _integrated_numeric_proposal(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(item.model_dump(mode="json"), ensure_ascii=False), "stop")
        for item in (concept, mechanics, numeric, numeric)
    ])
    service, _adapter = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    client = TestClient(create_app(
        database_path=service.database_path,
        combat_designer_service=service,
    ))
    draft_path = f"/api/combat-designer/authoring-drafts/{source.draft_id}"

    with client:
        started = _start_v6(client, source.draft_id, source.revision)
        run = _poll(client, started["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})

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
            page.goto(combat_browser_url(
                f"/skills?character_id={source.character_id}&draft_id={source.draft_id}"
                "&view=review&skill=sk-e",
            ), wait_until="networkidle")
            panel = page.get_by_test_id("v6-candidate-acceptance")
            expect(panel).to_be_visible(timeout=30_000)

            mode_radios = panel.locator(
                f'input[type="radio"][name="v6-accept-mode-{run["run_id"]}"]'
            )
            mode_radios.nth(1).click()
            expect(mode_radios.nth(1)).to_be_checked(timeout=5_000)
            panel.get_by_label("采纳技能 Support", exact=False).check()
            with page.expect_response(
                lambda response: response.request.method == "POST"
                and urlsplit(response.url).path.endswith("/authoring-draft/candidate-impact"),
                timeout=15_000,
            ) as impact_response:
                panel.get_by_test_id("v6-check-impact").click()
            assert impact_response.value.json()["blockers"] == []
            impact = panel.get_by_test_id("v6-candidate-impact")
            expect(impact).to_be_visible(timeout=15_000)

            with page.expect_response(
                lambda response: response.request.method == "POST"
                and urlsplit(response.url).path.endswith("/authoring-draft/apply-candidate")
                and response.status == 200,
                timeout=15_000,
            ):
                panel.get_by_test_id("v6-save-draft").click()

            accepted = client.get(draft_path).json()
            assert accepted["revision"] == source.revision + 1
            assert accepted["draft"]["skills"]["support"]["name"] != source.payload["skills"]["support"]["name"]
            page.reload()
            panel = page.get_by_test_id("v6-candidate-acceptance")
            expect(panel).to_be_visible(timeout=30_000)
            expect(panel.get_by_test_id("v6-candidate-history-status")).to_contain_text("Support")
            expect(panel).to_contain_text("完整替换已禁用")
            expect(mode_radios.nth(0)).to_be_disabled()
            expect(panel.get_by_label("采纳技能 Support", exact=False)).to_be_disabled()
            expect(panel.get_by_test_id("v6-skill-review-support")).to_have_attribute(
                "data-candidate-acceptance", "APPLIED"
            )
            expect(panel.get_by_test_id("v6-acceptance-audit-0")).to_contain_text("局部采纳")
            assert provider.requests and len(provider.requests) == 4
            browser.close()
