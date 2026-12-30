from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    FakeProvider,
    _concept_payload,
    _poll,
    _service,
)

from agents.response_contracts import COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1
from agents.live_llm import LiveLLMAdapter
from agents.provider_profiles import DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION
from character_intelligence.combat_design_first_aesthetic import COMBAT_DESIGN_FIRST_AESTHETIC_V1
from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringDraftSkill,
    CombatAuthoringDraftV1,
)
from character_intelligence.combat_skillkit_v2 import (
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services import combat_designer as combat_designer_module
from web.services import combat_design_first_scope as design_scope

REPLAY_PATH = Path(os.environ["V6_DESIGN_FIRST_RAW_REPLAY"]) if os.environ.get("V6_DESIGN_FIRST_RAW_REPLAY") else None


@pytest.fixture(autouse=True)
def isolate_design_first_reference_corpus(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    isolate_combat_world: None,
) -> None:
    """Exercise the production selector on valid test records, never project Corpus data."""

    fixture_root = Path(__file__).parent / "reference_corpus" / "fixtures"
    corpus_root = tmp_path / "design-first-reference-corpus"
    characters_root = corpus_root / "characters" / "test-game-alpha"
    shutil.copytree(fixture_root / "valid" / "complete_valid", characters_root / "complete")
    shutil.copytree(
        fixture_root / "valid" / "missing_optional_analysis",
        characters_root / "minimal",
    )
    catalog_root = corpus_root / "_catalog"
    catalog_root.mkdir(parents=True)
    shutil.copyfile(fixture_root / "test_games.yaml", catalog_root / "games.yaml")

    original_selector = combat_designer_module.load_reference_grounding
    original_repository = combat_designer_module.CharacterReferenceRepository

    def isolated_selector(query, *, corpus_root, limit):
        return original_selector(
            query,
            corpus_root=corpus_root,
            limit=limit,
            manifest_policy="unmanaged",
        )

    def isolated_repository(root):
        return original_repository(root, manifest_policy="unmanaged")

    monkeypatch.setattr(combat_designer_module, "DEFAULT_CORPUS_ROOT", corpus_root)
    monkeypatch.setattr(combat_designer_module, "load_reference_grounding", isolated_selector)
    monkeypatch.setattr(combat_designer_module, "CharacterReferenceRepository", isolated_repository)


def _request_payload(**extra: object) -> dict[str, object]:
    return {
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
        "generation_mode": "design_first",
        **extra,
    }


def _skills_markdown(title: str, notes: str = "") -> str:
    return (
        f"# {title}\n\n"
        "## 核心玩法\n利用位移选择投掷角度。\n"
        "## 被动\n命中后获得一次重新瞄准机会。\n"
        "## 普攻\n按下普攻，沿瞄准方向投掷。\n"
        "## E\n按下 E 后侧移并投掷。\n"
        "## Q\n按下 Q 后沿选定方向连续投掷。\n"
        "## Support\n合法支援切换后为队友打开侧击窗口。\n"
        "## 联动与操作\n侧移绕开前排，再瞄准后排。\n"
        f"{notes}\n"
    )


def test_mahiru_skills_only_rejects_mixed_growth(tmp_path) -> None:
    """A successful transport must not put mixed growth into human review."""
    markdown = _skills_markdown("真昼技能方案") + "## 成长设计（命座/突破）\nC1：突破后扩展攻击角度。\n"
    provider = FakeProvider([(markdown, "stop")])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=_request_payload(brief="真昼全新设计。只生成技能，不生成命座、突破和最终数值成长表。"),
        )
        assert response.status_code == 202, response.text
        completed = _poll(client, response.json()["run_id"])
    assert completed["status"] == "FAILED"
    assert completed["error"]["code"] == "COMBAT_SKILLKIT_DESIGN_FIRST_DELIVERABLE_INVALID"
    assert completed["skill_proposal"] is None
    assert len(provider.requests) == 1
    diagnostics = completed["error"]["details"]["deliverable_diagnostics"]
    assert any(item["line_number"] == len(markdown.splitlines()) for item in diagnostics)
    assert any(item["preview"] == "突破 / C1" for item in diagnostics)
    assert all("扩展攻击角度" not in str(item) for item in diagnostics)
    artifact_id = completed["error"]["details"]["diagnostic_artifact_id"]
    artifact = service.response_artifact_store.load(artifact_id, expected_run_id=completed["run_id"])
    assert artifact["raw_response"] == markdown
    assert artifact["structured_output"] is None


def test_design_first_explicit_scope_cannot_override_brief_exclusions(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        response = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(
            brief="真昼全新设计：只生成技能，不生成命座、突破和最终数值成长表。",
            deliverable_scope="FULL_CHARACTER_DESIGN",
        ))
    assert response.status_code == 422, response.text
    assert "交付范围与 Brief 明确排除的内容冲突" in response.text
    assert provider.requests == []


def test_design_first_precontract_run_records_scope_on_new_proposal(tmp_path, monkeypatch) -> None:
    # Simulate a queued run whose scope column predates the new marker.
    monkeypatch.setattr(combat_designer_module, "scope_marker", lambda scope: "legacy_scope")
    markdown = _skills_markdown("真昼技能方案")
    provider = FakeProvider([(markdown, "stop")])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        response = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(
            brief="真昼全新设计。只生成技能。",
        ))
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        completed = _poll(client, run_id)
        assert completed["status"] == "SUCCEEDED", completed.get("error")
        assert completed["deliverable_scope"] == "SKILLS_ONLY"
        rejected = client.post(f"/api/combat-designer/ai/generation-runs/{run_id}/design-first-review", json={
            "action": "accept", "save_as_new": True,
            "markdown": markdown + "\n## 突破成长\n超出范围。\n",
        })
        assert rejected.status_code == 422


def _constellations_markdown() -> str:
    body = ["## 命座"]
    for index in range(1, 7):
        body.append(f"### C{index}")
        body.append(
            CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R if index == 3
            else f"在满足第 {index} 项输入窗口时改变投掷方向。"
        )
    return "\n".join(body) + "\n"


@pytest.mark.parametrize(
    ("requested_scope", "brief_tail", "extra_markdown", "expected_scope", "success"),
    [
        (None, "只生成技能，不生成命座、突破和最终数值成长表。", "", "SKILLS_ONLY", True),
        (None, "输出完整 C1–C6，不生成突破和数值成长表。", _constellations_markdown(), "SKILLS_AND_CONSTELLATIONS", True),
        ("SKILLS_AND_CONSTELLATIONS", "", _constellations_markdown().replace("### C6", "### C5"), "SKILLS_AND_CONSTELLATIONS", False),
        ("SKILLS_AND_CONSTELLATIONS", "", _constellations_markdown().replace("### C6", "### 突破成长"), "SKILLS_AND_CONSTELLATIONS", False),
        ("FULL_CHARACTER_DESIGN", "", _constellations_markdown() + "## 突破成长\n具体阶段沿用现有培养契约，效果待审核。\n## 数值设计\n标记持续时间待平衡。\n", "FULL_CHARACTER_DESIGN", True),
        ("FULL_CHARACTER_DESIGN", "", _constellations_markdown() + "## 突破成长\nC1：以命座替代突破。\n## 数值设计\n参数待定。\n", "FULL_CHARACTER_DESIGN", False),
        ("SKILLS_ONLY", "", "## 突破成长\n另加资源回收。\n", "SKILLS_ONLY", False),
        ("SKILLS_ONLY", "", "## R\n主动触发后交换两次攻击的先后顺序。\n", "SKILLS_ONLY", True),
    ],
)
def test_mahiru_deliverable_contract(
    tmp_path, requested_scope, brief_tail, extra_markdown, expected_scope, success,
) -> None:
    markdown = _skills_markdown("真昼合成方案") + extra_markdown
    provider = FakeProvider([(markdown, "stop")])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app) as client:
        response = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(
            brief=f"真昼全新设计。{brief_tail}", deliverable_scope=requested_scope,
        ))
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        completed = _poll(client, run_id)
        assert completed["deliverable_scope"] == expected_scope
        expected_status = "SUCCEEDED" if success else "FAILED"
        assert completed["status"] == expected_status, completed.get("error")
        assert completed["final_kit"] is None
        assert completed["stage_status"]["compile"] == "NOT_STARTED"
        if success:
            assert completed["skill_proposal"]["body"] == markdown
            rejected = client.post(f"/api/combat-designer/ai/generation-runs/{run_id}/design-first-review", json={
                "action": "accept", "save_as_new": True,
                "markdown": markdown + "\n## 未授权培养系统\n额外内容。\n",
            })
            assert rejected.status_code == 422
            assert client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()[
                "skill_proposal"
            ]["design_status"] == "PENDING_REVIEW"
        else:
            assert completed["skill_proposal"] is None
    assert len(provider.requests) == 1
    content = json.loads(provider.requests[0]["messages"][-1]["content"])
    assert content["deliverable_scope"]["scope"] == expected_scope
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert not unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)


def test_design_first_novel_mechanic_still_requires_support_slot() -> None:
    body = _skills_markdown("错序投掷").replace("## Support", "## 错序追加")
    assert "response.markdown.sections.Support" in design_scope.validate_deliverable(
        body, design_scope.DeliverableScope.SKILLS_ONLY,
    )


@pytest.mark.parametrize("with_r", [False, True])
def test_design_first_normalizes_common_markdown_without_changing_c3(with_r) -> None:
    scope = design_scope.DeliverableScope.SKILLS_AND_CONSTELLATIONS
    body = _skills_markdown("真昼技能与命座").replace(
        "## 核心玩法", "> 角色定位：纸牌位移主攻。基础循环不依赖命座即可独立循环。\n\n## 一、核心玩法",
    ).replace(
        "## 被动", "## 1. 被动技能",
    ).replace("## 普攻", "## 普攻｜折返").replace(
        "## E", "## E 技能：借位",
    ).replace("## Support", "## Support（支援技）")
    effect = CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    if with_r:
        body += "## R 技能\n玩家主动触发换位。\n"
        effect = CONSTELLATION_3_FIXED_EFFECT_WITH_R
    wrapped_effect = effect.replace("；", "；\n  ")
    body += _constellations_markdown().replace(
        CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R, f"- **效果**：{wrapped_effect}",
    )

    assert design_scope.validate_deliverable(body, scope) == []
    assert "response.markdown.constellations.C3.fixed_effect" in design_scope.validate_deliverable(
        body.replace("提高 3 级", "提高 4 级"), scope,
    )
    assert "response.markdown.constellations.C3.fixed_effect" in design_scope.validate_deliverable(
        body.replace("不受影响。", "不受影响。\n* 另提高伤害。"), scope,
    )
    assert "response.markdown.unexpected_section" in design_scope.validate_deliverable(
        body.replace("## 命座", "## 命座：突破成长"), scope,
    )


@pytest.mark.parametrize(("modified_section", "issue"), [
    ("## 1. 普攻｜甲\n额外一次攻击。\n", "sections.普攻"),
    ("## 方向比较\n方向 A 与 B。\n", "unexpected_section"),
    ("### 方向比较\n方向 A 与 B。\n", "unexpected_section"),
    ("## 突破与命座\n五项成长。\n", "unexpected_section"),
    ("本方案不含命座；**C1：** 命中后追加攻击。\n", "growth_outside_scope"),
    ("基础循环不依赖命座即可独立循环。突破后增加充能。\n", "growth_outside_scope"),
    ("| 等级 15 | 追加倍率 |\n", "growth_outside_scope"),
])
def test_design_first_rejects_scope_bypasses(modified_section, issue) -> None:
    issues = design_scope.validate_deliverable(
        _skills_markdown("合法方案") + modified_section, design_scope.DeliverableScope.SKILLS_ONLY,
    )
    assert f"response.markdown.{issue}" in issues


@pytest.mark.parametrize(("brief", "expected"), [
    ("全新 SKILLS_ONLY 技能设计", True),
    ("全新技能设计", True),
    ("全新技能组重设计", True),
    ("全新整套战斗技能设计", True),
    ("全新技能方案设计", True),
    ("全新全套角色战斗设计", True),
    ("本次为彻底推翻重构", True),
    ("不要全新 SKILLS_ONLY 技能设计", False),
    ("无需全新重做", False),
    ("避免推翻重做", False),
    ("仅全新设计 Q", False),
    ("只全新设计被动", False),
    ("局部重新设计 E 技能", False),
    ("局部优化技能", False),
    ("微调技能表现", False),
])
def test_modified_full_redesign_intent(brief, expected):
    assert combat_designer_module._has_explicit_full_redesign_intent(brief) is expected


