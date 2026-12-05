"""Name-only proposals persist independently from skill and numeric design data."""

from __future__ import annotations

import copy
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import FakeProvider, _poll, _service
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2

from agents.errors import ModelTimeoutError
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    CombatAuthoringDraftV1,
    bind_authoring_mechanic_program,
    bind_authoring_skill_mechanic,
    bind_authoring_typed_states,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app


def _authoring_response() -> dict:
    mechanics = _mechanics_v2().model_dump(mode="json")
    mechanics.pop("mechanic_program", None)
    mechanics["schema_version"] = COMBAT_SKILLKIT_AUTHORING_IR_V1
    mechanics["mechanism_notes"] = ["名称测试使用隔离草稿。"]
    return mechanics


def _name_response(target_type: str, target_id: str | None, target_ids: list[str], prefix: str) -> dict:
    return {
        "schema_version": "combat_authoring_name_ir_v1",
        "target_type": target_type,
        "target_id": target_id,
        "items": [
            {
                "target_id": item_id,
                "candidates": [
                    {
                        "name": (
                            f"{''.join(character for character in prefix if character.isalnum())}{item_id.replace('_', '')}{variant}"
                            if target_type in {"skill", "skill_group", "constellation", "constellation_group"}
                            else f"{prefix}{item_id}{variant}"
                        ),
                        "rationale": f"以 {item_id} 的机制意象连接角色主题。",
                        "style": "音乐与艺术",
                        "theme_association": "节拍与晶裂的舞台意象",
                    }
                    for variant in ("第一拍", "银弦", "晨光")
                ],
            }
            for item_id in target_ids
        ],
    }


def _start_authoring(client: TestClient, *, typed: bool = False) -> str:
    response = client.post("/api/combat-designer/ai/generation-runs", json={
        "character_id": "test_striker",
        "brief": "隔离测试角色：为技能机制和命座独立命名。",
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
    })
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    completed = _poll(client, run_id)
    assert completed["status"] == "SUCCEEDED", completed.get("error")
    if not typed:
        return run_id
    draft_url = _url(run_id)
    service = client.app.state.combat_designer
    current = client.get(draft_url).json()
    draft = CombatAuthoringDraftV1.model_validate(current["draft"])
    mechanics = _mechanics_v2()
    for slot, mechanic in mechanics.skills.items():
        if slot in draft.skills:
            draft.skills[slot] = bind_authoring_skill_mechanic(draft.skills[slot], mechanic)
    draft = bind_authoring_typed_states(draft, list(mechanics.states))
    draft = bind_authoring_mechanic_program(draft, mechanics.mechanic_program)
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = next(
            item for item in unit.combat_skillkit_drafts.list()
            if item.payload.get("run_id") == run_id
        )
        unit.combat_skillkit_drafts.update(
            record.draft_id,
            record.revision,
            payload=draft.model_dump(mode="json"),
            source_fingerprint=record.source_fingerprint,
        )
    assert client.get(draft_url).json()["mechanic_recovery_sources"] == []
    return run_id


def _clone_completed_run_as_legacy_full(client: TestClient, source_run_id: str) -> str:
    """Create an isolated legacy-scope projection for historical UI acceptance."""
    service = client.app.state.combat_designer
    with PersistenceUnitOfWork(service.database_path) as unit:
        source = unit.combat_skillkit_generation_runs.get(source_run_id)
        legacy_run_id = uuid4().hex
        legacy = unit.combat_skillkit_generation_runs.create(
            legacy_run_id,
            character_id=source.character_id,
            source_fingerprint=source.source_fingerprint,
            brief=source.brief,
            character_context=source.character_context,
            provider=source.provider,
            model=source.model,
            scope=["all"],
            base_kit=source.base_kit,
            pipeline_version=source.pipeline_version,
        )

        def rebind_run_ids(value):
            if isinstance(value, dict):
                return {
                    key: legacy_run_id if key == "run_id" and item == source_run_id else rebind_run_ids(item)
                    for key, item in value.items()
                }
            if isinstance(value, list):
                return [rebind_run_ids(item) for item in value]
            return value

        unit.combat_skillkit_generation_runs.update(
            legacy_run_id,
            expected_revision=legacy.revision,
            status=source.status,
            current_stage=source.current_stage,
            stage_status=source.stage_status,
            core_proposal=source.core_proposal,
            skill_proposal=source.skill_proposal,
            numeric_proposal=source.numeric_proposal,
            final_kit=source.final_kit,
            error=source.error,
            audits=rebind_run_ids(source.audits),
        )

        draft = next(
            item for item in unit.combat_skillkit_drafts.list()
            if item.payload.get("run_id") == source_run_id
        )
        payload = copy.deepcopy(draft.payload)
        payload["run_id"] = legacy_run_id
        unit.combat_skillkit_drafts.update(
            draft.draft_id,
            draft.revision,
            payload=payload,
            source_fingerprint=draft.source_fingerprint,
        )
    return legacy_run_id


def _url(run_id: str) -> str:
    return f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"


def _assert_authoring_draft_unchanged(before: dict, after: dict) -> None:
    # The linked run is a read-only projection whose audit state can advance asynchronously.
    before_draft = {
        key: value for key, value in before.items() if key != "linked_generation_run"
    }
    after_draft = {
        key: value for key, value in after.items() if key != "linked_generation_run"
    }
    assert after_draft == before_draft


