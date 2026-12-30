"""Offline acceptance of the Stage B authoring and recoverable draft boundary."""

import copy
import json
import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import FakeProvider, _poll, _service, _start
from test_combat_designer_v2 import _world_root
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2, _numeric

from agents.response_contracts import COMBAT_AUTHORING_CONSTELLATIONS_V1
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    CombatSkillKitAuthoringIRV1,
    CreativeIRValidationError,
    authoring_to_mechanics,
    bind_authoring_mechanic_program,
    expand_authoring_numeric_curve,
    extract_authoring_draft,
)
from character_intelligence.combat_skillkit_v2 import (
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_LEVEL_BONUS,
    CONSTELLATION_3_SKILL_SLOTS_WITH_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
    format_constellation_3_fixed_effect,
)
from combat_semantics.mechanic_interpreter import interpret_mechanic_program
from combat_semantics.mechanic_ir import MechanicProgramProposalV1
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import (
    _CONSTELLATION_NAME_HARD_INSTRUCTION,
    _CONSTELLATION_NAME_HARD_RULE,
    _CONSTELLATION_NAME_POLICY_VERSION,
    _authoring_finalization_blockers,
    _authoring_runtime_gap_digest,
    _authoring_runtime_gaps,
    _bind_authoring_stage_b_snapshot,
    _content_sha256,
    _saved_authoring_mechanic_context,
    _validate_authoring_skill_proposal,
)
from web.services.combat_world import LocalCombatWorldAdapter


def _accept_stage_b_typed_candidate(client, draft_url: str) -> dict:
    """Accept the visible Stage B proposal through the existing revisioned Draft API."""
    current = client.get(draft_url).json()
    preview = current.get("typed_mechanic_preview")
    if preview is None:
        # Full legacy V5 generation persists its selected Typed IR as part of
        # that workflow. The VNext workbench instead requires this explicit
        # review-and-save step.
        sync = current.get("typed_mechanic_sync", {}).get("skills", {})
        assert all(sync.get(slot) == "CURRENT" for slot in ("basic_attack", "passive", "e", "q", "support"))
        return current
    candidate = copy.deepcopy(current["draft"])
    candidate["typed_states"] = [item["typed_state"] for item in preview["states"]]
    for slot, mechanic in preview["skills"].items():
        candidate["skills"][slot]["typed_mechanic"] = mechanic

    slots = list(preview["skills"])
    payload = {
        "expected_revision": current["revision"],
        "draft": candidate,
        "structured_mechanic_slots": slots,
        "confirm_structured_mechanic_slots": slots,
    }
    if preview["states"]:
        payload.update({
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": item["source_index"],
                "kind": "state",
                "state_id": item["typed_state"]["state_id"],
            } for item in preview["states"]],
        })
    accepted = client.put(draft_url, json=payload)
    assert accepted.status_code == 200, accepted.text
    saved = accepted.json()
    assert saved["revision"] == current["revision"] + 1
    assert all(saved["typed_mechanic_sync"]["skills"][slot] == "CURRENT" for slot in slots)
    return saved


def _provider_contract_names(provider: FakeProvider) -> list[str | None]:
    """Make stage-boundary call budgets explicit in offline pipeline tests."""
    return [
        getattr(request.get("response_contract"), "name", None)
        or (request.get("response_contract", {}).get("name")
            if isinstance(request.get("response_contract"), dict) else None)
        for request in provider.requests
    ]


