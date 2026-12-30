from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

from agents import (
    AgentPrompt,
    ConversationMessage,
    LiveLLMAdapter,
    ModelInvocationAudit,
    ModelTurn,
    ModelUsage,
    NpcCharacterView,
    NpcRuntimeView,
    ProviderCompletion,
)
from agents.provider_profiles import ProviderRoute, resolve_provider_profile
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_CREATIVE_KIT_V1,
    COMBAT_AUTHORING_CREATIVE_NUMERIC_V1,
)
from web.app import create_app
from web.services.combat_designer import (
    _combat_designer_character_view,
    _combat_designer_runtime_view,
)
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.llm_provider_settings import ResolvedLiveProviderConfiguration


def _fake_creative_kit_payload() -> dict[str, Any]:
    return {
        "schema_version": COMBAT_AUTHORING_CREATIVE_KIT_V1,
        "extra_harmless_note": "ignored by tolerant creative schema",
        "combat_identity": {
            "element": "折光",
            "combat_profession": "强袭",
            "team_role": "前台站场主C",
            "rarity_tier": "S",
        },
        "core_mechanic": {
            "name": "溢价押注·止盈引爆",
            "rule": "通过普攻与战技叠加筹码倍率，主动释放 Q 止盈结算爆发伤害。",
            "trigger": "命中敌人积攒溢价层数，主动按键进入止盈窗口。",
            "payoff": "高倍率瞬时集中爆发，契合 20 秒标准循环。",
            "limitation": "过度加注未及时止盈会触发短暂回撤硬直。",
        },
        "core_loop": "E 开局定注 -> 普攻叠满 5 层溢价 -> Q 止盈引爆 -> Support 切入续节奏。",
        "resources": [
            {
                "resource_id": "premium_chips",
                "name": "溢价筹码",
                "purpose": "叠加押注倍率并供 Q 止盈消耗结算。",
                "capacity_hint": "5 层",
            }
        ],
        "design_tradeoffs": [
            "高爆发依赖主动把握止盈时机，不提供自动减伤或霸体。",
        ],
        "r_status": "NO_SKILL",
        "skills": {
            "basic_attack": {
                "name": "金棱四连",
                "description": "操纵悬浮金箔棱镜进行四段中近距离连击，第四段附加一层溢价筹码。",
                "trigger": "点击普攻键。",
                "actions": [
                    "1-3 段棱镜穿刺造成折光伤害。",
                    "第 4 段棱镜收束命中获得 1 层溢价筹码。",
                ],
                "numeric_hints": ["四段总倍率", "单次普攻回筹码"],
            },
            "passive": {
                "name": "风险溢价法则",
                "description": "持有溢价筹码时提升自身折光伤害；满层超时未止盈触发 0.3 秒可闪避取消的后撤硬直。",
                "trigger": "战斗中常驻生效。",
                "actions": [
                    "每层溢价筹码提供 6% 折光伤害加成，最高 5 层。",
                    "满层持续 6 秒未止盈时清空 2 层并触发短暂回撤硬直。",
                ],
            },
            "e": {
                "name": "盘口加注",
                "description": "展开折光棱匣掷出折射棱镜，对前方目标造成折光伤害并立即获得 2 层溢价筹码。",
                "trigger": "按下 E 技能键。",
                "actions": [
                    "棱镜齐射造成范围折光伤害。",
                    "命中获得 2 层溢价筹码并标记目标 8 秒。",
                ],
            },
            "q": {
                "name": "头奖清算",
                "description": "消耗全部溢价筹码引爆棱镜穹顶，依据消耗层数结算高额折光爆发伤害。",
                "trigger": "按下 Q 终结技键（冷却 18 秒）。",
                "actions": [
                    "消耗当前全部溢价筹码。",
                    "按基础段 + 每层附加倍率结算头奖爆发伤害。",
                ],
            },
            "support": {
                "name": "金匣入席",
                "description": "显式支援切入时由伴生白金造物突进扫击，造成折光伤害并获得 2 层溢价筹码。",
                "trigger": "支援条就绪且显式支援切入时触发。",
                "actions": [
                    "入场棱镜扫击造成折光伤害。",
                    "立即获得 2 层溢价筹码并接管前台循环。",
                ],
            },
        },
        "states": ["溢价标记（持续 8 秒，供 Q 止盈增幅）"],
        "constellations": [
            {"id": "C1", "name": "首轮建仓", "effect": "入场立即获得 3 层溢价筹码，首次 E 冷却缩短 2 秒。"},
            {"id": "C2", "name": "杠杆红利", "effect": "Q 止盈结算时无视目标 15% 防御，且返还 2 层溢价筹码。"},
            {"id": "C3", "name": "精准报价", "effect": "旧文本会被自动替换为固定 C3 规则"},
            {"id": "C4", "name": "稳健对冲", "effect": "溢价筹码叠满期间自身暴击率提升 8%。"},
            {"id": "C5", "name": "顺势加仓", "effect": "E 技能命中标记目标时额外造成 180% 攻击力折光伤害。"},
            {"id": "C6", "name": "终局清盘", "effect": "Q 满 5 层止盈后 4 秒内追加一次免费金棱终结斩，造成 2200% 攻击力折光伤害（每 20 秒最多 1 次）。"},
        ],
        "rotations": [
            "Support 切入(2层) -> E(4层) -> 普攻四段(满5层) -> Q 止盈引爆 -> E -> 切辅循环（20秒轴）",
        ],
    }