def test_name_proposals_are_idempotent_scoped_persisted_and_partially_accepted(tmp_path):
    concept = _concept_v2()
    authoring = _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(_name_response("skill", "e", ["e"], "E·"), ensure_ascii=False), "stop"),
        (json.dumps(_name_response("constellation", "C4", ["C4"], "四命·"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        staged = copy.deepcopy(initial["draft"])
        staged["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{
                "authoring_id": "e_damage",
                "label": "E 伤害倍率",
                "value": "120",
                "unit": "%",
                "level_12": "200",
                "level_15": "225",
                "level_values": [],
            }],
            "constellations": [
                {"id": f"C{index}", "name": f"旧命座{index}", "effect": f"原命座效果{index}"}
                for index in range(1, 7)
            ],
            "rotations": [],
        }
        seeded = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": staged,
        })
        assert seeded.status_code == 200, seeded.text
        before = seeded.json()

        name_request = {
            "target_type": "skill",
            "target_id": "e",
            "expected_revision": before["revision"],
            "style_theme": "音乐与艺术",
            "preference": "名字不要太长。",
        }
        proposal = client.post(f"{draft_url}/propose-name", json=name_request)
        assert proposal.status_code == 200, proposal.text
        saved_proposal = proposal.json()
        assert len(saved_proposal["proposal"]["items"][0]["candidates"]) == 3
        repeated = client.post(f"{draft_url}/propose-name", json=name_request)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["attempt_id"] == saved_proposal["attempt_id"]
        assert len(provider.requests) == 3

        applied_skill = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{saved_proposal['attempt_id']}/apply",
            json={"target_id": "e", "candidate_index": 1, "expected_revision": before["revision"]},
        )
        assert applied_skill.status_code == 200, applied_skill.text
        after_skill = applied_skill.json()["draft"]
        assert after_skill["draft"]["skills"]["e"]["name"] == "Ee银弦"
        for slot in before["draft"]["skills"]:
            if slot == "e":
                for field in ("description", "trigger", "actions"):
                    assert after_skill["draft"]["skills"][slot][field] == before["draft"]["skills"][slot][field]
            else:
                assert after_skill["draft"]["skills"][slot] == before["draft"]["skills"][slot]
        assert after_skill["draft"]["numeric"] == before["draft"]["numeric"]

        c4_proposal = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation",
            "target_id": "C4",
            "expected_revision": after_skill["revision"],
            "style_theme": "神话与典故",
            "preference": "",
        })
        assert c4_proposal.status_code == 200, c4_proposal.text
        c4 = c4_proposal.json()
        c4_applied = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{c4['attempt_id']}/apply",
            json={"target_id": "C4", "candidate_index": 2, "expected_revision": after_skill["revision"]},
        )
        assert c4_applied.status_code == 200, c4_applied.text
        after_c4 = c4_applied.json()["draft"]
        constellations_before = before["draft"]["numeric"]["constellations"]
        constellations_after = after_c4["draft"]["numeric"]["constellations"]
        assert [item["id"] for item in constellations_after] == [item["id"] for item in constellations_before]
        for old, new in zip(constellations_before, constellations_after, strict=True):
            assert new["name"] == ("四命C4晨光" if old["id"] == "C4" else old["name"])
            assert new["effect"] == old["effect"]
        assert after_c4["draft"]["numeric"]["values"] == before["draft"]["numeric"]["values"]

        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert run["authoring_name_proposals"] == []
        assert len(provider.requests) == 4
        assert run["provider_transport_budget"]["used"] == len(provider.requests)
        assert run["provider_transport_budget"]["remaining"] == 2


def test_name_request_reports_run_budget_exhaustion_before_provider_dispatch(tmp_path):
    from web.services.combat_designer import _RunProviderTransportBudget

    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(_authoring_response(), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        draft = client.get(draft_url).json()
        assert len(provider.requests) == 2

        budget = _RunProviderTransportBudget(service, run_id, "authoring_name")
        for index in range(4):
            attempt_id = f"prior-run-send-{index}"
            budget.reserve_attempt(
                transport_attempt_id=attempt_id,
                logical_invocation_id=f"prior-name-call-{index}",
                attempt_index=1,
                provider="deepseek_official",
                model="deepseek-flash",
                response_contract="combat_authoring_name_ir_v1",
            )
            budget.mark_dispatched(transport_attempt_id=attempt_id)
            budget.complete_attempt(
                transport_attempt_id=attempt_id,
                outcome="RESPONSE_RECEIVED",
                http_status=200,
                request_id=f"offline-budget-{index}",
                input_tokens=1,
                output_tokens=1,
                total_tokens=2,
            )

        response = client.post(f"{draft_url}/propose-name", json={
            "target_type": "skill",
            "target_id": "e",
            "expected_revision": draft["revision"],
            "style_theme": "自然",
            "preference": "只提出名称候选。",
        })

        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["code"] == "CALL_BUDGET_EXHAUSTED"
        assert error["details"]["provider_call_status"] == "NOT_CALLED"
        assert error["details"]["blocked_transport_attempt_dispatched"] is False
        assert error["details"]["provider_transport_budget"]["used"] == 6
        assert error["details"]["provider_transport_budget"]["remaining"] == 0
        assert len(provider.requests) == 2
        stored = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        failed_attempt = next(
            item for item in stored["audits"]
            if item.get("stage") == "authoring_name"
            and item.get("reason_code") == "CALL_BUDGET_EXHAUSTED"
        )
        assert failed_attempt["provider_call_status"] == "NOT_CALLED"


def test_name_group_supports_partial_acceptance_and_stale_revision_protection(tmp_path):
    concept = _concept_v2()
    authoring = _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        before = client.get(draft_url).json()
        defined_targets = [
            slot for slot, skill in before["draft"]["skills"].items()
            if slot != "r" or before["draft"]["r_status"] != "NO_SKILL"
        ]
        group = _name_response("skill_group", None, defined_targets, "協奏·")
        provider.responses.append((json.dumps(group, ensure_ascii=False), "stop"))
        response = client.post(f"{draft_url}/propose-name", json={
            "target_type": "skill_group",
            "target_id": None,
            "expected_revision": before["revision"],
            "style_theme": "音樂與藝術",
            "preference": "",
        })
        assert response.status_code == 200, response.text
        proposal = response.json()
        assert len(proposal["proposal"]["items"]) == len(defined_targets)

        accepted_names = {}
        current = before
        for target_id, index in (("e", 2), ("support", 1)):
            applied = client.post(
                f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{proposal['attempt_id']}/apply",
                json={"target_id": target_id, "candidate_index": index, "expected_revision": current["revision"]},
            )
            assert applied.status_code == 200, applied.text
            current = applied.json()["draft"]
            selected = next(item for item in group["items"] if item["target_id"] == target_id)["candidates"][index]["name"]
            accepted_names[target_id] = selected
            assert current["draft"]["skills"][target_id]["name"] == selected

        restored = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        pending = restored["authoring_name_proposals"][0]
        assert pending["applied_names"] == accepted_names
        for target_id in set(defined_targets) - set(accepted_names):
            assert current["draft"]["skills"][target_id] == before["draft"]["skills"][target_id]

        changed = copy.deepcopy(current["draft"])
        changed["skills"]["q"]["description"] = "用户在提案之后保存的说明。"
        saved_change = client.put(draft_url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": changed,
        })
        assert saved_change.status_code == 200, saved_change.text
        remaining = next(target for target in defined_targets if target not in accepted_names)
        stale_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{proposal['attempt_id']}/apply",
            json={"target_id": remaining, "candidate_index": 0, "expected_revision": saved_change.json()["revision"]},
        )
        assert stale_apply.status_code == 409
        latest = client.get(draft_url).json()
        assert latest["draft"]["skills"]["q"]["description"] == "用户在提案之后保存的说明。"
        recovered = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_name_proposals"][0]
        assert recovered["compatibility_status"] == "STALE"
        assert recovered["applied_names"] == accepted_names
        assert len(provider.requests) == 3