def test_authoring_provider_pipeline_persists_editable_draft(tmp_path):
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    # Authoring IR V1 owns creative skills/states/notes, not the compiler's
    # dynamic-resource version metadata; that belongs to Mechanic Intent IR.
    authoring.pop("dynamic_resource_scaling_version", None)
    authoring["schema_version"] = COMBAT_SKILLKIT_AUTHORING_IR_V1
    authoring["mechanism_notes"] = ["Unsupported creative relationship remains under review"]
    compiled = authoring_to_mechanics(CombatSkillKitAuthoringIRV1.model_validate(authoring))
    assert compiled.mechanic_program is not None
    assert not compiled.mechanic_program.rules
    assert compiled.mechanic_program.capability_gaps[0].intent == authoring["mechanism_notes"][0]
    numeric = _numeric(concept, compiled)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
        (json.dumps({"schema_version": "combat_authoring_skill_ir_v1", "slot": "support", "skill": authoring["skills"]["support"]}, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis({"schema_version": "combat_authoring_numeric_ir_v1", "values": [{"authoring_id": "e_damage", "label": "E 伤害", "value": "120", "unit": "%", "level_12": "200", "level_15": "225"}], "constellations": [{"id": f"C{i}", "name": f"命座{i}", "effect": "设计效果"} for i in range(1, 7)], "rotations": []}), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis({"schema_version": "combat_authoring_numeric_ir_v1", "values": [{"authoring_id": "e_damage", "label": "E 伤害改案", "value": "130", "unit": "%", "level_12": "210", "level_15": "230"}], "constellations": [], "rotations": []}), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run = _start(client)
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        assert result["skill_proposal"]["schema_version"] == COMBAT_SKILLKIT_SKILL_IR_V2
        trace = interpret_mechanic_program(result["final_kit"]["mechanic_program"], [])
        assert trace["status"] == "NOT_RUN"
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        draft = client.get(url).json()
        assert draft["draft_status"] == "COMPLETE_DRAFT"
        assert draft["mechanism_status"] == "WITH_GAPS"
        assert draft["draft"]["mechanism_notes"] == authoring["mechanism_notes"]
        assert len(draft["draft"]["stage_c_proposal"]["constellations"]) == 6
        base_draft = json.loads(json.dumps(draft["draft"]))
        draft["draft"]["skills"]["support"]["description"] = "Edited support description"
        # Simulate the pipeline committing its compiled growth projection while
        # the user edits a different field in the browser.
        service._attach_compiled_authoring_curves(run["run_id"], result["final_kit"])
        response = client.put(url, json={"expected_revision": draft["revision"], "base_draft": base_draft, "draft": draft["draft"]})
        assert response.status_code == 200, response.text
        reopened = client.get(url).json()["draft"]
        assert reopened["skills"]["support"]["description"] == "Edited support description"
        saved_e_curves = reopened["skill_growth_curves"]["e"]
        compiled_e_curves = result["final_kit"]["skills"]["e"]["level_scaling"]
        assert set(saved_e_curves) == set(compiled_e_curves)
        assert all(len(saved_e_curves[target_id]) == 15 for target_id in compiled_e_curves)
        assert client.put(url, json={"expected_revision": draft["revision"], "base_draft": base_draft, "draft": draft["draft"]}).status_code == 409
        current = client.get(url).json()
        preview = client.post(f"{url}/propose-skill", json={"slot": "support", "expected_revision": current["revision"]})
        assert preview.status_code == 200, preview.text
        after_skill_preview = client.get(url).json()
        assert after_skill_preview["revision"] == current["revision"]
        assert after_skill_preview["draft"] == current["draft"]
        assert after_skill_preview["linked_generation_run"] != current["linked_generation_run"]
        assert after_skill_preview["linked_generation_run"]["authoring_skill_proposals"][0]["compatibility_status"] == "CURRENT"
        current["draft"]["skills"]["support"] = preview.json()["skill"]
        assert client.put(url, json={"expected_revision": current["revision"], "draft": current["draft"]}).status_code == 200
        merged = client.get(url).json()["draft"]["skills"]
        assert merged["basic_attack"] == draft["draft"]["skills"]["basic_attack"]
        assert merged["support"] == preview.json()["skill"]
        current = client.get(url).json()
        numeric_preview = client.post(f"{url}/propose-numeric", json={"expected_revision": current["revision"], "instruction": "保留目前的技能"})
        assert numeric_preview.status_code == 200, numeric_preview.text
        after_numeric_preview = client.get(url).json()
        assert after_numeric_preview["revision"] == current["revision"]
        assert after_numeric_preview["draft"] == current["draft"]
        assert after_numeric_preview["linked_generation_run"] != current["linked_generation_run"]
        assert after_numeric_preview["linked_generation_run"]["authoring_numeric_proposal"]["compatibility_status"] == "CURRENT"
        current["draft"]["numeric"] = numeric_preview.json()["numeric"]
        assert client.put(url, json={"expected_revision": current["revision"], "draft": current["draft"]}).status_code == 200
        saved = client.get(url).json()
        assert len(saved["draft"]["numeric"]["constellations"]) == 6
        assert saved["draft"]["numeric"]["values"][0]["level_15"] == "225"
        assert len(saved["draft"]["numeric"]["values"][0]["level_values"]) == 15
        targeted = client.post(f"{url}/propose-numeric", json={"expected_revision": saved["revision"], "target_authoring_id": "e_damage", "instruction": "只修改 E 伤害"})
        assert targeted.status_code == 409, targeted.text
        targeted_error = targeted.json()["error"]
        assert targeted_error["code"] == "CALL_BUDGET_EXHAUSTED"
        assert targeted_error["details"]["blocked_transport_attempt_dispatched"] is False
        assert targeted_error["details"]["provider_transport_budget"]["used"] == 6
        assert client.get(url).json()["draft"]["numeric"] == saved["draft"]["numeric"]
    # V5 contributes four staged calls; the accepted support and numeric
    # proposals add two review calls. The seventh logical request is blocked
    # before provider dispatch by the six-transport-attempt run budget.
    assert len(provider.requests) == 6


def test_finalization_blockers_report_active_run_and_unreviewed_proposals():
    run = SimpleNamespace(status="RUNNING")
    linked_payload = {
        "authoring_skill_proposals": [{"slot": "q", "status": "REVIEW_REQUIRED"}],
        "authoring_numeric_proposal": {"status": "REVIEW_REQUIRED", "proposal_scope": "constellations"},
        "authoring_name_proposals": [{"target_type": "constellation", "target_id": "C4"}],
        "authoring_constellation_modifications": [{"target_id": "C2"}],
    }

    blockers = _authoring_finalization_blockers(run, linked_payload)

    assert [item["rule_code"] for item in blockers] == [
        "GENERATION_STILL_ACTIVE",
        "PROPOSAL_REVIEW_REQUIRED",
        "PROPOSAL_REVIEW_REQUIRED",
        "PROPOSAL_REVIEW_REQUIRED",
        "PROPOSAL_REVIEW_REQUIRED",
    ]
    assert {item["step"] for item in blockers} == {"generation", "skills", "numbers", "constellations"}

    resolved = _authoring_finalization_blockers(SimpleNamespace(status="SUCCEEDED"), {
        **linked_payload,
        "authoring_skill_proposals": [],
        "authoring_numeric_proposal": {"status": "APPLIED"},
        "authoring_name_proposals": [],
        "authoring_constellation_modifications": [],
    })
    assert resolved == []

    stale_numeric = _authoring_finalization_blockers(SimpleNamespace(status="SUCCEEDED"), {
        "authoring_numeric_proposal": {
            "attempt_id": "stale-attempt-1",
            "status": "STALE",
            "compatibility_status": "STALE",
            "proposal_scope": "numbers",
        },
    })
    assert stale_numeric == []

    current_numeric = _authoring_finalization_blockers(SimpleNamespace(status="SUCCEEDED"), {
        "authoring_numeric_proposal": {
            "attempt_id": "current-attempt-1",
            "status": "REVIEW_REQUIRED",
            "compatibility_status": "CURRENT",
            "proposal_scope": "numbers",
        },
    })
    assert len(current_numeric) == 1
    assert current_numeric[0]["attempt_id"] == "current-attempt-1"


def test_product_workbench_separates_skills_constellations_numbers_and_finalization(tmp_path):
    from test_combat_numeric_generation_browser import (
        _complete_numeric_proposal,
        _numeric_proposal_with_basis,
    )

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=["运行机制尚未验证"])
    constellations = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"命座{index}", "effect": f"命座效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    numbers = _complete_numeric_proposal(authoring, concept)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(constellations, ensure_ascii=False), "stop"),
        (json.dumps(constellations, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numbers), ensure_ascii=False), "stop"),
    ])
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service, _ = _service(tmp_path, provider, adapter=adapter)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "char_kinetic",
            "brief": "保留技能机制，先完成技能设计。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        assert started.json()["max_provider_calls"] == 4
        run = _poll(client, run_id)
        assert run["status"] == "SUCCEEDED", run.get("error")
        assert run["workflow_mode"] == "product_workbench_vnext"
        assert run["stage_status"]["skill_mechanics"] == "SUCCEEDED"
        assert run["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert run["final_kit"] is None
        assert len(provider.requests) == 2

        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        draft = client.get(url).json()
        preview = draft["typed_mechanic_preview"]
        accepted_stage_b = json.loads(json.dumps(draft["draft"], ensure_ascii=False))
        accepted_stage_b["typed_states"] = [item["typed_state"] for item in preview["states"]]
        for slot, mechanic in preview["skills"].items():
            accepted_stage_b["skills"][slot]["typed_mechanic"] = mechanic
        accepted_slots = list(preview["skills"])
        accepted = client.put(url, json={
            "expected_revision": draft["revision"],
            "draft": accepted_stage_b,
            "structured_mechanic_slots": accepted_slots,
            "confirm_structured_mechanic_slots": accepted_slots,
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": item["source_index"],
                "kind": "state",
                "state_id": item["typed_state"]["state_id"],
            } for item in preview["states"]],
        })
        assert accepted.status_code == 200, accepted.text
        draft = accepted.json()
        assert all(draft["typed_mechanic_sync"]["skills"][slot] == "CURRENT" for slot in accepted_slots)
        assert len(provider.requests) == 2
        assert draft["completion_plan"]["needs_constellations"] is True
        assert draft["completion_plan"]["needs_numeric_values"] is True
        assert draft["draft"]["numeric"] is None
        blocked = client.post(f"{url}/finalize", json={"expected_revision": draft["revision"]})
        assert blocked.status_code == 422

        constellation_proposal = client.post(f"{url}/propose-numeric", json={
            "expected_revision": draft["revision"],
            "proposal_scope": "constellations",
        })
        assert constellation_proposal.status_code == 200, constellation_proposal.text
        c_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert c_run["authoring_numeric_proposal"]["proposal_scope"] == "constellations"
        assert c_run["authoring_numeric_proposal"]["numeric"]["values"] == []
        latest = client.get(url).json()
        c_attempt = constellation_proposal.json()["attempt_id"]
        saved_c = client.post(
            f"{url}/proposals/{c_attempt}/constellations/resolve",
            json={
                "expected_revision": latest["revision"],
                "resolutions": {f"C{index}": "apply_ai" for index in range(1, 7)},
            },
        )
        assert saved_c.status_code == 200, saved_c.text
        after_c = saved_c.json()
        assert after_c["completion_plan"]["needs_constellations"] is False
        assert after_c["completion_plan"]["needs_numeric_values"] is True
        assert len(after_c["draft"]["numeric"]["constellations"]) == 6
        assert after_c["draft"]["numeric"]["values"] == []

        pending_constellation = client.post(f"{url}/propose-numeric", json={
            "expected_revision": after_c["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
            "allow_unapplied_retry": True,
        })
        assert pending_constellation.status_code == 200, pending_constellation.text
        pending_constellation_attempt = pending_constellation.json()["attempt_id"]

        numeric_proposal = client.post(f"{url}/propose-numeric", json={
            "expected_revision": after_c["revision"],
            "proposal_scope": "numbers",
        })
        assert numeric_proposal.status_code == 200, numeric_proposal.text
        assert numeric_proposal.json()["numeric"]["constellations"] == []
        assert numeric_proposal.json()["numeric"]["values"]
        assert numeric_proposal.json()["design_basis_status"] == "PROVIDED"
        assert numeric_proposal.json()["design_basis"]["parameter_rationales"]
        latest = client.get(url).json()
        assert latest["draft"]["numeric"]["values"] == []
        assert latest["draft"]["numeric"]["constellations"] == after_c["draft"]["numeric"]["constellations"]
        run_after_numeric_proposal = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        pending_constellation_audit = next(
            audit for audit in run_after_numeric_proposal["audits"]
            if audit.get("attempt_id") == pending_constellation_attempt
        )
        assert pending_constellation_audit.get("proposal_applied") is not True
        assert pending_constellation_audit.get("proposal_resolved") is not True
        numeric_request_context = json.loads(provider.requests[4]["messages"][-1]["content"])
        assert numeric_request_context["existing_draft"]["numeric"]["values"] == []
        assert numeric_request_context["existing_draft"]["numeric"]["constellations"] == after_c["draft"]["numeric"]["constellations"]

        numeric_draft = json.loads(json.dumps(latest["draft"]))
        numeric_draft["numeric"]["values"] = numeric_proposal.json()["numeric"]["values"]
        saved_numeric = client.put(url, json={"expected_revision": latest["revision"], "base_draft": latest["draft"], "draft": numeric_draft})
        assert saved_numeric.status_code == 200, saved_numeric.text
        complete = saved_numeric.json()
        assert complete["completion_plan"]["needs_constellations"] is False
        assert complete["completion_plan"]["needs_numeric_values"] is False
        assert len(complete["draft"]["numeric"]["constellations"]) == 6
        assert len(complete["draft"]["numeric"]["values"][0]["level_values"]) == 15

        retained_constellation_decision = client.post(
            f"{url}/proposals/{pending_constellation_attempt}/constellations/resolve",
            json={
                "expected_revision": complete["revision"],
                "resolutions": {f"C{index}": "reject" for index in range(1, 7)},
            },
        )
        assert retained_constellation_decision.status_code == 200, retained_constellation_decision.text
        complete = retained_constellation_decision.json()
        authoring_numeric_audits = [
            audit
            for audit in client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["audits"]
            if audit.get("stage") == "authoring_numeric"
        ]
        number_audit = next(audit for audit in authoring_numeric_audits if audit.get("proposal_scope") == "numbers")
        pending_constellation_audit = next(audit for audit in authoring_numeric_audits if audit.get("attempt_id") == pending_constellation_attempt)
        assert number_audit.get("proposal_applied") is True
        assert pending_constellation_audit.get("proposal_applied") is not True
        assert pending_constellation_audit.get("proposal_resolved") is True

        finalized = client.post(f"{url}/finalize", json={
            "expected_revision": complete["revision"],
            # This synthetic design has no Mechanic Program, so completing the
            # creative workflow requires an explicit Runtime GAP acknowledgement.
            "accept_runtime_gaps": True,
        })
        assert finalized.status_code == 200, finalized.text
        signed_off = finalized.json()
        assert signed_off["draft"]["finalization"]["status"] == "FINALIZED"
        assert signed_off["mechanism_status"] == "WITH_GAPS"
        repeated = client.post(f"{url}/finalize", json={"expected_revision": signed_off["revision"]})
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["revision"] == signed_off["revision"]
        assert client.get(url).json()["draft"]["finalization"]["status"] == "FINALIZED"

        reopened = client.put(url, json={"expected_revision": signed_off["revision"], "base_draft": signed_off["draft"], "draft": signed_off["draft"]})
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["draft"]["finalization"]["status"] == "IN_PROGRESS"
        assert len(reopened.json()["draft"]["numeric"]["constellations"]) == 6
    assert len(provider.requests) == 5


def test_vnext_constellation_api_blocks_unresolved_support_before_provider(tmp_path):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ])
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service, _ = _service(tmp_path, provider, adapter=adapter)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "char_kinetic",
            "brief": "队友命中后由玩家选择唐栖支援切入；切入留下路线尾段，并延长队友已有顺延。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        run = _poll(client, run_id)
        assert run["status"] == "SUCCEEDED", run.get("error")
        assert len(provider.requests) == 2

        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        current = client.get(url).json()
        preview = current["typed_mechanic_preview"]
        selected_slots = [slot for slot in preview["skills"] if slot != "support"]
        partial = json.loads(json.dumps(current["draft"], ensure_ascii=False))
        partial["skills"]["support"].update({
            "name": "替你看着站牌",
            "trigger": "队友命中后，由玩家选择唐栖合法支援切入",
            "description": "切入命中敌人并留下路线尾段；有顺延时只延长保留时间，不新增层数。",
            "actions": [
                "team_followup：延长队友已有顺延的保留时间，不新增层数。",
            ],
            "typed_mechanic": None,
        })
        for slot in selected_slots:
            partial["skills"][slot]["typed_mechanic"] = preview["skills"][slot]
        partial["typed_states"] = [item["typed_state"] for item in preview["states"]]
        accept_payload = {
            "expected_revision": current["revision"],
            "draft": partial,
            "structured_mechanic_slots": selected_slots,
            "confirm_structured_mechanic_slots": selected_slots,
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": item["source_index"],
                "kind": "state",
                "state_id": item["typed_state"]["state_id"],
            } for item in preview["states"]],
        }
        saved = client.put(url, json=accept_payload)
        assert saved.status_code == 200, saved.text
        replayed_acceptance = client.put(url, json=accept_payload)
        assert replayed_acceptance.status_code == 409, replayed_acceptance.text
        after_replay = client.get(url).json()
        assert after_replay["revision"] == saved.json()["revision"]
        assert after_replay["draft"] == saved.json()["draft"]
        before_block = client.get(url).json()
        assert {item["source_id"] for item in before_block["mechanic_recovery_sources"]} == {"skills.support"}
        assert before_block["typed_mechanic_sync"]["skills"]["support"] != "CURRENT"

        run_before = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        blocked = client.post(f"{url}/propose-numeric", json={
            "expected_revision": before_block["revision"],
            "proposal_scope": "constellations",
        })
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()["error"]
        assert error["code"] == "COMBAT_AUTHORING_MECHANICS_REQUIRED"
        assert error["details"]["unresolved_source_ids"] == ["skills.support"]
        assert error["details"]["provider_call_count"] == 0

        after_block = client.get(url).json()
        run_after = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert after_block["revision"] == before_block["revision"]
        assert after_block["draft"] == before_block["draft"]
        assert after_block["mechanic_recovery_sources"] == before_block["mechanic_recovery_sources"]
        assert run_after["audits"] == run_before["audits"]
        assert run_after["authoring_numeric_proposal"] is None
        assert len(provider.requests) == 2


@pytest.mark.parametrize("include_cap", [True, False])
def test_complete_numeric_scheme_can_be_redesigned_as_a_revision_bound_proposal(tmp_path, include_cap):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal, _numeric_proposal_with_basis

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    numeric_values = _complete_numeric_proposal(authoring, concept)["values"]
    e_damage = next(item for item in numeric_values if item["authoring_id"] == "e_damage")
    e_damage.update({
        "label": "E伤害倍率",
        "value": "130",
        "unit": e_damage["unit"],
        "level_12": "210",
        "level_15": "230",
        "level_values": [str(130 + index * 7) for index in range(15)],
    })
    numeric_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": numeric_values,
        "constellations": [],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_response), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis({**numeric_response, "values": numeric_response["values"][:1]}), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "使用隔离数据验证已配置数值方案可重新设计。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        run = _poll(client, run_id)
        assert run["status"] == "SUCCEEDED", run.get("error")
        draft_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        current = _accept_stage_b_typed_candidate(client, draft_url)
        original_values = copy.deepcopy(numeric_values)
        original_e_damage = next(item for item in original_values if item["authoring_id"] == "e_damage")
        original_e_damage.update({
            "label": "E伤害倍率",
            "value": "120",
            "level_12": "200",
            "level_15": "225",
            "level_values": [str(120 + index * 7) for index in range(15)],
        })
        if not include_cap:
            original_values = [item for item in original_values if item["target_id"] != "resource_frost_momentum_cap"]
        original_constellations = [
            {"id": f"C{index}", "name": f"已保存命座{index}", "effect": f"已保存效果{index}"}
            for index in range(1, 7)
        ]
        original_constellations[2].update({
            "effect": CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
            "progression_modifiers": {
                "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R),
            },
        })
        original_draft = {
            **current["draft"],
            "numeric": {
                "schema_version": "combat_authoring_numeric_ir_v1",
                "values": original_values,
                "constellations": original_constellations,
                "rotations": [],
            },
        }
        saved = client.put(draft_url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": original_draft,
        })
        assert saved.status_code == 200, saved.text
        saved_before = saved.json()
        assert saved_before["completion_plan"]["needs_numeric_values"] is (not include_cap)
        saved_numeric_values = copy.deepcopy(saved_before["draft"]["numeric"]["values"])

        response = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": saved_before["revision"],
            "proposal_scope": "numbers",
            "redesign_existing": True,
            "allow_unapplied_retry": True,
            "instruction": "重新设计完整数值方案；保留参数 ID、名称、单位、技能、命座与机制。",
        })
        assert response.status_code == 200, response.text
        proposal = response.json()
        assert proposal["redesign_existing"] is True
        assert proposal["proposal_scope"] == "numbers"
        assert {item["authoring_id"] for item in proposal["numeric"]["values"]} == {item["authoring_id"] for item in numeric_response["values"]}
        assert proposal["numeric"]["constellations"] == []
        assert proposal["numeric"]["rotations"] == []
        assert client.get(draft_url).json()["draft"] == saved_before["draft"]

        incomplete_response = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": saved_before["revision"],
            "proposal_scope": "numbers",
            "redesign_existing": True,
            "allow_unapplied_retry": True,
            "instruction": "错误响应遗漏 Support 参数。",
        })
        assert incomplete_response.status_code == 422
        assert client.get(draft_url).json()["draft"] == saved_before["draft"]

    request_context = json.loads(provider.requests[2]["messages"][-1]["content"])
    assert request_context["existing_draft"]["numeric"]["values"] == saved_numeric_values
    assert "重新设计完整数值方案" in request_context["instruction"]
    assert "每个 ID 恰好返回一项" in provider.requests[2]["messages"][0]["content"]
    assert _provider_contract_names(provider) == [
        "combat_skillkit_concept_ir_v2",
        "combat_skillkit_mechanic_intent_ir_v1",
        "combat_authoring_numeric_proposal_ir_v2",
        "combat_authoring_numeric_proposal_ir_v2",
    ]


