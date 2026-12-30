"""Normal Fake Provider Typed creation and isolated Canon closure coverage."""

from __future__ import annotations

import copy
import json
import os
import time
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_LEVEL_BONUS,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
    CANON_STANDARD_GROWTH_CURVE_ID,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIntentIRV1,
    compile_skillkit_mechanic_intent,
    build_numeric_targets,
)
from persistence import PersistenceUnitOfWork
from synthetic_combat_world import build_synthetic_combat_world
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    FakeProvider,
    _concept_v2,
    _mechanics_v2,
    _numeric,
    _poll,
    _service,
    _start,
)
from test_combat_skillkit_compact_generation import _concept_v2
from web.app import create_app
from web.services.combat_world import LocalCombatWorldAdapter


def _normal_typed_inputs(tmp_path: Path):
    """Build bounded Stage A/B/C replies without supplying a Generic Program."""

    world_root = build_synthetic_combat_world(tmp_path / "synthetic-canon")
    adapter = LocalCombatWorldAdapter(root=world_root)
    character = adapter.get_character(CHARACTER_ID)
    adapter.standard_skill_growth_curve = lambda _character_id=None: {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }

    concept_payload = _concept_v2().model_dump(mode="python")
    concept_payload["combat_identity"] = copy.deepcopy(character.kit["combat_identity"])
    concept_payload["core_mechanic"]["name"] = "霜势与霜线"
    concept_payload["core_mechanic"]["rule"] = "普攻与 E 命中获得霜势；E 建立霜线，Q 消耗霜势并消费霜线。"
    concept_payload["core_mechanic"]["mechanic_features"] = [
        "resource_tracking",
        "state_lifecycle",
    ]
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)

    def action(kind: str, timing: str, target: str, trigger: str, **fields):
        return {
            "kind": kind,
            "timing_intent": timing,
            "trigger_text": trigger,
            "target": target,
            **fields,
        }

    def skill(name: str, description: str, input_type: str, role: str, actions: list[dict], **fields):
        return {
            "status": "DEFINED",
            "name": name,
            "description": description,
            "input_type": input_type,
            "trigger": f"{name} 的明确触发条件。",
            "role_in_loop": role,
            "actions": actions,
            **fields,
        }

    resource = {"namespace": "resource", "id": "frost_momentum"}
    state = lambda identifier: {"namespace": "state", "id": identifier}
    intent_payload = {
        "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        "skills": {
            "basic_attack": skill(
                "凝霜击",
                "普通攻击命中积累霜势。",
                "direct_action",
                "build",
                [action("resource_gain", "direct_hit", "self", "普通攻击直接命中", resource=resource)],
            ),
            "passive": skill(
                "退潮清场",
                "目标失效时清理残留标记。",
                "passive_trigger",
                "utility",
                [action(
                    "state_clear", "target_invalidated", "enemy", "目标失效",
                    state=state("passive_mark"), state_operation="clear",
                )],
            ),
            "e": skill(
                "冰棱突击",
                "命中获得霜势并建立三种可追踪状态。",
                "direct_action",
                "setup",
                [
                    action("resource_gain", "direct_hit", "self", "E 直接命中", resource=resource),
                    action("state_apply", "direct_hit", "enemy", "E 直接命中", state=state("frost_line"), state_operation="create_after_direct_hit"),
                    action("state_apply", "direct_hit", "enemy", "E 直接命中", state=state("passive_mark"), state_operation="create_after_direct_hit"),
                    action("state_apply", "direct_hit", "enemy", "E 直接命中", state=state("support_mark"), state_operation="create_after_direct_hit"),
                ],
                activation_cost_mode="COOLDOWN",
                numeric_fields=["cooldown_seconds"],
            ),
            "q": skill(
                "霜华终段",
                "激活时消耗霜势，命中时消费霜线。",
                "direct_action",
                "payoff",
                [
                    action("resource_spend", "activation", "self", "Q 激活", resource=resource),
                    action("state_consume", "direct_hit", "enemy", "Q 直接命中", state=state("frost_line"), state_operation="consume_on_direct_hit"),
                ],
                activation_cost_mode="RESOURCE",
                numeric_fields=["cooldown_seconds"],
            ),
            "support": skill(
                "协同清理",
                "目标失效时清理支援标记。",
                "support_switch",
                "utility",
                [action(
                    "state_clear", "target_invalidated", "enemy", "目标失效",
                    state=state("support_mark"), state_operation="clear",
                )],
            ),
            "r": {"status": "NO_SKILL"},
        },
        "states": [
            {"state": state(state_id), "name": name, "purpose": purpose, "lifecycle": "persistent"}
            for state_id, name, purpose in (
                ("frost_line", "霜线", "E 建立并由 Q 消费。"),
                ("passive_mark", "余痕", "目标失效时清理。"),
                ("support_mark", "协同印记", "目标失效时清理。"),
            )
        ],
        "mechanism_notes": [],
    }
    typed_intent = CombatSkillKitMechanicIntentIRV1.model_validate(intent_payload)
    mechanics = compile_skillkit_mechanic_intent(typed_intent, concept)
    numeric = _numeric(concept, mechanics)
    numeric_values = dict(numeric.values)
    for target in build_numeric_targets(concept, mechanics):
        if target.key.startswith("resource_frost_momentum_cap"):
            numeric_values[target.key] = Decimal("100")
        elif target.key.startswith("resource_basic_attack_"):
            numeric_values[target.key] = Decimal("10")
        elif target.key.startswith("resource_e_"):
            numeric_values[target.key] = Decimal("30")
        elif target.key.startswith("resource_q_"):
            numeric_values[target.key] = Decimal("40")
    numeric = numeric.model_copy(update={"values": numeric_values})
    return adapter, concept, typed_intent, mechanics, numeric


