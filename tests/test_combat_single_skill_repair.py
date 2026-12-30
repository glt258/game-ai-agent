"""Single-skill repair must stay review-only, even for a failed legacy bridge."""

from __future__ import annotations

import copy
import json
from uuid import uuid4

import pytest
from test_combat_designer_staged_generation import _v6_skill_revision_response
from test_combat_mechanic_recovery import _stage_b_recovery_response
from test_combat_review_repair import _scoped, _seed, _step

from agents.models import ModelUsage
from agents.provider_protocol import ProviderCompletion
from persistence.sqlite_store import PersistenceUnitOfWork
from web.errors import WebApplicationError
from web.services import combat_designer as module

SLOT = "basic_attack"


class SingleSkillProvider:
    def __init__(self):
        self.calls = []
        self.output = None

    def complete(self, **request):
        self.calls.append((request["response_contract"].name, json.loads(request["messages"][-1]["content"])))
        return ProviderCompletion(
            text=json.dumps(self.output, ensure_ascii=False), finish_reason="stop",
            usage=ModelUsage(input_tokens=200, output_tokens=100, total_tokens=300),
            request_id="fake-single-skill", http_status=200,
        )


def _missing_skill(tmp_path, *, field=None, has_core=False):
    """Leave valid neighbouring skills and unrelated saved values as write-boundary sentinels."""
    provider = SingleSkillProvider()
    service, run_id, saved = _seed(tmp_path, provider, valid=True)
    draft = copy.deepcopy(saved["draft"])
    core = draft["core_concept"]
    original = draft["skills"][SLOT]
    provider.output = _v6_skill_revision_response(saved, SLOT)
    provider.output["skill"]["description"] = original["description"]
    draft["creative_brief"] = "仅补齐普攻，保留已保存技能。"
    if not has_core:
        # E and Q still reference the absent core. Their existing gaps must
        # neither block this standalone attack nor authorize changes to them.
        draft["core_concept"] = None
    if field:
        original["typed_mechanic"] = original["mechanic_binding_fingerprint"] = None
        original[field] = [] if field == "actions" else ""
    else:
        del draft["skills"][SLOT]
    with PersistenceUnitOfWork(service.database_path) as unit:
        old = unit.combat_skillkit_drafts.get(saved["draft_id"])
        unit.combat_skillkit_drafts.update(
            old.draft_id, old.revision, payload=draft, source_fingerprint=old.source_fingerprint,
        )
    before = service.get_authoring_draft(run_id)
    path = f"skills.{SLOT}" + (f".{field}" if field else "")
    issue = next(item for item in before["validation"]["issues"]
                 if item["field_path"] == path and item["rule_code"] == "FIELD_REQUIRED")
    return service, run_id, before, issue, provider, core


def _apply(service, run_id, before, preview):
    assert preview["status"] == "COMPLETED", preview
    assert preview["can_apply"] is True
    assert not preview["remaining_issues"]
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert service.get_authoring_review_repair(run_id) == preview
    with pytest.raises(WebApplicationError):
        service.apply_authoring_review_repair(run_id, preview["repair_id"], {
            "expected_revision": before["revision"], "confirm_apply": False,
        })
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    saved = service.apply_authoring_review_repair(run_id, preview["repair_id"], {
        "expected_revision": before["revision"], "confirm_apply": True,
    })
    assert saved["revision"] == before["revision"] + 1
    for key in ("core_concept", "design_first_plan", "numeric", "creative_brief", "r_status"):
        assert saved["draft"][key] == before["draft"][key], key
    assert set(saved["draft"]["skills"]) == set(before["draft"]["skills"]) | {SLOT}
    for slot, original in before["draft"]["skills"].items():
        if slot != SLOT:
            assert saved["draft"]["skills"][slot] == original
    assert not any(i["field_path"] == preview["issue_scope"]["field_path"]
                   and i["rule_code"] == "FIELD_REQUIRED" for i in saved["validation"]["issues"])
    return saved["draft"]


