"""Real viewport assertions on the original UI with an isolated Fake Provider API."""

import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from test_combat_authoring_names import _authoring_response, _name_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2
from test_global_naming_contract import names
from web.app import create_app
from web.services.combat_designer import _authoring_c3_rule_values


pytestmark = pytest.mark.skipif(os.environ.get("AI_REVIEW_VIEWPORT_BROWSER") != "1", reason="Requires original port 3000")


@pytest.fixture
def workbench(tmp_path):
    """Every mutation stays in tmp_path; production SQLite/Provider settings are unreachable."""
    api = pytest.importorskip("playwright.sync_api")
    c3_effect, slots = _authoring_c3_rule_values(include_r=False)
    constellations = [{"id": f"C{i}", "name": f"待审篇章{i}",
                       "effect": f"合成机制{i}。" + "这是一段用于拉开操作与审核位置的机制说明。" * 16}
                      for i in range(1, 7)]
    constellations[2].update(effect=c3_effect, progression_modifiers={"skill_level_bonus": 3, "skill_slots": slots})
    pending = {"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [], "constellations": constellations}
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [
        _concept_v2().model_dump(mode="json"), _authoring_response(), pending,
    ]])
    service, _ = _service(tmp_path, provider)
    evidence = Path(os.environ.get("AI_REVIEW_VIEWPORT_ARTIFACT_DIR", str(tmp_path)))
    evidence.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        initial = client.get(url).json()
        draft = copy.deepcopy(initial["draft"])
        draft["numeric"] = {**pending, "constellations": [{**item, "name": f"已存篇章{i}"} for i, item in enumerate(constellations, 1)]}
        saved = client.put(url, json={"expected_revision": initial["revision"], "base_draft": initial["draft"], "draft": draft})
        assert saved.status_code == 200, saved.text
        generated = client.post(url + "/propose-numeric", json={"expected_revision": saved.json()["revision"], "proposal_scope": "constellations", "redesign_existing": True})
        assert generated.status_code == 200, generated.text
        with api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 780}, reduced_motion="reduce")
            page.add_init_script("""(() => {
              window.__aiReviewNavigations = [];
              const scroll = Element.prototype.scrollIntoView;
              Element.prototype.scrollIntoView = function(options) {
                if (this.hasAttribute('data-ai-review-heading')) window.__aiReviewNavigations.push({
                  key: this.closest('[data-ai-review-key]').dataset.aiReviewKey, behavior: options?.behavior
                });
                return scroll.call(this, options);
              };
            })();""")
            unexpected, held = [], []
            controls = {"hold_names": False}

            def bridge(route):
                request = route.request
                path = request.url.split("/api/", 1)[1]
                if controls["hold_names"] and path.endswith("/propose-name"):
                    held.append(route)
                    return
                if path == "settings/llm":
                    route.fulfill(json={"schema_version": "web-llm-provider-settings/0.1", "configuration_source": "user_settings", "configuration_status": "ready", "provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com", "api_key_configured": True, "api_key_masked": "••••••••", "credential_source": "user_settings", "error_code": None, "providers": []})
                    return
                if request.method != "GET" and not path.startswith(f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"):
                    unexpected.append((request.method, path))
                    route.fulfill(status=500, body="Production mutation blocked")
                    return
                response = client.request(request.method, "/api/" + path, content=request.post_data_buffer, headers={"Content-Type": "application/json"})
                route.fulfill(status=response.status_code, body=response.content, content_type="application/json")

            page.route("**/api/**", bridge)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(f"http://127.0.0.1:3000/skills?character_id=char_office_006&draft_id={saved.json()['draft_id']}")
            editor = page.get_by_label("可编辑创作草稿")
            api.expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="constellations"]').click()
            yield SimpleNamespace(page=page, editor=editor, provider=provider, client=client, url=url, run_id=run_id,
                                  expect=api.expect, evidence=evidence, controls=controls, held=held, bridge=bridge)
            assert not unexpected
            after = client.get(url).json()
            assert after["revision"] == saved.json()["revision"]
            assert after["draft"] == saved.json()["draft"]
            browser.close()


