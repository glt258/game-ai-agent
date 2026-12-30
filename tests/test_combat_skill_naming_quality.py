"""Contract tests, not evidence that a Fake Provider has artistic judgement."""

import copy
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _name_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2

from character_intelligence.combat_skillkit_creative_ir import extract_authoring_draft
from web.app import create_app
from web.errors import WebApplicationError
from web.services.combat_designer import (
    _authoring_name_diversity_warnings,
    _authoring_name_targets,
    _pending_authoring_name_proposals,
    _sanitize_authoring_name_proposal,
)
from web.services.combat_world import LocalCombatWorldAdapter


def test_legacy_names_keep_advisory_checks_without_rewriting_history():
    response = _name_response("skill", "e", ["e"], "")
    names = ["狡黠回旋·采样截取", "街声回旋·提前收拍", "回旋拾音·末尽节拍", "嘲讽回旋·截拍重掷"]
    template = response["items"][0]["candidates"][0]
    response["items"][0]["candidates"] = [{**template, "name": name} for name in names]
    hard_errors = []
    proposal, warnings = _sanitize_authoring_name_proposal(
        response,
        target_type="skill",
        target_id="e",
        expected_targets=[{"target_id": "e"}],
        draft=extract_authoring_draft(_authoring_response(), "synthetic-naming"),
        hard_errors=hard_errors,
    )
    assert [candidate.name for candidate in proposal.items[0].candidates] == names
    assert hard_errors == []
    assert any("分隔形式" in warning for warning in warnings)
    assert any("重复词片段" in warning for warning in warnings)


@pytest.mark.parametrize("names", [["借过", "燕返", "Encore"], ["昼·夜", "请慢用", "返"], ["回旋", "回旋镖", "晚安", "借过", "Encore"]])
def test_varied_forms_and_one_legitimate_compound_are_not_penalized(names):
    assert _authoring_name_diversity_warnings(names) == []


def test_saved_legacy_candidate_patterns_are_observed_without_mutating_audits():
    response = _name_response("skill", "e", ["e"], "回旋·")
    for candidate, name in zip(response["items"][0]["candidates"], ["回旋·借风", "回旋·返场", "回旋·拾光"], strict=True):
        candidate["name"] = name
    audit = {"stage": "authoring_name", "attempt_state": "COMPLETED", "outcome": "SUCCEEDED", "expected_revision": 1, "proposal_payload": response, "target_type": "skill", "target_id": "e"}
    audits = [audit]
    before = copy.deepcopy(audits)
    restored = _pending_authoring_name_proposals(audits, {"revision": 1})[0]
    assert restored["hard_errors"] == []
    assert any("分隔形式" in warning for warning in restored["validation_warnings"])
    assert restored["eligibility_status"] == "AVAILABLE"
    assert all(candidate["eligibility"] == "AVAILABLE" for candidate in restored["proposal"]["items"][0]["candidates"])
    assert [candidate["name"] for candidate in restored["proposal"]["items"][0]["candidates"]] == [candidate["name"] for candidate in response["items"][0]["candidates"]]
    assert audits == before


@pytest.mark.parametrize("slot", ["basic_attack", "passive", "e", "q", "support", "r"])
def test_names_only_contract_covers_every_defined_skill_slot(slot):
    payload = _authoring_response()
    payload["skills"]["r"] = _mechanics_v2(has_r=True).model_dump(mode="json")["skills"]["r"]
    draft = extract_authoring_draft(payload, "synthetic-all-slots")
    before = draft.model_dump(mode="json")
    targets = _authoring_name_targets(draft, "skill", slot)
    proposal, _ = _sanitize_authoring_name_proposal(
        _name_response("skill", slot, [slot], ""), target_type="skill", target_id=slot,
        expected_targets=targets, draft=draft,
    )
    assert proposal.items[0].target_id == slot
    assert draft.model_dump(mode="json") == before


def test_absent_r_stays_optional_without_inventing_a_name():
    draft = extract_authoring_draft(_authoring_response(), "synthetic-no-r")
    with pytest.raises(WebApplicationError):
        _authoring_name_targets(draft, "skill", "r")
    assert "r" not in {item["target_id"] for item in _authoring_name_targets(draft, "skill_group", None)}