@pytest.mark.parametrize(("field", "has_core"), [
    (None, False), (None, True), ("name", False), ("description", False), ("trigger", False), ("actions", False),
])
def test_single_skill_repair_only_requests_one_intent_and_preserves_existing_fields(tmp_path, field, has_core):
    service, run_id, before, issue, provider, _ = _missing_skill(tmp_path, field=field, has_core=has_core)
    preview = _scoped(service, run_id, before, issue)
    assert preview["remaining_issues"] == [issue]
    assert not provider.calls
    final = _step(service, run_id, preview)
    assert [name for name, _ in provider.calls] == [module.COMBAT_AUTHORING_SKILL_INTENT_IR_V1]
    assert provider.calls[0][1]["target_slot"] == SLOT
    saved = _apply(service, run_id, before, final)
    skill = saved["skills"][SLOT]
    assert skill["typed_mechanic"]["actions"][0]["kind"] == "damage"
    for key in ("name", "description", "trigger", "actions"):
        assert skill[key]
        if field and key != field:
            assert skill[key] == before["draft"]["skills"][SLOT][key]
    assert saved["states"] == before["draft"]["states"]
    assert len(provider.calls) == 1


@pytest.mark.parametrize("violation", ["unrelated_state", "existing_text", "undeclared_resource"])
def test_single_skill_repair_rejects_unrequested_changes(tmp_path, violation):
    field = None if violation == "undeclared_resource" else "name"
    service, run_id, before, issue, provider, _ = _missing_skill(tmp_path, field=field)
    if violation == "existing_text":
        provider.output["skill"]["description"] = "擅自改写已有说明。"
    elif violation == "undeclared_resource":
        provider.output["skill"]["actions"].append({
            "kind": "resource_gain", "timing_intent": "direct_hit", "target": "self",
            "trigger_text": "命中后获得电荷", "resource": {"namespace": "resource", "id": "charge"},
        })
    else:
        provider.output["state_definitions"] = _stage_b_recovery_response("extra_state")["states"]
    preview = _step(service, run_id, _scoped(service, run_id, before, issue))
    assert preview["status"] == "STOPPED"
    assert not preview["can_apply"]
    assert len(provider.calls) == 1
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]


def test_discarded_single_skill_cannot_be_applied_as_an_independent_revision(tmp_path):
    service, run_id, before, issue, provider, _ = _missing_skill(tmp_path, field="name")
    preview = _step(service, run_id, _scoped(service, run_id, before, issue))
    assert preview["can_apply"]
    service.discard_authoring_review_repair(run_id, preview["repair_id"])
    with PersistenceUnitOfWork(service.database_path) as unit:
        audits = unit.combat_skillkit_generation_runs.get(run_id).audits
    child, = [entry for entry in audits if entry.get("review_repair_id") == preview["repair_id"]]
    assert "typed_text_review" not in child
    with pytest.raises(WebApplicationError) as blocked:
        service._apply_v6_skill_revision(run_id, {
            "draft_id": before["draft_id"], "expected_revision": before["revision"],
            "accepted_skill_proposal_id": child["attempt_id"],
        })
    assert blocked.value.status_code == 409
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
    assert len(provider.calls) == 1


def test_adding_a_slot_does_not_silently_reapprove_a_preexisting_program(tmp_path):
    service, run_id, before, issue, _, _ = _missing_skill(tmp_path, has_core=True)
    original = module.CombatAuthoringDraftV1.model_validate(before["draft"])
    bound = module.bind_authoring_mechanic_program(original, module.MechanicProgramProposalV1())
    assert module.authoring_mechanic_program_status(bound) == "CURRENT"
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_drafts.update(
            before["draft_id"], before["revision"], payload=bound.model_dump(mode="json"),
            source_fingerprint=before["source_fingerprint"],
        )
    before = service.get_authoring_draft(run_id)
    preview = _step(service, run_id, _scoped(service, run_id, before, issue))
    saved = module.CombatAuthoringDraftV1.model_validate(_apply(service, run_id, before, preview))
    assert saved.typed_mechanic_program == bound.typed_mechanic_program
    assert module.authoring_mechanic_program_status(saved) == "NEEDS_REVIEW"


