"""Original-port UI clicks routed to real FastAPI/FakeProvider, without a test port."""

import copy
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_optional_r import _r_response
from test_combat_optional_r_mechanics import (
    _failed_r_shape,
    _followup_mark_r_intent,
    _mode_conditioned_r_response,
)
from test_combat_skillkit_compact_generation import _base_kit, _concept_v2, _mechanics_v2, _numeric

from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringSkillIntentIRV1,
    CombatSkillKitMechanicIRV2,
    compile_authoring_skill_intent,
    compile_creative_ir_to_skillkit_v2,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from web.app import create_app


def _echo_imprint_r_intent():
    """Turn the shared synthetic follow-up fixture into the browser case's state."""

    proposal = copy.deepcopy(_followup_mark_r_intent())
    state = {"namespace": "state", "id": "echo_imprint"}
    proposal["skill"]["name"] = "安可·未寄出的回声"
    proposal["skill"]["description"] = "R命中后留下未寄出的回声，等待普攻、E或Q命中兑现。"
    proposal["skill"]["actions"][1]["state"] = state
    proposal["skill"]["reactive_damage"][0]["state"] = state
    proposal["state_definitions"][0].update({
        "state": state,
        "name": "未寄出的回声",
        "purpose": "由R施加并由后续合法技能消费的一次性回声。",
    })
    return proposal