def test_invalid_provider_names_fail_without_changing_the_draft(tmp_path):
    concept = _concept_v2()
    authoring = _authoring_response()
    invalid = _name_response("skill", "e", ["e"], "")
    invalid["items"][0]["candidates"] = [
        {"name": name, "rationale": "无效占位测试", "style": "测试", "theme_association": "测试"}
        for name in ("待命名", "技能名称", "方案3")
    ]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(invalid, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        before = client.get(draft_url).json()
        response = client.post(f"{draft_url}/propose-name", json={
            "target_type": "skill",
            "target_id": "e",
            "expected_revision": before["revision"],
            "style_theme": "自由发挥",
            "preference": "",
        })
        assert response.status_code == 422
        after = client.get(draft_url).json()
        _assert_authoring_draft_unchanged(before, after)
        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        failure = next(audit for audit in reversed(run["audits"]) if audit["stage"] == "authoring_name")
        assert failure["outcome"] == "FAILED"
        assert run["authoring_name_proposals"] == []
        assert len(provider.requests) == 3


def test_partly_valid_single_target_names_survive_filtering_and_refresh(tmp_path):
    concept = _concept_v2()
    authoring = _authoring_response()
    response = _name_response("skill", "e", ["e"], "")
    response["items"][0]["candidates"] = [
        {"name": "待命名", "rationale": "占位", "style": "测试", "theme_association": "测试"},
        {"name": "可信候选", "rationale": "保留机制意象。", "style": "凝练", "theme_association": "角色主题"},
        {"name": "可信候选", "rationale": "完全重复。", "style": "凝练", "theme_association": "角色主题"},
        {
            "name": "通过连续记录声纹片段并在节拍点生成回响标记来强化本次技能输出。",
            "rationale": "把说明文字误放进名称字段。",
            "style": "描述",
            "theme_association": "机制复述",
        },
        {"name": "另一候选", "rationale": "保留另一种意象。", "style": "诗意", "theme_association": "角色主题"},
    ]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(response, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        before = client.get(draft_url).json()
        generated = client.post(f"{draft_url}/propose-name", json={
            "target_type": "skill",
            "target_id": "e",
            "expected_revision": before["revision"],
            "style_theme": "自由发挥",
            "preference": "不要太长",
        })
        assert generated.status_code == 200, generated.text
        proposal = generated.json()
        assert [item["name"] for item in proposal["proposal"]["items"][0]["candidates"]] == [
            "可信候选", "另一候选",
        ]
        assert proposal["validation_warnings"]
        assert any("长篇说明" in warning for warning in proposal["validation_warnings"])
        _assert_authoring_draft_unchanged(before, client.get(draft_url).json())
        restored = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert restored["authoring_name_proposals"][0]["attempt_id"] == proposal["attempt_id"]
        assert len(provider.requests) == 3


def test_constellation_group_names_allow_partial_candidates_and_partial_apply(tmp_path):
    concept = _concept_v2()
    authoring = _authoring_response()
    response = _name_response("constellation_group", None, [f"C{i}" for i in range(1, 7)], "系列·")
    response["items"].remove(next(item for item in response["items"] if item["target_id"] == "C2"))
    c4 = next(item for item in response["items"] if item["target_id"] == "C4")
    c4["candidates"] = c4["candidates"][:1]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(response, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        draft = copy.deepcopy(initial["draft"])
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{"authoring_id": "e_damage", "label": "E伤害倍率", "value": "120", "unit": "%", "level_12": "200", "level_15": "225", "level_values": []}],
            "constellations": [
                {"id": f"C{index}", "name": f"原命座{index}", "effect": f"原命座效果{index}"}
                for index in range(1, 7)
            ],
            "rotations": [],
        }
        seeded = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": draft,
        })
        assert seeded.status_code == 200, seeded.text
        before = seeded.json()
        generated = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": before["revision"],
            "style_theme": "神话与典故",
            "preference": "整组有系列感",
        })
        assert generated.status_code == 200, generated.text
        proposal = generated.json()
        item_ids = {item["target_id"] for item in proposal["proposal"]["items"]}
        assert item_ids == {f"C{i}" for i in (1, 3, 4, 5, 6)}
        assert proposal["validation_warnings"]

        current = before
        for target_id in ("C4", "C1"):
            applied = client.post(
                f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{proposal['attempt_id']}/apply",
                json={"target_id": target_id, "candidate_index": 0, "expected_revision": current["revision"]},
            )
            assert applied.status_code == 200, applied.text
            current = applied.json()["draft"]
        saved = current["draft"]
        for item in before["draft"]["numeric"]["constellations"]:
            actual = next(entry for entry in saved["numeric"]["constellations"] if entry["id"] == item["id"])
            if item["id"] in {"C1", "C4"}:
                assert actual["name"] == f"系列{item['id']}第一拍"
            else:
                assert actual["name"] == item["name"]
            assert actual["effect"] == item["effect"]
        assert saved["numeric"]["values"] == before["draft"]["numeric"]["values"]
        recent = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["recent_authoring_change"]
        assert recent["stage"] == "authoring_name"
        assert recent["target_type"] == "constellation_group"
        assert recent["target_id"] == "C1"
        assert recent["applied_draft_revision"] == current["revision"]
        assert recent["before"] == {"name": "原命座1"}
        assert recent["after"] == {"name": "系列C1第一拍"}


def test_provider_timeout_preserves_the_draft_and_records_one_attempt(tmp_path):
    class NameTimeoutProvider(FakeProvider):
        def complete(self, **request):
            if len(self.requests) == 2:
                self.requests.append(request)
                raise ModelTimeoutError("isolated naming timeout")
            return super().complete(**request)

    concept = _concept_v2()
    authoring = _authoring_response()
    provider = NameTimeoutProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        before = client.get(draft_url).json()
        response = client.post(f"{draft_url}/propose-name", json={
            "target_type": "skill",
            "target_id": "e",
            "expected_revision": before["revision"],
            "style_theme": "自由发挥",
            "preference": "",
        })
        assert response.status_code == 502
        _assert_authoring_draft_unchanged(before, client.get(draft_url).json())
        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        failure = next(audit for audit in reversed(run["audits"]) if audit["stage"] == "authoring_name")
        assert failure["outcome"] == "FAILED"
        assert failure["provider_call_status"] == "UNKNOWN"
        assert len(provider.requests) == 3