def test_offline_projection_accepts_one_legacy_alias_and_identical_nullable_state():
    raw = _stage_b_recovery_response("direct_mark")
    mark = raw["states"][0]
    typed = module._compile_state_intent(module.TypeAdapter(module.StateIntentIRV1).validate_python(mark))
    mark["expires_on_intent"] = None
    raw["skills"]["normal_attack"] = raw["skills"].pop("e")
    raw["skills"].pop(SLOT)
    proposal = module._project_single_skill_intent(raw, SLOT, [typed])
    assert proposal["state_definitions"] == []
    assert proposal["skill"] == raw["skills"]["normal_attack"]
    mark["name"] = "不同的状态"
    with pytest.raises(ValueError, match="冲突"):
        module._project_single_skill_intent(raw, SLOT, [typed])
    raw["skills"][SLOT] = raw["skills"]["normal_attack"]
    with pytest.raises(ValueError, match="多份定义"):
        module._project_single_skill_intent(raw, SLOT, [])


def _failed_bridge(service, run_id, before, concept, *, mismatch=None, gain_resource=False):
    """Store an original Stage B response. Another slot failed, but basic_attack is valid."""
    with PersistenceUnitOfWork(service.database_path) as unit:
        plan = unit.combat_skillkit_generation_runs.get(run_id)
    prepared = service._prepare_staged_generation({
        "character_id": plan.character_id, "brief": before["draft"]["creative_brief"],
        "scope": ["all"], "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
        "authoring_draft_id": before["draft_id"], "authoring_draft_revision": before["revision"],
        "authoring_bridge": {"allowed_skill_slots": ["q" if mismatch == "slot" else SLOT]},
    })
    context = prepared["character_context"]
    if mismatch == "revision":
        context[module._AUTHORING_BRIDGE_SCOPE_KEY]["revision"] -= 1
        context[module._CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY]["revision"] -= 1
    source_id = uuid4().hex
    initial = _stage_b_recovery_response("direct_mark")
    initial["skills"]["passive"]["actions"] = []
    mark = initial["skills"]["e"]["actions"].pop()
    mark.update(trigger_text="普通攻击命中施加印记", detail="普通攻击命中施加印记")
    initial["skills"][SLOT]["actions"].append(mark)
    if gain_resource or mismatch == "resource_direction":
        concept = copy.deepcopy(concept)
        if gain_resource:
            concept["resources"][0]["gained_by_slots"].append(SLOT)
        initial["skills"][SLOT]["actions"].append({
            "kind": "resource_gain", "timing_intent": "direct_hit", "target": "self",
            "trigger_text": "命中后获得电荷", "resource": {"namespace": "resource", "id": "charge"},
        })
    initial["states"][0]["purpose"] = "记录普通攻击命中。"
    initial["states"].extend(_stage_b_recovery_response("unrelated_mark")["states"])
    if mismatch == "missing_state":
        initial["states"].pop(0)
    if mismatch == "malformed_action":
        initial["skills"][SLOT]["actions"] = [None]
    artifact = service.response_artifact_store.save(
        run_id=source_id, stage="skill_mechanics", response_contract=initial["schema_version"],
        raw_response=json.dumps(initial, ensure_ascii=False), structured_output=initial,
        truncated=mismatch == "truncated", finish_reason="length" if mismatch == "truncated" else "stop",
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        runs = unit.combat_skillkit_generation_runs
        source = runs.create(
            source_id, character_id="foreign-role" if mismatch == "character" else plan.character_id,
            source_fingerprint=prepared["source_fingerprint"], brief=prepared["brief"],
            character_context=context, provider=plan.provider, model=plan.model,
            scope=["all", module._PRODUCT_WORKBENCH_SCOPE], base_kit=prepared["current_kit"], pipeline_version=6,
        )
        return runs.update(
            source_id, expected_revision=source.revision, status="FAILED", current_stage="skill_mechanics",
            stage_status={**source.stage_status, "core_concept": "SUCCEEDED", "skill_mechanics": "FAILED"},
            core_proposal=concept,
            audits=[{"stage": "skill_mechanics", "outcome": "FAILED", "attempt_kind": "INITIAL_GENERATION",
                     "attempt_id": uuid4().hex, "attempt_state": "COMPLETED", "provider_call_status": "RESPONSE_RECEIVED"}],
            error={
                "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID", "stage": "skill_mechanics",
                "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID", "message": "被动动作缺失",
                "details": {
                    "response_contract": initial["schema_version"],
                    "diagnostic_artifact_id": artifact.artifact_id, "diagnostic_artifact_status": "AVAILABLE",
                    "diagnostic_artifact_stage": "skill_mechanics", "diagnostic_artifact_truncated": mismatch == "truncated",
                },
            },
        )


def _recover(service, run_id, before, issue, source):
    return service.start_authoring_review_repair(run_id, {
        "expected_draft_id": before["draft_id"], "expected_revision": before["revision"],
        "issue_scope": {key: issue[key] for key in ("field_path", "rule_code")},
        "offline_source_run_id": source.run_id, "authorized_provider_call": False,
    })


def test_offline_bridge_recovers_only_the_valid_skill_and_direct_state_without_a_model(tmp_path):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    source = _failed_bridge(service, run_id, before, concept)
    preview = _recover(service, run_id, before, issue, source)
    saved = _apply(service, run_id, before, preview)
    assert not provider.calls
    assert saved["core_concept"] is None
    assert [state["state_id"] for state in saved["typed_states"]] == ["direct_mark"]
    assert len(saved["states"]) == 1
    actions = saved["skills"][SLOT]["typed_mechanic"]["actions"]
    assert [action["kind"] for action in actions] == ["damage", "state_apply"]
    assert actions[1]["reference_id"] == "direct_mark"
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(source.run_id) == source


def test_offline_skill_keeps_historical_resource_permissions_as_evidence_only(tmp_path):
    """A validated reference can survive review without installing the source's Stage A."""
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    source = _failed_bridge(service, run_id, before, concept, gain_resource=True)
    preview = _recover(service, run_id, before, issue, source)
    saved = _apply(service, run_id, before, preview)
    assert not provider.calls
    assert saved["core_concept"] is None
    gain = saved["skills"][SLOT]["typed_mechanic"]["actions"][-1]
    assert (gain["kind"], gain["reference_id"]) == ("resource_gain", "charge")
    current = service.get_authoring_draft(run_id)
    assert current["completion_plan"]["missing_core_concept"]
    assert current["completion_plan"]["needs_numeric_values"]
    assert any(
        gap["rule_code"] == "RESOURCE_REFERENCE_UNDECLARED"
        and gap["field_path"].startswith(f"skills.{SLOT}.")
        and gap["blocking_numeric"]
        for gap in current["numeric_target_catalog"]["gaps"]
    )


@pytest.mark.parametrize("mismatch", [
    "character", "revision", "slot", "truncated", "missing_state", "malformed_action", "resource_direction",
])
def test_offline_bridge_rejects_unbound_or_unverifiable_evidence_without_falling_back(tmp_path, mismatch):
    service, run_id, before, issue, provider, concept = _missing_skill(tmp_path)
    source = _failed_bridge(service, run_id, before, concept, mismatch=mismatch)
    with pytest.raises(WebApplicationError) as rejected:
        _recover(service, run_id, before, issue, source)
    assert rejected.value.status_code in {400, 409, 422}
    assert not provider.calls
    assert service.get_authoring_review_repair(run_id) is None
    assert service.get_authoring_draft(run_id)["draft"] == before["draft"]