def test_design_first_preamble_allows_only_bounded_in_scope_metadata() -> None:
    scope = design_scope.DeliverableScope.SKILLS_ONLY
    body = _skills_markdown("真昼").replace("# 真昼\n", "# 真昼\n> 本方案不含命座。\n")
    assert design_scope.validate_deliverable(body, scope) == []
    assert "response.markdown.growth_outside_scope" in design_scope.validate_deliverable(
        body.replace("本方案不含命座。", "**C1**：新增一次投掷。"), scope,
    )


def _aesthetic_source_markdown() -> str:
    """Synthetic analogue of the isolated R-heading failure, with original term anchors."""
    return _skills_markdown("真昼牌组提案", "手气来自折返。观察环只作用于指定队友。").replace(
        "## Support", "## Support（独立支援技）",
    ) + "## R（可选，本次设计）\n真昼主动挥牌形成一条切线。\n"


def test_design_first_r_and_support_allow_slot_annotations() -> None:
    body = _aesthetic_source_markdown()
    scope_kind = design_scope.DeliverableScope.SKILLS_ONLY
    assert design_scope.validate_deliverable(body, scope_kind) == []
    assert "response.markdown.unexpected_section" in design_scope.validate_deliverable(
        body + "## 成长设计（命座/突破）\n进一步强化倍率。\n", scope_kind,
    )
    assert "response.markdown.growth_outside_scope" in design_scope.validate_deliverable(
        body.replace("本次设计", "另含命座升级"), scope_kind,
    )


def _aesthetic_response(*, with_r: bool = True) -> dict:
    slots = ["passive", "basic_attack", "e", "q", "support"] + (["r"] if with_r else [])
    routes = []
    for route, prefix in (("幕间剪影", "帘"), ("雨幕折光", "霁")):
        routes.append({
            "route_name": route, "imagery": ["逆光", "余响", "玻璃", "收幕"],
            "visual_note": "用薄纸折边的光线和落拍强调剪影。",
            "skill_names": dict(zip(slots, [prefix + name for name in ("匣", "锋", "缝", "影", "声", "弦")])),
            "terms": [
                {"source_term": "手气", "display_name": prefix + "息"},
                {"source_term": "观察环", "display_name": prefix + "晕"},
            ],
        })
    return {"schema_version": COMBAT_DESIGN_FIRST_AESTHETIC_V1, "routes": routes}


def _seed_aesthetic_source(service, markdown, *, rejected, scope=design_scope.DeliverableScope.SKILLS_ONLY):
    brief = ("请为角色完全重新设计技能组，只生成技能。" if scope is design_scope.DeliverableScope.SKILLS_ONLY
             else "请为角色重新设计技能、命座、突破成长与数值设计。")
    prepared = service._prepare_staged_generation(_request_payload(brief=brief))
    run_id = uuid4().hex
    with PersistenceUnitOfWork(service.database_path) as unit:
        repo = unit.combat_skillkit_generation_runs
        run = repo.create(
            run_id, character_id=prepared["character_id"], source_fingerprint=prepared["source_fingerprint"],
            brief=brief, character_context=prepared["character_context"], provider="deepseek", model="deepseek-flash",
            scope=["all", combat_designer_module._PRODUCT_WORKBENCH_SCOPE,
                   combat_designer_module._V6_DESIGN_FIRST_SCOPE, design_scope.scope_marker(scope)],
            base_kit=prepared["current_kit"], pipeline_version=6,
        )
        if rejected:
            artifact = service.response_artifact_store.save(
                run_id=run_id, stage="skill_mechanics", response_contract=COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1,
                raw_response=markdown,
            )
            return repo.update(
                run_id, expected_revision=run.revision, status="FAILED", current_stage="skill_mechanics",
                error={"code": "COMBAT_SKILLKIT_DESIGN_FIRST_DELIVERABLE_INVALID",
                       "details": {"diagnostic_artifact_id": artifact.artifact_id}},
            )
        return repo.update(
            run_id, expected_revision=run.revision, status="SUCCEEDED",
            skill_proposal={"body": markdown, "design_status": "PENDING_REVIEW"},
        )


@pytest.mark.parametrize("experimental", [False, True])
def test_design_first_aesthetic_endpoint_is_proposal_only(tmp_path, experimental) -> None:
    markdown = _aesthetic_source_markdown() if experimental else _aesthetic_source_markdown().split("## R")[0]
    provider = FakeProvider([(json.dumps(_aesthetic_response(with_r=experimental), ensure_ascii=False), "stop")])
    service, _ = _service(tmp_path, provider)
    before = _seed_aesthetic_source(service, markdown, rejected=experimental)
    payload = {"term_targets": ["观察环", "手气"]}
    selected = []
    if experimental:
        payload["experimental_model"] = "deepseek-v4-pro"

        def resolve_pro(model):
            selected.append(model)
            return SimpleNamespace(route=SimpleNamespace(
                operation=DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION, provider_id="deepseek_official",
                model_id=model, base_url="https://api.deepseek.com",
            ))

        service.stage_b_experiment_provider_resolver = resolve_pro
        service.model_factory = lambda config: LiveLLMAdapter(
            provider, provider=config.route.provider_id, model=config.route.model_id, max_retries=0,
        )
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        response = client.post(
            f"/api/combat-designer/ai/generation-runs/{before.run_id}/design-first-aesthetic-proposals", json=payload,
        )
        assert response.status_code == 200, response.text
        result = response.json()
    assert result["status"] == "PROPOSAL_ONLY"
    assert result["source_kind"] == ("DIAGNOSTIC_ARTIFACT" if experimental else "ORIGINAL_PROPOSAL")
    assert result["source_run_id"] == before.run_id
    assert result["audit"]["model"] == ("deepseek-v4-pro" if experimental else "deepseek-flash")
    assert selected == (["deepseek-v4-pro"] if experimental else [])
    assert len(result["proposal"]["routes"]) == 2
    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert 119 <= request["timeout_seconds"] <= 120
    assert request["model"] == ("deepseek-v4-pro" if experimental else "deepseek-flash")
    assert request["response_contract"].name == COMBAT_DESIGN_FIRST_AESTHETIC_V1
    outbound = json.loads(request["messages"][-1]["content"])
    assert outbound["source_markdown"] == markdown
    assert set(outbound["term_targets"]) == {"手气", "观察环"}
    assert ("r" in outbound["skill_slots"]) is experimental
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(before.run_id) == before
        assert unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID) == ()


@pytest.mark.parametrize("invalid_field", ["effect", "skill_slots", "unknown_term"])
def test_design_first_aesthetic_rejects_model_edits_without_retry(tmp_path, invalid_field) -> None:
    outputs = _aesthetic_response()
    route = outputs["routes"][0]
    if invalid_field == "effect":
        route["effect"] = "将触发改为普通换人"
    elif invalid_field == "skill_slots":
        route["skill_names"].pop("r")
    else:
        route["terms"][0]["source_term"] = "不存在的术语"
    provider = FakeProvider([(json.dumps(outputs, ensure_ascii=False), "stop")])
    service, _ = _service(tmp_path, provider)
    before = _seed_aesthetic_source(service, _aesthetic_source_markdown(), rejected=False)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        endpoint = f"/api/combat-designer/ai/generation-runs/{before.run_id}/design-first-aesthetic-proposals"
        assert client.post(endpoint, json={"experimental_model": "unapproved-model"}).status_code == 422
        assert client.post(endpoint, json={"term_targets": ["原稿未出现"]}).status_code == 422
        assert provider.requests == []
        response = client.post(endpoint, json={})
    assert response.status_code == 422, response.text
    assert "COMBAT_DESIGN_FIRST_AESTHETIC_INVALID" in response.text
    assert len(provider.requests) == 1
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(before.run_id) == before


def test_mahiru_historical_five_mixed_growth_entries_fail_even_with_valid_skill_sections() -> None:
    """Reproduce Run 20f521's layout with synthetic prose, independent of local evidence files."""
    growth = [
        "一、位移分支（命座向）", "二、投掷轨迹（突破后）", "三、额外窗口（命座向）",
        "四、支援时机（突破成长）", "五、后续操作（命座向）",
    ]
    body = _skills_markdown("真昼的合成历史结构") + "## 成长设计（命座/突破，仅列改变玩法的关键项）\n"
    body += "".join(f"### {entry}\n扩展原有动作条件。\n" for entry in growth)
    for scope in design_scope.DeliverableScope:
        assert "response.markdown.unexpected_section" in design_scope.validate_deliverable(body, scope)


def test_design_first_does_not_promote_catalog_experiments(monkeypatch) -> None:
    records = {
        "archetype": [{"id": "assault", "name": "强袭", "design_status": "CONFIRMED_DESIGN",
                       "confirmed_scope": "taxonomy_name_and_stable_id", "mechanic_status": "EXPERIMENTAL_FIXTURE",
                       "prototype": "EXPERIMENT_BODY"}],
        "attribute": [{"id": "frost", "name": "凝霜", "design_status": "CONFIRMED_DESIGN"}],
        "reaction": [{"id": "approved", "design_status": "CONFIRMED_DESIGN", "effect": "APPROVED_RULE"},
                     {"id": "proposed", "design_status": "PROPOSED_DESIGN", "effect": "PENDING_RULE"}],
        "reaction_experiment": [{"id": "fixture", "design_status": "EXPERIMENTAL_FIXTURE", "effect": "FIXTURE_RULE"}],
    }
    monkeypatch.setattr(design_scope, "load_combat_design_catalog", lambda: SimpleNamespace(
        source_kind="PRIVATE", all_records=lambda *, category: records[category],
    ))
    context = design_scope.combat_rule_context()
    assert context["professions"][0]["status"] == "CONFIRMED_DESIGN"
    assert context["professions"][0]["mechanic_status"] == "EXPERIMENTAL_FIXTURE"
    assert context["reactions"]["confirmed_rules"] == [records["reaction"][0]]
    assert context["reactions"]["experimental_fixture_count"] == 1
    serialized = json.dumps(context)
    assert all(token not in serialized for token in ("EXPERIMENT_BODY", "PENDING_RULE", "FIXTURE_RULE"))