@pytest.mark.parametrize("motion", ["reduce", "no-preference"])
def test_lower_constellation_rename_reveals_its_own_heading_and_comparison(workbench, motion):
    """The result is above the initiating C6 card; nearest-edge scrolling hides its title."""
    w = workbench
    w.page.emulate_media(reduced_motion=motion)
    w.provider.responses.append((json.dumps(names("constellation", "C6", ["灯火未眠", "请慢用", "Afterglow"])), "stop"))
    button = w.editor.locator('[data-constellation-id="C6"]').get_by_role("button", name="AI 重新命名 C6", exact=True)
    button.evaluate("node => node.scrollIntoView({block: 'end'})")
    button.click()
    panel = w.editor.get_by_test_id("authoring-name-proposal-C6")
    w.expect(panel).to_contain_text("灯火未眠", timeout=15000)
    heading = panel.get_by_role("heading", name="C6 · 名称建议", exact=True)
    comparison = panel.get_by_role("region", name="C6命座名称修改对比", exact=True)
    w.expect(heading).to_be_in_viewport(ratio=1)
    w.expect(comparison).to_be_in_viewport(ratio=0.9)
    w.expect(heading).to_be_focused()
    assert w.page.evaluate("window.__aiReviewNavigations.at(-1).behavior") == ("instant" if motion == "reduce" else "smooth")
    assert heading.bounding_box()["y"] >= 100
    assert heading.evaluate("node => {const r=node.getBoundingClientRect(); return node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}")
    w.page.screenshot(path=str(w.evidence / f"lower-c6-name-review-{motion}.png"))


def test_group_naming_reveals_review_above_or_below_original_operation(workbench):
    """The trigger stays at the viewport bottom; the inserted review must be navigated to."""
    w = workbench
    response = _name_response("constellation_group", None, [f"C{i}" for i in range(1, 7)], "旅途")
    w.provider.responses.append((json.dumps(response), "stop"))
    button = w.editor.get_by_role("button", name="AI 优化整组六命座名称", exact=True)
    button.evaluate("node => node.scrollIntoView({block: 'end'})")
    button.click()
    review = w.editor.get_by_role("region", name="整组六命座名称协调建议", exact=True)
    w.expect(review).to_be_visible(timeout=15000)
    w.page.screenshot(path=str(w.evidence / "group-naming-review.png"))
    w.expect(review.get_by_role("heading").first).to_be_in_viewport(ratio=1)
    w.expect(review.locator("tbody tr").first).to_be_in_viewport(ratio=0.9)
    w.expect(review.get_by_role("heading").first).to_be_focused()


@pytest.mark.parametrize("group", [False, True])
def test_skill_name_review_reveals_current_names_and_proposals(workbench, group):
    w = workbench
    if group:
        response = _name_response("skill_group", None, ["basic_attack", "passive", "e", "q", "support"], "旅途")
        for item in response["items"]:
            for candidate in item["candidates"]:
                candidate["name"] = candidate["name"].replace("basic_attack", "普攻")
    else:
        response = names("skill", "e", ["请把灯留下", "燕返", "Encore"])
    w.provider.responses.append((json.dumps(response), "stop"))
    w.editor.locator('[data-product-step="skills"]').click()
    w.editor.locator(".combat-authoring-skill-rail button").nth(2).click()
    button = w.editor.get_by_role("button", name="AI 优化整组名称", exact=True) if group else w.editor.locator('[data-diagnostic-slot="e"]').get_by_role("button", name="AI 重新命名", exact=True)
    button.evaluate("node => node.scrollIntoView({block:'end'})")
    button.click()
    panel = w.editor.get_by_role("region", name="整组技能名称协调建议", exact=True) if group else w.editor.get_by_test_id("authoring-name-proposal-e")
    w.expect(panel).to_be_visible(timeout=15000)
    w.expect(panel.get_by_role("heading").first).to_be_focused()
    w.expect(panel.get_by_role("heading").first).to_be_in_viewport(ratio=1)
    if not group:
        w.expect(panel.get_by_role("region", name="e技能名称修改对比", exact=True)).to_be_in_viewport(ratio=0.9)


