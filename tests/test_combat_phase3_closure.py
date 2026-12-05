"""Isolated user workflow from restored authoring work to verified Canon writeback."""

import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from persistence import PersistenceUnitOfWork
from test_combat_designer_v2 import _authoring_finalization_app, _world_root
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_numeric_generation_browser import _numeric_proposal_with_basis
from web.app import create_app
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.combat_designer import _saved_authoring_mechanic_context


def _workflow_app(tmp_path):
    """Restore typed work with deliberately unfinished constellations and numbers."""
    seed_client, adapter, database, character, run_id, record = _authoring_finalization_app(
        tmp_path, executable_program=True,
    )
    seed_client.close()
    complete = copy.deepcopy(record.payload)
    skill = copy.deepcopy(complete["skills"]["basic_attack"]["typed_mechanic"])
    skill["name"] = "合成校准连击"
    numbers = copy.deepcopy(complete["numeric"])
    for value in numbers["values"]:
        value.pop("target_fingerprint", None)
    provider = FakeProvider([
        (json.dumps({"schema_version": "combat_authoring_skill_ir_v1", "slot": "basic_attack", "skill": skill}), "stop"),
        (json.dumps({**numbers, "values": [], "rotations": []}), "stop"),
        (json.dumps(_numeric_proposal_with_basis({**numbers, "constellations": [], "rotations": []})), "stop"),
    ])
    with PersistenceUnitOfWork(database) as unit:
        partial = copy.deepcopy(complete)
        partial["numeric"] = {**numbers, "values": [], "constellations": []}
        record = unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=partial,
            source_fingerprint=record.source_fingerprint,
        )
    service, _ = _service(tmp_path, provider, adapter=adapter)
    client = TestClient(create_app(database_path=database, combat_designer_service=service))
    return client, provider, record, character, run_id


def test_legacy_skill_event_and_audited_binding_are_not_bypassed(tmp_path):
    """Both stored V1 previews and current typed previews use the audited compiler result."""
    client, provider, record, _character, run_id = _workflow_app(tmp_path)
    url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
    with client:
        before = client.get(url).json()
        proposal = client.post(url + "/propose-skill", json={
            "slot": "basic_attack", "expected_revision": before["revision"],
        })
        assert proposal.status_code == 200, proposal.text
        preview = proposal.json()["skill"]
        assert preview["typed_mechanic"] is not None
        # Simulate a previously saved preview whose readable projection omitted
        # typed fields, while the server audit retained the validated Skill IR.
        with PersistenceUnitOfWork(client.app.state.combat_designer.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            audits = copy.deepcopy(run.audits)
            audit = next(item for item in audits if item.get("attempt_id") == proposal.json()["attempt_id"])
            audit["proposal_payload"]["typed_mechanic"] = None
            audit["proposal_payload"]["mechanic_binding_fingerprint"] = None
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=audits)
        edited = copy.deepcopy(before["draft"])
        edited["skills"]["basic_attack"] = {**preview, "typed_mechanic": None, "mechanic_binding_fingerprint": None}
        forged = copy.deepcopy(edited)
        forged["typed_mechanic_program"]["rules"] = []
        rejected = client.put(url, json={"expected_revision": before["revision"], "draft": forged})
        assert rejected.status_code == 422
        assert client.get(url).json()["draft"] == before["draft"]
        ambiguous = client.put(url, json={
            "expected_revision": before["revision"], "draft": edited,
            "confirm_mechanic_text_slots": ["basic_attack"],
        })
        assert ambiguous.status_code == 422
        assert "不能同时" in ambiguous.json()["error"]["message"]
        assert client.get(url).json()["draft"] == before["draft"]
        saved = client.put(url, json={"expected_revision": before["revision"], "draft": edited})
        assert saved.status_code == 200, saved.text
        assert saved.json()["draft"]["skills"]["basic_attack"] == preview
        assert saved.json()["typed_mechanic_sync"]["skills"]["basic_attack"] == "CURRENT"
        assert saved.json()["typed_mechanic_sync"]["generic_program"] == "CURRENT", saved.json()["typed_mechanic_sync"]
        assert len(provider.requests) == 1