@pytest.mark.parametrize("brief", [
    "设计真昼。",
    "真昼。" + "请研究不同站位下的操作价值。" * 650 + "尾部要求：保持武器操作边界。",
], ids=["short", "long-chinese"])
def test_design_first_full_brief_and_unknown_profile_reach_provider(tmp_path, monkeypatch, brief) -> None:
    markdown = _skills_markdown("新玩法", "玩家可以不用任何角色专属资源。")
    provider = FakeProvider([(json.dumps(_concept_payload()), "stop"), (markdown, "stop")])
    service, _ = _service(tmp_path, provider)
    prepare = service._prepare_staged_generation

    def unknown_profile(payload):
        prepared = prepare(payload)
        prepared["character_context"] = {}
        prepared["current_kit"] = {**prepared["current_kit"], "combat_identity": {
            field: "unresolved" for field in ("element", "combat_profession", "team_role")
        }}
        return prepared

    monkeypatch.setattr(service, "_prepare_staged_generation", unknown_profile)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        response = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(brief=brief))
        assert response.status_code == 202, response.text
        completed = _poll(client, response.json()["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")
    assert len(provider.requests) == 2
    stage_a_system = provider.requests[0]["messages"][0]["content"]
    assert "没有必要时不添加资源" in stage_a_system
    assert "晶裂队协同" not in stage_a_system
    for request in provider.requests:
        payload = json.loads(request["messages"][-1]["content"])
        assert payload["brief"] == brief
        assert payload["deliverable_scope"]["scope"] == "SKILLS_ONLY"
        assert payload["combat_rules"]["skill_slots"]["optional"] == ["r"]
        assert len(payload["combat_rules"]["skill_slots"]["required"]) == 5
        assert set(payload["confirmed_combat_identity"].values()) == {"unresolved"}
        assert payload["character_creative_context"]["sources"]["character_profile"]["facts"] == {}


def _design_first_run_for_prompt_test(service, brief: str, *, full_redesign: bool):
    prepared = service._prepare_staged_generation(_request_payload(brief=brief))
    stage_a = _concept_payload()
    stage_a["core_mechanic"]["rule"] = "STAGE_A_ONLY_PATH_MARKER"
    character_context = dict(prepared["character_context"])
    character_context[combat_designer_module._CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY] = {
        "draft_id": "selected-draft-for-context-test",
        "revision": 3,
        "source_fingerprint": prepared["source_fingerprint"],
        "content": {
            "creative_brief": "旧设计摘要 DRAFT_ONLY_MARKER",
            "skills": {
                "q": {
                    "name": "旧技能 DRAFT_ONLY_MARKER",
                    "description": "旧机制 DRAFT_ONLY_MARKER",
                    "trigger": "旧触发 DRAFT_ONLY_MARKER",
                    "actions": ["旧行动 DRAFT_ONLY_MARKER"],
                },
                "e": {
                    "name": "旧 E 技能 E_ONLY_DRAFT_MARKER",
                    "description": "旧 E 机制 E_ONLY_DRAFT_MARKER",
                    "trigger": "旧 E 触发 E_ONLY_DRAFT_MARKER",
                    "actions": ["旧 E 行动 E_ONLY_DRAFT_MARKER"],
                },
            },
            "mechanism_notes": ["旧机制说明 DRAFT_ONLY_MARKER"],
            "constellations": [
                {"id": "C1", "name": "旧成长 C1", "effect": "C1_ONLY_DRAFT_MARKER"},
                {"id": "C2", "name": "旧成长 C2", "effect": "C2_ONLY_DRAFT_MARKER"},
            ],
            "states": [],
        },
    }
    character_context["combat_context"] = {
        "combat_participation_reason": "按委托风险合理参与行动。",
        "notes": "CANON_PRESERVE_SKILL_MARKER",
    }
    character_context["weapon_design"] = {
        "name": "玩笑话",
        "design_status": "CONFIRMED",
        "operation": "已确认的纸牌攻击媒介。",
    }
    base_kit = dict(prepared["current_kit"])
    base_kit["validation_metadata"] = {
        "authoring_status": "CANON_FINALIZED",
        "review_state": "REVIEW_REQUIRED",
        "runtime_validation_status": "GAPS_UNVERIFIED",
    }
    return SimpleNamespace(
        run_id="context-audit-full-redesign" if full_redesign else "context-audit-local-edit",
        character_id=prepared["character_id"],
        source_fingerprint=prepared["source_fingerprint"],
        base_kit=base_kit,
        character_context=character_context,
        brief=brief,
        core_proposal=stage_a,
        audits=[],
        scope=[
            "all",
            combat_designer_module._PRODUCT_WORKBENCH_SCOPE,
            combat_designer_module._V6_DESIGN_FIRST_SCOPE,
        ],
        pipeline_version=6,
    )


def test_explicit_full_redesign_excludes_prior_design_basis_but_preserves_brief(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    brief = (
        "请为真昼完全重新设计技能组；S级主C定位和纸牌武器玩笑话保持为 Canon 事实，"
        "允许推翻旧技能机制，不要求保留旧技能机制或 C1。"
    )
    run = _design_first_run_for_prompt_test(service, brief, full_redesign=True)
    history_feedback = {
        "status": "RECORDED_FEEDBACK_AVAILABLE",
        "authority": "USER_FEEDBACK_NOT_CANON",
        "items": [{"text": "HISTORY_ONLY_MARKER"}],
    }
    monkeypatch.setattr(
        service,
        "_design_first_feedback_context",
        lambda _run: history_feedback,
    )

    try:
        stage_a = service._build_stage_a_prompt(run).authoring_payload
        stage_b_prompt = service._build_design_first_prompt(run)
        stage_b = stage_b_prompt.authoring_payload
        stage_a_text = json.dumps(stage_a, ensure_ascii=False)
        stage_b_text = json.dumps(stage_b, ensure_ascii=False)

        assert stage_a["brief"] == stage_b["brief"] == brief
        assert "DRAFT_ONLY_MARKER" not in stage_a_text
        assert "DRAFT_ONLY_MARKER" not in stage_b_text
        assert "CANON_PRESERVE_SKILL_MARKER" not in stage_a_text
        assert "CANON_PRESERVE_SKILL_MARKER" not in stage_b_text
        assert "STAGE_A_ONLY_PATH_MARKER" not in stage_b_text
        assert "HISTORY_ONLY_MARKER" not in stage_b_text
        assert "玩笑话" in stage_b_text
        character_profile = stage_b["character_creative_context"]["sources"]["character_profile"]
        weapon_design = character_profile["facts"]["weapon_design"]
        assert weapon_design["design_status"] == "CONFIRMED"
        assert stage_b["design_authority"]["canon_skillkit_status"] == {
            "authoring_status": "CANON_FINALIZED",
            "review_state": "REVIEW_REQUIRED",
            "runtime_validation_status": "GAPS_UNVERIFIED",
        }
        assert stage_b["design_authority"]["proposal_writeback"] == "NOT_AUTHORIZED_BY_THIS_GENERATION"
        assert "stage_a_core_proposal" not in stage_b

        reused_run = SimpleNamespace(**run.__dict__)
        reused_run.audits = [{
            "stage": "core_concept",
            "attempt_kind": "REUSED_CORE_CONCEPT",
        }]
        reused_payload = service._build_design_first_prompt(reused_run).authoring_payload
        assert reused_payload["stage_a_core_proposal"]["core_mechanic"]["rule"] == (
            "STAGE_A_ONLY_PATH_MARKER"
        )
        assert reused_payload["design_authority"]["stage_a"] == (
            "USER_SELECTED_CONTEXT_NOT_FIELD_FREEZE"
        )
        assert "用户明确复用的 Stage A" in reused_payload[
            "character_creative_context"
        ]["task_goal"]
    finally:
        service.shutdown()


def test_local_design_edit_keeps_existing_prompt_context(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    brief = "本次不要求完全重新设计，只局部修订 Q，保留已有核心设计。"
    run = _design_first_run_for_prompt_test(service, brief, full_redesign=False)
    monkeypatch.setattr(
        service,
        "_design_first_feedback_context",
        lambda _run: {
            "status": "RECORDED_FEEDBACK_AVAILABLE",
            "authority": "USER_FEEDBACK_NOT_CANON",
            "items": [{"text": "HISTORY_ONLY_MARKER"}],
        },
    )

    try:
        stage_a = service._build_stage_a_prompt(run).authoring_payload
        stage_b = service._build_design_first_prompt(run).authoring_payload
        stage_a_text = json.dumps(stage_a, ensure_ascii=False)
        stage_b_text = json.dumps(stage_b, ensure_ascii=False)

        assert "DRAFT_ONLY_MARKER" in stage_a_text
        assert "DRAFT_ONLY_MARKER" in stage_b_text
        assert "STAGE_A_ONLY_PATH_MARKER" in stage_b_text
        assert "HISTORY_ONLY_MARKER" in stage_b_text
        assert stage_b["brief"] == brief
        assert stage_b["design_scope"] == "INFER_FROM_CURRENT_BRIEF"
    finally:
        service.shutdown()


def test_mahiru_local_skills_only_removes_growth_context_from_both_requests(tmp_path, monkeypatch) -> None:
    brief = "请微调真昼 Q 的操作表现。娜娜莉只用于人物定位参考。"
    provider = FakeProvider([
        (json.dumps(_concept_payload()), "stop"), (_skills_markdown("真昼局部设计"), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    run = _design_first_run_for_prompt_test(service, brief, full_redesign=False)
    run.character_context["combat_context"]["notes"] = "保留现有数值与命座 WORKFLOW_GROWTH_MARKER"
    weapon = run.character_context["weapon_design"]
    weapon["form"] = "可偏转的纸牌"
    weapon["limitations"] = (
        "纸牌至多折返一次。保留现有正式 SkillKit、技能数值和命座。"
        "旧技能动作与纸牌媒介的冲突必须明确标记并后续定向修订，不得把旧斩击作为默认动作。"
        "落地后无法继续偏转。"
    )
    original_prepare = service._prepare_staged_generation

    def prepare(payload):
        return {**original_prepare(payload), "character_context": run.character_context}

    monkeypatch.setattr(service, "_prepare_staged_generation", prepare)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(
            brief=brief, deliverable_scope="SKILLS_ONLY",
        ))
        assert started.status_code == 202, started.text
        completed = _poll(client, started.json()["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")
    assert len(provider.requests) == 2
    for request in provider.requests:
        outbound = request["messages"][-1]["content"]
        for marker in ("WORKFLOW_GROWTH_MARKER", "explicitly_preserved_growth_references",
                       "C2_ONLY_DRAFT_MARKER", "成长名称", "命座参考",
                       "保留现有正式 SkillKit", "技能数值和命座", "后续定向修订"):
            assert marker not in outbound
        outgoing_weapon = json.loads(outbound)["character_creative_context"]["sources"]["character_profile"]["facts"][
            "weapon_design"
        ]
        assert outgoing_weapon == {
            **weapon, "limitations": "纸牌至多折返一次。落地后无法继续偏转。",
        }
        assert "按委托风险合理参与行动" in outbound
        assert "DRAFT_ONLY_MARKER" in outbound
    reference = json.loads(provider.requests[-1]["messages"][-1]["content"])[
        "user_named_character_positioning_reference"
    ]
    assert "A_official_materials" in reference["evidence_boundaries"]
    assert "保留现有正式 SkillKit" in weapon["limitations"]


def test_design_first_catalog_uses_explicit_world_instead_of_global_root(tmp_path, monkeypatch) -> None:
    from importlib.resources import files

    import yaml

    from combat_semantics import design_catalog
    from web.services.combat_world import LocalCombatWorldAdapter

    service, _ = _service(tmp_path, FakeProvider([]))
    try:
        run = _design_first_run_for_prompt_test(service, "设计真昼的技能。", full_redesign=False)
        catalog_root = tmp_path / "catalog-only-world"
        catalog_file = catalog_root / "combat_design" / "combat_design_v1.yaml"
        catalog_file.parent.mkdir(parents=True)
        public_fixture = files("along_street_resources").joinpath("public", "combat_design", "combat_design_public_v1.yaml")
        document = yaml.safe_load(public_fixture.read_text(encoding="utf-8"))
        next(item for item in document["archetype_registry"] if item["id"] == "guard")["name"] = "防护"
        catalog_file.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
        service.world = LocalCombatWorldAdapter(root=catalog_root)

        def wrong_root():
            pytest.fail("An explicit world's catalog must not resolve the global data root.")

        monkeypatch.setattr(design_catalog, "data_root", wrong_root)
        for prompt in (service._build_stage_a_prompt(run), service._build_design_first_prompt(run)):
            rules = prompt.authoring_payload["combat_rules"]
            assert rules["catalog_status"] == "PRIVATE"
            assert sorted(item["name"] for item in rules["attributes"]) == sorted(
                ["动能", "灼热", "凝霜", "电磁", "声振", "干涉"],
            )
            assert sorted(item["name"] for item in rules["professions"]) == sorted(
                ["强袭", "破势", "触媒", "协击", "增幅", "防护"],
            )
            assert rules["reactions"]["confirmed_rules"] == []

        missing_root = tmp_path / "empty-catalog-world"
        missing_root.mkdir()
        assert design_scope.combat_rule_context(missing_root)["catalog_status"] == "UNAVAILABLE"
        assert LocalCombatWorldAdapter(root=missing_root, use_default_design_catalog=True).design_catalog_root is None
    finally:
        service.shutdown()


def test_full_redesign_keeps_only_explicitly_preserved_design_items(tmp_path) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    brief = "请为真昼完全重新设计技能组，输出完整 C1–C6，保留 Q 技能当前的核心机制，并保留 C2。"
    run = _design_first_run_for_prompt_test(service, brief, full_redesign=True)

    try:
        stage_a = service._build_stage_a_prompt(run).authoring_payload
        stage_b = service._build_design_first_prompt(run).authoring_payload
        preserved_a = stage_a["existing_combat_profile"]["explicitly_preserved_skill_references"]
        preserved_b = stage_b["existing_combat_profile"]["explicitly_preserved_skill_references"]
        preserved_growth = stage_b["existing_combat_profile"]["explicitly_preserved_growth_references"]

        assert set(preserved_a) == set(preserved_b) == {"q"}
        assert set(preserved_growth) == {"C2"}
        assert preserved_a["q"]["source"] == "USER_SAVED_AUTHORING_DRAFT"
        assert "DRAFT_ONLY_MARKER" in json.dumps(preserved_b["q"], ensure_ascii=False)
        assert "C2_ONLY_DRAFT_MARKER" in json.dumps(preserved_growth["C2"], ensure_ascii=False)
        assert "E_ONLY_DRAFT_MARKER" not in json.dumps(stage_a, ensure_ascii=False)
        assert "E_ONLY_DRAFT_MARKER" not in json.dumps(stage_b, ensure_ascii=False)
        assert "C1_ONLY_DRAFT_MARKER" not in json.dumps(stage_a, ensure_ascii=False)
        assert "C1_ONLY_DRAFT_MARKER" not in json.dumps(stage_b, ensure_ascii=False)
        assert stage_b["brief"] == brief
        only_skills = design_scope.scope_marker(design_scope.DeliverableScope.SKILLS_ONLY)
        run.scope.append(only_skills)
        for prompt in (service._build_stage_a_prompt(run), service._build_design_first_prompt(run)):
            payload = prompt.authoring_payload
            assert "explicitly_preserved_growth_references" not in payload["existing_combat_profile"]
            assert "C2_ONLY_DRAFT_MARKER" not in json.dumps(payload, ensure_ascii=False)
    finally:
        service.shutdown()


def test_full_redesign_fake_provider_request_does_not_inherit_generated_stage_a(tmp_path) -> None:
    brief = (
        "请为真昼完全重新设计技能组；以《异环》的娜娜莉作为人物魅力与产品定位参考，"
        "S级主C定位和纸牌武器玩笑话保持为 Canon 事实。"
    )
    markdown = _skills_markdown("完整技能提案", "只用于离线请求捕获。").replace(
        "## 核心玩法\n", "## 核心玩法\n### 方向比较\n- 侧移建立投掷角度。\n- 原地转向防守。\n\n选择侧移方向。\n",
    )
    provider = FakeProvider([(markdown, "stop")])
    service, _adapter = _service(tmp_path, provider)

    try:
        with TestClient(create_app(
            database_path=service.database_path,
            combat_designer_service=service,
        )) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(brief=brief),
            )
            assert started.status_code == 202, started.text
            completed = _poll(client, started.json()["run_id"])

        assert completed["status"] == "SUCCEEDED"
        assert len(provider.requests) == 1
        assert completed["core_proposal"] is None
        assert completed["stage_status"]["core_concept"] == "NOT_STARTED"
        assert completed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
        assert completed["max_provider_calls"] == 1
        stage_b_payload = json.loads(provider.requests[0]["messages"][-1]["content"])
        assert stage_b_payload["brief"] == brief
        assert stage_b_payload["deliverable_scope"]["direction_comparison"] == {
            "parent_level_2_heading": "核心玩法", "level_3_heading": "方向比较",
        }
        system = provider.requests[0]["messages"][0]["content"]
        assert "在「## 核心玩法」内用「### 方向比较」" in system
        assert "职业或生活语境" in system
        assert "普攻和短技能优先考虑清晰动作或具体器物意象" in system
        assert "4–6 个结合角色爱好、武器和都市调性的专属视觉或声景意象词" in system
        assert "技能名、资源名和状态名共享这套意象词板" in system
        assert "玩家显式请求并合法执行支援切换" in system
        assert "被切入战场的目标角色（incoming actor）" in system
        assert stage_b_payload["combat_rules"]["skill_slots"]["support"] in system
        assert "不为无兽征人类赋予兽系标签" in system
        assert "不要照搬人物设定的修辞比喻" in system
        assert "不把日常笨拙变成前摇或战斗惩罚" in system
        assert "入战默认空手弱态" in system
        assert "与风险匹配的正向回报或高上限爆发兑现" in system
        assert "不得与高频连点的普攻共用无门槛输入" in system
        assert "接手者、切入者、触发器、状态刻度" in system
        assert "消耗白名单" in system
        assert "正文未定义的聚拢等效果不得出现在示例" in system
        assert stage_b_payload["design_scope"] == "EXPLICIT_FULL_REDESIGN"
        assert "stage_a_core_proposal" not in stage_b_payload
        assert "STAGE_A_ONLY_PATH_MARKER" not in json.dumps(stage_b_payload, ensure_ascii=False)
        assert stage_b_payload["design_authority"]["proposal_writeback"] == "NOT_AUTHORIZED_BY_THIS_GENERATION"
        # Dispatch uses the remaining portion of the 120-second stage budget.
        assert 119 <= provider.requests[0]["timeout_seconds"] <= 120
        positioning_reference = stage_b_payload["user_named_character_positioning_reference"]
        assert positioning_reference["name"] == "娜娜莉（《异环》）"
        assert positioning_reference["purpose"] == "CHARACTER_POSITIONING_AND_PERSONALITY_PRESENTATION"
        assert positioning_reference["reference_corpus_status"].startswith("NO_CHARACTER_RECORD")
        assert "下方 Corpus 战斗设计案例分开" in positioning_reference["boundary"]
        assert "成长名称" not in json.dumps(positioning_reference, ensure_ascii=False)
        assert stage_b_payload["reference_design_methods"]["scope"] == (
            "COMBAT_DESIGN_AND_MECHANIC_INSPIRATION_ONLY"
        )
    finally:
        service.shutdown()


def test_explicit_stage_a_exploration_is_not_skipped_for_full_redesign(tmp_path) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    service.mechanic_exploration_policy = combat_designer_module.MechanicExplorationPolicy()
    queued: list[str] = []
    service._submit_generation_worker = lambda _run_id, _provider, *, start_stage: queued.append(start_stage)

    try:
        started = service.start_ai_generation(_request_payload(
            brief="请为真昼完全重新设计技能组，先探索核心玩法方向。"
        ))

        assert queued == ["core_concept"]
        assert started["current_stage"] == "core_concept"
        assert started["stage_status"]["core_concept"] == "QUEUED"
        assert provider.requests == []
    finally:
        service.shutdown()


def test_local_design_edit_still_runs_stage_a_before_complete_plan(tmp_path) -> None:
    brief = "本次只局部修订 Q，保留当前核心设计。"
    stage_a_response = _concept_payload()
    markdown = _skills_markdown("局部修订后的完整策划", "离线请求捕获。")
    provider = FakeProvider([
        (json.dumps(stage_a_response, ensure_ascii=False), "stop"),
        (markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)

    try:
        with TestClient(create_app(
            database_path=service.database_path,
            combat_designer_service=service,
        )) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(brief=brief),
            )
            assert started.status_code == 202, started.text
            completed = _poll(client, started.json()["run_id"])

        assert completed["status"] == "SUCCEEDED"
        assert len(provider.requests) == 2
        assert provider.requests[0]["timeout_seconds"] == 30
        assert completed["stage_status"]["core_concept"] == "SUCCEEDED"
        assert completed["max_provider_calls"] == 2
        stage_b_payload = json.loads(provider.requests[1]["messages"][-1]["content"])
        assert "stage_a_core_proposal" in stage_b_payload
        assert completed["skill_proposal"]["source_stage_a_run_id"] == completed["run_id"]
        assert 119 <= provider.requests[1]["timeout_seconds"] <= 120
    finally:
        service.shutdown()


@pytest.mark.parametrize("historical_response", [False, True])
def test_design_first_checks_markdown_before_persisting_a_proposal(tmp_path, historical_response) -> None:
    """Historical growth output cannot pass the new scope contract."""
    if historical_response and (REPLAY_PATH is None or not REPLAY_PATH.is_file()):
        pytest.skip("Set V6_DESIGN_FIRST_RAW_REPLAY to run the optional historical Markdown replay case.")
    if historical_response:
        assert REPLAY_PATH is not None
        raw_markdown = REPLAY_PATH.read_text(encoding="utf-8")
    else:
        raw_markdown = _skills_markdown("合成技能策划")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (raw_markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(),
            )
            assert response.status_code == 202, response.text
            completed = _poll(client, response.json()["run_id"])

        if historical_response:
            assert completed["status"] == "FAILED"
            assert completed["error"]["code"] == "COMBAT_SKILLKIT_DESIGN_FIRST_DELIVERABLE_INVALID"
            assert completed["skill_proposal"] is None
            with PersistenceUnitOfWork(service.database_path) as unit:
                assert not unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)
            return

        assert completed["status"] == "SUCCEEDED", json.dumps(
            completed.get("error"), ensure_ascii=False
        )
        assert completed["generation_mode"] == "design_first"
        assert completed["max_provider_calls"] == 2
        assert completed["manual_resume_call_limit"] == 0
        assert completed["final_kit"] is None
        assert completed["stage_status"]["human_review"] == "REVIEW_REQUIRED"
        assert completed["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert completed["stage_status"]["compile"] == "NOT_STARTED"
        assert completed["skill_proposal"]["body"] == raw_markdown
        assert completed["skill_proposal"]["design_status"] == "PENDING_REVIEW"
        assert completed["skill_proposal"]["engineering_status"] == "NOT_ENGINEERED"
        assert len(provider.requests) == 2
        # Dispatch receives the remaining stage budget, which can lose a clock tick.
        assert 119 <= provider.requests[1]["timeout_seconds"] <= 120

        design_request = provider.requests[1]
        contract = design_request["response_contract"]
        assert contract.name == COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1
        assert contract.json_schema is None
        assert design_request["tools"] == []
        system_message = next(
            message["content"]
            for message in design_request["messages"]
            if message["role"] == "system"
        )
        user_payload = json.loads(design_request["messages"][-1]["content"])
        assert "只输出完整 Markdown 方案" in system_message
        assert "Runtime Event ID" in system_message
        assert user_payload["task"].startswith("先从当前用户 Brief 判断全新设计")
        assert user_payload["brief"] == BRIEF
        assert user_payload["stage_a_core_proposal"] == _concept_payload()
        assert user_payload["design_authority"]["stage_a"] == "UNCONFIRMED_MODEL_PROPOSAL"
        assert user_payload["design_authority"]["current_user_brief"] == "HIGHEST_CREATIVE_PRIORITY"
        assert user_payload["reference_design_methods"]["authority"] == "INSPIRATION_ONLY_NOT_CANON"
        assert len(user_payload["reference_design_methods"]["records"]) <= 2
        assert user_payload["task_scoped_user_feedback"]["status"] == "NO_PERSISTED_FEEDBACK"
        assert user_payload["character_creative_context"]["sources"]["user_requirement"]["content"] == "完整需求见同级 brief 字段。"
        assert "creative_guidance" not in user_payload["character_creative_context"]
        assert "2–3 个操作逻辑不同" in system_message
        assert "历史技能方案和当前 Authoring Draft 都不是 Canon" in system_message
        assert "全套重设计可以替换旧方案" in system_message
        assert "【针对性用户反馈】" in system_message
        serialized_request = json.dumps(
            design_request["messages"],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        assert len(serialized_request.encode("utf-8")) < 24_000
        assert "combat_skillkit_skill_ir_v2" not in system_message
        assert "combat_skillkit_mechanic_intent_ir_v1" not in system_message

        with PersistenceUnitOfWork(service.database_path) as unit:
            saved_runs = unit.combat_skillkit_generation_runs.list_for_character(CHARACTER_ID)
            saved_drafts = unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)
        assert len(saved_runs) == 1
        assert saved_drafts == ()
        assert service.latest_ai_generation_run(
            CHARACTER_ID,
            generation_contract="combat_designer_v6_unified",
            source_fingerprint=completed["source_fingerprint"],
        ) is None
    finally:
        service.shutdown()


def test_design_first_can_reuse_a_completed_stage_a_once(tmp_path) -> None:
    markdown = _skills_markdown("完整策划", "保留独立空间轨迹与明确的团队协同。")
    provider = FakeProvider([(markdown, "stop")])
    service, _adapter = _service(tmp_path, provider)
    base_payload = {
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    }
    prepared = service._prepare_staged_generation(base_payload)
    source_run_id = uuid4().hex

    try:
        with PersistenceUnitOfWork(service.database_path) as unit:
            repo = unit.combat_skillkit_generation_runs
            source = repo.create(
                source_run_id,
                character_id=prepared["character_id"],
                source_fingerprint=prepared["source_fingerprint"],
                brief=prepared["brief"],
                character_context=prepared["character_context"],
                provider="deepseek",
                model="deepseek-flash",
                scope=["all", combat_designer_module._PRODUCT_WORKBENCH_SCOPE],
                base_kit=prepared["current_kit"],
                pipeline_version=6,
            )
            source = repo.update(
                source.run_id,
                expected_revision=source.revision,
                status="SUCCEEDED",
                current_stage="human_review",
                core_proposal=_concept_payload(),
                stage_status={
                    "core_concept": "SUCCEEDED",
                    "skill_mechanics": "SUCCEEDED",
                    "numeric_constellations": "NOT_STARTED",
                    "compile": "NOT_STARTED",
                    "mechanism_validation": "NOT_STARTED",
                    "human_review": "REVIEW_REQUIRED",
                },
            )

        started = service.start_ai_generation({
            **base_payload,
            "generation_mode": "design_first",
            "reuse_core_from_run_id": source_run_id,
        })
        deadline_run = service.get_ai_generation_run(started["run_id"])
        deadline = time.monotonic() + 10
        while deadline_run["status"] in {"QUEUED", "RUNNING"} and time.monotonic() < deadline:
            time.sleep(0.02)
            deadline_run = service.get_ai_generation_run(started["run_id"])

        assert deadline_run["status"] == "SUCCEEDED", json.dumps(deadline_run.get("error"), ensure_ascii=False)
        assert deadline_run["max_provider_calls"] == 1
        assert deadline_run["core_proposal"] == _concept_payload()
        assert deadline_run["skill_proposal"]["source_stage_a_run_id"] == source_run_id
        assert len(provider.requests) == 1
        assert provider.requests[0]["timeout_seconds"] == 120
        reused_user_payload = json.loads(provider.requests[0]["messages"][-1]["content"])
        assert reused_user_payload["design_authority"]["stage_a"] == "USER_SELECTED_CONTEXT_NOT_FIELD_FREEZE"
        assert "复用 Stage A 代表用户选它作为输入，不代表逐项冻结" in provider.requests[0]["messages"][0]["content"]
        assert len([
            audit for audit in deadline_run["audits"]
            if audit.get("attempt_kind") == "REUSED_CORE_CONCEPT"
        ]) == 1
        stored_source = service._load_generation_run(source_run_id)
        assert stored_source.status == "SUCCEEDED"
        assert stored_source.core_proposal == _concept_payload()
        assert stored_source.audits == []
    finally:
        service.shutdown()


def test_design_first_history_reuse_binds_new_run_to_current_draft_revision(tmp_path) -> None:
    """Reuse a historical concept after a draft edit without inheriting its revision."""
    markdown = _skills_markdown("完整策划")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
        (markdown, "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation(_request_payload())
    draft = CombatAuthoringDraftV1(
        run_id="history-source",
        character_name="合成角色",
        creative_brief=BRIEF,
        combat_identity={},
        skills={},
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        saved = unit.combat_skillkit_drafts.create(
            CHARACTER_ID, draft.schema_version, prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )

    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        url = "/api/combat-designer/ai/generation-runs"
        started = client.post(url, json=_request_payload(
            authoring_draft_id=saved.draft_id, authoring_draft_revision=saved.revision,
        ))
        assert started.status_code == 202, started.text
        source = _poll(client, started.json()["run_id"])
        assert source["status"] == "SUCCEEDED", source.get("error")
        assert source["stage_status"]["core_concept"] == "SUCCEEDED"

        with PersistenceUnitOfWork(service.database_path) as unit:
            changed = dict(saved.payload)
            changed["mechanism_notes"] = ["用户新确认的设计备注"]
            current = unit.combat_skillkit_drafts.update(
                saved.draft_id, saved.revision,
                payload=changed, source_fingerprint=saved.source_fingerprint,
            )
        history = client.get(url + "/history", params={"character_id": CHARACTER_ID}).json()["runs"]
        item = next(item for item in history if item["run_id"] == source["run_id"])
        assert (item["provider"], item["model"]) == (source["provider"], source["model"])
        assert item["source_fingerprint"] == source["source_fingerprint"]

        reuse = _request_payload(
            authoring_draft_id=current.draft_id,
            authoring_draft_revision=current.revision,
            reuse_core_from_run_id=source["run_id"],
        )
        mismatch = client.post(url, json={**reuse, "brief": BRIEF + " Different requirements."})
        assert mismatch.status_code == 409
        assert len(provider.requests) == 2

        started = client.post(url, json=reuse)
        assert started.status_code == 202, started.text
        result = _poll(client, started.json()["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        assert result["max_provider_calls"] == 1
        assert result["core_proposal"] == source["core_proposal"]
        assert result["input_authoring_draft"]["revision"] == current.revision
        assert len(provider.requests) == 3
        audit = next(a for a in result["audits"] if a.get("attempt_kind") == "REUSED_CORE_CONCEPT")
        assert audit["source_run_id"] == source["run_id"]
        assert audit["source_context_digest"] != audit["target_context_digest"]
        with PersistenceUnitOfWork(service.database_path) as unit:
            original = unit.combat_skillkit_generation_runs.get(source["run_id"])
            assert original.revision == source["revision"]
            assert unit.combat_skillkit_drafts.get(current.draft_id).revision == current.revision


def test_reference_corpus_selection_changes_with_the_design_question(tmp_path) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    creative_context = {
        "sources": {
            "character_profile": {"facts": {}},
        },
    }
    base_kit = {"combat_identity": {}}

    try:
        resource_design = service._design_first_reference_context(
            SimpleNamespace(brief="focus resource empowered burst", base_kit=base_kit),
            creative_context,
        )
        team_support_design = service._design_first_reference_context(
            SimpleNamespace(brief="staff support healing assist", base_kit=base_kit),
            creative_context,
        )

        assert resource_design["status"] == "SELECTED"
        assert [item["reference_id"] for item in resource_design["records"]] == [
            "test-game-alpha:test-character-complete"
        ]
        assert resource_design["records"][0]["one_documented_example"]["kind"] == "team_effect_contrast"
        assert "不作为优质协作机制范本" in resource_design["records"][0]["why_study"]
        assert team_support_design["status"] == "NO_RELEVANT_EVIDENCE"
        assert team_support_design["records"] == []
        assert resource_design["authority"] == "INSPIRATION_ONLY_NOT_CANON"
    finally:
        service.shutdown()


def test_design_first_draft_projection_is_prose_only() -> None:
    projected = combat_designer_module._design_first_draft_reference(
        {
            "character_name": "测试角色",
            "creative_brief": "用户明确确认的原设计内容。",
            "combat_identity": {"team_role": "main_dps"},
            "skills": {
                "q": {
                    "name": "折返",
                    "description": "在折返点留下可以被队友利用的路径。",
                    "trigger": "纸牌命中目标后",
                    "actions": ["创建折返点"],
                    "typed_mechanic": {"machine_event": "must_not_be_sent"},
                },
            },
            "mechanism_notes": ["用户确认的保留决定"],
            "typed_states": [{"machine_event": "must_not_be_sent"}],
            "typed_mechanic_program": {"machine_event": "must_not_be_sent"},
            "numeric": {"target": "machine_only"},
        },
        current_brief="此前任务的不同简报。",
    )
    assert projected["skills"]["q"]["description"] == "在折返点留下可以被队友利用的路径。"
    assert projected["mechanism_notes"] == ["用户确认的保留决定"]
    assert "typed_mechanic_program" not in projected
    assert "typed_states" not in projected
    assert "numeric" not in projected
    assert "typed_mechanic_program" not in json.dumps(projected, ensure_ascii=False)
    assert "must_not_be_sent" not in json.dumps(projected, ensure_ascii=False)


def test_design_first_prompt_accepts_an_empty_reference_set(monkeypatch, tmp_path) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    creative_context = {
        "sources": {},
        "authority_boundaries": {"reference_corpus": "INSPIRATION_ONLY_NOT_CANON"},
    }
    monkeypatch.setattr(
        service,
        "_character_creative_context",
        lambda _run, **_kwargs: creative_context,
    )
    monkeypatch.setattr(
        service,
        "_design_first_reference_context",
        lambda _run, _context: {
            "status": "NO_RELEVANT_EVIDENCE",
            "authority": "INSPIRATION_ONLY_NOT_CANON",
            "records": [],
        },
    )
    run = SimpleNamespace(
        run_id="design-first-empty-reference",
        character_id=CHARACTER_ID,
        brief="全新设计一套轻量机制。",
        source_fingerprint="a" * 64,
        base_kit={"display_name": "合成角色", "combat_identity": {}},
        character_context={},
        audits=[],
        core_proposal=_concept_payload(),
        scope=[
            "all",
            combat_designer_module._PRODUCT_WORKBENCH_SCOPE,
            combat_designer_module._V6_DESIGN_FIRST_SCOPE,
        ],
        pipeline_version=6,
    )
    try:
        prompt = service._build_design_first_prompt(run)
        assert prompt.authoring_payload["reference_design_methods"]["records"] == []
        assert prompt.authoring_payload["reference_design_methods"]["status"] == "NO_RELEVANT_EVIDENCE"
        assert prompt.response_format == COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1
    finally:
        service.shutdown()


def test_acceptance_updates_only_existing_draft_after_explicit_review(tmp_path, monkeypatch) -> None:
    markdown = _skills_markdown("技能策划方案", "资源路径和时序完整。")
    local_brief = "仅重新设计Support；保留已经确认的Q折返点机制和其他未指定技能。"
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    draft = CombatAuthoringDraftV1(
        run_id="existing-design-first-draft",
        character_name="合成突击手",
        creative_brief=local_brief,
        combat_identity={},
        skills={
            "q": AuthoringDraftSkill(
                name="回环",
                description="在折返点留下可以被后续技能利用的路径。",
                trigger="主动启动后创建折返点。",
                actions=["沿路径返回并保留团队协作入口。"],
            ),
        },
        mechanism_notes=["用户明确确认保留Q的折返点操作。"],
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft_record = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )

    try:
        app = create_app(database_path=service.database_path, combat_designer_service=service)
        with TestClient(app) as client:
            start_response = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(
                    brief=local_brief,
                    authoring_draft_id=draft_record.draft_id,
                    authoring_draft_revision=draft_record.revision,
                ),
            )
            assert start_response.status_code == 202, start_response.text
            run_id = start_response.json()["run_id"]
            completed = _poll(client, run_id)
            assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
            assert completed["skill_proposal"]["body"] == markdown
            system_message = next(
                message["content"]
                for message in provider.requests[1]["messages"]
                if message["role"] == "system"
            )
            user_payload = json.loads(provider.requests[1]["messages"][-1]["content"])
            draft_reference = user_payload["character_creative_context"]["sources"]["current_draft"]["content"]
            assert "局部修改必须保留明确确认且不在修改范围内的内容" in system_message
            assert "回环" == draft_reference["skills"]["q"]["name"]
            assert draft_reference["skills"]["q"]["description"] == "在折返点留下可以被后续技能利用的路径。"
            assert "typed_mechanic_program" not in json.dumps(draft_reference, ensure_ascii=False)
            assert "仅重新设计Support" in user_payload["brief"]

            with PersistenceUnitOfWork(service.database_path) as unit:
                before_review = unit.combat_skillkit_drafts.get(draft_record.draft_id)
            assert before_review.revision == 1
            assert before_review.payload["creative_brief"] == local_brief

            edited_markdown = markdown + "\n### 策划人工修改\n\n保留操作风险。\n"
            accept_response = client.post(
                f"/api/combat-designer/ai/generation-runs/{run_id}/design-first-review",
                json={
                    "action": "accept",
                    "draft_id": draft_record.draft_id,
                    "expected_revision": draft_record.revision,
                    "markdown": edited_markdown,
                },
            )
            assert accept_response.status_code == 200, accept_response.text
            accepted = accept_response.json()
            assert accepted["generation_run"]["skill_proposal"]["design_status"] == "CONFIRMED"
            assert accepted["generation_run"]["skill_proposal"]["engineering_status"] == "NOT_ENGINEERED"
            assert accepted["generation_run"]["final_kit"] is None
            assert accepted["authoring_draft"]["revision"] == 2

            with PersistenceUnitOfWork(service.database_path) as unit:
                after_review = unit.combat_skillkit_drafts.get(draft_record.draft_id)
            assert after_review.revision == 2
            assert after_review.payload["creative_brief"] == local_brief
            assert after_review.payload["design_first_plan"]["source_run_id"] == run_id
            assert after_review.payload["design_first_plan"]["source_fingerprint"] == completed["source_fingerprint"]
            assert after_review.payload["design_first_plan"]["original_markdown"] == markdown
            assert after_review.payload["design_first_plan"]["reviewed_markdown"] == edited_markdown
            assert after_review.payload["skills"]["q"]["name"] == "回环"
            assert after_review.payload["skills"]["q"]["description"] == "在折返点留下可以被后续技能利用的路径。"
            assert after_review.payload["typed_mechanic_program"] is None
            assert accepted["generation_run"]["skill_proposal"]["body"] == markdown
            assert accepted["generation_run"]["skill_proposal"]["reviewed_markdown"] == edited_markdown
            assert accepted["generation_run"]["stage_status"]["compile"] == "NOT_STARTED"
            assert accepted["authoring_draft"]["linked_generation_run"]["run_id"] == run_id

            # The draft ID predates its plan Run. A registry version change
            # must compare that plan's actual snapshot on GET and rename alike.
            character = _adapter.get_character(CHARACTER_ID)
            changed = replace(character, source_fingerprint="another-registry-version")
            monkeypatch.setattr(_adapter, "get_character", lambda character_id: changed)
            url = f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}"
            reopened = client.get(url).json()
            source = reopened["source_compatibility"]
            assert source["status"] == "SOURCE_VERSION_CHANGED"
            assert source["changed_fields"] == []
            assert source["run_source_fingerprint"] == completed["source_fingerprint"]
            renamed = client.patch(f"{url}/name", json={"expected_revision": 2, "display_name": "新方案名称"})
            assert renamed.status_code == 200, renamed.text
            assert renamed.json()["source_compatibility"] == source
            assert client.get(url).json()["source_compatibility"] == source
    finally:
        service.shutdown()


def test_design_first_plan_edits_share_revision_history_and_preserve_noops(tmp_path) -> None:
    original_markdown = _skills_markdown("原始策划", "模型生成的原文。")
    first_review = original_markdown + "\n### 首次审核修改\n\n保留战术选择。\n"
    second_review = first_review + "\n### 继续编辑\n\n补充状态窗口。\n"
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (original_markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    blank = CombatAuthoringDraftV1(
        run_id="versioned-design-first-draft",
        character_name="合成突击手",
        creative_brief=BRIEF,
        combat_identity={},
        skills={},
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        created = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            blank.schema_version,
            prepared["source_fingerprint"],
            blank.model_dump(mode="json"),
        )

    try:
        app = create_app(database_path=service.database_path, combat_designer_service=service)
        with TestClient(app) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(
                    authoring_draft_id=created.draft_id,
                    authoring_draft_revision=created.revision,
                ),
            )
            assert started.status_code == 202, started.text
            completed = _poll(client, started.json()["run_id"])
            assert completed["status"] == "SUCCEEDED", completed.get("error")
            history_response = client.get(
                "/api/combat-designer/ai/generation-runs/history",
                params={"character_id": CHARACTER_ID},
            )
            assert history_response.status_code == 200, history_response.text
            history_item = next(
                item for item in history_response.json()["runs"]
                if item["run_id"] == completed["run_id"]
            )
            assert history_item["source_draft_id"] == created.draft_id
            assert history_item["source_draft_revision"] == created.revision

            accepted = client.post(
                f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-review",
                json={
                    "action": "accept",
                    "draft_id": created.draft_id,
                    "expected_revision": created.revision,
                    "markdown": first_review,
                },
            )
            assert accepted.status_code == 200, accepted.text
            saved = accepted.json()["authoring_draft"]
            assert saved["revision"] == 2
            assert saved["draft"]["design_first_plan"]["draft_revision"] == 2
            assert saved["draft"]["design_first_plan_history"] == []

            current = client.get(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}"
            ).json()
            edited_plan = current["draft"]
            edited_plan["design_first_plan"]["reviewed_markdown"] = second_review
            plan_edit = client.put(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}",
                json={"expected_revision": current["revision"], "draft": edited_plan},
            )
            assert plan_edit.status_code == 200, plan_edit.text
            second_saved = plan_edit.json()
            assert second_saved["revision"] == 3
            assert second_saved["draft"]["design_first_plan"]["draft_revision"] == 3
            assert second_saved["draft"]["design_first_plan"]["original_markdown"] == original_markdown
            assert len(second_saved["draft"]["design_first_plan_history"]) == 1
            archived_first = second_saved["draft"]["design_first_plan_history"][0]
            assert archived_first["reviewed_markdown"] == first_review
            assert archived_first["original_markdown"] == original_markdown
            assert archived_first["source_run_id"] == completed["run_id"]
            assert archived_first["draft_revision"] == 2

            tampered_history = json.loads(json.dumps(second_saved["draft"], ensure_ascii=False))
            tampered_history["design_first_plan_history"][0]["reviewed_markdown"] = "客户端改写的历史版本"
            history_tamper_response = client.put(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}",
                json={"expected_revision": second_saved["revision"], "draft": tampered_history},
            )
            assert history_tamper_response.status_code == 422
            unchanged_after_tamper = client.get(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}"
            ).json()
            assert unchanged_after_tamper["revision"] == second_saved["revision"]
            assert unchanged_after_tamper["draft"]["design_first_plan_history"][0]["reviewed_markdown"] == first_review

            no_op_body = second_saved["draft"]
            no_op_response = client.put(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}",
                json={"expected_revision": second_saved["revision"], "draft": no_op_body},
            )
            assert no_op_response.status_code == 200, no_op_response.text
            no_op_saved = no_op_response.json()
            assert no_op_saved["revision"] == 4
            assert len(no_op_saved["draft"]["design_first_plan_history"]) == 1
            assert no_op_saved["draft"]["design_first_plan"]["draft_revision"] == 3
            assert no_op_saved["draft"]["design_first_plan"]["saved_at"] == second_saved["draft"]["design_first_plan"]["saved_at"]

            ordinary_edit = no_op_saved["draft"]
            ordinary_edit["creative_brief"] = "仅修改非策划字段。"
            ordinary_response = client.put(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}",
                json={"expected_revision": no_op_saved["revision"], "draft": ordinary_edit},
            )
            assert ordinary_response.status_code == 200, ordinary_response.text
            ordinary_saved = ordinary_response.json()
            assert len(ordinary_saved["draft"]["design_first_plan_history"]) == 1
            assert ordinary_saved["draft"]["design_first_plan"]["draft_revision"] == 3

            stale_write = client.put(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}",
                json={"expected_revision": 3, "draft": ordinary_saved["draft"]},
            )
            assert stale_write.status_code == 409

            copied = client.post(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}/copy",
                json={"expected_revision": ordinary_saved["revision"], "display_name": "隔离副本"},
            )
            assert copied.status_code == 201, copied.text
            copied_record = copied.json()
            assert copied_record["revision"] == 1
            assert copied_record["draft"]["design_first_plan"]["draft_revision"] == 1
            assert copied_record["draft"]["design_first_plan_history"] == ordinary_saved["draft"]["design_first_plan_history"]

            copied_edit = copied_record["draft"]
            copied_edit["design_first_plan"]["reviewed_markdown"] += "\n副本专属修改。\n"
            copied_update = client.put(
                f"/api/combat-designer/authoring-drafts/{copied_record['draft_id']}",
                json={"expected_revision": copied_record["revision"], "draft": copied_edit},
            )
            assert copied_update.status_code == 200, copied_update.text
            original_after_copy = client.get(
                f"/api/combat-designer/authoring-drafts/{created.draft_id}"
            ).json()
            assert original_after_copy["draft"]["design_first_plan"]["reviewed_markdown"] == second_review
            assert len(original_after_copy["draft"]["design_first_plan_history"]) == 1
    finally:
        service.shutdown()


