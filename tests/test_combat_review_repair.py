"""Exercise the persisted review-only repair workflow using synthetic draft sources."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from combat_typed_fixtures import bound_draft, typed_damage, typed_skill
from fastapi.testclient import TestClient
from test_combat_mechanic_recovery import _seed_sanitized_history, _stage_b_recovery_response
from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

from agents.models import ModelUsage
from agents.provider_protocol import ProviderCompletion
from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import CombatAuthoringNumericIRV1
from persistence.sqlite_store import PersistenceUnitOfWork
from web.app import create_app
from web.errors import WebApplicationError
from web.services import combat_designer as module


class ReviewProvider:
    def __init__(self, *, fail_numeric: bool = False):
        self.calls = []
        self.fail_numeric = fail_numeric

    def complete(self, **request):
        payload = json.loads(request["messages"][-1]["content"])
        self.calls.append(payload)
        if payload.get("repair_target_id"):
            if self.fail_numeric:
                raise RuntimeError("synthetic failure")
            target_id = payload["repair_target_id"]
            target = next(item for item in payload["mechanism_reference_catalog"]["targets"] if item["key"] == target_id)
            output = _numeric_proposal_with_basis({
                "values": [{
                    "authoring_id": target_id, "target_id": target_id,
                    "label": "固定消耗电荷", "value": "2", "unit": target["allowed_units"][0],
                }],
                "constellations": [], "rotations": [],
            })
        elif payload.get("target_constellation_id"):
            target = payload["target_constellation_id"]
            output = {
                "schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [],
                "constellations": [{
                    "id": target, "name": "回光", "effect": "" if target == "C3" else "命中时令已有技能伤害提高。",
                }],
            }
        elif payload.get("proposal_scope") == "constellations":
            output = {
                "schema_version": "combat_authoring_numeric_ir_v1", "values": [], "rotations": [],
                "constellations": [{"id": f"C{index}", "name": f"新星序{index}",
                                    "effect": "" if index == 3 else "补全现有机制。"}
                                   for index in range(1, 7)],
            }
        else:
            output = _stage_b_recovery_response()
            q = output["skills"]["q"]
            q["actions"] = [
                {"kind": "resource_spend", "timing_intent": "activation",
                 "trigger_text": "施放时清空残存电荷", "target": "self",
                 "detail": "消耗固定电荷", "resource": {"namespace": "resource", "id": "charge"},
                 "spend_policy": "FIXED"},
            ]
            output["skills"] = {"q": q}
            output["states"] = []
        return ProviderCompletion(
            text=json.dumps(output, ensure_ascii=False), finish_reason="stop",
            usage=ModelUsage(input_tokens=200, output_tokens=100, total_tokens=300),
            request_id="fake-review-repair", http_status=200,
        )


def _seed(tmp_path, provider, *, valid=False, missing_numeric=(), missing_constellations=()):
    service, previous = _seed_sanitized_history(tmp_path, provider)
    run_id = uuid4().hex
    resource = {
        "resource_id": "charge", "name": "电荷", "purpose": "合成资源。",
        "gained_by_slots": ["e"], "spent_by_slots": ["q"], "accumulates": True,
    }
    spend = {"kind": "resource_spend", "machine_event": "on_use",
             "trigger_text": "施放时清空残存电荷", "target": "self", "reference_id": "charge",
             "spend_policy": "FIXED" if valid else "ALL_AVAILABLE"}
    if not valid:
        spend["receipt_ref"] = "q_spend_receipt"
    skills = {slot: typed_skill(slot, [typed_damage(f"{slot} 伤害")])
              for slot in ("basic_attack", "passive")}
    skills["e"] = typed_skill("e", [
        {"kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中积累电荷",
         "target": "self", "reference_id": "charge"},
    ])
    skills["q"] = typed_skill("q", [spend])
    skills["support"] = typed_skill("support", [
        {"kind": "team_followup", "machine_event": None, "trigger_text": "跨行动延迟协同",
         "target": "team", "detail": "现有 Runtime 不支持跨行动延迟结算。"},
    ])
    draft = bound_draft(resources=[resource], skills=skills, run_id=previous.run_id)
    draft.character_name = "合成角色"
    draft.r_status = "NO_SKILL"
    catalog = build_authoring_numeric_catalog(draft)
    values = []
    for target_id, target in catalog.targets.items():
        if not target.get("eligible", True) or not target.get("required") or target.get("fixed_value") is not None:
            continue
        if target["kind"] in missing_numeric:
            continue
        item = {"authoring_id": target_id, "target_id": target_id, "target_fingerprint": target["source_fingerprint"],
                "label": target["purpose"][:120], "value": "10", "unit": target["allowed_units"][0]}
        if target["growth_policy"] == "REQUIRED":
            item.update(level_12="21", level_15="24", level_values=[str(10 + index) for index in range(15)])
        values.append(item)
    draft.numeric = module._authoring_numeric_with_fixed_constellation_structure(
        CombatAuthoringNumericIRV1.model_validate({
            "values": values,
            "constellations": [{"id": f"C{index}", "name": f"星序{index}", "effect": "强化已有技能。"}
                               for index in range(1, 7) if f"C{index}" not in missing_constellations],
            "rotations": [],
        }), include_r=False, skills=draft.skills,
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        old = unit.combat_skillkit_generation_runs.get(previous.run_id)
        record = next(item for item in unit.combat_skillkit_drafts.list() if item.payload["run_id"] == previous.run_id)
        payload = draft.model_dump(mode="json")
        payload["design_first_plan"] = {
            "schema_version": "combat_design_first_saved_plan_v1", "source_run_id": run_id,
            "source_fingerprint": old.source_fingerprint, "original_markdown": "# Plan",
            "reviewed_markdown": "# Plan", "saved_at": old.created_at, "engineering_status": "NOT_ENGINEERED",
        }
        record = unit.combat_skillkit_drafts.update(record.draft_id, record.revision, payload=payload,
                                                   source_fingerprint=old.source_fingerprint)
        run = unit.combat_skillkit_generation_runs.create(
            run_id, character_id=old.character_id, source_fingerprint=old.source_fingerprint,
            brief=old.brief, character_context=old.character_context, provider=old.provider,
            model=old.model, scope=["all", module._PRODUCT_WORKBENCH_SCOPE, module._V6_DESIGN_FIRST_SCOPE],
            base_kit=old.base_kit, pipeline_version=6,
        )
        unit.combat_skillkit_generation_runs.update(
            run_id, expected_revision=run.revision, status="SUCCEEDED", current_stage="human_review",
            audits=[{"stage": "design_first_review", "outcome": "CONFIRMED", "draft_id": record.draft_id}],
        )
    return service, run_id, service.get_authoring_draft(run_id)


def _start(service, run_id, before):
    return service.start_authoring_review_repair(run_id, {
        "expected_revision": before["revision"], "authorized_provider_call": True,
    })


def _step(service, run_id, preview):
    return service.step_authoring_review_repair(run_id, preview["repair_id"], {
        "expected_revision": preview["expected_revision"], "expected_step": len(preview["steps"]),
    })


def _scoped(service, run_id, before, issue):
    return service.start_authoring_review_repair(run_id, {
        "expected_revision": before["revision"], "expected_draft_id": before["draft_id"],
        "authorized_provider_call": True, "batch_numeric_targets": True,
        "issue_scope": {key: issue[key] for key in ("field_path", "rule_code")},
    })


@pytest.mark.parametrize("field_path", [
    "numeric.constellations[0]", "numeric.constellations[2]", "numeric.values.e.resource_gain",
])
def test_problem_center_scoped_repair_stages_only_the_requested_item(tmp_path, field_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(
        tmp_path, provider, valid=True, missing_numeric=("resource_gain", "resource_spend"),
        missing_constellations=("C1", "C3", "C6") if "constellations" in field_path else (),
    )
    issue = next(item for item in before["validation"]["issues"] if item["field_path"] == field_path)
    preview = _scoped(service, run_id, before, issue)
    assert preview["remaining_issues"] == [issue]
    final = _step(service, run_id, preview)
    assert final["status"] == "COMPLETED", final
    assert final["remaining_issues"] == []
    assert len(provider.calls) == 1
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert service.get_authoring_review_repair(run_id)["issue_scope"]["field_path"] == field_path
    with pytest.raises(WebApplicationError):
        _step(service, run_id, preview)
    assert len(provider.calls) == 1
    saved = service.apply_authoring_review_repair(run_id, final["repair_id"], {
        "expected_revision": before["revision"], "confirm_apply": True,
    })
    assert saved["validation"]["issues"] == [i for i in before["validation"]["issues"] if i != issue]
    assert saved["draft"]["skills"] == before["draft"]["skills"]
    if "constellations" in field_path:
        expected = "C3" if field_path.endswith("[2]") else "C1"
        assert provider.calls[0]["target_constellation_id"] == expected
        assert saved["draft"]["numeric"]["values"] == before["draft"]["numeric"]["values"]
        for item in before["draft"]["numeric"]["constellations"]:
            assert item in saved["draft"]["numeric"]["constellations"]
    else:
        assert provider.calls[0]["repair_target_id"].startswith("resource_e_")
        assert saved["draft"]["numeric"]["constellations"] == before["draft"]["numeric"]["constellations"]


def test_problem_center_single_mechanic_does_not_chain_new_numeric_work(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, missing_constellations=("C1",))
    issue = next(i for i in before["validation"]["issues"] if i["rule_code"] == "TYPED_MECHANIC_CONTRACT_INVALID")
    final = _step(service, run_id, _scoped(service, run_id, before, issue))
    assert final["status"] == "COMPLETED", final
    assert len(provider.calls) == 1
    assert provider.calls[0]["recovery_scope"]["skill_slots_that_may_be_suggested"] == ["q"]
    saved = service.apply_authoring_review_repair(run_id, final["repair_id"], {
        "expected_revision": before["revision"], "confirm_apply": True,
    })
    assert saved["draft"]["numeric"] == before["draft"]["numeric"]
    assert any(i["rule_code"] == "NUMERIC_MECHANIC_COVERAGE_REQUIRED" for i in saved["validation"]["issues"])


def test_scoped_missing_numeric_stops_before_call_when_constellations_are_incomplete(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_numeric=("resource_gain",),
                                    missing_constellations=("C4",))
    issue = next(i for i in before["validation"]["issues"] if i["rule_code"] == "NUMERIC_MECHANIC_COVERAGE_REQUIRED")
    final = _step(service, run_id, _scoped(service, run_id, before, issue))
    assert final["status"] == "STOPPED"
    assert final["steps"][0]["reason_code"] == "COMBAT_AUTHORING_CONSTELLATIONS_REQUIRED"
    assert not provider.calls
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]


def test_review_repair_stops_if_a_candidate_arrives_before_a_step(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_constellations=("C6",))
    preview = _start(service, run_id, before)
    with PersistenceUnitOfWork(service.database_path) as unit:
        repo = unit.combat_skillkit_generation_runs
        original = repo.get(run_id)
        snapshot = {"draft_id": before["draft_id"], "revision": before["revision"]}
        candidate = repo.create(
            uuid4().hex, character_id=original.character_id, source_fingerprint=original.source_fingerprint,
            brief=original.brief, character_context={module._CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY: snapshot},
            provider=original.provider, model=original.model, scope=["all", module._PRODUCT_WORKBENCH_SCOPE],
            base_kit=original.base_kit, pipeline_version=6,
        )
        repo.update(candidate.run_id, expected_revision=candidate.revision, status="SUCCEEDED", current_stage="human_review")
    with pytest.raises(WebApplicationError) as conflict:
        _step(service, run_id, preview)
    assert conflict.value.status_code == 409
    assert "待审核的完整候选" in conflict.value.message
    assert not provider.calls
    assert service.get_authoring_draft(run_id)["revision"] == before["revision"]


def test_review_repair_refuses_to_overlap_another_generation_for_same_character(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_constellations=("C6",))
    preview = _start(service, run_id, before)
    with PersistenceUnitOfWork(service.database_path) as unit:
        repo = unit.combat_skillkit_generation_runs
        original = repo.get(run_id)
        repo.create(
            uuid4().hex, character_id=original.character_id, source_fingerprint=original.source_fingerprint,
            brief=original.brief, character_context=original.character_context, provider=original.provider,
            model=original.model, scope=original.scope, base_kit=original.base_kit, pipeline_version=6,
        )
    with pytest.raises(WebApplicationError) as blocked:
        _step(service, run_id, preview)
    assert blocked.value.status_code == 409
    assert "生成任务" in blocked.value.message
    assert service.get_authoring_review_repair(run_id) == preview
    assert not provider.calls


@pytest.mark.parametrize("start_before_proposal", [False, True])
def test_review_repair_defers_to_saved_proposal_without_accepting_or_regenerating(tmp_path, start_before_proposal):
    """A proposal may arrive between review creation and the first paid step."""
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_constellations=("C1",))
    preview = _start(service, run_id, before) if start_before_proposal else None
    proposal = service.propose_authoring_numeric(run_id, {
        "expected_revision": before["revision"], "proposal_scope": "constellations",
    })
    assert proposal["status"] == "REVIEW_REQUIRED"
    with pytest.raises(WebApplicationError) as blocked:
        if preview:
            _step(service, run_id, preview)
        else:
            _start(service, run_id, before)
    assert blocked.value.status_code == 409
    assert "提案" in blocked.value.message
    assert len(provider.calls) == 1
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert service.get_authoring_review_repair(run_id) == preview


def test_problem_center_refuses_stale_or_unverified_issue_scopes(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_constellations=("C6",))
    valid = before["validation"]["issues"][0]
    args = {"expected_revision": before["revision"], "authorized_provider_call": True}
    for forged in [
        {"expected_draft_id": "other-draft"},
        {"issue_scope": None},
        {"issue_scope": {}},
        {"issue_scope": {"field_path": valid["field_path"], "rule_code": "FIX_EVERYTHING"}},
        {"issue_scope": {"field_path": "numeric.constellations[0]", "rule_code": "FIELD_REQUIRED"}},
    ]:
        with pytest.raises(WebApplicationError):
            service.start_authoring_review_repair(run_id, {**args, **forged})
    assert not provider.calls
    assert service.get_authoring_review_repair(run_id) is None


def test_scoped_prepass_only_rebinds_the_selected_value_without_a_model(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True)
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.get(before["draft_id"])
        payload = json.loads(json.dumps(record.payload))
        first, second = payload["numeric"]["values"][:2]
        first["target_fingerprint"] = second["target_fingerprint"] = "0" * 64
        unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=payload, source_fingerprint=record.source_fingerprint,
        )
    stale = service.get_authoring_draft(run_id)
    current = next(issue for issue in stale["validation"]["issues"]
                   if issue["rule_code"] == "NUMERIC_TARGET_SOURCE_CHANGED" and issue["authoring_id"] == first["authoring_id"])
    preview = _scoped(service, run_id, stale, current)
    final = _step(service, run_id, preview)
    assert final["status"] == "COMPLETED"
    assert final["steps"][0]["kind"] == "deterministic"
    saved = service.apply_authoring_review_repair(run_id, final["repair_id"], {
        "expected_revision": stale["revision"], "confirm_apply": True,
    })
    assert not provider.calls
    assert saved["draft"]["numeric"]["values"][0] == before["draft"]["numeric"]["values"][0]
    assert saved["draft"]["numeric"]["values"][1] == second


def test_problem_center_rejects_model_edit_to_neighbouring_action(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider)
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.get(before["draft_id"])
        draft = module.CombatAuthoringDraftV1.model_validate(record.payload)
        old = draft.skills["q"]
        mechanic = old.typed_mechanic.model_copy(update={
            "actions": [*old.typed_mechanic.actions, module.SkillMechanicIRV2.model_validate(
                typed_skill("q", [typed_damage("既有的单独伤害")])
            ).actions[0]],
        })
        draft.skills["q"] = module.bind_authoring_skill_mechanic(old, mechanic)
        unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=draft.model_dump(mode="json"),
            source_fingerprint=record.source_fingerprint,
        )
    saved = service.get_authoring_draft(run_id)
    issue = next(i for i in saved["validation"]["issues"] if i["rule_code"] == "TYPED_MECHANIC_CONTRACT_INVALID")
    preview = _scoped(service, run_id, saved, issue)
    final = _step(service, run_id, preview)
    assert final["status"] == "STOPPED"
    assert not final["can_apply"]
    assert "改写其他动作" in final["stop_reason"]
    assert service.get_authoring_draft(run_id)["draft"] == saved["draft"]
    assert len(provider.calls) == 1


@pytest.mark.parametrize("fail_numeric", [False, True])
def test_review_repair_stages_dependencies_and_saves_only_on_confirmation(tmp_path, fail_numeric):
    provider = ReviewProvider(fail_numeric=fail_numeric)
    service, run_id, before = _seed(tmp_path, provider)
    assert [issue["rule_code"] for issue in before["validation"]["issues"]] == ["TYPED_MECHANIC_CONTRACT_INVALID"]
    preview = _start(service, run_id, before)
    assert preview["status"] == "READY"
    assert not provider.calls
    first = _step(service, run_id, preview)
    assert first["status"] == "READY", first
    assert any("ALL_AVAILABLE → FIXED" in item for item in first["steps"][0]["changes"])
    assert {issue["rule_code"] for issue in first["remaining_issues"]} == {"NUMERIC_MECHANIC_COVERAGE_REQUIRED"}
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert len(provider.calls) == 1
    assert provider.calls[0]["recovery_scope"]["fields_by_source"] == {"skills.q": ["actions"]}
    assert provider.calls[0]["recovery_scope"]["skill_slots_that_may_be_suggested"] == ["q"]
    final = _step(service, run_id, first)
    assert len(provider.calls) == 2
    assert final["status"] == ("STOPPED" if fail_numeric else "COMPLETED"), final
    assert final["can_apply"]
    assert service.get_authoring_draft(run_id)["revision"] == before["revision"]
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert service.get_authoring_review_repair(run_id) == final
    assert final["runtime_gaps"] == before["runtime_gaps"]
    assert any(gap["rule_code"] == "ACTION_RUNTIME_EVENT_GAP" for gap in final["runtime_gaps"])
    assert final["unchanged"]["values"] == len(before["draft"]["numeric"]["values"])
    assert final["unchanged"]["constellations"] == 6
    with pytest.raises(WebApplicationError) as stale:
        service.apply_authoring_review_repair(run_id, final["repair_id"], {
            "expected_revision": before["revision"] + 1, "confirm_apply": True,
        })
    assert stale.value.status_code == 409
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    saved = service.apply_authoring_review_repair(run_id, final["repair_id"], {
        "expected_revision": before["revision"], "confirm_apply": True,
    })
    assert saved["revision"] == before["revision"] + 1
    assert saved["draft"]["numeric"]["constellations"] == before["draft"]["numeric"]["constellations"]
    for value in before["draft"]["numeric"]["values"]:
        assert value in saved["draft"]["numeric"]["values"]
    assert saved["runtime_gaps"] == before["runtime_gaps"]
    assert not saved["creative_finalized"]
    assert bool(saved["validation"]["issues"]) is fail_numeric
    assert service.get_authoring_review_repair(run_id) is None
    assert len(provider.calls) == 2


def test_review_repair_requires_consent_and_rejects_stale_revision(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider)
    with pytest.raises(WebApplicationError):
        service.start_authoring_review_repair(run_id, {"expected_revision": before["revision"]})
    preview = _start(service, run_id, before)
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.get(before["draft_id"])
        unit.combat_skillkit_drafts.update(record.draft_id, record.revision, payload=record.payload, source_fingerprint=record.source_fingerprint)
    with pytest.raises(WebApplicationError) as error:
        _step(service, run_id, preview)
    assert error.value.status_code == 409
    assert service.get_authoring_review_repair(run_id)["status"] == "STALE"
    discarded = service.discard_authoring_review_repair(run_id, preview["repair_id"])
    assert discarded["status"] == "DISCARDED"
    assert service.get_authoring_review_repair(run_id) is None
    assert service.get_authoring_draft(run_id)["revision"] == before["revision"] + 1
    assert not provider.calls


def test_runtime_gaps_alone_do_not_trigger_ai(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True)
    assert before["runtime_gaps"]
    assert not before["validation"]["issues"], before["validation"]["issues"]
    with pytest.raises(WebApplicationError):
        _start(service, run_id, before)
    assert not provider.calls


def test_review_repair_route_fills_missing_constellations_and_multiple_numeric_targets(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True,
                                    missing_numeric=("resource_gain", "resource_spend"), missing_constellations=("C3", "C6"))
    path = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/review-repair"
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        assert client.get(path).json() is None
        denied = client.post(path, json={"expected_revision": before["revision"]})
        assert denied.status_code == 403
        response = client.post(path, json={"expected_revision": before["revision"], "authorized_provider_call": True})
        assert response.status_code == 200, response.text
        preview = response.json()
        repair = f"{path}/{preview['repair_id']}"
        for expected_step in range(3):
            response = client.post(f"{repair}/step", json={"expected_revision": before["revision"], "expected_step": expected_step})
            assert response.status_code == 200, response.text
            preview = response.json()
            assert preview["status"] == ("COMPLETED" if expected_step == 2 else "READY"), preview
            assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
        assert [step["kind"] for step in preview["steps"]] == ["constellations", "numbers", "numbers"]
        assert len(provider.calls) == 3
        assert client.get(path).json() == preview
        duplicate = client.post(f"{repair}/step", json={"expected_revision": before["revision"], "expected_step": 2})
        assert duplicate.status_code == 409
        assert len(provider.calls) == 3
        response = client.post(f"{repair}/apply", json={"expected_revision": before["revision"], "confirm_apply": True})
        assert response.status_code == 200, response.text
        saved = response.json()
        assert not saved["validation"]["issues"]
        assert saved["runtime_gaps"] == before["runtime_gaps"]
        assert saved["draft"]["numeric"]["constellations"][2]["progression_modifiers"]["skill_level_bonus"] == 3
        for item in before["draft"]["numeric"]["constellations"]:
            assert item in saved["draft"]["numeric"]["constellations"]
        for value in before["draft"]["numeric"]["values"]:
            assert value in saved["draft"]["numeric"]["values"]
        assert client.get(path).json() is None


def test_review_repair_deterministic_prepass_rebinds_fingerprint_with_zero_llm_calls(tmp_path):
    provider = ReviewProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True)
    # Introduce a stale fingerprint and unexpanded level_values on an existing numeric entry.
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.get(before["draft_id"])
        payload = json.loads(json.dumps(record.payload))
        first_val = next(item for item in payload["numeric"]["values"] if item.get("level_values"))
        original_value = first_val["value"]
        first_val["target_fingerprint"] = "0" * 64
        first_val["level_values"] = []
        unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=payload, source_fingerprint=record.source_fingerprint,
        )
    stale_draft = service.get_authoring_draft(run_id)
    assert stale_draft["validation"]["issues"]
    preview = service.start_authoring_review_repair(run_id, {
        "expected_revision": stale_draft["revision"],
        "authorized_provider_call": True,
        "batch_numeric_targets": True,
        "allow_contract_self_heal": True,
    })
    step0 = _step(service, run_id, preview)
    assert step0["status"] == "COMPLETED", step0
    assert step0["steps"][0]["kind"] == "deterministic"
    assert len(provider.calls) == 0
    saved = service.apply_authoring_review_repair(run_id, step0["repair_id"], {
        "expected_revision": stale_draft["revision"],
        "confirm_apply": True,
    })
    assert not saved["validation"]["issues"]
    restored = next(item for item in saved["draft"]["numeric"]["values"] if item["authoring_id"] == first_val["authoring_id"])
    assert restored["value"] == original_value
    assert len(restored["level_values"]) == 15
    assert len(provider.calls) == 0


def test_review_repair_batch_missing_numeric_targets_uses_single_llm_call(tmp_path):
    class BatchNumericProvider(ReviewProvider):
        def complete(self, **request):
            payload = json.loads(request["messages"][-1]["content"])
            self.calls.append(payload)
            if payload.get("repair_target_ids"):
                values = []
                for tid in payload["repair_target_ids"]:
                    target = next(item for item in payload["mechanism_reference_catalog"]["targets"] if item["key"] == tid)
                    values.append({
                        "authoring_id": tid,
                        "target_id": tid,
                        "label": f"批量参数-{tid[-6:]}",
                        "value": "2",
                        "unit": target["allowed_units"][0],
                    })
                output = _numeric_proposal_with_basis({"values": values, "constellations": [], "rotations": []})
                return ProviderCompletion(
                    text=json.dumps(output, ensure_ascii=False), finish_reason="stop",
                    usage=ModelUsage(input_tokens=200, output_tokens=100, total_tokens=300),
                    request_id="fake-batch-numeric", http_status=200,
                )
            self.calls.pop()
            return super().complete(**request)

    provider = BatchNumericProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_numeric=("resource_gain", "resource_spend"))
    preview = service.start_authoring_review_repair(run_id, {
        "expected_revision": before["revision"],
        "authorized_provider_call": True,
        "batch_numeric_targets": True,
        "allow_contract_self_heal": True,
    })
    final = _step(service, run_id, preview)
    assert final["status"] == "COMPLETED", final
    assert [step["kind"] for step in final["steps"]] == ["numbers"]
    assert len(final["steps"][0]["target_ids"]) == 2
    assert len(provider.calls) == 1
    saved = service.apply_authoring_review_repair(run_id, final["repair_id"], {
        "expected_revision": before["revision"],
        "confirm_apply": True,
    })
    assert not saved["validation"]["issues"]


def test_review_repair_numeric_contract_self_heal_recovers_from_schema_error(tmp_path):
    class FlakyNumericProvider(ReviewProvider):
        def __init__(self):
            super().__init__()
            self.numeric_attempts = 0

        def complete(self, **request):
            payload = json.loads(request["messages"][-1]["content"])
            all_text = "\n".join(m["content"] for m in request["messages"])
            self.calls.append({"all_text": all_text, "payload": payload})
            if payload.get("repair_target_id"):
                self.numeric_attempts += 1
                tid = payload["repair_target_id"]
                target = next(item for item in payload["mechanism_reference_catalog"]["targets"] if item["key"] == tid)
                output = _numeric_proposal_with_basis({
                    "values": [{
                        "authoring_id": tid, "target_id": tid,
                        "label": "自愈参数", "value": "2", "unit": target["allowed_units"][0],
                    }],
                    "constellations": [], "rotations": [],
                })
                if self.numeric_attempts == 1:
                    # Simulate model emitting an illegal extra top-level key on first try.
                    output["illegal_extra_root_key"] = "oops"
                return ProviderCompletion(
                    text=json.dumps(output, ensure_ascii=False), finish_reason="stop",
                    usage=ModelUsage(input_tokens=200, output_tokens=100, total_tokens=300),
                    request_id=f"fake-heal-{self.numeric_attempts}", http_status=200,
                )
            self.calls.pop()
            return super().complete(**request)

    provider = FlakyNumericProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True, missing_numeric=("resource_spend",))
    preview = service.start_authoring_review_repair(run_id, {
        "expected_revision": before["revision"],
        "authorized_provider_call": True,
        "batch_numeric_targets": True,
        "allow_contract_self_heal": True,
    })
    final = _step(service, run_id, preview)
    assert final["status"] == "COMPLETED", final
    assert provider.numeric_attempts == 2
    assert "上一次输出未通过严格契约校验" in provider.calls[1]["all_text"]
    saved = service.apply_authoring_review_repair(run_id, final["repair_id"], {
        "expected_revision": before["revision"],
        "confirm_apply": True,
    })
    assert not saved["validation"]["issues"]


def test_mechanic_recovery_contract_self_heal_recovers_top_level_extra_field(tmp_path):
    class FlakyMechanicProvider(ReviewProvider):
        def __init__(self):
            super().__init__()
            self.mech_attempts = 0

        def complete(self, **request):
            self.mech_attempts += 1
            self.calls.append(request["messages"][-1]["content"])
            output = _stage_b_recovery_response()
            q = output["skills"]["q"]
            q["actions"] = [
                {"kind": "resource_spend", "timing_intent": "activation",
                 "trigger_text": "施放时清空残存电荷", "target": "self",
                 "detail": "消耗固定电荷", "resource": {"namespace": "resource", "id": "charge"},
                 "spend_policy": "FIXED"},
            ]
            output["skills"] = {"q": q}
            output["states"] = []
            if self.mech_attempts == 1:
                output["extra_comment"] = "should trigger self heal"
            return ProviderCompletion(
                text=json.dumps(output, ensure_ascii=False), finish_reason="stop",
                usage=ModelUsage(input_tokens=200, output_tokens=100, total_tokens=300),
                request_id=f"fake-mech-heal-{self.mech_attempts}", http_status=200,
            )

    provider = FlakyMechanicProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=False)
    result = service.propose_authoring_mechanic_recovery(run_id, {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": 1,
        "source_ids": ["skills.q"],
        "fields_by_source": {"skills.q": ["actions"]},
        "request_id": uuid4().hex,
        "allow_contract_self_heal": True,
    })
    assert provider.mech_attempts == 2
    assert "未通过顶层契约校验" in json.loads(provider.calls[1]).get("contract_self_heal_feedback", "")
    assert result["provider_call_count"] == 2
    assert result["self_heal_attempts"] == 1
    assert result["coverage"]["suggested_source_ids"] == ["skills.q"]
    assert not result["source_errors"]


def test_v1_1_numeric_and_constellation_standards_injected_into_prompts(tmp_path):
    from src.web.services.combat_designer import (
        _INITIAL_NUMERIC_STAGE_SYSTEM_CONTRACT,
        _NUMERIC_CALIBRATION_SYSTEM_CONTRACT,
        _NUMERIC_STAGE_SYSTEM_CONTRACT,
        _character_numeric_tier_hint,
    )

    for contract in (
        _NUMERIC_STAGE_SYSTEM_CONTRACT,
        _INITIAL_NUMERIC_STAGE_SYSTEM_CONTRACT,
        _NUMERIC_CALIBRATION_SYSTEM_CONTRACT,
    ):
        assert "1.06^(Lv-1)" in contract
        assert "1.898" in contract
        assert "禁止 45s" in contract

    assert "1.90×" in _INITIAL_NUMERIC_STAGE_SYSTEM_CONTRACT
    assert "1.315×" in _INITIAL_NUMERIC_STAGE_SYSTEM_CONTRACT

    a_hint = _character_numeric_tier_hint(
        {"sources": {"character_profile": {"facts": {"gameplay": {"rarity": "A"}}}}},
        {"combat_profession": "breaker", "team_role": "main_dps"},
    )
    assert "A 级" in a_hint and "0.80×" in a_hint and "breaker" in a_hint and "main_dps" in a_hint

    s_hint = _character_numeric_tier_hint(
        {"gameplay": {"rarity": "S"}},
        {"combat_profession": "assault", "team_role": "main_dps"},
    )
    assert "S 级" in s_hint and "1.902" in s_hint

    # Verify propose_authoring_numeric prompt carries V1.1 standards cleanly.
    captured_systems: list[str] = []

    class CaptureNumericProvider(ReviewProvider):
        def complete(self, **request):
            msgs = request.get("messages") or []
            captured_systems.append(
                " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
            )
            return super().complete(**request)

    provider = CaptureNumericProvider()
    service, run_id, before = _seed(tmp_path, provider, valid=True)
    service.propose_authoring_numeric(run_id, {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "proposal_scope": "constellations",
        "redesign_existing": True,
    })
    assert captured_systems
    assert "全游戏现代 C1–C6 命座基准 V1.1" in captured_systems[0]
    assert "1.90×" in captured_systems[0]
