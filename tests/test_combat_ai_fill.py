"""AI fill is a confirmed local write, not authorization for another model call."""

from __future__ import annotations

import copy
from decimal import Decimal

import pytest
import test_combat_designer_staged_generation as staged
from fastapi.testclient import TestClient
from test_combat_review_repair import ReviewProvider, _scoped, _seed, _start, _step
from test_combat_single_skill_repair import SLOT, _failed_bridge, _missing_skill

from persistence.sqlite_store import PersistenceUnitOfWork
from web.app import create_app
from web.errors import WebApplicationError
from web.services import combat_designer as module
from web.services.combat_ai_fill import DraftFill

accepted_kit = staged.accepted_v6_for_skill_revision


def _request(before, issue=None):
    body = {
        "expected_revision": before["revision"],
        "scope": "current" if issue else "all",
        "confirmed_fill": True,
    }
    if issue:
        body["issue_scope"] = {key: issue[key] for key in ("field_path", "rule_code")}
    return body


def _saved(service, run_id, before, result):
    assert result["status"] == "FILLED", result.get("skipped")
    assert result["filled"] and all(isinstance(label, str) for label in result["filled"])
    assert isinstance(result["skipped"], list) and all(isinstance(label, str) for label in result["skipped"])
    record = result["draft"]
    assert record["draft_id"] == before["draft_id"]
    assert record["revision"] == before["revision"] + 1
    reloaded = service.get_authoring_draft(run_id)
    assert reloaded["revision"] == record["revision"]
    assert reloaded["draft"] == record["draft"]
    for key in ("creative_brief", "design_first_plan", "r_status"):
        assert record["draft"][key] == before["draft"][key]
    return record["draft"]


def test_fill_current_from_failed_bridge_is_one_confirmed_write_and_stale_replay_is_rejected(tmp_path):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    source = _failed_bridge(service, run_id, before, concept)
    path = f"/api/combat-designer/authoring-drafts/{before['draft_id']}/fill-from-ai"
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        body = _request(before, issue)
        response = client.post(path, json=body)
        assert response.status_code == 200, response.text
        saved = _saved(service, run_id, before, response.json())
        assert client.post(path, json=body).status_code == 409
    assert not provider.calls
    assert saved["core_concept"] is None
    assert saved["numeric"] == before["draft"]["numeric"]
    for slot, original in before["draft"]["skills"].items():
        assert saved["skills"][slot] == original
    actions = saved["skills"][SLOT]["typed_mechanic"]["actions"]
    assert [action["kind"] for action in actions] == ["damage", "state_apply"]
    assert actions[-1]["reference_id"] == "direct_mark"
    assert [state["state_id"] for state in saved["typed_states"]] == ["direct_mark"]
    assert len(saved["states"]) == 1
    assert service.get_authoring_draft(run_id)["revision"] == before["revision"] + 1
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(source.run_id) == source


def test_fill_missing_name_keeps_conflicting_original_prose_and_mechanics(tmp_path):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path, field="name")
    _failed_bridge(service, run_id, before, concept)
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    saved = _saved(service, run_id, before, result)
    expected = copy.deepcopy(before["draft"])
    expected["skills"][SLOT]["name"] = "basic_attack历史技能"
    assert saved == expected
    assert not provider.calls


@pytest.mark.parametrize("status", ["READY", "COMPLETED"])
def test_fill_all_uses_only_already_completed_steps_and_never_resumes_generation(tmp_path, status):
    provider = ReviewProvider()
    service, run_id, before = _seed(
        tmp_path, provider, valid=True, missing_numeric=("resource_gain",), missing_constellations=("C1", "C6"),
    )
    preview = _step(service, run_id, _start(service, run_id, before))
    if status == "COMPLETED":
        preview = _step(service, run_id, preview)
    assert preview["status"] == status and preview["can_apply"]
    calls = len(provider.calls)
    assert calls == (2 if status == "COMPLETED" else 1)
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before))
    saved = _saved(service, run_id, before, result)
    assert len(provider.calls) == calls
    assert saved["skills"] == before["draft"]["skills"]
    assert saved["core_concept"] == before["draft"]["core_concept"]
    numeric = saved["numeric"]
    prior = before["draft"]["numeric"]
    rows = {row["id"]: row for row in numeric["constellations"]}
    assert rows["C1"]["name"] == "新星序1"
    assert rows["C6"]["name"] == "新星序6"
    for row in prior["constellations"]:
        assert rows[row["id"]] == row
    for value in prior["values"]:
        assert value in numeric["values"]
    if status == "READY":
        assert numeric["values"] == prior["values"]
        assert any(issue["field_path"] == "numeric.values.e.resource_gain"
                   for issue in result["draft"]["validation"]["issues"])
    else:
        assert len(numeric["values"]) == len(prior["values"]) + 1
        assert not result["draft"]["validation"]["issues"]
    assert service.get_authoring_review_repair(run_id) is None