def test_design_first_binds_selected_draft_when_the_brief_is_unsaved(tmp_path) -> None:
    """The run binds the exact Draft snapshot while keeping its new Brief separate."""

    markdown = _skills_markdown("未保存要求对应的策划方案", "保存时仍需来源修订保护。")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    draft = CombatAuthoringDraftV1(
        run_id="unsaved-brief-source",
        character_name="合成突击手",
        creative_brief="草稿内已经保存的旧要求。",
        combat_identity={},
        skills={},
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft_record = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )

    unsaved_brief = "尚未保存到草稿的新要求。"
    try:
        started = service.start_ai_generation(_request_payload(
            brief=unsaved_brief,
            authoring_draft_id=draft_record.draft_id,
            authoring_draft_revision=draft_record.revision,
        ))
        completed = service.get_ai_generation_run(started["run_id"])
        deadline = time.monotonic() + 10
        while completed["status"] in {"QUEUED", "RUNNING"} and time.monotonic() < deadline:
            time.sleep(0.02)
            completed = service.get_ai_generation_run(started["run_id"])

        assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
        assert completed["brief"] == unsaved_brief
        assert completed["input_authoring_draft"]["draft_id"] == draft_record.draft_id
        assert completed["input_authoring_draft"]["revision"] == draft_record.revision
        with PersistenceUnitOfWork(service.database_path) as unit:
            unchanged = unit.combat_skillkit_drafts.get(draft_record.draft_id)
        assert unchanged.payload["creative_brief"] == draft.creative_brief
        assert unchanged.revision == draft_record.revision
    finally:
        service.shutdown()