def generate_name(w, slot, values):
    w.provider.responses.append((json.dumps(names("constellation", slot, values)), "stop"))
    button = w.editor.locator(f'[data-constellation-id="{slot}"]').get_by_role("button", name=f"AI 重新命名 {slot}", exact=True)
    button.evaluate("node => node.scrollIntoView({block:'end'})")
    button.click()
    review = w.editor.get_by_test_id(f"authoring-name-proposal-{slot}")
    w.expect(review).to_contain_text(values[0], timeout=15000)
    return review


def two_frames(page):
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")


def test_multiple_candidates_manual_scroll_and_historical_reload_do_not_steal_viewport(workbench):
    w = workbench
    generate_name(w, "C2", ["午后邮差", "燕返", "Encore"])
    current = generate_name(w, "C6", ["灯火未眠", "请慢用", "Afterglow"])
    w.expect(current.get_by_role("heading").first).to_be_focused()
    records = w.client.get(f"/api/combat-designer/ai/generation-runs/{w.run_id}").json()["authoring_name_proposals"]
    assert {item["target_id"] for item in records} == {"C2", "C6"}
    w.page.mouse.move(1380, 350)
    before = w.page.evaluate("scrollY")
    w.page.mouse.wheel(0, 1100)
    w.page.wait_for_function("previous => scrollY > previous + 100", arg=before)
    two_frames(w.page)
    position = w.page.evaluate("scrollY")
    assert len(w.page.evaluate("window.__aiReviewNavigations")) == 2
    # Actual refresh with two persisted proposals, not a mock of a scroll method.
    w.page.reload()
    w.expect(w.editor).to_be_visible(timeout=30000)
    w.expect(w.editor.get_by_test_id("authoring-name-proposal-C6")).to_contain_text("灯火未眠")
    two_frames(w.page)
    assert w.page.evaluate("window.__aiReviewNavigations.length") == 0
    assert w.page.locator("[data-ai-review-heading]:focus").count() == 0
    # Native restoration may clamp while the async workspace loads; the app
    # must not counteract that by scrolling to a historical review heading.
    w.expect(w.editor.get_by_test_id("authoring-name-proposal-C6").get_by_role("heading").first).not_to_be_in_viewport()


def test_generating_feedback_prevents_duplicate_calls_and_failure_keeps_original_position(workbench):
    w = workbench
    old = generate_name(w, "C2", ["午后邮差", "燕返", "Encore"])
    before_draft = w.client.get(w.url).json()
    w.provider.responses.append((json.dumps({"invalid": "Controlled schema failure"}), "stop"))
    w.controls["hold_names"] = True
    button = w.editor.locator('[data-constellation-id="C6"]').get_by_role("button", name="AI 重新命名 C6", exact=True)
    button.evaluate("node => node.scrollIntoView({block:'end'})")
    button.focus()
    button.press("Enter")
    feedback = w.editor.locator('[data-ai-operation-source="pending-name:C6"]')
    w.expect(feedback).to_have_attribute("data-state", "generating")
    w.expect(feedback).to_be_in_viewport()
    w.expect(button).to_be_disabled()
    assert len(w.held) == 1
    assert w.page.evaluate("window.__aiReviewNavigations.length") == 1
    position = w.page.evaluate("scrollY")
    w.controls["hold_names"] = False
    w.bridge(w.held.pop())
    w.expect(feedback).to_have_attribute("data-state", "error")
    w.expect(feedback).to_be_in_viewport()
    w.expect(old).to_contain_text("午后邮差")
    two_frames(w.page)
    assert abs(w.page.evaluate("scrollY") - position) < 8
    assert w.page.evaluate("window.__aiReviewNavigations.length") == 1
    assert w.client.get(w.url).json() == before_draft