def _reveal_skill_text_editor(editor):
    details = editor.locator("details.combat-readable-skill-edit")
    if not details.evaluate("element => element.open"):
        details.locator("summary").click()


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_R_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the isolated Combat browser frontend.",
)
def test_mode_conditioned_r_damage_repairs_reviews_saves_and_runs_on_original_port(
    tmp_path,
    combat_browser_url,
):
    """A bad Mode event is corrected into a typed Runtime event binding via real UI clicks."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    concept = _concept_v2()
    invalid = _mode_conditioned_r_response()
    repaired = _echo_imprint_r_intent()
    provider = FakeProvider([
        (json.dumps(item, ensure_ascii=False), "stop")
        for item in [concept.model_dump(mode="json"), _authoring_response(), invalid, repaired]
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        before = client.get(url).json()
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
            page.goto(combat_browser_url("/skills?character_id=test_striker"))
            page.get_by_label("打开已保存的战斗设计草稿").select_option(
                label="合成突击手 · 创作草稿 · r1"
            )
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(5).click()
            _reveal_skill_text_editor(editor)
            editor.get_by_label("R创作描述").fill("受控的状态链测试提案")
            editor.get_by_role("button", name="AI 创建此技能", exact=True).click()
            expect(editor.get_by_role("status").last).to_contain_text("先保存当前编辑")
            assert len(provider.requests) == 2
            editor.get_by_role("button", name="保存并继续 AI 设计").click()
            preview = editor.get_by_role("region", name="局部 AI 提案", exact=True)
            expect(preview).to_be_visible(timeout=15000)
            expect(preview).to_contain_text("安可·未寄出的回声")
            repair_request = json.dumps(provider.requests[-1], ensure_ascii=False)
            for expected_value in (
                "skill.modes[0].actions[0].condition_state.id",
                "DAMAGE_STATE_CONDITION_EVENT_INVALID",
                "skill.reactive_damage",
                "source_skill_slots",
                "supported_source_skill_slots",
                "target_mapping",
                "source_event_semantics",
                "generic_skill_used_effect",
                "Mode 只选择当前技能事件",
            ):
                assert expected_value in repair_request

            current = client.get(url).json()
            assert current["draft"]["r_status"] == "UNKNOWN"
            assert current["draft"]["skills"]["r"]["description"] == "受控的状态链测试提案"
            preview.get_by_role("button", name="接受局部提案", exact=True).click()
            expect(editor.get_by_label("R创作名称")).to_have_value("安可·未寄出的回声")
            expect(editor).to_contain_text("条件伤害")
            saved = client.get(url).json()
            assert saved["draft_id"] == before["draft_id"]
            assert saved["revision"] == current["revision"] + 1
            assert saved["draft"]["r_status"] == "DEFINED"
            for slot in ("basic_attack", "passive", "e", "q", "support"):
                assert saved["draft"]["skills"][slot] == before["draft"]["skills"][slot]

            page.reload()
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(5).click()
            expect(editor.get_by_label("R创作名称")).to_have_value("安可·未寄出的回声")
            expect(editor).to_contain_text("条件伤害")

            run = service._load_generation_run(run_id)
            accepted = next(
                item for item in reversed(run.audits)
                if item.get("proposal_applied") and item.get("target_slot") == "r"
            )
            source_intent = accepted["proposal_ir"]["source_intent_ir"]
            typed = CombatAuthoringSkillIntentIRV1.model_validate(source_intent)
            compiled_skill, added_states = compile_authoring_skill_intent(
                typed, concept, existing_states=[]
            )
            assert compiled_skill.skill.status == "DEFINED"
            assert typed.skill.reactive_damage[0].source_skill_slots == ["basic_attack", "e", "q"]
            assert [state.state_id for state in added_states] == ["echo_imprint"]
            assert added_states[0].lifecycle == "timed"

            mechanics_payload = _mechanics_v2().model_dump(mode="json")
            mechanics_payload["skills"]["r"] = compiled_skill.skill.model_dump(mode="json")
            mechanics_payload["states"].extend(
                state.model_dump(mode="json") for state in added_states
            )
            mechanics_payload["mechanic_program"] = accepted["proposal_mechanic_program"]
            mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
            kit = compile_creative_ir_to_skillkit_v2(
                concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit()
            )
            actor = kit.character_id
            runtime_events = [{
                "event_id": "r_use",
                "event_type": "skill_used",
                "at_ms": 50,
                "source": {"actor_id": actor, "skill_slot": "r", "source_action_id": "typed_r"},
            }]
            runtime_events.extend({
                "event_id": f"r_hit_{target_id}",
                "event_type": "direct_hit",
                "at_ms": 100 + index,
                "source": {
                    "actor_id": actor,
                    "skill_slot": "r",
                    "source_action_id": "typed_r",
                    "target_id": target_id,
                },
            } for index, target_id in enumerate(("enemy_1", "enemy_2", "enemy_3", "enemy_4")))
            runtime_events.extend([
                {"event_id": "basic_hit_enemy_1", "event_type": "direct_hit", "at_ms": 1100,
                 "source": {"actor_id": actor, "skill_slot": "basic_attack", "source_action_id": "typed_basic", "target_id": "enemy_1"}},
                {"event_id": "basic_hit_enemy_2", "event_type": "direct_hit", "at_ms": 1101,
                 "source": {"actor_id": actor, "skill_slot": "basic_attack", "source_action_id": "typed_basic", "target_id": "enemy_2"}},
                {"event_id": "e_hit_enemy_3", "event_type": "direct_hit", "at_ms": 1200,
                 "source": {"actor_id": actor, "skill_slot": "e", "source_action_id": "typed_e", "target_id": "enemy_3"}},
                {"event_id": "q_hit_enemy_4", "event_type": "direct_hit", "at_ms": 1300,
                 "source": {"actor_id": actor, "skill_slot": "q", "source_action_id": "typed_q", "target_id": "enemy_4"}},
                {"event_id": "basic_repeat_enemy_1", "event_type": "direct_hit", "at_ms": 1400,
                 "source": {"actor_id": actor, "skill_slot": "basic_attack", "source_action_id": "typed_basic_repeat", "target_id": "enemy_1"}},
                {"event_id": "e_repeat_enemy_3", "event_type": "direct_hit", "at_ms": 1500,
                 "source": {"actor_id": actor, "skill_slot": "e", "source_action_id": "typed_e_repeat", "target_id": "enemy_3"}},
                {"event_id": "q_repeat_enemy_4", "event_type": "direct_hit", "at_ms": 1600,
                 "source": {"actor_id": actor, "skill_slot": "q", "source_action_id": "typed_q_repeat", "target_id": "enemy_4"}},
            ])
            trace = interpret_mechanic_program(kit.mechanic_program, runtime_events)
            reactive_effects = [
                effect for effect in trace["effects"]
                if effect["effect_id"] == "r_reactive_damage_0"
            ]
            assert [effect["source"]["target_id"] for effect in reactive_effects] == [
                "enemy_1", "enemy_2", "enemy_3", "enemy_4",
            ]
            r_activation_effects = [
                effect for effect in trace["effects"]
                if effect["effect_id"] == "typed_r_main_0"
            ]
            assert len(r_activation_effects) == 1
            assert r_activation_effects[0]["target"] == "all_enemies"
            for target_id in ("enemy_1", "enemy_2", "enemy_3", "enemy_4"):
                assert not trace["states_by_actor"].get(target_id, {}).get("echo_imprint")
            assert trace["execution_evidence"]["rejected_operations"] == 0
            assert trace["execution_evidence"]["events_accepted"] == len(runtime_events)
            assert len(provider.requests) == 4
            assert not unexpected
            browser.close()


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_R_BROWSER_ACCEPTANCE") != "1",
    reason="Requires the isolated Combat browser frontend.",
)
@pytest.mark.parametrize(("repair_succeeds", "cross_skill_state"), [(True, False), (True, True), (False, False)])
def test_real_clicks_through_fake_provider_and_revisioned_storage(
    tmp_path,
    repair_succeeds,
    cross_skill_state,
    combat_browser_url,
):
    """No canned success endpoint: proposals, rejection and persistence use real services."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    changed = _r_response()
    changed["skill"]["description"] = "受控的第二版 R 效果，保留其他技能。"
    concept = _concept_v2()
    source_authoring = _authoring_response()
    state_id = "frost_line"
    valid_r = _r_response()
    if cross_skill_state:
      source_authoring["skills"]["support"]["actions"].append({
          "kind": "state_apply", "machine_event": "legal_support_switch",
          "trigger_text": "合法Support切入时建立光环", "target": "team",
          "reference_id": state_id, "state_operation": "create",
          "detail": "受控Runtime跨技能状态来源",
      })
      direct_hit = valid_r["skill"]["actions"][0]
      valid_r["skill"]["actions"] = [
          direct_hit,
          {"kind": "state_consume", "machine_event": "direct_hit", "trigger_text": "R命中时消费Support光环",
           "target": "selected_enemy", "reference_id": state_id, "state_operation": "consume_on_direct_hit"},
          {**direct_hit, "machine_event": "state_consumed", "condition_state_id": state_id,
           "trigger_text": "消费Support光环后追加伤害"},
      ]
    responses = [concept.model_dump(mode="json"), source_authoring, _failed_r_shape(),
                 valid_r if repair_succeeds else _failed_r_shape(long_description=False),
                 valid_r, changed, valid_r]
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in responses])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        original = copy.deepcopy(client.get(url).json()["draft"])
        unexpected = []
        requests = []
        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = request.url.split("/api/", 1)[-1]
                # Only this synthetic run may mutate. No request can reach the
                # production API, a Provider, Canon, or the real Studio database.
                if request.method != "GET" and not path.startswith(f"combat-designer/ai/generation-runs/{run_id}/authoring-draft"):
                    unexpected.append((request.method, path))
                    route.fulfill(status=500, body="Blocked unexpected mutation")
                    return
                if path == "settings/llm":
                    route.fulfill(json={"schema_version": "web-llm-provider-settings/0.1", "configuration_source": "user_settings", "configuration_status": "ready", "provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com", "api_key_configured": True, "api_key_masked": "••••••••", "credential_source": "user_settings", "error_code": None, "providers": []})
                    return
                requests.append((request.method, path))
                response = client.request(request.method, "/api/" + path, content=request.post_data_buffer, headers={"Content-Type": "application/json"})
                route.fulfill(status=response.status_code, body=response.content, content_type=response.headers.get("content-type", "application/json"))

            page.route("**/api/**", route_api)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(combat_browser_url("/skills?character_id=test_striker"))
            page.get_by_label("打开已保存的战斗设计草稿").select_option(
                label="合成突击手 · 创作草稿 · r1"
            )
            editor = page.get_by_label("可编辑创作草稿")
            expect = playwright_api.expect

            def open_r():
                expect(editor).to_be_visible(timeout=30000)
                editor.locator('[data-product-step="skills"]').click()
                editor.locator(".combat-authoring-skill-rail button").nth(5).click()
                _reveal_skill_text_editor(editor)

            def request_r():
                editor.get_by_role("button", name="AI 创建此技能", exact=True).click()
                preview = editor.get_by_role("region", name="局部 AI 提案", exact=True)
                expect(preview).to_be_visible(timeout=15000)
                return preview

            open_r()
            editor.get_by_label("R创作描述").fill("用户尚未保存的受控 R 思路")
            editor.get_by_role("button", name="AI 创建此技能", exact=True).click()
            assert len(provider.requests) == 2  # Dirty edits stop before generation.
            expect(editor.get_by_role("status").last).to_contain_text("先保存当前编辑")
            editor.get_by_role("button", name="保存并继续 AI 设计").click()
            preview = editor.get_by_role("region", name="局部 AI 提案", exact=True)
            if not repair_succeeds:
                expect(editor.get_by_role("status").last).to_contain_text("未通过校验", timeout=15000)
                expect(preview).to_have_count(0)
                editor.get_by_text("查看技能提案错误字段", exact=True).click()
                for code in ("RESOURCE_DIRECTION_CONFLICT", "ACTION_EVENT_UNSUPPORTED", "STATE_CONSUMPTION_PRECONDITION_REQUIRED", "R_ACTION_EVENT_REQUIRED"):
                    expect(editor).to_contain_text(code)
                saved = client.get(url).json()["draft"]
                assert saved["skills"]["r"]["description"] == "用户尚未保存的受控 R 思路"
                for slot in ("basic_attack", "passive", "e", "q", "support"):
                    assert saved["skills"][slot] == original["skills"][slot]
                assert saved["core_concept"] == original["core_concept"]
                assert len(provider.requests) == 4 and not unexpected
                artifact_dir = Path(os.environ.get("COMBAT_R_BROWSER_ARTIFACT_DIR", str(tmp_path)))
                artifact_dir.mkdir(parents=True, exist_ok=True)
                editor.screenshot(path=str(artifact_dir / "r-mechanic-failure-preserved.png"))
                browser.close()
                return
            expect(preview).to_be_visible(timeout=15000)
            if cross_skill_state:
                provider_request = json.dumps(provider.requests[-1], ensure_ascii=False)
                assert "runtime_state_creation_paths" in provider_request
                assert "frost_line" in provider_request and "support_entry" in provider_request
                assert "legal_support_switch" not in provider_request
            saved_before_review = client.get(url).json()
            assert saved_before_review["draft"]["skills"]["r"]["description"] == "用户尚未保存的受控 R 思路"
            preview.get_by_role("button", name="拒绝局部提案", exact=True).click()
            expect(preview).to_have_count(0)
            assert client.get(url).json() == saved_before_review

            preview = request_r()
            preview.get_by_role("button", name="接受局部提案", exact=True).click()
            expect(editor.get_by_label("R创作名称")).to_have_value(_r_response()["skill"]["name"])
            page.reload()
            open_r()
            expect(editor.get_by_label("R创作名称")).to_have_value(_r_response()["skill"]["name"])
            accepted = client.get(url).json()
            assert accepted["draft"]["r_status"] == "DEFINED"
            # Compile the exact accepted audit IR, not another hand-crafted R.
            stored_run = service._load_generation_run(run_id)
            accepted_ir = next(item["proposal_ir"]["skill"] for item in reversed(stored_run.audits) if item.get("proposal_applied") and item.get("target_slot") == "r")
            mechanics_payload = _mechanics_v2().model_dump(mode="json")
            if cross_skill_state:
                mechanics_payload["skills"]["support"]["actions"].append({
                    "kind": "state_apply", "machine_event": "legal_support_switch",
                    "trigger_text": "legal_support_switch", "target": "team",
                    "reference_id": state_id, "state_operation": "create",
                })
            mechanics_payload["skills"]["r"] = accepted_ir
            mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
            concept = _concept_v2()
            kit = compile_creative_ir_to_skillkit_v2(concept, mechanics, _numeric(concept, mechanics), base_kit=_base_kit())
            events = []
            kits = [kit.model_dump(mode="json")]
            if cross_skill_state:
                ally_base = copy.deepcopy(_base_kit())
                ally_base.update(character_id="controlled_ally", display_name="受控队友")
                ally_mechanics = _mechanics_v2()
                ally = compile_creative_ir_to_skillkit_v2(concept, ally_mechanics, _numeric(concept, ally_mechanics), base_kit=ally_base)
                kits.append(ally.model_dump(mode="json"))
                events.extend([
                    {"at_ms": 0, "kind": "support_switch", "actor_id": kit.character_id, "source_action_id": "create_aura", "target_id": "enemy_1"},
                    {"at_ms": 100, "kind": "use_skill", "actor_id": kit.character_id, "skill_id": "r", "source_action_id": "accepted_r", "target_id": "enemy_1"},
                    {"at_ms": 200, "kind": "direct_hit", "source_action_id": "accepted_r", "target_id": "enemy_1", "legal": True, "cause_damage_id": "accepted_r_hit"},
                ])
            else:
                events.extend([
                    {"at_ms": 0, "kind": "use_skill", "actor_id": kit.character_id, "skill_id": "r", "source_action_id": "accepted_r", "target_id": "enemy_1"},
                    {"at_ms": 100, "kind": "direct_hit", "source_action_id": "accepted_r", "target_id": "enemy_1", "legal": True, "cause_damage_id": "accepted_r_hit"},
                ])
            runtime = service.simulate({"kits": kits, "initial_active_actor_id": "controlled_ally" if cross_skill_state else kit.character_id,
                                        "team_rules": {"support_meter_cap": 100, "support_meter_cost": 0}, "events": events})
            trace = runtime["generic_mechanic"]["traces_by_actor"][kit.character_id]
            expected_r_damage = 2 if cross_skill_state else 1
            assert sum(effect["effect_type"] == "damage" and effect["source"]["skill_slot"] == "r" for effect in trace["effects"]) == expected_r_damage
            if cross_skill_state:
                assert trace["execution_evidence"]["rejected_operations"] == 0
                assert any(effect["effect_type"] == "state_consume" and effect["state_id"] == "frost_line" for effect in trace["effects"])
            artifact_dir = Path(os.environ.get("COMBAT_R_BROWSER_ARTIFACT_DIR", str(tmp_path)))
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "accepted-r-runtime-evidence.json").write_text(json.dumps({
                "scope": "Accepted synthetic R only; existing kit capability gaps remain unverified.",
                "execution_backend": kit.execution_backend, "execution_evidence": trace["execution_evidence"],
                "effects": trace["effects"], "resources": runtime["resources"], "kit_trace_status": trace["status"],
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            editor.get_by_role("button", name="AI 修改此技能", exact=True).click()
            preview = editor.get_by_role("region", name="局部 AI 提案", exact=True)
            expect(preview).to_be_visible(timeout=15000)
            assert client.get(url).json() == accepted
            preview.get_by_role("button", name="接受局部提案", exact=True).click()
            expect(editor.get_by_label("R创作描述")).to_have_value(changed["skill"]["description"])

            editor.get_by_role("button", name="标记为未配置", exact=True).click()
            editor.get_by_role("button", name="保存创作草稿", exact=True).click()
            expect(editor.get_by_text("启用 R 技能槽", exact=True)).to_be_visible()
            page.reload()
            open_r()
            current = client.get(url).json()
            assert current["draft"]["r_status"] == "NO_SKILL" and "r" not in current["draft"]["skills"]
            # An enabled but incomplete blank slot remains editable across save.
            editor.get_by_role("button", name="启用 R 技能槽", exact=True).click()
            editor.get_by_role("button", name="保存创作草稿", exact=True).click()
            expect(editor.get_by_role("status").last).to_contain_text("已保存")
            page.reload()
            open_r()
            assert client.get(url).json()["draft"]["r_status"] == "UNKNOWN"
            preview = request_r()
            expect(preview).to_contain_text(_r_response()["skill"]["name"])
            artifact_dir = Path(os.environ.get("COMBAT_R_BROWSER_ARTIFACT_DIR", str(tmp_path)))
            artifact_dir.mkdir(parents=True, exist_ok=True)
            preview.screenshot(path=str(artifact_dir / "r-real-fake-provider-review.png"))
            preview.get_by_role("button", name="拒绝局部提案", exact=True).click()
            expect(preview).to_have_count(0)
            final = client.get(url).json()["draft"]
            for slot in ("basic_attack", "passive", "e", "q", "support"):
                assert final["skills"][slot] == original["skills"][slot]
            for key in ("numeric", "core_concept", "stage_c_proposal", "combat_identity"):
                assert final[key] == original[key]
            assert not unexpected
            assert len(provider.requests) == 7
            assert sum(method == "POST" and path.endswith("/propose-skill") for method, path in requests) == 4
            browser.close()