def test_pending_constellation_candidates_edit_name_and_mechanics_before_acceptance(tmp_path):
    """Pending C1-C6 edits live in proposal audit until each item is accepted."""
    concept = _concept_v2()
    authoring = _authoring_response()
    initial_names = {f"C{index}": f"旧命座{index}" for index in range(1, 7)}
    base_constellations = [
        {"id": f"C{index}", "name": initial_names[f"C{index}"], "effect": f"旧效果{index}"}
        for index in range(1, 7)
    ]
    from web.services.combat_designer import _authoring_c3_rule_values

    c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
    base_constellations[2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    initial_numeric = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": base_constellations,
        "rotations": [],
    }
    group_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"新候选{index}", "effect": f"新机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    def name_response(target_id: str, name: str) -> dict:
        """Return a single natural-language name candidate for pending Cn."""

        return {
            "schema_version": "combat_authoring_name_ir_v1",
            "target_type": "constellation",
            "target_id": target_id,
            "items": [{
                "target_id": target_id,
                "candidates": [{
                    "name": name,
                    "rationale": "以角色日常语感和独立意象命名。",
                    "style": "自然口语",
                    "theme_association": "角色语气与关系氛围",
                }],
            }],
        }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(group_response, ensure_ascii=False), "stop"),
        (json.dumps(name_response("C2", "今天先不散场"), ensure_ascii=False), "stop"),
        (json.dumps(name_response("C3", "留给明天的逗号"), ensure_ascii=False), "stop"),
        (json.dumps({
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": [{"id": "C4", "name": "模型试图改名", "effect": "重设计后的 C4 机制。"}],
            "rotations": [],
        }, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client, typed=True)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        seeded = copy.deepcopy(initial["draft"])
        seeded["numeric"] = initial_numeric
        saved_base = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": seeded,
        })
        assert saved_base.status_code == 200, saved_base.text
        base = saved_base.json()

        generated = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": base["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
        })
        assert generated.status_code == 200, generated.text
        parent_attempt_id = generated.json()["attempt_id"]
        revision_before_review = client.get(draft_url).json()["revision"]
        assert revision_before_review == base["revision"]

        edited_c1 = client.put(
            f"{draft_url}/proposals/{parent_attempt_id}/constellations/C1",
            json={"expected_revision": revision_before_review, "name": "手写给周末", "effect": "新机制1"},
        )
        assert edited_c1.status_code == 200, edited_c1.text
        c1_proposal = next(
            item for item in edited_c1.json()["numeric"]["constellations"] if item["id"] == "C1"
        )
        assert c1_proposal["id"] == "C1"
        assert c1_proposal["name"] == "手写给周末"
        assert c1_proposal["effect"] == "新机制1"
        assert c1_proposal["progression_modifiers"] is None
        assert client.get(draft_url).json()["draft"]["numeric"]["constellations"][0]["name"] == "旧命座1"

        for target_id, selected_name in (("C2", "今天先不散场"), ("C3", "留给明天的逗号")):
            name_proposal = client.post(f"{draft_url}/propose-name", json={
                "target_type": "constellation",
                "target_id": target_id,
                "source_constellation_proposal_attempt_id": parent_attempt_id,
                "expected_revision": revision_before_review,
                "style_theme": "自然、有一点幽默",
                "preference": "不要拼接式标题。",
            })
            assert name_proposal.status_code == 200, name_proposal.text
            assert name_proposal.json()["source_constellation_proposal_attempt_id"] == parent_attempt_id
            applied_name = client.post(
                f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{name_proposal.json()['attempt_id']}/apply",
                json={"target_id": target_id, "candidate_index": 0, "expected_revision": revision_before_review},
            )
            assert applied_name.status_code == 200, applied_name.text
            assert applied_name.json()["draft"]["revision"] == revision_before_review
            parent = applied_name.json()["generation_run"]["authoring_numeric_proposal"]
            proposal_item = next(item for item in parent["numeric"]["constellations"] if item["id"] == target_id)
            assert proposal_item["name"] == selected_name

        c3_pending = next(
            item for item in parent["numeric"]["constellations"] if item["id"] == "C3"
        )
        assert c3_pending["effect"] == c3_effect
        assert c3_pending["progression_modifiers"] == {"skill_level_bonus": 3, "skill_slots": c3_slots}

        redesigned = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": revision_before_review,
            "target_constellation_id": "C4",
            "candidate_parent_attempt_id": parent_attempt_id,
            "instruction": "只重新设计 C4 的机制，保留命座名称。",
            "allow_unapplied_retry": True,
        })
        assert redesigned.status_code == 200, redesigned.text
        child = redesigned.json()
        assert child["before"]["effect"] == "新机制4"
        assert child["after"]["effect"] == "重设计后的 C4 机制。"
        pending_before_review = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert next(item for item in pending_before_review["authoring_numeric_proposal"]["numeric"]["constellations"] if item["id"] == "C4")["effect"] == "新机制4"
        forged_draft_apply = client.post(f"{draft_url}/proposals/{child['attempt_id']}/constellations/resolve", json={
            "expected_revision": revision_before_review, "resolutions": {"C4": "apply_ai"},
        })
        assert forged_draft_apply.status_code == 409
        reviewed = client.post(f"{draft_url}/proposals/{child['attempt_id']}/constellations/review", json={
            "expected_revision": revision_before_review, "decision": "APPLY",
        })
        assert reviewed.status_code == 200, reviewed.text
        current_parent = reviewed.json()["generation_run"]["authoring_numeric_proposal"]
        c4_pending = next(item for item in current_parent["numeric"]["constellations"] if item["id"] == "C4")
        assert c4_pending["name"] == "新候选4"
        assert c4_pending["effect"] == "重设计后的 C4 机制。"
        assert current_parent["attempt_id"] == parent_attempt_id
        assert client.get(draft_url).json()["draft"]["numeric"]["constellations"][3] == base["draft"]["numeric"]["constellations"][3]

        conflict_edit = client.put(
            f"{draft_url}/proposals/{parent_attempt_id}/constellations/C6",
            json={"expected_revision": revision_before_review - 1, "name": "不应写入"},
        )
        assert conflict_edit.status_code == 409
        invalid_target = client.put(
            f"{draft_url}/proposals/{parent_attempt_id}/constellations/C7",
            json={"expected_revision": revision_before_review, "name": "无效目标"},
        )
        assert invalid_target.status_code in {400, 422}

        accepted_c1 = client.post(
            f"{draft_url}/proposals/{parent_attempt_id}/constellations/resolve",
            json={"expected_revision": revision_before_review, "resolutions": {"C1": "apply_ai"}},
        )
        assert accepted_c1.status_code == 200, accepted_c1.text
        after_c1 = accepted_c1.json()
        assert after_c1["draft"]["numeric"]["constellations"][0]["name"] == "手写给周末"
        assert after_c1["draft"]["numeric"]["constellations"][0]["effect"] == "新机制1"
        c5_before_reject = next(item for item in after_c1["draft"]["numeric"]["constellations"] if item["id"] == "C5")
        rejected_c5 = client.post(
            f"{draft_url}/proposals/{parent_attempt_id}/constellations/resolve",
            json={"expected_revision": after_c1["revision"], "resolutions": {"C5": "reject"}},
        )
        assert rejected_c5.status_code == 200, rejected_c5.text
        after_reject = rejected_c5.json()
        assert next(item for item in after_reject["draft"]["numeric"]["constellations"] if item["id"] == "C5") == c5_before_reject

        refreshed = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        pending = refreshed["authoring_numeric_proposal"]
        assert pending["attempt_id"] == parent_attempt_id
        assert pending["constellation_resolutions"]["C1"] == "APPLIED"
        assert pending["constellation_resolutions"]["C5"] == "REJECTED"
        assert next(item for item in pending["numeric"]["constellations"] if item["id"] == "C2")["name"] == "今天先不散场"
        assert next(item for item in pending["numeric"]["constellations"] if item["id"] == "C3")["progression_modifiers"] == c3_pending["progression_modifiers"]
        assert client.get(draft_url).json()["draft"]["numeric"]["constellations"][4] == c5_before_reject
        assert len(provider.requests) == 6


