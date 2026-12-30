"""Exercise bounded AI proposals and partial Typed source acceptance."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    FakeProvider,
    _concept_v2,
    _service,
)

from agents.models import ModelUsage
from agents.provider_protocol import ProviderCompletion
from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    SkillMechanicIRV2,
    StateMechanicIRV2,
    bind_authoring_skill_mechanic,
    extract_authoring_draft,
)
from persistence.sqlite_store import PersistenceUnitOfWork
from web.app import create_app
from web.errors import WebApplicationError


def _stage_b_recovery_response(state_id: str = "recovered_state_1", r_status: str = "NO_SKILL") -> dict:

    def action(kind: str, trigger: str, *, timing: str = "direct_hit", target: str = "enemy", **fields):
        return {
            "kind": kind,
            "timing_intent": timing,
            "trigger_text": trigger,
            "target": target,
            "detail": trigger,
            **fields,
        }

    def skill(slot: str, actions: list[dict], *, cost: str | None = None, numeric_fields: list[str] | None = None, no_skill: bool = False):
        if no_skill:
            return {"status": "NO_SKILL"}
        return {
            "status": "DEFINED",
            "name": f"{slot}历史技能",
            "description": f"{slot} 的历史机制说明。",
            "input_type": "direct_action",
            "trigger": "技能触发时。",
            "role_in_loop": "build" if slot in {"basic_attack", "e"} else "payoff",
            "activation_cost_mode": cost,
            "actions": actions,
            "modes": [],
            "reactive_damage": [],
            "numeric_fields": numeric_fields or [],
        }

    resource = {"namespace": "resource", "id": "frost_momentum"}
    state = {"namespace": "state", "id": state_id}
    return {
        "schema_version": "combat_skillkit_mechanic_intent_ir_v1",
        "skills": {
            "basic_attack": skill("basic_attack", [action("damage", "普通攻击命中", unit="percent_atk")]),
            "passive": skill("passive", [action("damage", "被动触发命中", unit="percent_atk")]),
            "e": skill("e", [
                action("resource_gain", "E 命中后获得霜势", target="self", resource=resource),
                action("state_apply", "E 命中后施加霜印", target="enemy", state=state, state_operation="create_after_direct_hit"),
            ], cost="COOLDOWN", numeric_fields=["cooldown_seconds"]),
            "q": skill("q", [
                action("resource_spend", "Q 命中时消耗霜势", target="self", resource=resource),
                action("state_consume", "Q 命中时消费霜印", target="enemy", state=state, state_operation="consume_on_direct_hit"),
            ], cost="COOLDOWN", numeric_fields=["cooldown_seconds"]),
            "support": skill("support", [action(
                "team_followup",
                "跨行动延迟协同",
                timing=None,
                target="team",
                runtime_gap="当前 Runtime 尚不能表达跨行动延迟结算。",
            )]),
            "r": skill("r", [action("damage", "R 命中", unit="percent_atk")], no_skill=r_status == "NO_SKILL"),
        },
        "states": [{
            "state": state,
            "name": "霜印",
            "purpose": "由 E 命中创建并由 Q 消费。",
            "lifecycle": "persistent",
        }],
        "mechanism_notes": [],
        "mechanic_program": None,
    }


class RecoveryFakeProvider:
    def __init__(
        self,
        *,
        fail: bool = False,
        invalid: bool = False,
        invalid_basic_reference: bool = False,
        reactive_basic: bool = False,
        malformed_passive: bool = False,
    ) -> None:
        self.calls = 0
        self.fail = fail
        self.invalid = invalid
        self.invalid_basic_reference = invalid_basic_reference
        self.reactive_basic = reactive_basic
        self.malformed_passive = malformed_passive
        self.last_authoring_payload: dict | None = None
        self.last_system_contract = ""
        self.mutate_response = None
        self.during_call = None

    def complete(self, **_request):
        self.calls += 1
        if self.fail:
            raise RuntimeError("fake provider failure")
        authoring_payload = None
        messages = _request.get("messages")
        if isinstance(messages, list) and messages:
            self.last_system_contract = messages[0]["content"]
        if isinstance(messages, list) and messages and isinstance(messages[-1], dict):
            try:
                authoring_payload = json.loads(messages[-1].get("content", ""))
            except (TypeError, json.JSONDecodeError):
                authoring_payload = None
        self.last_authoring_payload = authoring_payload if isinstance(authoring_payload, dict) else None
        reserved_state_ids = (
            authoring_payload.get("reserved_state_ids_by_source_index", {})
            if isinstance(authoring_payload, dict)
            else {}
        )
        concept = authoring_payload.get("stage_a_core_concept", {}) if isinstance(authoring_payload, dict) else {}
        resources = concept.get("resources", []) if isinstance(concept, dict) else []
        resource_id = next((
            item.get("resource_id")
            for item in resources
            if isinstance(item, dict) and isinstance(item.get("resource_id"), str)
        ), "frost_momentum")
        existing_typed_states = (
            authoring_payload.get("typed_states_for_reference_only", [])
            if isinstance(authoring_payload, dict)
            else []
        )
        existing_state_id = next((
            item.get("state_id")
            for item in existing_typed_states
            if isinstance(item, dict) and isinstance(item.get("state_id"), str)
        ), None)
        state_id = next(iter(reserved_state_ids.values()), existing_state_id or "recovered_state_1")
        recovery_scope = (
            authoring_payload.get("recovery_scope", {})
            if isinstance(authoring_payload, dict)
            else {}
        )
        output = (
            {"schema_version": "invalid", "skills": {}}
            if self.invalid
            else _stage_b_recovery_response(state_id, recovery_scope.get("r_status", "NO_SKILL"))
        )
        if isinstance(output, dict) and self.invalid_basic_reference:
            output["skills"]["basic_attack"]["actions"].append({
                "kind": "resource_gain",
                "timing_intent": "direct_hit",
                "trigger_text": "普通攻击错误引用测试资源",
                "target": "self",
                "detail": "仅验证单项失败隔离。",
                "resource": {"namespace": "resource", "id": "missing_resource"},
            })
        if isinstance(output, dict) and self.reactive_basic:
            output["skills"]["basic_attack"]["reactive_damage"] = [{
                "state": {"namespace": "state", "id": state_id},
                "source_skill_slots": ["e"],
                "target": "enemy",
                "unit": "percent_atk",
                "trigger_text": "状态存在时由 E 后续命中触发。",
            }]
        if isinstance(output, dict) and self.malformed_passive:
            output["skills"]["passive"] = {
                "status": "DEFINED",
                "name": "不完整被动",
                "description": "缺少现有 Schema 必需字段。",
            }
        if isinstance(output, dict) and not reserved_state_ids:
            output["states"] = []
        if isinstance(output, dict):
            for skill in output.get("skills", {}).values():
                for action in skill.get("actions", []):
                    resource = action.get("resource")
                    if isinstance(resource, dict) and resource.get("id") != "missing_resource":
                        resource["id"] = resource_id
        if self.mutate_response is not None:
            self.mutate_response(output)
        if self.during_call is not None:
            callback = self.during_call
            self.during_call = None
            callback()
        return ProviderCompletion(
            text=json.dumps(output, ensure_ascii=False),
            finish_reason="stop",
            usage=ModelUsage(input_tokens=200, output_tokens=300, total_tokens=500),
            request_id="fake-recovery",
            http_status=200,
        )


def _seed_sanitized_history(tmp_path, provider: RecoveryFakeProvider | FakeProvider):
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    concept = _concept_v2().model_dump(mode="json")
    draft = CombatAuthoringDraftV1.model_validate({
        "run_id": "mechanic_recovery_run",
        "character_name": "合成历史角色",
        "creative_brief": "Fake Provider only; sanitized historical source fixture.",
        "combat_identity": {"element": "frost", "combat_profession": "assault", "team_role": "main_dps"},
        "core_concept": concept,
        "skills": {
            slot: {
                "name": f"历史{slot}",
                "description": f"{slot} 已保存的人工设计。",
                "trigger": "技能触发时。",
                "actions": [f"{slot} 历史机制来源待确认。"],
            }
            for slot in ("basic_attack", "passive", "e", "q", "support")
        },
        "states": ["霜印历史状态来源待确认 · timed", "第二条未修改的旧状态说明"],
        "r_status": "NO_SKILL",
    })
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.create(
            draft.run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
        # These fixtures represent an already-saved historical draft, not a
        # newly queued generation. Auxiliary AI recovery must never attach to
        # a Run whose staged pipeline is still pending.
        unit.combat_skillkit_generation_runs.update(
            draft.run_id,
            expected_revision=run.revision,
            status="SUCCEEDED",
            current_stage="human_review",
        )
        unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )
    return service, draft


def _seed_recovered_history_fixture(tmp_path, provider: RecoveryFakeProvider):
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    fixture_path = Path(__file__).parent / "fixtures" / "combat" / "mechanic_recovery_historical_draft.json"
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    payload["run_id"] = "mechanic_recovery_confirmed_history_run"
    payload["character_name"] = "合成历史机制角色"
    payload["creative_brief"] = "Fake Provider only; sanitized confirmed-history fixture."
    draft = CombatAuthoringDraftV1.model_validate(payload)
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.create(
            draft.run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
        unit.combat_skillkit_generation_runs.update(
            draft.run_id,
            expected_revision=run.revision,
            status="SUCCEEDED",
            current_stage="human_review",
        )
        unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            draft.schema_version,
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )
    return service, draft


@pytest.mark.parametrize("constellation_only", [False, True], ids=["recovery", "constellations"])
def test_confirmed_design_first_draft_continues_with_current_revision(tmp_path, constellation_only):
    """An accepted prose Run may target a Draft whose original Run ID is different."""
    from uuid import uuid4

    from web.services import combat_designer as module

    if constellation_only:
        provider = FakeProvider([(json.dumps({
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [],
            "constellations": [
                {"id": f"C{index}", "name": f"命座{index}", "effect": "" if index == 3 else "强化现有技能。"}
                for index in range(1, 7)
            ],
            "rotations": [],
        }, ensure_ascii=False), "stop")])
    else:
        provider = RecoveryFakeProvider()
    service, draft = _seed_sanitized_history(tmp_path, provider)
    source_id = uuid4().hex
    with PersistenceUnitOfWork(service.database_path) as unit:
        old = unit.combat_skillkit_generation_runs.get(draft.run_id)
        record = next(item for item in unit.combat_skillkit_drafts.list() if item.payload["run_id"] == draft.run_id)
        run = unit.combat_skillkit_generation_runs.create(
            source_id, character_id=old.character_id, source_fingerprint=old.source_fingerprint,
            brief=old.brief, character_context=old.character_context, provider=old.provider,
            model=old.model, scope=["all", module._PRODUCT_WORKBENCH_SCOPE, module._V6_DESIGN_FIRST_SCOPE],
            base_kit=old.base_kit, pipeline_version=6,
        )
        run = unit.combat_skillkit_generation_runs.update(
            source_id, expected_revision=run.revision, status="SUCCEEDED", current_stage="human_review",
        )
    assert service.get_authoring_draft(source_id) is None
    with PersistenceUnitOfWork(service.database_path) as unit:
        payload = dict(record.payload)
        payload["design_first_plan"] = {
            "schema_version": "combat_design_first_saved_plan_v1", "source_run_id": source_id,
            "source_fingerprint": old.source_fingerprint, "original_markdown": "# Plan",
            "reviewed_markdown": "# Plan", "saved_at": old.created_at,
            "engineering_status": "NOT_ENGINEERED",
        }
        record = unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=payload, source_fingerprint=old.source_fingerprint,
        )
        # A copy of the same contents cannot claim the accepted Run.
        duplicate = unit.combat_skillkit_drafts.create(
            CHARACTER_ID, draft.schema_version, old.source_fingerprint, payload,
        )
        run = unit.combat_skillkit_generation_runs.update(
            source_id, expected_revision=run.revision,
            audits=[{"stage": "design_first_review", "outcome": "CONFIRMED", "draft_id": record.draft_id}],
        )
        assert module._v6_skill_revision_record(unit, run, duplicate.draft_id) is None
    saved = service.get_authoring_draft(source_id)
    assert saved["draft_id"] == record.draft_id
    assert saved["revision"] == record.revision
    with pytest.raises(WebApplicationError) as error:
        service.propose_authoring_numeric(source_id, {
            "expected_revision": record.revision, "proposal_scope": "all",
        })
    assert error.value.code == "COMBAT_AUTHORING_MECHANICS_REQUIRED"
    if constellation_only:
        assert not provider.requests
        assert saved["mechanic_recovery_sources"]
        result = service.propose_authoring_numeric(source_id, {
            "expected_revision": saved["revision"], "proposal_scope": "constellations",
        })
        assert result["provider_call_count"] == len(provider.requests) == 1
        assert result["status"] == "REVIEW_REQUIRED"
        assert len(result["numeric"]["constellations"]) == 6
        assert result["numeric"]["constellations"][2]["progression_modifiers"]["skill_level_bonus"] == 3
        assert service.get_authoring_draft(source_id)["draft"] == saved["draft"]
        assert service.get_authoring_draft(source_id)["revision"] == saved["revision"]
        return

    assert provider.calls == 0
    result = service.propose_authoring_mechanic_recovery(source_id, {
        "authorized_provider_call": True, "expected_revision": saved["revision"],
        "expected_source_count": len(saved["mechanic_recovery_sources"]), "request_id": "1" * 32,
    })
    assert result["provider_call_count"] == provider.calls == 1
    proposed = CombatAuthoringDraftV1.model_validate(saved["draft"])
    suggestion = next(item for item in result["skill_suggestions"] if item["slot"] == "e")
    projected = extract_authoring_draft({"skills": {"e": suggestion["typed_mechanic"]}}, proposed.run_id).skills["e"]
    proposed.skills["e"] = bind_authoring_skill_mechanic(projected, SkillMechanicIRV2.model_validate(suggestion["typed_mechanic"]))
    state = result["state_suggestions"][0]
    proposed.typed_states = [TypeAdapter(StateMechanicIRV2).validate_python(state["typed_state"])]
    proposed.states = [state["readable_projection"], saved["draft"]["states"][1]]
    updated = service.update_authoring_draft(source_id, {
        "expected_revision": saved["revision"], "draft": proposed.model_dump(mode="json"),
        "structured_mechanic_slots": ["e"], "confirm_structured_mechanic_slots": ["e"],
        "confirm_structured_states": True,
        "structured_state_sources": [{
            "source_index": 0, "kind": "state", "state_id": state["typed_state"]["state_id"],
        }],
    })
    assert updated["draft_id"] == record.draft_id
    assert updated["revision"] == saved["revision"] + 1
    assert updated["draft"]["run_id"] == draft.run_id
    assert updated["typed_mechanic_sync"]["skills"]["e"] == "CURRENT"
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(duplicate.draft_id).revision == duplicate.revision


def test_mechanic_recovery_requires_consent_and_does_not_call_provider(tmp_path):
    provider = RecoveryFakeProvider()
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    saved = service.get_authoring_draft("mechanic_recovery_run")

    with pytest.raises(WebApplicationError) as error:
        service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
            "expected_revision": saved["revision"],
            "expected_source_count": len(saved["mechanic_recovery_sources"]),
            "request_id": "a" * 32,
        })

    assert error.value.code == "COMBAT_MECHANIC_RECOVERY_REQUIRES_CONSENT"
    assert provider.calls == 0
    reread = service.get_authoring_draft("mechanic_recovery_run")
    assert reread["revision"] == saved["revision"]
    assert reread["draft"]["typed_states"] is None
    assert all(skill["typed_mechanic"] is None for skill in reread["draft"]["skills"].values())


def test_mechanic_recovery_returns_reviewable_typed_suggestions_once(tmp_path):
    provider = RecoveryFakeProvider()
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    saved = service.get_authoring_draft("mechanic_recovery_run")

    result = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": saved["revision"],
        "expected_source_count": len(saved["mechanic_recovery_sources"]),
        "request_id": "b" * 32,
    })

    assert provider.calls == 1
    assert result["provider_call_count"] == 1
    assert result["max_provider_calls"] == 1
    assert result["coverage"]["unmatched_state_source_ids"] == ["states.1"]
    assert {item["source_id"] for item in result["skill_suggestions"]} == {
        "skills.basic_attack", "skills.passive", "skills.e", "skills.q", "skills.support",
    }
    e_suggestion = next(item for item in result["skill_suggestions"] if item["slot"] == "e")
    assert e_suggestion["runtime_check"]["status"] == "TYPED_EVENT_CONTRACT_SUPPORTED_NOT_VERIFIED"
    assert e_suggestion["required_state_ids"] == ["recovered_state_1"]
    assert result["state_suggestions"][0]["source_id"] == "states.0"
    support_suggestion = next(item for item in result["skill_suggestions"] if item["slot"] == "support")
    assert support_suggestion["runtime_check"]["status"] == "RUNTIME_GAP"
    assert "VERIFIED" not in support_suggestion["runtime_check"]["status"]

    reused = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": saved["revision"],
        "expected_source_count": len(saved["mechanic_recovery_sources"]),
        "request_id": "b" * 32,
    })
    assert provider.calls == 1
    assert reused["provider_call_count"] == 0
    assert reused["reused_existing_proposal"] is True
    unchanged = service.get_authoring_draft("mechanic_recovery_run")
    assert unchanged["revision"] == saved["revision"]
    assert all(skill["typed_mechanic"] is None for skill in unchanged["draft"]["skills"].values())


def test_mechanic_recovery_includes_available_history_and_numeric_targets_as_context(tmp_path):
    provider = RecoveryFakeProvider()
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    historical_response = {
        "schema_version": "combat_skillkit_mechanic_intent_ir_v1",
        "skills": {
            "basic_attack": {
                "name": "历史 Stage B 普攻",
                "description": "历史响应中的普攻来源证据。",
            },
        },
        "states": [],
    }
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.get("mechanic_recovery_run")
        unit.combat_skillkit_generation_runs.update(
            run.run_id,
            expected_revision=run.revision,
            skill_proposal=historical_response,
        )

    saved = service.get_authoring_draft("mechanic_recovery_run")
    result = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": saved["revision"],
        "expected_source_count": len(saved["mechanic_recovery_sources"]),
        "request_id": "9" * 32,
    })

    assert result["provider_call_count"] == 1
    context = provider.last_authoring_payload
    assert context is not None
    historical = context["historical_stage_b_response"]
    assert historical["status"] == "AVAILABLE"
    assert historical["skills"]["basic_attack"]["description"] == "历史响应中的普攻来源证据。"
    numeric_targets = context["current_numeric_target_catalog"]["targets"]
    assert any(target["kind"] == "resource_cap" for target in numeric_targets)
    assert context["current_numeric_target_catalog"]["gaps"]

    unchanged = service.get_authoring_draft("mechanic_recovery_run")
    assert unchanged["revision"] == saved["revision"]
    assert unchanged["draft"]["skills"]["basic_attack"]["typed_mechanic"] is None


def test_only_accepted_skill_and_state_are_saved_and_unresolved_text_survives(tmp_path):
    provider = RecoveryFakeProvider()
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft("mechanic_recovery_run")
    suggestions = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": len(before["mechanic_recovery_sources"]),
        "request_id": "c" * 32,
    })
    e_suggestion = next(item for item in suggestions["skill_suggestions"] if item["slot"] == "e")
    state_suggestion = suggestions["state_suggestions"][0]

    proposed = CombatAuthoringDraftV1.model_validate(before["draft"])
    projected_e = extract_authoring_draft({
        "schema_version": "combat_skillkit_skill_ir_v2",
        "skills": {"e": e_suggestion["typed_mechanic"]},
    }, proposed.run_id).skills["e"]
    typed_e = SkillMechanicIRV2.model_validate(e_suggestion["typed_mechanic"])
    proposed.skills["e"] = bind_authoring_skill_mechanic(projected_e, typed_e)
    proposed.typed_states = [TypeAdapter(StateMechanicIRV2).validate_python(state_suggestion["typed_state"])]
    proposed.states = [state_suggestion["readable_projection"], before["draft"]["states"][1]]

    try:
        saved = service.update_authoring_draft("mechanic_recovery_run", {
            "expected_revision": before["revision"],
            "draft": proposed.model_dump(mode="json"),
            "structured_mechanic_slots": ["e"],
            "confirm_structured_mechanic_slots": ["e"],
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": 0,
                "kind": "state",
                "state_id": state_suggestion["typed_state"]["state_id"],
            }],
        })
    except WebApplicationError as error:
        pytest.fail(f"accepted recovery item was rejected: {error.message}")

    assert saved["revision"] == before["revision"] + 1
    assert saved["typed_mechanic_sync"]["skills"]["e"] == "CURRENT"
    assert saved["draft"]["skills"]["e"]["typed_mechanic"]["actions"][0]["kind"] == "resource_gain"
    assert saved["draft"]["typed_states"][0]["state_id"] == state_suggestion["typed_state"]["state_id"]
    assert saved["draft"]["states"][1] == "第二条未修改的旧状态说明"
    assert saved["typed_mechanic_sync"]["states"] == "NEEDS_REVIEW"
    assert saved["mechanic_recovery_sources"] == [
        {"source_id": "skills.basic_attack", "source_type": "skill", "slot": "basic_attack"},
        {"source_id": "skills.passive", "source_type": "skill", "slot": "passive"},
        {"source_id": "skills.q", "source_type": "skill", "slot": "q"},
        {"source_id": "skills.support", "source_type": "skill", "slot": "support"},
        {"source_id": "states.1", "source_type": "state_or_resource", "source_index": 1},
    ]


def test_existing_live_provider_route_resolves_without_calling_external_provider(tmp_path):
    provider = RecoveryFakeProvider()
    service, _draft = _seed_sanitized_history(tmp_path, provider)

    configuration = service._provider_configuration()
    model = service._build_model(configuration)

    assert configuration.route.provider_id == "deepseek"
    assert configuration.route.model_id == "deepseek-flash"
    assert model is not None
    assert provider.calls == 0


def test_recovery_preserves_confirmed_historical_skill_mechanics(tmp_path):
    provider = RecoveryFakeProvider()
    service, draft = _seed_recovered_history_fixture(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)
    before_e = before["draft"]["skills"]["e"]["typed_mechanic"]
    before_q = before["draft"]["skills"]["q"]["typed_mechanic"]

    try:
        result = service.propose_authoring_mechanic_recovery(draft.run_id, {
            "authorized_provider_call": True,
            "expected_revision": before["revision"],
            "expected_source_count": len(before["mechanic_recovery_sources"]),
            "request_id": "d" * 32,
        })
    except WebApplicationError as error:
        pytest.fail(f"confirmed historic mechanics were not preserved: {error.message} {error.details}")

    assert provider.calls == 1
    assert {item["slot"] for item in result["skill_suggestions"]} == {
        "basic_attack", "passive", "r", "support",
    }
    assert {item["source_id"] for item in result["state_suggestions"]} == {"states.2"}
    assert provider.last_authoring_payload is not None
    assert provider.last_authoring_payload["character"]["character_id"] == CHARACTER_ID
    assert provider.last_authoring_payload["saved_mechanism_notes"] == before["draft"]["mechanism_notes"]
    assert provider.last_authoring_payload["confirmed_typed_mechanics"]["e"] == before_e
    assert provider.last_authoring_payload["saved_numeric_and_constellation_design"] == before["draft"]["numeric"]
    reread = service.get_authoring_draft(draft.run_id)
    assert reread["draft"]["skills"]["e"]["typed_mechanic"] == before_e
    assert reread["draft"]["skills"]["q"]["typed_mechanic"] == before_q
    assert reread["revision"] == before["revision"]


def test_scoped_recovery_regenerates_one_typed_field_without_replacing_user_design(tmp_path):
    """A field-level proposal must retain all unrequested Typed and readable fields."""
    provider = RecoveryFakeProvider()
    service, draft = _seed_recovered_history_fixture(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)
    before_skill = before["draft"]["skills"]["e"]

    result = service.propose_authoring_mechanic_recovery(draft.run_id, {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": 1,
        "source_ids": ["skills.e"],
        "fields_by_source": {"skills.e": ["description"]},
        "request_id": "f" * 32,
    })
    assert provider.calls == 1
    assert result["coverage"]["requested_source_ids"] == ["skills.e"]
    assert result["coverage"]["suggested_source_ids"] == ["skills.e"], result
    assert result["skill_suggestions"], result["source_errors"]
    suggestion = result["skill_suggestions"][0]
    assert suggestion["fields_requiring_confirmation"] == ["description"]
    assert suggestion["typed_mechanic"]["description"] == "e 的历史机制说明。"
    assert suggestion["typed_mechanic"]["actions"] == before_skill["typed_mechanic"]["actions"]
    assert suggestion["projected_skill"]["description"] == before_skill["description"]
    assert suggestion["field_origins"]["description"] == "MODEL_INFERENCE_REQUIRES_CONFIRMATION"
    assert suggestion["field_origins"]["actions"] == "PRESERVED_FROM_EXISTING_TYPED_MECHANIC"
    assert provider.last_authoring_payload is not None
    assert provider.last_authoring_payload["recovery_scope"]["fields_by_source"] == {
        "skills.e": ["description"],
    }

    after = service.get_authoring_draft(draft.run_id)
    assert after["revision"] == before["revision"]
    assert after["draft"]["skills"]["e"] == before_skill


def test_full_structured_completion_keeps_the_saved_skill_identity_and_prose(tmp_path):
    """A user-requested full Typed refresh keeps the original readable identity and description."""
    provider = RecoveryFakeProvider()
    service, draft = _seed_recovered_history_fixture(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)
    before_skill = before["draft"]["skills"]["e"]

    result = service.propose_authoring_mechanic_recovery(draft.run_id, {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": 1,
        "source_ids": ["skills.e"],
        "fields_by_source": {"skills.e": ["all"]},
        "request_id": "4" * 32,
    })

    assert result["skill_suggestions"], result["source_errors"]
    suggestion = result["skill_suggestions"][0]
    assert suggestion["fields_requiring_confirmation"] == [
        "input_type", "role_in_loop", "activation_cost_mode", "description", "trigger", "actions", "numeric_fields",
    ]
    assert suggestion["projected_skill"]["name"] == before_skill["name"]
    assert suggestion["projected_skill"]["description"] == before_skill["description"]
    assert suggestion["typed_mechanic"]["name"] == before_skill["typed_mechanic"]["name"]
    assert suggestion["typed_mechanic"]["description"] == "e 的历史机制说明。"
    assert result["provider_call_count"] == 1
    assert service.get_authoring_draft(draft.run_id)["revision"] == before["revision"]


def test_one_invalid_source_does_not_discard_other_batch_suggestions(tmp_path):
    """A bad resource reference stays local to one skill in a batch response."""
    provider = RecoveryFakeProvider(invalid_basic_reference=True)
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft("mechanic_recovery_run")

    result = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": len(before["mechanic_recovery_sources"]),
        "request_id": "1" * 32,
    })

    assert provider.calls == 1
    assert {item["slot"] for item in result["skill_suggestions"]} == {
        "passive", "e", "q", "support",
    }
    basic_error = next(item for item in result["source_errors"] if item["source_id"] == "skills.basic_attack")
    assert basic_error["field_errors"]
    assert "missing_resource" not in json.dumps(result["skill_suggestions"], ensure_ascii=False)
    assert service.get_authoring_draft("mechanic_recovery_run")["revision"] == before["revision"]


def test_schema_gap_is_reported_without_dropping_other_typed_suggestions(tmp_path):
    """Unpersistable reactive mechanics remain an explicit gap, not a false Typed save."""
    provider = RecoveryFakeProvider(reactive_basic=True)
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft("mechanic_recovery_run")

    result = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": len(before["mechanic_recovery_sources"]),
        "request_id": "2" * 32,
    })

    basic_error = next(item for item in result["source_errors"] if item["source_id"] == "skills.basic_attack")
    assert basic_error["field_errors"][0]["rule_code"] == "SCHEMA_GAP"
    assert "cannot save" not in basic_error["field_errors"][0]["message"].lower()
    assert "无法保存" in basic_error["field_errors"][0]["message"]
    assert {item["slot"] for item in result["skill_suggestions"]} == {
        "passive", "e", "q", "support",
    }
    after = service.get_authoring_draft("mechanic_recovery_run")
    assert after["revision"] == before["revision"]
    assert after["draft"]["skills"]["basic_attack"]["typed_mechanic"] is None


def test_recovery_prompt_and_strict_source_errors_match_typed_contract(tmp_path):
    from typing import get_args

    from character_intelligence.combat_skillkit_creative_ir import SkillTimingIntentIRV1

    provider = RecoveryFakeProvider()
    service, draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)

    def invalid_fields(output):
        skills = output["skills"]
        skills["basic_attack"]["actions"] *= 5
        skills["e"]["actions"][0]["kind_note"] = "未定义字段"
        skills["q"]["actions"][0]["runtime_gap"] = "已映射的动作不能有此字段"
        skills["passive"]["actions"] = [{
            **skills["q"]["actions"][0], "runtime_gap": None,
            "spend_policy": "ALL_AVAILABLE",
        }]
        output["states"][0].update(lifecycle="event_bound", expires_on_intent="invented_event")

    provider.mutate_response = invalid_fields
    result = service.propose_authoring_mechanic_recovery(draft.run_id, {
        "authorized_provider_call": True, "expected_revision": before["revision"],
        "expected_source_count": len(before["mechanic_recovery_sources"]), "request_id": "6" * 32,
    })
    contract = provider.last_system_contract
    for phrase in ("actions 最多 4 项", "extra=forbid", "kind_note", "禁止同时声明 runtime_gap",
                   "ALL_AVAILABLE", "spend receipt", "event_bound.expires_on_intent"):
        assert phrase in contract
    assert " | ".join(get_args(SkillTimingIntentIRV1)) in contract
    errors = {item["source_id"]: item["field_errors"] for item in result["source_errors"]}
    assert any("at most 4" in item["message"] for item in errors["skills.basic_attack"])
    assert any("kind_note" in item["field_path"] and "Extra inputs" in item["message"] for item in errors["skills.e"])
    assert any("mapping gap" in item["message"] for item in errors["skills.q"])
    assert any("same-execution spend receipt" in item["message"] for item in errors["skills.passive"])
    assert any("expires_on_intent" in item["field_path"] for item in errors["states.0"])
    assert [item["slot"] for item in result["skill_suggestions"]] == ["support"]
    assert provider.calls == 1
    assert service.get_authoring_draft(draft.run_id)["draft"] == before["draft"]


def test_recovery_history_retains_valid_sources_across_scoped_retry_and_save(tmp_path):
    provider = RecoveryFakeProvider(invalid_basic_reference=True, malformed_passive=True)
    service, draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)
    first = service.propose_authoring_mechanic_recovery(draft.run_id, {
        "authorized_provider_call": True, "expected_revision": before["revision"],
        "expected_source_count": len(before["mechanic_recovery_sources"]), "request_id": "7" * 32,
    })
    assert {item["slot"] for item in first["skill_suggestions"]} == {"e", "q", "support"}
    provider.invalid_basic_reference = False
    second = service.propose_authoring_mechanic_recovery(draft.run_id, {
        "authorized_provider_call": True, "expected_revision": before["revision"],
        "expected_source_count": 2, "source_ids": ["skills.basic_attack", "skills.passive"],
        "request_id": "8" * 32,
    })
    assert [item["slot"] for item in second["skill_suggestions"]] == ["basic_attack"]
    combined = service.get_ai_generation_run(draft.run_id)["authoring_mechanic_recovery_proposal"]
    assert {item["slot"] for item in combined["skill_suggestions"]} == {"basic_attack", "e", "q", "support"}
    assert combined["state_suggestions"] == first["state_suggestions"]
    assert combined["history_review"] and combined["provider_call_count"] == 0
    assert {item["source_id"] for item in combined["source_errors"]} == {"skills.passive"}
    assert combined["coverage"]["unmatched_state_source_ids"] == ["states.1"]
    provider.invalid = True
    with pytest.raises(WebApplicationError) as failed:
        service.propose_authoring_mechanic_recovery(draft.run_id, {
            "authorized_provider_call": True, "expected_revision": before["revision"],
            "expected_source_count": 1, "source_ids": ["skills.passive"], "request_id": "c" * 32,
        })
    assert failed.value.code == "COMBAT_MECHANIC_RECOVERY_FAILED"
    assert service.get_ai_generation_run(draft.run_id)["authoring_mechanic_recovery_proposal"] == combined
    with PersistenceUnitOfWork(service.database_path) as unit:
        saved_run = unit.combat_skillkit_generation_runs.get(draft.run_id)
        original = next(item["recovery_proposal"] for item in saved_run.audits if item.get("attempt_id") == first["attempt_id"])
        assert original == first

    changed = CombatAuthoringDraftV1.model_validate(before["draft"])
    changed.skills["basic_attack"] = type(changed.skills["basic_attack"]).model_validate(second["skill_suggestions"][0]["projected_skill"])
    changed.skills["support"].description = "用户修改了支援技能原文。"
    saved = service.update_authoring_draft(draft.run_id, {
        "expected_revision": before["revision"], "draft": changed.model_dump(mode="json"),
        "structured_mechanic_slots": ["basic_attack"], "confirm_structured_mechanic_slots": ["basic_attack"],
    })
    remaining = service.get_ai_generation_run(draft.run_id)["authoring_mechanic_recovery_proposal"]
    assert remaining["expected_revision"] == saved["revision"]
    assert {item["slot"] for item in remaining["skill_suggestions"]} == {"e", "q"}
    assert remaining["state_suggestions"] == first["state_suggestions"]
    assert any(item["source_id"] == "skills.support" and item["field_errors"][0]["rule_code"] == "HISTORICAL_RECOVERY_SOURCE_CHANGED"
               for item in remaining["source_errors"])
    assert provider.calls == 3


def test_accepted_design_first_budget_extension_is_explicit_bounded_and_append_only(tmp_path):
    from uuid import uuid4

    from web.services import combat_designer as module

    provider = RecoveryFakeProvider()
    service, draft = _seed_sanitized_history(tmp_path, provider)
    run_id = uuid4().hex
    with PersistenceUnitOfWork(service.database_path) as unit:
        old = unit.combat_skillkit_generation_runs.get(draft.run_id)
        record = next(item for item in unit.combat_skillkit_drafts.list() if item.payload["run_id"] == draft.run_id)
        payload = dict(record.payload)
        payload["design_first_plan"] = {
            "schema_version": "combat_design_first_saved_plan_v1", "source_run_id": run_id,
            "source_fingerprint": old.source_fingerprint, "original_markdown": "# Plan",
            "reviewed_markdown": "# Plan", "saved_at": old.created_at, "engineering_status": "NOT_ENGINEERED",
        }
        record = unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=payload, source_fingerprint=old.source_fingerprint,
        )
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

    def ledger():
        with PersistenceUnitOfWork(service.database_path) as unit:
            run_record = unit.combat_skillkit_generation_runs.get(run_id)
            return next(item for item in run_record.audits if item["stage"] == "provider_transport_budget")

    transport = module._RunProviderTransportBudget(service, run_id, "authoring_mechanic_recovery")

    def fill_budget():
        current = service.get_ai_generation_run(run_id)["provider_transport_budget"]
        for index in range(current["used"], current["limit"]):
            attempt = f"synthetic-transport-{index}"
            transport.reserve_attempt(
                transport_attempt_id=attempt, logical_invocation_id=attempt, attempt_index=1,
                provider="deepseek", model="deepseek-flash", response_contract="combat_skillkit_mechanic_intent_ir_v1",
            )
            transport.mark_dispatched(transport_attempt_id=attempt)
            transport.complete_attempt(
                transport_attempt_id=attempt, outcome="RESPONSE_RECEIVED", http_status=200,
                request_id=attempt, input_tokens=1, output_tokens=1, total_tokens=2,
            )

    fill_budget()
    saved = service.get_authoring_draft(run_id)
    args = {"authorized_provider_call": True, "expected_revision": saved["revision"],
            "expected_source_count": 1, "source_ids": ["skills.support"], "request_id": "9" * 32}
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_url = f"/api/combat-designer/ai/generation-runs/{run_id}"
        url = f"{run_url}/transport-budget/extend"
        initial = ledger()
        assert len(initial["attempts"]) == 6
        allowed = client.post(f"{run_url}/authoring-draft/propose-mechanic-recovery", json=args)
        assert allowed.status_code == 200, allowed.text
        assert provider.calls == 1
        assert len(ledger()["attempts"]) == 7

        current = client.get(run_url).json()
        auth = {"authorized_budget_extension": True, "expected_revision": current["revision"], "increment": 3}
        assert client.post(url, json={**auth, "authorized_budget_extension": False}).status_code == 403
        assert client.post(url, json={**auth, "increment": 9}).status_code == 422
        extended = client.post(url, json=auth)
        assert extended.status_code == 200, extended.text
        assert extended.json()["provider_transport_budget"]["limit"] == 9
        assert provider.calls == 1
        assert client.post(url, json=auth).status_code == 409

        for expected_limit in (12, 15, 18):
            fill_budget()
            current = client.get(run_url).json()
            response = client.post(url, json={**auth, "expected_revision": current["revision"]})
            assert response.status_code == 200, response.text
            assert response.json()["provider_transport_budget"]["limit"] == expected_limit
        fill_budget()
        current = client.get(run_url).json()
        assert current["provider_transport_budget"]["used"] == 18
        retried = client.post(f"{run_url}/authoring-draft/propose-mechanic-recovery", json={**args, "request_id": "a" * 32})
        assert retried.status_code == 200, retried.text
        assert provider.calls == 2
        assert len(ledger()["attempts"]) == 19
        assert service.get_authoring_draft(run_id)["draft"] == saved["draft"]


def test_malformed_skill_output_only_fails_its_own_batch_source(tmp_path):
    """A per-skill Typed validation error does not discard other valid suggestions."""
    provider = RecoveryFakeProvider(malformed_passive=True)
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft("mechanic_recovery_run")

    result = service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": len(before["mechanic_recovery_sources"]),
        "request_id": "3" * 32,
    })

    assert provider.calls == 1
    assert {item["slot"] for item in result["skill_suggestions"]} == {
        "basic_attack", "e", "q", "support",
    }
    passive_error = next(item for item in result["source_errors"] if item["source_id"] == "skills.passive")
    assert passive_error["field_errors"]
    after = service.get_authoring_draft("mechanic_recovery_run")
    assert after["revision"] == before["revision"]


def test_response_is_discarded_if_the_draft_revision_changes_during_provider_call(tmp_path):
    """A late field completion cannot be reviewed against a newer saved draft."""
    provider = RecoveryFakeProvider()
    service, _draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft("mechanic_recovery_run")

    def edit_saved_source_during_provider_call():
        current = service.get_authoring_draft("mechanic_recovery_run")
        changed_draft = json.loads(json.dumps(current["draft"], ensure_ascii=False))
        changed_draft["skills"]["basic_attack"]["description"] = "模型请求期间保存的人工修改。"
        service.update_authoring_draft("mechanic_recovery_run", {
            "expected_revision": current["revision"],
            "draft": changed_draft,
        })

    provider.during_call = edit_saved_source_during_provider_call
    with pytest.raises(WebApplicationError) as error:
        service.propose_authoring_mechanic_recovery("mechanic_recovery_run", {
            "authorized_provider_call": True,
            "expected_revision": before["revision"],
            "expected_source_count": len(before["mechanic_recovery_sources"]),
            "request_id": "5" * 32,
        })

    assert error.value.code == "COMBAT_SKILLKIT_CONFLICT"
    assert provider.calls == 1
    after = service.get_authoring_draft("mechanic_recovery_run")
    assert after["revision"] == before["revision"] + 1
    assert after["draft"]["skills"]["basic_attack"]["description"] == "模型请求期间保存的人工修改。"


def test_invalid_model_contract_leaves_historical_draft_unchanged_without_retry(tmp_path):
    provider = RecoveryFakeProvider(invalid=True)
    service, draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)

    with pytest.raises(WebApplicationError) as error:
        service.propose_authoring_mechanic_recovery(draft.run_id, {
            "authorized_provider_call": True,
            "expected_revision": before["revision"],
            "expected_source_count": len(before["mechanic_recovery_sources"]),
            "request_id": "e" * 32,
        })

    assert error.value.code == "COMBAT_MECHANIC_RECOVERY_FAILED"
    assert error.value.details["provider_call_count"] == 1
    assert error.value.details["max_provider_calls"] == 1
    assert provider.calls == 1
    after = service.get_authoring_draft(draft.run_id)
    assert after["revision"] == before["revision"]
    assert after["draft"]["states"] == before["draft"]["states"]
    assert after["draft"]["typed_states"] is None
    assert all(skill["typed_mechanic"] is None for skill in after["draft"]["skills"].values())


def test_existing_evidence_recovers_exact_projection_without_provider_or_draft_write(tmp_path):
    from character_intelligence.combat_skillkit_creative_ir import compile_skill_mechanic_intent, SkillMechanicIntentIRV1
    provider = RecoveryFakeProvider()
    service, draft = _seed_sanitized_history(tmp_path, provider)
    source = _stage_b_recovery_response()
    mechanic, _ = compile_skill_mechanic_intent(SkillMechanicIntentIRV1.model_validate(source['skills']['basic_attack']), slot='basic_attack', resource_ids={'frost_momentum'}, existing_states=[])
    draft.skills['basic_attack'] = extract_authoring_draft({'skills': {'basic_attack': mechanic.model_dump(mode='json')}}, draft.run_id).skills['basic_attack']
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = next(r for r in unit.combat_skillkit_drafts.list() if r.payload.get('run_id') == draft.run_id)
        unit.combat_skillkit_drafts.update(record.draft_id, record.revision, payload=draft.model_dump(mode='json'), source_fingerprint=record.source_fingerprint)
        run = unit.combat_skillkit_generation_runs.get(draft.run_id)
        unit.combat_skillkit_generation_runs.update(run.run_id, expected_revision=run.revision, skill_proposal=source)
    before = service.get_authoring_draft(draft.run_id)
    payload = {'recovery_mode': 'EXISTING_EVIDENCE', 'expected_revision': before['revision'], 'request_id': 'e' * 32}
    result = service.propose_authoring_mechanic_recovery(draft.run_id, payload)
    assert provider.calls == result['provider_call_count'] == result['max_provider_calls'] == 0
    assert [item['slot'] for item in result['skill_suggestions']] == ['basic_attack']
    assert result['source_errors']  # Other prose is not silently reinterpreted.
    after = service.get_authoring_draft(draft.run_id)
    assert (after['revision'], after['draft']) == (before['revision'], before['draft'])
    assert service.propose_authoring_mechanic_recovery(draft.run_id, payload)['attempt_id'] == result['attempt_id']
    restored = service.get_ai_generation_run(draft.run_id)['authoring_mechanic_recovery_proposal']
    assert restored == result
    proposed = CombatAuthoringDraftV1.model_validate(before['draft'])
    proposed.skills['basic_attack'] = type(proposed.skills['basic_attack']).model_validate(result['skill_suggestions'][0]['projected_skill'])
    saved = service.update_authoring_draft(draft.run_id, {'expected_revision': before['revision'], 'draft': proposed.model_dump(mode='json'), 'structured_mechanic_slots': ['basic_attack'], 'confirm_structured_mechanic_slots': ['basic_attack']})
    assert saved['revision'] == before['revision'] + 1
    assert saved['typed_mechanic_sync']['skills']['basic_attack'] == 'CURRENT'
    assert saved['draft']['skills']['e'] == before['draft']['skills']['e']
    with pytest.raises(WebApplicationError) as conflict:
        service.propose_authoring_mechanic_recovery(draft.run_id, payload)
    assert conflict.value.status_code == 409


def test_existing_evidence_missing_history_returns_explicit_gaps_without_provider(tmp_path):
    provider = RecoveryFakeProvider()
    service, draft = _seed_sanitized_history(tmp_path, provider)
    before = service.get_authoring_draft(draft.run_id)
    result = service.propose_authoring_mechanic_recovery(draft.run_id, {'recovery_mode': 'EXISTING_EVIDENCE', 'expected_revision': before['revision'], 'request_id': 'f' * 32})
    assert provider.calls == 0
    assert not result['skill_suggestions'] and not result['state_suggestions']
    assert len(result['source_errors']) == len(before['mechanic_recovery_sources'])
    assert result['numeric_evidence'] is None
    assert service.get_authoring_draft(draft.run_id)['draft'] == before['draft']


def test_mechanic_recovery_passes_runtime_event_gaps_for_action_repair(tmp_path):
    provider = RecoveryFakeProvider()
    service, draft = _seed_sanitized_history(tmp_path, provider)
    mechanic = SkillMechanicIRV2.model_validate({
        "status": "DEFINED",
        "name": "斩击",
        "description": "近身斩击。",
        "input_type": "direct_action",
        "role_in_loop": "build",
        "activation_cost_mode": "FREE",
        "trigger": "点击普攻",
        "actions": [
            {
                "kind": "damage",
                "machine_event": None,
                "trigger_text": "第二段命中",
                "target": "enemy",
                "unit": "percent_atk",
                "detail": "",
            }
        ],
        "numeric_fields": [],
    })
    draft.skills["basic_attack"] = bind_authoring_skill_mechanic(
        draft.skills["basic_attack"],
        mechanic,
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = next(
            r for r in unit.combat_skillkit_drafts.list()
            if r.payload.get("run_id") == draft.run_id
        )
        unit.combat_skillkit_drafts.update(
            record.draft_id,
            record.revision,
            payload=draft.model_dump(mode="json"),
            source_fingerprint=record.source_fingerprint,
        )
    before = service.get_authoring_draft(draft.run_id)
    service.propose_authoring_mechanic_recovery(draft.run_id, {
        "authorized_provider_call": True,
        "expected_revision": before["revision"],
        "expected_source_count": 1,
        "source_ids": ["skills.basic_attack"],
        "fields_by_source": {"skills.basic_attack": ["actions"]},
        "request_id": "1" * 32,
    })
    assert provider.calls == 1
    assert provider.last_authoring_payload is not None
    gaps = provider.last_authoring_payload["current_runtime_event_gaps"]
    assert len(gaps) == 1
    assert gaps[0]["rule_code"] == "ACTION_RUNTIME_EVENT_GAP"
    assert gaps[0]["field_path"] == "skills.basic_attack.main.actions[0]"
    assert "current_runtime_event_gaps" in provider.last_system_contract
    assert "不得继续返回 timing_intent=null" in provider.last_system_contract