def test_scoped_context_uses_persisted_typed_dependencies_without_reviving_stale_history(tmp_path):
    """A missing audit cannot erase current IR; an old audit cannot revive stale IR."""
    client, _provider, record, _character, run_id = _workflow_app(tmp_path)
    with client:
        draft = client.get(f"/api/combat-designer/authoring-drafts/{record.draft_id}").json()
    run = SimpleNamespace(run_id=run_id, skill_proposal=None, audits=[])
    current = _saved_authoring_mechanic_context(run, draft, source_payload={})
    assert current.skills["e"].model_dump(mode="json") == draft["draft"]["skills"]["e"]["typed_mechanic"]
    assert current.states
    assert current.mechanic_program == draft["draft"]["typed_mechanic_program"]

    legacy_source = {
        "skills": {slot: skill["typed_mechanic"] for slot, skill in draft["draft"]["skills"].items()},
        "states": draft["draft"]["typed_states"],
        "mechanic_program": draft["draft"]["typed_mechanic_program"],
    }
    stale = copy.deepcopy(draft)
    stale["draft"]["skills"]["e"]["mechanic_binding_fingerprint"] = "0" * 64
    stale["draft"]["typed_states_binding_fingerprint"] = "0" * 64
    recovered = _saved_authoring_mechanic_context(run, stale, source_payload=legacy_source)
    assert "e" not in recovered.skills
    assert recovered.states == []
    assert recovered.mechanic_program is None


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get("COMBAT_PHASE3_CLOSURE_BROWSER") != "1", reason="Requires the isolated Combat browser frontend")
def test_complete_authoring_to_runtime_writeback_by_real_browser_clicks(tmp_path, combat_browser_url):
    """All API calls use real handlers; the only writable Canon is synthetic."""
    from playwright.sync_api import expect, sync_playwright

    client, provider, record, character, run_id = _workflow_app(tmp_path)
    draft_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
    canon_path = tmp_path / "canon-data/characters/characters.yaml"
    canon_before = canon_path.read_bytes()
    calls = []
    evidence_dir = Path(os.environ.get("COMBAT_PHASE3_EVIDENCE", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    with client, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.on("dialog", lambda dialog: dialog.accept())

        def route_api(route):
            request = route.request
            path = "/api/" + request.url.split("/api/", 1)[1]
            calls.append((request.method, path))
            if path == "/api/settings/llm":
                route.fulfill(json={"schema_version": "web-llm-provider-settings/0.1", "configuration_source": "user_settings", "configuration_status": "ready", "provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com", "api_key_configured": True, "api_key_masked": "••••••••", "credential_source": "user_settings", "providers": [], "error_code": None})
                return
            if path == "/api/combat-designer/provider-budget":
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
            response = client.request(request.method, path, content=request.post_data_buffer, headers={"Content-Type": "application/json"})
            route.fulfill(status=response.status_code, body=response.content, content_type="application/json")

        page.route("**/api/**", route_api)
        authoring_url = combat_browser_url(f"/skills?character_id={character.character_id}&draft_id={record.draft_id}")
        page.goto(authoring_url)
        editor = page.get_by_label("可编辑创作草稿")
        expect(editor).to_be_visible(timeout=30000)
        editor.locator('[data-product-step="skills"]').click()
        editor.get_by_role("button", name="AI 修改此技能", exact=True).click()
        skill_review = editor.get_by_label("局部 AI 提案", exact=True)
        expect(skill_review).to_contain_text("合成校准连击", timeout=15000)
        assert client.get(draft_url).json()["draft"]["skills"]["basic_attack"]["name"] != "合成校准连击"
        skill_review.get_by_role("button", name="接受局部提案", exact=True).click()
        expect(editor.get_by_label("普通攻击创作名称")).to_have_value("合成校准连击", timeout=15000)
        editor.locator('[data-product-step="constellations"]').click()
        editor.get_by_role("button", name="AI 重新设计六命座", exact=True).click()
        constellation_review = editor.get_by_label("数值与命座提案", exact=True)
        expect(constellation_review.locator('[data-constellation-id]')).to_have_count(6, timeout=15000)
        constellation_review.get_by_role("button", name="接受并保存六命座", exact=True).click()
        expect(editor.get_by_text("6/6 已写入草稿", exact=True)).to_be_visible(timeout=15000)
        editor.locator('[data-product-step="numbers"]').click()
        editor.get_by_role("button", name="AI 生成完整数值方案", exact=True).click()
        numeric_review = editor.get_by_label("数值方案审核")
        expect(numeric_review).to_be_visible(timeout=15000)
        value_input = numeric_review.locator('input[aria-label$=" AI建议基础数值"]').first
        expect(value_input).to_be_visible()
        value_input.fill("35")
        numeric_review.get_by_role("button", name="接受并保存数值", exact=True).click()
        expect(editor.get_by_role("button", name="AI 重新设计数值方案", exact=True)).to_be_visible(timeout=15000)
        accepted = client.get(draft_url).json()
        assert any(value["value"] == "35" for value in accepted["draft"]["numeric"]["values"])
        page.reload()
        expect(editor).to_be_visible(timeout=30000)
        assert client.get(draft_url).json()["draft"] == accepted["draft"]
        assert canon_path.read_bytes() == canon_before
        editor.locator('[data-product-step="review"]').click()
        review = editor.get_by_label("完整角色设计审核")
        review.get_by_role("button", name="确认创作定稿", exact=True).click()
        expect(review).to_contain_text("创作设计已在 Studio 内定稿", timeout=15000)
        expect(review.get_by_label("Canon 发布状态")).to_contain_text("尚未发布")
        assert canon_path.read_bytes() == canon_before
        review.get_by_text("高级操作 · Runtime 候选", exact=True).click()
        review.get_by_role("button", name="编译为 Runtime 候选", exact=True).click()
        expect(review).to_contain_text("候选已编译，尚未验证", timeout=15000)
        runtime_draft_id = client.get(draft_url).json()["runtime_candidate"]["draft_id"]
        review.get_by_role("button", name="打开 Runtime 验证").click()
        page.wait_for_function(
            "draftId => new URL(window.location.href).searchParams.get('draft_id') === draftId",
            arg=runtime_draft_id,
            timeout=15_000,
        )
        assert page.evaluate("new URL(window.location.href).searchParams.get('run_id')") is None
        page.get_by_role("tab", name="配队推演", exact=True).click()
        page.get_by_label("离散事件序列", exact=False).fill(json.dumps([{"kind": "use_skill", "actor_id": character.character_id, "skill_id": "e", "at_ms": 0, "source_action_id": "e_setup", "target_id": "enemy_1"}]))
        page.get_by_label("实验推演规则").fill(json.dumps({"expected_behaviors": [{"expectation_id": "ready_created", "feature_id": "state_lifecycle", "kind": "state_exists", "reference_id": "ready", "expected_value": True}]}))
        page.get_by_role("button", name="运行确定性推演", exact=True).click()
        expect(page.get_by_test_id("generic-mechanic-trace")).to_contain_text("grant_ready", timeout=15000)
        design_tab = page.get_by_role("tab", name="设计评估", exact=True)
        design_tab.click()
        unsaved_dialog = page.get_by_role("dialog", name="有未保存的修改")
        if unsaved_dialog.count():
            save_and_continue = unsaved_dialog.get_by_role("button", name="保存并继续", exact=True)
            expect(save_and_continue).to_be_enabled(timeout=15_000)
            save_and_continue.click()
        expect(design_tab).to_have_attribute("aria-selected", "true")
        page.get_by_role("button", name="运行设计检查", exact=True).click()
        expect(page.get_by_test_id("mechanism-verification")).to_contain_text("MECHANISM_VERIFIED", timeout=15000)
        save_draft = page.get_by_role("button", name="保存草稿", exact=True)
        if save_draft.is_enabled():
            save_draft.click()
            expect(page.locator(".combat-save-state")).to_have_attribute("data-status", "saved", timeout=15_000)
            page.get_by_role("button", name="运行设计检查", exact=True).click()
            expect(page.get_by_test_id("mechanism-verification")).to_contain_text("MECHANISM_VERIFIED", timeout=15_000)
        page.get_by_role("button", name="保存本次审核记录", exact=True).click()
        expect(page.locator(".combat-save-state")).to_contain_text("审核记录已保存", timeout=15000)
        expect(page.get_by_test_id("mechanism-verification")).to_contain_text("MECHANISM_VERIFIED", timeout=15000)
        page.get_by_test_id("mechanism-verification").screenshot(path=str(evidence_dir / "phase3-closure-runtime-verification.png"))
        preview = page.get_by_role("button", name="预览正式写回差异", exact=True)
        expect(preview).to_be_enabled()
        preview.click()
        page.get_by_role("checkbox", name="我已检查差异，确认写入正式角色战斗资料").check()
        page.get_by_role("button", name="确认写入世界观", exact=True).click()
        expect(page.get_by_text("已写回正式角色战斗资料，并重新读取确认。", exact=True)).to_be_visible(timeout=15000)
        assert canon_path.read_bytes() != canon_before
        page.goto(authoring_url)
        expect(editor).to_be_visible(timeout=30000)
        editor.locator('[data-product-step="review"]').click()
        expect(editor.get_by_label("Canon 发布状态")).to_contain_text("可执行 SkillKit 已写回正式 Canon")
        assert client.get(f"/api/combat-designer/authoring-drafts/{record.draft_id}").json()["runtime_status"] == "VERIFIED"
        assert len(provider.requests) == 3
        assert sum(method == "POST" and path.endswith("/writeback") for method, path in calls) == 1
        page.screenshot(path=str(evidence_dir / "phase3-closure-published.png"), full_page=True)
        editor.get_by_label("Canon 发布状态").scroll_into_view_if_needed()
        page.screenshot(path=str(evidence_dir / "phase3-closure-publication-status.png"))
        browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get("COMBAT_PHASE3_CLOSURE_BROWSER") != "1", reason="Requires the isolated Combat browser frontend")
def test_design_check_preview_is_read_only_and_repairs_the_selected_skill_by_real_clicks(tmp_path, combat_browser_url):
    """The preview leaves the saved revision alone; explicit review storage is separate."""
    from playwright.sync_api import expect, sync_playwright

    world = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider, adapter=world)
    client = TestClient(create_app(database_path=service.database_path, combat_designer_service=service))
    character_id = "char_kinetic"
    source = client.get(f"/api/combat-designer/characters/{character_id}").json()
    kit = copy.deepcopy(source["kit"])
    kit["skills"]["r"]["status"] = "UNRESOLVED"
    kit["skills"]["r"]["name"] = None
    saved = client.post(
        "/api/combat-designer/drafts",
        json={"kit": kit, "source_fingerprint": kit["source_fingerprint"]},
    )
    assert saved.status_code == 201, saved.text
    draft_id = saved.json()["draft_id"]
    draft_url = f"/api/combat-designer/drafts/{draft_id}"
    before = client.get(draft_url).json()
    world_root = client.app.state.combat_designer.world._root
    canon_path = Path(world_root) / "characters" / "characters.yaml"
    canon_before = canon_path.read_bytes()
    fail_next_evaluation = True

    with client, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1100})

        def route_api(route):
            nonlocal fail_next_evaluation
            request = route.request
            path = "/api/" + request.url.split("/api/", 1)[1]
            if path == "/api/settings/llm":
                route.fulfill(json={"schema_version": "web-llm-provider-settings/0.1", "configuration_source": "none", "configuration_status": "not_configured", "provider": None, "model": None, "base_url": None, "api_key_configured": False, "api_key_masked": None, "credential_source": None, "providers": [], "error_code": None})
                return
            if request.method == "POST" and path == "/api/combat-designer/evaluate" and fail_next_evaluation:
                fail_next_evaluation = False
                route.fulfill(status=503, json={"error": {"code": "SYNTHETIC_CHECK_FAILURE", "message": "合成检查服务暂时不可用。", "stage": "evaluation", "retryable": False, "details": {}, "audit": None}})
                return
            if path == "/api/combat-designer/provider-budget":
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
            response = client.request(request.method, path, content=request.post_data_buffer, headers={"Content-Type": "application/json"})
            route.fulfill(status=response.status_code, body=response.content, content_type="application/json")

        page.route("**/api/**", route_api)
        page.goto(combat_browser_url(f"/skills?character_id={character_id}&draft_id={draft_id}"))
        expect(page.get_by_label("选择世界观角色")).to_have_value(character_id, timeout=30000)
        page.get_by_role("tab", name="设计评估", exact=True).click()

        page.get_by_role("button", name="运行设计检查", exact=True).click()
        expect(page.get_by_role("alert").filter(has_text="合成检查服务暂时不可用。")).to_be_visible(timeout=15000)
        assert client.get(draft_url).json()["revision"] == before["revision"]

        page.get_by_role("button", name="运行设计检查", exact=True).click()
        expect(page.get_by_test_id("design-check-summary")).to_contain_text("待处理问题", timeout=15000)
        code = page.get_by_text("OPTIONAL_R_UNRESOLVED", exact=True)
        assert not code.is_visible()
        expect(page.get_by_role("button", name="前往R 技能", exact=False)).to_be_visible()

        after_preview = client.get(draft_url).json()
        assert after_preview["revision"] == before["revision"]
        assert after_preview["kit"] == before["kit"]
        assert after_preview["review"] == before["review"]
        assert canon_path.read_bytes() == canon_before

        expect(page.get_by_test_id("mechanism-verification")).to_contain_text('"status"')
        page.get_by_role("button", name="前往R 技能", exact=False).click()
        r_status = page.locator('[data-diagnostic-path="skills.r.status"]')
        expect(r_status).to_be_visible()
        expect(r_status).to_be_focused()
        r_status.select_option("NO_SKILL")
        page.get_by_role("button", name="保存草稿", exact=True).click()
        expect(page.locator(".combat-save-state")).to_have_attribute("data-status", "saved", timeout=15000)

        page.get_by_role("tab", name="设计评估", exact=True).click()
        page.get_by_role("button", name="运行设计检查", exact=True).click()
        issues = page.locator('section[aria-label="待处理问题"]')
        expect(issues.get_by_text("R 必须明确设计或标记 NO_SKILL。", exact=True)).to_have_count(0)
        updated = client.get(draft_url).json()
        assert updated["kit"]["skills"]["r"]["status"] == "NO_SKILL"

        page.get_by_role("button", name="保存本次审核记录", exact=True).click()
        expect(page.locator(".combat-feedback")).to_contain_text("审核记录已保存", timeout=15000)
        reviewed = client.get(draft_url).json()
        assert reviewed["revision"] == updated["revision"] + 1
        assert reviewed["review"] is not None
        assert canon_path.read_bytes() == canon_before
        assert provider.requests == []
        browser.close()