def test_local_constellation_prompt_uses_current_skills_and_shared_quality_contract(tmp_path):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal, _numeric_proposal_with_basis

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring["skills"]["e"]["name"] = "裂光·回环"
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    constellations = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"命座{index}", "effect": "" if index == 3 else f"命座效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    numbers = _complete_numeric_proposal(authoring, concept)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(constellations, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numbers), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "让命座强化已经设计的技能，不新增含糊状态。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run = _poll(client, started.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        draft_url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft"
        draft = _accept_stage_b_typed_candidate(client, draft_url)
        proposal = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": draft["revision"],
            "proposal_scope": "constellations",
        })
        assert proposal.status_code == 200, proposal.text
        latest = client.get(draft_url).json()
        assert latest["revision"] == draft["revision"]
        c3 = proposal.json()["numeric"]["constellations"][2]
        assert c3["effect"] == format_constellation_3_fixed_effect(
            include_r=latest["draft"]["r_status"] == "DEFINED",
            skills=latest["draft"]["skills"],
        )
        assert c3["progression_modifiers"]["skill_level_bonus"] == CONSTELLATION_3_SKILL_LEVEL_BONUS
        accepted_constellations = json.loads(json.dumps(latest["draft"]))
        accepted_constellations["numeric"] = proposal.json()["numeric"]
        saved_constellations = client.put(draft_url, json={
            "expected_revision": latest["revision"],
            "base_draft": latest["draft"],
            "draft": accepted_constellations,
        })
        assert saved_constellations.status_code == 200, saved_constellations.text
        number_proposal = client.post(f"{draft_url}/propose-numeric", json={
            "expected_revision": saved_constellations.json()["revision"],
            "proposal_scope": "numbers",
        })
        assert number_proposal.status_code == 200, number_proposal.text

    stage_b_contract = provider.requests[1]["messages"][0]["content"]
    constellation_request = provider.requests[2]
    constellation_contract = constellation_request["messages"][0]["content"]
    current_draft = json.loads(constellation_request["messages"][-1]["content"])["existing_draft"]
    numeric_request = provider.requests[3]
    numeric_contract = numeric_request["messages"][0]["content"]
    numeric_context = json.loads(numeric_request["messages"][-1]["content"])["existing_draft"]
    assert "玩家可见效果文本" in stage_b_contract
    assert "策划理由" in stage_b_contract
    assert "玩家可见效果文本" in constellation_contract
    assert "当当前任务包含 C1–C6 时，必须引用当前技能组中真实存在的技能或机制" in constellation_contract
    assert "每项只输出 id、name、effect" in constellation_contract
    assert "values 和 rotations 必须为空数组 []" in constellation_contract
    assert "C3 的 effect 必须为空字符串" in constellation_contract
    assert "C1–C6 全部六项（含 C3）都必须填写非空中文 name" in constellation_contract
    assert "切勿把 C3 的 name 留空" in constellation_contract
    assert "禁止输出 mechanic_modifiers" in constellation_contract
    assert _CONSTELLATION_NAME_HARD_INSTRUCTION in constellation_contract
    assert "即使 existing_draft 中的技能名包含 · 或其他分隔符，命座名称也不得模仿该格式" in constellation_contract
    assert current_draft["skills"]["e"]["name"] == "裂光·回环"
    constellation_payload = json.loads(constellation_request["messages"][-1]["content"])
    serialized_payload = json.dumps(constellation_payload, ensure_ascii=False)
    for field in ("target_id", "level_12", "level_15", "required_numeric_coverage",
                  "existing_authoring_ids", "unresolved_targets", "required_numeric_fields"):
        assert field not in constellation_contract
        assert f'"{field}"' not in serialized_payload
    schema = json.loads(constellation_contract.split("Authoritative JSON Schema for the root response:\n", 1)[1])
    assert set(schema["properties"]["constellations"]["items"]["properties"]) == {"id", "name", "effect"}
    assert schema["properties"]["values"]["maxItems"] == 0
    assert schema["properties"]["rotations"]["maxItems"] == 0
    assert "含糊描述" in numeric_contract
    assert "parameter_rationales" in numeric_contract
    assert numeric_request["response_contract"].name == "combat_authoring_numeric_proposal_ir_v2"
    for slot in ("basic_attack", "passive", "e", "q", "support"):
        assert current_draft["skills"][slot]["description"] == mechanics.skills[slot].description
        assert current_draft["skills"][slot]["trigger"] == mechanics.skills[slot].trigger
        assert numeric_context["skills"][slot]["description"] == mechanics.skills[slot].description
    assert _provider_contract_names(provider) == [
        "combat_skillkit_concept_ir_v2",
        "combat_skillkit_mechanic_intent_ir_v1",
        COMBAT_AUTHORING_CONSTELLATIONS_V1,
        "combat_authoring_numeric_proposal_ir_v2",
    ]


@pytest.mark.parametrize("violation", ["missing_operand", "values", "structured_modifier", "missing_c3_name", "blank_c3_name"])
def test_constellation_text_scope_rejects_invalid_response_with_safe_diagnostics(tmp_path, violation):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"安全示例{index}", "effect": "" if index == 3 else "PRIVATE_MODEL_TEXT"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    if violation == "values":
        response["values"] = [{
            "authoring_id": "c1_extra", "label": "PRIVATE_MODEL_TEXT", "value": "2", "unit": "count",
        }]
        expected_loc = ["values"]
        expected_type = "scope_invalid"
    elif violation in {"missing_c3_name", "blank_c3_name"}:
        if violation == "missing_c3_name":
            del response["constellations"][2]["name"]
        else:
            response["constellations"][2]["name"] = ""
        expected_loc = ["constellations", 2, "name"]
        expected_type = "scope_invalid"
    else:
        condition = {"operator": "constellation_level_at_least", "minimum_level": 2}
        if violation == "structured_modifier":
            condition["actor_scope"] = "owner"
        response["constellations"][1]["mechanic_modifiers"] = [{
            "modifier_id": "c2_modifier",
            "constellation_id": "C2",
            "rule_id": "synthetic_rule",
            "operation": "add_condition",
            "condition_id": "synthetic_condition",
            "condition": {"operator": "all", "conditions": [condition]},
        }]
        expected_loc = ["constellations", 1, "mechanic_modifiers"]
        if violation == "missing_operand":
            expected_loc += [0, "condition", "conditions", 0]
        expected_type = "value_error" if violation == "missing_operand" else "scope_invalid"

    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(response, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "为当前技能生成六命座文本。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        run = _poll(client, run_id)
        assert run["status"] == "SUCCEEDED", run.get("error")
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        draft = _accept_stage_b_typed_candidate(client, url)
        rejected = client.post(f"{url}/propose-numeric", json={
            "expected_revision": draft["revision"], "proposal_scope": "constellations",
        })
        assert rejected.status_code == 422, rejected.text
        error = rejected.json()["error"]
        assert "六命座" in error["message"]
        assert "草稿保持不变" in error["message"]
        errors = error["details"]["field_errors"]
        assert any(item["loc"] == expected_loc and item["type"] == expected_type and item["reason"]
                   for item in errors)
        if violation == "missing_operand":
            assert error["details"]["reason_code"] == "AUTHORING_NUMERIC_SCHEMA_INVALID"
            assert any("actor_scope" in item["reason"] for item in errors)
        assert "PRIVATE_MODEL_TEXT" not in rejected.text
        current = client.get(url).json()
        assert current["revision"] == draft["revision"]
        assert current["draft"] == draft["draft"]
        with PersistenceUnitOfWork(service.database_path) as unit:
            saved_run = unit.combat_skillkit_generation_runs.get(run_id)
            audit = next(item for item in reversed(saved_run.audits) if item.get("proposal_scope") == "constellations")
            assert audit["outcome"] == "FAILED"
            assert audit["provider_call_status"] == "RESPONSE_RECEIVED"
            assert audit["field_errors"] == errors
            assert audit["diagnostic_artifact_status"] == "AVAILABLE"
            assert audit["diagnostic_artifact_id"]
        reopened = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}")
        public_audit = next(
            item for item in reversed(reopened.json()["audits"])
            if item.get("proposal_scope") == "constellations"
        )
        assert public_audit["response_contract"] == COMBAT_AUTHORING_CONSTELLATIONS_V1
        assert public_audit["field_errors"] == errors
        assert "PRIVATE_MODEL_TEXT" not in reopened.text
        assert len(provider.requests) == 3