def _fake_creative_numeric_payload() -> dict[str, Any]:
    return {
        "schema_version": COMBAT_AUTHORING_CREATIVE_NUMERIC_V1,
        "extra_meta_key": "ignored cleanly",
        "values": [
            {
                "authoring_id": "ba_combo_total",
                "skill_slot": "basic_attack",
                "label": "普攻四段总倍率",
                "value": 500,
                "unit": "%ATK",
                "growth_scaled": True,
                "level_12": 949,
                "level_15": 1130.5,
                "rationale": "S 级强袭 20s 轴常规普攻预算",
            },
            {
                "authoring_id": "e_hit_damage",
                "skill_slot": "e",
                "label": "E 盘口加注伤害",
                "value": 580,
                "unit": "%ATK",
                "growth_scaled": True,
                "level_12": 1101,
                "rationale": "10s CD 强袭战技标准倍率",
            },
            {
                "authoring_id": "e_cooldown",
                "skill_slot": "e",
                "label": "E 技能冷却时间",
                "value": 10,
                "unit": "seconds",
                "growth_scaled": False,
                "rationale": "每 20s 轴释放 2 次",
            },
            {
                "authoring_id": "q_burst_damage",
                "skill_slot": "q",
                "label": "Q 头奖清算满层爆发",
                "value": 1685,
                "unit": "%ATK",
                "growth_scaled": True,
                "level_12": 3200,
                "rationale": "V1.1 现代核心爆发池 S0 1,800-4,300%",
            },
            {
                "authoring_id": "q_cooldown",
                "skill_slot": "q",
                "label": "Q 终结技冷却时间",
                "value": 18,
                "unit": "seconds",
                "growth_scaled": False,
                "rationale": "符合 V1.1 12-20s 标准循环",
            },
            {
                "authoring_id": "support_entry_damage",
                "skill_slot": "support",
                "label": "Support 金匣入席伤害",
                "value": 340,
                "unit": "%ATK",
                "growth_scaled": True,
                "level_12": 645.4,
                "rationale": "S0 支援切入标准档",
            },
        ],
        "rotations": [
            "0s Support(2层) -> 2s E(4层) -> 4s BA四段(5层) -> 8s Q(满层引爆) -> 12s E -> 14s BA四段 -> 18s 切辅",
        ],
        "design_notes": [
            "S0 20s 轴直伤约 510 MV/s，落在 V1.1 强袭主 C 450-575 MV/s 预算内。",
            "Q 核心爆发占比约 44%，符合现代核心爆发池 35-55% 区间。",
        ],
    }


class _SequencedAuthoringDirectModel:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    def generate(self, prompt: Any) -> ModelTurn:
        self.calls.append(str(prompt.response_format))
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return ModelTurn(
            text="",
            structured_output=item,
            invocation=ModelInvocationAudit(
                provider="opencode_go",
                model="glm-5.3-flash",
                session_id=prompt.session_id,
                turn_number=prompt.turn_number,
                outcome="succeeded",
                retry_count=0,
                latency_ms=42.0,
                usage=ModelUsage(input_tokens=1200, output_tokens=900, total_tokens=2100),
                finish_reason="stop",
            ),
        )