@pytest.mark.parametrize("discarded", [False, True])
def test_fill_neither_runs_an_unstarted_preview_nor_resurrects_discarded_work(tmp_path, discarded):
    service, run_id, before, issue, provider, _ = _missing_skill(tmp_path)
    preview = _scoped(service, run_id, before, issue)
    if discarded:
        preview = _step(service, run_id, preview)
        assert preview["can_apply"]
        service.discard_authoring_review_repair(run_id, preview["repair_id"])
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before))
    assert result["status"] == "UNCHANGED" and not result["filled"]
    assert result["draft"]["revision"] == before["revision"]
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert len(provider.calls) == int(discarded)


def test_fill_current_uses_a_pending_single_skill_without_another_call(tmp_path):
    service, run_id, before, issue, provider, _ = _missing_skill(tmp_path)
    preview = _step(service, run_id, _scoped(service, run_id, before, issue))
    assert preview["status"] == "COMPLETED"
    assert len(provider.calls) == 1
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    saved = _saved(service, run_id, before, result)
    assert saved["skills"][SLOT]["name"] == provider.output["skill"]["name"]
    assert saved["skills"][SLOT]["typed_mechanic"]["actions"][0]["kind"] == "damage"
    assert saved["core_concept"] is None
    assert saved["numeric"] == before["draft"]["numeric"]
    assert len(provider.calls) == 1
    assert service.get_authoring_review_repair(run_id) is None


def test_fill_current_does_not_apply_other_completed_items_in_the_same_preview(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_constellations=("C1", "C6"))
    preview = _step(service, run_id, _start(service, run_id, before))
    assert preview["status"] == "COMPLETED" and len(provider.calls) == 1
    issue = next(i for i in before["validation"]["issues"] if i["field_path"] == "numeric.constellations[5]")
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    saved = _saved(service, run_id, before, result)
    rows = {row["id"]: row for row in saved["numeric"]["constellations"]}
    assert rows["C6"]["name"] == "新星序6"
    assert "C1" not in rows
    assert len(provider.calls) == 1
    assert saved["skills"] == before["draft"]["skills"]
    assert saved["numeric"]["values"] == before["draft"]["numeric"]["values"]
    # A double-click carries the old revision. Refusing it must not consume
    # the other authorized row that was deliberately left pending.
    with pytest.raises(WebApplicationError) as replay:
        service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    assert replay.value.status_code == 409
    pending = result["draft"]
    c1 = next(i for i in pending["validation"]["issues"] if i["field_path"] == "numeric.constellations[0]")
    second = service.fill_authoring_draft_from_ai(before["draft_id"], _request(pending, c1))
    completed = _saved(service, run_id, pending, second)
    expected = copy.deepcopy(saved["numeric"])
    final_rows = completed["numeric"]["constellations"]
    assert final_rows[0]["id"] == "C1" and final_rows[0]["name"] == "新星序1"
    assert final_rows[1:] == expected["constellations"]
    assert completed["numeric"]["values"] == expected["values"]
    assert completed["skills"] == saved["skills"]
    assert len(provider.calls) == 1


def test_fill_does_not_recover_explicitly_discarded_constellations(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_constellations=("C1", "C6"))
    preview = _step(service, run_id, _start(service, run_id, before))
    assert preview["status"] == "COMPLETED" and len(provider.calls) == 1
    service.discard_authoring_review_repair(run_id, preview["repair_id"])
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before))
    assert result["status"] == "UNCHANGED" and not result["filled"]
    assert result["draft"]["revision"] == before["revision"]
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert len(provider.calls) == 1