def test_unbound_historical_design_first_requires_explicit_target_confirmation(tmp_path) -> None:
    markdown = _skills_markdown("无来源草稿绑定的历史策划", "只能在用户明确选择后保存。")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    draft = CombatAuthoringDraftV1(
        run_id="explicit-unbound-source",
        character_name="合成突击手",
        creative_brief="目标草稿要求。",
        combat_identity={},
        skills={},
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft_record = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    try:
        with TestClient(app) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(),
            )
            completed = _poll(client, started.json()["run_id"])
            assert completed["status"] == "SUCCEEDED"
            assert completed["input_authoring_draft"] is None

            review_url = f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-review"
            rejected_implicit_link = client.post(review_url, json={
                "action": "accept",
                "draft_id": draft_record.draft_id,
                "expected_revision": draft_record.revision,
                "markdown": markdown,
            })
            assert rejected_implicit_link.status_code == 409
            with PersistenceUnitOfWork(service.database_path) as unit:
                unchanged = unit.combat_skillkit_drafts.get(draft_record.draft_id)
            assert unchanged.revision == draft_record.revision
            assert unchanged.payload == draft.model_dump(mode="json")

            accepted = client.post(review_url, json={
                "action": "accept",
                "draft_id": draft_record.draft_id,
                "expected_revision": draft_record.revision,
                "confirm_unbound_source": True,
                "markdown": markdown,
            })
            assert accepted.status_code == 200, accepted.text
            saved = client.get(f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}").json()
            assert saved["draft"]["creative_brief"] == "目标草稿要求。"
            assert saved["draft"]["design_first_plan"]["source_run_id"] == completed["run_id"]
            assert saved["linked_generation_run"]["run_id"] == completed["run_id"]
    finally:
        service.shutdown()