def _setup_authoring_direct_app(tmp_path: Path, model: _SequencedAuthoringDirectModel):
    canon_dir = tmp_path / "canon-data"
    char_dir = canon_dir / "characters"
    char_dir.mkdir(parents=True)
    registry = {
        "characters": [
            {
                "id": "char_direct_001",
                "name": "试作角色",
                "display_name": "试作角色",
                "legal_age_status": "adult",
                "gender": "female",
                "faction_id": "faction_009",
                "gameplay": {"playable": True, "rarity": "S"},
                "weapon_design": {
                    "name": "折光棱匣",
                    "form": "巴洛克黑金珠宝匣与伴生白金造物",
                    "design_status": "CONFIRMED",
                },
                "combat": {
                    "combat_identity": {
                        "element": "unresolved",
                        "combat_profession": "unresolved",
                        "team_role": "unresolved",
                    }
                },
            }
        ]
    }
    (char_dir / "characters.yaml").write_text(
        yaml.safe_dump(registry, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    adapter = LocalCombatWorldAdapter(root=canon_dir, use_default_design_catalog=True)
    db_path = tmp_path / "studio.sqlite3"
    app = create_app(database_path=db_path, combat_world_adapter=adapter)
    service = app.state.combat_designer
    service.generation_mode = "live"
    service._provider_configuration = lambda: ResolvedLiveProviderConfiguration(  # type: ignore[method-assign]
        route=ProviderRoute(
            operation="skill_generation",
            provider_id="opencode_go",
            profile=resolve_provider_profile("opencode_go", "glm-5.3-flash"),
            model_id="glm-5.3-flash",
        ),
        api_key="test-key",
        source="studio_settings",
        generation_mode="balanced",
    )
    service._build_model = lambda _provider: model  # type: ignore[method-assign]
    return TestClient(app), adapter, service


def _poll_run_until_done(client: TestClient, run_id: str, timeout_seconds: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        res = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}")
        assert res.status_code == 200
        body = res.json()
        if body["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return body
        time.sleep(0.05)
    raise AssertionError(f"Run {run_id} did not finish in time")


def test_authoring_direct_end_to_end_draft_finalize_canon_publish_and_compile_gate(tmp_path: Path):
    model = _SequencedAuthoringDirectModel([
        _fake_creative_kit_payload(),
        _fake_creative_numeric_payload(),
    ])
    client, adapter, _service = _setup_authoring_direct_app(tmp_path, model)

    start_res = client.post(
        "/api/combat-designer/ai/generation-runs",
        json={
            "character_id": "char_direct_001",
            "brief": "从零设计试作角色的完整战斗技能组、六命座与 V1.1 数值表。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "generation_mode": "authoring_direct",
        },
    )
    assert start_res.status_code == 202, start_res.text
    run_id = start_res.json()["run_id"]
    done = _poll_run_until_done(client, run_id)

    assert done["status"] == "SUCCEEDED", done
    assert done["generation_mode"] == "authoring_direct"
    assert done["max_provider_calls"] == 4
    assert model.calls == [COMBAT_AUTHORING_CREATIVE_KIT_V1, COMBAT_AUTHORING_CREATIVE_NUMERIC_V1]
    proposal = done["authoring_direct_proposal"]
    assert proposal["design_status"] == "PENDING_REVIEW"
    assert len(proposal["expanded_values"]) == 6
    q_entry = next(item for item in proposal["expanded_values"] if item["authoring_id"] == "q_burst_damage")
    assert len(q_entry["level_values"]) == 15
    assert float(q_entry["level_12"]) == 3200.0 or abs(float(q_entry["level_12"]) - 3200.0) <= 2.0

    # Accept into a new editable Authoring Draft (CREATIVE_ONLY track)
    accept_res = client.post(
        f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-direct-review",
        json={
            "action": "accept",
            "expected_run_revision": done["revision"],
            "save_as_new": True,
        },
    )
    assert accept_res.status_code == 200, accept_res.text
    accepted_body = accept_res.json()
    assert accepted_body["generation_run"]["authoring_direct_proposal"]["design_status"] == "ACCEPTED"
    draft_resp = accepted_body["authoring_draft"]
    assert draft_resp["authoring_track"] == "CREATIVE_ONLY"
    assert draft_resp["validation"]["status"] == "PASSED", draft_resp["validation"]
    assert draft_resp["mechanic_recovery_sources"] == []
    assert len(draft_resp["draft"]["numeric"]["values"]) == 6
    c3 = next(c for c in draft_resp["draft"]["numeric"]["constellations"] if c["id"] == "C3")
    assert "+3" in c3["effect"] or "3 级" in c3["effect"] or "3级" in c3["effect"]

    # Creative finalization succeeds with explicit Runtime-gap ack (no Typed DSL required!)
    draft_id = draft_resp["draft_id"]
    fin_res = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_id}/finalize",
        json={
            "expected_revision": draft_resp["revision"],
            "accept_runtime_gaps": True,
        },
    )
    assert fin_res.status_code == 200, fin_res.text
    fin_body = fin_res.json()
    assert fin_body["creative_finalized"] is True

    # Runtime compilation MUST still fail closed for CREATIVE_ONLY drafts!
    compile_res = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_id}/compile",
        json={"expected_revision": fin_body["revision"]},
    )
    assert compile_res.status_code == 422
    assert compile_res.json()["error"]["code"] == "COMBAT_AUTHORING_CREATIVE_ONLY_NOT_COMPILABLE"

    # Publishing human-finalized creative_design to Canon characters.yaml succeeds cleanly!
    pub_res = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_id}/publish-creative-design",
        json={
            "expected_revision": fin_body["revision"],
            "confirmation": "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
        },
    )
    assert pub_res.status_code == 200, pub_res.text
    assert pub_res.json()["canon_publication_status"] == "CREATIVE_DESIGN_WRITTEN"
    reloaded = adapter.get_character("char_direct_001")
    assert reloaded.creative_design is not None
    assert reloaded.creative_design["status"] == "CREATIVE_FINALIZED"
    assert reloaded.creative_design["runtime_status"] == "NOT_VERIFIED"
    assert reloaded.creative_design["skills"]["q"]["name"] == "头奖清算"
    assert len(reloaded.creative_design["constellations"]) == 6