def test_fill_numeric_curve_distinguishes_zero_anchors_from_absent_anchors(tmp_path):
    provider = ReviewProvider()
    _, _, before = _seed(tmp_path, provider, valid=True)
    source = module.CombatAuthoringDraftV1.model_validate(before["draft"])
    row = next(item for item in source.numeric.values if item.level_values)
    for level_12, level_15 in ((None, None), (Decimal(0), None), (None, Decimal(0))):
        target = source.model_copy(deep=True)
        entry = next(item for item in target.numeric.values if item.target_id == row.target_id)
        entry.level_values = []
        entry.level_12, entry.level_15 = level_12, level_15
        untouched = target.model_copy(deep=True)
        fill = DraftFill(target, f"numeric.values.{entry.authoring_id}")
        fill.add_values(source)
        if level_12 is None and level_15 is None:
            assert fill.filled and fill.draft == source
        else:
            assert fill.draft == untouched
            assert not fill.filled
    assert not provider.calls


@pytest.mark.parametrize("mismatch", ["missing_state", "malformed_action"])
def test_fill_recovers_readable_skill_text_but_never_attests_unusable_actions(tmp_path, mismatch):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    _failed_bridge(service, run_id, before, concept, mismatch=mismatch)
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    saved = _saved(service, run_id, before, result)
    assert result["skipped"]
    skill = saved["skills"][SLOT]
    assert skill["name"] == "basic_attack历史技能"
    assert skill["description"] == "basic_attack 的历史机制说明。"
    assert skill["trigger"] == "技能触发时。"
    assert skill["actions"] == []
    assert skill["required_numeric_fields"] == []
    assert skill["typed_mechanic"] is None and skill["mechanic_binding_fingerprint"] is None
    assert any(item["field_path"] == f"skills.{SLOT}.actions" and item["rule_code"] == "FIELD_REQUIRED"
               for item in result["draft"]["validation"]["issues"])
    assert {key: value for key, value in saved["skills"].items() if key != SLOT} == before["draft"]["skills"]
    for key in ("core_concept", "typed_states", "states", "numeric", "typed_mechanic_program"):
        assert saved[key] == before["draft"][key]
    assert not provider.calls


@pytest.mark.parametrize("mismatch", ["character", "draft", "future_revision", "slot", "truncated"])
def test_fill_ignores_unauthorized_or_incomplete_skill_evidence(tmp_path, monkeypatch, mismatch):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    if mismatch in {"draft", "future_revision"}:
        # Keep a well-formed bridge with internally consistent evidence. Its
        # source identity, not a malformed artifact, must exclude the result.
        prepare = service._prepare_staged_generation

        def other_binding(request):
            prepared = prepare(request)
            context = prepared["character_context"]
            for key in (module._CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY, module._AUTHORING_BRIDGE_SCOPE_KEY):
                if mismatch == "draft":
                    context[key]["draft_id"] = "combat-kit-" + "a" * 32
                else:
                    context[key]["revision"] = before["revision"] + 1
            return prepared

        monkeypatch.setattr(service, "_prepare_staged_generation", other_binding)
    source = _failed_bridge(service, run_id, before, concept, mismatch=mismatch)
    assert module._authoring_bridge_scope(source)
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    assert result["status"] == "UNCHANGED"
    assert result["filled"] == []
    assert result["skipped"]
    assert result["draft"]["revision"] == before["revision"]
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert not provider.calls


def test_fill_reads_accepted_same_draft_history_without_replacing_a_later_edit(accepted_kit):
    _, provider, service, _, record, _ = accepted_kit
    calls = len(provider.requests)
    draft = copy.deepcopy(record["draft"])
    skill = draft["skills"][SLOT]
    original_name = skill["name"]
    assert original_name
    skill.update(name="", description="采纳后人工补充的说明。", typed_mechanic=None, mechanic_binding_fingerprint=None)
    with PersistenceUnitOfWork(service.database_path) as unit:
        old = unit.combat_skillkit_drafts.get(record["draft_id"])
        unit.combat_skillkit_drafts.update(
            old.draft_id, old.revision, payload=draft, source_fingerprint=old.source_fingerprint,
        )
    before = service.get_authoring_draft_by_id(record["draft_id"])
    issue = next(item for item in before["validation"]["issues"] if item["field_path"] == f"skills.{SLOT}.name")
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    assert result["status"] == "FILLED"
    restored = service.get_authoring_draft_by_id(record["draft_id"])
    assert restored["revision"] == before["revision"] + 1
    expected = copy.deepcopy(before["draft"])
    expected["skills"][SLOT]["name"] = original_name
    assert restored["draft"] == expected
    assert len(provider.requests) == calls