def test_new_pending_constellation_names_reject_segmented_ai_candidates(tmp_path):
    """The current hard rule rejects joined names without rewriting old audits."""
    concept = _concept_v2()
    authoring = _authoring_response()
    group_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"本轮候选{index}", "effect": f"机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    invalid_name_response = {
        "schema_version": "combat_authoring_name_ir_v1",
        "target_type": "constellation",
        "target_id": "C2",
        "items": [{
            "target_id": "C2",
            "candidates": [
                {
                    "name": name,
                    "rationale": "测试分隔拼接硬规则。",
                    "style": "测试",
                    "theme_association": "受控角色上下文",
                }
                for name in ("夜航·回声", "夜航-回声", "夜航/回声")
            ],
        }],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(group_response, ensure_ascii=False), "stop"),
        (json.dumps(invalid_name_response, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client, typed=True)
        draft_url = _url(run_id)
        draft = client.get(draft_url).json()
        parent = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": draft["revision"],
            "proposal_scope": "constellations",
        })
        assert parent.status_code == 200, parent.text
        parent_attempt_id = parent.json()["attempt_id"]
        original_proposal = copy.deepcopy(parent.json()["numeric"])
        rejected = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation",
            "target_id": "C2",
            "source_constellation_proposal_attempt_id": parent_attempt_id,
            "expected_revision": draft["revision"],
            "style_theme": "自由命名",
            "preference": "",
        })
        assert rejected.status_code == 422
        assert "硬禁止" in rejected.json()["error"]["message"]
        after = client.get(draft_url).json()
        _assert_authoring_draft_unchanged(draft, after)
        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert run["authoring_numeric_proposal"]["numeric"] == original_proposal
        assert run["authoring_name_proposals"] == []
        failed_name = next(audit for audit in reversed(run["audits"]) if audit.get("stage") == "authoring_name")
        assert failed_name["outcome"] == "FAILED"
        assert failed_name["name_policy_version"] == "constellation-name-no-segments/1"
        assert len(provider.requests) == 4


def test_historical_constellation_name_audit_is_retained_with_its_original_policy():
    """A newly added rule never rewrites an older, saved name proposal."""
    from web.services.combat_designer import _authoring_name_review_projection

    proposal = _name_response("constellation", "C4", ["C4"], "")
    proposal["items"][0]["candidates"][0]["name"] = "四命·雨声"
    audit = {
        "proposal_payload": proposal,
        "target_type": "constellation",
        "name_policy_version": None,
        "applied_names": {},
    }
    before = copy.deepcopy(audit)
    projected, hard_errors, status = _authoring_name_review_projection(audit)
    assert status == "AVAILABLE"
    assert hard_errors == []
    assert projected["items"][0]["candidates"][0]["name"] == "四命·雨声"
    assert audit == before


def test_regenerating_a_pending_constellation_group_keeps_the_previous_audit(tmp_path):
    """An explicit fresh request creates a new version without deleting history."""
    concept = _concept_v2()
    authoring = _authoring_response()
    first = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"第一版命座{index}", "effect": f"第一版效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    second = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"第二版命座{index}", "effect": f"第二版效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(first, ensure_ascii=False), "stop"),
        (json.dumps(second, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client, typed=True)
        draft_url = _url(run_id)
        draft = client.get(draft_url).json()
        request = {
            "expected_revision": draft["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
            "allow_unapplied_retry": True,
        }
        first_proposal = client.post(f"{draft_url}/propose-numeric", json=request)
        assert first_proposal.status_code == 200, first_proposal.text
        second_proposal = client.post(f"{draft_url}/propose-numeric", json=request)
        assert second_proposal.status_code == 200, second_proposal.text
        assert second_proposal.json()["attempt_id"] != first_proposal.json()["attempt_id"]
        assert second_proposal.json()["numeric"]["constellations"][0]["name"] == "第二版命座1"
        from persistence import PersistenceUnitOfWork

        with PersistenceUnitOfWork(service.database_path) as unit:
            stored_run = unit.combat_skillkit_generation_runs.get(run_id)
            audit_by_id = {
                item["attempt_id"]: item
                for item in stored_run.audits
                if item.get("stage") == "authoring_numeric"
            }
        assert audit_by_id[first_proposal.json()["attempt_id"]]["proposal_payload"]["constellations"][0]["name"] == "第一版命座1"
        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert run["authoring_numeric_proposal"]["attempt_id"] == second_proposal.json()["attempt_id"]
        assert len(provider.requests) == 4


def test_saved_provider_response_recovers_if_proposal_audit_commit_fails(tmp_path):
    concept = _concept_v2()
    authoring = _authoring_response()
    name = _name_response("skill", "e", ["e"], "独立名·")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(name, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    original_finish = service._finish_authoring_skill_attempt

    def fail_successful_name_commit(run_id, attempt_id, audit):
        if audit.get("stage") == "authoring_name" and audit.get("outcome") == "SUCCEEDED":
            raise RuntimeError("simulated audit database interruption")
        return original_finish(run_id, attempt_id, audit)

    service._finish_authoring_skill_attempt = fail_successful_name_commit
    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service),
        raise_server_exceptions=False,
    ) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        before = client.get(draft_url).json()
        failed_response = client.post(f"{draft_url}/propose-name", json={
            "target_type": "skill",
            "target_id": "e",
            "expected_revision": before["revision"],
            "style_theme": "自由发挥",
            "preference": "",
        })
        assert failed_response.status_code == 500
        _assert_authoring_draft_unchanged(before, client.get(draft_url).json())

        service._finish_authoring_skill_attempt = original_finish
        from persistence import PersistenceUnitOfWork

        with PersistenceUnitOfWork(service.database_path) as unit:
            stranded_run = unit.combat_skillkit_generation_runs.get(run_id)
            stranded_revision = stranded_run.revision
            stranded_audits = copy.deepcopy(stranded_run.audits)
            stranded_draft = next(
                item for item in unit.combat_skillkit_drafts.list_for_character("test_striker")
                if item.schema_version == "combat_authoring_draft_v1"
                and item.payload.get("run_id") == run_id
            )
            stranded_draft_revision = stranded_draft.revision

        ordinary_read = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        latest_read = client.get(
            "/api/combat-designer/ai/generation-runs/latest",
            params={"character_id": "test_striker"},
        ).json()
        assert ordinary_read["authoring_name_proposals"] == []
        assert ordinary_read["authoring_name_recovery_available"] is True
        assert latest_read["run_id"] == run_id
        assert latest_read["authoring_name_recovery_available"] is True
        with PersistenceUnitOfWork(service.database_path) as unit:
            after_get_run = unit.combat_skillkit_generation_runs.get(run_id)
            after_get_draft = unit.combat_skillkit_drafts.get(stranded_draft.draft_id)
        assert after_get_run.revision == stranded_revision
        assert after_get_run.audits == stranded_audits
        assert after_get_draft.revision == stranded_draft_revision

        recovery_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/recover-authoring-name-attempts"
        )
        assert recovery_response.status_code == 200, recovery_response.text
        recovered_run = recovery_response.json()
        recovered = recovered_run["authoring_name_proposals"][0]
        assert len(recovered["proposal"]["items"][0]["candidates"]) == 3
        assert recovered_run["audits"][-1]["response_artifact_status"] == "AVAILABLE"
        assert len(provider.requests) == 3

        applied = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{recovered['attempt_id']}/apply",
            json={"target_id": "e", "candidate_index": 0, "expected_revision": before["revision"]},
        )
        assert applied.status_code == 200, applied.text
        saved = client.get(draft_url).json()
        assert saved["draft"]["skills"]["e"]["name"] == name["items"][0]["candidates"][0]["name"]