def test_mahiru_e_uses_current_persona_weapon_and_name_only_save(tmp_path):
    """Synthetic E and current-source markers protect context and write scope."""
    class ControlledNamingWorld(LocalCombatWorldAdapter):
        # The production adapter stays read-only. Only the context returned to
        # this test is overlaid; no real or copied Canon is mutated.
        context_override = {}

        def get_character(self, character_id):
            result = super().get_character(character_id)
            return replace(result, context={**result.context, **self.context_override})

    world = ControlledNamingWorld()
    canon_before = world.get_character("test_striker").kit
    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json")), "stop"),
        (json.dumps(_authoring_response()), "stop"),
    ])
    service, _ = _service(tmp_path, provider, adapter=world)
    response = _name_response("skill", "e", ["e"], "")
    names = ["借过", "燕返", "Encore"]
    for candidate, name in zip(response["items"][0]["candidates"], names, strict=True):
        candidate.update(
            name=name,
            rationale="纯语感选择",
            style="未指定",
            theme_association="无特定关联",
        )
    provider.responses.append((json.dumps(response), "stop"))
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        initial = client.get(url).json()
        draft = copy.deepcopy(initial["draft"])
        draft["skills"]["e"]["description"] = "合成E：纸牌镖刃命中后取得采样，可提前结束窗口；用于命名上下文测试。"
        draft["numeric"] = {"schema_version": "combat_authoring_numeric_ir_v1", "values": [{"authoring_id": "e_damage", "label": "E倍率", "value": "120", "unit": "%", "level_12": "200", "level_15": "225", "level_values": []}], "constellations": [], "rotations": []}
        seeded = client.put(url, json={"expected_revision": initial["revision"], "base_draft": initial["draft"], "draft": draft})
        assert seeded.status_code == 200
        before = seeded.json()
        # Refresh the controlled source after Stage A to catch stale snapshots.
        world.context_override = {
            "personality": {"surface_traits": ["CURRENT_NAMING_PERSONA"], "speech_style": "口语、戏谑"},
            "weapon_design": {"name": "CURRENT_NAMING_WEAPON", "concept": "纸牌镖刃", "design_status": "CONFIRMED"},
            "canon_constraints": ["CURRENT_WORLD_BOUNDARY：不能把命名当作新增能力。"],
        }
        generated = client.post(f"{url}/propose-name", json={"target_type": "skill", "target_id": "e", "expected_revision": before["revision"], "style_theme": "自由发挥", "preference": "自然、有不同构思"})
        assert generated.status_code == 200, generated.text
        proposal = generated.json()
        request_text = json.dumps(provider.requests[2], ensure_ascii=False)
        for marker in [
            "CURRENT_NAMING_PERSONA", "CURRENT_NAMING_WEAPON", "CONFIRMED",
            "CURRENT_WORLD_BOUNDARY", "合成E", "Canon 证据",
            "世界内物件", "职业或生活语境", "光影、声响、节奏、器物和戏剧张力",
            "观察点、观察环、脱手牌一类工程调试词", "Q/R 名称应对得上该技能真正上演的画面和动作",
            "普攻和短技能优先考虑清晰动作或具体器物意象", "Q、核心被动和 R",
            "也可让命座推进主题", "无特定关联", "纯语感选择",
            "自然、有不同构思",
        ]:
            assert marker in request_text
        for implicit_constraint in [
            "优先自然、好听、有记忆点",
            "体现角色的语言风格与文化气质",
            "技能效果是含义边界",
            "不同候选应有真实不同的构思",
            "theme_association 简述人物气质依据",
            "rationale 用一两句解释",
            "技能名称没有默认审美标准",
            "也可以完全无关",
            "一句口语要有明确的情境",
        ]:
            assert implicit_constraint not in request_text
        for engineering_only in ["naming_quality", "naming_contract", "source_fingerprint", "missing_domains", "omission_reasons", "truncated_sections", "omitted_rejection_counts"]:
            assert engineering_only not in request_text
        assert "禁止分隔符" not in request_text
        assert "机械四字结构" not in request_text
        untouched = client.get(url).json()
        assert untouched["draft"] == before["draft"]
        assert untouched["revision"] == before["revision"]
        stored = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_name_proposals"][0]
        assert [candidate["name"] for candidate in stored["proposal"]["items"][0]["candidates"]] == names
        applied = client.post(f"{url}/name-proposals/{proposal['attempt_id']}/apply", json={"target_id": "e", "candidate_index": 1, "expected_revision": before["revision"]})
        assert applied.status_code == 200, applied.text
        after = client.get(url).json()
        assert after["draft"]["skills"]["e"]["name"] == "燕返"
        expected = copy.deepcopy(before["draft"])
        expected["skills"]["e"]["name"] = "燕返"
        assert after["draft"] == expected
        assert world.get_character("test_striker").kit == canon_before
        assert len(provider.requests) == 3

def test_one_separator_candidate_with_advisory_warning_can_be_applied(tmp_path):
    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(_authoring_response(), ensure_ascii=False), "stop"),
    ])
    service, world = _service(tmp_path, provider)
    canon_before = world.get_character("test_striker").kit
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        before = client.get(url).json()
        current_name = before["draft"]["skills"]["e"]["name"]
        candidate_name = f"新·{current_name}？"
        response = _name_response("skill", "e", ["e"], "")
        candidate = response["items"][0]["candidates"][0]
        candidate.update(
            name=candidate_name,
            style="口语与舞台反差",
            theme_association="由人物日常表达联想到一次返场",
            rationale="用问句标点和分隔符形成轻快语感。",
        )
        response["items"][0]["candidates"] = [candidate]
        provider.responses.append((json.dumps(response, ensure_ascii=False), "stop"))

        generated = client.post(
            f"{url}/propose-name",
            json={
                "target_type": "skill",
                "target_id": "e",
                "expected_revision": before["revision"],
                "style_theme": "自由发挥",
                "preference": "",
            },
        )
        assert generated.status_code == 200, generated.text
        proposal = generated.json()
        assert [item["name"] for item in proposal["proposal"]["items"][0]["candidates"]] == [candidate_name]
        assert any("DESIGN_WARNING" in warning for warning in proposal["validation_warnings"])
        assert len(provider.requests) == 3
        assert client.get(url).json()["draft"] == before["draft"]

        applied = client.post(
            f"{url}/name-proposals/{proposal['attempt_id']}/apply",
            json={"target_id": "e", "candidate_index": 0, "expected_revision": before["revision"]},
        )
        assert applied.status_code == 200, applied.text
        after = client.get(url).json()
        expected = copy.deepcopy(before["draft"])
        expected["skills"]["e"]["name"] = candidate_name
        assert after["draft"] == expected
        assert world.get_character("test_striker").kit == canon_before
        assert len(provider.requests) == 3