def test_design_first_draft_revision_conflict_blocks_current_save_but_allows_new_copy(tmp_path) -> None:
    markdown = _skills_markdown("绑定旧修订的方案", "不可覆盖新版本。")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    draft = CombatAuthoringDraftV1(
        run_id="revision-conflict-source",
        character_name="合成突击手",
        creative_brief=BRIEF,
        combat_identity={},
        skills={},
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        source = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    try:
        with TestClient(app) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(
                    authoring_draft_id=source.draft_id,
                    authoring_draft_revision=source.revision,
                ),
            )
            completed = _poll(client, started.json()["run_id"])
            with PersistenceUnitOfWork(service.database_path) as unit:
                changed_payload = dict(unit.combat_skillkit_drafts.get(source.draft_id).payload)
                changed_payload["display_name"] = "并发更新后的名称"
                unit.combat_skillkit_drafts.update(
                    source.draft_id,
                    source.revision,
                    payload=changed_payload,
                    source_fingerprint=source.source_fingerprint,
                )
            current = client.get(f"/api/combat-designer/authoring-drafts/{source.draft_id}").json()
            assert current["revision"] == source.revision + 1

            current_save = client.post(
                f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-review",
                json={
                    "action": "accept",
                    "draft_id": source.draft_id,
                    "expected_revision": current["revision"],
                    "markdown": markdown,
                },
            )
            assert current_save.status_code == 409
            assert "本次策划所依据的 Draft 修订已变化" in current_save.text
            unchanged = client.get(f"/api/combat-designer/authoring-drafts/{source.draft_id}").json()
            assert unchanged["draft"]["display_name"] == "并发更新后的名称"
            assert unchanged["draft"].get("design_first_plan") is None

            saved_as_new = client.post(
                f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-review",
                json={"action": "accept", "save_as_new": True, "markdown": markdown},
            )
            assert saved_as_new.status_code == 200, saved_as_new.text
            assert saved_as_new.json()["authoring_draft"]["draft"]["design_first_plan"]["source_run_id"] == completed["run_id"]
    finally:
        service.shutdown()