def test_cached_response_without_new_proposal_does_not_jump_to_old_review(workbench):
    w = workbench
    generate_name(w, "C2", ["午后邮差", "燕返", "Encore"])
    calls = len(w.provider.requests)
    button = w.editor.locator('[data-constellation-id="C2"]').get_by_role("button", name="AI 重新命名 C2", exact=True)
    button.evaluate("node => node.scrollIntoView({block:'end'})")
    button.click()
    feedback = w.editor.locator('[data-ai-operation-source="pending-name:C2"]')
    w.expect(feedback).to_have_attribute("data-state", "ready")
    w.expect(feedback).to_contain_text("没有生成新方案")
    two_frames(w.page)
    assert len(w.provider.requests) == calls
    assert w.page.evaluate("window.__aiReviewNavigations.length") == 1
    w.expect(w.editor.get_by_test_id("authoring-name-proposal-C2").get_by_role("heading").first).not_to_be_in_viewport()


def test_late_result_cannot_reselect_target_or_take_focus_after_user_navigation(workbench):
    w = workbench
    w.provider.responses.append((json.dumps(names("constellation", "C6", ["灯火未眠", "请慢用", "Afterglow"])), "stop"))
    w.controls["hold_names"] = True
    button = w.editor.locator('[data-constellation-id="C6"]').get_by_role("button", name="AI 重新命名 C6", exact=True)
    button.click()
    w.expect(w.editor.locator('[data-ai-operation-source="pending-name:C6"]')).to_have_attribute("data-state", "generating")
    selected = w.editor.locator(".combat-constellation-selector button").filter(has_text="C4")
    selected.click()
    w.expect(selected).to_have_attribute("aria-pressed", "true")
    position = w.page.evaluate("scrollY")
    w.controls["hold_names"] = False
    w.bridge(w.held.pop())
    w.expect(button).to_be_enabled()
    two_frames(w.page)
    w.expect(selected).to_have_attribute("aria-pressed", "true")
    w.expect(selected).to_be_focused()
    assert abs(w.page.evaluate("scrollY") - position) < 8
    assert w.page.evaluate("window.__aiReviewNavigations.length") == 0


def test_skill_redesign_and_pending_constellation_mechanic_review_are_visible(workbench):
    w = workbench
    response = {"schema_version": "combat_authoring_skill_ir_v1", "slot": "support", "skill": _authoring_response()["skills"]["support"]}
    response["skill"]["description"] = "合成的新支援表现，不改写其他技能。"
    w.provider.responses.append((json.dumps(response), "stop"))
    w.editor.locator('[data-product-step="skills"]').click()
    w.editor.locator(".combat-authoring-skill-rail button").nth(4).click()
    button = w.editor.locator('[data-diagnostic-slot="support"]').get_by_role("button", name="AI 修改此技能", exact=True)
    button.evaluate("node => node.scrollIntoView({block:'end'})")
    button.click()
    review = w.editor.get_by_role("region", name="局部 AI 提案", exact=True)
    w.expect(review).to_contain_text("合成的新支援表现", timeout=15000)
    w.expect(review.get_by_role("heading").first).to_be_focused()
    w.expect(review.get_by_role("heading").first).to_be_in_viewport(ratio=1)
    w.expect(review.locator(".combat-ai-scope-diff article").first).to_be_in_viewport(ratio=0.8)
    w.provider.responses.append((json.dumps({"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [], "constellations": [{"id": "C6", "name": "不会应用的模型名", "effect": "合成的新机制；当前名称保持不变。"}]}), "stop"))
    w.editor.locator('[data-product-step="constellations"]').click()
    w.editor.locator('[data-constellation-id="C6"]').get_by_role("button", name="AI 重设计 C6 机制", exact=True).click()
    mechanism = w.editor.get_by_role("region", name="C6命座机制修改对比", exact=True)
    w.expect(mechanism).to_contain_text("合成的新机制", timeout=15000)
    w.expect(mechanism.get_by_role("heading").first).to_be_focused()
    w.expect(mechanism.get_by_role("heading").first).to_be_in_viewport(ratio=1)
    w.expect(mechanism.get_by_role("region", name="C6机制前后内容", exact=True)).to_be_in_viewport(ratio=0.9)