def test_authoring_direct_resume_skips_completed_kit_and_reject_leaves_drafts_empty(tmp_path: Path):
    model = _SequencedAuthoringDirectModel([
        _fake_creative_kit_payload(),
        RuntimeError("transient numeric error"),
        _fake_creative_numeric_payload(),
    ])
    client, _adapter, _service = _setup_authoring_direct_app(tmp_path, model)

    start_res = client.post(
        "/api/combat-designer/ai/generation-runs",
        json={
            "character_id": "char_direct_001",
            "brief": "测试中断续跑与拒绝流程。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "generation_mode": "authoring_direct",
        },
    )
    assert start_res.status_code == 202
    run_id = start_res.json()["run_id"]
    failed = _poll_run_until_done(client, run_id)
    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["resume_available"] is True

    # Resume should jump straight to numeric_constellations without repeating Step 1!
    calls_before_resume = len(model.calls)
    resume_res = client.post(
        f"/api/combat-designer/ai/generation-runs/{run_id}/resume",
        json={"expected_revision": failed["revision"]},
    )
    assert resume_res.status_code == 202, resume_res.text
    resumed = _poll_run_until_done(client, run_id)
    assert resumed["status"] == "SUCCEEDED", resumed
    assert model.calls[calls_before_resume:] == [COMBAT_AUTHORING_CREATIVE_NUMERIC_V1]

    # Reject preserves run and creates zero drafts
    rej_res = client.post(
        f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-direct-review",
        json={"action": "reject", "expected_run_revision": resumed["revision"]},
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["generation_run"]["authoring_direct_proposal"]["design_status"] == "REJECTED"
    assert rej_res.json()["authoring_draft"] is None
    drafts = client.get("/api/combat-designer/authoring-drafts?character_id=char_direct_001").json()["drafts"]
    assert drafts == []


class _FakeProviderClient:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def complete(self, **kwargs: Any) -> ProviderCompletion:
        self.requests.append(dict(kwargs))
        text = self._responses.pop(0)
        return ProviderCompletion(
            text=text,
            finish_reason="stop",
            usage=ModelUsage(input_tokens=500, output_tokens=900, total_tokens=1400),
            request_id="req_test_live",
        )


def test_live_llm_adapter_supports_authoring_direct_contracts_in_json_object_mode():
    """Regression: authoring_direct contracts must be registered in live_llm.py
    so JSON_OBJECT providers (e.g. glm-5.3-flash) inject schema guidance and parse
    the root object instead of falling into grounded-response segments parsing."""

    profile = resolve_provider_profile("opencode_go", "glm-5.3-flash")
    kit_payload = _fake_creative_kit_payload()
    numeric_payload = _fake_creative_numeric_payload()
    client = _FakeProviderClient([
        json.dumps(kit_payload, ensure_ascii=False),
        "```json\n" + json.dumps(numeric_payload, ensure_ascii=False) + "\n```",
    ])
    adapter = LiveLLMAdapter(
        client,
        provider="opencode_go",
        model="glm-5.3-flash",
        profile=profile,
    )
    char_view = _combat_designer_character_view("char_direct_001", "试作角色")
    runtime_view = _combat_designer_runtime_view()

    for contract_name, expected_key in (
        (COMBAT_AUTHORING_CREATIVE_KIT_V1, "core_mechanic"),
        (COMBAT_AUTHORING_CREATIVE_NUMERIC_V1, "values"),
    ):
        prompt = AgentPrompt(
            system_contract=f"Generate {contract_name}",
            character=char_view,
            runtime=runtime_view,
            messages=(ConversationMessage("user", "ignored when authoring_payload is set"),),
            available_tools=(),
            session_id="test-session",
            turn_number=1,
            response_format=contract_name,
            authoring_payload={"task": contract_name},
            max_output_tokens=8192,
        )
        turn = adapter.generate(prompt)
        assert isinstance(turn.structured_output, dict)
        assert expected_key in turn.structured_output
        assert turn.segments == ()

    assert len(client.requests) == 2
    for req in client.requests:
        system_text = req["messages"][0]["content"]
        assert "Do not use the grounded-response `segments` envelope." in system_text
        assert "Authoritative JSON Schema for the root response:" in system_text
        assert "GROUNDED_RESPONSE_PROTOCOL" not in system_text


def test_authoring_direct_accepts_large_kit_over_legacy_5000_char_cap_and_repairs_via_payload(
    tmp_path: Path,
):
    large_kit = _fake_creative_kit_payload()
    # Pad descriptions cleanly to exceed the legacy 5000-char Stage A cap (> 6500 chars serialized).
    long_note = "每次命中叠加一层溢价筹码，满层后可主动按下终结技进入高倍率止盈结算窗口并维持流畅的 20 秒切人循环。" * 8
    for slot in ("basic_attack", "passive", "e", "q", "support"):
        large_kit["skills"][slot]["description"] = large_kit["skills"][slot]["description"] + " " + long_note
        large_kit["skills"][slot]["actions"].append(long_note)
    assert len(json.dumps(large_kit, ensure_ascii=False, separators=(",", ":"))) > 6000

    # First call returns an invalid kit (missing skills) to trigger repair; second call returns large_kit.
    invalid_kit = {"schema_version": COMBAT_AUTHORING_CREATIVE_KIT_V1, "skills": {}}
    seen_payloads: list[dict[str, Any]] = []

    class _InspectingModel(_SequencedAuthoringDirectModel):
        def generate(self, prompt: Any) -> ModelTurn:
            if isinstance(prompt.authoring_payload, dict):
                seen_payloads.append(dict(prompt.authoring_payload))
            return super().generate(prompt)

    model = _InspectingModel([
        invalid_kit,
        large_kit,
        _fake_creative_numeric_payload(),
    ])
    client, _adapter, _service = _setup_authoring_direct_app(tmp_path, model)

    start_res = client.post(
        "/api/combat-designer/ai/generation-runs",
        json={
            "character_id": "char_direct_001",
            "brief": "验证超过 5000 字的完整策划直出及 repair_feedback 透传。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "generation_mode": "authoring_direct",
        },
    )
    assert start_res.status_code == 202
    done = _poll_run_until_done(client, start_res.json()["run_id"])
    assert done["status"] == "SUCCEEDED", done
    assert len(seen_payloads) == 3
    assert "repair_feedback" not in seen_payloads[0]
    assert "repair_feedback" in seen_payloads[1]
    assert seen_payloads[1]["repair_feedback"]["error_paths"]