def test_rejecting_design_first_proposal_does_not_change_draft(tmp_path) -> None:
    markdown = _skills_markdown("待审核方案", "保留原始文本。")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (_skills_markdown("第二次策划", "按用户反馈重新创作。"), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    draft = CombatAuthoringDraftV1(
        run_id="reject-design-first-draft",
        character_name="合成突击手",
        creative_brief=BRIEF,
        combat_identity={},
        skills={},
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft_record = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )

    try:
        started = service.start_ai_generation(_request_payload())
        deadline = time.monotonic() + 10
        completed = service.get_ai_generation_run(started["run_id"])
        while completed["status"] in {"QUEUED", "RUNNING"} and time.monotonic() < deadline:
            time.sleep(0.02)
            completed = service.get_ai_generation_run(started["run_id"])
        assert completed["status"] == "SUCCEEDED", json.dumps(
            completed.get("error"), ensure_ascii=False
        )
        rejected = service.review_design_first_generation_run(
            started["run_id"],
            {
                "action": "reject",
                "feedback": "命名过于口语化；角色表达应从战斗判断和队友互动体现，不要靠反复插科打诨。",
            },
        )
        exposed_feedback = next(
            audit for audit in rejected["generation_run"]["audits"]
            if audit.get("stage") == "design_first_review"
        )
        assert exposed_feedback["user_feedback"].startswith("命名过于口语化")
        assert "api_key" not in exposed_feedback

        rejected_run = service._load_generation_run(started["run_id"])
        with PersistenceUnitOfWork(service.database_path) as unit:
            unit.combat_skillkit_generation_runs.update(
                rejected_run.run_id,
                expected_revision=rejected_run.revision,
                audits=[
                    *rejected_run.audits,
                    {
                        "stage": "authoring_name",
                        "target_type": "skill_group",
                        "preference": "含蓄、有审美，但不堆砌生僻词",
                        "style_theme": "具体意象优先，不限定典故来源",
                        "rejected_names": {"skill_group": ["太俏皮的整句口语"]},
                    },
                ],
            )

        next_request = service.start_ai_generation(
            _request_payload(brief=f"{BRIEF} 本次依据已记录的人物表达反馈重新设计。")
        )
        next_run = service.get_ai_generation_run(next_request["run_id"])
        deadline = time.monotonic() + 10
        while next_run["status"] in {"QUEUED", "RUNNING"} and time.monotonic() < deadline:
            time.sleep(0.02)
            next_run = service.get_ai_generation_run(next_request["run_id"])
        assert next_run["status"] == "SUCCEEDED", json.dumps(
            next_run.get("error"), ensure_ascii=False
        )
        second_stage_request = provider.requests[3]
        second_user_payload = json.loads(second_stage_request["messages"][-1]["content"])
        feedback_items = second_user_payload["task_scoped_user_feedback"]["items"]
        rejection_item = next(
            item for item in feedback_items if item["kind"] == "EXPLICIT_DESIGN_REJECTION_FEEDBACK"
        )
        naming_item = next(
            item for item in feedback_items if item["kind"] == "USER_SKILL_NAMING_FEEDBACK"
        )
        assert "命名过于口语化" in rejection_item["text"]
        assert "含蓄、有审美" in naming_item["preference"]
        assert naming_item["explicitly_rejected_names"] == ["太俏皮的整句口语"]
        assert second_user_payload["task_scoped_user_feedback"]["authority"] == "USER_FEEDBACK_NOT_CANON"
        assert len(provider.requests) == 4

        other_character_feedback = service._design_first_feedback_context(
            SimpleNamespace(run_id="next-run-other-character", character_id="another_character")
        )
        assert other_character_feedback["status"] == "NO_PERSISTED_FEEDBACK"
        assert other_character_feedback["items"] == []

        with PersistenceUnitOfWork(service.database_path) as unit:
            unchanged = unit.combat_skillkit_drafts.get(draft_record.draft_id)
        persisted_rejection = next(
            audit
            for audit in rejected_run.audits
            if audit.get("stage") == "design_first_review"
        )
        assert persisted_rejection["user_feedback"].startswith("命名过于口语化")
        assert rejected["generation_run"]["skill_proposal"]["design_status"] == "REJECTED"
        assert rejected["authoring_draft"] is None
        assert unchanged.revision == draft_record.revision
        assert unchanged.payload == draft_record.payload

        no_feedback_rejection = service.review_design_first_generation_run(
            next_request["run_id"],
            {"action": "reject"},
        )
        no_feedback_audit = next(
            audit for audit in no_feedback_rejection["generation_run"]["audits"]
            if audit.get("stage") == "design_first_review"
        )
        assert "user_feedback" not in no_feedback_audit

        with TestClient(create_app(
            database_path=service.database_path,
            combat_designer_service=service,
        )) as client:
            get_response = client.get(
                f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
            )
            assert get_response.status_code == 200, get_response.text
            api_run = get_response.json()
        api_feedback = next(
            audit for audit in api_run["audits"]
            if audit.get("stage") == "design_first_review"
        )
        assert api_feedback["user_feedback"].startswith("命名过于口语化")
        assert "provider_credentials" not in json.dumps(api_run, ensure_ascii=False)
    finally:
        service.shutdown()


def test_design_first_can_be_saved_as_a_new_draft_without_losing_run_history(tmp_path) -> None:
    markdown = _skills_markdown("独立方案", "完整策划文本保持原样。")
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    try:
        with TestClient(app) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(),
            )
            assert started.status_code == 202, started.text
            completed = _poll(client, started.json()["run_id"])
            assert completed["status"] == "SUCCEEDED"

            accepted = client.post(
                f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-review",
                json={"action": "accept", "save_as_new": True, "markdown": markdown},
            )
            assert accepted.status_code == 200, accepted.text
            result = accepted.json()
            saved = result["authoring_draft"]
            assert saved is not None
            assert saved["draft"]["skills"] == {}
            assert saved["draft"]["core_concept"] == completed["core_proposal"]
            assert saved["draft"]["run_id"] == completed["run_id"]
            assert saved["draft"]["creative_brief"] == BRIEF
            assert saved["draft"]["design_first_plan"]["original_markdown"] == markdown
            assert saved["draft"]["design_first_plan"]["reviewed_markdown"] == markdown
            assert saved["linked_generation_run"]["run_id"] == completed["run_id"]
            assert result["generation_run"]["skill_proposal"]["reviewed_markdown"] == markdown
            review_audit = next(
                item for item in reversed(result["generation_run"]["audits"])
                if item.get("stage") == "design_first_review"
            )
            assert review_audit["saved_as_new"] is True
            assert review_audit["draft_id"] == saved["draft_id"]

            copied_response = client.post(
                f"/api/combat-designer/authoring-drafts/{saved['draft_id']}/copy",
                json={"expected_revision": saved["revision"], "display_name": "策划方案副本"},
            )
            assert copied_response.status_code == 201, copied_response.text
            copied = copied_response.json()
            assert copied["draft"]["design_first_plan"] == {
                **saved["draft"]["design_first_plan"],
                "draft_revision": copied["revision"],
            }
            assert copied["linked_generation_run"]["run_id"] == completed["run_id"]
            forged_original = dict(copied["draft"])
            forged_original["design_first_plan"] = {
                **forged_original["design_first_plan"],
                "original_markdown": "# 被改写的模型原始响应",
            }
            rejected_original_edit = client.put(
                f"/api/combat-designer/authoring-drafts/{copied['draft_id']}",
                json={"expected_revision": copied["revision"], "draft": forged_original},
            )
            assert rejected_original_edit.status_code == 422
            copied_payload = dict(copied["draft"])
            copied_payload["design_first_plan"] = {
                **copied_payload["design_first_plan"],
                "reviewed_markdown": markdown + "\n仅修改副本。\n",
            }
            copied_update = client.put(
                f"/api/combat-designer/authoring-drafts/{copied['draft_id']}",
                json={"expected_revision": copied["revision"], "draft": copied_payload},
            )
            assert copied_update.status_code == 200, copied_update.text
            assert "仅修改副本" in copied_update.json()["draft"]["design_first_plan"]["reviewed_markdown"]
            original_after_copy = client.get(f"/api/combat-designer/authoring-drafts/{saved['draft_id']}")
            assert original_after_copy.json()["draft"]["design_first_plan"]["reviewed_markdown"] == markdown

            history = client.get(
                "/api/combat-designer/ai/generation-runs/history",
                params={"character_id": CHARACTER_ID},
            )
            assert history.status_code == 200, history.text
            history_run = next(item for item in history.json()["runs"] if item["run_id"] == completed["run_id"])
            assert history_run["stage_a_ready"] is True
            assert history_run["core_summary"]
            assert history_run["design_status"] == "CONFIRMED"
            assert history_run["saved_draft_id"] == saved["draft_id"]
            assert history_run["saved_draft_exists"] is True

            deleted = client.request(
                "DELETE",
                f"/api/combat-designer/authoring-drafts/{saved['draft_id']}",
                json={"expected_revision": saved["revision"]},
            )
            assert deleted.status_code == 200, deleted.text
            assert client.get(f"/api/combat-designer/ai/generation-runs/{completed['run_id']}").status_code == 200
            deleted_history = client.get(
                "/api/combat-designer/ai/generation-runs/history",
                params={"character_id": CHARACTER_ID},
            )
            deleted_item = next(item for item in deleted_history.json()["runs"] if item["run_id"] == completed["run_id"])
            assert deleted_item["saved_draft_id"] == saved["draft_id"]
            assert deleted_item["saved_draft_exists"] is False
    finally:
        service.shutdown()