def test_constellation_batch_names_follow_pending_and_saved_sources(tmp_path):
    """Batch naming edits pending audits and accepted draft names in their own layer."""
    from web.services.combat_designer import _authoring_c3_rule_values

    concept = _concept_v2()
    authoring = _authoring_response()
    c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
    saved_constellations = [
        {"id": f"C{index}", "name": f"正式名称{index}", "effect": f"正式效果{index}"}
        for index in range(1, 7)
    ]
    saved_constellations[2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    numeric_candidate = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"机制候选名{index}", "effect": f"第二版机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    group_name_one = _name_response(
        "constellation_group", None, [f"C{index}" for index in range(1, 7)], "整组一",
    )
    group_name_two = _name_response(
        "constellation_group", None, [f"C{index}" for index in range(1, 7)], "整组二",
    )
    single_name = _name_response("constellation", "C2", ["C2"], "单项")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric_candidate, ensure_ascii=False), "stop"),
        (json.dumps(group_name_one, ensure_ascii=False), "stop"),
        (json.dumps(group_name_two, ensure_ascii=False), "stop"),
        (json.dumps(single_name, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client, typed=True)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        draft = copy.deepcopy(initial["draft"])
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{
                "authoring_id": "e_damage", "label": "E 伤害倍率", "value": "120", "unit": "%",
                "level_12": "200", "level_15": "225", "level_values": [],
            }],
            "constellations": saved_constellations,
            "rotations": [],
        }
        seeded = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": draft,
        })
        assert seeded.status_code == 200, seeded.text
        base = seeded.json()
        numeric = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": base["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
        })
        assert numeric.status_code == 200, numeric.text
        parent_attempt_id = numeric.json()["attempt_id"]

        first_names = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": base["revision"],
            "style_theme": "自然与一点幽默",
            "preference": "整体协调，但每项意象不同。",
        })
        assert first_names.status_code == 200, first_names.text
        first = first_names.json()
        assert first["constellation_source_attempt_ids"] == {
            f"C{index}": parent_attempt_id for index in range(1, 7)
        }
        assert first["constellation_saved_names"]["C1"] == "正式名称1"
        request_context = json.loads(provider.requests[-1]["messages"][1]["content"])
        assert request_context["target_content"][0]["effect"] == "第二版机制1"
        # Target names are comparison/exclusion evidence, not positive style examples.
        assert "C1" not in request_context["existing_constellation_names"]
        assert request_context["comparison_only_not_style_examples"]["C1"] == "机制候选名1"
        assert provider.requests[-1]["max_output_tokens"] == 4608
        schema_text = provider.requests[-1]["messages"][0]["content"].split("Authoritative JSON Schema for the root response:\n")[-1]
        assert json.loads(schema_text)["$defs"]["CombatAuthoringNameItemV1"]["properties"]["candidates"]["minItems"] == 3
        assert request_context["user_preference"] == "整体协调，但每项意象不同。"

        endpoint = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{first['attempt_id']}"
        for target_id, edited_name in (("C1", "手写名称一"), ("C2", "手写名称二")):
            edited = client.put(f"{endpoint}/items/{target_id}", json={
                "expected_revision": base["revision"],
                "candidate_index": 0,
                "name": edited_name,
            })
            assert edited.status_code == 200, edited.text
        attempted_invalid_name = client.put(f"{endpoint}/items/C3", json={
            "expected_revision": base["revision"],
            "candidate_index": 0,
            "name": "机械·拼接",
        })
        assert attempted_invalid_name.status_code == 422

        # Exercise the legacy single-item route too; group proposals must still
        # resolve by their stored source map instead of writing pending names to Draft.
        applied_c1_name = client.post(f"{endpoint}/apply", json={
            "target_id": "C1", "candidate_index": 0, "expected_revision": base["revision"],
        })
        assert applied_c1_name.status_code == 200, applied_c1_name.text
        assert applied_c1_name.json()["draft"]["revision"] == base["revision"]
        remaining_names = client.post(f"{endpoint}/apply", json={
            "expected_revision": base["revision"],
            "selections": [
                {"target_id": f"C{index}", "candidate_index": 0, "decision": "APPLY"}
                for index in range(2, 7)
            ],
        })
        assert remaining_names.status_code == 200, remaining_names.text
        assert remaining_names.json()["draft"]["revision"] == base["revision"]
        after_names = remaining_names.json()["generation_run"]["authoring_numeric_proposal"]
        first_parent_items = {item["id"]: item for item in after_names["numeric"]["constellations"]}
        assert first_parent_items["C1"]["name"] == "手写名称一"
        assert first_parent_items["C2"]["name"] == "手写名称二"
        for index in range(1, 7):
            expected_effect = c3_effect if index == 3 else f"第二版机制{index}"
            assert first_parent_items[f"C{index}"]["effect"] == expected_effect
        assert first_parent_items["C3"]["progression_modifiers"] == {
            "skill_level_bonus": 3,
            "skill_slots": c3_slots,
        }
        still_saved = {item["id"]: item for item in remaining_names.json()["draft"]["draft"]["numeric"]["constellations"]}
        for item in saved_constellations:
            assert still_saved[item["id"]]["name"] == item["name"]
            assert still_saved[item["id"]]["effect"] == item["effect"]

        accepted_c1 = client.post(
            f"{draft_url}/proposals/{parent_attempt_id}/constellations/resolve",
            json={"expected_revision": base["revision"], "resolutions": {"C1": "apply_ai"}},
        )
        assert accepted_c1.status_code == 200, accepted_c1.text
        mixed_base = accepted_c1.json()
        second_names = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": mixed_base["revision"],
            "style_theme": "自然与一点幽默",
            "preference": "保留已确认名称的气质。",
        })
        assert second_names.status_code == 200, second_names.text
        second = second_names.json()
        assert second["constellation_source_attempt_ids"] == {
            "C1": None,
            **{f"C{index}": parent_attempt_id for index in range(2, 7)},
        }
        second_context = json.loads(provider.requests[-1]["messages"][1]["content"])
        assert second_context["target_content"][0]["effect"] == "第二版机制1"
        assert second_context["comparison_only_not_style_examples"]["C1"] == "手写名称一"

        second_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{second['attempt_id']}/apply",
            json={
                "expected_revision": mixed_base["revision"],
                "selections": [
                    {"target_id": f"C{index}", "candidate_index": 0, "decision": "APPLY"}
                    for index in range(1, 7)
                ],
            },
        )
        assert second_apply.status_code == 200, second_apply.text
        mixed_saved = second_apply.json()["draft"]
        assert mixed_saved["revision"] == mixed_base["revision"] + 1
        saved_items = {item["id"]: item for item in mixed_saved["draft"]["numeric"]["constellations"]}
        assert saved_items["C1"]["name"] == "整组二C1第一拍"
        assert saved_items["C1"]["effect"] == "第二版机制1"
        for index in range(2, 7):
            assert saved_items[f"C{index}"]["name"] == f"正式名称{index}"
            expected_saved_effect = c3_effect if index == 3 else f"正式效果{index}"
            assert saved_items[f"C{index}"]["effect"] == expected_saved_effect
        refreshed_parent = second_apply.json()["generation_run"]["authoring_numeric_proposal"]
        second_parent_items = {item["id"]: item for item in refreshed_parent["numeric"]["constellations"]}
        for index in range(2, 7):
            assert second_parent_items[f"C{index}"]["name"] == f"整组二C{index}第一拍"
        assert second_parent_items["C3"]["progression_modifiers"] == first_parent_items["C3"]["progression_modifiers"]
        assert mixed_saved["draft"]["numeric"]["values"] == mixed_base["draft"]["numeric"]["values"]

        stale = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{second['attempt_id']}/apply",
            json={
                "expected_revision": mixed_base["revision"],
                "selections": [{"target_id": "C1", "candidate_index": 1, "decision": "APPLY"}],
            },
        )
        assert stale.status_code == 409
        after_stale = client.get(draft_url).json()
        assert after_stale["revision"] == mixed_saved["revision"]
        assert after_stale["draft"] == mixed_saved["draft"]

        latest_revision = mixed_saved["revision"]
        single = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation",
            "target_id": "C2",
            "source_constellation_proposal_attempt_id": parent_attempt_id,
            "expected_revision": latest_revision,
            "style_theme": "自然",
            "preference": "只微调 C2。",
        })
        assert single.status_code == 200, single.text
        single_applied = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{single.json()['attempt_id']}/apply",
            json={"target_id": "C2", "candidate_index": 0, "expected_revision": latest_revision},
        )
        assert single_applied.status_code == 200, single_applied.text
        final_parent = single_applied.json()["generation_run"]["authoring_numeric_proposal"]
        final_c2 = next(item for item in final_parent["numeric"]["constellations"] if item["id"] == "C2")
        assert final_c2["name"] == "单项C2第一拍"
        assert final_c2["effect"] == "第二版机制2"
        assert len(provider.requests) == 6