def _normal_typed_app(tmp_path: Path):
    adapter, concept, typed_intent, mechanics, numeric = _normal_typed_inputs(tmp_path)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(typed_intent.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider, adapter=adapter)
    client = TestClient(
        create_app(database_path=service.database_path, combat_designer_service=service),
        client=("127.0.0.1", 8000),
    )
    return client, provider, service, concept, typed_intent, mechanics, numeric


def _accepted_skill_and_completion_responses(concept, typed_intent, mechanics):
    """Prepare Fake Provider replies for one reviewed skill and numeric completion."""

    from test_combat_numeric_generation_browser import (
        _complete_numeric_proposal,
        _numeric_proposal_with_basis,
    )

    skill = typed_intent.skills["basic_attack"].model_dump(mode="json")
    skill["name"] = "凝霜击·回响"
    skill["description"] = "直接命中后积累霜势，为后续 E 与 Q 衔接。"
    skill_proposal = {
        "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
        "slot": "basic_attack",
        "skill": skill,
        "state_definitions": [],
    }
    constellations = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {
                "id": f"C{index}",
                "name": f"霜势命座{index}",
                "effect": (
                    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
                    if index == 3
                    else f"合成命座 {index}：强化霜势循环。"
                ),
                **(
                    {
                        "progression_modifiers": {
                            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                            "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R),
                        }
                    }
                    if index == 3
                    else {}
                ),
            }
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    numeric_proposal = _complete_numeric_proposal(
        mechanics.model_dump(mode="json"),
        concept,
    )
    for item in numeric_proposal["values"]:
        target_id = item["target_id"]
        if target_id.startswith("resource_frost_momentum_cap"):
            item["value"] = "100"
        elif target_id.startswith("resource_basic_attack_"):
            item["value"] = "10"
        elif target_id.startswith("resource_e_"):
            item["value"] = "30"
        elif target_id.startswith("resource_q_"):
            item["value"] = "40"
    return [
        (json.dumps(skill_proposal, ensure_ascii=False), "stop"),
        (json.dumps(constellations, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_proposal), ensure_ascii=False), "stop"),
    ]