def test_constellation_segmented_names_preserve_effects_and_allow_manual_repair(tmp_path):
    """Keep one paid response reviewable, including the fixed C3 name-only slot."""
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    generated = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"命座{index}", "effect": "" if index == 3 else f"既有技能强化效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    generated["constellations"][1]["name"] = "裂光·回环"
    generated["constellations"][2]["name"] = "静默／远行"
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(generated, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "为当前技能生成六命座。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        assert _poll(client, run_id)["status"] == "SUCCEEDED"
        run_url = f"/api/combat-designer/ai/generation-runs/{run_id}"
        url = f"{run_url}/authoring-draft"
        draft = _accept_stage_b_typed_candidate(client, url)
        response = client.post(f"{url}/propose-numeric", json={
            "expected_revision": draft["revision"], "proposal_scope": "constellations",
        })
        assert response.status_code == 200, response.text
        proposal = response.json()
        assert proposal["status"] == "REVIEW_REQUIRED"
        assert proposal["provider_call_count"] == 1
        assert [item["name"] for item in proposal["numeric"]["constellations"]] == [
            item["name"] for item in generated["constellations"]
        ]
        fixed_c3 = proposal["numeric"]["constellations"][2]
        assert fixed_c3["progression_modifiers"]["skill_level_bonus"] == CONSTELLATION_3_SKILL_LEVEL_BONUS
        assert fixed_c3["effect"] == format_constellation_3_fixed_effect(
            include_r=draft["draft"]["r_status"] == "DEFINED",
            skills=draft["draft"]["skills"],
        )
        affected = {
            item["id"]: item["rule_issues"]
            for item in proposal["constellation_items"] if item["rule_issues"]
        }
        assert set(affected) == {"C2", "C3"}
        for target_id, issues in affected.items():
            assert issues[0]["code"] == _CONSTELLATION_NAME_HARD_RULE
            assert issues[0]["target_id"] == target_id
            assert target_id in issues[0]["message"]

        reopened = client.get(run_url).json()
        audit = next(item for item in reopened["audits"] if item.get("attempt_id") == proposal["attempt_id"])
        assert audit["outcome"] == "SUCCEEDED"
        assert audit["name_policy_version"] == _CONSTELLATION_NAME_POLICY_VERSION
        assert {item["target_id"] for item in audit["field_errors"]} == {"C2", "C3"}
        assert all(item["rule_code"] == _CONSTELLATION_NAME_HARD_RULE for item in audit["field_errors"])
        assert reopened["authoring_numeric_proposal"]["constellation_items"] == proposal["constellation_items"]
        assert client.get(url).json()["draft"] == draft["draft"]

        review_url = f'{url}/proposals/{proposal["attempt_id"]}/constellations'
        refused = client.post(f"{review_url}/resolve", json={
            "expected_revision": draft["revision"], "resolutions": {"C2": "apply_ai"},
        })
        assert refused.status_code == 422, refused.text
        assert refused.json()["error"]["details"]["field_errors"][0]["target_id"] == "C2"
        assert client.get(url).json()["revision"] == draft["revision"]

        accepted_c1 = client.post(f"{review_url}/resolve", json={
            "expected_revision": draft["revision"], "resolutions": {"C1": "apply_ai"},
        })
        assert accepted_c1.status_code == 200, accepted_c1.text
        revision = accepted_c1.json()["revision"]
        for target_id, name in (("C2", "裂光回环"), ("C3", "静默远行")):
            edited = client.put(f"{review_url}/{target_id}", json={
                "expected_revision": revision, "name": name,
            })
            assert edited.status_code == 200, edited.text
            item = next(entry for entry in edited.json()["constellation_items"] if entry["id"] == target_id)
            assert item["rule_issues"] == []
            assert item["proposed"]["name"] == name
            original = next(entry for entry in proposal["numeric"]["constellations"] if entry["id"] == target_id)
            assert item["proposed"]["effect"] == original["effect"]
            assert client.get(url).json()["revision"] == revision

        applied = client.post(f"{review_url}/resolve", json={
            "expected_revision": revision,
            "resolutions": {"C2": "apply_ai", "C3": "apply_ai"},
        })
        assert applied.status_code == 200, applied.text
        saved = {item["id"]: item for item in applied.json()["draft"]["numeric"]["constellations"]}
        assert saved["C2"]["name"] == "裂光回环"
        assert saved["C2"]["effect"] == generated["constellations"][1]["effect"]
        assert saved["C3"]["name"] == "静默远行"
        assert saved["C3"]["effect"] == fixed_c3["effect"]
        assert saved["C3"]["progression_modifiers"] == fixed_c3["progression_modifiers"]
        assert len(provider.requests) == 3


@pytest.mark.parametrize("intent", [
    "为队友提供治疗与增益的纯辅助",
    "承受攻击后触发防护反击",
    "两种资源组合决定技能分支",
    "对多个目标施加并转移控制",
    "记录伤害并在延迟后结算",
])
def test_distinct_authoring_intents_are_preserved_as_gaps(intent):
    payload = _mechanics_v2().model_dump(mode="json")
    payload.pop("mechanic_program")
    # Authoring IR V1 does not own the compiler's dynamic-resource metadata.
    payload.pop("dynamic_resource_scaling_version", None)
    payload["schema_version"] = COMBAT_SKILLKIT_AUTHORING_IR_V1
    payload["mechanism_notes"] = [intent]
    payload["skills"]["support"]["description"] = intent
    authoring = CombatSkillKitAuthoringIRV1.model_validate(payload)
    compiled = authoring_to_mechanics(authoring)
    assert compiled.skills["support"].description == intent
    assert compiled.mechanic_program is not None
    assert compiled.mechanic_program.capability_gaps[0].intent == intent
    assert not compiled.mechanic_program.feature_bindings


def test_missing_support_repair_fills_only_missing_slot(tmp_path):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    # Authoring IR V1 owns creative skills/states/notes, not the compiler's
    # dynamic-resource version metadata; that belongs to Mechanic Intent IR.
    authoring.pop("dynamic_resource_scaling_version", None)
    authoring["schema_version"] = COMBAT_SKILLKIT_AUTHORING_IR_V1
    authoring["mechanism_notes"] = []
    incomplete = json.loads(json.dumps(authoring))
    del incomplete["skills"]["support"]
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run = _start(client)
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        draft = client.get(f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft').json()
        assert draft["draft_status"] == "COMPLETE_DRAFT"
        assert draft["draft"]["skills"]["support"]["name"] == authoring["skills"]["support"]["name"]
        assert draft["draft"]["skills"]["e"]["name"] == incomplete["skills"]["e"]["name"]
    assert _provider_contract_names(provider) == [
        "combat_skillkit_concept_ir_v2",
        "combat_skillkit_mechanic_intent_ir_v1",
        "combat_skillkit_mechanic_intent_ir_v1",
        "combat_authoring_numeric_proposal_ir_v2",
        "combat_authoring_numeric_proposal_ir_v2",
    ]


def test_user_skill_request_has_one_bounded_repair(tmp_path):
    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    numeric = _numeric(concept, mechanics)
    bad = {"schema_version": "combat_authoring_skill_ir_v1", "slot": "support", "skill": {"status": "DEFINED"}}
    good = {"schema_version": "combat_authoring_skill_ir_v1", "slot": "support", "skill": authoring["skills"]["support"]}
    provider = FakeProvider([(json.dumps(item, ensure_ascii=False), "stop") for item in [concept.model_dump(mode="json"), authoring, numeric.model_dump(mode="json"), bad, good]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run = _start(client)
        assert _poll(client, run["run_id"])["status"] == "SUCCEEDED"
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        before = client.get(url).json()
        request_payload = {
            "slot": "support",
            "expected_revision": before["revision"],
            "request_id": "a" * 32,
        }
        response = client.post(f"{url}/propose-skill", json=request_payload)
        assert response.status_code == 200, response.text
        assert "玩家可见效果" in provider.requests[-1]["messages"][0]["content"]
        assert response.json()["request_id"] == request_payload["request_id"]
        after_proposal = client.get(url).json()
        assert after_proposal["revision"] == before["revision"]
        assert after_proposal["draft"] == before["draft"]
        assert after_proposal["linked_generation_run"] != before["linked_generation_run"]
        provider_call_count = len(provider.requests)
        repeated = client.post(f"{url}/propose-skill", json=request_payload)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["attempt_id"] == response.json()["attempt_id"]
        assert repeated.json()["skill"] == response.json()["skill"]
        assert repeated.json()["provider_call_count"] == 0
        assert repeated.json()["reused_existing_proposal"] is True
        assert len(provider.requests) == provider_call_count
        assert "玩家可见效果" in provider.requests[-2]["messages"][0]["content"]
        assert "玩家可见效果" in provider.requests[-1]["messages"][0]["content"]
    assert _provider_contract_names(provider) == [
        "combat_skillkit_concept_ir_v2",
        "combat_skillkit_mechanic_intent_ir_v1",
        "combat_authoring_numeric_proposal_ir_v2",
        "combat_authoring_numeric_proposal_ir_v2",
        "combat_authoring_skill_intent_ir_v1",
        "combat_authoring_skill_intent_ir_v1",
    ]


@pytest.mark.parametrize(("slot", "role"), [("basic_attack", "build"), ("e", "setup")])
def test_scoped_resource_gain_is_not_blocked_by_a_legacy_state_namespace_collision(slot, role):
    """A stale Stage B State with a Resource ID must not shadow a typed ResourceReference.

    This mirrors the current single-skill failure: Stage A owns ``sample_stack``
    as a Resource, while an older Stage B snapshot also declares that text ID as
    a State. The conflict remains diagnostic and cannot satisfy State references.
    """
    concept = _concept_v2().model_dump(mode="json")
    concept["resources"] = [{
        "resource_id": "sample_stack",
        "name": "采样",
        "purpose": "记录普攻命中次数。",
        "gained_by_slots": [slot],
        "spent_by_slots": ["e", "q"],
        "accumulates": True,
    }]
    legacy_source = {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": {},
        "states": [{
            "state_id": "sample_stack",
            "name": "采样",
            "purpose": "历史 Stage B 中与采样 Resource 冲突的状态定义。",
            "lifecycle": "timed",
        }],
        "mechanism_notes": [],
    }
    run_id = f"legacy-resource-state-collision-{slot}"
    saved = {
        "draft": {
            "run_id": run_id,
            "core_concept": concept,
            "skills": {},
            "states": extract_authoring_draft(
                {"states": legacy_source["states"]}, run_id
            ).model_dump(mode="json")["states"],
        },
        "revision": 1,
    }
    run = type("Run", (), {
        "run_id": run_id,
        "skill_proposal": None,
        "audits": [],
    })()
    context = _saved_authoring_mechanic_context(
        run,
        saved,
        source_payload=legacy_source,
        replacing_skill_slot=slot,
    )
    intent = {
        "schema_version": "combat_authoring_skill_intent_ir_v1",
        "slot": slot,
        "skill": {
            "status": "DEFINED",
            "name": "命中采样",
            "description": "普通攻击命中后获得一层采样。",
            "input_type": "direct_action",
            "trigger": "技能命中时。",
            "role_in_loop": role,
            "actions": [{
                "kind": "resource_gain",
                "target": "self",
                "trigger_text": "技能命中时。",
                "detail": "获得一层采样。",
                "resource": {"namespace": "resource", "id": "sample_stack"},
                "timing_intent": "direct_hit",
            }],
        },
        "state_definitions": [],
    }

    try:
        proposal = _validate_authoring_skill_proposal(
            run, saved, slot, intent, saved_mechanics=context
        )
    except Exception as error:
        pytest.fail(json.dumps(getattr(error, "details", {}), ensure_ascii=False))

    assert proposal.skill.actions[0].kind == "resource_gain"
    assert proposal.skill.actions[0].reference_id == "sample_stack"
    assert context.state_namespace_conflicts == ["sample_stack"]
    assert all(state.state_id != "sample_stack" for state in context.states)

    invalid_state_use = copy.deepcopy(intent)
    invalid_action = invalid_state_use["skill"]["actions"][0]
    invalid_action["kind"] = "state_apply"
    invalid_action.pop("resource")
    invalid_action["state"] = {"namespace": "state", "id": "sample_stack"}
    invalid_action["state_operation"] = "create_after_direct_hit"
    with pytest.raises(CreativeIRValidationError) as error:
        _validate_authoring_skill_proposal(
            run,
            saved,
            slot,
            invalid_state_use,
            saved_mechanics=context,
        )
    assert error.value.details["field_errors"][0]["rule_code"] == "RESOURCE_ID_USED_AS_STATE"


def _sample_stack_skill_scenario():
    """Build synthetic Stage A and skill data for Resource/State boundary tests."""
    concept_payload = _concept_v2().model_dump(mode="json")
    concept_payload["resources"] = [{
        "resource_id": "sample_stack",
        "name": "采样",
        "purpose": "记录普攻命中次数。",
        "gained_by_slots": ["basic_attack", "e", "support"],
        "spent_by_slots": ["e", "q"],
        "accumulates": True,
    }]
    concept = type(_concept_v2()).model_validate(concept_payload)

    mechanics_payload = _mechanics_v2().model_dump(mode="json")
    for skill in mechanics_payload["skills"].values():
        for action in skill.get("actions", []):
            if action.get("kind") in {"resource_gain", "resource_spend"}:
                action["reference_id"] = "sample_stack"
        for mode in skill.get("modes", []):
            for action in mode.get("actions", []):
                if action.get("kind") in {"resource_gain", "resource_spend"}:
                    action["reference_id"] = "sample_stack"
    mechanics = type(_mechanics_v2()).model_validate(mechanics_payload)
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    numeric = _numeric(concept, mechanics)
    proposal = {
        "schema_version": "combat_authoring_skill_intent_ir_v1",
        "slot": "basic_attack",
        "skill": {
            "status": "DEFINED",
            "name": "追街回响",
            "description": "普通攻击命中造成伤害并获得一层采样。",
            "input_type": "direct_action",
            "trigger": "普通攻击命中时。",
            "role_in_loop": "build",
            "actions": [{
                "kind": "resource_gain",
                "target": "self",
                "trigger_text": "普通攻击命中时。",
                "detail": "获得一层采样。",
                "resource": {"namespace": "resource", "id": "sample_stack"},
                "timing_intent": "direct_hit",
            }],
        },
        "state_definitions": [],
    }
    return concept_payload, authoring, numeric, proposal


def _inject_legacy_resource_state_collision(service, client, run_id, legacy_authoring=None):
    """Seed an isolated historical State/Resource collision for scoped edit tests."""
    url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
    before = client.get(url).json()
    legacy_source = copy.deepcopy(legacy_authoring) if legacy_authoring is not None else {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": {},
        "states": [],
        "mechanism_notes": [],
    }
    legacy_source["states"] = [
        *legacy_source.get("states", []),
        {
            "state_id": "sample_stack",
            "name": "采样",
            "purpose": "旧 Stage B 把 Stage A Resource 重复表示成 State。",
            "lifecycle": "timed",
        },
    ]
    state_descriptions = extract_authoring_draft(
        {"states": legacy_source["states"]}, run_id
    ).model_dump(mode="json")["states"]
    artifact = service.response_artifact_store.save(
        run_id=run_id,
        stage="skill_mechanics",
        response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1,
        structured_output=legacy_source,
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        saved_record = unit.combat_skillkit_drafts.get(before["draft_id"])
        injected_draft = copy.deepcopy(saved_record.payload)
        injected_draft["states"] = state_descriptions
        injected_draft["source_artifact_id"] = artifact.artifact_id
        unit.combat_skillkit_drafts.update(
            before["draft_id"],
            saved_record.revision,
            payload=injected_draft,
            source_fingerprint=saved_record.source_fingerprint,
        )
        current_run = unit.combat_skillkit_generation_runs.get(run_id)
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=current_run.revision,
            error={"details": {
                "diagnostic_artifact_stage": "skill_mechanics",
                "source_artifact_id": artifact.artifact_id,
            }},
        )
    return url


def test_single_skill_api_replays_valid_resource_proposal_without_automatic_repair(tmp_path):
    concept_payload, authoring, numeric, proposal = _sample_stack_skill_scenario()
    provider = FakeProvider([
        (json.dumps(concept_payload, ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
        (json.dumps(proposal, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run = _start(client)
        completed = _poll(client, run["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        _inject_legacy_resource_state_collision(service, client, run["run_id"], authoring)
        before_review = client.get(url).json()
        response = client.post(f"{url}/propose-skill", json={
            "slot": "basic_attack",
            "expected_revision": before_review["revision"],
            "request_id": "b" * 32,
        })
        assert response.status_code == 200, response.text
        assert "获得一层采样" in response.json()["skill"]["actions"][0]
        assert response.json()["provider_call_count"] == 1
        after_proposal = client.get(url).json()
        assert after_proposal["revision"] == before_review["revision"]
        assert after_proposal["draft"] == before_review["draft"]
        assert after_proposal["linked_generation_run"] != before_review["linked_generation_run"]
        request_context = json.loads(provider.requests[-1]["messages"][-1]["content"])
        assert request_context["local_skill_contract"]["resource_permissions"][0]["can_gain"] is True
        assert request_context["verified_saved_mechanics"]["blocked_state_namespace_ids"] == ["sample_stack"]
        assert all(
            item["state"]["id"] != "sample_stack"
            for item in request_context["verified_saved_mechanics"]["states"]
        )
        assert {"passive", "e", "q", "support"}.issubset(
            request_context["verified_saved_mechanics"]["skills"]
        )
        assert _provider_contract_names(provider) == [
            "combat_skillkit_concept_ir_v2",
            "combat_skillkit_mechanic_intent_ir_v1",
            "combat_authoring_numeric_proposal_ir_v2",
            "combat_authoring_numeric_proposal_ir_v2",
            "combat_authoring_skill_intent_ir_v1",
        ]


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_SKILL_MODIFICATION_BROWSER") != "1",
    reason="Requires original port 3000 and local Chromium",
)
def test_single_skill_modification_reviews_before_saving_in_original_browser(tmp_path):
    """The scoped edit opens a real diff and saves only after the user's click."""
    from playwright.sync_api import expect, sync_playwright

    concept_payload, authoring, numeric, proposal = _sample_stack_skill_scenario()
    provider = FakeProvider([
        (json.dumps(concept_payload, ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
        (json.dumps(proposal, ensure_ascii=False), "stop"),
        (json.dumps(proposal, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run = _start(client)
        completed = _poll(client, run["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")
        url = _inject_legacy_resource_state_collision(service, client, run["run_id"], authoring)
        initial = client.get(url).json()
        old_skill = copy.deepcopy(initial["draft"]["skills"]["basic_attack"])
        old_e = copy.deepcopy(initial["draft"]["skills"]["e"])
        old_numeric = copy.deepcopy(initial["draft"]["numeric"])

        mutation_requests = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1000})

            def route_api(route):
                request = route.request
                path = "/api/" + request.url.split("/api/", 1)[1]
                if request.method != "GET":
                    mutation_requests.append((request.method, path))
                    assert path.startswith(url)
                if path == "/api/settings/llm":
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
                    path,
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
            page.goto("http://127.0.0.1:3000/skills?character_id=test_striker")
            page.get_by_label("打开已保存的战斗设计草稿").select_option(
                value=f"authoring:{initial['draft_id']}"
            )
            editor = page.get_by_label("可编辑创作草稿")
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="skills"]').click()
            editor.locator(".combat-authoring-skill-rail button").nth(0).click()
            editor.get_by_role("button", name="AI 修改此技能", exact=True).click()

            review = editor.get_by_role("region", name="局部 AI 提案", exact=True)
            expect(review).to_be_visible(timeout=15000)
            expect(review).to_contain_text("凝霜破锋")
            expect(review).to_contain_text("追街回响")
            expect(review).to_contain_text("修复前")
            expect(review).to_contain_text("建议内容")
            assert client.get(url).json()["draft"] == initial["draft"]

            evidence = Path(os.environ.get("COMBAT_SKILL_MODIFICATION_EVIDENCE", str(tmp_path)))
            evidence.mkdir(parents=True, exist_ok=True)
            review.screenshot(path=str(evidence / "single-skill-before-after.png"))
            review.get_by_role("button", name="拒绝局部提案", exact=True).click()
            expect(review).to_have_count(0)
            assert client.get(url).json()["draft"] == initial["draft"]

            editor.get_by_role("button", name="AI 修改此技能", exact=True).click()
            review = editor.get_by_role("region", name="局部 AI 提案", exact=True)
            expect(review).to_be_visible(timeout=15000)
            review.get_by_role("button", name="接受局部提案", exact=True).click()
            expect(review).to_have_count(0)
            browser.close()

        saved = client.get(url).json()
        assert saved["draft"]["skills"]["basic_attack"]["name"] == "追街回响"
        assert saved["draft"]["skills"]["basic_attack"] != old_skill
        assert saved["draft"]["skills"]["e"] == old_e
        assert saved["draft"]["numeric"] == old_numeric
        assert len(provider.requests) == 5
        assert sum(
            method == "POST" and path.endswith("/propose-skill")
            for method, path in mutation_requests
        ) == 2
        assert sum(method == "PUT" and path == url for method, path in mutation_requests) == 1


def test_failed_partial_run_keeps_numeric_blocked_until_typed_mechanics_are_complete(tmp_path):
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    full = mechanics.model_dump(mode="json")
    full.pop("mechanic_program")
    full.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    incomplete = json.loads(json.dumps(full))
    incomplete["skills"].pop("support")
    numeric = {"schema_version": "combat_authoring_numeric_ir_v1", "values": [{"authoring_id": "e_damage", "label": "E伤害", "value": "100", "unit": "%", "level_12": "150", "level_15": "175"}], "constellations": [{"id": f"C{i}", "name": f"命座{i}", "effect": f"效果{i}"} for i in range(1, 7)], "rotations": []}
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(incomplete), "stop"),
        (json.dumps(incomplete), "stop"),
        (json.dumps({"schema_version": "combat_authoring_skill_ir_v1", "slot": "support", "skill": full["skills"]["support"]}), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric)), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])
        assert failed["status"] == "FAILED"
        url = f'/api/combat-designer/ai/generation-runs/{accepted["run_id"]}/authoring-draft'
        draft = client.get(url).json()
        assert draft["draft_status"] == "PARTIAL_DRAFT"
        proposed = client.post(f"{url}/propose-skill", json={"expected_revision": draft["revision"], "slot": "support"})
        assert proposed.status_code == 200, proposed.text
        latest = client.get(url).json()
        body = json.loads(json.dumps(latest["draft"]))
        body["skills"]["support"] = proposed.json()["skill"]
        saved = client.put(url, json={"expected_revision": latest["revision"], "base_draft": latest["draft"], "draft": body})
        assert saved.status_code == 200, saved.text
        run_url = f'/api/combat-designer/ai/generation-runs/{accepted["run_id"]}'
        skill_change = client.get(run_url).json()["recent_authoring_change"]
        assert skill_change["stage"] == "authoring_skill"
        assert skill_change["target_slot"] == "support"
        assert skill_change["before"]["name"] == ""
        assert skill_change["after"] == proposed.json()["skill"]
        before_numeric = client.get(url).json()
        numeric_result = client.post(f"{url}/propose-numeric", json={"expected_revision": saved.json()["revision"]})
        assert numeric_result.status_code == 422, numeric_result.text
        numeric_error = numeric_result.json()["error"]
        assert numeric_error["code"] == "COMBAT_AUTHORING_NUMERIC_PROPOSAL_FAILED"
        assert numeric_error["details"]["reason_code"] == "NUMERIC_REFERENCE_INVALID"
        capability_fields = {
            item["field_path"] for item in numeric_error["details"]["capability_gaps"]
        }
        assert {"skills.basic_attack", "skills.e", "skills.passive", "skills.q", "states"} <= capability_fields
        after_numeric = client.get(url).json()
        assert after_numeric["revision"] == before_numeric["revision"]
        assert after_numeric["draft"] == before_numeric["draft"]
        assert after_numeric["draft"]["numeric"] is None
        pending_run = client.get(run_url).json()
        assert pending_run["authoring_numeric_proposal"] is None
    assert len(provider.requests) == 5


@pytest.mark.parametrize("intent", [
    "纯辅助：为队友提供恢复与增益",
    "防护反击：防御成功后反击来袭目标",
    "双资源：按资源组合选择两条分支",
    "多目标控制：对多个敌人施加控制并转移",
    "延迟结算：记录伤害并在窗口结束后兑现",
])
def test_generic_character_draft_roundtrip(tmp_path, intent):
    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[intent])
    authoring["skills"]["e"]["description"] = intent
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run = _start(client)
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        draft = client.get(url).json()
        assert draft["mechanism_status"] == "WITH_GAPS"
        assert draft["draft"]["skills"]["e"]["description"] == intent
        assert len(draft["draft"]["stage_c_proposal"]["constellations"]) == 6
        original_support = draft["draft"]["skills"]["support"]
        draft["draft"]["skills"]["e"]["description"] += "（已编辑）"
        assert client.put(url, json={"expected_revision": draft["revision"], "draft": draft["draft"]}).status_code == 200
        reopened = client.get(url).json()["draft"]
        assert reopened["skills"]["e"]["description"].endswith("（已编辑）")
        assert reopened["skills"]["support"] == original_support


def test_authoring_curve_uses_existing_level_anchors_and_half_up_rounding():
    proposal = CombatAuthoringNumericIRV1.model_validate({
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [
            {"authoring_id": "e_damage", "label": "E伤害", "value": "1.05", "unit": "flat"},
            {"authoring_id": "q_damage", "label": "Q伤害", "value": "100", "unit": "%", "level_12": "200", "level_15": "260"},
        ],
        "constellations": [],
    })
    standard = {"curve_id": "canon_level_scale_v1", "factors": [str(Decimal("1") + Decimal(i) / 10) for i in range(15)]}
    expanded = expand_authoring_numeric_curve(proposal, standard)
    assert len(expanded.values[0].level_values) == 15
    assert expanded.values[0].level_values[0] == Decimal("1.1")
    assert expanded.values[1].level_values[0] == Decimal("100.0")
    assert expanded.values[1].level_values[11] == Decimal("200.0")
    assert expanded.values[1].level_values[14] == Decimal("260.0")
    partial = CombatAuthoringNumericIRV1.model_validate({"schema_version": "combat_authoring_numeric_ir_v1", "values": [{"authoring_id": "e_damage", "label": "E伤害", "value": "100", "unit": "%", "level_12": "200"}]})
    assert expand_authoring_numeric_curve(partial, None).values[0].level_values == []


def test_static_authoring_values_do_not_require_a_growth_curve(tmp_path):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(_numeric(concept, mechanics).model_dump(mode="json")), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run = _start(client)
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        current = _accept_stage_b_typed_candidate(client, url)
        values = _complete_numeric_proposal(authoring, concept)["values"]
        e_damage = next(item for item in values if item["authoring_id"] == "e_damage")
        e_damage.update({
            "label": "E伤害倍率",
            "value": "100",
            "unit": "%ATK",
            "level_12": "150",
            "level_15": "175",
        })
        resource_cap = next(item for item in values if item["target_id"] == "resource_frost_momentum_cap")
        resource_cap.update({
            "label": "霜势容量上限",
            "value": "6",
            "level_12": None,
            "level_15": None,
            "level_values": [],
        })
        constellations = copy.deepcopy(current["draft"]["stage_c_proposal"]["constellations"])
        include_r = current["draft"]["r_status"] == "DEFINED"
        c3 = next(item for item in constellations if item["id"] == "C3")
        c3.update({
            "effect": CONSTELLATION_3_FIXED_EFFECT_WITH_R if include_r else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
            "progression_modifiers": {
                "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITH_R if include_r else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R),
            },
        })
        numeric = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": values,
            "constellations": constellations,
            "rotations": [],
        }
        draft = {
            **current["draft"],
            "standard_growth_curve": None,
            "numeric": numeric,
        }
        CombatAuthoringDraftV1.model_validate(draft)
        saved = client.put(url, json={"expected_revision": current["revision"], "draft": draft})
        assert saved.status_code == 200, saved.text
        persisted = saved.json()
        persisted_values = {item["target_id"]: item for item in persisted["draft"]["numeric"]["values"]}
        assert len(persisted_values[e_damage["target_id"]]["level_values"]) == 15
        assert persisted_values[resource_cap["target_id"]]["level_values"] == []
        assert persisted["completion_plan"]["needs_numeric"] is False
        blocked = client.post(f"{url}/propose-numeric", json={
            "expected_revision": persisted["revision"],
            "completion_only": True,
            "allow_unapplied_retry": True,
        })
        assert blocked.status_code == 409
        assert blocked.json()["error"]["details"]["reason_code"] == "NO_MISSING_NUMERIC_CONTENT"
        assert _provider_contract_names(provider) == [
            "combat_skillkit_concept_ir_v2",
            "combat_skillkit_mechanic_intent_ir_v1",
            "combat_authoring_numeric_proposal_ir_v2",
            "combat_authoring_numeric_proposal_ir_v2",
        ]


def test_legacy_unapplied_numeric_audit_requires_authorization_when_values_exist(tmp_path):
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(_numeric(concept, mechanics).model_dump(mode="json")), "stop"),
        (json.dumps(_numeric_proposal_with_basis({"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "constellations": [], "rotations": []})), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run = _start(client)
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        current = client.get(url).json()
        draft = json.loads(json.dumps(current["draft"]))
        draft["standard_growth_curve"] = None
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{
                "authoring_id": "e_damage",
                "label": "E伤害倍率",
                "value": "100",
                "unit": "%ATK",
                "level_12": "150",
            }],
            "constellations": [
                {key: item[key] for key in ("id", "name", "effect")}
                for item in current["draft"]["stage_c_proposal"]["constellations"]
            ],
            "rotations": [],
        }
        saved = client.put(url, json={"expected_revision": current["revision"], "draft": draft})
        assert saved.status_code == 200, saved.text
        with PersistenceUnitOfWork(service.database_path) as unit:
            run_record = unit.combat_skillkit_generation_runs.get(run["run_id"])
            audits = [*run_record.audits, {
                "attempt_id": "legacy-success-without-body",
                "attempt_kind": "USER_NUMERIC_PROPOSAL",
                "stage": "authoring_numeric",
                "attempt_state": "COMPLETED",
                "outcome": "SUCCEEDED",
                "provider_call_status": "RESPONSE_RECEIVED",
            }]
            unit.combat_skillkit_generation_runs.update(
                run["run_id"], expected_revision=run_record.revision, audits=audits
            )

        blocked = client.post(f"{url}/propose-numeric", json={"expected_revision": saved.json()["revision"]})
        assert blocked.status_code == 409
        assert blocked.json()["error"]["details"]["reason_code"] == "UNAPPLIED_OR_UNKNOWN_NUMERIC_PROPOSAL"
        assert _provider_contract_names(provider) == [
            "combat_skillkit_concept_ir_v2",
            "combat_skillkit_mechanic_intent_ir_v1",
            "combat_authoring_numeric_proposal_ir_v2",
            "combat_authoring_numeric_proposal_ir_v2",
        ]


def test_numeric_proposal_rejects_unbound_new_parameter_after_inventory_exists(tmp_path):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal, _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    valid_inventory = _complete_numeric_proposal(authoring, concept)["values"]
    e_damage = next(item for item in valid_inventory if item["authoring_id"] == "e_damage")
    e_damage.update({
        "label": "E伤害倍率",
        "value": "100",
        "unit": e_damage["unit"],
        "level_12": "150",
        "level_15": "175",
    })
    invalid_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [
            copy.deepcopy(e_damage),
            {
                "authoring_id": "e_crystal_break",
                "label": "E晶裂额外倍率",
                "value": "0",
                "unit": "%",
            },
        ],
        "constellations": [],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(_numeric_proposal_with_basis(invalid_response), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "只验证已有 Numeric Target 目录拒绝未绑定的新参数。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run = started.json()
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        current = _accept_stage_b_typed_candidate(client, url)
        draft = json.loads(json.dumps(current["draft"]))
        draft["standard_growth_curve"] = None
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [copy.deepcopy(e_damage)],
            "constellations": [],
            "rotations": [],
        }
        saved = client.put(url, json={"expected_revision": current["revision"], "draft": draft})
        assert saved.status_code == 200, saved.text
        proposal = client.post(f"{url}/propose-numeric", json={
            "expected_revision": saved.json()["revision"],
            "completion_only": True,
        })
        assert proposal.status_code == 422
        error = proposal.json()["error"]
        assert error["details"]["reason_code"] == "NUMERIC_REFERENCE_INVALID"
        assert any(item["authoring_id"] == "e_crystal_break" and item["rule_code"] == "NUMERIC_TARGET_REFERENCE_REQUIRED"
                   for item in error["details"]["field_errors"])
        assert _provider_contract_names(provider) == [
            "combat_skillkit_concept_ir_v2",
            "combat_skillkit_mechanic_intent_ir_v1",
            "combat_authoring_numeric_proposal_ir_v2",
        ]


def test_constellation_numeric_proposal_is_persisted_reused_and_marked_stale(tmp_path):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal, _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    numeric_response = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{
            "authoring_id": "c1_mark_duration_bonus",
            "label": "C1 标记持续时间延长",
            "value": "2",
            "unit": "秒",
            "target_id": "state_frost_line_duration_seconds",
        }],
        "constellations": [],
        "rotations": [],
    }
    expected_numeric = CombatAuthoringNumericIRV1.model_validate(numeric_response).model_dump(mode="json")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json")), "stop"),
        (json.dumps(authoring), "stop"),
        (json.dumps(_numeric(concept, mechanics).model_dump(mode="json")), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_response), ensure_ascii=False), "stop"),
        (json.dumps(_numeric_proposal_with_basis(numeric_response), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    database_path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        run = _start(client)
        result = _poll(client, run["run_id"])
        assert result["status"] == "SUCCEEDED", result.get("error")
        url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}/authoring-draft'
        current = _accept_stage_b_typed_candidate(client, url)
        seed = json.loads(json.dumps(current["draft"]))
        c1_c6 = [
            {key: item[key] for key in ("id", "name", "effect")}
            for item in seed["stage_c_proposal"]["constellations"]
        ]
        c1_c6[0]["effect"] = "命中标记持续时间延长2秒。"
        c1_c6[2]["effect"] = CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
        c1_c6[2]["progression_modifiers"] = {
            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
            "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R),
        }
        seed["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": c1_c6,
            "rotations": [],
        }
        seeded = client.put(url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": seed,
        })
        assert seeded.status_code == 200, seeded.text
        current = seeded.json()
        proposal_url = f'{url}/propose-numeric'
        proposed = client.post(proposal_url, json={
            "expected_revision": current["revision"],
        })
        assert proposed.status_code == 200, proposed.text
        expected_numeric = proposed.json()["numeric"]
        assert expected_numeric["values"][0]["authoring_id"] == "c1_mark_duration_bonus"
        assert expected_numeric["values"][0]["target_id"]
        provider_call_count = len(provider.requests)

        repeated = client.post(proposal_url, json={"expected_revision": current["revision"]})
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["attempt_id"] == proposed.json()["attempt_id"]
        assert repeated.json()["numeric"] == expected_numeric
        assert repeated.json()["provider_call_count"] == 0
        assert len(provider.requests) == provider_call_count


        run_url = f'/api/combat-designer/ai/generation-runs/{run["run_id"]}'
        pending = client.get(run_url).json()["authoring_numeric_proposal"]
        assert pending["numeric"] == expected_numeric
        assert pending["compatibility_status"] == "CURRENT"
        assert pending["mapping_status"] == "MAPPED"

        reused = client.post(proposal_url, json={
            "expected_revision": current["revision"],
            "completion_only": True,
        })
        assert reused.status_code == 200, reused.text
        assert reused.json()["attempt_id"] == proposed.json()["attempt_id"]
        assert reused.json()["provider_call_count"] == 0
        assert len(provider.requests) == provider_call_count

        latest = client.get(url).json()
        edited = json.loads(json.dumps(latest["draft"]))
        edited["standard_growth_curve"] = None
        bound_e_damage = next(
            item for item in _complete_numeric_proposal(authoring, concept)["values"]
            if item["authoring_id"] == "e_damage"
        )
        bound_e_damage.update({
            "label": "E伤害倍率",
            "value": "100",
            "unit": "%ATK",
            "level_12": "150",
        })
        edited["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [bound_e_damage],
            "constellations": copy.deepcopy(latest["draft"]["numeric"]["constellations"]),
            "rotations": [],
        }
        edited["skills"]["support"]["description"] += "（用户编辑）"
        CombatAuthoringDraftV1.model_validate(edited)
        update = client.put(url, json={
            "expected_revision": latest["revision"],
            "base_draft": latest["draft"],
            "draft": edited,
        })
        assert update.status_code == 200, update.text
        stale = client.get(run_url).json()["authoring_numeric_proposal"]
        assert stale["compatibility_status"] == "STALE"
        assert stale["mapping_status"] == "MAPPED"

    reloaded_service, _ = _service(tmp_path, FakeProvider([]))
    with TestClient(create_app(database_path=database_path, combat_designer_service=reloaded_service)) as restarted:
        recovered = restarted.get(run_url).json()["authoring_numeric_proposal"]
        assert recovered["numeric"] == expected_numeric
        assert recovered["compatibility_status"] == "STALE"
        assert len(provider.requests) == provider_call_count


def test_explicit_constellation_redesign_is_allowed_for_a_complete_saved_set(tmp_path):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal, _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    e_damage_target = next(
        item["target_id"] for item in _complete_numeric_proposal(authoring, concept)["values"]
        if item["authoring_id"] == "e_damage"
    )
    original_numeric = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{
            "authoring_id": "e_damage",
            "label": "E 伤害倍率",
            "value": "120",
            "unit": "%",
            "target_id": e_damage_target,
            "level_12": "200",
            "level_15": "225",
        }],
        "constellations": [
            {"id": f"C{index}", "name": f"旧命座{index}", "effect": f"既有命座效果{index}"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    legacy_stage_c = _numeric(concept, mechanics).model_dump(mode="json")
    legacy_stage_c["constellations"][0]["name"] = "StageC旧命座名"
    legacy_stage_c["constellations"][0]["effect"] = "StageC旧命座效果"
    redesigned_numeric = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {
                "id": f"C{index}",
                "name": f"新命座{index}",
                "effect": "" if index == 3 else f"重新设计效果{index}",
            }
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(redesigned_numeric, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "仅用于隔离验证完整命座集可重新设计。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run = _poll(client, started.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft"
        current = _accept_stage_b_typed_candidate(client, url)
        draft = json.loads(json.dumps(current["draft"]))
        draft["numeric"] = original_numeric
        draft["stage_c_proposal"] = legacy_stage_c
        saved = client.put(url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": draft,
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["completion_plan"]["needs_constellations"] is False

        response = client.post(f"{url}/propose-numeric", json={
            "expected_revision": saved.json()["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
        })
        assert response.status_code == 200, response.text
        assert [item["name"] for item in response.json()["numeric"]["constellations"]] == [
            f"新命座{index}" for index in range(1, 7)
        ]
        assert response.json()["redesign_existing"] is True
        assert response.json()["attempt_id"]
        c3 = response.json()["numeric"]["constellations"][2]
        include_r = current["draft"]["r_status"] == "DEFINED"
        assert c3["effect"] == format_constellation_3_fixed_effect(
            include_r=include_r, skills=current["draft"]["skills"],
        )
        assert c3["progression_modifiers"] == {
            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
            "skill_slots": list(
                CONSTELLATION_3_SKILL_SLOTS_WITH_R
                if include_r
                else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
            ),
        }
        persisted = client.get(f"/api/combat-designer/ai/generation-runs/{run['run_id']}").json()
        assert persisted["authoring_numeric_proposal"]["numeric"] == response.json()["numeric"]
        assert persisted["authoring_numeric_proposal"]["redesign_existing"] is True
    assert len(provider.requests) == 3
    provider_authoring_payload = json.loads(provider.requests[-1]["messages"][-1]["content"])
    assert provider_authoring_payload["redesign_existing"] is True
    serialized_request = json.dumps(provider_authoring_payload, ensure_ascii=False)
    assert "既有命座效果1" not in serialized_request
    assert "旧命座1" not in serialized_request
    assert "StageC旧命座效果" not in serialized_request
    assert "StageC旧命座名" not in serialized_request
    assert provider_authoring_payload["existing_draft"]["skills"]["e"]["description"] == mechanics.skills["e"].description
    assert "core_concept" not in provider_authoring_payload["existing_draft"]
    assert "numeric" not in provider_authoring_payload["existing_draft"]
    assert response.json()["constellation_items"][0]["base"]["effect"] == "既有命座效果1"


def test_single_constellation_edit_omits_unrelated_constellation_history(tmp_path):
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    stage_c = _numeric(concept, mechanics).model_dump(mode="json")
    current_numeric = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {"id": f"C{index}", "name": f"当前命座{index}", "effect": f"当前C{index}专属机制"}
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    c2_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [{
            "id": "C2",
            "name": "新C2名称",
            "effect": "强化当前 E 技能的明确效果。",
        }],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(c2_proposal, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    database_path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "隔离验证 C2 局部修改只读取目标命座。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run = _poll(client, started.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft"
        current = _accept_stage_b_typed_candidate(client, url)
        draft = json.loads(json.dumps(current["draft"]))
        draft["numeric"] = current_numeric
        draft["stage_c_proposal"] = stage_c
        saved = client.put(url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": draft,
        })
        assert saved.status_code == 200, saved.text

        response = client.post(f"{url}/propose-numeric", json={
            "expected_revision": saved.json()["revision"],
            "target_constellation_id": "C2",
            "allow_unapplied_retry": True,
        })
        assert response.status_code == 200, response.text
        assert response.json()["numeric"]["constellations"][0]["id"] == "C2"
        assert response.json()["constellation_items"][0]["base"]["effect"] == "当前C2专属机制"

    assert len(provider.requests) == 3
    prompt_payload = json.loads(provider.requests[-1]["messages"][-1]["content"])
    sent_constellations = prompt_payload["existing_draft"]["numeric"]["constellations"]
    assert [item["id"] for item in sent_constellations] == ["C2"]
    serialized_request = json.dumps(prompt_payload, ensure_ascii=False)
    for index in (1, 3, 4, 5, 6):
        assert f"当前C{index}专属机制" not in serialized_request
    assert "当前C2专属机制" in serialized_request
    assert "core_concept" not in prompt_payload["existing_draft"]


def test_legacy_c3_proposal_is_blocked_while_other_constellations_apply(tmp_path):
    from test_combat_numeric_generation_browser import _complete_numeric_proposal, _numeric_proposal_with_basis

    concept, mechanics = _concept_v2(), _mechanics_v2()
    authoring = mechanics.model_dump(mode="json")
    authoring.pop("mechanic_program")
    authoring.update(schema_version=COMBAT_SKILLKIT_AUTHORING_IR_V1, mechanism_notes=[])
    e_damage_target = next(
        item["target_id"] for item in _complete_numeric_proposal(authoring, concept)["values"]
        if item["authoring_id"] == "e_damage"
    )
    numeric_proposal = {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [
            {
                "id": f"C{index}",
                "name": f"新命座{index}",
                "effect": "" if index == 3 else f"新命座{index} 的独立效果。",
            }
            for index in range(1, 7)
        ],
        "rotations": [],
    }
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(numeric_proposal, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    database_path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "隔离验证旧命座提案的 C3 固定规则保护。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        run = _poll(client, started.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        run_id = run["run_id"]
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        current = _accept_stage_b_typed_candidate(client, url)
        include_r = current["draft"]["r_status"] == "DEFINED"
        old_c3_effect = (
            CONSTELLATION_3_FIXED_EFFECT_WITH_R
            if include_r
            else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
        )
        old_c3_slots = (
            CONSTELLATION_3_SKILL_SLOTS_WITH_R
            if include_r
            else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
        )
        draft = json.loads(json.dumps(current["draft"]))
        draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{
                "authoring_id": "e_damage",
                "label": "E 伤害倍率",
                "value": "120",
                "unit": "%",
                "target_id": e_damage_target,
                "level_12": "200",
                "level_15": "225",
            }],
            "constellations": [
                {
                    "id": f"C{index}",
                    "name": f"原命座{index}",
                    "effect": old_c3_effect if index == 3 else f"原命座{index} 的已确认效果。",
                    "progression_modifiers": (
                        {
                            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                            "skill_slots": list(old_c3_slots),
                        }
                        if index == 3
                        else None
                    ),
                }
                for index in range(1, 7)
            ],
            "rotations": [],
        }
        saved = client.put(url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": draft,
        })
        assert saved.status_code == 200, saved.text
        response = client.post(f"{url}/propose-numeric", json={
            "expected_revision": saved.json()["revision"],
            "proposal_scope": "constellations",
            "redesign_existing": True,
        })
        assert response.status_code == 200, response.text
        attempt_id = response.json()["attempt_id"]

        with PersistenceUnitOfWork(database_path) as unit:
            run_record = unit.combat_skillkit_generation_runs.get(run_id)
            audits = json.loads(json.dumps(run_record.audits))
            audit = next(item for item in audits if item.get("attempt_id") == attempt_id)
            audit["proposal_payload"]["constellations"][2]["effect"] = "旧 AI 的额外伤害效果。"
            audit["proposal_payload"]["constellations"][2]["progression_modifiers"] = None
            unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=run_record.revision,
                audits=audits,
            )

        pending = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]
        c3_item = next(item for item in pending["constellation_items"] if item["id"] == "C3")
        assert c3_item["rule_issues"]
        resolve_url = f"{url}/proposals/{attempt_id}/constellations/resolve"
        blocked = client.post(resolve_url, json={
            "expected_revision": saved.json()["revision"],
            "resolutions": {"C3": "apply_ai"},
        })
        assert blocked.status_code == 409

        applied = client.post(resolve_url, json={
            "expected_revision": saved.json()["revision"],
            "resolutions": {
                f"C{index}": "apply_ai"
                for index in (1, 2, 4, 5, 6)
            },
        })
        assert applied.status_code == 200, applied.text
        updated = applied.json()["draft"]["numeric"]["constellations"]
        updated_by_id = {item["id"]: item for item in updated}
        assert updated_by_id["C3"]["name"] == "原命座3"
        assert updated_by_id["C3"]["effect"] == old_c3_effect
        assert updated_by_id["C2"]["name"] == "新命座2"
        assert updated_by_id["C6"]["name"] == "新命座6"

        recovered = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_numeric_proposal"]
        assert recovered is not None
        recovered_c3 = next(item for item in recovered["constellation_items"] if item["id"] == "C3")
        assert recovered_c3["rule_issues"]
        assert all(
            next(item for item in recovered["constellation_items"] if item["id"] == f"C{index}")["status"] == "APPLIED"
            for index in (1, 2, 4, 5, 6)
        )


@pytest.mark.parametrize("has_r", [False, True])
@pytest.mark.parametrize("profile_conflict", [False, True])
def test_historical_authoring_draft_reopens_and_upgrades_only_c3(
    tmp_path, monkeypatch, has_r, profile_conflict
):
    """A historical C3 can be migrated without rebasing conflicting profile facts."""

    concept = _concept_v2()
    mechanics = _mechanics_v2(has_r=has_r)
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, adapter = _service(tmp_path, provider)
    canonical_file = adapter._root / "characters" / "characters.yaml"
    canonical_before = canonical_file.read_bytes()
    original_get_character = adapter.get_character
    original_character = original_get_character("test_striker")

    old_context = copy.deepcopy(original_character.context)
    for field in ("life", "agent_profile", "combat_context"):
        old_context.pop(field, None)
    old_kit = copy.deepcopy(original_character.kit)
    old_kit["source_fingerprint"] = "historical-run-fingerprint"
    historical_character = replace(
        original_character,
        source_fingerprint="historical-run-fingerprint",
        kit=old_kit,
        context=old_context,
    )
    monkeypatch.setattr(
        adapter,
        "get_character",
        lambda character_id: historical_character
        if character_id == "test_striker"
        else original_get_character(character_id),
    )

    database_path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "test_striker",
            "brief": "验证历史草稿兼容，不修改正式 Canon。",
            "scope": ["all"],
            "workflow_mode": "legacy_full",
        })
        assert started.status_code == 202, started.text
        run = _poll(client, started.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft"
        current = client.get(url).json()
        historical = copy.deepcopy(current["draft"])
        historical["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [{
                "authoring_id": "atk_damage",
                "label": "普攻伤害倍率",
                "value": "120",
                "unit": "%",
                "level_12": "200",
                "level_15": "225",
                "level_values": [str(120 + index) for index in range(15)],
            }],
            "constellations": [
                {
                    "id": f"C{index}",
                    "name": f"已保存命座{index}",
                    "effect": f"已保存命座{index} 的效果。",
                    "progression_modifiers": None,
                }
                for index in range(1, 7)
            ],
            "rotations": ["普通攻击 → E → Q"],
        }
        c3 = next(item for item in historical["numeric"]["constellations"] if item["id"] == "C3")
        c3["name"] = "满格拾音"
        c3["effect"] = "旧版 C3 的自由描述；没有当前确定的等级槽位规则。"
        c3["progression_modifiers"] = None
        saved_history = client.put(url, json={
            "expected_revision": current["revision"],
            "base_draft": current["draft"],
            "draft": historical,
        })
        assert saved_history.status_code == 200, saved_history.text
        before_upgrade = saved_history.json()
        assert {issue["rule_code"] for issue in before_upgrade["validation"]["issues"]} >= {
            "C3_FIXED_EFFECT_MISMATCH",
            "C3_FIXED_LEVEL_RULE_MISSING",
        }

        current_context = copy.deepcopy(old_context)
        current_context.update({
            "life": {"new_record": "追加的人物生活资料"},
            "agent_profile": {"new_record": "追加的表达偏好"},
            "combat_context": {"new_record": "追加的战斗边界"},
        })
        conflict_field_path = "personality"
        if profile_conflict:
            previous_personality = current_context.get("personality")
            if isinstance(previous_personality, dict):
                current_personality = copy.deepcopy(previous_personality)
                field = next(iter(current_personality), "surface_traits")
                current_personality[field] = "已修改的人物设定"
                current_context["personality"] = current_personality
                conflict_field_path = f"personality.{field}"
            else:
                current_context["personality"] = "已修改的人物设定"
        current_kit = copy.deepcopy(original_character.kit)
        current_kit["source_fingerprint"] = "current-canon-fingerprint"
        current_kit["authoring_design"] = {
            "status": "CANON_FINALIZED",
            "design_id": "formal-design-from-another-draft",
            "source_authoring_draft_id": "formal-draft-not-in-this-run",
            "source_authoring_revision": 4,
            "content_digest": "formal-content-digest",
        }
        current_character = replace(
            original_character,
            source_fingerprint="current-canon-fingerprint",
            kit=current_kit,
            context=current_context,
        )
        monkeypatch.setattr(
            adapter,
            "get_character",
            lambda character_id: current_character
            if character_id == "test_striker"
            else original_get_character(character_id),
        )

        reopened = client.get(url).json()
        compatibility = reopened["source_compatibility"]
        assert reopened["draft_id"] == before_upgrade["draft_id"]
        assert reopened["revision"] == before_upgrade["revision"]
        assert compatibility["editor_available"] is True
        assert compatibility["status"] == (
            "PROFILE_CONFLICT" if profile_conflict else "PROFILE_EXTENDED"
        )
        assert compatibility["can_reassociate"] is not profile_conflict
        assert compatibility["formal_design_association"] == "ANOTHER_DRAFT"
        expected_changed_fields = {
            "agent_profile",
            "combat_context",
            "life",
        }
        if profile_conflict:
            expected_changed_fields.add(conflict_field_path)
        assert {item["field_path"] for item in compatibility["changed_fields"]} == expected_changed_fields

        preserved_skills = copy.deepcopy(reopened["draft"]["skills"])
        preserved_names = {
            item["id"]: item["name"]
            for item in reopened["draft"]["numeric"]["constellations"]
        }
        preserved_other_constellations = {
            item["id"]: copy.deepcopy(item)
            for item in reopened["draft"]["numeric"]["constellations"]
            if item["id"] != "C3"
        }
        preserved_values = copy.deepcopy(reopened["draft"]["numeric"]["values"])
        preserved_growth = copy.deepcopy(reopened["draft"]["skill_growth_curves"])
        preserved_rotations = copy.deepcopy(reopened["draft"]["numeric"]["rotations"])
        formal_before = copy.deepcopy(reopened["current_formal_combat_design"])
        expected_effect = format_constellation_3_fixed_effect(
            include_r=has_r, skills=reopened["draft"]["skills"],
        )
        expected_slots = (
            CONSTELLATION_3_SKILL_SLOTS_WITH_R
            if has_r
            else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
        )
        upgraded_response = client.post(
            f"{url}/upgrade-c3",
            json={"expected_revision": reopened["revision"]},
        )
        assert upgraded_response.status_code == 200, upgraded_response.text
        upgraded = upgraded_response.json()
        upgraded_c3 = next(
            item for item in upgraded["draft"]["numeric"]["constellations"]
            if item["id"] == "C3"
        )
        assert upgraded_c3["name"] == "满格拾音"
        assert upgraded_c3["effect"] == expected_effect
        assert upgraded_c3["progression_modifiers"] == {
            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
            "skill_slots": list(expected_slots),
        }
        assert upgraded["draft"]["skills"] == preserved_skills
        assert {
            item["id"]: item["name"]
            for item in upgraded["draft"]["numeric"]["constellations"]
        } == preserved_names
        assert {
            item["id"]: item
            for item in upgraded["draft"]["numeric"]["constellations"]
            if item["id"] != "C3"
        } == preserved_other_constellations
        assert upgraded["draft"]["numeric"]["values"] == preserved_values
        assert upgraded["draft"]["skill_growth_curves"] == preserved_growth
        assert upgraded["draft"]["numeric"]["rotations"] == preserved_rotations
        assert upgraded["current_formal_combat_design"] == formal_before
        assert upgraded["canon_finalized"] is False
        assert upgraded["source_compatibility"]["draft_source_matches_current"] is not profile_conflict
        assert upgraded["revision"] == reopened["revision"] + 1
        assert _provider_contract_names(provider) == [
            "combat_skillkit_concept_ir_v2",
            "combat_skillkit_mechanic_intent_ir_v1",
            "combat_authoring_numeric_proposal_ir_v2",
            "combat_authoring_numeric_proposal_ir_v2",
        ]
        assert client.get(url).json() == upgraded
        assert canonical_file.read_bytes() == canonical_before


def test_record_only_followup_is_a_runtime_gap_before_candidate_compilation():
    """A schema-valid followup must not disappear from the Draft's Runtime gate."""

    program = MechanicProgramProposalV1.model_validate({
        "rules": [{
            "rule_id": "support_followup",
            "event_type": "support_switch",
            "operations": [{
                "operation_id": "emit_followup",
                "operation": "emit_effect",
                "effect": {
                    "effect_id": "team_followup",
                    "effect_type": "followup",
                    "target": "team",
                },
            }],
        }],
    })
    draft = bind_authoring_mechanic_program(
        CombatAuthoringDraftV1(run_id="runtime-gap-audit"),
        program,
    )

    gaps = _authoring_runtime_gaps(draft)
    followup_gap = next(item for item in gaps if item.get("effect_type") == "followup")

    assert followup_gap["runtime_status"] == "RUNTIME_GAP"
    assert followup_gap["runtime_executable"] is False
    assert followup_gap["static_review_allowed"] is True
    assert followup_gap["missing_capability"] == "followup_action_execution"
    assert followup_gap["event_type"] == "support_switch"
    assert "mechanic_interpreter.py:_apply_effect" in " ".join(followup_gap["evidence"])

    legacy_digest_input = [{
        "field_path": followup_gap["field_path"],
        "rule_code": followup_gap["rule_code"],
        "message": followup_gap["message"],
    }]
    assert _authoring_runtime_gap_digest(gaps) == _content_sha256(legacy_digest_input)


def test_typed_team_followup_is_reported_even_without_a_generic_program():
    """A legal Support event binding proves admission, not follow-up execution."""

    mechanics = _mechanics_v2(severine=True)
    support = mechanics.skills["support"]
    draft = extract_authoring_draft({
        "skills": {"support": support.model_dump(mode="json")},
    }, "runtime-gap-audit")
    draft = _bind_authoring_stage_b_snapshot(draft, mechanics)

    followup_gap = next(
        item for item in _authoring_runtime_gaps(draft)
        if item.get("effect_type") == "followup"
    )

    assert followup_gap["skill_slot"] == "support"
    assert followup_gap["event_type"] == "legal_support_switch"
    assert followup_gap["affected_skill_paths"] == ["skills.support.main.actions[0]"]
    assert followup_gap["runtime_executable"] is False


def test_normalize_numeric_proposal_v2_payload_lifts_misplaced_design_basis_fields():
    from web.services.combat_designer import _normalize_numeric_proposal_v2_payload

    raw = {
        "schema_version": "combat_authoring_numeric_proposal_ir_v2",
        "values": [],
        "constellations": [],
        "rotations": [],
        "design_basis": {"summary": "s"},
        "calculation_limits": ["limit1"],
        "parameter_rationales": [{"authoring_id": "a"}],
    }
    normalized = _normalize_numeric_proposal_v2_payload(raw)
    assert "calculation_limits" not in normalized
    assert "parameter_rationales" not in normalized
    assert normalized["design_basis"]["calculation_limits"] == ["limit1"]
    assert normalized["design_basis"]["parameter_rationales"] == [{"authoring_id": "a"}]
    # Does not overwrite existing design_basis fields.
    preserved = _normalize_numeric_proposal_v2_payload({
        "design_basis": {"summary": "s", "calculation_limits": ["keep"]},
        "calculation_limits": ["drop_ignored"],
    })
    assert preserved["design_basis"]["calculation_limits"] == ["keep"]
    assert "calculation_limits" in preserved


def test_applied_numbers_proposal_stops_resurrecting_older_stale_failed_numbers_proposal():
    from web.services.combat_designer import _pending_authoring_numeric_proposal

    draft = CombatAuthoringDraftV1(run_id="run-zombie").model_dump(mode="json")
    audits = [
        {
            "stage": "authoring_numeric",
            "attempt_id": "older-succeeded-stale",
            "proposal_scope": "numbers",
            "expected_revision": 20,
            "outcome": "SUCCEEDED",
            "attempt_state": "COMPLETED",
            "proposal_payload": {"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "constellations": [], "rotations": []},
        },
        {
            "stage": "authoring_numeric",
            "attempt_id": "older-failed",
            "proposal_scope": "numbers",
            "expected_revision": 21,
            "outcome": "FAILED",
            "proposal_payload": {"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "constellations": [], "rotations": []},
        },
        {
            "stage": "authoring_numeric",
            "attempt_id": "newer-applied",
            "proposal_scope": "numbers",
            "expected_revision": 21,
            "outcome": "SUCCEEDED",
            "attempt_state": "COMPLETED",
            "proposal_applied": True,
            "proposal_resolved": True,
            "proposal_payload": {"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "constellations": [], "rotations": []},
        },
    ]
    assert _pending_authoring_numeric_proposal(
        audits,
        {"draft_id": "d1", "revision": 22, "draft": draft},
        "numbers",
    ) is None


def test_authoring_numeric_to_v2_roundtrips_1_decimal_expanded_curve_and_rejects_nonlinear():
    from decimal import Decimal
    from character_intelligence.combat_skillkit_creative_ir import (
        CombatAuthoringNumericIRV1,
        CreativeIRValidationError,
        authoring_numeric_ir_to_skillkit_numeric_ir_v2,
        build_numeric_targets,
        concept_ir_from_payload,
        expand_authoring_numeric_curve,
    )
    from combat_typed_fixtures import bound_draft, typed_damage, typed_skill
    from web.services.combat_designer import _authoring_mechanics_from_draft

    draft = bound_draft(
        resources=[],
        skills={
            slot: typed_skill(slot, [typed_damage(f"{slot} 伤害")])
            for slot in ("basic_attack", "passive", "e", "q", "support")
        },
        run_id="run-curve-roundtrip",
    )
    draft.r_status = "NO_SKILL"
    concept = concept_ir_from_payload(dict(draft.core_concept or {}))
    mechanics = _authoring_mechanics_from_draft(draft)
    targets = build_numeric_targets(concept, mechanics)
    values = []
    for target in targets:
        item = {
            "authoring_id": target.key,
            "target_id": target.key,
            "label": target.purpose[:80],
            "value": Decimal("55"),
            "unit": target.unit,
        }
        if target.growth_scaled:
            item["level_12"] = Decimal("73")
            item["level_15"] = Decimal("79")
        values.append(item)
    constellations = [
        {"id": f"C{i}", "name": f"命座{i}", "effect": f"效果{i}"}
        for i in range(1, 7)
    ]
    expanded = expand_authoring_numeric_curve(
        CombatAuthoringNumericIRV1.model_validate({"values": values, "constellations": constellations, "rotations": []}),
        standard_curve=None,
    )
    numeric_v2 = authoring_numeric_ir_to_skillkit_numeric_ir_v2(
        expanded, concept, mechanics, standard_growth_curve=None,
    )
    assert len(numeric_v2.growth_curve_overrides) == 1
    assert [pt.level for pt in numeric_v2.growth_curve_overrides[0].anchors] == [6, 12, 15]
    # Tampering with a mid-level value breaks representability and must fail closed.
    tampered_values = list(expanded.values)
    first_scaled_idx = next(i for i, v in enumerate(tampered_values) if v.level_values)
    bad_levels = list(tampered_values[first_scaled_idx].level_values)
    bad_levels[3] = Decimal("99.9")
    tampered_values[first_scaled_idx] = tampered_values[first_scaled_idx].model_copy(update={"level_values": bad_levels})
    tampered = expanded.model_copy(update={"values": tampered_values})
    with pytest.raises(CreativeIRValidationError) as exc:
        authoring_numeric_ir_to_skillkit_numeric_ir_v2(tampered, concept, mechanics, standard_growth_curve=None)
    assert exc.value.reason_code == "AUTHORING_NUMERIC_GROWTH_CURVE_UNREPRESENTABLE"