@pytest.mark.parametrize("source_layer", ["pending", "saved"])
def test_constellation_name_reviews_sync_only_matching_name_across_sources(tmp_path, source_layer):
    """Either name review resolves only the same target, source layer, and proposal version."""
    from web.services.combat_designer import _authoring_c3_rule_values

    concept = _concept_v2()
    authoring = _authoring_response()
    c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
    saved_constellations = [
        {"id": f"C{index}", "name": f"正式名称{index}", "effect": f"正式效果{index}"}
        for index in range(1, 7)
    ]
    saved_constellations[2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    pending_numeric = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"待审名称{index}", "effect": f"待审机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    pending_numeric["constellations"][2].update({
        "effect": c3_effect,
        "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
    })
    group_response = _name_response(
        "constellation_group", None, [f"C{index}" for index in range(1, 7)], "整组",
    )
    group_names = {
        "C1": "匹配待审名称",
        "C2": "匹配草稿名称",
        "C3": "整组三号",
        "C4": "整组四号",
        "C5": "整组五号",
        "C6": "整组六号",
    }
    for item in group_response["items"]:
        item["candidates"][0]["name"] = group_names[item["target_id"]]

    def single_name(target_id: str, name: str) -> dict:
        response = _name_response("constellation", target_id, [target_id], "单项")
        response["items"][0]["candidates"][0]["name"] = name
        return response

    provider_responses = [
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ]
    if source_layer == "pending":
        provider_responses.append((json.dumps(pending_numeric, ensure_ascii=False), "stop"))
    provider_responses.extend([
        (json.dumps(group_response, ensure_ascii=False), "stop"),
        (json.dumps(single_name("C1", group_names["C1"]), ensure_ascii=False), "stop"),
        (json.dumps(single_name("C2", group_names["C2"]), ensure_ascii=False), "stop"),
    ])
    provider = FakeProvider(provider_responses)
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client, typed=True)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        seeded = {**initial["draft"], "numeric": {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [], "constellations": saved_constellations, "rotations": [],
        }}
        saved = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": seeded,
        })
        assert saved.status_code == 200, saved.text
        base = saved.json()

        parent_attempt_id = None
        if source_layer == "pending":
            pending = client.post(f"{draft_url}/propose-numeric", json={
                "expected_revision": base["revision"],
                "proposal_scope": "constellations",
                "redesign_existing": True,
            })
            assert pending.status_code == 200, pending.text
            parent_attempt_id = pending.json()["attempt_id"]
        group = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": base["revision"],
            "style_theme": "自然",
            "preference": "整组有差异。",
        })
        assert group.status_code == 200, group.text
        group_proposal = group.json()

        single_proposals = {}
        for target_id, name, source in (
            ("C1", group_names["C1"], parent_attempt_id),
            ("C2", group_names["C2"], parent_attempt_id),
        ):
            request = {
                "target_type": "constellation",
                "target_id": target_id,
                "expected_revision": base["revision"],
                "style_theme": "自然",
                "preference": "只处理名称。",
            }
            if source:
                request["source_constellation_proposal_attempt_id"] = source
            response = client.post(f"{draft_url}/propose-name", json=request)
            assert response.status_code == 200, response.text
            single_proposals[target_id] = response.json()

        single_c1 = single_proposals["C1"]
        accepted_lower = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{single_c1['attempt_id']}/apply",
            json={"target_id": "C1", "candidate_index": 0, "expected_revision": base["revision"]},
        )
        assert accepted_lower.status_code == 200, accepted_lower.text
        lower_result = accepted_lower.json()
        first_name_revision = base["revision"] + (source_layer == "saved")
        assert lower_result["draft"]["revision"] == first_name_revision
        lower_run = lower_result["generation_run"]
        synced_group = next(item for item in lower_run["authoring_name_proposals"] if item["attempt_id"] == group_proposal["attempt_id"])
        assert synced_group["applied_names"]["C1"] == group_names["C1"]
        assert synced_group["constellation_original_names"]["C1"] == group_names["C1"]
        if source_layer == "pending":
            assert lower_run["authoring_numeric_proposal"]["numeric"]["constellations"][0]["effect"] == "待审机制1"

        c2_endpoint = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{group_proposal['attempt_id']}/apply"
        accepted_upper = client.post(c2_endpoint, json={
            "expected_revision": first_name_revision,
            "selections": [{"target_id": "C2", "candidate_index": 0, "decision": "APPLY"}],
        })
        assert accepted_upper.status_code == 200, accepted_upper.text
        upper_result = accepted_upper.json()
        upper_name_revision = first_name_revision + (source_layer == "saved")
        assert upper_result["draft"]["revision"] == upper_name_revision
        if source_layer == "saved":
            saved_c2 = next(item for item in upper_result["draft"]["draft"]["numeric"]["constellations"] if item["id"] == "C2")
            assert saved_c2["name"] == group_names["C2"]
        synced_single_c2 = next(
            item for item in service._load_generation_run(run_id).audits
            if item.get("attempt_id") == single_proposals["C2"]["attempt_id"]
        )
        assert synced_single_c2["applied_names"]["C2"] == group_names["C2"]
        assert synced_single_c2["latest_applied_revision"] == upper_name_revision

        duplicate_single = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{single_proposals['C2']['attempt_id']}/apply",
            json={"target_id": "C2", "candidate_index": 0, "expected_revision": upper_name_revision},
        )
        assert duplicate_single.status_code == 409
        unchanged = client.get(draft_url).json()
        assert unchanged["revision"] == upper_name_revision

    assert len(provider.requests) <= 6