def test_fake_provider_creates_authoring_draft_from_typed_intent_without_seeded_program(tmp_path):
    """The normal Stage A/B product run persists Typed actions, not a prebuilt Program."""

    client, provider, service, _concept, typed_intent, _mechanics, _numeric_ir = _normal_typed_app(tmp_path)
    with client:
        accepted = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert accepted.status_code == 202, accepted.text
        run = _poll(client, accepted.json()["run_id"])

        assert run["status"] == "SUCCEEDED", json.dumps(run.get("error"), ensure_ascii=False)
        assert len(provider.requests) == 2
        assert typed_intent.mechanic_program is None
        assert run["stage_status"]["core_concept"] == "SUCCEEDED"
        assert run["stage_status"]["skill_mechanics"] == "SUCCEEDED"
        assert run["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert run["final_kit"] is None

        response = client.get(
            f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft"
        )
        assert response.status_code == 200, response.text
        authoring_response = response.json()
        draft = authoring_response["draft"]
        assert draft["r_status"] == "NO_SKILL"
        assert draft["typed_mechanic_program"] is None
        assert draft["skills"]["basic_attack"]["typed_mechanic"] is None
        assert draft["skills"]["e"]["typed_mechanic"] is None
        preview = authoring_response["typed_mechanic_preview"]
        assert preview["source_revision"] == response.json()["revision"]
        assert preview["skills"]["basic_attack"]["actions"][0]["kind"] == "resource_gain"
        assert [action["kind"] for action in preview["skills"]["e"]["actions"]] == [
            "resource_gain", "state_apply", "state_apply", "state_apply"
        ]
        assert [action["kind"] for action in preview["skills"]["q"]["actions"]] == [
            "resource_spend", "state_consume"
        ]


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_PHASE6_FINAL_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend",
)
def test_growth_anchor_diagnostic_opens_exact_stage_c_field_and_revalidates_by_click(tmp_path, combat_browser_url):
    """A missing custom anchor can be found, edited, saved, and rechecked in the UI."""

    from playwright.sync_api import expect, sync_playwright

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    invalid_numeric = _numeric(concept, mechanics).model_dump(mode="json")
    q_damage_target = next(
        target_id for target_id in invalid_numeric["values"]
        if target_id.startswith("damage_q_")
    )
    invalid_numeric["growth_curve_overrides"] = [{
        "curve_id": "q_custom_curve",
        "target_ids": [q_damage_target],
        "anchors": [
            {"level": 6, "factor": "1.4"},
            {"level": 12, "factor": "2.0"},
        ],
    }]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    client = TestClient(
        create_app(database_path=service.database_path, combat_designer_service=service),
        client=("127.0.0.1", 8000),
    )

    with client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])
        assert failed["status"] == "FAILED"
        growth_error = failed["error"]["details"]["field_errors"][0]
        assert growth_error["field_path"] == "growth_curve_overrides[0].anchors", growth_error
        assert growth_error["rule_code"] in {"GROWTH_ANCHOR_LEVELS_INVALID", "COLLECTION_MINIMUM_NOT_MET"}
        assert failed["error"]["details"]["diagnostic_artifact_status"] == "AVAILABLE"
        provider_calls_before_manual_repair = len(provider.requests)
        route_errors: list[str] = []

        def route_api(route):
            request = route.request
            parsed = urlsplit(request.url)
            path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            if parsed.path == "/api/settings/llm":
                route.fulfill(json={
                    "schema_version": "web-llm-provider-settings/0.1",
                    "configuration_source": "user_settings",
                    "configuration_status": "ready",
                    "provider": "deepseek",
                    "model": "fake-phase6-provider",
                    "base_url": "https://api.deepseek.com",
                    "api_key_configured": True,
                    "api_key_masked": "••••••••",
                    "credential_source": "user_settings",
                    "providers": [],
                    "error_code": None,
                })
                return
            response = client.request(
                request.method,
                path,
                content=request.post_data_buffer,
                headers={"Content-Type": "application/json"},
            )
            if response.status_code >= 400:
                route_errors.append(f"{request.method} {path}: {response.status_code} {response.text[:240]}")
            route.fulfill(
                status=response.status_code,
                body=response.content,
                content_type=response.headers.get("content-type", "application/json"),
            )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})
            page.route("**/api/**", route_api)
            page.goto(combat_browser_url(f"/skills?character_id={CHARACTER_ID}"))
            page.locator("details.combat-workbench-history > summary").click()
            expect(page.get_by_test_id("combat-generation-run")).to_be_visible(timeout=30000)
            page.locator(".combat-run-technical > summary").click()
            page.get_by_role("button", name="检查并人工补充数值与命座", exact=True).click()

            workspace = page.get_by_label("Stage C 数值人工修复工作区")
            expect(workspace).to_be_visible()
            expect(workspace).to_contain_text("缺少等级 15 成长锚点")
            expect(workspace).to_contain_text("Q 技能伤害")
            missing_anchor = workspace.get_by_label("成长曲线 1 15级系数")
            expect(missing_anchor).to_be_focused(timeout=15000)
            missing_anchor.fill("2.5")
            workspace.get_by_role("button", name="保存加密数值修订", exact=True).click()
            expect(workspace.get_by_role("status")).to_contain_text("数值修复已保存为独立加密修订")
            workspace.get_by_role("button", name="离线重新校验", exact=True).click()
            rechecked = client.get(
                f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/stage-c-repair"
            ).json()
            assert rechecked["validation"]["status"] == "STRUCTURE_VALIDATED", json.dumps(
                rechecked["validation"], ensure_ascii=False
            )
            expect(workspace.get_by_role("status")).to_contain_text("Stage C 数值目标与六命座严格校验通过")
            workspace.get_by_role("checkbox", name="我已检查数值与命座差异，确认应用后仅运行确定性编译。", exact=True).check()
            with page.expect_response(
                lambda response: response.request.method == "POST"
                and response.url.endswith(f"/ai/generation-runs/{accepted['run_id']}/stage-c-repair/apply"),
                timeout=15000,
            ) as apply_response:
                workspace.get_by_role("button", name="确认应用并运行离线编译", exact=True).click()
            assert apply_response.value.status in {200, 202}, apply_response.value.text()
            expect(page.locator(".combat-feedback")).to_contain_text("数值修复已应用；现在只运行确定性结构检查，不会调用模型。")
            browser.close()

        completed = _poll(client, accepted["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")
        assert completed["stage_status"]["numeric_constellations"] == "SUCCEEDED"
        assert completed["stage_status"]["compile"] == "SUCCEEDED"
        assert len(provider.requests) == provider_calls_before_manual_repair
        assert route_errors == []


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_PHASE6_FINAL_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend",
)
def test_normal_typed_web_creation_verifies_and_writes_back_to_synthetic_canon(tmp_path, combat_browser_url):
    """Real UI clicks carry Stage A/B Typed actions through verification and Canon readback."""

    from playwright.sync_api import expect, sync_playwright

    client, provider, service, concept, typed_intent, mechanics, _numeric_ir = _normal_typed_app(tmp_path)
    authoring_url: str | None = None
    created_run_ids: list[str] = []
    requests: list[tuple[str, str]] = []
    simulation_responses: list[dict] = []
    world_root = Path(service.world._root)
    canon_path = world_root / "characters" / "characters.yaml"
    canon_before = canon_path.read_bytes()

    def route_api(route):
        request = route.request
        parsed = urlsplit(request.url)
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        requests.append((request.method, path))
        if parsed.path == "/api/settings/llm":
            route.fulfill(json={
                "schema_version": "web-llm-provider-settings/0.1",
                "configuration_source": "user_settings",
                "configuration_status": "ready",
                "provider": "deepseek",
                "model": "fake-phase6-provider",
                "base_url": "https://api.deepseek.com",
                "api_key_configured": True,
                "api_key_masked": "••••••••",
                "credential_source": "user_settings",
                "providers": [],
                "error_code": None,
            })
            return
        response = client.request(
            request.method,
            path,
            content=request.post_data_buffer,
            headers={"Content-Type": "application/json"},
        )
        if request.method == "POST" and parsed.path == "/api/combat-designer/ai/generation-runs":
            if response.status_code == 202:
                created_run_ids.append(response.json()["run_id"])
        if request.method == "POST" and parsed.path == "/api/combat-designer/simulate":
            if response.status_code == 200:
                simulation_responses.append(response.json())
        route.fulfill(
            status=response.status_code,
            body=response.content,
            content_type=response.headers.get("content-type", "application/json"),
        )

    with client, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.on("dialog", lambda dialog: dialog.accept())
        page.route("**/api/**", route_api)
        page.goto(combat_browser_url(f"/skills?character_id={CHARACTER_ID}"))
        expect(page.get_by_test_id("combat-selected-character")).to_have_attribute(
            "data-character-id", CHARACTER_ID, timeout=30000
        )

        page.get_by_label("角色战斗设计要求").fill(BRIEF)
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith("/api/combat-designer/ai/generation-runs"),
            timeout=15000,
        ):
            page.get_by_role("button", name="AI 生成技能", exact=True).click()
        editor = page.get_by_label("可编辑创作草稿")
        expect(editor).to_be_visible(timeout=30000)
        assert len(created_run_ids) == 1
        run_id = created_run_ids[0]
        run = _poll(client, run_id)
        assert run["status"] == "SUCCEEDED", json.dumps(run.get("error"), ensure_ascii=False)
        authoring_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        initial = client.get(authoring_url).json()
        assert initial["draft"] is not None
        assert initial["draft"]["typed_mechanic_program"] is None
        assert initial["draft"]["r_status"] == "NO_SKILL"
        assert initial["draft"]["skills"]["basic_attack"]["typed_mechanic"] is None
        assert initial["draft"]["skills"]["e"]["typed_mechanic"] is None
        preview = initial["typed_mechanic_preview"]
        assert preview["source_revision"] == initial["revision"]
        assert preview["runtime_verified"] is False
        assert len(provider.requests) == 2

        provider.responses.extend(_accepted_skill_and_completion_responses(concept, typed_intent, mechanics))

        # The normal Stage B Typed result appears in the editable UI without a second AI call.
        editor.locator('[data-product-step="skills"]').click()
        basic_typed = preview["skills"]["basic_attack"]
        basic_editor = editor.get_by_test_id("typed-mechanic-editor")
        expect(basic_editor).to_be_visible()
        expect(editor.locator('[data-diagnostic-path="skills.basic_attack.typed_mechanic.input_type"]')).to_have_value(basic_typed["input_type"])
        expect(editor.locator('[data-diagnostic-path="skills.basic_attack.typed_mechanic.role_in_loop"]')).to_have_value(basic_typed["role_in_loop"])
        expect(editor.locator('[data-diagnostic-path="skills.basic_attack.typed_mechanic.description"]')).to_have_value(basic_typed["description"])
        expect(editor.get_by_text("AI 已预填结构化候选。请核对原始技能说明与下方 Typed 字段；预填不代表创作定稿或 Runtime 已验证。", exact=True)).to_be_visible()
        assert client.get(authoring_url).json()["revision"] == initial["revision"]
        assert client.get(authoring_url).json()["draft"]["skills"]["basic_attack"]["typed_mechanic"] is None
        assert not editor.get_by_label("确认全部 AI 预填技能机制").is_checked()
        assert not editor.get_by_label("确认 AI 预填的全部状态来源").is_checked()
        editor.locator(".combat-authoring-skill-rail button").nth(2).click()
        e_typed = preview["skills"]["e"]
        expect(editor.locator('[data-diagnostic-path="skills.e.typed_mechanic.input_type"]')).to_have_value(e_typed["input_type"])
        expect(editor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[0].kind"]')).to_have_value(e_typed["actions"][0]["kind"])
        editor.locator(".combat-authoring-skill-rail button").nth(0).click()
        editor.get_by_label("确认全部 AI 预填技能机制").check()
        editor.get_by_label("确认 AI 预填的全部状态来源").check()
        with page.expect_response(
            lambda response: response.request.method == "PUT" and response.url.endswith("/authoring-draft"),
            timeout=15000,
        ) as initial_typed_save:
            editor.get_by_role("button", name="保存结构化规则并重新检查", exact=True).click()
        assert initial_typed_save.value.ok, initial_typed_save.value.text()
        accepted_stage_b = client.get(authoring_url).json()
        assert accepted_stage_b["typed_mechanic_sync"]["skills"]["basic_attack"] == "CURRENT"
        assert accepted_stage_b["typed_mechanic_sync"]["skills"]["e"] == "CURRENT"
        assert accepted_stage_b["typed_mechanic_sync"]["states"] == "CURRENT"
        assert len(provider.requests) == 2

        # Accept a real single-skill Typed proposal through the visible review controls.
        editor.locator('[data-product-step="skills"]').click()
        editor.get_by_role("button", name="AI 修改此技能", exact=True).click()
        skill_review = editor.get_by_label("局部 AI 提案", exact=True)
        expect(skill_review).to_contain_text("凝霜击·回响", timeout=15000)
        skill_review.get_by_role("button", name="接受局部提案", exact=True).click()
        expect(editor.get_by_label("普通攻击创作名称")).to_have_value("凝霜击·回响", timeout=15000)
        accepted_skill = client.get(authoring_url).json()
        assert accepted_skill["draft"]["skills"]["basic_attack"]["typed_mechanic"]["actions"][0]["kind"] == "resource_gain"
        assert len(provider.requests) == 3

        # Generate and accept all six constellations using the existing review panel.
        editor.locator('[data-product-step="constellations"]').click()
        editor.get_by_role("button", name="AI 重新设计六命座", exact=True).click()
        constellation_review = editor.get_by_label("数值与命座提案", exact=True)
        expect(constellation_review.locator("[data-constellation-id]")).to_have_count(6, timeout=15000)
        constellation_review.get_by_role("button", name="接受并保存六命座", exact=True).click()
        complete_constellations = client.get(authoring_url).json()
        assert len(complete_constellations["draft"]["numeric"]["constellations"]) == 6

        # The generated numeric proposal includes all currently bound Typed targets.
        editor.locator('[data-product-step="numbers"]').click()
        editor.get_by_role("button", name="AI 生成完整数值方案", exact=True).click()
        numeric_review = editor.get_by_label("数值方案审核")
        expect(numeric_review).to_be_visible(timeout=20000)
        expect(numeric_review.locator("[data-numeric-id]")).not_to_have_count(0)
        numeric_review.get_by_role("button", name="接受并保存数值", exact=True).click()
        accepted_numeric = client.get(authoring_url).json()
        numeric_values = accepted_numeric["draft"]["numeric"]["values"]
        assert numeric_values
        assert len(provider.requests) == 5

        # Refresh and re-open the saved work before finalizing it.
        saved_revision = accepted_numeric["revision"]
        page.reload()
        expect(editor).to_be_visible(timeout=30000)
        restored = client.get(authoring_url).json()
        assert restored["revision"] == saved_revision
        assert restored["draft"]["numeric"]["values"] == numeric_values
        assert restored["draft"]["skills"]["basic_attack"]["name"] == "凝霜击·回响"

        editor.locator('[data-product-step="review"]').click()
        final_review = editor.get_by_label("完整角色设计审核")
        expect(final_review).to_be_visible()
        final_state = client.get(authoring_url).json()
        finalize_button = final_review.get_by_role("button", name="确认创作定稿", exact=True)
        runtime_gaps = final_state["runtime_gaps"]
        assert [gap["rule_code"] for gap in runtime_gaps] == ["GENERIC_MECHANIC_PROGRAM_MISSING"]
        assert finalize_button.is_disabled()
        assert final_review.get_by_text(
            "当前设计尚未编译为 Generic Mechanic Program；创作可定稿，但还没有可供 Runtime 验证的规则程序。",
            exact=True,
        ).is_visible()
        final_review.get_by_label(
            "我接受以上 Runtime 缺口作为后续实现待办；这不代表这些机制已编译或验证通过"
        ).check()
        if finalize_button.is_disabled():
            raise AssertionError(json.dumps({
                "validation": final_state["validation"],
                "completion_plan": final_state["completion_plan"],
                "missing_slots": final_state["missing_slots"],
                "runtime_gaps": final_state["runtime_gaps"],
                "review_text": final_review.inner_text(),
            }, ensure_ascii=False))
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith(f"/authoring-drafts/{restored['draft_id']}/finalize"),
            timeout=15000,
        ) as finalize_response:
            finalize_button.click()
        assert finalize_response.value.ok, finalize_response.value.text()
        assert canon_path.read_bytes() == canon_before

        finalized = client.get(authoring_url).json()
        assert finalized["creative_finalized"] is True
        final_review.locator("details.combat-runtime-advanced-actions > summary").click()
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith(f"/authoring-drafts/{restored['draft_id']}/compile"),
            timeout=15000,
        ) as compile_response:
            final_review.get_by_role("button", name="编译为 Runtime 候选", exact=True).click()
        assert compile_response.value.ok, compile_response.value.text()
        assert canon_path.read_bytes() == canon_before

        runtime_reference = client.get(authoring_url).json()["runtime_candidate"]
        runtime_draft_id = runtime_reference["draft_id"]
        runtime_url = f"/api/combat-designer/drafts/{runtime_draft_id}"
        runtime_record = client.get(runtime_url).json()
        runtime_kit = runtime_record["kit"]
        program = runtime_kit["mechanic_program"]
        generated_rules = [
            rule for rule in program["rules"]
            if rule["rule_id"].startswith("typed_rule_")
        ]
        assert len(generated_rules) == 9
        assert all(
            operation["operation_id"].startswith("typed_action_op_")
            for rule in generated_rules
            for operation in rule["operations"]
        )
        bindings_by_feature: dict[str, list[dict]] = {}
        for binding in program["feature_bindings"]:
            bindings_by_feature.setdefault(binding["feature_id"], []).append(binding)
        assert len(bindings_by_feature["resource_tracking"]) == 3
        assert len(bindings_by_feature["state_lifecycle"]) == 6
        assert runtime_kit["validation_metadata"]["mechanism_execution"]["capability_gaps"] == []
        assert canon_path.read_bytes() == canon_before

        final_review.get_by_role("button", name="打开 Runtime 验证").click()
        page.get_by_role("tab", name="配队推演", exact=True).click()
        events = [
            {"at_ms": 0, "kind": "use_skill", "actor_id": CHARACTER_ID, "skill_id": "basic_attack", "source_action_id": "basic_gain", "target_id": "enemy_1"},
            {"at_ms": 300, "kind": "direct_hit", "source_action_id": "basic_gain", "target_id": "enemy_1", "legal": True, "cause_damage_id": "basic_hit"},
            {"at_ms": 500, "kind": "use_skill", "actor_id": CHARACTER_ID, "skill_id": "e", "source_action_id": "e_setup", "target_id": "enemy_1"},
            {"at_ms": 850, "kind": "direct_hit", "source_action_id": "e_setup", "target_id": "enemy_1", "legal": True, "cause_damage_id": "e_hit"},
            {"at_ms": 1000, "kind": "use_skill", "actor_id": CHARACTER_ID, "skill_id": "q", "source_action_id": "q_payoff", "target_id": "enemy_1"},
            {"at_ms": 1350, "kind": "direct_hit", "source_action_id": "q_payoff", "target_id": "enemy_1", "legal": True, "cause_damage_id": "q_hit"},
            {"at_ms": 1600, "kind": "target_invalidated", "actor_id": CHARACTER_ID, "target_id": "enemy_1"},
        ]
        resource_id = program["resources"][0]["resource_id"]
        expected = [
            {
                "expectation_id": f"rule_{rule['rule_id']}",
                "feature_id": next(
                    binding["feature_id"] for binding in program["feature_bindings"]
                    if binding["rule_id"] == rule["rule_id"]
                ),
                "kind": "rule_applied",
                "reference_id": rule["rule_id"],
                "expected_value": 1,
            }
            for rule in generated_rules
        ]
        for rule in generated_rules:
            for operation in rule["operations"]:
                effect = operation.get("effect")
                if effect and effect.get("effect_type") in {"state_apply", "state_consume"}:
                    expected.append({
                        "expectation_id": f"effect_{effect['effect_id']}",
                        "feature_id": "state_lifecycle",
                        "kind": "effect_count",
                        "reference_id": effect["effect_id"],
                        "expected_value": 1,
                    })
        expected.append({
            "expectation_id": "resource_returns_to_zero",
            "feature_id": "resource_tracking",
            "kind": "resource_equals",
            "reference_id": resource_id,
            "expected_value": 0,
        })
        for state_id in ("frost_line", "passive_mark", "support_mark"):
            expected.append({
                "expectation_id": f"state_cleared_{state_id}",
                "feature_id": "state_lifecycle",
                "kind": "state_exists",
                "reference_id": state_id,
                "expected_value": False,
            })
        page.get_by_label("离散事件序列", exact=False).fill(json.dumps(events, ensure_ascii=False))
        page.get_by_label("实验推演规则").fill(json.dumps({
            "resource_values": {CHARACTER_ID: {}},
            "expected_behaviors": expected,
        }, ensure_ascii=False))
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith("/api/combat-designer/simulate"),
            timeout=20000,
        ) as simulation_response:
            page.get_by_role("button", name="运行确定性推演", exact=True).click()
        simulation = simulation_response.value.json()
        trace = simulation["generic_mechanic"]["traces_by_actor"][CHARACTER_ID]
        assert trace["resources_by_actor"][CHARACTER_ID][resource_id] == 0
        assert "frost_line" not in trace["states_by_actor"].get("enemy_1", {})
        assert "passive_mark" not in trace["states_by_actor"].get("enemy_1", {})
        assert "support_mark" not in trace["states_by_actor"].get("enemy_1", {})
        assert trace["execution_evidence"]["resource_changes"] == 3
        assert trace["execution_evidence"]["rejected_operations"] == 0
        assert len(simulation["mechanism_evidence_by_actor"][CHARACTER_ID]["scenario"]["expected_behaviors"]) > 0
        expect(page.get_by_test_id("generic-mechanic-trace")).to_be_visible()

        page.get_by_role("tab", name="设计评估", exact=True).click()
        page.get_by_role("button", name="运行设计检查", exact=True).click()
        mechanism = page.get_by_test_id("mechanism-verification")
        expect(mechanism).to_contain_text("MECHANISM_VERIFIED", timeout=15000)
        checked = client.post("/api/combat-designer/evaluate", json={"kit": runtime_kit})
        assert checked.status_code == 200, checked.text

        save = page.get_by_role("button", name="保存未保存修改", exact=True)
        expect(save).to_be_enabled()
        save.click()
        expect(page.locator(".combat-save-state")).to_contain_text("草稿已保存", timeout=15000)
        page.get_by_role("button", name="运行设计检查", exact=True).click()
        expect(mechanism).to_contain_text("MECHANISM_VERIFIED", timeout=15000)
        page.get_by_role("button", name="保存本次审核记录", exact=True).click()
        expect(page.locator(".combat-save-state")).to_contain_text("审核记录已保存", timeout=15000)

        persisted_candidate = client.get(runtime_url).json()
        persisted_verification = persisted_candidate["kit"]["validation_metadata"]["mechanism_verification"]
        assert persisted_verification["verified"] is True
        assert persisted_verification["status"] == "MECHANISM_VERIFIED"
        assert canon_path.read_bytes() == canon_before

        preview = page.get_by_role("button", name="预览正式写回差异", exact=True)
        expect(preview).to_be_enabled()
        preview.click()
        page.get_by_role("checkbox", name="我已检查差异，确认写入正式角色战斗资料").check()
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith(f"/drafts/{runtime_draft_id}/writeback"),
            timeout=15000,
        ) as writeback_response:
            page.get_by_role("button", name="确认写入世界观", exact=True).click()
        assert writeback_response.value.ok, writeback_response.value.text()
        expect(page.get_by_text("已写回正式角色战斗资料，并重新读取确认。", exact=True)).to_be_visible(timeout=15000)
        assert canon_path.read_bytes() != canon_before

        reread = client.get(f"/api/combat-designer/characters/{CHARACTER_ID}").json()
        assert reread["kit"]["mechanic_program"]["rules"] == program["rules"]
        assert reread["kit"]["mechanic_program"]["feature_bindings"] == program["feature_bindings"]
        published = client.get(authoring_url).json()
        assert published["runtime_status"] == "VERIFIED"
        assert published["canon_publication_status"] == "RUNTIME_KIT_WRITTEN"
        assert sum(
            method == "POST" and path.endswith(f"/drafts/{runtime_draft_id}/writeback")
            for method, path in requests
        ) == 1
        assert len(provider.requests) == 5
        browser.close()