def test_fill_only_reads_selected_prose_from_confirmed_plan_without_inventing_actions(tmp_path):
    service, run_id, record, _, provider, _ = _missing_skill(tmp_path)
    draft = copy.deepcopy(record["draft"])
    # Both slots are empty and both have labelled text. The current-item
    # authorization covers only the attack in the reviewed manuscript.
    del draft["skills"]["passive"]
    draft["design_first_plan"]["reviewed_markdown"] = (
        "# 合成策划稿\n\n## 普通攻击\n"
        "- 技能名称：折光\n- 说明：向前挥出一道光弧。\n- 触发条件：按下普攻键。\n\n"
        "## 被动\n- 技能名称：余辉\n- 说明：仅供另一项审核。\n"
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        old = unit.combat_skillkit_drafts.get(record["draft_id"])
        unit.combat_skillkit_drafts.update(
            old.draft_id, old.revision, payload=draft, source_fingerprint=old.source_fingerprint,
        )
    before = service.get_authoring_draft(run_id)
    issue = next(item for item in before["validation"]["issues"] if item["field_path"] == f"skills.{SLOT}")
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    saved = _saved(service, run_id, before, result)
    expected = copy.deepcopy(before["draft"])
    expected["skills"][SLOT] = {
        "name": "折光", "description": "向前挥出一道光弧。", "trigger": "按下普攻键。",
        "actions": [], "required_numeric_fields": [], "typed_mechanic": None, "mechanic_binding_fingerprint": None,
    }
    assert saved == expected
    assert any(item["field_path"] == f"skills.{SLOT}.actions" for item in result["draft"]["validation"]["issues"])
    assert not provider.calls


def test_failed_whole_kit_yields_valid_fields_without_running_its_missing_stages(tmp_path, monkeypatch):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    prepare = service._prepare_staged_generation

    def whole_kit(request):
        # The full-generation endpoint has no legacy slot whitelist.
        return prepare({key: value for key, value in request.items() if key != "authoring_bridge"})

    monkeypatch.setattr(service, "_prepare_staged_generation", whole_kit)
    source = _failed_bridge(service, run_id, before, concept, mismatch="malformed_action")
    assert module._authoring_bridge_scope(source) is None
    result = service.fill_authoring_draft_from_ai(before["draft_id"], _request(before, issue))
    saved = _saved(service, run_id, before, result)
    assert saved["skills"][SLOT]["name"] == "basic_attack历史技能"
    assert saved["skills"][SLOT]["actions"] == []
    assert saved["core_concept"] is None
    assert saved["numeric"] == before["draft"]["numeric"]
    assert result["skipped"] and not provider.calls


def test_reviewed_constellations_require_unique_explicit_levels_and_preserve_the_text():
    from web.services.combat_ai_fill import reviewed_constellations

    levels = reviewed_constellations(
        "## 命座\n### C1 · 晨雾\n提升伤害。\n### C2 · 重复\n甲\n### C2 · 另一份\n乙\n"
        "### C4\n没有名称\n## 说明\n### C5 · 假标题\n不属于命座。"
    )
    assert [(level.id, level.name, level.effect) for level in levels] == [("C1", "晨雾", "提升伤害。")]


def test_fill_rejects_unconfirmed_ambiguous_or_client_authored_inputs(tmp_path):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    _failed_bridge(service, run_id, before, concept)
    valid = _request(before, issue)
    invalid = [
        {k: v for k, v in valid.items() if k != "confirmed_fill"},
        {**valid, "confirmed_fill": False},
        {**valid, "confirmed_fill": 1},
        {**valid, "expected_revision": True},
        {**valid, "scope": "any"},
        {k: v for k, v in valid.items() if k != "issue_scope"},
        {**valid, "issue_scope": {**valid["issue_scope"], "override": True}},
        {**valid, "draft": before["draft"]},
        {**valid, "authorized_provider_call": True},
    ]
    for body in invalid:
        with pytest.raises(WebApplicationError) as rejected:
            service.fill_authoring_draft_from_ai(before["draft_id"], body)
        assert rejected.value.status_code in {400, 403, 409, 422}
    reloaded = service.get_authoring_draft(run_id)
    assert reloaded["revision"] == before["revision"]
    assert reloaded["draft"] == before["draft"]
    assert not provider.calls