def test_constellation_group_naming_skips_items_without_mechanism_text(tmp_path):
    """An incomplete slot is reported and never gets an invented name target."""
    concept = _concept_v2()
    authoring = _authoring_response()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(_name_response("constellation_group", None, ["C1"], "闲聊"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        draft = copy.deepcopy(initial["draft"])
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": [
                {"id": f"C{index}", "name": f"旧名称{index}", "effect": "仅 C1 有机制" if index == 1 else ""}
                for index in range(1, 7)
            ],
            "rotations": [],
        }
        saved = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": draft,
        })
        assert saved.status_code == 200, saved.text
        proposal = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": saved.json()["revision"],
            "style_theme": "自由发挥",
            "preference": "",
        })
        assert proposal.status_code == 200, proposal.text
        assert proposal.json()["target_ids"] == ["C1"]
        assert set(proposal.json()["unavailable_constellation_targets"]) == {"C2", "C3", "C4", "C5", "C6"}
        request_context = json.loads(provider.requests[-1]["messages"][1]["content"])
        assert [item["target_id"] for item in request_context["target_content"]] == ["C1"]
        assert len(provider.requests) == 3


def test_constellation_group_keep_current_and_reject_leave_draft_untouched(tmp_path):
    """Keeping or rejecting a name group never accepts its pending mechanisms."""
    concept = _concept_v2()
    authoring = _authoring_response()
    numeric_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"待审命名源{index}", "effect": f"待审机制{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    first_names = _name_response("constellation_group", None, [f"C{index}" for index in range(1, 7)], "首组")
    second_names = _name_response("constellation_group", None, [f"C{index}" for index in range(1, 7)], "次组")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric_response, ensure_ascii=False), "stop"),
        (json.dumps(first_names, ensure_ascii=False), "stop"),
        (json.dumps(second_names, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client, typed=True)
        draft_url = _url(run_id)
        initial = client.get(draft_url).json()
        draft = copy.deepcopy(initial["draft"])
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": [
                {"id": f"C{index}", "name": f"正式旧名{index}", "effect": f"正式旧效果{index}"}
                for index in range(1, 7)
            ],
            "rotations": [],
        }
        seeded = client.put(draft_url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": draft,
        })
        assert seeded.status_code == 200, seeded.text
        base = seeded.json()
        numeric = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": base["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
        })
        assert numeric.status_code == 200, numeric.text
        parent_attempt_id = numeric.json()["attempt_id"]
        before_draft = client.get(draft_url).json()

        first = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": before_draft["revision"],
            "style_theme": "自然",
            "preference": "",
        })
        assert first.status_code == 200, first.text
        first_attempt_id = first.json()["attempt_id"]
        rejected = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{first_attempt_id}/reject"
        )
        assert rejected.status_code == 200, rejected.text
        assert client.get(draft_url).json()["draft"] == before_draft["draft"]
        assert rejected.json()["authoring_name_proposals"] == []
        assert rejected.json()["authoring_numeric_proposal"]["attempt_id"] == parent_attempt_id

        second = client.post(f"{draft_url}/propose-name", json={
            "target_type": "constellation_group",
            "target_id": None,
            "expected_revision": before_draft["revision"],
            "style_theme": "自然",
            "preference": "",
        })
        assert second.status_code == 200, second.text
        resolved = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{second.json()['attempt_id']}/apply",
            json={
                "expected_revision": before_draft["revision"],
                "selections": [
                    {"target_id": "C1", "candidate_index": 0, "decision": "APPLY"},
                    {"target_id": "C2", "decision": "KEEP_CURRENT"},
                ],
            },
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["draft"]["revision"] == before_draft["revision"]
        assert resolved.json()["draft"]["draft"] == before_draft["draft"]
        remaining = resolved.json()["generation_run"]["authoring_name_proposals"][0]
        assert remaining["applied_names"]["C1"] == "次组C1第一拍"
        assert remaining["kept_names"]["C2"] == "待审命名源2"
        parent = resolved.json()["generation_run"]["authoring_numeric_proposal"]
        parent_items = {item["id"]: item for item in parent["numeric"]["constellations"]}
        assert parent_items["C1"]["name"] == "次组C1第一拍"
        assert parent_items["C2"]["name"] == "待审命名源2"