def test_design_first_proposal_can_be_minimally_revised_while_preserving_original_body(tmp_path) -> None:
    initial_markdown = _skills_markdown("初版策划", "长按 E 清空全部层数。")
    revised_markdown = _skills_markdown("局部修订策划", "长按 E 改为固定消耗 2 层，其余未点名段落保持不变。")
    invalid_markdown = "# 缺失必要技能章节\n仅写了核心玩法。"
    provider = FakeProvider([
        (json.dumps(_concept_payload(), ensure_ascii=False), "stop"),
        (initial_markdown, "stop"),
        (revised_markdown, "stop"),
        (invalid_markdown, "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    try:
        with TestClient(app) as client:
            started = client.post(
                "/api/combat-designer/ai/generation-runs",
                json=_request_payload(),
            )
            assert started.status_code == 202, started.text
            completed = _poll(client, started.json()["run_id"])
            assert completed["status"] == "SUCCEEDED"

            revise_url = f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-revise"
            assert client.post(revise_url, json={"feedback": "   "}).status_code == 422

            revised = client.post(
                revise_url,
                json={
                    "feedback": "1. 把长按 E 改成固定消耗 2 层，不再清空全部层数。",
                    "current_markdown": initial_markdown,
                    "expected_revision": completed["revision"],
                },
            )
            assert revised.status_code == 200, revised.text
            revised_body = revised.json()
            assert revised_body["revised_markdown"] == revised_markdown
            updated_run = revised_body["generation_run"]
            assert updated_run["skill_proposal"]["body"] == initial_markdown
            assert updated_run["skill_proposal"]["reviewed_markdown"] == revised_markdown
            assert updated_run["revision"] > completed["revision"]
            outbound = json.loads(provider.requests[2]["messages"][-1]["content"])
            assert outbound["current_markdown"] == initial_markdown
            assert "固定消耗 2 层" in outbound["revision_feedback"]

            stale = client.post(
                revise_url,
                json={
                    "feedback": "过期版本请求",
                    "expected_revision": completed["revision"],
                },
            )
            assert stale.status_code == 409

            invalid = client.post(
                revise_url,
                json={
                    "feedback": "破坏章节结构测试",
                    "expected_revision": updated_run["revision"],
                },
            )
            assert invalid.status_code == 422
            after_invalid = client.get(f"/api/combat-designer/ai/generation-runs/{completed['run_id']}").json()
            assert after_invalid["skill_proposal"]["reviewed_markdown"] == revised_markdown

            saved = client.post(
                f"/api/combat-designer/ai/generation-runs/{completed['run_id']}/design-first-review",
                json={"action": "accept", "save_as_new": True, "markdown": revised_markdown},
            )
            assert saved.status_code == 200, saved.text
            plan = saved.json()["authoring_draft"]["draft"]["design_first_plan"]
            assert plan["original_markdown"] == initial_markdown
            assert plan["reviewed_markdown"] == revised_markdown
    finally:
        service.shutdown()


def test_design_first_full_character_design_disclaimers_v1_1_prompt_and_strict_negation(tmp_path) -> None:
    """FULL_CHARACTER_DESIGN tolerates non-growth disclaimers, carries V1.1 anchors, and rejects '严禁' conflicts upfront."""
    # 1. '严禁' in brief must conflict with FULL_CHARACTER_DESIGN before calling the provider.
    conflict_provider = FakeProvider([])
    conflict_service, _ = _service(tmp_path / "conflict", conflict_provider)
    try:
        with TestClient(create_app(database_path=conflict_service.database_path, combat_designer_service=conflict_service)) as client:
            rejected = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(
                brief="真昼全新设计。全文严禁在任何章节提及命座、突破或成长表。",
                deliverable_scope="FULL_CHARACTER_DESIGN",
            ))
        assert rejected.status_code == 422, rejected.text
        assert conflict_provider.requests == []
    finally:
        conflict_service.shutdown()

    # 2. Natural non-growth disclaimers in 核心玩法 and 数值设计 pass cleanly, and prompt carries V1.1 standards.
    markdown = (
        _skills_markdown("真昼完整设计").replace(
            "以投掷与回收制造节奏。",
            "以投掷与回收制造节奏。0命即可独立循环，不依赖命座支撑；命座效果详见下方独立章节。",
        )
        + _constellations_markdown()
        + "## 突破成长\n具体阶段沿用现有培养契约，效果待审核。\n"
        + "## 数值设计\n以下为不含命座倍率的常规技能基准区间，Q 冷却 18 秒。\n"
    )
    provider = FakeProvider([(markdown, "stop")])
    service, _ = _service(tmp_path / "full", provider)
    try:
        with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
            response = client.post("/api/combat-designer/ai/generation-runs", json=_request_payload(
                brief="真昼全新设计。包含技能、六命座、突破与数值参考。",
                deliverable_scope="FULL_CHARACTER_DESIGN",
            ))
            assert response.status_code == 202, response.text
            completed = _poll(client, response.json()["run_id"])
            assert completed["status"] == "SUCCEEDED", completed.get("error")
            assert completed["deliverable_scope"] == "FULL_CHARACTER_DESIGN"
        assert len(provider.requests) == 1
        system_prompt = provider.requests[0]["messages"][0]["content"]
        assert "交付范围强校验纪律" in system_prompt
        assert "全游戏数值基准 V1.1" in system_prompt
        assert "全游戏现代 C1–C6 命座基准 V1.1" in system_prompt
        assert provider.requests[0]["max_output_tokens"] == 12288
        assert 239 <= provider.requests[0]["timeout_seconds"] <= 240
    finally:
        service.shutdown()


@pytest.mark.parametrize(("duration", "suffix", "expected"), [
    ("2", "", []),
    ("3", "", ["response.markdown.mixed_constellation_growth"]),
    ("2", " C4：额外返还资源。", ["response.markdown.mixed_constellation_growth"]),
])
def test_numeric_section_may_repeat_an_exact_constellation_duration_as_fixed_reference(duration, suffix, expected):
    constellations = _constellations_markdown().replace(
        "### C2\n", "### C2\n命中后，本次标记窗口延长 2 秒。\n",
    )
    markdown = (
        _skills_markdown("完整方案") + constellations
        + "## 突破成长\n沿用既定培养规则。\n"
        + f"## 数值设计\n标记 6 秒、C2 延长 {duration} 秒等均为 FIXED 参数，不随等级成长。{suffix}\n"
    )
    assert design_scope.validate_deliverable(markdown, design_scope.DeliverableScope.FULL_CHARACTER_DESIGN) == expected


@pytest.mark.parametrize(("duration", "expected_http"), [(2, 200), (3, 409)])
def test_failed_design_first_artifact_can_return_to_human_review_without_provider(tmp_path, duration, expected_http):
    markdown = (
        _skills_markdown("完整方案")
        + _constellations_markdown().replace("### C2\n", "### C2\n命中后延长 2 秒。\n")
        + "## 突破成长\n沿用既定培养规则。\n"
        + f"## 数值设计\n标记 6 秒、C2 延长 {duration} 秒等均为 FIXED 参数。\n"
    )
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    try:
        record = _seed_aesthetic_source(service, markdown, rejected=True, scope=design_scope.DeliverableScope.FULL_CHARACTER_DESIGN)
        with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
            base = f"/api/combat-designer/ai/generation-runs/{record.run_id}"
            replayed = client.post(f"{base}/replay-stage", json={"stage": "skill_mechanics"})
            assert replayed.status_code == expected_http, replayed.text
            actual = client.get(base).json()
            if expected_http == 200:
                assert actual["status"] == "SUCCEEDED"
                assert actual["current_stage"] == "human_review"
                assert actual["skill_proposal"]["design_status"] == "PENDING_REVIEW"
                assert actual["skill_proposal"]["body"] == markdown
            else:
                assert actual["status"] == "FAILED"
                assert actual.get("skill_proposal") is None
        assert provider.requests == []
    finally:
        service.shutdown()


def _recovered_design_first_run(client, service, markdown):
    """Start human review by replaying a synthetic failed response without a provider."""
    failed = _seed_aesthetic_source(service, markdown, rejected=True)
    base = f"/api/combat-designer/ai/generation-runs/{failed.run_id}"
    replay = client.post(f"{base}/replay-stage", json={"stage": "skill_mechanics"})
    assert replay.status_code == 200, replay.text
    return base, client.get(base).json()


def test_design_first_stale_review_cannot_accept_or_reject_a_newer_revision(tmp_path):
    original = _skills_markdown("初稿")
    revised = _skills_markdown("新稿")
    provider = FakeProvider([(revised, "stop")])
    service, _ = _service(tmp_path, provider)
    try:
        with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
            base, initial = _recovered_design_first_run(client, service, original)
            revision = client.post(f"{base}/design-first-revise", json={"feedback": "调整标题。"})
            assert revision.status_code == 200, revision.text
            current = revision.json()["generation_run"]
            review_url = f"{base}/design-first-review"
            accept = {"action": "accept", "save_as_new": True, "markdown": original}
            for action in (accept, {"action": "reject"}):
                stale = client.post(review_url, json={**action, "expected_run_revision": initial["revision"]})
                assert stale.status_code == 409, stale.text
                assert stale.json()["error"]["code"] == "COMBAT_SKILLKIT_CONFLICT"
            for invalid in (True, "1", 0):
                bad = client.post(review_url, json={"action": "reject", "expected_run_revision": invalid})
                assert bad.status_code == 422, bad.text
            assert service.list_authoring_drafts_for_character(CHARACTER_ID) == []
            assert client.get(base).json()["revision"] == current["revision"]
            saved = client.post(review_url, json={
                **accept, "markdown": revised, "expected_run_revision": current["revision"],
            })
            assert saved.status_code == 200, saved.text
            assert saved.json()["authoring_draft"]["draft"]["design_first_plan"]["reviewed_markdown"] == revised
    finally:
        service.shutdown()


def test_design_first_changed_canon_blocks_revision_and_current_draft_acceptance(tmp_path, monkeypatch):
    from dataclasses import replace

    markdown = _skills_markdown("待审核")
    provider = FakeProvider([(markdown, "stop")])
    service, world = _service(tmp_path, provider)
    try:
        with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
            draft = service.create_authoring_draft({"character_id": CHARACTER_ID})
            base, run = _recovered_design_first_run(client, service, markdown)
            changed = replace(world.get_character(CHARACTER_ID), source_fingerprint="f" * 64)
            monkeypatch.setattr(world, "get_character", lambda character_id: changed)
            revision = client.post(f"{base}/design-first-revise", json={"feedback": "调整标题。"})
            assert revision.status_code == 409, revision.text
            assert provider.requests == []
            review = client.post(f"{base}/design-first-review", json={
                "action": "accept", "markdown": markdown, "expected_run_revision": run["revision"],
                "draft_id": draft["draft_id"], "expected_revision": draft["revision"],
                "confirm_unbound_source": True,
            })
            assert review.status_code == 409, review.text
            assert "Canon" in review.json()["error"]["message"]
            assert client.get(base).json()["revision"] == run["revision"]
            with PersistenceUnitOfWork(service.database_path) as unit:
                assert unit.combat_skillkit_drafts.get(draft["draft_id"]).revision == draft["revision"]
    finally:
        service.shutdown()


def test_design_first_invalid_review_paths_locate_violations_without_echoing_prose(tmp_path):
    markdown = _skills_markdown("待审核")
    invalid = markdown + "命座 C1：这段私有正文不能回显。\n"
    line = len(invalid.splitlines())
    provider = FakeProvider([(invalid, "stop")])
    service, _ = _service(tmp_path, provider)

    def assert_location(response, status, code):
        assert response.status_code == status, response.text
        error = response.json()["error"]
        assert error["code"] == code
        assert f"第 {line} 行" in error["message"]
        assert "联动与操作" in error["message"]
        assert "成长" in error["message"]
        assert "这段私有正文" not in response.text

    try:
        with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
            failed = _seed_aesthetic_source(service, invalid, rejected=True)
            replay_url = f"/api/combat-designer/ai/generation-runs/{failed.run_id}/replay-stage"
            replay = client.post(replay_url, json={"stage": "skill_mechanics"})
            assert_location(replay, 409, "COMBAT_SKILLKIT_CONFLICT")
            base, run = _recovered_design_first_run(client, service, markdown)
            revision = client.post(f"{base}/design-first-revise", json={"feedback": "修订技能。"})
            assert_location(revision, 422, "COMBAT_DESIGN_FIRST_REVISION_INVALID")
            assert revision.json()["error"]["details"]["field_paths"]
            review_url = f"{base}/design-first-review"
            review = {"action": "accept", "save_as_new": True, "expected_run_revision": run["revision"]}
            rejected = client.post(review_url, json={**review, "markdown": invalid})
            assert_location(rejected, 422, "COMBAT_DESIGN_REQUEST_INVALID")
            accepted = client.post(review_url, json={**review, "markdown": markdown})
            assert accepted.status_code == 200, accepted.text
            saved = accepted.json()["authoring_draft"]
            draft_url = f"/api/combat-designer/authoring-drafts/{saved['draft_id']}"
            saved["draft"]["design_first_plan"]["reviewed_markdown"] = invalid
            edit = client.put(draft_url, json={"draft": saved["draft"], "expected_revision": saved["revision"]})
            assert_location(edit, 422, "COMBAT_DESIGN_REQUEST_INVALID")
            unchanged = client.get(draft_url).json()
            assert unchanged["revision"] == saved["revision"]
            assert unchanged["draft"]["design_first_plan"]["reviewed_markdown"] == markdown
    finally:
        service.shutdown()


def test_design_first_infers_full_character_design_from_brief_and_allows_cross_refs() -> None:
    """Implicit scope inference handles comma-listed full briefs and FULL_CHARACTER_DESIGN tolerates natural cross-refs."""
    inferred = design_scope.resolve_deliverable_scope(
        "请为真昼进行全新全套角色战斗设计，按完整交付范围输出：核心玩法、被动、普攻、E、Q、Support、可选 R、联动与操作、六命座（C1–C6）、突破成长与数值设计。",
        None,
    )
    assert inferred is design_scope.DeliverableScope.FULL_CHARACTER_DESIGN

    markdown = (
        _skills_markdown("真昼完整设计")
        .replace("以投掷与回收制造节奏。", "以投掷与回收制造节奏。基础循环不依赖命座即可运转。")
        .replace("命中后在目标位置留下一张标记。", "突破敌方防线后命中留下一张标记。")
        + "## R\n投镰定影后按 R 瞬身收镰；本技能参与 C3 等级提升。\n"
        + _constellations_markdown()
        .replace("## 命座", "## 六命座（C1–C6）")
        .replace(CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R, design_scope.CONSTELLATION_3_FIXED_EFFECT_WITH_R)
        + "## 突破成长（阶段预览）\n具体阶段沿用现有培养契约，效果待审核。\n"
        + "## 数值设计（V1.1 基准）\n技能 Lv1→12 成长 ×1.898，Lv12→15（C3 +3）成长 ×1.191。\n"
    )
    assert design_scope.validate_deliverable(markdown, design_scope.DeliverableScope.FULL_CHARACTER_DESIGN) == []
